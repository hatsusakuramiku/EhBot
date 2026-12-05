-- A preview page can disagree with the gallery's `Pages` count, and that is not
-- automatically a defect: the gallery number is often wrong, and the operator is
-- the one who knows whether the extra pages exist. R104 turns that disagreement
-- from a failure into a question, which needs somewhere to store the question.

CREATE TABLE queue_waits (
    wait_id     TEXT PRIMARY KEY,
    task_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deadline_at TEXT,
    resolved_at TEXT,
    resolved_by TEXT
);

-- One open wait per (task, kind). A second mismatch on the same task replaces
-- nothing: the first has to be resolved (or the job retried) before another can
-- exist, which is what keeps 「这是第几次问」 answerable.
CREATE UNIQUE INDEX queue_wait_open ON queue_waits(task_id, kind)
    WHERE resolved_at IS NULL;
CREATE INDEX queue_wait_task ON queue_waits(task_id, created_at);

-- The policy is a stored preference on the 归档 tab, like the torrent limits, so
-- it goes through the same scope table and therefore the same shared command.
-- `settings_field_scopes.scope` references `settings_versions`, so the versioned
-- scope has to exist first -- a missing row here aborts the whole migration with
-- a foreign-key error.
INSERT OR IGNORE INTO settings_versions(scope) VALUES('telegraph');
INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('archive_settings', 'telegraph_page_count_policy', 'telegraph')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;