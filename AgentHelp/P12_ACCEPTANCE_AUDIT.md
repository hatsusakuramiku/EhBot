# P12 最终验收核对（2026-10-17，已完成）

最终基线：P11 已提交 `22a29468397f3cdab76f643046c03035889c272f`，版本 `0.3.0rc14`，schema `039`。P12 已在真实 Linux（Docker）和 Windows 上完成最终验收；027–039 未修改，无新迁移，不发布、不推送、不部署。本表记录实际测试结果。

## 首轮完整回归的 22 个失败

| 文件 | 失败数 | 定位与处理 |
|---|---:|---|
| `test_account_registry.py` | 1 | 后续迁移新增 recovery_count，旧 SELECT * 快照不再同宽。按旧列完整比较数据，另核对新增默认值。 |
| `test_downloaded_api_actions.py` | 6 | 旧请求缺少作品 UUID、版本和幂等键。通过公共快照读取后提交；缺失作品按共享命令返回 404。 |
| `test_ingest_followups.py` | 1 | 用新版 repository 向旧 schema 写夹具，缺少 rule_uuid。改用真实旧版 SQL 播种，仍验证升级、重启、一次判定与所有 alias 的确认。 |
| `test_logs_web.py` | 2 | 假登录字典绕过了新增会话验证，且应用未启动。启动真实应用并登录，使用有效会话直接驱动无限 SSE。 |
| `test_telegram_download_failover.py` | 2 | **产品缺陷**：retry/restart 将旧任务行改绑后，旧任务详情从该投影读不到错误码。无旧投影时从本任务最后一次 attempt 读取；完整历史快照断言保留。 |
| `test_telegraph_workflow.py` | 1 | 旧断言期待拒绝切源；当前批准合同为串行停止后切换。验证 STOPPING 时没有 B，处理停止后 A=CANCELLED/B=PENDING，重复请求仍只一个活动来源。 |
| `test_ui_shell.py` | 1 | **产品遗漏**：组件演示状态表没有 STOPPING。补枚举，保留全状态词表断言。 |
| `test_webui_operations_fix.py` | 1 | 原表单 WS 批量请求缺少作品前置条件。读取各作品版本后发送；仍核对两个不同 ID 和缺失 action 的校验。 |
| `test_review_batch.py` | 7 | 旧 FakeOrchestrator 未实现新的 review_batch 边界。改为检查原版本/key 转发、结构化拒绝、异常传播和只通知成功项。持久化规则由原有 batch/review 集成测试验证。 |

Windows 首轮修复只改 `QueueControl._get_task_sync()` 的历史错误读取和组件库状态清单。未放宽 CAS、幂等、登录或来源互斥约束，未新增迁移。

## 已核实结果

| 验证 | 结果 |
|---|---|
| 上表九个完整文件（Windows） | **141 passed，172.43s，exit 0** |
| 五个相邻审核/执行/v2 文件（Windows） | **39 passed，38.60s，exit 0** |
| 当前完整收集 | **3093 tests collected，exit 0** |
| 最终 Windows 完整回归 | **3093 passed，2040.33s，exit 0**；JUnit 3093 tests / 0 failures / 0 errors / 0 skipped |
| Linux 首轮清点（修复前） | **3090 passed，3 failed，5568.91s（1:32:48）** |
| Linux 修复后受影响三文件 | **85 passed，445.24s（7:25），exit 0** |
| **最终 Linux 完整回归** | **3093 passed，4266.07s（1:11:06），0 failed / 0 error；3/3 stages passed，exit 0** |
| Linux 托管 7-Zip 工具链 | 15/15 检查 PASS，`FAILURES: 0` |
| Linux 断网失败关闭 | PASS，`TOOLCHAIN_DOWNLOAD_FAILED` 且无半成品 |
| Linux 本机 POSIX 守护/取消入口 | **7 passed in 11.14s** |
| `compileall`、`git diff --check` | 通过 |

首轮通过的用例与定向结果不能相加冒充完整通过数。Windows 与 Linux 各是一次独立完整回归。

## Linux 验收结果（2026-10-17）

**环境。** Debian 13 开发容器（内核 6.12，4 CPU，7.7 GiB），Docker Engine 29.6.1 / 客户端 29.8.0。Windows 检查点记录的“Docker 不可用”条件已解除；未安装任何系统组件。

**路径说明。** Docker daemon 运行在本机宿主，bind mount 源按宿主路径解析：仓库在开发容器内为 `/home/coder/workspace/EhBot`，宿主为 `/root/code-server/workspace/EhBot`。`scripts/verify_docker_linux.py --offline --suite` 原样执行，仅把 mount 源和 `subprocess` cwd 映射到宿主路径；镜像、脚本正文、命令与 PASS/FAIL 判定均来自模块本身，没有改动任何检查。

**真实 Linux 7-Zip。** 容器从无 7-Zip 开始，完成摘要校验下载、版本隔离安装、幂等重装、静态二进制运行、RAR5 加密压缩包列表、真实 7z 往返和篡改载荷拒绝；断网安装以稳定错误码失败且不留下半成品。

**完整套件。** 最终结果为 **3093 passed，0 failed，0 error，1 条既有 Starlette/httpx 弃用警告**，耗时 4266.07 秒。

### Linux 首轮 3 个失败与处理

| 用例 | 原因 | 处理 |
|---|---|---|
| `test_api_domains.py::TestConvert::test_a_second_press_reuses_the_same_job` | 后台 worker 更新任务状态时，`work_version_job_update` 触发器同步推进作品版本；测试在版本推进窗口内直接二次提交，收到可重试 409 | 测试按既有 CAS 合同重读快照并重试，仍断言两次得到同一 job |
| `test_listener_delivery.py::test_bounded_raw_backlog_is_fair_and_continues_after_restart` | 3 秒清空上限只在快机器成立；本机 105 条约需 3.8 秒 | 上限改为 15 秒；交错顺序、100 条批量与重启继续断言不变 |
| `test_review_actions.py::test_archive_download_is_never_an_automatic_route` | 测试未隔离 ExHentai 元数据；启动富化调用真实 API 并写入 torrent，候选因此可路由 | 注入确定性 `exhentai_transport`（无种子）；相邻“有种子走种子”用例一并注入 |

三个失败均为测试合同或隔离缺陷，产品没有改动。修复后三个用例分别重复 3 次和 2 次稳定通过，受影响三文件 85 条全绿；未放宽 CAS、公平性、来源或 GP 约束。

**明确不在本次范围：** 真实供应商、真实数据库升级、推送、发布、部署；1C512M 低资源档、真实凭据 `docker compose up` 全链路、真机无障碍走查仍为长期未验证项。

## 接手与清理

P12 已最终验收。完整回归进程与容器均已退出；Windows 检查点及此前记录保持不变。Linux 验收使用任务独立目录 `/tmp/p12-linux` 保存日志与临时测试根，结果留痕后清理；不建立 `.scratch/`。`app/downloads/models.py` 的既有 BOM 差异继续排除，027–039 未改写。

依赖由 `uv sync --frozen --all-groups` 在容器内安装；默认系统 Python 没有 pytest，不能把导入失败误判为产品失败。Windows 采用任务独立 `--basetemp`，Linux 在容器内使用默认临时根。
