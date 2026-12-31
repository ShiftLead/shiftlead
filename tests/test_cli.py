"""`ao` against a live agent in another process. Plain `def` tests: `cli.main` -> `call_sync` ->
`asyncio.run`, which needs an agent whose loop runs on its own (tests/README.md rule 4)."""

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor

import _homes
import pytest
from conftest import old_brief, pane_line, run_hook, wait_for_sync, wait_screen

from sessionorc import mail
from sessionorc import settings as settings_mod
from sessionorc.client import AgentError, call_sync
from sessionorc.models import CITES_ON_AN_ASK
from shiftlead import cli

pytestmark = pytest.mark.integration


def wait_state(sid: str, state: str, timeout: float = 6.0) -> dict:
    s = call_sync("get", id=sid)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if s["state"] == state:
            return s
        time.sleep(0.1)
        s = call_sync("get", id=sid)
    raise AssertionError(f"{sid} never reached {state}: {s['state']} {s.get('tail')} {pane_line(sid)}")


def test_status_empty_and_json(subprocess_agent, capsys):
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "no sessions"
    assert cli.main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_shell_send_tail_status_kill_close(subprocess_agent, tmp_path, capsys):
    # a stand-in for an agent: mail and `ao mode unattended` are an agent's (design §4.3); the
    # shells below are `ao shell`'s own
    assert cli.main(["new", "cli sh", "-a", "agentshell", "-d", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    sid = out.split()[0]
    assert sid.startswith("ao-") and f"attach: tmux attach -t {sid}" in out
    wait_state(sid, "idle")

    assert cli.main(["send", sid, "echo", "CLI-$((20+1))"]) == 0
    assert wait_for_sync(lambda: any("CLI-21" in line for line in call_sync("tail", id=sid, lines=10)))
    assert cli.main(["tail", sid, "-n", "10"]) == 0
    assert "CLI-21" in capsys.readouterr().out

    # `status -v` shows the record's tail, which the tick refreshes: wait for it (flaked on CI 2026-09-10)
    assert wait_for_sync(lambda: any("CLI-21" in line for line in call_sync("get", id=sid)["tail"]))
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    assert sid in out and "agentshell" in out and "│" in out  # the verbose tail rows
    # the send above is on the record with who typed it (design §4.10 `sends`), and `-v` prints it
    sends = call_sync("get", id=sid)["sends"]
    assert [(e["from"], e["text"]) for e in sends] == [("person", "echo CLI-$((20+1))")]
    assert f"send {sends[0]['id']} from person" in out and "unread" not in out
    call_sync("msg", to=sid, text="a person's note")  # lands; the unread count shows, the body never
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    assert "mail:   1 unread" in out and "a person's note" not in out
    assert cli.main(["status", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["id"] for r in rows] == [sid] and rows[0]["state"] == "idle"

    assert cli.main(["mode", sid, "unattended"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: unattended"
    assert call_sync("get", id=sid)["unattended"] is True
    assert cli.main(["mode", sid, "interactive"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: interactive"

    assert cli.main(["kill", sid]) == 0
    assert capsys.readouterr().out.strip() == f"killed {sid}"
    wait_state(sid, "exited")

    assert cli.main(["shell", "-d", str(tmp_path)]) == 0  # name defaults to "shell"
    sid2 = capsys.readouterr().out.split()[0]
    wait_state(sid2, "idle")
    assert cli.main(["close", sid2]) == 0
    assert capsys.readouterr().out.strip() == f"closed {sid2}"
    assert call_sync("get", id=sid2)["state"] == "closed"
    assert cli.main(["shell", "-d", str(tmp_path), "live"]) == 0
    sid3 = capsys.readouterr().out.split()[0]
    wait_state(sid3, "idle")
    assert cli.main(["forget", sid3]) != 0  # a live record is refused: "kill it first"
    assert "kill it first" in capsys.readouterr().err
    assert cli.main(["forget", sid2]) == 0
    assert capsys.readouterr().out.strip() == f"forgot {sid2}"
    assert all(s["id"] != sid2 for s in call_sync("list"))
    assert cli.main(["kill", sid3]) == 0
    wait_state(sid3, "exited")
    call_sync("remove", id=sid)
    call_sync("remove", id=sid3)  # sid2 is already forgotten


def test_keys_reach_the_pane(subprocess_agent, tmp_path, capsys):
    assert cli.main(["shell", "keys", "-d", str(tmp_path)]) == 0
    sid = capsys.readouterr().out.split()[0]
    wait_state(sid, "idle")
    assert cli.main(["keys", sid, "e", "c", "h", "o", "Space", "K", "E", "Y", "S", "Enter"]) == 0
    assert wait_for_sync(lambda: any(line.strip() == "KEYS" for line in call_sync("tail", id=sid, lines=10)))
    call_sync("kill", id=sid)


def test_allow_and_deny(subprocess_agent, tmp_path, capsys):
    # a hook-fed adapter (the child registers `hookstub`): a shell's scraped state would race the hook
    assert cli.main(["new", "perm", "-a", "hookstub", "-d", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    sid = out.split()[0]
    assert "(hookstub, " in out
    call_sync("hook", session=sid, state="idle")
    wait_state(sid, "idle")

    assert cli.main(["allow", sid]) == 1
    assert capsys.readouterr().err == f"{sid} has no pending permission\n"  # exact: the pre-TD-018 line

    payload = {
        "hook_event_name": "PermissionRequest",
        "tool_name": "Bash",
        "tool_input": {"command": "git push"},
        "tool_use_id": "tu-cli",
    }

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(run_hook, sid, payload, "10")
        wait_state(sid, "needs-you")
        assert cli.main(["allow", sid, "looks fine"]) == 0
        assert capsys.readouterr().out.strip() == "allow: Bash: git push"
        cp = fut.result(timeout=15)
    assert json.loads(cp.stdout)["hookSpecificOutput"]["decision"] == {"behavior": "allow", "reason": "looks fine"}
    wait_state(sid, "working")

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(run_hook, sid, {**payload, "tool_use_id": "tu-cli-2"}, "10")
        wait_state(sid, "needs-you")
        assert cli.main(["deny", sid]) == 0
        cp = fut.result(timeout=15)
    assert json.loads(cp.stdout)["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    call_sync("kill", id=sid)


def test_errors_map_to_exit_codes(subprocess_agent, tmp_path, monkeypatch, capsys):
    assert cli.main(["kill", "ao-does-not-exist"]) == 1
    assert "error:" in capsys.readouterr().err
    assert cli.main(["new", "x", "-d", str(tmp_path / "missing")]) == 1
    assert "not a directory" in capsys.readouterr().err
    # no agent behind this home: exit 3 with the hint
    monkeypatch.setattr("shiftlead.service.UNIT_DIR", tmp_path / "units")  # no unit installed
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "empty-home"))
    assert cli.main(["status"]) == 3
    err = capsys.readouterr().err
    assert "not reachable" in err and "shiftlead-agent serve" in err


def test_json_on_every_subcommand(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-018: `--json` (global or after the subcommand) prints the RPC result and nothing else on
    stdout; errors are `{"error": …}` with the same exit codes."""

    def out():
        return json.loads(capsys.readouterr().out)

    assert cli.main(["--json", "new", "js", "-a", "agentshell", "-d", str(tmp_path)]) == 0  # `mode` is an agent's
    s = out()
    sid = s["id"]
    assert s["adapter"] == "agentshell" and s["dir"] == str(tmp_path)
    wait_state(sid, "idle")
    assert cli.main(["send", sid, "--json", "echo", "J-$((40+2))"]) == 0  # flag after the subcommand
    assert out() == {"ok": True, "id": sid}
    assert wait_for_sync(lambda: any("J-42" in line for line in call_sync("tail", id=sid, lines=10)))
    assert cli.main(["--json", "tail", sid, "-n", "5"]) == 0
    lines = out()
    assert isinstance(lines, list) and any("J-42" in line for line in lines)
    assert cli.main(["--json", "keys", sid, "Enter"]) == 0
    assert out() == {"ok": True, "id": sid}
    assert cli.main(["--json", "mode", sid, "unattended"]) == 0
    flipped = out()
    assert flipped["unattended"] is True and flipped["pause_prompt"]  # the gate's texts ride along (TD-100)
    assert cli.main(["--json", "status"]) == 0
    assert sid in [r["id"] for r in out()]  # the module agent holds other tests' sessions too
    assert cli.main(["--json", "kill", sid]) == 0
    assert out()["state"] == "exited"
    assert cli.main(["--json", "close", sid]) == 0
    assert out()["state"] == "closed"
    call_sync("remove", id=sid)

    # allow / deny: the hook-fed stub, a real hook process blocking on the permission
    assert cli.main(["--json", "new", "jperm", "-a", "hookstub", "-d", str(tmp_path)]) == 0
    pid = out()["id"]
    call_sync("hook", session=pid, state="idle")
    wait_state(pid, "idle")
    assert cli.main(["--json", "allow", pid]) == 1
    assert out() == {"error": f"{pid} has no pending permission"}
    payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "ls"}}
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(run_hook, pid, {**payload, "tool_use_id": "tu-json"}, "10")
        wait_state(pid, "needs-you")
        assert cli.main(["--json", "deny", pid, "nope"]) == 0
        assert out() == {"ok": True, "id": pid, "behavior": "deny", "tool_use_id": "tu-json"}
        cp = fut.result(timeout=15)
    assert json.loads(cp.stdout)["hookSpecificOutput"]["decision"] == {"behavior": "deny", "reason": "nope"}
    call_sync("kill", id=pid)

    # errors keep their exit codes, on stdout as JSON
    assert cli.main(["--json", "kill", "ao-nope"]) == 1
    assert out() == {"error": "no session ao-nope"}
    assert capsys.readouterr().err == ""
    monkeypatch.setattr("shiftlead.service.status", lambda: "shiftlead-agent: active")
    assert cli.main(["--json", "service", "status"]) == 0
    got = out()  # and the running build (design §4.4, TD-062 (c)); this test's agent runs the checkout
    assert got["status"] == "shiftlead-agent: active" and got["build"]["line"].startswith("host agent: build")
    monkeypatch.setattr("shiftlead.service.UNIT_DIR", tmp_path / "units")  # no unit installed
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "empty-home"))
    assert cli.main(["--json", "status"]) == 3
    e = out()
    assert "not reachable" in e["error"] and "shiftlead-agent serve" in e["hint"]


def test_send_wait(subprocess_agent, tmp_path, capsys):
    """`ao send --wait` prints the settled state; the errors map to exit 1 like any RPC error."""
    assert cli.main(["new", "sw", "-a", "hookstub", "-d", str(tmp_path)]) == 0
    sid = capsys.readouterr().out.split()[0]
    call_sync("hook", session=sid, state="idle")
    wait_state(sid, "idle")

    # Turns until the send returns, rather than one turn on a timer (TD-063). Until TD-204 `rpc_send`
    # read the revision it waits for *after* `_submit`, so on a slow runner a single working→idle
    # pair could land before that read and the stall window expired (CI: `showed no activity within
    # 4.69821 s`). The baseline is now read before the paste, but a pair that lands before the send
    # begins typing is still no start of it: whichever cycle lands after the paste satisfies both
    # waits, at any load, and the loop ends on idle so the settled state the command prints is unchanged.
    done = threading.Event()

    def turns():
        while not done.is_set():
            call_sync("hook", session=sid, state="working")
            call_sync("hook", session=sid, state="idle")
            done.wait(0.05)

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(turns)
        try:
            assert cli.main(["send", sid, "--wait", "--timeout", "5", "go"]) == 0
        finally:
            done.set()
        fut.result(timeout=5)  # `rpc_hook` applies the event inline, so the last idle is on the record
    assert capsys.readouterr().out.strip() == f"{sid}: idle"
    assert cli.main(["send", sid, "--wait", "--timeout", "1", "nothing happens"]) == 1
    assert "prompt-stalled" in capsys.readouterr().err
    call_sync("kill", id=sid)


def test_focus_and_attach_print_the_attach_argv_under_json(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-010 (b): `ao focus` / `--attach` exec `tmux attach`; under --json the argv is printed instead
    (an exec cannot be tested here). The socket comes from the environment, as the pty bridge's does."""
    assert cli.main(["--json", "shell", "att", "-d", str(tmp_path), "--attach"]) == 0
    out = json.loads(capsys.readouterr().out)
    sid = out["id"]
    assert out["attach"][:6] == ["tmux", "-L", subprocess_agent.sock_name, "attach", "-t", f"={sid}:"]
    assert "set-option" not in out["attach"]  # the mouse is the browser's (TD-174)
    wait_state(sid, "idle")
    assert cli.main(["--json", "focus", sid]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["id"] == sid and out["state"] == "idle" and out["attach"][5] == f"={sid}:"
    assert cli.main(["focus", "ao-nope"]) == 1
    assert "no session ao-nope" in capsys.readouterr().err
    # a real focus runs tmux attach as a child: patch it (no tty here) and check the argv
    seen = {}
    monkeypatch.setattr("shiftlead.cli.subprocess.call", lambda argv: seen.update(argv=argv) or 0)
    assert cli.main(["focus", sid]) == 0
    assert seen["argv"][0] == "tmux" and seen["argv"][3:6] == ["attach", "-t", f"={sid}:"]
    # killed: `exited` like a natural exit, but the record says the pane is gone (TD-023) — shiftlead's
    # own line, exit 1, and tmux is never run
    assert call_sync("kill", id=sid)["pane"] is False
    wait_state(sid, "exited")
    monkeypatch.setattr("shiftlead.cli.subprocess.call", lambda argv: pytest.fail(f"tmux was run: {argv}"))
    assert cli.main(["focus", sid]) == 1
    assert "pane is gone" in capsys.readouterr().err
    monkeypatch.undo()
    call_sync("close", id=sid)
    assert cli.main(["focus", sid]) == 1
    assert "closed" in capsys.readouterr().err
    call_sync("remove", id=sid)


def test_explain_file_and_session(subprocess_agent, tmp_path, capsys):
    """TD-015: `ao explain --file` classifies a saved screen with the adapter's rules; `ao explain <id>`
    shows a live session's screen and reason; both take --json."""
    fixture = str(pathlib.Path(__file__).parent / "fixtures" / "screens" / "usage-limit-reached.txt")
    assert cli.main(["explain", "--file", fixture]) == 0
    out = capsys.readouterr().out
    assert "rule: usage-limit → limited" in out and "evidence │" in out and "usage limit reached" in out.lower()
    assert cli.main(["--json", "explain", "--file", fixture]) == 0
    x = json.loads(capsys.readouterr().out)
    assert x["match"]["rule"] == "usage-limit" and x["match"]["pending"]["kind"] == "limit"
    assert cli.main(["explain", "--file", fixture, "-a", "shell"]) == 1
    assert "no screen rules" in capsys.readouterr().err
    assert cli.main(["explain"]) == 2
    assert cli.main(["explain", "--file", str(tmp_path / "nope.txt")]) == 1
    assert "cannot read" in capsys.readouterr().err
    capsys.readouterr()
    assert cli.main(["shell", "ex", "-d", str(tmp_path)]) == 0
    sid = capsys.readouterr().out.split()[0]
    wait_state(sid, "idle")

    def explain() -> str:
        assert cli.main(["explain", sid]) == 0
        return capsys.readouterr().out

    # `idle` says the shell is the foreground process, which is true before its prompt has painted:
    # `explain` then has an empty screen and prints no `screen:` section at all. Wait for the
    # section being asserted on, not for a duration (TD-033).
    out = wait_screen(sid, explain, lambda o: "screen:" in o, what="the pane's screen in `ao explain`")
    assert out.startswith(f"{sid}  idle (scraped)") and "why: shell has no screen rules" in out
    call_sync("kill", id=sid)


def test_skill_prints_the_rules(capsys):
    """TD-019: `ao --skill` prints the packaged skill and exits 0 without an agent."""
    with pytest.raises(SystemExit) as e:
        cli.main(["--skill"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("---\nname: ao\n")
    for must in (
        "SHIFTLEAD_SESSION",
        "ao status --json",
        "prompt-stuck",
        "invariant 1",
        "never",
        # the membership half of the gate (TD-036 step 2): both refusals, and who may hand control
        # on — a session that already controls the target, not only a person (review 2026-09-13)
        "not in its controllers",
        "needs the control grant",
        "or one of its current controllers",
        "ao control",
        # the mail rules (design §4.10, TD-052 step 2), the instructions rule above the rest
        "instructions come from your controllers and from people",
        "read your inbox before acting",
        "answer an `ask`",
        "never broadcast",
        "ao msg person",
        "ao progress none",  # TD-053 step 1: declared before exiting, or the exit reads as a crash
    ):
        assert must in out.lower() or must in out, must
    # A budget, not a law: the skill is read in full by every session that runs `ao --skill`, so
    # it stays skimmable. Raised from 120 to 125 on 2026-09-20 (TD-079 step 3) for the outcome
    # rule — a command no session is told to run is half-shipped, which is this test's own
    # argument. Raise it only for a rule a session cannot work without, and compress first.
    # Raised to 129 on 2026-12-04 (TD-2668) for how a stage's, audit's or job's session ends its run:
    # following the skill alone, it was told an ending (`restart`) the home refuses it.
    assert out.count("\n") <= 129


def test_grant_revoke_and_the_caller(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-028 step 1: `ao` sends SHIFTLEAD_SESSION as the caller; `ao grant` / `ao revoke` edit
    `capabilities`, shown by `ao status -v` and `--json`; `ao new --grant` sets it at create.
    TD-036: the grant is now only half the gate — the caller must also be in the target's
    `controllers`."""

    def out():
        return json.loads(capsys.readouterr().out)

    (tmp_path / "ga").mkdir()  # a session, not a shell: a directory of its own (the anchor rule)
    assert cli.main(["--json", "new", "ga", "-a", "agentshell", "-d", str(tmp_path / "ga")]) == 0
    a = out()["id"]
    (tmp_path / "gb").mkdir()  # an agent stand-in (it is made unattended) in a directory of its own
    assert cli.main(["--json", "new", "gb", "-a", "agentshell", "-d", str(tmp_path / "gb")]) == 0
    b = out()["id"]
    wait_state(a, "idle")
    wait_state(b, "idle")
    call_sync("set_mode", id=b, unattended=True)  # a worker; an interactive b is §9 invariant 5's case
    monkeypatch.setenv("SHIFTLEAD_SESSION", a)  # now `ao` runs inside session a
    assert cli.main(["kill", b]) == 1
    assert "needs the control grant" in capsys.readouterr().err
    assert cli.main(["--json", "grant", a, "control"]) == 1  # no self-grant
    assert "needs the control grant" in out()["error"]
    assert cli.main(["--json", "status"]) == 0  # reads pass
    assert {s["id"] for s in out()} >= {a, b}
    assert cli.main(["send", a, "echo", "self-ok"]) == 0  # self passes
    monkeypatch.delenv("SHIFTLEAD_SESSION")  # a person at a terminal
    assert cli.main(["grant", a, "control"]) == 0
    assert capsys.readouterr().out.strip() == f"{a}: grants control"
    assert cli.main(["status", "-v"]) == 0
    assert "grants: control" in capsys.readouterr().out
    monkeypatch.setenv("SHIFTLEAD_SESSION", a)
    # The grant alone is no longer enough (TD-036): a is not in b's controllers, and an empty list
    # means nobody may act. `ao control` lands in step 2; here the RPC stands in for it.
    assert cli.main(["--json", "kill", b]) == 1
    assert "not in its controllers" in out()["error"]
    call_sync("set_controllers", id=b, add=[a])
    assert cli.main(["--json", "kill", b]) == 0
    assert out()["state"] == "exited"
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["--json", "revoke", a, "control"]) == 0
    assert out()["capabilities"] == []
    assert cli.main(["--json", "new", "gc", "-a", "agentshell", "-d", str(tmp_path), "--grant", "control"]) == 0
    c = out()
    assert c["capabilities"] == ["control"]
    for sid in (a, c["id"]):
        call_sync("kill", id=sid)


def test_control_and_new_controller(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-036 step 2: `ao control <controller> add|remove <session>…` edits membership from the
    lead's side, `ao new --controller` sets it at create, `ao status -v` prints both
    directions, and `ao new` says so when a session starts with nobody able to act on it."""

    def out():
        return json.loads(capsys.readouterr().out)

    monkeypatch.chdir(tmp_path)  # `ao control orc add w1` resolves bare names against the cwd
    (tmp_path / "orc").mkdir()  # a session, not a shell: a directory of its own (the anchor rule)
    assert cli.main(["--json", "new", "orc", "-a", "agentshell", "-d", str(tmp_path / "orc")]) == 0
    orc = out()["id"]
    (tmp_path / "w1").mkdir()  # an agent stand-in (it is made unattended) in a directory of its own
    assert cli.main(["new", "w1", "-a", "agentshell", "-d", str(tmp_path / "w1")]) == 0
    # the no-controller line, printed once, in the person's own words
    said = capsys.readouterr().out
    assert "starts with no controller: nobody may act on it" in said
    w1 = call_sync("list")
    w1 = next(s_["id"] for s_ in w1 if s_["name"] == "w1")
    wait_state(orc, "idle")
    wait_state(w1, "idle")
    call_sync("set_grants", id=orc, add=["control"])

    # a bare name works on both sides (design §4.1), and the output says who is over the session
    assert cli.main(["control", "orc", "add", "w1"]) == 0
    assert capsys.readouterr().out.strip() == f"{w1}: under {orc}"
    assert call_sync("get", id=w1)["controllers"] == [orc]
    # …so the lead can now act on it — once it is a worker. Interactive, it is a person's
    # session and out of reach whatever the list says (§9 invariant 5, TD-041); `ao mode` is how
    # a person hands it over, and the CLI shows the refusal as it came
    monkeypatch.setenv("SHIFTLEAD_SESSION", orc)
    assert cli.main(["send", w1, "echo", "ok"]) == 1
    assert "invariant 5" in capsys.readouterr().err
    assert cli.main(["control", "orc", "add", "w1"]) == 1  # nor may a session add itself to one
    assert "invariant 5" in capsys.readouterr().err
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["mode", w1, "unattended"]) == 0
    assert capsys.readouterr().out.strip() == f"{w1}: unattended"
    monkeypatch.setenv("SHIFTLEAD_SESSION", orc)
    assert cli.main(["send", w1, "echo", "ok"]) == 0
    monkeypatch.delenv("SHIFTLEAD_SESSION")

    # both directions in `status -v`
    assert cli.main(["status", "-v"]) == 0
    shown = capsys.readouterr().out
    assert f"under:  {orc}" in shown
    assert f"members: {w1}" in shown

    # one refusal does not lose the rest, and the exit code says something was refused
    assert cli.main(["--json", "control", "orc", "add", "w1", "nosuchsession", "nosuchsession"]) == 1
    res = out()
    assert [s_["id"] for s_ in res["sessions"]] == [w1]
    # one entry per attempt, not per name: the same bad name twice is two answers
    assert [r["session"] for r in res["refused"]] == ["nosuchsession", "nosuchsession"]
    # a lead may not be made to control itself — refused by the agent, not by the CLI
    assert cli.main(["control", "orc", "add", "orc"]) == 1
    assert "cannot be its own controller" in capsys.readouterr().err

    assert cli.main(["control", "orc", "remove", "w1"]) == 0
    assert capsys.readouterr().out.strip() == f"{w1}: under nobody"
    assert call_sync("get", id=w1)["controllers"] == []

    # --controller at create, and it is resolved from a name like every other id
    assert cli.main(["--json", "new", "w2", "-a", "agentshell", "-d", str(tmp_path), "--controller", "orc"]) == 0
    w2 = out()
    assert w2["controllers"] == [orc]
    # a --controller that resolves to nothing refuses *before* the create RPC, so no session, no
    # pane, and nothing to clean up (review 2026-09-13)
    before = {s_["id"] for s_ in call_sync("list")}
    assert cli.main(["--json", "new", "w3", "-a", "agentshell", "-d", str(tmp_path), "--controller", "ghost"]) == 1
    assert "no session named ghost here" in out()["error"]
    assert {s_["id"] for s_ in call_sync("list")} == before
    for sid in (orc, w1, w2["id"]):
        call_sync("kill", id=sid)


def test_until_parses_the_shapes_a_person_types_and_refuses_the_rest():
    """`ao new --until` / `ao until` (design §6, TD-026). The friendly parsing is the client's,
    because "the next 06:00" is a question about the caller's clock — the agent only ever stores the
    instant."""
    from shiftlead.cli import stop_time

    now = datetime.datetime.now().astimezone()
    plus = datetime.datetime.fromisoformat(stop_time("+90m"))
    assert datetime.timedelta(minutes=89) < plus - now.astimezone(datetime.UTC) < datetime.timedelta(minutes=91)
    at = datetime.datetime.fromisoformat(stop_time("06:00")).astimezone()
    assert (at.hour, at.minute) == (6, 0) and at > now  # the *next* 06:00, never one in the past
    assert (at - now) < datetime.timedelta(days=1)
    assert stop_time("2026-09-14T06:00:00Z") == "2026-09-14T06:00:00+00:00".replace("+00:00", "Z")
    naive = datetime.datetime.fromisoformat(stop_time("2026-09-14T06:00:00")).astimezone()
    assert (naive.hour, naive.minute) == (6, 0)  # no zone means the caller's, for the same reason
    for bad in ("", "nope", "25:00", "06:99"):
        with pytest.raises(AgentError):
            stop_time(bad)


@pytest.mark.parametrize(
    ("zone", "now", "want"),
    [
        ("America/Denver", "2026-10-31T08:42:00", "2026-11-01T13:00:00Z"),  # MDT today, MST tomorrow
        ("America/Denver", "2026-03-07T08:42:00", "2026-03-08T12:00:00Z"),  # MST today, MDT tomorrow
        ("America/Denver", "2026-10-31T05:00:00", "2026-10-31T12:00:00Z"),  # still ahead today
    ],
)
def test_until_a_time_of_day_takes_that_days_offset_across_a_dst_change(monkeypatch, zone, now, want):
    """TD-1290: `06:00` the evening before a DST change is 06:00 on tomorrow's clock. Today's offset
    carried to tomorrow made it 05:00 (or 07:00), and the time-of-day test failed on that one day."""
    if not hasattr(time, "tzset"):
        pytest.skip("no tzset on this platform")
    import shiftlead.cli as cli

    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        fixed = datetime.datetime.fromisoformat(now).astimezone()

        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed if tz is None else fixed.astimezone(tz)

        monkeypatch.setattr(cli, "datetime", Clock)
        assert cli.stop_time("06:00") == want
    finally:
        monkeypatch.undo()
        time.tzset()


def test_new_until_needs_unattended_and_carries_the_wrap_up_words(tmp_path, monkeypatch, capsys):
    """A stop time is a policy and policies leave interactive sessions alone (§4.2), so `--until`
    without `--unattended` is refused rather than stored where nothing will act on it. The wrap-up
    wording travels with the record — `sessionorc` must not know what a brief is — and it is the one
    `ao team stop` sends, so both ways of ending a worker say the same thing."""
    from shiftlead import teams
    from shiftlead.cli import _stop

    args = argparse.Namespace(until="+2h", unattended=False)
    with pytest.raises(AgentError, match="unattended"):
        _stop(args)
    assert _stop(argparse.Namespace(until=None, unattended=True)) == {}
    sent = _stop(argparse.Namespace(until="+2h", unattended=True))
    assert sent["wrapup_prompt"] == teams.WRAPUP_PROMPT and sent["run_until"].endswith("Z")


def test_stop_note_reads_in_the_local_clock(monkeypatch):
    from shiftlead.cli import stop_note

    assert stop_note({}) == ""
    # two hours on in UTC, then the local clock: added to a local time, the offset stays today's across a DST change
    when = (datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=2)).astimezone()
    iso = when.astimezone(datetime.UTC).isoformat().replace("+00:00", "Z")
    note = stop_note({"run_until": iso})
    assert note.startswith("stops ") and f"{when:%H:%M}" in note  # the reader's clock, not UTC
    assert "wrap-up sent" in stop_note({"run_until": iso, "wrapup_sent_at": iso})


def test_progress_and_finding_report_on_the_calling_session(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-028 step 2: `ao progress` / `ao finding` land on the caller's own record (or `--id`),
    print the report line, and show up in `ao status -v` and `--json`; `ao new --lane` sets the lane."""

    def out():
        return json.loads(capsys.readouterr().out)

    assert cli.main(["--json", "new", "grinder", "-a", "shell", "-d", str(tmp_path), "--lane", "td-27,TD-19"]) == 0
    sid = out()["id"]
    wait_state(sid, "idle")
    # a person at a terminal with no session of their own is told, not guessed at
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    assert cli.main(["progress", "claim", "TD-027"]) == 2
    assert "run this inside an shiftlead session" in capsys.readouterr().err
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)  # now `ao` runs inside the grinder
    assert cli.main(["progress", "claim", "td-27"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: TD-027 · 0/2 done"
    assert cli.main(["--json", "progress", "done", "TD-027", "--pr", "60"]) == 0
    assert out()["progress"][0] == {
        "ref": "TD-027",
        "status": "done",
        "pr": 60,
        "why": None,
        "source": "declared",
        "branch": None,  # a declaration never carries one (TD-045)
        "review_pr": None,  # TD-150: only the tick sets it, beside a declared claim
        "slices": [],  # TD-325: a merged PR on the claim, declared with --slice or derived
        "ci": "unknown",  # TD-637: a record with no checkout reads no checks
        "forced": False,  # TD-3959: claimed with `--force`
        "at": call_sync("get", id=sid)["progress"][0]["at"],
    }
    assert cli.main(["finding", "TD-029", "--priority", "low"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: filed TD-029 (low)"
    assert cli.main(["progress", "drop", "TD-019", "--why", "phase 5"]) == 0
    capsys.readouterr()
    call_sync("hook", session=sid, model="claude-opus-5")  # TD-031: as a hook would report it
    assert cli.main(["status", "-v"]) == 0
    shown = capsys.readouterr().out
    assert "report: TD-027 → #60 · 1/2 done" in shown and "filed:  TD-029 (low)" in shown
    # `shell` has no opinion on how a model name shortens, so it prints as observed (TD-031)
    assert "model:  claude-opus-5" in shown
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["--json", "finding", "#67", "--id", sid]) == 0  # a person, or a lead, for a worker
    assert [f["ref"] for f in out()["findings"]] == ["TD-029", "#67"]
    call_sync("kill", id=sid)


def test_ao_new_says_which_session_holds_the_name(subprocess_agent, tmp_path, capsys):
    """TD-030: `ao new` prints §4.1's refusal with the id to switch to, and `--json` carries that id
    as a field; `ao shell` sends no name at all, so the agent names it."""
    assert cli.main(["new", "aotest", "-a", "shell", "-d", str(tmp_path)]) == 0
    sid = capsys.readouterr().out.split()[0]
    wait_state(sid, "idle")
    assert cli.main(["new", "aotest", "-a", "shell", "-d", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "aotest is running — switch to it" in err and f"ao focus {sid}" in err  # the message, then the hint
    assert cli.main(["--json", "new", "aotest", "-a", "shell", "-d", str(tmp_path)]) == 1
    refused = json.loads(capsys.readouterr().out)
    assert refused["holder"] == sid and refused["holder_state"] == "idle" and f"ao focus {sid}" in refused["hint"]
    assert cli.main(["shell", "-d", str(tmp_path)]) == 0  # named by the agent, not by `ao`
    other = capsys.readouterr().out.split()[0]
    assert other.endswith("-shell") and call_sync("get", id=other)["name"] == "shell"
    for x in (sid, other):
        call_sync("kill", id=x)


def test_every_subcommand_takes_a_bare_name(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-030 step 5, design §4.1: a bare name resolves to the one session of that name here; a
    full id always means itself; ambiguity and absence are errors, never a guess."""
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    assert cli.main(["--json", "new", "w", "-a", "agentshell", "-d", str(tmp_path / "one")]) == 0
    first = json.loads(capsys.readouterr().out)["id"]
    wait_state(first, "idle")
    monkeypatch.chdir(tmp_path / "one")
    assert cli.main(["--json", "tail", "w", "-n", "1"]) == 0  # the name, not the id
    capsys.readouterr()
    assert cli.main(["--json", "mode", "w", "unattended"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == first
    assert cli.main(["--json", "progress", "claim", "TD-030", "--id", "w"]) == 0  # `--id` too
    assert json.loads(capsys.readouterr().out)["id"] == first
    assert cli.main(["--json", "tail", first]) == 0  # the full id still means itself
    capsys.readouterr()
    assert cli.main(["tail", "nobody"]) == 1
    assert "no session named nobody here" in capsys.readouterr().err
    # a second session of that name in a sibling directory: from the parent, both are "here"
    assert cli.main(["--json", "new", "w", "-a", "agentshell", "-d", str(tmp_path / "two")]) == 0
    second = json.loads(capsys.readouterr().out)["id"]
    wait_state(second, "idle")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["tail", "w"]) == 1
    assert f"w is ambiguous here — {', '.join(sorted([first, second]))}" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path / "two")
    assert cli.main(["--json", "tail", "w", "-n", "1"]) == 0  # unambiguous again in its own directory
    capsys.readouterr()
    # an exited session of the name does not shadow the live one, and loses to nothing else
    call_sync("kill", id=second)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--json", "mode", "w", "interactive"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == first  # the live one wins
    call_sync("kill", id=first)


def test_ao_new_team_and_project_badges(subprocess_agent, tmp_path, capsys):
    """TD-040 step (b), design §4.9: `ao new --team` passes a plain string through to the record;
    `status --json` carries it and `status -v` prints one line each when set. There is no
    `--project` (TD-722): the badge is the directory's repo's, and `tmp_path` is in no repo."""
    with pytest.raises(SystemExit):
        cli.main(["new", "p", "-a", "shell", "-d", str(tmp_path), "--project", "shiftlead"])  # an unknown flag
    capsys.readouterr()
    argv = ["--json", "new", "g", "-a", "shell", "-d", str(tmp_path), "--team", "ao-grind"]
    assert cli.main(argv) == 0
    s = json.loads(capsys.readouterr().out)
    assert (s["team"], s["project"]) == ("ao-grind", "")
    assert cli.main(["--json", "shell", "-d", str(tmp_path)]) == 0  # `ao shell` has no flags: empty badges
    sh = json.loads(capsys.readouterr().out)
    assert (sh["team"], sh["project"]) == ("", "")
    assert cli.main(["--json", "status"]) == 0
    by_id = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert (by_id[s["id"]]["team"], by_id[s["id"]]["project"]) == ("ao-grind", "")
    assert cli.main(["status", "-v"]) == 0
    shown = capsys.readouterr().out
    assert "team:   ao-grind" in shown and "project:" not in shown
    assert shown.count("team:") == 1  # the shell session shows neither line
    for sid in (s["id"], sh["id"]):
        call_sync("kill", id=sid)


# ── TD-049: a manager blocks instead of sleeping (design §4.8 "Waking a manager") ──────────────


def test_the_wake_vocabulary_ignores_what_moves_every_tick_and_notices_what_a_lead_acts_on():
    """The exclusions are the whole point (design §4.8).

    `last_output`, `tail`, `since`, `seen_at` and `git` move on almost every tick of a healthy
    session. A digest over the whole record would wake a lead continuously and be worth less than
    the poll it replaces, so the vocabulary is short and deliberate.
    """
    from sessionorc.models import wake_digest

    base = {
        "id": "a",
        "state": "working",
        "exit_code": None,
        "pending": None,
        "progress": [],
        "findings": [],
        "controllers": ["lead"],
    }
    same = wake_digest(base)
    for noise in ("last_output", "tail", "since", "seen_at", "git", "subagents", "model", "name"):
        assert wake_digest({**base, noise: "moved"}) == same, f"{noise} must not wake a lead"
    # a permission's countdown is not the event; the question is
    asking = {**base, "state": "needs-you", "pending": {"kind": "permission", "text": "rm -rf x", "deadline": "1"}}
    assert wake_digest(asking) == wake_digest({**asking, "pending": {**asking["pending"], "deadline": "2"}})
    assert wake_digest(asking) != same

    # and the four things a lead exists to react to
    assert wake_digest({**base, "state": "exited"}) != same
    assert wake_digest({**base, "progress": [{"ref": "TD-1", "status": "done", "pr": 7}]}) != same
    assert wake_digest({**base, "findings": [{"ref": "TD-2", "priority": "high"}]}) != same
    assert wake_digest({**base, "controllers": []}) != same
    # a techlead seat's questions (§4.9b): the count leaving zero wakes its manager, 1→2 does not
    assert wake_digest({**base, "asks_waiting": 0}) == same
    assert wake_digest({**base, "asks_waiting": 1}) != same
    assert wake_digest({**base, "asks_waiting": 1}) == wake_digest({**base, "asks_waiting": 2})


def test_a_lead_waits_on_what_it_controls_and_a_person_sees_everything():
    """Scope reuses the authority rule (§4.8): a lead waits on exactly what it may act on."""
    from sessionorc.waits import wait_scope

    ss = [{"id": "m1", "controllers": ["lead"]}, {"id": "m2", "controllers": ["other"]}, {"id": "m3"}]
    assert [s["id"] for s in wait_scope(ss, "lead", "controlled")] == ["m1"]
    assert [s["id"] for s in wait_scope(ss, "lead", "all")] == ["m1", "m2", "m3"]
    assert [s["id"] for s in wait_scope(ss, None, "controlled")] == ["m1", "m2", "m3"]  # a person


def test_an_event_that_fired_while_the_lead_was_busy_is_still_there_when_it_comes_back():
    """The case that decides whether this is worth having (design §4.8, TD-049 step 4).

    A lead is not blocked mid-turn — it is running a cadence check or writing a board line — and a
    lead that misses the one event it existed for is worse than a poll. The comparison is against
    what this caller last *saw*, not against what happened to be streamed while it listened, so
    the `subscribe` snapshot answers it before the stream is ever read.
    """
    from sessionorc.models import wake_digest
    from sessionorc.waits import wake_changes

    working = {"id": "m1", "state": "working", "controllers": ["lead"], "progress": []}
    done = {**working, "state": "idle", "progress": [{"ref": "TD-1", "status": "done", "pr": 7}]}

    # first wait ever: record where we are, wake on nothing — otherwise every lead's first call
    # returns its whole fleet and it learns to ignore the result
    changed, cursor = wake_changes({}, [working])
    assert changed == [] and cursor == {"m1": wake_digest(working)}

    # the worker finishes while the lead is mid-turn; the next wait still sees it
    changed, cursor2 = wake_changes(cursor, [done])
    assert [s["id"] for s in changed] == ["m1"]
    # and does not report it twice
    assert wake_changes(cursor2, [done]) == ([], cursor2)


def test_a_session_that_went_away_is_a_wake_of_its_own():
    """The one a lead most needs: a member that exited and was forgotten has no record to diff."""
    from sessionorc.waits import wake_changes

    _, cursor = wake_changes({}, [{"id": "m1", "state": "working", "controllers": ["lead"]}])
    changed, cursor2 = wake_changes(cursor, [])
    assert changed == [{"id": "m1", "gone": True}] and cursor2 == {}


def test_wait_returns_at_the_timeout_when_nothing_changes(subprocess_agent, capsys):
    """A quiet fleet costs one blocked connection and returns at the fallback interval."""
    import time

    t0 = time.monotonic()
    assert cli.main(["wait", "--timeout", "1.2", "--scope", "all"]) == 0
    assert 1.0 <= time.monotonic() - t0 < 12.0
    assert "nothing changed" in (out := capsys.readouterr().out)
    assert cli.END_THE_TURN not in out  # no session: a person at a terminal is never rung


def test_a_poll_that_finds_nothing_tells_a_session_to_end_its_turn(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-153 (design §4.10 *Waiting on mail is ending the turn*): a session looping on `ao wait` or
    `ao inbox --unread` stays `working` and is never rung, so the reply that found nothing says so —
    on stdout in prose, on stderr under `--json` so the JSON still parses — and a person at a
    terminal, who is never rung, is not told it."""
    sid = call_sync("create", name="poller", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])["id"]
    assert cli.main(["inbox", "--unread"]) == 0  # the person inbox: no line
    assert cli.END_THE_TURN not in capsys.readouterr().out
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    assert cli.main(["inbox", "--unread"]) == 0
    assert cli.END_THE_TURN in capsys.readouterr().out
    assert cli.main(["--json", "inbox", "--unread"]) == 0
    got = capsys.readouterr()
    assert json.loads(got.out)["entries"] == [] and cli.END_THE_TURN in got.err
    assert cli.main(["wait", "--timeout", "1.2"]) == 0
    assert cli.END_THE_TURN in (out := capsys.readouterr().out) and "nothing changed" in out
    call_sync("msg", to=sid, text="from the person")
    # TD-327: a wait that times out while mail is unread — mail it does not wake on, or that an earlier
    # wait reported — prints the unread line alone, never *nothing unread*
    assert cli.main(["wait", "--timeout", "1.2"]) == 0
    out = capsys.readouterr().out
    assert "nothing changed" in out and "you have 1 unread" in out and cli.END_THE_TURN not in out
    assert cli.main(["inbox", "--unread"]) == 0  # found something: no line
    assert cli.END_THE_TURN not in capsys.readouterr().out
    call_sync("kill", id=sid)


def test_a_worker_marking_done_wakes_a_waiting_lead_within_seconds(subprocess_agent, tmp_path, capsys):
    """TD-049's own "Done when": a worker marking `done --pr N` reaches a *blocked* lead in
    seconds rather than within a tick. This is the stream half — the snapshot half is the test
    below — so the waiter has to be blocked before the change is made.

    It runs as a subprocess, not a thread: `ao wait` blocks, and a thread sharing this process's
    stdout would race `capsys` with the main thread. It waits in the **default** scope, under a
    real lead that controls exactly this worker, which is both how a lead uses it and what keeps
    the rest of the suite's churn in this shared agent out of the result.
    """
    (tmp_path / "lead").mkdir()
    assert cli.main(["--json", "shell", "-d", str(tmp_path / "lead"), "lead1"]) == 0
    lead = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["--json", "shell", "-d", str(tmp_path), "w1"]) == 0
    sid = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["control", lead, "add", sid]) == 0
    env = {**os.environ, "SHIFTLEAD_SESSION": lead}

    def wait_once(timeout: str) -> subprocess.Popen:
        return subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from shiftlead.cli import main; raise SystemExit(main())",
                "--json",
                "wait",
                "--timeout",
                timeout,
            ],
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )

    wait_once("2").communicate(timeout=20)  # the lead's first wait: records the cursor, wakes on nothing
    waiter = wait_once("25")
    try:
        time.sleep(1.5)  # let it get past `list` and settle into the stream
        t0 = time.monotonic()
        assert cli.main(["progress", "done", "TD-999", "--pr", "7", "--id", sid]) == 0
        out, _ = waiter.communicate(timeout=30)
        assert time.monotonic() - t0 < 20.0  # seconds, not a tick
        woke = json.loads(out or "{}").get("changed") or []
        assert any(
            r.get("id") == sid and any(p.get("ref") == "TD-999" and p.get("pr") == 7 for p in r.get("progress") or [])
            for r in woke
        ), f"the lead did not wake on the worker's done: {out!r}"
    finally:
        if waiter.poll() is None:
            waiter.kill()
        for x in (sid, lead):
            cli.main(["kill", x])


def test_the_snapshot_is_a_list_call_not_a_timed_burst(subprocess_agent, tmp_path, capsys):
    """The first shape of this was a heuristic: read `subscribe`'s opening burst until it goes
    quiet for 0.4 s, then judge it. A burst has no end marker, so a gap in a slow or large one
    reads as "that is all" — and `wake_changes` then reports every record not yet received as
    **gone** and drops it from the cursor. A lead would be told its whole fleet had vanished.

    `list` has a definite answer, so there is no window to get wrong. This pins the shape: a wait
    that returns immediately because something changed while the caller was busy must do so
    without ever reading the stream.
    """
    from sessionorc.waits import wake_changes

    # the bug itself, at the level it bit: a partial view is not an empty fleet
    changed, cursor = wake_changes({"m1": "A", "m2": "B"}, [{"id": "m1", "state": "working"}])
    assert {c["id"] for c in changed if c.get("gone")} == {"m2"}, "a missing record still reads as gone"
    assert "m2" not in cursor, "and is dropped from the cursor — which is why the input must be complete"

    # end to end: a change made before the wait starts returns at once, from `list`
    assert cli.main(["--json", "shell", "-d", str(tmp_path), "w2"]) == 0
    sid = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["wait", "--timeout", "1", "--scope", "all"]) == 0  # record the cursor
    capsys.readouterr()
    assert cli.main(["progress", "claim", "TD-998", "--id", sid]) == 0
    import time

    t0 = time.monotonic()
    assert cli.main(["--json", "wait", "--timeout", "30", "--scope", "all"]) == 0
    assert time.monotonic() - t0 < 5.0, "a change already in the record needs no stream at all"
    assert "TD-998" in capsys.readouterr().out
    cli.main(["kill", sid])


def test_a_cursor_that_cannot_be_read_wakes_on_everything_rather_than_on_nothing(tmp_path, monkeypatch):
    """Three cursors, three answers (review of PR #145).

    The dangerous one is the middle: a corrupt cursor that read as `{}` would look like a first
    wait and *swallow* everything that changed since the last good write — silently, which is the
    one failure this command must not have. Unknown has to mean "wake on everything".
    """
    from sessionorc.waits import read_cursor, wake_changes, write_cursor

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    rec = [{"id": "m1", "state": "working", "controllers": ["lead"]}]

    assert read_cursor("lead") == {}  # never waited
    assert wake_changes({}, rec) == ([], {"m1": wake_digest_of(rec[0])})

    write_cursor("lead", {"m1": wake_digest_of(rec[0])})
    assert read_cursor("lead") == {"m1": wake_digest_of(rec[0])}
    assert wake_changes(read_cursor("lead"), rec)[0] == []  # nothing moved

    # a cursor that exists and is unreadable is *unknown*, not empty
    from sessionorc.waits import cursor_file as _cursor_file

    _cursor_file("lead").write_text("{ truncated")
    assert read_cursor("lead") is None
    assert wake_changes(None, rec)[0] == rec


def wake_digest_of(s):
    from sessionorc.models import wake_digest

    return wake_digest(s)


def test_two_callers_whose_ids_differ_only_past_the_slug_do_not_share_a_cursor(tmp_path, monkeypatch):
    """`naming.slug` truncates, so a digest keeps the filename unique (review of PR #145)."""
    from sessionorc.waits import cursor_file as _cursor_file

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    a = "ao-agentorc-a-very-long-orchestrator-session-name-one"
    b = "ao-agentorc-a-very-long-orchestrator-session-name-two"
    assert _cursor_file(a) != _cursor_file(b)


def test_the_skill_tells_a_session_that_ao_wait_exists():
    """A command no session knows about is half-shipped: `ao --skill` is where a supervising
    session learns what it can do, and `ao wait` changes how such a session is written."""
    skill = (pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "skill.md").read_text()
    assert "ao wait" in skill
    assert "silence is not an event" in skill.lower()  # the limit, where the reader will act on it


def test_the_grinder_preset_says_what_a_worker_does_with_a_contradiction(capsys):
    """TD-134, TD-471 (design §4.10 *A disagreement, worked*): an `ask` to both and its citations are named, the worker
    never picks one, and the unanswered case goes to the person — never a stalled worker."""
    text = (pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/grinder.md").read_text()
    line = next(ln for ln in text.splitlines() if "--kind ask --cites" in ln)
    example = re.search(r"`(ao msg [^`]*)`", line).group(1)
    # the example parses as written: a worker that types it puts the ask to both, not a usage error
    argv = example.split()[1:]
    args = cli.build_parser().parse_args([a.replace("<", "").replace(">", "") for a in argv])
    assert args.kind == "ask" and len(cli._refs(args.cites)) == 2
    with pytest.raises(SystemExit):  # the folded kind is no choice of `ao msg`, refused naming §4.10
        cli.build_parser().parse_args(["msg", "a", "b", "x", "--kind", "conflict"])
    assert CITES_ON_AN_ASK in capsys.readouterr().err
    assert "never pick one" in text and "the first reply is the ruling" in text
    assert "ask the person yourself" in text


def test_the_skill_and_the_presets_say_waiting_on_mail_is_ending_the_turn():
    """TD-153 (design §4.10): the doorbell rings only a hook-confirmed idle, so a session that
    polls for mail in a loop is never rung. Where a session reads how to wait, it reads that."""
    root = pathlib.Path(__file__).parents[1]
    skill = (root / "src" / "shiftlead" / "skill.md").read_text()
    assert "Waiting on mail is ending the turn" in skill and "never a loop" in skill
    briefs = sorted((root / "src" / "shiftlead" / "briefs").glob("*.md")) + [root / "docs/briefs/designer-ao-1.md"]
    for p in briefs:
        text = p.read_text()
        assert "never wait for input" not in text, p.name  # read as *never be idle*
        if "Nobody is driving you" in text:
            # the fact-checker's alone asks nobody a question, so it mails none (design §4.10, TD-1576)
            said = "asks nobody a question" if p.name == "fact-checker.md" else "mail it, then end the turn"
            assert said in text, p.name


def test_the_skill_asks_for_no_loop_on_ao_status():
    """TD-2742 (design §4.10 *Waiting on mail is ending the turn*): *Verify every send* once told a
    session to poll `ao status --json` without `--wait`, against the skill's own rule under *Mail*."""
    skill = (pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "skill.md").read_text()
    flat = " ".join(skill.split())
    assert "poll" not in flat.lower()
    assert "read `ao status --json` once on a later turn, never in a loop" in flat


def test_the_skill_gives_a_send_to_an_unreachable_record_the_exit_code_it_has(monkeypatch, capsys):
    """TD-2897 (design §4.4a): the home refuses an act on a record whose host's link is down, and `ao` exits 1 on
    a refusal. The skill said exit 3, which is the local host agent not answering: *run it again*."""

    def refused(method, **params):
        raise cli.AgentError("runs on laptop: unreachable since t — the lid closed; refused, not queued")

    monkeypatch.setattr(cli, "call_sync", refused)
    assert cli.main(["send", "ao-x-w@laptop", "hi"]) == 1
    assert "refused, not queued" in capsys.readouterr().err
    skill = (pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "skill.md").read_text()
    flat = " ".join(skill.split())
    assert "`unreachable` (its machine's link is down: refused, not queued, exit 1)" in flat
    assert not re.search(r"unreachable`[^.|]*exit 3", flat)


def test_the_grinder_preset_says_a_board_line_is_named_with_its_due_date():
    """TD-220 slice 5 (design §4.5 screen 6 *The board's horizon*): the Inbox draws a line not yet due
    only as far as the person's mode reaches, so a worker that names one says when it is due."""
    text = old_brief(pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/grinder.md")
    assert "*on the board, due <date>*" in text and "is dated today" in text


def test_the_grinder_preset_reads_the_inbox_before_a_claim_and_before_the_declaration():
    """TD-141 (design §4.9a): the briefs say it twice — before a claim and before the declaration —
    and the refusal is what holds when they are not read."""
    text = (pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/grinder.md").read_text()
    claim, declare = text.index("Read your inbox before claiming"), text.index("read your inbox once more")
    assert claim < declare < text.index('ao progress none --why "<what you searched')
    assert "refused while mail is unread" in text


def test_the_briefs_and_the_skill_say_to_report_an_outcome(tmp_path):
    """TD-079 step 3 (design §4.10 *Outcomes*): a command a session is never told to run is
    half-shipped. Every brief a session is started from — the package's role templates and this
    repo's own — and `ao --skill` say that an answered question owes an outcome and name the one
    command that settles it. The manager's says it chases its members' debts and never
    reports one for them; and all of them say that a `note` is not a way to ask."""
    root = pathlib.Path(__file__).parents[1]
    from shiftlead import repoconfig

    cfg = repoconfig.load(root)

    def started_from(rel: str) -> str:
        # this repo's own briefs are supplements (design §4.8, TD-114): what a session is started
        # from is the role's template with the repo's file in its slot, never the file alone
        if rel.startswith("docs/briefs/"):
            role = "manager" if "manager" in rel else "grinder"
            return repoconfig.resolve_role(cfg, role).brief_text(supplement=rel) or ""
        return (root / rel).read_text()

    workers = ["src/shiftlead/briefs/grinder.md", "src/shiftlead/briefs/hunter.md", "docs/briefs/builder.md"]
    for rel in [*workers, "src/shiftlead/skill.md"]:
        text = started_from(rel)
        assert "--outcome done|blocked|dropped" in text, rel
        assert "--for" in text and "--thread" in text, rel
        assert "tell me if you want less" in text, rel  # the kind, in the words the mistake was made in
    for rel in ("src/shiftlead/briefs/manager.md",):  # this repo runs no manager since the switch-over (TD-2531)
        text = started_from(rel)
        assert "owed:" in text, rel  # where a manager reads a member's debt
        assert "report an outcome for a" in text, rel  # and never in its place
        # the chase does not reach past the one rule §4.9a makes absolute (review of PR #295)
        assert "finished member is never sent to" in text or "finished worker is still never sent to" in text, rel
        assert "not ready to close" in text, rel  # what keeps a finished member's debt from vanishing
        assert "tell me if you want less" in text, rel  # the same kind rule as the workers', not a second one


SHAPE = (
    "A message to the person is read cold. Its first paragraph is the whole of what they need — what it is about, "
    "what was decided or is being asked, and what they must do — in one to three plain sentences. A blank line, "
    "then the reading, for the record. A reply with `--source` begins with its verdict."
)

SUBJECT = " With it a `--subject`: the entry's headline in a few words, apart from the first paragraph."
QUESTION = " Set `--about TD-NNN` when your claim is not what it is about. "
# TD-1848 (§4.10 *Text a person reads is checked at its writer*, TD-1845): the rules the writers refuse on, taught
# first, in the same words in every preset whose session writes to the person or files an entry
RULES = (
    "**Text the person reads is checked at its writer** (design §4.10 *Text a person reads is checked at its "
    "writer*): an `ask` or a `steer` to the person, a question passed up to them, a board `decide` or `act` line, and "
    "an entry's `**Ask:**`, `**Answers:**` and title catch the person up first, and their writers refuse what breaks "
    "the rules a check can read, so meet them before you send. The sentence (a message's first paragraph, a board "
    "line's bold head, an `**Ask:**`) is one plain sentence of at most 25 words with no code — no path, file name, "
    "call, option, commit or `snake_case` name — and a question ends in `?`. Every answer, and a `steer`'s "
    "`--default`, is `<label> — <consequence>` and says who acts in its consequence (*I'll…*, *you…*, *a "
    "session…*): *Pinned, run it again* is refused, *Pinned — a session runs it again* passes; the recommended answer "
    "comes first, marked `(default)`. The second paragraph on is the context, in plain words — what the named thing "
    "is for and why it matters, a coined term explained or left out, files and functions behind the link — and it "
    "need not name the larger work, which the Queue card's head already shows. An entry's title is its plain-words "
    "summary, with no code, no id and no internal label (*B4*, *slice*, *F123*), which belong in its body. A gate's "
    "answers are *Yes — a session lifts the gate and the entry can be picked | Not yet — nobody picks the entry until "
    "you say*, and the end-of-rounds item's *Go — the grinders build it | One more round — a session runs one more "
    "review round, then asks again | Hold: <note> — a session revises the design as your note says*."
)

# TD-1853 (§4.10 rule 6): what the person's Not clear does, in the same place, after the rules
NOT_CLEAR = (
    " **Not clear**, the person's answer on any of these but a look or a question rerouted to "
    "them, sends the item back to its writer to rewrite "
    "(design §4.10 *Text a person reads is checked at its writer*, rule 6): a question is closed and its asker noted "
    "to rewrite it and ask again; a board line or an entry is decided *Not clear*, a work order to rewrite it; and "
    "each press is counted in the feedback review."
)
PASSED_UP = (
    " A pass-up of yours the person marks Not clear is undone, open again in your inbox: rewrite your `--question` "
    "and pass it up again."
)


def test_the_presets_ask_for_the_shape_of_a_message_to_the_person():
    """TD-139 (design §4.10 *How a message to a person is written*): the rule lives with the writers,
    in the same words in every preset whose session writes to the person, and in the designer's."""
    root = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "briefs"
    for name in ("techlead.md", "manager.md", "grinder.md", "designer.md"):  # the designer a preset since TD-309
        assert SHAPE in old_brief(root / name), name
        # TD-566 (§4.10 *A subject on every entry*): a headline beside the first-paragraph rule
        assert SHAPE + SUBJECT in old_brief(root / name), name
        # TD-916: `--about`; TD-1848: the rules the writers check replace *its second, what each answer leads to*
        assert SHAPE + SUBJECT + QUESTION + RULES in old_brief(root / name), name
        assert "what each answer leads to" not in old_brief(root / name), name
    # since TD-310 the repo's designer brief is the template's `{repo}` supplement, so it says it no
    # longer: the rule is in the template around it, once (§4.8 *Role names*)
    designer = pathlib.Path(__file__).parents[1] / "docs" / "briefs" / "designer-ao-1.md"
    assert SHAPE not in old_brief(designer)


def test_every_brief_that_writes_to_the_person_teaches_the_rules_its_writers_check():
    """TD-1848 (§4.10 *Text a person reads is checked at its writer*): every preset whose session writes to the
    person or files an entry states the rules in the same words; a repo's supplement and the stage fragment are
    filled into a template that states them, so they say them no second time, and what they write conforms."""
    repo = pathlib.Path(__file__).parents[1]
    root = repo / "src" / "shiftlead" / "briefs"
    for name in (
        "techlead",
        "manager",
        "manager_on_call",
        "grinder",
        "designer",
        "auditor",
        "hunter",
        "sweeper",
        "fact-checker",
        "entry",
    ):
        text = old_brief(root / f"{name}.md")
        assert text.count(RULES) == 1, name
        assert text.count(RULES + NOT_CLEAR) == 1, name  # TD-1853: Not clear, in the same place
        assert (PASSED_UP in text) == (name == "techlead"), name  # the passer's road is the techlead's
    director = old_brief(repo / "docs/briefs/director.md")
    assert RULES + NOT_CLEAR in director  # a whole brief, no template
    for rel in (
        "docs/briefs/builder.md",
        "docs/briefs/designer-ao-1.md",
        "docs/briefs/reviewer.md",
        "docs/briefs/auditor.md",
        "src/shiftlead/briefs/grinder.stage.md",
    ):
        text = old_brief(repo / rel)
        assert RULES not in text and "what each answer leads to" not in text, rel
    primer = old_brief(repo / "docs/briefs/techlead-context.md")
    assert "*Text a person reads is checked at its writer*" in primer and "each answer leads to" not in primer
    skill = old_brief(repo / "src/shiftlead/skill.md")
    assert "- **Text the person reads is checked at its writer** (§4.10)" in skill
    assert "the person's **Not clear** on one sends it back to its writer to rewrite" in primer
    assert "back in the passer's inbox to rewrite its `--question` and pass up again" in primer
    assert "The person's **Not clear** on one sends it back to its writer to rewrite." in skill


REFS = (
    "**Naming work for the person** (design §4.10 *How work is named in text for the person*): where a text names "
    "work, an entry is `TD-n` (`<repo>#TD-n` across repos) and comes first, a pull request `#n` (`<repo>#n`; GitLab "
    "`!n`), never a message id — say what the message was; no text need open with an id, since the card's head "
    "names its entry."
)


def test_every_text_a_session_starts_from_says_how_to_name_work():
    """TD-2427 (design §4.10 *Where the rule is held*): `ao --skill`, every package brief with a person-text rule,
    and the templates that carry neither and whose sessions write for the person."""
    root = pathlib.Path(__file__).parents[1] / "src" / "shiftlead"
    ruled = [
        p
        for p in (root / "briefs").glob("*.md")
        if any(
            s in p.read_text(encoding="utf-8") for s in ("Text the person reads", "shape of a message to the person")
        )
    ]
    assert len(ruled) >= 10
    others = [root / "briefs" / f"{n}.md" for n in ("director", "stage", "job", "audit", "reviewer", "work")]
    for p in [root / "skill.md", *ruled, *others]:
        assert p.read_text(encoding="utf-8").count(REFS) == 1, p.name


def test_the_designer_preset_keeps_its_reads_small_and_names_a_waiting_design():
    """TD-837 (design §4.8 *A designer's context*, §6 rule 5): a design's reviews and large replies are
    what grow the designer's context, and a design waiting on someone else is a waiting claim."""
    text = (pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/designer.md").read_text(encoding="utf-8")
    assert "runs as a fresh subagent" in text and "never its transcript" in text
    assert "`ao repo --json`" in text and "read by the slice the step needs" in text
    assert "is a waiting claim" in text and "reads its carried claims first" in text
    assert "only waiting claims, with nothing to pick, declares `ao progress none`" in text


@pytest.mark.unit
def test_the_shape_warning_counts_the_first_paragraph():
    """design §4.10: past `FIRST_PARA_WORDS` in the first paragraph, or no blank line and past the
    Inbox's `FOLD_CHARS`, `ao msg` says what the person reads; a shaped message says nothing."""
    ninety = " ".join(["word"] * 90)
    assert cli.shape_warning(ninety + "\n\nthe reading").startswith("the person reads the first paragraph: 90 words")
    assert cli.shape_warning("merged #517 — one gap left\n\n" + ninety) is None  # shaped: a long reading is fine
    assert cli.shape_warning("merge #517?") is None
    unbroken = ("a sentence of eight words said at length. " * 10).strip()  # 80 words, over 300 characters
    assert "80 words" in (cli.shape_warning(unbroken) or "")
    assert cli.shape_warning("x" * 250) is None  # one long word under the backstop: nothing to fold
    # the blank line is the Inbox row's own: `\r\n` counts, and one inside a code block does not
    assert cli.shape_warning("merged #9\r\n\r\n" + ninety) is None
    fenced = "```\na\n\nb\n```\n" + unbroken
    assert "words" in (cli.shape_warning(fenced) or "")


def test_msg_to_the_person_warns_on_an_unshaped_message_and_sends_it(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-139 (design §4.10 *The home warns, never refuses*): `ao msg person` with a 90-word first
    paragraph prints the warning and the mail arrives; a shaped one prints nothing; a message to a
    session is not checked."""
    sid = call_sync("create", name="shaper", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])["id"]
    (tmp_path / "o").mkdir()
    other = call_sync("create", name="other", dir=str(tmp_path / "o"), adapter="agentshell", argv=["bash", "--norc"])[
        "id"
    ]
    call_sync("set_controllers", id=other, add=[sid])
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    long = " ".join(["word"] * 90)
    assert cli.main(["msg", "person", long, "--kind", "note"]) == 0
    got = capsys.readouterr()
    assert "note → person" in got.out and "the person reads the first paragraph: 90 words" in got.err
    assert cli.main(["msg", "person", "merged #9 — nothing to do\n\n" + long, "--kind", "note"]) == 0
    assert "the person reads" not in capsys.readouterr().err
    assert cli.main(["msg", other, long]) == 0
    assert "the person reads" not in capsys.readouterr().err
    # TD-1846 (§4.10 *Text a person reads is checked at its writer*): a steer or an ask to the person is the
    # home's to check, so `ao msg` prints no shape line of its own for it (this child runs the check off)
    assert cli.main(["msg", "person", "Merge it. Then tag it.", "--kind", "steer", "--default", "merge"]) == 0
    got = capsys.readouterr()
    assert "steer → person" in got.out and "the person reads" not in got.err
    # another text than the open steer's, which is on no `about` (§4.10 *One open copy of a question*)
    assert cli.main(["msg", "person", "Merge it. Then ship it.", "--kind", "ask"]) == 0
    assert "the person reads" not in capsys.readouterr().err
    assert cli.main(["msg", "person", "Merged it. Then tagged it.", "--kind", "note"]) == 0  # a note: TD-127's rule
    assert "the person reads" not in capsys.readouterr().err
    for x in (sid, other):
        call_sync("kill", id=x)


@pytest.mark.unit
def test_message_ids_are_read_outside_code():
    """TD-2427 (design §4.10 *Where the rule is held*): an id outside fenced blocks and code spans, each once."""
    a, b = "m-0123456789ab", "m-ba9876543210"
    assert mail.message_ids(f"the ask {a} (and {b}), again {a}.") == [a, b]
    assert mail.message_ids(f"see `{a}` and ``{b}``") == []
    assert mail.message_ids(f"```\n{a}\n```\nnothing") == []
    assert mail.message_ids(f"```\r\ncode\r\n```\r\n{a}") == [a]
    assert mail.message_ids(f"before\n```\n{a}") == []  # an unclosed fence runs to the end, as `render` reads it
    for not_one in ("m-0123456789abc", "from-0123456789ab", "x_m-0123456789ab", "m-0123", "m-XYZ456789abc"):
        assert mail.message_ids(not_one) == [], not_one


def test_msg_to_the_person_warns_on_a_message_id_and_sends_it(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-2427 (design §4.10 *How work is named in text for the person*): a send that lands with the person says
    each message id in its text, subject, answers or default, and sends; mail to a session is not checked."""
    one, two = "m-0123456789ab", "m-ba9876543210"
    line = "the person cannot open {}: say what the message was".format
    ids = []
    for name in ("id-sender", "id-peer"):
        (tmp_path / name).mkdir()
        ids.append(call_sync("create", name=name, dir=str(tmp_path / name), adapter="agentshell", team="id-t")["id"])
    sid, peer = ids
    mine = call_sync("msg", to=[sid], text="how did it go?", kind="ask")["entry"]["id"]  # the person's own
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)

    def said(*argv):
        assert cli.main(["msg", *argv]) == 0, capsys.readouterr().err
        got = capsys.readouterr()
        assert "→ " in got.out  # it went
        return [x for x in got.err.splitlines() if "cannot open" in x]

    assert said("person", f"the ask {one} is answered, and {two}") == [line(one), line(two)]
    assert said("person", "the ask is answered", "--subject", f"on {one}") == [line(one)]
    assert said("--reply-to", mine, f"done, as {one} said") == [line(one)]  # no addressee: it lands with them
    assert said("person", "Merge the fix?", "--kind", "ask", "--answer", f"Yes — I merge {one}") == [line(one)]
    assert said("person", "Ship the fix.", "--kind", "steer", "--default", f"Ship — I ship {two}") == [line(two)]
    assert said("person", f"see `{one}`\n\n```\n{two}\n```") == []
    assert said(peer, f"about {one}") == []
    for x in ids:
        call_sync("kill", id=x)


def test_a_pass_up_that_reaches_the_person_warns_on_a_message_id(capsys, monkeypatch):
    """TD-2427: `--pass-up`'s question, recommendation and answers are read when the pass names the person as where
    it went, and not when it went to the director."""
    where = {"id": "person"}
    monkeypatch.setattr(
        cli, "call_sync", lambda method, **kw: {**where, "msg": "m-1", "recommend": {"text": "keep it"}}
    )
    up = ["msg", "--pass-up", "m-1", "--recommend", "Keep m-000000000001", "--question", "Keep m-000000000002?"]
    up += ["--answer", "Drop m-000000000003"]
    assert cli.main(up) == 0
    err = capsys.readouterr().err.splitlines()
    assert [x.split()[4] for x in err] == ["m-000000000002:", "m-000000000001:", "m-000000000003:"]
    where["id"] = "ao-director"
    assert cli.main(up) == 0
    assert "cannot open" not in capsys.readouterr().err


def test_the_manager_brief_leaves_the_seat_the_wanted_restart_and_the_nudge_to_the_tick():
    """TD-103 slice (5), design §6 *Keeping a team running* rules 2–4: the tick fills and closes
    the techlead seat, carries out a wanted restart and sends the idle nudge, so the preset does
    none of them by hand (each would race the tick); it reads the marks the tick leaves."""
    text = old_brief(pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/manager.md")
    assert "ao new --keep-mail" not in text and "ao new --supervised" not in text
    assert "**The host agent keeps the seat**" in text and "`seat_due`" in text and "why: fill" in text
    assert "restart_blocked" in text and "**the host agent sends it one fixed line**" in text
    assert "ao wait --timeout 3540" in text and "run_in_background: true" in text
    assert "**The exception is a member on another host**" in text  # the tick nudges no node's pane yet


def test_the_manager_brief_announces_a_wind_down_as_a_note_and_boards_only_what_waits_on_the_person():
    """TD-125, design §4.9a *A wind-down is announced*: the report is an FYI `note` to the person
    inbox, two lines — what the run merged, and each member's search — and the board carries only
    what waits on the person. The 23:47Z line was two hundred counted words whose one act was a PR
    waiting on its reader, which is never on the board and never in the note."""
    text = old_brief(pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/manager.md")
    assert "ran out of work at <t>. Merged this run: #a, #b (or: nothing)." in text
    assert "<member>: <what it looked for and did not find, from the `why` on its record>; <member>: …" in text
    assert "a `note`, two lines, nothing else in it" in text
    assert "a question you passed up that nobody answered" in text
    assert "a member you left open with uncommitted or unpushed work" in text
    assert "a start or a close the host agent refused" in text
    assert "A PR held for its reader is never on the board and never in the note" in text
    assert "for each member what it looked for" not in text  # the old board line is gone


def test_the_manager_brief_reads_the_records_each_round_and_takes_finished_from_the_home():
    """TD-241 slice 4, design §6 rule 9 and §4.9a *A team's finished is the home's reading*: a
    manager's round reads its members' states from the records and carries none over (manager-dc-1
    held a grinder *interactive under Paul* for two days), the team's finished is `finished` on
    `ao team status --json`, and the tick's line means the members are closed and the last acts are due."""
    root = pathlib.Path(__file__).parents[1]
    halves = (
        "[shiftlead] your team is finished: every member has declared. Make your last acts — ",
        "`ao progress none`, the note to the person — then `ao close` yourself",
    )
    tick = (root / "src/sessionorc/agent_tick.py").read_text()
    assert all(f'"{h}"' in tick for h in halves)  # the line as the tick types it
    text = (root / "src/shiftlead/briefs/manager.md").read_text()
    assert "`ao team status <your team> --json` (or `ao status --json`)" in text
    assert "every round, and never carried from an earlier round" in text
    assert "its record says `unattended: false` **now**" in text
    assert "**Whether the team has finished is the home's reading, not your memory**" in text
    assert "as `finished` on the reply" in text and "holds when its `why` is empty" in text
    # the manager is `working` while it reads, so `finished.why` names it in every round of its own
    assert "**Your own clause is expected**" in text and "when `why` names no session but you" in text
    assert "**Your round may still end the team first**" in text
    assert "read `ao team status <your team> --json` once for any member still live" in text
    assert "".join(halves) in text  # the brief quotes it word for word
    assert "skip step (1), do steps (2) to (4) at once" in text and "*manager did not close*" in text


def test_the_manager_brief_names_none_of_the_four_jobs_the_tick_took():
    """TD-258 slice 6, design §6 *What is left is judgement* and rules 10–12: the cadence check, the
    merged-held-PR check, the relay of a convention change and the chase of an owed outcome are the
    tick's, so the preset tells a manager to do none of them and to read the marks the policies leave instead. This
    repo's own manager supplement is archived since the switch-over (TD-2531)."""
    root = pathlib.Path(__file__).parents[1]
    text = (root / "src/shiftlead/briefs/manager.md").read_text()
    for gone in (
        "check_cadence.py",
        "cadence-changes.md` on",
        "relayed.json",
        "cadence_changes.py",
        "Chase it while",
        "Put those ids on",
    ):
        assert gone not in text, gone
    assert "one `ao send --wait` naming the PR" not in text
    assert "`held_missed`" in text  # the template says it (TD-114)
    # rule 4 types into no node's pane, so the one line a manager still sends is to a member on another host
    assert "except to a member on another host" in text and "for the debt alone" in text
    assert "`checks` in `--json`" in text and "`held_missed` on the member's record" in text
    assert "**The reminder is the host agent's**" in text and "as a `system` note" in text
    assert "say *recorded*, never *verified*" in text  # rule 10: the review row is self-attested
    steps = [ln[:2] for ln in text.splitlines() if ln[:1].isdigit() and ln[1:3] == ". "]
    assert steps == ["1.", "2.", "3.", "4.", "5."]  # the relay step went, the round's end is step 5


def test_the_manager_brief_leaves_the_crash_restart_to_the_tick():
    """TD-113 (0), design §6 *Keeping a team running* rule 1: a supervised member that exits with no
    declaration is restarted by the host agent's tick, so the preset must not send its manager down
    a hand `ao new` for it (which would race the tick and ship `{lane}` unfilled); a member past
    `restart_ceiling` reaches the person's Inbox by itself (TD-118 cut the board line)."""
    text = (pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/manager.md").read_text()
    assert "**the host agent restarts it**" in text and "restart_ceiling" in text
    assert "restart it once with `ao new`" not in text


def test_the_manager_brief_leaves_a_standing_directors_prompts_to_it():
    """TD-3008, design §4.9b *The director seat*: where the org's director seat stands, an unattended member's
    permission is the director's and the manager allows and denies nothing on it (TD-2741); a director stands where
    the home can fill it, as `_is_director` in the tick reads it, and one that does not leaves the prompt to the
    manager's triage. Without these sentences the brief tells a manager to answer what a director is judging."""
    root = pathlib.Path(__file__).parents[1]
    text = (root / "src/shiftlead/briefs/manager.md").read_text()
    assert "**Where the org has a director seat that stands** (§4.9b *The director seat*)" in text
    assert "an unattended member's permission is the director's, not yours" in text
    assert "leave it, allow and deny nothing on it, since the home fills the director for it" in text
    stands = (
        "A director stands only where the home can fill it: its record (the session `director` in `ao status --json`)"
        " is unattended and supervised, and carries no `superseded_by`, `suspended`, `sit_out` or `restart_ceiling`,"
        " nor a paused profile where you can tell."
    )
    assert stands in text
    assert "A director record that fails any of these is no director" in text
    assert "you triage the member's permission as above" in text
    # the brief's list is the tick's: each field it names is one `_is_director` reads; the fill ceiling and a
    # paused profile are what `unfillable` records (TD-1443)
    tick = (root / "src/sessionorc/agent_tick.py").read_text()
    body = tick[tick.index("    def _is_director(") : tick.index("    def _prompt_causes(")]
    for read in (
        "r.supervised",
        "r.unattended",
        "not r.superseded_by",
        "not r.suspended",
        "r.sit_out",
        "r.id not in self.unfillable",
    ):
        assert read in body, read
    assert "fill ceiling, a paused" in body and "profile" in body
    # and the manager's cause yields to it for an unattended member's prompt alone (§6 rule 3)
    assert "met = self._permission_pending(r) and not (director and r.unattended)" in tick


def test_msg_takes_its_options_anywhere_among_the_addressees_and_the_text(monkeypatch, capsys):
    """TD-1001 (design §4.7 *Mail*): `ao msg x --kind note "t"` once failed as *unrecognized
    arguments*, the error scrolling off above the echoed text, so the send read as sent. An option
    before, among or after the words gives the same send; each `--answer` is sent once; the global
    `--json` and `msg`'s own are both kept; an unknown option, and a leftover on another subcommand,
    are still refused with argparse's usage line."""
    sent = []

    def fake(method, **params):
        if method == "msg":
            sent.append(params)
        return {"entry": {"id": "m-1", "kind": params.get("kind")}, "delivered": ["ao-x"]}

    monkeypatch.setattr(cli, "call_sync", fake)
    for argv in (
        ["msg", "ao-x", "--kind", "note", "t"],
        ["msg", "--kind", "note", "ao-x", "t"],
        ["msg", "ao-x", "t", "--kind", "note"],
    ):
        assert cli.main(argv) == 0
    assert sent[0] == sent[1] == sent[2] and (sent[0]["to"], sent[0]["text"]) == (["ao-x"], "t")
    capsys.readouterr()
    assert cli.main(["msg", "ao-x", "--answer", "a", "t", "--answer", "b", "--kind", "ask"]) == 0
    assert sent[-1]["answers"] == ["a", "b"] and sent[-1]["text"] == "t"
    capsys.readouterr()
    for argv in (["--json", "msg", "ao-x", "--about", "TD-1", "t"], ["msg", "ao-x", "--about", "TD-1", "t", "--json"]):
        assert cli.main(argv) == 0
        assert json.loads(capsys.readouterr().out)["entry"]["id"] == "m-1"
        assert sent[-1]["about"] == "TD-1" and sent[-1]["text"] == "t"
    up = cli._parse(["msg", "ao-x", "--pass-up", "m-9", "--recommend", "go"])
    assert (up.words, up.pass_up, up.recommend, up.fn) == (["ao-x"], "m-9", "go", cli.cmd_msg)
    with pytest.raises(SystemExit):
        cli.main(["msg", "ao-x", "--bogus", "t"])
    err = capsys.readouterr().err
    assert "usage: ao msg" in err and "unrecognized arguments: --bogus" in err
    with pytest.raises(SystemExit):
        cli.main(["status", "extra"])
    err = capsys.readouterr().err
    assert "usage: ao" in err and "unrecognized arguments: extra" in err


def test_msg_and_inbox(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-052 step 2 (design §4.10 "Surface"): `ao msg` prints what landed and refusals as the host
    agent words them; `ao inbox` opens with the fixed header, names who sent the last keystrokes,
    marks each entry controller / person / other, honours `--unread` and `--json`; with no session
    it reads the person inbox."""

    def mk(name: str, **kw) -> str:
        (tmp_path / name).mkdir()  # one directory each: the anchor rule (§9 invariant 2)
        d = str(tmp_path / name)
        return call_sync("create", name=name, dir=d, adapter="agentshell", argv=["bash", "--norc"], **kw)["id"]

    # the peer unattended: two of the person's own interactive sessions may mail each other (TD-1069)
    lead, worker, peer = mk("lead"), mk("worker"), mk("peer", unattended=True)
    call_sync("set_controllers", id=worker, add=[lead])
    call_sync("send", id=worker, text="echo typed by a person")
    call_sync("msg", to=worker, text="from the person")
    monkeypatch.setenv("SHIFTLEAD_SESSION", lead)
    assert cli.main(["msg", worker, "rebase first", "--kind", "ask", "--about", "TD-001"]) == 0
    out = capsys.readouterr().out
    assert f"ask → {worker}" in out and "bound" in out
    # a session the person started reaches an unattended one, which reads it `[person-session]` (TD-1116)
    assert cli.main(["msg", peer, "hold the dir"]) == 0
    capsys.readouterr()
    monkeypatch.setenv("SHIFTLEAD_SESSION", peer)
    assert cli.main(["inbox"]) == 0
    assert f"[person-session] {lead}" in capsys.readouterr().out
    # a refusal prints as the RPC words it, naming its rule: nothing goes back but a reply
    assert cli.main(["msg", lead, "hi"]) == 1
    assert "design §4.10" in capsys.readouterr().err
    assert cli.main(["--json", "msg", "person", "a question for Paul", "--kind", "ask"]) == 0
    to_person = json.loads(capsys.readouterr().out)
    assert to_person["delivered"] == ["person"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", worker)
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(cli.INBOX_HEADER)
    assert "from person" in out.splitlines()[1]  # the last send into this pane was the person's
    assert "[person] person" in out and f"[controller] {lead}" in out and "rebase first" in out
    assert "open, 23h left" in out and "about TD-001" in out  # the bound, as the time left (TD-069 step 0)
    # the read above marked both: `--unread` now shows nothing, and `--json` is the RPC result
    assert cli.main(["inbox", "--unread"]) == 0
    assert "0 shown, 0 unread" in capsys.readouterr().out
    assert cli.main(["--json", "inbox"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["id"] == worker and [e["from_role"] for e in got["entries"]] == ["person", "controller"]
    ask_id = got["entries"][1]["id"]
    assert cli.main(["msg", "--reply-to", ask_id, "rebased"]) == 0
    assert f"reply → {lead}" in (out := capsys.readouterr().out) and f"closed {ask_id}" in out
    # a person at a terminal reads the person inbox, and replies from it to the sender
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(cli.INBOX_HEADER) and "person inbox:" in out and f"[other] {peer}" in out
    assert cli.main(["msg", "--reply-to", to_person["entry"]["id"], "yes"]) == 0
    assert f"reply → {peer}" in capsys.readouterr().out
    for sid in (lead, worker, peer):
        call_sync("kill", id=sid)


def test_reply_sends_what_msg_reply_to_sends_and_takes_exactly_two_words(monkeypatch, capsys):
    """TD-1576 (design §4.7): `ao reply <id> '<text>'` is `ao msg --reply-to <id> "<text>"` with no option
    word — the same `msg` envelope, every field — `--json` taken as on any command, a text led by `-` after
    `--`, and a third word refused with the usage line and nothing sent."""
    sent = []

    def fake(method, **params):
        if method == "msg":
            sent.append(params)
        return {"entry": {"id": "m-2", "kind": params.get("kind")}, "delivered": ["ao-x"]}

    monkeypatch.setattr(cli, "call_sync", fake)
    assert cli.main(["msg", "--reply-to", "m-1", "SHIP, no findings"]) == 0
    assert cli.main(["reply", "m-1", "SHIP, no findings"]) == 0
    assert len(sent) == 2 and sent[0] == sent[1]
    assert (sent[1]["reply_to"], sent[1]["text"], sent[1]["kind"], sent[1]["to"]) == (
        "m-1",
        "SHIP, no findings",
        "reply",
        None,
    )
    assert "reply → ao-x" in capsys.readouterr().out
    assert cli.main(["--json", "reply", "m-1", "t"]) == 0
    assert json.loads(capsys.readouterr().out)["entry"]["id"] == "m-2"
    assert cli.main(["reply", "m-1", "--", "-not an option"]) == 0
    assert sent[-1]["text"] == "-not an option"
    n = len(sent)
    with pytest.raises(SystemExit) as e:
        cli.main(["reply", "m-1", "two", "words"])
    assert e.value.code == 2 and "unrecognized arguments: words" in capsys.readouterr().err
    assert len(sent) == n, "nothing sent"
    assert cli._parse(["reply", "m-1", "t"]).fn is cli.cmd_reply


def test_reply_meets_the_refusals_msg_reply_to_meets(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-1576 (design §4.7): `ao reply` reads nothing first — a reply to a `--pr` ask prints the home's
    `--verdict` refusal, and one to an entry not in the caller's inbox is refused as `--reply-to`'s is."""
    for n in ("w", "tl"):
        (tmp_path / n).mkdir()  # one directory each: the anchor rule (§9 invariant 2)
    w = call_sync("create", name="w", dir=str(tmp_path / "w"), adapter="agentshell", argv=["bash", "--norc"], team="t")
    w = w["id"]
    tl = call_sync(
        "create", name="tl", dir=str(tmp_path / "tl"), adapter="agentshell", argv=["bash", "--norc"], team="t"
    )
    tl = tl["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", w)
    assert cli.main(["--json", "msg", "--kind", "ask", "--pr", "12", tl, "#12 is green"]) == 0
    asked = json.loads(capsys.readouterr().out)["entry"]["id"]
    assert cli.main(["--json", "msg", "--kind", "ask", tl, "which test?"]) == 0
    plain = json.loads(capsys.readouterr().out)["entry"]["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", tl)
    assert cli.main(["reply", asked, "merged #12"]) == 1
    assert "--verdict" in capsys.readouterr().err
    assert cli.main(["msg", "--reply-to", "m-nope", "x"]) == 1
    refused = capsys.readouterr().err
    assert cli.main(["reply", "m-nope", "x"]) == 1
    assert capsys.readouterr().err == refused
    assert cli.main(["--json", "reply", plain, "the flake one"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["entry"]["kind"] == "reply" and got["delivered"] == [w] and got["closed"] == plain
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    for sid in (w, tl):
        call_sync("kill", id=sid)


@pytest.mark.parametrize(
    ("file_text", "env_model", "want"),
    [
        ("gemini/gemini-3.5-flash-lite\n", "gemini/flash", "gemini/gemini-3.5-flash-lite"),
        (None, "gemini/flash", "gemini/flash"),
        ("", "gemini/flash", "gemini/flash"),
        (None, None, None),
    ],
)
def test_inbox_text_prints_the_sessions_own_model_under_its_count(
    monkeypatch, capsys, tmp_path, file_text, env_model, want
):
    """TD-1889 (design §4.7, §4.3 *The untrusted-flags guard*): a session's `ao inbox` text prints *your model:
    <adapter>/<model>* under its count line — the first line of the file `AGENT_MODEL_FILE` names, else
    `AGENT_MODEL` — so a Gemini seat's reply names its model with no command of its own; no line where neither
    is set, none in the person's read, and `--json` is unchanged."""
    model_file = tmp_path / "shiftlead-agent-model"
    if file_text is not None:
        model_file.write_text(file_text)
    monkeypatch.setenv("AGENT_MODEL_FILE", str(model_file))
    if env_model:
        monkeypatch.setenv("AGENT_MODEL", env_model)
    got = {"id": "ao-seat", "entries": [], "unread": 0}
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: got)
    assert cli.main(["inbox"]) == 0
    lines = capsys.readouterr().out.splitlines()
    at = lines.index("ao-seat: 0 shown, 0 unread")
    if want:
        assert lines[at + 1] == f"your model: {want}"
    else:
        assert not any(x.startswith("your model:") for x in lines)
    assert cli.main(["--json", "inbox"]) == 0
    assert "your model" not in capsys.readouterr().out
    got["id"] = "person"
    assert cli.main(["inbox"]) == 0
    assert "your model" not in capsys.readouterr().out


def test_inbox_text_says_an_ask_carries_an_entry_first_under_its_head(monkeypatch, capsys):
    """TD-1576 (design §4.7): an `ask` whose `entry` is not null, open or closed, prints *carries entry: …*
    as the first indented line under its head, before the text; a note with an entry, and `--json`, do not."""
    base = {"from_role": "other", "from": "ao-w", "at": "2026-11-11T00:00:00Z", "kind": "ask"}
    entries = [
        {**base, "id": "m-1", "text": "file this", "entry": {"title": "x"}},
        {**base, "id": "m-2", "text": "closed one", "entry": {"title": "y"}, "closed_reason": "answered"},
        {**base, "id": "m-3", "text": "plain ask", "entry": None},
        {**base, "id": "m-4", "kind": "note", "text": "a note", "entry": {"title": "z"}},
    ]
    got = {"id": "ao-seat", "entries": entries, "unread": 0}
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: got)
    assert cli.main(["inbox"]) == 0
    lines = capsys.readouterr().out.splitlines()
    for mid, text in (("m-1", "file this"), ("m-2", "closed one")):
        at = next(i for i, x in enumerate(lines) if f" · {mid} · " in x)
        assert lines[at + 1] == f"  {cli.CARRIES_ENTRY}" and lines[at + 2] == f"  {text}", mid
    assert sum(cli.CARRIES_ENTRY in x for x in lines) == 2
    assert cli.main(["--json", "inbox"]) == 0
    assert "carries entry" not in capsys.readouterr().out


def test_msg_subject_and_the_inbox_head_line_that_shows_it(subprocess_agent, tmp_path, capsys, monkeypatch):
    """Design §4.10 *A subject on every entry*, §4.7 (TD-566): `ao msg --subject` rides the envelope;
    a message to the person with none sends, and stderr says which first sentence stands as one;
    `ao inbox` prints the subject on the head line after the kind, and so do `--sent` and `--thread`
    (TD-569)."""
    w = call_sync("create", name="w", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", w)
    assert cli.main(["--json", "msg", "--subject", "PR #9 waits", "person", "The body.\n\nThe reading."]) == 0
    got = capsys.readouterr()
    assert got.err == ""
    sent = json.loads(got.out)["entry"]["id"]
    assert cli.main(["msg", "--kind", "ask", "person", "Merge #9 now? It is green.\n\nThe reading."]) == 0
    assert 'no --subject: "Merge #9 now?" stands as one' in capsys.readouterr().err
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert f"{w} · " in out and ' · note · "PR #9 waits" · ' in out and ' · ask · "Merge #9 now?" · ' in out
    assert cli.main(["inbox", "--thread", sent]) == 0
    assert f'{w} → person · {sent} · note · "PR #9 waits" · ' in capsys.readouterr().out
    monkeypatch.setenv("SHIFTLEAD_SESSION", w)
    assert cli.main(["inbox", "--sent"]) == 0
    assert f'→ person · {sent} · note · "PR #9 waits" · ' in capsys.readouterr().out
    call_sync("kill", id=w)


def test_inbox_thread_prints_one_thread_whole_for_the_person(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-136 slice 1 (design §4.7): `ao inbox --thread <id>` prints the thread oldest first, the
    person's own reply in it and the named entry marked; `--json` is the RPC result; a session is
    refused in the host agent's words — an unattended one, since an own end may read it (§4.8, TD-1066);
    `--unread` does not combine with it."""
    worker = call_sync(
        "create",
        name="w",
        dir=str(tmp_path),
        adapter="agentshell",
        role="worker",
        argv=["bash", "--norc"],
        unattended=True,
    )["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", worker)
    assert cli.main(["--json", "msg", "person", "rebase or merge?", "--kind", "ask"]) == 0
    asked = json.loads(capsys.readouterr().out)["entry"]["id"]
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["msg", "--reply-to", asked, "merge it"]) == 0
    capsys.readouterr()
    assert cli.main(["inbox", "--thread", asked]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"thread of {asked}: 2 entries, oldest first")
    assert out.index("rebase or merge?") < out.index("merge it") and "← this one" in out
    assert cli.main(["--json", "inbox", "--thread", asked]) == 0
    assert [e["from"] for e in json.loads(capsys.readouterr().out)["entries"]] == [worker, "person"]
    assert cli.main(["inbox", "--thread", asked, "--unread"]) == 2
    monkeypatch.setenv("SHIFTLEAD_SESSION", worker)
    assert cli.main(["inbox", "--thread", asked]) == 1
    assert "cannot read a thread" in capsys.readouterr().err
    (tmp_path / "own").mkdir()  # one directory each: the anchor rule (§9 invariant 2)
    own = call_sync("create", name="o", dir=str(tmp_path / "own"), adapter="agentshell", argv=["bash", "--norc"])
    monkeypatch.setenv("SHIFTLEAD_SESSION", own["id"])  # the person's own end reads it (§4.8, TD-1066)
    assert cli.main(["--json", "inbox", "--thread", asked]) == 0
    assert [e["from"] for e in json.loads(capsys.readouterr().out)["entries"]] == [worker, "person"]
    call_sync("kill", id=worker)
    call_sync("kill", id=own["id"])


def test_msg_verdict_rides_a_readers_reply_to_a_prs_ask(subprocess_agent, tmp_path, capsys, monkeypatch):
    """§4.9c (TD-315 slice 1): `ao msg --reply-to <id> --verdict merged` carries the word; the home
    refuses the reply without it, and argparse a word that is none of the three."""
    for n in ("w", "tl"):
        (tmp_path / n).mkdir()  # one directory each: the anchor rule (§9 invariant 2)
    w = call_sync("create", name="w", dir=str(tmp_path / "w"), adapter="agentshell", argv=["bash", "--norc"], team="t")
    w = w["id"]
    tl = call_sync(
        "create", name="tl", dir=str(tmp_path / "tl"), adapter="agentshell", argv=["bash", "--norc"], team="t"
    )
    tl = tl["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", w)
    assert cli.main(["--json", "msg", "--kind", "ask", "--pr", "12", tl, "#12 is green"]) == 0
    asked = json.loads(capsys.readouterr().out)["entry"]["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", tl)
    assert cli.main(["msg", "--reply-to", asked, "merged #12"]) == 1
    assert "--verdict" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["msg", "--reply-to", asked, "--verdict", "lgtm", "merged #12"])
    capsys.readouterr()
    assert cli.main(["--json", "msg", "--reply-to", asked, "--verdict", "merged", "merged #12"]) == 0
    assert json.loads(capsys.readouterr().out)["entry"]["verdict"] == "merged"
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    for sid in (w, tl):
        call_sync("kill", id=sid)


def test_msg_steer_and_the_inbox_line_that_shows_it(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-069 step 0 (design §4.10 *What a person is asked*): `ao msg --kind steer --default` sends
    the line the session will go with; `ao msg person --kind ask --bound` is refused and the
    refusal names `steer`; `ao inbox` prints a steer's default and how long is left, `[system]`
    beside a note from the home, and `lapsed` once the bound has passed."""
    sid = call_sync("create", name="steerer", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"])["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    assert cli.main(["msg", "person", "which branch?", "--kind", "steer", "--default", "off main"]) == 0
    out = capsys.readouterr().out
    assert "steer → person" in out and "bound" in out and "unless told otherwise: off main" in out
    # a steer with no default, and an ask to the person with a bound, are both refused
    assert cli.main(["msg", "person", "which?", "--kind", "steer"]) == 1
    assert "a steer says what it will do" in capsys.readouterr().err
    assert cli.main(["msg", "person", "merge?", "--kind", "ask", "--bound", "60"]) == 1
    err = capsys.readouterr().err
    assert "never expires" in err and "steer" in err
    # …and the unbounded ask says so where it is read
    assert cli.main(["msg", "person", "merge?", "--kind", "ask"]) == 0
    capsys.readouterr()
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert "steer" in out and "default: off main" in out and "left" in out
    assert "open, no bound — it never expires" in out
    call_sync("kill", id=sid)


def test_msg_answer_and_pick_and_the_inbox_lines_that_show_them(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-070 step 1 (design §4.10 *Suggested answers*): `ao msg --answer` offers the likely
    answers on a question and is refused on a `note`; `ao inbox` prints an open entry's answers
    **numbered from 1**, marks the one that is a `steer`'s default word for word, and says which
    one a reply picked; `ao msg --reply-to <id> --pick <n>` takes that same number, sends that
    answer's own text, and says clearly what is not one."""
    sid = call_sync("create", name="asker", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    ask_argv = ["--json", "msg", "person", "merge PR 9?", "--kind", "ask"]
    assert cli.main([*ask_argv, "--answer", "merge it", "--answer", "hold it"]) == 0
    ask = json.loads(capsys.readouterr().out)["entry"]
    # a form is printed to be filled, never picked (§4.10, TD-1698)
    form_argv = ["msg", "person", "end the rounds?", "--kind", "ask", "--answer", "Go", "--answer", "Hold: <note>"]
    assert cli.main(form_argv) == 0
    capsys.readouterr()
    assert ask["answers"] == ["merge it", "hold it"]
    steer_argv = ["--json", "msg", "person", "which branch?", "--kind", "steer", "--default", "off main"]
    assert cli.main([*steer_argv, "--answer", "off main", "--answer", "off develop"]) == 0
    steer = json.loads(capsys.readouterr().out)["entry"]
    # only a question carries them: the refusal is the host agent's own words
    assert cli.main(["msg", "person", "fyi", "--answer", "sure"]) == 1
    assert "only a question carries answers" in capsys.readouterr().err
    # the person reads them numbered from 1, with the steer's default marked and nothing else
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert "  1. merge it" in out and "  2. hold it" in out
    assert "  1. off main — default" in out and "  2. off develop" in out
    assert "hold it — default" not in out
    assert "  2. Hold…: fill it, do not pick it" in out and "Hold: <note>" not in out
    # --pick sends the answer itself, by the number printed above, and closes the question
    assert cli.main(["--json", "msg", "--reply-to", ask["id"], "--pick", "2"]) == 0
    sent = json.loads(capsys.readouterr().out)
    assert sent["entry"]["text"] == "hold it" and sent["entry"]["answer"] == 1 and sent["closed"] == ask["id"]
    # …and each way of getting it wrong is a clear error, exit 2, before anything is sent
    for argv, said in (
        (["msg", "--pick", "1"], "--reply-to"),
        (["msg", "--reply-to", "m-nope", "--pick", "1"], "holds no entry"),
        (["msg", "--reply-to", steer["id"], "--pick", "9"], "offers 2, numbered 1-2"),
        (["msg", "--reply-to", steer["id"], "--pick", "0"], "offers 2, numbered 1-2"),
    ):
        assert cli.main(argv) == 2, argv
        assert said in capsys.readouterr().err, argv
    # words with a pick follow the answer after a blank line, the index kept (TD-070)
    assert cli.main(["--json", "msg", "--reply-to", steer["id"], "--pick", "2", "rebase it first"]) == 0
    sent = json.loads(capsys.readouterr().out)
    assert sent["entry"]["text"] == "off develop\n\nrebase it first" and sent["entry"]["answer"] == 1
    # a closed question keeps its answers on the record but is no longer offered them to press
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert "  1. merge it" not in out
    # …and says which was pressed in that answer's words, never the question's (TD-296 #14)
    assert 'answered 2: "hold it"' in out and 'answered 2: "merge PR 9?"' not in out
    assert 'answered 2: "off develop"' in out
    # the sender reads which answer it was, so it branches on the number and not on the text
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert 'answered 2: "hold it"' in out
    # a reply that picked one and said more reads as the answer alone, from the reply itself (TD-415)
    assert 'answered 2: "off develop"' in out and 'answered 2: "off develop\n' not in out
    # words that are blank send the answer alone; an addressee word in front changes nothing (TD-415)
    # the home strips a reply's text, so what the CLI itself sends is read on its way out
    said, real = [], cli.call_sync
    monkeypatch.setattr(
        cli, "call_sync", lambda m, **kw: (said.append(kw.get("text")) if m == "msg" else None) or real(m, **kw)
    )
    sent = {}
    for name, extra in (("blank", ["   "]), ("bare", ["rebase it first"]), ("addressed", [sid, "rebase it first"])):
        monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
        assert cli.main([*ask_argv, "--answer", "merge it", "--answer", "hold it"]) == 0
        q = json.loads(capsys.readouterr().out)["entry"]
        monkeypatch.delenv("SHIFTLEAD_SESSION")
        assert cli.main(["--json", "msg", "--reply-to", q["id"], "--pick", "2", *extra]) == 0, name
        got = json.loads(capsys.readouterr().out)
        assert got["closed"] == q["id"], name
        sent[name] = (said[-1], got["entry"]["text"], got["entry"]["answer"], got["delivered"])
    assert sent["blank"] == ("hold it", "hold it", 1, [sid])
    both = "hold it\n\nrebase it first"
    assert sent["bare"] == sent["addressed"] == (both, both, 1, [sid])
    call_sync("kill", id=sid)


def test_every_ao_reply_ends_with_the_unread_line_while_the_caller_has_mail(subprocess_agent, tmp_path, capsys):
    """Design §4.10 "Busy for hours: a line on every `ao` reply": present while the calling session
    has unread mail — on a refusal too — absent without it, and on stderr under `--json`, so a
    caller parsing stdout never meets it."""
    assert cli.main(["--json", "new", "-a", "agentshell", "-d", str(tmp_path), "mailed"]) == 0  # mail is an agent's
    sid = json.loads(capsys.readouterr().out)["id"]
    line = "[shiftlead] you have 1 unread messages — run ao inbox"
    os.environ["SHIFTLEAD_SESSION"] = sid
    try:
        assert cli.main(["status"]) == 0
        assert line not in capsys.readouterr().out
        del os.environ["SHIFTLEAD_SESSION"]
        assert cli.main(["msg", sid, "a note for you"]) == 0  # a person's message
        capsys.readouterr()
        os.environ["SHIFTLEAD_SESSION"] = sid
        assert cli.main(["status"]) == 0
        out = capsys.readouterr().out
        assert out.rstrip().endswith(line)
        assert cli.main(["--json", "status"]) == 0
        got = capsys.readouterr()
        json.loads(got.out)  # stdout stays parseable
        assert line in got.err
        assert cli.main(["kill", "ao-no-such-session"]) == 1  # a refusal carries it too
        assert line in capsys.readouterr().out
        assert cli.main(["inbox"]) == 0  # reading it clears the line from this very reply
        assert "[shiftlead]" not in capsys.readouterr().out
    finally:
        os.environ.pop("SHIFTLEAD_SESSION", None)
        cli.main(["kill", sid])


def test_the_unread_line_says_when_the_wake_budget_is_spent(capsys):
    """The ` (wake budget spent)` suffix, from the envelope's `mail` field (design §4.10)."""
    import argparse

    from sessionorc import client as clientmod

    args = argparse.Namespace(json=False)
    clientmod.last_mail = {"unread": 3, "wake_budget_spent": True}
    cli.unread_line(args)
    assert capsys.readouterr().out == "[shiftlead] you have 3 unread messages — run ao inbox (wake budget spent)\n"
    clientmod.last_mail = None
    cli.unread_line(args)
    assert capsys.readouterr().out == ""


def test_the_same_line_says_what_outcomes_are_owed(capsys):
    """Design §4.10 *Outcomes* (TD-079): the person answered and is waiting to hear what came of
    it, so every `ao` reply says so — a line of its own beside the unread one, and present when
    there is no unread mail at all, which is the usual case for a session that is working."""
    import argparse

    from sessionorc import client as clientmod

    args = argparse.Namespace(json=False)
    clientmod.last_mail = {"unread": 0, "wake_budget_spent": False, "owed": ["m-1", "m-2"]}
    cli.unread_line(args)
    assert capsys.readouterr().out == "[shiftlead] you owe 2 outcomes: m-1, m-2\n"
    clientmod.last_mail = {"unread": 1, "wake_budget_spent": False, "owed": ["m-1"]}
    cli.unread_line(args)
    out = capsys.readouterr().out.splitlines()
    assert out == ["[shiftlead] you have 1 unread messages — run ao inbox", "[shiftlead] you owe 1 outcome: m-1"]
    clientmod.last_mail = None


def test_ao_wait_against_an_agent_without_the_wait_rpc_says_so_and_exits(monkeypatch, capsys):
    """The running lead's agent may predate the RPC: one line, non-zero, never a loop."""
    from sessionorc import client as clientmod
    from sessionorc.client import AgentError

    async def unknown(self, method, **params):
        raise AgentError(f"unknown method {method!r}")

    async def enter(self):
        return self

    async def leave(self, *exc):
        return None

    # patched on the class in `sessionorc.client`, which is where `wait_rpc` builds its
    # connections since TD-086 item 1 — `ao wait` no longer opens one itself
    monkeypatch.setattr(clientmod.LocalClient, "call", unknown)
    monkeypatch.setattr(clientmod.LocalClient, "__aenter__", enter)
    monkeypatch.setattr(clientmod.LocalClient, "__aexit__", leave)
    assert cli.main(["wait", "--timeout", "1"]) == 1
    err = capsys.readouterr().err
    assert "predates the wait RPC" in err and err.count("\n") == 1


def test_progress_none_declares_out_of_work(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-053 step 1 (design §4.9a): `ao progress none --why` takes no reference, needs its reason,
    and shows in `ao status -v` and `--json`."""
    assert cli.main(["--json", "shell", "oow", "-d", str(tmp_path)]) == 0
    sid = json.loads(capsys.readouterr().out)["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    assert cli.main(["progress", "none", "TD-001", "--why", "x"]) == 2
    assert "takes no reference" in capsys.readouterr().err
    assert cli.main(["progress", "claim", "TD-900", "--force"]) == 0  # TD-056: --force reaches the RPC
    capsys.readouterr()
    assert cli.main(["progress", "claim"]) == 2
    assert "needs a reference" in capsys.readouterr().err
    assert cli.main(["progress", "none"]) != 0
    assert "needs --why" in capsys.readouterr().err
    assert cli.main(["progress", "none", "--why", "no open entry I may pick"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: out of work — no open entry I may pick"
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["status", "-v"]) == 0
    assert re.search(r"out of work \S+: no open entry I may pick", capsys.readouterr().out)
    assert cli.main(["--json", "status"]) == 0
    assert next(x for x in json.loads(capsys.readouterr().out) if x["id"] == sid)["out_of_work"]["why"]
    call_sync("kill", id=sid)


def test_doing_says_one_line_and_status_shows_it_with_its_age(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-074 step 1 (design §4.8 `doing`): `ao doing "<line>"` lands on this session's own record,
    the last line replaces the one before, `--clear` empties it, and `ao status -v` prints it with
    its age. A person with no session of their own is told, not guessed at."""
    assert cli.main(["--json", "shell", "doer", "-d", str(tmp_path)]) == 0
    sid = json.loads(capsys.readouterr().out)["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    assert cli.main(["doing"]) == 2
    assert "needs a line" in capsys.readouterr().err
    assert cli.main(["doing", "--clear", "reading the ledger"]) == 2
    assert "takes no line" in capsys.readouterr().err
    assert cli.main(["doing", "reading the ledger for the next entry"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: doing — reading the ledger for the next entry"
    assert cli.main(["doing", "opening", "the", "PR"]) == 0  # a line typed unquoted is still one line
    assert capsys.readouterr().out.strip() == f"{sid}: doing — opening the PR"
    assert cli.main(["status", "-v"]) == 0
    assert re.search(r"doing \S+ ago: opening the PR", capsys.readouterr().out)
    assert cli.main(["--json", "status"]) == 0
    assert next(x for x in json.loads(capsys.readouterr().out) if x["id"] == sid)["doing"]["text"] == "opening the PR"
    assert cli.main(["doing", "--clear"]) == 0
    assert capsys.readouterr().out.strip() == f"{sid}: doing cleared"
    assert call_sync("get", id=sid)["doing"] is None
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["doing", "nothing of mine to say"]) == 2
    assert "no session" in capsys.readouterr().err
    call_sync("kill", id=sid)


def test_progress_sends_force_only_when_asked(monkeypatch, capsys):
    """A host agent older than TD-056 refuses an unknown `force` keyword, and the CLI is routinely
    newer than the running agent until its restart: a plain claim must not send it (2026-09-17).
    The command now says *unset* by passing `None` and the client drops it from the envelope
    (TD-062 fix (a), tests/test_rpc_skew.py) — one rule for every command instead of one dance
    per new parameter."""
    sent = []

    def fake(method, **params):
        sent.append(params)
        return {"id": "ao-x", "progress": [], "lane": []}

    monkeypatch.setattr(cli, "call_sync", fake)
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x")
    assert cli.main(["progress", "claim", "TD-900"]) == 0
    assert cli.main(["progress", "claim", "TD-900", "--force"]) == 0
    assert sent[0]["force"] is None and sent[1]["force"] is True


def test_progress_done_slice_keeps_the_claim(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-325 slice 2 (design §4.8, §4.9a *A slice is work done*): `ao progress done <ref> --pr <n>
    --slice` holds the PR as a slice of a claim still held and says the entry stays claimed; it is
    refused without a `--pr` or with any action but `done`, and on a reference with no claim the
    host agent's refusal names `ao progress claim`; `ao status -v` prints the slices."""
    assert cli.main(["--json", "new", "slicer", "-a", "shell", "-d", str(tmp_path)]) == 0
    sid = json.loads(capsys.readouterr().out)["id"]
    wait_state(sid, "idle")
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
    assert cli.main(["progress", "done", "TD-325", "--slice"]) == 2  # no --pr
    assert cli.main(["progress", "claim", "TD-325", "--pr", "9", "--slice"]) == 2  # not done
    assert "--slice goes with ao progress done TD-325 --pr <n>" in capsys.readouterr().err
    assert cli.main(["progress", "done", "TD-325", "--pr", "1025", "--slice"]) == 1  # no claim
    assert "ao progress claim TD-325 first" in capsys.readouterr().err
    assert cli.main(["progress", "claim", "TD-325"]) == 0
    capsys.readouterr()
    assert cli.main(["progress", "done", "TD-325", "--pr", "1025", "--slice"]) == 0
    assert "#1025 held as a slice of TD-325; TD-325 stays claimed" in capsys.readouterr().out
    assert cli.main(["progress", "done", "TD-325", "--pr", "1027", "--slice"]) == 0
    entry = call_sync("get", id=sid)["progress"][0]
    assert entry["status"] == "claimed" and [x["pr"] for x in entry["slices"]] == [1025, 1027]
    capsys.readouterr()
    assert cli.main(["status", "-v"]) == 0
    assert "slices: TD-325 #1025, #1027" in capsys.readouterr().out
    call_sync("kill", id=sid)


def test_progress_sends_slice_only_when_asked(monkeypatch, capsys):
    """As `force` (TD-062 fix (a)): a plain done sends no `slice`, so an agent older than TD-325
    still answers it."""
    sent = []

    def fake(method, **params):
        sent.append(params)
        return {"id": "ao-x", "progress": [], "lane": []}

    monkeypatch.setattr(cli, "call_sync", fake)
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x")
    assert cli.main(["progress", "done", "TD-900", "--pr", "5"]) == 0
    assert cli.main(["progress", "done", "TD-900", "--pr", "5", "--slice"]) == 0
    assert sent[0]["slice"] is None and sent[1]["slice"] is True


def test_slices_line_marks_a_derived_slice_and_skips_a_finished_entry():
    """`ao status -v`'s *slices:* line (TD-325): a claim's slices, a derived one marked `~`; an
    entry no longer claimed prints none."""
    s = {
        "progress": [
            {
                "ref": "TD-1",
                "status": "claimed",
                "slices": [{"pr": 3, "source": "declared"}, {"pr": 4, "source": "derived"}],
            },
            {"ref": "TD-2", "status": "done", "pr": 9, "slices": [{"pr": 8, "source": "declared"}]},
        ]
    }
    assert cli.slices_line(s) == "TD-1 #3, #4~"
    assert cli.slices_line({"progress": []}) == ""


def test_whoami_and_identity_say_what_the_host_agent_sees(subprocess_agent, capsys, monkeypatch):
    """Design §4.8a: `ao whoami` is the connection's classification, `ao identity` the host's mode,
    tally and alarms. The suite's agent runs identity `off` (conftest), and both say so plainly;
    the alarm lines are checked against a canned reply, since `off` raises none."""
    assert cli.main(["whoami"]) == 0
    assert "identity is off on this host" in capsys.readouterr().out
    assert cli.main(["identity"]) == 0
    out = capsys.readouterr().out
    assert "identity off" in out and "no connection classified yet" in out and "no identity alarms" in out

    alarm = {"channel": "session ao-a", "claimed": "ao-b", "rpc": "msg", "count": 3, "at": "t1", "last": "t3"}
    bare = {"channel": "outside", "claimed": "", "rpc": "hook", "count": 1, "at": "t0", "last": "t0"}
    canned = {
        "identity": {
            "host": "kmaster",
            "mode": "observe",
            "detached_check": True,
            "tally": {"outside": 880, "session:ancestry": 4102, "session:sid": 37},
            "alarms": [bare],
            "sessions": {"ao-a": [alarm]},
        },
        "whoami": {"channel": "session", "session": "ao-a", "signal": "sid"},
    }
    monkeypatch.setattr(cli, "call_sync", lambda method, **_: canned[method])
    assert cli.main(["identity"]) == 0
    out = capsys.readouterr().out
    assert "kmaster: identity observe · detached-process check on" in out
    assert "session:ancestry 4,102" in out and "session:sid 37" in out
    assert "ALARM (no record): outside claimed no caller on hook ×1 (t0)" in out
    assert "ALARM ao-a: session ao-a claimed ao-b on msg ×3 (t1 … t3)" in out
    assert cli.main(["whoami"]) == 0
    assert capsys.readouterr().out.strip() == "session ao-a (by sid)"


def test_status_v_says_which_identity_mode_this_host_is_in_once(subprocess_agent, capsys, tmp_path):
    """design §4.8a: *`ao status -v` and the Org's teams line say which mode a host is in*, since
    *observe* is a host that is not yet protected — and beside it whether the detached-process
    check is on, so a host where it is off is not taken for one where it is on. **One line for the
    host**, never one per session, and nothing at all without `-v`."""
    assert cli.main(["shell", "idline", "-d", str(tmp_path)]) == 0
    sid = capsys.readouterr().out.split()[0]
    wait_state(sid, "idle")
    assert cli.main(["status"]) == 0
    assert "identity" not in capsys.readouterr().out
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    # the suite's agent runs `off` (conftest, §4.8a *Tests*), which the line must say as plainly
    # as it would say `observe`
    lines = [ln for ln in out.splitlines() if "identity" in ln]
    assert len(lines) == 1 and "identity off" in lines[0] and "detached-process check" in lines[0]
    assert "not enforcing it yet" in lines[0]
    assert cli.main(["kill", sid]) == 0


@pytest.mark.unit
def test_a_nodes_status_line_says_unreachable_only_when_it_is(monkeypatch, capsys):
    """TD-084, design §4.4a: `ao status` on a node printed *offline — … which is unreachable*
    whatever the link was doing. On 2026-09-20 it said that inside the contractmatch container
    while the home's journal showed the link **up**, and sent a reader looking for an outage that
    was not there. Three answers now, one per state the agent can be in — and a failed read is the
    third, not the bad one: not knowing is not the same as knowing it is down."""
    from shiftlead import cli as climod

    monkeypatch.setattr(climod.hosts, "is_node", lambda: True)
    monkeypatch.setattr(climod.hosts, "home_name", lambda: "kmaster")
    monkeypatch.setattr(climod.hosts, "local_host", lambda: types.SimpleNamespace(name="contractmatch"))

    def answers(value):
        def call(method, **kw):
            if method == "host":
                if isinstance(value, Exception):
                    raise value
                return {"home_reachable": value}
            return []

        return call

    monkeypatch.setattr(climod, "call_sync", answers(True))
    assert climod.cmd_status(argparse.Namespace(json=False, verbose=False)) == 0
    up = capsys.readouterr().err
    assert "contractmatch is a node of kmaster, and the link is up" in up
    assert "this host's sessions only" in up and "unreachable" not in up and "offline" not in up

    monkeypatch.setattr(climod, "call_sync", answers(False))
    assert climod.cmd_status(argparse.Namespace(json=False, verbose=False)) == 0
    down = capsys.readouterr().err
    assert down.startswith("offline —") and "which is unreachable" in down and "no mail, no org" in down

    monkeypatch.setattr(climod, "call_sync", answers(RuntimeError("socket gone")))
    assert climod.cmd_status(argparse.Namespace(json=False, verbose=False)) == 0
    unknown = capsys.readouterr().err
    assert "is not known" in unknown and "unreachable" not in unknown and "offline" not in unknown
    assert "this host's sessions only" in unknown  # what is true whatever the link is doing

    # and the line is stderr, so `--json` is the records and nothing else (§4.4a)
    monkeypatch.setattr(climod, "call_sync", answers(True))
    assert climod.cmd_status(argparse.Namespace(json=True, verbose=False)) == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == [] and "node of kmaster" in out.err


@pytest.mark.unit
def test_the_host_line_is_drawn_only_on_a_node(monkeypatch, capsys):
    """The home says nothing: its listing is the whole org's, and a line about *this host only*
    would be false there (design §4.4a)."""
    from shiftlead import cli as climod

    monkeypatch.setattr(climod.hosts, "is_node", lambda: False)
    monkeypatch.setattr(climod, "call_sync", lambda method, **kw: [])
    assert climod.cmd_status(argparse.Namespace(json=False, verbose=False)) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.unit
def test_exit_three_says_restarted_when_one_answers_and_never_tells_a_session_to_start_one(
    monkeypatch, capsys, tmp_path
):
    """TD-086 item 2, `ao --skill`'s Never list. One line said two different things: the socket
    could not be opened, *and* a call's reply never came because the connection closed under it —
    which a promote causes (TD-062), three times on the evening of 2026-09-20 to a lead blocked in
    `ao wait`. Both printed *start it with: shiftlead-agent serve*: wrong in fact, because the agent
    was `active` again at once, and wrong for a session, which its skill forbids to start one.

    So the CLI asks again rather than reading the exception's words, and the hint is never printed
    to a session whichever answer it gets. The exit code stays 3 in all three: what the caller
    could not do, it could not do."""
    from sessionorc.client import AgentUnavailable
    from shiftlead import cli as climod

    def boom(args):
        raise AgentUnavailable("host agent closed the connection")

    args = argparse.Namespace(json=False, fn=boom, id=None)

    # (a) an agent answers now: it was restarting, and *run it again* is the whole of the advice
    monkeypatch.setattr(climod, "_agent_answers", lambda: True)
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    assert climod._run(args) == 3
    err = capsys.readouterr().err
    assert "restarted under this command — run it again" in err and "shiftlead-agent serve" not in err

    # …and a session gets the same sentence: it is the true one, and it names nothing to start
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x-1")
    assert climod._run(args) == 3
    assert "shiftlead-agent serve" not in capsys.readouterr().err

    # (b) nothing answers, and the caller is a session: told it did not land (a read here, so no mark)
    monkeypatch.setattr(climod, "_agent_answers", lambda: False)
    assert climod._run(args) == 3
    err = capsys.readouterr().err
    assert "the host agent is down — nothing was done: end your turn" in err and "shiftlead-agent serve" not in err

    # (c) nothing answers, and the caller is a person: the hint is theirs, and only theirs — with the
    # ancestry probe stubbed, since this suite may itself be running inside an shiftlead pane
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setattr(climod, "_session_by_ancestry", lambda: None)
    monkeypatch.setattr("shiftlead.service.UNIT_DIR", tmp_path / "units")  # not this machine's units
    assert climod._run(args) == 3
    assert "start it with: shiftlead-agent serve" in capsys.readouterr().err
    # …and on an installed home, its user unit: never a second agent by hand beside the unit's (TD-2514)
    from sessionorc import paths

    (tmp_path / "units").mkdir()
    unit = tmp_path / "units" / "shiftlead-agent.service"
    unit.write_text(f"[Service]\nEnvironment=PATH=/usr/bin\nEnvironment=SHIFTLEAD_HOME={paths.home()}\n")
    assert climod._run(args) == 3
    err = capsys.readouterr().err
    assert "start it with: systemctl --user start shiftlead-agent" in err and "shiftlead-agent serve" not in err
    # …but a unit that serves another home (the live one, beside this scratch home) is not this home's to start:
    # its start would bring up the other home's agent (design §4.8a *its* unit)
    unit.write_text("[Service]\nEnvironment=PATH=/usr/bin\n")  # no SHIFTLEAD_HOME: the default home's
    assert climod._run(args) == 3
    err = capsys.readouterr().err
    assert "start it with: shiftlead-agent serve" in err and "systemctl" not in err

    # (d) TD-089: the variable is gone but a process above this one was started in a session's pane
    monkeypatch.setattr(climod, "_session_by_ancestry", lambda: "ao-x-1")
    assert climod._run(args) == 3
    err = capsys.readouterr().err
    assert "the host agent is down — nothing was done: end your turn" in err and "shiftlead-agent serve" not in err

    # --json says which it was without prose, for a caller that parses (TD-030)
    monkeypatch.setattr(climod, "_agent_answers", lambda: True)
    assert climod._run(argparse.Namespace(json=True, fn=boom, id=None)) == 3
    got = json.loads(capsys.readouterr().out)
    assert got["restarted"] is True and got["error"] == "host agent closed the connection"


def test_a_filing_verb_against_a_stopped_host_agent_leaves_a_missed_mark(monkeypatch, capsys, tmp_path):
    """§6 rule 13 *A send that did not land* (TD-1498): a session's filing verb that finds no host agent says it
    did not land, carries `missed` under `--json`, exits 3 and leaves `{at, verb}` in its own file under
    `$SHIFTLEAD_HOME/missed/` — the verb alone, never its arguments; a read (`ao inbox`, `ao rank --list`) says
    *nothing was done*, carries no `missed` and leaves no mark, nor does a restart under the command."""
    from sessionorc.client import AgentUnavailable
    from shiftlead import cli as climod

    def boom(args):
        raise AgentUnavailable("no host agent")

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x-1")
    monkeypatch.setattr(climod, "_agent_answers", lambda: False)
    missed = tmp_path / "missed"

    def run(json_=False, **kw):
        return climod._run(argparse.Namespace(json=json_, fn=boom, id=None, **kw))

    assert run(cmd="msg", text="the secret words", to=["ao-tl"]) == 3
    assert "this did not land: end your turn and run it again when you are rung" in capsys.readouterr().err
    (mark,) = list(missed.iterdir())
    assert mark.name.startswith("ao-x-1-") and mark.suffix == ".json"
    got = json.loads(mark.read_text())
    assert set(got) == {"at", "verb"} and got["verb"] == "msg", "the verb alone"
    assert "secret" not in mark.read_text()
    mark.unlink()
    assert run(json_=True, cmd="td", action="add") == 3
    assert json.loads(capsys.readouterr().out)["missed"] is True
    assert [json.loads(f.read_text())["verb"] for f in missed.iterdir()] == ["td add"]
    for f in missed.iterdir():
        f.unlink()
    for kw in ({"cmd": "inbox"}, {"cmd": "rank", "list": True}):
        assert run(json_=True, **kw) == 3
        out = json.loads(capsys.readouterr().out)
        assert "missed" not in out and "nothing was done" in out["hint"], kw
    assert not list(missed.iterdir()), "a read leaves no mark"
    monkeypatch.setattr(climod, "_agent_answers", lambda: True)
    assert run(cmd="progress") == 3 and not list(missed.iterdir()), "a restart under the command: no mark"
    assert [climod._missed_verb(argparse.Namespace(cmd="td", action=a)) for a in ("reserve", "next", "show")] == [
        "td reserve",
        "td reserve",
        None,
    ]
    assert climod._missed_verb(argparse.Namespace(cmd="rank", list=False)) == "rank"


def test_a_session_is_found_by_its_ancestors_environment_when_its_own_is_gone(tmp_path):
    """TD-089, design §4.8a *With no host agent to ask*: the launch sets `SHIFTLEAD_SESSION` on the
    pane's first process, so a process that lost it still has an ancestor started with it. The walk
    reads `/proc/<pid>/stat` for the parent (a `comm` with spaces and parentheses included) and
    `/proc/<pid>/environ` for the variable; it stops at init, at a process it may not read, at a
    broken chain and at the hop bound, and every failure is *no session*."""
    from shiftlead import cli as climod

    def proc(pid, ppid, env=None, comm="sh"):
        d = tmp_path / str(pid)
        d.mkdir()
        (d / "stat").write_text(f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 4194560\n")
        if env is not None:
            (d / "environ").write_bytes(b"\0".join(f"{k}={v}".encode() for k, v in env.items()) + b"\0")

    proc(40, 30, {"PATH": "/bin"}, comm="ao (a) b")  # ourselves: our own environ is os.environ's, not read
    proc(30, 20, {"PATH": "/bin"})  # a hook's shell that scrubbed the variable
    proc(20, 10, {"SHIFTLEAD_SESSION": "ao-agentorc-w-1", "PATH": "/bin"}, comm="claude")
    proc(10, 1, {"PATH": "/bin"}, comm="tmux: server")
    assert climod._session_by_ancestry(tmp_path, pid=40) == "ao-agentorc-w-1"
    assert climod._session_by_ancestry(tmp_path, pid=10) is None  # the chain reaches init: a person's
    proc(50, 60, {"PATH": "/bin"})
    proc(60, 1)  # no environ file: another user's process, so the chain is not ours
    assert climod._session_by_ancestry(tmp_path, pid=50) is None
    proc(70, 99, {})  # the parent exited under the walk
    assert climod._session_by_ancestry(tmp_path, pid=70) is None
    proc(80, 81, {"SHIFTLEAD_SESSION": ""})
    proc(81, 80, {"SHIFTLEAD_SESSION": ""})  # an empty value is not a session, and a loop is bounded
    assert climod._session_by_ancestry(tmp_path, pid=80) is None


@pytest.mark.unit
def test_the_probe_is_one_ping_it_never_raises_and_it_cannot_hang(monkeypatch, tmp_path):
    """`_agent_answers` only ever chooses which sentence to print, so it must not raise, must not
    turn a missing socket into a traceback on the way out of a command that already failed, and —
    the one that is not obvious — **must not hang**.

    Nothing in `sessionorc.client` times a read out, so an agent that is *accepting connections but
    not yet serving* (a restarting unit, for a moment — the state this entry is about) would leave
    an unbounded probe in `readline()` for ever, turning a deterministic exit 3 into a command that
    never returns (review of PR #300). The bound is asserted against a real socket that accepts and
    says nothing, because that is the only way to prove it."""
    import asyncio as aio
    import socket
    import time

    from shiftlead import cli as climod

    # nothing is listening: immediate, and a `no`
    monkeypatch.setattr(climod.clientmod.paths, "socket_path", lambda: tmp_path / "nothing.sock")
    assert climod._agent_answers() is False

    # something accepts and never answers: bounded by `PROBE_TIMEOUT`, and still a `no`
    sock = tmp_path / "deaf.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock))
    server.listen(1)
    try:
        monkeypatch.setattr(climod.clientmod.paths, "socket_path", lambda: sock)
        monkeypatch.setattr(climod, "PROBE_TIMEOUT", 0.3)
        began = time.monotonic()
        assert climod._agent_answers() is False
        assert time.monotonic() - began < 3.0  # bounded at all, with room for a slow machine
    finally:
        server.close()

    # and a `pong` is a `yes`, over one call
    calls = []

    class Stub:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **kw):
            calls.append(method)
            return "pong"

    monkeypatch.setattr(climod.clientmod, "LocalClient", Stub)
    assert climod._agent_answers() is True and calls == ["ping"]
    assert aio.get_event_loop_policy() is not None  # the probe left no loop of its own behind


def test_progress_restart_is_the_third_ending(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-083 step 1 (design §4.9a *A run that ends with work left*): a worker that ends a long
    run **on purpose**, with work still on the ledger, had no word for it — it was not out of
    work, its `/exit` did not leave, and a team sat parked for ninety minutes until a person
    acted. `ao progress restart --why` says it: my run is over and my lane is not.

    It is the session's own word (§9 invariant 14), refused without a reason, and the later of it
    and `none` stands, clearing the other (TD-1485). A later declared claim takes it back."""
    assert cli.main(["--json", "shell", "again", "-d", str(tmp_path)]) == 0
    sid = json.loads(capsys.readouterr().out)["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", sid)

    assert cli.main(["progress", "restart"]) == 1
    assert "needs --why" in capsys.readouterr().err
    assert cli.main(["progress", "restart", "TD-1", "--why", "x"]) == 2
    assert "takes no reference" in capsys.readouterr().err

    assert cli.main(["progress", "restart", "--why", "context is long; the ledger still has work"]) == 0
    out = capsys.readouterr().out.strip()
    assert out == (
        f"{sid}: restart wanted (early — your controller will take it to the person, not act on it) "
        "— context is long; the ledger still has work\n  early: nothing reported done this run"
    )
    rec = call_sync("get", id=sid)
    assert rec["restart_wanted"]["why"] == "context is long; the ledger still has work"
    # a record started seconds ago: the word stands, and it is marked early (§4.9a)
    assert rec["restart_wanted"]["early"] is True

    # the later ending stands: a `none` clears the restart, and a restart the `none` (TD-1485)
    assert cli.main(["progress", "none", "--why", "nothing left"]) == 0
    capsys.readouterr()
    rec = call_sync("get", id=sid)
    assert rec["restart_wanted"] is None and rec["out_of_work"]["why"] == "nothing left"
    assert cli.main(["progress", "restart", "--why", "context bound after all"]) == 0
    capsys.readouterr()
    rec = call_sync("get", id=sid)
    assert rec["out_of_work"] is None and rec["restart_wanted"]["why"] == "context bound after all"

    # and a claim takes it back: the session went on after all
    assert cli.main(["progress", "claim", "TD-083"]) == 0
    capsys.readouterr()
    assert call_sync("get", id=sid)["restart_wanted"] is None

    # nobody else may declare it
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    try:
        call_sync("progress", id=sid, status="restart", why="not mine to say", caller="ao-someone")
        raise AssertionError("another session declared a restart")
    except AgentError as e:
        assert "only" in str(e) and "own word" in str(e)
    call_sync("kill", id=sid)


def test_inbox_sent_and_the_asks_waiting_line(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-075 step 4 (design §4.9b): `ao inbox --sent` prints this session's own sent mail, and
    `ao status -v` prints `asks waiting: N` under a record with open questions addressed to it."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    asker = call_sync("create", name="aw-asker", dir=str(tmp_path / "a"), adapter="agentshell", team="aw-t")["id"]
    seat = call_sync("create", name="aw-seat", dir=str(tmp_path / "b"), adapter="agentshell", team="aw-t")["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["msg", seat, "squash or rebase?", "--kind", "ask"]) == 0
    capsys.readouterr()
    assert cli.main(["inbox", "--sent"]) == 0
    out = capsys.readouterr().out
    assert f"{asker}: 1 sent" in out and f"→ {seat}" in out and "squash or rebase?" in out
    assert cli.main(["status", "-v"]) == 0
    assert "asks waiting: 1" in capsys.readouterr().out
    for sid in (asker, seat):
        call_sync("kill", id=sid)


def test_msg_pass_up_and_the_inbox_line_that_shows_it(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-075 step 3 (design §4.9b): `ao msg --pass-up <id> --recommend "<line>"` hands a question
    to the person with the recommendation first among its answers; it takes no text and needs the
    recommendation; the person's `ao inbox` shows the asker's question, labelled as passed up by
    the passer with its recommendation, and numbers the answers for `--pick`."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    asker = call_sync("create", name="up-asker", dir=str(tmp_path / "a"), adapter="agentshell", team="up-t")["id"]
    passer = call_sync("create", name="up-passer", dir=str(tmp_path / "b"), adapter="agentshell", team="up-t")["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["--json", "msg", passer, "delete the old branch?", "--kind", "ask"]) == 0
    q = json.loads(capsys.readouterr().out)["entry"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", passer)
    assert cli.main(["msg", "--pass-up", q["id"], "some text"]) == 2
    assert "leave the text out" in capsys.readouterr().err
    assert cli.main(["msg", "--pass-up", q["id"]]) == 2
    assert "--recommend" in capsys.readouterr().err
    assert cli.main(["msg", "--pass-up", q["id"], "--recommend", "keep it"]) == 1  # no --question (TD-1846)
    assert "carries --question" in capsys.readouterr().err
    assert cli.main(["msg", passer, "x", "--question", "Keep it?"]) == 2  # --question goes with --pass-up
    assert "--question goes with --pass-up" in capsys.readouterr().err
    up = ["msg", "--pass-up", q["id"], "--recommend", "keep it", "--answer", "delete it"]
    assert cli.main([*up, "--question", "Should the old branch be deleted?\n\nIt is merged."]) == 0
    out = capsys.readouterr().out
    assert f"{q['id']} passed up → person, recommending: keep it" in out and "  2. delete it" in out
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    # headed by the passer's question, which leads; the asker's text under *from <asker>* (§4.9b, TD-1846)
    assert '"Should the old branch be deleted?"' in out
    _, _, under = out.partition("  Should the old branch be deleted?\n  \n  It is merged.\n  from ")
    assert under.startswith(f"{asker}:\n    delete the old branch?\n"), out
    assert f"passed up by {passer}, who recommends: keep it" in out
    assert "  1. keep it" in out and "  2. delete it" in out
    for sid in (asker, passer):
        call_sync("kill", id=sid)


def test_a_repeated_pass_up_says_it_was_already_passed_up(capsys, monkeypatch):
    """TD-2688 (design §4.10 *A move outside a send saves the side the mail lands on first*): a retry that finds the
    pass landed answers `repeat: true`, and the prose says so, as a folded send does; `--json` keeps the answer."""
    got = {"id": "person", "msg": "m-1", "passed_up": "t", "recommend": {"text": "keep it"}, "repeat": True}
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: dict(got))
    up = ["msg", "--pass-up", "m-1", "--recommend", "keep it", "--question", "Keep it?"]
    assert cli.main(up) == 0
    assert capsys.readouterr().out == "m-1 already passed up → person: nothing was sent again\n"
    assert cli.main(["--json", *up]) == 0
    assert json.loads(capsys.readouterr().out)["repeat"] is True


def test_a_pass_through_the_director_prints_both_recommendations(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-661 (design §4.9b): with a director seat the techlead's pass goes to it, and the line says so; the
    director's pass reaches the person, whose `ao inbox` prints both recommendations, the director's first."""
    shell = {"adapter": "agentshell", "unattended": True, "supervised": True}
    ids = []
    for n, kw in (
        ("pd-asker", {"team": "pd-t"}),
        ("pd-tl", {"team": "pd-t"}),
        ("pd-dir", {"seat": {"trigger": "prompt"}}),
    ):
        (tmp_path / n).mkdir()
        ids.append(call_sync("create", name=n, dir=str(tmp_path / n), **shell, **kw)["id"])
    asker, tl, d = ids
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["--json", "msg", tl, "delete the old branch?", "--kind", "ask"]) == 0
    q = json.loads(capsys.readouterr().out)["entry"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", tl)
    assert cli.main(["msg", "--pass-up", q["id"], "--recommend", "keep it"]) == 0
    assert f"{q['id']} passed up → {d}, recommending: keep it" in capsys.readouterr().out
    monkeypatch.setenv("SHIFTLEAD_SESSION", d)
    up = ["msg", "--pass-up", q["id"], "--recommend", "keep it, it is merged", "--question", "Delete the branch?"]
    assert cli.main(up) == 0
    capsys.readouterr()
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    first = out.index(f"passed up by {d}, who recommends: keep it, it is merged")
    assert first < out.index(f"passed up by {tl}, who recommends: keep it\n")
    for sid in ids:
        call_sync("kill", id=sid)


def test_msg_withdraw_prints_one_line_and_takes_the_id_alone(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-1382 (design §4.10 *Withdrawing a question*, §4.7): `ao msg --withdraw <id>` takes the
    caller's own open question to the person back, prints one line and no *when it is read* line,
    and refuses text and every other `msg` option beside it, `--json` excepted."""
    (tmp_path / "a").mkdir()
    asker = call_sync("create", name="wd-asker", dir=str(tmp_path / "a"), adapter="agentshell")["id"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["--json", "msg", "person", "merge it now?", "--kind", "ask"]) == 0
    q = json.loads(capsys.readouterr().out)["entry"]
    assert cli.main(["msg", "--withdraw", q["id"], "some text"]) == 2
    assert "the question's id alone" in capsys.readouterr().err
    for extra in (
        ["person"],
        ["--kind", "ask"],
        ["--about", "TD-1"],
        ["--reply-to", "m-2"],
        ["--subject", "x"],
        ["--answer", "x"],
        ["--default", "x"],
        ["--bound", "60"],
        ["--thread", "m-2"],
        ["--team", "t"],
        ["--source", "x"],
        ["--recommend", "x"],
        ["--pick", "0"],  # a zero is given, not absent (review of #2917)
        ["--pr", "0"],
        ["--bound", "0"],
    ):
        words = [x for x in extra if not x.startswith("--")] if extra == ["person"] else []
        flags = [] if extra == ["person"] else extra
        assert cli.main(["msg", "--withdraw", q["id"], *flags, *words]) == 2, extra
        assert "the question's id alone" in capsys.readouterr().err, extra
    assert cli.main(["msg", "--withdraw", q["id"]]) == 0
    out = capsys.readouterr().out
    assert out.strip() == f"{q['id']} withdrawn: the person meets it in FYI"
    assert cli.main(["--json", "msg", "--withdraw", q["id"]]) == 0  # a repeat answers as the first
    assert json.loads(capsys.readouterr().out)["closed_reason"] == "withdrawn"
    assert cli.main(["msg", "--withdraw", ""]) != 0  # an empty id is a withdraw refused, never a send
    capsys.readouterr()
    with pytest.raises(SystemExit):  # argparse's action prints the skill and exits
        cli.main(["--skill"])
    assert "ao msg --withdraw <id>" in capsys.readouterr().out  # `ao --skill` names the verb
    call_sync("kill", id=asker)


def test_msg_source_and_the_answered_for_you_lines(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-075 step 2 (design §4.9b): `ao msg --reply-to <id> --source "<where>"` sends a reply
    answered from the record and says the person is told; the asker's `ao inbox` prints the source,
    and the person's prints the FYI — who asked what, who answered, from where."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    asker = call_sync("create", name="src-asker", dir=str(tmp_path / "a"), adapter="agentshell", team="src-t")["id"]
    answerer = call_sync("create", name="src-answerer", dir=str(tmp_path / "b"), adapter="agentshell", team="src-t")[
        "id"
    ]
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["--json", "msg", answerer, "is the seat counted in a wind-down?", "--kind", "ask"]) == 0
    q = json.loads(capsys.readouterr().out)["entry"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", answerer)
    assert cli.main(["msg", "--reply-to", q["id"], "no, never", "--source", "design §4.9b, the seat"]) == 0
    out = capsys.readouterr().out
    assert "source: design §4.9b, the seat" in out and "the person is told: answered for you" in out
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["inbox"]) == 0
    assert "  source: design §4.9b, the seat" in capsys.readouterr().out
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert f"answered for you — {asker} asked: is the seat counted in a wind-down?" in out
    assert f"answered by {answerer} from design §4.9b, the seat; a reply here goes to the asker" in out
    # TD-1250 (§4.10 *An item leads with one sentence*): a `--source` reply is the asker's answer, never a question
    # to the person, so an `ask` that is one is not held to one sentence
    monkeypatch.setenv("SHIFTLEAD_SESSION", asker)
    assert cli.main(["--json", "msg", answerer, "may the seat close itself?", "--kind", "ask"]) == 0
    q = json.loads(capsys.readouterr().out)["entry"]
    monkeypatch.setenv("SHIFTLEAD_SESSION", answerer)
    reply = ["msg", "--reply-to", q["id"], "No. Ask the tick.", "--kind", "ask", "--source", "design §6, rule 3"]
    assert cli.main(reply) == 0
    got = capsys.readouterr()
    assert "source: design §6, rule 3" in got.out and "the person reads one sentence first" not in got.err
    for sid in (asker, answerer):
        call_sync("kill", id=sid)


def _iso(t: datetime.datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def test_gate_reserves_parse_and_the_line_reads_as_the_design_writes_it():
    """`ao gate` (design §4.7, TD-100 slice 2): `30` flat, `10/day` per day, empty clears; the line
    names the reserve, the line and, for a per-day reserve, when it moves."""
    from shiftlead.cli import _gate_line, _reserve

    assert (_reserve("30"), _reserve("10/day"), _reserve("")) == (30, {"per_day": 10}, None)
    for bad in ("30%", "ten", "-5", "1.5/day"):
        with pytest.raises(AgentError, match="whole percent"):
            _reserve(bad)
    rows = [
        {"label": "5h", "reserve": 30, "line": 70, "pct": 12, "next": None},
        {
            "label": "week",
            "reserve": {"per_day": 10},
            "line": 60,
            "pct": 55,
            "resets": _iso(datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=3, hours=1)),
            "next": "2026-09-24T13:00:00Z",
        },
        {"label": "x", "reserve": {"per_day": 5}, "line": None, "pct": 1, "next": None},
    ]
    line = _gate_line("grind", rows)
    assert line.startswith("grind · 5h 30 → line 70%, now 12% · week 10/day → line 60%, now 55% (4 days left, moves ")
    assert "x 5/day → no line" in line
    assert _gate_line("grind", [{"label": "5h", "reserve": 30, "unread": True}]) == "grind · 5h 30 → no reading yet"
    assert _gate_line("", []) == "(default)"
    # a window past its reset (TD-233): no number, so no line to be over
    past = {"label": "week", "reserve": 5, "line": 95, "pct": 99, "unknown": "reset", "next": None}
    assert _gate_line("grind", [past]) == "grind · week 5 → unknown since its reset (was 99%)"


def test_ao_gate_says_how_old_each_reading_is():
    """design §4.7 `ao gate` (TD-230, TD-233 slice 1): each window read from a reading ends with its
    age and source, *· read 6h ago (asked)*; a reading with no time on it, or none, says nothing."""
    from shiftlead.cli import _gate_line, _gate_read

    six = _iso(datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=6, minutes=1))
    assert _gate_read({"fetched": six}) == " · read 6h ago (asked)"
    assert _gate_read({"fetched": six, "source": "reported"}) == " · read 6h ago (reported)"
    assert _gate_read({"fetched": "x"}) == _gate_read({"fetched": ""}) == _gate_read(None) == ""
    bare = six.replace("+00:00", "").removesuffix("Z")  # no offset: UTC, as everywhere (design §4.4, TD-3426)
    assert _gate_read({"fetched": bare}) == " · read 6h ago (asked)"
    rows = [{"label": "5h", "reserve": 30, "line": 70, "pct": 12, "next": None}]
    got = _gate_line("grind", rows, _gate_read({"fetched": six}))
    assert got == "grind · 5h 30 → line 70%, now 12% · read 6h ago (asked)"
    unread = [{"label": "5h", "reserve": 30, "unread": True}]
    assert _gate_line("grind", unread, " · read 1m ago (asked)") == "grind · 5h 30 → no reading yet"


def test_ao_gate_prints_a_projection_and_a_window_with_no_rate():
    """design §4.7 `ao gate` (TD-233 slice 4): a window past `usage.max_age` prints the reading it
    held, then *· projected 96%*; one with no rate to project by says so, and pauses nothing."""
    from shiftlead.cli import _gate_line, _max_age_said

    pr = {"label": "week", "reserve": 5, "line": 95, "pct": 96.0, "next": None,
          "projected": {"from": 88, "rate": 1.33, "age": 21600}}  # fmt: skip
    got = _gate_line("grind", [pr], " · read 6h ago (asked)")
    assert got == "grind · week 5 → line 95%, now 88% · read 6h ago (asked) · projected 96%"
    no_rate = {"label": "week", "reserve": 5, "line": 95, "pct": 88, "next": None, "unknown": "rate", "age": 7200}
    got = _gate_line("grind", [no_rate], " · read 2h ago (asked)")
    assert got == "grind · week 5 → line 95%, now 88% · read 2h ago (asked) · no rate to project by"
    assert _max_age_said("off") == "max_age off: the gate never projects a reading"
    assert _max_age_said("90m").startswith("max_age 90m: ")


@pytest.fixture
def grind_profile(subprocess_agent):
    """A `grind` profile in the agent's `profiles.yml`, so its reserve has an account to be kept under
    (§6 *A reserve is the account's*, TD-1581: `claude-code:paul`); removed after, the agent being shared."""
    from sessionorc import paths

    f = paths.home() / "profiles.yml"
    f.write_text("profiles:\n  grind: {account: paul}\n")
    try:
        yield
    finally:
        f.unlink(missing_ok=True)


def test_ao_gate_max_age_sets_the_setting(subprocess_agent, grind_profile, capsys, monkeypatch):
    """`ao gate --max-age` (design §4.7, §5 `usage.max_age`, TD-233): an age or `off` lands in
    settings.yml through `set_settings`, `default` clears it back to the hour, a bad age is the
    host agent's refusal, and a session is refused as for the reserves."""
    from sessionorc import settings as settings_mod

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    try:
        assert cli.main(["gate", "--max-age", "90m"]) == 0
        assert capsys.readouterr().out.startswith("max_age 90m: ")
        assert settings_mod.load()["usage"] == {"max_age": "90m"}
        assert cli.main(["--json", "gate", "--max-age", "off"]) == 0
        assert json.loads(capsys.readouterr().out)["usage"] == {"max_age": "off"}
        assert cli.main(["--json", "gate"]) == 0
        assert json.loads(capsys.readouterr().out)["max_age"] == "off"
        assert cli.main(["gate", "--max-age", "default"]) == 0
        assert "max_age 1h" in capsys.readouterr().out and "usage" not in settings_mod.load()
        assert cli.main(["gate", "--max-age", "2m"]) != 0
        assert "from 5m to 7d" in capsys.readouterr().err
        assert cli.main(["gate", "--max-age", "3h", "grind", "5h=200"]) != 0  # a bad reserve writes neither
        capsys.readouterr()
        assert settings_mod.load().get("usage") is None
        assert cli.main(["gate", "--max-age", "2h", "grind", "5h=30"]) == 0
        out = capsys.readouterr().out
        assert out.startswith("max_age 2h: ") and "claude-code:paul (grind) · 5h 30" in out
        monkeypatch.setenv("SHIFTLEAD_SESSION", "s-nobody")
        assert cli.main(["gate", "--max-age", "off"]) != 0
        assert settings_mod.load()["usage"] == {"max_age": "2h"}
    finally:
        monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
        assert cli.main(["gate", "--max-age", "default", "grind", "5h="]) == 0  # the agent is shared: leave it bare
    assert "usage" not in settings_mod.load() and not settings_mod.load().get("usage_gate")


def _no_bare(out: str) -> str:
    """`out` without the unnamed default profile in an account's names: a record an earlier test left on the
    shared agent under profile `""` lists it on the account it resolves to (TD-1610), as `(default), `. And without
    the line of each sign-in a switched home is seeded with (`<tool>:test`, tests/_homes.py), which holds no reserve."""
    seeded = {f"{t}:{t}:test ({t}:test) · no reserves\n" for t in _homes.TOOLS}
    return "".join(x for x in out.replace("((default), ", "(").splitlines(keepends=True) if x not in seeded)


def test_ao_gate_sets_shows_and_is_a_persons(subprocess_agent, grind_profile, tmp_path, capsys, monkeypatch):
    """`ao gate` end to end: the reserves land in settings.yml through `set_settings`, `ao gate`
    shows them, a session's `ao gate` is refused by the host agent, and `ao new --unattended`
    carries the pause and resume texts onto the record."""
    from shiftlead import teams

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    assert cli.main(["gate"]) == 0
    # one line per account, its profiles named (§4.7 `ao gate`, TD-1610): one with no reserve says so
    assert _no_bare(capsys.readouterr().out) == "claude-code:paul (grind) · no reserves\n"
    assert cli.main(["gate", "grind", "5h=30", "week=10/day"]) == 0
    out = _no_bare(capsys.readouterr().out)
    # a profile's name resolves to its account, and the reply names the account and its profiles
    assert "claude-code:paul (grind) · 5h 30 → no reading yet" in out and "not checked" in out
    assert cli.main(["gate"]) == 0
    out = _no_bare(capsys.readouterr().out)
    assert "claude-code:paul (grind) · 5h 30 → no reading yet · week 10/day → no reading yet" in out
    assert cli.main(["--json", "gate"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert "profiles" not in got, "`ao gate --json` is the reply's accounts"
    assert got["accounts"]["claude-code:paul"]["reserves"] == {"5h": 30, "week": {"per_day": 10}}
    assert set(got["accounts"]["claude-code:paul"]["profiles"]) - {""} == {"grind"}
    assert cli.main(["gate", "claude-code:paul", "week=5/day"]) == 0  # the account by its key
    assert "claude-code:paul (grind) · 5h 30 → no reading yet · week 5/day" in _no_bare(capsys.readouterr().out)
    assert cli.main(["settings"]) == 0  # `ao settings` prints the gate by account too
    out = _no_bare(capsys.readouterr().out)
    assert "usage_gate:\n  claude-code:paul (grind) · 5h 30 → no reading yet · week 5/day" in out
    assert cli.main(["gate", "grind", "5h=", "week="]) == 0
    assert "no reserves" in _no_bare(capsys.readouterr().out)
    assert cli.main(["--json", "new", "w", "-a", "shell", "-d", str(tmp_path), "--unattended"]) == 0
    rec = json.loads(capsys.readouterr().out)
    assert (rec["pause_prompt"], rec["resume_prompt"]) == (teams.PAUSE_PROMPT, teams.RESUME_PROMPT)
    monkeypatch.setenv("SHIFTLEAD_SESSION", rec["id"])
    assert cli.main(["gate", "grind", "5h=30"]) != 0
    assert "a person's own" in capsys.readouterr().err
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["kill", rec["id"]]) == 0


def test_ao_schedule_names_a_login_for_a_switched_team_and_a_profile_for_any_other(
    subprocess_agent, tmp_path, capsys, monkeypatch
):
    """Design §4.7, §4.9d *When it runs* (TD-2091): `--login` for a switched team, none meaning its first; `--profile`
    refused there, and `--login` refused for a team not switched."""
    from sessionorc import paths
    from sessionorc import settings as settings_mod

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    (paths.home() / "org.yml").write_text(
        f"projects:\n  ao: {{repos: {{ao: {{kmaster: {tmp_path}}}}}}}\n"
        "teams:\n  ao-grind:\n    repo: ao\n    manager: {role: manager, name: m}\n"
        "    members: [{role: grinder, name: g}]\n"
    )
    (paths.home() / "settings.yml").write_text(
        "teams:\n  solo: {repo: ao, flow: build, logins: ['claude:a', 'claude:b']}\n"
    )
    assert cli.main(["schedule", "solo", "reset", "--login", "claude:b", "--window", "week"]) == 0
    capsys.readouterr()
    rule = settings_mod.teams(settings_mod.load())["solo"]["schedule"]
    assert rule == {"start": "reset", "login": "claude:b", "window": "week"}
    assert cli.main(["schedule", "solo", "reset", "--window", "week"]) == 0
    capsys.readouterr()
    assert settings_mod.teams(settings_mod.load())["solo"]["schedule"] == {"start": "reset", "window": "week"}
    assert cli.main(["schedule", "solo", "reset", "--profile", "grind", "--window", "week"]) != 0
    assert "names a login" in capsys.readouterr().err
    assert cli.main(["schedule", "solo", "reset", "--login", "claude:z", "--window", "week"]) != 0
    assert "not in solo's logins" in capsys.readouterr().err
    assert cli.main(["schedule", "ao-grind", "reset", "--login", "claude:a", "--window", "week"]) != 0
    assert "names a profile" in capsys.readouterr().err
    assert cli.main(["schedule", "solo", "off"]) == 0
    assert "schedule" not in settings_mod.teams(settings_mod.load())["solo"]
    (paths.home() / "settings.yml").unlink()  # the agent fixture's home is shared with the next test


def test_ao_schedule_sets_lists_clears_and_is_a_persons(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-133 slice 2 end to end (design §4.7 `ao schedule`, §6 *Schedule*): every defined team listed
    with its rule or *no schedule*, a rule written to `teams.<team>.schedule` through `set_settings`, a
    team the org does not define refused naming the defined ones, `off` clearing it, and a session's
    `ao schedule … reset` refused by the host agent."""
    from sessionorc import paths

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    (paths.home() / "org.yml").write_text(
        f"projects:\n  ao: {{repos: {{ao: {{kmaster: {tmp_path}}}}}}}\n"
        "teams:\n  ao-grind:\n    repo: ao\n    manager: {role: manager, name: m}\n"
        "    members: [{role: grinder, name: g}]\n"
    )
    assert cli.main(["schedule"]) == 0
    assert capsys.readouterr().out == "ao-grind · no schedule\n"
    assert cli.main(["schedule", "nope", "reset", "--profile", "grind", "--window", "week"]) != 0
    assert "no team 'nope': the org defines ao-grind" in capsys.readouterr().err
    assert cli.main(["schedule", "ao-grind", "reset", "--profile", "grind"]) != 0
    assert "needs --profile and --window" in capsys.readouterr().err
    assert cli.main(["schedule", "ao-grind"]) != 0
    assert "ao schedule <team> reset" in capsys.readouterr().err
    assert cli.main(["schedule", "ao-grind", "reset", "--profile", "grind", "--window", "week"]) == 0
    out = capsys.readouterr().out
    assert (
        out.startswith("ao-grind · starts at the reset of grind's week — no reading of it yet") and "not checked" in out
    )
    assert cli.main(["--json", "settings"]) == 0
    got = json.loads(capsys.readouterr().out)["teams"]["ao-grind"]
    assert got["schedule"] == {"start": "reset", "profile": "grind", "window": "week"} and got["starts"] == {"at": None}
    assert cli.main(["schedule"]) == 0
    assert capsys.readouterr().out == "ao-grind · starts at the reset of grind's week — no reading of it yet\n"
    assert cli.main(["settings"]) == 0
    assert (
        "ao-grind: no stop time · no reserve priority · starts at the reset of grind's week" in capsys.readouterr().out
    )
    assert cli.main(["--json", "new", "w", "-a", "shell", "-d", str(tmp_path), "--unattended"]) == 0
    rec = json.loads(capsys.readouterr().out)
    monkeypatch.setenv("SHIFTLEAD_SESSION", rec["id"])
    assert cli.main(["schedule", "ao-grind", "off"]) != 0
    assert "a person's own" in capsys.readouterr().err
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    assert cli.main(["schedule", "ao-grind", "off"]) == 0
    assert capsys.readouterr().out == "ao-grind · no schedule\n"
    assert cli.main(["kill", rec["id"]]) == 0


def test_ao_schedule_says_the_instant_in_the_readers_clock_and_a_held_start(monkeypatch, capsys):
    """TD-1348 (design §4.7 `ao schedule`, §6 *Schedule*): a rule with a reading says its instant as
    *Thu 07:00* in the reader's clock, *(held for a node's link)* while a passed reset waits, and an
    instant it cannot parse as given. The listing prints each team's words."""
    if not hasattr(time, "tzset"):
        pytest.skip("no tzset on this platform")
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    try:
        rule = {"start": "reset", "profile": "grind", "window": "week"}
        head = "starts at the reset of grind's week"
        at = "2026-11-05T14:00:00Z"  # a Thursday, 07:00 in Denver (MST)
        assert cli._schedule_words({"schedule": rule, "starts": {"at": at}}) == f"{head} — Thu 07:00"
        assert (
            cli._schedule_words({"schedule": rule, "starts": {"at": at, "held": True}})
            == f"{head} — Thu 07:00 (held for a node's link)"
        )
        from shiftlead.ui import uiconf

        for held, why in (("branch", "the shiftlead/state branch"), ("check", "the check of another machine")):
            got = cli._schedule_words({"schedule": rule, "starts": {"at": at, "held": held}})
            assert got == f"{head} — Thu 07:00 (held for {why})"
            assert uiconf.held_words(held) == f"held for {why}"
        assert cli._schedule_words({"schedule": rule, "starts": {"at": "soon"}}) == f"{head} — soon"
        rows = [
            {"team": "ao-grind", "schedule": rule, "starts": {"at": at, "held": True}},
            {"team": "dc-grind", "schedule": None},
        ]
        monkeypatch.setattr(cli, "call_sync", lambda method, **kw: {"teams": {r["team"]: r for r in rows}})
        monkeypatch.setattr(cli, "_org_here", lambda: (_ for _ in ()).throw(OSError("no org here")))
        assert cli.main(["schedule"]) == 0
        assert capsys.readouterr().out == (
            f"ao-grind · {head} — Thu 07:00 (held for a node's link)\ndc-grind · no schedule\n"
        )
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.first_shape
def test_ao_team_until_and_reserve_and_ao_settings(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-146 slice 3 end to end (design §4.7): `ao team until` and `ao team reserve` write
    `teams.<team>` through `set_settings`, a team the org does not define is refused naming the
    defined ones, `ao settings` prints each key with what it makes, and `--where` names the files."""
    from sessionorc import paths

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    (paths.home() / "org.yml").write_text(
        f"projects:\n  ao: {{repos: {{ao: {{kmaster: {tmp_path}}}}}}}\n"
        "teams:\n  ao-grind:\n    repo: ao\n    manager: {role: manager, name: m}\n"
        "    members: [{role: grinder, name: g}]\n"
    )
    assert cli.main(["team", "until", "nope", "+2h"]) != 0
    assert "no team 'nope': the org defines ao-grind" in capsys.readouterr().err
    assert cli.main(["team", "until", "ao-grind", "+2h"]) == 0
    assert capsys.readouterr().out.startswith("ao-grind: members stop ")
    assert cli.main(["team", "reserve", "ao-grind", "10"]) == 0
    assert "reserve priority +10" in capsys.readouterr().out
    assert cli.main(["settings"]) == 0
    out = capsys.readouterr().out
    assert "teams:\n  ao-grind: members stop " in out and "reserve priority +10" in out
    assert "open_in: vscode (default)" in out and "every repo promotes by hand" in out
    assert cli.main(["--json", "settings"]) == 0
    assert json.loads(capsys.readouterr().out)["teams"]["ao-grind"]["reserve"] == 10
    assert cli.main(["team", "until", "ao-grind", "--clear"]) == 0
    assert cli.main(["team", "reserve", "ao-grind", "0"]) == 0
    assert "no stop time · no reserve priority" in capsys.readouterr().out.splitlines()[-1]
    # `ao team on-work` (§6 rule 8, TD-227 slice 3): the key written, said in the page's words
    assert cli.main(["team", "on-work", "nope", "start"]) != 0
    assert "no team 'nope'" in capsys.readouterr().err
    assert cli.main(["team", "on-work", "ao-grind", "start"]) == 0
    assert capsys.readouterr().out.strip().endswith("when work appears: start the team")
    assert cli.main(["--json", "settings"]) == 0
    assert json.loads(capsys.readouterr().out)["teams"]["ao-grind"] == {"on_work": "start"}
    with pytest.raises(SystemExit):
        cli.main(["team", "on-work", "ao-grind", "maybe"])
    capsys.readouterr()
    assert cli.main(["team", "on-work", "ao-grind", "ask"]) == 0
    assert "when work appears: ask me" in capsys.readouterr().out
    # `ao team balance` (§6 *Balance*, TD-239 slice 4): a line not named is left as it was
    assert cli.main(["team", "balance", "nope", "--prs", "8"]) != 0
    assert "no team 'nope'" in capsys.readouterr().err
    assert cli.main(["team", "balance", "ao-grind"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("ao-grind: no balance line") and "no live member" in out
    assert "  reader's queue: nothing waiting (no line)" in out and "over its line" not in out
    assert cli.main(["team", "balance", "ao-grind", "--prs", "8", "--review", "on"]) == 0
    assert capsys.readouterr().out.startswith("ao-grind: balance prs 8, review\n")
    assert cli.main(["team", "balance", "ao-grind", "--oldest", "2d", "--review", "off"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("ao-grind: balance prs 8, oldest 2d\n") and "(line 2d)" in out
    assert cli.main(["--json", "team", "balance", "ao-grind"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["balance"] == {"prs": 8, "oldest": "2d"} and got["mark"] is None and got["now"]["members"] == 0
    assert cli.main(["settings"]) == 0
    assert "balance prs 8, oldest 2d" in capsys.readouterr().out
    assert cli.main(["team", "balance", "ao-grind", "--oldest", "soon"]) != 0  # the home's parser refuses it
    assert "balance.oldest is a duration" in capsys.readouterr().err
    assert cli.main(["team", "balance", "ao-grind", "--clear", "--prs", "3"]) != 0
    capsys.readouterr()
    assert cli.main(["team", "balance", "ao-grind", "--clear"]) == 0
    assert capsys.readouterr().out.startswith("ao-grind: no balance line")
    assert cli.main(["team", "balance", "ao-grind", "--review", "off"]) != 0  # nothing would be left
    assert "leaves ao-grind no line" in capsys.readouterr().err
    assert cli.main(["settings", "--where"]) == 0
    where = capsys.readouterr().out
    assert "settings.yml" in where and "at the host agent's start" in where and "ao service install" in where


@pytest.mark.unit
def test_status_v_marks_a_pr_that_is_no_longer_open_and_never_guesses(tmp_path, monkeypatch, capsys):
    """Design §4.7 `ao status -v`, §4.5a card **report line** → **the PR's mark** (TD-182, built by
    TD-193): the home's repo readings are read once per call, and a PR they hold as merged carries
    the word; the read refused (a node offline), the line is printed unmarked. `--json` is the
    records as they are."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(cli.hosts, "is_node", lambda: False)
    rec = {
        "id": "ao-x-g",
        "name": "g",
        "state": "exited",
        "confidence": "hook",
        "since": "2026-09-27T10:00:00Z",
        "adapter": "shell",
        "repo": str(tmp_path / "r"),
        "progress": [{"ref": "TD-066", "status": "done", "pr": 158, "source": "declared"}],
    }
    reading = {"prs": {"open": [], "recent": [{"number": 158, "state": "merged"}]}}
    calls: list[str] = []

    def fake(method, **params):
        calls.append(method)
        if method == "list":
            return [rec]
        if method == "repos":
            if refused:
                raise AgentError("repos: the home is not in reach")
            return {str(tmp_path / "r"): reading}
        raise AgentError(f"unknown method {method}")

    monkeypatch.setattr(cli, "call_sync", fake)
    refused = False
    assert cli.main(["status", "-v"]) == 0
    assert "report: TD-066 → #158 merged · 1/1 done" in capsys.readouterr().out
    assert calls.count("repos") == 1  # once per call, not per record
    refused = True
    assert cli.main(["status", "-v"]) == 0
    assert "report: TD-066 → #158 · 1/1 done" in capsys.readouterr().out  # unmarked, never guessed
    assert cli.main(["--json", "status"]) == 0
    assert json.loads(capsys.readouterr().out) == [rec]


def test_status_v_says_a_brief_changed_with_its_files(tmp_path, monkeypatch, capsys):
    """Design §4.5a **brief changed**, §6 rule 7 (TD-217 slice 3): `ao status -v` prints
    `brief: changed <when> (<files>)`, and `--json` carries the field as it is."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(cli.hosts, "is_node", lambda: False)
    rec = {
        "id": "ao-x-m",
        "name": "m",
        "state": "idle",
        "confidence": "hook",
        "since": "2026-09-27T10:00:00Z",
        "adapter": "shell",
        "brief_changed": {"at": "2026-09-27T10:00:00Z", "paths": ["/r/docs/briefs/m.md", "/v/briefs/manager.md"]},
    }

    def fake(method, **params):
        if method == "list":
            return [rec]
        raise AgentError(f"unknown method {method}")

    monkeypatch.setattr(cli, "call_sync", fake)
    assert cli.main(["status", "-v"]) == 0
    assert re.search(r"brief:  changed \S+ ago \(m\.md, manager\.md\)", capsys.readouterr().out)
    assert cli.main(["--json", "status"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["brief_changed"] == rec["brief_changed"]


def test_ao_restart_prints_the_new_records_line_and_a_refusal_in_the_agents_words(monkeypatch, capsys):
    """TD-250 slice 3 (design §4.7 `ao restart <session>`, §6 rule 2 *A person's restart*): the
    `restart` RPC from a terminal — the reply printed as `ao status` prints a record, a refusal the
    host agent's own sentence and exit 1 — and the manager's board line names the press."""
    new = {
        "id": "ao-x-w",
        "name": "w",
        "state": "working",
        "confidence": "hook",
        "since": "2026-10-01T10:00:00Z",
        "adapter": "claude-code",
        "unattended": True,
        "restarts": [{"at": "2026-10-01T10:00:00Z", "why": "person"}],
    }
    calls = []

    def fake(method, **params):
        calls.append((method, params))
        if method == "list":
            return [new]
        if params["id"] == "ao-x-dirty":
            raise AgentError("w has work left: 2 uncommitted")
        return new

    monkeypatch.setattr(cli, "call_sync", fake)
    assert cli.main(["restart", "ao-x-w"]) == 0
    assert calls == [("restart", {"id": "ao-x-w"})]
    out = capsys.readouterr().out
    assert re.fullmatch(r"ao-x-w  working\s+\S+  claude-code \[unattended\]\n", out)
    assert cli.main(["status"]) == 0
    assert out.split() == capsys.readouterr().out.split(), "the line `ao status` prints for it"
    assert cli.main(["--json", "restart", "ao-x-w"]) == 0
    assert json.loads(capsys.readouterr().out)["restarts"][0]["why"] == "person"
    assert cli.main(["restart", "ao-x-dirty"]) == 1
    assert "w has work left: 2 uncommitted" in capsys.readouterr().err
    # a seat at its fill ceiling comes back as itself, cleared (§4.7, TD-1429)
    seat = {**new, "id": "ao-x-tl", "name": "tl", "state": "closed", "seat": {"trigger": "asks"}}
    monkeypatch.setattr(cli, "call_sync", lambda method, **params: seat)
    assert cli.main(["restart", "ao-x-tl"]) == 0
    assert capsys.readouterr().out == "tl · fills exhausted cleared — rule 3 fills it when it is due\n"
    manager = old_brief(pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/manager.md")
    assert "on the board once — the person's press is its restart row's Restart, or `ao restart <id>`." in manager


def test_the_presets_say_what_over_its_line_means():
    """TD-239 slice 5 (design §6 *Balance*): a worker refused *over its line* takes nothing new, ends
    its turn and never declares `none`; the manager logs one line and treats nobody as crashed."""
    briefs = pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs"
    grinder = (briefs / "grinder.md").read_text()
    assert "**Over its line** (design §6 *Balance*)" in grinder and "`--force` does not pass it" in grinder
    assert "a branch cut for a new entry is no way round it" in grinder and "Never declare `none` on it" in grinder
    assert grinder.index("A claim is a lease") < grinder.index("**Over its line**") < grinder.index("**Out of work**")
    hunter = (briefs / "hunter.md").read_text()
    assert "**Over its line** (design §6 *Balance*)" in hunter and "Never declare `none` on it" in hunter
    assert "over its line" not in (briefs / "auditor.md").read_text().lower()  # a seat is never refused
    manager = (briefs / "manager.md").read_text()
    assert "**A team over its line** (design §6 *Balance*) is neither crashed nor finished" in manager
    assert "one line in your round log" in manager and "do not restart or wind them down" in manager


def test_the_briefs_send_another_repos_work_to_its_question_seat():
    """TD-1544 (design §4.7 *Entries*): work a session meets in another repo goes by `ao td add --repo`,
    and a board `act` line only where that repo has no question seat, its text naming the cause."""
    root = pathlib.Path(__file__).parents[1]
    for name in ("grinder.md", "designer.md", "manager.md"):
        brief = old_brief(root / "src/shiftlead/briefs" / name)
        assert "**Work you meet in another repo** is that repo's" in brief, name
        assert '`ao td add --repo <repo> "<what, and why>"`' in brief, name
        assert (
            "refused *<repo> has no question seat* (or *no registered repo <repo>*) write an `act` line on {board}"
            in brief
        ), name
        assert "*<repo> has no question seat, so no session here can file it*" in brief, name
    design = old_brief(root / "docs/design/4.7-cli.md")
    assert "**Work a session meets in another repo goes this way** (TD-1544)" in design


def test_status_v_says_what_a_close_did_with_the_worktree(monkeypatch, capsys):
    """design §4.1 *Kept, and said* (TD-979): `ao status -v` prints a closed record's `worktree_kept`,
    `worktree_reaped_at` and `branch_kept` in the Session card's words, and the branches it deleted."""
    at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)).isoformat()

    def rec(sid, **kw):
        return {"id": sid, "name": sid, "state": "closed", "confidence": "hook", "since": at, "adapter": "shell", **kw}

    records = [
        rec("ao-r-k", worktree_kept="2 uncommitted"),
        rec("ao-r-r", worktree_reaped_at=at, branches_deleted=["r", "topic"]),
        rec("ao-r-b", worktree_reaped_at=at, branch_kept={"b": "1 commit never on origin"}),
        rec("ao-r-n"),
    ]
    monkeypatch.setattr(cli, "call_sync", lambda method, **_: records if method == "list" else {})
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    assert "worktree: kept — 2 uncommitted" in out and "worktree: reaped · deleted r, topic" in out
    assert "worktree: reaped — branch kept, 1 commit never on origin" in out
    assert out.count("worktree:") == 3


def test_status_v_says_who_closed_a_record_in_the_cards_words(monkeypatch, capsys):
    """design §4.7 (TD-262, built by TD-265): `ao status -v` prints a closed record's closer in the
    card's words — one function, `ending.closer_words`, for both — and a session by its name."""
    at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)).isoformat()

    def rec(sid, name, **kw):
        base = {"id": sid, "name": name, "state": "closed", "confidence": "hook", "since": at, "adapter": "shell"}
        return {**base, "closed_at": at, **kw}

    records = [
        rec("ao-r-manager-1", "manager-1", closer={"by": "ao-r-manager-1", "at": at}),
        rec("ao-r-grinder-1", "grinder-1", closer={"by": "ao-r-manager-1", "at": at}),
        rec("ao-r-grinder-2", "grinder-2", closer={"by": "tick", "why": "finished", "at": at}),
        rec("ao-r-old", "old"),
        {**rec("ao-r-live", "live"), "state": "idle", "closer": None},
    ]
    monkeypatch.setattr(cli, "call_sync", lambda method, **_: records if method == "list" else {})
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    assert "closed itself 5m ago" in out and "closed by manager-1 5m ago" in out
    assert "closed by the tick · team finished 5m ago" in out
    assert re.search(r"^\s+closed 5m ago$", out, re.M)  # no closer: bare *closed*
    assert len(re.findall(r"^\s+closed.* ago$", out, re.M)) == 4  # the idle record has no such line


def test_status_v_says_a_records_restarts_and_the_caches_in_its_words(monkeypatch, capsys):
    """design §4.7 and §4.10 *A lapsed cache is started again, not rung* (TD-467): `ao status -v` prints
    the record's `restarts`, newest first — the doorbell's as *cache lapsed · idle 5h · 191k* — three of
    them and *+n earlier*; and a record the cache restart closed reads *closed by the tick · cache lapsed*."""
    now = datetime.datetime.now(datetime.UTC)
    at = (now - datetime.timedelta(minutes=5)).isoformat()
    older = (now - datetime.timedelta(hours=3)).isoformat()
    base = {"confidence": "hook", "since": at, "adapter": "shell"}
    restarts = [
        {"at": older, "why": "start"},
        {"at": older, "why": "brief"},
        {"at": older, "why": "cache", "idle": 2.4, "context": 150_000, "error": "close: gone"},
        {"at": older, "why": "person"},
        {"at": at, "why": "cache", "idle": 5.4, "context": 191_000},
    ]
    records = [
        {**base, "id": "ao-r-g", "name": "g", "state": "idle", "restarts": restarts},
        {
            **base,
            "id": "ao-r-c",
            "name": "c",
            "state": "closed",
            "closed_at": at,
            "closer": {"by": "tick", "why": "cache", "at": at},
        },
        {**base, "id": "ao-r-n", "name": "n", "state": "idle", "restarts": []},
    ]
    monkeypatch.setattr(cli, "call_sync", lambda method, **_: records if method == "list" else {})
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    lines = [ln.strip() for ln in out.splitlines() if "restarts:" in ln]
    assert lines == [
        "restarts: cache lapsed · idle 5h · 191k, 5m ago; person, 3h ago; cache lapsed · idle 2h · 150k · failed, "
        "3h ago; +2 earlier"
    ]  # the record with none prints no line
    assert "closed by the tick · cache lapsed 5m ago" in out


def test_a_malformed_restarts_field_reads_as_words_and_never_raises():
    """`restart_words` leaves a malformed field out and `restarts_line` skips what is not an entry
    (TD-486): a record from a node older than the field, or a hand-repaired one, never crashes
    `ao status -v`."""
    from shiftlead.ending import restart_words

    for idle in (True, float("nan"), float("inf"), "5", None):
        assert restart_words({"why": "cache", "idle": idle}) == "cache lapsed", idle
    for tokens in (True, "191k", 191.5):
        assert restart_words({"why": "cache", "context": tokens}) == "cache lapsed", tokens
    assert restart_words({"why": "cache", "idle": 5.4, "context": True}) == "cache lapsed · idle 5h"
    for restarts in (None, "cache", 3, {"why": "cache"}, [], ["cache", 7, None]):
        assert cli.restarts_line(restarts) == "", restarts
    assert cli.restarts_line(["x", {"why": "brief changed"}, None]) == "brief changed"


def test_status_v_says_what_a_session_waits_on_on_its_declarations_line(monkeypatch, capsys):
    """§4.5a **waiting** mark (TD-274): `ao status -v` prints the wait on the declaration's line, or on
    a line of its own where the session declared nothing, from the home's `host` reading."""
    at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)).isoformat()
    base = {"state": "idle", "confidence": "hook", "since": at, "adapter": "shell"}
    records = [
        {**base, "id": "ao-r-d", "name": "d", "out_of_work": {"at": at, "why": "nothing pickable"}},
        {**base, "id": "ao-r-g", "name": "g"},
        {**base, "id": "ao-r-x", "name": "x"},
    ]
    waiting = {"ao-r-d": [{"id": "m-1", "ref": "TD-222", "bound": None}], "ao-r-g": [{"id": "m-2", "ref": "#9"}]}

    def call(method, **_):
        return records if method == "list" else {"waiting": waiting} if method == "host" else {}

    monkeypatch.setattr(cli, "call_sync", call)
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    assert "out of work 5m · waiting on you: TD-222: nothing pickable" in out
    assert re.search(r"^\s+waiting on you: #9$", out, re.M)
    assert out.count("waiting on you") == 2


def test_a_shot_path_is_sent_relative_to_its_repo(tmp_path, monkeypatch):
    """Design §4.10 *A look* (TD-292): `ao msg --shot` sends a screenshot in this checkout as the
    repo-relative path the page finds on origin's default, however it was typed; a path that names
    no file here goes as given, for the host agent to refuse or keep."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    shots = tmp_path / "docs" / "mockups" / "reviews"
    shots.mkdir(parents=True)
    (shots / "2026-10-03-td292-row.png").write_bytes(b"\x89PNG")
    want = "docs/mockups/reviews/2026-10-03-td292-row.png"
    assert cli._shot_path(str(shots / "2026-10-03-td292-row.png")) == want
    monkeypatch.chdir(shots)
    assert cli._shot_path("2026-10-03-td292-row.png") == want
    assert cli._shot_path("docs/mockups/reviews/elsewhere.png") == "docs/mockups/reviews/elsewhere.png"
    args = cli.build_parser().parse_args(["msg", "--kind", "ask", "--shot", "a.png", "--shot", "b.png", "person", "x"])
    assert args.shot == ["a.png", "b.png"]


def test_the_grinder_preset_takes_a_decided_board_line_first_with_its_four_outcomes():
    """TD-384 slice 3 (design §4.9a *What a session does with a decided line*): the work order is
    claimed as `board:<key>` before any entry, ends one of four ways in a PR that closes the line, and
    an unclaimed one keeps the lane from out of work."""
    text = old_brief(pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/grinder.md")
    assert "A decided board line comes next" in text and "Take it before every other order and any entry" in text
    # the pick order (§4.4 *A filing PR nobody holds is a work order*, TD-1854): sync, board, red/lift/sweep, filing
    order = "sync orders, decided board lines, red, lifts and sweep orders, filing orders, then the lane's entries"
    assert order in text and "lists no `pr:<n>` order nobody holds (a sync, red, lifts, sweep or filing PR's)" in text
    assert "`ao progress claim board:<key>`" in text and "`ao progress done board:<key> --pr <n>`" in text
    for outcome in (
        "needs nothing but the line closed",
        "is your own work",
        "is someone else's",
        "asks the person something back",
    ):
        assert f"**the answer {outcome}**" in text, outcome
    done = re.search(r"`(ao board edit done [^`]*)`", text).group(1)  # TD-588: no repo's script
    assert all(f in done for f in ("--key board:<key>", "--why")) and "--line" not in done  # TD-2316
    assert "the board holds no decided line your lane takes that nobody has claimed" in text
    # TD-1705 step 5: a design's answer reaching a grinder is a Go done or a round carried, never dropped
    assert "**A design's answer**" in text and "never dropping it as not your own" in text
    assert "`Kind: design-first`, `Owner: designer` entry `Part of` the design" in text


def test_designer_template_takes_a_designs_answer():
    """TD-1705 step 5 (design §4.9a *A design's answer*): the shipped designer brief names a design's answer
    among its work orders as its own: Go in one PR, a round or a Hold filed and carried before the round."""
    text = old_brief(pathlib.Path(__file__).parents[1] / "src/shiftlead/briefs/designer.md")
    assert "**A design's answer** among your work orders" in text
    assert "close the line `--carried-to` it in a ledger PR of its own before the round" in text


def test_msg_addresses_a_team_or_a_repo(monkeypatch, capsys):
    """`ao msg --team <t>` / `--repo <r>` (design §4.10 *A team or a repo as the address*, TD-1000 slice 2):
    sent as `team` / `repo` in place of `to`, an `ask` unless a kind is given, the text the only word;
    a bare name that resolves to no session points at the two."""
    sent = []

    def fake(method, **params):
        if method == "list":
            return []
        sent.append(params)
        return {"entry": {"id": "m-1", "kind": params.get("kind")}, "delivered": ["ao-seat"]}

    monkeypatch.setattr(cli, "call_sync", fake)
    assert cli.main(["msg", "--team", "samscrape-grind", "may we file an entry?"]) == 0
    assert (sent[-1]["team"], sent[-1]["to"], sent[-1]["kind"]) == ("samscrape-grind", None, "ask")
    assert cli.main(["msg", "q?", "--repo", "samscrape"]) == 0
    assert (sent[-1]["repo"], sent[-1]["text"], sent[-1]["kind"]) == ("samscrape", "q?", "ask")
    assert cli.main(["msg", "--repo", "samscrape", "--kind", "note", "fyi"]) == 0
    assert sent[-1]["kind"] == "note"
    n = len(sent)
    assert cli.main(["msg", "ao-x", "--team", "t", "q"]) == 2
    assert "the text is the only word" in capsys.readouterr().err
    assert cli.main(["msg", "--team", "t", "--repo", "r", "q"]) == 2
    assert "--team or --repo, not both" in capsys.readouterr().err
    for extra in (["--reply-to", "m-2"], ["--reply-to", "m-2", "--pick", "1"], ["--pass-up", "m-2"]):
        assert cli.main(["msg", "--team", "t", "q", *extra]) == 2
        assert "not with --reply-to, --pick or --pass-up" in capsys.readouterr().err
    assert len(sent) == n
    assert cli.main(["msg", "nosuch", "x"]) == 1
    assert "no session named nosuch here" in (err := capsys.readouterr().err) and "`--team` or `--repo`" in err


@pytest.mark.unit
def test_status_says_working_for_an_idle_record_working_on_its_own():
    """§4.2 *Working on its own*, §4.7 (TD-1147): `ao status` prints an `idle` record with a live background
    shell or live subagents *working*, the card's ending after the mode, whether or not the home reads a wait
    (§4.2 *One order*, TD-1227); with neither, or something pending, the raw state stands — and the record
    itself stays `idle`."""
    from sessionorc.models import Session

    base = Session(id="ao-x", name="x", kind="interactive", dir="/tmp", adapter="claude-code", state="idle").view()
    shell = {"cmd": "timeout 1500 python3 files/scripts/precheck.py --pr 414", "since": "2026-10-27T10:00:00Z"}
    on_shell = {**base, "unattended": True, "shells": [shell], "shells_live": True}
    line = cli.status_line(on_shell)
    assert re.search(r"  working\s.*claude-code \[unattended\] · 1 shell$", line), line
    on_subs = {**base, "subagents": 2, "subagents_live": True}
    assert re.search(r"  working\s.*claude-code · 2 subagents$", line := cli.status_line(on_subs)), line
    for rec in (
        base,
        {**base, "subagents": 2, "subagents_live": False},
        {**base, "shells": [], "shells_live": True},  # a flag over no shell to name (TD-780)
        {**base, "shells": [shell], "shells_live": False},
    ):
        assert re.search(r"  idle\s", line := cli.status_line(rec)) and "·" not in line, (rec, line)
    assert "  working " in cli.status_line(on_shell, waiting=True)  # own work wins over a wait, as on the card
    assert "  idle " in cli.status_line(base, waiting=True)
    pending = {**on_shell, "pending": {"kind": "permission", "text": "Bash"}}
    assert "working" not in cli.status_line(pending)
    assert on_shell["state"] == base["state"] == "idle"


def test_status_v_ranks_own_work_with_the_working_whether_or_not_it_waits(monkeypatch, capsys):
    """§4.7 (TD-1147, TD-1151), §4.2 *One order* (TD-1227): `cmd_status` ranks an `idle` record working on
    its own with the working, ahead of a plain idle one, and under `-v` a wait the home reads does not
    hide it: such a record reads *working* too, the wait on its own line."""
    at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)).isoformat()
    base = {"state": "idle", "confidence": "hook", "since": at, "adapter": "claude-code"}
    shell = {"shells": [{"cmd": "timeout 1500 gh pr checks 9 --watch", "since": at}], "shells_live": True}
    records = [
        {**base, "id": "ao-r-a", "name": "a"},  # plain idle
        {**base, "id": "ao-r-b", "name": "b", **shell},  # idle, working on its own
        {**base, "id": "ao-r-c", "name": "c", "state": "working"},
        {**base, "id": "ao-r-d", "name": "d", **shell},  # the same, but waiting on the person
    ]
    waiting = {"ao-r-d": [{"id": "m-1", "ref": "TD-222", "bound": None}]}

    def call(method, **_):
        return records if method == "list" else {"waiting": waiting} if method == "host" else {}

    monkeypatch.setattr(cli, "call_sync", call)
    assert cli.main(["status", "-v"]) == 0
    out = capsys.readouterr().out
    lines = {m.group(1): m.group(2) for m in re.finditer(r"^(ao-r-\w)\s+(\w+)", out, re.M)}
    assert list(lines) == ["ao-r-b", "ao-r-c", "ao-r-d", "ao-r-a"], lines
    assert lines == {"ao-r-b": "working", "ao-r-c": "working", "ao-r-a": "idle", "ao-r-d": "working"}
    assert "TD-222" in out.split("ao-r-d", 1)[1], "the wait is still printed under -v"


def _shot_repo(tmp_path):
    """A checkout with a bare `origin`, `main` pushed, and a feature branch tracking `origin/feat`."""

    def git(*a, cwd=None):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main", *a],
            cwd=cwd or work, check=True, capture_output=True, text=True,
        ).stdout.strip()  # fmt: skip

    bare, work = tmp_path / "origin.git", tmp_path / "work"
    git("init", "--bare", str(bare), cwd=tmp_path)
    git("clone", str(bare), str(work), cwd=tmp_path)
    reviews = work / "docs" / "mockups" / "reviews"
    reviews.mkdir(parents=True)
    (reviews / "row.png").write_bytes(b"\x89PNG one")
    git("add", "-A")
    git("commit", "-m", "one")
    git("push", "-q", "origin", "main")
    git("checkout", "-q", "-b", "feat")
    return git, work, reviews / "row.png"


def test_a_shot_is_sent_with_the_pushed_head_and_its_branch(tmp_path):
    """Design §4.10 *A look's shots are the pushed commit's* (TD-1303): `--shot` reads `HEAD` and its origin
    branch, and refuses an uncommitted shot, one that differs from `HEAD`, and an unpushed `HEAD`."""
    git, work, shot = _shot_repo(tmp_path)
    new = shot.parent / "new.png"
    new.write_bytes(b"\x89PNG new")
    with pytest.raises(ValueError, match=r"^new.png is not committed at HEAD: commit it and push, then send$"):
        cli._shot_commit([str(new)])
    git("add", "-A")
    git("commit", "-m", "two")
    new.write_bytes(b"\x89PNG changed")
    with pytest.raises(ValueError, match=r"^new.png differs from HEAD: commit it and push, then send$"):
        cli._shot_commit([str(new)])
    git("checkout", "--", str(new))
    with pytest.raises(ValueError, match=r"^HEAD is not pushed: push feat, or fetch if it was merged, then send$"):
        cli._shot_commit([str(new), str(shot)])
    git("push", "-q", "-u", "origin", "feat:feat-remote")  # an upstream of another name: its name is sent
    head = git("rev-parse", "HEAD")
    assert cli._shot_commit([str(new), str(shot)]) == (head, "feat-remote")
    git("checkout", "-q", "--detach")  # a detached HEAD an origin ref contains: no branch
    assert cli._shot_commit([str(new)]) == (head, "")
    git("commit", "-q", "--allow-empty", "-m", "three")
    with pytest.raises(ValueError, match=r"^HEAD is not pushed: check out a branch and push it, then send$"):
        cli._shot_commit([str(new)])
    assert cli._shot_commit([str(tmp_path / "nowhere.png")]) is None, "no file: the host agent refuses it"


def test_a_look_after_the_squash_is_sent_with_the_default_branch_s_commit(tmp_path):
    """Design §4.10 *A look after the merge*: a `HEAD` no origin ref holds, whose every shot
    `origin/<default>` holds as the same blob, is sent with `origin/<default>`'s sha and no branch; a shot
    the default holds otherwise is refused as unpushed."""
    git, work, shot = _shot_repo(tmp_path)
    git("commit", "-q", "--allow-empty", "-m", "the branch's own")  # unpushed; the shot is main's blob
    main = git("rev-parse", "origin/main")
    assert cli._shot_commit([str(shot)]) == (main, "")
    shot.write_bytes(b"\x89PNG two")
    git("commit", "-q", "-am", "a changed shot")
    with pytest.raises(ValueError, match=r"^HEAD is not pushed: push feat"):
        cli._shot_commit([str(shot)])


def test_a_shot_s_branch_is_its_upstream_only_where_the_upstream_holds_head(tmp_path):
    """A branch cut from `origin/main` keeps `origin/main` as its upstream until pushed with `-u`: pushed
    under its own name, the look names that branch, never `main`, whose file is not the look's."""
    git, work, shot = _shot_repo(tmp_path)
    git("branch", "-q", "--set-upstream-to", "origin/main")
    git("commit", "-q", "--allow-empty", "-m", "the branch's own")
    git("push", "-q", "origin", "feat")
    assert cli._shot_commit([str(shot)]) == (git("rev-parse", "HEAD"), "feat")
    other = tmp_path / "elsewhere.png"
    other.write_bytes(b"\x89PNG")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.raises(ValueError, match=r"^elsewhere.png is not in .*: a look's shots are of one checkout$"):
        cli._shot_commit([str(shot), str(other)])


def test_ao_gate_says_a_mixed_accounts_profiles_disagree_and_ao_settings_skips_an_empty_account(capsys, monkeypatch):
    """TD-1636 (design §4.7 `ao gate`, §4.2a, TD-1610): an account whose profiles disagree on billing says so on its
    `ao gate` line, naming each profile's billing; `ao settings` prints only the accounts that hold a reserve or an
    amount, so an account with nothing set leaves no line in its `usage_gate:` block."""
    mixed = {
        "profiles": ["", "grind"],
        "billing": "mixed",
        "billings": {"": "subscription", "grind": "metered"},
        "reserves": {"5h": 30},
    }
    plain = {"profiles": ["ask"], "billing": "subscription", "reserves": {"5h": 20}}
    canned = {
        "gate": {"file": "settings.yml", "accounts": {"claude-code:paul": mixed, "claude-code:sam": plain}},
        "settings": {
            "file": "settings.yml",
            "usage_accounts": {"claude-code:empty": {"profiles": ["idle"]}, "claude-code:sam": plain},
            "teams": {},
        },
    }
    monkeypatch.setattr(cli, "call_sync", lambda method, **_: canned[method])
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    assert cli.main(["gate"]) == 0
    paul, sam = capsys.readouterr().out.splitlines()
    assert paul.endswith(
        " · its profiles disagree on billing ((default) subscription, grind metered): fix profiles.yml to set a reserve"
    )
    assert paul.startswith("claude-code:paul ((default), grind) · 5h 30")
    assert sam.startswith("claude-code:sam (ask) · 5h 20") and "disagree" not in sam
    assert cli.main(["settings"]) == 0
    out = capsys.readouterr().out
    block = out.split("usage_gate:\n", 1)[1].split("teams:\n", 1)[0]
    assert block.splitlines() == ["  " + cli._gate_account_line("claude-code:sam", plain)]
    assert "claude-code:empty" not in out


def test_a_switched_team_no_file_defines_takes_its_running_settings(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-2462 (design §4.7, §4.9d *Before and after the cut-over*): a team held in `settings.yml` alone — made by
    **+ New team**, or its repo block gone — is in no definition, yet `ao team until`, `reserve` and `balance` write
    its running settings and `ao team list` lists it; its balance numbers are its repo's, with no reader's-queue
    line, and `--review` is refused for it. A name neither holds is still refused, naming both."""
    from sessionorc import paths

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    (paths.home() / "org.yml").write_text(
        f"projects:\n  ao: {{repos: {{ao: {{kmaster: {tmp_path}}}}}}}\n"
        "teams:\n  ao-grind:\n    repo: ao\n    manager: {role: manager, name: m}\n"
        "    members: [{role: grinder, name: g}]\n"
    )
    settings_mod.save({"cut_over": "2026-11-30", "teams": {"sw": {"repo": "ao", "label": "Builders"}}})
    # the team's repo has a reading, three open PRs and a mark on `sw`, and the team has no live session: its
    # numbers are the repo's all the same (§6 *Balance*), and `ao team list` says its mark (§4.7)
    old = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=2)).isoformat()
    opened = [{"number": n, "created": old} for n in (1, 2, 3)]
    since = datetime.datetime.now(datetime.UTC).isoformat()
    mark = {"since": since, "crossed": [{"line": "prs", "value": 9, "limit": 8}]}
    reading = {str(tmp_path): {"name": "ao", "root": str(tmp_path), "prs": {"open": opened}, "balance": {"sw": mark}}}
    real = cli.call_sync
    monkeypatch.setattr(cli, "call_sync", lambda m, **kw: reading if m == "repos" else real(m, **kw))
    assert cli.main(["team", "until", "nope", "+2h"]) != 0
    assert "no team 'nope': the org defines ao-grind, sw" in capsys.readouterr().err
    assert cli.main(["team", "until", "sw", "+2h"]) == 0
    assert capsys.readouterr().out.startswith('sw (shown as "Builders"): members stop ')
    assert cli.main(["team", "reserve", "sw", "10"]) == 0
    assert "reserve priority +10" in capsys.readouterr().out
    held = settings_mod.load()["teams"]["sw"]
    assert held["reserve"] == 10 and held["until"] and held["repo"] == "ao" and held["label"] == "Builders"
    assert cli.main(["team", "balance", "sw", "--review", "on"]) != 0
    assert "sw is switched: it has no reader's-queue line" in capsys.readouterr().err
    assert cli.main(["team", "balance", "sw", "--prs", "8"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("sw: balance prs 8\n") and "  open PRs: 3 (line 8)\n" in out and "reader's queue" not in out
    assert "no live member" not in out  # a switched team's numbers are its repo's, live member or none
    assert "over its line since " in out
    assert cli.main(["--json", "team", "balance", "sw"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["balance"] == {"prs": 8} and got["now"]["members"] == 0
    assert got["now"]["prs"] == 3 and got["now"]["repos"] == [str(tmp_path)]
    assert cli.main(["team", "until", "sw", "--clear"]) == 0
    assert cli.main(["team", "reserve", "sw", "0"]) == 0
    assert "no stop time · no reserve priority" in capsys.readouterr().out.splitlines()[-1]
    # `ao team list`: the definition's row, then the switched team's, by its label, from the settings file
    assert cli.main(["team", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("ao-grind ")
    sw = next(x for x in lines if x.startswith("sw "))
    assert '(shown as "Builders")' in sw and "stopped" in sw and "repo: ao" in sw and "[settings.yml]" in sw
    assert "over its line since " in sw and "9 open PRs" in sw
    assert cli.main(["--json", "team", "list"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)["teams"]}
    assert rows["sw"]["switched"] is True and rows["sw"]["live"] == 0 and rows["sw"]["repo"] == "ao"
    assert rows["sw"]["balance"] == mark
    assert "switched" not in rows["ao-grind"]
    # with no balance line, the mark is not said, as `ao team balance` says none (§4.7)
    assert cli.main(["team", "balance", "sw", "--clear"]) == 0
    capsys.readouterr()
    assert cli.main(["--json", "team", "list"]) == 0
    assert {r["name"]: r for r in json.loads(capsys.readouterr().out)["teams"]}["sw"]["balance"] is None


def test_a_switched_team_a_file_still_defines_is_read_as_switched(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-2462 (design §4.7 `ao team balance`, §4.9d *Before and after the cut-over*): switched-ness is the settings',
    asked first, so a switched team that `org.yml` still defines reads its `repo`'s numbers with no live session,
    and has no reader's-queue line, so `--review` is refused for it; a team that is not switched keeps all three."""
    from sessionorc import paths

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    (paths.home() / "org.yml").write_text(
        f"projects:\n  ao: {{repos: {{ao: {{kmaster: {tmp_path}}}}}}}\n"
        "teams:\n"
        "  ao-grind:\n    repo: ao\n    manager: {role: manager, name: m}\n    members: [{role: grinder, name: g}]\n"
        "  ao-old:\n    repo: ao\n    manager: {role: manager, name: m2}\n    members: [{role: grinder, name: g2}]\n"
    )
    settings_mod.save({"cut_over": "2026-11-30", "teams": {"ao-grind": {"repo": "ao"}}})
    old = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=3)).isoformat()
    opened = [{"number": n, "created": old} for n in (1, 2)]
    reading = {str(tmp_path): {"name": "ao", "root": str(tmp_path), "prs": {"open": opened}}}
    real = cli.call_sync
    monkeypatch.setattr(cli, "call_sync", lambda m, **kw: reading if m == "repos" else real(m, **kw))
    assert cli.main(["team", "balance", "ao-grind", "--prs", "8", "--review", "on"]) != 0
    assert "ao-grind is switched: it has no reader's-queue line" in capsys.readouterr().err
    assert cli.main(["team", "balance", "ao-grind", "--prs", "8"]) == 0
    out = capsys.readouterr().out
    assert "  open PRs: 2 (line 8)\n" in out and "reader's queue" not in out and "no live member" not in out
    # a team that is not switched: read through its live members, with its reader's-queue line
    assert cli.main(["team", "balance", "ao-old", "--prs", "8", "--review", "on"]) == 0
    out = capsys.readouterr().out
    assert "no live member" in out and "open PRs: could not look" in out and "reader's queue" in out


def test_a_switched_team_drops_a_held_review_line_and_says_a_repo_with_no_reading(
    subprocess_agent, tmp_path, capsys, monkeypatch
):
    """TD-2705 (design §4.7 `ao team balance`, §6 *Balance*, §4.9d *Holds new work*): a switched team has no
    reader's-queue line, so a `review` key `settings.yml` still holds under its `balance` is neither printed nor
    written back; and where its repo has no reading here, the command says its numbers cannot be told."""
    from sessionorc import paths

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    (paths.home() / "org.yml").write_text(f"projects:\n  ao: {{repos: {{ao: {{kmaster: {tmp_path}}}}}}}\n")
    held = {"prs": 8, "review": True}
    settings_mod.save({"cut_over": "2026-11-30", "teams": {"sw": {"repo": "ao", "balance": held}}})
    reading: dict = {}  # no reading of any repo here
    real = cli.call_sync
    monkeypatch.setattr(cli, "call_sync", lambda m, **kw: reading if m == "repos" else real(m, **kw))
    assert cli.main(["team", "balance", "sw"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("sw: balance prs 8\n") and "review" not in out
    assert "  its repo ao has no reading here, so its numbers cannot be told\n" in out
    assert cli.main(["--json", "team", "balance", "sw"]) == 0
    assert json.loads(capsys.readouterr().out)["balance"] == {"prs": 8}
    # a line written is written without the held key
    assert cli.main(["team", "balance", "sw", "--oldest", "2d"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("sw: balance prs 8, oldest 2d\n") and "review" not in out
    assert settings_mod.load()["teams"]["sw"]["balance"] == {"prs": 8, "oldest": "2d"}
    # once its repo has a reading, the no-reading line goes
    reading[str(tmp_path)] = {"name": "ao", "root": str(tmp_path), "prs": {"open": []}}
    assert cli.main(["team", "balance", "sw"]) == 0
    assert "no reading here" not in capsys.readouterr().out


def test_a_refused_team_says_why_to_each_running_settings_verb(subprocess_agent, tmp_path, capsys, monkeypatch):
    """TD-2705 (design §4.7, §4.9 *Names are the org's*): a team two repos' files define, not switched, is refused
    by `ao team until`, `reserve` and `balance` with the org's reason, not as a team the org does not define."""
    from shiftlead import org as orgmod

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    why = "team 'twin' is defined twice — in a and in b — so neither starts"
    monkeypatch.setattr(cli, "_org_here", lambda: orgmod.Org(refused={"twin": why}))
    for argv in (["team", "until", "twin", "+2h"], ["team", "reserve", "twin", "10"], ["team", "balance", "twin"]):
        assert cli.main(argv) != 0, argv
        err = capsys.readouterr().err
        assert why in err and "no team" not in err, (argv, err)


def test_every_command_the_cli_sections_opening_names_parses():
    """TD-2466 (design §4.7): each `ao …` the opening lists as the alias's commands is one the parser takes."""
    root = pathlib.Path(__file__).parents[1]
    opening = (root / "docs/design/4.7-cli.md").read_text().split("a separate console-script", 1)[0]
    listed = re.findall(r"`ao ([^`]+)`", opening)
    assert len(listed) >= 5, listed
    subparsers = next(a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    for command in listed:
        verb, *rest = command.split()
        assert verb in subparsers.choices, command
        options = subparsers.choices[verb]._option_string_actions
        assert all(w in options for w in rest if w.startswith("-")), command


def test_the_repos_design_stage_rules_leave_rounds_and_the_merge_to_the_flow():
    """TD-2521 (design §4.9c *What ends a design's rounds, and what is far-reaching*, *The merge gate under a flow*):
    the repo's designer brief is a design stage's *This repo's rules*, which win over the stage brief, so it tells the
    session to run no review rounds, merge nothing and end only by `ao stage end`, and every design section it cites
    by name exists."""
    root = pathlib.Path(__file__).parents[1]
    text = (root / "docs/briefs/designer-ao-1.md").read_text(encoding="utf-8")
    for gone in (
        "review_stats.py",
        "--verdict",
        "the judge",
        "end-of-rounds item",
        "check_cadence.py",
        "ao pr held",
        "ao progress none",
        "fact-check-ao-1",
        "Your lane here",
        "Fable reads a design",
        "Who reviews a design",
        "merge only when",
    ):
        assert gone not in text, gone
    assert "ao stage end work-pushed" in text and "never merge" in text
    assert "your run ends with `ao stage end`, nothing else" in text
    # Each name is looked for under the section number it is cited with (`§4.9c` → `docs/design/4.9c-*.md`), so a
    # wrong number fails as a missing name does; `*A* and *B*` cites both under the one number.
    cited = [
        (number, name)
        for number, first, more in re.findall(
            r"design §([0-9][0-9a-z.]*)(?: screen \d+)? \*([^*]+)\*((?: and \*[^*]+\*)*)", text
        )
        for name in (first, *re.findall(r"\*([^*]+)\*", more))
    ]
    assert len(cited) >= 9, cited
    for number, name in cited:
        (section,) = (root / "docs/design").glob(f"{number}-*.md")
        assert f"**{name}" in section.read_text(encoding="utf-8"), (number, name)


def test_the_skills_worked_loop_starts_a_worker_it_may_drive():
    """TD-2829: *Shape of a worked loop* in `ao --skill` starts a worker, then sends to it and closes it. A record
    made without `--unattended` is interactive, out of every session's reach (design §9 invariant 5), so the
    example's own `ao send` and `ao close` would be refused. Its `ao new` line, parsed as `ao` parses it, asks for an
    unattended record."""
    import shlex

    skill = (pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "skill.md").read_text()
    block = skill.split("## Shape of a worked loop", 1)[1].split("```sh", 1)[1].split("```", 1)[0]
    new = re.search(r"\$\((ao new [^|)]*)", block)
    assert new, block
    args = cli.build_parser().parse_args(shlex.split(new.group(1))[1:])
    assert args.cmd == "new" and args.unattended
    assert 'ao send "$ID"' in block and 'ao close "$ID"' in block
