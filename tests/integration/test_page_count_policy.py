"""R104: the preview-page count policy is a stored preference, not a constant.

Three layers have to agree: the environment supplies the starting value (and a
deployment that only ever set the old boolean keeps its meaning), the archive
settings store holds what the operator saved, and the download reads it per job
so a saved policy applies to the next task without a restart.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.archive.service import (
    DEFAULT_TELEGRAPH_PAGE_COUNT_POLICY,
    SETTING_TELEGRAPH_PAGE_COUNT_POLICY,
    ArchiveSettingsError,
    ArchiveSettingsService,
)
from app.config import Settings
from app.db.database import Database


def make_settings(root: Path, **kwargs) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
        **kwargs,
    )


def from_env(root: Path, monkeypatch, **values: str) -> Settings:
    """Build a `Settings` the way a deployment does, from the environment.

    The dataclass defaults are what a test passes directly; only `from_env`
    reads the variables, so the mapping has to be exercised through it.
    """
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-with-at-least-32-characters")
    monkeypatch.setenv("DATA_PATH", str(root / "data"))
    monkeypatch.setenv("LIBRARY_PATH", str(root / "library"))
    monkeypatch.setenv("WORK_PATH", str(root / "work"))
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return Settings.from_env()


def test_the_environment_defaults_to_confirm(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("TELEGRAPH_PAGE_COUNT_POLICY", raising=False)
    monkeypatch.delenv("TELEGRAPH_REQUIRE_FILECOUNT_MATCH", raising=False)
    assert from_env(tmp_path, monkeypatch).telegraph_page_count_policy == "confirm"


def test_a_named_policy_wins(tmp_path: Path, monkeypatch) -> None:
    assert from_env(
        tmp_path, monkeypatch, TELEGRAPH_PAGE_COUNT_POLICY="strict"
    ).telegraph_page_count_policy == "strict"


def test_the_retired_boolean_keeps_its_meaning(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("TELEGRAPH_PAGE_COUNT_POLICY", raising=False)
    strict = from_env(tmp_path, monkeypatch, TELEGRAPH_REQUIRE_FILECOUNT_MATCH="true")
    assert strict.telegraph_page_count_policy == "strict"
    ignored = from_env(tmp_path, monkeypatch, TELEGRAPH_REQUIRE_FILECOUNT_MATCH="false")
    assert ignored.telegraph_page_count_policy == "ignore"


def test_the_named_policy_beats_the_boolean(tmp_path: Path, monkeypatch) -> None:
    settings = from_env(
        tmp_path,
        monkeypatch,
        TELEGRAPH_REQUIRE_FILECOUNT_MATCH="true",
        TELEGRAPH_PAGE_COUNT_POLICY="ignore",
    )
    assert settings.telegraph_page_count_policy == "ignore"


@pytest.mark.asyncio
async def test_a_saved_policy_wins_over_the_environment(tmp_path: Path) -> None:
    database = Database(tmp_path / "ehbot.db")
    await database.initialize()
    settings = make_settings(tmp_path)
    service = ArchiveSettingsService(
        database,
        settings.data_path,
        default_page_count_policy="strict",
    )

    assert await service.telegraph_page_count_policy() == "strict"

    await service.save_telegraph_page_count_policy("ignore")

    assert await service.telegraph_page_count_policy() == "ignore"
    stored = await database.archive_settings()
    assert stored[SETTING_TELEGRAPH_PAGE_COUNT_POLICY] == "ignore"


@pytest.mark.asyncio
async def test_an_unknown_policy_is_refused(tmp_path: Path) -> None:
    database = Database(tmp_path / "ehbot.db")
    await database.initialize()
    settings = make_settings(tmp_path)
    service = ArchiveSettingsService(database, settings.data_path)

    with pytest.raises(ArchiveSettingsError) as caught:
        await service.save_telegraph_page_count_policy("whenever")

    assert caught.value.code == "TELEGRAPH_PAGE_POLICY_INVALID"
    # A refused write leaves the default in place.
    assert await service.telegraph_page_count_policy() == (
        DEFAULT_TELEGRAPH_PAGE_COUNT_POLICY
    )


def schema_before_043(tmp_path: Path) -> Database:
    database = Database(tmp_path / "ehbot.db")
    with closing(sqlite3.connect(database.path)) as connection:
        connection.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for path in sorted(Path("app/db/migrations").glob("*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version >= 43:
                break
            connection.executescript(path.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO schema_migrations VALUES(?, CURRENT_TIMESTAMP)", (version,)
            )
            connection.commit()
    return database


@pytest.mark.asyncio
async def test_migration_043_creates_the_wait_table_and_the_scope(
    tmp_path: Path,
) -> None:
    database = schema_before_043(tmp_path)

    await database.initialize()

    with database.connection() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "queue_waits" in tables
        scope = connection.execute(
            "SELECT scope FROM settings_field_scopes WHERE table_name = 'archive_settings' "
            "AND key = 'telegraph_page_count_policy'"
        ).fetchone()
        assert scope == ("telegraph",)
        # The versioned scope has to exist, or the foreign key above could not
        # have been written -- this asserts the migration did it in that order.
        assert connection.execute(
            "SELECT count(*) FROM settings_versions WHERE scope = 'telegraph'"
        ).fetchone()[0] == 1
        # One open wait per task and kind; a resolved one may be joined by another.
        connection.execute(
            "INSERT INTO queue_waits(wait_id, task_id, kind) VALUES('w1', 't1', 'operator_page_count')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO queue_waits(wait_id, task_id, kind) VALUES('w2', 't1', 'operator_page_count')"
            )
        connection.execute(
            "UPDATE queue_waits SET resolved_at = CURRENT_TIMESTAMP WHERE wait_id = 'w1'"
        )
        connection.execute(
            "INSERT INTO queue_waits(wait_id, task_id, kind) VALUES('w2', 't1', 'operator_page_count')"
        )