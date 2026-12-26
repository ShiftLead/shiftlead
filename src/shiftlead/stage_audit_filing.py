"""An audit's filing pull request under `batch:`, checked at its end (design §4.9c *Findings that share a cause share an
entry*, TD-3038).

Under `batch: {by: cause, max: <n>}` an audit's `findings-filed` names its one filing pull request (`--filing <n>`),
and the home refuses the end, naming the entry and the fact, unless: the pull request is open and no fork's; it adds the
file of every entry the end names and of no other; each entry, read at its head, has a one-line `**Cause:**` in one of
the four forms (`cause_problem`) and a `**Findings:**` of one to `n` lines, each `- <where> — <what> (Cause: <cause>)`
citing that cause (a `coverage goal` or `coverage waivers` entry's lines bounded by *Coverage*'s rules, never by `n`);
and the entries that share a cause are as few as the cap allows, every one but the last holding `n` findings. The home
checks a cause's form and its words, never that its findings truly share it.

Under `list: <n>` (§4.9c *An audit looks for work that earns too little*, TD-3645) the pull request adds **one**
entry, the list, and `list_refusal` checks that entry instead: its decision gate, Ask, Answers, a `Lifts:` naming
every label and its numbered findings.

`refusal` is the check on what was read; `Filing` the pull request as the forge gives it. The readers are the caller's
(`stage_end._call`), so the check runs on facts a test writes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from sessionorc import entryid
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from shiftlead import flow3

COVERAGE = ("coverage goal", "coverage waivers")  # *Coverage*'s own causes (TD-3040), bounded by its rules, not `max`
RULE = "§4.9c *Findings that share a cause share an entry*"
LIST_RULE = "§4.9c *An audit looks for work that earns too little*"
NUMBERED = re.compile(r"- (?P<n>\d+)\. .+")
PR_CAUSE = re.compile(r"#([1-9]\d*)")
# `- <where> — <what> (Cause: <cause>)`, `<where>` a path, `<path>:<n>` or `<path>:<n>-<m>`
FINDING = re.compile(r"- (?P<where>\S+?(?::\d+(?:-\d+)?)?) — (?P<what>.+?) \(Cause: (?P<cause>.+)\)")
WHERE = re.compile(r"[^\s:]+(?::\d+(?:-\d+)?)?")
MERGED_SUBJECT = re.compile(r"\(#([1-9]\d*)\)\s*$")  # a squash's subject ends `(#<n>)`


@dataclass(frozen=True)
class Filing:
    """The filing pull request as the forge gives it: its state (`OPEN`, `MERGED`, `CLOSED`), its head, whether it is
    a fork's, and the ids of the ledger entries whose files it adds (files not there at its base)."""

    number: int
    state: str
    head: str
    fork: bool
    added: tuple[str, ...]
    theirs: str | None = None  # why it is not the org's own (`stage_end.not_ours`, TD-3150)


def _flat(text: str) -> str:
    return " ".join(text.split())


def section(text: str, name: str) -> list[str] | None:
    """The lines of an entry's `**<name>:**` section, its first the text after the header (`ledger.py edit` writes a
    list's first item there), up to a blank line or the next bold header; None where the entry has none."""
    lines = text.splitlines()
    head = f"**{name}:**"
    for i, line in enumerate(lines):
        if not line.startswith(head):
            continue
        out = [line[len(head) :].strip()] if line[len(head) :].strip() else []
        for more in lines[i + 1 :]:
            if not more.strip() or more.startswith("**"):
                break
            out.append(more.rstrip())
        return out
    return None


def merged_in(subjects: Sequence[str]) -> set[int]:
    """The pull requests a run's range merged, from its first-parent commits' subjects (`... (#<n>)`)."""
    return {int(m.group(1)) for s in subjects if (m := MERGED_SUBJECT.search(s))}


def cause_problem(
    cause: str, file_at: Callable[[str], str | None], merged: Callable[[], Collection[int] | None]
) -> str | None:
    """Why `cause` is in none of the four forms, or None: a path at the filing pull request's head followed by at least
    one word, the words found in that file (line breaks read as spaces); `#<n>`, a pull request merged in the run's
    range; `coverage goal`; `coverage waivers`."""
    if cause in COVERAGE:
        return None
    if m := PR_CAUSE.fullmatch(cause):
        got = merged()
        if got is None:
            return f"`{cause}` names a pull request, and the run's range could not be read: try again"
        return None if int(m.group(1)) in got else f"`{cause}` was not merged in the run's range"
    path, _, words = cause.partition(" ")
    if not words.strip():
        return (
            f"`{cause}` is a bare path: a cause is a path followed by the words in it that the findings share, "
            "`#<n>`, `coverage goal` or `coverage waivers`"
        )
    text = file_at(path)
    if text is None:
        return f"`{path}` is no file at the filing pull request's head"
    if _flat(words) not in _flat(text):
        return f"the words `{words.strip()}` are not in `{path}` at the filing pull request's head"
    return None


def _pr_problem(named: Sequence[str], pr: Filing | None, number: int, key: str) -> str | None:
    """Why the filing pull request `number` (`pr` as read, None: not read) is none for an audit under `key:`, or None:
    open, the org's own, and adding the file of every entry named and of no other."""
    if pr is None:
        return f"#{number} is no pull request the forge reads"
    if pr.fork:
        return f"#{number} is a fork's: the filing pull request is the run's own"
    if pr.theirs:
        return pr.theirs
    if pr.state == "MERGED":
        return (
            f"#{number} is merged already: under `{key}:` the end comes before the merge, and the home merges it "
            f"({RULE if key == 'batch' else LIST_RULE}); this run can end only `other`, and the next files none of "
            "its entries again"
        )
    if pr.state != "OPEN":
        return f"#{number} is not open: the filing pull request stays open until the home merges it after the end"
    if missing := [t for t in named if t not in pr.added]:
        return f"{', '.join(missing)}: #{number} does not add {'its' if len(missing) == 1 else 'their'} file"
    if extra := [t for t in pr.added if t not in named]:
        return f"#{number} adds {', '.join(extra)}, which the end does not name: name each entry it files"
    return None


def refusal(
    named: Sequence[str],
    pr: Filing | None,
    number: int,
    cap: int,
    entry_at: Callable[[str], str | None],
    file_at: Callable[[str], str | None],
    merged: Callable[[], Collection[int] | None],
) -> str | None:
    """Why the end that names `named` and the filing pull request `number` (`pr` as read, None: not read) is refused
    under a cap of `cap`, or None. `entry_at(tid)` and `file_at(path)` read a file at the pull request's head (None:
    absent); `merged()` the pull requests merged in the run's range (None: not read)."""
    if why := _pr_problem(named, pr, number, "batch"):
        return why
    causes: dict[str, list[tuple[str, int]]] = {}
    for tid in named:
        text = entry_at(tid)
        if text is None:
            return f"{tid}: its file could not be read at #{number}'s head"
        got = _entry_problem(tid, text, cap, file_at, merged)
        if isinstance(got, str):
            return got
        causes.setdefault(got[0], []).append((tid, got[1]))
    for cause, held in causes.items():
        if len(held) < 2:
            continue
        ids = ", ".join(t for t, _ in held)
        if cause in COVERAGE:
            return f"{ids} share the cause `{cause}`: one entry holds it"
        if len(short := [t for t, n in held if n < cap]) > 1:
            return (
                f"{ids} share the cause `{cause}`, and {', '.join(short)} each hold fewer than {cap} findings: entries "
                f"of one cause are as few as the cap allows, every one but the last holding {cap}"
            )
    return None


def list_refusal(
    named: Sequence[str], pr: Filing | None, number: int, cap: int, entry_at: Callable[[str], str | None]
) -> str | None:
    """Why the end of a `list: <cap>` audit is refused, or None: its filing pull request adds the one entry named and
    no other, and that entry, at its head, is blocked by `decision (<person>)`, has an Ask and Answers, a `Lifts:`
    naming every label of its Answers, and `**Findings:**` of one to `cap` lines numbered from 1."""
    if len(named) != 1:
        return f"under `list:` the list is one entry: name it alone, not {len(named)} ({', '.join(named) or 'none'})"
    if why := _pr_problem(named, pr, number, "list"):
        return why
    tid = named[0]
    text = entry_at(tid)
    if text is None:
        return f"{tid}: its file could not be read at #{number}'s head"
    return _list_entry_problem(tid, text, cap)


def _list_entry_problem(tid: str, text: str, cap: int) -> str | None:
    found = lb.entries(text)
    if len(found) != 1:
        return f"{tid}: its file is not one entry"
    if not lb.parse_gates(found[0]["blocked_raw"])["decisions"]:
        return f"{tid} is not blocked by `decision (<person>)`: the list is the person's to answer"
    if not ledger_mod.ask_of(text):
        return f"{tid} has no `**Ask:**`"
    answers = section(text, "Answers")
    if not answers:
        return f"{tid} has no `**Answers:**`"
    written = section(text, "Lifts")
    if not written:
        return f"{tid} has no `**Lifts:**`: every answer lifts, so it names each label"
    offered = lb.parse_answers_value(" ".join(answers))
    lifts = lb.parse_answers_value(" ".join(written))
    labels = [lb.split_answer(a)[0] for a in offered]
    # compared as ledgerboard compares a press with `Lifts:`, a form by its written form
    if left := [x for x in labels if not lb._lifting(x, lifts, offered)]:
        names = ", ".join(f"`{x}`" for x in left)
        return f"{tid}: its `**Lifts:**` leaves out {names}: an answer that did not lift would leave the list open"
    try:
        lb.entry_answers(text)  # one line each, no label twice: as the gate sweep can offer them
    except lb.Refused as e:
        return f"{tid}: its Answers and Lifts are refused: {e}"
    lines = section(text, "Findings")
    if not lines:
        return f"{tid} has no `**Findings:**` (write it with `ledger.py edit --section Findings`)"
    for i, line in enumerate(lines, 1):
        m = NUMBERED.fullmatch(line.strip())
        if m is None or int(m.group("n")) != i:
            return (
                f"{tid}: `{line.strip()}` is not finding {i}: `- {i}. <what it is and what it saves>`, in order from 1"
            )
    if len(lines) > cap:
        return f"{tid} holds {len(lines)} findings, past the list's {cap}"
    return None


def _entry_problem(
    tid: str,
    text: str,
    cap: int,
    file_at: Callable[[str], str | None],
    merged: Callable[[], Collection[int] | None],
) -> str | tuple[str, int]:
    """Why the entry's two sections are refused, or `(its cause, its findings' count)`."""
    said = section(text, "Cause")
    if not said:
        return f"{tid} has no `**Cause:**` (write it with `ledger.py edit --section Cause`)"
    if len(said) > 1:
        return f"{tid}: its `**Cause:**` is one line"
    cause = _flat(said[0])
    if why := cause_problem(cause, file_at, merged):
        return f"{tid}: {why}"
    lines = section(text, "Findings")
    if not lines:
        return f"{tid} has no `**Findings:**` (write it with `ledger.py edit --section Findings`)"
    for line in lines:
        m = FINDING.fullmatch(line.strip())
        if m is None or not WHERE.fullmatch(m.group("where")):
            return f"{tid}: `{line.strip()}` is no finding's line, `- <where> — <what> (Cause: <cause>)`"
        if _flat(m.group("cause")) != cause:
            return (
                f"{tid}: `{line.strip()}` cites `{_flat(m.group('cause'))}`, not the entry's cause `{cause}`: findings "
                "with different causes are never batched, even in one file"
            )
    if cause not in COVERAGE and len(lines) > cap:
        return f"{tid} holds {len(lines)} findings, past the cap of {cap}: file the rest of its cause in another entry"
    return cause, len(lines)


def added_entries(files: Sequence[str], ledger: str, at_base: Callable[[str], bool]) -> tuple[str, ...]:
    """The ids of the entries whose files `files` (a pull request's) adds under `ledger`, a file `at_base` says is not
    at its base; the archive's are no new entry's."""
    out = []
    for f in files:
        folder, _, name = f.rpartition("/")
        if folder == ledger.rstrip("/") and (m := re.fullmatch(entryid.FILE_FROM_1, name)) and not at_base(f):
            out.append(m.group(1))
    return tuple(dict.fromkeys(out))


def cap_of(doc: Mapping[str, object] | None, key: str) -> int | None:
    """The `batch:` cap of the audit `key` of a flow `doc`, or None where it has none."""
    for a in (doc or {}).get("audits") or []:  # type: ignore[union-attr]
        if isinstance(a, Mapping) and flow3.key_of(a.get("name")) == key:
            return flow3.batch_of(a)
    return None
