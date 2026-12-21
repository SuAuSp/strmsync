# 阶段 5B：Web API

FastAPI 层只处理 HTTP 输入输出，任务、目录、同步和调度操作分别委托给阶段 4 与阶段 5A 的服务。接口不会直接访问 SQLAlchemy Session，也不会直接操作文件系统。

## 启动

复制并修改 `settings.example.yaml`，确保数据库路径和允许访问的目录根路径正确，然后运行：

```bash
conda activate strmsync
STRMSYNC_SETTINGS=/absolute/path/to/settings.yaml \
  uvicorn strmsync.main:app --host 127.0.0.1 --port 8000
```

交互式 OpenAPI 文档位于 `http://127.0.0.1:8000/docs`，健康检查为 `GET /health`。

## 接口分组

- 任务：列表、详情、创建、更新和删除。
- 安全预检：`POST /api/tasks/prepare` 和 `POST /api/tasks/{id}/prepare-update`。
- 同步：预览、立即扫描和历史日志。
- 调度：状态、启动和暂停；启动状态在应用生命周期开始时自动恢复。
- 目录：按 source/destination 安全范围列出目录并验证路径。
- 规则：用样例文件名测试正则捕获的集数。

任务创建和更新必须提交 `confirmed=true`。如果目标目录不存在，还必须同时启用 `create_destination_if_missing` 并提交 `confirm_destination_creation=true`；预检接口本身不会创建目录或写入数据库。

## 测试

```bash
pytest tests/integration/web
```

测试使用临时 SQLite、临时源目录和临时目标目录，不读取或修改真实媒体目录。
