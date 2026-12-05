"""Data shapes for the Telegraph preview-page image source."""

from __future__ import annotations

from dataclasses import dataclass


class TelegraphError(ValueError):
    """A failure the download queue can record verbatim.

    Mirrors ``ExHentaiDownloadError`` so the worker can lift ``code`` and
    ``public_message`` off any provider error without knowing the provider.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.public_message = message


class TelegraphPageCountMismatch(TelegraphError):
    """The preview page and the gallery disagree about how many pages exist.

    Not simply an error any more (R104): the gallery's `Pages` is frequently
    wrong, so the queue parks the job and asks. `can_confirm` carries the policy
    the check ran under -- `strict` still fails the job exactly as before, and
    the worker must not offer a confirmation for it.
    """

    def __init__(self, found: int, expected: int, *, can_confirm: bool) -> None:
        super().__init__(
            "TELEGRAPH_PAGE_COUNT_MISMATCH",
            f"预览页只有 {found}/{expected} 页",
        )
        self.found = found
        self.expected = expected
        self.can_confirm = can_confirm


@dataclass(frozen=True, slots=True)
class TelegraphPage:
    path: str
    url: str
    title: str | None
    author: str | None
    image_urls: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FetchedImage:
    name: str
    data: bytes
    source_url: str


@dataclass(frozen=True, slots=True)
class TelegraphFetchResult:
    """What a completed preview-page download produced.

    ``hosts`` is kept because the images never live on ``telegra.ph`` itself;
    knowing which third-party proxy served a book is what lets an operator
    tell a dead image host apart from a dead page.
    """

    page: TelegraphPage
    archive_path: str
    image_count: int
    total_bytes: int
    hosts: tuple[str, ...]


__all__ = [
    "FetchedImage",
    "TelegraphError",
    "TelegraphFetchResult",
    "TelegraphPage",
    "TelegraphPageCountMismatch",
]