# EhBot — Business invariants

Moved out of `AGENTS.md` in R116. The pipeline's rules, each with the defect
that made it a rule.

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
