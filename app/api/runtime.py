"""Runtime: what the process is running, and how each loop is doing (R111).

One route, because the answer is one dictionary: every supervised background job
with its state, restart count, last error and how long until it retries. Before
this, 「后台还活着吗」 could only be answered by grepping the log for the last
line a loop printed -- and a loop that crashed once and never restarted printed
nothing at all.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api import deps

router = APIRouter(tags=["runtime"])


@router.get("/runtime")
async def get_runtime(request: Request) -> dict:
    await deps.require_session(request)
    supervisor = getattr(request.app.state, "supervisor", None)
    if supervisor is None:
        # An application assembled without a supervisor (a unit test, or an
        # embedding caller) has no loops to report -- an empty list is the
        # truthful answer, not an error.
        return {"uptime_seconds": 0, "jobs": []}
    return supervisor.status()


__all__ = ["router"]
