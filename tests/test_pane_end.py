"""What a session started ends with its pane (design §4.1, TD-2871, TD-2932): each pane's cgroup directory
`pane-<tmux name>.<pane pid>` has a verdict written by the create, the tick and a mode flip alone, and a directory
gone for `PANE_GONE_GRACE` whose verdict is `ends: true` is ended. A fake cgroup root, a fake pane read and a
scratch home; the record a name has when the end comes is never read."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import subprocess
from types import SimpleNamespace

import pytest
from conftest import park_ticks, private_socket_name
from test_identity import P

from sessionorc import agent_panes, identity, paths
from sessionorc.agent import HostAgent
from sessionorc.agent_panes import PaneEndMixin, pane_ends
from sessionorc.client import LocalClient
from sessionorc.tmux import PaneInfo, Tmux

SYSTEM = "/system.slice/shiftlead-tmux.service"
USER = "/user.slice/user-1000.slice/user@1000.service/app.slice/shiftlead-agent.service"
GRACE = identity.PANE_GONE_GRACE


class Procs:
    """pid → the cgroup it runs in; a pid absent is not running."""

    def __init__(self) -> None:
        self.running: dict[int, str] = {50: SYSTEM}
        self.comms: dict[int, str] = {}

    def stat(self, pid: int):
        return P(pid, 1, pid) if pid in self.running else None

    def cgroup(self, pid: int) -> str | None:
        return self.running.get(pid)

    def comm(self, pid: int) -> str | None:
        return self.comms.get(pid)


class FakeTmux:
    def __init__(self) -> None:
        self.panes: list[PaneInfo] = []
        self.fail = False
        self.raises = False  # a read that times out: `Tmux.run` raises `TimeoutExpired`
        self.during = None  # run inside the read, as a create landing while it is out would

    def server_pid(self) -> int:
        return 50

    def every_pane(self) -> list[PaneInfo] | None:
        if self.during:
            self.during()
        if self.raises:
            raise subprocess.TimeoutExpired(["tmux", "list-panes", "-a"], 15)
        return None if self.fail else list(self.panes)

    def pane_pid(self, name: str) -> int | None:
        """As real tmux's `display-message #{pane_pid}`: the pane's pid, dead (remain-on-exit) or alive."""
        return next((p.pane_pid for p in self.panes if p.session == name), None)


class Harness(PaneEndMixin):
    def __init__(self, root, proc: Procs, tmux: FakeTmux) -> None:
        self.cgroup_root = str(root)
        self.proc = proc
        self.tmux = tmux
        self.sessions: dict[str, SimpleNamespace] = {}
        self._starting: set[str] = set()
        self.base = root / SYSTEM.strip("/")
        self.base.mkdir(parents=True, exist_ok=True)


def rec(sid: str, *, unattended: bool, adapter: str = "claude-code", kind: str = "interactive") -> SimpleNamespace:
    return SimpleNamespace(id=sid, kind=kind, unattended=unattended, adapter=adapter)


def pane(name: str, pid: int, *, dead: bool = False, window: int = 0, index: int = 0) -> PaneInfo:
    return PaneInfo(name, 0, "", pid, dead, 0 if dead else None, window, index)


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(agent_panes, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


@pytest.fixture
def h(tmp_path, monkeypatch, clock):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    return Harness(tmp_path / "cg", Procs(), FakeTmux())


def start(h: Harness, name: str, pid: int, *leftovers: int, record=None, kill_file: bool = True) -> str:
    """A pane up: its directory with the pane's pid and what it started, the pane listed and running in it."""
    d = h.base / identity.pane_dir_name(name, pid)
    d.mkdir()
    (d / "cgroup.procs").write_text("".join(f"{p}\n" for p in (pid, *leftovers)))
    if kill_file:
        (d / "cgroup.kill").write_text("0\n")
    h.proc.running[pid] = f"{SYSTEM}/{d.name}"
    for p in leftovers:
        h.proc.running[p] = f"{SYSTEM}/{d.name}"
    h.tmux.panes.append(pane(name, pid))
    if record is not None:
        h.sessions[name] = record
    return d.name


def kill(h: Harness, name: str, pid: int, *, still_running: bool = False) -> None:
    """`kill-session`: the pane leaves the list; its own process stops, unless its tool is still running its last
    hooks. What it started runs on."""
    h.tmux.panes = [p for p in h.tmux.panes if not (p.session == name and p.pane_pid == pid)]
    d = h.base / identity.pane_dir_name(name, pid)
    if not still_running:
        h.proc.running.pop(pid, None)
        procs = [p for p in (d / "cgroup.procs").read_text().split() if int(p) != pid]
        (d / "cgroup.procs").write_text("".join(f"{p}\n" for p in procs))


def stop(h: Harness, name: str, pid: int) -> None:
    kill(h, name, pid)


def ended(h: Harness, dirname: str) -> bool:
    return (h.base / dirname / "cgroup.kill").read_text() == "1\n"


async def tick(h: Harness, clock, advance: float = 0.0) -> None:
    clock[0] += advance
    await h._pane_end_pass()


async def past_grace(h: Harness, clock) -> None:
    for _ in range(3):
        await tick(h, clock, GRACE / 2 + 0.1)


def verdicts(h: Harness) -> dict[str, bool]:
    return h._pane_verdicts_read()


# -- the verdict -------------------------------------------------------------------------------------------------


def test_only_an_unattended_agent_sessions_pane_ends():
    assert pane_ends("interactive", True, "claude-code", "ao-x")
    assert not pane_ends("interactive", False, "claude-code", "ao-x")  # the person drives it
    assert not pane_ends("interactive", True, "shell", "ao-x")  # an unattended shell, as a create allows
    assert not pane_ends("command", True, "claude-code", "ao-x")  # a `kind: command` run
    assert not pane_ends("interactive", True, "claude-code", "ao--tools-x")  # a tools shell


def test_the_directory_name_carries_the_pane_pid():
    assert identity.pane_dir_name("ao-x", 41234) == "pane-ao-x.41234"
    assert identity.parse_pane_dir("pane-ao-x.41234") == ("ao-x", 41234)
    assert identity.parse_pane_dir("pane-ao-x") == ("ao-x", None)  # the old form
    assert identity.parse_pane_dir("tmux-spawn-1.scope") is None


# -- the every-pane read -----------------------------------------------------------------------------------------


def _fake_run(answers):
    def run(*args, check=True, input=None):
        rc, out = answers[args[0]]
        return subprocess.CompletedProcess(args, rc, out, "")

    return run


def test_a_live_server_with_no_session_reads_as_empty_and_a_failure_as_unknown(monkeypatch):
    t = Tmux(socket_name="unused")
    line = "mine\t0\tbash\t77\t0\t\t0\t0\t/dev/pts/1\t%1\t0\t0\t\t\ttitle\n"
    monkeypatch.setattr(t, "run", _fake_run({"list-panes": (0, line), "list-sessions": (0, "")}))
    got = t.every_pane()
    assert [(p.session, p.pane_pid) for p in got] == [("mine", 77)], "any name, never filtered by `ao-`"
    # tmux 3.5a on a live server whose last session ended: `list-panes -a` exits 1, `list-sessions` 0 and empty
    monkeypatch.setattr(t, "run", _fake_run({"list-panes": (1, ""), "list-sessions": (0, "")}))
    assert t.every_pane() == []
    monkeypatch.setattr(t, "run", _fake_run({"list-panes": (1, ""), "list-sessions": (1, "")}))  # no server
    assert t.every_pane() is None
    monkeypatch.setattr(t, "run", _fake_run({"list-panes": (1, ""), "list-sessions": (0, "ao-x\n")}))
    assert t.every_pane() is None, "a session listed while the pane read failed is unknown, never empty"


def test_the_every_pane_read_on_a_real_server():
    t = Tmux(socket_name=private_socket_name())
    try:
        assert t.every_pane() is None  # no server
        t.run("new-session", "-d", "-s", "mine", "sleep 60")
        t.run("split-window", "-t", "=mine:", "-b", "sleep 60")  # a split placed before the first pane
        got = t.every_pane()
        assert got is not None and len(got) == 2 and {p.session for p in got} == {"mine"}
        assert t.list_panes() == [], "the agent's own read keeps its `ao-` filter"
    finally:
        t.run("kill-server", check=False)


# -- when it ends ------------------------------------------------------------------------------------------------


async def test_a_gone_unattended_panes_tree_ends_after_the_grace_and_not_before(h, clock, caplog):
    d = start(h, "ao-grind", 41234, 300, 301, 302, 303, record=rec("ao-grind", unattended=True))
    h.proc.comms.update({300: "python3", 301: "pytest", 302: "pytest", 303: "sleep"})
    await tick(h, clock)
    assert verdicts(h) == {d: True}
    kill(h, "ao-grind", 41234)
    await tick(h, clock)  # first seen gone
    await tick(h, clock, GRACE - 0.5)
    assert not ended(h, d), "a dying run's last hooks reach the host agent first"
    with caplog.at_level(logging.INFO, logger="shiftlead.agent"):
        await tick(h, clock, 1.0)
    assert ended(h, d)
    assert "ended what pane ao-grind (pid 41234) left: 4 processes (python3, pytest, pytest)" in caplog.text


async def test_a_live_panes_tree_is_never_ended(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await past_grace(h, clock)
    assert verdicts(h) == {d: True} and not ended(h, d)


async def test_a_failed_read_past_the_grace_ends_nothing(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100)
    await tick(h, clock)  # seen gone: marked
    h.tmux.fail = True
    await past_grace(h, clock)
    assert not ended(h, d)
    h.tmux.fail = False
    await tick(h, clock)  # the mark starts again here: the failed ticks cleared it
    assert not ended(h, d)
    await tick(h, clock, GRACE)
    assert ended(h, d)


async def test_a_read_that_raises_past_the_grace_ends_nothing(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100)
    await tick(h, clock)  # seen gone: marked
    h.tmux.raises = True
    for _ in range(3):
        with pytest.raises(subprocess.TimeoutExpired):
            await tick(h, clock, GRACE / 2 + 0.1)
    assert not ended(h, d)
    h.tmux.raises = False
    await tick(h, clock)  # the mark starts again here: the ticks that raised cleared it
    assert not ended(h, d)
    await tick(h, clock, GRACE)
    assert ended(h, d)


async def test_ticks_that_never_reach_the_pass_clear_the_marks(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    h._pane_tick_begun()
    await tick(h, clock)
    kill(h, "ao-x", 100)
    h._pane_tick_begun()
    await tick(h, clock)  # seen gone: marked
    for _ in range(3):
        clock[0] += GRACE / 2 + 0.1
        h._pane_tick_begun()  # the tick raises before its pass (`main_panes` timing out)
    h._pane_tick_begun()
    await tick(h, clock)  # the mark starts again here
    assert not ended(h, d)
    h._pane_tick_begun()
    await tick(h, clock, GRACE)
    assert ended(h, d)


async def test_a_failed_verdict_write_is_written_again_on_the_next_pass(h, clock, monkeypatch):
    r = rec("ao-x", unattended=True)
    d = start(h, "ao-x", 100, 300, record=r)
    await tick(h, clock)
    assert json.loads(paths.pane_cgroups_file().read_text()) == {d: {"ends": True}}
    real = os.replace

    def refused(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(agent_panes.os, "replace", refused)
    r.unattended = False
    h._pane_mode_interactive("ao-x")
    assert verdicts(h) == {d: False}
    assert json.loads(paths.pane_cgroups_file().read_text()) == {d: {"ends": True}}, "the write failed"
    monkeypatch.setattr(agent_panes.os, "replace", real)
    await tick(h, clock)  # nothing changed, yet the file is written again
    assert json.loads(paths.pane_cgroups_file().read_text()) == {d: {"ends": False}}
    again = Harness(h.base.parents[len(SYSTEM.strip("/").split("/")) - 1], h.proc, h.tmux)  # a restarted host agent
    kill(again, "ao-x", 100)
    await past_grace(again, clock)
    assert not ended(again, d)


@pytest.mark.parametrize("meanwhile", ["back", "restart"])
async def test_a_flip_to_unattended_writes_nothing_where_the_record_changed_while_it_read(h, clock, meanwhile):
    r = rec("ao-x", unattended=False)
    d = start(h, "ao-x", 100, 300, record=r)
    await tick(h, clock)
    r.unattended = True
    new = []

    def during_read() -> None:
        if meanwhile == "back":  # a switch back to interactive lands while the flip reads tmux
            r.unattended = False
            h._pane_mode_interactive("ao-x")
        else:  # a kill and an interactive create under the name
            kill(h, "ao-x", 100)
            h.sessions["ao-x"] = rec("ao-x", unattended=False)
            new.append(start(h, "ao-x", 200, 400))

    h.tmux.during = during_read
    await h._pane_mode_unattended(r)
    h.tmux.during = None
    assert all(v is False for v in verdicts(h).values())
    if meanwhile == "back":
        kill(h, "ao-x", 100)
        await past_grace(h, clock)
        assert not ended(h, d)
    else:
        kill(h, "ao-x", 200)
        await past_grace(h, clock)
        assert not ended(h, new[0])


async def test_a_server_with_no_session_left_ends_a_gone_unattended_tree(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100)
    assert h.tmux.panes == []  # what `every_pane` gives a live server with no session
    await past_grace(h, clock)
    assert ended(h, d)


async def test_a_renamed_session_and_a_split_before_the_agents_pane_keep_their_tree(h, clock):
    renamed = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    split = start(h, "ao-y", 200, 400, record=rec("ao-y", unattended=True))
    await tick(h, clock)
    h.tmux.panes = [pane("mine", 100), pane("ao-y", 999, index=0), pane("ao-y", 200, index=1)]
    h.proc.running[999] = SYSTEM
    await past_grace(h, clock)
    assert not ended(h, renamed) and not ended(h, split)


async def test_a_running_named_pid_keeps_its_tree_though_no_pane_lists_it(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100, still_running=True)  # its tool runs its last hooks
    await past_grace(h, clock)
    assert not ended(h, d)
    stop(h, "ao-x", 100)
    await past_grace(h, clock)
    assert ended(h, d)


async def test_a_dead_panes_tree_is_ended(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    stop(h, "ao-x", 100)
    h.tmux.panes = [pane("ao-x", 100, dead=True)]  # `remain-on-exit`: listed, with no process
    await past_grace(h, clock)
    assert ended(h, d)


async def test_a_restart_puts_the_new_pane_in_its_own_directory_while_the_old_one_ends(h, clock):
    old = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100)
    new = start(h, "ao-x", 200, record=rec("ao-x", unattended=True))
    await past_grace(h, clock)
    assert ended(h, old) and not ended(h, new)
    assert verdicts(h) == {old: True, new: True}


async def test_an_old_form_directory_and_one_with_no_verdict_are_never_ended(h, clock):
    legacy = h.base / "pane-ao-old"
    legacy.mkdir()
    (legacy / "cgroup.procs").write_text("300\n")
    (legacy / "cgroup.kill").write_text("0\n")
    unknown = start(h, "ao-x", 100, 301)  # no record, no verdict written by a create
    kill(h, "ao-x", 100)
    await past_grace(h, clock)
    assert (legacy / "cgroup.kill").read_text() == "0\n"
    assert not ended(h, unknown) and unknown not in verdicts(h)


async def test_a_missing_cgroup_kill_falls_back_to_the_pids(h, clock, monkeypatch):
    d = start(h, "ao-x", 100, 300, 301, record=rec("ao-x", unattended=True), kill_file=False)
    await tick(h, clock)
    kill(h, "ao-x", 100)
    killed: list[tuple[int, int]] = []
    procs = h.base / d / "cgroup.procs"

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        procs.write_text("".join(f"{p}\n" for p in procs.read_text().split() if int(p) != pid))

    monkeypatch.setattr(os, "kill", fake_kill)
    await past_grace(h, clock)
    assert sorted(killed) == [(300, 9), (301, 9)]


async def test_the_fallback_reads_the_pids_again_for_one_started_after_its_first_read(h, clock, monkeypatch):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True), kill_file=False)
    await tick(h, clock)
    kill(h, "ao-x", 100)
    killed: list[int] = []
    procs = h.base / d / "cgroup.procs"

    def fake_kill(pid, sig):
        killed.append(pid)
        left = [p for p in procs.read_text().split() if int(p) != pid]
        if pid == 300:
            left.append("302")  # 300 forked 302 before the kill landed: the first read never saw it
        procs.write_text("".join(f"{p}\n" for p in left))

    monkeypatch.setattr(os, "kill", fake_kill)
    await past_grace(h, clock)
    assert killed == [300, 302], "the fallback reads `cgroup.procs` again after its first pass of kills"


async def test_an_end_that_fails_is_tried_again_next_tick_while_another_still_ends(h, clock, monkeypatch, caplog):
    a = start(h, "ao-a", 100, 300, record=rec("ao-a", unattended=True))
    b = start(h, "ao-b", 101, 301, record=rec("ao-b", unattended=True))
    await tick(h, clock)
    kill(h, "ao-a", 100)
    kill(h, "ao-b", 101)
    await tick(h, clock)  # both seen gone: marked
    real = identity.end_pane_dir
    failed: list[str] = []

    def once(root, server, d):
        if d.dirname == a and not failed:
            failed.append(d.dirname)
            raise PermissionError("cgroup.kill: refused")
        real(root, server, d)

    monkeypatch.setattr(identity, "end_pane_dir", once)
    with caplog.at_level(logging.WARNING, logger="shiftlead.agent"):
        await tick(h, clock, GRACE)  # a's end fails: the pass goes on to b
    assert failed == [a] and not ended(h, a) and ended(h, b)
    assert "ending what pane ao-a (pid 100) left failed, tried again next tick" in caplog.text
    await tick(h, clock)  # its mark kept: no grace again
    assert ended(h, a)


async def test_a_verdicts_file_that_does_not_parse_is_no_verdicts(h, clock, caplog):
    paths.pane_cgroups_file().parent.mkdir(parents=True, exist_ok=True)
    paths.pane_cgroups_file().write_text('{"pane-ao-x.100": {"ends": tr')  # cut short by a crash mid-write
    d = start(h, "ao-x", 100, 300)  # no record: no tick writes a verdict for it
    kill(h, "ao-x", 100)
    with caplog.at_level(logging.WARNING, logger="shiftlead.agent"):
        await past_grace(h, clock)  # every pass runs, none raises
    assert not ended(h, d) and verdicts(h) == {}
    assert "the verdicts do not read" in caplog.text


def test_a_cgroup_procs_that_cannot_be_read_leaves_its_directory_out(tmp_path):
    base = tmp_path / SYSTEM.strip("/")
    good = base / identity.pane_dir_name("ao-x", 100)
    bad = base / identity.pane_dir_name("ao-y", 101)
    good.mkdir(parents=True)
    (good / "cgroup.procs").write_text("300\n")
    (bad / "cgroup.procs").mkdir(parents=True)  # opening it raises IsADirectoryError, an OSError
    assert identity.read_procs(str(bad)) is None, "unreadable is not empty"
    assert identity.read_procs(str(base / "pane-none")) == (), "no such file holds none"
    got = identity.pane_dirs(tmp_path, SYSTEM)
    assert [d.dirname for d in got] == [good.name]


async def test_a_placement_other_than_the_unit_does_nothing(h, clock):
    h.proc.running[50] = USER
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    h._pane_verdicts_set({d: True})
    kill(h, "ao-x", 100)
    await past_grace(h, clock)
    assert not ended(h, d)


async def test_the_sweep_takes_an_ended_directory_and_its_verdict(h, clock):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100)
    await past_grace(h, clock)
    assert ended(h, d)
    for f in (h.base / d).iterdir():  # the kernel empties it; a real cgroup's files go with its rmdir
        f.unlink()
    await tick(h, clock)
    assert not (h.base / d).exists() and d not in verdicts(h)


async def test_the_ticks_sweep_keeps_a_listed_panes_empty_directory_of_either_form(h, clock):
    """TD-3006: the sweep removes an empty `pane-*` directory whose pane is gone, of either form, and keeps an
    empty one whose pane is listed: a new-form one by its (name, pid), an old-form one by its name alone."""
    for d in ("pane-ao-live.100", "pane-ao-live", "pane-ao-gone.200", "pane-ao-gone"):
        (h.base / d).mkdir()
    h.tmux.panes.append(pane("ao-live", 100))
    h._pane_verdicts_set({"pane-ao-live.100": True, "pane-ao-gone.200": True})
    await tick(h, clock)
    assert sorted(p.name for p in h.base.iterdir()) == ["pane-ao-live", "pane-ao-live.100"]
    assert "pane-ao-gone.200" not in verdicts(h) and "pane-ao-live.100" in verdicts(h)


def test_a_creates_sweep_takes_the_verdict_of_each_directory_it_removes(h):
    """TD-3006: the create's own sweep removes an empty directory of a gone pane, and its entry leaves the
    verdicts' file with it, while one the sweep keeps keeps its own."""
    (h.base / "pane-ao-old.77").mkdir()  # empty, its pane gone: swept
    (h.base / "pane-ao-busy.78").mkdir()  # its pane gone but a process still in it: kept
    (h.base / "pane-ao-busy.78" / "cgroup.procs").write_text("300\n")
    h._pane_verdicts_set({"pane-ao-old.77": True, "pane-ao-busy.78": True})
    h.tmux.panes.append(pane("ao-new", 200))
    h.tmux.list_panes = lambda: list(h.tmux.panes)
    HostAgent._pane_cgroup_write(h, "ao-new", True)
    assert not (h.base / "pane-ao-old.77").exists()
    want = {"pane-ao-busy.78": True, "pane-ao-new.200": True}
    assert verdicts(h) == want
    on_disk = json.loads(paths.pane_cgroups_file().read_text())
    assert on_disk == {k: {"ends": v} for k, v in want.items()}


# -- whose leftovers end -----------------------------------------------------------------------------------------


async def test_an_interactive_runs_tree_is_kept_when_an_unattended_run_takes_its_name(h, clock):
    old = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=False))
    await tick(h, clock)
    assert verdicts(h) == {old: False}
    kill(h, "ao-x", 100)
    new = start(h, "ao-x", 200, record=rec("ao-x", unattended=True))
    await past_grace(h, clock)
    assert not ended(h, old) and verdicts(h) == {old: False, new: True}


async def test_an_unattended_runs_tree_ends_though_an_interactive_run_takes_its_name(h, clock):
    old = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    kill(h, "ao-x", 100)
    await tick(h, clock)
    start(h, "ao-x", 200, record=rec("ao-x", unattended=False))
    await tick(h, clock, 1.0)
    await past_grace(h, clock)
    assert ended(h, old)


@pytest.mark.parametrize("first", [False, True])
async def test_a_killed_pane_still_running_is_never_rewritten_by_the_next_holder(h, clock, first):
    """The old pane's pid still runs in its directory, its pane no longer listed, on the ticks the new record lands
    and after: an interactive run's tree is never ended, an unattended run's once that pid stops and the grace
    passes."""
    old = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=first))
    await tick(h, clock)
    kill(h, "ao-x", 100, still_running=True)
    h.sessions["ao-x"] = rec("ao-x", unattended=not first)  # `_name_holder` lets the name go at once
    await tick(h, clock)
    new = start(h, "ao-x", 200, record=h.sessions["ao-x"])
    await past_grace(h, clock)
    assert verdicts(h)[old] is first and verdicts(h)[new] is (not first)
    assert not ended(h, old)
    stop(h, "ao-x", 100)
    await past_grace(h, clock)
    assert ended(h, old) is first
    assert not ended(h, new)


async def test_a_tick_whose_read_is_out_while_a_create_lands_writes_nothing_for_that_name(h, clock):
    # a create between `_start` and its record: the new pane listed, the old holder's record still in place
    h.sessions["ao-x"] = rec("ao-x", unattended=False)
    h._starting.add("ao-x")
    new = start(h, "ao-x", 200)
    h._pane_verdicts_set({new: True})  # the create's own verdict
    await tick(h, clock)
    assert verdicts(h)[new] is True, "the old holder's verdict is never written over the create's"
    # the record replaced while the read was out: not the run the read saw
    h._starting.clear()
    other = start(h, "ao-y", 300, record=rec("ao-y", unattended=True))
    h.tmux.during = lambda: h.sessions.__setitem__("ao-y", rec("ao-y", unattended=False))
    await tick(h, clock)
    assert other not in verdicts(h)
    h.tmux.during = None
    await tick(h, clock)
    assert verdicts(h)[other] is False


@pytest.mark.parametrize(
    "name,record",
    [
        ("ao--tools-x", rec("ao--tools-x", unattended=True)),  # a tools shell
        ("ao-x", rec("ao-x", unattended=True, adapter="shell")),  # an unattended shell, as a create allows
        ("ao-x", rec("ao-x", unattended=True, kind="command")),  # a `kind: command` run
        ("ao-x", None),  # a name with no record
    ],
)
async def test_what_the_person_owns_is_never_ended(h, clock, name, record):
    d = start(h, name, 100, 300, record=record)
    await tick(h, clock)
    assert verdicts(h) == {d: False}
    kill(h, name, 100)
    await past_grace(h, clock)
    assert not ended(h, d)


async def test_a_session_flipped_to_interactive_while_its_pane_runs_is_never_ended(h, clock):
    r = rec("ao-x", unattended=True)
    d = start(h, "ao-x", 100, 300, record=r)
    await tick(h, clock)
    r.unattended = False
    h._pane_mode_interactive("ao-x")
    await tick(h, clock)
    kill(h, "ao-x", 100)
    await past_grace(h, clock)
    assert not ended(h, d)


async def test_flipped_to_interactive_then_killed_inside_one_tick_is_never_ended(h, clock):
    r = rec("ao-x", unattended=True)
    d = start(h, "ao-x", 100, 300, record=r)
    await tick(h, clock)
    r.unattended = False
    h._pane_mode_interactive("ao-x")  # with the flip, before any tick sees it
    kill(h, "ao-x", 100)
    await past_grace(h, clock)
    assert verdicts(h) == {d: False} and not ended(h, d)


async def test_a_flip_to_interactive_leaves_another_sessions_verdict_alone(h, clock):
    """A flip writes false for the directories of its own name only (§4.1, TD-3004): both killed before any tick
    rewrites a verdict, the other unattended session's leftovers still end."""
    r = rec("ao-x", unattended=True)
    d = start(h, "ao-x", 100, 300, record=r)
    other = start(h, "ao-y", 200, 400, record=rec("ao-y", unattended=True))
    await tick(h, clock)
    assert verdicts(h) == {d: True, other: True}
    r.unattended = False
    h._pane_mode_interactive("ao-x")
    assert verdicts(h) == {d: False, other: True}
    kill(h, "ao-x", 100)
    kill(h, "ao-y", 200)
    await past_grace(h, clock)
    assert not ended(h, d)
    assert ended(h, other)


async def test_flipped_to_unattended_then_killed_is_ended(h, clock):
    r = rec("ao-x", unattended=False)
    d = start(h, "ao-x", 100, 300, record=r)
    await tick(h, clock)
    r.unattended = True
    await h._pane_mode_unattended(r)
    kill(h, "ao-x", 100)
    await past_grace(h, clock)
    assert ended(h, d)


async def test_a_flip_to_unattended_on_a_dead_pane_ends_nothing(h, clock):
    """An interactive run's pane dead under remain-on-exit, its leftovers running: tmux still answers the dead pane's
    pid, but the flip writes true only for a pane tmux shows alive, so nothing it left is ended."""
    r = rec("ao-x", unattended=False)
    d = start(h, "ao-x", 100, 300, record=r)
    await tick(h, clock)
    h.tmux.panes = [pane("ao-x", 100, dead=True)]  # the program exited; the pane stays, dead
    h.proc.running.pop(100)
    (h.base / d / "cgroup.procs").write_text("300\n")
    await tick(h, clock)
    assert h.tmux.pane_pid("ao-x") == 100, "real tmux answers a dead pane's pid"
    r.unattended = True
    await h._pane_mode_unattended(r)
    assert verdicts(h) == {d: False}
    await past_grace(h, clock)
    assert not ended(h, d)


async def test_the_verdict_is_read_back_by_a_restarted_host_agent(h, clock, tmp_path):
    d = start(h, "ao-x", 100, 300, record=rec("ao-x", unattended=True))
    await tick(h, clock)
    assert json.loads(paths.pane_cgroups_file().read_text()) == {d: {"ends": True}}
    again = Harness(tmp_path / "cg", h.proc, h.tmux)  # a new agent on the same home, no record held yet
    kill(again, "ao-x", 100)
    await past_grace(again, clock)
    assert ended(again, d)


# -- through the host agent --------------------------------------------------------------------------------------


async def test_the_create_and_a_flip_write_the_verdict(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    root = tmp_path / "cgroup"
    (root / SYSTEM.strip("/")).mkdir(parents=True)
    agent.cgroup_root = str(root)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: SYSTEM)
    async with LocalClient() as c:
        a = await c.call(
            "create", name="a", dir=str(tmp_path), adapter="agentshell", unattended=True, argv=["sleep", "30"]
        )
        sh = await c.call("create", name="s", dir=str(tmp_path), adapter="shell", argv=["sleep", "30"])
        try:
            da = identity.pane_dir_name(a["id"], agent.tmux.pane_pid(a["id"]))
            ds = identity.pane_dir_name(sh["id"], agent.tmux.pane_pid(sh["id"]))
            assert agent._pane_verdicts_read() == {da: True, ds: False}
            await c.call("set_mode", id=a["id"], unattended=False)
            assert agent._pane_verdicts_read()[da] is False
            await c.call("set_mode", id=a["id"], unattended=True)
            assert agent._pane_verdicts_read()[da] is True
            on_disk = json.loads(paths.pane_cgroups_file().read_text())
            assert on_disk == {da: {"ends": True}, ds: {"ends": False}}
        finally:
            await c.call("kill", id=a["id"])
            await c.call("kill", id=sh["id"])


async def test_a_flip_to_unattended_on_an_exited_interactive_pane_writes_no_true(agent, tmp_path, monkeypatch):
    """Real tmux: an interactive run's program exits, its pane stays dead (remain-on-exit) and `display-message`
    still answers its pid; the flip to unattended leaves that directory's verdict false."""
    await park_ticks(agent)
    root = tmp_path / "cgroup"
    (root / SYSTEM.strip("/")).mkdir(parents=True)
    agent.cgroup_root = str(root)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: SYSTEM)
    async with LocalClient() as c:
        a = await c.call(
            "create", name="a", dir=str(tmp_path), adapter="agentshell", unattended=False, argv=["sleep", "1"]
        )
        try:
            pid = agent.tmux.pane_pid(a["id"])
            da = identity.pane_dir_name(a["id"], pid)
            assert (root / SYSTEM.strip("/") / da).is_dir(), "the create made the pane's directory"
            for _ in range(100):
                if any(p.session == a["id"] and p.dead for p in agent.tmux.every_pane() or ()):
                    break
                await asyncio.sleep(0.1)
            else:
                pytest.fail("the pane never died")
            assert agent.tmux.pane_pid(a["id"]) == pid, "tmux answers a dead pane's pid"
            await c.call("set_mode", id=a["id"], unattended=True)
            assert agent._pane_verdicts_read().get(da) is not True
        finally:
            await c.call("kill", id=a["id"])


async def _a_gone_unattended_pane(agent, tmp_path, monkeypatch, c) -> pathlib.Path:
    """Through the host agent, ticks parked: an unattended run on a fake cgroup root, its directory holding a
    leftover beside the pane's pid, then killed. Returns the directory; its `cgroup.kill` reads `1` once ended."""
    await park_ticks(agent)
    root = tmp_path / "cgroup"
    (root / SYSTEM.strip("/")).mkdir(parents=True)
    agent.cgroup_root = str(root)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: SYSTEM)
    a = await c.call("create", name="a", dir=str(tmp_path), adapter="agentshell", unattended=True, argv=["sleep", "30"])
    pid = agent.tmux.pane_pid(a["id"])
    d = root / SYSTEM.strip("/") / identity.pane_dir_name(a["id"], pid)
    assert agent._pane_verdicts_read() == {d.name: True}
    (d / "cgroup.procs").write_text(f"{pid}\n4194000\n")  # what the pane started, running on past it
    (d / "cgroup.kill").write_text("0\n")
    await c.call("kill", id=a["id"])
    return d


async def test_the_hosts_tick_ends_what_a_gone_unattended_pane_left(agent, tmp_path, monkeypatch, clock):
    """The tick runs the pass (TD-3003): a gone unattended pane's directory is ended by `agent.tick()` past the
    grace, and not before."""
    async with LocalClient() as c:
        d = await _a_gone_unattended_pane(agent, tmp_path, monkeypatch, c)
        await agent.tick()
        clock[0] += GRACE / 2
        await agent.tick()
        assert (d / "cgroup.kill").read_text() == "0\n", "not before the grace"
        clock[0] += GRACE / 2 + 0.1
        await agent.tick()
        assert (d / "cgroup.kill").read_text() == "1\n"


async def test_a_tick_that_raises_before_the_pass_starts_the_grace_again(agent, tmp_path, monkeypatch, clock):
    """A tick whose reading raises never reaches its pane pass (§4.4 *One step's fault is not the tick's*, TD-3443), so
    the gone marks are cleared at the next tick's head (§4.1 *When it ends*, TD-3003): the grace counts again from the
    first pass after it."""
    async with LocalClient() as c:
        d = await _a_gone_unattended_pane(agent, tmp_path, monkeypatch, c)
        await agent.tick()  # the directory is marked gone
        real = agent._read_sessions

        async def boom(*_a) -> None:
            raise RuntimeError("a tick's fault before its pane pass")

        agent._read_sessions = boom
        await agent.tick()
        agent._read_sessions = real
        clock[0] += GRACE + 1
        await agent.tick()  # past the first mark's grace, but the marks were cleared: marked again here
        assert (d / "cgroup.kill").read_text() == "0\n", "the grace started again"
        clock[0] += GRACE + 1
        await agent.tick()
        assert (d / "cgroup.kill").read_text() == "1\n"
