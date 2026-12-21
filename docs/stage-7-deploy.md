# 阶段 7：Debian 13 Docker + Nginx Proxy Manager 部署指南

本文档针对 `/opt/docker/strmsync` 目录下的 Docker Compose 部署，通过 Nginx Proxy Manager（同 Docker 网络容器名反代）对外提供访问，并将 `/media/downloads` 只读挂载映射至 Emby 的 `/videos`。

## 1. 服务器目录准备

登录目标服务器后创建目录并拉取代码：

```bash
git clone https://github.com/SuAuSp/strmsync.git /opt/docker/strmsync
cd /opt/docker/strmsync
mkdir -p data backups
cp docker-compose.example.yml docker-compose.yml
cp settings.example.yaml settings.yaml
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

## 2. 编写生产配置 `settings.yaml`

编辑 `/opt/docker/strmsync/settings.yaml`（路径按你的宿主机实际挂载目录调整）：

```yaml
database_path: /app/data/strmsync.sqlite3

allowed_source_roots:
  - /media/downloads

allowed_destination_roots:
  - /media/library

auth:
  enabled: true
  username: admin
  session_ttl_seconds: 604800
  cookie_secure: true   # 通过 NPM 走 HTTPS 时保持 true；仅 HTTP 访问时改为 false
```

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
- **SSL**: 配置证书并开启 Force SSL（与 `cookie_secure: true` 对应）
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
- **忘记密码重置**：
  ```bash
  cd /opt/docker/strmsync
  docker compose exec strmsync strmsync auth reset-password --settings /app/settings.yaml --random
  ```
  重置后重启容器使新凭证立即加载：`docker compose restart strmsync`。
- **SQLite 在线热备（可加入 crontab）**：
  ```bash
  sqlite3 /opt/docker/strmsync/data/strmsync.sqlite3 ".backup '/opt/docker/strmsync/backups/strmsync-$(date +%F).sqlite3'"
  ```
