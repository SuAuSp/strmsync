# 阶段 4：应用服务层

应用服务层将任务管理、目录安全检查、Planner、文件执行器和 SQLite Repository 编排为可供 CLI、后续 Web API 与调度器复用的用例。

## 分层关系

```text
CLI / Web API / Scheduler
          ↓
TaskService / SyncService / DirectoryService
          ↓
Planner ports / Scanner ports / Executor ports / UnitOfWork
          ↓
domain / filesystem adapters / SQLAlchemy repositories
```

应用服务不解析命令行、不生成 HTTP 响应，也不包含定时循环。

## 全局配置

数据库和目录白名单使用独立的服务配置：

```yaml
database_path: ./data/strmsync.sqlite3
allowed_source_roots:
  - /media/downloads
allowed_destination_roots:
  - /media/library
```

相对数据库路径以配置文件所在目录为基准。目录白名单必须是已经存在的绝对目录，且不会从数据库任务中读取，防止任务扩大服务权限。

示例见 `settings.example.yaml`。

## 任务准备和确认

`TaskService.prepare_create()` 和 `prepare_update()` 只校验、扫描并生成计划，不创建目录或保存任务。

当目标目录不存在时：

1. 任务必须启用 `create_destination_if_missing`。
2. 调用者必须确认任务创建或更新。
3. 如果需要创建目标目录，还必须单独确认目录创建。
4. 应用服务重新校验路径后才创建目录。
5. 目录创建成功后才保存任务。

导入或更新任务：

```bash
strmsync task import ./tasks/show-a.yaml --database ./data/strmsync.sqlite3
strmsync task import ./tasks/show-a.yaml --database ./data/strmsync.sqlite3 \
  --create-destination
```

删除任务只删除数据库记录，不删除已生成的媒体文件：

```bash
strmsync task delete show-a --database ./data/strmsync.sqlite3
```

## 按数据库任务运行

```bash
strmsync sync preview show-a --settings ./settings.yaml
strmsync sync run show-a --settings ./settings.yaml
strmsync sync reconcile show-a --settings ./settings.yaml
strmsync sync history show-a --settings ./settings.yaml
```

`preview` 不执行动作，也不更新持久化状态。`run` 在执行前提交 RUNNING 记录，所有文件动作成功后才提交新快照和版本状态。失败结果只保存 FAILED 运行记录。

`reconcile` 使用相同的幂等流程重新扫描并执行，用于进程中断或数据库状态不确定后的恢复。

阶段 2 的 `strmsync scan task.yaml` 入口继续保留用于兼容和独立诊断。

阶段 5A 在这些服务之上增加了持久化多任务调度器，参见 `docs/stage-5a-scheduler.md`。
