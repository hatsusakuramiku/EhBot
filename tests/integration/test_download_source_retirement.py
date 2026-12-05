"""Migration 042 retires the Bot API download route without rewriting history.

The migration has four obligations and this file checks each one: a live
`TELEGRAM` job is cancelled with its own error code, its open attempt is closed,
the candidate goes back to a routable state, and a finished job keeps the fact
that it finished. It also registers the new switch's settings scope, which is
what lets the shared command write it at all.

The database is built the same way the pre-042 schema exists in the wild: every
migration below 042 replayed by hand, then `Database.initialize()` applies the
rest.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.db.database import Database


def schema_before_042(tmp_path: Path) -> Database:
    database = Database(tmp_path / "ehbot.db")
    with closing(sqlite3.connect(database.path)) as connection:
        connection.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for path in sorted(Path("app/db/migrations").glob("*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version >= 42:
                break
            connection.executescript(path.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO schema_migrations VALUES(?, CURRENT_TIMESTAMP)", (version,)
            )
            connection.commit()
    return database


def seed(database: Database, *, job_state: str, candidate_status: str) -> None:
    """One Bot-api job, created through the real insert triggers."""
    with database.connection() as connection:
        connection.execute(
            "INSERT INTO candidates(id, status) VALUES(1, ?)", (candidate_status,)
        )
        connection.execute(
            "INSERT INTO download_jobs(id, candidate_id, idempotency_key, provider, state) "
            "VALUES(1, 1, 'bot:1:file', 'TELEGRAM', ?)",
            (job_state,),
        )


@pytest.mark.asyncio
async def test_a_live_bot_job_is_cancelled_and_its_work_becomes_routable(
    tmp_path: Path,
) -> None:
    database = schema_before_042(tmp_path)
    seed(database, job_state="PENDING", candidate_status="PROCESSING")

    await database.initialize()

    with database.connection() as connection:
        state, code = connection.execute(
            "SELECT state, error_code FROM download_jobs WHERE id = 1"
        ).fetchone()
        assert (state, code) == ("CANCELLED", "PROVIDER_RETIRED_TG_BOT")
        assert connection.execute(
            "SELECT status FROM candidates WHERE id = 1"
        ).fetchone()[0] == "APPROVED"
        # The slot index excludes CANCELLED, so the work can be enqueued again.
        assert connection.execute(
            "SELECT status FROM queue_tasks WHERE legacy_job_id = 1"
        ).fetchone()[0] == "CANCELLED"
        assert connection.execute(
            "SELECT count(*) FROM queue_attempts "
            "WHERE task_id = (SELECT task_id FROM queue_tasks WHERE legacy_job_id = 1) "
            "AND finished_at IS NULL"
        ).fetchone()[0] == 0
        # Re-approving wrote the approval fact the enqueue path requires.
        assert connection.execute(
            "SELECT count(*) FROM candidate_approvals WHERE candidate_id = 1"
        ).fetchone()[0] == 1


@pytest.mark.asyncio
async def test_a_finished_bot_job_keeps_its_own_history(tmp_path: Path) -> None:
    database = schema_before_042(tmp_path)
    seed(database, job_state="COMPLETED", candidate_status="DOWNLOADED")

    await database.initialize()

    with database.connection() as connection:
        state, code = connection.execute(
            "SELECT state, error_code FROM download_jobs WHERE id = 1"
        ).fetchone()
        assert state == "COMPLETED"
        assert code is None
        assert connection.execute(
            "SELECT status FROM candidates WHERE id = 1"
        ).fetchone()[0] == "DOWNLOADED"


@pytest.mark.asyncio
async def test_the_new_switch_belongs_to_the_system_form(tmp_path: Path) -> None:
    database = schema_before_042(tmp_path)

    await database.initialize()

    with database.connection() as connection:
        row = connection.execute(
            "SELECT scope FROM settings_field_scopes "
            "WHERE table_name = 'system_settings' AND key = 'exhentai_auto_fallback'"
        ).fetchone()
    assert row == ("system",)