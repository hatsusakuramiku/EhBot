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
from app.db.ai_store import AiCatalogueStore
from app.db.tool_profile_store import ToolProfileStore
from app.db.source_store import SourceStore
from app.db.candidate_store import CandidateStore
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


#: Status -> counter key. This is the single place a candidate state is mapped
#: to the name the interface uses for its tab badges, so a new state shows up

#: The two directions a `dir` query parameter may name.
SORT_DIRECTIONS: frozenset[str] = frozenset({"asc", "desc"})

class DuplicateCandidateError(ValueError):
    """A manual add named a work this deployment already holds.

    Raised in place of letting the gallery unique index surface as a 500: a
    duplicate is the *expected* outcome of pasting the same link twice, so it
    travels as a value the route can render rather than as an integrity
    failure. The existing row rides along so the page can offer to open it.
    """

    #: The noun for what was duplicated, used verbatim in the message.
    label = "候选"

    def __init__(self, existing_candidate_id: int, existing_work_id: str | None = None) -> None:
        self.existing_candidate_id = int(existing_candidate_id)
        self.existing_work_id = existing_work_id
        super().__init__(f"该{self.label}已有候选 #{self.existing_candidate_id}")


class DuplicateGalleryCandidate(DuplicateCandidateError):
    label = "画廊"


class DuplicateTorrentCandidate(DuplicateCandidateError):
    label = "磁力链接"


def sort_direction(
    sorts: Mapping[str, SortSpec],
    key: str,
    direction: str | None,
    fallback: str = "newest",
) -> str:
    """The direction a request actually gets, for links and hidden fields."""
    spec = sorts.get(key) or sorts[fallback]
    return direction if direction in SORT_DIRECTIONS else spec.default


#: Allowed sort keys mapped to their ORDER BY bodies. Values are interpolated into
#: SQL, so this table is the boundary that keeps a query-string value out of the

#: The operator's 「标题来源」 preference lives in `archive_settings` under this
#: key, written by `ArchiveSettingsService.save_title_source`. The literal is
#: spelled here rather than imported from `app.archive.service`, which imports
#: `app.conversion`, which imports this module -- a real cycle. A test pins the
#: two together so the copy cannot rot.


#: `system_settings` row that records the one-time R62 title repair.
TITLE_MAINTENANCE_KEY = "title_maintenance_v1"

#: `1` when the preference is Japanese (the default, and what an unset row
#: means), `0` when it is English. Read inside the query rather than passed in,
#: so every list -- candidates, downloaded, dedup, the detail page -- follows
#: the setting without ten call sites having to remember to carry it.

#: Trust order of `metadata_values.value_source`, as a SQL fragment (R62).
#:
#: The gallery page is the work's own record and outranks everything but the
#: operator's own edit -- and `is_manual`, which is ordered separately and ahead
#: of this wherever it is used. The codes are the same literals
#: `app/api/status.py` labels and the writers insert; the rank has to live where
#: the comparison happens, which is why this fragment is shared with
#: `app/conversion` instead of being written out twice. `AI` (R83) sits just
#: below the operator's own manual-add, above a torrent's contents: a model's
#: guess is better than a filename but worse than anything the gallery said.

#: How a work's name is chosen out of everything its candidate collected (R62).
#:
#: Three keys, in this order:
#:
#: 1. `is_manual` -- a value the operator typed wins outright, whichever
#:    language they put it in.
#: 2. the language, following 「标题来源」. `JapaneseTitle` is only ever written
#:    by a gallery scrape, so this layer is the operator's 「优先日文名」 rule
#:    written down, not a guess.
#: 3. the source rank above. Since R62 the gallery is the *only* automatic
#:    source of a title -- the caption is no longer parsed for one -- and the
#:    lower ranks are kept for rows written before that change until the
#:    one-time maintenance (see `maintain_titles`) clears them.
#:
#: Built rather than pasted because the same resolution is read by six queries,
#: and six copies is exactly how they came to disagree.


#: Projection shared by the paged and legacy candidate queries. Both read the
#: same columns in the same order, which is what lets a single row mapper serve


#: Which packaging outcome the 已下载内容 page is showing. Also the whitelist:
#: `list_downloaded_works` refuses a name that is not here rather than letting a
#: query-string value decide a WHERE clause.
DOWNLOADED_PACK_FILTERS: tuple[str, ...] = (
    "all",
    "unpacked",
    "packed",
    "attention",
    "failed",
)

#: Packing states that are waiting on the operator rather than failing. They get
#: their own filter because the remedy differs -- supply a password or the
#: missing volume, then requeue the same task.
_DOWNLOADED_ATTENTION_STATES: tuple[str, ...] = (
    CONVERSION_STATE_WAITING_PASSWORD,
    CONVERSION_STATE_WAITING_VOLUMES,
    CONVERSION_STATE_WAITING_PATH,
)

#: Whitelisted sorts, for the reason `CANDIDATE_SORT_ORDERS` is: nothing outside
#: this table may reach the ORDER BY text.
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


#: The column list every `ai_providers` read shares. One constant because a
#: mapper and its SELECT drifting apart is a bug that only shows up as a wrong
#: field on a page, and there are four places that read this table.
#: The chain projection keeps the same provider/model field order as these DTOs.
#: The chain query joins both tables and has to say so with aliases; it is the


#: Facet name -> definition. The names are the query-string keys, so this table
#: is also the whitelist: `_list_candidates_page_sync` refuses a name that is

#: How many values one facet group offers. A sidebar listing every tag in the
#: library is not a filter, it is a second scroll region -- the operator reaches

#: How many metadata rows one facet group reads before it stops counting. The
#: sidebar is a convenience, not a report: an install large enough to hit this
#: still gets the common values, and the cap is what keeps a page render from

#: Match one value inside a comma-joined field. The value is wrapped in commas
#: on both sides so 「loli」 does not match 「lolicon」; the two `replace` calls
#: normalise the separator first, because the writers join with ", " and the


class Database(AiCatalogueStore, ArchivePathStore, CandidateStore, CredentialStore, ReviewStore, SettingsStore, SourceStore, ToolProfileStore, WorkStore):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.initialized = False
        from app.candidates.execution import IngestProcessors
        self.ingest_processors = IngestProcessors()

    async def initialize(self) -> None:
        await asyncio.to_thread(self._initialize_sync)
        self.initialized = True

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """One connection, committed or rolled back, and always closed.

        `with sqlite3.connect(...) as connection` does **not** close anything --
        it only ends the transaction -- so every one of the call sites that used
        the bare connection was leaving the handle to the garbage collector.
        On CPython that mostly works and on a WAL database it mostly does not
        show, but "mostly" is doing real work in that sentence: an open handle
        holds its read snapshot, which is what keeps `-wal` growing and what
        turns a checkpoint into a no-op.

        This is also the public entry point the services use. They reached into
        `Database._connect` before -- 27 call sites, each carrying its own
        `noqa: SLF001` -- which is a private method serving as an API. Naming it
        does not fix the layering, but it does stop the linter suppression from
        being the thing that documents it.
        """
        connection = self._connect()
        try:
            with connection:
                yield connection
                execution = current_execution.get()
                if (connection.total_changes and execution is not None
                        and execution.database_path == self.path):
                    execution.check(connection)
                if connection.total_changes:
                    for account_execution in current_account_executions.get():
                        if account_execution.database_path == self.path:
                            account_execution.check(connection)
        finally:
            connection.close()


    def _initialize_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        migrations_path = Path(__file__).with_name("migrations")
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            applied = {
                row[0]
                for row in connection.execute("SELECT version FROM schema_migrations")
            }
            for migration in sorted(migrations_path.glob("*.sql")):
                version = int(migration.stem.split("_", 1)[0])
                if version in applied:
                    continue
                migration_sql = migration.read_text(encoding="utf-8")
                # executescript commits a pending transaction before it starts.
                # Run the Python identity backfill after DDL, without a second
                # executescript, so failures roll back the entire migration.
                connection.executescript("BEGIN IMMEDIATE;\n" + migration_sql)
                if version == 31:
                    from app.candidates.migration import backfill_ingestion
                    backfill_ingestion(connection)
                connection.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, CURRENT_TIMESTAMP)",
                    (version,),
                )
                connection.commit()

    async def check_writable(self) -> bool:
        if not self.initialized:
            return False
        return await asyncio.to_thread(self._check_writable_sync)

    async def schema_version(self) -> int:
        """The highest applied migration, or 0 before the first one.

        `schema_migrations` is the only record of what a database file has
        actually run, which is what a support question needs: the code version
        says what was shipped, this says what the file has seen.
        """
        return await asyncio.to_thread(self._schema_version_sync)

    def _schema_version_sync(self) -> int:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def _check_writable_sync(self) -> bool:
        try:
            with self.connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.rollback()
            return True
        except sqlite3.Error:
            return False


    async def maintain_titles(self) -> dict[str, object]:
        """One-time repair of the titles written before R62.

        Run once at startup (`app/wiring.build_lifespan`). The display query
        already ignores these rows -- the gallery outranks the caption -- so this
        pass is not what makes a card correct; it is what stops the *stored*
        rows from lying. A caption's first line is not a title, and leaving it
        in the metadata table means the drawer offers it as one, and a candidate
        whose gallery answered without a name would look named.

        Only rows no operator wrote are touched (`is_manual` / `is_locked` are
        skipped), and only the three sources the message parser used to write.
        A candidate left without a name goes back to 待补充 -- from the statuses
        where that is a real statement, never out of APPROVED or REJECTED.

        Idempotent through a marker in `system_settings`.
        """
        return await asyncio.to_thread(self._maintain_titles_sync)

    def _maintain_titles_sync(self) -> dict[str, object]:
        with self.connection() as connection:
            done = connection.execute(
                "SELECT value FROM system_settings WHERE key = ?",
                (TITLE_MAINTENANCE_KEY,),
            ).fetchone()
            if done is not None:
                return {
                    "status": "already_done",
                    "scanned": 0,
                    "deleted": 0,
                    "needs_info": 0,
                }
            candidate_ids = [
                int(row[0])
                for row in connection.execute(
                    "SELECT DISTINCT candidate_id FROM metadata_values "
                    "WHERE field_name = 'Title' "
                    "AND value_source IN ('TELEGRAM', 'INFERRED', 'FILENAME') "
                    "AND is_manual = 0 AND is_locked = 0"
                ).fetchall()
            ]
            deleted = connection.execute(
                "DELETE FROM metadata_values WHERE field_name = 'Title' "
                "AND value_source IN ('TELEGRAM', 'INFERRED', 'FILENAME') "
                "AND is_manual = 0 AND is_locked = 0"
            ).rowcount
            needs_info = 0
            for candidate_id in candidate_ids:
                if not self._candidate_title_missing(connection, candidate_id):
                    continue
                # A candidate the operator approved, rejected or that is
                # already downloading keeps its status: this pass repairs what
                # a title was read off, and none of those states is a statement
                # about the title.
                changed = connection.execute(
                    "UPDATE candidates SET status = 'NEEDS_INFO', "
                    "filter_result = 'NEEDS_INFO', filter_reason = ?, "
                    "updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND status IN ('PENDING_REVIEW', "
                    "'NEEDS_INFO')",
                    (MISSING_TITLE_REASON, candidate_id),
                ).rowcount
                needs_info += int(changed)
            connection.execute(
                "INSERT INTO system_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = CURRENT_TIMESTAMP",
                (
                    TITLE_MAINTENANCE_KEY,
                    json.dumps(
                        {
                            "completed_at": datetime.now(UTC).isoformat(
                                timespec="seconds"
                            ),
                            "scanned": len(candidate_ids),
                            "deleted": deleted,
                            "needs_info": needs_info,
                        },
                        separators=(",", ":"),
                    ),
                ),
            )
        return {
            "status": "completed",
            "scanned": len(candidate_ids),
            "deleted": deleted,
            "needs_info": needs_info,
        }


    @staticmethod
    def _manual_duplicate_sync(
        connection: sqlite3.Connection,
        ex_gid: int | None,
        torrent_hash: str | None,
    ) -> DuplicateCandidateError | None:
        """The existing candidate a manual add would duplicate, if any.

        Gallery first because it is the indexed, authoritative identity; the
        magnet check compares lowercased because a btih is hex and case is a
        spelling, not a different torrent. There is no unique index on
        `torrent_hash` -- adding one would fail on a database that already
        holds duplicates -- so this in-transaction read is the whole gate on
        the magnet side.
        """
        if ex_gid is not None:
            row = connection.execute(
                'SELECT c.id, w.work_id FROM candidates c JOIN work_versions w ON w.candidate_id = c.id '
                'WHERE c.ex_gid = ?', (ex_gid,),
            ).fetchone()
            if row is not None:
                return DuplicateGalleryCandidate(int(row[0]), str(row[1]))
        if torrent_hash:
            row = connection.execute(
                "SELECT c.id, w.work_id FROM candidates c JOIN work_versions w ON w.candidate_id = c.id "
                "WHERE LOWER(c.torrent_hash) = ? ORDER BY c.id LIMIT 1",
                (str(torrent_hash).lower(),),
            ).fetchone()
            if row is not None:
                return DuplicateTorrentCandidate(int(row[0]), str(row[1]))
        return None


    async def duplicate_gallery_groups(self) -> list[dict]:
        """Every candidate that shares a gallery id with at least one other.

        One row per candidate, ordered by gallery then by id, so the caller can
        group in one pass and the oldest member of each group is the first it
        sees. Read for the 一键去重 pass (R59); the ranking (packed, pages,
        oldest) is decided in `app.downloads.dedup`, not in SQL, because the
        three keys are a policy the operator stated in words.
        """
        return await asyncio.to_thread(self._duplicate_gallery_groups_sync)

    def _duplicate_gallery_groups_sync(self, connection=None) -> list[dict]:
        if connection is None:
            with self.connection() as connection:
                return self._duplicate_gallery_groups_sync(connection)
        rows = connection.execute(
                "SELECT c.id, c.ex_gid, c.status, "
                + title_subquery("c.id")
                + ", cbz.id IS NOT NULL, cbz.page_count, v.work_id, v.revision "
                "FROM candidates c "
                "JOIN work_versions v ON v.candidate_id = c.id "
                "LEFT JOIN download_jobs pack "
                "  ON pack.idempotency_key = 'convert:' || c.id "
                "LEFT JOIN artifacts cbz "
                "  ON cbz.job_id = pack.id AND cbz.artifact_type = 'CBZ' "
                "WHERE c.ex_gid IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM candidates other "
                "  WHERE other.ex_gid = c.ex_gid AND other.id != c.id) "
                "ORDER BY c.ex_gid, c.id"
            ).fetchall()
        return [
            {
                "candidate_id": int(row[0]),
                "ex_gid": int(row[1]),
                "status": str(row[2]),
                "title": str(row[3]) if row[3] is not None else None,
                "packaged": bool(row[4]),
                "page_count": int(row[5]) if row[5] is not None else None,
                "work_id": row[6],
                "expected_revision": row[7],
            }
            for row in rows
        ]


    @staticmethod
    def _auto_approval_rule_from_row(row: sqlite3.Row | tuple) -> AutoApprovalRule:
        condition = json.loads(str(row[5]))
        if not isinstance(condition, dict):
            raise ValueError("automatic approval rule condition must be an object")
        return AutoApprovalRule(
            rule_id=int(row[0]),
            name=str(row[1]),
            enabled=bool(row[2]),
            priority=int(row[3]),
            version=int(row[4]),
            condition=condition,
            dsl_snapshot=str(row[6]),
            created_at=str(row[7]),
            updated_at=str(row[8]),
            case_sensitive=bool(row[9]),
            action=str(row[10]),
            rule_uuid=str(row[11]),
        )


    @staticmethod
    def _archive_path_rule_from_row(
        row: sqlite3.Row | tuple,
    ) -> ArchivePathRule:
        condition = json.loads(str(row[5]))
        if not isinstance(condition, dict):
            raise ValueError("archive path rule condition must be an object")
        return ArchivePathRule(
            rule_id=int(row[0]),
            name=str(row[1]),
            enabled=bool(row[2]),
            priority=int(row[3]),
            version=int(row[4]),
            condition=condition,
            dsl_snapshot=str(row[6]),
            path_template=str(row[7]),
            created_at=str(row[8]),
            updated_at=str(row[9]),
            case_sensitive=bool(row[10]),
            rule_uuid=str(row[11]),
        )


    @staticmethod
    def _tool_profile_from_row(row) -> ToolProfile:
        return ToolProfile(
            profile_id=int(row[0]),
            name=str(row[1]),
            backend=str(row[2]),
            kind=str(row[3]),
            executable_path=str(row[4]) if row[4] is not None else None,
            supported_formats=tuple(json.loads(str(row[5]))),
            timeout_seconds=int(row[6]),
            capabilities=tuple(json.loads(str(row[7]))),
            enabled=bool(row[8]),
            profile_uuid=str(row[9]),
            revision=int(row[10]),
        )


    @staticmethod
    def _safe_json(value: str | None) -> dict:
        if not value:
            return {}
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return decoded if isinstance(decoded, dict) else {}

    # ------------------------------------------------------------------
    #  AI path suggestions (the answer cache)
    # ------------------------------------------------------------------
    #: One row per candidate; the row is *semantics*, not caching. The model is
    #: not deterministic, so the packer, the detail page and a later re-archive
    #: sweep have to read the same recorded answer -- and 「路径有变动」 is only
    #: a meaningful test against something that was recorded earlier.
    _AI_SUGGESTION_COLUMNS = (
        "candidate_id, fingerprint, prompt_hash, relative_path, directory, "
        "filename, provider_id, model_name, attempts, created_at, updated_at"
    )


