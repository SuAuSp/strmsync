# 阶段 3：SQLite 持久化

阶段 3 使用 SQLAlchemy 和 Alembic 保存任务配置、扫描快照、目标版本历史及运行日志。
Planner、Scanner 和 Executor 的输入输出模型保持不变。

## 初始化或升级数据库

```bash
strmsync db upgrade ./data/strmsync.sqlite3
```

迁移回空数据库：

```bash
strmsync db downgrade ./data/strmsync.sqlite3
```

`downgrade` 会删除 STRM Sync 管理的数据库表，应只用于开发、测试或明确的数据重置。

## 导入和查看任务

```bash
strmsync task import ./tasks/show-a.yaml --database ./data/strmsync.sqlite3
strmsync task list --database ./data/strmsync.sqlite3
```

相同 `task_key` 再次导入时会更新配置，并保留该任务的同步状态和运行历史。

## 使用数据库保存同步状态

```bash
strmsync scan ./tasks/show-a.yaml --database ./data/strmsync.sqlite3
strmsync scan ./tasks/show-a.yaml --apply --database ./data/strmsync.sqlite3
```

第一条命令是 dry-run，只记录预览运行，不改变媒体文件或同步状态。第二条命令在文件动作全部成功后，使用一个数据库事务保存扫描快照、目标版本历史和运行结果。

阶段 3 的兼容入口仍从 YAML 读取任务和目录白名单。阶段 4 已增加按 `task_key` 运行数据库任务的应用服务；参见 `docs/stage-4-application.md`。

`--database` 与阶段 2 的 `--state` JSON 文件互斥。JSON 后端暂时保留用于兼容和调试。

## 数据安全边界

- 数据库不会保存或扩大目录访问白名单。
- 目录白名单仍由 YAML 中的 `allowed_source_roots` 和 `allowed_destination_roots` 提供。
- dry-run 不提交新的 `PreviousState`。
- Executor 失败时记录失败运行，但不提交 Planner 的 `projected_state`。
- SQLite 启用外键检查、WAL 和 5000 毫秒忙等待。
- 所有数据库和媒体集成测试均使用 pytest 临时目录。
