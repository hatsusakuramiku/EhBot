"""R110: the two tables that only ever grew now have a bound.

Receipts are replay protection with a one-week useful life; terminal failures
that own no file are history nobody scrolls to. Completed work is untouched
because its row owns an artifact, and the retention window is a stored
preference (`queue_history_retention_days`, 0 = keep everything).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.archive.service import ArchiveSettingsService, ArchiveSettingsError
from app.config import Settings
from app.db.database import Database
from app.downloads.retention import purge_old_records


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


async def prepared(tmp_path: Path) -> tuple[Database, ArchiveSettingsService]:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")
    await database.initialize()
    return database, ArchiveSettingsService(database, settings.data_path)


def seed(database: Database) -> None:
    """One old failure, one old completion with a file, one recent failure."""
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        for index in (1, 2, 3):
            connection.execute(
                "INSERT INTO candidates(id, status) VALUES (?, 'APPROVED')", (index,)
            )
        connection.execute(
            "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state) "
            "VALUES (1, 'old-failed', 'TELEGRAPH', 'FAILED')"
        )
        connection.execute(
            "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state) "
            "VALUES (2, 'old-completed', 'TELEGRAPH', 'COMPLETED')"
        )
        connection.execute(
            "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state) "
            "VALUES (3, 'recent-failed', 'TELEGRAPH', 'FAILED')"
        )
        connection.execute(
            "INSERT INTO artifacts(job_id, artifact_type, path) VALUES (2, 'ARCHIVE', '/tmp/a.zip')"
        )
        connection.execute(
            "UPDATE download_jobs SET updated_at = datetime('now', '-400 days') WHERE id IN (1, 2)"
        )


@pytest.mark.asyncio
async def test_an_old_failure_without_a_file_is_removed_and_nothing_else(
    tmp_path: Path,
) -> None:
    database, _ = await prepared(tmp_path)
    seed(database)

    removed = purge_old_records(database, retention_days=180)

    assert removed["jobs"] == 1
    with database.connection() as connection:
        keys = [
            row[0]
            for row in connection.execute(
                "SELECT idempotency_key FROM download_jobs ORDER BY id"
            )
        ]
    # The completion owns a file and stays; the recent failure is inside the
    # window and stays too.
    assert keys == ["old-completed", "recent-failed"]


@pytest.mark.asyncio
async def test_zero_keeps_every_job(tmp_path: Path) -> None:
    database, _ = await prepared(tmp_path)
    seed(database)

    removed = purge_old_records(database, retention_days=0)

    assert removed["jobs"] == 0
    with database.connection() as connection:
        assert connection.execute("SELECT count(*) FROM download_jobs").fetchone()[0] == 3


@pytest.mark.asyncio
async def test_expired_receipts_go_and_recent_ones_stay(tmp_path: Path) -> None:
    database, _ = await prepared(tmp_path)
    with database.connection() as connection:
        connection.execute(
            "INSERT INTO work_versions(work_id, revision) VALUES ('w1', 1)"
        )
        connection.execute(
            "INSERT INTO work_command_receipts(idempotency_key, work_id, payload_hash, response_json, created_at) "
            "VALUES ('old', 'w1', 'h', '{}', datetime('now', '-30 days'))"
        )
        connection.execute(
            "INSERT INTO work_command_receipts(idempotency_key, work_id, payload_hash, response_json) "
            "VALUES ('new', 'w1', 'h', '{}')"
        )

    removed = purge_old_records(database, retention_days=180, receipt_days=7)

    assert removed["receipts"] == 1
    with database.connection() as connection:
        keys = [
            row[0]
            for row in connection.execute(
                "SELECT idempotency_key FROM work_command_receipts"
            )
        ]
    assert keys == ["new"]


@pytest.mark.asyncio
async def test_the_retention_window_is_a_validated_setting(tmp_path: Path) -> None:
    _, service = await prepared(tmp_path)

    assert await service.queue_concurrency() == (2, 500, 180)

    assert await service.save_queue_concurrency(
        concurrency=3, admission=250, retention=30
    ) == (3, 250, 30)

    with pytest.raises(ArchiveSettingsError) as caught:
        await service.save_queue_concurrency(
            concurrency=3, admission=250, retention=4000
        )
    assert caught.value.code == "QUEUE_RETENTION_INVALID"