-- R112: the claim was pure `ORDER BY priority, id`, so one provider with a
-- thousand queued jobs kept every other provider waiting until it drained: the
-- queue was FIFO across providers, which reads as fair only while there is one.
--
-- `served_seq` is the whole state the rotation needs. The claim prefers the
-- provider with the lowest sequence *within the same priority*, so priority
-- still outranks fairness (an urgent job is urgent) while equal-priority work
-- alternates instead of arriving in one block.
--
-- A sequence rather than a timestamp on purpose: `CURRENT_TIMESTAMP` has
-- second resolution, and two claims inside the same second would tie and fall
-- back to `id` -- which is exactly the ordering this replaces. The first
-- attempt used a timestamp and the test for it failed on the fourth claim.

CREATE TABLE IF NOT EXISTS queue_fairness (
    provider TEXT PRIMARY KEY,
    served_seq INTEGER NOT NULL DEFAULT 0
);

-- Backfill from the existing history so the first claim after an upgrade does
-- not treat every provider as never-served at once. Providers keep their
-- relative order by when they were last written.
INSERT OR IGNORE INTO queue_fairness(provider, served_seq)
SELECT provider,
       ROW_NUMBER() OVER (ORDER BY MAX(COALESCE(updated_at, CURRENT_TIMESTAMP)), provider)
FROM download_jobs
GROUP BY provider;