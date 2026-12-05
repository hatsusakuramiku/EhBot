"""The palette has to clear WCAG, and it has to be defined once.

The previous stylesheet carried its contrast claim in a comment ("3.54 on #fff")
and duplicated the whole dark palette into a `prefers-color-scheme` block, so a
single edit could leave one theme wrong and the comment still true. R105 moved
every colour to one `light-dark()` pair and this test computes the ratios from
the file, for both themes.

Only the pairs whose contrast is a requirement are checked: body text and muted
text against the surfaces they sit on, badge foregrounds against their own
backgrounds, the sidebar's ink against the sidebar, and the control border
against every surface (WCAG 1.4.11 asks 3:1 of a boundary that is the only thing
saying where a control is).
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "ui.css").read_text(
    encoding="utf-8"
)

#: Body size requires 4.5:1; a boundary requires 3:1.
TEXT = 4.5
BOUNDARY = 3.0


def _split_top_level(value: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, current = [], 0, []
    for char in value:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    if current:
        parts.append("".join(current).strip())
    return parts


_TOKEN = re.compile(r"--([\w-]+)\s*:\s*([^;]+);")


def tokens() -> dict[str, str]:
    return {name: value.strip() for name, value in _TOKEN.findall(CSS)}


_OKLCH = re.compile(
    r"oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*(?:/\s*([\d.]+)\s*)?\)"
)


def _oklch_to_luminance(lightness: float, chroma: float, hue: float) -> float:
    """Resolve an oklch colour to a WCAG relative luminance (0–1)."""
    hue_rad = math.radians(hue)
    a = chroma * math.cos(hue_rad)
    b = chroma * math.sin(hue_rad)

    l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_**3, m_**3, s_**3

    red = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    green = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    blue = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return (
        0.2126 * min(max(red, 0.0), 1.0)
        + 0.7152 * min(max(green, 0.0), 1.0)
        + 0.0722 * min(max(blue, 0.0), 1.0)
    )


def _resolve(raw: str, mode: str, table: dict[str, str], depth: int = 0) -> float:
    """Luminance of a token value in one theme, following `var()` and `light-dark()`."""
    assert depth < 8, f"token resolves too deeply: {raw}"
    value = raw.strip()

    if value.startswith("light-dark("):
        inner = value[len("light-dark(") : -1]
        parts = _split_top_level(inner)
        assert len(parts) == 2, value
        return _resolve(parts[0] if mode == "light" else parts[1], mode, table, depth + 1)

    if value.startswith("var("):
        name = value[len("var(") : -1].strip()
        assert name.startswith("--"), value
        return _resolve(table[name[2:]], mode, table, depth + 1)

    match = _OKLCH.search(value)
    assert match is not None, f"cannot read a colour from {value!r}"
    return _oklch_to_luminance(
        float(match.group(1)), float(match.group(2)), float(match.group(3))
    )


def luminance(name: str, mode: str) -> float:
    table = tokens()
    return _resolve(table[name], mode, table)


def contrast(first: str, second: str, mode: str) -> float:
    a, b = luminance(first, mode), luminance(second, mode)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


SURFACES = ("t-surface", "t-surface-raised", "t-surface-watered")
SURFACE_TOKENS = ("t-surface", "t-surface-raised", "t-bg")

TONES = ("neutral", "active", "waiting", "success", "danger", "muted")


@pytest.mark.parametrize("mode", ("light", "dark"))
@pytest.mark.parametrize("tone", TONES)
def test_a_badge_foreground_clears_the_badge_background(tone: str, mode: str) -> None:
    ratio = contrast(f"tone-{tone}-fg", f"tone-{tone}-bg", mode)
    assert ratio >= TEXT, f"{tone}/{mode}: {ratio:.2f}"


@pytest.mark.parametrize("mode", ("light", "dark"))
@pytest.mark.parametrize("ink", ("t-ink", "t-ink-muted"))
@pytest.mark.parametrize("surface", SURFACE_TOKENS)
def test_text_clears_every_surface_it_sits_on(ink: str, surface: str, mode: str) -> None:
    ratio = contrast(ink, surface, mode)
    assert ratio >= TEXT, f"{ink} on {surface}/{mode}: {ratio:.2f}"


@pytest.mark.parametrize("mode", ("light", "dark"))
@pytest.mark.parametrize("surface", SURFACE_TOKENS)
def test_a_control_border_is_visible(surface: str, mode: str) -> None:
    ratio = contrast("t-line-strong", surface, mode)
    assert ratio >= BOUNDARY, f"t-line-strong on {surface}/{mode}: {ratio:.2f}"


@pytest.mark.parametrize("mode", ("light", "dark"))
def test_the_sidebar_ink_clears_the_sidebar(mode: str) -> None:
    assert contrast("t-chrome-ink", "t-chrome", mode) >= TEXT
    assert contrast("t-chrome-ink-strong", "t-chrome", mode) >= TEXT


def test_every_colour_is_defined_once() -> None:
    """A second definition is how the two dark themes drifted apart before R105.

    Measurement tokens are exempt: the density block deliberately re-points
    `--row-height` and friends, which is the whole mechanism of the density
    toggle.
    """
    names = [
        name
        for name in re.findall(r"^\s*(--[\w-]+)\s*:", CSS, re.MULTILINE)
        if name.startswith(("--c-", "--t-", "--tone-"))
    ]
    duplicated = {name for name in names if names.count(name) > 1}
    assert not duplicated, sorted(duplicated)


def test_the_dark_theme_is_no_longer_a_copy() -> None:
    assert ':root[data-theme="dark"]' in CSS
    # The duplicated palette used to live in a media query. What remains is a
    # single button tweak; it must not carry palette tokens, or the theme has
    # two answers again.
    for block in re.findall(
        r"@media \(prefers-color-scheme: dark\)\s*\{(.*?)\n\}", CSS, re.S
    ):
        assert "--t-bg:" not in block
        assert "--tone-danger-fg:" not in block