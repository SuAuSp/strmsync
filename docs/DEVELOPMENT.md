# 开发环境

本项目默认使用 Conda 管理开发环境，环境定义位于 `environment.yml`。

## 创建环境

在项目根目录执行：

```bash
conda env create --file environment.yml
```

如果环境已经存在，使用下面的命令同步依赖：

```bash
conda env update --name strmsync --file environment.yml --prune
```

## 激活环境

```bash
conda activate strmsync
```

确认 Python 和开发工具来自该环境：

```bash
python --version
pytest --version
ruff --version
mypy --version
```

## 运行阶段 0 验证

```bash
pytest -q
ruff check .
mypy strmsync tests
```

## Windows 开发环境

Windows 上可以不用 Conda，直接用 Python 3.12+ 的 `venv`：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
ruff check .
mypy strmsync tests
```

平台相关的注意事项：

- 配置里的源目录、目标目录和 `allowed_*_roots` 可以用 Windows 原生路径（`D:\media\downloads`），也可以沿用 Linux 部署时的 POSIX 路径（`/media/downloads`）；两者都会通过校验。
- `.strm` 的内容和目标相对路径始终用 `/` 分隔；Windows 反斜杠只在访问文件系统时使用，因此同一份任务配置在 Windows 和 Linux 上产生一致的 `.strm` 内容。
- 符号链接需要“开发者模式”或管理员权限。没有权限时，依赖符号链接的 6 个测试会自动跳过，而不是失败。
- 浏览器端到端测试需要 `playwright` 和 Chromium（见下一节）；未安装时 `tests/e2e` 整体跳过。

## 删除环境

确认环境中没有需要保留的数据后，可以执行：

```bash
conda env remove --name strmsync
```

项目代码、测试和 SQLite 数据不应存放在 Conda 环境目录中，删除或重建环境不会删除项目数据。

## 运行浏览器端到端测试

在开发环境中运行：

```bash
python -m pip install -e '.[dev,e2e]'
python -m playwright install chromium
python -m pytest tests/e2e -q
```

也可以将 `STRMSYNC_TEST_CHROME` 设为本机 Chrome、Edge 或 Chromium 可执行文件的绝对路径。
Windows 上通常不需要 `playwright install chromium`，直接复用已安装的 Edge 即可：

```powershell
$env:STRMSYNC_TEST_CHROME = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
python -m pytest tests/e2e -q
```

测试会在本机临时端口启动面板，SQLite 和媒体目录均由 pytest 创建。

