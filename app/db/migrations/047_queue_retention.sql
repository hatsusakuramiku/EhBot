-- R110: retention is a stored preference like the queue's other numbers.
--
-- `queue_history_retention_days` bounds how long an artefact-less terminal job
-- is kept; the maintenance pass reads it. `settings_field_scopes.scope`
-- references `settings_versions`, so the scope row comes first.

INSERT OR IGNORE INTO settings_versions(scope) VALUES('queue');

INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('archive_settings', 'queue_history_retention_days', 'queue')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;