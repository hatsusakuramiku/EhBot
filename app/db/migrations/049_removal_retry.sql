-- R113: a removal that cannot delete its files was retried for ever.
--
-- `process_removals` left the status at PENDING whenever a target refused to go
-- away, which meant: the failure was recorded in `failed_json` and overwritten
-- by the next pass, the row counted as 「removal in progress」 for every guard
-- that asks (`queue_removals WHERE status = 'PENDING'`), and the work could not
-- be re-added or purged while one locked file on another volume refused to move.
-- There was no attempt counter and no terminal state, so nothing could conclude.
--
-- SQLite cannot widen a CHECK constraint in place, so the table is rebuilt. Two
-- views and three triggers read it, and SQLite validates them eagerly on the
-- next statement, so they are dropped here and recreated at the end with the
-- exact definitions from migration 029.

DROP TRIGGER IF EXISTS queue_removal_claim_guard;
DROP TRIGGER IF EXISTS queue_removal_insert_guard;
DROP TRIGGER IF EXISTS queue_active_delete_guard;
DROP VIEW IF EXISTS queue_blocked_candidates;

CREATE TABLE queue_removals_new (
    removal_id TEXT PRIMARY KEY,
    candidate_id INTEGER NOT NULL,
    ex_gid INTEGER,
    torrent_hash TEXT,
    delete_files INTEGER NOT NULL CHECK(delete_files IN (0, 1)),
    purge_candidate INTEGER NOT NULL CHECK(purge_candidate IN (0, 1)),
    targets_json TEXT NOT NULL,
    directories_json TEXT NOT NULL,
    task_ids_json TEXT NOT NULL,
    audit_id INTEGER,
    status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK(status IN ('PENDING', 'COMPLETED', 'FAILED')),
    deleted_json TEXT NOT NULL DEFAULT '[]',
    failed_json TEXT NOT NULL DEFAULT '[]',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO queue_removals_new(
    removal_id, candidate_id, ex_gid, torrent_hash, delete_files, purge_candidate,
    targets_json, directories_json, task_ids_json, audit_id, status,
    deleted_json, failed_json, created_at, updated_at)
SELECT removal_id, candidate_id, ex_gid, torrent_hash, delete_files, purge_candidate,
       targets_json, directories_json, task_ids_json, audit_id, status,
       deleted_json, failed_json, created_at, updated_at
FROM queue_removals;

DROP TABLE queue_removals;
ALTER TABLE queue_removals_new RENAME TO queue_removals;

CREATE INDEX IF NOT EXISTS queue_removals_pending ON queue_removals(status, candidate_id);
-- A retry that is due now; the processor used to re-read every PENDING row on
-- every pass.
CREATE INDEX IF NOT EXISTS queue_removals_due ON queue_removals(status, next_retry_at);

CREATE VIEW queue_blocked_candidates AS
SELECT DISTINCT c.id AS candidate_id FROM candidates c JOIN queue_removals r
  ON r.status = 'PENDING' AND (r.candidate_id = c.id
     OR (r.ex_gid IS NOT NULL AND r.ex_gid = c.ex_gid)
     OR (r.torrent_hash IS NOT NULL AND lower(r.torrent_hash) = lower(c.torrent_hash)));

CREATE TRIGGER queue_removal_claim_guard BEFORE UPDATE OF state ON download_jobs
WHEN NEW.state IN ('DOWNLOADING', 'CONVERSION_RUNNING') AND OLD.state <> NEW.state
  AND EXISTS(SELECT 1 FROM queue_blocked_candidates WHERE candidate_id = NEW.candidate_id) BEGIN
    SELECT RAISE(ABORT, 'QUEUE_REMOVAL_NOT_CONFIRMED');
END;

CREATE TRIGGER queue_removal_insert_guard BEFORE INSERT ON download_jobs
WHEN NEW.state IN ('DOWNLOADING', 'CONVERSION_RUNNING')
  AND EXISTS(SELECT 1 FROM queue_blocked_candidates WHERE candidate_id = NEW.candidate_id) BEGIN
    SELECT RAISE(ABORT, 'QUEUE_REMOVAL_NOT_CONFIRMED');
END;

CREATE TRIGGER queue_active_delete_guard BEFORE DELETE ON download_jobs
WHEN OLD.state NOT IN ('COMPLETED', 'FAILED', 'CANCELLED', 'CONVERSION_COMPLETED', 'CONVERSION_FAILED')
  AND NOT EXISTS(SELECT 1 FROM queue_operations o JOIN queue_removals r
    ON r.removal_id = json_extract(o.params_json, '$.removal_id')
    WHERE o.task_id = OLD.task_id AND o.legacy_job_id = OLD.id AND o.action = 'remove'
      AND o.status <> 'FAILED' AND r.status = 'PENDING') BEGIN
    SELECT RAISE(ABORT, 'QUEUE_ACTIVE_RECORD_NOT_REMOVABLE');
END;