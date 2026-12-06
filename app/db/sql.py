"""SQL fragments shared by `Database` and its stores (R119).

The title projection is used by the candidate list *and* by the downloaded
view; the downloaded projection names it directly. Both sides import them
from here rather than one importing `Database`.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Which language the library path template's {title} resolves to. Defined here
#: because the SQL below names it; Database imports it from this module.
TITLE_SOURCE_SETTING_KEY = "library_title_source"






METADATA_SOURCE_RANK_SQL = (
    "CASE mv.value_source WHEN 'EXHENTAI' THEN 7 WHEN 'OPERATOR' THEN 6 "
    "WHEN 'MANUAL_ADD' THEN 5 WHEN 'AI' THEN 4 "
    "WHEN 'EH_TORRENT' THEN 3 "
    "WHEN 'TELEGRAPH' THEN 3 WHEN 'FILENAME' THEN 2 "
    "WHEN 'TELEGRAM' THEN 1 WHEN 'INFERRED' THEN 0 ELSE 0 END"
)


@dataclass
class SortSpec:
    """One sortable order, both ways round.

    Two whole ORDER BY bodies rather than an expression plus a direction: a
    stable tiebreak carries its own direction and must not flip with the primary
    column (`title_value IS NULL` always sorts missing titles last, whichever way
    the title itself runs). `default` is what a request that names no direction
    gets -- 「最新发现」 already means descending, and the URL does not have to
    spell that out.
    """

    asc: str
    desc: str
    default: str = "desc"

_TITLE_LANGUAGE_SQL = (
    "CASE (SELECT value FROM archive_settings "
    f"WHERE key = '{TITLE_SOURCE_SETTING_KEY}') "
    "WHEN 'english' THEN 0 ELSE 1 END"
)


def title_subquery(candidate_ref: str) -> str:
    """The shared title resolution, for one candidate reference.

    `candidate_ref` is the SQL expression naming the candidate -- `c.id`,
    `cm.candidate_id` or a bound `?` -- so a query without an alias for
    `candidates` can still use the same resolution.
    """
    return _TITLE_SUBQUERY.format(
        candidate=candidate_ref, language=_TITLE_LANGUAGE_SQL
    )


_TITLE_SUBQUERY = (
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = {candidate} "
    " AND mv.field_name IN ('Title', 'JapaneseTitle') "
    " ORDER BY mv.is_manual DESC, "
    " CASE mv.field_name WHEN 'JapaneseTitle' THEN {language} "
    " ELSE 1 - {language} END DESC, "
    " " + METADATA_SOURCE_RANK_SQL + " DESC, "
    " mv.confidence DESC, mv.created_at DESC LIMIT 1)"
)

_DOWNLOADED_SELECT = (
    "SELECT c.id, dj.id AS job_id, dj.provider, dj.state, "
    + title_subquery("c.id")
    + " AS title_value, "
    "arch.path, arch.size_bytes AS archive_size, "
    "pack.id AS pack_job_id, pack.state AS pack_state, "
    "pack.error_code, pack.error_message, "
    "cbz.path AS cbz_path, cbz.size_bytes, cbz.page_count, "
    "cbz.library_relative_path, "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Artist' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Category' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Language' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "c.thumb_url, dj.updated_at, "
    "pin.relative_path AS pinned_path, pin.is_manual AS pinned_is_manual, "
    # The AI answer, joined so the badge is one column rather than a query per
    # row. Joined on the candidate (its primary key) so it cannot multiply rows;
    # a candidate with no suggestion simply gets NULL.
    "sug.relative_path AS ai_relative_path, "
    # The Chinese tag list and the upstream one, read here so the 已下载 card
    # can show every Chinese tag without a query per row -- the same shape
    # the candidate list selects for its own cards.
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'Tags' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    "(SELECT mv.field_value FROM metadata_values mv "
    " WHERE mv.candidate_id = c.id AND mv.field_name = 'TagsRaw' "
    " ORDER BY mv.is_manual DESC, mv.confidence DESC LIMIT 1), "
    # The filter verdict travels with the work so a flagged row can say why
    # without a second read (R60); the serializer decides whether it is shown.
    "c.filter_result, c.filter_reason, v.work_id, v.revision "
    "FROM download_jobs dj "
    "JOIN candidates c ON c.id = dj.candidate_id "
    "JOIN work_versions v ON v.candidate_id = c.id "
    "LEFT JOIN artifacts arch "
    "  ON arch.job_id = dj.id AND arch.artifact_type = 'ARCHIVE' "
    "LEFT JOIN download_jobs pack "
    "  ON pack.idempotency_key = 'convert:' || c.id "
    "LEFT JOIN artifacts cbz "
    "  ON cbz.job_id = pack.id AND cbz.artifact_type = 'CBZ' "
    "LEFT JOIN work_archive_paths pin ON pin.candidate_id = c.id "
    "LEFT JOIN ai_path_suggestions sug ON sug.candidate_id = c.id"
)


#: The two directions a dir query parameter may name.
SORT_DIRECTIONS: frozenset[str] = frozenset({"asc", "desc"})


def order_by(
    sorts: Mapping[str, SortSpec],
    key: str,
    direction: str | None,
    fallback: str = "newest",
) -> str:
    """The ORDER BY body for one request. Whitelisted: an unknown key falls back
    rather than reaching the statement text."""
    spec = sorts.get(key) or sorts[fallback]
    chosen = direction if direction in SORT_DIRECTIONS else spec.default
    return spec.desc if chosen == "desc" else spec.asc
