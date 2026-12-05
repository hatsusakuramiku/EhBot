"""Logging a Telegram user account in, and using it to fetch a big attachment.

The point of the feature is the 20 MB Bot API ceiling: above it `getFile` refuses
permanently, so the same archive has to come over MTProto with the operator's own
account. These tests drive that end to end against a real app -- the login form,
the credential store, routing, and the download worker -- with a stub in place of
Telethon.

The job is seeded as PENDING here on purpose, unlike elsewhere in the suite: this
one *wants* the worker to claim it, because the worker's user-account branch is
what is under test. It is awaited through the job's own state rather than a sleep.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from tests.work_commands import observed_review
import sqlite3
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.database import Database
from tests.ingest_admission import permit_all_message_types
from app.main import create_app

#: Bigger than the Bot API's old 20 MB `getFile` ceiling. R103 removed that route
#: and the constant that named it, but the size is still the interesting part of
#: these fixtures: MTProto has no ceiling, and a file no bot could have fetched is
#: exactly what the user-account route exists for.
LARGE_ATTACHMENT_BYTES = 60 * 1024 * 1024


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
        archive_toolchain_auto_install=False,
        torrent_enabled=False,
        telegraph_enabled=False,
    )


def authenticate(client: TestClient, settings: Settings) -> None:
    bootstrap_password = (
        settings.data_path / "bootstrap_admin_password"
    ).read_text(encoding="utf-8")
    login_page = client.get("/login")
    client.post(
        "/login",
        data={
            "username": "admin",
            "password": bootstrap_password,
            "csrf_token": login_page.context["csrf_token"],
        },
    )
    change_page = client.get("/settings/passwords")
    client.post(
        "/change-password",
        data={
            "expected_revision": client.get("/api/v1/auth/profile").json()["revision"],
            "current_password": bootstrap_password,
            "new_password": "new-password-with-12-characters",
            "confirmation": "new-password-with-12-characters",
            "csrf_token": change_page.context["csrf_token"],
        },
    )


def bot_transport(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/getUpdates"):
        return httpx.Response(200, json={"ok": True, "result": []})
    raise AssertionError(f"Unexpected request: {request.url}")


class SessionPasswordNeededError(Exception):
    """Named to match Telethon's class, which is how it is translated."""


class PhoneCodeInvalidError(Exception):
    pass


class PhoneCodeExpiredError(Exception):
    pass


class PasswordHashInvalidError(Exception):
    pass


class StubTelethonClient:
    """One stub standing in for Telethon across a whole app lifetime."""

    #: Shared so a test can inspect what the app did without reaching into the
    #: connection manager. Reset per instance construction of the factory below.
    def __init__(self, script: dict) -> None:
        self._script = script
        self.session = self
        self.downloads: list[tuple[int, int]] = []

    # -- session protocol ------------------------------------------------
    def save(self) -> str:
        return self._script["session"]

    # -- client protocol -------------------------------------------------
    async def connect(self) -> None:
        return None

    async def disconnect(self) -> None:
        return None

    async def is_user_authorized(self) -> bool:
        return bool(self._script.get("authorized", True))

    async def send_code_request(self, phone: str):
        self._script["phone"] = phone
        self._script["code_consumed"] = False

        class Sent:
            phone_code_hash = "hash-abc"

        return Sent()

    async def sign_in(self, **kwargs):
        if "password" in kwargs:
            # A password cannot be checked before Telegram has accepted the
            # code for this auth key; the real API repeats the 2FA refusal.
            if self._script.get("needs_password"):
                raise SessionPasswordNeededError()
            if kwargs["password"] != self._script.get("password"):
                raise PasswordHashInvalidError()
            return None
        # Telegram consumes the code when it is accepted; sending it again --
        # including after a 2FA prompt -- is an expired code, not a success.
        if self._script.get("code_consumed"):
            raise PhoneCodeExpiredError()
        if kwargs.get("code") != self._script.get("code"):
            raise PhoneCodeInvalidError()
        self._script["code_consumed"] = True
        if self._script.get("needs_password"):
            self._script["needs_password"] = False
            raise SessionPasswordNeededError()
        return None

    async def get_me(self):
        class Me:
            id = 777
            username = "bigfiles"
            first_name = "Big"
            last_name = "Files"

        return Me()

    async def get_entity(self, chat_id):
        return int(chat_id)

    async def iter_dialogs(self, **kwargs):
        for entry in self._script.get("dialogs", []):
            yield StubDialog(entry["id"], entry["entity"])

    async def get_messages(self, chat_id, ids):
        class Message:
            media = "document"
            document = type("Document", (), {"id": 5001})()

        self._script["requested"] = (chat_id, ids)
        return Message()

    async def download_media(
        self, message, file=None, *, thumb=None, progress_callback=None
    ):
        # Telethon's real signature. It used to take `part_size_kb` as a
        # positional parameter, which let the app pass a keyword the library
        # does not have: the whole suite passed while every oversized download
        # died on `TypeError`.
        self.downloads.append(self._script["requested"])
        Path(file).write_bytes(self._script["payload"])
        return file


class StubDialog:
    """A dialog: the id the whitelist stores, and the entity behind it."""

    def __init__(self, chat_id: int, entity: object) -> None:
        self.id = chat_id
        self.entity = entity


class StubChannel:
    """A Telethon channel, reduced to the attributes the picker classifies on."""

    def __init__(self, title: str, username: str | None = None) -> None:
        self.title = title
        self.username = username
        self.broadcast = True
        self.megagroup = False


class StubGroup:
    """A Telethon supergroup."""

    def __init__(self, title: str) -> None:
        self.title = title
        self.username = None
        self.broadcast = False
        self.megagroup = True


class StubPerson:
    """A Telethon user, which is what a private chat is."""

    def __init__(self, first_name: str, last_name: str = "") -> None:
        self.first_name = first_name
        self.last_name = last_name
        self.username = None


def make_app(tmp_path: Path, script: dict):
    settings = make_settings(tmp_path)
    stub = StubTelethonClient(script)
    app = create_app(
        settings,
        telegram_transport=httpx.MockTransport(bot_transport),
        telegram_user_client_factory=lambda api_id, api_hash, session: stub,
    )
    return app, settings, stub


def account_command(client, action, account=None, **params):
    payload = {"action": action, "idempotency_key": uuid4().hex, **params}
    if account is not None:
        payload.update(account_id=account["account_id"], expected_revision=account["revision"])
    return client.post("/api/v1/accounts/commands", json=payload,
        headers={"X-CSRF-Token": client.get("/settings/connections").context["csrf_token"]})


def start_account_login(client):
    created = account_command(client, "create", kind="TG_USER", label="Big files", fields={
        "api_id":"1234567", "api_hash":"a" * 32, "phone":"+8613800138000"})
    assert created.status_code == 200
    account = created.json()["result"]
    started = account_command(client, "login-start", account)
    assert started.status_code == 200
    return account, started.json()["result"]["challenge_id"]


def login(client: TestClient, *, code: str = "12345", password: str | None = None):
    account, challenge = start_account_login(client)
    page = client.get("/settings/connections")
    verified = account_command(client, "login-complete", account, challenge_id=challenge, code=code, password=password or "")
    assert verified.status_code == 200
    enabled = account_command(client, "enable", verified.json()["result"])
    assert enabled.status_code == 200
    return page, client.get("/settings/connections")


def test_a_full_login_stores_the_session_and_reports_the_account(
    tmp_path: Path,
) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "session-blob", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        started, verified = login(client)
        status = client.get("/api/connections/status").json()
        final_page = client.get("/settings/connections")
        account = client.get("/api/v1/accounts").json()["items"][0]
        stored = client.portal.call(app.state.connection_manager.registry.context, account["account_id"])

    # Login state stays observable; saved phone is masked until explicit reveal.
    assert started.context["connections"]["telegram_user"]["awaiting_code"] is True
    assert (
        started.context["connections"]["telegram_user"]["phone"] is None
    )
    assert verified.status_code == 200
    assert status["telegram_user"]["state"] == "connected"
    assert status["telegram_user"]["identity"] == "@bigfiles"
    # The page reads the same fact through `status.py`, so the operator sees
    # 「已连接」and not a raw literal.
    rendered = final_page.context["connections"]["telegram_user"]
    assert rendered["state"]["code"] == "connected"
    assert rendered["state"]["label"] == "已连接"
    # The session is a full account credential, so it lives in the private store
    # and nowhere else.
    assert stored.values["session"] == "session-blob"


def test_the_session_is_never_echoed_back_to_the_page(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "super-secret-session", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        login(client)
        page = client.get("/settings/connections")
        status = client.get("/api/connections/status").text

    assert "super-secret-session" not in page.text
    assert "super-secret-session" not in status
    # Saved API fields remain editable through masks; secrets never echo.
    assert "a" * 32 not in page.text


def test_a_two_factor_account_is_asked_for_its_password(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path,
        {
            "code": "12345",
            "needs_password": True,
            "password": "vault-pass",
            "session": "session-2fa",
            "payload": b"x",
        },
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        account, challenge = start_account_login(client)
        refused = account_command(client, "login-complete", account, challenge_id=challenge, code="12345", password="")
        awaiting = client.get("/settings/connections")
        finished = account_command(client, "login-complete", account, challenge_id=challenge, code="", password="vault-pass")
        assert finished.status_code == 200
        assert account_command(client, "enable", finished.json()["result"]).status_code == 200
        status = client.get("/settings/connections").context["connections"]

    # A 2FA prompt is not the operator's mistake, so the login parks rather than
    # resetting: the code does not have to be requested again.
    assert refused.status_code == 400
    assert (
        awaiting.context["connections"]["telegram_user"]["awaiting_password"] is True
    )
    assert finished.status_code == 200
    assert status["telegram_user"]["state"]["code"] == "connected"
    assert status["telegram_user"]["identity"] == "@bigfiles"


def test_two_factor_accepts_code_and_password_in_one_submission(tmp_path: Path) -> None:
    """An operator who fills both fields must not have the code skipped."""
    app, settings, _ = make_app(
        tmp_path,
        {
            "code": "12345",
            "needs_password": True,
            "password": "vault-pass",
            "session": "session-2fa-combined",
            "payload": b"x",
        },
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        account, challenge = start_account_login(client)
        finished = account_command(
            client, "login-complete", account,
            challenge_id=challenge, code="12345", password="vault-pass",
        )
        enabled = account_command(client, "enable", finished.json()["result"])

    assert finished.status_code == 200
    assert finished.json()["result"]["verified"] is True
    assert enabled.status_code == 200


def test_two_factor_password_step_ignores_the_consumed_code(tmp_path: Path) -> None:
    """The browser keeps the code after a 2FA prompt; resending it must not fail."""
    app, settings, _ = make_app(
        tmp_path,
        {
            "code": "12345",
            "needs_password": True,
            "password": "vault-pass",
            "session": "session-2fa-retained-code",
            "payload": b"x",
        },
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        account, challenge = start_account_login(client)
        awaiting = account_command(
            client, "login-complete", account,
            challenge_id=challenge, code="12345", password="",
        )
        finished = account_command(
            client, "login-complete", account,
            challenge_id=challenge, code="12345", password="vault-pass",
        )
        enabled = account_command(client, "enable", finished.json()["result"])

    assert awaiting.status_code == 400
    assert awaiting.json()["error"]["code"] == "TELEGRAM_USER_PASSWORD_NEEDED"
    assert finished.status_code == 200
    assert finished.json()["result"]["verified"] is True
    assert enabled.status_code == 200


def test_a_wrong_code_with_a_password_does_not_complete_login(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path,
        {
            "code": "12345",
            "needs_password": True,
            "password": "vault-pass",
            "session": "session-2fa-wrong-code",
            "payload": b"x",
        },
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        account, challenge = start_account_login(client)
        refused = account_command(
            client, "login-complete", account,
            challenge_id=challenge, code="00000", password="vault-pass",
        )

    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "TELEGRAM_USER_CODE_INVALID"


def test_a_wrong_combined_password_keeps_the_consumed_code_out_of_the_retry(
    tmp_path: Path,
) -> None:
    app, settings, _ = make_app(
        tmp_path,
        {
            "code": "12345",
            "needs_password": True,
            "password": "vault-pass",
            "session": "session-2fa-wrong-password",
            "payload": b"x",
        },
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        account, challenge = start_account_login(client)
        refused = account_command(
            client, "login-complete", account,
            challenge_id=challenge, code="12345", password="wrong-pass",
        )
        finished = account_command(
            client, "login-complete", account,
            challenge_id=challenge, code="12345", password="vault-pass",
        )
        enabled = account_command(client, "enable", finished.json()["result"])

    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "TELEGRAM_USER_PASSWORD_INVALID"
    assert finished.status_code == 200
    assert finished.json()["result"]["verified"] is True
    assert enabled.status_code == 200


def test_a_wrong_code_keeps_the_login_open(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        account, challenge = start_account_login(client)
        refused = account_command(client, "login-complete", account, challenge_id=challenge, code="00000", password="")
        after = client.get("/settings/connections")

    assert refused.status_code == 400
    # Still awaiting the code, not thrown back to the api form: the code Telegram
    # sent is still valid and re-requesting one would cost the operator a wait.
    assert after.context["connections"]["telegram_user"]["awaiting_code"] is True


def test_an_empty_verification_is_refused_without_calling_telegram(
    tmp_path: Path,
) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        page = client.get("/settings/connections")
        refused = client.post(
            "/connections/telegram-user/verify",
            data={"code": "", "password": "", "csrf_token": page.context["csrf_token"]},
        )

    assert refused.status_code == 400


def test_disabling_retains_api_and_session_secrets(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        login(client)
        account = client.get("/api/v1/accounts").json()["items"][0]
        disabled = account_command(client, "disable", account)
        assert disabled.status_code == 202
        client.portal.call(app.state.connection_manager.process_operations)
        status = client.get("/settings/connections").context["connections"]
        saved = client.portal.call(app.state.connection_manager.registry.context, account["account_id"])

    assert status["telegram_user"]["state"]["code"] == "not_configured"
    assert saved.values["session"] == "s"
    assert saved.values["api_id"] == "1234567"
    assert saved.values["api_hash"] == "a" * 32


def test_the_login_forms_require_csrf(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        bodies = {
            "/connections/telegram-user/login": {
                "api_id": "1234567",
                "api_hash": "a" * 32,
                "phone": "+8613800138000",
            },
            "/connections/telegram-user/verify": {"code": "12345"},
            "/connections/telegram-user/disconnect": {},
        }
        for path, body in bodies.items():
            # Every declared field is present, so a 403 can only be the token:
            # a missing field would be a 422 and would pass this test for the
            # wrong reason.
            response = client.post(path, data={**body, "csrf_token": "forged"})
            assert response.status_code == 403, path


def test_the_sources_tab_reads_the_accounts_chats_for_picking(
    tmp_path: Path,
) -> None:
    """A Chat ID could only be learnt from a message, so a quiet chat had none.

    The logged-in account already knows every chat it is in -- the same dialog
    list the ingest capability check walks -- so the 来源规则 tab can ask for it
    and offer the ids. Reading stores nothing, and picking is a prefill: the
    form below is still the only thing that writes a source.
    """
    app, settings, _ = make_app(
        tmp_path,
        {
            "code": "12345",
            "session": "s",
            "payload": b"x",
            "dialogs": [
                {"id": -100500, "entity": StubChannel("Alpha Channel", "alpha")},
                {"id": -100501, "entity": StubGroup("Beta Group")},
                {"id": 500, "entity": StubPerson("Ada", "Lovelace")},
            ],
        },
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        login(client)
        page = client.get("/settings/sources")
        account_id = page.context["source_accounts"][0]["account_id"]
        listed = client.post(
            "/sources/dialogs", data={"csrf_token": page.context["csrf_token"], "account_id": account_id}
        )
        picked = client.post(
            "/sources/dialogs/select",
            data={
                "csrf_token": page.context["csrf_token"],
                "source_type": "CHANNEL",
                "chat_id": "-100500",
                "display_name": "Alpha Channel",
                "account_id": account_id,
            },
        )
        stored = client.get("/api/v1/settings/sources").json()

    assert listed.status_code == 200
    assert [row["chat_id"] for row in listed.context["dialogs"]] == [
        -100500,
        -100501,
        500,
    ]
    # A group is named as a group even though the row it becomes is a CHANNEL:
    # the badge answers「这是我哪个群」, not「它会被存成什么」.
    assert "Beta Group" in listed.text
    assert "群组" in listed.text
    assert stored["sources"] == []
    assert picked.context["prefill"] == {
        "source_type": "CHANNEL",
        "chat_id": -100500,
        "display_name": "Alpha Channel",
        "account_id": account_id,
        "expected_revision": 0,
    }
    # The rendered add form is what the operator then edits, so the values have
    # to be in it, not only in the context.
    assert 'value="-100500"' in picked.text
    assert 'value="Alpha Channel"' in picked.text


def test_reading_chats_without_a_logged_in_account_says_why(
    tmp_path: Path,
) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        page = client.get("/settings/sources")
        refused = client.post(
            "/sources/dialogs", data={"csrf_token": page.context["csrf_token"]}
        )
        # A picked row is re-validated with the same sign rule
        # `configure_source` applies, so a prefill can never offer a save that
        # would be refused.
        forged = client.post(
            "/sources/dialogs/select",
            data={
                "csrf_token": page.context["csrf_token"],
                "source_type": "PRIVATE_CHAT",
                "chat_id": "-100500",
                "display_name": "Alpha Channel",
            },
        )

    assert refused.status_code == 400
    assert refused.context["error"] == "请先启用 TG 用户账号"
    assert forged.status_code == 400
    assert forged.context["error"] == "来源类型、ID 或名称无效"


def test_the_chat_picker_requires_csrf(tmp_path: Path) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    with TestClient(app) as client:
        authenticate(client, settings)
        bodies = {
            "/sources/dialogs": {},
            "/sources/dialogs/select": {
                "source_type": "CHANNEL",
                "chat_id": "-100500",
                "display_name": "Alpha Channel",
            },
        }
        for path, body in bodies.items():
            response = client.post(path, data={**body, "csrf_token": "forged"})
            assert response.status_code == 403, path


async def seed_oversized_candidate(database: Database, account_id: str | None = None) -> int:
    """One APPROVED candidate whose only attachment is a large archive."""
    await database.initialize()
    await permit_all_message_types(database)
    await database.configure_telegram_source(
        account_id=account_id,
        source_type="CHANNEL",
        chat_id=-100123,
        display_name="Fixture Channel",
        enabled=True,
        allowed_archive_formats=("zip",),
        max_attachment_size_mb=0,
    )
    await database.save_telegram_updates(
        [
            {
                "update_id": 900,
                "message": {
                    "message_id": 5001,
                    "date": 1735689600,
                    "chat": {"id": -100123, "title": "Fixture Channel"},
                    "text": "[Artist] A Very Large Book",
                    "document": {
                        "file_id": "big-file",
                        "file_unique_id": "big-unique",
                        "file_name": "big.zip",
                        "mime_type": "application/zip",
                        "file_size": LARGE_ATTACHMENT_BYTES,
                    },
                },
            }
        ]
    )
    from app.candidates.ingestor import CandidateIngestor

    ingestor = CandidateIngestor(database)
    if account_id is None:
        await ingestor.process_pending_updates()
    else:
        from dataclasses import replace
        pending = await database.pending_telegram_updates(limit=1)
        message = ingestor._parse_message(pending[0][1])
        attachment = {**message.attachments[0], "file_id": "", "file_unique_id": "mtproto:5001"}
        await ingestor.process_message(replace(message, account_id=account_id,
                                              attachments=(attachment,), file_unique_id="mtproto:5001"))
    with sqlite3.connect(database.path) as connection:
        candidate_id = int(
            connection.execute("SELECT id FROM candidates").fetchone()[0]
        )
        connection.execute(
            "UPDATE candidates SET status = 'APPROVED' WHERE id = ?",
            (candidate_id,),
        )
    return candidate_id


def wait_for_state(database_path: Path, job_id: int, state: str) -> str:
    """Poll the job row until it leaves PENDING, then report where it landed."""
    for _ in range(200):
        with sqlite3.connect(database_path) as connection:
            row = connection.execute(
                "SELECT state, error_code FROM download_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if row is not None and str(row[0]) == state:
            return str(row[0])
        import time

        time.sleep(0.05)
    return str(row[0]) if row else "MISSING"


def test_an_oversized_attachment_is_fetched_by_the_user_account(
    tmp_path: Path,
) -> None:
    payload = b"PK\x03\x04" + b"0" * 4096
    app, settings, stub = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": payload}
    )
    database = Database(settings.data_path / "ehbot.db")

    with TestClient(app) as client:
        authenticate(client, settings)
        login(client)
        account_id = client.get("/api/v1/accounts").json()["items"][0]["account_id"]
        candidate_id = client.portal.call(seed_oversized_candidate, database, account_id)
        page = client.get(f"/works/{candidate_id}")
        client.post(
            f"/candidates/{candidate_id}/telegram-user",
            data={**observed_review(client, candidate_id), "csrf_token": page.context["csrf_token"]},
            follow_redirects=True,
        )
        with sqlite3.connect(settings.data_path / "ehbot.db") as connection:
            job = connection.execute(
                "SELECT id, provider, details_json FROM download_jobs "
                "WHERE provider = 'TELEGRAM_USER'"
            ).fetchone()
        assert job is not None, "the user-account job was never enqueued"
        state = wait_for_state(settings.data_path / "ehbot.db", int(job[0]), "COMPLETED")

    assert state == "COMPLETED"
    # Located by chat and message, because a bot `file_id` cannot be resolved by
    # a user account at all.
    details = json.loads(job[2])
    assert details["chat_id"] == -100123
    assert details["message_id"] == 5001
    assert details["account_id"] == account_id
    assert stub.downloads == [(-100123, 5001)]
    with sqlite3.connect(settings.data_path / "ehbot.db") as connection:
        artifact = connection.execute(
            "SELECT path, size_bytes FROM artifacts WHERE job_id = ?", (int(job[0]),)
        ).fetchone()
    assert artifact is not None
    assert int(artifact[1]) == len(payload)
    assert Path(artifact[0]).read_bytes() == payload


def test_the_work_page_offers_the_user_route_only_once_logged_in(
    tmp_path: Path,
) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_oversized_candidate(database))

    with TestClient(app) as client:
        authenticate(client, settings)
        before = client.get(f"/api/v1/works/{candidate_id}").json()
        login(client)
        after = client.get(f"/api/v1/works/{candidate_id}").json()

    def entry(payload):
        return next(
            item
            for item in payload["actions"]["sources"]
            if item["provider"]["code"] == "TELEGRAM_USER"
        )

    # Always listed, so an operator can tell「没登录」from「这本没有附件」-- which is
    # the same reason every other source is shown disabled rather than hidden.
    assert entry(before)["available"] is False
    assert entry(after)["available"] is True
    assert entry(after)["action"] == f"/candidates/{candidate_id}/telegram-user"


def test_a_download_with_unknown_source_account_is_refused_before_enqueue(
    tmp_path: Path,
) -> None:
    app, settings, _ = make_app(
        tmp_path, {"code": "12345", "session": "s", "payload": b"x"}
    )
    database = Database(settings.data_path / "ehbot.db")
    candidate_id = asyncio.run(seed_oversized_candidate(database))

    with TestClient(app) as client:
        authenticate(client, settings)
        page = client.get(f"/works/{candidate_id}")
        refused = client.post(
            f"/candidates/{candidate_id}/telegram-user",
            data={**observed_review(client, candidate_id), "csrf_token": page.context["csrf_token"]},
            follow_redirects=True,
        )
        with sqlite3.connect(settings.data_path / "ehbot.db") as connection:
            assert connection.execute("SELECT count(*) FROM download_jobs").fetchone() == (0,)
    assert refused.status_code == 400
    assert "来源账号归属未知或不匹配，请选择已确认的消息来源" in refused.text
