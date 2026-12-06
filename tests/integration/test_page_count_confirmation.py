"""R104: a preview page that disagrees with `Pages` becomes a question.

The old behaviour was a hard failure: the job went FAILED, the candidate went to
「待补充」, and the only way forward was to find another preview link. The gallery
count is frequently the wrong one, so the job now stops in `WAITING_CONFIRMATION`
with both numbers, and a person answers.

These tests drive the real worker: park, read the question, answer it through the
JSON API, and let the same job finish.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.deps import CSRF_HEADER
from app.config import Settings
from app.db.database import Database
from app.main import create_app
from tests.integration.test_telegraph_workflow import (
    authenticate,
    build_transport,
    public_resolver,
    seed_preview_candidate,
)
from tests.telegram_accounts import bot_transport
from tests.work_commands import observed_review


def csrf_token(client: TestClient) -> str:
    return client.get("/").context["csrf_token"]


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


def seed(tmp_path: Path, *, pages: int = 3):
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(
        seed_preview_candidate(database, attachment_bytes=0, pages=pages)
    )
    return settings, database, candidate_id


def approve_and_park(client: TestClient, database: Database, candidate_id: int) -> dict:
    """Approve the work, run one worker pass, and read the parked job."""
    detail = client.get(f"/works/{candidate_id}")
    response = client.post(
        f"/candidates/{candidate_id}/approve",
        data={
            **observed_review(client, candidate_id),
            "csrf_token": detail.context["csrf_token"],
        },
    )
    assert response.status_code == 303, response.text
    downloads = client.app.state.download_service
    assert client.portal.call(downloads._process_one) is True
    with database.connection() as connection:
        row = connection.execute(
            "SELECT j.id, j.state, t.task_id, t.revision FROM download_jobs j "
            "JOIN queue_tasks t ON t.task_id = j.task_id ORDER BY j.id DESC LIMIT 1"
        ).fetchone()
        wait = connection.execute(
            "SELECT detail_json, resolved_at FROM queue_waits ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        attempts = connection.execute(
            "SELECT count(*) FROM queue_attempts WHERE task_id = ? AND finished_at IS NULL",
            (row[2],),
        ).fetchone()[0]
    return {
        "job_id": row[0],
        "state": row[1],
        "task_id": row[2],
        "revision": row[3],
        "wait": wait[0],
        "wait_resolved": wait[1],
        "open_attempts": attempts,
    }


def test_a_short_preview_page_parks_instead_of_failing(tmp_path: Path) -> None:
    settings, database, candidate_id = seed(tmp_path, pages=3)
    app = create_app(
        settings,
        telegram_transport=bot_transport(),
        telegraph_transport=build_transport(2),
        telegraph_resolver=public_resolver,
    )
    with TestClient(app, follow_redirects=False) as client:
        client.portal.call(app.state.download_service.stop)
        authenticate(client, settings)
        parked = approve_and_park(client, database, candidate_id)

    assert parked["state"] == "WAITING_CONFIRMATION"
    # The question carries both numbers, and nothing is running while it waits.
    assert parked["wait"] == '{"found":2,"expected":3}'
    assert parked["wait_resolved"] is None
    assert parked["open_attempts"] == 0

    with database.connection() as connection:
        assert connection.execute(
            "SELECT error_code FROM download_jobs WHERE id = ?", (parked["job_id"],)
        ).fetchone()[0] is None
        assert connection.execute(
            "SELECT status FROM candidates WHERE id = ?", (candidate_id,)
        ).fetchone()[0] == "PROCESSING"


def test_confirming_the_question_lets_the_same_job_finish(tmp_path: Path) -> None:
    settings, database, candidate_id = seed(tmp_path, pages=3)
    app = create_app(
        settings,
        telegram_transport=bot_transport(),
        telegraph_transport=build_transport(2),
        telegraph_resolver=public_resolver,
    )
    with TestClient(app, follow_redirects=False) as client:
        client.portal.call(app.state.download_service.stop)
        authenticate(client, settings)
        parked = approve_and_park(client, database, candidate_id)

        confirmed = client.post(
            f"/api/v1/jobs/{parked['job_id']}/confirm-pages",
            json={
                "task_id": parked["task_id"],
                "expected_revision": parked["revision"],
                "idempotency_key": "confirm-pages-1",
                "found": 2,
                "expected": 3,
            },
            headers={CSRF_HEADER: csrf_token(client)},
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["action"] == "confirm-pages"

        # The same job runs again, this time allowed through once.
        downloads = app.state.download_service
        assert client.portal.call(downloads._process_one) is True

    with database.connection() as connection:
        state = connection.execute(
            "SELECT state FROM download_jobs WHERE id = ?", (parked["job_id"],)
        ).fetchone()[0]
        wait = connection.execute(
            "SELECT resolved_at, resolved_by FROM queue_waits WHERE task_id = ?",
            (parked["task_id"],),
        ).fetchone()
        artifact = connection.execute(
            "SELECT count(*) FROM artifacts WHERE job_id = ? AND artifact_type = 'ARCHIVE'",
            (parked["job_id"],),
        ).fetchone()[0]
    assert state == "COMPLETED"
    assert wait[0] is not None and wait[1] == "admin"
    assert artifact == 1


def test_ignoring_the_question_also_lets_the_job_finish(tmp_path: Path) -> None:
    """R127: the detail page needs a way out when the job is not parked.

    Same accepted answer as `confirm-pages`, minus the numbers: 「按实际页数继续」
    is what an operator reaches for after the strict policy has already failed
    the job on the mismatch.
    """
    settings, database, candidate_id = seed(tmp_path, pages=3)
    app = create_app(
        settings,
        telegram_transport=bot_transport(),
        telegraph_transport=build_transport(2),
        telegraph_resolver=public_resolver,
    )
    with TestClient(app, follow_redirects=False) as client:
        client.portal.call(app.state.download_service.stop)
        authenticate(client, settings)
        parked = approve_and_park(client, database, candidate_id)

        ignored = client.post(
            f"/api/v1/jobs/{parked['job_id']}/ignore-pages",
            json={
                "task_id": parked["task_id"],
                "expected_revision": parked["revision"],
                "idempotency_key": "ignore-pages-1",
            },
            headers={CSRF_HEADER: csrf_token(client)},
        )
        assert ignored.status_code == 200, ignored.text
        assert ignored.json()["action"] == "ignore-pages"

        downloads = app.state.download_service
        assert client.portal.call(downloads._process_one) is True

    with database.connection() as connection:
        state = connection.execute(
            "SELECT state, details_json FROM download_jobs WHERE id = ?",
            (parked["job_id"],),
        ).fetchone()
        wait = connection.execute(
            "SELECT resolved_at, resolved_by FROM queue_waits WHERE task_id = ?",
            (parked["task_id"],),
        ).fetchone()
    assert state[0] == "COMPLETED"
    assert wait[0] is not None and wait[1] == "admin"


def test_confirming_different_numbers_is_refused(tmp_path: Path) -> None:
    settings, database, candidate_id = seed(tmp_path, pages=3)
    app = create_app(
        settings,
        telegram_transport=bot_transport(),
        telegraph_transport=build_transport(2),
        telegraph_resolver=public_resolver,
    )
    with TestClient(app, follow_redirects=False) as client:
        client.portal.call(app.state.download_service.stop)
        authenticate(client, settings)
        parked = approve_and_park(client, database, candidate_id)

        stale = client.post(
            f"/api/v1/jobs/{parked['job_id']}/confirm-pages",
            json={
                "task_id": parked["task_id"],
                "expected_revision": parked["revision"],
                "idempotency_key": "confirm-pages-stale",
                "found": 1,
                "expected": 3,
            },
            headers={CSRF_HEADER: csrf_token(client)},
        )

    assert stale.status_code == 400
    assert stale.json()["error"]["code"] == "CONFIRMATION_STALE"
    # The job is still parked: a refusal must not move it.
    with database.connection() as connection:
        assert connection.execute(
            "SELECT state FROM download_jobs WHERE id = ?", (parked["job_id"],)
        ).fetchone()[0] == "WAITING_CONFIRMATION"


def test_cancelling_a_parked_job_resolves_its_question(tmp_path: Path) -> None:
    settings, database, candidate_id = seed(tmp_path, pages=3)
    app = create_app(
        settings,
        telegram_transport=bot_transport(),
        telegraph_transport=build_transport(2),
        telegraph_resolver=public_resolver,
    )
    with TestClient(app, follow_redirects=False) as client:
        client.portal.call(app.state.download_service.stop)
        authenticate(client, settings)
        parked = approve_and_park(client, database, candidate_id)

        cancelled = client.post(
            f"/api/v1/jobs/{parked['job_id']}/cancel",
            json={
                "task_id": parked["task_id"],
                "expected_revision": parked["revision"],
                "idempotency_key": "cancel-parked-1",
            },
            headers={CSRF_HEADER: csrf_token(client)},
        )
        assert cancelled.status_code == 200, cancelled.text

    with database.connection() as connection:
        assert connection.execute(
            "SELECT state FROM download_jobs WHERE id = ?", (parked["job_id"],)
        ).fetchone()[0] == "CANCELLED"
        assert connection.execute(
            "SELECT resolved_by FROM queue_waits WHERE task_id = ?",
            (parked["task_id"],),
        ).fetchone()[0] == "cancel"