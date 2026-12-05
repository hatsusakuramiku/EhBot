-- The queue is read on a one-second loop and on every activity page, and every
-- one of those reads filtered on `state` and sorted by `priority, id` with no
-- index behind it: `EXPLAIN QUERY PLAN` reported `SCAN download_jobs` plus
-- `USE TEMP B-TREE FOR ORDER BY` for the claim, the reclaim sweep and the
-- activity snapshot alike (R107).
--
-- These are additive. Nothing about the state machine changes here, which is why
-- this migration carries no data statements.

-- Claim (`WHERE state='PENDING' AND provider IN (...) ORDER BY priority, id`)
-- and the activity snapshot (`WHERE state IN (...) ORDER BY priority, id`).
CREATE INDEX IF NOT EXISTS dl_state_priority ON download_jobs(state, priority, id);

-- `local_available` / `remote_available` and the per-provider slot checks.
CREATE INDEX IF NOT EXISTS dl_provider_state ON download_jobs(provider, state);

-- The backoff clause added in R108 reads `retry_at <= now`; a partial index keeps
-- the empty majority out of it.
CREATE INDEX IF NOT EXISTS dl_retry_at ON download_jobs(retry_at)
    WHERE retry_at IS NOT NULL;

-- `pending_operations()` is called once a second and sorted by creation time.
CREATE INDEX IF NOT EXISTS op_status_created ON queue_operations(status, created_at);

-- Open attempts are found by task; finished ones are the historical majority.
CREATE INDEX IF NOT EXISTS att_open ON queue_attempts(task_id)
    WHERE finished_at IS NULL;

-- The activity snapshot and the pack worker both filter by kind and status.
CREATE INDEX IF NOT EXISTS task_kind_status ON queue_tasks(kind, status, priority);