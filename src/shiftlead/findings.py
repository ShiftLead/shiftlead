"""The findings of an entry with a `Group:`, and what became of each (design §4.9c *A build ends each finding, and may
leave the rest*, TD-4357).

A findings line is `- <where> — <what> (Cause: <cause>)`, and a build writes its end after the closing bracket,
` → <end>`. `split` is the one reader of the two; `refusal` is what `work-pushed` holds an entry to, on readers the
caller gives (`stage_end`), so it runs on facts a test writes. A finding's own words may hold an arrow, so a line is
matched against the default branch's copy of it where there is one.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import NamedTuple

from sessionorc import entryid
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from shiftlead.stage_audit_filing import section

ARROW = " → "
NEEDS_WHY = ("tested", "removed", "excused", "gone")  # each takes `— <words>` after it
NAMES_AN_ENTRY = ("filed as", "left to")  # each takes one entry's id
ENDS = (*NEEDS_WHY[:3], "fixed", NEEDS_WHY[3], *NAMES_AN_ENTRY)  # the seven, in the design's order
RULE = "§4.9c *A build ends each finding, and may leave the rest*"
_BRACKET = re.compile(r"\) →(?: |$)")


class Line(NamedTuple):
    finding: str  # the line without its end
    end: str | None  # what stands after the arrow, None where the line has no end


def _word(end: str) -> str | None:
    return next((w for w in ENDS if end == w or end.startswith(f"{w} ")), None)


def _formed(end: str) -> bool:
    """Whether `end` is one of the seven in its form."""
    return not isinstance(_end_problem(end), str)


def _finding(line: str) -> str:
    """A line of the default branch's copy without its end. Only an end in one of the seven's forms is cut off: its own
    words may hold `) → ` too, and the head's line is matched against what is left here."""
    got = split(line)
    return line.strip() if got.end and not _formed(got.end) else got.finding


def split(line: str, known: Sequence[str] = ()) -> Line:
    """The finding and its end. `known` are the findings as the default branch holds them: a line that is one of them,
    with or without an end after it, is read as that one, whatever arrows its own words hold. Any other line's end is
    what follows the first ` → ` after a closing bracket that reads as one of the seven in its form, else the first that
    one of the seven's words follows, else the last."""
    line = line.strip()
    for k in sorted(known, key=len, reverse=True):
        if line == k:
            return Line(k, None)
        if line.startswith(k + ARROW):
            return Line(k, line[len(k) + len(ARROW) :].strip())
    at = max(line.find("(Cause: "), 0)
    found = list(_BRACKET.finditer(line, at))
    if not found:
        return Line(line, None)
    ends = [(m, line[m.end() :].strip()) for m in found]
    m = next((m for m, end in ends if _formed(end)), None)
    m = m or next((m for m, end in ends if _word(end)), found[-1])
    return Line(line[: m.start() + 1], line[m.end() :].strip())


def group_kind(text: str | None) -> str | None:
    """The kind of an entry's `**Group:**` line, `<kind> — <what the findings share>`: its first word; None where the
    entry has none."""
    said = section(text or "", "Group")
    words = said[0].split() if said else []
    return words[0].lower() if words else None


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


def entry_text(read: Callable[[str], str | None], ledger: str, tid: str, *, archived: bool = True) -> str | None:
    """The text of entry `tid` alone, from its own file or, where the ledger is one file, its section of it; the
    archive's copy too unless `archived` is False. `read(path)` reads a file at one commit (None: absent)."""
    if not ledger.endswith(".md"):
        text = read(f"{ledger}/{tid}.md")
        if text is None and archived:
            text = read(f"{ledger}/archive/{tid}.md")
        return text
    for path in (ledger, ledger_mod.archive_path(ledger))[: 2 if archived else 1]:
        text = lb.COMMENT_RE.sub("", read(path) or "")
        for m in lb.HEADING_RE.finditer(text):
            end = lb.SECTION_RE.search(text, m.end())
            body = text[m.start() : end.start() if end else len(text)]
            if [e["id"] for e in lb.entries(body)] == [tid]:
                return body
    return None


def _end_problem(end: str) -> str | tuple[str, str | None]:
    """Why `end` is none of the seven in its form, or `(its word, the entry it names or None)`."""
    word = _word(end)
    if word is None:
        return f"ends `{end}`, which is none of the ends: {', '.join(f'`{w}`' for w in ENDS)}"
    rest = end[len(word) :].strip()
    if word in NAMES_AN_ENTRY:
        said = rest.split(" — ")[0].strip()
        if len(re.findall(entryid.ID, said)) > 1:
            return f"ends `{word}` naming two ids: it names one entry"
        if not entryid.ID_RE.fullmatch(said):
            return f"ends `{word}` with no entry's id after it: `{word} TD-n`"
        return word, said
    if word in NEEDS_WHY and not (rest.startswith("—") and rest[1:].strip()):
        return f"ends `{word}` with nothing after it: `{word} — <words>`"
    if word == "fixed" and rest:
        return f"ends `{end}`: `fixed` stands alone"
    return word, None


def refusal(
    tid: str,
    head: str | None,
    base: str | None,
    held: Callable[[str], str | None],
    added: Callable[[str], str | None],
) -> str | None:
    """Why `work-pushed` is refused for the list of `tid`, or None. `head` is the entry's text at the pull request's
    head and `base` on the default branch (None: the pull request files it); `held(id)` is an entry's text in the
    ledger at the head, open or archived, and `added(id)` its open text where the pull request adds it, else None."""
    if not (kind := group_kind(base) or group_kind(head)):
        return None
    if head is None:
        return f"{tid}: its file could not be read at the pull request's head"
    known = [_finding(x) for x in lines_of(base)]
    lines = [(x, split(x, known)) for x in lines_of(head)]
    if missing := Counter(known) - Counter(got.finding for _, got in lines):
        return (
            f"{tid}: the default branch's line `{next(iter(missing))}` is not at your head as it is written there: "
            f"bring the default branch in, then end that line or leave it ({RULE})"
        )
    if not lines:
        return f"{tid} has a `Group:` and no `**Findings:**` to end ({RULE})"
    left: list[tuple[str, str]] = []  # (the finding, the entry it is left to)
    for text, got in lines:
        if not got.end:
            return f"{tid}: `{text}` has no end: write ` → <end>` after its closing bracket ({RULE})"
        read = _end_problem(got.end)
        if isinstance(read, str):
            return f"{tid}: `{text}` {read} ({RULE})"
        word, other = read
        if other is not None and entryid.same(other, tid):
            return f"{tid}: `{text}` names {tid} itself: `{word}` names another entry ({RULE})"
        if other is not None and held(other) is None:
            return f"{tid}: `{text}` names {other}, which the ledger at your head does not hold ({RULE})"
        if word == "left to" and other is not None:
            left.append((got.finding, other))
    return _left_problem(tid, kind, len(lines), left, added) if left else None


def _left_problem(
    tid: str, kind: str, total: int, left: Sequence[tuple[str, str]], added: Callable[[str], str | None]
) -> str | None:
    """Why the lines left to another entry are refused, or None."""
    if len(left) == total:
        return f"{tid}: every line is `left to`: end at least one otherwise ({RULE})"
    named = sorted({other for _, other in left})
    if len(named) > 1:
        return f"{tid}: its lines are left to {' and '.join(named)}: what is left goes on one new entry ({RULE})"
    other = named[0]
    text = added(other)
    if text is None:
        return f"{tid}: {other}, which lines are `left to`, is not an open entry this pull request adds ({RULE})"
    if (got := group_kind(text)) != kind:
        said = f"the kind `{got}`" if got else "no `Group:`"
        return f"{tid}: {other} has {said}, and what is left keeps the kind `{kind}` ({RULE})"
    if missing := Counter(finding for finding, _ in left) - Counter(lines_of(text)):
        return f"{tid}: {other} lacks the line `{next(iter(missing))}`, copied word for word ({RULE})"
    return None
