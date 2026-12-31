"""A terminal over a node's link (design §4.6 *The terminal to a machine node travels over the node's link*, TD-4447):
a scratch home and a scratch node, each an agent in its own process with a private tmux server, linked by a command and
no sshd."""

import asyncio
import concurrent.futures
import contextlib
import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import kill_private_server, link_home_root, private_socket_name, spawn_agent_child, wait_for
from test_link import Home

from sessionorc import termwire
from sessionorc.client import AgentError, AgentUnavailable, LocalClient
from sessionorc.termclient import TermClient
from sessionorc.tmux import Tmux


class LoggedHome(Home):
    """`test_link`'s home, its stderr kept: what its journal would hold."""

    async def start(self):
        env = self.env
        env.pop("SHIFTLEAD_SESSION", None)
        with open(self.dir / "stderr.log", "ab") as log:
            self.proc = spawn_agent_child(self.sock_name, env, stderr=log)
        assert await wait_for((self.dir / "agent.sock").exists, timeout=10.0, step=0.05), "home never came up"


class Node:
    def __init__(self, root: Path, home: Home, name="laptop", command=None):
        self.name = name
        self.home = home
        self.dir = root / name
        self.dir.mkdir()
        self.sock_name = private_socket_name()
        self.command = command or home.dial_command(name)
        (self.dir / "hosts.yml").write_text(
            f"home: kmaster\nlocal:\n  name: {name}\nlink:\n  command: {self.command!r}\n"
        )
        self.proc = None

    @property
    def sock(self):
        return self.dir / "agent.sock"

    async def start(self):
        env = {**os.environ, "SHIFTLEAD_HOME": str(self.dir), "CLAUDE_CONFIG_DIR": str(self.dir / "c")}
        env.pop("SHIFTLEAD_SESSION", None)
        with open(self.dir / "stderr.log", "ab") as log:
            self.proc = spawn_agent_child(self.sock_name, env, stderr=log)
        assert await wait_for(self.sock.exists, timeout=10.0, step=0.05), "node never came up"

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)

    async def call(self, method, **params):
        async with LocalClient(sock=self.sock) as c:
            return await c.call(method, **params)

    def helpers(self) -> list[int]:
        """The pids of the terminal helpers this node's agent has running."""
        out = []
        for stat in Path("/proc").glob("[0-9]*/stat"):
            with contextlib.suppress(OSError, IndexError, ValueError):
                ppid = int(stat.read_text().rsplit(")", 1)[1].split()[1])
                if ppid == self.proc.pid and b"sessionorc.terminal" in (stat.parent / "cmdline").read_bytes():
                    out.append(int(stat.parent.name))
        return out


class Pair:
    def __init__(self, home: Home, node: Node, directory: Path):
        self.home, self.node, self.dir = home, node, directory
        self.n = 0

    async def at_home(self, method, **params):
        async with LocalClient(sock=self.home.dir / "agent.sock") as c:
            return await c.call(method, **params)

    async def record(self, address):
        return {v["id"]: v for v in await self.at_home("list")}.get(address)

    async def linked(self):
        return (await self.at_home("host"))["links"].get("laptop", {}).get("up")

    async def session(self, **kw) -> str:
        """A shell session on the node; its address at the home."""
        self.n += 1
        d = self.dir / f"w{self.n}"
        d.mkdir(exist_ok=True)
        s = await self.node.call("create", name=f"w{self.n}", dir=str(d), adapter="shell", **kw)
        address = f"{s['id']}@laptop"
        assert await wait_for(lambda: self.record(address), timeout=15.0, step=0.05)
        return address

    async def open(self, address, kind="page", cols=80, rows=24) -> "Term":
        client = await TermClient.open(address, kind, cols, rows, sock=self.home.dir / "agent.sock")
        return Term(client)

    async def controllers(self, address):
        return (await self.node.call("get", id=address.split("@")[0])).get("controllers")

    def tmux(self, *args):
        return subprocess.run(
            ["tmux", "-L", self.node.sock_name, *args], capture_output=True, text=True, check=True
        ).stdout


class Term:
    """A client that reads on, acks what it takes and keeps it."""

    def __init__(self, client: TermClient):
        self.client = client
        self.seen = bytearray()
        self.texts: list[dict] = []
        self.ended: tuple[str, str] | None = None
        self.failed: Exception | None = None
        self.hold = asyncio.Event()
        self.hold.set()
        self.task = asyncio.create_task(self._read())

    async def _read(self):
        try:
            while True:
                await self.hold.wait()
                event = await self.client.receive()
                if event.kind == "b":
                    self.seen += event.data
                    await self.client.ack(len(event.data))
                elif event.kind == "t":
                    self.texts.append(json.loads(event.data))
                else:
                    self.ended = (event.data, event.why)
                    return
        except AgentUnavailable as e:
            self.failed = e

    async def saw(self, needle: bytes, timeout=10.0):
        assert await wait_for(lambda: needle in self.seen, timeout=timeout, step=0.02), bytes(self.seen[-2000:])

    async def over(self, timeout=15.0) -> tuple[str, str]:
        assert await wait_for(lambda: self.ended is not None, timeout=timeout, step=0.02), bytes(self.seen[-500:])
        return self.ended

    async def close(self):
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        await self.client.close()


@contextlib.asynccontextmanager
async def a_pair(_homes_root, tmp_path, command=None, nodes=("laptop",)):
    root = link_home_root(_homes_root)
    home = LoggedHome(root, list(nodes))
    node = None
    try:
        await home.start()
        node = Node(root, home, command=command(home) if command else None)
        await node.start()
        p = Pair(home, node, tmp_path)
        assert await wait_for(p.linked, timeout=15.0, step=0.05), "never linked"
        yield p
    finally:
        if node is not None:
            node.stop()
            kill_private_server(Tmux(socket_name=node.sock_name))
        home.stop()
        kill_private_server(Tmux(socket_name=home.sock_name))


@pytest.fixture
async def pair(_homes_root, tmp_path):
    async with a_pair(_homes_root, tmp_path) as p:
        yield p


async def refused(awaitable, words: str, waits: bool = False):
    with pytest.raises(AgentError) as e:
        await awaitable
    assert words in str(e.value), str(e.value)
    assert bool(e.value.data.get("waits")) is waits, e.value.data


async def test_a_nodes_session_opens_draws_takes_keys_scrolls_and_is_fitted(pair):
    s = await pair.session()
    t = await pair.open(s)
    try:
        await t.client.keys(b"printf 'one-%s\\n' two\r")
        await t.saw(b"one-two")
        await t.client.keys(b"seq 1 200\r")
        await t.saw(b"200")
        assert {"grid": [120, 32]} in t.texts or any("grid" in m for m in t.texts), t.texts
        sid = s.split("@")[0]
        await t.client.text(json.dumps({"scroll": "up", "lines": 20}))
        assert await wait_for(
            lambda: pair.tmux("display-message", "-p", "-t", f"={sid}:", "#{pane_in_mode}").strip() == "1", step=0.05
        )
        await t.client.text(json.dumps({"jump": [{"drawn": "150", "whole": True}]}))
        assert await wait_for(lambda: any("jumped" in m for m in t.texts), step=0.05), t.texts
        await t.client.text(json.dumps({"fit": [90, 30]}))
        assert await wait_for(lambda: {"grid": [90, 30]} in t.texts, step=0.05), t.texts
    finally:
        await t.close()


async def test_an_unattended_session_is_read_only_and_drops_keys(pair):
    s = await pair.session(unattended=True)
    t = await pair.open(s)
    try:
        assert await wait_for(lambda: {"read_only": True} in t.texts, step=0.05), t.texts
        await t.client.keys(b"echo typed-while-watching\r")
        await asyncio.sleep(1.0)
        assert b"typed-while-watching" not in t.seen
        sid = s.split("@")[0]
        assert "typed-while-watching" not in pair.tmux("capture-pane", "-p", "-t", f"={sid}:")
    finally:
        await t.close()


async def test_a_tty_attaches_at_its_own_size_and_follows_it(pair):
    s = await pair.session()
    t = await pair.open(s, kind="tty", cols=100, rows=30)
    try:
        sid = s.split("@")[0]
        await t.client.keys(b"echo tty-here\r")
        await t.saw(b"tty-here")
        clients = lambda: pair.tmux("list-clients", "-t", f"={sid}:", "-F", "#{client_width}x#{client_height}")  # noqa: E731
        assert await wait_for(lambda: "100x30" in clients(), step=0.05), clients()
        await t.client.size(90, 25)
        assert await wait_for(lambda: "90x25" in clients(), step=0.05), clients()
        assert t.texts == []  # the plain attach: none of the bridge's messages
    finally:
        await t.close()


async def test_a_terminal_ends_in_the_three_words_and_leaves_no_helper(pair):
    s = await pair.session()
    sid = s.split("@")[0]
    t = await pair.open(s)
    await t.client.keys(b"echo up\r")
    await t.saw(b"up")
    pair.tmux("detach-client", "-s", f"={sid}")
    assert (await t.over())[0] == "left"
    await t.close()

    t = await pair.open(s)  # the next dial draws the screen
    await t.saw(b"up")
    assert await wait_for(lambda: len(pair.node.helpers()) == 1, step=0.05), pair.node.helpers()
    os.kill(pair.node.helpers()[0], 9)
    assert (await t.over())[0] == "lost"
    await t.close()

    t = await pair.open(s)
    await t.saw(b"up")
    pair.tmux("kill-session", "-t", f"={sid}")
    assert (await t.over())[0] == "left"  # tmux gives a detach and an ended session the same exit
    await t.close()
    try:
        again = await pair.open(s)  # the record may still say the pane is there: then the attach itself is dead
    except AgentError as e:
        assert "pane is gone" in str(e) and not e.data.get("waits")
    else:
        assert (await again.over())[0] == "dead"
        await again.close()
    assert await wait_for(lambda: pair.node.helpers() == [], step=0.05), pair.node.helpers()


async def test_a_paste_of_a_mebibyte_arrives_whole_and_in_order(pair, tmp_path):
    s = await pair.session()
    t = await pair.open(s)
    got = tmp_path / "pasted"
    text = "".join(f"{i:07d}\n" for i in range(131072)).encode()  # 1 MiB
    try:
        await t.client.keys(f"stty raw -echo; echo ready; head -c {len(text)} > {got}; stty sane\r".encode())
        await t.saw(b"ready")
        await asyncio.sleep(0.5)
        await asyncio.wait_for(t.client.keys(text), 60)
        assert await wait_for(lambda: got.exists() and got.stat().st_size >= len(text), timeout=30.0, step=0.1)
        assert got.read_bytes() == text
    finally:
        await t.close()


async def test_a_client_that_does_not_read_holds_only_its_own_terminal(pair):
    a, b = await pair.session(), await pair.session()
    stuck, fine = await pair.open(a), await pair.open(b)
    try:
        stuck.hold.clear()
        await stuck.client.keys(b"yes flood-of-output\r")
        await asyncio.sleep(2.0)
        await asyncio.wait_for(pair.at_home("explain", id=a), 4)  # an act goes on
        await fine.client.keys(b"echo still-here\r")
        await fine.saw(b"still-here")
        before = len(stuck.seen)
        await asyncio.sleep(0.5)
        assert len(stuck.seen) - before <= termwire.CUT  # one message already in hand, nothing more taken
        stuck.hold.set()
        await stuck.saw(b"flood-of-output")
        # held, never ended: the pane draws what is typed after the hold
        await stuck.client.keys(b"\x03")
        await stuck.client.keys(b"echo drawn-$((6*7))\r")
        await stuck.saw(b"drawn-42", timeout=20.0)
        assert stuck.ended is None and stuck.failed is None, (stuck.ended, stuck.failed)
    finally:
        stuck.hold.set()
        await stuck.close()
        await fine.close()


async def test_nine_is_one_too_many_and_what_may_not_open_is_refused_in_words(pair):
    s = await pair.session()
    terms = [await pair.open(s) for _ in range(termwire.MOST)]
    try:
        await refused(pair.open(s), "laptop has 8 terminals open from here, the most one link carries: close one")
    finally:
        for t in terms:
            await t.close()
    assert await wait_for(lambda: pair.node.helpers() == [], timeout=10.0, step=0.05), pair.node.helpers()
    t = await pair.open(s)
    await t.close()
    home_sock = pair.home.dir / "agent.sock"
    async with LocalClient(sock=home_sock, caller=s) as c:
        await refused(c.call("term_open", id=s, kind="page", cols=80, rows=24), "open a terminal")
    await refused(
        pair.node.call("term_open", id=s.split("@")[0], kind="page", cols=80, rows=24), "not served on a node"
    )
    await refused(TermClient.open("ao-nobody@laptop", "page", 80, 24, sock=home_sock), "no session")
    sid = s.split("@")[0]
    await pair.node.call("kill", id=sid)

    async def gone():
        v = await pair.record(s)
        return v is None or not v.get("pane", True)

    assert await wait_for(gone, timeout=15.0, step=0.1)
    await refused(pair.open(s), "pane is gone")


async def test_a_dropped_link_ends_the_terminal_as_lost_and_the_next_dial_draws_it(pair):
    s = await pair.session()
    t = await pair.open(s)
    await t.client.keys(b"echo before-the-drop\r")
    await t.saw(b"before-the-drop")
    pair.home.stop()  # the road goes: the node's side of it closes with the home's agent
    assert await wait_for(lambda: t.ended or t.failed, timeout=15.0, step=0.05)
    assert t.failed is not None
    await t.close()
    assert await wait_for(lambda: pair.node.helpers() == [], timeout=10.0, step=0.05), pair.node.helpers()
    with pytest.raises(AgentUnavailable):
        await pair.open(s)
    await pair.home.start()
    assert await wait_for(pair.linked, timeout=20.0, step=0.1)
    t = await pair.open(s)
    await t.saw(b"before-the-drop")
    await t.close()


async def test_a_nodes_link_going_ends_the_terminal_with_the_links_reason_and_no_helper(pair):
    s = await pair.session()
    t = await pair.open(s)
    await t.client.keys(b"echo held\r")
    await t.saw(b"held")
    assert pair.node.helpers()
    helpers = pair.node.helpers()
    pair.node.stop()  # the agent killed outright
    ending, why = await t.over()
    assert ending == "lost" and why.startswith("laptop is not linked: "), why
    await t.close()
    assert await wait_for(lambda: not any(Path(f"/proc/{p}").exists() and b"terminal" in _cmdline(p) for p in helpers))
    await refused(pair.open(s), "laptop is not linked: ", waits=True)


def _cmdline(pid: int) -> bytes:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return b""


async def test_seen_keeps_one_day_and_never_reaches_the_node_or_the_pane(pair):
    s = await pair.session(unattended=True)
    t = await pair.open(s)
    try:
        await t.client.keys(b"\x1b[?1;2c")  # a terminal's own reply is not a use
        await asyncio.sleep(0.5)
        host_file = pair.home.dir / "host.json"
        days = lambda: json.loads(host_file.read_text()).get("terminal_days", {}) if host_file.exists() else {}  # noqa: E731
        assert days() == {}
        await t.client.seen()
        await t.client.seen()
        assert await wait_for(lambda: len(days().get("laptop", [])) == 1, step=0.05), days()
    finally:
        await t.close()
    pair.home.stop()
    await pair.home.start()  # it survives a restart of the agent
    assert len(days().get("laptop", [])) == 1


# -- a held pipe (design §4.6 *A busy pane holds up an act only by what is on its way*) ------------------------------

THROTTLE = str(Path(__file__).with_name("_throttle.py"))
SECONDS = float(os.environ.get("AO_TEST_TERM_SECONDS", "8"))  # the entry's 60 s, by hand: AO_TEST_TERM_SECONDS=60


def held_to(rate: int):
    return lambda home: [sys.executable, THROTTLE, str(rate), *home.dial_command("laptop")]


def rss(pid: int) -> int:
    """Resident kilobytes of a process."""
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    raise AssertionError(f"no VmRSS for {pid}")


async def timed_act(pair, target: str, within: float) -> None:
    started = asyncio.get_running_loop().time()
    await asyncio.wait_for(pair.at_home("keys", id=target, keys=["Enter"]), within + 5)
    took = asyncio.get_running_loop().time() - started
    assert took < within, f"an act took {took:.2f} s"


async def test_one_busy_pane_on_a_100_kb_line_holds_an_act_up_by_under_a_second(_homes_root, tmp_path):
    async with a_pair(_homes_root, tmp_path, command=held_to(100_000)) as pair:
        busy, other = await pair.session(), await pair.session()
        t = await pair.open(busy)
        try:
            await t.client.keys(b"yes 0123456789012345678901234567890123456789\r")
            await t.saw(b"0123456789")
            await asyncio.sleep(3)  # past the first fill
            before = rss(pair.home.proc.pid), rss(pair.node.proc.pid)
            helper = pair.node.helpers()[0]
            held = rss(helper)
            for _ in range(5):
                await timed_act(pair, other, 1.0)
                await asyncio.sleep(1)
            assert rss(pair.home.proc.pid) - before[0] < 20_000 and rss(pair.node.proc.pid) - before[1] < 20_000
            assert rss(helper) - held < 10_000  # tmux holds the rest
        finally:
            await t.close()


@pytest.mark.parametrize("rate,pasting", [(100_000, False), (15_000, False), (15_000, True)])
async def test_eight_busy_terminals_never_cost_the_link(_homes_root, tmp_path, rate, pasting):
    async with a_pair(_homes_root, tmp_path, command=held_to(rate)) as pair:
        sessions = [await pair.session() for _ in range(termwire.MOST)]
        other = await pair.session()
        since = (await pair.at_home("host"))["links"]["laptop"]["since"]
        terms = [await pair.open(s) for s in sessions]
        pastes = []
        try:
            for t in terms:
                if pasting:
                    await t.client.keys(b"stty raw -echo; cat > /dev/null\r")
                    await asyncio.sleep(0.2)
                    pastes.append(asyncio.create_task(t.client.keys(b"p" * 1_000_000)))
                else:
                    await t.client.keys(b"yes 0123456789012345678901234567890123456789\r")
            end = asyncio.get_running_loop().time() + SECONDS
            made = 0
            while asyncio.get_running_loop().time() < end:
                if rate >= 100_000:
                    await timed_act(pair, other, 4.0)
                    await asyncio.sleep(0.5)
                    continue
                # a record that changes on the node crosses as a report, one at the home as intent
                new = await asyncio.wait_for(pair.session(), 40)
                made += 1
                await asyncio.wait_for(pair.at_home("set_controllers", id=new, add=[other]), 30)

                assert await wait_for(functools.partial(pair.controllers, new), timeout=30.0, step=0.1)
            if rate < 100_000:
                assert made
            link = (await pair.at_home("host"))["links"]["laptop"]
            assert link["up"] and link["since"] == since, link  # never closed
        finally:
            for p in pastes:
                p.cancel()
            for t in terms:
                await t.close()


# -- the page's route (design §4.6 *How a terminal ended*, *When the home's agent does not answer*) ------------------


@contextlib.contextmanager
def pages(monkeypatch, home):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    monkeypatch.setenv("SHIFTLEAD_HOME", str(home.dir))
    with TestClient(create_app()) as client:
        yield client


def closed(client, sid: str, act=None) -> tuple[int, str, bytes]:
    """Dial `/term/<sid>`, run `act` once it has drawn, and read to the close: its code, reason and every byte."""
    from starlette.websockets import WebSocketDisconnect

    got = bytearray()
    with client.websocket_connect(f"/term/{sid}") as ws:
        try:
            while True:
                message = ws.receive()
                if message["type"] == "websocket.close":
                    return message.get("code", 1000), message.get("reason") or "", bytes(got)
                if message.get("bytes"):
                    got += message["bytes"]
                    if act is not None:
                        act(ws)
                        act = None
        except WebSocketDisconnect as e:
            return e.code, e.reason or "", bytes(got)


async def test_the_pages_close_codes_say_whether_waiting_helps(pair, monkeypatch):
    s = await pair.session()
    sid = s.split("@")[0]
    mine = await pair.at_home("create", name="mine", dir=str(pair.dir), adapter="shell")
    with pages(monkeypatch, pair.home) as client:
        code, _, got = closed(client, s, lambda ws: pair.tmux("detach-client", "-s", f"={sid}"))
        assert code == 1000 and got, (code, got)
        code, reason, _ = closed(client, s, lambda ws: os.kill(pair.node.helpers()[0], 9))
        assert code == 4503 and "helper" in reason, (code, reason)
        code, _, _ = closed(client, "ao-nobody@laptop")
        assert code == 4404
        code, reason, _ = closed(client, s, lambda ws: pair.home.stop())
        assert (code, reason) == (4503, "the host agent is not answering")
        for target in (s, mine["id"]):  # a dial while it is down, for a node's session and the home's own
            assert closed(client, target)[:2] == (4503, "the host agent is not answering")
    await pair.home.start()
    assert await wait_for(pair.linked, timeout=20.0, step=0.1)
    with pages(monkeypatch, pair.home) as client:
        code, _, got = closed(client, s, lambda ws: pair.tmux("detach-client", "-s", f"={sid}"))
        assert code == 1000 and got
        pair.tmux("kill-session", "-t", f"={sid}")
        first = closed(client, s)[0]
        assert first == 4404 or (first == 1000 and closed(client, s)[0] == 4404)
        pair.node.proc.kill()
        assert await wait_for(lambda: closed(client, s)[0] == 4503, timeout=10.0, step=0.2)
        code, reason, got = closed(client, s)
        assert reason.startswith("laptop is not linked: ") and not got and len(reason.encode()) <= 123, reason


async def test_the_browsers_messages_reach_the_node_and_seen_reaches_no_pane(pair, monkeypatch):
    s = await pair.session()
    sid = s.split("@")[0]

    def act(ws):
        ws.send_text(json.dumps({"seen": True}))
        ws.send_bytes(b"echo from-the-page\r")

    with pages(monkeypatch, pair.home) as client:
        from starlette.websockets import WebSocketDisconnect

        got = bytearray()
        # the test client cancels the app as it leaves, maybe while the route is still closing the node's terminal
        with (
            contextlib.suppress(WebSocketDisconnect, concurrent.futures.CancelledError),
            client.websocket_connect(f"/term/{s}") as ws,
        ):
            act(ws)
            while b"from-the-page\r\n" not in got:
                got += ws.receive().get("bytes") or b""
    assert "seen" not in pair.tmux("capture-pane", "-p", "-t", f"={sid}:")
    assert len(json.loads((pair.home.dir / "host.json").read_text())["terminal_days"]["laptop"]) == 1


async def test_no_hop_logs_a_byte_of_a_pane_or_a_key(pair):
    s = await pair.session()
    t = await pair.open(s)
    try:
        await t.client.keys(b"echo MARKER-$((6*7))-SECRET\r")
        await t.saw(b"MARKER-42-SECRET")
    finally:
        await t.close()
    assert await wait_for(lambda: pair.node.helpers() == [], step=0.05)
    said = "".join((d / "stderr.log").read_text(errors="replace") for d in (pair.node.dir, pair.home.dir))
    assert "term open" in said and "term end" in said, said[-2000:]
    assert "MARKER" not in said and "SECRET" not in said


async def test_a_person_false_nodes_session_opens(_homes_root, tmp_path, monkeypatch):
    """§4.6 (TD-4447): a `person: false` node holds no person of its own, and the person still opens its terminals."""
    monkeypatch.setattr(
        LoggedHome,
        "write_hosts",
        lambda self, nodes: (self.dir / "hosts.yml").write_text(
            "local:\n  name: kmaster\nnodes:\n  laptop: {person: false}\n"
        ),
    )
    async with a_pair(_homes_root, tmp_path) as pair:
        t = await pair.open(await pair.session())
        await t.client.keys(b"echo open-anyway\r")
        await t.saw(b"open-anyway")
        await t.close()
