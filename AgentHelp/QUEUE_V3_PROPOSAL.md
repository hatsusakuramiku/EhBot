# 方案：任务队列 v3（可观测、有超时、可调度）

**状态：待审阅（拟拆成 R107 可观测与索引、R108 调度器与状态机、R109 并发与公平、R110 保留与收口；
迁移 044–047；不推送、不提升版本号）。**

关联：R89–R101（task/attempt、操作处理器、账号接替、外部种子生命周期、种子并发）、
`app/downloads/queue.py`、`app/downloads/service.py`、`app/downloads/budgets.py`、
`app/conversion/service.py`、`app/torrent/service.py`、`app/auto_approval/sweeper.py`、
`app/db/migrations/027`–`041`、`app/api/activity.py`、`app/api/status.py`。

## 1. 目标

现在这张「队列」是一张 15 个状态的事实表、5 张触发器镜像表、3 个各带独立 1 Hz 循环的服务。
它能跑，但**没有主人、没有超时、没有退避、没有观测**——出问题时只能读日志猜。
本方案要它长成：有模型、有超时、有退避、有并发、有观测、有保留策略。
展示给操作员的 15 个词**一个都不变**。

## 2. 现状（实测）

**规模**：41 个迁移重放后 79 表 / 1 视图 / 117 触发器 / 49 索引；
`download_jobs.state` 15 个值（下载 8 + 打包 7），`queue_tasks.status` 16 个（+`REMOVED`）。

| 问题 | 证据 |
| --- | --- |
| 权威表与文档相反 | 注释说 `download_jobs` 只是 legacy 投影（`027:1`），但所有调度决策都读写它；`queue_tasks`/`queue_attempts` 完全由触发器镜像 |
| 热路径全表扫 | 认领 `service.py:1024-1033`、回收 `653-660`、看板 `_fetch_jobs 558-580`、`budgets.py:16-45` 的 `EXPLAIN` 都是 `SCAN download_jobs` + `TEMP B-TREE` |
| 缺索引 | `download_jobs` 只有 `idempotency_key`、`candidate_id`、`task_id` 三个索引，没有 `(state)`、`(state,priority)`、`(provider,state)` |
| 读放大 | `/api/v2/downloads` 每行调一次 `_get_task_sync`（9 条 SQL），`limit=50` 时 450+ 条；`/api/v1/queue` 每行 9 个子查询 |
| 没有退避 | `retry_at` 所有写入都是 `NULL`（`service.py:394/676`、`queue.py:130/163/176/420`），认领也不看它 → 失败任务按 1 秒一轮重试 |
| 没有超时 | `stop_attempt` 无限 `await`（`service.py:703-710`）；`process_operations` 对单条操作无时限；`queue_removals` 一条卡住永久封锁该作品（`archived.py:822-824`、`029:69-81`） |
| 操作永不失败 | `operation_error` 只写 `error_code`，`status` 保持 `PENDING`（`queue.py:58-65`）→ 该任务后续所有命令被 `OPERATION_IN_PROGRESS` 永久拒绝（`queue.py:492-496`） |
| 两套操作循环 | `service.py:820-836` 与 `connections/service.py:185-201` 并发消费同一批操作 |
| 并发 = 1 | 下载 worker 认领后 inline `await` 到结束（`service.py:838-867`），打包同理（`conversion/service.py:1073-1104`） |
| 深度不可见 | 页头计数是 `len(list_active_jobs())` 而该查询 `LIMIT 50`（`service.py:481`），超过 50 恒显示 50 |
| 无保留策略 | 终态行永不删除；`work_command_receipts` 等四张收据表完全没有 TTL |
| 死分支 | `queue_operations.action` 从不会写入 `retry`/`restart`，`finish_operation` 里对应三段逻辑不可达 |

## 3. 目标模型

### 3.1 四张表各司其职

| 表 | 职责 | 现状 |
| --- | --- | --- |
| `queue_tasks` | 一段工作的身份（作品槽、revision、generation、priority） | 已有，被触发器镜像 |
| `queue_attempts` | 一次执行（run）：谁、什么时候、结果 | 已有 |
| `queue_steps`（新） | 执行内的阶段：`resolve / transfer / verify / unpack / pack / publish`，带起止时间 | R108 新增 |
| `queue_waits`（新） | 在等外部世界的某件事：种子做种、等凭据、等操作员确认 | R104 已建，R108 接第二批使用者 |

**本轮不合并持久状态**（决策点 D1-A）：先把「每个状态都有主人、有超时、有出口」做完，
把 15 个状态合并成 8 个是另一场迁移，等前面验收完再单独提。
但 `queue_steps` 与 `queue_waits` 让「等待」变成一类可查询的事实，
`WAITING_TORRENT` 与 `CONVERSION_WAITING_*` 的未来合并因此不需要再改语义。

### 3.2 每个状态的主人（R108 完成后）

| 状态 | 谁推进它 | 超时 / 出口 |
| --- | --- | --- |
| `PENDING` / `CONVERSION_PENDING` | 认领循环 | 超过准入上限时不再入队（可见原因） |
| `DOWNLOADING` / `CONVERSION_RUNNING` | worker 执行 + 心跳 | 租约 120 s；进程崩溃由回收处理 |
| `WAITING_TORRENT` | 15 s 轮询 | 24 h 无进展 → 需干预（`TORRENT_NO_PEERS`），手动切源或取消 |
| `WAITING_CONFIRMATION`（R104 新增） | 操作员 | 30 天未处理进「长期未处理」提示，不自动取消 |
| `CONVERSION_WAITING_VOLUMES/PASSWORD/PATH` | 操作员 | 允许 `requeue`（新增），不再只能重新入队 |
| `PAUSED` | 操作员 | 无超时（设计如此） |
| `STOPPING` | 操作处理器 | `queue_stop_deadline_seconds`（默认 180 s）→ `STOP_UNCONFIRMED` + 需干预 + 「强制释放」 |
| 终态五种 | — | 保留 `queue_history_retention_days` 天后归档 |

### 3.3 状态转移表（测试对象）

新增一张显式表 `TRANSITIONS: dict[(state, action), state]`（`app/downloads/transitions.py`），
把所有合法转移与拒绝原因集中声明；测试遍历 `states × actions` 的笛卡尔积，
断言每个组合「要么转移、要么给出结构化拒绝码」。现在这类缺失只能靠人读代码发现
（`CONVERSION_WAITING_*` 不可 retry、`PAUSED` 只能从 `PENDING` 进入，都是这么漏出来的）。

## 4. 超时、重试与退避

| 场景 | 现在 | 目标 |
| --- | --- | --- |
| 下载/打包失败重试 | 无退避，1 Hz | `retry_at = now + backoff(attempt)`，序列 30 → 60 → 120 → 300 s（封顶）±20% 抖动；认领 SQL 增加 `retry_at IS NULL OR retry_at <= CURRENT_TIMESTAMP` |
| 操作处理失败 | 只写错误码，永不失败 | `queue_operations` 增 `attempts`、`next_retry_at`、`deadline_at`；退避 30/120/600，5 次后 `status='FAILED'` 并解除该任务的命令冻结，同时进需干预 |
| `STOPPING` | 无限等待 | 截止时间到期 → `STOP_UNCONFIRMED`，槽位标记为隔离但**可见**，提供「强制释放」（写审计，不静默） |
| `queue_removals` | 一条卡住永久封锁 | 重试 + 退避 + 「强制完成」；`queue_blocked_candidates` 只封锁 60 分钟内的进行中移除 |
| 种子等待 | 无超时 | `queue_waits(kind='torrent_seeding', deadline_at=+24h)` → 需干预 |
| 手工添加意图 | 固定 60 s、无上限 | 指数退避 + 上限后进需干预 |
| 准入 | 无 | `queue_admission_limit`（默认 500）：超限时自动审批停止入队，工作台说明原因 |

所有阈值都落设置项（`archive_settings` + `settings_field_scopes` 登记），保存即生效，
读取时 clamp 到安全范围。

## 5. 调度器：一个循环

新增 `app/runtime/supervisor.py`：

- 注册表 `(name, interval, jitter, timeout, run_now)`，一个 `asyncio.Task` 串行驱动。
- 每个作业记录 `last_run`、`next_run`、`runs`、`failures`、`last_error`；失败按指数退避重排。
- 现在散落在各处的 11 个循环全部注册进来：下载 worker、队列操作、打包 worker、
  自动审批 sweeper、元数据抓取、种子轮询、TG 摄入、账号操作、AI 网络操作、
  工具链操作、会话心跳。
- 删除账号路径里的第二套 `process_queue_operations`（`connections/service.py:185-201`），
  操作处理器只有一个 owner。
- `GET /api/v1/runtime` 返回每个作业的状态；运行日志页新增「后台作业」筛选。
- 单个作业抛异常不再只写一行日志：记入注册表，连续失败 3 次进需干预横幅。

## 6. 并发与公平（R109）

- worker 从「认领 → inline 等结束」改为「认领 → spawn → 结算」，等待不再阻塞认领。
- 槽位：全局 `download_concurrency`（默认 2，1–8）、`pack_concurrency`（默认 1，1–4）、
  已有 `torrent_concurrency`（默认 3，1–16）、每账号 1（沿用现有账号串行约束）。
- 公平：按 provider 做赤字轮转（deficit round-robin），优先级只在 provider 内部生效；
  等待超过 30 分钟的任务提一级（老化），防「一个 EH 长任务饿死一队 Telegram」。
- 计数一致性：槽位计数以数据库为准（`SELECT count(*) ... WHERE state IN (...)`，走新索引），
  内存信号量只做快速拒绝；进程重启后从数据库恢复。
- 降低并发数不打断在跑的任务，只限制后续认领；提高并发数无需重启。

## 7. 读模型与索引（R107，迁移 044）

```sql
CREATE INDEX IF NOT EXISTS dl_state_priority ON download_jobs(state, priority, id);
CREATE INDEX IF NOT EXISTS dl_provider_state ON download_jobs(provider, state);
CREATE INDEX IF NOT EXISTS dl_retry_at ON download_jobs(retry_at) WHERE retry_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS op_status_created ON queue_operations(status, created_at);
CREATE INDEX IF NOT EXISTS att_open ON queue_attempts(task_id) WHERE finished_at IS NULL;
CREATE INDEX IF NOT EXISTS task_kind_status ON queue_tasks(kind, status, priority);
```

- `_fetch_jobs`（`service.py:558-580`，每行 9 个子查询）改成一条 CTE/JOIN；
  `/api/v2/downloads` 不再每行调 `_get_task_sync`。
- `budgets.local_available` / `remote_available`（`budgets.py:16-45`）改成计数查询。
- 新增**语句预算测试**：用 `sqlite3.Connection.set_trace_callback` 计数，
  `/api/v1/queue ≤ 6`、`/api/v2/downloads ≤ 3`、`/activity` 整页 ≤ 10；
  再加 `EXPLAIN QUERY PLAN` 断言：认领/回收/看板三条查询不得出现
  `SCAN download_jobs` 与 `USE TEMP B-TREE FOR ORDER BY`。

## 8. 可观测性

`queue_snapshot` 扩容（都是附加字段，旧客户端不受影响）：

| 字段 | 含义 | 来源 |
| --- | --- | --- |
| `depth` | 各状态条数 | 一条 `GROUP BY state` |
| `total` / `truncated` | 真实总数与是否被截断 | 替代现在静默的 `LIMIT 50` |
| `oldest_pending_age` | 最老排队时长 | `MIN(created_at) WHERE state='PENDING'` |
| `throughput_24h` | 24 小时完成/失败数 | 终态行的 `updated_at` |
| `stuck[]` | 超过阈值的状态与原因 | 超时检测结果 |
| `waits[]` | 未解决的等待（种子/凭据/确认） | `queue_waits` |
| `steps` | 每条作业的阶段与耗时 | `queue_steps` |

新增 `GET /api/v1/queue/metrics`（与 `/api/v2/queue/metrics`）：
深度、最老、吞吐、各 step 的 p50/p95、重试率、等待分布、数据库体积与 Top 5 增长表。
页面：活动页顶部一行「队列体检」（深度 / 最老 / 24h 完成 / 卡住），工作台把它做成第一块面板。

## 9. 保留与体积（R110，迁移 047）

- 收据类全部加 TTL：`work_command_receipts`、`work_review_refusals`、`work_review_batches`、
  `settings_command_receipts`、`queue_command_receipts` 统一 7 天，由调度器清理。
- 终态任务保留 `queue_history_retention_days`（默认 180）后归档为
  `data/archive/queue-YYYYMM.jsonl` 再删除；`review_actions` 审计行不动。
- 每周 `PRAGMA optimize` + `incremental_vacuum`；设置 › 系统显示数据库体积、
  行数、Top 5 增长表。

## 10. API 契约

- `/api/v1/*` 保持兼容：15 个展示词与现有字段不变，只**新增**字段。
- 新增命令（全部走幂等收据 + CSRF + 审计）：
  - `POST /api/v1/jobs/{id}/release`（强制释放卡住的槽位）
  - `POST /api/v1/jobs/{id}/requeue`（`CONVERSION_WAITING_*` 用）
  - `POST /api/v1/jobs/{id}/confirm-pages`（R104 已定义）
- `GET /api/v1/runtime`、`GET /api/v1/queue/metrics` 为新增只读端点。
- 破坏性变更为零；`queue_operations.status='FAILED'` 是新增取值，旧客户端会把它当作未完成，
  故 `pending_operations` 查询同时排除 `COMPLETED`/`FAILED` 即可（现有代码已经这么写）。

## 11. 测试计划

单位：

1. 转移表穷举：`states × actions` 全覆盖，断言拒绝码。
2. 退避序列：`retry_at` 计算、抖动范围、封顶。
3. 超时判定：`STOPPING` / `WAITING_TORRENT` / `queue_removals` 各自的到期行为。
4. 槽位与赤字轮转：给定队列顺序，断言认领顺序与并发上限。

集成：

5. 四种「有进无出」各一条收敛测试（操作失败→FAILED、removal 强制完成、
   `STOPPING` 到期→强制释放、`CONVERSION_WAITING_*` →requeue）。
6. 调度器：注册 11 个作业、单次 tick、异常退避、`/api/v1/runtime` 输出。
7. 语句预算：`set_trace_callback` 计数；`EXPLAIN` 三条热查询无全表扫。
8. 深度与截断：120 条 `PENDING` 时 `total=120`、`truncated=true`、`depth` 正确。
9. 保留：伪造 200 天前的终态行 → 归档文件生成、行删除、审计不变。
10. 兼容：`/api/v1` 的 15 个展示词与字段集合与迁移前一致（快照对比）。

回归：

11. 现有队列相关测试（约 40 个文件）按新契约更新；`tests/integration/test_worker_sessions.py`、
    `test_queue_budgets.py`、`test_artefact_pipeline.py` 为重点。

## 12. 风险与回滚

- **迁移风险**：044 只加索引，045 只加表与列、不改旧列，047 只删旧行；都可单独回滚。
- **调度器收敛**：11 个循环合成一个，任一时序假设错了会影响全站后台行为。对策：
  每个作业保留独立超时与独立异常边界；先在测试里跑通「单作业失败不影响其它作业」。
- **并发 > 1**：SQLite 单写者，写事务必须短；所有执行路径已有 `BEGIN IMMEDIATE` 短事务约定，
  R109 只把「等待网络」移出事务，不改变写模型。
- **回滚**：回退提交即可；044–047 的新表与索引对旧代码无影响（旧代码不读它们）。

## 13. 分期

| 期 | 范围 | 迁移 |
| --- | --- | --- |
| R107 | 索引、单查询读模型、语句预算测试、`queue_snapshot` 扩容、队列体检面板 | 044 |
| R108 | supervisor、操作超时与 `FAILED`、`STOPPING` 期限与强制释放、种子等待、`retry_at` 退避、`queue_steps` | 045 |
| R109 | 并发槽位、赤字轮转、准入上限、设置项与设置页 | 046 |
| R110 | 保留策略、归档清理、`optimize`/`incremental_vacuum`、数据库体积面板 | 047 |

## 14. 备选方案与取舍

- **直接换 SQLite 之外的消息队列（Redis/RQ/Celery）**：多一个进程与一份状态，
  与「单容器、SQLite WAL」的部署形态冲突；现有操作语义（原子收尾、幂等收据）也要重写。
- **一次把 15 个状态合并成 8 个**：收益是模型干净，代价是迁移 + 模板 + API + 测试全动；
  在「每个状态有主人」之前做这件事，只是把问题换个地方藏。
- **只加索引不改调度**：能解决 1 Hz 全表扫的性能，但四种死路和不可观测依旧存在。
- **把等待全部交给独立线程/服务**：等价于自建 saga 引擎，成本远超收益。