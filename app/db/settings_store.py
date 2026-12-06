"""Stored preferences: the `system_settings` and `archive_settings` tables. (R119).

Raw table access and the version bump that follows every write. The
validation and the command receipts live in `app/settings/`, not here.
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




class SettingsStore:
    """Stored preferences: the `system_settings` and `archive_settings` tables."""

    async def archive_settings(self) -> dict[str, str]:
        return await asyncio.to_thread(self._archive_settings_sync)

    def _archive_settings_sync(self) -> dict[str, str]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT key, value FROM archive_settings"
            ).fetchall()
        return {str(row[0]): str(row[1]) for row in rows}

    async def save_archive_settings(self, values: dict[str, str]) -> None:
        await asyncio.to_thread(self._save_archive_settings_sync, values)

    def _save_archive_settings_sync(self, values: dict[str, str]) -> None:
        with self.connection() as connection:
            for key, value in values.items():
                connection.execute(
                    "INSERT INTO archive_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                    "updated_at = CURRENT_TIMESTAMP",
                    (str(key), str(value)),
                )

    async def system_settings(self) -> dict[str, str]:
        return await asyncio.to_thread(self._system_settings_sync)

    def _system_settings_sync(self) -> dict[str, str]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT key, value FROM system_settings"
            ).fetchall()
        return {str(row[0]): str(row[1]) for row in rows}

    async def save_system_settings(self, values: dict[str, str]) -> None:
        await asyncio.to_thread(self._save_system_settings_sync, values)

    def _save_system_settings_sync(self, values: dict[str, str]) -> None:
        with self.connection() as connection:
            for key, value in values.items():
                connection.execute(
                    "INSERT INTO system_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                    "updated_at = CURRENT_TIMESTAMP",
                    (str(key), str(value)),
                )


    # -------------------------------------------------------------- AI providers
