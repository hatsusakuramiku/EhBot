"""R111: the process's background loops are owned, restart, and can be seen.

Six services each used to spawn their own tasks. Three logged and continued, one
let the task die silently, and none could be asked about from outside the
process. `Supervisor` gives them one registry: a crash is logged once and the
loop restarts after a backoff, a deliberate stop is recorded as such, and
`/api/v1/runtime` reports every job.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.runtime.supervisor import BACKOFF_SECONDS, Supervisor


@pytest.mark.asyncio
async def test_a_crashing_job_is_restarted_with_a_backoff() -> None:
    supervisor = Supervisor()
    starts: list[float] = []

    async def crashing() -> None:
        starts.append(asyncio.get_running_loop().time())
        raise RuntimeError("boom")

    task = supervisor.spawn("crasher", crashing)
    await asyncio.sleep(0.05)

    # Still running: the first crash schedules a retry instead of ending the job.
    assert not task.done()
    status = supervisor.status()["jobs"][0]
    assert status["name"] == "crasher"
    assert status["state"] == "backoff"
    assert status["failures"] >= 1
    assert status["last_error"] == "RuntimeError: boom"
    assert status["retry_in_seconds"] == float(BACKOFF_SECONDS[0])

    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_deliberate_stop_is_not_recorded_as_a_failure() -> None:
    supervisor = Supervisor()

    async def forever() -> None:
        await asyncio.sleep(30)

    task = supervisor.spawn("idle", forever)
    await asyncio.sleep(0.02)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    status = supervisor.status()["jobs"][0]
    assert status["state"] == "stopped"
    assert status["failures"] == 0


@pytest.mark.asyncio
async def test_a_factory_that_returns_ends_the_job_without_a_restart() -> None:
    supervisor = Supervisor()
    calls = 0

    async def one_shot() -> None:
        nonlocal calls
        calls += 1

    task = supervisor.spawn("one-shot", one_shot)
    await asyncio.gather(task)

    assert calls == 1
    assert supervisor.status()["jobs"][0]["state"] == "exited"


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


def log_in(client: TestClient, settings: Settings) -> None:
    password = (settings.data_path / "bootstrap_admin_password").read_text(
        encoding="utf-8"
    )
    page = client.get("/login")
    client.post(
        "/login",
        data={
            "username": "admin",
            "password": password,
            "csrf_token": page.context["csrf_token"],
        },
    )
    change = client.get("/settings/passwords")
    client.post(
        "/change-password",
        data={
            "expected_revision": client.get("/api/v1/auth/profile").json()["revision"],
            "current_password": password,
            "new_password": "new-password-with-12-characters",
            "confirmation": "new-password-with-12-characters",
            "csrf_token": change.context["csrf_token"],
        },
    )


def test_the_runtime_endpoint_reports_every_supervised_loop(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        log_in(client, settings)
        payload = client.get("/api/v1/runtime").json()

    names = {job["name"] for job in payload["jobs"]}
    # The process-level loops this phase adopted. Per-account listeners and the
    # candidate-ingest loop are still spawned by their owner and are absent on
    # purpose.
    assert {
        "download-worker",
        "queue-operations",
        "conversion-worker",
        "metadata-scrape-worker",
        "auto-approval-sweeper",
        "torrent-poller",
        "account-operations",
    } <= names
    assert all(job["state"] in {"running", "backoff"} for job in payload["jobs"])
    assert payload["uptime_seconds"] >= 0
    # Every report carries the fields an operator needs, even when empty.
    for job in payload["jobs"]:
        assert set(job) == {
            "name",
            "state",
            "starts",
            "failures",
            "last_error",
            "running_seconds",
            "retry_in_seconds",
        }


def test_the_runtime_endpoint_requires_a_session(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/runtime").status_code == 401