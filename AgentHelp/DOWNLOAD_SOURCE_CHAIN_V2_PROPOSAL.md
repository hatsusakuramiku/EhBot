# 方案：下载来源链 v2（四来源、账号门槛与可调优先级）

**状态：已批准、实施并本地提交（R103 / schema042；项目版本保持 0.3.0rc14）。**

关联：R40（下载来源优先级可配）、R39（来源按钮对已完成下载是空操作）、
R92–R97（独立账号、不可变凭据版本、共享命令）、R100/R101（种子生命周期与并发）、
`app/downloads/models.py`、`app/review/orchestration.py`、`app/api/works.py`、
`app/api/actions.py`、`app/settings/service.py`、`app/web/routes/settings_pages.py`。

## 1. 需求

1. **Eh 原档（`EXHENTAI`）只在配置了 EH 账号后可用。**
   没有可用 EH 账号时，作品详情页的「Eh 归档」按钮不可点且写明原因，
   服务端也拒绝入队，而不是让按钮亮着、点了才在 worker 里失败。
2. **移除「TG 原档」下载（`TELEGRAM` / Bot API 下载）。**
   Telegram Bot 仍然负责接收消息、解析与摄取，但不再承担任何文件下载。
   「TG 大文件」（`TELEGRAM_USER` / MTProto）只在配置并登录了 TG 用户账号后可用。
3. **自动下载优先级可调，默认顺序为：**
   `TG 大文件 > 预览页链接 > qB 下载 > Eh 原档`，
   且**默认不启用 Eh 原档自动兜底**（Eh 原档需要花 GP，默认只允许手动使用）。
4. 上述三条必须同时体现在：自动路由、作品详情页按钮、JSON API、设置页、错误文案。

## 2. 现状（代码事实）

| 事实 | 位置 |
| --- | --- |
| 五个下载来源，Bot 下载在自动链里 | `app/downloads/models.py:52-57`、`62-68` |
| 默认顺序是 `TELEGRAM_USER > TELEGRAM > EH_TORRENT > TELEGRAPH` | `models.py:52-57`；`app/settings/service.py:130` |
| 「EH 原档」按钮只看服务是否构建，不看账号 | `app/api/works.py:602-619`、`182-236` |
| 「TG 原档」被无条件加入可用集合 | `app/api/works.py:609` |
| Bot 下载实体（`getFile` + 20 MB 上限 + `file_id`） | `app/downloads/service.py:1149-1200`、`125-156`、`137-156` |
| 自动路由里的 Bot 分支与 20 MB 判据 | `app/review/orchestration.py:44-57`、`151-178` |
| 来源 → 入队方法映射 | `app/api/actions.py:83-89` |
| 来源 → 页面表单路径映射 | `app/api/works.py:87-93` |
| 设置页是「每来源选一个顺位」的下拉，文案明确排除 EH | `app/web/routes/settings_pages.py:790-827`、`app/web/templates/settings/_system.html:139-160` |
| 优先级读写与校验 | `app/settings/service.py:53`、`208-210`、`315-317`、`498-501`、`560-611` |
| 保存即刷新的运行时链路 | `app/settings/runtime.py:33`、`44-49` |

两个由此产生的问题：

- **「未配置也能点」**：`exhentai_service` 在启动时总会构建，于是 EH 原档按钮永远亮着；
  点下去才在 worker 里以 `EXHENTAI_NOT_CONFIG` 失败。Bot 下载同理，甚至在没有任何
  Bot token 的部署里也显示。
- **顺序与预期相反**：预览页（读画质）排在 qB（原画质）之前，而 `TELEGRAM` 又占着第二顺位。

## 3. 目标模型

### 3.1 来源矩阵

| 来源 | code | 可用条件（缺一不可） | 默认顺位 | 自动兜底 |
| --- | --- | --- | --- | --- |
| TG 大文件 | `TELEGRAM_USER` | 已登录的 TG 用户账号（`ConnectionManager.user_download_available()`）且消息带 archive 附件 | 1 | 开 |
| 预览页链接 | `TELEGRAPH` | 候选有 `preview_url`，预览页服务可用 | 2 | 开 |
| qB 下载 | `EH_TORRENT` | 候选有 `torrent_hash`，qBittorrent 客户端已配置 | 3 | 开 |
| Eh 原档 | `EXHENTAI` | 存在 `external_accounts(kind='EH', enabled=1, verified_credential_revision=credential_revision)` 且候选有 `ex_gid` | 4 | **关** |

「Eh 账号已配置」的判据与下载实际使用的账号池一致
（`app/exhentai/accounts.py:191-193` 的同一条 SQL 条件），不另造第二套判断。

### 3.2 一个可用性函数

新增 `source_availability(request) -> frozenset[str]`（`app/api/works.py`），
把现在分散在三处的判断收拢：

- `app/api/works.py::configured_sources`（页面与 API 共用）
- `app/api/works.py::_source_actions` 的 `available` 计算
- `app/review/orchestration.py` 的三个 `*_available` callable

收拢后，页面按钮、`/api/v1/works/{id}`、自动路由与手动入队读同一个集合；
某个来源不可用时，页面给出**具体原因**（未配置账号 / 未登录 / 没有种子 / 没有预览页 /
没有画廊 ID），而不是一句「没有可用的下载来源」。

### 3.3 优先级模型

- `download_source_priority` 的取值域从 4 个（含 `TELEGRAM`）变为 4 个（含 `EXHENTAI`）。
- 新增布尔设置 `exhentai_auto_fallback`，默认 `0`：
  - `0`（默认）：`EXHENTAI` 即使出现在顺位里，也**不参与自动路由**；手动按钮照常可用。
  - `1`：按顺位参与自动路由（仍受 `ex_gid` 与账号可用性约束）。
- 缺失代码补位规则改为：已知代码若不在存储值里，按默认顺序补到末尾；
  是否参与自动路由由开关决定，而不是由「是否出现在字符串里」隐式决定。
- 设置页控件从「四个下拉」换成**有序列表**（每行一个来源，`上移 / 下移` 按钮，
  纯表单提交，无 JavaScript 也能用），列表下方是「允许自动兜底到 Eh 原档」开关。
  排序非法（重复、越界、未知代码）时回 400 并保留草稿，沿用现有
  `settings_draft` 机制。

### 3.4 手动使用的约束

- Eh 原档手动入队仍然是显式动作，并保留现有二次确认（花 GP）。
- 自动兜底关闭时，若唯一可用来源是 EH 原档，候选在通过时给出
  `CANDIDATE_NOT_DOWNLOADABLE`，文案列出各来源不可用的原因，提示去详情页手动选择。

## 4. TG Bot 下载的删除面

一次性删干净，不做半移除（保留一半最难维护）。

**产品代码**

- `app/downloads/models.py`：`AUTO_DOWNLOAD_PROVIDERS`、`SUPPORTED_PROVIDERS` 去掉 `TELEGRAM`；
  新增 `PROVIDER_RETIRED_TELEGRAM = "TELEGRAM"` 常量与
  `PROVIDER_RETIRED_TG_BOT` 错误码，只服务历史行。
- `app/downloads/service.py`：删除 `enqueue_telegram_download`、`_prepare_telegram_download`、
  `_handle_job` 的 Bot 分支（`1149-1200` 起）、`_telegram_bot_source`、
  `_check_job_source_sync` 的 `TG_BOT` 分支、账号接替路径里的 Bot 支路。
- `app/review/orchestration.py`：删除 Bot 分支与 `select_telegram_attachment` 的 Bot 支路、
  `TELEGRAM_FILE_LIMIT`、`telegram_available` 参数。
- `app/api/actions.py`：`SOURCE_ENQUEUE` 去掉 `TELEGRAM`。
- `app/api/works.py`：`_SOURCE_ROUTES`、`_source_actions`、`configured_sources` 同步。
- `app/candidates/manual.py`、`app/web/routes/candidates.py:739`：删除 Bot 来源入口。
- `app/settings/service.py`：优先级取值域、默认顺序、校验文案。

**保留不动**

- Telegram Bot 的摄取链路（`app/connections/manager.py` 的轮询、消息归一化、摄取入队）。
- 附件上的 `file_id` 字段与历史数据（不重建表、不清列）。
- `PROVIDER_STATUS['TELEGRAM']`：标签改为「Telegram 原档（已停用）」，`tone` 改 `muted`，
  仅用于展示历史行；新作业不可能再产生该值。

## 5. 迁移 042

```sql
-- 1) 未终态的 Bot 下载作业取消；历史终态行保持原样。
UPDATE download_jobs
SET state = 'CANCELLED',
    error_code = 'PROVIDER_RETIRED_TG_BOT',
    error_message = 'Telegram 原档下载已停用，请改用 TG 大文件或预览页',
    lease_owner = NULL, lease_expires_at = NULL, retry_at = NULL,
    updated_at = CURRENT_TIMESTAMP
WHERE provider = 'TELEGRAM'
  AND state NOT IN ('COMPLETED','FAILED','CANCELLED','CONVERSION_COMPLETED','CONVERSION_FAILED');

-- 2) 关闭该作业仍打开的 attempt（此时进程未启动，不存在活执行）。
UPDATE queue_attempts
SET status = 'CANCELLED', finished_at = CURRENT_TIMESTAMP
WHERE finished_at IS NULL
  AND task_id IN (SELECT task_id FROM queue_tasks WHERE provider = 'TELEGRAM');

-- 3) 因此停住的候选退回可路由状态；已经 FAILED 的候选只更新原因文案。
UPDATE candidates
SET status = 'APPROVED', filter_reason = '', updated_at = CURRENT_TIMESTAMP
WHERE status = 'PROCESSING'
  AND id IN (SELECT candidate_id FROM download_jobs WHERE provider = 'TELEGRAM');

-- 4) 旧优先级字符串里的 TELEGRAM 会在读取时被丢弃，无需改写设置行；
--    新键由代码给默认值，不写数据。
```

关键点：

- 迁移在 worker 启动前执行，因此「取消一个 `DOWNLOADING` 行」不需要经过
  `STOPPING` 与操作处理器；`queue_stopping_guard` 只在 `OLD.state='STOPPING'` 时生效。
- `queue_download_slot` 的唯一索引不包含 `CANCELLED`，取消后作品槽立即释放。
- `queue_job_update` 触发器会把新状态镜像到 `queue_tasks.status`，无需手工同步。
- 候选退回 `APPROVED` 会由 `candidate_approval_update` 重新写入审批事实，
  后续可正常入队其它来源。

## 6. 页面与接口影响

- `GET /api/v1/works/{id}`：`actions.sources[]` 从 5 项变 4 项；
  `available` 现在真的反映账号与服务状态；`hint` 给出具体缺失项。
- `POST /api/v1/works/{id}/sources/EXHENTAI`：未配置 EH 账号时返回
  `409 PROVIDER_NOT_CONFIGURED`（不再是入队后失败）。
- `POST /api/v1/works/{id}/sources/TELEGRAM`：删除（破坏性变更，与 R84 同类，需在
  `docs/REALTIME_API.md` 与 `progress.md` 记录）。Web 路由 `/candidates/{id}/download` 同步删除。
- `GET /api/v1/meta`：`providers` 词表保留 `TELEGRAM`（历史行），但新增
  `retired: true` 标记，客户端据此置灰。
- 设置页「系统」标签：来源优先级改为有序列表 + 兜底开关；说明文字改为
  「默认顺序：TG 大文件 → 预览页 → qB → Eh 原档；Eh 原档默认不参与自动兜底」。

## 7. 测试计划

单位：

1. `source_availability`：四种账号/服务组合的 4×N 矩阵，断言集合内容。
2. 优先级解析：默认值、合法重排、重复、未知代码、缺项补位、EH 兜底开关对结果的影响。
3. 路由：同一候选在「顺序 A / 顺序 B / EH 关闭」下分别选中预期来源。

集成：

4. 未配置 EH 账号：按钮 `available=false` 且带原因；直接 POST 返回 `409 PROVIDER_NOT_CONFIGURED`。
5. 未登录 TG 账号：自动路由跳过 `TELEGRAM_USER`，落到预览页。
6. 迁移 042：四个分支（未终态取消、开放 attempt 关闭、候选退回、终态行不动）各一条；
   在 041 库上升级后断言 `provider='TELEGRAM'` 不存在于非终态。
7. 认领 SQL：`provider` 占位为 4 个，插入一个 `provider='TELEGRAM'` 的 `PENDING` 行
   永远不被认领（作为防护性断言，随后由迁移测试覆盖真实数据）。
8. 设置写：HTTP/WS/Web 三条路径保存顺序与开关，revision/receipt 契约不回归。

回归：

9. 现有 5 个来源相关的约 30 个测试文件按新契约改写；删除 Bot 下载用例，
   保留 Bot 摄取用例（`tests/integration/test_telegram_*` 中摄取部分不动）。

## 8. 文档同步

- `README.md`：来源列表从五个改四个，说明 Bot 只负责消息、不再下载。
- `docs/USAGE.md`：下载来源章节重写（矩阵、优先级、兜底开关、错误文案）。
- `app/web/templates/settings/_system.html` 的说明文字；`AgentHelp/EHBot.md` 的下载来源小节；
  `AgentHelp/AGENTS.md` 里关于 Bot 20 MB 上限与 MTProto 的段落需要改写
  （协议上限仍然存在，但它不再是 EhBot 的路由理由）。

## 9. 备选方案与取舍

- **保留 Bot 下载但默认排最后**：改动最小，但 Master 的要求是移除功能，
  且保留一条永远不可用（无 token）的路径只会继续制造「亮着却点不动」的按钮。
- **用「未配置」状态隐藏按钮而不是禁用**：隐藏会让操作员无法区分「没有这个来源」
  与「页面坏了」；禁用 + 原因更清楚。
- **EH 兜底用「是否出现在字符串里」表达**：会与排序耦合，且设置页无法表达
  「排在第四但不要用」；独立开关更直白。
- **每作品级 EH 兜底开关**：多一张表与一处状态，收益不清；先做全局开关。

## 10. 回滚

- 代码回滚到迁移前的提交即可；迁移 042 只改状态与错误码，不改表结构，
  旧代码仍能读出这些行（会被当作普通已取消作业）。
- 若已升级数据库又需要恢复 Bot 下载，需要一条反向迁移把
  `PROVIDER_RETIRED_TG_BOT` 的行改回 `PENDING`；该反向迁移不在本方案范围内，
  真要做时单独提出。