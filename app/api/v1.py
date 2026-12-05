"""`/api/v1` router.

This module owns the vocabulary endpoint and the event stream, and mounts the
per-domain routers. Domain routes live in their own modules so a section can be
read without scrolling past the others; they are included here rather than
registered on the app directly so the `/api/v1` prefix and the tag set are
declared once.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api import deps
from app.api.actions import router as actions_router
from app.api.accounts import router as accounts_router
from app.api.auth import router as auth_router
from app.api.activity import router as activity_router
from app.api.candidates import router as candidates_router
from app.api.downloaded import router as downloaded_router
from app.api.events import EventBus
from app.api.logs import router as logs_router
from app.api.runtime import router as runtime_router
from app.api.ingestion import router as ingestion_router
from app.api.settings import router as settings_router
from app.api.summary import router as summary_router
from app.api.thumbnails import router as thumbnails_router
from app.api.works import router as works_router
from app.api.status import (
    CANDIDATE_STATUS,
    CONNECTION_STATUS,
    CONVERSION_STATUS,
    DOWNLOAD_STATUS,
    INGEST_OPERATION_STATUS,
    PROVIDER_STATUS,
)
from app.version import app_version


router = APIRouter(prefix="/api/v1", tags=["api"])

# Read-only domains first, then the state-changing routes. Order is irrelevant
# to matching here -- no two of these declare the same path -- but grouping them
# this way keeps the read/write split visible at a glance.
# Auth first: its literal paths must not be shadowed by a domain route,
# and the login/refresh pair deliberately requires no session.
router.include_router(auth_router)
router.include_router(accounts_router)
router.include_router(ingestion_router)
router.include_router(summary_router)
router.include_router(candidates_router)
router.include_router(works_router)
router.include_router(activity_router)
router.include_router(downloaded_router)
router.include_router(settings_router)
router.include_router(logs_router)
router.include_router(runtime_router)
router.include_router(thumbnails_router)
router.include_router(actions_router)


def _event_bus(request: Request) -> EventBus:
    bus = getattr(request.app.state, "event_bus", None)
    if bus is None:  # pragma: no cover - always installed by create_app
        bus = EventBus()
        request.app.state.event_bus = bus
    return bus


@router.get("/meta")
async def api_meta(request: Request) -> dict:
    """Vocabulary and client tuning values.

    Serving the status registry means the interface renders labels and tones
    from the same table Python uses, so a new backend state cannot show up in
    one place as Chinese and in another as a raw enum.
    """
    await deps.require_session(request)
    settings = request.app.state.settings
    system = await request.app.state.system_settings_service.snapshot()
    database = deps.database(request)
    return {
        # What this process is actually running. Both numbers used to be
        # unknowable from outside: the image ships no distribution metadata for
        # `ehbot`, and the schema version only existed inside the database file.
        # A deployment that cannot say which build it is cannot be supported.
        "version": {
            "app": app_version(),
            "schema": await database.schema_version(),
        },
        "statuses": {
            "ingest_operation": {
                code: view.to_payload() for code, view in INGEST_OPERATION_STATUS.items()
            },
            "candidate": {
                code: view.to_payload()
                for code, view in CANDIDATE_STATUS.items()
            },
            "download": {
                code: view.to_payload()
                for code, view in DOWNLOAD_STATUS.items()
            },
            "conversion": {
                code: view.to_payload()
                for code, view in CONVERSION_STATUS.items()
            },
            "provider": {
                code: view.to_payload()
                for code, view in PROVIDER_STATUS.items()
            },
            "connection": {
                code: view.to_payload()
                for code, view in CONNECTION_STATUS.items()
            },
        },
        "features": {
            # The interface hides a source it cannot use rather than offering a
            # button that always fails.
            "telegraph": bool(settings.telegraph_enabled),
            "torrent": bool(settings.torrent_enabled),
            "tag_translation": bool(settings.tag_translation_enabled),
        },
        "polling": {
            # Operator-set cadence (设置 › 系统), not a constant: the stream is
            # the primary signal and polling is the fallback for a proxy that
            # buffers SSE, so how hard that fallback works belongs to whoever
            # runs the deployment. Every polling client reads it from here, so
            # one saved value retunes the whole interface on the next load.
            "interval_ms": system["poll_interval_ms"],
            "idle_interval_ms": system["idle_poll_interval_ms"],
        },
        # The zone timestamps are read in. Served rather than applied server
        # side because the browser has the full IANA database and a slim
        # container may have none at all.
        "timezone": system["timezone"],
    }


@router.get("/events")
async def api_events(request: Request) -> StreamingResponse:
    """Server-sent events for state transitions.

    Headers matter here: `no-cache` stops a proxy from replaying a stale
    stream, and `X-Accel-Buffering: no` disables nginx's response buffering,
    which would otherwise hold frames until the buffer filled and defeat the
    entire point of the endpoint.
    """
    await deps.require_session(request)
    bus = _event_bus(request)
    return StreamingResponse(
        bus.stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/events/stats")
async def api_event_stats(request: Request) -> dict:
    """Subscriber and drop counters, for diagnosing a stuck interface."""
    await deps.require_session(request)
    bus = _event_bus(request)
    return {
        "subscribers": bus.subscriber_count,
        "dropped": bus.dropped_count,
    }


__all__ = ["router"]
