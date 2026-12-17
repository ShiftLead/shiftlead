"""Design-promised paths the end-to-end tests do not reach: run log from the first byte, closed
sessions forgotten after their day, adoption of hand-started `ao-*` sessions, the offline hook
event queue, tail hygiene."""

import asyncio
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks, wait_for, wait_state

from sessionorc import paths
from sessionorc.agent import _clean
from sessionorc.client import AgentError, LocalClient

pytestmark = pytest.mark.integration


async def test_fast_exit_has_log_and_exit_code(agent, tmp_path):
    """Invariant 3: a command that exits at once still gets its run log and a recorded exit code."""
    async with LocalClient() as c:
        for i in range(5):
            s = await c.call(
                "create",
                name=f"fast{i}",
                dir=str(tmp_path),
                adapter="command",
                kind="command",
                argv=["sh", "-c", "echo first-byte; exit 4"],
            )
            assert s["id"] in [x["id"] for x in await c.call("list")]  # recorded, not leaked

        async def all_exited():
            return all(x["state"] == "exited" and x["exit_code"] == 4 for x in await c.call("list"))

        assert await wait_for(all_exited)
        for x in await c.call("list"):
            assert "first-byte" in Path(x["run_log"]).read_text()


async def test_forget_leaves_no_side_table_entry(agent, hookstub, tmp_path):
    async with LocalClient() as c:
        s = await c.call("create", name="side", dir=str(tmp_path), adapter="hookstub")
        await c.call("hook", session=s["id"], state="idle")
        assert await wait_for(lambda: s["id"] in agent._git_checked)  # a tick: git checked
        assert s["id"] in agent._last_hook
        await c.call("kill", id=s["id"])
        await wait_state(c, s["id"], "exited")
        await c.call("remove", id=s["id"])
        assert all(s["id"] not in d for d in (agent._last_hook, agent._git_checked, agent._pre_limited))


async def test_a_forget_during_the_git_read_leaves_no_git_key(agent, tmp_path, monkeypatch):
    """TD-463: the tick reads git off the loop; a record forgotten while that read runs gets no
    `_git_checked` key when it comes back (the CI flake of 2026-10-08 in the test above)."""
    from sessionorc import agent_tick

    forget = {}

    def forgotten_meanwhile(d):
        if forget:
            agent.sessions.pop(forget["id"], None)

    monkeypatch.setattr(agent_tick, "git_info", forgotten_meanwhile)  # before the create: no real read races it
    async with LocalClient() as c:
        s = await c.call("create", name="gitread", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        rec, forget["id"] = agent.sessions[s["id"]], s["id"]
        agent._git_checked.pop(s["id"], None)
        await agent._refresh_git(datetime.now(UTC) + timedelta(days=1))  # due, whatever the tick did
        assert s["id"] not in agent._git_checked
        agent.sessions[s["id"]] = rec  # back, so the pane is killed with it
        await c.call("kill", id=s["id"])


# what a wait on the tick's forget outlasts: one tmux call's own timeout (`Tmux.run`, 15 s), the slowest call a
# tick makes before its reconcile, with room for the reads beside it (TD-1229)
TICK_SLOWEST_WAIT = 20.0


def _tick_trace(agent, monkeypatch) -> dict[str, list[float]]:
    """When each tick began and each `_reconcile` ran, on the monotonic clock, so a forget that never came names
    whether the tick never reached the reconcile or the reconcile ran and kept the record (TD-1229)."""
    trace: dict[str, list[float]] = {"ticks": [], "reconciles": []}
    tick, reconcile = agent.tick, agent._reconcile

    async def traced_tick():
        trace["ticks"].append(time.monotonic())
        await tick()

    def traced_reconcile(*a, **kw):
        trace["reconciles"].append(time.monotonic())
        return reconcile(*a, **kw)

    monkeypatch.setattr(agent, "tick", traced_tick)
    monkeypatch.setattr(agent, "_reconcile", traced_reconcile)
    return trace


def _not_forgotten(agent, sid: str, closed: float, trace: dict[str, list[float]]) -> str:
    """What the tick did after the close, for a forget that never came (TD-1229, as TD-1218's `_unmarked`)."""
    rec = agent.sessions.get(sid)
    now = time.monotonic()

    def since(ts: list[float]) -> str:
        after = [round(t - closed, 2) for t in ts if t >= closed]
        if not after:
            last = f"last at {ts[-1] - closed:+.2f} s" if ts else "none at all"
            return f"none since the close ({last})"
        return f"{len(after)} after the close, at +{after[-5:]} s"

    return (
        f"not forgotten {now - closed:.1f} s after the close: state {rec and rec.state}, closed_at "
        f"{rec and rec.closed_at}, ticks begun {since(trace['ticks'])}, reconciles {since(trace['reconciles'])}"
    )


async def test_closed_sessions_are_forgotten_after_keep(agent, tmp_path, monkeypatch):
    monkeypatch.setattr("sessionorc.agent_common.CLOSED_KEEP", timedelta(seconds=0))
    trace = _tick_trace(agent, monkeypatch)
    async with LocalClient() as c, LocalClient() as sub:
        s = await c.call("create", name="c", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        await sub.call("subscribe")
        closed = time.monotonic()
        await c.call("close", id=s["id"])
        assert (await c.call("get", id=s["id"]))["state"] == "closed"

        async def gone():
            return all(x["id"] != s["id"] for x in await c.call("list"))

        assert await wait_for(gone, timeout=TICK_SLOWEST_WAIT), _not_forgotten(agent, s["id"], closed, trace)
        assert not (paths.sessions_dir() / f"{s['id']}.json").exists()
        # the tick's forget is announced to subscribers too (TD-009 routes every forget one way), by the push after
        # the tick ends, which a slow pass later in the same tick holds as long
        while (ev := json.loads(await asyncio.wait_for(sub._reader.readline(), TICK_SLOWEST_WAIT))).get(
            "event"
        ) != "gone":
            pass
        assert ev["id"] == s["id"]


async def test_hand_started_session_is_adopted(agent, tmp_path):
    """§4.1 *adopted* (TD-2617): the tick adopts a hand-started tmux session under the `ao-` prefix, as a shell named
    its id less the prefix; one under any other name is never adopted, and nothing offers to adopt it."""
    agent.tmux.new_session("byhand-y", str(tmp_path), ["bash", "--norc"], {})
    agent.tmux.new_session("ao-byhand-x", str(tmp_path), ["bash", "--norc"], {})
    async with LocalClient() as c:

        async def adopted():
            return any(x["id"] == "ao-byhand-x" and x["state"] == "idle" for x in await c.call("list"))

        assert await wait_for(adopted)
        s = await c.call("get", id="ao-byhand-x")
        assert s["adapter"] == "shell" and s["name"] == "byhand-x" and s["confidence"] == "scraped"
        assert all(x["name"] != "byhand-y" and "byhand-y" not in x["id"] for x in await c.call("list"))


async def test_offline_hook_events_are_drained(agent, hookstub, tmp_path):
    """A hook that could not reach the socket appends to events/; the next tick applies it."""
    async with LocalClient() as c:
        s = await c.call("create", name="q", dir=str(tmp_path), adapter="hookstub")
        agent.events.append(s["id"], {"state": "needs-you", "pending": {"kind": "question", "text": "pick 1-3"}})
        agent.events.append(s["id"], {"adapter_id": "uuid-1"})

        async def applied():
            x = await c.call("get", id=s["id"])
            return x["adapter_id"] == "uuid-1" and x["pending"] is not None and x["pending"]["text"] == "pick 1-3"

        assert await wait_for(applied)


async def test_a_queued_event_older_than_a_live_one_does_not_overwrite_its_state(agent, hookstub, tmp_path):
    """TD-169: a hook whose call timed out queues its event, stamped `at`; the next hook got through
    live, and the drain comes after it. The queued state is older than the live one, so it is
    skipped — its adapter id still counts — and a queued event newer than the last live one, or
    one queued before the stamp existed, still applies."""
    async with LocalClient() as c:
        s = await c.call("create", name="q2", dir=str(tmp_path), adapter="hookstub")
        before = time.time()
        await c.call("hook", session=s["id"], state="working")  # the UserPromptSubmit that got through
        agent.events.append(s["id"], {"state": "idle", "pending": None, "adapter_id": "uuid-2", "at": before})

        async def drained():
            return (await c.call("get", id=s["id"]))["adapter_id"] == "uuid-2"

        assert await wait_for(drained)
        assert (await c.call("get", id=s["id"]))["state"] == "working"
        # newer than the last live event: applied
        agent.events.append(s["id"], {"state": "idle", "pending": None, "at": time.time()})
        assert await wait_for(lambda: _state(c, s["id"], "idle"))
        # no stamp (queued by an older hook): applied as it always was
        await c.call("hook", session=s["id"], state="working")
        agent.events.append(s["id"], {"state": "idle", "pending": None})
        assert await wait_for(lambda: _state(c, s["id"], "idle"))


async def _state(c, sid, want):
    return (await c.call("get", id=sid))["state"] == want


async def test_fresh_session_not_judged_by_old_snapshot(agent, tmp_path):
    """A pane snapshot taken before a session existed must not flip it to exited."""
    from sessionorc.models import Session

    s = Session(id="ao-new-1", name="new", kind="interactive", adapter="shell", dir=str(tmp_path))
    agent.sessions[s.id] = s
    old_snapshot = datetime.now(UTC) - timedelta(seconds=1)
    agent._reconcile({}, {}, old_snapshot)
    assert agent.sessions[s.id].state != "exited"
    agent._reconcile({}, {}, datetime.now(UTC) + timedelta(seconds=30))
    assert agent.sessions[s.id].state == "exited"


def test_clean_strips_osc_csi_and_controls():
    assert _clean("\x1b]0;my-title\x07hello \x1b[32mworld\x1b[0m\r") == "hello world"
    assert _clean("\x1b(Bplain\x1b]2;t\x1b\\ tail") == "plain tail"
    assert len(_clean("x" * 500)) == 200


async def test_forget_kills_leftover_pane_and_dead_panes_are_not_adopted(agent, tmp_path):
    async with LocalClient() as c:
        s = await c.call("create", name="f", dir=str(tmp_path), adapter="command", kind="command", argv=["true"])

        async def exited():
            return (await c.call("get", id=s["id"]))["state"] == "exited"

        assert await wait_for(exited)
        await c.call("remove", id=s["id"])
        await asyncio.sleep(1.0)  # several ticks
        assert all(x["id"] != s["id"] for x in await c.call("list"))  # not re-adopted
        assert not agent.tmux.has_session(s["id"])


async def test_resume_supersedes_the_exited_record(agent, hookstub, tmp_path):
    async with LocalClient() as c:
        old = await c.call("create", name="conv", dir=str(tmp_path), adapter="hookstub")
        await c.call("hook", session=old["id"], adapter_id="cc-123")
        await c.call("kill", id=old["id"])
        # Resumed under the same name, so §4.1's name rule supersedes first and the id is reused:
        # one card named `conv`, the previous run reachable from it (TD-030).
        new = await c.call("create", name="conv", dir=str(tmp_path), adapter="hookstub", resume="cc-123")
        assert new["id"] == old["id"] and new["previous_run"] == old["run_log"]
        assert [(x["id"], x["state"] != "closed") for x in await c.call("list")] == [(new["id"], True)]
        # Resumed under a *different* name: a new id, and the exited record it came from is closed
        # (kept a day, sorted last) rather than forgotten — that is `_supersede`'s own path.
        await c.call("hook", session=new["id"], adapter_id="cc-123")  # as the hook reports it
        await c.call("kill", id=new["id"])
        other = await c.call("create", name="elsewhere", dir=str(tmp_path), adapter="hookstub", resume="cc-123")
        states = {x["id"]: x["state"] for x in await c.call("list")}
        assert other["id"] != new["id"] and states[new["id"]] == "closed" and states[other["id"]] != "closed"


async def test_resume_of_a_live_conversation_is_refused(agent, hookstub, tmp_path, monkeypatch):
    """TD-012: two panes must never drive one conversation. A live record of ours, or a live session
    outside shiftlead with that tool id, refuses the resume; the anchor rule (directories) is separate."""
    from sessionorc import adapters
    from sessionorc.adapters import ExternalSession

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    async with LocalClient() as c:
        live = await c.call("create", name="conv", dir=str(tmp_path / "a"), adapter="hookstub")
        await c.call("hook", session=live["id"], adapter_id="cc-live")
        with pytest.raises(AgentError, match="cc-live is still live in .*kill it first"):
            await c.call("create", name="again", dir=str(tmp_path / "b"), adapter="hookstub", resume="cc-live")
        assert [x["id"] for x in await c.call("list")] == [live["id"]]  # nothing was started
        monkeypatch.setattr(
            adapters,
            "external_sessions",
            lambda: {
                "items": [ExternalSession("ext", str(tmp_path / "c"), "vscode-conv", "cc-ext", "idle")],
                "blind": [],
            },
        )
        with pytest.raises(AgentError, match="vscode-conv .*outside shiftlead"):
            await c.call("create", name="again", dir=str(tmp_path / "b"), adapter="hookstub", resume="cc-ext")
        await c.call("kill", id=live["id"])
        new = await c.call("create", name="again", dir=str(tmp_path / "b"), adapter="hookstub", resume="cc-live")
        assert new["id"] != live["id"] and (await c.call("get", id=live["id"]))["state"] == "closed"  # superseded


async def test_concurrent_resumes_of_one_conversation_serialise(agent, tmp_path):
    """Two creates with the same resume id into different directories: the second sees the first's
    record (the conversation lock spans check and insert), so at most one is started."""
    from sessionorc.adapters import LaunchSpec

    class IdStub:
        name = "idstub"
        state_source = "hook"

        def launch(self, *, profile, resume, prompt, unattended, cwd, name=""):
            return LaunchSpec(argv=["bash", "--norc"], adapter_id=resume)

        def classify(self, pane, tail):
            return None

    from sessionorc import adapters

    adapters.load_all()
    adapters._REGISTRY["idstub"] = IdStub()
    try:
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        async with LocalClient() as c1, LocalClient() as c2:
            results = await asyncio.gather(
                c1.call("create", name="r", dir=str(tmp_path / "a"), adapter="idstub", resume="cc-race"),
                c2.call("create", name="r", dir=str(tmp_path / "b"), adapter="idstub", resume="cc-race"),
                return_exceptions=True,
            )
        started = [r for r in results if isinstance(r, dict)]
        refused = [r for r in results if isinstance(r, AgentError)]
        assert len(started) == 1 and len(refused) == 1 and "still live" in str(refused[0])
    finally:
        adapters._REGISTRY.pop("idstub", None)


async def test_pane_snapshot_older_than_a_remove_does_not_readopt(agent, tmp_path):
    """The tick snapshots panes in a thread; a remove that lands before reconcile must not have its
    dead pane adopted back from the stale snapshot (flaked under CPU load on 2026-09-07). The guard
    is keyed by the removed pane's own creation time (TD-020, TD-021): a pane of that name born
    later is a new hand-made session and is adopted on the first tick that sees it."""
    from sessionorc.tmux import PaneInfo

    async with LocalClient() as c:
        s = await c.call("create", name="gone", dir=str(tmp_path), adapter="command", kind="command", argv=["true"])

        async def exited():
            return (await c.call("get", id=s["id"]))["state"] == "exited"

        assert await wait_for(exited)
        born = agent.tmux.main_panes()[s["id"]].created
        stale = PaneInfo(session=s["id"], created=born, current_command="true", pane_pid=0, dead=True, dead_status=0)
        await c.call("remove", id=s["id"])
        assert agent._removed[s["id"]][0] == born
        agent._reconcile({s["id"]: stale}, {}, datetime.now(UTC))
        assert s["id"] not in agent.sessions
        # a wall-clock step between the remove and the tick changes nothing: the stamp is not a clock
        agent._reconcile({s["id"]: stale}, {}, datetime.now(UTC) + timedelta(hours=1))
        assert s["id"] not in agent.sessions
        # the same second of creation could be the same pane: still skipped (whole-second resolution)
        same = PaneInfo(session=s["id"], created=born, current_command="bash", pane_pid=0, dead=False, dead_status=None)
        agent._reconcile({s["id"]: same}, {}, datetime.now(UTC))
        assert s["id"] not in agent.sessions
        # the same name, a pane created after the removal: a new session, adopted at once
        fresh = PaneInfo(
            session=s["id"], created=born + 1, current_command="bash", pane_pid=0, dead=False, dead_status=None
        )
        agent._reconcile({s["id"]: fresh}, {}, datetime.now(UTC))
        assert s["id"] in agent.sessions
        agent._forget(s["id"])
        # the guard forgets the name after REMOVED_GUARD_SECONDS
        agent._removed[s["id"]] = (born, time.monotonic() - 61)
        agent._reconcile({s["id"]: stale}, {}, datetime.now(UTC))
        assert s["id"] in agent.sessions


async def test_screen_rule_is_a_labelled_fallback_that_a_fresh_hook_outranks(agent, hookstub, tmp_path, monkeypatch):
    """TD-015: with no hook yet, the screen rule's verdict is applied as scraped (the trust dialog
    case); once a hook reports, the screen no longer outranks it; `explain` says which."""
    from sessionorc.screen import Manifest
    from shiftlead.adapters.claude_code import RULES_FILE

    monkeypatch.setattr(type(hookstub), "rules", Manifest.load(RULES_FILE))
    async with LocalClient() as c:
        s = await c.call("create", name="scr", dir=str(tmp_path), adapter="hookstub")
        assert s["state"] == "working" and s["confidence"] == "hook"  # the launch assumption, no hook yet
        fixture = Path(__file__).parent / "fixtures" / "screens" / "trust-dialog.txt"
        agent.tmux.send_prompt(s["id"], f"cat {fixture}")  # the real boxed dialog, through the tick's tail

        async def scraped_needs_you():
            x = await c.call("get", id=s["id"])
            return x["state"] == "needs-you" and x["confidence"] == "scraped"

        assert await wait_for(scraped_needs_you)
        x = await c.call("get", id=s["id"])
        assert x["pending"]["kind"] == "question" and "trust" in x["pending"]["text"]
        ex = await c.call("explain", id=s["id"])
        assert ex["match"]["rule"] == "trust-dialog" and "applied as scraped" in ex["reason"]
        assert any("trust the files" in ln for ln in ex["match"]["evidence"])
        # a hook reports: fresher than the screen, the rule no longer applies although still on screen
        await c.call("hook", session=s["id"], state="working")
        await asyncio.sleep(0.8)  # several ticks
        x = await c.call("get", id=s["id"])
        assert x["state"] == "working" and x["confidence"] == "hook"
        ex = await c.call("explain", id=s["id"])
        assert ex["match"]["rule"] == "trust-dialog" and "hook state wins" in ex["reason"] and ex["last_hook"]
        # a shell has no rules: explain says so
        sh = await c.call("create", name="sh", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        ex = await c.call("explain", id=sh["id"])
        assert ex["match"] is None and "no screen rules" in ex["reason"]
        await c.call("kill", id=s["id"])
        await c.call("kill", id=sh["id"])


async def test_a_screen_rules_state_goes_back_when_its_screen_is_gone(agent, hookstub, tmp_path, monkeypatch):
    """TD-306: a hook-fed record holding a screen rule's verdict goes back once the screen stops
    matching — to `idle` while no hook has reported (the launch's `working` is an assumption, not a
    hook's word), and to the last hook's own state once one has, rather than keeping the scraped
    verdict until the tool's next hook."""
    from datetime import timedelta

    from sessionorc import agent_tick
    from sessionorc.screen import Manifest
    from shiftlead.adapters.claude_code import RULES_FILE

    monkeypatch.setattr(type(hookstub), "rules", Manifest.load(RULES_FILE))
    fixture = Path(__file__).parent / "fixtures" / "screens" / "trust-dialog.txt"
    async with LocalClient() as c:
        s = await c.call("create", name="scr", dir=str(tmp_path), adapter="hookstub")

        async def reads(state, confidence):
            x = await c.call("get", id=s["id"])
            return x["state"] == state and x["confidence"] == confidence

        agent.tmux.send_prompt(s["id"], f"cat {fixture}")
        assert await wait_for(lambda: reads("needs-you", "scraped"))
        agent.tmux.send_prompt(s["id"], "clear")  # the dialog is dismissed: nothing on screen matches
        assert await wait_for(lambda: reads("idle", "scraped"))
        assert (await c.call("get", id=s["id"]))["pending"] is None
        # a hook reports `idle`; once it is no longer fresh the screen's verdict applies again, and
        # when that screen is gone the record reads the hook's word, labelled as the hook's
        await c.call("hook", session=s["id"], state="idle")
        assert await wait_for(lambda: reads("idle", "hook"))
        monkeypatch.setattr(agent_tick, "STALL_AFTER", timedelta(milliseconds=200))
        agent.tmux.send_prompt(s["id"], f"cat {fixture}")
        assert await wait_for(lambda: reads("needs-you", "scraped"))
        agent.tmux.send_prompt(s["id"], "clear")
        assert await wait_for(lambda: reads("idle", "hook"))
        # a later episode goes back to its own state, never an earlier one's (review of PR #1013):
        # a hook's `working` drops what was kept, the quiet pane reads `stalled?`, and a verdict over
        # that goes back to `stalled?` when its screen is gone — not to the hook's old `idle`
        agent.tmux.send_prompt(s["id"], f"cat {fixture}")
        assert await wait_for(lambda: reads("needs-you", "scraped"))
        await c.call("hook", session=s["id"], state="working")
        agent.tmux.send_prompt(s["id"], "clear")
        assert await wait_for(lambda: reads("stalled?", "tick"))
        agent.tmux.send_prompt(s["id"], f"cat {fixture}")
        assert await wait_for(lambda: reads("needs-you", "scraped"))
        agent.tmux.send_prompt(s["id"], "clear")
        assert await wait_for(lambda: reads("stalled?", "tick"))
        await c.call("kill", id=s["id"])


# -- an adopted session's run log (design §4.1 *An adopted session has a run log from its adoption*, §9 invariant 3,
# TD-2855) ---------------------------------------------------------------------------------------------------------

STAMP = "%Y%m%dT%H%M%SZ"


class _Stop(BaseException):
    """A host agent stopped part-way through an attempt (a promote restarts it)."""


def _stamp(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime(STAMP)


def _logs(sid: str) -> list[Path]:
    return sorted(f for f in paths.runs_dir().glob("*.log") if f.name.startswith(sid + "-"))


def _fmt(agent, target: str, fmt: str) -> str:
    return agent.tmux.run("display-message", "-p", "-t", target, fmt).stdout.strip()


def _pane(agent, sid: str):
    return agent.tmux.main_panes()[sid]


async def _log_tick(a) -> None:
    """One tick, its log pass drained (a detached pass the tick never waits on)."""
    await a.tick()
    if a._log_task is not None:
        await a._log_task


async def _no_sweep(a) -> None:
    """Keep the hourly sweep out of a test that runs `_prune_runs` itself: any pass in flight drained, and the next
    one an hour away, so no tick taken by hand starts one in a thread beside the test (the first tick sweeps)."""
    if a._prune_task is not None:
        await a._prune_task
    a._pruned_at = datetime.now(UTC)


async def _shell(agent, sid: str, cwd, marker: str | None = None, logfile: Path | None = None) -> None:
    """A hand-made `ao-*` pane running bash; with `marker`, it prints `<marker>-42` (the typed line says
    `<marker>-$((40+2))`, so only the output holds the marker) and the test waits to see it.

    With a `logfile` too, it waits for the pipe's `cat` to have made that file and written the marker, as `_dead`
    does: the shell tmux starts for `pipe-pane` opens the file in its own time, and an attempt that reads the runs
    directory before it has finds no log and makes one of its own (TD-3272)."""
    agent.tmux.new_session(sid, str(cwd), ["bash", "--norc", "--noprofile"], {}, logfile=logfile)
    if marker is not None:
        await _say(agent, f"={sid}:", marker)
        if logfile is not None:
            piped = f"{marker}-42".encode()
            assert await wait_for(lambda: logfile.exists() and piped in logfile.read_bytes()), "no piped log"


async def _say(agent, target: str, marker: str) -> None:
    agent.tmux.run("send-keys", "-t", target, "-l", f"echo {marker}-$((40+2))")
    agent.tmux.run("send-keys", "-t", target, "Enter")
    seen = await wait_for(lambda: f"{marker}-42" in agent.tmux.run("capture-pane", "-p", "-t", target).stdout)
    assert seen, f"{marker} never printed"


async def _dead(agent, sid: str, cwd, marker: str, logfile: Path | None = None) -> None:
    """A pane whose program printed `<marker>-42` and exited, kept by `remain-on-exit`.

    With a `logfile`, it also waits for the pipe's `cat` to have made that file and written the marker: the program
    can end before the shell tmux starts for `pipe-pane` has opened the file, so a dead pane alone is no sign the
    log is there yet (TD-2977)."""
    agent.tmux.new_session(sid, str(cwd), ["sh", "-c", f"echo {marker}-$((40+2)); exit 3"], {}, logfile=logfile)
    assert await wait_for(lambda: _pane(agent, sid).dead), "the pane never died"
    if logfile is not None:
        piped = f"{marker}-42".encode()
        assert await wait_for(lambda: logfile.exists() and piped in logfile.read_bytes()), "no piped log"


def _frozen(monkeypatch, at: datetime) -> None:
    from sessionorc import agent_tick

    monkeypatch.setattr(agent_tick, "_log_stamp_now", lambda: at)


async def test_an_adopted_pane_gets_a_log_seeded_with_its_scrollback_and_fed_by_a_pipe(agent, tmp_path):
    await park_ticks(agent)
    sid = "ao-seed-1"
    await _shell(agent, sid, tmp_path, "early")
    before = time.time()
    await _log_tick(agent)
    after = time.time()
    s = agent.sessions[sid]
    assert s.run_log and Path(s.run_log).parent == paths.runs_dir()
    log_file = Path(s.run_log)
    stamp = datetime.strptime(log_file.name[len(sid) + 1 : -4], STAMP).replace(tzinfo=UTC).timestamp()
    assert int(before) <= stamp <= after
    assert "early-42" in log_file.read_text(errors="replace")  # the capture
    assert _fmt(agent, f"={sid}:", "#{pane_pipe}") == "1"
    activity = int(_fmt(agent, f"={sid}:", "#{window_activity}"))
    assert int(log_file.stat().st_mtime) == activity  # the window's last output, not the adoption
    await agent.tick()
    assert s.last_output == datetime.fromtimestamp(activity, UTC).isoformat().replace("+00:00", "Z")
    await _say(agent, f"={sid}:", "late")
    assert await wait_for(lambda: "late-42" in log_file.read_text(errors="replace"))  # the pipe
    assert _logs(sid) == [log_file]


async def test_a_pane_still_piping_to_its_create_s_log_keeps_it(agent, tmp_path):
    await park_ticks(agent)
    sid = "ao-found-1"
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    own = paths.runs_dir() / f"{sid}-{_stamp(time.time() - 60)}.log"  # stamped before the hooks ran
    await _shell(agent, sid, tmp_path, "made", logfile=own)
    await _log_tick(agent)
    assert agent.sessions[sid].run_log == str(own)
    assert _logs(sid) == [own]


async def test_two_logs_in_the_window_the_newer_is_recorded(agent, tmp_path):
    await park_ticks(agent)
    sid = "ao-found-2"
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    now = time.time()
    older = paths.runs_dir() / f"{sid}-{_stamp(now - 60)}.log"
    older.write_text("an earlier attempt\n")
    newer = paths.runs_dir() / f"{sid}-{_stamp(now - 30)}.log"
    await _shell(agent, sid, tmp_path, "made", logfile=newer)
    await _log_tick(agent)
    assert agent.sessions[sid].run_log == str(newer)
    assert _logs(sid) == [older, newer]


async def test_a_pane_piping_elsewhere_with_only_an_old_log_gets_a_new_one(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    sid = "ao-old-1"
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    old = paths.runs_dir() / f"{sid}-{_stamp(time.time() - 80)}.log"  # past seventy seconds
    old.write_bytes(b"an old run\n")
    await _shell(agent, sid, tmp_path, "made", logfile=tmp_path / "elsewhere.log")
    await _log_tick(agent)
    s = agent.sessions[sid]
    assert s.run_log and s.run_log != str(old) and Path(s.run_log).exists()
    assert "made-42" in Path(s.run_log).read_text(errors="replace")
    assert old.read_bytes() == b"an old run\n"


async def test_a_lost_record_s_log_whose_pipe_has_gone_is_left_and_a_new_one_made(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    sid = "ao-lost-1"
    await _shell(agent, sid, tmp_path, "made")
    created = _pane(agent, sid).created
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    lost = paths.runs_dir() / f"{sid}-{_stamp(created)}.log"
    lost.write_bytes(b"the lost record's log\n")
    _frozen(monkeypatch, datetime.fromtimestamp(created + 5, UTC))
    await _log_tick(agent)
    s = agent.sessions[sid]
    assert s.run_log == str(paths.runs_dir() / f"{sid}-{_stamp(created + 5)}.log")
    assert lost.read_bytes() == b"the lost record's log\n"


async def test_a_record_adopted_before_the_build_gets_one_at_the_next_tick(agent, tmp_path):
    from sessionorc.models import Session

    await park_ticks(agent)
    sid = "ao-before-1"
    await _shell(agent, sid, tmp_path, "made")
    s = Session(id=sid, name="before-1", kind="interactive", adapter="shell", dir="", host=agent.host)
    agent.sessions[sid] = s
    agent.store.save(s)
    await _log_tick(agent)
    assert agent.sessions[sid] is s and s.run_log and "made-42" in Path(s.run_log).read_text(errors="replace")
    assert agent.store.load(sid).run_log == s.run_log


async def test_a_dead_pane_that_never_piped_gets_its_capture(agent, tmp_path):
    await park_ticks(agent)
    sid = "ao-dead-1"
    await _dead(agent, sid, tmp_path, "gone")
    await _log_tick(agent)
    s = agent.sessions[sid]
    assert s.run_log and "gone-42" in Path(s.run_log).read_text(errors="replace")
    assert _fmt(agent, f"={sid}:", "#{pane_pipe}") == "0"


async def test_a_dead_pane_that_piped_is_neither_closed_nor_piped(agent, tmp_path, monkeypatch):
    from sessionorc.agent import HostAgent

    await park_ticks(agent)
    sid = "ao-dead-2"
    outside = tmp_path / "outside.log"
    await _dead(agent, sid, tmp_path, "gone", logfile=outside)
    held = outside.read_bytes()
    calls = []
    for name in ("unpipe_pane_id", "pipe_pane_id"):
        real = getattr(agent.tmux, name)
        monkeypatch.setattr(agent.tmux, name, lambda *a, _n=name, _r=real: (calls.append(_n), _r(*a))[1])
    await _log_tick(agent)
    s = agent.sessions[sid]
    assert s.run_log and Path(s.run_log).parent == paths.runs_dir()
    assert "gone-42" in Path(s.run_log).read_text(errors="replace")
    assert calls == [] and sid not in agent._log_failed
    assert _fmt(agent, f"={sid}:", "#{pane_pipe}") == "1"
    assert outside.read_bytes() == held
    recorded = s.run_log
    # the record lost: a fresh host agent's found case reads the same file and makes no other
    del agent.sessions[sid]
    agent.store.delete(sid)
    _frozen(monkeypatch, datetime.now(UTC) + timedelta(seconds=2))
    fresh = HostAgent(tmux=agent.tmux)
    await _log_tick(fresh)
    assert fresh.sessions[sid].run_log == recorded
    assert _logs(sid) == [Path(recorded)]


async def test_a_dead_piping_pane_with_its_create_s_log_is_recorded_with_it(agent, tmp_path):
    await park_ticks(agent)
    sid = "ao-dead-3"
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    own = paths.runs_dir() / f"{sid}-{_stamp(time.time() - 20)}.log"
    await _dead(agent, sid, tmp_path, "gone", logfile=own)
    await _log_tick(agent)
    assert agent.sessions[sid].run_log == str(own)
    assert _logs(sid) == [own]


async def test_a_stop_before_the_name_leaves_no_log_and_its_part_goes_after_an_hour(agent, tmp_path, monkeypatch):
    from sessionorc import agent_tick
    from sessionorc.agent import HostAgent

    await park_ticks(agent)
    sid = "ao-stop-1"
    await _dead(agent, sid, tmp_path, "gone", logfile=tmp_path / "outside.log")
    t0 = datetime.now(UTC).replace(microsecond=0)
    _frozen(monkeypatch, t0)
    real_link = os.link

    def stopped(src, dst, *a, **kw):
        if str(src).endswith(".log.part"):
            raise _Stop
        return real_link(src, dst, *a, **kw)

    monkeypatch.setattr(agent_tick.os, "link", stopped)
    await agent.tick()
    with pytest.raises(_Stop):
        await agent._log_task
    monkeypatch.setattr(agent_tick.os, "link", real_link)
    old = paths.runs_dir() / f"{sid}-{t0.strftime(STAMP)}.log"
    old_part = old.with_name(old.name + ".part")
    assert not old.exists() and old_part.exists()
    # the host agent restarted: a fresh one, a second later
    del agent.sessions[sid]
    agent.store.delete(sid)
    _frozen(monkeypatch, t0 + timedelta(seconds=1))
    fresh = HostAgent(tmux=agent.tmux)
    await _log_tick(fresh)
    new = paths.runs_dir() / f"{sid}-{(t0 + timedelta(seconds=1)).strftime(STAMP)}.log"
    assert fresh.sessions[sid].run_log == str(new) and "gone-42" in new.read_text(errors="replace")
    assert not old.exists() and old_part.exists()
    # the sweep: the stopped `.part` goes an hour after its last write; one an attempt holds stays
    held = paths.runs_dir() / f"{sid}-{(t0 + timedelta(seconds=9)).strftime(STAMP)}.log.part"
    held.write_bytes(b"in flight")
    mt = old_part.stat().st_mtime
    os.utime(held, (mt, mt))
    fresh._log_paths = {str(held)}
    fresh._prune_runs(datetime.fromtimestamp(mt + 3660, UTC), set(), set())
    assert not old_part.exists() and held.exists() and new.exists()


async def test_a_failed_capture_leaves_no_file_and_is_retried(agent, tmp_path, monkeypatch):
    from sessionorc import agent_common

    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "LOG_RETRY", timedelta(0))
    sid = "ao-cap-1"
    await _shell(agent, sid, tmp_path, "made")
    real, failed = agent.tmux.capture_scrollback, []

    def once(pane_id):
        if not failed:
            failed.append(pane_id)
            raise OSError("no capture")
        return real(pane_id)

    monkeypatch.setattr(agent.tmux, "capture_scrollback", once)
    await _log_tick(agent)
    assert failed and agent.sessions[sid].run_log is None
    assert not [f for f in paths.runs_dir().glob("*") if f.name.startswith(sid)]
    await asyncio.sleep(1.05)  # a new stamp
    await _log_tick(agent)
    assert agent.sessions[sid].run_log and Path(agent.sessions[sid].run_log).exists()


async def test_one_record_s_raise_leaves_the_batch_s_others_candidates(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    await _shell(agent, "ao-batch-1", tmp_path, "one")
    await _shell(agent, "ao-batch-2", tmp_path, "two")
    real, failed = agent._log_one, []

    async def once(s, pane):  # an attempt's own save raising, as on a full disk
        if not failed:
            failed.append(s.id)
            raise OSError("disk full")
        return await real(s, pane)

    monkeypatch.setattr(agent, "_log_one", once)
    await _log_tick(agent)
    (bad,) = failed
    (good,) = {"ao-batch-1", "ao-batch-2"} - {bad}
    assert agent._logging == set() and bad in agent._log_failed and agent.sessions[bad].run_log is None
    assert agent.sessions[good].run_log and Path(agent.sessions[good].run_log).exists()


async def test_a_failed_pipe_leaves_no_file_and_the_retry_pipes(agent, tmp_path, monkeypatch):
    from sessionorc import agent_common

    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "LOG_RETRY", timedelta(0))
    sid = "ao-pipe-1"
    await _shell(agent, sid, tmp_path, "made", logfile=tmp_path / "outside.log")
    real, failed = agent.tmux.pipe_pane_id, []

    def once(pane_id, logfile):
        if not failed:
            failed.append(pane_id)
            raise OSError("pipe refused")
        return real(pane_id, logfile)

    monkeypatch.setattr(agent.tmux, "pipe_pane_id", once)
    await _log_tick(agent)
    assert failed and agent.sessions[sid].run_log is None
    assert not [f for f in paths.runs_dir().glob("*") if f.name.startswith(sid)]
    await asyncio.sleep(1.05)
    await _log_tick(agent)
    s = agent.sessions[sid]
    assert _logs(sid) == [Path(s.run_log)]
    await _say(agent, f"={sid}:", "after")
    assert await wait_for(lambda: "after-42" in Path(s.run_log).read_text(errors="replace"))


async def test_a_lasting_failure_is_tried_once_a_minute(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    sid = "ao-pipe-2"
    await _shell(agent, sid, tmp_path, "made")
    calls = []

    def refused(pane_id, logfile):
        calls.append(pane_id)
        raise OSError("pipe refused")

    monkeypatch.setattr(agent.tmux, "pipe_pane_id", refused)
    for _ in range(10):
        await _log_tick(agent)
    assert len(calls) == 1 and agent.sessions[sid].run_log is None
    assert not [f for f in paths.runs_dir().glob("*") if f.name.startswith(sid)]


async def test_a_lasting_failure_is_logged_at_error_once(agent, tmp_path, monkeypatch, caplog):
    """Design §4.1 *An adopted session has a run log from its adoption*: a failed attempt is logged once per record
    in a host agent's run; each retry after it is a debug line, never a traceback a minute (TD-2956)."""
    import logging

    from sessionorc import agent_common

    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "LOG_RETRY", timedelta(0))
    caplog.set_level(logging.DEBUG, logger="shiftlead.agent")
    sid = "ao-pipe-3"
    await _shell(agent, sid, tmp_path, "made")
    calls = []

    def refused(pane_id, logfile):
        calls.append(pane_id)
        raise OSError("pipe refused")

    monkeypatch.setattr(agent.tmux, "pipe_pane_id", refused)
    for i in range(3):
        if i:
            await asyncio.sleep(1.05)  # a new stamp, so each tick's attempt reaches the pipe
        await _log_tick(agent)
    assert len(calls) == 3 and agent.sessions[sid].run_log is None
    ours = [r for r in caplog.records if r.name == "shiftlead.agent" and r.getMessage().startswith(f"{sid}:")]
    assert [r.levelno for r in ours if r.levelno >= logging.ERROR] == [logging.ERROR]
    assert len([r for r in ours if r.levelno == logging.DEBUG and "failed again" in r.getMessage()]) == 2


async def test_a_split_session_logs_its_main_pane(agent, tmp_path):
    await park_ticks(agent)
    sid = "ao-split-1"
    await _shell(agent, sid, tmp_path, "main")
    main = _pane(agent, sid).pane_id
    other = agent.tmux.run("split-window", "-P", "-F", "#{pane_id}", "-t", main, "bash --norc --noprofile").stdout
    other = other.strip()
    await _say(agent, other, "other")
    assert _fmt(agent, f"={sid}:", "#{pane_id}") == other  # the split is the active pane
    await _log_tick(agent)
    text = Path(agent.sessions[sid].run_log).read_text(errors="replace")
    assert "main-42" in text and "other-42" not in text
    assert _fmt(agent, main, "#{pane_pipe}") == "1" and _fmt(agent, other, "#{pane_pipe}") == "0"


async def test_a_pane_made_again_mid_attempt_is_not_piped(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    sid = "ao-again-1"
    await _shell(agent, sid, tmp_path, "made")

    def remade(pane_id):
        agent.tmux.kill_session(sid)
        agent.tmux.new_session(sid, str(tmp_path), ["bash", "--norc", "--noprofile"], {})
        return b"the old pane's scrollback\n"

    monkeypatch.setattr(agent.tmux, "capture_scrollback", remade)
    await _log_tick(agent)
    assert agent.sessions[sid].run_log is None and sid in agent._log_failed
    assert _fmt(agent, f"={sid}:", "#{pane_pipe}") == "0"
    assert not [f for f in paths.runs_dir().glob("*") if f.name.startswith(sid)]


@pytest.mark.parametrize("gone", ["forgotten", "replaced"])
@pytest.mark.parametrize("case", ["made", "found"])
async def test_a_record_gone_while_its_attempt_succeeds_is_not_brought_back(agent, tmp_path, monkeypatch, case, gone):
    """TD-2955: an attempt that succeeds for a record since forgotten saves nothing (a save writes the file again),
    and gives its log to no other record made under that id meanwhile (design §4.1). The clock moves a minute while
    the attempt is held, and its log is still the one (TD-3272)."""
    from sessionorc import agent_tick
    from sessionorc.models import Session

    await park_ticks(agent)
    await _no_sweep(agent)
    sid = "ao-forgot-1"
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    own = paths.runs_dir() / f"{sid}-{_stamp(time.time() - 60)}.log" if case == "found" else None
    await _shell(agent, sid, tmp_path, "made", logfile=own)
    owner, name = (agent_tick, "_found_run_log") if case == "found" else (agent.tmux, "pipe_pane_id")
    real = getattr(owner, name)
    done, release, got = threading.Event(), threading.Event(), []

    def held(*a):
        got.append(real(*a))  # the attempt's last step off the loop has succeeded: only its return is held
        done.set()
        assert release.wait(20)
        return got[-1]

    monkeypatch.setattr(owner, name, held)
    await agent.tick()
    assert await asyncio.to_thread(done.wait, 10)
    _frozen(monkeypatch, datetime.now(UTC) + timedelta(minutes=1))  # a held attempt that takes past a minute
    s = agent.sessions[sid]
    assert agent.store.load(sid) is not None
    agent._forget(sid)
    assert agent.store.load(sid) is None
    if gone == "replaced":
        other = Session(id=sid, name="forgot-1", kind="interactive", adapter="shell", dir="", host=agent.host)
        agent.sessions[sid] = other
        agent.store.save(other)
    release.set()
    await agent._log_task
    # the attempt did succeed: its log is there, and no failure was recorded
    assert len(got) == 1 and len(_logs(sid)) == 1 and sid not in agent._log_failed
    if case == "found":
        assert got == [str(own)]
    if gone == "forgotten":
        assert agent.store.load(sid) is None and sid not in agent.sessions
    else:
        assert agent.store.load(sid).run_log is None and agent.sessions[sid] is other and other.run_log is None
    assert s.run_log is None


async def test_a_tools_shell_is_adopted_with_no_log(agent, tmp_path):
    from sessionorc import naming

    await park_ticks(agent)
    sid = naming.TOOLS_PREFIX + "shell-me"
    await _shell(agent, sid, tmp_path)
    await _log_tick(agent)
    s = agent.sessions[sid]
    assert s.log is False and s.run_log is None
    assert _fmt(agent, f"={sid}:", "#{pane_pipe}") == "0"


async def test_a_name_already_there_is_never_written_into(agent, tmp_path, monkeypatch):
    """The file dated to 2001 is one the sweep's age rule removes, so no hand tick may start a sweep (TD-2957): the
    sweep is made due before `_no_sweep`, so a test without it fails every run, not on a loaded machine alone."""
    await park_ticks(agent)
    agent._pruned_at = datetime.min.replace(tzinfo=UTC)
    await _no_sweep(agent)
    sid = "ao-taken-1"
    await _shell(agent, sid, tmp_path, "made")
    t0 = datetime.now(UTC).replace(microsecond=0)
    _frozen(monkeypatch, t0)
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    taken = paths.runs_dir() / f"{sid}-{t0.strftime(STAMP)}.log"
    taken.write_bytes(b"someone else's\n")
    os.utime(taken, (1_000_000_000, 1_000_000_000))
    await _log_tick(agent)
    assert taken.read_bytes() == b"someone else's\n" and taken.stat().st_mtime == 1_000_000_000
    assert agent.sessions[sid].run_log is None and sid not in agent._log_failed
    assert _fmt(agent, f"={sid}:", "#{pane_pipe}") == "0"
    _frozen(monkeypatch, t0 + timedelta(seconds=1))
    await _log_tick(agent)
    assert agent.sessions[sid].run_log == str(
        paths.runs_dir() / f"{sid}-{(t0 + timedelta(seconds=1)).strftime(STAMP)}.log"
    )


async def test_the_close_comes_before_any_file(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    sid = "ao-close-1"
    await _shell(agent, sid, tmp_path, "made", logfile=tmp_path / "outside.log")
    order, files_at_close = [], []
    for name, word in (("unpipe_pane_id", "close"), ("capture_scrollback", "capture"), ("pipe_pane_id", "pipe")):
        real = getattr(agent.tmux, name)

        def wrapped(*a, _w=word, _r=real):
            if _w == "close":
                files_at_close.extend(f for f in paths.runs_dir().glob("*") if f.name.startswith(sid))
            order.append(_w)
            return _r(*a)

        monkeypatch.setattr(agent.tmux, name, wrapped)
    await _log_tick(agent)
    assert order == ["close", "capture", "pipe"] and files_at_close == []
    assert agent.sessions[sid].run_log


async def test_what_a_stop_before_the_pipe_leaves_takes_a_new_log(agent, tmp_path, monkeypatch):
    from sessionorc.agent import HostAgent

    await park_ticks(agent)
    sid = "ao-close-2"
    await _shell(agent, sid, tmp_path, "made", logfile=tmp_path / "outside.log")
    agent.tmux.unpipe_pane_id(_pane(agent, sid).pane_id)  # the close the stopped attempt made
    t0 = datetime.now(UTC).replace(microsecond=0)
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    left = paths.runs_dir() / f"{sid}-{t0.strftime(STAMP)}.log"  # inside the window, nothing feeding it
    left.write_bytes(b"made-42\n")
    _frozen(monkeypatch, t0 + timedelta(seconds=1))
    fresh = HostAgent(tmux=agent.tmux)
    await _log_tick(fresh)
    new = paths.runs_dir() / f"{sid}-{(t0 + timedelta(seconds=1)).strftime(STAMP)}.log"
    assert fresh.sessions[sid].run_log == str(new)
    await _say(agent, f"={sid}:", "fed")
    assert await wait_for(lambda: "fed-42" in new.read_text(errors="replace"))
    assert left.read_bytes() == b"made-42\n"


async def _held_at_the_pipe(agent, monkeypatch):
    """Hold the next attempt after its link, at the pipe, until the returned event is set."""
    reached, release = threading.Event(), threading.Event()
    real = agent.tmux.pipe_pane_id

    def held(pane_id, logfile):
        reached.set()
        release.wait(20)
        return real(pane_id, logfile)

    monkeypatch.setattr(agent.tmux, "pipe_pane_id", held)
    return reached, release


async def test_the_size_rule_keeps_an_attempt_s_log(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    await _no_sweep(agent)
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 0\n  runs_keep_mb: 1\n")
    sid = "ao-size-1"
    await _shell(agent, sid, tmp_path, "made")
    await asyncio.sleep(1.1)  # the window's last output is older than the ended run's log
    now = datetime.now(UTC)
    live, _ids, _s, _n = agent._sweep_snapshot(now)
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    ended = paths.runs_dir() / "ao-ended-9-20261101T000000Z.log"
    ended.write_bytes(b"x" * (2 * 1024 * 1024))
    os.utime(ended, (now.timestamp(), now.timestamp()))
    reached, release = await _held_at_the_pipe(agent, monkeypatch)
    await agent.tick()
    assert await asyncio.to_thread(reached.wait, 10)
    (attempt,) = _logs(sid)
    assert attempt.stat().st_mtime < ended.stat().st_mtime  # the oldest: the size rule reaches it first
    agent._prune_runs(now, live, set())
    assert attempt.exists() and not ended.exists()
    release.set()
    await agent._log_task
    assert agent.sessions[sid].run_log == str(attempt) and attempt.exists()


async def test_the_age_rule_keeps_an_attempt_s_log(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    await _no_sweep(agent)
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 1\n  runs_keep_mb: 0\n")
    sid = "ao-age-1"
    await _shell(agent, sid, tmp_path, "made")
    old = int(time.time()) - 3 * 86400
    real = agent.tmux.main_panes

    def aged(prefix="ao-"):
        got = real(prefix)
        if sid in got:
            got[sid].activity = old
        return got

    monkeypatch.setattr(agent.tmux, "main_panes", aged)
    now = datetime.now(UTC)
    live, _ids, _s, _n = agent._sweep_snapshot(now)
    reached, release = await _held_at_the_pipe(agent, monkeypatch)
    await agent.tick()
    assert await asyncio.to_thread(reached.wait, 10)
    (attempt,) = _logs(sid)
    assert int(attempt.stat().st_mtime) == old
    agent._prune_runs(now, live, set())
    assert attempt.exists()
    release.set()
    await agent._log_task
    assert agent.sessions[sid].run_log == str(attempt)


async def test_a_dead_pane_s_backdated_log_goes_as_an_ended_run_s(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    await _no_sweep(agent)
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 1\n  runs_keep_mb: 0\n")
    sid = "ao-dead-4"
    await _dead(agent, sid, tmp_path, "gone")
    old = int(time.time()) - 3 * 86400
    real = agent.tmux.main_panes

    def aged(prefix="ao-"):
        got = real(prefix)
        if sid in got:
            got[sid].activity = old
        return got

    monkeypatch.setattr(agent.tmux, "main_panes", aged)
    await _log_tick(agent)
    s = agent.sessions[sid]
    recorded = s.run_log
    assert recorded and Path(recorded).exists()
    now = datetime.now(UTC)
    live, ids, _s, _n = agent._sweep_snapshot(now)
    agent._prune_runs(now, live, ids)
    assert not Path(recorded).exists() and s.run_log == recorded
    await _log_tick(agent)
    assert s.run_log == recorded and _logs(sid) == []
