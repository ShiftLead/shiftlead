"""A node's report of its logins (design §4.2b *A node's logins*, TD-2767): what the node sends and when, what the home
keeps and drops, `tools {host}`, and the Tools page's part per node."""

from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from conftest import _agent_on, _short_home, park_ticks, wait_for
from fixture_tools_tree import read as tree_read
from test_link import home, node_agent, shut_the_lid  # noqa: F401 — `home` is a fixture
from test_logins import _host, _Tool

from sessionorc import agent_nodetools, link, logins, paths, tools
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import Session

LK = "t:grind"


class Wire:
    """A link's end that keeps what is sent on it."""

    closed = False

    def __init__(self, limit: int | None = None):
        self.sent, self.limit = [], limit

    async def notify(self, method, **params):
        if method == "settings":
            return  # the home's replica push after a write of its settings
        assert method == "tools_report"
        if self.limit is not None and len(json.dumps(params)) > self.limit:
            raise link.FrameTooLarge("too large")
        self.sent.append(params)

    def kinds(self):
        return [next(k for k in ("read", "unchanged", "too_large", "switched") if k in f) for f in self.sent]


def _read(state="signed_in", **login):
    return {"host": "laptop", "read_at": "2026-12-04T00:00:00+00:00", "switched": True, "not_ready": [], "tools": [
        {"adapter": "t", "label": "T", "installed": True, "supported": True, "found": [], "accounts": [
            {"key": "t:paul", "billing": "subscription", "models": {"families": ["opus"]}, "gauges": None}],
         "logins": [{"name": "grind", "folder": "/shiftlead/profiles/grind", "account": "t:paul", "state": state,
                     "till": None, "settings": {}, **login}]}]}  # fmt: skip


@pytest.fixture
async def node(agent, monkeypatch):
    """The fixture agent as a linked node, switched, its wire kept."""
    await park_ticks(agent)
    logins.save(logins.empty(), "fixture", paths.home())
    agent.mode, agent._home_mux, agent._snapshot_sent = "node", Wire(), True
    agent._tools_kept = _read()
    yield agent
    agent.mode, agent._home_mux, agent._snapshot_sent = "home", None, False


# -- the node's half ------------------------------------------------------------------------------


async def test_the_node_sends_its_read_once_and_unchanged_after_it(node):
    await node._tools_tell()
    await node._tools_tell()
    whole, same = node._home_mux.sent
    card = whole["read"]["tools"][0]
    assert "gauges" not in card["accounts"][0] and not {"till", "lists"} & set(card["logins"][0])
    assert card["logins"][0]["ended_records"] == 0  # the node's own count
    assert same == {"unchanged": True, "read_at": "2026-12-04T00:00:00+00:00"}
    node._tools_kept = _read(pin="opus")
    await node._tools_tell()
    assert node._home_mux.kinds() == ["read", "unchanged", "read"]
    node._node_relinked()  # a new link: the whole read again
    await node._tools_tell()
    assert node._home_mux.kinds()[-1] == "read"


async def test_an_ended_record_changes_the_report(node):
    await node._tools_tell()
    s = Session(id="ao-r-w", name="w", host=node.host, dir="/r", kind="agent", adapter="hookstub", profile="")
    s.login, s.state = LK, "closed"
    node.sessions[s.id] = s
    try:
        await node._tools_tell()
    finally:
        del node.sessions[s.id]
    assert node._home_mux.kinds() == ["read", "read"]
    assert node._home_mux.sent[-1]["read"]["tools"][0]["logins"][0]["ended_records"] == 1


async def test_nothing_is_sent_with_no_link_or_before_the_snapshot(node):
    wire = node._home_mux
    node._snapshot_sent = False
    await node._tools_tell()
    node._home_mux, node._snapshot_sent = None, True
    await node._tools_tell()
    node._node_pass_due()
    assert wire.sent == [] and node._node_pass_task is None


async def test_a_read_too_large_is_flagged_every_pass_and_the_first_that_fits_goes_whole(node):
    await node._tools_tell()
    wire = node._home_mux
    wire.limit = 700
    small, big = node._tools_kept, _read(note="x" * 900)
    node._tools_kept = big
    for _ in range(3):
        await node._tools_tell()
    assert wire.kinds() == ["read", "too_large", "too_large", "too_large"]
    assert wire.sent[-1] == {"too_large": True, "read_at": big["read_at"]}
    node._tools_kept = small  # the very read the home once held: it dropped it, so it goes whole, not `unchanged`
    await node._tools_tell()
    assert wire.kinds()[-1] == "read"


async def test_a_write_that_times_out_drops_the_report_and_keeps_the_link(node, monkeypatch):
    monkeypatch.setattr("sessionorc.agent_common.REPORT_WRITE", 0.02)
    wire, notify = node._home_mux, node._home_mux.notify

    async def stuck(method, **params):
        await asyncio.sleep(5)

    wire.notify = stuck
    await node._tools_tell()
    assert wire.sent == [] and not wire.closed
    wire.notify = notify
    await node._tools_tell()
    assert wire.kinds() == ["read"]


async def test_a_node_unswitched_while_linked_says_so_once_and_reports_when_switched_again(node, monkeypatch):
    monkeypatch.setattr(tools, "repoll", lambda kept, salt, **_: {**kept, "switched": logins.switched()})
    wire = node._home_mux
    await node._node_pass()
    assert await wait_for(lambda: wire.kinds() == ["read"], timeout=5, step=0.01)
    logins.path().unlink()
    await node._node_pass()
    await node._node_pass()
    assert wire.sent[1:] == [{"switched": False}]
    logins.save(logins.empty(), "the window", paths.home())
    await node._node_pass()
    assert await wait_for(lambda: wire.kinds() == ["read", "switched", "read"], timeout=5, step=0.01), wire.kinds()


async def test_the_pass_runs_every_node_poll_with_no_tools_shell_open(node, monkeypatch):
    ran = []

    async def one(greet=False):
        ran.append(greet)

    monkeypatch.setattr(node, "_node_pass", one)
    node._node_pass_due()
    await node._node_pass_task
    node._node_pass_due()  # not yet
    assert ran == [False]
    node._node_pass_at -= agent_nodetools.NODE_POLL
    node._node_pass_due()
    await node._node_pass_task
    assert ran == [False, False]


async def test_a_write_and_a_join_are_each_followed_by_a_full_read(node, monkeypatch):
    reads = []

    def full(salt, memory=None, emptied=None, **_):
        reads.append(1)
        if len(reads) == 2:
            memory.joins += 1  # this pass wrote a join: its cards are the file's before it
        return _read(pin=f"p{len(reads)}")

    monkeypatch.setattr(tools, "read", full)
    logins.update(lambda d: d["logins"].update({LK: {"folder": "/f"}}) or "x")
    await node._login_write(lambda d: logins.note_login(d, "grind", "hello", None))
    wire = node._home_mux
    assert await wait_for(lambda: wire.kinds() == ["read"], timeout=5, step=0.01)
    assert len(reads) == 1
    await node._tools_reread()  # the pass with the join: read again at once, and that one sent
    assert await wait_for(lambda: len(wire.sent) == 2, timeout=5, step=0.01)
    pins = [f["read"]["tools"][0]["logins"][0]["pin"] for f in wire.sent]
    assert len(reads) == 3 and pins == ["p1", "p3"]


async def test_a_full_read_after_a_write_is_skipped_where_one_is_kept_and_a_refused_one_waits(node, monkeypatch):
    """A write's full read finds the read begun since it kept already and makes none, unless a join asks *again*; one
    the tool reading refuses ends quietly and tells nothing, the next pass reading again (§4.2b *The report*)."""
    reads = []

    async def held(*, say=True):
        reads.append(1)
        if len(reads) == 2:
            raise RpcError("the read failed")
        return node._tools_kept

    monkeypatch.setattr(node, "_tools_read_held", held)
    await node._node_full_read()
    assert reads == []  # one is kept already
    await node._node_full_read(again=True)
    assert reads == [1]
    node._tools_kept = None  # the write dropped it
    await node._node_full_read()  # refused: no raise, and nothing told
    assert reads == [1, 1] and node._home_mux.sent == []


async def test_a_kept_read_not_switched_tells_the_home_so_once(node):
    node._node_told_switched = True
    node._tools_kept = {**_read(), "switched": False}
    await node._tools_tell()
    await node._tools_tell()
    assert node._home_mux.sent == [{"switched": False}]


async def test_a_link_replaced_while_the_read_is_sent_records_nothing_as_told(node):
    """The old link's write ended after a new link came: what the new home holds is unknown, so the read goes whole on
    it, not `unchanged`."""
    old, new = node._home_mux, Wire()
    notify = old.notify

    async def relinked(method, **params):
        await notify(method, **params)
        node._home_mux = new
        node._node_relinked()

    old.notify = relinked
    await node._tools_tell()
    assert old.kinds() == ["read"] and node._node_told is None
    await node._tools_tell()
    assert new.kinds() == ["read"]


async def test_a_stopping_home_ends_each_nodes_report_wait(tmp_path, monkeypatch, _homes_root):
    with _short_home(tmp_path, _homes_root) as root:
        run = _agent_on(root, tmp_path, monkeypatch)
        home_agent = await anext(run)
        await park_ticks(home_agent)
        home_agent._node_tools_timer("laptop", Wire())
        timer = home_agent._node_tools_due["laptop"]
        assert await anext(run, None) is None  # the serve task cancelled and awaited
        assert timer.cancelled() and home_agent._node_tools_due == {}


# -- the home's half ------------------------------------------------------------------------------


@pytest.fixture
async def linked(agent):
    """The fixture agent as a home with `laptop` linked, and a way to send its frames."""
    await park_ticks(agent)
    (paths.home() / "hosts.yml").write_text("nodes: [laptop]\n")
    mux = Wire()
    agent._link_muxes["laptop"] = mux
    agent.links["laptop"] = {"up": True, "since": "2026-12-04T00:00:00Z", "why": "linked", "switched": False}
    agent.take = lambda **f: agent._take_tools_report("laptop", f, mux)
    yield agent
    agent._node_tools_drop("laptop")
    agent._link_muxes.pop("laptop", None)


async def test_the_home_answers_a_nodes_logins_with_its_own_gauges_state_and_lists(linked):
    (paths.home() / "settings.yml").write_text(
        f"usage_gate: {{'t:paul': {{week: 15}}}}\n"
        f"teams:\n  cm: {{repo: cm, host: laptop, logins: ['{LK}']}}\n  own: {{repo: r, logins: ['{LK}']}}\n"
        f"builtins: {{default: {{logins: []}}, night: {{logins: ['{LK}']}}}}\nrepos: {{cm: {{builtins: night}}}}\n"
    )
    linked._usage_acct["t:paul"] = {"fetched": "2026-12-04T00:00:00Z", "windows": [
        {"label": "week", "pct": 100, "resets": "2099-01-01T00:00:00Z"}]}  # fmt: skip
    seat = Session(id="ao-d", name="d", host="laptop", dir="/d", kind="agent", adapter="hookstub", profile="")
    seat.seat, seat.login_list = {"trigger": "prompt"}, [LK]
    linked.remote["laptop"] = {"ao-d": seat}
    try:
        linked.take(read=_read())
        got = await linked.rpc_tools(host="laptop")
        assert linked.links["laptop"]["switched"] is True  # a node switched while linked is drawn at its first report
        assert got["host"] == "laptop" and got["passed_at"] and got["link"]["up"] is True
        card = got["tools"][0]
        assert card["accounts"][0]["gauges"]["windows"][0]["reserve"] == 15
        lg = card["logins"][0]
        assert (lg["state"], lg["till"]) == ("limited", "2099-01-01T00:00:00Z")
        assert [t["name"] for t in lg["lists"]["teams"]] == ["cm"]
        assert [s["name"] for s in lg["lists"]["sets"]] == ["night"] and lg["lists"]["director"] is True
        assert linked._node_tools["laptop"]["read"]["tools"][0]["logins"][0]["state"] == "signed_in"  # on a copy
        async with LocalClient() as c:  # and over the socket, for `ao tools --host` and the page
            assert (await c.call("tools", host="laptop"))["tools"][0]["logins"][0]["name"] == "grind"
            with pytest.raises(AgentError, match="unknown host nowhere"):
                await c.call("tools", host="nowhere")
    finally:
        linked.remote.pop("laptop")


async def test_an_account_with_no_reading_draws_none_and_the_homes_own_host_answers_as_ever(linked):
    linked._tools_kept = {"switched": False, "tools": []}
    linked.take(read=_read())
    g = (await linked.rpc_tools(host="laptop"))["tools"][0]["accounts"][0]["gauges"]
    assert g["unread"] and g["windows"][0]["label"] == "week"
    assert await linked.rpc_tools(host=linked.host) == linked._tools_kept == await linked.rpc_tools()


@pytest.mark.parametrize(
    ("acct", "settings", "put", "wrong"),
    [("subscription", {}, 10, "$5"), (None, {}, {"per_day": 5}, "$5"),
     ("metered", {"prices": {"in": 3, "out": 15}}, "$5", 10), ("metered", {}, "20M tok", "$5")],
)  # fmt: skip
async def test_keep_back_is_saved_on_an_account_only_a_nodes_report_names(linked, acct, settings, put, wrong):
    """The field the node's part draws takes a value with no session ever run there under the account, in the unit of
    the report's billing; the gate then lists it, and it can be cleared once no report is held."""
    read, far = _read(), "claude-code:far"
    card = read["tools"][0]
    card["accounts"][0] |= {"key": far, "billing": acct}
    card["logins"][0] |= {"account": far, "settings": {"billing": acct, **settings}}
    label = "day" if acct == "metered" else "week"
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="is one this home has not seen"):
            await person.call("set_settings", account=far, reserves={label: put})
        linked.take(read=read)
        entry = (await person.call("gate"))["accounts"][far]
        assert (entry["profiles"], entry["nodes"]) == ([], ["laptop"])
        with pytest.raises(AgentError):
            await person.call("set_settings", account=far, reserves={label: wrong})
        got = await person.call("set_settings", account=far, reserves={label: put})
        assert (got["account"], got["profiles"], got["reserves"]) == (far, [], {label: put})
        entry = (await person.call("gate"))["accounts"][far]
        assert entry["billing"] == (acct or "subscription")
        assert entry["amounts" if acct == "metered" else "reserves"] == {label: put}
        gauges = (await person.call("tools", host="laptop"))["tools"][0]["accounts"][0]["gauges"]
        assert {w["label"]: w["reserve"] for w in gauges["windows"]}[label] == put
        linked._node_tools_drop("laptop")
        with pytest.raises(AgentError, match="is one this home has not seen"):
            await person.call("set_settings", account=far, reserves={label: put})
        assert (await person.call("set_settings", account=far, reserves={label: None}))["reserves"] == {}


async def test_the_gate_names_a_metered_accounts_nodes_from_the_spend_ledger(linked):
    """On disk, so a home just started names them before any report or session of the node's."""
    (paths.home() / "settings.yml").write_text("usage_gate: {'t:far': {day: $5}}\n")
    linked._spend["t:far"] = {"hosts": {"laptop": {}, linked.host: {}}}
    assert (await linked.rpc_gate())["accounts"]["t:far"]["nodes"] == ["laptop"]


async def test_every_frame_moves_passed_at_and_an_unchanged_one_with_none_held_is_ignored(linked, monkeypatch):
    clock = iter(f"2026-12-04T00:0{i}:00Z" for i in range(9))
    monkeypatch.setattr(agent_nodetools, "now_iso", lambda: next(clock))
    linked.take(unchanged=True, read_at="x")
    assert "laptop" not in linked._node_tools
    linked.take(read=_read())
    linked.take(unchanged=True, read_at="later")
    held = linked._node_tools["laptop"]
    assert held["passed_at"] == "2026-12-04T00:02:00Z" and held["read"]["read_at"] == "later"
    linked.take(too_large=True, read_at="x")
    got = await linked.rpc_tools(host="laptop")
    assert got == {"host": "laptop", "too_large": True, "passed_at": "2026-12-04T00:03:00Z", "link": got["link"]}
    assert tools.unreported(got) == "laptop's read is too large to report"
    linked.take(unchanged=True, read_at="x")  # the report was dropped with the flag
    assert linked._node_tools["laptop"].get("too_large")
    linked.take(read=_read())
    assert tools.unreported(await linked.rpc_tools(host="laptop")) is None  # the next report clears it


@pytest.mark.parametrize("frame", [{"read": _read()}, {"too_large": True, "read_at": "x"}])
async def test_the_three_drops(linked, monkeypatch, frame):
    """A report or a *too large* flag stands through a re-link, and goes at a `hello` saying `switched: false`, at one
    with no frame within `NODE_REPORT_WAIT` of its snapshot, and when the node is forgotten."""
    mux = linked._link_muxes["laptop"]
    monkeypatch.setattr(agent_nodetools, "NODE_REPORT_WAIT", 0.03)
    linked.take(**frame)
    linked._node_tools_hello("laptop", True)
    assert "laptop" in linked._node_tools
    linked._node_tools_timer("laptop", mux)
    linked.take(**frame)  # a frame in time ends the wait; `too_large` and `unchanged` are frames of the report too
    await asyncio.sleep(0.06)
    assert "laptop" in linked._node_tools
    linked._node_tools_timer("laptop", mux)
    linked._node_tools_timer("laptop")  # the link ended, and its wait with it
    await asyncio.sleep(0.06)
    assert "laptop" in linked._node_tools
    linked._node_tools_timer("laptop", mux)
    assert await wait_for(lambda: "laptop" not in linked._node_tools, timeout=5, step=0.01)  # an older build's
    linked.take(**frame)
    linked._node_tools_hello("laptop", False)
    assert "laptop" not in linked._node_tools
    linked.take(**frame)
    linked._link_muxes["laptop"].close = lambda why: None
    await linked.rpc_forget_host("laptop")
    assert "laptop" not in linked._node_tools
    linked.take(**frame)  # a forgotten link's last frame
    assert "laptop" not in linked._node_tools


async def test_a_node_unswitched_while_linked_reads_not_switched_and_a_frame_of_no_kind_is_refused(linked):
    linked.take(read=_read())
    linked.take(switched=False)
    got = await linked.rpc_tools(host="laptop")
    assert got["reported"] is False and got["passed_at"] and linked.links["laptop"]["switched"] is False
    assert tools.unreported(got) == "laptop is not switched"
    with pytest.raises(link.LinkError, match="carries a read"):
        linked.take(nothing=1)


async def test_a_malformed_row_costs_the_report_that_row_alone(linked):
    bad = _read()
    bad["tools"][0]["logins"] += ["x", {"label": "no name"}]
    bad["tools"] += [3, {"label": "no adapter"}]
    linked.take(read=bad)
    [card] = (await linked.rpc_tools(host="laptop"))["tools"]
    assert [lg["name"] for lg in card["logins"]] == ["grind"]


async def test_a_home_login_a_container_nodes_team_lists_is_refused_forget(agent):
    await park_ticks(agent)
    (paths.home() / "hosts.yml").write_text("nodes: {box: {container: {devcontainer: /x}}, desk: {}}\n")
    d = logins.empty()
    d["logins"][LK] = {"folder": "/f"}
    logins.save(d, "fixture", paths.home())
    settings = paths.home() / "settings.yml"
    async with LocalClient() as c:
        settings.write_text(f"teams: {{cm: {{repo: cm, host: box, logins: ['{LK}']}}}}\n")
        with pytest.raises(AgentError, match="team cm on box"):
            await c.call("login_forget", login=LK)
        settings.write_text(
            f"teams: {{cm: {{repo: cm, host: desk, logins: ['{LK}']}}}}\n"
        )  # a machine node's is its own
        assert "forgotten" in (await c.call("login_forget", login=LK))["change"]


async def test_a_node_answers_no_other_hosts_tools(agent):
    await park_ticks(agent)
    agent.mode = "node"
    try:
        async with LocalClient() as c:
            with pytest.raises(AgentError, match="reads its own tools alone"):
                await c.call("tools", host="desk")
    finally:
        agent.mode = "home"


async def test_the_home_holds_a_tools_report_its_node_sends_over_the_link(agent, monkeypatch):
    """The link's dispatch: a `tools_report` frame from a node that said hello is taken as its report (§4.2b *The
    report*), on a socket pair to the home's `_serve_link` rather than the slow walk over ssh."""
    import socket

    from sessionorc import hosts

    await park_ticks(agent)
    monkeypatch.setattr(hosts, "nodes", lambda: {"laptop": {}})
    a, b = socket.socketpair(socket.AF_UNIX)
    r, w = await asyncio.open_unix_connection(sock=a, limit=link.FRAME_LIMIT)
    serve = asyncio.create_task(agent._serve_link({"host": "laptop"}, r, w))
    r2, w2 = await asyncio.open_unix_connection(sock=b, limit=link.FRAME_LIMIT)

    async def nothing(method, params):
        raise link.LinkError(f"unknown link method {method!r}")

    node = link.Mux(r2, w2, nothing)
    run = asyncio.ensure_future(node.run())
    try:
        await node.request("hello", timeout=10, protocol=link.PROTOCOL, host="laptop", switched=True)
        assert "laptop" not in agent._node_tools
        await node.notify("tools_report", read=_read())
        assert await wait_for(lambda: "laptop" in agent._node_tools, timeout=10, step=0.01)
        got = await agent.rpc_tools(host="laptop")
        assert got["passed_at"] and got["tools"][0]["logins"][0]["name"] == "grind"
    finally:
        node.close()
        await asyncio.gather(run, serve, return_exceptions=True)
        agent._node_tools_drop("laptop")
        agent.links.pop("laptop", None)


# -- the two of them, over a real link --------------------------------------------------------------


async def test_a_linked_nodes_logins_reach_the_home(home, tmp_path, monkeypatch):  # noqa: F811
    """The entry's *Done when*: after `hello`; after a pin written on the node; after a sign-in made inside it; through
    a link drop, drawn as last reported; and again at a restarted home."""
    (home.dir / "settings.yml").write_text(f"teams: {{cm: {{repo: cm, host: laptop, logins: ['{LK}']}}}}\n")
    folder = str(tmp_path / "grind")
    tool = _Tool("t", tmp_path / "none", {folder: (None, False)})

    async def asked(key=None, want=None):
        with contextlib.suppress(AgentError, OSError, ConnectionError):
            async with LocalClient(sock=home.dir / "agent.sock") as c:
                got = await c.call("tools", host="laptop")
            if key is None or (got.get("tools") and got["tools"][0]["logins"][0].get(key) == want):
                return got
        return None

    async def until(key, want):
        for _ in range(200):
            if (got := await asked(key, want)) is not None:
                return got
            await asyncio.sleep(0.05)
        raise AssertionError(f"{key} never read {want}: {await asked()}")

    monkeypatch.setattr(agent_nodetools, "NODE_POLL", 0.2)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        got = await asked()
        assert got["reported"] is False and got["switched"] is False and tools.unreported(got)
        _host(monkeypatch, tool)
        data = logins.empty()
        data["logins"][LK] = {"folder": folder, "account": "t:paul"}
        logins.save(data, "the window", paths.home())  # switched while its link stays up
        got = await until("state", "not_signed_in")
        assert got["tools"][0]["logins"][0]["lists"]["teams"] == [{"name": "cm", "label": None}]
        tool.by_folder[folder] = ({"match": "M", "plan": "Pro"}, True)  # signed in inside the node, no shell of ours
        got = await until("state", "signed_in")
        assert got["tools"][0]["accounts"][0]["gauges"]["unread"] is True
        async with LocalClient() as c:
            await c.call("login_note", login="grind", text="a note")
        await until("note", "a note")
        first = (await asked())["passed_at"]
        for _ in range(60):  # an unchanged pass moves it
            if (await asked())["passed_at"] != first:
                break
            await asyncio.sleep(0.05)
        assert (await asked())["passed_at"] != first
        lid = shut_the_lid(node, monkeypatch)
        for _ in range(200):
            if not (got := await asked("note", "a note"))["link"]["up"]:
                break
            await asyncio.sleep(0.05)
        assert got["link"]["up"] is False and got["link"]["since"] and got["passed_at"]  # as last reported
        home.stop()
        await home.start()
        got = await asked()
        assert got["reported"] is False and got["link"]["up"] is False  # in memory, never on disk
        lid.set()
        await until("note", "a note")


# -- the page, the card and the verb --------------------------------------------------------------


def _page(monkeypatch, nodes: dict, path="/tools", home_read=None, replies=None, at_node=False):
    from fastapi.testclient import TestClient

    from sessionorc import hosts
    from shiftlead.ui import app as app_mod

    async def call(method, **params):
        if method == "tools":
            got = nodes[params["host"]] if params.get("host") else (home_read or tree_read())
            if isinstance(got, Exception):
                raise got
            return got
        return dict(replies or {}) if method == "settings" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    monkeypatch.setattr(hosts, "nodes", lambda: dict.fromkeys(nodes, {}))
    monkeypatch.setattr(hosts, "is_node", lambda: at_node)
    with TestClient(app_mod.create_app()) as c:
        r = c.get(path)
    assert r.status_code == 200
    return r.text


def _part(text, name):
    start = text.index(f'data-node="{name}"')
    end = text.find("data-node=", start + 10)
    return text[start : end if end > 0 else text.index("AO.onDraw(AO.tools)")]


UP, DOWN = {"up": True, "since": "2026-12-04T00:00:00Z", "why": "linked"}, {
    "up": False, "since": "2026-12-04T00:00:00Z", "why": "gone"}  # fmt: skip


def _answer(host, link_, **over):
    got = {**tree_read(), "host": host, "passed_at": "2026-12-04T00:00:00Z", "link": link_, **over}
    for lg in got["tools"][0]["logins"]:
        lg["lists"] = {"teams": [{"name": "cm", "label": None}], "sets": [], "director": True}
    return got


def test_the_page_draws_a_part_per_node_after_the_homes_with_its_controls_but_the_shells(monkeypatch):
    far = _answer("Beta", DOWN)
    far["tools"][0]["accounts"][0]["key"] = "claude-code:other"
    for lg in far["tools"][0]["logins"]:
        lg["account"] = lg["account"] and "claude-code:other"
    far["not_ready"] = [{"adapter": "grok", "label": "Grok", "installed": False, "supported": True,
                         "install_command": "x", "found": [], "accounts": [], "logins": []}]  # fmt: skip
    again = _answer("gamma", UP)
    again["tools"][0]["accounts"][0]["key"] = "claude-code:other"
    for lg in again["tools"][0]["logins"]:
        lg["account"] = lg["account"] and "claude-code:other"
    text = _page(monkeypatch, {
        "gamma": again, "Beta": far, "alpha": _answer("alpha", UP),
        "off": {"host": "off", "reported": False, "switched": False, "link": UP},
        "old": {"host": "old", "reported": False, "link": UP},
        "big": {"host": "big", "too_large": True, "link": UP}})  # fmt: skip
    order = [text.index(f'data-node="{n}"') for n in ("alpha", "Beta", "big", "gamma", "off", "old")]
    assert order == sorted(order) and text.index('id="toolscheck"') < order[0]
    alpha = _part(text, "alpha")
    assert "reported" in alpha and "unreachable" not in alpha
    assert alpha.count("its gauge is under") == 2 and 'class="toolgauges"' not in alpha  # the home draws both
    for part in (alpha, _part(text, "Beta")):  # the home's controls, sent to the node (TD-2768)
        for act in ("label", "settings", "note", "forget"):
            assert f'data-tool-act="{act}"' in part, act
        assert "tooladdform" in part and "toolsettings" in part
        for control in ('data-tool-act="shell"', "toolinstall", ">Sign in<", "Open a shell here"):
            assert control not in part, control
    assert "toolsnodecheck" in alpha and "toolsnodecheck" not in _part(text, "Beta")  # its link is down
    assert 'sign in inside <span class="mono">alpha</span>: <span class="mono">ao login shell claude-heather' in alpha
    assert "ao login shell gemini-paul" in alpha and "ao login shell claude-paul" not in alpha
    assert "cm</a>, the director's list" in alpha
    beta = _part(text, "Beta")
    assert "unreachable since" in beta and "as last reported" in beta
    assert 'class="toolgauges" data-account="claude-code:other"' in beta  # the first part that draws it
    assert 'Install inside <span class="mono">Beta</span>: <span class="mono">ao tools install grok' in beta
    assert 'its gauge is under <span class="mono">Beta</span>' in _part(text, "gamma")
    assert "off is not switched<" in _part(text, "off") and "big&#39;s read is too large to report<" in _part(
        text, "big"
    )
    old = _part(text, "old")
    assert "old has not reported its logins: its link is down, or its host agent predates the report" in old
    assert "toolsec" not in old and "Tools on <" not in old


def test_a_node_whose_read_is_refused_says_so_in_its_place_and_the_rest_draw(monkeypatch):
    """`node_tools` hands a refused `tools {host}` back in the node's place, and `node_part` draws it as its logins
    not read, the refusal's own words after (§4.2b *A node's logins*); the page and every other part still draw."""
    from fastapi import HTTPException

    text = _page(monkeypatch, {"alpha": _answer("alpha", UP), "lost": HTTPException(502, "the host agent is down")})
    lost = _part(text, "lost")
    assert "lost: its logins could not be read: the host agent is down" in lost
    assert "toolsec" not in lost and "reported" in _part(text, "alpha")


def test_a_nodes_own_tools_page_reads_no_other_nodes(monkeypatch):
    """At a node `node_tools` reads none: its page is its own host's (§4.2b *A node's logins*)."""
    text = _page(monkeypatch, {"alpha": _answer("alpha", UP)}, at_node=True)
    assert 'id="toolscheck"' in text and 'data-node="alpha"' not in text


def test_node_tools_reads_each_node_but_this_one_and_hands_back_a_refusal():
    from fastapi import HTTPException

    from sessionorc import hosts
    from shiftlead.ui import app as app_mod

    refused = HTTPException(502, "no")
    asked = []

    async def call(method, host):
        asked.append(host)
        if host == "b":
            raise refused
        return {"host": host}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hosts, "is_node", lambda: False)
        mp.setattr(hosts, "nodes", lambda: dict.fromkeys(["c", app_mod.host_name(), "B2", "b"], {}))
        got = asyncio.run(app_mod.node_tools(call))
        assert got == [("b", refused), ("B2", {"host": "B2"}), ("c", {"host": "c"})]
        assert sorted(asked) == ["B2", "b", "c"]
        mp.setattr(hosts, "is_node", lambda: True)
        asked.clear()
        assert asyncio.run(app_mod.node_tools(call)) == [] and asked == []


def test_the_tools_page_draws_a_nodes_account_only_while_a_report_holds_it():
    """`tools_accounts`: an account a held report draws has its gauge on the page, so it is no *Kept reserves* row
    (TD-3214); one whose node has not reported has none."""
    from shiftlead.ui import settings_page as setmod

    own, held = tree_read(), _answer("alpha", UP)
    held["tools"][0]["accounts"][0]["key"] = "claude-code:far"
    silent = {"host": "alpha", "reported": False, "link": UP}
    assert "claude-code:far" in setmod.tools_accounts(own, [held])
    assert "claude-code:far" not in setmod.tools_accounts(own, [silent])
    assert setmod.tools_accounts({"switched": False}, [held]) is None


def test_the_settings_page_draws_no_usage_on_a_switched_home_whatever_a_node_holds(monkeypatch):
    """TD-3214: a node-only account's reserve is a *Kept reserves* row on the Tools page, never a Settings card."""
    far = {"profiles": ["w"], "billing": "subscription", "reserves": {"week": 5}, "nodes": ["alpha"]}
    replies = {"usage_accounts": {"claude-code:far": far}}
    silent = {"host": "alpha", "reported": False, "link": UP}
    text = _page(monkeypatch, {"alpha": silent}, "/settings", replies=replies)
    assert 'data-account="claude-code:far"' not in text and 'id="sec-usage"' not in text
    assert "when it reports" not in text


def test_ao_tools_host_prints_a_nodes_read(monkeypatch, capsys):
    from shiftlead import cli

    asked, reply = [], _answer("box", DOWN)
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: asked.append((m, k)) or reply)
    p = cli.build_parser()

    def run(*argv):
        a = p.parse_args(["tools", *argv])
        return a.fn(a), capsys.readouterr()

    code, out = run("--host", "box")
    assert code == 0 and asked == [("tools", {"host": "box"})]
    assert out.out.startswith("Tools on box  (reported ") and "as last reported" in out.out
    assert "the director's list" in out.out
    reply = {"host": "box", "reported": False, "link": DOWN}
    assert run("--host", "box")[1].out == "box has not reported its logins: its link is down, gone\n"
