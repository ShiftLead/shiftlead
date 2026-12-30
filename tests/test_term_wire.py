"""What each end of a terminal over a node's link does with what the other says, and what it does when it is kept
waiting (design §4.6 *The terminal to a machine node travels over the node's link*, TD-4447). No agents: a `Mux`
pair or a stand-in for one."""

import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import kill_private_server, private_socket_name, wait_for
from test_link import pair as mux_pair

from sessionorc import link, modes, termhome, termnode, termwire
from sessionorc.agent_common import RpcError
from sessionorc.agent_link import TERMINAL_DAYS
from sessionorc.models import Session
from sessionorc.store import HostStore
from sessionorc.tmux import Tmux


class Mux:
    """A link's end that only takes: `held` bytes stay in its write buffer, as on a line that is not drained."""

    def __init__(self, stuck=False):
        self.stuck, self.held, self.sent, self.closed = stuck, 0, [], False

    def buffered(self):
        return self.held

    async def notify(self, method, **params):
        self.sent.append((method, params))
        if self.stuck:
            self.held += 100


async def test_the_sender_leaves_at_most_one_message_in_a_buffer_that_takes_nothing():
    mux = Mux(stuck=True)
    sender = link.TermSender(mux)
    for term in ("a", "b", "c"):
        for n in range(4):
            sender.put(term, "term", b=str(n))
    await asyncio.sleep(0.2)
    assert len(mux.sent) == 1
    for _ in range(4):
        mux.held = 0
        await asyncio.sleep(3 * link.SENDER_LOOK)
    # each terminal in turn, one message each
    assert [p["term"] for _, p in mux.sent] == ["a", "b", "c", "a", "b"]
    sender.drop("a")
    mux.held, mux.stuck = 0, False
    await asyncio.sleep(0.2)
    assert [p["term"] for _, p in mux.sent[5:]] == ["c", "b", "c", "b", "c"]


def _held(mux, term="t1"):
    home = termhome.HomeTerminals(lambda host: None)
    t = home.held[term] = termhome.HomeTerminal(term, "ao-w", "laptop", "page", mux, link.TermSender(mux))
    return home, t


def _queued(t):
    out = []
    while not t.to_client.empty():
        out.append(t.to_client.get_nowait())
    return out


async def test_the_home_drops_what_it_should_not_believe_of_a_node():
    mux = Mux()
    home, t = _held(mux)
    b = termwire.pieces(b"x")[0]
    home.from_node(mux, "term", {"term": "not-opened", "b": b})
    home.from_node(Mux(), "term", {"term": "t1", "b": b})  # opened, but not on that link
    for text in (
        json.dumps({"grid": [0, 24]}),
        json.dumps({"grid": [80, 1001]}),
        json.dumps({"grid": ["80", 24]}),
        json.dumps({"run": "rm"}),
        "not json",
        "x" * (termwire.TEXT_MAX + 1),
    ):
        home.from_node(mux, "term", {"term": "t1", "t": text})
    home.from_node(mux, "term", {"term": "t1", "b": "!!!"})
    assert _queued(t) == []
    home.from_node(mux, "term", {"term": "t1", "t": json.dumps({"grid": [80, 24], "extra": 1})})
    assert _queued(t) == [{"t": json.dumps({"grid": [80, 24]})}]  # written anew from what was read
    home.from_node(mux, "term_end", {"term": "t1", "ending": "exploded", "why": "w"})
    assert _queued(t) == [{"end": {"ending": "dead", "why": "w"}}]


async def test_a_far_end_past_twice_the_limit_is_ended_as_dead():
    mux = Mux()
    home, t = _held(mux)
    b = termwire.pieces(b"x" * termwire.CUT)[0]
    for _ in range(2 * termwire.WINDOW // termwire.CUT + 1):
        home.from_node(mux, "term", {"term": "t1", "b": b})
    assert _queued(t)[-1]["end"]["ending"] == "dead"
    await asyncio.sleep(0.05)
    assert mux.sent[-1][0] == "term_end"

    node = termnode.NodeTerminals("laptop", dict, lambda: None)
    held = node.held["t2"] = termnode._Terminal("t2", "ao-w", "page", mux, link.TermSender(mux))
    for _ in range(2 * termwire.WINDOW // termwire.CUT + 1):
        node.message({"term": "t2", "b": b})
    assert held.fault
    node.message({"term": "unknown", "b": b})  # one it does not hold is ignored
    node.end({"term": "unknown"})


def _record(**kw):
    return SimpleNamespace(state="idle", pane=True, **kw)


@pytest.mark.parametrize("given_up", ["timeout", "cancel"])
async def test_an_open_given_up_leaves_no_helper_and_no_place_taken(tmp_path, monkeypatch, given_up):
    """§4.6 *An open that is given up leaves nothing on the node*: an answer after the home's wait, or a client that
    goes before it, ends what the node started, and a `term_end` that comes while the helper starts ends it with no
    attach made. After nine of them a terminal still opens, and a late answer opens nothing."""
    sock = private_socket_name()
    tmux = Tmux(socket_name=sock)
    tmux.run("new-session", "-d", "-s", "ao-w", "sh")
    spawn, slow = asyncio.create_subprocess_exec, 0.4

    async def late(*argv, **kw):
        await asyncio.sleep(slow)
        return await spawn(*argv, **kw)

    node = termnode.NodeTerminals("laptop", lambda: {"ao-w": _record()}, lambda: sock)
    home = termhome.HomeTerminals(lambda host: None)

    async def at_node(method, params):
        if method == "term_open":
            return await node.open(b_mux, params)
        node.message(params) if method == "term" else node.end(params)

    async def at_home(method, params):
        home.from_node(a_mux, method, params)

    try:
        async with mux_pair(tmp_path, at_home, at_node) as (a_mux, b_mux, _):
            monkeypatch.setattr(termnode.asyncio, "create_subprocess_exec", late)
            monkeypatch.setattr(termwire, "OPEN_WITHIN", 0.1 if given_up == "timeout" else 10.0)
            for _ in range(9):
                opening = asyncio.ensure_future(home.open(a_mux, "ao-w", "laptop", "page", False, 80, 24))
                if given_up == "cancel":
                    await asyncio.sleep(0.1)
                    opening.cancel()
                with pytest.raises(TimeoutError if given_up == "timeout" else asyncio.CancelledError):
                    await opening
                assert await wait_for(lambda: not node.held, timeout=10.0, step=0.05), node.held
                assert home.held == {}
            assert tmux.run("list-clients", "-t", "=ao-w").stdout == ""  # no attach was made
            slow = 0.0
            monkeypatch.setattr(termwire, "OPEN_WITHIN", 10.0)
            t = await home.open(a_mux, "ao-w", "laptop", "page", False, 80, 24)
            assert await wait_for(lambda: tmux.run("list-clients", "-t", "=ao-w").stdout != "", step=0.05)
            home.give_up(t)
            assert await wait_for(lambda: not node.held, timeout=10.0, step=0.05)
    finally:
        kill_private_server(tmux)


async def _open_at(agent, monkeypatch, mux) -> None:
    agent.links["laptop"] = {"up": True, "why": "linked"}
    agent._link_muxes["laptop"] = mux
    record = Session(id="ao-w", name="w", host="laptop", dir="/x", adapter="shell", kind="interactive")
    agent.remote.setdefault("laptop", {})["ao-w"] = record
    token = termhome.TERM_CONN.set(termhome.TermConn())
    try:
        await agent.rpc_term_open(id="ao-w@laptop", kind="page", cols=80, rows=24)
    finally:
        termhome.TERM_CONN.reset(token)


@pytest.mark.parametrize(
    "error, words, waits",
    [
        (link.LinkError("unknown link method 'term_open'"), "runs a ShiftLead from before terminals", False),
        (TimeoutError(), "laptop did not answer in ten seconds", True),
        (link.LinkClosed("gone"), "laptop is not linked: linked", True),
        (link.LinkError("no such session ao-w"), "no such session", False),
    ],
)
async def test_the_home_says_in_words_what_a_node_would_not_open(agent, monkeypatch, error, words, waits):
    class Refusing(Mux):
        async def request(self, method, timeout=None, **params):
            raise error

    with pytest.raises(RpcError) as e:
        await _open_at(agent, monkeypatch, Refusing())
    assert words in str(e.value) and bool(e.value.data.get("waits")) is waits
    assert agent.terminals.held == {}


async def test_term_open_is_never_served_over_a_link(agent):
    assert "term_open" in modes.HOME_ONLY and "term_open" not in modes.FORWARDED
    reply = await agent._forwarded("laptop", {"rpc": "term_open", "params": {"id": "ao-w"}, "caller": None})
    assert "term_open is not served to a call from laptop" in reply["error"]


async def test_terminal_days_keeps_a_day_once_and_the_last_180(agent):
    start = date(2025, 1, 1)
    old = [(start + timedelta(days=i)).isoformat() for i in range(TERMINAL_DAYS)]
    agent._host_rec["terminal_days"] = {"laptop": list(old)}
    saves = []
    agent.host_store.on_save = lambda: saves.append(1)
    agent._term_seen("laptop")
    agent._term_seen("laptop")
    days = agent._host_rec["terminal_days"]["laptop"]
    assert days == [*old[1:], datetime.now().astimezone().date().isoformat()] and len(saves) == 1
    assert HostStore().load()["terminal_days"] == {"laptop": days}
