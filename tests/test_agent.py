"""End-to-end: an in-process host agent on a private tmux server and a temp SHIFTLEAD_HOME."""

import asyncio
import dataclasses
import json
import os
import stat
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import FAST_TICK, derived, park_ticks, wait_for, wait_state

from sessionorc import adapters, naming, paths, reports
from sessionorc.agent import WRAPUP_GRACE
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import FindingEntry, Pending, ProgressEntry, Session


def _own(tmp_path, name: str) -> str:
    """A directory of its own: a stand-in for an agent keeps the anchor rule (§9 invariant 2)."""
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    return str(d)


pytestmark = pytest.mark.integration


async def test_shell_lifecycle(agent, tmp_path):
    async with LocalClient() as c:
        assert await c.call("ping") == "pong"
        s = await c.call("create", name="my shell", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        sid = s["id"]
        assert sid.startswith("ao-") and s["adapter"] == "shell" and s["confidence"] == "scraped"
        # the session's environment names this agent's home, so hooks inside it reach this socket
        env = await c.call("tail", id=sid, lines=1)  # warm-up; the real check is below
        assert env is not None
        # and the name the Org shows, for agent-cadence's co-author hook (TD-185)
        await c.call("send", id=sid, text='echo HOME=$SHIFTLEAD_HOME SESSION=$SHIFTLEAD_SESSION NAME="$AGENT_NAME".')
        for _ in range(30):
            tail = await c.call("tail", id=sid, lines=6)
            if any(f"HOME={paths.home()} SESSION={sid} NAME=my shell." in line for line in tail):
                break
            await asyncio.sleep(0.1)
        else:
            raise AssertionError(f"env not set in session: {tail}")
        await wait_state(c, sid, "idle")
        await c.call("send", id=sid, text="sleep 1.5")
        await wait_state(c, sid, "working")
        await wait_state(c, sid, "idle")
        tail = await c.call("tail", id=sid, lines=5)
        assert any("sleep 1.5" in line for line in tail)
        assert (paths.runs_dir()).exists() and list(paths.runs_dir().glob(f"{sid}-*.log"))
        # a natural exit keeps its dead pane (exit code, last screen); a kill destroys it (TD-023)
        nat = await c.call("create", name="nat", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        await wait_state(c, nat["id"], "idle")
        await c.call("send", id=nat["id"], text="exit 3")
        ended = await wait_state(c, nat["id"], "exited")
        assert ended["pane"] is True  # the exit code is tmux's to report and lags the dead flag (not asserted)
        killed = await c.call("kill", id=sid)
        assert killed["state"] == "exited" and killed["pane"] is False
        await wait_state(c, sid, "exited")
        assert (await c.call("get", id=sid))["pane"] is False  # the tick does not bring it back
        await c.call("remove", id=nat["id"])
        await c.call("remove", id=sid)
        assert all(x["id"] != sid for x in await c.call("list"))


async def test_anchor_rule_and_shell_exemption(agent, tmp_path):
    async with LocalClient() as c:
        a = await c.call("create", name="one", dir=str(tmp_path), adapter="agentshell", argv=["sleep", "30"])
        with pytest.raises(AgentError, match="anchor rule"):
            await c.call("create", name="two", dir=str(tmp_path), adapter="agentshell", argv=["sleep", "30"])
        # a record with no agent is exempt: a shell and a command (design §9 invariant 2, §4.3)
        sh = await c.call("create", name="sh", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        assert sh["id"] != a["id"]
        cmd = await c.call("create", name="cmd", dir=str(tmp_path), adapter="command", argv=["sleep", "30"])
        assert cmd["id"] not in (a["id"], sh["id"])
        # same name, the holder exited → superseded, id reused, one card (design §4.1, TD-030)
        await c.call("kill", id=a["id"])
        await wait_state(c, a["id"], "exited")
        b = await c.call("create", name="one", dir=str(tmp_path), adapter="agentshell", argv=["sleep", "30"])
        assert b["id"] == a["id"] and b["previous_run"] == a["run_log"]


async def test_permission_roundtrip(agent, hookstub, tmp_path):
    async with LocalClient() as c:
        s = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name)
        sid = s["id"]

        async def hook():
            async with LocalClient() as h:
                return await h.call(
                    "hook", session=sid, kind="permission", text="Bash: git push", tool_use_id="tu1", wait_seconds=5
                )

        task = asyncio.create_task(hook())
        st = await wait_state(c, sid, "needs-you")
        assert st["pending"]["kind"] == "permission" and st["pending"]["deadline"]
        with pytest.raises(AgentError, match="pending permission"):
            await c.call("send", id=sid, text="hi")
        # the terminal's own dialog notification must not displace the hook-channel buttons
        async with LocalClient() as h:
            await h.call(
                "hook",
                session=sid,
                state="needs-you",
                pending={"kind": "question", "text": "Claude needs your permission"},
                notice="permission_prompt",
            )
        st = await c.call("get", id=sid)
        assert st["pending"]["kind"] == "permission" and st["pending"]["tool_use_id"] == "tu1"
        await c.call("decide", id=sid, tool_use_id="tu1", behavior="allow", reason="ok")
        assert await task == {"behavior": "allow", "reason": "ok"}
        assert (await c.call("get", id=sid))["state"] == "working"


async def test_a_session_answers_a_permission_only_as_a_controller(agent, hookstub, tmp_path):
    """TD-116, design §4.8: `decide` is an act, gated like `send` — a session without the grant,
    or with it and not in the target's `controllers`, is refused with the standard line and the
    hook keeps waiting; a controller's answer reaches the hook, and its trail word names it rather
    than *you*, and it refills nothing (§4.10: a controller's act never restores the wake budget).
    A person's answer, no caller, is served as ever (`test_permission_roundtrip`)."""
    async with LocalClient() as person:
        (tmp_path / "lead").mkdir()  # a session, so a directory of its own (the anchor rule)
        lead = (
            await person.call(
                "create", name="lead", dir=str(tmp_path / "lead"), adapter="agentshell", argv=["bash", "--norc"]
            )
        )["id"]
        w = (await person.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True))["id"]

        async def hook():
            async with LocalClient() as h:
                return await h.call(
                    "hook", session=w, kind="permission", text="Bash: git push", tool_use_id="tu1", wait_seconds=5
                )

        task = asyncio.create_task(hook())
        await wait_state(person, w, "needs-you")
        async with LocalClient(caller=lead) as other:
            with pytest.raises(AgentError, match="needs the control grant"):
                await other.call("decide", id=w, tool_use_id="tu1", behavior="allow")
            await person.call("set_grants", id=lead, add=["control"])
            with pytest.raises(AgentError, match="not in its controllers"):
                await other.call("decide", id=w, tool_use_id="tu1", behavior="allow")
            assert not task.done() and (await person.call("get", id=w))["state"] == "needs-you"
            await person.call("set_controllers", id=w, add=[lead])
            refilled = (await person.call("get", id=w)).get("wake_refilled_at")
            await other.call("decide", id=w, tool_use_id="tu1", behavior="deny", reason="not from here")
        assert await task == {"behavior": "deny", "reason": "not from here"}
        assert agent._attention_how[f"{w}|state"] == "denied by lead"
        assert (await person.call("get", id=w)).get("wake_refilled_at") == refilled


async def test_a_session_never_answers_its_own_permission(agent, hookstub, tmp_path):
    """TD-119, design §4.8: a session acting on itself passes the gate, but not `decide` — a
    permission prompt exists so that someone other than the session approves the call. Refused
    with the grant and as its own controller too; the hook keeps waiting for a person."""
    async with LocalClient() as person:
        w = (await person.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True))["id"]
        await person.call("set_grants", id=w, add=["control"])

        async def hook():
            async with LocalClient() as h:
                return await h.call(
                    "hook", session=w, kind="permission", text="Bash: git push", tool_use_id="tu1", wait_seconds=5
                )

        task = asyncio.create_task(hook())
        await wait_state(person, w, "needs-you")
        async with LocalClient(caller=w) as me:
            with pytest.raises(AgentError, match="does not answer its own permission prompt"):
                await me.call("decide", id=w, tool_use_id="tu1", behavior="allow")
        assert not task.done() and (await person.call("get", id=w))["state"] == "needs-you"
        await person.call("decide", id=w, tool_use_id="tu1", behavior="allow", reason="ok")
        assert await task == {"behavior": "allow", "reason": "ok"}


async def test_permission_timeout_falls_to_terminal(agent, hookstub, tmp_path):
    async with LocalClient() as c:
        s = await c.call("create", name="t", dir=str(tmp_path), adapter=hookstub.name)
        sid = s["id"]
        res = await c.call("hook", session=sid, kind="permission", text="Edit: x", tool_use_id="tu2", wait_seconds=0.2)
        assert res is None
        st = await c.call("get", id=sid)
        assert st["state"] == "needs-you" and st["pending"]["kind"] == "question"


async def test_a_permission_answered_in_the_terminal_ends_its_waiter(agent, hookstub, tmp_path):
    """TD-629, design §4.2: a permission answered in the terminal used to ring again at the hook's
    timeout — the waiter stayed live and its timeout set *needs you* over the record's later `idle`.
    A later event of the same call (its `PostToolUse`), or one with no call (a `Stop`), ends it: the
    hook returns no decision, and past the wait the record still reads `idle` with no pending, the
    trail *answered in the terminal*. A parallel tool's end, naming another call, ends nothing and
    leaves the buttons up, but another call's start does (a pane Deny gives the asked call no end,
    TD-950); a permission that named no call is ended by any later event."""
    async with LocalClient() as c:
        sid = (await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name))["id"]

        async def hook(tid):
            async with LocalClient() as h:
                return await h.call(
                    "hook", session=sid, kind="permission", text="Bash: git push", tool_use_id=tid, wait_seconds=1
                )

        task = asyncio.create_task(hook("tu1"))
        await wait_state(c, sid, "needs-you")
        await agent.tick()
        agent._attention[f"{sid}|state"] = ("permission", "2026-09-20T00:00:00Z", "Bash: git push")
        async with LocalClient() as h:
            await h.call("hook", session=sid, state="working", event="PostToolUse:Read", tool_use_id="tu0", call="end")
            assert not task.done() and (await c.call("get", id=sid))["pending"]["tool_use_id"] == "tu1"
            await h.call("hook", session=sid, state="working", event="PostToolUse:Bash", tool_use_id="tu1")
        assert await task is None
        st = await c.call("get", id=sid)
        assert st["state"] == "working" and st["pending"] is None
        await agent.tick()
        got = (await c.call("inbox"))["trail"]
        assert [(e["kind"], e["how"]) for e in got] == [("permission", "answered in the terminal")]
        # a turn's end names no call: it ends the waiter too, and the wait running out changes nothing
        task = asyncio.create_task(hook("tu2"))
        await wait_state(c, sid, "needs-you")
        async with LocalClient() as h:
            await h.call("hook", session=sid, state="idle")
        assert await task is None
        await asyncio.sleep(1.2)
        st = await c.call("get", id=sid)
        assert st["state"] == "idle" and st["pending"] is None
        assert not agent._permission_waiting(sid)
        # another call starting on the main thread: the dialog was answered in the pane (TD-950)
        task = asyncio.create_task(hook("tu4"))
        await wait_state(c, sid, "needs-you")
        async with LocalClient() as h:
            await h.call("hook", session=sid, state="working", event="PreToolUse:Read", tool_use_id="tu5", call="start")
        assert await task is None
        async with LocalClient() as h:
            task = asyncio.create_task(h.call("hook", session=sid, kind="permission", text="Edit: x", wait_seconds=1))
            await wait_state(c, sid, "needs-you")
            async with LocalClient() as h2:
                await h2.call("hook", session=sid, state="working", event="PostToolUse:Edit", tool_use_id="tu3")
            assert await task is None
        assert (await c.call("get", id=sid))["state"] == "working"


async def test_subscribe_streams_changes(agent, tmp_path):
    async with LocalClient() as c, LocalClient() as sub:
        events = sub.subscribe()
        s = await c.call("create", name="s", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        seen = []
        async for ev in events:
            seen.append(ev)
            if ev.get("event") == "session" and ev["session"]["id"] == s["id"] and ev["session"]["state"] == "idle":
                break
        assert seen


async def test_second_subscriber_gets_a_snapshot_without_disturbing_the_first(agent, tmp_path):
    """TD-009: each subscriber has its own last-pushed map, so a new tab's full snapshot is not
    re-sent to every other tab, and a `gone` reaches every tab exactly once."""

    async def next_event(sub: LocalClient, timeout: float) -> dict:
        # the raw stream, not `subscribe()`'s generator: a timed-out `anext` leaves a generator broken
        return json.loads(await asyncio.wait_for(sub._reader.readline(), timeout))

    async with LocalClient() as c, LocalClient() as first, LocalClient() as second:
        s = await c.call("create", name="s", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        await wait_state(c, s["id"], "idle")
        await first.call("subscribe")
        got = await next_event(first, 5)
        assert got["event"] == "session" and got["session"]["id"] == s["id"]
        await second.call("subscribe")
        got = await next_event(second, 5)
        assert got["event"] == "session" and got["session"]["id"] == s["id"]  # the newcomer's snapshot
        with pytest.raises(TimeoutError):
            await next_event(first, 1.0)  # nothing changed for the first tab
        await c.call("kill", id=s["id"])
        await wait_state(c, s["id"], "exited")
        await c.call("remove", id=s["id"])
        for sub in (first, second):
            while (got := await next_event(sub, 5))["event"] != "gone":
                pass
            assert got["id"] == s["id"]
        with pytest.raises(TimeoutError):
            await next_event(first, 1.0)  # gone once, not once per push


async def test_create_in_new_worktree(agent, tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "t@t"],
        ["git", "config", "user.name", "t"],
    ):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "README").write_text("x")
    subprocess.run(["git", "add", "README"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    async with LocalClient() as c:
        s = await c.call(
            "create", name="td 9", dir=str(repo), adapter="shell", argv=["bash", "--norc"], worktree="td-9"
        )
        assert s["dir"] == str(repo / ".claude" / "worktrees" / "td-9") and s["repo"] == str(repo)
        assert (repo / ".claude" / "worktrees" / "td-9" / "README").is_file()
        assert s["worktree_made"] is True  # this start made it, so its close may reap it (TD-979)
        with pytest.raises(AgentError, match="letters, digits"):
            await c.call("create", name="bad", dir=str(repo), adapter="shell", worktree="a b")


async def test_worktree_made_is_inherited_at_the_same_dir_and_false_for_a_found_worktree(agent, tmp_path):
    """Design §4.1 *A close reaps the worktree it made* (TD-979): a create under a closed holder's name that
    reuses its worktree at the same `dir` inherits `worktree_made`; a worktree the start found is *not made
    here*, and so is a plain directory."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "t@t"]):
        subprocess.run(cmd, cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    (repo / "README").write_text("x")
    subprocess.run(["git", "add", "README"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    found = repo / ".claude" / "worktrees" / "found"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "found", str(found)], cwd=repo, check=True)
    shell = {"adapter": "shell", "argv": ["bash", "--norc"]}
    async with LocalClient() as c:
        first = await c.call("create", name="w", dir=str(repo), worktree="w", **shell)
        assert first["worktree_made"] is True
        await c.call("close", id=first["id"])
        again = await c.call("create", name="w", dir=str(repo), worktree="w", **shell)
        assert again["supersedes"][0]["id"] == first["id"] and again["worktree_made"] is True  # a restart's
        by_hand = await c.call("create", name="f", dir=str(repo), worktree="found", **shell)
        assert by_hand["worktree_made"] is False
        plain = await c.call("create", name="p", dir=str(tmp_path), **shell)
        assert plain["worktree_made"] is False


def test_the_migration_marks_a_team_members_worktree_once_and_never_a_false():
    from sessionorc.agent import _migrate_made

    def rec(**kw):
        return Session(id="x", name="x", kind="interactive", adapter="shell", dir="/d", host="h", **kw)

    member = rec(worktree="m", team="t", unattended=True)
    assert _migrate_made(member, "h") and member.worktree_made is True
    assert not _migrate_made(member, "h") and member.worktree_made is True  # idempotent
    for kw in (
        {"worktree": "m", "team": "t", "unattended": True, "worktree_made": False},  # a post-build *not made here*
        {"worktree": "m", "team": "", "unattended": True},  # a person's worktree-named session
        {"worktree": "m", "team": "t", "unattended": False},
        {"worktree": None, "team": "t", "unattended": True},
    ):
        other = rec(**kw)
        assert not _migrate_made(other, "h") and other.worktree_made == kw.get("worktree_made")
    elsewhere = rec(worktree="m", team="t", unattended=True)
    assert not _migrate_made(elsewhere, "another-host")  # the node that holds it marks it


async def test_occupancy_sees_own_and_external_sessions(agent, tmp_path, monkeypatch):
    from sessionorc import adapters
    from sessionorc.adapters import ExternalSession, LaunchSpec

    class Ext:
        name = "ext-tool"
        state_source = "hook"

        def launch(self, *, profile, resume, prompt, unattended, cwd, name=""):
            return LaunchSpec(argv=["bash", "--norc"])

        def classify(self, pane, tail):
            return None

        def external_sessions(self):
            return [
                ExternalSession(
                    adapter="ext-tool",
                    cwd=str(tmp_path / "vscode"),
                    name="editor-session",
                    tool_id="ext-1",
                    status="busy",
                )
            ]

    adapters.load_all()  # the registry must hold the built-ins before we add to it
    monkeypatch.setitem(adapters._REGISTRY, "ext-tool", Ext())
    (tmp_path / "vscode").mkdir()
    (tmp_path / "free").mkdir()
    async with LocalClient() as c:
        occ = await c.call("occupancy", dir=str(tmp_path / "vscode"))
        assert occ["occupants"] == ["editor-session (ext-tool, outside shiftlead, busy)"]
        assert (await c.call("occupancy", dir=str(tmp_path / "free")))["occupants"] == []
        with pytest.raises(AgentError, match="outside shiftlead"):
            await c.call("create", name="x", dir=str(tmp_path / "vscode"), adapter="ext-tool")
        # shells are exempt, and a shell in that directory does not occupy it either
        sh = await c.call("create", name="sh", dir=str(tmp_path / "vscode"), adapter="shell", argv=["bash", "--norc"])
        assert (await c.call("occupancy", dir=str(tmp_path / "vscode")))["occupants"] == [
            "editor-session (ext-tool, outside shiftlead, busy)"
        ]
        # our own live agent session occupies its directory
        own = await c.call("create", name="own", dir=str(tmp_path / "free"), adapter="ext-tool")
        occ = await c.call("occupancy", dir=str(tmp_path / "free"))
        assert occ["occupants"] == [f"{own['id']} (working)"]
        await c.call("kill", id=sh["id"])
        await c.call("kill", id=own["id"])


def _bare(windows):
    """A reading's windows without the age, source and history each carries (TD-233 slice 2)."""
    return [{k: w[k] for k in ("label", "pct", "resets")} for w in windows]


async def test_limited_from_usage_cap(agent, hookstub, tmp_path, monkeypatch):
    """TD-001: a profile at 100% of a window makes its interactive sessions `limited` with the reset
    time; the cap lifting (or the reset time passing) brings them back to `working`; a session that
    needs you keeps that; subscribers get the usage figure. TD-073: the windows are a list the
    adapter labels, and **any** of them at 100% is the cap — the core names none of them."""
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr("sessionorc.agent_common.USAGE_FRESH", 0.0)
    soon = (datetime.now(UTC) + timedelta(hours=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    async with LocalClient() as c, LocalClient() as sub:
        s = await c.call("create", name="cap", dir=str(tmp_path), adapter="hookstub", profile="p1")
        await sub.call("subscribe")
        hookstub.usage_value = {
            "windows": [{"label": "5h", "pct": 100, "resets": soon}, {"label": "wk", "pct": 12, "resets": None}]
        }
        got = await wait_state(c, s["id"], "limited")
        assert got["pending"] == {
            "kind": "limit",
            "text": f"5h cap · resets {soon[11:16]}Z",
            "deadline": None,
            "tool_use_id": None,
        }
        assert got["confidence"] == "hook"
        assert (await c.call("usage"))["p1"]["windows"][0]["pct"] == 100
        while (ev := json.loads(await asyncio.wait_for(sub._reader.readline(), 5)))["event"] != "usage":
            pass
        assert ev["profile"] == "p1" and ev["usage"]["windows"][0]["pct"] == 100
        # the window resets: back to what it was (working)
        hookstub.usage_value = {
            "windows": [{"label": "5h", "pct": 3, "resets": soon}, {"label": "wk", "pct": 12, "resets": None}]
        }
        await wait_state(c, s["id"], "working")
        # an idle session comes back idle, not working — no hook would correct a wrong `working`
        await c.call("hook", session=s["id"], state="idle")
        hookstub.usage_value = {
            "windows": [{"label": "5h", "pct": 100, "resets": "garbage"}, {"label": "wk", "pct": 12, "resets": None}]
        }
        got = await wait_state(c, s["id"], "limited")
        assert got["pending"]["text"] == "5h cap · resets unknown"
        hookstub.usage_value = {
            "windows": [{"label": "5h", "pct": 3, "resets": soon}, {"label": "wk", "pct": 12, "resets": None}]
        }
        await wait_state(c, s["id"], "idle")
        # a cap whose reset time is already behind us is no cap
        past = (datetime.now(UTC) - timedelta(minutes=1)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        hookstub.usage_value = {
            "windows": [{"label": "5h", "pct": 100, "resets": past}, {"label": "wk", "pct": 12, "resets": None}]
        }
        await asyncio.sleep(0.8)
        assert (await c.call("get", id=s["id"]))["state"] == "idle"  # unchanged
        # needs-you is never overridden by a cap
        await c.call("hook", session=s["id"], state="needs-you", pending={"kind": "question", "text": "a or b?"})
        hookstub.usage_value = {
            "windows": [{"label": "5h", "pct": 5, "resets": None}, {"label": "wk", "pct": 100, "resets": soon}]
        }
        await asyncio.sleep(0.8)
        assert (await c.call("get", id=s["id"]))["state"] == "needs-you"
        hookstub.usage_value = None
        await c.call("kill", id=s["id"])


async def test_limited_from_one_daily_window(agent, hookstub, tmp_path, monkeypatch):
    """TD-073 *Done when*: an adapter whose quota is **one daily window** — no Claude field name
    anywhere — drives `limited` with its own label, and its profile leaves the top bar's figure
    once no live session runs under it."""
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr("sessionorc.agent_common.USAGE_FRESH", 0.0)
    soon = (datetime.now(UTC) + timedelta(hours=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    async with LocalClient() as c:
        s = await c.call("create", name="daily", dir=str(tmp_path), adapter="hookstub", profile="pd")
        hookstub.usage_value = {"windows": [{"label": "day", "pct": 100, "resets": soon}], "fetched": soon}
        got = await wait_state(c, s["id"], "limited")
        assert got["pending"]["text"] == f"day cap · resets {soon[11:16]}Z"
        assert _bare((await c.call("usage"))["pd"]["windows"]) == [{"label": "day", "pct": 100, "resets": soon}]
        # only profiles a live session runs under are shown: the record goes, and so does the figure
        hookstub.usage_value = None
        await c.call("kill", id=s["id"])
        for _ in range(40):
            if "pd" not in await c.call("usage"):
                break
            await asyncio.sleep(0.2)
        assert "pd" not in await c.call("usage")


def _last_send(agent, sid: str) -> str | None:
    s = agent.sessions.get(sid)
    return s.sends[-1].id if s and s.sends else None


async def _typed(agent, sid: str, mark: str | None) -> None:
    """Until the send just started has typed its text into the pane: its `sends` entry written and
    the pane's typing lock free again (TD-078). A fixed sleep here raced the paste under a loaded
    run — the hooks standing in for the tool then landed while the prompt was still being typed,
    before `rpc_send` took its baseline, and the wait read the idle they left as a stall."""
    for _ in range(250):
        lock = agent._typing.get(sid)
        if _last_send(agent, sid) != mark and not (lock and lock.locked()):
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"the send to {sid} never finished typing")


async def test_send_wait_three_outcomes(agent, hookstub, tmp_path, monkeypatch):
    """TD-016: `send(wait=True)` returns the settled record, or errors prompt-stalled / timeout.
    Hook events stand in for Claude Code's UserPromptSubmit → Stop."""
    monkeypatch.setattr("sessionorc.agent_common.SEND_STALL_SECONDS", 0.6)
    async with LocalClient() as c, LocalClient() as feeder:
        s = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")

        # settled: the prompt is taken (working) and the turn ends (idle)
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="do it", wait=True, timeout=5))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="working")
        await asyncio.sleep(0.2)
        assert not task.done()  # started, not settled
        await feeder.call("hook", session=s["id"], state="idle")
        got = await asyncio.wait_for(task, 5)
        assert got["id"] == s["id"] and got["state"] == "idle"

        # a permission counts as settled too: the caller can see what it is waiting on
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="again", wait=True, timeout=5))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="working")
        await feeder.call(
            "hook", session=s["id"], state="needs-you", pending={"kind": "question", "text": "which one?"}
        )
        got = await asyncio.wait_for(task, 5)
        assert got["state"] == "needs-you" and got["pending"]["text"] == "which one?"
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")

        # prompt-stalled: nothing reacts
        with pytest.raises(AgentError, match="prompt-stalled"):
            await c.call("send", id=s["id"], text="hello?", wait=True, timeout=5)

        # timeout: taken, never settles
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="long", wait=True, timeout=0.8))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="working")
        with pytest.raises(AgentError, match="timeout: .* still working"):
            await task
        assert (await c.call("get", id=s["id"]))["state"] == "working"  # nothing re-sent, nothing changed

        # busy at send: the prompt is queued behind the current turn. That turn ending is not the
        # confirmation; the *next* turn starting and settling is.
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="queued", wait=True, timeout=5))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="idle")  # the current turn ends
        await asyncio.sleep(0.3)
        assert not task.done()
        await feeder.call("hook", session=s["id"], state="working")  # the queued prompt is taken
        await asyncio.sleep(0.2)
        assert not task.done()
        await feeder.call("hook", session=s["id"], state="idle")
        assert (await asyncio.wait_for(task, 5))["state"] == "idle"
        # busy, and the whole queued turn runs between two polls (idle, working, idle back to back):
        # settled, never a false prompt-stalled
        await feeder.call("hook", session=s["id"], state="working")
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="fast", wait=True, timeout=5))
        await _typed(agent, s["id"], mark)
        for st in ("idle", "working", "idle"):
            await feeder.call("hook", session=s["id"], state=st)
        assert (await asyncio.wait_for(task, 5))["state"] == "idle"
        # busy, and the current turn stops on a question: returned as is, the prompt still queued
        await feeder.call("hook", session=s["id"], state="working")
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="queued2", wait=True, timeout=5))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="needs-you", pending={"kind": "question", "text": "hm?"})
        assert (await asyncio.wait_for(task, 5))["state"] == "needs-you"
        # busy, the current turn ends, and nothing takes the queued prompt: prompt-stalled
        await feeder.call("hook", session=s["id"], state="working")
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="queued3", wait=True, timeout=5))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="idle")
        with pytest.raises(AgentError, match="prompt-stalled"):
            await task
        # removed while waiting, with no timeout: a clear error, not a format crash
        await feeder.call("hook", session=s["id"], state="idle")
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="bye", wait=True))
        await _typed(agent, s["id"], mark)
        await feeder.call("kill", id=s["id"])  # `c` is busy with the send: one request per connection
        await wait_state(feeder, s["id"], "exited")
        got = await asyncio.wait_for(task, 5)  # an exit is a transition and a settled state
        assert got["state"] == "exited"
        await feeder.call("remove", id=s["id"])
        # a record that vanishes mid-wait (no timeout): a clear error, not a format crash
        s = await feeder.call("create", name="w2", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(feeder, s["id"], "idle")
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="gone", wait=True))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="working")
        await asyncio.sleep(0.2)
        agent._forget(s["id"])  # what a remove does to the record, without the exited precondition
        with pytest.raises(AgentError, match="removed: .* went away"):
            await task
        agent.tmux.kill_session(s["id"])


async def test_send_wait_ends_when_its_id_is_taken_by_another_record(agent, hookstub, tmp_path):
    """TD-261: a `send --wait` with no timeout ends as `removed` when the record it typed into is
    forgotten and its id is another record's before the wait's next poll — what the tick does to a
    forgotten record's live pane (it adopts it as a shell), and what hung the test above on CI."""
    async with LocalClient() as c, LocalClient() as feeder:
        s = await feeder.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(feeder, s["id"], "idle")
        mark = _last_send(agent, s["id"])
        task = asyncio.create_task(c.call("send", id=s["id"], text="gone", wait=True))
        await _typed(agent, s["id"], mark)
        await feeder.call("hook", session=s["id"], state="working")
        await asyncio.sleep(0.2)
        agent._forget(s["id"])
        # no await between the two: the wait never sees the id empty
        agent.sessions[s["id"]] = Session(id=s["id"], name="w", kind="interactive", adapter="shell", dir="")
        try:
            with pytest.raises(AgentError, match="removed: .* went away"):
                await asyncio.wait_for(task, 5)
        finally:
            agent.sessions.pop(s["id"], None)
            agent.tmux.kill_session(s["id"])


async def test_send_wait_hook_lands_while_typing(agent, hookstub, tmp_path, monkeypatch):
    """TD-204: the tool's UserPromptSubmit lands the moment Enter does, while `_type` is still
    confirming the composer emptied. The baseline is read before the paste, so this prompt's own
    turn is its start — never taken for a busy session's turn, with a further one waited for."""
    monkeypatch.setattr("sessionorc.agent_common.SEND_STALL_SECONDS", 0.6)
    typed = agent._type
    during: list[str] = []

    async with LocalClient() as c, LocalClient() as feeder, LocalClient() as tool:

        async def slow_type(sid, adapter, text):
            await typed(sid, adapter, text)  # the Enter has landed
            for st in during:  # the tool's hooks, on a connection of their own
                await tool.call("hook", session=sid, state=st)
            await asyncio.sleep(0.3)  # still polling the composer

        monkeypatch.setattr(agent, "_type", slow_type)
        s = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")

        # idle at send, the turn starts during the typing and ends after it: settled on this turn
        during[:] = ["working"]
        task = asyncio.create_task(c.call("send", id=s["id"], text="do it", wait=True, timeout=5))
        await wait_state(feeder, s["id"], "working")
        await asyncio.sleep(0.5)
        assert not task.done()  # started, not settled
        await feeder.call("hook", session=s["id"], state="idle")
        assert (await asyncio.wait_for(task, 5))["state"] == "idle"

        # idle at send, the whole turn runs while typing: already started and settled
        during[:] = ["working", "idle"]
        got = await c.call("send", id=s["id"], text="quick", wait=True, timeout=5)
        assert got["state"] == "idle"

        # busy at send, the current turn ends and this prompt is taken while typing: its end settles it
        await feeder.call("hook", session=s["id"], state="working")
        during[:] = ["idle", "working"]
        task = asyncio.create_task(c.call("send", id=s["id"], text="queued", wait=True, timeout=5))
        await asyncio.sleep(0.8)  # past the stall window, and no prompt-stalled: the start was seen
        assert not task.done()
        await feeder.call("hook", session=s["id"], state="idle")
        assert (await asyncio.wait_for(task, 5))["state"] == "idle"
        agent.tmux.kill_session(s["id"])


async def test_a_closed_record_stays_closed_when_its_run_says_it_ended(agent, hookstub, tmp_path):
    """Design §4.2 *Close*, TD-200 (3): `ao close` kills the pane, and the tool's SessionEnd for
    the run it killed lands after the close. Applied, it turned the record `exited` — a card that
    read EXITED and offered Forget, and a record the day-long keep (which reads only `closed`) never
    forgot. A closed record takes no state from a hook."""
    async with LocalClient() as c, LocalClient() as feeder:
        s = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        closed = await c.call("close", id=s["id"])
        assert closed["state"] == "closed" and closed["closed_at"]
        for state in ("exited", "working"):
            await feeder.call("hook", session=s["id"], state=state)
        got = await c.call("get", id=s["id"])
        assert got["state"] == "closed" and got["closed_at"] == closed["closed_at"]


async def test_a_killed_runs_late_end_leaves_the_resumed_record_as_it_was(agent, hookstub, tmp_path, monkeypatch):
    """Design §4.2 the `SessionEnd` row, TD-822: a kill, a new run under the same id at once, and then
    the killed run's own SessionEnd (Claude Code runs it on the kill's hangup) — the resume keeps
    the tool's session id, so only the kill's time tells the runs apart. Dropped once; a second
    `exited` is the new run's own, and past the grace the killed run's end is read again."""
    async with LocalClient() as c, LocalClient() as feeder:
        s = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        await c.call("kill", id=s["id"])
        again = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        assert again["id"] == s["id"]
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        await feeder.call("hook", session=s["id"], state="exited", reason="other")  # the killed run's
        got = await c.call("get", id=s["id"])
        assert got["state"] == "idle" and got["confidence"] == "hook"
        await feeder.call("hook", session=s["id"], state="exited", reason="exit")  # the new run's own
        await wait_state(c, s["id"], "exited")

        await c.call("kill", id=s["id"])  # the killed run's end lands before the resume: nothing left to drop
        await feeder.call("hook", session=s["id"], state="exited", reason="other")
        await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        await feeder.call("hook", session=s["id"], state="exited", reason="exit")
        await wait_state(c, s["id"], "exited")

        monkeypatch.setattr("sessionorc.agent_tick.KILLED_END_GRACE", 0.0)
        await c.call("kill", id=s["id"])
        await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        await feeder.call("hook", session=s["id"], state="exited", reason="other")  # past the grace: applied
        await wait_state(c, s["id"], "exited")
        agent.tmux.kill_session(s["id"])


async def test_a_queued_end_inside_the_kills_grace_is_judged_by_its_stamp(agent, hookstub, tmp_path):
    """TD-822, TD-842: a queued event carries `at`, so its stamp tells the runs apart and the kill-time
    drop does not apply. Inside the grace, a queued `exited` stamped before the new run's live hook is
    the killed run's (skipped as stale); one stamped after it is the new run's own end, and applies."""
    async with LocalClient() as c, LocalClient() as feeder:
        s = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        killed = time.time()
        await c.call("kill", id=s["id"])
        await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        agent._apply_event(s["id"], {"state": "exited", "reason": "other", "at": killed}, queued=True)
        assert agent.sessions[s["id"]].state == "idle", "the killed run's end, stamped before the new run's hook"
        assert s["id"] in agent._killed_run_at, "a queued event spends nothing of the kill's mark"
        agent._apply_event(s["id"], {"state": "exited", "reason": "exit", "at": time.time() + 1}, queued=True)
        assert agent.sessions[s["id"]].state == "exited", "the new run's own end, queued: applied"
        agent.tmux.kill_session(s["id"])


async def test_send_to_an_exited_record_is_refused_in_words(agent, hookstub, tmp_path):
    """Design §4.5a *Focus composer*, TD-078: a record with no turn to type into is refused by the
    **host agent**, not only by the page that disables its composer. Until 2026-09-20 an `exited`
    record was not: the paste went to tmux, which answered `no current target` — a tmux error for
    a question about a record, naming neither the session that had gone nor when. It is what a CI
    flake looked like, and the reason it read as a race rather than as a send to a dead pane."""
    async with LocalClient() as c, LocalClient() as feeder:
        s = await c.call("create", name="w", dir=str(tmp_path), adapter="hookstub")
        await feeder.call("hook", session=s["id"], state="idle")
        await wait_state(c, s["id"], "idle")
        await c.call("kill", id=s["id"])
        await wait_state(c, s["id"], "exited")
        for call, kw in (("send", {"text": "anyone?"}), ("keys", {"keys": ["Enter"]})):
            with pytest.raises(AgentError, match="has exited.*no turn to type into"):
                await c.call(call, id=s["id"], **kw)
        # and it is the record's state that refuses, not a missing pane: nothing was typed
        assert (await c.call("get", id=s["id"]))["sends"] == []


async def test_a_session_started_outside_shiftlead_gets_no_card(agent, hookstub, tmp_path):
    """Design §4.1 (2026-09-17): a live session the adapter sees outside shiftlead is not shown —
    the Org is what shiftlead started or adopted, and a person's own session is theirs. The registry
    is still read where the anchor rule needs it (`occupancy`, tested above)."""
    from sessionorc.adapters import ExternalSession

    hookstub.external = [
        ExternalSession(adapter="hookstub", cwd=str(tmp_path / "vscode"), name="editor", tool_id="u-1", status="busy")
    ]
    async with LocalClient() as c:
        await asyncio.sleep(4 * FAST_TICK)  # several ticks: a card would have appeared by now
        assert await c.call("list") == []
        with pytest.raises(AgentError, match="no session"):
            await c.call("get", id="ext-u-1")


async def test_send_confirms_the_submit(agent, composerstubs, tmp_path, monkeypatch):
    """TD-027: every `send` waits for the paste to paint, presses Enter, and confirms the composer
    emptied — one `C-m` retry, then `prompt-stuck`. Faint text painted back into the composer (a
    tool's suggested next prompt) does not count as content."""
    monkeypatch.setattr("sessionorc.agent_common.SUBMIT_SECONDS", 0.6)

    async def submitted(sid: str) -> list[str]:
        return [t for t in await agent.rpc_tail(sid, 20) if t.startswith("SUBMITTED ")]

    async def create(name: str, adapter: str) -> str:
        (tmp_path / name).mkdir()
        s = await c.call("create", name=name, dir=str(tmp_path / name), adapter=adapter)
        # a child python's start and first paint: seconds under a loaded suite, so the bound is wide (TD-1050)
        assert await agent._poll(lambda: _painted(s["id"]), 30), "the composer child never painted its prompt"
        return s["id"]

    async def _painted(sid: str) -> bool:
        return any(t.startswith(">>") for t in await agent.rpc_tail(sid, 3))

    async with LocalClient() as c:
        # a well-behaved pane: one Enter, one submit, and the faint echo afterwards is not "stuck"
        s0 = await create("c0", "composer0")
        await c.call("send", id=s0, text="first prompt")
        assert await submitted(s0) == ["SUBMITTED first prompt"]
        await c.call("send", id=s0, text="second prompt")  # composer holds faint "first prompt" here
        assert await submitted(s0) == ["SUBMITTED first prompt", "SUBMITTED second prompt"]

        # the swallow: Enter lost, C-m lands, one submit, no duplicate text
        s1 = await create("c1", "composer1")
        await c.call("send", id=s1, text="retried prompt")
        assert await submitted(s1) == ["SUBMITTED retried prompt"]

        # both lost: honest failure, the text left in the composer, nothing submitted
        s2 = await create("c2", "composer2")
        with pytest.raises(AgentError, match="prompt-stuck"):
            await c.call("send", id=s2, text="stuck prompt")
        assert await submitted(s2) == []
        assert any(t.rstrip().endswith(">> stuck prompt") for t in await agent.rpc_tail(s2, 5))


async def test_send_into_a_pane_in_copy_mode_submits(agent, composerstubs, tmp_path):
    """TD-667, design §4.3 *Prompt injection*: a pane a person scrolled back is in tmux's copy mode,
    where the Enter is the mode's and the prompt would stick. Every send leaves copy mode first."""

    def in_mode(sid: str) -> str:
        return agent.tmux.run("display-message", "-p", "-t", f"={sid}:", "#{pane_in_mode}").stdout.strip()

    async with LocalClient() as c:
        (tmp_path / "cm").mkdir()
        sid = (await c.call("create", name="cm", dir=str(tmp_path / "cm"), adapter="composer0"))["id"]
        assert await agent._poll(lambda: _any_row(agent, sid, ">>"), 5), "the composer child never painted"
        agent.tmux.run("copy-mode", "-u", "-t", f"={sid}:")
        assert in_mode(sid) == "1"
        await c.call("send", id=sid, text="from a scrolled pane")
        assert [t for t in await agent.rpc_tail(sid, 20) if t.startswith("SUBMITTED ")] == [
            "SUBMITTED from a scrolled pane"
        ]
        assert in_mode(sid) == "0"


async def _any_row(agent, sid: str, prefix: str) -> bool:
    return any(t.startswith(prefix) for t in await agent.rpc_tail(sid, 3))


async def test_orchestrate_grant_gates_acting_rpcs(agent, tmp_path):
    """Design §4.8, §9 invariant 11: a session acting on another session needs `control`;
    self, no caller, and every read pass; `set_grants` is a person's (or a granted session's)."""
    async with LocalClient() as person:
        a = (
            await person.call(
                "create", name="a", dir=_own(tmp_path, "a"), adapter="agentshell", argv=["bash", "--norc"]
            )
        )["id"]
        # b is a worker (`unattended`): an interactive b would be refused for a different reason,
        # §9 invariant 5, which has its own test below
        b = (
            await person.call(
                "create",
                name="b",
                dir=_own(tmp_path, "b"),
                adapter="agentshell",
                argv=["bash", "--norc"],
                unattended=True,
            )
        )["id"]
        assert (await person.call("get", id=a))["capabilities"] == []
        async with LocalClient(caller=a) as worker:
            # session → other: refused for every acting RPC, one message
            for method, params in (
                ("send", {"id": b, "text": "echo no"}),
                ("keys", {"id": b, "keys": ["Enter"]}),
                ("kill", {"id": b}),
                ("close", {"id": b}),
                ("set_mode", {"id": b, "unattended": True}),
                ("remove", {"id": b}),
                ("decide", {"id": b, "tool_use_id": "tu", "behavior": "allow"}),  # TD-116
                ("create", {"name": "c", "dir": _own(tmp_path, "c"), "adapter": "agentshell"}),
                ("set_grants", {"id": a, "add": ["control"]}),  # no self-grant
                ("set_grants", {"id": b, "add": ["control"]}),
            ):
                with pytest.raises(AgentError, match="needs the control grant"):
                    await worker.call(method, **params)
            assert (await person.call("get", id=b))["state"] != "closed"
            # session → self: allowed
            await worker.call("send", id=a, text="echo SELF-OK")
            assert (await worker.call("set_mode", id=a, unattended=True))["unattended"] is True
            # reads are never gated
            assert b in [s["id"] for s in await worker.call("list")]
            assert (await worker.call("get", id=b))["id"] == b
            assert isinstance(await worker.call("tail", id=b, lines=3), list)
            assert (await worker.call("explain", id=b, lines=3))["id"] == b
            # unknown caller: a session this agent never started holds no grant
            async with LocalClient(caller="ao-stranger") as stranger:
                with pytest.raises(AgentError, match="needs the control grant"):
                    await stranger.call("kill", id=b)
            # a person grants; the next call the session makes sees it
            with pytest.raises(AgentError, match="unknown grant"):
                await person.call("set_grants", id=a, add=["root"])
            granted = await person.call("set_grants", id=a, add=["control"])
            assert granted["capabilities"] == ["control"]
            # …and the grant alone is still not enough (TD-036): the second half of the gate is
            # membership, and b's list is empty, which means nobody may act on it.
            with pytest.raises(AgentError, match="not in its controllers — nobody may act on it"):
                await worker.call("send", id=b, text="echo FROM-A")
            assert (await person.call("set_controllers", id=b, add=[a]))["controllers"] == [a]
            await worker.call("send", id=b, text="echo FROM-A")
            # create adds the creator, so a may act on what it started without a second call
            c = await worker.call(
                "create",
                name="c",
                dir=_own(tmp_path, "c"),
                adapter="agentshell",
                argv=["bash", "--norc"],
                unattended=True,
            )
            assert c["capabilities"] == []
            assert c["controllers"] == [a]
            await worker.call("send", id=c["id"], text="echo MINE")
            killed = await worker.call("kill", id=b)
            assert killed["state"] == "exited"
            # revoked: refused again on the very next call, and the grant half is reported first
            assert (await person.call("set_grants", id=a, remove=["control"]))["capabilities"] == []
            with pytest.raises(AgentError, match="needs the control grant"):
                await worker.call("kill", id=c["id"])
        # `capabilities` at create, and it survives the store round trip
        d = await person.call(
            "create",
            name="d",
            dir=_own(tmp_path, "d"),
            adapter="agentshell",
            argv=["bash", "--norc"],
            capabilities=["control"],
        )
        assert d["capabilities"] == ["control"]
        assert json.loads((paths.sessions_dir() / f"{d['id']}.json").read_text())["capabilities"] == ["control"]
        with pytest.raises(AgentError, match="unknown grant"):
            await person.call("create", name="e", dir=_own(tmp_path, "e"), adapter="agentshell", capabilities=["sudo"])
        for sid in (a, c["id"], d["id"]):
            await person.call("kill", id=sid)


async def test_controllers_are_the_gate_s_second_half(agent, tmp_path):
    """Design §4.8, §9 invariant 11, TD-036 step 1: an acting RPC needs the `control` grant
    *and* the caller in the target's `controllers`. Empty (the default) means nobody may act;
    several controllers are allowed and none is privileged; a session may not edit its own list;
    create adds the creator and may not hand out a grant it does not hold; a person is unaffected
    throughout; and the list survives the store."""
    async with LocalClient() as person:

        def mk(n: str):
            return person.call("create", name=n, dir=_own(tmp_path, n), adapter="agentshell", argv=["bash", "--norc"])

        ui, backend, shared = [(await mk(n))["id"] for n in ("ui", "backend", "shared")]
        await person.call("set_mode", id=shared, unattended=True)  # a worker: §9 invariant 5 is tested apart
        for orc in (ui, backend):
            await person.call("set_grants", id=orc, add=["control"])
        # the empty default: granted, but a member of nothing
        assert (await person.call("get", id=shared))["controllers"] == []
        async with LocalClient(caller=ui) as ui_orc, LocalClient(caller=backend) as backend_orc:
            with pytest.raises(AgentError, match="nobody may act on it"):
                await ui_orc.call("send", id=shared, text="echo no")
            # two controllers over one session: both act, neither is privileged
            assert (await person.call("set_controllers", id=shared, add=[ui, backend]))["controllers"] == [
                ui,
                backend,
            ]
            await ui_orc.call("send", id=shared, text="echo ui")
            await backend_orc.call("send", id=shared, text="echo backend")
            # removing one leaves the other: the refusal names who does hold it
            await person.call("set_controllers", id=shared, remove=[ui])
            with pytest.raises(AgentError, match=f"it is controlled by {backend}"):
                await ui_orc.call("send", id=shared, text="echo no")
            await backend_orc.call("send", id=shared, text="echo still-mine")
            # control is handed on, never seized: a controller may add another, but a granted
            # session that controls nothing here may not add itself
            await backend_orc.call("set_controllers", id=shared, add=[ui])
            rogue = (await mk("rogue"))["id"]
            await person.call("set_grants", id=rogue, add=["control"])
            async with LocalClient(caller=rogue) as rogue_orc:
                with pytest.raises(AgentError, match="not in its controllers"):
                    await rogue_orc.call("set_controllers", id=shared, add=[rogue])
            await person.call("kill", id=rogue)
        # a session may not edit its own controllers, even holding the grant: it could drop the
        # controller watching it, which is the one thing membership exists to prevent
        async with LocalClient(caller=shared) as itself:
            await person.call("set_grants", id=shared, add=["control"])
            with pytest.raises(AgentError, match="not in its controllers"):
                await itself.call("set_controllers", id=shared, remove=[ui, backend])
            with pytest.raises(AgentError, match="cannot be its own controller"):
                await person.call("set_controllers", id=shared, add=[shared])
            # …but self-action that is not about authority still passes (§4.8)
            assert (await itself.call("set_mode", id=shared, unattended=True))["unattended"] is True
        # create: the creator is added, and the child's grants may not exceed the creator's
        async with LocalClient(caller=ui) as ui_orc:
            child = await ui_orc.call(
                "create", name="child", dir=_own(tmp_path, "child"), adapter="agentshell", argv=["bash", "--norc"]
            )
            assert child["controllers"] == [ui]
            grandchild_ok = await ui_orc.call(
                "create",
                name="gkid",
                dir=_own(tmp_path, "gkid"),
                adapter="agentshell",
                argv=["bash", "--norc"],
                capabilities=["control"],
                controllers=[backend],
            )
            assert grandchild_ok["capabilities"] == ["control"]  # ui holds it, so it may pass it on
            assert grandchild_ok["controllers"] == [ui, backend]  # creator first, then what was asked for
        async with LocalClient(caller=shared) as ungranted:
            await person.call("set_grants", id=shared, remove=["control"])
            with pytest.raises(AgentError, match="needs the control grant"):
                await ungranted.call("create", name="nope", dir=_own(tmp_path, "nope"), adapter="agentshell")
        # a person's create has no caller, so the new record starts with only what was asked for
        lone = await person.call(
            "create", name="lone", dir=_own(tmp_path, "lone"), adapter="agentshell", argv=["bash", "--norc"]
        )
        assert lone["controllers"] == []
        # the list survives the store, like `capabilities` (§4.8: it is reloaded with the record)
        assert json.loads((paths.sessions_dir() / f"{child['id']}.json").read_text())["controllers"] == [ui]
        for sid in (ui, backend, shared, child["id"], grandchild_ok["id"], lone["id"]):
            await person.call("kill", id=sid)


async def test_a_present_caller_is_a_session_however_odd_its_type(agent, tmp_path):
    """Review 2026-09-13: only an *absent* `caller` is a person. The socket takes raw JSON from any
    local process, so a caller that is falsy but present — 0, "", [], {}, false — must not read as
    "no caller" and skip both halves of the gate. Also pins the two ids `_gate` leaves to the
    method: a registry-only record and a missing `id`."""
    async with LocalClient() as person:
        victim = await person.call(
            "create", name="v", dir=_own(tmp_path, "v"), adapter="agentshell", argv=["bash", "--norc"]
        )
        vid = victim["id"]

        async def raw(req: dict) -> dict:
            r, w = await asyncio.open_unix_connection(str(paths.socket_path()))
            w.write((json.dumps(req) + "\n").encode())
            await w.drain()
            line = await r.readline()
            w.close()
            return json.loads(line)

        for odd in (0, "", [], {}, False):
            resp = await raw({"id": 1, "method": "kill", "params": {"id": vid}, "caller": odd})
            assert "needs the control grant" in resp.get("error", ""), odd
        assert (await person.call("get", id=vid))["state"] != "exited"
        # absent: a person, and allowed exactly as before
        assert (await raw({"id": 2, "method": "set_mode", "params": {"id": vid, "unattended": True}}))["result"]
        # a granted non-member still cannot reach it through an odd caller either
        orc = (
            await person.call(
                "create", name="o", dir=_own(tmp_path, "o"), adapter="agentshell", argv=["bash", "--norc"]
            )
        )["id"]
        await person.call("set_grants", id=orc, add=["control"])
        async with LocalClient(caller=orc) as orc_client:
            with pytest.raises(AgentError, match="not in its controllers"):
                await orc_client.call("kill", id=vid)
            # a registry-only id and a missing id are refused by the method, not by the gate
            with pytest.raises(AgentError, match="started outside shiftlead|no session"):
                await orc_client.call("kill", id="ao-not-a-record")
            with pytest.raises(AgentError, match="bad params"):
                await orc_client.call("kill")
        for sid in (vid, orc):
            await person.call("kill", id=sid)


async def test_interactive_sessions_are_out_of_every_controller_s_reach(agent, tmp_path):
    """Design §9 invariant 5, §4.8, TD-041: an acting RPC from a session onto a target that is
    `kind: interactive` and not `unattended` — a person's session — is refused whatever the grant
    and membership, `set_controllers` included; a person is unaffected on both counts; `ao mode`
    to interactive takes a worker out of reach on the next call and leaves its list inert, not
    dropped; a `kind: command` run and an unattended worker are reachable as before."""
    async with LocalClient() as person:

        def mk(n: str, **kw):
            return person.call(
                "create", name=n, dir=_own(tmp_path, n), adapter="agentshell", argv=["bash", "--norc"], **kw
            )

        orc = (await mk("orc"))["id"]
        await person.call("set_grants", id=orc, add=["control"])
        anchor = (await mk("anchor"))["id"]  # the person's own session: interactive by default
        worker = (await mk("worker", unattended=True))["id"]
        run = (await mk("run", kind="command"))["id"]
        assert (await person.call("get", id=anchor))["unattended"] is False
        # a person may hand their own session to a controller — deliberately, and it is allowed
        assert (await person.call("set_controllers", id=anchor, add=[orc]))["controllers"] == [orc]
        for sid in (worker, run):
            await person.call("set_controllers", id=sid, add=[orc])
        async with LocalClient(caller=orc) as orc_client:
            # …but membership buys the controller nothing on an interactive session: every acting
            # RPC is refused naming the invariant, and the refusal is not the membership one
            for method, params in (
                ("send", {"id": anchor, "text": "echo no"}),
                ("keys", {"id": anchor, "keys": ["Enter"]}),
                ("kill", {"id": anchor}),
                ("close", {"id": anchor}),
                ("set_mode", {"id": anchor, "unattended": True}),  # only a person hands one to unattended
                ("remove", {"id": anchor}),
                ("set_controllers", {"id": anchor, "add": ["ao-other"]}),
                ("set_controllers", {"id": anchor, "remove": [orc]}),
            ):
                with pytest.raises(AgentError, match="invariant 5") as e:
                    await orc_client.call(method, **params)
                assert "not in its controllers" not in str(e.value)
            got = await person.call("get", id=anchor)
            assert got["state"] not in ("exited", "closed") and got["controllers"] == [orc]
            # a non-member is refused for the same reason: invariant 5 comes before membership
            stray = (await mk("stray"))["id"]
            with pytest.raises(AgentError, match="invariant 5"):
                await orc_client.call("send", id=stray, text="echo no")
            # the worker and the command run are reachable exactly as before
            await orc_client.call("send", id=worker, text="echo WORKER")
            assert (await orc_client.call("set_controllers", id=worker, add=["ao-peer"]))["controllers"] == [
                orc,
                "ao-peer",
            ]
            assert (await orc_client.call("kill", id=run))["state"] == "exited"
            # a controller may flip its own worker to interactive (the target is unattended when
            # the call is gated) — and is out of reach from the very next call, list untouched
            assert (await orc_client.call("set_mode", id=worker, unattended=False))["unattended"] is False
            with pytest.raises(AgentError, match="invariant 5"):
                await orc_client.call("send", id=worker, text="echo no")
            with pytest.raises(AgentError, match="invariant 5"):
                await orc_client.call("set_mode", id=worker, unattended=True)
            assert (await person.call("get", id=worker))["controllers"] == [orc, "ao-peer"]
            # a person flips it back, and the inert entry is live again
            assert (await person.call("set_mode", id=worker, unattended=True))["unattended"] is True
            await orc_client.call("send", id=worker, text="echo BACK")
        # a person is unaffected throughout
        await person.call("send", id=anchor, text="echo PERSON")
        assert (await person.call("set_controllers", id=anchor, remove=[orc]))["controllers"] == []
        for sid in (orc, anchor, worker, stray):
            await person.call("kill", id=sid)


async def test_set_controllers_remove_wins_over_add(agent, tmp_path):
    """Review 2026-09-13: one call naming an id in both `add` and `remove` drops it — the same
    answer `set_grants` gives, and the safe one of the two."""
    async with LocalClient() as person:
        s = await person.call("create", name="w", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        sid = s["id"]
        assert (await person.call("set_controllers", id=sid, add=["ao-one", "ao-two"]))["controllers"] == [
            "ao-one",
            "ao-two",
        ]
        got = await person.call("set_controllers", id=sid, add=["ao-three"], remove=["ao-three", "ao-one"])
        assert got["controllers"] == ["ao-two"]
        # and the same call shape on grants still agrees
        await person.call("set_grants", id=sid, add=["control"])
        assert (await person.call("set_grants", id=sid, add=["control"], remove=["control"]))["capabilities"] == []
        await person.call("kill", id=sid)


async def test_report_channels_are_ungated_and_declared_wins(agent, tmp_path):
    """TD-028 step 2, design §4.8: `progress` and `findings` on the record, written by `rpc_progress`
    / `rpc_finding`; ungated (no grant, any caller); one reference is one entry; §9 invariant 10
    refuses a derived write over a declared one and says which entry it refused."""
    async with LocalClient() as person:
        a = await person.call(
            "create",
            name="grinder",
            dir=str(tmp_path),
            adapter="shell",
            argv=["bash", "--norc"],
            lane=["td-27", "TD-19", "TD-027"],  # deduped after canonicalisation, or the count lies
        )
        sid = a["id"]
        assert a["lane"] == ["TD-027", "TD-019"] and a["progress"] == [] and a["findings"] == []
        with pytest.raises(AgentError, match="either `free-pick` or a list"):
            await person.call("create", name="bad", dir=str(tmp_path), adapter="shell", lane=["free-pick", "TD-1"])
        # the session declares its own, with no grant of any kind
        async with LocalClient(caller=sid) as worker:
            s = await worker.call("progress", id=sid, ref="td-27")
            assert s["progress"] == [
                {
                    "ref": "TD-027",
                    "status": "claimed",
                    "pr": None,
                    "why": None,
                    "at": s["progress"][0]["at"],
                    "source": "declared",
                    "branch": None,  # TD-045: only a derived claim records the branch it came from
                    "review_pr": None,  # TD-150: only the tick sets it, beside a declared claim
                    "slices": [],  # TD-325: the merged PRs of an entry still held
                    "ci": None,  # TD-637: set on a `done` with a PR, pending or unknown
                    "forced": False,  # TD-3959: claimed with `--force`
                }
            ]
            s = await worker.call("progress", id=sid, ref="TD-027", status="done", pr="#60")
            assert len(s["progress"]) == 1 and s["progress"][0]["status"] == "done" and s["progress"][0]["pr"] == 60
            s = await worker.call("finding", id=sid, ref="TD-029", priority="low")
            assert s["findings"] == [
                {"ref": "TD-029", "priority": "low", "at": s["findings"][0]["at"], "source": "declared"}
            ]
            with pytest.raises(AgentError, match="unknown progress status"):
                await worker.call("progress", id=sid, ref="TD-019", status="finished")
            with pytest.raises(AgentError, match="needs a reference"):
                await worker.call("progress", id=sid, ref="  ")
            with pytest.raises(AgentError, match="not a PR number"):
                await worker.call("progress", id=sid, ref="TD-019", status="done", pr="sixty")
            with pytest.raises(AgentError, match="unknown report source"):
                await worker.call("progress", id=sid, ref="TD-019", source="rumour")
        # §9 invariant 10: the tick's derived entry cannot overwrite the declaration
        refused = await person.call("progress", id=sid, ref="TD-027", status="claimed", source="derived")
        assert refused["progress"][0]["status"] == "done" and refused["refused"]["source"] == "derived"
        # ... but it fills in a reference the session never declared, marked derived
        filled = await person.call("progress", id=sid, ref="TD-019", source="derived")
        assert [(p["ref"], p["source"]) for p in filled["progress"]] == [("TD-027", "declared"), ("TD-019", "derived")]
        # a declaration replaces that derived entry the moment it arrives
        async with LocalClient(caller=sid) as worker:
            later = await worker.call("progress", id=sid, ref="TD-019", status="dropped", why="phase 5")
            assert later["progress"][1] == {
                "ref": "TD-019",
                "status": "dropped",
                "pr": None,
                "why": "phase 5",
                "at": later["progress"][1]["at"],
                "source": "declared",
                "branch": None,
                "review_pr": None,  # TD-150: only the tick sets it, beside a declared claim
                "slices": [],
                "ci": None,
                "forced": False,
            }
        # a foreign session may write a record's channels: reports are not an acting RPC (§4.8)
        async with LocalClient(caller="ao-stranger") as stranger:
            assert (await stranger.call("finding", id=sid, ref="59"))["findings"][-1]["ref"] == "#59"
        # and it all survives the store
        on_disk = json.loads((paths.sessions_dir() / f"{sid}.json").read_text())
        assert [p["ref"] for p in on_disk["progress"]] == ["TD-027", "TD-019"]
        assert [f["ref"] for f in on_disk["findings"]] == ["TD-029", "#59"]
        assert (await person.call("get", id=sid))["lane"] == ["TD-027", "TD-019"]
        await person.call("kill", id=sid)


async def test_a_claim_is_a_lease_on_its_reference(agent, tmp_path):
    """TD-056, design §4.8: a declared claim on a reference another live record holds is refused
    naming the holder; two claims in one moment get one grant; `force` overrides and says whose;
    done, the holder exiting, or the TTL releases it; derived claims neither hold nor are checked."""
    async with LocalClient() as person:
        ids = []
        for name in ("wa", "wb"):
            (tmp_path / name).mkdir()
            r = await person.call(
                "create", name=name, dir=str(tmp_path / name), adapter="shell", argv=["bash", "--norc"]
            )
            ids.append(r["id"])
        a, b = ids
        async with LocalClient(caller=a) as ca, LocalClient(caller=b) as cb:
            got = await asyncio.gather(
                ca.call("progress", id=a, ref="td-56"), cb.call("progress", id=b, ref="TD-056"), return_exceptions=True
            )
            errors = [g for g in got if isinstance(g, Exception)]
            assert len(errors) == 1 and "is claimed by" in str(errors[0])  # one grant, one refusal
            holder, other = (a, b) if not isinstance(got[0], Exception) else (b, a)
            oc = cb if other == b else ca
            with pytest.raises(AgentError, match=f"TD-056 is claimed by {holder} since .*--force"):
                await oc.call("progress", id=other, ref="TD-056")
            # the holder re-claims (a renewal), and other references are free
            assert (await (ca if holder == a else cb).call("progress", id=holder, ref="TD-056"))["progress"]
            assert (await oc.call("progress", id=other, ref="TD-057"))["progress"][0]["ref"] == "TD-057"
            # a derived claim is neither refused nor a lease
            assert (await person.call("progress", id=other, ref="TD-056", source="derived"))["progress"]
            # force overrides, and says whose lease it was
            forced = await oc.call("progress", id=other, ref="TD-056", force=True)
            assert forced["lease_overridden"]["session"] == holder
            await oc.call("progress", id=other, ref="TD-056", status="dropped", why="theirs")
            # done releases
            await (ca if holder == a else cb).call("progress", id=holder, ref="TD-056", status="done", pr=1)
            assert "lease_overridden" not in await oc.call("progress", id=other, ref="TD-056")
            # the TTL releases: other's claim is now the lease, and an expired one holds nothing
            with pytest.raises(AgentError, match=f"claimed by {other}"):
                await (ca if holder == a else cb).call("progress", id=holder, ref="TD-056")
            next(e for e in agent.sessions[other].progress if e.ref == "TD-056").at = "2020-01-01T00:00:00Z"
            assert await (ca if holder == a else cb).call("progress", id=holder, ref="TD-056")
        # the holder's record ending releases it
        async with LocalClient(caller=other) as oc:
            with pytest.raises(AgentError, match=f"claimed by {holder}"):
                await oc.call("progress", id=other, ref="TD-056")
        await person.call("kill", id=holder)
        await wait_state(person, holder, "exited")
        async with LocalClient(caller=other) as oc:
            assert await oc.call("progress", id=other, ref="TD-056")
        await person.call("kill", id=other)


async def test_out_of_work_is_the_sessions_own_declared_word(agent, tmp_path):
    """TD-053 step 1, design §4.9a and §9 invariant 14: `progress` with `status="none"` sets
    `out_of_work: {at, why}` beside the entries, never among them; only the session itself may
    write it, declared and with a reason; it survives a reload, and a later claim clears it."""
    from sessionorc.models import wake_digest

    async with LocalClient() as person:
        s = await person.call("create", name="free", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        sid = s["id"]
        assert s["out_of_work"] is None
        before = wake_digest(s)
        # a person, and any other session, cannot say it for this one: it is the session's own search
        with pytest.raises(AgentError, match="only .* may declare itself out of work"):
            await person.call("progress", id=sid, status="none", why="looked")
        async with LocalClient(caller="ao-stranger") as stranger:
            with pytest.raises(AgentError, match="only .* may declare itself out of work"):
                await stranger.call("progress", id=sid, status="none", why="looked")
        async with LocalClient(caller=sid) as me:
            with pytest.raises(AgentError, match="needs --why"):
                await me.call("progress", id=sid, status="none", why="  ")
            with pytest.raises(AgentError, match="takes no reference and no PR"):
                await me.call("progress", id=sid, ref="TD-1", status="none", why="looked")
            with pytest.raises(AgentError, match="never derived"):
                await me.call("progress", id=sid, status="none", why="looked", source="derived")
            with pytest.raises(AgentError, match="statuses are: claimed, done, dropped, none"):
                await me.call("progress", id=sid, ref="TD-1", status="finished")
            s = await me.call("progress", id=sid, status="none", why="ledger: every open entry excluded or claimed")
        assert s["out_of_work"] == {"at": s["out_of_work"]["at"], "why": "ledger: every open entry excluded or claimed"}
        assert s["progress"] == []  # no entry: the upsert-by-reference list is untouched
        assert wake_digest(s) != before  # a lead waiting on this worker hears it (§4.9a: an ending, not a crash)
        # persisted, and reloaded with the record
        on_disk = json.loads((paths.sessions_dir() / f"{sid}.json").read_text())
        assert on_disk["out_of_work"]["why"].startswith("ledger:")
        from sessionorc.store import SessionStore

        assert SessionStore(paths.sessions_dir()).load(sid).out_of_work == s["out_of_work"]
        # a derived claim does not clear it — only the session's own word that it has work again does
        s = await person.call("progress", id=sid, ref="TD-900", source="derived")
        assert s["out_of_work"] is not None
        async with LocalClient(caller=sid) as me:
            s = await me.call("progress", id=sid, ref="TD-901")
        assert s["out_of_work"] is None
        await person.call("kill", id=sid)


async def test_doing_is_one_line_the_session_says_about_itself(agent, tmp_path):
    """TD-074 steps 1–2, design §4.8 `doing`: `doing: {text, at}` on the record, a value and not a
    log — the last line replaces the one before and `--clear` empties it. One line, control bytes
    stripped, capped at 200; empty after cleaning is refused. Only the session itself may write it
    (§9 invariant 14), nothing derives it, no wake fires on it, and an exit leaves it in place."""
    from sessionorc.models import wake_digest
    from sessionorc.store import SessionStore

    async with LocalClient() as person:
        s = await person.call("create", name="doer", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        sid = s["id"]
        assert s["doing"] is None
        before = wake_digest(s)
        # a person, and any other session, cannot say it for this one
        with pytest.raises(AgentError, match="only .* may say what it is doing"):
            await person.call("doing", id=sid, text="reading the ledger")
        async with LocalClient(caller="ao-stranger") as stranger:
            with pytest.raises(AgentError, match="only .* may say what it is doing"):
                await stranger.call("doing", id=sid, text="reading the ledger")
        async with LocalClient(caller=sid) as me:
            with pytest.raises(AgentError, match="needs a line"):
                await me.call("doing", id=sid, text="   ")
            with pytest.raises(AgentError, match="needs a line"):
                await me.call("doing", id=sid, text="\x1b[31m\x07")  # nothing left once it is cleaned
            s = await me.call("doing", id=sid, text="reading the ledger for the next entry")
            assert s["doing"]["text"] == "reading the ledger for the next entry" and s["doing"]["at"]
            # no wake fires on it: a lead waiting on this worker is not woken by a status line
            assert wake_digest(s) == before
            # persisted, and reloaded with the record
            on_disk = json.loads((paths.sessions_dir() / f"{sid}.json").read_text())
            assert on_disk["doing"]["text"].startswith("reading the ledger")
            assert SessionStore(paths.sessions_dir()).load(sid).doing == s["doing"]
            # the last value only — a replacement, never an entry beside the one before
            first_at = s["doing"]["at"]
            s = await me.call("doing", id=sid, text="opening the PR")
            assert s["doing"]["text"] == "opening the PR" and isinstance(s["doing"], dict)
            assert s["doing"]["at"] >= first_at
            # one line, control bytes stripped, capped at 200
            s = await me.call("doing", id=sid, text="first \x1b[31mline\x07\nsecond line")
            assert s["doing"]["text"] == "first line"
            s = await me.call("doing", id=sid, text="x" * 500)
            assert s["doing"]["text"] == "x" * 200
            # cleared on the session's own word, and nothing else changes
            s = await me.call("doing", id=sid, clear=True)
            assert s["doing"] is None
            s = await me.call("doing", id=sid, text="waiting on the review")
        # an exit leaves it in place: it is the last thing the session said
        await person.call("kill", id=sid)
        await wait_state(person, sid, "exited")
        assert (await person.call("get", id=sid))["doing"]["text"] == "waiting on the review"


async def test_a_session_past_its_stop_time_is_wrapped_up_then_killed(agent, tmp_path):
    """TD-026 gap 1, design §6: a session started by hand with `--unattended` had no stopper at all.
    At its `run_until` the agent asks it to wrap up — once, in the client's words — and kills it the
    moment it settles.

    A shell is `idle` whatever its pane shows, so the tick that kills it keeps the tail it captured that
    moment, and a kill leaves no pane to read again. On a loaded machine that capture came before the shell
    drew (TD-2024): `[]` before its prompt, `['bash-5.2$']` before its echo of the words. So the test owns
    its ticks (the fixture's loop was a tick that could kill too), and waits on the pane itself, for the
    prompt before the first tick and for the words before the second."""
    async with LocalClient() as person:
        await park_ticks(agent)
        s = await person.call(
            "create", name="w", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc", "--noprofile"],
            unattended=True, run_until="2026-09-13T06:00:00Z", wrapup_prompt="wrap up and exit",
        )  # fmt: skip
        sid = s["id"]
        assert s["run_until"] == "2026-09-13T06:00:00Z" and s["wrapup_sent_at"] is None
        pane: list[str] = []

        async def shows(pred) -> bool:
            pane[:] = await asyncio.to_thread(agent.tmux.capture_tail, sid, 40)
            return pred(pane)

        assert await wait_for(lambda: shows(lambda rows: any(r.strip() for r in rows))), f"no prompt: {pane}"
        await agent.tick()  # the time is long past, so the first tick asks
        s = await person.call("get", id=sid)
        assert s["wrapup_sent_at"] and s["state"] != "exited", "the ask comes before the kill"
        first_ask = s["wrapup_sent_at"]
        words = await wait_for(lambda: shows(lambda rows: any("wrap up and exit" in r for r in rows)), timeout=10.0)
        assert words, f"the wrap-up never reached the pane: {pane}"
        # the shell took the prompt and is back at its own, which is as settled as a shell gets, so
        # the next tick stops it — and it is not asked a second time
        await agent.tick()
        s = await person.call("get", id=sid)
        seen = f"state={s['state']} wrapup_sent_at={s['wrapup_sent_at']} tail={s['tail']} pane before={pane}"
        assert s["state"] == "exited" and s["wrapup_sent_at"] == first_ask, seen
        # the words were the client's, not this package's: they are on the pane the tick captured
        assert any("wrap up and exit" in line for line in s["tail"]), seen
        await person.call("remove", id=sid)


@pytest.mark.parametrize(
    ("kind", "text"), [("permission", "Bash · rm -rf"), ("question", "Which branch should I use?")]
)
async def test_a_session_stopped_on_a_dialog_is_not_typed_at(agent, tmp_path, kind, text):
    """A worker sitting on a permission prompt or a question at its stop time cannot wrap up, and typing at
    it would answer the dialog rather than reach the composer — which is why `send` refuses too (§4.2).
    Nobody is coming to answer it, so it is stopped instead of asked (design §6 *Stop time*).

    The session runs an agent (`agentshell`): a record with none is killed by the earlier branch with
    nothing typed, which would pass this test with the dialog branch gone (TD-2786). The tick loop is
    parked so the state under test is the one set here, and every `_submit` is counted."""
    async with LocalClient() as person:
        await park_ticks(agent)
        sid = (await person.call(
            "create", name="w3", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc", "--noprofile"],
            unattended=True, run_until="2026-09-13T06:00:00Z", wrapup_prompt="wrap up",
        ))["id"]  # fmt: skip
        rec = agent.sessions[sid]
        submit, typed = agent._submit, []

        async def counted_submit(sid_, *a, **k):
            typed.append(sid_)
            return await submit(sid_, *a, **k)

        agent._submit = counted_submit
        rec.set_state("needs-you", confidence="hook", pending=Pending(kind=kind, text=text))
        await agent._enforce_stop_times(datetime.now(UTC))
        assert typed == [], f"nothing is typed at a session on a pending {kind}"
        assert rec.state == "exited" and rec.wrapup_sent_at is None, "stopped without being asked"
        await person.call("remove", id=sid)


async def test_a_session_that_never_settles_is_stopped_when_the_grace_runs_out(agent, tmp_path):
    """The half that matters when nobody is watching: a worker still working when its time is up is
    given `WRAPUP_GRACE` and then stopped anyway. Driven through `_enforce_stop_times` directly, so
    the state under test is the one being asserted and not whatever the pane happens to say.

    The pane is an idle shell, so a read of it says `idle`, and `idle` is settled: the tick loop's scrape
    during the wrap-up's send, on a loaded machine, once stopped the session at the first step. The tick
    loop is parked (TD-2505), and the agent's reads of the pane pass this record by, so a read forced
    during the send changes nothing (TD-2506)."""
    async with LocalClient() as person:
        await park_ticks(agent)
        sid = (await person.call(
            "create", name="w2", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc", "--noprofile"],
            unattended=True, run_until="2026-09-13T06:00:00Z", wrapup_prompt="wrap up",
        ))["id"]  # fmt: skip
        rec = agent.sessions[sid]
        observe, submit, read = agent._observe, agent._submit, []

        def observe_others(s, *a, **k):
            if s is not rec:
                observe(s, *a, **k)

        async def submit_and_read(*a, **k):
            got = await submit(*a, **k)
            panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
            tails = await asyncio.to_thread(lambda: {p: agent.tmux.capture_tail(p, 40) for p in panes})
            agent._reconcile(panes, tails, datetime.now(UTC))  # the read a tick makes, forced in the await
            read.append(sid in panes)
            return got

        agent._observe, agent._submit = observe_others, submit_and_read
        now = datetime.now(UTC)
        rec.set_state("working", confidence="scraped")
        await agent._enforce_stop_times(now)
        assert read == [True], "the pane was read during the wrap-up's send"
        assert rec.wrapup_sent_at and rec.state == "working", "asked, not stopped"
        rec.set_state("working", confidence="scraped")
        await agent._enforce_stop_times(now + WRAPUP_GRACE / 2)
        assert rec.state == "working", "inside the grace, a working session is left to finish"
        await agent._enforce_stop_times(now + WRAPUP_GRACE + timedelta(seconds=1))
        assert rec.state == "exited", "past the grace it is stopped whatever it is doing"
        await person.call("remove", id=sid)


async def test_a_stop_time_only_binds_an_unattended_session(agent, tmp_path):
    """A stop time is a policy, and §4.2 exempts interactive sessions from those. Storing one that
    nothing will ever act on is the TD-026 failure inverted, so `set_stop` refuses it."""
    async with LocalClient() as person:
        sid = (await person.call(
            "create", name="i", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc", "--noprofile"],
        ))["id"]  # fmt: skip
        with pytest.raises(AgentError, match="interactive"):
            await person.call("set_stop", id=sid, run_until="2026-09-13T06:00:00Z")
        with pytest.raises(AgentError, match="not a time"):
            await person.call("set_stop", id=sid, run_until="six o'clock")
        await person.call("set_mode", id=sid, unattended=True)
        # a day ahead of the clock, given in a non-UTC offset (TD-2345: a fixed date passed, and two
        # ticks then wrapped the session up and stopped it)
        ahead = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
        given = ahead.astimezone(timezone(timedelta(hours=2))).isoformat()
        s = await person.call("set_stop", id=sid, run_until=given, wrapup_prompt="stop")
        assert s["run_until"] == ahead.strftime("%Y-%m-%dT%H:%M:%SZ")  # normalised to UTC, whatever the caller sent
        await agent.tick()
        await agent.tick()
        got = await person.call("get", id=sid)
        assert got["state"] != "exited"  # not yet: the time is ahead
        assert got["wrapup_sent_at"] is None  # and nothing was sent ahead of it
        s = await person.call("set_stop", id=sid)  # no time clears it
        assert s["run_until"] is None and s["wrapup_sent_at"] is None
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)


async def test_the_tick_retires_a_branch_claim_the_session_abandoned(agent, tmp_path, monkeypatch):
    """TD-045: a `tdNNN-*` branch created and abandoned before its PR existed — what a grinder does
    the moment it finds a neighbour already holds that TD — used to leave a `claimed` entry nothing
    could ever remove, and the idle-with-open-work nudge fires on exactly that."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    (repo / "f").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "one"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "td077-cap"], check=True)
    monkeypatch.setattr(reports, "_prs", lambda directory, **kw: [])  # the branch never grew a PR
    # and `gh` answers the by-branch question too: `[]` is "no PR, ever", where `None` would be
    # "could not ask", which retires nothing (TD-045)
    monkeypatch.setattr(reports, "_prs_for_head", lambda directory, branch, **kw: [])
    async with LocalClient() as person:
        sid = (await person.call("create", name="w", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"]))[
            "id"
        ]

        async def claimed():
            """the branch it is on is derived as a claim"""
            got = await person.call("get", id=sid)
            return [(p["ref"], p["status"], p["pr"], p["branch"]) for p in got["progress"]] == [
                ("TD-077", "claimed", None, "td077-cap")
            ]

        await derived(agent, claimed)
        # the session gives the branch up for a neighbour and moves to its own
        subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)

        async def retired():
            """the branch claim is gone from the record"""
            return (await person.call("get", id=sid))["progress"] == []

        await derived(agent, retired)
        assert json.loads((paths.sessions_dir() / f"{sid}.json").read_text())["progress"] == []  # and it is saved
        # a declaration of the same shape is untouched by any number of ticks (§9 invariant 10)
        async with LocalClient(caller=sid) as worker:
            await worker.call("progress", id=sid, ref="TD-077")

        async def declared():
            """the declaration is still the record's, whatever the derive did"""
            got = await person.call("get", id=sid)
            return [(p["ref"], p["status"], p["source"]) for p in got["progress"]] == [
                ("TD-077", "claimed", "declared")
            ]

        await derived(agent, declared)
        await person.call("kill", id=sid)


async def test_the_tick_derives_report_entries_and_never_overwrites_a_declaration(agent, tmp_path, monkeypatch):
    """TD-028 step 3, design §4.8: the tick reads the session's branch and its PRs and fills in the
    channels, marked `derived` — and §9 invariant 10 keeps it off what the session declared."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    (repo / "f").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "one"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "td077-cap"], check=True)
    monkeypatch.setattr(
        reports, "_prs", lambda directory, **kw: [{"number": 77, "state": "OPEN", "headRefName": "td077-cap"}]
    )
    async with LocalClient() as person:
        sid = (await person.call("create", name="w", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"]))[
            "id"
        ]

        async def progress_is(want):
            got = (await person.call("get", id=sid))["progress"]
            return [tuple(p[k] for k in want[0]) for p in got] == want[1]

        # detached so a slow `gh` never holds up the tick, so the wait is on the entry, not the task
        keys = ("ref", "status", "pr", "source")
        await derived(agent, lambda: progress_is((keys, [("TD-077", "claimed", 77, "derived")])))
        # the session declares the same reference done: the declaration replaces the derived entry
        await person.call("progress", id=sid, ref="TD-077", status="done", pr=77)
        # ... and the next derivation cannot put it back to claimed (§9 invariant 10)
        await derived(agent, lambda: progress_is((("ref", "status", "source"), [("TD-077", "done", "declared")])))
        # every entry of a multi-entry derivation is applied and saved: these upserts are the write,
        # so an `any()` over a generator would have stopped at the first one (review 2026-09-11)
        ledgers: list[str] = []  # the record's `ledger` (§5) reaches the derivation; unset → the default
        monkeypatch.setattr(
            reports,
            "derive",
            lambda directory, branch, pending=None, ledger=None, left=None, reviews=None: (
                (ledgers.append(ledger) or [])
                or (
                    [ProgressEntry(ref="TD-080", source="derived"), ProgressEntry(ref="TD-081", source="derived")],
                    [FindingEntry(ref="TD-082", source="derived"), FindingEntry(ref="TD-083", source="derived")],
                    [],
                )
            ),
        )

        def on_disk():
            """all four stubbed entries are applied and saved"""
            rec = json.loads((paths.sessions_dir() / f"{sid}.json").read_text())
            return rec if [p["ref"] for p in rec["progress"]] == ["TD-077", "TD-080", "TD-081"] else None

        rec = await derived(agent, on_disk)
        assert [f["ref"] for f in rec["findings"]] == ["TD-082", "TD-083"]
        assert set(ledgers) == {reports.LEDGER_DEFAULT}  # a retried round still asks for the default
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)
        assert sid not in agent._derived_at  # no key outlives the record
        # a record created with the repo's `ledger:` (read by the client from `.shiftlead.yml`) hands
        # that path to the derivation — the agent itself never reads the file
        other = (await person.call("create", name="l", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"],
                                   role="grinder", ledger="docs/debt.md"))  # fmt: skip
        assert other["role"] == "grinder" and other["ledger"] == "docs/debt.md"
        ledgers.clear()
        await derived(agent, lambda: ledgers)
        assert set(ledgers) == {"docs/debt.md"}
        await person.call("kill", id=other["id"])
        await person.call("remove", id=other["id"])


async def test_the_transcript_file_comes_with_the_hook(agent, tmp_path):
    """TD-578 (built by TD-597, design §4.2): the record's `transcript` is the file the hook reports
    with the tool session id; an event without one leaves it, and a `/clear`'s new id brings its new file."""
    async with LocalClient() as person:
        sid = (await person.call("create", name="t", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        assert (await person.call("get", id=sid))["transcript"] is None
        await person.call("hook", session=sid, adapter_id="conv-1", transcript="/p/conv-1.jsonl", state="working")
        assert (await person.call("get", id=sid))["transcript"] == "/p/conv-1.jsonl"
        await person.call("hook", session=sid, state="idle")
        assert (await person.call("get", id=sid))["transcript"] == "/p/conv-1.jsonl"
        await person.call("hook", session=sid, adapter_id="conv-2", transcript="/p/conv-2.jsonl")
        assert (await person.call("get", id=sid))["transcript"] == "/p/conv-2.jsonl"


async def test_the_model_in_use_comes_from_the_hook_and_from_the_tick(agent, tmp_path, monkeypatch):
    """TD-031: `model` on the record — reported by the hook (SessionStart, a `/model` switch) and
    cross-checked on the tick by whatever the adapter can read. An adapter with no opinion, or a
    reading it cannot make, leaves the field alone rather than guessing from the profile."""
    async with LocalClient() as person:
        sid = (await person.call("create", name="m", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        assert (await person.call("get", id=sid))["model"] is None  # `shell` cannot tell, and never will
        await person.call("hook", session=sid, adapter_id="conv-1", model="claude-opus-5", state="working")
        assert (await person.call("get", id=sid))["model"] == "claude-opus-5"
        await person.call("hook", session=sid, state="idle")  # an event with no model says nothing
        assert (await person.call("get", id=sid))["model"] == "claude-opus-5"
        await person.call("hook", session=sid, model="claude-sonnet-5")  # a `/model` switch mid-session
        assert (await person.call("get", id=sid))["model"] == "claude-sonnet-5"
        # the tick asks the adapter, which for `shell` has nothing to ask — so nothing changes
        agent._model_checked.clear()
        await agent.tick()
        assert (await person.call("get", id=sid))["model"] == "claude-sonnet-5"
        # an adapter that can read it: the tick picks up a switch the hook never reported
        monkeypatch.setattr(
            adapters.get("shell"), "model_in_use", lambda session_id, cwd, profile="": "claude-fable-5-1", raising=False
        )
        agent._model_checked.clear()
        await agent.tick()
        assert (await person.call("get", id=sid))["model"] == "claude-fable-5-1"
        assert json.loads((paths.sessions_dir() / f"{sid}.json").read_text())["model"] == "claude-fable-5-1"
        # a reading it cannot make leaves the last one alone
        monkeypatch.setattr(adapters.get("shell"), "model_in_use", lambda *a, **kw: None, raising=False)
        agent._model_checked.clear()
        await agent.tick()
        assert (await person.call("get", id=sid))["model"] == "claude-fable-5-1"
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)
        assert sid not in agent._model_checked  # no key outlives the record


async def test_the_context_reading_is_read_on_the_tick_for_unattended_records(agent, tmp_path, monkeypatch):
    """TD-190, design §6 rule 5: the tick asks the adapter for each unattended record's context
    reading and keeps it on the record; an attended session is a person's and is not read, and a
    reading the adapter cannot make leaves the last one alone."""
    reading = {"tokens": 231_000, "at": "2026-09-27T20:00:00Z", "window": 1_000_000}
    asked: list[str] = []

    def context(session_id, cwd, profile=""):
        asked.append(session_id)
        return reading

    monkeypatch.setattr(adapters.get("shell"), "context", context, raising=False)
    # the test owns every tick (TD-1111): a loop tick landing between the hook and the clear below read the
    # record once more, `['conv-un', 'conv-un']` under the parallel suite
    await park_ticks(agent)
    async with LocalClient() as person:
        att = await person.call("create", name="att", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        un = await person.call(
            "create", name="un", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"], unattended=True
        )
        for s in (att, un):
            await person.call("hook", session=s["id"], adapter_id=f"conv-{s['name']}")
        agent._context_checked.clear()
        await agent.tick()
        assert asked == ["conv-un"]
        assert (await person.call("get", id=un["id"]))["context"] == reading
        assert (await person.call("get", id=att["id"]))["context"] is None
        # read once per CONTEXT_EVERY, not on every tick
        await agent.tick()
        assert asked == ["conv-un"]
        monkeypatch.setattr(adapters.get("shell"), "context", lambda *a, **kw: None, raising=False)
        agent._context_checked.clear()
        await agent.tick()
        assert (await person.call("get", id=un["id"]))["context"] == reading
        for s in (att, un):
            await person.call("kill", id=s["id"])
            await person.call("remove", id=s["id"])
        assert un["id"] not in agent._context_checked  # no key outlives the record


async def test_one_name_one_session(agent, tmp_path, monkeypatch):
    """Design §4.1, §9 invariant 12, TD-030: within a scope a name identifies one session — a live
    holder refuses (and says which id to switch to), an exited or closed one is superseded and its
    id reused with its run log kept, and a suffix exists only for a tmux session nobody has a
    record of, and is then part of the name the Org shows."""
    async with LocalClient() as c:
        a = await c.call("create", name="aotest", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        with pytest.raises(AgentError, match="aotest is running — switch to it") as e:
            await c.call("create", name="aotest", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        # actionable, not just prose: the holder, its state, and the line that switches to it
        assert e.value.data == {
            "holder": a["id"],
            "holder_state": a["state"],
            "hint": f"switch to it with: ao focus {a['id']}",
        }
        # the form's check answers the same question without starting anything (step 4)
        assert await c.call("name_check", dir=str(tmp_path), name="aotest") == {
            **e.value.data,
            "id": a["id"],
            "name": "aotest",
            "verdict": "live",
            "message": "aotest is running — switch to it, or pick another name",
        }
        free = await c.call("name_check", dir=str(tmp_path), name="nobody")
        assert free == {
            "id": naming.base_id(tmp_path, None, "nobody"),
            "name": "nobody",
            "verdict": "free",
            "holder": None,
            "message": "",
        }
        assert [x["id"] for x in await c.call("list")] == [a["id"]]  # nothing was started
        # a closed holder is superseded: same id, one card, the previous run still reachable
        await c.call("close", id=a["id"])
        check = await c.call("name_check", dir=str(tmp_path), name="aotest")
        assert check["verdict"] == "supersede" and check["message"] == "replaces the closed aotest — run log kept"
        b = await c.call("create", name="aotest", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        assert b["id"] == a["id"] and b["name"] == "aotest" and b["previous_run"] == a["run_log"]
        assert b["state"] != "closed" and [x["id"] for x in await c.call("list")] == [b["id"]]
        # the same name in another scope is another session, suffix-free
        other = tmp_path / "elsewhere"
        other.mkdir()
        far = await c.call("create", name="aotest", dir=str(other), adapter="shell", argv=["bash", "--norc"])
        assert far["id"] != b["id"] and far["name"] == "aotest" and not far["id"].endswith("-2")
        # a live tmux session holding the id with no record yet: refused on tmux's own answer, not
        # on whether the tick has adopted it — the same `ao new` must not depend on the second
        hand_id = naming.base_id(tmp_path, None, "byhand")
        agent.tmux.new_session(hand_id, str(tmp_path), ["bash", "--norc"], {})
        with pytest.raises(AgentError, match="byhand is running") as e:
            await c.call("create", name="byhand", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        assert e.value.data == {
            "holder": hand_id,
            "holder_state": "unrecorded",
            "hint": f"switch to it with: ao focus {hand_id}",
        }
        agent.tmux.kill_session(hand_id)  # no record of ours: the agent never made one
        # A *dead* pane nobody has a record of holds nothing worth keeping: killed, id reused.
        # Asserted on the two helpers, because the tick adopts such a pane within a tick and the
        # window in which no record exists is not something a test can wait for.
        dead_id = naming.base_id(tmp_path, None, "leftover")
        agent.tmux.new_session(dead_id, str(tmp_path), ["sh", "-c", "exit 0"], {})
        for _ in range(40):
            pane = agent.tmux.main_panes(naming.PREFIX).get(dead_id)
            if pane and pane.dead:
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("the leftover pane never died")
        agent.sessions.pop(dead_id, None)  # whatever the tick made of it: this is the no-record case
        assert await agent._name_holder(tmp_path, None, "leftover") == dead_id
        assert await agent._take_name(dead_id) == (None, dead_id)  # nothing to hand on, the id freed
        assert not agent.tmux.has_session(dead_id)
        for sid in (b["id"], far["id"]):
            await c.call("kill", id=sid)


async def test_a_failed_launch_leaves_the_superseded_record_standing(agent, tmp_path, monkeypatch):
    """The name is taken only once the launch has succeeded, and the record it supersedes is
    replaced in place rather than forgotten — so a launch that fails after the check loses
    neither the old record nor the run log it would have handed on (review 2026-09-11)."""
    async with LocalClient() as c:
        old = await c.call("create", name="keep", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        await c.call("kill", id=old["id"])
        await wait_state(c, old["id"], "exited")
        monkeypatch.setattr(
            adapters.get("shell"), "launch", lambda **kw: (_ for _ in ()).throw(ValueError("no launch today"))
        )
        with pytest.raises(AgentError, match="no launch today"):
            await c.call("create", name="keep", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        still = await c.call("get", id=old["id"])
        assert still["state"] == "exited" and still["run_log"] == old["run_log"]


async def test_team_and_project_are_plain_badges_on_the_record(agent, tmp_path):
    """TD-040 step (b), design §4.9: `create` stores `team` and `project` as two plain strings —
    no validation, no file read (`create`, `sessionorc`'s own code, never opens `org.yml`) — and they come back on `get`
    and survive the store (§9 invariant 9: badges, nothing keys on them)."""
    async with LocalClient() as c:
        s = await c.call(
            "create",
            name="g",
            dir=str(tmp_path),
            adapter="shell",
            argv=["bash", "--norc"],
            team="ao-grind",
            project="shiftlead",
        )
        assert (s["team"], s["project"]) == ("ao-grind", "shiftlead")
        got = await c.call("get", id=s["id"])
        assert (got["team"], got["project"]) == ("ao-grind", "shiftlead")
        saved = agent.store.load(s["id"])
        assert (saved.team, saved.project) == ("ao-grind", "shiftlead")
        # a team nobody defined is stored all the same: the clients validate, the agent stores
        plain = await c.call("create", name="p", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        assert (plain["team"], plain["project"]) == ("", "")
        odd = await c.call(
            "create", name="o", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"], team="no-such-team"
        )
        assert (odd["team"], odd["project"]) == ("no-such-team", "")
        for sid in (s["id"], plain["id"], odd["id"]):
            await c.call("kill", id=sid)


async def test_an_unnamed_session_is_named_by_the_agent(agent, tmp_path):
    """TD-030 step 3: `ao shell` sends no name, so the agent picks `shell`, `shell-2`, … — a name
    the caller chose would collide with §4.1's rule the moment a second shell started here."""
    async with LocalClient() as c:
        one = await c.call("create", name="", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        two = await c.call("create", name="  ", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        assert (one["name"], two["name"]) == ("shell", "shell-2")
        assert one["id"].endswith("-shell") and two["id"].endswith("-shell-2")
        for sid in (one["id"], two["id"]):
            await c.call("kill", id=sid)


async def test_derived_entries_go_to_the_record_that_holds_the_directory(agent, tmp_path, monkeypatch):
    """TD-034: a worktree is reused run after run, so the branch checked out in it is derived only
    for the record that holds it now — an exited predecessor is not credited with its successor's
    work. What the predecessor already claimed is still re-checked by PR number, so a merge that
    happens after it exits still lands on it (TD-032)."""
    # every derive is the test's own: a live tick's derive credited run-1 with td077-cap (TD-243)
    await park_ticks(agent)
    if agent._derive_task is not None:
        await agent._derive_task  # one the parked loop started, finished before run-1 exists
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    (repo / "f").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "one"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "td077-cap"], check=True)
    prs = [
        {"number": 77, "state": "OPEN", "headRefName": "td077-cap"},
        {"number": 70, "state": "OPEN", "headRefName": "td070-earlier"},
    ]
    monkeypatch.setattr(reports, "_prs", lambda directory, **kw: prs)
    async with LocalClient() as person:
        old = (await person.call("create", name="run-1", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"]))[
            "id"
        ]
        # what run 1 was credited with while it held the directory, and then it exits
        await person.call("progress", id=old, ref="TD-070", status="claimed", pr=70, source="derived")
        await person.call("kill", id=old)
        await wait_state(person, old, "exited")
        new = (await person.call("create", name="run-2", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"]))[
            "id"
        ]

        async def credited():
            """the live record holds the branch's claim"""
            got = (await person.call("get", id=new))["progress"]
            rows = [(p["ref"], p["status"], p["pr"], p["source"]) for p in got]
            return rows == [("TD-077", "claimed", 77, "derived")]

        await derived(agent, credited)
        # the exited record gains nothing from a branch it never saw
        assert [p["ref"] for p in (await person.call("get", id=old))["progress"]] == ["TD-070"]
        # ... but its own PR merging still reaches it, which is why skipping exited records is wrong
        prs[1] = {"number": 70, "state": "MERGED", "mergedAt": "now", "headRefName": "td070-earlier"}

        async def finished():
            """the exited record's own PR merging still reaches it"""
            got = (await person.call("get", id=old))["progress"]
            return [(p["ref"], p["status"], p["pr"]) for p in got] == [("TD-070", "done", 70)]

        await derived(agent, finished)
        await person.call("kill", id=new)
        for sid in (old, new):
            await person.call("remove", id=sid)


async def test_a_pane_list_taken_before_a_kill_does_not_revive_the_record(agent, tmp_path):
    """TD-063: `tick()` reads the pane list in one thread and the tails in another before it
    reconciles, and an RPC runs on the loop inside that window. A `kill` there left the tick holding
    a list that still named the session, `_observe` set `pane` back to True and read a state off the
    last screen, and the `exited` record came back as `idle` — which then refused its own `remove`
    with *kill it first*. That is the 3.12 CI failure of 2026-09-17, reproduced here by handing
    `_reconcile` exactly the snapshot the in-flight tick would have had."""
    async with LocalClient() as person:
        made = await person.call("create", name="revive", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        sid = made["id"]
        await wait_state(person, sid, "idle")
        snapshot_at = datetime.now(UTC)
        panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
        assert sid in panes, "the snapshot must predate the kill for this to test anything"

        await person.call("kill", id=sid)
        agent._reconcile(panes, {}, snapshot_at)  # the tick that was already in flight, finishing

        s = await person.call("get", id=sid)
        assert (s["state"], s["pane"]) == ("exited", False)
        await person.call("remove", id=sid)  # and so `remove` is not refused
        assert sid not in agent._killed_at  # no key outlives the record


async def test_a_tick_inside_a_create_does_not_adopt_the_pane_it_is_starting(agent, tmp_path, monkeypatch):
    """TD-952: `create` starts the tmux session in a thread and puts the record in after, so a tick
    between the two listed a pane nobody had a record of and adopted it as a nameless `shell`. On a
    node that adoption reached the home before the create's reply, and the home refused the real
    record as another session — the launch record of a supervised create was never written (main's
    CI, 2026-10-21). The tick that lands in the gap is handed here, inside the start's thread."""
    started, release, seen = asyncio.Event(), asyncio.Event(), {}
    loop, start = asyncio.get_running_loop(), agent._start

    def held_start(sid, *args):
        start(sid, *args)
        seen["sid"] = sid
        loop.call_soon_threadsafe(started.set)
        asyncio.run_coroutine_threadsafe(release.wait(), loop).result(timeout=10)

    monkeypatch.setattr(agent, "_start", held_start)
    async with LocalClient() as person:
        making = asyncio.ensure_future(
            person.call("create", name="gap", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=10)
            panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
            assert seen["sid"] in panes and seen["sid"] not in agent.sessions  # the gap, as the tick sees it
            agent._reconcile(panes, {}, datetime.now(UTC))
            assert seen["sid"] not in agent.sessions  # the create's pane, not a stranger's
        finally:
            release.set()  # a failed assertion still lets the start's thread go
        made = await making
        assert made["id"] == seen["sid"] and agent.sessions[made["id"]].adapter == "agentshell"
        assert not agent._starting


async def test_a_tick_while_a_create_writes_its_scratch_owner_does_not_adopt_the_pane(agent, tmp_path, monkeypatch):
    """TD-2096: the pane is up and the record not yet in while the run's `owner.json` is written in a thread. A tick
    there adopted the pane as a nameless `shell`, and on a node the home then refused the real record."""
    from sessionorc import scratch as scratch_mod

    started, release, seen = asyncio.Event(), asyncio.Event(), {}
    loop, write = asyncio.get_running_loop(), scratch_mod.write_owner

    def held_write(path, sid, home):
        write(path, sid, home)
        if not sid:  # the directory's first write, before the pane has an id
            return
        seen["sid"] = sid
        loop.call_soon_threadsafe(started.set)
        asyncio.run_coroutine_threadsafe(release.wait(), loop).result(timeout=10)

    monkeypatch.setattr(scratch_mod, "write_owner", held_write)
    async with LocalClient() as person:
        making = asyncio.ensure_future(
            person.call("create", name="gap", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=10)
            panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
            assert seen["sid"] in panes and seen["sid"] not in agent.sessions  # the gap, as the tick sees it
            agent._reconcile(panes, {}, datetime.now(UTC))
            assert seen["sid"] not in agent.sessions  # the create's pane, not a stranger's
        finally:
            release.set()  # a failed assertion still lets the write's thread go
        made = await making
        assert made["id"] == seen["sid"] and agent.sessions[made["id"]].adapter == "agentshell"
        assert not agent._starting


async def test_a_create_whose_owner_write_fails_leaves_no_pane_to_adopt(agent, tmp_path, monkeypatch):
    """TD-2125: a create that raised after its pane started left the pane up with no record, and the next tick
    adopted it as a nameless shell."""
    from sessionorc import scratch as scratch_mod

    seen, write = {}, scratch_mod.write_owner

    def failing_write(path, sid, home):
        if not sid:  # the directory's first write, before the pane has an id
            return write(path, sid, home)
        seen["sid"] = sid
        assert agent.tmux.has_session(sid)  # the pane was up when the step failed
        seen["panes"] = agent.tmux.main_panes(naming.PREFIX)  # a tick's reading, taken before the kill
        raise OSError("no space left for the owner file")

    monkeypatch.setattr(scratch_mod, "write_owner", failing_write)
    async with LocalClient() as person:
        with pytest.raises(Exception, match="no space left for the owner file"):
            await person.call("create", name="gap", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])
    assert seen["sid"] not in agent.sessions and not agent._starting
    assert not await asyncio.to_thread(agent.tmux.has_session, seen["sid"])
    panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
    agent._reconcile(panes, {}, datetime.now(UTC))
    assert seen["sid"] not in agent.sessions  # nothing for a following tick to adopt
    _a_stale_reading_adopts_nothing(agent, seen)


def _a_stale_reading_adopts_nothing(agent, seen) -> None:
    """TD-2153: a tick whose pane reading was taken while the create's pane was up reconciles after the create
    has killed it and released its id, and adopts nothing; a pane born later under that name is adopted."""
    stale = seen["panes"]
    assert seen["sid"] in stale
    agent._reconcile(stale, {}, datetime.now(UTC))
    assert seen["sid"] not in agent.sessions
    born_after = {seen["sid"]: dataclasses.replace(stale[seen["sid"]], created=agent._removed[seen["sid"]][0] + 1)}
    agent._reconcile(born_after, {}, datetime.now(UTC))
    assert agent.sessions[seen["sid"]].adapter == "shell"  # a stranger's pane, adopted as ever
    del agent.sessions[seen["sid"]]


async def test_a_create_whose_later_tmux_step_fails_leaves_no_pane_to_adopt(agent, tmp_path, monkeypatch):
    """TD-2144: `new-session` chains `set-option` and `pipe-pane`, and a later step that failed left the pane up with
    no record, so the next tick adopted it as a nameless shell."""
    run, seen = agent.tmux.run, {}

    def failing(*args, **kw):
        if args and args[0] == "new-session":
            seen["sid"] = args[args.index("-s") + 1]
            args = (*args, ";", "set-option", "-t", "=ao-nobody:", "status", "off")
        if args and args[0] == "kill-session" and "sid" in seen and "panes" not in seen:
            seen["panes"] = agent.tmux.main_panes(naming.PREFIX)  # a tick's reading, taken before the kill
        return run(*args, **kw)

    monkeypatch.setattr(agent.tmux, "run", failing)
    async with LocalClient() as person:
        with pytest.raises(Exception, match="ao-nobody"):
            await person.call("create", name="late", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])
    assert seen["sid"] not in agent.sessions and not agent._starting
    assert not await asyncio.to_thread(agent.tmux.has_session, seen["sid"])
    panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
    agent._reconcile(panes, {}, datetime.now(UTC))
    assert seen["sid"] not in agent.sessions  # nothing for a following tick to adopt
    _a_stale_reading_adopts_nothing(agent, seen)


async def test_a_create_cancelled_while_its_pane_comes_up_leaves_no_pane_to_adopt(agent, tmp_path, monkeypatch):
    """TD-2144: a create cancelled while it awaited its start left the start's thread running, and the pane came up
    after the create had gone, with no record, for the next tick to adopt."""
    start, seen = agent._start, {}
    called, release = threading.Event(), threading.Event()

    def slow_start(sid, *a):
        seen["sid"] = sid
        called.set()
        release.wait(10)  # the cancel lands here, before the pane is up
        start(sid, *a)
        seen["up"] = agent.tmux.has_session(sid)
        seen["panes"] = agent.tmux.main_panes(naming.PREFIX)  # a tick's reading, taken before the kill

    monkeypatch.setattr(agent, "_start", slow_start)
    making = asyncio.ensure_future(
        agent.rpc_create(name="late", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])
    )
    try:
        assert await asyncio.to_thread(called.wait, 10)
        making.cancel()
        await asyncio.sleep(0.2)
        assert not making.done() and seen["sid"] in agent._starting  # waiting for the start, the tick held off
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await making
    assert seen["up"]  # the pane did come up after the cancel
    assert seen["sid"] not in agent.sessions and not agent._starting
    assert not await asyncio.to_thread(agent.tmux.has_session, seen["sid"])
    panes = await asyncio.to_thread(agent.tmux.main_panes, naming.PREFIX)
    agent._reconcile(panes, {}, datetime.now(UTC))
    assert seen["sid"] not in agent.sessions  # nothing for a following tick to adopt
    _a_stale_reading_adopts_nothing(agent, seen)


async def test_re_confirming_the_same_stop_time_does_not_ask_a_session_to_wrap_up_twice(agent, tmp_path):
    """Found in the review of PR #147, which put a button in front of this.

    `set_stop` used to clear `wrapup_sent_at` on every call. A session already asked to wrap up and
    sitting inside its grace would then be asked again on the next tick — and since the ask happens
    *before* the grace check, touching the stop time repeatedly deferred the forced kill for as
    long as someone kept touching it. That is TD-026 gap 1 reintroduced through the edit path, and
    the value most likely to do it is the one the Focus control pre-fills: the session's own,
    possibly already elapsed, `run_until`.
    """
    async with LocalClient() as person:
        s = await person.call(
            "create", name="w", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc", "--noprofile"],
            unattended=True, run_until="2026-09-13T06:00:00Z", wrapup_prompt="wrap up and exit",
        )  # fmt: skip
        sid = s["id"]
        await agent.tick()
        first_ask = (await person.call("get", id=sid))["wrapup_sent_at"]
        assert first_ask

        # the person opens the stops badge and presses OK without changing anything
        s = await person.call("set_stop", id=sid, run_until="2026-09-13T06:00:00Z", wrapup_prompt="wrap up and exit")
        assert s["wrapup_sent_at"] == first_ask, "re-confirming the same time is not a new run"

        # the same instant spelled differently is still the same instant — the comparison is a
        # string compare, and it is only safe because `_stop_time` canonicalises every spelling
        for same in ("2026-09-13T06:00:00+00:00", "2026-09-13T08:00:00+02:00", "2026-09-13T06:00:00.500Z"):
            got = await person.call("set_stop", id=sid, run_until=same, wrapup_prompt="wrap up and exit")
            assert got["run_until"] == "2026-09-13T06:00:00Z"
            assert got["wrapup_sent_at"] == first_ask, f"{same} is the same run"

        # a different time *is* a new run, and is asked again
        s = await person.call("set_stop", id=sid, run_until="2026-09-13T07:00:00Z", wrapup_prompt="wrap up and exit")
        assert s["wrapup_sent_at"] is None
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)


async def test_a_prompt_no_process_can_take_is_refused_before_anything_is_created(agent, tmp_path):
    """TD-068: a brief rides in the tool's argv, and on 2026-09-18 one of 16 KB failed at tmux —
    *after* `create` had made the worktree, which stayed with no record pointing at it. The launch
    script (`Tmux._fit`) carries a 32 KB brief now; what no path can deliver is one argument past
    the kernel's limit, and that is refused here, in shiftlead's own words, before the worktree."""
    from sessionorc.tmux import ARG_LIMIT

    repo = tmp_path / "repo"
    repo.mkdir()
    # a real repo with a commit, so `git worktree add` would genuinely succeed: the assertion below
    # is that nothing was created, and it means nothing against a repo that could not have one
    for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "one"]):
        await asyncio.to_thread(
            subprocess.run,
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
        )
    async with LocalClient() as c:
        # exactly `ARG_LIMIT` is refused too: `_fit` counts the argument's NUL and this must count
        # it the same way, or the one case that slips past here is refused there — after the
        # worktree, which is the whole failure (review of PR #272)
        for size in (ARG_LIMIT, ARG_LIMIT + 1):
            with pytest.raises(AgentError, match="past what a process can be started with") as refused:
                await c.call(
                    "create", name="huge", dir=str(repo), adapter="shell", repo=str(repo),
                    worktree="huge-wt", prompt="x" * size,
                )  # fmt: skip
            assert "read it" in str(refused.value)
            assert not (repo / ".claude" / "worktrees" / "huge-wt").exists(), "nothing is created on a refusal"
            assert all(v["name"] != "huge" for v in await c.call("list"))
        # …and one byte under it is not refused here — what carries a brief that long to the pane
        # is the launch script, which `tests/test_tmux.py` exercises with a ~40 KB argv
        s = await c.call(
            "create", name="big-brief", dir=str(tmp_path), adapter="shell",
            argv=["bash", "--norc"], prompt="x" * (ARG_LIMIT - 1),
        )  # fmt: skip
        await c.call("kill", id=s["id"])


async def test_a_reply_past_asyncios_default_line_limit_is_read(agent, tmp_path):
    """TD-066: a `list` of six records grew past 64 KiB after a day of mail and every `ao` failed. The
    client and the agent open their streams with the same 8 MiB limit."""
    async with LocalClient() as c:
        s = await c.call("create", name="big", dir=str(tmp_path), adapter="shell")
        await c.call("progress", id=s["id"], ref="TD-1", status="claimed", why="x" * 200_000)
        views = await c.call("list")
        assert len(json.dumps(views)) > 65_536 and any(v["id"] == s["id"] for v in views)
        await c.call("kill", id=s["id"])


async def test_a_reply_past_the_line_limit_is_refused_in_words_not_written(agent, tmp_path, monkeypatch, caplog):
    """TD-066, the other half: a reply the client's reader cannot frame is a `ValueError` at every
    client and nothing in the agent's log. So the agent refuses its own oversize reply — against the
    request's id, naming the method — and the connection lives to serve the next call."""
    from sessionorc import link

    async with LocalClient() as c:
        s = await c.call("create", name="wide", dir=str(tmp_path), adapter="shell")
        await c.call("progress", id=s["id"], ref="TD-1", status="claimed", why="x" * 4_000)
        monkeypatch.setattr(link, "FRAME_LIMIT", 2_048)
        with caplog.at_level("ERROR", logger="shiftlead.agent"), pytest.raises(AgentError, match="line limit"):
            await c.call("list")
        assert "reply to list" in caplog.text
        # the same connection still serves what fits: one refusal, not a broken client
        monkeypatch.setattr(link, "FRAME_LIMIT", 8 * 1024 * 1024)
        assert any(v["id"] == s["id"] for v in await c.call("list"))
        await c.call("kill", id=s["id"])


async def test_a_view_past_the_line_limit_is_dropped_from_the_stream_not_the_stream(agent, tmp_path, monkeypatch):
    """TD-066: a push is a line like a reply, and one past the limit would end every open
    subscription — every tab — over one card that grew. The card leaves the stream instead, and the
    others keep arriving.

    The limit is set between the two cards' pushed sizes, measured on a first subscription, never a
    constant: the thin card's size moves with every field the view gains and with `tmp_path`, which it
    carries, and a constant once sat 1 KB above it and read red under a seat's longer TMPDIR (TD-3051).
    Each wait is on the stream's next line, with no time bound of its own: a card that never comes is
    the suite's timeout, with every thread's stack."""
    from sessionorc import link

    async def pushed(sub: LocalClient, ids: set[str]) -> dict[str, int]:
        """Each of `ids`' first pushed line's size, in bytes as it crossed the stream, read until all have come."""
        sizes: dict[str, int] = {}
        while not ids <= sizes.keys():
            line = await sub._reader.readline()
            ev = json.loads(line)
            if ev.get("event") == "session":
                sizes.setdefault(ev["session"]["id"], len(line))
        return sizes

    async with LocalClient() as c:
        big = await c.call("create", name="wide", dir=str(tmp_path), adapter="shell")
        await c.call("progress", id=big["id"], ref="TD-1", status="claimed", why="x" * 4_000)
        small = await c.call("create", name="thin", dir=str(tmp_path), adapter="shell")
        both = {big["id"], small["id"]}
        async with LocalClient() as measure:
            await measure.call("subscribe")
            sizes = await pushed(measure, both)
        thin, wide = sizes[small["id"]], sizes[big["id"]]
        assert wide - thin > 2_000, f"the wide card ({wide} B) is not clear of the thin ({thin} B)"
        # a pushed line, its newline among it, is past the limit when its length is: half the gap either side
        monkeypatch.setattr(link, "FRAME_LIMIT", (thin + wide) // 2)
        async with LocalClient() as sub:
            await sub.call("subscribe")  # a subscribe's push is whole: every card that fits, the thin one among them
            seen = set()
            while small["id"] not in seen:
                ev = json.loads(await sub._reader.readline())
                if ev.get("event") == "session":
                    seen.add(ev["session"]["id"])
        assert big["id"] not in seen, "the oversize card is not pushed"
        monkeypatch.setattr(link, "FRAME_LIMIT", 8 * 1024 * 1024)
        for sid in both:
            await c.call("kill", id=sid)


async def test_the_tools_own_title_is_observed_from_the_pane(agent, hookstub, tmp_path, monkeypatch):
    """TD-074 step 3, design §4.5a **title** / §4.3 `title()`: the pane's terminal title is read with
    the pane list each tick and handed to the session's adapter, which alone says what of it is a
    name. Observed, like `tail`, so it is node-owned; cleaned and capped; no wake fires on it; and an
    adapter without the method — `shell` — gives none, whatever its pane says."""
    from sessionorc.models import NODE_OWNED, wake_digest

    assert "title" in NODE_OWNED  # observed on the host where the pane lives, exactly as `tail` is
    monkeypatch.setattr(
        hookstub, "title", lambda pane_title: pane_title.strip().lstrip("✳").strip() or None, raising=False
    )

    def osc(text: str) -> str:
        return f"printf '\\033]2;{text}\\007'"

    async with LocalClient() as c:
        s = await c.call("create", name="titled", dir=str(tmp_path), adapter=hookstub.name)
        sid = s["id"]
        assert s["title"] is None  # nothing until a pane has been observed with one
        before = wake_digest(s)
        await c.call("send", id=sid, text=osc("✳ Error Checker"))
        assert await wait_for(lambda: _title(c, sid, "Error Checker"))
        got = await c.call("get", id=sid)
        # a name, not a status: it changes rarely and never wakes a lead waiting on this session
        assert wake_digest(got) == before
        # capped: a name, not a line
        await c.call("send", id=sid, text=osc("x" * 200))
        assert await wait_for(lambda: _title(c, sid, "x" * 80))
        # a shell says nothing at all: its adapter has no `title()`
        sh = await c.call("create", name="plainsh", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])
        await c.call("send", id=sh["id"], text=osc("✳ Error Checker"))
        await asyncio.sleep(FAST_TICK * 3)
        assert (await c.call("get", id=sh["id"]))["title"] is None


async def _title(c, sid: str, want: str) -> bool:
    return (await c.call("get", id=sid))["title"] == want


async def test_a_restart_is_refused_while_an_outcome_is_owed_and_wakes_the_lead(agent, hookstub, tmp_path):
    """TD-083 step 1, the two halves a CLI test cannot reach. **The debt** (§4.10 *Outcomes*): a
    restart is refused while the session owes the person an outcome, for a reason of its own —
    the fresh run does not carry the conversation the debt was made in, so nobody is left who
    can report it. **The wake** (§4.8): a lead acts on `restart_wanted` — it closes the member
    and starts it again — so a wait returns on it, as it does on the other two endings."""
    (tmp_path / "w").mkdir()
    async with LocalClient() as person:
        lead = (await person.call("create", name="l", dir=str(tmp_path), adapter="shell", argv=["bash"]))["id"]
        made = {"dir": str(tmp_path / "w"), "adapter": hookstub.name, "supervised": True}
        w = (await person.call("create", name="w", **made))["id"]
        await person.call("set_controllers", id=w, add=[lead])
        async with LocalClient(caller=w) as worker:
            ask = (await worker.call("msg", to="person", text="which one?", kind="ask"))["entry"]
        await person.call("msg", to=w, text="the first", kind="reply", reply_to=ask["id"])
        async with LocalClient(caller=w) as worker:
            with pytest.raises(AgentError, match="owes 1 outcome.*before declaring a restart"):
                await worker.call("progress", id=w, status="restart", why="context is long")
            await worker.call("msg", to="person", text="did it", outcome="done", for_=ask["id"])
            await worker.call("inbox")  # the person's reply, read: a restart is refused on unread mail too (TD-141)

        # settled: now it may. The cursor is taken first and the wait after the declaration, so
        # what is asserted is the **digest** — that `restart_wanted` is a change a lead is woken
        # by — rather than a race between a task and a tick.
        await person.call("wait", timeout=0.1, caller=lead)  # a first wait records the cursor
        async with LocalClient(caller=w) as worker:
            await worker.call("progress", id=w, status="restart", why="context is long, the lane is not done")
        got = await person.call("wait", timeout=5, caller=lead)
        changed = {c["id"]: c for c in got["changed"]}
        assert changed[w]["restart_wanted"]["why"] == "context is long, the lane is not done"
        for sid in (lead, w):
            await person.call("kill", id=sid)


async def test_usage_says_why_it_has_no_reading_backs_off_and_keeps_the_last_one(
    agent, hookstub, tmp_path, monkeypatch, caplog
):
    """TD-087. Three things kept the usage chip empty and a capped session unmarked: every
    failure was one silence (`None`), a 429 was answered with another request a minute later,
    and the readings lived in memory, so each promote forgot them and polled at once.

    Now the adapter answers with a **reason**; a reading is replaced only by a newer reading, so
    a refusal leaves the last one standing with the reason beside it — *the chip went out* and
    *the allowance is spent* are different things to a person, and a five-hour window does not
    change while we are refused. A 429 cools the account off for `USAGE_COOL`, or the endpoint's
    own `Retry-After` where that is longer (TD-233 slice 3); any other answer goes back to the
    ordinary cadence, since only a 429 says *ask less often*."""
    from sessionorc.agent import USAGE_COOL
    from sessionorc.store import UsageStore

    monkeypatch.setattr("sessionorc.agent_common.USAGE_FRESH", 0.0)
    K = "hookstub:p9"  # the account key (TD-122): the stub names no account, so the profile's
    async with LocalClient() as c:
        s = await c.call("create", name="u", dir=str(tmp_path), adapter="hookstub", profile="p9")
        hookstub.usage_value = {"windows": [{"label": "5h", "pct": 40, "resets": None}], "fetched": "t1"}
        assert await wait_for(lambda: bool(agent._usage.get("p9")), timeout=5.0, step=0.1)
        assert _bare(agent._usage["p9"]["windows"]) == [{"label": "5h", "pct": 40, "resets": None}]
        assert {k: v for k, v in agent._usage["p9"].items() if k != "windows"} == {
            "fetched": "t1",
            "source": "asked",  # the endpoint's answer (TD-233 slice 2)
            "reason": "ok",
            "account": "p9",  # the stub names no account for p9: it keys on the profile (TD-122)
            "tool": "Stub",
        }
        assert UsageStore().load()["p9"]["fetched"] == "t1"  # and it is on disk, for the next promote

        # a 429 keeps the reading, says why, and cools off an hour: a shorter word is not believed
        hookstub.usage_value = {"reason": "rate_limited", "retry_after": 900.0}
        assert await wait_for(lambda: agent._usage["p9"].get("reason") == "rate_limited", timeout=5.0, step=0.1)
        assert _bare(agent._usage["p9"]["windows"]) == [{"label": "5h", "pct": 40, "resets": None}]  # not lost
        assert agent._usage["p9"]["fetched"] == "t1" and agent._usage["p9"]["retry_after"] == 900.0
        assert agent._usage_wait[K] == USAGE_COOL == 3600.0

        # a longer Retry-After is kept, never capped
        agent._usage_reading(K, {"reason": "rate_limited", "retry_after": 5400})
        assert agent._usage_wait[K] == 5400.0

        # with no Retry-After it is the fixed hour, never a doubling — and the old `retry_after`
        # goes with the poll that gave it, rather than standing as this refusal's word on when
        again = agent._usage_reading(K, {"reason": "rate_limited"})
        assert again is not None and "retry_after" not in again and again["reason"] == "rate_limited"
        assert agent._usage_wait[K] == USAGE_COOL
        assert again["cool_until"].endswith("Z")  # when it ends, held for a restart
        agent._usage_acct[K] = again
        agent._usage_reading(K, {"reason": "rate_limited"})
        assert agent._usage_wait[K] == USAGE_COOL  # a second refusal does not lengthen it

        # any other answer is the ordinary cadence again — only a 429 says *ask less often*
        agent._usage_acct[K] = agent._usage_reading(K, {"reason": "error"})
        assert K not in agent._usage_wait
        assert agent._usage_acct[K]["reason"] == "error" and agent._usage_acct[K]["windows"]
        # an adapter that raises is an error too, never a crash in the poll
        assert agent._usage_reading(K, RuntimeError("boom")) is None  # already `error`: nothing new to say
        # a change of reason is logged with the adapter's cause beside it (TD-1589)
        with caplog.at_level("INFO", logger="shiftlead.agent"):
            agent._usage_acct[K] = agent._usage_reading(K, {"reason": "rate_limited", "detail": "HTTP 429 x"})
            agent._usage_acct[K] = agent._usage_reading(K, {"reason": "error", "detail": "HTTP 503 Unavailable"})
        assert f"usage for account {K}: rate_limited (was error) — HTTP 429 x" in caplog.text
        assert f"usage for account {K}: error (was rate_limited) — HTTP 503 Unavailable" in caplog.text
        # an adapter that raises on a change of reason logs its exception as the cause (TD-1605), bounded to 200
        # characters with its type's name (TD-1607)
        with caplog.at_level("INFO", logger="shiftlead.agent"):
            agent._usage_acct[K] = agent._usage_reading(K, {"reason": "rate_limited"})
            agent._usage_acct[K] = agent._usage_reading(K, RuntimeError("boom"))
            agent._usage_acct[K] = agent._usage_reading(K, {"reason": "rate_limited"})
            agent._usage_acct[K] = agent._usage_reading(K, RuntimeError("x" * 500))
        assert f"usage for account {K}: error (was rate_limited) — RuntimeError: boom" in caplog.text
        long = f"usage for account {K}: error (was rate_limited) — RuntimeError: " + "x" * 186
        assert long + "\n" in caplog.text or caplog.text.endswith(long), "the cause is cut at 200 characters"

        # a good reading replaces it and clears the reason; a window it does not name is kept (TD-233)
        good = agent._usage_reading(K, {"windows": [], "fetched": "t2", "reason": "ok"})
        assert good is not None and good["fetched"] == "t2" and good["reason"] == "ok" and "retry_after" not in good
        assert _bare(good["windows"]) == [{"label": "5h", "pct": 40, "resets": None}]
        await c.call("kill", id=s["id"])


async def test_the_endpoint_is_asked_only_for_a_reading_past_fresh(agent, hookstub, tmp_path, monkeypatch):
    """TD-233 slice 3 (design §4.4 *Usage*): the endpoint is the fallback. An account whose
    reading is younger than `USAGE_FRESH` is not asked, whatever the poll's own clock says, and one
    whose reading has aged past it is asked once, then not again inside `USAGE_FRESH`."""
    from sessionorc.agent import USAGE_FRESH

    def iso(dt):
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    assert USAGE_FRESH == 900.0  # fifteen minutes, the chip's own `USAGE_FRESH`
    monkeypatch.setattr(hookstub, "usage_asked", [])
    K = "hookstub:pf"
    async with LocalClient() as c:
        now = datetime.now(UTC)
        hookstub.usage_value = {"windows": [{"label": "5h", "pct": 40, "resets": None}], "fetched": iso(now)}
        s = await c.call("create", name="uf", dir=str(tmp_path), adapter="hookstub", profile="pf")
        assert await wait_for(lambda: K in agent._usage_acct, timeout=5.0, step=0.1)  # the first ask, no reading yet
        agent._usage_acct[K] = {"windows": [], "fetched": iso(now - timedelta(seconds=60)), "reason": "ok"}
        agent._usage_checked[K] = time.monotonic() - 2 * USAGE_FRESH  # the poll's clock alone says due
        hookstub.usage_asked.clear()
        await agent._refresh_usage_inner()
        assert "pf" not in hookstub.usage_asked  # a minute-old reading: not asked
        agent._usage_acct[K]["fetched"] = iso(now + timedelta(hours=1))  # stamped ahead: not young
        assert not agent._usage_young(K)

        # (the ticker's own pass may ask beside this one, so the counts are read as *some*, then
        # *no more*)
        agent._usage_acct[K]["fetched"] = iso(now - timedelta(seconds=USAGE_FRESH + 60))
        await agent._refresh_usage_inner()
        asked = hookstub.usage_asked.count("pf")
        assert asked >= 1
        assert _bare(agent._usage_acct[K]["windows"]) == [{"label": "5h", "pct": 40, "resets": None}]

        agent._usage_acct[K]["fetched"] = iso(now - timedelta(seconds=USAGE_FRESH + 60))  # aged again at once
        await agent._refresh_usage_inner()
        assert hookstub.usage_asked.count("pf") == asked  # but asked once per `USAGE_FRESH` at most

        # a 429 cools the account off: an old reading and a due clock ask nothing for the hour
        hookstub.usage_value = {"reason": "rate_limited"}
        agent._usage_checked[K] = time.monotonic() - 2 * USAGE_FRESH
        await agent._refresh_usage_inner()
        assert agent._usage_wait[K] == 3600.0 and agent._usage_acct[K]["reason"] == "rate_limited"
        asked = hookstub.usage_asked.count("pf")
        agent._usage_checked[K] = time.monotonic() - 2 * USAGE_FRESH  # past fresh, well inside the hour
        await agent._refresh_usage_inner()
        assert hookstub.usage_asked.count("pf") == asked

        # and a restart keeps it: the held reading's `cool_until` seeds the wait, not its old `fetched`
        held = dict(agent._usage["pf"])
        agent._usage_checked.pop(K)
        agent._usage_wait.pop(K)
        agent._usage_acct.pop(K)
        agent._usage_seed(K, ["pf"])
        assert 3500 < agent._usage_wait[K] <= 3600 and held["cool_until"]
        assert time.monotonic() - agent._usage_checked[K] < agent._usage_wait[K]  # not due
        await c.call("kill", id=s["id"])


async def test_usage_is_polled_once_per_account_and_backed_off_as_one(agent, hookstub, tmp_path, monkeypatch):
    """TD-122. Four profiles split by role on one login were polled four times a tick, and the
    endpoint answered `rate_limited` to every one. The reading is the **account's** (§4.2a): two
    profiles on one account are asked through one of them, both carry the same reading and
    `fetched`, and a 429 backs the account off rather than the profile it happened to ask
    through. A profile on another account is its own poll."""
    monkeypatch.setattr("sessionorc.agent_common.USAGE_FRESH", 0.0)
    monkeypatch.setattr(hookstub, "accounts", {"pa": "paul", "pb": "paul", "pc": "other"})
    monkeypatch.setattr(hookstub, "usage_asked", [])
    async with LocalClient() as c:
        ids = [
            (await c.call("create", name=f"u{p}", dir=str(tmp_path / p), adapter="hookstub", profile=p))["id"]
            for p in ("pa", "pb", "pc")
            if (tmp_path / p).mkdir() is None
        ]
        hookstub.usage_value = {"windows": [{"label": "week", "pct": 24, "resets": None}], "fetched": "t1"}
        assert await wait_for(lambda: all(p in agent._usage for p in ("pa", "pb", "pc")), timeout=5.0, step=0.1)
        assert agent._usage["pa"] == agent._usage["pb"]
        assert agent._usage["pa"]["fetched"] == "t1" and agent._usage["pa"]["account"] == "paul"
        assert agent._usage["pa"]["tool"] == "Stub" and agent._usage["pc"]["account"] == "other"
        assert set(agent._usage_acct) == {"hookstub:paul", "hookstub:other"}
        # each account is asked through one of its profiles, round after round — never pa and pb
        # both (the ticker may run rounds of its own meanwhile; the set is what holds)
        hookstub.usage_asked.clear()
        await agent._refresh_usage_inner()
        assert "pc" in hookstub.usage_asked and not {"pa", "pb"} <= set(hookstub.usage_asked)

        # a 429 through one profile backs the whole account off: nothing asks through the other
        hookstub.usage_value = {"reason": "rate_limited", "retry_after": 900.0}
        await agent._refresh_usage_inner()
        assert agent._usage_wait["hookstub:paul"] == 3600.0 and "hookstub:pa" not in agent._usage_wait
        assert agent._usage["pa"]["reason"] == agent._usage["pb"]["reason"] == "rate_limited"
        assert _bare(agent._usage["pb"]["windows"]) == [{"label": "week", "pct": 24, "resets": None}]  # kept
        hookstub.usage_value = {"windows": [{"label": "week", "pct": 25, "resets": None}], "fetched": "t2"}
        agent._usage_wait.pop("hookstub:other", None)  # `other` was refused too; let it be asked again
        hookstub.usage_asked.clear()
        await agent._refresh_usage_inner()
        assert set(hookstub.usage_asked) == {"pc"}  # `paul` waits its fifteen minutes, both profiles with it

        # the account goes when no live profile names it
        hookstub.usage_value = None
        for sid in ids[:2]:
            await c.call("kill", id=sid)
        assert await wait_for(lambda: "hookstub:paul" not in agent._usage_acct, timeout=5.0, step=0.1)
        assert "pa" not in agent._usage and "pb" not in agent._usage and "hookstub:paul" not in agent._usage_wait
        await c.call("kill", id=ids[2])


async def test_a_mode_change_is_pushed_at_the_press(agent, tmp_path, monkeypatch):
    """TD-096 (review of PR #403): `set_mode` pushes its change as `set_stop` does, so another tab's
    Focus re-attaches read-only, or with the keyboard, at the press rather than on the next tick.
    Called on the agent directly: nothing in the method awaits but the push, so no tick runs inside
    it, and a push counted during the call is the method's own."""
    async with LocalClient() as c:
        sid = (await c.call("create", name="m", dir=str(tmp_path), adapter="agentshell"))["id"]
    pushed = []
    push = agent._push_changes

    async def counted() -> None:
        pushed.append(1)
        await push()

    monkeypatch.setattr(agent, "_push_changes", counted)
    view = await agent.rpc_set_mode(sid, unattended=True)
    assert view["unattended"] is True and pushed
    monkeypatch.setattr(agent, "_push_changes", push)
    await agent.rpc_kill(sid)


async def test_a_tool_event_that_wakes_an_idle_session_is_logged(agent, tmp_path, caplog):
    """TD-201's capture: a hook turned an idle grinder `working` four seconds after its Stop, with no
    turn behind it, and nothing recorded which event it was. The adapter names a tool event in
    `event`; the agent logs the one that wakes a hook-confirmed idle session, and only that one."""
    async with LocalClient() as c:
        s = await c.call("create", name="woken", dir=str(tmp_path), adapter="shell")
        with caplog.at_level("INFO", logger="shiftlead.agent"):
            await c.call("hook", session=s["id"], state="idle")
            await c.call("hook", session=s["id"], state="working")  # a prompt's own start: unnamed
            await c.call("hook", session=s["id"], state="working", event="PreToolUse:Bash")  # already working
            assert "turned a hook-confirmed idle session working" not in caplog.text
            await c.call("hook", session=s["id"], state="idle")
            await c.call("hook", session=s["id"], state="working", event="PreToolUse:Read")
        assert f"{s['id']}: PreToolUse:Read turned a hook-confirmed idle session working" in caplog.text


async def test_a_launch_tells_the_start_hook_whose_board_to_nudge_from(agent, tmp_path):
    """TD-425 (design §4.3, §8): every launch sets `CADENCE_ATTENTION_SCOPE` from the record's mode —
    `own` for an unattended session, `machine` for an interactive one — so agent-cadence's start hook
    scopes its nudge without asking `ao status` itself. TD-3477 (§6 *Suites at once*): and
    `CADENCE_SUITE_UNATTENDED`, `1` for an unattended session, so its suites wait behind a person's for a slot, and
    `0` for an interactive one, whatever the tmux server's own environment holds."""
    async with LocalClient() as c:
        for unattended, want in ((True, "own 1"), (False, "machine 0")):
            out = tmp_path / f"scope-{unattended}.txt"
            d = tmp_path / str(unattended)
            d.mkdir()
            s = await c.call(
                "create",
                name=f"scope-{unattended}".lower(),
                dir=str(d),
                adapter="command",
                unattended=unattended,
                argv=["bash", "-c", f'echo "$CADENCE_ATTENTION_SCOPE $CADENCE_SUITE_UNATTENDED" > {out}; sleep 30'],
            )
            for _ in range(50):
                if out.exists() and out.read_text().strip():
                    break
                await asyncio.sleep(0.1)
            assert out.read_text().strip() == want
            await c.call("kill", id=s["id"])


async def test_a_launch_sets_tmpdir_to_the_runs_own_scratch_whatever_the_adapter_sets(agent, tmp_path, monkeypatch):
    """TD-1487, TD-1944 (design §4.2, §4.6 *A session's scratch*): every launch sets `TMPDIR` and
    `SHIFTLEAD_SCRATCH` to the run's own `0700` scratch directory, named in its record's `scratch` and holding
    `owner.json` (its id, the home), after the adapter's launch env, so an adapter's own `TMPDIR` loses."""
    ad = adapters.get("command")
    launch = ad.launch
    monkeypatch.setattr(
        ad, "launch", lambda **kw: dataclasses.replace(launch(**kw), env={"TMPDIR": "/elsewhere"}), raising=False
    )
    out = tmp_path / "tmpdir.txt"
    async with LocalClient() as c:
        s = await c.call(
            "create",
            name="tmpdir",
            dir=str(tmp_path),
            adapter="command",
            argv=["bash", "-c", f'echo "$TMPDIR $SHIFTLEAD_SCRATCH" > {out}; sleep 30'],
        )
        for _ in range(50):
            if out.exists() and out.read_text().strip():
                break
            await asyncio.sleep(0.1)
        scratch = agent.sessions[s["id"]].scratch
        assert scratch and out.read_text().split() == [scratch, scratch]
        assert Path(scratch).parent.name == f"shiftlead-{os.getuid()}" and len(Path(scratch).name) == 8
        assert stat.S_IMODE(Path(scratch).stat().st_mode) == 0o700
        assert json.loads((Path(scratch) / "owner.json").read_text()) == {"id": s["id"], "home": str(paths.home())}
        await c.call("kill", id=s["id"])


async def test_the_model_rides_the_env_and_its_file_follows_the_model_in_use(agent, tmp_path, monkeypatch):
    """TD-644, design §4.2 *And the model*: `AGENT_MODEL` is `<adapter>/<the profile's alias>` and
    `AGENT_MODEL_FILE` the session's git directory's `shiftlead-agent-model`, absolute from a
    subdirectory; no file until the tool reports a model, then `<adapter>/<model>` written at
    SessionStart, rewritten by a switch and by the tick's read. A shell gets neither."""
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "plain").mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    stub = adapters.get("agentshell")
    launch = stub.launch
    monkeypatch.setattr(stub, "launch", lambda **kw: dataclasses.replace(launch(**kw), model="opus"), raising=False)
    out = tmp_path / "env.txt"
    want_file = (repo / ".git" / "shiftlead-agent-model").resolve()
    want_file.write_text("agentshell/an-earlier-run\n")  # an earlier run's, in the same git directory
    async with LocalClient() as c:
        sid = (
            await c.call(
                "create",
                name="m",
                dir=str(repo / "sub"),
                adapter="agentshell",
                argv=["bash", "-c", f'echo "$AGENT_MODEL|$AGENT_MODEL_FILE" > {out}; sleep 30'],
            )
        )["id"]
        assert await wait_for(lambda: out.exists() and out.read_text().strip())
        model, path = out.read_text().strip().split("|")
        assert model == "agentshell/opus" and Path(path).resolve() == want_file
        assert not want_file.exists()  # the full id is the tool's to report; the earlier run's is gone
        await c.call("hook", session=sid, adapter_id="conv-1", model="claude-opus-5-5", state="working")
        assert want_file.read_text() == "agentshell/claude-opus-5-5\n"
        await c.call("hook", session=sid, model="claude-sonnet-5-5")  # a `/model` switch
        assert want_file.read_text() == "agentshell/claude-sonnet-5-5\n"
        monkeypatch.setattr(stub, "model_in_use", lambda session_id, cwd, profile="": "claude-fable-5-1", raising=False)
        agent._model_checked.clear()
        await agent.tick()
        assert want_file.read_text() == "agentshell/claude-fable-5-1\n"

        shout = tmp_path / "shell-env.txt"
        shell = await c.call(
            "create",
            name="sh",
            dir=str(repo / "plain"),
            adapter="shell",
            argv=["bash", "-c", f'echo "[$AGENT_MODEL|$AGENT_MODEL_FILE]" > {shout}; sleep 30'],
        )
        assert await wait_for(lambda: shout.exists() and shout.read_text().strip())
        assert shout.read_text().strip() == "[|]"
        assert shell["model_file"] is None
        await c.call("kill", id=sid)
        await c.call("kill", id=shell["id"])


async def test_a_session_started_without_a_name_exports_the_one_it_was_given(agent, tmp_path):
    """TD-185: `AGENT_NAME` is the name the Org shows — for a blank name, the automatic one — so
    agent-cadence's commit hook signs with what a person sees on the card, whatever the adapter."""
    out = tmp_path / "name.txt"
    async with LocalClient() as c:
        s = await c.call(
            "create",
            name="",
            dir=str(tmp_path),
            adapter="command",
            argv=["bash", "-c", f'echo "$AGENT_NAME" > {out}; sleep 30'],
        )
        for _ in range(50):
            if out.exists() and out.read_text().strip():
                break
            await asyncio.sleep(0.1)
        assert s["name"] and out.read_text().strip() == s["name"]
        await c.call("kill", id=s["id"])


async def test_a_wait_of_0_holds_the_record_no_longer_than_the_hook(agent, hookstub, tmp_path):
    """TD-2721, design §4.2a: a wait of 0 was read as none given, holding the record's prompt to a 600-second
    deadline after the tool's own dialog had taken it; now record and hook share the one deadline, at once."""
    async with LocalClient() as c:
        s = await c.call("create", name="t", dir=str(tmp_path), adapter=hookstub.name)
        sid = s["id"]
        t0 = time.monotonic()
        res = await asyncio.wait_for(
            c.call("hook", session=sid, kind="permission", text="Edit: x", tool_use_id="tu0", wait_seconds=0), 5
        )
        assert res is None and time.monotonic() - t0 < 5
        st = await c.call("get", id=sid)
        assert st["state"] == "needs-you" and st["pending"]["kind"] == "question", "fell through to the dialog"
