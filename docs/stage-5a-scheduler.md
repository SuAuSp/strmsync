# 阶段 5A：多任务调度器

`TaskManager` 为每个数据库任务维护独立的定时循环和 `asyncio.Lock`。它只调用阶段 4 的 `SyncService`，不直接调用 Planner、Executor 或 SQLAlchemy Repository。

## 生命周期

```python
from strmsync.bootstrap import create_runtime
from strmsync.infrastructure.config import load_settings_file


async def serve() -> None:
    runtime = create_runtime(load_settings_file("settings.yaml"))
    try:
        await runtime.scheduler.restore()
        # Web 服务或其他宿主在这里持续运行。
    finally:
        await runtime.aclose()
```

一旦启动过调度器，应使用异步的 `runtime.aclose()` 关闭。它会先等待已经开始的扫描完成，再释放数据库 Engine。

## 操作

```python
await runtime.scheduler.start(task_id, interval_seconds=1800)
await runtime.scheduler.pause(task_id)
await runtime.scheduler.scan_now(task_id)
status = await runtime.scheduler.status(task_id)
```

- `start()` 保存启用状态和下一次运行时间，然后启动内存 runner。
- `pause()` 保存暂停状态、唤醒等待中的 runner，并等待已经开始的扫描安全完成。
- `scan_now()` 即使任务暂停也可手动执行，但仍使用该任务的互斥锁。
- `restore()` 恢复数据库中所有启用的任务。
- `shutdown()` 不修改持久化的启用状态，所以下次启动仍可恢复。

## 调度语义

- 同一任务的定时扫描和手动扫描不会重叠。
- 不同任务可以并行扫描。
- 下一次时间采用“本次完成时间 + 间隔”，不会堆积补跑。
- 过期的 `next_run_at` 在恢复后会尽快执行一次。
- 单任务异常被隔离，该任务之后仍会继续调度。
- 同步实现通过运行时持有的专用线程池执行，避免阻塞事件循环；运行时关闭时会回收线程池。
- 启动、暂停、扫描和下一次时间更新共享同一任务锁，避免暂停状态被覆盖。

## 持久化

第二个 Alembic 迁移增加 `task_schedules`：

```text
task_id
enabled
interval_seconds
next_run_at
updated_at
```

调度记录随任务删除而级联删除。间隔必须大于零。

## 测试

单元测试使用 FakeClock、ManualWaiter、Fake SyncService 和 Fake Unit of Work，不执行真实等待。集成测试使用临时 SQLite 验证调度状态可以被新的 TaskManager 实例恢复。
