"""Row mappers shared by the AI store and the rest of `Database` (R116).

Moved out of `database.py` when the AI catalogue became its own mixin: the mixin
needs them, `Database` still uses two of them for non-AI rows, and a mixin
importing its host module would be a cycle.
"""

from __future__ import annotations

import json
from typing import Sequence

from app.candidates.models import CandidateListItem
from app.credentials import ApiCredential
from app.downloads.models import DownloadedWork, ReArchiveCandidate
from app.ai.models import (
    AiPathSuggestion,
    AiProvider,
    AiProviderKey,
    AiProviderModel,
    AiRequestParams,
    parse_request_params,
)


_AI_PROVIDER_COLUMNS = (
    "id, name, code, base_url, timeout_seconds, max_retries, enabled, "
    "custom_headers, default_params, provider_uuid, revision, keys_revision, models_revision"
)

_AI_MODEL_COLUMNS = (
    "id, provider_id, name, enabled, last_verified_at, last_verify_ok, "
    "last_verify_error, params, model_uuid, revision"
)

def _ai_provider_from_row(row: Sequence[object]) -> AiProvider:
    """Map one `ai_providers` row onto its DTO."""

    return AiProvider(
        provider_id=int(row[0]),
        name=str(row[1]),
        code=str(row[2]),
        base_url=str(row[3]),
        timeout_seconds=int(row[4]),
        max_retries=int(row[5]),
        enabled=bool(row[6]),
        custom_headers=_json_object(row[7]),
        default_params=_params(row[8]),
        provider_uuid=str(row[9]),
        revision=int(row[10]),
        keys_revision=int(row[11]),
        models_revision=int(row[12]),
    )

def _ai_key_from_row(row: Sequence[object]) -> AiProviderKey:
    """Map one `ai_provider_keys` row onto its DTO (never the cipher)."""

    return AiProviderKey(
        key_id=int(row[0]),
        provider_id=int(row[1]),
        label=str(row[2] or ""),
        enabled=bool(row[3]),
        failures=int(row[4] or 0),
        cooldown_until=(
            str(row[5]) if row[5] is not None else None
        ),
        last_used_at=str(row[6]) if row[6] is not None else None,
        created_at=str(row[7]),
        key_uuid=str(row[8]),
        revision=int(row[9]),
        health_revision=int(row[10]),
    )

_AI_CHAIN_SELECT = (
    "SELECT ch.position, "
    "p.id, p.name, p.code, p.base_url, p.timeout_seconds, p.max_retries, "
    "p.enabled, p.custom_headers, p.default_params, p.provider_uuid, p.revision, p.keys_revision, p.models_revision, "
    "m.id, m.provider_id, m.name, m.enabled, m.last_verified_at, "
    "m.last_verify_ok, m.last_verify_error, m.params, m.model_uuid, m.revision "
    "FROM ai_model_chain ch "
    "JOIN ai_provider_models m ON m.id = ch.provider_model_id "
    "JOIN ai_providers p ON p.id = m.provider_id "
)

def _ai_model_from_row(row: Sequence[object]) -> AiProviderModel:
    """Map one `ai_provider_models` row onto its DTO.

    `last_verify_ok` stays tri-state: None (never tested) is not False (tested
    and failed), and the settings page says the two differently.
    """

    return AiProviderModel(
        model_id=int(row[0]),
        provider_id=int(row[1]),
        name=str(row[2]),
        enabled=bool(row[3]),
        last_verified_at=(
            str(row[4]) if row[4] is not None else None
        ),
        last_verify_ok=(
            None if row[5] is None else bool(row[5])
        ),
        last_verify_error=(
            str(row[6]) if row[6] is not None else None
        ),
        params=_params(row[7]),
        model_uuid=str(row[8]),
        revision=int(row[9]),
    )

def _params_document(params: AiRequestParams | None) -> dict[str, object]:
    """`AiRequestParams` as the JSON object the column stores.

    Only the set fields are written, so 「没填」 round-trips as 「没填」 rather than
    as an explicit null that a later merge would have to special-case.
    """
    document: dict[str, object] = {}
    if params is None:
        return document
    if params.temperature is not None:
        document["temperature"] = params.temperature
    if params.max_tokens is not None:
        document["max_tokens"] = params.max_tokens
    document.update(params.extra_body)
    return document

def _json_object(value: object) -> dict[str, object]:
    """A JSON column read as a dict, tolerating anything a human typed.

    The page validates before saving, so a non-object here means a row written
    by an older build or edited by hand; treating it as 「空」 keeps one bad cell
    from taking a page down.
    """
    if isinstance(value, dict):
        return dict(value)
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        decoded = json.loads(value)
    except ValueError:
        return {}
    return decoded if isinstance(decoded, dict) else {}

def _params(value: object) -> AiRequestParams:
    """A stored params column as `AiRequestParams`; unreadable means empty.

    Same reasoning as `_json_object`: the write path refuses bad JSON, so the
    read path only has to survive a value that never went through it.
    """
    try:
        return parse_request_params(value)
    except ValueError:
        return AiRequestParams()

def _ai_path_suggestion(row: Sequence[object]) -> AiPathSuggestion:
    """Map one `ai_path_suggestions` row onto its DTO."""

    return AiPathSuggestion(
        candidate_id=int(row[0]),
        fingerprint=str(row[1]),
        prompt_hash=str(row[2]),
        relative_path=str(row[3]),
        directory=str(row[4]),
        filename=str(row[5]),
        provider_id=int(row[6]) if row[6] is not None else None,
        model_name=str(row[7]),
        attempts=int(row[8]),
        created_at=str(row[9]),
        updated_at=str(row[10]),
    )

def _api_credential_from_row(row) -> ApiCredential:
    """One `api_credentials` row, in the column order every reader selects.

    Written once because four readers (lookup, active key, family revoke and the
    tests) must agree on it; a second hand-written index map is how a column
    gets swapped without anything failing loudly.
    """
    return ApiCredential(
        id=int(row[0]),
        kind=str(row[1]),
        label=str(row[2]),
        public_id=str(row[3]),
        secret_hash=str(row[4]),
        family_id=str(row[5] or ""),
        created_at=row[6],
        last_used_at=row[7],
        expires_at=int(row[8]) if row[8] is not None else None,
        revoked_at=row[9],
        rotated_from=int(row[10]) if row[10] is not None else None,
        auth_epoch=int(row[11]),
    )


def _downloaded_work(row: Sequence[object]) -> DownloadedWork:
    """Map a `_DOWNLOADED_SELECT` row onto the list DTO."""

    def text(index: int) -> str | None:
        value = row[index]
        return str(value) if value is not None else None

    def number(index: int) -> int | None:
        value = row[index]
        return int(value) if value is not None else None

    return DownloadedWork(
        candidate_id=int(row[0]),
        job_id=int(row[1]),
        provider=str(row[2]),
        state=str(row[3]),
        title=text(4),
        archive_path=text(5),
        archive_size=number(6),
        pack_job_id=number(7),
        pack_state=text(8),
        pack_error_code=text(9),
        pack_error_message=text(10),
        cbz_path=text(11),
        cbz_size=number(12),
        page_count=number(13),
        library_relative_path=text(14),
        artist=text(15),
        category=text(16),
        language=text(17),
        thumb_url=text(18),
        updated_at=str(row[19]) if row[19] is not None else "",
        pinned_path=text(20),
        pinned_is_manual=bool(row[21]) if row[21] is not None else False,
        ai_relative_path=text(22),
        tags=text(23),
        raw_tags=text(24),
        filter_result=text(25),
        filter_reason=text(26),
        work_id=text(27),
        revision=number(28),
    )


def _candidate_list_item(row: Sequence[object]) -> CandidateListItem:
    """Map a `_CANDIDATE_LIST_SELECT` row onto the list DTO."""
    return CandidateListItem(
        candidate_id=int(row[0]),
        status=str(row[1]),
        filter_result=str(row[2]),
        title=str(row[3]) if row[3] is not None else None,
        message_count=int(row[9]),
        updated_at=str(row[10]),
        ex_gid=int(row[11]) if row[11] is not None else None,
        ex_gallery_token=str(row[12]) if row[12] is not None else None,
        artist=str(row[4]) if row[4] is not None else None,
        tags=str(row[5]) if row[5] is not None else None,
        raw_tags=str(row[6]) if row[6] is not None else None,
        category=str(row[7]) if row[7] is not None else None,
        language=str(row[8]) if row[8] is not None else None,
        thumb_url=str(row[13]) if row[13] is not None else None,
        filter_reason=str(row[14]) if row[14] is not None else None,
        work_id=str(row[15]),
        revision=int(row[16]),
    )


#: one place that cannot reuse the plain column constants, so it gets its own.
def _rearchive_candidate(row: Sequence[object]) -> ReArchiveCandidate:
    """Map a `_list_rearchive_candidates_sync` row onto its DTO."""

    def text(index: int) -> str | None:
        value = row[index]
        return str(value) if value is not None else None

    return ReArchiveCandidate(
        candidate_id=int(row[0]),
        title=text(1),
        pack_state=text(2),
        cbz_path=text(3),
        library_relative_path=text(4),
        pinned_path=text(5),
        pinned_is_manual=bool(row[6]) if row[6] is not None else False,
    )
