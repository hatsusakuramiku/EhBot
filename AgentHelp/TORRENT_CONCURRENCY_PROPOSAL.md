# 方案：种子下载并发与 qB 队列解耦

**状态：已批准、实施并本地提交（R101 / schema041；项目版本保持 0.3.0rc14）。**

关联：R100（外部 qBittorrent 生命周期，工作区未提交）、
`AgentHelp/AGENTS.md`、`app/downloads/budgets.py`、`app/torrent/client.py`。

实施为 **R101 / schema041**；迁移 `041` 只向 `settings_field_scopes` 登记
`torrent_concurrency`，使新键仍受共享设置命令的版本与回执保护。并发数本身
存 `archive_settings`，缺失时使用默认值，不需要新增表或列。

## 1. 根因

`app/downloads/budgets.py` 把 EhBot 自己的远端种子槽硬编码为：

```python
REMOTE_INFLIGHT = 1
```

`remote_available()` 又把 `WAITING_TORRENT` 计入占用，因此一个已推送但无种子的
torrent 会一直占住唯一的槽。之后即使本地 worker 空闲，新的 `EH_TORRENT` 任务也
不会被认领，直到该任务完成、失败或被取消。

第二层风险在 qBittorrent：如果 qB 的 `最大活动下载数` 也是 1，或者队列被其他
种子占满，那么即使 EhBot 放行了新任务，qB 仍可能让新种子停在 `queuedDL`。

## 2. 交付行为

1. qBittorrent 设置页增加「种子并发数」：默认 **3**，允许 1–16。
2. EhBot 只让最多 N 个 `EH_TORRENT` 同时处于
   `DOWNLOADING / WAITING_TORRENT / STOPPING`。一个无种子任务只占一个槽，
   不再阻塞后续全部种子任务。
3. 新建并成功加入 qB 的 EhBot 种子会调用
   `POST /api/v2/torrents/setForceStart`（`hashes=<infohash>`, `value=true`），
   只对该 hash 强制开始，避免 qB 把它排在卡住的未完成任务后面。
4. 不改 qB 的全局偏好（`max_active_downloads`、`max_active_torrents` 等），
   因为外部 qB 可能与其他应用共享；只操作 EhBot 本次新加的 hash。
5. qB 中原本已存在的同 infohash 不强制改变状态，继续遵守 R100 的
   「外部 qB 拥有已有种子」契约。
6. 降低并发数不会取消已经在跑的任务，只限制后续认领；提高并发数无需重启，
   下一次认领立即生效。
7. 非种子来源不受影响；本地下载 worker 仍保持一次一个，只有远端种子槽扩展。

## 3. 设置与实现位置

- `app/torrent/models.py`：`TorrentClientConfig` 增加 `concurrency: int = 3`，
  定义 `MIN_TORRENT_CONCURRENCY=1`、`MAX_TORRENT_CONCURRENCY=16` 和默认值。
- `app/archive/service.py`：从 `archive_settings.torrent_concurrency` 读取；
  `save_torrent_client` 严格校验 1–16；`torrent_client_view` 回显。
- `app/settings/archive.py`：把 `concurrency` 加入可写字段。
- `app/downloads/budgets.py`：`remote_available()` 从 `archive_settings` 读取
  当前上限，缺省或损坏时回退到 3，并继续支持测试显式传入上限。
- `app/torrent/client.py`：新增 `force_start(digest)`；`.torrent` 与磁力新加成功
  后调用。API 失败不把已经成功加入的种子误判为推送失败，记录警告后继续观察。
- `app/web/templates/settings/_archive.html`：增加数字输入与说明。

不新增环境变量：该值属于 qBittorrent 客户端配置，已有设置页和共享命令
（HTTP/WS/Web）负责原子保存与回读。若以后需要部署级默认值，另开方案。

## 4. 关键边界

- 并发上限只约束 EhBot 的 `EH_TORRENT` 任务，不冒充 qB 的全局队列上限。
- 强制开始只针对本次新加入的 hash；重复推送、已有种子和用户手工种子不动。
- `STOPPING` 仍计入槽位，避免本地停止清理期间超过上限。
- 达到上限时只跳过 `EH_TORRENT` 候选，其他来源仍可按 FIFO 被认领。
- 并发数是运行时可编辑配置；读取时 clamp 到安全范围，写入时拒绝非法值。

## 5. 测试计划

- 默认值：没有 `torrent_concurrency` 行时上限为 3。
- 并发：三个无种子 torrent 可连续推送并停在 `WAITING_TORRENT`，第四个 EH 任务
  等待；其中一个失败/完成后第四个被认领。
- 隔离：达到种子上限时，后面的 Telegram 任务仍可认领。
- 设置：HTTP/WS/Web 保存 1、16、0、17、非数字、空值的行为；并发修改的
  revision/receipt 契约不回归。
- qB 客户端：新 `.torrent` / 磁力后发出精确的 `setForceStart` 请求；409/已有
  hash 不发；qB 拒绝强制开始时推送仍保持成功并记录告警。
- 回归：R100 的取消、重试、切源、移除、已有种子附着和 16 文件定向组。

## 6. 文档与验收

- 更新 `docs/USAGE.md` 的 qBittorrent 设置说明、`README.md` 的部署提示、
  `AgentHelp/EHBot.md` 的 `archive_settings` 行，以及实施后的 PHASES/progress。
- 验收需在测试中证明“一个 stalled torrent 不再阻塞第二个/第三个”，并在真实
  qB 上确认新种子不再因 `max_active_downloads=1` 而排队。
- 迁移 041 仅登记设置作用域；无镜像发布、无推送或部署；不并入当前未提交的
  R100 变更。

## 7. 备选方案与取舍

- **只把常量改成 3**：改动最小，但仍不可配置，且更大并发时问题会重现。
- **只改 qB 全局偏好**：会影响同实例的其他应用，且可能被其他客户端再次改回。
- **完全取消上限**：无种子的任务可以无限堆积，磁盘和 qB 状态会失控，不采用。
- **按 hash 强制开始 + EhBot 有界并发**：权限范围最小，也直接解决队列阻塞，
  作为本方案推荐实现。
