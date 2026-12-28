"""Grok Build adapter (design §4.3 *The third adapter: Grok Build*, TD-1550, TD-1637): the launch, the profile's
home and credentials, and the hook file the launch writes into that home.

The tool reads hooks only from files, so the launch writes `<GROK_HOME>/hooks/shiftlead.json` — ShiftLead's own
file in the home's hook directory, beside any of the person's — naming `shiftlead-hook --adapter grok` for every
event the state feed reads. A profile names a `config_dir` of its own (`own_home`, §4.2a), so the person's own
`~/.grok` is never written. Read against the installed 1.0.77 (`50ca579fa996`, 2026-11-14): `--session-id`,
`--resume`, `--always-approve`, `--permission-mode default` and `-m` are its flags.

Every launch runs with `HOME` the launch home (`launch_home`, TD-1836): the person's home by links, but Claude Code's
two user-level settings files, whose `defaultMode` the tool would otherwise run under over the launch's flag.

Registered under the `shiftlead.adapters` entry points (TD-1637 slice 13): the conformance suite tests it against
the hook payloads and panes captured from the installed tool (`tests/conformance/fixtures/grok/`).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import tempfile
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

from sessionorc import logins as logins_mod
from sessionorc import settings as settings_mod
from sessionorc.adapters import (
    HANDOFF_TURNS,
    Conversation,
    ExternalSession,
    Gap,
    LaunchSpec,
    Link,
    Prompt,
    Transcript,
    account_match,
    handoff_turns,
    model_offer,
    plain_name,
    read_version,
    same_home,
    shell_tasks,
    tool_below,
)
from sessionorc.identity import LinuxProc, ProcReader
from sessionorc.instants import instant
from sessionorc.models import Confidence, State
from sessionorc.screen import Manifest, Match, painted_text
from sessionorc.tmux import PaneInfo
from shiftlead import profiles as profiles_mod
from shiftlead.adapters.grok import launch_home as launch_home_mod
from shiftlead.adapters.grok import transcript as transcript_mod
from shiftlead.adapters.grok import usage as usage_mod
from shiftlead.profiles import Profile

NAME = "grok"
RULES_FILE = Path(__file__).with_name("screen_rules.toml")  # what no hook tells (§4.3, TD-3615)
INSTRUCTIONS_FILE = "AGENTS.md"  # in the tool's home (read on 1.0.116: a marker in it reaches the model)
ACTIVE_SESSIONS = "active_sessions.json"  # under each home: the sessions a running `grok` holds open
# a shell command's wrapper, a child of the `grok` process: `<shell> … -c <script>`, the script reading the command
# into this name (captured on 1.0.116)
SHELL_WRAPPER = "__grok_user_cmd"
ADAPTER_FLAG = "--adapter"  # `shiftlead-hook --adapter grok`, read from argv before any import (§4.1)
OWN_HOME = Path("~/.grok")  # the tool's own default home, never written (§4.2a `own_home`)
BINARY = OWN_HOME / "bin" / "grok"  # the install's link, by absolute path (§4.3 `launch`)
INSTALL_LINE = "curl -fsSL https://x.ai/cli/install.sh | bash"  # the person's, by hand (§4.3 *The install*)
HOOK_FILE = Path("hooks") / "shiftlead.json"  # under the profile's GROK_HOME
# what the tool writes into a home of its own: its sign-in (design §4.2b `is_home`, TD-1971) — never a directory
# name as plain as `sessions/`, which another program's folder may hold
HOME_MARKS = ("auth.json",)
# how each `auth_mode` is billed, as `identity` suggests it (§4.2b): a signed-in account's plan (`oidc`, the mode
# `grok login` writes, read off the installed tool's file at the build); an API key comes from the environment and
# writes no entry; another mode says nothing
AUTH_BILLING = {"oidc": "subscription"}
# the model families Grok Build's names carry: `grok-4.7` is `grok`, `grok-4.7-build-fast` is `build-fast` (design §4.2b
# `models`, TD-1971; the names read off its `models_cache.json` on kmaster, 2026-11-19)
FAMILIES = ("grok", "build-fast")
# Grok Build records no plan (`identity`'s `plan` is None), so no row is confirmed: every family, unconfirmed
PLAN_FAMILIES: dict[str, tuple[str, ...]] = {}


def model_family(model: object) -> str | None:
    """A model's family by its name — `grok-4.7` → `grok`, `grok-4.7-build-fast` → `build-fast`; None for a name it
    does not cover."""
    m = re.fullmatch(r"grok-[\d.]+(?:-(.+))?", model) if isinstance(model, str) else None
    if not m:
        return None
    family = m.group(1) or "grok"
    return family if family in FAMILIES else None


# the id each family is launched on where the home's `models_cache.json` names none (§4.9e *The launch on a login*,
# TD-2068): the newest of each family in that file on kmaster, 2026-11-25. Grok Build refuses a bare family.
FAMILY_IDS = {"grok": "grok-4.7", "build-fast": "grok-4.7-build-fast"}
MODELS_CACHE = "models_cache.json"  # under the login's GROK_HOME: `{"models": {<id>: {"info": {"hidden": …}}}}`


def _version(model: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", model.split("-")[1]))


def model_arg(family: str, home: Path | None = None) -> str:
    """The tool's word for a family (§4.3 `model_arg`): the newest id of that family the home's `models_cache.json`
    lists and does not hide, else `FAMILY_IDS`' id; a family it does not know is handed back as given."""
    try:
        listed = json.loads((home / MODELS_CACHE).read_text()).get("models") if home else None
    except (OSError, ValueError, AttributeError):
        listed = None
    ids = [
        m
        for m, v in (listed.items() if isinstance(listed, dict) else ())
        if model_family(m) == family and not (isinstance(v, dict) and (v.get("info") or {}).get("hidden") is True)
    ]
    return max(ids, key=_version) if ids else FAMILY_IDS.get(family, family)


# every event the state feed reads (§4.3 *The state feed*; the guide's *Hook Events*)
HOOK_EVENTS = (
    "SessionStart",
    "SessionEnd",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PermissionDenied",
    "Notification",
    "Stop",
    "StopFailure",
    "StopCancelled",
    "SubagentStart",
    "SubagentStop",
)
HOOK_TIMEOUT_S = 10  # set on every entry, since the tool's defaults differ by event (5, 30, 600, 1.5 s)
ALWAYS_APPROVE = ["--always-approve"]  # an unattended launch under `permission_prompts: skip` (§4.2a)
# the tool's `auto` mode lets a classifier approve a command before any prompt (§4.3 `asking_args`)
ASKING_ARGS = ["--permission-mode", "default"]
# what every launch sets (§4.3): the version pinned, the other tools' hooks and MCP servers off, folder trust
# ungated per process, a first permission prompt's preselection the one call, `SessionEnd`'s hook default
# lifted, and the API-key fallback cleared so an expired sign-in never falls to a key on someone else's bill
LAUNCH_ENV = {
    "GROK_DISABLE_AUTOUPDATER": "1",
    "GROK_CLAUDE_HOOKS_ENABLED": "false",
    "GROK_CURSOR_HOOKS_ENABLED": "false",
    "GROK_CLAUDE_MCPS_ENABLED": "false",
    "GROK_CURSOR_MCPS_ENABLED": "false",
    "GROK_FOLDER_TRUST": "0",
    "GROK_DEFAULT_SELECTED_PERMISSION": "allow_once",
    "GROK_SESSION_END_HOOKS_TIMEOUT_MS": str(HOOK_TIMEOUT_S * 1000),
    "XAI_API_KEY": "",
    "GROK_CODE_XAI_API_KEY": "",
}
NO_HOME = "a Grok profile needs a config_dir of its own"
# The two names a test patches (§4.3 *`launch`*, as Gemini CLI's `MACHINE_LAYER`; Grok's `stub_setup` points both
# into the case's directory): the person's home, which the launch home mirrors, is the host agent's own `HOME`; the
# managed file is Claude Code's, which the tool reads as a project's
PERSON_HOME = Path.home()
MANAGED_SETTINGS = Path("/etc/claude-code/managed-settings.json")
# a project's or the managed file's `env` block wins over the launch's own env (read on 1.0.77, TD-1836: `HOME`, a
# switch, a cleared key and a `GROK_*` name all took the file's value), so under `all` a file naming one refuses
ENV_KEYS = ("HOME", "GROK_", "XAI_")
# The composer (design §4.3 `composer`, read 2026-11-14 on 1.0.77): a rounded box, `╭` its top border and `╰` its
# bottom, its first row `│ ❯ <text>` and a pasted text's further rows under it. A submitted prompt is drawn in the
# history above with the same `❯` and no box, and a permission or question dialog takes the box's place (`┃` rows).
COMPOSER_TOP, COMPOSER_BOTTOM = "╭", "╰"
COMPOSER_ROW = re.compile(r"^\s*│\s*❯ ?")
# The usage-limit dialog (design §4.3 *The limit's dialog*, TD-3626; captured on 1.0.116): a `┃` row that is one of its
# four headings and, below it, the foot naming Shift+x, both in the last `LIMIT_DIALOG_ROWS` rows. `X` closes it with
# nothing chosen; an Enter would take *Upgrade tier*
LIMIT_DIALOG_ROWS = 20
LIMIT_HEADING = re.compile(
    r"┃\s*(?:You hit your weekly limit\.|You['’]ve hit your spending cap\."
    r"|You['’]ve hit the credit limit for your plan\.|You hit your free usage limit\.)"
)
LIMIT_FOOT = re.compile(r"Shift\+x\s*:\s*dismiss")
LIMIT_DISMISS_KEY = "X"
# The terminal title (read 2026-11-14 on 1.0.77): `<name> - grok` at rest, `grok` before the tool names the session,
# `<spinner> - <activity> - <name> - grok` in a turn (a braille spinner glyph) and `⚠  Action Required - <spinner> -
# <activity> - <name> - grok` while a permission waits. A question tool's wait shows the spinner, so the title is
# not read as a state (§4.3 *The title as the check*: `state_in_title` False), only as the session's name.
TITLE_SUFFIX = " - grok"
TITLE_SPINNER = re.compile(r"^[\u2800-\u28ff] - ")
TITLE_ACTION = re.compile(r"^⚠\s+Action Required - ")


def hook_path() -> str:
    """`bin/shiftlead-hook` beside the host agent's own interpreter, never a `PATH` lookup, so a promote keeps it
    and a scratch host agent writes its own venv's path (§4.3 *The hooks*)."""
    return str(Path(sys.executable).parent / "shiftlead-hook")


def hook_settings(hook_cmd: str) -> dict:
    """The hook file's contents: one command, `<hook_cmd> --adapter grok`, on each of `HOOK_EVENTS`, no matcher,
    a 10-second `timeout` each. Nothing in it varies per launch: the hook reads the launch's environment."""
    command = f"{shlex.quote(hook_cmd)} {ADAPTER_FLAG} {NAME}"
    entry = {"type": "command", "command": command, "timeout": HOOK_TIMEOUT_S}
    return {"hooks": {ev: [{"hooks": [dict(entry)]}] for ev in HOOK_EVENTS}}


def write_hook_file(home: Path, hook_cmd: str) -> Path:
    """`<home>/hooks/shiftlead.json`, written when it is missing or differs from the wanted copy, atomically (a
    temporary file renamed over it, since the walk's host agent and the live one can launch on one home). An
    `OSError` is the caller's to refuse the launch with."""
    path = home / HOOK_FILE
    text = json.dumps(hook_settings(hook_cmd), indent=2) + "\n"
    try:
        if path.read_text(encoding="utf-8") == text:
            return path
    except (OSError, UnicodeDecodeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".shiftlead.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


class GrokAdapter:
    name = NAME
    # what it leaves out, and why (design §4.3 *What an adapter leaves out says why*, TD-3522)
    gaps = {
        "mail": Gap(entry="TD-2598"),
        "said": Gap(entry="TD-3908"),
        "permission_channel": Gap(never="a hook can deny or force a prompt, not answer one"),
        "start_context": Gap(never="no hook hands the model text at the start"),
        "start_context_system": Gap(never="no hook hands the model text at the start"),
        "usage_report": Gap(never="the status line's data carries no limit window"),
        "rule_matches": Gap(never="with no permission channel there is no prompt a rule could answer"),
    }
    label = "Grok"  # the tool's display name: the usage chip's first word, never a key (§4.3, TD-122)
    state_source: Confidence = "hook"
    scratch_env: str | None = None  # Grok Build names no temp variable of its own: `TMPDIR` (§4.3, §4.6)
    instructions_file = INSTRUCTIONS_FILE  # what a login with its own folder does not load (§4.9e, TD-3418)
    own_home = OWN_HOME.expanduser()  # a profile names a config_dir of its own (§4.2a, TD-1550)
    permission_channel = False  # a Grok hook cannot answer a prompt (§4.3 *No permission channel*)
    start_context = False  # no Grok hook hands the model context at the start (§4.3 `start_context`)
    asking_args = ASKING_ARGS  # added to an unattended launch under `permission_prompts: all` (§4.3, TD-823)
    skip_args = ALWAYS_APPROVE  # an unattended launch's own, which skip its prompts (§4.3 `skip_args`, TD-2071)
    marks_errors = True  # a tool call's `status` `failed` (design §4.3 `read_transcript`, TD-3614)
    # its `spend` reads a subscription's turns, priced by the tool itself; a metered profile (an API key) has no
    # launch here, so the load refuses one (§4.3 *Sign-in, and the subscription*)
    metered_spend = False
    # the optional methods it has, tested by the conformance suite (design §4.3, TD-112)
    implements: frozenset[str] = frozenset(
        {
            *("composer", "title", "find", "home_env", "install_command", "signin_command", "is_home", "identity"),
            *("models", "model_family", "model_arg", "new_home", "make_home", "handoff", "credentials_ok"),
            *("background", "context", "conversations", "links", "prompts", "spend", "limit_dialog"),
        }
    )
    # its title does not tell a question tool's wait from a turn's spinner (§4.3 *The title as the check*)
    state_in_title = False
    # rows its repaints move, masked from the liveness clock (design §4.3 *An adapter names its volatile rows*):
    # the spinner line (a braille glyph) with its elapsed timer, and a running tool's `◆ <what>… 11s` line
    volatile_rows = (r"^\s*[\u2800-\u28ff]\s", r"^\s*◆ .*…\s+(\d+[hm]\s*)*\d+(\.\d+)?m?s\s*$")

    def __init__(
        self,
        binary: str | None = None,
        hook_cmd: str | None = None,
        rules: Path | str | None = None,
        proc: ProcReader | None = None,
    ):
        self.binary = binary or str(BINARY.expanduser())
        self._hook_cmd = hook_cmd
        self.rules = Manifest.load(rules or RULES_FILE)
        self.proc = proc or LinuxProc()  # whether a listed session's process is alive

    def tool_version(self, env: Mapping[str, str]) -> str | None:
        """The tool's version at a seat's launch (§4.3 *An upgraded seat tool asks for the smoke*, TD-1650)."""
        return read_version(self.binary, env)

    def launch(
        self,
        *,
        profile: str,
        resume: str | None,
        prompt: str | None,
        unattended: bool,
        cwd: Path,
        name: str = "",
        model: str | None = None,
        permission_prompts: str | None = None,
    ) -> LaunchSpec:
        """The binary by absolute path, refused in words where it is missing; `--session-id` with an id of
        ShiftLead's, or `--resume <id>` from the record's directory; `-m` for the profile's model;
        `--always-approve` on an unattended launch under `permission_prompts: skip` only, `asking_args` under
        `all`, refused where a Claude Code file the tool reads would set its mode or env (§4.3). `GROK_HOME` is the
        profile's `config_dir`, and the hook file is written into it first; `HOME` is the launch home, made or
        refreshed here, at create and at resume, and a launch whose launch home cannot be made is refused.
        `permission_prompts`, a flow stage's word from the record, is read in the profile's place (TD-2973)."""
        prof = profiles_mod.get(profile or None)
        prompts = permission_prompts or prof.permission_prompts
        if not prof.config_dir:
            raise ValueError(f"{NO_HOME} ({prof.name})")
        if not Path(self.binary).is_file():
            raise ValueError(f"Grok Build is not installed at {self.binary} — the person installs it: {INSTALL_LINE}")
        if unattended and prompts == "all":
            why = launch_home_mod.all_refusal(cwd, MANAGED_SETTINGS, prof.name, env_keys=ENV_KEYS)
            if why:
                raise ValueError(why)
        home = Path(prof.config_dir).expanduser()
        try:
            write_hook_file(home, self._hook_cmd or hook_path())
        except OSError as e:
            raise ValueError(f"cannot write the Grok hook file into {home / HOOK_FILE}: {e}") from e
        launch_home = launch_home_mod.path_for(home)
        try:
            launch_home_mod.refresh(PERSON_HOME, launch_home)
        except OSError as e:
            raise ValueError(f"Grok's launch home {launch_home} could not be made: {e}") from e
        adapter_id = resume or str(uuid.uuid4())
        argv = [self.binary, *(["--resume", resume] if resume else ["--session-id", adapter_id])]
        if model or prof.model:  # a launch on a login's model, else the profile's pin (§4.9e, TD-2068)
            argv += ["--model", model or prof.model]
        argv += prof.extra_args
        if unattended:
            args = prof.unattended_args or ALWAYS_APPROVE
            argv += args if prompts == "skip" else [a for a in args if a not in ALWAYS_APPROVE]
            if prompts == "all":
                argv += self.asking_args
        env = {"GROK_HOME": str(home), "HOME": str(launch_home), **LAUNCH_ENV}
        # the prompt is typed at the composer by the host agent once `SessionStart` reports (§4.1, TD-339)
        return LaunchSpec(argv=argv, env=env, adapter_id=adapter_id, first_prompt=prompt or None, model=prof.model)

    def classify(self, pane: PaneInfo | None, tail: list[str]) -> State | None:
        return None  # hook-fed: the state comes from the hooks

    def explain(self, tail: list[str]) -> Match | None:
        """The screen-rule verdict on what no hook reports (design §4.3 *The third adapter: Grok Build*, TD-3615):
        the sign-in screen. Blank rows under the last painted one are dropped, so a rule's `region` counts from
        there."""
        rows = [painted_text(r).rstrip() for r in tail]
        while rows and not rows[-1]:
            rows.pop()
        return self.rules.explain(rows)

    def composer(self, tail_raw: list[str]) -> str | None:
        """The text in the composer (design §4.3 `composer`): the `❯` row of the last box on screen, its right
        border and padding stripped; "" when it holds nothing; None when no box is on screen (a permission or
        question dialog in its place) or the box holds no `❯` row. A multi-line text reads as its first row."""
        rows = [painted_text(r) for r in tail_raw]
        top = next((i for i in range(len(rows) - 1, -1, -1) if rows[i].lstrip().startswith(COMPOSER_TOP)), None)
        if top is None:
            return None
        for row in rows[top + 1 :]:
            if row.lstrip().startswith(COMPOSER_BOTTOM):
                return None
            if m := COMPOSER_ROW.match(row):
                return row[m.end() :].rstrip().removesuffix("│").strip("\xa0 ")
        return None

    def limit_dialog(self, tail_raw: list[str]) -> str | None:
        """The key that closes the usage-limit dialog with nothing chosen (design §4.3 `limit_dialog`), where the
        dialog is on screen: a `┃` row that is one of its headings and, below it, its foot's *Shift+x:dismiss*. None
        otherwise, so prose that quotes it in the transcript, which carries neither on such a row, matches nothing."""
        rows = [painted_text(r).strip() for r in tail_raw]
        while rows and not rows[-1]:
            rows.pop()
        rows = rows[-LIMIT_DIALOG_ROWS:]
        head = next((i for i in reversed(range(len(rows))) if LIMIT_HEADING.fullmatch(rows[i])), None)
        if head is None or not any(LIMIT_FOOT.search(r) for r in rows[head + 1 :]):
            return None
        return LIMIT_DISMISS_KEY

    def title(self, pane_title: str) -> str | None:
        """The session's name as the tool holds it (design §4.3 `title`): the title less its ` - grok` suffix and
        any leading *Action Required* and spinner-and-activity parts; None for the bare `grok` the tool writes
        before it names the session, and for a title that is not the tool's (a shell's)."""
        text = (pane_title or "").strip()
        if not text.endswith(TITLE_SUFFIX):
            return None
        text = TITLE_ACTION.sub("", text.removesuffix(TITLE_SUFFIX))
        if TITLE_SPINNER.match(text):
            # the name is the last part: an activity may hold ` - ` (a running command's), a name rarely does
            parts = text.split(" - ")
            text = parts[-1] if len(parts) >= 3 else ""
        return text.strip() or None

    # -- reads (design §4.3 *Reads*) ---------------------------------------------------------------

    def background(self, pid: int, proc: ProcReader) -> list[dict] | None:
        """The tool's live background commands and monitors under the pane's process `pid` (design §4.3
        `background`, §4.2 *A background shell task*): `[{pid, start, cmd}]`, the shell wrappers that are
        children of the first `grok` from there (`tool_below`). A foreground command's looks the same, so the
        core reads only at rest. None when no `grok` is found."""
        tool = tool_below(pid, proc, os.path.basename(self.binary)[:15])
        if tool is None:
            return None
        return shell_tasks([tool], proc, _is_wrapper)

    def external_sessions(self) -> list[ExternalSession]:
        """Live Grok sessions on this host, whatever started them (design §4.3 *Reads*): each home's
        `active_sessions.json` — every profile's, and the tool's own default, where a hand-started `grok` runs.
        A row whose process is gone, or is now another (`pid_start` is its start in clock ticks), is dropped.
        One per process and directory, the last opened: a `/clear` leaves the conversation before it listed
        beside the new one, in its directory, and only the new one's id is a record's; one process holds other
        sessions open in other directories (`/fork --worktree`), each its own row here. Raises on a list that
        cannot be read, so the core holds this adapter blind rather than see nobody."""
        profs, _ = profiles_mod.load()
        homes = [Path(p.config_dir).expanduser() for p in profs.values() if p.adapter == self.name and p.config_dir]
        homes.append(self.default_home(os.environ))
        newest: dict[tuple[int, int, str], tuple[str, Path, dict]] = {}
        seen: set[Path] = set()
        for home in homes:
            if home.resolve() in seen:
                continue
            seen.add(home.resolve())
            try:
                rows = json.loads((home / ACTIVE_SESSIONS).read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            for row in rows:
                pid, start, sid = row.get("pid"), row.get("pid_start"), row.get("session_id")
                if not (isinstance(pid, int) and isinstance(sid, str) and row.get("cwd")):
                    continue
                st = self.proc.stat(pid)
                if st is None or st.start != start:
                    continue
                opened = str(row.get("opened_at") or "")
                key = (pid, start, str(row["cwd"]))
                if key not in newest or opened > newest[key][0]:
                    newest[key] = (opened, home, row)
        out = []
        for opened, home, row in newest.values():
            sid = row["session_id"]
            log_path = transcript_mod.find(transcript_mod.sessions_root(home), sid)
            title = transcript_mod.summary(log_path).get("generated_title") if log_path else None
            at = instant(opened)
            out.append(
                ExternalSession(
                    adapter=self.name,
                    cwd=str(row["cwd"]),
                    name=title if isinstance(title, str) and title else sid,
                    tool_id=sid,
                    status=None,  # the list says nothing of what the session is doing
                    started=at.timestamp() if at else None,
                )
            )
        return out

    def transcript_roots(self) -> list[Path]:
        """Every directory Grok Build keeps transcripts under (design §4.3, §9 invariant 16, TD-1945): each of its
        profiles' `<config_dir>/sessions`, read from the profile file itself; none for a profile with no
        `config_dir`, which launches nothing (never the person's own `~/.grok`)."""
        profs, _ = profiles_mod.load()
        homes = {Path(p.config_dir).expanduser() for p in profs.values() if p.adapter == self.name and p.config_dir}
        return sorted(transcript_mod.sessions_root(h) for h in homes)

    def transcript_path(self, session_id: str, cwd: Path, profile: Profile | str | None = None) -> Path | None:
        """The session's log under the profile's home, found by the session id's own directory
        (`sessions/*/<id>/updates.jsonl`), never by encoding `cwd`; None where there is none or the profile names no
        home of its own (never the person's `~/.grok`)."""
        prof = _profile(profile)
        if prof is None or not prof.config_dir:
            return None
        return transcript_mod.find(transcript_mod.sessions_root(Path(prof.config_dir).expanduser()), session_id)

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
        """The session's log as neutral entries (design §4.3 `read_transcript`). None when there is no log, or the
        profile is unknown."""
        p = self.transcript_path(session_id, cwd, profile)
        if p is None:
            return None
        try:
            return transcript_mod.read(p, before=before, turns=turns, raw=raw)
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

    def model_in_use(self, session_id: str, cwd: Path, profile: str = "") -> str | None:
        """`summary.json`'s model beside the session's log (design §4.3 *Reads*), so a seat with `model:` unset still
        names its model; None where there is no log or it names none."""
        p = self.transcript_path(session_id, cwd, profile)
        return None if p is None else transcript_mod.model(p)

    def context(self, session_id: str, cwd: Path, profile: str = "") -> dict | None:
        """The session's context size now (design §4.3 `context`, §6 rule 5). None when it cannot tell."""
        p = self.transcript_path(session_id, cwd, profile)
        if p is None:
            return None
        prof = _profile(profile)
        return transcript_mod.context(p, Path(prof.config_dir).expanduser())

    def conversations(self, cwd: Path, profile: str = "") -> list[Conversation] | None:
        """Every session the profile's home holds for `cwd`, oldest first, a subagent's left out (design §4.3
        `conversations`). None when the profile is unknown or names no home, [] when there are none."""
        prof = _profile(profile)
        if prof is None or not prof.config_dir:
            return None
        return transcript_mod.conversations(transcript_mod.sessions_root(Path(prof.config_dir).expanduser()), cwd)

    def links(self, session_id: str, cwd: Path, profile: str = "", *, cursor: int = 0) -> tuple[list[Link], int] | None:
        """The http/https URLs the session printed past byte `cursor` and the new cursor (design §4.3 `links`).
        None when there is no log, or the profile is unknown."""
        p = self.transcript_path(session_id, cwd, profile)
        if p is None:
            return None
        try:
            return transcript_mod.links(p, cursor)
        except OSError:
            return None

    def prompts(
        self, session_id: str, cwd: Path, profile: str = "", *, cursor: int = 0
    ) -> tuple[list[Prompt], str | None, int] | None:
        """The prompts the log holds past byte `cursor`, the first reply line before any of them and the new
        cursor (design §4.3 `prompts`). None when there is no log, or the profile is unknown."""
        p = self.transcript_path(session_id, cwd, profile)
        if p is None:
            return None
        try:
            return transcript_mod.prompts(p, cursor)
        except OSError:
            return None

    def spend(self, profile: str, cursors: dict[str, int] | None = None) -> dict:
        """Spend per turn for a profile (design §4.3 *Spend per turn*): `{turns, cursors, reason}`, every log under
        the profile's home read from its cursor, sessions ShiftLead did not start included; a subagent's log is
        not read by itself: its usage is in its parent's turn, or `transcript.turns` reads it at the parent's.
        `reason` is `ok`, or why nothing could be read, with the cursors unchanged."""
        before = {str(k): int(v) for k, v in (cursors or {}).items() if isinstance(v, int) and v >= 0}
        prof = _profile(profile)
        if prof is None or not prof.config_dir:
            return {"turns": [], "cursors": before, "reason": "no_profile"}
        root = transcript_mod.sessions_root(Path(prof.config_dir).expanduser())
        if not root.is_dir():
            return {"turns": [], "cursors": before, "reason": f"no sessions under {root}"}
        try:
            files = sorted(root.glob(f"*/*/{transcript_mod.LOG}"))
        except OSError as e:
            return {"turns": [], "cursors": before, "reason": f"unreadable: {root}: {type(e).__name__}"}
        turns: list[dict] = []
        after: dict[str, int] = {}
        for p in files:
            key = str(p)
            try:
                if p.stat().st_size == before.get(key, -1):
                    after[key] = before[key]
                    continue
                doc = transcript_mod.summary(p)
                if transcript_mod.is_subagent(doc):
                    continue
                got, after[key] = transcript_mod.turns(p, before.get(key, 0), p.parent.name, transcript_mod.cwd_of(doc))
            except OSError:
                if key in before:
                    after[key] = before[key]
                continue
            turns.extend(got)
        return {"turns": turns, "cursors": after, "reason": "ok"}

    def account_for(self, profile: str) -> str | None:
        """The account a profile naming this adapter runs under (§4.2a); None for any other (TD-1581)."""
        return profiles_mod.account_of(profile, NAME)

    def profiles(self) -> list[dict]:
        """The profiles naming this adapter, each `{name, account, billing}` (§4.3, TD-1581)."""
        return profiles_mod.for_adapter(NAME)

    def usage_for(self, profile: str) -> dict | None:
        """`usage` by profile name, the core's form (§4.3, TD-3627): `{windows, fetched, reason: "ok"}`, or why there
        is no reading. A metered profile is never asked (§4.2a)."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return {"reason": "no_profile"}
        if prof.metered:
            return {"reason": "metered"}
        return self.usage(prof)

    def usage(self, profile: Profile, timeout: float = usage_mod.TIMEOUT_S) -> dict:
        """The plan's usage, asked of the tool with no session in the profile's home (§4.3 *The plan's usage*). A
        signed-out home starts no process."""
        if not profile.config_dir:
            return {"reason": "no_profile"}
        home = Path(profile.config_dir).expanduser()
        if self.credentials_ok(home) is not True:
            return {"reason": "no_credentials"}
        env = {**os.environ, **self.home_env(home), **LAUNCH_ENV}
        return usage_mod.read(self.binary, env, home, timeout)

    def billing_for(self, profile: str) -> dict | None:
        """How the profile is billed (design §4.2a, TD-151): `{billing, prices}` as `profiles.yml` declares it.
        None for a profile that does not resolve."""
        try:
            prof = profiles_mod.get(profile or None)
        except (KeyError, ValueError):
            return None
        return {"billing": prof.billing, "prices": dict(prof.prices)}

    def default_home(self, env: Mapping[str, str]) -> Path:
        """The home a launch would use with no `config_dir` (§4.3's Protocol block, TD-1648): `$GROK_HOME`, else
        `~/.grok`, the variable ignored where `env` holds `SHIFTLEAD_SESSION`, a session's being its own
        launch's. What the walk and the seat smoke refuse."""
        own = None if "SHIFTLEAD_SESSION" in env else env.get("GROK_HOME")
        return Path(own).expanduser() if own else self.own_home

    def credentials_ok(self, profile: Profile | Path) -> bool | None:
        """Whether the home is signed in: `<GROK_HOME>/auth.json` holds an entry (§4.3 *Sign-in*). The home is a
        profile's `config_dir`, or one given as a path (design §4.2b, TD-1971). False for an emptied file, which the
        tool leaves where a sign-in can no longer be renewed (TD-3627); None where there is no file or it cannot be
        read, or the profile names no home. Signing a home in is the person's (`GROK_HOME=<dir> grok login`)."""
        home = profile if isinstance(profile, (str, os.PathLike)) else profile.config_dir
        if not home:
            return None
        try:
            text = (Path(home).expanduser() / "auth.json").read_text(encoding="utf-8")
            doc = json.loads(text) if text.strip() else {}
        except (OSError, ValueError):
            return None
        if not isinstance(doc, dict):
            return None
        return any(isinstance(entry, dict) and entry for entry in doc.values())

    # -- the Tools page's reads (design §4.2b *What the adapter reads*, TD-1971) -----------------

    def find(self) -> str | None:
        """The binary a launch finds (§4.2b): the install's link, by absolute path, as `launch` runs it; None where
        it is missing."""
        return self.binary if Path(self.binary).is_file() else None

    def home_env(self, home: Path) -> dict[str, str]:
        """The environment a launch on `home` sets (§4.2b): `GROK_HOME`, with `HOME` its launch home beside it
        (`launch_home.path_for`, made by the launch, not here); nothing for the tool's default home."""
        if same_home(home, self.default_home(os.environ)):
            return {}
        h = Path(home).expanduser()
        return {"GROK_HOME": str(h), "HOME": str(launch_home_mod.path_for(h))}

    def install_command(self) -> str:
        """The vendor's documented install line (§4.2b, §4.3 *The install*), for the person to run."""
        return INSTALL_LINE

    def signin_command(self, billing: str | None = None) -> list[str]:
        """The sign-in command alone, run with `home_env(home)` (§4.2b): `grok login`."""
        return [self.binary, "login"]

    def is_home(self, path: Path) -> bool:
        """Whether `path` is a home of this tool, by what the tool writes there (§4.2b): its sign-in — never
        ShiftLead's own hook file alone."""
        p = Path(path).expanduser()
        return any((p / mark).exists() for mark in HOME_MARKS)

    def new_home(self, name: str) -> Path:
        """A new login's suggested folder (§4.2b *How a login is found and made*): `~/.config/grok-<name>`; made by
        nothing here."""
        return Path(f"~/.config/grok-{name}").expanduser()

    def make_home(self, path: Path) -> None:
        """Make `path` a home a sign-in can write into (§4.2b): the folder alone, 0700 — `grok login` writes the
        rest, and its launch home beside it is the launch's to make."""
        Path(path).expanduser().mkdir(mode=0o700, parents=True, exist_ok=True)

    def identity(self, home: Path, salt: bytes) -> dict | None:
        """Who `home` is signed in as (§4.2b): the entry of its `auth.json` — the account key is the entry's
        `user_id` (the entry is stored under the issuer and client id, the same for every account), which never
        leaves here but salted as `match`; `display` its `first_name`; no `plan`, which the tool does not name;
        `billing` read from `auth_mode`. None with no entry holding a user id."""
        try:
            doc = json.loads((Path(home).expanduser() / "auth.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        entries = [e for e in doc.values() if isinstance(e, dict)] if isinstance(doc, dict) else []
        entry = next((e for e in entries if isinstance(e.get("user_id"), str) and e["user_id"]), None)
        if entry is None:
            return None
        return {
            "match": account_match(salt, entry["user_id"]),
            "display": plain_name(entry.get("first_name")),
            "plan": None,
            "billing": AUTH_BILLING.get(entry.get("auth_mode") if isinstance(entry.get("auth_mode"), str) else ""),
        }

    def model_family(self, model: str) -> str | None:
        """The family a model id maps to through this adapter's table (§4.2b): what the switch-over pins a login to
        where every profile on its folder names one model. None where the table has no such model."""
        return model_family(model)

    def model_arg(self, family: str, home: Path | None = None) -> str:
        """The id a launch on a login hands `--model` for a family (§4.3, §4.9e): `model_arg`, the inverse of
        `model_family`."""
        return model_arg(family, home)

    def models(self, home: Path, plan: str | None) -> dict:
        """The model families the account offers (§4.2b), from `PLAN_FAMILIES`; `default` None, since no file of the
        home names the tool's default model."""
        return model_offer(plan, PLAN_FAMILIES, FAMILIES, None)

    def doctor_profiles(self) -> list[dict]:
        """What `ao doctor` reads of each Grok profile (design §4.7, §4.3 *Reads*): its home and whether it is
        signed in (`auth.json`), with the person's login line as the cure. A profile with no `config_dir` of its
        own, or a metered one, never gets here: the load refuses it (§4.2a), and that refusal is the one row. An
        `XAI_API_KEY` or `GROK_CODE_XAI_API_KEY` in the host agent's environment is noted, since each launch clears
        it; so are the person's `~/.claude` settings that no longer reach a Grok launch (its `permissions` rules for
        every profile, its `defaultMode` for one under `ask`), and a managed file that refuses every launch of a
        profile under `all` (TD-1836)."""
        try:
            profs, _ = profiles_mod.load()
        except (OSError, ValueError, TypeError, AttributeError) as e:
            return [{"error": f"profiles.yml: {e}"}]
        keys = [k for k in ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY") if os.environ.get(k)]
        mine = launch_home_mod.home_settings(PERSON_HOME)
        rules = [p for p, doc in mine if _has_rules(doc)]
        modes = [p for p, doc in mine if _has_mode(doc)]
        flows = _flow_words() if logins_mod.switched() else None
        out: list[dict] = []
        for prof in profs.values():
            if prof.adapter != self.name:
                continue
            home = Path(prof.config_dir).expanduser() if prof.config_dir else None
            row: dict = {
                "profile": prof.name,
                "account": prof.account or prof.name,
                "config_dir": str(home) if home else None,
                "metered": prof.metered,
                "credentials": self.credentials_ok(prof),
                "login": f"GROK_HOME={home} {self.binary} login" if home else None,
            }
            notes = []
            if keys:
                notes.append(f"{' and '.join(keys)} set in the host agent's environment; each launch clears it")
            if rules:
                notes.append(
                    f"the permissions rules in {' and '.join(map(str, rules))} do not reach {prof.name}: a Grok "
                    "launch runs in its launch home, which holds neither file"
                )
            # on a switched host a login holds no word: the teams' flows that list it say it (§4.2a, TD-2973)
            words = {prof.permission_prompts} if flows is None else flows(self._login_key(prof.name))
            if "ask" in words and modes:
                notes.append(
                    f"the defaultMode in {' and '.join(map(str, modes))} does not reach {prof.name}: its mode is the "
                    "managed file's or a project's defaultMode, else its home's config.toml's, else the tool's default"
                )
            if "all" in words:
                why = launch_home_mod.file_refusal(MANAGED_SETTINGS, prof.name, env_keys=ENV_KEYS)
                if why:
                    notes.append(f"every unattended launch is refused: {why}")
            if notes:
                row["note"] = "; ".join(notes)
            out.append(row)
        return out

    def _login_key(self, profile: str) -> str:
        """The login key a switched host's profile is read under (`logins.profile_name`): its bare name, or the key
        itself where two tools share the name."""
        return profile if ":" in profile else logins_mod.key(self.name, profile)

    def setup_note(self) -> dict | None:
        """What the host agent tells the person once per key (§4.3 `launch`): None with no Grok profile; `key` None
        where the binary is there; else the missing binary's path as `key` and the note's `text`. The binary is the
        machine's, not a home's, so one note covers every Grok profile."""
        try:
            profs, _ = profiles_mod.load()
        except (OSError, ValueError, TypeError, AttributeError):
            return None
        if not any(p.adapter == self.name for p in profs.values()):
            return None
        if Path(self.binary).is_file():
            return {"key": None}
        text = (
            f"Grok Build is not installed at {self.binary}, so a Grok session is refused. The install is yours, "
            f"by hand, once on this machine (it checks no checksum, edits your shell's rc file and links grok in "
            f"~/.grok/bin):\n\n{INSTALL_LINE}\n\nthen sign each Grok profile's home in: "
            "GROK_HOME=<its config_dir> grok login (design §4.3)."
        )
        return {"key": f"missing:{self.binary}", "text": text}


def _is_wrapper(argv: list[str]) -> bool:
    """Whether a child's argv is the tool's command wrapper (§4.3 `background`): the script after `-c`."""
    return "-c" in argv[:-1] and SHELL_WRAPPER in argv[argv.index("-c") + 1]


def _has_rules(doc: dict) -> bool:
    perms = doc.get("permissions")
    return isinstance(perms, dict) and any(perms.get(k) for k in ("allow", "deny", "ask"))


def _flow_words() -> Callable[[str], set[str]]:
    """A login key's `prompts` words from the teams' flows, read once a `doctor_profiles` (§4.3, TD-2973)."""
    from shiftlead import stage_tick  # the stage pass's reading, imported at the call: an adapter loads early

    doc = settings_mod.load()
    return lambda login: stage_tick.login_prompts(login, doc)


def _has_mode(doc: dict) -> bool:
    perms = doc.get("permissions")
    return "defaultMode" in doc or (isinstance(perms, dict) and "defaultMode" in perms)


def _profile(profile: Profile | str | None) -> Profile | None:
    """The profile itself, or by name; None for one that does not resolve (never another account's home)."""
    if isinstance(profile, Profile):
        return profile
    try:
        return profiles_mod.get(profile or None)
    except (KeyError, ValueError):
        return None
