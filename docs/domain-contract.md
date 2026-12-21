# 阶段 1：Planner 领域契约

## 接口

```python
build_plan(
    task: TaskConfig,
    previous: PreviousState,
    current: CurrentSnapshot,
) -> SyncPlan
```

Planner 是纯函数，不读取目录、不写入文件、不访问数据库，也不依赖 FastAPI。

## 输入

- `TaskConfig`：源和目标根目录、集数范围、路径映射以及命名规则。
- `PreviousState`：上一次成功同步后由本系统管理的目标和源版本历史。
- `CurrentSnapshot`：Scanner 本次发现的源文件，路径均相对于 `source_root`。

输入模型均为冻结的 dataclass。源文件和目标文件不得使用绝对路径或包含 `..`。

## 输出

`SyncPlan` 包含：

- `actions`：创建、更新、回退、删除和历史版本清理动作。
- `ignored`：不匹配、超出范围、优先级较低或未变化的源文件。
- `conflicts`：Planner 无法安全决定目标来源的冲突。
- `projected_state`：假设全部动作成功后的预期状态。
- `summary`：供 CLI 和管理面板展示的动作计数。

Planner 只描述动作。阶段 2 的 Executor 才能执行文件系统修改。

## 固定语义

- `first_episode` 和 `last_episode` 均为包含边界。
- `last_episode=None` 表示没有集数上限。
- 正则表达式必须正好包含一个捕获组，该捕获组用于提取集数。
- 同一规则映射到同一目标的多个源视为版本，按稳定顺序选择当前版本。
- 不同规则映射到同一目标时，优先级最高的规则胜出。
- 多个最高优先级规则竞争同一目标时产生冲突，不生成写入或删除动作。
- 只有 `PreviousState` 中存在的目标才能生成删除动作。
- 相同输入必须产生相同且顺序稳定的输出。
