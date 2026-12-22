"""The sessions' bin and each pane's `PATH` (design §4.1 *The live copy's interpreters are on no pane's `PATH`, and on
no unit's*, TD-3344, TD-3345): `<home>/bin` holds the three scripts' links and nothing else, who writes it, and what a
pane finds by name."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest
from conftest import park_ticks, wait_for

from sessionorc import build, cadence, conventions, paths, sessionbin
from sessionorc.agent import HostAgent
from sessionorc.client import LocalClient

SCRIPT = "#!/bin/sh\nexit 0\n"
INTERPRETERS = ("python", "python3", "pip")


def _bin(d: Path, *names: str) -> Path:
    d.mkdir(parents=True)
    for n in names:
        (d / n).write_text(SCRIPT)
        (d / n).chmod(0o755)
    return d


def _runs_from(monkeypatch, beside: Path, venv: bool = True) -> None:
    """`sessionbin` as an agent run by `<beside>/python3` reads itself: from a venv, or a system Python."""
    prefix = str(beside.parent)
    fake = types.SimpleNamespace(
        executable=str(beside / "python3"), prefix=prefix, base_prefix="/base" if venv else prefix
    )
    monkeypatch.setattr(sessionbin, "sys", fake)


@pytest.fixture
def venv(tmp_path, monkeypatch) -> Path:
    """The `bin` of a venv the agent runs from: the three scripts, the interpreters, `pip` and a tool."""
    d = _bin(tmp_path / "venv" / "bin", *sessionbin.SESSION_BIN, *INTERPRETERS, "pytest")
    _runs_from(monkeypatch, d)
    return d


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """A scratch home: not the default path, and no install record."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "DEFAULT_HOME", tmp_path / "default")
    return tmp_path / "home"


def _links(home: Path) -> dict[str, str]:
    return {p.name: os.readlink(p) for p in (home / "bin").iterdir()}


def _agent_start() -> None:
    """The host agent's own step at its start, without a tick (a default home's would sweep real caches)."""
    HostAgent._write_session_bin(HostAgent.__new__(HostAgent))


# -- the directory ------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_bin_holds_the_three_links_and_nothing_else(home, venv):
    sessionbin.write()
    want = {n: str(venv / n) for n in ("ao", "agent-cadence", "shiftlead-hook")}
    assert _links(home) == want
    # a link pointed elsewhere, a file in a link's place, and strays of every kind
    (home / "bin" / "ao").unlink()
    (home / "bin" / "ao").symlink_to("/elsewhere/ao")
    (home / "bin" / "shiftlead-hook").unlink()
    (home / "bin" / "shiftlead-hook").write_text("x")
    (home / "bin" / "python3").symlink_to(venv / "python3")
    (home / "bin" / "pip").write_text("x")
    (home / "bin" / "d" / "e").mkdir(parents=True)
    sessionbin.write()
    assert _links(home) == want
    assert (venv / "python3").is_file(), "a stray link is removed, never what it names"
    (venv / "agent-cadence").unlink()  # an older build, without the script: no link
    sessionbin.write()
    assert sorted(_links(home)) == ["ao", "shiftlead-hook"]


@pytest.mark.unit
def test_a_bin_that_is_itself_a_link_never_empties_what_it_names(home, venv, tmp_path):
    other = _bin(tmp_path / "other", "claude")
    home.mkdir()
    (home / "bin").symlink_to(other)
    sessionbin.write()
    assert (other / "claude").is_file() and not (home / "bin").is_symlink()
    assert sorted(_links(home)) == sorted(sessionbin.SESSION_BIN)


# -- who writes it ------------------------------------------------------------------------------


def _record(home: Path, text: str) -> None:
    home.mkdir(exist_ok=True)
    (home / "installed.json").write_text(text)


@pytest.mark.unit
def test_an_agent_the_record_does_not_name_leaves_the_links(home, venv, tmp_path, monkeypatch):
    """The dev run's case: an agent from a worktree's `.venv` on the home another install's units serve."""
    for text in (json.dumps({"prefix": str(tmp_path / "live")}), "not json", "[]"):
        _record(home, text)
        (home / "bin").mkdir(exist_ok=True)
        (home / "bin" / "ao").symlink_to("/live/bin/ao")
        _agent_start()
        assert _links(home) == {"ao": "/live/bin/ao"}, text
        (home / "bin" / "ao").unlink()


@pytest.mark.unit
def test_an_agent_the_record_names_remakes_the_links(home, venv, tmp_path):
    (tmp_path / "by-link").symlink_to(venv.parent)  # compared resolved
    _record(home, json.dumps({"prefix": os.path.realpath(tmp_path / "by-link")}))
    (home / "bin").mkdir()
    (home / "bin" / "ao").symlink_to("/elsewhere/ao")
    (home / "bin" / "python3").symlink_to(venv / "python3")
    _agent_start()
    assert _links(home) == {n: str(venv / n) for n in sessionbin.SESSION_BIN}


@pytest.mark.unit
def test_with_no_record_only_a_home_that_is_not_the_default_is_written(home, venv, monkeypatch):
    _agent_start()
    assert sorted(_links(home)) == sorted(sessionbin.SESSION_BIN)
    default = paths.DEFAULT_HOME
    default.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(default))
    _agent_start()
    assert list(default.iterdir()) == []


@pytest.mark.unit
def test_a_bin_that_cannot_be_written_stops_no_start(home, venv, monkeypatch, caplog):
    def refuses():
        raise PermissionError("read-only")

    monkeypatch.setattr(sessionbin, "write", refuses)
    _agent_start()
    assert "could not be written: read-only" in caplog.text


@pytest.mark.unit
def test_the_record_is_written_only_by_a_build_with_a_commit(home, venv, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "info", lambda: {})
    assert not sessionbin.write_record() and sessionbin.record() is None
    monkeypatch.setattr(build, "info", lambda: {"commit": "c" * 40, "source": "/src"})
    assert sessionbin.write_record()
    rec = sessionbin.record()
    assert rec.pop("at") and rec == {"prefix": os.path.realpath(venv.parent), "commit": "c" * 40, "source": "/src"}
    before = (home / "installed.json").read_bytes()
    monkeypatch.setattr(build, "info", lambda: {})  # an editable install: the file stands
    assert not sessionbin.write_record() and (home / "installed.json").read_bytes() == before


# -- the launch's PATH --------------------------------------------------------------------------


@pytest.mark.unit
def test_the_path_puts_the_bin_first_and_drops_the_agents_own_directory(home, venv, tmp_path):
    sessionbin.write()
    (tmp_path / "alias").symlink_to(venv)
    b = str(home / "bin")
    assert sessionbin.path(f"/x:{venv}:{tmp_path / 'alias'}:{venv}/:{b}:/usr/bin::/bin") == f"{b}:/x:/usr/bin::/bin"
    assert sessionbin.path(None) == f"{b}:{os.defpath}"


@pytest.mark.unit
def test_an_agent_on_a_system_python_removes_nothing(home, tmp_path, monkeypatch):
    usr = _bin(tmp_path / "usr" / "bin", *sessionbin.SESSION_BIN, "python3")
    _runs_from(monkeypatch, usr, venv=False)
    sessionbin.write()
    assert sessionbin.path(f"{usr}:/bin") == f"{home / 'bin'}:{usr}:/bin"


@pytest.mark.unit
def test_the_directory_stays_until_every_script_is_answered_for(home, venv):
    """Read at each launch: no bin, a missing name, one that dangles or is not executable, each keeps it."""
    value, b = f"{venv}:/bin", home / "bin"
    assert sessionbin.path(value) == value, "no bin yet: nothing is put first either"
    for spoil in (
        lambda p: p.unlink(),
        lambda p: (p.unlink(), p.symlink_to("/gone/ao")),
        lambda p: (p.unlink(), p.symlink_to("/etc/hostname")),
    ):
        sessionbin.write()
        assert sessionbin.path(value) == f"{b}:/bin"
        spoil(b / "ao")
        assert sessionbin.path(value) == f"{b}:{value}"


# -- the panes ----------------------------------------------------------------------------------


async def _pane_path(agent, sid: str) -> str:
    """The `PATH` the pane's first process was started with: what the host agent set, before any rc file."""
    pid = await asyncio.to_thread(agent.tmux.pane_pid, sid)
    env: dict[str, str] = {}

    def started() -> bool:  # between tmux's fork and its exec the process still shows the server's environment
        raw = Path(f"/proc/{pid}/environ").read_text()
        env.update(e.split("=", 1) for e in raw.split("\0") if "=" in e)
        return env.get("SHIFTLEAD_SESSION") == sid

    assert await wait_for(started, timeout=5), "the pane's command never started"
    return env["PATH"]


def _finds(path: str, name: str) -> str:
    return subprocess.run(
        ["/bin/sh", "-c", f"command -v {name}"], env={"PATH": path}, capture_output=True, text=True, timeout=10
    ).stdout.strip()


async def _open(c, kind: str, d: Path) -> str:
    if kind == "tools":
        return (await c.call("tools_install", tool="claude-code"))["id"]
    adapter = {"agent": "agentshell", "shell": "shell"}[kind]
    return (await c.call("create", name="w", dir=str(d), adapter=adapter, argv=["bash", "--norc"]))["id"]


async def _pane(agent, kind: str, d: Path, server_path: str) -> str:
    await park_ticks(agent)
    await asyncio.to_thread(agent.tmux.run, "set-environment", "-g", "PATH", server_path)
    d.mkdir()
    async with LocalClient() as c:
        return await _pane_path(agent, await _open(c, kind, d))


@pytest.mark.integration
async def test_the_agents_start_writes_the_bin(agent):
    assert sorted(_links(paths.home())) == sorted(sessionbin.SESSION_BIN)


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["agent", "shell", "tools"])
async def test_a_pane_finds_the_three_scripts_and_no_live_interpreter(agent, venv, tmp_path, kind):
    sessionbin.write()
    b = paths.home() / "bin"
    path = await _pane(agent, kind, tmp_path / "w", f"{venv}:/usr/bin:/bin")
    assert path == f"{b}:/usr/bin:/bin"
    for name in INTERPRETERS:
        assert not _finds(path, name).startswith((str(venv), str(b))), name
    for name in sessionbin.SESSION_BIN:
        assert _finds(path, name) == str(b / name)


@pytest.mark.integration
async def test_a_container_nodes_pane_keeps_the_images_python(agent, venv, tmp_path):
    """The node agent's venv is on no `PATH` there (§4.4a): only the links go in front, which shadow no Python."""
    sessionbin.write()
    image = _bin(tmp_path / "image", "python3", "python")
    path = await _pane(agent, "shell", tmp_path / "w", f"{image}:/usr/bin:/bin")
    assert path == f"{paths.home() / 'bin'}:{image}:/usr/bin:/bin"
    assert [_finds(path, n) for n in ("python3", "python")] == [str(image / "python3"), str(image / "python")]


@pytest.mark.integration
@pytest.mark.parametrize("bin_", ["none", "dangles"])
async def test_a_pane_with_no_answering_bin_keeps_the_agents_directory(agent, venv, tmp_path, bin_):
    b = paths.home() / "bin"
    if bin_ == "none":  # the default home before its first record
        for p in b.iterdir():
            p.unlink()
        b.rmdir()
    else:
        sessionbin.write()
        (b / "ao").unlink()
        (b / "ao").symlink_to("/gone/ao")
    path = await _pane(agent, "shell", tmp_path / "w", f"{venv}:/usr/bin:/bin")
    assert str(venv) in path.split(":")
    for name in ("ao", "agent-cadence"):
        assert os.access(_finds(path, name), os.X_OK), name


# -- what the host agent runs as python3 --------------------------------------------------------


@pytest.mark.unit
def test_an_unpinned_repos_scripts_run_under_the_agents_own_interpreter(tmp_path, monkeypatch):
    """The conventions read, the precheck's argv and the merge gate's: the units' `python3` is the system's."""
    (tmp_path / "scripts").mkdir()
    for rel in (conventions.SCRIPT, cadence.SCRIPT, f"scripts/{cadence.PRECHECK_SCRIPT}"):
        (tmp_path / rel).write_text("")
    ran = []

    def run(argv, **kw):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 2, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    conventions.read(tmp_path)
    cadence.check(tmp_path, 7)
    (argv, _env), _why = cadence.precheck_script(tmp_path)
    got = [a for a in [*ran, argv] if a[0] != "git"]
    assert [a[0] for a in got] == [sys.executable] * 3
    assert [a[1] for a in got] == [conventions.SCRIPT, cadence.SCRIPT, f"scripts/{cadence.PRECHECK_SCRIPT}"]
    # the lines a person or a session types keep the word: they run on their own PATH
    assert cadence.precheck_typed(tmp_path, 7).startswith("python3 ")
    assert "python3 scripts/" in cadence.precheck_person(tmp_path, 7)
