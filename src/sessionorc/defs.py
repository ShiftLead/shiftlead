"""The home's definition files have a history (design §4.9 *What is left at the home has a history*,
TD-210, TD-229 slice 5): at the home, `~/.shiftlead` is a git work tree that tracks `org.yml`,
`profiles.yml`, `logins.yml` (§4.2b, TD-1974) and `settings.yml`, and the org's `flows/`, `roles/` and
`briefs/` directories (§4.9c, TD-313, TD-2865), and ignores the rest — sessions, runs and mail are state, and
`hosts.yml` is this machine's own. The home's host agent is the one committer, through this module; this module,
`sessionorc`'s own code, reads none of the files for meaning, only whether each `.yml` parses as YAML (the
`shiftlead.home_calls` code the host agent runs does read `org.yml`, §5 *Who reads them*). Nothing here adds a
remote or pushes."""

from __future__ import annotations

import logging
import subprocess
import threading
from collections.abc import Mapping
from pathlib import Path

import yaml

from sessionorc import paths, yamltext

log = logging.getLogger(__name__)

# `logins.yml` beside `profiles.yml` until the switch-over takes that out (§4.2b *Where it lives*, TD-1974, TD-1976)
TRACKED = ("org.yml", "profiles.yml", "logins.yml", "settings.yml")
# the org's flow, role and brief directories (§4.9c *Where flows and roles live*, TD-313; *Where a brief lives*,
# TD-2865): whole files under each
TRACKED_DIRS = ("flows", "roles", "briefs")
DEFINITIONS = (*TRACKED, *TRACKED_DIRS)
IGNORE = (
    "# the home's definitions (design §4.9): these are tracked, the rest is state\n*\n!.gitignore\n"
    + "".join(f"!{f}\n" for f in TRACKED)
    # `*` matches at every depth, so a directory is let back in and then everything under it
    + "".join(f"!{d}/\n!{d}/**\n" for d in TRACKED_DIRS)
)
# the committer's own name, and nothing of the person's git setup that could stop or sign a commit
_GIT = (
    "git",
    "-c", "user.name=shiftlead",
    "-c", "user.email=shiftlead@localhost",
    "-c", "core.hooksPath=/dev/null",
    "-c", "commit.gpgsign=false",
)  # fmt: skip


# one commit at a time in this process, whoever calls `commit` and from whatever thread (§4.9 *What is left at the home
# has a history*, TD-2690): two gits at once meet on the index's lock, and one of the two commits is lost
_COMMIT_LOCK = threading.Lock()


def _git(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*_GIT, "-C", str(home), *args], capture_output=True, text=True, timeout=30)


def is_tree(home: Path | None = None) -> bool:
    """Whether the home is a work tree of its own (its `.git` here, not a repo it happens to sit in)."""
    return ((home or paths.home()) / ".git").exists()


def clean(path: Path) -> bool:
    """Whether the file `path` in the home's tree is tracked and no different from HEAD (§6 *A reserve is
    the account's*, TD-1581: the migration moves a reserve only once the file as it stood is committed,
    HEAD being its restore point). A pure read, blocking: the tick runs it in a thread. False for an
    untracked or modified file, and for a home that is no tree."""
    home = path.parent
    if not is_tree(home):
        return False
    try:
        tracked = _git(home, "ls-files", "--error-unmatch", "--", path.name)
        return tracked.returncode == 0 and _git(home, "diff", "--quiet", "HEAD", "--", path.name).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def head(home: Path | None = None) -> str:
    """The home tree's HEAD commit, or `""` where it has none or is no tree: the restore point the reserve
    migration's note names (§6 *The migration*, TD-1581). A pure read, blocking."""
    home = home or paths.home()
    if not is_tree(home):
        return ""
    try:
        cp = _git(home, "rev-parse", "--verify", "-q", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return ""
    return cp.stdout.strip() if cp.returncode == 0 else ""


def init(home: Path | None = None) -> bool:
    """Make the home a work tree that tracks the definition files (`ao service install`, at the home and
    never on a node), and commit what it holds as the first entry. False when it already is one."""
    home = home or paths.home()
    if is_tree(home):
        return False
    home.mkdir(parents=True, exist_ok=True)
    cp = _git(home, "init", "-q")
    if cp.returncode != 0:
        raise RuntimeError(cp.stderr.strip() or "git init failed")
    _let_in(home)
    commit("the home's definitions, first tracked", home=home, files=(".gitignore", *DEFINITIONS))
    return True


def _let_in(home: Path) -> bool:
    """Write `IGNORE`'s lines into the home's `.gitignore`, and True when it changed: a file of the
    person's own keeps its lines and the definitions are let back in after them. A home made a work
    tree before a line was added (the directories, TD-313) gains it on its next commit."""
    ignore = home / ".gitignore"
    have = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    if not have:
        ignore.write_text(IGNORE, encoding="utf-8")
        return True
    if missing := [line for line in IGNORE.splitlines()[1:] if line not in have.splitlines()]:
        ignore.write_text(have.rstrip("\n") + "\n" + "\n".join(missing) + "\n", encoding="utf-8")
        return True
    return False


def _parses(p: Path) -> bool:
    try:
        yamltext.load(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return False
    return True


def commit(message: str, *, home: Path | None = None, files: tuple[str, ...] = DEFINITIONS) -> bool:
    """Commit `files` as they stand with `message`, and True when a commit was made. A name in
    `TRACKED_DIRS` stands for every file under that directory. A `.yml` file that does not parse as
    YAML is left out until it does; one removed is committed as removed; a home that is no work tree
    commits nothing. A `.gitignore` that lacks one of `IGNORE`'s lines (a file or a directory added to the
    tracked ones after the home became a tree) gains it, in the same commit, so the file is never ignored. A git
    that fails is logged, never raised: the write it follows has already happened and stands. Blocking, and one at a
    time in the process (`_COMMIT_LOCK`): a caller on the event loop runs it in a thread."""
    home = home or paths.home()
    if not is_tree(home):
        return False
    with _COMMIT_LOCK:
        return _commit(message, home, files)


def _commit(message: str, home: Path, files: tuple[str, ...]) -> bool:  # noqa: C901 — TD-3728
    try:
        tracked = set(_git(home, "ls-files", "-z").stdout.split("\0"))
        if _let_in(home):
            files = (".gitignore", *files)
        take = []
        for f in _expand(home, files, tracked):
            p = home / f
            if p.exists():
                if f.endswith(".yml") and not _parses(p):
                    log.info("%s does not parse as YAML: left uncommitted until it does", p)
                    continue
                take.append(f)
            elif f in tracked:
                take.append(f)  # removed: the removal is the change
        if not take:
            return False
        cp = _git(home, "add", "-A", "--", *take)
        if cp.returncode != 0:
            log.warning("the home's definitions: git add failed: %s", cp.stderr.strip())
            return False
        if _git(home, "diff", "--cached", "--quiet", "--", *take).returncode == 0:
            return False  # nothing changed
        cp = _git(home, "commit", "-q", "-m", message, "--", *take)
        if cp.returncode != 0:
            log.warning("the home's definitions: git commit failed: %s", cp.stderr.strip() or cp.stdout.strip())
            return False
    except (OSError, subprocess.SubprocessError):
        log.exception("the home's definitions: committing %r failed", message)
        return False
    log.info("the home's definitions committed: %s", message)
    return True


Values = Mapping[tuple[str, ...], Mapping[str, str]]


def changes(
    before: object,
    after: object,
    prefix: str = "",
    labels: Mapping[str, Mapping[str, str]] | None = None,
    values: Values | None = None,
) -> list[str]:
    """What a settings write changed, as a commit message reads it: `usage_gate.claude-code:paul.week 30 → 20`,
    a key added or removed with `none` on its missing side. `labels` is by position: `{<top key>: {<name>: <label>}}`,
    and a name directly under that top key is told by its label, the name beside it (§4.2b:
    `usage_gate.claude-code:paul (shown as "work laptop").week 30 → 20`); the same name anywhere else stays bare.
    `values` is by position too: `{<path>: {<name>: <label>}}`, a path's parts the keys from the top, `*` any one, and
    a value at that path — a string, or each string of a list — is told by its label the same way
    (`teams.night.logins [] → [claude-code:claude-paul (shown as "work laptop")]`). The caller composes both; this
    reads no file for them."""
    return _changes(before, after, prefix, labels or {}, None, (), values or {})


def _changes(
    before: object,
    after: object,
    prefix: str,
    labels: Mapping[str, Mapping[str, str]],
    under: Mapping[str, str] | None,
    path: tuple[str, ...],
    values: Values,
) -> list[str]:
    if before is None and isinstance(after, dict):
        before = {}  # a mapping added or removed is told leaf by leaf
    if after is None and isinstance(before, dict):
        after = {}
    if isinstance(before, dict) and isinstance(after, dict):
        out: list[str] = []
        for k in sorted(set(before) | set(after), key=str):
            label = under.get(str(k)) if under else None
            seg = f'{k} (shown as "{label}")' if label else str(k)
            # the names one level under a top key are the ones its labels tell (`labels`); deeper, none
            below = labels.get(str(k)) if not prefix else None
            where = f"{prefix}.{seg}" if prefix else seg
            out += _changes(before.get(k), after.get(k), where, labels, below, (*path, str(k)), values)
        return out
    if before == after:
        return []
    told = _value_labels(path, values)
    return [f"{prefix} {_word(before, told)} → {_word(after, told)}"]


def _value_labels(path: tuple[str, ...], values: Values) -> Mapping[str, str]:
    for pattern, held in values.items():
        if len(pattern) == len(path) and all(p in ("*", k) for p, k in zip(pattern, path, strict=True)):
            return held
    return {}


def _word(v: object, told: Mapping[str, str] | None = None) -> str:
    if v is None:
        return "none"
    if told and isinstance(v, str) and told.get(v):
        return f'{v} (shown as "{told[v]}")'
    if told and isinstance(v, list) and all(isinstance(x, str) for x in v) and any(told.get(x) for x in v):
        return "[" + ", ".join(_word(x, told) for x in v) + "]"
    return yaml.safe_dump(v, default_flow_style=True, width=10_000).strip().removesuffix("...").strip()


def settings_message(
    before: object,
    after: object,
    cap: int = 200,
    labels: Mapping[str, Mapping[str, str]] | None = None,
    values: Values | None = None,
) -> str:
    """`settings: <the changes>`, cut to `cap` characters, each key `labels` holds and each value `values` holds told
    by its label (`changes`)."""
    text = "; ".join(changes(before, after, labels=labels, values=values)) or "rewritten, unchanged"
    return "settings: " + (text if len(text) <= cap else text[: cap - 1] + "…")


def _expand(home: Path, files: tuple[str, ...], tracked: set[str]) -> list[str]:
    """`files` with each of `TRACKED_DIRS` among them replaced by the files under it as they stand,
    and those of its tracked files that are gone, as paths relative to the home."""
    out: list[str] = []
    for f in files:
        if f not in TRACKED_DIRS:
            out.append(f)
            continue
        here = sorted(str(p.relative_to(home)) for p in (home / f).rglob("*") if p.is_file())
        out += here + sorted(t for t in tracked if t.startswith(f + "/") and t not in here)
    return out
