"""The home's writes on a **moved** repo's entry (design §4.4b *An answer is one write to one file*, *Asking is one
write too*, *Done… and Back to design… write the entry too*; TD-3596): a repo whose ledger declares `Ledgerboard: 4`
keeps a question and a step on their entry alone, so every press is one call of a ledgerboard planner, landed by the
write-back's road (`board._land`) with a commit subject agent-cadence's verdict makes the write again from
(`ledgerboard.person_subject`). The board is never written.

The planners own the rules and the refusals' words; this module opens the tree at origin's head, reads the write back
where a crash may have landed it already, and refuses a write that would let a live check go."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import board, ledgerboard, promote
from sessionorc import ledger as ledger_mod
from sessionorc.board import (
    ASKED_MARK,
    QuestionRefused,
    Refused,
    _Clock,
    _git,
    _land,
    _reset,
    _tree,
    _twice,
    question_detail,
    tree_lock,
    unreachable,
)
from sessionorc.ledgerboard import ledger as lb_ledger

SUBJECT_TOOL = board.TOOL
NOT_CLEAR = "Not clear"  # ledgerboard's answer that answers nothing (§4.9c)

DELEGATE_BODY = "The director's delegated answer, written on the entry it answers (design §4.4b *A delegate's answer*)."
ANSWER_BODY = "The person's answer, written on the entry it answers (design §4.4b), opened and merged by shiftlead."
DONE_BODY = "**Done…**, pressed by the person: the entry is closed by hand and archived (design §4.4b)."
DESIGN_BODY = "**Back to design…**, pressed by the person: the entry goes back to its design (design §4.4b)."
NEW_BODY = "**Make it an entry**, pressed by the person: their row's words as a step of their own (design §4.4b)."
LEFT_BODY = "The person's answer to a question whose asker is gone, written on an entry (design §4.4b)."
TITLE_CAP = 80
ASK_BODY = "A stage's question for the person, written on its entry (design §4.4b, §4.9c), by shiftlead."


def moved_tree(root: str | Path) -> bool:
    """Whether origin's head of `root` holds a moved ledger, read on the home's tree. What a caller that has no
    reading of the repo asks before it picks a road."""
    root = Path(root)
    with tree_lock(root):
        t, _ = _tree(root, _Clock())
        return ledger_mod.is_moved(_open(t).texts()[0])


def _open(t: Path) -> lb_ledger.Ledger:
    try:
        return lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None


def _entry(led: lb_ledger.Ledger, tid: str) -> tuple[str, str] | None:
    """`(path, text)` of the open entry `tid`, or None where it is archived or missing."""
    try:
        path, archived = led.entry_file(tid)
    except ledgerboard.Refused:
        return None
    return None if archived else (path, led.read(path) or "")


def _keeps_checks(t: Path, plan: lb_ledger.Plan) -> None:
    """Refused where `plan` archives an entry that live checks waited on and has no `Live ref:` line to gate them by,
    in a repo with a `promote:` block (§4.4b *An archive gates the live checks that waited*): the planner let them
    go, and the home knows the build is not live."""
    checks = plan.info.get("let_go")
    if not checks:
        return
    try:
        block = promote.block_at(t)
    except ValueError as e:
        raise Refused(f"whether the repo has a live ref cannot be read: {e}") from None
    if block is None:
        return
    raise Refused(
        f"{', '.join(checks)} waits on this entry and the ledger has no `Live ref:` line to gate it by: add "
        f"`Live ref: <repo>@{promote.LIVE_TAG.removeprefix('refs/tags/')}` to the ledger's README.md"
    )


Planner = Callable[[lb_ledger.Ledger, str, str], "lb_ledger.Plan | dict[str, Any]"]


def _run(
    root: Path, tid: str, planner: Planner, action: str, body: str, session: str, check: bool, clock: _Clock
) -> dict[str, Any]:
    t, want = _tree(root, clock)
    try:
        led = _open(t)
        got = _entry(led, tid)
        if got is None:
            _reset(t, want)
            return {"gone": True}
        plan = planner(led, *got)
        if isinstance(plan, dict):  # nothing to write: it reads so already
            _reset(t, want)
            return plan
        _keeps_checks(t, plan)
        if check:
            _reset(t, want)
            return {"checked": True}
        lb_ledger.write(plan.changes)
        msg = ledgerboard.person_subject(SUBJECT_TOOL, action, [plan.info.get("id") or tid], session or None)
        entry_rel = os.path.relpath(got[0], t)
        landed = _land(
            root,
            t,
            want,
            msg,
            clock,
            lambda: _git(t, "cat-file", "-e", f"origin/{want}:{entry_rel}").returncode == 0,
            body=body,
            also=[os.path.relpath(p, t) for p in plan.changes],
        )
        return {**landed, **{k: v for k, v in plan.info.items() if k in ("outcome", "archived", "gated", "released")}}
    except (Refused, ledgerboard.Refused, OSError) as e:
        _reset(t, want)
        if isinstance(e, Refused):
            raise
        if isinstance(e, ledgerboard.Refused):
            raise Refused(str(e)) from None
        raise Refused(f"the entry could not be written, and the ledger is as it was: {e}") from None


def _press(
    root: str | Path,
    tid: str,
    planner: Planner,
    action: str,
    body: str,
    *,
    session: str = "",
    check: bool = False,
) -> dict[str, Any]:
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: _run(root, tid, planner, action, body, session, check, clock))


def _last_line(text: str, *kinds: str) -> Mapping[str, Any] | None:
    return next((r for r in reversed(ledgerboard.log_lines(text)) if r["kind"] in kinds), None)


def answer(
    root: str | Path,
    tid: str,
    words: str,
    by: str,
    *,
    until: str = "",
    holder: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """**Any answer of the person's** (§4.4b's table): `plan_answer`, one write to the entry (with its covered parts',
    and the live checks' where a last step archives it). `by` is the person, `until` a **Not yet**'s day. Returns the
    landing's `{commit, message, pr, outcome, archived}`, `{gone}` for a gate or an entry that is no more, or
    `{already}` where the Log's last line is the one this press would write, its day, words and a **Not yet**'s day
    alike (a press landed before a crash): an older line, or one asking again on another day, is replaced. `holder`
    is the live session holding the entry: a press that replaces an answer that stands is refused, naming it, but one
    after **Not clear**, which answered nothing (§4.4b *An answer nobody has acted on*)."""
    said = " ".join(str(words or "").split())
    if board.said_not_clear(said):  # the page's fixed words are a moved ledger's own **Not clear**
        said = NOT_CLEAR

    def plan(led: lb_ledger.Ledger, path: str, text: str) -> lb_ledger.Plan | dict[str, Any]:
        gates = ledgerboard.gate_items(ledgerboard.parse_gates(ledgerboard.entries(text)[0]["blocked_raw"], moved=True))
        mine = next((g for g in gates if g.startswith(("decision (", "step (")) and by.lower() in g.lower()), None)
        if mine is None:
            return {"gone": True}
        planned = lb_ledger.plan_answer(led, tid, said, by, until=until or None)
        kinds = ("answered", "kept-waiting", "gate-added", "asked-again")
        new, last = planned.changes.get(path), _last_line(text, *kinds)
        if new is not None and last is not None and ledgerboard.log_lines(new)[-1] == last:
            return {"already": True}
        off = ledgerboard.ledger_not_answers(led.texts()[0])
        stands = ledgerboard.answer_standing(text, mine, off)
        if holder is not None and stands is not None and not ledgerboard._answers_nothing(stands["words"], off):
            name = str(holder.get("name") or holder.get("id") or "a session")
            raise Refused(f"{tid} is being acted on by {name}: press again once it lands, or tell {name}")
        return planned

    return _press(root, tid, plan, "answer", ANSWER_BODY)


def delegate_answer(root: str | Path, tid: str, words: str, delegate: str) -> dict[str, Any]:
    """**A delegate's answer** (§4.4b, §4.9b *Acting by delegation*, TD-3622): `plan_answer` with the person as `by`
    and the seat `delegate` as the delegate, so ledgerboard's own rules refuse it (*not a decision*, *you answered*,
    *waiting until <date>*, *no Scope*, rule 2 or 3, a form or an answer not the entry's own). The person answered for
    is the one the ledger's `Delegates:` line grants the seat for, and where it holds grants for several, the gate's.
    Returns the landing's `{commit, message, pr, outcome, archived}` with `person`, `scope`, `answer` and `title`;
    `{gone}` for an entry that is archived or missing."""
    said = " ".join(str(words or "").split())
    found: dict[str, Any] = {}

    def plan(led: lb_ledger.Ledger, path: str, text: str) -> lb_ledger.Plan:
        ledger_text = led.texts()[0]
        read = ledgerboard.entries(text)[0]
        holders = ledgerboard.parse_gates(read["blocked_raw"], moved=True)["decisions"]
        if not holders:
            raise Refused("not a decision")
        granted = {
            str(p).lower(): str(p)
            for d, p, _ in ledgerboard.ledger_delegates(ledger_text) or []
            if p is not None and d.lower() == delegate.lower()
        }
        person = next(iter(granted.values())) if len(granted) == 1 else holders[0]
        planned = lb_ledger.plan_answer(led, tid, said, person, delegate=delegate)
        needs = ledgerboard.person_needs([ledger_text, text], datetime.now(UTC).date())
        ours = [n for n in needs if n["id"] == read["id"] and n["kind"] == "decision"]
        scope = next((n["scope"] for n in ours if n["person"].lower() == person.lower()), None)
        found.update(person=person, scope=scope, answer=said, title=read["title"])
        return planned

    done = _press(root, tid, plan, "answer", DELEGATE_BODY, session=delegate)
    return {**done, **found}


def done(
    root: str | Path, tid: str, words: str, *, by: str = "", session: str = "", check: bool = False
) -> dict[str, Any]:
    """**Done…** (§4.4b): the entry archived by `done_entry`'s rules, the live checks that waited on it gated in the
    same write. `check` makes the edit up and writes nothing, so a refusal reaches nobody before the tell."""

    def plan(led: lb_ledger.Ledger, path: str, text: str) -> lb_ledger.Plan:
        return lb_ledger.plan_done(led, tid, by=by or None, session=session or None, words=words or None)

    return _press(root, tid, plan, "done", DONE_BODY, session=session, check=check)


def design(
    root: str | Path,
    tid: str,
    words: str,
    *,
    by: str = "",
    session: str = "",
    pr: int | None = None,
    check: bool = False,
) -> dict[str, Any]:
    """**Back to design…** (§4.4b): `Kind: design-first`, `Owner: designer` and the Log's line, and the line on the
    entry it is `Part of`; `pr` is its open pull request, which the line names."""

    def plan(led: lb_ledger.Ledger, path: str, text: str) -> lb_ledger.Plan | dict[str, Any]:
        fields = ledgerboard.entries(text)[0]["fields"]
        sent = _last_line(text, "sent-back")
        if sent is not None and ledgerboard.first_word(fields.get("kind")) == "design-first":
            # the line this press would write, as `design_entry` words it (a press landed before a crash)
            why = [" ".join(str(words or "").split()), f"open pull request #{pr}" if pr is not None else ""]
            this = (
                datetime.now(UTC).date().isoformat(),
                by or f"the person's session {session}",
                "; ".join(x for x in why if x),
            )
            if (sent["date"], sent["by"], str(sent.get("why") or "")) == this:
                return {"already": True}
        return lb_ledger.plan_design(led, tid, by=by or None, session=session or None, words=words or None, pr=pr)

    return _press(root, tid, plan, "design", DESIGN_BODY, session=session, check=check)


def question_file(ask: str, answers: list[str], lifts: list[str], parts: Mapping[str, Any]) -> str:
    """The question file of a stage's question (§4.4b *A stage's question carries its words*): the Context's `about`,
    then one list, a bullet per round, *Still open*, the links and last **In full:**; the Recommended; `Lifts` and
    the `Answers`, the recommended one marked already."""
    detail, _ = question_detail(ask, parts)
    about, *bullets = detail["context"]
    context = about + ("\n\n" + "\n".join(f"- {x}" for x in bullets) if bullets else "")
    out = [
        f"**Ask:** {ask}",
        f"**Context:** {context}",
        f"**Recommended:** {detail['recommended']}",
        f"**Lifts:** {' | '.join(lifts)}",
        f"**Answers:** {' | '.join(answers)}",
    ]
    return "\n\n".join(out)


def ask(
    root: str | Path,
    tid: str,
    person: str,
    ask_: str,
    answers: list[str],
    lifts: list[str],
    nonce: str,
    parts: Mapping[str, Any],
) -> dict[str, Any]:
    """**A move to the person** in a moved repo (§4.9c, §4.4b): `plan_ask` writes the question on the entry, and in
    the same commit the Log's last line `asked by the stage record: <nonce>`, by ledgerboard's note writer. No item.
    `{already}` where the Log holds that mark (a crash after the merge), `{gone}` for an entry that is no more. A
    decision already standing is written again only where the person's last answer on it answered nothing (**Not
    clear**); any other refusal of the writers is `QuestionRefused`."""
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: ask_locked(root, tid, person, ask_, answers, lifts, nonce, parts, clock))


def ask_locked(
    root: Path,
    tid: str,
    person: str,
    ask_: str,
    answers: list[str],
    lifts: list[str],
    nonce: str,
    parts: Mapping[str, Any],
    clock: _Clock,
) -> dict[str, Any]:
    """`ask` for a caller that holds the root's tree lock already (`board.ask_on_entry`)."""

    def plan(led: lb_ledger.Ledger, path: str, text: str) -> lb_ledger.Plan | dict[str, Any]:
        mark = f"{ASKED_MARK}{nonce}"
        if mark in text:
            return {"already": True}
        raw = ledgerboard.entries(text)[0]["blocked_raw"]
        standing = [g for g in ledgerboard.parse_gates(raw, moved=True)["decisions"]]
        if standing:
            off = ledgerboard.ledger_not_answers(led.texts()[0])
            got = ledgerboard.answer_standing(text, f"decision ({standing[0]})", off)
            if got is None or not ledgerboard._answers_nothing(got["words"], off):
                raise QuestionRefused(f"{tid} already waits on decision ({standing[0]}): it is asked once at a time")
        try:
            asked = lb_ledger.plan_ask(led, tid, question_file(ask_, answers, lifts, parts), person=person)
            lb_ledger.write(asked.changes)
            noted = lb_ledger.plan_edit(lb_ledger.Ledger.open(led.path), "note", tid, words=mark)
        except ledgerboard.Refused as e:
            raise QuestionRefused(str(e)) from None
        changes = {**asked.changes, **noted.changes}
        return lb_ledger.Plan("ask", None, changes, {"id": asked.info["id"], "notes": []})

    return _run(root, tid, plan, "ask", ASK_BODY, "", False, clock)


def title_of(words: str) -> str:
    """A filed entry's title from the person's words: their first sentence, cut at a word under `TITLE_CAP`."""
    said = " ".join(str(words or "").split())
    first = said.split(". ", 1)[0].rstrip(".")
    if len(first) <= TITLE_CAP:
        return first
    return first[:TITLE_CAP].rsplit(" ", 1)[0] + "…"


NeedsEntry = lb_ledger.Unusable  # `plan_left_answer` with no id: the question takes an entry of its own


def _file(
    root: str | Path,
    planner: Callable[[lb_ledger.Ledger], lb_ledger.Plan],
    action: str,
    body: str,
) -> dict[str, Any]:
    """A write that files a new entry, or writes one it names: the plan's files landed. Returns the landing's
    `{commit, message, pr}` with `id`, or `{needs: entry}` where the planner asks for a new entry's id."""
    root = Path(root)

    def run(clock: _Clock) -> dict[str, Any]:
        t, want = _tree(root, clock)
        try:
            led = _open(t)
            try:
                plan = planner(led)
            except lb_ledger.Unusable as e:
                if "takes an entry of its own" not in str(e):
                    raise
                _reset(t, want)
                return {"needs": "entry"}
            _keeps_checks(t, plan)
            lb_ledger.write(plan.changes)
            msg = ledgerboard.person_subject(SUBJECT_TOOL, action, [plan.info["id"]])
            landed = _land(
                root, t, want, msg, clock, lambda: True, body=body,
                also=[os.path.relpath(p, t) for p in plan.changes],
            )  # fmt: skip
            return {**landed, "id": plan.info["id"]}
        except (Refused, ledgerboard.Refused, OSError) as e:
            _reset(t, want)
            if isinstance(e, Refused):
                raise
            raise Refused(str(e)) from None

    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: run(clock))


def step_entry(
    root: str | Path, tid: str, words: str, person: str, *, context: str = "", due: str = "", take: str | None = None
) -> dict[str, Any]:
    """**Make it an entry** (§4.4b *The board keeps notes*): the row's `words` as the last step of a new entry `tid`."""
    said = " ".join(str(words or "").split())

    def plan(led: lb_ledger.Ledger) -> lb_ledger.Plan:
        step = {"sentence": said, "last": True, "look": False, "context": context or None, "due": due or None,
                "doer": None}  # fmt: skip
        return lb_ledger.plan_new(
            led, tid, title_of(said), [], [("Why", "The person put it on the ledger from their Inbox.")],
            take=take, step=step, person=person,
        )  # fmt: skip

    return _file(root, plan, "new", NEW_BODY)


def left_answer(
    root: str | Path,
    person: str,
    question: str,
    words: str,
    *,
    about: str = "",
    tid: str = "",
    title: str = "",
    take: str | None = None,
) -> dict[str, Any]:
    """**An answer to a question whose asker is gone** (§4.4b): written on the entry the question was about, as its
    question already `answered`, else on an entry of its own with its `Kind:`, Fix and Done when. `{needs: entry}`
    where it takes one and `tid` gives no id; the caller takes one from the counter and calls again."""
    said = " ".join(str(words or "").split())

    def plan(led: lb_ledger.Ledger) -> lb_ledger.Plan:
        return lb_ledger.plan_left_answer(
            led, person, question, said, about=about or None, tid=tid or None, title=title or None, take=take
        )

    return _file(root, plan, "left-answer", LEFT_BODY)


def left_question(text: str, answers: list[str]) -> str:
    """The question file of an orphaned question: its first paragraph the Ask, the rest the Context, its answers."""
    ask_, _, rest = text.strip().partition("\n\n")
    out = [f"**Ask:** {' '.join(ask_.split())}"]
    if context := " ".join(rest.split()):
        out.append(f"**Context:** {context}")
    offered = [" ".join(a.split()) for a in answers if a.strip() and "|" not in a]
    if offered:
        out.append(f"**Answers:** {' | '.join(offered)}")
    return "\n\n".join(out)
