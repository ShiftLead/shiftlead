"""design §4.5 *Type scale* (TD-130, built by TD-144): the pages set their sizes as tokens on
`:root`, and no rule outside the token block names a pixel size — so a literal cannot creep back
in beside the scale, and moving `--t-body` moves every page."""

from __future__ import annotations

import pathlib
import re

import pytest

CSS = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.css"
TOKENS = (
    "--t-body",
    "--t-small",
    "--t-cap",
    "--t-title",
    "--t-head",
    "--t-field",
    "--t-mono",
    "--t-mono-s",
    "--t-btn",
    "--lh",
    "--lh-mono",
)

pytestmark = pytest.mark.unit


def _rules(css: str) -> list[tuple[str, str]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(" ".join(sel.split()), body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def test_the_tokens_are_on_root():
    root = next(body for sel, body in _rules(CSS.read_text(encoding="utf-8")) if sel == ":root")
    for t in TOKENS:
        assert re.search(rf"{re.escape(t)}:\s*[\d.]+(px)?;", root), f"{t} is not set on :root"


def test_no_rule_outside_root_names_a_pixel_font_size():
    bad = [
        f"{sel} {{ {decl.strip()} }}"
        for sel, body in _rules(CSS.read_text(encoding="utf-8"))
        if sel != ":root" and "@font-face" not in sel
        for decl in re.findall(r"font(?:-size)?\s*:[^;]*", body)
        if re.search(r"\d(px|pt)\b", decl)
    ]
    assert bad == [], "size literals outside the type scale (design §4.5):\n" + "\n".join(bad)


# ---- design §4.5 *Widths* (TD-2895, built by TD-3166): two widths, asked one way ----

WIDTHS = {"(max-width: 720px)", "(min-width: 721px)", "(max-width: 1100px)", "(min-width: 1101px)"}
NARROW = "(max-width: 720px), (pointer: coarse) and (max-height: 500px)"  # *Phone layout*'s
CONTAINERS = {"flmain (max-width: 639.98px)", "teamcard (max-width: 679.98px)", "fmotion (max-width: 419.98px)"}
UI = CSS.parents[1]


def _off_the_four(query: str) -> list[str]:
    """The width or height conditions of a media query that are none of the four; none for the narrow query."""
    if query == NARROW:
        return []
    found = re.findall(r"\([^()]*\b(?:width|height)\b[^()]*\)", query)
    return [c for c in found if c not in WIDTHS]


def test_every_width_query_is_one_of_the_four():
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    queries = [q.strip() for q in re.findall(r"@media([^{]*)\{", css)]
    assert len([q for q in queries if "width" in q]) > 20, "the pattern still finds the queries"
    assert {c for q in queries for c in _off_the_four(q)} == set()
    assert {q.strip() for q in re.findall(r"@container([^{]*)\{", css)} == CONTAINERS


def test_every_width_a_script_asks_is_one_of_the_four():
    files = [*(UI / "static").glob("*.js"), *(UI / "templates").glob("*.html")]
    asked = [
        (f.name, q)
        for f in files
        for q in re.findall(r"""(?:matchMedia\(\s*|NARROW_Q = )(["'`])(.*?)\1""", f.read_text(encoding="utf-8"))
    ]
    queries = [(name, q) for name, (_, q) in asked]
    assert ("app.js", NARROW) in queries and ("focus.html", NARROW) in queries
    assert [(name, q) for name, q in queries if _off_the_four(q)] == []
    # a query named by anything but its words is the narrow one
    calls = [(f.name, c) for f in files for c in re.findall(r"matchMedia\(([^\"'`)][^)]*)\)", f.read_text("utf-8"))]
    assert {c for _, c in calls} == {"AO.NARROW_Q"}


def test_the_width_check_catches_a_fifth_width():
    assert _off_the_four("(max-width: 640px)") == ["(max-width: 640px)"]
    assert _off_the_four("(pointer: coarse) and (max-height: 500px)") == ["(max-height: 500px)"]
    assert _off_the_four("(min-width: 721px) and (max-width: 1100px)") == []
