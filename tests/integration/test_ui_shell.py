"""Rendered-shell tests (R3).

These assert on the HTML rather than on the navigation model, because the
failures R3 exists to prevent are template failures: a second navigation
structure that drifts from the first, a page that loses the design tokens, an
overlay with no way out for a keyboard. `tests/unit/test_web_shell.py` covers the
model underneath.
"""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.web.routes import NAV_ITEMS


def make_settings(root: Path) -> Settings:
    return Settings(
        data_path=root / "data",
        library_path=root / "library",
        work_path=root / "work",
        app_secret_key="test-secret-key-with-at-least-32-characters",
        tag_translation_enabled=False,
        archive_toolchain_auto_install=False,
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


def _client(tmp_path: Path) -> tuple[TestClient, Settings]:
    settings = make_settings(tmp_path)
    client = TestClient(create_app(settings))
    client.__enter__()
    authenticate(client, settings)
    return client, settings


#: Every `<a>` carrying the current-page marker, captured with its own href.
#: `re.S` because the attribute sits on the line after `href` in `base.html`.
_CURRENT_LINK = re.compile(r'<a\b[^>]*?href="([^"]+)"[^>]*?aria-current="page"', re.S)


def test_every_page_marks_exactly_one_destination_as_current(
    tmp_path: Path,
) -> None:
    client, _ = _client(tmp_path)
    try:
        for path in (
            "/",
            "/candidates",
            "/candidates/all",
            "/candidates/needs-info",
            "/candidates/approved",
            "/candidates/rejected",
            "/candidates/failed",
            "/manual-add",
            "/activity",
            "/activity/packing",
            "/activity/history",
            "/settings/connections",
            "/settings/sources",
            "/settings/auto-approval",
            "/settings/archive",
            "/settings/paths",
            "/settings/passwords",
            "/settings/system",
        ):
            body = client.get(path).text
            marked = _CURRENT_LINK.findall(body)
            # The invariant is about destinations, not occurrences: several
            # navigations render the marker for the same page (the sidebar, the
            # mobile drawer, and on a converted page its own tab strip), and
            # that is not a defect. Two *different* hrefs claiming to be the
            # current page is -- a screen reader reads out both. An empty set
            # means the page fell out of the navigation tree.
            assert set(marked) == {path}, f"{path} marked {sorted(set(marked))}"
    finally:
        client.__exit__(None, None, None)


#: The two navigations as rendered, so their links can be compared as sets.
#: Matching the block first keeps a page's own links (the tab strips) out of it.
_SIDEBAR = re.compile(r'<aside class="ui-sidebar">.*?</aside>', re.S)
_TAB_BAR = re.compile(r'<nav class="ui-tabbar".*?</nav>', re.S)
_HREF = re.compile(r'href="([^"]+)"')


def _hrefs(block: str) -> set[str]:
    return set(_HREF.findall(block))


def test_the_phone_tab_bar_and_the_sidebar_offer_the_same_domains(
    tmp_path: Path,
) -> None:
    # This is the regression the phase exists to close: `base.html` used to
    # hardcode the navigation twice, and the mobile one carried a 历史 link the
    # sidebar never gained. Both are rendered from NAV_ITEMS, so assert the
    # top-level destinations cannot diverge.
    client, _ = _client(tmp_path)
    try:
        body = client.get("/candidates").text
    finally:
        client.__exit__(None, None, None)

    sidebar = _SIDEBAR.search(body)
    tabbar = _TAB_BAR.search(body)
    assert sidebar is not None and tabbar is not None
    top = {item.path for item in NAV_ITEMS}
    assert _hrefs(sidebar.group(0)) & top == _hrefs(tabbar.group(0)) & top
    # One link per domain: the phone bar is a navigator, not a menu.
    assert tabbar.group(0).count('href="') == len(NAV_ITEMS)


def test_every_domain_page_reaches_its_own_children(tmp_path: Path) -> None:
    # R52 removed the phone's second-level drawer: a domain's sub-pages are
    # chosen on the page itself, through its `ui.tabs` strip -- plus the
    # candidates page head for 手动添加, which is a nav child but not a status
    # tab. So the invariant became per-domain reachability rather than "every
    # destination rendered on every page".
    client, _ = _client(tmp_path)
    try:
        for item in NAV_ITEMS:
            if not item.children:
                continue
            body = client.get(item.path).text
            missing = [
                child.path
                for child in item.children
                if f'href="{child.path}"' not in body
            ]
            assert not missing, f"{item.path} cannot reach {missing}"
    finally:
        client.__exit__(None, None, None)


def test_the_phone_shell_has_no_second_level_menu(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/downloaded").text
    finally:
        client.__exit__(None, None, None)

    assert 'aria-label="分区导航"' not in body
    assert 'data-side="bottom"' not in body
    assert 'aria-haspopup="dialog"' not in body


def test_shell_provides_the_accessibility_primitives(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/").text
    finally:
        client.__exit__(None, None, None)

    # A keyboard user must be able to get past 14 navigation links.
    assert 'class="skip-link" href="#main"' in body
    assert 'id="main"' in body
    # The live region has to exist before anything writes to it: creating a
    # region and filling it in the same tick is the classic silent announcement.
    assert 'aria-live="polite"' in body
    assert 'aria-label="主导航"' in body


def test_theme_is_applied_before_first_paint(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/").text
    finally:
        client.__exit__(None, None, None)

    head = body.split("</head>")[0]
    # Inline and in <head>: a deferred script would paint the light theme for
    # one frame on every navigation, which reads as a flash on every click.
    assert "ehbot.theme" in head
    assert "<script>" in head
    # `auto` must never reach the DOM as an attribute value -- neither theme
    # selector matches `[data-theme="auto"]`, so it would silently mean "light".
    assert 'data-theme="auto"' not in body


def _ui_css() -> str:
    """The stylesheet as text.

    Read from disk rather than through the client: these are assertions about
    the stylesheet's content, and fetching it would only prove it is served.
    """
    return (
        Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "ui.css"
    ).read_text(encoding="utf-8")


def test_no_page_carries_the_legacy_light_lock(tmp_path: Path) -> None:
    # R9 rewrote the last three pre-refactor pages, so `data-legacy="true"` and
    # the `.ui-main[data-legacy]` rule that pinned a page to light are both gone.
    # This asserts the direction of travel: a new page must be built on `ui.css`,
    # not by reintroducing an escape hatch that opts out of the theme.
    client, _ = _client(tmp_path)
    try:
        pages = [
            client.get(path).text
            for path in ("/", "/manual-add", "/activity", "/candidates", "/ui-kit")
        ]
    finally:
        client.__exit__(None, None, None)

    for body in pages:
        assert "data-legacy" not in body


def test_ui_css_is_the_only_stylesheet(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        shell = client.get("/").text
        # The login page does not extend `base.html` -- there is no navigation to
        # show somebody who is not signed in -- so it links its own stylesheet and
        # is the one that would be left behind by a cleanup done in `base.html`.
        login = client.get("/login").text
        missing = client.get("/static/app.css")
    finally:
        client.__exit__(None, None, None)

    for body in (shell, login):
        assert "ui.css" in body
        assert "app.css" not in body
    # Deleted, not merely unlinked: a stylesheet still being served is a
    # stylesheet a future page can link again.
    assert missing.status_code == 404


def test_vendored_assets_are_served_not_fetched(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/").text
        for asset in re.findall(r'src="(/static/[^"]+)"', body):
            assert client.get(asset).status_code == 200, asset
    finally:
        client.__exit__(None, None, None)

    # No CDN: the container runs without outbound access to unpkg or jsdelivr,
    # and a pinned vendored file is the only way the version stays fixed.
    assert "unpkg.com" not in body
    assert "cdn.jsdelivr.net" not in body


def test_ui_kit_requires_authentication(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path))) as client:
        response = client.get("/ui-kit", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_ui_kit_renders_every_state_label_from_python(tmp_path: Path) -> None:
    from app.api.status import (
        CANDIDATE_STATUS,
        CONNECTION_STATUS,
        CONVERSION_STATUS,
        DOWNLOAD_STATUS,
    )

    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    # Every label in the gallery comes from `app/api/status.py`. If a template
    # ever writes 「已连接」 itself, the two can disagree and this is the phase
    # that removed that duplication.
    for registry in (
        CANDIDATE_STATUS,
        DOWNLOAD_STATUS,
        CONVERSION_STATUS,
        CONNECTION_STATUS,
    ):
        for code, view in registry.items():
            assert view.label in body, f"{code} label missing"
            assert f'data-tone="{view.tone}"' in body, f"{code} tone missing"


def test_ui_kit_renders_the_component_set(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    for marker in (
        'class="badge"',            # status badge
        "ui-card-cover",            # cover card
        "ui-card-cover-empty",      # ...including the no-cover branch
        "ui-cover-grid",            # cover grid
        "ui-table",                 # data table
        "ui-sort",                  # sorting
        "ui-pagination",            # pagination
        "ui-bulkbar",               # bulk toolbar
        "ui-filters",               # filter sidebar
        "ui-skeleton",              # skeleton
        "ui-progress",              # progress
        "ui-drawer",                # drawer
        "ui-dialog",                # confirm dialog
        "ui-empty",                 # empty state
        "ui-tabs",                  # tabs
        "ui-segmented",             # theme / density controls
    ):
        assert marker in body, f"{marker} is not on the gallery page"


def test_gallery_overlays_are_dismissable_by_keyboard(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    # R106: a native modal closes on Escape by itself, and the explicit close
    # button stays for pointer users. An overlay a keyboard user cannot leave is
    # worse than none.
    assert body.count("<dialog") >= 2
    assert body.count("showModal()") >= 2
    assert 'aria-label="关闭"' in body


def test_overlays_move_focus_on_open_and_return_it_on_close(
    tmp_path: Path,
) -> None:
    """Focus is watched, not initialised.

    Both overlays used to focus something with `x-init="$nextTick(...)"`, which
    runs when Alpine initialises the teleported markup -- at page load, not when
    the overlay opens. So every page carrying a confirmation dialog stole focus
    on arrival and none of them moved it when the dialog actually appeared.

    Returning focus to the trigger is the other half: both are teleported to the
    end of `<body>`, so a keyboard user who closes one lands at the bottom of the
    document unless it is put back.
    """
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    assert "$nextTick(() => $el.focus())" not in body
    # One handler per overlay: the drawer and the confirm dialog.
    assert body.count('@close="trigger && trigger.focus()"') >= 2


def test_a_confirmation_opens_on_cancel_not_on_the_destructive_button(
    tmp_path: Path,
) -> None:
    """The dialog exists because the action cannot be undone.

    Opening it with the destructive button focused means a stray Enter performs
    exactly what the second step was added to prevent, so focus lands on 取消.
    """
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    assert 'x-ref="dismiss"' in body
    # R123: focus is moved by `$nextTick` on open, not by `autofocus` -- an
    # `autofocus` inside a closed dialog makes Chromium open it on load.
    assert not re.search(r"<[^>]*\bautofocus\b[^>]*>", body)
    assert "$nextTick(() => $refs.dismiss.focus())" in body
    assert "data-dialog-close" in body


def test_no_link_carries_a_state_only_a_button_can_have(tmp_path: Path) -> None:
    """`aria-pressed` on an `<a>` announces nothing.

    It is defined on `button`, and `aria-selected` on `tab`/`option`/`row`/
    `gridcell` -- so a link carrying either has a state no assistive technology
    is required to report. The tab strip, the two view switches and the log-level
    filters all had one; they say `aria-current` now, which is the attribute a
    link has for this.
    """
    client, _ = _client(tmp_path)
    try:
        pages = [
            client.get(path).text
            for path in (
                "/",
                "/candidates",
                "/downloaded",
                "/activity",
                "/settings/system",
                "/ui-kit",
            )
        ]
    finally:
        client.__exit__(None, None, None)

    for body in pages:
        assert not re.search(r"<a\b[^>]*aria-pressed", body, re.S)
        assert not re.search(r"<a\b[^>]*aria-selected", body, re.S)


def test_aria_sort_sits_on_the_header_cell(tmp_path: Path) -> None:
    """`aria-sort` is defined on a header cell and nowhere else.

    It used to sit on the button inside the cell, where a screen reader
    announcing the column's sort order never reads it.
    """
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    assert re.search(r"<th\b[^>]*aria-sort=", body, re.S)
    assert not re.search(r"<button\b[^>]*aria-sort=", body, re.S)


def test_the_document_scrolls_clear_of_the_sticky_top_bar(tmp_path: Path) -> None:
    """An in-page jump must not land under the bar it scrolled past.

    `scroll-padding-top` only works on the scrolling element, which is the
    document -- hence the class on `<html>`, since every rule in `ui.css` stays
    class-scoped. Read from the same token the bar's height uses so the two
    cannot drift.
    """
    client, settings = _client(tmp_path)
    try:
        body = client.get("/").text
    finally:
        client.__exit__(None, None, None)

    assert 'class="ui-root"' in body
    css = (Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "ui.css").read_text(
        encoding="utf-8"
    )
    assert ".ui-root { scroll-padding-top: var(--topbar-height); }" in css
    assert "min-height: var(--topbar-height);" in css


def test_gallery_cover_urls_stay_on_the_local_proxy(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    srcs = re.findall(r'<img src="([^"]+)"', body)
    covers = [s for s in srcs if "/api/v1/thumbnails/" in s]
    assert covers, "no cover image rendered, so this test proves nothing"

    for src in srcs:
        # No image may be fetched from a third party. An upstream image host in
        # a cover `src` would leak the operator's IP to that server on every
        # page load, which is the whole reason the thumbnail proxy exists.
        host = re.match(r"https?://([^/]+)", src)
        assert host is None or host.group(1) == "testserver", src

    # And a cover in particular is the proxy path used verbatim: never rebuilt
    # here from a hash, so the route stays the single admission point.
    for src in covers:
        assert src.startswith("/api/v1/thumbnails/"), src


def test_table_cells_carry_labels_for_the_phone_layout(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    # Below 640px the header row is dropped and each cell is prefixed with its
    # `data-label`. A cell without one becomes an anonymous value on a phone.
    assert 'data-label="状态"' in body
    assert 'data-label="来源"' in body


def test_a_cover_that_has_not_arrived_shimmers_instead_of_sitting_empty(
    tmp_path: Path,
) -> None:
    """EHBot.md 8.2: the wait is visible, and it is the shape of the answer.

    Covers are lazy-loaded proxy fetches, so a grid paints before any of them
    exist. A flat rectangle reads as「this work has no cover」; the skeleton
    shimmer reads as「it is on the way」, and the image lands on top of it with
    no layout shift because the container already reserves the 2:3 box.
    """
    client, _ = _client(tmp_path)
    try:
        body = client.get("/ui-kit").text
    finally:
        client.__exit__(None, None, None)

    covers = re.findall(r'<div class="ui-card-cover"([^>]*)>\s*<?', body)
    assert covers, "no cover card rendered, so this test proves nothing"
    pending = [attrs for attrs in covers if "data-pending" in attrs]
    assert pending, "no cover is waiting, so the skeleton is never exercised"

    # Every waiting cover holds an image; 「无封面」 is a final answer, and
    # shimmering there would promise a cover that is never coming.
    for match in re.finditer(
        r'<div class="ui-card-cover"([^>]*)>\s*(<[a-z]+)', body
    ):
        attrs, first_child = match.group(1), match.group(2)
        assert ("data-pending" in attrs) == (first_child == "<img"), match.group(0)


def test_the_skeleton_attribute_is_known_to_the_css_and_the_script(
    tmp_path: Path,
) -> None:
    """Three files have to agree on one attribute name.

    The template writes it, `ui.css` animates it, and `ui.js` removes it once the
    image has loaded — CSS cannot observe an image's load state, and a lazy
    image may not even start its request until it is scrolled into view. Rename
    it in one place and the shimmer either never appears or never stops.
    """
    static = Path(__file__).resolve().parents[2] / "app" / "web" / "static"
    css = (static / "ui.css").read_text(encoding="utf-8")
    script = (static / "ui.js").read_text(encoding="utf-8")

    assert '.ui-card-cover[data-pending="true"]' in css
    assert "ui-shimmer" in css
    assert "data-pending" in script
    # `load` does not bubble, so a delegated listener has to capture; bound on
    # the document it also covers cards HTMX swaps in later.
    assert 'addEventListener("load"' in script
    assert 'addEventListener("error"' in script


def test_static_assets_carry_a_cache_policy(tmp_path: Path) -> None:
    """R105 promised immutable caching for stamped assets and a short one for
    the rest. The R110 image smoke test found the promise unkept: the branch read
    `request.url.path` *after* the mount had rewritten it, so every static file
    fell through and no `Cache-Control` was sent at all.
    """
    client, _ = _client(tmp_path)
    try:
        sheet = client.get("/static/ui.css")
        vendor = client.get("/static/vendor/htmx-2.0.4.min.js")
        mark = client.get("/static/ehbot-mark.svg")
        login = client.get("/login")
    finally:
        client.__exit__(None, None, None)

    assert sheet.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert vendor.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert mark.headers["cache-control"] == "public, max-age=3600"
    # The login page is one of the responses that must never be cached.
    assert login.headers["cache-control"] == "no-store"


def test_no_template_carries_an_inline_style() -> None:
    """R115: every `style=` attribute became a utility class.

    There were 128 of them, almost all `margin-top: var(--s-4)`: spacing that
    already had a token, written where a stylesheet cannot see it. The classes
    live in the `utilities` layer of `ui.css`; this test is what keeps the
    count at zero instead of letting the next template reintroduce one.
    """
    templates = Path(__file__).resolve().parents[2] / "app" / "web" / "templates"
    #: One exception, and it has to stay one: a skeleton's width is a runtime
    #: value a caller passes in, and no class can express an arbitrary width.
    allowed_content = {"style=\"width: {{ width }}\""}
    offenders = [
        f"{path.relative_to(templates)}:{number}"
        for path in templates.rglob("*.html")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if 'style="' in line
        and not any(ok in line for ok in allowed_content)
    ]
    assert not offenders, offenders


def test_a_closed_dialog_is_stated_to_be_hidden() -> None:
    """R124: the closed state needs an explicit rule with real specificity.

    `<dialog>` is laid out by the UA's `dialog:not([open]) { display: none }`
    -- which an author rule loses to. `.ui-dialog { display: grid }` therefore
    kept every confirmation on screen, inline at the top-left, while `close()`
    did nothing because the element was never open. `tests/web/dialog.cjs` checks
    this in Chromium; this test is the cheap guard for people without a browser
    install, and it fails on a `:where(...)` version of the rule too, because
    that has zero specificity.
    """
    stylesheet = (
        Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "ui.css"
    ).read_text(encoding="utf-8")
    assert ".ui-dialog:not([open])" in stylesheet
    assert ".ui-drawer:not([open])" in stylesheet
    closed_rule = stylesheet.split(".ui-dialog:not([open])", 1)[1].split("}", 1)[0]
    assert "display: none" in closed_rule
    assert ":where(.ui-dialog:not([open])" not in stylesheet


def test_the_shell_uses_native_dialogs_and_does_not_sweep_teleports() -> None:
    """R106 replaced the teleport machinery with `<dialog>`.

    The old sweep existed for one reason: Alpine's teleport put the dialog
    outside `#main`, so a swap could neither re-arm it (HTMX never processed
    that subtree) nor remove it (Alpine only destroys nodes it marked itself).
    A native dialog lives inside the swapped markup, so both problems disappear
    with the mechanism -- and with it the `_x_teleportBack` probe, which would
    now silently match nothing.

    This test reads the file, so what it checks is that the sweep is gone and
    the markup that replaced it is what the browser can open.
    """
    static = Path(__file__).resolve().parents[2] / "app" / "web" / "static"
    script = (static / "ui.js").read_text(encoding="utf-8")
    macros = (Path(__file__).resolve().parents[2] / "app" / "web" / "templates" / "components" / "ui.html").read_text(encoding="utf-8")

    assert "settleOverlays" not in script
    assert "_x_teleportBack" not in script
    assert "x-teleport" not in macros
    assert macros.count("<dialog class=") == 2, "drawer and confirm"
    assert "showModal()" in macros
    # Focus has to come back to the trigger; the browser closes the dialog, not us.
    assert macros.count("@close=\"trigger && trigger.focus()\"") == 2
    # The safe choice is the one under the first Enter.
    # R123: focus is moved by `$nextTick` on open. `autofocus` inside a closed
    # dialog makes Chromium open it on page load, which is the bug that made
    # every work page show the delete confirmation by itself.
    assert not re.search(r"<[^>]*\bautofocus\b[^>]*>", macros)
    assert macros.count("$nextTick(() => $refs.dismiss.focus())") == 1
    assert "data-dialog-close" in macros


def test_controls_are_border_box_and_cannot_exceed_their_parent() -> None:
    """The arithmetic every width rule in `ui.css` already assumed.

    `.ui-input` is `width: 100%` plus `padding: 8px 12px` plus a 1px border. Under
    the initial `content-box` those add up to `100% + 26px`, so every field in a
    panel, a settings column, a table toolbar or a drawer rendered 26px wider than
    the box it sat in -- pushing past its parent's rounded edge or forcing its
    flex row to wrap. That is the 「错位」 an operator reported, and no amount of
    per-component tuning fixes it while the box model is content-box.

    The universal selector is deliberate and is not the class-scoping rule being
    broken: that rule is about *appearance* -- a bare `p` or `a` reaches markup
    this stylesheet never meant to style -- while the box model is arithmetic that
    has to hold for every element, including ones added later.
    """
    css = _ui_css()

    assert "*,\n*::before,\n*::after {\n  box-sizing: border-box;\n}" in css
    # The control's own belt and braces: `max-width` beats an intrinsic width
    # (a `size` attribute, a `<select>`'s longest option) and `min-width: 0`
    # removes the flex/grid floor that stops a field shrinking into a column.
    control_rule = css.split(".ui-input, .ui-select, .ui-textarea {", 1)[1].split("}", 1)[0]
    for declaration in ("width: 100%", "max-width: 100%", "min-width: 0"):
        assert declaration in control_rule, declaration


def test_a_long_unbroken_token_cannot_widen_the_page() -> None:
    """`break-word` permits a break; only `anywhere` lowers min-content.

    This distinction is the whole bug behind a 340px horizontal scrollbar on
    /logs and 设置 → 系统 at phone width: the log text wrapped perfectly, but the
    row still reported the full URL as its **min-content contribution**, and that
    contribution is what a grid track sizes itself from. An access-log line
    carrying a URL therefore set the width of the document.

    Access-log lines are the application's own output, so this is not a
    hypothetical input -- it is what /logs shows by default.
    """
    css = _ui_css()

    # `break-word` is never the right value in this stylesheet: everywhere it
    # appeared, the element was a grid or flex item whose minimum had to drop.
    assert "overflow-wrap: break-word" not in css

    for rule in (".ui-log-event", ".ui-log-message"):
        body = css.split(rule + " {", 1)[1].split("}", 1)[0]
        assert "overflow-wrap: anywhere" in body, rule
        # `pre-wrap` is kept: the formatter's own newlines are meaningful.
        assert "white-space: pre-wrap" in body, rule

    # The row is both a grid item and a grid container, so both ends of the
    # `min-width: auto` floor have to be removed.
    row = css.split(".ui-log-row {", 1)[1].split("}", 1)[0]
    assert "min-width: 0" in row
    assert "grid-template-columns: minmax(0, 1fr)" in row


def test_a_fixed_control_width_is_a_class_not_an_inline_style() -> None:
    """An input's size is a component decision.

    The priority field carried `style="width: 6em"`. Inline, it could not follow
    the compact density, could not be corrected in one place, and was invisible to
    every rule in `ui.css`. As a class it is also `flex: 0 0 auto`, so the bulk
    bar's `flex-wrap` moves it to the next line intact instead of squeezing it.
    """
    css = _ui_css()
    markup = (
        Path(__file__).resolve().parents[2]
        / "app" / "web" / "templates" / "activity.html"
    ).read_text(encoding="utf-8")

    assert '.ui-input[data-width="narrow"]' in css
    assert 'data-width="narrow"' in markup
    assert "width: 6em" not in markup
    assert "style=\"width" not in markup
