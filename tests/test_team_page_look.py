"""design §4.5 screen 16 *A team and the built-in seats* (TD-2894, built by TD-2902): the route map in one card with
*Beside the path* as rows and *Whole team* its tinted footer; the logins one card, a row per login on one grid with *if
not usable, then* on the rule between rows and **Add a login** the footer, *Tools* at its right; *When it runs* settings
rows; Built-in seats' typed field *or a node's login*, sent by the one **Add a login**, and its repos a grid three
across; and the phone shapes."""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient
from test_ui_teams import _switched_show, _switched_tools, client, world  # noqa: F401 — the fixtures

from shiftlead import team_show
from shiftlead.ui import app as app_mod
from shiftlead.ui import settings_page as setmod

STATIC = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "ui" / "static"
CSS = (STATIC / "app.css").read_text(encoding="utf-8")
LOOK = CSS.split("*A team and the built-in seats* (TD-2894, built by TD-2902)")[1]


def _rule(sel: str, css: str = CSS) -> str:
    m = re.search(r"(?m)^\s*" + re.escape(sel) + r" \{([^}]*)\}", css)
    assert m, f"no rule {sel}"
    return m.group(1)


def _phone(css: str) -> str:
    return "\n".join(b.split("\n}\n")[0] for b in css.split("@media (max-width: 720px) {")[1:])


@pytest.fixture
def team_page(world, client, monkeypatch) -> str:  # noqa: F811
    _tmp_path, fleet = world
    plain = fleet.handle
    audits = [{"name": "Docs audit", "model": "opus", "every": "6 hours", "next": None, "now": {}}]

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show(audits=audits)
        if method == "tools":
            return _switched_tools()
        if method == "team_switch_preview":
            return {"team": "solo", "choices": [{"name": "build", "current": True}], "records": []}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    return client.get("/teams/solo").text


def test_the_route_map_is_one_card_with_beside_the_path_and_whole_team_its_footer(team_page):
    page = team_page
    card = page.split('<div class="card teamcard teammapcard">')[1].split('<section class="isec">')[0]
    at = [card.index(x) for x in ('class="teammap"', 'class="teambeside"', "Beside the path", "Whole team")]
    assert at == sorted(at), "the lines, then Beside the path, then Whole team, in the one card"
    assert '<div class="teambrow kind-audit"><span class="teambname">' in card and "Docs audit" in card
    assert 'class="teamnum teamlimit teamwhole" data-most="3"' in card and "data-most-clear" in card
    assert 'class="teamlink" href="/flows">Edit on Flows</a>' in page, "a link beside the pick"
    assert "background: var(--line2)" in _rule(".teampage .teamwhole"), "the tinted footer"


def test_the_logins_are_one_card_on_one_grid_with_the_then_on_the_rule(team_page):
    page = team_page
    card = page.split('<div class="card teamcard teamlogincard">')[1].split('<section class="isec">')[0]
    rows = card.split('<li class="teamlogin"')[1:]
    then = '<li class="teamthen" aria-hidden="true"><span>if not usable, then</span>'
    assert len(rows) == 2 and card.count(then) == 1
    for row in rows:
        at = [row.index(x) for x in ('class="mono teamlnum"', 'class="teamlwho"', 'class="teamlstate"', "teamlmoves")]
        assert at == sorted(at), "number | who | state | ▲ ▼ ×"
    assert '<div class="teamusable">Usable</div>' in rows[0] and "Passed over: limited" in rows[1]
    assert rows[0].index("spends money") < rows[0].index('class="teamlstate"'), "beside the label"
    assert rows[1].index("Passed over") < rows[1].index("names none of its models"), "the state, then the idle line"
    foot = card.split('<div class="teamcardfoot">')[1]
    assert foot.index('id="teamadd"') < foot.index('class="teamlink teamtools" href="/tools">Tools</a>')
    assert "margin-left: auto" in _rule(".teampage .teamcardfoot .teamtools"), "Tools at the footer's right"
    assert "grid-template-columns: 2em minmax(0, 1fr) minmax(0, 1.3fr) max-content" in _rule(".teampage .teamlogin")


def test_the_flow_it_runs_is_named_alone_and_the_pick_is_as_wide_as_it(team_page):
    why = "cannot run here: no login offers opus"
    page = team_page
    assert '<option value="build" selected>build</option>' in page
    got = setmod.flow_pick({"choices": [{"name": "build", "current": True, "cannot_run": why}]}, "build")
    assert got["choices"][0]["cannot_run"] == why  # the reason stays the option's title; the band's line says it
    assert "field-sizing: content" in _rule(".teampage .teampick")


def test_when_it_runs_is_settings_rows_with_hairlines(team_page):
    page = team_page
    band = page.split('<div class="h2">When it runs</div>')[1].split('id="teamdelete"')[0]
    assert band.count('class="setrow') >= 3
    assert "border-top: 1px solid var(--line)" in LOOK.split(".teampage form.setcard > .setrow + .setrow")[1][:120]
    assert ".teampage .setrow {" not in CSS, "the team page's own two-column row is gone: the shared grid draws it"
    hidden = ":is(input.input, select.input, input.setin, select.setin)[hidden]"
    assert "display: none" in LOOK.split(hidden)[1][:80], "the stop time's hidden field stays hidden"


def _builtins_page(monkeypatch, repos=("alpha", "beta", "gamma", "delta")) -> str:
    doc = {"cut_over": "2026-12-01", "builtins": {"default": {"logins": ["claude-code:one", "claude-code:two"]}}}
    view = team_show.builtins_view(name="default", doc=doc, rows={}, roots=[], director=False)
    view["repos"] = [{"repo": r, "set": "default"} for r in repos]

    async def call(method, **params):
        return {**view, "tools": {"tools": []}} if method == "builtins_show" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        return c.get("/builtins/default").text


def test_built_in_seats_add_a_login_sends_the_pick_or_a_nodes_typed_login(monkeypatch):
    page = _builtins_page(monkeypatch)
    foot = page.split('<div class="teamcardfoot baddrow">')[1].split("</div>")[0]
    at = [foot.index(x) for x in ('id="baddpick"', "or a node's login", 'id="baddtyped"', 'id="badd"', "Tools")]
    assert at == sorted(at) and 'placeholder="tool:name"' in foot
    assert "baddtypedgo" not in page and page.count(">Add a login</button>") == 1
    js = (STATIC / "builtins.js").read_text(encoding="utf-8")
    # the typed login where one is typed, else the pick; both are what the press wrote (§4.5 *Responsiveness*, rule 3)
    assert "add(typed.value.trim() || pick.value, [typed, pick])" in js
    assert page.count('<li class="teamlogin"') == 2 and "if not usable, then" in page


def test_built_in_seats_repos_are_a_grid_three_across_and_one_column_on_a_phone(monkeypatch):
    page = _builtins_page(monkeypatch)
    grid = page.split('<div class="card brepos">')[1].split("</section>")[0]
    assert grid.count('<label class="brepo"><b>') == 4
    assert "grid-template-columns: repeat(3, minmax(0, 1fr))" in _rule(".brepos")
    phone = _phone(LOOK)
    assert ".brepos { grid-template-columns: minmax(0, 1fr); }" in phone
    assert ".bseat { grid-template-columns: minmax(0, 1fr); }" in phone, "a seat's row stacks"
    assert "grid-template-columns: 200px minmax(0, 1fr) minmax(0, 1fr)" in _rule(".bseat"), "name | pick | what it does"


def test_on_a_phone_the_stops_wrap_two_to_a_row_and_a_login_row_stacks():
    phone = _phone(LOOK)
    assert ".teampage .teamstop { flex: 0 1 calc(50% - 3px); }" in phone
    assert ".teampage .teamlmoves { grid-column: 1 / -1; justify-self: end; }" in phone, "▲ ▼ × at the bottom right"
