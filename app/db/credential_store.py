"""Administrator, browser sessions, API credentials and archive passwords. (R119).

Secrets are stored as ciphertext or as hashes; nothing here returns a
plaintext it was not handed.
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
from app.db.sql import _DOWNLOADED_SELECT, _TITLE_LANGUAGE_SQL, _TITLE_SUBQUERY
from app.db.rows import (
    _api_credential_from_row,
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




class CredentialStore:
    """Administrator, browser sessions, API credentials and archive passwords."""

    @staticmethod
    def _administrator(connection) -> AdminAuth | None:
        row = connection.execute(
            "SELECT id, username, password_hash, password_changed, revision, "
            "auth_epoch FROM admin_users"
        ).fetchone()
        return AdminAuth(row[0], row[1], row[2], bool(row[3]), row[4], row[5]) if row else None

    async def get_administrator(self) -> AdminAuth | None:
        return await asyncio.to_thread(self._get_administrator_sync)

    def _get_administrator_sync(self):
        with self.connection() as connection:
            return self._administrator(connection)

    async def update_administrator(
        self, admin: AdminAuth, *, username: str | None = None,
        password_hash: str | None = None,
        actor_session_id: str | None = None, actor_credential_id: int | None = None,
        renew_session_id: str | None = None,
    ) -> AdminAuth:
        return await asyncio.to_thread(
            self._update_administrator_sync, admin, username, password_hash,
            actor_session_id, actor_credential_id, renew_session_id,
        )

    def _update_administrator_sync(
        self, admin, username, password_hash, actor_session_id, actor_credential_id, renew_session_id,
    ):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._administrator(connection)
            if current is None or current.id != admin.id or current.revision != admin.revision:
                raise AuthError("REVISION_CONFLICT", "管理员配置已更新，请核对后重新提交")
            now = int(time.time())
            if actor_session_id is not None:
                active = connection.execute(
                    "SELECT 1 FROM browser_sessions WHERE session_id = ? AND admin_id = ? "
                    "AND auth_epoch = ? AND revoked_at IS NULL AND expires_at > ?",
                    (actor_session_id, current.id, current.auth_epoch, now),
                ).fetchone()
                if active is None:
                    raise AuthError("AUTH_TOKEN_REVOKED", "会话已结束，请重新登录")
            if actor_credential_id is not None:
                active = connection.execute(
                    "SELECT 1 FROM api_credentials WHERE id = ? AND revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > ?) "
                    "AND (kind = 'api_key' OR (kind = 'access' AND auth_epoch = ?))",
                    (actor_credential_id, now, current.auth_epoch),
                ).fetchone()
                if active is None:
                    raise AuthError("AUTH_TOKEN_REVOKED", "凭据已被撤销，请重新登录")
            name = username if username is not None else current.username
            if name == current.username and password_hash is None:
                return current
            connection.execute(
                "UPDATE admin_users SET username = ?, password_hash = ?, "
                "password_changed = ?, revision = revision + 1, "
                "auth_epoch = auth_epoch + ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (name, password_hash or current.password_hash,
                 int(current.password_changed or password_hash is not None),
                 int(password_hash is not None), current.id),
            )
            if password_hash is not None:
                connection.execute(
                    "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                    "WHERE kind IN ('access', 'refresh') AND revoked_at IS NULL"
                )
                connection.execute(
                    "UPDATE browser_sessions SET revoked_at = CURRENT_TIMESTAMP "
                    "WHERE revoked_at IS NULL"
                )
                if renew_session_id is not None:
                    connection.execute(
                        "INSERT INTO browser_sessions (session_id, admin_id, auth_epoch, expires_at) "
                        "VALUES (?, ?, ?, ?)",
                        (renew_session_id, current.id, current.auth_epoch + 1, now + 14 * 86400),
                    )
            return self._administrator(connection)

    async def create_browser_session(self, admin: AdminAuth) -> str:
        return await asyncio.to_thread(self._create_browser_session_sync, admin)

    def _create_browser_session_sync(self, admin):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._administrator(connection)
            if current is None or current.id != admin.id or current.revision != admin.revision:
                raise AuthError("REVISION_CONFLICT", "认证已更新，请重新登录")
            now = int(time.time())
            connection.execute("DELETE FROM browser_sessions WHERE expires_at <= ?", (now,))
            session_id = secrets.token_urlsafe(32)
            connection.execute(
                "INSERT INTO browser_sessions (session_id, admin_id, auth_epoch, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (session_id, admin.id, admin.auth_epoch, now + 14 * 86400),
            )
            return session_id

    async def browser_session_admin(self, session_id: str) -> AdminAuth | None:
        return await asyncio.to_thread(self._browser_session_admin_sync, session_id)

    def _browser_session_admin_sync(self, session_id):
        with self.connection() as connection:
            admin = self._administrator(connection)
            if admin is None:
                return None
            row = connection.execute(
                "SELECT 1 FROM browser_sessions WHERE session_id = ? AND admin_id = ? "
                "AND auth_epoch = ? AND expires_at > ? AND revoked_at IS NULL",
                (session_id, admin.id, admin.auth_epoch, int(time.time())),
            ).fetchone()
            return admin if row else None

    async def revoke_browser_session(self, session_id: str) -> None:
        await asyncio.to_thread(self._revoke_browser_session_sync, session_id)

    def _revoke_browser_session_sync(self, session_id):
        with self.connection() as connection:
            connection.execute(
                "UPDATE browser_sessions SET revoked_at = CURRENT_TIMESTAMP WHERE session_id = ?",
                (session_id,),
            )

    async def issue_credential_pair(
        self, admin: AdminAuth, *, refresh: tuple, access: tuple, label: str,
        family_id: str, access_ttl: int, refresh_ttl: int,
        previous: ApiCredential | None = None,
    ) -> None:
        """Commit both hashes and optional refresh consumption as one transaction.

        Login checks the verified administrator revision. Rotation checks the
        credential epoch and consumes one still-valid refresh exactly once.
        """
        await asyncio.to_thread(
            self._issue_credential_pair_sync, admin, refresh, access, label,
            family_id, access_ttl, refresh_ttl, previous,
        )

    def _issue_credential_pair_sync(
        self, admin, refresh, access, label, family_id, access_ttl, refresh_ttl, previous,
    ):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._administrator(connection)
            if current is None or current.id != admin.id or current.auth_epoch != admin.auth_epoch:
                raise AuthError("AUTH_TOKEN_REVOKED", "认证已更新，请重新登录")
            if previous is None and current.revision != admin.revision:
                raise AuthError("REVISION_CONFLICT", "认证已更新，请重新登录")
            if not current.password_changed:
                raise AuthError("PASSWORD_CHANGE_REQUIRED", "请先修改初始密码")
            now = int(time.time())
            if previous is not None:
                cursor = connection.execute(
                    "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND kind = 'refresh' AND secret_hash = ? "
                    "AND family_id = ? AND auth_epoch = ? AND revoked_at IS NULL "
                    "AND expires_at > ?",
                    (previous.id, previous.secret_hash, family_id, current.auth_epoch, now),
                )
                if cursor.rowcount != 1:
                    raise AuthError("AUTH_TOKEN_REVOKED", "刷新凭据已失效，请重新登录")
            cursor = connection.execute(
                "INSERT INTO api_credentials (kind, label, public_id, secret_hash, "
                "family_id, expires_at, rotated_from, auth_epoch) "
                "VALUES ('refresh', ?, ?, ?, ?, ?, ?, ?)",
                (label, *refresh, family_id, now + refresh_ttl,
                 previous.id if previous else None, current.auth_epoch),
            )
            connection.execute(
                "INSERT INTO api_credentials (kind, label, public_id, secret_hash, "
                "family_id, expires_at, rotated_from, auth_epoch) "
                "VALUES ('access', ?, ?, ?, ?, ?, ?, ?)",
                (label, *access, family_id, now + access_ttl, cursor.lastrowid, current.auth_epoch),
            )

    async def get_admin_auth(self, username: str) -> tuple[str, bool] | None:
        return await asyncio.to_thread(self._get_admin_auth_sync, username)

    def _get_admin_auth_sync(self, username: str) -> tuple[str, bool] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT password_hash, password_changed "
                "FROM admin_users WHERE username = ?",
                (username,),
            ).fetchone()
        if row is None:
            return None
        return row[0], bool(row[1])

    async def set_bootstrap_admin(self, username: str, password_hash: str) -> None:
        await asyncio.to_thread(
            self._set_bootstrap_admin_sync, username, password_hash
        )

    def _set_bootstrap_admin_sync(self, username: str, password_hash: str) -> None:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            admin = self._administrator(connection)
            if admin is None:
                connection.execute(
                    "INSERT INTO admin_users (username, password_hash) VALUES (?, ?)",
                    (username, password_hash),
                )
            elif not admin.password_changed:
                connection.execute(
                    "UPDATE admin_users SET password_hash = ?, revision = revision + 1, "
                    "auth_epoch = auth_epoch + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (password_hash, admin.id),
                )

    async def change_admin_password(
        self, username: str, password_hash: str
    ) -> None:
        admin = await self.get_administrator()
        if admin is None or admin.username != username:
            raise LookupError("Administrator account does not exist")
        await self.update_administrator(admin, password_hash=password_hash)

    # --- Mobile / API credentials (migration 023) -------------------------
    #
    # One table serves both families; see `app/credentials.py` for the wire
    # format and the reasoning. Only hashes are stored -- these methods never
    # see a plaintext secret on the way out.

    async def create_api_credential(
        self,
        *,
        kind: str,
        label: str,
        public_id: str,
        secret_hash: str,
        family_id: str = "",
        expires_at: int | None = None,
        rotated_from: int | None = None,
    ) -> int:
        """Insert one credential and return its row id."""
        return await asyncio.to_thread(
            self._create_api_credential_sync,
            kind,
            label,
            public_id,
            secret_hash,
            family_id,
            expires_at,
            rotated_from,
        )

    def _create_api_credential_sync(
        self,
        kind: str,
        label: str,
        public_id: str,
        secret_hash: str,
        family_id: str,
        expires_at: int | None,
        rotated_from: int | None,
    ) -> int:
        with self.connection() as connection:
            admin = self._administrator(connection)
            cursor = connection.execute(
                "INSERT INTO api_credentials "
                "(kind, label, public_id, secret_hash, family_id, expires_at, "
                "rotated_from, auth_epoch) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    label,
                    public_id,
                    secret_hash,
                    family_id,
                    expires_at,
                    rotated_from,
                    admin.auth_epoch if kind != "api_key" and admin is not None else 0,
                ),
            )
            return int(cursor.lastrowid)

    async def get_api_credential(self, public_id: str) -> ApiCredential | None:
        return await asyncio.to_thread(self._get_api_credential_sync, public_id)

    def _get_api_credential_sync(self, public_id: str) -> ApiCredential | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT id, kind, label, public_id, secret_hash, family_id, "
                "created_at, last_used_at, expires_at, revoked_at, rotated_from, auth_epoch "
                "FROM api_credentials WHERE public_id = ?",
                (public_id,),
            ).fetchone()
        return _api_credential_from_row(row) if row is not None else None

    async def active_api_key(self) -> ApiCredential | None:
        """The one valid API key, or None when the operator has not minted one."""
        return await asyncio.to_thread(self._active_api_key_sync)

    def _active_api_key_sync(self) -> ApiCredential | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT id, kind, label, public_id, secret_hash, family_id, "
                "created_at, last_used_at, expires_at, revoked_at, rotated_from, auth_epoch "
                "FROM api_credentials "
                "WHERE kind = 'api_key' AND revoked_at IS NULL "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return _api_credential_from_row(row) if row is not None else None

    async def touch_api_credential(self, credential_id: int) -> None:
        """Record use. Callers throttle this; it is a write on every call."""
        await asyncio.to_thread(self._touch_api_credential_sync, credential_id)

    def _touch_api_credential_sync(self, credential_id: int) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE api_credentials SET last_used_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (credential_id,),
            )

    async def revoke_api_credential(self, credential_id: int) -> None:
        await asyncio.to_thread(self._revoke_api_credential_sync, credential_id)

    def _revoke_api_credential_sync(self, credential_id: int) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND revoked_at IS NULL",
                (credential_id,),
            )

    async def revoke_credential_family(self, family_id: str) -> int:
        """Revoke every access/refresh row sharing a login family."""
        return await asyncio.to_thread(
            self._revoke_credential_family_sync, family_id
        )

    def _revoke_credential_family_sync(self, family_id: str) -> int:
        if not family_id:
            return 0
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE family_id = ? AND revoked_at IS NULL",
                (family_id,),
            )
            return int(cursor.rowcount)

    async def revoke_password_credentials(self) -> int:
        """Revoke every password-derived token (used on a password change).

        The API key is deliberately excluded: it is an independent long-lived
        credential, and the operator asked that changing the password not
        invalidate it.
        """
        return await asyncio.to_thread(self._revoke_password_credentials_sync)

    def _revoke_password_credentials_sync(self) -> int:
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE kind IN ('access', 'refresh') AND revoked_at IS NULL"
            )
            return int(cursor.rowcount)

    async def replace_api_key(
        self, *, label: str, public_id: str, secret_hash: str
    ) -> None:
        """Revoke the current key and insert its replacement, atomically.

        One transaction rather than revoke-then-insert: the partial unique index
        permits a single valid key, so a double-submitted form that interleaved
        the two calls would make the second insert fail the constraint. Doing
        both here means concurrent mints serialise on the write lock instead.
        """
        await asyncio.to_thread(
            self._replace_api_key_sync, label, public_id, secret_hash
        )

    def _replace_api_key_sync(
        self, label: str, public_id: str, secret_hash: str, *, connection=None
    ) -> None:
        with self.connection() if connection is None else nullcontext(connection) as connection:
            connection.execute(
                "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE kind = 'api_key' AND revoked_at IS NULL"
            )
            connection.execute(
                "INSERT INTO api_credentials "
                "(kind, label, public_id, secret_hash) "
                "VALUES ('api_key', ?, ?, ?)",
                (label, public_id, secret_hash),
            )

    async def revoke_active_api_key(self) -> int:
        """Revoke the current key; returns how many rows changed (0 or 1)."""
        return await asyncio.to_thread(self._revoke_active_api_key_sync)

    def _revoke_active_api_key_sync(self, *, connection=None) -> int:
        with self.connection() if connection is None else nullcontext(connection) as connection:
            cursor = connection.execute(
                "UPDATE api_credentials SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE kind = 'api_key' AND revoked_at IS NULL"
            )
            return int(cursor.rowcount)

    async def list_archive_passwords(
        self, *, enabled_only: bool = False
    ) -> tuple[ArchivePasswordEntry, ...]:
        return await asyncio.to_thread(
            self._list_archive_passwords_sync, enabled_only
        )

    def _list_archive_passwords_sync(
        self, enabled_only: bool
    ) -> tuple[ArchivePasswordEntry, ...]:
        where_sql = "WHERE enabled = 1 " if enabled_only else ""
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT id, name, priority, enabled, last_success_at, created_at, password_uuid, revision "
                "FROM archive_passwords "
                + where_sql
                + "ORDER BY last_success_at IS NULL, last_success_at DESC, "
                "priority, id"
            ).fetchall()
        return tuple(
            ArchivePasswordEntry(
                password_id=int(row[0]),
                name=str(row[1]),
                priority=int(row[2]),
                enabled=bool(row[3]),
                last_success_at=str(row[4]) if row[4] is not None else None,
                created_at=str(row[5]),
                password_uuid=str(row[6]),
                revision=int(row[7]),
            )
            for row in rows
        )

    async def list_archive_password_secrets(self) -> tuple[tuple[int, str, str, int], ...]:
        """Read ciphertext and its configuration identity in the same snapshot."""
        return await asyncio.to_thread(self._list_archive_password_secrets_sync)

    def _list_archive_password_secrets_sync(self) -> tuple[tuple[int, str, str, int], ...]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT id, secret_json, password_uuid, revision FROM archive_passwords "
                "WHERE enabled = 1 "
                "ORDER BY last_success_at IS NULL, last_success_at DESC, "
                "priority, id"
            ).fetchall()
        return tuple((int(row[0]), str(row[1]), str(row[2]), int(row[3])) for row in rows)

    async def save_archive_password(
        self, *, name: str, secret_json: str, priority: int, enabled: bool
    ) -> int:
        return await asyncio.to_thread(
            self._save_archive_password_sync, name, secret_json, priority, enabled
        )

    def _save_archive_password_sync(
        self, name: str, secret_json: str, priority: int, enabled: bool, *, connection=None
    ) -> int:
        with self.connection() if connection is None else nullcontext(connection) as connection:
            connection.execute(
                "INSERT INTO archive_passwords "
                "(name, secret_json, priority, enabled) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET secret_json = excluded.secret_json, "
                "priority = excluded.priority, enabled = excluded.enabled, "
                "updated_at = CURRENT_TIMESTAMP",
                (name, secret_json, int(priority), int(enabled)),
            )
            row = connection.execute(
                "SELECT id FROM archive_passwords WHERE name = ?", (name,),
            ).fetchone()
            if row:
                return int(row[0])
        raise LookupError(f"Archive password {name!r} could not be saved")

    async def delete_archive_password(self, password_id: int) -> None:
        await asyncio.to_thread(self._delete_archive_password_sync, password_id)

    def _delete_archive_password_sync(self, password_id: int, *, connection=None) -> None:
        with self.connection() if connection is None else nullcontext(connection) as connection:
            connection.execute(
                "DELETE FROM archive_passwords WHERE id = ?", (password_id,)
            )

    async def mark_archive_password_success(self, password_id: int, *, password_uuid: str, expected_revision: int) -> None:
        await asyncio.to_thread(
            self._mark_archive_password_success_sync, password_id, password_uuid, expected_revision
        )

    def _mark_archive_password_success_sync(self, password_id: int, password_uuid: str, expected_revision: int) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE archive_passwords SET last_success_at = CURRENT_TIMESTAMP, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND password_uuid = ? AND revision = ? AND enabled = 1",
                (password_id, password_uuid, expected_revision),
            )
