"""The question the session that ends a stage writes for the person (design §4.9c *The stage's question*, TD-3413).

Pure: no forge, no git, no record written. `Choice` is what an end that goes to the person leaves to choose, which the
refusal of an end with no question tells the session (`refusal`) and the question it sends is held to (`read`). `read`
lists every problem at once, so one rewrite cures them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from sessionorc import board, ledgerboard
from sessionorc.mail import ANSWER_CAP, ANSWER_LINE_CAP, CONSEQUENCE_SEP, PERSON_ACTORS
from shiftlead import flow3
from shiftlead.stagerecord import WAIT, closing_words, round_name, round_rows, stage_words, with_closing

QUESTION_CAP = 16 * 1024  # bytes of the file
ANSWERS_MIN, ANSWERS_MAX = 2, 4
ABOUT_WORDS = 60
LINE_WORDS = 30
OPENING = 160  # characters of a round's reason the refusal gives
CARRY, ARCHIVE, NOT_YET, MERGE = "carry-on", "archive", "not-yet", "merge"
NOT_YET_LABEL = "not yet"
TEMPLATE_ASKS = ("what next", "which stage next", "ended as")
TEMPLATE_OPENS = re.compile(r"(?:carry on|back to)\b", re.IGNORECASE)
TEMPLATE_LABEL = "try the merge again"

SHAPE = """\
ask: <the decision in one plain sentence of at most 25 words, ending in a question mark>
answers:            # two to four, each a real choice
  - label: <the choice in a few words>
    leads: <what it leads to, and who acts: a session..., you..., nobody...>
    move: <one of the moves below>
recommend: <an answer's number, counted from 1, or none>
because: <one sentence: why that answer, or why none>
context:
  about: <what the work is for, at most 60 words, no code>
  rounds:           # one line for each round below, in order, at most 30 words each; leave it out where there is none
    - <what that round blocked on>
  open: <what is still unsettled, at most 60 words>"""


@dataclass(frozen=True)
class Choice:
    """What an end that goes to the person leaves to choose. `rounds` are `(<stage>, <day>; the reason)`, the end being
    made among them, `flow` the answers the flow writes for the outcome, each line to its move, and `pr` the record's
    pull request where it is not read as merged or closed."""

    why: str
    stages: tuple[str, ...]
    stopped: str | None = None  # the stage the stopped move goes to, at a limit or the cap
    required: tuple[str, ...] = ()
    rounds: tuple[tuple[str, str], ...] = ()
    flow: Mapping[str, Any] = field(default_factory=dict)
    pr: int | None = None
    aside: frozenset[str] = frozenset()  # the stages a move to which sets the pull request aside
    waits: int = 0  # a `build-waits` the count of the entry's waits stopped (§4.9c *A build whose entry has to wait*)

    def closes(self, move: str) -> bool:
        """Whether an answer making `move` closes the open pull request."""
        if not self.pr:
            return False
        return move == ARCHIVE or move in self.aside or (move == CARRY and self.stopped in self.aside)

    @property
    def moves(self) -> tuple[str, ...]:
        return (*((CARRY,) if self.stopped else ()), *self.stages, ARCHIVE, NOT_YET)


@dataclass(frozen=True)
class Question:
    """A question that passed: its sentence, its answers as written to the entry, each to the move it makes, and the
    parts of its context (`stagerecord.PART_KEYS`, the links, the full text and `by` left to the caller)."""

    ask: str
    answers: dict[str, Any]
    parts: dict[str, Any]


def choice(
    record: Mapping[str, Any],
    doc: Mapping[str, Any],
    key: str,
    outcome: str,
    where: Mapping[str, Any],
    blocked: Mapping[str, Any] | None,
    flow: Mapping[str, Any],
    aside: frozenset[str] = frozenset(),
) -> Choice:
    """The choice the end `outcome` of the stage `key` leaves, `record`'s history holding that end's own row. `flow` is
    the flow's own answers for it, offered nowhere at a limit or the cap."""
    name, said = stage_words(key), outcome.replace("-", " ")
    keys = [flow3.key_of(st.get("name")) for st in doc.get("stages") or [] if isinstance(st, Mapping)]
    required = [CARRY] if blocked else []
    if outcome == "not-needed":
        required += [ARCHIVE, *((key,) if key in keys and key not in (CARRY, ARCHIVE, NOT_YET, MERGE) else ())]
    if blocked and blocked.get("waits"):
        why = f"the entry has waited {blocked['waits']} times already"
    elif blocked and blocked.get("cap"):
        why = f"it has made {doc.get('max-moves', flow3.MAX_MOVES)} moves between stages, the most its flow allows"
    elif blocked:
        did = "sent it back" if outcome in ("changes-wanted", "design-needs-changing") else f"ended it as {said}"
        why = f"{name} has {did} {where.get('limit')} times, its limit"
    elif flow:
        why = f"the flow sends {said} from {name} to them"
    else:
        why = f"{name} ended as {said}, which its flow leaves to them"
    pr = record.get("pr")
    stages = tuple(k for k in keys if k not in (CARRY, ARCHIVE, NOT_YET, MERGE))
    return Choice(
        why=why,
        stages=stages,
        stopped=str(blocked["to"]) if blocked else None,
        required=tuple(dict.fromkeys(required)),
        rounds=tuple((round_name(r), " ".join(str(r.get("reason") or "").split())) for r in round_rows(record)),
        flow={} if blocked else dict(flow),
        pr=int(pr) if pr else None,
        aside=aside,
        waits=int(blocked.get("waits") or 0) if blocked else 0,
    )


def _moves_told(c: Choice) -> list[str]:
    out = []
    closes = f", and its open pull request #{c.pr} is closed too, which the home adds to the answer" if c.pr else ""
    if c.waits:
        goes = "is merged by the home" if c.stopped == "merge" else f"goes on to its review, the stage {c.stopped}"
        out.append(f"- `{CARRY}`: the wait {goes}, and the next wait is asked about too")
    elif c.stopped:
        out.append(
            f"- `{CARRY}`: the move that was stopped, to the stage {c.stopped}, its count started again"
            f"{closes if c.closes(CARRY) else ''}"
        )
    out += [f"- `{k}`: the entry goes to that stage{closes if c.closes(k) else ''}" for k in c.stages]
    out.append(f"- `{ARCHIVE}`: the work is dropped: the home archives the entry{closes}")
    out.append(
        f"- `{NOT_YET}`: nobody works on it and they are asked again in 30 days; its label is *Not yet*. The home adds "
        "it where none of your answers makes this move, so give it only to recommend it or to say it in your own words"
    )
    return out


def _rounds_told(c: Choice) -> list[str]:
    if not c.rounds:
        return ["There is no round to account for: leave `rounds` out."]
    out = ["The rounds to account for, one line each, in this order:"]
    for i, (name, reason) in enumerate(c.rounds, 1):
        opening = reason if len(reason) <= OPENING else reason[:OPENING].rstrip() + "…"
        out.append(f"{i}. {name}: {opening}" if opening else f"{i}. {name}")
    return out


def _told(c: Choice) -> list[str]:
    lines = ["The file is YAML, at most 16 KB:", "", SHAPE, "", "The moves an answer may make:", *_moves_told(c)]
    if c.required:
        lines.append("At least one answer makes each of: " + ", ".join(f"`{m}`" for m in c.required) + ".")
    if c.flow:
        lines.append(
            "The flow's own answers, each added after yours where none of yours goes to its stage: "
            + "; ".join(str(a) for a in c.flow)
            + "."
        )
    return [*lines, "", *_rounds_told(c)]


def refusal(c: Choice) -> str:
    """Why an end that goes to the person is not taken without its question, and all the session needs to write one."""
    return "\n".join(
        [
            f"this end goes to the person: {c.why}. Write the question they will read, for someone who has read "
            "nothing of the work, and run the same command again with `--question <file>`. Nothing was written.",
            *_told(c),
        ]
    )


def refused(problems: list[str], c: Choice) -> str:
    """The refusal of a question that does not pass: every problem, then what it is held to."""
    listed = "\n".join(f"- {p}" for p in problems)
    return f"the question is not taken, and nothing was written. Cure each of these:\n{listed}\n\n" + "\n".join(
        _told(c)
    )


def _norm(label: str) -> str:
    """A label as two are compared: its spaces collapsed, any case, a closing full stop apart, as ledgerboard compares
    the waiting-only ones (`waiting_only`)."""
    return " ".join(label.split()).rstrip(".").casefold()


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _label_problems(i: int, label: str, move: str) -> list[str]:
    out = []
    if TEMPLATE_OPENS.match(label) or _norm(label) == TEMPLATE_LABEL:
        out.append(f"answer {i}'s label, {label!r}, is the home's own wording: name the choice itself")
    if ledgerboard.is_form(label):
        out.append(f"answer {i}'s label is a form, which the home adds itself (*Something else*): give a whole choice")
    if CONSEQUENCE_SEP in f" {label} " or label.casefold().endswith(board.DEFAULT_MARK.strip()):
        out.append(f"answer {i}'s label holds a dash set apart or *(default)*: put what it leads to in `leads`")
    if len(label) > ANSWER_CAP:
        out.append(f"answer {i}'s label has {len(label)} characters, past {ANSWER_CAP}")
    if move == NOT_YET and _norm(label) != NOT_YET_LABEL:
        out.append(f"answer {i} makes `{NOT_YET}`, whose label is *Not yet*, not {label!r}")
    elif move != NOT_YET and ledgerboard.waiting_only(label):
        out.append(f"answer {i}'s label, {label!r}, only waits, so it goes with no move but `{NOT_YET}`, as *Not yet*")
    return out


def _move_of(word: str, c: Choice) -> Any:
    if word == CARRY:
        return {"blocked": True}
    if word == ARCHIVE:
        return {"archive": True}
    return dict(WAIT) if word == NOT_YET else word


def _plain(name: str, text: str, most: int) -> list[str]:
    """A part of the context, or `because`: present, short and free of code (§4.10 rule 4, which refuses here)."""
    if not text:
        return [f"`{name}` is missing"]
    out = []
    if (n := len(text.split())) > most:
        out.append(f"`{name}` has {n} words, past {most}")
    code = ledgerboard.code_tokens(text) + (["§"] if "§" in text else [])
    if code:
        out.append(f"`{name}` holds code ({', '.join(code)}): say it in plain words, the full text is kept beside it")
    return out


def _file(text: str) -> tuple[dict[str, Any], str | None]:
    if len(text.encode("utf-8", errors="replace")) > QUESTION_CAP:
        return {}, "the file is past 16 KB"
    try:  # every scalar as written, so a label of `Yes` or `No` is words
        doc = yaml.load(text, Loader=yaml.BaseLoader)  # noqa: S506 — builds strings, lists and mappings alone
    except RecursionError:
        return {}, "the file is nested too deeply to read"
    except (yaml.YAMLError, ValueError) as e:
        said = " ".join(str(e).split())[:200]
        return {}, f"the file is not YAML ({said}): put a text that holds a colon and a space in quotes"
    return (doc, None) if isinstance(doc, dict) else ({}, "the file is not a mapping of the question's parts")


def read(text: str, c: Choice) -> tuple[Question | None, list[str]]:  # noqa: C901 — TD-3724
    """The question in the file's `text`, held to the check, or None and every problem it has."""
    doc, unread = _file(text)
    if unread:
        return None, [unread]
    ask, because = _text(doc.get("ask")), _text(doc.get("because"))
    context = doc.get("context") if isinstance(doc.get("context"), dict) else {}
    raw = doc.get("answers") if isinstance(doc.get("answers"), list) else []
    bad: list[str] = []

    rows: list[tuple[str, str, str]] = []
    for a in raw:
        row = a if isinstance(a, dict) else {}
        rows.append((_text(row.get("label")), _text(row.get("leads")), flow3.key_of(_text(row.get("move")))))
    if not ANSWERS_MIN <= len(rows) <= ANSWERS_MAX:
        bad.append(f"`answers` holds {len(rows)}: give {ANSWERS_MIN} to {ANSWERS_MAX}")

    word = _text(doc.get("recommend")).casefold()
    pick: int | None = None
    if not word:
        bad.append("`recommend` is missing: an answer's number, or none")
    elif word != "none":
        if word.isascii() and word.isdigit() and len(word) < 4 and 1 <= int(word) <= len(rows):
            pick = int(word) - 1
        else:
            bad.append(f"`recommend` is {word[:40]!r}: an answer's number, 1 to {len(rows)}, or none")

    lines: list[str] = []
    answers: dict[str, Any] = {}
    made: list[str] = []
    for i, (label, leads, move) in enumerate(rows, 1):
        bad += [f"answer {i} has no `{n}`" for n, v in (("label", label), ("leads", leads), ("move", move)) if not v]
        if label:
            bad += _label_problems(i, label, move)
        if "|" in label or "|" in leads:
            bad.append(f"answer {i} holds a `|`, which parts one answer from the next: use other words")
        if move and move not in c.moves:
            bad.append(f"answer {i}'s move, `{move[:40]}`, is not open here: {', '.join(c.moves)}")
        added = closing_words(leads) if c.closes(move) else leads
        line = f"{label}{CONSEQUENCE_SEP}{added}"
        size = len(line) + (len(board.DEFAULT_MARK) if i - 1 == pick else 0)
        if size > ANSWER_LINE_CAP:
            ours = size - len(f"{label}{CONSEQUENCE_SEP}{leads}")
            tail = f", {ours} of them the home's own words" if ours else ""
            bad.append(f"answer {i} has {size} characters, label and what it leads to, past {ANSWER_LINE_CAP}{tail}")
        lines.append(line)
        made.append(move)
        answers[line] = _move_of(move, c)
    bad += [f"no answer makes `{m}`, which must be offered here" for m in c.required if m not in made]

    flow = {a: to for a, to in c.flow.items() if to not in made}
    labels = [label for label, _, _ in rows if label] + [a.split(CONSEQUENCE_SEP, 1)[0] for a in flow]
    seen: set[str] = set()
    for label in labels:
        if _norm(label) in seen:
            whose = " (the flow's own answers are among them)" if flow else ""
            bad.append(f"two answers have the label {label!r}{whose}: each needs its own")
        seen.add(_norm(label))

    if not ask:
        bad.append("`ask` is missing")
    problems = ledgerboard.person_text_problems(ask or None, lines, None, question=True, actors=PERSON_ACTORS)
    bad += [p.line for p in problems if p.refuse]
    if found := [t for t in TEMPLATE_ASKS if t in ask.casefold()]:
        bad.append(f"`ask` is a template ({', '.join(found)}): state the decision in the problem's own terms")

    about, still = _text(context.get("about")), _text(context.get("open"))
    bad += _plain("about", about, ABOUT_WORDS) + _plain("open", still, ABOUT_WORDS)
    bad += _plain("because", because, LINE_WORDS)
    got = context.get("rounds")
    rounds = [_text(r) for r in got] if isinstance(got, list) else [_text(got)] if _text(got) else []
    if len(rounds) != len(c.rounds):
        bad.append(f"`rounds` has {len(rounds)} lines and there are {len(c.rounds)} rounds: one line each, in order")
    for i, said in enumerate(rounds, 1):
        bad += _plain(f"rounds {i}", said, LINE_WORDS)
    if bad:
        return None, bad

    answers.update(with_closing(flow, c.pr, aside=c.aside))
    parts = {
        "about": about,
        "rounds": [f"{name}: {said}" for (name, _), said in zip(c.rounds, rounds, strict=True)],
        "open": still,
        "recommend": rows[pick][0] if pick is not None else None,
        "because": because,
    }
    if why := board.question_refused(ask, list(answers), parts, pick):
        return None, [f"the ledger and the board cannot hold it: {why}"]
    return Question(ask, answers, parts), []


# -- the explanation (§4.9i *The session*, TD-4167) -----------------------------------------------------------

ABOUT_MOST, MATTERS_MOST, WEIGH_LINES, WEIGH_MOST, BECAUSE_MOST, WAIT_MOST = 45, 50, 2, 25, 40, 30
NOT_CLEAR = "not clear"


def refused_explanation(problems: list[str]) -> str:
    """The refusal of an explanation that does not pass: every problem at once."""
    listed = "\n".join(f"- {p}" for p in problems)
    return f"the explanation is not taken, and nothing was written. Cure each of these:\n{listed}"


def read_explanation(text: str, answers: list[str]) -> tuple[dict[str, Any] | None, list[str]]:
    """The explanation in the file's `text`, `answers` the question's offered lines, or None and every problem it has.
    `recommend` is the recommended answer's label, or None."""
    doc, unread = _file(text)
    if unread:
        return None, [unread]
    about, matters = _text(doc.get("about")), _text(doc.get("matters"))
    because, wait = _text(doc.get("because")), _text(doc.get("wait"))
    got = doc.get("weigh")
    weigh = [_text(x) for x in got] if isinstance(got, list) else [_text(got)] if _text(got) else []
    bad = _plain("about", about, ABOUT_MOST) + _plain("matters", matters, MATTERS_MOST)
    bad += _plain("because", because, BECAUSE_MOST) + _plain("wait", wait, WAIT_MOST)
    if len(weigh) > WEIGH_LINES:
        bad.append(f"`weigh` has {len(weigh)} lines, past {WEIGH_LINES}")
    for i, line in enumerate(weigh, 1):
        bad += _plain(f"weigh {i}", line, WEIGH_MOST)
    word = _text(doc.get("recommend")).casefold()
    pick: str | None = None
    if not word:
        bad.append("`recommend` is missing: an answer's number, or none")
    elif word != "none":
        if word.isascii() and word.isdigit() and len(word) < 4 and 1 <= int(word) <= len(answers):
            pick = answers[int(word) - 1].split(CONSEQUENCE_SEP, 1)[0].strip()
            if _norm(pick) == NOT_CLEAR or ledgerboard.is_form(pick):
                bad.append(f"`recommend` is answer {word}, {pick!r}, which is never recommended")
        else:
            bad.append(f"`recommend` is {word[:40]!r}: an answer's number, 1 to {len(answers)}, or none")
    if "note" in doc:  # until an answer can carry one (TD-4171)
        bad.append("`note` is not taken: no answer carries a note yet, so leave it out")
    if bad:
        return None, bad
    words = {"about": about, "matters": matters, "weigh": weigh, "recommend": pick, "because": because, "wait": wait}
    return words, []
