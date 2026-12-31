"""An audit's filing pull request under `batch:`, checked at its end (design §4.9c *Findings worked together share an
entry*, TD-4407).

Under `batch: {findings: <n>, files: <m>}` an audit's `findings-filed` names its one filing pull request
(`--filing <n>`), and the home refuses the end, naming the entry and the fact, unless: the pull request is open and no
fork's; it adds the file of every entry the end names and of no other; each entry, read at its head, has a one-line
`**Group:**` of one of the four kinds (`KINDS`) and a `**Findings:**` of one to `n` lines in at most `m` different
files, each `- <where> — <what> (Cause: <cause>)` with its own cause in one of the two forms (`cause_problem`), one
line alone where the kind is `behaviour` or the entry `design-first`; and no two entries would fit in one. It may
also name an open entry
whose list the pull request lengthens (*A later run adds to an open entry in place of filing another*, TD-4408;
`stage_audit_add`): one that can still be added to, its old lines word for word and in order, its kind unchanged,
checked as a new one for its new lines' causes; a list lengthened and not named is refused. An entry
with `**Cause:** coverage goal` or `coverage waivers` is no group: its lines cite that cause, *Coverage*'s rules bound
them, and one entry holds each. The home checks a form and its words, never that the findings truly belong together.

Under `list: <n>` (§4.9c *An audit looks for work that earns too little*, TD-3645) the pull request adds **one**
entry, the list, and `list_refusal` checks that entry instead: its decision gate, Ask, Answers, a `Lifts:` naming
every label and its numbered findings.

`refusal` is the check on what was read; `Filing` the pull request as the forge gives it. The readers are the caller's
(`stage_end._call`), so the check runs on facts a test writes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations

from sessionorc import entryid
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from shiftlead import flow3

COVERAGE = ("coverage goal", "coverage waivers")  # *Coverage*'s own causes (TD-3040), not bounded by `batch:`
KINDS = ("tests", "documents", "code", "behaviour")  # what an entry's fix changes: closed
ALONE = "behaviour"  # the kind whose entry holds one finding
GROUP = re.compile(r"(?P<kind>\S+) — \S.*")
LINES_NO = re.compile(r":\d+(?:-\d+)?$")  # a `<where>`'s line or range, after its path
RULE = "§4.9c *Findings worked together share an entry*"
ADDS = "§4.9c *A later run adds to an open entry in place of filing another*"
NEW_FORM = (
    "a `**Group:**` line, `<kind> — <what the findings share>` (" + ", ".join(f"`{k}`" for k in KINDS) + "), and "
    "`**Findings:**`, one `- <where> — <what> (Cause: <cause>)` a finding, each with its own cause"
)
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
    # `{tid: (the default branch's findings lines, the head's)}` of each open entry whose list it changes (TD-4408)
    lists: Mapping[str, tuple[Sequence[str], Sequence[str]]] = field(default_factory=dict)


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


def lines_of(text: str | None) -> list[str]:
    """Every line of the entry's `**Findings:**` list: its section up to the next bold header or `## ` heading. A blank
    line does not end it, since `ledger.py edit` keeps one between items; a `---` rule is no line."""
    lines = iter((text or "").splitlines())
    head = "**Findings:**"
    first = next((x[len(head) :] for x in lines if x.startswith(head)), "")
    out = [first.strip()]
    for line in lines:
        if line.startswith(("**", "## ")):
            break
        out.append(line.strip())
    return [x for x in out if x and x.strip("-")]


def kept(was: Sequence[str], now: Sequence[str]) -> bool:
    """Whether the old lines `was` stand word for word and in order at the head of `now`."""
    return list(now[: len(was)]) == list(was)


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
        return f"`{cause}` is a bare path: a cause is a path followed by at least one word that is in it, or `#<n>`"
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
    if missing := [t for t in named if t not in pr.added and t not in pr.lists]:
        return f"{', '.join(missing)}: #{number} does not add {'its' if len(missing) == 1 else 'their'} file"
    if extra := [t for t in pr.added if t not in named]:
        return f"#{number} adds {', '.join(extra)}, which the end does not name: name each entry it files"
    return None


@dataclass(frozen=True)
class _Read:
    """A filed entry as its check read it: `kind` its `**Group:**`'s, or a coverage cause; `apart` whether nothing
    is ever added to it (`behaviour`, `design-first` or with a blocker)."""

    tid: str
    kind: str
    lines: int
    files: frozenset[str]
    apart: bool = False
    stood: bool = False  # open on the default branch before the run: two such are never refused together


def refusal(  # noqa: C901 — TD-3724
    named: Sequence[str],
    pr: Filing | None,
    number: int,
    cap: flow3.Batch,
    entry_at: Callable[[str], str | None],
    file_at: Callable[[str], str | None],
    merged: Callable[[], Collection[int] | None],
    mine: Collection[str] | None = None,
    closed: Callable[[str], str | None] = lambda _tid: None,
    standing: Callable[[], Sequence[tuple[str, str]]] = lambda: (),
    kinds_of: Callable[[str], str | None] = lambda _tid: None,
) -> str | None:
    """Why the end that names `named` and the filing pull request `number` (`pr` as read, None: not read) is refused
    under the limit `cap`, or None. `entry_at(tid)` and `file_at(path)` read a file at the pull request's head (None:
    absent); `merged()` the pull requests merged in the run's range (None: not read). `mine` are the named ids handed
    out in the run (None: all of them), `closed(tid)` why the open entry `tid` can no longer be added to, and
    `standing()` the `(id, text)` of each open entry that can be, read on the default branch; `kinds_of(tid)` the
    `Group:` kind it has there, which stands (None: the pull request files it)."""
    lists = pr.lists if pr is not None else {}
    mine = named if mine is None else mine
    if stray := [t for t in named if t not in mine and t not in lists]:
        return (
            f"{', '.join(stray)} {'was' if len(stray) == 1 else 'were'} not filed in this run and #{number} adds no "
            "finding to " + ("it" if len(stray) == 1 else "them") + ": name the entries you filed, with ids `ao td "
            "reserve` gave you since the run started, and those you added findings to"
        )
    if why := _pr_problem(named, pr, number, "batch"):
        return why
    if unnamed := [t for t in lists if t not in named]:
        return (
            f"#{number} changes the findings of {', '.join(unnamed)}, which the end does not name: name each entry "
            f"you add to, or give it back its lines ({ADDS})"
        )
    read: list[_Read] = []
    for tid in named:
        text = entry_at(tid)
        if text is None:
            return f"{tid}: its file could not be read at #{number}'s head"
        old = 0
        if tid in lists:
            if why := _added_to_problem(tid, lists[tid], closed(tid)):
                return why
            old = len(lists[tid][0])
        got = _entry_problem(tid, text, cap, file_at, merged, old)
        if isinstance(got, str):
            return got
        if (was := kinds_of(tid)) and was != got.kind:
            return f"{tid}: its `**Group:**` kind stands: it was `{was}`, not `{got.kind}` ({ADDS})"
        read.append(replace(got, stood=tid in lists))
    if any(not r.stood for r in read):
        read += [r for tid, text in standing() if tid not in named and (r := _standing(tid, text)) is not None]
    return _together_problem(read, cap)


def _added_to_problem(tid: str, lists: tuple[Sequence[str], Sequence[str]], closed: str | None) -> str | None:
    """Why the open entry `tid`, whose findings went from the first list to the second, is refused, or None."""
    was, now = lists
    if closed:
        return f"{closed}: file its new lines in a new entry and give it back its own ({ADDS})"
    if not kept(was, now) or len(now) <= len(was):
        return (
            f"{tid}: its old lines stand word for word and in order, with your new ones after them: none is changed "
            f"or taken out ({ADDS})"
        )
    return None


def _standing(tid: str, text: str) -> _Read | None:
    """An open entry that can be added to, as the refusal of two that would fit in one reads it: no cause is checked.
    None where it has no kind of the four or no finding's line."""
    group = section(text, "Group")
    kind = group[0].split()[0] if group and group[0].split() else ""
    found = [m for line in lines_of(text) if (m := FINDING.fullmatch(line.strip()))]
    if kind not in KINDS or not found:
        return None
    files = frozenset(LINES_NO.sub("", m.group("where")) for m in found)
    return _Read(tid, kind, len(found), files, kind == ALONE, stood=True)


def _together_problem(read: Sequence[_Read], cap: flow3.Batch) -> str | None:
    """Why the entries, each in form, are refused together, or None: two of one coverage cause, or two that would fit
    in one."""
    for a, b in combinations(read, 2):
        if a.kind != b.kind or (a.stood and b.stood):
            continue
        if a.kind in COVERAGE:
            return f"{a.tid}, {b.tid} share the cause `{a.kind}`: one entry holds it"
        together, files = a.lines + b.lines, a.files | b.files
        if a.apart or b.apart or not a.files & b.files or together > cap.findings or len(files) > cap.files:
            continue
        old = a if a.stood else b if b.stood else None
        cure = "file them as one"
        if old is not None:
            cure = f"add your lines to {old.tid}, which is open and can be added to, and name it"
        return (
            f"{a.tid} and {b.tid} would fit in one entry: both `{a.kind}`, with `{sorted(a.files & b.files)[0]}` in "
            f"common, and together {together} findings in {len(files)} files, inside {cap.findings} in {cap.files}: "
            f"{cure} ({RULE})"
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


def _list_entry_problem(tid: str, text: str, cap: int) -> str | None:  # noqa: C901 — TD-3724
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


def _entry_problem(  # noqa: C901 — TD-3724
    tid: str,
    text: str,
    cap: flow3.Batch,
    file_at: Callable[[str], str | None],
    merged: Callable[[], Collection[int] | None],
    old: int = 0,
) -> str | _Read:
    """Why the entry is refused, or what was read of it. The causes of its first `old` lines, which stood before the
    run, are not checked again."""
    said = section(text, "Cause")
    cause = _flat(said[0]) if said else ""
    if cause in COVERAGE:
        return _coverage_problem(tid, text, cause, len(said or []))
    group = section(text, "Group")
    if not group:
        return f"{tid} has no `**Group:**`: an entry is {NEW_FORM}, written with `ledger.py edit` ({RULE})"
    m = GROUP.fullmatch(group[0].strip()) if len(group) == 1 else None
    if m is None:
        return f"{tid}: its `**Group:**` is one line, `<kind> — <what the findings share>` ({RULE})"
    kind = m.group("kind")
    if kind not in KINDS:
        return f"{tid}: its `**Group:**` has the kind `{kind}`, not one of {', '.join(f'`{k}`' for k in KINDS)}"
    lines = lines_of(text)
    if not lines:
        return f"{tid} has no `**Findings:**` (write it with `ledger.py edit --section Findings`)"
    files = set()
    for i, line in enumerate(lines):
        got = _finding_line(tid, line)
        if isinstance(got, str):
            return got
        where, own = got
        if i < old:
            files.add(LINES_NO.sub("", where))
            continue
        if own in COVERAGE:
            return f"{tid}: `{line}`: `{own}` is a `**Cause:**` entry's, never a finding's in a group ({RULE})"
        if why := cause_problem(own, file_at, merged):
            return f"{tid}: {why}"
        files.add(LINES_NO.sub("", where))
    if len(lines) > cap.findings:
        return f"{tid} holds {len(lines)} findings, past the limit of {cap.findings}: file the rest in another entry"
    if len(files) > cap.files:
        return f"{tid} names {len(files)} files, past the limit of {cap.files}: file the rest in another entry"
    found = lb.entries(text)
    fields = found[0]["fields"] if found else {}
    design = fields.get("kind", "").strip().lower() == "design-first"
    if len(lines) > 1 and (kind == ALONE or design):
        what = f"is `{ALONE}`" if kind == ALONE else "is `design-first`"
        return f"{tid} {what} and holds {len(lines)} findings: such an entry holds one ({RULE})"
    blocked = fields.get("blocked by", "").strip() not in ("", "—", "-")
    return _Read(tid, kind, len(lines), frozenset(files), kind == ALONE or design or blocked)


def _finding_line(tid: str, line: str) -> str | tuple[str, str]:
    """Why `line` is no finding's line, or `(its <where>, its cause)`."""
    m = FINDING.fullmatch(line.strip())
    if m is None or not WHERE.fullmatch(m.group("where")):
        return f"{tid}: `{line.strip()}` is no finding's line, `- <where> — <what> (Cause: <cause>)`"
    return m.group("where"), _flat(m.group("cause"))


def _coverage_problem(tid: str, text: str, cause: str, said: int) -> str | _Read:
    """A `coverage goal` or `coverage waivers` entry's check: its `**Cause:**` one line, and every finding's line
    citing it. *Coverage*'s rules bound how many."""
    if said > 1:
        return f"{tid}: its `**Cause:**` is one line"
    lines = lines_of(text)
    if not lines:
        return f"{tid} has no `**Findings:**` (write it with `ledger.py edit --section Findings`)"
    for line in lines:
        got = _finding_line(tid, line)
        if isinstance(got, str):
            return got
        if got[1] != cause:
            return f"{tid}: `{line}` cites `{got[1]}`, not the entry's cause `{cause}`"
    return _Read(tid, cause, len(lines), frozenset())


def added_entries(files: Sequence[str], ledger: str, at_base: Callable[[str], bool]) -> tuple[str, ...]:
    """The ids of the entries whose files `files` (a pull request's) adds under `ledger`, a file `at_base` says is not
    at its base; the archive's are no new entry's."""
    out = []
    for f in files:
        folder, _, name = f.rpartition("/")
        if folder == ledger.rstrip("/") and (m := re.fullmatch(entryid.FILE_FROM_1, name)) and not at_base(f):
            out.append(m.group(1))
    return tuple(dict.fromkeys(out))


def cap_of(doc: Mapping[str, object] | None, key: str) -> flow3.Batch | None:
    """The `batch:` limit of the audit `key` of a flow `doc`, or None where it has none."""
    for a in (doc or {}).get("audits") or []:  # type: ignore[union-attr]
        if isinstance(a, Mapping) and flow3.key_of(a.get("name")) == key:
            return flow3.batch_of(a)
    return None
