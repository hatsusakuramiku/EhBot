"""Service construction and the application lifespan.

Everything that has to exist before a request can be served, and nothing that
serves one. Until R9 this was ~330 lines nested inside `create_app`, which is
what made that function 2760 lines long and what made the startup order hard to
read: the wiring, the helper closures and 75 routes were interleaved.

Two functions, in the order they are called:

* `seed_state` puts a slot on `app.state` for every service, most of them None.
  Declaring them up front is what lets a route answer 503「服务不可用」instead of
  raising `AttributeError` when startup failed or a source is switched off, and it
  is why `getattr(..., None)` in the deps modules is a check rather than a guess.
* `build_lifespan` returns the async context manager FastAPI runs around the
  server: it opens the database, constructs each service in dependency order,
  starts the workers, and on the way out stops them and closes every HTTP client
  it opened.

Startup is deliberately forgiving. An unwritable library directory, a corrupt
database, a missing 7-Zip: each is appended to `app.state.startup_errors` and the
process still comes up, because a deployment that refuses to boot cannot show the
operator what is wrong with it. `/readyz` answers 503 off that same list, and
since R9 so does the badge on the workbench.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import secrets
import sqlite3

from fastapi import FastAPI, HTTPException
import httpx

from app.api.events import EVENT_CANDIDATE, EVENT_CONNECTION, EVENT_CONVERSION, EVENT_DOWNLOAD, EVENT_REFRESH, EventBus
from app.ai.models import CHAIN_SCOPE_CANDIDATE
from app.ai.service import AiProviderService
from app.archive.service import ArchiveSettingsService
from app.settings.toolchain_commands import ToolchainCommands
from app.settings.ai_network_commands import AiNetworkCommands
from app.bootstrap import (
    format_bootstrap_banner,
    remove_bootstrap_password,
    write_bootstrap_password,
)
from app.auto_approval.sweeper import AutoApprovalSweeper
from app.candidates.admission import CandidateAdmissionService
from app.candidates.ingestor import CandidateIngestor
from app.candidates.manual import enqueue_manual_candidate
from app.connections.exhentai import ExHentaiCredentials
from app.connections.accounts import AccountRegistry
from app.connections.runtime import current_account_context
from app.connections.service import AccountService
from app.conversion.service import ConversionService
from app.downloads.archived import ArchivedWorkService
from app.downloads.availability import eh_account_available
from app.downloads.retention import purge_old_records
from app.runtime.supervisor import Supervisor
from app.downloads.service import DownloadService
from app.downloads.worker import WorkerAlreadyRunning, WorkerSession
from app.downloads.execution import run_sync
from app.exhentai.scrape_worker import MetadataScrapeWorker
from app.exhentai.service import ExHentaiService
from app.exhentai.accounts import DownloadAccountPool, MetadataAccountPool
from app.exhentai.archive import ArchiveRequests
from app.exhentai.tagdb import TagTranslator
from app.exhentai.tagdb_sync import TagDatabaseError, TagDatabaseSync
from app.logging import apply_runtime_log_level
from app.review.orchestration import ReviewOrchestrator
from app.secrets import SecretStore
from app.settings.service import (
    DEFAULT_DOWNLOAD_SOURCE_PRIORITY,
    DEFAULT_EXHENTAI_AUTO_FALLBACK,
    DEFAULT_TIMEZONE,
    SystemSettingsService,
)
from app.storage.readiness import ensure_writable_directory
from app.telegraph.fetcher import FetchLimits
from app.telegraph.guard import check_image_url
from app.telegraph.service import TelegraphService
from app.thumbnails.service import ThumbnailService
from app.torrent.service import TorrentService

#: 503 details for the two optional sources. Written once because a download
#: callback and a page route both have to be able to say the same thing about the
#: same missing service.
TELEGRAPH_UNAVAILABLE = "Telegraph source is unavailable"
TORRENT_UNAVAILABLE = "Torrent source is unavailable"
TELEGRAM_USER_UNAVAILABLE = "Telegram user account is unavailable"
#: The download service is not optional, but it does not exist until the lifespan
#: has built it, so the orchestrator's lookup has to be able to fail the same way.
DOWNLOADS_UNAVAILABLE = "Downloads are unavailable"


def _required(application: FastAPI, name: str, detail: str):
    """One optional service, or 503.

    Used by the download service callbacks, which are handed to a worker that
    outlives any request: capturing the instance would freeze whatever was
    configured at startup, so a settings change would not take effect until a
    restart.
    """
    service = getattr(application.state, name, None)
    if service is None:
        raise HTTPException(status_code=503, detail=detail)
    return service


def _source_priority(application: FastAPI) -> tuple[str, ...]:
    """The operator's download-source order, or the default.

    Synchronous because the router reads it inside a routing decision, so the
    stored value is cached on `application.state` -- seeded here, replaced once
    the database is open, and refreshed whenever the 系统 form saves it. Any
    value that is missing or empty falls back to the default order: a fresh
    install, or a state that never got that far, must still route somewhere.
    """
    cached = getattr(application.state, "download_source_priority", None)
    if not cached:
        return DEFAULT_DOWNLOAD_SOURCE_PRIORITY
    return tuple(cached)


def _exhentai_auto_fallback(application: FastAPI) -> bool:
    """Whether the router may spend GP by itself (R103).

    Cached beside the order and for the same reason: `route_source` is
    synchronous. Separate from the order because 「排在第四」 is not 「允许自动花
    GP」 -- a source can be ranked and still never chosen.
    """
    return bool(
        getattr(
            application.state,
            "exhentai_auto_fallback",
            DEFAULT_EXHENTAI_AUTO_FALLBACK,
        )
    )


def _eh_account_available(database) -> bool:
    """Whether a verified paid account exists, read synchronously per decision.

    A probe rather than a cached flag: an account can be verified or disabled
    while candidates are already waiting, and the next approval has to see it.
    The database may not be attached yet while the app object is being built, so
    a missing handle reads as 「no account」 instead of raising.
    """
    if database is None:
        return False
    return eh_account_available(database)


async def _exhentai_credentials(account_service):
    """The stored gallery cookies, or None when they are absent or unreadable.

    None rather than an exception: no credential is a normal state (a fresh
    install), and so is a stored blob this version can no longer parse. Both mean
    the same thing to a caller -- fall back to what works without a session.
    """
    context = current_account_context.get()
    if context is None or context.kind != "EH":
        return None
    try:
        return account_service._eh_credentials(context.values)
    except (ValueError, KeyError):
        return None


async def _load_tag_translator(data_path, client):
    """Synchronize and index the EhTagTranslation database.

    Returns None when no translation data is available so metadata ingestion
    keeps working with untranslated English tags.
    """
    sync = TagDatabaseSync(data_path, client)
    reason = "cache_only"
    try:
        reason = (await sync.synchronize()).reason
    except TagDatabaseError as exc:
        logging.getLogger(__name__).warning(
            "tag_database_unavailable", extra={"error_code": exc.code}
        )
        return None
    payload = await asyncio.to_thread(sync.load_cached)
    if payload is None:
        return None
    translator = TagTranslator()
    await asyncio.to_thread(translator.load, payload)
    logging.getLogger(__name__).info(
        "tag_database_ready version=%s entries=%d reason=%s",
        translator.version,
        translator.entry_count,
        reason,
    )
    return translator


def seed_state(app: FastAPI, app_settings, database) -> None:
    """Declare every `app.state` slot before the first request can arrive.

    A slot that exists and holds None is the difference between 503「下载服务当前
    不可用」and a 500 from `AttributeError`: startup is allowed to fail, and a
    source is allowed to be switched off, so every reader has to be able to ask.
    """
    app.state.settings = app_settings
    app.state.database = database
    # Constructed eagerly rather than in the lifespan: it holds nothing but the
    # database handle, and `/api/v1/meta` serves the polling cadence from it on a
    # request that can arrive before the workers have started.
    app.state.system_settings_service = SystemSettingsService(
        database,
        default_source_concurrency=app_settings.telegraph_concurrency,
        default_log_level=app_settings.log_level,
    )
    # Seeded with the default so a page rendered before startup finishes -- or
    # after a startup that failed -- still has a zone to format in. The stored
    # value replaces it once the database is open.
    app.state.display_timezone = DEFAULT_TIMEZONE
    # Seeded like the timezone above, for the same reason: a routing decision can
    # be made before the lifespan reads the stored order.
    app.state.download_source_priority = DEFAULT_DOWNLOAD_SOURCE_PRIORITY
    app.state.exhentai_auto_fallback = DEFAULT_EXHENTAI_AUTO_FALLBACK
    app.state.startup_errors = []
    app.state.connection_manager = None
    app.state.download_service = None
    app.state.conversion_service = None
    app.state.archived_work_service = None
    app.state.archive_settings_service = None
    app.state.toolchain_commands = None
    app.state.ai_network_commands = None
    app.state.exhentai_service = None
    app.state.telegraph_service = None
    app.state.torrent_service = None
    app.state.thumbnail_service = None
    app.state.ai_service = None
    app.state.tag_translator = None
    app.state.auto_approval_sweeper = None
    app.state.metadata_scrape_worker = None
    # Fan-out for state transitions. Created eagerly so a worker can publish
    # before any browser has connected (publishing with no subscriber is a no-op,
    # which is what makes it cheap to call from the download loop).
    app.state.event_bus = EventBus()
    # One instance, published, so `app/api` and `app/web` route a download the
    # same way. The availability probes are callables rather than captured
    # booleans because a source can be configured after startup, and the
    # download-service lookup is lazy for the same reason: the orchestrator
    # exists before the lifespan has built one.
    app.state.review_orchestrator = ReviewOrchestrator(
        database,
        lambda: _required(app, "download_service", DOWNLOADS_UNAVAILABLE),
        torrent_available=lambda: app.state.torrent_service is not None,
        telegraph_available=lambda: app.state.telegraph_service is not None,
        # Asked of the connection manager rather than of a setting: whether an
        # oversized attachment can be fetched depends on a session being valid
        # right now, which is the one thing the manager tracks and a boolean
        # captured at startup cannot.
        telegram_user_available=lambda: bool(
            app.state.connection_manager is not None
            and app.state.connection_manager.user_download_available()
        ),
        # Archive Download needs a *paid* account, and that is a credential
        # fact, not a service fact: `exhentai_service` is constructed on every
        # start. The probe reads the same `external_accounts` condition the
        # download pool uses, so the page cannot offer a route the worker would
        # refuse.
        exhentai_available=lambda: _eh_account_available(app.state.database),
        # ... and permission is separate from availability. Read per decision so
        # turning the switch off stops the next approval spending GP.
        exhentai_auto_fallback=lambda: _exhentai_auto_fallback(app),
        # The operator's order, read per decision so a save applies to the next
        # approval without a restart.
        download_source_priority=lambda: _source_priority(app),
    )


async def _enrich_candidate_metadata(app, candidate_ids) -> int:
    """Fetch ExHentai metadata for these candidates, if the service exists.

    A named function rather than a lambda because both call sites need the same
    「service may not be configured」 guard, and because `ExHentaiService` is
    attached during lifespan startup after the two services that ask for this --
    reading it off `app.state` at call time is what makes the ordering irrelevant.

    Returns how many candidates were enriched, which is 0 both when there is
    nothing missing and when ExHentai is not configured at all.
    """
    service = getattr(app.state, "exhentai_service", None)
    if service is None:
        return 0
    enriched = await service.enrich_missing_metadata(candidate_ids)
    if enriched:
        app.state.event_bus.publish(EVENT_CANDIDATE)
    return enriched


async def _on_candidates_ingested(app) -> None:
    """React to a freshly ingested batch: read the galleries, then judge them.

    Both workers recover from persisted state even if this notification is lost.
    The callback only reduces latency; it does not own the follow-up intention.
    """
    app.state.event_bus.publish(EVENT_CANDIDATE)
    scrape_worker = getattr(app.state, "metadata_scrape_worker", None)
    if scrape_worker is not None:
        scrape_worker.wake()
    sweeper = getattr(app.state, "auto_approval_sweeper", None)
    if sweeper is None:
        return
    sweeper.wake()
    await sweeper.process_ingest_followups()


def build_lifespan(
    app_settings,
    database,
    password_hasher,
    session_secret,
    *,
    telegram_transport: httpx.AsyncBaseTransport | None = None,
    telegram_user_client_factory=None,
    exhentai_transport: httpx.AsyncBaseTransport | None = None,
    tagdb_transport: httpx.AsyncBaseTransport | None = None,
    telegraph_transport: httpx.AsyncBaseTransport | None = None,
    telegraph_resolver=None,
    torrent_client_transport: httpx.AsyncBaseTransport | None = None,
    thumbnail_transport: httpx.AsyncBaseTransport | None = None,
    thumbnail_resolver=None,
    ai_transport: httpx.AsyncBaseTransport | None = None,
):
    """Build the startup/shutdown context manager for one application.

    The transports are the test seam: every outbound client is constructed in
    here, so a test injects a stub transport instead of patching the module that
    uses it. That is also why they are keyword-only -- eight positional `None`s at
    a call site say nothing about which host is being faked.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.startup_errors = app_settings.readiness_errors()
        if session_secret.error:
            application.state.startup_errors.append(session_secret.error)
        connection_manager: ConnectionManager | None = None
        telegram_client: httpx.AsyncClient | None = None
        exhentai_client: httpx.AsyncClient | None = None
        tagdb_client: httpx.AsyncClient | None = None
        telegraph_client: httpx.AsyncClient | None = None
        torrent_client: httpx.AsyncClient | None = None
        thumbnail_client: httpx.AsyncClient | None = None
        ai_client: httpx.AsyncClient | None = None
        worker_session = None
        async def close_services():
            if worker_session is not None:
                worker_session.stopping = True
            if application.state.toolchain_commands is not None:
                await application.state.toolchain_commands.stop()
            if application.state.ai_network_commands is not None:
                await application.state.ai_network_commands.stop()
            if connection_manager is not None:
                await connection_manager.stop()
            download_service = application.state.download_service
            if download_service is not None:
                await download_service.stop()
            conversion_service = application.state.conversion_service
            if conversion_service is not None:
                await conversion_service.stop()
            sweeper = application.state.auto_approval_sweeper
            if sweeper is not None:
                await sweeper.stop()
            scrape_worker = application.state.metadata_scrape_worker
            if scrape_worker is not None:
                await scrape_worker.stop()
            torrent_service_instance = application.state.torrent_service
            if torrent_service_instance is not None:
                await torrent_service_instance.stop()
            if telegram_client is not None:
                await telegram_client.aclose()
            if exhentai_client is not None:
                await exhentai_client.aclose()
            if tagdb_client is not None:
                await tagdb_client.aclose()
            if telegraph_client is not None:
                await telegraph_client.aclose()
            if torrent_client is not None:
                await torrent_client.aclose()
            if thumbnail_client is not None:
                await thumbnail_client.aclose()
            if ai_client is not None:
                await ai_client.aclose()
            if worker_session is not None:
                await supervisor.stop()
            await worker_session.stop()

        try:
            for path in (
                app_settings.data_path,
                app_settings.library_path,
                app_settings.work_path,
            ):
                ensure_writable_directory(path)
            worker_session = WorkerSession(database)
            await run_sync(worker_session._acquire)
            await database.initialize()
            # R111: one registry owns the process-level loops from here on. It
            # is created before the first service starts so every `start()`
            # below can hand its loops over instead of spawning them itself.
            supervisor = Supervisor()
            application.state.supervisor = supervisor
            await worker_session.start()
            # One-time repair of the titles written before R62, when the
            # message parser still guessed one from a caption's first line (see
            # `Database.maintain_titles`). Guarded on its own: a repair that
            # fails -- a database locked by another process -- must not stop the
            # workers below from being built, so it reports and falls through
            # rather than raising into the outer handler.
            try:
                maintenance = await database.maintain_titles()
                if maintenance.get("status") != "already_done":
                    logging.getLogger(__name__).info(
                        "title_maintenance_completed scanned=%s deleted=%s "
                        "needs_info=%s",
                        maintenance.get("scanned"),
                        maintenance.get("deleted"),
                        maintenance.get("needs_info"),
                    )
            except (OSError, ValueError, sqlite3.Error) as exc:
                application.state.startup_errors.append(str(exc))
                logging.getLogger(__name__).exception(
                    "title_maintenance_failed",
                    extra={"error_code": "TITLE_MAINTENANCE_FAILED"},
                )
            apply_runtime_log_level(
                await application.state.system_settings_service.log_level()
            )
            # The shell renders every page's timestamps in this zone and cannot
            # await, so the stored value is cached on application.state here and
            # refreshed whenever the 系统 form saves it.
            application.state.display_timezone = (
                await application.state.system_settings_service.timezone()
            )
            application.state.download_source_priority = (
                await application.state.system_settings_service.download_source_priority()
            )
            application.state.exhentai_auto_fallback = bool(
                await application.state.system_settings_service.exhentai_auto_fallback()
            )
            admin_auth = await database.get_administrator()
            if admin_auth is None or not admin_auth.password_changed:
                bootstrap_password = secrets.token_urlsafe(18)
                bootstrap_hash = await asyncio.to_thread(
                    password_hasher.hash, bootstrap_password
                )
                username = admin_auth.username if admin_auth else "admin"
                await database.set_bootstrap_admin(username, bootstrap_hash)
                password_file = await asyncio.to_thread(
                    write_bootstrap_password,
                    app_settings.data_path,
                    bootstrap_password,
                )
                print(
                    format_bootstrap_banner(password_file, username),
                    flush=True,
                )
                logging.getLogger(__name__).warning(
                    "bootstrap_admin_password_created path=%s", password_file
                )
            else:
                await asyncio.to_thread(
                    remove_bootstrap_password, app_settings.data_path
                )
            secret_store = SecretStore(app_settings.data_path / "private")
            telegram_client = httpx.AsyncClient(
                base_url="https://api.telegram.org",
                timeout=40,
                transport=telegram_transport,
            )
            exhentai_client = httpx.AsyncClient(
                timeout=15,
                follow_redirects=True,
                transport=exhentai_transport,
            )
            connection_manager = AccountService(
                AccountRegistry(database, secret_store),
                telegram_client=telegram_client,
                exhentai_client=exhentai_client,
                candidate_ingestor=CandidateIngestor(
                    database,
                    settings_service=application.state.system_settings_service,
                ),
                user_client_factory=telegram_user_client_factory,
                # Read off `app.state` at call time, not captured: the sweeper is
                # built further down this same startup (it needs the download
                # worker to exist first), so a reference taken here would be
                # None forever. The guard is what makes the ordering safe rather
                # than merely lucky -- an update that arrives before the sweeper
                # exists is left to the first timed sweep.
                on_candidates_ingested=lambda: _on_candidates_ingested(application),
                on_state_changed=lambda: application.state.event_bus.publish(EVENT_CONNECTION),
                process_queue_operations=lambda: application.state.download_service.process_operations(),
            )
            application.state.connection_manager = connection_manager
            await connection_manager.start(supervisor=supervisor)
            archive_settings_service = ArchiveSettingsService(
                database,
                app_settings.data_path,
                default_library_path=app_settings.library_path,
                default_work_path=app_settings.work_path,
                default_torrent_category=app_settings.torrent_category,
                default_page_count_policy=app_settings.telegraph_page_count_policy,
            )
            # R110: bounded growth. One pass at startup, before the workers take
            # anything: expired receipts and artefact-less failures older than
            # the retention window go, and `PRAGMA optimize` refreshes the
            # statistics the new indexes rely on. A failure here must not stop
            # the service -- it is housekeeping, not a prerequisite.
            try:
                _, _, retention_days = await archive_settings_service.queue_concurrency()
                await asyncio.to_thread(
                    purge_old_records, database, retention_days=retention_days
                )
            except Exception:  # noqa: BLE001 - housekeeping boundary
                logging.getLogger(__name__).exception(
                    "queue_retention_failed",
                    extra={"error_code": "QUEUE_RETENTION_FAILED"},
                )
            if app_settings.telegraph_enabled:
                # A dedicated client with no cookies or auth headers: the page
                # images come from third-party hosts that must never see a
                # credential belonging to this deployment.
                telegraph_client = httpx.AsyncClient(
                    timeout=60,
                    follow_redirects=False,
                    transport=telegraph_transport,
                )
                application.state.telegraph_service = TelegraphService(
                    database,
                    app_settings.work_path,
                    http_client=telegraph_client,
                    limits=FetchLimits(
                        concurrency=app_settings.telegraph_concurrency,
                        max_images=app_settings.telegraph_max_images,
                        max_image_bytes=(
                            app_settings.telegraph_max_image_bytes
                        ),
                        max_total_bytes=(
                            app_settings.telegraph_max_total_bytes
                        ),
                        timeout_seconds=float(
                            app_settings.telegraph_timeout_seconds
                        ),
                    ),
                    require_filecount_match=(
                        app_settings.telegraph_require_filecount_match
                    ),
                    page_count_policy_provider=(
                        archive_settings_service.telegraph_page_count_policy
                    ),
                    work_path_provider=archive_settings_service.work_path,
                    concurrency_provider=(
                        application.state.system_settings_service.source_concurrency
                    ),
                    resolver=telegraph_resolver,
                )
            if app_settings.torrent_enabled:
                # qBittorrent is a local service on a private network, so this
                # client follows redirects and keeps its own SID cookie; the
                # ExHentai client is reused for the `.torrent` fetch because
                # that request needs the gallery Cookie.
                torrent_client = httpx.AsyncClient(
                    timeout=30,
                    follow_redirects=True,
                    transport=torrent_client_transport,
                )
                application.state.torrent_service = TorrentService(
                    database,
                    app_settings.work_path,
                    config_provider=(
                        archive_settings_service.torrent_client
                    ),
                    credentials_provider=(
                        lambda: _exhentai_credentials(connection_manager)
                    ),
                    http_client=exhentai_client,
                    client_http_client=torrent_client,
                    poll_seconds=float(app_settings.torrent_poll_seconds),
                    work_path_provider=archive_settings_service.work_path,
                    notify=(lambda **data: application.state.event_bus.publish(
                        EVENT_DOWNLOAD, **data
                    )),
                    account_scope=connection_manager.use_kind,
                    # Read off application.state per delivery: the conversion service
                    # is constructed further down in this same scope, so the
                    # name is not bound yet and the module-level accessor is
                    # shadowed by that local. This also means a settings change
                    # applies without a restart.
                    auto_pack=(
                        lambda candidate_id: (
                            application.state.conversion_service
                            .dispatch_pending_packs(candidate_id)
                        )
                    ),
                )
            download_service = DownloadService(
                database,
                app_settings.work_path,
                reclaim_pack=lambda: application.state.conversion_service.reclaim_running_jobs(),
                manual_enqueue=lambda candidate_id: enqueue_manual_candidate(candidate_id,
                    database=database, orchestrator=application.state.review_orchestrator,
                    download_service=application.state.download_service),
                # Handed out by the connection manager because it owns the
                # session: a second reader of the credential store would be a
                # second place that has to know how the api pair is encoded.
                telegram_user_client=(
                    lambda: _required(
                        application,
                        "connection_manager",
                        TELEGRAM_USER_UNAVAILABLE,
                    ).telegram_user_context()
                ),
                exhentai_download=(
                    lambda candidate_id: application.state.exhentai_service
                    .download_archive_for_candidate(candidate_id)
                ),
                # Read off `application.state` per delivery rather than captured:
                # both services are optional by configuration, and a job that routes
                # to a source this deployment does not run must fail as 503 rather
                # than as an AttributeError inside the download loop.
                telegraph_download=(
                    lambda candidate_id, **kwargs: _required(
                        application, "telegraph_service", TELEGRAPH_UNAVAILABLE
                    ).download_for_candidate(candidate_id, **kwargs)
                ),
                exhentai_preflight=(
                    lambda candidate_id: application.state.exhentai_service
                    .preflight_archive_for_candidate(candidate_id)
                ),
                telegraph_preflight=(
                    lambda candidate_id: _required(
                        application, "telegraph_service", TELEGRAPH_UNAVAILABLE
                    ).preflight_for_candidate(candidate_id)
                ),
                torrent_push=(
                    lambda candidate_id: _required(
                        application, "torrent_service", TORRENT_UNAVAILABLE
                    ).push_for_candidate(candidate_id)
                ),
                stop_pack=(lambda task_id: application.state.conversion_service.stop_attempt(task_id)),
                cleanup_removals=(lambda: application.state.archived_work_service.process_removals()),
                sync_metadata=(lambda: application.state.archived_work_service.process_metadata_syncs()),
                account_scope=connection_manager.use_kind,
                telegram_user_source=connection_manager.resolve_telegram_user_source,
                exhentai_source=DownloadAccountPool(connection_manager).select,
                # Auto-pack a finished download into a CBZ. The idempotent
                # conversion insert makes the torrent route's own auto-pack a
                # no-op here, so a single conversion job is created per
                # candidate no matter how many completions fire.
                auto_pack=(
                    lambda candidate_id: (
                        application.state.conversion_service
                        .dispatch_pending_packs(candidate_id)
                    )
                ),
                auto_pack_enabled=(
                    archive_settings_service.auto_pack_after_download
                ),
                work_path_provider=archive_settings_service.work_path,
                # Publishing carries ids only: the browser answers by calling
                # the REST endpoint, so the stream never becomes a second,
                # possibly stale, source of job state.
                notify=(
                    lambda **data: application.state.event_bus.publish(
                        EVENT_DOWNLOAD, **data
                    )
                ),
            )
            application.state.download_service = download_service
            application.state.archive_settings_service = archive_settings_service
            application.state.toolchain_commands = ToolchainCommands(database, archive_settings_service,
                notify=lambda **data: application.state.event_bus.publish(EVENT_REFRESH, **data))
            # Always constructed, even with AI mode off: the settings tab has
            # to be reachable to configure it, and the service is inert until a
            # chain is saved. One dedicated client with no cookies and no
            # credentials of its own -- the API key rides per request.
            ai_client = httpx.AsyncClient(
                timeout=60,
                follow_redirects=False,
                transport=ai_transport,
            )
            application.state.ai_service = AiProviderService(
                database,
                archive_settings_service,
                http_client=ai_client,
            )
            application.state.ai_network_commands = AiNetworkCommands(database, application.state.ai_service,
                notify=lambda **data: application.state.event_bus.publish(EVENT_REFRESH, **data))
            # The candidate gate's 「跟随全局 / 本页单独指定」 switch. Registered
            # here because the system settings service owns that key and the
            # provider service has no business importing it; the archive-path
            # reader is derived in the service's own constructor.
            application.state.ai_service.register_scope_source(
                CHAIN_SCOPE_CANDIDATE,
                application.state.system_settings_service
                .ai_candidate_model_source,
            )
            # The AI candidate gate is attached here rather than at construction
            # because the connection manager (which owns the ingestor) is built
            # before this service is. Attaching it also means a deployment with
            # no AI configuration leaves the gate off with no extra checks.
            connection_manager.attach_candidate_admission(
                CandidateAdmissionService(
                    application.state.ai_service,
                    application.state.system_settings_service,
                )
            )
            # Linux and Docker images ship no archiver, so fetch the pinned
            # official 7-Zip build once per version if it is missing.
            if app_settings.archive_toolchain_auto_install:
                await application.state.toolchain_commands.ensure()
            conversion_service = ConversionService(
                database,
                app_settings.work_path,
                app_settings.library_path,
                settings_service=archive_settings_service,
                data_path=app_settings.data_path,
                # The packaging queue publishes on its own channel. Downloads
                # and packaging are two queues in the interface, so a client
                # watching one must not be woken by the other.
                notify=(
                    lambda **data: application.state.event_bus.publish(
                        EVENT_CONVERSION, **data
                    )
                ),
                # Read off `application.state` per job, like `auto_pack` above:
                # the ExHentai service is built further down this same startup,
                # and a deployment without credentials never attaches one at all.
                # A book must not be packed before its gallery has been read --
                # the library path and the whole of ComicInfo.xml come out of
                # that metadata.
                metadata_enricher=(
                    lambda candidate_id: _enrich_candidate_metadata(
                        application, (candidate_id,)
                    )
                ),
                # The path decision's other half. Passed in rather than looked
                # up through `application.state` per job because AI mode is a
                # routing choice, not a per-job fact: a book's path must not
                # change depending on whether the service happened to be
                # attached when the worker claimed it.
                ai_service=application.state.ai_service,
                # The global AI master switch: off means AI mode falls back to
                # the template without a model call, even while `/settings/paths`
                # still shows 「AI 生成」 as the configured choice.
                system_settings_service=application.state.system_settings_service,
                # The move half of a 「重新计算路径」 job, resolved through
                # `application.state` because the archive service is built
                # immediately below this one -- the two depend on each other and
                # this is the direction that closes the loop without a cycle.
                refile=(
                    lambda candidate_id, relative_path: application.state.
                    archived_work_service.refile_work(
                        candidate_id,
                        relative_path,
                        operator_name="ai",
                        # The job holds this book's `CONVERSION_RUNNING` row; the
                        # guard that stops a page racing a pack would refuse it.
                        allow_while_running=True,
                    )
                ),
            )
            application.state.conversion_service = conversion_service
            await conversion_service.start(supervisor=supervisor)
            # Built after the conversion service because re-download can chain
            # into packaging, and it takes that entry point rather than
            # importing it: the two services are constructed here in dependency
            # order and nowhere else. It reads its roots through the archive
            # settings service for the reason the packer does -- an operator who
            # corrects a directory expects the next removal to validate against
            # the new tree, not the one that was configured at startup.
            application.state.archived_work_service = ArchivedWorkService(
                database,
                app_settings.library_path,
                app_settings.work_path,
                settings_service=archive_settings_service,
                conversion_enqueue=conversion_service.enqueue_for_candidate,
                # A removal, rename or re-download changes the download queue,
                # so it announces on the download channel. Packaging chained off
                # a re-download announces itself on the packaging channel from
                # inside the conversion service.
                notify=(
                    lambda candidate_id: application.state.event_bus.publish(
                        EVENT_DOWNLOAD, candidate_id=candidate_id
                    )
                ),
            )
            tag_translator = None
            if app_settings.tag_translation_enabled:
                tagdb_client = httpx.AsyncClient(
                    timeout=60,
                    follow_redirects=True,
                    transport=tagdb_transport,
                )
                tag_translator = await _load_tag_translator(
                    app_settings.data_path, tagdb_client
                )
            application.state.tag_translator = tag_translator
            exhentai_service = ExHentaiService(
                database,
                app_settings.work_path,
                app_settings.library_path,
                credentials_provider=(
                    lambda: _exhentai_credentials(connection_manager)
                ),
                http_client=exhentai_client,
                translator=tag_translator,
                account_scope=connection_manager.use_kind,
                account_pool=MetadataAccountPool(connection_manager),
                archive_requests=ArchiveRequests(database, secret_store),
                work_path_provider=archive_settings_service.work_path,
            )
            application.state.exhentai_service = exhentai_service
            # Started here rather than beside the sweeper below: reading a
            # gallery has no dependency on the download worker, and a candidate
            # that has just been created should not wait for the packaging half
            # of startup to be read. The callable resolves the service through
            # `application.state` per pass -- built above this line, but the
            # guard in `_enrich_candidate_metadata` is what makes a deployment
            # without credentials a no-op instead of an AttributeError.
            application.state.metadata_scrape_worker = MetadataScrapeWorker(
                database,
                scrape=(
                    lambda candidate_ids: _enrich_candidate_metadata(
                        application, candidate_ids
                    )
                ),
            )
            await application.state.metadata_scrape_worker.start(supervisor=supervisor)
            if app_settings.thumbnails_enabled:
                # Covers come from the same image hosts the preview fetcher
                # talks to, so this client carries no cookie either: a cover is
                # public art, and sending the gallery Cookie to a CDN would
                # leak the credential for nothing.
                thumbnail_client = httpx.AsyncClient(
                    timeout=30,
                    follow_redirects=True,
                    transport=thumbnail_transport,
                )
                checker = (
                    (lambda url: check_image_url(url, resolver=thumbnail_resolver))
                    if thumbnail_resolver is not None
                    else check_image_url
                )
                application.state.thumbnail_service = ThumbnailService(
                    database,
                    app_settings.data_path / "thumbnails",
                    thumbnail_client,
                    image_url_checker=checker,
                )
            await download_service.start(supervisor=supervisor)
            # Started after the download service because an approval enqueues a
            # job, and a sweep that fired before the worker existed would leave
            # the queue holding rows nothing was claiming yet.
            application.state.auto_approval_sweeper = AutoApprovalSweeper(
                database,
                application.state.review_orchestrator,
                application.state.system_settings_service,
                # A rule reads metadata, so the sweep enriches the batch before
                # judging it: a candidate whose gallery has not been read is not
                # 「no rule matched」, it is a decision taken with no evidence.
                metadata_enricher=(
                    lambda candidate_ids: _enrich_candidate_metadata(
                        application, candidate_ids
                    )
                ),
                notify=lambda **data: application.state.event_bus.publish(EVENT_CANDIDATE, **data),
            )
            await application.state.auto_approval_sweeper.start(supervisor=supervisor)
            if application.state.torrent_service is not None:
                # Parked jobs are read from the database each pass, so this
                # also re-attaches to whatever the client kept working on
                # while EhBot was down.
                await application.state.torrent_service.start(supervisor=supervisor)
        except WorkerAlreadyRunning:
            raise
        except (OSError, ValueError, sqlite3.Error) as exc:
            application.state.startup_errors.append(str(exc))
            # `exception` rather than `error`: the message on `app.state`
            # reaches the dashboard, but only the traceback says which of the
            # dozen startup steps raised, and this handler catches three
            # different exception families.
            logging.getLogger(__name__).exception(
                "application_startup_failed", extra={"error_code": "STARTUP_FAILED"}
            )
        except BaseException:
            await close_services()
            raise
        try:
            yield
        finally:
            await close_services()
    return lifespan


__all__ = ["build_lifespan", "seed_state"]
