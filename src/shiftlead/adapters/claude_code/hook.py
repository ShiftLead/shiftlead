"""`shiftlead-hook`: the one command every Claude Code hook event runs (design §4.2).

Reads the hook payload on stdin, finds its shiftlead session in `SHIFTLEAD_SESSION`, and tells the
host agent what happened. A `PermissionRequest` blocks until the person answers from the UI or the
wait elapses, then prints the decision (or nothing, letting Claude Code draw its own dialog).
Every other event is fire-and-forget: socket first, `events/<session>.jsonl` if the agent is down.
An error in the reply is the agent answering — a refusal (design §4.8a) or a bug — and is never
queued: the tick applies the queue unjudged, so a queued refusal would be applied anyway (TD-115).
A `PreToolUse` of `Bash` whose command the kill guard refuses (`guard.py`, design §4.3) prints a `deny`
with its reason first, the hook's own decision, and is reported as any `PreToolUse` is. One that is a
foreground CI watch on the main thread (`wait_guard.py`) goes with `wait: true`, and is denied when the
reply says the record is unattended (`refuse_wait`, design §4.3 *A wait the guard refuses*).

With `--statusline` it is the session's status line instead (design §4.4 *A report*, TD-233): it
reports the account's limits the tool hands it as `usage_report`, keeps the context window and
tokens it reports for the adapter's `context` (TD-295), then runs the status line it
displaced and prints what that prints.

Always exits 0. A hook that fails would break the session it is watching.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import paths
from sessionorc.adapters import CAPTURE_ENV
from sessionorc.store import EventQueue
from shiftlead import wait_guard
from shiftlead.adapters.claude_code import (
    AT_COMPOSER_ENV,
    STATUSLINE_FLAG,
    STATUSLINE_REFRESH,
    context_file,
    context_report,
    displaced_status_line,
    usage_report,
)
from shiftlead.kill_guard import refuse

STATE_EVENTS = {
    "SessionStart": "working",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "Stop": "idle",
}
# SessionEnd reasons after which the process is still alive in the pane (a SessionStart follows).
SESSION_END_STILL_RUNNING = {"clear", "resume"}
# SessionStart sources that are not a start: a compaction ends by firing SessionStart again, and a
# manual `/compact` fires nothing after it, so reading it as `working` left an idle session reading
# `stalled?` at STALL_AFTER (TD-090). An auto-compaction mid-turn is already `working`.
SESSION_START_NOT_A_START = {"compact"}
# SessionStart sources that land at the composer with no turn to follow: `claude --resume` prints the
# old conversation and waits, so no Stop ever reports `idle` and `working` would read `stalled?` at
# STALL_AFTER, never rung (TD-155). A prompt given with the resume reports `working` through its own
# UserPromptSubmit, which fires after this. `/clear` starts a new conversation in the same process and
# waits at an empty composer the same way (TD-592).
SESSION_START_AT_THE_COMPOSER = {"resume", "clear"}
# A launch with no prompt lands at the composer too: the launch says so in `AT_COMPOSER_ENV` (TD-283).

# Tool events that report `working` without being a turn's start. Each carries its name in `event`
# (`PreToolUse:Bash`), which the host agent logs when one wakes a hook-confirmed `idle` session: an
# idle grinder was turned `working` four seconds after its Stop, with no turn behind it, and read
# `stalled?` for 13 hours unrung (TD-201). The line names the event the next time it happens.
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}
# A tool event carries no `file`: the record's recent files are git's, read with the status, so a change
# a shell or a script made counts as an edit does and every adapter shows the same list (design §4.2
# *The record's `files`*, TD-538).

# idle_prompt (Claude idle for a minute) is deliberately absent: an idle session waiting for you is
# `idle`, the normal state, not an alert (design §4.2, first-use finding 2026-09-06).
NOTIFICATION_KINDS = {
    "permission_prompt": "permission",  # the terminal dialog is up (our hook fell through, or was absent)
    "elicitation_dialog": "question",
    "elicitation_url_dialog": "question",
    "agent_needs_input": "question",
}
# A turn that ends on an API error fires `StopFailure`, never `Stop`, its `error` one of the tool's own codes.
# These are the account's: nothing the session does next can succeed until a person acts in the terminal
# (`/login`, a plan, an org setting), so the record reads `needs-you`, a question, not the `working` its
# `UserPromptSubmit` left — a seat smoke on an expired login read `working` for ten minutes (TD-1747).
# `rate_limit` is a cap, or a throttle the tool cannot tell from one: the record reads `limited`, so no ring
# drives the session into it, and the usage poll lifts it to `idle` once it reads no cap. Every other code (an
# overload, a server error, a bad request or model, an output cap, `unknown`) ended the turn with the composer
# waiting: `idle` (TD-1748).
ACCOUNT_ERRORS = {
    "authentication_failed",
    "oauth_org_not_allowed",
    "account_on_hold",
    "verification_required",
    "billing_error",
    "cloud_credential_error",
}
# A tool event's place in its call, in the core's neutral words (design §4.2 *A waiter is keyed by its
# call*, TD-950): the core tells a call's first event from its last without reading the tool's names.
CALL_EDGE = {"PreToolUse": "start", "PostToolUse": "end"}


def call_sig(payload: dict[str, Any]) -> str:
    """A digest of the call's tool and input (TD-950): a `PermissionRequest` names no call, and its
    `PreToolUse`, which does, carries the same two — so the core matches the one to the other by it."""
    raw = json.dumps(
        {"tool_name": payload.get("tool_name"), "tool_input": payload.get("tool_input")},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def translate(payload: dict[str, Any], *, at_composer: bool = False) -> dict[str, Any] | None:  # noqa: C901 — TD-3729
    """Hook payload → agent `hook` params (without the session). None = nothing to report.
    `at_composer`: the launch gave no prompt (`AT_COMPOSER_ENV`), so its `startup` is `idle`."""
    ev = payload.get("hook_event_name", "")
    out: dict[str, Any] = {}
    if sid := payload.get("session_id"):
        out["adapter_id"] = sid
        # every hook payload names the file the conversation is written to (design §4.2, TD-578):
        # the record's `transcript`, which a `/clear` moves to the new file with the new id
        if (path := payload.get("transcript_path")) and isinstance(path, str):
            out["transcript"] = path
    # Only SessionStart carries `model`, and not always (TD-031); PostModelSwitch is how a `/model`
    # mid-session reports itself. Read both generically: an event without one says nothing about it.
    if model := payload.get("model"):
        out["model"] = model
    # the folder the tool works in, on every event (design §4.2 *The record's `cwd`*, TD-1988): the host agent keeps
    # it where it is not the record's `dir`, from the main thread's events alone
    if (cwd := payload.get("cwd")) and isinstance(cwd, str):
        out["cwd"] = cwd
    # an event from inside a subagent names it (design §4.2 *A subagent's dialog is held back*, TD-950):
    # its own pending, waiter and open calls are that subagent's thread, not the main one's
    if agent := payload.get("agent_id"):
        out["subagent"] = str(agent)
    if ev == "PostModelSwitch":
        return {**out, "model": payload["to_model"]} if payload.get("to_model") else None
    if ev == "PermissionRequest" and payload.get("tool_name") != "AskUserQuestion":
        tool = payload.get("tool_name", "?")
        what = describe_tool_input(payload.get("tool_input") or {})
        return {
            **out,
            "kind": "permission",
            "text": f"{tool}: {what}",
            "tool_use_id": payload.get("tool_use_id"),
            # the tool and its input, for the person's `permissions:` rules (§4.9b, TD-641)
            "tool": tool,
            "input": payload.get("tool_input") or {},
            "call_sig": call_sig(payload),
            # the name the subagent is shown by: Claude Code's `agent_type` (TD-950)
            **({"subagent_name": str(payload.get("agent_type") or "subagent")} if "subagent" in out else {}),
        }
    if ev in ("PreToolUse", "PermissionRequest") and payload.get("tool_name") == "AskUserQuestion":
        # a question is a question on either road, never a permission: Allow / Deny cannot pick one of
        # its options, so nothing waits on the hook and the terminal's menu is the one channel (§4.2, TD-674)
        text = first_question(payload.get("tool_input") or {})
        return {**out, "state": "needs-you", "pending": {"kind": "question", "text": text}}
    if ev in TOOL_EVENTS and payload.get("agent_id"):
        # A subagent's tool (the tool sets `agent_id` only inside one) says nothing about the main
        # composer: a background agent runs on after its caller's Stop, and read as `working` it held
        # an idle session unrung; mid-turn the session is `working` anyway, and a `PostToolUse` of
        # its own no longer clears the main thread's `needs-you` (TD-201). It does say a subagent is
        # alive, which `subagent_seen` carries: the core reads no tool's field (§4.2 *Working on its
        # own*, §4.3, TD-734). Its call, still with no state, is that subagent's thread's (TD-950).
        return {**out, "subagent_seen": True, **_call(ev, payload), **_stopped(ev, payload)}
    if ev == "Notification":
        kind = NOTIFICATION_KINDS.get(payload.get("notification_type", ""))
        if kind is None:
            return None
        if kind == "permission":
            # Our PermissionRequest hook already reported this one while it waited; the dialog
            # now lives in the terminal, so it is a question for the Focus screen (design §4.2).
            kind = "question"
        # `notice`: the dialog's own notice, which the core weighs against an open prompt (TD-950)
        notice = {"notice": "permission_prompt"} if payload.get("notification_type") == "permission_prompt" else {}
        return {**out, "state": "needs-you", "pending": {"kind": kind, "text": payload.get("message", "")}, **notice}
    if ev == "SessionEnd":
        reason = payload.get("reason") or payload.get("how_ended") or ""
        if reason in SESSION_END_STILL_RUNNING:
            return None  # /clear or an in-session /resume: same process, new transcript coming
        # the reason rides on the event as the record's `ended.reason` (§4.2, TD-490)
        return {**out, "state": "exited", "pending": None, **({"reason": reason} if reason else {})}
    if ev == "SessionStart" and payload.get("source") in SESSION_START_NOT_A_START:
        return out or None  # the session id and model still count; the state is what it was
    if ev == "SessionStart":
        # `startup`, `resume` or `clear`: a new conversation, or this process's first, so no subagent of
        # the old one is alive (§4.2 *Working on its own*, TD-734) — set before the branches part, so
        # a start at the composer and a start with a brief both carry it; `compact` returned above
        out["subagents_reset"] = True
    if ev == "SessionStart" and (
        payload.get("source") in SESSION_START_AT_THE_COMPOSER or (at_composer and payload.get("source") == "startup")
    ):
        return {**out, "state": "idle", "pending": None}
    if ev == "SubagentStart":
        return {**out, "subagent_delta": 1, "subagent_seen": True}
    if ev == "SubagentStop":
        return {**out, "subagent_delta": -1, "subagent_seen": True}
    if ev in TOOL_EVENTS:
        tool = payload.get("tool_name")
        # the call it names (`tool_use_id`) ends only that call's permission waiter, if one is live:
        # its dialog was answered in the terminal (design §4.2, TD-629)
        return {
            **out,
            "state": STATE_EVENTS[ev],
            "pending": None,
            "event": f"{ev}:{tool}" if tool else ev,
            **_call(ev, payload),
            **_stopped(ev, payload),
        }
    if ev == "UserPromptSubmit":
        # `prompt`: a prompt went in, which is what the host agent's typed brief waits on (§4.1 *No
        # prose in the argv*, TD-339) — a word, not the prompt's text
        return {**out, "state": "working", "pending": None, "prompt": True}
    if ev == "StopFailure":
        return _stop_failure(out, payload)
    if ev in STATE_EVENTS:
        return {**out, "state": STATE_EVENTS[ev], "pending": None}
    return None


def _stop_failure(out: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """A turn ended on an API error (design §4.2): an account's error is a question for the person in the
    terminal, its text the tool's own words (*Login expired · Please run /login*, TD-1747); a rate limit reads
    `limited`; any other code `idle`, the turn over (TD-1748).

    A subagent's (its payload carries `agent_id`) is that subagent's end, which no `SubagentStop` follows, so the
    event hands its id on as `subagent_stopped`, the count-down a `TaskStop` of it sends; and it never writes the
    main thread's state (TD-2315). An account's error is still the session's question, since the login is the
    session's: it goes out as the main thread's, without `subagent` (and without the subagent's `cwd`), so the
    next main-thread prompt ends it. A rate limit or any other code is the subagent's alone: no state."""
    error = str(payload.get("error") or "")
    said = " ".join(str(payload.get("last_assistant_message") or payload.get("error_details") or error).split())
    if sub := out.pop("subagent", None):
        out.pop("cwd", None)
        out["subagent_stopped"] = sub
        if error not in ACCOUNT_ERRORS:
            return out
    if error == "rate_limit":
        return {**out, "state": "limited", "pending": {"kind": "limit", "text": f"Claude Code: {said[:200]}"}}
    if error not in ACCOUNT_ERRORS:
        return {**out, "state": "idle", "pending": None}
    lead = "Claude Code wants a login" if error == "authentication_failed" else "Claude Code's account stopped the turn"
    return {
        **out,
        "state": "needs-you",
        "pending": {"kind": "question", "text": f"{lead}: {said[:200]} (answer in the terminal)"},
    }


def _call(ev: str, payload: dict[str, Any]) -> dict[str, Any]:
    """A tool event's call: its `tool_use_id`, its edge (`call`), and on its first event its `call_sig`."""
    call: dict[str, Any] = {"call": CALL_EDGE[ev]}
    if tid := payload.get("tool_use_id"):
        call["tool_use_id"] = tid
    if ev == "PreToolUse":
        call["call_sig"] = call_sig(payload)
    return call


def _stopped(ev: str, payload: dict[str, Any]) -> dict[str, Any]:
    """A `PostToolUse` of `TaskStop` names the task it stopped: a background subagent stopped so sends no
    `SubagentStop`, and the core counts it down if the record lists it (design §4.2, TD-1277). No
    `subagent_seen` of its own: a stop is no sign of the stopped one's life."""
    if ev != "PostToolUse" or payload.get("tool_name") != "TaskStop":
        return {}
    ti = payload.get("tool_input") or {}
    task = ti.get("task_id") if isinstance(ti, dict) else None
    if task is None and isinstance(ti, dict):
        task = ti.get("shell_id")
    return {"subagent_stopped": task} if isinstance(task, str) and task else {}


def first_question(ti: dict[str, Any]) -> str:
    """An `AskUserQuestion`'s first question, its pending text on either road (`PreToolUse`, `PermissionRequest`)."""
    qs = ti.get("questions") or []
    return qs[0].get("question", "") if qs and isinstance(qs[0], dict) else "question"


def describe_tool_input(ti: dict[str, Any]) -> str:
    for key in ("command", "file_path", "path", "url", "pattern", "description", "prompt"):
        if v := ti.get(key):
            return str(v)[:200]
    return json.dumps(ti)[:200] if ti else ""


def refused_command(payload: dict[str, Any]) -> str | None:
    """The kill guard's reason for a `PreToolUse` of `Bash` (design §4.3), None for anything else."""
    if payload.get("hook_event_name") != "PreToolUse" or payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command")
    return refuse(command) if isinstance(command, str) else None


def waits_in_the_foreground(payload: dict[str, Any]) -> bool:
    """A `PreToolUse` of `Bash` on the main thread, not run in the background, that is a CI watch (§4.3)."""
    if payload.get("hook_event_name") != "PreToolUse" or payload.get("tool_name") != "Bash":
        return False
    if payload.get("agent_id"):
        return False  # a subagent's wait is its caller's to put in the background
    ti = payload.get("tool_input") or {}
    command = ti.get("command")
    return ti.get("run_in_background") is not True and isinstance(command, str) and wait_guard.waits(command)


def deny(reason: str) -> dict[str, Any]:
    """The `PreToolUse` decision that refuses the call, with the reason the session reads."""
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


class Refused(Exception):
    """The host agent answered with an error: it is up, and the event is not to be queued."""


def call_agent(params: dict[str, Any], timeout: float | None, method: str = "hook", caller: str | None = None) -> Any:
    """One request over the socket; raises `Refused` on an error reply, and anything else on a
    transport problem. `caller` goes on the envelope, where a method that answers for its caller
    reads it (`usage_report`); a `hook` names its session in `params`."""
    req: dict[str, Any] = {"id": 1, "method": method, "params": params}
    if caller:
        req["caller"] = caller
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout if method == "usage_report" else 5.0)  # a report waits no longer to connect
        s.connect(str(paths.socket_path()))
        s.settimeout(timeout)
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    resp = json.loads(buf or b"{}")
    if "error" in resp:
        raise Refused(resp["error"])
    return resp.get("result")


# The status line's report (design §4.4 *A report*): the status line waits this long for it, and the
# child that sends it waits `REPORT_WAIT` in all, never queued, since a report hours late reads as new.
REPORT_TIMEOUT = 1.0
# A host agent slow to answer — in the minutes after a restart its loop lags by seconds — must still
# find the reporter alive when it reads the caller's /proc entry (§4.8a), or it judges the report
# *unknown* (`unreadable`) and refuses it (TD-1589). A hook's five seconds a step was not enough: a
# running member's report was refused so with #3479 live (TD-1696). Fifteen a step, its three steps
# (connect, send, the reply) together inside the status line's minute, so a report is never sent
# after the next one is due.
REPORT_WAIT = 15.0
# The status line it displaced gets this long; the tool cancels ours past its own bound anyway.
CHAINED_TIMEOUT = 5.0


def last_report_file(session: str) -> Path:
    """What this session's status line last sent: one small file per session under the home."""
    return paths.home() / "statusline" / f"{session}.json"


def report_due(rep: dict[str, Any], last: dict[str, Any] | None, now: float) -> dict[str, Any] | None:
    """The `usage_report` params to send for `rep`, or None when nothing is owed: a report goes when a
    number or a reset changed, or `STATUSLINE_REFRESH` seconds passed, never on every redraw.
    `fresh` says the session had a response since the last report — its running total of API time
    grew — so a redraw that repeats what the tool last said moves no reading's age."""
    if not isinstance(last, dict):
        last = {}
    same = last.get("windows") == rep["windows"]
    sent = last.get("sent")
    if same and isinstance(sent, int | float) and 0 <= now - sent < STATUSLINE_REFRESH:
        return None
    work, was = rep.get("work"), last.get("work")
    if not isinstance(was, int | float) or isinstance(was, bool) or last.get("sid") != rep.get("sid"):
        was = 0  # a new process under the same name counts its API time from nothing again
    elif work is not None and work < was:
        was = 0  # the same tool session resumed in a new process: its running total started over
    # with no running total to read, only a changed number says anything happened
    fresh = not same if work is None else work > was
    return {"windows": rep["windows"], "fresh": fresh}


# A report the host agent did not answer in time (TD-2509): the next waits this many refreshes after it,
# doubling with each such report up to `TRIED_MAX` refreshes, so a slow host agent is sent no more for
# being slow — at most one report a session a refresh, however often the line redraws meanwhile.
TRIED_MAX = 4


def tried_file(session: str) -> Path:
    """A report on its way, or one that timed out: when it was tried and how many in a row timed out."""
    return paths.home() / "statusline" / f"{session}.tried.json"


def tried_holds(tried: dict[str, Any] | None, now: float) -> bool:
    """Whether a report tried at `tried["at"]` still holds the next back: a refresh after the first try,
    doubling with each try that timed out, up to `TRIED_MAX` refreshes."""
    if not isinstance(tried, dict):
        return False
    at, tries = tried.get("at"), tried.get("tries")
    if not isinstance(at, int | float) or not isinstance(tries, int) or isinstance(tries, bool) or tries < 1:
        return False
    return 0 <= now - at < STATUSLINE_REFRESH * min(2 ** (tries - 1), TRIED_MAX)


def _write(f: Path, data: dict[str, Any]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")  # two status lines of one session may overlap
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(f)


def report_usage(session: str, payload: dict[str, Any], now: float, timeout: float = REPORT_WAIT) -> None:
    """Send the payload's limits as `usage_report` when one is owed, and remember what was sent.
    The report is marked tried before it goes, so a redraw while it waits sends nothing; a report
    that times out keeps the mark, and the next waits out its back-off (`tried_holds`, TD-2509).
    A host agent that answers, or was not reached at all, clears it, so the next redraw tries again."""
    rep = usage_report(payload)
    if rep is None:
        return
    f = last_report_file(session)
    try:
        last = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = None
    params = report_due(rep, last, now)
    if params is None:
        return
    t = tried_file(session)
    try:
        tried = json.loads(t.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tried = None
    if tried_holds(tried, now):
        return
    tries = tried.get("tries") if isinstance(tried, dict) else None
    tries = tries if isinstance(tries, int) and not isinstance(tries, bool) and tries > 0 else 0
    _write(t, {"at": now, "tries": tries + 1})
    try:
        call_agent(params, timeout=timeout, method="usage_report", caller=session)
    except TimeoutError:
        raise  # reached, and not answered in time: the mark stands, and with it the back-off
    except BaseException:
        t.unlink(missing_ok=True)  # refused, or never reached: nothing waits on it
        raise
    _write(f, {**rep, "sent": now})
    t.unlink(missing_ok=True)


def placed_by_cgroup(text: str | None = None) -> bool:
    """Whether this process runs in a pane's own cgroup — the installed home's `pane-<name>`, or a
    systemd tmux's `tmux-spawn-*.scope` — where the home places an orphan by that cgroup (design §4.8a,
    the fourth signal). `text` is `/proc/self/cgroup`'s, read when not given; a host with none of
    either (a dev run, a container) answers False, and there an orphan would be read as outside."""
    if text is None:
        try:
            text = Path("/proc/self/cgroup").read_text(encoding="utf-8")
        except OSError:
            return False
    for line in text.splitlines():
        if line.startswith("0::"):
            leaf = line[3:].rstrip("/").rpartition("/")[2]
            return leaf.startswith("pane-") or (leaf.startswith("tmux-spawn-") and leaf.endswith(".scope"))
    return False


def aside(fn: Any, wait: float = REPORT_TIMEOUT) -> None:
    """Run `fn` in a child, waiting at most `wait` for it (design §4.4 *A report*, TD-1589, TD-1741).
    The tool cancels a status line by killing its whole process tree, a child outside its process
    group too, so where the pane's own cgroup places an orphan (`placed_by_cgroup`) the child forks
    again and exits at once: the reporter, in a session of its own (`setsid`), is no descendant of
    the status line, and the tree's kill does not reach it. Elsewhere the child is the reporter, out
    of the status line's process group, and its parent — this process, its link to the pane while it
    runs — waits for it. Either way the reporter holds none of the status line's pipes (so the tool
    does not wait for it). `fn` takes the bound it may wait: `REPORT_WAIT` in the reporter, and
    `wait` where there is no fork and it runs here."""
    try:
        pid = os.fork()
    except (AttributeError, OSError):
        fn(wait)
        return
    if pid == 0:  # the child: never returns
        try:
            detached = False
            if placed_by_cgroup():
                with contextlib.suppress(OSError):
                    if os.fork():
                        os._exit(0)  # the go-between: the reporter is orphaned the moment it exits
                    os.setsid()  # the reporter: no group leader, so a session of its own
                    detached = True
            if not detached:
                with contextlib.suppress(OSError):
                    os.setpgid(0, 0)
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(null, fd)
            os.closerange(3, 1024)  # any other pipe the tool handed the status line
            fn(REPORT_WAIT)
        finally:
            os._exit(0)
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            if os.waitpid(pid, os.WNOHANG)[0]:
                return
        except ChildProcessError:
            return
        time.sleep(0.01)


def keep_context(payload: dict[str, Any], now: float) -> None:
    """Keep the window and tokens the tool reports for the adapter's `context` (TD-295), stamped with
    the redraw that first saw them; a redraw that repeats them writes nothing."""
    rep = context_report(payload)
    if rep is None:
        return
    f = context_file(rep["sid"])
    try:
        last = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = None
    if isinstance(last, dict) and (last.get("window"), last.get("tokens")) == (rep["window"], rep["tokens"]):
        return
    at = datetime.fromtimestamp(now, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"window": rep["window"], "tokens": rep["tokens"], "at": at}), encoding="utf-8")
    tmp.replace(f)


def chained_output(raw: str, payload: dict[str, Any]) -> str:
    """Run the status line the launch's layer displaced with the same stdin, in the session's
    directory, and return what it printed ("" when there is none or it failed)."""
    ws = payload.get("workspace") if isinstance(payload.get("workspace"), dict) else {}
    cwd = Path(str(ws.get("project_dir") or payload.get("cwd") or ws.get("current_dir") or os.getcwd()))
    cfg = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()
    line = displaced_status_line(cwd, cfg)
    if line is None:
        return ""
    try:
        done = subprocess.run(  # noqa: S602 — the person's own status line, as the tool would run it
            line["command"],
            shell=True,
            input=raw,
            capture_output=True,
            text=True,
            cwd=cwd if cwd.is_dir() else None,
            timeout=CHAINED_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return done.stdout


def capture(kind: str, raw: str) -> None:
    """Under the live walk's `--capture` (`CAPTURE_ENV`, design §4.3 *The conformance suite*, TD-784):
    append the payload as Claude Code handed it, its bytes, one line of `<dir>/<kind>.jsonl` — re-serialised
    only when it spans lines, which a line of JSON Lines cannot hold. Never fails the hook."""
    if not (where := os.environ.get(CAPTURE_ENV)):
        return
    with contextlib.suppress(OSError, ValueError):
        line = (raw or "{}").strip()
        parsed = json.loads(line)
        if len(line.splitlines()) > 1:  # `\r`, U+2028 and the rest split a line as `\n` does
            line = json.dumps(parsed)
        with (Path(where) / f"{kind}.jsonl").open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def statusline() -> int:
    """`shiftlead-hook --statusline`: report, then print the person's own status line. It never
    fails the status line — any error in the report is swallowed and the chained command still runs."""
    raw = sys.stdin.read()
    capture("statusline", raw)
    try:
        payload = json.loads(raw or "{}")
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    # The person's line first, so a host agent slow to answer never delays what the pane shows.
    with contextlib.suppress(Exception):
        if out := chained_output(raw, payload):
            sys.stdout.write(out)
            sys.stdout.flush()
    if session := os.environ.get("SHIFTLEAD_SESSION"):
        now = time.time()

        def report(timeout: float) -> None:
            with contextlib.suppress(Exception):
                report_usage(session, payload, now, timeout)

        with contextlib.suppress(Exception):
            aside(report)
        with contextlib.suppress(Exception):
            keep_context(payload, time.time())
    return 0


def main() -> int:  # noqa: C901 — TD-3729
    if STATUSLINE_FLAG in sys.argv[1:]:
        return statusline()
    session = os.environ.get("SHIFTLEAD_SESSION")
    if not session:
        return 0  # not an shiftlead session; the hook layer is only ever passed to ours, but be safe
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw or "{}")
    except ValueError:  # not JSON, or not UTF-8
        return 0
    capture("hooks", raw)
    ask_wait = False
    if isinstance(payload, dict) and (reason := refused_command(payload)):
        # the hook's own decision, before the host agent is asked anything: one it cannot reach still
        # refuses, and the event below still reports `working` (design §4.3 *A kill the guard refuses*)
        print(json.dumps(deny(reason)))
        sys.stdout.flush()
    elif isinstance(payload, dict):
        ask_wait = waits_in_the_foreground(payload)
    params = translate(payload, at_composer=os.environ.get(AT_COMPOSER_ENV) == "1")
    if params is None:
        return 0
    params["session"] = session
    if ask_wait:
        # the record's mode is the host agent's to say: Take over and Hand back flip it after launch (§4.3)
        params["wait"] = True
    if params.get("kind") == "permission":
        wait = float(os.environ.get("SHIFTLEAD_PERMISSION_WAIT", "600"))
        params["wait_seconds"] = wait
        try:
            decision = call_agent(params, timeout=wait + 10)
        except Exception:  # noqa: BLE001 — agent down: let Claude Code ask in the terminal
            return 0
        if decision and decision.get("behavior") in ("allow", "deny"):
            out = {"behavior": decision["behavior"]}
            if decision.get("reason"):
                out["reason"] = decision["reason"]
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": out}}))
        return 0
    try:
        reply = call_agent(params, timeout=float(os.environ.get("SHIFTLEAD_EVENT_WAIT", "3")))
        if ask_wait and isinstance(reply, dict) and reply.get("refuse_wait"):
            print(json.dumps(deny(wait_guard.REASON)))
            sys.stdout.flush()
    except Refused as e:
        print(f"shiftlead-hook: {session}: the host agent refused the event: {e}", file=sys.stderr)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(OSError):
            # `at`: when it happened, so the drain can tell it from a newer event that got through
            # live while this one waited (TD-169)
            # the queued copy carries no `wait`: a drained event is applied unanswered (§4.3)
            kept = {k: v for k, v in params.items() if k not in ("session", "wait")}
            EventQueue().append(session, {**kept, "at": time.time()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
