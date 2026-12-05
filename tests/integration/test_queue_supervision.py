"""R108: a stopping job must be able to end, and a crash loop must slow down.

Four dead ends made a task un-editable: an operation that failed kept its
PENDING status and retried once a second forever, `OPERATION_IN_PROGRESS`
refused every later command on the task, and nothing wrote FAILED. The
recovery budget was three interruptions, but it was spent in three seconds.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.config import Settings
from app.db.database import Database
from app.downloads.queue import (
    MAX_OPERATION_ATTEMPTS,
    QueueControl,
    STOP_DEADLINE_SECONDS,
)
from app.downloads.service import DownloadService


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


async def prepared(
    tmp_path: Path, *, state: str = "STOPPING"
) -> tuple[Database, DownloadService, int]:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")
    await database.initialize()
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute("INSERT INTO candidates(id, status) VALUES (1, 'PROCESSING')")
        connection.execute(
            "INSERT INTO candidate_approvals(candidate_id, evidence) VALUES (1, 'fixture')"
        )
        # Seeded in its target state: `queue_stopping_guard` deliberately refuses
        # to move a STOPPING job anywhere without a confirmed operation, so a
        # fixture that wants PENDING or DOWNLOADING must start there.
        connection.execute(
            "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, "
            "state, details_json) VALUES (1, 'seed-1', 'TELEGRAPH', ?, '{}')",
            (state,),
        )
        if state == "STOPPING":
            connection.execute(
                "INSERT INTO queue_operations(operation_id, task_id, attempt_id, generation, "
                "legacy_job_id, candidate_id, action, params_json, resource_json, deadline_at) "
                "SELECT 'op-1', t.task_id, t.current_attempt_id, t.generation, j.id, "
                "j.candidate_id, 'cancel', '{}', '{}', datetime('now', ?) "
                "FROM download_jobs j JOIN queue_tasks t ON t.task_id = j.task_id "
                "WHERE j.id = 1",
                (f"+{STOP_DEADLINE_SECONDS} seconds",),
            )
    return database, DownloadService(database, tmp_path / "work"), 1


def operation(database: Database) -> tuple:
    with database.connection() as connection:
        return connection.execute(
            "SELECT status, attempts, next_retry_at, error_code FROM queue_operations "
            "WHERE operation_id = 'op-1'"
        ).fetchone()


def job(database: Database) -> tuple:
    with database.connection() as connection:
        return connection.execute(
            "SELECT state, error_code FROM download_jobs WHERE id = 1"
        ).fetchone()


@pytest.mark.asyncio
async def test_a_failed_attempt_backs_off_instead_of_retrying_every_second(
    tmp_path: Path,
) -> None:
    database, _, _ = await prepared(tmp_path)
    control = QueueControl(database)

    control.operation_error("op-1", "STOP_NOT_CONFIRMED")

    status, attempts, retry_at, code = operation(database)
    assert (status, attempts, code) == ("PENDING", 1, "STOP_NOT_CONFIRMED")
    assert retry_at is not None
    # Not due yet, so the one-second processor leaves it alone.
    assert control.pending_operations() == []
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute(
            "UPDATE queue_operations SET next_retry_at = datetime('now', '-1 second') "
            "WHERE operation_id = 'op-1'"
        )
    assert [entry["operation_id"] for entry in control.pending_operations()] == ["op-1"]


@pytest.mark.asyncio
async def test_the_fifth_failure_is_recorded_and_unblocks_the_task(
    tmp_path: Path,
) -> None:
    database, _, _ = await prepared(tmp_path)
    control = QueueControl(database)

    for _ in range(MAX_OPERATION_ATTEMPTS):
        control.operation_error("op-1", "STOP_NOT_CONFIRMED")

    status, attempts, _, code = operation(database)
    assert status == "FAILED"
    assert attempts == MAX_OPERATION_ATTEMPTS
    assert code == "STOP_NOT_CONFIRMED"
    # A FAILED operation no longer counts as 「进行中」: the task can be edited
    # again instead of being frozen by a stop that cannot finish.
    with database.connection() as connection:
        assert connection.execute(
            "SELECT count(*) FROM queue_operations WHERE task_id = "
            "(SELECT task_id FROM download_jobs WHERE id = 1) "
            "AND status NOT IN ('COMPLETED', 'FAILED')"
        ).fetchone()[0] == 0


@pytest.mark.asyncio
async def test_a_deadline_gives_up_and_frees_the_slot(tmp_path: Path) -> None:
    database, service, _ = await prepared(tmp_path)
    with database.connection() as connection:
        connection.execute(
            "UPDATE queue_operations SET deadline_at = datetime('now', '-1 second')"
        )

    expired = await service.process_operations()
    assert expired == 0  # nothing left to run; the deadline pass ran first

    assert job(database) == (
        "CANCELLED",
        "STOP_UNCONFIRMED",
    )
    status, _, _, code = operation(database)
    assert (status, code) == ("FAILED", "STOP_UNCONFIRMED")
    with database.connection() as connection:
        assert connection.execute(
            "SELECT status FROM candidates WHERE id = 1"
        ).fetchone()[0] == "APPROVED"
        # The work slot is free again: nothing blocks a new task.
        assert connection.execute(
            "SELECT count(*) FROM queue_tasks WHERE kind = 'DOWNLOAD' "
            "AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED', 'REMOVED')"
        ).fetchone()[0] == 0


@pytest.mark.asyncio
async def test_an_operator_can_release_a_stuck_stop(tmp_path: Path) -> None:
    database, service, job_id = await prepared(tmp_path)

    released = await service.release_job(job_id, operator="admin")

    assert released["action"] == "release"
    assert job(database) == ("CANCELLED", "FORCE_RELEASED")
    status, _, _, code = operation(database)
    assert (status, code) == ("FAILED", "FORCE_RELEASED")
    with database.connection() as connection:
        # The revision moved, so a page open from before the release cannot act
        # on the old state.
        assert connection.execute(
            "SELECT revision FROM queue_tasks WHERE legacy_job_id = 1"
        ).fetchone()[0] >= 2


@pytest.mark.asyncio
async def test_releasing_a_job_that_is_not_stopping_is_refused(tmp_path: Path) -> None:
    database, service, job_id = await prepared(tmp_path, state="PENDING")

    with pytest.raises(Exception) as caught:
        await service.release_job(job_id, operator="admin")

    assert getattr(caught.value, "code", "") == "JOB_NOT_STOPPING"


@pytest.mark.asyncio
async def test_an_interrupted_job_waits_before_it_is_claimed_again(
    tmp_path: Path,
) -> None:
    database, service, _ = await prepared(tmp_path, state="DOWNLOADING")
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute(
            "UPDATE download_jobs SET lease_expires_at = datetime('now', '-5 minutes') "
            "WHERE id = 1"
        )

    assert await service.reclaim_expired_leases() == 1
    with database.connection() as connection:
        state, retry_at = connection.execute(
            "SELECT state, retry_at FROM download_jobs WHERE id = 1"
        ).fetchone()
    assert state == "PENDING"
    assert retry_at is not None
    # Still inside its backoff, so the worker does not hand it out again.
    assert service._claim_pending_job_sync() is None
    with database.connection() as connection:
        connection.execute(
            "UPDATE download_jobs SET retry_at = datetime('now', '-1 second') WHERE id = 1"
        )
    assert service._claim_pending_job_sync() is not None


@pytest.mark.asyncio
async def test_a_delivery_records_one_step_with_its_outcome(tmp_path: Path) -> None:
    database, service, _ = await prepared(tmp_path, state="PENDING")

    assert await service._process_one() is True

    with database.connection() as connection:
        row = connection.execute(
            "SELECT step, status, started_at, finished_at FROM queue_steps"
        ).fetchone()
    assert row[0] == "transfer"
    # The telegraph service is not configured here, so the delivery failed --
    # the step says so, which is the point of recording it.
    assert row[1] == "FAILED"
    assert row[3] is not None