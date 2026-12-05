# 路线图：EhBot 现代化 R102–R110

**状态：待审阅。本文是分期与验收的总表，具体设计见四份子方案。**

子方案：

| 文档 | 内容 | 期 |
| --- | --- | --- |
| `DOWNLOAD_SOURCE_CHAIN_V2_PROPOSAL.md` | 四来源、账号门槛、优先级与兜底开关、TG 原档下线 | R103 |
| `TELEGRAPH_PAGE_COUNT_CONFIRMATION_PROPOSAL.md` | 页数不一致改为挂起 + 人工确认 | R104 |
| `WEB_UI_V2_PROPOSAL.md` | 设计语言 v2 与现代平台能力 | R105–R106 |
| `QUEUE_V3_PROPOSAL.md` | 可观测、超时、退避、并发、保留 | R107–R110 |

## 1. 红线（每一期的完成定义都包含）

1. **不推送**：`git push`、开 PR、打 tag、推送镜像、部署到运行环境，全部只在操作员明确要求时执行。
   每期只做**本地 commit**，并在交付说明里记录 SHA。
2. **不提升版本号**：`pyproject.toml` 的 `version` 与 `uv.lock` 的项目版本保持
   `0.3.0rc14`；不写 release note；不改 `compose.*.yaml` 的镜像标签；
   `/api/v1/meta` 照实报当前值。发布与升版本是单独的、需要明确指令的动作。
   - 唯一的例外是修 **`uv.lock` 的版本漂移**（lock 里项目版本是 `0.3.0rc6`，与
     `pyproject` 的 `0.3.0rc14` 不一致）：这是让两处一致，不是提升版本。
   - 静态资源的缓存破坏改用**内容戳**（`?v=<hash>` 或短 commit SHA），不依赖版本号。
3. **Docker 只用于测试**：拉基础镜像、跑容器内 pytest、构建验证镜像属于测试范畴；
   构建并推送发布镜像属于红线 1。

## 2. 分期总表

| 期 | 主题 | 迁移 | 估时 | 主要交付 |
| --- | --- | --- | --- | --- |
| R102 | 修复与护栏 | 无 | 0.5 d | 路由名冲突、`logs.js` 徽章、死资产、未定义类、compose `/readyz`、`uv.lock` 漂移、`/meta` 版本字段、`verify_docker_linux.py --pytest-args` |
| R103 | 下载来源链 v2 | 042 | 2 d | 四来源、EH 账号门槛、优先级有序列表 + 兜底开关、TG 原档下线与历史处置 |
| R104 | 页数不一致确认 | 043 | 1.5 d | 三态策略、`WAITING_CONFIRMATION`、`queue_waits`、确认命令与按钮 |
| R105 | 设计地基 | 无 | 1.5 d | `@layer`、oklch token、`light-dark()`、流体字号、`/ui-kit` v2、对比度测试、资源戳 |
| R106 | 组件与动效 | 无 | 2.5 d | `<dialog>`、popover、容器查询、`:has()`、视图过渡、`content-visibility`、封面 `srcset` |
| R107 | 队列可观测与索引 | 044 | 2 d | 六个索引、单查询读模型、语句预算测试、`queue_snapshot` 扩容、队列体检面板 |
| R108 | 调度器与状态机 | 045 | 3 d | supervisor 收 11 个循环、操作超时与 `FAILED`、`STOPPING` 期限与强制释放、种子等待、`retry_at` 退避、`queue_steps` |
| R109 | 并发与公平 | 046 | 2 d | 下载/打包并发槽、赤字轮转、准入上限、设置项与页面 |
| R110 | 保留、体积与收口 | 047 | 3 d | 收据 TTL、终态归档、`optimize`、体积面板、`database.py` 拆分、文档拆分 |

合计约 18 个工作日的工作量。每期独立提交、独立验收，任一期不过不影响已提交的前几期。

## 3. 每期的固定动作

1. 确认对应子方案已获审阅（本路线图与四份子方案就是这一步的产物）。
2. 实现；只改该期范围内的文件。
3. 定向回归（见第 4 节），记录 JUnit 条数与失败项。
4. 同步文档：`README.md`、`docs/USAGE.md`、`docs/REALTIME_API.md`（涉及协议时）、
   `.env.example`（涉及配置时）、`AgentHelp/EHBot.md`（涉及需求时）。
5. `AgentHelp/progress.md` 追加 R 条目（对照相邻条目格式：版本、迁移、基线、结论），
   `AgentHelp/PHASES.md` 补一行。
6. 本地 commit，记录 SHA，交付说明写清「未推送、未升版本」。

## 4. 测试环境（本机事实与 Docker 路径）

### 4.1 已实测的限制

- **`pytest` 在本机沙箱里跑不起来**：任何目录都会
  `OSError: could not create numbered dir with prefix pytest- in ... after 10 tries`
  （TEMP 与工作区都试过）；只有 `--collect-only`（3108 条）可用。
- **`docker` 命令存在（v29.2.1），但沙箱内连不上引擎**：
  `permission denied while trying to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine`。
- **`wsl.exe` 同样被拒**：`Wsl/E_ACCESSDENIED`。
- 这不是环境缺失：Docker Desktop 进程在运行，WSL 里有 `Ubuntu-26.04` 与 `docker-desktop` 两个发行版。
  是沙箱挡住了命名管道。

### 4.2 因此每期的验证方式

1. **请求一次 `danger-full-access` 批准**，逐条命令写明用途（跑测试，不改仓库）。
2. **本机定向 pytest**：只跑该期受影响文件，`--junitxml` 记账。
3. **容器内 Linux 定向 pytest**：复用 `scripts/verify_docker_linux.py`
   （它已经把 `/repo` 只读挂进容器、`cp` 到 `/tmp/checkout`、`uv sync --frozen --all-groups`
   后跑 pytest）。R102 给脚本加一个 `--pytest-args` 透传，之后每期执行例如：
   `python scripts/verify_docker_linux.py --pytest-args "tests/integration/test_downloads.py tests/unit/test_source_routing.py"`。
   全量 `--suite`（Linux 约 71 分钟，R99 实测 4266 s）只在操作员要求时跑。
4. **DOM 测试**：`node tests/web/<file>.cjs <jsdom 路径>`；jsdom 装在 TEMP，
   R106 必须扩这三个脚本。
5. 没有批准时：只做 `compileall`、`pytest --collect-only`、静态断言，
   并在交付说明里写明「本轮未执行运行期测试」，不假装跑过。

### 4.3 每期新增的护栏测试

| 期 | 新增护栏 |
| --- | --- |
| R102 | 路由名唯一性；`url_for('delete_ai_provider')` 直达页面处理函数；设置页表单 action 指向页面路由 |
| R103 | 来源可用性矩阵；优先级解析与兜底开关；迁移 042 四个分支；认领 SQL 只有 4 个 provider 占位 |
| R104 | 三态策略；等待行唯一约束；确认命令的 revision 与幂等；`strict` 行为不变 |
| R105 | 两种主题对比度；「整页无内联 style」；模板用到的类必须在 CSS 中存在；断点白名单 |
| R106 | 对话框焦点陷阱与 swap 后销毁（jsdom）；`:has()` 接管批量条；无 JS 可用性 |
| R107 | SQL 语句预算；`EXPLAIN QUERY PLAN` 断言；深度与截断 |
| R108 | 转移表穷举；超时与强制释放；调度器单作业失败不影响其它作业 |
| R109 | 并发=2 的并发测试；赤字轮转不饿死；越界设置被拒 |
| R110 | 保留与归档；数据库体积上限；文档体积预算 |

## 5. 既有测试的改造

- `tests/integration/test_ui_shell.py` 六组直读 `ui.css` 文本的断言（`:191-205`、`:237-254`、
  `:529-549`、`:588-611`、`:614-642`、`:645-661`）：保留语义、更新写法，逐条写理由。
- 约 30 个文件里的 Telegram Bot 下载断言：随 R103 删除或改写；Bot **摄取**用例不动。
- 队列相关约 40 个文件：随 R107–R109 按新读模型与命令更新。
- 基线：Windows 3093 passed / Linux 3093 passed，不得下降。

## 6. 文档与工程护栏

- `AgentHelp/AGENTS.md` 132 KB，超 65 KB 的指令预算（本会话已被截断）：
  拆成 `AGENTS.md`（规则与不变量，≤ 40 KB）、`ARCHITECTURE.md`（模块边界与数据流）、
  `TESTING.md`（基线、坑、命令）、`HISTORY.md`（R 条目搬运）。在 R110 完成。
- `docs/USAGE.md` 125 KB：按「部署 / 操作台 / 设置 / 故障排查」拆四份，`USAGE.md` 留索引。
- 版本与 schema 单一来源：`pyproject` → `/api/v1/meta` → 页脚；**版本值本轮冻结**，只保证一致。
- `compose.yaml:51` 与 `compose.deploy.yaml:77` 的健康检查从 `/healthz` 改 `/readyz`
  （`/healthz` 永远 200，探不出「启动异常」）。在 R102 做。
- `AgentHelp/AGENTS.md` 里「本 checkout 跑在 Linux 容器」与环境事实不符，加一节 `Host facts`，
  Windows 与 Linux 两套命令并列。在 R110 做。

## 7. 风险登记

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| CSS 大改撞上文本契约测试 | R105/R106 反复红 | 六组断言逐条保留语义并写理由；先落 `/ui-kit` 再落页面 |
| `<dialog>` 与 HTMX swap 交互 | 对话框在换页后残留或消失 | R106 用原生 top-layer 后先删旧补丁再测；jsdom 脚本覆盖两种时序 |
| 来源下线影响面大（约 30 个测试文件） | R103 工期膨胀 | 一次性删干净，不留半移除；迁移只动状态码不动结构 |
| 页数确认新增状态 | 状态机与词表扩散 | 状态进 `status.py` 单一来源；等待表为通用结构，R108 复用 |
| 迁移 042–047 累积 | 升级路径变长 | 每个迁移都可用「从上一版升级」的集成测试覆盖；不做数据改写以外的 DDL 变更 |
| 调度器收敛 | 后台行为全站受影响 | 每作业独立异常边界与超时；先测「单作业失败不影响其它」 |
| 沙箱无法跑测试 | 交付质量不可验证 | 每期一次 full-access 批准 + 容器内定向回归；无批准时明确声明 |
| 并发 > 1 | SQLite 写锁竞争 | 等待移出事务；短事务约定不变；压测两条并发路径 |

## 8. 决策点（建议值）

| 编号 | 决策 | 建议 |
| --- | --- | --- |
| D1 | 队列状态是否合并成 8 个 | 本轮不做，先做「有主人、有超时、有观测」 |
| D2 | 是否自带数字/ID 等宽字体子集（40–60 KB） | 做 |
| D3 | 是否迁到原生 ESM | 不迁，保持 IIFE 经典脚本 |
| D4 | 导航是否改单页化（`hx-boost`） | 不改，整文档导航 + 局部刷新 + 视图过渡 |
| D5 | 下载并发默认值 | 2（打包保持 1） |
| D6 | 视觉改造是否动信息架构 | 不动，只换 token 与组件外观 |
| D7 | EH 兜底开关粒度 | 全局开关 |
| D8 | 页数策略默认值 | `confirm`，保留 `strict` 回退 |
| D9 | TG 原档历史作业处置 | 未终态取消，终态保留原样 |

## 9. 变更控制

- 任何一期开工前，对应子方案必须已获审阅；审阅意见先回写文档，再动代码。
- 一期一提交；提交信息写「R 编号 + 一句话」，与 `progress.md` 的条目一致。
- 中途发现需要扩大范围，先改方案并重新审阅，不在实现里偷偷扩大。
- 全程不推送、不升版本、不打 tag、不发布；需要发布时由操作员单独下达指令。