# 阶段总览（先读这里，再按需定位 `progress.md`）

`progress.md` 是逐阶段的详细实现与排障记录（5000+ 行）。本文是它的**入口索引**：
每条阶段一句话说清「做了什么、为什么」，需要细节时按“定位”列的行号跳到 `progress.md`。

维护约定：每完成一个阶段，**先在这里补一行，再去 `progress.md` 追加完整 R 条目**；
两处的 R 编号、版本与测试基线必须一致（`AGENTS.md` 的基线链是最终裁决）。
阶段验收通过后，立即检查并提交该阶段暂存更改，核实并记录提交 SHA，再进入下一阶段；仅暂存或提交失败均标「待提交」，不混入其他未完成阶段。执行细则见 `AGENTS.md` 与处理计划。

## 当前改造入口

- **P0–P8 / R95 已验收并本地提交 `89ef4b9`**：rc11/037；2687 collected only，590 个不同相关用例最终通过，未运行整库。37 blobs/空暂存区/027–037 已核实；[P8 核对](R95_COMPLETION_AUDIT.md)。
- P5=`2ea49f2`，P6=`c61af7e`；[P5 核对](R92_REQUIREMENT_AUDIT.md)、[P6 核对](R93_COMPLETION_AUDIT.md)、[P7 核对](R94_COMPLETION_AUDIT.md)。阶段验收后立即暂存代码、测试及文档并本地提交，核对 SHA 再进入下一阶段。
- **P9 / R96 已验收并本地提交 f60412b**：rc12/038，2710 collected only / 454 个不同相关用例通过；会话/心跳、周期恢复、恢复上限、独立预算与 TG 持久冷却。Linux guardian 已由 P12 在真实 Linux 实跑；[P9 核对](R96_COMPLETION_AUDIT.md)。37 blobs/空暂存区/027–038 已核实；P10–P12 均已完成验收，当前没有未验收阶段。
- **P10 / R97 committed f03c977**, **P11 / R98 committed 22a2946**, **P12 / R99 accepted** (rc14/039): shared CAS/receipts, v2/legacy mappings, native WS, conflict drafts, maintenance and manual-source convergence. The Windows full suite passed 3093; the final real Linux/Docker run passed **3093 in 4266.07s, 3/3 stages, exit 0**, including the managed 7-Zip toolchain, offline fail-closed, POSIX guardian and cancellation checks. See [P12 核对](P12_ACCEPTANCE_AUDIT.md).
- **R100 implemented and committed locally (2026-10-17):** `0.3.0rc14 / schema040` (version unchanged). External qBittorrent owns its seeds: cancel/retry/switch/remove stop only local work, existing readable infohashes are reusable, and delivered torrents leave the active queue. `TORRENT_KEEP_SEEDING`, `stop-seeding` and seed notes are removed. Targeted regression covered 16 related files (257 collected), including historical `STOPPING` cancel/retry; no full suite. See `progress.md` R100 and `TORRENT_REMOTE_LIFECYCLE_PROPOSAL.md`.
- **R101 implemented and committed locally (2026-10-18):** `0.3.0rc14 / schema041` (version unchanged). Torrent concurrency is configurable (default 3, range 1–16); one stalled/parked torrent occupies one slot instead of blocking all later EH torrents. New EhBot hashes are force-started without changing qB global queue settings or existing seeds. Targeted queue/torrent/settings/migration regression passed; no full suite. See `progress.md` R101 and `TORRENT_CONCURRENCY_PROPOSAL.md`.

### 验收前接续记录（历史快照，当前状态以上方 P12 条目为准）

- 2026-10-13：队列、多账号与共享 API 方案获批；[处理计划与接手入口](DOWNLOAD_QUEUE_AND_SHARED_API_IMPLEMENTATION_PLAN.md)。
- **P1 / R88 至 P4 / R91 已验收**：账号独立配置/凭据版本、真实停止、startup/provider/shared API/Web 登录与掩码编辑接通；每类型暂启用一个。P5–P12 未交付，接续统一去重键、多 TG、EH 池、发布恢复/心跳、全域 API 与最终验收，完整目标继续 active。
- 当前源码 **0.3.0rc7 / 030**；**2280 collected（仅收集）**；P4 十六文件 321/0 + 最后两文件 28/0，按节点取最新结果 **322 个不同用例最终通过**，两个 DOM 脚本通过，无推送/发布/部署。[R91 完成核验](R91_COMPLETION_AUDIT.md)。
- P5 / R92 与 P6 工作区进行中：未冻结 031 已接统一摄取/回填、手动原子发布、移除代次、补 gid/来源编辑持久停止，并补操作版本、共享结果/幂等重试、Web/WS 中文状态与目标处理者撤销；TG 下载绑定 observation/account。最新 **2398 collected，仅收集**，最终摄取八文件 87/0；页面/API/WS 九文件复验状态见 progress。P5 待最终合同审计，P6 来源管理/旧订阅迁移/完整监听/接替未完成；rc7 不提升，不冻结 031，无阶段提交。
- P5 后续恢复审计（2026-10-15）：持久后续意图支持 interval=0/重启，自动判定/入队/审计原子提交；修复真实入队来源停止字段及删除重加的旧判定，旧库多 alias 只决定一次。最新 **2449 collected，仅收集**；17 文件 240/0，交错文件扩展后 16/0、followups 扩展后 8/0，按节点最新共 **251 个不同用例通过**。P5 继续迁移/旧入口的逐项完成核验，仍未验收；详情见 progress 最新小节。
- P5/P6 接续（2026-10-15）：旧 APPROVED 无任务保持审批、显式入队的迁移合同通过；修复固定输入丢频道名。来源页/API 显示各账号来源，会话读取 HTTP/Bearer/WS/Web 共用账号服务，预填/批量添加/更新保留归属。当前 **2463 collect-only**，最终 14 文件 **180/0**；另六文件设置/API/WS **232/0**、此前来源/TG 三文件 **33/0**，不叠加。P6 下一步来源写入 CAS/幂等、旧订阅迁移/监听/接替；031 仍未冻结，P5/P6 未验收，见 progress 最新小节。

- P6 来源命令接续（2026-10-15）：032 单列配置版本/回执；保存/批量/会话添加的 JSON、原表单和 WS 共用短事务核心，逐项结果/墓碑恢复/旧版本拒绝及草稿保留接通。当前 **2481 collect-only**，来源与摄取/下载五文件 **64/0**，此前来源/设置/数据库/迁移五文件 **134/0**，浏览器 DOM root/proxy 通过；组间不相加。031/032 均未冻结，P5/P6 未验收；接续旧订阅迁移和完整多监听/接替，见 progress 最新小节。

- P6 旧订阅接续（2026-10-15）：033 为已导入的原 Bot/TG 用户一次性复制共享规则/墓碑，保留旧用户游标；原规则退休但保留历史引用，消息真实账号仍未知。账号启动与来源/摄取九文件 **121/0**，加强中途回滚后迁移 **7/0**；当前 **2488 collect-only**，031–033 未冻结，P5/P6 未验收。下一步监听公平/限流、持久事件与停止后接替，见 progress 最新小节。

当前接续补记（2026-10-15）：P6 沿用每账号监听，已分离接收/消费；034 为 TG 用户持久投递与游标原子提交。来源预算轮转、频道交错、独立 FloodWait/失效、历史后台恢复和真实消费/写线程退出已验证。最新 **2506 collect-only**；11 文件 **154/0**、后续 8 文件 **102/0**，最终含写线程停止的 3 文件 **59/0**，组间重叠不相加。031–034 未冻结，P5/P6 未验收；下一步 P5 最终要求/旧写入口审计及 TG 停止后串行接替，见 progress 最新小节。

P5 审计接续（2026-10-15）：新增 [要求核对表](R92_REQUIREMENT_AUDIT.md)，当前写入口已定位。复现并修复待处理的原订阅失效导致整键错误忽略；合格原输入不变，新/已保存的其他合格观察可恢复，AI 前及提交事务重查。**2511 collect-only**；最新十文件 **133/0**、随后四文件 **70/0**，组间不相加；账号失效/过期 claim 及最终验收仍待审计，P5/P6 未完成。

P5 账号/过期处理接续（2026-10-15，覆盖上行待核对项）：账号停用/删除/停止/未验证使固定输入让位，合格原输入只由原账号领取。TG 与手动摄取共用本地任务记录，过期但请求仍活着/清理中不接替；已退出或遗留 claim 可从备用观察恢复，扫描百条按账号轮转防饥饿。**2525 collect-only**；十一文件 **146/0**、扩展十三文件 **180/0**，最后两文件 **21/0**，组间不相加。031–034 未冻结，P5/P6 未验收，P6 下载串行接替及 P7–P12 继续。

P6 下载接替接续（2026-10-15）：精确 Telegram document id 匹配备用，私聊用自身观察坐标，原始/备用修订均复核。035 复用停止操作，在旧请求退出后恢复同一 task、新 attempt/独立 staging，固定有限账号池；Bot 使用自身 file_id，取消/重启/事务回滚/旧完成屏障通过。**2569 collect-only**；十二文件 **197/0**，最终 failover **11/0**，按节点最新 **198 个不同用例通过**，非最后全组重跑。031–035 未冻结，P5/P6 未验收；下一步账号生命周期触发接替、显式重试重选及全合同审计，见 progress 最新小节。

当前接续（2026-10-15，覆盖上文待实现项）：账号生命周期串行接替、显式重试不改旧任务完整快照、备用观察变更真实停止及 worker 停机清理已验证；P5 旧入口/升级回退审计见 R92_REQUIREMENT_AUDIT。P7 036 仅公平轮询基础。**2593 collect-only**；最新 TG/账号/队列等十三文件 **221/0**，历史快照加强 **2/0**，P5 十八文件 **248/0** 与最后三文件 **40/0**，按节点最新共 **445 个不同用例通过**，非一次整组/整库运行。P5/P6/P7 未验收，031–036 未冻结，rc7/030 不提升；接续按处理计划快速接手表。

P6/P7 元数据接续（2026-10-15）：监听/旧订阅/来源/API 八文件 95/0，EH 串行后监听/来源六文件 81/0。P7 已接匿名 gdata 不借账号、批量不重复公共请求、036 有限认证元数据操作/尝试、固定备用顺序及成功租约随写入；同账号本进程串行。十七文件 215/0，后续六文件 82/0，最终两文件 21/0，本轮按最新节点共 309 个不同用例通过；**2610 collect-only**。能力/冷却/共享退避、收费意图/独立归档 attempt/未知查回、种子认证与崩溃恢复待完成；P5/P6/P7 未验收，031–036 未冻结，下一步按计划快速接手表，不重做已通过合同。

## 一、v1 实现阶段（2026-08-19 ～ 2026-08-22，重构前）


| 阶段 | 一句话 | 定位 |
|------|--------|------|
| 需求与计划 | 收敛 Telegram / ExHentai / CBZ / Docker 需求，产出 `EHBot.md`、`DEVELOPMENT_PLAN.md` | `progress.md:3` |
| 基础与持久化 | Python 3.12 + FastAPI + SQLite WAL、引导管理员、CSRF、登录锁定、健康检查、Docker | `progress.md:59` |
| 外部连接 | Token-only Bot API 轮询、ExHentai Cookie 校验、凭据私有文件、连接管理页 | `progress.md:76` |
| 候选摄取与审核队列 | Update 归一化、媒体组/回复合并、ACCEPT/IGNORE、候选队列与详情页、来源白名单 | `progress.md:101` |
| 审核动作与元数据编辑 | 通过/驳回/待补充、字段手改与来源标注 | `progress.md:125` |
| Telegram 媒体下载 | Bot API 下载、持久化任务、worker 认领与租约 | `progress.md:172` |
| ZIP→CBZ 与 ComicInfo | 流式转换、ComicInfo.xml 映射 | `progress.md:225` |
| ExHentai 元数据与归档 | gdata 元数据、HTML 回退、汉化标签、原档下载 | `progress.md:265` |
| 元数据规则过滤 | 按标签/语言/类别/评分在来源层过滤 | `progress.md:301` |
| 下载来源链四步 | Telegram → EH 种子 → telegra.ph 预览页；每步一个提交 | `progress.md:846` |
| 归档处理与 7-Zip | 可扩展归档后端、安全门禁、工具链托管 | `progress.md:584` |
| 运营者缺陷修复 | 历史页、自动打包、正则自动审批、手工加任务等 | `progress.md:1159` |

## 二、v2 重构（R0 起，`progress.md:1225` 之后）

R7 已随范围收窄删除；编号不重用，故从 R6 直接到 R8。

| R | 版本 / 日期 | 一句话 | 基线 | 定位 |
|---|-------------|--------|------|------|
| R0 | 2026-08-25 | 重构基线校准：真实基线 439（旧文档写 427），脚手架与规范 | 439→481 | `progress.md:1227` |
| R1 | 2026-08-25 | JSON API 层 + 共享审核编排；`main.py` 拆分起步 | 481→524 | `progress.md:1280` |
| R2 | 2026-08-25 | 封面缩略图服务；顺带修 `artifacts.size_bytes` 存成页数的旧缺陷 | 524→569 | `progress.md:1329` |
| R3 | 2026-08-26 | 设计系统与共享组件（`ui.css` / `components/ui.html` / `/ui-kit`） | 569→592 | `progress.md:1398` |
| R4 | 2026-08-26 | 活动域：队列 / 打包 / 历史三 Tab | 592→635 | `progress.md:1479` |
| R5 | 2026-08-26 | 候选域与审核流：六 Tab、封面网格、批量条、字段抽屉 | 635→663 | `progress.md:1566` |
| R6 | 2026-08-26 | 统一作品详情 `/works/{id}` 与生命周期时间线 | 663→708 | `progress.md:1641` |
| R8 | 2026-08-27 | 设置域收敛：八个 Tab 聚合一页 | 708→809 | `progress.md:1712` |
| R9 | 2026-08-27 | 收尾切换：旧页/旧模板清理、部署缺口（`THUMBNAILS_ENABLED`、`APP_SECRET_KEY`） | 809→820 | `progress.md:1796` |
| R10 | 2026-08-28 | 已下载域（§1.3.1）：清单 + 批量打包/移除/重下 + 单件改名 | 820→866 | `progress.md` 见 R10 |
| R11 | 2026-08-29 | 归档路径可控：详情页钉路径、批量按模板重算、路径钉表 | — | `progress.md:2081` |
| R12 | v0.2.3 · 2026-08-29 | 日志管线：脱敏、JSON 格式、保留策略 | — | `progress.md:2260` |
| R13 | v0.2.4 · 2026-08-29 | 打包失败可读日志 + 三级日志设置 | — | `progress.md:2371` |
| R14 | v0.2.5 · 2026-09-03 | 复审：日志字段白名单、安全头、连接生命周期 | — | `progress.md:2471` |
| R15 | v0.2.6 · 2026-09-04 | 四个运营者缺陷 + 无障碍审查整改 | — | `progress.md:2615` |
| R16 | v0.2.7 · 2026-09-05 | 三个“出不去”的状态 + 一个说谎的表单 | — | `progress.md:2807` |
| R17 | v0.2.8 · 2026-09-05 | 运行日志页 `/logs`（SSE、级别下限、缓冲区+文件） | — | `progress.md:2969` |
| R18 | v0.2.9 · 2026-09-05 | `box-sizing` 缺失导致输入框溢出，连带网格/换行修复 | — | `progress.md:3139` |
| R19 | v0.2.10 · 2026-09-06 | 六个运营者缺陷（就绪看产物、先取元数据、条件行数等） | — | `progress.md:3241` |
| R20 | v0.2.11 · 2026-09-07 | 全站 HTMX 局部刷新与两个顺序缺陷 | — | `progress.md:3419` |
| R21 | 2026-09-08 | WebUI 日志等级 + UTC 日志分流 | — | `progress.md:3539` |
| R22 | v0.2.12 · 2026-09-09 | Windows 便携式托管 7-Zip | — | `progress.md:3547` |
| R23 | v0.2.13 · 2026-09-12/16 | 详情页导航与人工补料；审批一次性门 | — | `progress.md:3555` |
| R24 | 2026-09-19 | 自动审批 DSL 重写为纯类 SQL + 逐条大小写开关 | — | `progress.md:3576` |
| R25 | 2026-09-19 | 归档路径规则：按条件匹配路径模板 | — | `progress.md:3598` |
| R26 | 2026-09-21 | 换页后确认弹窗不关闭 | — | `progress.md:3612` |
| R27 | 2026-09-25 | 归档路径预填 + 一键重新归档 | — | `progress.md:3631` |
| R28 | v0.2.17 · 2026-09-26 | AI 供应商：多供应商、多 Key 轮询、主力+备用链 | — | `progress.md:3739` |
| R29 | v0.2.18 · 2026-09-26 | AI 路径决策接入：来源、prompt、指纹缓存、回退 | — | `progress.md:3817` |
| R30 | v0.2.19 · 2026-09-26 | AI 整库重排：只移动不重打包、强制、试跑、并发/流式 | — | `progress.md:3921` |
| R31 | v0.3.0rc1 · 2026-09-26 | AI 供应商按 AstrBot 重写：两层管理 + 全局链 + 页面覆盖 | — | `progress.md:4007` |
| R32 | v0.3.0rc1 · 2026-09-26 | 识别藏在 HTTP 200 里的供应商错误（MiniMax） | — | `progress.md:4081` |
| R33 | v0.3.0rc1 · 2026-09-26 | 被拒 API 请求一条日志定位 | — | `progress.md:4121` |
| R34 | v0.3.0rc1 · 2026-09-26 | 已下载页分区参数发成 dict；「待打包」撞名拆分 | — | `progress.md:4159` |
| R35 | v0.3.0rc1 · 2026-09-27 | 路径长度上限交给运行环境文件系统 | — | `progress.md:4217` |
| R36 | v0.3.0rc1 · 2026-09-27 | 真正安装 7-Zip 工具链；修两个只在 Windows 过的用例 | — | `progress.md:4271` |
| R37 | v0.3.0rc1 · 2026-09-28 | EH 原档偶发存成网页：链接认错 + 不验真身 | — | `progress.md:4310` |
| R38 | v0.3.0rc1 · 2026-09-29 | 验证码被判过期：取码与登录必须同一会话 | — | `progress.md:4367` |
| R39 | v0.3.0rc1 · 2026-09-29 | 来源按钮对已完成下载是空操作，重试不生效 | — | `progress.md:4408` |
| R40 | v0.3.0rc1 · 2026-09-29 | 仅 TG 账户也能自动摄取；下载来源优先级可配 | — | `progress.md:4466` |
| R41 | v0.3.0rc1 · 2026-09-30 | 合并候选撞外键导致服务起不来（AI 缓存级联） | — | `progress.md:4536` |
| R42 | v0.3.0rc1 · 2026-09-30 | MTProto 失败自述原因；重下失败不删旧原档 | — | `progress.md:4595` |
| R43 | v0.3.0rc1 · 2026-09-30 | 冷会话先补会话列表再解析频道 | — | `progress.md:4655` |
| R44 | v0.3.0rc1 · 2026-09-30 | 来源可读性只检测一遍，不在每轮重试 | — | `progress.md:4704` |
| R45 | v0.3.0rc1 · 2026-09-30 | 大文件下载改调真实 Telethon 接口，兜底自述 | — | `progress.md:4761` |
| R46 | v0.3.0rc1 · 2026-09-30 | 长传输独立客户端；Telethon 重试耗尽译成可重试原因 | — | `progress.md:4840` |
| R47 | v0.3.0rc1 · 2026-09-30 | 压缩率门禁只拦识别不出是图片的成员 | — | `progress.md:4925` |
| R48 | v0.3.0rc1 · 2026-09-30 | 7z/rar 按压缩块判比例，触发时才读成员头 | — | `progress.md:5003` |
| R49 | v0.3.0rc1 · 2026-09-30 | 来源规则可读账户会话列表，选一个预填表单 | 1575 | `progress.md:5077` |
| R50 | v0.3.0rc2 · 2026-10-01 | 彻底删除、解析规则页、AI 候选判定、来源批量 | 1650 | `progress.md:5146` |
| R51 | v0.3.0rc2 · 2026-10-01 | 内置解压器读不了的加密 ZIP 回退到 7-Zip；修旧式 `.rNN` 分卷发现与跨挂载打包；补齐 RAR 实测 | 1672 | `progress.md:5264` |
| R52 | v0.3.0rc2 · 2026-10-03 | 手机底栏直连（删抽屉）、卡片全量中文标签、来源纳入搜索 + 自定义排序、AI 总开关与每功能模型链 | 1690 | `progress.md:5356` |
| R53 | v0.3.0rc2 · 2026-10-03 | 移动端鉴权 B1：凭据表 `023`、密码登录换令牌、Bearer 通道、共享登录锁定 | 1728 | `progress.md:5461` |
| R54 | v0.3.0rc2 · 2026-10-03 | 移动端鉴权 B2：密码库单 API Key 面板（明文只显示一次）、令牌有效期可调 | 1741 | `progress.md:5518` |
| R55 | v0.3.0rc3 · 2026-10-04 | 发布：版本提升到 `v0.3.0rc3`，构建并推送 `latest` 镜像（无代码/测试变化） | — | `progress.md:5547` |
| R56 | 2026-10-04 | 清理收口：删死代码 `reference.py`、移除 `httpx2`、补 `THUMBNAILS_ENABLED`、AI 链错误码去路径化 | — | `progress.md:5569` |
| R57 | 2026-10-06 | 修复 Web 登录表单被 API 同名 `login` 路由劫持（R53 回归）：API 侧改名 `api_login`/`api_logout`/`api_batch_review` | 1741→1743 | `progress.md:5598` |
| R58 | 2026-10-06 | 自动审批规则增加「自动驳回」动作，与「自动通过」共用同一规则池与优先级 | 1743→1752 | `progress.md:5647` |
| R59 | 2026-10-07 | 按画廊 ID 去重：摄取闸门忽略重复作品、无 ID 候选不被自动规则处理、已下载页一键去重 | 1752→1775 | `progress.md:5710` |
| R60 | 2026-10-08 | 手动添加判重（画廊 / 磁链 409）、自动决策的匹配详情、预览链接里的画廊 ID | 1775→1792 | `progress.md:5787` |
| R61 | 2026-10-08 | 搜索与过滤语法 `$tag:%ntr%$`：分段退化、chips、点标签即过滤、`status:`/`source:` | 1792→1850 | `progress.md:5851` |
| R62 | 2026-10-11 | 作品标题只来自画廊元数据：无标题进「待补充」、独立抓取 worker、启动一次性维护 | 1850→1871 | `progress.md:5945` |
| R63 | 2026-10-11 | 手动添加改造：仅 Eh 链接、先真拉一次验证再建行、未配置连接硬挡 | （并入 R62） | `progress.md:6013` |
| R64 | 2026-10-11 | 移动端 API 补口 ①：`/api/v1/candidates/batch` 接受 `delete` / `delete-files`（与网页 `batch-review` 同构） | 1871→1875（+4；受触文件 119 条已验，全量留发布前） | `progress.md:6064` |
| R65 | 2026-10-11 | 移动端 API 补口 ②：`POST /api/v1/works/{id}/requeue`（复用 `ReviewService.requeue_candidate`） | +3（同上，未跑全量） | `progress.md:6099` |
| R66 | 2026-10-11 | 移动端 API 补口 ③：手动添加抽成共享模块 `app/candidates/manual.py` + `POST /api/v1/candidates/manual` | +4（同上，未跑全量） | `progress.md:6128` |
| R67 | 2026-10-11 | 移动端 API 补口 ④-1：`PUT /api/v1/settings/connections`（连接区写入；`system` / `passwords` 留 R68 / R69） | +5（同上，未跑全量） | `progress.md:6165` |
| R68 | 2026-10-11 | 移动端 API 补口 ④-2：`PUT /api/v1/settings/system` + 抽共享运行时刷新器 `app/settings/runtime.py`（`passwords` 留 R69） | +5（同上，未跑全量） | `progress.md:6209` |
| R69 | 2026-10-11 | 移动端 API 补口 ④-3：`PUT /api/v1/settings/passwords`（归档密码 + API Key；四期收官） | +6（同上，未跑全量） | `progress.md:6244` |
| R70 | 2026-10-11 | 动作面补口 ①：`POST /api/v1/works/{id}/needs-revision` + `/convert`（复用 `ReviewService` / `ConversionService`） | +10（同上，未跑全量） | `progress.md:6285` |
| R71 | 2026-10-11 | 动作面补口 ②：`POST /api/v1/works/{id}/fetch-metadata`（复用 `ExHentaiService.fetch_metadata_for_candidate`） | +3（同上，未跑全量） | `progress.md:6334` |
| R72 | 2026-10-11 | 动作面补口 ③：`POST /api/v1/works/{id}/sources/{provider}`（五个来源，一律 `redownload=True`） | +6（同上，未跑全量） | `progress.md:6372` |
| R73 | 2026-10-11 | 动作面补口 ④：`POST /api/v1/downloaded/{id}/rename`（改名 / 移动，可选 `repack`） | +7（同上，未跑全量） | `progress.md:6402` |
| R74 | 2026-10-11 | 设置写入 ①：来源规则 —— 抽共享 `app/settings/sources.py` + `POST /settings/sources` + `PUT /settings/sources/batch` | +12（同上，未跑全量）；网页 103 条回归全绿 | `progress.md:6447` |
| R75 | 2026-10-11 | 设置写入 ②：解析规则 —— 抽共享 `app/settings/forms.py` + `app/settings/parse.py` + `PUT /settings/parse`、`POST /settings/parse/reset`、`PUT /settings/parse/ai` | +7（同上，未跑全量）；网页 103 条回归全绿 | `progress.md:6497` |
| R76 | 2026-10-11 | 设置写入 ③：自动审批 —— 抽共享 `app/settings/auto_approval.py` + 规则 CRUD / 试跑 / 启停四个路由 | +10（同上，未跑全量）；自动审批既有 38 条回归全绿 | `progress.md:6548` |
| R77 | 2026-10-11 | 设置写入 ④：归档与工具 —— 抽共享 `app/settings/archive.py` + torrent / torrent-test / limits / auto-pack 四个路由 | +6（同上，未跑全量）；网页 103 条回归全绿（并抓到一处 import 漏删） | `progress.md:6607` |
| R78 | 2026-10-11 | 设置写入 ⑤：路径与命名 —— 抽共享 `app/settings/paths.py` + 模板 / 路由规则 CRUD 四个路由（AI 子面板与重新归档留下） | +9（同上，未跑全量）；网页 103 + 归档路径 32 条回归全绿 | `progress.md:6663` |
| R79 | 2026-10-11 | 设置写入 ⑥：AI 供应商与模型 —— 抽共享 `app/settings/ai.py` + 供应商 / Key / 模型 CRUD、两个连通测试、链动词一路由（九区收官） | +9（同上，未跑全量）；网页 103 + AI 157 条回归全绿 | `progress.md:6710` |
| R80 | 2026-10-11 | 设置写入 ⑦：AI 路径面板 + 候选模型来源（**九区写入全部收口**） | +5（同上，未跑全量）；网页 103 + AI 路径 62 条回归全绿 | `progress.md:6762` |
| R81 | 2026-10-11 | 活动页卡片标题改用作品名（复用 `title_subquery()` / `display_title`，任务 ID 降副行） | +2 | `progress.md:6707` |
| R82 | 2026-10-11 | 候选与已下载列表每页条数可选（20/50/100/200，默认 50，换条数回第 1 页） | +4 | `progress.md:6729` |
| R83 | 2026-10-11 | 打包系列元数据 `Series` + 「自动添加系列」开关（元数据 > AI 路径文件夹 > 问模型写回；AI 不可用则首包进需干预 / 重打中止） | +29 | `progress.md:6750` |
| R84 | 2026-10-11 | 彻底移除「要求修订」（状态/动作/接口/按钮 + 迁移 `025` 改判并清历史审计）；`POST /api/v1/works/{id}/needs-revision` 消失（契约破坏） | -4 净（+2 新增，替换 5 条） | `progress.md:6790` |

| R85 | v0.3.0rc3 · 2026-10-12 | 每页条数手填无上限；详情页真实 ComicInfo 可读写、自定义字段、数据库与 CBZ 就地同步；移动端同构 | +23，2037 collected；相关 418 条最终通过，未跑全量 | `progress.md:6822` |
| R86 | v0.3.0rc3 · 2026-10-12 | 服务端实时命令/快照 API、WebUI 共享 WebSocket 与局部更新；Tag 左键过滤/右键排除，移动端后续复用协议 | +27，2064 collected；相关 545 条最终通过，另有 DOM 验证，未跑全量 | `progress.md:6871` |
| R87 | v0.3.0rc3 · 2026-10-13 | 公开 URL 配置修复 HTTPS WS/请求；规则 405、批量提交错误反馈、顶栏重连状态、每页 50 + 宽输入、统一文件基准元数据编辑与拉取草稿显式保存 | +37，2101 collected；相关 637 条最终通过，真实 TCP/CBZ 与 DOM 验证，未跑全量 | `progress.md:6930` |
| R88 | v0.3.0rc4 · 2026-10-13 | 固定管理员身份与可改名、Web/API 联合登录、独立设备会话、原子改密/撤销/续接及令牌轮换；026 | +12，2113 collected；相关 370 个不同用例最终通过，未跑全量 | `progress.md` 最新 R88 条目 |
| R89 | v0.3.0rc5 · 2026-10-13/14 | P2：task/attempt、独立审批、作品槽、原子认领、管理员回执/收尾意图与任务控制入口；027/028；复核补齐终态历史、内部冲突、打包旧提交拒绝 | 合同 28，2141 collected；相关 19 文件完整运行 460 条通过；物理停止在 P3，未跑全量 | `progress.md` R89 条目、`R89_COMPLETION_AUDIT.md` |
| R90 | v0.3.0rc6 · 2026-10-14 | P3：实际停止、切源预检、共享资源拒绝/归属检查、身份与发布屏障、持久运行移除/独立清理及恢复；029 | 净增 72，2213 collected；29 文件 625/0 + 最后三文件 51/0，628 个不同用例最终通过；未跑全量 | `progress.md` R90 条目、`R90_COMPLETION_AUDIT.md` |
| R91 | v0.3.0rc7 · 2026-10-14 | P4：独立账号/不可变凭据版本、持久停止、实际 provider/startup、共享命令/API/WS、掩码查看编辑与独立 TG 登录；030 | 净增 67，2280 collect；16 文件 321/0 + 最后两文件 28/0，322 个不同用例最终通过；两个 DOM 脚本通过，未跑全量 | `progress.md` R91 最终验收、`R91_COMPLETION_AUDIT.md` |

> 基线链（历史）：… → R61 1850 → R62/R63 1871 → （R64–R80 未跑全量）→ **R81–R84 2014（首度补跑全量，0 failed）** → R85 **2037 collected（仅收集）/ 相关 418 条最终通过** → R86 **2064 collected（仅收集）/ 相关 545 条最终通过** → R87 **2101 collected（仅收集）/ 相关 637 条最终通过**。当前完整套件基线以 R99 为准：Linux **3093 passed / 0 failed**，Windows **3093 passed / 0 failed**；`AGENTS.md` 顶部为最终裁决。

历史接续基线：R90 **2213 collected（仅收集）/ 相关 628 个不同用例最终通过**。这些数字只对应各自阶段；当前基线见上方 R99。

## 三、历史状态快照（截至 R91 / P4）

> 以下保留 2026-10-14 及以前的阶段记录；P5–P12 后续均已完成。文中“进行中/未完成”只描述当时状态，当前以顶部 `Current phase status` 与 `task_plan.md` 的 `Current Phase` 为准。

- 当时最新已验收阶段：**R91 / P4**（本地提交 `15dd3bb`；322 个不同用例最终通过、2280 collected，030、源码 rc7，无发布）。**当时 R92 / P5 与 P6 工作区进行中**：031 已接主摄取、历史回填/唯一 gid、手动领取/移除代次，TG 已按观察/修订/账号下载；2357 collected 仅收集，最新定向结果见 progress。补 gid 升级、在途合并停止、来源管理/旧规则迁移和多监听/接替当时未完成，未提交/验收。P7 接 EH 池；P8/P9 接完整发布恢复、心跳与预算。
- 前序：**R87**（公开 URL / 请求链修复 / 顶栏连接状态 / 统一元数据编辑；相关 637 条最终通过，2101 collected 仅收集；无迁移、无发布）。设计记录 `WEBUI_OPERATIONS_METADATA_FIX_PROPOSAL.md`，协议见 `docs/REALTIME_API.md`；实际 Cloudflare/Caddy 和真实浏览器未联调。
- 前序：**R86**（服务端实时 API / WebUI 局部更新 / Tag 过滤右键菜单；相关 545 条最终通过，2064 collected 仅收集；移动端后续接入）。设计记录 `WEBUI_PARTIAL_REFRESH_WEBSOCKET_PROPOSAL.md` 与 `TAG_FILTER_CONTEXT_MENU_PROPOSAL.md`。
- 前序：**R85**（每页条数手填无上限 / 真实归档元数据可读写 / 自定义字段 / 就地同步；相关 418 条通过，2037 collected 仅收集）。设计记录 `PAGE_SIZE_INPUT_AND_SERIES_DETAIL_PROPOSAL.md`。
- 前序阶段：**R81–R84**（活动页标题改作品名 / 每页条数可选 / 打包系列 `Series` / 彻底移除「要求修订」；整库 **2014 collected / 0 failed**，数据库迁移 `025`）。
- R81–R84 摘要：R81 活动页卡片主行改作品名（`title_subquery()` + `display_title`，任务 ID 降副行）；R82 候选与已下载页脚可切每页 20/50/100/200（默认 50，换条数回第 1 页）；R83 新增元数据字段 `Series` 与路径页「自动添加系列」开关（仅 AI 可用时有效，优先级＝元数据 > AI 路径所在文件夹 > 问模型并写回；开关开而 AI 不可用则首次打包进「需干预」、重新打包中止）；R84 彻底移除「要求修订」——状态/动作/网页按钮/JSON 端点（含 R70 的 `POST /api/v1/works/{id}/needs-revision`，**契约破坏**）与历史审计行一并清掉，迁移 `025` 把旧状态改判「待补充」。设计记录 `ACTIVITY_PAGING_SERIES_REVISION_PROPOSAL.md`。
- 前序：**R62 + R63**（作品标题只来自画廊元数据 + 手动添加改造；全量 1850 → 1871，无数据库迁移）。
- R62 把「作品名」的唯一来源收敛到画廊：三处解析器不再把 caption 首行当标题（`ParsedSourceMessage` 的
  `title`/`title_source`/`title_confidence` 与解析规则的「必须提供标题」开关一并删除），六处取标题的
  子查询换成同一个 `title_subquery()`（人工第一、语言层跟随「标题来源」设置、画廊压过 Telegram），
  归档命名与自动规则输入也画廊优先。候选建立后由**独立抓取 worker**（`app/exhentai/scrape_worker.py`，
  摄取唤醒 + 30 s 空闲轮询、30 s/2 m/10 m 退避、只写元数据）立刻读一次画廊；取到名字才转「待审核」，
  取不到就留在「待补充」等人补，卡片临时显示 `#<gid>` / `候选 #<编号>`（只在渲染时兜底，不入库）。
  启动时跑一次一次性维护：删掉非人工的 `TELEGRAM`/`FILENAME`/`INFERRED` 标题行、落回待补充，标记写
  `system_settings.title_maintenance_v1`，人工/锁定行不动。设计记录 `CANDIDATE_TITLE_PROPOSAL.md`（v6），
  详见 `progress.md:R62`。
- R63 把手动添加改成两步感：只收 Eh 链接，提交顺序固定为**形状 → 判重 → 真拉一次画廊 → 建候选**——
  链接无效 / 画廊不存在 / 需要登录 / 网络失败都停在表单且**不建候选**；同画廊 ID 已存在时给
  「作品已存在：候选 #N」确认块与「跳转到该候选」；未配置 Exhentai 连接时按钮置灰、服务端也硬挡并
  提示先去「连接」页配置；磁力添加彻底移除。设计记录 `MANUAL_ADD_FORM_PROPOSAL.md`，详见 `progress.md:R63`。
- 前序：**R61**（搜索与过滤语法：`$…$` 过滤块 + 自由文本全局搜索、通配 `%`/`_` 与字面量 `[%]`/`[_]`、
  分段退化、chips 与「点标签即过滤/排除」、候选 `status:` 与已下载 `source:`；全量 1792 → 1850，无数据库迁移）。
- R61 把搜索框从「一个子串」换成一套语法：`$[-]字段:值$` 是条件（`-` 不含、空格分隔、块内外一律 AND），
  块外文字按全局字段搜；字段表复用规则编辑器那份但**扣掉数值字段**；`%`/`_` 通配、`[%]`/`[_]` 字面量、
  带空格的值用双引号；解析器**从不报错**，坏段降级为全局搜索并在框下写明原因。搜索框下方渲染 chips
  （`=` 全字 / `≈` 模糊 / 「不含」，× 只删那一条），候选与已下载的卡片/列表 + 作品详情页元数据标签共四处
  提供「🔍 过滤 / 🚫 排除」；`/api/v1` 两个列表端点增 `search_filters`。设计记录 `SEARCH_FILTER_PROPOSAL.md`，详见 `progress.md:R61`。
- R60 让手动添加沿用同一条不变量：同画廊 ID（按 ID 单列、不看 token）或同 infohash 的第二次粘贴返回 409 并提示「查看已有候选 #N」（不再 500），磁链也开始判重；自动通过与自动驳回的条目下读出审计里早已存好的「匹配详情」（条件命中与否 + 判定时读到的值），详情页/列表行标明判定来自自动规则 / 人工 / 来源元数据规则；准入侧从 `telegra.ph/ehentai-<gid>-<token>-MM-DD` 这类预览 slug 里解析出画廊 ID（不用 AI），纯预览消息因此进入去重与自动规则。设计记录 `MANUAL_ADD_AND_MATCHING_PROPOSAL.md`，详见 `progress.md:R60`。
- R59 让「一个画廊一件候选」成为硬规则：摄取的 `_gate` 在 AI 准入前查同 ID 候选，命中即忽略（不建/不并入/不刮削，编辑消息除外），并发通道由 `save_candidate_message` 再裁决一次；放宽解析规则产生的无 ID 候选仍可存在、可人工通过，但自动通过与自动驳回都跳过它（`pending_candidate_ids(require_gallery=True)` + `matching_rule` 早退，防窗口饿死），候选行/详情页标注「无画廊 ID」；已下载页新增「一键去重」，按「已打包 > 页数多 > 最旧」每组保留一件，其余连同文件删除、在途下载自动取消、打包中的跳过。设计记录 `CANDIDATE_DEDUPLICATION_PROPOSAL.md`，详见 `progress.md:R59`。
- R58 给 `auto_approval_rules` 加 `action`（迁移 `024`，默认 `APPROVE` 回填既有规则）：命中「自动驳回」规则即置为已驳回（记 `filter_reason` 与 `AUTO_REJECT` 审计，可「重新排队」恢复），命中「自动通过」照旧入队；两类规则共用同一规则池与 `(priority, id)` 顺序，`apply_automatic_approval` 因此改名 `apply_automatic_decision`。设计记录 `AUTO_RULE_ACTIONS_PROPOSAL.md`，详见 `progress.md:R58`。
- R57 只改 API 侧同名处理函数的名字（`api_login`/`api_logout`/`api_batch_review`），页面侧 `login`/`logout`/`batch_review` 不变，URL 与模板一字未动；回归前 `url_for('login')` 指向 `/api/v1/auth/login`，网页登录因此报 `BODY_INVALID`。设计记录 `LOGIN_ROUTE_COLLISION_PROPOSAL.md`，详见 `progress.md:R57`。
- R56 清掉审阅发现的三处遗留（死代码 `app/candidates/reference.py`、dev 依赖 `httpx2`、
  `compose.deploy.yaml` 漏掉的 `THUMBNAILS_ENABLED`），并把共用的模型链失败码从 `AI_PATH_UNAVAILABLE`
  拆出中性的 `AI_CHAIN_UNAVAILABLE`（路径服务再翻译回原码，对外契约不变）；详见 `progress.md:R56`。
- 前序：**R55**（`v0.3.0rc3`，发布镜像；无代码改动，测试基线沿用 R54 的 `1741 collected / 0 failed`）。
- 已完成：R52 的手机底栏直连（删除二级抽屉）、候选/已下载卡片全量中文标签、来源纳入已下载搜索、
  `sort` + `dir=asc|desc` 自定义排序，以及 AI 控制链（`system_settings.ai_enabled` 总开关、
  每功能「跟随全局默认 / 本页单独指定」模型链、全部失败不回退、三处共用同一编辑器），
  设计记录见 `UI_QUERY_AND_AI_CONTROLS_PROPOSAL.md`；搜索与过滤的整块重构留给下一轮（方案 §3.3）。
- 前序：R50 的四项需求（彻底删除、解析规则独立页、AI 候选判定、来源批量），设计记录见
  `CANDIDATE_ADMISSION_AND_DELETE_PROPOSAL.md`；R51 让内置解压器读不了的加密 ZIP 自动回退到 7-Zip，
  设计记录见 `ENCRYPTED_ARCHIVE_FALLBACK_PROPOSAL.md`。
- R53/R54 一起构成**移动端鉴权**：`023` 凭据表（`api_key`/`access`/`refresh`，单 Key 部分唯一索引）、
  `/api/v1/auth/login|refresh|logout|whoami`、`require_session` 同时接受会话与 `Authorization: Bearer`、
  Bearer 豁免 CSRF；密码库页新增「API 密钥（移动端）」单 Key 面板，令牌有效期在「设置 › 系统」可调。
  设计记录见 `MOBILE_CLIENT_PROPOSAL.md`；客户端（M0–M4）在独立仓库 `ehbot-mobile` 实施。
- R55 是发布动作：版本提升到 `v0.3.0rc3` 并推送 `hsmk/ehbot:latest`（index digest `sha256:0216391e…`，amd64 manifest `sha256:a0631220…`）；镜像内经冒烟确认 R53/R54 的鉴权端点、`023` 迁移与单 Key 索引都已随发布就位，详见 `progress.md:5547`。
- 已知长期未验证项：1C512M 低资源档、真凭据 `docker compose up` 全链路、真机无障碍走查。

| 阶段 | 版本 / 日期 | 一句话 | 基线 | 定位 |
|------|------------|--------|------|------|
| R92 / P5 | 0.3.0rc8 / 2026-10-15 | 统一摄取键、历史回填、手动原子发布与持久审批后续，031 | 2465 collect / 447 distinct passed | `progress.md` R92；`R92_REQUIREMENT_AUDIT.md` |
| R93 / P6 | 0.3.0rc9 / 2026-10-15 | 多 TG 独立监听/来源 CAS 与串行账号接替，032–035 | 2596 collect / 419 distinct passed | `progress.md` R93；`R93_COMPLETION_AUDIT.md` |
| R94 / P7 | 0.3.0rc10 / 2026-10-15 | EH 有限池、能力退避、收费核实及认证种子，036 | 2661 collect / 363 distinct passed | `progress.md` R94；`R94_COMPLETION_AUDIT.md` |
| R95 / P8 | 0.3.0rc11 / 2026-10-15 | 精确产物依赖、持久流水线、可恢复 CBZ 发布及改名/refile，037 | 2687 collect / 590 distinct passed | `progress.md` R95；`R95_COMPLETION_AUDIT.md` |
| R96 / P9 | 0.3.0rc12 / 2026-10-15 | 后台会话锁、持续心跳/周期恢复、资源预算与 TG 持久冷却，038 | 2710 collect / 454 distinct passed | `progress.md` R96；`R96_COMPLETION_AUDIT.md` |
| R97 / P10 | 0.3.0rc13 / 2026-10-16 | 全域共享命令、对象CAS与持久回执、v2/旧映射、WS草稿及来源合并目标保护，039 | 3088 collect / 1623 distinct passed | `progress.md` R97；`P10_API_CONCURRENCY_AUDIT.md` |


## Current phase status (2026-10-17)

**R100 and R101 are committed locally and await operator review.** The project version remains `0.3.0rc14`; schema `041`; 027–039 remain frozen and 040/041 belong to this commit. External qBittorrent owns its seeds, only local attempts are stopped or requeued, and remote torrent concurrency is bounded by a stored setting rather than a single hard-coded slot. No push, release or deployment.

**P12 / R99 remains the last accepted baseline on Windows and real Linux/Docker.** Version `0.3.0rc14`; schema `039`; 027–039 frozen. Final Linux run: **3/3 stages PASS, exit 0** — managed 7-Zip 15/15, offline fail-closed, full suite **3093 passed in 4266.07s, 0 failed / 0 error**. The pre-fix Linux census was 3090 passed / 3 failed; all three were test-contract/isolation issues and were repaired without product changes. POSIX guardian/cancellation passed directly on Linux (7 passed). No push, release, deployment or real supplier/database operation.

**R102 is the first phase of the modernization program in `MODERNIZATION_ROADMAP.md` (R102–R110).** It repaired the defects every later phase would otherwise have to re-measure: two settings forms posting at JSON handlers, a live-log badge that never updated, two unloaded assets, four classes the stylesheet never defined, two controls that looked operable and were not, a health probe that could not fail, and a version number nothing outside the process could read. No migration; version stays `0.3.0rc14`, schema `041`.

**R103 implemented and committed locally (2026-12-05):** `0.3.0rc14 / schema042` (version unchanged). Four download sources (`TELEGRAM_USER → TELEGRAPH → EH_TORRENT → EXHENTAI`), Eh 原档 gated on a verified EH account, the Bot API download route removed entirely, an ordered-list priority control plus an `exhentai_auto_fallback` switch that defaults off, and migration 042 retiring live Bot jobs. Targeted regression: 440-test batch plus eight per-file runs, all green; Linux container run green. See `progress.md` R103 and `DOWNLOAD_SOURCE_CHAIN_V2_PROPOSAL.md`.

**R104 implemented and committed locally (2026-12-05):** `0.3.0rc14 / schema043` (version unchanged). A preview page that disagrees with the gallery's `Pages` now parks the job in `WAITING_CONFIRMATION` with both numbers, and the operator answers through one shared `confirm-pages` command; `strict` keeps the old hard failure and `ignore` downloads what the page has. Advisory `PAGE_COUNT_MISMATCH`, new `queue_waits` table, new `telegraph` settings scope and 设置 › 归档 panel. Targeted regression: 293-test batch, 11 new cases, Linux container green. See `progress.md` R104 and `TELEGRAPH_PAGE_COUNT_CONFIRMATION_PROPOSAL.md`.

**R105 implemented (2026-12-05):** `0.3.0rc14 / schema043` (version unchanged). Design foundation from `WEB_UI_V2_PROPOSAL.md`: one `light-dark()` pair per colour in `oklch`, `@layer tokens` declared, a 1.2 type scale, radii tightened, `asset_stamp()` cache-busting with immutable `Cache-Control`, and a computed contrast test (34 pairs, both themes) that also fails on a duplicated colour token. Component restyle (`<dialog>`, popover, container queries, `:has()`) and the inline-style cleanup stay in R106. See `progress.md` R105.

**R106 implemented (2026-12-05):** `0.3.0rc14 / schema043` (version unchanged). Overlays are native `<dialog>` elements (`showModal()`, browser focus trap, `::backdrop`, `@close` returns focus, `autofocus` on 取消); the teleport sweep was deleted from `ui.js`. The table and key/value breakpoints are `@container` queries on `.ui-main`, and one section adds `text-wrap`, `scrollbar-gutter`, `content-visibility`, `dvh`/safe-area, `field-sizing`, `:user-invalid` and a `:has()` selection rule. Deferred with reasons in `progress.md`: popover menu, view transitions, inline-style sweep.

**R107 implemented (2026-12-05):** `0.3.0rc14 / schema044` (version unchanged). Queue observability and the indexes behind it: six additive indexes (migration 044), `DownloadService.queue_statistics()` (depth, oldest pending, 24-hour throughput, open waits, stuck rows, database size), the activity snapshot extended with `total`/`truncated`/`depth`/`waits`/`stuck`, a `GET /api/v1/queue/metrics` endpoint and a 队列体检 strip on the activity page. `EXPLAIN QUERY PLAN` and a connection budget are now tests.

**R108 implemented (2026-12-05):** `0.3.0rc14 / schema045` (version unchanged). The queue's收尾 operations can now end: a failed attempt backs off (30/120/600) and the fifth is recorded `FAILED`, which unblocks the task; every operation carries a 180-second deadline and an overdue one is recorded `STOP_UNCONFIRMED`, cancels the job and frees the slot; an operator can force that with `POST /api/v1/jobs/{id}/release` (「强制释放」 on the activity row) and it records `FORCE_RELEASED`. Reclaimed jobs now carry a 60/300/900-second backoff, and `queue_steps` records one row per delivery with its outcome. The scheduler收编 moved to R109.

**R109 implemented (2026-12-05):** `0.3.0rc14 / schema046` (version unchanged). `download_concurrency` (default 2, 1–8) makes the worker claim and run several deliveries at once, and `queue_admission_limit` (default 500, 0 disables) refuses new work when the backlog is already that deep; both are stored under a new `queue` settings scope (migration 046) and saved from 设置 › 归档. The supervisor registry and provider-level round-robin remain deferred.

**R110 implemented (2026-12-05):** `0.3.0rc14 / schema047` (version unchanged). `queue_history_retention_days` (default 180, 0 = keep) plus a startup maintenance pass (`app/downloads/retention.py`) that prunes command receipts to seven days, deletes artefact-less old failures/cancellations, and runs `PRAGMA optimize`. The remaining roadmap items that were **not** done (supervisor registry, provider round-robin, `database.py`/`AGENTS.md` splits, popover menu, view transitions, inline-style sweep, removal retry, torrent deadline, step percentiles) are listed under 「未完成清单」 in `progress.md` R110.

**R110 fixup implemented (2026-12-05):** `0.3.0rc14 / schema047` (version unchanged). A built-image smoke test (`docker build` + `docker run`) found two bugs the suite could not see: the asset stamp rendered a Python object into the login page, and the static `Cache-Control` branch never matched because the path was read after the mount rewrote it. Both fixed, both pinned by tests. It also surfaced a real R109 shutdown bug (`stop()` did not cancel spawned deliveries → `WORKER_EXECUTIONS_STILL_RUNNING` on a real SIGTERM), fixed with a regression test, and the 36 tests whose expectations predated R102–R110 were repaired. Acceptance: healthz/readyz 200, 12-hex stamp, immutable/1h/no-store cache headers, fresh DB at schema 47, `docker stop` exit 0. Details: `progress.md` 「R110 修补」.

**R112 implemented (2026-12-06):** `0.3.0rc14 / schema048` (version unchanged). Migration 048 adds `queue_fairness(provider, served_seq)`; the claim orders by `priority, served_seq, id`, so equal-priority work alternates between providers while priority still outranks fairness, and each claim bumps the served sequence inside the claim transaction. Regression also caught a self-inflicted break from the test-speed commit (`initialize()`'s early return skipped the migration tests), now fixed.

**R111 implemented (2026-12-06):** `0.3.0rc14 / schema047` (version unchanged). `app/runtime/supervisor.py` owns seven process-level loops (crash → logged and retried on a 1/2/5/15/30/60 s backoff, deliberate stop recorded as such), and `GET /api/v1/runtime` reports each job's state, starts, failures, last error and retry delay. Per-account listeners stay with their owners.

| 阶段 | 版本 / 日期 | 一句话 | 基线 | 定位 |
|------|------------|--------|------|------|
| R98 / P11 | 0.3.0rc14 / 2026-10-16 | Bounded approval rotation, thumbnail PENDING race fix, lock-free ComicInfo preparation, fair metadata synchronization | 131 focused tests passed | `progress.md` R98, `P11_REMAINING_DEFECTS_AUDIT.md` |
| R99 / P12 | 0.3.0rc14 / 2026-10-17 | Real Linux/Docker final acceptance: toolchain, offline fail-closed, POSIX guardian/cancellation, full suite | 3093 passed / 0 failed on Linux; 3093 / 0 on Windows | `progress.md` R99, `P12_ACCEPTANCE_AUDIT.md` |
| R100 | 0.3.0rc14 / 2026-10-17 | External qBittorrent owns seeds; local-only cancel/retry/switch/remove, reusable existing seeds, delivered jobs leave the active queue, remove keep-seeding/stop-seeding, migration 040 | 16 related files / 257 collected; targeted pass, no full suite | `progress.md` R100, `TORRENT_REMOTE_LIFECYCLE_PROPOSAL.md` |
| R101 | 0.3.0rc14 / 2026-10-18 | Configurable EH-torrent concurrency (default 3, 1–16), per-hash force-start for new qB additions, stalled job no longer blocks later torrents, migration 041 | targeted queue/torrent/settings/migration pass | `progress.md` R101, `TORRENT_CONCURRENCY_PROPOSAL.md` |
| R102 | 0.3.0rc14 / 2026-12-05 | 修复与护栏：路由名冲突、日志徽章类名、两个死资产、四个未定义类、排序/分页死控件、compose 探针改 `/readyz`、`/api/v1/meta` 版本与 schema、`uv.lock` 漂移、`verify_docker_linux.py --pytest-args` | Windows 42 passed；Linux 容器 53 passed | `progress.md` R102 |
| R103 | 0.3.0rc14 / 2026-12-05 | 下载来源链 v2：四个来源、Eh 原档要已验证账号、Bot 原档下线、有序列表优先级＋默认关闭的自动兜底、迁移 042 | Windows 440 定向批次 + 八个单文件组；Linux 容器 green | `progress.md` R103, `DOWNLOAD_SOURCE_CHAIN_V2_PROPOSAL.md` |
| R104 | 0.3.0rc14 / 2026-12-05 | 页数不一致改为挂起确认：三态策略、`WAITING_CONFIRMATION`、`queue_waits`、共享 `confirm-pages` 命令、迁移 043 | 293 定向批次 + 11 新用例；Linux 容器 green | `progress.md` R104, `TELEGRAPH_PAGE_COUNT_CONFIRMATION_PROPOSAL.md` |
| R105 | 0.3.0rc14 / 2026-12-05 | 设计地基：oklch + `light-dark()` 单份配色、`@layer` 顺序、1.2 字阶、圆角收紧、资源戳与 immutable 缓存、计算式对比度测试 | 350 条 UI 批次 + 34 条对比度断言；Linux 容器 green | `progress.md` R105, `WEB_UI_V2_PROPOSAL.md` |
| R106 | 0.3.0rc14 / 2026-12-05 | 组件与动效：原生 `<dialog>` 替换自制遮罩并删除 teleport 清理、表格/kv 改容器查询、`text-wrap`/`content-visibility`/`dvh`/`:has()` 等平台细节 | ui_shell 26 + 对比度 34 + 138 条页面批次；Linux 容器 green | `progress.md` R106, `WEB_UI_V2_PROPOSAL.md` |
| R107 | 0.3.0rc14 / 2026-12-05 | 队列可观测与索引：六个索引（044）、`queue_statistics`（深度/最老/吞吐/等待/卡住/体积）、快照扩容、`/queue/metrics`、活动页体检条 | 173 条回归批次 + 7 条新用例（含 EXPLAIN 与连接预算） | `progress.md` R107, `QUEUE_V3_PROPOSAL.md` |
| R108 | 0.3.0rc14 / 2026-12-05 | 状态机硬化：操作退避与 FAILED、180 秒停止期限、强制释放命令、崩溃重排退避、`queue_steps` 阶段耗时 | 队列回归批次 + 7 条新用例；Linux 容器 green | `progress.md` R108, `QUEUE_V3_PROPOSAL.md` |
| R109 | 0.3.0rc14 / 2026-12-05 | 下载并发（默认 2）与排队上限（默认 500），`queue` 设置作用域（046）与归档页面板；worker 并行认领 | 346 条回归批次 + 4 条新用例；Linux 容器 green | `progress.md` R109, `QUEUE_V3_PROPOSAL.md` |
| R110 | 0.3.0rc14 / 2026-12-05 | 有界增长：历史保留天数（默认 180）、启动期清理回执与无产物旧记录、`PRAGMA optimize`；未完成项在 progress R110 立项 | 312 条回归批次 + 4 条新用例；Linux 容器 green | `progress.md` R110, `QUEUE_V3_PROPOSAL.md` |
| R111 | 0.3.0rc14 / 2026-12-06 | 后台循环收编：`Supervisor` 注册表（崩溃退避重启、三种结局）、七个进程级循环接管、`GET /api/v1/runtime` | 5 条新用例 + 174 条回归批次 | `progress.md` R111, `QUEUE_V3_PROPOSAL.md` |
| R112 | 0.3.0rc14 / 2026-12-06 | 来源级公平轮转：迁移 048 `queue_fairness`，认领按 `priority, served_seq, id`，同优先级在来源间交替 | 4 条新用例 + 十文件队列批次 + 单测 1308 条 | `progress.md` R112, `QUEUE_V3_PROPOSAL.md` |
| R113 | 0.3.0rc14 / 2026-12-06 | 移除重试与无种子超时：迁移 049 重建 queue_removals（FAILED/attempts/退避）、/queue/removals/{id}/retry、TORRENT_WAIT_DEADLINE_HOURS 到期失败 | 6 条新用例 + 十一文件批次；Linux 容器待跑 | progress.md R113, QUEUE_V3_PROPOSAL.md |
| R114 | 0.3.0rc14 / 2026-12-06 | 阶段耗时百分位：`queue_statistics` 增加 `steps`（p50/p90/p99，24 小时窗口），`/queue/metrics` 暴露 | 3 条新用例 + 37 条相关用例 | `progress.md` R114, `QUEUE_V3_PROPOSAL.md` |
| R115 | 0.3.0rc14 / 2026-12-06 | 内联样式清零：新增 `utilities` 层，120+7 处 `style=` 改为类，守卫测试只留骨架屏动态宽度一项 | UI 七文件 287 条通过 | `progress.md` R115, `WEB_UI_V2_PROPOSAL.md` |
| R116 | 0.3.0rc14 / 2026-12-06 | 文档拆分（AGENTS 132KB → 5 份主题文件）与 `database.py` 首次拆分（AI 目录 mixin + 共享行映射，4944→4057 行） | 单测 1308 条 0 失败 28.4s + 367 条集成用例 | `progress.md` R116 |
| R117 | 0.3.0rc14 / 2026-12-06 | 标签菜单改 Popover + 锚点定位（无坐标夹取，保留降级）、页面交换加视图过渡；jsdom DOM 断言 | 三个 DOM 脚本全绿（含新增断言） | `progress.md` R117 |
| R119 | 0.3.0rc14 / 2026-12-06 | `database.py` 再拆三域（设置/已下载/凭据）+ `sql.py` 共享片段，4944→3197 行 | 单测 1308 + 集成 276 条 | `progress.md` R119 |
| R120 | 0.3.0rc14 / 2026-12-06 | `database.py` 再拆归档路径与审核两域（AST 搬运），3197→2619 行；候选域留待下一步 | 单测 1308 + 集成 315 条 | `progress.md` R120 |
| R121 | 0.3.0rc14 / 2026-12-06 | 候选域拆出（55 方法 + 常量/投影进 `sql.py`），`database.py` 1232 行（累计 −75%） | 单测 1308 + 集成 386 条 | `progress.md` R121 |
| R122 | 0.3.0rc14 / 2026-12-06 | 来源与工具档案拆出，`database.py` **634 行**（起点 4944，−87%）；九个按域 store 模块 | 单测 1308 + 集成 443 条 | `progress.md` R122 |
| R129 | 0.3.1 / 2026-12-06 | 定版 0.3.1、清理本地产物与探针、USAGE 补缺页与 AI 报错两节；推送远程 + 推送 latest 镜像 | `uv lock --check`、版本接口一致 | `progress.md` R129 |
