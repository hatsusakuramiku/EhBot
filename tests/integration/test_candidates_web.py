import asyncio
from html import unescape
from pathlib import Path
from urllib.parse import unquote_plus
import re
import sqlite3

from fastapi.testclient import TestClient

from app.candidates.ingestor import CandidateIngestor
from app.config import Settings
from app.db.database import Database
from app.main import create_app
from tests.ingest_admission import permit_all_message_types
from tests.work_commands import observed_review, observed_review_form
from tests.integration.test_review_actions import (
    give_preview_page,
    seed_candidate as seed_review_candidate,
)
from tests.telegram_accounts import bot_transport
from tests.integration.markup import (
    gated_targets,
    nested_form_lines,
    ungated_targets,
)


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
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


async def configure_source(database: Database) -> None:
    await database.initialize()
    # These fixtures use photo-only messages, which R50's shipped parse scheme
    # (gallery links only) would drop before they became candidates. The policy
    # itself is covered by `test_parse_rules`; here it is put back to the old
    # permissive behaviour so the queue tests keep testing the queue.
    await permit_all_message_types(database)
    await database.configure_telegram_source(
        source_type="CHANNEL",
        chat_id=-100123,
        display_name="Fixture Channel",
        enabled=True,
        allowed_archive_formats=("zip", "rar", "7z", "cbz"),
        max_attachment_size_mb=0,
    )


async def seed_candidate(
    database: Database,
    *,
    update_id: int = 300,
    message_id: int = 60,
    title: str = "Queue Fixture Comic",
) -> int:
    """One candidate whose only attachment is a photo.

    A photo is not a downloadable archive, which is what makes this fixture the
    right one for the read-only assertions: the candidate stays in 待审核 no
    matter what the review rules do.

    Since R62 the caption is not a title, so the fixture writes the name the way
    a gallery scrape would -- an `EXHENTAI` row -- and lets the metadata
    re-evaluation move the candidate out of 待补充. These tests are about the
    queue, not about where a name comes from.
    """
    await configure_source(database)
    await database.save_telegram_updates(
        [
            {
                "update_id": update_id,
                "channel_post": {
                    "message_id": message_id,
                    "date": 1_700_000_100,
                    "chat": {"id": -100123, "title": "Fixture Channel"},
                    "caption": title,
                    "photo": [
                        {
                            "file_id": f"queue-photo-{update_id}",
                            "file_unique_id": f"queue-photo-{update_id}-uniq",
                            "width": 800,
                            "height": 1200,
                        }
                    ],
                },
            }
        ]
    )
    await CandidateIngestor(database).process_pending_updates()
    return await _name_like_a_scrape(database, title)


async def _name_like_a_scrape(database: Database, title: str) -> int:
    """Give the newest 待补充 candidate a scraped title, and return its id."""
    candidate_id = (
        await database.list_candidates(status="NEEDS_INFO")
    )[0].candidate_id
    await database.set_candidate_metadata_value(
        candidate_id, "Title", title, "EXHENTAI", 0.6
    )
    await database.re_evaluate_candidate_metadata_rules(candidate_id)
    return candidate_id


async def seed_candidate_with_gallery(database: Database) -> None:
    """The photo fixture plus a gallery id.

    Two R59 rules read the gallery id: a candidate without one is still created
    (and still approvable by hand) but its approve button asks first, and no
    automatic rule will decide it. Tests that are about the ordinary approve
    path need the gallery-linked shape, which is also the only shape new
    gallery posts have.
    """
    candidate_id = await seed_candidate(database)
    await database.set_candidate_eh_ref(candidate_id, 5150, "fixtureTok")


async def seed_archive_candidate(
    database: Database,
    *,
    update_id: int,
    message_id: int,
    title: str,
) -> int:
    """A candidate with a real archive attachment, so it can be approved."""
    await configure_source(database)
    await database.save_telegram_updates(
        [
            {
                "update_id": update_id,
                "channel_post": {
                    "message_id": message_id,
                    "date": 1_700_000_200,
                    "chat": {"id": -100123, "title": "Fixture Channel"},
                    "caption": title,
                    "document": {
                        "file_id": f"archive-{update_id}",
                        "file_unique_id": f"archive-{update_id}-uniq",
                        "file_name": f"archive-{update_id}.zip",
                        "mime_type": "application/zip",
                        "file_size": 4096,
                    },
                },
            }
        ]
    )
    await CandidateIngestor(database).process_pending_updates()
    return await _name_like_a_scrape(database, title)


def set_status(database: Database, candidate_id: int, status: str) -> None:
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "UPDATE candidates SET status = ? WHERE id = ?",
            (status, candidate_id),
        )


def set_metadata(
    database: Database, candidate_id: int, field_name: str, field_value: str
) -> None:
    """Write a scraped metadata value, the way an enrichment pass would.

    `value_source` is EXHENTAI rather than OPERATOR so the row is indistinguishable
    from a real scrape: the facet sidebar reads whatever is in the table, and a
    fixture that only ever wrote manual values would not exercise that.
    """
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "INSERT INTO metadata_values (candidate_id, field_name, field_value,"
            " value_source, confidence, is_manual) VALUES (?,?,?,'EXHENTAI',0.9,0)",
            (candidate_id, field_name, field_value),
        )


def href_with(text: str, marker: str) -> str:
    """The `href` of the one element carrying `marker`, as a browser reads it.

    Written as a search rather than an equality assertion because the query
    string's parameter order is Starlette's business, not this test's -- what
    matters is which parameters survive. `unescape` is what makes the result
    usable as a URL: the document escapes `&` as `&amp;`, and a client that
    replayed the raw attribute would request `amp;page=2`.
    """
    match = re.search(r'href="([^"]*)"[^>]*' + marker, text) or re.search(
        marker + r'[^>]*href="([^"]*)"', text
    )
    assert match, f"no element matching {marker}"
    return unescape(match.group(1))


def test_authenticated_user_can_view_pending_candidate_queue(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get("/candidates")

    assert response.status_code == 200
    # The tab's name comes from `candidate_tab_view`, so the heading is the tab
    # name and nothing else -- the old page's「待审核队列」was a second label.
    assert "待审核" in response.text
    assert "Queue Fixture Comic" in response.text
    # The card links wherever the DTO says, which R5 leaves as the work path.
    assert 'href="/works/1"' in response.text
    # Rewritten on the design system, so the legacy light lock is gone.
    assert 'data-legacy="true"' not in response.text
    # Grid by default; the tab strip carries all six tabs with their counts.
    assert "ui-cover-grid" in response.text
    for href in (
        "/candidates/all",
        "/candidates/needs-info",
        "/candidates/approved",
        "/candidates/rejected",
        "/candidates/failed",
    ):
        assert f'href="{href}"' in response.text


def test_each_tab_shows_only_its_own_states(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    pending_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=310, message_id=70, title="Pending Work"
        )
    )
    needs_info_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=311, message_id=71, title="Needs Info Work"
        )
    )
    approved_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=312, message_id=72, title="Approved Work"
        )
    )
    rejected_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=313, message_id=73, title="Rejected Work"
        )
    )
    failed_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=314, message_id=74, title="Failed Work"
        )
    )
    set_status(database, needs_info_id, "NEEDS_INFO")
    set_status(database, approved_id, "PROCESSING")
    set_status(database, rejected_id, "REJECTED")
    set_status(database, failed_id, "FAILED")
    assert pending_id

    expected = {
        "/candidates": "Pending Work",
        "/candidates/needs-info": "Needs Info Work",
        # 已通过 covers APPROVED, PROCESSING and DOWNLOADED: they are one stage
        # from the operator's side, which is why 处理中 stopped being its own tab.
        "/candidates/approved": "Approved Work",
        "/candidates/rejected": "Rejected Work",
        "/candidates/failed": "Failed Work",
    }
    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        for path, title in expected.items():
            response = client.get(path)
            assert response.status_code == 200, path
            assert title in response.text, path
            for other in set(expected.values()) - {title}:
                assert other not in response.text, (path, other)

        everything = client.get("/candidates/all")
        assert everything.status_code == 200
        for title in expected.values():
            assert title in everything.text


def test_retired_processing_path_redirects_to_approved(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        response = client.get("/candidates/processing")

    # 307 rather than 301: a browser that cached a permanent redirect would make
    # the path impossible to reclaim.
    assert response.status_code == 307
    assert response.headers["location"] == "/candidates/approved"


def test_the_link_the_api_hands_out_leads_somewhere(tmp_path: Path) -> None:
    """`candidate_summary` links `/works/{id}`, and R6 made it the real page.

    The card and every JSON client already follow that link. It renders the
    unified detail page now instead of redirecting, and the retired
    `/candidates/{id}` is what redirects -- 307, so a cached response cannot make
    the old path unreclaimable.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        response = client.get("/works/1")
        retired = client.get("/candidates/1")

    assert response.status_code == 200
    assert retired.status_code == 307
    assert retired.headers["location"] == "/works/1"


def test_search_narrows_the_list_and_says_so_when_nothing_matches(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(
        seed_archive_candidate(
            database, update_id=320, message_id=80, title="Alpha Volume"
        )
    )
    asyncio.run(
        seed_archive_candidate(
            database, update_id=321, message_id=81, title="Beta Volume"
        )
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        hit = client.get("/candidates", params={"search": "Alpha"})
        miss = client.get("/candidates", params={"search": "Gamma"})

    assert "Alpha Volume" in hit.text
    assert "Beta Volume" not in hit.text
    # A filtered empty list must not read as an empty queue.
    assert "没有符合条件的候选" in miss.text
    assert "暂无待审核候选" not in miss.text


def test_view_switch_renders_a_table_and_keeps_the_search(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        listed = client.get(
            "/candidates", params={"view": "list", "search": "Fixture"}
        )

    assert "ui-table" in listed.text
    assert "ui-cover-grid" not in listed.text
    # Switching back to the grid must not throw the search away: the view is one
    # parameter of the URL, not a different page. Matched on the link's own words
    # rather than on a state attribute: the inactive link carries none, since
    # `aria-current` is written only on the view actually in effect.
    assert "search=Fixture" in href_with(listed.text, ">封面<")
    # The link that *is* in effect says so, and says it in the one way an anchor
    # can -- `aria-pressed` is defined on a button, so on these two links it
    # announced nothing. (The theme and density toggles in the shell are real
    # buttons and keep `aria-pressed`, which is why this checks the anchors.)
    assert 'aria-current="true"' in listed.text
    assert not re.search(r"<a\b[^>]*aria-pressed", listed.text)


def test_pagination_links_carry_the_current_filter(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(
        seed_archive_candidate(
            database, update_id=330, message_id=90, title="Paged Volume One"
        )
    )
    asyncio.run(
        seed_archive_candidate(
            database, update_id=331, message_id=91, title="Paged Volume Two"
        )
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        first = client.get(
            "/candidates", params={"page_size": 1, "search": "Paged"}
        )
        assert first.status_code == 200
        next_href = href_with(first.text, 'rel="next"')
        assert "page=2" in next_href
        assert "search=Paged" in next_href
        assert "page_size=1" in next_href
        second = client.get(next_href)

    assert second.status_code == 200
    assert "共 2 条，第 2 / 2 页" in second.text


def test_the_filter_sidebar_offers_and_applies_the_values_it_lists(
    tmp_path: Path,
) -> None:
    """The facet groups, and the two ways selections combine.

    Tags are comma-joined in one row, so picking two means 「同时带这两个」 and
    each selection narrows. 作者 holds one value per candidate, so picking two
    means 「任选其一」 -- requiring both would always return nothing, which reads
    as a broken filter rather than a narrow one.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    first = asyncio.run(
        seed_archive_candidate(
            database, update_id=360, message_id=120, title="Facet One"
        )
    )
    second = asyncio.run(
        seed_archive_candidate(
            database, update_id=361, message_id=121, title="Facet Two"
        )
    )
    set_metadata(database, first, "Artist", "Alice")
    set_metadata(database, first, "Tags", "巨乳, 汉语")
    set_metadata(database, second, "Artist", "Bob")
    set_metadata(database, second, "Tags", "巨乳")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        listing = client.get("/candidates")
        by_artist = client.get("/candidates", params={"artist": "Alice"})
        either_artist = client.get(
            "/candidates", params=[("artist", "Alice"), ("artist", "Bob")]
        )
        both_tags = client.get(
            "/candidates", params=[("tags", "巨乳"), ("tags", "汉语")]
        )
        unknown_facet = client.get("/candidates", params={"nonsense": "x"})

    # The sidebar offers what the tab actually contains, with its count.
    assert 'name="artist" value="Alice"' in listing.text
    assert 'name="tags" value="巨乳"' in listing.text

    assert "Facet One" in by_artist.text and "Facet Two" not in by_artist.text
    assert "Facet One" in either_artist.text and "Facet Two" in either_artist.text
    assert "Facet One" in both_tags.text and "Facet Two" not in both_tags.text
    # A name that is not a facet is not a filter: it must not narrow anything,
    # and it must not reach the SQL either.
    assert unknown_facet.status_code == 200
    assert "Facet One" in unknown_facet.text and "Facet Two" in unknown_facet.text


def test_a_card_shows_every_chinese_tag(tmp_path: Path) -> None:
    """R52: the grid truncated to four tags and the list to six.

    Eight tags prove the truncation is gone in both renderings; a fix applied to
    only one of them is the drift this test exists to catch.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate = asyncio.run(
        seed_archive_candidate(
            database, update_id=400, message_id=160, title="Tagged One"
        )
    )
    many = ("巨乳", "中出", "泳装", "校园", "姐姐", "黑丝", "足交", "调教")
    set_metadata(database, candidate, "Tags", ", ".join(many))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        grid = client.get("/candidates").text
        listing = client.get("/candidates", params={"view": "list"}).text

    for tag in many:
        # R61: a tag is a chip now, carrying its two filter actions, so the
        # count still proves nothing was truncated -- the marker is the chip's
        # own data attribute rather than an immediately closed span.
        assert f'data-tag="{tag}"' in grid, tag
        assert f'data-tag="{tag}"' in listing, tag


def test_too_many_values_in_one_facet_is_refused_with_a_message(
    tmp_path: Path,
) -> None:
    """A hand-edited or looping URL must not turn a filter into a table scan."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get(
            "/candidates", params=[("tags", f"tag-{index}") for index in range(9)]
        )

    # The page still renders -- an operator who followed a bad link needs the
    # list back, not a stack trace -- and says why the filter was dropped.
    assert response.status_code == 200
    assert "最多选" in response.text


def test_the_page_ships_the_scaffolding_its_script_upgrades(
    tmp_path: Path,
) -> None:
    """What `candidates.js` needs is in the HTML, and starts inert.

    The keyboard cursor moves between `data-candidate-id` elements and the
    drawer clones a template row -- both are contracts with the markup, so a
    renamed hook would silently cost the operator the keyboard flow and the
    metadata editor. The controls that cannot work without the script ship
    `hidden`: a dead button is worse than no button.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        body = client.get("/candidates").text

    assert 'data-candidate-id="1"' in body
    assert 'name="candidate_ids" value="1"' in body
    assert "static/candidates.js" in body
    # The drawer's row template, with the two slots R5 adds: where a value came
    # from, and whether the next scrape may overwrite it.
    assert "data-metadata-row" in body
    assert 'data-field="source"' in body
    assert 'data-field="lock"' in body
    # Revealed by the script, not by the server.
    assert 'data-metadata-open="1"' in body
    for marker in ("data-metadata-open", "data-select-tools"):
        assert re.search(marker + r'[^>]*hidden', body) or re.search(
            r'hidden[^>]*' + marker, body
        ), f"{marker} must ship hidden"


def test_quick_approve_returns_to_the_tab_it_was_fired_from(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(
        seed_review_candidate(
            database, update_id=340, message_id=100, title="Inline Approve"
        )
    )
    give_preview_page(database, candidate_id)
    set_status(database, candidate_id, "NEEDS_INFO")

    with TestClient(create_app(settings, telegram_transport=bot_transport()), follow_redirects=False) as client:
        authenticate(client, settings)
        page = client.get("/candidates/needs-info")
        response = client.post(
            f"/candidates/{candidate_id}/approve",
            data={
                "csrf_token": page.context["csrf_token"],
                # What the list sends and the detail page does not: its presence
                # is the whole difference between the two callers.
                "tab": "needs_info",
                **observed_review_form(client, [candidate_id]),
            },
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/candidates/needs-info"
    candidate = asyncio.run(database.get_candidate(candidate_id))
    assert candidate is not None
    assert candidate.status == "APPROVED"


def test_quick_approve_without_a_tab_still_lands_on_the_detail_page(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(
        seed_review_candidate(
            database, update_id=341, message_id=101, title="Detail Approve"
        )
    )
    give_preview_page(database, candidate_id)

    with TestClient(create_app(settings, telegram_transport=bot_transport()), follow_redirects=False) as client:
        authenticate(client, settings)
        detail = client.get(f"/works/{candidate_id}")
        response = client.post(
            f"/candidates/{candidate_id}/approve",
            data={**observed_review(client, candidate_id), "csrf_token": detail.context["csrf_token"]},
        )

    assert response.status_code == 303
    assert response.headers["location"] == f"/works/{candidate_id}"


def test_work_detail_shows_source_message_and_attachment(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get("/works/1")

    assert response.status_code == 200
    assert "Queue Fixture Comic" in response.text
    assert "Fixture Channel" in response.text
    assert "消息 #60" in response.text
    assert "图片预览" in response.text


def test_dashboard_uses_persisted_candidate_counts(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get("/")

    assert response.status_code == 200
    # Counted by tab, and named by the tab vocabulary, so these four metrics
    # cannot disagree with the tab strip they link to. Matched as a pair rather
    # than as literal adjacent markup: the assertion is that this number belongs
    # to this label, and reindenting the template must not be able to break it.
    metrics = dict(
        (label, int(count))
        for count, label in re.findall(
            r"<strong>(\d+)</strong>\s*<span>([^<]+)</span>", response.text
        )
    )
    assert metrics["待审核"] == 1
    assert metrics["待补充"] == 0
    assert metrics["已通过"] == 0
    assert "/candidates/approved" in response.text
    assert "/candidates/processing" not in response.text


def test_pending_queue_excludes_candidates_in_other_states(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))
    with sqlite3.connect(database.path) as connection:
        connection.execute("UPDATE candidates SET status = 'NEEDS_INFO'")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get("/candidates")

    assert response.status_code == 200
    assert "Queue Fixture Comic" not in response.text
    assert "暂无待审核候选" in response.text


# ------------------------------------------------ the markup a click needs


def test_the_batch_forms_are_not_nested_in_one_another(tmp_path: Path) -> None:
    # Both views put the whole list inside one batch form, and HTML drops a
    # `<form>` nested in another rather than reporting it.
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        pages = [
            client.get("/candidates").text,
            client.get("/candidates?view=table").text,
        ]

    for page in pages:
        assert nested_form_lines(page) == []


def test_a_batch_rejection_asks_before_it_runs(tmp_path: Path) -> None:
    """EHBot.md 8.8, for the action that can move a whole page of works.

    The dialog is teleported to `<body>`, so its button is outside the batch
    form and HTML's `form` attribute is what reconnects it. Without that the
    click submits nothing, which looks exactly like a rejection that worked.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate_with_gallery(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        body = client.get("/candidates").text

    assert "candidate-batch" in gated_targets(body)
    assert 'id="candidate-batch"' in body
    # The gated button names the action itself, because the batch form serves
    # several of them and the endpoint reads `action` to tell them apart.
    # Sliced rather than matched with a regex: the button carries an Alpine
    # `x-init` whose arrow function contains a `>`, so no attribute pattern
    # bounded by `>` can reach the end of the tag.
    closing = body.index("确认驳回</button>")
    reject = body[body.rindex("<button", 0, closing) : closing]
    assert 'form="candidate-batch"' in reject
    assert 'name="action"' in reject
    assert 'value="reject"' in reject

    # Approving a gallery-linked candidate is not gated: it is the action the
    # queue exists for, and it is reversible from the 已通过 tab.
    assert "/candidates/1/approve" in ungated_targets(body)


def test_approving_a_candidate_without_a_gallery_id_asks_first(
    tmp_path: Path,
) -> None:
    """R59: a no-id candidate is approvable, but never silently.

    It cannot be deduplicated and no automatic rule will ever decide it, so the
    one-click approve is replaced by a dialog that says so; the same sentence is
    on the row as a badge.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        body = client.get("/candidates").text

    assert "无画廊 ID" in body
    assert "不会被自动审批规则处理" in body
    assert "/candidates/1/approve" in gated_targets(body)
    assert "/candidates/1/approve" not in ungated_targets(body)


# ------------------------------------------------- the purge from the list


def test_a_batch_purge_removes_the_candidate_entirely(tmp_path: Path) -> None:
    """R50: 彻底删除 from the candidate list.

    The candidate row, its messages and its (absent) jobs all go; the list it
    was on no longer shows it and the detail page is a 404. The records-only
    action is the one being exercised, so no file work is involved.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        csrf = client.get("/candidates").context["csrf_token"]
        response = client.post(
            "/candidates/batch-review",
            data={
                "csrf_token": csrf,
                "action": "delete",
                "tab": "all",
                "candidate_ids": ["1"],
                **observed_review_form(client, [1]),
            },
        )
        listed = client.get("/candidates/all")

    assert response.status_code == 303
    assert listed.context["total"] == 0


def test_the_purge_dialogs_are_gated_and_named(tmp_path: Path) -> None:
    """Both modes are destructive and both say which one they are.

    A single dialog with a checkbox would leave the operator unable to tell, at
    the moment they confirm, whether the files are about to go.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        body = client.get("/candidates").text

    assert 'value="delete"' in body
    assert 'value="delete-files"' in body
    for label in ("确认彻底删除", "确认删除文件"):
        closing = body.index(f"{label}</button>")
        button = body[body.rindex("<button", 0, closing) : closing]
        assert 'form="candidate-batch"' in button
        assert 'name="action"' in button
    assert nested_form_lines(body) == []


def test_a_batch_purge_works_on_a_tab_that_cannot_review(
    tmp_path: Path,
) -> None:
    """R50: a failed row can be cleared from the list it sits on.

    Review actions stop making sense once a candidate has failed its download,
    so 批量通过/驳回 stays off that tab. 彻底删除 does not: 下载失败 is exactly
    the queue an operator wants to empty, and making them open every work to
    delete it one at a time is how dead rows accumulate. The selection column
    and the delete dialogs therefore live on every tab, reviewable or not.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=340, message_id=90, title="Failed Fixture"
        )
    )
    set_status(database, candidate_id, "FAILED")

    with TestClient(create_app(settings), follow_redirects=False) as client:
        authenticate(client, settings)
        page = client.get("/candidates/failed")
        assert 'value="delete"' in page.text
        assert 'value="delete-files"' in page.text
        # Only the delete dialogs: there is nothing left to approve or reject.
        assert "批量通过并下载" not in page.text
        assert "确认驳回" not in page.text
        response = client.post(
            "/candidates/batch-review",
            data={
                "csrf_token": page.context["csrf_token"],
                "action": "delete",
                "tab": "failed",
                "candidate_ids": [str(candidate_id)],
                **observed_review_form(client, [candidate_id]),
            },
        )
        listed = client.get("/candidates/failed")

    assert response.status_code == 303
    assert listed.context["total"] == 0


def test_the_sort_direction_reverses_the_candidate_list(tmp_path: Path) -> None:
    """R52: the candidate list could be sorted, but never backwards.

    「标题」 defaults to A→Z, so `dir=desc` is the interesting direction: it must
    actually reverse the list the page hands the browser, not merely mark a link.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    first = asyncio.run(
        seed_archive_candidate(
            database, update_id=410, message_id=170, title="Alpha"
        )
    )
    second = asyncio.run(
        seed_archive_candidate(
            database, update_id=411, message_id=171, title="Beta"
        )
    )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        ascending = client.get(
            "/candidates", params={"sort": "title", "dir": "asc"}
        ).text
        descending = client.get(
            "/candidates", params={"sort": "title", "dir": "desc"}
        ).text

    def ids(body: str) -> list[int]:
        return [
            int(value)
            for value in re.findall(r'data-candidate-id="(\d+)"', body)
        ]

    assert ids(ascending) == [first, second]
    assert ids(descending) == [second, first]


def test_a_rejected_row_says_why_and_an_accepted_one_stays_quiet(
    tmp_path: Path,
) -> None:
    """R60: the filter reason rides on the row, but only where it explains.

    A line that appeared on every accepted row would be noise -- every one
    carries 「包含 …链接」 -- so the note is withheld unless the row is rejected,
    needs info, or the filter result itself is not a plain accept.
    """
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))
    candidate_id = asyncio.run(database.list_candidates())[0].candidate_id
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "UPDATE candidates SET status = 'REJECTED', filter_result = 'IGNORE',"
            " filter_reason = ? WHERE id = ?",
            ("命中规则「拒 NTR」", candidate_id),
        )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        rejected = client.get("/candidates/rejected", params={"view": "list"})
        assert rejected.status_code == 200
        assert "命中规则" in rejected.text

        # The same fixture left pending is an ordinary accept, so its row has no
        # note even though the reason string exists in the database.
        with sqlite3.connect(database.path) as connection:
            connection.execute(
                "UPDATE candidates SET status = 'PENDING_REVIEW', "
                "filter_result = 'ACCEPT', filter_reason = ? WHERE id = ?",
                ("包含图片预览", candidate_id),
            )
        pending = client.get("/candidates", params={"view": "list"})
        assert pending.status_code == 200
        assert "包含图片预览" not in pending.text


# --------------------------------------------------------------- search (R61)


def test_the_search_box_draws_a_chip_per_condition(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get(
            "/candidates", params={"search": "$tag:ntr tag:cosplay$"}
        )

    assert response.status_code == 200
    assert "标签 = ntr" in response.text
    assert "标签 = cosplay" in response.text
    # The × removes its own condition and leaves the neighbour alone.
    remove = unquote_plus(
        href_with(response.text, 'aria-label="移除条件 标签 = ntr"')
    )
    assert remove.endswith("search=$ tag:cosplay$")


def test_a_condition_that_cannot_be_parsed_is_announced(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        response = client.get("/candidates", params={"search": "$tag:ntr$ $坏$"})

    # Degrading is not an error: the page renders, the readable condition
    # still filters, and the operator is told which fragment was not read.
    assert response.status_code == 200
    assert "标签 = ntr" in response.text
    assert 'data-field="search-degraded"' in response.text
    assert "已按全局搜索处理" in response.text


def test_clicking_a_tag_offers_filter_and_exclude(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    candidate = asyncio.run(
        seed_archive_candidate(
            database, update_id=401, message_id=161, title="Tagged Two"
        )
    )
    set_metadata(database, candidate, "Tags", "巨乳, big breasts")

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        card = client.get("/candidates").text

    # A value with a space goes in double quotes, which is the one spelling the
    # parser reads back as a single value.
    assert unquote_plus(
        href_with(card, 'data-tag="big breasts"')
    ) == '/candidates?search=$tag:"big breasts"$'
    exclude = re.search(r'data-tag="big breasts"[^>]*data-tag-exclude="([^"]+)"', card)
    assert exclude is not None
    assert unquote_plus(unescape(exclude.group(1))) == '/candidates?search=$-tag:"big breasts"$'
    assert "ui-tag-action" not in card
    assert 'aria-haspopup="menu"' in card
    assert 'data-tag-filter-term="$tag:\"big breasts\"$"' in unescape(card)
    assert 'data-tag-exclude-term="$-tag:\"big breasts\"$"' in unescape(card)


def test_the_candidate_payload_carries_the_parsed_search_filters(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        payload = client.get(
            "/api/v1/candidates", params={"search": "$tag:ntr$"}
        ).json()

    # A JSON client can draw the same chip bar without re-implementing the
    # grammar. `search_filters` rather than `filters`: that key already means
    # the sidebar's facet selection on this endpoint.
    assert payload["search"] == "$tag:ntr$"
    assert payload["search_filters"]["filters"] == [
        {
            "field": "TAG",
            "label": "标签",
            "value": "ntr",
            "exclude": False,
            "fuzzy": False,
            "raw": "tag:ntr",
        }
    ]


def test_an_untitled_candidate_shows_its_gallery_id(tmp_path: Path) -> None:
    """A work waiting in 待补充 has no name yet (R62), but the row must still be
    distinguishable: the gallery id when there is one, the candidate id when
    there is not."""
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    gallery_id = asyncio.run(
        seed_archive_candidate(
            database, update_id=402, message_id=162, title="Placeholder Holder"
        )
    )
    # Strip the title the seed wrote: this is a raw ingestion row, before the
    # scrape has answered.
    with database.connection() as connection:
        connection.execute(
            "DELETE FROM metadata_values WHERE candidate_id = ? "
            "AND field_name IN ('Title', 'JapaneseTitle')",
            (gallery_id,),
        )
    named = asyncio.run(
        seed_archive_candidate(
            database, update_id=403, message_id=163, title="Already Named"
        )
    )
    untitled_and_galleryless = asyncio.run(
        seed_archive_candidate(
            database, update_id=404, message_id=164, title="No Handle"
        )
    )
    with database.connection() as connection:
        connection.execute(
            "DELETE FROM metadata_values WHERE candidate_id = ? "
            "AND field_name IN ('Title', 'JapaneseTitle')",
            (untitled_and_galleryless,),
        )
    asyncio.run(database.set_candidate_eh_ref(gallery_id, 5150, "fixtureTok"))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        page = client.get("/candidates").text

    assert "Already Named" in page
    # The subline carries the gallery id for every row that has one.
    assert "#5150" in page
    # No gallery either: the candidate id is the only handle left.
    assert f"候选 #{untitled_and_galleryless}" in page
    assert f"候选 #{gallery_id}" not in page
    assert named


# ------------------------------------------------- R82: 每页条数


def test_the_page_size_control_offers_every_size_and_marks_the_current_one(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    asyncio.run(seed_candidate(database))

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        body = client.get("/candidates").text

    assert "每页" in body
    # The default (50) is the current size, so it is a disabled button rather
    # than a link -- "you are here", not "click me".
    assert ">50</button>" in body
    # R87 keeps only 50 as a shortcut, leaving room for a wide custom input.
    for size in (20, 100, 200):
        assert f'href="/candidates?page_size={size}"' not in body
    assert 'class="ui-input ui-page-size-input"' in body
    assert "page_size=50" not in body


def test_the_page_size_parameter_is_honoured_without_a_ceiling(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    database = Database(settings.data_path / "ehbot.db")
    for index in range(3):
        asyncio.run(
            seed_candidate(
                database,
                update_id=400 + index,
                message_id=70 + index,
                title=f"Paged Comic {index}",
            )
        )

    with TestClient(create_app(settings)) as client:
        authenticate(client, settings)
        one = client.get("/candidates?page_size=1").text
        clamped = client.get("/candidates?page_size=9999").text

    # One row on the page, three in the list -- the request was read, not the
    # default 50.
    assert one.count('data-candidate-id="') == 1
    assert "共 3 条" in one
    assert 'name="page_size" min="1" step="1" value="9999"' in clamped
