"""Test-wide safety net for the archive toolchain.

Startup normally installs the pinned official 7-Zip build when none is
present. Tests must never depend on the network, so automatic installation is
disabled for the whole session and any download attempt is turned into the
same failure the application would see with no connectivity.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.archive import toolchain
from app.db.database import Database


@pytest.fixture(scope="session", autouse=True)
def cached_ssl_context() -> Iterator[None]:
    """Build the default TLS context once per session instead of per client.

    `httpx.AsyncClient()` asks `ssl.create_default_context()`, which reads the
    Windows certificate store: 0.35-0.6 s each. Every `_service(...)` helper and
    every `create_app` builds one, so a suite that makes a thousand clients spent
    minutes loading the same store. The context is immutable once built, so one
    per argument set is equivalent -- and nothing here is a security decision,
    because the tests never open a TLS connection.
    """
    import ssl

    original = ssl.create_default_context
    cache: dict[tuple, ssl.SSLContext] = {}

    def create(*args, **kwargs):
        key = (args, tuple(sorted(kwargs.items())))
        if key not in cache:
            cache[key] = original(*args, **kwargs)
        return cache[key]

    ssl.create_default_context = create  # type: ignore[assignment]
    try:
        yield
    finally:
        ssl.create_default_context = original  # type: ignore[assignment]


@pytest.fixture(scope="session", autouse=True)
def skip_windows_acl_hardening() -> Iterator[None]:
    """Do not spawn `whoami` and `icacls` for every private file in a test.

    `write_private_text` calls `restrict_private_path` twice, and on Windows
    that is two subprocesses per call: four process spawns, ~0.2 s, for a file
    that lives in pytest's own temporary directory and disappears with the test.
    The permission contract is exercised where it matters -- a real deployment --
    and no test asserts the ACL, so the no-op is honest rather than convenient.

    POSIX is left alone: `chmod` there is a syscall, not a process.
    """
    from app import private_files

    if os.name != "nt":
        yield
        return
    original = private_files.restrict_private_path
    private_files.restrict_private_path = lambda path, *, directory=False: None  # type: ignore[assignment]
    try:
        yield
    finally:
        private_files.restrict_private_path = original  # type: ignore[assignment]


@pytest.fixture(scope="session", autouse=True)
def cheap_password_hashing() -> Iterator[None]:
    """Make login cheap for the suite without changing what login does.

    `app.main` builds one `PasswordHash.recommended()`, which is argon2id at
    ~0.7 s per hash and ~0.85 s per verify on this host, and every test that
    signs in pays it. The parameters are the only thing that changes here --
    still argon2id, still the same `$argon2id$...` string, still verified by the
    same code path -- and the patch is undone at session end.

    Do not "fix" a slow integration suite by deleting logins from tests: the
    session, CSRF and password-change contracts are what most of them exist to
    check.
    """
    from pwdlib import PasswordHash
    from pwdlib.hashers.argon2 import Argon2Hasher

    cheap = PasswordHash(
        (
            Argon2Hasher(
                time_cost=1, memory_cost=1024, parallelism=1, hash_len=16
            ),
        )
    )
    original = PasswordHash.recommended
    PasswordHash.recommended = classmethod(lambda cls: cheap)  # type: ignore[method-assign]
    try:
        yield
    finally:
        PasswordHash.recommended = original  # type: ignore[method-assign]


@pytest.fixture(scope="session", autouse=True)
def fast_vault_kdf() -> Iterator[None]:
    """The archive vault's scrypt cost, lowered for the suite.

    Same construction at a smaller cost: `tests/unit/test_archive_vault.py` (if
    present) and every test that stores an archive password stops paying
    ~100 ms a derivation. Production reads no override and keeps `2**14`.
    """
    import os

    previous = os.environ.get("ARCHIVE_VAULT_SCRYPT_N")
    os.environ["ARCHIVE_VAULT_SCRYPT_N"] = "1024"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("ARCHIVE_VAULT_SCRYPT_N", None)
        else:
            os.environ["ARCHIVE_VAULT_SCRYPT_N"] = previous


@pytest.fixture(scope="session", autouse=True)
def fast_schema_template(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Give a fresh database the schema without replaying 47 migrations.

    `Database.initialize()` takes ~190 ms on this host, almost all of it
    `CREATE TABLE`/`CREATE TRIGGER` statements and settings seeds, and 75 unit
    tests call it once each -- a fifth of the unit suite's wall time spent
    building the same empty database. The schema is deterministic, so it is
    built once per session and *copied* (3 ms) into each new path.

    Only a path that does not exist yet takes the copy: an upgrade test seeds an
    old schema first and calls `initialize()` to migrate it, and those must keep
    running the real thing. The original method is restored at session end.
    """
    template = tmp_path_factory.mktemp("schema") / "template.db"
    original = Database.initialize
    asyncio.run(original(Database(template)))
    with sqlite3.connect(template) as connection:
        # The copy must be self-contained: a WAL left beside the template would
        # not travel with it and the copy would open with an empty log.
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    import app.db.database as database_module

    real_migrations = Path(database_module.__file__).with_name("migrations").resolve()

    async def initialize(self: Database) -> None:
        # A migration test points `database_module.__file__` at a directory of
        # older `.sql` files to build a 038 database; copying the session
        # template would hand it a current schema instead, and the upgrade it is
        # about to test would already have happened.
        migrations = Path(database_module.__file__).with_name("migrations").resolve()
        if (
            migrations != real_migrations
            or (self.path.exists() and self.path.stat().st_size > 0)
        ):
            await original(self)
            self.initialized = True
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template, self.path)
        self.initialized = True

    Database.initialize = initialize  # type: ignore[method-assign]
    try:
        yield
    finally:
        Database.initialize = original  # type: ignore[method-assign]


@pytest.fixture(scope="session", autouse=True)
def fast_sqlite_commits() -> Iterator[None]:
    """Trade durability for speed inside the suite, and only inside it.

    SQLite's default `synchronous=FULL` fsyncs on every commit, and a database
    path here is per-test, so a write-heavy test (the AI catalogue, the queue
    contracts) pays a few milliseconds per statement on Windows: one AI rotation
    test measured 1.2 s of which almost all was commit latency. `synchronous=OFF`
    keeps the same transaction semantics and the same file format -- a crash
    would lose the last commits, which is exactly what a test database is for.

    Nothing about the application's own setting changes: this patches the test
    process's connection factory and is undone at session end.
    """
    original = Database._connect

    def connect(self: Database):  # noqa: ANN202 - mirrors the patched signature
        connection = original(self)
        connection.execute("PRAGMA synchronous = OFF")
        # `temp_store = MEMORY` keeps SQLite's spill files out of the system temp
        # directory, which this host denies: two archive-scale tests (600 works,
        # a 200-row page) failed with 「unable to open database file」 for no
        # reason of their own until the spill had somewhere to go.
        connection.execute("PRAGMA temp_store = MEMORY")
        return connection

    Database._connect = connect  # type: ignore[method-assign]
    try:
        yield
    finally:
        Database._connect = original  # type: ignore[method-assign]


@pytest.fixture(autouse=True, scope="session")
def disable_toolchain_auto_install() -> Iterator[None]:
    """Force the auto-install switch off for every test.

    This overwrites the variable instead of defaulting it, because an operator
    shell that exports `ARCHIVE_TOOLCHAIN_AUTO_INSTALL=true` must not make the
    suite reach the network.
    """
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("ARCHIVE_TOOLCHAIN_AUTO_INSTALL", "false")
    yield
    monkeypatch.undo()


@pytest.fixture(autouse=True)
def block_toolchain_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every unmocked download fail exactly like an offline host.

    A `ToolchainError` is used rather than an `AssertionError` for two reasons:
    tests that call `install()` directly still fail loudly with a stable code,
    and the startup path exercises its real degraded branch instead of an
    exception type it would never see in production. Tests that need a payload
    inject their own `download` callable.
    """

    def refuse(url: str) -> bytes:
        raise toolchain.ToolchainError(
            "TOOLCHAIN_DOWNLOAD_FAILED",
            f"a test attempted to download {url}; inject a download callable",
        )

    monkeypatch.setattr(toolchain, "_download", refuse)
