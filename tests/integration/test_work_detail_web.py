"""One URL for a work at every stage of its life (R6).

`/works/{id}` is the acceptance criterion for this phase: a work opens at the
same address whether it is waiting for review, downloading, or already packaged,
and its timeline can be read back to both the automatic rule that admitted it and
every operator action since. These tests drive the page through all three stages
against a real app.

Jobs are written straight into `download_jobs` in states no worker claims, for
the reason `test_activity_web.py` gives: a PENDING job would race the running
download worker and the row under test would move mid-assertion.
"""

from __future__ import annotations

import asyncio
from tests.integration.test_queue_control import observed
import itertools
import json
from pathlib import Path

from tests.work_commands import observed_work, observed_review
import re
from urllib.parse import unquote_plus

from fastapi.testclient import TestClient

from app.api.status import STAGE_ARCHIVED, STAGE_CANDIDATE, STAGE_DOWNLOAD
from app.candidates.ingestor import CandidateIngestor
from app.config import Settings
from app.db.database import Database
from app.downloads.models import (
    CONVERSION_STATE_COMPLETED,
    CONVERSION_STATE_PENDING,
    PROVIDER_CONVERSION,
    PROVIDER_EXHENTAI,
    PROVIDER_TELEGRAM,
)
from app.downloads.service import DownloadService
from app.main import create_app
from app.review.models import AUTO_OPERATOR
from tests.ingest_admission import permit_all_message_types
from tests.integration.markup import (
    gated_targets,
    nested_form_lines,
    ungated_targets,
)


#: Distinct idempotency keys across the whole module.
_KEYS = itertools.count(1)


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
        archive_toolchain_auto_install=False,
        torrent_enabled=False,
    )


def authenticate(client: TestClient, settings: Settings) -> None:
    bootstrap_password = (
        settings.data_path / "bootstrap_admin_password"
    ).read_text(encoding="utf-8")
    login_page = client.get("/login")
    client.post(
        "/login",
        data={
            "username": "admin",
            "password": bootstrap_password,
            "csrf_token": login_page.context["csrf_token"],
        },
    )
    change_page = client.get("/settings/passwords")
    client.post(
        "/change-password",
        data={
            "expected_revision": client.get("/api/v1/auth/profile").json()["revision"],
            "current_password": bootstrap_password,
            "new_password": "new-password-with-12-characters",
            "confirmation": "new-password-with-12-characters",
            "csrf_token": change_page.context["csrf_token"],
        },
    )


async def seed_work(database: Database, *, status: str = "PENDING_REVIEW") -> int:
    """One candidate from a real message, so the page has a source to show."""
    await database.initialize()
    await permit_all_message_types(database)
    await database.configure_telegram_source(
        source_type="CHANNEL",
        chat_id=-100123,
        display_name="Fixture Channel",
        enabled=True,
        allowed_archive_formats=("zip", "rar", "7z", "cbz"),
        max_attachment_size_mb=0,
    )
    await database.save_telegram_updates(
        [
            {
                "update_id": 900,
                "channel_post": {
                    "message_id": 77,
                    "date": 1_700_000_300,
                    "chat": {"id": -100123, "title": "Fixture Channel"},
                    "caption": "Work Detail Fixture",
                    "document": {
                        "file_id": "work-detail-archive",
                        "file_unique_id": "work-detail-archive-uniq",
                        "file_name": "work-detail.zip",
                        "mime_type": "application/zip",
                        "file_size": 4096,
                    },
                },
            }
        ]
    )
    await CandidateIngestor(database).process_pending_updates()
    # Ingestion lands the candidate in 待补充 now (R62): the caption is not a
    # title, so the seed finds it there and moves it to the status under test.
    candidates = await database.list_candidates(status="NEEDS_INFO")
    candidate_id = candidates[0].candidate_id
    if status != candidates[0].status:
        set_status(database, candidate_id, status)
    return candidate_id


async def add_candidate(
    database: Database, *, message_id: int, update_id: int
) -> int:
    """A second candidate in the same channel, for the tests that need two works."""
    await database.save_telegram_updates(
        [
            {
                "update_id": update_id,
                "channel_post": {
                    "message_id": message_id,
                    "date": 1_700_000_400,
                    "chat": {"id": -100123, "title": "Fixture Channel"},
                    "caption": f"Second Fixture {message_id}",
                    "document": {
                        "file_id": f"second-archive-{message_id}",
                        "file_unique_id": f"second-archive-uniq-{message_id}",
                        "file_name": "second.zip",
                        "mime_type": "application/zip",
                        "file_size": 2048,
                    },
                },
            }
        ]
    )
    await CandidateIngestor(database).process_pending_updates()
    candidates = await database.list_candidates(status="NEEDS_INFO")
    return max(item.candidate_id for item in candidates)


def set_status(database: Database, candidate_id: int, status: str) -> None:
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "UPDATE candidates SET status = ? WHERE id = ?", (status, candidate_id)
        )


def insert_job(
    database: Database,
    candidate_id: int,
    *,
    state: str,
    provider: str = PROVIDER_TELEGRAM,
    idempotency_key: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> int:
    with database._connect() as connection:  # noqa: SLF001
        cursor = connection.execute(
            "INSERT INTO download_jobs "
            "(candidate_id, idempotency_key, provider, state, error_code, "
            "error_message, details_json) VALUES (?, ?, ?, ?, ?, ?, '{}')",
            (
                candidate_id,
                idempotency_key or f"work-detail:{state}:{next(_KEYS)}",
                provider,
                state,
                error_code,
                error_message,
            ),
        )
        return int(cursor.lastrowid)


def insert_artifact(
    database: Database,
    job_id: int,
    *,
    artifact_type: str,
    path: str,
    relative_path: str | None = None,
) -> None:
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "INSERT INTO artifacts (job_id, artifact_type, path, size_bytes, "
            "library_relative_path) VALUES (?, ?, ?, 4096, ?)",
            (job_id, artifact_type, path, relative_path),
        )


def set_metadata(database: Database, candidate_id: int, **fields: str) -> None:
    """Title, Category, … as ingest would have written them.

    Written straight to `metadata_values` because the routing rules and the
    template both read that table, and a test that went through the editing form
    would be testing the form rather than the prefill.
    """
    with database._connect() as connection:  # noqa: SLF001
        for name, value in fields.items():
            connection.execute(
                "INSERT INTO metadata_values (candidate_id, field_name, "
                "field_value, value_source, confidence, is_manual) "
                "VALUES (?, ?, ?, 'EXHENTAI', 0.9, 0)",
                (candidate_id, name, value),
            )


def pin_archive_path(
    database: Database, candidate_id: int, relative: str, *, manual: bool
) -> None:
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "INSERT INTO work_archive_paths (candidate_id, relative_path, "
            "is_manual, operator_name) VALUES (?, ?, ?, 'test')",
            (candidate_id, relative, 1 if manual else 0),
        )


def seed_downloaded(
    database: Database,
    candidate_id: int,
    *,
    archive_path: str = "/work/source.zip",
) -> int:
    """A completed download with its archive artifact, and nothing packaged."""
    set_status(database, candidate_id, "DOWNLOADED")
    download_id = insert_job(database, candidate_id, state="COMPLETED")
    insert_artifact(
        database, download_id, artifact_type="ARCHIVE", path=archive_path
    )
    return download_id


def record(
    database: Database,
    candidate_id: int,
    action: str,
    operator: str,
    details: dict | None = None,
) -> None:
    asyncio.run(
        database.record_review_action(
            candidate_id, action, operator, details or {}
        )
    )


def timeline_keys(text: str) -> list[str]:
    """The `data-timeline-key` of every node, in document order.

    Read from the attribute rather than from the rendered words because the
    ordering is the thing under test, and the words belong to
    `app/api/status.py`.
    """
    return re.findall(r'data-timeline-key="([^"]+)"', text)


def test_the_same_url_opens_a_work_at_every_stage(tmp_path: Path) -> None:
    """The R6 acceptance criterion, as one test.

    A candidate, a work with a task in flight, and a packaged one all answer at
    `/works/{id}`; only the stage badge and the action bar change.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)

        candidate_page = client.get(f"/works/{candidate_id}")
        assert candidate_page.status_code == 200
        assert candidate_page.context["work"]["stage"]["code"] == STAGE_CANDIDATE
        # Review is what the operator can do here, and nothing about packaging.
        assert "通过并下载" in candidate_page.text
        assert "重新打包" not in candidate_page.text

        set_status(database, candidate_id, "PROCESSING")
        job_id = insert_job(database, candidate_id, state="PAUSED")
        download_page = client.get(f"/works/{candidate_id}")
        assert download_page.status_code == 200
        assert download_page.context["work"]["stage"]["code"] == STAGE_DOWNLOAD
        assert "通过并下载" not in download_page.text
        # A paused task is resumed and cancelled on its own timeline node.
        assert f"/activity/jobs/{job_id}/resume" in download_page.text
        assert f"/activity/jobs/{job_id}/cancel" in download_page.text

        set_status(database, candidate_id, "DOWNLOADED")
        insert_artifact(
            database, job_id, artifact_type="ARCHIVE", path="/work/source.zip"
        )
        pack_id = insert_job(
            database,
            candidate_id,
            state="COMPLETED",
            provider=PROVIDER_CONVERSION,
        )
        insert_artifact(
            database, pack_id, artifact_type="CBZ", path="/library/book.cbz"
        )
        archived_page = client.get(f"/works/{candidate_id}")
        assert archived_page.status_code == 200
        assert archived_page.context["work"]["stage"]["code"] == STAGE_ARCHIVED
        # The book is promoted out of the job list: the operator came for it.
        assert archived_page.context["work"]["archive"]["path"] == "/library/book.cbz"
        assert "/library/book.cbz" in archived_page.text
        assert "重新打包" in archived_page.text


def test_the_timeline_reaches_back_to_the_rule_that_admitted_the_work(
    tmp_path: Path,
) -> None:
    """回溯到自动规则命中与操作员动作 -- both, in one list, newest first."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="REJECTED"))

    record(
        database,
        candidate_id,
        "AUTO_APPROVE",
        AUTO_OPERATOR,
        {"rule_name": "汉化组白名单"},
    )
    record(
        database,
        candidate_id,
        "REJECT",
        "admin",
        {"note": "缺少第 3 卷"},
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200
    # Both actors are named, because「谁决定的」decides whether the operator goes
    # and argues with a rule or with a person.
    assert "自动规则" in page.text
    assert "操作员" in page.text
    # Both reasons survive: the rule that hit, and the note the operator left.
    assert "命中规则「汉化组白名单」" in page.text
    assert "缺少第 3 卷" in page.text
    # Newest first, so the operator reads the latest decision without scrolling.
    nodes = page.context["work"]["timeline"]
    assert [node["action"]["code"] for node in nodes] == [
        "REJECT",
        "AUTO_APPROVE",
    ]


def test_a_failed_task_is_retried_on_the_node_that_reports_it(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="FAILED"))
    job_id = insert_job(
        database,
        candidate_id,
        state="FAILED",
        error_code="TELEGRAM_TEMPORARY",
        error_message="连接超时",
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200
    assert timeline_keys(page.text) == [f"job:{job_id}"]
    assert "连接超时" in page.text
    assert f"/activity/jobs/{job_id}/retry" in page.text


def test_a_job_action_taken_here_comes_back_here(tmp_path: Path) -> None:
    """The queue owns the job routes, but the page says where to return.

    An operator who paused a download from `/works/12` must not be dropped on
    the activity queue, so the form carries a `return_to`.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="PROCESSING"))
    job_id = insert_job(database, candidate_id, state="PAUSED")

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")
        csrf = page.context["csrf_token"]
        assert f'value="/works/{candidate_id}"' in page.text

        response = client.post(
            f"/activity/jobs/{job_id}/resume",
            data={"csrf_token": csrf, "return_to": f"/works/{candidate_id}", **observed(database, job_id)},
        )

    assert response.status_code == 303
    assert response.headers["location"] == f"/works/{candidate_id}"


def test_an_off_site_return_target_is_ignored_rather_than_followed(
    tmp_path: Path,
) -> None:
    """A hidden field is an open-redirect surface, so it is validated server-side.

    A crafted form that posts an absolute URL falls back to the queue redirect
    the route had before R6 -- the action still runs, it just cannot be used to
    send anyone off-site with the app's own `Location`.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="PROCESSING"))
    job_id = insert_job(database, candidate_id, state="PAUSED")

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        response = client.post(
            f"/activity/jobs/{job_id}/resume",
            data={"csrf_token": csrf, "return_to": "https://evil.example/x", **observed(database, job_id)},
        )

    assert response.status_code == 303
    assert not response.headers["location"].startswith("https://evil.example")
    assert response.headers["location"].startswith("/activity")


def test_a_refused_action_shows_the_whole_page_again(tmp_path: Path) -> None:
    """A rejection re-renders the work, timeline included, not a bare error.

    Approving a work that is no longer reviewable is the cheapest way to make the
    route refuse, and the point is what comes back: the same page, with the
    reason on it.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="APPROVED"))
    record(database, candidate_id, "APPROVE", "admin", {})

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        response = client.post(
            f"/candidates/{candidate_id}/approve", data={**observed_review(client, candidate_id), "csrf_token": csrf}
        )

    assert response.status_code == 400
    assert response.context["work"]["candidate_id"] == candidate_id
    assert response.context["error"]
    # The timeline is still there, which is the difference from a bare error.
    assert timeline_keys(response.text) or "已通过" in response.text


def test_the_source_message_and_its_attachment_are_named(tmp_path: Path) -> None:
    """The attachment kind is resolved server-side, not by a template ternary."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200
    assert "Fixture Channel" in page.text
    assert "消息 #77" in page.text
    assert "压缩包" in page.text
    assert "work-detail.zip" in page.text
    attachments = page.context["work"]["messages"][0]["attachments"]
    assert attachments[0]["kind"]["code"] == "archive"


def test_the_json_endpoint_and_the_page_read_the_same_snapshot(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """One snapshot per domain, so the two surfaces cannot disagree."""
    from datetime import datetime

    class SnapshotTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, tzinfo=tz)

    # Unpacked ComicInfo projects Added from the current second. Compare the
    # two transports at one instant instead of depending on request speed.
    monkeypatch.setattr('app.conversion.comicinfo.datetime', SnapshotTime)
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="PROCESSING"))
    insert_job(database, candidate_id, state="PAUSED")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")
        api = client.get(f"/api/v1/works/{candidate_id}")

    assert api.status_code == 200
    assert json.loads(api.text) == page.context["work"]


def test_a_work_that_does_not_exist_is_a_404_at_both_surfaces(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    Database(settings.data_path / "ehbot.db")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        assert client.get("/works/9999").status_code == 404
        assert client.get("/api/v1/works/9999").status_code == 404


# ------------------------------------------------ the markup a click needs


def attach_gallery(database: Database, candidate_id: int) -> None:
    """Give the work an ExHentai gallery, which is what offers the GP source.

    `_source_actions` only offers Archive Download when the candidate has a
    gallery id, so without this the button renders disabled and the test would
    pass on a control nobody can press.
    """
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "UPDATE candidates SET ex_gid = ?, ex_gallery_token = ? WHERE id = ?",
            (987654, "appletoken99", candidate_id),
        )


def grant_eh_account(database: Database) -> None:
    """Satisfy R103's availability rule for the paid archive source.

    `configured_sources` no longer treats 「the service object exists」 as
    availability: Archive Download needs an enabled account whose credentials
    were verified. Only this test needs one, so it is created here rather than in
    every fixture.
    """
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "INSERT INTO external_accounts(account_id, kind, label, remote_identity, "
            "enabled, credential_revision, verified_credential_revision, credentials_ref) "
            "VALUES('eh-fixture', 'EH', 'fixture', 'fixture-eh', 1, 1, 1, '')"
        )


def test_the_actions_that_spend_or_destroy_ask_first(tmp_path: Path) -> None:
    """EHBot.md 8.8, on the page that offers every action at once.

    Archive Download spends GP and rejecting sends a work back out of the queue;
    both get a dialog. Taking a torrent or a preview page costs nothing and is
    left as one click, because a confirmation on every button is a confirmation
    on none.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    attach_gallery(database, candidate_id)
    grant_eh_account(database)

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")
        assert page.status_code == 200
        body = page.text

        set_status(database, candidate_id, "PROCESSING")
        job_id = insert_job(database, candidate_id, state="PAUSED")
        download_body = client.get(f"/works/{candidate_id}").text

    base = f"/candidates/{candidate_id}"
    gated, ungated = gated_targets(body), ungated_targets(body)
    # Offered at all -- otherwise the assertion below holds vacuously.
    assert any(
        source["provider"]["code"] == "EXHENTAI" and source["available"]
        for source in page.context["work"]["actions"]["sources"]
    )
    assert f"{base}/exhentai-archive" in gated
    assert f"{base}/exhentai-archive" not in ungated
    assert f"{base}/reject" in gated
    assert f"{base}/reject" not in ungated

    assert f"{base}/torrent" in ungated
    assert f"{base}/telegraph" in ungated
    assert f"{base}/approve" in ungated

    # A task on the timeline is cancelled here as well, and cancelling is as
    # destructive here as it is on the queue.
    assert f"/activity/jobs/{job_id}/cancel" in gated_targets(download_body)
    assert f"/activity/jobs/{job_id}/resume" in ungated_targets(download_body)


def test_pressing_the_archive_button_refetches_a_completed_download(
    tmp_path: Path,
) -> None:
    """The route half of `DownloadService`'s `redownload=True`.

    An old work whose EH archive came down as a web page keeps a COMPLETED
    download row forever, so every re-pack re-read the same bad file and press
    of 「取原档」 queued nothing. The button is the one place an operator says
    「再取一次这个来源」, so the route hands that intent to the queue.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    attach_gallery(database, candidate_id)
    job_id = insert_job(
        database,
        candidate_id,
        state="COMPLETED",
        provider=PROVIDER_EXHENTAI,
        idempotency_key=f"exhentai:{candidate_id}",
    )
    with database.connection() as connection:
        connection.execute("INSERT INTO candidate_approvals(candidate_id, evidence) VALUES(?, 'fixture:approved')", (candidate_id,))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        response = client.post(
            f"/candidates/{candidate_id}/exhentai-archive",
            data={**observed_review(client, candidate_id), "csrf_token": csrf},
        )
        assert response.status_code == 200

    with database._connect() as connection:  # noqa: SLF001
        state = str(
            connection.execute(
                "SELECT state FROM download_jobs WHERE id = ?", (job_id,)
            ).fetchone()[0]
        )
    # Anything but the COMPLETED it was: the press reached the queue. A worker
    # may already have claimed it (no ExHentai credentials are configured here,
    # so it fails fast) -- that is the retry happening, not a no-op.
    assert state != "COMPLETED"


def test_no_action_form_is_swallowed_by_another(tmp_path: Path) -> None:
    # HTML drops a `<form>` nested in another, and this page stacks a review
    # bar, a source bar and one form per timeline node.
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    attach_gallery(database, candidate_id)

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        pages = [client.get(f"/works/{candidate_id}").text]
        set_status(database, candidate_id, "PROCESSING")
        insert_job(database, candidate_id, state="PAUSED")
        pages.append(client.get(f"/works/{candidate_id}").text)

    for page in pages:
        assert nested_form_lines(page) == []


def test_a_gated_action_returns_to_this_page(tmp_path: Path) -> None:
    """The dialog carries the same `return_to` the plain button did.

    A confirmation that loses the return target sends the operator to the queue
    instead of back to the work they were reading.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="PROCESSING"))
    job_id = insert_job(database, candidate_id, state="PAUSED")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        body = client.get(f"/works/{candidate_id}").text

    dialog = body.split(f'action="/activity/jobs/{job_id}/cancel"')[1]
    dialog = dialog.split("</form>")[0]
    assert 'name="return_to"' in dialog
    assert f'value="/works/{candidate_id}"' in dialog


def test_the_return_button_goes_back_to_the_page_it_was_opened_from(
    tmp_path: Path,
) -> None:
    """The reported inconvenience: 返回 always claimed 「候选列表」.

    Opening a work from 已下载 left the sidebar as the only way back, which loses
    the tab, filter, sort and page -- all of which live in the query string. The
    button now names and reaches the list the operator actually came from.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="DOWNLOADED"))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        from_downloaded = client.get(
            f"/works/{candidate_id}",
            headers={"referer": "http://testserver/downloaded?tab=packed&page=2"},
        )
        from_candidates = client.get(
            f"/works/{candidate_id}",
            headers={"referer": "http://testserver/candidates?tab=pending"},
        )

    # A session that has never opened this work -- a bookmark, or a cold start --
    # behaves exactly like the hardcoded link that used to be there. Its own
    # deployment, not just its own client: within one session the origin is
    # deliberately remembered (the next test is about that), and the bootstrap
    # password a fresh `create_app` writes is single-use, so a second app over the
    # same data path cannot be logged into.
    cold_settings = make_settings(tmp_path / "cold")
    cold_database = Database(cold_settings.data_path / "ehbot.db")
    cold_id = asyncio.run(seed_work(cold_database, status="DOWNLOADED"))
    with TestClient(create_app(cold_settings)) as client:
        authenticate(client, cold_settings)
        cold = client.get(f"/works/{cold_id}")

    assert from_downloaded.context["origin"] == {
        "href": "/downloaded?tab=packed&page=2",
        "label": "返回已下载",
    }
    assert "返回已下载" in from_downloaded.text
    assert 'href="/downloaded?tab=packed&amp;page=2"' in from_downloaded.text

    assert from_candidates.context["origin"]["label"] == "返回候选列表"
    assert from_candidates.context["origin"]["href"] == "/candidates?tab=pending"

    assert cold.context["origin"] == {
        "href": "/candidates",
        "label": "返回候选列表",
    }


def test_the_return_button_cannot_be_pointed_off_site(tmp_path: Path) -> None:
    """A referrer and a query parameter are both attacker-supplied.

    Neither may put an absolute URL in the page's own 返回 link, or the app would
    be lending its origin to somebody else's destination.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        by_referer = client.get(
            f"/works/{candidate_id}",
            headers={"referer": "https://evil.example/downloaded"},
        )
        by_query = client.get(
            f"/works/{candidate_id}?return_to=https://evil.example/x"
        )

    for page in (by_referer, by_query):
        assert page.status_code == 200
        assert page.context["origin"]["href"] == "/candidates"
        assert "evil.example" not in page.text


def test_an_action_does_not_demote_the_return_button(tmp_path: Path) -> None:
    """The reported inconvenience: 返回已下载 became 返回候选列表 after any action.

    Every action on this page is a POST that answers 303 back to `/works/{id}`,
    and the referrer the browser sends on that redirect is the detail page
    itself -- which `resolve_origin` excludes, correctly, because a 返回 pointing
    at the page it is drawn on goes nowhere. So the origin fell through to the
    default and an operator working from 已下载 was thrown into 候选列表 the
    moment they pressed 拉取元数据.

    The work's origin is remembered for the session, so it survives the round
    trip that has nothing to say about it.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="DOWNLOADED"))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        opened = client.get(
            f"/works/{candidate_id}",
            headers={"referer": "http://testserver/downloaded?tab=all&sort=title"},
        )
        assert opened.context["origin"]["label"] == "返回已下载"

        # The redirect a POST lands on: no query string, and a referrer that names
        # this same page.
        after_action = client.get(
            f"/works/{candidate_id}",
            headers={"referer": f"http://testserver/works/{candidate_id}"},
        )

    assert after_action.context["origin"] == {
        "href": "/downloaded?tab=all&sort=title",
        "label": "返回已下载",
    }


def test_a_remembered_origin_belongs_to_the_work_it_was_recorded_for(
    tmp_path: Path,
) -> None:
    """Opening a second work must not inherit the first one's list.

    One entry keyed by candidate, rather than a map that would grow with every
    book an operator looked at -- so the guard is that the key is checked, not
    that the value happens to be right.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    first = asyncio.run(seed_work(database, status="DOWNLOADED"))
    second = asyncio.run(add_candidate(database, message_id=78, update_id=901))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        client.get(
            f"/works/{first}",
            headers={"referer": "http://testserver/downloaded?tab=packed"},
        )
        other = client.get(f"/works/{second}")

    assert other.context["origin"] == {
        "href": "/candidates",
        "label": "返回候选列表",
    }


def test_a_remembered_origin_survives_an_unusable_return_to(
    tmp_path: Path,
) -> None:
    """A `return_to` naming no known page does not erase what was remembered.

    `_label_for` would call such a path 返回候选列表 while sending the operator to
    it, which is a button that lies about where it goes. It is refused, and the
    origin recorded when the work was opened is what the page keeps offering.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="DOWNLOADED"))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        client.get(
            f"/works/{candidate_id}",
            headers={"referer": "http://testserver/downloaded?tab=all"},
        )
        page = client.get(f"/works/{candidate_id}?return_to=/retired-page")

    assert page.context["origin"] == {
        "href": "/downloaded?tab=all",
        "label": "返回已下载",
    }
    assert "/retired-page" not in page.text


def test_adjacent_works_offer_previous_and_next_navigation(
    tmp_path: Path,
) -> None:
    """The detail page links the neighbouring works, in id order.

    The 候选 list is newest-first by candidate id, so id order is also the
    order an operator walks the list in: 上一个 is the id immediately below,
    下一个 immediately above. Link sets vanish at the ends rather than link
    somewhere dead.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    first = asyncio.run(seed_work(database, status="PENDING_REVIEW"))
    second = asyncio.run(
        add_candidate(database, message_id=1001, update_id=1101)
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)

        first_page = client.get(f"/works/{first}")
        assert first_page.status_code == 200
        # Newest first: 上一个 is the only neighbour of the oldest work.
        assert first_page.context["prev_work"] is None
        assert first_page.context["next_work"] == second
        assert "上一个作品" not in first_page.text
        assert f'/works/{second}' in first_page.text

        second_page = client.get(f"/works/{second}")
        assert second_page.status_code == 200
        assert second_page.context["prev_work"] == first
        assert second_page.context["next_work"] is None
        assert f'/works/{first}' in second_page.text
        assert "下一个作品" not in second_page.text


def test_manual_eh_ref_repoints_and_clears_stale_torrent(
    tmp_path: Path,
) -> None:
    """A full gallery URL re-points the work and drops the old gallery's facts.

    Setting a new gallery makes the previously fetched torrent meaningless, so
    the write clears `torrent_count`/`torrent_hash`; the metadata scrape pulls
    whatever the *new* gallery actually has. A link carries both the gid and
    the token, which is the only form the metadata scraper can address; a bare
    id without a token is refused below.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="DOWNLOADED"))
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "UPDATE candidates SET ex_gid = 111, ex_gallery_token = 'old', "
            "torrent_count = 3, torrent_hash = 'abc' WHERE id = ?",
            (candidate_id,),
        )

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        response = client.post(
            f"/works/{candidate_id}/eh-ref",
            data={
                **observed_review(client, candidate_id), "csrf_token": csrf,
                "ex_gid": "https://exhentai.org/g/12345/deadbeef",
            },
        )

    assert response.status_code == 303
    assert f"/works/{candidate_id}" in response.headers["location"]
    with database._connect() as connection:  # noqa: SLF001
        row = connection.execute(
            "SELECT ex_gid, ex_gallery_token, torrent_count, torrent_hash "
            "FROM candidates WHERE id = ?",
            (candidate_id,),
        ).fetchone()
    assert row[0] == 12345
    assert row[1] == "deadbeef"
    assert row[2] is None
    assert row[3] is None

    # A bare gid without a token is refused: the scraper cannot address a
    # gallery by number alone, so accepting it would store a dead reference.
    csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
    bare = client.post(
        f"/works/{candidate_id}/eh-ref",
        data={**observed_review(client, candidate_id), "csrf_token": csrf, "ex_gid": "99999"},
    )
    assert bare.status_code == 400
    assert "无法识别画廊" in bare.text


def test_manual_eh_ref_refuses_a_garbage_gallery_id(tmp_path: Path) -> None:
    """Neither URL nor number -> the page comes back with the reason on it."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="PENDING_REVIEW"))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        response = client.post(
            f"/works/{candidate_id}/eh-ref",
            data={**observed_review(client, candidate_id), "csrf_token": csrf, "ex_gid": "not-a-gallery"},
        )

    assert response.status_code == 400
    assert response.context["work"]["candidate_id"] == candidate_id
    assert "无法识别画廊" in response.text


def test_manual_preview_url_is_set_and_cleared(tmp_path: Path) -> None:
    """A pasted Telegraph page is pinned, an empty field clears it, junk is refused."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        saved = client.post(
            f"/works/{candidate_id}/preview",
            data={
                **observed_review(client, candidate_id), "csrf_token": csrf,
                "preview_url": "https://telegra.ph/example-page",
            },
        )
        after_save = client.get(f"/works/{candidate_id}")
        bad = client.post(
            f"/works/{candidate_id}/preview",
            data={**observed_review(client, candidate_id), "csrf_token": csrf, "preview_url": "https://example.com/nope"},
        )
        cleared = client.post(
            f"/works/{candidate_id}/preview",
            data={**observed_review(client, candidate_id), "csrf_token": csrf, "preview_url": ""},
        )
        after_clear = client.get(f"/works/{candidate_id}")

    assert saved.status_code == 303
    assert after_save.context["work"]["preview_url"] == (
        "https://telegra.ph/example-page"
    )
    assert bad.status_code == 400
    assert "无法识别预览链接" in bad.text
    assert cleared.status_code == 303
    assert after_clear.context["work"]["preview_url"] is None


def test_manual_magnet_torrent_is_set_and_cleared(tmp_path: Path) -> None:
    """A pasted magnet is pinned as the work's torrent, empty clears it, junk refused."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    magnet = (
        "magnet:?xt=urn:btih:deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
        "&dn=Book"
    )

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        saved = client.post(
            f"/works/{candidate_id}/torrent",
            data={**observed_review(client, candidate_id), "csrf_token": csrf, "magnet": magnet},
        )
        after_save = client.get(f"/works/{candidate_id}")
        bad = client.post(
            f"/works/{candidate_id}/torrent",
            data={**observed_review(client, candidate_id), "csrf_token": csrf, "magnet": "not a magnet"},
        )
        cleared = client.post(
            f"/works/{candidate_id}/torrent",
            data={**observed_review(client, candidate_id), "csrf_token": csrf, "magnet": ""},
        )
        after_clear = client.get(f"/works/{candidate_id}")

    assert saved.status_code == 303
    assert after_save.context["work"]["magnet_url"] == magnet
    assert after_save.context["work"]["torrent_hash"] == "deadbeef" * 5
    assert bad.status_code == 400
    assert "无法识别磁力链接" in bad.text
    assert cleared.status_code == 303
    assert after_clear.context["work"]["magnet_url"] is None
    assert after_clear.context["work"]["torrent_hash"] is None


def test_editing_metadata_on_a_packed_work_synchronizes_in_place(
    tmp_path: Path,
) -> None:
    """An edit works without the source archive and keeps the published path."""
    import zipfile
    from xml.etree import ElementTree as ET
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    set_status(database, candidate_id, "DOWNLOADED")
    download_id = insert_job(database, candidate_id, state="COMPLETED")
    insert_artifact(
        database, download_id, artifact_type="ARCHIVE", path="/work/source.zip"
    )
    pack_id = insert_job(
        database,
        candidate_id,
        state=CONVERSION_STATE_COMPLETED,
        provider=PROVIDER_CONVERSION,
        idempotency_key=f"convert:{candidate_id}",
    )
    path = settings.library_path / "book.cbz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("ComicInfo.xml", "<ComicInfo><Title>Old</Title><PageCount>1</PageCount></ComicInfo>")
        archive.writestr("001.jpg", b"unchanged-image")
    insert_artifact(database, pack_id, artifact_type="CBZ", path=str(path))

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
        response = client.post(
            f"/candidates/{candidate_id}/metadata",
            data={
                "csrf_token": csrf,
                "field_name": "Title",
                "field_value": "Renamed Book",
                **observed_work(client, candidate_id),
            },
        )

    assert response.status_code == 303
    jobs = asyncio.run(
        DownloadService(database, settings.work_path).list_jobs_for_candidate(
            candidate_id
        )
    )
    repacked = [
        job
        for job in jobs
        if job.provider == PROVIDER_CONVERSION
        and job.state == CONVERSION_STATE_PENDING
    ]
    assert not repacked, [job.state for job in jobs]
    with zipfile.ZipFile(path) as archive:
        assert ET.fromstring(archive.read("ComicInfo.xml")).findtext("Title") == "Renamed Book"
        assert archive.read("001.jpg") == b"unchanged-image"


# --- the 归档路径 form's prefill (R27) ----------------------------------------


def test_an_unarchived_work_prefills_the_rules_path(tmp_path: Path) -> None:
    """「尚未进行归档操作就默认填充按照最新路径规则生成的路由规则」.

    Before this the box was empty: an operator who had just changed the template
    opened a downloaded-but-unpacked book to see where it would land, and the
    field that answers that question said nothing.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    seed_downloaded(database, candidate_id)
    set_metadata(database, candidate_id, Title="书名", Category="同人志")
    asyncio.run(
        database.save_archive_settings(
            {"library_template": "{category}/{title}"}
        )
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    view = page.context["work"]["archive_path"]
    assert (view["directory"], view["filename"]) == ("同人志", "书名")
    assert 'value="同人志"' in page.text
    assert 'value="书名"' in page.text


def test_a_packed_work_prefills_where_the_file_is_not_where_a_rule_would_put_it(
    tmp_path: Path,
) -> None:
    """已归档成功 shows the saved path -- the box is a look, not a decision.

    Prefilling the recomputed path here would tell the operator the book had
    moved when it had not, and 保存归档路径 would then move it for real.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    seed_downloaded(database, candidate_id)
    set_metadata(database, candidate_id, Title="书名", Category="同人志")
    asyncio.run(
        database.save_archive_settings(
            {"library_template": "{category}/{title}"}
        )
    )
    pack_id = insert_job(
        database,
        candidate_id,
        state=CONVERSION_STATE_COMPLETED,
        provider=PROVIDER_CONVERSION,
        idempotency_key=f"convert:{candidate_id}",
    )
    insert_artifact(
        database,
        pack_id,
        artifact_type="CBZ",
        path="/library/旧/书名.cbz",
        relative_path="旧/书名.cbz",
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    view = page.context["work"]["archive_path"]
    assert (view["directory"], view["filename"]) == ("旧", "书名")


def test_an_unarchived_work_keeps_a_path_the_operator_pinned(
    tmp_path: Path,
) -> None:
    """The form must not show a path the next pack is not going to use.

    A pin set before the first pack is where the book *will* land, so the
    template's answer is the wrong half of the pair to show even though nothing
    has been archived yet.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    seed_downloaded(database, candidate_id)
    set_metadata(database, candidate_id, Title="书名", Category="同人志")
    asyncio.run(
        database.save_archive_settings(
            {"library_template": "{category}/{title}"}
        )
    )
    pin_archive_path(database, candidate_id, "亲手/书名.cbz", manual=True)

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    view = page.context["work"]["archive_path"]
    assert (view["directory"], view["filename"]) == ("亲手", "书名")
    assert view["is_manual"] is True

# --- AI paths on the detail page (R29) ---------------------------------------


def insert_ai_suggestion(
    database: Database, candidate_id: int, relative_path: str
) -> None:
    """One cached model answer, written straight to the table.

    The fingerprint is irrelevant to the badge -- that is the point of the
    label, it is a comparison of two paths -- so the test does not compute one.
    The freshness predicate has its own unit tests.
    """
    from pathlib import PurePosixPath

    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "INSERT INTO ai_path_suggestions (candidate_id, fingerprint, "
            "prompt_hash, relative_path, directory, filename, provider_id, "
            "model_name, attempts) VALUES (?, 'fp', 'ph', ?, ?, ?, 1, 'm', 1)",
            (
                candidate_id,
                relative_path,
                str(PurePosixPath(relative_path).parent)
                if len(PurePosixPath(relative_path).parts) > 1
                else "",
                PurePosixPath(relative_path).stem,
            ),
        )


def packed_work(
    database: Database, candidate_id: int, relative: str
) -> None:
    """A completed packaging job with its CBZ recorded at `relative`."""
    seed_downloaded(database, candidate_id)
    pack_id = insert_job(
        database,
        candidate_id,
        state=CONVERSION_STATE_COMPLETED,
        provider=PROVIDER_CONVERSION,
        idempotency_key=f"convert:{candidate_id}",
    )
    insert_artifact(
        database,
        pack_id,
        artifact_type="CBZ",
        path=f"/library/{relative}",
        relative_path=relative,
    )


class TestAiArchivePath:
    def test_a_path_the_cache_owns_is_badged(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))
        packed_work(database, candidate_id, "同人志/作者/作品.cbz")
        insert_ai_suggestion(database, candidate_id, "同人志/作者/作品.cbz")

        with TestClient(create_app(settings)) as client:
            authenticate(client, settings)
            page = client.get(f"/works/{candidate_id}")

        assert page.context["work"]["archive_path"]["is_ai"] is True
        assert 'data-code="ai"' in page.text

    def test_a_rename_takes_the_badge_off(self, tmp_path: Path) -> None:
        """人工改名之后自然不再是 AI 路径 -- the label is a comparison."""
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))
        packed_work(database, candidate_id, "同人志/作者/作品.cbz")
        pin_archive_path(database, candidate_id, "亲手/名字.cbz", manual=True)
        insert_ai_suggestion(database, candidate_id, "同人志/作者/作品.cbz")

        with TestClient(create_app(settings)) as client:
            authenticate(client, settings)
            page = client.get(f"/works/{candidate_id}")

        assert page.context["work"]["archive_path"]["is_ai"] is False
        assert 'data-code="ai"' not in page.text

    def test_ai_mode_without_a_cache_does_not_show_the_template_answer(
        self, tmp_path: Path
    ) -> None:
        """操作员侧不撒谎: no cache means no prefill, not the fallback template's
        answer -- the packer has not committed to it and may not."""
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))
        seed_downloaded(database, candidate_id)
        set_metadata(database, candidate_id, Title="书名", Category="同人志")
        asyncio.run(
            database.save_archive_settings(
                {"library_template": "{category}/{title}", "path_source": "ai"}
            )
        )

        with TestClient(create_app(settings)) as client:
            authenticate(client, settings)
            page = client.get(f"/works/{candidate_id}")

        view = page.context["work"]["archive_path"]
        assert view["relative_path"] is None
        assert (view["directory"], view["filename"]) == ("", "")
        # The archive-path inputs specifically: the metadata editor legitimately
        # carries the same word in its own fields.
        assert 'id="archive-directory"' in page.text
        assert 'value="同人志"' not in page.text.split('id="archive-directory"')[1].split(">")[0]


class TestPurgeFromThePage:
    """彻底删除 on `/works/{id}`: the candidate itself goes (R50).

    The record removal and the file removal are two dialogs on the same route,
    chosen by `mode`, so the tests that matter are that the safe one keeps the
    files, the destructive one takes them, and running work leaves durable stop
    information while its business records disappear.
    """

    def test_deleting_a_work_returns_to_the_list_and_the_work_is_gone(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))

        with TestClient(create_app(settings), follow_redirects=False) as client:
            authenticate(client, settings)
            csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
            response = client.post(
                f"/candidates/{candidate_id}/delete",
                data={
                    "csrf_token": csrf,
                    "mode": "delete",
                    "return_to": "/candidates/pending?sort=title",
                    **observed_review(client, candidate_id),
                },
            )

            assert response.status_code == 303
            assert response.headers["location"].startswith("/candidates/pending?sort=title&notice=")
            # The work is gone for the session that deleted it; no reload
            # is needed for the page to stop answering at its old URL.
            assert client.get(f"/works/{candidate_id}").status_code == 404

    def test_the_default_mode_keeps_the_files_on_disk(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))
        archive = settings.work_path / "source.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(b"payload")
        seed_downloaded(database, candidate_id, archive_path=str(archive))

        with TestClient(create_app(settings), follow_redirects=False) as client:
            authenticate(client, settings)
            csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
            client.post(
                f"/candidates/{candidate_id}/delete",
                data={"csrf_token": csrf, "mode": "delete", **observed_review(client, candidate_id)},
            )

        assert archive.exists()

    def test_deleting_the_files_takes_the_cbz_too(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))
        pack_id = insert_job(
            database,
            candidate_id,
            state="COMPLETED",
            provider=PROVIDER_CONVERSION,
            idempotency_key=f"convert:{candidate_id}",
        )
        cbz = settings.library_path / "作者" / "作品.cbz"
        cbz.parent.mkdir(parents=True, exist_ok=True)
        cbz.write_bytes(b"payload")
        insert_artifact(
            database,
            pack_id,
            artifact_type="CBZ",
            path=str(cbz),
            relative_path="作者/作品.cbz",
        )

        with TestClient(create_app(settings), follow_redirects=False) as client:
            authenticate(client, settings)
            csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
            client.post(
                f"/candidates/{candidate_id}/delete",
                data={"csrf_token": csrf, "mode": "delete-files", **observed_review(client, candidate_id)},
            )
            client.portal.call(client.app.state.archived_work_service.process_removals)

        assert not cbz.exists()
        assert not cbz.parent.exists()

    def test_a_paused_work_is_deleted_without_requiring_prior_cancellation(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database, status="DOWNLOADED"))
        # PAUSED, not PENDING: the running worker claims a pending job and
        # fails it before the request arrives, which would turn this into a
        # test about the worker. Removal needs no asynchronous stop for PAUSED.
        job_id = insert_job(database, candidate_id, state="PAUSED")
        insert_artifact(
            database, job_id, artifact_type="ARCHIVE", path="/work/source.zip"
        )

        with TestClient(create_app(settings), follow_redirects=False) as client:
            authenticate(client, settings)
            csrf = client.get(f"/works/{candidate_id}").context["csrf_token"]
            response = client.post(
                f"/candidates/{candidate_id}/delete",
                data={"csrf_token": csrf, "mode": "delete", **observed_review(client, candidate_id)},
            )
            still_there = client.get(f"/works/{candidate_id}")

        assert response.status_code == 303
        assert still_there.status_code == 404

    def test_the_delete_buttons_are_on_the_page_at_every_stage(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(tmp_path)
        database = Database(settings.data_path / "ehbot.db")
        candidate_id = asyncio.run(seed_work(database))

        with TestClient(create_app(settings)) as client:
            authenticate(client, settings)
            page = client.get(f"/works/{candidate_id}")

        assert f'action="/candidates/{candidate_id}/delete"' in page.text
        assert 'value="delete-files"' in page.text


def test_a_work_without_a_gallery_id_says_so_and_asks_before_approving(
    tmp_path: Path,
) -> None:
    """R59: the restriction is stated on the page, not only in the dialog.

    A no-id work can still be approved by hand; what it cannot be is quietly
    deduplicated or decided by a rule, so the overview carries the sentence and
    the approve button is a confirm.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200
    assert "无画廊 ID" in page.text
    assert "不会被自动审批规则处理" in page.text
    base = f"/candidates/{candidate_id}"
    assert f"{base}/approve" in gated_targets(page.text)
    assert f"{base}/approve" not in ungated_targets(page.text)


def test_an_automatic_rejection_shows_what_the_rule_matched(
    tmp_path: Path,
) -> None:
    """R60: a rejection has to be readable back, not just announced.

    The audit row already stored the per-condition verdicts and the metadata the
    rule read; this pins that the detail page renders them instead of leaving
    「命中规则「X」」 as the whole explanation.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="REJECTED"))
    asyncio.run(
        database.record_review_action(
            candidate_id,
            "AUTO_REJECT",
            AUTO_OPERATOR,
            {
                "rule_id": 3,
                "rule_name": "拒 cosplay",
                "rule_version": 2,
                "dsl_snapshot": '{Category} LIKE "%cosplay%"',
                "condition": {"kind": "group"},
                "conditions": [
                    {
                        "dsl": '{Category} LIKE "%cosplay%"',
                        "field": "Category",
                        "operator": "LIKE",
                        "matched": False,
                    },
                    {
                        "dsl": '{TAG} EXISTS("NTR")',
                        "field": "TAG",
                        "operator": "EXISTS",
                        "matched": True,
                    },
                ],
                "metadata": {"Category": "Manga", "Tags": "netorare"},
                "download_job_ids": [],
            },
        )
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200
    assert "匹配详情" in page.text
    assert "TAG} EXISTS" in page.text
    assert "NTR" in page.text
    assert "判定时读到的值" in page.text
    assert "Category = Manga" in page.text


def test_a_metadata_rule_rejection_names_its_source(tmp_path: Path) -> None:
    """R60: the third rejection path is labelled for what it is.

    A source's own metadata rules can reject during enrichment. Read from the
    audit trail, the origin has to say 「来源元数据规则」 rather than being folded
    in with an automatic approval rule.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database, status="REJECTED"))
    with database._connect() as connection:  # noqa: SLF001
        connection.execute(
            "UPDATE candidates SET filter_result = 'IGNORE', "
            "filter_reason = ? WHERE id = ?",
            ("包含禁用 Tag NTR", candidate_id),
        )
    asyncio.run(
        database.record_review_action(
            candidate_id,
            "METADATA_RULE",
            "system",
            {"result": "IGNORE", "reason": "包含禁用 Tag NTR", "source_id": 1},
        )
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")

    assert page.status_code == 200
    assert "来源元数据规则" in page.text
    assert "包含禁用 Tag NTR" in page.text


def _href_with(text: str, marker: str) -> str:
    """The `href` of the element carrying `marker`, as a browser reads it."""
    match = re.search(r'href="([^"]*)"[^>]*' + marker, text) or re.search(
        marker + r'[^>]*href="([^"]*)"', text
    )
    assert match, f"no element matching {marker}"
    return match.group(1)


def test_the_metadata_tags_are_display_only(tmp_path: Path) -> None:
    """R86: only candidate/downloaded lists offer tag filtering."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_work(database))
    set_metadata(database, candidate_id, Tags="巨乳, big breasts")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}").text

    assert '<span class="ui-tag">巨乳</span>' in page
    assert '<span class="ui-tag">big breasts</span>' in page
    assert 'data-tag-exclude=' not in page
