from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timezone
from contextlib import nullcontext
from pathlib import Path
import time
from uuid import uuid4

from app.connections.models import ProviderConnectionError, refusal_detail
from app.connections.telegram_files import document_id
from app.db.database import Database, title_subquery
from app.downloads.models import (
    CONVERSION_STATE_COMPLETED,
    CONVERSION_STATE_FAILED,
    CONVERSION_STATE_PENDING,
    DEFAULT_DOWNLOAD_CONCURRENCY,
    DEFAULT_QUEUE_ADMISSION_LIMIT,
    MAX_DOWNLOAD_CONCURRENCY,
    MAX_QUEUE_ADMISSION_LIMIT,
    MIN_DOWNLOAD_CONCURRENCY,
    MIN_QUEUE_ADMISSION_LIMIT,
    SETTING_DOWNLOAD_CONCURRENCY,
    SETTING_QUEUE_ADMISSION_LIMIT,
    DOWNLOAD_STATE_CANCELLED,
    DOWNLOAD_STATE_COMPLETED,
    DOWNLOAD_STATE_DOWNLOADING,
    DOWNLOAD_STATE_FAILED,
    DOWNLOAD_STATE_PAUSED,
    DOWNLOAD_STATE_STOPPING,
    DOWNLOAD_STATE_PENDING,
    DOWNLOAD_STATE_WAITING_CONFIRMATION,
    DOWNLOAD_STATE_WAITING_TORRENT,
    MAX_JOB_PRIORITY,
    MIN_JOB_PRIORITY,
    NEEDS_INFO_DOWNLOAD_ERRORS,
    OPEN_DOWNLOAD_STATES,
    PERMANENT_DOWNLOAD_ERRORS,
    PROVIDER_CONVERSION,
    PROVIDER_EH_TORRENT,
    PROVIDER_EXHENTAI,
    PROVIDER_TELEGRAM_USER,
    PROVIDER_TELEGRAPH,
    RETIRED_PROVIDERS,
    SUPPORTED_PROVIDERS,
    TERMINAL_DOWNLOAD_STATES,
    DownloadEnqueueResult,
    DownloadJobSummary,
    DownloadState,
)


from app.downloads.queue import DownloadError, QueueControl, STALE_EXECUTION_ERRORS, task_snapshot
from app.downloads.execution import attempt_path, execution_scope, failure_transaction, run_sync
from app.downloads.worker import bind_claim, track_execution
from app.downloads.budgets import local_available, remote_available, record_interruption
from app.exhentai.errors import ExHentaiDownloadError
from app.telegraph.models import TelegraphPageCountMismatch


def _age_seconds(stamp: str | None, now: datetime) -> int | None:
    """Seconds since a SQLite `CURRENT_TIMESTAMP`, or None when there is none.

    SQLite writes `YYYY-MM-DD HH:MM:SS` in UTC without a zone marker, so it is
    parsed explicitly rather than handed to `fromisoformat`, which would read it
    as naive local time on one host and UTC on another.
    """
    if not stamp:
        return None
    try:
        moment = datetime.strptime(str(stamp), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None
    return max(0, int((now - moment).total_seconds()))


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _percentile(sorted_values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for an empty window."""
    if not sorted_values:
        return None
    index = min(len(sorted_values) - 1, max(0, int(round(fraction * (len(sorted_values) - 1)))))
    return sorted_values[index]


def _step_percentiles(connection, *, window_hours: int = 24, limit: int = 5000) -> list[dict]:
    """p50/p90/p99 per recorded step over the last day (R114).

    `queue_steps` was written since R108 and read by nothing. SQLite has no
    percentile function, so the durations are fetched (bounded) and ranked here:
    a few thousand floats is cheaper than the alternatives -- a stored histogram
    table, or an extension the container does not have.
    """
    rows = connection.execute(
        "SELECT step, (julianday(finished_at) - julianday(started_at)) * 86400.0 * 1000.0 "
        "FROM queue_steps WHERE finished_at IS NOT NULL "
        "AND finished_at >= datetime('now', ?) "
        "ORDER BY started_at DESC LIMIT ?",
        (f"-{int(window_hours)} hours", int(limit)),
    ).fetchall()
    grouped: dict[str, list[float]] = {}
    for step, duration in rows:
        if duration is None or duration < 0:
            continue
        grouped.setdefault(str(step), []).append(float(duration))
    result = []
    for name in sorted(grouped):
        values = sorted(grouped[name])
        result.append(
            {
                "step": name,
                "count": len(values),
                "p50_ms": round(_percentile(values, 0.5) or 0, 1),
                "p90_ms": round(_percentile(values, 0.9) or 0, 1),
                "p99_ms": round(_percentile(values, 0.99) or 0, 1),
            }
        )
    return result


#: How long an interrupted job waits before it may be claimed again, by recovery
#: number (the fourth interruption fails the job instead). Spreading the retries
#: out is what turns a crash loop from a once-a-second event into a once every
#: few minutes one -- the recovery budget was always three, but it used to be
#: spent in three seconds.
RECLAIM_BACKOFF_SECONDS: tuple[int, ...] = (60, 300, 900)


def _reclaim_backoff(connection, job_id: int) -> str:
    """The `retry_at` a requeued job gets, derived from its recovery count."""
    row = connection.execute(
        "SELECT recovery_count FROM download_jobs WHERE id = ?", (job_id,)
    ).fetchone()
    count = int(row[0]) if row and row[0] is not None else 1
    index = min(max(count - 1, 0), len(RECLAIM_BACKOFF_SECONDS) - 1)
    return f"+{RECLAIM_BACKOFF_SECONDS[index]} seconds"


def _read_int_setting(connection, key: str, default: int, minimum: int, maximum: int) -> int:
    """Read one archive setting inside the caller's transaction, clamped."""
    row = connection.execute(
        "SELECT value FROM archive_settings WHERE key = ?", (key,)
    ).fetchone()
    try:
        value = int(str(row[0]).strip()) if row is not None else default
    except (TypeError, ValueError):
        value = default
    return min(max(value, minimum), maximum)


class DownloadService:
    def __init__(
        self,
        database: Database,
        work_path: Path,
        telegram_user_client=None,
        exhentai_download=None,
        telegraph_download=None,
        torrent_push=None,
        stop_pack=None,
        cleanup_removals=None,
        account_scope=None,
        auto_pack=None,
        auto_pack_enabled=None,
        work_path_provider=None,
        notify=None,
        exhentai_preflight=None,
        telegraph_preflight=None,
        telegram_user_source=None,
        exhentai_source=None,
        manual_enqueue=None,
        reclaim_pack=None,
        sync_metadata=None,
    ) -> None:
        self._database = database
        self._queue_control = QueueControl(database, switch_preflight=self._preflight_switch)
        self._work_path = work_path
        # Resolved per delivery: the operator can log the user account in, or
        # Telegram can revoke the session, between one job and the next.
        self._telegram_user_client = telegram_user_client
        self._exhentai_download = exhentai_download
        self._telegraph_download = telegraph_download
        self._exhentai_preflight = exhentai_preflight
        self._telegraph_preflight = telegraph_preflight
        # Pushing hands the transfer to qBittorrent, which then owns the seed's
        # lifecycle. Auto-pack hands a finished download to the conversion queue.
        self._torrent_push = torrent_push
        self._stop_pack = stop_pack
        self._cleanup_removals = cleanup_removals
        self._account_scope = account_scope
        self._telegram_user_source = telegram_user_source
        self._exhentai_source = exhentai_source
        self._manual_enqueue = manual_enqueue
        self._reclaim_pack = reclaim_pack
        self._sync_metadata = sync_metadata
        self._last_reconcile = 0.0
        self._auto_pack = auto_pack
        self._auto_pack_enabled = auto_pack_enabled
        # Resolved per job so an operator directory change applies without a
        # restart; the constructor value stays the default.
        self._work_path_provider = work_path_provider
        # Called with a job id after the worker finishes a delivery, so the
        # interface can refresh without polling. Optional, and deliberately
        # fire-and-forget: this service must keep working with nothing attached.
        self._notify = notify
        self._worker_task: asyncio.Task[None] | None = None
        self._active_attempts: dict[str, asyncio.Task] = {}
        self._operation_task: asyncio.Task | None = None
        self._operation_lock = asyncio.Lock()

    async def _effective_work_path(self) -> Path:
        if self._work_path_provider is None:
            return self._work_path
        resolved = await self._work_path_provider()
        return resolved or self._work_path

    async def enqueue_telegram_user_download(
        self,
        candidate_id: int,
        attachment: dict,
        *,
        redownload: bool = False,
        automatic_match=None,
    ) -> DownloadEnqueueResult:
        """Queue the MTProto route for one attachment.

        The idempotency key names the provider, so the same attachment can hold
        one bot job and one user job: an operator whose 20 MB attempt failed asks
        for the user route on the same candidate, and a shared key would make
        that a no-op that looks like nothing happened.
        """
        key, details = await self._prepare_telegram_user_download(candidate_id, attachment)
        return await self._enqueue(candidate_id, PROVIDER_TELEGRAM_USER, key, details,
                                   redownload=redownload, automatic_match=automatic_match)

    async def _prepare_telegram_user_download(self, candidate_id, attachment):
        file_unique_id = str(attachment.get("file_unique_id") or "")
        chat_id = attachment.get("chat_id")
        message_id = attachment.get("message_id")
        if chat_id is None or message_id is None:
            # Not fatal: `locate_candidate_message` recovers both numbers from
            # `source_messages` for attachments ingested before they were stored
            # inline. Resolved at enqueue time so a job that can never run is
            # refused where the operator is looking, not hours later in a worker.
            located = await self._database.locate_candidate_message(
                candidate_id, file_unique_id or None
            )
            if located is None:
                raise DownloadError(
                    "ATTACHMENT_INVALID",
                    "找不到该附件所在的源消息，无法用用户账户下载",
                )
            chat_id, message_id = located
        details = {
            "chat_id": int(chat_id),
            "message_id": int(message_id),
            "file_name": attachment.get("file_name"),
            "file_unique_id": attachment.get("file_unique_id"),
            "size_bytes": int(attachment.get("size_bytes") or 0),
            **self._source_binding(attachment),
        }
        if self._account_scope is not None:
            await run_sync(self._validate_telegram_source_sync, candidate_id, details, None)
        if self._telegram_user_source is not None:
            try:
                details.update(await self._telegram_user_source({**attachment, "chat_id": int(chat_id), "message_id": int(message_id)}))
            except ProviderConnectionError as exc:
                raise DownloadError(exc.code, exc.public_message) from exc
        elif attachment.get("account_kind") == "TG_USER":
            details["download_file_unique_id"] = attachment.get("file_unique_id")
        return f"telegram-user:{candidate_id}:{file_unique_id or message_id}", json.dumps(details, separators=(",", ":"))

    async def prepare_work_download(self, candidate_id, provider, attachment=None):
        """Resolve source/network inputs before a versioned approval transaction."""
        if provider == PROVIDER_TELEGRAM_USER:
            key, details = await self._prepare_telegram_user_download(candidate_id, attachment or {})
        else:
            prefixes = {PROVIDER_EH_TORRENT: 'torrent', PROVIDER_TELEGRAPH: 'telegraph', PROVIDER_EXHENTAI: 'exhentai'}
            if provider not in prefixes:
                raise DownloadError('PROVIDER_UNSUPPORTED', '不支持的下载来源')
            key, details = f'{prefixes[provider]}:{candidate_id}', '{}'
        pack = await self._auto_pack_enabled() if self._auto_pack_enabled is not None else None
        return {'provider': provider, 'idempotency_key': key, 'details_json': details, 'pack_requested': pack}

    @staticmethod
    def _source_binding(attachment: dict) -> dict:
        """Freeze source identity separately from a verified download account."""
        return {"observation_id": attachment.get("observation_id"),
                "observation_revision": attachment.get("observation_revision"),
                "origin_account_id": attachment.get("account_id"),
                "origin_account_kind": attachment.get("account_kind"), "peer_type": attachment.get("peer_type"),
                "account_id": attachment.get("account_id")}

    def _validate_telegram_source_sync(self, candidate_id: int, details: dict, kind: str | None, connection=None) -> None:
        """Reject stale or foreign observations before contacting a provider."""
        with nullcontext(connection) if connection is not None else self._database.connection() as connection:
            row = connection.execute(
                "SELECT sm.observation_revision, ta.external_account_id, ea.kind, sm.attachment_json, "
                "sm.chat_id, sm.message_id FROM source_messages sm "
                "JOIN candidate_messages cm ON cm.source_message_id = sm.id "
                "JOIN telegram_accounts ta ON ta.id = sm.account_id "
                "LEFT JOIN external_accounts ea ON ea.account_id = ta.external_account_id "
                "WHERE sm.id = ? AND cm.candidate_id = ? AND sm.message_state = 'ACTIVE'",
                (details.get("observation_id"), candidate_id),
            ).fetchone()
            if row is None or row[0] != details.get("observation_revision"):
                raise DownloadError("TELEGRAM_SOURCE_CHANGED", "所选来源已编辑、移除或不属于该作品")
            if not row[1] or row[1] != details.get("origin_account_id"):
                raise DownloadError("TELEGRAM_SOURCE_ACCOUNT_REQUIRED", "来源账号归属未知或不匹配，请选择已确认的消息来源")
            if kind is not None and (row[2] != kind or
                    (details.get("download_observation_id") is None and details.get("account_id") != row[1])):
                raise DownloadError("ACCOUNT_KIND_INVALID", "所选来源账号不支持该下载方式")
            attachments = json.loads(row[3])
            if not any(item.get("type") == "archive" and item.get("file_unique_id") == details.get("file_unique_id")
                       for item in attachments):
                raise DownloadError("ATTACHMENT_INVALID", "所选附件与保存的来源不匹配")
            if (row[4], row[5]) != (details.get("chat_id"), details.get("message_id")):
                raise DownloadError("ATTACHMENT_INVALID", "所选附件的源消息位置不匹配")
            if details.get("download_observation_id") is not None:
                identity = document_id(details)
                selected = {"observation_id": details["download_observation_id"],
                            "observation_revision": details.get("download_observation_revision"),
                            "origin_account_id": details.get("account_id"), "account_id": details.get("account_id"),
                            "chat_id": details.get("download_chat_id"), "message_id": details.get("download_message_id"),
                            "file_unique_id": details.get("download_file_unique_id"),
                            "file_id": details.get("download_file_id")}
                if identity is None or document_id(selected) != identity:
                    raise DownloadError("ATTACHMENT_INVALID", "备用来源与原始附件不是同一文档")
                self._validate_telegram_source_sync(candidate_id, selected, "TG_USER" if kind else None, connection)

    async def enqueue_exhentai_download(
        self, candidate_id: int, *, redownload: bool = False, automatic_match=None
    ) -> DownloadEnqueueResult:
        return await self._enqueue(
            candidate_id,
            PROVIDER_EXHENTAI,
            f"exhentai:{candidate_id}",
            "{}",
            redownload=redownload,
            automatic_match=automatic_match,
        )

    async def enqueue_telegraph_download(
        self, candidate_id: int, *, redownload: bool = False, automatic_match=None
    ) -> DownloadEnqueueResult:
        """Queue the preview-page fallback for a candidate.

        Reading-grade by design: the page images are 1280 px re-encodes, so
        this route is only entered once the original-quality routes are out.
        """
        return await self._enqueue(
            candidate_id,
            PROVIDER_TELEGRAPH,
            f"telegraph:{candidate_id}",
            "{}",
            redownload=redownload,
            automatic_match=automatic_match,
        )

    async def enqueue_torrent_download(
        self, candidate_id: int, *, redownload: bool = False, automatic_match=None
    ) -> DownloadEnqueueResult:
        """Queue the EH torrent route, the preferred original-quality source.

        Free where Archive Download costs GP, and not subject to the 20 MB Bot
        API limit, so this is the first choice for an oversized book.
        """
        return await self._enqueue(
            candidate_id,
            PROVIDER_EH_TORRENT,
            f"torrent:{candidate_id}",
            "{}",
            redownload=redownload,
            automatic_match=automatic_match,
        )

    async def _enqueue(
        self,
        candidate_id: int,
        provider: str,
        idempotency_key: str,
        details_json: str,
        *,
        redownload: bool = False,
        automatic_match=None,
    ) -> DownloadEnqueueResult:
        pack_requested = await self._auto_pack_enabled() if self._auto_pack_enabled is not None else None
        return await run_sync(
            self._enqueue_sync,
            candidate_id,
            provider,
            idempotency_key,
            details_json,
            redownload,
            automatic_match,
            pack_requested,
        )

    def _enqueue_sync(
        self,
        candidate_id: int,
        provider: str,
        idempotency_key: str,
        details_json: str,
        redownload: bool = False,
        automatic_match=None,
        pack_requested=None,
        connection=None,
    ) -> DownloadEnqueueResult:
        # A retired provider has no handler any more, so queueing one would park
        # a row nobody can ever claim. Refusing here is the cheap half of the
        # guard; the claim query is the expensive half.
        if provider in RETIRED_PROVIDERS:
            raise DownloadError(
                "PROVIDER_RETIRED",
                "该下载来源已停用，请改用 TG 大文件、预览页、qB 下载或 Eh 原档",
            )
        owns_connection = connection is None
        with nullcontext(connection) if connection is not None else self._database.connection() as connection:
            if owns_connection:
                connection.execute("BEGIN IMMEDIATE")
            if self._account_scope is not None and provider == PROVIDER_TELEGRAM_USER:
                self._validate_telegram_source_sync(candidate_id, json.loads(details_json),
                    None, connection)
            if connection.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
                raise DownloadError("CANDIDATE_NOT_FOUND", "Candidate does not exist")
            if automatic_match is not None:
                from app.auto_approval.commit import begin_decision
                begin_decision(self._database, connection, candidate_id, automatic_match)
            if connection.execute("SELECT 1 FROM candidate_approvals WHERE candidate_id = ?", (candidate_id,)).fetchone() is None:
                raise DownloadError("CANDIDATE_NOT_DOWNLOADABLE", "该候选没有有效审批事实，不能进入下载队列")
            slot = connection.execute(
                "SELECT legacy_job_id, provider FROM queue_tasks WHERE candidate_id = ? AND kind = 'DOWNLOAD' "
                "AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED', 'REMOVED')", (candidate_id,),
            ).fetchone()
            existing = connection.execute(
                "SELECT id, state FROM download_jobs WHERE idempotency_key = ?", (idempotency_key,),
            ).fetchone()
            if slot is not None:
                if existing is None or int(slot[0]) != int(existing[0]):
                    raise DownloadError("WORK_SLOT_OCCUPIED", "另一下载来源已占用该作品槽，请先停止原任务")
                if slot[1] != provider:
                    raise DownloadError("WORK_SLOT_OCCUPIED", "另一下载来源已占用该作品槽，请先停止原任务")
            revive = existing is not None and (
                existing[1] in {DOWNLOAD_STATE_FAILED, DOWNLOAD_STATE_CANCELLED}
                or (redownload and existing[1] == DOWNLOAD_STATE_COMPLETED)
            )
            if existing is None:
                # R109: an unattended deployment could approve faster than it
                # drained, and a queue that is a week deep is a symptom. The
                # ceiling is a stored preference so an operator can raise it;
                # zero disables it.
                admission = _read_int_setting(
                    connection,
                    SETTING_QUEUE_ADMISSION_LIMIT,
                    DEFAULT_QUEUE_ADMISSION_LIMIT,
                    MIN_QUEUE_ADMISSION_LIMIT,
                    MAX_QUEUE_ADMISSION_LIMIT,
                )
                if admission and connection.execute(
                    "SELECT count(*) FROM download_jobs WHERE state IN "
                    "('PENDING', 'DOWNLOADING', 'WAITING_TORRENT', 'STOPPING', "
                    "'CONVERSION_PENDING', 'CONVERSION_RUNNING')"
                ).fetchone()[0] >= admission:
                    raise DownloadError(
                        "QUEUE_FULL",
                        f"排队已达上限 {admission} 项，请先处理现有任务或在设置里提高上限",
                    )
                job_id = connection.execute(
                    "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state, details_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (candidate_id, idempotency_key, provider, DOWNLOAD_STATE_PENDING, details_json),
                ).lastrowid
            else:
                job_id = int(existing[0])
                if revive:
                    connection.execute(
                        "UPDATE download_jobs SET state = ?, details_json = ?, error_code = NULL, "
                        "error_message = NULL, lease_owner = NULL, lease_expires_at = NULL, retry_at = NULL, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (DOWNLOAD_STATE_PENDING, details_json, job_id),
                    )
            snapshot = task_snapshot(connection, job_id)
            connection.execute("DELETE FROM manual_download_intents WHERE candidate_id = ?", (candidate_id,))
            if pack_requested is not None and (existing is None or revive):
                if provider == PROVIDER_EH_TORRENT:
                    torrent_pack = connection.execute("SELECT value FROM archive_settings WHERE key = 'torrent_auto_pack'").fetchone()
                    pack_requested = pack_requested or bool(torrent_pack and torrent_pack[0] in {'1', 'true', 'yes'})
                connection.execute("UPDATE queue_pack_intents SET pack_requested = ? WHERE task_id = ?",
                                   (int(bool(pack_requested)), snapshot["task_id"]))
            if automatic_match is not None:
                from app.auto_approval.commit import record_decision
                record_decision(connection, candidate_id, automatic_match, [job_id])
            return DownloadEnqueueResult(job_id=job_id, created=existing is None, state=snapshot["state"],
                                         task_id=snapshot["task_id"], revision=snapshot["revision"])

    async def list_jobs_for_candidate(
        self, candidate_id: int
    ) -> tuple[DownloadJobSummary, ...]:
        return await run_sync(
            self._list_jobs_sync, candidate_id
        )

    def _list_jobs_sync(
        self, candidate_id: int
    ) -> tuple[DownloadJobSummary, ...]:
        return self._fetch_jobs(
            "WHERE candidate_id = ? ORDER BY id DESC",
            (candidate_id,),
        )

    async def list_active_pack_jobs(self) -> tuple[DownloadJobSummary, ...]:
        """In-flight conversion (packaging) jobs for the downloads dashboard."""
        return await run_sync(self._list_active_pack_jobs_sync)

    def _list_active_pack_jobs_sync(self) -> tuple[DownloadJobSummary, ...]:
        return self._fetch_jobs(
            "WHERE provider = ? AND state IN (?, ?, ?, ?, ?) "
            "ORDER BY id DESC LIMIT 50",
            (
                PROVIDER_CONVERSION,
                "CONVERSION_PENDING",
                "CONVERSION_RUNNING",
                "CONVERSION_WAITING_VOLUMES",
                "CONVERSION_WAITING_PASSWORD",
                "STOPPING",
            ),
        )

    async def list_history_jobs(
        self, limit: int = 100
    ) -> tuple[DownloadJobSummary, ...]:
        """Past, finished download tasks for the history/archive page.

        Terminal rows are never deleted from ``download_jobs``, so the archive
        is a query here rather than a separate table: every COMPLETED / FAILED
        / CANCELLED job shows up, newest first.
        """
        return await run_sync(
            self._list_history_jobs_sync, int(limit)
        )

    def _list_history_jobs_sync(self, limit: int) -> tuple[DownloadJobSummary, ...]:
        return self._fetch_jobs(
            "WHERE state IN (?, ?, ?) ORDER BY id DESC LIMIT ?",
            (
                DOWNLOAD_STATE_COMPLETED,
                DOWNLOAD_STATE_FAILED,
                DOWNLOAD_STATE_CANCELLED,
                limit,
            ),
        )

    async def list_active_jobs(self) -> tuple[DownloadJobSummary, ...]:
        return await run_sync(self._list_active_jobs_sync)

    def _list_active_jobs_sync(self) -> tuple[DownloadJobSummary, ...]:
        states = tuple(sorted(OPEN_DOWNLOAD_STATES))
        placeholders = ",".join("?" for _ in states)
        # Delivery ends the job. A seed that the external client keeps sharing
        # is the client's concern, not a row on EhBot's activity queue.
        return self._fetch_jobs(
            "WHERE state IN ("
            + placeholders
            + ") "
            "ORDER BY id DESC LIMIT 50",
            states,
        )

    async def command(self, job_id: int, action: str, *, task_id: str,
                      expected_revision: int, idempotency_key: str, **params) -> dict:
        """Apply a client command with its observed version and durable receipt."""
        return await self._queue_control.command(job_id, action, task_id=task_id,
            expected_revision=expected_revision, idempotency_key=idempotency_key, **params)

    async def get_task(self, task_id: str) -> dict:
        return await self._queue_control.get_task(task_id)

    async def retry_job(self, job_id: int) -> str:
        return await run_sync(self._retry_job_sync, job_id)

    def _retry_job_sync(self, job_id: int) -> str:
        return self._queue_control.internal_command(job_id, "retry")["state"]

    async def pause_job(self, job_id: int) -> str:
        return await run_sync(self._pause_job_sync, job_id)

    def _pause_job_sync(self, job_id: int) -> str:
        return self._queue_control.internal_command(job_id, "pause")["state"]

    async def resume_job(self, job_id: int) -> str:
        return await run_sync(self._resume_job_sync, job_id)

    def _resume_job_sync(self, job_id: int) -> str:
        return self._queue_control.internal_command(job_id, "resume")["state"]

    async def cancel_job(self, job_id: int) -> str:
        return await run_sync(self._cancel_job_sync, job_id)

    def _cancel_job_sync(self, job_id: int) -> str:
        return self._queue_control.internal_command(job_id, "cancel")["state"]

    async def set_job_priority(self, job_id: int, priority: int) -> int:
        return await run_sync(self._set_job_priority_sync, job_id, priority)

    def _set_job_priority_sync(self, job_id: int, priority: int) -> int:
        return self._queue_control.internal_command(job_id, "priority", priority=priority)["priority"]

    async def switch_source(self, job_id: int, provider: str) -> int:
        with self._database.connection() as connection:
            current = task_snapshot(connection, job_id)
        result = await self.command(
            job_id, "switch-source", provider=provider, task_id=current["task_id"],
            expected_revision=current["revision"], idempotency_key=uuid4().hex,
        )
        return result["job_id"]

    async def _preflight_switch(self, candidate_id: int, provider: str) -> None:
        validator = self._exhentai_preflight if provider == PROVIDER_EXHENTAI else self._telegraph_preflight
        if validator is None:
            raise DownloadError(f"{provider}_NOT_CONFIG", "目标来源的预检服务未配置")
        try:
            await validator(candidate_id)
        except Exception as exc:
            if hasattr(exc, "code") and hasattr(exc, "public_message"):
                raise DownloadError(exc.code, exc.public_message) from exc
            raise

    def _job_provider_state_sync(self, job_id: int) -> tuple[str | None, str | None]:
        with self._database.connection() as connection:
            row = connection.execute("SELECT provider, state FROM download_jobs WHERE id = ?", (job_id,)).fetchone()
        return (str(row[0]), str(row[1])) if row else (None, None)

    def _job_candidate_sync(self, job_id: int) -> int:
        with self._database.connection() as connection:
            row = connection.execute("SELECT candidate_id FROM download_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise DownloadError("JOB_NOT_FOUND", "Task does not exist")
        return int(row[0])

    async def queue_statistics(self) -> dict:
        """Depth, ages, throughput and open waits, in one read.

        The activity page's 队列体检 strip and `/api/v1/queue/metrics` both read
        this. Depth is counted in SQL rather than taken from
        `len(list_active_jobs())`: that query is capped at 50, which is why an
        operator could not tell fifty waiting jobs from five hundred (R107).
        """
        return await run_sync(self._queue_statistics_sync)

    def _queue_statistics_sync(self) -> dict:
        with self._database.connection() as connection:
            depth = {
                str(state): int(count)
                for state, count in connection.execute(
                    "SELECT state, count(*) FROM download_jobs GROUP BY state"
                )
            }
            oldest = connection.execute(
                "SELECT MIN(created_at) FROM download_jobs WHERE state IN (?, ?)",
                (DOWNLOAD_STATE_PENDING, CONVERSION_STATE_PENDING),
            ).fetchone()[0]
            completed, failed = connection.execute(
                "SELECT sum(state IN ('COMPLETED', 'CONVERSION_COMPLETED')), "
                "sum(state IN ('FAILED', 'CANCELLED', 'CONVERSION_FAILED')) "
                "FROM download_jobs WHERE updated_at >= datetime('now', '-1 day')"
            ).fetchone()
            waits = [
                {
                    "wait_id": row[0],
                    "task_id": row[1],
                    "kind": row[2],
                    "detail_json": row[3],
                    "created_at": row[4],
                    "job_id": row[5],
                    "state": row[6],
                }
                for row in connection.execute(
                    "SELECT w.wait_id, w.task_id, w.kind, w.detail_json, w.created_at, "
                    "j.id, j.state FROM queue_waits w "
                    "LEFT JOIN download_jobs j ON j.task_id = w.task_id "
                    "WHERE w.resolved_at IS NULL ORDER BY w.created_at"
                )
            ]
            stuck = [
                {"job_id": row[0], "state": row[1], "updated_at": row[2]}
                for row in connection.execute(
                    "SELECT id, state, updated_at FROM download_jobs "
                    "WHERE (state = ? AND updated_at < datetime('now', ?)) "
                    "   OR (state = ? AND updated_at < datetime('now', ?)) "
                    "   OR (state = ? AND updated_at < datetime('now', ?)) "
                    "ORDER BY updated_at LIMIT 20",
                    (
                        DOWNLOAD_STATE_STOPPING,
                        "-180 seconds",
                        DOWNLOAD_STATE_WAITING_TORRENT,
                        "-1 day",
                        DOWNLOAD_STATE_WAITING_CONFIRMATION,
                        "-30 days",
                    ),
                )
            ]
            steps = _step_percentiles(connection)
        now = datetime.now(timezone.utc)
        return {
            "depth": depth,
            "total": sum(depth.values()),
            "open_waits": waits,
            "steps": steps,
            "stuck": stuck,
            # Terminal rows are never deleted, so a 24-hour window is the only
            # throughput this schema can answer (R107 changes that in R110).
            "throughput_24h": {
                "completed": int(completed or 0),
                "failed": int(failed or 0),
            },
            "oldest_pending_at": oldest,
            "oldest_pending_age_seconds": _age_seconds(oldest, now),
            "db_size_bytes": _file_size(self._database.path),
        }

    def _fetch_jobs(self, where_sql: str, params) -> tuple[DownloadJobSummary, ...]:
        with self._database.connection() as connection:
            rows = connection.execute(
                "SELECT id, candidate_id, provider, state, attempt_count, "
                "error_code, error_message, "
                "(SELECT path FROM artifacts WHERE job_id = download_jobs.id "
                " AND artifact_type = 'ARCHIVE' LIMIT 1), "
                "(SELECT size_bytes FROM artifacts WHERE job_id = download_jobs.id "
                " AND artifact_type = 'ARCHIVE' LIMIT 1), "
                "(SELECT path FROM artifacts WHERE job_id = download_jobs.id "
                " AND artifact_type = 'CBZ' LIMIT 1), "
                "created_at, updated_at, details_json, priority, "
                + title_subquery("download_jobs.candidate_id")
                + ", "
                "(SELECT ex_gid FROM candidates "
                " WHERE id = download_jobs.candidate_id), task_id, "
                "(SELECT revision FROM queue_tasks WHERE task_id = download_jobs.task_id), "
                "(SELECT generation FROM queue_tasks WHERE task_id = download_jobs.task_id), "
                "(SELECT current_attempt_id FROM queue_tasks WHERE task_id = download_jobs.task_id), "
                "(SELECT action FROM queue_operations WHERE task_id = download_jobs.task_id "
                "AND status NOT IN ('COMPLETED', 'FAILED') LIMIT 1), "
                # R104: the open question, if this row is parked on one. Carried
                # with the row so the page can print both numbers without a
                # second read per job.
                "(SELECT detail_json FROM queue_waits WHERE task_id = download_jobs.task_id "
                "AND kind = 'operator_page_count' AND resolved_at IS NULL LIMIT 1) "
                "FROM download_jobs "
                + where_sql,
                params,
            ).fetchall()
        return tuple(
            DownloadJobSummary(
                job_id=int(row[0]),
                candidate_id=int(row[1]),
                provider=str(row[2]),
                state=str(row[3]),
                attempt_count=int(row[4]),
                error_code=str(row[5]) if row[5] is not None else None,
                error_message=str(row[6]) if row[6] is not None else None,
                artifact_path=str(row[7]) if row[7] is not None else None,
                artifact_size=int(row[8]) if row[8] is not None else None,
                artifact_cbz_path=(
                    str(row[9]) if row[9] is not None else None
                ),
                created_at=str(row[10]),
                updated_at=str(row[11]),
                details=self._safe_details(row[12]),
                priority=int(row[13]),
                title=str(row[14]) if row[14] is not None else None,
                ex_gid=int(row[15]) if row[15] is not None else None,
                task_id=str(row[16]), revision=int(row[17]), generation=int(row[18]),
                attempt_id=str(row[19]) if row[19] is not None else None,
                pending_operation=str(row[20]) if row[20] is not None else None,
                page_count_wait=self._safe_details(row[21]) or None,
            )
            for row in rows
        )

    @staticmethod
    def _safe_details(raw) -> dict:
        """Details are provider-written, so a bad value must not break the page."""
        try:
            parsed = json.loads(str(raw or "{}"))
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    async def start(self, *, supervisor=None) -> None:
        if self._worker_task is not None:
            return
        # Before the worker takes anything new, give back what a previous
        # process was holding when it died. See `reclaim_expired_leases`.
        await self.reclaim_expired_leases()
        # R111: a supervisor takes ownership when one is supplied; otherwise the
        # service keeps spawning its own tasks, which is what every test does.
        if supervisor is not None:
            self._worker_task = supervisor.spawn("download-worker", self._run_worker)
            self._operation_task = supervisor.spawn(
                "queue-operations", self._run_operations
            )
            return
        self._worker_task = asyncio.create_task(
            self._run_worker(), name="download-worker"
        )
        self._operation_task = asyncio.create_task(self._run_operations(), name="queue-operations")

    async def reclaim_expired_leases(self) -> int:
        """Recover bounded orphan claims without stealing actual executions.

        Production holds the database's OS lock and tracks actual attempts.
        Previous sessions are dead, while a current dispatch lease protects the
        gap before task startup. Standalone callers retain the expiry fallback.
        Candidate approval and immutable attempt history survive interruption;
        interrupted torrent attempts requeue locally while the external client
        keeps its seed.
        """
        reclaimed = await run_sync(self._reclaim_expired_leases_sync)
        if reclaimed:
            # Warning, not info: this only happens after an unclean stop, and
            # it is the one line that explains why a job's attempt count grew
            # without a failure being recorded against it.
            logging.getLogger(__name__).warning(
                "download_leases_reclaimed jobs=%d",
                reclaimed,
                extra={"error_code": "DOWNLOAD_LEASE_RECLAIMED"},
            )
        return reclaimed

    def _reclaim_expired_leases_sync(self) -> int:
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT id, candidate_id FROM download_jobs "
                "WHERE state = ? AND (? = 1 OR (lease_expires_at IS NOT NULL "
                "AND lease_expires_at < datetime('now'))) "
                "ORDER BY (id <= ?), id LIMIT 100",
                (DOWNLOAD_STATE_DOWNLOADING, int(getattr(self._database, 'worker_session', None) is not None),
                 getattr(self, '_reclaim_cursor', 0)),
            ).fetchall()
            if rows:
                self._reclaim_cursor = rows[-1][0]
            reclaimed = 0
            for job_id, candidate_id in rows:
                current = task_snapshot(connection, job_id)
                session = getattr(self._database, 'worker_session', None)
                if session is not None and not session.reclaimable(connection, job_id, current['attempt_id']):
                    continue
                connection.execute("UPDATE queue_attempts SET status = 'INTERRUPTED', error_code = 'WORKER_SESSION_LOST', "
                    "finished_at = CURRENT_TIMESTAMP WHERE attempt_id = ? AND finished_at IS NULL", (current['attempt_id'],))
                reclaimed += 1
                exhausted = record_interruption(connection, job_id)
                connection.execute("DELETE FROM queue_remote_resources WHERE task_id = ?", (current["task_id"],))
                # R108: an interrupted job waits before it is handed out again.
                # Without this a job that kills its execution on every claim was
                # retried once a second until the recovery budget ran out; the
                # budget is still three, but the three are now spread over
                # minutes rather than seconds.
                backoff = None if exhausted else _reclaim_backoff(connection, job_id)
                connection.execute(
                    "UPDATE download_jobs SET state = ?, lease_owner = NULL, "
                    "lease_expires_at = NULL, "
                    "retry_at = CASE WHEN ? IS NULL THEN NULL ELSE datetime('now', ?) END, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (
                        DOWNLOAD_STATE_FAILED if exhausted else DOWNLOAD_STATE_PENDING,
                        backoff,
                        backoff,
                        int(job_id),
                    ),
                )
                # Guarded by status so a candidate an operator has since moved
                # on -- rejected it, or approved another source -- is not
                # dragged back by a job row nobody is waiting for.
                connection.execute(
                    "UPDATE candidates SET status = 'APPROVED', "
                    "filter_reason = '', updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND status = 'PROCESSING'",
                    (int(candidate_id),),
                )
                if exhausted:
                    connection.execute("UPDATE download_jobs SET error_code = 'WORKER_RECOVERY_EXHAUSTED', "
                        "error_message = '任务多次执行中断，请核对原因后手动重试' WHERE id = ?", (job_id,))
                    connection.execute("UPDATE candidates SET status = 'FAILED' WHERE id = ? AND status = 'APPROVED'", (candidate_id,))
        return reclaimed

    async def stop(self) -> None:
        tasks = [task for task in (self._worker_task, self._operation_task) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # R109: deliveries run as separate tasks now, so cancelling the loop no
        # longer reaches them. An orphaned delivery keeps its session marked
        # active, and `WorkerSession.stop()` then refuses to close with
        # WORKER_EXECUTIONS_STILL_RUNNING -- which is exactly what a real
        # shutdown would hit.
        in_flight = [task for task in self._active_attempts.values() if not task.done()]
        for task in in_flight:
            task.cancel()
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        self._active_attempts.clear()
        self._worker_task = None
        self._operation_task = None

    async def stop_attempt(self, task_id: str) -> None:
        """Cancel only the named execution and wait for its actual cleanup."""
        task = self._active_attempts.get(task_id)
        if task is None:
            return
        if not task.done() and not task.cancelling():
            task.cancel()
        await asyncio.shield(asyncio.gather(task, return_exceptions=True))

    async def release_job(self, job_id: int, *, operator: str) -> dict:
        """Force a stuck stop to end (R108), at the operator's request."""
        return await run_sync(self._queue_control.release, job_id, operator=operator)

    async def process_operations(self) -> int:
        """Execute durable stop intentions; unconfirmed resources keep their slot."""
        completed = 0
        # R108: a stop that outlived its deadline is recorded as abandoned before
        # anything else runs, so a wedged execution stops looking like progress.
        expired = await run_sync(self._queue_control.expire_overdue_operations)
        for entry in expired:
            logging.getLogger(__name__).warning(
                "queue_operation_expired operation=%s action=%s job=%s",
                entry["operation_id"],
                entry["action"],
                entry["job_id"],
                extra={"error_code": "STOP_UNCONFIRMED"},
            )
            self._announce(entry["job_id"], entry["candidate_id"])
        async with self._operation_lock:
            for operation in await run_sync(self._queue_control.pending_operations):
                try:
                    if operation["action"] == "replace-account":
                        # A failed request may still be leaving its account scope.
                        # Let that exit naturally; repeated cancel must not cut
                        # through the cleanup we are waiting to confirm.
                        if json.loads(operation["params_json"]).get("stop_requested"):
                            await self.stop_attempt(operation["task_id"])
                        else:
                            active = self._active_attempts.get(operation["task_id"])
                            if active is not None:
                                await asyncio.shield(asyncio.gather(active, return_exceptions=True))
                        replacement = await self._prepare_account_replacement(operation)
                        await run_sync(self._finish_account_replacement_sync, operation, replacement)
                        completed += 1
                        self._announce(operation["legacy_job_id"], operation["candidate_id"])
                        continue
                    if operation["provider"] == PROVIDER_CONVERSION:
                        if self._stop_pack is None:
                            raise DownloadError("PACK_STOP_UNAVAILABLE", "打包停止服务尚未接通")
                        await self._stop_pack(operation["task_id"])
                    else:
                        await self.stop_attempt(operation["task_id"])
                    await run_sync(self._queue_control.finish_operation, operation)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await run_sync(self._queue_control.operation_error, operation["operation_id"],
                                   str(getattr(exc, "code", "STOP_NOT_CONFIRMED")))
                    continue
                completed += 1
                self._announce(operation["legacy_job_id"], operation["candidate_id"])
            if self._cleanup_removals is not None:
                await self._cleanup_removals()
            if self._sync_metadata is not None:
                await self._sync_metadata()
            from app.candidates.references import process_reference_changes
            for result in await run_sync(process_reference_changes, self._database):
                self._announce(None, result['result_candidate_id'] or result['candidate_id'])
                if result['result_candidate_id'] and result['result_candidate_id'] != result['candidate_id']:
                    self._announce(None, result['candidate_id'])
            from app.candidates.changes import process_observation_changes
            for candidate_id in await run_sync(process_observation_changes, self._database):
                self._announce(None, candidate_id)
        return completed

    async def _prepare_account_replacement(self, operation: dict) -> dict | None:
        """Resolve one saved finite account pool after the failed attempt exits."""
        details = {key: value for key, value in self._safe_details(operation["resource_json"]).items()
                   if not key.startswith("download_")}
        params = json.loads(operation["params_json"])
        if operation["provider"] in {PROVIDER_EXHENTAI, PROVIDER_EH_TORRENT}:
            try:
                return await self._exhentai_source(operation["candidate_id"], operation["task_id"],
                    {**details, "account_pool": params["account_pool"],
                     "attempted_accounts": params["attempted_accounts"]},
                    capability="ARCHIVE" if operation["provider"] == PROVIDER_EXHENTAI else "TORRENT")
            except (ExHentaiDownloadError, ProviderConnectionError) as exc:
                return {"replacement_error": {"code": exc.code, "message": exc.public_message}}
        # The only remaining Telegram route is MTProto; the Bot API route is retired
        # (R103), so there is no second resolver to choose between.
        resolver = self._telegram_user_source
        try:
            origin = {**details, "account_id": details.get("origin_account_id")}
            await run_sync(self._validate_telegram_source_sync, operation["candidate_id"], origin, None)
            selected = await resolver(
                {**details, "account_id": details.get("origin_account_id"),
                 "account_kind": details.get("origin_account_kind")},
                eligible_account_ids=params["account_pool"], excluded_account_ids=params["attempted_accounts"],
            )
        except (ProviderConnectionError, DownloadError):
            return None
        return {**details, **selected, "account_pool": params["account_pool"],
                "attempted_accounts": params["attempted_accounts"]}

    def _finish_account_replacement_sync(self, operation: dict, details: dict | None) -> None:
        """Recheck source and selected account in the same transaction as resume."""
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if details is not None and "replacement_error" in details:
                error = details["replacement_error"]
                connection.execute("UPDATE download_jobs SET error_code = ?, error_message = ? WHERE id = ?",
                                   (error["code"], error["message"], operation["legacy_job_id"]))
                details = None
            is_eh = operation["provider"] in {PROVIDER_EXHENTAI, PROVIDER_EH_TORRENT}
            if details is not None and not is_eh:
                try:
                    self._validate_telegram_source_sync(operation["candidate_id"], details, None, connection)
                except DownloadError:
                    details = None
            if details is not None and connection.execute(
                "SELECT 1 FROM external_accounts WHERE account_id = ? AND kind = ? AND enabled = 1 "
                "AND deleted_at IS NULL AND stop_operation_id IS NULL "
                "AND verified_credential_revision = credential_revision",
                (details["account_id"], "EH" if is_eh else "TG_USER"),
            ).fetchone() is None:
                raise DownloadError("ACCOUNT_UNAVAILABLE", "备用账号在预检期间已改变")
            if details is not None and is_eh and connection.execute(
                "SELECT credential_revision FROM external_accounts WHERE account_id = ?", (details["account_id"],),
            ).fetchone()[0] != details["credential_revision"]:
                raise DownloadError("ACCOUNT_UNAVAILABLE", "EH 备用凭据版本已改变")
            self._queue_control.finish_operation(operation, replacement_details=details, connection=connection)

    async def _run_operations(self) -> None:
        while True:
            try:
                if getattr(self._database, 'worker_session', None) is not None and time.monotonic() - self._last_reconcile >= 15:
                    self._last_reconcile = time.monotonic()
                    await self.reclaim_expired_leases()
                    if self._reclaim_pack is not None:
                        try:
                            await self._reclaim_pack()
                        except Exception:
                            logging.getLogger(__name__).exception('pack_reconcile_error')
                await self.process_operations()
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.getLogger(__name__).exception("queue_operation_error")
            await asyncio.sleep(1.0)

    async def _run_worker(self) -> None:
        """Claim and run up to `download_concurrency` deliveries at once (R109).

        The previous loop awaited each delivery before claiming the next one, so
        one slow transfer held the whole queue -- the same restriction
        `local_available` enforced from the other side. Task 2 is still claimed
        only after task 1 is DOWNLOADING, so the limit holds without a lock.
        """
        active: dict[str, asyncio.Task] = {}
        while True:
            try:
                for task_id in [tid for tid, task in active.items() if task.done()]:
                    task = active.pop(task_id)
                    self._active_attempts.pop(task_id, None)
                    # `_execute_attempt` swallows its own provider errors; a
                    # raise here is the worker boundary itself.
                    if not task.cancelled() and task.exception() is not None:
                        logging.getLogger(__name__).error(
                            "download_worker_task_error",
                            extra={"error_code": "DOWNLOAD_WORKER_ERROR"},
                            exc_info=task.exception(),
                        )
                limit = await run_sync(self._download_concurrency)
                while len(active) < limit:
                    job = await run_sync(self._claim_pending_job_sync)
                    if job is None:
                        break
                    task = asyncio.create_task(
                        self._execute_attempt(job),
                        name=f"download-{job['attempt_id']}",
                    )
                    active[job["task_id"]] = task
                    self._active_attempts[job["task_id"]] = task
                if not active:
                    await asyncio.sleep(1.0)
                else:
                    await asyncio.wait(
                        list(active.values()),
                        timeout=1.0,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
            except asyncio.CancelledError:
                # The loop can also be cancelled directly (a test, or a
                # supervisor shutting down); its children must go with it for
                # the same reason `stop()` cancels them.
                for task in active.values():
                    if not task.done():
                        task.cancel()
                if active:
                    await asyncio.gather(*active.values(), return_exceptions=True)
                active.clear()
                self._active_attempts.clear()
                raise
            except Exception:  # noqa: BLE001 - defensive worker loop
                logging.getLogger(__name__).exception(
                    "download_worker_error",
                    extra={"error_code": "DOWNLOAD_WORKER_ERROR"},
                )
                await asyncio.sleep(1.0)

    def _download_concurrency(self) -> int:
        with self._database.connection() as connection:
            return _read_int_setting(
                connection,
                SETTING_DOWNLOAD_CONCURRENCY,
                DEFAULT_DOWNLOAD_CONCURRENCY,
                MIN_DOWNLOAD_CONCURRENCY,
                MAX_DOWNLOAD_CONCURRENCY,
            )

    async def _process_one(self) -> bool:
        if self._manual_enqueue is not None:
            def pending_manual():
                with self._database.connection() as connection:
                    return [row[0] for row in connection.execute("SELECT candidate_id FROM manual_download_intents "
                        "WHERE retry_at IS NULL OR retry_at <= CURRENT_TIMESTAMP ORDER BY attempts, candidate_id LIMIT 10")]
            for candidate_id in await run_sync(pending_manual):
                await self._manual_enqueue(candidate_id)
        job = await run_sync(self._claim_pending_job_sync)
        if job is None:
            return False
        task = asyncio.create_task(self._execute_attempt(job), name=f"download-{job['attempt_id']}")
        self._active_attempts[job["task_id"]] = task
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                if not task.done() and not task.cancelling():
                    task.cancel()
                # Shutdown can race an operator/account stop. Do not inject a
                # second cancellation into producer cleanup or drop its handle
                # while a later shutdown cancellation interrupts this waiter.
                while not task.done():
                    try:
                        await asyncio.shield(task)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not task.cancelled():
                    task.exception()
                raise
            # A stop operation cancelled the child, not the worker itself.
            return True
        finally:
            self._active_attempts.pop(job["task_id"], None)

    async def _execute_attempt(self, job: dict) -> bool:
        with execution_scope(self._database.path, job) as execution, track_execution(self._database, job):
            # R108: one step row per actual transfer, so a duration is a
            # subtraction rather than an inference from two log lines. The step
            # closes with the job's own final state, which is what makes
            # 「这一步花了多久、停在哪」 answerable from the database.
            step_id = await run_sync(self._start_step_sync, job, "transfer")
            try:
                await run_sync(self._check_execution_sync, execution)
                return await self._process_claimed_job(job)
            except sqlite3.IntegrityError as exc:
                if str(exc) not in STALE_EXECUTION_ERRORS:
                    raise
                return True
            finally:
                try:
                    await run_sync(self._finish_step_sync, step_id, job["job_id"])
                except sqlite3.IntegrityError:
                    # The execution was revoked while this delivery ran, so the
                    # step's own write is rejected by the same guard that
                    # rejected the delivery. Bookkeeping must not become a
                    # worker crash; the step keeps its start time and the job
                    # row already says what happened.
                    pass

    def _start_step_sync(self, job: dict, step: str) -> str:
        step_id = uuid4().hex
        with self._database.connection() as connection:
            connection.execute(
                "INSERT INTO queue_steps(step_id, task_id, attempt_id, step, status) "
                "VALUES(?, ?, ?, ?, 'RUNNING')",
                (step_id, job["task_id"], job.get("attempt_id"), step),
            )
        return step_id

    def _finish_step_sync(self, step_id: str, job_id: int) -> None:
        with self._database.connection() as connection:
            connection.execute(
                "UPDATE queue_steps SET status = COALESCE((SELECT state FROM download_jobs "
                "WHERE id = ?), 'UNKNOWN'), finished_at = CURRENT_TIMESTAMP "
                "WHERE step_id = ? AND finished_at IS NULL",
                (job_id, step_id),
            )

    def _check_execution_sync(self, execution) -> None:
        with self._database.connection() as connection:
            execution.check(connection)

    async def _process_claimed_job(self, job: dict) -> bool:
        self._announce(job["job_id"], job["candidate_id"])
        # One claimed / one finished record per job, logged here because this is
        # the single point every delivery passes through -- the same reason
        # `_announce` lives here. Without the pair, 「why is this book not
        # downloaded」 had to be answered from the queue's current state alone,
        # which says nothing about how long the attempt took or how many there
        # have been.
        logger = logging.getLogger(__name__)
        job_context = {
            "job_id": job["job_id"],
            "candidate_id": job["candidate_id"],
            "provider": job["provider"],
            "attempt": job.get("attempt_count"),
        }
        logger.info("download_job_claimed", extra=job_context)
        started = time.monotonic()
        try:
            # `_handle_job` returns the untranslated cause behind a translated
            # refusal, or None. The terminal line below is the one place a
            # finished job is reported, so the cause has to travel back here
            # rather than be logged from the provider branch.
            detail = await self._handle_job(job)
        except asyncio.CancelledError:
            raise
        except sqlite3.IntegrityError as exc:
            if str(exc) not in STALE_EXECUTION_ERRORS:
                raise
            # A revoked legacy execution may still return before P3 physically
            # stops it. Reject its commit while keeping the scheduler alive.
            logger.info("download_attempt_commit_rejected", extra=job_context)
            return True
        except Exception as exc:  # noqa: BLE001
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                "DOWNLOAD_WORKER_EXCEPTION",
                str(exc),
            )
            # `exception` rather than `error`: this is the branch that means a
            # provider raised something nobody mapped to an error code, so the
            # traceback is the only thing that identifies it.
            logger.exception(
                "download_job_exception",
                extra={
                    **job_context,
                    "error_code": "DOWNLOAD_WORKER_EXCEPTION",
                    "duration_ms": int((time.monotonic() - started) * 1000),
                },
            )
        else:
            # Same shape as the conversion worker: `_handle_job` returns
            # normally whether it completed, parked (WAITING_TORRENT), was
            # cancelled, or failed, and only the row tells the difference.
            # Read it back so a download failure is not reported as
            # `download_job_finished`.
            final_state, error_code, error_message = await run_sync(
                self._read_final_state_sync, job["job_id"]
            )
            duration_ms = int((time.monotonic() - started) * 1000)
            base = {**job_context, "duration_ms": duration_ms}
            if final_state == DOWNLOAD_STATE_COMPLETED:
                logger.info("download_job_completed", extra=base)
            elif final_state == DOWNLOAD_STATE_WAITING_TORRENT:
                logger.info(
                    "download_job_waiting_torrent",
                    extra={**base, "status": final_state},
                )
            elif final_state == DOWNLOAD_STATE_CANCELLED:
                logger.info(
                    "download_job_cancelled",
                    extra={**base, "status": final_state},
                )
            else:
                logger.warning(
                    "download_job_failed",
                    extra={
                        **base,
                        "status": final_state,
                        "error_code": error_code,
                        "error_message": error_message,
                        "error_detail": detail,
                    },
                )
        # Announced here rather than at each of the dozen places that write a
        # terminal state: every delivery leaves the worker through this point,
        # so one call cannot miss a transition the way a per-branch hook would.
        self._announce(job["job_id"], job["candidate_id"])
        return True

    def _announce(self, job_id: int, candidate_id: int) -> None:
        """Tell the interface a job moved, if anything is listening.

        Never allowed to disturb the worker: notification is a convenience, and
        a subscriber problem must not fail or delay a download that already
        succeeded.
        """
        if self._notify is None:
            return
        try:
            self._notify(job_id=job_id, candidate_id=candidate_id)
        except Exception:  # noqa: BLE001 - notification is best-effort
            logging.getLogger(__name__).warning(
                "download_notify_failed",
                extra={"error_code": "DOWNLOAD_NOTIFY_FAILED"},
            )

    def _claim_pending_job_sync(self) -> dict | None:
        """Take the next queued job, lowest `priority` value first.

        `priority` before `id` rather than instead of it: within one priority
        the queue stays FIFO, so raising one job's priority reorders that job
        and nothing else. The default is 100, which leaves room to promote
        (lower) and demote (higher) without renumbering the queue.
        """
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not local_available(self._database, connection, 'DOWNLOAD',
                                   limit=_read_int_setting(
                                       connection,
                                       SETTING_DOWNLOAD_CONCURRENCY,
                                       DEFAULT_DOWNLOAD_CONCURRENCY,
                                       MIN_DOWNLOAD_CONCURRENCY,
                                       MAX_DOWNLOAD_CONCURRENCY,
                                   )):
                return None
            remote_slot = remote_available(connection)
            row = connection.execute(
                "SELECT j.id, j.candidate_id, j.provider, j.idempotency_key, "
                "j.details_json, j.attempt_count FROM download_jobs j "
                "LEFT JOIN queue_fairness f ON f.provider = j.provider "
                "WHERE j.state = ? AND j.provider IN ("
                + ",".join("?" for _ in SUPPORTED_PROVIDERS)
                + ") AND (? = 1 OR j.provider <> 'EH_TORRENT') "
                "AND j.candidate_id NOT IN (SELECT candidate_id FROM queue_blocked_candidates) "
                # R108: a job requeued after a crash waits out its backoff. The
                # column was written as NULL everywhere before, so this clause
                # changes nothing for a job nothing has interrupted.
                "AND (j.retry_at IS NULL OR j.retry_at <= CURRENT_TIMESTAMP) "
                # R112: priority first, then the provider served longest ago, then
                # id. Equal-priority work therefore alternates between providers
                # instead of draining one source's backlog before touching another,
                # and an urgent priority still outranks fairness.
                "ORDER BY j.priority, COALESCE(f.served_seq, 0), j.id LIMIT 1",
                (DOWNLOAD_STATE_PENDING, *SUPPORTED_PROVIDERS, int(remote_slot)),
            ).fetchone()
            if row is None:
                return None
            # R112: bump this provider's sequence so the next same-priority claim
            # goes to whoever was served longest ago. Read inside the claim's
            # IMMEDIATE transaction, so two workers cannot hand out the same turn.
            next_seq = connection.execute(
                "SELECT COALESCE(MAX(served_seq), 0) + 1 FROM queue_fairness"
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO queue_fairness(provider, served_seq) VALUES (?, ?) "
                "ON CONFLICT(provider) DO UPDATE SET served_seq = excluded.served_seq",
                (row[2], next_seq),
            )
            connection.execute(
                "UPDATE download_jobs SET state = ?, "
                "lease_owner = 'worker', "
                "lease_expires_at = datetime('now', '+5 minutes'), "
                "attempt_count = attempt_count + 1, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (DOWNLOAD_STATE_DOWNLOADING, int(row[0])),
            )
            connection.execute(
                "UPDATE candidates SET status = 'PROCESSING', "
                "filter_reason = '', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (int(row[1]),),
            )
            snapshot = bind_claim(self._database, connection, int(row[0]), task_snapshot(connection, int(row[0])))
            return {
                **snapshot,
                "job_id": int(row[0]),
                "candidate_id": int(row[1]),
                "provider": str(row[2]),
                "idempotency_key": str(row[3]),
                "details_json": str(row[4] or "{}"),
                "attempt_count": int(row[5]) + 1,
            }

    async def _handle_job(self, job: dict) -> str | None:
        """Hold the selected account version through requests and final writes."""
        if self._account_scope is None:
            return await self._handle_job_unscoped(job)
        kinds = {PROVIDER_TELEGRAM_USER: "TG_USER",
                 PROVIDER_EXHENTAI: "EH", PROVIDER_EH_TORRENT: "EH"}
        kind = kinds.get(job["provider"])
        if kind is None:
            return await self._handle_job_unscoped(job)
        try:
            details = self._safe_details(job["details_json"])
            scope_params = {"required": job["provider"] != PROVIDER_EH_TORRENT}
            if self._exhentai_source is not None and job["provider"] in {PROVIDER_EXHENTAI, PROVIDER_EH_TORRENT}:
                if not details.get("account_id"):
                    details = await self._exhentai_source(job["candidate_id"], job["task_id"], details,
                        capability="ARCHIVE" if job["provider"] == PROVIDER_EXHENTAI else "TORRENT")
                if not details and job["provider"] == PROVIDER_EH_TORRENT:
                    return await self._handle_job_unscoped(job)
                scope_params["account_id"] = details.get("account_id")
            if job["provider"] == PROVIDER_TELEGRAM_USER:
                await run_sync(self._validate_telegram_source_sync, job["candidate_id"], details, None)
                if not details.get("account_id"):
                    raise DownloadError("TELEGRAM_SOURCE_ACCOUNT_REQUIRED", "任务没有确定的下载账号，请重新选择来源")
                scope_params["account_id"] = details["account_id"]
            # Magnets may not need an EH account; .torrent fetch still rejects
            # missing credentials through its existing named provider error.
            async with self._account_scope(kind, **scope_params) as context:
                if self._exhentai_source is not None and job["provider"] in {PROVIDER_EXHENTAI, PROVIDER_EH_TORRENT} and details.get("account_id"):
                    if context.credential_revision != details["credential_revision"]:
                        raise DownloadError("ACCOUNT_UNAVAILABLE", "本轮 EH 凭据版本已改变")
                    await run_sync(self._save_account_selection_sync, job, details)
                return await self._handle_job_unscoped(job)
        except (ProviderConnectionError, DownloadError, ExHentaiDownloadError) as exc:
            await run_sync(self._mark_job_failed_sync, job["job_id"], exc.code, exc.public_message)
            return None

    def _save_account_selection_sync(self, job, details):
        """Attach the exact account/pool to this live attempt before provider I/O."""
        raw = json.dumps(details, separators=(",", ":"))
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("UPDATE download_jobs SET details_json = ? WHERE id = ?", (raw, job["job_id"]))
            connection.execute("UPDATE queue_attempts SET details_json = ? WHERE attempt_id = ? AND finished_at IS NULL",
                               (raw, job["attempt_id"]))
        job["details_json"] = raw

    async def _handle_job_unscoped(self, job: dict) -> str | None:
        """Run one delivery, returning the untranslated cause of a refusal.

        The interface must never see a provider's own words, but the log has to:
        a translated refusal whose code is a catch-all -- `TELEGRAM_USER_FAILED`
        is the one an operator has hit -- says nothing about what actually went
        wrong. The `raise ... from exc` chain still holds it, so it is handed
        back to the single terminal log line. Providers whose exception is
        already their message return nothing.
        """
        if job["provider"] == PROVIDER_EH_TORRENT:
            await self._push_torrent_job(job)
            return None
        if job["provider"] == PROVIDER_EXHENTAI:
            await self._run_delegated_provider(
                job,
                self._exhentai_download,
                missing_code="EXHENTAI_NOT_CONFIG",
                missing_message="ExHentai 下载服务未配置",
                default_error="EXHENTAI_DOWNLOAD_FAILED",
            )
            return None
        if job["provider"] == PROVIDER_TELEGRAPH:
            await self._run_telegraph_job(job)
            return None
        if job["provider"] == PROVIDER_TELEGRAM_USER:
            return await self._run_telegram_user_job(job)
        # The Bot API route was removed in R103, so a `TELEGRAM` row can only be
        # historical -- and those are CANCELLED by migration 042. Anything else
        # here is a provider this build does not know, which is a failure rather
        # than a crash.
        await run_sync(
            self._mark_job_failed_sync,
            job["job_id"],
            "PROVIDER_UNSUPPORTED",
            f"Provider {job['provider']!r} is not supported",
        )
        return None

    async def _run_telegraph_job(self, job: dict) -> None:
        """Fetch the preview page, parking it when the counts disagree.

        R104 turned a page-count mismatch from a failure into a question: the
        job stops in `WAITING_CONFIRMATION` with a `queue_waits` row holding the
        two numbers, and resumes only after a person answers. A confirmed attempt
        carries `page_count_override` in its details and skips the check once.
        """
        if self._telegraph_download is None:
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                "TELEGRAPH_NOT_CONFIG",
                "预览页下载服务未配置",
            )
            return
        details = self._safe_details(job["details_json"])
        try:
            await self._telegraph_download(
                job["candidate_id"],
                allow_page_count_mismatch=bool(details.get("page_count_override")),
            )
        except TelegraphPageCountMismatch as exc:
            if exc.can_confirm:
                await run_sync(
                    self._park_for_page_confirmation,
                    job["job_id"],
                    exc.found,
                    exc.expected,
                )
                return
            await run_sync(
                self._mark_job_failed_sync, job["job_id"], exc.code, exc.public_message
            )
            return
        except Exception as exc:  # noqa: BLE001 - provider boundary
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                str(getattr(exc, "code", "TELEGRAPH_PAGE_UNREACHABLE")),
                str(getattr(exc, "public_message", exc)),
            )
            return
        await run_sync(self._mark_job_completed_sync, job["job_id"])
        await self._maybe_auto_pack(job["candidate_id"])

    def _park_for_page_confirmation(
        self, job_id: int, found: int, expected: int
    ) -> None:
        """Stop the job on a question and record what the question is about.

        The attempt is closed and its lease released: nothing is running while a
        person decides, so an expired-lease sweep must not reclaim it as an
        interrupted transfer. `queue_tasks.revision` is bumped so a stale page
        cannot confirm on top of a newer state.
        """
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT task_id, candidate_id FROM download_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return
            task_id, candidate_id = row
            connection.execute(
                "INSERT INTO queue_waits(wait_id, task_id, kind, detail_json) "
                "VALUES(?, ?, 'operator_page_count', ?)",
                (
                    uuid4().hex,
                    task_id,
                    json.dumps(
                        {"found": int(found), "expected": int(expected)},
                        separators=(",", ":"),
                    ),
                ),
            )
            connection.execute(
                "UPDATE queue_attempts SET status = ?, finished_at = CURRENT_TIMESTAMP "
                "WHERE task_id = ? AND finished_at IS NULL",
                (DOWNLOAD_STATE_WAITING_CONFIRMATION, task_id),
            )
            connection.execute(
                "UPDATE download_jobs SET state = ?, lease_owner = NULL, "
                "lease_expires_at = NULL, retry_at = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (DOWNLOAD_STATE_WAITING_CONFIRMATION, job_id),
            )
            connection.execute(
                "UPDATE queue_tasks SET revision = revision + 1 WHERE task_id = ?",
                (task_id,),
            )
        logging.getLogger(__name__).info(
            "download_page_count_mismatch job=%d found=%d expected=%d",
            job_id,
            found,
            expected,
            extra={"error_code": "DOWNLOAD_PAGE_COUNT_MISMATCH"},
        )
        self._announce(job_id, candidate_id)

    async def _run_telegram_user_job(self, job: dict) -> str | None:
        """Fetch an attachment with the operator's own Telegram account.

        Resolve, download, record, complete -- differing from the retired Bot
        branch only in what does the fetching and in the ceiling it is subject
        to. It stays its own method because the two shared no error vocabulary:
        a bot failure was about a token and a 20 MB limit, a user failure is
        about a session and a message that may have been deleted.
        """
        try:
            details = json.loads(job["details_json"])
            chat_id = int(details.get("download_chat_id", details["chat_id"]))
            message_id = int(details.get("download_message_id", details["message_id"]))
            file_name = str(
                details.get("file_name") or f"message-{message_id}.bin"
            )
        except (KeyError, TypeError, ValueError):
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                "ATTACHMENT_INVALID",
                "任务缺少源消息位置，无法用用户账户下载",
            )
            return None
        client = None
        if self._telegram_user_client is not None:
            client = await self._telegram_user_client()
        if client is None:
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                "TELEGRAM_USER_NOT_CONFIG",
                "尚未登录 Telegram 用户账户，无法下载大文件",
            )
            return None
        work_path = await self._effective_work_path()
        destination = (
            work_path / "downloads" / f"job-{job['job_id']}-{Path(file_name).name}"
        )
        destination = attempt_path(destination)
        try:
            media_params = {}
            expected = details.get("download_file_unique_id")
            if (not expected and details.get("origin_account_kind") == "TG_USER"
                    and details.get("account_id") == details.get("origin_account_id")):
                expected = details.get("file_unique_id")
            if expected and str(expected).startswith("mtproto:"):
                media_params["expected_file_unique_id"] = expected
            size = await client.download_message_media(
                chat_id, message_id, destination, **media_params
            )
        except ProviderConnectionError as exc:
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                exc.code,
                exc.public_message,
            )
            return refusal_detail(exc)
        await run_sync(
            self._record_artifact_sync,
            job["job_id"],
            destination,
            size,
            str(details.get("file_unique_id") or f"{chat_id}:{message_id}"),
        )
        await run_sync(self._mark_job_completed_sync, job["job_id"])
        await self._maybe_auto_pack(job["candidate_id"])
        return None

    async def _push_torrent_job(self, job: dict) -> None:
        """Hand the torrent to the client and park the job on peers.

        This provider is the one that cannot finish inside a worker turn: the
        transfer belongs to qBittorrent. Parking in `WAITING_TORRENT` releases
        the concurrency slot so a long, seederless torrent does not block the
        queue, and `TorrentService`'s poller advances it from there.
        """
        if self._torrent_push is None:
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                "TORRENT_CLIENT_NOT_CONFIG",
                "\u79cd\u5b50\u4e0b\u8f7d\u670d\u52a1\u672a\u914d\u7f6e",
            )
            return
        try:
            details = await self._torrent_push(job["candidate_id"])
        except Exception as exc:  # noqa: BLE001 - provider boundary
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                str(getattr(exc, "code", "TORRENT_PUSH_REJECTED")),
                str(getattr(exc, "public_message", exc)),
            )
            return
        await run_sync(
            self._park_job_sync, job["job_id"], details or {}
        )

    def _park_job_sync(self, job_id: int, details: dict) -> None:
        """Move a pushed job to WAITING_TORRENT, merging the push details.

        The existing details are merged rather than replaced so a retry keeps
        whatever the previous attempt learned, and the infohash is what the
        poller re-attaches by after a restart.
        """
        with self._database.connection() as connection:
            row = connection.execute(
                "SELECT details_json FROM download_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            merged: dict = {}
            if row is not None:
                try:
                    existing = json.loads(str(row[0] or "{}"))
                except ValueError:
                    existing = {}
                if isinstance(existing, dict):
                    merged.update(existing)
            merged.update(details)
            connection.execute(
                "UPDATE download_jobs SET state = ?, details_json = ?, "
                "error_code = NULL, error_message = NULL, "
                "lease_owner = NULL, lease_expires_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (
                    DOWNLOAD_STATE_WAITING_TORRENT,
                    json.dumps(
                        merged, separators=(",", ":"), ensure_ascii=False
                    ),
                    job_id,
                ),
            )

    async def _run_delegated_provider(
        self,
        job: dict,
        handler,
        *,
        missing_code: str,
        missing_message: str,
        default_error: str,
    ) -> None:
        """Run a provider that owns its own transfer and artifact registration.

        ExHentai and Telegraph both register the finished archive themselves,
        so the worker only has to record the outcome. The error code is lifted
        off the exception because every provider error carries `code` and
        `public_message`; anything else falls back to the provider default.
        """
        if handler is None:
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                missing_code,
                missing_message,
            )
            return
        try:
            await handler(job["candidate_id"])
        except Exception as exc:  # noqa: BLE001 - provider boundary
            await run_sync(
                self._mark_job_failed_sync,
                job["job_id"],
                str(getattr(exc, "code", default_error)),
                str(getattr(exc, "public_message", exc)),
            )
            return
        await run_sync(
            self._mark_job_completed_sync, job["job_id"]
        )
        await self._maybe_auto_pack(job["candidate_id"])

    async def _maybe_auto_pack(self, candidate_id: int) -> None:
        """Hand a finished download to the conversion queue, if one is wired.

        A failure here is logged rather than raised, matching the torrent
        route's contract: the download itself succeeded and its artifact is
        registered, so a packing hiccup must not turn into a failed download or
        hide the archive the operator can still convert by hand.
        """
        if self._auto_pack is None:
            return
        def requested():
            with self._database.connection() as connection:
                return connection.execute("SELECT 1 FROM queue_pack_intents p JOIN queue_tasks t ON t.task_id = p.task_id "
                    "WHERE t.candidate_id = ? AND p.pack_requested = 1 AND p.status = 'READY'", (candidate_id,)).fetchone() is not None
        if not await run_sync(requested):
            return
        try:
            await self._auto_pack(candidate_id)
        except Exception as exc:  # noqa: BLE001 - queue boundary
            logging.getLogger(__name__).warning(
                "download_auto_pack_failed candidate=%d error=%s",
                candidate_id,
                exc,
                extra={"error_code": "DOWNLOAD_AUTO_PACK_FAILED"},
            )

    def _mark_job_completed_sync(self, job_id: int, connection=None) -> None:
        with (self._database.connection() if connection is None else nullcontext(connection)) as connection:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            self._check_job_source_sync(connection, job_id)
            connection.execute(
                "UPDATE download_jobs SET state = ?, error_code = NULL, "
                "error_message = NULL, lease_owner = NULL, "
                "lease_expires_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (DOWNLOAD_STATE_COMPLETED, job_id),
            )
            connection.execute(
                "UPDATE candidates SET status = 'DOWNLOADED', "
                "filter_reason = '', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = (SELECT candidate_id FROM download_jobs "
                "WHERE id = ?)",
                (job_id,),
            )

    def _record_artifact_sync(
        self,
        job_id: int,
        destination: Path,
        size: int,
        file_unique_id: str,
    ) -> None:
        sha256 = hashlib.sha256()
        with destination.open("rb") as handle:
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                sha256.update(chunk)
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._check_job_source_sync(connection, job_id)
            connection.execute(
                "INSERT INTO artifacts "
                "(job_id, artifact_type, path, sha256, size_bytes) "
                "VALUES (?, 'ARCHIVE', ?, ?, ?) "
                "ON CONFLICT(job_id, artifact_type) DO UPDATE SET "
                "path = excluded.path, sha256 = excluded.sha256, "
                "size_bytes = excluded.size_bytes",
                (
                    job_id,
                    str(destination),
                    sha256.hexdigest(),
                    int(size),
                ),
            )
            self._mark_job_completed_sync(job_id, connection)

    def _check_job_source_sync(self, connection, job_id: int) -> None:
        """A source edit cannot publish bytes fetched under an older revision."""
        if self._account_scope is None:
            return
        row = connection.execute("SELECT candidate_id, provider, details_json FROM download_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is not None and row[1] == PROVIDER_TELEGRAM_USER:
            self._validate_telegram_source_sync(row[0], self._safe_details(row[2]), None, connection)

    def _mark_job_failed_sync(
        self, job_id: int, code: str, message: str
    ) -> None:
        """Record a failure, routing "needs a human" apart from "broken".

        A short preview page is not a defect the service can retry its way out
        of: someone has to supply the second page link. Those candidates go to
        NEEDS_INFO, which is a reviewable state, while everything else goes to
        FAILED as before. The job row itself is FAILED either way so the retry
        button still applies once the input has been supplied.
        """
        candidate_status = (
            "NEEDS_INFO" if code in NEEDS_INFO_DOWNLOAD_ERRORS else "FAILED"
        )
        with failure_transaction(self._database) as connection:
            connection.execute(
                "UPDATE download_jobs SET state = ?, error_code = ?, "
                "error_message = ?, lease_owner = NULL, "
                "lease_expires_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (DOWNLOAD_STATE_FAILED, code, message, job_id),
            )
            connection.execute(
                "UPDATE candidates SET status = ?, "
                "filter_reason = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = (SELECT candidate_id FROM download_jobs "
                "WHERE id = ?)",
                (candidate_status, message, job_id),
            )
            current = task_snapshot(connection, job_id)
            # The external client owns the seed. EhBot keeps no resource row
            # that could block retry, cancellation or account replacement.
            connection.execute("DELETE FROM queue_remote_resources WHERE task_id = ?", (current["task_id"],))
            row = connection.execute("SELECT provider, details_json FROM download_jobs WHERE id = ?", (job_id,)).fetchone()
            if (self._exhentai_source is not None and row[0] in {PROVIDER_EXHENTAI, PROVIDER_EH_TORRENT}
                    and self._safe_details(row[1]).get("account_pool") is not None
                    and code in {"EXHENTAI_ARCHIVE_AUTH", "EH_GP_INSUFFICIENT", "EH_TORRENT_AUTH", "ACCOUNT_UNAVAILABLE", "ACCOUNT_NOT_FOUND"}):
                self._queue_control.request_account_replacement(connection, job_id, current)
                return
            if (self._telegram_user_source is not None and self._account_scope is not None
                    and row[0] == PROVIDER_TELEGRAM_USER
                    and (code.startswith("TELEGRAM_USER_")
                         or code in {"ACCOUNT_UNAVAILABLE", "ACCOUNT_NOT_FOUND"})):
                self._queue_control.request_account_replacement(connection, job_id, current)
                return
    def _read_final_state_sync(
        self, job_id: int
    ) -> tuple[str, str | None, str | None]:
        """Read the row back so the worker loop can log the real outcome.

        `_handle_job` returns normally whether the job downloaded, was
        parked in WAITING_TORRENT, was cancelled, or failed; only the row
        tells the difference. Reading it here keeps the terminal log line
        in lock-step with what the page is about to render.
        """
        with self._database.connection() as connection:
            row = connection.execute(
                "SELECT state, error_code, error_message "
                "FROM download_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            return DOWNLOAD_STATE_FAILED, None, "job row vanished"
        return str(row[0]), row[1], row[2]


__all__ = [
    "DownloadError",
    "DownloadService",
    "DownloadState",
]
