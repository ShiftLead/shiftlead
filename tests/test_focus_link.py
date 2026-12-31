"""`ao focus` of a session on a second machine (design §4.6 *`ao focus`*, *When the link drops*, TD-4448): the CLI run
under a pty of its own, on the scratch home and node `test_term_link` stands up."""

import argparse
import asyncio
import contextlib
import json
import os
import shlex
import signal
import sys
import termios
import time
from pathlib import Path

import ptyprocess
import pytest
from conftest import wait_for
from test_term_link import a_pair

from sessionorc import containers, hosts
from shiftlead import cli, termfocus
from shiftlead.ui import common

DOWN = b"Ctrl+C to leave"


class Terminal:
    """A person's terminal: a pty running `stty -g; ao …; echo rc=$?; stty -g`, read on as it draws. So the
    command's exit code and the settings before and after it are all on the screen."""

    def __init__(self, env: dict[str, str], argv: list[str], cols=250, rows=30):
        # wider than any pane's window: a client narrower than it is shown a part that follows the cursor, so a long
        # prompt (a precheck's temp directory is deep) would put a command's output out of sight
        line = shlex.join(argv)
        script = f'trap : INT; echo "before=$(stty -g)"; {line}; echo "rc=$?"; echo "after=$(stty -g)"'
        self.proc = ptyprocess.PtyProcess.spawn(["sh", "-c", script], env=env, dimensions=(rows, cols))
        self.seen = bytearray()
        self.loop = asyncio.get_running_loop()
        self.loop.add_reader(self.proc.fd, self._read)

    def _read(self):
        try:
            data = os.read(self.proc.fd, 65536)
        except OSError:
            data = b""
        if data:
            self.seen += data
        else:
            self.loop.remove_reader(self.proc.fd)

    def send(self, data: bytes):
        self.proc.write(data)

    async def drawn(self, after=0):
        """tmux's alternate screen is up: what is typed from here goes to the node, through a raw terminal."""
        await self.saw(b"\x1b[?1049h", after=after)

    async def saw(self, needle: bytes, timeout=15.0, after=0):
        found = await wait_for(lambda: needle in self.seen[after:], timeout=timeout, step=0.02)
        # a str, shown whole on failure, without the blank rows of a redraw
        assert found, repr(bytes(self.seen[-3000:])).replace("\\x1b[K\\r\\n", "")

    def pid(self) -> int:
        """The `ao` under the shell."""
        for stat in Path("/proc").glob("[0-9]*/stat"):
            with contextlib.suppress(OSError, IndexError, ValueError):
                if int(stat.read_text().rsplit(")", 1)[1].split()[1]) == self.proc.pid:
                    return int(stat.parent.name)
        raise AssertionError("no command under the shell")

    def value(self, name: str) -> str:
        return self.seen.decode(errors="replace").split(f"{name}=")[-1].split("\r\n")[0]

    async def rc(self, timeout=20.0, *, restored=True) -> int:
        await self.saw(b"after=", timeout)
        await self.saw(b"\n", after=self.seen.rindex(b"after="))
        if restored:
            assert self.value("after") == self.value("before")
        return int(self.value("rc"))

    def close(self):
        with contextlib.suppress(Exception):
            self.loop.remove_reader(self.proc.fd)
        with contextlib.suppress(Exception):
            self.proc.close(force=True)  # the pty closed first: a child with output undrained cannot exit
        # reaped here: a later test counts its process's children (`test_term_wire`)
        with contextlib.suppress(ChildProcessError):
            for _ in range(500):
                if os.waitpid(self.proc.pid, os.WNOHANG) != (0, 0):
                    break
                time.sleep(0.01)


@pytest.fixture
async def pair(_homes_root, tmp_path):
    async with a_pair(_homes_root, tmp_path) as p:
        yield p


@pytest.fixture
def terminals():
    open_: list[Terminal] = []
    yield open_
    for t in open_:
        t.close()


def env_of(pair) -> dict[str, str]:
    env = {**pair.home.env, "TERM": "xterm-256color"}
    env.pop("SHIFTLEAD_SESSION", None)
    env.pop("SHIFTLEAD_TMUX_SOCKET", None)
    env.pop("TMUX", None)
    return env


def ao(*args: str) -> list[str]:
    return [sys.executable, "-c", "import sys; from shiftlead.cli import main; sys.exit(main())", *args]


def run(pair, terminals, *args, env=None, argv=None, **size) -> Terminal:
    t = Terminal(env or env_of(pair), argv or ao(*args), **size)
    terminals.append(t)
    return t


def opens(pair) -> int:
    return (pair.home.dir / "stderr.log").read_text(errors="replace").count("term open ")


def days(pair) -> dict:
    path = pair.home.dir / "host.json"
    return json.loads(path.read_text()).get("terminal_days", {}) if path.exists() else {}


async def test_it_draws_takes_keys_follows_a_window_change_and_a_detach_ends_it(pair, terminals):
    s = await pair.session()
    sid = s.split("@")[0]
    window = lambda: pair.tmux("display-message", "-p", "-t", f"={sid}:", "#{window_width}x#{window_height}")  # noqa: E731
    clients = lambda: pair.tmux("list-clients", "-t", f"={sid}:", "-F", "#{client_width}x#{client_height}")  # noqa: E731
    pinned = window()
    t = run(pair, terminals, "focus", s)
    assert await wait_for(lambda: "250x30" in clients(), timeout=15.0, step=0.05), clients()
    await t.drawn()
    t.send(b"printf 'one-%s\\n' two\r")
    await t.saw(b"one-two")
    assert await wait_for(lambda: len(days(pair).get("laptop", [])) == 1, step=0.05), days(pair)
    t.proc.setwinsize(25, 90)
    assert await wait_for(lambda: "90x25" in clients(), step=0.05), clients()
    assert window() == pinned
    t.send(b"\x02d")  # tmux's own detach key, since the client is on the node
    assert await t.rc() == 0
    assert opens(pair) == 1
    assert await wait_for(lambda: pair.node.helpers() == [], step=0.05), pair.node.helpers()


async def test_a_session_killed_while_attached_ends_it_with_exit_0(pair, terminals):
    s = await pair.session()
    t = run(pair, terminals, "focus", s)
    await t.drawn()
    t.send(b"echo up-$((1+1))\r")
    await t.saw(b"up-2")
    pair.tmux("kill-session", "-t", f"={s.split('@')[0]}")
    assert await t.rc() == 0


async def test_the_home_agents_restart_is_waited_out_and_nothing_typed_meanwhile_arrives(pair, terminals):
    s = await pair.session()
    t = run(pair, terminals, "focus", s)
    await t.drawn()
    t.send(b"echo before-$((1+1))\r")
    await t.saw(b"before-2")
    pair.home.stop()
    await t.saw(b"the host agent is not answering")
    await t.saw(DOWN)
    t.send(b"echo typed-$((1+1))\r")
    host_file = pair.home.dir / "host.json"
    record = json.loads(host_file.read_text())
    record.pop("terminal_days")  # so that a day added by the attach to come would show
    host_file.write_text(json.dumps(record))
    await asyncio.sleep(4.5)  # two tries at the agent that is down: the line is said once
    assert t.seen.count(DOWN) == 1
    mark = len(t.seen)
    await pair.home.start()
    await t.saw(b"before-2", timeout=30.0, after=mark)  # attached again, the screen drawn
    assert opens(pair) == 2  # the first, and the one after the restart
    await asyncio.sleep(1.0)
    assert days(pair) == {}
    t.send(b"echo after-$((2+2))\r")
    await t.saw(b"after-4", after=mark)
    assert b"typed-2" not in t.seen[mark:]
    t.send(b"\x02d")
    assert await t.rc() == 0
    assert opens(pair) == 2


async def test_a_dropped_link_says_so_once_waits_and_ctrl_c_leaves(pair, terminals):
    s = await pair.session()
    t = run(pair, terminals, "focus", s)
    await t.drawn()
    t.send(b"echo held-$((1+1))\r")
    await t.saw(b"held-2")
    pair.node.stop()
    await t.saw(b"laptop is not linked: ")
    await t.saw("— the terminal opens again when it is. Ctrl+C to leave".encode())
    mark = len(t.seen)
    await asyncio.sleep(4.5)
    assert t.seen.count(DOWN) == 1
    await pair.node.start()
    await t.saw(b"held-2", timeout=30.0, after=mark)
    pair.node.stop()
    mark = len(t.seen)
    await t.saw(DOWN, after=mark)
    t.send(b"\x03")
    assert await t.rc() == 128 + signal.SIGINT


async def test_the_first_attach_on_a_link_that_is_down_is_refused_at_once(pair, terminals):
    s = await pair.session()
    pair.node.stop()
    assert await wait_for(lambda: _down(pair), step=0.05)
    t = run(pair, terminals, "focus", s)
    assert await t.rc(timeout=8.0) == 1
    assert b"laptop is not linked: " in t.seen and b". Run it again when it is" in t.seen and DOWN not in t.seen
    t = run(pair, terminals, "focus", s, "--json")
    assert await t.rc() == 0
    assert b'"focus",' in t.seen and s.encode() in t.seen


async def _down(pair) -> bool:
    return not await pair.linked()


async def test_with_the_home_agent_down_the_first_attach_is_exit_3(pair, terminals):
    """`ao focus` reads the record before it attaches, so the agent has to go between the two."""
    s = await pair.session()
    wrap = (
        "import os, signal, sys, time; from shiftlead import cli; real = cli._attach\n"
        "def later(*a):\n"
        f"    os.kill({pair.home.proc.pid}, signal.SIGKILL); time.sleep(1); return real(*a)\n"
        "cli._attach = later; sys.exit(cli.main())"
    )
    t = run(pair, terminals, argv=[sys.executable, "-c", wrap, "focus", s])
    assert await t.rc() == 3
    pair.home.proc.wait(timeout=5)


async def test_no_terminal_and_a_session_as_caller_are_refused_in_words(pair, terminals):
    s = await pair.session()
    t = run(pair, terminals, argv=["sh", "-c", f"{shlex.join(ao('focus', s))} < /dev/null"])
    assert await t.rc() == 1
    assert b"stdin and stdout are not both a terminal" in t.seen
    t = run(pair, terminals, "focus", s, env={**env_of(pair), "SHIFTLEAD_SESSION": "ao-some-session"})
    assert await t.rc() == 1
    assert opens(pair) == 0


async def test_ctrl_c_before_the_node_answers_leaves_no_helper_and_unanswered_is_said(pair, terminals):
    s = await pair.session()
    os.kill(pair.node.proc.pid, signal.SIGSTOP)
    try:
        t = run(pair, terminals, "focus", s)
        await t.saw(b"before=")
        await asyncio.sleep(2.0)
        t.send(b"\x03")
        assert await t.rc(timeout=6.0) == 128 + signal.SIGINT
        t = run(pair, terminals, "focus", s)
        assert await t.rc(timeout=20.0) == 1
        assert b"laptop did not answer in ten seconds" in t.seen
    finally:
        os.kill(pair.node.proc.pid, signal.SIGCONT)
    await asyncio.sleep(2.0)
    assert await wait_for(lambda: pair.node.helpers() == [], timeout=10.0, step=0.05), pair.node.helpers()


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
async def test_a_signal_leaves_the_terminals_settings_as_they_were(pair, terminals, signum):
    s = await pair.session()
    t = run(pair, terminals, "focus", s)
    await t.drawn()
    t.send(b"echo up-$((1+1))\r")
    await t.saw(b"up-2")
    os.kill(t.pid(), signum)
    assert await t.rc() == 128 + signum
    assert termfocus.RESTORE_SCREEN in t.seen  # tmux never said its own goodbye
    assert await wait_for(lambda: pair.node.helpers() == [], step=0.05), pair.node.helpers()


async def test_the_nodes_tmux_server_killed_is_a_dead_end_that_puts_the_screen_back(pair, terminals):
    """A server that is killed says no goodbye, so tmux's modes are undone from here."""
    s = await pair.session()
    server = int(pair.tmux("display-message", "-p", "#{pid}"))
    t = run(pair, terminals, "focus", s)
    await t.drawn()
    t.send(b"echo up-$((1+1))\r")
    await t.saw(b"up-2")
    mark = len(t.seen)
    os.kill(server, signal.SIGKILL)
    assert await t.rc() == 1
    assert b"the pane is gone" in t.seen[mark:] and termfocus.RESTORE_SCREEN in t.seen[mark:]


async def test_a_dead_end_is_exit_1_with_the_settings_as_they_were(monkeypatch):
    master, slave = os.openpty()
    before = termios.tcgetattr(slave)

    class Dead:
        async def receive(self):
            return argparse.Namespace(kind="end", data="dead", why="the attach exited 1")

        async def close(self):
            pass

    async def open_(*a, **kw):
        assert termios.tcgetattr(slave) == before
        return Dead()

    monkeypatch.setattr(termfocus.TermClient, "open", open_)
    try:
        got = await termfocus._Focus("ao-x@laptop", None, slave, slave).run()
        assert got.code == 1 and "the pane is gone" in got.error and "the attach exited 1" in got.error
        assert termios.tcgetattr(slave) == before
        os.set_blocking(master, False)
        with pytest.raises(BlockingIOError):  # nothing drew, so there is nothing on the screen to undo
            os.read(master, 1024)
    finally:
        os.close(master)
        os.close(slave)


async def test_new_and_shell_attach_over_the_link_and_print_ao_focus(pair, terminals):
    d = pair.dir / "made"
    d.mkdir()
    t = run(pair, terminals, "shell", "--host", "laptop", "-d", str(d))
    assert await t.rc() == 0
    address = t.seen.decode().split("attach: ao focus ")[1].split()[0]
    assert address.endswith("@laptop")
    assert await wait_for(lambda: pair.record(address), timeout=15.0, step=0.05)

    e = pair.dir / "attached"
    e.mkdir()
    t = run(pair, terminals, "shell", "--host", "laptop", "-d", str(e), "--attach")
    await t.drawn()
    t.send(b"echo mine-$((1+1))\r")
    await t.saw(b"mine-2")
    t.send(b"\x02d")
    assert await t.rc() == 0

    f = pair.dir / "json"
    f.mkdir()
    n = opens(pair)
    t = run(pair, terminals, "shell", "--host", "laptop", "-d", str(f), "--attach", "--json")
    assert await t.rc() == 0
    assert b'"focus",' in t.seen and opens(pair) == n


async def test_new_attach_on_a_link_that_goes_after_the_session_is_made(pair, terminals):
    d = pair.dir / "gone"
    d.mkdir()
    wrap = (
        "import os, signal, sys, time; from shiftlead import cli; real = cli._attach\n"
        "def later(*a):\n"
        f"    os.kill({pair.node.proc.pid}, signal.SIGKILL); time.sleep(2); return real(*a)\n"
        "cli._attach = later; sys.exit(cli.main())"
    )
    t = run(pair, terminals, argv=[sys.executable, "-c", wrap, "shell", "--host", "laptop", "-d", str(d), "--attach"])
    assert await t.rc() == 1
    assert b"laptop is not linked: " in t.seen and b". Run it again when it is" in t.seen
    assert pair.tmux("list-sessions").count("ao-") == 1  # the session stays


# -- a container node's session, never over the link ----------------------------------------------------------------


def _container(monkeypatch, reach, up, runtime=None):
    """`_attach` of box1's session, its record as `get` would answer."""
    ran: list = []
    monkeypatch.setattr(containers, "container_nodes", lambda: {"box1": None})
    monkeypatch.setattr(hosts, "nodes", lambda: {"box1": {"runtime": runtime} if runtime else {}})
    monkeypatch.setattr(termfocus, "focus", lambda *a, **kw: pytest.fail("opened over the link"))
    monkeypatch.setattr(cli.subprocess, "call", lambda argv, env=None: ran.append((argv, env)) or 0)
    record = {"id": "ao-x@box1", "host": "box1", "host_link": {"up": up, "why": "no frame for 45 s", "reach": reach}}
    return cli._attach(argparse.Namespace(json=False), "ao-x@box1", record), ran


@pytest.mark.parametrize(
    "up, runtime, words",
    [
        (False, None, "box1 is not linked: no frame for 45 s"),
        (True, None, "the home has not found box1's container yet"),
        (True, "sbx", "the home has not found box1's sandbox yet"),
    ],
)
def test_a_container_node_with_no_reach_is_refused_in_words(monkeypatch, capsys, up, runtime, words):
    rc, ran = _container(monkeypatch, {}, up, runtime)
    assert rc == 1 and ran == []
    assert words in capsys.readouterr().err


def test_a_reach_with_no_container_runs_what_the_function_gives(monkeypatch):
    road = containers.TerminalRoad(["sbx", "exec", "-it", "box1"], ["sbx", "exec", "box1"], {"A": "1"})
    monkeypatch.setattr(containers, "terminal_road", lambda reach: road)
    rc, ran = _container(monkeypatch, {"runtime": "sbx"}, True, "sbx")
    assert rc == 0
    argv, env = ran[0]
    assert argv[:4] == road.attach and argv[-1] == "=ao-x:" and env == {"A": "1"}


# -- Copy tmux command (§4.5a *more ▾*) -----------------------------------------------------------------------------


def test_the_menus_copy_ao_focus_for_another_hosts_session_and_tmux_attach_for_the_homes(monkeypatch):
    monkeypatch.setattr(common, "host_name", lambda: "kmaster")
    assert common.attach_command({"id": "ao-a", "host": "kmaster"}) == "tmux attach -t ao-a"
    assert common.attach_command({"id": "ao-a"}) == "tmux attach -t ao-a"
    assert common.attach_command({"id": "ao-a@laptop", "host": "laptop"}) == "ao focus ao-a@laptop"
    assert common.attach_command({"id": "ao-a", "host": "box1"}) == "ao focus ao-a@box1"
    templates = Path(common.__file__).parent / "templates"
    for name in ("card.html", "focus.html"):
        text = (templates / name).read_text()
        assert 'data-copy="{{ attach_command(s) }}"' in text and "tmux attach -t" not in text
