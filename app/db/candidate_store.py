"""Candidates: messages, metadata, pages, facets and the manual add. (R120).

Moved out of `Database`: the methods keep their bodies and decorators, the
class is mixed into `Database`, and shared SQL/mappers live in `sql.py` and
`rows.py`.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import secrets
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.ai.models import (
    CHAIN_SCOPE_DEFAULT,
    AiModelChainEntry,
    AiPathSuggestion,
    AiProvider,
    AiProviderKey,
    AiProviderModel,
    AiRequestParams,
    parse_request_params,
)
from app.archive.models import ArchivePasswordEntry, ArchivePathRule, ToolProfile
from app.db.review_store import ReviewStore
from app.db.archive_path_store import ArchivePathStore
from app.db.credential_store import CredentialStore
from app.db.settings_store import SettingsStore
from app.db.work_store import WorkStore
from app.db.sql import (
    CandidateFacet,
    _split_facet_values,
    _FACET_SCAN_LIMIT,
    CANDIDATE_FACETS,
    _escape_like,
    CANDIDATE_FACET_LIMIT,
    CANDIDATE_COUNT_KEYS,
    _FACET_CONTAINS_SQL,
    _CANDIDATE_LIST_SELECT,
    CANDIDATE_SORT_ORDERS,
    METADATA_SOURCE_RANK_SQL,
    SortSpec,
    order_by,
    TITLE_SOURCE_SETTING_KEY,
    _DOWNLOADED_SELECT,
    _TITLE_LANGUAGE_SQL,
    _TITLE_SUBQUERY,
    title_subquery,
)
from app.db.rows import (
    _rearchive_candidate,
    _candidate_list_item,
    _AI_CHAIN_SELECT,
    _AI_MODEL_COLUMNS,
    _AI_PROVIDER_COLUMNS,
    _ai_key_from_row,
    _ai_model_from_row,
    _ai_path_suggestion,
    _ai_provider_from_row,
    _json_object,
    _params,
    _params_document,
)
from app.auto_approval.models import AutoApprovalRule, RULE_ACTION_APPROVE
from app.candidates.models import (
    CandidateDetail,
    CandidateListItem,
    CandidateMessage,
    ParsedSourceMessage,
    TelegramSourceConfig,
)
from app.candidates.rules import MISSING_TITLE_REASON, evaluate_metadata_rules
from app.connections.execution import current_account_executions
from app.search.query import (
    PAGE_CANDIDATES,
    PAGE_DOWNLOADED,
    candidate_search_sql,
    downloaded_search_sql,
    parse_query,
)
from app.credentials import ApiCredential
from app.admin_auth import AdminAuth, AuthError
from app.downloads.models import (
    CONVERSION_STATE_FAILED,
    CONVERSION_STATE_WAITING_PASSWORD,
    CONVERSION_STATE_WAITING_PATH,
    CONVERSION_STATE_WAITING_VOLUMES,
    DOWNLOAD_STATE_COMPLETED,
    PROVIDER_CONVERSION,
    DownloadedWork,
    ReArchiveCandidate,
)
from app.downloads.execution import current_execution, run_sync

from app.review.models import (
    MetadataEntry,
    ReviewActionEntry,
    statuses_allowing,
)


class CandidateStore:
    """Candidates: messages, metadata, pages, facets and the manual add."""

    @staticmethod
    def _candidate_title_missing(
        connection: sqlite3.Connection, candidate_id: int
    ) -> bool:
        """Whether this candidate still has no name (R62).

        Both title fields count: a gallery that only has a Japanese name is
        named, and so is one an operator typed a title for by hand. The answer
        is "no title" only when neither written source exists -- the caption is
        not one any more -- which is the single condition that keeps a candidate
        in 待补充.
        """
        row = connection.execute(
            "SELECT 1 FROM metadata_values WHERE candidate_id = ? "
            "AND field_name IN ('Title', 'JapaneseTitle') LIMIT 1",
            (candidate_id,),
        ).fetchone()
        return row is None

    @staticmethod
    def _update_candidate_filter_state(
        connection: sqlite3.Connection,
        candidate_id: int,
        fallback_reason: str,
    ) -> None:
        has_title = not CandidateStore._candidate_title_missing(
            connection, candidate_id
        )
        needs_rows = connection.execute(
            "SELECT sm.filter_reason FROM candidate_messages cm "
            "JOIN source_messages sm ON sm.id = cm.source_message_id "
            "WHERE cm.candidate_id = ? AND sm.filter_result = 'NEEDS_INFO' "
            "ORDER BY sm.id",
            (candidate_id,),
        ).fetchall()
        needs_reason = next(
            (
                str(row[0])
                for row in needs_rows
                if row[0] != MISSING_TITLE_REASON or not has_title
            ),
            None,
        )
        connection.execute(
            "UPDATE candidates SET status = ?, filter_result = ?, "
            "filter_reason = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (
                "NEEDS_INFO" if needs_reason is not None else "PENDING_REVIEW",
                "NEEDS_INFO" if needs_reason is not None else "ACCEPT",
                needs_reason or fallback_reason,
                candidate_id,
            ),
        )

    async def deactivate_candidate_message(self, chat_id: int, message_id: int, *, account_id: str | None = None) -> None:
        await asyncio.to_thread(
            self._deactivate_candidate_message_sync, chat_id, message_id, account_id
        )

    def _deactivate_candidate_message_sync(
        self, chat_id: int, message_id: int, account_id: str | None = None
    ) -> None:
        from app.candidates.persistence import deactivate_observation
        from app.connections.runtime import current_account_context
        context = current_account_context.get()
        if account_id is None and context is not None and context.kind in {"TG_BOT", "TG_USER"}:
            account_id = context.account_id
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            from app.candidates.changes import defer_deactivation
            if defer_deactivation(connection, self, chat_id, message_id, account_id):
                return
            deactivate_observation(connection, chat_id, message_id, account_id)

    async def save_candidate_message(
        self, update_id: int | None, message: ParsedSourceMessage
    ) -> bool:
        return await asyncio.to_thread(
            self._save_candidate_message_sync, update_id, message
        )

    def _save_candidate_message_sync(
        self, update_id: int | None, message: ParsedSourceMessage
    ) -> bool:
        from app.candidates.persistence import save_decided_message
        return save_decided_message(self, update_id, message)

    async def list_candidates(
        self, *, status: str = "PENDING_REVIEW", limit: int = 100
    ) -> list[CandidateListItem]:
        return await asyncio.to_thread(
            self._list_candidates_sync, status, limit
        )

    async def list_candidates_page(
        self,
        *,
        statuses: Sequence[str] | None = None,
        search: str | None = None,
        facets: Mapping[str, Sequence[str]] | None = None,
        sort: str = "newest",
        direction: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[CandidateListItem], int]:
        """One page of candidates plus the unpaged total.

        The total is returned alongside the rows because the interface needs
        both to render a pager, and computing it in a second round trip from
        the caller would let the two disagree when an ingest lands between the
        queries.

        `facets` selects on metadata dimensions named in `CANDIDATE_FACETS`; an
        unknown name raises rather than being ignored, because a silently
        dropped filter shows the operator more rows than they asked for and
        looks like the filter working.
        """
        return await asyncio.to_thread(
            self._list_candidates_page_sync,
            tuple(statuses) if statuses else (),
            search or "",
            {
                name: tuple(values)
                for name, values in (facets or {}).items()
                if values
            },
            sort,
            direction,
            offset,
            limit,
        )

    def _list_candidates_page_sync(
        self,
        statuses: tuple[str, ...],
        search: str,
        facets: Mapping[str, tuple[str, ...]],
        sort: str,
        direction: str | None,
        offset: int,
        limit: int,
    ) -> tuple[list[CandidateListItem], int]:
        where: list[str] = []
        params: list[object] = []
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            where.append(f"c.status IN ({placeholders})")
            params.extend(statuses)
        if search.strip():
            # The `$…$` grammar (R61) compiles to EXISTS fragments over the
            # same (candidate_id, field_name) index the old substring search
            # used. Parsing is total, so a malformed query degrades to free
            # text instead of raising here.
            compiled = candidate_search_sql(
                parse_query(search, page=PAGE_CANDIDATES)
            )
            if compiled.clause != "1=1":
                where.append(compiled.clause)
                params.extend(compiled.params)
        for name, values in facets.items():
            facet = CANDIDATE_FACETS.get(name)
            if facet is None:
                raise ValueError(f"unknown candidate facet: {name}")
            fields = ", ".join("?" for _ in facet.fields)
            if facet.multi_valued:
                # One EXISTS per value, so the selections AND together.
                for value in values:
                    where.append(
                        "EXISTS (SELECT 1 FROM metadata_values mv "
                        " WHERE mv.candidate_id = c.id "
                        f"   AND mv.field_name IN ({fields}) "
                        f"   AND {_FACET_CONTAINS_SQL})"
                    )
                    params.extend(facet.fields)
                    params.append(f"%,{_escape_like(value)},%")
            else:
                chosen = ", ".join("?" for _ in values)
                where.append(
                    "EXISTS (SELECT 1 FROM metadata_values mv "
                    " WHERE mv.candidate_id = c.id "
                    f"   AND mv.field_name IN ({fields}) "
                    f"   AND mv.field_value IN ({chosen}))"
                )
                params.extend(facet.fields)
                params.extend(values)
        clause = f"WHERE {' AND '.join(where)}" if where else ""

        # Whitelisted so a hand-typed query string can never reach the SQL
        # text; an unknown key falls back to the default rather than erroring,
        # because a bookmarked link with a stale sort should still render.
        order = order_by(CANDIDATE_SORT_ORDERS, sort, direction)

        with self.connection() as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM candidates c {clause}",
                    tuple(params),
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"{_CANDIDATE_LIST_SELECT} {clause} "
                f"GROUP BY c.id ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [_candidate_list_item(row) for row in rows], total

    def _list_candidates_sync(
        self, status: str, limit: int
    ) -> list[CandidateListItem]:
        with self.connection() as connection:
            rows = connection.execute(
                f"{_CANDIDATE_LIST_SELECT} WHERE c.status = ? "
                "GROUP BY c.id ORDER BY c.id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        return [_candidate_list_item(row) for row in rows]

    async def candidate_counts(self) -> dict[str, int]:
        return await asyncio.to_thread(self._candidate_counts_sync)

    def _candidate_counts_sync(self) -> dict[str, int]:
        # Every status gets a key, always, so a tab badge renders銆�0銆峳ather
        # than disappearing when nothing is in that state. `total` is counted
        # from the same rows rather than summed by the caller, which keeps it
        # correct if a future status is added without updating the map.
        counts = {key: 0 for key in CANDIDATE_COUNT_KEYS.values()}
        counts["total"] = 0
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) FROM candidates GROUP BY status"
            ).fetchall()
        for status, count in rows:
            counts["total"] += int(count)
            key = CANDIDATE_COUNT_KEYS.get(str(status))
            if key is not None:
                counts[key] = int(count)
        return counts

    async def candidate_jobs(self, candidate_id: int) -> list[tuple[int, str]]:
        """``(job_id, provider)`` for every job this candidate owns.

        A work can hold one download row per source it was tried with
        (`telegram:` / `telegram-user:` / `exhentai:` / `telegraph:` / `torrent:`
        idempotency keys) plus a packaging row, so "the work's jobs" is a list,
        not the newest row. Removal reads this; before it existed, removing a
        work left every superseded source's row and files behind.
        """
        return await asyncio.to_thread(self._candidate_jobs_sync, int(candidate_id))

    def _candidate_jobs_sync(self, candidate_id: int) -> list[tuple[int, str]]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT id, provider FROM download_jobs "
                "WHERE candidate_id = ? ORDER BY id",
                (candidate_id,),
            ).fetchall()
        return [(int(row[0]), str(row[1])) for row in rows]

    async def purge_candidate(
        self,
        candidate_id: int,
        *,
        deleted_files: bool,
        operator_name: str,
        job_ids: list[int] | None = None,
        jobs: list[tuple[int, str]] | None = None,
    ) -> dict:
        """Delete a candidate and everything it produced, keeping an audit row.

        The candidate is the work's identity: its metadata, message links, review
        history, path pin, AI suggestions and every job row hang off it.
        `remove_work` deliberately keeps all of that -- it removes a *download*
        -- and this is the other decision: 彻底删除，把候选本身也去掉。

        `review_actions` and `download_jobs` do not cascade from `candidates`, so
        they are deleted explicitly; `artifacts` has to go first because it
        points at a job row with foreign keys ON. Everything else
        (`candidate_messages`, `metadata_values`, `work_archive_paths`,
        `ai_path_suggestions`) cascades with the candidate.

        `removed_works` gets one row per deleted job, written before the candidate
        goes so the record outlives it. A candidate that never downloaded has no
        job to record.

        The job list may be passed in by the caller, which has already resolved
        the paths it is about to delete; a second read is harmless but pointless.
        """
        return await asyncio.to_thread(
            self._purge_candidate_sync,
            int(candidate_id),
            bool(deleted_files),
            operator_name,
            job_ids,
            jobs,
        )

    def _purge_candidate_sync(
        self,
        candidate_id: int,
        deleted_files: bool,
        operator_name: str,
        job_ids: list[int] | None,
        jobs: list[tuple[int, str]] | None,
    ) -> dict:
        with self.connection() as connection:
            if jobs is None:
                jobs = [
                    (int(row[0]), str(row[1]))
                    for row in connection.execute(
                        "SELECT id, provider FROM download_jobs "
                        "WHERE candidate_id = ? ORDER BY id",
                        (candidate_id,),
                    ).fetchall()
                ]
            if job_ids is None:
                job_ids = [job_id for job_id, _ in jobs]
            title_row = connection.execute(
                "SELECT " + title_subquery("?") + "",
                (candidate_id,),
            ).fetchone()
            title = str(title_row[0]) if title_row is not None else None
            archive_row = connection.execute(
                "SELECT artifacts.path FROM artifacts "
                "WHERE artifacts.artifact_type = 'ARCHIVE' "
                "AND artifacts.job_id IN (SELECT id FROM download_jobs "
                "  WHERE candidate_id = ?) ORDER BY artifacts.id DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
            cbz_row = connection.execute(
                "SELECT artifacts.path FROM artifacts "
                "WHERE artifacts.artifact_type = 'CBZ' "
                "AND artifacts.job_id IN (SELECT id FROM download_jobs "
                "  WHERE candidate_id = ?) ORDER BY artifacts.id DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
            archive_path = str(archive_row[0]) if archive_row is not None else None
            cbz_path = str(cbz_row[0]) if cbz_row is not None else None
            if job_ids:
                placeholders = ", ".join("?" for _ in job_ids)
                connection.execute(
                    f"DELETE FROM artifacts WHERE job_id IN ({placeholders})",
                    tuple(job_ids),
                )
                connection.execute(
                    f"DELETE FROM download_jobs WHERE id IN ({placeholders})",
                    tuple(job_ids),
                )
            connection.execute(
                "DELETE FROM review_actions WHERE candidate_id = ?",
                (candidate_id,),
            )
            cursor = connection.execute(
                "DELETE FROM candidates WHERE id = ?", (candidate_id,)
            )
            removed_candidate = int(cursor.rowcount or 0)
            # One audit row per *candidate*, and only when it actually had a
            # job: a candidate that never downloaded has no work to record, and
            # a row for it would claim something was removed that never existed.
            if jobs:
                primary_job_id, primary_provider = jobs[-1]
                connection.execute(
                    "INSERT INTO removed_works "
                    "(candidate_id, job_id, provider, title, archive_path, "
                    " cbz_path, deleted_files, operator_name) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate_id,
                        int(primary_job_id),
                        str(primary_provider),
                        title,
                        archive_path,
                        cbz_path,
                        1 if deleted_files else 0,
                        operator_name,
                    ),
                )
        return {
            "candidate_id": candidate_id,
            "removed_candidate": removed_candidate,
            "removed_jobs": len(job_ids),
        }

    async def list_rearchive_candidates(self) -> list[ReArchiveCandidate]:
        """Every work the re-archive sweep may act on: one row per candidate.

        The universe is 「已下载内容」 -- a completed download that produced an
        ARCHIVE artifact -- because that is exactly what packaging can publish.
        Written as `EXISTS` over the candidate rather than over the job list so a
        candidate whose several sources all completed appears once: the sweep acts
        on *books*, and two rows for one book would be two moves of one file.

        The packing task is joined by `idempotency_key`, the same key
        `_DOWNLOADED_SELECT` uses and for the same reason -- it is what
        `ConversionService` guarantees is unique per work. The pin is joined on
        the candidate because that is where the decision lives now.

        Read in one query rather than by paging `list_downloaded_works`: this is a
        whole-library pass, and the paged query would either need a second
        page-size concept or a `.limit` nobody would maintain.
        """
        return await asyncio.to_thread(self._list_rearchive_candidates_sync)

    def _list_rearchive_candidates_sync(self) -> list[ReArchiveCandidate]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT c.id, "
                + title_subquery("c.id")
                + ", pack.state, cbz.path, cbz.library_relative_path, "
                "pin.relative_path, pin.is_manual "
                "FROM candidates c "
                "LEFT JOIN download_jobs pack "
                "  ON pack.idempotency_key = 'convert:' || c.id "
                "LEFT JOIN artifacts cbz "
                "  ON cbz.job_id = pack.id AND cbz.artifact_type = 'CBZ' "
                "LEFT JOIN work_archive_paths pin ON pin.candidate_id = c.id "
                "WHERE EXISTS (SELECT 1 FROM download_jobs dj "
                "  JOIN artifacts arch ON arch.job_id = dj.id "
                "    AND arch.artifact_type = 'ARCHIVE' "
                "  WHERE dj.candidate_id = c.id AND dj.state = ? "
                "    AND dj.provider <> ?) "
                "ORDER BY c.id",
                (DOWNLOAD_STATE_COMPLETED, PROVIDER_CONVERSION),
            ).fetchall()
        return [_rearchive_candidate(row) for row in rows]

    async def candidate_facets(
        self, *, statuses: Sequence[str] | None = None
    ) -> dict[str, tuple[tuple[str, int], ...]]:
        """Values worth offering in the filter sidebar, with their row counts.

        Scoped to the same statuses as the list it filters, so the sidebar never
        offers a tag that would return nothing in the tab the operator is
        looking at. Not scoped to the *other* selected facets: a facet group
        that removes its own alternatives as soon as one is picked cannot be
        widened again without clearing it, which is the classic dead-end filter.
        """
        return await asyncio.to_thread(
            self._candidate_facets_sync,
            tuple(statuses) if statuses else (),
        )

    def _candidate_facets_sync(
        self, statuses: tuple[str, ...]
    ) -> dict[str, tuple[tuple[str, int], ...]]:
        status_clause = ""
        status_params: tuple[str, ...] = ()
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            status_clause = f" AND c.status IN ({placeholders})"
            status_params = statuses
        options: dict[str, tuple[tuple[str, int], ...]] = {}
        with self.connection() as connection:
            for name, facet in CANDIDATE_FACETS.items():
                fields = ", ".join("?" for _ in facet.fields)
                rows = connection.execute(
                    "SELECT mv.candidate_id, mv.field_value "
                    "FROM candidates c JOIN metadata_values mv "
                    "ON mv.candidate_id = c.id "
                    f"WHERE mv.field_name IN ({fields}) "
                    "  AND mv.field_value IS NOT NULL "
                    "  AND mv.field_value <> ''"
                    f"{status_clause} LIMIT ?",
                    (*facet.fields, *status_params, _FACET_SCAN_LIMIT),
                ).fetchall()
                # Counted over distinct candidates in Python rather than with
                # COUNT(DISTINCT) in SQL, because one candidate can carry the
                # same tag in both `Tags` and `TagsRaw` and two GROUP BY rows
                # would count it twice -- a badge that overstates its own list.
                seen: dict[str, set[int]] = {}
                display: dict[str, str] = {}
                for candidate_id, value in rows:
                    if facet.multi_valued:
                        tokens = _split_facet_values(value)
                    else:
                        # Kept verbatim: the filter matches this string exactly,
                        # so a trimmed display value would select nothing.
                        tokens = [str(value)]
                    for token in tokens:
                        key = token.casefold()
                        display.setdefault(key, token)
                        seen.setdefault(key, set()).add(int(candidate_id))
                ranked = sorted(
                    seen.items(),
                    key=lambda item: (-len(item[1]), display[item[0]]),
                )
                options[name] = tuple(
                    (display[key], len(ids))
                    for key, ids in ranked[:CANDIDATE_FACET_LIMIT]
                )
        return options

    async def get_candidate(self, candidate_id: int) -> CandidateDetail | None:
        return await asyncio.to_thread(self._get_candidate_sync, candidate_id)

    async def adjacent_candidate_ids(
        self, candidate_id: int
    ) -> tuple[int | None, int | None]:
        """The neighbouring candidate ids, `(prev, next)` by id order.

        The detail page offers 上一个作品 / 下一个作品 as a quick jump; the
        natural order is the candidate id, which is also the order the 候选
        list is newest-first in. `prev` is the id immediately below, `next`
        immediately above; either may be ``None`` at the ends of the set.
        """
        return await asyncio.to_thread(
            self._adjacent_candidate_ids_sync, candidate_id
        )

    def _adjacent_candidate_ids_sync(
        self, candidate_id: int
    ) -> tuple[int | None, int | None]:
        with self.connection() as connection:
            prev = connection.execute(
                "SELECT id FROM candidates WHERE id < ? "
                "ORDER BY id DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
            next = connection.execute(
                "SELECT id FROM candidates WHERE id > ? "
                "ORDER BY id ASC LIMIT 1",
                (candidate_id,),
            ).fetchone()
        return (
            int(prev[0]) if prev is not None else None,
            int(next[0]) if next is not None else None,
        )

    async def set_candidate_eh_ref(
        self, candidate_id: int, ex_gid: int, ex_gallery_token: str | None
    ) -> dict:
        """Correct the unified identity after old executions are confirmed stopped."""
        return await asyncio.to_thread(
            self._set_candidate_eh_ref_sync,
            candidate_id,
            ex_gid,
            ex_gallery_token,
        )

    def _set_candidate_eh_ref_sync(
        self, candidate_id: int, ex_gid: int, ex_gallery_token: str | None
    ) -> dict:
        from app.candidates.references import request_reference
        return request_reference(self, candidate_id, ex_gid, ex_gallery_token)

    async def set_candidate_preview_url(
        self, candidate_id: int, preview_url: str | None
    ) -> None:
        """Manually record the Telegraph page that previews a work.

        An operator who has a preview page the ingestor missed can pin it here
        rather than re-posting the whole message: the detail page reads this
        single value, so writing it is all a correction needs.
        """
        await asyncio.to_thread(
            self._set_candidate_preview_url_sync, candidate_id, preview_url
        )

    def _set_candidate_preview_url_sync(
        self, candidate_id: int, preview_url: str | None, *, connection=None
    ) -> None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            connection.execute(
                "UPDATE candidates SET preview_url = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (preview_url, candidate_id),
            )

    async def set_candidate_manual_torrent(
        self,
        candidate_id: int,
        magnet_url: str | None,
        torrent_hash: str | None,
    ) -> None:
        """Manually pin a magnet as the work's torrent source.

        The operator's correction to a torrent the ingestor could not pull. The
        EH_TORRENT provider reads `magnet_url` sized to `torrent_hash` (the btih)
        ahead of a `.torrent` fetch, so pinning both is what routes the download
        through the magnet rather than the gallery. The gallery's own torrent
        count is dropped because a manual pin overrides it.
        """
        await asyncio.to_thread(
            self._set_candidate_manual_torrent_sync,
            candidate_id,
            magnet_url,
            torrent_hash,
        )

    def _set_candidate_manual_torrent_sync(
        self,
        candidate_id: int,
        magnet_url: str | None,
        torrent_hash: str | None,
        *, connection=None,
    ) -> None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            connection.execute(
                "UPDATE candidates SET magnet_url = ?, torrent_hash = ?, "
                "torrent_count = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (magnet_url, torrent_hash, candidate_id),
            )

    def _get_candidate_sync(self, candidate_id: int) -> CandidateDetail | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT c.id, c.status, c.filter_result, c.filter_reason, "
                + title_subquery("c.id")
                + ", c.ex_gid, c.ex_gallery_token, c.preview_url, "
                "c.torrent_count, "
                "c.torrent_hash, c.magnet_url, w.work_id FROM candidates c "
                "JOIN work_versions w ON w.candidate_id = c.id WHERE c.id = ?",

                (candidate_id,),
            ).fetchone()
            if row is None:
                return None
            message_rows = connection.execute(
                "SELECT COALESCE(ts.display_name, CAST(sm.chat_id AS TEXT)), "
                "sm.message_id, sm.message_text, sm.attachment_json, "
                "sm.message_date, sm.id, sm.observation_revision, ta.external_account_id, ea.kind, "
                "sm.chat_id, sm.peer_type FROM candidate_messages cm "
                "JOIN source_messages sm ON sm.id = cm.source_message_id "
                "JOIN telegram_accounts ta ON ta.id = sm.account_id "
                "LEFT JOIN external_accounts ea ON ea.account_id = ta.external_account_id "
                "LEFT JOIN telegram_sources ts ON ts.id = sm.rule_source_id "
                "WHERE cm.candidate_id = ? AND sm.message_state = 'ACTIVE' "
                "ORDER BY sm.id",
                (candidate_id,),
            ).fetchall()
        messages = tuple(
            CandidateMessage(
                chat_title=str(message_row[0]),
                message_id=int(message_row[1]),
                message_text=str(message_row[2] or ""),
                attachments=tuple({**attachment, "observation_id": int(message_row[5]),
                    "observation_revision": int(message_row[6]), "account_id": message_row[7],
                    "account_kind": message_row[8], "chat_id": int(message_row[9]),
                    "message_id": int(message_row[1]), "peer_type": message_row[10]}
                    for attachment in json.loads(message_row[3])),
                message_date=str(message_row[4]),
                observation_id=int(message_row[5]), observation_revision=int(message_row[6]),
                account_id=message_row[7], account_kind=message_row[8], chat_id=int(message_row[9]),
            )
            for message_row in message_rows
        )
        return CandidateDetail(
            candidate_id=int(row[0]),
            status=str(row[1]),
            filter_result=str(row[2]),
            filter_reason=str(row[3]),
            title=str(row[4]) if row[4] is not None else None,
            ex_gid=int(row[5]) if row[5] is not None else None,
            ex_gallery_token=str(row[6]) if row[6] is not None else None,
            messages=messages,
            preview_url=str(row[7]) if row[7] is not None else None,
            torrent_count=int(row[8]) if row[8] is not None else None,
            torrent_hash=str(row[9]) if row[9] is not None else None,
            magnet_url=str(row[10]) if row[10] is not None else None,
            work_id=str(row[11]),
        )

    async def locate_candidate_message(
        self, candidate_id: int, file_unique_id: str | None
    ) -> tuple[int, int] | None:
        """Where a candidate's attachment was posted: `(chat_id, message_id)`.

        The MTProto download route needs this and a bot `file_id` cannot supply
        it. New attachments carry both numbers inline, but rows ingested before
        that field existed do not -- and those are exactly the oversized books an
        operator wants to re-fetch with a user account. Reading them back off
        `source_messages` means the feature works on an existing database instead
        of only on messages received after the upgrade.

        Matched on `file_unique_id` when there is one, because a candidate can
        hold several messages and only one of them holds the archive; the newest
        message is the fallback when the id is unknown.
        """
        return await asyncio.to_thread(
            self._locate_candidate_message_sync, candidate_id, file_unique_id
        )

    def _locate_candidate_message_sync(
        self, candidate_id: int, file_unique_id: str | None
    ) -> tuple[int, int] | None:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT sm.chat_id, sm.message_id, sm.file_unique_id "
                "FROM candidate_messages cm "
                "JOIN source_messages sm ON sm.id = cm.source_message_id "
                "WHERE cm.candidate_id = ? "
                "ORDER BY sm.message_date DESC, sm.message_id DESC",
                (candidate_id,),
            ).fetchall()
        if not rows:
            return None
        if file_unique_id:
            for row in rows:
                if str(row[2] or "") == file_unique_id:
                    return int(row[0]), int(row[1])
        return int(rows[0][0]), int(rows[0][1])

    async def create_manual_candidate(
        self,
        *,
        filter_reason: str,
        ex_gid: int | None = None,
        ex_gallery_token: str | None = None,
        magnet_url: str | None = None,
        torrent_hash: str | None = None,
        ingest_claim=None,
    ) -> int:
        """Create an already-approved candidate from an operator's manual link.

        Manual adds skip the Telegram review funnel: the row lands straight in
        APPROVED so a download can be enqueued immediately. It carries no
        title: a manually added work used to get an `ExHentai #<gid>` row here
        so the page had something to show, but R62 made the gallery the only
        automatic source of a name and R63 has the caller fetch the gallery
        *before* inserting -- so a candidate that exists has a real name or the
        display fallback, never a fabricated one.
        """
        return await asyncio.to_thread(
            self._create_manual_candidate_sync,
            filter_reason,
            ex_gid,
            ex_gallery_token,
            magnet_url,
            torrent_hash,
            ingest_claim,
        )

    @staticmethod
    def _gallery_candidate_id_sync(
        connection: sqlite3.Connection, ex_gid: int
    ) -> int | None:
        """Read the gallery's existing candidate id on an open connection.

        The body of `candidate_id_for_gallery`, shared so the in-transaction
        dup check and the gate read the same row the same way.
        """
        row = connection.execute(
            "SELECT id FROM candidates WHERE ex_gid = ? ORDER BY id LIMIT 1",
            (int(ex_gid),),
        ).fetchone()
        return int(row[0]) if row is not None else None

    def _create_manual_candidate_sync(
        self,
        filter_reason: str,
        ex_gid: int | None,
        ex_gallery_token: str | None,
        magnet_url: str | None,
        torrent_hash: str | None,
        ingest_claim=None,
    ) -> int:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self.insert_manual_candidate(
                connection, filter_reason=filter_reason, ex_gid=ex_gid, ex_gallery_token=ex_gallery_token,
                magnet_url=magnet_url, torrent_hash=torrent_hash, ingest_claim=ingest_claim,
            )

    def insert_manual_candidate(self, connection, *, filter_reason: str, ex_gid: int | None,
                                ex_gallery_token: str | None, magnet_url=None, torrent_hash=None,
                                ingest_claim=None) -> int:
        """Insert and finish ownership inside the caller's BEGIN IMMEDIATE transaction.

        The validated manual publisher also writes metadata before committing.
        No candidate or LINKED entry is visible if any part of that write fails.
        """
        if not connection.in_transaction:
            raise ValueError("Manual publication requires a write transaction")
        if ex_gid is not None:
            from app.candidates.entries import check_claim, claim_manual_gallery
            if ingest_claim is None:
                ingest_claim = claim_manual_gallery(connection, ex_gid, owner=secrets.token_hex(16))
            else:
                entry = check_claim(connection, ingest_claim)
                from app.candidates.identity import ingest_key
                if entry["unique_key"] != ingest_key(gallery_id=ex_gid):
                    raise ValueError("Manual claim does not match gallery")
        duplicate = self._manual_duplicate_sync(connection, ex_gid, torrent_hash)
        if duplicate is not None:
            raise duplicate
        try:
            cursor = connection.execute(
                "INSERT INTO candidates "
                "(status, ex_gid, ex_gallery_token, filter_result, filter_reason, magnet_url, torrent_hash) "
                "VALUES ('APPROVED', ?, ?, 'ACCEPT', ?, ?, ?)",
                (ex_gid, ex_gallery_token, filter_reason, magnet_url, torrent_hash),
            )
        except sqlite3.IntegrityError:
            duplicate = self._manual_duplicate_sync(connection, ex_gid, None)
            if duplicate is not None:
                raise duplicate from None
            raise
        candidate_id = int(cursor.lastrowid)
        if ingest_claim is not None:
            from app.candidates.entries import finish_claim
            finish_claim(connection, ingest_claim, candidate_id=candidate_id)
        return candidate_id

    async def set_candidate_metadata_value(
        self,
        candidate_id: int,
        field_name: str,
        field_value: str,
        source: str,
        confidence: float | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._set_candidate_metadata_value_sync,
            candidate_id,
            field_name,
            field_value,
            source,
            confidence,
        )

    def _set_candidate_metadata_value_sync(
        self,
        candidate_id: int,
        field_name: str,
        field_value: str,
        source: str,
        confidence: float | None,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO metadata_values "
                "(candidate_id, field_name, field_value, value_source, "
                "confidence) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(candidate_id, field_name, value_source) "
                "DO UPDATE SET field_value = excluded.field_value, "
                "confidence = excluded.confidence",
                (candidate_id, field_name, field_value, source, confidence),
            )

    async def transition_candidate_status(
        self,
        candidate_id: int,
        operator_name: str,
        action: str,
        new_status: str,
        note: str | None,
    ) -> None:
        await asyncio.to_thread(
            self._transition_candidate_status_sync,
            candidate_id,
            operator_name,
            action,
            new_status,
            note,
        )

    def _transition_candidate_status_sync(
        self,
        candidate_id: int,
        operator_name: str,
        action: str,
        new_status: str,
        note: str | None,
        connection=None,
    ) -> None:
        details = {"status": new_status}
        if note:
            details["note"] = note
        details_json = json.dumps(details, separators=(",", ":"))
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            cursor = connection.execute(
                "SELECT status FROM candidates WHERE id = ?",
                (candidate_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise LookupError(f"Candidate {candidate_id} does not exist")
            current_status = str(row[0])
            # `statuses_allowing` rather than a set of literals kept here: the
            # copy that used to live in this class drifted from the one the page
            # reads, and a state the page offers but the write refuses is a
            # button that can only produce an error.
            if current_status not in statuses_allowing(action):
                raise PermissionError(
                    f"Candidate in state {current_status} cannot be reviewed"
                )
            connection.execute(
                "UPDATE candidates SET status = ?, filter_reason = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_status, note or "", candidate_id),
            )
            connection.execute(
                "INSERT INTO review_actions "
                "(candidate_id, action, operator_name, details_json) "
                "VALUES (?, ?, ?, ?)",
                (candidate_id, action, operator_name, details_json),
            )

    async def set_manual_metadata(
        self,
        candidate_id: int,
        operator_name: str,
        field_name: str,
        field_value: str,
    ) -> None:
        await asyncio.to_thread(
            self._set_manual_metadata_sync,
            candidate_id,
            operator_name,
            field_name,
            field_value,
        )

    def _set_manual_metadata_sync(
        self,
        candidate_id: int,
        operator_name: str,
        field_name: str,
        field_value: str,
        connection=None,
    ) -> None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            candidate_row = connection.execute(
                "SELECT 1 FROM candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
            if candidate_row is None:
                raise LookupError(f"Candidate {candidate_id} does not exist")
            connection.execute(
                "INSERT INTO metadata_values "
                "(candidate_id, field_name, field_value, value_source, "
                "confidence, is_manual) VALUES (?, ?, ?, 'OPERATOR', 1.0, 1) "
                "ON CONFLICT(candidate_id, field_name, value_source) "
                "DO UPDATE SET field_value = excluded.field_value, "
                "confidence = 1.0, is_manual = 1, "
                "created_at = CURRENT_TIMESTAMP",
                (candidate_id, field_name, field_value),
            )
            connection.execute(
                "INSERT INTO review_actions "
                "(candidate_id, action, operator_name, details_json) "
                "VALUES (?, 'EDIT_METADATA', ?, ?)",
                (
                    candidate_id,
                    operator_name,
                    json.dumps(
                        {"field": field_name, "value": field_value},
                        separators=(",", ":"),
                    ),
                ),
            )

    async def set_metadata_lock(
        self,
        candidate_id: int,
        operator_name: str,
        field_name: str,
        locked: bool,
    ) -> None:
        await asyncio.to_thread(
            self._set_metadata_lock_sync,
            candidate_id,
            operator_name,
            field_name,
            locked,
        )

    def _set_metadata_lock_sync(
        self,
        candidate_id: int,
        operator_name: str,
        field_name: str,
        locked: bool,
        connection=None,
    ) -> None:
        """Pin or release every stored value for one field.

        The lock is set on all rows for the field, not just the winning one,
        because the operator is expressing a decision about the field rather
        than about the row that happens to be selected today: a later scrape
        adding a higher-confidence value must not slip past the lock by
        landing on a row that was never locked.
        """
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            candidate_row = connection.execute(
                "SELECT 1 FROM candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
            if candidate_row is None:
                raise LookupError(f"Candidate {candidate_id} does not exist")
            cursor = connection.execute(
                "UPDATE metadata_values SET is_locked = ? "
                "WHERE candidate_id = ? AND field_name = ?",
                (1 if locked else 0, candidate_id, field_name),
            )
            if cursor.rowcount == 0:
                raise LookupError(
                    f"Candidate {candidate_id} has no {field_name} value"
                )
            connection.execute(
                "INSERT INTO review_actions "
                "(candidate_id, action, operator_name, details_json) "
                "VALUES (?, 'LOCK_METADATA', ?, ?)",
                (
                    candidate_id,
                    operator_name,
                    json.dumps(
                        {"field": field_name, "locked": bool(locked)},
                        separators=(",", ":"),
                    ),
                ),
            )

    async def effective_metadata(self, candidate_id: int) -> dict[str, str]:
        return await asyncio.to_thread(
            self._effective_metadata_sync, candidate_id
        )

    def _effective_metadata_sync(self, candidate_id: int, connection=None) -> dict[str, str]:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            rows = connection.execute(
                # The same trust order the list queries use (R62): the
                # gallery's own record first, a caption line last. This is what
                # the archive path rules and the auto-approval rules read, so a
                # rule matching `{Title}` sees the work's name too.
                "SELECT mv.field_name, mv.field_value FROM metadata_values mv "
                "WHERE mv.candidate_id = ? ORDER BY mv.is_manual DESC, "
                + METADATA_SOURCE_RANK_SQL
                + " DESC, mv.confidence DESC, mv.created_at DESC",
                (candidate_id,),
            ).fetchall()
        metadata: dict[str, str] = {}
        for field_name, field_value in rows:
            metadata.setdefault(str(field_name), str(field_value))
        return metadata

    async def candidate_id_for_gallery(self, ex_gid: int) -> int | None:
        """The candidate that already owns this gallery id, if any.

        Keyed on the id alone, not the `(id, token)` pair the table is unique
        on: the token is part of the URL rather than part of the work's
        identity, and a re-post that spells it differently still names the same
        gallery. Used by the ingestion gate (R59) and by the dedup pass.
        """
        return await asyncio.to_thread(self._candidate_id_for_gallery_sync, ex_gid)

    def _candidate_id_for_gallery_sync(self, ex_gid: int) -> int | None:
        with self.connection() as connection:
            return self._gallery_candidate_id_sync(connection, ex_gid)

    async def pending_candidate_ids(
        self,
        limit: int = 100,
        *,
        oldest_first: bool = False,
        require_gallery: bool = False,
        after_id: int | None = None,
    ) -> tuple[int, ...]:
        """Candidates awaiting review, newest first unless asked otherwise.

        `oldest_first` exists for `AutoApprovalSweeper` and is not a preference.
        Newest-first plus a `LIMIT` is a window, not a cursor: with more pending
        candidates than the batch size, every sweep re-read the same newest page
        and a candidate that fell out of it was never evaluated again -- a rule
        would simply never see the oldest book in a backlog. A trial run wants
        the opposite order, because what an operator is checking is the rule
        against what just arrived, so the caller says which it needs.

        `after_id` is a bounded round-robin cursor for the sweeper. When it is
        supplied, rows after that id are returned first and the query wraps to
        the oldest eligible id. Trial runs leave it unset and therefore keep
        their newest-first behaviour.

        `require_gallery` is the same kind of necessity for the sweeper (R59):
        automatic rules never decide a candidate without a gallery id, so an
        unfiltered batch would let a backlog of them occupy the whole window
        and starve every candidate behind it.
        """
        return await asyncio.to_thread(
            self._pending_candidate_ids_sync, limit, oldest_first, require_gallery,
            after_id,
        )

    def _pending_candidate_ids_sync(
        self,
        limit: int,
        oldest_first: bool = False,
        require_gallery: bool = False,
        after_id: int | None = None,
    ) -> tuple[int, ...]:
        with self.connection() as connection:
            if after_id is not None and oldest_first:
                order = "ORDER BY (id <= ?) ASC, id ASC"
                params = (after_id, limit)
            else:
                order = "ORDER BY id " + ("ASC" if oldest_first else "DESC")
                params = (limit,)
            rows = connection.execute(
                "SELECT id FROM candidates WHERE status = 'PENDING_REVIEW' "
                + ("AND ex_gid IS NOT NULL " if require_gallery else "")
                + order
                + " LIMIT ?",
                params,
            ).fetchall()
        return tuple(int(row[0]) for row in rows)

    async def list_metadata(
        self, candidate_id: int
    ) -> tuple[MetadataEntry, ...]:
        return await asyncio.to_thread(self._list_metadata_sync, candidate_id)

    def list_metadata_sync(
        self, candidate_id: int
    ) -> tuple[MetadataEntry, ...]:
        return self._list_metadata_sync(candidate_id)

    async def re_evaluate_candidate_metadata_rules(
        self, candidate_id: int
    ) -> None:
        await asyncio.to_thread(
            self._re_evaluate_candidate_metadata_rules_sync,
            candidate_id,
        )

    def _re_evaluate_candidate_metadata_rules_sync(
        self, candidate_id: int, connection=None
    ) -> None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            source_row = connection.execute(
                "SELECT ts.id, ts.source_type, ts.chat_id, ts.display_name, "
                "ts.enabled, ts.rules_json FROM telegram_sources ts "
                "JOIN source_messages sm ON sm.rule_source_id = ts.id "
                "JOIN candidate_messages cm ON cm.source_message_id = sm.id "
                "WHERE cm.candidate_id = ? "
                "AND sm.message_state = 'ACTIVE' "
                "ORDER BY sm.id LIMIT 1",
                (candidate_id,),
            ).fetchone()
            if source_row is None:
                return
            source = self._source_from_row(source_row)
            current_status_row = connection.execute(
                "SELECT status FROM candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
            if current_status_row is None:
                return
            current_status = str(current_status_row[0])
            if current_status in {"APPROVED", "PROCESSING", "FAILED"}:
                return
            metadata_rows = connection.execute(
                "SELECT field_name, field_value FROM metadata_values "
                "WHERE candidate_id = ? "
                "ORDER BY is_manual DESC, confidence DESC, created_at",
                (candidate_id,),
            ).fetchall()
            metadata: dict[str, str] = {}
            for field_name, field_value in metadata_rows:
                field_key = str(field_name)
                if field_key in metadata:
                    continue
                metadata[field_key] = str(field_value)
            decision = evaluate_metadata_rules(source, metadata)
            if decision.result == "IGNORE":
                new_status = "REJECTED"
                new_filter_result = "IGNORE"
                new_filter_reason = decision.reason
            elif CandidateStore._candidate_title_missing(connection, candidate_id):
                # The other half of 「拿不到标题就待补充」 (R62): a candidate
                # whose gallery answered without a name -- or has not been read
                # yet -- waits here even though every metadata rule passed.
                # Reading the gallery is what moves it on, which is what makes
                # a failed scrape visible instead of silently reviewable.
                new_status = "NEEDS_INFO"
                new_filter_result = "NEEDS_INFO"
                new_filter_reason = MISSING_TITLE_REASON
            elif decision.result == "ACCEPT":
                if current_status in {"REJECTED", "NEEDS_INFO"}:
                    new_status = "PENDING_REVIEW"
                    new_filter_result = "ACCEPT"
                    new_filter_reason = decision.reason
                else:
                    return
            else:
                new_status = "NEEDS_INFO"
                new_filter_result = "NEEDS_INFO"
                new_filter_reason = decision.reason
            connection.execute(
                "UPDATE candidates SET status = ?, filter_result = ?, "
                "filter_reason = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (
                    new_status,
                    new_filter_result,
                    new_filter_reason,
                    candidate_id,
                ),
            )
            connection.execute(
                "INSERT INTO review_actions "
                "(candidate_id, action, operator_name, details_json) "
                "VALUES (?, 'METADATA_RULE', 'system', ?)",
                (
                    candidate_id,
                    json.dumps(
                        {
                            "result": decision.result,
                            "reason": decision.reason,
                            "source_id": source.source_id,
                        },
                        separators=(",", ":"),
                    ),
                ),
            )

    def _list_metadata_sync(self, candidate_id: int) -> tuple[MetadataEntry, ...]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT field_name, field_value, value_source, confidence, "
                "is_manual, created_at, is_locked FROM metadata_values "
                "WHERE candidate_id = ? ORDER BY is_manual DESC, field_name",
                (candidate_id,),
            ).fetchall()
        return tuple(
            MetadataEntry(
                field_name=str(row[0]),
                field_value=str(row[1]),
                value_source=str(row[2]),
                confidence=float(row[3]) if row[3] is not None else None,
                is_manual=bool(row[4]),
                created_at=str(row[5]),
                is_locked=bool(row[6]),
            )
            for row in rows
        )
