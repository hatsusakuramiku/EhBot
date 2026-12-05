import asyncio
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.auto_approval.service import AutomaticApprovalService
from app.auto_approval.sweeper import SWEEP_BATCH_SIZE, AutoApprovalSweeper
from app.candidates.ingestor import CandidateIngestor
from app.config import Settings
from app.db.database import Database
from app.downloads.service import DownloadService
from app.main import create_app
from app.review.models import REVIEW_APPROVE, REVIEW_REJECT
from tests.ingest_admission import permit_all_message_types
from tests.telegram_accounts import with_fixture_bot, bot_transport
from app.connections.runtime import current_account_context


def _settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


@with_fixture_bot
async def _seed_candidate(database: Database) -> int:
    await database.initialize()
    await permit_all_message_types(database)
    await database.configure_telegram_source(
        account_id=current_account_context.get().account_id,
        source_type="CHANNEL",
        chat_id=-100987,
        display_name="Automatic Approval",
        enabled=True,
        allowed_archive_formats=("zip",),
        max_attachment_size_mb=0,
    )
    await database.save_telegram_updates(
        [{
            "update_id": 987,
            "channel_post": {
                "message_id": 1,
                "date": 1_700_000_000,
                "chat": {"id": -100987, "title": "Automatic Approval"},
                # A gallery link, because automatic rules never decide a
                # candidate without a gallery id (R59) -- the message would
                # still become a candidate, but no rule would ever see it.
                "caption": "Automatic Title\nhttps://exhentai.org/g/4242/fixtureTok/",
                "document": {
                    "file_id": "archive",
                    "file_unique_id": "archive-unique",
                    "file_name": "archive.zip",
                    "file_size": 1024,
                },
            },
        }]
    )
    await CandidateIngestor(database).process_pending_updates()
    candidate_id = (
        await database.list_candidates(status="NEEDS_INFO")
    )[0].candidate_id
    # Two EXHENTAI-sourced values, so the sweeper's enrichment step finds
    # nothing to fetch and the rule has something to match. A gallery-linked
    # pending candidate is exactly what the enricher looks for, and these tests
    # must not depend on the network. The title is one of them because R62 made
    # the gallery -- not the caption -- the source of a name, and the rules
    # under test match `{Title}`.
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "INSERT INTO metadata_values (candidate_id, field_name, field_value,"
            " value_source, confidence, is_manual) VALUES (?, 'Pages', '12',"
            " 'EXHENTAI', 0.9, 0)",
            (candidate_id,),
        )
        connection.execute(
            "INSERT INTO metadata_values (candidate_id, field_name, field_value,"
            " value_source, confidence, is_manual) VALUES (?, 'Title',"
            " 'Automatic Title', 'EXHENTAI', 0.9, 0)",
            (candidate_id,),
        )
        connection.execute(
            "UPDATE candidates SET status = 'PENDING_REVIEW', "
            "filter_result = 'ACCEPT', filter_reason = '', preview_url = ? "
            "WHERE id = ?",
            # R103 retired the Bot download provider, so an approval needs a
            # source that still exists; the preview page is the one route a
            # fixture with no account can take.
            ("https://telegra.ph/auto-approval-fixture", candidate_id),
        )
    return candidate_id


def _authenticate(client: TestClient, settings: Settings) -> None:
    password = (settings.data_path / "bootstrap_admin_password").read_text(
        encoding="utf-8"
    )
    login = client.get("/login")
    client.post("/login", data={"username": "admin", "password": password, "csrf_token": login.context["csrf_token"]})
    change = client.get("/settings/passwords")
    client.post("/change-password", data={"expected_revision": client.get("/api/v1/auth/profile").json()["revision"], "current_password": password, "new_password": "new-password-with-12-characters", "confirmation": "new-password-with-12-characters", "csrf_token": change.context["csrf_token"]})


@contextmanager
def _manual_sweep_client(settings: Settings):
    """Drive sweeps on the app loop without a competing startup sweep.

    Startup recovery itself is exercised by test_ingest_followups. These cases
    control the sweep explicitly and assert its count, so the scheduler must
    not consume their candidates first.
    """
    with patch.object(AutoApprovalSweeper, "start", new=AsyncMock()):
        with TestClient(create_app(settings, telegram_transport=bot_transport())) as client:
            yield client


def test_first_matching_auto_rule_approves_enqueues_and_audits(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))
    first = asyncio.run(database.save_auto_approval_rule(
        rule_id=None,
        name="First",
        enabled=True,
        priority=10,
        condition={"kind": "condition", "field": "Title", "operator": "=", "value": "Automatic Title"},
        dsl_snapshot='{Title} = "Automatic Title"',
    ))
    asyncio.run(database.save_auto_approval_rule(
        rule_id=None,
        name="Second",
        enabled=True,
        priority=20,
        condition={"kind": "condition", "field": "Title", "operator": "=", "value": "Automatic Title"},
        dsl_snapshot='{Title} = "Automatic Title"',
    ))

    with TestClient(create_app(settings, telegram_transport=bot_transport())) as client:
        _authenticate(client, settings)
        response = client.get("/candidates")
        assert response.status_code == 200
        page = client.get("/settings/auto-approval")
        assert "已保存规则" in page.text
        assert "First" in page.text

    jobs = asyncio.run(DownloadService(database, settings.work_path).list_jobs_for_candidate(candidate_id))
    actions = asyncio.run(database.list_review_actions(candidate_id))
    audit = next(action for action in actions if action.action == "AUTO_APPROVE")
    assert len(jobs) == 1
    assert audit.details["rule_id"] == first.rule_id
    assert audit.details["rule_version"] == 1
    assert audit.details["metadata"]["Title"] == "Automatic Title"
    assert audit.details["download_job_ids"] == [jobs[0].job_id]


def test_the_sweeper_approves_without_anybody_opening_the_page(
    tmp_path: Path,
) -> None:
    """The reported bug: rules only fired while 待审核 was open.

    `sweep_once` is driven directly rather than by starting the task and
    sleeping -- the schedule is what the setting controls, and a test that waited
    for it would be a slow test of `asyncio.sleep`. No page is requested here at
    all, which is exactly the condition that used to approve nothing.
    """
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="Sweep",
            enabled=True,
            priority=10,
            condition={
                "kind": "condition",
                "field": "Title",
                "operator": "=",
                "value": "Automatic Title",
            },
            dsl_snapshot='{Title} = "Automatic Title"',
        )
    )

    with _manual_sweep_client(settings) as client:
        sweeper = client.app.state.auto_approval_sweeper
        assert sweeper is not None
        assert client.portal.call(sweeper.sweep_once) == 1

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status in {"APPROVED", "PROCESSING", "DOWNLOADED"}
    actions = asyncio.run(database.list_review_actions(candidate_id))
    assert any(action.action == "AUTO_APPROVE" for action in actions)


def test_a_sweep_with_no_matching_rule_approves_nothing(tmp_path: Path) -> None:
    """A sweep is not an approval: with no rule, the queue is left alone."""
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))

    with _manual_sweep_client(settings) as client:
        assert client.portal.call(client.app.state.auto_approval_sweeper.sweep_once) == 0

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status == "PENDING_REVIEW"


def test_one_unapprovable_candidate_does_not_stop_the_sweep() -> None:
    """A sweep is a batch, and a batch must survive one bad row.

    The failure mode this guards is a queue that stops being swept forever
    because the oldest candidate in it happens to raise -- a misconfigured
    provider, or metadata that will not parse. It stays pending for a human and
    the sweep carries on.
    """

    class FakeDatabase:
        async def pending_candidate_ids(
            self,
            limit: int = 100,
            *,
            oldest_first: bool = False,
            require_gallery: bool = False,
        ) -> tuple[int, ...]:
            # The sweeper asks for oldest-first and for gallery-linked rows
            # only; the fake has to accept both or this test would pass against
            # a sweeper that stopped asking.
            assert oldest_first is True
            assert require_gallery is True
            return (1, 2, 3)

    class FakeOrchestrator:
        def __init__(self) -> None:
            self.seen: list[int] = []

        async def apply_automatic_decision(self, candidate_id: int) -> str | None:
            self.seen.append(candidate_id)
            if candidate_id == 2:
                raise RuntimeError("provider is not configured")
            return REVIEW_APPROVE

    class FakeSettings:
        async def auto_approval_interval_minutes(self) -> int:
            return 30

    orchestrator = FakeOrchestrator()
    sweeper = AutoApprovalSweeper(
        FakeDatabase(), orchestrator, FakeSettings()
    )

    assert asyncio.run(sweeper.sweep_once()) == 2
    assert orchestrator.seen == [1, 2, 3]


def test_the_sweep_reads_the_oldest_candidates_first(tmp_path: Path) -> None:
    """A batch ceiling only works as a queue if the oldest row is next.

    `pending_candidate_ids` answers newest-first for the trial run, which reads
    「这条规则会命中刚到的东西吗」. For the sweeper that order is a window that
    never moves: with more pending candidates than `SWEEP_BATCH_SIZE`, every pass
    re-read the same newest page, so a candidate no rule matched sat at the top of
    it forever and everything older than the hundredth row was never evaluated at
    all. The sweeper therefore asks for the other order.
    """
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(_seed_candidate(database))

    def _add_pending(count: int) -> None:
        with database._connect() as connection:  # noqa: SLF001
            for index in range(count):
                # Distinct gallery ids: the sweeper only reads gallery-linked
                # rows (R59), so a row without one would never be examined and
                # this test would be asserting on a population the sweeper does
                # not use.
                connection.execute(
                    "INSERT INTO candidates "
                    "(status, filter_result, filter_reason, ex_gid) "
                    "VALUES ('PENDING_REVIEW', 'ACCEPT', '', ?)",
                    (90_000 + index,),
                )

    _add_pending(SWEEP_BATCH_SIZE + 5)

    newest = asyncio.run(
        database.pending_candidate_ids(
            limit=SWEEP_BATCH_SIZE, require_gallery=True
        )
    )
    oldest = asyncio.run(
        database.pending_candidate_ids(
            limit=SWEEP_BATCH_SIZE, oldest_first=True, require_gallery=True
        )
    )

    assert len(newest) == len(oldest) == SWEEP_BATCH_SIZE
    # The five oldest rows are the ones a newest-first window could never reach.
    stranded = set(oldest) - set(newest)
    assert stranded, "a full batch must leave older rows outside the window"

    seen: list[int] = []

    class RecordingOrchestrator:
        async def apply_automatic_decision(self, candidate_id: int) -> str | None:
            seen.append(candidate_id)
            return None

    class FakeSettings:
        async def auto_approval_interval_minutes(self) -> int:
            return 30

    sweeper = AutoApprovalSweeper(
        database, RecordingOrchestrator(), FakeSettings()
    )
    assert asyncio.run(sweeper.sweep_once()) == 0

    assert seen == list(oldest)
    assert stranded <= set(seen)


def test_the_sweep_round_robin_cursor_reaches_rows_after_a_stuck_batch() -> None:
    calls: list[int | None] = []

    class FakeDatabase:
        async def pending_candidate_ids(
            self,
            limit: int = 100,
            *,
            oldest_first: bool = False,
            require_gallery: bool = False,
            after_id: int | None = None,
        ) -> tuple[int, ...]:
            assert oldest_first and require_gallery and limit == SWEEP_BATCH_SIZE
            calls.append(after_id)
            return (1, 2) if after_id is None else (101,)

    class FakeOrchestrator:
        async def apply_automatic_decision(self, candidate_id: int) -> str | None:
            return None

    class FakeSettings:
        async def auto_approval_interval_minutes(self) -> int:
            return 30

    sweeper = AutoApprovalSweeper(FakeDatabase(), FakeOrchestrator(), FakeSettings())
    assert asyncio.run(sweeper.sweep_once()) == 0
    assert asyncio.run(sweeper.sweep_once()) == 0
    assert calls == [None, 2]


# ---------------------------------------------------------------------------
#  元数据优先 (item 3)
# ---------------------------------------------------------------------------


def test_the_sweep_fetches_metadata_before_it_judges_the_batch() -> None:
    """A rule reads metadata, so a batch is enriched before it is evaluated.

    Enrichment used to happen only in `_render_candidates`, so the unattended
    sweep judged exactly the candidates nobody had opened: 「{Category} = 'Manga'」
    could not match a gallery that had never been read, and the candidate was
    left pending as though no rule applied to it. That is a decision taken with
    no evidence, not an absence of a match.
    """
    order: list[str] = []

    class FakeDatabase:
        async def pending_candidate_ids(
            self,
            limit: int = 100,
            *,
            oldest_first: bool = False,
            require_gallery: bool = False,
        ) -> tuple[int, ...]:
            return (7, 8)

    class FakeOrchestrator:
        async def apply_automatic_decision(self, candidate_id: int) -> str | None:
            order.append(f"judge:{candidate_id}")
            return None

    class FakeSettings:
        async def auto_approval_interval_minutes(self) -> int:
            return 30

    async def enricher(candidate_ids) -> int:
        # One call for the whole batch: gdata takes 25 galleries per request, so
        # a hundred candidates must not become a hundred requests.
        order.append(f"enrich:{tuple(candidate_ids)}")
        return len(tuple(candidate_ids))

    sweeper = AutoApprovalSweeper(
        FakeDatabase(),
        FakeOrchestrator(),
        FakeSettings(),
        metadata_enricher=enricher,
    )

    assert asyncio.run(sweeper.sweep_once()) == 0
    assert order == ["enrich:(7, 8)", "judge:7", "judge:8"]


def test_an_unreachable_metadata_source_does_not_stop_the_sweep() -> None:
    """Best-effort: ExHentai being down means deciding less, not stopping."""
    judged: list[int] = []

    class FakeDatabase:
        async def pending_candidate_ids(
            self,
            limit: int = 100,
            *,
            oldest_first: bool = False,
            require_gallery: bool = False,
        ) -> tuple[int, ...]:
            return (1, 2)

    class FakeOrchestrator:
        async def apply_automatic_decision(self, candidate_id: int) -> str | None:
            judged.append(candidate_id)
            return REVIEW_APPROVE

    class FakeSettings:
        async def auto_approval_interval_minutes(self) -> int:
            return 30

    async def exploding(candidate_ids) -> int:
        raise RuntimeError("gdata unreachable")

    sweeper = AutoApprovalSweeper(
        FakeDatabase(),
        FakeOrchestrator(),
        FakeSettings(),
        metadata_enricher=exploding,
    )

    assert asyncio.run(sweeper.sweep_once()) == 2
    assert judged == [1, 2]


def test_the_running_app_wires_metadata_enrichment_into_the_sweep(
    tmp_path: Path,
) -> None:
    """Only a test through `create_app` can catch an unwired callable.

    A sweeper built by hand takes the enricher a test hands it, so it would pass
    just as happily if `wiring.py` never passed one -- which is how `auto_pack`
    silently never ran for a release.
    """
    settings = _settings(tmp_path)
    with TestClient(create_app(settings, telegram_transport=bot_transport())) as client:
        sweeper = client.app.state.auto_approval_sweeper
        assert sweeper._metadata_enricher is not None  # noqa: SLF001
        # No ExHentai reference on this candidate, so the enricher is reached and
        # answers「nothing to do」 without an HTTP call.
        assert client.portal.call(sweeper._enrich_metadata, (1,)) is None  # noqa: SLF001


def _matching_condition() -> dict:
    return {
        "kind": "condition",
        "field": "Title",
        "operator": "=",
        "value": "Automatic Title",
    }


def test_a_reject_rule_rejects_and_audits_the_rule(tmp_path: Path) -> None:
    """驳回 is the same shared rule pool, dispatched to the other action.

    No download is enqueued, the candidate lands in REJECTED, and the audit
    records the full rule snapshot exactly the way an automatic approval does --
    so a dispute can be settled against the rule version that fired.
    """
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))
    rule = asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="No NTR",
            enabled=True,
            priority=10,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
            action=REVIEW_REJECT,
        )
    )

    with _manual_sweep_client(settings) as client:
        sweeper = client.app.state.auto_approval_sweeper
        assert client.portal.call(sweeper.sweep_once) == 1

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status == "REJECTED"
    # The rule name is the candidate's reason, so 「已驳回」 says why without
    # opening the timeline.
    assert detail.filter_reason == "命中规则「No NTR」"
    jobs = asyncio.run(
        DownloadService(database, settings.work_path).list_jobs_for_candidate(
            candidate_id
        )
    )
    assert not jobs
    actions = asyncio.run(database.list_review_actions(candidate_id))
    audit = next(action for action in actions if action.action == "AUTO_REJECT")
    assert audit.details["rule_id"] == rule.rule_id
    assert audit.details["rule_version"] == 1
    assert audit.details["metadata"]["Title"] == "Automatic Title"
    assert audit.details["download_job_ids"] == []


def test_priority_interleaves_approve_and_reject_rules(tmp_path: Path) -> None:
    """One pool, one order: the first match wins whatever its action is.

    The reject rule is given the smaller priority, so it decides first even
    though an approve rule also matches -- the configuration that lets an
    operator say 「先剔除，再放行」.
    """
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="Reject first",
            enabled=True,
            priority=10,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
            action=REVIEW_REJECT,
        )
    )
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="Approve the rest",
            enabled=True,
            priority=20,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
            action=REVIEW_APPROVE,
        )
    )

    with _manual_sweep_client(settings) as client:
        assert client.portal.call(client.app.state.auto_approval_sweeper.sweep_once) == 1

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status == "REJECTED"
    assert detail.filter_reason == "命中规则「Reject first」"
    jobs = asyncio.run(
        DownloadService(database, settings.work_path).list_jobs_for_candidate(
            candidate_id
        )
    )
    assert not jobs


def test_an_approve_rule_outranks_a_reject_rule_when_it_is_first(
    tmp_path: Path,
) -> None:
    """Priority also cuts the other way: the reject rule loses if it is second.

    This is the mirror of `test_priority_interleaves_approve_and_reject_rules`;
    together they pin the ordering to `(priority, id)` rather than to the action.
    """
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="Approve first",
            enabled=True,
            priority=10,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
            action=REVIEW_APPROVE,
        )
    )
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="Reject the rest",
            enabled=True,
            priority=20,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
            action=REVIEW_REJECT,
        )
    )

    with _manual_sweep_client(settings) as client:
        # Assert the rule decision before an unconfigured download worker can
        # claim the queued fixture and mark it failed.
        client.portal.call(client.app.state.download_service.stop)
        assert client.portal.call(client.app.state.auto_approval_sweeper.sweep_once) == 1

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status in {"APPROVED", "PROCESSING", "DOWNLOADED"}
    jobs = asyncio.run(
        DownloadService(database, settings.work_path).list_jobs_for_candidate(
            candidate_id
        )
    )
    assert len(jobs) == 1


def test_a_disabled_reject_rule_never_fires(tmp_path: Path) -> None:
    """`enabled` gates both actions; the pool filter did not move."""
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_candidate(database))
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="Parked reject",
            enabled=False,
            priority=1,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
            action=REVIEW_REJECT,
        )
    )

    with _manual_sweep_client(settings) as client:
        assert client.portal.call(client.app.state.auto_approval_sweeper.sweep_once) == 0

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status == "PENDING_REVIEW"


async def _seed_galleryless_candidate(database: Database) -> int:
    """A photo-only candidate: a work with no gallery id.

    Allowed as a candidate (R59 kept the relaxation), but no rule may decide it.
    """
    await database.initialize()
    await permit_all_message_types(database)
    await database.configure_telegram_source(
        source_type="CHANNEL",
        chat_id=-100986,
        display_name="No Gallery",
        enabled=True,
        allowed_archive_formats=("zip",),
        max_attachment_size_mb=0,
    )
    await database.save_telegram_updates(
        [{
            "update_id": 986,
            "channel_post": {
                "message_id": 2,
                "date": 1_700_000_100,
                "chat": {"id": -100986, "title": "No Gallery"},
                "caption": "Automatic Title",
                "photo": [
                    {
                        "file_id": "no-gallery-photo",
                        "file_unique_id": "no-gallery-photo-unique",
                        "width": 800,
                        "height": 1200,
                    }
                ],
            },
        }]
    )
    await CandidateIngestor(database).process_pending_updates()
    candidate_id = (
        await database.list_candidates(status="NEEDS_INFO")
    )[0].candidate_id
    # The rule under test matches `{Title}`, which comes from the gallery now
    # (R62), and `matching_rule` only looks at a 待审核 candidate -- so the
    # fixture supplies both, the way a scrape would.
    with database.connection() as connection:
        connection.execute(
            "INSERT INTO metadata_values (candidate_id, field_name, field_value,"
            " value_source, confidence, is_manual) VALUES (?, 'Title',"
            " 'Automatic Title', 'EXHENTAI', 0.9, 0)",
            (candidate_id,),
        )
        connection.execute(
            "UPDATE candidates SET status = 'PENDING_REVIEW', "
            "filter_result = 'ACCEPT', filter_reason = '', preview_url = ? "
            "WHERE id = ?",
            # R103 retired the Bot download provider, so an approval needs a
            # source that still exists; the preview page is the one route a
            # fixture with no account can take.
            ("https://telegra.ph/auto-approval-fixture", candidate_id),
        )
    return candidate_id


def test_a_candidate_without_a_gallery_id_is_never_decided(tmp_path: Path) -> None:
    """R59: automatic rules need an identity they can recognise again.

    A work with no gallery id cannot be deduplicated, so a rule that decided it
    would be unauditable -- the same book re-posted tomorrow is a new candidate.
    It stays for a human, and it is excluded from the sweep's batch (or a
    backlog of them would starve every candidate behind it) and from the trial
    run. The last assertion shows the only thing that changed for the second
    lookup is the gallery id: the metadata is identical.
    """
    settings = _settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(_seed_galleryless_candidate(database))
    asyncio.run(
        database.save_auto_approval_rule(
            rule_id=None,
            name="ByTitle",
            enabled=True,
            priority=5,
            condition=_matching_condition(),
            dsl_snapshot='{Title} = "Automatic Title"',
        )
    )
    rule = asyncio.run(database.list_auto_approval_rules())[0]
    service = AutomaticApprovalService(database)

    assert asyncio.run(service.matching_rule(candidate_id)) is None
    assert asyncio.run(service.preview(rule)) == ()

    with _manual_sweep_client(settings) as client:
        assert client.portal.call(client.app.state.auto_approval_sweeper.sweep_once) == 0

    detail = asyncio.run(database.get_candidate(candidate_id))
    assert detail is not None
    assert detail.status == "PENDING_REVIEW"

    asyncio.run(database.set_candidate_eh_ref(candidate_id, 31337, "tokZ"))
    match = asyncio.run(service.matching_rule(candidate_id))
    assert match is not None
    assert match.rule.name == "ByTitle"
    assert asyncio.run(service.preview(rule)) == (candidate_id,)
