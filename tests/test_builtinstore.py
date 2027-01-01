"""The built-in sets (design §4.9d *The built-in seats and their page*, TD-2066): the store, its four writes through
the host agent, and what the page's read says."""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest
from homes_stub import NoHomes

from sessionorc import builtinstore as bs
from sessionorc import hosts
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.agent_settings import SettingsMixin
from sessionorc.teamstore import TeamError
from shiftlead import team_show
from shiftlead.ui import settings_page as setmod

pytestmark = pytest.mark.unit


def _doc(**more):
    return {"cut_over": "2026-12-01", **more}


def _on(*nodes):
    """Switched teams whose repos use `default`, one per node, so the set is read on each (TD-2769)."""
    return {f"t-{n}": {"repo": f"r-{n}", "host": n} for n in nodes}


def _row(account="acct", models=("opus", "sonnet", "haiku"), state="signed_in", **more):
    return {"account": account, "models": list(models), "state": state, **more}


def test_a_file_with_no_default_reads_the_packages_models_and_an_empty_list():
    got = bs.sets({})
    assert list(got) == ["default"]
    assert got["default"]["models"] == bs.PACKAGE_MODELS and got["default"]["logins"] == []


def test_default_comes_first_then_the_rest_by_name_and_a_seat_left_out_runs_on_the_packages():
    doc = _doc(builtins={"zed": {"logins": []}, "default": {"models": {"sweeper": "opus"}}, "alpha": {}})
    assert list(bs.sets(doc)) == ["default", "alpha", "zed"]
    entry = bs.sets(doc)["default"]
    assert bs.model(entry, "sweeper") == "opus" and bs.model(entry, "tech-lead") == bs.PACKAGE_MODELS["tech-lead"]


def test_a_repo_with_no_pick_or_a_pick_of_no_set_reads_default():
    doc = _doc(
        builtins={"cheap": {}}, repos={"a": {"builtins": "cheap"}, "b": {"pull": True}, "c": {"builtins": "gone"}}
    )
    assert [bs.repo_set(doc, r) for r in ("a", "b", "c", "d")] == ["cheap", "default", "default", "default"]


def test_a_seat_reads_its_repos_set_and_the_first_usable_login_with_no_team_reserve():
    doc = _doc(builtins={"default": {"models": {"sweeper": "haiku"}, "logins": ["c:one", "c:two"]}})
    rows = {"c:one": _row("a", at_reserve=True), "c:two": _row("b")}
    got = bs.seat(doc, "r", "sweeper", rows)
    assert got["set"] == "default" and got["model"] == "haiku" and got["now"]["login"] == "c:two"


@pytest.mark.first_shape
def test_every_write_is_refused_before_the_marker():
    doc = {"builtins": {"x": {}}}
    v = bs.version(doc)
    for write in (
        lambda: bs.new(doc, "y"),
        lambda: bs.apply(doc, "default", {"label": "x"}, v),
        lambda: bs.delete(doc, "x", v),
        lambda: bs.pick(doc, "r", "x", v),
    ):
        with pytest.raises(TeamError, match="after the switch-over"):
            write()


def test_a_write_on_a_stale_version_is_refused():
    doc = _doc()
    was = bs.version(doc)
    bs.apply(doc, "default", {"logins": ["c:one"]}, was)
    for write in (
        lambda: bs.apply(doc, "default", {"label": "x"}, was),
        lambda: bs.pick(doc, "r", "default", was),
        lambda: bs.delete(doc, "default", was),
    ):
        with pytest.raises(TeamError, match="reload"):
            write()


def test_a_first_write_on_default_keeps_the_packages_models():
    doc = _doc()
    bs.apply(doc, "default", {"logins": ["c:one"]}, bs.version(doc))
    assert doc["builtins"]["default"]["models"] == bs.PACKAGE_MODELS


def test_a_new_set_takes_defaults_models_and_an_empty_list_and_its_name_is_unique_case_folded():
    doc = _doc(builtins={"default": {"models": {"sweeper": "opus"}, "logins": ["c:one"]}})
    bs.new(doc, "cheap", "Cheap")
    assert doc["builtins"]["cheap"] == {"label": "Cheap", "models": {"sweeper": "opus"}, "logins": []}
    for name in ("CHEAP", "Default", "no spaces", ""):
        with pytest.raises(TeamError):
            bs.new(doc, name)


def test_default_cannot_be_deleted_and_a_named_set_cannot_until_the_pick_moves():
    doc = _doc(builtins={"default": {}, "cheap": {}}, repos={"r": {"builtins": "cheap", "pull": False}})
    with pytest.raises(TeamError, match="always exists"):
        bs.delete(doc, "default", bs.version(doc))
    with pytest.raises(TeamError, match="used by r"):
        bs.delete(doc, "cheap", bs.version(doc))
    bs.pick(doc, "r", "default", bs.version(doc))
    assert doc["repos"]["r"] == {"pull": False}, "default is the key's absence, and the repo's other keys stay"
    bs.delete(doc, "cheap", bs.version(doc))
    assert "cheap" not in doc["builtins"]


def test_a_pick_of_default_on_a_repo_with_nothing_else_leaves_no_repo_row():
    doc = _doc(builtins={"cheap": {}}, repos={"r": {"builtins": "cheap"}})
    bs.pick(doc, "r", "default", bs.version(doc))
    assert "repos" not in doc


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"label": "a", "logins": []},
        {"models": {"manager": "opus"}},
        {"models": {"sweeper": "a b"}},
        {"logins": ["x"]},
    ],
)
def test_a_bad_change_is_refused(change):
    doc = _doc()
    with pytest.raises(TeamError):
        bs.apply(doc, "default", change, bs.version(doc))


def test_an_empty_label_clears_it():
    doc = _doc(builtins={"default": {"label": "Main"}})
    bs.apply(doc, "default", {"label": ""}, bs.version(doc))
    assert "label" not in doc["builtins"]["default"]


def test_cannot_run_names_the_seat_and_the_model_and_a_wait_is_not_it():
    entry = {"models": {"sweeper": "haiku"}, "logins": ["c:one"]}
    rows = {"c:one": _row(models=("opus", "sonnet"))}
    assert bs.cannot_run("default", entry, rows) == [
        "default cannot run the sweeper: no login in its list offers haiku"
    ]
    assert bs.cannot_run("default", entry, {"c:one": _row(state="limited")}) == [], "offered but unusable is a wait"
    empty = bs.cannot_run("x", {"models": {}, "logins": []}, {})
    assert len(empty) == 6 and "its login list is empty" in empty[0]


def test_where_the_org_has_a_director_the_prompts_seat_is_not_read():
    entry = {"models": {}, "logins": ["c:one"]}
    rows = {"c:one": _row(models=("opus", "haiku"))}  # sonnet offered by nothing: prompts, board, unheld
    assert any("prompts" in c for c in bs.cannot_run("d", entry, rows))
    assert not any("prompts" in c for c in bs.cannot_run("d", entry, rows, director=True))


def test_the_pages_read_says_what_each_band_draws():
    doc = _doc(
        builtins={"default": {"logins": ["c:one", "c:far"]}, "cheap": {"models": {"tech-lead": "haiku"}}},
        repos={"s": {"builtins": "cheap"}},
    )
    rows = {"c:one": _row()}
    got = team_show.builtins_view(name="default", doc=doc, rows=rows, roots=["/x/r", "/x/s"], director=True)
    assert got["used_by"] == ["r"] and got["named_by"] == []
    assert got["repos"][1] == {"repo": "s", "set": "cheap", "set_label": None}
    prompts = next(s for s in got["seats"] if s["key"] == "prompts")
    assert prompts["director"] and prompts["model"] is None
    assert next(s for s in got["seats"] if s["key"] == "sweeper")["now"]["login"] == "c:one"
    assert [lg["state"] for lg in got["logins"]] == ["signed_in", "not_read"], "a node's login is not read here"
    assert [x["name"] for x in got["sets"]] == ["default", "cheap"] and got["sets"][1]["cannot_run"]
    with pytest.raises(ValueError, match="no built-in set"):
        team_show.builtins_view(name="gone", doc=doc, rows=rows, roots=[], director=False)


def test_the_pages_prompts_seat_reads_the_login_its_fill_starts_on():
    """The page's *now* for the prompts seat passes over a login that leaves its prompts on, as its fill does (§4.9d
    *How each one runs*, review of #4724); the other seats' read no such mark."""
    doc = _doc(builtins={"default": {"logins": ["c:one", "c:two"]}})
    rows = {"c:one": _row(account="a1", asks=True), "c:two": _row(account="a2")}
    got = team_show.builtins_view(name="default", doc=doc, rows=rows, roots=[], director=False)
    now = {s["key"]: s["now"]["login"] for s in got["seats"]}
    assert now["prompts"] == "c:two" and now["tech-lead"] == "c:one"


def test_a_seat_reads_the_homes_node_marks_while_the_list_and_the_model_are_unchanged():
    """§4.9d *Where a seat's session launches*, TD-2068: a node's word that no login of the set's list offers the seat's
    model stands per node while the set's list and the seat's model are the ones it was read against; the home's own
    *cannot run* is not changed by it."""
    doc = _doc(
        builtins={"default": {"models": {"sweeper": "haiku"}, "logins": ["c:one"]}},
        teams=_on("n", "old-list", "old-model"),
    )
    rows = {"c:one": _row()}
    marks = {
        "sweeper": {
            "n": {"model": "haiku", "logins": ["c:one"]},
            "old-list": {"model": "haiku", "logins": ["c:two"]},
            "old-model": {"model": "opus", "logins": ["c:one"]},
        }
    }
    got = team_show.builtins_view(
        name="default", doc=doc, rows=rows, roots=[], director=False, set_marks={"default": marks, "gone": {}}
    )
    seats = {s["key"]: s for s in got["seats"]}
    assert seats["sweeper"]["node_cannot_run"] == {
        "n": "default cannot run the sweeper: no login in its list offers haiku on n"
    }
    assert seats["sweeper"]["cannot_run"] is None and seats["tech-lead"]["node_cannot_run"] == {}
    plain = team_show.builtins_view(name="default", doc=doc, rows=rows, roots=[], director=False)
    assert all(s["node_cannot_run"] == {} for s in plain["seats"])


def test_a_sets_tab_carries_its_standing_node_marks_and_the_page_draws_them(monkeypatch):
    """§4.9d *The page*, TD-2068: a node's mark draws its set's tab dot, as the home's own *cannot run* does, and the
    seat's row names the node; a mark for another list, and the prompts seat's under a director, draw nothing."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    doc = _doc(
        builtins={
            "default": {"models": {"sweeper": "haiku"}, "logins": ["c:one"]},
            "cheap": {"models": {"sweeper": "haiku"}, "logins": ["c:one"]},
        },
        teams={**_on("n"), "c": {"repo": "c", "host": "n"}},
        repos={"c": {"builtins": "cheap"}},
    )
    rows = {"c:one": _row()}
    sweeper = {"sweeper": {"n": {"model": "haiku", "logins": ["c:one"]}}}
    set_marks = {
        "default": sweeper,
        "cheap": {"sweeper": {"n": {"model": "haiku", "logins": ["c:two"]}}, "prompts": sweeper["sweeper"]},
    }
    view = team_show.builtins_view(name="default", doc=doc, rows=rows, roots=[], director=True, set_marks=set_marks)
    sets = {x["name"]: x for x in view["sets"]}
    words = "default cannot run the sweeper: no login in its list offers haiku on n"
    assert sets["default"]["node_cannot_run"] == [words] and sets["cheap"]["node_cannot_run"] == []
    page = setmod.builtins_page({**view, "tools": {"tools": []}})
    tabs = {x["name"]: x["dot"] for x in page["tabs"]}
    assert tabs["default"] == words and not tabs["cheap"]
    assert next(s for s in page["seats"] if s["key"] == "sweeper")["node_cannot_run"] == {"n": words}
    director = team_show.builtins_view(name="cheap", doc=doc, rows=rows, roots=[], director=True, set_marks=set_marks)
    assert next(s for s in director["seats"] if s["key"] == "prompts")["node_cannot_run"] == {}, "the director's"

    async def call(method, **params):
        return {**view, "tools": {"tools": []}} if method == "builtins_show" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        text = c.get("/builtins/default").text
    assert f'<span class="note bnode">{words}<span class="cure">' in text
    assert f'aria-label="cannot run" title="{words}"' in text


def test_a_model_pick_under_a_director_keeps_the_stored_prompts_model_and_adds_no_package_model():
    doc = _doc(builtins={"default": {"models": {"prompts": "opus"}, "logins": []}})
    got = team_show.builtins_view(name="default", doc=doc, rows={}, roots=[], director=True)
    assert setmod.builtins_page(got)["models"] == {"prompts": "opus"}


@pytest.mark.parametrize(("name", "count", "word"), [("default", 7, "Seven"), ("cheap", 6, "Six")])
def test_the_page_counts_the_seats_its_set_has(monkeypatch, name, count, word):
    """§4.9d *A seventh, the sorter* (TD-3636): the sorter's row is on `default`'s page alone, and the line over the
    seats says how many rows there are."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    view = team_show.builtins_view(name=name, doc=_doc(builtins={"cheap": {}}), rows={}, roots=[], director=False)
    assert len(view["seats"]) == count

    async def call(method, **params):
        return {**view, "tools": {"tools": []}} if method == "builtins_show" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        text = c.get(f"/builtins/{name}").text
    assert f"{word} seats stand outside every flow." in text
    assert ("what you add" in text) is (name == "default")


def test_a_hand_edited_key_or_entry_refuses_or_is_replaced_rather_than_crashing():
    doc = _doc(builtins={1: {}, "odd": "text"})
    assert list(bs.sets(doc)) == ["default", "odd"]
    with pytest.raises(TeamError, match="no built-in set"):
        bs.delete(doc, "1", bs.version(doc))
    bs.apply(doc, "odd", {"label": "x"}, bs.version(doc))
    assert doc["builtins"]["odd"] == {"label": "x"}


def test_a_team_page_says_when_its_repos_set_cannot_run_a_seat_and_a_node_team_is_not_checked():
    doc = _doc(
        teams={"a": {"repo": "r", "host": "home", "flow": "f"}, "n": {"repo": "r", "host": "far", "flow": "f"}},
        builtins={"default": {"models": {"sweeper": "haiku"}, "logins": ["c:one"]}},
    )
    rows = {"c:one": _row(models=("opus", "sonnet"))}
    here = team_show.view("a", doc, rows, {}, "home", None, ())
    assert here["builtins"] == "default" and any("sweeper" in c for c in here["builtins_cannot_run"])
    assert team_show.view("n", doc, rows, {}, "home", None, ())["builtins_cannot_run"] == []


class _Agent(NoHomes, SettingsMixin):
    def __init__(self):
        self.saved = 0

    def _graph(self):
        return {}

    async def _team_store_saved(self, before, doc):
        settings_mod.save(doc)
        self.saved += 1


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    settings_mod.save({"cut_over": "2026-12-01"})
    monkeypatch.setattr(hosts, "local_host", lambda: SimpleNamespace(repos=lambda: ["/x/r"], name="home"))
    return _Agent()


def test_the_calls_write_a_set_a_pick_and_a_delete(agent):
    async def go():
        v = bs.version(settings_mod.load())
        got = await agent.rpc_builtins_new(name="cheap", label="Cheap")
        v = got["version"]
        got = await agent.rpc_builtins_set(set="cheap", models={"sweeper": "opus"}, version=v)
        got = await agent.rpc_repo_builtins(repo="r", set="cheap", version=got["version"])
        with pytest.raises(RpcError, match="used by r"):
            await agent.rpc_builtins_delete(set="cheap", version=got["version"])
        with pytest.raises(RpcError, match="not a registered checkout"):
            await agent.rpc_repo_builtins(repo="other", set="cheap", version=got["version"])
        got = await agent.rpc_repo_builtins(repo="r", set="default", version=got["version"])
        await agent.rpc_builtins_delete(set="cheap", version=got["version"])

    asyncio.run(go())
    doc = settings_mod.load()
    assert "cheap" not in doc["builtins"] and agent.saved == 5


def test_a_saved_settings_file_keeps_the_pick_through_a_repos_other_switch(agent):
    doc = settings_mod.load()
    doc["builtins"] = {"cheap": {}}
    bs.pick(doc, "r", "cheap", bs.version(doc))
    settings_mod.save(doc)
    held = copy.deepcopy(settings_mod.load())
    held["repos"] = settings_mod.merge(held.get("repos"), {"r": {"pull": False}})
    settings_mod.save(held)
    assert settings_mod.load()["repos"]["r"] == {"builtins": "cheap", "pull": False}


def _card(who):
    return {
        "tools": [
            {
                "adapter": "claude-code",
                "logins": [{"name": f"{who}login"}],
                "accounts": [{"key": f"{who}-acct", "models": {"families": [f"{who}model"]}}],
            }
        ]
    }


def test_a_page_opened_at_a_node_lists_the_homes_logins_and_models(monkeypatch):
    """§4.9d *The page*: the show carries the home's `tools` read; the node's own is not asked for (TD-2066)."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    view = team_show.builtins_view(name="default", doc=_doc(), rows={}, roots=[], director=False)
    asked = []

    async def call(method, **params):
        asked.append(method)
        if method == "builtins_show":
            return {**view, "tools": _card("home")}
        return _card("node") if method == "tools" else {}

    page = setmod.builtins_page({**view, "tools": _card("home")})
    assert [x["key"] for x in page["can_add"]] == ["claude-code:homelogin"] and "tools" not in page
    assert all("homemodel" in s["options"] for s in page["seats"] if not s["director"])
    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        text = c.get("/builtins/default").text
    assert "tools" not in asked
    assert "homelogin" in text and "homemodel" in text
    assert "nodelogin" not in text and "nodemodel" not in text


def test_ao_builtins_show_says_what_the_page_says_of_a_nodes_mark(capsys):
    """`ao builtins show` prints what the page shows (§4.9d *The page*): a set marked on a node is flagged, and the
    seat's line is followed by the node's words."""
    from shiftlead import cli

    doc = _doc(builtins={"default": {"models": {"sweeper": "haiku"}, "logins": ["c:one"]}}, teams=_on("n"))
    marks = {"sweeper": {"n": {"model": "haiku", "logins": ["c:one"]}}}
    rows = {"c:one": _row(models=["opus", "sonnet", "haiku"])}
    view = team_show.builtins_view(
        name="default", doc=doc, rows=rows, roots=[], director=False, set_marks={"default": marks}
    )
    assert not view["sets"][0]["cannot_run"], "the home's own logins run every seat"
    cli._builtins_show_prose(view)
    out = capsys.readouterr().out
    assert "sets: default (cannot run a seat)" in out
    assert "    default cannot run the sweeper: no login in its list offers haiku on n" in out


def test_a_standing_prompts_mark_draws_nothing_under_a_director_and_draws_without_one():
    """§4.9d *The page*, TD-2285: a node's mark on the prompts seat that names its model and its set's list stands,
    so without a director its set's tab and the prompts row draw it, and under a director, whose seat answers what a
    prompts seat would, neither does."""
    doc = _doc(builtins={"default": {"models": {"prompts": "haiku"}, "logins": ["c:one"]}}, teams=_on("n"))
    rows = {"c:one": _row()}
    marks = {"prompts": {"n": {"model": "haiku", "logins": ["c:one"]}}}
    words = "default cannot run the prompts seat: no login in its list offers haiku on n"

    def read(director: bool):
        view = team_show.builtins_view(
            name="default",
            doc=doc,
            rows=rows,
            roots=[],
            director=director,
            set_marks={"default": marks},
        )
        tab = setmod.builtins_page({**view, "tools": {"tools": []}})["tabs"][0]["dot"]
        row = next(s for s in view["seats"] if s["key"] == "prompts")["node_cannot_run"]
        return view["sets"][0]["node_cannot_run"], tab, row

    assert read(False) == ([words], words, {"n": words}), "the mark stands for the prompts seat"
    assert read(True) == ([], "", {}), "the director's: no dot and no node's words"


def test_a_set_marked_for_two_seats_carries_both_lines_in_the_pages_order():
    doc = _doc(
        builtins={"default": {"models": {"tech-lead": "opus", "sweeper": "haiku"}, "logins": ["c:one"]}}, teams=_on("n")
    )
    marks = {
        "sweeper": {"n": {"model": "haiku", "logins": ["c:one"]}},
        "tech-lead": {"n": {"model": "opus", "logins": ["c:one"]}},
    }
    view = team_show.builtins_view(
        name="default", doc=doc, rows={"c:one": _row()}, roots=[], director=False, set_marks={"default": marks}
    )
    assert view["sets"][0]["node_cannot_run"] == [
        "default cannot run the tech lead: no login in its list offers opus on n",
        "default cannot run the sweeper: no login in its list offers haiku on n",
    ]


def test_a_set_the_homes_own_logins_cannot_run_is_dotted_and_flagged(capsys):
    """§4.9d *The page*: the home's own *cannot run* draws its set's tab dot and flags it in `ao builtins show`, with
    no node's mark beside it."""
    from shiftlead import cli

    doc = _doc(builtins={"default": {"models": {"sweeper": "haiku"}, "logins": ["c:one"]}})
    view = team_show.builtins_view(
        name="default", doc=doc, rows={"c:one": _row(models=("opus",))}, roots=[], director=False
    )
    own = view["sets"][0]["cannot_run"]
    assert own and not view["sets"][0]["node_cannot_run"]
    assert setmod.builtins_page({**view, "tools": {"tools": []}})["tabs"][0]["dot"] == "; ".join(own)
    cli._builtins_show_prose(view)
    assert "sets: default (cannot run a seat)" in capsys.readouterr().out


def test_the_glossarys_built_in_seats_are_the_stores_seats():
    # TD-2438: the glossary wins over the design on a word, so its list must be the store's: SEATS and the sorter
    import pathlib
    import re

    text = (pathlib.Path(__file__).resolve().parent.parent / "docs" / "glossary.md").read_text()
    entry = re.search(r"^- \*\*built-in seat\*\* — (.*?)(?=^- \*\*)", text, re.S | re.M).group(1)
    entry = " ".join(entry.split())
    assert len(bs.seats_of("default")) == 7 and "one of the seven seats" in entry
    for _key, _shown, words, _does, _for in bs.seats_of("default"):
        assert words.removeprefix("the ") in entry, words
    assert "manager" not in entry
