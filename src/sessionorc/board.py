"""Board write-back (design §4.4, TD-069 step 3): **Snooze**, **Done**, **Reply** (TD-142) and
**Decide** (TD-255) on one item of a repo's `docs/user_attention.md`, made by the host agent — and
its three **adds**, *Put on the board* (TD-140), an orphaned question's answer (TD-216) and the
person's answer to a ledger entry that waits on them (TD-565), the only lines this system ever adds
to a board.

A board is in ledgerboard's format and every line of it is read through the vendored `ledgerboard`
package (ADR 2026-10-12, TD-585) and **written through its board writer, `ledgerboard.board`** (ADR
2026-11-03, TD-1330) — `plan_edit` for an edit, `plan_add` for an add, `apply` to write the file —
with no line shape of its own here. What ShiftLead keeps is its own (ledgerboard's target design §1.1
*What the consumer keeps*): the lock, the temporary worktree, the commit and its subject, the push and
the PR. This module only edits the one item it is pointed at, and only while origin's board still holds the item
the person was shown, open, word for word. **The edit is made on origin's head and landed there**
(TD-222, built by TD-264): in the host agent's own detached tree for the repo
(`~/.shiftlead/boards/<repo>/tree`), reset to `origin/<default>` at every press, committed with a
fixed message, pushed on a branch of its own and carried onto the default branch by a pull request
it opens and squash-merges at once — cadence §4.5's tool-made board edit. The person's checkout is
never written, so its branch, a dirty file or a rebase under way refuses nothing; it catches up by
the pull (design §6 *Pull*). Origin unreachable, a line only the checkout holds, and a line that
moved are each refused in words, with nothing landed.

Since ledgerboard v3.0 (TD-1881) the board is a directory, one file per item (`docs/user_attention/<id>.md`,
closed ones under `archive/<YYYY-MM>/`, the stub `docs/user_attention.md` naming it): every read is the `Board`
`load_board()` gives, an item is found by its reference (`board:<8 hex>`, its id's last eight) and written by its
id (`plan_edit(board, action, id, …)`), and a commit stages the board's directory and stub whole. The writer
refuses a v2 board file, and that refusal is the press's, in its words.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sessionorc import cadence, entryid, gitinfo, ledgerboard, paths, promote, reports, workorders
from sessionorc import ledger as ledger_mod
from sessionorc.ledgerboard import board as lb_board
from sessionorc.ledgerboard import ledger as lb_ledger

BOARD = workorders.BOARD
ACTIONS = ("snooze", "due", "done", "reply", "decide")  # `due` (v2.3) moves Due:; `snooze` writes `Hide until:`
TOOL = "shiftlead"  # the `<tool>:` of every board commit's subject (ledgerboard's `subject`)
HEAD_MAX = 60
ANSWER_MAX = 80  # an answer in a commit subject
SUBJECT_MAX = 250  # a board commit's subject, which is its PR's title
GIT_TIMEOUT = 20.0
# One edit at a time on a tree (§4.4 *One lock a tree*, TD-3194): each is a read, a write and a commit, and two
# interleaved would leave a commit saying *done* over a file where the other's write undid it (review of PR #474).
# A thread's lock, keyed by the tree's repo name (`tree_dir`'s `<repo>`), so one repo's write never waits on another's.
_TREE_LOCKS: dict[str, threading.Lock] = {}
_TREE_LOCKS_LOCK = threading.Lock()


def tree_lock(root: Path | str) -> threading.Lock:
    """The lock of the host agent's own tree for the repo at `root` (`tree_dir(root)`): every board, ledger and rank
    write there takes it, and the home's sweep tries it without waiting (§4.4 *One lock a tree*, TD-3194)."""
    return tree_lock_named(Path(root).name)


def tree_lock_named(name: str) -> threading.Lock:
    """`tree_lock` by the tree's repo name, `boards/<name>/tree`'s `<name>`, as the home's sweep knows it."""
    with _TREE_LOCKS_LOCK:
        return _TREE_LOCKS.setdefault(name, threading.Lock())


# **Have a session do it** (TD-1543, built by TD-1624; §4.5 screen 12 *Three verbs: Have a session do it*, §4.4
# *Decide*): the fixed answer an open `act` line's press writes, exactly as the page sends it, and the asker's mark
# that a step is the person's alone, which the page's draw and the agent's check both read by `marked_for_person`
HAVE_A_SESSION = "have a session do it"
# **Not clear** (TD-1853; design §4.10 *Text a person reads is checked at its writer*, rule 6): the second fixed answer,
# taken on a `decide` and an `act` line whatever answers it offers, written to the board alone — no gate lifted
NOT_CLEAR = "Not clear: rewrite this line — the person could not follow it."
NOT_CLEAR_KINDS = ("decide", "act")
# a ledger entry's Not clear (`ledger_decide`'s fixed words, §4.10 rule 6 *a ledger entry*), whose decided line is a
# board line too: both texts live here, read by one reader (`said_not_clear`, TD-3455)
LEDGER_NOT_CLEAR = "Not clear: rewrite it — the person could not follow it."
ONLY_YOU = "only you can do this"
# where a line's own words end (§4.5 screen 12): ledgerboard's field names, `Doer:` (TD-1661's) and `Due:` in any case
_MARK_END_RE = re.compile(r"\b(?:Context|Parts|Doer|Hide until|Answers|Lifts|Decided|Closed):|\b(?i:due):")
WORD_FOR_WORD = "a decide records one of the item's own answers, word for word: anything else is a Reply (design §4.4)"
NOT_ACTS_ANSWER = "have a session do it is an act line's answer: this item's answers are its own"
MARKED = "this step is marked only you can do this: Done closes it once you have"
# the kinds a live look is written as: `look` since dev-cadence TD-082, `watch` before it (TD-292); moved here from
# the page's inbox so the Reply's form reading and the page's draw read one pair (TD-1698)
LOOK_KINDS = ("look", "watch")
WORKS = "Works"  # a live look's first answer, cadence §3.5's word (the second is the `Not right: <what>` form)
WHY_ON_DONE = "a why is a Done's alone: it is written in the line's Closed: field (design §4.4)"
NO_DOER = "this line names no Doer: Have a session do it hands it to this repo's lane"


def item_ref(item: ledgerboard.BoardItem) -> str:
    """`board:<8 hex>` of a board item (§4.4 *A board line's id*, TD-1881): its id's last eight hex digits, the
    reference every reader and press names it by. A split v2 item's nonce is its old line's `board:<key>`, so a
    reference persisted before the split names it still; "" for an item with no id."""
    return workorders.PREFIX + item.id[-8:] if item.id else ""


def _words(text: str | ledgerboard.BoardItem) -> str:
    """An item's words: a BoardItem's `words` (an item file's heading, ledgerboard v3.0), else `text` as given."""
    return text.words if isinstance(text, ledgerboard.BoardItem) else str(text or "")


def own_text(text: str | ledgerboard.BoardItem) -> str:
    """A board item's own words (§4.5 screen 12 *Have a session do it*, TD-1624, TD-1660): a BoardItem's `words`
    (ledgerboard v3.0, TD-1881: an item file's heading holds no lead, field or reply), its ends stripped. A string
    is read as a v2 line was: its words after its `(session …) —` lead (from its start where it has none) and
    before its first field, any reply cut first — bold kept, never clipped."""
    if isinstance(text, ledgerboard.BoardItem):
        return text.words.strip()
    t = str(text or "")
    if (m := ledgerboard.ITEM_RE.match(t)) is not None:
        t = m.group("text")
    if span := ledgerboard.reply_span(t):
        t = t[: span[0]]
    if (h := ledgerboard.HEAD_RE.match(t)) is not None and (i := t.find(" — ", h.end())) >= 0:
        t = t[i + 3 :]
    if f := _MARK_END_RE.search(t):
        t = t[: f.start()]
    return t.strip()


def marked_for_person(text: str | ledgerboard.BoardItem) -> bool:
    """Whether a board item is marked for the person (§4.5 screen 12 *Have a session do it*, TD-1624): its own
    words (`own_text`), its spaces collapsed, its case folded and a trailing `.` or `!` dropped, end with *only
    you can do this*. `text` is the item (TD-1881), or a v2 item's text or whole `- [ ]` line."""
    words = " ".join(own_text(text).split()).casefold().rstrip(".!").rstrip()
    return words.endswith(ONLY_YOU)


def _answers(item: str | ledgerboard.BoardItem) -> list[str]:
    return list(item.answers) if isinstance(item, ledgerboard.BoardItem) else ledgerboard.parse_answers(item)


def _kind(item: str | ledgerboard.BoardItem) -> str | None:
    if isinstance(item, ledgerboard.BoardItem):
        return item.kind.lower() if item.kind else None
    km = ledgerboard.KIND_RE.match(item)
    return km.group("kind").lower() if km else None


def session_do(text: str | ledgerboard.BoardItem, answer: str) -> bool:
    """Whether a decide of `answer` on the item `text` is **Have a session do it**'s (TD-1624): the fixed text, and
    not one of the item's own `Answers:` (an answer the item offers is decided as any other)."""
    said = " ".join(str(answer or "").split())
    own = {" ".join(a.split()) for a in _answers(text)}
    return said == HAVE_A_SESSION and said not in own


def not_clear(text: str | ledgerboard.BoardItem, answer: str) -> bool:
    """Whether a decide of `answer` on the item `text` is **Not clear**'s (TD-1853): the fixed text, and not one of
    the item's own `Answers:`."""
    said = " ".join(str(answer or "").split())
    own = {" ".join(a.split()) for a in _answers(text)}
    return said == NOT_CLEAR and said not in own


def said_not_clear(said: Any) -> bool:
    """Whether a line's `Decided:` words are either of Not clear's fixed texts (`NOT_CLEAR`, `LEDGER_NOT_CLEAR`),
    spaces collapsed: Not clear answers nothing (§4.4 *Decide*, §4.9c *The person may answer meanwhile*, TD-3455)."""
    return " ".join(str(said or "").split()) in (NOT_CLEAR, LEDGER_NOT_CLEAR)


def reanswers(kind: Any, said: Any, context: Any, refs: Iterable[str] = ()) -> bool:
    """Whether a line still takes its answers after Not clear (§4.4 *Decide*, §4.5 screen 6, TD-3455): a `decide`
    line whose `Decided:` words `said` are either of Not clear's fixed texts and whose `Context:` names one entry and
    its `decision (<person>)` gate. The write's check (`reanswers_not_clear`) and the page's draw read it alike, the
    page's with the item's `refs` as its reading gave them."""
    if str(kind or "").lower() != "decide" or not said_not_clear(said):
        return False
    ref, gate = workorders.context_gate(str(context or ""), refs)
    return ref is not None and gate is not None and gate.lower().startswith("decision (")


def reanswers_not_clear(item: ledgerboard.BoardItem) -> bool:
    """Whether `item` is an open item marked Not clear that still takes its answers (`reanswers`, TD-3455)."""
    if item.closed is not None or item.decided is None:
        return False
    return reanswers(item.kind, item.decided[0], item.context)


def _own_answer(item: ledgerboard.BoardItem, answer: str) -> bool:
    """Whether `answer` is one of the item's own `Answers:` word for word, or a form among them filled."""
    said = " ".join(str(answer or "").split())
    own = list(item.answers)
    if said in {" ".join(a.split()) for a in own}:
        return True
    try:
        return bool(own and ledgerboard.fill_form(said, own))
    except ledgerboard.Refused:
        return False


class Refused(Exception):
    """The edit was not made, and why, in words a person reads on the Inbox."""


class QuestionRefused(Refused):
    """A move to the person refused because the question itself cannot be put on the entry as it stands on origin
    (design §4.9c *A refused landing is said once*, TD-3029): another person's standing decision, a gate sweep that
    would file other than one item, or the ledger's or the board's own writer refusing the text. A retry on the same
    text meets it again; every other refusal of `ask_on_entry` is a plain `Refused`."""


def reply_tail(reply: str, by: str, today: str) -> str:
    """The words **Reply** appends to an item (design §4.4, TD-142), as a v2 line wrote them: ` — <by>, <date>:
    <reply>`; ledgerboard v3.0 writes them as a Log line of the item's file (TD-1881), so this is now the check
    and the words an add's answer is read by. A reply typed over several lines is joined with spaces. Refused
    for a reply that is empty."""
    words = " ".join(str(reply or "").split())
    if not words:
        raise Refused("a reply needs its text: what the next session should do")
    return f" — {by}, {today}: {words}"


def _day(today: str) -> date:
    return date.fromisoformat(today) if today else date.today()


def edit_item(  # noqa: C901 — TD-3722
    item: ledgerboard.BoardItem,
    action: str,
    due: str | None = None,
    *,
    reply: str = "",
    by: str = "",
    today: str = "",
    answer: str = "",
    why: str = "",
    holder: dict[str, Any] | None = None,
) -> str:
    """The item file of `item` with the item done (`Closed: <today>`, or `Closed: <today> — <why>` with `why`, a
    Done's alone), snoozed to `due` (`Hide until:`), its `Due:` moved (`due`), replied to (`reply`, by `by` on
    `today`, a Log line) or decided (`answer`, on `today`) — ledgerboard v3.0's `edit_item`, which re-reads every
    edit and refuses one the reader would not read back (TD-1881; v2's `edit_line` of one line). Refused, in front
    of the call, for an item that is closed (§4.4 *Board write-back*), a decide on an item already decided (§4.4
    *Decide*), which ledgerboard would rewrite, and a decide its kind refuses (`_session_check`).

    But one decided item takes a decide (TD-3455): an item marked Not clear (`reanswers_not_clear`) takes one of its
    own answers, a form among them, which ledgerboard writes in the Not clear's place; a second Not clear on it is
    refused as already decided, and any answer is refused in case (b)'s words while `holder`, the live session
    holding the item's own `board:<key>` by an unexpired claim, is given (§4.4 *Decide*)."""
    if action not in ACTIONS:
        raise Refused(f"unknown board action {action!r}: {' or '.join(ACTIONS)}")
    if item.closed is not None:
        raise Refused(MOVED)
    if not item.path:
        raise Refused("a v2 board's item: ledgerboard v3.0 writes item files alone — split the board first")
    if action == "reply" and not " ".join(str(reply or "").split()):
        raise Refused("a reply needs its text: what the next session should do")
    if why and action != "done":
        raise Refused(WHY_ON_DONE)
    if action == "decide":
        if not " ".join(str(answer or "").split()):
            raise Refused("a decide needs its answer: one of the item's Answers:")
        if item.decided is not None and not (reanswers_not_clear(item) and _own_answer(item, answer)):
            raise Refused("this item is already decided: Reply says more to its session, Done closes it")
        if item.decided is not None and holder is not None:
            raise Refused(_held_words(item_ref(item), holder))
        _session_check(item, answer)
    to = None
    if action in ("snooze", "due"):
        try:
            to = date.fromisoformat(str(due))
        except ValueError:
            raise Refused(f"a {action} needs a date as YYYY-MM-DD, not {due!r}") from None
    try:
        return ledgerboard.edit_item(
            item.raw, action, to=to, answer=answer or None, reply=reply or None, by=by or None,
            today=_day(today), why=why or None,
        )  # fmt: skip
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None


def live_look_pair(kind: str, answers: Any) -> bool:
    """Whether `answers` are cadence's fixed pair for a live look (§3.5, design §4.5a **Works** / **Not right…**) on
    a line of `kind`: a kind in `LOOK_KINDS`, and exactly *Works* and the form *Not right: <what>*. A third answer,
    another kind, another form or a complete *Not right: wrong repo* is not the pair."""
    said = [" ".join(str(a).split()) for a in answers or ()]
    return (
        str(kind or "").lower() in LOOK_KINDS
        and len(said) == 2
        and said[0] == WORKS
        and ledgerboard.is_not_right_form(said[1])
    )


def reply_decides(kind: str, answers: Any, decided: bool) -> bool:
    """Whether a Reply on a line can decide it (§4.4 *A Reply that fills a form decides*, TD-1698): undecided, a
    `decide` or `look` line, or a `watch` carrying the look's pair, whose answers offer a form. `reply_fills` reads a
    found line by it, and the page's reader hands it as `reply_decides`, which the reply box's foot is drawn on."""
    said = [str(a) for a in answers or ()]
    k = str(kind or "").lower()
    return (
        not decided
        and any(ledgerboard.is_form(a) for a in said)
        and (k in ("decide", "look") or (k == "watch" and live_look_pair(k, said)))
    )


def reply_fills(text: str | ledgerboard.BoardItem, reply: str) -> str | None:
    """The answer a Reply's words write as the item's decide (§4.4 *A Reply that fills a form decides*, TD-1698), or
    None where they stay a Reply: on an open, undecided `decide` or `look` item, or a `watch` carrying the look's
    pair, whose `Answers:` offer a form, words that begin with one of its forms' heads and a colon (any case) are that
    form's press, filled through ledgerboard (`<head>: <words>`, one line). An empty fill — the head alone, or the
    head with a placeholder — is refused with *<head> needs its words*. Read from the found item itself (a
    BoardItem, TD-1881; a v2 line's text is still read), never from anything the page sent."""
    answers = _answers(text)
    decided = (
        text.decided is not None
        if isinstance(text, ledgerboard.BoardItem)
        else ledgerboard.parse_decided(text) is not None
    )
    if not reply_decides(_kind(text) or "", answers, decided):
        return None
    try:
        return ledgerboard.fill_form(" ".join(str(reply or "").split()), answers)
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None


def _session_check(text: str | ledgerboard.BoardItem, answer: str) -> None:
    """The kind check of a decide (§4.4 *Decide*, TD-1624), read from the found item whatever the page sent: an
    answer that is not one of the item's own `Answers:` is refused on an `act` item unless it is *have a session do
    it* on one with no `Answers:` that is not marked for the person; the fixed text on any other item is refused."""
    said = " ".join(str(answer or "").split())
    own = _answers(text)
    if said in {" ".join(a.split()) for a in own}:
        return
    try:
        if own and ledgerboard.fill_form(said, own):
            return  # a form among them, filled, is one of the item's own answers too (TD-1698)
    except ledgerboard.Refused:
        pass
    kind = _kind(text)
    if said == NOT_CLEAR:  # the person's Not clear, on a decide or an act line whatever it offers (TD-1853)
        if kind not in NOT_CLEAR_KINDS:
            raise Refused(f"Not clear answers a decide or an act line: this is a {kind or 'kindless'} line")
        return
    if said == HAVE_A_SESSION:
        if kind != "act" or own:
            raise Refused(NOT_ACTS_ANSWER)
        if marked_for_person(text):
            raise Refused(MARKED)
    elif kind == "act":
        raise Refused(WORD_FOR_WORD)


def message(text: str, action: str, due: str | None = None, *, id: str, answer: str = "", session: str = "") -> str:
    """The fixed commit message (design §4.4, cadence §4's carve-out): ledgerboard v3.0's
    `subject("shiftlead", …)` — the action, the item's `id` (TD-1881), its words' head and the session (`session`:
    the press's, else the item's own `Session`, else *n/a*), what a reviewer greps for; `append` for an add.
    `text` is the item's words."""
    said = " ".join(str(answer or "").split())
    if len(said) > ANSWER_MAX:  # a *Not right:* carries a sentence; the subject is also the PR's title
        said = said[: ANSWER_MAX - 1].rstrip() + "…"
    try:
        got = ledgerboard.subject(TOOL, action, text, id=id, to=due, answer=said, session=session or None)
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None
    # a forge's title holds 256 characters: a session name past that clips, keeping `(session …)` whole
    if len(got) > SUBJECT_MAX:
        head, _, who = got.rpartition(" (session ")
        who = who.removesuffix(")")[: max(8, SUBJECT_MAX - len(head) - 12)]
        got = f"{head[: SUBJECT_MAX - len(who) - 12]} (session {who})"
    return got


def _git(
    root: Path, *args: str, timeout: float = GIT_TIMEOUT, c_locale: bool = False
) -> subprocess.CompletedProcess[str]:
    """One git call; a git that cannot be run or does not finish is a refusal, never a raw error.
    `c_locale` runs it under `LC_ALL=C` on the rest of the environment, so its own words are English."""
    try:
        env = gitinfo.read_only_env() if args[:1] == ("status",) else None
        if c_locale:
            env = {**(os.environ if env is None else env), "LC_ALL": "C"}
        return subprocess.run(
            [*gitinfo.GIT, "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise Refused(f"git {args[0]} did not finish in {timeout:g} s in {root}") from None
    except OSError as e:
        raise Refused(f"git could not be run in {root}: {e}") from None


def default_branch(root: Path) -> str:
    """`origin`'s default branch as this clone last saw it, else `main`."""
    cp = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    ref = cp.stdout.strip() if cp.returncode == 0 else ""
    return ref.split("/", 1)[1] if "/" in ref else "main"


log = logging.getLogger(__name__)

BUSY = ("index.lock", "MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD")


def busy(root: Path) -> list[str]:
    """The git operations under way in the checkout — a merge, rebase, cherry-pick or index lock —
    by their marker's name; read by the pull (design §6 *Pull*). A board edit no longer reads it:
    the edit is made in the host agent's own tree, never in the checkout (§4.4, TD-264)."""
    gitdir = Path(_git(root, "rev-parse", "--absolute-git-dir").stdout.strip())
    return [n for n in BUSY if (gitdir / n).exists()]


def author(root: Path) -> str:
    """Who a reply is signed by: the checkout's git `user.name` — the name the commit is authored
    under — else *the person*."""
    try:
        name = _git(root, "config", "user.name").stdout.strip()
    except Refused:
        name = ""
    return name or "the person"


def answerer(root: Path, board: ledgerboard.Board) -> str | None:
    """Who a decide's answer is from (ledgerboard v2.3's `who_answered`): None on a board whose `People:`
    names one person, who is then the answerer; else the checkout's git `user.name` as a person's name
    (spaces joined by `-`) — on a `People:` of several names, that name or its first word as listed — or
    `person`. ledgerboard refuses a name its `People:` does not list, in its own words. `board` is the
    `Board` `load_board()` gives (ledgerboard v3.0, TD-1881: its `README.md` holds `People:`)."""
    people = ledgerboard.board_people(board)
    if people is not None and len(people) == 1:
        return None
    words = author(root).split()
    name = "-".join(words)
    # on a People: line of several names, the user's name as listed (whole, or its first word), if it is there
    for want in (name, words[0] if words else ""):
        got = next((p for p in people or () if want and p.lower() == want.lower()), None)
        if got:
            return got
    return name if ledgerboard.is_person(name) else "person"


def _plan(fn: Any, *args: Any, refused: type[Refused] = Refused, **kw: Any) -> lb_board.Plan:
    try:
        return fn(*args, **kw)
    except ledgerboard.Refused as e:
        raise refused(str(e)) from None


def _apply(plan: lb_board.Plan) -> None:
    try:
        lb_board.apply(plan)
    except OSError as e:
        raise Refused(f"the board could not be written, and is as it was: {e}") from None


# -- origin's head (design §4.4 *The edit is made on origin's head, and landed there*, TD-264) ----

BOUND = 40.0  # seconds from the fetch to the merge (§4.4)
REREAD_FAILED = "the press landed, and origin could not be re-read"  # §4.4 *Every write the home lands is read at once*
MOVED = "that line of the board no longer holds this item: reload the Inbox and try again"
NOT_ON_ORIGIN = "this line is not on origin yet: push the checkout first"
PR_BODY = "shiftlead's board write-back: one line of the board, at the person's press (cadence §4.5)."
RANK_BODY = (
    "shiftlead's rank flush: the rank file's lines of the person's moves on the Queue (design §4.4 *A move lands*)."
)


def unreachable(why: str) -> Refused:
    return Refused(f"origin could not be reached ({why}): the edit was not made")


def refused_push(reason: str) -> Refused:
    return Refused(f"origin refused the push ({reason}): the edit was not made")


_REJECTED = re.compile(r"^\s*! \[(?:remote )?rejected\](?:.*\(([^()]*)\))?")


def _push_refusal(cp: subprocess.CompletedProcess[str]) -> str | None:
    """The forge's reason when a failed push reached it and was refused (§4.4): the first `remote: error:`
    line, else the parenthesis ending a `! [remote rejected]` or `! [rejected]` line, else git's last line;
    None when the output holds neither, so the push never reached a forge that could refuse it."""
    lines = (cp.stderr or cp.stdout or "").splitlines()
    for line in lines:
        head, sep, rest = line.strip().partition("remote: error:")
        if sep and not head:
            return rest.strip()[:200]
    rejected = [m for line in lines if (m := _REJECTED.match(line))]
    if not rejected:
        return None
    for m in rejected:
        if m.group(1):
            return m.group(1).strip()[:200]
    return _why(cp, "git push").removeprefix("git push: ")[:200]


class BuildsChanged(Refused):
    """A **Go now** whose design's held builds are not as the press read them at origin's head (design §4.4 *Go now
    lifts the design and its builds*, TD-2027): a build archived or ungated there — nothing is written."""


class _Neighbour(Refused):
    """A squash the forge refused while origin moved under it and the item still holds: a neighbouring
    line's change, which refuses nothing (§4.4) — the press is made once more on origin's new head."""


def _by_repo_ids(fn: Any) -> Any:
    """`fn(root, …)` run with `root`'s repo's prefixes, so a `Context:` this module reads through ledgerboard names
    its entry (§4.4 *Whose prefixes a bare id is read by*)."""

    @functools.wraps(fn)
    def run(root: str | Path, *args: Any, **kwargs: Any) -> Any:
        with ledgerboard.prefixed(entryid.prefixes_of(Path(root).name)):
            return fn(root, *args, **kwargs)

    return run


def _twice(press: Any) -> dict[str, Any]:
    try:
        return press()
    except _Neighbour:
        return press()


def _identity(root: Path) -> list[str]:
    """The checkout's git identity as `-c` options for the tree's commit (§4.4): read where the
    checkout is, so an `includeIf "gitdir:…"` identity that does not reach the tree's path still
    authors the commit."""
    out: list[str] = []
    for key in ("user.name", "user.email"):
        with contextlib.suppress(Refused):
            v = _git(root, "config", key).stdout.strip()
            if v:
                out += ["-c", f"{key}={v}"]
    return out


class _Clock:
    """The press's one bound, shared by every git and forge call in it."""

    def __init__(self, bound: float = BOUND) -> None:
        self.end = time.monotonic() + bound

    def left(self, step: str) -> float:
        left = self.end - time.monotonic()
        if left <= 0:
            raise unreachable(f"{step}: the {BOUND:g} s bound ran out")
        return min(left, GIT_TIMEOUT)


def _why(cp: subprocess.CompletedProcess[str], what: str) -> str:
    lines = (cp.stderr or cp.stdout or "").strip().splitlines()
    return f"{what}: {lines[-1][:200] if lines else f'exit {cp.returncode}'}"


def tree_dir(root: Path) -> Path:
    """The host agent's own tree for the repo at `root`: `~/.shiftlead/boards/<repo>/tree` (§4.4)."""
    return paths.home() / "boards" / Path(root).name / "tree"


def _tree(root: Path, clock: _Clock) -> tuple[Path, str]:
    """Fetch origin's default branch and give the tree at its head: kept between presses, made as
    the rollback's tree is (§6 *A rollback*) when it is missing, and remade once when it cannot be
    reset. Raises the unreachable refusal when the fetch fails."""
    if _git(root, "rev-parse", "--show-toplevel").returncode != 0:
        raise Refused(f"{root} is not a git checkout")
    want = default_branch(root)
    if _git(root, "remote", "get-url", "origin").returncode != 0:
        raise unreachable(f"{root} has no origin")
    cp = _fetch(root, root, want, clock.left("git fetch"))
    if cp.returncode != 0:
        raise unreachable(_why(cp, "git fetch"))
    t = tree_dir(root)
    common = _common_dir(root)
    why = ""
    for _ in range(2):
        if not (t / ".git").exists() or _common_dir(t) != common:
            # missing, broken, or another clone's of the same name: this checkout's own, made afresh
            _drop_tree(root, t)
            t.parent.mkdir(parents=True, exist_ok=True)
            cp = _git(root, "worktree", "add", "-q", "--detach", str(t), f"origin/{want}", timeout=clock.left("tree"))
            if cp.returncode != 0:
                why = _why(cp, "git worktree add")
                continue
        cp = _git(t, "reset", "-q", "--hard", f"origin/{want}", timeout=clock.left("tree"))
        step = "git reset"
        if cp.returncode == 0:  # a write a crash cut short left its new files, which a reset keeps
            step = "git clean"
            cp = _git(t, "clean", "-fdq", timeout=clock.left("tree"))
        if cp.returncode == 0:
            return t, want
        why = _why(cp, step)
        _drop_tree(root, t)
    raise Refused(f"the board's own tree {t} cannot be made or reset ({why}): the edit was not made")


def _fetch(root: Path, at: Path, want: str, timeout: float) -> subprocess.CompletedProcess[str]:
    """`git fetch` of origin's `want` in `at` (the checkout `root` or its tree, one repository's refs), with the
    explicit refspec so `origin/<want>` moves even where `remote.origin.fetch` is narrowed, under the home's one
    fetch lock of `root` (`workorders.fetch_lock`, §4.4 *The ledger is read against origin*, TD-1471)."""
    with workorders.fetch_lock(root):
        return _git(at, "fetch", "-q", "origin", workorders.refspec(want), timeout=timeout)


def _common_dir(root: Path) -> str:
    cp = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return cp.stdout.strip() if cp.returncode == 0 else ""


def _drop_tree(root: Path, t: Path) -> None:
    if t.exists():
        _git(root, "worktree", "remove", "--force", str(t))
        if t.exists():
            shutil.rmtree(t, ignore_errors=True)
    _git(root, "worktree", "prune")


def _reset(t: Path, want: str) -> None:
    """The tree back at origin's head after a failure, the new files a write made included: what it held is never the
    next press's. `t` is only ever the host agent's own tree (`tree_dir`), which no one works in."""
    with contextlib.suppress(Refused):
        _git(t, "reset", "-q", "--hard", f"origin/{want}")
        _git(t, "clean", "-fdq")


def board_files(rel: Path | str) -> list[str]:
    """The paths a v3 board is under `rel` (the stub or the directory, ledgerboard v3.0, TD-1881), POSIX: the
    directory — its `README.md`, every open item file and `archive/<YYYY-MM>/` — and the stub beside it, what a
    write's commit stages whole (`git add -A`: a closing `done` moves an item's file into the archive)."""
    r = Path(rel).as_posix().rstrip("/")
    if r.endswith(".md"):
        return [r[:-3], r]
    return [r]


def _board(at: Path, rel: Path | str) -> ledgerboard.Board:
    """The board at `rel` under `at` (a checkout or the host agent's tree) as `load_board()` reads it (ledgerboard
    v3.0, TD-1881): through the stub into its directory, or a v2 file read-only."""
    return ledgerboard.load_board(Path(rel).as_posix(), *ledger_mod.fs_io(at))


def _text_ref(text: str) -> str:
    """The `board:<8 hex>` a v2 item's `text` keeps once split (ledgerboard v3.0's `key_id` of its `item_key`,
    TD-1881), or "" for none: a press sent with a v2 line's text still finds the item it was."""
    t = str(text or "").strip()
    if not t:
        return ""
    try:
        return workorders.PREFIX + ledgerboard.key_id(ledgerboard.item_key(f"- [ ] {t}"))
    except Exception:  # noqa: BLE001 — a text the key cannot take names no item
        return ""


def _by_ref(items: list[ledgerboard.BoardItem], ref: str) -> list[ledgerboard.BoardItem]:
    nonce = str(ref or "").removeprefix(workorders.PREFIX)
    return [it for it in items if nonce and it.id and it.id.endswith("-" + nonce)]


def _find(board: ledgerboard.Board, key: str = "", text: str = "") -> ledgerboard.BoardItem | None:
    """The open item the press is about (§4.4 *A board line's id*, TD-1881): with a `key` (`board:<8 hex>`), the
    open item whose id ends with its eight hex digits — of two, the one whose words are `text`, word for word —;
    else (or when no open item has it) the open item whose words are `text`, or whose v2 reference `text`
    derives (`_text_ref`). None when no open item is it."""
    want = " ".join(str(text or "").split())
    if key:
        got = _by_ref(board.items, key)
        same = [it for it in got if want and " ".join(it.words.split()) == want]
        if same or got:
            return (same or got)[0]
    if not want:
        return None
    same = [it for it in board.items if " ".join(it.words.split()) == want]
    if same:
        return same[0]
    derived = _by_ref(board.items, _text_ref(text))
    return derived[0] if derived else None


def _closed(board: ledgerboard.Board, key: str = "", text: str = "") -> ledgerboard.BoardItem | None:
    """The closed item `key` (else `text`'s v2 reference) names, when no open one does (contract 2, TD-1881)."""
    got = _by_ref(board.closed, key) or _by_ref(board.closed, _text_ref(text))
    return got[0] if got else None


def _none_open(board: ledgerboard.Board, key: str, text: str = "") -> Refused:
    """The refusal for a press whose item no open item of `board` is: closed, said so with its date; else the
    reader's *no line* for a `key`, the moved-item words for a text."""
    shut = _closed(board, key, text)
    if shut is not None:
        day = shut.closed[0].isoformat() if shut.closed and shut.closed[0] else "already"
        return Refused(f"{item_ref(shut)} was closed {day}: {MOVED}")
    return Refused(workorders.NO_LINE.format(ref=key) if key else MOVED)


def _gh(t: Path, clock: _Clock, step: str, *args: str) -> subprocess.CompletedProcess[str]:
    gh = shutil.which("gh")
    if gh is None:
        raise unreachable("gh is not installed")
    try:
        return subprocess.run(
            [gh, *args], cwd=str(t), capture_output=True, text=True, timeout=clock.left(step), check=False
        )
    except subprocess.TimeoutExpired:
        raise unreachable(f"{step} did not finish within the bound") from None
    except OSError as e:
        raise unreachable(f"gh could not be run: {e}") from None


STATUS_TIMEOUT = 5.0  # the home's own status gets no more of the press's clock than this (§4.4)
OWN_STATUS = "written by shiftlead, no tests run"  # never begins *passed*, so `precheck.py` never reuses it


def _own_status(root: Path, t: Path, base: str, sha: str, clock: _Clock) -> None:
    """Record `cadence/precheck` = success on the home's own commit `sha`, so a forge that requires the status takes
    the merge (§4.4 *The home's own change says so in the status*): only where the repo sets `precheck` at `base`,
    the head the tree was reset to. Whatever goes wrong is logged and stops nothing."""
    command, unread = cadence.precheck_command(root, base)
    if command is None:
        if unread:
            log.warning("no %s status on %s: %s", reports.PRECHECK_CONTEXT, sha[:7], unread)
        return
    step = f"gh api statuses/{sha[:7]}"
    try:
        cp = _gh(
            t,
            _Clock(min(STATUS_TIMEOUT, clock.left(step))),
            step,
            "api",
            "-X",
            "POST",
            f"repos/{{owner}}/{{repo}}/statuses/{sha}",
            "-f",
            "state=success",
            "-f",
            f"context={reports.PRECHECK_CONTEXT}",
            "-f",
            f"description={OWN_STATUS}",
        )
    except Refused as e:  # out of its seconds, or no `gh`: the merge is asked for all the same
        log.warning("no %s status on %s: %s", reports.PRECHECK_CONTEXT, sha[:7], e)
        return
    if cp.returncode != 0:
        log.warning("no %s status on %s: %s", reports.PRECHECK_CONTEXT, sha[:7], _why(cp, step))


def _land(  # noqa: C901 — TD-3722
    root: Path,
    t: Path,
    want: str,
    msg: str,
    clock: _Clock,
    still: Any,
    *,
    rel: str | None = None,
    body: str = PR_BODY,
    prefix: str = "board",
    also: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Commit the tree's board — its directory and stub whole (`board_files`, `git add -A`: an item file added,
    edited or moved into the archive, ledgerboard v3.0, TD-1881) — or the file at `rel` (a rank file, §4.4 *A move
    lands*), and the files `also` names beside it (a decide lift's ledger entries, TD-1375), and land them on
    `origin/<want>` by the one road the forge's rule allows (§4.4): a branch of the host agent's own, a PR
    it opens and squash-merges at once. A refused merge closes the PR and deletes the branch, and refuses
    the press as a moved line when `still()` — origin's board read again — no longer holds the item, else
    as unreachable."""
    base = _git(t, "rev-parse", "HEAD").stdout.strip()
    paths = [rel] if rel else [p for p in board_files(workorders.board_rel(root)) if (t / p).exists()]
    paths += [p for p in also if p not in paths]
    cp = _git(t, "add", "-A", "--", *paths, timeout=clock.left("git add"))
    if cp.returncode == 0:
        cp = _git(
            t,
            *_identity(root),
            "commit",
            "--quiet",
            "-m",
            msg,
            "--",
            *paths,
            timeout=clock.left("git commit"),
        )
    if cp.returncode != 0:
        _reset(t, want)
        raise Refused(f"the commit failed, and the board is as it was: {_why(cp, 'git commit')}")
    sha = _git(t, "rev-parse", "HEAD").stdout.strip()
    branch = f"{prefix}/{Path(root).name}/{datetime.now(UTC):%Y%m%d%H%M%S}-{sha[:7]}"
    pushed = False
    try:
        cp = _git(t, "push", "-q", "origin", f"HEAD:refs/heads/{branch}", timeout=clock.left("git push"), c_locale=True)
        if cp.returncode != 0:
            reason = _push_refusal(cp)
            raise unreachable(_why(cp, "git push")) if reason is None else refused_push(reason)
        pushed = True
        _own_status(root, t, base, sha, clock)
        cp = _gh(
            t,
            clock,
            "gh pr create",
            "pr",
            "create",
            "--base",
            want,
            "--head",
            branch,
            "--title",
            msg,
            "--body",
            body,
        )
        if cp.returncode != 0:
            raise unreachable(_why(cp, "gh pr create"))
        url = (cp.stdout or "").strip().splitlines()
        try:
            n = int(url[-1].rstrip("/").rsplit("/", 1)[1])
        except (IndexError, ValueError):
            raise unreachable(
                f"gh pr create: no pull request number in {url[-1][:120] if url else 'its output'!r}"
            ) from None
        try:
            cp = _gh(t, clock, "gh pr merge", "pr", "merge", str(n), "--squash")
        except Refused as e:  # timed out: it may have landed all the same, so it is read below
            cp = subprocess.CompletedProcess([], 1, "", str(e))
        if cp.returncode != 0:
            why = _why(cp, "gh pr merge")
            # a merge that failed after the forge took it (a timeout, an error on the reply) landed,
            # and a retried add must not write twice: the forge's own word on the PR first, since
            # origin's board may have changed elsewhere in the same moment; origin's board else
            state = _pr_state(t, n)
            landed = state == "MERGED"
            moved = shifted = False
            with contextlib.suppress(Refused):
                if not landed and _fetch(root, t, want, GIT_TIMEOUT).returncode == 0:
                    landed = _git(t, "diff", "--quiet", sha, f"origin/{want}", "--", *paths).returncode == 0
                    moved = not landed and not still()
                    # the forge's own word that it did not merge, and origin's board changed under it: never a
                    # retry on a forge that could not be asked (an add might write twice) or a move elsewhere
                    shifted = (
                        state in ("OPEN", "CLOSED")
                        and _git(t, "diff", "--quiet", base, f"origin/{want}", "--", *paths).returncode != 0
                    )
            if not landed:
                _gh_quiet(t, "pr", "close", str(n))
                if moved:
                    raise Refused(MOVED)
                # origin moved under the squash and the item still holds: a neighbouring line's change
                raise _Neighbour(str(unreachable(why))) if shifted else unreachable(why)
    except Refused:
        if pushed:
            _git_quiet(t, "push", "-q", "origin", "--delete", branch)
        _reset(t, want)
        raise
    _git_quiet(t, "push", "-q", "origin", "--delete", branch)  # a repo that auto-deletes has done it
    # the merge brought in (§4.4 *Every write the home lands is read at once*, TD-1471): checked, and `commit`
    # reported only from a fetch that moved the ref; one that failed is the re-read failing
    try:
        cp = _fetch(root, t, want, GIT_TIMEOUT)
        why = "" if cp.returncode == 0 else _why(cp, "git fetch")
    except Refused as e:
        why = str(e)
    head = _git(t, "rev-parse", f"origin/{want}").stdout.strip()
    _reset(t, want)
    if why or not head or head == base:
        why = why or f"origin/{want} did not move"
        return {"commit": "", "message": msg, "pr": n, "reread_error": f"{REREAD_FAILED} ({why})"}
    return {"commit": _git(t, "rev-parse", "--short", head).stdout.strip(), "message": msg, "pr": n}


def _pr_state(t: Path, n: int) -> str | None:
    """The forge's word on pull request `n` — `OPEN`, `CLOSED` or `MERGED` — or None when it cannot be
    asked."""
    gh = shutil.which("gh")
    if gh is None:
        return None
    try:
        cp = subprocess.run(
            [gh, "pr", "view", str(n), "--json", "state", "--jq", ".state"],
            cwd=str(t),
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    state = cp.stdout.strip()
    return state if cp.returncode == 0 and state in ("OPEN", "CLOSED", "MERGED") else None


def _git_quiet(t: Path, *args: str) -> None:
    with contextlib.suppress(Refused):
        _git(t, *args)


def _gh_quiet(t: Path, *args: str) -> None:
    gh = shutil.which("gh")
    if gh is None:
        return
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        subprocess.run([gh, *args], cwd=str(t), capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False)


@_by_repo_ids
def write_back(
    root: str | Path,
    line: int | None,
    text: str,
    action: str,
    due: str | None = None,
    *,
    reply: str = "",
    answer: str = "",
    key: str = "",
    why: str = "",
    on_decide: Callable[[str], None] | None = None,
    held: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Make one Snooze, Done, Reply or Decide on the board on origin's head and land it there (§4.4):
    in the host agent's own tree for the repo of the checkout `root`, which is never written.
    The item is named by `key`, its reference (`board:<8 hex>`, §4.4 *A board line's id*): the open item whose
    id ends with it (ledgerboard v3.0, TD-1881), else by `text` — the item's words, or a v2 line's text, whose
    reference the split item keeps — and refused in its own words when no open item is it (a closed one is said
    so). `line` is kept for its callers and read no more: a v3 board has no line numbers.
    Returns `{commit, message, pr, id, key, text, due}` — `commit` origin's head after the merge, `id` the item's,
    `key` its reference, `text` its words, `due` the date written; raises `Refused` with nothing changed on
    origin. A `snooze` sent with no date is the Inbox fold's *now* (§4.4 *Board write-back*, TD-1349): the host
    agent's own today, computed once here, is its `Hide until:` — the calendar its reader decides `hidden` by —
    and its commit subject's date. An item that already said so is answered as done with origin's head, no commit
    and no `pr`.
    A `reply` whose words fill a form on the found item (`reply_fills`, §4.4 *A Reply that fills a form decides*,
    TD-1698) is that form's decide, read here under the lock after the fetch: written and landed as a decide, by the
    person as its answerer, and answered with `decided`; `on_decide` is called with the filled answer when the
    reading so turns it (idempotent: a second reading calls it again).
    `held` maps each `board:<key>` a live session holds by an unexpired claim to its holder (`{id, name}`): a decide
    over an item marked Not clear is refused in case (b)'s words while its own key is held (TD-3455)."""
    root = Path(root)
    if action not in ACTIONS:
        raise Refused(f"unknown board action {action!r}: {' or '.join(ACTIONS)}")
    if why and action != "done":
        raise Refused(WHY_ON_DONE)
    if action == "snooze" and not due:
        due = _day("").isoformat()
    with tree_lock(root):
        clock = _Clock()
        return _twice(lambda: _write_back(root, text, action, due, reply, answer, clock, key, why, on_decide, held))


def _write_back(  # noqa: C901 — TD-3722
    root: Path,
    text: str,
    action: str,
    due: str | None,
    reply: str = "",
    answer: str = "",
    clock: _Clock | None = None,
    key: str = "",
    why: str = "",
    on_decide: Callable[[str], None] | None = None,
    held: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if key and not workorders.is_work_order(key):
        raise Refused(f"{key!r} is not a board line's id: board: and eight hex digits (design §4.4)")
    if not key and not str(text or "").strip():
        raise Refused(MOVED)
    clock = clock or _Clock()
    if shutil.which("gh") is None:
        raise unreachable("gh is not installed")
    t, want = _tree(root, clock)
    rel = workorders.board_rel(root)
    stub = t / rel
    old = _board(t, rel)
    if old.form == "file":  # the writer refuses a v2 board, in its own words (*split first*, TD-1881)
        _plan(lb_board.load_v3, str(stub))
    it = _find(old, key, text)
    if it is None:
        if (key or text) and _ahead(root, want, key, text):
            raise Refused(NOT_ON_ORIGIN)
        raise _none_open(old, key, text)
    # found by its id, the item's own words are its words now — a snooze or a reply since the page drew it
    # changes the file and never the id (§4.4 *A board line's id*)
    text = it.words
    decided = None
    if action == "reply" and (decided := reply_fills(it, reply)):
        # the Reply fills a form: it is that form's decide, in this same write (§4.4 *A Reply that fills a form
        # decides*, TD-1698) — the person its answerer, the lift and the decide's subject, no reply trail
        action, answer, reply = "decide", decided, ""
        if on_decide is not None:
            on_decide(decided)
    by = author(root) if action == "reply" else ""
    reply = " ".join(str(reply or "").split())  # a reply typed over several lines is one Log line (§4.4, TD-142)
    # ShiftLead's own checks first (a closed item, a decide on a decided item, its kind), then ledgerboard's
    edit_item(it, action, due, reply=reply, by=by, answer=answer, why=why, holder=(held or {}).get(item_ref(it)))
    lifts = None
    only = False
    if action == "decide":
        by = answerer(root, old) or ""
        lifts = _lift_ledger(t, it)
        # Have a session do it and Not clear (TD-1853) write the board half alone, never the decide lift, whatever the
        # Context names, so the item stays open (§4.4 *Decide*, TD-1624): the ledger passed with `board_only`
        only = (session_do(it, answer) or not_clear(it, answer)) and lifts is not None
    plan = _plan(
        lb_board.plan_edit, str(stub), action, it.id,
        to=due if action in ("snooze", "due") else None, answer=answer or None, text=reply or None,
        by=by or None, tool=TOOL, ledger=lifts, board_only=only, why=why or None,
        own_words=action == "decide",  # the person's press: taken whether the item offers it or not (§4.4 *Decide*)
    )  # fmt: skip
    msg = message(text, action, due, id=it.id or "", answer=answer, session=it.session or "")
    found = {"id": it.id, "key": item_ref(it), "text": text, "due": due}
    if plan.info.get("left_open"):
        # ledgerboard v2.7: a board-only decide whose lifting answer leaves a listed entry still carrying the gate
        # writes nothing, and says which (its TD-067 *Consumers*): nothing is landed, and the press is answered
        # with what it left open, never as a plain done (TD-1709)
        head = _git(t, "rev-parse", "--short", f"origin/{want}").stdout.strip()
        _reset(t, want)
        gate = ledgerboard._item_gate(it)[1]
        return {"commit": head, "message": msg, **found, "left_open": list(plan.info["left_open"]), "gate": gate,
                **({"decided": decided} if decided else {})}  # fmt: skip
    if all(v is not None and _same(Path(p), v) for p, v in plan.changes.items()):
        # the edit changed nothing — a *now* whose date the item already holds (the day turned under an open
        # page, so it was no longer hidden): nothing is landed, and the press is answered as done (TD-1349)
        head = _git(t, "rev-parse", "--short", f"origin/{want}").stdout.strip()
        _reset(t, want)
        return {"commit": head, "message": msg, **found, **({"decided": decided} if decided else {})}
    _apply(plan)
    under = [(t / p).resolve() for p in board_files(rel)]
    also = sorted(
        os.path.relpath(p, t)
        for p in plan.changes
        if not any(Path(p).resolve() == u or Path(p).resolve().is_relative_to(u) for u in under)
    )
    open_file = f"{board_files(rel)[0]}/{it.path}"

    def still() -> bool:
        # origin's board still holds the item open: its file is where the press found it (TD-1881)
        return _git(t, "cat-file", "-e", f"origin/{want}:{open_file}").returncode == 0

    landed = _land(root, t, want, msg, clock, still, also=also)
    return {
        **landed, **found,
        **({"entries": plan.info["entries"]} if also else {}), **({"decided": decided} if decided else {}),
    }  # fmt: skip


# -- the director's delegated answer (design §4.9b *Acting by delegation*, *`decide`*, §4.4 *A delegated answer*,
# TD-3131): the refusals the host agent names on the item, in the order §4.7 lists them
NOT_A_DECIDE = "not a decide"
ALREADY_DECIDED = "already decided"
HIDDEN_UNTIL = "hidden until {date}"
YOU_REPLIED = "you replied"
NOT_OFFERED = "not an offered answer"
A_FORM = "a form needs your words"
FOR_WHOM = "for whom: {names}"
GO = "Go"  # the decide lift's answer, where a gated item offers none
NOT_DIRECTOR = "not the director: ao board decide is the director seat's alone (design §4.9b *Acting by delegation*)"
DECIDE_NOT_DELEGATED = (
    "decide not delegated: the Director card's delegate has no decide (design §4.9b *Acting by delegation*)"
)
NO_BOARD = "no board"


def _norm(text: str) -> str:
    return " ".join(str(text or "").split())


def persons_reply(item: ledgerboard.BoardItem, people: Iterable[str]) -> bool:
    """Whether the item carries a reply of the person's (§4.9b *`decide`*: a reply means the person is answering it):
    a Log line signed by a name on the board's `People:` — whole, its first word, or its words joined by `-`, case
    folded, as `answerer` reads the checkout's git name — or by *the person*, a reply with no git name."""
    on = {p.casefold() for p in people}
    for by, _, _ in item.replies:
        words = str(by or "").split()
        forms = {" ".join(words).casefold(), "-".join(words).casefold(), (words[0] if words else "").casefold()}
        if forms & on or " ".join(words).casefold() == "the person":
            return True
    return False


def delegated_answer(item: ledgerboard.BoardItem, answer: str) -> str:
    """The answer a delegate writes on `item` (§4.9b *`decide`*): one of its own `Answers:` word for word, as offered,
    or `Go` where a gated item offers none — never a form, whose words are the person's. Refused *a form needs your
    words* for a form's label or its fill, *not an offered answer* for anything else."""
    said = _norm(answer)
    own = list(item.answers)
    forms = [a for a in own if ledgerboard.is_form(a)]
    if any(said == _norm(a) for a in forms):
        raise Refused(A_FORM)
    try:
        filled = ledgerboard.fill_form(said, own) if forms else None
    except ledgerboard.Refused:
        filled = said  # a form's head with no words is a form's press all the same
    if filled is not None:
        raise Refused(A_FORM)
    got = next((a for a in own if _norm(a) == said), None)
    if got is not None:
        return got
    ref, gate = ledgerboard._item_gate(item)
    if not own and ref is not None and gate is not None and said.casefold() == GO.casefold():
        return GO
    raise Refused(NOT_OFFERED)


def delegated_person(board: ledgerboard.Board, item: ledgerboard.BoardItem, delegate: str) -> str:
    """Whom the delegate answers for (§4.9b *`decide`*): the person its one grant on the board names; where it holds
    grants for several, the item's gate's person (`decision (<person>)`), refused *for whom: <names>* where the item
    has no such gate. With no grant of its own, the gate's person, else the board's first `People:` name, so that
    ledgerboard's own rule says why."""
    want = _norm(delegate).casefold()
    grants = ledgerboard.board_delegates(board) or []
    names = list(dict.fromkeys(p for d, p, _ in grants if p is not None and d.casefold() == want))
    gate = ledgerboard.CONTEXT_GATE_RE.search(item.context or "")
    if len(names) == 1:
        return names[0]
    if len(names) > 1:
        if gate is None:
            raise Refused(FOR_WHOM.format(names=", ".join(names)))
        return next((n for n in names if n.casefold() == gate.group("person").casefold()), gate.group("person"))
    if gate is not None:
        return gate.group("person")
    people = ledgerboard.board_people(board) or []
    return people[0] if people else "person"


@_by_repo_ids
def delegated_decide(root: str | Path, key: str, answer: str, delegate: str, *, today: str = "") -> dict[str, Any]:
    """The director's delegated answer (design §4.9b *Acting by delegation*, *`decide`*, §4.4 *A delegated answer*,
    TD-3131): the open item whose reference is `key` found on origin's head as the write-back finds it, refused, in
    §4.7's order, where none is (*no line board:<key> …*), where it is no `decide` (*not a decide*), carries
    `Decided:` (*already decided*), is hidden by a `Hide until:` still ahead (*hidden until <date>*) or carries the
    person's reply (*you replied*), where `answer` is not one of its offers (*not an offered answer*) or is a form (*a
    form needs your words*), and where the delegate holds grants for several people and the item has no gate to
    choose (*for whom: <names>*); then the write-back's decide, `plan_edit` with `by` the person and `delegate`
    `delegate`, run in the host agent's own tree with the tree's ledger, so a gated item is the decide lift, whose own
    refusals (`delegate_problem()`'s rules) come back verbatim; committed `shiftlead: decide <id> <head>: <answer>
    (session <delegate>)` and landed by the write-back's own PR. Returns what `write_back` does, with `person`,
    `scope` and `answer`."""
    root = Path(root)
    if not workorders.is_work_order(str(key or "")):
        raise Refused(f"{key!r} is not a board line's id: board: and eight hex digits (design §4.4)")
    delegate = _norm(delegate)
    if not delegate:
        raise Refused("a delegated answer names its delegate (design §4.4 *A delegated answer*)")
    with tree_lock(root):
        clock = _Clock()
        return _twice(lambda: _delegated_decide(root, str(key), answer, delegate, today, clock))


def _delegated_decide(root: Path, key: str, answer: str, delegate: str, today: str, clock: _Clock) -> dict[str, Any]:
    if shutil.which("gh") is None:
        raise unreachable("gh is not installed")
    t, want = _tree(root, clock)
    rel = workorders.board_rel(root)
    stub = t / rel
    old = _board(t, rel)
    if old.form == "file":  # the writer refuses a v2 board, in its own words (*split first*, TD-1881)
        _plan(lb_board.load_v3, str(stub))
    it = _find(old, key)
    if it is None:
        if _ahead(root, want, key, ""):
            raise Refused(NOT_ON_ORIGIN)
        raise _none_open(old, key)
    day = _day(today)
    if (it.kind or "").lower() != "decide":
        raise Refused(NOT_A_DECIDE)
    if it.decided is not None:
        raise Refused(ALREADY_DECIDED)
    if it.hidden(day):
        raise Refused(HIDDEN_UNTIL.format(date=it.hide_until.isoformat() if it.hide_until else ""))
    if persons_reply(it, ledgerboard.board_people(old) or []):
        raise Refused(YOU_REPLIED)
    said = delegated_answer(it, answer)
    person = delegated_person(old, it, delegate)
    plan = _plan(
        lb_board.plan_edit, str(stub), "decide", it.id, answer=said, by=person, delegate=delegate, tool=TOOL,
        ledger=_lift_ledger(t, it), today=day,
    )  # fmt: skip
    msg = message(it.words, "decide", id=it.id or "", answer=said, session=delegate)
    found = {"id": it.id, "key": item_ref(it), "text": it.words, "person": person, "scope": it.scope, "answer": said}
    _apply(plan)
    under = [(t / p).resolve() for p in board_files(rel)]
    also = sorted(
        os.path.relpath(p, t)
        for p in plan.changes
        if not any(Path(p).resolve() == u or Path(p).resolve().is_relative_to(u) for u in under)
    )
    open_file = f"{board_files(rel)[0]}/{it.path}"

    def still() -> bool:
        return _git(t, "cat-file", "-e", f"origin/{want}:{open_file}").returncode == 0

    landed = _land(root, t, want, msg, clock, still, also=also)
    return {**landed, **found, **({"entries": plan.info["entries"]} if also else {})}


def _same(path: Path, text: str) -> bool:
    try:
        return path.read_text(encoding="utf-8") == text
    except OSError:
        return False


@_by_repo_ids
def find_line(root: str | Path, line: int | None, key: str) -> dict[str, Any]:
    """**`board_find`** (§4.5 screen 12 *Three verbs: Have a session do it*, TD-1660): the open item whose
    reference is `key` (`board:<8 hex>`, §4.4 *A board line's id*: its id ends with them, ledgerboard v3.0,
    TD-1881), found on origin's head as the write-back finds it, under the board's write lock held for the find
    alone, and read with ledgerboard's `load_board`. Refused unless it is open, undecided, of kind `act`, without
    `Answers:`, not marked for the person, and names a `Doer:`; whatever the page sent. `line` is kept for its
    callers and read no more. Returns `{doer, text, context, session, due, context_refs, refs, key, id}`: `doer`
    the field's value as written, `text` the item's words (`own_text`), `context` the detail block's Context bullet
    without its label ("" where none), `session` the item's session (None where it names none), `due` its `Due:`,
    `context_refs` every ref of its `Context:` as written, `refs` its entry refs (`TD-n`, `<repo>#TD-n`), the
    item's reference as `key` and its id as `id`."""
    return _find_line(root, line, key)


def _find_line(root: str | Path, line: int | None, key: str) -> dict[str, Any]:  # noqa: C901 — TD-3722
    root = Path(root)
    if not workorders.is_work_order(str(key or "")):
        raise Refused(f"{key!r} is not a board line's id: board: and eight hex digits (design §4.4)")
    with tree_lock(root):
        clock = _Clock()
        t, _ = _tree(root, clock)
        b = _board(t, workorders.board_rel(root))
        item = _find(b, key)
    if item is None:
        raise _none_open(b, key)
    if item.decided is not None:
        raise Refused("this item is already decided: Reply says more to its session, Done closes it")
    if item.kind != "act":
        raise Refused(NOT_ACTS_ANSWER)
    if item.answers:
        raise Refused(NOT_ACTS_ANSWER)
    if marked_for_person(item):
        raise Refused(MARKED)
    if item.doer is None:
        raise Refused(NO_DOER)
    context = ""
    for i, ln in enumerate(item.detail):
        m = re.match(r"^-\s+\*\*Context:\*\*\s*", ln)
        if m is None:
            continue
        words = [ln[m.end() :].strip()]
        for more in item.detail[i + 1 :]:
            if not more.startswith(" "):
                break
            words.append(more.strip().removeprefix("- ").strip())
        context = " ".join(w for w in words if w)
        break
    every = ledgerboard.context_refs(item.context or "")
    return {
        "doer": item.doer[2],
        "text": own_text(item),
        "context": context,
        "session": item.session,
        "due": item.due.isoformat() if item.due else None,
        "context_refs": every,
        "refs": [r for r in every if not r.startswith(("PR #", "branch "))],
        "key": item_ref(item),
        "id": item.id,
    }


def _lift_ledger(t: Path, item: ledgerboard.BoardItem) -> str | None:
    """The ledger a decide on `item` writes beside its board item (§4.4 *Board write-back*, TD-1375):
    the tree's ledger, where the item's Context names one of this repo's entries and one gate — ledgerboard
    v2.4's decide lift, which lifts the gate on a lifting answer, or logs *kept waiting*, in the same write as
    the board item — else None, a decide on the board alone. A v1 ledger is passed as it is, and ledgerboard
    refuses the lift there in its own words."""
    ref, gate = ledgerboard._item_gate(item)
    if ref is None or gate is None or "#" in ref:
        return None
    return str(t / ledger_mod.ledger_path(t))


def _ahead(root: Path, want: str, key: str, text: str) -> bool:
    """Whether the checkout holds the item where origin does not because the checkout's board is
    *ahead* — an uncommitted edit, or a board commit origin lacks — rather than behind: a checkout
    that has not pulled still shows an item origin has since done or replied to, which is a moved
    item, not an unpushed one. Read through `load_board()` (TD-1881); the board's every file is looked at."""
    rel = workorders.board_rel(root)
    if _find(_board(root, rel), key, text) is None:
        return False
    files = [p for p in board_files(rel) if (root / p).exists()]
    if not files:
        return False
    if _git(root, "status", "--porcelain", "--", *files).stdout.strip():
        return True
    last = _git(root, "log", "-1", "--format=%H", "--", *files).stdout.strip()
    return bool(last) and _git(root, "merge-base", "--is-ancestor", last, f"origin/{want}").returncode != 0


def item_file(
    text: str, due: str, today: str, session: str | None, host: str | None, context: str | None, kind: str | None = None
) -> str:
    """The item file *Put on the board* writes (design §4.5a): ledgerboard v3.0's `item_file` (TD-1881; v2's
    `item_line`) — `## <text>`, then its `Kind` where given, `Added: <today>`, its `Session` (`<name> on <host>`) where
    there is one, its `Context` and its `Due`. Refused for text that is empty or more than one line."""
    try:
        return ledgerboard.item_file(text, due or None, today, session, host, context, kind=kind)
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None


def add(
    root: str | Path,
    text: str,
    due: str,
    *,
    session: str | None = None,
    host: str | None = None,
    context: str | None = None,
    today: str | None = None,
    answer: str | None = None,
    kind: str | None = None,
) -> dict[str, Any]:
    """**Put on the board** (design §4.4, the write-back's first add; TD-140): one new item file (ledgerboard
    v3.0's `plan_add`, its id drawn, TD-1881) on the board on origin's head for the checkout `root`'s repo,
    committed in the host agent's own tree as ledgerboard's `shiftlead: append <id> <head> (session <name>)` and
    landed by its own PR, as an edit is; the checkout is never written. Refused on the same conditions as an
    edit, touching nothing on origin; a v2 board is refused by the writer, in its words (*split first*). Returns
    `{commit, message, pr, id, key}` — the new item's id and its reference.

    With `answer`, the **second add** (§4.4, §4.10 *A question about a reference outlives its asker*,
    TD-216): `text` is the orphaned question's first paragraph and the person's answer is the item's first
    Log line (`- <date>: <name>: <answer>`), committed by the same `append`.

    With `kind`, the item's `Kind`: `act` for a director's *File it* in a repo with no question seat (§4.9b *A gap
    becomes a File this? question*, TD-1937)."""
    root = Path(root)
    today = today or date.today().isoformat()
    by = None
    if answer is not None:
        reply_tail(answer, "x", today)  # an empty answer is refused in our words, before the tree is touched
        by = author(root)
    # the file first, so words the board refuses refuse the press before origin is fetched
    item_file(text, due, today, session, host, context, kind)
    return _insert(
        root,
        lambda stub: _plan(
            lb_board.plan_add,
            str(stub),
            text,
            due=due or None,
            context=context,
            kind=kind,
            session=session,
            host=host,
            said=answer,
            by=by,
            today=today,
            tool=TOOL,
        ),  # fmt: skip
        # the subject is the item's words without the answer: a person's words stay on the board
        lambda p: message(text, "append", id=p.info["id"], session=session or ""),
    )


def decided_file(title: str, ref: str, answers: list[str], default: int | None, words: str, today: str) -> str:
    """The item file the person's answer to a ledger entry writes (design §4.5 screen 6 *The ledger's
    entries that wait on you*, TD-565): ledgerboard v3.0's `decided_file` (TD-1881; v2's `decided_line`), a
    decided `decide` item, its `Context` the ref, `Due` today, its `Answers:` the entry's with `(default)` on the
    one marked and `Decided: <today> — <words>` — so it is a work order at once (§4.4, §6 rule 6). Refused for
    empty words, a value of more than one line, or a file the board's reader would not read back."""
    try:
        return ledgerboard.decided_file(title, ref, answers, default, words, today)
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None


def add_decided(
    root: str | Path,
    title: str,
    ref: str,
    answers: list[str],
    default: int | None,
    words: str,
    today: str,
    session: str = "",
) -> dict[str, Any]:
    """The third add (design §4.4 *Board write-back*, TD-565): the decided item `decided_file` gives for
    these fields, written by ledgerboard's `plan_add` (its `decided`, who answered as `answerer` says) on the
    board on origin's head, by the second add's road, committed by the same `append` — its session *n/a*, the
    person's, or `session`'s name for a road a person's session pressed (§4.8 *A person's session passes one of
    them*, TD-1117). Returns `{commit, message, pr, id, key}`."""
    root = Path(root)
    decided_file(title, ref, answers, default, words, today)  # refused in our words before origin
    head = " ".join(str(title or "").split()) or ref

    def plan(stub: Path) -> lb_board.Plan:
        b = ledgerboard.load_board(str(stub), lb_board.fs_ls, lb_board.fs_read)
        return _plan(
            lb_board.plan_add, str(stub), title, context=ref, answers=list(answers), default=default,
            decided=words, by=answerer(root, b), today=today, tool=TOOL,
        )  # fmt: skip

    return _insert(root, plan, lambda p: message(head, "append", id=p.info["id"], session=session))


def add_gate_decided(
    root: str | Path, tid: str, title: str, ask: str, said: str, today: str, person: str = ledger_mod.PERSON_OWNER
) -> dict[str, Any]:
    """The gate's own pair pressed (design §4.5 screen 6 *The ledger's entries that wait on you*, TD-2172, built by
    TD-2186): the gate sweep's own line for `tid`'s `decision (<person>)` (ledgerboard's `_sweep_item`, *uncovered*:
    `Context: TD-n decision (<person>)`, `Answers: Go | Not yet`, no default, `Go` its lift, the `ask` its words),
    written by `plan_add` open and undecided, then decided `said` by `plan_edit` on the same tree with the repo's
    ledger — the two-file decide lift (§4.4 *Board write-back*), never `board_only`: a `Go` lifts the gate, a
    `Not yet` closes the line `— kept waiting.` and logs it on the entry — both landed in one commit, as an edit is.
    `plan_add(decided=…)` takes no lift, so the line is added and then decided.
    Returns `{commit, message, pr, id, key, decided}`."""
    root = Path(root)
    gate = f"decision ({person})"
    item = ledgerboard._sweep_item("uncovered", tid, tid, gate, ask=ask, title=title)
    lifts = [a for a in ledgerboard.SWEEP_DECISION_ANSWERS if not ledgerboard.waiting_only(a)]
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")

        def press() -> dict[str, Any]:
            t, want = _tree(root, clock)
            rel = workorders.board_rel(root)
            stub = t / rel
            p = _plan(
                lb_board.plan_add, str(stub), item["text"], due=today, context=item["context"], kind=item["kind"],
                answers=item["answers"], default=item["default"], detail=item["detail"], lifts=lifts, today=today,
                tool=TOOL,
            )  # fmt: skip
            _apply(p)
            new = str(p.info["id"])
            b = _board(t, rel)
            it = _find(b, workorders.PREFIX + new[-8:])
            if it is None:  # the add was just written: only a writer that read it back otherwise gets here
                _reset(t, want)
                raise Refused(MOVED)
            q = _plan(
                lb_board.plan_edit, str(stub), "decide", it.id, answer=said, by=answerer(root, b) or None,
                today=today, tool=TOOL, ledger=_lift_ledger(t, it), own_words=True,  # the person's press
            )  # fmt: skip
            _apply(q)
            under = [(t / x).resolve() for x in board_files(rel)]
            also = sorted(
                os.path.relpath(x, t)
                for x in q.changes
                if not any(Path(x).resolve() == u or Path(x).resolve().is_relative_to(u) for u in under)
            )
            msg = message(it.words, "decide", id=new, answer=said)
            landed = _land(root, t, want, msg, clock, lambda: True, also=also)
            return {**landed, "id": new, "key": workorders.PREFIX + new[-8:], "decided": said}

        return _twice(press)


def _insert(root: Path, plan: Any, msg: Callable[[lb_board.Plan], str]) -> dict[str, Any]:
    """An add's press: `plan(stub)` — ledgerboard's `plan_add` on the board whose stub is `stub` in the host
    agent's own tree, reset to origin's head — written there, committed under `msg(plan)` (the subject carries
    the drawn id, TD-1881) and landed by its own PR as an edit is."""
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")

        def press() -> dict[str, Any]:
            t, want = _tree(root, clock)
            p = plan(t / workorders.board_rel(root))
            subject = msg(p)
            _apply(p)
            new = str(p.info["id"])
            # an add moves no item, so a refused merge is never a moved one: unreachable, or made once more
            landed = _land(root, t, want, subject, clock, lambda: True)
            return {**landed, "id": new, "key": workorders.PREFIX + new[-8:]}

        return _twice(press)


# -- Lift the hold is a lift on the press (design §4.4 *Board write-back*, TD-1829, built by TD-1831) -----------

LIFT_BODY = (
    "shiftlead's lift on the press: the person's Lift the hold lifts `decision (<p>)` on one entry (design §4.4 "
    "*Board write-back*: *Lift the hold is a lift on the press*)."
)
# the why a covering decided item is closed with (`Closed: … — lifted.`, ledgerboard's `_lifted_close`)
LIFTED = "lifted"


def only_lifts(p: str) -> str:
    return f"only {p} lifts {p}'s hold"


def _held_words(key: str, holder: dict[str, Any]) -> str:
    name = str(holder.get("name") or holder.get("id") or "a session")
    return f"{key} is being acted on by {name}: lift the hold once it lands, or tell {name}"


def _person_gate(text: str) -> str | None:
    """The `decision (<p>)` the open entry `text` carries for the home's person, as it spells it, else None."""
    ents = ledgerboard.entries(text)
    if not ents or ledgerboard.first_word(ents[0]["fields"].get("status")) in ledgerboard.ARCHIVED_WORDS:
        return None
    for g in ledgerboard.gate_items(ledgerboard.parse_gates(ents[0]["blocked_raw"])):
        m = ledgerboard.GATE_DECISION_RE.match(g)
        if m and m.group("who").strip().lower() == ledger_mod.PERSON_OWNER:
            return g
    return None


def builds_changed(tid: str) -> str:
    """**Go now**'s refusal where the design's held builds changed since the page was read (§4.4 *Go now lifts the
    design and its builds*, TD-2027)."""
    return f"{tid}'s builds changed: read the card again"


def _lists_other(it: ledgerboard.BoardItem, tid: str | Iterable[str], gate: str, led: Any) -> bool:
    """Whether a covering item lists another entry that still carries the gate (§4.4 *The suffix*): its `Context:`
    entry (the parent, where it covers through `Part of`) or a `Parts:` id — a bare id, this repo's, never a
    `<repo>#TD-n` — open in the tree's ledger, not the pressed entry, carrying the same gate. `tid` is the pressed
    entry, or the set a **Go now** lifts (TD-2027): an entry of the set is never *another*."""
    want = {ledgerboard._num(x) for x in ([tid] if isinstance(tid, str) else tid)}
    ref, _ = ledgerboard._item_gate(it)
    for x in [ref, *it.parts]:
        if not x or "#" in x:
            continue
        try:
            if ledgerboard._num(x) in want:
                continue
            path, archived = led.entry_file(_typed_tid(x))
        except (ledgerboard.Refused, ValueError):
            continue
        if not archived and ledgerboard._carried(led.read(path), gate) is not None:
            return True
    return False


@_by_repo_ids
def lift_on_press(
    root: str | Path,
    id: str,
    answer: str = "go ahead",
    held: dict[str, dict[str, Any]] | None = None,
    entry_holder: dict[str, Any] | None = None,
    builds: Iterable[str] = (),
) -> dict[str, Any]:
    """**Lift the hold** (design §4.4 *Board write-back*: *Lift the hold is a lift on the press*, TD-1829): the
    entry `id`'s `decision (<p>)` (`<p>` the home's person) lifted by ledgerboard's `plan_lift`, `answer` its Log's
    answer (*go ahead* from the press, the picked label from §4.10's lifting answer), and any covering decided
    item closed `— lifted.` beside it, in one commit of the host agent's tree on origin's head, landed by its own
    PR as every press's — subject and title `shiftlead: lift decision (<p>) on TD-n (session n/a)`. No work order
    is written. `held` maps each `board:<key>` a live session holds to its holder (`{id, name}`), and
    `entry_holder` is the pressed entry's, read in case (b) alone (on a set, a claim on any entry of it).

    `builds` is a design's held builds as the home read them (bare `TD-n`, key order): **Go now** (§4.4 *Go now lifts
    the design and its builds*, TD-2027) lifts the design's gate and each build's in the one commit, each by
    `plan_lift` with the same answer, every entry read again at origin's head (a build archived or ungated there
    raises `BuildsChanged`, nothing written), the cases read once over the set, the suffix per entry, the subject
    `shiftlead: lift decision (<p>) on TD-n and its builds TD-a, TD-b (session n/a)`.

    Returns `{gone: true}` (nothing written) where the entry is archived or no longer carries the gate, else
    `{lifted: true, commit, message, pr, suffix}`; raises `Refused` in its words — *only <p> lifts <p>'s hold*,
    case (d)'s *TD-n's hold is asked on board:<key>: answer it there*, case (b)'s holder, or ledgerboard's own."""
    root = Path(root)
    try:
        tid = _typed_tid(id)
        bids = [_typed_tid(b) for b in builds or ()]
    except ledgerboard.Refused as e:
        raise Refused(str(e)) from None
    bids = [b for b in dict.fromkeys(bids) if b != tid]
    if shutil.which("gh") is None:
        raise unreachable("gh is not installed")
    with tree_lock(root):
        clock = _Clock()
        return _twice(lambda: _lift_on_press(root, tid, answer, dict(held or {}), entry_holder, clock, bids))


def _typed_tid(tid: Any) -> str:
    """A typed id at the ledger's width, whatever its prefix: which prefixes the ledger lists is said by the read of
    the entry's file (§4.4 *An entry's id carries its repo's short name*)."""
    got = str(tid or "").upper()
    return lb_ledger.tid_of(got, (got.partition("-")[0], ledgerboard.TD_PREFIX))


def _lift_on_press(  # noqa: C901 — TD-3722
    root: Path,
    tid: str,
    answer: str,
    held: dict[str, dict[str, Any]],
    entry_holder: dict[str, Any] | None,
    clock: _Clock,
    builds: list[str] | None = None,
) -> dict[str, Any]:
    builds = list(builds or ())
    t, want = _tree(root, clock)
    try:
        led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
    except ledgerboard.Refused as e:
        _reset(t, want)
        raise Refused(str(e)) from None

    def gone() -> dict[str, Any]:
        _reset(t, want)
        return {"gone": True}

    try:
        path, archived = led.entry_file(tid)
    except ledgerboard.Refused:
        return gone()
    text = led.read(path) or ""
    gate = None if archived else _person_gate(text)
    if gate is None:
        return gone()
    sets: list[tuple[str, str, str, str]] = [(tid, path, text, gate)]  # (id, file, text, gate), the design first
    for b in builds:  # each held build read again at origin's head (§4.4 *Go now lifts the design and its builds*)
        try:
            bpath, barch = led.entry_file(b)
        except ledgerboard.Refused:
            bpath, barch = "", True
        btext = "" if barch else (led.read(bpath) or "")
        bgate = _person_gate(btext) if btext else None
        if bgate is None:
            _reset(t, want)
            raise BuildsChanged(builds_changed(tid))
        sets.append((b, bpath, btext, bgate))
    tids = [x[0] for x in sets]
    p = ledgerboard.GATE_DECISION_RE.match(gate).group("who").strip()
    rel = workorders.board_rel(root)
    stub = t / rel
    b = _board(t, rel)
    try:
        by = lb_board.who_answered(b, answerer(root, b))
    except ledgerboard.Refused as e:
        _reset(t, want)
        raise Refused(str(e)) from None
    if by.lower() != p.lower():
        _reset(t, want)
        raise Refused(only_lifts(p))
    url = _git(root, "remote", "get-url", "origin").stdout.strip()
    repo = ledgerboard.origin_path(url) or root.name
    each: dict[str, list[tuple[Any, str]]] = {}  # the items covering each entry of the set
    cov: list[tuple[Any, str]] = []  # read once over the set: an item covering two entries is one item
    try:
        for x, _xp, xtext, xgate in sets:
            got = [
                (it, state) for _, it, state in ledgerboard.covers(xtext, xgate, [(url, root.name, b)], repo)
                if state in ("open", "decided")
            ]  # fmt: skip
            each[x] = got
            cov += [(it, st) for it, st in got if not any(it is y for y, _ in cov)]
    except ledgerboard.Refused as e:
        _reset(t, want)
        raise Refused(str(e)) from None
    shared = [it for it, _ in cov if _lists_other(it, tids, gate, led)]
    alone = [(it, s) for it, s in cov if not any(it is x for x in shared)]
    asked = [it for it, s in alone if s == "open"]
    if asked:  # (d)
        _reset(t, want)
        raise Refused(f"{tid}'s hold is asked on {item_ref(asked[0])}: answer it there")
    closes = [it for it, s in alone if s == "decided"]
    if closes:  # (b)
        for it in closes:
            if (h := held.get(item_ref(it))) is not None:
                _reset(t, want)
                raise Refused(_held_words(item_ref(it), h))
        # a claim on the entry is not counted where every such item's `Decided:` is Not clear's: it answers nothing,
        # and the session rewriting a stage's question holds the entry alone (§4.9c, TD-3455)
        if entry_holder is not None and not all(it.decided and said_not_clear(it.decided[0]) for it in closes):
            _reset(t, want)
            raise Refused(_held_words(item_ref(closes[0]), entry_holder))

    def suffix_of(x: str) -> str | None:
        # per entry, as ledgerboard's tripwire reads each lifted entry against the board
        mine = [it for it, _ in each.get(x) or ()]
        if any(any(it is c for c in closes) for it in mine):
            return None  # (b)
        if any(any(it is c for c in shared) for it in mine):
            return "shared board item left open"  # (c)
        return "no board item"  # (a)

    suffixes = {x: suffix_of(x) for x in tids}
    try:
        for x, _xp, _xt, xgate in sets:
            plan = _plan(lb_ledger.plan_lift, led, x, xgate, by, answer=answer, suffix=suffixes[x])
            lb_ledger.apply(plan)
    except OSError as e:
        _reset(t, want)
        raise Refused(f"the ledger could not be written, and is as it was: {e}") from None
    except Refused:
        _reset(t, want)
        raise
    try:
        for it in closes:
            _apply(_plan(lb_board.plan_edit, str(stub), "done", it.id, why=LIFTED, tool=TOOL))
    except Refused:
        _reset(t, want)  # the ledger's half is written already: the tree goes back whole
        raise
    names = f"{tid} and its builds {', '.join(builds)}" if builds else tid
    msg = f"{TOOL}: lift decision ({p}) on {names} (session n/a)"
    rels = [os.path.relpath(xp, t) for _x, xp, _xt, _xg in sets]

    def still() -> bool:
        # origin's ledger still holds every entry of the set open where the press found it
        return all(_git(t, "cat-file", "-e", f"origin/{want}:{r}").returncode == 0 for r in rels)

    landed = _land(root, t, want, msg, clock, still, body=LIFT_BODY, also=rels)
    return {
        **landed,
        "lifted": True,
        "suffix": suffixes[tid] or "",
        "closed": [item_ref(it) for it in closes],
        **({"builds": list(builds)} if builds else {}),
    }


# -- A move to the person is the entry's decision (design §4.9c, §4.4 *The stage record*, TD-2048) -------------

ASK_BODY = (
    "shiftlead's move to the person: one entry's `decision (<p>)` gate, its Ask and lifting Answers, and the decide "
    "item the gate sweep would file for it (design §4.9c *A move to the person is the entry's decision*)."
)


ASKED_MARK = "asked by the stage record: "  # the Log note naming a question the home wrote (§4.9c)
ASKED_RE = re.compile(r"asked by the stage record: (\S+)")
DIGEST_RE = re.compile(r"[0-9a-f]{16}")
STILL_OPEN = "Still open: "
DEFAULT_MARK = " (default)"  # ledgerboard's mark on an answer's label (`split_answer`)
IN_FULL = "**In full:** "
FIRST_ASKED = "recommended when this was first asked"
NONE_FIRST_ASKED = "None: none was recommended when this was first asked"


def marked_answers(answers: Sequence[str], recommend: int | None) -> list[str]:
    """The Answers as the entry holds them (§4.9c *What the item holds*): the recommended one, `recommend` its index or
    None, marked ` (default)` after its label, as ledgerboard reads the mark."""
    out = []
    for k, a in enumerate(answers):
        if k == recommend:
            label, sep, cons = a.partition(ledgerboard.CONSEQUENCE_SEP)
            a = f"{label.strip()}{DEFAULT_MARK}{sep}{cons}"
        out.append(a)
    return out


def question_digest(ask: str, written: Sequence[str]) -> str:
    """The digest a question's mark ends with (§4.9c *What the item holds*): over its Ask and its Answers as written on
    the entry (`marked_answers`), each with its spaces collapsed, so an Ask only wrapped afresh is the same question."""
    words = " ".join(ask.split()) + "\n" + " ".join(" | ".join(written).split())
    return hashlib.sha256(words.encode("utf-8")).hexdigest()[:16]


def mark_digest(nonce: str) -> str | None:
    """The digest a question's mark ends with (`<id>-<digest>`), or None for a mark written before it had one."""
    head, sep, tail = str(nonce).rpartition("-")
    return tail if sep and head and DIGEST_RE.fullmatch(tail) else None


def entry_digest(text: str) -> str | None:
    """The digest of the Ask and Answers the entry `text` holds now, or None where it holds no Answers it can offer."""
    try:
        got = ledgerboard.entry_answers(text)
    except ledgerboard.Refused:
        return None
    if not got:
        return None
    return question_digest(ledgerboard._entry_ask(text, ""), marked_answers(got["answers"], got["default"]))


def reasked(text: str) -> tuple[int | None, str] | None:
    """**The same question asked again** (§4.9c *What the item holds*): where the entry's Log's last
    `asked by the stage record:` mark ends with the digest of the Ask and Answers the entry holds now, the decide item's
    `default` and Recommended words, from the entry's marked answer (the writer opens the words with that label); None
    for any other decision, and for a mark with no digest, which the gate sweep files as it files any."""
    last = None
    try:
        for line in ledgerboard.log_lines(text):
            if line.get("kind") == "note" and (m := ASKED_RE.fullmatch(str(line.get("text")))):
                last = m.group(1)
    except ledgerboard.Refused:
        return None
    digest = mark_digest(last) if last else None
    if digest is None or entry_digest(text) != digest:
        return None
    default = (ledgerboard.entry_answers(text) or {}).get("default")
    return (default, FIRST_ASKED) if default is not None else (None, NONE_FIRST_ASKED)


_BULLET_RE = re.compile(r"[ \t]*- +(?=\S)")


def asked_context(text: str) -> list[str] | None:
    """The detail block's context of a question asked again (§4.9c *What the item holds*), `question_detail`'s entry
    Context read back: its lead, then each bullet of its list as a nested one of its own, a wrapped line joined to the
    one it continues. None where the entry `text` has no Context that reads."""
    try:
        sections = ledgerboard._entry_sections(ledgerboard._entry_parts(text)[2])
    except ledgerboard.Refused:
        return None
    at = ledgerboard._keyed(sections, "context")
    if not at:
        return None
    first, *rest = sections[at[0]][1].split("\n")
    lead = ledgerboard.LEAD_RE.match(first)
    parts = [first[lead.end() :].lstrip().removeprefix(":") if lead else first]
    for line in rest:
        if m := _BULLET_RE.match(line):
            parts.append(line[m.end() :])
        else:
            parts[-1] += " " + line
    return [said for p in parts if (said := " ".join(p.split()))] or None


def question_detail(ask: str, parts: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    """The decide item's detail block and the entry's Context from a question's `parts` (§4.9c *What the item holds*):
    the context `about` with, nested, its rounds, *Still open*, the links and last **In full:**; the entry's Context the
    same without the full text. Recommended is `because`, which the writer opens with the recommended answer's label,
    or *None:* and `because` where none is recommended."""
    one = [" ".join(str(x).split()) for x in (parts.get("rounds") or [])]
    if parts.get("open"):
        one.append(STILL_OPEN + " ".join(str(parts["open"]).split()))
    if parts.get("links"):
        one.append(" · ".join(str(x) for x in parts["links"]))
    about = " ".join(str(parts["about"]).split())
    full = " ".join(str(parts.get("full") or "").split())
    because = " ".join(str(parts["because"]).split())
    detail = {
        "context": [about, *one, *([IN_FULL + full] if full else [])],
        "question": ask,
        "recommended": because if parts.get("recommend") is not None else f"None: {because}",
    }
    context = about + ("\n\n" + "\n".join(f"- {x}" for x in one) if one else "")
    return detail, context


def question_refused(ask: str, answers: Sequence[str], parts: Mapping[str, Any], recommend: int | None) -> str | None:
    """Why the ledger's or the board's writer would refuse this question, tried on an entry and an item that exist
    nowhere, or None: what a landing would meet once its session has gone (§4.9c *The stage's question*, *The check*).
    Nothing is read or written. `answers` are unmarked, `recommend` the index of the recommended one."""
    day = datetime.now(UTC).date().isoformat()
    marked = marked_answers(answers, recommend)
    labels = [a.split(ledgerboard.CONSEQUENCE_SEP, 1)[0].strip() for a in answers]
    lifts = [x for x in labels if not ledgerboard.waiting_only(x)]
    detail, context = question_detail(ask, {**parts, "recommend": recommend})
    text = "## TD-1: A trial\n\n**Status:** Open\n**Blocked by:** decision (person)\n\n**Why:** a trial.\n"
    sections = {"Ask": ask, "Context": context, "Lifts": " | ".join(lifts), "Answers": " | ".join(marked)}
    try:
        for name, words in sections.items():
            text = ledgerboard.edit_entry(text, "edit", section=name, words=words, today=day)
        ledgerboard.item_file(
            ask,
            day,
            day,
            None,
            None,
            "TD-1 decision (person)",
            kind="decide",
            answers=list(answers),
            default=recommend,
            detail=detail,
            lifts=lifts,
        )
    except ledgerboard.Refused as e:
        return str(e)
    return None


def ask_on_entry(
    root: str | Path,
    tid: str,
    person: str,
    ask: str,
    context: str,
    answers: list[str],
    lifts: list[str],
    *,
    nonce: str,
    today: str | None = None,
    parts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """**A move to the person** (design §4.9c, TD-2048): on origin's head, `decision (<person>)` added to `tid`'s
    Blocked by beside what it already names, its Ask, Context, Answers and Lifts written, and the covering decide
    item ledgerboard's `sweep` would file for that gate, landed as one pull request of the host agent's own.

    Returns the landing's `{commit, message, pr}` with `id` and `key`, the item's; `{"already": True}`
    where the entry's Log already holds this question's `nonce`, answered or not (a crash after the merge, so
    reconcile's second landing writes nothing); `{"gone": True}` for an entry archived or missing. Any other
    decision on the entry, a sweep that would file other than one item, and the writer refusing the text raise
    `QuestionRefused`; every other refusal is a plain `Refused` (§4.9c *A refused landing is said once*).

    `parts` (§4.9c *What the item holds*, TD-3412): `about`, `rounds`, `open`, `links`, `full`, `recommend` (an index
    into `answers`, or None) and `because`. With them the entry's Context is `question_detail`'s, the recommended answer
    carries the `(default)` mark on the entry and the item, and the item's detail is written over what `sweep` composes;
    `context` is then not read. A moved repo's question is written on its entry alone, with no item
    (`board_moved.ask`, §4.4b), and the reply carries no `id` or `key`."""
    root = Path(root)
    if parts is not None:
        answers = marked_answers(answers, parts.get("recommend"))
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(
            lambda: _ask_on_entry(root, tid, person, ask, context, answers, lifts, nonce, today, clock, parts)
        )


def _ask_on_entry(
    root: Path,
    tid: str,
    person: str,
    ask: str,
    context: str,
    answers: list[str],
    lifts: list[str],
    nonce: str,
    today: str | None,
    clock: _Clock,
    parts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    t, want = _tree(root, clock)
    try:
        return _ask_in_tree(root, t, want, tid, person, ask, context, answers, lifts, nonce, today, clock, parts)
    except (Refused, ledgerboard.Refused, OSError) as e:
        _reset(t, want)
        if isinstance(e, Refused):
            raise
        why = f"the question could not be written, and the ledger is as it was: {e}"
        if isinstance(e, ledgerboard.Refused):  # the writer refusing the text: a retry meets it again
            raise QuestionRefused(why) from None
        raise Refused(why) from None


def _ask_in_tree(
    root: Path,
    t: Path,
    want: str,
    tid: str,
    person: str,
    ask: str,
    context: str,
    answers: list[str],
    lifts: list[str],
    nonce: str,
    today: str | None,
    clock: _Clock,
    parts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    detail = None
    if parts is not None:
        detail, context = question_detail(ask, parts)
    led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
    try:
        path, archived = led.entry_file(tid)
    except ledgerboard.Refused:
        _reset(t, want)
        return {"gone": True}
    if archived:
        _reset(t, want)
        return {"gone": True}
    text = led.read(path) or ""
    if ledger_mod.is_moved(led.texts()[0]):  # a moved repo's question is on its entry, and no item (§4.4b)
        from sessionorc import board_moved  # here: it is built on this module

        _reset(t, want)
        assert parts is not None, "a moved repo's question is written from its parts"
        return board_moved.ask_locked(root, tid, person, ask, answers, lifts, nonce, parts, clock)
    gate = f"decision ({person})"
    rel = workorders.board_rel(root)
    b = _board(t, rel)
    url = _git(root, "remote", "get-url", "origin").stdout.strip()
    repo = ledgerboard.origin_path(url) or root.name
    raw = ledgerboard.entries(text)[0]["blocked_raw"] or ""
    mark = f"{ASKED_MARK}{nonce}"
    if mark in text:
        _reset(t, want)
        return {"already": True}
    standing = next(
        (g for g in ledgerboard.gate_items(ledgerboard.parse_gates(raw)) if ledgerboard.GATE_DECISION_RE.match(g)),
        None,
    )  # any person's: an entry is asked of one person at a time
    if standing is not None:
        _reset(t, want)
        raise QuestionRefused(f"{tid} already waits on {standing}: it is asked once at a time")
    day = datetime.now(UTC).date().isoformat()
    declared = tuple(ledgerboard.declared(led.texts()[0])[0])
    # The shared writer of this entry, which the merge verdict recomputes (§4.9c *A move to the person*, TD-2110): it
    # refuses any other form of decision still on the entry, as well as writing the gate, the question and the mark.
    out = ledgerboard.ask_gate(text, person, ask, context, answers, lifts, nonce, day, declared)
    lb_ledger.gate(led, {path: out}, today=day)
    # reask 0: a question asked again soon after the last is this write's to file, never the sweep's to hold back
    swept = ledgerboard.sweep([out], [(url, root.name, b)], {}, day, today or date.today(), reask_days=0, repo=repo)
    items = [it for got in swept["to_file"].values() for it in got if it["kind"] == "decide"]
    if len(items) != 1:
        raise QuestionRefused(
            f"the gate sweep would file {len(items)} items for {tid}'s {gate}, not one: nothing was written"
        )
    it = items[0]
    if detail is not None:  # the question's own words over the sweep's (§4.9c *What the item holds*)
        it = {**it, "detail": detail, "default": parts.get("recommend") if parts else None}
    lb_ledger.write({path: out})  # the writer's own all-or-nothing write
    add = _plan(
        lb_board.plan_add,
        str(t / rel),
        it["text"],
        due=(today or date.today().isoformat()),
        context=it["context"],
        kind=it["kind"],
        answers=it["answers"],
        default=it["default"],
        detail=it["detail"],
        lifts=it["lifts"],
        today=today or date.today().isoformat(),
        tool=TOOL,
        refused=QuestionRefused,
    )
    _apply(add)
    new = str(add.info["id"])
    msg = f"{TOOL}: ask {person} on {tid} (session n/a)"
    entry_rel = os.path.relpath(path, t)
    landed = _land(
        root,
        t,
        want,
        msg,
        clock,
        lambda: _git(t, "cat-file", "-e", f"origin/{want}:{entry_rel}").returncode == 0,
        body=ASK_BODY,
        also=[entry_rel],
    )
    return {**landed, "id": new, "key": workorders.PREFIX + new[-8:]}


ARCHIVE_BODY = (
    "shiftlead archives an entry no pull request will archive, through the ledger's writer (design §4.9c *Who archives "
    "the entry*)."
)
ARCHIVE_GATED_BODY = ARCHIVE_BODY + (
    " {checks} waited on it: each now waits on its live gate, which lifts once this pull request is in the live copy "
    "(design §4.9b *A live check waits on a gate for its build to be live*)."
)
LIVE_CHECK = "live-check"  # the `Kind:` word of an entry only the live copy can settle (§4.9b)


def archive_subject(tid: str) -> str:
    """The subject and title of the home's own pull request archiving `tid`, which the stage Reading looks for."""
    return f"{TOOL}: archive {tid} (session n/a)"


def archive_entry(root: str | Path, tid: str, why: str) -> dict[str, Any]:
    """**The home archives an entry** (design §4.9c *Who archives the entry*, TD-2051): on origin's head, `tid` archived
    as it stands, landed as one pull request of the host agent's own, which also puts a live gate on each open live
    check that waited on it (§4.9b, TD-3420). Returns the landing's `{commit, message, pr}`, or
    `{"gone": True}` for an entry already archived or missing, so a second call after a crash writes nothing."""
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: _archive_entry(root, tid, why, clock))


def _gate_live_checks(  # noqa: C901 — TD-3722
    root: Path, t: Path, led: lb_ledger.Ledger, tid: str, changes: dict[str, str | None]
) -> tuple[dict[str, str | None], list[str]]:
    """The open live checks `Blocked by:` the entry `tid`, which `changes` archives, each given its gate in place of
    that id (design §4.9b *A live check waits on a gate for its build to be live*, TD-3420): the files to write beside
    `changes`, and the checks' ids. None where the repo has no `promote:` block: it has no live ref to wait on."""
    number = entryid.number(tid)

    def names(item: str) -> bool:
        return bool(ledgerboard.ID_ITEM_RE.match(item)) and entryid.number(item) == number

    found: list[tuple[str, str, str, dict[str, Any]]] = []
    for path, was in led.files.items():
        text = changes.get(path, was)
        for e in ledgerboard.entries(text) if text else []:
            waits = ledgerboard.parse_gates(e["blocked_raw"])
            if not any(names(x) for x in waits["ids"]):
                continue
            if (
                led.entry_file(e["id"]) == (path, False)
                and ledgerboard.first_word(e["fields"].get("kind")) == LIVE_CHECK
            ):
                found.append((path, text, e["id"], waits))
    if not found:
        return {}, []
    try:
        if promote.block_at(t) is None:
            return {}, []
    except ValueError as e:
        raise Refused(f"whether the repo has a live ref cannot be read: {e}") from None
    day = datetime.now(UTC).date().isoformat()
    declared = tuple(ledgerboard.declared(led.texts()[0])[0])
    out: dict[str, str | None] = {}
    for path, text, _, waits in found:
        name, n = f"live-{entryid.slug(tid)}", 2
        while f"event ({name})" in text.lower():  # a gate's name is never reused: its old text would pass at once
            name, n = f"live-{n}", n + 1
        words = (
            f"The build is live.\ncheck: file-contains {root.name}@{promote.LIVE_TAG.removeprefix('refs/tags/')} "
            f'{os.path.relpath(path, t)} "**Event ({name}):**"'
        )
        text = ledgerboard.edit_entry(
            text, "edit", section=f"Event ({name})", words=words, today=day, declared_fields=declared
        )
        blocked = [x for x in waits["ids"] if not names(x)] + ledgerboard.gate_items(waits)
        blocked += [x["item"] for x in waits["retired"]] + waits["bad"] + [f"event ({name})"]
        out[path] = ledgerboard.edit_entry(text, "set", fields={"Blocked by": ", ".join(blocked)}, today=day)
    lb_ledger.gate(led, {**changes, **out}, today=day)
    return out, [x for _, _, x, _ in found]


def _archive_entry(root: Path, tid: str, why: str, clock: _Clock) -> dict[str, Any]:
    t, want = _tree(root, clock)
    try:
        led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
        try:
            path, archived = led.entry_file(tid)
        except ledgerboard.Refused:
            _reset(t, want)
            return {"gone": True}
        if archived:
            _reset(t, want)
            return {"gone": True}
        plan = _plan(lb_ledger.plan_archive, led, tid, why, as_is=True)
        if ledger_mod.is_moved(led.texts()[0]):
            from sessionorc import board_moved  # here: it is built on this module

            # the writer itself gates the checks that waited (§4.4b *An archive gates the live checks that waited*)
            board_moved._keeps_checks(t, plan)
            gated, checks = {}, plan.info.get("gated", [])
        else:
            gated, checks = _gate_live_checks(root, t, led, tid, plan.changes)
        changes = {**plan.changes, **gated}
        lb_ledger.write(changes)
        rel = os.path.relpath(path, t)
        return _land(
            root,
            t,
            want,
            archive_subject(tid),
            clock,
            lambda: _git(t, "cat-file", "-e", f"origin/{want}:{rel}").returncode == 0,
            body=ARCHIVE_GATED_BODY.format(checks=", ".join(checks)) if checks else ARCHIVE_BODY,
            also=[os.path.relpath(p, t) for p in changes],
        )
    except (Refused, ledgerboard.Refused, OSError) as e:
        _reset(t, want)
        if isinstance(e, Refused):
            raise
        raise Refused(f"the entry could not be archived, and the ledger is as it was: {e}") from None


CLEAR_BODY = (
    "shiftlead clears the question it set on an entry, as {why}: the entry's `decision (<p>)` "
    "gate and Ask, and the board item covering them (design §4.9c, reconcile)."
)
MOVED_WHY = "its entry moved to another team"
DESIGN_AGAIN_BODY = (
    "shiftlead makes an entry whose build found its design wrong a design again, through the ledger's writer (design "
    "§4.9c *A design begun after a build starts clean*)."
)
REASON_CAP = 300  # characters of a reason the entry's Log line keeps


def design_again(root: str | Path, tid: str, left: str, reason: str, prs: Sequence[int]) -> dict[str, Any]:
    """**An entry goes back to design** (design §4.9c *A design begun after a build starts clean*, TD-3852): on origin's
    head, `tid` gains `Kind: design-first`, `Owner: designer` and a Log line saying it left the stage `left` for
    `reason`, naming the pull requests `prs` the home closed, landed as one pull request of the host agent's own.
    Returns the landing's `{commit, message, pr}`, or `{"nothing": True}` where the entry reads so already and its Log
    names every one of `prs` (none was closed, or a call after a crash), or `{"gone": True}` for an entry archived or
    missing."""
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: _design_again(root, tid, left, reason, list(prs), clock))


def _design_again(root: Path, tid: str, left: str, reason: str, prs: list[int], clock: _Clock) -> dict[str, Any]:
    t, want = _tree(root, clock)
    try:
        led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
        try:
            path, archived = led.entry_file(tid)
        except ledgerboard.Refused:
            archived, path = True, ""
        if archived:
            _reset(t, want)
            return {"gone": True}
        text = led.read(path) or ""
        entry = next((e for e in ledgerboard.entries(text) if entryid.number(e["id"]) == entryid.number(tid)), None)
        if entry is None:
            _reset(t, want)
            return {"gone": True}
        fields = entry["fields"]
        reads_so = (
            ledgerboard.first_word(fields.get("kind")) == "design-first"
            and ledgerboard.first_word(fields.get("owner")) == "designer"
        )
        log_text = "\n".join(str(ln) for ln in ledgerboard.log_lines(text))
        if reads_so and all(re.search(rf"#{n}\b", log_text) for n in prs):
            _reset(t, want)
            return {"nothing": True}
        said = " ".join(reason.split())
        said = said if len(said) <= REASON_CAP else said[:REASON_CAP].rstrip() + "…"
        words = f"back to design from {left}: {said}"
        if prs:
            listed = " and ".join(f"#{n}" for n in prs)
            what = "pull request" if len(prs) == 1 else "pull requests"
            verb = "is closed and keeps" if len(prs) == 1 else "are closed and keep"
            words += f"; {what} {listed} {verb} what the build wrote"
        plan = _plan(lb_ledger.plan_edit, led, "set", tid, fields={"Kind": "design-first", "Owner": "designer"})
        lb_ledger.write(plan.changes)
        led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
        noted = _plan(lb_ledger.plan_edit, led, "note", tid, words=words)
        lb_ledger.write(noted.changes)
        changes = {**plan.changes, **noted.changes}
        entry_rel = os.path.relpath(path, t)
        return _land(
            root,
            t,
            want,
            f"{TOOL}: {tid} goes back to design (session n/a)",
            clock,
            lambda: _git(t, "cat-file", "-e", f"origin/{want}:{entry_rel}").returncode == 0,
            body=DESIGN_AGAIN_BODY,
            also=[os.path.relpath(p, t) for p in changes],
        )
    except (Refused, ledgerboard.Refused, OSError) as e:
        _reset(t, want)
        if isinstance(e, Refused):
            raise
        raise Refused(f"the entry could not be made a design, and the ledger is as it was: {e}") from None


@_by_repo_ids
def clear_question(root: str | Path, tid: str, person: str, nonce: str, why: str = MOVED_WHY) -> dict[str, Any]:
    """**A stage record's question cleared** (design §4.9c, reconcile, TD-2051, TD-2120): on origin's head, the
    `decision (<person>)` that the stage record's question `nonce` set on `tid` is removed with its Ask, Answers, Lifts
    and Context, and the board item covering it alone is closed, landed as one pull request of the host agent's own (a
    moved repo's sections stay, and it has no item: §4.4b). `why` says why, on the entry's Log, the item's close and
    the commit (an entry moved to another team, a live check's pull request merged). Returns the landing's `{commit,
    message, pr}` with `closed`, or `{"nothing": True}` where there is nothing of that question to clear (already
    cleared, answered, or the entry gone)."""
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: _clear_question(root, tid, person, nonce, clock, why))


def _clear_question(root: Path, tid: str, person: str, nonce: str, clock: _Clock, why: str) -> dict[str, Any]:
    t, want = _tree(root, clock)
    try:
        led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
        try:
            path, archived = led.entry_file(tid)
        except ledgerboard.Refused:
            archived, path = True, ""
        text = "" if archived else (led.read(path) or "")
        gate = ledgerboard._carried(text, f"decision ({person})") if text else None
        if gate is None or f"{ASKED_MARK}{nonce}" not in text:
            _reset(t, want)
            return {"nothing": True}
        rel = workorders.board_rel(root)
        b = _board(t, rel)
        url = _git(root, "remote", "get-url", "origin").stdout.strip()
        repo = ledgerboard.origin_path(url) or root.name
        covering = [
            it
            for _, it, state in ledgerboard.covers(text, gate, [(url, root.name, b)], repo)
            if state in ("open", "decided") and not _lists_other(it, tid, gate, led)
        ]
        day = datetime.now(UTC).date().isoformat()
        out = ledgerboard.lift_gate(text, gate, TOOL, override=why, today=day)
        declared = tuple(ledgerboard.declared(led.texts()[0])[0])
        # a moved repo's sections stay as the record of what was asked (§4.4b); else they go with the gate
        gone = () if ledger_mod.is_moved(led.texts()[0]) else ("Ask", "Answers", "Lifts", "Context")
        for name in gone:  # the writer refuses a section the entry lacks
            if name.lower() in ledgerboard._sections_of(out):
                out = ledgerboard.edit_entry(
                    out, "edit", section=name, remove=True, today=day, declared_fields=declared
                )
        lb_ledger.gate(led, {path: out}, today=day)
        lb_ledger.write({path: out})
        for it in covering:
            _apply(_plan(lb_board.plan_edit, str(t / rel), "done", it.id, why=why, tool=TOOL))
        entry_rel = os.path.relpath(path, t)
        landed = _land(
            root,
            t,
            want,
            f"{TOOL}: clear decision ({person}) on {tid}, {why.removeprefix('its entry ')} (session n/a)",
            clock,
            lambda: _git(t, "cat-file", "-e", f"origin/{want}:{entry_rel}").returncode == 0,
            body=CLEAR_BODY.format(why=why),
            also=[entry_rel],
        )
        return {**landed, "closed": [item_ref(it) for it in covering]}
    except (Refused, ledgerboard.Refused, OSError) as e:
        _reset(t, want)
        if isinstance(e, Refused):
            raise
        raise Refused(f"the question could not be cleared, and the ledger is as it was: {e}") from None


UNAPPLIED_BODY = (
    "shiftlead notes on an entry that the person's answer was applied to nothing, because the entry's pull request "
    "merged after the question was asked (design §4.9c, act 2)."
)


def note_unapplied(root: str | Path, tid: str, label: str, mark: str) -> dict[str, Any]:
    """**A lift applied to nothing** (design §4.9c act 2, TD-2051): on origin's head, `tid`'s Log says the answer
    `label` to the question `mark` moved nothing, landed as one pull request of the host agent's own. Returns the
    landing's `{commit, message, pr}`, or `{"nothing": True}` where the Log already says so or the entry is archived
    or missing, so a second call after a crash writes nothing."""
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        if shutil.which("gh") is None:
            raise unreachable("gh is not installed")
        return _twice(lambda: _note_unapplied(root, tid, label, mark, clock))


def _note_unapplied(root: Path, tid: str, label: str, mark: str, clock: _Clock) -> dict[str, Any]:
    t, want = _tree(root, clock)
    words = (
        f'the person\'s answer "{" ".join(label.split())}" was applied to nothing: '
        f"its pull request merged after the question was asked (question {mark})"
    )
    try:
        led = lb_ledger.Ledger.open(str(t / ledger_mod.ledger_path(t)))
        try:
            path, archived = led.entry_file(tid)
        except ledgerboard.Refused:
            archived, path = True, ""
        if archived or words in (led.read(path) or ""):
            _reset(t, want)
            return {"nothing": True}
        plan = _plan(lb_ledger.plan_edit, led, "note", tid, words=words)
        lb_ledger.write(plan.changes)
        entry_rel = os.path.relpath(path, t)
        return _land(
            root,
            t,
            want,
            f"{TOOL}: {tid}'s answer applied to nothing (session n/a)",
            clock,
            lambda: _git(t, "cat-file", "-e", f"origin/{want}:{entry_rel}").returncode == 0,
            body=UNAPPLIED_BODY,
            also=[os.path.relpath(p, t) for p in plan.changes],
        )
    except (Refused, ledgerboard.Refused, OSError) as e:
        _reset(t, want)
        if isinstance(e, Refused):
            raise
        raise Refused(f"the entry's Log could not be written, and the ledger is as it was: {e}") from None


# -- a session's own edit, on its branch (design §4.7 `ao board edit`, TD-587) --------------------------

BRANCH_ACTIONS = ("done", "snooze")  # decide and reply are the person's words: the write-back's alone

board_path = workorders.board_path


def _default_names(root: Path) -> set[str]:
    """The branch names a session's board edit is never committed on: origin's default branch, and
    where the clone does not know it (no origin, or no `origin/HEAD`), `main`, `master` and git's
    `init.defaultBranch` — a guess that refuses too much rather than commit to a default branch."""
    cp = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    ref = cp.stdout.strip() if cp.returncode == 0 else ""
    if "/" in ref:
        return {ref.split("/", 1)[1]}
    init = _git(root, "config", "init.defaultBranch").stdout.strip()
    return {"main", "master", *([init] if init else [])}


def branch_edit(  # noqa: C901 — TD-3722
    cwd: Path | str,
    action: str,
    *,
    line: int | None = None,
    expect: str = "",
    key: str = "",
    why: str = "",
    until: str = "",
    board: str | Path | None = None,
    today: str = "",
) -> dict[str, Any]:
    """`ao board edit done|snooze` (design §4.7, TD-587): a session's own edit of one item of the board
    **on the branch it is on**, in the tree `cwd` is in — ledgerboard's `plan_edit` (`done` with `why`,
    `snooze` to `until`), committed on that branch with ledgerboard's `subject("shiftlead", …)`,
    touching nothing else, never pushed. The item is the open one whose reference is `key` (`board:<8 hex>`, or
    its whole id, §4.4 *A board line's id*); ledgerboard v3.0 names an item by its id alone, so `line` and
    `expect` are refused by name (TD-1881). Refused on origin's default branch or a detached head (a session's
    board edit is a PR, never a commit to main), with a staged change or an uncommitted edit of the board's files
    (the commit would carry it), on a v2 board (the writer's *split first*), and for `decide` and `reply`, the
    person's words (cadence §3.5). The commit stages the board's directory and stub whole (`board_files`): a
    `done` moves the item's file into `archive/<YYYY-MM>/`. Returns `{board, line, id, action, key, text, commit,
    message, branch}` — `line` None, `text` the item's words; needs no host agent."""
    if action not in BRANCH_ACTIONS:
        raise Refused(
            f"ao board edit makes {' or '.join(BRANCH_ACTIONS)}: {action!r} is the person's words, "
            "written by the write-back alone (cadence §3.5, design §4.7)"
        )
    to = None
    if action == "snooze":
        try:
            to = date.fromisoformat(str(until))
        except ValueError:
            raise Refused(f"a snooze needs --until as YYYY-MM-DD, not {until!r}") from None
    elif until:
        raise Refused("--until is for snooze only")
    if action != "done" and why:
        raise Refused("--why is for done only")
    if line is not None or str(expect or "").strip():
        raise Refused(
            "a board item is named by its id since ledgerboard v3.0, not by --line and --expect: "
            "--key board:<8 hex>, as `ao board show` prints it"
        )
    key = str(key or "").strip()
    if not key:
        raise Refused("name the item: --key board:<8 hex>")
    if ledgerboard.is_item_id(key):
        key = workorders.PREFIX + key[-8:]
    if not workorders.is_work_order(key):
        raise Refused(f"{key!r} is not a board line's id: board: and eight hex digits (design §4.4)")
    top = _git(Path(cwd), "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise Refused(f"{cwd} is not in a git work tree")
    root = Path(top.stdout.strip())
    if board is None:
        _, rel = board_path(root)
        if rel is None:
            raise Refused(
                f"no board here: {BOARD} does not exist and .shiftlead.yml names no board: (design §5 *The seams*)"
            )
        path = root / rel
    else:
        path = Path(board) if Path(board).is_absolute() else Path(cwd) / board
    path = path.resolve()
    if not path.is_relative_to(root.resolve()):
        raise Refused(f"{path} is not in this work tree ({root})")
    branch = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    if not branch:
        raise Refused("HEAD is detached: a session's board edit is committed on its work branch, in its PR")
    if branch in _default_names(root):
        raise Refused(
            f"this is {branch}, a default branch: a session's board edit goes in the PR that did "
            "the work, never a commit to it (design §4.7)"
        )
    if _git(root, "diff", "--cached", "--quiet").returncode != 0:
        raise Refused("the index has staged changes: the board edit commits the board alone — commit or unstage them")
    rel_path = path.relative_to(root.resolve())
    files = [p for p in board_files(rel_path) if (root / p).exists()]
    if files and _git(root, "status", "--porcelain", "--", *files).stdout.strip():
        raise Refused(f"{rel_path} has uncommitted changes: the commit would carry them")
    b = _plan(lb_board.load_v3, str(path))  # a v2 board is refused here, in the writer's words (TD-1881)
    it = _find(b, key)
    if it is None:
        raise _none_open(b, key)
    plan = _plan(
        lb_board.plan_edit, str(path), action, it.id, to=to.isoformat() if to else None, why=why or None,
        today=_day(today), tool=TOOL,
    )  # fmt: skip
    msg = message(it.words, action, to.isoformat() if to else None, id=it.id or "", session=it.session or "")
    olds = {p: (Path(p).read_bytes() if Path(p).exists() else None) for p in plan.changes}
    _apply(plan)
    files = [p for p in board_files(rel_path) if (root / p).exists()]
    cp = _git(root, "add", "-A", "--", *files)
    if cp.returncode == 0:
        cp = _git(root, "commit", "-q", "-m", msg, "--", *files)
    if cp.returncode != 0:
        _git(root, "reset", "-q", "--", *files)
        for p, old in olds.items():
            if old is None:
                Path(p).unlink(missing_ok=True)
            else:
                Path(p).parent.mkdir(parents=True, exist_ok=True)
                Path(p).write_bytes(old)
        raise Refused(f"{_why(cp, 'git commit failed')} — the board is restored")
    sha = _git(root, "rev-parse", "--short", "HEAD").stdout.strip()
    return {
        "board": str(path),
        "line": None,
        "id": it.id,
        "action": action,
        "key": item_ref(it),
        "text": it.words,
        "commit": sha,
        "message": msg,
        "branch": branch,
    }


def land_rank(root: str | Path, rel: str, lines: dict[str, str | None], msg: str) -> dict[str, Any] | None:
    """Write `lines` (`{TD-n: key}`, None removing one) on origin's rank file at `rel` in the host agent's own
    tree for the checkout `root`, and land it by the board's road (§4.4 *A move lands*): a branch, a PR titled
    `msg` (ledgerboard's `queue_subject`), squash-merged at once. Two flushes conflict only on one line, and
    the later is made once more on origin's new head. Returns `{commit, message, pr}`, or None when origin's
    file already says every key, whatever is to be removed — a line is never taken out by a PR of its own
    (§4.4 *The rank file*); raises `Refused` with nothing changed on origin."""
    root = Path(root)
    with tree_lock(root):
        clock = _Clock()
        return _twice(lambda: _land_rank(root, rel, lines, msg, clock))


def _land_rank(root: Path, rel: str, lines: dict[str, str | None], msg: str, clock: _Clock) -> dict[str, Any] | None:
    if shutil.which("gh") is None:
        raise unreachable("gh is not installed")
    t, want = _tree(root, clock)
    path = t / rel
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError as e:
        raise Refused(f"{rel} on origin cannot be read: {e}") from None
    have = ledgerboard.rank(text)[0]
    if all(k is None or have.get(t) == k for t, k in lines.items()):
        return None
    try:
        new = ledgerboard.set_rank(text, lines)
    except ledgerboard.Refused as e:
        raise Refused(f"{rel}: {e}") from None
    if new == text:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    _git(t, "add", "--", rel, timeout=clock.left("git add"))  # a first rank file is new to the tree
    return _land(root, t, want, msg, clock, lambda: True, rel=rel, body=RANK_BODY, prefix="queue")
