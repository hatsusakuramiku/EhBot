"""Physical cleanup must finish before a durable stop releases the work slot."""
import asyncio

import pytest

from app.downloads.queue import task_snapshot
from app.downloads.service import DownloadError, DownloadService
from app.torrent.service import PROVIDER_NAME
from tests.integration.test_queue_control import database, observed, pending


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["cancel", "switch-source"])
async def test_stop_waits_for_provider_cleanup_before_releasing_slot(database, tmp_path, action):
    entered, cancelling, release, exited = (asyncio.Event() for _ in range(4))

    async def download(candidate_id):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelling.set()
            await release.wait()
            exited.set()

    service = DownloadService(database, tmp_path, exhentai_download=download,
                              telegraph_preflight=lambda _: asyncio.sleep(0))
    job_id = pending(database, "EXHENTAI")
    worker = asyncio.create_task(service._process_one())
    await asyncio.wait_for(entered.wait(), 2)
    params = {"provider": "TELEGRAPH"} if action == "switch-source" else {}
    receipt = await service.command(job_id, action, **observed(database, job_id), **params)
    operation = asyncio.create_task(service.process_operations())
    await asyncio.wait_for(cancelling.wait(), 2)
    try:
        assert not operation.done() and not exited.is_set()
        with pytest.raises(DownloadError) as error:
            await service.enqueue_telegraph_download(1)
        assert error.value.code == "WORK_SLOT_OCCUPIED"
        with database.connection() as c:
            assert c.execute("SELECT state FROM download_jobs WHERE id = ?", (job_id,)).fetchone()[0] == "STOPPING"
    finally:
        release.set()
        await asyncio.gather(worker, operation)
    assert operation.result() == 1 and worker.result() is True and exited.is_set()
    task = await service.get_task(receipt["task_id"])
    assert task["status"] == "CANCELLED"
    assert task["operations"][0]["status"] == "COMPLETED"
    if action == "switch-source":
        with database.connection() as c:
            assert c.execute("SELECT state FROM download_jobs WHERE provider = 'TELEGRAPH'").fetchone()[0] == "PENDING"
    assert await service.process_operations() == 0


@pytest.mark.asyncio
async def test_torrent_switch_source_does_not_depend_on_remote_stop(database, tmp_path):
    service = DownloadService(database, tmp_path, telegraph_preflight=lambda _: asyncio.sleep(0))
    job_id = pending(database, "EH_TORRENT")
    service._claim_pending_job_sync()
    service._park_job_sync(job_id, {"hash": "a" * 40})
    receipt = await service.command(job_id, "switch-source", provider="TELEGRAPH", **observed(database, job_id))
    assert await service.process_operations() == 1
    snapshot = await service.get_task(receipt["task_id"])
    assert snapshot["status"] == "CANCELLED"
    assert snapshot["operations"][0]["status"] == "COMPLETED"
    with database.connection() as c:
        assert c.execute("SELECT state FROM download_jobs WHERE provider = 'TELEGRAPH'").fetchone()[0] == "PENDING"
        assert c.execute("SELECT count(*) FROM queue_remote_resources").fetchone()[0] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("action,expected", [("retry", "PENDING"), ("cancel", "CANCELLED")])
async def test_historical_stopping_torrent_finishes_locally(database, tmp_path, action, expected):
    """A durable old stop must not stay pending on a remote seed forever."""
    service = DownloadService(database, tmp_path)
    job_id = pending(database, PROVIDER_NAME)
    service._claim_pending_job_sync()
    service._park_job_sync(job_id, {"hash": "a" * 40})
    with database.connection() as connection:
        current = task_snapshot(connection, job_id)
        connection.execute(
            "INSERT INTO queue_remote_resources(resource_id, task_id, attempt_id, legacy_job_id, "
            "instance_url, digest, ownership_tag, ownership, status) "
            "VALUES('legacy', ?, ?, ?, 'http://old.invalid', ?, 'old-tag', 'UNKNOWN', 'INTENDED')",
            (current["task_id"], current["attempt_id"], job_id, "a" * 40),
        )
        operation_id = service._queue_control._operation(
            connection, job_id, action, current, {},
        )
        connection.execute("UPDATE download_jobs SET state = 'STOPPING' WHERE id = ?", (job_id,))

    assert await service.process_operations() == 1

    with database.connection() as connection:
        state, details = connection.execute(
            "SELECT state, details_json FROM download_jobs WHERE id = ?", (job_id,)
        ).fetchone()
        assert state == expected
        if action == "retry":
            assert details == "{}"
        assert connection.execute(
            "SELECT status FROM queue_operations WHERE operation_id = ?", (operation_id,)
        ).fetchone() == ("COMPLETED",)
        assert connection.execute("SELECT count(*) FROM queue_remote_resources").fetchone() == (0,)


@pytest.mark.asyncio
async def test_successor_enqueue_failure_rolls_back_slot_and_operation(database, tmp_path):
    service = DownloadService(database, tmp_path, telegraph_preflight=lambda _: asyncio.sleep(0))
    job_id = pending(database, "EXHENTAI")
    service._claim_pending_job_sync()
    receipt = await service.command(job_id, "switch-source", provider="TELEGRAPH", **observed(database, job_id))
    with database.connection() as c:
        c.execute("CREATE TRIGGER injected_queue_failure BEFORE INSERT ON download_jobs "
                  "WHEN NEW.provider = 'TELEGRAPH' BEGIN SELECT RAISE(ABORT, 'injected'); END")
    assert await service.process_operations() == 0
    task = await service.get_task(receipt["task_id"])
    assert task["status"] == "STOPPING" and task["operations"][0]["status"] == "PENDING"
    with database.connection() as c:
        assert c.execute("SELECT count(*) FROM download_jobs").fetchone()[0] == 1
        c.execute("DROP TRIGGER injected_queue_failure")
        # R108: a failed attempt backs off, so the retry is not due yet. This
        # test is about the rollback, not the wait.
        c.execute("UPDATE queue_operations SET next_retry_at = NULL")
    assert await service.process_operations() == 1


@pytest.mark.asyncio
async def test_worker_shutdown_cannot_cancel_already_running_producer_cleanup(database, tmp_path):
    entered, cleaning, release, exited, interrupted = (asyncio.Event() for _ in range(5))

    async def download(candidate_id):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                interrupted.set()
                raise
            exited.set()

    service = DownloadService(database, tmp_path, exhentai_download=download)
    job_id = pending(database, "EXHENTAI")
    worker = asyncio.create_task(service._process_one())
    operation = None
    try:
        await asyncio.wait_for(entered.wait(), 3)
        await service.command(job_id, "cancel", **observed(database, job_id))
        operation = asyncio.create_task(service.process_operations())
        await asyncio.wait_for(cleaning.wait(), 3)
        worker.cancel()
        done, _ = await asyncio.wait({worker, operation}, timeout=0.05)
        assert not done and not interrupted.is_set() and not exited.is_set()
        assert service._active_attempts
        with database.connection() as connection:
            assert connection.execute("SELECT state FROM download_jobs WHERE id = ?", (job_id,)).fetchone() == ("STOPPING",)
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(worker, *([operation] if operation else []), return_exceptions=True), 5)
    assert worker.cancelled() and exited.is_set() and not interrupted.is_set()
    assert operation.result() == 1 and service._active_attempts == {}
