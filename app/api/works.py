"""Unified work detail: one snapshot for one work, at any stage.

A candidate, an in-flight download and a packaged book are the same work at
three points of its life, so there is one detail payload and one page for all of
them rather than a shape and a layout per stage. `work_snapshot` is the single
assembler: `GET /api/v1/works/{id}` returns it and `GET /works/{id}` renders the
same dict, which is what stops the page and the API from disagreeing about what
a work can still do.

Three things are computed here rather than left to whoever renders it:

* **The stage** -- derived from the candidate's status and its jobs, never
  stored. A stored stage would be a fourth column to keep in step with the two
  that already answer the question.
* **What the work can still do** (`actions`) -- policy, and the page, the JSON
  client and the eventual keyboard shortcut all need the same answer. A template
  that re-derived it from the status would be a second copy of
  `REVIEWABLE_STATUSES`.
* **The timeline** -- the audit trail and the task history merged into one
  ordered list. They are one story: a rule approving a candidate and the
  download it created are cause and effect, and two lists side by side make the
  operator interleave them by reading timestamps.
"""

from __future__ import annotations

import asyncio
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, Request

from app.api import deps
from app.api.contracts import ApiError
from app.downloads.availability import eh_account_available_async
from app.review.commands import WorkCommandError, WorkCommands
from app.api.serializers import (
    filter_origin,
    job_summary,
    metadata_entry,
    review_action,
    status_payload,
)
from app.api.status import (
    STAGE_ARCHIVED,
    STAGE_CANDIDATE,
    STAGE_DOWNLOAD,
    attachment_kind_view,
    candidate_flag_hint,
    candidate_flag_views,
    is_live,
    work_stage_view,
)
from app.downloads.models import (
    CONVERSION_STATE_RUNNING,
    PROVIDER_CONVERSION,
    PROVIDER_EH_TORRENT,
    PROVIDER_EXHENTAI,
    PROVIDER_TELEGRAM_USER,
    PROVIDER_TELEGRAPH,
)
from app.conversion.naming import LibraryPathError, LibraryTemplateError
from app.review.models import (
    REQUEUEABLE_STATUSES,
    REVIEWABLE_STATUSES,
    split_metadata_entries,
)


router = APIRouter(tags=["works"])


#: Statuses that mean the pipeline has taken the work on. `DOWNLOADED` is here
#: rather than under 入库期 because a downloaded archive is not a book yet -- it
#: is packaging's input, and the operator's next action is still a task action.
_DOWNLOAD_STATUSES: frozenset[str] = frozenset(
    {"APPROVED", "PROCESSING", "DOWNLOADED", "FAILED"}
)


#: The form path that runs each source, by provider. It lives beside the
#: availability rule rather than in the template because the page and the JSON
#: client have to agree about which route a source is fetched from, and a mapping
#: written in Jinja would be a second table to keep in step with `app/main.py`.
#: `PROVIDER_CONVERSION` is absent for the reason it is absent from
#: `SUPPORTED_PROVIDERS`: packaging is not a source an operator picks.
_SOURCE_ROUTES: dict[str, str] = {
    PROVIDER_TELEGRAM_USER: "telegram-user",
    PROVIDER_EXHENTAI: "exhentai-archive",
    PROVIDER_TELEGRAPH: "telegraph",
    PROVIDER_EH_TORRENT: "torrent",
}


def _packaged_job(jobs) -> Any | None:
    """The finished packaging task, or None when nothing has been packaged.

    Read from the job's own CBZ artifact rather than from the candidate's status:
    packaging leaves the candidate in whatever state the download left it, so the
    artifact is the only thing that actually says「这本已经打好包了」.
    """
    for job in jobs:
        if job.provider == PROVIDER_CONVERSION and job.artifact_cbz_path:
            return job
    return None


def work_stage(status: str | None, jobs) -> str:
    """Which of the three stages the work is in.

    Ordered most-advanced first: a packaged work stays 入库期 even after a
    re-download puts a new task in flight, because the book on disk is what the
    operator came to the page for. Anything the review flow can still act on is
    候选期, and everything else -- a work the pipeline has taken on, or one with
    an open task -- is 下载期.
    """
    if _packaged_job(jobs) is not None:
        return STAGE_ARCHIVED
    if status in REVIEWABLE_STATUSES:
        return STAGE_CANDIDATE
    if status in _DOWNLOAD_STATUSES or jobs:
        return STAGE_DOWNLOAD
    return STAGE_CANDIDATE


def work_actions(candidate, jobs, sources: frozenset[str]) -> dict[str, Any]:
    """What this work can still do, per stage.

    `sources` is the set of providers this deployment can actually reach -- a
    button for an unconfigured qBittorrent is a button that can only fail, and
    the page has no way to know what is configured. ExHentai Archive Download is
    offered whenever the gallery is known and the account is configured, and
    never routed automatically anywhere: it spends GP, which stays an explicit
    decision.
    """
    reviewable = candidate.status in REVIEWABLE_STATUSES
    # Any provider that finished leaves an ARCHIVE artifact, and that is all
    # packaging needs as input. Testing for TELEGRAM specifically used to hide
    # the button for every other source.
    archive_ready = any(
        job.state == "COMPLETED" and job.artifact_path for job in jobs
    )
    packaged = _packaged_job(jobs)
    return {
        "approve": reviewable,
        "reject": reviewable,
        # Requeueing is what un-parks a work the operator or a rule set aside.
        # Offered only where it changes something -- a PENDING_REVIEW candidate
        # is already in the queue it would move to -- and read from
        # `REQUEUEABLE_STATUSES` so the page and the write agree. `FAILED` is in
        # that set and in no reviewable one, which is why it needs this button:
        # a work whose retry is refused has no other way back to a human.
        "requeue": candidate.status in REQUEUEABLE_STATUSES,
        # Metadata is editable at every stage on purpose: a wrong title found
        # after packaging is exactly when an operator wants to fix it, and the
        # fix is what the next re-package will read.
        "edit_metadata": True,
        "fetch_metadata": bool(candidate.ex_gid) and PROVIDER_EXHENTAI in sources,
        "convert": archive_ready and packaged is None,
        "reconvert": packaged is not None or archive_ready,
        # Offered wherever there is something to pack, including *before* the
        # first pack: setting the path is how an operator decides where a book
        # will land, and making them pack first only to move it afterwards is the
        # workflow this replaces. Withheld while the packer holds the row, since
        # it is about to write the file the form would move.
        "edit_archive_path": (archive_ready or packaged is not None)
        and not any(job.state == CONVERSION_STATE_RUNNING for job in jobs),
        "sources": _source_actions(candidate, sources),
    }


def _has_archive(candidate) -> bool:
    """Whether any source message carried an archive attachment."""
    return any(
        attachment.get("type") == "archive"
        for message in candidate.messages
        for attachment in message.attachments
    )


def _source_actions(candidate, sources: frozenset[str]) -> list[dict[str, Any]]:
    """The routes an operator can take the original archive from.

    Each entry says whether it is available and, when it is not, why -- an
    absent button leaves an operator wondering whether the source is missing or
    the page is broken, and a disabled one with a reason answers that. The
    reasons are about *this* work (no torrent hash, no gallery, no preview page),
    not about a state, so they are page copy rather than vocabulary.
    """
    entries: list[tuple[str, bool, str | None]] = [
        (
            PROVIDER_EH_TORRENT,
            bool(candidate.torrent_hash) and PROVIDER_EH_TORRENT in sources,
            None
            if candidate.torrent_hash
            else ("画廊没有可用种子" if candidate.torrent_count == 0 else "尚未拉取种子信息"),
        ),
        (
            PROVIDER_EXHENTAI,
            bool(candidate.ex_gid) and PROVIDER_EXHENTAI in sources,
            None if candidate.ex_gid else "没有关联画廊",
        ),
        (
            PROVIDER_TELEGRAPH,
            bool(candidate.preview_url) and PROVIDER_TELEGRAPH in sources,
            None if candidate.preview_url else "没有预览页",
        ),
        (
            # Offered whenever there is an attachment *and* a logged-in account,
            # at any size: MTProto has no Bot API ceiling, so the size test that
            # used to decide this is gone with the Bot route (R103).
            PROVIDER_TELEGRAM_USER,
            _has_archive(candidate) and PROVIDER_TELEGRAM_USER in sources,
            None
            if _has_archive(candidate)
            else "来源消息没有压缩附件",
        ),
    ]
    return [
        {
            "provider": status_payload(provider),
            "available": available,
            "hint": hint,
            "action": (
                f"/candidates/{candidate.candidate_id}/{_SOURCE_ROUTES[provider]}"
            ),
        }
        for provider, available, hint in entries
    ]


def work_timeline(actions, jobs) -> list[dict[str, Any]]:
    """The audit trail and the task history as one list, newest first.

    Merged rather than shown side by side because they are one story told in two
    tables: a rule that approved a candidate and the download it created are
    cause and effect, and an operator reading two lists has to interleave them
    by timestamp themselves.

    A job contributes one node carrying its current state, not one per
    transition -- the table keeps no transition history, and inventing nodes for
    states a job passed through would be a timeline that claims to know more
    than the database does. Its node also carries the job's own actions, so a
    failed task is retried where the operator finds out it failed.

    Ties keep review entries after the job they belong to: an approval and the
    job it enqueued land in the same second, and Python's sort is stable, so the
    build order below is what settles them.
    """
    nodes: list[dict[str, Any]] = []
    for job in jobs:
        payload = job_summary(job)
        nodes.append(
            {
                "kind": "JOB",
                "at": job.created_at,
                "job": payload,
                "state": payload["state"],
                "provider": payload["provider"],
                # A job's own reason to exist on the timeline is what went wrong
                # with it; a healthy task says everything through its state.
                "reason": job.error_message,
                # R128: the two numbers the question is about. The node used
                # to omit them as well, so the confirm form had nothing to
                # print and `node.page_count` raised on render.
                "page_count": payload["page_count"],
                # R128: the node borrows the summary's actions instead of
                # re-listing four of them. Re-listing is what kept the R104
                # page-count question -- and R127's 「按实际页数继续」 -- off
                # this page entirely: both flags were computed and then
                # dropped here, so the template's conditions were never true.
                "actions": payload["actions"],
            }
        )
    for entry in actions:
        payload = review_action(entry)
        nodes.append(
            {
                "kind": "REVIEW",
                "at": payload["created_at"],
                "action": payload["action_view"],
                "actor": payload["actor"],
                "operator_name": payload["operator_name"],
                "reason": payload["reason"],
                "details": payload["details"],
            }
        )
    nodes.sort(key=lambda node: node["at"] or "", reverse=True)
    return nodes


def _attachment_payload(attachment: dict[str, Any]) -> dict[str, Any]:
    """One source-message attachment, with its kind already resolved to words.

    The kind is resolved here rather than on the page because a photo and an
    archive want different things said about them -- a photo has no filename an
    operator would recognise -- and the page must not be the place where that
    decision lives.
    """
    kind = attachment.get("type")
    payload = dict(attachment)
    payload["kind"] = attachment_kind_view(kind).to_payload()
    return payload


def archive_path_view(
    work, packaged, library_path=None, *, planned=None
) -> dict[str, Any]:
    """The archive path this work will pack to, split for the form that edits it.

    The directory and the filename are separated here rather than in the template
    because the form has two fields and the split is a decision: the last segment
    is the filename, everything before it is the directory, and the `.cbz` suffix
    is not shown because the operator does not choose it. A template doing this
    with `rsplit` would be the second place that decision lived.

    Which value the form prefills depends on what the work has, and the three
    cases are three different questions:

    * **已归档成功** (`packaged` is not None): the path that was saved for it --
      the pin if there is one, else what the last pack recorded, else the
      published file's own location. Reading the pin first is what lets a path
      set before the first pack prefill the form; the other two fallbacks are
      what make it prefill at all for a book packed before anyone pinned anything.
    * **归档失败或尚未归档**: the path the *current* rules render for this book,
      passed in as `planned`. An empty form here is the defect this closes: the
      operator changed the template, opened a book to see where it would land,
      and got a blank box that told them nothing -- or worse, a stale pin from a
      pack that failed. A manual pin is the exception and keeps the form: it is a
      decision, and it is also where the next pack will really put the book, so
      showing the template's answer instead would be the one thing this field
      must never do -- lie about where the book is going.
    * **Nothing recorded and nothing planned**: empty, as before.

    `pending` is the comparison made once, server-side: a work whose pin no
    longer matches its published file has a move queued behind the next pack, and
    the page says so rather than leaving the operator to compare two paths by eye.
    """
    published = getattr(packaged, "artifact_cbz_path", None) if packaged else None
    manual = bool(getattr(work, "pinned_is_manual", False))
    relative = work.archive_relative_path if work is not None else None
    if planned is not None and packaged is None and not manual:
        relative = planned
    elif not relative and published and library_path is not None:
        # A book packed before `library_relative_path` was recorded on every pack
        # has no stored answer, and every existing installation is in that state.
        # Deriving it from the published path is what keeps the 目录 field
        # prefilled for those books -- submitting the form against an empty one
        # would move the book to the library root, which is a data move the
        # operator did not ask for.
        try:
            relative = (
                Path(published)
                .resolve()
                .relative_to(Path(library_path).resolve())
                .as_posix()
            )
        except (OSError, ValueError):
            relative = None
    # 「这条路径是 AI 定的吗」 is a pure read of the answer cache (proposal §11):
    # the row records what the model said, and this asks whether that is the path
    # on screen. An operator rename makes the two differ, so the badge turns off
    # by itself -- no column, nothing to keep in sync. `planned` is included
    # because an unarchived book shows the cached answer it will be packed to.
    ai_path = getattr(work, "ai_relative_path", None) if work is not None else None
    is_ai = bool(ai_path and relative and ai_path == relative)
    if not relative:
        return {
            "relative_path": None,
            "directory": "",
            "filename": "",
            "is_manual": False,
            "published_path": published,
            "pending": False,
            "is_ai": False,
        }
    parts = PurePosixPath(relative).parts
    return {
        "relative_path": relative,
        "directory": "/".join(parts[:-1]),
        "filename": PurePosixPath(relative).stem,
        "is_manual": bool(getattr(work, "pinned_is_manual", False)),
        "is_ai": is_ai,
        "published_path": published,
        # True when the file on disk is not where the path says it belongs, which
        # is exactly the state a repack resolves.
        "pending": bool(
            published
            and not str(published).replace("\\", "/").endswith(relative)
        ),
    }


async def planned_archive_path(
    conversion, work, packaged, candidate_id: int
) -> str | None:
    """Where the current path rules would put this book, for the form to prefill.

    Read only when there is nothing archived yet: for a book that *has* a CBZ the
    form shows that recorded path, because that is what the operator came to see
    and where the file actually is.

    Two ways this answers None, and both fall back to whatever the row already
    held rather than to an empty form: the deployment may have no conversion
    service (a half-wired app still has to render), and the work may have no
    title at all -- in which case the rules genuinely cannot name it, and showing
    the packer's `candidate-<id>` fallback would present a placeholder as the
    book's own name.

    Deliberately neither of the packer's two slower habits. It does not enrich:
    the detail page is a read, and a page load that scrapes ExHentai is a side
    effect nobody asked for. And it does not raise: an unusable path is a reason
    to leave the form as it was, not to answer the whole page with an error.
    """
    if conversion is None or work is None or packaged is not None:
        return None
    if getattr(work, "pinned_is_manual", False) and work.pinned_path:
        return None
    try:
        planned = await conversion.planned_path_for_candidate(candidate_id)
    except (LibraryPathError, LibraryTemplateError):
        return None
    return None if planned is None else planned.as_posix()


async def work_snapshot(
    database,
    candidate_id: int,
    *,
    download=None,
    conversion=None,
    sources: frozenset[str] = frozenset(),
    library_path=None,
    archived=None,
) -> dict[str, Any] | None:
    """Everything one work's detail page needs, in one read.

    Returns None when the candidate does not exist, leaving the caller to decide
    between a JSON error and an HTML 404 -- the two are the same fact reported in
    two grammars, and raising here would force one of them.
    """
    try:
        version = await WorkCommands(database).version(candidate_id)
    except WorkCommandError:
        return None
    candidate = await database.get_candidate(candidate_id)
    if candidate is None:
        return None

    from app.candidates.operations import list_operations
    from app.api.status import ingest_operation_payload
    ingest_operations = [ingest_operation_payload(operation) for operation in
                         await asyncio.to_thread(list_operations, database, candidate_id)]

    entries = await database.list_metadata(candidate_id)
    # Translated values and upstream originals are split server-side using the
    # same helper the old page used, so the two never interleave into a list
    # showing every field twice.
    primary, raw = split_metadata_entries(entries)
    actions = await database.list_review_actions(candidate_id)
    jobs = (
        await download.list_jobs_for_candidate(candidate_id)
        if download is not None
        else ()
    )
    stage = work_stage(candidate.status, jobs)
    packaged = _packaged_job(jobs)
    # The work row rather than the pin alone: it carries the pin *and* what the
    # last pack recorded, resolved in one property, so the form prefills for a
    # book nobody has pinned yet. `None` for a candidate that never downloaded,
    # which is exactly when there is no path to show.
    downloaded = await database.downloaded_work(candidate_id)
    # Computed here rather than inside `archive_path_view` because it is the one
    # part of that view that is not a pure function of the row: it reads the
    # routing rules and this work's metadata, and it is only needed for a work
    # that has nothing archived yet.
    planned = await planned_archive_path(
        conversion, downloaded, packaged, candidate_id
    )

    return {
        "candidate_id": candidate.candidate_id,
        **version,
        "status": status_payload(candidate.status),
        "stage": work_stage_view(stage).to_payload(),
        "title": candidate.title,
        "filter_result": candidate.filter_result,
        "filter_reason": candidate.filter_reason,
        # Which of the three paths produced that verdict -- 自动规则 / 人工 /
        # 来源元数据规则 -- so 「为什么被驳回」 is answerable without reading the
        # timeline (R60). None when there is nothing to explain.
        "filter_origin": filter_origin(
            actions, candidate.status, candidate.filter_result
        ),
        "ex_gid": candidate.ex_gid,
        "ex_gallery_token": candidate.ex_gallery_token,
        # Same resolved facts the candidate list carries (R59): the detail page
        # and the row must not disagree about「没有画廊 ID」.
        "has_gallery": candidate.ex_gid is not None,
        "warnings": [
            view.to_payload() for view in candidate_flag_views(candidate)
        ],
        "warning_hint": candidate_flag_hint(candidate),
        "preview_url": candidate.preview_url,
        # `None` means gdata has not answered yet, which is a different thing
        # from a gallery genuinely having no torrent; the interface needs to
        # tell「未查询」from「确认无种」.
        "torrent_count": candidate.torrent_count,
        "torrent_hash": candidate.torrent_hash,
        "magnet_url": candidate.magnet_url,
        "messages": [
            {
                "chat_title": message.chat_title,
                "message_id": message.message_id,
                "message_text": message.message_text,
                "attachments": [
                    _attachment_payload(attachment)
                    for attachment in message.attachments
                ],
                "message_date": message.message_date,
            }
            for message in candidate.messages
        ],
        "metadata": [metadata_entry(entry) for entry in primary],
        "raw_metadata": [metadata_entry(entry) for entry in raw],
        "archive_metadata": await archived.archive_metadata(candidate_id) if archived else None,
        "metadata_editor": await archived.metadata_editor(candidate_id) if archived else None,
        "timeline": work_timeline(actions, jobs),
        "ingest_operations": ingest_operations,
        "jobs": [job_summary(job) for job in jobs],
        # The packaged output, promoted out of the job list: it is what the work
        # became, and a page should not have to scan tasks to find the book.
        "archive": (
            {
                "path": packaged.artifact_cbz_path,
                "job_id": packaged.job_id,
                "completed_at": packaged.updated_at,
            }
            if packaged is not None
            else None
        ),
        "actions": work_actions(candidate, jobs, sources),
        # Where the next pack will put this book, and the current values for the
        # form that changes it. Present at every stage a work has an archive to
        # pack, because 「先设路径，再打包」 has to be possible -- a path is a
        # decision about the book, not about the CBZ that does not exist yet.
        "archive_path": archive_path_view(
            downloaded, packaged, library_path, planned=planned
        ),
        # Whether anything here still moves on its own. Read from the job states
        # for the same reason the queue does: the candidate's own status lags a
        # task by one transition.
        "live": is_live(candidate.status)
        or any(is_live(job.state) for job in jobs)
        or any(operation['state']['live'] for operation in ingest_operations),
    }


async def effective_library_path(request: Request):
    """The library root as configured right now, or None if unknowable.

    Read through the archive settings service for the reason the packer reads it
    per job: a stored override wins over the environment default, and an operator
    who corrects the directory expects the next page load to use it. `None` when
    the service is absent -- a snapshot must still render on a half-wired app,
    and the only cost is one unprefilled form field.
    """
    service = deps.optional_service(request, "archive_settings_service")
    if service is None:
        return None
    try:
        return await service.library_path()
    except Exception:  # noqa: BLE001 - a settings read must not break the page
        return None


@router.get("/works/{candidate_id}")
async def get_work(request: Request, candidate_id: int) -> dict:
    """Detail, metadata, audit timeline and related tasks for one work."""
    await deps.require_session(request)
    snapshot = await work_snapshot(
        deps.database(request),
        candidate_id,
        download=deps.optional_service(request, "download_service"),
        conversion=deps.optional_service(request, "conversion_service"),
        sources=await configured_sources(request),
        library_path=await effective_library_path(request),
        archived=deps.optional_service(request, "archived_work_service"),
    )
    if snapshot is None:
        raise ApiError(
            "CANDIDATE_NOT_FOUND",
            "候选不存在或已被删除",
            status_code=404,
        )
    return snapshot


async def configured_sources(request: Request) -> frozenset[str]:
    """Which providers this deployment can actually reach, right now.

    A source whose service was never configured is absent rather than offered:
    the enqueue would fail at the first call, and an operator has no way to tell
    that button from a working one until it does. Since R103 two of the answers
    are about *credentials*, not about a service object existing -- see
    `app/downloads/availability.py` for why that distinction cost a button.
    """
    found: set[str] = set()
    manager = deps.optional_service(request, "connection_manager")
    if manager is not None and manager.user_download_available():
        found.add(PROVIDER_TELEGRAM_USER)
    if deps.optional_service(request, "torrent_service") is not None:
        found.add(PROVIDER_EH_TORRENT)
    if deps.optional_service(request, "telegraph_service") is not None:
        found.add(PROVIDER_TELEGRAPH)
    if (
        deps.optional_service(request, "exhentai_service") is not None
        and await eh_account_available_async(deps.database(request))
    ):
        found.add(PROVIDER_EXHENTAI)
    return frozenset(found)


__all__ = [
    "configured_sources",
    "router",
    "work_actions",
    "work_snapshot",
    "work_stage",
    "work_timeline",
]
