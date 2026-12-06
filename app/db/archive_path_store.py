"""Archive path pins and the path rule table. (R120).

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
from app.db.credential_store import CredentialStore
from app.db.settings_store import SettingsStore
from app.db.work_store import WorkStore
from app.db.sql import (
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


class ArchivePathStore:
    """Archive path pins and the path rule table."""

    async def archive_path_pin(self, candidate_id: int) -> dict | None:
        """The explicit archive path set for one work, if there is one."""
        return await asyncio.to_thread(self._archive_path_pin_sync, candidate_id)

    def _archive_path_pin_sync(self, candidate_id: int) -> dict | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT relative_path, is_manual, operator_name, updated_at "
                "FROM work_archive_paths WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "relative_path": str(row[0]),
            "is_manual": bool(row[1]),
            "operator_name": str(row[2]),
            "updated_at": str(row[3]) if row[3] is not None else "",
        }

    async def candidate_at_archive_path(self, relative_path: str) -> int | None:
        """Which work is pinned to this path, or None if it is free.

        The read behind「名称已存在」. It answers about the *pin* only; the caller
        also has to look at the filesystem, because a book packed before anyone
        pinned anything occupies a name without a row here.
        """
        return await asyncio.to_thread(
            self._candidate_at_archive_path_sync, relative_path
        )

    def _candidate_at_archive_path_sync(self, relative_path: str) -> int | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT candidate_id FROM work_archive_paths "
                "WHERE relative_path = ?",
                (relative_path,),
            ).fetchone()
        return int(row[0]) if row is not None else None

    async def set_archive_path_pin(
        self,
        candidate_id: int,
        relative_path: str,
        *,
        is_manual: bool = True,
        operator_name: str = "admin",
    ) -> None:
        """Record where this work's CBZ must land from now on.

        A computed write against a work whose path the operator typed is a no-op
        -- not a partial update that keeps the flag and replaces the path. That is
        the whole content of the guard: a batch re-file recomputes paths from the
        layout template, and a template is a default, so it must not overwrite a
        decision. An operator who named one book by hand and then batch-packs
        fifty keeps that name.
        """
        await asyncio.to_thread(
            self._set_archive_path_pin_sync,
            candidate_id,
            relative_path,
            is_manual,
            operator_name,
        )

    def _set_archive_path_pin_sync(
        self,
        candidate_id: int,
        relative_path: str,
        is_manual: bool,
        operator_name: str,
    ) -> None:
        with self.connection() as connection:
            self.write_archive_path_pin(connection, candidate_id, relative_path, is_manual, operator_name)

    @staticmethod
    def write_archive_path_pin(
        connection: sqlite3.Connection, candidate_id: int, relative_path: str,
        is_manual: bool, operator_name: str, *, override_manual: bool = False,
    ) -> None:
        """Write a pin in the caller's transaction; only forced refile overrides manual paths."""
        connection.execute(
            "INSERT INTO work_archive_paths "
            "(candidate_id, relative_path, is_manual, operator_name) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(candidate_id) DO UPDATE SET "
            "  relative_path = excluded.relative_path, "
            "  is_manual = excluded.is_manual, "
            "  operator_name = excluded.operator_name, "
            "  updated_at = CURRENT_TIMESTAMP "
            # Guard the whole UPDATE: retaining only is_manual while changing
            # relative_path would still overwrite the operator's decision.
            "WHERE ? OR NOT (work_archive_paths.is_manual = 1 "
            "           AND excluded.is_manual = 0)",
            (candidate_id, relative_path, 1 if is_manual else 0, operator_name, override_manual),
        )

    async def override_archive_path_pin(
        self,
        candidate_id: int,
        relative_path: str,
        *,
        operator_name: str = "admin",
    ) -> None:
        """Record a computed path over one the operator typed.

        The one caller is 强制重新归档, whose instruction is 「所有作品按当前
        规则重算」 -- so the guard in `set_archive_path_pin`, which exists so a
        *default* never overwrites a decision, is exactly what must not apply.
        A named method rather than a `force=` flag on that one, because the
        bypass has to be greppable: nothing else in this codebase should be able
        to demote a manual pin, and a boolean argument is how that would happen by
        accident.

        `is_manual` is written as 0 on purpose: after the move the pin is a
        computed path again, so the next template change may re-file the book.
        """
        await asyncio.to_thread(
            self._override_archive_path_pin_sync,
            candidate_id,
            relative_path,
            operator_name,
        )

    def _override_archive_path_pin_sync(
        self, candidate_id: int, relative_path: str, operator_name: str
    ) -> None:
        with self.connection() as connection:
            self.write_archive_path_pin(
                connection, candidate_id, relative_path, False, operator_name, override_manual=True,
            )

    async def clear_archive_path_pin(self, candidate_id: int) -> None:
        """Drop the pin, so the layout template decides again."""
        await asyncio.to_thread(self._clear_archive_path_pin_sync, candidate_id)

    def _clear_archive_path_pin_sync(self, candidate_id: int) -> None:
        with self.connection() as connection:
            connection.execute(
                "DELETE FROM work_archive_paths WHERE candidate_id = ?",
                (candidate_id,),
            )

    async def list_archive_path_rules(
        self, *, enabled_only: bool = False
    ) -> tuple[ArchivePathRule, ...]:
        return await asyncio.to_thread(
            self._list_archive_path_rules_sync, enabled_only
        )

    def _list_archive_path_rules_sync(
        self, enabled_only: bool
    ) -> tuple[ArchivePathRule, ...]:
        where_sql = "WHERE enabled = 1 " if enabled_only else ""
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT id, name, enabled, priority, version, condition_json, "
                "dsl_snapshot, path_template, created_at, updated_at, "
                "case_sensitive, rule_uuid FROM archive_path_rules "
                + where_sql
                + "ORDER BY priority, id"
            ).fetchall()
        return tuple(
            self._archive_path_rule_from_row(row) for row in rows
        )

    async def get_archive_path_rule(
        self, rule_id: int
    ) -> ArchivePathRule | None:
        return await asyncio.to_thread(
            self._get_archive_path_rule_sync, rule_id
        )

    def _get_archive_path_rule_sync(
        self, rule_id: int, connection=None
    ) -> ArchivePathRule | None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            row = connection.execute(
                "SELECT id, name, enabled, priority, version, condition_json, "
                "dsl_snapshot, path_template, created_at, updated_at, "
                "case_sensitive, rule_uuid FROM archive_path_rules WHERE id = ?",
                (rule_id,),
            ).fetchone()
        return (
            self._archive_path_rule_from_row(row)
            if row is not None
            else None
        )

    async def save_archive_path_rule(
        self,
        *,
        rule_id: int | None,
        name: str,
        enabled: bool,
        priority: int,
        condition: dict,
        dsl_snapshot: str,
        path_template: str,
        case_sensitive: bool = False,
    ) -> ArchivePathRule:
        return await asyncio.to_thread(
            self._save_archive_path_rule_sync,
            rule_id,
            name,
            enabled,
            priority,
            condition,
            dsl_snapshot,
            path_template,
            case_sensitive,
        )

    def _save_archive_path_rule_sync(
        self,
        rule_id: int | None,
        name: str,
        enabled: bool,
        priority: int,
        condition: dict,
        dsl_snapshot: str,
        path_template: str,
        case_sensitive: bool = False,
        connection=None,
    ) -> ArchivePathRule:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            if rule_id is None:
                cursor = connection.execute(
                    "INSERT INTO archive_path_rules "
                    "(name, enabled, priority, condition_json, dsl_snapshot, "
                    "path_template, case_sensitive) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        name,
                        int(enabled),
                        priority,
                        json.dumps(
                            condition, ensure_ascii=False, separators=(",", ":")
                        ),
                        dsl_snapshot,
                        path_template,
                        int(case_sensitive),
                    ),
                )
                rule_id = int(cursor.lastrowid)
            else:
                cursor = connection.execute(
                    "UPDATE archive_path_rules SET name = ?, enabled = ?, "
                    "priority = ?, condition_json = ?, dsl_snapshot = ?, "
                    "path_template = ?, case_sensitive = ?, "
                    "version = version + 1, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (
                        name,
                        int(enabled),
                        priority,
                        json.dumps(
                            condition, ensure_ascii=False, separators=(",", ":")
                        ),
                        dsl_snapshot,
                        path_template,
                        int(case_sensitive),
                        rule_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise LookupError(
                        f"Archive path rule {rule_id} does not exist"
                    )
            result = self._get_archive_path_rule_sync(rule_id, connection=connection)
        if result is None:
            raise LookupError(f"Archive path rule {rule_id} does not exist")
        return result

    async def set_archive_path_rule_enabled(
        self, rule_id: int, enabled: bool
    ) -> None:
        await asyncio.to_thread(
            self._set_archive_path_rule_enabled_sync, rule_id, enabled
        )

    def _set_archive_path_rule_enabled_sync(
        self, rule_id: int, enabled: bool
    ) -> None:
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE archive_path_rules SET enabled = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (int(enabled), rule_id),
            )
            if cursor.rowcount != 1:
                raise LookupError(
                    f"Archive path rule {rule_id} does not exist"
                )

    async def delete_archive_path_rule(self, rule_id: int) -> None:
        await asyncio.to_thread(self._delete_archive_path_rule_sync, rule_id)

    def _delete_archive_path_rule_sync(self, rule_id: int) -> None:
        """Remove a routing rule outright.

        A hard delete rather than a disabled flag, for the same reason the
        auto-approval one is: `enabled` already means 「暂时不要跑这条」, and a
        second, permanent kind of disabled would leave the list showing rules
        an operator believes they removed. A rule produces no audit trail of
        its own -- the pack just computes a path each time -- so deleting it
        cannot rewrite anything.

        `LookupError` rather than a silent no-op: a delete that hits nothing is
        a stale page acting on a rule someone else already removed.
        """
        with self.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM archive_path_rules WHERE id = ?", (rule_id,)
            )
            if cursor.rowcount != 1:
                raise LookupError(
                    f"Archive path rule {rule_id} does not exist"
                )
