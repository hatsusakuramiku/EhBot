"""The archive tool profile table and its state. (R120).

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


class ToolProfileStore:
    """The archive tool profile table and its state."""

    async def list_archive_tool_profiles(
        self, *, enabled_only: bool = False
    ) -> tuple[ToolProfile, ...]:
        return await asyncio.to_thread(
            self._list_archive_tool_profiles_sync, enabled_only
        )

    def _list_archive_tool_profiles_sync(
        self, enabled_only: bool
    ) -> tuple[ToolProfile, ...]:
        where_sql = "WHERE enabled = 1 " if enabled_only else ""
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT id, name, backend, kind, executable_path, "
                "supported_formats, timeout_seconds, capabilities, enabled, profile_uuid, revision "
                "FROM archive_tool_profiles " + where_sql + "ORDER BY id"
            ).fetchall()
        return tuple(self._tool_profile_from_row(row) for row in rows)

    async def get_archive_tool_profile(self, name: str) -> ToolProfile | None:
        return await asyncio.to_thread(self._get_archive_tool_profile_sync, name)

    def _get_archive_tool_profile_sync(self, name: str) -> ToolProfile | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT id, name, backend, kind, executable_path, "
                "supported_formats, timeout_seconds, capabilities, enabled, profile_uuid, revision "
                "FROM archive_tool_profiles WHERE name = ?",
                (name,),
            ).fetchone()
        return self._tool_profile_from_row(row) if row is not None else None

    async def set_archive_tool_profile_state(
        self,
        name: str,
        *,
        enabled: bool | None = None,
        executable_path: str | None = None,
        timeout_seconds: int | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._set_archive_tool_profile_state_sync,
            name,
            enabled,
            executable_path,
            timeout_seconds,
        )

    def _set_archive_tool_profile_state_sync(
        self,
        name: str,
        enabled: bool | None,
        executable_path: str | None,
        timeout_seconds: int | None,
        *,
        connection=None,
    ) -> None:
        assignments: list[str] = []
        params: list[object] = []
        if enabled is not None:
            assignments.append("enabled = ?")
            params.append(int(enabled))
        if executable_path is not None:
            assignments.append("executable_path = ?")
            params.append(executable_path)
        if timeout_seconds is not None:
            if timeout_seconds <= 0:
                raise ValueError("timeout_seconds must be positive")
            assignments.append("timeout_seconds = ?")
            params.append(int(timeout_seconds))
        if not assignments:
            return
        assignments.append("updated_at = CURRENT_TIMESTAMP")
        params.append(name)
        with self.connection() if connection is None else nullcontext(connection) as connection:
            cursor = connection.execute(
                "UPDATE archive_tool_profiles SET "
                + ", ".join(assignments)
                + " WHERE name = ?",
                tuple(params),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"Archive tool profile {name!r} does not exist")
