"""The code's size, as git knows it (design §4.9c *The home measures the code's size before an audit that asks for it*,
TD-3675).

An audit's `size:` is `{source: [<globs>], tests: [<globs>]}`, in the audit globs' one syntax (`audit_globs`), `source`
required. `read` is handed a checkout, the run's base and the commit it reads from, and returns the figures: the lines
of source and of tests at the base and at the first-parent commit `DAYS` before it, the lines added and removed between
the two and in the run's own range, and three lists of `TOP` source files. It reads by git alone, writes nothing, and
is bounded at `BOUND` seconds in all. A file counts where its extension is one of `EXTENSIONS` and git does not read it
as binary; one both lists match is a test.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from sessionorc import gitinfo
from shiftlead import audit_globs

KEYS = ("source", "tests")
# the one list of what is source
EXTENSIONS = frozenset(
    {
        "bash",
        "c",
        "cc",
        "clj",
        "cjs",
        "cpp",
        "cs",
        "css",
        "cts",
        "dart",
        "erl",
        "ex",
        "exs",
        "go",
        "h",
        "hpp",
        "hs",
        "htm",
        "html",
        "java",
        "js",
        "jsx",
        "kt",
        "kts",
        "less",
        "lua",
        "m",
        "mjs",
        "mm",
        "mts",
        "php",
        "pl",
        "pm",
        "ps1",
        "py",
        "pyi",
        "r",
        "rb",
        "rs",
        "scala",
        "scss",
        "sh",
        "sql",
        "svelte",
        "swift",
        "ts",
        "tsx",
        "vue",
        "zsh",
    }
)
DAYS = 30
TOP = 10
BOUND = 60.0  # seconds for one whole reading
KINDS = ("source", "tests")


class Unread(Exception):
    """The figures could not be read, and why."""


@dataclass(frozen=True)
class Config:
    source: tuple[str, ...]
    tests: tuple[str, ...] | None = None


def problem(raw: Any) -> str | None:
    """Why an audit's `size:` is not `{source: [<globs>], tests: [<globs>]}`, `tests` optional, or None."""
    if not isinstance(raw, Mapping):
        return "is `{source: [<globs>], tests: [<globs>]}`"
    for k in raw:
        if k not in KEYS:
            return f"has no key `{k}`; it has source and tests"
    if "source" not in raw:
        return "needs `source`, a list of globs"
    for k in KEYS:
        if k in raw and (why := audit_globs.problem(raw[k])):
            return f"`{k}` {why}"
    return None


def config_of(audit: Mapping[str, Any] | None) -> Config | None:
    """The `size:` of an audit, or None where it has none or one the check refuses."""
    raw = (audit or {}).get("size")
    if raw is None or problem(raw) is not None:
        return None
    tests = raw.get("tests")
    return Config(tuple(raw["source"]), tuple(tests) if tests else None)


def kind_of(path: str, cfg: Config) -> str | None:
    """`source`, `tests` or None (not counted) for `path`."""
    if PurePosixPath(path).suffix.lstrip(".").lower() not in EXTENSIONS:
        return None
    if cfg.tests and audit_globs.matches(path, cfg.tests):
        return "tests"
    return "source" if audit_globs.matches(path, cfg.source) else None


class _Git:
    """Read-only git in `root`, every command within what is left of one bound."""

    def __init__(self, root: Path | str, bound: float) -> None:
        self.root, self.bound = str(root), bound
        self.until = time.monotonic() + bound

    def __call__(self, *args: str, ok: tuple[int, ...] = (0,)) -> str:
        left = self.until - time.monotonic()
        late = Unread(f"the read passed its bound of {self.bound:g} s")
        if left <= 0:
            raise late
        try:
            cp = subprocess.run(
                [*gitinfo.GIT, "-C", self.root, *args],
                capture_output=True,
                timeout=left,
                env=gitinfo.read_only_env(),
            )
        except subprocess.TimeoutExpired:
            raise late from None
        except OSError as e:
            raise Unread(f"git could not be run: {e}") from None
        if cp.returncode not in ok:
            said = cp.stderr.decode("utf-8", "replace").strip().splitlines()
            raise Unread(f"`git {args[0]}` failed: {said[0] if said else cp.returncode}")
        return cp.stdout.decode("utf-8", "surrogateescape")


def _lines(git: _Git, commit: str, cfg: Config) -> dict[str, tuple[str, int]]:
    """Each counted file of `commit`, with its kind and lines, as `git grep -c ''` counts them (no binary file)."""
    out = git("grep", "-z", "-c", "-I", "-e", "", commit, ok=(0, 1))  # 1: no file has a line
    files: dict[str, tuple[str, int]] = {}
    parts = out.split("\0")
    name = parts[0]
    for part in parts[1:]:
        count, _, after = part.partition("\n")
        path = name[len(commit) + 1 :]
        if kind := kind_of(path, cfg):
            files[path] = (kind, int(count))
        name = after
    return files


def _numstat(git: _Git, a: str, b: str) -> list[tuple[int | None, int | None, str, str]]:
    """`git diff` from `a` to `b` with rename detection: (added, removed, the old path, the new one), the counts None
    for a binary file."""
    out = git("diff", "--numstat", "-z", "-M", "-l0", "--no-ext-diff", "--no-textconv", a, b)
    parts = iter(out.split("\0"))
    rows = []
    for head in parts:
        if not head:
            continue
        added, removed, path = head.split("\t", 2)
        old, new = (path, path) if path else (next(parts), next(parts))
        rows.append((None if added == "-" else int(added), None if removed == "-" else int(removed), old, new))
    return rows


def _changed(
    rows: list[tuple[int | None, int | None, str, str]],
    then: Mapping[str, tuple[str, int]],
    now: Mapping[str, tuple[str, int]],
    cfg: Config,
) -> dict[str, dict[str, int]]:
    """Lines added and removed by kind. A file renamed across kinds, or into or out of what is counted, leaves one
    whole and joins the other whole; one that only moved within its kind is nothing."""
    out = {k: {"added": 0, "removed": 0} for k in KINDS}
    for added, removed, old, new in rows:
        was, is_ = kind_of(old, cfg), kind_of(new, cfg)
        if was != is_:
            if old in then:
                out[then[old][0]]["removed"] += then[old][1]
            if new in now:
                out[now[new][0]]["added"] += now[new][1]
        elif is_ is not None and added is not None and removed is not None:
            out[is_]["added"] += added
            out[is_]["removed"] += removed
    return out


def _touched(git: _Git, since: str | None, base: str) -> dict[str, int]:
    """How many first-parent commits after `since` (None: all) up to `base` change each file, by its path at `base`."""
    span = f"{since}..{base}" if since else base
    out = git(
        "log", "--first-parent", "--diff-merges=first-parent", "--name-status", "-z", "-M", "-l0", "--format=%x01", span
    )
    counts: dict[str, int] = {}
    renamed: dict[str, str] = {}  # an older path to its path at `base`
    seen: set[str] = set()
    parts = iter(out.split("\0"))
    for part in parts:
        status = part.strip("\n")
        if status == "\x01":
            for path in seen:
                counts[path] = counts.get(path, 0) + 1
            seen = set()
        elif status:
            path = next(parts)
            if status[0] in "RC":
                new = next(parts)
                now = renamed.get(new, new)
                if status[0] == "R":
                    renamed[path] = now
                seen.add(now)
            else:
                seen.add(renamed.get(path, path))
    for path in seen:
        counts[path] = counts.get(path, 0) + 1
    return counts


def read(root: Path | str, base: str, read_from: str | None, cfg: Config, *, bound: float = BOUND) -> dict[str, Any]:
    """The figures at `base` (§4.9c). `since` is the commit `DAYS` before it, None where the repo is younger and the
    start is the empty tree; `run` is None where there is no `read_from`. Raises `Unread`."""
    git = _Git(root, bound)
    at = git("log", "-1", "--format=%ct", base).strip()
    then_at = int(at) - DAYS * 86400
    since = git("rev-list", "-1", "--first-parent", f"--before={then_at}", base).strip() or None
    now = _lines(git, base, cfg)
    then = _lines(git, since, cfg) if since else {}
    start = since or git("hash-object", "-t", "tree", "/dev/null").strip()
    rows = _numstat(git, start, base)
    month = _changed(rows, then, now, cfg)
    figures: dict[str, Any] = {"since": since}
    for kind in KINDS:
        figures[kind] = {
            "then": sum(n for k, n in then.values() if k == kind),
            "now": sum(n for k, n in now.values() if k == kind),
            **month[kind],
        }
    figures["run"] = None
    if read_from:
        before = now if read_from == base else _lines(git, read_from, cfg)
        figures["run"] = _changed(_numstat(git, read_from, base), before, now, cfg)
    origin = {new: old for _, _, old, new in rows if old != new}
    source = {p: n for p, (k, n) in now.items() if k == "source"}
    grown = []
    for path, n in source.items():
        was = origin.get(path, path)
        by = n - (then[was][1] if was in then else 0)
        if by > 0:
            grown.append((by, path, n, path not in origin and path not in then))
    figures["grew"] = [
        {"path": p, "by": by, "lines": n, "new": new}
        for by, p, n, new in sorted(grown, key=lambda g: (-g[0], g[1]))[:TOP]
    ]
    figures["largest"] = [{"path": p, "lines": n} for p, n in sorted(source.items(), key=lambda s: (-s[1], s[0]))[:TOP]]
    touched = _touched(git, since, base)
    most = sorted((p for p in source if p in touched), key=lambda p: (-touched[p], p))[:TOP]
    figures["touched"] = [{"path": p, "merges": touched[p], "lines": source[p]} for p in most]
    return figures


def reader(root: Path | str) -> Callable[[str, str | None, Config], dict[str, Any]]:
    """`read` of the checkout `root`, a reading kept for the same commits and globs: a start held for room is tried
    again each pass, and a commit's figures never change."""

    def size(base: str, read_from: str | None, cfg: Config) -> dict[str, Any]:
        key = (str(root), base, read_from, cfg)
        if key not in _READ:
            got = read(root, base, read_from, cfg)
            while len(_READ) >= _KEPT:
                _READ.pop(next(iter(_READ)))
            _READ[key] = got
        return _READ[key]

    return size


_READ: dict[tuple[str, str, str | None, Config], dict[str, Any]] = {}
_KEPT = 16
