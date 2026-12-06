"""DTO -> JSON mapping for `/api/v1`.

Serialisation lives here rather than inline in the route functions so a field
has one definition. Every state-bearing payload carries the resolved
``label``/``tone``/``live`` alongside the raw ``code``: the browser then renders
vocabulary without a second lookup, and a state can never appear translated on
one screen and raw on another.
"""

from __future__ import annotations

from app.review.models import editable_metadata_field
from app.conversion.comicinfo import field_writes_archive

import json
from typing import Any

from app.ai.models import PROVIDER_CODE_LABELS
from app.downloads.models import (
    CONVERSION_STATE_RUNNING,
    OPEN_DOWNLOAD_STATES,
)
from app.api.status import (
    candidate_flag_hint,
    candidate_flag_views,
    downloaded_pack_view,
    actor_view,
    attention_view,
    connection_view,
    metadata_source_view,
    provider_label,
    queue_group_view,
    review_action_view,
    rule_action_view,
    status_view,
    toggle_view,
    log_level_view,
    ai_verification_view,
)
from app.review.models import (
    REVIEW_AUTO_APPROVE,
    REVIEW_AUTO_REJECT,
    REVIEW_LOCK_METADATA,
    REVIEW_METADATA_RULE,
    REVIEW_REJECT,
    REVIEWABLE_STATUSES,
    STATUS_NEEDS_INFO,
    STATUS_REJECTED,
    field_label,
)
from app.thumbnails import THUMBNAIL_VARIANT_CARD, identity_hash


def status_payload(code: str | None) -> dict[str, Any]:
    """Full status descriptor for a state code."""
    return status_view(code).to_payload()


def _attention_payload(reason: str | None) -> dict[str, Any] | None:
    """What the operator has to do about a job, or null if nothing."""
    view = attention_view(reason)
    return view.to_payload() if view is not None else None


def queue_group_payload(group: str, jobs: list[dict[str, Any]]) -> dict[str, Any]:
    """One queue section with its heading and its own rows.

    The count comes from the section's own list rather than being passed in, so
    a heading cannot claim a number the rows below it do not add up to.
    """
    view = queue_group_view(group)
    return {
        "group": view.to_payload(),
        "count": len(jobs),
        "jobs": jobs,
    }


def candidate_summary(item: Any) -> dict[str, Any]:
    """A candidate as it appears in a list or grid.

    Deliberately excludes messages and metadata history: this shape backs the
    candidate grid, where a page of 50 would otherwise pull hundreds of rows
    the view never renders.
    """
    return {
        "candidate_id": item.candidate_id,
        "work_id": item.work_id,
        "revision": item.revision,
        "status": status_payload(item.status),
        "filter_result": item.filter_result,
        "filter_reason": item.filter_reason,
        # Only when it explains something; see `filter_note`.
        "filter_note": filter_note(
            item.status, item.filter_result, item.filter_reason
        ),
        "title": item.title,
        # The name the page shows when `title` is still None: the gallery id,
        # or the candidate id (R62). Sent rather than left for the client to
        # reconstruct, because the rule is shared with the table and the card.
        "display_title": item.display_title,
        "artist": item.artist,
        "category": item.category,
        "language": item.language,
        "tags": _split_tags(item.tags),
        "raw_tags": _split_tags(item.raw_tags),
        "message_count": item.message_count,
        "updated_at": item.updated_at,
        "ex_gid": item.ex_gid,
        "ex_gallery_token": item.ex_gallery_token,
        # The quality flags (R59). A raw `ex_gid` of None is already in the
        # payload, but a client would have to know that None means「this work
        # cannot be deduplicated or auto-decided」; `has_gallery` states it and
        # the resolved view and its sentence are the same ones the page renders.
        "has_gallery": item.ex_gid is not None,
        "warnings": [
            view.to_payload() for view in candidate_flag_views(item)
        ],
        "warning_hint": candidate_flag_hint(item),
        "cover": _cover(getattr(item, "thumb_url", None)),
        # Which review actions this candidate can still take, decided here
        # rather than in the template: the grid, the list and a JSON client all
        # need the same answer, and a page that re-derived it from the status
        # would be a second copy of `REVIEWABLE_STATUSES`.
        #
        # Downloadability is deliberately *not* folded in. It takes routing the
        # candidate's sources, which is a per-candidate read this shape exists
        # to avoid for a page of fifty; an unroutable approval fails loudly at
        # the point of action instead.
        "actions": {
            "approve": item.status in REVIEWABLE_STATUSES,
            "reject": item.status in REVIEWABLE_STATUSES,
        },
        # The detail page is the one destination for a candidate at any stage,
        # so the list hands the client the link instead of each caller
        # rebuilding it.
        "href": f"/works/{item.candidate_id}",
    }


def _cover(thumb_url: str | None) -> dict[str, Any] | None:
    """The proxied cover URL for a candidate, or ``None`` when there is none.

    The upstream URL is *not* returned. Pointing an ``<img>`` at ExHentai's CDN
    would tell that host every cover this deployment renders and would break
    the moment they refuse the hotlink; the digest is derived here so the
    client only ever talks to us. It is derivable without a fetch because the
    hash covers the source identity, not the rendered bytes.
    """
    cleaned = (thumb_url or "").strip()
    if not cleaned:
        return None
    digest = identity_hash(cleaned, THUMBNAIL_VARIANT_CARD)
    return {
        "url": f"/api/v1/thumbnails/{digest}",
        "hash": digest,
    }


def _split_tags(raw: str | None) -> list[str]:
    """Split a stored comma-joined tag string into a list.

    Tags are persisted as one delimited string; returning a list means the
    interface does not re-implement the split (and its whitespace handling)
    in JavaScript.
    """
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def metadata_entry(entry: Any) -> dict[str, Any]:
    """One metadata field value with its provenance.

    ``value_source`` and ``is_manual`` are exposed because the review UI has to
    show where a value came from -- an operator override must be visually
    distinct from a value ExHentai supplied. ``is_locked`` is the third state:
    a value that came from ExHentai but which the operator has pinned, so a
    re-scrape leaves it alone.

    ``source`` carries the resolved label beside the raw code for the same reason
    every other state does: the drawer renders provenance in JavaScript, and a
    lookup table there would be a second vocabulary to keep in step with
    `app/api/status.py`.
    """
    return {
        "field_name": entry.field_name,
        "field_label": field_label(entry.field_name),
        "editable": editable_metadata_field(entry.field_name),
        "archive_field": field_writes_archive(entry.field_name),
        "field_value": entry.field_value,
        "value_source": entry.value_source,
        "source": metadata_source_view(entry.value_source).to_payload(),
        "confidence": entry.confidence,
        "is_manual": entry.is_manual,
        "is_locked": bool(getattr(entry, "is_locked", False)),
        "created_at": entry.created_at,
    }


def _review_reason(action: str, details: Any) -> str | None:
    """The one line explaining why an audit entry happened, or None.

    Composed here, beside `_torrent_detail`, for the same reason that one is: the
    timeline renders it in Jinja and the page's script re-renders it after a
    poll, so a format built twice would be two formats. The words are a sentence
    about a past event, not a state label -- states in this payload arrive as
    `StatusView`s from `app/api/status.py` and nothing here spells one out.

    An entry with nothing to explain returns None rather than an empty string:
    the timeline then omits the line instead of rendering a blank one.
    """
    if not isinstance(details, dict):
        return None
    explicit = details.get("note") or details.get("reason")
    if explicit:
        return str(explicit)
    if action in (REVIEW_AUTO_APPROVE, REVIEW_AUTO_REJECT):
        name = details.get("rule_name")
        return f"命中规则「{name}」" if name else None
    field = details.get("field")
    if not field:
        return None
    if action == REVIEW_LOCK_METADATA:
        return f"{field_label(str(field))}{'已锁定' if details.get('locked') else '已解锁'}"
    value = details.get("value")
    if value in (None, ""):
        return field_label(str(field))
    return f"{field_label(str(field))}：{value}"


def review_action(entry: Any) -> dict[str, Any]:
    """One audit-trail entry, for the detail page timeline.

    The raw `action` and `operator_name` stay, because a client that stores or
    groups entries needs the codes; `action_view` and `actor` carry the resolved
    vocabulary beside them. `actor` is the answer to「谁决定的」-- an operator, a
    rule or the system -- which the stored name alone does not give, since it
    holds a login for a person and a reserved word otherwise.
    """
    details = entry.details if isinstance(entry.details, dict) else {}
    return {
        "action": entry.action,
        "action_view": review_action_view(entry.action).to_payload(),
        "operator_name": entry.operator_name,
        "actor": actor_view(entry.operator_name).to_payload(),
        "reason": _review_reason(entry.action, entry.details),
        "details": entry.details,
        # The automatic-rule explanation, lifted to the top level as well. It is
        # already inside `details`, but a client rendering「命中了哪一条条件」
        # should not have to know which action happens to write which keys:
        # `conditions` is the per-condition verdict and the dsl that produced
        # it, `metadata` the values the rule read when it decided.
        "conditions": details.get("conditions"),
        "metadata": details.get("metadata"),
        "created_at": entry.created_at,
    }


#: The three things that can set a candidate's filter verdict, mapped to the
#: audit verb each leaves behind and the word for it. Ordered by how the verdict
#: is reached, but which one *explains this row* is decided by recency, not by
#: this order: `_FILTER_ORIGIN_ACTIONS` is only the lookup table.
_FILTER_ORIGIN_ACTIONS: tuple[tuple[str, str], ...] = (
    (REVIEW_AUTO_REJECT, "自动规则"),
    (REVIEW_REJECT, "人工"),
    (REVIEW_METADATA_RULE, "来源元数据规则"),
)

#: Statuses whose 「为什么」 is the answer rather than noise. A rejected or
#: needs-info row must say why even when its filter result is unremarkable.
_EXPLAINED_STATUSES: frozenset[str] = frozenset(
    {STATUS_REJECTED, STATUS_NEEDS_INFO}
)


def explains_filter(status: str | None, filter_result: str | None) -> bool:
    """Whether a row's filter verdict has anything worth saying.

    True for a rejected or needs-info candidate, and for any filter result that
    is not a plain accept. Every accepted row carries a reason like 「包含
    Exhentai 画廊链接」; a line that appears on every row is not an explanation.
    """
    return status in _EXPLAINED_STATUSES or (
        filter_result is not None and filter_result != "ACCEPT"
    )


def filter_note(
    status: str | None,
    filter_result: str | None,
    filter_reason: str | None,
) -> str | None:
    """The one-line 「为什么」 a list row shows, or None when there is none."""
    if not filter_reason or not explains_filter(status, filter_result):
        return None
    return str(filter_reason)


def filter_origin(
    actions: Any, status: str | None, filter_result: str | None
) -> str | None:
    """Which of the three paths last set this candidate's filter verdict.

    A rejection arrives three ways -- an automatic rule, an operator, or a
    source's own metadata rules during enrichment -- and the operator asked to
    see which. Read from the audit trail, newest first, so it is right for rows
    written before the feature existed; `None` when there is nothing to explain.
    """
    if not explains_filter(status, filter_result):
        return None
    for entry in actions or ():
        for action, label in _FILTER_ORIGIN_ACTIONS:
            if entry.action == action:
                return label
    return None


def _kib(value: int) -> str:
    """A byte rate as whole KiB/s. Fractions of a KiB are noise at this size."""
    return f"{int(value) // 1024} KiB/s"


def _torrent_detail(job: Any) -> str | None:
    """The one-line transfer summary, or ``None`` when there is nothing to say.

    Composed here rather than in the template because the activity page patches
    this text in place on every poll: built in Jinja *and* in JavaScript it would
    be two formats that drift, which is the duplication this refactor removes.
    It carries no state label -- those come from ``status_view`` -- only numbers
    and their units.
    """
    parts: list[str] = []
    if job.is_waiting_for_peers:
        parts.append(f"{job.progress_percent}%")
        parts.append(f"做种者 {job.num_seeds}")
        if job.download_speed:
            parts.append(f"↓{_kib(job.download_speed)}")
        if job.eta_seconds is not None:
            parts.append(f"剩 {job.eta_seconds // 60} 分")
    if not parts:
        return None
    return " · ".join(parts)


def job_summary(job: Any) -> dict[str, Any]:
    """A download or packaging task as the activity view needs it.

    The computed properties (`progress_percent`, `is_retryable`, ...) are
    included rather than left to the client: they encode real policy, such as a
    stalled torrent not being a failure, and duplicating that logic in
    JavaScript is how the two would disagree.
    """
    return {
        "job_id": job.job_id,
        "task_id": job.task_id,
        "revision": job.revision,
        "generation": job.generation,
        "attempt_id": job.attempt_id,
        "pending_operation": job.pending_operation,
        "candidate_id": job.candidate_id,
        # The work's name, resolved the same way every other list resolves it
        # (R81). `title` is `None` for a candidate still in 待补充; the row shows
        # `display_title`, which falls back to `#<gid>` / `候选 #<id>`.
        "title": job.title,
        "display_title": job.display_title,
        "provider": {
            "code": job.provider,
            "label": provider_label(job.provider),
        },
        "state": status_payload(job.state),
        "attempt_count": job.attempt_count,
        "error_code": job.error_code,
        "error_message": job.error_message,
        # Which of the four queue sections the row belongs in, and why the
        # operator is needed if they are. Decided in Python because「停滞的种子
        # 不是失败」is policy, and a client that regrouped rows itself would be
        # free to disagree with the count in the group heading.
        "group": job.queue_group,
        "attention": _attention_payload(job.attention_reason),
        # Reserved for a badge that explains something the lifecycle state
        # cannot; no row note exists now that seeding is outside the job.
        "note": None,
        "priority": job.priority,
        "artifact_path": job.artifact_path,
        "artifact_size": job.artifact_size,
        "artifact_cbz_path": job.artifact_cbz_path,
        "progress_percent": job.progress_percent,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "actions": {
            "retry": job.is_retryable,
            "pause": job.is_pausable,
            "resume": job.state == "PAUSED",
            "cancel": job.is_cancellable,
            # R104: the job stopped on a question only a person can answer.
            "confirm_pages": bool(job.page_count_wait),
            # R127: Telegraph jobs can accept the real page count, whether
            # the job is parked at the question or already failed on it.
            "ignore_pages": bool(
                getattr(job, "provider", "") == "TELEGRAPH"
                and (
                    job.page_count_wait
                    or (
                        getattr(job, "state", "") == "FAILED"
                        and str(getattr(job, "error_code", "") or "").startswith(
                            "TELEGRAPH_PAGE_COUNT"
                        )
                    )
                )
            ),
            # R108: a stop that never confirmed can be released by hand.
            "release": job.state == "STOPPING",
        },
        # The two numbers the question is about, so a row can print them.
        "page_count": job.page_count_wait,
        "torrent": {
            "waiting_for_peers": job.is_waiting_for_peers,
            "already_in_client": job.was_already_in_client,
            "upload_speed": job.upload_speed,
            "download_speed": job.download_speed,
            "num_seeds": job.num_seeds,
            "eta_seconds": job.eta_seconds,
            "state": job.torrent_state,
            # Minutes without progress. `None` means「not stalled」rather than
            # zero, so the interface can stay silent instead of showing「0 分钟」.
            "stalled_minutes": job.stalled_minutes,
            # The rendered line the queue shows under the job id. `None` when
            # the job is not a live transfer, so the row has nothing to print.
            "detail": _torrent_detail(job),
        },
        "href": f"/works/{job.candidate_id}",
    }


def downloaded_work(work: Any) -> dict[str, Any]:
    """One downloaded work as the 已下载内容 page and its endpoint show it.

    `pack` is resolved here rather than in the template for the reason every
    other badge is: the grid, the list and a JSON client must describe a book
    identically, and a page that decided「已打包」for itself could pair one
    state's word with another's colour.

    `actions` is policy, and it belongs beside the state it is derived from. The
    rules, each earned:

    * **repack** needs an archive to unpack, which every row here has by
      construction -- so it is offered on an unpacked book (as 打包) and on a
      packaged one (as 重新打包). It is withheld only while the packer holds the
      row.
    * **remove** and **redownload** are withheld while anything is in flight,
      because both would race the worker that owns the job.
    * **rename** needs a CBZ to move; an unpacked work has no published file
      whose name could be changed.
    """
    in_flight = work.state in OPEN_DOWNLOAD_STATES
    packing = work.pack_state == CONVERSION_STATE_RUNNING
    return {
        "candidate_id": work.candidate_id,
        "work_id": work.work_id,
        "revision": work.revision,
        "job_id": work.job_id,
        "provider": {
            "code": work.provider,
            "label": provider_label(work.provider),
        },
        "state": status_payload(work.state),
        "pack": downloaded_pack_view(
            has_cbz=work.is_packaged, pack_state=work.pack_state
        ).to_payload(),
        "pack_job_id": work.pack_job_id,
        "pack_error_message": work.pack_error_message,
        # Why this work was flagged, when it was. Same rule as the candidate
        # list: silence unless it explains something.
        "filter_result": work.filter_result,
        "filter_reason": work.filter_reason,
        "filter_note": filter_note(
            None, work.filter_result, work.filter_reason
        ),
        "title": work.title,
        "artist": work.artist,
        "category": work.category,
        "language": work.language,
        # Split the same way the candidate payload splits them, so a card and
        # a JSON client read one tag list rather than two spellings of it.
        "tags": _split_tags(work.tags),
        "raw_tags": _split_tags(work.raw_tags),
        "archive_path": work.archive_path,
        "archive_size": work.archive_size,
        "cbz_path": work.cbz_path,
        "cbz_size": work.cbz_size,
        "page_count": work.page_count,
        # Present only once the operator has moved the book, and the reason a
        # later repack lands on their path rather than a re-derived one.
        "library_relative_path": work.library_relative_path,
        # Whether the path on this row was decided by the model. Resolved here,
        # not in the template, for the same reason every badge is: the grid, the
        # list and a JSON client must describe a book identically.
        "is_ai": bool(
            getattr(work, "ai_relative_path", None)
            and work.ai_relative_path == work.archive_relative_path
        ),
        # Where the *next* pack will put this book, which is a different question
        # from `cbz_path` -- where the last one put it. Both are sent so a client
        # can show a pending move before it happens.
        "archive_path_pin": (
            {
                "relative_path": work.pinned_path,
                # Whether an operator typed it. A computed path may be
                # recomputed by the next batch; a typed one may not, and an
                # interface offering 「恢复模板计算」 has to know which it is.
                "is_manual": work.pinned_is_manual,
            }
            if work.pinned_path
            else None
        ),
        "cover": _cover(getattr(work, "thumb_url", None)),
        "updated_at": work.updated_at,
        "actions": {
            "repack": not packing,
            "remove": not in_flight and not packing,
            "redownload": not in_flight and not packing,
            "rename": work.is_packaged and not packing,
        },
        # The one detail page for a work at any stage, handed over rather than
        # rebuilt by each caller.
        "href": f"/works/{work.candidate_id}",
    }


def provider_connection(status: Any) -> dict[str, Any]:
    """One external connection's health."""
    view = connection_view(status.state)
    return {
        "state": view.to_payload(),
        "configured": status.configured,
        "identity": status.identity,
        "error": status.error,
    }


def telegram_user_connection(account: Any) -> dict[str, Any]:
    """The MTProto account's health, plus the pending login's phone.

    `phone` is the number the operator typed on the login form, echoed so the
    verification step can name where the code went. Nothing else about the
    account leaves the server: the session string is a full account credential
    and never appears in a payload or a page.
    """
    view = connection_view(account.state)
    return {
        "state": view.to_payload(),
        "configured": account.configured,
        "identity": account.identity,
        "error": account.error,
        "phone": account.phone,
        # Resolved here rather than in the template: whether the login form is
        # asking for a code or for a password is a fact about the state, and a
        # template comparing raw state strings would be a second reader of the
        # vocabulary.
        "awaiting_code": account.state == "awaiting_code",
        "awaiting_password": account.state == "awaiting_password",
    }


def connection_snapshot(snapshot: Any) -> dict[str, Any]:
    return {
        "telegram": provider_connection(snapshot.telegram),
        "exhentai": provider_connection(snapshot.exhentai),
        "telegram_user": telegram_user_connection(snapshot.telegram_user),
    }


def telegram_source(source: Any) -> dict[str, Any]:
    """One configured Telegram source, filters included.

    Nothing here is a secret: the bot token lives in the credential store and a
    chat id is not one. The filter lists are returned as arrays rather than the
    comma-joined text the form submits, so a client never has to re-parse what
    the database already stores structured.

    `enabled` stays beside `enablement` because the two answer different
    questions: the form's checkbox needs the boolean, the row's badge needs the
    words, and having the words come from `toggle_view` is what keeps 「已停用」
    out of the template.
    """
    return {
        "source_id": source.source_id,
        "revision": source.revision,
        "account_id": source.account_id,
        "account_label": source.account_label,
        "account_kind": source.account_kind,
        "source_type": source.source_type,
        "chat_id": source.chat_id,
        "display_name": source.display_name,
        "enabled": source.enabled,
        "enablement": toggle_view(source.enabled).to_payload(),
        "allowed_archive_formats": list(source.allowed_archive_formats),
        "max_attachment_size_mb": source.max_attachment_size_mb,
        "required_tags": list(source.required_tags),
        "forbidden_tags": list(source.forbidden_tags),
        "allowed_languages": list(source.allowed_languages),
        "allowed_categories": list(source.allowed_categories),
        "min_rating": source.min_rating,
    }


def auto_approval_rule(rule: Any) -> dict[str, Any]:
    """One automatic-approval rule, with both its AST and its rendered text.

    Both forms travel: the editor rebuilds its condition groups from `condition`,
    while `dsl` is the non-executable rendering an operator reads to confirm the
    rule says what they meant. Rendering it in the browser instead would put a
    second DSL writer next to `render_rule_dsl`.
    """
    return {
        "rule_id": rule.rule_id,
        "rule_uuid": rule.rule_uuid,
        "revision": rule.version,
        "name": rule.name,
        "enabled": rule.enabled,
        "enablement": toggle_view(rule.enabled).to_payload(),
        "priority": rule.priority,
        "version": rule.version,
        "condition": rule.condition,
        "dsl": rule.dsl_snapshot,
        "case_sensitive": rule.case_sensitive,
        "action": rule.action,
        "action_view": rule_action_view(rule.action).to_payload(),
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def archive_path_rule(rule: Any) -> dict[str, Any]:
    """One archive-path routing rule, with its template and both AST forms.

    `condition` is what the editor rebuilds its groups from; `dsl` is the
    rendering an operator reads; `path_template` is the layout this rule
    routes matching works into. `dsl` travels stored rather than recomputed so
    the browser never acts as a second DSL writer.
    """
    return {
        "rule_id": rule.rule_id,
        "rule_uuid": rule.rule_uuid,
        "revision": rule.version,
        "name": rule.name,
        "enabled": rule.enabled,
        "enablement": toggle_view(rule.enabled).to_payload(),
        "priority": rule.priority,
        "version": rule.version,
        "condition": rule.condition,
        "dsl": rule.dsl_snapshot,
        "path_template": rule.path_template,
        "case_sensitive": rule.case_sensitive,
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def auto_approval_dry_run(result: Any) -> dict[str, Any]:
    """What a trial run found, counts beside the sample it names."""
    return {
        "scanned": result.scanned,
        "matched": result.matched,
        "truncated": result.truncated,
        "action": result.action,
        "action_view": rule_action_view(result.action).to_payload(),
        "hits": [
            {
                "candidate_id": hit.candidate_id,
                "title": hit.title,
                "status": status_payload(hit.status),
                "href": f"/works/{hit.candidate_id}",
            }
            for hit in result.hits
        ],
    }


def ai_provider(provider: Any) -> dict[str, Any]:
    """One AI vendor endpoint. The base URL is configuration, not a secret.

    `custom_headers` and `default_params` travel as the JSON text the form
    edits rather than as parsed objects: the page has to render exactly what it
    will accept back, and a round trip through `json.dumps` here would reformat
    an operator's spacing between load and save.
    """
    return {
        "provider_id": provider.provider_id,
        "provider_uuid": provider.provider_uuid,
        "revision": provider.revision,
        "keys_revision": provider.keys_revision,
        "models_revision": provider.models_revision,
        "name": provider.name,
        "code": provider.code,
        "code_label": PROVIDER_CODE_LABELS.get(provider.code, provider.code),
        "base_url": provider.base_url,
        "timeout_seconds": provider.timeout_seconds,
        "max_retries": provider.max_retries,
        "enabled": provider.enabled,
        "enablement": toggle_view(provider.enabled).to_payload(),
        "custom_headers": params_document(provider.custom_headers),
        "default_params": params_document(
            {
                "temperature": provider.default_params.temperature,
                "max_tokens": provider.default_params.max_tokens,
                **provider.default_params.extra_body,
            }
        ),
    }


def params_document(document: dict[str, Any]) -> str:
    """A params/headers dict as the text a form shows.

    `{}` renders as the empty string so a provider without parameters shows an
    empty box (with its placeholder) instead of a pair of braces an operator
    would have to delete before typing.
    """
    if not document:
        return ""
    return json.dumps(document, ensure_ascii=False, indent=2)


def ai_provider_key(key: Any, *, usable: bool) -> dict[str, Any]:
    """One API key as the page may see it: a label and a state, never the key.

    `AiProviderKey` carries no ciphertext to begin with -- the service holds the
    only read that returns one and decrypts it for a single request -- so this
    serializer is a shape, not a filter. `usable` is resolved by the caller from
    the `usable_only` read, because 「在冷却期内」 is a comparison against the
    database's clock and computing it here from a timestamp would race that
    clock.
    """
    return {
        "key_id": key.key_id,
        "key_uuid": key.key_uuid,
        "revision": key.revision,
        "health_revision": key.health_revision,
        "provider_id": key.provider_id,
        "label": key.label,
        "enabled": key.enabled,
        "enablement": toggle_view(key.enabled).to_payload(),
        "failures": key.failures,
        "cooldown_until": key.cooldown_until,
        "usable": usable,
        "last_used_at": key.last_used_at,
        "created_at": key.created_at,
    }


def ai_provider_model(model: Any) -> dict[str, Any]:
    """One model name and its verification state."""
    return {
        "model_id": model.model_id,
        "model_uuid": model.model_uuid,
        "revision": model.revision,
        "provider_id": model.provider_id,
        "name": model.name,
        "enabled": model.enabled,
        "enablement": toggle_view(model.enabled).to_payload(),
        "verification": ai_verification_view(model.last_verify_ok).to_payload(),
        "verified": model.verified,
        "last_verified_at": model.last_verified_at,
        "last_verify_error": model.last_verify_error,
        "params": params_document(
            {
                "temperature": model.params.temperature,
                "max_tokens": model.params.max_tokens,
                **model.params.extra_body,
            }
        ),
    }


def ai_selectable_model(
    provider: Any, model: Any, *, in_chain: bool
) -> dict[str, Any]:
    """One row of the 「可以选哪个模型」 vocabulary the chain editors offer.

    Both editors (the global default on the AI tab, the archive-path override on
    the 路径 tab) are built from this shape, so the two lists cannot disagree
    about what a model is called or which provider it belongs to.
    """
    return {
        "model_id": model.model_id,
        "model_uuid": model.model_uuid,
        "provider_id": provider.provider_id,
        "provider_name": provider.name,
        "model_name": model.name,
        "label": f"{provider.name} / {model.name}",
        "enabled": model.enabled and provider.enabled,
        "in_chain": in_chain,
        "verification": ai_verification_view(model.last_verify_ok).to_payload(),
    }


def ai_chain_entry(entry: Any) -> dict[str, Any]:
    """One position in the primary/fallback chain.

    Position 0 travels as `primary` rather than as a number the template would
    have to compare: 「第 0 位是主力」 is the rule, and rendering it in one place
    is what keeps the model-chain editor from inventing its own threshold.
    """
    return {
        "position": entry.position,
        "primary": entry.is_primary,
        "scope": entry.scope,
        "provider_id": entry.provider.provider_id,
        "provider_uuid": entry.provider.provider_uuid,
        "provider_name": entry.provider.name,
        "model_id": entry.model.model_id,
        "model_uuid": entry.model.model_uuid,
        "model_name": entry.model.name,
        "label": f"{entry.provider.name} / {entry.model.name}",
    }


def archive_password(entry: Any) -> dict[str, Any]:
    """A vault entry as the page may see it -- never the password itself.

    `last_success_at` is the field that makes the list useful: it is how an
    operator tells a password that is still earning its place from one that has
    not opened anything since it was added.
    """
    return {
        "password_id": entry.password_id,
        "password_uuid": entry.password_uuid,
        "revision": entry.revision,
        "name": entry.name,
        "priority": entry.priority,
        "enabled": entry.enabled,
        "enablement": toggle_view(entry.enabled).to_payload(),
        "last_success_at": entry.last_success_at,
        "created_at": entry.created_at,
    }


def api_key_view(credential: Any | None) -> dict[str, Any]:
    """The API key's metadata -- never the secret and never its hash.

    There is at most one valid key, so this is either its row or
    ``{"configured": False}``; the template reads ``configured`` to choose
    between the generate form and the revoke form.
    """
    if credential is None:
        return {"configured": False}
    return {
        "configured": True,
        "label": credential.label,
        "public_id": credential.public_id,
        "created_at": credential.created_at,
        "last_used_at": credential.last_used_at,
    }


def tool_profile(profile: Any) -> dict[str, Any]:
    """One registered extraction tool. Operators never submit raw commands."""
    return {
        "profile_id": profile.profile_id,
        "profile_uuid": profile.profile_uuid,
        "revision": profile.revision,
        "name": profile.name,
        "backend": profile.backend,
        "kind": profile.kind,
        "executable_path": profile.executable_path,
        "supported_formats": list(profile.supported_formats),
        "timeout_seconds": profile.timeout_seconds,
        "capabilities": list(profile.capabilities),
        "enabled": profile.enabled,
        "enablement": toggle_view(profile.enabled).to_payload(),
    }


def safety_limits(limits: Any) -> dict[str, Any]:
    """The pre-extraction ceilings, keyed as the form fields that write them."""
    return {
        "max_members": limits.max_members,
        "max_total_bytes": limits.max_total_bytes,
        "max_member_bytes": limits.max_member_bytes,
        "max_compression_ratio": limits.max_compression_ratio,
        "max_depth": limits.max_depth,
    }


__all__ = [
    "api_key_view",
    "archive_password",
    "auto_approval_dry_run",
    "auto_approval_rule",
    "candidate_summary",
    "connection_snapshot",
    "explains_filter",
    "filter_note",
    "filter_origin",
    "job_summary",
    "metadata_entry",
    "downloaded_work",
    "provider_connection",
    "queue_group_payload",
    "review_action",
    "safety_limits",
    "status_payload",
    "telegram_source",
    "telegram_user_connection",
    "tool_profile",
]


def log_entry_payload(entry: Any) -> dict[str, Any]:
    """One log line for the viewer.

    The level travels as a resolved `StatusView` like every other bit of state
    vocabulary, so the page cannot pair 「错误」 with a warning's colour and the
    JSON body cannot disagree with what the tab renders. `raw` is present only
    for a line that did not parse, and the template shows it verbatim -- a
    viewer that hides what it cannot read is useless in exactly the incident
    that produced the unreadable line.
    """
    return {
        "level": log_level_view(entry.level).to_payload(),
        "timestamp": entry.timestamp,
        "logger": entry.logger,
        "event": entry.event,
        "request_id": entry.request_id,
        "job_id": entry.job_id,
        "candidate_id": entry.candidate_id,
        "error_code": entry.error_code,
        "error_message": entry.error_message,
        "exception": entry.exception,
        "raw": entry.raw,
    }
