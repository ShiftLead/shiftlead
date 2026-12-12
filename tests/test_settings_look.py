"""design §4.5 screen 16 *The settings area's look*, *The parts every page draws* (TD-2894, built by TD-2899): the six
pages behind the gear draw one rail, one page head, one tab strip and one delete row, and the five defects the review
of 2026-12-01 found are gone — the sans face bundled, every control inheriting it, the rail held under the top bar, the
team and set wrappers keeping the page's gap, and the gauge's words under it."""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

STATIC = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "ui" / "static"
TEMPLATES = STATIC.parent / "templates"
CSS = (STATIC / "app.css").read_text(encoding="utf-8")

HEADS = {
    "/settings": ("Settings", "What you set for this install, and what it reads from files."),
    "/tools": (
        "Tools",
        "The coding tools found on this host: each account, how much of it is used, and the logins sessions"
        " start from.",
    ),
    "/flows": ("Flows", "The paths an entry takes from filed to merged, stage by stage."),
    "/briefs": ("Briefs", "What a stage&#39;s session is told, by kind."),
    "/teams": ("Teams", "Each team: the flow it runs, its logins in the order they are tried, and when it runs."),
    "/builtins": ("Built-in seats", "The seats outside every flow, and the logins they start on."),
}


def _rule(sel: str) -> str:
    m = re.search(r"(?m)^" + re.escape(sel) + r" \{([^}]*)\}", CSS)
    assert m, f"no rule {sel}"
    return m.group(1)


@pytest.fixture
def pages(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "nohome"))
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        yield {path: c.get(path).text for path in HEADS}


def test_every_settings_page_draws_the_rail_and_its_page_head(pages):
    for path, (name, sentence) in HEADS.items():
        page = pages[path]
        rail = page.split('<nav class="setrail"')[1].split("</nav>")[0]
        assert rail.count('class="raillabel"') == 2 and "This install" in rail and "How work runs" in rail, path
        assert rail.index(">Tools<") < rail.index("How work runs") < rail.index(">Flows<"), path
        assert rail.count('aria-current="page"') == 1 and f'class="on" aria-current="page">{name}<' in rail, path
        head = page.split('<header class="sethead">')[1].split("</header>")[0]
        assert f'<h1 class="setname">{name}' in head and f'<p class="setsentence">{sentence}</p>' in head, path
        # the readings and buttons at the head's right are Tools' alone
        assert ('class="setheadright"' in head) == (path == "/tools"), path


def test_the_five_defects_are_gone():
    # (1) IBM Plex Sans is bundled: a face for every weight the CSS sets, each file shipped
    faces = re.findall(
        r'@font-face \{ font-family: "IBM Plex Sans"; font-style: (\w+); font-weight: (\d+);'
        r'[^}]*url\("/static/vendor/(fonts/[^"]+)"\)',
        CSS,
    )
    assert {w for style, w, _ in faces if style == "normal"} >= {"400", "500", "600", "700"}
    assert all((STATIC / "vendor" / f).is_file() for _, _, f in faces)
    assert (STATIC / "vendor" / "fonts" / "OFL-ibm-plex-sans.txt").is_file()
    # (2) the rail sticks under the held top bar, not at 0
    assert "top: calc(var(--barh) + 12px)" in _rule(".setrail") and "top: 0" not in _rule(".setrail")
    # (3) the team's and the set's wrappers keep the page's gap
    assert "display: contents" in _rule("#teamset, #bset")
    # (4) the gauge's label is under the bar, never inside it
    assert "height: 10px" in _rule(".toolspage .gauge") and "height: 10px" in _rule(".teampage .gauge")
    assert ".gauge .room" not in CSS
    tools = (TEMPLATES / "tools.html").read_text(encoding="utf-8")
    gauge = tools.split('<div class="gauge')[1].split("</div>\n")[0]
    assert "room for unattended work" not in gauge
    # (5) buttons, picks and text boxes take the page's face
    assert "font-family: inherit" in _rule("button, select, textarea, input")


def test_a_kind_has_one_hue_and_never_amber():
    for kind, hue in (("design", "indigo"), ("build", "blue"), ("review", "teal"), ("audit", "pink")):
        assert re.search(rf"\.k-{kind}, \.kind-{kind} \{{ --k: var\(--hue-{hue}\); \}}", CSS), kind
    shapes = (TEMPLATES / "kind_shape.html").read_text(encoding="utf-8")
    assert '{"design": "◆", "build": "■", "review": "◎", "audit": "◔"}' in shapes
    assert 'const SHAPE = { design: "◆", build: "■", review: "◎", audit: "◔" };' in (STATIC / "flows.js").read_text()
    assert "--needs" not in CSS.split(".flowspage .toolshead")[1].split("/* a switched team's page")[0]


def test_the_audit_shape_is_drawn_not_set():
    """TD-3063: the bundled face has no ◔, so a fallback drew a faint tick; .ks-audit draws a ring, a quarter filled."""
    assert 'class="kshape ks-{{ kind }}"' in (TEMPLATES / "kind_shape.html").read_text(encoding="utf-8")
    js = (STATIC / "flows.js").read_text()
    assert 'class="kshape ks-${k}"' in js and 'class="kshape ks-audit k-audit"' in js
    rule = _rule(".kshape.ks-audit")
    for part in ("border-radius: 50%", "conic-gradient(var(--k) 0 90deg, transparent 90deg)", "color: transparent"):
        assert part in rule, part
    assert "align-self: center" in _rule(".flstrip .ks-audit")


def test_small_print_holds_four_and_a_half_to_one():
    def lum(h: str) -> float:
        c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def ratio(a: str, b: str) -> float:
        x, y = sorted((lum(a), lum(b)), reverse=True)
        return (x + 0.05) / (y + 0.05)

    for block in (CSS.split(":root {")[1].split("}")[0], CSS.split('html[data-theme="dark"] {')[1].split("}")[0]):
        tok = {
            k: v if len(v) == 7 else "#" + "".join(c * 2 for c in v[1:])
            for k, v in re.findall(r"(--[\w-]+): (#[0-9a-f]{6}|#[0-9a-f]{3})\b", block)
        }
        for ground in ("--bg", "--card", "--hover"):
            assert ratio(tok["--muted"], tok[ground]) >= 4.5, ground


def test_delete_is_the_last_row_disabled_with_its_reason_where_the_read_shows_a_refusal():
    team = (TEMPLATES / "team.html").read_text(encoding="utf-8")
    assert '"Refused while the team is started. Wind it down first." if sw.running' in team
    for f, btn in (("team.html", 'id="teamdelete"'), ("builtins.html", 'id="bdelete"')):
        t = (TEMPLATES / f).read_text(encoding="utf-8")
        row = t.split('<section class="isec setdelete">')[1].split("</section>")[0]
        assert btn in row and 'class="btn sm danger"' in row and '<span class="note">' in row, f


# ---- TD-3157: the fields, heads and tap targets left to draw as screen 16 says ----

TOUCH = "@media (max-width: 720px), (pointer: coarse) {"
FIELD = (
    ".setarea .page :is(input.input, select.input, input.setin, select.setin)"
    ':not([type="checkbox"]):not([type="radio"])'
)


def _blocks(head: str) -> list[str]:
    """The body of every `head { … }` block at a line's start, each closed by a `}` at a line's start."""
    return [part.split("\n}\n", 1)[0] for part in CSS.split("\n" + head)[1:]]


def _area_touch() -> str:
    """The hit-area rule's query: the settings area's one block for a phone or a touch screen."""
    (block,) = [b for b in _blocks(TOUCH) if ".setarea :is(.btn" in b]
    return block


def test_the_flow_lists_heads_are_section_heads():
    rule = _rule(".fllist h4, .flpal h4")
    for part in ("margin: 28px 0 10px", "font-size: var(--t-title)", "font-weight: 600", "color: var(--fg)"):
        assert part in rule, part
    assert "uppercase" not in rule and "letter-spacing" not in rule
    assert "margin-top: 0" in _rule(".fllist .flitems > h4:first-child")


SETTINGS_TEMPLATES = (
    "settings.html", "tools.html", "briefs.html", "flows.html", "team.html", "team_switched.html", "login_rows.html",
    "builtins.html", "settings_head.html", "settings_rail.html",
)  # fmt: skip


def test_every_field_takes_the_compact_field():
    """A field with neither `input` nor `setin` as a class is drawn in the browser's own look, and zooms an iPhone."""
    seen = 0
    for path in [*(TEMPLATES / f for f in SETTINGS_TEMPLATES), STATIC / "flows.js"]:
        for tag in re.findall(
            r"<(?:input|select)\b(?:\{%.*?%\}|\$\{[^}]*\}|[^>{$])*", path.read_text(encoding="utf-8")
        ):
            if re.search(r'type="(checkbox|radio|hidden)"', tag):
                continue
            seen += 1
            classes = re.search(r'class="([^"]*)', tag)
            assert classes and {"input", "setin"} & set(re.split(r"[\s$]", classes.group(1))), (path.name, tag[:120])
    assert seen > 60, "the pattern still finds the fields"
    # the keep-back field keeps its figure at the right, the forms' mono fields their face, a path its 40 em
    assert "text-align: right" in _rule(".toolspage .toolkeep") and "width" not in _rule(".toolspage .toolkeep")
    assert "JetBrains Mono" in _rule(".toolspage .input.mono:is(.toolkeep, .toolpanel *)")
    assert "width: min(40em, 100%)" in _rule(".setarea .page.toolspage .toolpanel label.wide input.input")


def test_a_touch_screens_fields_do_not_zoom_the_page():
    block = _area_touch()
    assert FIELD + " { height: 40px; font-size: var(--t-field); }" in block
    assert ".setarea .page textarea:is(.input, .mono) { font-size: var(--t-field); }" in block
    assert CSS.count("height: 40px; font-size: var(--t-field); }") == 1, "one query says a phone's field size"
    assert (
        ".briefspage textarea" in CSS
        and '<textarea class="mono" name="text"' in (TEMPLATES / "briefs.html").read_text()
    )


def test_an_unsaved_flows_name_keeps_its_size():
    rule = ".setarea .page.flowspage .flhead input.input.flname"
    assert "font-size: var(--t-title)" in _rule(rule) and "font-weight: 600" in _rule(".flhead .flname")
    # it outranks the compact field: six classes over that rule's five
    assert rule.count(".") > 2 + 1 + FIELD.count(":not(")


def test_the_small_cards_rows_are_one_column_on_a_phone():
    (block,) = [b for b in _blocks("@media (max-width: 720px) {") if ".setpage .setrow, .setpage .setvals" in b]
    assert ".setpage .setpair .setrow { grid-template-columns: minmax(0, 1fr); }" in block
    assert ".setpage .setpair .setrow > .note { grid-column: auto; }" in block


def test_hit_areas_are_forty_pixels_on_a_touch_screen():
    block = _area_touch()
    for rule in (
        '.setarea input[type="checkbox"]::after { content: ""; position: absolute; inset: -12px -5px; }',  # 16 + 24
        '.setarea .page .imark::after { content: ""; position: absolute; inset: -13px; }',  # 14 + 26
        '.setarea .page .teampill::after { content: ""; position: absolute; inset: -11px 0; }',
        ".setarea .page details.more .menu button { min-height: 40px; }",
        ".setarea .flmove button { min-width: 40px; min-height: 40px; }",
        ".setpage .setboard .setpicks label { display: flex; flex-wrap: wrap; align-items: center; gap: 0 .35em;"
        " min-height: 40px; }",
        ".setarea .page a:not(.btn):not(.teamtab) { position: relative; padding-block: 13px; }",
        ".setarea .page .toollists a:not(.btn):not(.teamtab) { display: inline-block; padding-block: 0;"
        " line-height: 40px; }",
    ):
        assert rule in block, rule


def test_a_narrow_card_is_drawn_as_a_phone_draws_it():
    (phone,) = [b for b in _blocks("@media (max-width: 720px) {") if ".flhrow { display: none; }" in b]
    (narrow,) = _blocks("@container flmain (max-width: 639.98px) {")
    assert "container: flmain / inline-size" in _rule(".flmain")
    assert phone.endswith(narrow), "the two say the same rules: a change to one is a change to both"
    assert ".flrec.edit .flnext { flex-wrap: wrap;" in narrow
    # no pick wider than its card, an audit's touching included
    assert "max-width: 100%" in _rule(".flfields label") and "min-width: 0" in _rule(
        ".flfields label > :is(input, select)"
    )
    assert "70vw" not in CSS
    # a team's reading goes under its control where the three columns do not fit
    (team,) = _blocks("@container teamcard (max-width: 679.98px) {")
    assert ".teampage form.setcard > .setrow > .note { grid-column: 2; }" in team
    assert "container: teamcard / inline-size" in CSS


def test_the_rail_scrolls_inside_the_window():
    rail = _rule(".setrail")
    assert "max-height: calc(100dvh - var(--barh) - 12px)" in rail and "overflow-y: auto" in rail
    (phone,) = [b for b in _blocks("@media (max-width: 720px) {") if ".setrail { position: static;" in b]
    assert "max-height: none" in phone, "on a phone it is a row, not held"
