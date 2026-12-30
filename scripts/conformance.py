#!/usr/bin/env python3
"""The adapter conformance suite's live walk (design §4.3 *The conformance suite*, TD-784).

    pdm run conformance claude-code --profile conformance [--capture]

Walks the life a session has with the real tool: a launch with the id the adapter chose, the first
hook, a short prompt (`working` → `idle`), a `send` the composer confirms, a permission seen as
`needs-you` and allowed (through the hook channel, or for a tool with none by an Enter the walk presses in
its terminal, acting as the person), a doorbell ringing for a mail the walk sends as the person, a
resume with the same id, the transcript read back, and the adapter's reads of that conversation — its
context's size, its prompts, its turns' spend and the plan's usage, each the adapter does not leave out
as a gap. Each step prints `ok` or `FAIL` with what it read; the exit is 0 only when every step held.

**Two homes.** A scratch `SHIFTLEAD_HOME` under a short path (a unix socket's path is capped), where the
walk starts its own host agent on a private tmux socket and stops it by the pid it holds, never by a
name; and the *tool's* home, the named profile's `config_dir`, signed in, where the tool writes its
chats. The profile is a login of the live home's, else an entry of its `profiles.yml` (both read, never written),
and is declared in the scratch home's `profiles.yml` with `permission_prompts: all`, so the unattended launch asks its permissions. The
session runs in a scratch directory.

It spends a few requests of the profile it names, so it refuses to run in CI (`CI` set), without
`--profile`, and on a profile with no `config_dir` of its own — none, the tool's default, or one another
profile names (that is the person's own tool home).

`--smoke` is *the seat smoke* (design §4.3 *The live smoke, unattended*, TD-1648), never the promote's smoke:
the real tool launched as an unattended seat is — the profile's own `permission_prompts`, the role's brief
(`--role`, `fact-checker` by default; `--seat`, `--brief`) — in a scratch clone of this checkout's `HEAD`, asked
once as the person; it passes when a reply lands on the ask's thread within ten minutes and the record never
read `needs-you`. Its last line is *seat smoke: passed* or *seat smoke: failed — <step>: <what it read>*, with
the tool's version. A `config_dir` shared with other profiles is not refused for it (a seat runs in the home
its profile names); `--keep` leaves its scratch home and clone for a look.

`--capture` writes what the tool handed the adapter's hook — the hook payloads and the status line's —
under `tests/conformance/fixtures/<adapter>/captured/`, with the pane titles the tool set and each step's
pane and title (`panes/<n>-<step>.txt`, `capture-pane -e`): the fixtures the offline suite reads once they
are named in its manifest.
"""

from __future__ import annotations

import argparse
import contextlib
import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(SRC))

import look_home  # noqa: E402 — the scratch home's helpers: the refusal of the live home, the agent child

from sessionorc.models import is_ended  # noqa: E402

WALK_NAME = "conformance-walk"
FIRST_HOOK_WAIT = 120.0  # the tool's start, its first hook, the record `idle` by hook
TURN_WAIT = 300.0  # one short turn
FAILURE_PANE_LINES = 20  # of the tool's screen, in a failed Enter's message: a dialog and what is under it
SESSION_END_WAIT = 15.0  # a killed tool's own end hook
PERMISSION_PROMPT = "Use your shell tool to run exactly this command, then stop: touch conformance-permission.txt"
# a tool that runs a bare `touch` unasked in every mode takes a command it asks for (Grok Build, §4.3, TD-1637)
PERMISSION_PROMPTS = {
    "grok": "Use your shell tool to run exactly this command, then stop: cp /dev/null conformance-permission.txt"
}
SHORT_PROMPT = "Reply with the one word: ready. Use no tools."
MAIL_TEXT = "The conformance walk's mail. Read it with `ao inbox`, then stop; nothing else is asked."


class Refused(Exception):
    pass


class StepFailed(Exception):
    pass


def permission_prompt(adapter: str) -> str:
    """The walk's permission step's prompt: a command the adapter's tool asks for under its asking arguments."""
    return PERMISSION_PROMPTS.get(adapter, PERMISSION_PROMPT)


def refusal(env: dict[str, str], profile: str | None) -> str | None:
    """Why the walk may not run here, or None: never in CI, never without a profile named."""
    if env.get("CI"):
        return "CI is set: the live walk spends a profile's requests and never runs in CI"
    if not profile:
        return "--profile is required: the walk runs only on a profile set aside for it"
    return None


def refused_homes(env: dict[str, str]) -> set[Path]:
    """The homes no walk and no seat smoke runs in (design §4.3, TD-1648): each agent adapter's
    `default_home(env)` and `default_home({})`, resolved — so Claude Code's `~/.claude` stays refused when
    `$CLAUDE_CONFIG_DIR` points elsewhere — and its `own_home` where it declares one (TD-1550). `env` is the
    environment the run started in, read once."""
    from sessionorc import adapters

    out: set[Path] = set()
    for n in adapters.names():
        if not adapters.has_agent(n):
            continue
        ad = adapters.get(n)
        own = getattr(ad, "own_home", None)
        if own is not None:
            out.add(Path(own).expanduser().resolve())
        home = getattr(ad, "default_home", None)
        if home is None:
            continue
        out |= {Path(home(e)).expanduser().resolve() for e in (env, {})}
    return out


def scratch_profile(
    adapter: str, name: str, live_profiles: Path, env: dict[str, str] | None = None, smoke: bool = False
) -> dict[str, Any]:
    """The named profile as the scratch home declares it, from what the live home holds under that name: a login of
    its `logins.yml`, else an entry of its `profiles.yml` (`profiles.load`, design §4.9e *A record's profile*), so a
    switched home needs no `profiles.yml`. For the walk, `permission_prompts: all`, so the adapter adds its asking
    arguments (§4.3 `asking_args`: Claude Code's default, `auto`, allowed the walk's `touch` before any hook saw a
    permission, TD-784, TD-823) and the walk sees a permission; for the seat smoke (`smoke`), the profile's own, as
    a seat runs it. Refused when it is not there, names another adapter, has no `config_dir`, or its `config_dir` is
    a tool's default home (`refused_homes(env)`, `env` the run's starting environment); the walk's alone also when
    another profile names its `config_dir`."""
    from shiftlead import profiles

    env = dict(os.environ) if env is None else env

    try:
        known, _default = profiles.load(live_profiles)
    except (OSError, ValueError) as e:
        raise Refused(f"{live_profiles.parent}: {e}") from None
    prof = known.get(name)
    if prof is None:
        raise Refused(f"no login or profile {name!r} in {live_profiles.parent} (known: {sorted(known)})")
    if prof.adapter != adapter:
        raise Refused(f"profile {name!r} runs {prof.adapter}, not {adapter}")
    if prof.config_dir is None:
        raise Refused(f"profile {name!r} names no config_dir: it is the person's own tool home, never walked")
    mine = prof.config_dir.expanduser().resolve()
    if mine in refused_homes(env):
        run = "a seat smoke" if smoke else "a walk"
        raise Refused(
            f"profile {name!r}'s config_dir {prof.config_dir} is a tool's default home: {run} takes a home of its own"
        )
    shared = sorted(
        n for n, p in known.items() if n != name and p.config_dir and p.config_dir.expanduser().resolve() == mine
    )
    if shared and not smoke:  # a seat runs in the home its profile names, shared or not: the smoke runs it so
        raise Refused(
            f"profile {name!r}'s config_dir {prof.config_dir} shares it with {', '.join(shared)}: "
            "a walk takes a home of its own"
        )
    entry = profile_entry(prof)
    return entry if smoke else {**entry, "permission_prompts": "all"}


def profile_entry(prof: Any) -> dict[str, Any]:
    """A `profiles.Profile` as the `profiles.yml` entry that loads back to it, a login's among them; a field with
    nothing to say is left out, and `prices` is a metered profile's alone (the load refuses it elsewhere)."""
    entry = {
        "adapter": prof.adapter,
        "account": prof.account,
        "model": prof.model,
        "config_dir": str(prof.config_dir),
        "permission_wait": prof.permission_wait,
        "extra_args": list(prof.extra_args),
        "unattended_args": list(prof.unattended_args),
        "permission_prompts": prof.permission_prompts,
        "billing": prof.billing,
        "prices": dict(prof.prices) if prof.metered else None,
    }
    return {k: v for k, v in entry.items() if v not in (None, "", [], {})}


def write_profiles(home: Path, name: str, entry: dict[str, Any]) -> None:
    """The scratch home's `profiles.yml`: the one profile, its default; and in its `settings.yml` the person's OK for
    unattended work on the profile's tool, whatever it lacks. Run by hand, the run is watched and ends in minutes. The
    Tools audit (`docs/briefs/tools-audit.md`) runs it with nobody watching: what bounds it then is a login set aside for
    tests, a fixed few short prompts, at most one second try of each command, and 45 minutes after which the command is
    stopped (design §4.3 *Unattended work needs a usage reading and a limit*)."""
    import yaml

    (home / "profiles.yml").write_text(yaml.safe_dump({"default": name, "profiles": {name: entry}}), encoding="utf-8")
    today = date.today().isoformat()
    tool = str(entry.get("adapter") or "claude-code")
    ok = {"unattended_ok": {tool: {"usage": today, "limited": today}}}
    (home / "settings.yml").write_text(yaml.safe_dump(ok), encoding="utf-8")


def write_home(home: Path, name: str, entry: dict[str, Any]) -> Path:
    """The scratch home's `profiles.yml` and the walk's directory; returns the directory."""
    write_profiles(home, name, entry)
    work = home / "walk"
    work.mkdir()
    git = ["git", "-C", str(work), "-c", "user.name=walk", "-c", "user.email=walk@localhost"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "walk"], check=True)
    return work


def agent_env(home: Path, sock: str, capture: Path | None) -> dict[str, str]:
    """The host agent's environment, which its private tmux server and every pane inherit: the
    scratch home, this checkout's code ahead of the install's (the hook too: the interpreter's own
    bin directory first on `PATH`), and the capture directory. Never a `CLAUDE_CONFIG_DIR`: the
    tool's home is the profile's, which the launch names."""
    from sessionorc.adapters import CAPTURE_ENV

    env = look_home.child_env(home, sock)
    env.pop("CLAUDE_CONFIG_DIR", None)
    env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
    if capture is not None:
        env[CAPTURE_ENV] = str(capture)
    return env


def poll(read: Callable[[], dict[str, Any]], cond: Callable[[dict[str, Any]], bool], timeout: float) -> dict[str, Any]:
    """Read the record until `cond` holds; the last reading either way."""
    end = time.monotonic() + timeout
    rec = read()
    while not cond(rec) and time.monotonic() < end:
        time.sleep(1.0)
        rec = read()
    return rec


def by_hook(rec: dict[str, Any], state: str) -> bool:
    return rec.get("state") == state and rec.get("confidence") == "hook"


def describe(rec: dict[str, Any]) -> str:
    pending = rec.get("pending") or {}
    return f"state {rec.get('state')} ({rec.get('confidence')})" + (
        f", pending {pending.get('kind')}: {pending.get('text')}" if pending else ""
    )


LISTING_COLS, LISTING_ROWS = 200, 60  # a listing's lines fit whole: at tmux's 80x24 Grok scrolls them in a box
LISTING_WAIT = 20.0  # a slash command's listing drawn in the pane
GROK_HOOKS_HEAD = re.compile(r"^\s*Loaded hooks \((\d+)\):")
# `global/shiftlead:session_start[0].hooks[0]  command: … --adapter grok  timeout: 10s` (1.0.77's `/hooks-list`)
GROK_HOOK_ROW = re.compile(
    r"^\s*(?P<origin>\S+?):(?P<event>[a-z_]+)\[\d+\]\.hooks\[\d+\]\s+command: (?P<command>.*?)\s+timeout:"
)
GROK_MCP_SECTION = re.compile(r"│\s*◆\s+(?P<section>.+?)\s+\((?P<count>\d+)\)\s*│")
# `│    › Automations [ready]          (managed)   │` — a row of the `/mcps` modal, the selected one marked `›`
GROK_MCP_ROW = re.compile(r"│\s+(?:›\s+)?(?P<name>[^│\[◆]+?)\s+\[(?P<state>[^\]]+)\](?P<rest>[^│]*)│")


def grok_hooks(lines: list[str]) -> tuple[int, list[tuple[str, str]]] | None:
    """The last `/hooks-list` block in a pane: its count and each handler's (origin, command), or None
    where the pane holds no such block."""
    heads = [i for i, line in enumerate(lines) if GROK_HOOKS_HEAD.match(line)]
    if not heads:
        return None
    count = int(GROK_HOOKS_HEAD.match(lines[heads[-1]]).group(1))
    rows = []
    for line in lines[heads[-1] + 1 :]:
        m = GROK_HOOK_ROW.match(line)
        if not m:
            break
        rows.append((m["origin"], m["command"]))
    return count, rows


def grok_mcp_sections(lines: list[str]) -> dict[str, int]:
    """The `/mcps` modal's section headers in a pane and the count each says (`◆ Hosted connectors … (1)`)."""
    return {m["section"]: int(m["count"]) for line in lines if (m := GROK_MCP_SECTION.search(line))}


def grok_mcps(lines: list[str]) -> list[tuple[str, str, str]]:
    """The `/mcps` modal's servers in a pane: (section, name, state) for each row, `disabled` ones too."""
    out, section = [], ""
    for line in lines:
        if m := GROK_MCP_SECTION.search(line):
            section = m["section"]
        elif m := GROK_MCP_ROW.search(line):
            out.append((section, m["name"].strip(), m["state"].strip()))
    return out


def grok_foreign(walk: Walk) -> list[str]:
    """Grok's listing (design §4.3 *The third adapter: Grok Build*): every hook handler and MCP server the
    live session loaded that is not ShiftLead's, by origin. The walk widens its own private window first,
    then types `/hooks-list` and reads its block, then opens `/mcps` and reads every server not
    `[disabled]` (a hosted connector from grok.com among them), closing the modal with Escape."""
    from shiftlead.adapters.grok import ADAPTER_FLAG, HOOK_FILE, NAME

    walk.resize(LISTING_COLS, LISTING_ROWS)
    mine = f"global/{HOOK_FILE.stem}"
    walk.call("keys", id=walk.id, keys=["/hooks-list"])
    walk.call("keys", id=walk.id, keys=["Enter"])
    end = time.monotonic() + LISTING_WAIT
    while True:  # read once at least, then until the block is whole or the wait is spent
        listed = grok_hooks(walk.tail(LISTING_ROWS))
        if (listed and len(listed[1]) >= listed[0]) or time.monotonic() >= end:
            break
        time.sleep(1.0)
    if listed is None:
        raise StepFailed(f"/hooks-list drew no 'Loaded hooks' block within {LISTING_WAIT:.0f}s")
    count, rows = listed
    if len(rows) != count:
        raise StepFailed(f"/hooks-list says {count} hooks loaded and the pane shows {len(rows)} of them")
    foreign = [
        f"hook {origin}: {command}"
        for origin, command in rows
        if origin != mine or not command.endswith(f"{ADAPTER_FLAG} {NAME}")
    ]
    walk.call("keys", id=walk.id, keys=["/mcps"])
    walk.call("keys", id=walk.id, keys=["Enter"])
    end = time.monotonic() + LISTING_WAIT
    try:
        # the modal's frame draws before its rows (an empty box read 0 servers on the first walk): it is read once
        # it shows a section and holds still across two reads a second apart; a modal with no section is taken as
        # empty only once the whole wait is spent
        last: list[str] | None = None
        while True:
            pane = walk.tail(LISTING_ROWS)
            drawn = any("MCP Servers" in line for line in pane)
            if drawn and pane == last and grok_mcp_sections(pane):
                break
            if time.monotonic() >= end:
                if drawn and pane == last:
                    break
                raise StepFailed(f"/mcps drew no settled modal within {LISTING_WAIT:.0f}s")
            last = pane
            time.sleep(1.0)
        servers = grok_mcps(pane)
        for section, n in grok_mcp_sections(pane).items():
            if (seen := sum(1 for s, _n, _s in servers if s == section)) != n:
                raise StepFailed(f"/mcps says {n} in {section} and the pane shows {seen} of them")
    finally:
        with contextlib.suppress(Exception):  # a failed close never hides why the step failed
            walk.call("keys", id=walk.id, keys=["Escape"])
    foreign += [
        f"MCP server {name} [{state}] ({section or 'no section'})"
        for section, name, state in servers
        if state != "disabled"
    ]
    walk.listed = f"hooks by /hooks-list ({count}), MCP servers by /mcps ({len(servers)})"
    return foreign


# a per-adapter step of the walk's *first hook* (design §4.3): every handler and server the live session loaded
# that is not ShiftLead's, by origin; Claude Code and Gemini CLI have no entry
FOREIGN: dict[str, Callable[[Walk], list[str]]] = {"grok": grok_foreign}


class Walk:
    """The steps, in order, against a host agent already up on the scratch home."""

    def __init__(
        self,
        adapter: str,
        profile: str,
        work: Path,
        call: Callable[..., Any],
        out=print,
        snap: Callable[[str, str], None] | None = None,
        resize: Callable[[str, int, int], None] | None = None,
        metered: bool = False,
    ):
        self.adapter, self.profile, self.work, self.call, self.out = adapter, profile, work, call, out
        self.metered = metered  # a metered login has no plan usage to read
        self.snap = snap  # under `--capture`: (step, session id) → its pane and title saved
        self.resizer = resize  # (session id, cols, rows) → the walk's own private window resized
        self.listed = ""  # how the adapter's listing was read, said by the *first hook* step
        self.current = ""
        self.id = ""
        self.adapter_id = ""
        self.results: list[tuple[str, bool, str]] = []

    def get(self) -> dict[str, Any]:
        return self.call("get", id=self.id)

    def tail(self, lines: int) -> list[str]:
        return self.call("tail", id=self.id, lines=lines) or []

    def resize(self, cols: int, rows: int) -> None:
        if self.resizer is not None:
            self.resizer(self.id, cols, rows)

    def shot(self, name: str) -> None:
        if self.snap is not None and self.id:
            with contextlib.suppress(Exception):  # a capture that fails never fails the step
                self.snap(name, self.id)

    def step(self, name: str, fn: Callable[[], str]) -> bool:
        self.current = name
        try:
            said, ok = fn(), True
        except StepFailed as e:
            said, ok = str(e), False
        except Exception as e:  # noqa: BLE001 — a step that breaks is a failed step, said, and the walk stops
            said, ok = f"{type(e).__name__}: {e}", False
        self.results.append((name, ok, said))
        self.out(f"{'ok  ' if ok else 'FAIL'}  {name}: {said}")
        self.shot(name)
        return ok

    def screen(self) -> str:
        """What the tool shows now, for a failure to name (TD-2119); a pane that cannot be read is said, and
        never replaces the failure it was read for."""
        try:
            lines = [line.rstrip() for line in self.tail(FAILURE_PANE_LINES * 3) if line.strip()]
        except Exception as e:  # noqa: BLE001 — the step has already failed: this only adds to what it says
            return f"the pane could not be read ({type(e).__name__}: {e})"
        if not lines:
            return "the pane read empty"
        return "the pane's last lines:\n" + "\n".join(lines[-FAILURE_PANE_LINES:])

    def allow(self, rec: dict[str, Any]) -> str:
        """Allow the permission `rec` waits on, as its person: through the hook channel, or — for a tool
        with none (§4.3 `permission_channel`, TD-871) — an Enter on the dialog's first choice, the tool's
        *Allow once*, by the `keys` RPC (a person's own caller, as `ao keys` is), then the state read
        leaving `needs-you`. How it was allowed, in words."""
        pending = rec.get("pending") or {}
        self.shot(f"{self.current} needs-you")  # the dialog itself, before it is answered
        if rec.get("permission_channel") is False:
            self.call("keys", id=self.id, keys=["Enter"])
            left = poll(self.get, lambda r: r.get("state") != "needs-you", TURN_WAIT)
            if left.get("state") == "needs-you":
                raise StepFailed(
                    f"Enter pressed on {pending.get('text')}, and it still reads {describe(left)}; {self.screen()}"
                )
            return "allowed in the terminal (Enter: Allow once)"
        if pending.get("tool_use_id"):
            self.call("decide", id=self.id, tool_use_id=pending["tool_use_id"], behavior="allow")
            return "allowed through the hook channel"
        raise StepFailed(f"needs-you, {pending.get('text')}; no tool_use_id, and the tool has a permission channel")

    def launch(self) -> str:
        rec = self.call(
            "create", name=WALK_NAME, dir=str(self.work), adapter=self.adapter, profile=self.profile, unattended=True
        )
        self.id, self.adapter_id = rec["id"], rec.get("adapter_id") or ""
        if not self.adapter_id:
            raise StepFailed(f"{self.id} launched with no adapter_id: the tool's session id was not chosen at launch")
        return f"{self.id}, the tool's session id {self.adapter_id}"

    def first_hook(self) -> str:
        rec = poll(self.get, lambda r: by_hook(r, "idle") or r.get("state") in ("needs-you", "exited"), FIRST_HOOK_WAIT)
        if not by_hook(rec, "idle"):
            raise StepFailed(f"no hook-confirmed idle within {FIRST_HOOK_WAIT:.0f}s: {describe(rec)}")
        if rec.get("adapter_id") != self.adapter_id:
            raise StepFailed(f"the hook reported the tool's session as {rec.get('adapter_id')}, not {self.adapter_id}")
        if (listing := FOREIGN.get(self.adapter)) is not None:
            if foreign := listing(self):
                raise StepFailed(f"{describe(rec)}; not ShiftLead's ({self.listed}): {'; '.join(foreign)}")
            return f"{describe(rec)}; nothing but ShiftLead's ({self.listed})"
        return describe(rec)

    def prompt(self) -> str:
        # `send --wait` returns once this prompt's turn started and settled: the composer emptied
        # (`prompt-stuck` otherwise) and the session went working and back (`prompt-stalled` otherwise)
        rec = self.call("send", id=self.id, text=SHORT_PROMPT, wait=True, timeout=TURN_WAIT)
        if not by_hook(rec, "idle"):
            raise StepFailed(f"the turn settled as {describe(rec)}, not idle by hook")
        sends = rec.get("sends") or []
        return f"working → idle by hook; the send recorded as {sends[-1] if sends else 'nothing'}"

    def permission(self) -> str:
        self.call("send", id=self.id, text=permission_prompt(self.adapter))
        # the record reads the last turn's `idle` until the prompt's own hook lands: an `idle` counts
        # as the turn's end only once something else was read since the send
        busy = False

        def settled(r: dict[str, Any]) -> bool:
            nonlocal busy
            busy = busy or not by_hook(r, "idle")
            return r.get("state") == "needs-you" or (busy and by_hook(r, "idle"))

        rec = poll(self.get, settled, TURN_WAIT)
        pending = rec.get("pending") or {}
        if rec.get("state") != "needs-you" or pending.get("kind") != "permission":
            raise StepFailed(f"no permission was seen: {describe(rec)}")
        said = f"needs-you, {pending.get('text')}; {self.allow(rec)}"
        rec = poll(self.get, lambda r: by_hook(r, "idle"), TURN_WAIT)
        if not by_hook(rec, "idle"):
            raise StepFailed(f"{said}; then {describe(rec)}, not idle by hook")
        if not (self.work / "conformance-permission.txt").exists():
            raise StepFailed(f"{said}; but the command never ran")
        return said

    def doorbell(self) -> str:
        sent = self.call("msg", text=MAIL_TEXT, to=[self.id], kind="note")
        mid = ((sent or {}).get("entry") or {}).get("id", "?")
        end, allowed, rec = time.monotonic() + TURN_WAIT, [], {}
        while time.monotonic() < end:
            rec = self.get()
            pending = rec.get("pending") or {}
            if rec.get("state") == "needs-you" and pending.get("kind") == "permission":
                # the tool asks to run `ao inbox` under `permission_prompts: all`: the walk is its person
                self.allow(rec)
                allowed.append(pending.get("text", ""))
            elif by_hook(rec, "idle") and (rec.get("wakes") or []) and not rec.get("unread"):
                tail = f" (allowed: {'; '.join(allowed)})" if allowed else ""
                return f"mail {mid} rung, read and idle again{tail}"
            time.sleep(1.0)
        raise StepFailed(f"mail {mid} not read within {TURN_WAIT:.0f}s: {describe(rec)}, wakes {rec.get('wakes')}")

    def resume(self) -> str:
        self.call("kill", id=self.id)
        rec = poll(self.get, is_ended, 30)
        if not is_ended(rec):
            raise StepFailed(f"the kill left it {describe(rec)}")
        # the killed process's own `SessionEnd` lands after the kill; the host agent drops it once a resume
        # has taken the id (TD-822), and the walk still waits for it, a while at most, as belt and braces
        poll(self.get, lambda r: by_hook(r, "exited"), SESSION_END_WAIT)
        rec = self.call(
            "create",
            name=WALK_NAME,
            dir=str(self.work),
            adapter=self.adapter,
            profile=self.profile,
            unattended=True,
            resume=self.adapter_id,
        )
        self.id = rec["id"]
        rec = poll(self.get, lambda r: by_hook(r, "idle") or r.get("state") in ("needs-you", "exited"), FIRST_HOOK_WAIT)
        if not by_hook(rec, "idle"):
            raise StepFailed(f"the resume settled as {describe(rec)}")
        if rec.get("adapter_id") != self.adapter_id:
            raise StepFailed(f"resumed as {rec.get('adapter_id')}, not {self.adapter_id}")
        return f"{self.id} on the same tool session {self.adapter_id}, idle by hook"

    def transcript(self) -> str:
        got = self.call("transcript", id=self.id, turns=20)
        entries = got.get("entries") or []
        prompts = [e.get("text") or "" for e in entries if e.get("kind") == "prompt"]
        missing = [p for p in (SHORT_PROMPT, permission_prompt(self.adapter)) if not any(p in t for t in prompts)]
        if missing:
            raise StepFailed(f"{len(entries)} entries, and the walk's prompts {missing} are not among them")
        kinds = sorted({e.get("kind") for e in entries})
        return f"{len(entries)} entries ({', '.join(map(str, kinds))}), the walk's prompts among them"

    def reader(self) -> Any:
        """The adapter whose reads the last step calls, in this process: it reads the profile from the home
        `SHIFTLEAD_HOME` names, the walk's scratch one."""
        from sessionorc import adapters

        return adapters.get(self.adapter)

    def reads(self) -> str:
        """What a card and the Spend page are drawn from, on the walk's own conversation (design §4.3 *Live, by
        hand*): every read is tried before the step is judged, so one failure never hides the next."""
        ad = self.reader()
        gaps = getattr(ad, "gaps", None) or {}
        held, failed, left = [], [], []
        for name, offer, read in (
            ("context", "context", self.read_context),
            ("prompts", "prompts", self.read_prompts),
            ("spend", "spend", self.read_spend),
            ("usage_for", "usage", self.read_usage),
        ):
            if offer in gaps:
                left.append(f"{name} (the adapter's gap)")
            elif offer == "usage" and self.metered:
                left.append(f"{name} (a metered login has no plan to read)")
            else:
                try:
                    held.append(read(ad))
                except StepFailed as e:
                    failed.append(f"{name}: {e}")
                except Exception as e:  # noqa: BLE001 — a read that breaks is that read's failure; the rest are tried
                    failed.append(f"{name}: {type(e).__name__}: {e}")
        unread = f"; not read: {', '.join(left)}" if left else ""
        if failed:
            raise StepFailed("; ".join(failed) + unread)
        return ", ".join(held) + unread

    def read_context(self, ad: Any) -> str:
        got = ad.context(self.adapter_id, self.work, self.profile)
        tokens, window = (got or {}).get("tokens"), (got or {}).get("window")
        if not (isinstance(tokens, int) and isinstance(window, int) and 0 < tokens <= window):
            raise StepFailed(f"gave {got}, not a size above nought and within its window")
        return f"context {tokens} of {window} tokens"

    def read_prompts(self, ad: Any) -> str:
        got = ad.prompts(self.adapter_id, self.work, self.profile, cursor=0)
        if got is None:
            raise StepFailed("gave None: no transcript found")
        texts = [p.text for p in got[0]]
        missing = [p for p in (SHORT_PROMPT, permission_prompt(self.adapter)) if not any(p in t for t in texts)]
        if missing:
            raise StepFailed(f"gave {len(texts)} prompts, and the walk's {missing} are not among them")
        return f"{len(texts)} prompts, the walk's among them"

    def read_spend(self, ad: Any) -> str:
        from sessionorc.seats import WEIGHTS, weight_for

        got = ad.spend(self.profile, {})
        turns = got.get("turns") or []
        mine = [t for t in turns if t.get("conversation") == self.adapter_id]
        worth = [t for t in mine if t.get("cost") is not None or weight_for(str(t.get("model") or ""), WEIGHTS)]
        if not worth:
            models = sorted({str(t.get("model") or "") for t in mine})
            raise StepFailed(
                f"reason {got.get('reason')}, {len(turns)} turns, {len(mine)} of this conversation"
                f"{f' (models {models})' if mine else ''}, none with a cost or a model that has a weight"
            )
        return f"{len(worth)} turns of this conversation with a cost or a weight"

    def read_usage(self, ad: Any) -> str:
        got = ad.usage_for(self.profile) or {}
        windows = got.get("windows")
        if got.get("reason") != "ok" or not windows:
            raise StepFailed(f"gave {got or None}, not reason ok with a window")
        return f"usage windows {', '.join(str(w.get('label')) for w in windows)}"

    def steps(self) -> tuple[tuple[str, Callable[[], str]], ...]:
        return (
            ("launch", self.launch),
            ("first hook", self.first_hook),
            ("a short prompt", self.prompt),
            ("a permission", self.permission),
            ("a doorbell", self.doorbell),
            ("a resume", self.resume),
            ("the transcript", self.transcript),
            ("the reads", self.reads),
        )

    def run(self) -> bool:
        return all(self.step(name, fn) for name, fn in self.steps())  # stops at the first that fails


def save_capture(capture: Path, dest: Path, sock: str) -> list[Path]:
    """The capture directory's files, and the pane titles on the walk's tmux server, into `dest`."""
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(capture.glob("*.jsonl")):
        shutil.copy2(f, dest / f.name)
        out.append(dest / f.name)
    for f in sorted(capture.glob("panes/*.txt")):
        (dest / "panes").mkdir(exist_ok=True)
        shutil.copy2(f, dest / "panes" / f.name)
        out.append(dest / "panes" / f.name)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        titles = subprocess.run(
            ["tmux", "-L", sock, "list-panes", "-a", "-F", "#{pane_title}"], capture_output=True, text=True, timeout=5
        ).stdout.splitlines()
        (dest / "titles.json").write_text(json.dumps(titles, indent=1) + "\n", encoding="utf-8")
        out.append(dest / "titles.json")
    return out


def save_pane(capture: Path, sock: str, n: int, step: str, sid: str) -> Path:
    """One step's pane (`capture-pane -e`, so a dim placeholder tells from typed text) and the title the
    tool set (a title-fed tool's state is in it, §4.2), as `panes/<n>-<step>.txt` under the capture."""
    tmux = ["tmux", "-L", sock]
    target = f"={sid}:"
    pane = subprocess.run([*tmux, "capture-pane", "-e", "-p", "-t", target], capture_output=True, text=True, timeout=5)
    if pane.returncode:  # the session is gone: no file that looks like a fixture
        raise OSError(f"capture-pane -t {target}: {pane.stderr.strip()}")
    title = subprocess.run(
        [*tmux, "display-message", "-p", "-t", target, "#{pane_title}"], capture_output=True, text=True, timeout=5
    )
    out = capture / "panes" / f"{n}-{step.replace(' ', '-')}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"title: {title.stdout.strip()}\n{pane.stdout}", encoding="utf-8")
    return out


def smoke_line(ok: bool, step: str, said: str, version: str) -> str:
    """The seat smoke's last line, which a PR, an entry or a seat line's PR quotes (design §4.3)."""
    head = "seat smoke: passed" if ok else f"seat smoke: failed — {step}: {' '.join(said.split())[:300]}"
    return f"{head} · {version}"


def smoke_version(ad: Any) -> str:
    """The seat smoke's version (design §4.3 *An upgraded seat tool asks for the smoke*, TD-1650): its seat is
    launched with no `seat`, so its record reads none; the smoke reads through the walked adapter's own
    `tool_version`, in its own environment, before its first step — *version unknown* where it answers none or
    the adapter has no such method."""
    read = getattr(ad, "tool_version", None)
    return (read(dict(os.environ)) if read else None) or "version unknown"


def run_smoke(args: argparse.Namespace, entry: dict[str, Any], start_env: dict[str, str]) -> int:
    """The seat smoke (design §4.3 *The live smoke, unattended*, TD-1648): the real tool launched as an
    unattended seat is, in a scratch clone, with the role's brief; one ask as the person; a pass when a reply
    lands on its thread within ten minutes and the record never read `needs-you`. Kills the seat, stops the
    host agent and removes the scratch home and clone however it ends, unless `--keep`."""
    import seat_run

    from sessionorc import adapters

    version = smoke_version(adapters.get(args.adapter))
    home = look_home.scratch_home("aos-")
    sock = f"ao-smoke-{uuid.uuid4().hex[:8]}"
    agent: subprocess.Popen | None = None
    sid = ""
    call: Callable[..., Any] | None = None
    print(f"conformance: the seat smoke of {args.adapter} on profile {args.profile} ({version})")

    def failed(step: str, said: str) -> int:
        print(smoke_line(False, step, said, version))
        return 1

    try:
        try:
            clone, _bare = seat_run.scratch_clone(ROOT, home)
        except subprocess.CalledProcessError as e:
            return failed("clone", (e.stderr or str(e)).strip())
        print(f"clone: {clone} (of {ROOT}'s HEAD; origin a local bare repository)")
        for line in seat_run.uncommitted(ROOT):
            print(f"uncommitted, not in the clone: {line}")
        try:
            brief = seat_run.compose(
                clone, args.role, args.profile, args.seat, Path(args.brief).resolve() if args.brief else None
            )
        except seat_run.SeatRefused as e:
            print(f"conformance: refused — {e}", file=sys.stderr)
            return 2
        print(f"brief: role {brief.role}, {brief.line}; the seat named {brief.name}")
        write_profiles(home, args.profile, entry)
        env = seat_run.agent_env(agent_env(home, sock, None))
        agent = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "look_home.py"), "--agent", sock], env=env)
        if not look_home.wait_for(lambda: (home / "agent.sock").exists() or agent.poll() is not None, 15):
            return failed("host agent", "it never opened its socket")
        if agent.poll() is not None:
            return failed("host agent", f"it exited {agent.returncode}")
        os.environ.update({k: env[k] for k in ("SHIFTLEAD_HOME", "SHIFTLEAD_TMUX_SOCKET")})
        for k in seat_run.NOT_A_SESSION:  # the smoke is the person
            os.environ.pop(k, None)
        from sessionorc.client import call_sync

        def call(m: str, **p: Any) -> Any:
            return call_sync(m, **p)

        print(f"conformance: SHIFTLEAD_HOME={home}, tmux -L {sock}")
        try:
            rec = seat_run.launch(call, brief, args.adapter, args.profile, clone)
        except Exception as e:  # noqa: BLE001 — a refused create is the step's failure, said
            return failed("launch", f"{type(e).__name__}: {e}")
        sid = rec["id"]
        nonce = seat_run.new_nonce()
        try:
            ask_id = seat_run.ask(sid, seat_run.ask_text(nonce), env)
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            return failed("ask", str(e))
        print(f"launch: {sid}; ask {ask_id} sent as the person, the token {nonce}")
        got = seat_run.watch(lambda: call("get", id=sid), lambda: (call("inbox") or {}).get("entries") or [], ask_id)
        if got.step == "needs-you":
            print(f"pending: {json.dumps((got.record or {}).get('pending'))}")
        if not got.ok:  # what the tool shows, on any failure: a needs-you's dialog, or a launch that never hooked
            print(f"pane ({sid}, capture-pane -e):\n{seat_run.capture_pane(sock, sid)}")
        if not got.ok:
            return failed(got.step, got.said)
        carried = nonce in (got.said or "")
        print(f"reply: {(got.reply or {}).get('id')} — {'carries' if carried else 'does not carry'} the token")
        print(smoke_line(True, "", "", version))
        return 0
    except KeyboardInterrupt:
        return failed("stopped", "interrupted")
    finally:
        hold_signals()
        if sid and call is not None:
            with contextlib.suppress(Exception):
                call("kill", id=sid)
        look_home.stop(agent)
        look_home.end_server(sock)
        if args.keep:
            print(f"kept: {home} (the scratch home, the clone under it)")
        else:
            look_home.remove_home(home)


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def hold_signals() -> None:
    """From here the teardown runs to its end: a second signal must not cut it short and leave a tool running."""
    for sig in STOP_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)


def interrupt_on_signals() -> None:
    """A stop signal ends the run through its `finally`, the walk's and the seat smoke's alike (TD-2102)."""

    def on_signal(_signum, _frame):
        hold_signals()
        raise KeyboardInterrupt

    for sig in STOP_SIGNALS:
        signal.signal(sig, on_signal)


def main(argv: list[str] | None = None) -> int:
    start_env = dict(os.environ)  # read once, before the walk removes SHIFTLEAD_SESSION from its own
    ap = argparse.ArgumentParser(prog="conformance", description=__doc__.split("\n\n")[0])
    ap.add_argument("adapter", help="the adapter to walk, e.g. claude-code")
    ap.add_argument("--profile", help="the profile set aside for the walk (required)")
    ap.add_argument("--capture", action="store_true", help="record the hook and status-line payloads as fixtures")
    ap.add_argument(
        "--smoke",
        action="store_true",
        help="the seat smoke: the real tool launched as an unattended seat, asked once as the person "
        "(never the promote's smoke)",
    )
    ap.add_argument("--role", default="fact-checker", help="the seat smoke's role (default fact-checker)")
    ap.add_argument("--seat", help="the seat smoke's seat line, by name (its brief and name)")
    ap.add_argument("--brief", help="the seat smoke's template in place of the role's (an older brief)")
    ap.add_argument("--keep", action="store_true", help="the seat smoke keeps its scratch home and clone for a look")
    args = ap.parse_args(argv)
    if why := refusal(start_env, args.profile):
        print(f"conformance: refused — {why}", file=sys.stderr)
        return 2
    if not args.smoke and (args.seat or args.brief or args.keep or args.role != "fact-checker"):
        print(
            "conformance: refused — --role, --seat, --brief and --keep are the seat smoke's (--smoke)", file=sys.stderr
        )
        return 2
    if args.smoke and args.capture:
        print("conformance: refused — --capture is the walk's, not the seat smoke's", file=sys.stderr)
        return 2

    from sessionorc import adapters, paths

    adapters.load_all()
    if args.adapter not in adapters.names() or not adapters.has_agent(args.adapter):
        print(f"conformance: refused — {args.adapter!r} is no agent adapter ({adapters.names()})", file=sys.stderr)
        return 2
    try:
        entry = scratch_profile(
            args.adapter, args.profile, paths.home() / "profiles.yml", env=start_env, smoke=args.smoke
        )
    except Refused as e:
        print(f"conformance: refused — {e}", file=sys.stderr)
        return 2
    interrupt_on_signals()
    if args.smoke:
        return run_smoke(args, entry, start_env)

    home = look_home.scratch_home("aoc-")
    sock = f"ao-conf-{uuid.uuid4().hex[:8]}"
    capture = home / "captured" if args.capture else None
    env = agent_env(home, sock, capture)
    agent: subprocess.Popen | None = None

    try:
        work = write_home(home, args.profile, entry)
        if capture is not None:
            capture.mkdir()
        agent = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "look_home.py"), "--agent", sock], env=env)
        if not look_home.wait_for(lambda: (home / "agent.sock").exists() or agent.poll() is not None, 15):
            print("conformance: the host agent never opened its socket", file=sys.stderr)
            return 1
        if agent.poll() is not None:
            print(f"conformance: the host agent exited {agent.returncode}", file=sys.stderr)
            return 1
        os.environ.update({k: env[k] for k in ("SHIFTLEAD_HOME", "SHIFTLEAD_TMUX_SOCKET")})
        os.environ.pop("SHIFTLEAD_SESSION", None)  # the walk is the person
        from sessionorc.client import call_sync

        print(f"conformance: walking {args.adapter} on profile {args.profile} (SHIFTLEAD_HOME={home}, tmux -L {sock})")
        snap = None
        if capture is not None:
            snaps = itertools.count(1)

            def snap(step: str, sid: str) -> None:
                save_pane(capture, sock, next(snaps), step, sid)

        def resize(sid: str, cols: int, rows: int) -> None:
            subprocess.run(
                ["tmux", "-L", sock, "resize-window", "-t", f"={sid}:", "-x", str(cols), "-y", str(rows)],
                capture_output=True,
                timeout=5,
            )

        walk = Walk(
            args.adapter,
            args.profile,
            work,
            lambda m, **p: call_sync(m, **p),
            snap=snap,
            resize=resize,
            metered=entry.get("billing") == "metered",
        )
        ok = walk.run()
        if capture is not None:
            dest = ROOT / "tests" / "conformance" / "fixtures" / args.adapter / "captured"
            for f in save_capture(capture, dest, sock):
                print(f"captured: {f.relative_to(ROOT)}")
        held = sum(1 for _n, good, _s in walk.results if good)
        print(f"conformance: {args.adapter} {'passed' if ok else 'FAILED'} — {held} of {len(walk.steps())} steps held")
        return 0 if ok else 1
    except KeyboardInterrupt:
        print("conformance: stopped", file=sys.stderr)
        return 1
    finally:
        hold_signals()
        look_home.stop(agent)
        look_home.end_server(sock)
        look_home.remove_home(home)


if __name__ == "__main__":
    sys.exit(main())
