"""design §4.5 screen 16 *The settings area's look*, *The parts every page draws* (TD-2894, built by TD-2899): the six
pages behind the gear draw one rail, one page head, one tab strip and one delete row, and the five defects the review
of 2026-12-01 found are gone — the sans face bundled, every control inheriting it, the rail held under the top bar, the
team and set wrappers keeping the page's gap, and the gauge's words under it."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from conftest import scratch_dir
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

MIDDLE = "@media (max-width: 1100px) {"  # a phone and the middle (design §4.5 *Widths*)
TOUCH = "@media (max-width: 720px), (pointer: coarse) {"


def _blocks(head: str) -> list[str]:
    """The body of every `head { … }` block at a line's start, each closed by a `}` at a line's start."""
    return [part.split("\n}\n", 1)[0] for part in CSS.split("\n" + head)[1:]]


def _area_touch() -> str:
    """The hit-area rule's query: the settings area's one block for a phone or a touch screen."""
    (block,) = [b for b in _blocks(TOUCH) if ".setarea .flmove button" in b]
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
    assert "--t-field" not in block, "a field's size is the block's every page shares (tests/test_ui_widths.py)"
    assert (
        ".briefspage textarea" in CSS
        and '<textarea class="mono" name="text"' in (TEMPLATES / "briefs.html").read_text()
    )


def test_an_unsaved_flows_name_keeps_its_size():
    rule = ".setarea .page.flowspage .flhead input.input.flname"
    assert "font-size: var(--t-title)" in _rule(rule) and "font-weight: 600" in _rule(".flhead .flname")
    # a phone's field size is the same 16 px, so the shared block's rule changes nothing in it
    assert "--t-title: 16px" in CSS and "--t-field: 16px" in CSS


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
        ".setarea .flmove button { min-width: 40px; }",
        ".setpage .setboard .setpicks label { display: flex; flex-wrap: wrap; align-items: center; gap: 0 .35em;"
        " min-height: 40px; }",
        ".setarea .page a:not(.btn):not(.teamtab) { position: relative; padding-block: 13px; }",
        ".setarea .page .toollists a:not(.btn):not(.teamtab) { display: inline-block; padding-block: 0;"
        " line-height: 40px; }",
        # a cure's links on the team page: neither 38 px high nor over the stop's − under them (TD-3221)
        ".setarea .page .cure a:not(.btn) { display: inline-block; padding-block: 0; line-height: 40px; }",
        # and its presses (Sign in, Clear pin), which the desk's rule draws as words in the line: on a touch window at
        # 721 px and over too, a line as tall, the selector one class more than the desk's so it wins (TD-3271)
        ".setarea .page .cure .btn.link { display: inline-block; height: auto; min-height: 0; padding-block: 0;"
        " line-height: 40px; vertical-align: baseline; }",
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


def test_an_edited_cards_heading_and_rows_share_their_columns():
    # each row is a grid of its own, so a column sized by its content starts elsewhere on each (TD-3188)
    (cols,) = re.findall(r"\n\.flrec\.edit :is\(\.flhrow, \.flerow\) \{ grid-template-columns: ([^;]*); \}", CSS)
    assert cols == "120px minmax(0, 1fr) 320px"
    assert "nowrap" not in "".join(re.findall(r"\.flrec\.edit \.flnext \{([^}]*)\}", CSS)), "a wide limit wraps"


def test_a_stacked_cards_next_is_no_wider_than_its_card():
    # a pick is as wide as its longest option until something above it has a width (TD-3189)
    (phone,) = [b for b in _blocks("@media (max-width: 720px) {") if ".flhrow { display: none; }" in b]
    (to,) = re.findall(r"\.flrec\.edit \.flerow \.to \{([^}]*)\}", phone)  # the narrow card's block says the same
    assert "justify-self: start" in to and "max-width: 100%" in to
    assert "max-width: 100%" in _rule(".flrec.edit .flans > :is(input, select)")


def test_the_rail_scrolls_inside_the_window():
    rail = _rule(".setrail")
    assert "max-height: calc(100dvh - var(--barh) - 12px)" in rail and "overflow-y: auto" in rail
    (row,) = [b for b in _blocks(MIDDLE) if ".setrail { position: static;" in b]
    assert "max-height: none" in row, "on a phone and in the middle it is a row, not held"


# ---- TD-3169: the middle, 721 to 1100 px ----


def test_the_rail_is_a_row_and_the_chips_are_drawn_up_to_1100_px():
    """Design §4.5 *Widths*: the rail, the section chips and the flow pick change at 1100 px, each card at 720."""
    (rail,) = [b for b in _blocks(MIDDLE) if ".setrail { position: static;" in b]
    for rule in (
        ".setrail .raillabel { display: none; }",
        ".setarea > .page { max-width: none; padding-left: 16px; padding-right: 16px; }",
        ":is(.setrail, .setchips).fade-r { mask-image:",
    ):
        assert rule in rail, rule
    (chips,) = [b for b in _blocks(MIDDLE) if ".setchips { display: flex;" in b]
    assert ".setrail .railsecs { display: none; }" in chips
    (flows,) = [b for b in _blocks(MIDDLE) if ".flcols {" in b]
    for rule in (
        ".flhrow, .flerow { grid-template-columns: 120px minmax(0, 1fr) 210px; }",
        ".fllist .flitems { display: none; }",
        ".fllist .flpick { display: flex;",
        ".fladd .flpal { display: block;",
    ):
        assert rule in flows, rule
    # what screen 16 says of a phone alone stays a phone's
    phone = "\n".join(_blocks("@media (max-width: 720px) {"))
    middle = rail + chips + flows
    for rule in (
        ".sethead .setheadright { flex-basis: 100%; }",
        ".teamtabs { flex-wrap: nowrap;",
        ".flhrow { display: none; }",
        ".setpage .setrepohead { display: none; }",
        ".briefspage .bhead { display: none; }",
        ".toolspage .tlname { grid-area: name; }",
    ):
        assert rule in phone and rule not in middle, rule


RAIL_PROBE = """
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  addEventListener: noop, querySelector: () => null, querySelectorAll: () => [] });
const onResize = [];
global.window = { matchMedia: () => ({ matches: false, addEventListener: noop }),
  addEventListener: (t, f) => { if (t === "resize") onResize.push(f); } };
global.document = { documentElement: el(), body: el(), addEventListener: noop, createElement: el,
  querySelector: () => null, querySelectorAll: () => [] };
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
// a desk's rail, 170 px with nothing beyond it, then a row of 600 px whose marked link stands at 500 to 580
const on = { offsetWidth: 80, getBoundingClientRect: () => ({ left: 500 - rail.scrollLeft }) };
const classes = new Set();
const rail = { clientWidth: 170, scrollWidth: 170, left: 0, addEventListener: noop, querySelector: () => on,
  getBoundingClientRect: () => ({ left: 0 }),
  get scrollLeft() { return this.left; },
  set scrollLeft(v) { this.left = Math.max(0, Math.min(v, this.scrollWidth - this.clientWidth)); },
  classList: { toggle: (c, set) => (set ? classes.add(c) : classes.delete(c)) } };
const said = [];
const say = () => said.push([rail.scrollLeft, [...classes].sort().join(" ")]);
const resize = (c, s) => { rail.clientWidth = c; rail.scrollWidth = s; onResize.forEach((f) => f()); say(); };
window.AO.railFade(rail); say();
resize(360, 600);              // the window narrows to a row: the marked link comes into view, the fade with it
rail.scrollLeft = 0; resize(360, 600);  // the same width again (a phone's address bar): where the person left it
resize(700, 700);              // it all fits
console.log(JSON.stringify(said));
"""


def test_a_window_that_narrows_to_the_row_brings_the_marked_page_into_view():
    """`AO.railFade` runs as itself at every width, with no reload (§4.5 screen 16 *The rail*)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rail's fade is JavaScript, and nothing else runs it")
    probe = scratch_dir("ao-rail-fade-") / "probe.js"
    probe.write_text(RAIL_PROBE, encoding="utf-8")
    out = subprocess.run([node, str(probe), str(STATIC / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [[0, ""], [240, "fade-l"], [0, "fade-r"], [0, ""]]
    # the section chips take the same fade
    assert 'AO.railFade($(".setchips"));' in (STATIC / "app.js").read_text(encoding="utf-8")
