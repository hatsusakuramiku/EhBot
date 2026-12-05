"""R114: the step rows recorded since R108 were written and never read.

`queue_steps` answers 「这一步花了多久」 from the database, but nothing aggregated
it. `/api/v1/queue/metrics` now reports p50/p90/p99 per step over the last day.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.config import Settings
from app.db.database import Database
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


def seed_step(database: Database, *, step: str, seconds: float, age_hours: int = 0) -> None:
    """One finished step whose duration is exactly `seconds`."""
    now = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    started = now - timedelta(seconds=seconds)
    stamp = "%Y-%m-%d %H:%M:%S"
    with database.connection() as connection:
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute(
            "INSERT INTO queue_steps(step_id, task_id, step, status, started_at, finished_at) "
            "VALUES (?, 't1', ?, 'COMPLETED', ?, ?)",
            (
                f"{step}-{seconds}-{age_hours}-{connection.total_changes}",
                step,
                started.strftime(stamp),
                now.strftime(stamp),
            ),
        )


@pytest.mark.asyncio
async def test_percentiles_come_from_the_recorded_steps(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path)
    for seconds in (1, 2, 3, 4, 5, 6, 7, 8, 9, 100):
        seed_step(database, step="transfer", seconds=seconds)

    stats = await service.queue_statistics()

    transfer = [row for row in stats["steps"] if row["step"] == "transfer"][0]
    assert transfer["count"] == 10
    # Nearest rank over [1..9, 100] seconds: the median is the fifth value and
    # the tail is the outlier, which is the point of reporting it separately.
    assert transfer["p50_ms"] == pytest.approx(5000, rel=0.05)
    assert transfer["p90_ms"] == pytest.approx(9000, rel=0.05)
    assert transfer["p99_ms"] == pytest.approx(100000, rel=0.05)


@pytest.mark.asyncio
async def test_steps_outside_the_window_are_ignored(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path)
    seed_step(database, step="transfer", seconds=5)
    seed_step(database, step="transfer", seconds=500, age_hours=48)

    stats = await service.queue_statistics()

    transfer = [row for row in stats["steps"] if row["step"] == "transfer"][0]
    assert transfer["count"] == 1


@pytest.mark.asyncio
async def test_no_steps_means_no_rows_rather_than_an_error(tmp_path: Path) -> None:
    database, service = await prepared(tmp_path)

    assert (await service.queue_statistics())["steps"] == []