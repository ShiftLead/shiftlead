"""A session the machine ended (design §4.2 *A session the machine ended*, §4.5 row 5 (b), §6 rule 1; TD-2641, built
by TD-2818): tmux's dead signal and time on the pane list, the `signal` ending `_observe` writes and what it replaces,
the settle wait on a dead pane with neither status nor signal, the kernel's OOM line matched to a pane, and
`machine_ended`."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks, wait_state

from sessionorc import agent_common, killed
from sessionorc.agent import RESTART_CEILING
from sessionorc.client import LocalClient
from sessionorc.models import Session
from sessionorc.tmux import _FIELDS, PaneInfo, _parse_panes

SHELL = ["bash", "--norc", "--noprofile"]
DIED = 1796798342  # 2026-12-08, a dead time as tmux prints it


def _line(dead: str, status: str, sig: str, died: str, title: str = "t\twith a tab") -> str:
    head = ["ao-x-1", "1796790000", "claude", "4242", dead, status, "0", "0", "/dev/pts/3", "%7", "0", "1796798000"]
    return "\t".join([*head, sig, died, title])


@pytest.mark.unit
def test_the_pane_list_reads_the_dead_signal_and_time_on_3_5_and_none_on_3_2():
    """tmux 3.3 and later print `#{pane_dead_signal}` and `#{pane_dead_time}`; 3.2 prints both empty, and a pane
    that is not dead reads neither whatever is printed. The title stays last, a tab in it kept."""
    assert _FIELDS == 15
    [p] = _parse_panes(_line("1", "", "9", str(DIED)), "ao-")
    assert (p.dead, p.dead_status, p.dead_signal, p.dead_time) == (True, None, 9, DIED)
    assert p.title == "t\twith a tab" and p.activity == 1796798000 and p.pane_pid == 4242
    [p] = _parse_panes(_line("1", "3", "", str(DIED)), "ao-")
    assert (p.dead_status, p.dead_signal, p.dead_time) == (3, None, DIED)
    [p] = _parse_panes(_line("1", "", "", ""), "ao-")  # 3.2's shape: dead, and neither
    assert (p.dead, p.dead_status, p.dead_signal, p.dead_time) == (True, None, None, None)
    [p] = _parse_panes(_line("0", "", "9", str(DIED)), "ao-")
    assert (p.dead, p.dead_signal, p.dead_time) == (False, None, None)


def _pane(sid: str, *, status=None, sig=None, died=DIED, pid=4242, created=1) -> PaneInfo:
    return PaneInfo(sid, created, "claude", pid, dead=True, dead_status=status, dead_signal=sig, dead_time=died)


def _rec(tmp_path, sid: str, state: str = "working", ended=None) -> Session:
    s = Session(id=sid, name=sid, kind="agent", dir=str(tmp_path), adapter="shell", state=state)
    s.ended = ended
    return s


def test_a_signal_ends_a_record_and_replaces_a_pane_or_tool_ending_never_a_kill(agent, tmp_path):
    now = datetime.now(UTC)
    at = killed.iso(DIED)
    live = _rec(tmp_path, "ao-x-live")
    agent._observe(live, _pane(live.id, sig=9), [], now, "2026-12-08T06:39:00Z")
    assert live.state == "exited" and live.confidence == "tick" and live.exit_code is None
    assert live.ended == {"how": "signal", "at": at, "signal": 9, "oom": "2026-12-08T06:39:00Z"}

    pane = _rec(tmp_path, "ao-x-pane", "exited", {"how": "pane", "at": "2026-12-08T06:00:00Z", "code": None})
    agent._observe(pane, _pane(pane.id, sig=15), [], now)
    assert pane.ended == {"how": "signal", "at": at, "signal": 15}

    tool = _rec(tmp_path, "ao-x-tool", "exited", {"how": "tool", "at": "2026-12-08T06:00:00Z", "reason": "other"})
    agent._observe(tool, _pane(tool.id, sig=9), [], now)
    assert tool.ended == {"how": "signal", "at": at, "signal": 9, "reason": "other"}

    kill = {"how": "kill", "at": "2026-12-08T06:00:00Z", "by": "person"}
    by_kill = _rec(tmp_path, "ao-x-kill", "exited", dict(kill))
    agent._observe(by_kill, _pane(by_kill.id, sig=1), [], now)
    assert by_kill.ended == kill

    # a record already `signal` keeps it: a later tick's OOM match or another signal changes nothing
    agent._observe(pane, _pane(pane.id, sig=9), [], now, "2026-12-08T06:39:00Z")
    assert pane.ended == {"how": "signal", "at": at, "signal": 15}

    # no dead time: the tick's own time
    nodate = _rec(tmp_path, "ao-x-nodate")
    agent._observe(nodate, _pane(nodate.id, sig=9, died=None), [], now)
    assert nodate.ended["how"] == "signal" and nodate.ended["at"]


def test_a_dead_pane_with_neither_status_nor_signal_waits_to_be_judged(agent, tmp_path, monkeypatch):
    """`DEAD_SETTLE` from when the agent first saw it dead, by id and pane creation: the record's state and ending
    stay as they were; a signal or a status inside the wait is read at once; past it, `{how: pane, code: null}`."""
    now = datetime.now(UTC)
    s = _rec(tmp_path, "ao-x-settle", "idle")
    agent._observe(s, _pane(s.id), [], now)
    agent._observe(s, _pane(s.id), [], now)
    assert s.state == "idle" and s.ended is None
    agent._observe(s, _pane(s.id, sig=9), [], now)  # the signal arrived inside the wait
    assert s.state == "exited" and s.ended["how"] == "signal"

    late = _rec(tmp_path, "ao-x-late", "working")
    agent._observe(late, _pane(late.id), [], now)
    assert late.state == "working"
    first = agent._dead_seen[(late.id, 1)]
    monkeypatch.setattr(time, "monotonic", lambda: first + agent_common.DEAD_SETTLE.total_seconds())
    agent._observe(late, _pane(late.id), [], now)
    assert late.state == "exited" and late.ended["how"] == "pane" and late.ended["code"] is None
    # a new pane under the same id (a later creation) waits again
    again = _rec(tmp_path, "ao-x-late", "working")
    agent._observe(again, _pane(again.id, created=2), [], now)
    assert again.state == "working"
    # a status is read at once, as before
    st = _rec(tmp_path, "ao-x-status", "working")
    agent._observe(st, _pane(st.id, status=3), [], now)
    assert st.state == "exited" and st.ended["code"] == 3


def _run(out: str = "", rc: int = 0, exc: Exception | None = None):
    seen = []

    def run(argv, **kw):
        seen.append((argv, kw))
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(argv, rc, out, "")

    return run, seen


@pytest.mark.unit
def test_the_kernel_line_matches_a_panes_pid_inside_its_window():
    def line(t: float, pid: int) -> str:
        return f"{t:.6f} host kernel: Memory cgroup out of memory: Killed process {pid} (claude) total-vm:1kB"

    panes = {"ao-a": (100, DIED), "ao-b": (200, DIED)}
    text = "\n".join(
        [
            line(DIED - 3, 100),  # a match
            line(DIED - 1, 999),  # a pid no pane has
            line(DIED - agent_common.OOM_MATCH - 1, 200),  # too long before the pane died
            line(DIED + 3, 200),  # too long after
            f"{DIED}.0 host kernel: oom-kill:constraint=CONSTRAINT_MEMCG,task=claude,pid=200",
        ]
    )
    assert killed.oom_matches(text, panes) == {"ao-a": killed.iso(DIED - 3)}
    assert killed.oom_matches(line(DIED + 2, 200), panes) == {"ao-b": killed.iso(DIED + 2)}
    assert killed.oom_window([DIED, DIED + 5]) == (DIED - agent_common.OOM_MATCH, DIED + 5 + 2)

    run, seen = _run(text)
    assert killed.oom_read(1, 2, run) == text
    argv, kw = seen[0]
    assert argv[:2] == ["journalctl", "-k"] and argv[-4:] == ["--since", "@1", "--until", "@2"]
    assert kw["timeout"] == agent_common.OOM_READ_S
    assert killed.oom_read(1, 2, _run(rc=1)[0]) is None  # no match: journalctl exits 1
    assert killed.oom_read(1, 2, _run(exc=subprocess.TimeoutExpired("journalctl", 5))[0]) is None
    assert killed.oom_read(1, 2, _run(exc=FileNotFoundError())[0]) is None


async def test_the_tick_reads_the_kernel_once_for_unjudged_sigkills(agent, tmp_path, monkeypatch, caplog):
    await park_ticks(agent)
    calls = []

    def read(since, until):
        calls.append((since, until))
        return f"{DIED - 1}.5 host kernel: Out of memory: Killed process 100 (claude)"

    monkeypatch.setattr(killed, "oom_read", read)
    agent._oom_missed = False
    held = _rec(tmp_path, "ao-x-held", "exited", {"how": "signal", "at": "x", "signal": 9})
    agent.sessions[held.id] = held
    panes = {
        "ao-x-a": _pane("ao-x-a", sig=9, pid=100),
        "ao-x-b": _pane("ao-x-b", sig=9, pid=101),
        "ao-x-term": _pane("ao-x-term", sig=15, pid=102),  # not a SIGKILL: no read for it
        held.id: _pane(held.id, sig=9, pid=103),  # already judged
    }
    with caplog.at_level("INFO", logger="shiftlead.agent"):
        hits = await agent._oom_pass(panes)
        assert hits == {"ao-x-a": killed.iso(DIED - 1)}
        assert calls == [(DIED - agent_common.OOM_MATCH, DIED + 2)]
        assert await agent._oom_pass({"ao-x-b": panes["ao-x-b"]}) == {}
    misses = [r for r in caplog.records if "no kernel OOM line" in r.getMessage()]
    assert len(misses) == 1 and "ao-x-b" in misses[0].getMessage(), "a miss is logged once a run"
    assert await agent._oom_pass({"ao-x-term": panes["ao-x-term"]}) == {} and len(calls) == 2


async def test_a_kill_9_of_a_panes_process_reads_as_a_signal_ending(agent, tmp_path):
    """The real thing: a shell session whose process is sent SIGKILL is ended `signal` 9 at its dead time."""
    async with LocalClient() as c:
        s = await c.call("create", name="k9", dir=str(tmp_path), adapter="shell", argv=SHELL)
        await wait_state(c, s["id"], "idle")
        pid = agent.tmux.pane_pid(s["id"])
        os.kill(pid, signal.SIGKILL)
        got = await wait_state(c, s["id"], "exited")
        assert got["ended"]["how"] == "signal" and got["ended"]["signal"] == 9 and got["exit_code"] is None
        await c.call("remove", id=s["id"])


@pytest.mark.unit
def test_machine_ended_names_the_endings_nobody_asked_for():
    assert killed.machine_ended({"how": "gone", "at": "x"})
    assert killed.machine_ended({"how": "signal", "signal": 9})
    assert killed.machine_ended({"how": "signal", "signal": 15, "reason": "other"})
    for no in (
        {"how": "signal", "signal": 1},
        {"how": "signal", "signal": 2},
        {"how": "signal", "signal": 9, "reason": "prompt_input_exit"},
        {"how": "signal", "signal": 9, "reason": "logout"},
        {"how": "pane", "code": None},
        {"how": "kill", "by": "person"},
        {"how": "tool", "reason": "other"},
        None,
        "signal",
        {},
    ):
        assert not killed.machine_ended(no), no


async def _member(person, tmp_path, name="w"):
    return (
        await person.call(
            "create",
            name=name,
            dir=str(tmp_path),
            adapter="shell",
            argv=SHELL,
            unattended=True,
            supervised=True,
            prompt="the brief",
        )
    )["id"]


@pytest.mark.first_shape
@pytest.mark.integration
async def test_rule_one_restarts_a_signal_ended_member_and_counts_it_but_not_a_gone_one(agent, tmp_path):
    """§6 rule 1 reads `pane`, so a signal ending (its pane kept) is a crash to it, counted toward the ceiling; a
    `gone` member (its pane gone) is not restarted."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        sid = await _member(person, tmp_path)
        rec = agent.sessions[sid]
        rec.state, rec.pane, rec.exit_code = "exited", True, None
        rec.ended = {"how": "signal", "at": killed.iso(DIED), "signal": 9, "oom": killed.iso(DIED)}
        agent.store.save(rec)
        await agent._keep_running(now)
        assert agent.sessions[sid] is not rec and [r["why"] for r in agent.sessions[sid].restarts] == ["crash"]
        # at the ceiling, a signal ending is held as any crash
        new = agent.sessions[sid]
        new.state, new.pane = "exited", True
        new.ended = {"how": "signal", "at": killed.iso(DIED), "signal": 9}
        new.restarts = [
            {"at": killed.iso((now - timedelta(minutes=m)).timestamp()), "why": "crash"} for m in (30, 20, 10)
        ]
        agent.store.save(new)
        await agent._keep_running(now)
        assert agent.sessions[sid] is new and new.restart_ceiling["count"] == RESTART_CEILING

        gone_id = await _member(person, tmp_path, name="g")
        gone = agent.sessions[gone_id]
        gone.state, gone.pane = "exited", False
        gone.ended = {"how": "gone", "at": killed.iso(DIED), "found": killed.iso(DIED)}
        agent.store.save(gone)
        await agent._keep_running(now)
        assert agent.sessions[gone_id] is gone and not gone.restarts
        for x in (sid, gone_id):
            await person.call("kill", id=x)
