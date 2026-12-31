"""The one reader of an audit's globs (design §4.9c *An audit counts the merges that touch its paths*, TD-3037).

Every glob in an audit's keys — `touching:`, `fixes:`' `paths`, a coverage tool's `paths` and `ignore:` — is read in one
syntax, **git's pathspec glob** (`:(glob)<g>`): `*` and `?` stop at a `/`, `**/` matches no directory or several, a
trailing `/**` everything under a directory, so `**/*.py` matches a top-level `x.py` and `docs/**` matches `docs/x.md`;
a glob with no wildcard matches its path and everything under it, as a pathspec does. A glob led by `!` excludes
(`:(exclude,glob)<g>`), so a list of exclusions alone takes every path the exclusions leave.

`pathspecs` writes a list for git (`git rev-list … -- <pathspecs>`), and `matches` reads a path against it as git would,
for a check that has a file's name and no commit to ask git about.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Any

WILD = re.compile(r"[*?\[\\]")


def problem(globs: Any) -> str | None:
    """Why `globs` is not a list of globs (a list of non-empty strings, a bare `!` none), or None."""
    if not isinstance(globs, list) or not globs:
        return "is a list of globs"
    for g in globs:
        if not isinstance(g, str) or not g.strip() or g.strip() == "!":
            return f"is a list of globs, and {g!r} is none"
    return None


def split(globs: Iterable[str]) -> tuple[list[str], list[str]]:
    """The globs a path must match one of, and those it must match none of (written with a leading `!`)."""
    take, leave = [], []
    for g in globs:
        g = str(g).strip()
        (leave if g.startswith("!") else take).append(g[1:] if g.startswith("!") else g)
    return take, leave


def pathspecs(globs: Iterable[str]) -> list[str]:
    """`globs` as git's pathspecs: `:(glob)<g>`, and `:(exclude,glob)<g>` for one led by `!`. A list of exclusions
    alone is given git as it is: git reads it as every path but those."""
    take, leave = split(globs)
    return [f":(glob){g}" for g in take] + [f":(exclude,glob){g}" for g in leave]


@lru_cache(maxsize=512)
def _regex(glob: str) -> re.Pattern[str]:  # noqa: C901 — TD-3725
    """`glob` as git's wildmatch reads it under `WM_PATHNAME` (pathspec glob magic)."""
    out, i, n = [], 0, len(glob)
    while i < n:
        c = glob[i]
        if c == "*":
            j = i
            while j < n and glob[j] == "*":
                j += 1
            stars = j - i
            at_start = i == 0 or glob[i - 1] == "/"
            at_end = j == n or glob[j] == "/"
            if stars >= 2 and at_start and at_end:
                if j == n:  # `**` last: everything, at any depth
                    out.append(".*")
                else:  # `**/`: no directory or several
                    out.append("(?:.*/)?")
                    j += 1
            else:
                out.append("[^/]*")
            i = j
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = i + 1
            if j < n and glob[j] in "!^":
                j += 1
            if j < n and glob[j] == "]":
                j += 1
            while j < n and glob[j] != "]":
                j += 1
            if j >= n:  # no closing bracket: a literal `[`
                out.append(re.escape(c))
                i += 1
                continue
            body = glob[i + 1 : j]
            if body[:1] in ("!", "^"):
                body = "^" + body[1:]
            out.append("[" + body.replace("\\", "\\\\") + "]")
            i = j + 1
        elif c == "\\" and i + 1 < n:
            out.append(re.escape(glob[i + 1]))
            i += 2
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out), re.DOTALL)


def _one(path: str, glob: str) -> bool:
    if not WILD.search(glob):  # a pathspec with no wildcard: the path itself, or a directory over it
        bare = glob.rstrip("/")
        return path == bare or path.startswith(bare + "/") or not bare
    return _regex(glob).fullmatch(path) is not None


def matches(path: str, globs: Sequence[str]) -> bool:
    """Whether `path` (relative to the repo's root, `/`-separated) is one `globs` takes, as git's pathspecs would."""
    take, leave = split(globs)
    if take and not any(_one(path, g) for g in take):
        return False
    return not any(_one(path, g) for g in leave)
