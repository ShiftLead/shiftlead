"""TD-2070's Done when, walked on a fixture home and node, both switched (design §4.9e *A team on a node*, *A session
moves down the list*; §4.4a *A login move from a node*): a home agent in its own process, cut over, with a team
whose host is the node, and this process the node, holding a `logins.yml`. The launch, the refusal and the move cross
the real link; each half has its own tests (tests/test_launch_on_login.py, test_stage_start.py, test_login_move.py),
and these walk them together through `stage_start`'s node calls (`on_node`, `on_set_node`, the create and
`_node_refused`); its started mark, name check and `on_login` dispatch are `test_stage_start.py`'s."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
import yaml
from conftest import kill_private_server, link_home_root, wait_for
from test_link import Home, node_agent, until

from sessionorc import logins, teamstore
from sessionorc.adapters import LaunchSpec
from sessionorc.agent_nodetools import NodeToolsMixin
from sessionorc.client import AgentError, LocalClient
from sessionorc.tmux import Tmux
from shiftlead import stage_start

pytestmark = pytest.mark.integration

ORDER = ["hookstub:first", "hookstub:second", "hookstub:third"]
LOGINS = {
    "logins": {
        "hookstub:first": {"folder": "/c/first", "account": "acct-1"},
        "hookstub:second": {"folder": "/c/second", "account": "acct-2"},
        "hookstub:third": {"folder": "/c/third", "account": "acct-3"},
    },
    "accounts": {},
    "forgotten": {},
}
SETTINGS = {
    "cut_over": "2026-11-26",
    "teams": {"t": {"repo": "shiftlead", "host": "laptop", "flow": "build", "logins": ORDER}},
    "builtins": {"default": {"logins": ORDER, "models": {"tech-lead": "opus"}}},
}


@pytest.fixture
async def home(_homes_root):
    """The home, cut over, before it starts: its team `t` runs on `laptop` with the node's three logins as its list."""
    h = Home(link_home_root(_homes_root), ["laptop"])
    (h.dir / "settings.yml").write_text(yaml.safe_dump(SETTINGS))
    try:
        await h.start()
        yield h
    finally:
        h.stop()
        kill_private_server(Tmux(socket_name=h.sock_name))


@pytest.fixture
def launched(hookstub, monkeypatch):
    """The stub adapter's launch on the node, recording the profile and model each was handed."""
    seen: list[dict] = []

    def launch(*, profile, resume, prompt, unattended, cwd, name="", **kw):
        seen.append({"profile": profile, "model": kw.get("model"), "prompt": prompt})
        return LaunchSpec(argv=["bash", "--norc"])

    monkeypatch.setattr(hookstub, "launch", launch)
    return seen


def _rows(monkeypatch, **states) -> dict:
    """The node's login rows as its pick and its tick read them (this process is the node; the home's are its own)."""
    rows = {
        lk: {"state": "signed_in", "account": f"acct-{i}", "models": ["opus"], "at_reserve": False}
        for i, lk in enumerate(ORDER, 1)
    }
    for k, v in states.items():
        rows[k.replace("__", ":")].update(v)
    monkeypatch.setattr(teamstore, "login_rows", lambda *a, **kw: rows)
    return rows


def _tells_nothing(monkeypatch) -> None:
    """The node sends no report, as a host agent of before it: the home holds none, so the node's refusal is the check
    (§4.9d *A team on a node*, TD-2769)."""

    async def silent(self):
        return None

    monkeypatch.setattr(NodeToolsMixin, "_tools_tell", silent)


def _call(home):
    """The stage pass's `call`, made on the home's socket as the person, as the home's own pass makes it."""

    def call(method, **params):
        async def go():
            async with LocalClient(sock=home.dir / "agent.sock") as c:
                return await c.call(method, **params)

        return asyncio.run(go())

    return call


def _got(pick=None):
    """The parts of a stage launch these calls read: the seat's model, the node, and for a job its built-in seat."""
    return SimpleNamespace(model="opus", launch=SimpleNamespace(host="laptop"), pick=pick, on_set=None)


async def _start(home, tmp_path, hookstub, got, name="build-td-1", read=None):
    """`stage_start.start`'s own steps past its started mark: the node's params from the home's reading (`on_node` or
    `on_set_node`), the create on the node, and its refusal read as `_node_refused` reads it. The created record, None
    where nothing was sent, or the refusal's words where the node refused for its list (`NotStarted`)."""
    call = _call(home)
    login = await asyncio.to_thread(read or stage_start.on_node, call, "t", got)
    if login is None:
        return None
    assert login == {"profile": "", "seat_model": "opus", "login_list": ORDER}, "names and the model, no login"
    (tmp_path / name).mkdir(exist_ok=True)
    params = dict(name=name, dir=str(tmp_path / name), adapter=hookstub.name, unattended=True, host="laptop", team="t")
    try:
        return await asyncio.to_thread(call, "create", supervised=True, prompt="the stage's words", **params, **login)
    except AgentError as e:
        with pytest.raises(stage_start.NotStarted):
            await asyncio.to_thread(stage_start._node_refused, call, "t", got, login, e)
        return str(e)


async def test_a_nodes_team_starts_on_its_first_usable_login_and_moves_down_the_list_on_the_nodes_tick(
    home, hookstub, launched, tmp_path, monkeypatch
):
    """A stage's session for a node's team starts on the node's first usable login offering the model, and its record
    at the home holds that login; when that login is limited, the node's tick moves it to the next under the same
    record, the home replaying its own launch record on the node."""
    (tmp_path / "laptop").mkdir()
    (tmp_path / "laptop" / "logins.yml").write_text(yaml.safe_dump(LOGINS))
    _rows(monkeypatch, hookstub__first={"state": "limited"})
    _tells_nothing(monkeypatch)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(
            lambda: node.home_reachable() and (node._home_greeting or {}).get("cut_over"), timeout=15.0, step=0.05
        ), node.home_link
        assert (await home.host_rpc())["links"]["laptop"]["switched"] is True, "the node's greeting says switched"
        made = await _start(home, tmp_path, hookstub, _got())
        address = made["id"]
        assert address.endswith("@laptop")
        rid = address.removesuffix("@laptop")
        assert launched[0]["profile"] == "second" and launched[0]["model"] == "opus", "past the limited first"
        assert (node.sessions[rid].login, node.sessions[rid].account) == ("hookstub:second", "acct-2")
        at = await until(home, address, lambda r: r is not None and r.get("login") == "hookstub:second")
        assert at["seat_model"] == "opus" and at["login_list"] == ORDER
        assert json.loads((home.dir / "launch" / f"{address}.json").read_text())["login_list"] == ORDER

        _rows(monkeypatch, hookstub__first={"state": "limited"}, hookstub__second={"state": "limited"})
        assert await wait_for(
            lambda: (s := node.sessions.get(rid)) is not None and s.login == "hookstub:third" and s.login_moves,
            timeout=20.0,
            step=0.1,
        ), node.sessions.get(rid)
        moved = node.sessions[rid]
        assert moved.moving is None, "the node cleared its mark"
        assert [(m["from"], m["to"]) for m in moved.login_moves] == [("hookstub:second", "hookstub:third")]
        assert launched[-1]["profile"] == "third" and launched[-1]["prompt"].startswith("the stage's words")
        await until(home, address, lambda r: r is not None and r.get("login") == "hookstub:third")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("kill", id=address)


async def test_a_node_none_of_whose_logins_offers_the_model_starts_nothing_and_the_team_cannot_run(
    home, hookstub, launched, tmp_path, monkeypatch
):
    """The node answers that no login of the list offers the model; the home starts nothing, holds that model back for
    the team on that node (TD-2582), marks the team *cannot run* naming the model, and the team's page says so."""
    (tmp_path / "laptop").mkdir()
    (tmp_path / "laptop" / "logins.yml").write_text(yaml.safe_dump(LOGINS))
    _rows(monkeypatch, **{k.replace(":", "__"): {"models": ["sonnet"]} for k in ORDER})
    _tells_nothing(monkeypatch)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(
            lambda: node.home_reachable() and (node._home_greeting or {}).get("cut_over"), timeout=15.0, step=0.05
        ), node.home_link
        got = _got(pick=("stages", "build"))
        words = await _start(home, tmp_path, hookstub, got)
        assert "no login offers opus on laptop" in words
        assert not node.sessions and not launched, "refused before anything is made"
        shown = await asyncio.to_thread(_call(home), "team_show", team="t", entries=False)
        assert shown["cannot_run"] == "t cannot run build: no login in its list offers opus on laptop"
        held = teamstore.NODE_HOLDS.held(*stage_start.node_hold(got, "t"))
        assert held == "t cannot run opus on laptop: no login in its list offers opus", (
            "held: the next start sends nothing"
        )
        assert not node.sessions
    for _ in range(100):  # the node gone, its link goes down: the home keeps its earlier report (§4.9e step 2)
        link = (await home.host_rpc())["links"]["laptop"]
        if not link["up"]:
            break
        await asyncio.sleep(0.1)
    assert (link["up"], link.get("switched")) == (False, True), link


async def test_a_tech_lead_of_a_set_on_a_node_none_of_whose_logins_offers_its_model_marks_the_set(
    home, hookstub, launched, tmp_path, monkeypatch
):
    """The same for a built-in seat: the set's list goes as names with the seat's model, and the node's answer holds the
    seat's model back on that node (TD-2582) and marks the set *cannot run* that seat there, which the Built-in seats
    page reads."""
    (tmp_path / "laptop").mkdir()
    (tmp_path / "laptop" / "logins.yml").write_text(yaml.safe_dump(LOGINS))
    _rows(monkeypatch, **{k.replace(":", "__"): {"models": ["sonnet"]} for k in ORDER})
    _tells_nothing(monkeypatch)
    got = _got(pick=("builtins", "tech-lead"))

    def read(call, _team, got):
        return stage_start.on_set_node(call, got, "tech-lead")

    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(
            lambda: node.home_reachable() and (node._home_greeting or {}).get("cut_over"), timeout=15.0, step=0.05
        ), node.home_link
        words = await _start(home, tmp_path, hookstub, got, name="tech-lead", read=read)
        assert "no login offers opus on laptop" in words and not node.sessions
        shown = await asyncio.to_thread(_call(home), "builtins_show", set="default")
        row = next(r for r in shown["seats"] if r["key"] == "tech-lead")
        assert row["node_cannot_run"] == {
            "laptop": "default cannot run the tech lead: no login in its list offers opus on laptop"
        }
        held = teamstore.NODE_HOLDS.held(*stage_start.node_hold(got, "t"))
        assert held == "built-in set default's tech-lead cannot run opus on laptop: no login in its list offers opus"
        assert not node.sessions


async def test_a_nodes_report_stops_a_launch_before_it_is_sent_and_a_cleared_pin_lets_it_go(
    home, hookstub, launched, tmp_path, monkeypatch
):
    """TD-2769's Done when over the real link: the node's report pins every login of the list to another family, so the
    team reads *cannot run* before any launch and the home sends none; **Clear pin** on one, sent to the node
    through the home at the version the page read (TD-2770), lets it run, and the launch is sent and made there."""
    (tmp_path / "laptop").mkdir()
    pinned = {lk: {**e, "pin": "sonnet"} for lk, e in LOGINS["logins"].items()}
    (tmp_path / "laptop" / "logins.yml").write_text(yaml.safe_dump({**LOGINS, "logins": pinned}))
    families = {"families": ["opus", "sonnet"]}

    def read(self, kept):
        held = logins.load()["logins"]
        return {"host": "laptop", "switched": True, "read_at": "now", "not_ready": [], "tools": [{
            "adapter": "hookstub", "label": "Stub", "installed": True, "supported": True, "found": [],
            "accounts": [{"key": f"acct-{i}", "billing": "subscription", "models": families} for i in (1, 2, 3)],
            "logins": [{"name": lk.partition(":")[2], "account": f"acct-{i}", "state": "signed_in", "settings": {},
                        "pin": held[lk].get("pin"), "version": logins.version(held[lk])}
                       for i, lk in enumerate(ORDER, 1)]}]}  # fmt: skip

    monkeypatch.setattr(NodeToolsMixin, "_node_read", read)
    words = "t cannot run build: no login in its list offers opus on laptop"
    got, call = _got(pick=("stages", "build")), _call(home)

    async def shown():
        return await asyncio.to_thread(call, "team_show", team="t", entries=False)

    async def reads(want):
        for _ in range(200):
            if (seen := await shown())["cannot_run"] == want and not seen["note"]:
                return seen
            await asyncio.sleep(0.05)
        raise AssertionError(await shown())

    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(
            lambda: node.home_reachable() and (node._home_greeting or {}).get("cut_over"), timeout=15.0, step=0.05
        ), node.home_link
        seen = await reads(words)
        assert [lg["state"] for lg in seen["logins"]] == ["signed_in"] * 3 and seen["on_node"] is True
        assert "node_cannot_run" not in json.dumps((await home.host_rpc()).get("teams") or {}), "no mark: the report's"
        _rows(monkeypatch)  # the node's own pick would take it: what stops it is the report
        assert await _start(home, tmp_path, hookstub, got) is None and not node.sessions, "nothing crosses"
        named = {x["login"]: x for x in seen["cure"]["logins"]}
        assert list(named) == ORDER and {(x["kind"], x["pin"]) for x in named.values()} == {("pin", "sonnet")}
        one = named["hookstub:second"]
        clear = {"login": one["login"], "key": "pin", "value": "", "host": one["host"]}
        with pytest.raises(AgentError, match="changed since"):
            await asyncio.to_thread(call, "login_set", **clear, version="older")
        assert (await shown())["cannot_run"] == words
        await asyncio.to_thread(call, "login_set", **clear, version=one["version"])
        assert (await reads(None))["cure"] is None, "the line goes at the next read"
        assert logins.load()["logins"]["hookstub:second"].get("pin") is None
        made = await _start(home, tmp_path, hookstub, got)
        assert made["id"].endswith("@laptop") and len(launched) == 1
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("kill", id=made["id"])
