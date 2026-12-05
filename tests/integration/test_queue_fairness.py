"""R112: equal-priority work alternates between providers instead of draining one.

The claim was `ORDER BY priority, id` across every provider, so a single source
with a thousand queued jobs kept the others waiting until it emptied: fair only
while there is one source. The rotation is 「priority first, then the provider
served longest ago」 -- an urgent job is still urgent, and equal-priority work
takes turns.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.config import Settings
from app.db.database import Database
from app.downloads.models import PROVIDER_TELEGRAPH, PROVIDER_TELEGRAM_USER
from app.downloads.service import DownloadService


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


async def prepared(tmp_path: Path) -> tuple[Database, DownloadService]:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")
    await database.initialize()
    return database, DownloadService(database, tmp_path / "work")


def seed(database: Database, *, provider: str, count: int, priority: int = 100) -> None:
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        start = connection.execute("SELECT COALESCE(MAX(id), 0) FROM candidates").fetchone()[0]
        for offset in range(1, count + 1):
            candidate_id = int(start) + offset
            connection.execute(
                "INSERT INTO candidates(id, status) VALUES (?, 'APPROVED')",
                (candidate_id,),
            )
            connection.execute(
                "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, "
                "state, priority, details_json) VALUES (?, ?, ?, 'PENDING', ?, '{}')",
                (candidate_id, f"{provider}-{candidate_id}", provider, priority),
            )


def claim(database: Database, service: DownloadService) -> str | None:
    """Claim one job and park it, so the local slot is free for the next claim."""
    job = service._claim_pending_job_sync()
    if job is None:
        return None
    with database.connection() as connection:
        connection.execute(
            "UPDATE download_jobs SET state = 'WAITING_TORRENT' WHERE id = ?",
            (job["job_id"],),
        )
    return job["provider"]


@pytest.mark.asyncio
async def test_equal_priority_claims_alternate_between_providers(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path)
    seed(database, provider=PROVIDER_TELEGRAPH, count=6)
    seed(database, provider=PROVIDER_TELEGRAM_USER, count=2)

    order = [claim(database, service) for _ in range(4)]

    # Not A, A, A, A: the second provider is served as soon as it has a job, and
    # then the two take turns. The tail is whatever remains.
    assert order[:4] == [
        PROVIDER_TELEGRAPH,
        PROVIDER_TELEGRAM_USER,
        PROVIDER_TELEGRAPH,
        PROVIDER_TELEGRAM_USER,
    ]


@pytest.mark.asyncio
async def test_priority_outranks_fairness(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path)
    seed(database, provider=PROVIDER_TELEGRAPH, count=3, priority=100)
    seed(database, provider=PROVIDER_TELEGRAM_USER, count=1, priority=10)
    # Serve the urgent provider once, so it is the *most* recently served one and
    # fairness alone would send the next claim back to the other provider.
    assert claim(database, service) == PROVIDER_TELEGRAM_USER
    seed(database, provider=PROVIDER_TELEGRAM_USER, count=1, priority=10)

    assert claim(database, service) == PROVIDER_TELEGRAM_USER


@pytest.mark.asyncio
async def test_a_claim_records_the_provider_it_served(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path)
    seed(database, provider=PROVIDER_TELEGRAPH, count=1)

    assert claim(database, service) == PROVIDER_TELEGRAPH

    with database.connection() as connection:
        rows = connection.execute(
            "SELECT provider, served_seq FROM queue_fairness"
        ).fetchall()

    assert rows == [(PROVIDER_TELEGRAPH, 1)]


def test_the_migration_registers_its_table(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")

    asyncio.run(database.initialize())

    with sqlite3.connect(database.path) as connection:
        assert connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='queue_fairness'"
        ).fetchone()[0] == 1