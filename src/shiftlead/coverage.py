"""Coverage finds the changed lines no test runs (design §4.9c *Coverage finds the changed lines no test runs*,
TD-3040).

An audit's `coverage:` holds a list of tools, one per language, each `{name, paths, run, format, timeout}` (`timeout`
30m when absent), and for the whole list `goal: {changed, whole}`, `ignore:`, `unlisted: ignore | ask` and
`waive-max: <n>`; a tool may carry a `goal` of its own, which reads its own lines in place of the list's.

This module is pure: `problem` is the flow check's reading of the key; `assign` says which tool measures each file;
`cobertura` and `lcov` parse a report into its file names and per-line hits; `resolve` turns a report's names into the
repo's paths; `changed_lines` reads `git diff -U0`; `measured` computes the two figures and the uncovered changed lines
from the reports; and `end_problem` is the end's check that every uncovered changed line lies in a finding's line or
range or in a waiver, that the waivers stay under the cap, and that every goal below has its entry. The home's thread
that runs the tools is `stage_audit_measure`'s.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from shiftlead import audit_globs

KEYS = ("tools", "goal", "ignore", "unlisted", "waive-max")
TOOL_KEYS = ("name", "paths", "run", "format", "timeout", "goal")
FORMATS = ("cobertura", "lcov")
GOALS = ("changed", "whole")
UNLISTED = ("ignore", "ask")
TIMEOUT = 30 * 60  # a tool's `timeout` when absent, in seconds
LIST = "coverage"  # the `<where>` of the list's own goal in a `coverage goal` entry
REPORT_ENV = "SHIFTLEAD_COVERAGE_REPORT"
DURATION = re.compile(r"([1-9]\d*)\s*(s|m|h)")
WHERE = re.compile(r"(?P<path>[^\s:]+)(?::(?P<a>\d+)(?:-(?P<b>\d+))?)?")
WAIVER = re.compile(r"(?P<where>[^\s:]+:\d+(?:-\d+)?)\s+—\s+(?P<reason>.*\S)")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class Unanswered(Exception):
    """A tool cannot answer: the run ends `other` before any session starts, with this reason."""


@dataclass(frozen=True)
class Tool:
    name: str
    paths: tuple[str, ...]
    run: str
    format: str
    timeout: int = TIMEOUT
    goal: Mapping[str, float] | None = None


@dataclass(frozen=True)
class Config:
    tools: tuple[Tool, ...]
    goal: Mapping[str, float] = field(default_factory=dict)
    ignore: tuple[str, ...] = ()
    unlisted: str = "ask"
    waive_max: int = 0

    @property
    def timeout(self) -> int:
        """The sum of its tools' timeouts, in seconds: past it and ten minutes from the slot's take a running measure
        is stale."""
        return sum(t.timeout for t in self.tools)


def duration(raw: Any) -> int | None:
    """A `timeout`, `30m`, `2h` or `90s`, in seconds; None for one written otherwise."""
    m = DURATION.fullmatch(str(raw).strip()) if isinstance(raw, (str, int)) and not isinstance(raw, bool) else None
    if m is None:
        return None
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def _goal_problem(raw: Any) -> str | None:
    if not isinstance(raw, Mapping) or not raw or set(raw) - set(GOALS):
        return "`goal` is `{changed: <percent>, whole: <percent>}`, either or both"
    for k, v in raw.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
            return f"`goal`'s `{k}` is a percent from 0 to 100, not {v!r}"
    return None


def problem(raw: Any) -> str | None:  # noqa: C901 — TD-3725
    """Why an audit's `coverage:` is not as §4.9c writes it, or None."""
    if not isinstance(raw, Mapping):
        return "is `{tools: [...], goal, ignore, unlisted, waive-max}`"
    if extra := [k for k in raw if k not in KEYS]:
        return f"has no key `{extra[0]}`; it has {', '.join(KEYS)}"
    tools = raw.get("tools")
    if not isinstance(tools, list) or not tools:
        return "`tools:` is a list of tools, one per language"
    names: set[str] = set()
    for i, t in enumerate(tools, 1):
        if not isinstance(t, Mapping):
            return f"tool {i} is `{{name, paths, run, format, timeout}}`"
        if extra := [k for k in t if k not in TOOL_KEYS]:
            return f"tool {i} has no key `{extra[0]}`; a tool has {', '.join(TOOL_KEYS)}"
        name = t.get("name")
        if not isinstance(name, str) or not name.strip() or name.strip() == LIST:
            return f"tool {i} needs a `name` (not `{LIST}`, the list's own goal's)"
        if name in names:
            return f"two tools are named {name}"
        names.add(name)
        if why := audit_globs.problem(t.get("paths")):
            return f"{name}'s `paths` {why}"
        if not isinstance(t.get("run"), str) or not t["run"].strip():
            return f"{name} needs a `run`, the command that writes its report"
        if t.get("format") not in FORMATS:
            return f"{name}'s `format` is {' or '.join(FORMATS)}"
        if "timeout" in t and duration(t["timeout"]) is None:
            return f"{name}'s `timeout` is written like `30m`, `2h` or `90s`"
        if "goal" in t and (why := _goal_problem(t["goal"])):
            return f"{name}: {why}"
    if "goal" in raw and (why := _goal_problem(raw["goal"])):
        return why
    if "ignore" in raw and (why := audit_globs.problem(raw["ignore"])):
        return f"`ignore:` {why}"
    if "unlisted" in raw and raw["unlisted"] not in UNLISTED:
        return f"`unlisted:` is {' or '.join(UNLISTED)}"
    n = raw.get("waive-max", 0)
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        return f"`waive-max` is a whole number from 0, not {n!r}"
    return None


def config_of(audit: Mapping[str, Any] | None) -> Config | None:
    """An audit's `coverage:` read, or None where it has none or one the check refuses."""
    raw = (audit or {}).get("coverage")
    if raw is None or problem(raw) is not None:
        return None
    tools = tuple(
        Tool(
            name=str(t["name"]),
            paths=tuple(str(g) for g in t["paths"]),
            run=str(t["run"]),
            format=str(t["format"]),
            timeout=duration(t["timeout"]) or TIMEOUT if "timeout" in t else TIMEOUT,
            goal=dict(t["goal"]) if "goal" in t else None,
        )
        for t in raw["tools"]
    )
    return Config(
        tools=tools,
        goal=dict(raw.get("goal") or {}),
        ignore=tuple(str(g) for g in raw.get("ignore") or ()),
        unlisted=str(raw.get("unlisted") or "ask"),
        waive_max=int(raw.get("waive-max") or 0),
    )


@dataclass(frozen=True)
class Assigned:
    """Which tool measures each file at the base (`by_tool`), the files `ignore:` left out (`ignored`), the changed
    files no tool takes that `unlisted: ignore` left out (`unlisted`)."""

    by_tool: Mapping[str, tuple[str, ...]]
    ignored: int
    unlisted: int


def assign(cfg: Config, files: Iterable[str], changed: Iterable[str]) -> Assigned:
    """Each file at the base taken by the one tool whose `paths` match it, `ignore:` winning over every tool's.
    Raises `Unanswered` for a file two tools match, and for a changed file no tool and no `ignore:` takes while
    `unlisted` is `ask`."""
    by: dict[str, list[str]] = {t.name: [] for t in cfg.tools}
    ignored = 0
    changed = set(changed)
    unlisted = 0
    for f in sorted(files):
        if cfg.ignore and audit_globs.matches(f, cfg.ignore):
            ignored += 1
            continue
        took = [t.name for t in cfg.tools if audit_globs.matches(f, t.paths)]
        if len(took) > 1:
            raise Unanswered(f"{f} is matched by two tools' `paths`, {took[0]} and {took[1]}")
        if took:
            by[took[0]].append(f)
        elif f in changed:
            if cfg.unlisted == "ask":
                raise Unanswered(f"the changed file {f} matches no tool's `paths` and no `ignore:` glob")
            unlisted += 1
    return Assigned({k: tuple(v) for k, v in by.items()}, ignored, unlisted)


Lines = dict[int, int]  # a file's listed lines, each with its hits


def _add(into: dict[str, Lines], name: str, line: int, hits: int) -> None:
    got = into.setdefault(name, {})
    got[line] = max(got.get(line, 0), hits)


def cobertura(text: str) -> tuple[list[str], dict[str, Lines]]:
    """A Cobertura report's `<sources><source>` roots and each `<class filename>`'s `<line number hits>`. Raises
    `ValueError` where it does not parse."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"not XML ({e})") from None
    if root.tag != "coverage":
        raise ValueError("no `<coverage>` at its root")
    sources = [str(s.text or "").strip() for s in root.iter("source") if str(s.text or "").strip()]
    files: dict[str, Lines] = {}
    for cls in root.iter("class"):
        name = cls.get("filename")
        if not name:
            continue
        files.setdefault(name, {})
        for ln in cls.iter("line"):
            try:
                _add(files, name, int(ln.get("number") or ""), int(ln.get("hits") or "0"))
            except ValueError:
                raise ValueError(f"a `<line>` of {name} has no whole number and hits") from None
    return sources, files


def lcov(text: str) -> dict[str, Lines]:
    """An LCOV report's `SF` names, each with its `DA` lines' hits. Raises `ValueError` where it does not parse."""
    files: dict[str, Lines] = {}
    name: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            name = line[3:].strip()
            files.setdefault(name, {})
        elif line.startswith("DA:"):
            if name is None:
                raise ValueError("a `DA` line before any `SF`")
            parts = line[3:].split(",")
            try:
                _add(files, name, int(parts[0]), int(float(parts[1])))
            except (ValueError, IndexError):
                raise ValueError(f"`{line}` is no `DA:<line>,<hits>`") from None
        elif line == "end_of_record":
            name = None
    if not files and text.strip():
        raise ValueError("no `SF` line")
    return files


def _norm(path: str) -> str:
    return os.path.normpath(path)


def resolve(
    names: Mapping[str, Lines], tree: str, measured: Iterable[str], roots: Sequence[str] | None = None
) -> tuple[dict[str, Lines], list[str]]:
    """A report's file names as the repo's paths, and the names that resolve to none (in the report's order). A
    Cobertura name is joined to each of `roots` in turn (to `tree` where there are none); an LCOV `SF` (`roots` None)
    is read as written where absolute and from `tree` where relative. The first result that names a measured file
    under the tree, made relative to it, is the file's path."""
    tree = _norm(tree)
    known = set(measured)
    out: dict[str, Lines] = {}
    stray: list[str] = []
    for name, lines in names.items():
        if roots is None:
            tries = [name if os.path.isabs(name) else os.path.join(tree, name)]
        else:
            tries = [os.path.join(r if os.path.isabs(r) else os.path.join(tree, r), name) for r in roots or [tree]]
        path = None
        for t in tries:
            rel = os.path.relpath(_norm(t), tree)
            if not rel.startswith("..") and rel.replace(os.sep, "/") in known:
                path = rel.replace(os.sep, "/")
                break
        if path is None:
            stray.append(name)
            continue
        got = out.setdefault(path, {})
        for n, h in lines.items():
            got[n] = max(got.get(n, 0), h)
    return out, stray


def changed_lines(diff: str) -> dict[str, set[int]]:
    """The lines `git diff -U0 <read_from> <base>` adds or changes, by file and by their numbers at the base.

    A `+++ ` line is the file's header only between its `diff --git` line and its first hunk: within a hunk it is an
    added line whose text begins `++ `."""
    out: dict[str, set[int]] = {}
    path: str | None = None
    header = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            header, path = True, None
            continue
        if header and line.startswith("+++ "):
            target = line[4:].strip()
            path = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            continue
        if not (m := HUNK.match(line)):
            continue
        header = False
        if path is None:
            continue
        start, count = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
        if count:
            out.setdefault(path, set()).update(range(start, start + count))
    return out


def _pct(hit: int, listed: int) -> float | None:
    return None if listed == 0 else round(100.0 * hit / listed, 2)


@dataclass
class _Count:
    hit: int = 0
    listed: int = 0
    changed_hit: int = 0
    changed_listed: int = 0

    def figures(self) -> dict[str, float | None]:
        return {"changed": _pct(self.changed_hit, self.changed_listed), "whole": _pct(self.hit, self.listed)}


def measured(  # noqa: C901 — TD-3725
    cfg: Config, assigned: Assigned, reports: Mapping[str, Mapping[str, Lines]], changed: Mapping[str, set[int]]
) -> dict[str, Any]:
    """The result: the two figures for the list and each tool, the goals below, and the uncovered changed lines.

    `reports` is each tool's report as resolved, by path. A changed file its tool's report does not list counts each
    of its changed lines, in both figures, as listed and not hit, and is named in `unlisted_files`, whose lines only
    its bare path covers. A goal over no lines is met."""
    counts: dict[str, _Count] = {t.name: _Count() for t in cfg.tools}
    uncovered: dict[str, list[int]] = {}
    absent: list[str] = []
    for t in cfg.tools:
        report = reports.get(t.name) or {}
        c = counts[t.name]
        for path in assigned.by_tool.get(t.name, ()):
            lines = report.get(path)
            moved = changed.get(path) or set()
            if lines is None:
                if moved:
                    absent.append(path)
                    uncovered[path] = sorted(moved)
                    c.listed += len(moved)
                    c.changed_listed += len(moved)
                continue
            c.listed += len(lines)
            c.hit += sum(1 for h in lines.values() if h > 0)
            for n in sorted(moved):
                if n in lines:
                    c.changed_listed += 1
                    if lines[n] > 0:
                        c.changed_hit += 1
                    else:
                        uncovered.setdefault(path, []).append(n)
    whole = _Count()
    for t in cfg.tools:
        if t.goal is None:
            c = counts[t.name]
            whole.hit += c.hit
            whole.listed += c.listed
            whole.changed_hit += c.changed_hit
            whole.changed_listed += c.changed_listed
    below = []
    for where, goal, got in [
        (LIST, cfg.goal, whole.figures()),
        *((t.name, t.goal or {}, counts[t.name].figures()) for t in cfg.tools if t.goal is not None),
    ]:
        for k in GOALS:
            if k in goal and got[k] is not None and got[k] < float(goal[k]):
                below.append({"where": where, "figure": k, "got": got[k], "goal": float(goal[k])})
    total = _Count(
        sum(c.hit for c in counts.values()),
        sum(c.listed for c in counts.values()),
        sum(c.changed_hit for c in counts.values()),
        sum(c.changed_listed for c in counts.values()),
    )
    return {
        "figures": total.figures(),
        "tools": {t.name: counts[t.name].figures() for t in cfg.tools},
        "below": below,
        "uncovered": {p: v for p, v in sorted(uncovered.items())},
        "unlisted_files": sorted(absent),
        "ignored": assigned.ignored,
        "unlisted": assigned.unlisted,
    }


def where_of(text: str) -> tuple[str, int | None, int | None] | None:
    """A finding's `<where>`: `(path, first, last)`, the lines None for a bare path; None where it is none."""
    m = WHERE.fullmatch(text.strip())
    if m is None:
        return None
    if m.group("a") is None:
        return m.group("path"), None, None
    a = int(m.group("a"))
    b = int(m.group("b")) if m.group("b") else a
    return (m.group("path"), a, b) if b >= a else None


def waivers(text: str) -> tuple[list[tuple[str, int, int, str]], str | None]:
    """The waivers of a `--waive` file, one a line, `<path>:<n>[-<m>] — <reason>`, and why a line is none (None)."""
    out = []
    for raw in text.splitlines():
        line = raw.strip().removeprefix("- ").strip()
        if not line:
            continue
        m = WAIVER.fullmatch(line)
        got = where_of(m.group("where")) if m else None
        if m is None or got is None or got[1] is None:
            return out, f"`{line}` is no waiver, `<path>:<n>[-<m>] — <reason>`"
        out.append((got[0], int(got[1]), int(got[2] or got[1]), m.group("reason")))
    return out, None


def waived_listed(body: str) -> set[str] | None:
    """The `<where>`s a filing pull request's body lists under `Waived:`, each the first word of a line of the list
    that follows it (its `- ` or `* ` and backticks taken off; a waiver on the label's own line counts too), up to the
    first blank line after an item or a heading; None where the body has no `Waived:` label."""
    lines = body.splitlines()
    for i, raw in enumerate(lines):
        label = raw.strip().lstrip("#").strip().strip("*_").strip()
        if not label.startswith("Waived:"):
            continue
        out: set[str] = set()
        rest = label.removeprefix("Waived:").strip().strip("*_").strip()
        items = [rest] if rest else []
        for nxt in lines[i + 1 :]:
            t = nxt.strip()
            if t.startswith("#") or (not t and (items or out)):
                break
            if t:
                items.append(t)
        for item in items:
            word = (item.removeprefix("- ").removeprefix("* ").split() or [""])[0].strip("`")
            if where_of(word) is not None:
                out.add(word)
        return out
    return None


def end_problem(  # noqa: C901 — TD-3725
    result: Mapping[str, Any],
    wheres: Iterable[str],
    waived: Sequence[tuple[str, int, int, str]],
    waive_max: int,
    goal_wheres: Iterable[str],
) -> str | None:
    """Why the end is refused under `coverage:`, or None: every uncovered changed line lies in a finding's `<where>`
    (a line or a range; a bare path only for a file its tool's report did not list) or in a waiver; each waiver covers
    uncovered changed lines alone, has a reason, and the lines waived are at most `waive_max`; each goal below has a
    `coverage goal` line for its tool (`goal_wheres`)."""
    uncovered = {p: set(v) for p, v in (result.get("uncovered") or {}).items()}
    absent = set(result.get("unlisted_files") or ())
    count = 0
    for path, a, b, reason in waived:
        lines = set(range(a, b + 1))
        if not reason.strip():
            return f"the waiver of {path}:{a}-{b} gives no reason"
        if stray := sorted(lines - uncovered.get(path, set())):
            span = f"{path}:{a}{'-' + str(b) if b != a else ''}"
            return f"the waiver of {span} waives line {stray[0]}, which is no uncovered changed line"
        count += len(lines)
    if count > waive_max:
        return f"{count} lines waived, past `waive-max` of {waive_max}: file the rest as findings"
    covered: dict[str, set[int]] = {}
    for w in wheres:
        got = where_of(w)
        if got is None:
            continue
        path, a, b = got
        if a is None:
            if path in absent:
                covered.setdefault(path, set()).update(uncovered.get(path, set()))
            continue
        covered.setdefault(path, set()).update(range(a, int(b or a) + 1))
    for path, a, b, _ in waived:
        covered.setdefault(path, set()).update(range(a, b + 1))
    for path in sorted(uncovered):
        if left := sorted(uncovered[path] - covered.get(path, set())):
            return (
                f"{path}:{left[0]} is an uncovered changed line in no finding's line or range and no waiver"
                f"{f' ({len(left)} such in the file)' if len(left) > 1 else ''}: file it, or waive it with a reason"
            )
    goals = set(goal_wheres)
    for b in result.get("below") or []:
        if b["where"] not in goals:
            return (
                f"the {b['figure']} figure of `{b['where']}` is {b['got']}%, below its goal of {b['goal']}%, and no "
                f"`coverage goal` entry, named or open, has a line for `{b['where']}`"
            )
    return None


def summary(result: Mapping[str, Any]) -> str:
    """The figures in words, for the session's brief and the record."""
    f = result.get("figures") or {}

    def pct(v: Any) -> str:
        return "no lines" if v is None else f"{v}%"

    lines = sum(len(v) for v in (result.get("uncovered") or {}).values())
    return (
        f"changed lines covered {pct(f.get('changed'))}, whole {pct(f.get('whole'))}; {lines} uncovered changed "
        f"line{'' if lines == 1 else 's'} in {len(result.get('uncovered') or {})} file"
        f"{'' if len(result.get('uncovered') or {}) == 1 else 's'}"
        + (
            f"; goals below: {', '.join(b['where'] + ' ' + b['figure'] for b in result['below'])}"
            if result.get("below")
            else ""
        )
    )
