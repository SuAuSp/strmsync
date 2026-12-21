# STRM 多剧集同步面板实施规划

## 1. 目标与技术方向

以当前 `_strm.py` 为基础，逐步建设一个支持多部剧集、可视化配置、后台定时同步、状态持久化和操作审计的 Web 管理面板。

推荐技术栈：

- Python 3.12+
- FastAPI + Uvicorn（单 Worker）
- Jinja2 + 原生 Fetch + SSE
- SQLAlchemy + SQLite WAL + Alembic
- `asyncio` TaskManager
- pytest + Ruff + mypy
- systemd 或 Docker Compose 部署

阶段拆分遵循以下原则：

- 每个阶段都能独立运行和测试。
- 同步业务规则不依赖数据库、文件系统或 Web 框架。
- “计算要做什么”和“真正修改文件”分离。
- 每个阶段测试通过后再进入下一阶段。
- 新系统完成验证前，保留当前脚本作为回退方案。

## 2. 阶段依赖关系

```mermaid
flowchart LR
    P0[阶段 0<br/>工程骨架] --> P1[阶段 1<br/>纯同步规划器]
    P1 --> P2[阶段 2<br/>文件系统执行器]
    P2 --> P3[阶段 3<br/>SQLite 持久化]
    P3 --> P4[阶段 4<br/>应用服务层]
    P4 --> P5A[阶段 5A<br/>多任务调度器]
    P4 --> P5B[阶段 5B<br/>Web API]
    P5A --> P6[阶段 6<br/>可视化面板]
    P5B --> P6
    P6 --> P7[阶段 7<br/>部署与迁移]
```

阶段 5A 和阶段 5B 相互独立，可以分别开发和测试。

## 3. 阶段 0：工程骨架与基线

### 目标

建立新项目结构和测试环境，但不改变当前脚本的运行行为。

### 实现内容

- 创建 `pyproject.toml`。
- 引入 pytest、Ruff 和 mypy。
- 建立 Python 包和测试目录。
- 准备临时源目录、目标目录测试夹具。
- 保存当前脚本的典型输入和预期输出作为基线案例。
- 保留 `_strm.py` 原样可运行。

建议目录结构：

```text
strmsync/
├── domain/
├── infrastructure/
├── application/
├── web/
└── main.py

tests/
├── baseline/
├── unit/
├── integration/
└── fixtures/
```

### 测试

```bash
pytest tests/baseline
ruff check .
```

### 完成标准

- 测试环境可以正常运行。
- 测试不会访问真实的 `/media/downloads` 和 `/media/library`。
- 当前脚本没有被替换，原运行方式不受影响。

## 4. 阶段 1：纯同步规划器

### 目标

根据任务配置、历史记录和当前文件列表计算同步动作，不读取或修改文件系统、数据库和网页。

### 核心接口

```python
plan = planner.build_plan(
    task_config=task,
    previous_records=records,
    current_files=files,
)
```

统一的动作对象包括：

```python
CreateStrm(...)
CopySubtitle(...)
UpdateTarget(...)
FallbackTarget(...)
DeleteManagedTarget(...)
IgnoreFile(...)
```

### 实现内容

- 正则表达式匹配。
- 集数提取。
- `episode_offset` 处理。
- 目标文件名生成。
- 路径前缀转换。
- 首集和末集范围判断。
- 多条规则的执行优先级。
- 同一集多个源版本的排序。
- 删除当前版本后的版本回退。
- 不同规则产生相同目标路径时的冲突检测。

Planner 必须设计为纯函数：相同输入始终产生相同输出。

### 测试

```bash
pytest tests/unit/domain
```

至少覆盖：

- 正常视频匹配。
- 不匹配文件。
- 集数偏移。
- 首集和末集边界。
- 视频和字幕规则。
- 同一集新增版本。
- 当前版本删除后回退。
- 最后一个版本删除。
- 两条规则产生相同目标路径。
- 非法正则和非法目标模板。

### 完成标准

- 测试过程不创建任何真实媒体文件。
- 当前脚本的核心命名场景全部通过测试。
- dry-run 可以直接使用 Planner 输出生成预览。

## 5. 阶段 2：文件系统扫描与执行器

### 目标

将文件系统扫描和动作执行接入 Planner，但仍不使用数据库和 Web 页面。

### 核心接口

```python
scanner.scan(source_dir) -> list[SourceFile]
executor.execute(actions) -> ExecutionResult

directory_browser.list_directories(scope, parent) -> list[DirectoryEntry]
path_policy.validate_source(path) -> SourcePathStatus
path_policy.validate_destination(path) -> DestinationPathStatus
directory_manager.create_destination(path) -> CreateDirectoryResult
```

### 实现内容

- 扫描源目录。
- 创建和更新 `.strm` 文件。
- 复制和更新字幕。
- 执行版本回退。
- 删除受管理的目标文件。
- 使用临时文件和 `os.replace()` 原子更新目标文件。
- 实现源目录和目标目录各自独立的合法根目录白名单。
- 提供只返回目录、不返回文件的服务端目录浏览能力。
- 源目录必须存在、可读且位于源目录白名单内。
- 目标目录可以不存在，但必须位于目标目录白名单内，并且已有的最近父目录可写。
- 支持在用户确认后递归创建不存在的目标目录。
- 拒绝包含 `..`、越过合法根目录或通过符号链接逃逸白名单的路径。
- 实现真正不修改文件的 `dry_run=True`。
- dry-run 只报告“目标目录需要创建”，不能实际创建目录。
- 提供执行单次扫描的 CLI。

命令形式：

```bash
strmsync scan task.yaml --dry-run
strmsync scan task.yaml
```

### 测试

所有测试使用 pytest 的 `tmp_path`：

```bash
pytest tests/integration/filesystem
```

目录相关测试至少覆盖：

- 浏览合法根目录和子目录。
- 无法浏览白名单之外的目录。
- 源目录不存在、不是目录或不可读。
- 目标目录存在且可写。
- 目标目录不存在但可以创建。
- 目标目录的父目录不可写。
- `..` 路径穿越和符号链接逃逸。
- dry-run 不创建目标目录。

### 完成标准

- 使用 YAML 配置可以同步一部剧。
- dry-run 不产生任何文件变化。
- 所有测试均在临时目录中完成。
- Executor 只执行动作，不负责决定应该执行哪些动作。
- DirectoryBrowser 只能浏览服务端配置允许的目录范围。
- 自动创建目标目录必须经过路径校验，并且只能发生在确认执行阶段。

这是第一个可以实际投入试用的阶段。

## 6. 阶段 3：SQLite 持久化

### 目标

使用数据库替代当前的临时 JSON 和内存 `previous_files`。

### 实现内容

- 建立 SQLAlchemy 数据模型。
- 创建 Alembic 初始迁移。
- 定义 Repository 接口。
- 实现 SQLite Repository。
- 开启 SQLite WAL、外键检查和忙等待超时。

Repository 接口示例：

```python
class TaskRepository:
    def get(self, task_id): ...
    def list(self): ...
    def save(self, task): ...


class FileRecordRepository:
    def get_snapshot(self, task_id): ...
    def save_execution_result(self, result): ...
```

数据库保存：

- 同步任务。
- 任务是否允许自动创建目标目录。
- 文件命名规则。
- 已发现的源文件。
- 目标文件和历史版本。
- 同步操作日志。
- 最近扫描时间、状态和错误。

### 测试

```bash
pytest tests/integration/database
alembic upgrade head
alembic downgrade base
alembic upgrade head
```

### 完成标准

- 服务重启后同步状态不丢失。
- Repository 测试不依赖同步引擎。
- 使用临时 SQLite 数据库完成测试。
- 数据库迁移可以正常升级和回退。

## 7. 阶段 4：应用服务层

### 目标

将 Planner、Scanner、Executor 和 Repository 编排成完整业务用例。

### 核心用例

```python
task_service.create_task(...)
task_service.update_task(...)
sync_service.preview(task_id)
sync_service.scan_once(task_id)
sync_service.reconcile(task_id)
directory_service.browse(scope, parent)
directory_service.validate_source(path)
directory_service.validate_destination(path)
```

创建任务的目录处理流程：

```text
校验源目录必须存在且可读
→ 校验目标路径处于合法范围
→ 允许目标目录处于“尚不存在但可以创建”状态
→ 生成不修改文件的 dry-run
→ 用户确认创建任务
→ 根据 create_destination_if_missing 创建目标目录
→ 保存任务并按用户选择启动
```

任务配置增加：

```python
create_destination_if_missing: bool = True
```

源目录或目标路径不合法时禁止保存任务。目标目录的创建不能发生在目录浏览、输入校验或 dry-run 阶段。

单次扫描流程：

```text
读取任务配置
→ 扫描源目录
→ 读取历史状态
→ Planner 生成动作
→ Executor 执行动作
→ 数据库提交结果
```

该层不包含：

- HTTP 请求和响应。
- HTML 模板。
- 定时循环。
- FastAPI 对象。

### 测试

使用 Fake Repository、Fake Scanner 和 Fake Executor：

```bash
pytest tests/unit/application
pytest tests/integration/application
```

### 完成标准

- 可以通过 Python API 或 CLI 管理多部剧集。
- 一个任务失败不会污染其他任务状态。
- 文件执行失败时不会错误提交成功记录。
- Web API 和调度器只调用应用服务层。
- 目标目录不存在且允许自动创建时，可以在确认创建任务后安全创建。
- 目录创建失败时不保存为可运行任务，并返回明确错误。

## 8. 阶段 5A：多任务调度器

### 目标

让多部剧集任务按照各自的时间间隔独立运行。

### 实现内容

- 实现 `asyncio` TaskManager。
- 启动、暂停和恢复任务。
- 立即扫描。
- 每个任务使用独立的 `asyncio.Lock`。
- 服务重启后恢复数据库中处于运行状态的任务。
- 单任务异常隔离。
- 服务优雅关闭。

### 核心接口

```python
await manager.start(task_id)
await manager.pause(task_id)
await manager.scan_now(task_id)
await manager.shutdown()
```

### 测试

测试中注入虚拟时钟和 Fake SyncService，不使用真实的长时间 `sleep()`：

```bash
pytest tests/unit/scheduler
```

### 完成标准

- 同一任务不会重叠扫描。
- 不同任务可以并行扫描。
- 某一任务报错时其他任务继续运行。
- 暂停后不再触发新的扫描。
- 服务关闭时不会遗留未提交状态。

## 9. 阶段 5B：Web API

### 目标

提供稳定的 HTTP 接口，暂时不实现正式管理页面。

### API 范围

```text
GET    /api/tasks
POST   /api/tasks
GET    /api/tasks/{id}
PUT    /api/tasks/{id}
DELETE /api/tasks/{id}

POST   /api/tasks/{id}/preview
POST   /api/tasks/{id}/scan
GET    /api/tasks/{id}/schedule
POST   /api/tasks/{id}/schedule/start
POST   /api/tasks/{id}/schedule/pause

POST   /api/rules/test
GET    /api/directories?scope=source&path=/media/downloads
GET    /api/directories?scope=destination&path=/media/library
POST   /api/directories/validate
GET    /api/tasks/{id}/logs
GET    /health
```

目录 API 的约束：

- `scope=source` 只能浏览服务端配置的源目录根路径。
- `scope=destination` 只能浏览服务端配置的目标目录根路径。
- 只返回目录名称、规范化路径、是否可读或可写等必要信息，不返回目录中的文件。
- 目标路径验证需要区分“已存在”“可以创建”和“非法”三种状态。
- API 必须重新验证用户提交的路径，不能信任页面选择器返回的值。

FastAPI 只负责：

- 接收 HTTP 请求。
- 使用 Pydantic 验证输入。
- 调用应用服务层。
- 将结果转换为 HTTP 响应。

### 测试

```bash
pytest tests/integration/web
```

### 完成标准

- 所有主要功能都能通过 API 操作。
- API 不直接访问 SQLAlchemy Session。
- API 不直接操作文件系统。
- 非法路径、正则和模板会返回明确错误。
- 目录浏览 API 无法读取合法根目录之外的路径。
- 目标目录不存在时，验证 API 可以准确返回是否允许自动创建。
- OpenAPI 文档可以正常使用。

## 10. 阶段 6：可视化面板

### 目标

在稳定的应用服务和 Web API 基础上实现管理页面。

具体拆分、页面路由、阶段接口和验收边界见 `docs/stage-6-dashboard-plan.md`。

### 阶段 6.1：页面骨架与只读面板

- 任务列表。
- 任务运行状态。
- 最近扫描时间。
- 已同步集数。
- 最近错误。
- 同步操作日志。

### 阶段 6.2～6.5：管理与实时功能

- 新建和编辑任务。
- 服务端目录选择器。
- 增加、删除和排序资源版本；每个版本包含多条视频或字幕文件规则。
- 版本共享目标模板和优先级；文件规则独立设置正则、输出方式、目标后缀和集数偏移。
- 每个版本只使用系统生成的不可变内部标识，不填写版本名称；保存前适配为现有扁平规则结构。
- dry-run 同步预览。
- 启动、暂停和立即扫描。
- 每集源文件和版本历史。
- SSE 实时日志。

目录字段的交互要求：

#### 源视频目录

- 必须通过目录选择器填写，输入框只读，不能手动输入或修改。
- 选择器使用服务端目录浏览 API，而不是浏览器原生文件选择框。
- 使用面包屑逐级浏览，只显示目录。
- 只能选择已经存在、可读且位于源目录合法范围内的目录。

#### Emby 目标目录

- 可以通过目录选择器选择一个已有目录。
- 选择后允许继续手动修改或追加子目录名称。
- 也允许完全手动输入路径。
- 输入变化后调用验证 API，显示“目录存在且可写”“目录不存在但可以创建”或“路径非法”。
- 目标目录不存在且可以安全创建时，显示“创建任务时自动创建该目录”选项。
- 自动创建选项默认开启，但只有用户最终确认创建任务时才执行。

创建任务采用四步流程：

```text
基础信息
→ 资源版本与文件规则
→ 路径映射与删除安全
→ dry-run 预览和确认
```

使用的页面技术：

- Jinja2：完整页面和局部 HTML 组件。
- SSE：实时状态和日志推送。
- 原生 CSS：布局、响应式页面和主题。
- 少量原生 JavaScript 与 Fetch：目录浏览、路径验证和复杂表单交互。

### 测试

```bash
pytest tests/web
pytest tests/e2e
```

### 完成标准

- 页面操作全部复用应用服务层。
- 普通服务端表单提交与 Fetch 辅助请求均返回正确结果。
- 页面不会泄露允许范围之外的宿主机路径。
- 手机和桌面宽度均可正常操作。
- 源目录无法绕过选择器提交非法路径，后端仍会进行独立校验。
- 目标目录支持选择、选择后编辑和完全手动输入三种方式。
- 不存在但合法的目标目录可以在确认后自动创建。

## 11. 阶段 7：部署、迁移与切换

### 目标

安全地使用新服务替代当前 `_strm.py`。

### 切换流程

1. 部署新服务，但暂时禁止写入媒体目录。
2. 将当前剧集配置录入数据库。
3. 使用 dry-run 对比新旧同步结果。
4. 停止旧 `_strm.py`。
5. 使用新服务执行一次全量 reconcile。
6. 开启新任务调度。
7. 观察操作日志和 Emby 识别结果。
8. 确认稳定后归档旧脚本。

禁止新旧程序同时写入同一个目标目录。

### 部署内容

- systemd 服务或 Docker Compose。
- 独立的系统运行用户。
- 配置允许浏览的源目录根路径，例如 `/media/downloads`。
- 配置允许浏览和创建的目标目录根路径，例如 `/media/library`。
- 源目录只读权限，服务用户不能通过面板修改源文件。
- 目标目录限定写权限，服务用户只能在配置范围内创建目录和目标文件。
- 不向服务用户开放其他系统目录的读取权限。
- SQLite 数据库和日志备份。
- 服务健康检查。
- 日志轮转。
- 可选的登录认证。

### 测试

```bash
pytest
ruff check .
mypy strmsync
```

### 完成标准

- 主机重启后任务自动恢复。
- 数据库备份可以正常恢复。
- 服务异常不会产生损坏的 `.strm` 文件。
- 新系统的同步结果与旧脚本一致。
- 旧脚本停止后，新服务才被允许写入相同目标目录。
- 目录选择器在生产权限下只能浏览配置允许的根目录。

## 12. 阶段间隔离规则

实现期间必须保持以下依赖方向：

```text
Domain Planner
    不知道文件系统、数据库和 FastAPI

Filesystem Executor
    不决定业务同步规则

Repository
    不执行文件同步操作

Application Service
    不知道 HTTP 和 HTML

Scheduler
    只触发 Application Service

Web/API
    不直接访问文件系统和数据库
```

建议为各层定义 Protocol 或抽象接口，并通过依赖注入连接具体实现。测试时用 Fake 或内存实现替换真实文件系统和数据库。

## 13. 提交和验收策略

每个阶段应独立提交，提交前运行该阶段以及此前所有阶段的测试。

推荐验收顺序：

1. 代码静态检查通过。
2. 本阶段单元测试通过。
3. 本阶段集成测试通过。
4. 此前阶段回归测试通过。
5. 更新阶段说明和变更记录。
6. 再开始下一阶段。

最重要的中间验收节点是阶段 2。完成阶段 2 后，项目已经拥有一个安全、可测试、支持 dry-run 的单任务同步内核；后续数据库、调度器和管理面板都只是在它周围增加独立适配层。
