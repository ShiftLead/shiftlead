"""`ao feedback friction` (design §4.7 *What misled a session, in its own words*, TD-4123): the `FRICTION:` lines
every session of a window wrote, gathered from every host, scrubbed as a feedback report is, and grouped by the
command each names; and `--check`, the report's publish check over any file. It reads and prints and writes
nothing. Nothing here opens a socket: `call(method, **params)` is the RPC.
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

import sessionorc
import shiftlead
from sessionorc import cadence, friction
from sessionorc.instants import instant
from shiftlead import feedback
from shiftlead import feedback_report as fr

# the kinds a name the tools' code holds is let through under: a session's, a profile's or a role's alone, and a
# folder's where it is also a session's (a worktree often has its session's name)
_LET = frozenset({"seat", "profile", "role"})
_RUN = re.compile(r"[^\W_]+(?:[-_. ][^\W_]+)*")  # words joined by the single separators a name's parts may have
_WORD = re.compile(r"[a-z][a-z0-9._-]*$")  # a word a group's key holds
FIELDS = ("tool", "command", "said", "needed")


# ── the tools' own words ─────────────────────────────────────────────────────────────────────


def parser_words(parser: argparse.ArgumentParser) -> set[str]:
    """Each command and subcommand word of `ao`'s own parser."""
    words: set[str] = set()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for word, sub in action.choices.items():
                words |= {word} | parser_words(sub)
    return words


def pinned_scripts(checkout: str) -> Path:
    """The pinned agent-cadence tree's `files/scripts` for `checkout`, or `Refused`."""
    if cadence.is_source(checkout):
        scripts = Path(checkout) / "files" / "scripts"
    else:
        payload, why = cadence.tree(checkout)
        if payload is None:
            raise fr.Refused(f"the pinned agent-cadence tree of {checkout} cannot be read: {why}")
        scripts = payload / "scripts"
    if not scripts.is_dir():
        raise fr.Refused(f"the pinned agent-cadence tree of {checkout} has no scripts folder ({scripts})")
    return scripts


def code_files(scripts: Path) -> list[Path]:
    """The `.py` and `.sh` files of the installed `sessionorc` and `shiftlead` packages and of `scripts`."""
    roots = [Path(str(sessionorc.__file__)).parent, Path(str(shiftlead.__file__)).parent, scripts]
    return [p for root in roots for p in sorted(root.rglob("*")) if p.suffix in (".py", ".sh") and p.is_file()]


def _held_in_code(keys: set[str], files: Iterable[Path]) -> set[str]:
    """Which of `keys` (names as the pass compares them) the files hold as the pass would find them: one pass over
    the code's words, not a search a name."""
    lengths = sorted({k.count("-") + 1 for k in keys})
    found: set[str] = set()
    if not keys:
        return found
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace").casefold()
        except OSError as e:
            raise fr.Refused(f"the tools' code cannot be read: {path}: {e.strerror or e}") from None
        for run in set(_RUN.findall(text)):
            words = re.split(r"[-_. ]", run)
            for n in lengths:
                for i in range(len(words) - n + 1):
                    key = "-".join(words[i : i + n])
                    if key in keys:
                        found.add(key)
    return found


def without_tools_words(
    pairs: Sequence[tuple[str, str]], commands: Iterable[str], files: Iterable[Path]
) -> list[tuple[str, str]]:
    """The names pass's list less the tools' own words (§4.7 *The tools' own words come through the names pass*):
    a command's word whatever the name is of, and a session's, profile's or role's name the code holds."""
    words = {fr.name_key(w) for w in commands}
    kinds: dict[str, set[str]] = {}
    for name, kind in pairs:
        kinds.setdefault(fr.name_key(name), set()).add(kind)
    eligible = {
        key
        for key, got in kinds.items()
        if key not in words and got & _LET and (got <= _LET or (got <= _LET | {"path"} and "seat" in got))
    }
    drop = words | _held_in_code(eligible, files)
    return [(name, kind) for name, kind in pairs if fr.name_key(name) not in drop]


def gather_names(parser: argparse.ArgumentParser, *, checkout: str, ao: fr.AoRun = fr.run_ao) -> fr.Names:
    """`ao feedback report`'s names, gathered the same way, less the tools' own words. `Refused` where a name
    source, the pinned tree or the code cannot be read."""
    scripts = pinned_scripts(checkout)
    stems = {p.stem for p in scripts.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    pairs = fr.gather_pairs([], ao)
    return fr.Names.of(without_tools_words(pairs, stems | parser_words(parser), code_files(scripts)))


# ── a line ───────────────────────────────────────────────────────────────────────────────────


def fields(text: str) -> list[str] | None | bool:
    """A line's four fields; None where it has fewer than three `|` (*not in the form*); False for the bare
    form, which is nobody's line. `text` opens with `FRICTION:`."""
    parts = [p.strip() for p in text[len(friction.WORD) :].split("|", 3)]
    if parts[0].strip("`*' ") == "<tool>":
        return False
    if len(parts) < 4:
        return None
    if parts[3].endswith("`") and parts[3].count("`") % 2:
        parts[3] = parts[3][:-1].rstrip()  # the line was wrapped in backticks
    return parts


def _lead(words: list[str]) -> list[str]:
    while len(words) > 1 and words[0] in ("agent-cadence", "run"):
        words = words[1:]
    return words


def group_key(tool: str, command: str) -> str:
    """The command a line names, as words (§4.7 *The groups*); `""` where its first word is none."""
    t, c = (_lead([w for w in (x.strip("`'\"") for x in s.split()) if w]) for s in (tool, command))
    words = c if t and all(w in c for w in t) else _lead(t + c)
    key: list[str] = []
    for w in words[:4]:
        if not _WORD.match(w):
            break
        key.append(w)
    return " ".join(key)


# ── the run ──────────────────────────────────────────────────────────────────────────────────


def run(
    call: Callable[..., Any],
    *,
    since: datetime,
    until: datetime,
    zone: tzinfo,
    names: fr.Names,
    own: str | None,
    home: str,
) -> dict[str, Any]:
    """`{since, until, sessions, lines, other, cut, unread, groups}` (§4.7): every host's lines, the caller's own
    conversation left out, a line two conversations read the same counted once (the earlier), each field
    scrubbed and only then grouped."""
    reply = call("said", since=feedback.utc(since), until=feedback.utc(until), _timeout=feedback.WAIT)
    hosts = {str(reply.get("host")): reply} if "lines" in reply else reply
    unread: list[dict[str, Any]] = []
    got: list[dict[str, Any]] = []
    cut = 0
    for host, entry in hosts.items():
        at_home = host == home
        if "lines" not in entry:
            why = str(entry.get("error") or "no reading")
            unread.append({"host": host, "home": at_home, "adapter": None, "failed": True, "why": why})
            continue
        cut += int(entry.get("cut") or 0)
        got.extend(entry["lines"])
        unread.extend({"host": host, "home": at_home, **u} for u in entry.get("unread") or [])
    got.sort(key=lambda x: (instant(x.get("at")) or since, str(x.get("conversation"))))
    seen: set[str] = set()
    other = 0
    groups: dict[str, dict[str, Any]] = {}
    conversations: set[str] = set()
    total = 0
    for line in got:
        text = friction.opening(str(line.get("text") or ""))
        conversation = str(line.get("conversation") or "")
        if text is None or conversation == own:
            continue
        parts = fields(text)
        read = tuple(parts) if parts else text  # the fields, so a wrapped copy is the same line
        if read in seen:
            continue
        seen.add(read)
        if parts is False:
            continue
        if parts is None:
            other += 1
            continue
        row = {name: fr.scrub(value, names) for name, value in zip(FIELDS, parts, strict=True)}
        at = instant(line.get("at"))
        day = at.astimezone(zone).strftime("%Y-%m-%d") if at is not None else "?"
        key = group_key(row["tool"], row["command"])
        group = groups.setdefault(key, {"key": key, "conversations": set(), "lines": []})
        group["conversations"].add(conversation)
        group["lines"].append({"day": day, **row})
        conversations.add(conversation)
        total += 1
    ordered = sorted(groups.values(), key=lambda g: (g["key"] == "", -len(g["conversations"]), g["key"]))
    return {
        "since": feedback.utc(since),
        "until": feedback.utc(until),
        "sessions": len(conversations),
        "lines": total,
        "other": other,
        "cut": cut,
        "unread": unread,
        "groups": [{"key": g["key"], "sessions": len(g["conversations"]), "lines": g["lines"]} for g in ordered],
    }


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def prose(got: dict[str, Any]) -> list[str]:
    """The command's lines without `--json`."""
    out: list[str] = []
    for g in got["groups"]:
        out.append(f"{g['key'] or 'no command named'} — {_n(g['sessions'], 'session')}, {_n(len(g['lines']), 'line')}")
        out.extend(f"  {x['day']}  said: {x['said']}\n              needed: {x['needed']}" for x in g["lines"])
    if not got["groups"]:
        out.append("no line in the window")
    else:
        out.append(f"{_n(got['lines'], 'line')} from {_n(got['sessions'], 'session')}")
    if got["other"]:
        out.append(f"{_n(got['other'], 'line')} not in the form, not shown")
    if got["cut"]:
        out.append(f"{_n(got['cut'], 'line')} cut by the hosts")
    for u in got["unread"]:
        what = f" {u['adapter']}" if u.get("adapter") else ""
        mark = "failed" if u["failed"] else "not read"
        out.append(f"{mark}: {u['host']}{' (home)' if u['home'] else ''}{what}: {u['why']}")
    return out


def check(files: Sequence[str], *, checkout: str) -> tuple[int, list[str]]:
    """`--check`: `ao feedback report`'s publish check over each file: (0 or 1, its lines), or `Refused`."""
    code, lines = 0, []
    for name in files:
        if not os.path.isfile(name):
            raise fr.Refused(f"{name}: no such file")
        got, flagged = fr.publish_check(checkout, os.path.abspath(name))
        code = max(code, got)
        lines.extend(flagged)
    return code, lines
