"""design §4.5 *Widths*, *What holds on every page* (TD-2895, built by TD-3166): on a phone or a touch screen every page
shares one block for its fields, its presses and its rows, a disabled control's reason is drawn beside it, and a rail
taller than its window scrolls inside itself. What a browser measures of them, `scripts/page_widths.py` reads."""

from __future__ import annotations

import pathlib
import re

import pytest

from shiftlead.ui import app as ui

UI = pathlib.Path(ui.__file__).parent
TEMPLATES = UI / "templates"
STYLE = (UI / "static" / "app.css").read_text(encoding="utf-8")
TOUCH = "\n@media (max-width: 720px), (pointer: coarse) {"

pytestmark = pytest.mark.unit


def _shared() -> str:
    (block,) = [b.split("\n}\n", 1)[0] for b in STYLE.split(TOUCH)[1:] if ".offwhy" in b.split("\n}\n", 1)[0]]
    return block


def _rule(sel: str, css: str = STYLE) -> str:
    m = re.search(r"(?m)^\s*" + re.escape(sel) + r" \{([^}]*)\}", css)
    assert m, f"no rule {sel}"
    return m.group(1)


def test_one_block_says_every_fields_size():
    block = _shared()
    assert re.search(r":is\(input, select, textarea\):not\(.*\) \{ font-size: var\(--t-field\) !important; \}", block)
    assert re.search(r":is\(input, select\):not\(.*\) \{ min-height: 40px; \}", block)
    assert ".xterm-helper-textarea" in block, "the terminal's hidden input is not a field"
    others = [b.split("\n}\n", 1)[0] for b in STYLE.split(TOUCH)[1:] if b.split("\n}\n", 1)[0] != block]
    assert others and not any("--t-field" in b for b in others)


def test_the_shared_block_leaves_the_top_bar_and_the_44px_places():
    block = _shared()
    (presses,) = [r for r in block.splitlines() if r.lstrip().startswith(":is(button, summary")]
    assert ".topbar *" in presses and "min-height: 40px" in presses
    # Focus's put-away rail is 44 px at a phone's width: the 40 px ones are a tablet's alone
    assert ".railbtn" not in block
    assert "\n@media (pointer: coarse) and (min-width: 721px) {\n  .focus .side.rail { width: 44px; }" in STYLE


def test_up_nexts_moves_are_side_by_side_under_a_finger():
    assert "flex-direction: column" in _rule(".repopage .bgut .qmoves")
    assert "flex-direction: row" in _rule(".repopage .bgut .qmoves", _shared())
    assert "min-width: 40px" in _rule(".qmove", _shared())


def test_the_inboxs_rail_scrolls_inside_the_window():
    rail = _rule(".inboxwrap > .rail")
    assert "max-height: calc(100dvh - var(--barh) - 24px)" in rail and "overflow-y: auto" in rail


# ---- a disabled control's reason ----

WORDS = "an .offwhy line"
# every control a template or a script draws off with its reason in a `title`, and how a touch screen says the same
REASONS = {
    ("builtins.html", "after the switch-over"): WORDS,
    ("builtins.html", "{{ b.delete_why }}"): "the note beside it",
    ("card.html", "not ready to close"): WORDS,
    ("inbox_row.html", "a promote is in flight"): WORDS,
    ("inbox_row.html", "press it on {{ e.press_on }}"): "the note beside it",
    ("new.html", "{{ o.why }}"): "the option's own words",
    ("repo_facet.html", "the ledger's history could not be read"): WORDS,
    ("settings.html", "{{ p.cannot }}"): WORDS,
    ("repo_head.html", "{{ h.share }}"): WORDS,
    ("repo_head.html", "{{ h.blocked }}"): WORDS,
    ("spend_part.html", "the ledger holds nothing before this period"): WORDS,
    ("spend_part.html", "this is the current period"): WORDS,
    ("team.html", "after the switch-over"): WORDS,
    ("team.html", "{{ o.title }}"): WORDS,
    ("team.html", "{{ sw.unserved }}"): "the line under the page's head",
    ("team.html", "{{ sw.start_refused }}"): "the note beside it",
    ("team_press.html", "{{ g.start_refused }}"): "the note beside it",
    ("team.html", "Refused until"): "the line under the page's head",
    ("team.html", "{{ del_why }}"): "the note beside it",
    ("team_switched.html", "{{ c.cannot_run }}"): "the option's own words, and the line under the pick",
    ("app.js", "${esc(u.why)}"): "the note beside it",
    ("app.js", '${esc(v.note || "")}'): "the line under Add member",
    ("app.js", "another entry shares a name with this line"): "the row's own words",
}


def _off_with_a_title() -> list[tuple[str, str]]:
    files = [*TEMPLATES.glob("*.html"), UI / "static" / "app.js", UI / "static" / "flows.js", UI / "static" / "team.js"]
    return [
        (f.name, m)
        for f in sorted(files)
        for m in re.findall(r'\b(?:disabled|aria-disabled="true") title="([^"]*(?:"[^"]*"\)\})?)', f.read_text("utf-8"))
    ]


def test_every_control_drawn_off_says_why_without_a_hover():
    """A new one fails here until it is given its words, or its place in the table says where the page has them."""
    found = _off_with_a_title()
    unsaid = [(f, t) for f, t in found if not any(f == g and t.startswith(s) for g, s in REASONS)]
    assert unsaid == []
    gone = [(g, s) for g, s in REASONS if not any(f == g and t.startswith(s) for f, t in found)]
    assert gone == [], "the table names a control no file draws"
    for (name, said), how in REASONS.items():
        if how == WORDS:
            text = (TEMPLATES / name).read_text("utf-8")
            assert "offwhy" in text[text.index(said) :], (name, said)


def test_a_reason_is_small_print_drawn_by_touch_alone():
    assert re.search(r"(?m)^\.offwhy \{ display: none; \}", STYLE)
    assert "display: block" in _rule(".offwhy:not([hidden])", _shared())


def test_spend_says_why_an_arrow_is_off():
    def drawn(back: str, forward: str) -> str:
        v = {"views": [], "windows": [], "chips": [], "back": back, "forward": forward, "period": "Sat", "team": ""}
        text = (TEMPLATES / "spend_part.html").read_text("utf-8").split('<div class="sppicks">')[1]
        text = text.split("{% if v.team %}")[0]
        return ui.templates.env.from_string(text).render(v=v, picks={}, why="")

    assert "offwhy" not in drawn("/b", "/f")
    assert '<span class="offwhy">› this is the current period</span>' in drawn("/b", "")
    assert '<span class="offwhy">‹ the ledger holds nothing before this period</span>' in drawn("", "/f")


def test_the_schedule_says_why_a_login_is_not_offered():
    text = (TEMPLATES / "team.html").read_text("utf-8")
    part = text[text.index("{% set metered =") :]
    part = part[: part.index("{% endif %}") + len("{% endif %}")]
    sc = {"can": True, "why": "", "starts": "no schedule"}
    off = {"name": "api", "shown": "API", "disabled": True, "title": "a metered profile has no reading"}
    on = {"name": "paul", "disabled": False, "title": ""}
    draw = ui.templates.env.from_string(part).render
    assert "offwhy" not in draw(sc={**sc, "options": [on]})
    assert ">not offered: API — a metered profile has no reading<" in draw(sc={**sc, "options": [on, off]})
    assert ">not here<" in draw(sc={**sc, "options": [], "can": False, "why": "not here"})


def test_a_script_that_turns_a_control_off_writes_its_reason():
    js = (UI / "static" / "app.js").read_text("utf-8")
    assert "AO.offWhy = (el, why) =>" in js
    for box, name in (("settgoff", "settings.html"), ("setpushoff", "settings.html")):
        assert js.count(f'AO.offWhy($("{"#" if name == "base.html" else "."}{box}"') == 1, box
        page = (TEMPLATES / name).read_text("utf-8")
        assert re.search(rf'<span class="offwhy[^>]*{box}[^>]* hidden></span>', page), box


# ---- the pages outside the settings area (TD-3168) ----


def _blocks(query: str) -> str:
    """Every rule under this query, the blocks together."""
    out = []
    for part in STYLE.split("\n@media " + query + " {")[1:]:
        line, _, rest = part.partition("\n")
        out.append(line if line.strip() else rest.split("\n}", 1)[0])
    assert out, query
    return "\n".join(out)


def test_the_rollups_names_give_way_and_its_bar_takes_the_rest():
    """§4.5a *Sessions: rollup*, *In the middle*: one grid whose columns each row shares; a name is cut, never its
    column's floor, and the debt bar is 140 px at least (160 with its cell's padding)."""
    desk = _rule(".rollup-list", _blocks("(min-width: 721px)"))
    middle_block = _blocks("(min-width: 721px) and (max-width: 1100px)")
    middle = _rule(".rollup-list", middle_block)
    for columns in (desk, middle):
        assert "minmax(160px, 1fr)" in columns
        names = re.search(r"grid-template-columns: minmax\((\d+)px, max-content\)", columns)
        assert names and int(names[1]) <= 240
    assert "text-overflow: ellipsis" in _rule(".rollup-list :is(.ru-rp, .ru-tm, .ru-who)")
    assert "grid-template-columns: subgrid" in _rule(
        ".rollup-list :is(thead, tbody, tr)", _blocks("(min-width: 721px)")
    )
    assert "flex-direction: column" in _rule(".rollup-list .ru-go", middle_block)
    assert "display: none" in _rule(".rollup-list .ru-who", middle_block)
    assert "flex-wrap: wrap" in _rule(".rollup-list .ru-blocks")


def test_the_rollups_members_column_has_a_bound_however_many_a_team_has():
    """§4.5a *Sessions: rollup*: a team's blocks wrap past twenty-four on a desk, and the column's cell is capped."""
    blocks = re.search(r"max-width: (\d+)px", _rule(".rollup-list .ru-blocks"))
    cell = re.search(r"max-width: (\d+)px", _rule(".rollup-list td.ru-mem"))
    assert blocks and int(blocks[1]) == 24 * 7 + 23 * 2  # 7 px a block, 2 px between
    assert cell and int(cell[1]) <= 320
    assert not re.search(r"\.ru-mem \{[^}]*white-space: nowrap", STYLE)


def test_the_new_session_form_is_one_column_on_a_phone():
    assert ".grid2 { grid-template-columns: minmax(0, 1fr); }" in _blocks("(max-width: 720px)")
    assert 'class="grid2"' in (TEMPLATES / "new.html").read_text(encoding="utf-8")


def test_spends_folded_cells_are_drawn_on_a_phone_and_a_date_only_where_one_fits():
    phone = _blocks("(max-width: 720px)")
    assert "order: 3" in _rule(".spendpage .sptable .spfold", phone)
    assert not re.search(r"\.spfold[^{]*\{[^}]*display: none", STYLE)
    assert "visibility: hidden" in _rule(".spendpage .spbar .splabel", phone)
    assert "visibility: visible" in _rule(".spendpage .spbar.tick .splabel", phone)
