-- R108: a收尾 operation that cannot finish needs somewhere to admit it.
--
-- `queue_operations` had `status NOT IN ('COMPLETED','FAILED')` in four queries
-- while nothing ever wrote 'FAILED': `operation_error()` set `error_code` and
-- left the status at PENDING, so the operation retried once a second forever and
-- `OPERATION_IN_PROGRESS` refused every later command on that task. A stuck
-- removal could hold a work slot for good.

ALTER TABLE queue_operations ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE queue_operations ADD COLUMN next_retry_at TEXT;
ALTER TABLE queue_operations ADD COLUMN deadline_at TEXT;
ALTER TABLE queue_operations ADD COLUMN error_detail TEXT;

-- The processor poll was a full scan with a temp sort; it only ever wants the
-- operations that are due.
CREATE INDEX IF NOT EXISTS op_due ON queue_operations(status, next_retry_at);

-- Per-attempt step timings. One row per step that actually ran, so a duration is
-- a subtraction rather than a guess from two log lines.
CREATE TABLE queue_steps (
    step_id     TEXT PRIMARY KEY,
    task_id     TEXT NOT NULL,
    attempt_id  TEXT,
    step        TEXT NOT NULL,
    status      TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    started_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);
CREATE INDEX queue_steps_task ON queue_steps(task_id, started_at);
CREATE INDEX queue_steps_open ON queue_steps(attempt_id) WHERE finished_at IS NULL;