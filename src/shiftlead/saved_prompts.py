"""The person's saved prompts (design §4.5 *Saved prompts*, TD-3247, built by TD-3248): the `.md` files of
`$SHIFTLEAD_HOME/prompts/` (`~/.shiftlead/prompts/`), each an optional YAML frontmatter and a body, read on each ask
and never kept. The page edits none of them: it reads them, and **+ New** writes an empty one for the person's
editor to open. ShiftLead writes nothing else there but the first two, once, where the folder is missing.

Every row is `{file, title, pinned, body, first, opening, error}`; a row with an `error` is never pinned and has no
body. Text from the person's own file (§4.5 *Whose words*): no substitution anywhere."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

import yaml

from sessionorc import paths

MAX_BYTES = 64 * 1024  # at most 64 KiB is read of a file (§4.5 *A file*)
MAX_FILES = 200  # past 200 the first 200 by name are read, the rest counted (§4.5 *A file that does not read*)
OPENING = 300  # a row's hover holds the body's first 300 characters (§4.5 *A row*)
_ORDER = re.compile(r"^\d+[-_]")  # a leading order number, not drawn (§4.5 *The order*)

# The first two (§4.5 *The first two*, Paul 2026-12-14: *seed both*): written once, where the folder is missing.
_NOTE = "note: This is a saved prompt, a file in ~/.shiftlead/prompts/. Edit it, delete it, or add your own with + New."
FIRST_TWO = {
    "10-close-out.md": (
        "---\ntitle: Close out\npinned: true\n"
        + _NOTE
        + "\n---\n\nIs there anything else we should do here before closing out this session?\n"
    ),
    "20-example.md": (
        '---\ntitle: "Example: a template"\n'
        + _NOTE
        + "\n---\n\nReview PR #<n>: read the diff, run the tests, and tell me what you would change before it merges.\n"
    ),
}
NEW_FILE = "---\ntitle: Untitled\n---\n\n"  # what + New writes: an empty body, read as *empty* until filled


def folder() -> Path:
    """`$SHIFTLEAD_HOME/prompts/` (§5 *The person's own*)."""
    return paths.home() / "prompts"


def _seed(where: Path) -> None:
    """Make the folder and the first two where no such path is (§4.5 *The first two*): the folder's absence is the
    only test, so a person who deleted them is never given them again. Each file is an exclusive create, so two
    first reads never write twice. A folder that cannot be made is left to the read, which lists nothing."""
    try:
        os.lstat(where)
        return  # the path is there — a folder, empty or not, or a link that may not follow: never seeded
    except FileNotFoundError:
        pass
    except OSError:
        return
    try:
        os.makedirs(where, exist_ok=True)
    except OSError:
        return
    for name, text in FIRST_TWO.items():
        try:
            with open(where / name, "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            pass
        except OSError:
            return


def title_from_name(name: str) -> str:
    """A title from a file's name (§4.5 *A file*): less `.md` and a leading order number, dashes and underscores
    read as spaces — or the whole file name where that leaves nothing."""
    t = _ORDER.sub("", name[:-3] if name.endswith(".md") else name).replace("-", " ").replace("_", " ").strip()
    return t or name


def _bad(name: str, error: str) -> dict[str, Any]:
    return {
        "file": name,
        "title": title_from_name(name),
        "pinned": False,
        "body": "",
        "first": "",
        "opening": "",
        "error": error,
    }


HEADER = "its header does not read"


def read_file(path: Path) -> dict[str, Any]:
    """One file as a row (§4.5 *A file*, *A file that does not read*)."""
    name = path.name
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)  # never trust the size: read bounded
    except OSError:
        return _bad(name, "cannot be read")
    if len(raw) > MAX_BYTES:
        return _bad(name, "too large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _bad(name, "not text")
    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    meta: dict[str, Any] = {}
    if lines[0] == "---":
        try:
            end = lines.index("---", 1)
        except ValueError:
            return _bad(name, HEADER)
        try:
            got = yaml.safe_load("\n".join(lines[1:end]))
        except Exception:  # noqa: BLE001 — not only YAMLError: a bad date, a bad tag or deep nesting raises others
            return _bad(name, HEADER)
        if got is not None and not isinstance(got, dict):
            return _bad(name, HEADER)
        meta = got or {}
        lines = lines[end + 1 :]
    t = meta.get("title")
    if t is not None and (not isinstance(t, str) or "\n" in t.strip() or "\r" in t):
        return _bad(name, HEADER)
    if isinstance(t, str):
        try:
            t.encode("utf-8")  # an escape can give a lone surrogate, which no page or JSON can carry
        except UnicodeEncodeError:
            return _bad(name, HEADER)
    pinned = meta.get("pinned", False)
    if not isinstance(pinned, bool):
        return _bad(name, HEADER)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    body = "\n".join(lines)
    if not body.strip():
        return _bad(name, "empty")
    title = t.strip() if isinstance(t, str) and t.strip() else title_from_name(name)
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    return {
        "file": name,
        "title": title,
        "pinned": pinned,
        "body": body,
        "first": first,
        "opening": body[:OPENING],
        "error": "",
    }


def _listed(where: Path) -> list[str] | None:
    """The names directly in the folder that are a prompt's: `.md`, not hidden, UTF-8 (JSON cannot carry a name
    that is not), sorted by code point; None where the folder cannot be listed."""
    try:
        names = os.listdir(os.fsencode(where))
    except OSError:
        return None
    out = []
    for b in names:
        n = os.fsdecode(b)
        if not n.endswith(".md") or n.startswith("."):
            continue
        try:
            n.encode("utf-8")  # a surrogate escape is a byte the name's UTF-8 does not hold
        except UnicodeEncodeError:
            continue
        out.append(n)
    return sorted(out)


def read(where: Path | None = None, seed: bool = True) -> dict[str, Any]:
    """The folder read whole (§4.5 *When it is read*): `{folder, rows, more, error}`, rows in the files' names'
    order, the first `MAX_FILES` of them, `more` the count past. `seed` makes the folder with the first two where it
    is missing; **+ New**'s route never seeds. A folder that is there and cannot be listed (a link to one that is
    gone) is `error: "cannot be read"`; one that is not there and could not be made lists nothing and says nothing.
    Nothing is cached."""
    where = where or folder()
    if seed:
        _seed(where)
    rows: list[dict[str, Any]] = []
    names = _listed(where)
    if names is None:
        there = os.path.lexists(where)
        return {"folder": str(where), "rows": [], "more": 0, "error": "cannot be read" if there else ""}
    for n in names[:MAX_FILES]:
        p = where / n
        try:
            st = os.stat(p)  # links followed
        except OSError:
            rows.append(_bad(n, "cannot be read"))
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        rows.append(read_file(p))
    return {"folder": str(where), "rows": rows, "more": max(0, len(names) - MAX_FILES), "error": ""}


def pinned(where: Path | None = None) -> tuple[list[dict[str, Any]], int]:
    """The pinned rows and the count of every row, for the Focus page's render (§4.5 *When it is read*)."""
    got = read(where)
    return [r for r in got["rows"] if r["pinned"] and not r["error"]], len(got["rows"])


def new_file(where: Path | None = None) -> Path:
    """**+ New** (§4.5 *The page edits no prompt*): make the folder, then `untitled.md`, else `untitled-2.md`, …,
    each an exclusive create holding `title: Untitled` and an empty body. Seeds nothing. Raises `OSError` where it
    cannot write, with the system's words."""
    where = where or folder()
    os.makedirs(where, exist_ok=True)
    n = 1
    while True:
        p = where / ("untitled.md" if n == 1 else f"untitled-{n}.md")
        try:
            with open(p, "x", encoding="utf-8") as f:
                f.write(NEW_FILE)
            return p
        except FileExistsError:
            n += 1
            if n > 10000:
                raise
