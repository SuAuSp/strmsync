<p align="center">
  <img src="strmsync/web/static/favicon.svg" width="64" height="64" alt="StrmSync Logo">
</p>

<h1 align="center">StrmSync</h1>

<p align="center">
  面向 Emby / Jellyfin 媒体库的轻量级 STRM 同步与多版本管理面板
</p>

---

## 功能特性

- **安全优先的 dry-run 预览**：新建或修改任务前必须先预览计划，自动识别目标目录中已存在的文件，清晰区分 **创建 / 接管（内容一致跳过写入）/ 覆盖更新 / 将拒绝覆盖**。
- **多版本优先级与自动回退**：按字幕组或发布来源拆分版本，高优先级自动替换低优先级；源文件删除时自动回退到上一个可用历史版本，最后一个源文件消失时精准清理受管目标。
- **路径前缀映射与内容变更检测**：将宿主机/容器源路径映射为媒体服务器路径（如 `/media/downloads` → `/videos`）；修改映射或模板后自动更新已同步的 `.strm` 文件。
- **可选伴随元数据清理**：按任务显式开启，在删除 `.strm` 时仅按精确主干名清理同目录伴随文件（默认 `.nfo, -thumb.jpg`），不误碰 `tvshow.nfo` 等目录级文件，且在 dry-run 与动作日志中完全可见。
- **独立定时调度与实时日志**：按任务独立启停定时扫描，基于 SSE 实时推送状态、已管理剧集与同步记录；支持原子写替换与安全根目录白名单限制。
- **内置单管理员认证**：开启后首次启动自动生成随机临时密码（仅在日志打印一次），登录后强制修改密码；支持登录限流与 CLI 密码重置。
- **可选 AI 智能填表 + TMDB 查库**：配置 OpenAI 兼容模型与 TMDB API 后，可基于历史任务范例、个人命名偏好、TMDB 真实季集信息与目标库 `tvshow.nfo`（续季自动复用已有剧集目录、新剧自动带上 `[tmdbid=...]`）一键回填表单，并由规划器自动校验防翻车。
- **零构建前端 UI**：服务端渲染 + 原生 CSS/JS，支持浅色 / 深色 / 自动主题、卡片与表格双视图，以及手机端响应式适配。

---

## 快速部署（Docker Compose）

推荐直接使用 GHCR 预构建镜像，全部配置通过 `docker-compose.yml` 环境变量完成，无需额外维护 `settings.yaml`：

```yaml
services:
  strmsync:
    image: ghcr.io/suausp/strmsync:latest
    container_name: strmsync
    restart: unless-stopped
    environment:
      TZ: Asia/Shanghai
      PUID: "1000"
      PGID: "1000"
      STRMSYNC_DATABASE_PATH: /app/data/strmsync.sqlite3
      # 允许访问的源目录 / 目标目录白名单（多个路径用英文逗号分隔）
      STRMSYNC_SOURCE_ROOTS: /media/downloads
      STRMSYNC_DESTINATION_ROOTS: /media/library
      # 内置认证（首次启动会在日志打印 admin 临时密码，登录后强制改密）
      STRMSYNC_AUTH_ENABLED: "true"
      STRMSYNC_AUTH_USERNAME: admin
      STRMSYNC_AUTH_SESSION_TTL: "604800"
      # 通过 HTTPS 反代访问时设为 true；仅 HTTP 访问时改为 false
      STRMSYNC_AUTH_COOKIE_SECURE: "false"
    volumes:
      - ./data:/app/data
      - /media/downloads:/media/downloads:ro,rslave
      - /media/library:/media/library
    ports:
      - "127.0.0.1:8000:8000"
```

启动并查看首次生成的临时管理员密码：

```bash
docker compose up -d
docker compose logs -f strmsync
```

> 完整的 Debian + Nginx Proxy Manager 反代部署（含 SSE 长连接配置与备份命令）请查看 [docs/stage-7-deploy.md](docs/stage-7-deploy.md) 及 [docker-compose.example.yml](docker-compose.example.yml)。

---

## 环境变量说明

| 变量名 | 说明 | 默认值 |
| --- | --- | --- |
| `STRMSYNC_SOURCE_ROOTS` | 允许作为任务源目录的根目录白名单（英文逗号分隔） | 必填（未使用 YAML 时） |
| `STRMSYNC_DESTINATION_ROOTS` | 允许作为任务目标目录的根目录白名单（英文逗号分隔） | 必填（未使用 YAML 时） |
| `STRMSYNC_DATABASE_PATH` | SQLite 数据库文件路径 | `./data/strmsync.sqlite3` |
| `PUID` / `PGID` | Docker 容器内运行进程的 UID / GID（启动时自动修正数据目录属主并降权为非 root 运行） | `1000` / `1000` |
| `STRMSYNC_FORWARDED_ALLOW_IPS` | 信任的反向代理 IP/网段（用于解析 `X-Forwarded-For` 与 HTTPS `X-Forwarded-Proto`，切勿设为 `*`） | `127.0.0.1,172.16.0.0/12,10.0.0.0/8,192.168.0.0/16` |
| `STRMSYNC_SETTINGS` | 可选：指定 YAML 配置文件路径（见 [settings.example.yaml](settings.example.yaml)） | 未设置 |
| `STRMSYNC_AUTH_ENABLED` | 是否开启内置管理员登录认证（`true` / `false`） | `false` |
| `STRMSYNC_AUTH_USERNAME` | 初始管理员用户名 | `admin` |
| `STRMSYNC_AUTH_SESSION_TTL` | 登录会话有效期（秒，至少 60） | `604800`（7 天） |
| `STRMSYNC_AUTH_COOKIE_SECURE` | 是否为会话 Cookie 添加 `Secure` 属性（HTTPS 反代建议 `true`） | `false` |
| `STRMSYNC_AUTH_PASSWORD_HASH` | 可选：静态模式密码哈希（由 `strmsync auth hash-password` 生成） | 未设置（走数据库首次改密模式） |
| `STRMSYNC_AUTH_SESSION_SECRET` | 可选：固定会话签名密钥 | 自动生成并持久化 |
| `STRMSYNC_AI_BASE_URL` | 可选：AI 模型 API 地址（OpenAI 兼容 `/v1`） | `https://api.openai.com/v1` |
| `STRMSYNC_AI_API_KEY` | 可选：AI 模型 API Key（填写后启用表单 AI 智能填充） | 未设置（关闭 AI） |
| `STRMSYNC_AI_MODEL` | 可选：AI 模型名称（如 `gpt-4o-mini`、`deepseek-chat`、`gemini-2.5-flash`） | 启用 AI 时必填 |
| `STRMSYNC_AI_TIMEOUT` | 可选：AI 请求超时时间（秒） | `60` |
| `STRMSYNC_TMDB_API_KEY` | 可选：TMDB API Key 或 v4 Read Access Token（启用后实时查 TMDB 剧季） | 未设置 |
| `STRMSYNC_TMDB_API_BASE` | 可选：TMDB API 根地址（便于使用反代镜像） | `https://api.themoviedb.org/3` |

> **常用运维命令**
> - 更新升级：`docker compose pull && docker compose up -d`
> - 重置管理员密码：`docker compose exec strmsync strmsync auth reset-password --random && docker compose restart strmsync`

---

## 本地开发与测试

需要 Python 3.12+：

```bash
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

pytest -q
ruff check .
mypy strmsync tests
```

详细开发环境与浏览器端到端测试（Playwright）指南见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。

---

## 文档索引

- [部署指南（Docker + Nginx Proxy Manager）](docs/stage-7-deploy.md)
- [开发环境与测试指南](docs/DEVELOPMENT.md)
- [架构与演进计划](docs/IMPLEMENTATION_PLAN.md)
- [领域契约说明](docs/domain-contract.md)
- [CLI / 数据库 / 应用层 / 调度器 / API 文档](docs/)
