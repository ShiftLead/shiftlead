"""TD-2573, design §4.9d *Start and Wind down*, §4.5a *team groups*: the Sessions card of a switched team draws Start or
Wind down by the team's started mark, whether a file defines the team or only `settings.yml` holds it, and no Stop
now, which a switched team does not have."""

from __future__ import annotations

import pytest
from test_ui_org import sess
from test_ui_teams import badged, client, world  # noqa: F401 — the fixtures

from shiftlead.ui import uiconf
from shiftlead.ui.app import org_layout, team_groups, templates
from shiftlead.ui.org import rollup

pytestmark = pytest.mark.unit

STARTED = {"lb-grind": {"started": {"since": "2026-11-29T06:07:12Z", "by": "person"}}}
STOPPED = {"lb-grind": {"stopped": {"at": "2026-11-30T12:16:03Z", "by": "person"}}}


@pytest.fixture(autouse=True)
def switched(monkeypatch):
    monkeypatch.setitem(uiconf._read, "switched", {})
    uiconf.set_read({"cut_over": {"at": "2026-11-28"}, "switched_teams": {"lb-grind": "ledgerboard"}})
    yield
    uiconf.set_read({})


def head(g) -> str:
    return templates.get_template("group_head.html").render(g=g)


def acts(g) -> set[str]:
    h = head(g)
    return {a for a in ("start", "stop", "stopnow") if f'data-team-act="{a}"' in h}


def one(views, marks, rows=()):
    (g,) = [g for g in team_groups(views, rows, team_marks=marks) or () if g["team"] == "lb-grind"]
    return g


def live(state="working"):
    return [sess("ao-b", "build-td-1", team="lb-grind", state=state)]


def test_a_started_team_only_settings_holds_carries_wind_down_and_no_stop_now():
    g = one(live(), STARTED)
    assert g["run"] is True and not g["defined"] and acts(g) == {"stop"}
    # with no session now it is running still: its mark says so, not its live count
    g = one([sess("ao-b", "b", team="lb-grind", state="exited")], STARTED)
    assert acts(g) == {"stop"} and "running · no session now" in head(g) and ">stopped<" not in head(g)


def test_a_stopped_team_carries_start_alone_while_its_sessions_finish_and_after():
    g = one(live(), STOPPED)
    assert g["run"] is False and acts(g) == {"start"} and "stopped · 1 finishing" in head(g)
    g = one([sess("ao-b", "b", team="lb-grind", state="closed")], STOPPED)
    assert acts(g) == {"start"} and ">stopped<" in head(g)


def test_a_team_never_started_with_no_session_has_a_card_under_its_repo():
    g = one([], {})
    assert acts(g) == {"start"} and g["repo"] == "ledgerboard" and g["ids"] == []


def test_a_switched_team_a_file_still_defines_reads_its_mark_too():
    rows = [
        {
            "name": "lb-grind",
            "manager": "person",
            "members": 0,
            "repo": "ledgerboard",
            "project": "",
            "wound_down": None,
        }
    ]
    assert acts(one(live(), STARTED, rows)) == {"stop"}
    assert acts(one(live(), STOPPED, rows)) == {"start"}


def test_a_mark_wins_over_a_concluded_or_startable_reading_and_its_press_says_nothing_it_does_not_do():
    row = {"name": "lb-grind", "manager": "person", "members": 0, "repo": "ledgerboard", "project": "", "live": 1}
    row |= {"wound_down": None, "concluded": {"names": ["build-td-1"], "at": "", "restart": False}}
    row |= {"startable": {"closes": ["build-td-1"], "leaves": []}}
    flows = {"lb-grind": {"changed": [{"act": "rename", "line": "a is now b"}]}}
    for marks, want in ((STARTED, {"stop"}), (STOPPED, {"start"})):
        (g,) = [g for g in team_groups(live("idle"), [row], flows=flows, team_marks=marks) if g["team"] == "lb-grind"]
        h = head(g)
        assert acts(g) == want and ">concluded" not in h and "data-closes" not in h and "It first" not in h
        assert 'data-moved="' not in h


def test_a_started_team_with_no_session_sorts_with_the_running_ones():
    views = [sess("ao-z", "z", team="zz", state="exited")]
    names = [g["team"] for g in team_groups(views, (), team_marks=STARTED)]
    assert names.index("lb-grind") < names.index("zz")


def test_the_rollups_menu_offers_what_the_card_does():
    for marks, want in ((STARTED, "wind-down"), (STOPPED, "start")):
        layout = org_layout(team_groups(live(), (), team_marks=marks), {}, [], live())
        (row,) = [r for r in rollup(layout, live())["rows"] if r.get("team") == "lb-grind"]
        assert want in row["acts"] and "stop-now" not in row["acts"]
        assert ("start" in row["acts"]) != ("wind-down" in row["acts"])


def test_the_sessions_page_reads_the_marks_and_a_press_reads_them_again(world, client, monkeypatch):  # noqa: F811
    _tmp, fleet = world
    fleet.sessions = [{**badged("b-1", "lb-grind"), "tail": []}]
    marks = dict(STARTED)
    real = fleet.handle

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "cut_over": {"at": "2026-11-28"}, "switched_teams": {"lb-grind": "ledgerboard"}}
        if method == "team_mark":
            marks.clear()
            marks.update(STOPPED)
            return {"change": "lb-grind: stopped"}
        got = real(method, params)
        return {**got, "team_marks": dict(marks)} if method == "host" else got

    monkeypatch.setattr(fleet, "handle", handle)
    monkeypatch.setattr("shiftlead.ui.app.teamstore.first_shape_off", lambda: True)

    def card() -> str:
        html = client.get("/").text
        at = html.index('<section class="tgroup" data-team="lb-grind"')
        return html[at : html.index('<div class="grid">', at)]

    assert 'data-team-act="stop"' in card() and 'data-team-act="stopnow"' not in card()
    assert uiconf.switched_teams() == {"lb-grind": "ledgerboard"}
    assert client.post("/api/teams/lb-grind/stop", json={}).json()["text"] == "lb-grind: stopped"
    assert 'data-team-act="start"' in card() and "stopped · 1 finishing" in card()


def test_before_the_cut_over_or_with_no_marks_the_card_is_as_it_was():
    assert one(live(), None)["run"] is None and acts(one(live(), None)) == set()
    uiconf.set_read({"cut_over": None, "switched_teams": {"lb-grind": "ledgerboard"}})
    assert uiconf.switched_teams() == {} and acts(one(live(), STARTED)) == set()


def test_a_started_switched_team_with_no_live_session_draws_its_over_its_line_note():
    """§4.5a team card **over its line** note, §4.9d *Holds new work* (TD-2540): a switched team's mark stands with no
    live session, so its card draws it then, with the switched meaning in its tooltip; a stopped one draws none."""
    mark = {"since": "", "repo": "", "crossed": [{"line": "prs", "value": 9, "limit": 8}]}
    gone = [sess("ao-b", "b", team="lb-grind", state="exited")]
    g = [g for g in team_groups(gone, (), team_marks=STARTED, balance={"lb-grind": mark}) if g["team"] == "lb-grind"][0]
    assert g["balance_note"] == "over its line: 9 open PRs, line 8"
    assert 'title="no new entry is offered to it until it clears · Settings"' in head(g)
    g = [g for g in team_groups(gone, (), team_marks=STOPPED, balance={"lb-grind": mark}) if g["team"] == "lb-grind"][0]
    assert g["balance_note"] == "" and "overline" not in head(g)


def test_the_repo_page_draws_a_switched_teams_button_by_its_mark(tmp_path, monkeypatch):
    """TD-2631, §4.5 screen 11: the Repo page's team cards are the Org's, so a switched team's reads its mark too."""
    from test_ui_repo_page import client as repo_client
    from test_ui_repo_page import fake, reading, rec

    root = str(tmp_path / "ledgerboard")
    settings = {"teams": {}, "cut_over": {"at": "2026-11-28"}, "switched_teams": {"lb-grind": "ledgerboard"}}
    for marks, want in ((STARTED, "stop"), (STOPPED, "start")):
        base = fake({root: {**reading(root), "name": "ledgerboard"}}, [rec("b-1", root, team="lb-grind")])

        class Fake(base):
            async def call(self, method, _marks=marks, **kw):
                if method == "settings":
                    return settings
                got = await super().call(method, **kw)
                return {**got, "team_marks": _marks} if method == "host" else got

        html = repo_client(monkeypatch, tmp_path, Fake).get("/repo/ledgerboard").text
        at = html.index('data-key="team:lb-grind"')
        card = html[at : html.index("</section>", at)]
        assert {a for a in ("start", "stop", "stopnow") if f'data-team-act="{a}"' in card} == {want}


def test_a_switched_teams_press_reads_the_page_again_since_no_delta_redraws_its_card():
    """TD-2573 (held by source, as the rest of the team press's script is): a switched team's button carries
    `data-run`, and its press reloads the page once no dialog is open."""
    import pathlib

    js = (pathlib.Path(__file__).resolve().parent.parent / "src/shiftlead/ui/static/app.js").read_text()
    press = js[js.index("if (btn.dataset.run !== undefined) setTimeout(") :]
    assert press[: press.index("}, 1200);")].endswith('{ if (!$("dialog[open]")) location.reload(); ')
    assert "data-run" in head(one(live(), STARTED))
