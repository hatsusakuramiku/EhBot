"""One registry for the long-running loops, and a place to see them (R111).

Every background service used to own its own `asyncio.create_task` and its own
`while True` with its own idea of what to do about an exception. Six loops
therefore had six answers: three logged and continued, one raised to the task
boundary and died silently, and none of them could be asked 「还活着吗」 from
outside the process.

This does not rewrite those loops. A service hands its coroutine factory here
instead of to `create_task`, keeps the returned task (so `stop()` still cancels
what it started), and gains three things it did not have:

* a crash is logged once with the job's name, and the loop is restarted after a
  backoff rather than being left dead;
* a deliberate cancellation is distinguished from a crash, so shutdown does not
  look like a failure;
* `/api/v1/runtime` can report every job's state, restart count, last error and
  when it will next be retried.

Deliberately absent: a single shared tick. These loops have unrelated intervals
(a one-second queue pass next to a thirty-minute sweep), and a common scheduler
would have to re-implement `sleep` for no gain. What was missing was ownership
and observability, not a scheduler.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

LOGGER = logging.getLogger(__name__)

#: Delay before a crashed job is restarted, by consecutive failure count. The
#: last value repeats, so a job that crashes on every start does not spin: a
#: minute between attempts is enough to notice, and quiet enough to leave alone.
BACKOFF_SECONDS: tuple[int, ...] = (1, 2, 5, 15, 30, 60)


@dataclass
class JobRecord:
    name: str
    factory: Callable[[], Awaitable[None]]
    task: asyncio.Task | None = None
    state: str = "idle"
    starts: int = 0
    failures: int = 0
    last_error: str | None = None
    started_at: float | None = None
    retry_in: float | None = None

    def snapshot(self, now: float) -> dict:
        started = None
        if self.started_at is not None:
            started = round(now - self.started_at, 1)
        return {
            "name": self.name,
            "state": self.state,
            "starts": self.starts,
            "failures": self.failures,
            "last_error": self.last_error,
            "running_seconds": started,
            "retry_in_seconds": None if self.retry_in is None else round(self.retry_in, 1),
        }


class Supervisor:
    """Registers the process's background loops and keeps them running."""

    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}
        self.started_at = time.monotonic()

    def spawn(
        self, name: str, factory: Callable[[], Awaitable[None]]
    ) -> asyncio.Task:
        """Run `factory()` under supervision; the caller keeps the task.

        Returning the task is what lets each service keep its own `stop()` --
        cancelling it is a deliberate stop, which the supervisor records as
        `stopped` rather than as a failure.
        """
        if name in self._jobs and self._jobs[name].state in {"running", "backoff"}:
            raise ValueError(f"job already registered: {name}")
        record = JobRecord(name=name, factory=factory)
        self._jobs[name] = record
        task = asyncio.create_task(self._supervise(record), name=f"supervised-{name}")
        record.task = task
        return task

    async def _supervise(self, record: JobRecord) -> None:
        attempt = 0
        while True:
            record.state = "running"
            record.starts += 1
            record.started_at = time.monotonic()
            record.retry_in = None
            try:
                await record.factory()
            except asyncio.CancelledError:
                record.state = "stopped"
                raise
            except Exception as exc:  # noqa: BLE001 - the point of the wrapper
                attempt += 1
                record.failures += 1
                record.last_error = f"{type(exc).__name__}: {exc}"
                delay = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                record.state = "backoff"
                record.retry_in = float(delay)
                LOGGER.exception(
                    "supervised_job_crashed job=%s failures=%d retry_in=%ss",
                    record.name,
                    record.failures,
                    delay,
                    extra={"error_code": "SUPERVISED_JOB_CRASHED"},
                )
                await asyncio.sleep(delay)
                continue
            # A factory that returns without raising is a loop that decided to
            # end. Recorded, not restarted: a second start would repeat whatever
            # decision it just made.
            record.state = "exited"
            return

    async def stop(self) -> None:
        """Cancel everything still running, and wait for it to unwind."""
        tasks = [
            record.task
            for record in self._jobs.values()
            if record.task is not None and not record.task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def status(self) -> dict:
        now = time.monotonic()
        return {
            "uptime_seconds": round(now - self.started_at, 1),
            "jobs": [record.snapshot(now) for record in self._jobs.values()],
        }


__all__ = ["BACKOFF_SECONDS", "JobRecord", "Supervisor"]
