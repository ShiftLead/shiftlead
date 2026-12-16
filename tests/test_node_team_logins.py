"""A node team's logins read from the node's report (design §4.9d *A team on a node*, *Where a seat's session launches*;
§4.9e *A team on a node*; TD-2769): the page, `ao team show`, `ao org` and the launch, with a report, without one,
with the link down, and after a mark or a hold. The walk over a real link is tests/test_node_login_walk.py's."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_node_tools_report import DOWN, UP, linked  # noqa: F401 — `linked` is a fixture

from sessionorc import paths, teamstore
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.models import Session
from shiftlead import cli, stage_start, team_show
from shiftlead.ui import settings_page as setmod

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
WORDS = "cm cannot run build: no login in its list offers opus on laptop"
FLOW = {
    "name": "build",
    "place": "package",
    "stages": [{"name": "Build", "key": "build", "does": "build", "model": "opus"}],
    "audits": [],
}


def _row(models=("opus",), state="signed_in", account="t:paul", **more):
    return {"state": state, "account": account, "models": list(models), **more}


def _node(rows=None, *, passed=NOW, not_ready=(), **more):
    if rows is None:
        return teamstore.HostLogins("laptop", **more)
    read = {"not_ready": list(not_ready)}
    return teamstore.HostLogins("laptop", rows, read, passed_at=passed.isoformat(), **more)


def _mark(**over):
    return {"model": "opus", "logins": ["t:grind"], "flow": "build", "at": NOW.isoformat(), **over}


def _doc(logins=("t:grind",), host="laptop", **more):
    team = {"repo": "cm", "host": host, "flow": "build", "logins": list(logins)}
    return {"cut_over": "2026-12-01", "teams": {"cm": team}, "builtins": {"default": {"logins": list(logins)}}, **more}


def _view(node, doc=None, **kw):
    head = {"word": "stopped", "sessions": 0, "by": None}
    return team_show.view("cm", doc or _doc(), {"t:home": _row()}, head, "home", FLOW, (), node=node, **kw)


# -- the reading ----------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_node_team_is_read_from_the_report_and_never_from_the_homes_logins():
    got = _view(_node({"t:grind": _row(["sonnet"])}))
    assert got["cannot_run"] == WORDS and got["note"] is None and got["on_node"] is True
    assert got["flow"]["stages"][0]["now"]["state"] == "none"
    can = _view(_node({"t:grind": _row()}))
    assert can["cannot_run"] is None and can["flow"]["stages"][0]["now"]["login"] == "t:grind"
    on_home = _view(_node({"t:grind": _row()}), _doc(logins=["t:home"]))
    assert on_home["cannot_run"] == WORDS, "a login of the home's own is not the node's"


@pytest.mark.unit
def test_a_usable_login_whose_models_the_node_has_not_read_is_a_wait():
    got = _view(_node({"t:grind": _row([], models_unread=True)}))
    assert got["cannot_run"] is None and got["flow"]["stages"][0]["now"]["state"] == "waits"


@pytest.mark.unit
def test_a_login_the_report_lacks_says_whether_its_tool_is_not_installed_there():
    cards = [
        {"adapter": "codex", "supported": True, "installed": False},
        {"adapter": "odd", "supported": False, "installed": False},
    ]
    doc = _doc(logins=["t:gone", "codex:c", "odd:o", "t:grind"])
    rows = _view(_node({"t:grind": _row()}, not_ready=cards), doc)["logins"]
    assert [(x["state"], x["why"]) for x in rows[:3]] == [
        ("absent", "not on laptop"),
        ("absent", "codex is not installed on laptop"),
        ("absent", "not on laptop"),
    ]
    assert rows[3]["state"] == "signed_in"


@pytest.mark.unit
def test_with_no_report_held_nothing_is_checked_and_a_mark_is_still_drawn():
    got = _view(_node())
    assert got["cannot_run"] is None and got["note"] == "not checked: laptop has not reported its logins"
    assert got["builtins_note"] == got["note"] and got["builtins_cannot_run"] == []
    assert got["logins"][0]["state"] == "not_read"
    marked = _view(_node(), node_mark=_mark())
    assert (marked["cannot_run"], marked["note"]) == (WORDS, got["note"])
    large = _view(_node(why="laptop's report is too large to read"))
    assert large["note"] == "not checked: laptop's report is too large to read"


@pytest.mark.unit
def test_a_down_links_report_is_read_and_says_how_old_it_is():
    node = _node({"t:grind": _row(["sonnet"])}, up=False)
    assert _view(node)["cannot_run"] == WORDS
    for ago, words in ((90, "1m"), (7300, "2h"), (200000, "2d"), (5, "5s")):
        assert team_show.node_note(node, NOW + timedelta(seconds=ago)) == f"as laptop reported {words} ago"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("after", "models", "stands"), [(1, ["opus"], False), (0, ["opus"], True), (-1, ["opus"], True)]
)
def test_a_mark_is_left_unread_only_by_a_strictly_later_report_with_a_login_offering_the_model(after, models, stands):
    node = _node({"t:grind": _row(models)}, passed=NOW + timedelta(seconds=after))
    assert (_view(node, node_mark=_mark())["cannot_run"] == WORDS) is stands
    sets = team_show.set_node_cannot_run(
        "default", "the sweeper", ["t:grind"], "opus", {"laptop": _mark()}, {"laptop": node}
    )
    assert bool(sets) is stands
    waits = _node({"t:grind": _row(models, state="limited")}, passed=NOW + timedelta(seconds=1))
    assert _view(waits, node_mark=_mark())["cannot_run"] is None, "a login unusable now still offers it: a wait"


@pytest.mark.unit
def test_a_set_is_read_on_each_node_a_team_of_a_repo_using_it_runs_on():
    teams = {
        "cm": {"repo": "cm", "host": "laptop", "logins": []},
        "x": {"repo": "x", "host": "box", "logins": []},
        "other": {"repo": "o", "host": "third", "logins": []},
        "here": {"repo": "h", "host": "home", "logins": []},
    }
    doc = {
        "cut_over": "2026-12-01",
        "teams": teams,
        "builtins": {"default": {"logins": ["t:home", "t:grind", "t:none"]}, "cheap": {"logins": ["t:home"]}},
        "repos": {"o": {"builtins": "cheap"}},
    }
    nodes = {"laptop": _node({"t:grind": _row(["sonnet"])}), "third": teamstore.HostLogins("third")}
    homes = {"t:home": _row(["opus", "sonnet", "haiku"])}
    got = team_show.builtins_view(
        name="default", doc=doc, rows=homes, roots=[], director=False, nodes=nodes, here="home"
    )
    assert got["nodes"] == ["box", "laptop"], "not third, whose repo uses another set, nor the home"
    lead = next(s for s in got["seats"] if s["key"] == "tech-lead")
    want = f"default cannot run the tech lead: no login in its list offers {lead['model']} on laptop"
    assert lead["cannot_run"] is None and lead["node_cannot_run"] == {"laptop": want}
    assert (lead["node_now"]["laptop"]["state"], lead["node_now"]["box"]["state"]) == ("none", "not_read")
    assert got["node_notes"] == ["not checked: box has not reported its logins"]
    assert [(x["state"], x.get("on")) for x in got["logins"]] == [
        ("signed_in", None),
        ("signed_in", "laptop"),
        ("not_read", None),
    ]
    tab = {s["name"]: s["node_cannot_run"] for s in got["sets"]}
    assert want in tab["default"] and tab["cheap"] == []


# -- the holds ------------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_hold_ends_by_a_report_strictly_after_its_last_refusal_with_a_login_offering_the_model():
    holds = teamstore.NODE_HOLDS
    team, seat = teamstore.team_owner("cm"), teamstore.seat_owner("default", "sweeper")

    def read(*families):
        return {"tools": [{"adapter": "t", "accounts": [{"key": "a", "models": {"families": list(families)}}],
                           "logins": [{"name": "grind", "account": "a", "state": "signed_in"}]}]}  # fmt: skip

    def at(secs):
        return (NOW + timedelta(seconds=secs)).isoformat()

    for owner in (team, seat):
        holds.refuse(owner, "laptop", "opus", "words", now=NOW - timedelta(hours=1))
        holds.refuse(owner, "laptop", "opus", "words", now=NOW)
    holds.refuse(team, "box", "opus", "words", now=NOW)
    doc = _doc()
    assert teamstore.drop_cured_holds(doc, "laptop", read("opus"), at(0)) == [], "the refusal's own second"
    assert teamstore.drop_cured_holds(doc, "laptop", read("opus"), at(-60)) == [], "after the first, not the last"
    assert teamstore.drop_cured_holds(doc, "laptop", read("sonnet"), at(5)) == [], "no login offers it"
    assert sorted(teamstore.drop_cured_holds(doc, "laptop", read("opus"), at(5))) == sorted([team, seat])
    assert [o for o, _m, _at in holds.on("box")] == [team] and not holds.on("laptop"), "another node's stays"


@pytest.mark.unit
def test_a_hold_stands_where_the_reports_time_cannot_be_read_and_none_held_clears_nothing():
    """TD-3228: a report with no readable `passed_at` ends no hold, and a node with no hold has none to end."""
    holds, owner = teamstore.NODE_HOLDS, teamstore.team_owner("cm")
    read = {"tools": [{"adapter": "t", "accounts": [{"key": "a", "models": {"families": ["opus"]}}],
                       "logins": [{"name": "grind", "account": "a", "state": "signed_in"}]}]}  # fmt: skip
    holds.refuse(owner, "laptop", "opus", "words", now=NOW)
    for passed in (None, "not a time", ""):
        assert teamstore.drop_cured_holds(_doc(), "laptop", read, passed) == []
        assert [o for o, _m, _at in holds.on("laptop")] == [owner], passed
    assert teamstore.drop_cured_holds(_doc(), "box", read, (NOW + timedelta(hours=1)).isoformat()) == []
    assert [o for o, _m, _at in holds.on("laptop")] == [owner], "a report of another node clears nothing"


def _report(families=("opus",), state="signed_in", not_ready=(), **login):
    return {"host": "laptop", "read_at": "2026-12-12T00:00:00+00:00", "switched": True, "not_ready": list(not_ready),
            "tools": [{"adapter": "t", "label": "T", "installed": True, "supported": True, "found": [], "accounts": [
                {"key": "t:paul", "billing": "subscription", "models": {"families": list(families)}}],
             "logins": [{"name": "grind", "folder": "/p/grind", "account": "t:paul", "state": state, "settings": {},
                         **login}]}]}  # fmt: skip


def _settings():
    doc = _doc()
    (paths.home() / "settings.yml").write_text(json.dumps(doc))


def _sync(agent):
    """`call` as a stage pass makes it, from a thread, onto the fixture agent's own methods."""
    loop = asyncio.get_running_loop()

    def call(method, **kw):
        return asyncio.run_coroutine_threadsafe(getattr(agent, f"rpc_{method}")(**kw), loop).result(20)

    agent.links["laptop"].pop("switched", None)  # its greeting has not said yet
    return call


def _launch(kind="stages", key="build"):
    return SimpleNamespace(model="opus", launch=SimpleNamespace(host="laptop"), pick=(kind, key), on_set=None)


async def test_the_homes_reading_and_its_launch_follow_the_report(linked, monkeypatch):  # noqa: F811
    """The Done when, on the home: no report, *not checked* and sent; a report with the only login pinned away, *cannot
    run* and none sent; the pin cleared, sent. The set's seat the same."""
    _settings()
    call = _sync(linked)

    async def both():
        team = await asyncio.to_thread(stage_start.on_node, call, "cm", _launch())
        seat = await asyncio.to_thread(stage_start.on_set_node, call, _launch("builtins", "tech-lead"), "tech-lead")
        shown = await linked.rpc_team_show(team="cm", entries=False)
        return team, seat, shown

    names = {"profile": "", "seat_model": "opus", "login_list": ["t:grind"]}
    team, seat, shown = await both()
    assert team == names and seat == names, "with no report the launch is sent, and the node checks it"
    assert shown["note"] == "not checked: laptop has not reported its logins" and shown["cannot_run"] is None
    linked.take(read=_report(["opus", "sonnet"], pin="sonnet"))
    team, seat, shown = await both()
    assert team is None and seat is None
    assert shown["cannot_run"] == "cm cannot run build: no login in its list offers opus on laptop"
    assert any("tech lead" in w and w.endswith("on laptop") for w in shown["builtins_cannot_run"])
    linked.take(read=_report(["opus", "sonnet"]))
    team, seat, shown = await both()
    assert team == names and seat == names and shown["cannot_run"] is None


async def test_a_report_after_a_refusal_ends_the_hold_and_an_earlier_cure_does_not(linked, monkeypatch):  # noqa: F811
    _settings()
    owner, holds = teamstore.team_owner("cm"), teamstore.NODE_HOLDS
    holds.refuse(owner, "laptop", "opus", "words", now=datetime.now(UTC) - timedelta(minutes=1))
    linked.take(read=_report(["sonnet"]))
    assert holds.held(owner, "laptop", "opus") == "words"
    linked.take(read=_report(["opus"]))
    assert holds.held(owner, "laptop", "opus") is None
    holds.refuse(owner, "laptop", "opus", "again", now=datetime.now(UTC) + timedelta(minutes=1))
    linked.take(unchanged=True, read_at="x")
    assert holds.held(owner, "laptop", "opus") == "again", "refused after the report"
    holds.clear(owner, "laptop", "opus")
    holds.refuse(owner, "laptop", "opus", "once more", now=datetime.now(UTC) - timedelta(minutes=1))
    linked.take(unchanged=True, read_at="x")
    assert holds.held(owner, "laptop", "opus") is None, "an unchanged pass is later than the refusal too"


async def test_a_team_on_a_host_that_is_no_node_of_the_home_reads_no_logins(linked):  # noqa: F811
    """TD-3228: a team's host the home does not know reads as no report held, its logins empty, rather than refusing."""
    doc = _doc(host="nowhere")
    (paths.home() / "settings.yml").write_text(json.dumps(doc))
    got = await linked._host_logins("nowhere", doc)
    assert (got.host, got.rows, got.read, got.held) == ("nowhere", {}, None, False)
    assert got.why == "nowhere has not reported its logins"
    shown = await linked.rpc_team_show(team="cm", entries=False)
    assert shown["note"] == "not checked: nowhere has not reported its logins" and shown["cannot_run"] is None


async def test_a_built_in_seats_fill_on_a_node_starts_nothing_the_report_reads_as_cannot_run(linked):  # noqa: F811
    _settings()
    s = Session(id="ao-tl", name="tl", host="laptop", dir="/d", kind="agent", adapter="t", profile="")
    s.seat, s.builtin, s.seat_model, s.login_list = {"trigger": "asks"}, "techlead", "opus", ["t:grind"]
    linked._seat_set = lambda _s: ("default", "tech-lead")
    assert (await linked._node_seat_list(s)) is not None, "no report: the node's refusal is the check"
    linked.take(read=_report(["sonnet"]))
    assert await linked._node_seat_list(s) is None and linked.unfillable[s.id] == "cannot run"
    linked.take(read=_report(["opus"], state="limited"))
    assert (await linked._node_seat_list(s)) is not None, "one that offers it and is limited is a wait, sent as today"


async def test_a_weekly_reset_is_refused_for_a_node_team_with_a_report_held(linked):  # noqa: F811
    _settings()
    linked.take(read=_report())
    rule = {"start": "reset", "login": "t:grind", "window": "week"}
    with pytest.raises(RpcError, match="not for a team on a node"):
        await linked.rpc_set_settings(teams={"cm": {"schedule": rule}})


async def test_a_flow_pick_for_a_node_team_is_judged_by_its_report(linked):  # noqa: F811
    _settings()
    doc = settings_mod.load()
    assert await linked._team_rows(doc, "cm") is None, "none held: not checked"
    linked.take(read=_report(["sonnet"]))
    rows = await linked._team_rows(doc, "cm")
    row = {
        "name": "lean",
        "doc": {"stages": [{"name": "B", "model": "opus"}]},
        "place": "package",
        "problems": [],
        "shadowed": None,
    }
    why = team_show.cannot_pick("cm", row, doc["teams"]["cm"], rows, "home")
    assert why == "cannot run here: cm cannot run lean: no login in its list offers opus on laptop"
    assert team_show.cannot_pick("cm", row, doc["teams"]["cm"], None, "home") is None


# -- the page and the verbs -----------------------------------------------------------------------


def _text(monkeypatch, path, show, tools, **replies):
    from fastapi.testclient import TestClient

    from sessionorc import hosts
    from shiftlead.ui import app as app_mod

    async def call(method, **params):
        if method == "tools":
            return tools if params.get("host") == "laptop" else {"host": "home", "switched": True, "tools": []}
        return {"team_show": show, **replies}.get(method, [] if method == "list" else {})

    monkeypatch.setattr(app_mod, "agent_call", call)
    monkeypatch.setattr(hosts, "nodes", lambda: {"laptop": {}})
    monkeypatch.setattr(hosts, "is_node", lambda: False)
    with TestClient(app_mod.create_app()) as c:
        r = c.get(path)
    assert r.status_code == 200, r.text
    return r.text


def _drawn(node, read):
    return setmod.switched_team(_view(node), read)


@pytest.mark.unit
def test_the_pages_band_offers_the_reports_logins_and_keeps_the_typed_one():
    read = _report()
    read["tools"][0]["logins"].append({"name": "spare", "label": "Spare", "account": "t:paul", "state": "signed_in"})
    sw = _drawn(_node({"t:grind": _row()}), read)
    assert [o["key"] for o in sw["can_add"]] == ["t:spare"] and sw["on_node"] is True and sw["note"] is None
    held_none = _drawn(_node(), {"host": "laptop", "reported": False, "link": DOWN})
    assert held_none["can_add"] == [] and held_none["on_node"] is True
    assert setmod.switched_schedule(None, sw)["starts"] == "not for a team on a node"


def _prose(capsys, node):
    cli._team_show_prose(_view(node))
    return capsys.readouterr().out


@pytest.mark.unit
def test_ao_team_show_and_ao_org_say_what_the_page_says(capsys, monkeypatch):
    out = _prose(capsys, _node({"t:other": _row(["sonnet"])}))
    assert WORDS in out and "not on laptop" in out
    out = _prose(capsys, _node())
    assert "not checked: laptop has not reported its logins" in out and "not reported yet" in out
    monkeypatch.setattr(cli.settings_mod, "read", _doc)
    monkeypatch.setattr(cli, "call_sync", lambda m, **kw: _view(_node({"t:grind": _row(["sonnet"])})))
    line = f"{WORDS} — add a login whose account offers opus"
    assert cli._cannot_run() == {"cm": line}, "`ao org`'s line, before any launch"


@pytest.mark.unit
def test_the_team_page_draws_the_node_reading(monkeypatch):
    from sessionorc import settings as settings_module

    monkeypatch.setattr(settings_module, "read", _doc)
    monkeypatch.setattr(settings_module, "load", _doc)
    held = {"switched_teams": {"cm": "cm"}, "cut_over": "2026-12-01"}
    doc = _doc(logins=["t:grind", "codex:c", "t:gone"])
    cards = [{"adapter": "codex", "supported": True, "installed": False, "label": "Codex"}]
    node = _node(
        {"t:grind": _row(["sonnet"])}, not_ready=cards, up=False, passed=datetime.now(UTC) - timedelta(hours=3)
    )
    show = {**_view(node, doc), "version": "v"}
    text = _text(monkeypatch, "/teams/cm", show, {**_report(["sonnet"]), "link": DOWN}, settings=held)
    assert WORDS in text and "as laptop reported 3h ago" in text
    assert "codex is not installed on laptop" in text and "not on laptop" in text and "not read here" not in text
    assert "t:paul" in text or "grind" in text
    none = {**_view(_node()), "version": "v"}
    text = _text(monkeypatch, "/teams/cm", none, {"host": "laptop", "reported": False, "link": UP}, settings=held)
    assert "not checked: laptop has not reported its logins" in text and "on laptop: not reported yet" in text
    assert 'id="teamaddtyped"' in text and 'id="teamaddpick"' not in text


@pytest.mark.unit
def test_the_new_form_lists_a_nodes_reported_logins_and_types_one_where_none_is_held(monkeypatch):
    from sessionorc import settings as settings_module

    monkeypatch.setattr(settings_module, "read", _doc)
    monkeypatch.setattr(settings_module, "load", _doc)
    up = [{"name": "home", "up": True, "why": ""}, {"name": "laptop", "up": True, "why": ""}]
    for read, typed in ((_report(["opus"]), False), ({"host": "laptop", "reported": False, "link": UP}, True)):
        text = _text(monkeypatch, "/new?host=laptop", {}, read, hosts=up)
        field = re.search(r'<span id="typedfield"[^>]*>|id="typedfield"[^>]*', text).group(0)
        assert ("hidden" in field) is not typed, field
        option = re.search(r'<option[^>]*data-host="laptop"[^>]*>', text)
        assert (option is None) is typed
        if option:
            assert 'value="t:grind"' in option.group(0) and 'data-models="opus"' in option.group(0)
