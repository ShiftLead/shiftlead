"""The director working for the person (design §4.9b *The director works for the person*, TD-1934): what its sends to
the person are about, read live at the send; the watch's digest of what it watches; and when a note it sent has
closed. Pure functions over the host agent's readings, and the one live read of a ref, which runs `git` and `gh`
in a thread. The host agent's mail and tick call them; nothing here writes a record.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import entryid, ledgerboard, reports, workorders
from sessionorc import ledger as ledger_mod
from sessionorc.instants import instant
from sessionorc.models import PERSON as PERSON_ID

# `--shows` on a note (§4.9b *What it tells the person is a Queue item*): the director's own words, then the host
# agent's (`act` on an act record and `digest` on the daily digest, TD-1936), which no session sends
SHOWS = ("fyi", "watch", "recommend", "done")
SHOWS_HOME = ("act", "digest")
# an `fyi` note closes this long after it was sent, its refs open or not (§4.9b *What closes them*)
FYI_DAYS = 7
# an act record closes this long after the host agent wrote it, or at its Dismiss or Seen (§4.9b *What closes them*,
# TD-1936)
ACT_DAYS = 7
# a gap the director asked about is not asked again for this long, its ask kept in the seat's outbox as long (§4.9b
# *A gap*, §4.7 *already asked*)
ASKED_FOR = timedelta(days=30)
# a director ask that was never answered: sent back by Not clear, taken back by --withdraw, run out, or closed with
# the seat's record forgotten — *already asked* counts only one open or answered (§4.9b *A gap*; review of #5164)
UNASKED = ("not_clear", "withdrawn", "expired", "asker_gone")
# a director `ask`'s last answer, the one that does nothing, known by its label (§4.9b *a decision*)
NOT_NOW = "Not now"
# a *File this?* ask's answer that files it, known by its label (§4.9b *A gap becomes a File this? question*, TD-1937)
FILE_IT = "File it"
# at most this many *File this?* asks a fill sends (§4.9b *A gap*): the brief's rule, named here for its test
GAPS_A_FILL = 3

# a `direct` send's `--for` is the person's answer at most this old (§4.9b *Acting by delegation*, TD-1938); the
# director's answered asks and the person's answers to them are kept as long, so the check can read them
FOR_DAYS = 14
DIRECT_KINDS = ("steer", "note", "ask")
DIRECT_OFF = (
    "direct is not delegated (design §4.9b *Acting by delegation*): the Director card's delegate ticks, with work on"
)

# Brief me (§4.9b *Brief me*, TD-1938): the person's own session about the director's work, in a directory of its own
# — never the seat's, which §9 invariant 2 keeps to one session
BRIEF_DIR = "~/.local/share/shiftlead/director-brief"
BRIEF_NAME = "director-brief"


def brief_dir() -> Path:
    """Brief me's directory (`BRIEF_DIR`, expanded)."""
    return Path(BRIEF_DIR).expanduser()


WORK_OFF = "director.work is off (design §4.9b *On by the person's choice*): the Director card's work toggle"

_ENTRY = re.compile(r"^(?P<repo>[A-Za-z0-9._/-]+)#(?P<id>" + entryid.ID + r")$")
_PR = re.compile(r"^(?P<repo>[A-Za-z0-9._/-]+)#(?P<n>[1-9]\d*)$")
_GAP = re.compile(r"^(?P<repo>[A-Za-z0-9._/-]+)#gap:(?P<slug>[a-z0-9][a-z0-9-]{0,63})$")


@dataclass(frozen=True)
class Ref:
    """One `--about` of a director send: `kind` `board`, `entry`, `pr` or `gap`, `ref` as written, `repo` (None for a
    board key, which names its line on whichever board holds it), and `key` — the board key, the entry's id, the
    PR's number as text, or the gap's slug."""

    kind: str
    ref: str
    repo: str | None
    key: str


def parse(ref: str) -> Ref | None:
    """A director `--about` (§4.9b *Checked against the live state at the write*): `board:<8 hex>`, `<repo>#TD-n`,
    `<repo>#<n>` or `<repo>#gap:<slug>` (a slug of lower-case letters, digits and dashes); None for any other."""
    ref = str(ref or "").strip()
    if workorders.is_work_order(ref):
        return Ref("board", ref, None, ref)
    if m := _GAP.match(ref):
        return Ref("gap", ref, m["repo"], m["slug"])
    if m := _ENTRY.match(ref):
        return Ref("entry", ref, m["repo"], m["id"])
    if m := _PR.match(ref):
        return Ref("pr", ref, m["repo"], m["n"])
    return None


def abouts(about: Any) -> list[str]:
    """`--about` as the RPC takes it, one ref or a list, each stripped, empty ones dropped, each once in order."""
    raw = [about] if isinstance(about, str) else list(about or [])
    return list(dict.fromkeys(str(a).strip() for a in raw if str(a or "").strip()))


def director_seat(r: Any) -> bool:
    """The director seat's record (§4.9d *How each one runs*): a seat on `prompt` with no `builtin`."""
    return (getattr(r, "seat", None) or {}).get("trigger") == "prompt" and not getattr(r, "builtin", None)


def seat_name(records: Iterable[Any]) -> str | None:
    """The director seat's name as `ao status` lists it (§4.9b *Acting by delegation*, *`decide`*, TD-3131): the
    newest seat record no resume superseded, each a record or its view; None with no director seat. A board's
    `Delegates:` line grants the seat by this name."""

    def get(r: Any, k: str) -> Any:
        return r.get(k) if isinstance(r, Mapping) else getattr(r, k, None)

    seats = [
        r
        for r in records
        if (get(r, "seat") or {}).get("trigger") == "prompt" and not get(r, "builtin") and not get(r, "superseded_by")
    ]
    if not seats:
        return None
    seat = max(seats, key=lambda r: str(get(r, "created") or ""))
    return str(get(seat, "name") or get(seat, "id") or "") or None


def gap_ask(e: Any) -> bool:
    """A mail entry about a gap key: one of its `--about`s (its `abouts`, else its `about`) is `<repo>#gap:<slug>`."""
    return any((p := parse(a)) is not None and p.kind == "gap" for a in (getattr(e, "abouts", None) or [e.about]))


def gap_of(e: Any) -> Ref | None:
    """A *File this?* ask's gap key: its first `--about` (its `abouts`, else its `about`) parsed, when that is a gap
    key; None for any other entry (§4.9b *A gap becomes a File this? question*)."""
    first = (getattr(e, "abouts", None) or [getattr(e, "about", None)])[0]
    p = parse(str(first or ""))
    return p if p is not None and p.kind == "gap" else None


def person_reply(ask: Any, inbox: Iterable[Any]) -> Any | None:
    """The person's latest `reply` to `ask` among `inbox` (the asker's own), or None while it is unanswered."""
    got = [e for e in inbox if e.from_ == PERSON_ID and e.kind == "reply" and e.reply_to == ask.id]
    return max(got, key=lambda e: str(e.at or "")) if got else None


def answer_label(ask: Any, reply: Any) -> str:
    """The label of the answer `reply` picked among `ask`'s (the words before its dash), "" for a typed reply."""
    i = getattr(reply, "answer", None)
    got = list(getattr(ask, "answers", None) or [])
    if not isinstance(i, int) or not 0 <= i < len(got):
        return ""
    return ledgerboard.split_answer(str(got[i]))[0].strip()


def files_it(ask: Any, reply: Any) -> bool:
    """The person's `reply` picked the ask's *File it* answer (§4.9b): a pick by number, its label `File it`, a
    ` (default)` mark read past; a typed reply never files."""
    return answer_label(ask, reply).removesuffix("(default)").strip() == FILE_IT


def filed_words(text: str) -> str:
    """What `ao td add --approved` files (§4.9b, §4.7): the ask's first two paragraphs — the gap in one sentence,
    then the what and why to file — blank-line separated, the evidence and the verdict after them left out."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", str(text or "").strip()) if p.strip()]
    return "\n\n".join(paras[:2])


def not_now_last(answers: Iterable[str]) -> bool:
    """A director `ask`'s answers end on the one that does nothing (§4.9b *a decision*): the last `--answer`'s label
    is `Not now` — the words before its dash, a ` (default)` mark read past; the words after it are the director's."""
    got = [str(a) for a in answers]
    if not got:
        return False
    return ledgerboard.split_answer(got[-1])[0] == NOT_NOW


# -- the readings: the repos by name, and what each ref is in them ------------------------------------------------


def by_name(readings: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The host agent's `repos` readings (keyed by root) by the registry's name."""
    out: dict[str, dict[str, Any]] = {}
    for root, r in (readings or {}).items():
        if isinstance(r, dict):
            out[str(r.get("name") or Path(str(root)).name)] = {**r, "root": str(r.get("root") or root)}
    return out


def _board_open_keys(reading: Mapping[str, Any]) -> set[str] | None:
    """The open, undecided board lines' keys of one repo reading; None where its board reading is absent or an
    error (unknown, never *closed*)."""
    got = reading.get("boards")
    if not isinstance(got, dict) or "error" in got:
        return None
    return {
        str(it["key"])
        for b in got.get("boards") or ()
        if isinstance(b, dict)
        for it in b.get("items") or ()
        if isinstance(it, dict) and it.get("key") and not it.get("decided") and not it.get("closed")
    }


def _entry_ids(reading: Mapping[str, Any]) -> set[str] | None:
    led = reading.get("ledger")
    if not isinstance(led, dict) or "error" in led or not isinstance(led.get("entries"), list):
        return None
    return {str(e.get("id")) for e in led["entries"] if isinstance(e, dict) and e.get("id")}


def question_open(ref: Ref, readings: Mapping[str, Any], since: datetime | None = None) -> bool | None:
    """Whether the entry `ref` names (`<repo>#TD-n`) holds a question that is the person's to answer: a moved repo's
    `decision` in one of `ledger.NEEDING`'s states (§4.4b *A delegate's answer*, TD-3622). None where no reading
    answers, and where one older than `since` shows none (a question asked after it is not yet in it)."""
    r = by_name(readings).get(str(ref.repo))
    led = (r or {}).get("ledger")
    if not isinstance(led, dict) or "error" in led or not isinstance(led.get("entries"), list):
        return None
    for n in led.get("needs") or ():
        if (
            isinstance(n, Mapping)
            and str(n.get("id")) == ref.key
            and n.get("kind") == "decision"
            and ledger_mod.persons_own(n)
            and n.get("state") in ledger_mod.NEEDING
        ):
            return True
    return False if _after(led, since) else None


def _open_prs(reading: Mapping[str, Any]) -> dict[int, dict[str, Any]] | None:
    prs = reading.get("prs")
    if not isinstance(prs, dict) or "error" in prs or not isinstance(prs.get("open"), list):
        return None
    return {int(p["number"]): p for p in prs["open"] if isinstance(p, dict) and isinstance(p.get("number"), int)}


def _after(part: Any, since: datetime | None) -> bool:
    """A reading part (`prs`, `ledger`, `boards`) taken after `since`; any where `since` is None. One with no readable
    `at` is never newer (review of #5164): a send it predates cannot be read closed from it."""
    if since is None:
        return True
    at = part.get("at") if isinstance(part, Mapping) else None
    t = instant(at)
    return t is not None and t > since


def ref_open(ref: Ref, readings: Mapping[str, Any], since: datetime | None = None) -> bool | None:
    """Whether `ref` is still open in the host agent's readings (§4.9b *What closes them*): a board line while it is
    on an open board undecided, an entry while its repo's ledger lists it, a PR while its repo's reading lists it
    open. None where no reading answers (a repo not registered, a reading in error): unknown, which closes nothing.
    A gap key is never closed by a reading (True). With `since` (the note's send), a reading taken before it never
    reads the ref closed (None): the send was checked live, so a ref filed or opened since that reading is not yet
    in it (review of #5164)."""
    if ref.kind == "gap":
        return True
    named = by_name(readings)
    if ref.kind == "board":
        # a board key names its line on whichever board holds it, so it is closed only when every registered repo's
        # board was read after the send and none lists it open; one board unread leaves it unknown (review of #5164)
        unread = False
        for r in named.values():
            keys = _board_open_keys(r)
            if keys is not None and ref.key in keys:
                return True
            if keys is None or not _after(r.get("boards"), since):
                unread = True
        return None if unread or not named else False
    r = named.get(str(ref.repo))
    if r is None:
        return None
    if ref.kind == "entry":
        ids = _entry_ids(r)
        if ids is None:
            return None
        return True if ref.key in ids else (False if _after(r.get("ledger"), since) else None)
    prs = _open_prs(r)
    if prs is None:
        return None
    return True if int(ref.key) in prs else (False if _after(r.get("prs"), since) else None)


def refs_closed(refs: Iterable[str], readings: Mapping[str, Any], since: datetime | None = None) -> bool:
    """Every ref a `watch` or `fyi` note names has closed in the readings (§4.9b *What closes them*): each that is not
    a gap key read closed, and at least one such — a note of gap keys alone is closed only by its days. A ref no
    reading answers, or one only a reading older than `since` (the note's send) misses, keeps it open."""
    parsed = [p for p in (parse(r) for r in refs) if p is not None and p.kind != "gap"]
    return bool(parsed) and all(ref_open(p, readings, since) is False for p in parsed)


# -- the watch's digest (§4.9b *Woken by the home*, §6 rule 3 `watch`) --------------------------------------------


def watch_digest(readings: Mapping[str, Any], inbox_ids: Iterable[str]) -> str:
    """`watch_seen`'s digest: over named fields alone, never a reading's times — of each repo, its open PRs by number,
    head and precheck state and its ledger entries by id and status; of each board, its open lines' keys; and the
    seat's open mail's ids. A reading that is absent or in error is digested as such, so its return is a change."""
    named = by_name(readings)
    out: dict[str, Any] = {}
    for name in sorted(named):
        r = named[name]
        prs = _open_prs(r)
        led = r.get("ledger") if isinstance(r.get("ledger"), dict) else None
        entries = (led or {}).get("entries") if isinstance((led or {}).get("entries"), list) else None
        out[name] = {
            "prs": None
            if prs is None
            else [
                [n, str(p.get("head") or ""), str(p.get("checks") or ""), bool(p.get("prechecked"))]
                for n, p in sorted(prs.items())
            ],
            "entries": None
            if entries is None
            else sorted(
                [str(e.get("id")), str(e.get("status") or "")] for e in entries if isinstance(e, dict) and e.get("id")
            ),
            "boards": None if (keys := _board_open_keys(r)) is None else sorted(keys),
        }
        if (led or {}).get("moved"):  # its questions are on its entries: a new one changes no status (§4.4b)
            out[name]["needs"] = sorted(
                [str(n.get("id")), str(n.get("kind")), str(n.get("state"))]
                for n in (led or {}).get("needs") or ()
                if isinstance(n, dict)
            )
    out["inbox"] = sorted(set(map(str, inbox_ids)))
    return hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:16]


# -- the live read at the send (§4.9b *Checked against the live state at the write*) -------------------------------


def _git(root: str, *args: str, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=timeout)


def _entry_live(root: str, rel: str, tid: str) -> str:
    """`open`, `closed` or `unknown` for entry `tid` on origin's default branch, fetched now: a split ledger's
    `<rel>/TD-n.md` open, `<rel>/archive/TD-n.md` closed; a one-file ledger's heading in the file or its archive."""
    fetched = workorders.fetch_origin(root)
    if not fetched.ok:
        return "unknown"
    head = f"origin/{fetched.branch}"
    if not Path(root, rel).suffix:
        for path, state in ((f"{rel}/{tid}.md", "open"), (f"{rel}/archive/{tid}.md", "closed")):
            if _git(root, "cat-file", "-e", f"{head}:{path}").returncode == 0:
                return state
        return "unknown"
    heading = re.compile(rf"^## {re.escape(tid)}:", re.M)
    for path, state in ((rel, "open"), (str(Path(rel).with_name(Path(rel).stem + "_archive.md")), "closed")):
        got = _git(root, "show", f"{head}:{path}")
        if got.returncode == 0 and heading.search(got.stdout):
            return state
    return "unknown"


def _board_live(root: str, key: str) -> str:
    """`open`, `closed` (done or decided) or `unknown` for board line `key` on origin's default branch, fetched now."""
    board, source = workorders.shown_board(root, fetch=True)
    if board is None or not source.startswith("origin/"):
        return "unknown"
    it = workorders.find(board, key)
    if it is None:
        return "unknown"
    return "closed" if it.closed is not None or it.decided is not None or any(x is it for x in board.closed) else "open"


def live(ref: Ref, named: Mapping[str, Mapping[str, Any]], here: Iterable[str]) -> tuple[str, str]:
    """One ref read at the send from its source (§4.9b): `(state, words)`, `state` one of `open`, `closed` and
    `unknown`, `words` what a refusal names (*merged*, *archived*, *done or decided*). A PR from the forge, a board line
    or an entry from origin's default branch fetched now. A gap key is checked only for its repo registered and
    checked out on the home's host (`here`, the roots checked out there). A board key is looked for in every
    registered repo checked out here."""
    roots = {str(Path(p).resolve()) for p in here}
    if ref.kind == "board":
        seen = "unknown"
        for r in named.values():
            root = str(r.get("root") or "")
            if not root or str(Path(root).resolve()) not in roots:
                continue
            got = _board_live(root, ref.key)
            if got == "open":
                return "open", ""
            if got == "closed":
                seen = "closed"
        return seen, "done or decided" if seen == "closed" else ""
    r = named.get(str(ref.repo))
    root = str((r or {}).get("root") or "")
    if r is None or not root or str(Path(root).resolve()) not in roots:
        return "unknown", ""
    if ref.kind == "gap":
        return "open", ""
    if ref.kind == "entry":
        rel = str(((r.get("ledger") or {}) if isinstance(r.get("ledger"), dict) else {}).get("path") or "docs/ledger")
        got = _entry_live(root, rel, ref.key)
        return got, "archived" if got == "closed" else ""
    row = reports.pr_state_row(root, int(ref.key))
    if row is None:
        return "unknown", ""
    return ("open", "") if row["state"] == "open" else ("closed", str(row["state"]))


# -- `direct`: the person's answer a director send to a seat carries (§4.9b *Acting by delegation*, TD-1938) ----------


def first_about(e: Any) -> str | None:
    """An entry's first `--about`: its `abouts`' first, else its `about`."""
    got = list(getattr(e, "abouts", None) or []) or [getattr(e, "about", None)]
    return str(got[0]) if got[0] else None


def direct_for_problem(
    for_: str, answer: Any, ask: Any, mine: Iterable[str], about: str | None, now: datetime, *, person: str
) -> str | None:
    """Why `for_` approves no `direct` send, or None when it approves this one (§4.9b *Acting by delegation*): `answer`
    the entry of that id found in the director's inboxes (None where none is), `ask` the question it answers (None
    where none is found), `mine` the director seat's record ids, `about` the send's first `--about`. The answer is the
    person's reply to one of the director's asks, not its last, doing-nothing answer, at most `FOR_DAYS` old, unused,
    and the ask's first `--about` is the send's. A typed reply is an answer; which option the send names is not
    compared, by design."""
    if answer is None:
        return (
            f"no answer {for_}: --for names the person's answer to one of your asks, its id as `ao inbox` prints it "
            "(design §4.9b *Acting by delegation*)"
        )
    if answer.from_ != person or answer.kind != "reply":
        return f"{for_} is no answer of the person's: a dismissal or a note approves nothing (design §4.9b)"
    if ask is None or ask.kind != "ask" or ask.from_ not in set(mine):
        return f"{for_} answers no ask of yours: an answer to another's question approves nothing (design §4.9b)"
    if answer.used_by:
        return f"already used: {answer.used_by} (design §4.9b *Acting by delegation*: one send each)"
    answers = list(ask.answers or [])
    if answer.answer is not None and answers and answer.answer == len(answers) - 1 and not_now_last(answers):
        return f"{for_} is the answer that does nothing ({NOT_NOW}): it approves nothing (design §4.9b)"
    given = instant(answer.at)
    if given is None or now - given > timedelta(days=FOR_DAYS):
        return f"{for_} is more than {FOR_DAYS} days old: ask again (design §4.9b *Acting by delegation*)"
    want = first_about(ask)
    if not about or about != want:
        return (
            f"{for_} approves work on {want or 'nothing named'}, not {about or 'a send with no --about'}: "
            "name the same first --about (design §4.9b *Acting by delegation*)"
        )
    return None
