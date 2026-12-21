# 阶段 2：单次扫描 CLI

CLI 默认只生成并校验同步计划，不修改任何文件：

```bash
strmsync scan task.yaml
```

实际执行必须显式加入：

```bash
strmsync scan task.yaml --apply
```

如果目标目录不存在，配置中的 `create_destination_if_missing` 必须为 `true`，并且命令行还要显式允许创建：

```bash
strmsync scan task.yaml --apply --create-destination
```

阶段 2 可以使用可选 JSON 文件演示版本状态：

```bash
strmsync scan task.yaml --apply --state ./task.state.json
```

该状态文件只用于阶段 2 调试。阶段 3 将使用 SQLite Repository 取代它。

阶段 3 的持久化运行方式：

```bash
strmsync scan task.yaml --apply --database ./data/strmsync.sqlite3
```

参见 `docs/stage-3-database.md`。

安全限制：

- 源目录必须位于 `allowed_source_roots`，已经存在并且可读。
- 目标目录必须位于 `allowed_destination_roots`。
- 默认命令是 dry-run。
- dry-run 不创建目标目录或媒体目标。
- Create 动作不会覆盖内容不同的既有目标。
- 只执行 Planner 生成的删除动作，不删除 NFO 或缩略图。
