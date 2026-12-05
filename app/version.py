"""The one place the running code learns its own version.

`importlib.metadata` is not enough on its own. The Docker image installs with
`uv sync --frozen --no-dev --no-install-project`, so no `ehbot` distribution is
recorded inside it; and a checkout that *was* installed editable can carry stale
metadata (this one reported 0.1.0 while `pyproject.toml` says 0.3.0rc14, which is
exactly the drift `uv lock` had in the lock file).

What both shapes do have is `pyproject.toml`: the Dockerfile COPYs it to `/app`
and a checkout has it beside `app/`. So the file is the first source, metadata is
the fallback for an install that used a wheel, and "unknown" is the last resort --
an endpoint that reports "unknown" is honest, one that reports the wrong number
is not.
"""

from __future__ import annotations

import re
from functools import lru_cache
from importlib import metadata
from pathlib import Path

_PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"

#: Anchored to the start of a line so a `version` inside an inline table (a
#: dependency pin, a tool setting) cannot be mistaken for the project's own.
_VERSION_LINE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def _from_pyproject() -> str | None:
    try:
        text = _PYPROJECT.read_text(encoding="utf-8")
    except OSError:
        return None
    match = _VERSION_LINE.search(text)
    return match.group(1) if match else None


def _from_metadata() -> str | None:
    try:
        return metadata.version("ehbot")
    except metadata.PackageNotFoundError:
        return None


@lru_cache(maxsize=1)
def app_version() -> str:
    """The project version, or the literal "unknown" when nothing can say."""
    for source in (_from_pyproject, _from_metadata):
        found = source()
        if found:
            return found
    return "unknown"


__all__ = ["app_version"]