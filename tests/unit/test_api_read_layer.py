"""Unit tests for the R1 read layer: paging, filtering and orchestration."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.api.candidates import CANDIDATE_SORTS, CANDIDATE_TABS
from app.db.database import CANDIDATE_COUNT_KEYS, Database, _escape_like
from app.downloads.models import AUTO_DOWNLOAD_PROVIDERS
from app.review.orchestration import (
    ReviewOrchestrator,
    RoutedSource,
)


def build_database(tmp_path: Path, rows: list[tuple[int, str, str]]) -> Database:
    """Create a database seeded with `(id, status, title)` candidates."""
    database = Database(tmp_path / "test.db")
    asyncio.run(database.initialize())
    with sqlite3.connect(database.path) as connection:
        for candidate_id, status, title in rows:
            connection.execute(
                "INSERT INTO candidates (id, status, filter_result, "
                "filter_reason, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (candidate_id, status, "ACCEPT", "", "2026-01-01", "2026-01-01"),
            )
            connection.execute(
                "INSERT INTO metadata_values (candidate_id, field_name, "
                "field_value, value_source, confidence, is_manual, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (candidate_id, "Title", title, "EX", 1.0, 0, "2026-01-01"),
            )
    return database


class TestLikeEscaping:
    def test_wildcards_are_neutralised(self) -> None:
        assert _escape_like("100%") == "100\\%"
        assert _escape_like("a_b") == "a\\_b"

    def test_backslash_is_escaped_before_the_wildcards(self) -> None:
        # Escaping the escape character last would double-escape the ones it
        # just inserted and turn a search into a literal backslash hunt.
        assert _escape_like("a\\b") == "a\\\\b"


class TestCandidatePaging:
    def test_total_is_the_unpaged_count(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [(i, "PENDING_REVIEW", f"Book {i}") for i in range(1, 8)],
        )
        items, total = asyncio.run(database.list_candidates_page(limit=3))

        assert len(items) == 3
        # The pager needs the full count, not the size of the page it got.
        assert total == 7

    def test_offset_walks_without_repeating_a_row(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [(i, "PENDING_REVIEW", f"Book {i}") for i in range(1, 8)],
        )
        first, _ = asyncio.run(database.list_candidates_page(limit=3))
        second, _ = asyncio.run(
            database.list_candidates_page(limit=3, offset=3)
        )

        assert not {item.candidate_id for item in first} & {
            item.candidate_id for item in second
        }

    def test_status_filter_accepts_several_states(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [
                (1, "PENDING_REVIEW", "A"),
                (2, "NEEDS_INFO", "B"),
                (3, "REJECTED", "C"),
            ],
        )
        items, total = asyncio.run(
            database.list_candidates_page(
                statuses=("PENDING_REVIEW", "NEEDS_INFO")
            )
        )

        assert total == 2
        assert {item.candidate_id for item in items} == {1, 2}

    def test_no_status_filter_returns_every_state(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [(1, "PENDING_REVIEW", "A"), (2, "REJECTED", "B")],
        )
        _, total = asyncio.run(database.list_candidates_page(statuses=()))

        assert total == 2

    def test_unknown_sort_falls_back_instead_of_raising(
        self, tmp_path: Path
    ) -> None:
        database = build_database(
            tmp_path, [(1, "PENDING_REVIEW", "A"), (2, "PENDING_REVIEW", "B")]
        )
        items, _ = asyncio.run(
            database.list_candidates_page(sort="'; DROP TABLE candidates;--")
        )

        # A stale bookmark must still render, and the value must never reach
        # the SQL text.
        assert [item.candidate_id for item in items] == [2, 1]

    def test_title_sort_orders_alphabetically(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [(1, "PENDING_REVIEW", "Zebra"), (2, "PENDING_REVIEW", "Apple")],
        )
        items, _ = asyncio.run(database.list_candidates_page(sort="title"))

        assert [item.title for item in items] == ["Apple", "Zebra"]

    def test_search_matches_a_title_substring(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [(1, "PENDING_REVIEW", "Summer Book"), (2, "PENDING_REVIEW", "Winter")],
        )
        items, total = asyncio.run(
            database.list_candidates_page(search="Summer")
        )

        assert total == 1
        assert items[0].candidate_id == 1

    def test_search_reads_a_bare_wildcard_as_a_wildcard(
        self, tmp_path: Path
    ) -> None:
        database = build_database(
            tmp_path, [(1, "PENDING_REVIEW", "Plain"), (2, "PENDING_REVIEW", "Also")]
        )
        _, total = asyncio.run(database.list_candidates_page(search="%"))

        # R61: `%` is the rule DSL's wildcard -- the operator asked for the same
        # semantics in the search box -- so on its own it matches every row.
        assert total == 2

    def test_bracket_escape_makes_a_wildcard_literal(
        self, tmp_path: Path
    ) -> None:
        database = build_database(
            tmp_path,
            [(1, "PENDING_REVIEW", "100%"), (2, "PENDING_REVIEW", "Plain")],
        )
        _, total = asyncio.run(database.list_candidates_page(search="[%]"))

        # `[%]` names the literal character, so only the row that really has a
        # per cent sign in it is returned.
        assert total == 1


class TestCandidateCounts:
    def test_every_status_is_present_even_at_zero(self, tmp_path: Path) -> None:
        database = build_database(tmp_path, [(1, "PENDING_REVIEW", "A")])
        counts = asyncio.run(database.candidate_counts())

        # A badge should read「0」rather than vanish.
        for key in CANDIDATE_COUNT_KEYS.values():
            assert key in counts
        assert counts["pending_review"] == 1
        assert counts["rejected"] == 0

    def test_total_counts_all_rows(self, tmp_path: Path) -> None:
        database = build_database(
            tmp_path,
            [(1, "PENDING_REVIEW", "A"), (2, "REJECTED", "B"), (3, "FAILED", "C")],
        )
        counts = asyncio.run(database.candidate_counts())

        assert counts["total"] == 3


class TestTabVocabulary:
    def test_every_tab_maps_to_known_statuses(self) -> None:
        known = set(CANDIDATE_COUNT_KEYS)
        for statuses in CANDIDATE_TABS.values():
            assert set(statuses) <= known

    def test_all_tab_is_unfiltered(self) -> None:
        # Mapping「全部」to a union would hide any state lacking a tab.
        assert CANDIDATE_TABS["all"] == ()

    def test_sorts_match_the_database_whitelist(self) -> None:
        from app.db.database import CANDIDATE_SORT_ORDERS

        # Drift here means the API advertises an ordering the database silently
        # ignores.
        assert CANDIDATE_SORTS == frozenset(CANDIDATE_SORT_ORDERS)


class FakeCandidate:
    def __init__(self, messages=(), torrent_hash=None, preview_url=None, ex_gid=None):
        self.messages = messages
        self.torrent_hash = torrent_hash
        self.preview_url = preview_url
        self.ex_gid = ex_gid


class FakeMessage:
    def __init__(self, attachments):
        self.attachments = attachments


def make_orchestrator(
    *,
    torrent=True,
    telegraph=True,
    telegram_user=False,
    exhentai=False,
    exhentai_auto=False,
    priority=None,
) -> ReviewOrchestrator:
    return ReviewOrchestrator(
        database=None,
        download_service=lambda: None,
        torrent_available=lambda: torrent,
        telegraph_available=lambda: telegraph,
        telegram_user_available=lambda: telegram_user,
        exhentai_available=lambda: exhentai,
        exhentai_auto_fallback=lambda: exhentai_auto,
        download_source_priority=(
            (lambda: tuple(priority)) if priority is not None else None
        ),
    )


class TestSourceRouting:
    def test_the_default_order_is_the_migration_default(self) -> None:
        # R103: the Bot API route is gone, so `TELEGRAM` is no longer in this
        # list at all, and Archive Download sits last -- ranked, but not yet
        # permitted (see the `exhentai_auto_fallback` tests below).
        assert AUTO_DOWNLOAD_PROVIDERS == (
            "TELEGRAM_USER",
            "TELEGRAPH",
            "EH_TORRENT",
            "EXHENTAI",
        )

    def test_a_logged_in_account_takes_the_archive_it_can_fetch(self) -> None:
        candidate = FakeCandidate(
            messages=(
                FakeMessage(
                    [{"type": "archive", "file_id": "bot-file", "size_bytes": 1024}]
                ),
            )
        )
        routed = make_orchestrator(telegram_user=True).route_source(candidate)

        # The default order puts the account first: it fetches the uploader's
        # own file with no ceiling, and「上传者发的那个文件」is the same bytes
        # whichever protocol carries them.
        assert routed.provider == "TELEGRAM_USER"
        assert routed.attachment is not None

    def test_the_user_account_has_no_size_ceiling(self) -> None:
        """The 20 MB ceiling died with the Bot API route it belonged to."""
        candidate = FakeCandidate(
            messages=(
                FakeMessage(
                    [
                        {
                            "type": "archive",
                            "file_id": "bot-file",
                            "size_bytes": 100 * 1024 * 1024,
                        }
                    ]
                ),
            ),
            torrent_hash="abc",
        )
        routed = make_orchestrator(telegram_user=True).route_source(candidate)

        assert routed.provider == "TELEGRAM_USER"

    def test_the_user_account_is_not_used_when_it_is_not_logged_in(self) -> None:
        candidate = FakeCandidate(
            messages=(
                FakeMessage(
                    [{"type": "archive", "file_id": "bot-file", "size_bytes": 1024}]
                ),
            ),
            torrent_hash="abc",
        )
        routed = make_orchestrator(telegram_user=False).route_source(candidate)

        # Availability is asked per routing decision, so this is the same
        # deployment before the operator logs in.
        assert routed.provider == "EH_TORRENT"

    def test_the_preview_page_is_the_new_second_in_line(self) -> None:
        """The slot the bot used to hold.

        With no account logged in, a book that has a preview page and a torrent
        takes the preview page: `TELEGRAPH` now sits second in the default order,
        ahead of `EH_TORRENT`.
        """
        candidate = FakeCandidate(
            messages=(FakeMessage([{"type": "archive", "size_bytes": 1024}]),),
            torrent_hash="abc",
            preview_url="http://x",
        )
        routed = make_orchestrator(telegram_user=False).route_source(candidate)

        assert routed.provider == "TELEGRAPH"

    def test_the_operator_order_decides_which_source_wins(self) -> None:
        candidate = FakeCandidate(
            messages=(
                FakeMessage(
                    [{"type": "archive", "file_id": "bot-file", "size_bytes": 1024}]
                ),
            ),
            torrent_hash="abc",
        )
        routed = make_orchestrator(
            telegram_user=True, priority=["EH_TORRENT", "TELEGRAM_USER"]
        ).route_source(candidate)

        # Both can serve it; the page's order is what picks between them.
        assert routed.provider == "EH_TORRENT"

    def test_a_priority_of_the_retired_provider_routes_nothing(self) -> None:
        """A stored order that still names `TELEGRAM` must not crash the router.

        Migration 042 rewrites the stored order, but the router is also asked
        before the settings are read, and the safe answer to a provider that no
        longer has a branch is to skip it.
        """
        candidate = FakeCandidate(
            messages=(
                FakeMessage(
                    [{"type": "archive", "file_id": "bot-file", "size_bytes": 1024}]
                ),
            ),
            torrent_hash="abc",
        )
        routed = make_orchestrator(
            priority=["TELEGRAM"]
        ).route_source(candidate)

        assert routed.provider is None

    def test_the_torrent_is_skipped_when_no_client_is_configured(self) -> None:
        candidate = FakeCandidate(torrent_hash="abc", preview_url="http://x")
        routed = make_orchestrator(torrent=False).route_source(candidate)

        assert routed.provider == "TELEGRAPH"

    def test_nothing_available_is_reported_as_not_downloadable(self) -> None:
        routed = make_orchestrator().route_source(FakeCandidate())

        assert routed.provider is None
        assert not routed.is_downloadable

    def test_the_user_account_needs_an_attachment_to_be_routed(self) -> None:
        # A logged-in account cannot help a candidate that arrived as a bare
        # gallery link: there is no message media to fetch.
        candidate = FakeCandidate(torrent_hash="abc")
        routed = make_orchestrator(telegram_user=True).route_source(candidate)

        assert routed.provider == "EH_TORRENT"

    def test_exhentai_is_skipped_while_the_fallback_switch_is_off(self) -> None:
        """Ranked last is not permission to spend GP (R103)."""
        candidate = FakeCandidate(ex_gid=1234)
        routed = make_orchestrator(exhentai=True, exhentai_auto=False).route_source(
            candidate
        )

        assert routed.provider is None

    def test_exhentai_is_taken_once_the_operator_enables_the_fallback(self) -> None:
        candidate = FakeCandidate(ex_gid=1234)
        routed = make_orchestrator(exhentai=True, exhentai_auto=True).route_source(
            candidate
        )

        assert routed.provider == "EXHENTAI"

    def test_the_fallback_switch_alone_does_not_spend_gp(self) -> None:
        """Permission without a verified account would only fail in the worker."""
        candidate = FakeCandidate(ex_gid=1234)
        routed = make_orchestrator(exhentai=False, exhentai_auto=True).route_source(
            candidate
        )

        assert routed.provider is None

    def test_the_fallback_needs_a_gallery_to_download_from(self) -> None:
        candidate = FakeCandidate(ex_gid=None)
        routed = make_orchestrator(exhentai=True, exhentai_auto=True).route_source(
            candidate
        )

        assert routed.provider is None

    def test_exhentai_is_last_even_when_it_is_permitted(self) -> None:
        # A free original-quality source must win over one that spends GP.
        candidate = FakeCandidate(torrent_hash="abc", ex_gid=1234)
        routed = make_orchestrator(
            torrent=True, exhentai=True, exhentai_auto=True
        ).route_source(candidate)

        assert routed.provider == "EH_TORRENT"


class TestRoutedSource:
    def test_is_downloadable_reflects_the_provider(self) -> None:
        assert RoutedSource("TELEGRAM_USER").is_downloadable
        assert not RoutedSource(None).is_downloadable
