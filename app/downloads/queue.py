"""Durable command arbitration shared by workers and administrator clients.

The SQL adapter mirrors legacy provider writes into task/attempt history. This
module owns short command transactions; provider preflight runs outside them.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from contextlib import nullcontext
from uuid import uuid4

from app.db.database import Database
from app.downloads.models import (
    DOWNLOAD_STATE_PENDING,
    DOWNLOAD_STATE_FAILED,
    DOWNLOAD_STATE_WAITING_CONFIRMATION,
    MAX_JOB_PRIORITY,
    MIN_JOB_PRIORITY,
    PERMANENT_DOWNLOAD_ERRORS,
    RETIRED_PROVIDERS,
)


class DownloadError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.public_message = message


TERMINAL = frozenset({"COMPLETED", "FAILED", "CANCELLED", "CONVERSION_COMPLETED", "CONVERSION_FAILED"})
STALE_EXECUTION_ERRORS = frozenset({"QUEUE_STOP_NOT_CONFIRMED", "QUEUE_STALE_ARTIFACT", "QUEUE_STALE_COMPLETION", "QUEUE_STALE_EXECUTION", "ACCOUNT_STALE_EXECUTION"})


def task_snapshot(connection, job_id: int) -> dict:
    row = connection.execute(
        "SELECT t.task_id, t.revision, t.generation, t.current_attempt_id, t.status "
        "FROM download_jobs j JOIN queue_tasks t ON t.task_id = j.task_id WHERE j.id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise DownloadError("JOB_NOT_FOUND", "下载任务不存在")
    return dict(zip(("task_id", "revision", "generation", "attempt_id", "state"), row))


#: How many times one收尾 operation may fail before it is recorded as FAILED.
#: The backoff between attempts is the tuple below, capped at its last value --
#: an operation that cannot stop an execution is usually waiting on that
#: execution, so retrying harder than this only fills the log.
MAX_OPERATION_ATTEMPTS = 5
OPERATION_BACKOFF_SECONDS: tuple[int, ...] = (30, 120, 600)

#: How long a stop may stay unconfirmed before the queue stops pretending it is
#: in progress (R108). The worker asks its execution to exit; if the process is
#: wedged, the slot must not stay taken forever.
STOP_DEADLINE_SECONDS = 180


class QueueControl:
    def __init__(self, database: Database, *, switch_preflight=None) -> None:
        self._database = database
        self._switch_preflight = switch_preflight

    async def get_task(self, task_id: str) -> dict:
        return await asyncio.to_thread(self._get_task_sync, task_id)

    def pending_operations(self) -> list[dict]:
        """Operations that are due now.

        `next_retry_at` is the backoff; a failed attempt used to be retried once
        a second forever, which is why a wedged stop looked like a live one.
        """
        with self._database.connection() as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(
                "SELECT o.*, t.provider FROM queue_operations o "
                "JOIN queue_tasks t ON t.task_id = o.task_id "
                "WHERE o.status = 'PENDING' "
                "AND (o.next_retry_at IS NULL OR o.next_retry_at <= CURRENT_TIMESTAMP) "
                "ORDER BY o.created_at, o.operation_id"
            )]

    def expire_overdue_operations(self, *, limit: int = 20) -> list[dict]:
        """Give up on stops that outlived their deadline, and free their slots.

        Returns what was abandoned so the caller can log it. The job goes
        CANCELLED rather than staying in STOPPING: the operator asked for it to
        stop, the stop could not be confirmed, and holding the work slot for a
        process that is not answering helps nobody. The execution is still
        asked to exit by the worker on the next pass -- this only stops the
        *record* from claiming progress.
        """
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT operation_id, task_id, legacy_job_id, candidate_id, action "
                "FROM queue_operations WHERE status = 'PENDING' "
                "AND deadline_at IS NOT NULL AND deadline_at <= CURRENT_TIMESTAMP "
                "LIMIT ?",
                (limit,),
            ).fetchall()
            for operation_id, task_id, job_id, candidate_id, action in rows:
                connection.execute(
                    "UPDATE queue_operations SET status = 'FAILED', error_code = ?, "
                    "error_detail = 'stop deadline expired', updated_at = CURRENT_TIMESTAMP "
                    "WHERE operation_id = ?",
                    ("STOP_UNCONFIRMED", operation_id),
                )
                connection.execute(
                    "UPDATE download_jobs SET state = 'CANCELLED', error_code = ?, "
                    "error_message = '停止未在限期内确认，已释放作品槽；请核对执行是否真的退出', "
                    "lease_owner = NULL, lease_expires_at = NULL, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    ("STOP_UNCONFIRMED", job_id),
                )
                connection.execute(
                    "UPDATE queue_attempts SET status = 'CANCELLED', finished_at = CURRENT_TIMESTAMP "
                    "WHERE task_id = ? AND finished_at IS NULL",
                    (task_id,),
                )
                connection.execute(
                    "UPDATE candidates SET status = 'APPROVED', filter_reason = '', "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'PROCESSING'",
                    (candidate_id,),
                )
            return [
                {
                    "operation_id": row[0],
                    "task_id": row[1],
                    "job_id": row[2],
                    "candidate_id": row[3],
                    "action": row[4],
                }
                for row in rows
            ]

    def release(self, job_id: int, *, operator: str) -> dict:
        """Force a stuck stop to end, at the operator's explicit request.

        The deadline above is the automatic version; this is the one an operator
        presses when they have checked that the execution is really gone. It is
        recorded with the same `STOP_UNCONFIRMED` code, because the queue's
        knowledge is the same either way -- only the decision differs.
        """
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT task_id, candidate_id, state FROM download_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise DownloadError("JOB_NOT_FOUND", "下载任务不存在")
            task_id, candidate_id, state = row
            if state != "STOPPING":
                raise DownloadError("JOB_NOT_STOPPING", "只有正在停止的任务可以强制释放")
            connection.execute(
                "UPDATE queue_operations SET status = 'FAILED', error_code = ?, "
                "error_detail = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE task_id = ? AND status = 'PENDING'",
                ("FORCE_RELEASED", f"released by {operator}", task_id),
            )
            connection.execute(
                "UPDATE download_jobs SET state = 'CANCELLED', error_code = ?, "
                "error_message = ?, lease_owner = NULL, lease_expires_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                ("FORCE_RELEASED", f"操作员 {operator} 强制释放了作品槽", job_id),
            )
            connection.execute(
                "UPDATE queue_attempts SET status = 'CANCELLED', finished_at = CURRENT_TIMESTAMP "
                "WHERE task_id = ? AND finished_at IS NULL",
                (task_id,),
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
        return {"job_id": job_id, "task_id": task_id, "action": "release"}

    def operation_error(self, operation_id: str, code: str) -> None:
        """Record a failed attempt, back off, and give up after five.

        The old version only wrote `error_code`: the status stayed PENDING, the
        processor retried every second, and `OPERATION_IN_PROGRESS` refused
        every later command on the task. A FAILED operation is excluded from
        that check, which is what makes a stuck task editable again.
        """
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts FROM queue_operations WHERE operation_id = ? AND status = 'PENDING'",
                (operation_id,),
            ).fetchone()
            if row is None:
                return
            attempts = int(row[0]) + 1
            if attempts >= MAX_OPERATION_ATTEMPTS:
                connection.execute(
                    "UPDATE queue_operations SET status = 'FAILED', attempts = ?, error_code = ?, "
                    "error_detail = 'retry budget exhausted', updated_at = CURRENT_TIMESTAMP "
                    "WHERE operation_id = ?",
                    (attempts, code, operation_id),
                )
                return
            delay = OPERATION_BACKOFF_SECONDS[min(attempts - 1, len(OPERATION_BACKOFF_SECONDS) - 1)]
            connection.execute(
                "UPDATE queue_operations SET attempts = ?, error_code = ?, "
                "next_retry_at = datetime('now', ?), updated_at = CURRENT_TIMESTAMP "
                "WHERE operation_id = ?",
                (attempts, code, f"+{delay} seconds", operation_id),
            )

    def finish_operation(self, operation: dict, *, replacement_details=None, connection=None) -> None:
        """After physical stop, release the old slot and enqueue its successor atomically."""
        with nullcontext(connection) if connection is not None else self._database.connection() as connection:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            saved = connection.execute(
                "SELECT status, action FROM queue_operations WHERE operation_id = ?", (operation["operation_id"],),
            ).fetchone()
            if saved is None or saved[0] in {"COMPLETED", "FAILED"}:
                return
            # EhBot no longer owns an external seed. Drop any stale handle as
            # part of finishing the command so it can never block a later one.
            connection.execute("DELETE FROM queue_remote_resources WHERE task_id = ?",
                               (operation["task_id"],))
            if operation["action"] == "remove":
                # Business rows are already gone. The independent reservation
                # remains until every sibling stop and file cleanup completes.
                if connection.execute("SELECT 1 FROM download_jobs WHERE task_id = ?",
                                      (operation["task_id"],)).fetchone() is not None:
                    raise DownloadError("REMOVAL_NOT_COMMITTED", "移除事务尚未完成")
                connection.execute(
                    "UPDATE queue_attempts SET status = 'CANCELLED', finished_at = CURRENT_TIMESTAMP "
                    "WHERE attempt_id = ? AND finished_at IS NULL", (operation["attempt_id"],),
                )
                connection.execute(
                    "UPDATE queue_operations SET status = 'COMPLETED', error_code = NULL, "
                    "updated_at = CURRENT_TIMESTAMP WHERE operation_id = ?", (operation["operation_id"],),
                )
                return
            current = task_snapshot(connection, operation["legacy_job_id"])
            if current["task_id"] != operation["task_id"]:
                raise DownloadError("TASK_SUPERSEDED", "停止操作对应的旧任务已被替换")
            action = saved[1]
            if action in {'retry', 'restart', 'switch-source', 'replace-account'} and connection.execute(
                "SELECT 1 FROM ingest_reference_changes WHERE candidate_id = ? AND status = 'PENDING' "
                "UNION ALL SELECT 1 FROM ingest_observation_changes c, json_each(c.task_ids_json) tasks "
                "WHERE c.status = 'PENDING' AND tasks.value = ? LIMIT 1",
                (operation['candidate_id'], operation['task_id']),
            ).fetchone() is not None:
                action = 'cancel'
            if action == "replace-account":
                if (current["state"] != "STOPPING" or current["attempt_id"] != operation["attempt_id"]
                        or current["generation"] != operation["generation"] + 1):
                    raise DownloadError("STOP_STATE_CHANGED", "账号接替的原执行身份已改变")
                if replacement_details is not None and connection.execute(
                    "SELECT 1 FROM candidate_approvals WHERE candidate_id = ?", (operation["candidate_id"],),
                ).fetchone() is None:
                    replacement_details = None
                # Account lifecycle revokes a running attempt before cancelling
                # it physically. Close that history only after confirmed exit;
                # a supplier failure already has its own frozen FAILED result.
                connection.execute(
                    "UPDATE queue_attempts SET status = 'CANCELLED', finished_at = CURRENT_TIMESTAMP "
                    "WHERE attempt_id = ? AND finished_at IS NULL", (operation["attempt_id"],),
                )
                connection.execute(
                    "UPDATE queue_operations SET status = 'COMPLETED', error_code = NULL, "
                    "updated_at = CURRENT_TIMESTAMP WHERE operation_id = ?", (operation["operation_id"],),
                )
                connection.execute(
                    "UPDATE download_jobs SET state = ?, details_json = coalesce(?, details_json), "
                    "error_code = CASE WHEN ? THEN NULL ELSE error_code END, "
                    "error_message = CASE WHEN ? THEN NULL ELSE error_message END, "
                    "lease_owner = NULL, lease_expires_at = NULL, retry_at = NULL, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    ("PENDING" if replacement_details is not None else "FAILED",
                     json.dumps(replacement_details, separators=(",", ":")) if replacement_details is not None else None,
                     replacement_details is not None, replacement_details is not None, operation["legacy_job_id"]),
                )
                connection.execute(
                    "UPDATE candidates SET status = ?, filter_reason = CASE WHEN ? THEN '' ELSE filter_reason END, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status IN ('PROCESSING', 'FAILED')",
                    ("APPROVED" if replacement_details is not None else "FAILED",
                     replacement_details is not None, operation["candidate_id"]),
                )
                return
            if current["state"] != "STOPPING":
                raise DownloadError("STOP_STATE_CHANGED", "停止意图的状态已改变，不能启动新来源")
            recovery_exhausted = bool(json.loads(operation['params_json']).get('recovery_exhausted')) and action == 'restart'
            if recovery_exhausted:
                connection.execute("UPDATE queue_operations SET status = 'COMPLETED' WHERE operation_id = ?",
                                   (operation['operation_id'],))
            connection.execute(
                "UPDATE download_jobs SET state = ?, lease_owner = NULL, lease_expires_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                ('FAILED' if recovery_exhausted else 'CANCELLED', operation["legacy_job_id"]),
            )
            if recovery_exhausted:
                connection.execute("UPDATE download_jobs SET "
                    "error_code = 'WORKER_RECOVERY_EXHAUSTED', error_message = '任务多次执行中断，请核对原因后手动重试' "
                    "WHERE id = ?", (operation['legacy_job_id'],))
                connection.execute("UPDATE candidates SET status = 'FAILED' WHERE id = ? AND status = 'PROCESSING'",
                                   (operation['candidate_id'],))
            elif action in {"retry", "restart"}:
                connection.execute(
                    "UPDATE download_jobs SET state = 'PENDING', details_json = '{}', error_code = NULL, "
                    "error_message = NULL, retry_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (operation["legacy_job_id"],),
                )
            elif action == "switch-source":
                provider = json.loads(operation["params_json"])["provider"]
                if connection.execute("SELECT 1 FROM candidate_approvals WHERE candidate_id = ?",
                                      (operation["candidate_id"],)).fetchone() is None:
                    raise DownloadError("CANDIDATE_NOT_DOWNLOADABLE", "没有有效审批事实，不能切源")
                key = f"{provider.lower()}:{operation['candidate_id']}"
                connection.execute(
                    "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state, details_json) "
                    "VALUES (?, ?, ?, 'PENDING', '{}') ON CONFLICT(idempotency_key) DO UPDATE SET "
                    "state = 'PENDING', details_json = '{}', error_code = NULL, error_message = NULL, "
                    "lease_owner = NULL, lease_expires_at = NULL, retry_at = NULL, updated_at = CURRENT_TIMESTAMP",
                    (operation["candidate_id"], key, provider),
                )
            if action in {"retry", "restart", "switch-source"} and not recovery_exhausted:
                params = json.loads(operation["params_json"])
                previous = connection.execute("SELECT pack_requested FROM queue_pack_intents WHERE task_id = ?",
                                              (operation["task_id"],)).fetchone()
                requested = params.get("pack_requested", bool(previous[0]) if previous else False)
                successor_id = operation["legacy_job_id"] if action != "switch-source" else connection.execute(
                    "SELECT id FROM download_jobs WHERE idempotency_key = ?", (key,)).fetchone()[0]
                connection.execute("UPDATE queue_pack_intents SET pack_requested = ? WHERE task_id = "
                    "(SELECT task_id FROM download_jobs WHERE id = ?)", (int(bool(requested)), successor_id))
            if action in {"retry", "restart", "switch-source"} and not recovery_exhausted:
                connection.execute(
                    "UPDATE candidates SET status = 'APPROVED', filter_reason = '', updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND status IN ('FAILED', 'PROCESSING', 'NEEDS_INFO')",
                    (operation["candidate_id"],),
                )
            connection.execute(
                "UPDATE queue_operations SET status = 'COMPLETED', error_code = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE operation_id = ?", (operation["operation_id"],),
            )

    def _get_task_sync(self, task_id: str, *, connection=None) -> dict:
        with nullcontext(connection) if connection is not None else self._database.connection() as connection:
            if not connection.in_transaction:
                connection.execute('BEGIN')
            connection.row_factory = sqlite3.Row
            task = connection.execute("SELECT * FROM queue_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None:
                raise DownloadError("TASK_NOT_FOUND", "任务不存在")
            result = dict(task)
            job = connection.execute('SELECT error_code FROM download_jobs WHERE task_id = ?', (task_id,)).fetchone()
            result['error_code'] = job[0] if job else None
            result['attempts'] = [dict(row) for row in connection.execute(
                "SELECT * FROM queue_attempts WHERE task_id = ? ORDER BY attempt_no", (task_id,),
            )]
            if job is None and result['attempts']:
                result['error_code'] = result['attempts'][-1]['error_code']
            result['operations'] = [dict(row) for row in connection.execute(
                "SELECT operation_id, action, status, error_code, created_at, updated_at "
                "FROM queue_operations WHERE task_id = ? ORDER BY created_at, operation_id", (task_id,),
            )]
            result['removals'] = [dict(row) for row in connection.execute(
                "SELECT r.removal_id, r.status, r.delete_files, r.deleted_json, r.failed_json "
                "FROM queue_removals r, json_each(r.task_ids_json) ids WHERE ids.value = ?",
                (task_id,),
            )]
            intent = connection.execute("SELECT pack_requested, input_artifact_id, pack_task_id, status "
                                        "FROM queue_pack_intents WHERE task_id = ?", (task_id,)).fetchone()
            result['pack_intent'] = dict(intent) if intent else None
            result['artifacts'] = [dict(row) for row in connection.execute(
                "SELECT artifact_id, artifact_type, producer_attempt_id, path, sha256, size_bytes, page_count "
                "FROM artifact_versions WHERE task_id = ? ORDER BY rowid", (task_id,))]
            result['publications'] = [dict(row) for row in connection.execute(
                "SELECT publication_id, input_artifact_id, status, error_code FROM queue_publications WHERE task_id = ?",
                (task_id,))]
            result['relocations'] = [dict(row) for row in connection.execute(
                "SELECT relocation_id, input_artifact_id, status FROM queue_relocations WHERE task_id = ?",
                (task_id,))]
            return result

    async def command(self, job_id: int, action: str, *, task_id: str,
                      expected_revision: int, idempotency_key: str, **params) -> dict:
        try:
            prepared_source = None
            if action == "switch-source" and self._switch_preflight is not None:
                receipt, prepared_source = await asyncio.to_thread(
                    self._command_sync, job_id, action, task_id, expected_revision,
                    idempotency_key, params, prepare=True,
                )
                if receipt is not None:
                    return receipt
                # Network validation must not hold SQLite's writer lock. The
                # command transaction below checks identity/revision again.
                try:
                    await self._switch_preflight(prepared_source[0], params["provider"])
                except Exception:
                    # A concurrent copy may already have committed this command
                    # while our read-only probe was in flight.
                    receipt, _ = await asyncio.to_thread(
                        self._command_sync, job_id, action, task_id, expected_revision,
                        idempotency_key, params, prepare=True,
                    )
                    if receipt is not None:
                        return receipt
                    raise
            return await asyncio.to_thread(self._command_sync, job_id, action, task_id,
                                           expected_revision, idempotency_key, params,
                                           prepared_source=prepared_source)
        except sqlite3.IntegrityError as exc:
            if 'queue_tasks.candidate_id' in str(exc):
                raise DownloadError("WORK_SLOT_OCCUPIED", "另一下载任务已占用该作品槽") from exc
            raise

    def internal_command(self, job_id: int, action: str, **params) -> dict:
        """Internal callers have no client draft; read and apply under one lock.

        HTTP/Web/WS must call command instead and supply their observed identity
        and revision. Never use this to repair missing client preconditions.
        """
        if action == "switch-source":
            raise DownloadError("SOURCE_PREFLIGHT_REQUIRED", "切源必须通过异步来源预检入口")
        try:
            with self._database.connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                current = task_snapshot(connection, job_id)
                return self._apply(connection, job_id, action, current, params)
        except sqlite3.IntegrityError as exc:
            if 'queue_tasks.candidate_id' in str(exc):
                raise DownloadError("WORK_SLOT_OCCUPIED", "另一下载任务已占用该作品槽") from exc
            raise

    def _command_sync(self, job_id, action, task_id, expected_revision, key, params, *,
                      prepare=False, prepared_source=None):
        if not isinstance(task_id, str) or not task_id:
            raise DownloadError("TASK_ID_REQUIRED", "请提供已读取的任务身份")
        if type(expected_revision) is not int or expected_revision < 1:
            raise DownloadError("REVISION_REQUIRED", "请提供已读取的任务版本")
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise DownloadError("IDEMPOTENCY_KEY_REQUIRED", "请提供 1–200 字符的幂等键")
        normalized = json.dumps([job_id, action, task_id, expected_revision, params],
                                sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            receipt = connection.execute(
                "SELECT request_digest, result_json FROM queue_command_receipts "
                "WHERE scope = 'administrator' AND idempotency_key = ?", (key,),
            ).fetchone()
            if receipt is not None:
                if receipt[0] != digest:
                    raise DownloadError("IDEMPOTENCY_CONFLICT", "此幂等键已用于不同的命令")
                result = json.loads(receipt[1])
                return (result, None) if prepare else result
            current = task_snapshot(connection, job_id)
            if current["task_id"] != task_id:
                raise DownloadError("TASK_SUPERSEDED", "该旧任务已经结束，请刷新后操作新任务")
            if current["revision"] != expected_revision:
                raise DownloadError("REVISION_CONFLICT", "任务已被另一端修改，请刷新后核对")
            if prepare:
                if current["state"] in {"COMPLETED", "CONVERSION_COMPLETED"}:
                    raise DownloadError("JOB_ALREADY_COMPLETED", "已完成的任务无法取消或切源")
                if current["state"] in {"CANCELLED", "STOPPING"}:
                    raise DownloadError("JOB_NOT_CANCELLABLE", "任务已取消或正在停止")
                if params.get("provider") not in {"TELEGRAPH", "EXHENTAI"}:
                    raise DownloadError("PROVIDER_UNSUPPORTED", "不支持切换到此下载来源")
                candidate_id = connection.execute(
                    "SELECT candidate_id FROM download_jobs WHERE id = ?", (job_id,),
                ).fetchone()[0]
                return None, (candidate_id, self._switch_reference(connection, candidate_id, params["provider"]))
            if prepared_source is not None:
                candidate_id, reference = prepared_source
                if self._switch_reference(connection, candidate_id, params["provider"]) != reference:
                    raise DownloadError("SOURCE_CHANGED", "目标来源信息在预检期间已改变，请刷新后重试")
            result = self._apply(connection, job_id, action, current, params)
            connection.execute(
                "INSERT INTO queue_command_receipts(scope, idempotency_key, request_digest, result_json) "
                "VALUES ('administrator', ?, ?, ?)",
                (key, digest, json.dumps(result, separators=(",", ":"))),
            )
            # Do not expire receipts for operations that are still unresolved.
            connection.execute(
                "DELETE FROM queue_command_receipts WHERE created_at < datetime('now', '-7 days') "
                "AND NOT EXISTS (SELECT 1 FROM queue_operations o "
                "WHERE o.operation_id = json_extract(result_json, '$.operation_id') "
                "AND o.status NOT IN ('COMPLETED', 'FAILED'))"
            )
            return result

    @staticmethod
    def _switch_reference(connection, candidate_id, provider):
        row = connection.execute(
            "SELECT ex_gid, ex_gallery_token, preview_url FROM candidates WHERE id = ?", (candidate_id,),
        ).fetchone()
        if row is None:
            raise DownloadError("CANDIDATE_NOT_FOUND", "候选不存在或已被删除")
        if provider == "EXHENTAI":
            return row[:2]
        pages = connection.execute(
            "SELECT field_value FROM metadata_values WHERE candidate_id = ? AND field_name = 'Pages' "
            "ORDER BY is_manual DESC LIMIT 1", (candidate_id,),
        ).fetchone()
        return row[2], pages[0] if pages else None

    def _apply(self, connection, job_id, action, current, params):
        row = connection.execute(
            "SELECT candidate_id, provider, state, error_code, details_json FROM download_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        candidate_id, provider, state, error_code, details_json = row
        operation_id = None
        if action == "priority":
            priority = params.get("priority")
            if type(priority) is not int or not MIN_JOB_PRIORITY <= priority <= MAX_JOB_PRIORITY:
                raise DownloadError("PRIORITY_OUT_OF_RANGE", "任务优先级超出允许范围")
            if state in TERMINAL or state == "STOPPING":
                raise DownloadError("JOB_NOT_QUEUED", "已结束的任务没有队列位置；正在停止的任务须等待确认")
            connection.execute("UPDATE download_jobs SET priority = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                               (priority, job_id))
        elif action in {"pause", "resume", "retry", "restart"}:
            previous_pack = connection.execute("SELECT pack_requested FROM queue_pack_intents WHERE task_id = ?",
                                               (current["task_id"],)).fetchone()
            if action == "pause":
                if state not in {"PENDING", "CONVERSION_PENDING"}:
                    raise DownloadError("JOB_NOT_PAUSABLE", "只有排队中的任务可以暂停")
                target = "PAUSED"
            elif action == "resume":
                if state != "PAUSED":
                    raise DownloadError("JOB_NOT_PAUSED", "只有已暂停的任务可以继续")
                target = "CONVERSION_PENDING" if provider == "CONVERSION" else "PENDING"
            else:
                allowed = {"FAILED", "CANCELLED", "PAUSED", "CONVERSION_FAILED"}
                if action == "restart":
                    allowed = TERMINAL
                if state not in allowed:
                    raise DownloadError("JOB_NOT_RETRYABLE", "只有已失败、已暂停或已取消的任务可以重试")
                if error_code in PERMANENT_DOWNLOAD_ERRORS:
                    raise DownloadError("JOB_PERMANENTLY_FAILED", "该失败原因无法通过重试解决")
                if provider != "CONVERSION" and connection.execute(
                    "SELECT 1 FROM candidate_approvals WHERE candidate_id = ?", (candidate_id,),
                ).fetchone() is None:
                    raise DownloadError("CANDIDATE_NOT_DOWNLOADABLE", "没有有效审批事实，不能重试下载")
                # A retired provider has no handler, so a retry would only move
                # the row back to PENDING and fail again (R103). The historical
                # job stays CANCELLED with its own reason; the operator picks
                # another source from the work page.
                if provider in RETIRED_PROVIDERS:
                    raise DownloadError(
                        "JOB_PROVIDER_RETIRED",
                        "该任务的下载来源已停用，请在作品页改用其他来源",
                    )
                target = "CONVERSION_PENDING" if provider == "CONVERSION" else "PENDING"
                if provider == "TELEGRAM_USER":
                    details = json.loads(details_json or "{}")
                    details = {key: value for key, value in details.items()
                               if key not in {"account_pool", "attempted_accounts"}}
                    # A Bot-origin user download retains its verified user's own
                    # coordinates; MTProto cannot borrow a Bot token.
                    if details.get("origin_account_kind") == "TG_USER":
                        details = {key: value for key, value in details.items() if not key.startswith("download_")}
                        if details.get("origin_account_id"):
                            details["account_id"] = details["origin_account_id"]
                    details_json = json.dumps(details, separators=(",", ":"))
                if provider in {"EXHENTAI", "EH_TORRENT"}:
                    details = json.loads(details_json or "{}")
                    details_json = json.dumps({key: value for key, value in details.items()
                        if key not in {"account_pool", "account_versions", "attempted_accounts", "account_id", "credential_revision"}},
                        separators=(",", ":"))
            if action in {'retry', 'restart'}:
                connection.execute('UPDATE download_jobs SET recovery_count = 0 WHERE id = ?', (job_id,))
            connection.execute(
                "UPDATE download_jobs SET state = ?, details_json = ?, error_code = NULL, error_message = NULL, "
                "lease_owner = NULL, lease_expires_at = NULL, retry_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (target, details_json, job_id),
            )
            if action in {"retry", "restart"} and target != "STOPPING" and provider != "CONVERSION":
                connection.execute(
                    "UPDATE queue_pack_intents SET pack_requested = ? WHERE task_id = "
                    "(SELECT task_id FROM download_jobs WHERE id = ?)",
                    (int(bool(params.get("pack_requested", bool(previous_pack[0]) if previous_pack else False))), job_id),
                )
            if action in {"retry", "restart"} and target != "STOPPING" and provider != "CONVERSION":
                connection.execute(
                    "UPDATE candidates SET status = 'APPROVED', filter_reason = '', updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND status IN ('FAILED', 'PROCESSING', 'NEEDS_INFO')", (candidate_id,),
                )
        elif action == "confirm-pages":
            # R104: the operator answered the preview-page count question for
            # this attempt. The answer is only valid for the numbers the queue
            # actually asked about -- a page reopened hours later must not
            # confirm a different mismatch.
            if state != DOWNLOAD_STATE_WAITING_CONFIRMATION:
                raise DownloadError("JOB_NOT_WAITING", "该任务没有在等待确认")
            wait = connection.execute(
                "SELECT wait_id, detail_json FROM queue_waits "
                "WHERE task_id = ? AND kind = 'operator_page_count' "
                "AND resolved_at IS NULL",
                (current["task_id"],),
            ).fetchone()
            if wait is None:
                raise DownloadError("WAIT_NOT_FOUND", "这条任务没有待确认的问题")
            asked = json.loads(wait[1])
            found, expected = asked.get("found"), asked.get("expected")
            if params.get("found") != found or params.get("expected") != expected:
                raise DownloadError("CONFIRMATION_STALE", "待确认的页数已变化，请刷新后重新确认")
            operator = str(params.get("operator") or "")
            connection.execute(
                "UPDATE queue_waits SET resolved_at = CURRENT_TIMESTAMP, resolved_by = ? "
                "WHERE wait_id = ?",
                (operator, wait[0]),
            )
            details = json.loads(details_json or "{}")
            details["page_count_override"] = {
                "found": found,
                "expected": expected,
                "by": operator,
            }
            connection.execute(
                "UPDATE download_jobs SET state = ?, details_json = ?, error_code = NULL, "
                "error_message = NULL, lease_owner = NULL, lease_expires_at = NULL, "
                "retry_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (DOWNLOAD_STATE_PENDING, json.dumps(details, separators=(",", ":")), job_id),
            )
        elif action == "ignore-pages":
            # R127: 「按实际页数继续」 for a job that already failed on the
            # mismatch -- with the strict policy, or on a deployment whose
            # policy is still strict, the same question ends the job instead
            # of parking it, and the detail page had nothing to offer.
            if provider != "TELEGRAPH":
                raise DownloadError(
                    "PROVIDER_UNSUPPORTED",
                    "只有预览页下载存在缺页问题",
                )
            if state not in (DOWNLOAD_STATE_WAITING_CONFIRMATION, DOWNLOAD_STATE_FAILED):
                raise DownloadError(
                    "JOB_NOT_WAITABLE",
                    "该任务没有缺页问题可以忽略",
                )
            wait = connection.execute(
                "SELECT wait_id, detail_json FROM queue_waits "
                "WHERE task_id = ? AND kind = 'operator_page_count' "
                "AND resolved_at IS NULL",
                (current["task_id"],),
            ).fetchone()
            operator = str(params.get("operator") or "")
            asked: dict = {}
            if wait is not None:
                connection.execute(
                    "UPDATE queue_waits SET resolved_at = CURRENT_TIMESTAMP, resolved_by = ? "
                    "WHERE wait_id = ?",
                    (operator, wait[0]),
                )
                asked = json.loads(wait[1] or "{}")
            details = json.loads(details_json or "{}")
            details["page_count_override"] = {
                **asked,
                "forced": True,
                "by": operator,
            }
            connection.execute(
                "UPDATE download_jobs SET state = ?, details_json = ?, error_code = NULL, "
                "error_message = NULL, lease_owner = NULL, lease_expires_at = NULL, "
                "retry_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (
                    DOWNLOAD_STATE_PENDING,
                    json.dumps(details, separators=(",", ":")),
                    job_id,
                ),
            )
            connection.execute(
                "UPDATE candidates SET status = 'APPROVED', filter_reason = '', "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'FAILED'",
                (candidate_id,),
            )
        elif action in {"cancel", "switch-source"}:
            if action == 'switch-source' and provider == 'CONVERSION':
                raise DownloadError('PROVIDER_UNSUPPORTED', '打包任务不能切换下载来源')
            if action == "cancel" and state == "STOPPING":
                replacement = connection.execute(
                    "SELECT operation_id FROM queue_operations WHERE task_id = ? "
                    "AND action = 'replace-account' AND status NOT IN ('COMPLETED', 'FAILED')",
                    (current["task_id"],),
                ).fetchone()
                if replacement is not None:
                    connection.execute("UPDATE queue_operations SET action = 'cancel', params_json = '{}' "
                                       "WHERE operation_id = ?", replacement)
                    connection.execute("UPDATE queue_tasks SET revision = revision + 1 WHERE task_id = ?", (current["task_id"],))
                    return {"job_id": job_id, "action": action, **task_snapshot(connection, job_id), "operation_id": replacement[0]}
            if state in {"COMPLETED", "CONVERSION_COMPLETED"}:
                raise DownloadError("JOB_ALREADY_COMPLETED", "已完成的任务无法取消或切源")
            if state in {"CANCELLED", "STOPPING"}:
                raise DownloadError("JOB_NOT_CANCELLABLE", "任务已取消或正在停止")
            if action == "switch-source" and params.get("provider") not in {"TELEGRAPH", "EXHENTAI"}:
                raise DownloadError("PROVIDER_UNSUPPORTED", "不支持切换到此下载来源")
            # Queued work has no running execution to stop, and neither has a job parked
            # on a question (R104). All other work keeps the slot until the
            # operation processor confirms cleanup.
            immediate = action == "cancel" and state in {
                "PENDING",
                "PAUSED",
                "CONVERSION_PENDING",
                DOWNLOAD_STATE_WAITING_CONFIRMATION,
            }
            if immediate and state == DOWNLOAD_STATE_WAITING_CONFIRMATION:
                connection.execute(
                    "UPDATE queue_waits SET resolved_at = CURRENT_TIMESTAMP, "
                    "resolved_by = 'cancel' WHERE task_id = ? AND resolved_at IS NULL",
                    (current["task_id"],),
                )
            if not immediate:
                operation_id = self._operation(connection, job_id, action, current, params)
            connection.execute(
                "UPDATE download_jobs SET state = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                ("CANCELLED" if immediate else "STOPPING", job_id),
            )
        else:
            raise DownloadError("ACTION_UNKNOWN", "未知任务命令")
        result = {"job_id": job_id, "action": action, **task_snapshot(connection, job_id)}
        if operation_id is not None:
            result["operation_id"] = operation_id
        if action == "priority":
            result["priority"] = params["priority"]
        return result

    @staticmethod
    def request_account_replacement(connection, job_id, current, *, stop_requested=False):
        """Persist a finite TG pool; True also requests active producer cancellation."""
        provider, raw = connection.execute("SELECT provider, details_json FROM download_jobs WHERE id = ?", (job_id,)).fetchone()
        details = json.loads(raw or "{}")
        pool = details.get("account_pool")
        if pool is None:
            pool = [row[0] for row in connection.execute(
                "SELECT account_id FROM external_accounts WHERE kind = ? AND enabled = 1 "
                "AND deleted_at IS NULL AND stop_operation_id IS NULL "
                "AND verified_credential_revision = credential_revision ORDER BY created_at, account_id",
                ("EH" if provider in {"EXHENTAI", "EH_TORRENT"} else "TG_USER",))]
        attempted = list(dict.fromkeys([*details.get("attempted_accounts", []), details.get("account_id")]))
        operation_id = QueueControl._operation(connection, job_id, "replace-account", current,
            {"account_pool": pool, "attempted_accounts": attempted, "stop_requested": stop_requested})
        connection.execute("UPDATE download_jobs SET state = 'STOPPING', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (job_id,))
        return operation_id

    @staticmethod
    def _operation(connection, job_id, action, current, params):
        if connection.execute(
            "SELECT 1 FROM queue_operations WHERE task_id = ? AND status NOT IN ('COMPLETED', 'FAILED')",
            (current['task_id'],),
        ).fetchone() is not None:
            raise DownloadError("OPERATION_IN_PROGRESS", "该任务已有未完成的收尾操作")
        operation_id = uuid4().hex
        connection.execute(
            "INSERT INTO queue_operations(operation_id, task_id, attempt_id, generation, "
            "legacy_job_id, candidate_id, action, params_json, resource_json, deadline_at) "
            "SELECT ?, task_id, ?, ?, id, candidate_id, ?, ?, details_json, "
            "datetime('now', ?) FROM download_jobs WHERE id = ?",
            (operation_id, current["attempt_id"], current["generation"], action,
             json.dumps(params, separators=(",", ":")),
             f"+{STOP_DEADLINE_SECONDS} seconds", job_id),
        )
        return operation_id
