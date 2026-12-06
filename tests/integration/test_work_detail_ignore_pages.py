"""The detail page must offer 「按 N 页继续」 for a parked page-count job too.

R128: the timeline node used to drop `confirm_pages` (and later `ignore_pages`)
while building its own four-flag dict, so neither button could ever appear here.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from tests.integration.test_work_detail_web import (
    authenticate,
    insert_job,
    make_settings,
    seed_work,
)

IGNORE = "\u6309\u5b9e\u9645\u9875\u6570\u7ee7\u7eed"
CONFIRM = "\u6309 2 \u9875\u7ee7\u7eed"


def test_a_failed_page_count_job_offers_the_ignore_button(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    app = create_app(settings)
    database = app.state.database

    candidate_id = asyncio.run(seed_work(database))
    insert_job(
        database,
        candidate_id,
        state="FAILED",
        provider="TELEGRAPH",
        error_code="TELEGRAPH_PAGE_COUNT_MISMATCH",
        error_message="preview page short",
    )

    with TestClient(app, follow_redirects=False) as client:
        authenticate(client, settings)
        payload = client.get(f"/api/v1/works/{candidate_id}").json()
        page = client.get(f"/works/{candidate_id}")

    job = payload["jobs"][0]
    assert page.status_code == 200, page.text
    assert job["actions"]["ignore_pages"], job
    assert IGNORE in page.text, job["actions"]


def test_a_parked_page_count_job_offers_the_confirm_button(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    app = create_app(settings)
    database = app.state.database

    candidate_id = asyncio.run(seed_work(database))
    job_id = insert_job(
        database,
        candidate_id,
        state="WAITING_CONFIRMATION",
        provider="TELEGRAPH",
    )
    with database._connect() as connection:  # noqa: SLF001
        task_id = connection.execute(
            "SELECT task_id FROM download_jobs WHERE id = ?", (job_id,)
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO queue_waits(wait_id, task_id, kind, detail_json) "
            "VALUES ('w-detail', ?, 'operator_page_count', '{\"found\": 2, \"expected\": 3}')",
            (task_id,),
        )

    with TestClient(app, follow_redirects=False) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200, page.text
    assert CONFIRM in page.text, "the confirm-pages button is missing from the timeline"
    assert "ignore-pages" not in page.text
