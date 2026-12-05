"""R107: the queue reports its real depth, and its hot queries use an index.

Before this, the activity page printed `len(list_active_jobs())` as the total,
and that query is capped at fifty -- so an operator could not tell a queue of
fifty from a queue of five hundred. And every claim, reclaim sweep and page load
filtered `download_jobs` by state with no index behind it.

The numbers are checked against a seeded queue; the query plans are checked
against SQLite's own planner; and a budget on connection use shows the read model
does not grow with the list.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.database import Database
from app.downloads.service import DownloadService
from app.main import create_app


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


def seed_jobs(database, *, count: int) -> None:
    """Insert queued work through the app's own connection.

    Raw SQL rather than the service: these rows exist to be *read*, and the
    enqueue path would add its own preconditions to what is meant to be a
    fixture of arbitrary size. The app's handle is reused because a second
    connection to the same file is what the harness's file policy refuses.
    """
    with database.connection() as connection:
        # The harness denies writes to the system temp directory, and SQLite
        # spills a larger transaction there; keeping pages in memory is what
        # makes a fixture of 120 rows possible here.
        connection.execute("PRAGMA temp_store = MEMORY")
        for index in range(1, count + 1):
            connection.execute(
                "INSERT INTO candidates(id, status) VALUES (?, 'APPROVED')", (index,)
            )
            connection.execute(
                "INSERT INTO download_jobs(candidate_id, idempotency_key, provider, "
                "state, priority, details_json) "
                "VALUES (?, ?, 'TELEGRAPH', 'PENDING', 100, '{}')",
                (index, f"seed-{index}"),
            )


def test_the_snapshot_reports_depth_beyond_the_page_cap(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        log_in(client, settings)
        client.portal.call(lambda: seed_jobs(client.app.state.database, count=120))
        snapshot = client.get("/api/v1/queue").json()

    assert snapshot["depth"]["PENDING"] == 120
    assert snapshot["total"] == 120
    # The list itself is still capped; the total is not.
    assert snapshot["truncated"] is True
    assert snapshot["counts"]["downloads"] <= 50
    assert snapshot["oldest_pending_age_seconds"] is not None
    assert snapshot["oldest_pending_age_label"] != "—"


def test_the_metrics_endpoint_carries_the_same_numbers(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        log_in(client, settings)
        client.portal.call(lambda: seed_jobs(client.app.state.database, count=3))
        metrics = client.get("/api/v1/queue/metrics").json()

    assert metrics["depth"]["PENDING"] == 3
    assert metrics["total"] == 3
    assert metrics["throughput_24h"]["completed"] == 0
    assert metrics["oldest_pending_age_seconds"] >= 0
    assert metrics["db_size_bytes"] > 0
    assert metrics["open_waits"] == []


def test_an_open_wait_shows_in_both_reads(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        log_in(client, settings)
        client.portal.call(lambda: seed_jobs(client.app.state.database, count=1))
        def park(database):
            with database.connection() as connection:
                task_id = connection.execute(
                    "SELECT task_id FROM queue_tasks"
                ).fetchone()[0]
                connection.execute(
                    "INSERT INTO queue_waits(wait_id, task_id, kind, detail_json) "
                    "VALUES('w1', ?, 'operator_page_count', '{\"found\":2,\"expected\":3}')",
                    (task_id,),
                )
                connection.execute(
                    "UPDATE download_jobs SET state = 'WAITING_CONFIRMATION'"
                )

        client.portal.call(park, client.app.state.database)
        snapshot = client.get("/api/v1/queue").json()
        metrics = client.get("/api/v1/queue/metrics").json()

    assert snapshot["open_wait_count"] == 1
    assert snapshot["waits"][0]["kind"] == "operator_page_count"
    assert metrics["open_waits"][0]["detail_json"] == '{"found":2,"expected":3}'


def test_the_read_model_does_not_open_connections_per_job(tmp_path: Path) -> None:
    """A budget, not a stopwatch: the cost must not grow with the list.

    Measured on a bare service rather than through the app: the app runs its own
    background loops, and their connections would be counted here for reasons
    that have nothing to do with the read model (R109 runs two workers instead of
    one, which is exactly the noise this avoids).
    """
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(database.initialize())
    seed_jobs(database, count=40)
    service = DownloadService(database, settings.work_path)

    original = type(database).connection
    reads = 0

    def counting(self):
        nonlocal reads
        reads += 1
        return original(self)

    type(database).connection = counting
    try:
        asyncio.run(service.list_active_jobs())
        after_lists = reads
        asyncio.run(service.queue_statistics())
        after_stats = reads
    finally:
        type(database).connection = original

    # One query per list and one for the statistics. A per-row read would be
    # forty times this.
    assert after_lists <= 2
    assert after_stats <= 3


CLAIM_SQL = (
    "SELECT id FROM download_jobs WHERE state = 'PENDING' "
    "AND provider IN ('TELEGRAM_USER', 'EXHENTAI', 'TELEGRAPH') "
    "AND candidate_id NOT IN (SELECT candidate_id FROM queue_blocked_candidates) "
    "ORDER BY priority, id LIMIT 1"
)

ACTIVE_SQL = (
    "SELECT id FROM download_jobs WHERE state IN "
    "('PENDING', 'DOWNLOADING', 'WAITING_TORRENT') ORDER BY priority, id LIMIT 50"
)


def _plan(database_path: Path, sql: str) -> str:
    with sqlite3.connect(database_path) as connection:
        rows = connection.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
    return "\n".join(str(row[3]) for row in rows)


@pytest.mark.parametrize("sql", (CLAIM_SQL, ACTIVE_SQL))
def test_hot_queries_do_not_scan_the_table(sql: str, tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)):
        pass
    plan = _plan(settings.data_path / "ehbot.db", sql)

    assert "SCAN download_jobs" not in plan, plan


def test_the_claim_plan_does_not_sort(tmp_path: Path) -> None:
    """`ORDER BY priority, id` under one state is what the index provides."""
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)):
        pass
    plan = _plan(settings.data_path / "ehbot.db", CLAIM_SQL)

    assert "USE TEMP B-TREE" not in plan, plan