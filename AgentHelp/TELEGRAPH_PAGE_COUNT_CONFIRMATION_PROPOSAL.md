# 方案：预览页页数不一致改为「挂起 + 人工确认」

**状态：已批准、实施并本地提交（R104 / schema043；项目版本保持 0.3.0rc14）。**

关联：R2（缩略图与产物）、R51/R62（元数据来源）、R86（实时状态）、
`app/telegraph/service.py`、`app/downloads/service.py`、`app/downloads/models.py`、
`app/api/status.py`、`app/config.py`、`app/web/templates/settings/_archive.html`。

## 1. 需求

预览页（telegra.ph / graph.org）的实际图片数量，允许与元数据里的 `Pages` 不一致，
但这种不一致不能由系统替操作员决定，必须**挂起并等人工确认**后才能继续。

## 2. 现状（代码事实）

- `TELEGRAPH_REQUIRE_FILECOUNT_MATCH` 是 env 布尔值，默认 `true`（`app/config.py:84`、`136-138`；
  `.env.example` 同样为 `true`），构造 `TelegraphService` 时传入
  （`app/wiring.py:505-506`）。
- 校验点在两处：抓取前 `_check_page_count`（`app/telegraph/service.py:160-168`），
  抓取后再比一次（`119-124`）。不一致就抛 `TELEGRAPH_PAGE_COUNT_MISMATCH`
  （`170-181`），文案是「预览页只有 X/Y 页，请补充其余预览链接」。
- 下载侧把这个错误码归进 `NEEDS_INFO_DOWNLOAD_ERRORS`（`app/downloads/models.py:100-102`），
  `_mark_job_failed_sync` 因此把候选置为 `NEEDS_INFO`、作业置 `FAILED`
  （`app/downloads/service.py:1479-1496`）。
- 结果是**没有出口**：作业已判失败，候选在「待补充」里，除了人工补链接没有任何
  「就这样继续」的路径；而现实中页数偏差多数是元数据 `Pages` 本身不准。

## 3. 目标：三态策略

新增存储设置 `telegraph_page_count_policy`：

| 值 | 行为 |
| --- | --- |
| `strict` | 与今天完全一致：不一致即 `FAILED` + 候选 `NEEDS_INFO` |
| `confirm`（默认） | 不一致时**挂起**作业，等工作台上的人确认后才继续 |
| `ignore` | 不校验，直接下载；差异写进 `download_jobs.details_json` 供事后核对 |

- 读取优先级：存储值 → `TELEGRAPH_PAGE_COUNT_POLICY`（新 env，默认 `confirm`）→ `confirm`。
- 旧布尔 `TELEGRAPH_REQUIRE_FILECOUNT_MATCH` 降级为兼容输入：`true` 映射 `strict`、
  `false` 映射 `ignore`，并在 `docs/USAGE.md` 标注「已弃用，请改用三态设置」。
  两者同时存在时以三态设置为准。
- 元数据没有 `Pages` 时不校验（三种策略一致）。

## 4. 作业状态与等待模型

### 4.1 新状态

`download_jobs.state` 增加 `WAITING_CONFIRMATION`：

- 进「需干预」组；中文标签「待确认页数」；`live = False`（不会自己往前走）。
- 不占下载槽（`ACTIVE_DOWNLOAD_STATES` 不包含它），与 `WAITING_TORRENT` 同族。
- 候选保持 `PROCESSING`（作业仍然开着），不转 `NEEDS_INFO`。

`app/api/status.py` 同步改动：`DOWNLOAD_STATUS` 增一项、`ATTENTION_STATUS` 增
`PAGE_COUNT_MISMATCH`（「页数不一致」）、`queue_group` 归 `attention`。
`app/downloads/models.py` 的 `OPEN_DOWNLOAD_STATES` 增该项。

### 4.2 等待行（迁移 043）

```sql
CREATE TABLE queue_waits (
    wait_id      TEXT PRIMARY KEY,
    task_id      TEXT NOT NULL,
    kind         TEXT NOT NULL,
    detail_json  TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deadline_at  TEXT,
    resolved_at  TEXT,
    resolved_by  TEXT
);
CREATE UNIQUE INDEX queue_wait_open ON queue_waits(task_id, kind)
    WHERE resolved_at IS NULL;
CREATE INDEX queue_wait_task ON queue_waits(task_id, created_at);
```

`kind='operator_page_count'`，`detail_json = {"found": 18, "expected": 22, "stage": "preflight|fetch"}`。
这张表是 R108「等待收敛」的通用载体，R104 先按最小字段实现。

同时登记设置作用域（沿用 041 的写法）：

```sql
INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('archive_settings', 'telegraph_page_count_policy', 'telegraph')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;
```

## 5. 流程

1. 作业被认领，进入预览页下载分支。
2. `TelegraphService` 按策略校验：
   - 一致 → 照常下载。
   - 不一致且 `confirm` → 抛出携带 `found` / `expected` 的结构化错误。
3. `DownloadService` 捕获后不开失败事务，改为 `_park_for_page_confirmation`：
   同一事务内写 `queue_waits` 一行、把作业置 `WAITING_CONFIRMATION`、
   `queue_tasks.revision + 1`（乐观并发）、发布 `EVENT_DOWNLOAD`、写一条
   `download_page_count_mismatch` 日志。
4. 操作员在作品详情页或活动页看到「预览页 18 / 元数据 22 页」与两个按钮：
   - **继续下载（仅本次）**
   - **改用其他来源**
5. 继续 → `POST /api/v1/jobs/{job_id}/confirm-pages`：
   校验 `task_id` 与 `expected_revision`、写等待行 `resolved_at/resolved_by`、
   把 `{found, expected, by, at}` 记进 `download_jobs.details_json.page_count_override`、
   作业回到 `PENDING`、写一条幂等收据。
6. 再次认领时，`page_count_override` 命中则本次跳过页数校验（只跳过这一次）；
   抓取结束若仍少页，按同一流程**再挂一次**（新的等待行，新计数），不再转 `NEEDS_INFO`。
7. 「改用其他来源」复用现有取消 + 换源路径：作业 `CANCELLED`、
   等待行标记为已解决（`resolved_by` 记录操作员选择）、候选按换源结果处理。

## 6. 界面

- **作品详情页**：`WAITING_CONFIRMATION` 的作业卡片显示两个数字、两个按钮，
  按钮是普通表单（无 JavaScript 也能提交），CSRF 与 revision 走现有隐藏字段。
- **活动页**：该作业落在「需干预」分区，行内显示「18/22 页 · 待确认」，
  提供同一个确认按钮；批量条不提供该动作（计数必须逐条核对）。
- **设置 › 归档**：新增「预览页下载」小节，三态选择 + 说明；
  只读显示当前 env 上限（`TELEGRAPH_MAX_IMAGES` 等），并注明这些仍属部署配置。
- **工作台**：需干预横幅按原因汇总，新增 `PAGE_COUNT_MISMATCH` 一类。

## 7. 边界与失败模式

- 确认只对当前 attempt 有效：重试、重启、账号接替后重新校验。
- 元数据 `Pages` 被人工修改后，等待行的 `expected` 不自动变；操作员刷新页面会看到
  新数字并需重新确认（等待行以 `(task_id, kind)` 唯一，旧行先解决再建新行）。
- 产出 CBZ 的 `PageCount` 以实际页数为准，元数据 `Pages` 不改（画廊事实与产物事实分开）。
- `ignore` 下不产生等待行；差异写入 `details_json.page_count_observed` 并记日志。
- 等待行没有硬超时；超过 30 天未处理时在活动页顶部「长期未处理」提示中列出，
  不自动取消（那会替操作员做决定）。
- 并发确认：两个浏览器同时点确认，第二个因 `expected_revision` 不匹配得到
  `REVISION_CONFLICT`，页面刷新后显示已确认状态。

## 8. 测试计划

单位：

1. 三态策略解析：存储值、env 新值、旧布尔映射、两者并存时的优先级、非法值回退。
2. 页数校验函数：一致 / 少页 / 多页 / 无 `Pages` / `ignore` 五种输入。
3. 等待行的建立与解决：唯一索引约束、`(task_id, kind)` 冲突、`resolved_by` 写入。

集成：

4. `confirm` 策略下缺页：作业停在 `WAITING_CONFIRMATION`、候选仍 `PROCESSING`、
   不产生 `FAILED`、出现在需干预分组、`queue_tasks.revision` 增加。
5. 确认后继续：同一作业再次被认领、跳过校验、产出 CBZ，等待行 `resolved_at` 非空。
6. 确认后抓取阶段又少页：产生第二条等待行，计数是新的。
7. `strict` 策略：行为与迁移前完全一致（`FAILED` + `NEEDS_INFO`）。
8. `ignore` 策略：直接下载并写 `page_count_observed`。
9. 并发确认与重复提交：第二次返回 `REVISION_CONFLICT`，重复幂等键返回同一收据。
10. 迁移 043：在 042 库上建表、建唯一索引、登记作用域；重复执行幂等。

回归：

11. `tests/integration/test_telegraph_workflow.py` 的既有 4 条按新契约改写；
12. 活动页/作品详情页的 DOM 测试补一条「确认按钮提交后状态变化」。

## 9. 文档同步

- `docs/USAGE.md`：预览页章节改写（三态、确认流程、按钮位置），
  `.env.example` 增 `TELEGRAPH_PAGE_COUNT_POLICY` 并标注旧变量弃用。
- `README.md`：故障排查里「预览页缺页」的处理方式改为「在队列里确认或换源」。
- `AgentHelp/EHBot.md` 的预览页小节与 `docs/REALTIME_API.md`（新增命令与状态词）。
- `PHASES.md` 与 `progress.md` 的 R104 条目。

## 10. 备选方案与取舍

- **保留硬失败，只改文案**：改动最小，但没有解决问题——操作员仍然只能去补链接，
  而多数情况是元数据不准。
- **默认 `ignore`**：最省事，但会让「确实缺页」的作品静默入档；与需求相反。
- **用一个独立的确认表而不是 `queue_waits`**：R108 还要给 `WAITING_TORRENT`、
  `CONVERSION_WAITING_*` 建同类结构，分开建会是四张同构表；统一成一张更省。
- **把确认做成候选级一次性开关**：会让后续每次下载都跳过校验，超出「仅本次」的语义。

## 11. 回滚

- 代码回滚后，`WAITING_CONFIRMATION` 的行会落到「未知状态」分支（词汇表会以
  原始代码显示，不会崩页面），需要一条维护语句把这些作业改回 `FAILED` 并写原因。
- 迁移 043 只新增表与设置作用域，不回滚也不影响旧代码运行。