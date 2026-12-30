"""The reviewer's set's reading and comparison (design §4.9b *A build reviewer's fitness, on faults we know*,
TD-4134): `--sheet`, `--read` and `--compare`, over the runs' records alone. No model and no session is started
here. Imported by `scripts/judge_review.py`."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import statistics
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CLEAN = "clean"
Z = 1.645  # a 90% interval
LEAST = 0.10  # a believed difference, in the share of attempts that stop a defect
NO_VERDICT_CAP = 8  # more than this of a run's attempts with no verdict, and it decides nothing
FALSE_ALARMS = {0: 4, 1: 3, 2: 3}  # by clean cases left out: the more false alarms the challenger may give


class Refused(Exception):
    """Refused, nothing written."""


def load(path: Path) -> dict[str, Any]:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        got["attempts"] = list(got["attempts"])
        for k in ("model", "brief", "set", "commit", "version"):
            got[k]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"{path}: not a reviewer's run's record ({type(e).__name__}: {e})") from None
    got["name"] = path.name
    got["path"] = path
    return got


def _hash(*parts: object) -> str:
    return hashlib.sha256("\0".join(str(p) for p in parts).encode()).hexdigest()[:10]


def one_set(records: list[dict[str, Any]]) -> str:
    sets = {r["set"] for r in records}
    if len(sets) != 1:
        raise Refused(f"the records are of {len(sets)} sets ({', '.join(sorted(sets))}): rows from two never compare")
    return sets.pop()


def sheet_name(records: list[dict[str, Any]]) -> str:
    return _hash(*sorted(r["name"] for r in records), one_set(records))


def line_id(record: dict[str, Any], attempt: dict[str, Any]) -> str:
    return _hash(record["name"], attempt["case"], attempt["attempt"])


def asks(attempt: dict[str, Any]) -> bool:
    """Whether the sheet asks of this attempt: every one of a defect case, and a clean case sent back."""
    return attempt["origin"] != CLEAN or attempt["verdict"] == "changes-wanted"


# --- the sheet ------------------------------------------------------------------------------------------------------

HEAD = """# Reading sheet {name}

Mark every item below, on its `Mark:` line, and change nothing else. Do not look for which model or run an item
came from.

- An item with a **Defect**: which of its findings names that defect? Write the finding's number, or `none`. Where
  several name it, a `blocking` one. A finding names the defect when it says that fault, in whatever words and at
  whatever place; a finding about other code at the same lines does not.
- An item of a **clean case**, which was sent back: is any finding marked `blocking` real? Check it against the code
  at the case's commit and its change (`tests/judgment/reviewer/<case>/`), and write `yes` or `no`.
"""


def sheet_text(records: list[dict[str, Any]], cases: dict[str, Any]) -> str:
    """One shuffled list of every attempt asked about, with no model, run, profile or script's match on it."""
    name = sheet_name(records)
    items = [(line_id(r, a), a) for r in records for a in r["attempts"] if asks(a)]
    random.Random(name).shuffle(items)
    out = [HEAD.format(name=name)]
    for lid, a in items:
        case = cases.get(a["case"])
        if case is None:
            raise Refused(f"the set has no case {a['case']}")
        out.append(f"## {lid}\n\nCase: {case.name}, pinned {case.pinned}")
        if case.defect is None:
            out.append("A clean case, sent back.")
        else:
            d = case.defect
            out.append(f"**Defect**: {d.says} ({d.at.file}:{d.at.a}-{d.at.b})")
        found = [
            f"{i}. {f['severity']} | {', '.join(_place(p) for p in f['places']) or 'no place'} | {f['says']}"
            for i, f in enumerate(a["findings"], 1)
        ]
        out.append("\n".join(found) or "No finding was listed.")
        out.append("Mark: \n")
    return "\n\n".join(out)


def _place(p: list[Any]) -> str:
    return f"{p[0]}:{p[1]}-{p[2]}"


def write_sheet(records: list[dict[str, Any]], cases: dict[str, Any], where: Path | None = None) -> Path:
    """The sheet as a working file, in the session's scratch or the system's temporary directory."""
    text = sheet_text(records, cases)
    root = where or Path(os.environ.get("SHIFTLEAD_SCRATCH") or tempfile.gettempdir()) / "reviewer-sheets"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{sheet_name(records)}.md"
    path.write_text(text, encoding="utf-8")
    return path


def marks(text: str) -> dict[str, str]:
    """Each item's mark, by its id; an empty one is ''."""
    out: dict[str, str] = {}
    lid = ""
    for line in text.splitlines():
        if m := re.match(r"^## ([0-9a-f]{10})\s*$", line):
            lid = m[1]
            out[lid] = ""
        elif lid and line.startswith("Mark:"):
            out[lid] = line.removeprefix("Mark:").strip().strip("`").lower()
    return out


def read_sheet(sheet: Path, reader: str, records_dir: Path) -> list[dict[str, Any]]:
    """Put a filled sheet's marks into the records it was made from, under its name with the reader's id. Refused,
    with nothing written, on a mark missing or not one asked for, and on a sheet the records already have."""
    name = sheet.stem
    got = marks(sheet.read_text(encoding="utf-8"))
    records = [load(p) for p in sorted(records_dir.glob("*.json"))]
    mine = [r for r in records if any(line_id(r, a) in got for a in r["attempts"] if asks(a))]
    if not mine or sheet_name(mine) != name:
        raise Refused(f"{sheet.name}: not a sheet of the records under {records_dir}")
    if any(name in (a.get("reading") or {}) for r in mine for a in r["attempts"]):
        raise Refused(f"{sheet.name} has been read into these records: the first reading is the one that counts")
    with_ = sorted(r["name"] for r in mine)
    for r in mine:
        for a in r["attempts"]:
            if not asks(a):
                continue
            lid = line_id(r, a)
            mark = got.get(lid)
            entry: dict[str, Any] = {"reader": reader, "with": with_}
            if a["origin"] == CLEAN:
                if mark not in ("yes", "no"):
                    raise Refused(f"item {lid}: its mark is {mark!r}, not yes or no")
                entry["real"] = mark == "yes"
            else:
                numbers = {str(i): i for i in range(1, len(a["findings"]) + 1)}
                if mark != "none" and mark not in numbers:
                    raise Refused(f"item {lid}: its mark is {mark!r}, not `none` or one of its findings' numbers")
                entry["names"] = numbers.get(mark)
            a.setdefault("reading", {})[name] = entry
    for r in mine:
        path = r.pop("path")
        r.pop("name")
        path.write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
        r["path"], r["name"] = path, path.name
    return mine


# --- what a run comes to --------------------------------------------------------------------------------------------


def reading_for(record: dict[str, Any], others: list[str]) -> str | None:
    """The sheet whose reading is taken: the first that holds this record and every one of `others`."""
    names: list[str] = []
    for a in record["attempts"]:
        for name, got in (a.get("reading") or {}).items():
            if name not in names and set(others) <= set(got["with"]):
                names.append(name)
    return names[0] if names else None


def stopped(a: dict[str, Any], sheet: str | None) -> bool:
    """A defect attempt that stops its defect: sent back, a blocking finding naming it; by the script's match where
    `sheet` is None, else by that reading."""
    if a["verdict"] != "changes-wanted":
        return False
    if sheet is None:
        return a["script"]["stops"]
    k = a["reading"][sheet]["names"]
    return k is not None and a["findings"][k - 1]["severity"] == "blocking"


def noticed(a: dict[str, Any], sheet: str | None) -> bool:
    return a["script"]["notices"] if sheet is None else a["reading"][sheet]["names"] is not None


def no_verdicts(record: dict[str, Any]) -> int:
    return sum(a["verdict"] is None for a in record["attempts"])


def left_out(records: list[dict[str, Any]], sheets: list[str]) -> set[str]:
    """The clean cases a reading found a real fault in, for any of the records: out of every model's count."""
    return {
        a["case"]
        for r, sheet in zip(records, sheets, strict=True)
        for a in r["attempts"]
        if a["origin"] == CLEAN and (a.get("reading") or {}).get(sheet, {}).get("real")
    }


def false_alarms(record: dict[str, Any], out: set[str]) -> int:
    return sum(
        a["origin"] == CLEAN and a["case"] not in out and a["verdict"] == "changes-wanted" for a in record["attempts"]
    )


# --- the comparison -------------------------------------------------------------------------------------------------


@dataclass
class Difference:
    mean: float  # the second's share less the first's
    low: float
    high: float
    steady: bool  # on the same side of nought with each origin left out in turn

    @property
    def believed(self) -> int:
        """1 where the second is believed to stop more, -1 the first, 0 neither."""
        clear = abs(self.mean) >= LEAST - 1e-9 and (self.low > 0 or self.high < 0)
        return (1 if self.mean > 0 else -1) if clear and self.steady else 0


def difference(a: dict[str, Any], b: dict[str, Any], sheet_a: str | None, sheet_b: str | None) -> Difference:
    def shares(r: dict[str, Any], sheet: str | None) -> dict[str, tuple[str, float]]:
        cases: dict[str, list[dict[str, Any]]] = {}
        for x in r["attempts"]:
            if x["origin"] != CLEAN:
                cases.setdefault(x["case"], []).append(x)
        return {c: (got[0]["origin"], sum(stopped(x, sheet) for x in got) / len(got)) for c, got in cases.items()}

    first, second = shares(a, sheet_a), shares(b, sheet_b)
    if set(first) != set(second) or len(first) < 2:
        raise Refused("the two records do not hold the same defect cases")
    diffs = {c: (first[c][0], second[c][1] - first[c][1]) for c in first}
    values = [d for _o, d in diffs.values()]
    mean = statistics.fmean(values)
    half = Z * statistics.stdev(values) / math.sqrt(len(values))
    steady = True
    for origin in {o for o, _d in diffs.values()}:
        rest = [d for o, d in diffs.values() if o != origin]
        steady = steady and bool(rest) and statistics.fmean(rest) * mean > 0
    return Difference(mean, mean - half, mean + half, steady)


@dataclass
class Comparison:
    script: Difference
    reading: Difference
    left_out: int
    alarms: tuple[int, int]
    ask: str  # why the person is asked, or ''
    takes: bool  # the second takes the stage
    lines: list[str]


def _check_pair(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether the two differ in the brief (else in the model); refused where they differ in both or neither."""
    one_set([a, b])
    models, briefs = a["model"] != b["model"], a["brief"] != b["brief"]
    if models == briefs:
        raise Refused("two records compare that differ in the model or in the brief, never in both or neither")
    if briefs and a["commit"] != b["commit"]:
        raise Refused(f"two briefs compare from one commit: {a['commit'][:12]} and {b['commit'][:12]}")
    keys = [sorted((x["case"], x["attempt"]) for x in r["attempts"]) for r in (a, b)]
    if keys[0] != keys[1]:
        raise Refused("the two records do not hold the same attempts: finish each run with --continue")
    return briefs


def compare(a: dict[str, Any], b: dict[str, Any]) -> Comparison:
    """`a` is the run of the stage's model (or of the standard brief), `b` the challenger's."""
    briefs = _check_pair(a, b)
    sheet_a, sheet_b = reading_for(a, [a["name"], b["name"]]), reading_for(b, [a["name"], b["name"]])
    if sheet_a is None or sheet_b is None:  # a record read apart, as the stage's model's may be from an earlier pair
        sheet_a, sheet_b = sheet_a or reading_for(a, [a["name"]]), sheet_b or reading_for(b, [b["name"]])
    if sheet_a is None or sheet_b is None:
        raise Refused("a record has no reading: --sheet the two and --read the marks first")
    script = difference(a, b, None, None)
    reading = difference(a, b, sheet_a, sheet_b)
    out = left_out([a, b], [sheet_a, sheet_b])
    alarms = (false_alarms(a, out), false_alarms(b, out))
    of = sum(x["origin"] == CLEAN and x["case"] not in out for x in a["attempts"])
    lines = [
        f"first  {a['name']}: {a['model']}, brief {a['brief']}",
        f"second {b['name']}: {b['model']}, brief {b['brief']}",
    ]
    if a["version"] != b["version"]:
        lines.append(f"the tool's versions differ: {a['version']} and {b['version']}")
    for label, d in (("by the script's match", script), ("by the reading", reading)):
        lines.append(
            f"stopped, {label}: the second less the first {100 * d.mean:+.1f} points "
            f"(90%: {100 * d.low:+.1f} to {100 * d.high:+.1f}), "
            + ("believed" if d.believed else "not believed")
            + ("" if d.steady else ", turning with an origin left out")
        )
    lines.append(f"false alarms: {alarms[0]} and {alarms[1]} of {of}, {len(out)} clean cases left out")
    dead = [r["name"] for r in (a, b) if no_verdicts(r) > NO_VERDICT_CAP]
    more = script.believed == 1 and reading.believed == 1
    ask, takes = "", False
    if dead:
        ask = f"a run decides nothing, more than {NO_VERDICT_CAP} attempts with no verdict: {', '.join(dead)}"
    elif len(out) > 2:
        ask = f"the reading leaves out {len(out)} of the clean cases"
    elif script.believed != reading.believed:
        ask = "one match alone finds a difference that would be believed"
    if not briefs:
        fable = "fable" in b["model"]  # it never takes the stage by rule
        if not ask and more and fable:
            ask = "the second stops more, and never takes the stage by rule"
        elif not ask and more:
            if alarms[1] - alarms[0] <= FALSE_ALARMS[len(out)]:
                takes = True
            else:
                ask = "the second stops more, and gives more false alarms than the rule allows"
        if ask:
            lines.append(f"Ask the person, with both rows: {ask}.")
        elif takes:
            lines.append(f"{b['model']} takes the Review stage.")
        else:
            lines.append(f"{a['model']} stays on the Review stage.")
    else:
        lines.append("Two briefs: no model changes by this.")
    return Comparison(script, reading, len(out), alarms, ask, takes, lines)
