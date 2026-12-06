"""The review trail and the auto-approval rule table. (R120).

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
from app.db.archive_path_store import ArchivePathStore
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


class ReviewStore:
    """The review trail and the auto-approval rule table."""

    async def list_auto_approval_rules(
        self, *, enabled_only: bool = False
    ) -> tuple[AutoApprovalRule, ...]:
        return await asyncio.to_thread(
            self._list_auto_approval_rules_sync, enabled_only
        )

    def _list_auto_approval_rules_sync(
        self, enabled_only: bool, connection=None
    ) -> tuple[AutoApprovalRule, ...]:
        where_sql = "WHERE enabled = 1 " if enabled_only else ""
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            rows = connection.execute(
                "SELECT id, name, enabled, priority, version, condition_json, "
                "dsl_snapshot, created_at, updated_at, case_sensitive, action, rule_uuid "
                "FROM auto_approval_rules "
                + where_sql
                + "ORDER BY priority, id"
            ).fetchall()
        return tuple(self._auto_approval_rule_from_row(row) for row in rows)

    async def get_auto_approval_rule(
        self, rule_id: int
    ) -> AutoApprovalRule | None:
        return await asyncio.to_thread(self._get_auto_approval_rule_sync, rule_id)

    def _get_auto_approval_rule_sync(
        self, rule_id: int, connection=None
    ) -> AutoApprovalRule | None:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            row = connection.execute(
                "SELECT id, name, enabled, priority, version, condition_json, "
                "dsl_snapshot, created_at, updated_at, case_sensitive, action, rule_uuid "
                "FROM auto_approval_rules "
                "WHERE id = ?",
                (rule_id,),
            ).fetchone()
        return self._auto_approval_rule_from_row(row) if row is not None else None

    async def save_auto_approval_rule(
        self,
        *,
        rule_id: int | None,
        name: str,
        enabled: bool,
        priority: int,
        condition: dict,
        dsl_snapshot: str,
        case_sensitive: bool = False,
        action: str = RULE_ACTION_APPROVE,
    ) -> AutoApprovalRule:
        return await asyncio.to_thread(
            self._save_auto_approval_rule_sync,
            rule_id,
            name,
            enabled,
            priority,
            condition,
            dsl_snapshot,
            case_sensitive,
            action,
        )

    def _save_auto_approval_rule_sync(
        self,
        rule_id: int | None,
        name: str,
        enabled: bool,
        priority: int,
        condition: dict,
        dsl_snapshot: str,
        case_sensitive: bool = False,
        action: str = RULE_ACTION_APPROVE,
        connection=None,
    ) -> AutoApprovalRule:
        with nullcontext(connection) if connection is not None else self.connection() as connection:
            if rule_id is None:
                cursor = connection.execute(
                    "INSERT INTO auto_approval_rules "
                    "(name, enabled, priority, condition_json, dsl_snapshot, "
                    "case_sensitive, action) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        name,
                        int(enabled),
                        priority,
                        json.dumps(condition, ensure_ascii=False, separators=(",", ":")),
                        dsl_snapshot,
                        int(case_sensitive),
                        action,
                    ),
                )
                rule_id = int(cursor.lastrowid)
            else:
                cursor = connection.execute(
                    "UPDATE auto_approval_rules SET name = ?, enabled = ?, "
                    "priority = ?, condition_json = ?, dsl_snapshot = ?, "
                    "case_sensitive = ?, action = ?, "
                    "version = version + 1, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (
                        name,
                        int(enabled),
                        priority,
                        json.dumps(condition, ensure_ascii=False, separators=(",", ":")),
                        dsl_snapshot,
                        int(case_sensitive),
                        action,
                        rule_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise LookupError(f"Automatic approval rule {rule_id} does not exist")
            result = self._get_auto_approval_rule_sync(rule_id, connection=connection)
        if result is None:
            raise LookupError(f"Automatic approval rule {rule_id} does not exist")
        return result

    async def set_auto_approval_rule_enabled(
        self, rule_id: int, enabled: bool
    ) -> None:
        await asyncio.to_thread(
            self._set_auto_approval_rule_enabled_sync, rule_id, enabled
        )

    def _set_auto_approval_rule_enabled_sync(
        self, rule_id: int, enabled: bool
    ) -> None:
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE auto_approval_rules SET enabled = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (int(enabled), rule_id),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"Automatic approval rule {rule_id} does not exist")

    async def delete_auto_approval_rule(self, rule_id: int) -> None:
        await asyncio.to_thread(self._delete_auto_approval_rule_sync, rule_id)

    def _delete_auto_approval_rule_sync(self, rule_id: int) -> None:
        """Remove a rule outright.

        A hard delete rather than a disabled flag: `enabled` already expresses
        「暂时不要跑这条」, so a second, permanent kind of
        disabled would leave the list showing rules an operator believes they
        removed. What the rule *did* survives regardless -- `record_review_action`
        stores the whole rule snapshot on every automatic approval, so a
        deleted rule's past decisions remain auditable without the row.

        `LookupError` rather than a silent no-op, for the reason
        `_save_auto_approval_rule_sync` raises it: a delete that hits nothing is
        a stale page acting on a rule someone else already removed, and the
        caller has to be able to say so.
        """
        with self.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM auto_approval_rules WHERE id = ?", (rule_id,)
            )
            if cursor.rowcount != 1:
                raise LookupError(
                    f"Automatic approval rule {rule_id} does not exist"
                )

    async def record_review_action(
        self, candidate_id: int, action: str, operator_name: str, details: dict
    ) -> None:
        await asyncio.to_thread(
            self._record_review_action_sync,
            candidate_id,
            action,
            operator_name,
            details,
        )

    def _record_review_action_sync(
        self, candidate_id: int, action: str, operator_name: str, details: dict
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO review_actions "
                "(candidate_id, action, operator_name, details_json) "
                "VALUES (?, ?, ?, ?)",
                (
                    candidate_id,
                    action,
                    operator_name,
                    json.dumps(details, ensure_ascii=False, separators=(",", ":")),
                ),
            )

    async def list_review_actions(
        self, candidate_id: int
    ) -> tuple[ReviewActionEntry, ...]:
        return await asyncio.to_thread(
            self._list_review_actions_sync, candidate_id
        )

    def list_review_actions_sync(
        self, candidate_id: int
    ) -> tuple[ReviewActionEntry, ...]:
        return self._list_review_actions_sync(candidate_id)

    def _list_review_actions_sync(
        self, candidate_id: int
    ) -> tuple[ReviewActionEntry, ...]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT action, operator_name, details_json, created_at "
                "FROM review_actions WHERE candidate_id = ? "
                "ORDER BY id DESC",
                (candidate_id,),
            ).fetchall()
        return tuple(
            ReviewActionEntry(
                action=str(row[0]),
                operator_name=str(row[1]),
                details=self._safe_json(row[2]),
                created_at=str(row[3]),
            )
            for row in rows
        )
