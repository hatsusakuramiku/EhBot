"""The AI catalogue's own store: providers, keys, models and chains (R116).

Split out of `Database`, which had grown past 4 900 lines. These methods cover
one area of the schema and nothing else, so they move as a unit; the mixin is
mixed into `Database`, so every call site keeps working unchanged.

The rest of `Database` still holds works, candidates, review, queue, settings and
archived files. One area at a time: moving five domains at once would make the
diff unreviewable and the failure modes indistinguishable.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import nullcontext

from app.ai.errors import AiError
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


class AiCatalogueStore:
    """AI provider/key/model/chain persistence, mixed into `Database`."""

    async def list_ai_providers(
        self, *, enabled_only: bool = False
    ) -> tuple[AiProvider, ...]:
        return await asyncio.to_thread(self._list_ai_providers_sync, enabled_only)

    def _list_ai_providers_sync(
        self, enabled_only: bool
    ) -> tuple[AiProvider, ...]:
        where_sql = "WHERE enabled = 1 " if enabled_only else ""
        with self.connection() as connection:
            rows = connection.execute(
                f"SELECT {_AI_PROVIDER_COLUMNS} FROM ai_providers "
                + where_sql
                + "ORDER BY name, id"
            ).fetchall()
        return tuple(_ai_provider_from_row(row) for row in rows)

    async def get_ai_provider(self, provider_id: int) -> AiProvider | None:
        return await asyncio.to_thread(self._get_ai_provider_sync, provider_id)

    def _get_ai_provider_sync(self, provider_id: int) -> AiProvider | None:
        with self.connection() as connection:
            row = connection.execute(
                f"SELECT {_AI_PROVIDER_COLUMNS} FROM ai_providers WHERE id = ?",
                (provider_id,),
            ).fetchone()
        return _ai_provider_from_row(row) if row is not None else None

    async def save_ai_provider(
        self,
        *,
        provider_id: int | None,
        name: str,
        code: str,
        base_url: str,
        timeout_seconds: int,
        max_retries: int,
        enabled: bool,
        custom_headers: dict[str, object] | None = None,
        default_params: AiRequestParams | None = None,
    ) -> AiProvider:
        return await asyncio.to_thread(
            self._save_ai_provider_sync,
            provider_id,
            name,
            code,
            base_url,
            timeout_seconds,
            max_retries,
            enabled,
            json.dumps(custom_headers or {}, ensure_ascii=False),
            json.dumps(_params_document(default_params), ensure_ascii=False),
        )

    def _save_ai_provider_sync(
        self,
        provider_id: int | None,
        name: str,
        code: str,
        base_url: str,
        timeout_seconds: int,
        max_retries: int,
        enabled: bool,
        custom_headers: str,
        default_params: str,
        *, connection: sqlite3.Connection | None = None,
    ) -> AiProvider:
        """Insert or update one provider, keyed by id when there is one.

        A duplicate *name* is a `LookupError` rather than a second row: two
        providers an operator cannot tell apart in a dropdown is a
        configuration bug, not a feature.
        """
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            try:
                if provider_id is None:
                    cursor = connection.execute(
                        "INSERT INTO ai_providers (name, code, base_url, "
                        "timeout_seconds, max_retries, enabled, "
                        "custom_headers, default_params) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            name,
                            code,
                            base_url,
                            timeout_seconds,
                            max_retries,
                            1 if enabled else 0,
                            custom_headers,
                            default_params,
                        ),
                    )
                    provider_id = int(cursor.lastrowid)
                else:
                    cursor = connection.execute(
                        "UPDATE ai_providers SET name = ?, code = ?, "
                        "base_url = ?, timeout_seconds = ?, max_retries = ?, "
                        "enabled = ?, custom_headers = ?, default_params = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (
                            name,
                            code,
                            base_url,
                            timeout_seconds,
                            max_retries,
                            1 if enabled else 0,
                            custom_headers,
                            default_params,
                            provider_id,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise LookupError(
                            f"AI provider {provider_id} does not exist"
                        )
            except sqlite3.IntegrityError as exc:
                raise LookupError(f"AI provider name {name!r} is taken") from exc
            row = connection.execute(
                f"SELECT {_AI_PROVIDER_COLUMNS} FROM ai_providers WHERE id = ?",
                (provider_id,),
            ).fetchone()
        return _ai_provider_from_row(row)

    async def delete_ai_provider(self, provider_id: int) -> None:
        await asyncio.to_thread(self._delete_ai_provider_sync, provider_id)

    def _delete_ai_provider_sync(
        self, provider_id: int, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        """Remove a provider, its keys and its models (and their chain slots).

        The children go first, in dependency order. `PRAGMA foreign_keys` is on
        so the cascades would do it, but deleting explicitly keeps the intent
        readable and does not silently change meaning if that pragma is ever
        dropped for a bulk import.
        """
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            connection.execute(
                "DELETE FROM ai_model_chain WHERE provider_model_id IN "
                "(SELECT id FROM ai_provider_models WHERE provider_id = ?)",
                (provider_id,),
            )
            connection.execute(
                "DELETE FROM ai_provider_models WHERE provider_id = ?",
                (provider_id,),
            )
            connection.execute(
                "DELETE FROM ai_provider_keys WHERE provider_id = ?",
                (provider_id,),
            )
            cursor = connection.execute(
                "DELETE FROM ai_providers WHERE id = ?", (provider_id,)
            )
            if cursor.rowcount != 1:
                raise LookupError(f"AI provider {provider_id} does not exist")

    async def list_ai_provider_keys(
        self, provider_id: int, *, usable_only: bool = False
    ) -> tuple[AiProviderKey, ...]:
        return await asyncio.to_thread(
            self._list_ai_provider_keys_sync, provider_id, usable_only
        )

    def _list_ai_provider_keys_sync(
        self, provider_id: int, usable_only: bool
    ) -> tuple[AiProviderKey, ...]:
        where_sql = (
            "AND enabled = 1 "
            "AND (cooldown_until IS NULL "
            "     OR cooldown_until <= CURRENT_TIMESTAMP) "
            if usable_only
            else ""
        )
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT id, provider_id, label, enabled, failures, "
                "cooldown_until, last_used_at, created_at, key_uuid, revision, health_revision "
                "FROM ai_provider_keys WHERE provider_id = ? "
                + where_sql
                + "ORDER BY id",
                (provider_id,),
            ).fetchall()
        return tuple(_ai_key_from_row(row) for row in rows)

    async def ai_provider_key_cipher(
        self, key_id: int, *, expected: AiProviderKey | None = None,
        provider: AiProvider | None = None,
    ) -> str | None:
        """The encrypted envelope for one key, or None once it is gone.

        The only read that returns a secret, and it returns ciphertext: the
        caller holds the master key and decrypts for one request. Nothing here
        logs the value.
        """
        return await asyncio.to_thread(self._ai_provider_key_cipher_sync, key_id, expected, provider)

    def _ai_provider_key_cipher_sync(
        self, key_id: int, expected: AiProviderKey | None = None,
        provider: AiProvider | None = None,
    ) -> str | None:
        guard, args = self._ai_key_guard(expected, provider)
        with self.connection() as connection:
            row = connection.execute(
                "SELECT cipher FROM ai_provider_keys WHERE id = ?" + guard,
                (key_id, *args),
            ).fetchone()
        return str(row[0]) if row is not None else None

    @staticmethod
    def _ai_key_guard(
        expected: AiProviderKey | None, provider: AiProvider | None,
    ) -> tuple[str, tuple[object, ...]]:
        """Bind a delayed key read/health write to its original configuration."""
        sql, args = '', ()
        if expected is not None:
            sql += ' AND key_uuid = ? AND revision = ?'
            args += (expected.key_uuid, expected.revision)
        if provider is not None:
            sql += (' AND provider_id IN (SELECT id FROM ai_providers '
                    'WHERE provider_uuid = ? AND revision = ?)')
            args += (provider.provider_uuid, provider.revision)
        return sql, args

    async def add_ai_provider_key(
        self, provider_id: int, *, label: str, cipher: str
    ) -> AiProviderKey:
        rows = await self.add_ai_provider_keys(provider_id, [(label, cipher)])
        return rows[0]

    async def add_ai_provider_keys(
        self, provider_id: int, entries: Sequence[tuple[str, str]]
    ) -> tuple[AiProviderKey, ...]:
        """Insert several keys in one transaction.

        One transaction rather than a loop of single inserts: the page takes a
        whole textarea at once, and half of a paste landing in the database
        because the fifth line failed is a state nobody can reason about.
        """
        return await asyncio.to_thread(
            self._add_ai_provider_keys_sync, provider_id, tuple(entries)
        )

    def _add_ai_provider_keys_sync(
        self, provider_id: int, entries: tuple[tuple[str, str], ...],
        *, connection: sqlite3.Connection | None = None,
    ) -> tuple[AiProviderKey, ...]:
        stored: list[AiProviderKey] = []
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            for label, cipher in entries:
                cursor = connection.execute(
                    "INSERT INTO ai_provider_keys (provider_id, label, cipher) "
                    "VALUES (?, ?, ?)",
                    (provider_id, label, cipher),
                )
                row = connection.execute(
                    "SELECT id, provider_id, label, enabled, failures, "
                    "cooldown_until, last_used_at, created_at, key_uuid, revision, health_revision "
                    "FROM ai_provider_keys WHERE id = ?",
                    (int(cursor.lastrowid),),
                ).fetchone()
                stored.append(_ai_key_from_row(row))
        return tuple(stored)

    async def set_ai_provider_key_enabled(
        self, key_id: int, enabled: bool
    ) -> None:
        await asyncio.to_thread(
            self._set_ai_provider_key_enabled_sync, key_id, enabled
        )

    def _set_ai_provider_key_enabled_sync(
        self, key_id: int, enabled: bool, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            cursor = connection.execute(
                "UPDATE ai_provider_keys SET enabled = ? WHERE id = ?",
                (1 if enabled else 0, key_id),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"AI provider key {key_id} does not exist")

    async def delete_ai_provider_key(self, key_id: int) -> None:
        await asyncio.to_thread(self._delete_ai_provider_key_sync, key_id)

    def _delete_ai_provider_key_sync(
        self, key_id: int, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            cursor = connection.execute(
                "DELETE FROM ai_provider_keys WHERE id = ?", (key_id,)
            )
            if cursor.rowcount != 1:
                raise LookupError(f"AI provider key {key_id} does not exist")

    async def record_ai_key_failure(
        self, key_id: int, *, cooldown_minutes: int,
        expected: AiProviderKey | None = None, provider: AiProvider | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._record_ai_key_failure_sync, key_id, cooldown_minutes, expected, provider
        )

    def _record_ai_key_failure_sync(
        self, key_id: int, cooldown_minutes: int,
        expected: AiProviderKey | None = None, provider: AiProvider | None = None,
    ) -> None:
        """Count a refusal and park this key for a while.

        The cooldown is computed by SQLite so every writer shares one clock --
        the process may run in a container whose clock differs from the
        operator's, and the comparison in `usable_only` is against the
        database's own `CURRENT_TIMESTAMP`.
        """
        with self.connection() as connection:
            guard, args = self._ai_key_guard(expected, provider)
            connection.execute(
                "UPDATE ai_provider_keys SET failures = failures + 1, "
                "cooldown_until = datetime('now', ?), "
                "last_used_at = CURRENT_TIMESTAMP WHERE id = ?" + guard,
                (f"+{max(0, int(cooldown_minutes))} minutes", key_id, *args),
            )

    async def reset_ai_key_cooldown(self, key_id: int) -> None:
        await asyncio.to_thread(self._reset_ai_key_cooldown_sync, key_id)

    def _reset_ai_key_cooldown_sync(
        self, key_id: int, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            cursor = connection.execute(
                "UPDATE ai_provider_keys SET cooldown_until = NULL WHERE id = ?",
                (key_id,),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"AI provider key {key_id} does not exist")

    async def mark_ai_key_used(
        self, key_id: int, *, expected: AiProviderKey | None = None,
        provider: AiProvider | None = None,
    ) -> None:
        await asyncio.to_thread(self._mark_ai_key_used_sync, key_id, expected, provider)

    def _mark_ai_key_used_sync(
        self, key_id: int, expected: AiProviderKey | None = None,
        provider: AiProvider | None = None,
    ) -> None:
        with self.connection() as connection:
            guard, args = self._ai_key_guard(expected, provider)
            connection.execute(
                "UPDATE ai_provider_keys SET last_used_at = CURRENT_TIMESTAMP, "
                "cooldown_until = NULL WHERE id = ?" + guard,
                (key_id, *args),
            )

    async def list_ai_provider_models(
        self, provider_id: int
    ) -> tuple[AiProviderModel, ...]:
        return await asyncio.to_thread(
            self._list_ai_provider_models_sync, provider_id
        )

    def _list_ai_provider_models_sync(
        self, provider_id: int
    ) -> tuple[AiProviderModel, ...]:
        with self.connection() as connection:
            rows = connection.execute(
                f"SELECT {_AI_MODEL_COLUMNS} FROM ai_provider_models "
                "WHERE provider_id = ? ORDER BY name, id",
                (provider_id,),
            ).fetchall()
        return tuple(_ai_model_from_row(row) for row in rows)

    async def get_ai_provider_model(
        self, model_id: int
    ) -> AiProviderModel | None:
        return await asyncio.to_thread(
            self._get_ai_provider_model_sync, model_id
        )

    def _get_ai_provider_model_sync(
        self, model_id: int
    ) -> AiProviderModel | None:
        with self.connection() as connection:
            row = connection.execute(
                f"SELECT {_AI_MODEL_COLUMNS} FROM ai_provider_models "
                "WHERE id = ?",
                (model_id,),
            ).fetchone()
        return _ai_model_from_row(row) if row is not None else None

    async def add_ai_provider_model(
        self, provider_id: int, name: str
    ) -> AiProviderModel:
        return await asyncio.to_thread(
            self._add_ai_provider_model_sync, provider_id, name
        )

    def _add_ai_provider_model_sync(
        self, provider_id: int, name: str
    ) -> AiProviderModel:
        """Re-adding a known model name returns the existing row.

        An operator who types a model twice is not making a second model; and
        the verification already on that row must survive, so this is an
        upsert-on-identity rather than a duplicate error.
        """
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO ai_provider_models (provider_id, name) "
                "VALUES (?, ?) ON CONFLICT(provider_id, name) DO NOTHING",
                (provider_id, name),
            )
            row = connection.execute(
                f"SELECT {_AI_MODEL_COLUMNS} FROM ai_provider_models "
                "WHERE provider_id = ? AND name = ?",
                (provider_id, name),
            ).fetchone()
        return _ai_model_from_row(row)

    async def add_ai_provider_models(
        self, provider_id: int, names: Sequence[str]
    ) -> tuple[AiProviderModel, ...]:
        """Register several names at once, keeping any row that already exists.

        The 「拉取模型」 result is a checklist, not a form: ten ticks must be one
        submit, and a name that is already configured must come back as the same
        row (with its verification state) rather than as an error.
        """
        return await asyncio.to_thread(
            self._add_ai_provider_models_sync, provider_id, tuple(names)
        )

    def _add_ai_provider_models_sync(
        self, provider_id: int, names: tuple[str, ...], *, connection: sqlite3.Connection | None = None,
    ) -> tuple[AiProviderModel, ...]:
        stored: list[AiProviderModel] = []
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            for name in names:
                connection.execute(
                    "INSERT INTO ai_provider_models (provider_id, name) "
                    "VALUES (?, ?) ON CONFLICT(provider_id, name) DO NOTHING",
                    (provider_id, name),
                )
                row = connection.execute(
                    f"SELECT {_AI_MODEL_COLUMNS} FROM ai_provider_models "
                    "WHERE provider_id = ? AND name = ?",
                    (provider_id, name),
                ).fetchone()
                stored.append(_ai_model_from_row(row))
        return tuple(stored)

    async def set_ai_provider_model_enabled(
        self, model_id: int, enabled: bool
    ) -> None:
        await asyncio.to_thread(
            self._set_ai_provider_model_enabled_sync, model_id, enabled
        )

    async def set_ai_provider_models_enabled(
        self, model_ids: Sequence[int], enabled: bool
    ) -> int:
        """Flip several models in one statement; returns how many changed."""
        return await asyncio.to_thread(
            self._set_ai_provider_models_enabled_sync, tuple(model_ids), enabled
        )

    def _set_ai_provider_models_enabled_sync(
        self, model_ids: tuple[int, ...], enabled: bool
    ) -> int:
        if not model_ids:
            return 0
        placeholders = ", ".join("?" for _ in model_ids)
        with self.connection() as connection:
            cursor = connection.execute(
                f"UPDATE ai_provider_models SET enabled = ? "
                f"WHERE id IN ({placeholders})",
                (1 if enabled else 0, *model_ids),
            )
        return int(cursor.rowcount)

    async def set_ai_provider_model_params(
        self, model_id: int, params: AiRequestParams
    ) -> None:
        await asyncio.to_thread(
            self._set_ai_provider_model_params_sync, model_id, params
        )

    def _set_ai_provider_model_params_sync(
        self, model_id: int, params: AiRequestParams, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        document = json.dumps(_params_document(params), ensure_ascii=False)
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            cursor = connection.execute(
                "UPDATE ai_provider_models SET params = ? WHERE id = ?",
                (document, model_id),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"AI provider model {model_id} does not exist")

    def _set_ai_provider_model_enabled_sync(
        self, model_id: int, enabled: bool, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            cursor = connection.execute(
                "UPDATE ai_provider_models SET enabled = ? WHERE id = ?",
                (1 if enabled else 0, model_id),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"AI provider model {model_id} does not exist")

    async def delete_ai_provider_model(self, model_id: int) -> None:
        await asyncio.to_thread(self._delete_ai_provider_model_sync, model_id)

    def _delete_ai_provider_model_sync(
        self, model_id: int, *, connection: sqlite3.Connection | None = None,
    ) -> None:
        """Delete a model and whatever chain slot it occupies.

        Leaving the slot behind would shift nothing (positions are explicit) but
        would leave a hole the next save would have to reason about; deleting
        it makes the chain shorter, which is the honest result of removing a
        model an operator no longer wants tried.
        """
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            connection.execute(
                "DELETE FROM ai_model_chain WHERE provider_model_id = ?",
                (model_id,),
            )
            cursor = connection.execute(
                "DELETE FROM ai_provider_models WHERE id = ?", (model_id,)
            )
            if cursor.rowcount != 1:
                raise LookupError(
                    f"AI provider model {model_id} does not exist"
                )

    async def mark_ai_model_verified(
        self, model_id: int, *, ok: bool, error: str | None,
        expected: AiProviderModel | None = None, provider: AiProvider | None = None,
        operation_id: str | None = None,
    ) -> bool:
        return await asyncio.to_thread(
            self._mark_ai_model_verified_sync, model_id, ok, error, expected, provider, operation_id
        )

    def _mark_ai_model_verified_sync(
        self, model_id: int, ok: bool, error: str | None,
        expected: AiProviderModel | None = None, provider: AiProvider | None = None,
        operation_id: str | None = None,
    ) -> bool:
        guard, args = '', ()
        if expected is not None:
            guard += ' AND model_uuid = ? AND revision = ?'
            args += (expected.model_uuid, expected.revision)
        if provider is not None:
            guard += (' AND provider_id IN (SELECT id FROM ai_providers WHERE '
                      'provider_uuid = ? AND revision = ? AND keys_revision = ?)')
            args += (provider.provider_uuid, provider.revision, provider.keys_revision)
        if operation_id is not None:
            guard += (" AND EXISTS (SELECT 1 FROM ai_network_operations o WHERE o.operation_id = ? "
                      "AND o.status = 'RUNNING' AND (o.session_id IS NULL OR EXISTS "
                      "(SELECT 1 FROM worker_sessions s WHERE s.session_id = o.session_id AND s.status = 'LIVE')))")
            args += (operation_id,)
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE ai_provider_models SET last_verified_at = "
                "CURRENT_TIMESTAMP, last_verify_ok = ?, last_verify_error = ? "
                "WHERE id = ?" + guard,
                (1 if ok else 0, error, model_id, *args),
            )
            if cursor.rowcount != 1 and expected is None and provider is None:
                raise LookupError(
                    f"AI provider model {model_id} does not exist"
                )
            return cursor.rowcount == 1

    async def list_ai_model_chain(
        self, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        return await asyncio.to_thread(self._list_ai_model_chain_sync, scope)

    def _list_ai_model_chain_sync(
        self, scope: str
    ) -> tuple[AiModelChainEntry, ...]:
        with self.connection() as connection:
            rows = connection.execute(
                _AI_CHAIN_SELECT + "WHERE ch.scope = ? ORDER BY ch.position",
                (scope,),
            ).fetchall()
        return tuple(
            AiModelChainEntry(
                position=int(row[0]),
                provider=_ai_provider_from_row(row[1:14]),
                model=_ai_model_from_row(row[14:24]),
                scope=scope,
            )
            for row in rows
        )

    async def save_ai_model_chain(
        self, model_ids: Sequence[int], scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        return await asyncio.to_thread(
            self._save_ai_model_chain_sync, tuple(model_ids), scope
        )

    def _save_ai_model_chain_sync(
        self, model_ids: tuple[int, ...], scope: str, *, connection: sqlite3.Connection | None = None,
    ) -> tuple[AiModelChainEntry, ...]:
        """Replace the whole chain with `model_ids`, in that order.

        Whole-chain replacement rather than add/remove/reorder verbs: the
        order *is* the configuration (position 0 is the primary), and three
        verbs would each have to renumber the rest anyway. One transaction
        keeps a failed save from leaving the primary missing.
        """
        with (nullcontext(connection) if connection is not None else self.connection()) as connection:
            if model_ids:
                placeholders = ", ".join("?" for _ in model_ids)
                found = {
                    int(row[0])
                    for row in connection.execute(
                        f"SELECT id FROM ai_provider_models "
                        f"WHERE id IN ({placeholders})",
                        model_ids,
                    )
                }
                missing = [mid for mid in model_ids if mid not in found]
                if missing:
                    raise LookupError(
                        f"AI provider model {missing[0]} does not exist"
                    )
            connection.execute(
                "DELETE FROM ai_model_chain WHERE scope = ?", (scope,)
            )
            for position, model_id in enumerate(model_ids):
                connection.execute(
                    "INSERT INTO ai_model_chain "
                    "(scope, position, provider_model_id) VALUES (?, ?, ?)",
                    (scope, position, model_id),
                )
            rows = connection.execute(
                _AI_CHAIN_SELECT + "WHERE ch.scope = ? ORDER BY ch.position",
                (scope,),
            ).fetchall()
        return tuple(
            AiModelChainEntry(
                position=int(row[0]),
                provider=_ai_provider_from_row(row[1:14]),
                model=_ai_model_from_row(row[14:24]),
                scope=scope,
            )
            for row in rows
        )

    async def get_ai_path_suggestion(
        self, candidate_id: int
    ) -> AiPathSuggestion | None:
        return await asyncio.to_thread(
            self._get_ai_path_suggestion_sync, candidate_id
        )

    def _get_ai_path_suggestion_sync(
        self, candidate_id: int
    ) -> AiPathSuggestion | None:
        with self.connection() as connection:
            row = connection.execute(
                f"SELECT {self._AI_SUGGESTION_COLUMNS} "
                "FROM ai_path_suggestions WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        return _ai_path_suggestion(row) if row is not None else None

    async def save_ai_path_suggestion(
        self, suggestion: AiPathSuggestion
    ) -> None:
        """Record one answer, replacing whatever this book had before.

        Replaced rather than appended: the table answers 「这本书现在是什么
        答案」 and a history of every prompt revision would make the 需干预 view
        and the predicate both ask 「哪一行」 before they could be answered.
        """
        await asyncio.to_thread(
            self._save_ai_path_suggestion_sync, suggestion
        )

    def _save_ai_path_suggestion_sync(
        self, suggestion: AiPathSuggestion
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO ai_path_suggestions "
                "(candidate_id, fingerprint, prompt_hash, relative_path, "
                " directory, filename, provider_id, model_name, attempts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(candidate_id) DO UPDATE SET "
                "  fingerprint = excluded.fingerprint, "
                "  prompt_hash = excluded.prompt_hash, "
                "  relative_path = excluded.relative_path, "
                "  directory = excluded.directory, "
                "  filename = excluded.filename, "
                "  provider_id = excluded.provider_id, "
                "  model_name = excluded.model_name, "
                "  attempts = excluded.attempts, "
                # `created_at` is left alone on purpose: it marks when this book
                # first got an answer, which is what a 「这本书什么时候被 AI 定
                # 过位」 question reads.
                "  updated_at = CURRENT_TIMESTAMP",
                (
                    suggestion.candidate_id,
                    suggestion.fingerprint,
                    suggestion.prompt_hash,
                    suggestion.relative_path,
                    suggestion.directory,
                    suggestion.filename,
                    suggestion.provider_id,
                    suggestion.model_name,
                    suggestion.attempts,
                ),
            )

    async def clear_ai_path_suggestions(self) -> int:
        """Drop every cached answer and report how many there were.

        The whole-library form, because a fingerprint change invalidates the
        library as a whole: 「改 prompt = 全库需要新答案」 means the only
        coherent cache-clearing granularity is all of it. Returns the count so
        the page can say what it did rather than 「已完成」.
        """
        return await asyncio.to_thread(self._clear_ai_path_suggestions_sync)

    def _clear_ai_path_suggestions_sync(self, connection=None) -> int:
        with self.connection() if connection is None else nullcontext(connection) as connection:
            return connection.execute("DELETE FROM ai_path_suggestions").rowcount

    async def ai_path_suggestion_count(self) -> int:
        return await asyncio.to_thread(self._ai_path_suggestion_count_sync)

    def _ai_path_suggestion_count_sync(self) -> int:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM ai_path_suggestions"
            ).fetchone()
        return int(row[0]) if row is not None else 0
