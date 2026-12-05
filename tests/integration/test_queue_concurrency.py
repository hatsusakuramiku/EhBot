"""R109: more than one transfer at a time, and a ceiling on the backlog.

`local_available()` refused a second claim the moment any row was DOWNLOADING, so
one slow book held the whole queue; and nothing refused new work when the backlog
was already a week deep. Both are stored preferences on the 归档 tab.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.archive.service import ArchiveSettingsService, ArchiveSettingsError
from app.config import Settings
from app.db.database import Database
from app.downloads.models import (
    SETTING_DOWNLOAD_CONCURRENCY,
    SETTING_QUEUE_ADMISSION_LIMIT,
)
from app.downloads.service import DownloadError, DownloadService


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


async def prepared(tmp_path: Path, *, jobs: int) -> tuple[Database, DownloadService]:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")
    await database.initialize()
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        for index in range(1, jobs + 1):
            connection.execute(
                "INSERT INTO candidates(id, status) VALUES (?, 'APPROVED')", (index,)
            )
            connection.execute(
                "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, "
                "state, details_json) VALUES (?, ?, 'TELEGRAPH', 'PENDING', '{}')",
                (index, f"seed-{index}"),
            )
    return database, DownloadService(database, tmp_path / "work")


async def configure(database: Database, *, concurrency: int, admission: int) -> None:
    settings = make_settings(database.path.parent.parent)
    service = ArchiveSettingsService(database, settings.data_path)
    await service.save_queue_concurrency(
        concurrency=concurrency, admission=admission
    )


@pytest.mark.asyncio
async def test_the_pair_round_trips_and_refuses_nonsense(tmp_path: Path) -> None:
    database, _ = await prepared(tmp_path, jobs=1)
    settings = make_settings(tmp_path)
    service = ArchiveSettingsService(database, settings.data_path)

    # Defaults before anything is stored.
    assert await service.queue_concurrency() == (2, 500, 180)

    await service.save_queue_concurrency(concurrency=4, admission=0, retention=180)
    assert await service.queue_concurrency() == (4, 0, 180)

    with pytest.raises(ArchiveSettingsError) as caught:
        await service.save_queue_concurrency(concurrency=0, admission=10)
    assert caught.value.code == "QUEUE_CONCURRENCY_INVALID"
    with pytest.raises(ArchiveSettingsError) as caught:
        await service.save_queue_concurrency(concurrency=2, admission=-1)
    assert caught.value.code == "QUEUE_ADMISSION_INVALID"
    # A refused write leaves the stored pair alone.
    assert await service.queue_concurrency() == (4, 0, 180)


@pytest.mark.asyncio
async def test_claiming_stops_at_the_configured_concurrency(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path, jobs=3)
    await configure(database, concurrency=2, admission=500)

    first = service._claim_pending_job_sync()
    second = service._claim_pending_job_sync()
    assert first is not None and second is not None
    assert first["job_id"] != second["job_id"]
    # Two are DOWNLOADING now, so the third waits.
    assert service._claim_pending_job_sync() is None

    with database.connection() as connection:
        connection.execute(
            "UPDATE download_jobs SET state = 'WAITING_TORRENT' WHERE id = ?",
            (first["job_id"],),
        )
    assert service._claim_pending_job_sync() is not None


@pytest.mark.asyncio
async def test_the_admission_ceiling_refuses_new_work(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path, jobs=2)
    await configure(database, concurrency=2, admission=2)
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute("INSERT INTO candidates(id, status) VALUES (3, 'APPROVED')")

    with pytest.raises(DownloadError) as caught:
        await service.enqueue_telegraph_download(3)

    assert caught.value.code == "QUEUE_FULL"
    with database.connection() as connection:
        assert connection.execute(
            "SELECT count(*) FROM download_jobs"
        ).fetchone()[0] == 2
    # Zero disables the ceiling.
    await configure(database, concurrency=2, admission=0)
    assert (await service.enqueue_telegraph_download(3)).job_id > 0


@pytest.mark.asyncio
async def test_stop_cancels_the_deliveries_it_spawned(tmp_path: Path) -> None:
    """R109 made deliveries separate tasks; stopping must reach them.

    Cancelling the loop alone left an orphaned delivery with its session entry
    still active, so `WorkerSession.stop()` refused to close with
    WORKER_EXECUTIONS_STILL_RUNNING -- a real shutdown would have hit it.
    """
    database, service = await prepared(tmp_path, jobs=1)
    await configure(database, concurrency=2, admission=500)
    entered, cancelled = asyncio.Event(), []

    async def handle(job):
        entered.set()
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.append(job["job_id"])

    service._handle_job_unscoped = handle
    worker = asyncio.create_task(service._run_worker())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await service.stop()
        assert service._active_attempts == {}
        assert cancelled, "the spawned delivery was not cancelled"
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.asyncio
async def test_the_worker_runs_two_deliveries_at_once(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path, jobs=2)
    await configure(database, concurrency=2, admission=500)
    both, release = asyncio.Event(), asyncio.Event()
    seen: list[int] = []

    async def handle(job):
        seen.append(job["job_id"])
        if len(seen) >= 2:
            both.set()
        await release.wait()

    service._handle_job_unscoped = handle
    worker = asyncio.create_task(service._run_worker())
    try:
        await asyncio.wait_for(both.wait(), 5)
        assert len(seen) == 2
    finally:
        release.set()
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)