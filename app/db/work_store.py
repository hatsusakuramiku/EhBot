"""The downloaded-work read models: one book, its counts and its artifacts. (R119).

Queries only -- the writing paths are in `ArchivedWorkService`, which
owns the files as well.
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
from app.db.sql import SortSpec, order_by, title_subquery
from app.db.sql import _DOWNLOADED_SELECT, _TITLE_LANGUAGE_SQL, _TITLE_SUBQUERY
from app.db.rows import (
    _downloaded_work,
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




DOWNLOADED_PACK_FILTERS: tuple[str, ...] = (
    "all",
    "unpacked",
    "packed",
    "attention",
    "failed",
)

_DOWNLOADED_ATTENTION_STATES: tuple[str, ...] = (
    CONVERSION_STATE_WAITING_PASSWORD,
    CONVERSION_STATE_WAITING_VOLUMES,
    CONVERSION_STATE_WAITING_PATH,
)

DOWNLOADED_SORT_ORDERS: dict[str, SortSpec] = {
    "newest": SortSpec("job_id ASC", "job_id DESC"),
    "oldest": SortSpec("job_id ASC", "job_id DESC", default="asc"),
    "title": SortSpec(
        "title_value IS NULL, title_value COLLATE NOCASE ASC, job_id ASC",
        "title_value IS NULL, title_value COLLATE NOCASE DESC, job_id DESC",
        default="asc",
    ),
    "largest": SortSpec(
        "archive_size IS NULL, archive_size ASC, job_id ASC",
        "archive_size IS NULL, archive_size DESC, job_id DESC",
    ),
}

#: The download-plus-packaging join every downloaded-works query reads.
#:
#: The packaging task is found by `idempotency_key = 'convert:{candidate_id}'`
#: rather than by provider-and-candidate, because that key is what
#: `ConversionService` guarantees is unique per work -- matching on the provider
#: would need an aggregate to pick one of several rows and could pair a book with
#: a different attempt's error.
#:
#: `LEFT JOIN` on both artifacts: a work with no CBZ yet is precisely what the
#: 未打包 filter is for, so an inner join would hide the rows the page exists to
#: show.
_DOWNLOADED_SELECT = (
    "SELECT c.id, dj.id AS job_id, dj.provider, dj.state, "
    + title_subquery("c.id")
    + " AS title_value, "
    "arch.path, arch.size_bytes AS archive_size, "
    "pack.id AS pack_job_id, pack.state AS pack_state, "
    "pack.error_code, pack.error_message, "
    "cbz.path AS cbz_path, cbz.size_bytes, cbz.page_count, "
    "cbz.library_relative_path, "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Artist' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Category' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Language' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "c.thumb_url, dj.updated_at, "
    "pin.relative_path AS pinned_path, pin.is_manual AS pinned_is_manual, "
    # The AI answer, joined so the badge is one column rather than a query per
    # row. Joined on the candidate (its primary key) so it cannot multiply rows;
    # a candidate with no suggestion simply gets NULL.
    "sug.relative_path AS ai_relative_path, "
    # The Chinese tag list and the upstream one, read here so the 已下载 card
    # can show every Chinese tag without a query per row -- the same shape
    # the candidate list selects for its own cards.
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Tags' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'TagsRaw' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    # The filter verdict travels with the work so a flagged row can say why
    # without a second read (R60); the serializer decides whether it is shown.
    "c.filter_result, c.filter_reason, v.work_id, v.revision "
    "FROM download_jobs dj "
    "JOIN candidates c ON c.id = dj.candidate_id "
    "JOIN work_versions v ON v.candidate_id = c.id "
    "LEFT JOIN artifacts arch "
    "  ON arch.job_id = dj.id AND arch.artifact_type = 'ARCHIVE' "
    "LEFT JOIN download_jobs pack "
    "  ON pack.idempotency_key = 'convert:' || c.id "
    "LEFT JOIN artifacts cbz "
    "  ON cbz.job_id = pack.id AND cbz.artifact_type = 'CBZ' "
    "LEFT JOIN work_archive_paths pin ON pin.candidate_id = c.id "
    "LEFT JOIN ai_path_suggestions sug ON sug.candidate_id = c.id"
)


class WorkStore:
    """The downloaded-work read models: one book, its counts and its artifacts."""

    async def list_downloaded_works(
        self,
        *,
        search: str | None = None,
        pack_filter: str = "all",
        sort: str = "newest",
        direction: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[DownloadedWork], int]:
        """One page of downloaded works plus the unpaged total.

        A work here is a candidate with a COMPLETED download that produced an
        ARCHIVE artifact -- that is what「已下载」means, and it is also exactly
        what packaging can act on. The packaging task is joined in rather than
        fetched per row, so a page of fifty is two queries instead of fifty-one.

        `pack_filter` groups by packaging outcome because that is the axis this
        page exists for: an operator comes here to find what still needs packing
        or what failed, not to browse. An unknown value raises for the same
        reason an unknown facet does -- a silently ignored filter shows more rows
        than were asked for and looks like the filter working.
        """
        if pack_filter not in DOWNLOADED_PACK_FILTERS:
            raise ValueError(f"unknown pack filter: {pack_filter}")
        return await asyncio.to_thread(
            self._list_downloaded_works_sync,
            (search or "").strip(),
            pack_filter,
            sort,
            direction,
            offset,
            limit,
        )

    def _list_downloaded_works_sync(
        self,
        search: str,
        pack_filter: str,
        sort: str,
        direction: str | None,
        offset: int,
        limit: int,
    ) -> tuple[list[DownloadedWork], int]:
        where = [
            "dj.state = ?",
            "dj.provider <> ?",
            "arch.path IS NOT NULL",
        ]
        params: list[object] = [
            DOWNLOAD_STATE_COMPLETED,
            PROVIDER_CONVERSION,
        ]
        if search.strip():
            # Same `$…$` grammar as the candidate list, with `source:` bound to
            # the job's provider. A free word still matches a provider by its
            # code or Chinese label, so the old 「EH 归档」 search keeps working.
            compiled = downloaded_search_sql(
                parse_query(search, page=PAGE_DOWNLOADED)
            )
            if compiled.clause != "1=1":
                where.append(compiled.clause)
                params.extend(compiled.params)
        # Each filter is expressed against the CBZ artifact or the packing job's
        # state, never against the candidate's status: packaging leaves the
        # status alone, so the status cannot answer「打好包了吗」.
        if pack_filter == "packed":
            where.append("cbz.path IS NOT NULL")
        elif pack_filter == "unpacked":
            where.append("cbz.path IS NULL AND pack.state IS NULL")
        elif pack_filter == "failed":
            where.append("pack.state = ?")
            params.append(CONVERSION_STATE_FAILED)
        elif pack_filter == "attention":
            placeholders = ", ".join("?" for _ in _DOWNLOADED_ATTENTION_STATES)
            where.append(f"pack.state IN ({placeholders})")
            params.extend(_DOWNLOADED_ATTENTION_STATES)

        clause = " AND ".join(where)
        order = order_by(DOWNLOADED_SORT_ORDERS, sort, direction)
        with self.connection() as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM ({_DOWNLOADED_SELECT} WHERE {clause})",
                    tuple(params),
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"{_DOWNLOADED_SELECT} WHERE {clause} "
                f"ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [_downloaded_work(row) for row in rows], total

    async def candidate_artifacts(self, candidate_id: int) -> list[tuple[str, str]]:
        """``(artifact_type, path)`` for every file this candidate produced."""
        return await asyncio.to_thread(
            self._candidate_artifacts_sync, int(candidate_id)
        )

    def _candidate_artifacts_sync(self, candidate_id: int) -> list[tuple[str, str]]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT artifacts.artifact_type, artifacts.path "
                "FROM artifacts JOIN download_jobs "
                "  ON download_jobs.id = artifacts.job_id "
                "WHERE download_jobs.candidate_id = ? ORDER BY artifacts.id",
                (int(candidate_id),),
            ).fetchall()
        return [(str(row[0]), str(row[1])) for row in rows]

    async def downloaded_work_counts(self) -> dict[str, int]:
        """One count per pack filter, for the tab strip.

        Every filter is counted in one pass over the same join the list uses, so
        a badge cannot claim a number the list will not produce.
        """
        return await asyncio.to_thread(self._downloaded_work_counts_sync)

    def _downloaded_work_counts_sync(self) -> dict[str, int]:
        attention = ", ".join("?" for _ in _DOWNLOADED_ATTENTION_STATES)
        with self.connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*), "
                "SUM(CASE WHEN cbz_path IS NOT NULL THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN cbz_path IS NULL AND pack_state IS NULL "
                "         THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN pack_state = ? THEN 1 ELSE 0 END), "
                f"SUM(CASE WHEN pack_state IN ({attention}) THEN 1 ELSE 0 END) "
                f"FROM ({_DOWNLOADED_SELECT} WHERE dj.state = ? "
                "       AND dj.provider <> ? AND arch.path IS NOT NULL)",
                (
                    CONVERSION_STATE_FAILED,
                    *_DOWNLOADED_ATTENTION_STATES,
                    DOWNLOAD_STATE_COMPLETED,
                    PROVIDER_CONVERSION,
                ),
            ).fetchone()
        return {
            "all": int(row[0] or 0),
            "packed": int(row[1] or 0),
            "unpacked": int(row[2] or 0),
            "failed": int(row[3] or 0),
            "attention": int(row[4] or 0),
        }

    async def downloaded_work(self, candidate_id: int) -> DownloadedWork | None:
        """One work that has produced an archive, or None.

        Used by the action paths, which need the current paths and the packing
        state before they delete, rename or requeue anything.

        Deliberately *not* filtered on `state = COMPLETED`, unlike the list: a
        work being re-downloaded has an archive from its previous run and a job
        row that is PENDING again, and it must still be found. Filtering here
        would make it invisible, and the caller's「已有任务在进行」guard would be
        unreachable -- the operator would be told the work has no archive, which
        is both wrong and unactionable. The state travels on the DTO so the
        caller decides what to do about it.
        """
        return await asyncio.to_thread(
            self._downloaded_work_sync, int(candidate_id)
        )

    def _downloaded_work_sync(self, candidate_id: int, connection=None) -> DownloadedWork | None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            row = connection.execute(
                f"{_DOWNLOADED_SELECT} WHERE dj.provider <> ? "
                "  AND arch.path IS NOT NULL "
                "  AND c.id = ? ORDER BY dj.id DESC LIMIT 1",
                (PROVIDER_CONVERSION, candidate_id),
            ).fetchone()
        return _downloaded_work(row) if row is not None else None
