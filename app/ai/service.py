"""The provider catalogue, the key rotation and the model chain.

This is the layer the settings page and (in R29) the path decision both talk to.
It owns three things:

* what is configured -- providers, their keys, their model names, the ordered
  primary/fallback chain -- with the validation that keeps a half-finished
  configuration out of the database;
* *which* key and *which* model answers a request, rotating on a 401/429 and
  walking the fallbacks on a timeout or a 5xx;
* explicit connectivity checks; configuration does not require a network probe.

It does not own the prompt, the metadata payload or the path parsing; those
belong to the caller, so a change to what we ask the model never has to touch
the rotation rules, and the rotation rules can be tested with a fake client and
no metadata at all.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Mapping, Sequence
from urllib.parse import urlparse

import httpx

from app.ai.client import (
    AI_AUTH,
    AI_BAD_RESPONSE,
    AI_RATE_LIMIT,
    AI_REQUEST_REJECTED,
    AI_UNREACHABLE,
    AiClientError,
    OpenAiCompatibleClient,
)
from app.ai.errors import (
    AI_CONFIGURATION_CHANGED,
    AI_CHAIN_DUPLICATE,
    AI_CHAIN_EMPTY,
    AI_CHAIN_ENTRY_MISSING,
    AI_CHAIN_UNAVAILABLE,
    AI_KEY_INVALID,
    AI_MODEL_INVALID,
    AI_MODEL_NOT_FOUND,
    AI_NO_KEY,
    AI_PARAMS_INVALID,
    AI_PROVIDER_INVALID,
    AI_PROVIDER_NAME_TAKEN,
    AI_PROVIDER_NOT_FOUND,
    AI_VERIFY_OK,
    AiError,
)
from app.ai.models import (
    CHAIN_SCOPE_ARCHIVE_PATH,
    CHAIN_SCOPE_DEFAULT,
    CHAIN_SCOPE_LABELS,
    CHAIN_SCOPES,
    DEFAULT_MAX_RETRIES,
    DEFAULT_PROVIDER_CODE,
    DEFAULT_TIMEOUT_SECONDS,
    KEY_COOLDOWN_MINUTES,
    MAX_KEY_LABEL_LENGTH,
    MAX_MODEL_NAME_LENGTH,
    MAX_PROVIDER_NAME_LENGTH,
    MAX_RETRIES,
    MAX_TIMEOUT_SECONDS,
    MIN_TIMEOUT_SECONDS,
    MODEL_SOURCE_CUSTOM,
    PROVIDER_CODE_LABELS,
    SUPPORTED_PROVIDER_CODES,
    AiAnswer,
    AiModelChainEntry,
    AiProvider,
    AiProviderKey,
    AiProviderModel,
    AiRequestParams,
    AiVerification,
    parse_request_params,
)
from app.archive.vault import VaultError, decrypt_password, encrypt_password


#: The verification request. Deliberately tiny: the point is to prove the
#: address, the key, the model name and structured output all work, and a
#: longer prompt would only make the check cost more than the decision. It is
#: sent with exactly the parameters the chain would send -- verifying with a
#: different body would prove a request nobody is going to make.
VERIFY_MESSAGES: tuple[dict[str, str], ...] = (
    {
        "role": "system",
        "content": (
            "You are a connectivity probe. Answer with JSON only, no prose."
        ),
    },
    {
        "role": "user",
        "content": 'Reply with exactly {"ok": true} and nothing else.',
    },
)

#: How many model names one 「拉取模型」 call will offer. A provider that lists
#: hundreds of them would otherwise turn the page into a wall of checkboxes.
MAX_DISCOVERED_MODELS = 200


def extract_json_object(text: str) -> dict[str, Any]:
    """The first JSON object in an assistant message, or `AI_BAD_RESPONSE`.

    Models wrap JSON in a fenced block, preface it with 「好的」 or add a
    trailing sentence often enough that refusing anything but a bare object
    would fail a request that plainly answered. So the braces are located and
    the slice between them is parsed; that is lenient about padding and still
    strict about the payload being an object.
    """
    raw = (text or "").strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        raise AiError(AI_BAD_RESPONSE, "AI 输出里没有 JSON 对象")
    try:
        payload = json.loads(raw[start : end + 1])
    except ValueError as exc:
        raise AiError(AI_BAD_RESPONSE, "AI 输出的 JSON 无法解析") from exc
    if not isinstance(payload, dict):
        raise AiError(AI_BAD_RESPONSE, "AI 输出的 JSON 不是对象")
    return payload


class AiProviderService:
    """Everything the AI path feature knows about its own configuration."""

    def __init__(
        self,
        database: Any,
        archive_settings: Any,
        *,
        http_client: httpx.AsyncClient,
        client_factory: Callable[..., OpenAiCompatibleClient] | None = None,
        scope_sources: Mapping[str, Callable[[], Awaitable[str]]] | None = None,
    ) -> None:
        self._database = database
        self._archive_settings = archive_settings
        # 「这张列表从哪来」 per feature scope: scope -> an async reader returning
        # `default` or `custom`. A registry rather than an `if scope == ...`
        # ladder so a third feature is a registration in `wiring`, not a new
        # branch here. The archive-path reader is derived from the settings
        # object this service has always taken, so the pre-R52 construction
        # (and every unit test that uses it) keeps working unchanged.
        self._scope_sources: dict[str, Callable[[], Awaitable[str]]] = dict(
            scope_sources or {}
        )
        reader = getattr(archive_settings, "ai_model_source", None)
        if reader is not None:
            self._scope_sources.setdefault(CHAIN_SCOPE_ARCHIVE_PATH, reader)
        self._http = http_client
        self._client_factory = client_factory or OpenAiCompatibleClient
        # Rotation cursors, keyed by provider. Deliberately in memory: the
        # proposal only asks for round-robin, not for a durable count, and a
        # restart starting again at the first key is harmless because a key in
        # cooldown is skipped from the database, not from this dict.
        self._cursors: dict[int, int] = {}

    def register_scope_source(
        self, scope: str, reader: Callable[[], Awaitable[str]]
    ) -> None:
        """Teach one feature scope how to say 「跟随全局」 or 「本页单独指定」.

        Called by `wiring` for the candidate gate; the archive-path scope is
        registered in `__init__` because this service has always carried that
        settings object. An unregistered scope reads as 「跟随全局」, which is the
        upgrade-safe default for a feature that has not configured its own list.
        """
        self._require_scope(scope)
        self._scope_sources[scope] = reader

    # ------------------------------------------------------------------
    #  Providers
    # ------------------------------------------------------------------
    async def providers(self, *, enabled_only: bool = False) -> tuple[AiProvider, ...]:
        return await self._database.list_ai_providers(enabled_only=enabled_only)

    async def provider(self, provider_id: int) -> AiProvider | None:
        return await self._database.get_ai_provider(provider_id)

    async def _require_provider(self, provider_id: int) -> AiProvider:
        provider = await self._database.get_ai_provider(provider_id)
        if provider is None:
            raise AiError(
                AI_PROVIDER_NOT_FOUND, f"AI 供应商 {provider_id} 不存在"
            )
        return provider

    async def save_provider(self, values: dict[str, Any]) -> AiProvider:
        """Insert or update one provider after validating the form.

        The address check is the same one the torrent client save makes and for
        the same reason: a typo found here is a line on a form, the same typo
        found at pack time is a book stuck in 需干预.
        """
        prepared = self.provider_values(values)
        try:
            return await self._database.save_ai_provider(**prepared)
        except LookupError as exc:
            raise AiError(AI_PROVIDER_NAME_TAKEN, f"供应商名称「{prepared['name']}」已被占用") from exc

    @classmethod
    def provider_values(cls, values: dict[str, Any]) -> dict[str, Any]:
        """Validate one provider locally, reusable inside a versioned command."""
        raw_id = str(values.get("provider_id") or "").strip()
        provider_id = int(raw_id) if raw_id.isdigit() else None
        name = str(values.get("name") or "").strip()
        if not name:
            raise AiError(AI_PROVIDER_INVALID, "供应商名称不能为空")
        if len(name) > MAX_PROVIDER_NAME_LENGTH:
            raise AiError(
                AI_PROVIDER_INVALID,
                f"供应商名称不能超过 {MAX_PROVIDER_NAME_LENGTH} 个字符",
            )
        code = str(values.get("code") or DEFAULT_PROVIDER_CODE).strip()
        if code not in SUPPORTED_PROVIDER_CODES:
            raise AiError(
                AI_PROVIDER_INVALID,
                f"不支持的供应商编码：{code}（当前只支持 "
                + "、".join(
                    PROVIDER_CODE_LABELS.get(item, item)
                    for item in SUPPORTED_PROVIDER_CODES
                )
                + "）",
            )
        base_url = str(values.get("base_url") or "").strip().rstrip("/")
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise AiError(
                AI_PROVIDER_INVALID,
                "基础 API 地址必须是以 http:// 或 https:// 开头的完整地址",
            )
        timeout_seconds = cls._int_field(
            values.get("timeout_seconds"),
            default=DEFAULT_TIMEOUT_SECONDS,
            minimum=MIN_TIMEOUT_SECONDS,
            maximum=MAX_TIMEOUT_SECONDS,
            label="超时",
        )
        max_retries = cls._int_field(
            values.get("max_retries"),
            default=DEFAULT_MAX_RETRIES,
            minimum=0,
            maximum=MAX_RETRIES,
            label="重试次数",
        )
        return dict(provider_id=provider_id, name=name, code=code, base_url=base_url,
                    timeout_seconds=timeout_seconds, max_retries=max_retries,
                    enabled=bool(values.get('enabled')),
                    custom_headers=cls.parse_headers(values.get('custom_headers')),
                    default_params=cls.parse_params(values.get('default_params')))

    @staticmethod
    def parse_headers(raw: Any) -> dict[str, str]:
        """The 「自定义请求头」 box as a flat string map.

        Values must be strings: a header is a line of text, and accepting a
        number here would only move the type error to the HTTP client. A key
        named `authorization` is refused -- a credential typed into this box
        would bypass the encrypted key list and land in the database in clear.
        """
        text = str(raw or "").strip()
        if not text:
            return {}
        try:
            decoded = json.loads(text)
        except ValueError as exc:
            raise AiError(AI_PARAMS_INVALID, "自定义请求头必须是 JSON 对象") from exc
        if not isinstance(decoded, dict):
            raise AiError(AI_PARAMS_INVALID, "自定义请求头必须是 JSON 对象")
        headers: dict[str, str] = {}
        for key, value in decoded.items():
            name = str(key).strip()
            if not name:
                raise AiError(AI_PARAMS_INVALID, "请求头名称不能为空")
            if name.lower() in ("authorization", "content-type"):
                raise AiError(
                    AI_PARAMS_INVALID,
                    f"请求头 {name} 由本服务填写，请把密钥加到 Key 列表里",
                )
            headers[name] = str(value)
        return headers

    @staticmethod
    def parse_params(raw: Any) -> AiRequestParams:
        """The 「请求参数」 box as `AiRequestParams` (empty means 「都不发」)."""
        try:
            return parse_request_params(raw)
        except ValueError as exc:
            raise AiError(AI_PARAMS_INVALID, str(exc)) from exc

    @staticmethod
    def _int_field(
        raw: Any,
        *,
        default: int,
        minimum: int,
        maximum: int,
        label: str,
    ) -> int:
        text = str(raw or "").strip()
        if text == "":
            return default
        try:
            value = int(text)
        except ValueError as exc:
            raise AiError(AI_PROVIDER_INVALID, f"{label}必须是整数") from exc
        if value < minimum or value > maximum:
            raise AiError(
                AI_PROVIDER_INVALID,
                f"{label}必须在 {minimum} 到 {maximum} 之间",
            )
        return value

    async def delete_provider(self, provider_id: int) -> None:
        try:
            await self._database.delete_ai_provider(provider_id)
        except LookupError as exc:
            raise AiError(
                AI_PROVIDER_NOT_FOUND, f"AI 供应商 {provider_id} 不存在"
            ) from exc

    # ------------------------------------------------------------------
    #  Keys
    # ------------------------------------------------------------------
    async def keys(
        self, provider_id: int, *, usable_only: bool = False
    ) -> tuple[AiProviderKey, ...]:
        return await self._database.list_ai_provider_keys(
            provider_id, usable_only=usable_only
        )

    async def add_key(
        self, provider_id: int, *, label: str, api_key: str
    ) -> AiProviderKey:
        """Store one encrypted key. The plaintext is never read back here."""
        await self._require_provider(provider_id)
        secret = str(api_key or "").strip()
        if not secret:
            raise AiError(AI_KEY_INVALID, "API Key 不能为空")
        cleaned_label = str(label or "").strip()
        if len(cleaned_label) > MAX_KEY_LABEL_LENGTH:
            raise AiError(
                AI_KEY_INVALID,
                f"备注不能超过 {MAX_KEY_LABEL_LENGTH} 个字符",
            )
        master = await self._archive_settings.master_key()
        cipher = await asyncio.to_thread(encrypt_password, master, secret)
        return await self._database.add_ai_provider_key(
            provider_id, label=cleaned_label, cipher=cipher
        )

    async def add_keys(
        self, provider_id: int, raw: str
    ) -> tuple[AiProviderKey, ...]:
        """Store a whole textarea of keys, one per line.

        A line is `key` or `备注:key`; blank lines and `#` comments are
        skipped, because the box people paste into is usually a provider's key
        page with its own formatting. Encrypting happens here, once per line,
        and the plaintext never leaves this method.
        """
        await self._require_provider(provider_id)
        entries = self.key_values(raw)
        master = await self._archive_settings.master_key()
        encrypted = [(label, await asyncio.to_thread(encrypt_password, master, secret))
                     for label, secret in entries]
        return await self._database.add_ai_provider_keys(provider_id, encrypted)

    @staticmethod
    def key_values(raw: str) -> tuple[tuple[str, str], ...]:
        """Validate the pasted key block locally; keep plaintext only in memory."""
        text = str(raw or "")
        if not text.strip():
            raise AiError(AI_KEY_INVALID, "API Key 不能为空")
        entries: list[tuple[str, str]] = []
        for number, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            label, _, secret = stripped.partition(":")
            if not secret.strip():
                # No colon: the whole line is the key and the label is empty.
                label, secret = "", stripped
            secret = secret.strip()
            if not secret:
                raise AiError(
                    AI_KEY_INVALID, f"第 {number} 行没有可用的 API Key"
                )
            cleaned_label = label.strip()
            if len(cleaned_label) > MAX_KEY_LABEL_LENGTH:
                raise AiError(
                    AI_KEY_INVALID,
                    f"第 {number} 行的备注不能超过 {MAX_KEY_LABEL_LENGTH} 个字符",
                )
            entries.append((cleaned_label, secret))
        if not entries:
            raise AiError(AI_KEY_INVALID, "API Key 不能为空")
        return tuple(entries)

    async def reset_key_cooldown(self, key_id: int) -> None:
        """Make a parked key a candidate again.

        The cooldown is a rotation convenience, not a verdict: an operator who
        just topped up the account should not have to wait it out.
        """
        try:
            await self._database.reset_ai_key_cooldown(key_id)
        except LookupError as exc:
            raise AiError(AI_KEY_INVALID, f"API Key {key_id} 不存在") from exc

    async def set_key_enabled(self, key_id: int, enabled: bool) -> None:
        try:
            await self._database.set_ai_provider_key_enabled(key_id, enabled)
        except LookupError as exc:
            raise AiError(AI_KEY_INVALID, f"API Key {key_id} 不存在") from exc

    async def delete_key(self, key_id: int) -> None:
        try:
            await self._database.delete_ai_provider_key(key_id)
        except LookupError as exc:
            raise AiError(AI_KEY_INVALID, f"API Key {key_id} 不存在") from exc

    async def _key_plaintext(
        self, key_id: int, *, expected: AiProviderKey | None = None,
        provider: AiProvider | None = None,
    ) -> str | None:
        """Decrypt one key for one request, or None when it cannot be opened.

        A ciphertext the master key can no longer open is reported the same way
        a missing key is -- skipped -- because both mean 「这把用不了」 and the
        alternative is failing the whole request over one bad row.
        """
        cipher = await self._database.ai_provider_key_cipher(key_id, expected=expected, provider=provider)
        return await self._decrypt_key(cipher)

    async def _decrypt_key(self, cipher: str | None) -> str | None:
        """Open one captured envelope without reading a replacement credential."""
        if not cipher:
            return None
        master = await self._archive_settings.master_key()
        try:
            return await asyncio.to_thread(decrypt_password, master, cipher)
        except VaultError:
            logging.getLogger(__name__).warning(
                "ai_provider_key_unreadable", extra={"error_code": "AI_KEY_INVALID"}
            )
            return None

    async def _ordered_keys(self, provider_id: int) -> list[AiProviderKey]:
        """Enabled, cooled-down keys starting at this provider's cursor.

        `usable_only` is the database's filter: a key inside its 401/429
        cooldown is not in the list at all, which is what makes a rotation
        survive a restart without re-trying a key that just failed.
        """
        keys = list(
            await self._database.list_ai_provider_keys(
                provider_id, usable_only=True
            )
        )
        if not keys:
            return []
        return self.rotate_keys(provider_id, keys)

    def rotate_keys(self, provider_id, keys):
        """Use the same round-robin order for live and admitted key snapshots."""
        if not keys:
            return []
        start = self._cursors.get(provider_id, 0) % len(keys)
        ordered = keys[start:] + keys[:start]
        self._cursors[provider_id] = (start + 1) % len(keys)
        return ordered

    # ------------------------------------------------------------------
    #  Models
    # ------------------------------------------------------------------
    async def models(self, provider_id: int) -> tuple[AiProviderModel, ...]:
        return await self._database.list_ai_provider_models(provider_id)

    async def model(self, model_id: int) -> AiProviderModel | None:
        return await self._database.get_ai_provider_model(model_id)

    async def add_model(self, provider_id: int, name: str) -> AiProviderModel:
        await self._require_provider(provider_id)
        cleaned = str(name or "").strip()
        if not cleaned:
            raise AiError(AI_MODEL_INVALID, "模型名称不能为空")
        if len(cleaned) > MAX_MODEL_NAME_LENGTH:
            raise AiError(
                AI_MODEL_INVALID,
                f"模型名称不能超过 {MAX_MODEL_NAME_LENGTH} 个字符",
            )
        return await self._database.add_ai_provider_model(provider_id, cleaned)

    async def add_models(
        self, provider_id: int, names: Sequence[str]
    ) -> tuple[AiProviderModel, ...]:
        """Register a checklist of model names in one submit."""
        await self._require_provider(provider_id)
        return await self._database.add_ai_provider_models(provider_id, self.model_values(names))

    @staticmethod
    def model_values(names: Sequence[str]) -> tuple[str, ...]:
        """Validate/deduplicate names without requiring a supplier request."""
        cleaned: list[str] = []
        for raw in names:
            name = str(raw or "").strip()
            if not name:
                continue
            if len(name) > MAX_MODEL_NAME_LENGTH:
                raise AiError(
                    AI_MODEL_INVALID,
                    f"模型名称不能超过 {MAX_MODEL_NAME_LENGTH} 个字符",
                )
            if name not in cleaned:
                cleaned.append(name)
        if not cleaned:
            raise AiError(AI_MODEL_INVALID, "没有选择任何模型")
        return tuple(cleaned)

    async def set_models_enabled(
        self, model_ids: Sequence[int], enabled: bool
    ) -> int:
        return await self._database.set_ai_provider_models_enabled(
            [int(model_id) for model_id in model_ids], enabled
        )

    async def set_model_enabled(self, model_id: int, enabled: bool) -> None:
        try:
            await self._database.set_ai_provider_model_enabled(model_id, enabled)
        except LookupError as exc:
            raise AiError(AI_MODEL_NOT_FOUND, f"模型 {model_id} 不存在") from exc

    async def save_model_params(self, model_id: int, raw: Any) -> AiProviderModel:
        params = self.parse_params(raw)
        try:
            await self._database.set_ai_provider_model_params(model_id, params)
        except LookupError as exc:
            raise AiError(AI_MODEL_NOT_FOUND, f"模型 {model_id} 不存在") from exc
        model = await self._database.get_ai_provider_model(model_id)
        if model is None:
            raise AiError(AI_MODEL_NOT_FOUND, f"模型 {model_id} 不存在")
        return model

    async def verify_all(
        self, provider_id: int | None = None
    ) -> tuple[AiVerification, ...]:
        """Test every enabled model of a provider (or of every provider).

        Sequential on purpose: this is a button a human pressed and is watching,
        and firing forty requests at one endpoint at once is how a rate limit
        turns into forty failures the operator then has to read.
        """
        providers = await self.providers()
        results: list[AiVerification] = []
        for provider in providers:
            if provider_id is not None and provider.provider_id != provider_id:
                continue
            for model in await self.models(provider.provider_id):
                if not model.enabled:
                    continue
                results.append(await self.verify_model(model.model_id))
        return tuple(results)

    async def delete_model(self, model_id: int) -> None:
        try:
            await self._database.delete_ai_provider_model(model_id)
        except LookupError as exc:
            raise AiError(AI_MODEL_NOT_FOUND, f"模型 {model_id} 不存在") from exc

    async def list_remote_models(self, provider_id: int) -> tuple[str, ...]:
        """`GET /v1/models`, as names, for the 「拉取模型」 button.

        Names must be registered explicitly. A listing says nothing about whether
        a model can answer; the separate chat check reports that diagnosis.
        """
        provider = await self._require_provider(provider_id)
        return await self.list_captured_models(provider)

    async def list_captured_models(self, provider, key_envelopes=None) -> tuple[str, ...]:
        """List models using admitted configuration and envelopes when supplied."""
        provider_id = provider.provider_id
        if key_envelopes is not None:
            key_envelopes = self.rotate_keys(provider_id, list(key_envelopes))
        envelopes = dict((key.key_id, cipher) for key, cipher in key_envelopes) if key_envelopes is not None else None
        keys = [key for key, _ in key_envelopes] if key_envelopes is not None else await self._ordered_keys(provider_id)
        if not keys:
            raise AiError(AI_NO_KEY, f"供应商「{provider.name}」没有可用的 API Key")
        last: AiError | None = None
        url = f"{provider.base_url}/models"
        for key in keys:
            plaintext = (await self._decrypt_key(envelopes[key.key_id]) if envelopes is not None
                         else await self._key_plaintext(key.key_id, expected=key, provider=provider))
            if not plaintext:
                continue
            try:
                response = await self._http.get(
                    url,
                    headers={"Authorization": f"Bearer {plaintext}"},
                    timeout=provider.timeout_seconds,
                )
            except httpx.HTTPError as exc:
                last = AiError(AI_UNREACHABLE, f"无法连接 AI 供应商：{type(exc).__name__}")
                continue
            if response.status_code in (401, 403):
                await self._database.record_ai_key_failure(
                    key.key_id, cooldown_minutes=KEY_COOLDOWN_MINUTES, expected=key, provider=provider
                )
                last = AiError(AI_AUTH, "AI 供应商拒绝了这把 API Key")
                continue
            if response.status_code == 429:
                await self._database.record_ai_key_failure(
                    key.key_id, cooldown_minutes=KEY_COOLDOWN_MINUTES, expected=key, provider=provider
                )
                last = AiError(AI_RATE_LIMIT, "AI 供应商限流或额度用尽")
                continue
            if response.status_code >= 400:
                last = AiError(
                    AI_REQUEST_REJECTED,
                    f"AI 供应商返回 HTTP {response.status_code}",
                )
                continue
            try:
                payload = response.json()
                entries = payload.get("data") if isinstance(payload, dict) else None
                names = tuple(
                    str(item["id"]).strip()
                    for item in entries
                    if isinstance(item, dict) and str(item.get("id", "")).strip()
                )
            except (ValueError, TypeError, KeyError, AttributeError):
                last = AiError(AI_BAD_RESPONSE, "AI 供应商的模型列表无法解析")
                continue
            await self._database.mark_ai_key_used(key.key_id, expected=key, provider=provider)
            return names[:MAX_DISCOVERED_MODELS]
        raise last or AiError(AI_NO_KEY, f"供应商「{provider.name}」没有可用的 API Key")

    # ------------------------------------------------------------------
    #  Model chain
    # ------------------------------------------------------------------
    async def chain(
        self, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        """One scope's configured list, exactly as stored (may be empty)."""
        self._require_scope(scope)
        return await self._database.list_ai_model_chain(scope)

    async def effective_chain(
        self, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        """The list a *caller* should use, inheritance included.

        One global default chain, and per-feature overrides that are opt-in:
        the archive-path page either inherits the default or carries its own
        list (`ai_model_source`). 「其他页面若不配置就默认使用这个模型」 is exactly
        this function -- a feature that never touched the setting reads the
        default, and switching it to 「自定义」 without filling the list leaves it
        empty (a loud, fixable error) rather than silently falling back to a
        list the operator cannot see.
        """
        self._require_scope(scope)
        if scope == CHAIN_SCOPE_DEFAULT:
            return await self._database.list_ai_model_chain(CHAIN_SCOPE_DEFAULT)
        reader = self._scope_sources.get(scope)
        # Unconfigured (no reader, or the source switch still says 「跟随全局」)
        # inherits the global list; 「本页单独指定」 uses this scope's own list
        # even when it is empty, which is a loud error rather than a silent
        # second inheritance.
        if reader is None or await reader() != MODEL_SOURCE_CUSTOM:
            return await self._database.list_ai_model_chain(CHAIN_SCOPE_DEFAULT)
        return await self._database.list_ai_model_chain(scope)

    @staticmethod
    def _require_scope(scope: str) -> None:
        if scope not in CHAIN_SCOPES:
            raise AiError(AI_CHAIN_ENTRY_MISSING, f"未知的模型链用途：{scope}")

    async def save_chain(
        self, model_ids: Sequence[int], scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        """Replace one scope's chain with `model_ids`, in that order.

        No verification gate: a model that is switched off or never tested can
        be saved, and the page shows its state honestly. The refusal that used
        to live here made a temporarily unreachable endpoint into a
        configuration that could not be written at all, and the check it
        performed (address, key, model name exist) is already what the
        「测试」 button reports per row.
        """
        self._require_scope(scope)
        cleaned: list[int] = []
        for raw in model_ids:
            model_id = int(raw)
            if model_id in cleaned:
                raise AiError(
                    AI_CHAIN_DUPLICATE, "模型里同一个模型只能出现一次"
                )
            cleaned.append(model_id)
        for model_id in cleaned:
            if await self._database.get_ai_provider_model(model_id) is None:
                raise AiError(AI_MODEL_NOT_FOUND, f"模型 {model_id} 不存在")
        return await self._database.save_ai_model_chain(cleaned, scope)

    async def append_to_chain(
        self, model_id: int, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        ids = [entry.model.model_id for entry in await self.chain(scope)]
        return await self.save_chain(self.chain_order(ids, 'append', model_id), scope)

    async def remove_from_chain(
        self, model_id: int, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        ids = [entry.model.model_id for entry in await self.chain(scope)]
        return await self.save_chain(self.chain_order(ids, 'remove', model_id), scope)

    async def set_chain_primary(
        self, model_id: int, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        """Make one model the primary, keeping the rest in order behind it.

        The AstrBot-style move: 「设为主力」 on a row, rather than dragging it to
        the top of a list. Adding a model that is not in the chain yet appends
        it *and* promotes it, because 「主力」 is the reason it was ticked.
        """
        ids = [entry.model.model_id for entry in await self.chain(scope)]
        return await self.save_chain(self.chain_order(ids, 'primary', model_id), scope)

    async def shift_chain(
        self, model_id: int, delta: int, scope: str = CHAIN_SCOPE_DEFAULT
    ) -> tuple[AiModelChainEntry, ...]:
        """Move one entry by `delta` positions, clamped to the ends.

        Buttons rather than drag-and-drop: the repository's settings forms are
        plain HTML posts, and an ordered list is exactly the shape a form can
        carry without a second source of truth in the browser.
        """
        ids = [entry.model.model_id for entry in await self.chain(scope)]
        return await self.save_chain(self.chain_order(ids, 'shift', model_id, delta), scope)

    @staticmethod
    def chain_order(model_ids, action, model_id, delta=0):
        """Apply the shared primary/append/remove/clamped-shift ordering rule."""
        ids = list(model_ids)
        if action in ('remove', 'shift') and model_id not in ids:
            raise AiError(AI_CHAIN_ENTRY_MISSING, "该模型不在模型列表里")
        if action == 'remove':
            ids.remove(model_id)
        elif action == 'shift':
            index = ids.index(model_id)
            target = max(0, min(len(ids) - 1, index + delta))
            ids.insert(target, ids.pop(index))
        elif action == 'primary':
            ids = [model_id] + [mid for mid in ids if mid != model_id]
        elif model_id not in ids:
            ids.append(model_id)
        return tuple(ids)

    # ------------------------------------------------------------------
    #  Verification
    # ------------------------------------------------------------------
    async def verify_model(self, model_id: int) -> AiVerification:
        """Prove one `(provider, model)` can answer, and record the result.

        Answers rather than raises: 「验证失败」 is an outcome the page reports
        next to the model, including for a request that never reached anyone
        (`AI_UNREACHABLE`) or that answered something unparseable
        (`AI_BAD_RESPONSE`). Both are stored so the row can show its state
        without the page re-running the request; since R31 they no longer block
        saving a chain, which is what makes an endpoint that is temporarily
        down configurable.
        """
        model = await self._database.get_ai_provider_model(model_id)
        if model is None:
            raise AiError(AI_MODEL_NOT_FOUND, f"模型 {model_id} 不存在")
        provider = await self._database.get_ai_provider(model.provider_id)
        if provider is None:
            raise AiError(AI_PROVIDER_NOT_FOUND, "模型所属的供应商不存在")
        return await self.verify_captured(provider, model)

    async def verify_captured(self, provider, model, key_envelopes=None, *, operation_id=None) -> AiVerification:
        """Verify an admitted configuration; late results cannot touch its replacement."""
        model_id = model.model_id
        #: What we requested, when the failure knows (endpoint and model).
        hint: str | None = None
        try:
            answer = await self._ask(
                provider,
                model,
                VERIFY_MESSAGES,
                # The parameters the real request would send, and no others:
                # a check that forces `temperature` would fail exactly the
                # models this rewrite exists to support.
                params=provider.default_params.merged(model.params),
                # A failed check must not park the key. Parking is a rotation
                # rule for the packing path -- 「别再撞同一把坏 Key」 -- but here the
                # operator is looking at the answer, and a cooldown would turn
                # the second click from 「鉴权失败」 into 「没有可用的 Key」, hiding
                # the reason they are trying to read.
                park_key_faults=False,
                key_envelopes=key_envelopes,
            )
        except AiError as exc:
            hint = getattr(exc, "hint", None)
            result = AiVerification(ok=False, code=exc.code, message=exc.public_message)
        else:
            try:
                extract_json_object(answer.text)
            except AiError as exc:
                hint = getattr(exc, "hint", None)
                result = AiVerification(ok=False, code=exc.code, message=exc.public_message)
            else:
                result = AiVerification(ok=True, code=AI_VERIFY_OK,
                    message=f"验证通过（{answer.provider_name} / {answer.model_name}）")
        stored = await self._database.mark_ai_model_verified(
            model_id, ok=result.ok,
            error=None
            if result.ok
            else f"{result.code}: {hint}"
            if (operation_id and hint)
            else (result.code if operation_id else f'{result.code}: {result.message}'),
            expected=model, provider=provider, operation_id=operation_id,
        )
        if not stored:
            return AiVerification(ok=False, code=AI_CONFIGURATION_CHANGED,
                message='验证期间 AI 配置已变更；此结果未写入当前配置，请核对后重新验证')
        return result

    # ------------------------------------------------------------------
    #  Running a request
    # ------------------------------------------------------------------
    async def stream_enabled(self) -> bool:
        """Whether path requests should use the streaming transport.

        Read from the path settings rather than passed in by every caller: it is
        one operator preference for one kind of request, and threading it from
        the web layer down to the HTTP client would put the same lookup in four
        places. The value is a transport detail only -- `_ask` ignores it when it
        builds the request body, and nothing about the answer changes.
        """
        reader = getattr(self._archive_settings, "ai_stream", None)
        if reader is None:
            return False
        return bool(await reader())

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        validate: Callable[[str], object] | None = None,
        stream: bool | None = None,
        scope: str = CHAIN_SCOPE_ARCHIVE_PATH,
    ) -> AiAnswer:
        """Ask the chain, primary first, and return the first usable answer.

        A chain entry that is switched off is skipped silently -- it is in the
        list because it was configured, and disabling it is how the operator
        takes it out of rotation without deleting it. Any failure at all moves
        to the next entry: the caller wants a path, not a diagnosis of the
        first model that stumbled.

        `validate` is the caller's own acceptance test -- for the path feature,
        「这段文字能解析成一条合法路径吗」. It is a parameter rather than a
        second loop in the caller because an answer that is valid HTTP but
        useless prose must walk the chain exactly like a timeout does: 「返回非法
        JSON 也算失败」 (proposal §7) means the *next model* gets the question,
        and only `complete` knows which model is next.

        `scope` selects which chain answers: the archive-path feature keeps its
        own list, everything else falls back to the global default. It defaults
        to `archive_path` because that is what every pre-existing caller wants,
        and a feature that needs the default chain passes it explicitly rather
        than getting it by omission.
        """
        label = CHAIN_SCOPE_LABELS.get(scope, scope)
        chain = await self.effective_chain(scope)
        if not chain:
            raise AiError(
                AI_CHAIN_EMPTY,
                f"{label}：还没有配置 AI 模型，请到「设置 → AI 供应商」"
                "添加一个供应商与模型",
            )
        # Resolved once per call, not once per attempt: the answer must not
        # change shape halfway down the fallback chain, and one settings read per
        # book is one more than the question needs.
        if stream is None:
            stream = await self.stream_enabled()
        failures: list[str] = []
        for entry in chain:
            if not entry.provider.enabled or not entry.model.enabled:
                continue
            try:
                answer = await self._ask(
                    entry.provider,
                    entry.model,
                    messages,
                    stream=stream,
                )
                if validate is not None:
                    validate(answer.text)
            except AiError as exc:
                failures.append(
                    f"{entry.provider.name}/{entry.model.name}：{exc.public_message}"
                )
                logging.getLogger(__name__).warning(
                    "ai_model_failed",
                    extra={
                        "error_code": exc.code,
                        "scope": scope,
                        "provider_id": entry.provider.provider_id,
                        "model": entry.model.name,
                    },
                )
                continue
            return answer
        if not failures:
            raise AiError(
                AI_CHAIN_EMPTY,
                f"{label}：AI 模型里的模型都已停用，"
                "请到「设置 → AI 供应商」启用至少一个",
            )
        # The wording is part of the contract (requirement A4): a caller that
        # configured its own list must be told the failure did not fall back to
        # the global default, because that is what 「全部失败也不回退」 means and
        # an operator debugging a path needs to see it.
        raise AiError(
            AI_CHAIN_UNAVAILABLE,
            f"{label}：配置的 {len(failures)} 个模型都失败"
            "（未回退全局默认）：" + "；".join(failures[:3]),
        )

    async def _ask(
        self,
        provider: AiProvider,
        model: AiProviderModel,
        messages: Sequence[dict[str, str]],
        *,
        params: AiRequestParams | None = None,
        stream: bool = False,
        park_key_faults: bool = True,
        key_envelopes=None,
    ) -> AiAnswer:
        """One request through one provider/model, rotating its keys.

        A key that is refused (`key_fault`) is parked for its cooldown and the
        next key is tried; anything else is handed back to the caller, which
        decides whether that means 「下一把 Key」 (a 429 that was not flagged, a
        timeout) or 「下一个模型」.

        `params` defaults to what this (provider, model) pair configured, so a
        caller that only wants to ask a question does not have to know that
        request parameters exist.
        """
        if key_envelopes is not None:
            key_envelopes = self.rotate_keys(provider.provider_id, list(key_envelopes))
        envelopes = dict((key.key_id, cipher) for key, cipher in key_envelopes) if key_envelopes is not None else None
        keys = [key for key, _ in key_envelopes] if key_envelopes is not None else await self._ordered_keys(provider.provider_id)
        if not keys:
            raise AiError(
                AI_NO_KEY, f"供应商「{provider.name}」没有可用的 API Key"
            )
        last: AiError | None = None
        for key in keys:
            plaintext = (await self._decrypt_key(envelopes[key.key_id]) if envelopes is not None
                         else await self._key_plaintext(key.key_id, expected=key, provider=provider))
            if not plaintext:
                continue
            client = self._client_factory(
                self._http,
                base_url=provider.base_url,
                api_key=plaintext,
                model=model.name,
                timeout_seconds=provider.timeout_seconds,
                max_retries=provider.max_retries,
                extra_headers=provider.custom_headers,
            )
            try:
                text = await client.complete(
                    messages,
                    params=(
                        params
                        if params is not None
                        else provider.default_params.merged(model.params)
                    ),
                    stream=stream,
                )
            except AiClientError as exc:
                last = exc
                if exc.key_fault and park_key_faults:
                    await self._database.record_ai_key_failure(
                        key.key_id, cooldown_minutes=KEY_COOLDOWN_MINUTES, expected=key, provider=provider
                    )
                continue
            await self._database.mark_ai_key_used(key.key_id, expected=key, provider=provider)
            return AiAnswer(
                text=text,
                provider_id=provider.provider_id,
                provider_name=provider.name,
                model_name=model.name,
                key_id=key.key_id,
            )
        raise last or AiError(
            AI_NO_KEY, f"供应商「{provider.name}」没有可用的 API Key"
        )


__all__ = [
    "MAX_DISCOVERED_MODELS",
    "VERIFY_MESSAGES",
    "AiProviderService",
    "extract_json_object",
]
