"""Admission limits include unresolved pushes and real cancellation cleanup."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app.downloads.service import DownloadService
from app.downloads.worker import WorkerSession
from app.conversion.service import ConversionService
from tests.integration.test_account_lifecycle import pending
from tests.integration.test_artifact_pipeline import prepare


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['DOWNLOAD', 'PACK'])
async def test_concurrent_claimers_share_one_local_slot(tmp_path, kind):
    db, _, _ = await prepare(tmp_path)
    with db.connection() as c:
        # R109: the slot count is a setting now. This test is about the *shared*
        # slot -- two claimers, one transfer -- so it pins the number at one.
        if kind == 'DOWNLOAD':
            c.execute("INSERT INTO archive_settings(key, value) "
                      "VALUES('download_concurrency', '1')")
        c.execute("INSERT INTO candidates(id, status) VALUES(2, 'APPROVED'), (3, 'APPROVED')")
        for work_id in (2, 3):
            c.execute('INSERT INTO download_jobs(candidate_id, idempotency_key, provider, state, details_json) VALUES(?, ?, ?, ?, ?)',
                (work_id, f'fixture-{work_id}', 'TELEGRAPH' if kind == 'DOWNLOAD' else 'CONVERSION',
                 'PENDING' if kind == 'DOWNLOAD' else 'CONVERSION_PENDING', '{"refile":true}'))
    service = DownloadService(db, tmp_path / 'work') if kind == 'DOWNLOAD' else ConversionService(db, tmp_path / 'work', tmp_path / 'library')
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(lambda _: service._claim_pending_job_sync(), range(2)))
    assert sum(result is not None for result in results) == 1


@pytest.mark.asyncio
async def test_torrent_budget_defaults_to_three_without_blocking_other_sources(tmp_path):
    db, _, _ = await prepare(tmp_path)
    first, second, third, fourth = (
        pending(db, 'EH_TORRENT', candidate_id) for candidate_id in (2, 3, 4, 5)
    )
    downloads = DownloadService(db, tmp_path / 'work')
    # Three parked/active EH jobs may coexist. The fourth waits, but adding a
    # non-torrent source still advances because the remote bound is scoped to
    # EH_TORRENT rather than the whole queue.
    claimed = []
    for _ in range(3):
        job = downloads._claim_pending_job_sync()
        claimed.append(job['job_id'])
        with db.connection() as c:
            c.execute("UPDATE download_jobs SET state = 'WAITING_TORRENT' WHERE id = ?", (job['job_id'],))
    assert claimed == [first, second, third]
    assert downloads._claim_pending_job_sync() is None
    preview = pending(db, 'TELEGRAPH', 6)
    assert downloads._claim_pending_job_sync()['job_id'] == preview
    with db.connection() as c:
        c.execute("UPDATE download_jobs SET state = 'WAITING_TORRENT' WHERE id = ?", (preview,))
        c.execute("UPDATE download_jobs SET state = 'FAILED' WHERE id = ?", (third,))
    assert downloads._claim_pending_job_sync()['job_id'] == fourth


@pytest.mark.asyncio
async def test_torrent_budget_reads_the_runtime_setting(tmp_path):
    db, _, _ = await prepare(tmp_path)
    downloads = DownloadService(db, tmp_path / 'work')
    first, second, third = (pending(db, 'EH_TORRENT', candidate_id) for candidate_id in (2, 3, 4))
    with db.connection() as c:
        c.execute("INSERT INTO archive_settings(key, value) VALUES('torrent_concurrency', '2')")
    claimed = []
    for _ in range(2):
        job = downloads._claim_pending_job_sync()
        claimed.append(job['job_id'])
        with db.connection() as c:
            c.execute("UPDATE download_jobs SET state = 'WAITING_TORRENT' WHERE id = ?", (job['job_id'],))
    assert claimed == [first, second]
    assert downloads._claim_pending_job_sync() is None
    with db.connection() as c:
        c.execute("UPDATE archive_settings SET value = '3' WHERE key = 'torrent_concurrency'")
    assert downloads._claim_pending_job_sync()['job_id'] == third


def _blocked_transfer(downloads, entered, cleaning, release):
    """Hold one delivery inside the provider boundary.

    R103 removed the Bot API client this test used to stub, and the point here is
    the *slot*: the worker must keep it while a real execution is still cleaning
    up. Patching the dispatch keeps that shape without a provider.
    """
    async def handle(job):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()

    downloads._handle_job_unscoped = handle
    return downloads


@pytest.mark.asyncio
async def test_local_slot_retained_through_actual_stop_cleanup(tmp_path):
    db, _, work_id = await prepare(tmp_path)
    with db.connection() as c:
        # The contract under test is that a stopped-but-not-cleaned attempt keeps
        # *its* slot; one slot makes that observable (R109 made it a setting).
        c.execute("INSERT INTO archive_settings(key, value) "
                  "VALUES('download_concurrency', '1')")
    session = WorkerSession(db)
    await session.start()
    entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    downloads = _blocked_transfer(DownloadService(db, tmp_path / 'work'),
                                  entered, cleaning, release)
    job_id = await downloads.enqueue_exhentai_download(work_id, redownload=True)
    worker = asyncio.create_task(downloads._process_one())
    stopping = None
    try:
        await asyncio.wait_for(entered.wait(), 3)
        second = pending(db, 'TELEGRAPH', 2)
        downloads._queue_control.internal_command(job_id.job_id, 'cancel')
        stopping = asyncio.create_task(downloads.process_operations())
        await asyncio.wait_for(cleaning.wait(), 3)
        assert downloads._claim_pending_job_sync() is None
        with pytest.raises(RuntimeError, match='WORKER_EXECUTIONS_STILL_RUNNING'):
            await session.stop()
        assert session._lock_file is not None
    finally:
        release.set()
        if not worker.done():
            worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        if stopping is not None:
            await stopping
        await session.stop()
    assert downloads._claim_pending_job_sync()['job_id'] == second


@pytest.mark.asyncio
async def test_exhausted_torrent_recovery_fails_locally(tmp_path):
    db, _, _ = await prepare(tmp_path)
    job_id = pending(db, 'EH_TORRENT', 2)
    session = WorkerSession(db)
    await session.start()
    downloads = DownloadService(db, tmp_path / 'work')
    try:
        job = downloads._claim_pending_job_sync()
        with db.connection() as c:
            c.execute("INSERT INTO queue_remote_resources(resource_id, task_id, attempt_id, legacy_job_id, "
                      "instance_url, digest, ownership_tag, ownership, status) "
                      "VALUES('stale', ?, ?, ?, 'https://qb.invalid', ?, 'fixture-tag', 'UNKNOWN', 'INTENDED')",
                      (job['task_id'], job['attempt_id'], job_id, 'b' * 40))
            c.execute("UPDATE download_jobs SET recovery_count = 3, lease_expires_at = datetime('now', '-1 minute') WHERE id = ?", (job_id,))
        assert await downloads.reclaim_expired_leases() == 1
        assert downloads._queue_control.pending_operations() == []
        with db.connection() as c:
            assert c.execute('SELECT state, error_code, recovery_count FROM download_jobs WHERE id = ?', (job_id,)).fetchone() == (
                'FAILED', 'WORKER_RECOVERY_EXHAUSTED', 4)
            assert c.execute('SELECT count(*) FROM queue_remote_resources').fetchone()[0] == 0
    finally:
        await session.stop()
