"""The adapter contract as the host agent sees it, plus the `shell` adapter and the registry.

`sessionorc` knows nothing about any particular tool. Hook-fed adapters (Claude Code, …) live in
`shiftlead.adapters.*` and register through the `shiftlead.adapters` entry-point group.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from sessionorc import identity
from sessionorc.identity import ProcReader
from sessionorc.instants import instant
from sessionorc.models import Confidence, State
from sessionorc.tmux import PaneInfo

log = logging.getLogger("shiftlead.adapters")

SHELLS = {"bash", "zsh", "sh", "fish", "dash", "ksh"}

# the walk every `background` reads by (design §4.3 `background`): how many processes it passes looking for the tool,
# and how much of a task's command line it keeps
SHELL_WALK_NODES = 256
SHELL_CMD_LEN = 120


def tool_below(pid: int, proc: ProcReader, comm: str) -> int | None:
    """The first process from the pane's `pid`, its own included, whose `comm` is `comm` — the pane's own for an ao
    launch, a descendant under a hand-started shell — breadth first, bounded by `identity.WALK_LIMIT` levels and
    `SHELL_WALK_NODES` processes. None where there is none."""
    level, seen = [int(pid)], 0
    for _ in range(identity.WALK_LIMIT):
        found = next((p for p in level if proc.comm(p) == comm), None)
        if found is not None or not level or seen > SHELL_WALK_NODES:
            return found
        seen += len(level)
        level = [c for p in level for c in proc.children(p) or ()]
    return None


def shell_tasks(parents: list[int], proc: ProcReader, is_wrapper: Callable[[list[str]], bool]) -> list[dict]:
    """The direct children of `parents` that are a tool's command wrapper — `is_wrapper` given the child's argv — as
    `[{pid, start, cmd}]`, `cmd` the argv of the wrapper's first child, joined and cut to `SHELL_CMD_LEN`."""
    out = []
    for child in (c for p in parents for c in proc.children(p) or ()):
        argv = proc.cmdline(child) or []
        st = proc.stat(child)
        if st is None or not is_wrapper(argv):
            continue
        kids = [(k.start, k.pid) for c in proc.children(child) or () if (k := proc.stat(c)) is not None]
        first = proc.cmdline(min(kids)[1]) if kids else None
        out.append({"pid": child, "start": st.start, "cmd": " ".join(first or [])[:SHELL_CMD_LEN]})
    return out


# how long a tool's `--version` may take (design §4.3 *An upgraded seat tool asks for the smoke*, TD-1650): one bound
# for every adapter's `tool_version` and the seat smoke's read
VERSION_TIMEOUT = 10


def read_version(binary: str, env: Mapping[str, str]) -> str | None:
    """A tool's version as `tool_version` reads it (design §4.3 *An upgraded seat tool asks for the smoke*): `binary
    --version` run in `env`, bounded by `VERSION_TIMEOUT` — the first line of its stdout, stripped, only when it holds
    a digit; None on any failure: a bare name `env`'s PATH cannot find, a non-zero exit, the bound, no such line."""
    found = binary if "/" in binary else shutil.which(binary, path=env.get("PATH", ""))
    if not found:
        return None
    try:
        cp = subprocess.run(
            [found, "--version"],
            capture_output=True,
            text=True,
            timeout=VERSION_TIMEOUT,
            env=dict(env),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    lines = (cp.stdout or "").splitlines()
    first = lines[0].strip() if lines else ""
    return first if cp.returncode == 0 and any(c.isdigit() for c in first) else None


@dataclass
class LaunchSpec:
    argv: list[str] | None  # None → the person's login shell
    env: dict[str, str] = field(default_factory=dict)
    adapter_id: str | None = None  # the tool's own session id when the adapter chose it at launch
    # the prompt the launch did not put in the argv (design §4.1 *No prose in the argv*, TD-339): the
    # host agent types it once the session reports its first `idle`; None when there is none
    first_prompt: str | None = None
    # the profile's declared model as the profile names it (an alias, `opus`): the session's
    # `AGENT_MODEL` with the adapter in front (design §4.2 *And the model*, TD-638); None when it names none
    model: str | None = None


@runtime_checkable
class Adapter(Protocol):
    name: str
    label: str  # the tool's display name ("Claude"): the usage chip's first word, never a key (§4.3, TD-122)
    state_source: Confidence
    #   gaps: Mapping[str, Gap]                           every offer (`OFFER_NAMES`) this adapter does not give,
    #                                                      with why (design §4.3 *What an adapter leaves out says
    #                                                      why*, TD-3522); unset: it leaves none out
    # `scratch_env` (design §4.3, §4.6 *A session's scratch*, TD-1944): the tool's own temp-directory variable,
    # set by the core to the run's scratch directory after `launch`'s env; None where the tool has none.
    # Optional, read with getattr as `shell` and `command` are, so an adapter written before it has none.

    def launch(
        self, *, profile: str, resume: str | None, prompt: str | None, unattended: bool, cwd: Path, name: str = ""
    ) -> LaunchSpec: ...

    def classify(self, pane: PaneInfo | None, tail: list[str]) -> State | None:
        """Scraped state from the pane; None means "no opinion" (hook-fed adapters)."""
        ...

    # Optional, looked up with getattr:
    #   temp_roots() -> list[Path]                        the directories the tool writes temp files under when
    #                                                      it runs outside a run's scratch (§4.3, §4.6 *tool
    #                                                      temp*, TD-2106); absent, none
    #   temp_entry(cwd: Path) -> str | None               the name directly under a temp root holding the files
    #                                                      of a session working in `cwd`; optional, with
    #                                                      `temp_roots`; None where it has none
    #   implements: frozenset[str]                        which of `OPTIONAL_METHODS` an agent adapter
    #                                                      implements: the conformance suite tests each one
    #                                                      declared and asserts each other one absent (design
    #                                                      §4.3 *The conformance suite*, TD-112); unset, none
    #   permission_channel: bool                          whether a pending permission is answered through
    #                                                      the hook channel (Allow / Deny, §4.5a): True where
    #                                                      unset, as `agent` is; `shell` has no permissions
    #   asking_args: list[str]                            the launch arguments that make the tool ask every
    #                                                      permission, added by the adapter's own `launch`
    #                                                      under `permission_prompts: all` (§4.2a, TD-823);
    #                                                      unset, nothing is added
    #   skip_args: list[str]                              the launch arguments that make an unattended launch skip
    #                                                      permission prompts, the launch's own where a profile
    #                                                      names no `unattended_args`: a login whose
    #                                                      `unattended_args` lack them leaves its prompts on
    #                                                      (§4.3, §4.9e, TD-2071); unset, it is not read
    #   no_tools_args: list[str] | None                   the launch arguments that start the tool with no tools at
    #                                                      all (§4.3, §4.9f, TD-3636), in place of the skip and asking
    #                                                      arguments and of the login's `extra_args` and
    #                                                      `unattended_args`; `launch(no_tools=True)` passes them.
    #                                                      None or unset: a login of the tool runs no sorter
    #   instructions_file: str                            the file the tool reads the person's own standing
    #                                                      instructions from in its home, named in the New session
    #                                                      form's note on a login with its own setup (design
    #                                                      §4.9e, TD-3418); unset, the note names no file
    #   cadence_hook_line: str                            the SessionStart command the adapter's launch carries
    #                                                      for agent-cadence (design §5 *The seams*): a repo whose
    #                                                      `.claude/settings.json` lacks it is warned on the Repo
    #                                                      page and in `ao doctor`; unset, the adapter has none
    #   cadence_hook_lines_past: tuple[str, ...]          the earlier vintages of that line a repo may still carry,
    #                                                      newest first, which count as the line (TD-1023); read
    #                                                      with getattr(adapter, "cadence_hook_lines_past", ())
    #   agent: bool                                       False when what is typed at it is no prompt an agent
    #                                                      runs a turn on — `shell` and `command`; True where
    #                                                      unset. Read through `has_agent`, never an adapter's
    #                                                      name (design §4.3 *A record with no agent*, TD-665)
    #   own_home: Path | None                             the tool's own default home, set where the launch writes
    #                                                      into the profile's tool home (Grok Build's `~/.grok`):
    #                                                      a profile of it names a `config_dir` of its own, not
    #                                                      unset, not this path, not another account's, refused
    #                                                      at load (design §4.2a, §4.3, TD-1550); None where unset
    #   start_context: bool                               True when `launch` takes `start_context`, text the
    #                                                      session holds from its start with no turn run for it
    #                                                      (design §4.3, TD-283); `create` hands it only to such
    #                                                      an adapter, and refuses it in words for any other
    #   start_context_system: bool                        True when the start context is the tool's system
    #                                                      prompt (Claude Code's, and Gemini CLI's under an
    #                                                      installed layer that lists the brief's name, so read
    #                                                      at each asking); False where unset. Such an
    #                                                      adapter's `launch` also takes `keep_context=True`:
    #                                                      the conversation's context file as it stands, no
    #                                                      text. The home moves a member's brief there at a
    #                                                      fresh launch (design §4.3 *The shared text goes in
    #                                                      the system prompt*, TD-1669); implies start_context
    #   explain(tail) -> screen.Match | None               the screen-rule verdict with its evidence
    #                                                      (hook-fed adapters: applied as `scraped` only
    #                                                      when no fresher hook state exists; TD-015)
    #   state_in_title: bool                              the tool writes its state into its terminal title:
    #                                                      `explain(tail, title=…)` reads it, and the tick
    #                                                      writes the verdict as `confidence: title` (design
    #                                                      §4.2 *A title the tool writes its state into*,
    #                                                      TD-785); False where unset. A verdict read off
    #                                                      the title is a `Match` with `title=True`; any
    #                                                      other `explain` returns is a screen rule's (§4.3)
    #   volatile_rows: tuple[str, ...]                    regexes over a pane row's painted text: rows a spinner
    #   volatile_after: str | None                        or a timer repaints, and the rows after the last one
    #                                                      `volatile_after` matches (a footer, a status line),
    #                                                      masked from the liveness clock's screen (design §4.3
    #                                                      *An adapter names its volatile rows*, TD-1475);
    #                                                      none named: nothing masked
    #   limit_dialog(tail_raw: list[str]) -> str | None  the tmux key that closes the tool's usage-limit dialog with
    #                                                     nothing chosen, where that dialog is on screen, else None
    #                                                     (design §4.3 *The limit's dialog*, TD-3626)
    #   title(pane_title: str) -> str | None              the session's name as the tool holds it, read from
    #                                                      the terminal title the tool set (tmux `#{pane_title}`,
    #                                                      carried on `PaneInfo.title`) with the tool's own
    #                                                      decoration removed; None when what is there is not a
    #                                                      name — the tool's default, a shell's `user@host: path`.
    #                                                      Display only: shiftlead has no rename of its own
    #                                                      (design §4.3, §4.5a **title**, TD-074). An adapter
    #                                                      without it gives no title, which is the `shell` case
    #   external_sessions() -> list[ExternalSession]      live sessions of the tool started elsewhere
    #   model_in_use(session_id: str, cwd: Path, profile: str) -> str | None
    #                                                      the model the session is running now, if the tool
    #                                                      says anywhere (TD-031); None = cannot tell. Keyed by
    #                                                      the profile *name*, like `usage_for`
    #   context(session_id: str, cwd: Path, profile: str) -> dict | None
    #                                                      the session's context size now, `{tokens, at,
    #                                                      window}`: the prompt its last turn sent, that
    #                                                      turn's time, the model's window or None; None =
    #                                                      cannot tell (design §4.3, §6 rule 5, TD-190).
    #                                                      Keyed by the profile *name*, like `model_in_use`
    #   short_model(model: str) -> str                     that name as a display shortens it
    #   read_transcript(session_id: str, cwd: Path, profile: str, *, before: int | None, turns: int,
    #                   raw: bool) -> Transcript | None   the tool's transcript as the neutral shape below —
    #                                                      the last `turns` prompts and what followed them,
    #                                                      before byte `before` (None: the file's end); with
    #                                                      `raw`, the file's last `turns` lines as text. None
    #                                                      when there is no file. No field name of the tool's
    #                                                      leaves it (design §4.3, §4.5 screen 9, TD-165)
    #   links(session_id: str, cwd: Path, profile: str, *, cursor: int) -> tuple[list[Link], int] | None
    #                                                      the http/https URLs the transcript holds past byte
    #                                                      `cursor` in the assistant's text and tool results —
    #                                                      a person's prompt and a loopback host left out — and
    #                                                      the new cursor (a cursor past the file's end reads
    #                                                      from 0), for the record's `links` (design §4.2, §4.3,
    #                                                      TD-543); None when there is no file. An adapter
    #                                                      without a transcript lacks it, which is the `shell` case
    #   prompts(session_id: str, cwd: Path, profile: str, *, cursor: int)
    #       -> tuple[list[Prompt], str | None, int] | None
    #                                                      the prompts the transcript holds past byte `cursor`
    #                                                      at the top level — the lines no person typed left out,
    #                                                      a slash command as the line typed — the first text
    #                                                      line past `cursor` before any prompt (the reply to
    #                                                      the record's newest), and the new cursor, for the
    #                                                      record's `prompts` (design §4.2, §4.3, TD-976); None
    #                                                      when there is no file. An adapter without a
    #                                                      transcript lacks it, as `links`
    #   account_for(profile: str) -> str | None           the account the profile runs under (§4.2a, TD-122):
    #                                                      usage is polled, cached and backed off once per
    #                                                      `(adapter, account)`; None, or no method, keys on
    #                                                      the profile itself; it answers only for a profile
    #                                                      naming this adapter (TD-1581)
    #   profiles() -> list[dict]                          optional (TD-1581): the profiles naming this adapter,
    #                                                      each {name, account, billing}, from profiles.yml —
    #                                                      how the core knows an account's profiles (§6 *A
    #                                                      reserve is the account's*)
    #   usage_for(profile: str) -> dict | None            {"windows": [{"label", "pct", "resets"}, ...],
    #                                                      "fetched", "reason": "ok"} — every quota window this
    #                                                      account has, the labels the adapter's and printed by
    #                                                      nothing but the chip (TD-073); one window, three or
    #                                                      none are all legal. **Or why there is no reading**
    #                                                      (TD-087): {"reason": "rate_limited", "retry_after":
    #                                                      <seconds or None>} / {"reason": "no_credentials"} /
    #                                                      {"reason": "no_profile"} / {"reason": "error"} — a
    #                                                      word the core keys on, never prose; `detail`, when
    #                                                      present, is its cause for the log (TD-1589). None is still
    #                                                      legal and means the same as "error". Never gates
    #                                                      anything (design §4.3 `usage()`, keyed by the profile
    #                                                      *name* because this package cannot build a Profile)
    #                                                      {"reason": "metered"}: the profile is billed by spend,
    #                                                      and its quota is never polled (§4.2a, TD-151)
    #   metered_spend: bool                               False where `spend` reads subscription turns only, so a
    #                                                      metered profile is refused at load (§4.3); True unset
    #   spend(profile: str, cursors: dict[str, int]) -> dict
    #                                                      a metered profile's turns since `cursors` (§4.3 *Spend
    #                                                      per turn*, TD-151): {"turns": [Turn], "cursors":
    #                                                      {transcript: byte offset}, "reason": "ok" | why};
    #                                                      a Turn is {at, id, source, offset, response, model,
    #                                                      input, output, cache_read, cache_write, cost} and,
    #                                                      where a turn sums several calls, `context`, its
    #                                                      largest one call's size (0 unknown) —
    #                                                      `response` the API response's id, so the home
    #                                                      counts a response once across reads; four token
    #                                                      kinds, never folded; `cost` None where the tool does
    #                                                      not price its own turns. A cursor past its
    #                                                      transcript's end is a rewrite, read from 0 again
    #   doctor_profiles() -> list[dict]                   each profile this adapter runs, as `ao doctor` reads it
    #                                                      (design §4.7, TD-465): {profile, account, config_dir,
    #                                                      metered, credentials: True | False | None, key (metered
    #                                                      only), layers: [{path, commands: [{command, resolves}]}
    #                                                      | {path, error}]}; or one {error} when the profiles
    #                                                      file does not parse
    #   tool_version(env: Mapping[str, str]) -> str | None
    #                                                      the tool's version, read off the loop at a seat's
    #                                                      launch (design §4.3 *An upgraded seat tool asks for
    #                                                      the smoke*, TD-1650) and by the seat smoke: as
    #                                                      `read_version` reads the adapter's binary in `env`;
    #                                                      never in `implements`. None, or no method: no version
    #   credentials_ok(profile_or_home) -> bool | None    whether a sign-in carries on without a person, read of
    #                                                      a profile or, for the Tools page, of a home given as a
    #                                                      path (design §4.2b, TD-1971); None for no credential;
    #                                                      declared in `implements`, as the Tools page reads only
    #                                                      what it names (TD-2774)
    #   find() -> str | None                              the binary a launch finds, by absolute path, asked without
    #                                                      launching: the PATH, then the places the adapter knows
    #                                                      (design §4.2b *What the adapter reads*, TD-1971)
    #   home_env(home: Path) -> dict[str, str]            the environment a launch on `home` sets — empty where
    #                                                      `home` is the tool's `default_home`, as a launch on a
    #                                                      profile with no `config_dir` sets nothing (§4.2b)
    #   install_command() -> str                          the vendor's documented install line, the person's to run
    #   env_signin(env: Mapping) -> bool                  whether one key in `env` (the host agent's environment)
    #                                                      signs in every login of the tool on the host (§4.2b)
    #   signin_command(billing: str | None) -> list[str]  the sign-in command alone, its environment `home_env`'s, for
    #                                                      a login billed so where the tool signs in differently
    #   credit_url: str                                   the vendor's page that shows a metered account's remaining
    #                                                      credit, linked from its card (§4.2b, TD-3822); unset: none
    #   is_home(path: Path) -> bool                       whether a folder is this tool's home, by the files the tool
    #                                                      writes there (§4.2b); each of these is declared in
    #                                                      `implements`, and none launches the tool or sends anything
    #   identity(home: Path, salt: bytes) -> dict | None  who a home is signed in as (§4.2b): {match, display, plan,
    #                                                      billing}, or None with no account recorded. `match` is
    #                                                      `account_match(salt, key)` of the tool's account key; the
    #                                                      key itself never leaves the adapter (no reply, log line or
    #                                                      exception holds it); `display` a name, never an email;
    #                                                      `billing` the tool's record read as `subscription` or
    #                                                      `metered`, None where it does not say — only a suggestion
    #   model_family(model: str) -> str | None            the family a model id maps to through the adapter's table
    #                                                      (§4.2b), None for one it has none for: the switch-over's
    #                                                      result names a profile model's family (TD-2771);
    #                                                      declared in `implements`, with `models`, whose table
    #                                                      it reads (TD-2177)
    #   models(home: Path, plan: str | None) -> dict      the model families the account offers (§4.2b):
    #                                                      {families, default, unconfirmed} — `model_offer` over the
    #                                                      adapter's tables of each plan's families; a plan the table
    #                                                      does not know offers every family, `unconfirmed`
    #   setup_note() -> dict | None                       what the machine needs a person for before this
    #                                                      adapter's sessions run (design §4.3, TD-875): None
    #                                                      with nothing to say; {key: None} all as wanted;
    #                                                      {key, text} a note the host agent sends once per key
    #   machine_layers(hook: str) -> list[tuple[str, str]] the root-owned files a container node's root stage
    #                                                      installs: where each goes and its bytes, naming `hook`
    #   rule_matches(rule: str, tool: str, input, *, cwd: Path | None, deny: bool) -> bool
    #                                                      whether one of the person's `permissions:` rules,
    #                                                      in the tool's own syntax, covers a prompt (design
    #                                                      §4.9b *The director seat*, TD-641); `deny` reads a
    #                                                      compound call as covered when any part is. An
    #                                                      adapter without it has no prompt a rule answers
    #   attempt_calls(path: Path) -> list[AttemptCall]     the calls of the conversation at `path`, its subagents'
    #                                                      included (§4.3 *An attempt's home and hosts*)
    #   attempt_home(profile: Profile, path: Path) -> dict[str, str]
    #                                                      makes at `path` a new home of the tool, 0700, for one
    #                                                      attempt, the sign-in without what renews it; the further
    #                                                      environment a session on it needs
    #   attempt_hosts: tuple[str, ...]                     the hosts a turn must reach on port 443, and no other
    #   attempt_lost(path: Path) -> str | None             the tool's words where the conversation's last turn ended
    #                                                      on a refused sign-in or a fault of the model's service
    #   attempt_renew(profile: Profile) -> None            a one-word turn on the profile's own home, so the tool
    #                                                      renews its sign-in; raises where it cannot
    #   rule_problem(rule: str) -> str | None              why a rule is not one the tool's syntax carries
    #   prompt_strings(tool: str, input) -> list[str] | None
    #                                                      the command lines and paths a prompt touches, never
    #                                                      a file's content, for the always-the-person check
    #                                                      (`permits`); None: every string of the input
    #   billing_for(profile: str) -> dict | None           {"billing": "subscription" | "metered", "prices":
    #                                                      {kind: per million}} as the profile declares it
    #                                                      (§4.2a, TD-151): the home reads it before the cap
    #                                                      rule, and prices the turns with it. No method, or
    #                                                      None: a subscription — never guessed
    #   marks_errors: bool                                whether `read_transcript` sets a `tool` entry's `error`
    #                                                      at all (design §4.3, TD-1491): False where unset, so
    #                                                      §4.7 *Feedback*'s index can say a seat's failed calls
    #                                                      are unseen; read through `marks_errors`
    #   handoff(transcript: Path) -> list[str] | None     the session's turns as plain text, one string a turn,
    #                                                      newest last, read from the tool's own transcript file
    #                                                      (design §4.9e *The handoff is one adapter method*,
    #                                                      TD-2069): `handoff_turns` over `read_transcript`'s
    #                                                      entries; None when the file cannot be read. Declared in
    #                                                      `implements`; an adapter without it hands over nothing


# The optional methods an agent adapter declares in `implements` (design §4.3 *The conformance suite*,
# TD-112): what the suite tests where declared and finds absent where not.
OPTIONAL_METHODS = (
    "attempt_calls",
    "attempt_home",
    "attempt_lost",
    "attempt_renew",
    "background",
    "composer",
    "context",
    "conversations",
    "credentials_ok",
    "env_signin",
    "find",
    "handoff",
    "home_env",
    "install_command",
    "identity",
    "is_home",
    "limit_dialog",
    "links",
    "mail",
    "make_home",
    "model_arg",
    "model_family",
    "models",
    "new_home",
    "prompts",
    "said",
    "signin_command",
    "spend",
    "title",
    "usage_report",
)


# What an adapter leaves out says why (design §4.3, TD-3522): every member of §4.3's contract block is in one of
# these three lists. **Required** is what every agent adapter has; a **fact**'s being unset is itself the answer
# (the tool has no such thing), so nothing is owed; an **offer** is something ShiftLead does for a session of the
# tool that it cannot do without, so it works or is a key of the adapter's `gaps`. `usage` and `usage_for` are one
# offer, `usage`, and `limited` is one with no member: what the hook and screen rules tell (`OFFER_NAMES`).
REQUIRED_MEMBERS = ("classify", "default_home", "label", "launch", "name", "state_source")
FACT_MEMBERS = (
    "agent",
    "asking_args",
    "attempt_calls",
    "attempt_home",
    "attempt_hosts",
    "attempt_lost",
    "attempt_renew",
    "cadence_hook_line",
    "cadence_hook_lines_past",
    "credit_url",
    "env_signin",
    "gaps",
    "implements",
    "limit_dialog",
    "machine_layers",
    "make_home",
    "metered_spend",
    "model_arg",
    "no_tools_args",
    "own_home",
    "prompt_strings",
    "rule_problem",
    "scratch_env",
    "setup_note",
    "short_model",
    "skip_args",
    "state_in_title",
    "temp_entry",
    "temp_roots",
    "volatile_after",
    "volatile_rows",
)
OFFER_MEMBERS = (
    "account_for",
    "background",
    "billing_for",
    "composer",
    "context",
    "conversations",
    "credentials_ok",
    "doctor_profiles",
    "explain",
    "external_sessions",
    "find",
    "handoff",
    "home_env",
    "identity",
    "install_command",
    "instructions_file",
    "is_home",
    "links",
    "mail",
    "marks_errors",
    "model_family",
    "model_in_use",
    "models",
    "new_home",
    "permission_channel",
    "profiles",
    "prompts",
    "read_transcript",
    "rule_matches",
    "said",
    "signin_command",
    "spend",
    "start_context",
    "start_context_system",
    "title",
    "tool_version",
    "transcript_path",
    "transcript_roots",
    "usage",
    "usage_for",
    "usage_report",
)
# the offers as a `gaps` key names them
OFFER_NAMES = tuple(sorted({*OFFER_MEMBERS, "limited"} - {"usage_for"}))


@dataclass(frozen=True)
class AttemptCall:
    """One call a session's model asked of its tool, as `attempt_calls` hands it over (design §4.3 *An attempt's home
    and hosts*). `kind`: `run` (a command line), `write` (a file the session writes: its path and what goes in it),
    `web` (the tool's web search or page reader), `connector` (a connector of the account's) or `other`. `text` is
    what the call was given, never what it showed."""

    kind: str
    text: str


class SigninShort(Exception):
    """`attempt_home`'s refusal of a sign-in with under an hour left, `expires` the epoch it runs out at."""

    def __init__(self, expires: float):
        super().__init__("the sign-in has under an hour left")
        self.expires = expires


# what the reviewer's set needs of an adapter (design §4.3): with any one unset a run on that tool is refused
ATTEMPT_MEMBERS = ("attempt_calls", "attempt_home", "attempt_hosts", "attempt_lost", "attempt_renew")


@dataclass(frozen=True)
class Gap:
    """Why an adapter's offer is not there (design §4.3, TD-3522), exactly one of the three: `entry`, the open
    ledger entry that will build it or decides whether it is built; `never`, why the tool cannot give it, in words
    read from the tool; `without`, the entry, open or archived, holding the person's decision to go without it. The
    conformance suite holds all of that; nothing is checked at import, so a bad gap never stops an adapter loading."""

    entry: str = ""
    never: str = ""
    without: str = ""


def account_match(salt: bytes, key: str) -> str:
    """An account key's match (design §4.2b `identity`): HMAC-SHA256 under the host agent's in-memory salt, so two
    logins' matches compare within one run and nothing written anywhere can be checked against a guessed key."""
    return hmac.new(salt, key.encode("utf-8"), hashlib.sha256).hexdigest()


def plain_name(value: object) -> str | None:
    """A display name the tool recorded, or None — never an email or part of one (design §4.2b `identity`)."""
    if not isinstance(value, str) or not value.strip() or "@" in value:
        return None
    return value.strip()


def model_offer(
    plan: str | None, plan_families: Mapping[str, tuple[str, ...]], families: tuple[str, ...], default: str | None
) -> dict:
    """`models`' reply (design §4.2b): the families `plan` offers by the adapter's table, else every family the adapter
    knows, marked `unconfirmed`; `default` the family of the tool's default, None where it is not known."""
    known = plan_families.get(plan) if plan else None
    return {
        "families": list(known if known is not None else families),
        "default": default,
        "unconfirmed": known is None,
    }


def known_tools() -> list[dict]:
    """The tools the Tools page names with no adapter (design §4.2b *Known tools without an adapter*): the rows of every
    `shiftlead.known_tools` table, each `{name, label, binary, path}`, `path` its binary on the PATH alone or None; a
    row whose name is a registered adapter is that adapter's, so it is left out."""
    rows: list[dict] = []
    for ep in entry_points(group="shiftlead.known_tools"):
        try:
            table = ep.load()
        except Exception:  # noqa: BLE001 — a broken table never takes the agent down
            log.exception("known-tools table %s failed to load", getattr(ep, "name", ep))
            continue
        for row in table:
            if row["name"] in names() or any(r["name"] == row["name"] for r in rows):
                continue
            rows.append({**row, "path": shutil.which(row["binary"])})
    return rows


def same_home(a: Path | str, b: Path | str) -> bool:
    """Whether two homes are one folder, each expanded and resolved (design §4.2b `home_env`)."""
    return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()


# The live walk's `--capture` (design §4.3 *The conformance suite*, TD-784): set in a launch's environment,
# it names a directory where the adapter's hook appends each payload its tool hands it, as received, one
# JSON line per payload to `<dir>/<kind>.jsonl` — the fixtures the offline suite reads.
CAPTURE_ENV = "SHIFTLEAD_CAPTURE"


def transcript_roots() -> tuple[list[Path], list[str]]:
    """Every adapter's `transcript_roots()` (design §4.3, §9 invariant 16, TD-1945), and the names of those that
    raised: the paths no sweep removes inside, nor any path holding one. An adapter with none names none."""
    out: set[Path] = set()
    blind: list[str] = []
    for name in names():
        fn = getattr(get(name), "transcript_roots", None)
        if fn is None:
            continue
        try:
            out.update(Path(p) for p in fn())
        except Exception:  # noqa: BLE001 — a broken profile file or adapter never hides the others' roots
            log.exception("adapter %s could not name its transcript roots", name)
            blind.append(name)
    return sorted(out), blind


def implements(adapter: object) -> frozenset[str]:
    """The optional methods `adapter` declares (design §4.3 *The conformance suite*): its `implements`,
    each one of `OPTIONAL_METHODS`; none where unset."""
    return frozenset(getattr(adapter, "implements", None) or ())


def meters_spend(adapter: object) -> bool:
    """Whether an amount would bind anything on this adapter, so a metered profile or login of it is taken (design
    §4.3 *Sign-in, and the subscription*): it has a `spend`, and does not say `metered_spend = False`. The load of
    `profiles.yml` and the login writer both ask here."""
    return callable(getattr(adapter, "spend", None)) and bool(getattr(adapter, "metered_spend", True))


def marks_errors(adapter: object) -> bool:
    """Whether the adapter's `read_transcript` marks a failed call's `error` (design §4.3, TD-1491); False
    where unset."""
    return getattr(adapter, "marks_errors", False) is True


# -- the transcript's neutral shape (design §4.5 screen 9 *The adapter renders, the core draws*) --

ENTRY_KINDS = ("prompt", "text", "thought", "tool", "compaction", "sidechain")


MAIL_HOWS = ("command", "turn", "tool", "hook")


@dataclass(frozen=True)
class MailDelivery:
    """What an adapter's `mail()` returns (design §4.3, §4.10): how a session of its tool learns it has
    mail — `how` is one of `MAIL_HOWS`, a command it runs, an injection at the top of a turn, a tool call
    or a hook — and the tool's event that carries it (`event`), for the record. The words are always the
    host agent's (`mail.unread_line`), never a sender's."""

    how: str
    event: str = ""


@dataclass
class Link:
    """A URL the session printed (design §4.2 *The record's `links`*, TD-543): the `url` as written, and
    `at`, the time of the transcript entry it was printed in (None when the entry carries none)."""

    url: str
    at: str | None = None


@dataclass
class Prompt:
    """A prompt the transcript holds at the conversation's top level (design §4.2 *The record's `prompts`*,
    §4.3 `prompts`, TD-976): `at`, the entry's own time; `text`, its first 300 characters; `drawn`, the
    opening of the pane row the tool draws first for it (None where the adapter knows of none) and `whole`
    when `drawn` holds its first line uncut; `reply`, the first line of the first text written after it
    (None until one is)."""

    at: str | None
    text: str
    drawn: str | None = None
    whole: bool = False
    reply: str | None = None


@dataclass
class TranscriptEntry:
    """One entry of a transcript as every client draws it. `kind` is one of `ENTRY_KINDS`: a
    `prompt` or `text` carries `text` and `at`; a `thought` its `text` and `lines`; a `tool` its
    `name`, the one-line `call` (its input's first line, as the pane draws it), its `result` (None
    until one came back) and, for a call that started a subagent, `sidechain`; a `sidechain` its
    `count` and `entries`; a `compaction` its `at`. A `tool` entry's `error` is True when the tool marked
    the call's result as failed, False where it did not or the adapter cannot tell (`marks_errors`, TD-1491).
    Nothing here is named after a tool's field."""

    kind: str
    at: str | None = None
    text: str = ""
    lines: int = 0
    name: str = ""
    call: str = ""
    result: str | None = None
    count: int = 0
    entries: list[TranscriptEntry] = field(default_factory=list)
    sidechain: TranscriptEntry | None = None
    error: bool = False

    def to_dict(self) -> dict:
        """The entry with only the fields its kind carries: what the RPC and `--json` hand over."""
        out: dict = {"kind": self.kind}
        if self.at:
            out["at"] = self.at
        if self.kind in ("prompt", "text", "thought"):
            out["text"] = self.text
        if self.kind == "thought":
            out["lines"] = self.lines
        if self.kind == "tool":
            out.update(name=self.name, call=self.call, result=self.result)
            if self.error:
                out["error"] = True
            if self.sidechain is not None:
                out["sidechain"] = self.sidechain.to_dict()
        if self.kind == "sidechain":
            out.update(count=self.count, entries=[e.to_dict() for e in self.entries])
        return out


@dataclass
class Transcript:
    """What `read_transcript` returns: the file's `path` and `size`, its `first_at` and this read's
    `last_at`, the prompts in this read (`turns`), `before` — the byte offset that asks for the
    entries before these, None at the file's start — and the `entries`, oldest first. `raw` is the
    file's own lines when they were asked for instead."""

    path: str
    size: int
    first_at: str | None = None
    last_at: str | None = None
    turns: int = 0
    before: int | None = None
    entries: list[TranscriptEntry] = field(default_factory=list)
    raw: str | None = None

    def to_dict(self) -> dict:
        out = {
            "path": self.path,
            "size": self.size,
            "first_at": self.first_at,
            "last_at": self.last_at,
            "turns": self.turns,
            "before": self.before,
            "entries": [e.to_dict() for e in self.entries],
        }
        if self.raw is not None:
            out["raw"] = self.raw
        return out


@dataclass(frozen=True)
class Conversation:
    """One conversation a tool holds for a directory (design §4.3 `conversations`, TD-1491): `id`, what
    `read_transcript` takes; `first_at` and `last_at`, the instants of the file's first and last timestamped
    entries, as the tool wrote them; `size`, the file's bytes."""

    id: str
    first_at: str
    last_at: str
    size: int

    def to_dict(self) -> dict:
        return {"id": self.id, "first_at": self.first_at, "last_at": self.last_at, "size": self.size}


@dataclass
class Said:
    """One line of the assistant's own top-level text (design §4.3 `said`, TD-4123): the conversation it was
    written in, when, and the line as written."""

    conversation: str
    at: str
    text: str


# The handoff a moved session is told (design §4.9e *The handoff is one adapter method*, TD-2069): the newest
# characters the core keeps, the heading they go under, and how many of the transcript's turns an adapter reads.
HANDOFF_CHARS = 24_000
HANDOFF_HEADING = "Where the session before you stopped"
HANDOFF_TURNS = 200
HANDOFF_RESULT = 200  # characters of a tool call's result kept, its first line


def _handoff_line(e: TranscriptEntry) -> str | None:
    """One neutral entry as plain text: a thought is left out (it is the old session's, never what it did)."""
    if e.kind == "prompt":
        return f"Prompt:\n{e.text}".rstrip()
    if e.kind == "text":
        return e.text.rstrip() or None
    if e.kind == "tool":
        line = f"[{e.name}{' failed' if e.error else ''}] {e.call}".rstrip()
        if e.result:
            first = e.result.strip().splitlines()[0] if e.result.strip() else ""
            if first:
                line += f"\n  -> {first[:HANDOFF_RESULT]}"
        return line
    if e.kind == "sidechain":
        return f"[a subagent ran {e.count} entries]"
    if e.kind == "compaction":
        return "[the conversation was compacted here]"
    return None


def handoff_turns(entries: list[TranscriptEntry]) -> list[str]:
    """Neutral transcript entries as turns of plain text, oldest first (newest last): a turn opens at each
    prompt, and whatever came before the first prompt is a turn of its own. An empty turn is left out."""
    turns: list[list[str]] = []
    for e in entries:
        if e.kind == "prompt" or not turns:
            turns.append([])
        if (line := _handoff_line(e)) is not None:
            turns[-1].append(line)
    return [t for t in ("\n".join(lines).strip() for lines in turns) if t]


def handoff_text(turns: list[str] | None, limit: int = HANDOFF_CHARS) -> str:
    """What a moved session is told after its stage's words: the newest turns that fit in `limit` characters,
    cut at a turn's start, under the heading `HANDOFF_HEADING`; "" with no turns. Where the newest turn alone is
    longer than `limit`, its last `limit` characters are kept, so a long last turn still hands something over."""
    kept: list[str] = []
    size = 0
    for t in reversed([t for t in turns or [] if t]):
        more = len(t) + (2 if kept else 0)
        if size + more > limit:
            break
        kept.insert(0, t)
        size += more
    if not kept and turns and (newest := [t for t in turns if t]):
        kept = [newest[-1][-limit:]]
    return f"{HANDOFF_HEADING}\n\n" + "\n\n".join(kept) if kept else ""


def handoff_of(adapter: object, transcript: Path | str | None) -> str:
    """What `adapter` hands over from the transcript file at `transcript`, cut by `handoff_text`: "" where the
    adapter does not declare `handoff`, there is no file, or the read fails (design §4.9e, TD-2069), so the new
    session starts from what its stage is told and the branch."""
    method = getattr(adapter, "handoff", None)
    if not transcript or "handoff" not in implements(adapter) or not callable(method):
        return ""
    try:
        return handoff_text(method(Path(transcript)))
    except Exception:  # noqa: BLE001 — an adapter's failed read hands over nothing, never fails the move
        return ""


def oldest_first(conversations: list[Conversation]) -> list[Conversation]:
    """Conversations ordered by their first instant, then id: the order `conversations` answers in."""
    floor = datetime.min.replace(tzinfo=UTC)
    return sorted(conversations, key=lambda c: (instant(c.first_at) or floor, c.id))


def takes_start_context(name: str) -> bool:
    """Whether the adapter's launch takes a start context, kept in a file per conversation (design §4.1, §4.6
    *home files*). False for an adapter this host does not know."""
    try:
        ad = get(name)
    except KeyError:
        return False
    return bool(getattr(ad, "start_context", False))


def start_context_system(name: str) -> bool:
    """Whether the adapter's start context is its tool's system prompt (design §4.3, TD-1669): where a member's
    brief moves at a fresh launch. False for an unknown adapter or one that does not say."""
    try:
        ad = get(name)
    except KeyError:
        return False
    return bool(getattr(ad, "start_context_system", False))


def has_agent(adapter: str) -> bool:
    """Whether a record of this adapter runs an agent (design §4.3 *A record with no agent*, TD-665):
    the adapter's `agent`, True where unset. An adapter this host does not know is taken at its
    default, as a node's record of an adapter installed there alone is."""
    try:
        return bool(getattr(get(adapter), "agent", True))
    except KeyError:
        return True


def core_runs_start_hooks(adapter: str) -> bool:
    """Whether the host agent runs the repo's start hooks for a record of this adapter, before its pane
    (design §4.3 *The repo's start hooks*, TD-1637): an adapter whose launch hands the model no start context
    (`start_context` false) runs no start hook of its own, so core runs them where it runs an agent
    (`has_agent`; a shell would execute their text). False for an adapter this host does not know, since the
    gate is the host's that holds the pane."""
    try:
        ad = get(adapter)
    except KeyError:
        return False
    return not getattr(ad, "start_context", False) and bool(getattr(ad, "agent", True))


def permission_channel(adapter: str) -> bool:
    """Whether a pending permission of this adapter's sessions is answered through the hook channel
    (design §4.3 *Permissions: no channel*, §4.5a **Allow / Deny**, TD-785): the adapter's
    `permission_channel`, True where unset, as `has_agent` reads `agent`."""
    try:
        return bool(getattr(get(adapter), "permission_channel", True))
    except KeyError:
        return True


def short_model(adapter: str, model: str | None) -> str:
    """An observed model name as its adapter spells it short (TD-031) — `claude-fable-5-1` reads
    `fable-5-1` on a card. An adapter with no opinion, or none at all: the name as observed."""
    if not model:
        return ""
    try:
        fn = getattr(get(adapter), "short_model", None)
    except KeyError:
        fn = None
    return str(fn(model)) if fn else model


@dataclass
class ExternalSession:
    """A live session of the tool that shiftlead did not start (a VS Code terminal, a plain
    `claude` in a shell): enough to enforce the anchor rule against it (design §9 invariant 2)."""

    adapter: str
    cwd: str
    name: str
    tool_id: str | None
    status: str | None
    started: float | None = None  # epoch seconds, from the tool's registry; None where it carries none (§4.6)


def temp_tools() -> list[tuple[str, Path]]:
    """(adapter, directory) for each `temp_roots()` an adapter names (§4.3, §4.6 *tool temp*). An adapter that raises
    names none, so nothing of its root is read."""
    out: list[tuple[str, Path]] = []
    for name in names():
        fn = getattr(get(name), "temp_roots", None)
        if fn is None:
            continue
        try:
            out.extend((name, Path(p)) for p in fn())
        except Exception:  # noqa: BLE001 — a broken adapter never stops the sweep
            log.exception("adapter %s could not name its temp roots", name)
    return out


def temp_namers() -> list[Callable[[Path], str | None]]:
    """Each adapter's `temp_entry` (§4.3): the name under a temp root that holds a session's files for its cwd."""
    found = (getattr(get(name), "temp_entry", None) for name in names())
    return [fn for fn in found if fn is not None]


def external_sessions() -> dict[str, Any]:
    """Every registered adapter's view of live sessions outside shiftlead, `{items, blind}`: `blind` the
    adapters whose registry could not be read, which a create passes over and a close's reap keeps the
    worktree for, since an unseen session could be inside (§4.1, TD-979). Optional per adapter."""
    if not _REGISTRY:
        load_all()
    out: list[ExternalSession] = []
    blind: list[str] = []
    for name, ad in list(_REGISTRY.items()):
        fn = getattr(ad, "external_sessions", None)
        if fn is None:
            continue
        try:
            out.extend(fn())
        except Exception:  # noqa: BLE001 — a broken registry never blocks a create
            blind.append(name)
    return {"items": out, "blind": blind}


class ShellAdapter:
    """A plain shell: `idle` at the prompt, `working` while a foreground process runs, `exited`
    when the pane is dead. Scraped by definition (design §4.1)."""

    name = "shell"
    label = "Shell"  # a display name like any adapter's; a shell reports no quota, so it draws no chip
    state_source: Confidence = "scraped"
    scratch_env: str | None = None  # a shell has no temp variable of its own: `TMPDIR` (§4.6)
    agent = False  # what is typed at it runs as a command line, never a turn (§4.3, TD-665)
    permission_channel = False  # a shell asks no permission (§4.3, TD-112)

    def launch(
        self, *, profile: str, resume: str | None, prompt: str | None, unattended: bool, cwd: Path, name: str = ""
    ) -> LaunchSpec:
        return LaunchSpec(argv=None)

    def classify(self, pane: PaneInfo | None, tail: list[str]) -> State | None:
        if pane is None or pane.dead:
            return "exited"
        return "idle" if pane.current_command in SHELLS else "working"


class CommandAdapter(ShellAdapter):
    """A `kind: command` run: one argv, running or exited (design §4.5 Commands)."""

    name = "command"

    def classify(self, pane: PaneInfo | None, tail: list[str]) -> State | None:
        if pane is None or pane.dead:
            return "exited"
        return "working"


_REGISTRY: dict[str, Adapter] = {}


def register(adapter: Adapter) -> None:
    _REGISTRY[adapter.name] = adapter


def get(name: str) -> Adapter:
    if not _REGISTRY:
        load_all()
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"unknown adapter {name!r}; known: {sorted(_REGISTRY)}") from None


def find(name: str) -> Adapter | None:
    """The adapter of a record, or None where this host has not registered it (design §4.3 *An adapter this host does
    not have*, TD-3443): one `load_all` could not load, one uninstalled, or one a node alone has. What reads a record
    asks this; what starts one asks `get`, whose refusal names the adapters known."""
    try:
        return get(name)
    except KeyError:
        return None


def names() -> list[str]:
    if not _REGISTRY:
        load_all()
    return sorted(_REGISTRY)


def load_all() -> None:
    register(ShellAdapter())
    register(CommandAdapter())
    for ep in entry_points(group="shiftlead.adapters"):
        try:
            obj = ep.load()
            register(obj() if isinstance(obj, type) else obj)
        except Exception:  # noqa: BLE001 — one broken adapter never takes the agent down
            log.exception("adapter %s failed to load and is unavailable", getattr(ep, "name", ep))
            continue


# -- unattended work needs a usage reading and a limit (design §4.3, TD-3522) -----------------

UNATTENDED_NEEDS = ("usage", "limited")  # the two offers, in the order a refusal and the Tools page say them
UNATTENDED_REASONS = {
    ("usage", "limited"): "ShiftLead cannot read its usage or tell when it has met its limit",
    ("usage",): "ShiftLead cannot read its usage",
    ("limited",): "ShiftLead cannot tell when it has met its limit",
}


def tool_lacks(name: str) -> list[str]:
    """What the tool's adapter here lacks for unattended work, of `UNATTENDED_NEEDS`: those in its `gaps`, whichever
    answer stands there. An agent adapter with no `gaps` (one from outside this repo) lacks both where it has no
    `usage_for`, and neither where it has one. Empty for a `shell` and for a tool with no adapter here."""
    ad = find(name)
    if ad is None or not has_agent(name):
        return []
    gaps = getattr(ad, "gaps", None)
    if gaps is None:
        return [] if getattr(ad, "usage_for", None) else list(UNATTENDED_NEEDS)
    return [k for k in UNATTENDED_NEEDS if k in gaps]


def unallowed(tool: str, lacks: Iterable[str], doc: Mapping[str, Any]) -> list[str]:
    """Those of `lacks` the person's `unattended_ok` in `doc` (the home's `settings.yml`, or a node's replica) does not
    cover for `tool`: an OK names the lacks the person was shown, so a later one asks again."""
    held = doc.get("unattended_ok")
    ok = held.get(tool) if isinstance(held, Mapping) else None
    ok = ok if isinstance(ok, Mapping) else {}
    return [k for k in UNATTENDED_NEEDS if k in set(lacks) and k not in ok]


def tool_label(name: str) -> str:
    """The tool's display name, or `name` where no adapter here has it."""
    return str(getattr(find(name), "label", None) or name)


def unattended_refusal(tool: str, missing: Iterable[str]) -> str:
    """The sentence a launch that needs the person's OK is refused in (§4.3), naming only what is lacking and not
    allowed; "" where nothing is."""
    reason = UNATTENDED_REASONS.get(tuple(k for k in UNATTENDED_NEEDS if k in set(missing)))
    if reason is None:
        return ""
    return (
        f"{tool_label(tool)} cannot run unattended here until you allow it: {reason}. "
        f"Allow it on Tools, or `ao tools allow {tool}`."
    )
