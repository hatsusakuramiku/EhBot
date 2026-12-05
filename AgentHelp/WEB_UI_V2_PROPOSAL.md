# 方案：Web 界面 v2（设计语言 + 现代平台能力）

**状态：大部分实施。R105（设计地基）与 R106（原生对话框、容器查询、平台细节）已完成并本地提交；延迟项见 `progress.md` R106 的「Deferred」：标签菜单的 Popover/锚点、HTMX 视图过渡、128 处内联 style 的清理。项目版本保持 0.3.0rc14。**

关联：R3（设计系统与共享组件）、R9（单一样式表收口）、R15（无障碍整改）、
R20（全站局部刷新）、R52（手机底栏）、R86（实时协议）、
`app/web/static/ui.css`、`app/web/static/ui.js`、`app/web/static/realtime.js`、
`app/web/templates/base.html`、`app/web/templates/components/ui.html`、
`app/web/routes/ui_kit.py`、`tests/integration/test_ui_shell.py`。

## 1. 目标

三件事，按顺序落地，不引入构建步骤、不引入任何前端依赖：

1. **一套自己的视觉语言**：现在的界面是「通用 SaaS 后台」的默认长相——圆角卡片、
   柔和投影、青色强调、每节一个英文式小标签。要换成与「漫画原稿/档案流水线」
   这个题材绑定的样子。
2. **用上 2026 年浏览器原生就有的能力**：级联层、`light-dark()`、容器查询、`:has()`、
   原生 `<dialog>`、Popover、视图过渡、`content-visibility`。
3. **把已经查实的破口补掉**：4 个模板在用但样式表里不存在的类、1 处脚本与模板的
   类名不一致、1 个死按钮、2 个死资产、128 处内联样式、没有焦点陷阱的模态。

## 2. 现状（量化）

| 资产 | 事实 |
| --- | --- |
| `ui.css` | 1596 行 / 66,408 B；86 个自定义属性；185 个类；`@media` 16 个（640×8、1024×4、900×1、`prefers-color-scheme`×2、`prefers-reduced-motion`×1） |
| 模板 | 25 个 6144 行；41 个宏（`components/ui.html` 21 个 + 页面级 20 个）；`aria-*` 126 次；内联 `style=` 128 处 |
| 脚本 | 9 个文件 2399 行，全部 IIFE；3 个全局；`localStorage` 3 个键；`hx-*` 只有 3 个名字共 10 处 |
| 平台能力 | `@layer` 0、容器查询 0、`:has()` 0、`light-dark()` 0、`@starting-style` 0、视图过渡 0、`content-visibility` 0、`clamp()` 0、`text-wrap` 0、popover/`<dialog>` 0；只有 1 处 `prefers-reduced-motion` |
| 暗色主题 | `ui.css:148-189` 与 `195-234` 是两整块重复，约 40 条声明写了两遍 |
| 模态 | `.ui-scrim` + `div[role=dialog][aria-modal]`（`ui.html:341-372`、`candidates.html:344-363`、`downloaded.html:319-360`），**无焦点陷阱**、背景不 `inert` |
| 已知破口 | `logs.js:66` 查 `.ui-badge` 而模板产出 `class="badge"`；`sort_button`（`ui.html:130-139`）无处理器；`ui-grid`/`ui-stack`/`ui-row`/`ui-pagination-sizes` 四个类不存在；`auto_approval.js` 与 `vendor/htmx-ext-sse-2.2.2.js` 是死资产；主题引导脚本在 `base.html:40-52` 与 `login.html:24-36` 各写一份 |

## 3. 视觉命题：「稿纸 · 朱笔」

这个产品处理的材质是**漫画原稿**：画格、格线、网点纸、页码，以及编辑用红笔做的批注。
界面就按这套材质来做，而不是按「数据后台」来做。

四条规则，从命题直接推出来：

1. **纸与墨是底。** 页面是纸，内容区是墨；没有渐变、没有毛玻璃、没有彩色底纹。
   中性色偏冷（不走奶油白 + 衬线大字 + 陶土红那套最容易被认出是模板的组合）。
2. **朱红只留给「要人动手」。** 危险、需干预、必填校验、以及需要确认的挂起作业。
   全站只有这一个饱和色；它出现，就意味着这里在等人。其余状态用**低彩度的墨色**
   （赭 / 靛 / 苔 / 淡墨）区分。
3. **结构用线，不用块。** 分区是一条 1px 的发丝线加留白，不是一张圆角卡片；
   状态是一个方角印章（左侧 3px 墨条 + 极窄内边距），不是一个胶囊徽章。
4. **「还没成真」的东西有纹理。** 骨架屏、空态、被移除封锁的作品用网点纸纹理；
   它表达的是「这张纸还没印出来」，不是装饰。

明确不采用的做法（都是「生成式默认脸」）：奶油底 + 高对比衬线 + 陶土色；
近黑底 + 荧光绿单色；报纸式满屏发丝线与零圆角密排；SaaS 卡片套件（同一个圆角、
同一个柔和阴影、加装饰渐变）；模板化外壳（每节一个全大写小标签、用 `·` 连接元信息、
小数据用等宽字体、链接后面加 `→`）。**现在的界面同时踩中了第 4 和第 5 条**——
`ui-eyebrow` 出现在几乎每个页头，卡片与投影全站一致，这就是「模板味」的来源。

## 4. 设计令牌

### 4.1 颜色（oklch，一份定义 + `light-dark()`）

| token | light | dark | 用途 |
| --- | --- | --- | --- |
| `--paper` | `oklch(0.973 0.004 95)` | `oklch(0.205 0.008 250)` | 页面底 |
| `--surface` | `oklch(1 0 0)` | `oklch(0.245 0.009 250)` | 面板 |
| `--sunken` | `oklch(0.949 0.005 95)` | `oklch(0.185 0.008 250)` | 表头、代码块、只读区 |
| `--ink` | `oklch(0.235 0.012 250)` | `oklch(0.930 0.006 250)` | 正文 |
| `--ink-2` | `oklch(0.470 0.012 250)` | `oklch(0.740 0.008 250)` | 次要文字 |
| `--rule` | `oklch(0.885 0.006 250)` | `oklch(0.330 0.010 250)` | 分区线 |
| `--rule-strong` | `oklch(0.620 0.010 250)` | `oklch(0.560 0.010 250)` | 控件边界（≥ 3:1） |
| `--tone-danger` | `oklch(0.500 0.160 30)` | `oklch(0.700 0.140 30)` | 朱：等人动手 |
| `--tone-waiting` | `oklch(0.480 0.070 75)` | `oklch(0.780 0.090 75)` | 赭：等系统/等料 |
| `--tone-active` | `oklch(0.440 0.080 255)` | `oklch(0.760 0.080 255)` | 靛：在动 |
| `--tone-success` | `oklch(0.450 0.060 155)` | `oklch(0.760 0.080 155)` | 苔：完成 |
| `--tone-muted` | `oklch(0.520 0.008 250)` | `oklch(0.600 0.008 250)` | 淡墨：已结束 |

- `app/api/status.py` 的 **tone 语义名一个字都不改**（`neutral/active/waiting/success/danger/muted`），
  只换 CSS 实现；Python 层继续不感知颜色。
- 每个 tone 的底色用 `color-mix(in oklab, var(--tone-x) 8%, var(--surface))` 推导，
  不再手写 10 处 rgba 字面量。
- 对比度由测试计算：正文 ≥ 4.5:1、控件边界 ≥ 3:1，两种主题都要过。
  `oklch()` 不被支持时用 `@supports not (color: oklch(0 0 0))` 回退到等价 sRGB 值。

### 4.2 字体

- 正文与标题：`"Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei UI", system-ui, sans-serif`。
  **不引 CJK 网络字体**：离线单容器、`font-src 'self'`，而中文字库动辄 5–15 MB。
- 数字与标识：`"IBM Plex Mono", "Cascadia Mono", Consolas, monospace`。
  可选自带一个小体积 woff2 子集（Latin + 数字，40–60 KB，OFL 许可证随文件放 `app/web/static/fonts/LICENSE`），
  只服务任务号、画廊号、大小、耗时、路径、时间戳。这是唯一需要额外体积的决策（决策点 D2）。
- 尺度（1.2 比例，基准 14px）：`12 / 13 / 14 / 16 / 20 / 26 / 34`，
  `h1` 用 `clamp(1.5rem, 1.2rem + 0.8vw, 1.875rem)`；行高 正文 1.6、标题 1.25、数据 1.4。
- 排版细节：标题 `text-wrap: balance`、段落 `text-wrap: pretty`、
  长串 `overflow-wrap: anywhere`（保留现有契约）、数字 `font-variant-numeric: tabular-nums`。

### 4.3 间距、圆角、层级、动效

- 间距 4px 基准：`4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48`（沿用现有 `--s-*`）。
- 圆角：控件 2px、面板 0、计数小牌 4px。**全站取消胶囊形**（现有 badge 是 999px）。
- 层级（阴影）：只有模态层有阴影；其余靠线。词表简化为 `--e-0/--e-1` 两档。
- 动效：120 / 180 / 240 ms，缓动 `cubic-bezier(.2,.8,.2,1)`；只保留三种用法——
  列表→详情的视图过渡、模态与抽屉的进入、进度数值变化；卡片永不做 hover 抬升
  （hover 只有线加深与标题下划线）。`prefers-reduced-motion` 下全部退化为瞬时。

## 5. 结构与线框

- 12 列网格，内容 `max-inline-size: 78rem`，装订边距随密度变化。
- 层级只有三级：**页头**（标题 + 一行事实 + 动作）→ **节**（发丝线 + 节标题）→
  **记录行**（发丝线分隔）。
- 页头取消 `ui-eyebrow`；元信息不再用 `·` 连接，改用 `/` 分隔或独立一行。
- 密度：`comfortable` 行高 56px、`compact` 40px 且字号 13px，仍只改 6 个测量 token。

```
活动 › 队列
┌──────────────────────────────────────────────────────────────┐
│ 队列                            [刷新] [全部暂停]      体检 ▸ │
├──────────────────────────────────────────────────────────────┤
│ 深度 12   最老等待 4m   24h 完成 37   卡住 2      ← 数字等宽   │
├──────────────────────────────────────────────────────────────┤
│ ▍ 需干预 2                                                   │ 3px 朱色墨条 + 发丝线
│ ▍ #1204  NSFW · 待补密码       打包   42m   ← 步骤时间线       │
│ ▍ #1187  种子无做种者          下载   6h    [重试][切源][释放] │
├──────────────────────────────────────────────────────────────┤
│ 进行中 5                                                     │
│   #1210 下载中  ███████░░░  68%  2.1/3.1MB  剩余 00:12        │
└──────────────────────────────────────────────────────────────┘
```

```
候选 › 待审核
┌──────────────────────────────────────────────────────────────┐
│ 候选 / 待审核             [搜索……] [每页 50] [＋手动添加]      │
├──────────────────────────────────────────────────────────────┤
│ ┌────┐ ┌────┐ ┌────┐ ┌────┐   封面 2:3，容器查询决定列数       │
│ │ 图 │ │ 图 │ │ 网 │ │ 图 │   「无封面」用网点纸，不闪烁       │
│ └────┘ └────┘ │ 点 │ └────┘                                   │
│  标题两行截断（balance）  └────┘   页码式 #gid 放右上角        │
│  作者 / 语言 / 类目                                            │
│  [✓选]  [通过并下载]  [元数据]                                  │
└──────────────────────────────────────────────────────────────┘
```

## 6. 组件改动清单

| 组件（宏） | 现状 | 目标 |
| --- | --- | --- |
| `badge` | 胶囊 + 淡底 + 圆点 | 方角印章 + 3px 左侧墨条 + 低彩度底；保留 `data-tone`/`data-code`/`data-live` 契约 |
| `cover_card` | 固定宽度网格 | `container-type: inline-size` 的封面格；`srcset`（缩略图服务已有 variant）+ 首张 `fetchpriority=high` |
| `table` | 视口断点塌成卡片 | 容器查询；粘性表头；`scrollbar-gutter: stable`；`:has()` 处理全选态 |
| `drawer` / `confirm` | `div` + `aria-modal`，无 trap | 原生 `<dialog>` + `showModal()`；`::backdrop`；`closedby`；`@starting-style` |
| `tabs` | 链接式（`aria-current="page"`） | 保持不变（它们是真页面）；新增「页内切换」时用 `role="tablist"` + roving tabindex |
| `skeleton` | 线性 shimmer | 网点纸纹理；`prefers-reduced-motion` 下静态 |
| `progress` | 原生 `<progress>` | 保留元素，改视觉；队列行内联显示百分比与剩余 |
| `empty_state` | 标题 + 提示 | 网点纸底 + 一句「下一步做什么」 |
| `pagination` | 有 hrefs / 无 hrefs 两分支（后者无处理器） | 删掉死分支，只保留 hrefs 形态 |
| `sort_button` | 无任何处理器 | 改为提交式表单按钮（无 JS 可用），或在页面上改成排序链接 |
| `timeline` | 竖线 + 节点 | 加步骤耗时（来自队列的 step 记录） |
| `bulk_toolbar` | Alpine `x-show` 控制显隐 | `:has(input:checked)` 控制，删除 Alpine 依赖 |

## 7. 平台能力矩阵

| 能力 | 现状 | 目标与触及位置 | 回退 |
| --- | --- | --- | --- |
| `@layer` 六层 | 靠注释约定顺序 | `ui.css` 包成 `tokens/base/layout/components/utilities/overrides`；`base` 层只允许 `*`、`img`、`:focus-visible` 三类裸选择器 | 无 |
| `light-dark()` | 暗色整块复制 40 条 | 删 `ui.css:195-234`；`data-theme` 只切 `color-scheme` | `@supports` 保留旧块一版 |
| 容器查询 | 16 个视口 `@media` | `main` / `.ui-panel` / `.ui-drawer-body` 加 `container-type`；表格→卡片、kv、筛选栏、封面格 | 视口断点保留到 R106 结束 |
| `:has()` | JS 打 `data-selected` | 批量条、字段错误、勾选行、空表格；`candidates.js:57-70` 可删一段 | 保留 JS 打属性 |
| `<dialog>` | 自制遮罩 4 处 | `ui.html:243-372` 两个宏重写；`ui.css:1146-1193` 换 `::backdrop`；删 `ui.js:361-377` 的 `settleOverlays` | 旧宏保留到该期提交前 |
| Popover + 锚点 | `realtime.js:464-480` 手工夹坐标 | `popover="manual"` + `anchor-name` + `position-try-fallbacks` | `CSS.supports` 分支保留 JS 夹取 |
| 视图过渡 | 手写滚动/焦点恢复 | htmx 2.0.4 `transition:true` + `view-transition-name`（封面/标题） | reduced-motion 关闭 |
| `content-visibility` | 长列表全量布局 | `.ui-log-row`、`.ui-record`、时间线 | 无 |
| 表单现代化 | 全服务端往返 | `field-sizing: content`（去 `7ch` 手算）、`:user-invalid`、`<search>`、`enterkeyhint` | 无 |
| 排版细节 | — | `text-wrap`、`scrollbar-gutter`、`dvh` + `env(safe-area-inset-*)`、`::selection`、`caret-color` | 无 |
| 分片与超时 | 主线程整段跑 | `scheduler.yield` 用于 `realtime.js:287-317` 行 diff 与 `ui.js:173-190` 时间格式化；`AbortSignal.timeout` 替代手写 120s 表 | 同步执行 |
| 图像性能 | `<img src>` 裸用 | `srcset`/`sizes`/`loading=lazy`/`decoding=async` | 无 |
| 无障碍 | 无 trap、无 forced-colors | `#main` 加 `tabindex="-1"`；`prefers-contrast`、`forced-colors` 分支；菜单 roving tabindex | 无 |

**静态资源与缓存**：`ui.css` / `ui.js` 引用加 `?v=<资源戳>`（内容哈希或短 commit SHA，
**不用版本号**——版本在本轮冻结），`/static/vendor/*` 与字体用
`Cache-Control: public, max-age=31536000, immutable`，`/api/v1/meta`、`/api/v1/queue`
加弱 `ETag` + `If-None-Match` → 304。

## 8. 无障碍与性能预算

- 焦点：所有模态改用 `showModal()` 后由浏览器提供焦点陷阱与 `inert`；
  抽屉关闭后焦点回到触发器；`#main` 加 `tabindex="-1"` 让跳转链接真正移动焦点。
- 对比度：tone 前景对底色、`--rule-strong` 对三种表面，全部由测试断言。
- 动效：`prefers-reduced-motion: reduce` 下禁用视图过渡与 shimmer；
  `prefers-contrast: more` 下把 tone 底换成实心描边。
- 性能预算：`ui.css` ≤ 75 KB（未压缩）、JS 总量（不含 vendor）≤ 90 KB、
  新增运行时依赖 **0**、CLS < 0.02、本地 LCP < 1.5 s（首屏工作台）。
- `content-visibility` 只用在确定高度可估的重复行上，避免滚动条跳动。

## 9. 需要同步修改的既有测试

`tests/integration/test_ui_shell.py` 里有六组直接读 `ui.css` 文本的断言，属于契约，必须
**保留语义、更新写法**，每条在提交说明里写理由：

| 位置 | 断言 | 处理 |
| --- | --- | --- |
| `191-205` | 主题在首屏前应用、`data-theme="auto"` 不入 DOM | 保留；bootstrap 脚本改为单一来源（`base.html` 与 `login.html` 共用一段 include） |
| `237-254` | `ui.css` 是唯一样式表、`app.css` 已删 | 保留 |
| `529-549` | 骨架属性 `data-pending` 同时被模板/CSS/JS 认识 | 保留；网点纸实现仍在同一属性上 |
| `588-611` | `box-sizing: border-box` 与控件 `width/max-width/min-width` | 保留；断言改为在 `base` 层里查找 |
| `614-642` | 不使用 `overflow-wrap: break-word`、日志行 `min-width: 0` | 保留 |
| `645-661` | 定宽输入框是类不是内联样式 | 保留；新增「整页无内联 style」的扫描 |

新增扫描：模板用到的类必须在 CSS 中存在；CSS 不得出现白名单之外的裸元素选择器；
断点只能是外壳级的两个；`aria-*` 只出现在它定义的元素上（沿用现有扫描）。

## 10. 分期与验收

**R105 设计地基**（无迁移）

1. `@layer` 六层 + oklch token + `light-dark()` + 流体字号 + 圆角/阴影标尺。
2. `/ui-kit` v2：token 表、tone 矩阵、全部控件、空/错/加载态一次渲染完，作为视觉沙盒。
3. 对比度测试 + 「整页无内联 style」测试 + 资源戳。
   验收：暗色只有一份定义；两种主题 AA 全过；`/ui-kit` 覆盖全部状态。

**R106 组件与动效**（无迁移）

1. `<dialog>` 四处 + popover 菜单 + `@starting-style`；删除 `settleOverlays` 与 `[x-cloak]`。
2. 容器查询接管表格/kv/封面格/筛选栏；`:has()` 接管批量条与字段错误。
3. 页面语言重做（工作台、候选、活动三页先行），视图过渡接入 htmx。
4. DOM 脚本（jsdom）扩三条：对话框打开/关闭/焦点回归、swap 后对话框销毁、popover 键盘。
   验收：无焦点陷阱缺失；关闭 JavaScript 时表单仍可用；CLS < 0.02；CSS/JS 体积在预算内。

## 11. 备选方案与取舍

- **引入 Tailwind / 组件库**：要构建步骤、要 npm 依赖，与「单容器、无构建、vendor 只放三个文件」
  的部署形态冲突；而且换不来题材化的视觉。
- **只改配色**：改动最小，但「模板味」来自结构与排版，不只是颜色。
- **重排信息架构**：现在的六域导航是经过多轮验收的，重排会把风险从视觉扩大到行为；
  本轮不动。
- **迁到原生 ESM**：语言层面更现代，但 `tests/web/*.cjs` 用 `win.eval` 读文件，
  迁移要重做测试夹具；收益与风险不匹配，暂不做（决策点 D3）。

## 12. 回滚

- R105/R106 只改样式、模板与脚本，不碰数据库；回滚即回退提交。
- 资源戳会让旧缓存失效一次，回滚后需再刷一次；不影响数据。