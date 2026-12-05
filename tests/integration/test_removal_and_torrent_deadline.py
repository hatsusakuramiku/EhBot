"""R113: a removal that cannot finish, and a seed that never arrives, both end.

Two states had no exit. A removal whose files stayed locked kept status PENDING
for ever -- every guard read 「removal in progress」 and the work could not be
re-added -- and a `WAITING_TORRENT` job whose swarm never appeared waited
indefinitely.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from app.config import Settings
from app.db.database import Database
from app.downloads.archived import REMOVAL_MAX_ATTEMPTS, ArchivedWorkError, ArchivedWorkService
from app.torrent.models import torrent_wait_deadline_hours
from app.torrent.service import TorrentService


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


async def prepared(tmp_path: Path) -> Database:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")
    await database.initialize()
    return database


def seed_removal(database: Database, *, status: str = "PENDING", attempts: int = 0) -> str:
    with database.connection() as connection:
        connection.execute("INSERT INTO candidates(id, status) VALUES (1, 'FAILED')")
        connection.execute(
            "INSERT INTO queue_removals(removal_id, candidate_id, delete_files, "
            "purge_candidate, targets_json, directories_json, task_ids_json, status, attempts) "
            "VALUES ('r1', 1, 1, 0, '[]', '[]', '[]', ?, ?)",
            (status, attempts),
        )
    return "r1"


def removal(database: Database) -> tuple:
    with database.connection() as connection:
        return connection.execute(
            "SELECT status, attempts, next_retry_at, last_error FROM queue_removals "
            "WHERE removal_id = 'r1'"
        ).fetchone()


@pytest.mark.asyncio
async def test_a_failed_removal_backs_off_instead_of_retrying_every_pass(
    tmp_path: Path,
) -> None:
    database = await prepared(tmp_path)
    seed_removal(database)
    service = ArchivedWorkService(database, tmp_path / "library", tmp_path / "work")

    async def refuse(targets):
        return [], [str(target[0]) for target in targets]

    service._delete_targets = refuse  # type: ignore[method-assign]
    async def no_roots():
        return []

    service._roots = no_roots  # type: ignore[method-assign]
    with database.connection() as connection:
        connection.execute(
            "UPDATE queue_removals SET targets_json = ? WHERE removal_id = 'r1'",
            (json.dumps([["C:/a.zip", "C:/"]]),),
        )

    await service.process_removals()

    status, attempts, retry_at, last_error = removal(database)
    assert (status, attempts) == ("PENDING", 1)
    assert retry_at is not None
    assert last_error and "1" in last_error


@pytest.mark.asyncio
async def test_the_last_attempt_is_terminal(tmp_path: Path) -> None:
    database = await prepared(tmp_path)
    seed_removal(database, attempts=REMOVAL_MAX_ATTEMPTS - 1)
    service = ArchivedWorkService(database, tmp_path / "library", tmp_path / "work")

    async def refuse(targets):
        return [], [str(target[0]) for target in targets]

    service._delete_targets = refuse  # type: ignore[method-assign]
    async def no_roots():
        return []

    service._roots = no_roots  # type: ignore[method-assign]
    with database.connection() as connection:
        connection.execute(
            "UPDATE queue_removals SET targets_json = ? WHERE removal_id = 'r1'",
            (json.dumps([["C:/a.zip", "C:/"]]),),
        )

    await service.process_removals()

    status, attempts, retry_at, _ = removal(database)
    assert status == "FAILED"
    assert attempts == REMOVAL_MAX_ATTEMPTS
    # No next retry: the row is done failing, and the guards that ask about
    # 「removal in progress」 no longer count it.
    assert retry_at is None


@pytest.mark.asyncio
async def test_an_operator_can_put_a_failed_removal_back(tmp_path: Path) -> None:
    database = await prepared(tmp_path)
    seed_removal(database, status="FAILED", attempts=REMOVAL_MAX_ATTEMPTS)
    service = ArchivedWorkService(database, tmp_path / "library", tmp_path / "work")

    result = await service.retry_removal("r1")

    assert result["status"] == "PENDING"
    status, attempts, retry_at, last_error = removal(database)
    # The history is kept: a manual retry is a decision, not a reset.
    assert (status, attempts, retry_at, last_error) == ("PENDING", REMOVAL_MAX_ATTEMPTS, None, None)

    with pytest.raises(ArchivedWorkError) as caught:
        await service.retry_removal("nope")
    assert caught.value.code == "REMOVAL_NOT_FOUND"


def seed_waiting_job(database: Database, *, age_hours: int) -> None:
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute("INSERT INTO candidates(id, status) VALUES (1, 'PROCESSING')")
        connection.execute(
            "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state, details_json) "
            "VALUES (1, 'seed-1', 'EH_TORRENT', 'WAITING_TORRENT', '{}')"
        )
        connection.execute(
            "UPDATE download_jobs SET updated_at = datetime('now', ?) WHERE id = 1",
            (f"-{age_hours} hours",),
        )


@pytest.mark.asyncio
async def test_a_waiting_torrent_past_the_deadline_fails_and_frees_the_candidate(
    tmp_path: Path,
) -> None:
    assert torrent_wait_deadline_hours() == 168
    database = await prepared(tmp_path)
    seed_waiting_job(database, age_hours=200)
    service = TorrentService(database, tmp_path / "work", config_provider=lambda: None, credentials_provider=lambda: None)

    expired = service._expire_overdue_waiting_sync()

    assert expired == [{"job_id": 1, "candidate_id": 1}]
    with database.connection() as connection:
        job = connection.execute(
            "SELECT state, error_code FROM download_jobs WHERE id = 1"
        ).fetchone()
        candidate = connection.execute(
            "SELECT status FROM candidates WHERE id = 1"
        ).fetchone()
    assert job == ("FAILED", "TORRENT_EXPIRED")
    assert candidate == ("APPROVED",)


@pytest.mark.asyncio
async def test_a_young_waiting_torrent_is_left_alone(tmp_path: Path) -> None:
    database = await prepared(tmp_path)
    seed_waiting_job(database, age_hours=3)
    service = TorrentService(database, tmp_path / "work", config_provider=lambda: None, credentials_provider=lambda: None)

    assert service._expire_overdue_waiting_sync() == []
    with database.connection() as connection:
        assert connection.execute(
            "SELECT state FROM download_jobs WHERE id = 1"
        ).fetchone()[0] == "WAITING_TORRENT"


def test_the_deadline_can_be_switched_off(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TORRENT_WAIT_DEADLINE_HOURS", "0")
    assert torrent_wait_deadline_hours() == 0
    monkeypatch.setenv("TORRENT_WAIT_DEADLINE_HOURS", "not-a-number")
    assert torrent_wait_deadline_hours() == 168