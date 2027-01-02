"""agent-cadence as the host agent reads it: its gate, its pin and its precheck (design §5 *The seams*,
TD-1011). The gate is `scripts/check_cadence.py --pr <n> --json`, which the stage merge, the sync merge and
the home's own merges run (`check`).

The gate is agent-cadence's script: there is no `gate:` key, and in agent-cadence's own source it is the script
under `files/`. A checkout without it has no gate and is unserved (§5): the home runs nothing there.

A repo that pins agent-cadence (`docs/cadence.toml`'s `[agent-cadence]`, dev-cadence TD-129) carries no copy:
its gate is the pinned tree's script, run through **the resolver** (`command`, §5 *How the readers find
agent-cadence*, TD-1014), which calls the launcher this build vendors (`sessionorc/agent_cadence.py`) with the
host agent's own Python. While a repo still has the lock, its copy's paths are read.

The reads (`head`, `check`, `tree`) shell out and are called in a thread; the rest is pure."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

SCRIPT = "scripts/check_cadence.py"
VERDICTS = ("pass", "fail", "unknown")
SOURCE_SCRIPT = f"files/{SCRIPT}"
DEFAULT_GATE = f"python3 {SCRIPT} --pr {{pr}} --json"
SOURCE_GATE = f"python3 {SOURCE_SCRIPT} --pr {{pr}} --json"
# The oldest agent-cadence commit whose files this build reads (§5 *Which agent-cadence*, TD-1012): first agent-cadence
# TD-106 (#241), the vendoring of ledgerboard v1.0, from which its scripts read and write the ledger and the
# board in the ledgerboard format `seams.ledger` reads; raised to dev-cadence TD-132 (#326), where
# `cadence_layer.py --json` lists the person's layers for `shiftlead.layers` (§4.8 *The person's own additions*,
# TD-1016). Raised only by the PR that needs a newer one, and only once every registered consumer's lock is at or
# after it (a raise past the roster unserves it).
# What goes once every session is given a guide (design §5 *How long the older words stay*, TD-3588). The change that
# raises this to a commit holding all five guides takes out `repoconfig.cadence_guide`'s *no guide* row and the *not
# read here* row's last sentence; the *synced copies* row goes when a repo that keeps copies is no longer served; the
# later of those two also takes out *since an entry can lag it* (`briefs/standard/build.md`) and *(entries lag reality
# — grep before building)* (`briefs/grinder.md`).
OLDEST = "611d911b1d88cc492ef849aa226d90f47a60a7bd"
# The oldest agent-cadence commit that reads a v2 ledger, a directory (§4.4 *Either layout*, §5 *Which agent-cadence*,
# TD-1144): dev-cadence #405, where `ledger_next_id.py` first reads one and `ledger.py` gains `layout_at`
OLDEST_V2 = "b9236c8a6be84b52048e0bd6517001fad13f0033"
# agent-cadence's seed (TD-1208, agent-cadence TD-191's cutover): `ShiftLead/agent-cadence`'s first commit, a
# snapshot of agent-cadence at 0ad7b2f with no parents, so a tree newer than OLDEST and OLDEST_V2 on a history that
# holds neither; a commit that descends from it is at or after both
SEED = "35b4b4a1e9ad9c76b69727415e8553a5778a4be7"
LOCK = "docs/cadence-sync.lock"  # the copy's lock, while a repo still has one (`sync.LOCK`)
PIN = "docs/cadence.toml"  # the pin's file: `[agent-cadence]`'s `source` and `ref` (dev-cadence TD-129)
# the pin's header as the SessionStart line's grep finds it (TD-1023): the twin of agent-cadence's
# `launcher/words.py` PIN_HEADER_RE, `[^\S\n]` standing for the shell's `[[:space:]]` within a line
PIN_HEADER_RE = re.compile(r"^[^\S\n]*\[agent-cadence\][^\S\n]*(#.*)?$", re.M)
# agent-cadence's launcher, vendored frozen from its `launcher/agent_cadence.py` at LAUNCHER_COMMIT (TD-1014); a
# pinned tree names the lowest launcher interface it runs under, so a newer one is a ShiftLead release
LAUNCHER = Path(__file__).with_name("agent_cadence.py")
LAUNCHER_COMMIT = "29210e6c17c473cdeee50ba65e7bb1696819dfc3"
TREE_TIMEOUT = 330.0  # one resolve: the launcher's first clone or fetch of a source is bounded at 300 s
GATE_SCRIPT = "check_cadence.py"  # the gate, as the pinned tree's `files/scripts/` holds it
FORGE_SCRIPT = "forge.py"  # the forge reader, whose `squash-message` composes cadence step 5's squash (TD-1412)
SQUASH_WORD = "squash-message"
SWEEP_LIFTS_WORD = "gate-sweep-lifts"  # its `check_cadence.py`'s carve-out for a pass's lifts (§4.4)
# the copy's paths, while a repo still has a lock (a brief's layout slots, §5 *The seams*); agent-cadence's own
# source holds each under `files/`, and a pinned tree's `files/` holds each by the same relative path
COPY_GATE = SCRIPT
COPY_LEDGER = "scripts/ledger.py"
COPY_RULES = "docs/cadence.md"
PINNED_GATE = f"agent-cadence run {GATE_SCRIPT} --pr {{pr}} --json"
TREE_FOR = 60.0  # one resolve answers every reader of one reading: a launcher that cannot fetch is asked once
_trees: dict[tuple[str, tuple[str, str] | None], tuple[float, tuple[Path | None, str | None]]] = {}


SOURCE_MARKS = ("sync.sh", "launcher/INTERFACE")  # either, beside `files/`: `sync.sh` until it retires (TD-1024)


def is_source(root: Path | str) -> bool:
    """Whether `root` is agent-cadence's own source (§5 *The seams*): a root holding `files/` and `sync.sh` or,
    once that retires, `launcher/INTERFACE`, which carries no lock and whose every agent-cadence path is under
    `files/`."""
    root = Path(root)
    return (root / "files").is_dir() and any((root / mark).is_file() for mark in SOURCE_MARKS)


class PinError(ValueError):
    """A `docs/cadence.toml` whose `[agent-cadence]` the launcher would refuse, in its words."""


def pin(root: Path | str) -> tuple[str, str] | None:
    """`(source, ref)` from the root's `docs/cadence.toml` `[agent-cadence]`, as the launcher reads it, or
    None where there is no pin; one it would refuse raises `PinError`."""
    from sessionorc import agent_cadence as launcher

    try:
        return launcher.read_pin(str(root))
    except launcher.Refusal as e:
        raise PinError(str(e)) from None


def pinned(root: Path | str) -> bool:
    """Whether the repo runs agent-cadence through its pin (§5 *How the readers find agent-cadence*): a
    `[agent-cadence]` table in its `docs/cadence.toml` and no lock — while it still has the lock, its copy
    is read — and never agent-cadence's source, which runs from its own tree."""
    root = Path(root)
    if is_source(root) or (root / LOCK).is_file() or not (root / PIN).is_file():
        return False
    try:
        return pin(root) is not None
    except PinError:
        return True


def hook_pinned(root: Path | str, *, timeout: float = 10, lapse: bool = False) -> bool:
    """Whether the SessionStart line runs in its pinned mode for `root` (design §4.2, TD-1023): the main
    checkout's `docs/cadence.toml` — the first entry of `git worktree list`, else `root` itself, as the
    line's `${r:-…}` falls back — has a `[agent-cadence]` header (`PIN_HEADER_RE`, matched as the line's grep
    and the launcher match it). The hooks' view, not `pinned`: a repo pinned with its lock still there is
    hook-pinned. False where the file is missing or unreadable. `timeout` bounds its `git` read; with `lapse`,
    a read past it raises `subprocess.TimeoutExpired` rather than reading as no worktree list (the start hooks'
    runner under a deadline, design §4.3 *Before the pane*)."""
    root = Path(root)
    try:
        listed = subprocess.run(
            ["git", "-C", str(root), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        ).stdout
    except subprocess.TimeoutExpired:
        if lapse:
            raise
        listed = ""
    except (OSError, subprocess.SubprocessError, ValueError):
        listed = ""
    first = listed.splitlines()[0] if listed else ""
    main = Path(first.removeprefix("worktree ")) if first.startswith("worktree ") else root
    try:
        text = (main / PIN).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False
    return PIN_HEADER_RE.search(text) is not None


def holds(root: Path | str) -> bool:
    """Whether the checkout holds agent-cadence (design §4.7 **`ao repo add`**): its lock, its pin, or agent-cadence's
    own source. A pin the launcher would refuse is held still: the reading says it is unserved, and why."""
    return (Path(root) / LOCK).is_file() or is_source(root) or pinned(root)


def command(repo: Path | str, word: str, *args: str) -> tuple[list[str], dict[str, str]]:
    """The command to run agent-cadence's `word` for `repo` (§5 *How the readers find agent-cadence*): the
    argv and environment, `CADENCE_REPO_ROOT` included. The vendored launcher runs under this process's
    own Python (the host agent's venv), never one found on a login `PATH`."""
    argv = [sys.executable, str(LAUNCHER), "-C", str(repo), word, *args]
    return argv, {**os.environ, "CADENCE_REPO_ROOT": str(repo)}


def typed(word: str, *args: str, venv: str | None = None) -> str:
    """The resolver's command for `word` as a brief names it for a session to type (§5 *The seams*): the
    vendored launcher under this install's Python, with no `-C`, so it resolves the checkout the session
    runs in — a worktree's own ledger, a bump branch's own pin — and sets `CADENCE_REPO_ROOT` itself. For a
    session on a container node, `venv` is the node's own (`containers.INSIDE_VENV`), where the home's paths
    are not there: its `bin/agent-cadence`, the console script over the same launcher under the node's Python."""
    if venv is not None:
        return shlex.join([f"{venv}/bin/agent-cadence", word, *args])
    return shlex.join([sys.executable, str(LAUNCHER), word, *args])


def _launcher_words(text: str) -> str:
    """The launcher's refusal, its `agent-cadence: ` prefix dropped; an interface this build's launcher is
    too old for is said as what cures it, a newer ShiftLead."""
    why = (text.strip().splitlines() or ["no reason given"])[-1].removeprefix("agent-cadence: ").strip()
    if m := re.match(r"this pin needs launcher interface (\d+); this launcher is (\d+)", why):
        return f"it needs launcher interface {m[1]}, this build carries {m[2]} — a newer ShiftLead"
    return why


def tree(root: Path | str, timeout: float = TREE_TIMEOUT) -> tuple[Path | None, str | None]:
    """The pinned payload (the tree's `files/`) the resolver finds for `root`, or `(None, why)` in the
    launcher's words: a pin it cannot resolve (a fetch that failed, an interface too new) leaves the repo
    unserved by name (§5). A tree once made is cached by the launcher, so a read after the first is local;
    the answer for one root and pin is kept `TREE_FOR` seconds, so the readers of one reading ask once."""
    try:
        key = (str(root), pin(root))
    except PinError as e:
        return None, str(e)
    if (hit := _trees.get(key)) is not None and time.monotonic() - hit[0] < TREE_FOR:
        return hit[1]
    got = _tree(root, timeout)
    _trees[key] = (time.monotonic(), got)
    return got


def composes(root: Path | str) -> tuple[bool | None, str | None]:
    """Whether `root`'s pinned tree composes step 5's squash (§6 *Sync* step 5, TD-1419): `(True, None)` where
    its `scripts/forge.py` names `squash-message`, `(False, None)` where it does not (a pin older than
    agent-cadence TD-233), `(None, why)` where the tree or the file could not be read — never taken as *no*."""
    payload, why = tree(root)
    if payload is None:
        return None, why or "the pinned tree could not be resolved"
    try:
        text = (Path(payload) / "scripts" / FORGE_SCRIPT).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return None, f"the pinned tree's scripts/{FORGE_SCRIPT} could not be read: {getattr(e, 'strerror', None) or e}"
    return SQUASH_WORD in text, None


def sweep_lifts(root: Path | str) -> tuple[bool | None, str | None]:
    """Whether `root`'s pinned tree has the merge check's verdict for a gate sweep's lifts (§4.4 *The home lands
    it*): `(True, None)` where its `scripts/check_cadence.py` names `gate-sweep-lifts`, `(False, None)` where it
    does not, `(None, why)` where the tree or the script could not be read — never taken as *no*, as `composes`."""
    payload, why = tree(root)
    if payload is None:
        return None, why or "the pinned tree could not be resolved"
    try:
        text = (Path(payload) / "scripts" / GATE_SCRIPT).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return None, f"the pinned tree's scripts/{GATE_SCRIPT} could not be read: {getattr(e, 'strerror', None) or e}"
    return SWEEP_LIFTS_WORD in text, None


def _tree(root: Path | str, timeout: float) -> tuple[Path | None, str | None]:
    argv, env = command(root, "path")
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, f"the launcher gave no answer in {timeout:.0f}s"
    except OSError as e:
        return None, f"the launcher could not run: {e.strerror or e}"
    out = cp.stdout.strip()
    if cp.returncode != 0:
        return None, _launcher_words(cp.stderr)
    if not out or not Path(out).is_dir():
        return None, f"the launcher named {out or 'no tree'}, which is not a directory here"
    return Path(out), None


def has_script(root: Path | str) -> bool:
    """Whether `root` is a checkout the home can see that carries the script (under `files/` in
    agent-cadence's source, in the pinned tree for a pinned repo): a repo not on agent-cadence, or a path
    that is not a directory here, gives no reading."""
    if pinned(root):
        payload, _ = tree(root)
        return payload is not None and (payload / "scripts" / GATE_SCRIPT).is_file()
    return (Path(root) / (SOURCE_SCRIPT if is_source(root) else SCRIPT)).is_file()


def gate(root: Path | str) -> str | None:
    """The checkout's merge gate (§5 *The seams*, TD-1011): agent-cadence's script, `SOURCE_GATE` in
    its source, `PINNED_GATE` (through the resolver) in a pinned repo and `DEFAULT_GATE` elsewhere, when
    the checkout holds it; None otherwise — the repo is then unserved. No key is read."""
    if not has_script(root):
        return None
    if is_source(root):
        return SOURCE_GATE
    return PINNED_GATE if pinned(root) else DEFAULT_GATE


PRECHECK_SCRIPT = "precheck.py"  # agent-cadence's local precheck (agent-cadence §4.12), in each layout's `scripts/`
PRECHECK_READ = 20.0


def precheck_command(root: Path | str, rev: str) -> tuple[str | None, str | None]:
    """The repo's `precheck` from `docs/cadence.toml` at `rev` (design §6 *Where `precheck` is read*, TD-1037):
    `(command, None)`, `(None, None)` where it sets none — no file at `rev`, or a value that is not a
    non-empty string — or `(None, why)` where `rev` is not there, or the file cannot be read or does not parse:
    `tomllib` on the blob, no script, so a pinned repo reads it too."""
    try:
        cp = subprocess.run(
            ["git", "-C", str(root), "cat-file", "blob", f"{rev}:{PIN}"],
            capture_output=True, timeout=PRECHECK_READ, stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"{PIN} could not be read: {type(e).__name__}"
    if cp.returncode != 0:  # no file at `rev` is no `precheck`; no `rev` at all is not known
        try:
            there = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--verify", "-q", f"{rev}^{{commit}}"],
                capture_output=True, timeout=PRECHECK_READ, stdin=subprocess.DEVNULL,
            ).returncode == 0  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            there = False
        return None, (None if there else f"{PIN} could not be read: no {rev} here")
    try:
        got = tomllib.loads(cp.stdout.decode(errors="replace")).get("precheck")
    except tomllib.TOMLDecodeError:
        return None, f"{PIN} does not parse"
    return (got.strip(), None) if isinstance(got, str) and got.strip() else (None, None)


NO_PRECHECK = "{repo} sets no precheck, so its pull requests cannot finish"  # §4.9d (TD-2421)
NO_PRECHECK_CURE = "set precheck in {repo}'s docs/cadence.toml"


def sets_no_precheck(root: Path | str) -> bool:
    """Whether the repo at `root` sets no `precheck` on its default branch (TD-2421): `origin`'s as this clone last
    saw it, else the local branch of that name. A flow takes a stage's work as finished only on a passing
    `cadence/precheck`, so such a repo's pull requests can never finish (§4.9d *A team whose repo sets no
    precheck*). False where it sets one, and where neither branch can be read: what is not known is not said."""
    from sessionorc import board

    branch = board.default_branch(Path(root))
    for rev in (f"origin/{branch}", branch):
        command, why = precheck_command(root, rev)
        if why is None:
            return command is None
    return False


def precheck_script(root: Path | str) -> tuple[tuple[list[str], dict[str, str] | None] | None, str | None]:
    """How to start agent-cadence's `precheck.py` for `root` (design §6 *What runs*, TD-1037): `((argv, env), None)`
    in the gate's three layouts — agent-cadence's own `files/scripts/`, the resolver's `agent-cadence run` in a
    pinned repo (its env `command`'s, as the pinned gate runs), the checkout's `scripts/` — env None but in the
    pinned one; `(None, why)` where the script is absent, as in a pinned tree older than it."""
    absent = f"no {PRECHECK_SCRIPT} here"
    if pinned(root):
        payload, why = tree(root)
        if payload is None:
            return None, why
        if not (payload / "scripts" / PRECHECK_SCRIPT).is_file():
            return None, absent
        return command(root, "run", PRECHECK_SCRIPT), None
    rel = f"files/scripts/{PRECHECK_SCRIPT}" if is_source(root) else f"scripts/{PRECHECK_SCRIPT}"
    if not (Path(root) / rel).is_file():
        return None, absent
    return ([sys.executable, rel], None), None


def precheck_typed(root: Path | str, pr: int) -> str:
    """The `precheck.py --pr <pr>` line a session types for `root` (design §4.8, TD-1036): the resolver's
    in a pinned repo, else the layout's own copy — the words of a refusal, never run here."""
    if pinned(root):
        return typed("run", PRECHECK_SCRIPT, "--pr", str(pr))
    return f"python3 {'files/' if is_source(root) else ''}scripts/{PRECHECK_SCRIPT} --pr {pr}"


def precheck_person(root: Path | str, pr: int, fork: bool = True) -> str | None:
    """The `precheck.py --pr <pr> --fork-ok` line the person types for a fork's PR in `root` (design §4.5
    screen 11 *Review*, TD-1292), with no `--fork-ok` for another login's (`fork` False, TD-3151), never a
    session's: `cd <root> && ` and, in a pinned repo, the console script `agent-cadence run …`, which
    resolves the pin from the checkout it runs in; else the layout's own copy, None where that file is not on disk.
    It never resolves the tree, which can block for minutes."""
    lead = f"cd {shlex.quote(str(root))} && "
    ok = ["--fork-ok"] if fork else []
    if pinned(root):
        return lead + shlex.join(["agent-cadence", "run", PRECHECK_SCRIPT, "--pr", str(pr), *ok])
    rel = f"{'files/' if is_source(root) else ''}scripts/{PRECHECK_SCRIPT}"
    if not (Path(root) / rel).is_file():
        return None
    return lead + shlex.join(["python3", rel, "--pr", str(pr), *ok])


STATES = ("open", "merged", "closed")


def head(root: Path | str, pr: int, timeout: float = 20.0) -> tuple[str, str] | None:
    """The PR's head commit and its state — `open`, `merged` or `closed` — or None when `gh` could not
    say (no such PR, no network): an entry keeps the head it was read at, so a PR whose head moved is
    read again."""
    try:
        cp = subprocess.run(
            ["gh", "pr", "view", str(pr), "--json", "headRefOid,state"],
            capture_output=True, text=True, timeout=timeout, cwd=str(root),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    if cp.returncode != 0:
        return None
    try:
        out = json.loads(cp.stdout or "{}")
    except json.JSONDecodeError:
        return None
    sha = out.get("headRefOid") if isinstance(out, dict) else None
    state = str(out.get("state") or "").lower() if isinstance(out, dict) else ""
    if not isinstance(sha, str) or not sha or state not in STATES:
        return None
    return sha, state


def check(
    root: Path | str,
    pr: int,
    timeout: float = 120.0,
    trailers: Path | str | None = None,
    host_config: Path | str | None = None,
) -> dict[str, Any] | None:
    """One run of the repo's gate on one PR in `root`: `{verdict, failed}`, or None for **no
    reading** — no gate, or a run that could not be made. `failed` is the `rule` of each row whose
    status is `fail`, in the script's order, and there is no reading for an exit of 2 (no such PR) or
    output that is not the script's. `trailers`, a path, has the gate write its trailer file there
    (`--trailers`, cadence step 5's first part, §6 *Sync* step 4). `host_config`, the home's `host-log.toml`, is what
    a sweep's `host-log` lift is read again by (`--host-config`, §4.4): pass it only to a pin with that verdict."""
    if not has_script(root):
        return None
    extra = ["--trailers", str(trailers)] if trailers is not None else []
    extra += ["--host-config", str(host_config)] if host_config is not None else []
    if pinned(root):  # the pinned tree's script, through the resolver (TD-1014)
        argv, env = command(root, "run", GATE_SCRIPT, "--pr", str(pr), "--json", *extra)
    else:
        script = SOURCE_SCRIPT if is_source(root) else SCRIPT
        argv, env = [sys.executable, script, "--pr", str(pr), "--json", *extra], None
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=str(root), env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if cp.returncode == 2:
        return None
    return parse(cp.stdout, pr)


def parse(text: str, pr: int) -> dict[str, Any] | None:
    """`{verdict, failed}` from the script's `--json`, or None when it is not that."""
    try:
        out = json.loads(text or "")
    except json.JSONDecodeError:
        return None
    prs = out.get("prs") if isinstance(out, dict) else None
    got = next((p for p in prs or [] if isinstance(p, dict) and p.get("pr") == pr), None)
    if got is None or got.get("verdict") not in VERDICTS:
        return None
    rows = [r for r in got.get("rows") or [] if isinstance(r, dict)]
    return {"verdict": got["verdict"], "failed": [str(r.get("rule")) for r in rows if r.get("status") == "fail"]}
