-- The Bot API download route is retired (R103). EhBot's bot receives messages;
-- it no longer fetches files, so a `provider='TELEGRAM'` row can never be
-- claimed again: `SUPPORTED_PROVIDERS` no longer names it and the worker's
-- placeholder list is built from that tuple.
--
-- Nothing structural changes. `download_jobs.provider` has never carried a
-- CHECK constraint, and the historical rows have to keep rendering their own
-- provider, so the value stays legal; only new rows stop appearing.

-- Recover the works that were waiting on a route that no longer exists. The
-- candidate goes back to APPROVED (which re-inserts its approval evidence
-- through `candidate_approval_update`) so the operator can pick another source
-- from the work page. A candidate that already failed keeps its verdict.
UPDATE candidates
SET status = 'APPROVED', filter_reason = '', updated_at = CURRENT_TIMESTAMP
WHERE status = 'PROCESSING'
  AND id IN (SELECT candidate_id FROM download_jobs WHERE provider = 'TELEGRAM');

-- Close the attempt history before the job row moves on. The process is not
-- running yet (migrations apply during startup, before any worker starts), so
-- no live execution owns these rows.
UPDATE queue_attempts
SET status = 'CANCELLED', finished_at = CURRENT_TIMESTAMP
WHERE finished_at IS NULL
  AND task_id IN (SELECT task_id FROM queue_tasks WHERE provider = 'TELEGRAM');

-- `queue_stopping_guard` only rejects a move away from STOPPING, and
-- `queue_download_slot` excludes CANCELLED, so this both cancels the work and
-- frees the candidate's slot. A terminal row is left exactly as it was: the
-- history of a `COMPLETED` bot download is a fact, not an error state.
UPDATE download_jobs
SET state = 'CANCELLED',
    error_code = 'PROVIDER_RETIRED_TG_BOT',
    error_message = 'Telegram 原档下载已停用，请改用 TG 大文件或预览页',
    lease_owner = NULL,
    lease_expires_at = NULL,
    retry_at = NULL,
    updated_at = CURRENT_TIMESTAMP
WHERE provider = 'TELEGRAM'
  AND state NOT IN ('COMPLETED', 'FAILED', 'CANCELLED',
                    'CONVERSION_COMPLETED', 'CONVERSION_FAILED');

-- The new switch belongs to the 系统 form, which is what `settings_field_scopes`
-- records: the shared command refuses any write that has no scope row, and the
-- sync triggers refuse one that names a different scope.
INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('system_settings', 'exhentai_auto_fallback', 'system')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;