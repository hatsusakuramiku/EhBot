# EhBot — Agent Notes

**Latest R101 implementation handoff (2026-10-18; committed locally):** `0.3.0rc14 / schema041` (version unchanged). EH torrent concurrency is now an operator setting (`torrent_concurrency`, default 3, range 1–16) rather than the former hard-coded one; a parked seederless torrent consumes one slot instead of blocking every later EH torrent. Newly added EhBot hashes are force-started by hash, without changing qBittorrent's global queue preferences or existing seeds. Migration 041 only registers the new setting scope. Targeted torrent/queue/settings/migration regression passed; no full suite, push, release or deployment. See `TORRENT_CONCURRENCY_PROPOSAL.md` and progress R101.

**Latest R100 implementation handoff (2026-10-17; committed locally):** `0.3.0rc14 / schema040` (version unchanged). External qBittorrent owns its seeds: cancel/retry/switch/remove stop only local work, readable existing infohashes are reusable, and delivered torrents leave the active queue without polling seeding. `TORRENT_KEEP_SEEDING`, `stop-seeding` and seed notes are removed; migration 040 releases historical handles and stored settings. Targeted regression covered 16 related files (257 collected), including the exact historical `STOPPING` cancel/retry path; `compileall`, `git diff --check` and `uv lock` pass. No full suite, push, release, deployment or real supplier/database operation. See `TORRENT_REMOTE_LIFECYCLE_PROPOSAL.md` and progress R100.

**Prior P12 final acceptance (2026-10-17):** P11/R98 committed `22a29468397f3cdab76f643046c03035889c272f`, rc14/schema039. P12 is finally accepted on Windows and real Linux/Docker. Linux `scripts/verify_docker_linux.py --offline --suite`: **3/3 stages PASS, exit 0**; managed 7-Zip 15/15 PASS, offline install fails closed, full suite **3093 passed in 4266.07s, 0 failed / 0 error**. The pre-fix Linux census was 3090 passed / 3 failed; all three were test-contract/isolation defects (CAS retry, a 3 s liveness ceiling, unmocked ExHentai metadata) repaired without product changes. POSIX guardian/cancellation passed directly on Linux (7 passed). The Windows full suite remains **3093 passed in 2040.33s, exit 0** (JUnit 0 failure/error/skip). See `P12_ACCEPTANCE_AUDIT.md` and progress R99. No migration changed; 027–039 stay frozen. Exclude only the pre-existing models.py BOM delta. No push, release, deployment or real supplier/database operation.

**Authoritative P10/R97 acceptance (2026-10-16; overrides all historical continuation notes below):** rc13/schema039, 3088 collected only; 152 JUnit reports filtered to current full node IDs/latest report mtime yield 1623 distinct passed, zero failure/error/skip. The concentrated P10 group passed612/0(765.424s). Final source/ingestion/038-upgrade/detail group passed82/83, then the complete39-case detail file passed after fixing its clock-dependent fixture; no product assertion was relaxed. WS cancellation/maintenance four-file76/0 and real HTMX/Alpine root/proxy passed. Shared work, review, download/pack/removal, downloaded/dedup/manual, settings/rules/profiles/toolchain, AI and credential commands, maintenance and v2 contracts are accepted. Manual gallery/preview/magnet corrections now use the same CAS/receipt core; gallery merging also guards the observed target throughout durable stopping. Upgrade preserves old references with NULL guard and reinitialize retains a new guard; failed039 DDL leaves no column.027–038 unchanged;039 freezes with this phase commit. P10 is committed as f03c97717acda8906288eb9a77275d6048602f9b;172 committed blobs/index-empty/frozen027–038 verified.039 is frozen. P11/R98 was subsequently committed as 22a29468397f3cdab76f643046c03035889c272f. The first commit failed due to missing author config; the retry used the same author as the preceding four phase commits via command-only overrides, without editing global configuration. Keep models.py UUID/revision changes, exclude only its pre-existing BOM delta. No whole-suite run, real supplier/database upgrade/push/release/deployment. P12 has since been accepted by R99 on Windows and real Linux/Docker (see the top paragraph). See P10_API_CONCURRENCY_AUDIT and PHASES.

> **Reading order:** the top R101 handoff is current; the P12 acceptance paragraph records the preceding accepted baseline. Entries below them are chronological snapshots; any "pending / unaccepted / not started" statement before R100 is historical and superseded.

**Historical P10 maintenance/native continuation (2026-10-16; superseded by R97 acceptance above):** RearchiveCommands now backs JSON/WS/native whole-library maintenance with a fixed scope, per-work UUID/revision, exact artifact, path policy and cached answer. Planning reads local data only; missing metadata/model work belongs to admitted workers. Child CAS/pin/enqueue/receipt commit together; moves reuse the original relocation journal and roll back files on receipt failure. Invalid paths park only during actual submission. Incomplete batches have a read-only GET receipt and explicit same-key resume. A duplicate meeting another caller's PREPARED move returns retryable409 instead of saving a permanent refusal. A125-work test verifies no100-item truncation or late scope expansion. Cache clearing has an independent path-cache revision and fixed DELETE rowcount; replay cannot clear later answers.039 scopes/triggers and real038 upgrade/reinitialize/DDL rollback are covered;027–038 remain unchanged. Native WS mobile/desktop now both receive api.* and v2.*, without web.* or reveal. Maintenance drafts use existing settings form preservation, including original versions/keys and force/dry-run.

Latest five-file maintenance/038/v2/WS57/0(66.265s), seven-file archive/recovery/settings/DB/old-planner214/0(125.790s), native maintenance12/0 and root/proxy realDOM passed.3071 collected only;142XML/current complete IDs/latest mtime yield1579 distinct passed, zero failure/error/skip, not a whole-suite run. All new P10 integration contracts plus old settings/API/identity/accounts/queue are being rerun as one targeted phase group; inspect the live handle/report before acceptance. P10 remains unaccepted/uncommitted,rc12/experimental039,HEADf60412b; P11/P12 pending. Finish phase-wide acceptance then stage code/tests/docs, review staged diff, local commit, verify/record SHA before P11. Retain downloads/models.py UUID/revision changes; exclude only its pre-existing BOM delta. No real supplier/database upgrade/push/release/deployment.

**Historical P10 credential continuation (2026-10-16; superseded by R97 acceptance above):** CredentialCommands now covers vault upsert/delete and API Key generate/revoke across HTTP/WS/native forms. Independent vault/api-key versions, password UUID/item revisions, private-key HMAC and atomic CAS/write/safe receipt are in experimental039. Only the first committing mint response contains plaintext; replay/reinitialize/cancelled-response never rotates or reveals it again. Native generation directly returns200/no-store; pending_api_key/GET reveal slot removed. Another password login cannot read plaintext. API Key bearer cannot manage keys403 PASSWORD_LOGIN_REQUIRED; password Cookie/access bearer can. Conflict forms retain original identity/version/key and nonsecret fields; secret input is browser DOM property only. Background refresh keeps the first plaintext only while public_id matches; replacement/revocation/navigation clears it. Conversion captures ArchivePasswordAttempt UUID/revision with the decrypted input and only promotes the unchanged enabled entry.

Latest public/legacy four-file200/0 (304.32s), core/real038-upgrade/archive three-file46/0 (22.93s), adjacent public/cancellation/conversion-logging/database four-file43/0 (14.75s), real HTMX/Alpine root/proxy passed; overlapping groups. 3039 collected only;126XML/current full node IDs/latest mtime yield1439 distinct passed, zero failure/error/skip, not a whole-suite run. Next v2 task lifecycle/capabilities/legacy mappings and global entry/draft audit; unreachable complete_if_ready/_torrent_verify removal remains. P10 unaccepted/uncommitted, HEAD f60412b, rc12,039 unfrozen,027–038 frozen; P11/P12 pending, Linux guardian remains P12, goal active. Only whole-phase acceptance permits stage/review/local commit/verified SHA before P11; exclude only pre-existing downloads/models.py BOM delta. No actual supplier/database upgrade/push/release/deployment. See PHASES and P10_API_CONCURRENCY_AUDIT.

Telegram-sourced manga review and CBZ archiving service. Single container,
SQLite in WAL mode, one administrator, FastAPI + Jinja2. Pipeline:
message -> candidate -> review -> download -> pack.

**Scope ends at the archive.** Download, convert to the target archive format,
plus a few operator-convenience management items. Detailed book/library
management belongs to downstream tools.

Where that line now sits: the library domain was deleted on 2026-08-26 and partly
restored on 2026-08-28 as `/downloaded`, which is `EHBot.md` §1.3.1 and nothing
more — list what has been downloaded, batch repack / remove / redownload, rename
or relocate one book. It is an operator console, not a library: there is no
`library_items` table (the domain reads `download_jobs` + `artifacts`), no reader,
no shelves or collections, no import scan of files this service did not download,
and no cover extracted from a CBZ's first page. A work's detail page is still only
`/works/{id}`. Do not grow it past that list.

**Every document named here lives in `AgentHelp/`, beside this file.** The root
holds only `README.md` (operator-facing: what this is and how to deploy it) and a
pointer stub at `AGENTS.md` that the agent convention requires to sit there. A
bare filename in these documents means `AgentHelp/<name>` unless it is `README.md`
or a path under `app/` or `tests/`.

**Read `PHASES.md` first**: it is the one-line index of every phase with the
`progress.md` line to jump to, so a session does not open the 5000-line log to
find out where the project stands. Read `progress.md` bottom-up only after that;
it ends with a handoff section naming the next phase. `EHBot.md` is the
requirements spec, `DEVELOPMENT_PLAN.md` the phased plan,
`COMPETITIVE_ANALYSIS.md` the research the UI refactor is based on. The
`*_PROPOSAL.md` files are per-feature design records, and `findings.md` /
`task_plan.md` hold research notes and the phase ledger.

## Working agreement: plan first, then implement

**Non-negotiable workflow for this repository.** A task is not started from the
prompt alone:

1. **Write a proposal first.** For any change that adds or changes operator-visible
   behaviour, write the design to `AgentHelp/<FEATURE>_PROPOSAL.md` before writing
   product code: the requirement, the current behaviour, the chosen design, the
   alternatives considered, the interface/page impact, the migration, the test
   plan, and the documentation that must change.
2. **Stop for review.** Present the proposal and wait for the operator's explicit
   go-ahead. The operator asked for this by name (2026-10-01): 「先寫方案後開工，
   審閱之後再動手」. Do not implement "while waiting" — the review is the gate.
3. **Implement only after approval**, one phase = one commit, proposal and code
   and tests and `progress.md` / `PHASES.md` / `README.md` / `docs/USAGE.md`
   together. A proposal that ends up as `*_PROPOSAL.md` stays beside the code it
   describes.
   After each phase passes its acceptance checks, stage only that phase's changes
   and immediately create its local commit before starting the next phase. Review
   the staged diff first; record the resulting SHA in the handoff. Staging alone
   does not complete delivery. If the commit fails, record the reason and keep
   the phase marked as awaiting commit. Local phase commits are authorized by the
   operator (2026-10-15); pushing, releasing and deploying remain separate actions.

This applies to the agent docs too: a change to these notes is itself a small
proposal-and-review step when it is not part of an approved phase.

## Session start

- Run `codegraph sync` (from the repository root) before touching code. It keeps
  the local symbol/graph index in `.codegraph/` fresh, which is what makes
  `codegraph search` / `codegraph symbols` / `codegraph deps` a fast way to find
  an implementation instead of grepping. `.codegraph/` is git-ignored and stays
  local. The CLI is `@lzehrung/codegraph` (installed via npm), and the Codex
  skill/MCP entry was written by `codegraph install codex`.
- Read `PHASES.md` for the current phase, then the matching R-entry in
  `progress.md` before changing anything in the area it covers.

## Environment

**Host note:** this checkout is currently run on a **Linux container**, so
`.venv/bin/python` (not `.venv\Scripts\python.exe`), `bash`, `rg` and the
POSIX toolchain are what apply; the `codegraph` CLI and npm are available. The
PowerShell notes below are the operator's **Windows** host, kept because a
change must run on both. When they disagree about a command's spelling, trust
the Linux form on this host.

### Windows / PowerShell 5.1 host

These are not preferences; each one silently corrupts output or wastes a cycle.

**Never write Chinese text directly through the shell.** The console input
encoding is GB2312, so redirection and here-strings mangle it. Write files as
UTF-8 without BOM:

```powershell
$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($path, $text, $enc)
```

Read with `[System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)`,
or `Get-Content -Encoding UTF8`.

**Editing Python/CSS reliably:** write a patch script to `$env:TEMP\x.py` using
the UTF8Encoding call above, then run it with `.\.venv\Scripts\python.exe`.
Inside the script read via `io.open(p, encoding="utf-8")`, write via
`io.open(p, "w", encoding="utf-8", newline="\n")`, and `assert old in src`
before replacing so a failed match is loud rather than silent.

**Python:** always `.\.venv\Scripts\python.exe`. There is no `uv` module.
Printing non-ASCII from `python -c` raises `UnicodeEncodeError` unless you set
`$env:PYTHONIOENCODING="utf-8"` — easier to write output to a temp file and
`Get-Content -Encoding UTF8` it.

**`rg.exe` is not usable** (access denied). Use `Select-String`. Note it has no
`-Recurse`; pipe from `Get-ChildItem -Recurse -Include *.py`.

**`.git` is read-only to the sandbox.** `git add`/`commit` need escalated
permissions. `git status --short` works but prints a harmless
`.config/git/ignore: Permission denied` warning.

**`data/private/` is unreadable**, so bare `Get-ChildItem -Recurse` from the
repo root fails partway. Scope recursive listings to `app`, `tests`, etc.

## Tests

**Temporary artifacts:** do not recreate `.scratch/`. Keep permanent regression
tests in `tests/`; put disposable reports and fixtures in task-specific system
TEMP directories. After the process exits, record results in `progress.md`, then
remove only those exact directories. Git and Docker ignore `.scratch/` as a
fallback; ignoring a directory is not a reason to retain unnecessary files.

**Run only what the change touches.** A full sweep is ~20 minutes on Linux
(1500+ cases, almost all of it argon2 password hashing), which is far too slow
to sit inside an edit loop. Default to the specific files -- the unit test for
the module you changed plus any integration test that exercises it -- and run
the whole suite **only when the operator asks for it**, or before a release the
operator has asked you to cut. Say which files you ran in the delivery note
instead of quietly running everything.

Two corollaries: a red test in a file you did not touch is a pre-existing fact
worth reporting, not something to re-run the world for; and the baseline below
is a *release gate*, not a per-edit requirement.

There is **no `pytest-timeout` plugin**, and a PTY swallows pytest's summary
line, so when you do run a wide sweep, run it as a job and read the JUnit XML:

```powershell
$job = Start-Job -ScriptBlock { Set-Location 'E:\Workshop\VSCode\EhBot'
  & .\.venv\Scripts\python.exe -m pytest --no-header -q --junitxml="$env:TEMP\pt.xml" 2>&1 | Select-Object -Last 20 }
if (Wait-Job $job -Timeout 500) { Receive-Job $job } else { "TIMEOUT"; Stop-Job $job }
Remove-Job $job -Force
$s = ([xml](Get-Content "$env:TEMP\pt.xml")).testsuites.testsuite
"tests={0} failures={1} errors={2}" -f $s.tests, $s.failures, $s.errors
```

**Baseline: 2213 collected（R90 2026-10-14 collect-only）; last full-suite result: 2014 collected, 0 failed（R81–R84）。** R90 / P3 净增 72；相关 29 文件完整运行 625/0，最后三文件复验 51/0，按用例取最新结果共 628 个不同用例通过，0 failed / 0 skipped；包含真实 7-Zip 27 条；rc6/029，无发布。逐项完成核验见 `R90_COMPLETION_AUDIT.md`，未运行整库测试。 Ending below this is a regression.
**Latest baseline extension:** R85 2037（仅收集）-> R86 2064（仅收集，相关 545 条最终通过）-> R87 2101（仅收集，相关 637 条最终通过；无迁移、无发布）-> R88 2113（仅收集，相关 370 个不同用例最终通过；026/rc4，无发布）-> R89 初验 2134 / 453 个不同用例最终通过（027）-> R89 复核 2141 / 相关 19 文件完整 460 条通过（028/rc5，运行停止操作只持久受理、P3 接续物理停止，无发布）。
**Completed P3 / R90:** 029 records remote intentions, attempt paths and independent removals; local requests/threads/process trees drain before slot release. Target preflight runs before revocation and is revalidated at acceptance. New shared torrents are refused; pollers must verify the original instance and attempt tag before progress/delivery. Durable stops/removal manifests recover independently of deleted business rows; re-added work waits for cleanup. Refile and CBZ publication check execution identity. Full publication crash recovery is P8; worker sessions/heartbeats/budgets are P9. P4 account registry and credential revisions come next. Read the R90 audit and implementation-plan handoff; do not reimplement P3 or treat its tests as whole-suite/release acceptance.
R90 extends R89 2141 -> **2213 collected only / 628 distinct related cases finally passed**, 029/rc6, no release.
**In-progress P4 / R91:** R90 commit is `5be84e1`. Workspace adds uncommitted 030 and `app/connections/accounts.py`: independent disabled account configurations, immutable credential files, partial CAS edits, exact version reads, masked summaries and explicit configuration reveal excluding TG session; repeatable/concurrent legacy import with retained markers. **2231 collected only** (+18); four full files (account_registry/database/running_removal/secret_store) **56/0**, 10.595s. Import is not wired to startup; runtime/stop binding, lifecycle/login APIs, command receipts and UI remain unfinished. Existing connection behavior has not changed; do not claim multi-account listening or persistent disconnect is delivered. Keep rc6 until full P4 acceptance, do not modify frozen 027-029.
**P4 continuation:** workspace now has account lifecycle/runtime/commit guards, 030 pending-operation/dependency/receipt tables and exact attempt credential bindings. **2250 collected only** (+37 over R90); ten full files **116/0**, 23.241s. ConnectionManager/wiring still use legacy secrets and destructive disconnects; actual provider/startup/API/UI integration remains required before rc7 or P4 acceptance. Latest details are in R91 progress and the implementation plan. `.scratch` is ignored and cleaned after recording results; do not retain reproduction scripts or test artifacts.

**Current baseline / completed P4 R91 (supersedes the earlier historical snapshots above): 2280 collected only / 322 distinct related cases finally passed; rc7/030.** Sixteen full integration files passed 321/0 (274.521s); after the final login-cancel revision check, service/accounts_api passed 28/0 (14.805s), with overlap replaced by the latest result. Actual production wiring is AccountService; startup restores explicit activation, provider/listener/manual-add requests hold immutable leases, and old unversioned connection writes refuse changes. Shared account API, independent login challenges, fixed masked stop results, CSRF/no-store reveal, runtime health and Web masks/editing are connected. Three kinds retain configuration/session through disable/restart/re-enable. Account and realtime DOM scenarios pass with real HTMX preserved nodes. P4 is accepted; 027–030 are frozen. Next is P5 unified ingestion keys; P6/P7 remove the per-kind runtime limit. No whole-suite run, push, release, deployment or real supplier use; see R91_COMPLETION_AUDIT and progress. Temporary reports/dependencies are cleaned after recording results.

**In-progress P5 / R92 storage/identity slice:** 2314 collected only (+34 over R91); five full files passed 91/0/0 skipped (6.707s). Uncommitted 031 creates ingest_entries and observation/account identity fields; entries.py has atomic registration, claims/renewals, bounded retry and stale-result finalization; Bot/MTProto parse reliable origin coordinates. Main ingestion/manual paths still use the old gate/save flow; historical backfill/conflict arbitration, unique gid, key upgrades, edits/removal generations and active-merge stops remain required. This is not P5 acceptance; rc7 unchanged, 031 not frozen. Latest progress and implementation-plan handoff name the next exact wiring steps. No actual supplier use, deployment or full-suite run.

**P5/P6 continuation, 2026-10-15 (supersedes that storage-only snapshot):** 031 now performs transactional legacy reconciliation/backfill and non-null gallery uniqueness. Bot and MTProto share durable admission before AI; manual validation reserves the same key before EH, then commits candidate/metadata/torrents/cover/ownership together with renewal serialized against publication. Gallery correction and reply-based identity completion use durable reference changes; source edits/deactivation persist until their selected execution actually exits. The P3 operation loop processes both after restart, superseding old retry/switch intentions. Stopped merges retain jobs/artifacts/attempts, approvals and manual/locked fields. Removal generations isolate late old observations from proven new direct posts. TG jobs bind observation/revision/account and verify cross-account shared-channel media. Same-kind activation is enabled in this unfinished worktree. **2383 collected only**; latest targeted evidence is in progress. P5 still needs final contract audit and acceptance; P6 source-management UI/API, legacy shared-rule migration, full listener/failover contracts remain. Do not claim P5/P6 accepted, freeze 031, raise rc7 or deploy this intermediate worktree. P3–P12 goal stays active; do not redo P4 or the already-connected ingestion/backfill.

**Latest P6 download replacement slice (2026-10-15):** 2569 collected only (0.94s). Twelve full related files passed 197/0 (49.712s); the final failover file passed 11/0 (3.992s) after adding the old-attempt completion fence and Bot getFile identity-change contract. By latest node result this is 198 distinct cases, not a final whole-group rerun or whole-suite result. Uncommitted 035 allows only a physically confirmed internal replacement operation to resume the same task; finite account pools, independent attempts/staging, exact document identity, private observer coordinates, restart/upgrade, cancellation and rollback have contracts. P5/P6 remain unaccepted; 031-035 are unfrozen and rc7 unchanged. Next audit account-lifecycle-triggered replacement and explicit retry selection, then the remaining P5/P6 requirements. Temporary test output is recorded and removed; formal tests remain in tests/.

**Compare `collected`, not `passed`:** the twenty-seven `test_seven_zip_real.py`
cases skip or run depending on whether the host has a real toolchain in
`data/tools/7zip/`, so `passed` is 1741 on a machine that has one and 1714 with
twenty-seven skips on a machine that does not. Install it on a POSIX host with
`.venv/bin/python -c "from pathlib import Path; from app.archive.toolchain import install; install(Path('data/tools'))"`
(`data/` is ignored, so every host installs its own; the download is digest-pinned
by `RELEASE_ASSETS`). R36 fixed the two toolchain tests that used to pass only on
Windows, so 0 failed is now true on Linux as well. (An older note gave 927 for the second
case, which was simply wrong. Baseline moves per phase:
R0 439 -> R1 524 -> R2 569 -> R3 592 -> R4 635 -> R5 663 -> R6 708 -> R8 809 ->
R9 820 -> Telegram user account 866 -> R10 939 -> R11 985 -> R12 1018 -> R13 1029
-> R14 1039 -> R15 1068 -> R16 1079 -> R17 1119 -> R18 1122 -> R19 1154 -> R20 1163 -> R21 1174 -> R22 1181 -> R23 1192 -> R24 1207 -> R25 1251 -> R26 1252 -> R27 1310 ->
R28 1360 -> R29 1435 -> R30 1465 -> R31 1497 -> R34 1506 -> R35 1508 -> R36 1508 ->
R37 1512 -> R38 1513 -> R39 1515 -> R40 1535 -> R41 1537 -> R42 1544 -> R43 1547 -> R44 1550 -> R45 1552 -> R46 1555 -> R47 1557 -> R48 1564 -> R49 1575 -> R50 1650 -> R51 1672 -> R52 1690 -> R53 1728 -> R54 1741 -> R57 1743 -> R58 1752 -> R59 1775 -> R60 1792 -> R61 1850 -> R62/R63 1871 -> R64–R80（移动端 API 补口 + 设置写入九区，逐期只做定向回归、未跑全量）-> R81–R84 2014（R81 活动页标题改作品名 + 每页条数、R83 `Series` / 自动添加系列、R84 彻底移除「要求修订」；这几期是 R64 之后第一次补跑整库，`pytest tests` = 2014 collected / 0 failed）-> R85 2037（仅收集；分页无上限 + ComicInfo 就地同步与自定义字段，相关 418 条最终通过，未跑整库）-> R86 2064（仅收集，相关 545 条最终通过）-> R87 2101（仅收集，相关 637 条最终通过）(R36 只修好两个此前在 Linux 上必红的工具链用例，数量不变；R37 新增四条
原档下载用例，R38 新增一条：取码与提交验证码必须落在同一个会话上；R39 新增两条：来源按钮重抓已完成的下载
（服务层一条、路由一条）；R40 新增二十条：MTProto 消息翻译八条、下载来源优先级六条、账户轮询摄取三条、
选路按 file_id 与优先级判定三条（另有一条旧用例被替换）；R41 新增两条：AI 路径缓存随候选合并搬迁、
迁移 021 的升级路径（旧表未带 CASCADE 时删除候选会报外键错）；R42 新增七条：MTProto 断点续写四条、
日志白名单一条、账户轮询失败自述一条、Bot 下载原子写两条（原有一条 partial-file 用例被替换）；
R43 新增三条：冷会话按会话列表解析频道、解析失败只扫一次列表、轮询端到端读取未曾见过的频道；R44 新增四条：读不出的来源只报一次并在后续轮询跳过（原有的一条失败自述用例被替换）、重新保存来源会重跑检测、检测本身失败则放弃本轮、保存来源的 Web 路由触发重检（净 +3）；R45 新增两条：MTProto 下载按 Telethon 的真实签名取整条消息、下载失败把兜底错误码背后的原因写进 `download_job_failed` 的 `error_detail`；R46 新增三条：下载路径改用独立的（长传输）Telethon 客户端、Telethon 自身重试耗尽抛出的 ValueError 译成可重试的 `TELEGRAM_USER_UNREACHABLE`、传输客户端的关键重试参数用 stub telethon 钉住；R47 新增两条：真实图片签名免过压缩率门、没读到成员字节时（7z/rar）该门照旧生效；R48 新增七条：7z 固体块按块判比例（单元一条）、触发块才读一次成员头并据此放行/拒绝（单元三条）、块未触发不读头、`-slt` 解析 `Block`、真 7zz 端到端两条（平坦页放行、压缩垃圾拒绝）；R49 新增十一条：来源页按需读账户自己的会话列表（单元六条：广播频道/超级群/小群/私聊各自归类、只有用户名时仍有名字、读不出来的实体按 ID 正负兜底；集成两条：会话按类别与名称排序并顺手填好实体缓存、未登录或只有半份凭据时点名拒绝；Web 三条：来源页读出账户会话并把选中行预填进表单且不写入来源、未登录时说明原因且伪造的预填被同一符号规则拒绝、两个新端点要求 CSRF）；R50 新增七十五条：解析规则（默认只收 Eh 链接、宽松读取/严格校验、六条判定路径与标题规则、往返，单元二十五条）、AI 候选判定（输出解析、未开启/无链皆 skip、拒绝与通过、覆盖开关、失败兜底、请求体与 scope，单元十六条）、彻底删除（`remove_work` 清全部兄弟 job、`purge_work` 的记录/文件/审计/在途守卫，单元七条；页面两个删除动作与文件取舍，集成五条；候选列表批量删除三条，含一个不能审核的 Tab 上也能删）、来源批量（启停/删除/套用规则与批量添加，集成七条）、022 迁移与墓碑语义四条；另有既有摄取用例改为「宽松解析方案」夹具。R51 新增二十二条：内置解压器的方法白名单与错误分类（单元两条）、准入阶段按 profile 回退而密码失败不回退、无回退 profile 时给出可操作错误（单元三条）、旧式 `.rNN` 分卷双向发现与缺卷按实际命名报出（单元两条）、跨挂载打包先硬链接后复制、被拒时退回复制（单元两条）、真 7-Zip 下的 AES-256 / Deflate64 回退与普通 ZIP 不牺牲流式路径（集成五条）、真 RAR 夹具的 RAR3 / RAR5 / `-hp` / 固体 / `.partN` / 旧式 `.rNN` 全流水线（集成八条，夹具由 `scripts/make_rar_fixtures.py` 生成后提交）。R52 新增十八条：手机底栏直连、每域首页可达全部子页、外壳无第二菜单（集成三条，重写既有一条）；候选与已下载卡片全量中文标签、已下载卡片补来源/页数/大小（集成两条）；来源纳入已下载搜索与 `dir=asc|desc` 双向排序（集成三条）；`/settings/ai` 总开关、两个功能页的控制链状态、候选判定独立模型链（集成三条）；候选判定改用 `CHAIN_SCOPE_CANDIDATE`、总开关关闭时零调用（单元两条，重写既有一条净 +1）；`ConversionService.path_source()` 总开关分支与调用数（单元两条）；作用域注册表与候选/路径两条「全部失败不回退全局默认、全局模型零调用」回归（单元五条）；更新 snapshot 透传 `search_providers`/`direction`（既有一条）与 `CANDIDATE_SORT_ORDERS` 导入。R53 新增三十八条：凭据线格式与存储记录（三种前缀签发/解析往返、不碰撞、十种畸形形状拒绝、sha256 与常数时间比较、过期与撤销是两个独立事实，单元二十二条）；移动端鉴权端到端（登录签发、Bearer 直达、初始密码未改拒绝、错密码/空密码、API 与页面登录共享锁定、畸形/未签发/refresh 当 Bearer、过期 access、Bearer 免 CSRF 而 cookie 会话仍要求、refresh 轮换、logout 整族、whoami、改密吊销密码令牌，集成十六条）。R54 新增十三条：单 Key 生命周期（全新部署无 Key、明文只显示一次、快照不含明文/哈希、再次生成使旧 Key 失效且库里恰好一条有效、撤销后可再生成、Key 免 CSRF、改密保 Key、access logout 不动 Key、生成需会话与 CSRF）与令牌有效期（保存到登录响应、越界拒绝）。R32 与 R33 的新增用例此前没有并进这个数，R34 一并算清；R57 新增两条：页面路由名不再被 API 同名处理函数劫持、登录表单 action 指回 `/login`；R58 新增九条：自动驳回规则（驳回规则命中即置已驳回并写 `AUTO_REJECT` 快照、优先级让通过/驳回互相压过、停用的驳回规则不触发，集成四条）与网页动作（保存并显示徽章、编辑回填、试跑报告动作、未知动作被拒，集成四条），迁移 024 的缺省回填与非法值拒绝（集成一条，另扩既有数据库用例）；R59 新增二十三条：去重排序/分组与执行（单元十一条）、已下载去重页/动作/API（集成五条）、数据库查询（集成三条）、重发同画廊被忽略与并发裁决（集成净 +1）、无 ID 候选不被自动规则处理（集成一条）、无 ID 通过先确认（候选页一条）与作品详情页无 ID 提示（一条）；R60 新增十七条：手动添加判重（同画廊 / 同 infohash 第二次 409 且带「查看已有候选 #N」、同 ID 不同 token 也拦、被拒的重复不改动已有行，集成五条）、磁链判重与删行后可重加（集成两条）、预览 slug 解析与摄取闸门（单元五条：运营者例子、两种日期形状、三类反例、多 URL；集成两条）、自动决策匹配详情与列表行筛选原因（详情页两条、候选页一条；另改两条卡片的标签断言）；R61 新增五十八条：搜索语法（解析器单元四十四条：块与自由文本、引号、通配与字面量、`-` 排除、分段退化五种、数值字段不参与、`status:`/`source:` 双向、chips 文案与 × 移除、编译参数顺序与转义）、数据库层检索（集成七条：标签不误命中其它字段、整体匹配与 `%` 模糊之别、排除与字段限定、自由文本多词 AND、已下载同语法含 `ArtistRaw`、`source:`/`status:` 只在本页生效、坏查询不抛错）、网页（候选四条：chips、退化提示、点标签两个动作、载荷 `search_filters`；已下载一条、作品详情一条）、搜索把 `%` 当通配而 `[%]` 当字面量（单元一条））；R62 新增十九条：标题取值与「没有标题」的语义（`title_subquery()` 排序、日文优先、跟随「标题来源」、画廊压过 Telegram、列表/详情两个投影同解，解析单元七条）、启动一次性维护（只删三类非人工行、人工/锁定不动、删完落回待补充、标记幂等，集成六条）、抓取 worker（只取三个状态、最新优先、抓到转待审核、抓不到仍待补充、失败退避、摄取唤醒，集成六条），另有一批既有用例按「摄取不再写标题」的新契约改写（`test_candidate_ingestion` / `test_candidates_web` / `test_work_detail_web` / `test_exhentai_torrents` / `test_database` / `test_source_rules` / `test_review_actions` / `test_metadata_rule_evaluation` / `test_telegraph_workflow` / `test_torrent_workflow` / `test_auto_approval_workflow` / `test_downloads` / `test_connection_manager`，并删掉 `title_required` 相关断言）；R63 重写手动添加十一条：只认 Eh 链接（磁力 → 400）、未配置连接 → 400 且不建候选、链接无效 → 400 且不建候选、重复 → 409 + `existing_candidate_id`、正常 → 303 到 `/works/<id>` 且元数据已落库、预览链接可添加). There is no R7 — that number
was the library domain, deleted on 2026-08-26; its narrow replacement is R10.)

**P5 operation-result continuation, 2026-10-15:** 2398 collected only (+15 operation contracts). Shared safe operation reads/CAS retries and receipts now back HTTP/WS/Web status, failure feedback and merged-work redirects. Failure writeback matches the captured operation revision. Source completion reserves its target key, revokes old processors and links all eligible target observations. Nine related files passed 144/0 before the final target-key changes; the final ingestion/migration/generation/manual eight-file run passed 87/0 (29.127s). Do not add overlapping counts or call this whole-suite/P5 acceptance. Continue cross-operation/removal and post-commit callback recovery audits named in the implementation plan. rc7/031-unfrozen and P6–P12 remain in progress/pending.

**P5 durable-followup continuation, 2026-10-15:** 2449 collected only. The latest
17-file regression passed 240/0 (139.654s); its six-case interleaving file was
then expanded to 16/0 (6.173s), and followups to 8/0 (5.881s), giving 251
distinct latest passing cases. Legacy multi-alias recovery decides once. Durable
publication intents recover at interval zero; automatic review, enqueue and rule
evidence commit together and recheck ingest generations. Source stop/retry/SQL
guards use the real queue field `observation_id`, not a hand-seeded alternate.
Use `client.portal.call` for sweeps owned by TestClient's event loop; manual-count
tests isolate the scheduler, while recovery tests start the real worker. P5 is
not yet accepted; 031 remains unfrozen and P6–P12 remain in progress/pending.

**P5/P6 source-management continuation, 2026-10-15:** 2463 collected only.
The final 14-file ingestion/source/atomicity/identity regression passed 180/0
(74.044s), including 11 source-management contracts over HTTP/Bearer/WS/Web.
The earlier settings/API/WS six-file run passed 232/0 (340.220s); the earlier
source/TG three-file run passed 33/0 (34.515s). Do not add overlapping groups.
Persist the received chat_title with the fixed ingestion input: rebuilding it
from chat_id was reproduced as a real AI-input bug. Legacy records use an
existing configured label or their chat id, without guessing the account.
Legacy APPROVED-without-job records retain approval and allow explicit enqueue;
they cannot prove whether the administrator previously removed a job.
Source account listing/picking/roundtrip is wired, but source-write CAS/receipts,
legacy subscriptions and complete multi-listener takeover still need work.
P5/P6 are not accepted; rc7/031-unfrozen and the full P3-P12 goal remain active.

**P6 source-command continuation, 2026-10-15:** 2481 collected only (0.93s).
Unfrozen 032 adds per-source configuration revisions and administrator-scoped
receipts, separate from 031 ingestion identity. Save, enable/disable/delete/apply
and dialog batch-add use `settings/source_commands.py` through JSON, legacy
forms and WS. Require observed versions and keys; replay receipts before CAS.
Batch results are per item, committed with the receipt; cursors do not change
configuration versions. Never replace draft versions with current values during
refresh. Source DOM tests cover root/proxy paths and remote deletion. The latest
five-file source/ingestion/download run passed 64/0 (48.186s); earlier five-file
source/settings/database/migration run passed 134/0 (161.483s), and the expanded
source-command file passed 18/0 (6.941s). Groups overlap; do not add counts.
Legacy subscription migration, complete listeners/failover and the P5 completion
audit remain. rc7 unchanged; 031/032 unfrozen, P5/P6 not accepted, no deployment.

**P6 legacy-source continuation, 2026-10-15:** 2488 collected only (0.95s).
Unfrozen 033 and AccountRegistry.import_legacy copy old shared subscriptions once
per proven legacy TG_BOT/TG_USER slot, before runtime starts. Keep tombstones,
prefer existing dedicated configurations and retain the old user's cursor.
Retire original configuration from editors but preserve it and every historical
observation's unknown identity. Mark copy completion in the same transaction;
restart must not overwrite edits or revive dismissed rows. Unrelated new
accounts inherit nothing. Nine related files passed 121/0 (62.154s); the seven
migration contracts were then strengthened to fail after the first account copy
and passed 7/0 (8.727s). Do not add overlapping groups. Next: listener fairness,
independent FloodWait/backoff, durable events before cursor advancement, then
stopped serial takeover. P5/P6 remain unaccepted; 031-033 unfrozen, rc7 unchanged.

**P6 durable-listener continuation, 2026-10-15:** 2506 collected only (0.91s).
Unfrozen 034 stores normalized MTProto deliveries with the source cursor in one
transaction; Bot keeps its existing raw inbox. AccountListener owns a separately
leased, managed business consumer, using the same CandidateIngestor/ingest_entries.
Do not create another identity gate or download scheduler. Receive at most ten
user sources per pass, one hundred messages each; consumer interleaves chats and
bounds each pass to one hundred events plus one hundred due entries. Independent
FloodWait/network backoff stops the remaining account requests; invalid sessions
report an error and retain credentials. Runtime cooldown is not persisted yet;
P9 owns durable cooldown and shared listener/download/dialog budgets. Legacy
unknown inputs recover in a managed background task, never block startup or get
reassigned to an imported account. Stop waits for AI cleanup and actual delivery
writer threads. Eleven files passed 154/0 (52.967s), then eight files passed 102/0
(56.855s); final listener/manager/database run passed 59/0 (16.475s), including
the real blocked-writer case. Groups overlap; no full suite was run. Next: P5
final requirement/old-writer audit and TG serial fallback after actual stop.
031-034 remain unfrozen, rc7 unchanged, P5/P6 not accepted. Clean temporary output
after recording actual JUnit results; formal tests stay under tests/.

**P5 final-audit continuation, 2026-10-15:** 2511 collected only (0.93s).
Read R92_REQUIREMENT_AUDIT.md before restarting investigations. Pending fixed
inputs whose subscription is no longer eligible now yield to a saved eligible
observer through one reselect_pending_input helper used by delivery and recovery.
Keep an eligible original stable; never replace a PROCESSING claim here. Both
pre-AI local checks and transactional publication check the subscription. A
subscription changed during AI leaves recoverable pending work, not a whole-key
rejection. Ten files passed 133/0 (48.493s), then four files passed 70/0 (22.700s)
after moving the local check before AI. Five new pipeline contracts cover new
observations, already-saved observers, restart and mid-AI subscription changes.
Groups overlap. Remaining audits include unavailable accounts with still-enabled
subscriptions and expired claims; P8 must persist new manual publication-to-enqueue
intent without redownloading historical APPROVED/no-job records. P5/P6 remain
unaccepted and 031-034 unfrozen; no stage commit/version bump or deployment.

**P5 account/expired-owner continuation, 2026-10-15 (supersedes the pending
account/claim audit above):** 2525 collected only (0.93s). Account state joins
subscription eligibility; disabled/deleted/stopping/unverified inputs can yield
to saved eligible observers, while an eligible original is claimed only by its
own account lease. Database-scoped IngestProcessors shares TG/manual physical
tasks and the short reserve/register lock: expiry cannot replace a live request
or its cleanup. Abandoned expired claims advance revision before reselection.
Bounded recovery retains per-account scan position across consumer replacement
and cannot get stuck behind 100 foreign fixed inputs. Eleven files passed
146/0 (63.396s); thirteen extended files passed 180/0 (82.794s). Final manual/
account-recovery pair passed 21/0 (8.813s), including repeated manual cancellation
while cleanup stays live. Groups overlap; exact reproduction failures are in progress.
P5 final old-writer/whole-contract audit and upgrade guidance remain; P6 download
serial fallback is separate. P9 still owns worker sessions/persisted budgets.
No phase acceptance, frozen migration, version bump or release in this slice.

**Latest P5/P6/P7 continuation, 2026-10-15 (supersedes pending lifecycle/retry
items in earlier snapshots):** 2593 collected only (0.95s), rc7/030 committed,
031-036 unfrozen. TG account disable/delete/edit requests serial replacement;
operator cancellation wins. Explicit failed-task retry resets its finite pool
and original-user selection in the same state update, preserving the entire old
task snapshot. Bot-origin MTProto retains verified user coordinates. Validate
the origin before replacement preflight and both observations at publication.
Source edit/deactivation/retry must match observation_id AND
download_observation_id; the previous attempt's finished binding must not revoke
a different pending successor. Worker shutdown must not cancel producer cleanup
again or discard its physical task handle before actual exit. Final related
thirteen files passed 221/0 (57.298s); stronger full-history retry assertions then
passed 2/0. P5 eighteen-file audit passed 248/0 (137.821s), then latest migration/
operations/source-stop files passed 40/0 (23.223s). Latest-node union is 445
distinct passes, not one full-suite run. R92 audit now includes actual writer
call paths and offline snapshot restore/upgrade guidance. P7 only has persistent
fair selection (036); selected_account reads never advance it, use_kind does,
nested/explicit scopes retain account identity. Metadata finite failover,
capability/cooldown ownership and uncertain paid-archive reconciliation remain.
No stage acceptance, version bump, commit, push or deployment. Formal tests live
in tests; this turn uses named TEMP outputs, not .scratch, and removes them after
recording the results. P5/P6 acceptance and P7-P12 implementation remain required.

**P6/P7 metadata continuation, 2026-10-15:** 2610 collected only (0.93s),
rc7/030 committed; 031-036 remain unfrozen. Public gdata does not borrow an EH
account or consume a rotation turn; missing batch entries go directly to HTML.
Gdata explicitly clears Cookie and refuses redirects. MetadataAccountPool is
wired for authenticated reads only: persist a finite account/version snapshot,
fixed fallback order and safe outcomes in 036, exit a failed scope before the
next, and retain the successful scope through the caller's writes. Do not use
this pool for paid POSTs or rotate inside a queue-bound EH account scope.
use_account/use_kind serialize each EH account in this process, including
physical cleanup; this is not the P9 persisted budget/worker-session solution.
P6 eight files passed 95/0; final listener/source six passed 81/0. EH/account/
download seventeen files passed 215/0 (127.824s), then metadata-related six
82/0 (39.671s), final lease-transfer pair 21/0 (6.357s). Latest-node union is
309 passes for this turn, not a full suite and not added to the earlier 445.
Capability/credential health, shared Retry-After, paid intent/reconciliation,
archive attempt replacement, authenticated torrents and crash recovery remain.
No phase acceptance/version bump/commit/release. P5/P6 phase-delivery staging
still needs care because their working tree is intertwined with unfinished P7.

**The suite takes ~19 minutes on a Linux host, not the 150-320 s above.** Almost
all of it is argon2: `PasswordHash.recommended()` costs ~0.7 s per hash and
~0.85 s per verify, and every one of the 179 `create_app(` sites logs in. Run a
single file while iterating; the full suite is a once-per-session cost.

**Do not seed a `PENDING` job in a test that then asserts on it.** `create_app`'s
lifespan always starts the download worker and there is no toggle, so the worker
claims the row and fails it mid-test. Seed `PAUSED`, `FAILED`, `WAITING_TORRENT`
or `CONVERSION_WAITING_PASSWORD` — which are also the states the queue exists to
show. `tests/integration/test_activity_web.py` has the fixture.

**Do not stream an SSE endpoint through `TestClient`.** It drains the response
body when the context exits and the stream is endless, so it deadlocks. Call the
endpoint function directly and pull frames off `response.body_iterator` with
`anext()`, then `aclose()`.

**Do not verify routing by inspecting `app.routes`.** This FastAPI version defers
`include_router`, showing one `_IncludedRouter` with `path=None`. Issue a real
request instead.

**`response.context` exists only when the final response is a template.** It is
attached through the `http.response.debug` ASGI extension, so a client with
`follow_redirects=False` that stops on a 307 gets a plain `Response` and
`AttributeError`. Forty-eight tests broke this way when the old settings paths
became redirects — the fix is to request the tab that owns what the test asserts,
not to follow the redirect.

**`zoneinfo` has no tz database on this Windows host.** A test that asserts a
zone name round-trips is fine; one that asks `ZoneInfo` to resolve it is not.
Timezone validation is by shape for the same reason a slim container has the same
gap.

**P5 / R92 completed, current handoff (2026-10-15):** P5 / R92 已独立验收并本地提交 **2ea49f2**，版本 **0.3.0rc8 / schema 031**，027–031 冻结。23 文件 323/0、六文件 79/0，启动/关闭四文件 50/0，最后真实下载等五文件 66/0；按节点取最新 **447 个不同用例通过**，非一次整组运行；**2465 collected，仅收集**。提交的 74 个文件与隔离验证版本逐 blob SHA256 相同；P6/P7 仍是未验收工作区，032–036 未冻结。
P6 从当前工作区提取 032–035、来源命令/旧订阅迁移/可靠监听/有限 TG 下载账号接替，排除 EH 轮询、health、metadata pool、archive 与 036；完整验收后立即本地阶段提交。P7 已有受控 HTTP 归档意图 173/0，尚缺 EH 独立队列 attempt、认证种子与未知费用核实/崩溃收口。P8–P12 范围保持，总目标 active。

**Latest accepted P9 / R96:** rc12/038; 2710 collected only, 454 distinct
related cases finally passed (latest result per node, not a whole-suite run).
Single-backend OS ownership, session-bound claims and account requests, heartbeat,
bounded periodic recovery, separate queue/request budgets and durable TG cooldown
are integrated. 027–037 unchanged; 038 freezes with the immediate local phase
commit. Verify its SHA before P10. Windows process contracts ran; the new Linux
guardian is statically checked only and needs live validation in P12. No real
supplier/database upgrade, push, release or deployment. Exclude the pre-existing
models.py BOM difference. See R96_COMPLETION_AUDIT and the plan's current table.

## Architecture rules

**Where code goes.** `app/main.py` (120 lines) builds the app, mounts static
files and includes routers — nothing else belongs in it. `app/wiring.py` owns the
lifespan and constructs every service in dependency order. A page route lives in
`app/web/routes/<domain>.py`, a JSON route in `app/api/`. The two layers have
separate dependency modules on purpose: `app/api/deps.py` raises a 503 `ApiError`
and never redirects, `app/web/deps.py` raises `HTTPException` or returns a 303 to
`/login`. A few accessor names are duplicated between them, and the one
difference — what an unauthenticated caller gets back — is the reason.

**Router include order is load-bearing.** Starlette matches in declaration order,
so a router carrying a typed path parameter (`/settings/{section}`,
`/works/{work_id}`) has to be included after every literal sibling, and inside a
module a typed route has to be declared below its literal ones. `app/wiring.py`
orders the includes; a route that suddenly 404s or lands on the wrong handler is
this.

**Route handler names are unique across layers.** `url_for(name)` returns the
first route registered under that name, and `api_v1_router` is included before the
page routers, so an API handler that reuses a page handler's function name silently
steals its `url_for` -- the R57 regression, where `login.html`'s form action became
`/api/v1/auth/login`. Page handlers keep the bare `login` / `logout` /
`batch_review` names; an API handler that would collide is prefixed `api_`.

`/ui-kit` renders every shared component in its real states from fixtures in
`app/web/routes/ui_kit.py` — no database access, so it works on a fresh install.
Open it after touching `ui.css` or `components/ui.html`; it is where a theme,
density or contrast regression shows up first. It is behind the session and is
deliberately absent from `NAV_ITEMS` (a developer tool does not belong in
operator navigation).

- **The Bot API's 20 MB ceiling is a protocol limit, and the MTProto path is
  the answer to it.** `app/connections/telegram_user.py` logs a user account in
  and downloads by `(chat_id, message_id)` — never by `file_id`, because MTProto
  file references are per-account and an id the bot minted cannot be resolved
  there. `PROVIDER_TELEGRAM_USER` is its own provider rather than a mode on
  `TELEGRAM`: the credential, the ceiling, the failure vocabulary and what an
  operator can do about a failure all differ, and one provider with a hidden mode
  would report「Telegram 原档」for a job whose real problem is an expired session.
  A file under 20 MB still goes to the bot — it is already receiving the message
  and needs no second credential. The session string is a full account
  credential: immutable private account-version files (legacy session imported once), never in a page, a
  payload or a log, and a test asserts it.
- **State vocabulary lives only in `app/api/status.py`**; DTO-to-JSON conversion
  only in `app/api/serializers.py`. Payloads carry resolved `label`/`tone`/`live`
  beside the raw `code` so the browser never translates an enum. A label written
  in a template or in JS is a second source of truth and a bug.
- **`ReviewOrchestrator` (`app/review/orchestration.py`) is the only path that
  may approve a candidate.** Reach it via `deps.review_orchestrator(request)`.
  Never re-implement approve-then-enqueue.
- **`AutoApprovalSweeper` owns the automatic-approval schedule, not a page.**
  Rules used to fire only from `_render_candidates`, which made approval a side
  effect of somebody opening 待审核: an unattended deployment approved nothing,
  and only the visible page was swept. The sweeper (a lifespan task, plus an
  on-ingest callback on `ConnectionManager`) is the unattended path; the page's
  call is a latency optimisation and must stay optional. It re-reads its interval
  every pass, so 「保存即生效」 holds without a restart — do not capture the
  setting at construction.
- **The sweep reads the pending queue oldest-first; a trial run reads it
  newest-first.** `pending_candidate_ids(oldest_first=True)` is not a preference.
  Newest-first plus `SWEEP_BATCH_SIZE` is a window that never moves: with a
  backlog bigger than the batch, every pass re-read the same newest page, a
  candidate no rule matched held its slot forever, and nothing older than the
  hundredth row was ever evaluated. Oldest-first makes the ceiling a queue. The
  trial run keeps the other order on purpose — an operator checking a rule is
  asking about what just arrived.
- **A claimed job is reclaimed at startup, and the expiry is what makes that
  safe.** `lease_expires_at` was written by `_claim_pending_job_sync` and read by
  nothing, so a container killed mid-transfer left the row `DOWNLOADING` and the
  candidate `PROCESSING` with no button anywhere that could move it: the claim
  query only reads `PENDING`, `retry_job` refuses a running job,
  `redownload_work` refuses an open state, and `_enqueue` only revives FAILED /
  CANCELLED. `DownloadService.reclaim_expired_leases` (called from `start`) sends
  an **expired** lease back to `PENDING` and its candidate back to `APPROVED`;
  never reset a live one, or a running transfer gets handed out twice.
  `ConversionService.reclaim_running_jobs` is the same recovery for the packing
  queue, which has no lease column — what stands in for one is that it runs
  inside `start`, before this process's only conversion worker has claimed
  anything, so a `CONVERSION_RUNNING` row at that moment belongs to nobody. It
  re-queues rather than fails, because packing is idempotent.
- **Which statuses an action may act on comes from `statuses_allowing(action)`
  (`app/review/models.py`).** `REVIEWABLE_STATUSES` covers approve / reject;
  `REQUEUEABLE_STATUSES` adds `FAILED`, because a failed download
  has to have a way back to a human without being approvable outright. There was
  a second copy of the reviewable set inside `Database`, and the two states it
  disagreed about were a dead end on the work page — one function, read by the
  page, the JSON layer and the database guard, is what prevents that. A state the
  page offers and the write refuses is a button that can only fail.
- **`_enqueue` revives a `FAILED` / `CANCELLED` job row; it must never touch a
  `COMPLETED` one.** `idempotency_key` is UNIQUE per source, so one book keeps
  one attempt history rather than splitting across rows. Re-fetching a finished
  book is `redownload_work`'s explicit decision (it bumps `attempt_count`), and
  re-pending a row the worker holds would hand the same transfer out twice.
- **标题来源 governs the path, never ComicInfo.** `<Title>` stays the English
  title with `<JapaneseTitle>` beside it whichever way the setting reads. A path
  has to survive a filesystem, so it is a preference; ComicInfo is a record of
  what the gallery said, and a setting that rewrote it would change the archive's
  contents to fix a filename.
- **A path template resolves `{title}` through the 标题来源 setting, and
  `{japanese_title}` / `{english_title}` never fall back across languages.** An
  ExHentai English title routinely carries `:` and `/`, which is why Japanese is
  the default. `{title}` does fall back, or the setting would become a way to
  lose a book's name; the two explicit placeholders must not, or a template that
  named a language would publish under one it did not ask for with nothing on
  screen saying so.
- **JSON routes return 401, never a redirect** — `fetch` follows a redirect
  silently and hands back a login page as 200. JSON CSRF is header-only
  (`X-CSRF-Token`).
- **Status `tone` is semantic** (`waiting`, `danger`, ...), never a colour. CSS
  decides appearance; a theme change must not touch Python.
- **The event bus drops rather than blocks**, and events carry ids only. A
  browser that stops reading must never stall the download worker; the client
  re-reads authoritative state over REST.
- **Migrations are append-only.** The existing sixteen plus
  `017_archive_path_rules` and `018_ai_*` are frozen; any new change is `019_*` onward.
  `016_auto_approval_case_sensitive.sql` is the exception that
  deliberately does *not* freeze old state: it adds the `case_sensitive` column
  and then `DELETE FROM auto_approval_rules`, because the DSL rewrite made every
  old rule (regex branches, `CONTAINS`/`STARTS_WITH`/`HAS*`) unrepresentable.
  Emptying a table in a migration is a last resort that had operator sign-off;
  the R24 rule is: a migration may only wipe that table, and only while its
  schema also changes in the same file. `017_archive_path_rules` is the same
  rule engine pointed at pack paths: it mirrors `auto_approval_rules` (down to
  the `case_sensitive` flag) plus a `path_template` column, so keep the two
  tables in lockstep if the rule engine grows.
- **`GET /api/v1/thumbnails/{hash}` accepts a hash and nothing else.** A URL
  parameter would make it an open proxy for anyone holding a session. The only
  admission point is the scrape path, which writes `candidates.thumb_url` and a
  `PENDING` `thumbnails` row in one transaction — so the service can only fetch
  a URL something upstream already vouched for. Never add a URL parameter.
- **The thumbnail hash names the source, not the bytes**:
  `sha256(f"{variant}\0{source_url}")`, in `app/thumbnails/identity.py`. Because
  it is derivable before any fetch, a serializer can emit a cover URL
  synchronously; because the variant is inside it, `Cache-Control: immutable` is
  honest. A second variant sharing a URL would permanently serve the wrong size
  out of the browser cache.
- **Import `app/thumbnails/identity.py`, not `service.py`, when you only need to
  name a thumbnail.** The split exists so the scrape and serialization paths do
  not drag httpx and Pillow in.
- **A failed thumbnail is a 200 placeholder, not a 404.** An `<img>` whose `src`
  404s renders as a broken-image icon with no way to style around it; the state
  travels in the `X-Thumbnail-State` / `X-Thumbnail-Error` headers instead.
- **`looks_like_image` lives in `app/archive/safety.py`** and is shared by the
  telegraph fetcher, the conversion path and the thumbnail renderer. Do not add
  a fourth magic-number table.
- **`is_locked` is not a duplicate of `is_manual`.** `is_manual` protects text
  the operator typed; `is_locked` pins a value ExHentai supplied that the
  operator judged correct. Both guards are needed in the metadata upsert, and a
  lock covers **every** row for the field, not just the winning one.
- **Job claim is `ORDER BY priority, id`, never `ORDER BY priority` alone.**
  Every pre-column job is priority 100, so within one priority the queue must
  stay FIFO — promoting one job reorders that job and nothing else.
- **`app/web/static/ui.css` is the only stylesheet.** `app.css` was deleted in
  R9 together with the three pre-refactor pages that rendered against it, and
  `data-legacy` no longer exists — there is no such thing as a legacy page now. A
  test scans every page's `<link rel="stylesheet">` set, so a second stylesheet
  fails the suite rather than drifting.
- **Every rule in `ui.css` is class-scoped, and stays that way.** The original
  reason (a frozen `app.css` hardcoding light surfaces) is gone, but the property
  it bought is not: a bare `body`, `p` or `a` rule reaches `/ui-kit`, every email-
  shaped fragment HTMX swaps in, and any page added later, so a contrast
  regression from one unscoped selector lands everywhere at once and shows up
  nowhere in particular.
- **`NAV_ITEMS` in `app/web/routes/shell.py` is the only navigation source.**
  The sidebar, the phone tab bar and its drawer all render from it. Three
  renderings of one list is not three lists — the previous hand-written pair had
  already drifted by one link. A test compares the rendered destination sets.
- **An ARIA state goes only on an element it is defined for.**
  `aria-pressed` is a `button` state and `aria-selected` belongs to `tab` /
  `option` / `row` / `gridcell`, so both announce nothing on an `<a>` — the tab
  strip, the two view switches and the log-level filters each carried one and
  said it to no one. A link that is the one in effect says `aria-current`.
  `aria-sort` goes on the `<th>`, never on the button inside it. A test scans the
  rendered pages for both mistakes.
- **An overlay watches `open`; it does not focus from `x-init`.** `x-init` runs
  when Alpine initialises the teleported markup — page load — so the old
  `x-init="$nextTick(() => $el.focus())"` stole focus on arrival and moved
  nothing when the dialog opened. Watch `open` on the **wrapper** (the panel is
  inside `x-show` and a watcher declared there does not exist to see the close),
  return focus to the trigger, and open a confirmation on 取消 rather than on the
  destructive button.
- **Only a leaf claims `aria-current="page"` — ask `is_current()`, not
  `matches()`.** A parent's prefix is by construction a prefix of its children's
  paths, so `matches()` is true for both and two elements would announce
  themselves as the current page. A section whose child is open gets the
  `is-active` class instead. An "index" child whose path equals its parent's
  (`/candidates`, `/activity`, `/connections`) must be declared `exact=True`,
  or it prefix-matches its own siblings. A converted page's own tab strip marks
  the current tab as well, so a page may legitimately render the marker several
  times — the invariant is one *destination*, not one occurrence.
- **A state's Chinese label is never written in a template or in JS.** The badge
  macro takes the whole `StatusView` from `app/api/status.py`, so a page and a
  JSON response cannot disagree, and a template can never pair one state's label
  with another state's colour. This covers attributes nobody sees on screen: the
  raw code rides in `data-code`, never in `title`, because `title` reaches the
  hover tooltip and the accessibility tree. `data-theme="auto"` likewise never
  reaches the DOM: neither theme selector matches it, so `applyTheme("auto")`
  *removes* the attribute. This extends past job/candidate states to anything the
  vocabulary owns: tab names come from `candidate_tab_view`, metadata provenance
  from `metadata_source_view`, a work's stage from `work_stage_view`, an audit
  verb from `review_action_view`, who performed it from `actor_view`, and an
  attachment's kind from `attachment_kind_view`. Page copy that is not a state —
  a heading's subtitle, an empty state's two lines, a disabled button's reason —
  stays with the page.
- **HTML does not nest forms, and nothing warns you.** A `<form>` start tag
  inside another form is *ignored* by the parser: the element is never created
  and its children — including its submit button and its `action` — join the
  outer form. Every row on `/activity` and `/candidates` lives inside a batch
  form, so a row action is a `<button formaction="…">`, never a form of its own.
  This shipped broken once: R9 found every per-row action on `/activity`
  submitting the batch endpoint with no action, rendering 200 the whole time.
  `tests/integration/markup.py` parses each page for it. Content inside a
  `<template>` is exempt — a template's contents are a separate fragment, which
  is what makes the teleported dialog forms legal.
- **A destructive or GP-spending action takes two steps; a cheap one takes
  one.** `ui.confirm` in `components/ui.html` is the only dialog. Because
  `x-teleport="body"` moves the dialog out of the form it was written in, the
  confirm button reconnects through HTML's `form="<id>"` attribute (`form=`),
  names its action when the form serves several (`field=`/`value=`), and can
  retarget one submission (`formaction=`). Pass a `key=` whenever the same label
  appears on more than one row, or every `aria-labelledby` on the page points at
  the first dialog's title. Do not gate retry, resume, pause or approve: a
  confirmation on every button is how an operator learns to dismiss them
  unread.
- **`/activity`, `/candidates` and `/works/{id}` are the reference
  implementations for a domain page.** One server-computed snapshot
  (`queue_snapshot` in `app/api/activity.py`, `_render_candidates` in
  `app/web/routes/candidates.py`, `work_snapshot` in `app/api/works.py`) feeding
  both the
  JSON endpoint and the template, one template for its tabs, macros for
  repeated markup, a `data-field` contract with its script, and real forms
  underneath so the page works with JavaScript off. Read them before writing the
  next domain — `/candidates` in particular for how a page keeps its whole state
  in the query string, `/works/{id}` for the smallest complete page-and-endpoint
  pair, with a test asserting the two cannot disagree.
- **`/works/{id}` is the one detail page for a work at every stage, and it added
  no write routes.** Actions still POST to `/candidates/{id}/…`; R6 changed only
  where they redirect. A second approve path is the thing to avoid, so do not add
  `/works/{id}/approve`. `/candidates/{id}` 307s to the work page and keeps its
  route *function* name `candidate_detail`, because orphaned templates still call
  `url_for('candidate_detail')`.
- **A work's stage comes from facts, not from the status column.** `work_stage`
  checks for a packaged CBZ artifact, then whether the review flow can still act,
  then falls through to 下载期. Packaging does not change the candidate's status,
  so the artifact is the only honest evidence of 「已入库」 — and a packaged work
  with a new job in flight stays 入库期.
- **Any redirect target a page hands the server is an open-redirect surface.**
  The job-action forms carry a hidden `return_to` so an action taken on
  `/works/{id}` comes back there; `local_return_to` in `app/web/deps.py` accepts
  only
  a rooted path — no scheme, no `//host` (browsers treat a protocol-relative
  target as another origin), no backslash (some parsers normalise it to one), no
  control characters — and a refused target falls back to a known-good redirect
  while the action still runs.
- **A timeline node per job, never one per transition.** `download_jobs` keeps no
  transition history, so a node holds the job's *current* state plus its own
  retry/pause/resume/cancel. Inventing nodes for states a job passed through
  would be a timeline claiming to know more than the database does.
- **`review_actions.operator_name` holds a login or one of two reserved names,
  and the actor is derived from it.** `AUTO_OPERATOR` / `SYSTEM_OPERATOR` live in
  `app/review/models.py`; `actor_kind` resolves them to 自动规则 / 系统 and
  everything else to 操作员. Deriving rather than storing is what gives rows
  written before this vocabulary existed the right actor.
- **A route with a typed path parameter must be declared below every literal
  sibling.** Starlette matches in declaration order and `/candidates/{candidate_id}`
  types its parameter as `int`, so a tab path declared after it is answered by the
  detail route and refused as an unparsable id. The six tab paths are above it.
- **A page's whole state lives in the query string, read in one place.**
  `_render_candidates` reads search / sort / view / facets / page off
  `request.query_params` rather than declaring eight parameters on each of six
  routes, and `_query_href` merges one parameter into the current URL so no call
  site re-lists the others and none can drop `search`. That is also what makes a
  filtered list a link an operator can send themselves.
- **An unknown facet name raises; it is never ignored.** A silently dropped
  filter shows more rows than the operator asked for and looks like the filter
  working. `CANDIDATE_FACETS` in `app/db/database.py` is the whitelist, and
  `MAX_FACET_VALUES = 8` keeps a hand-edited or looping URL from building fifty
  `EXISTS` subqueries.
- **A batch is idempotent because it acts one candidate at a time.**
  `approve_and_enqueue` is all-or-nothing over the ids it gets, so
  `apply_review_batch` hands it one per call: each is still validated and routed
  atomically, but a selection containing one already-approved item no longer
  refuses the other forty-nine. A replay approves only what is still pending and
  reports the rest under `skipped`. The orchestrator writes one `review_actions`
  row per candidate it actually acts on, so a skip leaves no audit trace of an
  action that did not happen.
- **A metadata write sends only what changed.** Each field and lock in the
  drawer carries `data-original` and `changes()` diffs against it. A PATCH of all
  twenty-one fields would re-stamp every one as operator-edited and quietly
  outrank the next scrape on all of them.
- **`activity.js` patches fields; it never builds a row.** Row markup
  constructed in JS is a second copy of the `job_row` macro and the two drift. A
  poll that finds an unknown job shows a change notice instead.
- **A row note is a second badge, not a state.** `NOTE_SEEDING` says「正在做种」
  beside a `COMPLETED` torrent whose payload the client is still sharing.
  Inventing a `SEEDING` state would have changed grouping, history and the JSON
  contract to say one extra thing about one provider.
- **When two callers share a coroutine, the argument checking goes inside it.**
  `apply_job_batch` serves the JSON endpoint and the no-JS form; while the checks
  lived in the callers, one of them had none and a `priority` batch with no
  number returned a 500.
- **`PROVIDER_CONVERSION` is deliberately absent from `SUPPORTED_PROVIDERS`.** A
  packaging job shares the `download_jobs` table but the download worker must
  never claim one, and the conversion worker claims nothing else. The two queues
  stay separate in the view and in the API.
- **The theme/density script in `<head>` is inline and blocking on purpose.**
  Deferring it flashes the light theme for one frame on every navigation.
- **`/settings/{section}` is one page with seven bodies, and a section code is
  vocabulary.** `SETTINGS_SECTION_STATUS` in `app/api/status.py` names each tab,
  its URL segment, its nav entry and its JSON payload in one place; every section
  is `neutral`, because a section is a place, not a state. `settings_section_view`
  is the one resolver there that *raises* on an unknown code rather than falling
  back: the others describe stored history, where a row written by an older
  version must still render, but a section code arrives in a URL an operator
  typed, so `/settings/nonsense` must 404 rather than render a page titled with
  the typo.
- **A settings page and its endpoint read one builder.** `settings_snapshot` in
  `app/api/settings.py` dispatches through `_SECTION_BUILDERS`; the render and
  `GET /api/v1/settings/{section}` call the same function, and a test asserts the
  page context is a superset of the JSON body for all seven — the page adds
  `csrf_token`, `error`, `notice` and nothing else. There is deliberately no
  `PUT`: every write is a form POST with its own validation and refusal message,
  and a JSON writer would be a second gate per section.
- **The retired settings paths 307; they do not 404.** `/connections`,
  `/sources`, `/auto-approval-rules`, `/archive-settings` and `/change-password`
  redirect to the tab that replaced them, and each keeps its route *function*
  name because `url_for` still calls several of them. 307 rather than 301 so a
  browser does not cache a tab layout that can still change. `settings_redirect`
  is the shared helper for saves and hardcodes 303, which is why the retirements
  build their 307 inline.
- **Repairing a path and refusing one are two functions, and which you want
  depends on who is waiting.** `safe_library_name` / `render_library_path` run
  inside a packing job for a book that is already downloaded, so they sanitise and
  never refuse — failing a job over a punctuation mark leaves the book unpublished
  for a reason nobody asked about. `strict_library_segment` /
  `check_library_segment` / `plan_library_path` run while an operator is looking at
  a form, or while a batch is about to re-file fifty books, so they refuse and name
  the offending segment and character. Do not "simplify" the strict branch into a
  call to the sanitising one: the path an operator gets would stop being the path
  they typed, with nothing on screen saying so. `check_library_segment` returns
  `(code, message)` rather than raising because a batch collects one reason per
  work.
- **An explicit archive path is refused when taken, never suffixed.**
  `unique_library_target`'s ` (2)` is right when a *template* renders two books
  onto one name — neither name was chosen, so the suffix is the least-bad answer.
  It is wrong for a path an operator typed: the book lands at a name they did not
  ask for beside one they did. `set_archive_path` checks two things, because a name
  can be taken two ways — another work's *pin* (whose file may not exist yet, so
  letting a second book pin it means the two race at pack time) and an existing
  *file* with no pin (a book packed before anything was pinned, which no row can
  find). `mkdir` runs only after every check passes, or a form being iterated on
  litters the library with empty directories.
- **`work_archive_paths.is_manual` is the same guard `metadata_values.is_manual`
  is: a template is a default, and a default must never overwrite a decision.** A
  batch repack recomputes every selected work's path from the current layout
  template, and without this the first batch after a rename would quietly undo it
  fifty books at a time. The guard sits on the *whole* upsert
  (`WHERE NOT (stored.is_manual = 1 AND excluded.is_manual = 0)`), not on the flag:
  keeping the flag while still assigning `relative_path` preserved the label on the
  operator's decision and threw the decision itself away.
- **The pin lives in `work_archive_paths`, keyed by candidate; the 014 column is
  the fallback.** `artifacts.library_relative_path` can only exist once a CBZ does,
  because an artifact row is created *by* a pack — so it cannot answer 「下次打包放
  哪」 before the first pack, and it died with the artifact, which lost the
  operator's decision on every removal. `ConversionService` reads the table first
  and falls back to the column, which is what keeps pre-015 renames working with no
  data migration. The column is still written on *every* pack, not only after a
  rename: without it a freshly packed book cannot prefill the detail page's 目录
  field, and an operator editing only the filename submits an empty directory and
  moves the book to the library root.
- **A pinned path is re-validated on read, not trusted from the write.** The write
  did validate, but the ceiling is on the whole path and the library root is a
  setting — moving the library deeper can push a path that was legal when pinned
  past what the filesystem takes. The refusal parks the job with the reason on it,
  which is the only way the operator finds out at all.
- **`CONVERSION_WAITING_PATH` is a waiting state, not a failure.** The archive is
  intact, nothing was attempted, and the remedy is an edit (shorten the title, or
  pin a path on the work detail page) followed by a requeue — exactly the shape of
  待补分卷 and 待补密码. Marking it FAILED would file an untouched book beside books
  whose packing genuinely broke, and would offer 重试 when retrying re-renders the
  same impossible path. The batch **parks a row** rather than only reporting a
  skip, because a skip is a sentence in a flash message that is gone on the next
  navigation and 「这本书为什么没打包」 has to still be answerable tomorrow. A
  RUNNING row is left alone — the worker holds it.
- **A batch re-file changes nothing about a work whose path it cannot render.**
  Old pin, old file, nothing moved; the work goes to 需干预 with the reason and the
  batch carries on. Refusing forty-nine books over one long title is what per-work
  batching exists to avoid. It also does not move the file itself — the pack
  publishes to the new path because it reads the pin, and moving first would leave
  a book at a path no artifact row names if the pack then failed.
- **`POST /works/{id}/archive-path` is the one write route on the work detail
  page, and a refusal re-renders the page rather than redirecting.** Unlike
  approve, which already had a home under `/candidates/{id}`, no existing endpoint
  sets an archive path, so routing it through one would have invented a second
  meaning for a candidate action. The 400-with-the-page is because the operator has
  a form open and needs to see which value was rejected; a redirect carrying
  `?error=` is right for a list action, which has no form to come back to.
- **The archive layout template is validated as a path, because it is one.**
  `validate_library_template` refuses an absolute template, a `..` anywhere, an
  unknown placeholder and a template with no `{title}`; `render_library_path`
  sanitises each rendered value, collapses slashes inside a value so a volume
  name cannot invent a directory level, truncates each segment and falls back to
  未分类 / 未知作者 / `candidate-{id}`. The operator's template and an
  ExHentai artist name are both untrusted input to a path join. Preview is a
  convenience and never the gate — `save_library_template` validates again —
  while `_library_target` *falls back* on a stored template that no longer
  validates, because by then the book is downloaded and refusing to publish it
  over a settings mistake is the worse outcome.
- **An empty settings submission restores the default.** For the layout template
  that is the difference between 「恢复默认」 and putting every book in the
  library root; the three system preferences behave the same way, which is what
  makes the hint on the form true. Do not "fix" a handler to store the empty
  value.
- **A rule trial run reads and only reads.** `AutomaticApprovalService.dry_run`
  takes a condition rather than a stored rule — the point is to find out before
  saving — scans a bounded window of recent candidates in every status, and
  reports a count plus up to five titles. `evaluate_rule` is pure and every
  database call on that path is a read; a test asserts the candidate's status,
  `review_actions` and `auto_approval_rules` are all untouched afterwards.
- **Path routing rules are the same engine, resolved against effective
  metadata, with the manual pin ahead of them.** `library_template_for`
  re-reads `effective_metadata` per candidate because the conversion resolver's
  own metadata reader lacks that precedence ordering, walks enabled rules in
  `priority, id` order, and takes the first template whose condition matches; a
  rule that raises during evaluation is skipped with a warning, never fatal.
  A manual path pin (`work_archive_paths.is_manual`) is checked before any
  template branch — a rule is a default, not a decision.
- **`settings.js` previews; `validate_rule_ast` decides.** The browser renders
  the DSL as a preview, and the server re-validates every condition on save and
  again on dry-run. Since R24 the operator set is closed (twelve tokens: `=`,
  `<>`, `>`, `>=`, `<`, `<=`, `LIKE`, `NOT_LIKE`, `IN`, `NOT_IN`, `EXISTS`,
  `NOT_EXISTS`) and `LIKE` is always a valid pattern (`%` any-run, `_` single,
  `[%]`/`[_]` the only escapes), there is no compile step a browser and server
  could disagree on — a refused save means an operator/field mismatch, not a
  regex portability problem. Matching is case-insensitive via full `casefold()`
  unless the rule's `case_sensitive` flag is set — the flag is per-rule and
  stored on the rule row rather than in the AST, so it survives an edit that
  overwrites the AST.
- **Text operators are role-checked, and so is the value shape.** `>`/`<`/`>=`
  `/`<=` are numeric-only; `TAG` is a pseudo-field for the tag *set* (scalar
  fields take `EXISTS`/`NOT_EXISTS` with no value, `TAG` demands exactly one
  tag); `IN`/`NOT_IN` is a non-empty list. `validate_rule_ast` rejects each
  violation with a Chinese message — keep it authoritative, because the editor's
  dropdowns are built from the same tables and can drift from it.
- **Live settings go through a provider callable; the timezone is the one
  exception.** The conversion service reads the layout template per job,
  `TelegraphService` takes a `concurrency_provider`, `/api/v1/meta` reads the
  cadence per request. `shell_context` runs for every page and is synchronous, so
  it reads `app.state.display_timezone`, which `refresh_display_timezone()`
  re-caches at startup and after the system form saves — the only two moments it
  can change. The idle cadence is *derived* from the active one, so no operator
  can make a background tab poll faster than a foreground one.
- **Timestamps are localised in the browser, and `datetime` is never rewritten.**
  `ui.js` reads the zone from `<meta name="display-timezone">` and replaces each
  `<time>` element's text through `Intl.DateTimeFormat`; the attribute keeps the
  machine-readable UTC value, which the server also renders as the text, so a
  browser with JavaScript off shows a complete timestamp. Validation of a zone is
  by shape because a slim container may ship no tz database, while the browser
  always has the full list.
- **Theme and density are not stored on the server.** They answer how one screen
  looks, not how the deployment runs; a stored theme follows an operator onto a
  screen where it is wrong. The 系统 tab points at the topbar controls rather
  than rendering a second pair that could disagree.

- **`/downloaded` is `EHBot.md` §1.3.1 and stops there.** It reads
  `download_jobs` joined to `artifacts` — there is no registry table, because a
  second table describing the same book is a second truth. The five tabs filter on
  the CBZ artifact and the packaging job's state, **never on the candidate's
  status**: packaging does not touch that column, so it cannot answer
  「打好包了吗」. Same rule `work_stage` follows.
- **`/activity` history and `/downloaded` read the same rows and ask different
  questions.** History is ordered by *task* and answers「这次跑得怎么样」; the
  downloaded page is ordered by *work* and answers「这本书现在在哪、要不要再动
  它」. That is why one groups by job state and the other by pack state, and why
  neither is a filter of the other.
- **Deleting the records and deleting the files are two decisions, and the safe one
  is what happens by omission.** `remove_work(delete_files=False)` is the default
  because `EHBot.md` §1.2.3 says so. The page offers two buttons with two dialogs
  rather than one dialog with a checkbox: `ui.confirm` is teleported out of its
  form and can carry exactly one name/value pair, so a checkbox would have to be
  reconnected by hand and could be left in either state. The file-deleting variant
  is therefore its own action name (`remove-files`), which makes it impossible to
  reach by omission. Do not "simplify" it into a flag on one button.
- **A removal writes `removed_works`.** `list_history_jobs` has always treated a
  terminal job row as permanent, so deleting one silently would make the history
  lie about its own completeness. The audit row cannot be a column on
  `download_jobs` — that row is the thing being deleted — and it records *whether
  the files went too*, which is the question an operator asks later.
- **A removal keeps the candidate.** It is the work's identity, it holds the
  metadata, and every `review_actions` row points at it. Removing downloaded
  content means the download is gone, not that the book was never seen.
- **Every path the archived-work service touches is resolved and proved to be
  inside the root it belongs to** — the CBZ under the library, the source archive
  under the work directory, each against its own root and against the *currently
  configured* one. The stored path is not trusted even though this service wrote
  it: an old layout template, a re-pointed library directory or an ExHentai artist
  name can all leave a value outside the tree. A refused file lands in
  `failed_files`, the records still go, and the audit row's `deleted_files` stays 0
  — claiming 1 there would be the trail lying about bytes still on disk.
- **`Database.downloaded_work` (single) deliberately does not filter on
  `state = COMPLETED`; `list_downloaded_works` does.** A work being re-downloaded
  has last run's archive and a job row that is PENDING again. Filtering the single
  read too would make every caller's「已有任务在进行」guard unreachable and report
  `WORK_NOT_DOWNLOADED` — both wrong and unactionable. The state travels on the DTO
  so the caller decides.
- **Re-download resets the original job row; `retry_job` cannot serve it.**
  `retry_job` refuses a COMPLETED job on purpose — inside the queue, a finished
  download is finished. Here the operator is explicitly asking to fetch it again,
  so the same row goes back to PENDING with `attempt_count + 1`. A second row is
  not an option: `idempotency_key` is UNIQUE per source, so a different key would
  split one book's attempt history in two.
- **Re-packing must land on the file it replaces, and on the operator's path if
  they set one.** `_library_target` reads `artifacts.library_relative_path` before
  it renders the layout template, and `_existing_cbz_paths_sync` reserves this
  book's own path. Without the first, a renamed book is moved back to the
  template's location *and* `unique_library_target` grows a ` (2)` beside the
  operator's copy — one action reading as both undone and duplicated. The stored
  relative path is re-validated on the way out (absolute, or containing `..`, is
  ignored and the template renders instead): it was sanitised on the way in, but a
  path read back out of the database and joined onto a root is exactly the shape
  that must not be trusted twice.
- **`downloaded_pack_view` is derived vocabulary, so `is_live` cannot see it.** The
  pack codes are deliberately absent from `_REGISTRIES`, which means
  `is_live("packing")` is False. Anything deciding whether to poll must read
  `pack["live"]` off the resolved payload — `downloaded_snapshot` does — or the page
  freezes on 打包中 and never refreshes. The badge and the polling decision come
  from one object for that reason.
- **`downloaded_tab_view` raises on an unknown name**, like `settings_section_view`
  and unlike `candidate_tab_view`. The difference is where the value comes from: a
  candidate tab is validated by its route before it arrives, while this one reaches
  the page from a query string an operator can type, so `?tab=nonsense` must 404
  rather than render a page titled with the typo.
- **Rename is per-work and there is no batch version.** A filename belongs to one
  book. A batch rename would need a template, and the archive layout setting
  already is that template.

## Business invariants

Several are locked by tests. Do not "simplify" them:

- Review is a one-time door. Nothing downloads before review, and nothing after
  that entry is re-reviewed: once a candidate has had a download job enqueued it
  was approved, and a later failure, cancel or source switch never puts it back
  through the review queue. Re-adding from another source, a re-download, or a
  retry may therefore enqueue with no approval gate.
- ExHentai is the only metadata authority.
- ExHentai Archive Download is never routed automatically (it spends GP).
- A stalled torrent is not a failure — `WAITING_TORRENT` reports the stall,
  files the row under 需干预, keeps every action it had, and waits for an
  operator decision.
- **Remote torrent concurrency is bounded by one stored setting, not a
  constant.** `torrent_concurrency` in `archive_settings` defaults to 3 and is
  valid from 1–16; `WAITING_TORRENT` consumes one slot, so a seederless job
  must never block every later EH torrent. Do not reintroduce `REMOTE_INFLIGHT
  = 1`, do not mutate qBittorrent's global queue preferences, and force-start
  only the hash EhBot just added (never an existing seed).
- Packaging is explicit; `auto_pack_after_download` and `torrent_auto_pack`
  default off. Re-packaging an already packaged work is allowed and requeues the
  same task row: every state but RUNNING is requeueable, and 重新打包 is why
  COMPLETED is on that list.
  - Removing downloaded content never deletes a file unless the request named the
    file-deleting action. Running removal revokes execution and deletes business
    records immediately, retaining independent queue_operations/queue_removals.
    Files wait for all producer stops; a fresh task may queue but cannot claim
    while its matching gallery/magnet/candidate removal reservation is pending.
- 彻底删除 (purge) and 移除 (remove) both clear **every** job the candidate owns,
  not just the newest download and its packaging row: a work tried through
  several sources holds one job per source, and leaving the siblings behind was
  the old defect. The candidate's `review_actions` and `download_jobs` do not
  cascade from `candidates`, so a purge deletes them explicitly and writes one
  `removed_works` audit row; a candidate that never downloaded writes none.
- Deleting a source is a **tombstone**, not a `DELETE`: `discover_telegram_source`
  re-inserts a row for any chat a message arrives from, so a hard delete would
  come back. Dismissed rows are hidden, disabled and rule-less; saving that
  source again (single form or 批量添加) lifts the tombstone but never restores
  the old rules.
- Candidate admission is gated in this order: **AI (only when a provider chain
  exists and `ai_candidate_enabled` is on) → parse rules → the source's own
  filters → the title rule.** The AI gate runs first on purpose: it is what lets
  `ai_candidate_override_parse_rules` admit a message the parse rules would
  reject. Both ingest paths (Bot API, MTProto) call
  `CandidateIngestor.admit_message`; a second copy of the order is a bug.
- The shipped parse rule is 「only a message carrying an
  ExHentai/e-hentai gallery link becomes a candidate」. Reads of the stored
  scheme never raise (bad values fall back to the default); writes are strict.
- Credentials: private files only; no values in database, logs, WS events or default snapshots. Saved configuration uses fixed masks and may be explicitly revealed over authenticated HTTP with CSRF/no-store, edited and hidden again. TG session is never revealed. Disable retains configuration/session; delete is separate and waits for old execution cleanup. This permanently single-admin project supports multiple external account configurations; simultaneous TG listening/EH rotation remain P6/P7 until those stages pass.
- Security gates (path traversal, decompression bombs, SSRF, image magic
  numbers) must never be loosened. The thumbnail proxy is inside this rule: it
  reuses the telegraph SSRF guard, gates on `looks_like_image`, bounds decoded
  pixel count, and re-encodes everything it serves to WebP so the outbound bytes
  are ours.
- Retries reuse the same job row and increment `attempt_count`. A replayed bulk
  action changes nothing the first one did: `apply_job_batch` reports a job that
  cannot take the action under `skipped`, with its reason, and runs the rest.
- A packaging job is not a download job: `PROVIDER_CONVERSION` stays out of
  `SUPPORTED_PROVIDERS`, and the two queues stay separate in view and API.

**Logging invariants (added by R12):**

- **Credentials never appear on any output path.** `redact_sensitive_values`
  runs over the message, the exception text and the stack, because a URL
  carrying a token is as likely to surface in a traceback as in a message.
  Uvicorn's access logger must be collected into the same pipeline
  (handlers cleared, `propagate = True`); otherwise redaction is silently
  bypassed on the access log path.
- **`logging.exception(...)` is the only form allowed for unexpected errors.**
  An error without a traceback is a real-world debugging dead end -- every
  defensive worker loop in `app/` uses it for that reason. Do not "simplify"
  any of the four call sites to `.error("...")`.
- **Retention is a preference, not a precondition.** A read-only `data/`
  must not prevent startup; the file handler is dropped with a
  `LOG_FILE_UNAVAILABLE` warning and the service continues with stdout only.
- **7-Zip is application-managed, including on Windows.** Windows downloads the
  pinned official architecture installer plus official `7zr.exe`, verifies both
  digests, and uses the latter to extract only `7z.exe` and `7z.dll` under
  `data/tools`. The installer is never executed. Runtime discovery does not read
  `PATH`, the registry or `Program Files`; a host-installed version must not
  change archive behavior.
- **The environment level is only the pre-database fallback.** `LOG_LEVEL`
  controls startup until SQLite opens; `system_settings.log_level` then becomes
  the persisted runtime and viewer default. `DEBUG` enables `uvicorn.access`;
  `INFO`, `WARNING` and `ERROR` suppress it.
- **File logs roll on the UTC date.** `{yyyy-MM-dd}.log` receives every emitted
  record and `{yyyy-MM-dd}_error.log` receives `WARNING` and above. Both use the
  same formatter and redaction path, and `LOG_FILE_BACKUPS` is the number of UTC
  day buckets retained, including the current day.
- **`configure_logging()` is idempotent.** A test session that builds
  several applications must not reset the root handlers on every call;
  the explicit setup from `app.server.main` runs once with `force=True`.
- **`request_id_var` is a `contextvars.ContextVar`.** Every existing
  `logging.getLogger(__name__)` site inside a request picks the id up
  without being edited; tasks spawned with `asyncio.create_task` inherit
  the context so an enqueued job keeps the id of the request that
  enqueued it.
- **An inbound `X-Request-ID` is honoured only when proxy headers are
  trusted.** For the same reason `X-Forwarded-For` is: a value a client can
  set is a value a client can use to forge or collide. Untrusted input is
  replaced rather than rejected.


**Added by R14 (review pass):**

- **`_CONTEXT_FIELDS` is the log contract, and the formatter drops anything
  not on it.** A field attached through `extra=` that is not listed is
  discarded silently -- which is how `error_message` went missing for two
  releases while every unit test passed, because `caplog` sees the
  `LogRecord` and not the formatted line. **Assert on
  `JsonFormatter().format(...)`, not on record attributes**, whenever the
  point of a test is that a field reaches the log.
- **Context fields are redacted like the message.** A provider's
  `error_message` routinely quotes the URL it tried, and that URL may carry
  a token. String fields go through `redact_sensitive_values` in the
  formatter's field loop; do not move redaction back to the call sites.
- **Never pass a value through `extra=` for a field that is not
  whitelisted.** Put it in the message text -- that is the path redaction
  runs on -- or add the field deliberately.
- **Security headers come from one middleware.** `app/web/security_headers.py`
  sets CSP, `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy`
  on every response. `script-src` must keep `'unsafe-inline'` and
  `'unsafe-eval'`: Alpine evaluates `x-data` with `new Function`, and the
  pre-paint theme bootstrap in `base.html` / `login.html` is inline. The
  enforced part is the rest -- do not loosen `connect-src`, `form-action`,
  `object-src` or `frame-ancestors`.
- **Use `Database.connection()`, never `Database._connect()`.**
  `with sqlite3.connect(...)` ends the transaction but does **not** close the
  connection; the wrapper closes in a `finally`. An unclosed handle on a WAL
  database holds its read snapshot, which stops `-wal` from being
  checkpointed.
- **The login throttle prunes on write.** `app.state.login_attempts` is
  bounded by `MAX_TRACKED_CLIENTS`, and a lockout logs `login_locked_out`.
  Behind an untrusted proxy every caller shares one bucket, and that is the
  deliberate choice: `request.client` is only trustworthy when
  `TRUST_PROXY_HEADERS` is set, and a forgeable key is worse than a coarse
  one.


**Added by R17 (the 运行日志 page):**

- **`app/logs/broker.py` is fed `JsonFormatter`'s output, never its own.**
  There is exactly one place a credential is removed, and a second formatting
  path would be a second place for one to escape. The buffer, the file and
  stdout carry byte-identical lines.
- **`publish` runs on whatever thread logged, so delivery goes through
  `loop.call_soon_threadsafe`.** `asyncio.Queue` is not thread safe: a bare
  `put_nowait` from a worker thread appends without waking the coroutine in
  `get()`, and every frame then waited for the 15 s keepalive. Most records in
  this application are logged from a thread, because every database read runs
  under `asyncio.to_thread`. Never call `_offer` from off the queue's loop.
- **`stream()` subscribes before it snapshots, and skips what it replayed.**
  Subscribing after the snapshot loses a record logged in between; subscribing
  before it delivers that record twice. Both halves are required.
- **The buffer is never filtered on ingest.** The handler carries no level;
  the root decides what exists and the page decides what it shows. Filtering
  here would mean switching the page to 警告 shows nothing until new records
  arrive.
- **The page's level is a floor (`min_level`), and it does not change the
  process.** `read_log_tail` keeps both `level` (only this one) and `min_level`
  (this and above); the page uses the floor, because a 「警告」 that hid errors
  is a filter that loses evidence. When no query level is supplied, the WebUI's
  persisted level is the floor.
- **An unclassifiable line passes every floor.** A partial write or a
  dependency's custom level is what an operator is hunting; a filter that hides
  it is a way to lose the evidence the page exists for.
- **The buffer and the file are never merged.** They overlap by definition, and
  de-duplicating formatted lines by content would collapse two genuinely
  identical events -- which during a retry loop is the pattern being
  investigated. The file is read only when the buffer has nothing at this level.
- **`/logs` offers no clear and no download.** The buffer is evidence; the file
  belongs to whoever runs the container. Do not add either.
- **A test must not assert on the buffer's length.** It is process wide and
  bounded, so in a full session it is already at capacity and a new record
  evicts rather than grows. Assert the newest record's sequence and content.
**Added by R18 (the box model):**

- **`ui.css` sets `box-sizing: border-box` on `*`, and that universal selector
  stays.** It is not the class-scoping rule being broken. That rule is about
  *appearance* -- a bare `p` or `a` reaches `/ui-kit`, every HTMX fragment and
  every page added later -- while the box model is the arithmetic every width
  rule in the file already assumed. Under the initial `content-box`,
  `.ui-input`'s `width: 100%` plus `padding: 8px 12px` plus a 1px border came to
  `100% + 26px`, so every field overflowed its panel by 26px. Applying it per
  component would mean each new one had to remember to opt in.
- **A control carries `max-width: 100%` and `min-width: 0` as well as
  `width: 100%`.** The percentage is the fill; `max-width` is what an intrinsic
  width cannot beat (a `size` attribute, a `<select>` sized by its longest
  option), and `min-width: 0` removes the flex/grid `auto` floor that otherwise
  refuses to let a field shrink into a narrow column.
- **Use `overflow-wrap: anywhere`, never `break-word`.** Both let a long word
  break, but only `anywhere` lowers the element's **min-content contribution**,
  and that contribution is what a grid track or flex item sizes itself from. With
  `break-word` the text wrapped correctly while the element still reported the
  full URL as its minimum -- which is how `/logs` and 设置 → 系统 scrolled 340px
  sideways on a phone. The application's own access-log lines contain URLs, so
  this is default content and not an edge case.
- **A grid/flex container that holds long text needs `min-width: 0` at both
  ends.** `.ui-log-row` is an item of `.ui-log-list` *and* a container for its
  own text, so it also carries `grid-template-columns: minmax(0, 1fr)`; fixing
  only one end leaves the overflow.
- **A control's width is a class, never an inline `style`.** `data-width="narrow"`
  on `.ui-input` replaced a `style="width: 6em"`: inline it could not follow the
  compact density, could not be corrected in one place, and was invisible to the
  stylesheet.
- **`/ui-kit` is not enough on its own for a layout bug.** Overflow only appears
  at a viewport narrow enough to force it, so it was measured in a real browser
  at 1440 / 1024 / 768 / 390 across all fourteen pages. Three static assertions
  in `test_ui_shell.py` lock the values in; they cannot see a layout, which is
  why the measurement is recorded here.


**Added by R19 (six operator-reported defects):**

- **Readiness is answered by artifacts; intent is answered by status.** A
  candidate has **one** `status` column shared by every job it spawned, and
  claiming any job sets it to `PROCESSING` -- so a status is not evidence about
  what is on disk. `_PACK_FORBIDDEN_STATUSES` in `app/conversion/service.py` is
  therefore a **denylist** (`REJECTED`, `PENDING_REVIEW`, `NEEDS_INFO`), and 「is there a downloaded archive?」 is a query for the
  artifact. Do not restore an allowlist: it refused a book whose preview-image
  source had finished while its torrent was still running, which is ordinary.
- **Metadata is fetched before anything derives a name from it.** The library
  path, the filename and all of ComicInfo.xml come out of `metadata_values`, and
  the CBZ's path is then recorded in an artifact row -- so a book packed before
  its gallery was read cannot be fixed by fetching afterwards. `ConversionService`
  takes a `metadata_enricher` and calls it in `_handle_job` before the first
  metadata read; `AutoApprovalSweeper` takes one and calls it before evaluating a
  batch, because a rule reading `{Category}` cannot match a gallery nobody has
  read. Both are **best-effort**: an ExHentai outage means deciding less, never
  parking a finished download.
- **`enrich_missing_metadata(ids)` is the unattended entry point** and is cheap
  when there is nothing to do -- one `NOT EXISTS` query, no HTTP. That is what
  makes it safe to call before every automatic decision. `enrich_candidates_for_review`
  stays the by-object variant for a page render that already read its rows.
- **The condition-row count was never a rule-engine limit.** The AST, the DSL
  renderer, `_parse_rule_condition` and the evaluator all take any number of
  children; the cap of three was one Jinja `range()`. The editor renders
  `max(rows + 1, 3)` rows so the no-JS path can still grow a rule one condition
  at a time, and `settings.js` clones the last row for 添加条件. **The clone is
  deliberate** -- it keeps every `<option>` generated from the engine's
  vocabulary in the template, so `settings.js` still writes no field names.
- **A removed condition row means「字段留空」**, which the server already skips.
  That is why removal works without JavaScript.
- **`url_for('settings_section', section=...)` takes `section.code`, never a
  literal.** The sections are hyphenated (`auto-approval`) and a literal with an
  underscore 404s as 「设置分区不存在」 -- which is exactly how 取消编辑 was broken.
- **`resolve_origin` in `app/web/routes/works.py` is the only source of 返回.**
  It reads an explicit `?return_to=` first, then the `Referer`, and passes both
  through `deps.local_return_to`, so neither can become an open redirect. Prefixes
  are matched **longest first** and only on a segment boundary (`/downloadedX` is
  not under `/downloaded`). An unrecognised origin falls back to `/candidates`,
  which is where the button used to be hardcoded. It is resolved server-side and
  not with `history.back()`: the page works without JavaScript, and a back-stack
  entry is not the list a work belongs to.
- **Mislabelled image pages are repaired, not refused -- but the magic-number
  gate itself is untouched.** `detected_image_extension` names only formats it can
  positively identify, and `validate_manifest` still raises
  `ARCHIVE_MEMBER_FAKE_IMAGE` when the bytes are not any image (`page.jpg` holding
  an executable). What changed is that a *real* image under the wrong extension no
  longer fails the whole archive: `page_file_names` publishes it under the
  extension its bytes are. This is a **rename**, not a transcode -- CBZ page names
  are generated and never taken from the archive, so re-encoding to satisfy a name
  nobody sees would only lose quality. A member with **no** extension whose bytes
  are an image counts as a page, because uploaders do ship books named `001`.


**Added by R20 (in-place updates, and two ordering defects):**

- **An action updates the content column; it does not reload the page.** Every
  converted page extends `layout` -- `base.html` for a navigation,
  `_fragment.html` for an HTMX swap -- and `deps.page_layout(request)` chooses
  from the `HX-Request` header. There is **no partial template**: the fragment is
  the page's own `{% block content %}`, so an updated page and a freshly loaded
  one cannot drift. That was R5's lesson and it is why
  `work_detail_fragment.html` does not exist.
- **`HX-History-Restore-Request` must be answered with a whole document.** HTMX
  sends it on a history-cache miss and replaces the entire body with what comes
  back; a fragment there leaves the operator on a bare content block with no
  shell.
- **`hx-target` / `hx-swap` are declared once, on `<main>` in `base.html`.** HTMX
  inherits both, so a form opts in with `hx-post` alone. `show:none` is part of
  it: without it HTMX scrolls the target into view after every swap, which is the
  same jolt as a reload and is what these swaps exist to remove.
- **A teleported dialog cannot inherit any of that.** `ui.confirm`'s markup is
  moved to the end of `<body>` by Alpine, so `swap=true` names `hx-target`
  explicitly. Only the `action=` variant may be swapped -- the `form=` variant
  submits a form that already carries its own `hx-post`, and a second one would
  fire two requests per click.
- **A swap strands the overlays written inside it; `ui.js` settles them.**
  `settleOverlays` runs on `htmx:afterSettle` and does two things, because the
  two libraries cannot see each other here. *Removed:* Alpine puts a teleport's
  target back only when it sees the source go, and its mutation handler destroys
  a removed node only when that node carries one of its own markers --
  `removedNodes` are checked, their descendants are not. A swap replaces
  `#main`'s children, and a content block's top-level nodes are page containers
  (`<div class="ui-container">`, a section, a batch form), not Alpine roots, so
  the orphaned clone stayed in `<body>`: a confirmation dialog sat open over the
  page it had just acted on until 取消 dismissed it by hand. `_x_teleportBack`
  (the source `<template>` Alpine records on the clone) being disconnected is
  the whole orphan test, `Alpine.destroyTree` runs before `remove()` to release
  the document-level listeners `@keydown.escape.window` and `@click.outside`
  registered, and a clone whose source cannot be identified is left alone -- an
  Alpine upgrade that renames the field must cost the sweep, not every dialog.
  *Re-armed:* HTMX processes what it swaps in, and template content is not part
  of a traversal, so the clone that arrives later from Alpine was never bound --
  a dialog rendered by a swap submitted natively, reloading the page, and R20's
  in-place update was silently off from the second gated action on. The
  survivors are handed to `htmx.process`, which is idempotent (it skips a node
  whose `initHash` it has already seen). Measured in Chromium against the built
  app: `wrapper.remove()` cleans up, `main.innerHTML = ...` -- what a swap does
  -- does not; and a second gated action after a swap went from a native POST
  plus a page load to `hx-request: true` with the dialog closing and the overlay
  count back to its baseline.
- **400 and 422 are swapped; 401 and 5xx are not.** The `htmx-config` meta tag in
  `base.html` overrides HTMX's default of discarding 4xx, because a refused action
  re-renders the page with the reason on it and answers 400 -- the default left
  the operator pressing a button that appeared to do nothing. 401 is excluded on
  purpose: it is a login redirect and belongs in the address bar, not inside the
  content column.
- **A page script must be idempotent and must re-arm through
  `EhBotUI.onContentReady`.** A swap detaches every element a script cached and
  removes every listener bound to one. The callback fires once on load and again
  after each `htmx:afterSettle` (not `afterSwap` -- Alpine adopts the new markup
  during settle). `work.js` and `downloaded.js` re-read their roots, rebind their
  controls and clear their timers before arming new ones; measured in a browser,
  five consecutive swaps leave **one** interval and **zero** concurrent
  EventSources.
- **A marker element a swap has to update belongs inside the content block.**
  `data-downloaded-root` carries `data-live` and `data-tab` and was beside the
  `<script>` tag, outside the swap -- so a batch that queued fifty packs left it
  answering `false` forever and the progress updates never started. The rename
  drawer deliberately stays outside: it holds half-typed operator input that a
  swap must not wipe.
- **The remembered origin is what makes 返回 survive an action.** Every action is
  a POST answering 303 back to `/works/{id}`, and the referrer on that redirect is
  the detail page itself -- which `resolve_origin` excludes, correctly. So the
  origin is stored in the session under `_ORIGIN_SESSION_KEY`, keyed by candidate
  id and replaced when another work is opened, and re-validated on the way out
  because a session outlives a deploy. Without it 返回已下载 silently became
  返回候选列表 on the first 拉取元数据.
- **An explicit `?return_to=` must be a *known* origin, not merely a local path.**
  The label is looked up from the path, so an unrecognised destination would be
  offered under whatever `_label_for` falls back to -- a button that lies about
  where it goes. Being local is enough to be safe and not enough to be nameable.
- **`ConversionService.ensure_metadata` is public because packing is not the only
  step that derives a name from metadata.** The batch re-file on `/downloaded`
  computes a library path and **pins** it before enqueueing, and `_library_target`
  prefers a pin over the template -- so a batch that planned a path before the
  gallery was read did not merely misname a book once, it recorded that name as
  the operator's own decision and no later repack corrected it. `_refile_for_repack`
  now enriches per work, after the `is_manual` return (a pinned path derives
  nothing, so a scrape there would be an HTTP call whose answer is discarded).

## Documentation sync is part of the change

Docs drift because nobody treats them as part of the diff. In this repo they are. A
change is not done until the operator-facing and agent-facing records say what the
code now does:

- **`README.md` + `docs/USAGE.md` follow user-visible behavior.** Feature lands →
  describe it there; behavior changes → edit the paragraph; a feature is deleted →
  delete its paragraph. Leaving a stale paragraph ("regex auto-approval",
  "`LOG_ACCESS` env var", "五个域的页面") is recorded as a defect, because a doc
  that states a false thing is worse than one that stays silent. Tables with
  environment variables or page names are the highest-drift surface; check them
  explicitly.
- **`AgentHelp/progress.md` gets one R-entry per phase**, appended, following the
  neighboring entries' shape: the phase title and version/date, what changed (with
  the *why* for anything an operator or future agent would otherwise "fix"), the
  verified result, and the new test baseline. R-numbers are never reused; gaps are
  explained in the entry.
- **One phase is one commit.** The code, its tests, and every documentation edit
  above -- including the `AgentHelp/progress.md` R-entry and the new image digest
  -- land in a single commit: a one-line title and an empty body. A separate
  `docs:` follow-up commit was tried and the operator rejected it; the record
  belongs beside the change it describes, and a digest that only exists after
  `docker buildx --push` is not a reason to split the phase in two.
- **`AgentHelp/AGENTS.md` baselines stay live.** When a suite run moves the
  collected count, that line and the per-phase chain update in the same change.
  The test baseline is the cheapest lie detector in the repo: it has caught two
  stale numbers already.
- When a change touches none of the above (pure internal refactor), say so in the
  commit message — "no doc change" is a statement of consideration, not an ad-lib.


**Latest completed P6 / R93:** rc9/035, 2596 collected only; 419 distinct related cases finally passed; real HTMX/Alpine realtime/log/source-draft DOM scenarios passed at root/proxy. Migrations 027–035 are frozen. P7 EH/036 is unaccepted; the independent P6 tree keeps one enabled EH account. See R93_COMPLETION_AUDIT and the implementation-plan handoff. No full suite, supplier request, push, release or deployment.


**Latest completed P7 / R94:** rc10/036, 2661 collected only; 363 distinct related cases finally passed. EH fair finite pools, capability/shared backoff, paid intent reconciliation, independent archive/torrent queue attempts and authenticated torrent fetch are integrated. 027–036 frozen on phase commit. P8 exact artifacts/publication/pipeline comes next; P9 sessions/heartbeats/budgets and P10–P12 remain. No full suite, actual supplier request, push, release or deployment. See R94_COMPLETION_AUDIT and the implementation-plan handoff.

**Latest accepted P8 / R95:** rc11/037, 2687 collected only; 590 distinct related cases finally passed across 27 related files (latest result per node, not a single whole-group run). Immutable artifact versions, precise ARCHIVE/CBZ inputs, durable pack/manual-download intents, recoverable CBZ replacement and rename/refile journals, and cooperative pack cancellation are integrated. Process-exit tests cover prepare/replace/confirm/cleanup plus manual/worker move boundaries; unknown external bytes block overwrite/removal. 027–036 are unchanged; 037 freezes with the immediate local phase commit. Verify/record its SHA before P9. P9 worker sessions/heartbeats/periodic recovery/budgets, P10 global API contracts, P11 remaining defects and P12 final acceptance remain. No full suite, real supplier, database upgrade, push, release or deployment. See R95_COMPLETION_AUDIT. Exclude the unrelated pre-existing models.py BOM change.

**Current continuation (2026-10-16, supersedes the snapshots above):** P9/R96 is accepted and committed as f60412b, rc12/038; migrations 027–038 are frozen. P10 is unaccepted/uncommitted: 2877 collected only; 81 JUnit reports filtered to current nodes and latest result per node yield 1266 distinct passed, zero failure/error/skip, not a single whole-group or whole-suite run. Manual duplicate receipts/links retain stable work identity even if deletion precedes failure persistence; deleted profiles retain native error-page drafts. Tool installation shares durable admission/independent revision/fixed receipts across HTTP/WS/Web and startup. Real installer files have an OS lock (also CLI), replacement rollback and interrupted-swap restoration; run_sync and shutdown drain actual threads. Restart marks unfinished operations UNKNOWN; automatic installation must not create a new operation for UNKNOWN. Identity five-file 47/0, toolchain core 31/0, related four-file 54/0 and final lifecycle/manual/038-upgrade 16/0 passed. AI master switch is the ninth preference scope with shared CAS/receipts/native conflict drafts; related 15/0, final 4/0 and root/proxy DOM passed. Continue AI provider/key/model/chain/parameter edits and durable network operations, vault/API Key, v2 and final domain audit. Provider CRUD/add_models have no network; do not restore obsolete verification gates. verify_model currently writes health by numeric model_id after network and needs stable configuration/credential identity guards. Keep rc12 and experimental 039 unfrozen. The downloads/models.py UUID/revision additions belong to P10; exclude only its pre-existing BOM delta. P11/P12 have not started; Linux guardian execution remains a P12 gap. Complete acceptance, stage the phase's code/tests/docs, review the staged diff, commit locally and verify/record its SHA before starting the next phase. See PHASES and P10_API_CONCURRENCY_AUDIT. No actual supplier request, database upgrade, push, release or deployment.

**Latest AI continuation (2026-10-16, supersedes the preceding P10 snapshot):** 2895 collected only; 90 JUnit reports filtered to current complete node IDs and latest result per node yield 1276 distinct passed, zero failure/error/skip, not a whole-suite run. AI provider/key/model UUIDs and independent edit revisions now survive numeric-ID reuse; provider key/model collection revisions protect cascading deletion. Health/usage/cooldown/verification writes do not advance edit revisions. Changed configurations clear old verification; delayed verification writes compare original provider/config/credentials and model identity/revision, and delayed key reads/health cannot touch replacement identities. AiProviderCommands reuses the original local validator and DB write with an external transaction: atomic CAS/write/receipt, private-key HMAC, safe fixed results. HTTP/WS/native forms share it; drafts and original identities survive deletion, confirmation is explicit, stable links cannot select a replacement. AI core five-file 97/0, legacy 22/0 and DOM root/proxy passed; compileall passed. Next: public key/model/chain/parameter commands and durable verification/model-fetch operations, then vault/API Key/v2 and domain-wide audit. Other AI public writes still need CAS; do not mistake identity guards for durable network admission. Keep P10 unaccepted/uncommitted, rc12 and experimental 039 unfrozen, 027–038 unchanged, HEAD f60412b. P11/P12 pending; goal active. Finish phase acceptance, stage code/tests/docs, review staged diff, commit locally and verify/record SHA before P11. Do not stage the pre-existing downloads/models.py BOM delta. No real supplier/database upgrade/push/release/deployment.

**Latest catalogue/chain continuation (2026-10-16, supersedes all P10 snapshots above):** 2967 collected only; 103 JUnit reports filtered to current full node IDs and latest report mtime yield 1356 distinct passed, zero failure/error/skip, not a whole-suite run. AiCatalogueCommands now covers all eight local key/model actions through HTTP/WS/native forms. Additions use provider collection revisions; item edits use stable UUID/config revisions. Key cooldown reset additionally uses health_revision, consumes only that version, and fixed replay cannot clear later cooldowns. CAS/original DB writes/safe receipts share one transaction; encryption stays outside it, key-bearing hashes use private-key HMAC. Native conflict drafts retain original identities/versions/keys and nonsecret values; api_keys is never echoed, only restored to a DOM property for realtime rejection. No-JS retries must paste again. AiChainCommands covers default/archive_path/candidate_admission independently via ai-chain:<scope>; original ordering is shared as chain_order, original DB save accepts an external connection. Internal chain writes/member deletion advance scope versions; model parameter/health changes do not. Native pickers carry model ID/UUID, confirmations change only scope version and key, deleted/reused models cannot be adopted. Snapshot reads include relevant chain versions/catalogue epoch without making the epoch an edit lock. Combined seven-file 86/0, ordering/original AI unit 93/0, adjacent five-file 80/0, legacy 46/0, final independence 1/0 and real HTMX/Alpine root/proxy DOM passed. Real 038 upgrade/DDL rollback/reinitialize fixtures cover health and chain versions. compileall/CodeGraph/diff checks passed; all processes terminal, staged empty, HEAD f60412b, 027–038 unchanged, no .scratch. Next: path AI parameter/prompt/model-source commands, durable verification/model-fetch admission with captured original configuration/credentials and restart UNKNOWN, vault/API Key, v2 and domain-wide audit. P10 remains unaccepted/uncommitted, rc12 and experimental 039 unfrozen; P11/P12 pending, Linux guardian execution still a P12 gap, full goal active. Commit code/tests/docs only after whole-phase acceptance, review staged diff and verify/record SHA before P11; exclude only the pre-existing models.py BOM delta. No real supplier/database upgrade/push/release/deployment.

**Latest path AI continuation (2026-10-16, supersedes all P10 snapshots above):** Path AI panel/prompt/model-source edits now share SettingsCommands across HTTP/WS/native forms. The eight panel fields are prepared through original validators in SettingsDraft, then CAS/settings/safe receipt commit together. Independent prompt reset shares path-ai revision but has its own non-nested form and key; action-filtered preference drafts prevent reset conflicts from blanking other panel fields. Path and candidate model sources use independent path-model-source/candidate-model-source revisions. New PUT /api/v1/settings/paths/ai/models fills the missing JSON path-source API; JSON model_source and native ai_model_source normalize together. Series enabling preserves preliminary error priority and rechecks the current master switch/effective chain in the final transaction. Concurrent master shutdown, model deletion or switch to an empty custom chain rejects all panel writes. Native conflicts preserve prompt/numbers/radios/checkboxes/original revision/key; rejected Series can be unchecked. Replaying an old reset cannot clear a later prompt. Internal writes advance the appropriate scope versions.

Path/settings/HTTP/real-038-upgrade five-file 38/0 (32.741s), legacy Web/JSON 90/0 (160.899s), real HTMX/Alpine root/proxy DOM and compileall passed. Initial core 8pass/4fail were fixture errors (nonexistent reader and dict instead of AiRequestParams); DOM first failed at parse due to duplicate sourceKey, then passed after renaming. 2991 collected only; 107XML/current complete node IDs/latest report mtime yield 1380 distinct passed, zero failure/error/skip, not a whole-suite run. All process handles terminal, staged empty, HEAD f60412b, frozen 027-038 unchanged, no .scratch; rc12 stays and experimental 039 remains unfrozen. P10 unaccepted/uncommitted; P11/P12 pending. Next: durable AI network admission for single/provider/all verification and model listing, captured original provider/model/credential configurations, lock-free network, disconnect-safe commit/dispatch, fixed same-key results and restart UNKNOWN without automatic resend. Existing verify_model final identity guards do not capture original inputs: _ask still reads current keys and verify_all reads each model during execution. Then vault/API Key secret-response recovery, v2/capabilities and domain-wide old API/Web/WS/draft audit. Linux guardian execution remains P12. Only whole-phase acceptance permits staging code/formal tests/docs, reviewing staged diff, local commit and verified/recorded SHA before P11. Exclude only the pre-existing models.py BOM delta. Goal active; no real supplier/database upgrade/push/release/deployment.

**Latest AI network continuation (2026-10-16, supersedes all P10 snapshots above):** AiNetworkCommands admits single/provider/all verification and model listing with fixed original provider/model/available-key envelopes, outside-lock network, independent durable model/listing claims and safe results. Same-key replay returns fixed 202/operation ID before reading current objects; missing conditions428, changed config409, deleted/reused identity410, overlapping models/listings409 AI_NETWORK_BUSY. Network does not consume edit revisions. Captured probes never adopt replacement configuration/keys; delayed verification additionally checks RUNNING operation/LIVE worker session. Disconnect-safe commit/dispatch and shutdown drain passed; restart marks RUNNING UNKNOWN and releases claims without resend. HTTP/WS/native forms share admission; GET/no-store results and recent ten operations reopen without network. Native conflicts retain original UUIDs/versions/key, explicit confirmation changes versions/key only. All enabled models are tested even with disabled providers; default-chain emptiness no longer hides the global test button. Fetched model selection carries discovery_operation_id; models-add verifies the original completed fetch/provider config/key revisions inside its save transaction, rejects stale selections without consuming collection revision, preserves drafts and cannot confirm stale listings. Completed add receipts still replay after later edits. Never persist upstream raw error text; native results use fixed safe Chinese explanations.

Network/catalogue/038-upgrade/worker/original-AI six-file134/0 (68.712s), latest identity/public/upgrade three-file29/0 (35.359s), legacy AI page plus contracts42/0 (57.812s), catalogue/public51/0 (76.901s); groups overlap. Real HTMX/Alpine root/proxy operation-result refresh and deleted-model conflict-draft preservation passed. 3019 collected only;120XML/current full node IDs/latest report mtime yield1408 distinct passed, zero failure/error/skip, not a whole-suite run. Initial public fixtures omitted required label (10 errors); fixing it exposed the empty-chain form bug (9pass/1fail), now fixed. Discovery race reproduced two failures before transactional guard. One attempted run named nonexistent test_ai_service.py and executed no tests; corrected test_ai_providers.py is included in134/0. All processes terminal. Next vault/API Key CAS/safe receipts/lost-plaintext recovery: old PUT/forms are still unconditional, native pending_api_key is an unsafe process-global cross-session slot, and retried generation currently replaces the key again. Then v2/capabilities, domain-wide routes/drafts and obsolete unreachable methods. P10 unaccepted/uncommitted, rc12,039 unfrozen,027–038 unchanged,HEAD f60412b; P11/P12 pending, Linux guardian remains P12, goal active. Only whole-phase acceptance permits stage/review/local commit/verified SHA before P11; exclude only pre-existing models.py BOM delta. No real supplier/database upgrade/push/release/deployment.


**Latest completed P11 / R98 (2026-10-16):** Version `0.3.0rc14`. Approval scanning now uses bounded rotation; thumbnail fetches reread state under the hash coordination lock; ComicInfo preparation is outside the SQLite write transaction with a final publication identity barrier; metadata synchronization rotates persistently and isolates failures. The focused P11 baseline is 131 passed with zero failures, errors, or skips. No migration was added and 039 remains frozen. P11 is committed locally as 22a29468397f3cdab76f643046c03035889c272f; exclude only the pre-existing BOM-only delta in `app/downloads/models.py`. P12 completed the Linux guardian, final local HTTP/WS/CBZ acceptance, and migration/recovery checks on 2026-10-17 (R99). No real supplier/database upgrade, push, release, or deployment.

**P12 verification checkpoint (2026-10-16; superseded by R99):** Migration/recovery (25 tests), HTTP/WS/v2, and CBZ/artifact/cancellation groups passed in the Windows environment. `node --check` passed; accounts, metadata, and realtime/log DOM scenarios passed at root and proxy prefixes using an isolated cached jsdom install. The Windows checkpoint was committed for Linux handoff; the real Linux/Docker checks passed on 2026-10-17 (see the top paragraph and `P12_ACCEPTANCE_AUDIT.md`).
