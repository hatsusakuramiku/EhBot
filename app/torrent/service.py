"""Drive the EH torrent route from selection through delivery.

The torrent branch is the preferred original-quality source: the payload is the
uploader's own archive and it costs no GP, unlike Archive Download. What makes
it different from every other provider is that the transfer does not happen in
this process — qBittorrent owns it — so a job cannot be finished inside one
worker turn. It is pushed, parked in ``WAITING_TORRENT``, and advanced by the
poller here until the client reports a complete payload.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
from pathlib import Path
import time

import httpx

from app.db.database import Database
from app.downloads.execution import attempt_path, current_execution, execution_scope, failure_transaction, run_sync
from app.downloads.queue import STALE_EXECUTION_ERRORS, task_snapshot
from app.downloads.budgets import remote_available
from app.torrent.client import QBittorrentClient
from app.torrent.delivery import resolve_content_path, take_delivery
from app.torrent.fetcher import TorrentFileFetcher
from app.connections.runtime import current_account_context
from app.exhentai.errors import ExHentaiDownloadError
from app.exhentai.health import ExHentaiHealth
from app.torrent.models import (
    TorrentClientConfig,
    TorrentDelivery,
    TorrentError,
    TorrentStatus,
    torrent_wait_deadline_hours,
)


PROVIDER_NAME = "EH_TORRENT"

#: Written to ComicInfo so an original-grade book is distinguishable from a
#: preview-grade one without opening it.
SCAN_INFORMATION_SOURCE = "EH_TORRENT"


def _mebibytes(total_bytes: int) -> str:
    return f"{total_bytes / (1024 * 1024):.1f}MiB"


def scan_information(size_bytes: int) -> str:
    return f"{SCAN_INFORMATION_SOURCE} original {_mebibytes(size_bytes)}"


class TorrentService:
    def __init__(
        self,
        database: Database,
        work_path: Path,
        *,
        config_provider,
        credentials_provider,
        http_client: httpx.AsyncClient | None = None,
        client_http_client: httpx.AsyncClient | None = None,
        poll_seconds: float = 15.0,
        work_path_provider=None,
        auto_pack=None,
        notify=None,
        account_scope=None,
    ) -> None:
        self._database = database
        self._work_path = work_path
        # Read per operation so a settings change applies without a restart.
        self._config_provider = config_provider
        self._credentials_provider = credentials_provider
        self._http_client = http_client
        self._client_http_client = client_http_client
        self._poll_seconds = poll_seconds
        self._work_path_provider = work_path_provider
        # Injected rather than imported so this module keeps knowing nothing
        # about the conversion queue; the torrent route only says "it is ready".
        self._auto_pack = auto_pack
        self._notify = notify
        self._account_scope = account_scope
        self._poller_task: asyncio.Task[None] | None = None
        self._active_attempts: dict[str, asyncio.Task] = {}

    async def _effective_work_path(self) -> Path:
        if self._work_path_provider is None:
            return self._work_path
        resolved = await self._work_path_provider()
        return resolved or self._work_path

    async def _config(self) -> TorrentClientConfig:
        config = await self._config_provider()
        if config is None or not config.is_configured:
            raise TorrentError(
                "TORRENT_CLIENT_NOT_CONFIG",
                "\u672a\u767b\u8bb0 qBittorrent \u5730\u5740",
            )
        return config

    def _client(self, config: TorrentClientConfig) -> QBittorrentClient:
        if self._client_http_client is None:
            raise TorrentError(
                "TORRENT_CLIENT_UNREACHABLE",
                "qBittorrent HTTP \u5ba2\u6237\u7aef\u672a\u914d\u7f6e",
            )
        return QBittorrentClient(self._client_http_client, config)

    async def check_connection(self) -> str:
        """Verify the operator's settings, used by the settings page button."""
        config = await self._config()
        return await self._client(config).version()

    async def push_for_candidate(self, candidate_id: int) -> dict:
        """Borrow EH credentials for the entire fetch/push, including intent writes."""
        if self._account_scope is not None and await run_sync(self._candidate_magnet_sync, candidate_id) is None:
            async with self._account_scope("EH", required=False):
                return await self._push_for_candidate(candidate_id)
        return await self._push_for_candidate(candidate_id)

    async def _push_for_candidate(self, candidate_id: int) -> dict:
        """Fetch the `.torrent` and hand it to the client.

        Returns the details the queue parks on the job. Nothing is downloaded
        here: the return of this call means the client accepted the torrent,
        not that a payload exists.
        """
        magnet = await run_sync(self._candidate_magnet_sync, candidate_id)
        if magnet is not None:
            magnet_url, digest = magnet
            config = await self._config()
            already_present = await self._push_owned(config, digest, magnet_url=magnet_url)
            logging.getLogger(__name__).info(
                "magnet_pushed candidate=%d hash=%s duplicate=%s",
                candidate_id,
                digest[:8],
                already_present,
            )
            details: dict = {
                "hash": digest,
                "magnet": True,
                "pushed_at": time.time(),
                "save_path": config.save_path,
            }
            if already_present:
                details["was_already_in_client"] = True
            return details
        gid, token, digest = await run_sync(
            self._candidate_torrent_sync, candidate_id
        )
        config = await self._config()
        credentials = await self._credentials_provider()
        if credentials is None:
            raise TorrentError(
                "TORRENT_FILE_FETCH_FAILED",
                "\u53d6 .torrent \u9700\u8981\u5df2\u914d\u7f6e\u7684 "
                "ExHentai Cookie",
            )
        if self._http_client is None:
            raise TorrentError(
                "TORRENT_FILE_FETCH_FAILED", "HTTP \u5ba2\u6237\u7aef\u672a\u914d\u7f6e"
            )
        try:
            await ExHentaiHealth(self._database).check_shared()
            payload = await TorrentFileFetcher(self._http_client).fetch(credentials, gid, token, digest)
        except ExHentaiDownloadError as exc:
            context = current_account_context.get()
            await ExHentaiHealth(self._database).record_failure(exc,
                account_id=context.account_id if context is not None else None,
                credential_revision=context.credential_revision if context is not None else None, capability="TORRENT")
            raise
        already_present = await self._push_owned(config, digest, payload=payload)
        logging.getLogger(__name__).info(
            "torrent_pushed candidate=%d hash=%s duplicate=%s",
            candidate_id,
            digest[:8],
            already_present,
        )
        details = {
            "hash": digest,
            "gid": gid,
            "pushed_at": time.time(),
            "save_path": config.save_path,
        }
        if already_present:
            # Surfaced rather than swallowed: the entry EhBot will read from was
            # created by someone else, so its save path and category are not the
            # ones just requested and delivery may look in the wrong place.
            details["was_already_in_client"] = True
        return details

    async def _push_owned(self, config, digest, *, magnet_url=None, payload=None) -> bool:
        """Attach the infohash without taking ownership of the remote seed.

        qBittorrent remains responsible for the torrent after the push. An
        infohash that is already present is therefore reusable: EhBot checks
        that the configured path is readable and otherwise only observes it.
        """
        client = self._client(config)
        execution = current_execution.get()
        if execution is None:
            present = await client.status(digest)
            if present is not None:
                self._require_existing_content_path(config, present)
                return True
            if magnet_url is not None:
                already_present = await client.add_magnet(magnet_url)
            else:
                already_present = await client.add_torrent(payload, digest)
            if not already_present:
                await self._force_start_new(client, digest)
            return already_present
        present = await client.status(digest)
        tag = f"ehbot-{execution.attempt_id}"
        with self._database.connection() as connection:
            execution.check(connection)
        if present is not None:
            # The existing entry still consumes one remote transfer slot until
            # this attempt finishes or is cancelled.
            await run_sync(self._save_resource_sync, execution, config.base_url, digest, tag,
                           "UNKNOWN", "INTENDED")
            self._require_existing_content_path(config, present)
            await run_sync(self._save_resource_sync, execution, config.base_url, digest, tag,
                           "UNKNOWN", "REGISTERED")
            return True

        await run_sync(self._save_resource_sync, execution, config.base_url, digest, tag,
                       "UNKNOWN", "INTENDED")
        already_present = await (
            client.add_magnet(magnet_url, ownership_tag=tag) if magnet_url is not None
            else client.add_torrent(payload, digest, ownership_tag=tag)
        )
        if already_present:
            registered = await client.status(digest)
            if registered is not None:
                self._require_existing_content_path(config, registered)
        else:
            await self._force_start_new(client, digest)
        await run_sync(self._save_resource_sync, execution, config.base_url, digest, tag,
                       "UNKNOWN", "REGISTERED")
        return already_present

    @staticmethod
    async def _force_start_new(
        client: QBittorrentClient, digest: str
    ) -> None:
        """Keep a new EhBot hash from waiting behind a stalled download.

        Force-starting is scoped to the hash EhBot just added; it does not
        change the client's global queue limits or touch seeds owned by other
        applications. A client that refuses the call still has the torrent, so
        the push itself remains successful and the poller can observe it.
        """
        try:
            await client.force_start(digest)
        except TorrentError as exc:
            logging.getLogger(__name__).warning(
                "torrent_force_start_failed hash=%s: %s",
                digest,
                exc.public_message,
                extra={"error_code": exc.code},
            )

    @staticmethod
    def _require_existing_content_path(config: TorrentClientConfig, status: TorrentStatus) -> None:
        """Fail early when an attached seed cannot be read through our mount."""
        try:
            path = resolve_content_path(status.content_path, config.save_path, config.local_save_path)
        except TorrentError as exc:
            raise TorrentError(
                "TORRENT_EXISTING_PATH_UNMAPPED",
                "远端已有该种子，但客户端没有报告可映射的内容路径",
            ) from exc
        if not path.exists():
            raise TorrentError(
                "TORRENT_EXISTING_PATH_UNMAPPED",
                f"远端已有该种子，但内容路径无法映射到 EhBot 可读目录: {path}",
            )

    def _save_resource_sync(self, execution, instance_url, digest, tag, ownership, status) -> None:
        # Resource bookkeeping must survive revocation while a push is in flight.
        # This narrow transaction changes no work, metadata or artifact.
        token = current_execution.set(None)
        try:
            with self._database.connection() as connection:
                if status == "INTENDED":
                    connection.execute('BEGIN IMMEDIATE')
                    execution.check(connection)
                    if not remote_available(connection, execution.task_id):
                        raise TorrentError('REMOTE_BUDGET_FULL', '远端下载槽已占用，请等待现有任务完成或停止确认')
                job_id = connection.execute("SELECT legacy_job_id FROM queue_tasks WHERE task_id = ?",
                                            (execution.task_id,)).fetchone()[0]
                connection.execute(
                    "INSERT INTO queue_remote_resources(resource_id, task_id, attempt_id, legacy_job_id, "
                    "instance_url, digest, ownership_tag, ownership, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(resource_id) DO UPDATE SET ownership = excluded.ownership, status = excluded.status, "
                    "updated_at = CURRENT_TIMESTAMP",
                    (execution.attempt_id, execution.task_id, execution.attempt_id, job_id, instance_url,
                     digest, tag, ownership, status),
                )
        finally:
            current_execution.reset(token)

    async def start(self, *, supervisor=None) -> None:
        if self._poller_task is not None:
            return
        if supervisor is not None:
            self._poller_task = supervisor.spawn("torrent-poller", self._run_poller)
            return
        self._poller_task = asyncio.create_task(
            self._run_poller(), name="torrent-poller"
        )

    async def stop(self) -> None:
        if self._poller_task is None:
            return
        self._poller_task.cancel()
        await asyncio.gather(self._poller_task, return_exceptions=True)
        self._poller_task = None

    async def _run_poller(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - defensive worker loop
                logging.getLogger(__name__).exception(
                    "torrent_poller_error",
                    extra={"error_code": "TORRENT_POLLER_ERROR"},
                )
            await asyncio.sleep(self._poll_seconds)

    def _expire_overdue_waiting_sync(self) -> list[dict]:
        """Fail torrents whose swarm never arrived (R113).

        A `WAITING_TORRENT` row had no deadline: a magnet nobody seeds held its
        candidate in PROCESSING for ever, and the operator's only clue was the
        attention banner. The deadline turns it into an ordinary failure -- the
        candidate returns to APPROVED so another source can be chosen, and the
        job says `TORRENT_EXPIRED` rather than 「等待中」.
        """
        hours = torrent_wait_deadline_hours()
        if not hours:
            return []
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT j.id, j.candidate_id, j.task_id FROM download_jobs j "
                "WHERE j.provider = ? AND j.state = 'WAITING_TORRENT' "
                "AND j.updated_at < datetime('now', ?) LIMIT 50",
                (PROVIDER_NAME, f"-{int(hours)} hours"),
            ).fetchall()
            for job_id, candidate_id, task_id in rows:
                connection.execute(
                    "UPDATE queue_attempts SET status = 'FAILED', "
                    "error_code = 'TORRENT_EXPIRED', finished_at = CURRENT_TIMESTAMP "
                    "WHERE task_id = ? AND finished_at IS NULL",
                    (task_id,),
                )
                connection.execute(
                    "DELETE FROM queue_remote_resources WHERE task_id = ?", (task_id,)
                )
                connection.execute(
                    "UPDATE download_jobs SET state = 'FAILED', "
                    "error_code = 'TORRENT_EXPIRED', "
                    "error_message = '等待种子超时，未等到可用的做种节点；已退回候选，可换其它来源', "
                    "lease_owner = NULL, lease_expires_at = NULL, retry_at = NULL, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (job_id,),
                )
                connection.execute(
                    "UPDATE candidates SET status = 'APPROVED', filter_reason = '', "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'PROCESSING'",
                    (candidate_id,),
                )
                connection.execute(
                    "UPDATE queue_tasks SET revision = revision + 1 WHERE task_id = ?",
                    (task_id,),
                )
        return [
            {"job_id": job_id, "candidate_id": candidate_id}
            for job_id, candidate_id, _ in rows
        ]

    async def poll_once(self) -> int:
        """Advance every parked job once.

        Restart recovery needs no separate path: the parked jobs are read from
        the database each pass, so a process that comes back up re-attaches to
        whatever the client is still working on.
        """
        session = getattr(self._database, 'worker_session', None)
        if session is not None and session.stopping:
            return 0
        expired = await run_sync(self._expire_overdue_waiting_sync)
        if expired:
            logging.getLogger(__name__).warning(
                "torrent_wait_expired jobs=%d", len(expired),
                extra={"error_code": "TORRENT_EXPIRED"},
            )
        jobs = await run_sync(self._waiting_jobs_sync)
        if jobs:
            logging.getLogger(__name__).info(
                "torrent_poll_started jobs=%d", len(jobs)
            )
        logger = logging.getLogger(__name__)
        for job in jobs:
            job_context = {
                "job_id": job["job_id"],
                "candidate_id": job.get("candidate_id"),
            }
            try:
                await self._run_poll_attempt(job)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                continue
            except sqlite3.IntegrityError as exc:
                if str(exc) not in STALE_EXECUTION_ERRORS:
                    raise
                continue
            except TorrentError as exc:
                # A mapped provider error: the original message and code are
                # what an operator needs, but the traceback is not interesting
                # (it is one raise in `_advance_job`) and would only add noise.
                logger.warning(
                    "torrent_job_failed",
                    extra={
                        **job_context,
                        "error_code": exc.code,
                        "error_message": exc.public_message,
                    },
                )
                await self._fail_poll_attempt(
                    job,
                    job["job_id"],
                    exc.code,
                    exc.public_message,
                )
            except Exception as exc:  # noqa: BLE001 - provider boundary
                # The catch-all: the traceback is the only signal that says
                # which client call failed and why. `.exception(...)` keeps it
                # in the JSON payload as the `exception` field.
                logger.exception(
                    "torrent_job_exception",
                    extra={
                        **job_context,
                        "error_code": str(
                            getattr(exc, "code", "TORRENT_POLL_FAILED")
                        ),
                    },
                )
                await self._fail_poll_attempt(
                    job,
                    job["job_id"],
                    str(getattr(exc, "code", "TORRENT_POLL_FAILED")),
                    str(getattr(exc, "public_message", exc)),
                )
            if self._notify is not None:
                self._notify(job_id=job["job_id"], candidate_id=job["candidate_id"])
        return len(jobs)

    async def _fail_poll_attempt(self, job, job_id, code, message) -> None:
        with execution_scope(self._database.path, job):
            try:
                await run_sync(self._mark_failed_sync, job_id, code, message)
            except sqlite3.IntegrityError as exc:
                if str(exc) not in STALE_EXECUTION_ERRORS:
                    raise

    async def _run_poll_attempt(self, job: dict) -> None:
        async def advance():
            with execution_scope(self._database.path, job) as execution:
                with self._database.connection() as connection:
                    execution.check(connection)
                await self._advance_job(job)
        task = asyncio.create_task(advance(), name=f"torrent-{job['attempt_id']}")
        self._active_attempts[job["task_id"]] = task
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            raise
        finally:
            self._active_attempts.pop(job["task_id"], None)

    async def _advance_job(self, job: dict) -> None:
        details = job["details"]
        digest = str(details.get("hash") or "")
        if not digest:
            raise TorrentError(
                "TORRENT_VANISHED", "\u4efb\u52a1\u6ca1\u6709\u8bb0\u5f55 infohash"
            )
        config = await self._config()
        status = await self._client(config).status(digest)
        if status is None:
            raise TorrentError(
                "TORRENT_VANISHED",
                f"qBittorrent \u91cc\u5df2\u65e0\u8be5\u79cd\u5b50 "
                f"{digest[:8]}\u2026",
            )
        if status.hash.lower() != digest.lower():
            raise TorrentError(
                "TORRENT_REMOTE_IDENTITY_CHANGED",
                f"qBittorrent 返回的 infohash 与任务不一致: {status.hash[:8]}\u2026",
            )
        if status.is_failed:
            raise TorrentError(
                "TORRENT_PUSH_REJECTED",
                f"qBittorrent \u62a5\u544a\u9519\u8bef\u72b6\u6001: "
                f"{status.state}",
            )
        await run_sync(self._observe_resource_sync, job["job_id"], status, config.base_url)
        merged = self._merge_progress(details, status)
        logging.getLogger(__name__).info(
            "torrent_progress job=%d hash=%s state=%s progress=%.1f%% "
            "seeds=%d dlspeed=%d",
            job["job_id"],
            digest[:8],
            status.state,
            status.progress * 100,
            status.num_seeds,
            status.dlspeed,
        )
        if not status.is_complete:
            await run_sync(
                self._update_details_sync, job["job_id"], merged
            )
            return
        delivery = await run_sync(
            self._take_delivery_sync,
            job["candidate_id"],
            status,
            config,
            await self._effective_work_path(),
        )
        merged["archive_path"] = delivery.archive_path
        merged["archive_bytes"] = delivery.size_bytes
        merged["packed_directory"] = delivery.was_directory
        merged["completed_at"] = time.time()
        merged.pop("seeding", None)
        await run_sync(
            self._complete_sync,
            job["job_id"],
            job["candidate_id"],
            delivery,
            merged,
        )
        logging.getLogger(__name__).info(
            "torrent_download_completed candidate=%d bytes=%d",
            job["candidate_id"],
            delivery.size_bytes,
        )
        await self._queue_pack(job["candidate_id"])

    def _observe_resource_sync(self, job_id: int, status: TorrentStatus, instance_url: str) -> None:
        """Validate the recorded instance, but never require an ownership tag."""
        execution = current_execution.get()
        with self._database.connection() as connection:
            resource = connection.execute(
                "SELECT instance_url FROM queue_remote_resources "
                "WHERE legacy_job_id = ? AND task_id = ? AND attempt_id = ? "
                "AND digest = ?",
                (job_id, execution.task_id, execution.attempt_id, status.hash),
            ).fetchone()
            if resource is None:
                return
            if resource[0] != instance_url:
                raise TorrentError("REMOTE_INSTANCE_CHANGED", "远端实例已改变，不能提交进度或产物")
            connection.execute(
                "UPDATE queue_remote_resources SET ownership = 'UNKNOWN', status = 'REGISTERED', "
                "updated_at = CURRENT_TIMESTAMP WHERE resource_id = ?",
                (execution.attempt_id,),
            )

    async def _queue_pack(self, candidate_id: int) -> None:
        """Hand a finished download to the conversion queue.

        A failure here is logged rather than raised: the download itself
        succeeded and its artifact is registered, so turning a packing hiccup
        into a failed download would misreport what happened and hide the
        archive the operator can still convert by hand.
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
                "torrent_auto_pack_failed candidate=%d error=%s",
                candidate_id,
                exc,
                extra={"error_code": "TORRENT_AUTO_PACK_FAILED"},
            )
            return
        logging.getLogger(__name__).info(
            "torrent_auto_pack_queued candidate=%d", candidate_id
        )

    @staticmethod
    def _merge_progress(details: dict, status: TorrentStatus) -> dict:
        """Fold one client observation into the job's stored progress.

        `stalled_since` is kept rather than recomputed so the dashboard can
        show how long a torrent has had no seeder, which is the number an
        operator needs to decide whether to keep waiting.
        """
        merged = dict(details)
        merged.update(
            {
                "state": status.state,
                "progress": round(status.progress, 4),
                "num_seeds": status.num_seeds,
                "dlspeed": status.dlspeed,
                "upspeed": status.upspeed,
                "eta": status.eta,
                "size": status.size,
                "polled_at": time.time(),
            }
        )
        if status.is_stalled:
            merged.setdefault("stalled_since", time.time())
        else:
            merged.pop("stalled_since", None)
        return merged

    def _take_delivery_sync(
        self,
        candidate_id: int,
        status: TorrentStatus,
        config: TorrentClientConfig,
        work_path: Path,
    ) -> TorrentDelivery:
        content_path = resolve_content_path(
            status.content_path, config.save_path, config.local_save_path
        )
        return take_delivery(
            content_path, attempt_path(work_path / "torrent" / "payload").parent, candidate_id
        )

    def _candidate_magnet_sync(
        self, candidate_id: int
    ) -> tuple[str, str] | None:
        """Return (magnet_url, btih) when the candidate was added by magnet."""
        with self._database.connection() as connection:
            row = connection.execute(
                "SELECT magnet_url, torrent_hash FROM candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise TorrentError(
                "CANDIDATE_NOT_FOUND", "候选不存在或已被删除"
            )
        magnet_url = str(row[0]).strip() if row[0] else ""
        digest = str(row[1]).strip().lower() if row[1] else ""
        if not magnet_url:
            return None
        if not digest:
            raise TorrentError(
                "TORRENT_NOT_AVAILABLE",
                "磁力链接没有可用的 btih 哈希",
            )
        return magnet_url, digest

    def _candidate_torrent_sync(
        self, candidate_id: int
    ) -> tuple[int, str, str]:
        with self._database.connection() as connection:
            row = connection.execute(
                "SELECT ex_gid, ex_gallery_token, torrent_count, "
                "torrent_hash FROM candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise TorrentError(
                "CANDIDATE_NOT_FOUND", "\u5019\u9009\u4e0d\u5b58\u5728\u6216\u5df2\u88ab\u5220\u9664"
            )
        if row[0] is None or not row[1]:
            raise TorrentError(
                "TORRENT_NOT_AVAILABLE",
                "\u5019\u9009\u6ca1\u6709\u5173\u8054\u7684 ExHentai \u753b\u5eca",
            )
        if not row[3]:
            # torrent_count is NULL until gdata answers, so the two cases are
            # reported apart: one is worth a metadata refresh, one never will be.
            raise TorrentError(
                "TORRENT_NOT_AVAILABLE",
                "\u8be5\u753b\u5eca\u65e0\u53ef\u7528\u79cd\u5b50"
                if row[2] is not None
                else "\u5c1a\u672a\u62c9\u53d6 gdata\uff0c\u79cd\u5b50\u4fe1\u606f\u672a\u77e5",
            )
        return int(row[0]), str(row[1]), str(row[3])

    def _waiting_jobs_sync(self) -> tuple[dict, ...]:
        with self._database.connection() as connection:
            rows = connection.execute(
                "SELECT id, candidate_id, details_json FROM download_jobs "
                "WHERE state = 'WAITING_TORRENT' AND provider = ? "
                "ORDER BY id",
                (PROVIDER_NAME,),
            ).fetchall()
            jobs: list[dict] = []
            for row in rows:
                try:
                    details = json.loads(str(row[2] or "{}"))
                except ValueError:
                    details = {}
                jobs.append({"job_id": int(row[0]), "candidate_id": int(row[1]),
                             "details": details if isinstance(details, dict) else {},
                             **task_snapshot(connection, int(row[0]))})
        return tuple(jobs)

    def _update_details_sync(self, job_id: int, details: dict) -> None:
        with self._database.connection() as connection:
            connection.execute(
                "UPDATE download_jobs SET details_json = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (
                    json.dumps(
                        details, separators=(",", ":"), ensure_ascii=False
                    ),
                    job_id,
                ),
            )

    def _complete_sync(
        self,
        job_id: int,
        candidate_id: int,
        delivery: TorrentDelivery,
        details: dict,
    ) -> None:
        """Register the archive and finish the job in one transaction.

        The artifact and the terminal state have to land together: a completed
        job with no artifact would make the conversion queue pick up the
        previous download instead of this one.
        """
        details.pop("seeding", None)
        destination = Path(delivery.archive_path)
        sha256 = hashlib.sha256()
        with destination.open("rb") as handle:
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                sha256.update(chunk)
        details["sha256"] = sha256.hexdigest()
        with self._database.connection() as connection:
            connection.execute(
                "UPDATE download_jobs SET state = 'COMPLETED', "
                "details_json = ?, error_code = NULL, error_message = NULL, "
                "lease_owner = NULL, lease_expires_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (
                    json.dumps(
                        details, separators=(",", ":"), ensure_ascii=False
                    ),
                    job_id,
                ),
            )
            connection.execute(
                "DELETE FROM queue_remote_resources WHERE task_id = "
                "(SELECT task_id FROM download_jobs WHERE id = ?)",
                (job_id,),
            )
            connection.execute(
                "INSERT INTO artifacts "
                "(job_id, artifact_type, path, sha256, size_bytes) "
                "VALUES (?, 'ARCHIVE', ?, ?, ?) "
                "ON CONFLICT(job_id, artifact_type) DO UPDATE SET "
                "path = excluded.path, sha256 = excluded.sha256, "
                "size_bytes = excluded.size_bytes",
                (
                    job_id,
                    delivery.archive_path,
                    sha256.hexdigest(),
                    int(delivery.size_bytes),
                ),
            )
            connection.execute(
                "INSERT INTO metadata_values "
                "(candidate_id, field_name, field_value, value_source, "
                "confidence, is_manual) "
                "VALUES (?, 'ScanInformation', ?, ?, 1.0, 0) "
                "ON CONFLICT(candidate_id, field_name, value_source) "
                "DO UPDATE SET field_value = excluded.field_value, "
                "created_at = CURRENT_TIMESTAMP "
                "WHERE metadata_values.is_manual = 0",
                (
                    candidate_id,
                    scan_information(delivery.size_bytes),
                    PROVIDER_NAME,
                ),
            )
            connection.execute(
                "UPDATE candidates SET status = 'DOWNLOADED', "
                "filter_reason = '', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (candidate_id,),
            )

    def _mark_failed_sync(
        self, job_id: int, code: str, message: str
    ) -> None:
        with failure_transaction(self._database) as connection:
            connection.execute(
                "UPDATE download_jobs SET state = 'FAILED', error_code = ?, "
                "error_message = ?, lease_owner = NULL, "
                "lease_expires_at = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (code, message, job_id),
            )
            connection.execute(
                "UPDATE candidates SET status = 'FAILED', "
                "filter_reason = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = (SELECT candidate_id FROM download_jobs "
                "WHERE id = ?)",
                (message, job_id),
            )
            connection.execute(
                "DELETE FROM queue_remote_resources WHERE task_id = "
                "(SELECT task_id FROM download_jobs WHERE id = ?)",
                (job_id,),
            )


__all__ = [
    "PROVIDER_NAME",
    "SCAN_INFORMATION_SOURCE",
    "TorrentError",
    "TorrentService",
    "scan_information",
]
