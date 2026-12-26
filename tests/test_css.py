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


# ---- design §4.5 screen 12 *Colour, on every page* (TD-3493) ----

# the table's values, light then dark
PAIRS = {
    "needs": (("#fcdc8a", "#5c3000"), ("#5b3d0a", "#fcd34d")),
    "working": (("#d9f2e2", "#14532d"), ("#173626", "#86efac")),
    "idle": (("#dbeafe", "#1e40af"), ("#1a2d4d", "#bfdbfe")),
    "ended": (("#e9ecf0", "#3a424d"), ("#232a33", "#c3cad4")),
    "done": (("#d0f4f0", "#0f5a52"), ("#123a3a", "#99f6e4")),
    "stalled": (("#f7d6d6", "#7f1d1d"), ("#4a2227", "#fca5a5")),
}
SOLID = ("needs", "working", "idle", "waiting", "stalled", "done")
# what a solid state token may fill: marks, lines up to 4 px and chart or meter segments, none holding words
MARKS = {
    ".sc.s-needs .sbar",
    ".sc.s-working .sbar",
    ".sc.s-idle .sbar",
    ".sc.s-waiting .sbar",
    ".sc.s-stalled .sbar",
    ".endcard .ecbar",
    ".fstrip #fmore.dotted::after",
    ".sdot.s-needs",
    ".sdot.s-working",
    ".sdot.s-idle",
    ".sdot.s-waiting",
    ".sdot.s-stalled",
    ".toolspage .toolokdot",  # something a tool lacks for unattended work is not allowed (TD-3613)
    ".rollup-list .ru-blocks i.s-working",
    ".rollup-list .ru-blocks i.s-needs",
    ".rollup-list .ru-blocks i.s-idle",
    ".qrail.b-done",
    ".qrail.b-waiting",
    ".qrail.b-needs",
    ".qseg.b-done",
    ".qseg.b-needs",
    ".qhatch",
    ".qsneeds .qhatch",
}


def _tokens(dark: bool) -> dict[str, str]:
    rules = _rules(CSS.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for want in (":root", 'html[data-theme="dark"]') if dark else (":root",):
        body = next(body for sel, body in rules if sel == want)
        out.update(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]+)\s*;", body))
    return out


def _ratio(a: str, b: str) -> float:
    def lum(h: str) -> float:
        h = h.lstrip("#")
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        c = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_quiet_pairs_are_the_tables_and_readable(dark):
    t = _tokens(dark)
    for name, themes in PAIRS.items():
        bg, fg = themes[dark]
        assert (t[f"--{name}-bg"], t[f"--{name}-fg"]) == (bg, fg), name
        assert _ratio(bg, fg) >= 4.5, name
    assert t["--primary"] == ("#3b4450" if dark else "#d8dde4")
    assert t["--primary-fg"] == ("#f1f3f6" if dark else "#1c2128")
    assert t["--primary-hover"] == ("#48525f" if dark else "#cbd1da")
    for ground in ("--primary", "--primary-hover"):
        assert _ratio(t[ground], t["--primary-fg"]) >= 4.5, ground
    assert t["--needs-word"] == ("#fcd34d" if dark else "#7a4100")
    for ground in ("--card", "--bg", "--hover", "--warn-bg", "--input"):
        assert _ratio(t[ground], t["--needs-word"]) >= 4.5, ground
    assert t["--bar"] == ("#3fae6a" if dark else "#1f9d57")


def _solid_fills(css: str) -> set[str]:
    solid = re.compile(rf"var\(--(?:{'|'.join(SOLID)})\)")
    return {
        one.strip()
        for sel, body in _rules(css)
        for decl in re.findall(r"(?:^|;)\s*background(?:-color|-image)?\s*:([^;]*)", body)
        if solid.search(decl)
        for one in sel.split(",")
    }


def test_no_rule_gives_a_solid_state_token_to_an_element_with_words():
    """A rule that fills with a solid hue is one of the marks above; an element with words takes `-bg` and `-fg`."""
    assert _solid_fills(CSS.read_text(encoding="utf-8")) == MARKS
    assert _solid_fills(".pill { color: #000; background: var(--needs); }") == {".pill"}


def test_the_amber_word_is_needs_word_off_the_amber_tint():
    bad = [
        sel
        for sel, body in _rules(CSS.read_text(encoding="utf-8"))
        if "var(--needs-fg)" in body and "var(--needs-bg)" not in body
    ]
    assert bad == []


def test_the_filled_button_darkens_by_its_own_colour():
    css = CSS.read_text(encoding="utf-8")
    assert ".btn.primary { --btn-wash: var(--primary-hover); }" in css
    assert ".btn.tko { --btn-wash: transparent; --btn-shade: brightness(.9); }" in css, "Hand back keeps its orange"
    assert ".topbar .btn.primary { height: 26px; }" in css, "+ New takes --primary as every filled button does"
