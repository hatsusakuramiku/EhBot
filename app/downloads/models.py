from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import time

from app.candidates.models import display_title


class DownloadState(str, Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    #: Pushed to qBittorrent and waiting on peers. The worker does not hold a
    #: lease in this state; a separate poller advances it.
    WAITING_TORRENT = "WAITING_TORRENT"
    #: The transfer stopped to ask a question only a person can answer (R104).
    #: No worker holds it and nothing advances it on its own.
    WAITING_CONFIRMATION = "WAITING_CONFIRMATION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    PAUSED = "PAUSED"
    STOPPING = "STOPPING"


PROVIDER_TELEGRAM = "TELEGRAM"

#: The same uploader archive, fetched over MTProto with the operator's own
#: account instead of the bot. A separate provider rather than a flag on
#: `TELEGRAM` because the two differ in every way a queue row has to show: the
#: credential, the ceiling, the failure vocabulary, and what an operator can do
#: about a failure.
PROVIDER_TELEGRAM_USER = "TELEGRAM_USER"
PROVIDER_EXHENTAI = "EXHENTAI"
PROVIDER_TELEGRAPH = "TELEGRAPH"
PROVIDER_EH_TORRENT = "EH_TORRENT"

#: Providers that can no longer start a job but still appear on historical rows.
#: R103 retired the Bot API download: EhBot's bot is a message receiver now, and
#: offering a `getFile` route beside MTProto meant two failure vocabularies and a
#: 20 MB ceiling nobody could explain. The constant stays because a cancelled
#: 2025 job still has to render its own provider.
RETIRED_PROVIDERS: frozenset[str] = frozenset({PROVIDER_TELEGRAM})

#: Packaging. Deliberately *not* in `SUPPORTED_PROVIDERS`: it shares the
#: `download_jobs` table but the download worker must never claim one, and the
#: conversion worker claims nothing else. It sat as a bare `'CONVERSION'` inside
#: three SQL statements while its four siblings had names, which is what let the
#: two queues read as one list.
PROVIDER_CONVERSION = "CONVERSION"

#: The providers the automatic router may choose between, in the order it tries
#: them when the operator has not reordered them (R103).
#:
#: `TELEGRAM_USER` leads: an account hands back the uploader's own file with no
#: Bot API ceiling. `TELEGRAPH` second -- a preview page is readable but it is a
#: 1280 px re-encode. `EH_TORRENT` third because it is original quality but
#: depends on peers existing. `EXHENTAI` is last and **off by default**: Archive
#: Download spends GP, and that stays an explicit decision (`exhentai_auto_fallback`),
#: not something a router does because the other three were unavailable.
AUTO_DOWNLOAD_PROVIDERS: tuple[str, ...] = (
    PROVIDER_TELEGRAM_USER,
    PROVIDER_TELEGRAPH,
    PROVIDER_EH_TORRENT,
    PROVIDER_EXHENTAI,
)

#: Providers the worker claims work for. `_claim_pending_job_sync` expands this
#: into its placeholder list, so a provider added here is picked up; a provider
#: added anywhere else would have its jobs silently left in PENDING forever.
SUPPORTED_PROVIDERS: tuple[str, ...] = (
    PROVIDER_TELEGRAM_USER,
    PROVIDER_EXHENTAI,
    PROVIDER_TELEGRAPH,
    PROVIDER_EH_TORRENT,
)

TERMINAL_DOWNLOAD_STATES: frozenset[str] = frozenset(
    {
        DownloadState.COMPLETED.value,
        DownloadState.FAILED.value,
        DownloadState.CANCELLED.value,
    }
)

#: States that count against concurrency. WAITING_TORRENT is absent on
#: purpose: the transfer is the client's work, not this process's, so a job
#: parked on peers must not occupy a download slot.
ACTIVE_DOWNLOAD_STATES: frozenset[str] = frozenset(
    {DownloadState.PENDING.value, DownloadState.DOWNLOADING.value}
)

#: States the operator can still act on, so the dashboard keeps showing them.
OPEN_DOWNLOAD_STATES: frozenset[str] = frozenset(
    {
        DownloadState.PENDING.value,
        DownloadState.DOWNLOADING.value,
        DownloadState.WAITING_TORRENT.value,
        DownloadState.WAITING_CONFIRMATION.value,
        DownloadState.PAUSED.value,
        DownloadState.STOPPING.value,
        DownloadState.FAILED.value,
    }
)

#: Failures that mean the operator has to supply something, not that the job
#: is broken. The candidate parks in NEEDS_INFO with the reason on display and
#: stays reviewable, instead of being buried in the failed queue.
NEEDS_INFO_DOWNLOAD_ERRORS: frozenset[str] = frozenset(
    {"TELEGRAPH_PAGE_COUNT_MISMATCH"}
)

#: Packaging states. They live here rather than in `app.conversion.service`
#: because they are values of `download_jobs.state`, the same column the
#: download states above occupy, and because the queue grouping below has to
#: classify both kinds of job without importing the conversion worker (which
#: imports this module). `app.conversion.service` re-exports these names, so
#: existing `from app.conversion.service import CONVERSION_STATE_*` keeps
#: resolving to the one definition here.
CONVERSION_STATE_PENDING = "CONVERSION_PENDING"
CONVERSION_STATE_RUNNING = "CONVERSION_RUNNING"
CONVERSION_STATE_COMPLETED = "CONVERSION_COMPLETED"
CONVERSION_STATE_FAILED = "CONVERSION_FAILED"
#: Recoverable states: the operator can supply the missing volume or password
#: and requeue the same task without losing the backend snapshot.
CONVERSION_STATE_WAITING_VOLUMES = "CONVERSION_WAITING_VOLUMES"
CONVERSION_STATE_WAITING_PASSWORD = "CONVERSION_WAITING_PASSWORD"

#: The layout template renders a path this filesystem will not take for *this*
#: book -- a title long enough to blow the path ceiling, or one carrying
#: characters a path segment cannot hold.
#:
#: A waiting state rather than a failure, and the difference is the point. The
#: archive is intact, nothing was attempted, and the remedy is an edit the
#: operator makes (shorten the title, or pin an explicit path on the work detail
#: page) followed by a requeue -- which is precisely the shape of 待补分卷 and
#: 待补密码. Marking it FAILED would file a book that was never touched under
#: 打包失败 beside books whose packing genuinely broke, and would offer 重试 as
#: the remedy when retrying re-renders the same impossible path.
#:
#: Why the packer parks a row at all instead of the batch just skipping the work:
#: a skip is a sentence in a flash message that is gone on the next navigation,
#: and 「这本书为什么没打包」 has to still be answerable tomorrow. The row carries
#: `error_code`/`error_message`, so the 需干预 tab shows the reason per book.
CONVERSION_STATE_WAITING_PATH = "CONVERSION_WAITING_PATH"

RECOVERABLE_CONVERSION_STATES: frozenset[str] = frozenset(
    {
        CONVERSION_STATE_WAITING_VOLUMES,
        CONVERSION_STATE_WAITING_PASSWORD,
        CONVERSION_STATE_WAITING_PATH,
    }
)

#: Queue ordering. Lower runs first; the default leaves room to promote and to
#: demote without renumbering the rest of the queue. The bounds exist so the
#: interface can offer a slider and the API can refuse a value that would sort
#: ahead of, or behind, everything forever.
DEFAULT_JOB_PRIORITY = 100
MIN_JOB_PRIORITY = 1
MAX_JOB_PRIORITY = 999

#: The four buckets the queue is shown in. Which one a job lands in is decided
#: by `DownloadJobSummary.queue_group`; the Chinese labels live in
#: `app.api.status` with every other piece of display vocabulary.
QUEUE_GROUP_ACTIVE = "active"
QUEUE_GROUP_WAITING = "waiting"
QUEUE_GROUP_ATTENTION = "attention"
QUEUE_GROUP_PAUSED = "paused"

#: Display order, not alphabetical: an operator scans top-down and the things
#: that need them come before the things that do not.
QUEUE_GROUPS: tuple[str, ...] = (
    QUEUE_GROUP_ATTENTION,
    QUEUE_GROUP_ACTIVE,
    QUEUE_GROUP_WAITING,
    QUEUE_GROUP_PAUSED,
)

#: Why a job needs the operator. Each is something they can act on, which is
#: what separates these from a generic failure: a missing volume or password is
#: an ask, and a stalled torrent is a decision (wait, or switch source).
ATTENTION_MISSING_VOLUMES = "MISSING_VOLUMES"
ATTENTION_MISSING_PASSWORD = "MISSING_PASSWORD"
#: The rendered archive path is unusable for this book. An ask, not a failure:
#: the operator shortens the title or pins a path, then requeues.
ATTENTION_INVALID_PATH = "INVALID_PATH"
ATTENTION_MISSING_PAGES = "MISSING_PAGES"
#: R104: the preview page disagrees with the gallery's `Pages` and a person has
#: to say whether that is acceptable. Distinct from `MISSING_PAGES` (a hard
#: failure) because this one is a question, not a defect.
ATTENTION_PAGE_COUNT_MISMATCH = "PAGE_COUNT_MISMATCH"
ATTENTION_STALLED_TORRENT = "STALLED_TORRENT"
ATTENTION_FAILED = "FAILED"

#: Error codes that can never succeed on a retry, so the UI hides the button.
#: `TORRENT_CONTENT_UNREACHABLE` / `TORRENT_CONTENT_UNEXPECTED` are deliberately
#: absent: a readability failure on the saved path is usually the operator's
#: misconfigured path being fixed, after which the retry can re-verify the file
#: and succeed without a fresh push.
PERMANENT_DOWNLOAD_ERRORS: frozenset[str] = frozenset(
    {
        "TELEGRAM_FILE_TOO_BIG",
        "ATTACHMENT_INVALID",
        "TELEGRAM_SOURCE_CHANGED",
        "TELEGRAM_SOURCE_ACCOUNT_REQUIRED",
        "PROVIDER_UNSUPPORTED",
        "CANDIDATE_NOT_DOWNLOADABLE",
        "TELEGRAPH_NO_IMAGES",
        "TELEGRAPH_IMAGE_BLOCKED",
        "TELEGRAPH_LIMIT_EXCEEDED",
        "TORRENT_CLIENT_NOT_CONFIG",
        "TORRENT_CLIENT_AUTH",
        "TORRENT_NOT_AVAILABLE",
        "TORRENT_FILE_INVALID",
        # A deleted source message cannot come back, so retrying the user-account
        # route can only fail the same way. The session errors are deliberately
        # *not* here: a re-login makes them work, and the retry button is how an
        # operator resumes the job afterwards.
        "TELEGRAM_USER_MESSAGE_GONE",
        "TELEGRAM_USER_NO_ACCESS",
    }
)


@dataclass(frozen=True, slots=True)
class DownloadedWork:
    """One downloaded work as the 已下载内容 page lists it.

    A work rather than a job: the page answers「这本书现在是什么状态」, and that
    spans two rows -- the download that produced the archive and the packaging
    task that produced the CBZ. Joining them here rather than in the view is
    what lets one row carry both `archive_path` and `cbz_path`, and what keeps
    the page from having to pair jobs by candidate itself.

    `pack_state` is `None` when nothing has ever been packed, which is a
    different thing from a packaging task that failed: the first offers 打包,
    the second offers 重新打包 with an error to read.
    """

    candidate_id: int
    #: The download job. Always present -- a work with no completed download is
    #: not downloaded content and the query excludes it.
    job_id: int
    provider: str
    state: str
    title: str | None
    archive_path: str | None
    archive_size: int | None
    #: The packaging task, when there has been one.
    pack_job_id: int | None = None
    pack_state: str | None = None
    pack_error_code: str | None = None
    pack_error_message: str | None = None
    cbz_path: str | None = None
    cbz_size: int | None = None
    page_count: int | None = None
    #: Set once the operator has renamed or relocated the book, and the reason a
    #: later repack lands on their path instead of re-deriving it. Written by the
    #: packer onto the artifact row, so it exists only after a successful pack;
    #: `pinned_path` is the newer, authoritative answer and survives without one.
    library_relative_path: str | None = None
    #: The explicit archive path from `work_archive_paths`, when one is set. This
    #: is where the *next* pack will put the book, which is a different question
    #: from `cbz_path` -- where the last one put it -- and the page shows both so
    #: an operator can see a pending move before it happens.
    pinned_path: str | None = None
    #: Whether that path was typed by an operator rather than computed from the
    #: layout template. A computed path may be recomputed; a typed one may not.
    pinned_is_manual: bool = False
    #: The path the model last answered for this book, from
    #: `ai_path_suggestions`. Read only to *label* a path (「AI 生成」), never to
    #: decide one: the comparison against `archive_relative_path` is what says
    #: whether the path on screen is the AI's, and a rename turns it off.
    ai_relative_path: str | None = None
    artist: str | None = None
    category: str | None = None
    language: str | None = None
    #: Chinese and upstream tag strings, comma-joined, exactly as stored. The
    #: 已下载 card shows every Chinese tag -- the same list the candidate grid
    #: renders -- and `raw_tags` rides along for clients that search upstream
    #: names.
    tags: str | None = None
    raw_tags: str | None = None
    thumb_url: str | None = None
    updated_at: str = ""
    #: The candidate's filter verdict, carried so a flagged row can say why
    #: (R60). Mostly `ACCEPT`; the serializer renders it only when it explains,
    #: which on this page is rare -- a work is normally here because it passed.
    filter_result: str | None = None
    filter_reason: str | None = None

    #: The work identity and edit version read with this row's state.
    work_id: str | None = None
    revision: int | None = None

    @property
    def archive_relative_path(self) -> str | None:
        """Where this book's CBZ belongs, newest answer first.

        The pin is the operator's or the batch's decision about the *next* pack;
        `library_relative_path` is what the last pack recorded. Reading the pin
        first is what makes a path set before the first pack take effect, and
        falling back is what keeps every rename made before migration 015
        working without a data migration.
        """
        return self.pinned_path or self.library_relative_path

    @property
    def is_packaged(self) -> bool:
        """Whether a CBZ exists. The artifact, never the job state.

        Packaging does not change the candidate's status and a re-download can
        put a new task in flight beside a finished book, so the artifact is the
        only honest evidence -- the same rule `work_stage` follows.
        """
        return bool(self.cbz_path)


@dataclass(frozen=True, slots=True)
class ReArchiveCandidate:
    """One work the 一键重新归档 sweep may act on.

    A slimmer read than `DownloadedWork`, because the sweep asks three different
    questions per work -- 「打包过吗」, 「记录在哪」, 「这个路径是操作员定的吗」 -- and
    loads each work's metadata separately when it recomputes a path. Carrying the
    whole downloaded-work join (artist, category, thumbnail, page count) through
    the whole library to answer those three would be work nobody reads.

    `candidate_id` is the identity: the sweep is one row per book, not per job.
    """

    candidate_id: int
    title: str | None
    #: None when nothing has ever been packed, which is a different question from
    #: 「打包失败」 -- the two need different remedies, and the sweep treats them
    #: differently too.
    pack_state: str | None = None
    #: The published CBZ, when one exists. Its presence is what makes a work
    #: 「已打包」: packaging does not change the candidate's status, so the artifact
    #: is the only honest evidence.
    cbz_path: str | None = None
    #: What the last successful pack recorded, and the pin from the detail page's
    #: form. Read together through `relative_path`, newest first, the way
    #: `DownloadedWork.archive_relative_path` reads them.
    library_relative_path: str | None = None
    pinned_path: str | None = None
    pinned_is_manual: bool = False

    @property
    def relative_path(self) -> str | None:
        """Where this book is recorded to live, the pin taking precedence."""
        return self.pinned_path or self.library_relative_path

    @property
    def is_packaged(self) -> bool:
        return bool(self.cbz_path)


@dataclass(frozen=True, slots=True)
class DownloadJobSummary:
    job_id: int
    candidate_id: int
    provider: str
    state: str
    attempt_count: int
    error_code: str | None
    error_message: str | None
    artifact_path: str | None
    artifact_size: int | None
    created_at: str
    updated_at: str
    #: Provider-specific progress. Only the torrent route writes anything the
    #: dashboard reads, and it is a dict rather than columns because the shape
    #: belongs to the provider, not to the queue.
    details: dict = field(default_factory=dict)
    #: A conversion job's finished CBZ, read from the artifact table so the
    #: detail page can show the packaging output next to the download source.
    artifact_cbz_path: str | None = None
    #: Queue position. Both workers claim `ORDER BY priority, id`, so this is
    #: the only thing an operator can change to reorder pending work.
    priority: int = DEFAULT_JOB_PRIORITY
    #: The work's name, resolved by the same `title_subquery()` every other list
    #: uses (R81). `None` means the candidate has no title *yet* -- a real state
    #: (待补充), not an empty string -- and `display_title` below carries the
    #: fallback the queue row shows.
    title: str | None = None
    #: The gallery id, read alongside the title so `display_title` can fall back
    #: to `#<gid>` without a second query.
    ex_gid: int | None = None
    task_id: str | None = None
    revision: int = 1
    generation: int = 1
    attempt_id: str | None = None
    pending_operation: str | None = None
    #: R104: the open preview-page question, `{"found": n, "expected": m}`, or
    #: None. Read from `queue_waits` with the job so a row can offer the two
    #: numbers without a second request.
    page_count_wait: dict | None = None

    @property
    def display_title(self) -> str:
        """The work's name for a queue row (R81).

        Shares `app.candidates.models.display_title` rather than repeating the
        `#<gid>` / `候选 #<id>` fallback: the queue is one more place a work is
        named, and a second copy is how the two would come to disagree.
        """
        return display_title(self.title, self.ex_gid, self.candidate_id)

    @property
    def is_retryable(self) -> bool:
        """A failed or paused job can be requeued unless the cause is permanent."""
        if self.state == DownloadState.PAUSED.value:
            return True
        if self.state != DownloadState.FAILED.value:
            return False
        return self.error_code not in PERMANENT_DOWNLOAD_ERRORS

    @property
    def is_pausable(self) -> bool:
        """Only a job that has not been claimed yet can be held back."""
        return self.state == DownloadState.PENDING.value

    @property
    def is_cancellable(self) -> bool:
        return self.state in {
            DownloadState.PENDING.value,
            DownloadState.DOWNLOADING.value,
            DownloadState.WAITING_TORRENT.value,
            DownloadState.WAITING_CONFIRMATION.value,
            DownloadState.PAUSED.value,
            DownloadState.FAILED.value,
        }

    @property
    def is_waiting_for_peers(self) -> bool:
        return self.state == DownloadState.WAITING_TORRENT.value

    @property
    def progress_percent(self) -> int:
        try:
            return int(round(float(self.details.get("progress") or 0.0) * 100))
        except (TypeError, ValueError):
            return 0

    @property
    def was_already_in_client(self) -> bool:
        """The push found this infohash already registered in qBittorrent.

        Not a failure, but it means the entry EhBot reads from was created by
        someone else, so its save path may differ from the configured one.
        """
        return bool(self.details.get("was_already_in_client"))

    @property
    def upload_speed(self) -> int:
        try:
            return int(self.details.get("upspeed") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def download_speed(self) -> int:
        """Bytes per second the client is currently pulling, 0 if unknown."""
        try:
            return int(self.details.get("dlspeed") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def num_seeds(self) -> int:
        """Seeders the client can see. Zero is the number that matters here."""
        try:
            return int(self.details.get("num_seeds") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def eta_seconds(self) -> int | None:
        """The client's estimate, or None when it has not made one.

        qBittorrent reports 8640000 for「unknown」rather than omitting the field,
        so that sentinel is treated as no estimate: showing「剩 100000 分」would
        be worse than showing nothing.
        """
        raw = self.details.get("eta")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        if value <= 0 or value >= 8640000:
            return None
        return value

    @property
    def torrent_state(self) -> str:
        """The client's own state name, e.g. `downloading` or `stalledUP`."""
        return str(self.details.get("state") or "")

    @property
    def stalled_minutes(self) -> int | None:
        """How long the torrent has had no seeder, or None if it has one.

        A stall is deliberately not a failure, so this is the number the
        operator uses to decide between waiting and switching sources.
        """
        since = self.details.get("stalled_since")
        if not isinstance(since, (int, float)):
            return None
        return max(0, int((time.time() - float(since)) // 60))

    @property
    def attention_reason(self) -> str | None:
        """What the operator has to do about this job, or None if nothing.

        Ordered by specificity: a missing password is a more useful thing to
        read than「失败」, so the specific asks are tested before the generic
        failure. A stalled torrent appears here without being FAILED anywhere --
        the swarm may still deliver it, and marking it failed would both lose
        the transfer and lie about what happened.
        """
        if self.state == CONVERSION_STATE_WAITING_VOLUMES:
            return ATTENTION_MISSING_VOLUMES
        if self.state == CONVERSION_STATE_WAITING_PASSWORD:
            return ATTENTION_MISSING_PASSWORD
        if self.state == CONVERSION_STATE_WAITING_PATH:
            return ATTENTION_INVALID_PATH
        if self.state == DownloadState.WAITING_CONFIRMATION.value:
            return ATTENTION_PAGE_COUNT_MISMATCH
        if self.state in {
            DownloadState.FAILED.value,
            CONVERSION_STATE_FAILED,
        }:
            if self.error_code in NEEDS_INFO_DOWNLOAD_ERRORS:
                return ATTENTION_MISSING_PAGES
            return ATTENTION_FAILED
        if self.is_waiting_for_peers and self.stalled_minutes is not None:
            return ATTENTION_STALLED_TORRENT
        return None

    @property
    def queue_group(self) -> str:
        """Which of the four queue sections this job belongs in.

        Attention is tested first so a stalled or parked job is never filed
        under「进行中」where an operator would scroll past it. Everything else
        follows from the state: work happening now, work queued behind it, and
        work the operator has held back.
        """
        if self.attention_reason is not None:
            return QUEUE_GROUP_ATTENTION
        if self.state == DownloadState.PAUSED.value:
            return QUEUE_GROUP_PAUSED
        if self.state in {
            DownloadState.PENDING.value,
            CONVERSION_STATE_PENDING,
        }:
            return QUEUE_GROUP_WAITING
        # DOWNLOADING, WAITING_TORRENT with a live peer and CONVERSION_RUNNING:
        # in all three something this process coordinates is moving.
        return QUEUE_GROUP_ACTIVE


@dataclass(frozen=True, slots=True)
class DownloadEnqueueResult:
    job_id: int
    created: bool
    state: str
    task_id: str | None = None
    revision: int = 1


DOWNLOAD_STATE_PENDING = "PENDING"
DOWNLOAD_STATE_DOWNLOADING = "DOWNLOADING"
DOWNLOAD_STATE_WAITING_TORRENT = "WAITING_TORRENT"
DOWNLOAD_STATE_WAITING_CONFIRMATION = "WAITING_CONFIRMATION"
DOWNLOAD_STATE_COMPLETED = "COMPLETED"
DOWNLOAD_STATE_FAILED = "FAILED"
DOWNLOAD_STATE_CANCELLED = "CANCELLED"
DOWNLOAD_STATE_PAUSED = "PAUSED"
DOWNLOAD_STATE_STOPPING = "STOPPING"

#: How many downloads may run at once (R109). Two by default: one transfer spends
#: most of its time waiting on the network, and a single slot made a slow book
#: hold the whole queue. The packer stays at one -- it is CPU-bound.
SETTING_DOWNLOAD_CONCURRENCY = "download_concurrency"
DEFAULT_DOWNLOAD_CONCURRENCY = 2
MIN_DOWNLOAD_CONCURRENCY = 1
MAX_DOWNLOAD_CONCURRENCY = 8

#: How much queued work the enqueue path will accept before it starts refusing
#: (R109). Zero disables the ceiling. Five hundred is roughly a week of an
#: unattended deployment's approvals; beyond that the backlog is a symptom, not a
#: queue.
SETTING_QUEUE_ADMISSION_LIMIT = "queue_admission_limit"
DEFAULT_QUEUE_ADMISSION_LIMIT = 500
MIN_QUEUE_ADMISSION_LIMIT = 0
MAX_QUEUE_ADMISSION_LIMIT = 100_000

#: How long a terminal job with nothing on disk is kept before the maintenance
#: pass removes it (R110). The history tab is a query over `download_jobs`, and
#: that table only ever grew; completed work keeps its rows because it owns
#: artifacts, while failures and cancellations are the noise this bounds. Zero
#: means keep everything.
SETTING_HISTORY_RETENTION_DAYS = "queue_history_retention_days"
DEFAULT_HISTORY_RETENTION_DAYS = 180
MIN_HISTORY_RETENTION_DAYS = 0
MAX_HISTORY_RETENTION_DAYS = 3650

#: Command receipts are replay protection, not history: a key older than this
#: cannot be replayed by any client that still holds it.
RECEIPT_RETENTION_DAYS = 7
