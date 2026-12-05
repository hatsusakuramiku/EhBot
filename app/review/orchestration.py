"""Approval orchestration shared by the page and JSON layers.

Approving a candidate is two coupled steps -- a status transition and an
enqueue on the routed source -- plus the rule that decides which source. That
logic lived inside `create_app` as a closure, so the JSON API could not reach
it without either importing `main` or reimplementing it. A second
implementation is exactly how the two layers would drift into approving
candidates the other would refuse, so it moves here and both call it.

Source routing is quality first, cost second, and ExHentai Archive Download is
deliberately never routed automatically: it spends GP, and spending a limited
resource stays an explicit operator decision.
"""

from __future__ import annotations

from collections.abc import Callable
import asyncio
from dataclasses import dataclass
import logging

from app.auto_approval.service import AutomaticApprovalService
from app.downloads.models import (
    AUTO_DOWNLOAD_PROVIDERS,
    PROVIDER_EH_TORRENT,
    PROVIDER_EXHENTAI,
    PROVIDER_TELEGRAM_USER,
    PROVIDER_TELEGRAPH,
)
from app.downloads.service import DownloadError
from app.review.models import (
    AUTO_OPERATOR,
    REVIEWABLE_STATUSES,
    REVIEW_APPROVE,
    REVIEW_REJECT,
)
from app.review.service import ReviewError, ReviewService


LOGGER = logging.getLogger(__name__)


def select_telegram_attachment(archives: list[dict], provider: str) -> dict | None:
    """Choose deterministically from persisted observations for all clients.

    Only the MTProto route remains (R103): it re-reads the message by
    `(chat_id, message_id)`, so an attachment observed by the user account is
    preferred and any archive is a usable fallback.
    """
    return next(
        (item for item in archives if item.get("account_kind") == "TG_USER"),
        archives[0] if archives else None,
    )

#: Re-exported so existing importers keep working; the name itself now lives in
#: `app.review.models`, beside the actions it signs, because the timeline has to
#: resolve it into 「自动规则」 and a second copy of the string would be a second
#: thing to keep in step.


@dataclass(frozen=True, slots=True)
class RoutedSource:
    """The provider chosen for a candidate, and the attachment if any."""

    provider: str | None
    attachment: dict | None = None

    @property
    def is_downloadable(self) -> bool:
        return self.provider is not None


class ReviewOrchestrator:
    """Coordinates review transitions with download enqueueing.

    Provider availability is supplied as callables rather than booleans because
    the torrent and Telegraph services are attached during lifespan startup:
    a value captured at construction time would report them missing forever.
    """

    def __init__(
        self,
        database,
        download_service: Callable[[], object],
        *,
        torrent_available: Callable[[], bool],
        telegraph_available: Callable[[], bool],
        telegram_user_available: Callable[[], bool] | None = None,
        exhentai_available: Callable[[], bool] | None = None,
        exhentai_auto_fallback: Callable[[], bool] | None = None,
        download_source_priority: Callable[[], tuple[str, ...]] | None = None,
    ) -> None:
        self._database = database
        self._download_service = download_service
        self._torrent_available = torrent_available
        self._telegraph_available = telegraph_available
        # Defaulted so every existing construction of this class keeps working
        # and reads as「no user account」, which is what a deployment that never
        # configures one has.
        self._telegram_user_available = (
            telegram_user_available if telegram_user_available else lambda: False
        )
        # Archive Download needs a *paid* account, which is a different fact from
        # 「the service was constructed」. Defaulted to False: a caller that never
        # wires the probe must not spend GP on the operator's behalf.
        self._exhentai_available = (
            exhentai_available if exhentai_available else lambda: False
        )
        # ... and availability is not permission. Off unless the operator said so.
        self._exhentai_auto_fallback = (
            exhentai_auto_fallback if exhentai_auto_fallback else lambda: False
        )
        self._download_source_priority = (
            download_source_priority
            if download_source_priority
            else lambda: AUTO_DOWNLOAD_PROVIDERS
        )

    def _review_service(self) -> ReviewService:
        return ReviewService(self._database)

    def route_source(self, candidate) -> RoutedSource:
        """Pick the first usable source in the operator's configured order.

        The order is a preference, not a guarantee: each provider is asked
        whether it *can* serve this particular candidate, and a provider that
        cannot is skipped rather than reported as the answer. That is what makes
        the same list work for a book with an attachment and a book that only
        has a preview link -- and what lets a deployment with no logged-in
        account fall through to the preview page instead of queueing a job that
        can only fail.

        The eligibilities, all cheap reads of data already on the candidate:

        * `TELEGRAM_USER` -- any archive attachment, because MTProto re-reads
          the message by `(chat_id, message_id)` and has no ceiling. It also
          needs the stored session to be valid right now, which is the one thing
          the connection manager tracks.
        * `TELEGRAPH` -- the message carried a preview page.
        * `EH_TORRENT` -- gdata reported a torrent and a client is configured.
        * `EXHENTAI` -- a gallery is known, a paid account is verified, **and**
          the operator allowed the automatic router to spend GP
          (`exhentai_auto_fallback`). Position in the order is not permission:
          a source ranked first is still skipped while the switch is off.

        The Bot API route is gone (R103): EhBot's bot receives messages and no
        longer fetches files, so there is no `TELEGRAM` branch to fall back to.
        """
        archives = [
            item
            for message in candidate.messages
            for item in message.attachments
            if item.get("type") == "archive"
        ]
        for provider in self._download_source_priority():
            if provider == PROVIDER_TELEGRAM_USER:
                if archives and self._telegram_user_available():
                    attachment = select_telegram_attachment(archives, PROVIDER_TELEGRAM_USER)
                    return RoutedSource(PROVIDER_TELEGRAM_USER, attachment)
            elif provider == PROVIDER_EH_TORRENT:
                if candidate.torrent_hash and self._torrent_available():
                    return RoutedSource(PROVIDER_EH_TORRENT)
            elif provider == PROVIDER_TELEGRAPH:
                if candidate.preview_url and self._telegraph_available():
                    return RoutedSource(PROVIDER_TELEGRAPH)
            elif provider == PROVIDER_EXHENTAI:
                if (
                    candidate.ex_gid
                    and self._exhentai_available()
                    and self._exhentai_auto_fallback()
                ):
                    return RoutedSource(PROVIDER_EXHENTAI)
        return RoutedSource(None)

    async def _load_reviewable(self, candidate_id: int):
        """Fetch a candidate and assert it is in a reviewable state."""
        candidate = await self._database.get_candidate(candidate_id)
        if candidate is None:
            raise ReviewError(
                "CANDIDATE_NOT_FOUND", "候选不存在或已被删除"
            )
        if candidate.status not in REVIEWABLE_STATUSES:
            raise ReviewError(
                "REVIEW_INVALID_TRANSITION",
                f"候选 #{candidate_id} 当前状态不可审核",
            )
        return candidate

    async def work_command(self, candidate_id, action, payload, operator):
        """Accept an observed review and its prepared download as one DB change."""
        from app.review.commands import WorkCommands
        commands = WorkCommands(self._database)
        receipt = await commands.inspect_review(candidate_id, action, payload)
        if receipt is not None:
            return receipt
        download, prepared = None, None
        if action == 'approve':
            try:
                candidate = await self._load_reviewable(candidate_id)
                routed = self.route_source(candidate)
                if not routed.is_downloadable:
                    raise ReviewError('CANDIDATE_NOT_DOWNLOADABLE', f'候选 #{candidate_id} 没有可用的下载来源')
                download = self._download_service()
                prepared = await download.prepare_work_download(candidate_id, routed.provider, routed.attachment)
            except (ReviewError, DownloadError):
                receipt = await commands.inspect_review(candidate_id, action, payload)
                if receipt is not None:
                    return receipt
                raise
        return await commands.review(candidate_id, action, payload, operator, download=download, prepared=prepared)

    async def review_batch(self, action, candidate_ids, versions, key, operator):
        from app.review.batches import ReviewBatches
        return await ReviewBatches(self._database, self).run(action, candidate_ids, versions, key, operator)

    async def approve_and_enqueue(
        self, candidate_ids: list[int], operator: str
    ) -> tuple[int, ...]:
        """Approve every candidate, then enqueue its download.

        Both loops are separate on purpose: every candidate is validated and
        routed before anything is written, so a batch containing one
        unroutable item fails without having half-approved the rest.
        """
        targets: list[tuple[int, RoutedSource]] = []
        for candidate_id in candidate_ids:
            candidate = await self._load_reviewable(candidate_id)
            routed = self.route_source(candidate)
            if not routed.is_downloadable:
                raise ReviewError(
                    "CANDIDATE_NOT_DOWNLOADABLE",
                    f"候选 #{candidate_id} 没有可用的下载来源",
                )
            targets.append((candidate_id, routed))

        job_ids: list[int] = []
        for candidate_id, routed in targets:
            await self._review_service().approve_candidate(
                candidate_id, operator
            )
            try:
                job_ids.append(await self._enqueue(candidate_id, routed))
            except DownloadError as exc:
                # Re-raised as a ReviewError so the caller has one exception
                # type to translate, while keeping the original code and
                # operator-facing message.
                raise ReviewError(exc.code, exc.public_message) from exc
        return tuple(job_ids)

    async def _enqueue(self, candidate_id: int, routed: RoutedSource, automatic_match=None) -> int:
        service = self._download_service()
        options = {'automatic_match': automatic_match} if automatic_match is not None else {}
        if routed.provider == PROVIDER_TELEGRAM_USER:
            result = await service.enqueue_telegram_user_download(
                candidate_id, routed.attachment or {}, **options
            )
        elif routed.provider == PROVIDER_EH_TORRENT:
            result = await service.enqueue_torrent_download(candidate_id, **options)
        elif routed.provider == PROVIDER_TELEGRAPH:
            result = await service.enqueue_telegraph_download(candidate_id, **options)
        elif routed.provider == PROVIDER_EXHENTAI:
            result = await service.enqueue_exhentai_download(candidate_id, **options)
        else:
            # Reached only if a provider is added to routing without a branch
            # here. Failing loudly beats silently enqueueing the wrong source.
            raise ReviewError(
                "PROVIDER_UNSUPPORTED",
                f"\u4e0d\u652f\u6301\u7684\u4e0b\u8f7d\u6765\u6e90\uff1a{routed.provider}",
            )
        return result.job_id

    async def reject(
        self,
        candidate_ids: list[int],
        operator: str,
        note: str | None = None,
    ) -> None:
        """Reject a batch, validating all of it before writing any of it.

        `note` is optional so the manual batch path is unchanged; automatic
        rejection passes the rule it matched so the rejected row can explain
        itself without opening the timeline.
        """
        for candidate_id in candidate_ids:
            await self._load_reviewable(candidate_id)
        for candidate_id in candidate_ids:
            await self._review_service().reject_candidate(
                candidate_id, operator, note
            )

    async def apply_automatic_decision(self, candidate_id: int) -> str | None:
        """Apply the first matching automatic rule to a candidate.

        Returns the action taken -- `REVIEW_APPROVE` or `REVIEW_REJECT` -- or
        `None` when no rule matched, so the sweeper can count the two kinds
        apart. Declines rather than raising when the decision cannot proceed:
        automatic rules are an optimisation, and a candidate they decline
        simply stays in the queue for a human.

        Approve and reject share one rule pool and one priority order --
        `matching_rule` already returns the first enabled match -- so this
        method only dispatches on the winner's action. It never applies a
        second rule: a candidate is decided by exactly one rule or by nobody.
        """
        match = await AutomaticApprovalService(self._database).matching_rule(
            candidate_id
        )
        if match is None:
            return None
        try:
            if match.rule.action == REVIEW_REJECT:
                from app.auto_approval.commit import reject_automatically
                await asyncio.to_thread(reject_automatically, self._database, candidate_id, match)
                return REVIEW_REJECT
            candidate = await self._load_reviewable(candidate_id)
            routed = self.route_source(candidate)
            if not routed.is_downloadable:
                return None
            await self._enqueue(candidate_id, routed, match)
        except (ReviewError, DownloadError) as exc:
            LOGGER.info(
                "auto_approval_skipped candidate=%d error=%s",
                candidate_id,
                exc.public_message,
            )
            return None
        return REVIEW_APPROVE


__all__ = [
    "AUTO_OPERATOR",
    "ReviewOrchestrator",
    "RoutedSource",
]
