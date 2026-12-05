"""Bounded growth for the two tables that only ever grew (R110).

Command receipts are replay protection, and a key older than a week cannot be
replayed by anything that still holds it. Terminal jobs with nothing on disk are
the other half: the history tab is a query over `download_jobs`, so those rows
are read forever even though nobody looks past the last page.

What is deliberately *not* deleted: a completed job, because it owns an
`artifacts` row and the artifact is the book; and any row inside the retention
window. `artifacts.job_id` is a foreign key, so deleting the owner without
thinking would fail rather than corrupt -- but the query states the intent
instead of relying on that.
"""

from __future__ import annotations

import logging

from app.db.database import Database
from app.downloads.models import (
    DEFAULT_HISTORY_RETENTION_DAYS,
    RECEIPT_RETENTION_DAYS,
)

LOGGER = logging.getLogger(__name__)

#: Receipt tables, all keyed by an idempotency key and all append-only before
#: this pass. `queue_command_receipts` already had a seven-day sweep of its own;
#: running it here as well is harmless and keeps the list in one place.
RECEIPT_TABLES: tuple[str, ...] = (
    "work_command_receipts",
    "work_review_batches",
    "work_review_refusals",
    "settings_command_receipts",
    "queue_command_receipts",
)

#: States a job is removed from when it is older than the window and owns no
#: artifact. `COMPLETED` and `CONVERSION_COMPLETED` are absent on purpose.
PURGEABLE_STATES: tuple[str, ...] = (
    "FAILED",
    "CANCELLED",
    "CONVERSION_FAILED",
)


def purge_old_records(
    database: Database,
    *,
    retention_days: int = DEFAULT_HISTORY_RETENTION_DAYS,
    receipt_days: int = RECEIPT_RETENTION_DAYS,
) -> dict[str, int]:
    """Drop expired receipts and old artefact-less terminal jobs.

    Returns what was removed, so the startup log says what happened rather than
    leaving an operator to infer it from a database that stopped growing.
    """
    removed = {"receipts": 0, "jobs": 0}
    with database.connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        for table in RECEIPT_TABLES:
            cursor = connection.execute(
                f"DELETE FROM {table} WHERE created_at < datetime('now', ?)",
                (f"-{int(receipt_days)} days",),
            )
            removed["receipts"] += max(cursor.rowcount, 0)
        if retention_days and int(retention_days) > 0:
            placeholders = ",".join("?" for _ in PURGEABLE_STATES)
            cursor = connection.execute(
                "DELETE FROM download_jobs WHERE state IN ("
                + placeholders
                + ") AND updated_at < datetime('now', ?) "
                "AND NOT EXISTS (SELECT 1 FROM artifacts WHERE artifacts.job_id = download_jobs.id)",
                (*PURGEABLE_STATES, f"-{int(retention_days)} days"),
            )
            removed["jobs"] = max(cursor.rowcount, 0)
        # The planner statistics are what keep the new indexes useful after a
        # large delete; this is the one statement SQLite documents as cheap.
        connection.execute("PRAGMA optimize")
    if removed["receipts"] or removed["jobs"]:
        LOGGER.info(
            "queue_retention_purged receipts=%d jobs=%d",
            removed["receipts"],
            removed["jobs"],
            extra={"error_code": "QUEUE_RETENTION_PURGED"},
        )
    return removed