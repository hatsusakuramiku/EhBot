-- External qBittorrent owns its seeds; EhBot records only local work.
--
-- Retry/cancel/switch no longer reconcile a remote transfer, so the guard that
-- forced a saved infohash through STOPPING would block every legitimate retry.
DROP TRIGGER IF EXISTS queue_remote_reclaim_guard;
DROP TRIGGER IF EXISTS queue_remote_restart_guard;

-- Keep the durable stop confirmation rule for legacy rows and account
-- replacement, but remove the remote-resource dependency that could never be
-- satisfied by an externally managed seed.
DROP TRIGGER IF EXISTS queue_stopping_guard;
CREATE TRIGGER queue_stopping_guard BEFORE UPDATE OF state ON download_jobs
WHEN OLD.state = 'STOPPING' AND NEW.state NOT IN ('STOPPING', 'CANCELLED')
  AND NOT (NEW.state IN ('PENDING', 'FAILED') AND EXISTS (
      SELECT 1 FROM queue_operations o JOIN queue_tasks t ON t.task_id = o.task_id
      WHERE o.task_id = OLD.task_id AND o.legacy_job_id = OLD.id
        AND o.attempt_id = t.current_attempt_id AND o.generation + 1 = t.generation
        AND o.status = 'COMPLETED' AND (o.action = 'replace-account' OR
            (NEW.state = 'FAILED' AND o.action = 'restart'
             AND json_extract(o.params_json, '$.recovery_exhausted') = 1))
  )) BEGIN
    SELECT RAISE(ABORT, 'QUEUE_STOP_NOT_CONFIRMED');
END;

-- The preference no longer exists. A stored row would otherwise be read by
-- older code paths and imply a remote stop that is no longer implemented.
DELETE FROM archive_settings WHERE key = 'torrent_keep_seeding';

-- A completed job keeps its transfer counters for history, but no longer
-- advertises itself as a live seed.
UPDATE download_jobs
SET details_json = json_remove(details_json, '$.seeding')
WHERE provider = 'EH_TORRENT' AND json_valid(details_json);

-- Resource rows are bookkeeping for an ownership model EhBot no longer uses in
-- external mode. Removing them cannot delete a seed or a file: it only forgets
-- an EhBot-side handle. Both job and task identities are consulted so rows for
-- already-removed works are cleared too.
DELETE FROM queue_remote_resources
WHERE task_id IN (SELECT task_id FROM queue_tasks WHERE provider = 'EH_TORRENT')
   OR task_id IN (SELECT task_id FROM download_jobs WHERE provider = 'EH_TORRENT');
