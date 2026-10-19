# 方案：外部 qBittorrent 只管理本地任务生命周期（R100，2026-10-17）

**状态：已确认、实施并本地提交（R100 / schema040；项目版本保持 0.3.0rc14）。**

关联：`AgentHelp/AGENTS.md`（先方案后开工；文档是改动的一部分）、
`AgentHelp/PHASES.md`、`AgentHelp/progress.md` R99（P12 验收基线）。

阶段号：**R100**。项目版本保持 **0.3.0rc14**，不提升；schema040。迁移 027–039 保持冻结。

---

## 0. 结论摘要

当前部署使用**外部 qBittorrent**。按下述契约调整后：

1. EhBot 只拥有本地下载任务、尝试和产物，不再拥有 qB 里的种子生命周期。
2. 取消、停止、切源、重试、移除只终止本地任务，不删除、不停止、也不要求确认远端种子。
3. 历史任务没有 `ownership_tag` 或 `queue_remote_resources` 行也能继续观察进度、交付产物、取消和重试。
4. qB 已经存在的同 infohash 种子可以重新附着；不再因为“不是本项目打标签的种子”而拒绝。
5. 下载交付完成后不再写 `seeding=true`，完成/已打包的种子不进活动队列，不轮询做种，也不提供“停止做种”。
6. qB 的做种、限速、删除和磁盘清理由远端 qB 自行管理；EhBot 不代管。
7. 未来若实现内置 qB，再通过独立能力开关恢复“可停止远端”的语义；本次不实现内置 qB。

---

## 1. 现状与根因

### 1.1 取消/重试被强制进入 STOPPING，然后卡在远端归属核实

- `app/downloads/queue.py:402-409`：`EH_TORRENT` 只要 `details.hash` 存在或有未确认的
  `queue_remote_resources`，重试就改写成 `STOPPING`，并生成 `retry` 操作。
- `app/downloads/service.py:767-771`：操作处理器对 `EH_TORRENT` 必须先调用
  `torrent_stop(operation)`，成功后才 `finish_operation`。
- `app/torrent/service.py:285-297`：`stop_for_operation` 要求当前 qB 实例、归属标签匹配，
  然后执行 `torrents/delete` 并查回确认；历史种子没有标签就抛
  `REMOTE_OWNERSHIP_UNKNOWN`（“远端资源归属无法核实，停止尚未确认”）。
- 操作失败只写 `queue_operations.error_code`（`app/downloads/queue.py:58-65`），
  操作保持 PENDING，所以任务一直显示“正在停止”，且重试/取消都无法推进。

### 1.2 历史任务连进度和产物都不能提交

- `app/torrent/service.py:524-542`：轮询提交进度前要求当前 attempt 的
  `queue_remote_resources` 行存在，且 `ownership_tag` 出现在 qB tags 中；
  历史任务没有这张行/标签，于是抛
  `REMOTE_OWNERSHIP_UNKNOWN`（“远端资源归属无法核实，不能提交进度或产物”）。
- `app/torrent/service.py:787-812`：失败落库时若仍有远端资源行，会自动生成 `cancel`
  操作并把任务改成 `STOPPING`；这会把一次普通失败再次卡进远端停止流程。

### 1.3 完成后的做种被当成 EhBot 的活动任务

- `app/torrent/service.py:505-516`：交付成功后写 `details.seeding = true`，
  并在 `keep_seeding=false` 时调用 `_cleanup_completed_resource` 删除 qB 种子。
- `app/downloads/service.py:484-495`：活动列表额外包含
  `COMPLETED + EH_TORRENT + seeding=true` 的任务。
- `app/downloads/models.py:429-440`、`app/api/serializers.py:343-363`：
  “正在做种”注记与“停止做种”动作由此产生。
- `app/downloads/queue.py:447-451`：`stop-seeding` 仍会生成远端停止操作。

这与“qB 的做种由远端自行管理”直接冲突，也是打包完成后仍留在活动队列的原因。

### 1.4 重新附着已有的 qB 种子被当成共享冲突

- `app/torrent/service.py:229-232`：qB 中已存在同 infohash 时直接抛
  `TORRENT_RESOURCE_SHARED`，拒绝附着。
- 一旦取消/重试不再删除远端种子，历史任务重试时 qB 里通常仍保有该种子；
  若继续沿用这条规则，重试仍会失败。必须改成“可读即可附着”，但仍要核对远端实例和路径映射。

---

## 2. 目标语义

### 2.1 外部 qB 模式（当前唯一模式）

| 动作 | EhBot 本地 | 远端 qB |
|------|------------|---------|
| 推送种子 | 记录 attempt 与 infohash，进入 `WAITING_TORRENT` | `torrents/add`，之后只读 `torrents/info` |
| 取消 / 停止 | 取消本地 attempt；操作完成 | **不删除、不停止、不等待确认** |
| 切源 / 重试 | 取消本地 attempt；重试直接回到 PENDING | 不删除旧种子；新 attempt 可复用同一 infohash |
| 移除作品 | 删除 EhBot 的 work/library 文件和业务记录 | 不删除 qB 种子与 qB 保存目录里的原文件 |
| 下载完成 | 登记 artifact，交付给打包任务 | 不写 seeding 状态，不轮询，不删除 |
| 打包完成 | 下载任务和打包任务都离开活动队列 | 完全由 qB 自行管理 |

### 2.2 历史任务自愈

- 已经停在 `STOPPING` 的 `cancel` / `retry` / `switch-source` 操作，在新代码第一次
  `process_operations` 时不再访问 qB，直接完成：取消变 `CANCELLED`，重试回 `PENDING`。
- 已经存在的 `torrents/delete` 失败记录不再重试；不再要求标签、实例或停止查回。
- 历史 `COMPLETED` 任务的 `seeding` 标记由迁移清除，不再出现在活动队列，也不再提供“停止做种”。

### 2.3 非目标

- 不实现内置 qBittorrent，也不实现内置客户端的删除/停止/磁盘配额。
- 不管理 qB 的全局做种策略、限速、队列或磁盘清理。
- 不保证取消后远端停止下载；这正是外部 qB 模式的明确取舍。

---

## 3. 实现方案

### 3.1 引入远端生命周期能力开关

在 `TorrentClientConfig` 增加只读能力字段，默认外部模式：

```python
remote_lifecycle: Literal["external", "embedded"] = "external"
```

本次所有生产配置都是 `external`。未来内置 qB 才允许 `embedded` 并实现删除/确认；
本次不添加任何内置客户端代码。`TorrentService` 只在 `embedded` 下调用远端停止，
外部模式下走本地释放路径。

### 3.2 停止路径：外部模式只停本地

`TorrentService.stop_for_operation`：

1. 仍然取消并等待 `_active_attempts[task_id]` 的真实退出（本地线程/HTTP 清理必须完成）。
2. `external` 模式下直接删除/释放本次 task 的 `queue_remote_resources` 行。
3. 不调用 `_config()`、不创建 qB HTTP 客户端、不读取 `details.hash`、不检查 tags。
4. 返回后 `finish_operation` 正常提交 `CANCELLED` / `PENDING` / `switch-source`。

`abandon` 复用同一路径。`_cleanup_completed_resource` 删除或改为外部模式 no-op。

### 3.3 观察与交付：核对实例和路径，不核对归属标签

`_observe_resource_sync` 在外部模式下只要求：

- 轮询返回的 `status.hash` 与任务记录的 infohash 一致；
- `instance_url` 与当前配置一致（防止把另一台 qB 的同 hash 当成同一任务）；
- 交付时 `content_path` 能通过 `save_path` / `local_save_path` 映射到 EhBot 可读路径
  （`app/torrent/delivery.py:resolve_content_path` 已有规则）。

不再要求 `ownership_tag` 出现在 `status.tags`，也不再要求 `queue_remote_resources` 行存在。
有行时将其更新为 `OWNED`/`REGISTERED` 仅作诊断；无行时允许继续。

### 3.4 推送：已有种子可附着

`_push_owned` 在外部模式下：

- `present is not None` 时不再抛 `TORRENT_RESOURCE_SHARED`，返回 `already_present=True`，
  并保留 `was_already_in_client` 供页面提示。
- 新增明确的路径校验错误，例如 `TORRENT_EXISTING_PATH_UNMAPPED`：
  种子存在但 `content_path` 无法映射到本地目录时，失败原因说“路径无法映射”，
  不再误报“归属不明/共享冲突”。
- 仍保留 push 前的持久意图和预算检查，避免同一时刻重复推送。

### 3.5 完成与打包：结束本地活动任务，不碰 qB

- 交付成功后写 `details.seeding = false`（或删除该键），不再写 `true`。
- `_complete_sync` 保持 artifact、候选状态和队列任务终态同事务提交。
- 删除该 task 的 `queue_remote_resources` 行；`download_finished` 不再需要承担“完成后占槽”的语义。
- `list_active_jobs` 去掉
  `COMPLETED + EH_TORRENT + seeding=true` 的额外分支；下载任务在交付完成后离开活动队列，
  打包任务由独立的 `CONVERSION_*` 行继续显示，直到 `CONVERSION_COMPLETED`。
- 打包完成（`app/conversion/publication.py:149-160`）不需要新回调；下载行已经不在活动队列，
  打包行本来就在 `CONVERSION_COMPLETED` 后离开。
- `is_seeding` 对外部 qB 永远为 false；`NOTE_SEEDING` / `stop-seeding` 不再出现。

### 3.6 失败路径

`_mark_failed_sync` 在外部模式下：

- 直接把任务写成 `FAILED`，不因存在 `queue_remote_resources` 而生成 cancel 操作；
- 同事务删除该 task 的远端资源行；
- 保留原错误码和错误信息，保留“可重试”的既有判断；
- 用户点重试时直接回 `PENDING`，不再经过 `STOPPING`。

### 3.7 设置与 API 收敛

- `TORRENT_KEEP_SEEDING` 对当前外部 qB 不再有意义。推荐从设置页、`.env.example`、
  `README.md` / `docs/USAGE.md` 和 `archive_settings` 的展示中移除；代码停止读取。
- `stop-seeding` 从 v1/v2/WS 的共享动作表和页面按钮中移除。旧客户端会收到
  `ACTION_UNKNOWN`（不触碰远端），它不再是可发现动作。
- 设置页仍保留 qB 地址、凭据、分类和两个保存目录；这些仍是必需配置。

### 3.8 迁移 040（数据清理，不改表结构）

新迁移 `040_torrent_remote_release.sql`：

1. 删除所有 `EH_TORRENT` 任务的 `queue_remote_resources` 行。
   活动任务仍由 `download_jobs.state IN ('DOWNLOADING','WAITING_TORRENT','STOPPING')`
   占用远端下载槽；不再依赖资源行。
2. 清除历史 `COMPLETED` / `CONVERSION_COMPLETED` 行里的 `details.seeding=true`
   （`json_set(..., '$.seeding', json('false'))`），避免旧行继续出现在活动列表。
3. 删除 `archive_settings` 中的 `torrent_keep_seeding` 行（若存在）。
4. 不删除任何 `download_jobs`、artifact、作品、文件或 qB 种子。

迁移只影响 EhBot 自己的记录，不执行任何远端 HTTP。旧的 `STOPPING` 操作不在这里强行改状态；
它们由修复后的操作处理器在第一次循环中完成，保留原本的 operation/receipt 语义。

---

## 4. 预计改动文件

- `app/torrent/service.py`：能力开关、停止 no-op、观察/推送/完成/失败路径。
- `app/downloads/queue.py`：重试不再因 hash/资源行强制 `STOPPING`；`stop-seeding` 拒绝外部模式。
- `app/downloads/service.py`：活动列表去掉 seeding 分支；操作处理器在外部模式跳过远端停止。
- `app/downloads/models.py`：更新活动分组与 `is_seeding` 注释/语义。
- `app/api/serializers.py`、`app/api/v2.py`、`app/api/actions.py`：移除/拒绝 `stop-seeding` 的暴露。
- `app/config.py`、`app/settings/archive.py`、`app/archive/service.py`、`app/wiring.py`：
  停止读取 `keep_seeding`（若按推荐删除）。
- `app/db/migrations/040_torrent_remote_release.sql`：数据清理。
- `tests/integration/test_torrent_workflow.py`、`test_queue_control.py`、
  `test_archived_work*.py`、`test_v2_tasks.py`、`test_torrent_settings_commands.py`。
- `docs/USAGE.md`、`docs/REALTIME_API.md`、`README.md`、`.env.example`、
  `AgentHelp/EHBot.md`、`AgentHelp/DEVELOPMENT_PLAN.md`、`AgentHelp/PHASES.md`、
  `AgentHelp/progress.md`。

---

## 5. 测试计划（全部用 `uv run --frozen`）

### 5.1 新增/改写的核心用例

1. **历史任务可继续观察**：没有 `queue_remote_resources` 行、没有 ownership tag，
   轮询仍写入进度；完成时能交付 artifact。
2. **历史任务可取消**：`STOPPING`/`WAITING_TORRENT` 的 `cancel` 在本地退出后变 `CANCELLED`，
   qB `torrents/delete` 调用次数为 0。
3. **历史任务可重试**：`FAILED`/`CANCELLED` 的 `retry` 直接从 `STOPPING` 完成到 `PENDING`，
   不访问 qB，也不要求标签。
4. **已有种子可附着**：qB 中已有同 hash、无本项目标签时，重试/首次推送成功；
   `was_already_in_client=true`；不执行删除。
5. **路径无法映射**：种子存在但路径映射失败时返回 `TORRENT_EXISTING_PATH_UNMAPPED`，
   不误报 `TORRENT_RESOURCE_SHARED` / `REMOTE_OWNERSHIP_UNKNOWN`。
6. **完成不写 seeding**：`COMPLETED + EH_TORRENT` 的 `is_seeding=false`，
   不在 `list_active_jobs()`，历史记录仍可查询。
7. **keep_seeding=false 也不删远端**：即使旧配置仍为 false，`fake.deleted=[]`。
8. **打包完成后活动队列为空**：下载行和 `CONVERSION_COMPLETED` 行都不在活动列表；
   qB 行仍存在（模拟远端自行做种）。
9. **移除作品不碰 qB**：移除操作不再生成远端停止依赖，文件清理照旧。
10. **qB 不可达时取消仍成功**：本地取消不依赖 HTTP；不再出现“正在停止”。

### 5.2 回归范围

- `tests/integration/test_torrent_workflow.py`（重点重写旧的 seeding/stop 用例）
- `tests/integration/test_queue_control.py`
- `tests/integration/test_archived_work*.py`
- `tests/integration/test_v2_tasks.py`
- `tests/integration/test_torrent_settings_commands.py`
- 迁移升级/回滚：从 039 升级到 040 后，历史 `COMPLETED` 行不再 active，活动任务预算不变。

完成后更新 `progress.md` 与 `PHASES.md`；不提交、不推送、不部署，除非运营者明确要求。

---

## 6. 风险与边界

- 取消后 qB 可能继续下载/做种，占用远端带宽和磁盘；这是运营者明确接受的取舍。
- EhBot 删除 work/library 文件时只删自己的副本/硬链接，不删除 qB 保存目录中的原文件；
  若两者被配置成同一路径，仍需保留现有路径安全校验。
- 轮询仍会读取 `torrents/info` 以获取下载进度和 content_path；不读取做种状态用于任务生命周期。
- `queue_remote_resources` 表保留，供未来内置 qB 使用；外部模式不再依赖它阻塞操作。
- 旧客户端调用 `stop-seeding` 会得到 `ACTION_UNKNOWN`（该动作已从共享动作表移除），不会静默删除远端种子。

---

## 7. 需要运营者确认的点

推荐按本文默认值执行；如需不同选择请指出：

1. **是否彻底移除 `TORRENT_KEEP_SEEDING` 与 `stop-seeding`**：推荐移除/隐藏，旧 API 返回
   `ACTION_UNKNOWN`；不保留“关闭后删除远端”的旧行为。
2. **活动队列的结束点**：推荐下载交付完成即让下载行离开活动队列，打包行继续显示到
   `CONVERSION_COMPLETED`；这样“打包完成后”整个作品已无活动行。
3. **迁移 040 是否清理所有 EH_TORRENT 的远端资源行**：推荐全部清理；活动槽位仍由
   `download_jobs.state` 计算，不依赖旧行。

**运营者确认（2026-10-17）：1. 彻底移除；2. 可以；3. 可以。**

确认后按 R100 实施，并先跑本文第 5 节的定向回归，再做关联回归与文档同步。

---

## 8. 实施结果（2026-10-17）

- `TORRENT_KEEP_SEEDING`、`stop-seeding` 动作与做种注记已从配置、API/WS/Web 动作表、活动列表和序列化器移除；迁移 040 清除旧设置与旧 `seeding` 字段。
- 取消、停止、切源、重试与移除不再调用 `torrents/delete`，也不再要求 ownership tag 或远端停止确认；历史 `STOPPING` 操作由现有处理器在本地执行退出后完成。
- 同 infohash 的已有 qB 种子在内容路径可读时直接复用；交付完成即删除 EhBot 的本地资源句柄并离开活动队列，qB 继续自行做种。
- 迁移 040 清理所有 EH_TORRENT 远端资源行，保留 `queue_remote_resources` 表供未来内置 qB 使用；活动槽位改由 `download_jobs.state` 计算。
- 定向回归覆盖核心队列、Torrent 工作流、远端停止确认、预算、运行移除、账号替换、工件/摄取迁移等 16 个文件（257 collected），并覆盖历史 `STOPPING` 任务的取消/重试；相关契约全部通过，`compileall`、`git diff --check` 与 `uv lock` 通过。未运行整库测试。
- 项目版本保持 `0.3.0rc14`、schema `040`；027–039 保持不变。已本地提交，未推送、未部署。
