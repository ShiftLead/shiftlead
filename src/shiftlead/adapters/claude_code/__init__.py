"""Claude Code adapter (design §4.2, §4.3): hook-fed state, transcript locator, usage, credentials.

Hooks reach a launched session through `claude --settings <hooks.json>`, a per-launch settings
layer, so nothing in the person's own `settings.json` is edited and hand-started sessions are
untouched. The hook command is `shiftlead-hook`, which finds its session from `SHIFTLEAD_SESSION`
in the tmux session's environment.
"""

from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import re
import shlex
import shutil
import sys
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from sessionorc import cadence, paths
from sessionorc.adapters import (
    HANDOFF_TURNS,
    AttemptCall,
    Conversation,
    ExternalSession,
    Gap,
    LaunchSpec,
    Link,
    Prompt,
    Said,
    Transcript,
    account_match,
    handoff_turns,
    model_offer,
    oldest_first,
    plain_name,
    read_version,
    same_home,
    shell_tasks,
    tool_below,
)
from sessionorc.identity import ProcReader
from sessionorc.instants import instant
from sessionorc.models import Confidence, State
from sessionorc.screen import Manifest, Match, painted_text
from sessionorc.tmux import PaneInfo
from shiftlead import profiles as profiles_mod
from shiftlead.profiles import Profile

from . import attempt as attempt_mod
from . import rules as rules_mod
from . import transcript as transcript_mod

HOOK_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PermissionRequest",
    "Notification",
    "Stop",
    "StopFailure",  # a turn ended on an API error: an account's reads needs-you (TD-1747)
    "SubagentStart",
    "SubagentStop",
    "SessionEnd",
    "PostModelSwitch",  # `/model` mid-session: `to_model` is the model in use from now on (TD-031)
)
TRANSCRIPT_TAIL = 256 * 1024  # bytes of transcript read from the end to find the last assistant turn
# Each model's context window in tokens (design §4.3 `context`, TD-190), by the id's prefix — the
# transcript's `message.model` — read only when no status line has reported the window the session runs
# (`context_report`, TD-295). An id not here has no window: the reading shows the tokens alone. Source:
# Claude Code's *Model configuration*, which gives Fable 5 and later, Sonnet 5 and Opus 4.7 and later a
# native 1M window, and Opus 4.6 and Sonnet 4.6 1M only through the `[1m]` model suffix, which
# `message.model` does not show — so those two rows give the default 200k.
CONTEXT_WINDOWS = (
    ("claude-fable-5", 1_000_000),
    ("claude-mythos-5", 1_000_000),
    ("claude-opus-5", 1_000_000),
    ("claude-opus-4-8", 1_000_000),
    ("claude-opus-4-7", 1_000_000),
    ("claude-opus-4-6", 200_000),
    ("claude-sonnet-5", 1_000_000),
    ("claude-sonnet-4-6", 200_000),
    ("claude-haiku-4-5", 200_000),
)
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
SKIP_FLAG = "--dangerously-skip-permissions"  # added to an unattended launch under `permission_prompts: skip`
# the launch with no tools at all (§4.3 *A launch with no tools*): no built-in tool, no MCP server, no skill, and no
# project settings or files of the directory
NO_TOOLS_ARGS = ["--restricted", "--tools", "", "--strict-mcp-config", "--disable-slash-commands"]
# the mode that asks every permission, added under `permission_prompts: all` (§4.2a, §4.3 `asking_args`, TD-823):
# the default, `auto`, lets its classifier allow a command before any hook sees a permission
ASKING_ARGS = ["--permission-mode", "manual"]
ANTHROPIC_DIR = "anthropic"  # a login folder's own `ANTHROPIC_CONFIG_DIR` (`_folder_env`)
CACHE_TTL_ENV = "CLAUDE_CODE_PROMPT_CACHE_TTL"  # the main conversation's cache lifetime (§4.2a, TD-458)
log = logging.getLogger("shiftlead.claude-code")


@dataclass
class Window:
    """One quota window of this tool, as the core and the UI see it (design §4.3, TD-073). The
    label is the adapter's — nothing above reads it, it is only printed."""

    label: str
    pct: int
    resets: str | None


class UsageRefused(Exception):
    """Why the usage endpoint gave no reading (TD-087). `reason` is one of `rate_limited`,
    `no_credentials`, `no_profile` and `error` — a word the core keys on, never prose — and
    `retry_after` is the endpoint's own `Retry-After` in seconds when it sent one. `detail` is the
    cause in a few words — the HTTP status, or the exception and its message — for the log line the
    core writes on a change of reason (TD-1589); nothing keys on it."""

    def __init__(self, reason: str, retry_after: float | None = None, detail: str | None = None):
        super().__init__(reason)
        self.reason, self.retry_after, self.detail = reason, retry_after, detail


def _cause(e: BaseException) -> str:
    """A failed request's cause for the log (TD-1589): `HTTP <code> <reason>` for a status the endpoint
    answered, else the exception's class and message, bounded so a long body never floods the journal."""
    code = getattr(e, "code", None)
    if isinstance(code, int):
        why = str(getattr(e, "reason", "") or "").strip()
        return f"HTTP {code} {why}".strip()[:200]
    msg = str(e).strip()
    return (f"{type(e).__name__}: {msg}" if msg else type(e).__name__)[:200]


def _retry_after(e: Exception) -> float | None:
    """`Retry-After` as seconds, when the endpoint sent one and it is a number. The date form is
    legal HTTP and is not parsed: an unreadable header is None, and the caller doubles instead."""
    try:
        raw = e.headers.get("Retry-After")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return None
    try:
        return max(float(str(raw).strip()), 0.0) if raw else None
    except (TypeError, ValueError):
        return None


@dataclass
class Usage:
    """Every window this account has, worst last or not — the order is the endpoint's. A tool with
    a daily window, three windows or none reports exactly what it has; no field here is Claude's
    shape imposed on it."""

    windows: list[Window]
    fetched: str


def munge(path: Path | str) -> str:
    """Claude Code's project-dir name: every non-alphanumeric character becomes '-'."""
    return re.sub(r"[^a-zA-Z0-9]", "-", str(path))


def _started_s(value: Any) -> float | None:
    """The registry's `startedAt`, epoch milliseconds, in seconds; None where it is absent or not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value / 1000


def config_dir(profile: Profile) -> Path:
    """The profile's config dir, else what Claude Code itself would use: `CLAUDE_CONFIG_DIR` if
    set in this process's environment, else `~/.claude`."""
    return profile.config_dir or Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()


def global_config_file(profile: Profile) -> Path:
    """`.claude.json`: sign-in, MCP servers, per-project state such as trust decisions."""
    # the same fallback as `config_dir()`: under `CLAUDE_CONFIG_DIR` Claude Code keeps `.claude.json` there
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    d = profile.config_dir or (Path(env).expanduser() if env else None)
    return (d / ".claude.json") if d else Path("~/.claude.json").expanduser()


def repository_root(cwd: Path) -> Path | None:
    """The main worktree of the git repository `cwd` is in, read from the `.git` above it without running git
    (`launch` runs on the host agent's loop): a `.git` directory's parent, or, for a linked worktree's `.git` file,
    the parent of its `commondir`. None outside a repository, for a bare one, or where a file cannot be read."""
    for d in (cwd, *cwd.parents):
        dot = d / ".git"
        try:
            if dot.is_dir():
                return d
            if not dot.is_file():
                continue
            line = dot.read_text(encoding="utf-8").strip()
            if not line.startswith("gitdir:"):
                return None
            gitdir = Path(line.removeprefix("gitdir:").strip())
            gitdir = gitdir if gitdir.is_absolute() else d / gitdir
            common = gitdir / "commondir"
            if common.is_file():
                gitdir = gitdir / common.read_text(encoding="utf-8").strip()
            gitdir = Path(os.path.normpath(gitdir))
            return gitdir.parent if gitdir.name == ".git" else None
        except (OSError, ValueError):
            return None
    return None


def _folder_env(folder: Path) -> dict[str, str]:
    """The environment that keeps a sign-in in `folder` (§4.2b `home_env`): `CLAUDE_CONFIG_DIR`, and
    `ANTHROPIC_CONFIG_DIR` inside it, since a Console sign-in with no API key is kept in Anthropic's own
    configuration folder, `~/.config/anthropic` for every login where the variable is unset (TD-3821)."""
    d = Path(folder).expanduser()
    return {"CLAUDE_CONFIG_DIR": str(d), "ANTHROPIC_CONFIG_DIR": str(d / ANTHROPIC_DIR)}


def _console_profile(folder: Path) -> dict | None:
    """The credential of the active Anthropic profile kept in `folder` (`_folder_env`), or None."""
    base = folder / ANTHROPIC_DIR
    try:
        name = (base / "active_config").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        name = ""
    try:
        doc = json.loads((base / "credentials" / f"{Path(name or 'default').name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("access_token") else None


def pretrust(cwd: Path, profile: Profile) -> bool:
    """First-run quirk: mark `cwd` as trusted so the "trust this folder?" dialog never blocks a
    launched session (no hook reports it), and the root of the git repository it is in: since 2.1.347
    Claude Code keys a worktree's trust by that root, records an accepted dialog there, and asks again
    where the root's entry, one it wrote itself, says false (TD-3366). It reads both by the folder's real
    path, so where a symlink is on the way the entry is written there as well as at the path given
    (TD-3368). The home folder is never written as a root: the tool keeps no trust for it.
    A config signed in from the shell (`claude auth login`) has never been through the tool's own first-run
    screens, which would hold a launch at its text-style picker: where a sign-in is recorded they are marked done.
    Read-modify-write of the tool's own file, atomic replace, skipped when every flag is already set.
    Returns True when it wrote."""
    path = global_config_file(profile)
    lock = path.with_name(path.name + ".shiftlead-lock")
    real = Path(os.path.realpath(cwd))
    home = os.path.realpath(Path.home())
    folders = [str(cwd), str(real)]
    # the real path's root is looked up on its own: a link inside one repository can lead into another
    for root in (repository_root(cwd), repository_root(real)):
        if root is not None and os.path.realpath(root) != home:
            folders += [str(root), os.path.realpath(root)]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a") as lk:
            # Serialises shiftlead's own launches. Claude Code does not take this lock, so a
            # rewrite by a running session inside this window is still possible; the window is
            # one read + one write, and losing our flag only means the dialog appears once.
            fcntl.flock(lk, fcntl.LOCK_EX)
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            projects = data.setdefault("projects", {})
            wrote = bool(data.get("oauthAccount")) and "hasCompletedOnboarding" not in data
            if wrote:
                data["hasCompletedOnboarding"] = True
            for folder in folders:
                entry = projects.setdefault(folder, {})
                if entry.get("hasTrustDialogAccepted") is not True:
                    entry["hasTrustDialogAccepted"] = True
                    wrote = True
            if not wrote:
                return False
            tmp = path.with_suffix(".json.shiftlead-tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.chmod(0o600)
            tmp.replace(path)
            return True
    except (OSError, ValueError):
        return False


# agent-cadence's one SessionStart line (design §4.2; cadence §3, 2026-09-11). Byte-identical to the
# line in agent-cadence `files/.claude/settings.json` (as of dev-cadence ddd2f99, TD-1023) — a parity pair:
# the repo's own settings carry it for hand-started sessions, this layer carries it for the sessions
# shiftlead starts. It reads the MAIN checkout — the first entry of `git worktree list --porcelain`,
# computed live, so it is right in a container as on the host; outside a git repo `r` is empty and the
# directory's own path stands in — and has two modes (dev-cadence TD-129). Pinned, where that checkout's
# `docs/cadence.toml` has a `[agent-cadence]` header (`sessionorc.cadence.hook_pinned` reads it the same
# way): `agent-cadence hook session-start` from PATH in the session directory, with one line into the
# context when the launcher cannot run the pin (exit 2) or is not on PATH. Copied: the main checkout's
# runner, guarded by `[ -x ]`, so a directory that is not an agent-cadence consumer runs nothing.
CADENCE_PIN_FAILED = (
    "agent-cadence: the launcher could not run the pin in docs/cadence.toml (it said why above), "
    "so the cadence session-start hooks did not run (TD-129)"
)
CADENCE_NO_LAUNCHER = (
    "agent-cadence: this repo pins agent-cadence in docs/cadence.toml but no agent-cadence launcher is on PATH, "
    "so the cadence session-start hooks did not run; install it once per machine: clone agent-cadence at its "
    "latest tag, then run: install -m 755 launcher/agent_cadence.py ~/.local/bin/agent-cadence"
)
CADENCE_HOOK_LINE = (
    "r=$(git -C \"${CLAUDE_PROJECT_DIR:-.}\" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p'); "
    'f="${r:-$CLAUDE_PROJECT_DIR}/scripts/cadence_hooks.sh"; '
    "if grep -qsE '^[[:space:]]*\\[agent-cadence\\][[:space:]]*(#.*)?$' "
    '"${r:-$CLAUDE_PROJECT_DIR}/docs/cadence.toml"; '
    "then if command -v agent-cadence >/dev/null 2>&1; "
    'then (cd "${CLAUDE_PROJECT_DIR:-.}" && agent-cadence hook session-start); rc=$?; [ "$rc" -ne 2 ] && exit "$rc"; '
    f"echo '{CADENCE_PIN_FAILED}'; else echo '{CADENCE_NO_LAUNCHER}'; fi; "
    'elif [ -x "$f" ]; then "$f" --session-start; fi'
)
# The line before the rename (agent-cadence TD-193): this one under the tool's old name, which every repo
# carried until its rename PR and a worktree branched before it still does. It greps the old table, so in a
# repo pinned under the new one it runs nothing, and doctor reads it as a past vintage.
CADENCE_HOOK_LINE_PRE_RENAME = CADENCE_HOOK_LINE.replace("agent-cadence", "dev" + "-cadence").replace(
    "agent_cadence", "dev" + "_cadence"
)
# The earlier seeds, newest first, which a repo may still carry (design §5 *The seams*): the line before the
# rename, then the private dev-cadence repo's 4316bd4 (2026-09-25, the main checkout's runner) and 267cae5
# (2026-09-11, the directory's own runner).
CADENCE_HOOK_LINES_PAST = (
    CADENCE_HOOK_LINE_PRE_RENAME,
    "r=$(git -C \"${CLAUDE_PROJECT_DIR:-.}\" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p'); "
    'f="${r:-$CLAUDE_PROJECT_DIR}/scripts/cadence_hooks.sh"; if [ -x "$f" ]; then "$f" --session-start; fi',
    'f="$CLAUDE_PROJECT_DIR/scripts/cadence_hooks.sh"; if [ -x "$f" ]; then "$f" --session-start; fi',
)
CADENCE_HOOK_TIMEOUT = 150  # > 5 children × the runner's 25 s child timeout
# A session directory whose own SessionStart already runs agent-cadence's hooks — the one runner
# line, or the pre-2026-09-11 per-hook block — gets the plain layer, or each hook would run twice.
# The legacy block runs only the hooks it names (none added after it was seeded); that worktree
# is current again once its branch carries the runner line. Only `.claude/settings.json` is read:
# agent-cadence seeds the line there and nowhere else (a hand-copied line in settings.local.json
# would run the set twice).
# The status line (design §4.4 *A report*, TD-233): redrawn at least this often, in seconds, so a
# session deep in one long tool run still reports; the flag that makes `shiftlead-hook` the command.
STATUSLINE_REFRESH = 60
STATUSLINE_FLAG = "--statusline"
CADENCE_PINNED_MARKER = "agent-cadence hook session-start"  # the seed's pinned mode (TD-1023)
CADENCE_WIRED_MARKERS = ("scripts/cadence_hooks.sh", "scripts/nudge_user_attention.py", CADENCE_PINNED_MARKER)


def hooks_file(profile: Profile, cadence_line: bool = False, unattended: bool = False, padding: int = 0) -> Path:
    suffix = ("+cadence" if cadence_line else "") + ("+unattended" if unattended else "")
    suffix += f"+pad{padding}" if padding else ""
    return paths.home() / "claude-hooks" / f"{profile.name}{suffix}.json"


def hooks_settings(
    profile: Profile,
    hook_cmd: str = "shiftlead-hook",
    cadence_line: bool = False,
    unattended: bool = False,
    padding: int = 0,
) -> dict:
    """The settings layer passed with `--settings`. Hooks, the status line, and two settings; the
    profile's own settings still apply. With `cadence_line`, SessionStart also runs agent-cadence's hook
    runner (CADENCE_HOOK_LINE). With `unattended`, the tool's own peer messages are refused (design
    §4.10 *The tool's own peer channel*, TD-064): its default holds one behind a deliver-or-deny panel
    that no hook reports and nobody at an unattended pane answers; the sender is told, and `ao msg` is
    the channel, and its prompt suggestions are off (TD-201). An interactive launch keeps the tool's
    defaults — its person is there to answer, and to read a suggestion.

    The status line is `shiftlead-hook --statusline` on every launch (design §4.4 *A report*,
    TD-233): it reports the account's limits and then runs the status line it displaced, whose
    `padding` is carried here since the layer's is the one the tool draws with."""
    hooks: dict[str, list] = {}
    for ev in HOOK_EVENTS:
        # PermissionRequest may block for the whole permission wait; the others must be instant.
        timeout = profile.permission_wait + 15 if ev == "PermissionRequest" else 10
        hooks[ev] = [{"hooks": [{"type": "command", "command": hook_cmd, "timeout": timeout}]}]
    if cadence_line:
        hooks["SessionStart"][0]["hooks"].append(
            {"type": "command", "command": CADENCE_HOOK_LINE, "timeout": CADENCE_HOOK_TIMEOUT}
        )
    layer: dict = {"hooks": hooks}
    layer["statusLine"] = {
        "type": "command",
        "command": f"{shlex.quote(hook_cmd)} {STATUSLINE_FLAG}",
        "refreshInterval": STATUSLINE_REFRESH,
        **({"padding": padding} if padding else {}),
    }
    if unattended:
        layer["crossSessionInbound"] = "refuse"
        # Nobody reads a suggested next prompt at an unattended pane, its generation spends usage
        # after every turn, and it is the suspect for the event that woke an idle grinder four
        # seconds after its Stop (TD-201).
        layer["promptSuggestionEnabled"] = False
    return layer


def repo_wires_cadence(cwd: Path) -> bool:
    """Does `cwd/.claude/settings.json` — the file Claude Code loads for this directory, so in a
    worktree the worktree's own copy — already run agent-cadence's SessionStart hooks? Substring match
    on each SessionStart command; an unreadable or malformed file counts as not wired (the guard in
    CADENCE_HOOK_LINE keeps that harmless). In a pinned repo (`cadence.hook_pinned`) only a command that
    reads the pin counts: a pre-pin line runs a copied runner that is gone, so the layer's line goes
    beside it (design §4.2, TD-1023)."""
    try:
        data = json.loads((cwd / ".claude" / "settings.json").read_text(encoding="utf-8"))
        groups = data.get("hooks", {}).get("SessionStart", [])
        cmds = [str(h.get("command", "")) for g in groups for h in g.get("hooks", [])]
    except (OSError, ValueError, AttributeError, TypeError):
        return False
    markers = (CADENCE_PINNED_MARKER,) if cadence.hook_pinned(cwd) else CADENCE_WIRED_MARKERS
    return any(m in c for c in cmds for m in markers)


def hook_command() -> str | None:
    """The `shiftlead-hook` beside this interpreter, by absolute path, else the one on PATH (design §4.1 *The hook
    needs no `PATH`*, TD-3345): a venv's console scripts sit next to its python, and that directory is on no
    unit's PATH, nor on a container node's (TD-301)."""
    beside = Path(sys.executable).parent / "shiftlead-hook"
    if beside.is_file() and os.access(beside, os.X_OK):
        return str(beside)
    return shutil.which("shiftlead-hook")


def _resolves(command: str) -> bool:
    """Whether a hook command's program is there to run: its first word on `PATH`, or an executable
    file at that path (`ao doctor`'s hooks check, design §4.7)."""
    try:
        prog = shlex.split(command)[0]
    except (ValueError, IndexError):
        return False
    if os.sep in prog:
        return os.path.isfile(prog) and os.access(prog, os.X_OK)
    return shutil.which(prog) is not None


def layer_reading(profile: Profile) -> list[dict]:
    """Each settings layer written for `profile`, one per launch shape (plain, `+cadence`,
    `+unattended`, …): its path, and the commands it names — every hook's and the status line's,
    agent-cadence's own lines left out, of any vintage (TD-507) — with whether each resolves (design §4.7
    **`ao doctor`**
    *hooks*, TD-465). A layer is written at a launch, so a shape never launched has none."""
    out: list[dict] = []
    for p in sorted((paths.home() / "claude-hooks").glob(f"{profile.name}*.json")):
        if p.stem != profile.name and not p.stem.startswith(f"{profile.name}+"):
            continue  # another profile whose name begins with this one's
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            cmds = [str(h.get("command", "")) for g in doc.get("hooks", {}).values() for e in g for h in e["hooks"]]
            cmds.append(str((doc.get("statusLine") or {}).get("command", "")))
        except (OSError, ValueError, AttributeError, TypeError, KeyError) as e:
            out.append({"path": str(p), "error": str(e) or type(e).__name__, "commands": []})
            continue
        # agent-cadence's line of any vintage — a layer last written before its runner line changed keeps the old one
        named = sorted({c for c in cmds if c and not any(m in c for m in CADENCE_WIRED_MARKERS)})
        out.append({"path": str(p), "commands": [{"command": c, "resolves": _resolves(c)} for c in named]})
    return out


def write_hooks_file(profile: Profile, cwd: Path | None = None, unattended: bool = False) -> Path:
    """Write the layer for this launch: the `+cadence` variant when `cwd` does not wire agent-cadence's
    hooks itself, the `+unattended` variant for an unattended launch. Up to four files per profile,
    chosen by name, so concurrent launches never overwrite each other's choice."""
    cadence_line = cwd is not None and not repo_wires_cadence(cwd)
    displaced = displaced_status_line(cwd, config_dir(profile)) if cwd is not None else None
    padding = displaced_padding(displaced)
    p = hooks_file(profile, cadence_line, unattended, padding)
    p.parent.mkdir(parents=True, exist_ok=True)
    cmd = hook_command()
    if cmd is None:
        # A bare name that the launched session cannot resolve either means no state feed at
        # all for this adapter — say so, since nothing downstream can tell.
        log.warning(
            "shiftlead-hook neither beside the interpreter nor on PATH (%s); hooks for profile %s may never fire",
            os.environ.get("PATH"),
            profile.name,
        )
        cmd = "shiftlead-hook"
    layer = hooks_settings(profile, cmd, cadence_line, unattended, padding)
    p.write_text(json.dumps(layer, indent=1), encoding="utf-8")
    return p


def displaced_status_line(cwd: Path, cfg_dir: Path) -> dict | None:
    """The status line the launch's layer displaced (design §4.4 *The person's own status line still
    shows*): the first `statusLine` command named by the directory's `.claude/settings.local.json`,
    its `.claude/settings.json`, then the profile's own `settings.json`. Ours is never the one
    displaced — a file that names `shiftlead-hook --statusline` is passed over, or the command would
    run itself. An unreadable file names none."""
    for f in (cwd / ".claude" / "settings.local.json", cwd / ".claude" / "settings.json", cfg_dir / "settings.json"):
        try:
            line = json.loads(f.read_text(encoding="utf-8")).get("statusLine")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(line, dict) and isinstance(line.get("command"), str) and line["command"].strip():
            if STATUSLINE_FLAG in line["command"] and "shiftlead-hook" in line["command"]:
                continue
            return line
    return None


def displaced_padding(line: dict | None) -> int:
    """The displaced status line's `padding`, a small whole number, else 0."""
    pad = (line or {}).get("padding")
    return int(pad) if isinstance(pad, int | float) and not isinstance(pad, bool) and 0 < pad <= 20 else 0


# The status line's report (design §4.4 *A report*, §4.3 `usage_report`, TD-233): the windows the
# tool hands its status line, by the labels `parse_usage` gives the same windows. A per-model window
# is not in it, and `spend_limit` is a gateway's, not a subscription's.
STATUSLINE_WINDOWS = {"five_hour": "5h", "seven_day": "week"}


def usage_report(payload: dict) -> dict | None:
    """What a session was told about its account's limits, from its status line's stdin:
    `{windows: [{label, pct, resets}], work, sid}` — `pct` to one decimal, `resets` the instant the
    epoch seconds name, `work` the session's running total of API time
    (`cost.total_api_duration_ms`), which grows with each response and by which the command tells a
    fresh report from a redraw, and `sid` the tool's session id, whose running totals those are.
    None when the payload carries no window (an old client, a metered profile, before the session's
    first response)."""
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    windows = []
    for key, label in STATUSLINE_WINDOWS.items():
        w = limits.get(key) if isinstance(limits, dict) else None
        pct = w.get("used_percentage") if isinstance(w, dict) else None
        if not isinstance(pct, int | float) or isinstance(pct, bool):
            continue
        resets = w.get("resets_at")
        try:
            at = datetime.fromtimestamp(float(resets), UTC).replace(microsecond=0)
            iso = at.isoformat().replace("+00:00", "Z")
        except (TypeError, ValueError, OverflowError, OSError):
            iso = None
        windows.append({"label": label, "pct": round(float(pct), 1), "resets": iso})
    if not windows:
        return None
    cost = payload.get("cost")
    work = cost.get("total_api_duration_ms") if isinstance(cost, dict) else None
    ok = isinstance(work, int | float) and not isinstance(work, bool)
    sid = payload.get("session_id")
    return {"windows": windows, "work": work if ok else None, "sid": sid if isinstance(sid, str) else None}


def context_report(payload: dict) -> dict | None:
    """The context the tool tells its status line it runs (design §4.3 `context`, TD-295):
    `{sid, window, tokens}` — `window` from `context_window.context_window_size`, `tokens` the prompt
    `context_window.current_usage` names (input plus both cache counts, as `context` reads a turn),
    None before the session's first response. None when the payload names no window (an old client)."""
    cw = payload.get("context_window") if isinstance(payload, dict) else None
    size = cw.get("context_window_size") if isinstance(cw, dict) else None
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0 or not isinstance(sid, str) or not sid:
        return None
    use = cw.get("current_usage")
    tokens = None
    if isinstance(use, dict):
        try:
            tokens = sum(
                int(use.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            )
        except (TypeError, ValueError):
            tokens = None
    return {"sid": sid, "window": size, "tokens": tokens or None}


def context_file(sid: str) -> Path:
    """Where the status line keeps what `context_report` last read for the tool's session `sid`."""
    return paths.home() / "statusline" / "context" / f"{Path(sid).name}.json"


RULES_FILE = Path(__file__).with_name("screen_rules.toml")
# the vendor's documented install line, the native installer (design §4.2b `install_command`, TD-1971)
INSTALL_LINE = "curl -fsSL https://claude.ai/install.sh | bash"
# what the tool writes into a home of its own: its sign-in record or its credentials (§4.2b `is_home`) — never a
# directory name as plain as `projects/`, which any workspace may hold
HOME_MARKS = (".claude.json", ".credentials.json")
# the model families Claude Code names (its `--model` aliases), newest first (design §4.2b `models`, TD-1971)
FAMILIES = ("fable", "opus", "sonnet", "haiku")
# the families each plan offers, by `planDisplayName`, only where a host has run each (TD-1971: `Ultra` ran all four on
# kmaster, 2026-11-19); a plan not here offers every family, unconfirmed
PLAN_FAMILIES: dict[str, tuple[str, ...]] = {"Ultra": FAMILIES}


def _record(home: Path) -> Path:
    """The sign-in record a launch on `home` reads (§4.2b `identity`, `is_home`): `~/.claude.json` for `~/.claude`,
    the folder's own `.claude.json` otherwise."""
    return Path("~/.claude.json").expanduser() if same_home(home, "~/.claude") else home / ".claude.json"


def model_family(model: object) -> str | None:
    """A model's family by its name — `claude-opus-5-5`, `opus`, `opus[1m]` → `opus`; None for a name it does not
    cover."""
    if not isinstance(model, str):
        return None
    word = re.split(r"[-\[]", model.removeprefix("claude-").lower(), maxsplit=1)[0]
    return word if word in FAMILIES else None


# A launch with no prompt (`ao new` without one, Add entry's **Open a session**) lands at the composer:
# its SessionStart `startup` is no turn, and read as `working` the person's own session sat `working`
# with **→ Steer** in its composer until a first turn's Stop (TD-283). The launch says so in the pane's
# environment, since the payload cannot; a launch with a prompt still reports `working` on its start,
# because its prompt runs at once and its `UserPromptSubmit` may lag the SessionStart hooks.
AT_COMPOSER_ENV = "SHIFTLEAD_AT_COMPOSER"
COMPOSER_GLYPH = "❯"  # the composer's prompt glyph; submitted prompts repeat it above, the composer is the last

# The tool's terminal title (design §4.5a **title**, §4.3 `title()`, TD-074). Claude Code writes the
# conversation's name there — the one a person gave it with the tool's own rename (*Error Checker*),
# else the tool's own summary — behind a status glyph that changes as it works (*✳ Error Checker*,
# seen on a live pane 2026-09-19). The decoration comes off; what is left is a name, unless it is the
# tool's own default or a shell's, in which case there is no name to show.
TITLE_GLYPHS = "✳✻✽✶✢✺✵∗·•●◐◓◑◒"  # the status marks the tool cycles through, and the dots beside them
TITLE_DEFAULTS = frozenset({"claude", "claude code"})  # what it sets before the conversation has a name
# A shell's own title, the usual one on a pane the tool has not renamed: `user@host: ~/dir`.
TITLE_HOSTISH = re.compile(r"^[^\s@]+@[^\s:]+:")


def _undecorated(pane_title: str) -> str:
    """The terminal title with the tool's leading status glyphs and spacing removed. Braille cells
    (U+2800–U+28FF) are the spinner's frames — a glyph by position rather than by character."""
    text = pane_title.strip()
    # One mark, and only when a space follows it — the tool's form is `✳ Name`. A name a person
    # chose may open with a character of its own, so nothing else is taken (review of PR #240).
    if len(text) > 1 and text[1].isspace() and (text[0] in TITLE_GLYPHS or "⠀" <= text[0] <= "⣿"):
        text = text[2:]
    elif text and len(text) == 1 and (text in TITLE_GLYPHS or "⠀" <= text <= "⣿"):
        text = ""
    return text.strip()


def _transcripts(root: str) -> list[str]:
    """Every name under `root` ending `.jsonl`, by a plain `os.scandir` walk (design §4.4 *A stage record is copied by
    its text, and transcripts are listed by a plain walk*): what `sorted(Path(root).rglob("*.jsonl"))` lists, in its
    order, without its path objects. No linked folder is followed, and a folder that vanishes or cannot be read is
    passed over."""
    found: list[str] = []
    stack = [root]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            if entry.name.endswith(".jsonl"):
                found.append(entry.path)
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
            except OSError:
                pass
    # part by part, as paths compare: NUL sorts before anything a name can hold
    return sorted(found, key=lambda path: path.replace("/", "\0"))


def _turn(line: bytes, source: str, offset: int) -> dict | None:
    """One transcript line as a turn (`spend`), or None when it is not an `assistant` entry with a
    `usage`: the four token kinds kept apart, because a coding agent's input is mostly cache reads
    at a tenth of the input rate. `response` is the API response's id: `spend` counts a response once
    within a read, and the home's ledger once across two reads it straddles (TD-151). `conversation`,
    `cwd` and `subagent` say whose turn it is (§4.4 *Spend per seat*, TD-830): the transcript's stem,
    or for a subagent's `<session>/subagents/agent-*.jsonl` its parent session's. An entry whose model
    is `<synthetic>` (the tool's own notice) is no turn."""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("type") != "assistant":
        return None
    msg = d.get("message") if isinstance(d.get("message"), dict) else {}
    usage = msg.get("usage")
    if not isinstance(usage, dict) or msg.get("model") == "<synthetic>":
        return None
    path = Path(source)
    subagent = path.parent.name == "subagents"

    def n(key: str) -> int:
        v = usage.get(key)
        return int(v) if isinstance(v, int | float) and not isinstance(v, bool) and v > 0 else 0

    return {
        "at": d.get("timestamp"),
        "id": str(d.get("uuid") or ""),
        "source": source,
        "offset": offset,
        "model": str(msg.get("model") or ""),
        "input": n("input_tokens"),
        "output": n("output_tokens"),
        "cache_read": n("cache_read_input_tokens"),
        "cache_write": n("cache_creation_input_tokens"),
        "cost": None,
        "response": str(msg.get("id") or ""),
        "conversation": path.parent.parent.name if subagent else path.stem,
        "cwd": str(d.get("cwd") or ""),
        "subagent": subagent or bool(d.get("isSidechain")),
    }


def write_context_file(conversation: str, text: str) -> Path:
    """The start context as the file `--append-system-prompt-file` names (design §4.1 *No prose in the
    argv*, TD-339): under the home beside the launch scripts, owner-only, rewritten at each launch of
    the conversation and removed with the last record that holds it."""
    path = paths.context_file(conversation)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)
    os.chmod(path, 0o600)
    return path


def _is_wrapper(argv: list[str]) -> bool:
    """Whether a child's argv is the tool's command wrapper (§4.3 `background`)."""
    return len(argv) >= 3 and argv[1] == "-c" and "/shell-snapshots/" in argv[2]


class ClaudeCodeAdapter:
    name = "claude-code"
    label = "Claude"  # the tool's display name: the usage chip's first word, never a key (§4.3, TD-122)
    state_source: Confidence = "hook"
    # its per-session scratchpad and background-task files go under the run's scratch (§4.3, §4.6, TD-1944)
    scratch_env: str | None = "CLAUDE_CODE_TMPDIR"
    # rows its repaints move, masked from the liveness clock (design §4.3 *An adapter names its volatile rows*,
    # TD-1475): the spinner line (*✶ Hatching… (4m 50s · ↓ 19.3k tokens …)*), and everything under the
    # composer's lower rule — the mode line and the status line
    volatile_rows = (r"^\s*\S\s+[^()]+…\s*\(", r"^\s*\u2500{8,}")
    volatile_after = r"^\s*\u2500{8,}\s*$"
    # the composer's two rules are masked too, the upper one labelled with the session's name: a resize (a
    # Focus page attaching) repaints them at the new width (TD-1807). The rows that show a turn under way —
    # the spinner line, its *esc to interrupt* — are its busy rows: with none on screen and an empty composer,
    # a tick's `working` or `stalled?` reads `idle` (design §4.2 *A tick's `working` at a waiting composer*)
    busy_rows = (r"^\s*\S\s+[^()]+…\s*\(", r"\besc to interrupt\b")
    start_context = True  # `--append-system-prompt-file`, given at every launch of the conversation (§4.3, TD-283)
    start_context_system = True  # that file is the system prompt's tail: a member's brief moves there (§4.3, TD-1669)
    permission_channel = True  # a pending permission is answered through the hook's decision (§4.3, §4.5a)
    asking_args = ASKING_ARGS  # added to an unattended launch under `permission_prompts: all` (§4.3, TD-823)
    skip_args = [SKIP_FLAG]  # an unattended launch's own, which skip its prompts (§4.3 `skip_args`, TD-2071)
    no_tools_args = NO_TOOLS_ARGS  # the sorter's launch: nothing to act with (§4.3, §4.9f, TD-3636)
    instructions_file = "CLAUDE.md"  # in its home: what a login with its own folder does not load (§4.9e, TD-3418)
    cadence_hook_line = CADENCE_HOOK_LINE  # the repo's own SessionStart is compared with it (§5 *The seams*)
    cadence_hook_lines_past = CADENCE_HOOK_LINES_PAST  # the earlier seeds a repo may still carry (TD-1023)
    # the optional methods it has, tested by the conformance suite (design §4.3, TD-112); no `mail`: a
    # session of this tool is handed its mail by a pane write (§4.10)
    implements = frozenset(
        {
            *("background", "composer", "context", "conversations", "links", "prompts", "spend", "title"),
            *("usage_report", "find", "home_env", "install_command", "signin_command", "is_home", "identity"),
            *("models", "model_family", "new_home", "make_home", "handoff", "credentials_ok", "said"),
            *("attempt_calls", "attempt_home", "attempt_lost", "attempt_renew"),
        }
    )
    marks_errors = True  # a tool result's `is_error` (design §4.3 `read_transcript`, TD-1491)
    credit_url = "https://platform.claude.com/spending/billing"  # the Console's; no documented API reads it (TD-3822)
    # what it leaves out, and why (design §4.3, TD-3522)
    gaps = {"mail": Gap(entry="TD-2598")}
    usage_report = staticmethod(usage_report)  # the status line's windows, read by the hook command (§4.4 *Usage*)

    def __init__(self, binary: str | None = None, rules: Path | None = None):
        self.binary = binary or "claude"
        self.rules = Manifest.load(rules or RULES_FILE)  # design §4.2 scraped fallback (TD-015)

    # -- launch ----------------------------------------------------------------------------------

    def tool_version(self, env: Mapping[str, str]) -> str | None:
        """The tool's version at a seat's launch and in the seat smoke (design §4.3 *An upgraded seat tool asks for
        the smoke*, TD-1650): `--version`'s first line, bounded; None where it cannot say."""
        return read_version(self.binary, env)

    def launch(  # noqa: C901 — TD-3729
        self,
        *,
        profile: str,
        resume: str | None,
        prompt: str | None,
        unattended: bool,
        cwd: Path,
        name: str = "",
        start_context: str | None = None,
        keep_context: bool = False,
        model: str | None = None,
        permission_prompts: str | None = None,
        no_tools: bool = False,
    ) -> LaunchSpec:
        prof = profiles_mod.get(profile or None)
        # a flow stage's word from the record, in the profile's place (§4.3 `launch(permission_prompts=…)`, TD-2973)
        prompts = permission_prompts or prof.permission_prompts
        adapter_id = resume or str(uuid.uuid4())
        pretrust(cwd, prof)
        argv = [self.binary, "--settings", str(write_hooks_file(prof, cwd, unattended))]
        argv += ["--resume", resume] if resume else ["--session-id", adapter_id]
        if name:
            argv += ["--name", name]
        if model or prof.model:  # a launch on a login's model, else the profile's pin (§4.9e, TD-2068)
            argv += ["--model", model or prof.model]
        if no_tools:
            # in place of the skip and asking arguments and of both the login's lists, any of which could hand a
            # tool back (§4.3 *A launch with no tools*, TD-3636). The `--settings` layer above is kept: the hooks
            # still report its state
            argv += self.no_tools_args
        else:
            argv += prof.extra_args
        if unattended and not no_tools:
            # the skip flag only under `permission_prompts: skip`, the default (§4.2a, TD-641): under
            # `ask` the tool's own mode stands, as the person's settings set it; under `all` the asking
            # mode is added, so every prompt meets the person's rules, the director seat and the person
            args = prof.unattended_args or [SKIP_FLAG]
            argv += args if prompts == "skip" else [a for a in args if a != SKIP_FLAG]
            if prompts == "all":
                argv += self.asking_args
        if start_context:
            # the system prompt's tail, not a turn: the tool keeps it in no file of the session's, so
            # a resume is handed it again (design §4.3, TD-283) — by file, never as prose in the argv,
            # which every `pkill -f` on the host reads (design §4.1 *No prose in the argv*, TD-339)
            argv += ["--append-system-prompt-file", str(write_context_file(adapter_id, start_context))]
        elif keep_context and resume:
            # a resume keeps the conversation's file as it stands, a moved brief in it (§4.3, TD-1669)
            argv += ["--append-system-prompt-file", str(paths.context_file(adapter_id))]
        env = {"SHIFTLEAD_PERMISSION_WAIT": str(prof.permission_wait)}
        if not resume:
            env[AT_COMPOSER_ENV] = "1"  # every launch lands at the composer: `startup` reads idle (TD-283, TD-339)
        if prof.config_dir:
            env["CLAUDE_CONFIG_DIR"] = str(prof.config_dir)
            env |= self.home_env(prof.config_dir)  # nothing on the default home, which a profile may still name
        # a metered profile's prompt cache lives an hour (§4.2a, TD-458): the host agent's own key is the
        # person's word and passes for either billing, as the tmux server may carry another environment
        if ttl := os.environ.get(CACHE_TTL_ENV):
            env[CACHE_TTL_ENV] = ttl
        elif prof.metered:
            env[CACHE_TTL_ENV] = "1h"
        # the prompt is typed at the composer by the host agent at the first idle, never passed (TD-339)
        return LaunchSpec(argv=argv, env=env, adapter_id=adapter_id, first_prompt=prompt or None, model=prof.model)

    # -- the reviewer's set (§4.3 *An attempt's home and hosts*) -----------------------------------

    attempt_hosts = attempt_mod.HOSTS

    def attempt_home(self, profile: Profile, path: Path) -> dict[str, str]:
        return attempt_mod.home(config_dir(profile), global_config_file(profile), path)

    def attempt_lost(self, path: Path) -> str | None:
        return attempt_mod.lost(path)

    def attempt_calls(self, path: Path) -> list[AttemptCall]:
        return attempt_mod.calls(path)

    def attempt_renew(self, profile: Profile) -> None:
        attempt_mod.renew(self.binary, self.home_env(config_dir(profile)))

    def rule_matches(
        self, rule: str, tool: str, tool_input: Any, *, cwd: Path | None = None, deny: bool = False
    ) -> bool:
        """Whether one of the person's `permissions:` rules covers this prompt (§4.9b, TD-641)."""
        return rules_mod.matches(rule, tool, tool_input, cwd=cwd, deny=deny)

    def prompt_strings(self, tool: str, tool_input: Any) -> list[str] | None:
        """The command lines and paths a prompt touches, never a file's content (§4.9b, TD-641)."""
        return rules_mod.prompt_strings(tool, tool_input)

    def rule_problem(self, rule: str) -> str | None:
        """Why a `permissions:` rule is not one Claude Code's syntax carries, or None."""
        return rules_mod.problem(rule)

    def classify(self, pane: PaneInfo | None, tail: list[str]) -> State | None:
        m = self.explain(tail)
        return m.state if m else None

    def explain(self, tail: list[str]) -> Match | None:
        """The screen-rule verdict with its evidence (design §4.2, TD-015): what no hook reports —
        the trust dialog, the tool's own limit message. The agent applies it as `scraped` only
        when no fresher hook state exists."""
        return self.rules.explain(tail)

    def composer(self, tail_raw: list[str]) -> str | None:
        """The text painted in the composer (the last `❯` row of a raw tail), stripped; "" when it
        is empty; None when no composer row is on screen (a dialog, a dead pane). Faint text is not
        counted: the tool paints its suggested next prompt — often the session's own last prompt —
        and its first-run placeholder that way (TD-027, measured 2026-09-10 on 2.1.268)."""
        for row in reversed(tail_raw):
            text = painted_text(row).lstrip()
            if text.startswith(COMPOSER_GLYPH):
                return text[len(COMPOSER_GLYPH) :].strip("\xa0 ")
        return None

    def title(self, pane_title: str) -> str | None:
        """The session's name as the tool holds it (design §4.3 `title()`, §4.5a **title**, TD-074):
        the terminal title with the tool's decoration stripped. `None` when what is left is not a
        name — nothing at all, the tool's own default (*Claude Code*), or a shell's `user@host: dir`
        on a pane the tool never titled. Display only: shiftlead never sets it, and a name is set
        where it was set, in the tool's own rename."""
        text = _undecorated(pane_title or "")
        if not text or text.lower() in TITLE_DEFAULTS or TITLE_HOSTISH.match(text):
            return None
        return text

    # -- locators --------------------------------------------------------------------------------

    def transcript_path(self, session_id: str, cwd: Path, profile: Profile | None = None) -> Path | None:
        base = config_dir(profile or profiles_mod.get(None)) / "projects" / munge(cwd)
        p = base / f"{session_id}.jsonl"
        return p if p.is_file() else None

    def transcript_roots(self) -> list[Path]:
        """Every directory Claude Code keeps transcripts under (design §4.3, §9 invariant 16, TD-1945): `projects`
        under `~/.claude`, under `CLAUDE_CONFIG_DIR` where this process has it, and under each of its profiles'
        `config_dir`s, read from the profile file itself, so the disk sweep never removes inside one."""
        dirs = {Path("~/.claude").expanduser(), config_dir(Profile(name="default"))}
        try:
            profs, _ = profiles_mod.load()
        except (OSError, ValueError, yaml.YAMLError):  # an unreadable profile file still names the tool's own
            log.exception("profiles.yml unreadable: transcript roots are the tool's own alone")
            profs = {}
        dirs |= {Path(p.config_dir).expanduser() for p in profs.values() if p.adapter == self.name and p.config_dir}
        return sorted(d / "projects" for d in dirs)

    def _last_turns(self, session_id: str, cwd: Path, profile: str) -> Iterator[dict]:
        """The transcript's top-level `assistant` entries, newest first, from its last
        TRANSCRIPT_TAIL bytes: the one read `model_in_use` and `context` share. Never a sidechain
        entry, which is a subagent's turn rather than the session's; nothing when it cannot tell."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return  # an unknown profile: never fall back to another account's config dir
        p = self.transcript_path(session_id, cwd, prof)
        if p is None:
            return
        try:
            with p.open("rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - TRANSCRIPT_TAIL))
                chunk = f.read()
        except OSError:
            return
        for line in reversed(chunk.splitlines()):
            if b'"assistant"' not in line:
                continue
            try:
                d = json.loads(line)  # the first line of the tail may be a fragment: it just fails
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("type") == "assistant" and not d.get("isSidechain"):
                yield d

    def model_in_use(self, session_id: str, cwd: Path, profile: str = "") -> str | None:
        """The model this session is actually running, from the tail of its transcript: every
        `type: assistant` entry carries `message.model` (TD-031). The entry's own field, never a
        grep — `"model": "sonnet"` also appears inside an Agent call's `tool_input`, where it
        names a *requested subagent* model — and never a sidechain entry, which is a subagent's
        turn rather than the session's. None when it cannot tell, which is never an error."""
        for d in self._last_turns(session_id, cwd, profile):
            model = (d.get("message") or {}).get("model")
            if model and model != "<synthetic>":  # system entries carry that, not a model
                return str(model)
        return None

    def context(self, session_id: str, cwd: Path, profile: str = "") -> dict | None:
        """The session's context size now (design §4.3 `context`, §6 rule 5, TD-190):
        `{tokens, at, window}` from the last top-level turn's `usage` — the prompt that turn sent,
        `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens` — stamped with
        the entry's own time, and the model's window when CONTEXT_WINDOWS knows it. None when it
        cannot tell. No field name of the tool's leaves this method."""
        for d in self._last_turns(session_id, cwd, profile):
            msg = d.get("message") or {}
            usage = msg.get("usage")
            if not isinstance(usage, dict) or msg.get("model") == "<synthetic>":
                continue
            try:
                tokens = sum(
                    int(usage.get(k) or 0)
                    for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
                )
            except (TypeError, ValueError):
                continue
            if tokens <= 0:
                continue
            model = str(msg.get("model") or "")
            window = next((w for prefix, w in CONTEXT_WINDOWS if model.startswith(prefix)), None)
            return self._reported({"tokens": tokens, "at": d.get("timestamp"), "window": window}, session_id)
        return self._reported(None, session_id)

    def background(self, pid: int, proc: ProcReader) -> list[dict] | None:
        """The tool's live background shell tasks under the pane's process `pid` (design §4.3 `background`,
        §4.2 *A background shell task*, TD-766): `[{pid, start, cmd}]`. From `pid`, its own included, down
        to the first process whose `comm` is the binary's name (`comm` keeps 15 characters; `tool_below`);
        then its direct children that are the tool's command wrapper (`<shell> -c` with a
        `/shell-snapshots/` script), `cmd` the argv of the wrapper's first child. An MCP server is a child
        too, never a wrapper. None when no such process is found, which is never an error."""
        tool = tool_below(pid, proc, os.path.basename(self.binary)[:15])
        if tool is None:
            return None
        return shell_tasks([tool], proc, _is_wrapper)

    @staticmethod
    def _reported(reading: dict | None, session_id: str) -> dict | None:
        """`reading` with what the session's status line last reported (TD-295): its window always,
        and its tokens when the report is later than the transcript's turn, or there is no turn."""
        try:
            rep = json.loads(context_file(session_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return reading
        if not isinstance(rep, dict) or not isinstance(rep.get("window"), int):
            return reading
        tokens, at = rep.get("tokens"), rep.get("at")
        if reading is None:
            return {"tokens": tokens, "at": at, "window": rep["window"]} if isinstance(tokens, int) else None
        reading = {**reading, "window": rep["window"]}
        mine, theirs = instant(at), instant(reading.get("at"))
        if isinstance(tokens, int) and tokens > 0 and mine and theirs and mine > theirs:
            reading.update(tokens=tokens, at=at)
        return reading

    def read_transcript(
        self,
        session_id: str,
        cwd: Path,
        profile: str = "",
        *,
        before: int | None = None,
        turns: int = 20,
        raw: bool = False,
    ) -> Transcript | None:
        """The session's transcript as neutral entries (design §4.3 `read_transcript`, TD-165), read
        backwards from `before` — its subagents from the directory the tool writes beside it. None
        when there is no file, or the profile is unknown (never another account's directory)."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        p = self.transcript_path(session_id, cwd, prof)
        if p is None:
            return None
        try:
            return transcript_mod.read(
                p, before=before, turns=turns, raw=raw, subagents=p.with_suffix("") / "subagents"
            )
        except OSError:
            return None

    def handoff(self, transcript: Path) -> list[str] | None:
        """The session's turns as plain text, newest last, read from its transcript file (design §4.9e *The
        handoff is one adapter method*, TD-2069): its last `HANDOFF_TURNS` turns as neutral entries, each turn
        written by `handoff_turns`. None when the file cannot be read."""
        try:
            got = transcript_mod.read(Path(transcript), turns=HANDOFF_TURNS)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):  # a malformed line is no handoff
            return None
        return handoff_turns(got.entries)

    def conversations(self, cwd: Path, profile: str = "") -> list[Conversation] | None:
        """Every conversation the profile holds for `cwd` (design §4.3 `conversations`, TD-1491): each
        `projects/<munged cwd>/*.jsonl` with a timestamped entry, oldest first, whoever started it. None
        when the profile is unknown (never another account's directory), [] when there are none."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        base = config_dir(prof) / "projects" / munge(cwd)
        try:
            files = [p for p in base.glob("*.jsonl") if p.is_file()]
        except OSError:
            return []
        return oldest_first([c for p in files if (c := transcript_mod.conversation(p)) is not None])

    def said(self, needle: str, since: datetime, until: datetime, profile: str = "") -> list[Said] | None:
        """Every line of the assistant's own top-level text that holds `needle`, written in `[since, until)`, in
        every directory the profile's home has (design §4.3 `said`, TD-4123), oldest first. A file not written
        since `since` is passed over unread; a subagent's file is not read. None when the profile is unknown. A
        directory or file that cannot be read raises, so it never reads as no lines."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        root = config_dir(prof) / "projects"
        out: list[Said] = []
        try:
            projects = [d for d in root.iterdir() if d.is_dir()]
        except FileNotFoundError:
            return []  # this home has held no conversation
        for directory in projects:
            for p in directory.iterdir():
                if p.suffix != ".jsonl":
                    continue
                try:
                    if p.stat().st_mtime < since.timestamp():
                        continue
                    found = transcript_mod.said(p, needle, since, until)
                except FileNotFoundError:
                    continue  # the tool removed it under us
                out.extend(Said(p.stem, at, text) for at, text in found)
        return sorted(out, key=lambda s: (instant(s.at) or since, s.conversation))

    def links(self, session_id: str, cwd: Path, profile: str = "", *, cursor: int = 0) -> tuple[list[Link], int] | None:
        """The http/https URLs the session printed past byte `cursor` — its text and its tool results,
        never a person's prompt or a loopback host — and the new cursor (design §4.3 `links`, §4.2
        *The record's `links`*, TD-543). None when there is no file, or the profile is unknown."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        p = self.transcript_path(session_id, cwd, prof)
        if p is None:
            return None
        try:
            return transcript_mod.links(p, cursor)
        except OSError:
            return None

    def prompts(
        self, session_id: str, cwd: Path, profile: str = "", *, cursor: int = 0
    ) -> tuple[list[Prompt], str | None, int] | None:
        """The prompts the session's transcript holds past byte `cursor` at the top level — its meta lines,
        a local command's output, the compaction summary, the interrupt lines and a notice- or reminder-only
        entry left out, a slash command as the line typed — the first text line past `cursor` before any
        prompt, and the new cursor (design §4.3 `prompts`, §4.2 *The record's `prompts`*, TD-976). None when
        there is no file, or the profile is unknown."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        p = self.transcript_path(session_id, cwd, prof)
        if p is None:
            return None
        try:
            return transcript_mod.prompts(p, cursor)
        except OSError:
            return None

    @staticmethod
    def short_model(model: str) -> str:
        """`claude-fable-5-1` → `fable-5-1` (design §4.2a's profile line, TD-031)."""
        return model[len("claude-") :] if model.startswith("claude-") else model

    def registry_entries(self, profile: Profile | None = None) -> list[dict]:
        """Claude Code's own live-session registry (`sessions/<pid>.json`): a cross-check for
        adopted sessions, carrying `status` (busy | idle | shell), `name`, `cwd`, `sessionId`."""
        out = []
        for p in (config_dir(profile or profiles_mod.get(None)) / "sessions").glob("*.json"):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def external_sessions(self) -> list[ExternalSession]:
        """Live Claude Code sessions on this host from its registry, whatever started them.
        Entries whose pid is gone, or is now a different process, are dropped: the registry keeps
        `procStart` in the same clock ticks as /proc/<pid>/stat field 22, so equality means the same
        process (the primary test of agent-cadence's anchor guard; its extra fallbacks for entries
        that predate the field are not reproduced here — those rely on /proc existence, which is
        only meaningful within one pid namespace). Every declared profile's config dir is read
        (each account keeps its own registry under its `CLAUDE_CONFIG_DIR`), once per distinct
        directory (TD-013); a profile only this adapter cares about is one whose adapter is ours."""
        seen: set[Path] = set()
        entries: list[dict] = []
        for prof in profiles_mod.load()[0].values():
            d = config_dir(prof).resolve()
            if prof.adapter != self.name or d in seen:
                continue
            seen.add(d)
            entries.extend(self.registry_entries(prof))
        out: list[ExternalSession] = []
        for e in entries:
            pid, start = e.get("pid"), e.get("procStart")
            if not isinstance(pid, int) or not _pid_alive(pid, start):
                continue
            if e.get("cwd"):
                out.append(
                    ExternalSession(
                        adapter=self.name,
                        cwd=str(e["cwd"]),
                        name=str(e.get("name") or e.get("sessionId") or pid),
                        tool_id=e.get("sessionId"),
                        status=e.get("status"),
                        started=_started_s(e.get("startedAt")),
                    )
                )
        return out

    def temp_roots(self) -> list[Path]:
        """Where Claude Code writes temp files when it runs outside a run's scratch (§4.3, §4.6 *tool temp*)."""
        return [Path(f"/tmp/claude-{os.getuid()}")]

    def temp_entry(self, cwd: Path) -> str | None:
        """The project directory under the temp root for a session working in `cwd`."""
        return munge(cwd)

    # -- account ---------------------------------------------------------------------------------

    def _creds(self, profile: Profile | Path) -> dict | None:
        d = Path(profile).expanduser() if isinstance(profile, (str, os.PathLike)) else config_dir(profile)
        p = d / ".credentials.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("claudeAiOauth")
        except (OSError, ValueError, AttributeError):
            return None

    def _console_elsewhere(self, folder: Path) -> bool:
        """Whether `folder` records a Console sign-in whose credential it does not hold (TD-3821): prepaid billing, no
        key a launch there would run on (`_other_key`) and no sign-in in `.credentials.json`. Never the default home,
        whose credential is rightly in Anthropic's own folder."""
        if same_home(folder, self.default_home(os.environ)) or self._other_key(folder):
            return False
        try:
            account = json.loads(_record(folder).read_text(encoding="utf-8"))["oauthAccount"]
            if account["billingType"] != "prepaid":
                return False
        except (OSError, ValueError, KeyError, TypeError):
            return False
        try:
            held = json.loads((folder / ".credentials.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False
        return isinstance(held, dict) and not any(v for k, v in held.items() if k != "mcpOAuth")

    def _other_key(self, folder: Path) -> bool:
        """Whether a launch on `folder` has a key beside a sign-in of its own: `ANTHROPIC_API_KEY` in the host agent's
        environment, the key a Console sign-in made (`primaryApiKey`), or an `env` key or `apiKeyHelper` in the
        folder's settings."""
        if os.environ.get("ANTHROPIC_API_KEY"):
            return True

        def read(path: Path) -> dict:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
            return doc if isinstance(doc, dict) else {}

        settings = read(folder / "settings.json")
        env = settings.get("env")
        own = isinstance(env, dict) and env.get("ANTHROPIC_API_KEY")
        return bool(own or settings.get("apiKeyHelper") or read(_record(folder)).get("primaryApiKey"))

    def _folder_key(self, profile: Profile | Path) -> bool:
        """Whether the folder's own `settings.json` sets a non-empty `ANTHROPIC_API_KEY` in its `env` — the folder
        alone: not the host agent's environment nor an `apiKeyHelper`, which `_key_set` also counts for a metered
        profile (§4.2b *A login's state*, TD-2774)."""
        d = Path(profile).expanduser() if isinstance(profile, (str, os.PathLike)) else config_dir(profile)
        try:
            doc = json.loads((d / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        env = doc.get("env") if isinstance(doc, dict) else None
        key = env.get("ANTHROPIC_API_KEY") if isinstance(env, dict) else None
        return isinstance(key, str) and bool(key.strip())

    def default_home(self, env: Mapping[str, str]) -> Path:
        """The home a launch uses for a profile naming no `config_dir` (design §4.3's Protocol block, TD-1648):
        `$CLAUDE_CONFIG_DIR`, else `~/.claude` — the variable read from `env` and ignored where `env` holds
        `SHIFTLEAD_SESSION`, a session's being its own launch's. What the walk and the seat smoke refuse."""
        own = None if "SHIFTLEAD_SESSION" in env else env.get("CLAUDE_CONFIG_DIR")
        return Path(own or "~/.claude").expanduser()

    def credentials_ok(self, profile: Profile | Path) -> bool | None:
        """Whether a sign-in can carry on without a person: a profile's config dir, or a home given as a path
        (design §4.2b, TD-1971) — True, False for a dead refresh token, None for no credential. A folder with no
        OAuth record whose own `settings.json` sets `ANTHROPIC_API_KEY` in its `env` answers True: an API key with
        no identity, which §4.2b *A login's state* draws signed in, an account of its own (TD-2774). A Console
        sign-in with no API key is read from the folder's own Anthropic profile, and one the folder records but
        does not hold answers False (TD-3821)."""
        c = self._creds(profile)
        if not c:
            if self._folder_key(profile):
                return True
            d = Path(profile).expanduser() if isinstance(profile, (str, os.PathLike)) else config_dir(profile)
            if p := _console_profile(d):
                exp = p.get("expires_at")
                return (
                    bool(p.get("refresh_token")) or not exp or datetime.fromtimestamp(int(exp), UTC) > datetime.now(UTC)
                )
            return False if self._console_elsewhere(d) else None
        # "Recoverable", not "valid right now": a live refresh token means the tool can refresh
        # the access token itself; only a dead refresh token needs a person to log in again.
        exp = c.get("refreshTokenExpiresAt") or c.get("expiresAt")
        if not exp:
            return True
        return datetime.fromtimestamp(int(exp) / 1000, UTC) > datetime.now(UTC)

    # -- the Tools page's reads (design §4.2b *What the adapter reads*, TD-1971) -----------------

    def find(self) -> str | None:
        """The binary a launch finds, by absolute path, asked without launching (§4.2b): the PATH; None for none."""
        return shutil.which(self.binary)

    def home_env(self, home: Path) -> dict[str, str]:
        """The environment a launch on `home` sets (§4.2b): `_folder_env`, and nothing for the tool's default
        home, as a launch on a profile with no `config_dir` sets nothing (the variable set to `~/.claude` would read
        `~/.claude/.claude.json`, another sign-in record, where the unset launch reads `~/.claude.json`)."""
        if same_home(home, self.default_home(os.environ)):
            return {}
        return _folder_env(home)

    def install_command(self) -> str:
        """The vendor's documented install line (§4.2b), for the person to run."""
        return INSTALL_LINE

    def signin_command(self, billing: str | None = None) -> list[str]:
        """The sign-in command alone, run with `home_env(home)` (§4.2b): `claude auth login`, which ends by itself, on
        the Console for a `metered` login and on claude.ai for a `subscription` one (TD-3822); with no billing the
        tool itself, whose own `/login` asks which."""
        kind = {"metered": "--console", "subscription": "--claudeai"}.get(billing or "")
        return [self.binary, "auth", "login", kind] if kind else [self.binary]

    def is_home(self, path: Path) -> bool:
        """Whether `path` is a home of this tool, by what the tool writes there (§4.2b): its sign-in record — the
        `.claude.json` a launch on it reads, `~/.claude.json` for `~/.claude` (TD-3000) — or its credentials; never a
        repo's `.claude/` of settings alone."""
        p = Path(path).expanduser()
        return _record(p).exists() or any((p / mark).exists() for mark in HOME_MARKS)

    def new_home(self, name: str) -> Path:
        """A new login's suggested folder (§4.2b *How a login is found and made*): `~/.claude-<name>`, beside the
        tool's default; made by nothing here."""
        return Path(f"~/.claude-{name}").expanduser()

    def make_home(self, path: Path) -> None:
        """Make `path` a home a sign-in can write into (§4.2b): the folder alone, 0700 — the tool writes the rest."""
        Path(path).expanduser().mkdir(mode=0o700, parents=True, exist_ok=True)

    def identity(self, home: Path, salt: bytes) -> dict | None:
        """Who `home` is signed in as (§4.2b): the `oauthAccount` of the `.claude.json` a launch on it reads —
        `~/.claude.json` for `~/.claude`, the folder's own otherwise. `match` is the salted `accountUuid` and
        `organizationUuid`, since one person's plan and Console account are two bills (TD-3821); neither ever
        leaves here; `display` is `displayName`, never an email; `plan` `planDisplayName`; `billing` read from
        `billingType`. None with no account recorded (signed out, or an API key alone)."""
        try:
            account = json.loads(_record(Path(home).expanduser()).read_text(encoding="utf-8")).get("oauthAccount")
        except (OSError, ValueError, AttributeError):
            return None
        key = account.get("accountUuid") if isinstance(account, dict) else None
        if not isinstance(key, str) or not key:
            return None
        org = account.get("organizationUuid")
        if isinstance(org, str) and org:
            key = f"{key}\0{org}"
        billing = account.get("billingType")
        if isinstance(billing, str):
            billing = "metered" if billing == "prepaid" else "subscription" if "subscription" in billing else None
        return {
            "match": account_match(salt, key),
            "display": plain_name(account.get("displayName")),
            "plan": account.get("planDisplayName") if isinstance(account.get("planDisplayName"), str) else None,
            "billing": billing if isinstance(billing, str) else None,
        }

    def model_family(self, model: str) -> str | None:
        """The family a model id maps to through this adapter's table (§4.2b): what the switch-over pins a login to
        where every profile on its folder names one model. None where the table has no such model."""
        return model_family(model)

    def models(self, home: Path, plan: str | None) -> dict:
        """The model families the account offers (§4.2b), from `PLAN_FAMILIES`; `default` the family of the `model`
        the home's `settings.json` names, None where it names none (the tool's own default, which no file records)."""
        try:
            named = json.loads((Path(home).expanduser() / "settings.json").read_text(encoding="utf-8")).get("model")
        except (OSError, ValueError, AttributeError):
            named = None
        return model_offer(plan, PLAN_FAMILIES, FAMILIES, model_family(named))

    def doctor_profiles(self) -> list[dict]:
        """What `ao doctor` reads of each profile this adapter runs (design §4.7 **`ao doctor`**
        *hooks* and *profiles*, TD-465), for the host agent, which cannot read `profiles.yml`
        itself: the config dir, the credentials (`credentials_ok`: True, False for a dead refresh
        token, None for none), a metered profile's key, its settings layers (`layer_reading`), and
        the login line that cures a missing credential (`login`).
        `profiles.yml` that does not parse is one entry carrying `error` in its own words."""
        try:
            profs, _ = profiles_mod.load()
        except (OSError, ValueError, TypeError, AttributeError) as e:
            return [{"error": f"profiles.yml: {e}"}]
        out: list[dict] = []
        for prof in profs.values():
            if prof.adapter != self.name:
                continue
            row: dict = {
                "profile": prof.name,
                "account": prof.account or prof.name,
                "config_dir": str(config_dir(prof)),
                "metered": prof.metered,
                "credentials": None if prof.metered else self.credentials_ok(prof),
                "layers": layer_reading(prof),
                # the cure `ao doctor` prints for no credentials: the core names no tool (§4.3)
                "login": " ".join([*(f"{k}={v}" for k, v in self.home_env(config_dir(prof)).items()), "claude"]),
            }
            if prof.metered:
                row["key"] = self._key_set(prof)
            out.append(row)
        return out

    def _key_set(self, profile: Profile) -> bool:
        """Whether a metered profile has something to run on (§4.2a): a Console sign-in its config dir holds (TD-3821),
        or a key (`_other_key`)."""
        d = config_dir(profile)
        return bool(_console_profile(d)) or self._other_key(d)

    def account_for(self, profile: str) -> str | None:
        """The account a profile runs under (§4.2a, TD-122): the core polls usage once per
        account, since one login has one quota however many profiles share it. A profile that
        names no account is its own; an unknown profile, or one naming another adapter, says nothing
        (TD-1581: only the adapter a profile names answers for it)."""
        return profiles_mod.account_of(profile, self.name)

    def profiles(self) -> list[dict]:
        """The profiles naming this adapter, each `{name, account, billing}` (§4.3, TD-1581)."""
        return profiles_mod.for_adapter(self.name)

    def spend(self, profile: str, cursors: dict[str, int] | None = None) -> dict:  # noqa: C901 — TD-3729
        """Spend per turn for any profile (design §4.3 *Spend per turn*, TD-151 slice 2; a subscription's
        for the seat ledger alone, TD-830):
        `{turns, cursors, reason}`, the design's return shape. Every
        transcript under the profile's config directory is read from its cursor (a byte offset; 0
        for one not in `cursors`) to its last whole line, sessions shiftlead did not start and
        subagents' transcripts included, since both are billed. A cursor past its file's end means
        the tool rewrote the file (a compaction does), and it is read from 0 again — dropping what
        was already counted is the home's (§4.4). Each `assistant` entry's `usage` is one turn:
        `{at, id, source, offset, model, input, output, cache_read, cache_write, cost, conversation, cwd,
        subagent}`, `id` the
        entry's `uuid`, `cost` None (the tool does not price its turns; the home does, from the
        profile). One API response is written as one entry per content block, each carrying the
        response's usage, so a read counts a response once — its last entry, keyed by
        `message.id`, which the turn carries as `response`. `reason` is `ok`, or why nothing could be
        read, with the cursors unchanged."""
        before = {str(k): int(v) for k, v in (cursors or {}).items() if isinstance(v, int) and v >= 0}
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return {"turns": [], "cursors": before, "reason": "no_profile"}
        root = config_dir(prof) / "projects"
        if not root.is_dir():
            return {"turns": [], "cursors": before, "reason": f"no transcripts under {root}"}
        turns: list[dict] = []
        after: dict[str, int] = {}
        for key in _transcripts(str(root)):
            start = before.get(key, 0)
            try:
                size = os.stat(key).st_size
                if start > size:
                    start = 0  # rewritten under us: read it again from the top
                if start == size:
                    after[key] = start
                    continue
                with open(key, "rb") as f:
                    f.seek(start)
                    data = f.read(size - start)
            except OSError:
                if key in before:
                    after[key] = before[key]
                continue
            whole = data.rfind(b"\n") + 1  # a line still being written is read next time
            after[key] = start + whole
            by_message: dict[str, dict] = {}
            pos = start
            for line in data[:whole].splitlines(keepends=True):
                offset, pos = pos, pos + len(line)
                if b'"assistant"' not in line:
                    continue
                turn = _turn(line, key, offset)
                if turn is not None:
                    by_message[turn["response"] or turn["id"] or f"@{offset}"] = turn
            turns.extend(by_message.values())
        return {"turns": turns, "cursors": after, "reason": "ok"}

    def billing_for(self, profile: str) -> dict | None:
        """How the profile is billed (design §4.2a, TD-151): `{billing, prices}` as `profiles.yml`
        declares it, which the home reads before the cap rule and to price the turns — it cannot
        read a profile itself. None for a profile that does not resolve."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        return {"billing": prof.billing, "prices": dict(prof.prices)}

    def usage_for(self, profile: str) -> dict | None:
        """The core-facing form of `usage()`: by profile name, as a plain dict —
        `{"windows": [{"label", "pct", "resets"}, ...], "fetched", "reason": "ok"}` (TD-001,
        TD-073), or **why there is no reading** (TD-087): `{"reason": "rate_limited",
        "retry_after": <seconds or None>}`, `{"reason": "no_credentials"}`, `{"reason": "error"}`, with
        `detail` beside the reason when the request failed — its cause, for the log (TD-1589).

        A reason, never prose: *rate-limited*, *no credentials*, *no network* and *no profile*
        were one silence — every failure returned `None` — so the chip stayed empty, the journal
        said nothing, the poll asked again a minute later, and a session at its cap was not marked
        `limited` while the endpoint refused us. The core does not act on the words; it logs a
        change of reason once, backs off on `rate_limited` and keeps the last good reading.
        """
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return {"reason": "no_profile"}
        if prof.metered:
            # §4.2a: a metered profile is never polled for a quota — the endpoint answers
            # `no_credentials` to a key, five minutes apart, forever; its bound is its spend (TD-151)
            return {"reason": "metered"}
        try:
            u = self.usage(prof)
        except UsageRefused as e:
            out: dict = {"reason": e.reason, "retry_after": e.retry_after}
            return out | {"detail": e.detail} if e.detail else out
        # `usage` names a body it cannot read (TD-1904); None is left for a caller that stubs it
        return {**asdict(u), "reason": "ok"} if u else {"reason": "error", "detail": "a body of no known shape"}

    def usage(self, profile: Profile, timeout: float = 10.0) -> Usage | None:
        """This account's quota windows from the OAuth usage endpoint tdgrind already polls —
        for Claude Code the 5-hour and the weekly one, labelled `5h` and `week`. The token never
        touches argv; nothing here gates anything.

        Raises `UsageRefused` with a **reason** for every failure it can name (TD-087): the
        endpoint answers HTTP 429 `rate_limit_error` when the account's allowance is spent — by
        us, by the tool, by anything else on the same account — and a caller told only `None`
        answers it with another request a minute later. **A 200 whose body does not parse is the
        one with no window `parse_usage` can read** (TD-1904): it is refused as `error`, its detail the
        body's keys and the kind of each window it looked for (`_shape`), never their values, so the
        journal says what the endpoint sent in place of the windows.
        """
        import urllib.error
        import urllib.request

        c = self._creds(profile)
        if not c or not c.get("accessToken"):
            raise UsageRefused("no_credentials")
        req = urllib.request.Request(
            USAGE_URL,
            headers={
                "Authorization": f"Bearer {c['accessToken']}",
                "anthropic-beta": "oauth-2025-04-20",
                "User-Agent": "shiftlead (claude-code adapter)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — fixed https URL
                body = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise UsageRefused("rate_limited", _retry_after(e), _cause(e)) from None
            raise UsageRefused("error", detail=_cause(e)) from None
        except Exception as e:  # noqa: BLE001
            raise UsageRefused("error", detail=_cause(e)) from None
        u = parse_usage(body) if isinstance(body, dict) else None
        if u is None:
            raise UsageRefused("error", detail=_shape(body))
        return u


def _pid_alive(pid: int, proc_start: object) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    if proc_start in (None, ""):
        return True  # older entry without the field: existence is all we have
    try:
        actual = int(stat[stat.rindex(")") + 2 :].split()[19])
        return actual == int(proc_start)
    except (ValueError, IndexError):
        return True


# `seven_day_<x>` keys the endpoint reports that are not a model's weekly window
NOT_A_MODEL = {"oauth_apps"}


# the endpoint's account-wide windows, by the labels a reading gives them (`STATUSLINE_WINDOWS`'s too)
ENDPOINT_WINDOWS = {"five_hour": "5h", "seven_day": "week"}


def _pct(v: object) -> int | None:
    """A window's `utilization` as a whole percentage, or None when it carries no number."""
    u = v.get("utilization") if isinstance(v, dict) else None
    ok = isinstance(u, int | float) and not isinstance(u, bool) and math.isfinite(u)  # json reads NaN
    return int(u) if ok else None


def _shape(body: object) -> str:
    """Why a 200 gave no reading (TD-1904): the body's keys and the kind of each account-wide
    window, never a value, bounded for the journal — `a body of no known shape: keys five_hour,
    seven_day; five_hour null, seven_day dict with no number`."""
    if not isinstance(body, dict):
        return f"a body of no known shape: a {type(body).__name__}, not an object"
    keys = ", ".join(sorted(str(k) for k in body)[:12]) or "none"
    kinds = []
    for key in ENDPOINT_WINDOWS:
        if key not in body:
            kind = "missing"
        elif body[key] is None:
            kind = "null"
        else:
            kind = "dict with no number" if isinstance(body[key], dict) else type(body[key]).__name__
        kinds.append(f"{key} {kind}")
    return f"a body of no known shape: keys {keys}; {', '.join(kinds)}"[:200]


def parse_usage(d: dict) -> Usage | None:
    """The endpoint's windows as labelled entries: `5h`, `week` (all models), and every per-model
    weekly window it reports as `week · <Model>` (TD-122) — the account page shows *Fable 17%*
    beside *All models*, and the chip's worst-window rule must see it. Each window is read on its
    own (TD-1904): one the endpoint leaves out or sends empty (`null`, or no number) is not one, an
    account with no five-hour window still has its week, and a body with no window at all is None."""
    if not isinstance(d, dict):
        return None
    windows = []
    for key, label in ENDPOINT_WINDOWS.items():
        pct = _pct(d.get(key))
        if pct is not None:
            windows.append(Window(label=label, pct=pct, resets=d[key].get("resets_at")))
    for key, v in d.items():
        model = key.removeprefix("seven_day_")
        if model == key or not model or model in NOT_A_MODEL or not isinstance(v, dict):
            continue
        pct = _pct(v)
        if pct is not None:
            windows.append(Window(label=f"week · {model.capitalize()}", pct=pct, resets=v.get("resets_at")))
    if not windows:
        return None
    return Usage(windows=windows, fetched=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"))
