# EhBot

EhBot 是一个自托管的漫画归档服务。它从 Telegram 频道、Telegram 用户账户或
ExHentai 获取作品，经审核后下载原档，解压并整理为带 `ComicInfo.xml` 的 CBZ，
再按可配置的路径发布到漫画库。服务以单个容器运行，使用 SQLite，无需外部数据库。

## 功能特点

- **多来源摄取**：可同时启用多个 Telegram Bot、Telegram 用户账户和 ExHentai 账号，
  各来源分别保留监听、游标、会话与缓存。
- **审核与自动化**：支持候选审核、批量操作、自动审批规则，以及 AI 候选判定。
- **元数据与汉化标签**：以 ExHentai 元数据为主要来源，支持标签自动汉化和人工字段锁定。
- **下载选路与失败接替**：四个下载来源（TG 大文件、预览页、qBittorrent、Eh 原档）可按顺序调整，
  默认 `TG 大文件 → 预览页 → qB → Eh 原档`；Eh 原档消耗 GP，默认不参与自动兜底，只在作品页手动使用。
  失败任务在可用账号或来源之间接替，种子并发与同时下载数可配置，单个停滞任务不会阻塞后续添加。
- **归档处理**：支持 ZIP/CBZ、7Z、RAR（含加密与分卷）读取，自动转换为 CBZ；
  解压前校验路径穿越、压缩炸弹与图片魔数，发布过程采用原子移动。
- **可配置归档路径**：支持路径模板、条件规则、单个作品手动指定路径和全库重新归档。
- **可选 AI 能力**：可生成归档路径或判断候选，默认关闭；不配置供应商时不会外发数据。
- **多种客户端接口**：提供 WebUI、JSON API、WebSocket 实时更新和移动端鉴权。
- **安全默认**：凭据与归档密码加密保存，页面不回显、日志不记录；移除记录默认不删除文件。

## 部署

### Docker（推荐）

镜像已发布到 Docker Hub，部署机不需要源码或 Python 工具链。新建一个目录，
在其中创建 `compose.yaml`：

```yaml
services:
  ehbot:
    image: hsmk/ehbot:latest
    container_name: ehbot
    init: true
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      TZ: "Asia/Shanghai"
    volumes:
      - ./data:/app/data
      - ./library:/library
      - ./work:/work
```

- `./data`：数据库、会话密钥、加密凭据库与内置工具。丢失后需要重新录入所有凭据。
- `./library`：整理后的 CBZ 输出目录，可交给 Komga、Kavita 等阅读服务。
- `./work`：解压与打包工作目录；使用 qBittorrent 时，这里需要能读取其完成目录。

启动服务并读取初始管理员密码：

```bash
docker compose up -d
docker compose exec ehbot cat /app/data/bootstrap_admin_password
```

打开 `http://127.0.0.1:8080`，使用账户名 `admin` 和该密码登录。登录后必须先修改密码；
修改完成后，`bootstrap_admin_password` 文件会自动删除。

登录后可在「设置 → 外部连接」添加 Telegram Bot Token、Telegram 用户账户或 ExHentai
Cookie，验证后启用；再在「设置 → 来源规则」选择监听账号和频道。完整的配置项与页面
说明见 [docs/USAGE.md](docs/USAGE.md)。

通过 HTTPS 反向代理访问时，设置 `PUBLIC_BASE_URL`，并将 `SESSION_COOKIE_SECURE`
设为 `true`；部署在子路径下时使用 `APP_ROOT_PATH`。

在 Windows 上使用 Docker Desktop 时，建议启用 WSL 2，并把绑定目录放在 WSL 文件系统中，
避免跨 `/mnt/c` 访问造成 SQLite 锁与大量小文件读写问题。

### 源码运行

仅建议用于开发或在 Linux 上直接运行，需要 Python 3.12 与 `uv`：

```bash
python -m uv sync
python -m uv run uvicorn app.main:app --reload
```

访问 `http://127.0.0.1:8000`。存活与就绪检查分别为 `/healthz` 与 `/readyz`；容器健康检查探的是 `/readyz`，所以数据目录变成只读这类「进程活着但什么都做不了」的情况会显示为 unhealthy。

### 升级

```bash
docker compose pull
docker compose up -d
```

数据库迁移会在启动时自动执行。`data/` 与 `library/` 是持久化目录，重建容器不会删除其中的内容。

## 文档

| 文档 | 内容 |
|------|------|
| [docs/USAGE.md](docs/USAGE.md) | 功能、页面、下载选路、账号配置、qBittorrent、归档处理与环境变量 |
| [docs/REALTIME_API.md](docs/REALTIME_API.md) | WebSocket 与实时 API 契约 |
| [compose.deploy.yaml](compose.deploy.yaml) | 带完整环境变量注释的生产部署参考 |
| [.env.example](.env.example) | 环境变量默认值 |
| [AgentHelp/](AgentHelp/) | 需求规格、设计方案与开发者文档 |

## 许可证

本项目以 MIT 许可证发布，详见 [LICENSE](LICENSE)。

## 版权

Copyright (c) 2026 hatsusakuramiku.

本仓库只提供自托管归档工具，不附带任何凭据、Cookie 或版权内容。使用者需自行遵守
Telegram、E-Hentai 的服务条款以及当地法律法规，并对所归档的内容自负其责。

## 致谢

感谢以下开源项目及其贡献者：

- [FastAPI](https://fastapi.tiangolo.com/)、[Uvicorn](https://www.uvicorn.org/)、
  [Jinja2](https://jinja.palletsprojects.com/)、[HTMX](https://htmx.org/)、
  [Alpine.js](https://alpinejs.dev/)
- [Telethon](https://docs.telethon.dev/)、[httpx](https://www.python-httpx.org/)、
  [Pillow](https://python-pillow.org/)、[SQLite](https://www.sqlite.org/)
- [7-Zip](https://www.7-zip.org/)、[EhTagTranslation](https://github.com/EhTagTranslation)

也感谢所有依赖项目与社区文档的维护者。
