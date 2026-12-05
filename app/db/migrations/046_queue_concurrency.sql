-- R109: the queue could run exactly one transfer at a time, and it would accept
-- work for ever.
--
-- `local_available()` returned False the moment any row was DOWNLOADING, so a
-- single slow transfer held the whole queue; the operator now sets a number. And
-- nothing refused a new task when the backlog was already the size of a week --
-- an auto-approving deployment could enqueue faster than it drained.
--
-- Both are stored preferences on the 归档 tab, so they need the same scope
-- machinery as every other archive setting. `settings_field_scopes.scope`
-- references `settings_versions`, so the scope row comes first.

INSERT OR IGNORE INTO settings_versions(scope) VALUES('queue');

INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('archive_settings', 'download_concurrency', 'queue')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;

INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('archive_settings', 'queue_admission_limit', 'queue')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;