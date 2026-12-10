"""The status line's report (design §4.4 *A report*, *The person's own status line still shows*;
§4.3 `usage_report`; TD-233 slice 2, the adapter's half): `shiftlead-hook --statusline` reads the
limits Claude Code hands its status line, reports them as `usage_report` when a number moved or a
minute passed, and runs the status line the launch's layer displaced."""

from __future__ import annotations

import contextlib
import io
import json
import os
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from shiftlead import profiles
from shiftlead.adapters.claude_code import (
    context_file,
    displaced_status_line,
    hooks_settings,
    usage_report,
    write_hooks_file,
)
from shiftlead.adapters.claude_code import hook as hook_mod

R5 = 1790000000  # 2026-09-21T14:13:20Z
RW = 1790500000


def payload(five: float | None = 61.54, week: float | None = 30.2, work: int = 1200, sid: str = "u1") -> dict:
    limits = {}
    if five is not None:
        limits["five_hour"] = {"used_percentage": five, "resets_at": R5}
    if week is not None:
        limits["seven_day"] = {"used_percentage": week, "resets_at": RW}
    p = {"session_id": sid, "cost": {"total_api_duration_ms": work, "total_cost_usd": 0.4}}
    if limits:
        p["rate_limits"] = limits
    return p


def test_usage_report_reads_the_two_windows_by_the_endpoints_labels():
    got = usage_report(payload())
    assert got == {
        "windows": [
            {"label": "5h", "pct": 61.5, "resets": "2026-09-21T14:13:20Z"},
            {"label": "week", "pct": 30.2, "resets": "2026-09-27T09:06:40Z"},
        ],
        "work": 1200,
        "sid": "u1",
    }
    assert [w["label"] for w in usage_report(payload(week=None))["windows"]] == ["5h"]  # a window may be absent
    # no `rate_limits` (an old client, a metered profile, before the first response): nothing
    assert usage_report(payload(five=None, week=None)) is None
    assert usage_report({"rate_limits": {"spend_limit": {"used_percentage": 3, "resets_at": R5}}}) is None
    assert usage_report({"rate_limits": {"five_hour": {"used_percentage": "61"}}}) is None
    odd = usage_report({"rate_limits": {"five_hour": {"used_percentage": 7, "resets_at": "soon"}}})
    assert odd == {"windows": [{"label": "5h", "pct": 7.0, "resets": None}], "work": None, "sid": None}


def test_the_layer_names_the_status_line_with_a_minutes_refresh(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    prof = profiles.Profile(name="p", config_dir=tmp_path / "cfg")
    sl = hooks_settings(prof, "/x y/shiftlead-hook")["statusLine"]
    assert sl == {"type": "command", "command": "'/x y/shiftlead-hook' --statusline", "refreshInterval": 60}
    assert hooks_settings(prof, padding=2)["statusLine"]["padding"] == 2
    # the displaced line's padding is carried into the layer, in a file of its own
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.json").write_text(
        json.dumps({"statusLine": {"type": "command", "command": "x", "padding": 3}})
    )
    f = write_hooks_file(prof, proj)
    assert f.name == "p+cadence+pad3.json" and json.loads(f.read_text())["statusLine"]["padding"] == 3
    plain = tmp_path / "plain"
    plain.mkdir()
    assert "padding" not in json.loads(write_hooks_file(prof, plain).read_text())["statusLine"]


def _line(d: Path, name: str, command: str) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps({"statusLine": {"type": "command", "command": command}}))


def test_the_displaced_status_line_is_the_directorys_before_the_profiles(tmp_path):
    proj, cfg = tmp_path / "proj", tmp_path / "cfg"
    proj.mkdir()
    assert displaced_status_line(proj, cfg) is None
    _line(cfg, "settings.json", "profile-line")
    assert displaced_status_line(proj, cfg)["command"] == "profile-line"
    _line(proj / ".claude", "settings.json", "project-line")
    assert displaced_status_line(proj, cfg)["command"] == "project-line"  # the project's, though the profile names one
    _line(proj / ".claude", "settings.local.json", "local-line")
    assert displaced_status_line(proj, cfg)["command"] == "local-line"
    # ours is never the displaced one — it would run itself — and an unreadable file names none
    _line(proj / ".claude", "settings.local.json", "/bin/shiftlead-hook --statusline")
    (proj / ".claude" / "settings.json").write_text("{not json")
    assert displaced_status_line(proj, cfg)["command"] == "profile-line"


def test_report_due_on_a_change_or_a_minute_and_fresh_on_new_work():
    rep = usage_report(payload())
    first = hook_mod.report_due(rep, None, now=1000.0)
    assert first == {"windows": rep["windows"], "fresh": True}
    last = {**rep, "sent": 1000.0}
    assert hook_mod.report_due(rep, last, now=1030.0) is None  # a redraw inside the minute: nothing
    again = hook_mod.report_due(rep, last, now=1061.0)
    assert again == {"windows": rep["windows"], "fresh": False}  # the minute passed, but no response since
    moved = usage_report(payload(five=62.0, work=1500))
    assert hook_mod.report_due(moved, last, now=1010.0)["fresh"] is True
    # a new process under the same name counts its API time from nothing again
    restarted = usage_report(payload(work=300, sid="u2"))
    assert hook_mod.report_due(restarted, {**last, "sent": 0.0}, now=1070.0)["fresh"] is True
    # and so does the same tool session resumed in a new process: its running total started over
    resumed = usage_report(payload(work=300))
    assert hook_mod.report_due(resumed, {**last, "sent": 0.0}, now=1070.0)["fresh"] is True


def test_a_host_agent_that_does_not_answer_gets_one_report_a_refresh_backing_off(tmp_path, monkeypatch):
    """TD-2509: a report that timed out was remembered as nothing, so every redraw sent it again and a
    slow host agent got more reports for being slow. It is marked tried before it goes: a redraw while
    it waits sends nothing, and one that timed out holds the next back a refresh, doubling to four."""
    from shiftlead.adapters.claude_code import STATUSLINE_REFRESH

    monkeypatch.setattr(hook_mod, "last_report_file", lambda s: tmp_path / f"{s}.json")
    monkeypatch.setattr(hook_mod, "tried_file", lambda s: tmp_path / f"{s}.tried.json")
    sent: list[float] = []
    clock = {"now": 0.0}

    def no_answer(params, timeout, **k):
        sent.append(clock["now"])
        # a redraw while this one waits: the mark holds it back, whatever its numbers
        hook_mod.report_usage("ao-x-w1", payload(five=70.0, work=9000), clock["now"] + 5, timeout)
        raise TimeoutError("timed out")

    monkeypatch.setattr(hook_mod, "call_agent", no_answer)
    for i in range(0, 1200, 5):  # twenty minutes of redraws, every five seconds, each with a new number
        clock["now"] = 1000.0 + i
        with contextlib.suppress(TimeoutError):
            hook_mod.report_usage("ao-x-w1", payload(five=float(i % 100), work=1200 + i), clock["now"])
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert gaps and all(g >= STATUSLINE_REFRESH for g in gaps)  # never more than one a refresh
    assert gaps[:3] == [60, 120, 240] and set(gaps[3:]) == {4 * STATUSLINE_REFRESH}  # backing off, to four
    assert not (tmp_path / "ao-x-w1.json").exists()  # nothing was taken, so nothing is remembered as sent

    # answered at last: the mark goes, and the next report is owed by the ordinary rule again
    monkeypatch.setattr(hook_mod, "call_agent", lambda params, timeout, **k: sent.append(clock["now"]))
    clock["now"] = sent[-1] + 4 * STATUSLINE_REFRESH
    n = len(sent)
    hook_mod.report_usage("ao-x-w1", payload(), clock["now"])
    assert sent[-1] == clock["now"] and not (tmp_path / "ao-x-w1.tried.json").exists()
    assert json.loads((tmp_path / "ao-x-w1.json").read_text())["sent"] == clock["now"]
    hook_mod.report_usage("ao-x-w1", payload(five=12.0), clock["now"] + 1)  # a changed number goes at once
    assert len(sent) == n + 2


def test_a_report_never_reached_or_refused_leaves_no_mark(tmp_path, monkeypatch):
    """TD-2509: only a report that timed out backs off; one the host agent refused, or one with no host
    agent to reach, leaves nothing, so the next redraw tries again (design §4.4 *A report*)."""
    monkeypatch.setattr(hook_mod, "last_report_file", lambda s: tmp_path / f"{s}.json")
    monkeypatch.setattr(hook_mod, "tried_file", lambda s: tmp_path / f"{s}.tried.json")
    tries = []
    for err in (ConnectionRefusedError(), FileNotFoundError(), hook_mod.Refused("unreadable")):

        def fail(params, timeout, err=err, **k):
            tries.append(err)
            raise err

        monkeypatch.setattr(hook_mod, "call_agent", fail)
        with pytest.raises(type(err)):
            hook_mod.report_usage("ao-x-w1", payload(), 1000.0 + len(tries))
        assert not (tmp_path / "ao-x-w1.tried.json").exists()
    assert len(tries) == 3


def test_a_real_socket_that_never_answers_times_out_and_holds_the_next(home):
    """TD-2509, over a socket: a host agent that takes the connection and never replies."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(home / "agent.sock"))
    sock.listen(8)
    try:
        with pytest.raises(TimeoutError):
            hook_mod.report_usage("ao-x-w1", payload(), 1000.0, timeout=0.2)
        assert json.loads(hook_mod.tried_file("ao-x-w1").read_text()) == {"at": 1000.0, "tries": 1}
        hook_mod.report_usage("ao-x-w1", payload(five=80.0), 1030.0, timeout=0.2)  # held: returns at once
    finally:
        sock.close()


class FakeAgent:
    """A socket that answers every request with `{taken: true}` and keeps what it was sent; `lag`, a
    host agent whose loop is behind: it reads the request that long after the connection, and keeps
    whether the caller's pid was still there to be read (`alive`); `hold`, an event it waits on (up to
    `HOLD_MAX`) before it reads the request, so a test orders what it sees before the reply (TD-2497)."""

    HOLD_MAX = 30.0

    def __init__(self, path: Path, lag: float = 0.0, on_accept=None, hold: threading.Event | None = None):
        self.got: list[dict] = []
        self.lag = lag
        self.hold = hold
        self.on_accept = on_accept  # run as a connection is taken, before the lag (a tool's cancel, TD-1741)
        self.alive: list[bool] = []
        self.groups: list[int] = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(path))
        self.sock.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                if self.on_accept is not None:
                    self.on_accept()
                if self.lag or self.hold is not None:
                    pid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
                    # the caller's process group, field 5 of its stat, after the `(comm)` that may hold spaces
                    with contextlib.suppress(OSError, IndexError, ValueError):
                        self.groups.append(int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[2]))
                    if self.hold is not None:
                        self.hold.wait(self.HOLD_MAX)
                    time.sleep(self.lag)
                    self.alive.append(Path(f"/proc/{pid}").exists())
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                req = json.loads(buf)
                self.got.append(req)
                conn.sendall((json.dumps({"id": req["id"], "result": {"taken": True}}) + "\n").encode())


@pytest.fixture
def home(tmp_path, monkeypatch):
    # a unix socket path must stay short, and be this run's own: tmp_path's name is the test's, the same in
    # every run, so two runs at once on one machine bound one socket (TD-1942)
    with tempfile.TemporaryDirectory(prefix="aosl-", dir="/tmp") as d:
        h = Path(d)
        monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
        monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x-w1")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
        # in this process the report is sent inline: a fork of the test runner is no status line's
        monkeypatch.setattr(hook_mod, "aside", lambda fn, wait=hook_mod.REPORT_TIMEOUT: fn(hook_mod.REPORT_WAIT))
        yield h


def run_statusline(monkeypatch, capsys, p: dict | str, now: float) -> str:
    monkeypatch.setattr(hook_mod.sys, "stdin", io.StringIO(p if isinstance(p, str) else json.dumps(p)))
    monkeypatch.setattr(hook_mod.sys, "argv", ["shiftlead-hook", "--statusline"])
    monkeypatch.setattr(hook_mod.time, "time", lambda: now)
    assert hook_mod.main() == 0
    return capsys.readouterr().out


def test_the_command_reports_once_for_ten_redraws_and_prints_the_persons_line(home, tmp_path, monkeypatch, capsys):
    agent = FakeAgent(home / "agent.sock")
    proj = tmp_path / "proj"
    _line(proj / ".claude", "settings.json", "cat > seen.json; echo 'main · 61%'")
    p = {**payload(), "workspace": {"project_dir": str(proj), "current_dir": str(proj)}}
    outs = [run_statusline(monkeypatch, capsys, p, now=1000.0 + i * 5) for i in range(10)]
    assert outs == ["main · 61%\n"] * 10  # the person's own line, every redraw
    assert json.loads((proj / "seen.json").read_text())["session_id"] == "u1"  # handed the same stdin
    assert len(agent.got) == 1
    req = agent.got[0]
    assert req["method"] == "usage_report" and req["caller"] == "ao-x-w1"
    assert req["params"] == {"windows": usage_report(p)["windows"], "fresh": True}
    run_statusline(monkeypatch, capsys, {**p, "cost": {"total_api_duration_ms": 1900}}, now=1070.0)
    assert len(agent.got) == 2 and agent.got[1]["params"]["fresh"] is True


def test_no_limits_and_no_agent_break_nothing(home, tmp_path, monkeypatch, capsys):
    proj = tmp_path / "proj"
    _line(proj / ".claude", "settings.json", "echo mine")
    ws = {"workspace": {"project_dir": str(proj)}}
    # no host agent listening: the report is lost, the line still prints, and nothing is remembered
    assert run_statusline(monkeypatch, capsys, {**payload(), **ws}, now=1000.0) == "mine\n"
    assert not hook_mod.last_report_file("ao-x-w1").exists()
    assert not hook_mod.tried_file("ao-x-w1").exists()  # nor marked tried: the next redraw tries again
    agent = FakeAgent(home / "agent.sock")
    assert run_statusline(monkeypatch, capsys, {**payload(five=None, week=None), **ws}, now=1001.0) == "mine\n"
    assert agent.got == []  # a payload with no `rate_limits` reports nothing
    assert run_statusline(monkeypatch, capsys, "not json", now=1002.0) == ""  # no directory known, no line of ours
    # with no line displaced, it prints nothing at all
    plain = tmp_path / "plain"
    plain.mkdir()
    assert (
        run_statusline(monkeypatch, capsys, {**payload(), "workspace": {"project_dir": str(plain)}}, now=1003.0) == ""
    )
    assert len(agent.got) == 1


def test_the_command_keeps_the_reported_context_window_once_per_change(home, tmp_path, monkeypatch, capsys):
    """TD-295: the window and tokens the tool hands its status line are kept for the adapter's
    `context`, keyed by the tool's session id and stamped by the redraw that first saw them."""
    plain = tmp_path / "plain"
    plain.mkdir()
    use = {"input_tokens": 5, "cache_read_input_tokens": 100_000, "cache_creation_input_tokens": 0}
    cw = {"context_window_size": 200_000, "current_usage": use}
    p = {**payload(), "workspace": {"project_dir": str(plain)}, "context_window": cw}
    run_statusline(monkeypatch, capsys, p, now=R5)
    kept = json.loads(context_file("u1").read_text())
    assert kept == {"window": 200_000, "tokens": 100_005, "at": "2026-09-21T14:13:20.000Z"}
    run_statusline(monkeypatch, capsys, p, now=R5 + 30)  # a redraw: the first sighting's time stands
    assert json.loads(context_file("u1").read_text())["at"] == "2026-09-21T14:13:20.000Z"
    p["context_window"] = {**cw, "current_usage": {**use, "input_tokens": 9}}
    run_statusline(monkeypatch, capsys, p, now=R5 + 60)
    assert json.loads(context_file("u1").read_text())["tokens"] == 100_009


@pytest.mark.integration
def test_a_lagging_agent_still_finds_the_reporter_alive_and_the_line_does_not_wait(home, tmp_path):
    """TD-1589: a host agent whose loop lags past the status line's second (the minutes after a
    restart) read the caller's /proc entry after the reporter had given up and exited, and refused
    the report as *unknown* (`unreadable`). The report goes from a child that waits `REPORT_WAIT`, so
    the reader finds it alive, and the status line itself is back within its own second."""
    agent = FakeAgent(home / "agent.sock", lag=3.0)
    plain = tmp_path / "plain"
    plain.mkdir()
    p = {**payload(), "workspace": {"project_dir": str(plain)}}
    code = "import sys; from shiftlead.adapters.claude_code import hook; sys.argv[1:] = ['--statusline']; hook.main()"
    # pipes captured: `run` returns at their end too, so a child that kept one would hold it past the lag
    done = subprocess.run(
        [sys.executable, "-c", code], input=json.dumps(p), capture_output=True, text=True, check=True, timeout=20
    )
    # the line returned before the agent answered: read as the event, not a wall-clock bound, since the
    # interpreter's start and imports under a loaded full suite took most of the old 2.6s (TD-1731); the
    # agent answers `lag` after the child connects, past the status line's own REPORT_TIMEOUT wait
    assert agent.got == [], f"the status line waited for the agent's answer: {agent.got}"
    assert done.stdout == ""  # no line of the person's here, and nothing of the child's
    end = time.monotonic() + 20
    while time.monotonic() < end and not hook_mod.last_report_file("ao-x-w1").exists():
        time.sleep(0.05)
    assert agent.alive == [True]  # read after its lag, the caller was still there
    assert [r["method"] for r in agent.got] == ["usage_report"]
    assert hook_mod.last_report_file("ao-x-w1").exists()  # and, answered, the child remembered it


def test_the_reporter_outwaits_a_hooks_bound_and_never_overlaps_the_next_report():
    """TD-1696: with #3479 live, a running member's report was still refused as *unknown* (`unreadable`):
    the reporter had given up at a hook's five seconds before a lagging home read it. Its bound is
    longer than a hook's, and its three steps (connect, send, the reply) still end before the status
    line's next report is due, so a report is never sent after its successor (design §4.4 *A report*)."""
    from shiftlead.adapters.claude_code import STATUSLINE_REFRESH

    assert hook_mod.REPORT_WAIT > 5.0
    assert 3 * hook_mod.REPORT_WAIT < STATUSLINE_REFRESH


def test_the_reporter_child_hands_the_report_its_own_bound(tmp_path, monkeypatch):
    """TD-1704: the forked child, not the status line, sends the report, and it waits `REPORT_WAIT`
    for every step, not a hook's five seconds (TD-1696). The real `aside` runs its child's branch
    here: the fork answers 0, the child's descriptor moves are stubbed, and its exit is caught."""

    class Exited(Exception):
        pass

    def exit_(code):
        raise Exited(code)

    monkeypatch.setattr(hook_mod.os, "fork", lambda: 0)
    monkeypatch.setattr(hook_mod, "placed_by_cgroup", lambda: False)
    monkeypatch.setattr(hook_mod.os, "setpgid", lambda *a: None)
    monkeypatch.setattr(hook_mod.os, "open", lambda *a, **k: -1)
    monkeypatch.setattr(hook_mod.os, "dup2", lambda *a: None)
    monkeypatch.setattr(hook_mod.os, "closerange", lambda *a: None)
    monkeypatch.setattr(hook_mod.os, "_exit", exit_)
    monkeypatch.setattr(hook_mod, "last_report_file", lambda s: tmp_path / f"{s}.json")
    waits = []
    monkeypatch.setattr(hook_mod, "call_agent", lambda params, timeout, **k: waits.append(timeout))

    with pytest.raises(Exited):
        hook_mod.aside(lambda t: hook_mod.report_usage("ao-x-w1", payload(), time.time(), t), wait=0.5)
    assert waits == [hook_mod.REPORT_WAIT]


@pytest.mark.integration
def test_the_reporter_leaves_the_status_lines_group_and_holds_none_of_its_pipes(home, tmp_path):
    """TD-1682: the tool cancels a still-running status line by its process group, and waits on the
    pipes it handed it (design §4.4 *A report*). The reporter child leaves the group (`setpgid`), so a
    redraw's cancel does not kill it while the home lags, and closes every inherited pipe above the
    three it re-points (`closerange`), so the tool is not held until the home answers. The home holds
    its reply until the pipe's end is read: the order is the assert, not a duration, so a slow start
    on a loaded machine is no failure (TD-2497)."""
    release = threading.Event()
    agent = FakeAgent(home / "agent.sock", hold=release)
    plain = tmp_path / "plain"
    plain.mkdir()
    p = {**payload(), "workspace": {"project_dir": str(plain)}}
    # no pane cgroup of its own, wherever the suite runs: the child is the reporter (TD-1741)
    code = (
        "import sys; from shiftlead.adapters.claude_code import hook; hook.placed_by_cgroup = lambda: False; "
        "sys.argv[1:] = ['--statusline']; hook.main()"
    )
    extra_r, extra_w = os.pipe()  # a pipe above fd 2, as a tool might hand its status line
    try:
        line = subprocess.Popen(
            [sys.executable, "-c", code],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(extra_w,),
            process_group=0,  # the status line leads its own group, as the tool starts it
        )
        os.close(extra_w)
        line.communicate(json.dumps(p).encode(), timeout=FakeAgent.HOLD_MAX)
        with os.fdopen(extra_r, "rb") as r:
            extra_r = -1
            # a reporter that kept the write end holds it until it gives up on the home, which holds its
            # reply until `release`; bounded past that give-up, so this is no hang
            readable, _, _ = select.select([r], [], [], FakeAgent.HOLD_MAX)
            assert readable, "the pipe was still held while the home held its reply"
            assert r.read() == b""  # EOF: nobody holds the write end any more
    finally:
        release.set()
        if extra_r >= 0:
            os.close(extra_r)
    end = time.monotonic() + 8
    while time.monotonic() < end and not hook_mod.last_report_file("ao-x-w1").exists():
        time.sleep(0.05)
    assert [r["method"] for r in agent.got] == ["usage_report"]
    # the reporter took the reply the home sent only after the EOF: the pipe's end came while the reporter
    # still waited on the home, not when it gave up (`REPORT_WAIT`) and exited with the pipe
    assert hook_mod.last_report_file("ao-x-w1").exists(), "the reporter had given up before the home answered"
    assert agent.groups and agent.groups[0] != line.pid  # the reporter was in a group of its own, not the line's


def test_placed_by_cgroup_reads_a_panes_own_cgroup_and_nothing_else():
    """TD-1741: the reporter leaves the status line's tree only where the home places an orphan by
    the pane's own cgroup (design §4.8a): the installed home's `pane-<name>`, or a systemd tmux's
    `tmux-spawn-*.scope`. A shared cgroup, a v1-only host or no reading keeps it a descendant."""
    pane = "0::/system.slice/shiftlead-tmux.service/pane-ao-shiftlead-w1\n"
    assert hook_mod.placed_by_cgroup(pane)
    assert hook_mod.placed_by_cgroup("0::/user.slice/user@1000.service/tmux-spawn-1a2b.scope\n")
    assert not hook_mod.placed_by_cgroup("0::/system.slice/shiftlead-tmux.service\n")
    assert not hook_mod.placed_by_cgroup("0::/user.slice/user@1000.service/app.slice/tmux-spawn-1a2b\n")
    assert not hook_mod.placed_by_cgroup("12:pids:/pane-ao-x\n")  # a v1 line is not the unified one
    assert not hook_mod.placed_by_cgroup("")


def _tree(root: int) -> list[int]:
    """`root` and every process below it now, read from /proc by parent: what a tree kill reaches."""
    kids: dict[int, list[int]] = {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            with contextlib.suppress(OSError, IndexError, ValueError):
                ppid = int((d / "stat").read_text().rpartition(")")[2].split()[1])
                kids.setdefault(ppid, []).append(int(d.name))
    out, todo = [], [root]
    while todo:
        pid = todo.pop()
        out.append(pid)
        todo.extend(kids.get(pid, []))
    return out


@pytest.mark.integration
def test_the_reporter_survives_a_kill_of_the_status_lines_whole_tree(home, tmp_path):
    """TD-1741: the tool cancels a status line by killing its process tree, which reached the reporter
    although it had left the process group: the home found it gone at the first read, the connection
    0.0 s old. Where the pane's own cgroup places an orphan, the reporter is no descendant of the
    status line — the go-between exits at once — so a kill of the tree, the moment the reporter
    connects, leaves it to be read and answered."""
    killed: list[int] = []

    def cancel() -> None:  # the tool's cancel: every process under the status line, as it is now
        for pid in _tree(line.pid):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, 9)
                killed.append(pid)

    agent = FakeAgent(home / "agent.sock", lag=1.0, on_accept=cancel)
    plain = tmp_path / "plain"
    plain.mkdir()
    p = {**payload(), "workspace": {"project_dir": str(plain)}}
    code = (
        "import sys, time; from shiftlead.adapters.claude_code import hook; hook.placed_by_cgroup = lambda: True; "
        "sys.argv[1:] = ['--statusline']; hook.main(); time.sleep(5)"  # the line outlives the connect
    )
    line = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        process_group=0,
    )
    try:
        line.communicate(json.dumps(p).encode(), timeout=15)
    finally:
        with contextlib.suppress(ProcessLookupError):
            line.kill()
    end = time.monotonic() + 10
    while time.monotonic() < end and not hook_mod.last_report_file("ao-x-w1").exists():
        time.sleep(0.05)
    assert line.pid in killed  # the cancel landed on the status line while the reporter was connected
    assert agent.alive == [True]  # read after the kill, the reporter was still there
    assert [r["method"] for r in agent.got] == ["usage_report"]
    assert hook_mod.last_report_file("ao-x-w1").exists()  # answered, it remembered the report
