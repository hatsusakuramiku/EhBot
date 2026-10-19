-- The qBittorrent save form owns one more field. The scope table is what keeps
-- a shared settings command from writing outside the revision it observed.
INSERT INTO settings_field_scopes(table_name, key, scope)
VALUES('archive_settings', 'torrent_concurrency', 'torrent')
ON CONFLICT(table_name, key) DO UPDATE SET scope = excluded.scope;
