"""External qBittorrent is never stopped or deleted by EhBot."""

import asyncio
import sqlite3
from dataclasses import replace
from urllib.parse import parse_qsl

import httpx
import pytest

from app.downloads.execution import execution_scope
from app.downloads.service import DownloadService
from app.torrent.models import TorrentClientConfig
from app.torrent.service import TorrentService
from tests.integration.test_queue_control import database, observed, pending


DIGEST = "a" * 40


class Remote:
    def __init__(self):
        self.row = None
        self.hidden = False
        self.ambiguous = False
        self.deleted = []
        self.added = 0
        self.requests = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    async def request(self, request):
        self.requests.append((request.method, request.url.path))
        if request.url.path.endswith("/auth/login"):
            return httpx.Response(200, text="Ok.")
        if request.url.path.endswith("/torrents/info"):
            return httpx.Response(200, json=[] if self.hidden or self.row is None else [self.row])
        if request.url.path.endswith("/torrents/add"):
            self.added += 1
            self.entered.set()
            await self.release.wait()
            form = dict(parse_qsl(request.content.decode()))
            self.row = {"hash": DIGEST, "state": "downloading", "tags": form["tags"],
                        "progress": 0.1, "content_path": ""}
            if self.ambiguous:
                self.hidden = True
                raise httpx.ReadTimeout("controlled lost acknowledgement", request=request)
            return httpx.Response(200, text="Ok.")
        if request.url.path.endswith("/torrents/delete"):
            self.deleted.append(dict(parse_qsl(request.content.decode())))
            self.row = None
            return httpx.Response(200)
        return httpx.Response(404)


def services(database, tmp_path, remote, client):
    config = TorrentClientConfig("http://remote.invalid", "test-user", "test-password")

    async def configuration():
        return config

    with database.connection() as connection:
        connection.execute(
            "UPDATE candidates SET magnet_url = ?, torrent_hash = ? WHERE id = 1",
            (f"magnet:?xt=urn:btih:{DIGEST}", DIGEST),
        )
    torrent = TorrentService(
        database,
        tmp_path,
        config_provider=configuration,
        credentials_provider=None,
        client_http_client=client,
    )
    download = DownloadService(
        database,
        tmp_path,
        torrent_push=torrent.push_for_candidate,
        telegraph_preflight=lambda _: asyncio.sleep(0),
    )
    return download, torrent, config


@pytest.mark.asyncio
async def test_cancel_during_push_ends_locally_without_waiting_for_remote(database, tmp_path):
    remote = Remote()
    remote.release.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, _, _ = services(database, tmp_path, remote, client)
        job_id = pending(database, "EH_TORRENT")
        worker = asyncio.create_task(service._process_one())
        await asyncio.wait_for(remote.entered.wait(), 2)
        receipt = await service.command(
            job_id, "switch-source", provider="TELEGRAPH", **observed(database, job_id)
        )

        # The remote acknowledgement is still withheld; the stop must not wait
        # for it, and it must not issue a remote delete.
        assert await asyncio.wait_for(service.process_operations(), 2) == 1
        assert remote.deleted == []
        assert (await service.get_task(receipt["task_id"]))["status"] == "CANCELLED"
        with database.connection() as connection:
            assert connection.execute("SELECT count(*) FROM queue_remote_resources").fetchone()[0] == 0

        remote.release.set()
        await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancel_after_park_never_contacts_remote(database, tmp_path):
    remote = Remote()
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, _, _ = services(database, tmp_path, remote, client)
        job_id = pending(database, "EH_TORRENT")
        assert await service._process_one()
        remote.requests.clear()

        receipt = await service.command(job_id, "cancel", **observed(database, job_id))
        assert await service.process_operations() == 1

        assert (await service.get_task(receipt["task_id"]))["status"] == "CANCELLED"
        assert remote.requests == []
        assert remote.deleted == []
        with database.connection() as connection:
            assert connection.execute("SELECT count(*) FROM queue_remote_resources").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_lost_push_acknowledgement_fails_without_blocking_another_source(database, tmp_path):
    remote = Remote()
    remote.ambiguous = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, _, _ = services(database, tmp_path, remote, client)
        pending(database, "EH_TORRENT")
        assert await service._process_one()

        jobs = await service.list_jobs_for_candidate(1)
        assert jobs[0].state == "FAILED"
        assert service._queue_control.pending_operations() == []
        with database.connection() as connection:
            assert connection.execute("SELECT count(*) FROM queue_remote_resources").fetchone()[0] == 0
        assert (await service.enqueue_telegraph_download(1)).created
        assert remote.deleted == []


@pytest.mark.asyncio
async def test_foreign_tag_is_attached_when_the_payload_is_readable(database, tmp_path):
    payload = tmp_path / "foreign.zip"
    payload.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    remote = Remote()
    remote.row = {
        "hash": DIGEST,
        "state": "downloading",
        "tags": "another-application",
        "progress": 0.3,
        "content_path": str(payload),
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, _, _ = services(database, tmp_path, remote, client)
        pending(database, "EH_TORRENT")
        assert await service._process_one()

        jobs = await service.list_jobs_for_candidate(1)
        assert jobs[0].state == "WAITING_TORRENT"
        assert jobs[0].was_already_in_client is True
        assert remote.added == 0 and remote.deleted == []


@pytest.mark.asyncio
async def test_legacy_job_delivers_without_an_ownership_tag_or_resource_row(database, tmp_path):
    payload = tmp_path / "foreign.zip"
    payload.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    remote = Remote()
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, torrent, _ = services(database, tmp_path, remote, client)
        pending(database, "EH_TORRENT")
        assert await service._process_one()

        # Simulate a job created before remote-resource bookkeeping existed.
        with database.connection() as connection:
            connection.execute("DELETE FROM queue_remote_resources")
        remote.row.update(
            state="uploading", progress=1.0, tags="foreign",
            content_path=str(payload), size=payload.stat().st_size,
        )
        assert await torrent.poll_once() == 1

        jobs = await service.list_jobs_for_candidate(1)
        assert jobs[0].state == "COMPLETED"
        assert jobs[0].artifact_path is not None
        assert remote.deleted == []


@pytest.mark.asyncio
async def test_changed_instance_in_a_resource_row_blocks_progress(database, tmp_path):
    remote = Remote()
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, torrent, config = services(database, tmp_path, remote, client)
        pending(database, "EH_TORRENT")
        assert await service._process_one()

        async def replacement_config():
            return replace(config, base_url="http://other-instance.invalid")

        torrent._config_provider = replacement_config
        assert await torrent.poll_once() == 1

        jobs = await service.list_jobs_for_candidate(1)
        assert jobs[0].state == "FAILED"
        assert jobs[0].error_code == "REMOTE_INSTANCE_CHANGED"
        with database.connection() as connection:
            assert connection.execute("SELECT count(*) FROM artifacts").fetchone()[0] == 0
        assert remote.deleted == []


@pytest.mark.asyncio
async def test_reclaim_after_push_before_park_requeues_without_remote_delete(database, tmp_path):
    remote = Remote()
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote.request)) as client:
        service, torrent, _ = services(database, tmp_path, remote, client)
        pending(database, "EH_TORRENT")
        original = service._claim_pending_job_sync()
        with execution_scope(database.path, original):
            await torrent.push_for_candidate(1)
        with database.connection() as connection:
            connection.execute(
                "UPDATE download_jobs SET lease_expires_at = datetime('now', '-1 minute')"
            )

        restarted, _, _ = services(database, tmp_path, remote, client)
        assert await restarted.reclaim_expired_leases() == 1
        jobs = await restarted.list_jobs_for_candidate(1)
        assert jobs[0].state == "PENDING"
        with database.connection() as connection:
            assert connection.execute("SELECT count(*) FROM queue_remote_resources").fetchone()[0] == 0
        assert remote.added == 1 and remote.deleted == []

        payload = tmp_path / "reused.zip"
        payload.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        remote.row["content_path"] = str(payload)
        # R108: the requeue carries a backoff; this test is about reusing the
        # existing seed, not about the wait.
        with database.connection() as connection:
            connection.execute("UPDATE download_jobs SET retry_at = NULL")
        assert await restarted._process_one()
        jobs = await restarted.list_jobs_for_candidate(1)
        assert jobs[0].state == "WAITING_TORRENT"
        assert jobs[0].was_already_in_client is True
        assert remote.added == 1 and remote.deleted == []


def test_legacy_remote_resource_rows_do_not_block_requeue(database, tmp_path):
    service = DownloadService(database, tmp_path)
    job_id = pending(database, "EH_TORRENT")
    original = service._claim_pending_job_sync()
    with database.connection() as connection:
        connection.execute(
            "INSERT INTO queue_remote_resources(resource_id, task_id, attempt_id, legacy_job_id, "
            "instance_url, digest, ownership_tag, ownership, status) "
            "VALUES('interrupted', ?, ?, ?, 'http://remote.invalid', ?, 'owned-tag', 'UNKNOWN', 'INTENDED')",
            (original["task_id"], original["attempt_id"], job_id, DIGEST),
        )
        connection.execute("UPDATE download_jobs SET state = 'PENDING' WHERE id = ?", (job_id,))
        assert connection.execute("SELECT state FROM download_jobs WHERE id = ?", (job_id,)).fetchone()[0] == "PENDING"
