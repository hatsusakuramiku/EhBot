"""Telegram sources and the raw update inbox they fill. (R120).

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


class SourceStore:
    """Telegram sources and the raw update inbox they fill."""

    @staticmethod
    def _ensure_bot_account(connection: sqlite3.Connection) -> int:
        connection.execute(
            "INSERT INTO telegram_accounts "
            "(account_type, display_name, session_path, status) "
            "VALUES ('BOT', 'Telegram Bot API', 'bot-api://configured', "
            "'DISCONNECTED') ON CONFLICT(session_path) DO NOTHING"
        )
        return int(
            connection.execute(
                "SELECT id FROM telegram_accounts "
                "WHERE session_path = 'bot-api://configured'"
            ).fetchone()[0]
        )

    @staticmethod
    def _ensure_telegram_account(connection: sqlite3.Connection, external_account_id: str | None) -> int:
        """Return the legacy Bot row or the proven external Telegram row."""
        if external_account_id is None:
            return SourceStore._ensure_bot_account(connection)
        row = connection.execute(
            "SELECT kind, label FROM external_accounts WHERE account_id = ? AND deleted_at IS NULL",
            (external_account_id,),
        ).fetchone()
        if row is None or row[0] not in {"TG_BOT", "TG_USER"}:
            raise ValueError("unknown Telegram account")
        connection.execute(
            "INSERT OR IGNORE INTO telegram_accounts(account_type, display_name, session_path, external_account_id) "
            "VALUES (?, ?, ?, ?)",
            ("BOT" if row[0] == "TG_BOT" else "USER", row[1],
             f"account://{external_account_id}", external_account_id),
        )
        return int(connection.execute(
            "SELECT id FROM telegram_accounts WHERE external_account_id = ?",
            (external_account_id,),
        ).fetchone()[0])

    @staticmethod
    def _parse_tag_list(value) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, str):
            items = [
                item
                for item in value.replace("\n", ",").split(",")
            ]
        elif isinstance(value, list):
            items = [str(item) for item in value]
        else:
            raise ValueError("tag list must be string or list")
        cleaned: list[str] = []
        for item in items:
            token = item.strip().lower()
            if token:
                cleaned.append(token)
        return tuple(cleaned)

    @staticmethod
    def _source_from_row(row: sqlite3.Row | tuple) -> TelegramSourceConfig:
        enabled = bool(row[4])
        try:
            rules = json.loads(row[5])
            if not isinstance(rules, dict):
                raise ValueError("source rules must be an object")
            raw_formats = rules.get("allowed_archive_formats", [])
            if not isinstance(raw_formats, list) or any(
                value not in {"zip", "rar", "7z", "cbz"}
                for value in raw_formats
            ):
                raise ValueError("invalid archive formats")
            max_attachment_size_mb = int(
                rules.get("max_attachment_size_mb", 0)
            )
            if max_attachment_size_mb < 0:
                raise ValueError("invalid attachment size")
            required_tags = SourceStore._parse_tag_list(
                rules.get("required_tags")
            )
            forbidden_tags = SourceStore._parse_tag_list(
                rules.get("forbidden_tags")
            )
            allowed_languages = SourceStore._parse_tag_list(
                rules.get("allowed_languages")
            )
            allowed_categories = SourceStore._parse_tag_list(
                rules.get("allowed_categories")
            )
            min_rating_raw = rules.get("min_rating")
            if min_rating_raw in (None, ""):
                min_rating: float | None = None
            else:
                try:
                    min_rating = float(min_rating_raw)
                except (TypeError, ValueError):
                    raise ValueError(
                        "invalid min_rating"
                    ) from None
        except (TypeError, ValueError, json.JSONDecodeError):
            enabled = False
            raw_formats = []
            max_attachment_size_mb = 0
            required_tags = ()
            forbidden_tags = ()
            allowed_languages = ()
            allowed_categories = ()
            min_rating = None
        return TelegramSourceConfig(
            source_id=int(row[0]),
            source_type=str(row[1]),
            chat_id=int(row[2]),
            display_name=str(row[3]),
            enabled=enabled,
            allowed_archive_formats=tuple(
                str(value).lower() for value in raw_formats
            ),
            max_attachment_size_mb=max_attachment_size_mb,
            required_tags=required_tags,
            forbidden_tags=forbidden_tags,
            allowed_languages=allowed_languages,
            allowed_categories=allowed_categories,
            min_rating=min_rating,
            account_id=row[6] if len(row) > 6 else None,
            account_label=row[7] if len(row) > 7 else None,
            account_kind=row[8] if len(row) > 8 else None,
            revision=int(row[9]) if len(row) > 9 else 1,
        )

    async def configure_telegram_source(
        self,
        *,
        source_type: str,
        chat_id: int,
        display_name: str,
        enabled: bool,
        allowed_archive_formats: tuple[str, ...],
        max_attachment_size_mb: int,
        required_tags: tuple[str, ...] = (),
        forbidden_tags: tuple[str, ...] = (),
        allowed_languages: tuple[str, ...] = (),
        allowed_categories: tuple[str, ...] = (),
        min_rating: float | None = None,
        account_id: str | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._configure_telegram_source_sync,
            source_type,
            chat_id,
            display_name,
            enabled,
            allowed_archive_formats,
            max_attachment_size_mb,
            required_tags,
            forbidden_tags,
            allowed_languages,
            allowed_categories,
            min_rating,
            account_id,
        )

    def _configure_telegram_source_sync(
        self,
        source_type: str,
        chat_id: int,
        display_name: str,
        enabled: bool,
        allowed_archive_formats: tuple[str, ...],
        max_attachment_size_mb: int,
        required_tags: tuple[str, ...] = (),
        forbidden_tags: tuple[str, ...] = (),
        allowed_languages: tuple[str, ...] = (),
        allowed_categories: tuple[str, ...] = (),
        min_rating: float | None = None,
        account_id: str | None = None,
    ) -> None:
        rules_payload = {
            "allowed_archive_formats": list(allowed_archive_formats),
            "max_attachment_size_mb": max_attachment_size_mb,
            "required_tags": list(required_tags),
            "forbidden_tags": list(forbidden_tags),
            "allowed_languages": list(allowed_languages),
            "allowed_categories": list(allowed_categories),
            "min_rating": min_rating,
        }
        rules_json = json.dumps(rules_payload, separators=(",", ":"))
        with self.connection() as connection:
            telegram_account_id = self._ensure_telegram_account(connection, account_id)
            connection.execute(
                "INSERT INTO telegram_sources "
                "(account_id, source_type, chat_id, display_name, enabled, "
                " rules_json, dismissed) "
                "VALUES (?, ?, ?, ?, ?, ?, 0) ON CONFLICT(account_id, chat_id) "
                "DO UPDATE SET source_type = excluded.source_type, "
                "display_name = excluded.display_name, enabled = excluded.enabled, "
                "rules_json = excluded.rules_json, dismissed = 0",
                (
                    telegram_account_id,
                    source_type,
                    chat_id,
                    display_name,
                    int(enabled),
                    rules_json,
                ),
            )

    async def add_telegram_sources_bulk(
        self, entries: list[dict], external_account_id: str | None = None
    ) -> int:
        """Create many sources at once, disabled, without disturbing existing ones.

        The batch half of 添加来源. `ON CONFLICT DO NOTHING` rather than an
        upsert: the picker hands back chats the operator may already have
        configured, and re-adding one must not silently replace rules it already
        carries. Existing rows keep theirs; only genuinely new chats are created.
        A chat that was 删除 earlier is the one exception -- re-selecting it in
        the picker is the same intent as saving it alone, so its tombstone is
        lifted while its rules stay untouched.
        """
        return await asyncio.to_thread(self._add_telegram_sources_bulk_sync, entries, external_account_id)

    def _add_telegram_sources_bulk_sync(self, entries: list[dict], external_account_id: str | None = None) -> int:
        if not entries:
            return 0
        with self.connection() as connection:
            account_id = self._ensure_telegram_account(connection, external_account_id)
            before = connection.total_changes
            connection.executemany(
                "INSERT INTO telegram_sources "
                "(account_id, source_type, chat_id, display_name, enabled, "
                " rules_json, dismissed) "
                "VALUES (?, ?, ?, ?, 0, '{}', 0) "
                "ON CONFLICT(account_id, chat_id) DO NOTHING",
                [
                    (
                        account_id,
                        str(entry["source_type"]),
                        int(entry["chat_id"]),
                        str(entry["display_name"]),
                    )
                    for entry in entries
                ],
            )
            created = connection.total_changes - before
            # Counted before the revive so a re-added tombstone is not reported
            # as a new source; only rows the operator cannot already see move.
            connection.executemany(
                "UPDATE telegram_sources SET dismissed = 0 "
                "WHERE account_id = ? AND chat_id = ? AND dismissed = 1",
                [(account_id, int(entry["chat_id"])) for entry in entries],
            )
            return created

    async def update_telegram_sources_bulk(
        self,
        source_ids: list[int],
        *,
        enabled: bool | None = None,
        rules: dict | None = None,
    ) -> int:
        """Apply one change to a selection of sources.

        `enabled` and `rules` are independent; a caller passing neither is a
        programming error, so the caller's own 400 guard stays in the route.
        """
        return await asyncio.to_thread(
            self._update_telegram_sources_bulk_sync,
            [int(value) for value in source_ids],
            enabled,
            rules,
        )

    def _update_telegram_sources_bulk_sync(
        self,
        source_ids: list[int],
        enabled: bool | None,
        rules: dict | None,
    ) -> int:
        if not source_ids:
            return 0
        assignments: list[str] = []
        params: list[object] = []
        if enabled is not None:
            assignments.append("enabled = ?")
            params.append(1 if enabled else 0)
        if rules is not None:
            assignments.append("rules_json = ?")
            params.append(json.dumps(rules, separators=(",", ":")))
        if not assignments:
            return 0
        assignments.append("dismissed = 0")
        placeholders = ", ".join("?" for _ in source_ids)
        with self.connection() as connection:
            cursor = connection.execute(
                f"UPDATE telegram_sources SET {', '.join(assignments)} "
                f"WHERE id IN ({placeholders})",
                (*params, *source_ids),
            )
            return int(cursor.rowcount or 0)

    async def dismiss_telegram_sources(self, source_ids: list[int]) -> int:
        """Tombstone a selection of sources so discovery cannot revive them.

        Not a DELETE: `discover_telegram_source` inserts a row for every chat a
        message arrives from, so a deleted row would come back on the next
        message. A tombstone clears the whitelist state (disabled, no rules) and
        is hidden from the settings list, while giving the operator a real way
        back: saving the chat again un-dismisses it.
        """
        return await asyncio.to_thread(
            self._dismiss_telegram_sources_sync,
            [int(value) for value in source_ids],
        )

    def _dismiss_telegram_sources_sync(self, source_ids: list[int]) -> int:
        if not source_ids:
            return 0
        placeholders = ", ".join("?" for _ in source_ids)
        with self.connection() as connection:
            cursor = connection.execute(
                f"UPDATE telegram_sources SET dismissed = 1, enabled = 0, "
                f"rules_json = '{{}}' WHERE id IN ({placeholders})",
                tuple(source_ids),
            )
            return int(cursor.rowcount or 0)

    async def list_telegram_sources(self) -> list[TelegramSourceConfig]:
        return await asyncio.to_thread(self._list_telegram_sources_sync)

    def _list_telegram_sources_sync(self) -> list[TelegramSourceConfig]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT ts.id, ts.source_type, ts.chat_id, ts.display_name, "
                "ts.enabled, ts.rules_json, ta.external_account_id, ea.label, ea.kind, ts.revision "
                "FROM telegram_sources ts "
                "JOIN telegram_accounts ta ON ta.id = ts.account_id "
                "LEFT JOIN external_accounts ea ON ea.account_id = ta.external_account_id "
                "WHERE ts.dismissed = 0 AND ts.legacy_retired = 0 "
                "ORDER BY ts.enabled DESC, ts.id DESC"
            ).fetchall()
        return [self._source_from_row(row) for row in rows]

    async def telegram_ingest_targets(self, external_account_id: str | None = None) -> list[dict]:
        """The enabled sources the MTProto ingester should read, with cursors.

        One row per source, each carrying the id to resume after: the greater of
        the stored cursor and the newest message already in `source_messages`.
        The second half matters when both ingest paths run -- the bot may have
        ingested messages the user account never listed, and a cursor that
        ignored them would make the account re-read, and then discard, every one
        of them on each poll.

        `0` means 「nothing has ever been ingested from this chat」, which the
        caller resolves by seeding the cursor at the newest message rather than
        walking the archive.
        """
        return await asyncio.to_thread(self._telegram_ingest_targets_sync, external_account_id)

    def _telegram_ingest_targets_sync(self, external_account_id: str | None = None) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT ts.chat_id, ts.display_name, ta.external_account_id, "
                "MAX(COALESCE(ts.last_message_id, 0), "
                "    COALESCE((SELECT MAX(sm.message_id) FROM source_messages sm "
                "              WHERE sm.account_id = ts.account_id "
                "              AND sm.chat_id = ts.chat_id), 0)) "
                "FROM telegram_sources ts "
                "JOIN telegram_accounts ta ON ta.id = ts.account_id "
                "WHERE ((? IS NULL AND ta.session_path = 'bot-api://configured') OR ta.external_account_id = ?) "
                "AND ts.enabled = 1 AND ts.legacy_retired = 0 "
                "ORDER BY ts.id",
                (external_account_id, external_account_id),
            ).fetchall()
        return [
            {
                "chat_id": int(row[0]),
                "display_name": str(row[1]),
                "account_id": row[2],
                "cursor": int(row[3] or 0),
            }
            for row in rows
        ]

    async def set_source_cursor(self, chat_id: int, message_id: int, external_account_id: str | None = None) -> None:
        """Remember how far the MTProto ingester has read one chat.

        Used to seed a new subscription at its latest message. Received batches
        advance the cursor atomically with TelegramUserInbox.save_batch.
        """
        await run_sync(
            self._set_source_cursor_sync, chat_id, message_id, external_account_id
        )

    def _set_source_cursor_sync(self, chat_id: int, message_id: int, external_account_id: str | None = None) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE telegram_sources "
                "SET last_message_id = MAX(COALESCE(last_message_id, 0), ?) "
                "WHERE chat_id = ? AND COALESCE(last_message_id, 0) < ? AND account_id = ?",
                (int(message_id), int(chat_id), int(message_id),
                 self._ensure_telegram_account(connection, external_account_id)),
            )

    async def discover_telegram_source(
        self, message: ParsedSourceMessage
    ) -> TelegramSourceConfig:
        return await asyncio.to_thread(self._discover_telegram_source_sync, message)

    def _discover_telegram_source_sync(
        self, message: ParsedSourceMessage
    ) -> TelegramSourceConfig:
        with self.connection() as connection:
            account_id = self._ensure_telegram_account(connection, message.account_id)
            connection.execute(
                "INSERT INTO telegram_sources "
                "(account_id, source_type, chat_id, display_name, enabled) "
                "VALUES (?, ?, ?, ?, 0) ON CONFLICT(account_id, chat_id) "
                "DO NOTHING",
                (
                    account_id,
                    "CHANNEL" if message.chat_id < 0 else "PRIVATE_CHAT",
                    message.chat_id,
                    message.chat_title,
                ),
            )
            row = connection.execute(
                "SELECT id, source_type, chat_id, display_name, enabled, rules_json "
                "FROM telegram_sources WHERE account_id = ? AND chat_id = ?",
                (account_id, message.chat_id),
            ).fetchone()
        return self._source_from_row(row)

    async def save_telegram_updates(self, updates: list[dict]) -> int:
        return await run_sync(self._save_telegram_updates_sync, updates)

    @staticmethod
    def _telegram_update_scope() -> tuple[str, str | None]:
        from app.connections.runtime import current_account_context
        context = current_account_context.get()
        if context is not None and context.kind == "TG_BOT":
            return context.account_id, context.account_id
        return "legacy", None

    def _save_telegram_updates_sync(self, updates: list[dict]) -> int:
        scope, external_account_id = self._telegram_update_scope()
        with self.connection() as connection:
            changes_before = connection.total_changes
            connection.executemany(
                "INSERT OR IGNORE INTO telegram_bot_updates "
                "(account_scope, external_account_id, update_id, payload_json) VALUES (?, ?, ?, ?)",
                [
                    (
                        scope, external_account_id,
                        int(update["update_id"]),
                        json.dumps(update, ensure_ascii=False, separators=(",", ":")),
                    )
                    for update in updates
                ],
            )
            return connection.total_changes - changes_before

    async def latest_telegram_update_id(self) -> int | None:
        return await asyncio.to_thread(self._latest_telegram_update_id_sync)

    def _latest_telegram_update_id_sync(self) -> int | None:
        with self.connection() as connection:
            value = connection.execute(
                "SELECT MAX(update_id) FROM telegram_bot_updates WHERE account_scope = ?",
                (self._telegram_update_scope()[0],),
            ).fetchone()[0]
        return int(value) if value is not None else None

    async def pending_telegram_updates(
        self, *, limit: int
    ) -> list[tuple[int, dict]]:
        return await asyncio.to_thread(self._pending_telegram_updates_sync, limit)

    def _pending_telegram_updates_sync(self, limit: int) -> list[tuple[int, dict]]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT update_id, payload_json FROM telegram_bot_updates "
                "WHERE processed_at IS NULL AND account_scope = ? "
                "ORDER BY ROW_NUMBER() OVER (PARTITION BY COALESCE("
                "json_extract(payload_json, '$.channel_post.chat.id'), json_extract(payload_json, '$.message.chat.id'), "
                "json_extract(payload_json, '$.edited_channel_post.chat.id'), json_extract(payload_json, '$.edited_message.chat.id')) "
                "ORDER BY update_id), update_id LIMIT ?",
                (self._telegram_update_scope()[0], limit),
            ).fetchall()
        return [(int(row[0]), json.loads(row[1])) for row in rows]

    async def mark_telegram_update_result(
        self, update_id: int, result: str, reason: str
    ) -> None:
        await asyncio.to_thread(
            self._mark_telegram_update_result_sync,
            update_id,
            result,
            reason,
        )

    def _mark_telegram_update_result_sync(
        self, update_id: int, result: str, reason: str
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE telegram_bot_updates SET processed_at = CURRENT_TIMESTAMP, "
                "processing_result = ?, processing_reason = ? "
                "WHERE update_id = ? AND account_scope = ?",
                (result, reason, update_id, self._telegram_update_scope()[0]),
            )
