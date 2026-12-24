# 阶段 7：Debian 13 Docker + Nginx Proxy Manager 部署指南

本文档针对 `/opt/docker/strmsync` 目录下的 Docker Compose 部署，通过 Nginx Proxy Manager（同 Docker 网络容器名反代）对外提供访问，并将 `/media/downloads` 只读挂载映射至 Emby 的 `/videos`。

所有运行配置已合并进 `docker-compose.yml` 环境变量中，**无需额外维护 `settings.yaml`**（如偏好文件配置，仍可通过 `STRMSYNC_SETTINGS=/app/settings.yaml` 挂载启用）。

## 1. 服务器目录准备

登录目标服务器后创建目录并准备 `docker-compose.yml`（无需拉取整仓库，直接下载或复制 `docker-compose.example.yml` 即可）：

```bash
mkdir -p /opt/docker/strmsync/data /opt/docker/strmsync/backups
cd /opt/docker/strmsync
cp docker-compose.example.yml docker-compose.yml
```

查看 Nginx Proxy Manager 所在的 Docker 网络名，并写入 `.env`：

```bash
docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' <npm容器名>
```

在 `/opt/docker/strmsync/.env` 中写入实际网络名（例如 `npm_default`）：

```env
NPM_NETWORK=npm_default
```

> 如需以非 root 用户运行，先检查 `stat -c '%u:%g' /media/library`，将对应 `PUID`/`PGID` 写入 `.env` 并取消 `docker-compose.yml` 中 `user:` 行的注释，同时执行 `chown -R <UID>:<GID> /opt/docker/strmsync/data`。

## 2. 按实际路径修改 `docker-compose.yml`

重点确认 `environment` 与 `volumes` 中的路径一致：

- `STRMSYNC_SOURCE_ROOTS`：容器内的源视频根目录（多个路径用英文逗号分隔，需与 `volumes` 挂载目标一致）
- `STRMSYNC_DESTINATION_ROOTS`：容器内的 Emby 目标根目录（需与 `volumes` 挂载目标一致）
- `STRMSYNC_AUTH_ENABLED`：设为 `"true"` 启用登录认证
- `STRMSYNC_AUTH_COOKIE_SECURE`：通过 NPM 走 HTTPS 时设为 `"true"`；仅 HTTP 访问时改为 `"false"`

## 3. 拉取镜像启动与获取首次临时密码

```bash
cd /opt/docker/strmsync
docker compose pull
docker compose up -d
docker compose logs -f strmsync
```

> 首次发布到 GHCR 时，如仓库或 Package 为私有，请先在服务器执行一次 `docker login ghcr.io`；或在 GitHub Packages 设置中将其改为公开。如需改为本地构建，在 `docker-compose.yml` 取消 `build:` 注释后执行 `docker compose up -d --build`。

首次启动日志中会打印一次 `admin` 用户名与 16 位临时密码（形如 `XXXX-XXXX-XXXX-XXXX`）。后续重启不再重复打印。

## 4. Nginx Proxy Manager 反代配置

在 NPM 后台新增 **Proxy Host**：

- **Scheme**: `http`
- **Forward Hostname / IP**: `strmsync`
- **Forward Port**: `8000`
- **Websockets Support**: 可选开启
- **SSL**: 配置证书并开启 Force SSL（与 `STRMSYNC_AUTH_COOKIE_SECURE: "true"` 对应）
- **Advanced（Custom Nginx Configuration）**：建议加入以下配置确保 SSE 实时状态长连接不被 60 秒超时切断：

```nginx
proxy_http_version 1.1;
proxy_set_header Connection "";
proxy_buffering off;
proxy_read_timeout 3600s;
```

## 5. 首次登录与创建任务

1. 打开反代域名，使用日志中的 `admin` + 临时密码登录，按页面提示强制修改为新密码。
2. 新建剧集任务：
   - **源视频目录**：通过目录选择器选择 `/media/downloads/...`
   - **Emby 目标目录**：选择或填写 `/media/library/...`
   - **路径映射**：服务器源前缀填 `/media/downloads`，媒体服务器前缀填 `/videos`
3. 在第 4 步查看 **dry-run 预览**，确认生成的 `.strm` 文件名与路径无误后创建任务（创建本身不写入媒体文件）。
4. 如有旧同步脚本在运行，请先停止旧脚本（禁止多个程序同时写入同一目标目录）。
5. 回到面板点击「立即扫描」，核对生成的 `.strm` 内容和 Emby 识别无误后，再开启定时调度。

## 6. 日常运维命令

- **更新升级**：
  ```bash
  cd /opt/docker/strmsync
  docker compose pull && docker compose up -d
  ```
- **忘记密码重置**（自动复用容器内的环境变量，无需再传 `--settings`）：
  ```bash
  cd /opt/docker/strmsync
  docker compose exec strmsync strmsync auth reset-password --random
  ```
  重置后重启容器使新凭证立即加载：`docker compose restart strmsync`。
- **SQLite 在线热备（可加入 crontab）**：
  ```bash
  sqlite3 /opt/docker/strmsync/data/strmsync.sqlite3 ".backup '/opt/docker/strmsync/backups/strmsync-$(date +%F).sqlite3'"
  ```
