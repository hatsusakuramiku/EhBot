"""Initial queue bounds, checked in the same transaction as reservation."""

from app.torrent.models import (
    TORRENT_CONCURRENCY_SETTING_KEY,
    parse_torrent_concurrency,
)

MAX_AUTO_RECOVERIES = 3


def record_interruption(connection, job_id):
    connection.execute('UPDATE download_jobs SET recovery_count = recovery_count + 1 WHERE id = ?', (job_id,))
    return connection.execute('SELECT recovery_count FROM download_jobs WHERE id = ?', (job_id,)).fetchone()[0] > MAX_AUTO_RECOVERIES


def local_available(database, connection, kind, *, limit=None):
    """Whether one more local transfer may start.

    `limit` is how many of this kind may run at once (R109). It defaults to one,
    which is the behaviour every caller had before the setting existed: a second
    claim while the first is still DOWNLOADING is refused. A job whose session is
    gone is skipped rather than counted -- the reclaim owns it, and counting it
    would keep the queue shut until the sweep ran.
    """
    session = getattr(database, 'worker_session', None)
    if session is not None and session.stopping:
        return False
    limit = 1 if limit is None else max(1, int(limit))
    state = 'DOWNLOADING' if kind == 'DOWNLOAD' else 'CONVERSION_RUNNING'
    in_use = 0
    for job_id, attempt_id in connection.execute('SELECT j.id, t.current_attempt_id FROM download_jobs j '
            'JOIN queue_tasks t ON t.task_id = j.task_id WHERE j.state = ?', (state,)):
        if session is not None and session.reclaimable(connection, job_id, attempt_id):
            continue
        in_use += 1
    if session is not None:
        # A cancelled attempt still owns its local slot during physical cleanup.
        in_use += sum(
            1
            for row in connection.execute(
                "SELECT a.attempt_id FROM queue_attempts a JOIN queue_tasks t ON t.task_id = a.task_id "
                "WHERE a.kind = ? AND t.status = 'STOPPING'", (kind,)
            )
            if session.active(row[0])
        )
    return in_use < limit


def remote_available(connection, task_id=None, *, limit=None):
    if limit is None:
        row = connection.execute(
            "SELECT value FROM archive_settings WHERE key = ?",
            (TORRENT_CONCURRENCY_SETTING_KEY,),
        ).fetchone()
        limit = parse_torrent_concurrency(row[0] if row is not None else None)
    count = connection.execute(
        "SELECT count(*) FROM download_jobs WHERE provider = 'EH_TORRENT' "
        "AND state IN ('DOWNLOADING', 'WAITING_TORRENT', 'STOPPING') "
        "AND (? IS NULL OR task_id <> ?)",
        (task_id, task_id),
    ).fetchone()[0]
    return count < limit
