"""The terminal bridge's one entry, `sessionorc.terminal.serve` (design §4.6 *One bridge, two places*, *How a
terminal ended is one of three words*, TD-4446): against a real tmux on a private server it says `left`, `dead`
or `lost`; it runs everything behind the caller's prefix and environment; and it imports without `shiftlead` or
the `[ui]` extra, since a machine node is installed without them."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from conftest import kill_private_server, private_socket_name

from sessionorc import terminal
from sessionorc.tmux import Tmux

ROOT = Path(__file__).resolve().parents[1]
GRID = (80, 24)


@pytest.fixture
def sock():
    tmux = Tmux(socket_name=private_socket_name())
    name = tmux.socket_name
    for session in ("ao-t", "ao-other"):  # `ao-other` keeps the server up when `ao-t` is killed
        _tmux(name, "new-session", "-d", "-s", session, "-x", "80", "-y", "24", "sh", "-c", "echo DRAWN; sleep 600")
    try:
        yield name
    finally:
        kill_private_server(tmux)


def _tmux(sock: str, *args: str) -> str:
    return subprocess.run(
        ["tmux", "-L", sock, *args], capture_output=True, text=True, timeout=5, check=True
    ).stdout.strip()


class Client:
    """The far end of one `serve`: what it was sent, and what it says (None: it has gone)."""

    def __init__(self):
        self.bytes, self.texts = b"", []
        self.drew = asyncio.Event()
        self.says: asyncio.Queue = asyncio.Queue()

    async def send_bytes(self, data: bytes) -> None:
        self.bytes += data
        self.drew.set()

    async def send_text(self, text: str) -> None:
        self.texts.append(text)

    async def serve(self, session: str, **kw) -> terminal.Ending:
        return await terminal.serve(session, self.send_bytes, self.send_text, self.says.get, **{"grid": GRID, **kw})


def _ending_after(sock: str, act, session: str = "ao-t") -> terminal.Ending:
    """Attach, wait for the first byte, do `act(sock)`, and return how the terminal ended."""

    async def run():
        client = Client()
        task = asyncio.create_task(client.serve(session, socket_name=sock))
        await asyncio.wait_for(client.drew.wait(), 10)
        for _ in range(200):  # the server has to know the client before it can be detached or found
            if _tmux(sock, "list-clients", "-F", "#{client_pid}"):
                break
            await asyncio.sleep(0.02)
        act(sock)
        return await asyncio.wait_for(task, 10)

    return asyncio.run(run())


@pytest.mark.integration
@pytest.mark.parametrize(
    ("act", "word"),
    [
        pytest.param(lambda s: _tmux(s, "detach-client", "-s", "=ao-t:"), "left", id="detach"),
        pytest.param(lambda s: _tmux(s, "kill-session", "-t", "=ao-t:"), "left", id="session-killed"),
        pytest.param(lambda s: _tmux(s, "kill-server"), "dead", id="server-went"),
        pytest.param(
            lambda s: os.kill(int(_tmux(s, "list-clients", "-F", "#{client_pid}")), signal.SIGKILL),
            "lost",
            id="attach-killed",
        ),
    ],
)
def test_an_attached_terminal_ends_in_one_of_three_words(sock, act, word):
    ending = _ending_after(sock, act)
    assert ending.word == word, ending
    assert ending.why


@pytest.mark.integration
def test_a_session_that_is_not_there_is_dead(sock):
    async def run():
        return await asyncio.wait_for(Client().serve("ao-none", socket_name=sock), 10)

    assert asyncio.run(run()).word == "dead"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status", "drew", "word"),
    [(0, True, "left"), (0, False, "dead"), (1, True, "dead"), (None, True, "lost"), (None, False, "dead")],
)
def test_the_word_is_the_exit_code_and_whether_it_drew(status, drew, word):
    assert terminal.how_it_ended(status, drew).word == word


@pytest.mark.integration
def test_the_attach_and_every_command_run_behind_the_prefix_in_its_environment(sock, tmp_path):
    log, prefix = tmp_path / "ran", tmp_path / "prefix"
    prefix.write_text(f'#!/bin/sh\necho "$AO_T|$*" >> {log}\n[ "$1" = -it ] && shift\nexec "$@"\n')
    prefix.chmod(0o755)

    async def run():
        client = Client()
        task = asyncio.create_task(
            client.serve("ao-t", socket_name=sock, inside=[str(prefix), "-it"], env={**os.environ, "AO_T": "there"})
        )
        await asyncio.wait_for(client.drew.wait(), 10)
        await client.says.put({"scroll": "up"})
        await client.says.put(None)
        await asyncio.wait_for(task, 10)

    asyncio.run(run())
    ran = log.read_text().splitlines()
    assert all(line.startswith("there|") for line in ran), ran
    assert [line for line in ran if " attach " in line] == [f"there|-it tmux -L {sock} -T hyperlinks attach -t =ao-t:"]
    # the commands beside the attach have no terminal to give the prefix
    others = [line for line in ran if " attach " not in line]
    assert others and all(line.startswith("there|tmux ") for line in others), ran
    assert any("copy-mode" in line for line in others), ran


@pytest.mark.integration
def test_the_queues_bounds_are_the_callers(sock, monkeypatch):
    made: list[terminal.PtySession] = []

    class Seen(terminal.PtySession):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(terminal, "PtySession", Seen)

    async def run():
        for bounds in ({"queue_high": 64 * 1024, "queue_low": 1024}, {}):
            client = Client()
            await client.says.put(None)
            await asyncio.wait_for(client.serve("ao-t", socket_name=sock, **bounds), 10)

    asyncio.run(run())
    assert [(p._high, p._low) for p in made] == [(64 * 1024, 1024), (1 << 20, 1 << 18)]


@pytest.mark.unit
def test_a_command_that_cannot_run_says_so_to_the_client_and_is_lost():
    async def run():
        client = Client()
        ending = await asyncio.wait_for(client.serve("ao-t", inside=["/nonexistent/docker"]), 10)
        return client.bytes, ending

    said, ending = asyncio.run(run())
    assert ending.word == "lost" and b"could not attach a terminal" in said, (ending, said)


# the `[ui]` extra's distributions by the names they are imported under
IMPORTED_AS = {"python-multipart": ("multipart", "python_multipart")}


@pytest.mark.integration
def test_the_bridge_imports_without_shiftlead_or_the_ui_extra():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    name = lambda requirement: requirement.split(">")[0].split("=")[0].strip()  # noqa: E731
    assert "ptyprocess" in map(name, project["dependencies"]), "a node may be installed without the extra"
    extra = [name(r) for r in project["optional-dependencies"]["ui"]]
    blocked = ["shiftlead", *(m for d in extra for m in IMPORTED_AS.get(d, (d,)))]
    script = f"""
import sys
BLOCKED = {blocked!r}
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError("blocked: " + name)
sys.meta_path.insert(0, Block())
import sessionorc.terminal
assert not [m for m in sys.modules if m.split(".")[0] in BLOCKED]
"""
    got = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert got.returncode == 0, got.stderr
