"""Route names are unique across the two layers, and a page keeps the bare one.

`url_for(name)` returns the *first* route registered under a name, and
`api_v1_router` is included before every page router. So an API handler that
reuses a page handler's function name silently steals that page's URLs.

R57 was the first instance: `login` was defined in both layers, `url_for('login')`
resolved to `/api/v1/auth/login`, and every web login posted form data at the
JSON endpoint. R102 found two more that had survived unnoticed --
`delete_ai_provider` and `reset_parse_rules` -- where the settings forms posted
to the JSON handlers, so a delete button and a reset button did nothing an
operator could see.

The check walks both packages rather than a hand-written module list: a new
router module is covered the day it is added, and the failure names both
handlers and both paths.
"""

from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path

from fastapi import APIRouter

from app.config import Settings
from app.main import create_app

#: Packages whose modules define page or JSON routers.
_LAYERS: tuple[tuple[str, str], ...] = (
    ("app.api", "JSON"),
    ("app.web.routes", "page"),
)


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
    )


def _routes(layer: str) -> list[tuple[str, str, str, str]]:
    """Every `(module, name, method, path)` a layer's routers declare."""
    package = importlib.import_module(layer)
    found: list[tuple[str, str, str, str]] = []
    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f"{layer}.{info.name}")
        router = getattr(module, "router", None)
        if not isinstance(router, APIRouter):
            continue
        for route in router.routes:
            name = getattr(route, "name", None)
            path = getattr(route, "path", None)
            if not name or path is None:
                continue
            for method in sorted(getattr(route, "methods", None) or {"*"}):
                found.append((f"{layer}.{info.name}", name, method, path))
    return found


def test_a_route_name_is_declared_by_one_layer_only() -> None:
    by_name: dict[str, list[tuple[str, str, str, str]]] = {}
    for layer, _label in _LAYERS:
        for entry in _routes(layer):
            by_name.setdefault(entry[1], []).append(entry)

    shared = {name: entries for name, entries in by_name.items() if len(entries) > 1}
    assert not shared, "\n".join(
        f"{name}: " + ", ".join(f"{module} {method} {path}" for module, _, method, path in entries)
        for name, entries in sorted(shared.items())
    )


def test_settings_forms_keep_the_page_route_names(tmp_path: Path) -> None:
    """The two names R102 repaired, from the side the templates use.

    `url_path_for` is the same lookup `url_for` performs during rendering, so a
    green assertion here means the settings forms post to the page handlers --
    and the API handlers stay reachable under their own `api_` names.
    """
    app = create_app(make_settings(tmp_path))

    assert app.url_path_for("reset_parse_rules") == "/settings/parse/reset"
    assert app.url_path_for("delete_ai_provider", provider_id=7) == (
        "/settings/ai/providers/7/delete"
    )
    assert app.url_path_for("api_reset_parse_rules") == "/api/v1/settings/parse/reset"
    assert app.url_path_for("api_delete_ai_provider", provider_id=7) == (
        "/api/v1/settings/ai/providers/7"
    )