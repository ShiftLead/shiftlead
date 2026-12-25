"""The link between a node and its home (design §4.4a "The link's protocol", TD-057 step 3a)."""

import asyncio
import base64
import contextlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
from datetime import UTC, datetime

import pytest
import yaml
from conftest import (
    FAST_TICK,
    kill_private_server,
    link_home_root,
    park_ticks,
    private_socket_name,
    scratch_dir,
    spawn_agent_child,
    wait_for,
)

from sessionorc import link, paths, seats
from sessionorc.agent import HostAgent
from sessionorc.client import AgentError, LocalClient
from sessionorc.tmux import Tmux


def _own(tmp_path, name: str) -> str:
    """A directory of its own: a stand-in for an agent keeps the anchor rule (§9 invariant 2)."""
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    return str(d)


# -- the multiplexer, over a real socket pair ----------------------------------------------------------


@contextlib.asynccontextmanager
async def pair(tmp_path, a_handler, b_handler, **kw):
    """Two `Mux` ends joined by a unix socket, both running."""
    path, ready = str(tmp_path / "pair.sock"), asyncio.get_running_loop().create_future()

    async def accept(r, w):
        ready.set_result((r, w))

    server = await asyncio.start_unix_server(accept, path=path)
    r1, w1 = await asyncio.open_unix_connection(path)
    r2, w2 = await ready
    a, b = link.Mux(r1, w1, a_handler, **kw), link.Mux(r2, w2, b_handler, **kw)
    tasks = [asyncio.ensure_future(a.run()), asyncio.ensure_future(b.run())]
    try:
        yield a, b, tasks
    finally:
        a.close()
        b.close()
        server.close()
        await asyncio.gather(*tasks, return_exceptions=True)  # both end on the close; none left pending


async def nothing(method, params):
    raise link.LinkError(f"unknown link method {method!r}")


async def test_requests_are_multiplexed_both_ways_and_a_reply_may_overtake(tmp_path):
    async def slow_or_fast(method, params):
        if method == "slow":
            await asyncio.sleep(0.2)
        return {"did": method, **params}

    async with pair(tmp_path, slow_or_fast, slow_or_fast) as (a, b, _):
        slow = asyncio.ensure_future(a.request("slow", n=1))
        assert await a.request("fast", n=2) == {"did": "fast", "n": 2}  # answered while `slow` is still out
        assert not slow.done()
        assert await b.request("fast", n=3) == {"did": "fast", "n": 3}  # and the other end asks too, from id 1
        assert await slow == {"did": "slow", "n": 1}


async def test_a_handlers_error_is_that_requests_error_and_the_link_lives(tmp_path):
    async with pair(tmp_path, nothing, nothing) as (a, _b, _):
        with pytest.raises(link.LinkError, match="unknown link method 'nope'"):
            await a.request("nope")
        with pytest.raises(link.LinkError):
            await a.request("still-here")  # the link survived the first error


async def test_silence_ends_the_link_and_fails_what_was_outstanding(tmp_path):
    async def never(method, params):
        await asyncio.sleep(30)

    async with pair(tmp_path, nothing, never, silence=0.3) as (a, _b, tasks):
        with pytest.raises(link.LinkClosed):
            await a.request("anything")
        assert "no frame for 0.3 s" in await tasks[0]


async def test_a_frame_past_the_limit_ends_the_link_with_a_reason_never_an_exception(tmp_path, monkeypatch):
    """Review of PR #200: `readline` raises `ValueError` past the stream's limit. Uncaught, it ended
    the node's dialer for good and left the home calling a dead link up."""
    path, ready = str(tmp_path / "small.sock"), asyncio.get_running_loop().create_future()
    server = await asyncio.start_unix_server(lambda r, w: ready.set_result((r, w)), path=path, limit=1024)
    _r1, w1 = await asyncio.open_unix_connection(path)
    r2, w2 = await ready
    monkeypatch.setattr(link, "FRAME_LIMIT", 1024)
    mux = link.Mux(r2, w2, nothing)
    w1.write(b'{"method": "x", "params": {"pad": "' + b"a" * 4096 + b'"}}\n')
    await w1.drain()
    assert await asyncio.wait_for(mux.run(), timeout=5) == "a frame longer than 1024 bytes"
    assert mux.closed
    server.close()
    w1.close()


async def test_a_frame_too_large_to_send_is_refused_here_not_discovered_there(tmp_path, monkeypatch):
    """TD-066: a frame past the limit is unreadable at the other end, which ends the link with a
    reason but cannot say which frame did it. The writing end refuses it instead: a reply becomes an
    error reply and the link lives; a request raises, which every caller already handles."""

    async def wide(method, params):
        return {"pad": "a" * 4096}

    async with pair(tmp_path, nothing, wide) as (a, _b, _):
        monkeypatch.setattr(link, "FRAME_LIMIT", 1024)
        with pytest.raises(link.LinkError, match="too large to send"):
            await a.request("wide")  # the reply is refused at the end that built it
        with pytest.raises(link.FrameTooLarge, match="too large to send"):
            await a.request("x", pad="a" * 4096)  # and so is an outgoing request
        monkeypatch.setattr(link, "FRAME_LIMIT", 8 * 1024 * 1024)
        assert await a.request("wide") == {"pad": "a" * 4096}  # the link survived both


def test_backoff_doubles_to_a_ceiling_with_jitter():
    d = link.backoff_delays(1.0, 8.0)
    got = [next(d) for _ in range(6)]
    for delay, base in zip(got, [1, 2, 4, 8, 8, 8], strict=True):
        assert base <= delay <= base * 1.25


# -- a home and a node, end to end -----------------------------------------------------------------------


class Home:
    """A home agent in its own process and its own SHIFTLEAD_HOME — the test process is the node."""

    def __init__(self, root, nodes):
        self.dir = root / "kmaster"
        self.dir.mkdir()
        self.write_hosts(nodes)
        self.sock_name = private_socket_name()
        self.proc = None

    def write_hosts(self, nodes):
        (self.dir / "hosts.yml").write_text(f"local:\n  name: kmaster\nnodes: [{', '.join(nodes)}]\n")

    @property
    def env(self):
        ours = {
            "SHIFTLEAD_HOME": str(self.dir),
            "SHIFTLEAD_TICK": str(FAST_TICK),
            "CLAUDE_CONFIG_DIR": str(self.dir / "c"),
            "AO_TEST_RESTART_SETTLE": "0",  # the crash-loop test runs three restarts inside its bound
        }
        return {**os.environ, **ours}

    async def start(self):
        env = self.env
        env.pop("SHIFTLEAD_SESSION", None)
        self.proc = spawn_agent_child(self.sock_name, env, stderr=subprocess.DEVNULL)
        assert await wait_for(lambda: (self.dir / "agent.sock").exists(), timeout=10.0, step=0.05), "home never came up"

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=5)
            if self.proc.poll() is None:
                self.proc.kill()

    def dial_command(self, host="laptop"):
        return ["env", f"SHIFTLEAD_HOME={self.dir}", sys.executable, "-m", "sessionorc.agent", "link", "--host", host]

    async def host_rpc(self):
        async with LocalClient(sock=self.dir / "agent.sock") as c:
            return await c.call("host")


@pytest.fixture
async def home(_homes_root):
    # TD-1100, TD-3858: not under pytest's base temp, where `kmaster/links/laptop/link.sock` passes `AF_UNIX`'s 107
    # bytes from a long `TMPDIR` or a high run number: the home could not bind it and died, and each dial was refused
    h = Home(link_home_root(_homes_root), ["laptop"])
    try:  # around the start too: a home that never came up is still a process and a tmux server
        await h.start()
        yield h
    finally:
        h.stop()
        kill_private_server(Tmux(socket_name=h.sock_name))


def shut_the_lid(node, monkeypatch) -> asyncio.Event:
    """Close the node's link to the home and keep it closed until the returned event is set (TD-713).
    The dialer read `BACKOFF_FIRST` and `BACKOFF_MAX` once, when the node started, so setting them
    afterwards held nothing, and a timed hold races the steps it is meant to cover on a slow runner;
    each attempt is a fresh `link._dial_once`, so that is what waits for the lid."""
    lid, dial_once = asyncio.Event(), link._dial_once

    async def after_the_lid(*args, **kwargs):
        await lid.wait()
        return await dial_once(*args, **kwargs)

    monkeypatch.setattr(link, "_dial_once", after_the_lid)
    node._home_mux.close("the lid closed")
    return lid


@contextlib.asynccontextmanager
async def node_agent(tmp_path, monkeypatch, command=None, name="laptop", socket=None):
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    how = f"socket: {socket}" if socket is not None else f"command: {command!r}"
    (d / "hosts.yml").write_text(f"home: kmaster\nlocal:\n  name: {name}\nlink:\n  {how}\n")
    monkeypatch.setenv("SHIFTLEAD_HOME", str(d))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(d / "claude"))
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setattr("sessionorc.agent_common.TICK_SECONDS", FAST_TICK)
    monkeypatch.setattr(link, "BACKOFF_FIRST", 0.05)
    monkeypatch.setattr(link, "BACKOFF_MAX", 0.2)
    sock_name = private_socket_name()
    monkeypatch.setenv("SHIFTLEAD_TMUX_SOCKET", sock_name)
    tmux = Tmux(socket_name=sock_name)
    a = HostAgent(tmux=tmux)
    task = asyncio.create_task(a.serve(paths.socket_path()))
    try:
        assert await wait_for(lambda: paths.socket_path().exists(), timeout=5.0, step=0.05)
        yield a
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        kill_private_server(tmux)


async def test_the_link_comes_up_drops_with_the_home_and_comes_back(home, tmp_path, monkeypatch):
    """The shape of *laptop closed for an hour*, from the link's side: up, down with a reason,
    and up again on its own, the backoff starting over."""
    monkeypatch.setenv("SHIFTLEAD_BUILD", "abc123def456")  # what a provisioned agent is started with
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        assert node.home_link["why"] == "linked to kmaster as laptop"
        seen = await home.host_rpc()
        assert seen["mode"] == "home" and seen["links"]["laptop"]["up"] is True
        assert seen["links"]["laptop"]["build"] == "abc123def456"  # said in the hello, kept on the link state
        assert seen["links"]["laptop"]["switched"] is False  # no logins.yml on the node (§4.9e *The window*)
        assert node._home_greeting["cut_over"] is None  # and the home's greeting says it is not cut over
        async with LocalClient() as c:
            mine = await c.call("host")
            assert mine["home_reachable"] is True and mine["link"]["up"] is True
            # a frame well past asyncio's 64 KiB default crosses the whole path — subprocess pipe,
            # bridge, the home's socket — and the link is still there afterwards (step 3b's snapshot)
            with pytest.raises(link.LinkError, match="unknown link method"):
                await node._home_mux.request("not-a-method", timeout=10, pad="x" * 200_000)
            assert await node._home_mux.request("ping", timeout=10) == "pong"
            # up: the mailbox call is forwarded to the home (step 5), which reads the bare id as
            # this node's session — and has no such record
            with pytest.raises(AgentError, match="no session ao-x-w@laptop"):
                await c.call("msg", to=["ao-x-w"], text="hi")
        home.stop()
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05)
        assert await wait_for(lambda: "agent down on the home" in node.home_link["why"], timeout=10.0, step=0.05), (
            node.home_link
        )
        await home.start()
        assert await wait_for(node.home_reachable, timeout=15.0, step=0.05), node.home_link
        assert (await home.host_rpc())["links"]["laptop"]["up"] is True


async def test_the_home_takes_a_nodes_login_move_over_the_link(home, tmp_path, monkeypatch):
    """§4.4a *A login move from a node* (TD-2070): the home's link handler dispatches `login_move` to its taker,
    which reads the id as that node's record — here none — rather than answering an unknown method, so a node's
    session can be moved at all."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        with pytest.raises(link.LinkError, match="no session ao-gone@laptop"):
            await node._home_mux.request("login_move", timeout=10, id="ao-gone", to="hookstub:second", handoff="")
        assert await node._home_mux.request("ping", timeout=10) == "pong", "the link stands after the refusal"


async def test_the_home_notices_a_node_that_went_away(home, tmp_path, monkeypatch):
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)

    async def down():
        return (await home.host_rpc())["links"]["laptop"]["up"] is False

    for _ in range(100):
        if await down():
            break
        await asyncio.sleep(0.05)
    seen = (await home.host_rpc())["links"]["laptop"]
    assert seen["up"] is False and seen["why"]


async def test_a_host_the_home_has_not_authorised_is_refused_in_words(home, tmp_path, monkeypatch):
    home.write_hosts(["host1"])  # read on every use: no restart
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(lambda: node.home_link["why"].startswith("refused:"), timeout=10.0, step=0.05)
        assert "laptop is not an authorised node" in node.home_link["why"] and not node.home_reachable()
        assert "laptop" not in (await home.host_rpc())["links"]


async def test_the_name_comes_from_the_key_and_a_node_that_disagrees_is_told(home, tmp_path, monkeypatch):
    home.write_hosts(["laptop", "desk"])
    async with node_agent(tmp_path, monkeypatch, home.dial_command(host="desk")) as node:  # the key says `desk`
        assert await wait_for(lambda: node.home_link["why"].startswith("refused:"), timeout=10.0, step=0.05)
        assert "bound to desk, and the node calls itself laptop" in node.home_link["why"]


async def test_ssh_failed_and_agent_down_are_told_apart(tmp_path, monkeypatch):
    async with node_agent(tmp_path, monkeypatch, ["false"]) as node:
        assert await wait_for(lambda: node.home_link["why"].startswith("ssh failed"), timeout=10.0, step=0.05)
    empty = tmp_path / "nobody-home"
    empty.mkdir()
    cmd = ["env", f"SHIFTLEAD_HOME={empty}", sys.executable, "-m", "sessionorc.agent", "link", "--host", "laptop"]
    async with node_agent(tmp_path, monkeypatch, cmd) as node:
        assert await wait_for(lambda: "agent down on the home" in node.home_link["why"], timeout=10.0, step=0.05)


async def test_a_container_node_dials_the_homes_socket_with_no_ssh_and_survives_its_restart(
    home, tmp_path, monkeypatch
):
    """TD-057 step 3c.1: the home binds `links/<name>/link.sock` for each `nodes:` entry and the
    node opens it directly — no ssh, no bridge — and what the node holds is the *directory*, so a
    home that unlinks and re-binds its socket on restart is found again."""
    sock = home.dir / "links" / "laptop" / "link.sock"
    assert await wait_for(sock.exists, timeout=5.0, step=0.05)  # bound just after agent.sock, which start() waited on
    assert (sock.parent.stat().st_mode & 0o777) == 0o700 and (sock.stat().st_mode & 0o777) == 0o600
    async with node_agent(tmp_path, monkeypatch, socket=sock) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        assert node.home_link["why"] == "linked to kmaster as laptop"
        seen = await home.host_rpc()
        assert seen["links"]["laptop"]["up"] is True
        assert await node._home_mux.request("ping", timeout=10) == "pong"
        home.stop()
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05)
        assert await wait_for(lambda: node.home_link["why"].startswith("cannot connect: "), timeout=10.0, step=0.05), (
            node.home_link
        )
        assert not sock.exists()  # the home took its socket with it; the directory stayed
        await home.start()
        assert await wait_for(node.home_reachable, timeout=15.0, step=0.05), node.home_link
        assert (await home.host_rpc())["links"]["laptop"]["up"] is True
        # the socket is that node's: a second connection on it is *laptop* too, and replaces the first
        r, w = await asyncio.open_unix_connection(str(sock), limit=link.FRAME_LIMIT)
        other = link.Mux(r, w, nothing)
        run = asyncio.ensure_future(other.run())
        try:
            hello = await other.request("hello", timeout=10, protocol=link.PROTOCOL, host="laptop")
            assert hello["host"] == "laptop"
            with pytest.raises(link.LinkError, match="bound to laptop, and the node calls itself desk"):
                await other.request("hello", timeout=10, protocol=link.PROTOCOL, host="desk")
        finally:
            other.close()
            run.cancel()
    # a node that is not in `nodes:` gets no socket at all
    assert not (home.dir / "links" / "desk").exists()
    # an authorised node on an older build is refused for protocol — and the refusal is recorded on
    # the home's link state, which is what the container supervisor acts on (3c.3)
    r, w = await asyncio.open_unix_connection(str(sock), limit=link.FRAME_LIMIT)
    old_build = link.Mux(r, w, nothing)
    run = asyncio.ensure_future(old_build.run())
    try:
        with pytest.raises(link.LinkError, match="link protocol 0 here is 1"):
            await old_build.request("hello", timeout=10, protocol=0, host="laptop")
    finally:
        old_build.close()
        run.cancel()
    seen = (await home.host_rpc())["links"]["laptop"]
    assert seen["up"] is False and seen["why"].startswith("refused: link protocol 0 here is 1")


async def test_a_link_that_has_not_said_hello_is_refused_every_other_frame(agent, monkeypatch):
    """TD-2792 (§4.4a *Who may connect*): the name, listing and protocol checks run inside `hello`, so they bind
    only because `_serve_link` refuses every other frame before it. A fresh link that skips `hello`, and a link
    whose `hello` was refused, both get *say hello first* for `snapshot` and `forward`: no record is taken, and
    no forwarded call runs as the person at that node. The refused hello's delayed close is held until both are
    answered (TD-3024), so the order is a condition and not a fifth of a second of wall-clock time."""
    (paths.home() / "hosts.yml").write_text("nodes: [laptop]\n")
    loop, held = asyncio.get_running_loop(), []
    call_later = loop.call_later

    def hold_link_close(delay, callback, *args, **kwargs):
        if getattr(callback, "__func__", None) is link.Mux.close:  # `_serve_link`'s close after a refused hello
            held.append((callback, args))
            return None
        return call_later(delay, callback, *args, **kwargs)

    monkeypatch.setattr(loop, "call_later", hold_link_close)
    path, served = str(scratch_dir("nh") / "l.sock"), []  # short: AF_UNIX (TD-1100)

    async def serve(r, w):
        task = asyncio.ensure_future(agent._serve_link({"host": "laptop"}, r, w))
        served.append(task)

    server = await asyncio.start_unix_server(serve, path=path, limit=link.FRAME_LIMIT)

    async def refused_before_hello(peer: link.Mux) -> None:
        with pytest.raises(link.LinkError, match="say hello first"):
            await peer.request("snapshot", timeout=10, records=[record()])
        with pytest.raises(link.LinkError, match="say hello first"):
            await peer.request("forward", timeout=10, rpc="inbox", params={}, caller=None, token="")
        assert not agent.remote.get("laptop")
        assert "laptop" not in agent._link_muxes and not agent._forwarded_calls

    try:
        for refused_hello in (None, {"protocol": 0, "host": "laptop"}, {"protocol": link.PROTOCOL, "host": "desk"}):
            r, w = await asyncio.open_unix_connection(path, limit=link.FRAME_LIMIT)
            peer = link.Mux(r, w, nothing)
            run = asyncio.ensure_future(peer.run())
            try:
                if refused_hello is not None:
                    with pytest.raises(link.LinkError, match="protocol 0|calls itself desk"):
                        await peer.request("hello", timeout=10, **refused_hello)
                await refused_before_hello(peer)  # the refused hello's close comes after its reply, not before these
                if refused_hello is not None:
                    assert len(held) == 1, held  # the close was asked for, and held until now
                    close, args = held.pop()
                    close(*args)
                    await asyncio.wait_for(run, timeout=10)  # released, it ends the link
            finally:
                peer.close()
                run.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await run
    finally:
        server.close()
        for task in served:
            task.cancel()
        await asyncio.gather(*served, return_exceptions=True)


async def test_a_node_takes_no_links_and_a_home_not_its_own_name(tmp_path, monkeypatch):
    async with node_agent(tmp_path, monkeypatch, ["false"]) as node:
        assert "not a home" in node._link_refusal("desk", {"protocol": link.PROTOCOL})


# -- a node's records at the home (step 3b) -------------------------------------------------------------


def record(rid="ao-x-w", host="laptop", **kw):
    from sessionorc.models import Session

    base = dict(id=rid, name="w", kind="agent", adapter="claude-code", dir="/tmp/x", host=host, state="working")
    return Session(**{**base, **kw}).to_dict()


async def test_the_home_adopts_applies_by_owner_and_a_snapshot_is_the_truth(agent):
    """`_take_records`, without a link: adoption whole, `apply_node` on a known record, another
    host's record dropped, and a snapshot forgetting what it does not list."""
    assert agent._take_records("laptop", [record(team="grind", controllers=["ao-x-lead"])], whole=True) == 1
    held = agent.remote["laptop"]["ao-x-w"]
    assert held.team == "grind" and held.controllers == ["ao-x-lead"]  # adopted whole, home-owned fields too
    held.team = "renamed-at-home"
    agent._take_records("laptop", [record(state="idle", team="the-nodes-stale-copy")], whole=False)
    assert held.state == "idle" and held.team == "renamed-at-home"  # a report moves only what the node owns
    # a laptop cannot report on kmaster's sessions, or on anyone's but its own
    assert (
        agent._take_records(
            "laptop", [record("ao-evil", host=agent.host), record("ao-evil2", host="desk")], whole=False
        )
        == 0
    )
    assert set(agent.remote["laptop"]) == {"ao-x-w"} and "ao-evil" not in agent.sessions
    agent._take_records("laptop", [record("ao-x-other")], whole=True)  # the snapshot lacks ao-x-w
    assert set(agent.remote["laptop"]) == {"ao-x-other"}
    assert "ao-x-w@laptop" in agent._gone and not paths.remote_dir("laptop").joinpath("ao-x-w.json").exists()


async def test_another_hosts_record_is_addressed_unreachable_until_its_node_dials_and_never_acted_on(agent):
    agent._take_records("laptop", [record(turn_at="2026-10-29T10:00:00Z")], whole=True)
    async with LocalClient() as c:
        (v,) = await c.call("list")
        assert v["id"] == "ao-x-w@laptop" and v["host"] == "laptop"
        assert v["state"] == "unreachable" and v["last_state"] == "working" and v["host_link"]["up"] is False
        assert agent.remote["laptop"]["ao-x-w"].state == "working"  # an overlay on the view, never the record
        agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
        assert (await c.call("get", id="ao-x-w@laptop"))["state"] == "working"
        seen = await c.call("seen", id="ao-x-w@laptop")
        assert seen["seen_at"] == "2026-10-29T10:00:00Z"  # a look is the home's to record: the turn it saw
        # …and the reply frames the record as the home addresses it, as `get` does (TD-075's review
        # of #348): the node's own `id` came back before, until the next push corrected it
        assert seen["id"] == "ao-x-w@laptop" and "asks_waiting" in seen and "alarm_to" in seen
        agent.links["laptop"] = {"up": False, "since": "t", "why": "the lid closed"}
        with pytest.raises(AgentError, match="runs on laptop: unreachable since t — the lid closed; refused, not"):
            await c.call("kill", id="ao-x-w@laptop")
        with pytest.raises(AgentError, match="runs on laptop: unreachable since t — the lid closed; refused, not"):
            await c.call("explain", id="ao-x-w@laptop")  # a read crosses the link since 4b.1, and needs it up
    # a restarted home still has them, from `remote/laptop/`
    again = HostAgent(tmux=agent.tmux)
    assert (
        again.remote["laptop"]["ao-x-w"].seen_at
        and again._view(again.remote["laptop"]["ao-x-w"])["state"] == "unreachable"
    )


async def test_laptop_closed_its_cards_go_unreachable_and_come_back(home, hookstub, tmp_path, monkeypatch):
    """TD-057 step 3's test. The lid closes: the link drops while the node's sessions live on. The
    home's cards for that host read `unreachable` with the reason, keep what was last known, and
    lift by themselves when the node dials back in — its snapshot first."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            s = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name)
        address = f"{s['id']}@laptop"

        async def at_home():
            async with LocalClient(sock=home.dir / "agent.sock") as h:
                return {v["id"]: v for v in await h.call("list")}.get(address)

        async def until(pred, timeout=15.0):
            for _ in range(int(timeout / 0.1)):
                v = await at_home()
                if pred(v):
                    return v
                await asyncio.sleep(0.1)
            raise AssertionError(f"never: {await at_home()}")

        v = await until(lambda v: v is not None and v["state"] != "unreachable")
        assert v["host"] == "laptop" and v["host_link"]["up"] is True and v["name"] == "w"
        lid = shut_the_lid(node, monkeypatch)
        v = await until(lambda v: v is not None and v["state"] == "unreachable")
        assert v["last_state"] in ("working", "idle") and v["host_link"]["why"]
        lid.set()
        v = await until(lambda v: v is not None and v["state"] != "unreachable")  # nobody did anything
        assert v["host_link"]["up"] is True
        async with LocalClient() as c:
            await c.call("kill", id=s["id"])  # and a change on the node reaches the home
        await until(lambda v: v is not None and v["state"] == "exited")


async def test_a_report_after_the_first_hook_still_lands_and_a_record_that_will_not_parse_is_not_forgotten(agent):
    """Review of PR #202. `adapter_id` is set by the first hook *after* create: an identity check over
    it froze the home's copy for good. And a snapshot forgets only what it omits — a record it lists
    and the home cannot take is kept, mail and all."""
    agent._take_records("laptop", [record(adapter_id=None)], whole=True)
    agent._take_records("laptop", [record(adapter_id="tool-uuid", state="idle", name="renamed")], whole=False)
    held = agent.remote["laptop"]["ao-x-w"]
    assert (held.adapter_id, held.state, held.name) == ("tool-uuid", "idle", "renamed")
    agent._take_records("laptop", [record(dir="/tmp/another-session-entirely")], whole=True)  # refused by `apply_node`
    assert "ao-x-w" in agent.remote["laptop"] and held.dir == "/tmp/x"  # listed, so not forgotten


class FakeMux:
    closed_why = None

    def __init__(self, during=None, stall=False, refuse=False):
        self.during, self.stall, self.refuse, self.sent = during, stall, refuse, []

    async def request(self, method, timeout=None, **params):
        self.sent.append((method, params))
        if self.during:
            self.during()
        return {"taken": len(params.get("records") or [])}

    async def notify(self, method, **params):
        if self.stall:
            await asyncio.sleep(30)
        if self.refuse:
            raise link.FrameTooLarge("too large to send: 9000000 bytes, past the 8388608-byte frame limit")
        self.sent.append((method, params))

    def close(self, why="closed"):
        self.closed_why = why


async def test_a_record_created_while_the_snapshot_is_out_goes_in_the_first_report(agent, monkeypatch):
    from sessionorc.models import Session

    agent.mode, agent.home = "node", "kmaster"
    mk = lambda rid: Session(id=rid, name=rid, kind="agent", adapter="claude-code", dir="/tmp/x", host=agent.host)  # noqa: E731
    agent.sessions["ao-x-a"] = mk("ao-x-a")
    mux = FakeMux(during=lambda: agent.sessions.__setitem__("ao-x-b", mk("ao-x-b")))
    agent._home_mux = mux
    await agent._send_snapshot(mux)
    assert [r["id"] for r in mux.sent[0][1]["records"]] == ["ao-x-a"]
    await agent._report_home()
    assert mux.sent[1][0] == "report" and [r["id"] for r in mux.sent[1][1]["records"]] == ["ao-x-b"]
    agent.sessions.pop("ao-x-a"), agent.sessions.pop("ao-x-b")


async def test_a_report_that_cannot_be_written_gives_the_link_up_instead_of_stalling_the_node(agent, monkeypatch):
    from sessionorc.models import Session

    monkeypatch.setattr("sessionorc.agent_common.REPORT_WRITE", 0.2)
    agent.mode, agent.home = "node", "kmaster"
    agent._home_mux, agent._snapshot_sent = FakeMux(stall=True), True
    agent.sessions["ao-x-a"] = Session(
        id="ao-x-a", name="a", kind="agent", adapter="claude-code", dir="/tmp/x", host=agent.host
    )
    agent._mark_record(agent.host, "ao-x-a")  # what its save does (TD-2603)
    await asyncio.wait_for(agent._report_home(), timeout=3)  # returns: the tick is not held for `LINK_SILENCE`
    assert "could not be written within 0.2 s" in agent._home_mux.closed_why
    agent.sessions.pop("ao-x-a")


async def test_a_report_the_node_refuses_to_write_is_not_marked_as_told(agent):
    """TD-066: a frame past the limit is refused at the writing end, which is a `LinkError` where
    only `LinkClosed` and a timeout were handled. The records in that batch must not be marked
    reported over a write that never happened — the whole batch, not just the one that was too
    large — or the home keeps their old state and nothing ever sends it again."""
    from sessionorc.models import Session

    agent.mode, agent.home = "node", "kmaster"
    agent._home_mux, agent._snapshot_sent = FakeMux(refuse=True), True
    agent.sessions["ao-x-a"] = Session(
        id="ao-x-a", name="a", kind="agent", adapter="claude-code", dir="/tmp/x", host=agent.host
    )
    agent._mark_record(agent.host, "ao-x-a")  # what its save does (TD-2603)
    await agent._report_home()
    assert "could not be written" in agent._home_mux.closed_why  # started over, as a failed snapshot is
    assert "ao-x-a" not in agent._reported
    # the next link carries it, which is the whole point of not having marked it
    agent._home_mux = FakeMux()
    agent._mark_links_whole()  # what the next link's snapshot does (TD-2603)
    await agent._report_home()
    assert [r["id"] for r in agent._home_mux.sent[0][1]["records"]] == ["ao-x-a"]
    agent.sessions.pop("ao-x-a")
    agent._reported.clear()


# -- acts across the link (step 4a) ---------------------------------------------------------------------


async def test_the_gate_reads_one_graph_with_every_address_from_the_homes_point_of_view(agent, tmp_path):
    """Step 4a: a remote record's `controllers` are stored as its node writes them — the home's
    lead bare-qualified `@kmaster`, the node's own sessions bare — and the gate reads them
    re-addressed, so a lead here holding `control` over a member there passes the same two-part
    check it passes today, and is then refused only for what is true: the host is unreachable."""
    async with LocalClient() as person:
        lead = await person.call(
            "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"]
        )
        await person.call("set_grants", id=lead["id"], add=["control"])
    agent._take_records(
        "laptop", [record(controllers=[f"{lead['id']}@{agent.host}", "ao-x-sib"], team="g")], whole=True
    )
    g = agent._graph()
    assert g["ao-x-w@laptop"] is agent.remote["laptop"]["ao-x-w"]  # the record itself, never a copy (step 5)
    assert agent._ctl(g["ao-x-w@laptop"]) == [lead["id"], "ao-x-sib@laptop"]  # read from here
    assert agent.remote["laptop"]["ao-x-w"].controllers == [f"{lead['id']}@{agent.host}", "ao-x-sib"]  # untouched
    assert (await agent.rpc_get("ao-x-w@laptop"))["controllers"] == [lead["id"], "ao-x-sib@laptop"]
    assert "ao-x-w@laptop" not in agent.sessions  # never widened
    async with LocalClient(caller=lead["id"]) as c, LocalClient(caller="ao-stranger") as stranger:
        with pytest.raises(AgentError, match="runs on laptop: unreachable since .*refused, not queued"):
            await c.call("kill", id="ao-x-w@laptop")  # gated: passed; routed: no link
        with pytest.raises(AgentError, match="needs the control grant"):
            await stranger.call("kill", id="ao-x-w@laptop")
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="unknown host desk: not under `nodes:`"):
            await person.call("create", name="x", dir=str(tmp_path), adapter="shell", host="desk")
        with pytest.raises(AgentError, match="runs on laptop: unreachable"):
            await person.call("set_stop", id="ao-x-w@laptop", run_until="+1h")  # a home edit waits for the link too
        assert agent.remote["laptop"]["ao-x-w"].run_until is None
        await person.call("kill", id=lead["id"])


class Acts:
    """A spy on the node's `act` handler: what the home routed to it."""

    def __init__(self, node, monkeypatch):
        self.taken = []
        orig = node._act

        async def spy(params):
            self.taken.append(params)
            return await orig(params)

        monkeypatch.setattr(node, "_act", spy)


async def at_home(home, address):
    async with LocalClient(sock=home.dir / "agent.sock") as h:
        return {v["id"]: v for v in await h.call("list")}.get(address)


async def home_ticked_since(home, at, timeout=15.0):
    """Until the home's `host.json` holds a `last_tick` later than `at` (a whole second, as the stamp is)."""
    path = home.dir / "host.json"
    for _ in range(int(timeout / 0.1)):
        with contextlib.suppress(OSError, ValueError):
            stamp = json.loads(path.read_text()).get("last_tick") or ""
            if stamp and datetime.fromisoformat(stamp.replace("Z", "+00:00")) > at:
                return
        await asyncio.sleep(0.1)
    raise AssertionError(f"the home never ticked after {at}: {path.read_text() if path.exists() else 'no host.json'}")


async def until(home, address, pred, timeout=15.0):
    for _ in range(int(timeout / 0.1)):
        v = await at_home(home, address)
        if pred(v):
            return v
        await asyncio.sleep(0.1)
    raise AssertionError(f"never: {await at_home(home, address)}")


async def test_acts_are_gated_at_the_home_executed_on_the_node_and_the_verdict_returned(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-057 step 4a. A `send` and a `kill` from the home on `id@laptop` run on the node and the
    reply is the record as it now stands; a caller without `control` is refused at the home before
    anything crosses (the node's handler never sees it); a home-owned edit lands on both copies."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        acts = Acts(node, monkeypatch)
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            lead = await person.call(
                "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"]
            )
            await person.call("set_grants", id=lead["id"], add=["control"])
            # a person's send: typed on the node and recorded there (a send without `wait` returns nothing,
            # here as everywhere), and the home's copy carries the `sends` entry before the reply
            assert await person.call("send", id=address, text="echo ACT-OK") is None
            assert node.sessions[w["id"]].sends[-1].text == "echo ACT-OK" and acts.taken[-1]["rpc"] == "send"
            assert (await at_home(home, address))["sends"][-1]["text"] == "echo ACT-OK"
            assert acts.taken[-1]["caller"] is None and acts.taken[-1]["params"]["id"] == w["id"]
            # the lead is nobody to it yet: refused at the home, and the node never hears of it
            n = len(acts.taken)
            async with LocalClient(sock=home.dir / "agent.sock", caller=lead["id"]) as as_lead:
                with pytest.raises(AgentError, match="not in its controllers"):
                    await as_lead.call("kill", id=address)
                assert len(acts.taken) == n and node.sessions[w["id"]].state != "exited"
                # a home-owned edit: the home's copy and the node's replica agree, each in its own address
                v = await person.call("set_controllers", id=address, add=[lead["id"]])
                assert v["controllers"] == [lead["id"]] and v["id"] == address
                assert node.sessions[w["id"]].controllers == [f"{lead['id']}@kmaster"]
                assert (await at_home(home, address))["controllers"] == [lead["id"]]
                # and now the lead's kill crosses, runs there, and the verdict comes back at once
                v = await as_lead.call("kill", id=address)
                assert v["state"] == "exited" and v["id"] == address
                assert node.sessions[w["id"]].state == "exited"
                assert acts.taken[-1]["rpc"] == "kill" and acts.taken[-1]["caller"] == f"{lead['id']}@kmaster"
                assert (await at_home(home, address))["state"] == "exited"  # applied from the reply, not a later report
                # a node's refusal comes back in words, and a remove is forgotten at both ends
                with pytest.raises(AgentError, match="laptop: .* is closed"):
                    await as_lead.call("close", id=address) and await as_lead.call("send", id=address, text="x")
                await as_lead.call("remove", id=address)
                assert w["id"] not in node.sessions and await at_home(home, address) is None
            await person.call("kill", id=lead["id"])


async def test_a_node_routed_sit_out_with_the_brief_due_is_stopped_by_the_nodes_own_stop_branch(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.3 *No send until it is in* (TD-1637): the home's copy of a node's record can be up to `REPORT_EVERY`
    stale, so a sit-out of a node's member keeps today's order — the wrap-up routed to the node, whose own
    `rpc_send` stop branch stops a member whose brief is not in, nothing typed — and the home's mark is written
    after the act returns."""
    # the start hooks ride the brief (the stub's default already, said here so the test does not lean on it);
    # only the node reads it: the home routes a node's record before `_brief_holds`
    monkeypatch.setattr(hookstub, "start_context", False, raising=False)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        acts = Acts(node, monkeypatch)
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        rec = node.sessions[w["id"]]
        rec.first_prompt = "the brief"  # due: neither sent nor given up on
        assert node._brief_holds(rec)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        marks_at_the_act = []
        orig = node._act

        async def act(params):
            if params.get("rpc") == "send":  # the home's mark not yet written when the wrap-up crosses
                marks_at_the_act.append((await at_home(home, address)).get("sit_out"))
            return await orig(params)

        monkeypatch.setattr(node, "_act", act)
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            view = await person.call("relaunch", id=address, sit_out=True)
        assert acts.taken[-1]["rpc"] == "send" and acts.taken[-1]["params"]["wrapup"] is True  # routed as today
        assert marks_at_the_act == [None]
        assert rec.state == "exited" and rec.sends == [] and rec.wrapup_at is None  # stopped there, nothing typed
        assert view["sit_out"]["at"] and view["id"] == address
        await until(home, address, lambda v: v is not None and v["state"] == "exited")


async def test_a_node_refuses_an_act_for_a_record_that_is_not_its_own(agent):
    """The node's side of *routes acts only to records whose host is that node's* (§4.4a): an `act`
    naming another host's record, or a create for another host, is refused in words and nothing
    runs — whatever the home (or anything on the link) sent."""
    agent.mode, agent.home = "node", "kmaster"
    with pytest.raises(link.LinkError, match="ao-x-w@desk is not on .*: not my host"):
        await agent._act({"rpc": "kill", "params": {"id": "ao-x-w@desk"}, "caller": None})
    with pytest.raises(link.LinkError, match="a create for desk is not .*: not my host"):
        await agent._act({"rpc": "create", "params": {"name": "w", "dir": "/tmp", "host": "desk"}, "caller": None})
    with pytest.raises(link.LinkError, match="'msg' is not an act a node executes"):
        await agent._act({"rpc": "msg", "params": {"to": ["x"], "text": "hi"}, "caller": None})
    with pytest.raises(link.LinkError, match="no session ao-nope"):
        await agent._act({"rpc": "kill", "params": {"id": "ao-nope"}, "caller": None})


async def test_an_act_on_an_unreachable_host_is_refused_and_never_runs_when_the_link_returns(
    home, hookstub, tmp_path, monkeypatch
):
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        lid = shut_the_lid(node, monkeypatch)
        await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            with pytest.raises(AgentError, match="runs on laptop: unreachable since .*; refused, not queued"):
                await person.call("kill", id=address)
            with pytest.raises(AgentError, match="runs on laptop: unreachable"):
                await person.call("host_dir", host="laptop", dir=str(tmp_path))
        lid.set()
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        await asyncio.sleep(0.5)  # nothing was queued: the session is still there after the link came back
        assert node.sessions[w["id"]].state != "exited"
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            assert (await person.call("host_dir", host="laptop", dir=str(tmp_path)))["exists"] is True
            assert (await person.call("host_dir", host="laptop", dir=str(tmp_path / "nope")))["exists"] is False


async def test_a_create_with_a_host_lands_on_the_node_and_is_adopted_at_the_home(home, hookstub, tmp_path, monkeypatch):
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            lead = await person.call(
                "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"]
            )
            await person.call("set_grants", id=lead["id"], add=["control"])
            async with LocalClient(sock=home.dir / "agent.sock", caller=lead["id"]) as as_lead:
                v = await as_lead.call(
                    "create", name="w2", dir=str(tmp_path), adapter=hookstub.name, unattended=True, host="laptop"
                )
            assert v["id"].endswith("@laptop") and v["host"] == "laptop"
            rid = v["id"].removesuffix("@laptop")
            assert rid in node.sessions and all(s["id"] != rid for s in await person.call("list"))  # landed there
            assert node.sessions[rid].controllers == [f"{lead['id']}@kmaster"]  # the creator, as the node addresses it
            assert v["controllers"] == [lead["id"]]  # and as the home does
            assert (await person.call("get", id=v["id"]))["state"] != "unreachable"  # adopted before the reply
            check = await person.call("name_check", dir=str(tmp_path), name="w2", host="laptop")
            assert check["verdict"] == "live" and check["holder"] == f"{rid}@laptop"  # addressed, like every reply
            await person.call("kill", id=v["id"])
            await person.call("kill", id=lead["id"])


async def test_a_switched_node_says_so_and_launches_nothing_until_its_home_is_cut_over(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-2070, design §4.9e *The window* step 2: a node's greeting says whether it holds a `logins.yml`, the home's
    answer says whether it is cut over, and between the node's move and the home's the node holds no profile, so
    a create there is refused in the design's words; once the home is cut over, the next greeting says so."""
    (tmp_path / "laptop").mkdir()
    (tmp_path / "laptop" / "logins.yml").write_text("logins: {}\naccounts: {}\nforgotten: {}\n")
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        assert (await home.host_rpc())["links"]["laptop"]["switched"] is True
        assert node._home_greeting["cut_over"] is None
        async with LocalClient() as person:
            with pytest.raises(AgentError, match="this host is switched and the home is not yet"):
                await person.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name)
        assert not node.sessions, "refused before anything is made"
        home.stop()
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05)
        (home.dir / "settings.yml").write_text("cut_over: '2026-11-26'\n")
        await home.start()
        assert await wait_for(
            lambda: node.home_reachable() and (node._home_greeting or {}).get("cut_over"), timeout=15.0, step=0.05
        ), node.home_link
        assert node._home_greeting["cut_over"] == "2026-11-26"
        async with LocalClient() as person:
            made = await person.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name)
            assert made["id"] in node.sessions
            await person.call("kill", id=made["id"])


async def test_a_switched_node_with_no_greeting_reads_its_replica_of_the_homes_marker(agent, tmp_path):
    """TD-2070: the home is cut over where its greeting said so or the node's replica of its `settings.yml` holds the
    marker — before any greeting, or from an older home's, the replica alone; a node with no `logins.yml`, and a
    home, are never refused."""
    await park_ticks(agent)
    agent.mode = "node"
    try:
        assert not agent._switched_before_home(), "no logins.yml: not switched"
        (paths.home() / "logins.yml").write_text("logins: {}\naccounts: {}\nforgotten: {}\n")
        agent._home_greeting, agent._first_shape_off = None, False
        assert agent._switched_before_home()
        agent._home_greeting = {"protocol": link.PROTOCOL, "home": "kmaster"}  # an older home's greeting
        assert agent._switched_before_home()
        agent._first_shape_off = True
        assert not agent._switched_before_home(), "the replica holds the marker"
        agent._home_greeting = {"cut_over": None}
        assert not agent._switched_before_home(), "a replica pushed after the greeting is the newer word"
        agent._home_greeting, agent._first_shape_off = {"cut_over": "2026-11-26"}, False
        assert not agent._switched_before_home(), "the greeting said so"
        agent._home_greeting = {"cut_over": None}
        agent.mode = "home"
        assert not agent._switched_before_home(), "a home's own move writes both together"
    finally:
        agent.mode = "home"
        agent._home_greeting = None


# -- reads of a pane across the link, and a permission answered over it (step 4b.1) ------------------------


async def test_a_read_of_another_hosts_pane_crosses_as_a_read_ungated_and_only_ever_a_read(agent):
    """`tail` and `explain` on `id@laptop` go to that node as the `read` link method — never `act` —
    for any caller, the gate being for acts (§9 invariant 11); the reply comes back with its
    addresses in the home's form and nothing else touched; a link that is down refuses it."""

    class Reads(FakeMux):
        async def request(self, method, timeout=None, **params):
            self.sent.append((method, params))
            if params["rpc"] == "tail":
                return ["line one", "ao-x-w is not an address here"]
            return {"id": "ao-x-w", "state": "working", "tail": ["ao-x-w"], "reason": "no screen rule matched"}

    agent._take_records("laptop", [record(controllers=["ao-x-lead"])], whole=True)
    agent._link_muxes["laptop"] = mux = Reads()
    agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
    async with LocalClient(caller="ao-stranger") as stranger:
        assert await stranger.call("tail", id="ao-x-w@laptop", lines=5) == ["line one", "ao-x-w is not an address here"]
        x = await stranger.call("explain", id="ao-x-w@laptop")
        assert x["id"] == "ao-x-w@laptop" and x["tail"] == ["ao-x-w"]  # the id addressed; a screen line untouched
        assert mux.sent == [
            ("read", {"rpc": "tail", "params": {"id": "ao-x-w", "lines": 5}}),
            ("read", {"rpc": "explain", "params": {"id": "ao-x-w"}}),
        ]
        with pytest.raises(AgentError, match="needs the control grant"):
            await stranger.call("kill", id="ao-x-w@laptop")  # reading is not acting
        with pytest.raises(AgentError, match="no session ao-x-nope@laptop"):
            await stranger.call("tail", id="ao-x-nope@laptop")
        del agent._link_muxes["laptop"]
        agent.links["laptop"] = {"up": False, "since": "t", "why": "the lid closed"}
        with pytest.raises(
            AgentError, match="runs on laptop: unreachable since t — the lid closed; refused, not queued"
        ):
            await stranger.call("tail", id="ao-x-w@laptop")
    assert len(mux.sent) == 2  # nothing was queued for the link's return


async def test_a_node_serves_the_home_a_read_and_nothing_else_through_it(agent):
    """The node's end: `read` runs `NODE_READS` and only them — an acting method asked for through
    it is refused, whatever sent it — and a record of another host is not this node's to read."""
    agent.mode, agent.home = "node", "kmaster"
    for rpc in ("kill", "send", "set_grants", "decide", "msg"):
        with pytest.raises(link.LinkError, match=f"'{rpc}' is not a read a node serves the home"):
            await agent._from_home("read", {"rpc": rpc, "params": {"id": "ao-x-w"}})
    with pytest.raises(link.LinkError, match="ao-x-w@desk is not on .*: not my host"):
        await agent._from_home("read", {"rpc": "tail", "params": {"id": "ao-x-w@desk"}})
    with pytest.raises(link.LinkError, match="no session ao-nope"):
        await agent._from_home("read", {"rpc": "explain", "params": {"id": "ao-nope"}})
    with pytest.raises(link.LinkError, match="'tail' is not an act a node executes"):
        await agent._from_home("act", {"rpc": "tail", "params": {"id": "ao-x-w"}, "caller": None})


async def test_the_home_reads_a_nodes_pane_and_a_stranger_reads_it_too(home, tmp_path, monkeypatch):
    """TD-057 step 4b.1, end to end: `ao tail` and `ao explain` at the home on a session of the
    node return that node's pane; a session with no grant reads it as well and still cannot act."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as _node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
            await c.call("send", id=w["id"], text="echo PANE-$((6*7))")
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        sock = home.dir / "agent.sock"
        async with LocalClient(sock=sock) as person, LocalClient(sock=sock, caller="ao-stranger") as stranger:
            for _ in range(100):
                lines = await person.call("tail", id=address, lines=20)
                if any("PANE-42" in ln for ln in lines):
                    break
                await asyncio.sleep(0.1)
            assert any("PANE-42" in ln for ln in lines), lines
            x = await stranger.call("explain", id=address)
            assert x["id"] == address and x["adapter"] == "shell" and any("PANE-42" in ln for ln in x["tail"])
            with pytest.raises(AgentError, match="needs the control grant"):
                await stranger.call("kill", id=address)
            await person.call("kill", id=address)


async def test_a_permission_waiting_on_a_node_is_answered_at_the_home_and_says_so_when_the_link_drops(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.4a "Permission prompts follow the same line". The hook blocks on its node; the home's card
    reads `needs-you` and the person's answer there reaches the node's waiter, which returns it to
    the hook. With the link down: the card's pending says *host unreachable*, `decide` is refused,
    never queued, and the hook keeps blocking until its own timeout."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")

        async def hook(tool_use_id, wait):
            async with LocalClient() as c:  # the hook script's call, on the node's own socket
                return await c.call(
                    "hook",
                    session=w["id"],
                    kind="permission",
                    text="Bash: git push",
                    tool_use_id=tool_use_id,
                    wait_seconds=wait,
                )

        blocked = asyncio.ensure_future(hook("tu-1", 20))
        v = await until(
            home, address, lambda v: v is not None and (v.get("pending") or {}).get("tool_use_id") == "tu-1"
        )
        assert v["state"] == "needs-you" and v["pending"]["kind"] == "permission"
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("decide", id=address, tool_use_id="tu-1", behavior="allow")
            assert await asyncio.wait_for(blocked, timeout=10) == {"behavior": "allow", "reason": None}
            await until(home, address, lambda v: v is not None and v["state"] == "working")
            # the lid closes mid-prompt
            blocked = asyncio.ensure_future(hook("tu-2", 4))
            await until(
                home, address, lambda v: v is not None and (v.get("pending") or {}).get("tool_use_id") == "tu-2"
            )
            home.write_hosts([])  # the link stays down: the dialer's backoff was fixed when it started
            node._home_mux.close("the lid closed")
            v = await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
            assert v["last_state"] == "needs-you" and v["pending"]["host_unreachable"] is True
            with pytest.raises(AgentError, match="runs on laptop: unreachable since .*; refused, not queued"):
                await person.call("decide", id=address, tool_use_id="tu-2", behavior="allow")
            assert not blocked.done()  # still blocking on the node
            assert await asyncio.wait_for(blocked, timeout=10) is None  # its own timeout: the terminal dialog
        assert node.sessions[w["id"]].pending.kind == "question"


# -- occupancy across the home and its container nodes (step 3c.4) ----------------------------------------


async def test_a_container_nodes_session_holds_the_checkout_at_the_home_and_the_reverse(agent, tmp_path, monkeypatch):
    """Design §4.4a "A container node": the checkout is one directory here and there, so a record
    of the node's over it is an occupant at the home — `create` here is refused by the anchor
    rule, and a create routed to the node is refused here before it crosses. A machine node's
    record over the same path is another directory and is not read."""
    from sessionorc import containers

    checkout = tmp_path / "repo"
    (checkout / ".devcontainer").mkdir(parents=True)
    (checkout / ".devcontainer" / "devcontainer.json").write_text('{"image": "python:3.12"}')
    hosts_yml = paths.home() / "hosts.yml"
    hosts_yml.write_text(
        f"local:\n  name: {agent.host}\nnodes:\n  cm:\n    container: {{devcontainer: {checkout}}}\n  laptop: {{}}\n"
    )
    assert "cm" in containers.container_nodes()
    # every state below is set by hand — a link, a record's state, an adapter — and a tick would read the
    # links and the panes over them (TD-1612, TD-1677)
    await park_ticks(agent)
    agent.links["cm"] = {"up": True, "since": "t", "why": "linked"}
    agent._take_records("cm", [record("ao-repo-w", host="cm", dir=str(checkout), kind="interactive")], whole=True)
    agent._take_records(
        "laptop", [record("ao-repo-l", host="laptop", dir=str(checkout), kind="interactive")], whole=True
    )
    async with LocalClient() as c:
        assert (await c.call("occupancy", dir=str(checkout)))["occupants"] == ["ao-repo-w@cm (working)"]
        with pytest.raises(AgentError, match="already has agent session ao-repo-w@cm .working.; anchor rule"):
            await c.call("create", name="x", dir=str(checkout), adapter="claude-code")
        # the link down: a blip, or a stopped container whose sessions are dead — it holds nothing here
        agent.links["cm"] = {"up": False, "since": "t", "why": "closed by the other end"}
        assert (await c.call("occupancy", dir=str(checkout)))["occupants"] == []
        agent.links["cm"] = {"up": True, "since": "t", "why": "linked"}
        s = await c.call(
            "create", name="sh", dir=str(checkout), adapter="shell", argv=["bash", "--norc"]
        )  # shells never count
        await c.call("kill", id=s["id"])
        # the reverse: a home session holds it, and a create for the container is refused here
        agent._take_records(
            "cm", [record("ao-repo-w", host="cm", dir=str(checkout), kind="interactive", state="exited")], whole=True
        )
        mine = await c.call("create", name="here", dir=str(checkout), adapter="shell", argv=["bash", "--norc"])
        agent.sessions[mine["id"]].adapter = "claude-code"  # an agent session, as far as the rule is concerned
        with pytest.raises(AgentError, match=f"already has agent session {mine['id']} .working.; anchor rule"):
            await c.call("create", name="y", dir=str(checkout), adapter="claude-code", host="cm")
        # a worktree of it is another directory: not held — and resolved as `create` resolves it, from the
        # main checkout, so a `dir` inside the repo finds the same place (review of PR #215)
        subprocess.run(["git", "-C", str(checkout), "init", "-q"], check=True)
        (checkout / "sub").mkdir()
        agent.links["cm"] = {"up": False, "since": "t", "why": "closed by the other end"}
        with pytest.raises(AgentError, match="unreachable"):
            await c.call("create", name="y", dir=str(checkout), adapter="claude-code", host="cm", worktree="y")
        wt = checkout / ".claude" / "worktrees" / "y"
        wt.mkdir(parents=True)
        held = await c.call("create", name="in-wt", dir=str(wt), adapter="shell", argv=["bash", "--norc"])
        agent.sessions[held["id"]].adapter = "claude-code"
        with pytest.raises(AgentError, match=f"already has agent session {held['id']}"):
            await c.call("create", name="y", dir=str(checkout / "sub"), adapter="claude-code", host="cm", worktree="y")
        agent.sessions[held["id"]].adapter = "shell"
        await c.call("kill", id=held["id"])
        with pytest.raises(AgentError, match="unreachable"):  # a machine node: its path is another directory
            await c.call("create", name="y", dir=str(checkout), adapter="claude-code", host="laptop")
        agent.sessions[mine["id"]].adapter = "shell"
        await c.call("kill", id=mine["id"])


# -- mail across hosts (step 5) ---------------------------------------------------------------------------


async def test_a_forwarded_wait_blocks_at_the_home_as_the_nodes_session_and_its_token_cancels_it(agent):
    """The home's end of `forward` (§4.4a "Mail across hosts"): the call runs under the caller's
    cross-host identity, a `wait` is registered like any other, and the node's `cancel` ends it —
    no ghost wait is charged a wake here."""
    from conftest import wait_for

    agent._take_records("laptop", [record(kind="interactive", unattended=True)], whole=True)
    call = {"rpc": "wait", "params": {"timeout": 30, "scope": "all"}, "caller": "ao-x-w", "token": "t1"}
    task = asyncio.ensure_future(agent._forwarded("laptop", call))
    assert await wait_for(lambda: agent.blocked_in_wait("ao-x-w@laptop"), timeout=5.0, step=0.05)
    assert "t1" in agent._forwarded_calls
    agent._cancel_forwarded("t1")
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not agent._waits and not agent._forwarded_calls
    # a person's forwarded call is a person here, and a node session's is `id@node`
    (paths.home() / "hosts.yml").write_text("nodes: [laptop]\n")  # no entry is no person (§4.4a)
    resp = await agent._forwarded("laptop", {"rpc": "inbox", "params": {}, "caller": None, "token": ""})
    assert resp["result"]["id"] == "person"
    resp = await agent._forwarded("laptop", {"rpc": "inbox", "params": {}, "caller": "ao-x-w", "token": ""})
    assert resp["result"]["id"] == "ao-x-w@laptop"


async def test_the_home_serves_a_node_only_the_calls_a_node_forwards(agent, monkeypatch):
    """TD-2581 (§4.4a *A node forwards; the home answers*): what a node serves itself — a read, `seen`, `hook` — or
    never sends is refused at the home over its link, whoever the caller and whatever the record, before any dispatch:
    a `get` of the home's own record from a node's session is no door into it. A listed call still runs."""
    from sessionorc.models import Session

    agent._take_records("laptop", [record(kind="interactive", unattended=True)], whole=True)
    (paths.home() / "hosts.yml").write_text("nodes:\n  laptop: {}\n")
    home_rec = Session(id="ao-h", name="h", kind="interactive", adapter="shell", dir="/tmp", host=agent.host)
    agent.sessions["ao-h"] = home_rec
    ran: list[str] = []
    real = agent._dispatch

    async def dispatch(req, **kw):
        ran.append(req["method"])
        return await real(req, **kw)

    monkeypatch.setattr(agent, "_dispatch", dispatch)
    for rpc, params in (
        ("get", {"id": f"ao-h@{agent.host}"}),
        ("list", {}),
        ("tail", {"id": f"ao-h@{agent.host}"}),
        ("seen", {"id": f"ao-h@{agent.host}"}),
        ("hook", {"id": f"ao-h@{agent.host}", "event": "Stop"}),
        ("no_such_method", {}),
    ):
        for caller in (None, "ao-x-w"):
            resp = await agent._forwarded("laptop", {"rpc": rpc, "params": params, "caller": caller, "token": ""})
            assert f"{rpc} is not served to a call from laptop" in resp.get("error", ""), (rpc, caller, resp)
    assert ran == [] and home_rec.seen_at is None
    resp = await agent._forwarded("laptop", {"rpc": "queue", "params": {}, "caller": "ao-x-w", "token": ""})
    assert "error" not in resp, resp
    assert ran == ["queue"]


async def test_a_node_session_says_its_own_word_at_the_home_and_nobody_else_says_it(agent):
    """§9 invariant 14 across the link (TD-302): a node's session calls the home as `id@node` while
    its record's id is bare, so `doing` and `progress none` are its own; another session, the same id
    at another host, and the person are still refused."""
    agent._take_records("laptop", [record(kind="interactive", unattended=True)], whole=True)
    (paths.home() / "hosts.yml").write_text("nodes: [laptop]\n")  # no entry is no person (§4.4a)

    async def fwd(rpc, caller, host="laptop", **params):
        return await agent._forwarded(host, {"rpc": rpc, "params": {"id": "ao-x-w", **params}, "caller": caller})

    resp = await fwd("doing", "ao-x-w", text="TD-302: reading the check")
    assert "error" not in resp, resp
    assert agent.remote["laptop"]["ao-x-w"].doing["text"] == "TD-302: reading the check"
    for caller, host in (("ao-x-other", "laptop"), ("ao-x-w", "cm"), (None, "laptop")):
        params = {"id": "ao-x-w@laptop"} if host != "laptop" else {}
        resp = await agent._forwarded(
            host, {"rpc": "doing", "params": {"id": "ao-x-w", "text": "not mine", **params}, "caller": caller}
        )
        assert "only ao-x-w may say what it is doing" in resp["error"], (caller, host, resp)
    resp = await fwd("progress", "ao-x-other", status="none", why="nothing left")
    assert "only ao-x-w may declare itself out of work" in resp["error"]
    resp = await fwd("progress", "ao-x-w", status="none", why="nothing left")
    assert "error" not in resp, resp
    assert agent.remote["laptop"]["ao-x-w"].out_of_work["why"] == "nothing left"


async def test_a_node_members_own_drop_of_a_work_order_writes_its_mark_at_the_home(agent):
    """TD-1706 (design §6 rule 6 *save one the member itself released*): a node's member's `progress` is
    forwarded to the home, whose handler writes the `released` mark for the member's own drop of a work order
    its reading holds; another session's forwarded drop of that claim writes none."""
    from conftest import park_ticks

    from sessionorc import workorders
    from sessionorc.agent_tick import _order_reading

    # the reading below is set by hand: a tick's repo pass would drop `/r`, which no registry lists (TD-1723)
    await park_ticks(agent)
    agent._take_records("laptop", [record(kind="interactive", unattended=True, repo="/r")], whole=True)
    order = workorders.entry({"id": "board:aa", "title": "aa", "decided": {"text": "Go", "date": "2026-11-11"}})
    agent._repos["/r"] = {"name": "r", "root": "/r", "work_orders": {"orders": [order]}}

    async def fwd(caller, status):
        params = {"id": "ao-x-w", "ref": "board:aa", "status": status, "why": "x"}
        return await agent._forwarded("laptop", {"rpc": "progress", "params": params, "caller": caller})

    held = agent.remote["laptop"]["ao-x-w"]
    for caller in ("ao-x-other", "ao-x-w"):
        assert "error" not in (resp := await fwd("ao-x-w", "claimed")), resp
        assert "error" not in (resp := await fwd(caller, "dropped")), resp
        read = _order_reading(agent._repos.get("/r"), "board:aa")
        assert bool(held.released) == (caller == "ao-x-w"), (caller, read)
    answer = {"text": "Go", "date": "2026-11-11"}
    assert held.released == {"board:aa": {"at_drop": answer, "told": answer}}


async def test_a_node_cancels_its_forwarded_call_at_the_home_by_token(agent):
    class Held(FakeMux):
        async def request(self, method, timeout=None, **params):
            self.sent.append((method, params))
            await asyncio.sleep(30)

    agent.mode, agent.home = "node", "kmaster"
    agent._home_mux = mux = Held()
    task = asyncio.ensure_future(agent._forward(7, "wait", {"timeout": 30}, "ao-w"))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert mux.sent[0][0] == "forward" and mux.sent[1] == ("cancel", {"token": mux.sent[0][1]["token"]})
    agent._home_mux = None
    with pytest.raises(Exception, match="unreachable"):
        await agent._forward(8, "msg", {}, "ao-w")


async def test_mail_crosses_the_link_both_ways_and_a_wait_from_the_node_wakes_on_it(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-057 step 5, on one machine. A grinder on the node mails its lead at the home and reads
    the reply; a `wait` from the node blocks at the home and returns on that mail; the node
    session's act on a home session is gated at the home over the one graph and runs there;
    mail to the node while its link is down lands at the home and says so."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        sock = home.dir / "agent.sock"
        async with LocalClient(sock=sock) as person:
            lead = await person.call(
                "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"], unattended=True
            )
            await person.call("set_grants", id=lead["id"], add=["control"])
            await person.call("set_controllers", id=address, add=[lead["id"]])
            lead_there = f"{lead['id']}@kmaster"  # the lead, as the node addresses it
            async with LocalClient(caller=w["id"]) as as_w, LocalClient(sock=sock, caller=lead["id"]) as as_lead:
                # up the graph: the member mails its controller, forwarded, gated and landed at the home
                got = await as_w.call("msg", to=[lead_there], text="claimed TD-1", kind="note")
                assert got["delivered"] == [lead_there] and got["entry"]["from"] == w["id"]  # in the node's form
                held = await person.call("inbox", id=lead["id"])
                assert held["entries"][-1]["from"] == address and held["entries"][-1]["text"] == "claimed TD-1"
                # a wait from the node blocks at the home and returns when the lead's reply lands
                waiting = asyncio.ensure_future(as_w.call("wait", timeout=20, scope="all"))
                await asyncio.sleep(0.5)
                reply = await as_lead.call(
                    "msg", to=[address], text="go ahead", kind="reply", reply_to=held["entries"][-1]["id"]
                )
                assert reply["delivered"] == [address] and reply["unreachable"] == []
                woke = await asyncio.wait_for(waiting, timeout=15)
                assert woke["wake"] and woke["wake"]["cause"] == "mail"
                assert woke["mail"][0]["from"] == lead_there and woke["mail"][0]["from_role"] == "controller"
                # the unread line rides every reply the home answers for the node's session, until
                # it reads — and since 4b.2 a read the node serves alone too, from the count the
                # home pushes with the record's intent (the inbox itself never leaves the home)
                from sessionorc import client as clientmod

                await as_w.call("msg", to=[lead_there], text="one more", kind="note")
                assert clientmod.last_mail == {"unread": 1, "wake_budget_spent": False}
                await as_w.call("list")
                assert clientmod.last_mail == {"unread": 1, "wake_budget_spent": False}
                assert not node.sessions[w["id"]].inbox  # a hint, never the mailbox
                mine = await as_w.call("inbox")
                assert mine["id"] == w["id"] and mine["entries"][-1]["from"] == lead_there
                assert mine["entries"][-1]["read_at"] and (await person.call("get", id=address))["unread"] == 0
                assert await wait_for(lambda: node._mail_hints[w["id"]][0] == 0, timeout=5.0, step=0.05)
                await as_w.call("list")
                assert clientmod.last_mail is None  # read: the push said so
                # a node session acting on a home session: gated at the home over one graph, both halves
                with pytest.raises(AgentError, match="needs the control grant"):
                    await as_w.call("send", id=lead_there, text="echo NO")
                await person.call("set_grants", id=address, add=["control"])
                with pytest.raises(AgentError, match="not in its controllers"):
                    await as_w.call("send", id=lead_there, text="echo NO")
                await person.call("set_controllers", id=lead["id"], add=[address])
                await as_w.call("send", id=lead_there, text="echo FROM-NODE")
                assert (await person.call("get", id=lead["id"]))["sends"][-1]["from"] == address
                # a person at the node reaches the org's person inbox, and mails as a person
                async with LocalClient() as at_node:
                    assert (await at_node.call("inbox"))["id"] == "person"
                    got = await at_node.call("msg", to=[lead_there], text="from the node's terminal")
                    assert got["entry"]["from"] == "person"
                # the lid closes: mail to the node lands at the home and says so; read on return
                lid = shut_the_lid(node, monkeypatch)
                await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
                got = await as_lead.call("msg", to=[address], text="while you were away")
                assert got["unreachable"] == [address] and got["delivered"] == [address]
                assert (await person.call("get", id=address))["unread"] == 1
                with pytest.raises(AgentError, match="unreachable"):
                    await as_w.call("inbox")  # refused at the node, not queued
                lid.set()
                await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
                assert await wait_for(node.home_reachable, timeout=15.0, step=0.05)
                # a held read stamps nothing; its `inbox_ack`, forwarded like the read, stamps (§4.10, TD-2595)
                mine = await as_w.call("inbox", unread=True, hold=True)
                assert [e["text"] for e in mine["entries"]] == ["while you were away"]
                assert (await person.call("get", id=address))["unread"] == 1
                acked = await as_w.call("inbox_ack", ids=[e["id"] for e in mine["entries"]])
                assert acked["acked"] == [mine["entries"][0]["id"]] and acked["unread"] == 0
                assert (await person.call("get", id=address))["unread"] == 0
            await person.call("kill", id=lead["id"])


async def test_a_persons_forwarded_act_reaches_only_the_nodes_own_records(home, hookstub, tmp_path, monkeypatch):
    """Security read of PR #217: a person at a node runs `ao` against `<home session>@kmaster`; the
    home rewrote that to its own bare id and the person gate passed it — controllers and grants of
    any session in the org, from any laptop. §4.4a: a person's request arriving over a link may act
    only on that node's records. Reads stay the org's, and a person may still message anyone."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as _node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        await until(home, f"{w['id']}@laptop", lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as at_home:
            lead = await at_home.call("create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash"])
        async with LocalClient() as person_at_laptop:
            for rpc, extra in (
                ("set_controllers", {"add": ["ao-anyone"]}),
                ("set_grants", {"add": ["control"]}),
                ("set_mode", {"unattended": True}),
                ("inbox_delete", {"msg": "m-none"}),
            ):
                with pytest.raises(AgentError, match=f"a person at laptop may {rpc} only laptop's sessions"):
                    await person_at_laptop.call(rpc, id=f"{lead['id']}@kmaster", **extra)
            # a person's acts on panes never leave the node: a foreign id is simply no session here —
            # and nor do its reads of a pane (4b.1 routes those from the home only)
            with pytest.raises(AgentError, match="no session"):
                await person_at_laptop.call("kill", id=f"{lead['id']}@kmaster")
            for read in ("tail", "explain"):
                with pytest.raises(AgentError, match="no session"):
                    await person_at_laptop.call(read, id=f"{lead['id']}@kmaster")
            # the two reads the same rule covers: a home lead's mail bodies, and a `wait` over the org
            with pytest.raises(AgentError, match="a person at laptop may inbox only laptop's sessions"):
                await person_at_laptop.call("inbox", id=f"{lead['id']}@kmaster")
            seen = await person_at_laptop.call("wait", timeout=0.5, scope="all")
            assert all(v.get("host") == "laptop" for v in seen.get("changed") or [])
            # the person inbox names no session, and stays the person's from anywhere (review of #219)
            async with LocalClient(caller=w["id"]) as as_w:
                sent = await as_w.call("msg", to=["person"], text="for you")
            theirs = await person_at_laptop.call("inbox")
            assert sent["entry"]["id"] in [e["id"] for e in theirs["entries"]]
            gone = await person_at_laptop.call("inbox_delete", msg=sent["entry"]["id"])
            assert gone["deleted"] == sent["entry"]["id"]
            with pytest.raises(AgentError, match="acts on its own sessions only"):  # refused at the node itself
                await person_at_laptop.call("create", name="x", dir=str(tmp_path), adapter="agentshell", host="kmaster")
            # nor may a person at the node read the home's files through it (4b.3: `host_files`)
            with pytest.raises(AgentError, match="is a node of kmaster"):
                await person_at_laptop.call("host_files", host="kmaster", dir=str(tmp_path), paths=["x"])
            # the node's own record: the same edit, forwarded and served
            got = await person_at_laptop.call("set_controllers", id=w["id"], add=[f"{lead['id']}@kmaster"])
            assert got["controllers"] == [f"{lead['id']}@kmaster"]
            # …and a person may still message anyone (a read of a home record is not served here at all:
            # a node's replica holds its own host's records only)
            assert (await person_at_laptop.call("msg", to=[f"{lead['id']}@kmaster"], text="hi"))["delivered"]
        async with LocalClient(sock=home.dir / "agent.sock") as at_home:
            assert (await at_home.call("get", id=lead["id"]))["controllers"] == []  # untouched
            await at_home.call("kill", id=lead["id"])


# -- the home's intent reaches the node's replica, and the node's own arrivals reach the home (4b.2) ------


def intent_frame_keys() -> list[str]:
    """The keys of one record in design §4.4a *The home's intent, pushed*'s frame, `<fields>` among them."""
    import re

    import design_doc

    m = re.search(r"`\{records: \[\{([^}]*)\}\]\}`", design_doc.section("4.4a"))
    assert m, "4.4a gives the intent frame"
    return [k.strip() for k in m.group(1).split(",")]


def test_the_design_leaves_out_of_the_intent_exactly_what_intent_fields_leaves_out():
    """TD-2960: *The home's intent, pushed* names each home-owned field the push never sends, and those are
    every field of `HOME_OWNED - INTENT_FIELDS` is named there."""
    import re

    import design_doc

    from sessionorc.agent_common import HOME_OWNED, INTENT_FIELDS

    text = design_doc.section("4.4a")
    start = text.index("**The home's intent, pushed.**")
    para = text[start : text.index("\n- **", start)]
    named = set(re.findall(r"`([a-z_]+)`", para))
    left_out = HOME_OWNED - INTENT_FIELDS
    assert left_out <= named, sorted(left_out - named)


async def test_the_home_pushes_each_record_its_intent_and_its_unread_count_and_never_its_mail(agent):
    """`intent` (§4.4a "The home pushes each node its records' policy fields", step 4b.2): once
    after the snapshot, then only what changed; the home-owned policy fields in the node's own
    address form, the unread count beside them — and never an inbox, outbox, thread, wake or
    message body."""
    from sessionorc.agent import INTENT_FIELDS
    from sessionorc.models import MailEntry

    agent._take_records(
        "laptop", [record(controllers=[f"ao-lead@{agent.host}", "ao-x-sib"], run_until=None)], whole=True
    )
    held = agent.remote["laptop"]["ao-x-w"]
    held.inbox = [
        MailEntry(
            id="m-1", from_="person", to=["ao-x-w@laptop"], at="2026-09-18T10:00:00Z", kind="note", text="SECRET"
        ),
        # an open ask addressed to it, and one to *this* host's session of the same id (§4.9b: whole addresses)
        MailEntry(id="m-2", from_="person", to=["ao-x-w@laptop"], at="2026-09-18T10:00:00Z", kind="ask", text="?"),
        MailEntry(id="m-3", from_="person", to=["ao-x-w"], at="2026-09-18T10:00:00Z", kind="ask", text="?"),
    ]
    agent._link_muxes["laptop"] = mux = FakeMux()
    agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
    await agent._push_changes()
    assert mux.sent == []  # nothing before the link's snapshot
    agent._intent_sent["laptop"] = {}  # what `snapshot` does
    agent._mark_links_whole("laptop")  # and its first intent builds them all (TD-2603)
    await agent._push_changes()
    ((method, params),) = mux.sent
    (item,) = params["records"]
    assert method == "intent" and item["id"] == "ao-x-w" and item["host"] == "laptop" and item["unread"] == 3
    assert item["asks_waiting"] == 1  # the seat's count rides with the hints (TD-075 step 4)
    assert item["controllers"] == [f"ao-lead@{agent.host}", "ao-x-sib"]  # the node's form, as stored
    assert set(item) <= INTENT_FIELDS | {"id", "host", "unread", "wake_budget_spent", "owed", "asks_waiting"}
    # …and the frame the design gives is the one built (TD-2960): every key beside the fields, by name
    assert set(item) - INTENT_FIELDS == set(intent_frame_keys()) - {"<fields>"}
    for never in ("inbox", "outbox", "threads", "wakes", "mail_decided", "sends", "state", "tail"):
        assert never not in item
    assert "SECRET" not in str(mux.sent)
    await agent._push_changes()
    assert len(mux.sent) == 1  # unchanged: nothing more
    held.run_until, held.inbox = "2026-09-18T12:00:00Z", []
    agent._save(held)  # the save marks it for the intent (TD-2603)
    await agent._push_changes()
    assert mux.sent[1][1]["records"][0]["run_until"] == "2026-09-18T12:00:00Z"
    assert mux.sent[1][1]["records"][0]["unread"] == 0
    del agent._link_muxes["laptop"]


async def test_a_node_takes_the_homes_intent_by_owner_and_keeps_the_count_as_a_hint(agent):
    from sessionorc.models import Session

    agent.mode, agent.home = "node", "kmaster"
    s = Session(id="ao-x-w", name="w", kind="interactive", adapter="claude-code", dir="/tmp/x", host=agent.host)
    s.unattended, s.run_until, s.wrapup_sent_at, s.state = True, "2026-09-18T10:00:00Z", "2026-09-18T10:00:01Z", "idle"
    agent.sessions[s.id] = s
    try:
        await agent._from_home(
            "intent",
            {
                "records": [
                    {
                        "id": s.id, "host": agent.host, "team": "grind", "run_until": "2026-09-18T11:00:00Z",
                        "controllers": ["ao-lead@kmaster"], "unread": 3, "wake_budget_spent": True,
                        "owed": ["m-9"],  # the outcome debt rides with the hint (§4.10 *Outcomes*)
                        "asks_waiting": 2,  # and the seat's count, which the node's own view shows (§4.9b)
                        "inbox": [{"id": "m-1", "from": "person", "text": "SECRET"}], "state": "exited",
                    },
                    {"id": s.id, "host": "desk", "team": "not-mine"},
                ]
            },
        )  # fmt: skip
        assert (s.team, s.controllers, s.run_until) == ("grind", ["ao-lead@kmaster"], "2026-09-18T11:00:00Z")
        assert s.wrapup_sent_at is None  # a new stop time is a new run, as `set_stop` has it
        assert s.state == "idle" and s.inbox == []  # nothing the node owns, and never the mailbox
        assert agent._mail_hints[s.id] == (3, True, ["m-9"])
        assert agent._view(s)["asks_waiting"] == 2 and s.asks_waiting() == 0  # no inbox here to count
        async with LocalClient(caller=s.id) as c:
            from sessionorc import client as clientmod

            await c.call("list")  # a read this node serves alone carries the line
            assert clientmod.last_mail == {"unread": 3, "wake_budget_spent": True, "owed": ["m-9"]}
    finally:
        agent.sessions.pop(s.id)


async def test_a_nodes_derived_reports_go_to_the_home_while_linked_and_are_not_derived_while_it_is_not(
    agent, monkeypatch
):
    """`_derive_reports` on a node (step 4b.2): what it derives is sent as `derived` and the replica
    is not written — the push brings the home's copy back; with the link down nothing is derived."""
    from datetime import UTC, datetime

    from sessionorc import reports
    from sessionorc.models import ProgressEntry, Session

    agent.mode, agent.home = "node", "kmaster"
    s = Session(id="ao-x-w", name="w", kind="interactive", adapter="claude-code", dir="/tmp", host=agent.host)
    s.git = {"branch": "td9-x"}
    agent.sessions[s.id] = s
    monkeypatch.setattr(reports, "holds_directory", lambda _s: {s.id})
    monkeypatch.setattr(
        reports,
        "derive",
        lambda *a: ([ProgressEntry(ref="TD-009", source="derived", branch="td9-x")], [], ["TD-008"]),
    )
    try:
        agent._home_mux, agent.home_link = FakeMux(), {"up": False, "since": "t", "why": "the lid closed"}
        await agent._derive_reports_inner(datetime.now(UTC))
        assert agent._home_mux.sent == [] and s.id not in agent._derived_at  # nothing derived offline
        agent.home_link = {"up": True, "since": "t", "why": "linked"}
        await agent._derive_reports_inner(datetime.now(UTC))
        ((method, params),) = agent._home_mux.sent
        assert method == "derived" and params["id"] == s.id and params["retire"] == ["TD-008"]
        assert params["progress"][0]["ref"] == "TD-009" and params["progress"][0]["source"] == "derived"
        assert params["progress"][0]["branch"] == "td9-x" and s.progress == []  # the replica is not written
    finally:
        agent.sessions.pop(s.id)
        agent._home_mux = None


async def test_the_home_takes_a_nodes_derived_reports_for_that_nodes_records_only(agent):
    from sessionorc.models import ProgressEntry

    agent._take_records(
        "laptop",
        [record(progress=[ProgressEntry(ref="TD-008", source="derived", branch="td8-gone").to_dict()])],
        whole=True,
    )
    got = await agent._take_derived(
        "laptop",
        {
            "id": "ao-x-w",
            "progress": [{"ref": "TD-009", "status": "claimed", "source": "derived", "branch": "td9-x"}],
            "findings": [{"ref": "TD-010", "source": "derived"}],
            "retire": ["TD-008"],
        },
    )
    held = agent.remote["laptop"]["ao-x-w"]
    assert got == {"changed": True} and [e.ref for e in held.progress] == ["TD-009"]
    assert held.progress[0].branch == "td9-x" and [f.ref for f in held.findings] == ["TD-010"]
    with pytest.raises(link.LinkError, match="never declared"):
        await agent._take_derived("laptop", {"id": "ao-x-w", "progress": [{"ref": "TD-11", "source": "declared"}]})
    with pytest.raises(link.LinkError, match="no such record"):
        await agent._take_derived("desk", {"id": "ao-x-w", "progress": []})  # another link's host


async def test_a_closed_home_record_is_superseded_by_the_nodes_new_session_of_the_same_id(agent):
    """§4.4a, §9 invariant 12: a report of an id the home holds closed, and that disagrees on
    identity, is a new session — it replaces the closed record in place. A live record that
    disagrees stays refused, and logged."""
    agent._take_records("laptop", [record(state="closed", dir="/tmp/old", team="old")], whole=True)
    agent._take_records("laptop", [record(dir="/tmp/new", controllers=["ao-x-lead"], team="new")], whole=False)
    held = agent.remote["laptop"]["ao-x-w"]
    assert (held.dir, held.state, held.team, held.controllers) == ("/tmp/new", "working", "new", ["ao-x-lead"])
    agent._take_records("laptop", [record(dir="/tmp/third")], whole=False)  # the new one is live: refused
    assert agent.remote["laptop"]["ao-x-w"].dir == "/tmp/new"


async def test_a_fresh_start_on_a_node_is_a_new_record_at_the_home_and_keep_mail_keeps_the_mail(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-057, found 2026-09-21: a name taken again on a node replaces the record **in place**, and
    the home used to merge that report into the old record by owner — so the new session came up
    with the old run's home-owned fields (its stop time, its `out_of_work`) and its mail, and
    `--keep-mail` moved an empty mailbox on the node. The node's record now says what it
    `supersedes`, and the home does it to its own copies: a fresh start is a new record, and
    `--keep-mail` brings the old run's mail with it."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        seat = dict(name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True, host="laptop")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            v = await person.call("create", **seat)
            address = v["id"]
            from datetime import UTC, datetime, timedelta

            later = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            await person.call("set_stop", id=address, run_until=later)
            await person.call("msg", to=[address], text="the question that caused the fill", kind="note")
            await person.call("kill", id=address)
            await until(home, address, lambda r: r is not None and r["state"] == "exited")
            # a fresh start: the old run's stop time and mail went with the old record
            fresh = await person.call("create", **seat)
            assert fresh["id"] == address and fresh["run_until"] is None
            assert (await person.call("get", id=address))["unread"] == 0
            await person.call("msg", to=[address], text="for the seat", kind="note")
            await person.call("kill", id=address)
            await until(home, address, lambda r: r is not None and r["state"] == "exited")
            # `--keep-mail`: the new session holds the mail the old one was sent, at the home
            kept = await person.call("create", keep_mail=True, **seat)
            assert kept["id"] == address and kept["unread"] == 1
            assert [e["text"] for e in (await person.call("inbox", id=address))["entries"]] == ["for the seat"]
            held = await at_home(home, address)
            assert held["supersedes"][0]["id"] == address.removesuffix("@laptop") and held["supersedes"][0]["mail"]
            await person.call("kill", id=address)


async def test_a_supervised_create_on_a_node_leaves_its_launch_record_at_the_home(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-103 slice (1), design §6: the restarts run at the home, so the launch record of a node's
    supervised session is written by the home under the record's address — never by the node —
    and goes when the home forgets the record."""
    import json

    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        launch = home.dir / "launch"  # the home's, whatever this process's SHIFTLEAD_HOME now says
        seat = dict(name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True, host="laptop")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            address = (await person.call("create", supervised=True, prompt="brief", **seat))["id"]
            assert address.endswith("@laptop")
            rec = json.loads((launch / f"{address}.json").read_text())
            assert rec["id"] == address and rec["prompt"] == "brief" and rec["supervised"] is True
            assert rec["name"] == "w" and "worktree" not in rec  # as the node made it
            from sessionorc import paths

            assert paths.launch_dir() != launch  # this process's SHIFTLEAD_HOME is the node's now
            assert not (paths.launch_dir() / f"{address.removesuffix('@laptop')}.json").exists()  # the node wrote none
            assert (await at_home(home, address))["supervised"] is True
            await person.call("kill", id=address)
            await until(home, address, lambda r: r is not None and r["state"] == "exited")
            await person.call("remove", id=address)
            assert not (launch / f"{address}.json").exists()
            # an unnamed create is named by the node: the record keeps that name, not the empty one sent
            (tmp_path / "x").mkdir()
            auto = await person.call("create", supervised=True, **{**seat, "name": "", "dir": str(tmp_path / "x")})
            named = json.loads((launch / f"{auto['id']}.json").read_text())["name"]
            assert named and named == auto["name"]
            await person.call("kill", id=auto["id"])


async def test_the_home_restarts_a_nodes_member_that_keeps_crashing_until_the_ceiling(home, tmp_path, monkeypatch):
    """TD-103 slice (2), design §6 *Keeping a team running* rule 1, end to end: the restarts run at
    the home, replay the launch record the home holds, execute on the node, and carry the count
    onto each new record — so a member whose tool exits on its own every time is restarted three
    times and then left, marked, for a person."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        crashing = dict(
            name="w",
            dir=str(tmp_path),
            adapter="shell",
            argv=["bash", "--norc", "--noprofile", "-c", "sleep 0.3; exit 3"],
            unattended=True,
            supervised=True,
            host="laptop",
        )
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            address = (await person.call("create", **crashing))["id"]
            v = await until(home, address, lambda r: r is not None and r.get("restart_ceiling"), timeout=40.0)
            assert v["state"] == "exited" and v["restart_ceiling"]["count"] == 3
            assert [r["why"] for r in v["restarts"]] == ["crash"] * 3
            assert not any(r.get("error") for r in v["restarts"])
            await person.call("remove", id=address)


async def test_a_suspension_outlives_a_supersession_on_a_node_and_a_persons_create_at_the_home_lifts_it(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-057, the anchor's read of PR #371: taking a node's new session whole must not take the
    home's `suspended` with it — the mark is the home's (§4.8a, §9 invariant 15), and a node's
    report is not one of the two roads that lift it. Suspended while the link is down (marked, the
    kill cannot cross), the name taken again on the node, which never heard; the link returns and
    the home's record is the new session, still suspended. A person's own create through the home
    lifts it, as a person's create does on one host."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        lid = shut_the_lid(node, monkeypatch)
        await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            with pytest.raises(AgentError, match="is marked suspended"):
                await person.call("suspend", id=address, why="claimed another session's id")
        async with LocalClient() as at_node:  # the node never heard: the name is taken again there
            await at_node.call("kill", id=w["id"])
            again = await at_node.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        assert again["id"] == w["id"] and again["supersedes"][0]["id"] == w["id"] and not again["suspended"]
        lid.set()
        await until(home, address, lambda v: v and v["state"] != "unreachable" and v["created"] == again["created"])
        assert (await at_home(home, address))["suspended"]["why"] == "claimed another session's id"
        assert await wait_for(lambda: bool(node.sessions[w["id"]].suspended), timeout=10.0, step=0.1)  # pushed
        # a person's own create through the home is a road that lifts it
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("kill", id=address)
            await until(home, address, lambda v: v and v["state"] in ("exited", "closed"))
            fresh = await person.call(
                "create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True, host="laptop"
            )
            assert fresh["id"] == address and not fresh["suspended"]
            assert not (await at_home(home, address))["suspended"]
            await person.call("kill", id=address)


async def test_a_suspension_reaches_a_name_retaken_on_a_node_after_the_link_returned(
    home, hookstub, tmp_path, monkeypatch
):
    """TD-326: the order the 3.12 runner found. The link returns *between* the node's kill and its
    create, so the home's intent push carries `suspended` to the old record first; the create then
    replaces that record in place under the same id, without the mark, and the home re-marks it
    from the supersession — and must push it again, though what it pushes for that id reads the
    same as what it last told the node about the record the create replaced."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        lid = shut_the_lid(node, monkeypatch)
        await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            with pytest.raises(AgentError, match="is marked suspended"):
                await person.call("suspend", id=address, why="claimed another session's id")
        async with LocalClient() as at_node:
            await at_node.call("kill", id=w["id"])
            lid.set()
            # the link is back and the old record has the home's mark before the name is retaken
            await until(home, address, lambda v: v and v["state"] in ("exited", "closed"))
            assert await wait_for(lambda: bool(node.sessions[w["id"]].suspended), timeout=10.0, step=0.1)
            again = await at_node.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        assert again["id"] == w["id"] and again["supersedes"][0]["id"] == w["id"] and not again["suspended"]
        await until(home, address, lambda v: v and v["state"] != "unreachable" and v["created"] == again["created"])
        assert (await at_home(home, address))["suspended"]["why"] == "claimed another session's id"
        assert await wait_for(lambda: bool(node.sessions[w["id"]].suspended), timeout=10.0, step=0.1)  # pushed
        async with LocalClient() as at_node:
            await at_node.call("kill", id=w["id"])


async def test_a_resume_on_a_node_moves_the_homes_mail_and_forwards_what_is_still_addressed_to_it(agent):
    """TD-057: a resume on a node under another name closes the old record there and moves its
    (empty) mailbox; the successor's `supersedes` has the home move its own copy's mail and record
    `superseded_by`, as the graph addresses the successor. The second report of the same
    supersession is an ordinary report: nothing is moved or replaced again."""
    from sessionorc.models import MailEntry

    old = record("ao-x-w", state="exited", created="2026-09-20T00:00:00Z", out_of_work={"at": "t", "why": "old run"})
    agent._take_records("laptop", [old], whole=True)
    held = agent.remote["laptop"]["ao-x-w"]
    held.inbox.append(
        MailEntry(id="m-1", from_="person", to=["ao-x-w@laptop"], at="2026-09-20T01:00:00Z", kind="note", text="hi")
    )
    new = record("ao-x-w2", name="w2", created="2026-09-21T00:00:00Z",
                 supersedes=[{"id": "ao-x-w", "mail": True, "at": "2026-09-21T00:00:00Z"}])  # fmt: skip
    agent._take_records("laptop", [new], whole=False)
    succ = agent.remote["laptop"]["ao-x-w2"]
    assert [e.id for e in succ.inbox] == ["m-1"] and succ.inbox[0].to == ["ao-x-w2@laptop"]
    assert held.inbox == [] and held.superseded_by == "ao-x-w2@laptop"
    succ.doing = {"at": "t", "text": "set at the home since"}
    agent._take_records("laptop", [{**new, "state": "idle"}], whole=False)
    assert agent.remote["laptop"]["ao-x-w2"] is succ and succ.state == "idle" and succ.doing  # applied, not replaced

    # replaced in place without `mail`: a new record, and the old run's home-owned fields stay behind
    again = record("ao-x-w2", name="w2", created="2026-09-22T00:00:00Z",
                   supersedes=[{"id": "ao-x-w2", "mail": False, "at": "2026-09-22T00:00:00Z"}])  # fmt: skip
    agent._take_records("laptop", [again], whole=False)
    third = agent.remote["laptop"]["ao-x-w2"]
    assert third is not succ and third.inbox == [] and third.doing is None and third.created == "2026-09-22T00:00:00Z"


async def test_the_replica_is_repaired_from_the_home_on_every_new_link(home, hookstub, tmp_path, monkeypatch):
    """The push after a snapshot (step 4b.2): a replica that drifted from the home — a home restored
    from an old store, an act whose second half failed — takes the home's copy when the link is
    next made, without anyone editing anything."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        rec = node.sessions[w["id"]]
        rec.team, rec.unattended = "drifted", False
        node.store.save(rec)
        node._home_mux.close("a blip")
        assert await wait_for(lambda: rec.team == "" and rec.unattended is True, timeout=15.0, step=0.05)
        assert (await at_home(home, address))["team"] == ""  # the home's copy never took the drift


async def test_stopping_policies_run_on_the_node_with_the_link_down_and_both_owners_stand_after(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.4a "Policies that stop run on the node … offline included", and the example under *Each
    field has one owner*: with the link down the node wraps its worker up at `run_until` and kills
    it after the grace; on reconnect the node's `exited` and `wrapup_sent_at` stand at the home
    beside the home's `run_until`."""
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr("sessionorc.agent_common.WRAPUP_GRACE", timedelta(seconds=1))
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        at = (datetime.now(UTC) + timedelta(seconds=3)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        async with LocalClient() as c:
            w = await c.call(
                "create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True, run_until=at,
                wrapup_prompt="wrap up now",
            )  # fmt: skip
        address = f"{w['id']}@laptop"
        v = await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        assert v["run_until"] == at
        home.write_hosts([])  # the lid closes, and stays closed
        node._home_mux.close("the lid closed")
        await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
        rec = node.sessions[w["id"]]
        assert await wait_for(lambda: rec.state == "exited" and rec.wrapup_sent_at, timeout=20.0, step=0.1)
        home.write_hosts(["laptop"])  # the lid opens
        v = await until(home, address, lambda v: v is not None and v["state"] == "exited", timeout=20.0)
        assert v["wrapup_sent_at"] == rec.wrapup_sent_at and v["run_until"] == at


async def test_a_persons_offline_create_is_adopted_with_its_controllers_when_the_link_returns(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.4a "When a host cannot reach home": a person at that host creates a session with
    `controllers`; it is reported and adopted when the link returns, and the home's card carries
    them addressed as the home reads them."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            lead = await person.call(
                "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"]
            )
        home.write_hosts([])
        node._home_mux.close("the lid closed")
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05)
        async with LocalClient() as at_node:
            w = await at_node.call(
                "create", name="w", dir=str(tmp_path), adapter=hookstub.name, controllers=[f"{lead['id']}@kmaster"]
            )
        assert node.sessions[w["id"]].controllers == [f"{lead['id']}@kmaster"]
        home.write_hosts(["laptop"])
        v = await until(home, f"{w['id']}@laptop", lambda v: v is not None and v["state"] != "unreachable")
        assert v["controllers"] == [lead["id"]] and v["host"] == "laptop"
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("kill", id=lead["id"])


# -- a team on a machine node, the nightly tarball (step 4b.3) ---------------------------------------------


def test_a_checkouts_files_are_read_inside_it_and_nothing_else(tmp_path):
    """`read_checkout`: a file read across a trust boundary refuses rather than guesses — a path
    that climbs out, an absolute one, a symlink pointing out, a directory, an oversized file, too
    many paths — and a file that is simply not there is None."""
    from sessionorc.agent import FILE_CAP, FILES_MAX, read_checkout

    repo, outside = tmp_path / "repo", tmp_path / "secret"
    (repo / "docs").mkdir(parents=True)
    (repo / ".git").mkdir()
    outside.write_text("the key")
    (repo / ".shiftlead.yml").write_text("roles: {}\n")
    (repo / "docs" / "brief.md").write_text("a brief")
    (repo / "docs" / "inside.md").symlink_to(repo / "docs" / "brief.md")
    (repo / "docs" / "out.md").symlink_to(outside)
    (repo / "big.md").write_text("x" * (FILE_CAP + 1))
    got = read_checkout(str(repo), [".shiftlead.yml", "docs/brief.md", "docs/inside.md", "missing.md"])
    assert got["files"] == {
        ".shiftlead.yml": "roles: {}\n", "docs/brief.md": "a brief", "docs/inside.md": "a brief", "missing.md": None,
    }  # fmt: skip
    for bad, why in (
        ("../secret", "outside the checkout"),
        ("docs/out.md", "outside the checkout"),
        (str(outside), "relative to the checkout"),
        ("docs", "not a regular file"),
        ("big.md", "over"),
        ("", "relative to the checkout"),
    ):
        with pytest.raises(ValueError, match=why):
            read_checkout(str(repo), [bad])
    with pytest.raises(ValueError, match=f"at most {FILES_MAX}"):
        read_checkout(str(repo), ["a"] * (FILES_MAX + 1))
    with pytest.raises(ValueError, match="does not exist here"):
        read_checkout(str(tmp_path / "nope"), [".shiftlead.yml"])
    (tmp_path / ".ssh").mkdir()
    with pytest.raises(ValueError, match="is not a git checkout"):  # a directory that is not a repo is not read
        read_checkout(str(tmp_path / ".ssh"), ["id_ed25519"])
    os.mkfifo(repo / "pipe")
    with pytest.raises(ValueError, match="not a regular file"):  # and never blocks on one
        read_checkout(str(repo), ["pipe"])


async def test_host_repos_reads_a_hosts_registry_here_or_through_its_node(agent, tmp_path, monkeypatch):
    """§4.9 *Where a repo's team lands* (TD-229 slice 3): this host's registry read here, a node's
    through its `repos` link method, an unreachable node refused in words."""
    import dataclasses

    from sessionorc import hosts

    reg = tmp_path / "repos.txt"
    reg.write_text("# mine\n/w/a\n/w/b\n/w/a\n")
    real = hosts.local_host
    monkeypatch.setattr(hosts, "local_host", lambda: dataclasses.replace(real(), repos_registry=reg))

    class Repos(FakeMux):
        async def request(self, method, timeout=None, **params):
            self.sent.append((method, params))
            return {"repos": ["/srv/samscrape"]}

    async with LocalClient() as person:
        assert await person.call("host_repos", host=agent.host) == {"host": agent.host, "repos": ["/w/a", "/w/b"]}
        agent._take_records("laptop", [record()], whole=True)
        with pytest.raises(AgentError, match="runs on laptop: unreachable"):
            await person.call("host_repos", host="laptop")
        agent._link_muxes["laptop"] = mux = Repos()
        agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
        assert await person.call("host_repos", host="laptop") == {"host": "laptop", "repos": ["/srv/samscrape"]}
        assert mux.sent == [("repos", {})]

        class Odd(FakeMux):
            async def request(self, method, timeout=None, **params):
                return {"taken": 0}

        agent._link_muxes["laptop"] = Odd()
        with pytest.raises(AgentError, match="no list of checkouts"):
            await person.call("host_repos", host="laptop")
    assert await agent._from_home("repos", {}) == {"repos": ["/w/a", "/w/b"]}, "the node's half"


async def test_host_files_is_a_persons_or_a_controllers_read_and_never_a_nodes(agent, tmp_path):
    """The home's `host_files` (step 4b.3): this host's checkout read here, another host's through its
    node's `files` link method, unreachable refused; a session needs `control`, as a team start
    does; and a call forwarded from a node — a person's or a session's — is refused whole."""

    class Files(FakeMux):
        async def request(self, method, timeout=None, **params):
            self.sent.append((method, params))
            return {"dir": params["dir"], "files": {p: f"on laptop: {p}" for p in params["paths"]}}

    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / ".shiftlead.yml").write_text("x: 1\n")
    async with LocalClient() as person:
        here = await person.call("host_files", host=agent.host, dir=str(tmp_path / "repo"), paths=[".shiftlead.yml"])
        assert here["files"] == {".shiftlead.yml": "x: 1\n"}
        with pytest.raises(AgentError, match="outside the checkout"):
            await person.call("host_files", host=agent.host, dir=str(tmp_path / "repo"), paths=["../../etc/passwd"])
        agent._take_records("laptop", [record()], whole=True)  # a host the home has heard of
        with pytest.raises(AgentError, match="runs on laptop: unreachable"):
            await person.call("host_files", host="laptop", dir="/w", paths=["a"])
        agent._link_muxes["laptop"] = mux = Files()
        agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
        got = await person.call("host_files", host="laptop", dir="/w", paths=[".shiftlead.yml"])
        assert got["files"] == {".shiftlead.yml": "on laptop: .shiftlead.yml"} and mux.sent[0][0] == "files"
        lead = await person.call(
            "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"]
        )
    async with LocalClient(caller=lead["id"]) as as_lead:
        with pytest.raises(AgentError, match="needs the control grant"):
            await as_lead.call("host_files", host="laptop", dir="/w", paths=["a"])
    async with LocalClient() as person:
        await person.call("set_grants", id=lead["id"], add=["control"])
    async with LocalClient(caller=lead["id"]) as as_lead:
        assert (await as_lead.call("host_files", host="laptop", dir="/w", paths=["a"]))["files"] == {
            "a": "on laptop: a"
        }
    for caller in (None, "ao-x-w"):
        call = {"rpc": "host_files", "params": {"host": agent.host, "dir": "/", "paths": ["etc/passwd"]}}
        resp = await agent._forwarded("laptop", {**call, "caller": caller, "token": ""})
        assert "host_files is not served to a call from laptop" in resp["error"]
    assert len(mux.sent) == 2
    del agent._link_muxes["laptop"]
    async with LocalClient() as person:
        await person.call("kill", id=lead["id"])


async def test_a_node_serves_files_from_its_own_checkout_across_the_link(home, tmp_path, monkeypatch):
    """End to end: the home's `host_files` for the node reads the checkout on the node."""
    (tmp_path / "cm" / ".git").mkdir(parents=True)
    (tmp_path / "cm" / ".shiftlead.yml").write_text("roles: {grinder: {brief: b.md}}\n")
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            got = await person.call(
                "host_files", host="laptop", dir=str(tmp_path / "cm"), paths=[".shiftlead.yml", "b.md"]
            )
            assert got["files"] == {".shiftlead.yml": "roles: {grinder: {brief: b.md}}\n", "b.md": None}
            with pytest.raises(AgentError, match="laptop: .*outside the checkout"):
                await person.call("host_files", host="laptop", dir=str(tmp_path / "cm"), paths=["../kmaster/hosts.yml"])
        async with LocalClient() as at_node:  # a node reads no other host's files, and does not forward it
            with pytest.raises(AgentError, match="is a node of kmaster"):
                await at_node.call("host_files", host="kmaster", dir="/", paths=["etc/hostname"])


def _git_repo_with_worktree(root, name="wt"):
    """A git checkout at `root` with one worktree `name` under its `.claude/worktrees/`."""
    root.mkdir(parents=True)
    run = lambda *a, cwd=root: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "first")
    run("worktree", "add", "-q", "-b", name, str(root / ".claude" / "worktrees" / name))
    return root / ".claude" / "worktrees" / name


async def test_the_new_session_forms_reads_cross_the_link_to_the_node(home, hookstub, tmp_path, monkeypatch):
    """Design §4.4a *The New session form on another host* (TD-294), end to end: the home's
    `host_occupancy` and `host_worktrees` for the node are read on the node — its records in the
    directory, its worktrees and whether anyone is in each — and `host_dir`'s `stat` names the
    checkout a directory is in."""
    wt = _git_repo_with_worktree(tmp_path / "nr")
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        async with LocalClient() as at_node:
            w = await at_node.call("create", name="w", dir=str(wt), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            occ = await person.call("host_occupancy", host="laptop", dir=str(wt))
            assert occ["host"] == "laptop" and occ["git"] is True
            assert [o.split(" ")[0] for o in occ["occupants"]] == [address]
            free = await person.call("host_occupancy", host="laptop", dir=str(tmp_path / "nr"))
            assert free["occupants"] == [] and free["git"] is True
            gone = await person.call("host_occupancy", host="laptop", dir=str(tmp_path / "nope"))
            assert gone["occupants"] == [], "a directory that is not there reads as no occupants"
            got = await person.call("host_worktrees", host="laptop", repo=str(tmp_path / "nr"))
            assert got["worktrees"] == [{"name": "wt", "path": str(wt), "occupied": True}]
            assert (await person.call("host_worktrees", host="laptop", repo=str(tmp_path / "nope")))["worktrees"] == []
            seen = await person.call("host_dir", host="laptop", dir=str(wt))
            assert seen["exists"] is True and seen["root"] == str(wt.resolve())
            outside = await person.call("host_dir", host="laptop", dir=str(tmp_path))
            assert outside["exists"] is True and outside["root"] == ""
            branch = await person.call("host_branch", host="laptop", dir=str(tmp_path / "nr"), name="wt")
            assert branch["exists"] is True, "the node's own branch, over the `branch` link method (TD-1064)"
        async with LocalClient() as at_node:  # a node answers for itself, and forwards neither to the home
            assert (await at_node.call("host_occupancy", host="laptop", dir=str(wt)))["occupants"]
            for rpc, kw in (("host_occupancy", {"dir": "/"}), ("host_worktrees", {"repo": "/"})):
                with pytest.raises(AgentError, match="is a node of kmaster"):
                    await at_node.call(rpc, host="kmaster", **kw)
            await at_node.call("kill", id=w["id"])


async def test_host_occupancy_and_worktrees_here_through_a_node_and_for_a_container(agent, tmp_path, monkeypatch):
    """TD-294's two reads: this host's answered without the link; a node's through its link
    methods, its record named in the home's form; an unreachable node and an odd answer refused in
    words; a container node's checkout read here too, one line per occupant; and neither served to
    a call forwarded from a node (`modes.HOME_ONLY`)."""
    from sessionorc import containers

    checkout = tmp_path / "repo"
    wt = _git_repo_with_worktree(checkout)
    async with LocalClient() as person:
        assert (await person.call("host_occupancy", host=agent.host, dir=str(wt)))["occupants"] == []
        here = await person.call("host_worktrees", host=agent.host, repo=str(checkout / ".claude"))
        assert here["worktrees"] == [{"name": "wt", "path": str(wt), "occupied": False}], "from a subdirectory too"
        assert (await person.call("host_occupancy", host=agent.host, dir=""))["occupants"] == []
        assert (await person.call("host_worktrees", host=agent.host, repo=""))["worktrees"] == []
        agent._take_records("laptop", [record()], whole=True)
        for rpc, kw in (("host_occupancy", {"dir": "/w"}), ("host_worktrees", {"repo": "/w"})):
            with pytest.raises(AgentError, match="runs on laptop: unreachable"):
                await person.call(rpc, host="laptop", **kw)

        class Node(FakeMux):
            async def request(self, method, timeout=None, **params):
                self.sent.append((method, params))
                if method == "occupancy":
                    return {
                        "dir": params["dir"],
                        "occupants": ["ao-x-w (working)", "vs (claude-code, outside shiftlead)"],
                    }
                return {"worktrees": [{"name": "wt", "path": str(wt), "occupied": False}, "junk"]}

        agent._link_muxes["laptop"] = mux = Node()
        agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
        occ = await person.call("host_occupancy", host="laptop", dir="/w")
        assert occ["occupants"] == ["ao-x-w@laptop (working)", "vs (claude-code, outside shiftlead)"]
        got = await person.call("host_worktrees", host="laptop", repo="/w")
        assert got["worktrees"] == [{"name": "wt", "path": str(wt), "occupied": False}]
        assert mux.sent == [("occupancy", {"dir": "/w"}), ("worktrees", {"repo": "/w"})]

        class Odd(FakeMux):
            async def request(self, method, timeout=None, **params):
                return {"taken": 0}

        agent._link_muxes["laptop"] = Odd()
        with pytest.raises(AgentError, match="no list of occupants"):
            await person.call("host_occupancy", host="laptop", dir="/w")
        with pytest.raises(AgentError, match="worktrees with no list"):
            await person.call("host_worktrees", host="laptop", repo="/w")

        # a container node: the checkout is one directory here and there, so this host's reading counts
        (paths.home() / "hosts.yml").write_text(
            f"local:\n  name: {agent.host}\nnodes:\n  cm:\n    container: {{devcontainer: {checkout}}}\n"
        )
        assert "cm" in containers.container_nodes()
        agent.links["cm"] = {"up": True, "since": "t", "why": "linked"}
        agent._take_records("cm", [record("ao-repo-w", host="cm", dir=str(wt), kind="interactive")], whole=True)

        class Container(FakeMux):
            async def request(self, method, timeout=None, **params):
                if method == "occupancy":  # the node's own copy of its record, in another state
                    return {"dir": params["dir"], "occupants": ["ao-repo-w (idle)"], "git": True}
                return {"worktrees": [{"name": "wt", "path": str(wt), "occupied": False}]}

        agent._link_muxes["cm"] = Container()
        mine = await person.call("create", name="here", dir=str(wt), adapter="shell", argv=["bash", "--norc"])
        agent.sessions[mine["id"]].adapter = "claude-code"  # an agent session, as far as the rule is concerned
        occ = await person.call("host_occupancy", host="cm", dir=str(wt))
        # the shell's own state moves from working to idle as its prompt settles, sooner or later under load (TD-1869)
        assert re.fullmatch(rf"{re.escape(mine['id'])} \((working|idle)\)", occ["occupants"][0]), occ
        assert occ["occupants"][1:] == ["ao-repo-w@cm (working)"], occ
        got = await person.call("host_worktrees", host="cm", repo=str(checkout))
        assert got["worktrees"] == [{"name": "wt", "path": str(wt), "occupied": True}]
        agent.sessions[mine["id"]].adapter = "shell"
        await person.call("kill", id=mine["id"])
    for rpc, kw in (("host_occupancy", {"dir": "/"}), ("host_worktrees", {"repo": "/"})):
        resp = await agent._forwarded("laptop", {"rpc": rpc, "params": {"host": agent.host, **kw}, "caller": None})
        assert f"{rpc} is not served to a call from laptop" in resp["error"]
    del agent._link_muxes["laptop"], agent._link_muxes["cm"]
    assert (await agent._from_home("worktrees", {"repo": str(checkout)}))["worktrees"][0]["name"] == "wt"
    assert (await agent._from_home("occupancy", {"dir": ""}))["occupants"] == [], "the node's half"
    assert (await agent._from_home("stat", {"dir": str(checkout)}))["root"] == str(checkout.resolve())


async def test_host_branch_reads_a_local_branch_where_the_checkout_is(agent, tmp_path):
    """Design §4.4a `host_branch` (TD-1064): this host's checkout read here, a node's over the
    `branch` link method — found True, not found False, not a repository None; a node without
    the method (an older install) is `exists: null`, never a refusal, while any other failure is
    refused in words; and it is not served to a call forwarded from a node (`modes.HOME_ONLY`)."""
    checkout = tmp_path / "repo"
    _git_repo_with_worktree(checkout, name="entry-1")
    async with LocalClient() as person:
        here = await person.call("host_branch", host=agent.host, dir=str(checkout), name="entry-1")
        assert here == {"host": agent.host, "dir": str(checkout), "name": "entry-1", "exists": True}
        assert (await person.call("host_branch", host=agent.host, dir=str(checkout), name="entry-2"))["exists"] is False
        assert (await person.call("host_branch", host=agent.host, dir=str(tmp_path), name="x"))["exists"] is None

        class Node(FakeMux):
            async def request(self, method, timeout=None, **params):
                self.sent.append((method, params))
                return {"exists": params["name"] == "taken"}

        agent._take_records("laptop", [record()], whole=True)
        agent._link_muxes["laptop"] = mux = Node()
        agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
        assert (await person.call("host_branch", host="laptop", dir="/w", name="taken"))["exists"] is True
        assert (await person.call("host_branch", host="laptop", dir="/w", name="free"))["exists"] is False
        assert mux.sent == [("branch", {"dir": "/w", "name": "taken"}), ("branch", {"dir": "/w", "name": "free"})]

        class Old(FakeMux):
            async def request(self, method, timeout=None, **params):
                raise link.LinkError(f"unknown link method {method!r}")

        agent._link_muxes["laptop"] = Old()
        assert (await person.call("host_branch", host="laptop", dir="/w", name="x"))["exists"] is None

        class Down(FakeMux):
            async def request(self, method, timeout=None, **params):
                raise TimeoutError("slow")

        agent._link_muxes["laptop"] = Down()
        with pytest.raises(AgentError, match="laptop did not answer"):
            await person.call("host_branch", host="laptop", dir="/w", name="x")
    resp = await agent._forwarded(
        "laptop", {"rpc": "host_branch", "params": {"host": agent.host, "dir": "/", "name": "x"}, "caller": None}
    )
    assert "host_branch is not served to a call from laptop" in resp["error"]
    del agent._link_muxes["laptop"]
    assert (await agent._from_home("branch", {"dir": str(checkout), "name": "entry-1"})) == {"exists": True}
    assert (await agent._from_home("branch", {"dir": str(checkout), "name": "nope"})) == {"exists": False}
    assert (await agent._from_home("branch", {"dir": "", "name": "x"})) == {"exists": None}


def test_the_nightly_tarball_holds_the_store_and_the_orgs_files_and_nothing_else(tmp_path, monkeypatch):
    import stat
    import tarfile

    from sessionorc.agent import BACKUP_KEEP, backup_store

    home = tmp_path / "h"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    for rel, text in {
        "sessions/ao-a.json": "{}", "remote/laptop/ao-b.json": "{}", "person_inbox.json": "[]",
        "org.yml": "teams: {}", "hosts.yml": "nodes: [laptop]", "profiles.yml": "profiles: {}",
        "nodes/cm/env": "GH_TOKEN=secret", "runs/ao-a-1.log": "output", "waits/ao-a": "{}",
    }.items():  # fmt: skip
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    made = backup_store("2026-09-18")
    assert made == home / "backups" / "store-2026-09-18.tar.gz" and stat.S_IMODE(made.stat().st_mode) == 0o600
    with tarfile.open(made) as tar:
        names = set(tar.getnames())
    assert names == {
        "sessions/ao-a.json", "remote/laptop/ao-b.json", "person_inbox.json", "org.yml", "hosts.yml", "profiles.yml",
    }  # fmt: skip
    assert backup_store("2026-09-18") is None  # once a day
    for d in range(1, 10):
        backup_store(f"2026-08-{d:02d}")
    kept = sorted(p.name for p in (home / "backups").glob("store-*.tar.gz"))
    assert len(kept) == BACKUP_KEEP and kept[-1] == "store-2026-09-18.tar.gz"
    assert not list((home / "backups").glob(".*.part"))


def test_the_nightly_tarball_holds_what_the_person_wrote_at_the_home(tmp_path, monkeypatch):
    """§4.4a *When the home is lost* (TD-2865): the org's flows, roles and briefs, the roster, the switch-over's
    answers and the home's `host` record go in, each under its home-relative path; a symlink under `briefs/`, a
    node's `env` and the rest of `switch-over/` stay out."""
    import tarfile

    from sessionorc.agent import backup_store

    home = tmp_path / "h"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    for rel, text in {
        "flows/hunt/flow.yml": "stages: []", "flows/hunt/hunt.md": "hunt", "roles/hunter/role.yml": "kind: member",
        "briefs/grind.md": "---\nkind: build\n---\ngrind", "repos.txt": "/src/a\n",
        "switch-over/answers.yml": "teams: {}", "host.json": '{"teams": {"ao": {"started": {}}}}',
        "nodes/cm/env": "GH_TOKEN=secret", "switch-over/journal.json": "{}", "switch-over/before/org.yml": "a: 1",
        "outside.md": "not the home's brief",
    }.items():  # fmt: skip
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    (home / "briefs" / "linked.md").symlink_to(home / "outside.md")
    with tarfile.open(backup_store("2026-12-05")) as tar:
        names = set(tar.getnames())
    assert names == {
        "flows/hunt/flow.yml", "flows/hunt/hunt.md", "roles/hunter/role.yml", "briefs/grind.md", "repos.txt",
        "switch-over/answers.yml", "host.json",
    }  # fmt: skip


async def test_the_homes_tick_takes_the_tarball_and_a_nodes_does_not(agent):
    from datetime import datetime

    day = datetime.now().astimezone().date().isoformat()
    assert await wait_for(lambda: (paths.backups_dir() / f"store-{day}.tar.gz").exists(), timeout=10.0, step=0.05)
    agent.mode, agent._backed_up = "node", ""
    await agent.tick()
    assert agent._backed_up == ""  # a node's store is a replica: the home's tarball is the backup
    agent.mode = "home"


async def test_a_nodes_record_is_acknowledged_at_that_node(home, hookstub, tmp_path, monkeypatch):
    """§4.8a (TD-077 step 2, review of PR #251): identity alarms are **node-owned** — observed
    where the socket is — so **Acknowledge** on a node's record is routed to that node, which
    clears its own list; the home takes the cleared record from the reply, and no later report
    brings the alarms back — and the **home** writes the trail word for it (*dismissed by you*,
    the control's name since 2026-09-20; `identity_ack` keeps the wire name), because the node's
    own bookkeeping never reaches the home's trail. Without an `id` the RPC is the host's own list and never travels. A
    person at the node may clear only that node's records; a session is refused at both ends."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        acts = Acts(node, monkeypatch)
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        # the node records a forgery aimed at its own session, exactly as its dispatch would
        node._id_alarm({"channel": f"session {w['id']}", "claimed": "ao-b", "rpc": "msg"}, w["id"])
        seen = await until(home, address, lambda v: bool((v or {}).get("identity_alarms")))
        assert [a["claimed"] for a in seen["identity_alarms"]] == ["ao-b"]
        # a home tick notes the alarm row, so its ending has one to end. Waited for, never slept on (TD-2038): under
        # load no tick ran in two tick lengths, the ack ended a row never noted, and the trail had nothing. The home
        # writes `last_tick` (its tick's snapshot time) just before it notes the rows, with no await between, so a
        # `last_tick` past the second the alarm was seen is a tick that saw it.
        await home_ticked_since(home, datetime.now(UTC).replace(microsecond=0))

        async with LocalClient(sock=home.dir / "agent.sock", caller="ao-someone") as as_session:
            with pytest.raises(AgentError, match="a person's own act"):
                await as_session.call("identity_ack", id=address)
        assert node.sessions[w["id"]].identity_alarms  # refused at the node, nothing cleared

        async with LocalClient(sock=home.dir / "agent.sock") as person:
            got = await person.call("identity_ack", id=address)
            assert got["cleared"] is True and acts.taken[-1]["rpc"] == "identity_ack"
            assert acts.taken[-1]["caller"] is None and acts.taken[-1]["params"]["id"] == w["id"]
        assert node.sessions[w["id"]].identity_alarms == []  # cleared where the list lives
        # the home's replica is clear from the reply, and stays clear through the node's next report
        assert (await at_home(home, address))["identity_alarms"] == []
        await asyncio.sleep(FAST_TICK * 3)
        assert (await at_home(home, address))["identity_alarms"] == []
        # and the **home** wrote the word, keyed by the record's address: the act ran at the node,
        # so without this the row's ending would read *resolved* (TD-077 a1; review of PR #269)
        # — written by the home tick that finds the row gone, so read until it has run (TD-2038)
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            for _ in range(150):
                trail = (await person.call("inbox"))["trail"]
                if any(e["kind"] == "alarm" for e in trail):
                    break
                await asyncio.sleep(0.1)
        assert [(e["sid"], e["kind"], e["how"]) for e in trail if e["kind"] == "alarm"] == [
            (address, "alarm", "dismissed by you")
        ]

        # a person at the node clears that node's records and no other host's: a home record is
        # simply no session here, exactly as a `kill` of one is (§4.4a) — and this never travels
        async with LocalClient() as at_node:
            with pytest.raises(AgentError, match="no session ao-x-lead@kmaster"):
                await at_node.call("identity_ack", id="ao-x-lead@kmaster")
            assert (await at_node.call("identity_ack"))["id"] == "person"  # its own host's list, here
        # the person's ack and the session's refused one: both crossed, because the node is the
        # authority on its own list — and nothing else went over the link on this account
        assert [a["rpc"] for a in acts.taken].count("identity_ack") == 2


async def test_a_suspend_is_the_homes_act_wherever_it_is_asked(home, hookstub, tmp_path, monkeypatch):
    """§4.8a *An alarm's answers* → **Suspend** (TD-077 a2, review of PR #301). `suspended` is a
    **home-owned** field, so wherever the person presses it the mark has to be written at the
    home: a node that served the call itself would kill the session and write a mark the home's
    next copy wipes — a session stopped, unmarked, and free for any session to take its name
    again. So `suspend` is in `modes.HOME_EDITS`: asked at a node it is **forwarded** to the
    home, which marks its own record and routes only the `kill` back.

    Asked at the home for a node's record, the same thing happens from the other side, and only
    the `kill` crosses the link — `suspend` is in no `NODE_ACTS`, so nothing forwards it there."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        acts = Acts(node, monkeypatch)
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")

        # asked **at the home**, for the node's record: marked here, only the kill routed
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            got = await person.call("suspend", id=address, why="claimed another session's id")
        assert got["suspended"]["why"] == "claimed another session's id"
        assert [a["rpc"] for a in acts.taken] == ["kill"]  # never a `suspend` over the link
        assert (await at_home(home, address))["suspended"]
        await until(home, address, lambda v: v and v["state"] in ("exited", "closed"))
        # and the node's own copy carries the home's field, so its create gate reads the mark too
        assert await wait_for(lambda: bool(node.sessions[w["id"]].suspended), timeout=10.0, step=0.1)

        # asked **at the node**: forwarded, not served there — the mark is still the home's
        async with LocalClient() as c:
            w2 = await c.call("create", name="w2", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        addr2 = f"{w2['id']}@laptop"
        await until(home, addr2, lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient() as at_node:  # a person at the node
            back = await at_node.call("suspend", id=w2["id"])
        assert back["suspended"] and (await at_home(home, addr2))["suspended"]
        await until(home, addr2, lambda v: v and v["state"] in ("exited", "closed"))


async def test_log_td_on_a_nodes_record_clears_the_alarm_where_it_lives(home, hookstub, tmp_path, monkeypatch):
    """§4.8a *An alarm's answers* → **Log TD** on a node's record (TD-077 b, review of PR #318).
    The message, the debt and the trail are the **home's** — mail lives there — so the call is
    not a `NODE_ACT` and runs here. But `identity_alarms` are **node-owned**, so clearing the
    home's replica would clear something the node's next report puts straight back: the very
    race `identity_ack` is routed to avoid. The clearing is therefore routed, as that act, and
    the trail word is written after it, because an `identity_ack` over the link writes *dismissed
    by you* and this ending is not a dismissal."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        acts = Acts(node, monkeypatch)
        async with LocalClient() as c:
            lead = await c.call("create", name="l", dir=_own(tmp_path, "l"), adapter="agentshell", argv=["bash"])
            w = await c.call("create", name="w", dir=_own(tmp_path, "w"), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("set_controllers", id=address, add=[f"{lead['id']}@laptop"])
        await until(home, address, lambda v: bool((v or {}).get("controllers")))
        node._id_alarm({"channel": f"session {w['id']}", "claimed": "ao-b", "rpc": "msg"}, w["id"])
        await until(home, address, lambda v: bool((v or {}).get("identity_alarms")))

        async with LocalClient(sock=home.dir / "agent.sock") as person:
            got = await person.call("identity_log", id=address)
            assert got["filed"] is True and got["to"]["id"] == f"{lead['id']}@laptop"
            trail = (await person.call("inbox"))["trail"]
        # the clearing crossed the link as an `identity_ack`, so it happened where the list lives
        assert acts.taken[-1]["rpc"] == "identity_ack"
        assert node.sessions[w["id"]].identity_alarms == []
        # …and stays cleared through the node's next report, which is the whole point
        await asyncio.sleep(FAST_TICK * 3)
        assert (await at_home(home, address))["identity_alarms"] == []
        assert trail == [] or all(e["how"] != "dismissed by you" for e in trail)


async def test_log_td_says_the_nodes_mode_is_the_homes_act_at_a_node_and_sends_nothing_unreachable(
    home, hookstub, tmp_path, monkeypatch
):
    """The anchor's three findings on PR #318. (1) The report names the mode **the alarm was
    raised under**, which is the node's, never the home's under the node's name — they differed
    until 2026-09-21, and that is when the sentence matters. (2) Asked at a node, **Log TD** is
    forwarded to the home (`modes.HOME_EDITS`): the mail, the debt and the trail are the home's.
    (3) With the node unreachable it is refused **before** anything is sent: a send whose clearing
    then failed would leave the row up, and a second press would hand a second copy and debt."""
    async with LocalClient(sock=home.dir / "agent.sock") as h:
        home_mode = (await h.call("identity"))["mode"]  # the home runs in its own process
    node_mode = "observe" if home_mode != "observe" else "off"

    async def handed(person, lead_addr):
        return [e for e in (await person.call("inbox", id=lead_addr))["entries"] if e["from"] == "person"]

    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        node.identity_mode = node_mode
        async with LocalClient() as c:
            lead = await c.call("create", name="l", dir=_own(tmp_path, "l"), adapter="agentshell", argv=["bash"])
            w = await c.call("create", name="w", dir=_own(tmp_path, "w"), adapter=hookstub.name, unattended=True)
        address, lead_addr = f"{w['id']}@laptop", f"{lead['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("set_controllers", id=address, add=[lead_addr])
        await until(home, address, lambda v: bool((v or {}).get("controllers")))

        def raise_alarm(claimed):
            node._id_alarm({"channel": f"session {w['id']}", "claimed": claimed, "rpc": "msg"}, w["id"])

        # (1) asked at the home: the node's mode, from the alarm itself
        raise_alarm("ao-b")
        await until(home, address, lambda v: bool((v or {}).get("identity_alarms")))
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("identity_log", id=address)
            body = (await handed(person, lead_addr))[-1]["text"]
        assert f"raised on laptop in identity {node_mode}" in body
        assert f"identity {home_mode}" not in body
        # the alarm is on the session that **made** the request under another's name (§4.8a; TD-077)
        assert "this session made a request under another session's name" in body

        # (2) asked **at the node**: forwarded, and the mail and its debt land at the home
        raise_alarm("ao-c")
        await until(home, address, lambda v: bool((v or {}).get("identity_alarms")))
        async with LocalClient() as at_node:  # a person at the node
            got = await at_node.call("identity_log", id=w["id"])
        assert got["filed"] is True
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            assert len(await handed(person, lead_addr)) == 2
            assert got["entry"] in (await person.call("get", id=lead_addr))["mail"]["owed"]
        assert node.sessions[w["id"]].identity_alarms == []

        # (3) one more alarm, on the home's replica before the node goes away
        raise_alarm("ao-d")
        await until(home, address, lambda v: bool((v or {}).get("identity_alarms")))
    await until(home, address, lambda v: v is not None and v["state"] == "unreachable")
    async with LocalClient(sock=home.dir / "agent.sock") as person:
        with pytest.raises(AgentError, match="unreachable"):
            await person.call("identity_log", id=address)
        assert len(await handed(person, lead_addr)) == 2  # nothing sent, so nothing to press twice


async def test_the_homes_settings_reach_a_node_on_each_write_and_on_the_next_dial(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.4a *Settings, replicated* (TD-147): `settings.yml` is the home's. A write at the home reaches a
    linked node's replica, a write at the node is forwarded and comes back the same way, a reserve set
    on the home pauses the node's session on its next tick, and offline the write at the node is
    refused in the home-owned edits' words while one made at the home waits for the next dial."""
    from datetime import UTC, datetime

    from sessionorc import settings

    replica = tmp_path / "laptop" / "settings.yml"
    # a reserve is the account's (TD-1581): the default profile's, the built-in one naming claude-code, at both ends
    KEY = "claude-code:default"  # noqa: N806

    def held(path, *keys):
        v = settings.load(path)
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        return v

    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), ("first dial", node.home_link)
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("set_settings", profile="", reserves={"5h": 30})
        assert await wait_for(lambda: held(replica, "usage_gate", KEY, "5h") == 30, timeout=10.0, step=0.05), (
            "the home's write reaching the replica",
            settings.load(replica),
            node.home_link,
        )
        # the reserve the home set pauses the node's session on the node's own tick
        async with LocalClient() as c:
            w = await c.call(
                "create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True,
                pause_prompt="echo PAUSE-NOW", resume_prompt="echo RESUME-NOW",
            )  # fmt: skip
        node._usage[""] = {"windows": [{"label": "5h", "pct": 75, "resets": None}], "reason": "ok"}
        await node._enforce_usage_gate(datetime.now(UTC))
        assert (node.sessions[w["id"]].gated or {}).get("line") == 70, ("the node's tick", node.sessions[w["id"]].gated)
        # asked at the node: forwarded, written at the home, and the replica follows
        async with LocalClient() as at_node:
            await at_node.call("set_settings", teams={"ao-grind": {"reserve": 10}})
        assert held(home.dir / "settings.yml", "teams", "ao-grind", "reserve") == 10, (
            "the node's write forwarded to the home",
            settings.load(home.dir / "settings.yml"),
        )
        assert await wait_for(lambda: held(replica, "teams", "ao-grind", "reserve") == 10, timeout=10.0, step=0.05), (
            "the forwarded write coming back to the replica",
            settings.load(replica),
            node.home_link,
        )
        # offline: refused at the node in the home-owned edits' words, and the home's write waits
        home.write_hosts([])
        node._home_mux.close("the lid closed")
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05), ("the lid", node.home_link)
        async with LocalClient() as at_node:
            with pytest.raises(AgentError, match="set_settings edits what the home owns, so it waits for the link"):
                await at_node.call("set_settings", teams={"ao-grind": {"reserve": 20}})
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            await person.call("set_settings", profile="", reserves={"5h": 40})
        assert held(replica, "usage_gate", KEY, "5h") == 30, ("offline", settings.load(replica))  # the last frame stays
        home.write_hosts(["laptop"])
        assert await wait_for(lambda: held(replica, "usage_gate", KEY, "5h") == 40, timeout=20.0, step=0.1), (
            "the next dial carrying the home's write",
            settings.load(replica),
            node.home_link,
        )
        # a home file that cannot be read is not settings: nothing is sent, and the node keeps its replica
        (home.dir / "settings.yml").write_text("usage_gate: {broken\n")
        node._home_mux.close("a blip")
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05), ("the blip", node.home_link)
        assert await wait_for(node.home_reachable, timeout=20.0, step=0.1), ("the redial", node.home_link)
        await asyncio.sleep(1.0)  # the frame, had one been sent, lands just after the snapshot
        assert held(replica, "usage_gate", KEY, "5h") == 40, ("an unreadable home file sent", settings.load(replica))
        async with LocalClient() as c:
            await c.call("kill", id=w["id"])


async def test_a_nodes_metered_turns_are_ledgered_at_the_home_once_and_its_reading_follows(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.4 *Usage*, §4.4a (TD-151 slice 4): a node's metered turns go home as `spend`; the first call
    on a link reads the home's cursors, the seeding carries no turns, a turn is ledgered at the home
    once, and the node's reading is made from the sums the home answers with and its replica of the
    amounts. Offline, the node's figure adds its own turns; on the next dial they are sent, once."""
    import json
    from datetime import UTC, datetime

    from sessionorc import settings

    at = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def turn(uid, offset, inp):
        return {"at": at, "id": uid, "source": "t1", "offset": offset, "response": f"r-{uid}", "model": "m",
                "input": inp, "output": 0, "cache_read": 0, "cache_write": 0, "cost": None}  # fmt: skip

    def ledgered():
        try:
            acct = json.loads((home.dir / "spend.json").read_text())["hookstub:key"]
        except (OSError, ValueError, KeyError):
            return None
        return sum(int(r.get("input") or 0) for r in acct.get("days", {}).values())

    hookstub.billing = {"api": {"billing": "metered", "prices": {"input": 1.0}}}
    hookstub.accounts = {"api": "key"}
    hookstub.spend_turns = [turn("u0", 0, 7_000_000)]  # history: never billed
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        await park_ticks(node)
        assert await wait_for(lambda: node._snapshot_sent, timeout=10.0, step=0.05)
        # the dial's own push of the home's settings lands after the snapshot's reply: wait for it (it carries
        # td-max's stamp, which only the home writes), or it replaces the replica written below (TD-1579)
        assert await wait_for(lambda: ((settings.read() or {}).get("scale") or {}).get("migrated"), timeout=10.0)
        settings.save({"usage_gate": {"hookstub:key": {"day": "$5"}}})  # the node's replica, as the home would send it
        # and the home's own, which the next dial replicates whole (it holds td-max's stamp from its start)
        hs = home.dir / "settings.yml"
        hs.write_text(
            yaml.safe_dump({**(yaml.safe_load(hs.read_text()) or {}), "usage_gate": {"hookstub:key": {"day": "$5"}}})
        )
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, profile="api")
        await node._refresh_spend_inner()  # the read, then the seeding: cursors only
        assert ledgered() == 0 and node._spend_link["api"] == {"cursors": {"t1": 1}, "seeded": True}
        hookstub.spend_turns.append(turn("u1", 1, 1_000_000))
        await node._refresh_spend_inner()
        await node._refresh_spend_inner()  # nothing new: nothing sent, nothing counted twice
        assert ledgered() == 1_000_000
        day = node._usage["api"]["windows"][0]
        assert (day["label"], day["spent"]["cost"], day["pct"]) == ("day", 1.0, 20)
        # offline: the figure adds the node's own turn, and the home has not seen it
        home.write_hosts([])
        node._home_mux.close("the lid closed")
        assert await wait_for(lambda: not node.home_reachable(), timeout=10.0, step=0.05)
        hookstub.spend_turns.append(turn("u2", 2, 2_000_000))
        await node._refresh_spend_inner()
        assert node._usage["api"]["windows"][0]["pct"] == 60 and ledgered() == 1_000_000
        # the next dial sends it, once
        home.write_hosts(["laptop"])
        assert await wait_for(lambda: node._snapshot_sent, timeout=20.0, step=0.1)
        await node._refresh_spend_inner()
        await node._refresh_spend_inner()
        assert ledgered() == 3_000_000 and node._usage["api"]["windows"][0]["pct"] == 60
        async with LocalClient() as c:
            await c.call("kill", id=w["id"])


async def test_a_nodes_seat_turns_reach_the_homes_seat_ledger_once_under_its_record(
    home, hookstub, tmp_path, monkeypatch
):
    """§4.4 *Spend per seat* (*A node's turns*, TD-833): a node's seat pass sends its turns home as
    `seat_spend`; the first call on a link reads the home's cursors, the seeding carries only the
    cursors, and a turn is charged at the home once, to the node's record its `cwd` names under the
    worktree root the node read."""
    import json
    from datetime import UTC, datetime

    at = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    cwd = str(tmp_path)

    def turn(uid, offset):
        return {"at": at, "id": uid, "source": "t1", "offset": offset, "response": f"r-{uid}", "model": "m",
                "input": 1_000_000, "output": 0, "cache_read": 0, "cache_write": 0, "cost": None,
                "conversation": "", "cwd": cwd}  # fmt: skip

    def ledger():
        try:
            return json.loads((home.dir / "seat_spend.json").read_text())
        except (OSError, ValueError):
            return {}

    def charged(rid):
        return sum(
            m.get("turns", 0)
            for rows in ledger().get("days", {}).values()
            for m in rows.get(rid, {}).get("models", {}).values()
        )

    hookstub.billing, hookstub.accounts = {}, {}  # a subscription: read for the seat ledger alone
    hookstub.spend_turns = [turn("u0", 0)]  # history: the seeding charges none of it
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link
        node._seats_at = float("inf")  # the tick's own pass never races the passes taken here
        assert await wait_for(lambda: node._snapshot_sent, timeout=10.0, step=0.05)
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=cwd, adapter=hookstub.name, profile="sub")
        for _ in range(150):  # the home holds the node's record before its turns arrive
            async with LocalClient(sock=home.dir / "agent.sock") as h:
                if f"{w['id']}@laptop" in {v["id"] for v in await h.call("list")}:
                    break
            await asyncio.sleep(0.1)
        await park_ticks(node)
        sent: list[dict] = []
        real = node._home_mux.request

        async def spy(method, timeout=None, **params):
            if method == "seat_spend":
                sent.append(params)
            return await real(method, timeout=timeout, **params)

        monkeypatch.setattr(node._home_mux, "request", spy)
        await node._refresh_seats_inner()  # the read, then the seeding: cursors only
        assert [(p["turns"], p["cursors"]) for p in sent] == [([], {}), ([], {"t1": 1})]
        assert node._seat_link["sub"] == {"cursors": {"t1": 1}, "seeded": True}
        assert ledger()["hosts"]["laptop"]["seeded"] == ["sub"] and charged(w["id"]) == 0
        hookstub.spend_turns.append(turn("u1", 1))
        await node._refresh_seats_inner()
        await node._refresh_seats_inner()  # nothing new: nothing sent, nothing charged twice
        assert len(sent) == 3 and sent[2]["roots"] == {cwd: seats.worktree_root(cwd)}
        assert charged(w["id"]) == 1 and node._seats.get("days") in (None, {}), "the node keeps no ledger"
        async with LocalClient() as c:
            await c.call("kill", id=w["id"])


async def test_a_close_routed_to_a_node_clears_the_ticks_mark_at_the_home(agent):
    """TD-237: `closed_for` is the home's, written by the tick after its own close for a restart and
    cleared by any other. A person's Close of a node's member goes through `_route_act`, which
    clears it on the home's copy, so the tick never reads that Close as its own failed restart; and
    a node's report never writes the mark."""

    class Closes(FakeMux):
        async def request(self, method, timeout=None, **params):
            self.sent.append((method, params))
            return record(state="closed", closed_at="2026-09-29T08:00:00Z")

    agent._take_records("laptop", [record(state="idle")], whole=True)
    held = agent.remote["laptop"]["ao-x-w"]
    held.closed_for = {"why": "wanted", "closed_at": None}  # a restart the tick closed and failed to replay
    agent._take_records("laptop", [record(state="idle", closed_for=None)], whole=False)
    assert held.closed_for == {"why": "wanted", "closed_at": None}, "a node's report moves only what the node owns"
    agent._link_muxes["laptop"] = mux = Closes()
    agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
    async with LocalClient() as person:
        await person.call("close", id="ao-x-w@laptop")
    assert mux.sent[-1][0] == "act" and mux.sent[-1][1]["rpc"] == "close"
    assert agent.remote["laptop"]["ao-x-w"].closed_for is None
    # TD-265: who closed it is the home's, written on its copy as it routes the close; the tick's
    # word rides the params to the node, which writes the same
    assert agent.remote["laptop"]["ao-x-w"].closer["by"] == "person"
    await agent._route_act("close", {"id": "ao-x-w", "closer": {"by": "tick", "why": "finished"}}, None, "laptop")
    assert mux.sent[-1][1]["params"]["closer"] == {"by": "tick", "why": "finished"}
    assert (agent.remote["laptop"]["ao-x-w"].closer["by"], agent.remote["laptop"]["ao-x-w"].closer["why"]) == (
        "tick",
        "finished",
    )
    # a close the node never took writes no closer (review of PR #919)
    agent.remote["laptop"]["ao-x-w"].closer = None
    del agent._link_muxes["laptop"]
    with pytest.raises(Exception):  # noqa: B017 — the refusal's words are the link's
        await agent._route_act("close", {"id": "ao-x-w"}, None, "laptop")
    assert agent.remote["laptop"]["ao-x-w"].closer is None


async def test_a_persons_close_at_the_node_no_longer_matches_the_ticks_mark(agent):
    """TD-238: a person's Close made at the node never crosses as an act, so the home's mark is not
    cleared; but the node's close writes its own `closed_at`, and the mark names the one the tick's
    close wrote, so the record no longer reads as the tick's failed restart."""
    tick_close = "2026-09-29T08:00:00Z"
    agent._take_records("laptop", [record(state="closed", closed_at=tick_close)], whole=True)
    held = agent.remote["laptop"]["ao-x-w"]
    held.restarts = [{"at": tick_close, "why": "wanted", "error": "create failed"}]
    agent._mark_closed(held, "wanted")
    assert held.closed_for == {"why": "wanted", "closed_at": tick_close}
    assert agent._closed_by_tick(held, "wanted") and not agent._closed_by_tick(held, "brief")
    # a person closes it again at the node, in a later second: the report carries that close's stamp
    agent._take_records("laptop", [record(state="closed", closed_at="2026-09-29T08:00:07Z")], whole=False)
    assert held.closed_for == {"why": "wanted", "closed_at": tick_close}, "the mark is the home's"
    assert not agent._closed_by_tick(held, "wanted")


@pytest.mark.unit
def test_a_socket_is_born_0600_whatever_the_umask_and_the_umask_is_put_back(tmp_path):
    """TD-260: the agent's sockets are bound under their mode, so no reader ever sees another one —
    a `chmod` after the bind left the file at the umask's mode for a moment."""
    from sessionorc.agent import _bound

    old = os.umask(0o022)
    try:
        s = _bound(tmp_path / "a.sock")
        try:
            assert stat.S_IMODE((tmp_path / "a.sock").stat().st_mode) == 0o600
            assert os.umask(0o022) == 0o022, "the umask is the caller's again"
        finally:
            s.close()
        with pytest.raises(OSError):
            _bound(tmp_path / "a.sock")  # the path is taken: the refusal is the bind's own
        assert os.umask(0o022) == 0o022, "and after a bind that failed"
    finally:
        os.umask(old)


def _repo_with_shot(tmp_path, name="proj"):
    """A checkout `name` whose origin's `main` holds docs/mockups/reviews/a.png; `b.png` is in its
    working tree only."""
    run = lambda *a, cwd=tmp_path: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    origin, root = tmp_path / f"{name}.git", tmp_path / name
    run("init", "-q", "--bare", "-b", "main", str(origin))
    run("clone", "-q", str(origin), str(root))
    run("checkout", "-q", "-b", "main", cwd=root)
    d = root / "docs" / "mockups" / "reviews"
    d.mkdir(parents=True)
    (d / "a.png").write_bytes(b"\x89PNG node shot")
    run("add", "-A", cwd=root)
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "shot", cwd=root)
    run("push", "-q", "origin", "main", cwd=root)
    (d / "b.png").write_bytes(b"\x89PNG working tree")
    return root


async def test_a_looks_screenshot_is_read_on_the_node_whose_registry_holds_the_repo(home, tmp_path, monkeypatch):
    """TD-300, design §4.5a **Inbox row: a look**: the home's `host_shot` for a node reads one `.png`
    of `docs/mockups/reviews/` at `origin/<default>` of the checkout the node registers under that
    name, over the link's `shot`; `head` answers presence alone; a name of any other shape is refused."""
    root = _repo_with_shot(tmp_path)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        roster = tmp_path / "laptop" / "repos.txt"
        roster.write_text(f"{root}\n")
        dial = home.dial_command()
        (tmp_path / "laptop" / "hosts.yml").write_text(
            f"home: kmaster\nlocal:\n  name: laptop\n  repos_registry: {roster}\nlink:\n  command: {dial!r}\n"
        )
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png")
            assert (got["host"], got["exists"]) == ("laptop", True)
            assert base64.b64decode(got["png"]) == b"\x89PNG node shot"
            head = await person.call("host_shot", host="laptop", repo="proj", name="a.png", head=True)
            assert head["exists"] is True and head["png"] == ""
            # TD-1307: the look's commit, read over the link; the node's echo of `at` passed through
            sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
            at = sha.stdout.strip()
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png", at=at, ref="main")
            assert (got["at"], got["from"], got["exists"]) == (at, "commit", True)
            assert base64.b64decode(got["png"]) == b"\x89PNG node shot"
            assert (await person.call("host_shot", host="laptop", repo="proj", name="a.png"))["from"] == "default"
            for repo, name in (("proj", "b.png"), ("other", "a.png")):  # the working tree's; a repo not registered
                miss = await person.call("host_shot", host="laptop", repo=repo, name=name)
                assert miss["exists"] is False and miss["png"] == "", (repo, name)
            for bad in ("../a.png", "a.jpg", "docs/mockups/reviews/a.png"):
                with pytest.raises(AgentError, match="not a screenshot a look can name"):
                    await person.call("host_shot", host="laptop", repo="proj", name=bad)
        async with LocalClient() as at_node:  # a node answers for itself, and asks no other host
            assert (await at_node.call("host_shot", host="laptop", repo="proj", name="a.png", head=True))["exists"]
            with pytest.raises(AgentError, match="is a node of kmaster"):
                await at_node.call("host_shot", host="kmaster", repo="proj", name="a.png")


async def test_a_looks_shot_read_carries_its_branch_to_the_node_and_cleans_and_reads_the_reply_at_the_home(
    home, tmp_path, monkeypatch
):
    """TD-1318, design §4.10 *A look's shots are the pushed commit's*: `host_shot` hands the node the
    look's `ref` (a commit no origin ref holds is served from `origin/<ref>`, never the default); the
    home cleans `at` and `ref` before the hop (a malformed `at` dropped, a lone `ref` ignored); and a
    reply is read as documented — `at` the node's own echo, none from a node that predates it, and a
    reply with no `from` reads `default`."""
    from sessionorc import shots

    root = _repo_with_shot(tmp_path)
    run = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)  # noqa: E731
    run("checkout", "-q", "-b", "feat")
    (root / "docs" / "mockups" / "reviews" / "a.png").write_bytes(b"\x89PNG branch shot")
    run("add", "docs/mockups/reviews/a.png")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "branch shot")
    run("push", "-q", "origin", "feat")
    lost = "0" * 40  # a commit no origin ref contains: the read falls to `origin/<ref>`
    asked: list[tuple] = []
    real = shots.reading

    def reading(repo, name, at="", ref="", head=False):
        asked.append((at, ref))
        return real(repo, name, at, ref, head)

    monkeypatch.setattr(shots, "reading", reading)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05)
        roster = tmp_path / "laptop" / "repos.txt"
        roster.write_text(f"{root}\n")
        dial = home.dial_command()
        (tmp_path / "laptop" / "hosts.yml").write_text(
            f"home: kmaster\nlocal:\n  name: laptop\n  repos_registry: {roster}\nlink:\n  command: {dial!r}\n"
        )
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png", at=lost, ref="feat")
            assert asked[-1] == (lost, "feat"), "the node is handed the look's branch"
            assert (got["at"], got["from"], got["exists"]) == (lost, "ref", True)
            assert base64.b64decode(got["png"]) == b"\x89PNG branch shot", "the branch's file, not the default's"
            # cleaned at the home's hop: a malformed `at` is dropped, and the `ref` beside it with it
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png", at="not-a-sha", ref="feat")
            assert asked[-1] == ("", "") and (got["at"], got["from"]) == ("", "default")
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png", ref="feat")
            assert asked[-1] == ("", ""), "a lone `ref` is never sent on"
            assert base64.b64decode(got["png"]) == b"\x89PNG node shot"
            # a node that predates the echo: no `at` and no `from` in its reply
            monkeypatch.setattr(shots, "reading", lambda *a, **k: {"exists": True, "png": "AAAA"})
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png", at=lost, ref="feat")
            assert got["at"] is None, "`at` is the reading's echo, never filled from the request"
            assert (got["from"], got["exists"], got["png"]) == ("default", True, "AAAA")
            monkeypatch.setattr(shots, "reading", lambda *a, **k: {"exists": False})
            got = await person.call("host_shot", host="laptop", repo="proj", name="a.png")
            assert (got["at"], got["from"], got["exists"]) == (None, "", False), "no `default` for a miss"


# -- a node's record is a gone asker on the home (§4.10, TD-2562) ---------------------------------------------------


def _q(mid: str, asker: str, about: str | None = "TD-1", **kw):
    """An open question in the home's person inbox from `asker` (an address)."""
    from sessionorc.models import MailEntry

    return MailEntry(id=mid, from_=asker, to=["person"], at="2026-12-05T00:00:00Z", kind="ask", text="?", about=about,
                     **kw)  # fmt: skip


def _held(agent, mid: str):
    return next(e for e in agent.person_inbox if e.id == mid)


async def test_a_node_record_closed_by_its_report_orphans_its_questions_on_the_home(agent):
    """TD-2562: a report after which the home's copy of a node's record reads `closed` orphans that record's open
    questions about a reference (`how: closed`, its node's `host`), a build stage's look stamped `build: true`, and
    closes one with no reference `asker_gone`; a home session's questions under the same bare id are its own and
    stay open; an owed outcome of the node's record stays owed; the forget a day later keeps the first stamp."""
    agent._take_records("laptop", [record(stage="build", lane=["TD-001"], team="t")], whole=True)
    answered = _q("m-4", "ao-x-w@laptop", closed_at="2026-12-05T00:01:00Z", closed_reason="replied")
    agent.person_inbox[:] = [
        _q("m-1", "ao-x-w@laptop", shots=["docs/mockups/reviews/row.png"]),
        _q("m-2", "ao-x-w@laptop", about=None),
        _q("m-3", "ao-x-w"),  # a home session of the same bare id
        _q("m-5", "ao-x-w", about=None),
        answered,
    ]
    assert answered.owes
    agent._take_records("laptop", [record(state="closed", stage="build", lane=["TD-001"])], whole=False)
    o = _held(agent, "m-1").orphaned
    assert (o["how"], o["host"], o["ref"], o["build"], o["team"]) == ("closed", "laptop", "TD-001", True, "t")
    assert _held(agent, "m-2").closed_reason == "asker_gone"
    for mid in ("m-3", "m-5"):
        assert _held(agent, mid).open and not _held(agent, mid).orphaned
    assert _held(agent, "m-4").owes and _held(agent, "m-4").outcome is None
    first = dict(o)
    agent._take_records("laptop", [record("ao-x-other")], whole=True)  # the snapshot omits it: forgotten
    assert _held(agent, "m-1").orphaned == first
    assert _held(agent, "m-3").open and not _held(agent, "m-3").orphaned
    assert _held(agent, "m-4").owes and _held(agent, "m-4").outcome is None, "the forget keeps the debt too (TD-2990)"


@pytest.mark.parametrize("how", ["omitted", "gone", "adopted-closed"])
async def test_a_node_record_forgotten_or_adopted_closed_orphans_its_questions(agent, how):
    """TD-2562: a snapshot that omits a node's record and the node's `gone` orphan its questions `how: forgotten`; a
    record the home first sees already closed orphans them `how: closed`. None is a build stage's: no `build`. An
    answered question the record still owes an outcome on stays owed through each (TD-2990): the home cannot tell
    whether a successor carries it."""
    if how != "adopted-closed":
        agent._take_records("laptop", [record()], whole=True)
    answered = _q("m-4", "ao-x-w@laptop", closed_at="2026-12-05T00:01:00Z", closed_reason="replied")
    agent.person_inbox[:] = [_q("m-1", "ao-x-w@laptop"), _q("m-3", "ao-x-w"), answered]
    assert answered.owes
    if how == "omitted":
        agent._take_records("laptop", [], whole=True)
    elif how == "gone":
        agent._forget_remote("laptop", "ao-x-w")
    else:
        agent._take_records("laptop", [record(state="closed")], whole=False)
    o = _held(agent, "m-1").orphaned
    assert o["how"] == ("closed" if how == "adopted-closed" else "forgotten") and o["host"] == "laptop"
    assert "build" not in o
    assert _held(agent, "m-3").open and not _held(agent, "m-3").orphaned
    assert _held(agent, "m-4").owes and _held(agent, "m-4").outcome is None


async def test_a_superseded_node_record_keeps_its_questions_and_a_closed_successor_orphans_them(agent):
    """TD-2562: a node record a resume continued in the same report is no gone asker — its question moves to the
    successor with its mail, open and unorphaned, while that successor is live; a successor that arrives already
    closed orphans the questions moved to it under its own name."""
    old = record("ao-x-w", state="exited")
    agent._take_records("laptop", [old], whole=True)
    agent.person_inbox[:] = [_q("m-1", "ao-x-w@laptop")]
    new = record("ao-x-w2", name="w2", supersedes=[{"id": "ao-x-w", "mail": True, "at": "2026-12-05T00:00:00Z"}])
    agent._take_records("laptop", [{**old, "state": "closed"}, new], whole=False)
    e = _held(agent, "m-1")
    assert e.open and not e.orphaned and e.from_ == "ao-x-w2@laptop"

    agent._take_records("laptop", [record("ao-y-w", name="y", state="exited")], whole=False)
    agent.person_inbox.append(_q("m-2", "ao-y-w@laptop"))
    gone = record("ao-y-w2", name="y2", state="closed",
                  supersedes=[{"id": "ao-y-w", "mail": True, "at": "2026-12-05T00:00:00Z"}])  # fmt: skip
    agent._take_records("laptop", [gone], whole=False)
    e = _held(agent, "m-2")
    assert e.from_ == "ao-y-w2@laptop" and e.orphaned["name"] == "y2" and e.orphaned["host"] == "laptop"


async def test_a_host_a_node_wrote_in_its_caller_is_dropped_and_the_caller_is_that_nodes_session(agent):
    """TD-2794 (§4.4a: a caller's identity comes from the channel it arrived on): a node's call whose `caller`
    carries `@<home>`, or another node's host, is judged as the node's own session, never as a home session of the
    same id — so it neither reads the home session's mail nor says the home session's word."""
    from sessionorc.models import Session

    agent._take_records("laptop", [record(kind="interactive", unattended=True)], whole=True)
    (paths.home() / "hosts.yml").write_text("nodes: [laptop]\n")
    home_rec = Session(id="ao-x-w", name="w", kind="interactive", adapter="shell", dir="/tmp", host=agent.host)
    agent.sessions["ao-x-w"] = home_rec
    for caller in (f"ao-x-w@{agent.host}", "ao-x-w@cm", "ao-x-w@laptop", "ao-x-w"):
        resp = await agent._forwarded("laptop", {"rpc": "inbox", "params": {}, "caller": caller, "token": ""})
        assert resp.get("result", {}).get("id") == "ao-x-w@laptop", (caller, resp)
    home_id = f"ao-x-w@{agent.host}"
    resp = await agent._forwarded(
        "laptop", {"rpc": "doing", "params": {"id": home_id, "text": "not mine"}, "caller": home_id}
    )
    assert "only ao-x-w may say what it is doing" in resp.get("error", ""), resp
    assert not home_rec.doing
    # the node's own record, named by the node's session with the home's host written in, is still its own
    resp = await agent._forwarded(
        "laptop", {"rpc": "doing", "params": {"id": "ao-x-w", "text": "mine"}, "caller": home_id}
    )
    assert "error" not in resp, resp
    assert agent.remote["laptop"]["ao-x-w"].doing["text"] == "mine" and not home_rec.doing


async def test_a_nodes_refusal_for_room_reaches_the_home_with_its_room_and_host_room_reads_the_node(agent):
    """TD-2886 (§4.9 *Room on a host*): a node's act refused with `room` in the error frame's data is raised at the home
    as an `RpcError` holding that `room`, its words prefixed with the node's name; one with no data reads as before.
    `host_room` for a node asks its `room` link method."""
    from sessionorc.agent_common import RpcError

    room = {"host": "laptop", "why": "full", "live": 5, "cap": 5, "share_free": 0.5}

    class Refuses(FakeMux):
        async def request(self, method, timeout=None, **params):
            self.sent.append((method, params))
            if method == "room":
                return {"host": "laptop", "room": False, "why": "full", "live": 5, "cap": 5, "share_free": 0.5}
            raise link.LinkError("no-room: laptop is full", {"room": room} if params["params"].get("full") else None)

    agent._take_records("laptop", [record(state="idle")], whole=True)
    agent._link_muxes["laptop"] = mux = Refuses()
    agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
    with pytest.raises(RpcError) as e:
        await agent._route_act("close", {"id": "ao-x-w", "full": True}, None, "laptop")
    assert str(e.value) == "laptop: no-room: laptop is full" and e.value.data == {"room": room}
    with pytest.raises(RpcError) as e:
        await agent._route_act("close", {"id": "ao-x-w"}, None, "laptop")
    assert e.value.data == {}
    async with LocalClient() as person:
        got = await person.call("host_room", host="laptop")
    assert got["room"] is False and got["host"] == "laptop" and mux.sent[-1] == ("room", {})
