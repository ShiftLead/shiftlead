"""Mail between sessions (TD-108 step 1): the host agent's half of design §4.10 — `msg`, `inbox`, threads,
kinds, bounds, outcomes, the person inbox's writes — as a mixin `HostAgent` inherits. Moved as written; the
state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import (
    adapters,
    agent_common,
    director_work,
    entryid,
    hosts,
    ledgerboard,
    mail,
    paths,
    person_words,
    seat_send,
    unanswered,
    workorders,
)
from sessionorc import held as held_mod
from sessionorc import ledger as ledger_mod
from sessionorc import queue as queue_mod
from sessionorc import settings as settings_mod
from sessionorc import work as work_mod
from sessionorc.agent_common import (
    FILL_CEILING,
    FILL_WINDOW,
    RpcError,
    _clean,
    _clean_answer,
    _oldest_first,
    _parse,
    _prune_tallies,
    _recent,
)
from sessionorc.instants import instant
from sessionorc.models import (
    ASK_KINDS,
    CITES_ON_AN_ASK,
    FOLDED_KINDS,
    MAIL_KINDS,
    PERSON,
    SYSTEM,
    VERDICTS,
    MailEntry,
    Session,
    Tally,
    has_work,
    is_ended,
    now_iso,
    reference_of,
)

log = logging.getLogger(__name__)

# design §4.9b *What it does* (TD-1576): the refusal of an `ask --pr` to a fact-check seat
FACT_CHECK_NO_PR = "a fact-check seat reads no PR as its reader (§4.9b): ask the reader your flow names"

# a node's registered checkouts, read for the send's `repo` stamp (§4.10, TD-1467): kept this long once read, waited
# on no longer than this at a send, and asked again no sooner than this after a node that did not answer
ROSTER_KEEP = timedelta(minutes=10)
ROSTER_WAIT = 2.0
ROSTER_RETRY = timedelta(minutes=1)


def _claim_about(rec: Any) -> str | None:
    """The sender's one live claim as a message's `about` (design §4.10, TD-748): its one declared
    claim, else its one derived claim, as `normalize_ref` wrote it; none when it holds none or several."""
    claimed = [p for p in rec.progress if p.status == "claimed"]
    for source in ("declared", "derived"):
        refs = list(dict.fromkeys(p.ref for p in claimed if p.source == source))
        if refs:
            return refs[0] if len(refs) == 1 else None
    return None


def _fold(value: str | None) -> str:
    """A matter's words as *One open copy of a question* compares them (§4.10, TD-1379): case and runs of
    white space folded, none read as empty."""
    return " ".join(str(value or "").split()).casefold()


def _shots(shots: Any, kind: str) -> list[str]:
    """A look's screenshots (design §4.10 *A look*, TD-292), checked whole before anything else is
    done with them: a list of repo-relative paths, each a `.png` directly under
    `docs/mockups/reviews/` (`mail.SHOT_RE`), at most `mail.SHOTS_MAX` once repeats are dropped, and
    only on a `steer` or an `ask`. Refused in words, never cleaned into another path: the page serves
    exactly that directory. Who it is addressed to is checked once the addressees are resolved."""
    if shots is None:
        return []
    raw = [shots] if isinstance(shots, str) else shots
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise RpcError("screenshots are a list of paths (design §4.10 *A look*)")
    if len(raw) > mail.SHOTS_MAX * 2:
        raise RpcError(f"a look names at most {mail.SHOTS_MAX} screenshots: {len(raw)} given (design §4.10)")
    looks: list[str] = []
    for x in raw:
        path = x.strip().removeprefix("./")
        if not mail.SHOT_RE.fullmatch(path):
            raise RpcError(
                f"{x[:120]!r} is not a screenshot a look can name: a .png directly under docs/mockups/reviews/ "
                "of your repo, its name letters, digits, '.', '_' and '-' (design §4.10 *A look*)"
            )
        if path not in looks:
            looks.append(path)
    if len(looks) > mail.SHOTS_MAX:
        raise RpcError(f"a look names at most {mail.SHOTS_MAX} screenshots: {len(looks)} given (design §4.10)")
    if looks and kind not in ("steer", "ask"):
        raise RpcError(f"screenshots ride only on a steer or an ask to the person, not a {kind} (design §4.10)")
    return looks


def _fillable(r: Session) -> bool:
    """Whether a question seat's record is one an `ask` reaches (§4.10 *A team or a repo as the address*,
    TD-1128): live or on call, or `closed` where rule 3 fills it — supervised, unattended, neither
    suspended nor sat out (`_seat_pass`'s own test), so an `ask` never waits on a seat nothing fills."""
    if r.state != "closed":
        return True
    return bool(r.supervised and r.unattended) and not r.suspended and not r.sit_out and not work_mod.sat_out(r)


def _key(records: Any, rec: Session) -> str:
    """A record's address in the graph (`id`, or `id@host` for another host's)."""
    return next((k for k, v in records.items() if v is rec), rec.id)


def _moved_to(records: Any, seat: list[Session], e: MailEntry, left: Session, dest: Session) -> list[str]:
    """A seat move's mark of `to` (§4.10 *A move outside a send saves the side the mail lands on first*, its mover,
    TD-2687): `dest` in place of `left` where `to` names `left`; where it does not (a kill cut a mark short), `dest`
    added and every record of the seat that no longer holds the entry in its inbox dropped. Every other name kept,
    none twice — so a copy a send put on two records of one seat stays named on both."""
    gone = {_key(records, left), left.id}
    here = _key(records, dest)
    if gone & set(e.to):
        out = [here if x in gone else x for x in e.to]
    else:
        drop = {
            n
            for h in seat
            if h is not dest and not any(x.id == e.id for x in h.inbox)
            for n in (_key(records, h), h.id)
        }
        out = [*(x for x in e.to if x not in drop), here]
    return list(dict.fromkeys(out))


def _hhmmz(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%H:%MZ")


def _when(raw: Any) -> datetime | None:
    """A replica's ISO time, or None where it is missing, unreadable, or names no zone: an unknown reset (review of
    #3094), never a crash in the send that reads it."""
    return instant(raw, no_offset="unreadable")


def seat_unable(r: Session, now: datetime, unfillable: dict[str, str] | None = None) -> str | None:
    """Why a record holding an `asks` seat cannot answer now, or None when it is able (§4.9b *A seat that
    cannot answer is routed around*, TD-1443): `stalled?` for two ticks running (`stalled_ticks`, node-owned,
    so no clock is compared across hosts); `limited` with its reset (`limited_reset`, kept for the spell)
    unknown, more than `ROUTE_AROUND_AFTER` away, or passed while the state stays `limited`; paused by the
    usage gate (`gated`) unless its `next` is within `ROUTE_AROUND_AFTER`; `exited` or `closed` where rule 3
    would not fill it this tick — not a supervised unattended seat, or the word the home's tick wrote in
    `unfillable` (*suspended*, *sat out*, *restart ceiling*, *profile gated*, *fill ceiling*). Runs on the
    home, reading the record's replica; an empty `unfillable` (before the first tick) means fillable."""
    wait = mail.ROUTE_AROUND_AFTER
    if r.state == "stalled?" and r.stalled_ticks >= 2:
        return "stalled?"
    if r.state == "limited":
        reset = _when(r.limited_reset)
        if reset is None:
            return "limited"
        if reset <= now or reset - now > wait:
            return f"limited, resets {_hhmmz(reset)}"
    gated = r.gated if isinstance(r.gated, dict) else None
    if gated is not None:
        nxt = _when(gated.get("next"))
        if nxt is None or nxt - now > wait:
            return "paused by the usage gate" + (f", until {_hhmmz(nxt)}" if nxt is not None else "")
    if is_ended(r):
        if not (r.supervised and r.unattended):
            return "not supervised"
        why = (unfillable or {}).get(r.id)
        if why:
            return why
    return None


def seat_able(r: Session, now: datetime, unfillable: dict[str, str] | None = None) -> bool:
    """Whether a question seat's record can answer now (§4.9b): `seat_unable` says nothing against it."""
    return seat_unable(r, now, unfillable) is None


pool_rank = mail.pool_rank  # §4.9b *A seat as an ordered pool* (TD-1476): read by the card too


def kept_since(e: MailEntry, *, inbox: bool) -> str | None:
    """When an entry's retention window runs from (design §4.10 *lifecycle*, stage 3): its expiry or close, else
    — in an inbox — its read, in an outbox its sending; a replied one from the reply (TD-1694). None: nothing
    ended it, so retention has no time to count from. `_keep` and the person inbox's age read it alike."""
    since = e.expired_at or e.closed_at or (e.read_at if inbox else e.at)
    replied = (e.outcome or {}).get("replied")
    if isinstance(replied, dict) and replied.get("at"):
        since = replied["at"]
    return since


def person_fyi_kept(e: MailEntry) -> bool:
    """A person-inbox entry the age and the cap pass over (design §4.10 *The person inbox sheds its own*, rule 3,
    TD-2639): an open question; one still owed an outcome (`owes_for`); a `blocked` outcome nobody answered; and one
    that retention counts from a time of its own (`kept_since`) — a closed question keeps its 12 hours and is
    deleted, never archived. A note the page draws under an open question is kept too: a director's `recommend`
    (`shows`, TD-1934) until its question closes and closes it; a director's `watch` until it closes (§4.9b *What
    closes them*), since its Read, its `done`, the one-open-copy check and the outbox copy look for it here; and the
    director's act record, awaiting its Dismiss or **Seen** or its seven days, and its digest, awaiting **Dismiss
    all** (TD-1936). A director's `fyi` is not kept."""
    o = e.outcome or {}
    return (
        e.open
        or e.owes_for(session_inbox=False)
        or (o.get("state") == "blocked" and not o.get("replied"))
        or kept_since(e, inbox=True) is not None
        or (e.shows in ("recommend", "watch", "act", "digest") and not e.closed_reason)
    )


def _roll(t: Tally, now: datetime) -> Tally:
    """A pair tally's window rolled forward in place: entries older than `PAIR_WINDOW` fall out, `count` the rest."""
    cutoff = now - mail.PAIR_WINDOW
    t.at = [x for x in t.at if _parse(x) >= cutoff]
    t.count = len(t.at)
    return t


def _replaces(outcome: dict[str, Any], intent: str) -> bool:
    """Does a send of `intent` (an outcome's state, or `thread`) take the place of a recorded outcome?
    Only a `blocked` one is replaced, and not by a second `blocked` (§4.10 *Outcomes*, TD-1694)."""
    return outcome.get("state") == "blocked" and intent in ("done", "dropped", "thread")


PASS_UP_TO_DIRECTOR = (
    "this pass goes to the org's director seat, which reads the asker's own text: send it again without "
    "--question (design §4.9b *The director answers what is passed up to it*)"
)
PASS_UP_QUESTION = (
    "a pass to the person carries --question: the asker's question in one plain sentence, then its context "
    "(design §4.9b)"
)


def _clean_question(question: Any) -> str:
    """A pass-up's `--question`, cleaned as an entry's text is with its paragraph breaks kept (§4.9b, TD-1846):
    each line `_clean`ed of ANSI and control bytes, never cut here — the caller refuses past `TEXT_CAP`."""
    lines = str(question or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(_clean(line, cap=len(line)).rstrip() for line in lines).strip()


FORM_NO_DEFAULT = "a form is filled, never pressed: it is no default — mark a complete answer (design §4.10)"

# §4.10 *An `ask` that lifts the person's gate* (TD-1829, built by TD-1833): the send's refusals, in its words
LIFT_SECTION = "(design §4.10 *An `ask` that lifts the person's gate*)"
LIFT_TO_PERSON = f"a lifting ask is put to the person directly — ao msg person --kind ask --lift … {LIFT_SECTION}"
_LIFT_ABOUT_RE = entryid.REF_RE


def lift_lines(lift: Any) -> list[str]:
    """`--lift`'s labels as given: one string or a list of strings, each stripped; anything else is refused."""
    given = [lift] if isinstance(lift, str) else lift
    if not isinstance(given, list) or any(not isinstance(x, str) for x in given):
        raise RpcError(f"--lift names an answer's label, one per --lift {LIFT_SECTION}")
    return [x.strip() for x in given]


def lift_closing(lifted: str | None, before: str | None) -> str:
    """The closing line a lifting reply's text gains (§4.10): *— the hold on TD-n is lifted*, or *— TD-n was no
    longer held*; '' on any other reply."""
    if lifted:
        return f"— the hold on {lifted.rpartition('#')[2]} is lifted"
    if before:
        return f"— {before.rpartition('#')[2]} was no longer held"
    return ""


def _form_reply(replied: MailEntry, text: str, answer: Any, form: Any) -> str:
    """A reply's form check (§4.10 *A form is filled, never pressed*, TD-1698), for every replier: with `form` (the
    index of the form pressed) that form's head is put back on the reply's first paragraph where it lacks it, and the
    rest is kept; an `answer` index naming a form is refused whatever words follow; and a first paragraph that is an
    offered form unfilled — as written, `<head>:` alone, or the head and a placeholder, the head in any case — is
    refused with *<head> needs its words*. Compared against each offered answer's label, never the stored line."""
    labels = mail.answer_labels(replied.answers)
    if form is not None:
        if answer is not None:
            raise RpcError("a form's press carries the words, not an answer's index (design §4.10)")
        if isinstance(form, bool) or not isinstance(form, int) or not 0 <= form < len(labels):
            raise RpcError(f"form is the index of one of {replied.id}'s {len(labels)} answers, not {form!r}")
        if not ledgerboard.is_form(labels[form]):
            raise RpcError(f"{labels[form]!r} is a complete answer, not a form: pick it (design §4.10)")
        head = mail.form_head_as_offered(labels[form])
        first, sep, rest = text.partition("\n\n")
        before, colon, _after = first.partition(":")
        if not (colon and " ".join(before.split()).lower() == " ".join(head.split()).lower()):
            first = f"{head}: {first}".rstrip()
        text = first + sep + rest
    elif (
        answer is not None
        and isinstance(answer, int)
        and not isinstance(answer, bool)
        and 0 <= answer < len(labels)
        and ledgerboard.is_form(labels[answer])
    ):
        raise RpcError(f"{mail.form_head_as_offered(labels[answer])} needs its words")
    try:
        ledgerboard.fill_form(text.split("\n\n", 1)[0], labels)
    except ledgerboard.Refused as e:
        raise RpcError(str(e)) from None
    return text


def handed_list(graph: Mapping[str, Any], only: str | None = None) -> list[dict[str, Any]]:
    """Work the person handed a session (§4.10 *An entry handed to a seat*, TD-218 slice 3), as the person's `inbox`
    read lists it beside the inbox — each holder's copy while it owes its outcome or came back `blocked`, with its
    `holder`, `holder_name` and `holder_state` — and the Queue's reading takes it for the handed cover (§4.5 screen
    12 *Three verbs: Have a session do it*, TD-1660): one list, so the Inbox and the Queue agree."""
    return [
        {**e.to_dict(), "holder": addr, "holder_name": r.name, "holder_state": r.state}
        for addr, r in graph.items()
        for e in r.inbox
        if e.handed_entry and (not only or e.id == only) and (e.owes or (e.outcome or {}).get("state") == "blocked")
    ]


def _builds(raw: Any) -> list[str] | None:
    """A page's `builds` (§4.4 *Go now lifts the design and its builds*, TD-2027) as a list of ids, None where none
    was sent; anything but a list of strings is refused."""
    if raw is None:
        return None
    if not isinstance(raw, list | tuple) or not all(isinstance(x, str) for x in raw):
        raise RpcError("builds is a list of entry ids (design §4.4 Go now)")
    return [str(x).strip().upper() for x in raw]


def send_fp(params: Mapping[str, Any]) -> str:
    """A send's content (design §4.10 *What survives a restart and a dropped link*, TD-2541): the `msg` call's
    parameters as sent, `again`, `nonce` and the caller left out by the caller, a parameter left unset dropped too,
    hashed as canonical JSON with sorted keys. Any argument that changes what the send means makes another `fp`."""
    sent = {k: v for k, v in params.items() if v is not None}
    raw = json.dumps(sent, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


# `_system_note`'s `fold` when its caller gave none: refused for a note to the person (§4.10 rule 2, TD-2640)
_NO_FOLD_GIVEN: Any = object()


def _unserved_held(mark: Mapping[str, Any], r: Session) -> dict[str, Any]:
    """`mail.read_when`'s `held` for a seat held while its repo reads unserved (§4.9d *A team whose repo is unserved
    is not started*, TD-2936): the mark's own `repo` and `lack`, never a stopped team's words."""
    return {
        "by": "unserved",
        "team": mark.get("team") or r.team,
        "unserved": {"repo": mark.get("repo") or "", "lack": list(mark.get("lack") or [])},
    }


@dataclass
class _Send:
    """One `msg` on its way through `_msg`'s steps: the call as it was made, then what each step read of it for
    the steps after. The fields to `remember` carry `_msg`'s own parameters' names."""

    sender: str
    text: str
    to: list[str] | str | None
    kind: str
    about: str | None
    reply_to: str | None
    bound: float | None
    cites: list[str] | None
    default: str | None
    answers: list[str] | str | None
    answer: Any
    outcome: str | None
    for_: str | None
    thread: str | None
    source: str | None
    pr: Any
    shots: Any
    verdict: Any
    subject: str | None
    shots_at: Any
    shots_ref: Any
    routed: dict[str, Any] | None
    handed: bool
    entry: dict[str, Any] | None  # a handed entry's fields, never the envelope
    form: Any
    lift: Any
    lift_first: dict[str, Any] | None
    builds: Any
    director: dict[str, Any] | None
    fp: str | None
    fold: bool
    remember: bool
    dry: bool
    lifting: dict[str, str] | None
    records: dict[str, Session]
    # -- the message by itself --
    carried: dict[str, Any] | None = None  # `entry`, copied before the send's first `await`
    me: Session | None = None
    stamped_repo: str | None = None
    looks: list[str] = field(default_factory=list)
    named: list[str] = field(default_factory=list)  # the addressees: rewritten by the thread, forwarding and a seat
    line: str = ""  # a steer's default, cleaned
    src: str | None = None
    picks: list[str] = field(default_factory=list)  # the suggested answers, cleaned
    lifts: list[str] | None = None
    # -- the thread it answers --
    replied: MailEntry | None = None
    copies: list[str] = field(default_factory=list)
    overrule: str = ""  # the answerer, when this replies to an *answered for you* FYI (§4.9b)
    remembered: dict[str, str] | None = None
    picked: int | None = None
    # -- what it follows up --
    settle: MailEntry | None = None
    taken: MailEntry | None = None  # the caller's own open question to a session, taken to the person
    onto: MailEntry | None = None  # a handed entry whose thread a question joins, its debt left standing
    direct: MailEntry | None = None  # the person's answer a director's `direct` send carries (§4.9b, TD-1938)
    state: str = ""  # the outcome reported
    warnings: list[str] = field(default_factory=list)  # said on the reply, never refused (§4.10, TD-1694)
    # -- who takes it --
    forwarded: dict[str, str] = field(default_factory=dict)
    seated: dict[str, str] = field(default_factory=dict)  # the seat's own id written → the record that takes it
    seat_words: dict[str, dict[str, Any]] = field(default_factory=dict)  # that record → `read_when`'s `extras`
    seat_of: dict[str, str] = field(default_factory=dict)  # that record → the seat's own id, `read_when`'s key
    to_fill: list[tuple[Session, str, str]] = field(default_factory=list)
    cited: list[str] = field(default_factory=list)
    # -- what it counts as --
    closes: bool = False
    counts: bool = False
    on_thread: MailEntry | None = None
    root: str = ""
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    advice: str | None = None
    fyi: bool = False
    fyi_id: str | None = None

    @property
    def held_first(self) -> bool:
        """The outcome's lift already holds the key."""
        return self.lift_first is not None and bool(self.lift_first.get("held"))


def _check_kind(kind: str, pr: Any) -> None:
    if kind in FOLDED_KINDS:
        raise RpcError(CITES_ON_AN_ASK)
    if kind not in MAIL_KINDS:
        raise RpcError(f"unknown message kind {kind!r}; kinds are: {', '.join(MAIL_KINDS)}")
    if pr is not None:
        # §4.9b *The reader* (TD-093): a PR put in front of its reader is a question
        if kind != "ask":
            raise RpcError(f"a PR number rides only on an `ask` (design §4.9b *The reader*), not a {kind}")
        if isinstance(pr, bool) or not isinstance(pr, int) or pr < 1:
            raise RpcError(f"`pr` is a pull request's number, a positive integer, not {pr!r}")


def _check_body(s: _Send) -> None:
    if s.form is not None and not s.reply_to:
        raise RpcError("a form is pressed on a reply: --reply-to <id> (design §4.10)")
    if not s.text and s.form is None:  # a form's empty fill is refused in its own words, below (TD-1698)
        raise RpcError("a message needs a body")
    cap = mail.TEXT_CAP
    if s.handed and str((s.entry or {}).get("key") or "").startswith("intake:"):
        cap = mail.HANDED_TEXT_CAP  # a long note is handed over whole (§4.9f *The hand-off*, TD-3635)
    if len(s.text.encode()) > cap:
        raise RpcError(f"message body over {cap} bytes: cite a `sends` id or a reference instead (design §4.10)")


def _sender_record(records: Mapping[str, Session], sender: str) -> Session | None:
    """The sender's record, None for the person; a sender the home has no record of sends nothing."""
    if sender == SYSTEM:
        raise RpcError(
            f"{SYSTEM!r} is the home's own name on a note about your message: no session sends as it (design §4.10)"
        )
    me = records.get(sender) if sender != PERSON else None
    if sender != PERSON and me is None:
        raise RpcError(f"{sender} cannot send mail: this host agent has no record of it (design §4.10)")
    return me


def _check_named(sender: str, named: list[str], looks: list[str]) -> None:
    if PERSON in named and sender == PERSON:
        raise RpcError("the person inbox is how a session reaches a person; a person's own note is a board line")
    if SYSTEM in named:
        raise RpcError(
            f"{SYSTEM!r} is the home's own name on a note about your message: it addresses nobody (design §4.10)"
        )
    if looks and named != [PERSON]:
        raise RpcError(
            "screenshots ride only on a steer or an ask to the person: a look is the person's (design §4.10)"
        )


def _default_line(kind: str, default: str | None) -> str:
    """A `steer` carries the one line it will go with, cleaned and capped as a `doing` line."""
    line = _clean(str(default or "").split("\n", 1)[0]).strip()[: mail.DEFAULT_CAP]
    if kind == "steer" and not line:
        raise RpcError(
            'a steer says what it will do unless told otherwise: --default "<the line you will go with>" (design §4.10)'
        )
    if kind != "steer" and line:
        raise RpcError(f"only a steer carries a default: {kind} says what it says (design §4.10)")
    if line and ledgerboard.is_form(line):
        raise RpcError(FORM_NO_DEFAULT)
    return line


def _source_line(source: Any, reply_to: str | None, sender: str) -> str | None:
    """Where a reply's answer is written down (§4.9b): one line, checked, never parsed."""
    if source is None:
        return None
    if not isinstance(source, str):
        raise RpcError("a source is one line of text (design §4.9b)")
    raw = source.strip()
    src = _clean(raw).strip()
    # every line break Python knows — `\r`, `\u2028` too — not only `\n`: `_clean` would
    # otherwise join two lines silently (review of PR #346)
    if not src or len(raw.splitlines()) > 1 or len(raw) > mail.SOURCE_CAP:
        raise RpcError(
            f"a source is one line of at most {mail.SOURCE_CAP} characters: the file and section, or "
            "the decision's date (design §4.9b)"
        )
    if not reply_to:
        raise RpcError("a source says where a reply's answer is written down: --reply-to <id> (design §4.9b)")
    if sender == PERSON:
        raise RpcError("a person's answer needs no source: it is the person's word (design §4.9b)")
    return src


def _offered_answers(answers: Any) -> list[str]:
    """The answers as sent, checked for shape and count before any of them is cleaned: RPC input is raw JSON from
    any local process, so it is a list of strings, and no more of them than could ever matter (`ANSWERS_MAX` kept
    plus as many again dropped as blanks or repeats)."""
    if answers is not None and not isinstance(answers, (str, list)):
        raise RpcError("answers must be a list of lines (design §4.10)")
    offered = [answers] if isinstance(answers, str) else list(answers or [])
    if any(not isinstance(a, str) for a in offered):
        raise RpcError("answers must be a list of lines (design §4.10)")
    if len(offered) > mail.ANSWERS_MAX * 2:
        raise RpcError(f"an ask carries at most four answers: {len(offered)} given (design §4.10)")
    return offered


def _suggested_answers(answers: Any, kind: str) -> list[str]:
    """The sender's likely answers: a field of its own, not counted toward `TEXT_CAP` (design §4.10 *Suggested
    answers*, TD-070). Each is cleaned more strictly than displayed text is (`_clean_answer`); one that cleans to
    nothing, or that repeats an earlier one exactly (compared after cleaning, case-sensitively), is dropped; a fifth
    is refused."""
    offered = _offered_answers(answers)
    picks: list[str] = []
    for raw in offered:
        one = _clean_answer(raw)
        if one and one not in picks:
            picks.append(one)
    if offered and kind not in ASK_KINDS:
        raise RpcError(f"only a question carries answers: a {kind} says what it says (design §4.10)")
    if len(picks) > mail.ANSWERS_MAX:  # the word below is `mail.ANSWERS_MAX`, which is 4
        raise RpcError(f"an ask carries at most four answers: {len(picks)} given (design §4.10)")
    for pick in picks:
        bare, marked = mail.answer_mark(mail.split_answer(pick)[0])
        if marked and ledgerboard.is_form(bare):
            raise RpcError(FORM_NO_DEFAULT)
    return picks


def _check_orphan_answer(s: _Send, replied: MailEntry) -> None:
    """The person's answer to a question whose asker is gone (§4.10 *A question about a reference outlives its
    asker*): it goes to the board and to whoever holds the reference, never to a record that is not there."""
    if s.kind != "reply" or s.named:
        raise RpcError(f"{s.reply_to} is orphaned: the person answers it with a reply alone (design §4.10)")
    answer = s.answer
    if answer is not None and (
        isinstance(answer, bool)
        or not isinstance(answer, int)
        or not 0 <= answer < len(replied.answers)
        or not mail.picks_answer(s.text, replied.answers[answer])
    ):
        raise RpcError("that is not one of the suggested answers, word for word (design §4.10)")
    if s.lifting is not None or s.dry or s.lift_first is not None:  # never the orphan road from a lift
        raise RpcError(f"{s.reply_to}'s asker is gone (design §4.10)")
    if s.remember:
        # its answer goes to the board and the reference's holders, never the director: said, not dropped
        # (§4.9b *Remember this*, review of #5163)
        raise RpcError(
            f"{s.reply_to}'s asker is gone, so its answer goes to the board and reaches no director: "
            "Remember this is not kept on it — answer without the tick (design §4.9b *Remember this*)"
        )


def _thread_addressees(s: _Send, replied: MailEntry) -> None:
    """Who a reply goes to where it names nobody, and who is copied."""
    if not s.named and replied.answered:
        # A reply to an *answered for you* FYI (§4.9b) — the Overrule path — goes to the
        # asker with a copy to the answerer, on the question's own thread: the ordinary
        # default below would send it to the answerer, who filed the FYI.
        s.named = [str(replied.answered.get("asker") or "")]
        s.overrule = str(replied.answered.get("answerer") or "")
    if not s.named:
        if replied.from_ == PERSON and s.sender == PERSON:
            raise RpcError(f"{s.reply_to} is a person's own message: name the addressee")
        s.named = [replied.from_]  # a session answering a person answers into the person inbox
    # replies in a copied thread are copied to the same set (design §4.10): the thread's
    # copies — a copy that failed to land included, so the set is the one meant — and its
    # other addressees, so the other controller of an `ask` to two sees how it was settled
    same_set = dict.fromkeys([*replied.copies, *replied.copies_failed, *replied.to, replied.from_])
    if s.overrule:
        same_set = {s.overrule: None}
    s.copies = [x for x in same_set if x not in (s.sender, PERSON, *s.named)]


def _picked(s: _Send) -> int | None:
    """A reply may *pick* one of the answers the entry it answers carries (§4.10, TD-070). **The home checks it**:
    `answer` must index the `answers` of the entry `reply_to` names and `text` must equal that answer exactly — or be
    that answer, a blank line, and the replier's own words after it (`--pick <n> "text"`) — else the reply is
    refused — a session can call this RPC directly, and a receiver must not be asked to trust an index the text does
    not bear out. Everything else about the reply is unchanged: same gate, same tallies, same close (`replied`), same
    wake."""
    answer, replied = s.answer, s.replied
    if answer is None:
        return None
    no = "that is not one of the suggested answers"
    if replied is None:
        raise RpcError(f"{no}: an answer picks one on an entry — name it with --reply-to <id> (design §4.10)")
    if isinstance(answer, bool) or not isinstance(answer, int):
        raise RpcError(f"{no}: the index is a whole number, counted from 0 (design §4.10)")
    if not replied.answers:
        raise RpcError(f"{no}: {replied.id} carries no answers at all (design §4.10)")
    if not 0 <= answer < len(replied.answers):
        raise RpcError(f"{no}: {replied.id} carries {len(replied.answers)} of them (design §4.10)")
    said = replied.answers[answer]
    # `text` is stripped above, so words after the blank line are never blank; the answer is the
    # stored line or the label its reader drew (§4.10 *The answers' split*, TD-913)
    if not mail.picks_answer(s.text.split("\n\n", 1)[0], said):
        raise RpcError(f"{no}: the text of a picked answer is that answer, word for word (design §4.10)")
    return answer


def _check_lift_first(s: _Send) -> None:
    if s.sender != PERSON or s.kind != "reply" or s.replied is None or s.answer is not None or s.form is not None:
        raise RpcError("the outcome's lift and reply is the person's plain reply to its question alone")


def _lifting_label(s: _Send) -> str | None:
    """The person's lifting answer (§4.10 *An `ask` that lifts the person's gate*, TD-1833): the label, where this
    is an open ask's answer whose label its `lift` names, on the first run of a send; else None."""
    replied = s.replied
    if (
        s.lifting is None
        and not s.dry
        and s.sender == PERSON
        and s.kind == "reply"
        and replied is not None
        and replied.kind == "ask"
        and replied.open
        and not replied.orphaned
        and replied.lift
        and s.picked is not None
        and (label := mail.answer_labels([replied.answers[s.picked]])[0]) in replied.lift
    ):
        return label
    return None


def _check_verdict(s: _Send) -> None:
    """A reader's verdict on a PR's ask (§4.9c, TD-315 slice 1): a word, never read from the text."""
    replied, verdict = s.replied, s.verdict
    reads_pr = s.kind == "reply" and replied is not None and replied.kind == "ask" and replied.pr is not None
    three = " | ".join(VERDICTS)
    if verdict is not None:
        if not reads_pr:
            raise RpcError(
                f"a verdict rides only on a reply to an ask that carries a PR (design §4.9c), not this {s.kind}"
            )
        if verdict not in VERDICTS:
            raise RpcError(f"a verdict is one of {three}, not {verdict!r} (design §4.9c)")
    elif reads_pr and s.sender != PERSON:
        raise RpcError(
            f"a reply to PR #{replied.pr}'s ask says what the read came to: --verdict {three} — pass, nothing "
            "against it and not merged; merged, you merged it; findings, the text says what (design §4.9c)"
        )


def _check_addressee_count(s: _Send) -> None:
    """Some addressees and not too many; and what a person is asked (design §4.10, 2026-09-19): alone,
    unbounded."""
    if not s.named:
        raise RpcError("a message names its addressees: there is no broadcast (design §4.10)")
    if len(s.named) > mail.RECIPIENT_CAP:
        raise RpcError(
            f"{len(s.named)} addressees is more than the cap of {mail.RECIPIENT_CAP} (design §4.10: no broadcast)"
        )
    if PERSON in s.named:
        if s.kind in ("ask", "steer") and len(s.named) > 1:
            raise RpcError(
                f"the person is asked alone: a {s.kind} naming the person names nobody else — send it to the "
                f"person on its own, and a note to the others (design §4.10)"
            )
        if s.kind == "ask" and s.bound is not None:
            raise RpcError(
                "an ask to the person carries no bound and never expires: send a steer with --default "
                "<the line you will go with> --bound <seconds> if you can go on without an answer "
                "(design §4.10)"
            )


def _check_person_text(s: _Send) -> None:
    """Text a person reads is checked at its writer (§4.10, TD-1846): an `ask` or `steer` the sender named to the
    person, never one `_route_around` turned to the person (a seat's text, drawn folded); after the sender,
    addressee and bounds checks and before the owed outcomes, the depths and one open copy, so one reply lists every
    problem and a refused send counts nothing."""
    if mail.PERSON_TEXT_CHECK and PERSON in s.named and s.kind in ("ask", "steer") and not s.routed:
        if s.sender == PERSON:
            return
        problems = mail.person_text_problems(
            s.text, kind=s.kind, answers=s.picks, default=s.line or None, look=bool(s.looks)
        )
        if refused := [p.line for p in problems if p.refuse]:
            raise RpcError("\n".join(refused))
        s.warnings.extend(p.line for p in problems if not p.refuse)


def _set_on(e: MailEntry, fields: Mapping[str, Any]) -> None:
    """One copy's part of `_mark`: `pending=<id>` appends to the list; anything else is set."""
    for k, v in fields.items():
        if k == "pending":
            if v not in e.pending:
                e.pending.append(v)
        else:
            setattr(e, k, v)


def _pass_picks(recommend: str, answers: list[str] | str | None) -> tuple[str, list[str]]:
    """A pass-up's recommendation and its suggested answers, the recommendation first (§4.9b)."""
    line = _clean(str(recommend or "").split("\n", 1)[0]).strip()[: mail.DEFAULT_CAP]
    if not line:
        raise RpcError('a question goes up with your recommendation: --recommend "<one line>" (design §4.9b)')
    if answers is not None and not isinstance(answers, (str, list)):
        raise RpcError("answers must be a list of lines (design §4.10)")
    offered = [answers] if isinstance(answers, str) else list(answers or [])
    if any(not isinstance(a, str) for a in offered) or len(offered) > mail.ANSWERS_MAX * 2:
        raise RpcError("answers must be a list of at most four lines (design §4.10)")
    picks: list[str] = []
    for raw in [line, *offered]:  # the recommendation is the first suggested answer (§4.9b)
        one = _clean_answer(raw)
        if one and one not in picks:
            picks.append(one)
    if len(picks) > mail.ANSWERS_MAX:
        raise RpcError(
            f"a question carries at most four answers, the recommendation among them: {len(picks)} given (design §4.10)"
        )
    return line, picks


def _check_passed_question(asked: str, picks: list[str]) -> list[str]:
    """The passer's question held to §4.10 *Text a person reads is checked at its writer*, rules 1, 2 and 4: a
    problem of rules 1 and 2 refuses the pass, rule 4's lines come back as the warnings."""
    if len(asked.encode()) > mail.TEXT_CAP:
        raise RpcError(f"--question is over {mail.TEXT_CAP} bytes: say it shorter, never cut (design §4.9b)")
    if not mail.PERSON_TEXT_CHECK:
        return []
    problems = mail.person_text_problems(asked, kind="ask", answers=picks)
    if refused := [p.line for p in problems if p.refuse]:
        raise RpcError("\n".join(refused))
    return [p.line for p in problems if not p.refuse]


def _not_the_directors(refs: list[str], shows: str | None) -> None:
    """What the director seat's sends alone carry, refused on any other's."""
    if shows is not None:
        raise RpcError("--shows is the director seat's alone (design §4.9b *What it tells the person*)")
    if len(refs) > 1:
        raise RpcError("a second --about is the director seat's alone (design §4.9b, §4.7)")


class MailMixin:
    # -- mail (design §4.10, TD-052 step 1) ------------------------------------------------------

    async def rpc_msg(
        self,
        text: str,
        to: list[str] | str | None = None,
        kind: str | None = None,
        about: str | None = None,
        reply_to: str | None = None,
        bound: float | None = None,
        cites: list[str] | None = None,
        default: str | None = None,
        answers: list[str] | str | None = None,
        answer: Any = None,
        outcome: str | None = None,
        for_: str | None = None,
        thread: str | None = None,
        nonce: str | None = None,
        caller: Any = None,
        source: str | None = None,
        pr: Any = None,
        shots: Any = None,
        verdict: Any = None,
        subject: str | None = None,
        team: str | None = None,
        repo: str | None = None,
        shots_at: Any = None,
        shots_ref: Any = None,
        form: Any = None,
        lift: Any = None,
        lift_first: Any = None,
        builds: Any = None,
        shows: str | None = None,
        again: Any = None,
        remember: Any = None,
    ) -> dict[str, Any]:
        """`ao msg <to>… "…" [--kind] [--about] [--reply-to]` (design §4.10): put an attributed
        entry in each addressee's inbox. Nothing is typed anywhere. Gated by §4.10's graph, never
        by invariant 11 — messaging is not acting — and bounded as that section lists: a recipient
        cap on the addressees the sender named, all or nothing across them, a copy to the other
        controllers of the session it is `about` (exempt from both), the exchange bound per thread
        and per pair, the mailbox depth, the body cap, and an `ask`'s wall-clock bound. `bound` is
        the `ask`'s, in seconds, else `mail.ASK_BOUND` — and an `ask` to the person carries none at
        all (§4.10 *What a person is asked*, 2026-09-19): `default` is a `steer`'s, required on it.
        `answers` are the sender's likely answers on a question, and `answer` the zero-based index
        of the one a reply picked (§4.10 *Suggested answers*, 2026-09-20, TD-070). A session's send repeated
        lands once (§4.10 *What survives a restart and a dropped link*, TD-2541): its parameters as sent hash to `fp`
        (`send_fp`), and one matching an open entry of its own outbox landed within `SEND_KEY_SECONDS` answers as that
        send did, with `repeat`, writing nothing (`_repeat`) — looked for before any check and again after the last
        await; `again` skips the match, and `nonce` is accepted and ignored. `source` is where a reply's answer is
        written down (§4.9b): such a reply is filed to the person as *answered for you*. The reply
        names what landed, what was copied, and what was forwarded to a resumed successor.
        `team` or `repo` in place of `to` addresses that team's or repo's question seat, resolved here
        from the records (§4.10 *A team or a repo as the address*, TD-1000), and the kind is then an
        `ask` unless given. `form` is the index of the form a reply's press filled (§4.10 *A form is filled, never
        pressed*, TD-1698): the form's head is put back on the reply's first paragraph; an `answer` index naming a
        form, and a reply whose first paragraph is an offered form unfilled, are refused with *<head> needs its
        words*, and a form is never a steer's `default` nor an answer marked ` (default)`. `lift` is the labels of an
        `ask`'s answers that lift its `about` entry's `decision (<p>)` on the person's press (§4.10 *An `ask` that
        lifts the person's gate*, TD-1833): such an ask is put to the person directly, never to a team or a repo.
        `builds` is the held builds a page drew on a lifting answer's **Go now** (§4.4 *Go now lifts the design and its
        builds*, TD-2027): honoured only on a reply that lifts, dropped on an orphaned ask's answer, refused on any
        other; a reply that lifts with none (`ao msg`'s) lifts the set as read at the answer.

        `about` is one ref, or a list of them on the director seat's sends alone, and `shows` a director note's kind
        (§4.9b *The director works for the person*, TD-1934): `_director_checks` reads each ref live at the send.

        `remember` is the person's **Remember this** tick (§4.9b *Remember this*, TD-663): on their reply to a question
        the director passed, or an Overrule of a director's sourced answer, and refused on any other send."""
        if lift_first is not None:
            # §4.4 *The outcome's lift and reply* (TD-1879): the home's own input, which `ledger_lift_reply` alone
            # passes — named here so the dispatcher's skew rule never drops it into a plain reply
            raise RpcError("lift_first is the outcome's lift and reply's own: press Lift the hold (ledger_lift_reply)")
        fp = send_fp({k: v for k, v in locals().items() if k not in ("self", "caller", "nonce", "again")})
        sender = PERSON if mail.is_person(caller) else str(caller)
        fold = sender != PERSON and not again  # a person's send is never folded (§4.10)
        if fold and (first := self._repeat(sender, fp)) is not None:
            return first
        kind = kind or ("ask" if team or repo else "note")
        # TD-658: a PR handed to its reader is green first — read before anything is written
        if team or repo:
            to = await self._seat_address(to, team, repo, lift)
        self._no_pr_to_a_fact_check_seat(kind, pr, to)
        about, extra = await self._director_checks(
            sender, self._reply_addressee(sender, to, reply_to), kind, about, shows, reply_to, answers, outcome
        )
        if str(extra.get("joins") or "").startswith("m-") or extra.get("ends"):
            reply_to = None  # a recommend's join or a done note's wait, never a reply in the sender's inbox (§4.9b)
        said = await self._checks_at_ask(sender, kind, pr)
        to, routed = self._route_around(sender, to, kind, pr, reply_to, thread)
        if routed and pr is not None:
            answers = None  # a reader's routed ask carries no suggested answers (§4.9b)
        try:
            result = await self._msg(
                sender,
                text,
                to,
                kind,
                about,
                reply_to,
                bound,
                cites,
                default,
                answers,
                answer,
                outcome,
                for_,
                thread,
                source,
                pr,
                shots,
                verdict,
                subject,
                shots_at,
                shots_ref,
                routed,
                form=form,
                lift=lift,
                builds=builds,
                director=extra or None,
                fp=fp,
                fold=fold,
                remember=bool(remember),
            )
        except RpcError as e:
            if extra and str(e).startswith(mail.PERSON_FULL_LEAD):
                self._watch_refused(sender)
            raise
        if result.get("repeat"):
            return result
        self._after_send(result, extra, routed, said)
        return result

    async def _seat_address(self, to: Any, team: str | None, repo: str | None, lift: Any) -> list[str]:
        """The addressee of a send put to a team's or a repo's question seat, which is the whole address."""
        if to:
            raise RpcError("a team or a repo is the whole address: name no addressee beside it (design §4.10)")
        if team and repo:
            raise RpcError("--team or --repo, not both: each is the whole address (design §4.10)")
        if lift:
            raise RpcError(LIFT_TO_PERSON)
        return [self._address(await self._question_seat(team=team, repo=repo))]

    def _after_send(
        self, result: dict[str, Any], extra: Mapping[str, Any], routed: Mapping[str, Any] | None, said: str | None
    ) -> None:
        """What a landed send's reply and records gain: a done note's wait ended, the route taken, the checks' line."""
        if extra.get("ends") and result.get("entry", {}).get("id"):
            # a done note ends its wait on the thread (§4.9b *a wait*): the wait and the note close, drawn nowhere
            at = now_iso()
            for mid in (str(extra["ends"]), str(result["entry"]["id"])):
                self._close_director_note(mid, "done", at)
        if routed:
            result["routed"] = dict(routed)
        if said:  # one line from the home, not a refusal: the CLI prints `advice`
            result["checks_said"] = said
            result["advice"] = f"{result['advice']}\n{said}" if result.get("advice") else said

    def _is_director_seat(self, sender: str) -> Session | None:
        """The director seat's record when `sender` is it (§4.9d *How each one runs*: the seat on `prompt` with no
        `builtin`), else None."""
        r = self._graph().get(sender) if sender not in (PERSON, SYSTEM) else None
        return r if r is not None and director_work.director_seat(r) else None

    def _director_mine(self, records: Mapping[str, Session], sender: str) -> set[str]:
        """The director seat's records along its `superseded_by` chain, by id and address: whose inboxes hold the
        person's answers and whose outboxes the asks they answer (§4.9b *Acting by delegation*)."""
        mine = {k for k in records if sender in mail.chain(records, k, self._successor)}
        return mine | {self._address(records[k]) for k in mine}

    def _direct_for(
        self, sender: str, for_: str, kind: str, named: list[str], about: Any, records: Mapping[str, Session]
    ) -> MailEntry:
        """A `--for` with no `--outcome` (§4.9b *Acting by delegation* `direct`, §4.7, TD-1938): the director seat's
        alone, while `direct` is delegated and `director.work` is on, on a `steer`, `note` or `ask` to sessions, never
        the person. `for_` is the person's answer to one of the director's asks — not its last, doing-nothing answer,
        at most `FOR_DAYS` old, unused — whose ask's first `--about` is this send's; the answer entry is returned,
        and each refusal names its fact (`director_work.direct_for_problem`)."""
        me = self._is_director_seat(sender)
        if me is None:
            raise RpcError(
                "--for names the question an outcome settles: give it one, --outcome done|blocked|dropped "
                "(design §4.10 *Outcomes*); a --for with no outcome is the director's under direct (§4.9b)"
            )
        if not (settings_mod.director_directs(settings_mod.load()) and has_work(me.capabilities)):
            raise RpcError(director_work.DIRECT_OFF)
        if kind not in director_work.DIRECT_KINDS:
            raise RpcError(f"a --for send is a {', '.join(director_work.DIRECT_KINDS)}, not a {kind} (design §4.9b)")
        if PERSON in named or not named:
            raise RpcError("a --for send goes to the seats whose work it is, never the person (design §4.9b)")
        mine = self._director_mine(records, sender)
        answer = next((e for k in mine if k in records for e in records[k].inbox if e.id == for_), None)
        ask = None
        if answer is not None and answer.reply_to:
            ask = next((e for e in self.person_inbox if e.id == answer.reply_to), None) or next(
                (e for k in mine if k in records for e in records[k].outbox if e.id == answer.reply_to), None
            )
        first = director_work.abouts(about)[:1]
        problem = director_work.direct_for_problem(
            for_, answer, ask, mine, first[0] if first else None, datetime.now(UTC), person=PERSON
        )
        if problem is not None:
            raise RpcError(problem)
        assert answer is not None
        return answer

    def _direct_mark(self, e: MailEntry) -> bool:
        """`[director]` on `e` (§4.10, TD-1938): sent under `direct` by the director seat, read live — `direct` still
        delegated and `director.work` on, the sender still the director seat; else it reads `[other]`."""
        if not e.direct_for or self._is_director_seat(str(e.from_)) is None:
            return False
        return settings_mod.director_directs(settings_mod.load())

    def _director_works(self, r: Session) -> bool:
        """`director.work` is on and the seat holds its `work` grant (§4.8, §4.9b *On by the person's choice*)."""
        return settings_mod.director_works(settings_mod.load()) and has_work(r.capabilities)

    def _watch_refused(self, sender: str) -> None:
        """A director send to the person refused for the person inbox's depth (§4.9b *Woken by the home*): the watch
        fill's `watch_seen` digest put back to the one before it, so the next interval reads again."""
        r = self._is_director_seat(sender)
        seen = r.watch_seen if r is not None and isinstance(r.watch_seen, dict) else None
        if r is None or seen is None or seen.get("digest") == seen.get("was"):
            return
        r.watch_seen = {**seen, "digest": seen.get("was")}
        log.info("%s: a send to the person refused for its depth — its watch reads again", r.id)
        self._save(r)

    async def _director_checks(
        self,
        sender: str,
        to: Any,
        kind: str,
        about: Any,
        shows: str | None,
        reply_to: str | None,
        answers: Any,
        outcome: str | None,
    ) -> tuple[str | None, dict[str, Any]]:
        """The director's sends to the person, checked against the live state at the write (§4.9b *Checked against
        the live state at the write*, *What it tells the person is a Queue item*, §4.7, TD-1934). Returns the first
        `--about` (the envelope's `about`) and, on a director send to the person under `work`, `{abouts, shows,
        joins}` for the envelope; `{}` for every other send, whose `--about` stays one ref, unchecked.

        A non-director's `--shows` or second `--about` is refused; with `director.work` off, the director's too
        (*director.work is off*). On, a send to the person needs `--about`, each a board key, an entry, a PR or a gap
        key, read live (a PR from the forge, a board line or an entry from origin fetched now; a gap key's repo
        registered and checked out here): one closed is refused *stale about*, one unknown *unknown about*. A `--shows
        done` note and an outcome report are not read. A plain note whose one `--about` is a session is a prompt
        passed up: refused *stale about* unless that session's permission prompt still waits, and checked no further.
        One whose kind and first `--about` match an open item of the
        seat's is refused *already open*; a gap key on an ask, one the seat asked in the last thirty days *already
        asked*. A director `ask` must end on `Not now`. A `recommend` joins its question: `--reply-to` a seat's open
        ask or steer to the person, else a first `--about` that is an open `decide` line (*no open question*)."""
        refs = director_work.abouts(about)
        first = refs[0] if refs else None
        if isinstance(about, str) or about is None:
            first = str(about).strip() if about else None
        named = [to] if isinstance(to, str) else list(to or [])
        me = self._is_director_seat(sender)
        if me is None:
            _not_the_directors(refs, shows)
            return first, {}
        if self._no_item_of_the_seats(me, refs, shows, named, outcome):
            return first, {}
        if kind == "note" and shows is None and len(refs) == 1 and (held := self._graph().get(self._addr(refs[0]))):
            return self._prompt_passed_up(held, refs[0]), {}
        if shows is not None and (kind != "note" or shows not in director_work.SHOWS):
            raise RpcError(f"--shows is {', '.join(director_work.SHOWS)} on a note (design §4.9b, §4.7)")
        if shows == "done":
            return self._done_note(me, refs, reply_to)
        parsed = self._director_refs(refs, kind, shows, answers)
        self._already_open(me, refs, parsed, kind, shows)
        joins = self._recommend_joins(refs[0], reply_to) if shows == "recommend" else None
        await self._refs_live(refs, parsed)
        return refs[0], {"abouts": refs, "shows": shows, "joins": joins}

    def _no_item_of_the_seats(
        self, me: Session, refs: list[str], shows: str | None, named: list[Any], outcome: str | None
    ) -> bool:
        """Whether the director seat's send is no item of its own, so goes unchecked: `director.work` off, one not to
        the person, or an outcome report; refused where it carries what only an item carries."""
        if not self._director_works(me):
            if shows is not None or len(refs) > 1:
                raise RpcError(director_work.WORK_OFF)
            return True
        if PERSON not in named:
            if shows is not None:
                raise RpcError("--shows is on the director's notes to the person (design §4.9b)")
            if len(refs) > 1:
                raise RpcError("a second --about is on the director's sends to the person (design §4.9b)")
            return True
        return bool(outcome)  # an outcome report closes a debt: it is no item (§4.10 *Outcomes*)

    def _prompt_passed_up(self, held: Session, ref: str) -> str:
        """A prompt passed up (§4.9b *Checked against the live state*): --about the session whose permission prompt
        waits, read live from its record; a pass, drawn as any note is, and no item of the seat's."""
        if not self._permission_pending(held):
            raise RpcError(f"stale about: {ref} has no prompt pending (design §4.9b): its prompt was answered")
        return held.id

    def _done_note(self, me: Session, refs: list[str], reply_to: str | None) -> tuple[str | None, dict[str, Any]]:
        """A done note ends one of the seat's open waits, named by --reply-to, on its thread, its refs unread
        (§4.9b *a wait*): its --about is the wait's where it names none."""
        wait = next(
            (
                e
                for e in self.person_inbox
                if e.id == reply_to and e.from_ == self._address(me) and e.shows == "watch" and not e.closed_reason
            ),
            None,
        )
        if wait is None:
            raise RpcError(
                "a done note ends one of your open waits: --reply-to <the watch note's id>, from "
                "`ao inbox --sent` (design §4.9b *a wait*)"
            )
        return (refs or wait.abouts or [wait.about])[0], {
            "abouts": refs or list(wait.abouts or [wait.about]),
            "shows": "done",
            "joins": None,
            "ends": wait.id,
            "root": wait.root or wait.id,
        }

    def _director_refs(self, refs: list[str], kind: str, shows: str | None, answers: Any) -> list[director_work.Ref]:
        """A director send's refs parsed, after the refusals its own words settle."""
        if not refs:
            raise RpcError(
                "the director's sends to the person name what they are about: --about board:<key>, <repo>#TD-n, "
                "<repo>#<n> or <repo>#gap:<slug>, repeatable (design §4.9b)"
            )
        parsed = [director_work.parse(r) for r in refs]
        if bad := [r for r, p in zip(refs, parsed, strict=True) if p is None]:
            raise RpcError(f"unknown about: {', '.join(bad)} (a board key, <repo>#TD-n, <repo>#<n>, <repo>#gap:<slug>)")
        known = [p for p in parsed if p is not None]
        if shows == "watch" and all(p.kind == "gap" for p in known):
            raise RpcError("a watch names at least one ref that is not a gap key (design §4.9b *a wait*)")
        if kind == "ask" and not director_work.not_now_last(
            [answers] if isinstance(answers, str) else list(answers or [])
        ):
            raise RpcError(
                "a director ask ends on the answer that does nothing: its last --answer labelled "
                f"'{director_work.NOT_NOW} — …' (design §4.9b *a decision*)"
            )
        return known

    def _already_open(
        self, me: Session, refs: list[str], parsed: list[director_work.Ref], kind: str, shows: str | None
    ) -> None:
        """One open copy of the seat's item, and a gap asked once in thirty days."""
        mine = [e for e in self.person_inbox if e.from_ == self._address(me) and not e.closed_reason]
        mine = [e for e in mine if e.kind in ASK_KINDS and e.open or e.kind == "note"]

        def first(abouts: list[Any]) -> list[str]:  # one entry however it was spelled when sent (§4.4)
            return [queue_mod.held_spelling(str(a)) for a in abouts[:1]]

        same = [e for e in mine if e.kind == kind and e.shows == shows and first(e.abouts or [e.about]) == first(refs)]
        if same:
            raise RpcError(f"already open: {same[0].id} (design §4.9b *One open copy*)", open=same[0].id)
        if kind == "ask" and parsed[0].kind == "gap":
            month = datetime.now(UTC) - timedelta(days=30)
            asked = [
                e
                for e in me.outbox
                if e.kind == "ask"
                and refs[0] in (e.abouts or [e.about])
                and e.closed_reason not in director_work.UNASKED
                and e.at
                and _parse(e.at) >= month
            ]
            if asked:
                raise RpcError(f"already asked: {asked[0].id} (design §4.9b *A gap*)", open=asked[0].id)

    def _reply_addressee(self, sender: str, to: Any, reply_to: str | None) -> Any:
        """The addressee a director send is checked against (§4.9b, review of #5164): `to` as given, else, on a
        reply with no addressee, the one `_msg` defaults it to — the replied entry's sender, the person included —
        so a reply that reaches the person meets the checks a send naming `person` does."""
        if to or not reply_to or (me := self._is_director_seat(sender)) is None:
            return to
        held = next((e for e in me.inbox if e.id == reply_to), None)
        if held is None or held.answered:
            return to  # `_msg` refuses it, or sends it to the asker of an *answered for you* FYI
        return [held.from_]

    def _recommend_joins(self, first: str, reply_to: str | None) -> str:
        """A `recommend`'s question (§4.9b *a recommendation*): `--reply-to` a seat's open `ask` or `steer` in the
        person inbox, else its first `--about` an open `decide` line in the boards reading, or a moved repo's entry
        whose `decision` is the person's to answer (§4.4b *A delegate's answer*, TD-3622); refused otherwise."""
        if reply_to:
            q = next((e for e in self.person_inbox if e.id == reply_to), None)
            if q is None or q.from_ == PERSON or q.kind not in ("ask", "steer") or not q.open:
                raise RpcError(f"no open question: {reply_to} is no seat's open question to the person (design §4.9b)")
            return q.id
        p = director_work.parse(first)
        if p is not None and p.kind == "board":
            for line in workorders.open_lines(self._repos):
                if line["key"] == first and line.get("kind") == "decide":
                    return first
        if p is not None and p.kind == "entry" and director_work.question_open(p, self._repos) is True:
            return first
        raise RpcError(
            f"no open question: a recommend joins a seat's open question to the person (--reply-to <id>), an open "
            f"decide line (its first --about board:<key>), or an entry's open question of yours in a moved repo "
            f"(--about <repo>#TD-n), not {first} (design §4.9b)"
        )

    async def _refs_live(self, refs: list[str], parsed: list[director_work.Ref]) -> None:
        """Each ref read at the send from its source (§4.9b): refused naming every one closed, else every unknown."""
        named = director_work.by_name(self._repos)
        here = [str(r) for r in hosts.local_host().repos()]
        got = await asyncio.gather(*(asyncio.to_thread(director_work.live, p, named, here) for p in parsed))
        stale = [f"{p.ref} {words}".strip() for p, (state, words) in zip(parsed, got, strict=True) if state == "closed"]
        if stale:
            raise RpcError(f"stale about: {', '.join(stale)} (design §4.9b): read again and send what still stands")
        unknown = [p.ref for p, (state, _w) in zip(parsed, got, strict=True) if state == "unknown"]
        if unknown:
            raise RpcError(f"unknown about: {', '.join(unknown)} (design §4.9b)")

    def _repeat(self, sender: str, fp: str | None) -> dict[str, Any] | None:
        """A session's send repeated lands once (design §4.10 *What survives a restart and a dropped link*, TD-2541):
        the newest entry of the sender's own outbox carrying `fp`, landed within `SEND_KEY_SECONDS` of its `at` (a
        moved copy's runs from the move) and not closed — no `closed_reason`, nor the older `closed_by` or
        `expired_at`; `MailEntry.open` would miss every note and reply. Answered as that send was — `entry`,
        `delivered` (its addressees as resolved), `copies`, and `read_when` read again now — with `repeat: true`;
        nothing is written. None where nothing matches: the send goes on, every check run again."""
        records = self._graph()
        me = records.get(sender)
        if me is None or not fp:
            return None
        now = datetime.now(UTC)
        first = None
        for e in reversed(me.outbox):
            if e.fp != fp or e.closed_reason or e.closed_by or e.expired_at:
                continue
            try:
                age = (now - _parse(e.at)).total_seconds()
            except (TypeError, ValueError):
                continue
            if age <= mail.SEND_KEY_SECONDS:
                first = e
                break
        if first is None:
            return None
        span = None
        with contextlib.suppress(TypeError, ValueError):
            span = _parse(first.bound) - _parse(first.at) if first.bound else None
        read_when = {
            sid: mail.read_when(
                records[sid],
                first.kind,
                now,
                person=False,
                bound=span,
                unreachable=self._away(records[sid]),
                **self._read_when_kwargs(records[sid], now, records),
            )
            for sid in first.to
            if sid != PERSON and sid in records
        }
        return {
            "entry": first.to_dict(),
            "delivered": list(first.to),
            "copies": list(first.copies),
            "read_when": read_when,
            "repeat": True,
        }

    @staticmethod
    def _may_remember(
        sender: str, kind: str, replied: MailEntry | None, overrule: str, records: dict[str, Session]
    ) -> None:
        """**Remember this** (design §4.9b *Remember this*, TD-663) rides on the person's reply alone, to a question
        whose `passes` name the director — a pass to it, or its own pass on to the person — or on an Overrule of a
        director's sourced answer; refused on any other send, naming why."""
        if sender != PERSON or kind != "reply" or replied is None:
            raise RpcError("Remember this is on the person's reply alone (design §4.9b *Remember this*)")

        def director(addr: str) -> bool:
            r = records.get(addr)
            return r is not None and (r.seat or {}).get("trigger") == "prompt" and not r.builtin

        named = [str(p.get("to") or "") for p in replied.passes] + [str(p.get("by") or "") for p in replied.passes]
        if any(director(a) for a in named if a and a != PERSON) or (overrule and director(overrule)):
            return
        raise RpcError(
            "Remember this is on a reply to a question the director passed, or an Overrule of its answer "
            "(design §4.9b *Remember this*)"
        )

    @staticmethod
    def _remembered(replied: MailEntry, overrule: str, records: dict[str, Session]) -> dict[str, str]:
        """What a remembered answer answers (§4.9b *Remember this*, review of #5163): the question's words and its
        asking repo, and on an Overrule the director's answer it overruled (the *answered for you* FYI's text) and that
        answer's source — carried on the reply, since the question's own copies age out long before the groom pass
        reads it. Empty values are left out."""
        got: dict[str, Any]
        if overrule and replied.answered:
            asker = str(replied.answered.get("asker") or "")
            asked = records.get(asker)
            words = replied.answered.get("question")
            question = next(
                (
                    e
                    for e in reversed(asked.outbox if asked is not None else [])
                    if e.root == replied.root and (e.id == replied.root or e.text == words)
                ),
                None,
            )
            got = {
                "question": words,
                "repo": (question.repo if question is not None else None) or replied.repo,
                "about": replied.about,
                "asked_by": asker,
                "overruled": replied.text,
                "source": replied.answered.get("source"),
            }
        else:
            got = {
                "question": replied.text,
                "repo": replied.repo,
                "about": replied.about,
                "asked_by": replied.from_,
                "restated": (replied.recommend or {}).get("question"),
            }
        return {k: str(v) for k, v in got.items() if v}

    def _no_pr_to_a_fact_check_seat(self, kind: str, pr: Any, to: Any) -> None:
        """An `ask` carrying `pr` to a fact-check seat is refused at send, whoever sends it, the person
        included (design §4.9b *What it does*, TD-1576): the seat is no reader and answers no
        `--verdict`. Read before the checks and the route-around, so nothing lands and no forge is read;
        a name with no record, and the `pr` shape, are left to `_msg`'s own refusals."""
        if kind != "ask" or pr is None:
            return
        names = [to] if isinstance(to, str) else list(to or [])
        for x in dict.fromkeys(str(n) for n in names if n and str(n).strip()):
            s = self._graph().get(self._addr(x))
            if s is not None and s.role == "fact-checker":
                raise RpcError(FACT_CHECK_NO_PR)

    def _being_answered(self, id: str) -> None:
        """The one test the roads that answer or take back a question to the person make first — a reply,
        `_answer_orphan`, Not clear, a withdraw and a Delete — while a lifting answer (`_lifting_reply`) or an
        orphan's answer holds its id: refused, *<id> is already being answered* (§4.10, TD-1833)."""
        if id in self._board_adding:
            raise RpcError(f"{id} is already being answered")

    def _lift_send(
        self, lift: Any, kind: str, named: list[str], picks: list[str], about: str | None, repo: str | None
    ) -> list[str] | None:
        """`--lift`'s send checks (§4.10 *An `ask` that lifts the person's gate*, TD-1833), in the section's order:
        the labels kept (each `--lift` read as its answer's label, `mail.answer_labels`), else the refusal saying
        which. `about` is the one given — never derived from a claim — and `repo` the sender's stamped repo, a bare
        `TD-n`'s. Nothing is lifted here: the person's press on a lifting answer lifts (`_lifting_reply`)."""
        lines = lift_lines(lift)
        if not lines:
            return None
        if kind != "ask":
            raise RpcError(f"only an ask lifts the person's gate: a {kind} carries no --lift {LIFT_SECTION}")
        if named != [PERSON]:
            raise RpcError(LIFT_TO_PERSON)
        kept = self._lift_labels(lines, picks)
        self._lift_entry(about, repo)
        return kept

    def _lift_labels(self, lines: list[str], picks: list[str]) -> list[str]:
        """Each `--lift` read as the label of one of the answers, which a press can name."""
        labels = mail.answer_labels(picks)
        if len(set(labels)) != len(labels):
            raise RpcError(f"a lifting ask's answers are told apart by their labels: two of them read the same "
                           f"{LIFT_SECTION}")  # fmt: skip
        kept: list[str] = []
        for x in lines:
            lab = mail.answer_labels([x])[0]
            if lab not in labels:
                raise RpcError(f"--lift {x!r} is not the label of one of the answers {LIFT_SECTION}")
            if lab in kept:
                raise RpcError(f"--lift {lab!r} is named twice {LIFT_SECTION}")
            if ledgerboard.is_form(lab):
                raise RpcError(f"--lift {lab!r} is a form, filled and never pressed: it lifts nothing {LIFT_SECTION}")
            if ledgerboard.waiting_only(lab):
                raise RpcError(f"--lift {lab!r} reads as waiting, which never lifts {LIFT_SECTION}")
            kept.append(lab)
        return kept

    def _lift_entry(self, about: str | None, repo: str | None) -> None:
        """The entry a lifting ask names, refused where it holds no gate of the person's that this ask may lift."""
        if not str(about or "").strip():
            raise RpcError(
                f"a lifting ask names the entry it lifts: --about TD-n (a claim's is never read) {LIFT_SECTION}"
            )
        t = queue_mod.lift_ask_target(self._repos, str(about), repo)
        if t is None:
            raise RpcError(f"--about {about} names no entry of a repo this home reads {LIFT_SECTION}")
        e, tid = t["entry"], t["id"]
        if e is None:
            raise RpcError(f"{tid} is no open entry of {t['name']}'s ledger {LIFT_SECTION}")
        p = ledger_mod.PERSON_OWNER
        if not ledger_mod.decided_by(e, p):
            raise RpcError(f"{tid} carries no decision ({p}): there is no hold of the person's to lift {LIFT_SECTION}")
        if ledger_mod.is_person_owner(e.get("owner")):
            raise RpcError(f"{tid} is yours to do: its Done answers it")
        if t["asked"]:
            raise RpcError(f"{tid}'s hold is asked on {t['asked']}: answer it there")
        held = self._open_work()[3]  # a held build's hold is asked on its design's question (TD-2027)
        if design := held.get(queue_mod.qid(t["name"], tid)):
            raise RpcError(queue_mod.held_build_words(tid, design, t["name"]))

    async def _lifting_reply(self, call: dict[str, Any], replied: MailEntry, label: str) -> dict[str, Any]:
        """The person's answer `label` to an open `ask --lift` that names it (§4.10 *An `ask` that lifts the person's
        gate*, TD-1833), holding the ask's id throughout (`_being_answered`): (1) every check of the reply, landing
        nothing (`_msg`'s `_dry`); (2) the lift, `_press_lift` with the label as its answer and the asker's own
        claims left out — a refusal there refuses the reply in its words, and a gate already gone gives
        `lifted_before`; (3) the checks again on the ask as it now stands, and the store, carrying `lifted`. A
        failure after a landed lift says the hold is lifted and the answer was not sent."""
        self._being_answered(replied.id)
        self._board_adding.add(replied.id)
        try:
            await self._msg(**call, _dry=True)
            t = queue_mod.lift_ask_target(self._repos, replied.about or "", replied.repo)
            if t is None:
                raise RpcError(
                    f"{replied.about} names no entry of a repo this home reads: nothing is lifted {LIFT_SECTION}"
                )
            ref = f"{t['name']}#{t['id']}"
            done = await self._press_lift(
                t["root"], t["id"], answer=label, asker=replied.from_, builds=_builds(call.get("builds"))
            )
            mark = {"lifted_before": ref} if done.get("gone") else {"lifted": ref}
            try:
                return await self._msg(**call, _lifting=mark)
            except Exception as err:  # noqa: BLE001 — the lift stands, being the person's press: said, never lost
                if "lifted" not in mark:
                    raise
                why = str(err) if isinstance(err, RpcError) else f"{type(err).__name__}: {err}"
                log.exception("lifting reply to %s: the store failed after the lift", replied.id)
                raise RpcError(f"the hold on {t['id']} is lifted; the answer was not sent: {why}") from None
        finally:
            self._board_adding.discard(replied.id)

    async def _lift_first_reply(self, call: dict[str, Any], replied: MailEntry, box: dict[str, Any]) -> dict[str, Any]:
        """The outcome's lift and reply (§4.4 *The outcome's lift and reply*, TD-1879), on TD-1833's steps: the
        question's id held throughout (`_being_answered`); (1) every check of the reply, landing nothing; (2) the
        entry's lift, `_press_lift` handed the asker, whose own claims case (b) leaves out — a refusal refuses the
        whole request with nothing sent; (3) the checks again on the question as it now stands, and the store, its
        text chosen by `box`'s `landed` or `gone`, which the caller reads when this raises after the lift."""
        self._being_answered(replied.id)
        self._board_adding.add(replied.id)
        box["held"] = True
        try:
            await self._msg(**call, _dry=True)
            done = await self._press_lift(
                str(box.get("root") or ""),
                str(box.get("id") or ""),
                asker=replied.from_,
                builds=_builds(box.get("builds")),
            )
            box["gone" if done.get("gone") else "landed"] = True
            return await self._msg(**call)
        finally:
            self._board_adding.discard(replied.id)

    def _route_around(
        self, sender: str, to: Any, kind: str, pr: Any, reply_to: str | None, thread: str | None
    ) -> tuple[Any, dict[str, Any] | None]:
        """Where a new `ask` to one `asks` seat goes when that seat cannot answer (§4.9b *A seat that cannot
        answer is routed around*, TD-1443): `(to, routed)`. A general question (no `pr`) to a pool member goes
        first to the first able member after it in pool order whose counts take it (`_pool_next`, §4.9b *A seat
        as an ordered pool*, TD-1476); with none, it goes to its team's techlead seat when that is able and is
        neither the seat itself nor the sender, else to the person; a reader's `ask` (carrying `pr`) is never
        re-seated and goes to the person. A seat with td-max extras, unable as `stalled?`, `exited` or closed, sends
        it to them first, a reader's `ask` too (§4.9b, TD-1547): the send's choice of record (`_seat_pick`) lands it,
        and nothing is routed. `routed` is `{seat, name, why, at}` of the unable seat, None where
        nothing moved: an able seat, a superseded one (its mail follows the chain), a reply or a thread, any kind
        but `ask`, the person's own send, or an address that is not exactly one seat."""
        if kind != "ask" or sender == PERSON or reply_to or thread:
            return to, None
        named = [str(x) for x in ([to] if isinstance(to, str) else list(to or [])) if str(x).strip()]
        if len(named) != 1:
            return to, None
        records, now = self._graph(), datetime.now(UTC)
        seat = records.get(self._addr(named[0]))
        if seat is None or not mail.asks_seat(seat) or seat.superseded_by:
            return to, None  # a superseded record's mail follows its chain to the record continuing it
        why = seat_unable(seat, now, self.unfillable)
        if why is None:
            return to, None
        at = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if seat_send.routes_to_extras(seat, why):  # a free live extra, else a held one the mail fills (TD-1547)
            choice = self._seat_pick(records, seat.id, sender, kind, None, pr)
            probe = MailEntry(id="m-probe", from_=sender, to=[], at=at, kind="ask", text="", pr=pr)
            if (
                choice is not None
                and choice.to != seat.id
                and self._landing_refusal(records, str(sender), choice.to, probe) is None
            ):
                # the send's own choice of record lands it there; should that choice differ by the landing (the
                # extra turned busy across the send's awaits), the ask waits on the own record and the tick's
                # `_reroute_waiting` moves it, so nothing is lost
                return to, None
        nxt = None
        if pr is None:  # the entry the send would land, so a member's counts are read before it is chosen
            probe = MailEntry(id="m-probe", from_=sender, to=[], at=at, kind="ask", text="")
            nxt = self._pool_next(seat, records, now, sender, probe) or self._route_lead(seat, records, now, sender)
        target = self._address(nxt) if nxt is not None else PERSON
        return [target], {"seat": seat.id, "name": seat.name, "why": why, "at": at}

    def _pool_next(
        self,
        seat: Session,
        records: dict[str, Session],
        now: datetime,
        sender: str | None = None,
        probe: MailEntry | None = None,
    ) -> Session | None:
        """The member a general question to the unable pool member `seat` goes to (§4.9b *A seat as an ordered
        pool*, *Routing within the pool comes first*, TD-1476): the first member of the same team and pool after
        it in pool order (`rank` above its own, never an earlier one) that is not superseded, is fillable, is
        able (`seat_able`: a working member is able, an on-call one rule 3 would not fill is not) and is not the
        sender — and, given `probe`, the entry that would land, one whose counts take it (`_landing_refusal`:
        mailbox depth, one open question per sender per seat), a refusing member passed over as an unable one
        is. None for a seat in no pool, or where no later member qualifies. With no `probe` the counts are not
        read: `--team`'s any-member test (`_question_seat`)."""
        pool = str((seat.seat or {}).get("pool") or "").strip() if isinstance(seat.seat, dict) else ""
        team, rank = str(seat.team or "").strip(), pool_rank(seat.seat)
        if not pool or not team or rank < 1:
            return None
        later = sorted(
            (
                (key, r)
                for key, r in records.items()
                if r is not seat
                and r.team == seat.team
                and mail.asks_seat(r)
                and str((r.seat or {}).get("pool") or "").strip() == pool
                and pool_rank(r.seat) > rank
                and not r.superseded_by
                and (sender is None or self._address(r) != self._addr(sender))  # never back to its own sender
                and _fillable(r)
                and self._rules_reach(r)  # after the cut-over no team-defined seat is read (§4.9e)
                and seat_able(r, now, self.unfillable)
            ),
            key=lambda kr: (pool_rank(kr[1].seat), kr[1].name),
        )
        for key, r in later:
            if probe is not None and self._landing_refusal(records, str(sender), key, probe) is not None:
                continue
            return r
        return None

    def _route_lead(
        self, seat: Session, records: dict[str, Session], now: datetime, sender: str | None = None
    ) -> Session | None:
        """The techlead seat a general question to an unable `seat` goes to (§4.9b *A seat that cannot answer is
        routed around*, TD-1443): its team's able techlead seat (`tags`), never the seat itself nor the sender —
        live first, then on call, then closed — or None, where it goes to the person. The send and the seat card's
        *its questions go to* line read this one choice."""
        if not str(seat.team or "").strip():
            return None
        leads = [
            r
            for r in records.values()
            if r is not seat
            and (sender is None or self._address(r) != self._addr(sender))  # never back to its own sender
            and r.team == seat.team
            and mail.asks_seat(r)
            and (r.seat or {}).get("tags") is True
            and not r.superseded_by
            and _fillable(r)
            and self._rules_reach(r)  # after the cut-over no team-defined seat is read (§4.9e)
            and seat_able(r, now, self.unfillable)
        ]
        if not leads:
            return None
        rank = {"exited": 1, "closed": 2}  # live first, then on call, then closed
        return min(leads, key=lambda r: (rank.get(r.state, 0), r.name))

    async def _seat_move(self, now: datetime) -> None:
        """Once a tick, at the home, before routing around (§4.9 *Mail to a scaled seat*, §6 rule 3 *An extra seat*,
        TD-1547): an unread open `ask` on a scaled seat's record is chosen a record again by the send's rules
        (`_seat_pick`, `seat_send.choose`) and moved there where that is another record of the seat — mail left on
        an extra that is not live (held, closed, or `exited` and not restarted) to the first free live record in
        place order, else to the own record; mail on the own record, live and busy with every live extra busy, to a
        held extra the move fills (`_send_fill`), once one can be filled. Mail whose choice is the record it is on
        stays — a thread or a `pr` ask a live record holds, an own record free or neither busy nor free, a fill
        refused (*every extra busy*, *host full*, *its profile is paused*) — and is looked at again next tick. A
        choice of the held extra the mail is on fills it in place. The move is a landing, not a send: no gate, no
        tally; the copies say where it went (`to`). An own record that is not live keeps its mail, filled on its
        cause — unless it cannot answer as `stalled?`, `exited` or closed, when its asks go to its extras first, a
        reader's `ask` among them (§4.9b *A seat that cannot answer is routed around*), before `_reroute_waiting`.
        After the cut-over no seat scales, so nothing moves (§4.9e)."""
        if self.mode != "home" or self._first_shape_off:
            return
        records = self._graph()
        changed = False
        for own in list(records.values()):
            if own.seat is None or isinstance(own.scale, dict) or own.superseded_by:
                continue
            extras = seat_send.extras_in_place(own, records.values())
            if not extras:
                continue
            if self._seat_move_records(records, own, extras, now):
                changed = True
        if changed:
            await self._push_changes()

    def _seat_move_records(
        self, records: dict[str, Session], own: Session, extras: list[Session], now: datetime
    ) -> bool:
        """The mail of one scaled seat's records that may move (`_seat_move`). Returns whether anything changed."""
        own_live = own.state not in seat_send.DEAD
        own_unable = mail.asks_seat(own) and seat_send.routes_to_extras(own, seat_unable(own, now, self.unfillable))
        changed = False
        for r in [own, *extras]:
            if r.id in self._send_filling or r.id in self._evicting:
                continue
            if r is own and not own_live and not own_unable:
                continue  # filled on its cause, as today
            if r is not own and (r.state not in seat_send.DEAD or (r.state == "exited" and self._crashed(r, now))):
                continue  # live, or rule 1's to restart: it reads its own mail
            if self._seat_leftovers(records, [own, *extras], r):
                changed = True
            # an `entry` envelope is a techlead seat's, routed by its own rules (§4.9b), never moved here
            for e in [x for x in r.inbox if x.kind == "ask" and x.open and not x.read_at and not x.entry]:
                if self._seat_move_one(records, own, r, e):
                    changed = True
                    break  # the records changed: the next of this record's mail is chosen next tick
        return changed

    def _seat_move_one(self, records: dict[str, Session], own: Session, r: Session, e: MailEntry) -> bool:
        """One unread ask on `r`, a record of the seat `own`, chosen again (`_seat_move`): moved to the chosen record,
        a held extra the choice names filled. Returns whether anything changed."""
        sender = e.from_
        if sender in records and sender in {own.id, *(x.id for x in seat_send.extras_in_place(own, records.values()))}:
            return False  # the seat's own mail to itself is never moved
        root = e.root if e.root and e.root != e.id else ""  # a thread's follow-up, never the ask's own id
        choice = self._seat_pick(records, own.id, sender, "ask", None, e.pr, root=root, skip=e.id)
        if choice is None or (choice.to == r.id and choice.fill is None):
            return False
        if choice.fill is not None:
            last = self._move_filled.get(choice.fill.id)
            if last is not None and time.monotonic() - last < agent_common.MOVE_FILL_BACKOFF.total_seconds():
                return False  # filled by the mover a moment ago and the mail came back: a fill that fails waits
        to = records.get(choice.to)
        if to is None:
            return False
        if to is not r:
            # the side the mail lands on is saved first, and the side it leaves changed only once that save has
            # returned (§4.10 *A move outside a send saves the side the mail lands on first*, TD-2687): a kill
            # between leaves a repeat, which the leftover rule (`_seat_leftovers`) clears, never a loss
            if not any(x.id == e.id for x in to.inbox):
                to.inbox.append(e)
                try:
                    self._save(to, sync=True)
                except Exception:
                    to.inbox = [x for x in to.inbox if x is not e]
                    raise
            r.inbox = [x for x in r.inbox if x is not e]
            self._save(r, sync=True)
            seat = [own, *seat_send.extras_in_place(own, records.values())]
            self._mark(e.id, to=_moved_to(records, seat, e, r, to))
            log.info("%s: unread ask %s moved to %s (§4.9 Mail to a scaled seat)", r.id, e.id, choice.to)
        if choice.fill is not None:
            extra = choice.fill
            self._move_filled[extra.id] = time.monotonic()
            self._send_filling[extra.id] = asyncio.create_task(self._send_fill(extra, own.name, own.id))
        return True

    def _seat_leftovers(self, records: dict[str, Session], seat: list[Session], r: Session) -> bool:
        """The mover's leftover rule (§4.10 *A move outside a send saves the side the mail lands on first*, its
        mover, TD-2687), on a record `r` of the seat the mover reads, before it chooses: an unread entry of any kind in
        `r`'s inbox whose id another record H of the seat holds in its **inbox**, while neither the entry's `to` nor
        its `copies` names H, is the second copy a kill between a move's saves left — dropped from `r`, `r` saved,
        and `to` marked with H by the move's rule (`_moved_to`). Nothing is appended and nothing filled. Outboxes never
        count, and a copy a send put on two records of the seat names both. Read one entry at a time against the
        records as they then stand. Returns whether anything changed."""
        changed = False
        for e in list(r.inbox):
            if e.read_at or not any(x is e for x in r.inbox):
                continue
            named = {*e.to, *e.copies}
            holder = next(
                (
                    h
                    for h in seat
                    if h is not r and not ({_key(records, h), h.id} & named) and any(x.id == e.id for x in h.inbox)
                ),
                None,
            )
            if holder is None:
                continue
            r.inbox = [x for x in r.inbox if x is not e]
            self._save(r, sync=True)
            self._mark(e.id, to=_moved_to(records, seat, e, r, holder))
            log.info("%s: leftover %s dropped, %s holds it (§4.10 a move's leftover)", r.id, e.id, holder.id)
            changed = True
        return changed

    async def _reroute_waiting(self, now: datetime) -> None:
        """Once a tick, at the home (§4.9b *A question already waiting*, TD-1480): an open `ask` already waiting on
        an `asks` seat that cannot answer is moved by the send's rules — a general question (no `pr`, no `entry`)
        on a pool member to the first able member after it whose counts take it (`_pool_next`, TD-1476), else to
        its team's able techlead seat, else to the person; a reader's `ask` (carrying `pr`) to the person. It
        closes on every copy as `rerouted`, and a copy on the same `root` lands with the new addressee carrying
        `routed` — no bound with the person, its own bound on a seat. The move is a landing, not a send: no gate,
        no tally; where a count would refuse it (the person inbox's depths, *One open copy*, an addressee's
        mailbox depth, one open question per sender per seat) it stays, its copies saying *waits on <name>: <the
        refusal>*, and is tried again next tick (a refusing pool member is passed over, never written as a wait).
        A `steer` is left to lapse; an `entry` envelope and a person's question with no able member after it and
        no able techlead to go to stay on their seat — except an `entry` envelope on a seat that is not a techlead
        seat (`tags`), which files no entry: it is landed on its team's techlead seat, able or not, where it then
        waits (§4.9b *An entry is a techlead seat's*, TD-1565)."""
        if self.mode != "home":
            return
        records = self._graph()
        stamp = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        touched: dict[str, Session] = {}
        person_changed = False
        for key, seat in list(records.items()):
            if not mail.asks_seat(seat) or seat.superseded_by:
                continue
            why = seat_unable(seat, now, self.unfillable)
            # a held seat is able (§4.9b): only a blank pick's handed entry leaves it, for another team (TD-1564),
            # read once, and only for a seat holding a blank pick's entry: every other seat costs no scan
            held = functools.cache(functools.partial(self._seat_held, seat, list(records.values())))
            for e in list(seat.inbox):
                if not e.open or e.kind != "ask" or e.to != [key]:
                    continue
                if self._reroute_one(e, key, seat, records, now, stamp, touched, why=why, held=held):
                    person_changed = True
        if touched or person_changed:
            await self._push_changes()

    def _reroute_one(
        self,
        e: MailEntry,
        key: str,
        seat: Session,
        records: dict[str, Session],
        now: datetime,
        stamp: str,
        touched: dict[str, Session],
        *,
        why: str | None,
        held: Callable[[], bool],
    ) -> bool:
        """One open ask on the seat at `key`: moved where `_reroute_waiting`'s rules send it, or left, `why` being
        why the seat is unable (None: it is able). Returns whether the person inbox changed."""
        # an entry on a seat that cannot file it moves to its techlead seat, or waits on a count; with no
        # techlead seat in its team, the rules below. A techlead seat is the one that files an entry (TD-1565)
        files = (seat.seat or {}).get("tags") is True
        if (
            e.entry is not None
            and not files
            and not e.outcome
            and self._move_entry(e, key, seat, records, now, stamp, touched)
        ):
            return False
        blank = e.handed_entry and isinstance(e.entry, dict) and not e.entry.get("picked") and not e.outcome
        if (e.entry is not None or e.handed) and not blank:
            return False  # the person's pick, a session's own ledger request and a settled entry stay
        if why is None:
            if blank and held():
                self._move_handed(e, key, seat, "its team is stopped", stamp, touched)
            elif e.waits:  # able again: it waits for nothing but its answer
                self._mark(e.id, waits=None)
            return False
        if blank:
            self._move_handed(e, key, seat, why, stamp, touched)
            return False
        return self._reroute_ask(e, seat, records, now, why, stamp, touched)

    def _reroute_ask(
        self,
        e: MailEntry,
        seat: Session,
        records: dict[str, Session],
        now: datetime,
        why: str,
        stamp: str,
        touched: dict[str, Session],
    ) -> bool:
        """An ask an unable seat holds, landed with the pool's next member, the team's techlead seat or the person,
        and closed where it was; where a count refuses the landing it stays, saying so. Returns whether the person
        inbox changed."""
        sender = e.from_
        me = records.get(sender) if sender != PERSON else None
        lead = None
        if e.pr is None and (sender == PERSON or me is not None):
            lead = self._pool_next(seat, records, now, sender, e) or self._route_lead(seat, records, now, sender)
        if (sender != PERSON and me is None) or (lead is None and sender == PERSON):
            # an asker with no record (the asker-gone path closes it), or the person's own question with
            # no able member after it and no able techlead to go to: it stays, and says nothing it no
            # longer waits on
            if e.waits:
                self._mark(e.id, waits=None)
            return False
        target = self._address(lead) if lead is not None else PERSON
        moved = self._rerouted_copy(e, seat, target, why, stamp)
        refusal = self._landing_refusal(records, sender, target, moved)
        if refusal is not None:
            name = "the person" if target == PERSON else (records[target].name or target)
            line = f"waits on {name}: {refusal}"
            if e.waits != line:
                self._mark(e.id, waits=line)
            return False
        # one move at a time, in the send's order (§4.10, TD-2541): the target's save, then the original's
        # close, the sender's outbox copy last — a kill between leaves the question in both places, never
        # neither
        if target == PERSON:
            self.person_inbox.append(self._copy(moved))
            self.person_store.save(self.person_inbox)
        else:
            records[target].inbox.append(self._copy(moved))
            self._save(records[target], sync=True)
            touched[target] = records[target]
        self._mark(e.id, waits=None)
        self._close_entry(e.id, "rerouted", stamp)
        if me is not None:
            me.outbox.append(self._copy(moved))
            self._save(me, sync=True)
            touched[sender] = me
        return target == PERSON

    def _rerouted_copy(self, e: MailEntry, seat: Session, target: str, why: str, stamp: str) -> MailEntry:
        """The copy a routed-around ask lands as."""
        moved = MailEntry(
            id="m-" + secrets.token_hex(6),
            from_=e.from_,
            to=[target],
            at=stamp,
            kind="ask",
            text=e.text,
            about=e.about,
            reply_to=e.reply_to,
            root=e.root,
        )
        moved.pr, moved.subject, moved.team, moved.draft = e.pr, e.subject, e.team, e.draft
        moved.repo = e.repo  # a landing carries the entry's repo as its team (§4.10, TD-1467)
        moved.answers = [] if e.pr is not None else list(e.answers)  # a reader's carries none (§4.9b)
        moved.shots, moved.shots_at, moved.shots_ref = list(e.shots), e.shots_at, e.shots_ref
        if target == PERSON and not moved.subject:
            moved.subject = mail.subject_of(e.text)  # mail the person reads has one (§4.10, TD-561)
        moved.bound = None if target == PERSON else e.bound
        moved.routed = {"seat": seat.id, "name": seat.name, "why": why, "at": stamp}
        moved.fp = e.fp  # a retry of the send folds onto the moved copy while it stands (§4.10, TD-2541)
        return moved

    def _move_entry(
        self, e: MailEntry, key: str, seat: Session, records: dict[str, Session], now: datetime, stamp: str,
        touched: dict[str, Session],
    ) -> bool:  # fmt: skip
        """An `entry` envelope — a session's ledger request or a handed entry — waiting on an `asks` seat that is
        not a techlead seat (§4.9b *An entry is a techlead seat's*, TD-1565): it cannot be filed there, so it is
        landed on its team's techlead seat (`tags`) — an able one first, then the pool's order, then live, on call,
        closed — **able or not**, an unable techlead seat being where an entry waits; carrying `routed`, its
        `entry`, `handed` mark and bound kept, the original closed `rerouted` on every copy. The landing refused by
        a count, it stays, its copies saying *waits on <name>: …*. Returns False only where its team has no
        techlead seat to land on, for the rules after it; True where it moved or waits on a count."""
        leads = [
            r
            for r in records.values()
            if r is not seat
            and str(seat.team or "").strip()
            and r.team == seat.team
            and mail.asks_seat(r)
            and (r.seat or {}).get("tags") is True
            and not r.superseded_by
            and _fillable(r)
            and self._rules_reach(r)  # after the cut-over no team-defined seat is read (§4.9e)
        ]
        if not leads:
            return False
        rank = {"exited": 1, "closed": 2}  # live first, then on call, then closed
        lead = min(
            leads,
            key=lambda r: (
                not seat_able(r, now, self.unfillable),
                pool_rank(r.seat),
                rank.get(r.state, 0),
                r.name,
            ),
        )
        target = self._address(lead)
        sender = e.from_
        me = records.get(sender) if sender != PERSON else None
        if sender != PERSON and me is None:
            return False  # an asker with no record: the asker-gone path closes it
        moved = MailEntry(
            id="m-" + secrets.token_hex(6),
            from_=sender,
            to=[target],
            at=stamp,
            kind="ask",
            text=e.text,
            about=e.about,
            reply_to=e.reply_to,
            root=e.root,
        )
        moved.subject, moved.team, moved.draft, moved.handed = e.subject, e.team, e.draft, e.handed
        moved.repo, moved.bound, moved.answers = e.repo, e.bound, list(e.answers)
        moved.entry = dict(e.entry or {})
        moved.routed = {"seat": seat.id, "name": seat.name, "why": "it files no entry", "at": stamp}
        moved.fp = e.fp  # carried, so a retry folds onto the moved copy (§4.10, TD-2541)
        refusal = self._landing_refusal(records, sender, target, moved)
        if refusal is not None:
            line = f"waits on {lead.name or target}: {refusal}"
            if e.waits != line:
                self._mark(e.id, waits=line)
            return True
        # the target's save, the original's close, the sender's outbox copy last (§4.10, TD-2541)
        records[target].inbox.append(self._copy(moved))
        self._save(records[target], sync=True)
        touched[target] = records[target]
        self._mark(e.id, waits=None)
        self._close_entry(e.id, "rerouted", stamp)
        if me is not None:
            me.outbox.append(self._copy(moved))
            self._save(me, sync=True)
            touched[sender] = me
        return True

    def _move_handed(
        self, e: MailEntry, key: str, seat: Session, why: str, stamp: str, touched: dict[str, Session]
    ) -> bool:
        """A handed entry with a blank Team pick waiting on a seat that cannot answer (§4.9b *A handed entry*, *A
        question already waiting*, TD-1480): moved to the first team of its `entry.teams` whose techlead seat is
        able — its `entry.team` that team's, `picked` false, its `handed` mark, `draft` and no bound kept, carrying
        `routed` — the original closed `rerouted` on every copy. None able, or the new seat's mailbox full, and it
        waits where it is. Returns whether it moved."""
        records = self._graph()
        for t in (e.entry or {}).get("teams") or []:
            if not isinstance(t, dict) or not str(t.get("seat") or "").strip():
                continue
            target = self._seat_followed(str(t["seat"]).strip())
            if target == key or not self._seat_id_takes(target):  # able and not held (§6 rule 3, TD-1564)
                continue
            r = records.get(target)
            if self._first_shape_off and (r is None or not self._rules_reach(r)):
                continue  # a list stored before the cut-over: only a built-in seat is read after it (§4.9d, §4.9e)
            if r is None:
                continue  # a seat with no record yet: nothing to land in until rule 3 fills it
            if mail.MAILBOX_DEPTH is not None and r.unread() >= mail.MAILBOX_DEPTH:
                line = f"waits on {r.name or target}: its inbox holds {mail.MAILBOX_DEPTH} unread entries"
                if e.waits != line:
                    self._mark(e.id, waits=line)
                return False
            moved = MailEntry(
                id="m-" + secrets.token_hex(6),
                from_=e.from_,
                to=[target],
                at=stamp,
                kind="ask",
                text=e.text,
                about=e.about,
                root=e.root,
            )
            moved.subject, moved.team, moved.draft, moved.handed = e.subject, e.team, e.draft, True
            moved.was = e.was  # a blocked outcome taken up rides the move (TD-1694)
            moved.repo = e.repo  # a landing, not a send: the repo moves with it (TD-1467)
            moved.entry = {**(e.entry or {}), "team": str(t.get("team") or "").strip(), "picked": False}
            moved.routed = {"seat": seat.id, "name": seat.name, "why": why, "at": stamp}
            moved.fp = e.fp  # the person's, whose sends never fold, carried all the same (§4.10, TD-2541)
            # the target's save before the original's close (§4.10, TD-2541): a kill between leaves it in both places
            r.inbox.append(self._copy(moved))
            self._save(r, sync=True)
            touched[target] = r
            self._mark(e.id, waits=None)
            self._close_entry(e.id, "rerouted", stamp)
            return True
        if e.waits:
            self._mark(e.id, waits=None)  # waiting on its seat: the row's *waits:* line says why (§4.5a)
        return False

    async def _record_repo(self, r: Session | None) -> str | None:
        """The registry's name for `r`'s repo, stamped on its mail at the send (§4.10 *An envelope carries its
        sender's `repo`*, TD-1467): `queue.record_repo` over its `repo`, else its `dir`, against the checkouts the
        home registers for the record's **own host** — this host's registry, or a node's as its `repos` request
        answers (`_host_roster`) — named as the repo readings name it. None for the person and for a record in no
        registered checkout, whose refs the read side resolves by `queue.mail_repo`'s order."""
        if r is None:
            return None
        host = str(r.host or "") or self.host
        try:
            if host == self.host:
                roots = await asyncio.to_thread(lambda: hosts.local_host().repos())
            else:
                roots = await self._host_roster(host)
            return queue_mod.record_repo(r.repo, r.dir, roots, queue_mod.repo_roots(self._repos))
        except Exception:  # noqa: BLE001 — a registry unreadable: no stamp, and the send stands (§4.10)
            log.exception("send from %s: its repo could not be read, so its mail carries none", r.id)
            return None

    async def _host_roster(self, host: str) -> list[str]:
        """A node's registered checkouts for `_record_repo` (TD-1467), from its `repos` request (`rpc_host_repos`),
        kept `ROSTER_KEEP` so a send does not ask the node each time; a node that does not answer within
        `ROSTER_WAIT` gives none, kept `ROSTER_RETRY` before it is asked again."""
        now = datetime.now(UTC)
        kept = self.__dict__.setdefault("_rosters", {})
        got = kept.get(host)
        if got is not None and now < got[0]:
            return list(got[1])
        try:
            roots = list((await asyncio.wait_for(self.rpc_host_repos(host), ROSTER_WAIT))["repos"] or [])
            kept[host] = (now + ROSTER_KEEP, roots)
        except (RpcError, TimeoutError, KeyError, TypeError):
            roots = []
            kept[host] = (now + ROSTER_RETRY, roots)
        return roots

    def _landing_refusal(self, records: dict[str, Session], sender: str, target: str, moved: MailEntry) -> str | None:
        """Why a moved question cannot land with `target` now (§4.9b *The move is a landing, not a send*): the
        counts any open ask meets — the person inbox's depths and *One open copy* (TD-1379), or the addressee's
        mailbox depth and one open question per sender per seat — as the refusal's words, else None."""
        try:
            if target == PERSON:
                self._check_person_depth(sender, question=True)
                self._check_one_open_copy(records, sender, moved)
                return None
        except RpcError as e:
            return str(e)
        r = records[target]
        if mail.MAILBOX_DEPTH is not None and r.unread() >= mail.MAILBOX_DEPTH:
            return f"its inbox holds {mail.MAILBOX_DEPTH} unread entries"
        if sender == PERSON:
            return None
        edge = mail.message_edge(
            records, sender, target, controllers=self._ctl, kind="ask", carries=moved.pr is not None,
            successor=self._successor,
        )  # fmt: skip
        if edge != "question seat":
            return None  # one open question per sender is the question-seat edge's alone (§4.10)
        mine = {k for k in records if sender in mail.chain(records, k, self._successor)}
        first = mail.open_question(records, mine, target, thread=moved.root)  # over the seat's records (§4.9, TD-1547)
        if first is not None:
            return f"your question {first.id} to it is still open"
        return None

    def _seat_routing(self, s: Session, records: dict[str, Session] | None, now: datetime) -> dict[str, Any]:
        """The view's reading of an `asks` seat that cannot answer (design §4.5a card *routed around* line and
        *Inbox row: routed around*'s *waits:* line, TD-1443): `seat_unable`, the why (None when able, when
        superseded, or for a record holding no `asks` seat), and `seat_routed_to`, where its general questions go
        meanwhile: the name of the pool member `_pool_next` would send a general question from no sender to (§4.9b
        *A seat as an ordered pool*, TD-1476), else *the techlead* or *you*. The home's alone: `unfillable` is its
        tick's."""
        if self.mode == "node" or not mail.asks_seat(s) or s.superseded_by:
            return {"seat_unable": None, "seat_routed_to": None}
        why = seat_unable(s, now, self.unfillable)
        if why is None:
            return {"seat_unable": None, "seat_routed_to": None}
        records = records if records is not None else self._graph()
        pick = self._seat_pick(records, s.id, "", "ask", None, None) if seat_send.routes_to_extras(s, why) else None
        if pick is not None and pick.to != s.id and (x := records.get(pick.to)) is not None:
            return {"seat_unable": why, "seat_routed_to": x.name or self._address(x)}  # its extras first (TD-1547)
        member = self._pool_next(s, records, now)  # a pool's next able member first (TD-1476), the counts unread
        if member is not None:
            return {"seat_unable": why, "seat_routed_to": member.name or self._address(member)}
        lead = self._route_lead(s, records, now)
        return {"seat_unable": why, "seat_routed_to": "the techlead" if lead is not None else "you"}

    async def _question_seat(self, team: str | None = None, repo: str | None = None, entry: bool = False) -> Session:
        """The question seat `--team` or `--repo` names (§4.10 *A team or a repo as the address*,
        TD-1000), read from the org's records alone: a record of that team, or of a repo of that name
        (`Path(repo).name`), holding a seat whose trigger is `asks` and not superseded — live, on call,
        or `closed` as rule 3 leaves an empty seat, which the `ask` fills (TD-1128) — a closed one only
        where rule 3 fills it (`_fillable`). A team's two such
        seats resolve to its techlead seat (`tags: true`), and a live record wins over one on call, one
        on call over a closed one; a repo served by two teams is refused naming them. Registries
        are read only to word a refusal. Returns the record. Given both — a ledger request's `--team`
        (§4.7 *Entries*) — the team chooses among the repo's: one with no seat record on it is refused
        naming those that have one. `entry` — a ledger request, the session's or the person's — resolves only to
        a techlead seat where the team has one, able or not (§4.9b *An entry is a techlead seat's*, TD-1565)."""
        team, repo = str(team or "").strip(), str(repo or "").strip()
        want = repo or team
        if not want:
            raise RpcError("--team and --repo each name a team or a repo (design §4.10)")
        records, now = self._graph(), datetime.now(UTC)
        seats = self._asks_seats(records)

        def able(r: Session) -> bool:  # a pool's first member is able when any member is: no sender, no counts
            return seat_able(r, now, self.unfillable) or self._pool_next(r, records, now) is not None

        if not repo:
            return self._seat_of_team(want, records, seats, able, now, entry)
        return await self._seat_of_repo(team, want, records, seats, able, now, entry)

    def _seat_of_team(
        self,
        want: str,
        records: dict[str, Session],
        seats: list[tuple[str, Session]],
        able: Callable[[Session], bool],
        now: datetime,
        entry: bool,
    ) -> Session:
        """`--team`'s question seat."""
        mine = [r for _a, r in seats if r.team == want]
        if mine:
            return self._one_seat(want, mine, now, self.unfillable, able, entry)
        # a team running with no `asks` seat; one whose records are all closed was never started, or stopped
        if any(r.team == want and r.state != "closed" and not r.superseded_by for r in records.values()):
            raise RpcError(f'{want} has no question seat — ask the person: `ao msg person "…"` (design §4.10)')
        teams = sorted({r.team for _a, r in seats})
        raise RpcError(
            f"no team {want} has a seat record: the teams with one are {', '.join(teams) or 'none'} "
            "(a team never started has none; design §4.10)"
        )

    async def _seat_of_repo(
        self,
        team: str,
        want: str,
        records: dict[str, Session],
        seats: list[tuple[str, Session]],
        able: Callable[[Session], bool],
        now: datetime,
        entry: bool,
    ) -> Session:
        """`--repo`'s question seat, `team` choosing among the teams that serve it."""
        mine = [(a, r) for a, r in seats if r.repo and Path(r.repo).name == want]
        if not mine:
            await self._no_seat_for_repo(want, records)
        by_team: dict[str, list[Session]] = {}
        for _a, r in mine:
            by_team.setdefault(r.team, []).append(r)
        if team:
            if team not in by_team:
                names = ", ".join(sorted(by_team))
                raise RpcError(f"{team} has no seat record on {want}: the teams with one are {names} (design §4.10)")
            return self._one_seat(team, by_team[team], now, self.unfillable, able, entry)
        if len(by_team) > 1:
            if not entry:
                raise RpcError(
                    f"{want} is served by {', '.join(sorted(by_team))}: name one with --team <team> (design §4.10)"
                )
            # a ledger entry goes to the first whose techlead can answer, in the ledger's `Team` order (§4.9f)
            return self._first_entry_seat(want, able)
        ((name, recs),) = by_team.items()
        return self._one_seat(name, recs, now, self.unfillable, able, entry)

    def _asks_seats(self, records: dict[str, Session]) -> list[tuple[str, Session]]:
        """The question seats' records among `records`, as `--team` and `--repo` read them (§4.10)."""
        return [
            (a, r)
            for a, r in records.items()
            if mail.asks_seat(r)
            and not r.superseded_by
            and str(r.team or "").strip()
            and _fillable(r)
            and self._rules_reach(r)  # after the cut-over a built-in seat's record alone (§4.9e)
            and pool_rank(r.seat) < 2  # a pool is one candidate, its first member (§4.9b, TD-1476)
            and not r.scale  # an extra's seat stands for it, never the extra (§4.9 *Scaling with the work*)
        ]

    def _has_techlead(self, repo: str) -> bool:
        """Whether the repo of that name has a techlead: a techlead seat's record for it, which a team's first Start
        writes and a Stop leaves, and a team never started has not (design §4.9f *The form*)."""
        return any(
            (r.seat or {}).get("tags") is True and r.repo and Path(r.repo).name == repo
            for _a, r in self._asks_seats(self._graph())
        )

    def _entry_seats(self, repo: str) -> list[Session]:
        """The seats an entry with no team picked may go to (§4.10, §4.9b *A handed entry*): one for each team with
        a techlead seat for `repo` (where none has one, each with a question seat), in the order the ledger's `Team`
        vocabulary has, a team it leaves out after, by name."""
        mine = [r for _a, r in self._asks_seats(self._graph()) if r.repo and Path(r.repo).name == repo]
        mine = [r for r in mine if (r.seat or {}).get("tags") is True] or mine
        by_team: dict[str, list[Session]] = {}
        for r in mine:
            by_team.setdefault(str(r.team), []).append(r)
        order: list[str] = []
        for root, got in (getattr(self, "_repos", None) or {}).items():
            if Path(root).name == repo:
                order = [str(t).casefold() for t in (got.get("ledger") or {}).get("declared_teams") or []]
                break

        def place(team: str) -> tuple[int, str]:
            folded = team.casefold()
            return (order.index(folded) if folded in order else len(order), folded)

        now = datetime.now(UTC)
        return [self._one_seat(t, by_team[t], now, self.unfillable, None, True) for t in sorted(by_team, key=place)]

    def _first_entry_seat(self, repo: str, able: Callable[[Session], bool]) -> Session:
        """Where two teams service the repo and none is picked: the first of `_entry_seats` that can answer and is
        not held by its team's stop (a held seat stays able, §6 rule 3, TD-1564), else the first."""
        records, seats = list(self._graph().values()), self._entry_seats(repo)
        return next((r for r in seats if able(r) and not self._seat_held(r, records)), seats[0])

    @staticmethod
    def _one_seat(
        team: str,
        recs: list[Session],
        now: datetime | None = None,
        unfillable: dict[str, str] | None = None,
        able: Callable[[Session], bool] | None = None,
        entry: bool = False,
    ) -> Session:
        """One team's question seat among its records (§4.10, §4.9b *A seat that cannot answer is routed
        around*): an able record (`seat_able`, or `able` where given — a pool's first member read able when any
        member is, TD-1476) first, then the techlead seat (`tags: true`) of two, then a live record over one on
        call, and one on call over a closed one; two left is refused naming them. An `entry` request considers
        the techlead seats alone where there is one, able or not: no other seat files an entry (§4.9b, TD-1565)."""
        if entry and (tagged := [r for r in recs if (r.seat or {}).get("tags") is True]):
            recs = tagged
        if len(recs) > 1:
            when = now or datetime.now(UTC)
            fit = [r for r in recs if (able(r) if able is not None else seat_able(r, when, unfillable))]
            recs = fit or recs
        if len(recs) > 1:
            tagged = [r for r in recs if (r.seat or {}).get("tags") is True]
            if not tagged:
                names = ", ".join(sorted(r.name for r in recs))
                raise RpcError(f"{team} has {len(recs)} question seats and no techlead seat among them: {names}")
            rank = {"exited": 1, "closed": 2}  # live first, then on call, then closed
            best = min(rank.get(r.state, 0) for r in tagged)
            recs = [r for r in tagged if rank.get(r.state, 0) == best]
        if len(recs) > 1:
            names = ", ".join(sorted(r.name for r in recs))
            raise RpcError(f"{team} has {len(recs)} question seats: {names}")
        return recs[0]

    async def _no_seat_for_repo(self, want: str, records: dict[str, Session]) -> None:
        """The refusal for a `--repo` no seat record serves (§4.10): *no registered repo* where no
        registry lists it — the home's own, and each node's that answers its `repos` request, one
        that does not named as unread — else *has no question seat*."""
        names = {Path(r).name for r in await asyncio.to_thread(lambda: hosts.local_host().repos())}
        unread: list[str] = []
        if self.mode == "home":
            nodes = sorted(set(hosts.nodes()) | set(self.remote))

            async def ask(host: str) -> list[str] | None:
                try:
                    return list((await self.rpc_host_repos(host))["repos"])
                except RpcError:
                    return None

            for host, got in zip(nodes, await asyncio.gather(*(ask(h) for h in nodes)), strict=True):
                if got is None:
                    unread.append(host)
                else:
                    names |= {Path(r).name for r in got}
        if want in names:  # `no_seat` marks the one refusal a director's filing reads as *no question seat* (TD-1937)
            raise RpcError(
                f'{want} has no question seat — ask the person: `ao msg person "…"` (design §4.10)', no_seat=True
            )
        tail = f"; not read: {', '.join(unread)}" if unread else ""
        raise RpcError(f"no registered repo {want}: the registries list {', '.join(sorted(names)) or 'none'}{tail}")

    def _successor(self, _key: str, r: Session) -> str | None:
        """A record's `superseded_by` as `_graph()` keys it (§4.10 *to a question seat*): a node
        record's bare id re-addressed as `id@host`, this host's as stored."""
        if not r.superseded_by:
            return None
        return self._from_host(r.superseded_by, r.host or self.host)

    @staticmethod
    def _question_to_take_up(me: Session | None, mid: str) -> MailEntry | None:
        """The caller's own **open** `ask` or `steer` to a session, which `--thread` takes to the
        person when that session has not answered it (design §4.9b *When it cannot answer*,
        `TECHLEAD_WAIT`) — or None when `mid` is no question of the caller's to a session, and the
        thread is the person's own (`_owing_question`). Refused: a question passed up already, since
        the person holds it; one already closed, since nothing waits on it."""
        held = [e for e in (me.outbox if me is not None else []) if e.id == mid and PERSON not in e.to]
        if not held:
            return None
        e = held[0]
        if e.closed_reason == "rerouted":
            # `--thread` follows the move (§4.9b *A question already waiting*, TD-1480): the open copy on its root
            moved = [x for x in me.outbox if x.root == e.root and x.id != e.id and x.open and x.routed] if me else []
            if not moved:
                raise RpcError(f"{mid} was routed around and its copy is closed: nothing waits on it (design §4.9b)")
            if PERSON in moved[-1].to:
                raise RpcError(
                    f"{mid} was routed around to the person as {moved[-1].id}: passed up — the person holds it "
                    "already, wait for their answer (design §4.9b)"
                )
            e = moved[-1]
        if e.kind not in ("ask", "steer"):
            raise RpcError(f"{mid} is a {e.kind}: only an ask or a steer is taken to the person on its thread")
        if e.passed_up:
            holder = "the person" if e.passed_to == PERSON else f"the director seat {e.passed_to}"
            raise RpcError(
                f"{mid} was passed up at {e.passed_up}: {holder} holds it already — wait for their answer "
                "(design §4.9b)"
            )
        if not e.open:
            raise RpcError(
                f"{mid} is closed ({e.closed_reason or 'answered'}): nothing waits on it — read its answer with "
                "ao inbox, or ask the person afresh (design §4.9b)"
            )
        return e

    def _owing_question(self, sender: str, mid: str, intent: str = "") -> MailEntry:
        """The entry `mid` settles, checked to owe an outcome from this caller (design §4.10
        *Outcomes*). Every refusal says which of the five it is, because the remedy differs:
        wait, nothing, ask again, nothing, and it is not yours.

        Two directions since TD-077 b. The caller's **own question to the person**, held in the
        person inbox — the original case — and work the person **handed** the caller, which lives
        in the caller's own inbox and is checked there first: it is the same debt and the same
        command, and the only difference is which way the work travelled.

        `intent` is what the caller sends on it: an outcome's state, or `thread` for a follow-up. A
        recorded `blocked` outcome is not the last word (§4.10 *A `blocked` outcome is not the last
        word*, TD-1694): a newer `done` or `dropped`, or a question on its thread, takes its place; a
        second `blocked`, and any send on another recorded outcome, is refused as settled."""
        if (handed := self._handed_owing(sender, mid, intent)) is not None:
            return handed
        held = [e for e in self.person_inbox if e.id == mid]
        if not held or held[0].from_ != sender:
            raise RpcError(
                f"the person inbox holds no question {mid} from {sender}: an outcome names your own question to "
                "the person, by the id `ao msg` printed when it landed (design §4.10 *Outcomes*)"
            )
        e = held[0]
        if e.kind not in ASK_KINDS:
            raise RpcError(f"{mid} is a {e.kind}: only a question to the person is answered, and only one owes back")
        if e.open:
            raise RpcError(f"{mid} has not been answered yet: there is nothing to report on it (design §4.10)")
        if e.outcome and not _replaces(e.outcome, intent):
            raise RpcError(
                f"{mid} is settled — its outcome is recorded as {e.outcome.get('state')}. If more is needed, "
                "ask again on the thread: --thread <id> (design §4.10 *Outcomes*)"
            )
        if e.closed_reason not in ("replied", "go_with_it"):
            raise RpcError(
                f"{mid} closed as {e.closed_reason}: nothing is owed on a question nobody answered (design §4.10)"
            )
        return e

    def _handed_owing(self, sender: str, mid: str, intent: str) -> MailEntry | None:
        """The entry `mid` where it is work the person handed the caller, checked to owe; None where it is not."""
        s = self._graph().get(self._addr(sender))
        if s is None:
            return None
        for e in s.inbox:
            if e.id == mid and e.handed:
                if e.closed_reason == "rerouted":
                    raise RpcError(
                        f"{mid} was routed around while you could not answer: another seat holds it now, and "
                        "nothing is owed on it here (design §4.9b)"
                    )
                if e.outcome and not _replaces(e.outcome, intent):
                    raise RpcError(
                        f"{mid} is settled — its outcome is recorded as {e.outcome.get('state')}. If more is "
                        "needed, ask again on the thread: --thread <id> (design §4.10 *Outcomes*)"
                    )
                return e
        return None

    def _chain_of(self, sender: str) -> set[str]:
        """The records whose `superseded_by` chain reaches the caller, the caller among them — the
        sender of a question asked before a resume is the caller still (§4.10, as `--withdraw` reads it)."""
        records, key = self._graph(), self._addr(sender)
        return {k for k in records if key in mail.chain(records, k, self._successor)} | {key, sender}

    def _blocked_names(self, sender: str, settle: MailEntry, text: str, for_: str) -> list[str]:
        """A `blocked` outcome is never a question's stand-in (§4.10 *Outcomes*, TD-1694): refused when
        the caller holds an open question on the outcome's own thread, or when its text names one of the
        caller's open questions to the person (or the rerouted original of one); else the warning lines,
        one for each open question to the person it does not name. Nothing is written on a refusal."""
        mine = self._chain_of(sender)
        open_qs = [
            e for e in self.person_inbox if e.kind in ("ask", "steer") and e.open and e.from_ in mine and not e.orphaned
        ]
        # a seat's question about a handed entry (`--thread`, the `onto` path) is to the person, on its root
        on_root = [e for e in open_qs if e.root == settle.root]
        if on_root:
            q = on_root[0].id
            raise RpcError(
                f"{q} is your open question on this thread: wait for its answer; the entry's outcome stays owed "
                "until then (design §4.10 *Outcomes*)"
            )
        by_id = {e.id: e for e in open_qs}
        rerouted = {
            e.id: e.root
            for k, r in self._graph().items()
            if k in mine  # the graph's own key: a node's record is `id@host` (review of #3589)
            for e in r.outbox
            if e.closed_reason == "rerouted"
        }
        for named in mail.MESSAGE_ID.findall(text):
            hit = by_id.get(named)
            if hit is None and named in rerouted:
                hit = next((e for e in open_qs if e.root == rerouted[named]), None)
            if hit is not None:
                raise RpcError(
                    f"{hit.id} is your open question to the person: a question that follows an answer goes on its "
                    f"thread — withdraw it (ao msg --withdraw {hit.id}) and ask it again with --thread {for_}; a "
                    "blocked outcome is for work that waits on something else only the person can move; if "
                    f"{hit.id} is another matter, leave its id out (design §4.10 *Outcomes*)"
                )
        return [
            f"you hold open question {e.id} to the person: if this outcome waits on it, withdraw it and ask it "
            f"again with --thread {for_}, which takes this outcome's place"
            for e in open_qs
        ]

    def _blocked_open(self, sender: str) -> list[str]:
        """The caller's `blocked` outcomes nobody has answered (§4.10 *Outcomes*, TD-1694): its questions
        to the person with no `replied`, and the handed entries it holds, whose outcome never carries one."""
        mine = self._chain_of(sender)
        out = [
            e.id
            for e in self.person_inbox
            if e.from_ in mine and e.outcome and e.outcome.get("state") == "blocked" and not e.outcome.get("replied")
        ]
        out += [
            e.id
            for k, r in self._graph().items()
            if k in mine
            for e in r.inbox
            if e.handed and e.outcome and e.outcome.get("state") == "blocked" and e.id not in out
        ]
        return out

    async def _msg(
        self,
        sender: str,
        text: str,
        to: list[str] | str | None,
        kind: str,
        about: str | None,
        reply_to: str | None,
        bound: float | None,
        cites: list[str] | None,
        default: str | None = None,
        answers: list[str] | str | None = None,
        answer: Any = None,
        outcome: str | None = None,
        for_: str | None = None,
        thread: str | None = None,
        source: str | None = None,
        pr: Any = None,
        shots: Any = None,
        verdict: Any = None,
        subject: str | None = None,
        shots_at: Any = None,
        shots_ref: Any = None,
        routed: dict[str, Any] | None = None,
        handed: bool = False,
        entry: dict[str, Any] | None = None,
        form: Any = None,
        lift: Any = None,
        lift_first: dict[str, Any] | None = None,
        builds: Any = None,
        director: dict[str, Any] | None = None,
        fp: str | None = None,
        fold: bool = False,
        remember: bool = False,
        _dry: bool = False,
        _lifting: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """One message, every rule of §4.10 in the order it applies. **The order is the design** (validate, resolve
        the thread, forward, gate all-or-nothing, cap, count, land): each step below is one of them, handed the send
        (`_Send`) and writing on it what the later ones read.
        The records are the org's one graph (§4.4a, step 5): an addressee on another host is its
        record here, its inbox the home's copy — landed whether or not its link is up, and said so.
        `handed` and `entry` are a handed entry's mark and fields (§4.10 *An entry handed to a seat*), written
        into the envelope it lands, so no copy is ever without them (TD-1660). `lift` is an `ask`'s lifting labels
        (`_lift_send`, §4.10 *An `ask` that lifts the person's gate*, TD-1833); the person's reply picking one runs
        `_lifting_reply`, which calls this twice more: `_dry` runs every check and lands nothing, and `_lifting`
        (`{lifted}` or `{lifted_before}`) lands the reply the lift's press made. `lift_first` (`{root, id}`) is the
        outcome's lift and reply alone (`ledger_lift_reply`, §4.4 *The outcome's lift and reply*, TD-1879), never a
        `msg` RPC's: the person's plain reply to a `blocked` outcome's question, the entry's gate lifted first on
        TD-1833's hold, lift and re-check (`_lift_first_reply`), which fills it with `landed` or `gone`; its text is
        chosen after the lift and lifts nothing. `fp` is the send's content, stored on every copy, and `fold` looks
        for a repeat of it once more after the last `await` (§4.10 *What survives a restart and a dropped link*,
        TD-2541): the sender's outbox copy is written last, after every other save and mark of the send."""
        call = {k: v for k, v in locals().items() if k not in ("self", "_dry", "_lifting")}  # the lift's re-calls
        s = _Send(**call, dry=_dry, lifting=_lifting, records=self._graph())
        s.carried = dict(entry) if entry else None
        _check_kind(s.kind, s.pr)
        s.looks = _shots(s.shots, s.kind)
        s.text = str(s.text or "").strip()
        _check_body(s)
        s.me = _sender_record(s.records, s.sender)
        # the sender's repo for the envelope (§4.10, TD-1467), read here, before any count or gate is checked: from
        # the first check to the landing no `await` falls, so two sends can never both pass a cap one of them fills —
        # save a lifting reply's, whose lift is an `await` between two runs of these checks, the second landing it
        # (`_lifting_reply`, TD-1833)
        s.stamped_repo = await self._record_repo(s.me)
        if s.fold and (first := self._repeat(s.sender, s.fp)) is not None:
            return first  # an identical send landed while this one was out: the last `await` before the landing
        self._check_words(s)
        # -- a reply belongs to its root's thread, and answers an entry the replier holds ----------
        if s.kind == "reply" and not s.reply_to:
            raise RpcError("a reply names the entry it answers: --reply-to <id> (design §4.10)")
        if s.reply_to:
            replied = self._answered_entry(s)
            if s.sender == PERSON and replied.orphaned:
                _check_orphan_answer(s, replied)
                return await self._answer_orphan(replied, s.text, "replied", s.answer)
            _thread_addressees(s, replied)
        self._note_remembered(s)
        s.picked = _picked(s)
        # -- the outcome's lift and reply (§4.4 *The outcome's lift and reply*, TD-1879): the person's plain reply to
        # a `blocked` outcome's question, its entry's gate lifted first on the lifting answer's hold and re-check --
        if s.lift_first is not None and not s.dry and not s.held_first:
            _check_lift_first(s)
            return await self._lift_first_reply(call, s.replied, s.lift_first)
        # -- the person's lifting answer lifts the gate before the reply is stored, the checks run on each side --
        if (label := _lifting_label(s)) is not None:
            return await self._lifting_reply(call, s.replied, label)
        if s.builds is not None and s.lifting is None and not s.dry:
            # Go now's builds ride a lifting answer alone (§4.4 *Go now lifts the design and its builds*, TD-2027)
            raise RpcError("builds rides only on an answer that lifts the hold (design §4.4 Go now)")
        _check_verdict(s)
        _check_addressee_count(s)
        self._what_it_follows(s)
        self._resolve_addressees(s)
        self._check_gate(s)
        self._check_cites(s)
        self._copy_controllers(s)
        self._check_exchange(s)
        _check_person_text(s)
        self._check_person_room(s)
        self._check_inbox_room(s)
        self._default_about(s)
        envelope = self._envelope(s)
        if s.dry:
            return {}  # every check held; nothing lands (`_lifting_reply`'s first run)
        self._word_the_lift(s, envelope)
        self._land(s, envelope)
        await self._push_changes()
        return self._sent_reply(s, envelope)

    def _check_words(self, s: _Send) -> None:
        """What is wrong with the message by itself: who it names and what it carries."""
        named = [self._addr(x) for x in ([s.to] if isinstance(s.to, str) else list(s.to or [])) if str(x).strip()]
        s.named = list(dict.fromkeys(named))
        _check_named(s.sender, s.named, s.looks)
        s.line = _default_line(s.kind, s.default)
        s.src = _source_line(s.source, s.reply_to, s.sender)
        s.picks = _suggested_answers(s.answers, s.kind)
        s.lifts = self._lift_send(s.lift, s.kind, s.named, s.picks, s.about, s.stamped_repo) if s.lift else None

    def _answered_entry(self, s: _Send) -> MailEntry:
        """The entry `reply_to` names, held by the sender and open to a reply; a form filled into the text."""
        reply_to = str(s.reply_to)
        if s.lifting is None and not s.dry and not s.held_first:
            self._being_answered(reply_to)  # a lifting answer's road holds it (§4.10, TD-1833)
        held = [e for e in s.me.inbox if e.id == reply_to] if s.me is not None else self._person_holds(reply_to)
        if not held:
            raise RpcError(
                f"{s.sender} holds no entry {reply_to} in its inbox: a reply names one it was addressed or "
                f"copied (design §4.10)"
            )
        replied = s.replied = held[0]
        if gone := mail.withdrawn_refusal(replied):  # first: its asker took it back (§4.10)
            raise RpcError(gone)
        if replied.answered and replied.answered.get("answerer") == mail.RULES:
            # a prompt the person's own rules answered (§4.9b, TD-641): nobody asked and nobody
            # answered who could take an Overrule — the rule is the person's to change
            raise RpcError(
                "your permissions: rule answered that prompt: change the rule in settings.yml's permissions: "
                "(design §4.9b *The director seat*)"
            )
        if replied.from_ == SYSTEM:
            raise RpcError(
                "a system note reports what happened to your own message; there is nobody to reply to (design §4.10)"
            )
        # a form is filled, never pressed (§4.10, TD-1698): ahead of the index check and the orphan road
        s.text = _form_reply(replied, s.text, s.answer, s.form)
        if len(s.text.encode()) > mail.TEXT_CAP:  # the head put back counts too (review of #3896)
            raise RpcError(f"message body over {mail.TEXT_CAP} bytes once the form's head is put back (design §4.10)")
        if s.sender == PERSON and replied.orphaned and not replied.open:
            raise RpcError(f"{reply_to} is already closed ({replied.closed_reason}): its asker is gone (design §4.10)")
        return replied

    def _note_remembered(self, s: _Send) -> None:
        if not s.remember:
            return
        self._may_remember(s.sender, s.kind, s.replied, s.overrule, s.records)
        s.remembered = self._remembered(s.replied, s.overrule, s.records)  # type: ignore[arg-type]

    def _what_it_follows(self, s: _Send) -> None:
        """Outcomes: an answer is followed to what became of it (§4.10 *Outcomes*, TD-079). `--outcome … --for <id>`
        settles a question the person answered; `--thread <id>` asks again on the same thread and settles the first
        as `asked_again`. Both name an entry the **home** verifies — unlike `--about`, which is free text nobody
        checks."""
        s.state = str(s.outcome or "").strip()
        if s.state and not s.for_:
            raise RpcError("an outcome names the question it settles: --for <ask id> (design §4.10 *Outcomes*)")
        if s.for_ and not s.state:
            s.direct = self._direct_for(s.sender, str(s.for_), s.kind, s.named, s.about, s.records)
        if s.state:
            self._reports_outcome(s)
        if s.thread:
            self._asks_again(s)

    def _reports_outcome(self, s: _Send) -> None:
        if s.state not in mail.OUTCOME_STATES:
            raise RpcError(
                f"unknown outcome {s.state!r}; an asker reports one of: {', '.join(mail.OUTCOME_STATES)} "
                "(design §4.10 *Outcomes*)"
            )
        if s.kind != "note":
            raise RpcError(f"an outcome is a note about how the work went, not a {s.kind} (design §4.10)")
        if s.named != [PERSON]:
            raise RpcError("an outcome is reported to the person who answered: ao msg person --outcome … --for <id>")
        s.settle = self._owing_question(s.sender, str(s.for_), s.state)
        if s.state == "blocked":
            s.warnings.extend(self._blocked_names(s.sender, s.settle, s.text, str(s.for_)))

    def _asks_again(self, s: _Send) -> None:
        if s.kind not in ("ask", "steer"):
            raise RpcError(
                f"--thread asks again on a question's own thread: a {s.kind} settles nothing (design §4.10 *Outcomes*)"
            )
        if s.named != [PERSON]:
            raise RpcError("--thread follows up a question put to the person: name `person` as the addressee")
        s.taken = self._question_to_take_up(s.me, str(s.thread))
        if s.taken is not None:
            return
        owed = self._owing_question(s.sender, str(s.thread), "thread")
        # a question about an entry the person handed the caller goes on its thread and settles
        # nothing: the entry is the person's, not a question of the caller's, and it still owes
        # its outcome (§4.10 *An entry handed to a seat*, TD-218 slice 3)
        if owed.handed_entry:
            s.onto = owed
        else:
            s.settle = owed

    def _follow(self, s: _Send, ids: list[str]) -> list[str]:
        """Forwarding: a closed record a live one superseded hands its mail on."""
        resolved: list[str] = []
        for asked in ids:
            sid, seen = asked, {asked}
            while (r := s.records.get(sid)) is not None and r.state == "closed" and r.superseded_by:
                sid = self._successor(sid, r) or sid
                if sid in seen:
                    break
                seen.add(sid)
            if sid != asked:
                s.forwarded[asked] = sid  # the id the sender wrote → the record continuing it, however many hops
            if sid not in resolved:
                resolved.append(sid)
        return resolved

    def _resolve_addressees(self, s: _Send) -> None:
        """Forwarding, then a scaled seat as one seat (§4.9 *Mail to a scaled seat*, TD-1547): the send picks its
        record, and from here to the landing no `await` falls, so the choice and the delivery are one step."""
        s.named = self._follow(s, s.named)
        if s.routed:
            return
        picked_to: list[str] = []
        for sid in s.named:
            choice = self._seat_pick(s.records, sid, s.sender, s.kind, s.replied, s.pr)
            if choice is None:
                picked_to.append(sid)
                continue
            picked_to.append(choice.to)
            if choice.to != sid:
                s.seated[sid] = choice.to
            s.seat_of[choice.to] = sid
            if choice.words:
                s.seat_words[choice.to] = choice.words
            if choice.fill is not None:
                s.to_fill.append((choice.fill, s.records[sid].name, sid))
        s.named = list(dict.fromkeys(picked_to))

    def _check_gate(self, s: _Send) -> None:
        """The gate, per addressee, all or nothing."""
        records, me = s.records, s.me
        for sid in s.named:
            if sid not in records and sid != PERSON:
                raise RpcError(f"no session {sid}")
            if sid != PERSON and not adapters.has_agent(records[sid].adapter):
                # a shell's or a command run's inbox has no reader (§4.3 *A record with no agent*, TD-665)
                raise RpcError(f"nothing reads {records[sid].name or sid}'s inbox — it runs no agent (design §4.3)")
            reason = mail.message_gate(
                records,
                s.sender,
                sid,
                controllers=self._ctl,
                kind=s.kind,
                carries=s.pr is not None or bool(s.cites),
                replied=s.replied,
                successor=self._successor,
                agentless=me is not None and not adapters.has_agent(me.adapter),
                direct=s.direct is not None,
            )
            if reason is not None:
                raise RpcError(reason)

    def _check_cites(self, s: _Send) -> None:
        """An `ask` to two or more controllers names the `sends` it cannot reconcile (§4.10 *Two controllers
        disagree*, TD-462): accepted there and refused anywhere else."""
        if not s.cites:
            return
        if s.kind != "ask" or len(s.named) < 2:
            raise RpcError(CITES_ON_AN_ASK)
        s.cited = [str(c) for c in s.cites]
        known = {e.id for e in s.me.sends} if s.me is not None else set()
        if any(c not in known for c in s.cited):
            raise RpcError(
                "an ask cites the `sends` it cannot reconcile by id — the ids `ao status` prints for this "
                "session (design §4.10)"
            )

    def _copy_controllers(self, s: _Send) -> None:
        """Copies: a controller's mail `about` its member reaches the member's other controllers."""
        records, sender = s.records, s.sender
        about_rec = records.get(self._addr(s.about)) if s.about and not s.reply_to and s.me is not None else None
        if about_rec is not None and sender in self._ctl(about_rec):
            s.copies = [c for c in self._ctl(about_rec) if c not in (sender, *s.named)]
        # a copy follows a resume as an addressee does: a passer, or a thread's other controller,
        # resumed since the thread began gets its copy on the record that continues it
        s.copies = [c for c in self._follow(s, s.copies) if c in records and c not in (sender, *s.named)]

    def _check_exchange(self, s: _Send) -> None:
        """What this message counts as, and the thread's and pair's exchange bounds."""
        replied = s.replied
        s.closes = replied is not None and s.kind == "reply" and replied.open
        s.counts = s.sender != PERSON and not s.closes  # a person's message is never counted; a first reply is free
        # A reporting note and a follow-up both belong to the **question's own thread** (design
        # §4.10 *Outcomes*): the person reads the answer and what came of it in one place, and the
        # thread's exchange bound counts them where they belong (review of PR #267).
        s.on_thread = s.settle or s.taken or s.onto
        s.root = s.on_thread.root if s.on_thread is not None else (replied.root if replied is not None else "")
        s.now = datetime.now(UTC)
        if s.counts and (mail.THREAD_BOUND is not None or mail.PAIR_BOUND is not None):
            self._check_bounds(s.sender, s.named, s.root, s.now)

    def _check_person_room(self, s: _Send) -> None:
        """The outcomes the sender owes and the person inbox's depths, for a send that names the person."""
        if PERSON not in s.named:
            return
        me, kind, sender = s.me, s.kind, s.sender
        if kind in ("ask", "steer") and me is not None and mail.OUTCOMES_OWED_MAX is not None:
            # The debt's own bound (design §4.10 *Outcomes*): it never holds the sender's slot
            # in the person-inbox depths — a long night of answered questions must not cost a
            # worker the ability to ask — but an asker that has stopped reporting is stopped.
            owed = [x for x in me.owed() if x != (s.settle.id if s.settle is not None else None)]
            if len(owed) >= mail.OUTCOMES_OWED_MAX:
                raise RpcError(
                    f"you owe {len(owed)} outcomes to the person: report them first "
                    f'(ao msg person --outcome done|blocked|dropped "<one line>" --for <id>): '
                    f"{', '.join(owed[: mail.OUTCOMES_OWED_MAX])} (design §4.10 *Outcomes*)",
                    owed=owed,
                )
        self._check_person_depth(sender, question=kind in ASK_KINDS)
        if kind == "ask":
            # One line of advice from the home, not a gate — the per-sender depth is the gate
            # (design §4.10 "Which to send is the brief's to teach"): counted before this send.
            held = sum(1 for e in self.person_inbox if e.from_ == sender and e.kind == "ask" and e.open)
            if held >= mail.OPEN_ASK_ADVICE:
                s.advice = f"you have {held} open asks to the person: is this one needed, or a steer?"

    def _check_inbox_room(self, s: _Send) -> None:
        """Answered from the record: the person is told (§4.9b *Everything answered for the person is told to the
        person*). A reply to the person needs no FYI — the person reads it. The FYI is a message to the person like
        any other, so a full person inbox refuses the reply rather than let an answer steer a team unseen. Then each
        addressee's mailbox depth."""
        s.fyi = bool(s.src) and s.replied is not None and PERSON not in s.named
        if s.fyi:
            self._check_person_depth(s.sender, question=False)
        if mail.MAILBOX_DEPTH is None:
            return
        for sid in s.named:
            if sid != PERSON and s.records[sid].unread() >= mail.MAILBOX_DEPTH:
                raise RpcError(
                    f"{sid}'s inbox holds {mail.MAILBOX_DEPTH} unread entries: the send is refused, not dropped "
                    f"(design §4.10)"
                )

    def _default_about(self, s: _Send) -> None:
        """`about` from the sender's one live claim, declared, else derived (§4.10, TD-748): what a Queue card reads
        to draw the message on its row; none, or several, and it stays empty. A reply keeps its thread's, so one
        thread is never about two entries."""
        # an id typed as an id, `<repo>#` or not (§4.4 *An entry's id carries its repo's short name*)
        if s.about and entryid.REF_RE.fullmatch(s.about.strip()):
            s.about = self._typed_ref(s.about.strip(), self._claim_repo(s.me) if s.me else None)
        if not s.about and s.replied is not None:
            s.about = s.replied.about
        if not s.about and s.me is not None:
            s.about = _claim_about(s.me)

    def _envelope(self, s: _Send) -> MailEntry:
        """The entry as it will land. The last refusal is in it, one open copy of a question."""
        mid = "m-" + secrets.token_hex(6)
        s.root = s.root or (s.director or {}).get("root") or mid  # a done note joins its wait's thread (§4.9b)
        at = s.now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        entry = MailEntry(
            id=mid,
            from_=s.sender,
            to=list(s.named),
            at=at,
            kind=s.kind,
            text=s.text,
            about=s.about,
            reply_to=s.reply_to,
            root=s.root,
        )
        entry.cites = s.cited
        entry.default = s.line or None
        entry.source = s.src
        entry.answers = list(s.picks)  # data the sender proposed, on the envelope (§4.10, TD-070)
        entry.answer = s.picked
        entry.pr = s.pr
        entry.verdict = s.verdict
        entry.shots = s.looks
        # §4.10 *A look's shots are the pushed commit's* (TD-1303): taken as given, cleaned, no containment
        # checked — the home does not hold the sender's checkout; `ref` is read only with `at`
        entry.shots_at = mail.shots_at(s.shots_at) if s.looks else None
        entry.shots_ref = mail.shots_ref(s.shots_ref) if entry.shots_at else None
        entry.team = (s.me.team or None) if s.me is not None else None  # the envelope carries its sender's team (§4.10)
        entry.repo = s.stamped_repo  # and its sender's repo, beside it (§4.10, TD-1467)
        entry.fp = s.fp  # the send's content, on every copy (§4.10, TD-2541)
        self._stamp_origin(s, entry)
        self._set_subject(s, entry)
        self._set_bound_and_marks(s, entry)
        return entry

    def _stamp_origin(self, s: _Send, entry: MailEntry) -> None:
        """What a director's send, a `direct` one and a question passed up carry from where they came."""
        if s.director:
            # a director send to the person (§4.9b, TD-1934): its refs, its note's kind and a recommend's question
            entry.abouts = list(s.director.get("abouts") or [])
            entry.shows = s.director.get("shows")
            entry.joins = s.director.get("joins")
        if s.direct is not None:
            entry.direct_for = s.direct.id  # printed in the mail's header (§4.9b *Acting by delegation*, TD-1938)
        if s.taken is not None and s.kind == "ask":
            # a question passed up on its thread takes the `pr` of the ask it closes where it gives none, and that
            # ask's `repo` where its own stamp is empty: a merge settles it, and the person's reply is the PR's read
            # (§4.10 *A question the work settled closes itself*, §4.9b *The bound*, TD-1469)
            if entry.pr is None and s.taken.pr is not None:
                entry.pr = s.taken.pr
            if not entry.repo and s.taken.repo:
                entry.repo = s.taken.repo

    def _set_subject(self, s: _Send, entry: MailEntry) -> None:
        """§4.10 *A subject on every entry* (TD-561): a thread has one subject, so an answer, an outcome and a
        follow-up carry their question's; mail the person reads is given one or warned, never refused; mail between
        sessions takes a given one and derives nothing (a session reads the text)."""
        if PERSON in s.named and s.kind in ("ask", "steer") and not s.thread and s.sender != PERSON:
            s.warnings.extend(
                f"your blocked outcome on {b} is open: if this follows it, ask on its thread instead (--thread {b})"
                for b in self._blocked_open(s.sender)
            )
        question = s.replied if s.replied is not None else s.on_thread
        reads = PERSON in s.named or s.fyi
        given = str(s.subject).strip() if s.subject is not None else ""
        if question is not None and question.subject:
            entry.subject = question.subject
        elif given:
            # a question sent with none (between sessions, or before subjects): the given one stands
            entry.subject = mail.clip_subject(given)
            if len(" ".join(given.split())) > mail.SUBJECT_CHARS:
                s.warnings.append(f'--subject past {mail.SUBJECT_CHARS} characters: clipped to "{entry.subject}"')
        elif question is not None and reads:
            entry.subject = mail.subject_of(question.text)  # still the thread's: its question's first sentence
        elif reads:
            entry.subject = mail.subject_of(s.text)
            s.warnings.append(f'no --subject: "{entry.subject}" stands as one')

    def _set_bound_and_marks(self, s: _Send, entry: MailEntry) -> None:
        """An `ask`'s or `steer`'s bound, one open copy of a question, and what else the send marks on it."""
        if s.kind in ASK_KINDS and not (s.kind == "ask" and PERSON in s.named):
            # `bound` is None exactly when the addressee is the person and the kind is `ask`: that
            # one never expires, and the person inbox's depths are what bound it instead (§4.10).
            span = timedelta(seconds=float(s.bound)) if s.bound is not None else mail.ASK_BOUND
            entry.bound = (s.now + span).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if PERSON in s.named and s.kind in ASK_KINDS and s.sender != PERSON:
            # §4.10 *One open copy of a question* (TD-1379): read here, once `about` has its default and
            # `subject` is derived, and before anything lands — no `await` falls between this and the landing
            self._check_one_open_copy(s.records, s.sender, entry)
        if s.taken is not None:
            # §4.9b *Why it did not answer* (TD-1430): the addressee's record as it stands, on every copy
            entry.unanswered = self._unanswered(s.records, s.taken, s.now)
        if s.routed:  # §4.9b *A seat that cannot answer is routed around* (TD-1443): the seat it was moved from
            entry.routed = dict(s.routed)
        if s.handed:
            entry.handed = True
        if s.carried is not None:
            entry.entry = s.carried
        if s.lifts:
            entry.lift = s.lifts
        entry.remember = bool(s.remember)  # the person's tick, on every copy (§4.9b *Remember this*, TD-663)
        entry.remembered = s.remembered  # and what it answers, so the pass reads it alone (review of #5163)

    def _word_the_lift(self, s: _Send, entry: MailEntry) -> None:
        """What a lift's press says on the reply it made."""
        if s.lift_first is not None:
            # the text chosen after the lift (TD-1879): a plain reply, no `lifted`, no closing line
            tid = str(s.lift_first.get("id") or "")
            entry.text = (
                f"I lifted the hold on {tid} myself"
                if s.lift_first.get("landed")
                else f"{tid} was no longer held when I pressed Lift the hold"
            )
        if s.lifting is not None:
            entry.lifted = s.lifting.get("lifted")
            entry.lifted_before = s.lifting.get("lifted_before")
            entry.text = f"{entry.text}\n\n{lift_closing(entry.lifted, entry.lifted_before)}"

    def _land(self, s: _Send, entry: MailEntry) -> None:
        """Land it. The order of the writes is the design's (§4.10 *What survives a restart and a dropped link*,
        TD-2541): the addressees' and the copies' records, then the person inbox, then every mark and close the send
        makes, and the sender's outbox copy last — so a kill anywhere before it lands the retry again rather than
        folding it over mail that never landed, and a question at the person is refused on retry by its open copy."""
        self._set_copies(s, entry)
        touched, to_person = self._deliver(s, entry)
        for extra, seat_name, seat_id in s.to_fill:
            # marked before the first `await`, so a racing send takes it as filled and fills no second (TD-1547)
            self._send_filling[extra.id] = asyncio.create_task(self._send_fill(extra, seat_name, seat_id))
        if s.counts:
            self._count_send(s, entry, touched)
        if s.overrule and s.sender == PERSON:
            # An Overrule is work the person handed the asker (§4.9b, §4.8a *An alarm's answers*):
            # it owes an outcome — on the asker's copy only, never the answerer's.
            self._hand_to_asker(s, entry)
        for r in touched:
            self._save(r, sync=True)
        if to_person:
            self.person_inbox.append(self._copy(entry))
            self.person_store.save(self.person_inbox)
        self._file_fyi(s, entry)
        self._close_answered(s, entry)
        self._write_outcomes(s, entry)
        if s.sender == PERSON:
            self._after_the_person(s, entry)
        if s.me is not None:
            # the sender's outbox copy, the send's last write (§4.10, TD-2541)
            s.me.outbox.append(self._copy(entry))
            self._save(s.me, sync=True)

    def _set_copies(self, s: _Send, entry: MailEntry) -> None:
        landed: list[str] = []
        failed: list[str] = []
        for sid in s.copies:
            if mail.MAILBOX_DEPTH is not None and s.records[sid].unread() >= mail.MAILBOX_DEPTH:
                failed.append(sid)  # a copy never sinks a send: dropped and recorded (design §4.10)
            else:
                landed.append(sid)
        entry.copies, entry.copies_failed = landed, failed

    def _deliver(self, s: _Send, entry: MailEntry) -> tuple[list[Session], bool]:
        """A copy in each addressee's and each landed copy's inbox; the records touched, and whether the person is
        one of them."""
        touched: list[Session] = []
        to_person = False
        for sid in (*s.named, *entry.copies):
            if sid == PERSON:
                to_person = True
                if s.me is not None and s.kind in ("ask", "steer"):
                    # counted as it lands, since a read entry of mail is kept twelve hours (§4.9c *What a run
                    # records, for comparing flows*, TD-2158): a stage row's `run.asks`
                    s.me.person_asks += 1
                continue
            r = s.records[sid]
            r.inbox.append(self._copy(entry))
            touched.append(r)
        return touched, to_person

    def _count_send(self, s: _Send, entry: MailEntry, touched: list[Session]) -> None:
        me = s.me
        for r in (*touched, *([me] if me is not None else [])):
            r.threads.setdefault(s.root, Tally()).count += 1
        if s.replied is not None or me is None:  # replying to nothing is counted under the pair too
            return
        for sid in s.named:
            if sid == PERSON:
                continue  # the person inbox keeps no tally: its depths bound it instead
            for t in (self._pair(me, sid, s.now), self._pair(s.records[sid], s.sender, s.now)):
                t.at.append(entry.at)
                t.count = len(t.at)  # the window's count, kept as a field so pruning cannot reset it

    def _hand_to_asker(self, s: _Send, entry: MailEntry) -> None:
        for e in s.records[s.named[0]].inbox if s.named[0] in s.records else []:
            if e.id == entry.id:
                e.handed = True

    def _file_fyi(self, s: _Send, entry: MailEntry) -> None:
        """The *answered for you* FYI a reply with a source files to the person."""
        replied, me = s.replied, s.me
        if not s.fyi or replied is None:
            return
        s.fyi_id = "m-" + secrets.token_hex(6)
        note = MailEntry(
            id=s.fyi_id,
            from_=s.sender,
            to=[PERSON],
            at=entry.at,
            kind="note",
            text=s.text,
            about=replied.about,
            root=s.root,
        )
        note.team, note.repo = entry.team, entry.repo
        note.subject = entry.subject  # the question's (§4.10)
        note.answered = {"question": replied.text, "asker": replied.from_, "answerer": s.sender, "source": s.src}
        if me is not None and (me.seat or {}).get("trigger") == "prompt" and not me.builtin:
            # the director answers at the level in force for the question's repo (§4.9b *A level the person
            # sets*, TD-662): the repo's override, else the org's, drawn on the row (*at extrapolate*)
            note.answered["level"] = settings_mod.level(settings_mod.load(), replied.repo or entry.repo)
        self.person_inbox.append(note)
        self.person_store.save(self.person_inbox)

    def _close_answered(self, s: _Send, entry: MailEntry) -> None:
        """What this send closes or uses up: the question replied to, a `direct`'s answer, a question taken up."""
        replied = s.replied
        if s.closes and replied is not None:
            # a pressed answer is kept on the question too, which is where the person's Inbox reads
            # what was answered (§4.5a *Waiting on them*); a typed reply leaves it None (TD-296 #14)
            typed = s.text if s.sender == PERSON and s.picked is None else None
            self._mark(
                replied.id,
                closed_by=entry.id,
                closed_at=entry.at,
                closed_reason="replied",
                answer=s.picked,
                answer_words=typed,
            )
        if s.direct is not None:
            self._mark(s.direct.id, used_by=entry.id)  # each answer approves one send (§4.9b *already used*, TD-1938)
        if s.taken is not None:
            # the question goes to the person, so the session it was put to is no longer asked it:
            # its seat stops counting it, and a late answer from it closes nothing (§4.9b)
            self._close_entry(s.taken.id, "asked_person", entry.at)

    def _write_outcomes(self, s: _Send, entry: MailEntry) -> None:
        settle, onto = s.settle, s.onto
        if settle is not None:
            # Written on every copy, as a close is: the person's Inbox lists it under the question,
            # and the asker's own card stops saying it owes one. `by` is this entry — an ordinary
            # note of the person inbox, listed under its question and pruned as any FYI entry is.
            # A `blocked` one it replaces is kept as `was`, as is one a handed entry carried while it
            # owed again (§4.10 *A `blocked` outcome is not the last word*, TD-1694).
            text = _clean(s.text)[: mail.DEFAULT_CAP]
            new = {"state": s.state or "asked_again", "text": text, "at": entry.at, "by": entry.id}
            was = settle.outcome if settle.outcome else settle.was
            if was:
                new["was"] = {k: v for k, v in was.items() if k != "was"}  # one `was`, never a chain (§4.10)
            if settle.was:
                self._mark(settle.id, outcome=new, was=None)
            else:
                self._mark(settle.id, outcome=new)
            if settle.handed_entry and s.state == "done":
                self._keep_pictures(settle, s.text)
        if onto is not None and onto.outcome:
            # a question on a handed entry's thread takes its `blocked` outcome up: the entry owes again,
            # the outcome kept as the entry's own `was` for its next outcome to take (TD-1694)
            self._mark(onto.id, outcome=None, was={k: v for k, v in onto.outcome.items() if k != "was"})

    def _after_the_person(self, s: _Send, entry: MailEntry) -> None:
        """What a person's own message changes beside landing."""
        replied = s.replied
        if s.kind == "reply" and replied is not None:
            # The person's Reply on a `blocked` outcome answers it (§4.10 *`blocked` is not a dead end*,
            # TD-1694): stamped `replied` on every copy when the reply names the question or the outcome's
            # reporting note, a first reply only; a handed entry's outcome is never stamped.
            q = next(
                (
                    x
                    for x in self.person_inbox
                    if x.kind in ASK_KINDS
                    and not x.handed
                    and (x.outcome or {}).get("state") == "blocked"
                    and (x.id == replied.id or (x.outcome or {}).get("by") == replied.id)
                ),
                None,
            )
            if q is not None and not q.outcome.get("replied"):
                self._mark(q.id, outcome={**q.outcome, "replied": {"at": entry.at, "by": entry.id}})
                # its report, which stands alone once the question is pruned, is then not new: the person was just
                # there (§4.5d *What came of an answer*, TD-3903)
                if by := q.outcome.get("by"):
                    self._mark(str(by), report_replied=True)
        if s.reply_to:
            # A person's message into a thread resets it (design §4.10): tally and `bound_hit`
            # cleared on every record holding it, so the sessions may reply to the ruling.
            for r in s.records.values():
                if s.root in r.threads:
                    r.threads[s.root] = Tally()
                    self._save(r, sync=True)
        for sid in s.named:  # a person's message, reply or not, refills each addressee's budget
            if sid != PERSON:
                self._refill(s.records[sid], sync=True)

    def _sent_reply(self, s: _Send, entry: MailEntry) -> dict[str, Any]:
        """What the send answers its caller, once the entry has landed."""
        records, named, landed = s.records, s.named, entry.copies
        now = datetime.now(UTC)
        away = {sid for sid in (*named, *landed) if sid != PERSON and self._away(records[sid])}
        return {
            # exhaustion is visible to the sender (design §4.10): the mail landed, and it wakes nobody
            "wake_budget_spent": [
                sid for sid in (*named, *landed) if sid != PERSON and mail.wake_budget_spent(records[sid], now)
            ],
            # landed at the home while its host's link is down (§4.4a "When the recipient's host is
            # unreachable"): nothing waits anywhere but the mailbox, and the sender is told
            "unreachable": [sid for sid in (*named, *landed) if sid in away],
            "read_when": self._when_read(s, entry, now, away),
            "entry": entry.to_dict(),
            "delivered": list(named),
            "copies": landed,
            "copies_failed": entry.copies_failed,
            "forwarded": s.forwarded,
            "seated": s.seated,  # §4.9 *Mail to a scaled seat* (TD-1547): the seat's own id → the record that took it
            # the delivered record → the seat it stands for and the choice's `read_when` words, so a caller that writes
            # its own sentence (a handed entry's, with no bound) reads §4.10's scaled-seat rows as the send does
            "seat_choice": {to: {"seat": own, "extras": s.seat_words.get(to)} for to, own in s.seat_of.items()},
            "closed": s.replied.id if s.closes and s.replied is not None else None,
            "lifted": entry.lifted,  # the person's lifting answer (§4.10, TD-1833): `<repo>#TD-n`, else None
            "lifted_before": entry.lifted_before,
            "answered_for_you": s.fyi_id,  # the FYI filed to the person for a reply with a source (§4.9b)
            "warnings": s.warnings,  # §4.10 *A subject on every entry*: said on a line, never refused
            # advice, not a refusal: the id comes back either way (design §4.10)
            "advice": s.advice,
        }

    def _when_read(self, s: _Send, entry: MailEntry, now: datetime, away: set[str]) -> dict[str, str]:
        """§4.10 *When it is read* (TD-168): one sentence per addressee, after delivery — the kind a reply reads as
        a note does, an ask's own bound, a session's sender told of a spent budget."""
        records, seat_of, seat_words = s.records, s.seat_of, s.seat_words
        replied = s.replied
        span = None
        with contextlib.suppress(TypeError, ValueError):
            span = _parse(entry.bound) - _parse(entry.at) if entry.bound else None
        return {
            seat_of.get(sid, sid): mail.read_when(
                # a seat's fill or wait reads as the seat's own record; mail an extra took, as that extra (TD-1547)
                records[seat_of[sid]]
                if sid in seat_of and ("fill" in seat_words.get(sid, {}) or sid == seat_of[sid])
                else records[sid],
                entry.kind,
                now,
                person=s.sender == PERSON,
                bound=span,
                unreachable=sid in away,
                extras=seat_words.get(sid),
                **self._read_when_kwargs(records[sid], now, records),
                # a reply that closes a question the seat itself sent fills a seat on call — the person's
                # or a session's, on a handed entry's thread or on its own (§4.9b *an answer waiting*,
                # TD-1051; review of #760: an outcome note or a seat's FYI on the thread refills nothing)
                # — but not on a handed entry's thread once it has its outcome, which `asks_waiting` leaves
                refills=entry.kind == "reply"
                and bool(s.closes)
                and replied is not None
                and replied.from_ == sid
                and not any(e.id == s.root and e.handed_entry and not e.owes for e in records[sid].inbox),
            )
            for sid in s.named
            if sid != PERSON and sid in records
        }

    def _seat_pick(
        self,
        records: dict[str, Session],
        sid: str,
        sender: str,
        kind: str,
        replied: MailEntry | None,
        pr: int | None,
        root: str | None = None,
        skip: str = "",
    ) -> seat_send.Choice | None:
        """The record of a scaled seat that takes mail addressed to the seat's own record (§4.9 *Mail to a scaled
        seat*, §6 rule 3 *An extra seat*, TD-1547), or None where `sid` is no seat with extras, or the sender is one
        of the seat's own records. `root`, where given, is the thread read in place of `replied`'s (the tick's mover,
        which holds the ask and no reply). The held extras that may be filled are those closed, or `exited` with nothing
        rule 1 would restart, never one a lowered `max` is dropping; the fill is refused once the seat's extras have
        been filled `FILL_CEILING` times inside `FILL_WINDOW` (*its extras are at their fill ceiling*), on a gated
        profile (*its profile is paused*) and at `scale.live` with no extra seat to close for the room (*host full*).
        An own record unable as `stalled?`, `exited` or closed (`seat_send.routes_to_extras`) passes an `ask` to its
        extras first (§4.9b *A seat that cannot answer is routed around*)."""
        if self._first_shape_off:  # no team defines a seat after the cut-over, so none has extras (§4.9e)
            return None
        own = records.get(sid)
        if own is None or own.seat is None or isinstance(own.scale, dict):
            return None
        extras = seat_send.extras_in_place(own, records.values())
        if not extras or sender in {own.id, *(r.id for r in extras)}:
            return None
        now = datetime.now(UTC)
        held = [
            r
            for r in extras
            if is_ended(r) and not r.scale.get("drop") and (r.state == "closed" or not self._crashed(r, now))
        ]

        # the seat's extras' fills together, a `FILL_CEILING` group of their own (§4.9 *The bounds*): churn among
        # extras is bounded without refusing the techlead's own fill
        fills = sum(
            1
            for r in extras
            for e in r.restarts
            if isinstance(e, dict) and e.get("why") == "fill" and _recent(e.get("at"), now, FILL_WINDOW)
        )

        def guard(extra: Session) -> str | None:
            if fills >= FILL_CEILING:
                return "its extras are at their fill ceiling"
            if self._profile_gated(extra.profile, now, extra.team):
                return "its profile is paused"
            n = self._scale_full(extra, own.name, now)
            return f"host full, {n} live" if n is not None else None

        ids = {own.id, *(r.id for r in extras)}
        closes = kind == "reply" and replied is not None and replied.open and replied.from_ in ids
        unable = mail.asks_seat(own) and seat_send.routes_to_extras(own, seat_unable(own, now, self.unfillable))
        return seat_send.choose(
            own,
            extras,
            kind=kind,
            now=now,
            root=root if root is not None else (replied.root if replied is not None else ""),
            pr=pr,
            closes_seat_question=closes,
            away=self._away,
            filling=self._send_filling,
            evicting=self._evicting,
            held=held,
            guard=guard,
            skip=skip,
            unable=unable,
        )

    async def _send_fill(self, extra: Session, seat: str, own_id: str) -> None:
        """The send's fill (§6 rule 3 *An extra seat*, TD-1547): the held extra created from its launch record with
        `keep_mail`, as rule 3 fills a seat — the mail just landed on it moves to the new record — a `fill` in its
        `restarts`, its `scale.last` saying why. Run as a task the send starts, so the send never waits for the
        pane; the extra counts as filling (free, `seat_send.choose`) until its record stands or the replay fails."""
        new: Session | None = None
        try:
            await self._replay(extra, "fill", keep_mail=True, mark={"for": "send"})
            here = (extra.host or self.host) == self.host
            new = self.sessions.get(extra.id) if here else self.remote.get(extra.host, {}).get(extra.id)
            if new is not None and new is not extra and isinstance(new.scale, dict):
                why = f"an ask at the send: {seat} busy"
                new.scale = {**new.scale, "last": {"at": now_iso(), "did": "fill", "why": why}}
                self._save(new)
                await self._push_changes()
        except Exception as e:  # noqa: BLE001 — the mail is landed either way; the replay's entry says what failed
            log.warning("%s: the send's fill failed: %s", extra.id, e)
        finally:
            self._send_filling.pop(extra.id, None)
            if new is None or new is extra:
                self._send_fill_failed(extra, own_id)

    def _send_fill_failed(self, extra: Session, own_id: str) -> None:
        """A send's fill that did not start (TD-1547): the unread mail it landed on the held extra goes back to the
        seat's own record, where it waits as it would have with no extra to fill — never stranded on a record nothing
        reads (§4.9 *nothing is stranded on a held extra*; the tick's mover is a later slice)."""
        records = self._graph()
        own, extra = records.get(own_id), records.get(extra.id, extra)
        if own is None:
            return
        back = [e for e in extra.inbox if not e.read_at]
        if not back:
            return
        # the seat's own record, which the mail lands on, is saved before the extra it leaves (§4.10 *A move outside
        # a send saves the side the mail lands on first*, TD-2687); the mover's leftover rule clears a kill's repeat
        held = {x.id for x in own.inbox}
        landing = [e for e in back if e.id not in held]
        if landing:
            own.inbox.extend(landing)
            try:
                self._save(own, sync=True)
            except Exception:
                own.inbox = [x for x in own.inbox if not any(x is e for e in landing)]
                raise
        extra.inbox = [e for e in extra.inbox if e.read_at]
        self._save(extra, sync=True)
        for e in back:
            self._mark(e.id, to=[own_id])
        log.info("%s: the send's fill failed: %d unread back on %s", extra.id, len(back), own_id)

    def _away(self, r: Session) -> bool:
        """Whether a record's host is not this one and its link is down (§4.4a *When the recipient's host is
        unreachable*): what a send says of an addressee, and what the take-up's stamp reads (§4.9b)."""
        return r.host != self.host and not (self.links.get(r.host) or {}).get("up")

    def _held_words(self, r: Session, records: Any = None) -> dict[str, Any] | None:
        """`mail.read_when`'s `held` for a record (§4.10, §6 rule 3 *A stopped team's seats are held*, TD-1564): at
        the home, `work.held_words` over the graph's records of its team, never the stored mark, so the first send
        after a Stop is told and none after a Restart; at a node, which holds none of the team's other records, the
        pushed `stop_held` of a seat of its own — or, for a mark `by:
        unserved`, its `repo` and `lack` (§4.9d *A team whose repo is unserved is not started*, TD-2936)."""
        if self.mode == "node":
            mark = r.stop_held if isinstance(r.stop_held, dict) else None
            if mark and mark.get("by") == "unserved":
                return _unserved_held(mark, r)
            return {"by": mark.get("by"), "team": mark.get("team") or r.team} if mark else None
        if records is None:
            records = self._graph().values()
        elif isinstance(records, dict):
            records = records.values()
        if r.builtin and self._first_shape_off:  # type: ignore[attr-defined]
            hold = self._builtin_held(r, list(records))
            if hold is None:
                return None
            by = hold.get("by")
            if by == "unserved":
                return _unserved_held(hold, r)
            return {"by": by, "team": hold.get("team") or r.team, "repo": not r.team}
        return work_mod.held_words(r, list(records))

    def _builtin_held(self, r: Session, records: list[Session]) -> dict[str, Any] | None:
        """After the cut-over, a built-in seat's hold (§4.9d *When they run*, TD-2065): the tick's `_builtin_hold`, the
        reading its fill uses, for a seat rule 3 would fill (supervised, unattended, neither superseded, suspended nor
        sat out), else None."""
        if not (r.seat and r.supervised and r.unattended) or r.superseded_by or r.suspended:
            return None
        if r.sit_out or work_mod.sat_out(r):
            return None
        return self._builtin_hold(r, records)  # type: ignore[attr-defined]

    def _seat_held(self, r: Session, records: Any) -> bool:
        """Whether a seat is held (§6 rule 3 *A stopped team's seats are held*): after the cut-over a built-in seat by
        §4.9d *When they run* (`_builtin_held`), every other by `work.held_for`."""
        if r.builtin and self._first_shape_off:  # type: ignore[attr-defined]
            return self._builtin_held(r, list(records)) is not None
        return work_mod.held_for(r, records)

    def _read_when_kwargs(self, r: Session, now: datetime, records: Any = None) -> dict[str, Any]:
        """The record's own facts `mail.read_when` reads, as the send computes them; `held` read over `records`
        (the graph where none are given)."""
        adapter = adapters.find(r.adapter)
        return {
            "held": self._held_words(r, records),
            "rings": getattr(adapter, "composer", None) is not None,
            # a modal limit has no reset to name (§4.3, TD-944): a node's record's tail is the node's
            "modal_limit": r.host == self.host and agent_common.limit_is_modal(r, adapter),
        }

    def _unanswered(self, records: dict[str, Session], taken: MailEntry, now: datetime) -> dict[str, Any]:
        """The stamp a take-up writes on its question (design §4.9b *Why it did not answer*, TD-1430): the
        first of `taken.to` walked to its newest record as a send's addressee is — a walk that writes no
        forward — and read as it stands, by `unanswered.read`."""
        sid = self._newest(records, taken.to[0] if taken.to else "")
        return self._unanswered_of(records, sid, taken, now)

    def _newest(self, records: dict[str, Session], sid: str) -> str:
        """An addressee walked to its newest record as a send's is (§4.10 *to a question seat*): through each
        `closed` record's `superseded_by` — a walk that writes no forward."""
        seen = {sid}
        while (r := records.get(sid)) is not None and r.state == "closed" and r.superseded_by:
            sid = self._successor(sid, r) or sid
            if sid in seen:
                break
            seen.add(sid)
        return sid

    def _unanswered_of(
        self, records: dict[str, Session], sid: str, taken: MailEntry, now: datetime, *, own_state: bool = False
    ) -> dict[str, Any]:
        """`unanswered.read` of the record `sid` (the walk's last) for the question `taken`, its inputs gathered
        here once — for a take-up's stamp (§4.9b) and for rule 13's acting test (§6 *Stuck work*, TD-1496)."""
        return self._unanswered_at(
            records, sid, now, question_at=taken.at, kind=taken.kind, skip=taken.id, own_state=own_state
        )

    def _unanswered_at(
        self,
        records: dict[str, Session],
        sid: str,
        now: datetime,
        *,
        question_at: str,
        kind: str,
        skip: str | None,
        own_state: bool = False,
    ) -> dict[str, Any]:
        """`unanswered.read` of the record `sid` for work opened at `question_at`: a question's (`_unanswered_of`)
        or, for rule 13's work order, the line's open time (§6 *Stuck work*), whose `skip` is None (no ask of the
        record's own is the work). `own_state` (rule 13 alone, TD-3209): a record that is `limited`, `needs-you` or
        `stalled?` is read by that state, with no usage row, since `read` puts `gated` before those."""
        at = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        r = records.get(sid)
        if r is None:
            return unanswered.read(None, sid, question_at=question_at, at=at)
        over = self._profile_over(r.profile, now, r.team)  # the fill's own reading (§6 rule 3), unguarded as it is
        if own_state and r.state in ("limited", "needs-you", "stalled?"):
            over = None
        kw = self._read_when_kwargs(r, now, records)
        tail = mail.read_when(r, kind, now, person=False, lapses=False, unreachable=self._away(r), **kw)
        return unanswered.read(
            r,
            sid,
            question_at=question_at,
            at=at,
            unreachable=self._away(r),
            over=over,
            modal=kw["modal_limit"],
            waiting=len([i for i in r.asks_ids(home=self.host) if i != skip]),
            tail=tail,
            agent=adapters.has_agent(r.adapter),
            names={k: v.name for k, v in records.items() if v.name},
            records=records,
        )

    @staticmethod
    def _copy(entry: MailEntry) -> MailEntry:
        """A record's own copy of an entry: same values, no shared lists."""
        return replace(
            entry,
            to=list(entry.to),
            copies=list(entry.copies),
            copies_failed=list(entry.copies_failed),
            pending=list(entry.pending),
            cites=list(entry.cites),
            # every addressee's copy carries the answers — an `ask` to two is read and picked between
            # sessions, so each controller's copy must hold them (§4.10 *Suggested answers*)
            answers=list(entry.answers),
            shots=list(entry.shots),
            unanswered=dict(entry.unanswered) if entry.unanswered else None,
            routed=dict(entry.routed) if entry.routed else None,
        )

    def _pair(self, r: Session, other: str, now: datetime) -> Tally:
        """The pair tally `r` keeps for `other`, its window rolled forward: entries older than
        `PAIR_WINDOW` fall out, and `count` is what is left."""
        return _roll(r.threads.setdefault(f"pair:{other}", Tally()), now)

    def _pair_peek(self, r: Session, other: str, now: datetime) -> Tally | None:
        """The pair tally `r` keeps for `other`, its window rolled forward as `_pair` rolls it, or None where
        `r` keeps none: a read that creates no key and saves nothing (§4.9 *A scaled seat's bounds*, TD-1728)."""
        t = r.threads.get(f"pair:{other}")
        return None if t is None else _roll(t, now)

    def _check_bounds(self, sender: str, named: list[str], root: str, now: datetime) -> None:
        """A send is refused when the sender's tally, or any named addressee's, is at the bound —
        never a copy recipient's — and `bound_hit` is written on every record holding the thread
        so the other side learns the exchange stopped (design §4.10 "A bounded exchange")."""
        records = self._graph()
        if root:
            self._check_thread_bound(records, sender, named, root)
            return
        limit = mail.PAIR_BOUND
        if limit is None:
            return
        for sid in named:
            if sid != PERSON:
                self._check_pair_bound(records, sender, sid, limit, now)

    def _check_thread_bound(self, records: dict[str, Session], sender: str, named: list[str], root: str) -> None:
        """The exchange bound per thread."""
        limit = mail.THREAD_BOUND
        if limit is None:
            return
        at_bound = [
            sid for sid in (sender, *named) if sid != PERSON and records[sid].threads.get(root, Tally()).count >= limit
        ]
        if not at_bound:
            return
        for r in records.values():
            if root in r.threads:
                r.threads[root].bound_hit = True
                self._save(r)
        raise RpcError(
            f"thread {root} is at its bound of {limit} entries ({', '.join(at_bound)}): the send is "
            f"refused — ask the person, naming the thread's root {root} (`ao msg person --kind ask`), and "
            f"write the ruling as a `reply` on the thread; two peers ask their own team's techlead seat "
            f"first, where it has one (design §4.10)"
        )

    def _check_pair_bound(self, records: dict[str, Session], sender: str, sid: str, limit: int, now: datetime) -> None:
        """The exchange bound per pair, of messages replying to nothing."""
        # a scaled seat is one end (§4.9 *A scaled seat's bounds*, TD-1728): each side's tallies summed over
        # the two ends' seat records; mail within one seat read on its two records' tallies alone, by id
        if sid != sender and sender in mail.seat_records(records, sid):
            mine_side, their_side = [(records[sender], sid)], [(records[sid], sender)]
            x, y = sender, sid
        else:
            ends_a, ends_b = mail.seat_records(records, sender), mail.seat_records(records, sid)
            mine_side = [(records[a], b) for a in ends_a for b in ends_b]
            their_side = [(records[b], a) for b in ends_b for a in ends_a]
            x, y = [mail.seat_name(records[k]) if records[k].seat is not None else k for k in (sender, sid)]
        mine = [(r, t) for r, o in mine_side if (t := self._pair_peek(r, o, now)) is not None]
        theirs = [(r, t) for r, o in their_side if (t := self._pair_peek(r, o, now)) is not None]
        if sum(t.count for _, t in mine) < limit and sum(t.count for _, t in theirs) < limit:
            return
        marked: dict[str, Session] = {}
        for r, t in (*mine, *theirs):
            if t.count > 0:
                t.bound_hit = True
                marked[r.id + "@" + r.host] = r
        for r in marked.values():
            self._save(r)
        raise RpcError(
            f"{x} and {y} have exchanged {limit} messages replying to nothing inside "
            f"{mail.PAIR_WINDOW}: the send is refused — ask the person, naming both ends "
            f"(`ao msg person --kind ask`), and write the ruling as a `reply` on the answer, to the other end "
            f"(`ao msg <the other end> --kind reply --reply-to <the answer>`); "
            f"two peers ask their own team's techlead seat first, where it has one (design §4.10)"
        )

    def _person_holds(self, msg_id: str) -> list[MailEntry]:
        """Where a person's `--reply-to` looks: the person inbox first (a session's message to the
        person), then every session's copies (a person answering from a session's Inbox panel)."""
        return [e for e in self.person_inbox if e.id == msg_id] + [
            e for r in self._graph().values() for e in r.holds(msg_id)
        ]

    def _check_one_open_copy(self, records: dict[str, Session], sender: str, entry: MailEntry) -> None:
        """§4.10 *One open copy of a question* (TD-1379, TD-1383): an `ask` or a `steer` to the person is
        refused while the same sender — along the `superseded_by` chain, as `message_gate`'s `mine` reads
        it — has an open question there on the same matter: the same `about` and `subject` as each is
        stored (a copy storing no subject, a passed-up question, read by `mail.subject_of` of its text),
        case and runs of white space folded; with no `about`, the same text too. Either kind refuses
        either; another sender's question, a `note` and a `reply` are not read."""
        mine = {sender} | {k for k in records if sender in mail.chain(records, k, self._successor)}

        def on(m: MailEntry) -> str:  # one entry however it was spelled when sent (§4.4)
            return _fold(reference_of(m.about, m.repo) or m.about)

        about, subject = on(entry), _fold(entry.subject or mail.subject_of(entry.text))
        text = _fold(entry.text)
        for e in self.person_inbox:
            if not e.open or e.orphaned or e.from_ not in mine:
                continue
            if on(e) != about or _fold(e.subject or mail.subject_of(e.text)) != subject:
                continue
            if not about and _fold(e.text) != text:
                continue
            on = f" on {entry.about}" if entry.about else ""
            raise RpcError(
                f'you have {e.id} open to the person{on}, "{e.subject or mail.subject_of(e.text)}": wait for its '
                f"answer, or withdraw it (ao msg --withdraw {e.id}) and ask anew (design §4.10 *One open copy of "
                f"a question*)",
                open=e.id,
            )

    def _repo_moved(self, s: Session | None) -> tuple[bool | None, bool | None]:
        """(moved, keeps a board) of the repo of the session spoken to (§4.4b *What a session is told follows its
        repo*): its `repo`, else its `dir`, as this host's disk holds it. (None, None) where the home cannot read
        it: no session, one of another host, or a checkout that does not read."""
        root = (s.repo or s.dir) if s is not None and (s.host or self.host) == self.host else None
        if not root:
            return None, None
        moved = ledger_mod.checkout_moved(root)
        return moved, None if moved is None else workorders.board_path(root)[0] != "absent"

    def _wrapup_for(self, s: Session) -> str:
        return person_words.wrapup(self._repo_moved(s)[0])

    def _check_person_depth(self, sender: str, *, question: bool) -> None:
        """The person inbox's depths (design §4.10 *The numbers*): it fills exactly when the person
        has been away, so the refusal is a redirect to the channel with a `Due:` date.

        Two counts from 2026-10-04 (TD-324), each with its depth and per-sender depth: a question
        (an `ask`, a `steer`, a pass-up) is counted against the **open questions**, so
        one worker cannot fill the Inbox with asks that never lapse; anything else against the
        **FYIs**, every other entry still there that a session's send put there, so a seat's notes never stop its
        next question. A `system` FYI — `_system_note`'s notes, the *answered for you* notes — is outside both FYI
        counts, so no note of the home's can cause a session's note to be refused (§4.10 *The person inbox sheds its
        own*, rule 1, TD-2638); the Inbox's FYI number still counts it."""
        if question:
            counted = [e for e in self.person_inbox if e.open]
            depth, per, what = mail.PERSON_INBOX_DEPTH, mail.PERSON_SENDER_DEPTH, "open questions"
        else:
            counted = [e for e in self.person_inbox if not e.open and e.from_ != SYSTEM]
            depth, per, what = mail.PERSON_FYI_DEPTH, mail.PERSON_FYI_SENDER_DEPTH, "FYIs"
        full = None
        if depth is not None and len(counted) >= depth:
            full = f"{mail.PERSON_FULL_LEAD} {depth} {what}"
        elif per is not None and sum(1 for e in counted if e.from_ == sender) >= per:
            full = f"{mail.PERSON_FULL_LEAD} {per} {what} from {sender}"
        if full:
            moved, board = self._repo_moved(self.sessions.get(sender))
            raise RpcError(
                f"{full}: the person is away — {person_words.full_inbox(moved, question=question, board=board)} "
                "(design §4.10)"
            )

    def _mark(self, msg_id: str, *, person: bool = True, **fields: Any) -> None:
        """Write the same fact on every copy of one message, so both cards show it: the home is
        the one writer (design §4.4a). `pending=<id>` appends to the list; anything else is set.
        `person=False` marks the copies in session records alone, leaving the person inbox unwritten and
        unsaved (Not clear's undo, whose person copy is about to go: §4.10, TD-2688)."""
        for r in self._graph().values():
            copies = r.holds(msg_id)
            if not copies:
                continue
            for e in copies:
                _set_on(e, fields)
            self._save(r, sync=True)
        mine = [e for e in self.person_inbox if e.id == msg_id] if person else []
        for e in mine:
            _set_on(e, fields)
        if mine:
            self.person_store.save(self.person_inbox)
        if fields.get("outcome"):
            self._look_back(msg_id, fields["outcome"])

    def _keep_pictures(self, handed: MailEntry, text: str) -> None:
        """The entries a hand-off's outcome names, written into its draft folder's claim, so the sweep keeps the
        pictures while one is open (design §4.9f *Pictures outlive their note*, TD-3638). A write that fails is
        logged, never the caller's: the outcome stands."""
        repo = str((handed.entry or {}).get("repo") or "")
        ids: list[str] = []
        others: list[str] = []
        for m in entryid.REF_RE.finditer(text):
            if not m["repo"] and entryid.prefix_of(m["id"]) not in entryid.prefixes_of(repo):
                continue  # an ordinary word, or another repo's name: the outcome is prose (§4.4)
            # the repo's name alone or as the forge writes it, `<owner>/<name>`
            named = (m["repo"] or "").lstrip("([{`'\"*").rsplit("/", 1)[-1]
            if not named or named.casefold() == repo.casefold():
                ids.append(m["id"].upper())
            else:
                others.append(m[0])
        if handed.draft and repo and others:
            log.info("%s: %s name another repo than %s, so keep no pictures", handed.id, ", ".join(others), repo)
        if not (handed.draft and repo and ids):
            return
        folder = paths.attachments_dir() / handed.draft
        if not folder.is_dir():
            log.warning("%s: its pictures' folder %s is gone, so no entry keeps it", handed.id, handed.draft)
            return
        try:
            agent_common.claim_entries(folder, repo, ids, datetime.now(UTC))
        except OSError as e:
            log.warning("%s: could not keep the pictures for %s: %s", handed.id, ", ".join(ids), e)

    def _look_back(self, handed: str, outcome: dict[str, Any]) -> None:
        """**The seat's outcome ends the wait** (design §4.10 *A look*, §4.5a **Send to reviewer**,
        TD-292 slice 4): a look snoozed for the `handed` `ask` that just closed comes back — its
        `snoozed_for` cleared, and the outcome's line, when it has one, written on it as
        `looked_by: {seat, text}`. Any end of the debt brings it back: an outcome, the person's
        Dismiss of the handed row. The look is found by the handed entry's `look`, not by its own
        `snoozed_for`, so a look the person unsnoozed sooner still gets the seat's line."""
        held = next(((r.id, e) for r in self._graph().values() for e in r.inbox if e.id == handed and e.look), None)
        if held is None:
            return
        seat, h = held
        looks = [e for e in self.person_inbox if e.id == h.look]
        if not looks:
            return
        line = str(outcome.get("text") or "").strip()
        if line and outcome.get("state") == "blocked":
            line = f"blocked: {line}"
        for e in looks:
            if e.snoozed_for == handed:
                e.snoozed_for = None
            if line:
                e.looked_by = {"seat": seat, "text": line}
        self.person_store.save(self.person_inbox)

    def _close_entry(self, msg_id: str, reason: str, at: str) -> None:
        """Design §4.10 "One way of being closed": `closed_reason` is set whenever an entry closes,
        by whatever path, and the fields that existed before it are kept and still written —
        `expired` sets `expired_at` as today, and `lapsed`, `declined`, `go_with_it` and
        `asker_gone` set `closed_at` alone. (`replied` is the send path's, which writes `closed_by`
        and `closed_at` with the reply that answered.)"""
        if reason == "expired":
            self._mark(msg_id, expired_at=at, closed_reason=reason)
        else:
            self._mark(msg_id, closed_at=at, closed_reason=reason)

    def _system_note(
        self,
        to: str,
        text: str,
        *,
        wake: str = "note",
        team: str | None = None,
        ends: MailEntry | None = None,
        fold: Any = _NO_FOLD_GIVEN,
    ) -> None:
        """A `note` from `system` written **straight into the sender's mailbox** (design §4.10 "How
        the sender hears that one closed without a reply"): it does not pass through the send path,
        so no gate, no tally and no depth sees it, and no session can send as `system`. It reports
        what happened to the reader's own message and is never an instruction; `--reply-to` naming
        one is refused.

        `wake` is which of the section's three rules applies:

        - `person` — a decline, a *Go with it* or a **pause**, the three by which a person releases
          a sender that may be blocked in `ao wait`, and a person's **drop** of its claim (TD-150),
          news it must act on: they wake as a person's `reply` does and **refill** the budget;
        - `note` — a **resume**, ordinary: it wakes within the budget like any `note`;
        - `uncharged` — a **lapse**: outside the budget, neither spending nor refilling it, so a
          spent budget cannot hold a sender past the bound it set itself. It is carried on the note
          (`MailEntry.uncharged`) rather than beside the records, so it survives the two things
          that happen between a lapse and the wake it earns: a **resume**, which moves the note to
          the new record, and a host-agent **restart**, which reloads it (review of PR #245).

        A sender that has since been resumed is followed to its successor, as mail addressed to a
        superseded record is (§4.10 lifecycle): the note is about the conversation, not the id.

        `team` is the team a note is about, stamped where a sender's would be, so the Inbox files it
        under that team rather than *No team* (§4.10 *An envelope carries its sender's team*).

        `ends` is the question a lapse, *Go with it* or decline note ends: the note carries its
        `reply_to` and `root`, which is how a seat reads it as an answer waiting (§4.9b, TD-1051).

        `fold` is a note to the person's **fold key** (§4.10 *The person inbox sheds its own*, rule 2, TD-2640): the
        matter it tells, so a later note of that matter takes this one's place, or None for a one-off. Every call to
        the person names it — one that does not is a `TypeError` — and a note to a session never folds."""
        entry = MailEntry(id="m-" + secrets.token_hex(6), from_=SYSTEM, to=[to], at=now_iso(), kind="note", text=text)
        if ends is not None:
            entry.reply_to, entry.root = ends.id, ends.root or ends.id
        entry.team = team or None
        entry.subject = mail.subject_of(text)  # a `system` note's derived as any text's (§4.10, TD-561)
        entry.uncharged = wake == "uncharged"
        if to == PERSON:
            if fold is _NO_FOLD_GIVEN:
                raise TypeError("_system_note to the person names its fold key: fold=<key> or fold=None (§4.10)")
            self._file_person_system(entry, fold=fold if isinstance(fold, str) and fold else None)
            return
        records = self._graph()
        sid, seen = to, {to}
        while (r := records.get(sid)) is not None and r.state == "closed" and r.superseded_by:
            sid = r.superseded_by
            if sid in seen:
                break
            seen.add(sid)
        r = records.get(sid)
        if r is None:
            return  # the sender's record is gone: there is nobody left to tell
        entry.to = [sid]
        r.inbox.append(entry)
        if wake == "person":
            self._refill(r, sync=True)  # saves the record and pokes the waits
        else:
            self._save(r, sync=True)
            self._poke_waits()

    def _file_person_system(self, entry: MailEntry, fold: str | None = None) -> None:
        """File a `system` FYI in the person inbox and save it — `_system_note`'s notes and the home's two *answered
        for you* notes alike — moving the oldest `system` FYIs by `at` to the archive (`why: cap`) in the same save
        while the person inbox holds more than `PERSON_SYSTEM_FYI_CAP` of them (design §4.10 *The person inbox sheds
        its own*, rule 1, TD-2639). The entries `person_fyi_kept` keeps are passed over, and so is the new one. The
        archive is written before the person inbox is saved; an append that fails is logged and the note is filed
        without the move.

        `fold` is the note's fold key (rule 2, TD-2640; None, the hook's two notes among them, never folds): each
        `system` FYI in the person inbox with the same key — read, put on a board or not — moves to the archive (`why:
        fold`) and the new entry, under its own new id, stands for them all: `folds` their count (an unfolded one 1)
        plus one, `first_at` the earliest of their `first_at`, else `at`. A fold whose archive append fails files the
        note unfolded beside the older one, which the next note of its key folds."""
        if fold is not None:
            entry.fold = fold
            older = [e for e in self.person_inbox if e.from_ == SYSTEM and not e.open and e.fold == fold]
            if older:
                try:
                    self.person_archive.append(older, "fold", datetime.now(UTC))
                except OSError:
                    log.exception("archiving the person inbox's note of %s failed: the new one is filed unfolded", fold)
                else:
                    entry.folds = sum(e.folds or 1 for e in older) + 1
                    entry.first_at = min((e.first_at or e.at for e in older), key=_parse)
                    gone = {id(e) for e in older}
                    self.person_inbox[:] = [e for e in self.person_inbox if id(e) not in gone]
        self.person_inbox.append(entry)
        system = [e for e in self.person_inbox if e.from_ == SYSTEM and not e.open]
        excess = len(system) - mail.PERSON_SYSTEM_FYI_CAP
        if excess > 0:
            movable = [e for e in system if e is not entry and not person_fyi_kept(e)]
            moved = sorted(movable, key=lambda e: _parse(e.at))[:excess]
            try:
                self.person_archive.append(moved, "cap", datetime.now(UTC))
            except OSError:
                log.exception("archiving the person inbox's oldest system notes failed: the note is filed without")
            else:
                gone = {id(e) for e in moved}
                self.person_inbox[:] = [e for e in self.person_inbox if id(e) not in gone]
        self.person_store.save(self.person_inbox)

    async def rpc_pass_up(
        self,
        id: str,
        recommend: str,
        answers: list[str] | str | None = None,
        question: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao msg --pass-up <id> --recommend "<line>" [--answer …]` (design §4.9b *Passing up
        keeps the thread and the asker*, TD-075 step 3): the addressee of an open `ask` or `steer`
        hands it to the person, once, with a recommendation.

        The person inbox gets **the asker's own entry** — same id, same sender, kind, text, default
        and bound (passing up buys no time) — so everything §4.10 already does with a reply follows
        by itself: the person's reply goes to the asker, is copied to the passer (who is in the
        entry's `to`), closes every copy, and the asker owes an outcome on it as on any question
        the person answered. On that copy the passer's suggested answers are its `answers`, the
        recommendation first, so the person's part is one press; the recommendation itself is
        `recommend`, labelled as the passer's. Open to the entry's addressee only — a copy
        recipient did not receive the question — and never to the person.

        **A pass to the person carries the passer's question** (TD-1846): `question`, the asker's question restated
        for the person — its first paragraph one plain sentence, the rest the passer's context — cleaned as an
        entry's text is with its paragraph breaks kept, refused past `TEXT_CAP` bytes, never cut, and held with the
        copy's answers to §4.10 *Text a person reads is checked at its writer* before the depths: a problem of rules
        1 and 2 refuses the pass, rule 4's lines come back as `warnings`. Stored as `recommend.question`."""
        if mail.is_person(caller):
            raise RpcError("the person is the top of the ladder: there is nobody to pass a question up to (§4.9b)")
        me = self._graph().get(self._addr(str(caller)))
        if me is None:
            raise RpcError(f"{caller} cannot pass anything up: this host agent has no record of it (design §4.10)")
        passer_repo = await self._record_repo(me)  # read before the checks, as a send's is (§4.10, TD-3998)
        e = self._passable(me, id, self._addr(str(caller)))
        mine = self._addr(str(caller))
        if landed := self._landed_pass(id, {me.id, mine}):  # a retry after a kill between the two saves (§4.10)
            where, one = landed
            self._mark_pass(id, one)
            await self._push_changes()
            return {"id": where, "msg": id, "passed_up": one["at"], "recommend": dict(one["recommend"]), "repeat": True}
        line, picks = _pass_picks(recommend, answers)
        asked = _clean_question(question)
        if director := self._director_to_pass_to(mine, self._addr(e.from_)):
            if asked:
                raise RpcError(PASS_UP_TO_DIRECTOR)
            return await self._pass_to_director(e, me.id, director, line, picks, passer_repo)
        if not asked:
            raise RpcError(PASS_UP_QUESTION)
        warnings = _check_passed_question(asked, picks)
        self._check_person_depth(e.from_, question=True)  # it is the asker's question in the person inbox
        at = now_iso()
        rec = {"by": me.id, "text": line, "question": asked}
        if passer_repo:
            rec["repo"] = passer_repo  # its bare refs are its passer's repo's (§4.10 *The text's own repo*)
        one = {"by": me.id, "at": at, "to": PERSON, "recommend": rec}
        # the copy that lands is saved first, carrying the pass; only then are the other copies marked (§4.10
        # *A move outside a send saves the side the mail lands on first*)
        up = self._passed_copy(e, one, picks)
        self.person_store.save([*self.person_inbox, up])
        self.person_inbox.append(up)
        self._mark_pass(id, one)  # every copy says it went up
        await self._push_changes()
        got: dict[str, Any] = {"id": PERSON, "msg": id, "passed_up": at, "recommend": rec, "answers": picks}
        if warnings:
            got["warnings"] = warnings
        return got

    def _passable(self, me: Session, id: str, mine: str) -> MailEntry:
        """The entry `id` in the passer's inbox, checked to be one it may pass up; `mine` is the caller's address."""
        held = [e for e in me.inbox if e.id == id]
        if not held:
            raise RpcError(f"{me.id} holds no entry {id}: pass up a question addressed to you (design §4.9b)")
        e = held[0]
        if e.kind not in ("ask", "steer"):
            raise RpcError(f"{id} is a {e.kind}: only an ask or a steer is passed up (design §4.9b)")
        if me.id not in e.to:
            raise RpcError(f"{id} was copied to you, not addressed to you: its addressee passes it up (design §4.9b)")
        if me.id in e.passers() or mine in e.passers():
            raise RpcError(f"{id} was passed up at {e.passed_up}: each seat passes a question up once (design §4.9b)")
        if e.passed_up and e.passed_to != mine:
            raise RpcError(
                f"{id} was passed up at {e.passed_up}: {e.passed_to} holds it now, wait for their answer (design §4.9b)"
            )
        if not e.open:
            raise RpcError(f"{id} is already closed ({e.closed_reason}): there is nothing to pass up (design §4.9b)")
        if e.from_ == PERSON:
            raise RpcError(f"{id} is the person's own question: answer it (design §4.9b)")
        return e

    def _director_to_pass_to(self, passer: str, asker: str) -> str | None:
        """The org's director seat a pass goes to (design §4.9b *The director answers what is passed up to it*,
        TD-661): its address where one stands that can be filled (`_is_director`: not suspended, sat out or at
        its fill ceiling) and neither the passer nor the asker is it; else None, and the pass goes to the person."""
        for key, r in self._graph().items():
            if key not in (passer, asker) and self._is_director(r):
                return key
        return None

    @staticmethod
    def _apply_pass(e: MailEntry, one: dict[str, Any]) -> bool:
        """One pass written on one copy (§4.9b, TD-661): `passes` gains it, `passed_up` and `recommend` are the
        latest's, and a pass to a seat adds the seat to `to`. A copy already holding a pass by the same passer is
        left as it is (§4.10, TD-2688: each seat passes a question once, so it is this pass, landed or marked
        before a kill). Each copy gets its own lists. Says whether it changed the copy."""
        if any(str(p.get("by") or "") == one["by"] for p in e.passes):
            return False
        e.passes = [*[dict(p) for p in e.passes], dict(one)]
        e.passed_up, e.recommend = one["at"], dict(one["recommend"])
        if one["to"] != PERSON and one["to"] not in e.to:
            e.to = [*e.to, one["to"]]
        return True

    def _passed_copy(self, e: MailEntry, one: dict[str, Any], picks: list[str]) -> MailEntry:
        """The copy a pass lands (§4.10 *A move outside a send saves the side the mail lands on first*, TD-2688):
        built from the passer's own copy `e`, never `e` itself, with the pass applied in memory, unread, carrying
        the passer's answers."""
        up = self._copy(e)
        up.passes = [dict(p) for p in e.passes]
        self._apply_pass(up, one)
        up.read_at = None
        up.answers = picks
        return up

    def _landed_pass(self, msg: str, by: set[str]) -> tuple[str, dict[str, Any]] | None:
        """**The pass landed** (§4.10 *A move outside a send saves the side the mail lands on first*, TD-2688): an
        open copy of `msg` in the person inbox, or in a seat's inbox, whose `passes` holds a pass by the caller (`by`,
        its id or its address) whose `to` is where that copy sits. Returns where it sits and that pass, or None."""
        holders = [(PERSON, self.person_inbox), *((key, r.inbox) for key, r in self._graph().items())]
        for where, inbox in holders:
            for e in inbox:
                if e.id != msg or not e.open:
                    continue
                for p in e.passes:
                    if str(p.get("by") or "") in by and str(p.get("to") or PERSON) == where:
                        return where, dict(p)
        return None

    def _mark_pass(self, msg: str, one: dict[str, Any]) -> None:
        """A pass written on every copy of `msg` (§4.9b, TD-661), by `_apply_pass`, so the person's reply is copied
        to every passer and the seat's copy is addressed to it. A copy that already carries this passer's pass —
        the copy that landed — is skipped, and only a record or person inbox it changed is saved."""
        for r in self._graph().values():
            if [e for e in r.holds(msg) if self._apply_pass(e, one)]:
                self._save(r, sync=True)
        if [e for e in self.person_inbox if e.id == msg and self._apply_pass(e, one)]:
            self.person_store.save(self.person_inbox)

    async def _pass_to_director(
        self, e: MailEntry, by: str, director: str, line: str, picks: list[str], passer_repo: str | None
    ) -> dict[str, Any]:
        """A pass to the org's director seat (design §4.9b, TD-661): the asker's own entry in the director's
        inbox — never refused as full, since the question is already counted on the asker's side — which makes
        the seat due by `asks` (§6 rule 3), carrying the passer's answers, its recommendation first. The
        director answers it with `--source`, or passes it on to the person, its pass the last."""
        at = now_iso()
        rec = {"by": by, "text": line}
        if passer_repo:
            rec["repo"] = passer_repo  # as a pass to the person's (§4.10 *The text's own repo*)
        one = {"by": by, "at": at, "to": director, "recommend": rec}
        d = self._graph()[director]
        # the director's copy lands first, carrying the pass, built from the passer's own copy; only then are the
        # other copies marked (§4.10 *A move outside a send saves the side the mail lands on first*, TD-2688). A
        # director already holding the question as an addressee lands nothing: its copy is marked with the rest.
        if not any(x.id == e.id for x in d.inbox):
            landing = self._passed_copy(e, one, picks)
            d.inbox.append(landing)
            try:
                self._save(d, sync=True)
            except BaseException:
                d.inbox.remove(landing)
                raise
        self._mark_pass(e.id, one)
        self._poke_waits()
        await self._push_changes()
        return {"id": director, "msg": e.id, "passed_up": at, "recommend": rec, "answers": picks}

    async def rpc_msg_withdraw(self, id: str, caller: Any = None) -> dict[str, Any]:
        """`ao msg --withdraw <id>` (design §4.10 *Withdrawing a question*, TD-1382): a sender takes
        back its own open question to the person. The entry must be an `ask` or a `steer` in the
        person inbox, open, and the caller's own — its `from_` a record whose `superseded_by` chain
        reaches the caller, so a resumed sender withdraws what it asked before the resume. It
        closes `withdrawn` on every copy (the person's, the sender's outbox, a seat's that passed it
        up) and clears `paused_at`. Nobody is told: no `system` note, and a row withdrawn inside the
        notify hold is never told, since the hold reads only open rows. Refused in the section's
        order: the person, no record, not in the person inbox, not the caller's (an orphaned one
        among them), a `note` or `reply`, closed for another reason. A second withdraw of the
        caller's own withdrawn entry answers as the first did."""
        if mail.is_person(caller):
            raise RpcError("the person withdraws nothing: delete or dismiss it (design §4.10 *Withdrawing a question*)")
        records = self._graph()
        me = records.get(self._addr(str(caller)))
        if me is None:
            raise RpcError(f"{caller}: this host agent has no record of the caller (design §4.10)")
        caller_key = self._addr(str(caller))
        held = [e for e in self.person_inbox if e.id == id]
        if not held:
            raise RpcError(
                "--withdraw takes back a question to the person; a question to a session is answered, lapses or "
                "expires (design §4.10 *Withdrawing a question*)"
            )
        e = held[0]
        self._being_answered(id)  # a lifting answer is being written (§4.10, TD-1833)
        mine = {k for k in records if caller_key in mail.chain(records, k, self._successor)}
        if e.orphaned or e.from_ not in mine:
            raise RpcError(f"{id} is {e.from_}'s question: only its asker withdraws it (design §4.10)")
        if e.kind not in ("ask", "steer"):
            raise RpcError(f"nothing waits on a {e.kind}: the person dismisses it (design §4.10)")
        if not e.open and e.closed_reason != "withdrawn":
            raise RpcError(f"{id} is already closed ({e.closed_reason}) (design §4.10)")
        if e.open:
            self._close_entry(id, "withdrawn", now_iso())
            self._mark(id, paused_at=None)
            await self._push_changes()
        return {"id": PERSON, "msg": id, "closed_reason": "withdrawn", "closed_at": e.closed_at}

    async def rpc_inbox(
        self,
        id: str | None = None,
        unread: bool = False,
        caller: Any = None,
        sent: bool = False,
        watching: bool = False,
        person_questions: bool = False,
        hold: bool = False,
        only: str | None = None,
    ) -> dict[str, Any]:
        """`ao inbox [--unread]` (design §4.10): a session reads its own inbox and nobody else's;
        that read — and nothing else — sets `read_at` (lifecycle stage 2: delivered into a turn).
        `hold` (§4.10 *What survives a restart and a dropped link*, TD-2595): a session's read answers the
        entries and stamps nothing, clears no bell and saves nothing — `inbox_ack` does, once the CLI has
        printed them — and its `unread` is the count as it will stand once the shown entries are acked. A
        read without `hold` (an older client, or another) stamps at the answer, as before.
        A person (no caller) reads any session's inbox, as the Inbox panel does, and sets nothing:
        a person is not the session. A person naming no session reads the org's person inbox, and
        that read sets nothing either. The person's own shell naming `person` reads it too (TD-2536); naming no
        id it reads its own, as any session does. Each entry says whether its sender is one of the reader's
        controllers, a person, or neither — the rule stated where the mail is read.

        `sent` (design §4.9b, TD-075 step 4) reads the **outbox** instead — a session's own, and a
        person any session's, exactly as the inbox is read — and marks nothing: it is what the
        session itself sent, so there is nothing to have read. The person inbox keeps no outbox.

        `watching` (§4.10 *Told on Telegram*, *Looking*; TD-319): the person's read from a page whose
        document is visible, which the home keeps the time of — a row whose hold ends soon after is
        not told. A session's read never says so.

        `only` (§4.5 *Page loads*, TD-3962) is a mail fold's read of the person inbox: the one entry of that id,
        from `entries` or `handed`, and no other part of the read. A session's inbox is read whole."""
        # the person's own shell names `person` and reads the person inbox as the person does, marking
        # nothing (§4.8 *The person's own shell is the person*, TD-2536): a UI run in it reads `id=person`
        person_box = id == PERSON and mail.as_person(caller, self._graph())
        if watching and (mail.is_person(caller) or person_box):
            self._notify_watching(datetime.now(UTC))
        if person_questions:
            return self._person_questions(caller)
        if sent:
            return self._sent(id, caller)
        if mail.is_person(caller) or person_box:
            if not id or id == PERSON:
                return await self._read_person_inbox(unread, only)
            s = self._find(self._addr(id))  # another host's too: the mailbox is the home's (step 5)
            mark = False
        else:
            me = self._addr(caller)
            if id and self._addr(id) != me:
                raise RpcError(f"{me} cannot read {id}'s inbox: nobody reads another session's inbox (design §4.10)")
            s = self._find(me)
            mark = True
        entries = [e for e in s.inbox if not (unread and e.read_at)]
        shown = sum(1 for e in entries if not e.read_at)
        if mark and not hold and shown:
            at = now_iso()
            for e in entries:
                e.read_at = e.read_at or at
            s.last_read_at = at  # the newest read, which the doorbell's run is read against (§4.10, TD-2592)
            self._bell_cleared(s)  # a read answers the bell (§4.10, TD-347)
            self._save(s, sync=True)
            await self._push_changes()
        who = self._address(s)
        return {
            "id": who,
            "entries": [
                {
                    **mail.read_answers(e.to_dict()),  # labels and consequences (§4.10, TD-913)
                    "from_role": mail.from_role(
                        self._graph(), who, e.from_, controllers=self._ctl, direct=self._direct_mark(e)
                    ),
                }
                for e in entries
            ],
            "threads": {k: t.to_dict() for k, t in s.threads.items()},
            "sends": [e.to_dict() for e in s.sends[-3:]],
            # a held read's count is as it stands once the shown entries are acked (§4.10, TD-2595)
            "unread": s.unread() - (shown if mark and hold else 0),
        }

    async def _read_person_inbox(self, unread: bool, only: str | None) -> dict[str, Any]:
        """The person's read of the org's person inbox, which sets nothing (`rpc_inbox`)."""
        held = [e for e in self.person_inbox if not (unread and e.read_at) and (not only or e.id == only)]
        # a handed entry still owed → its addressee, whose own open question on the thread
        # the person's reply would close and so refill the seat
        handed = {e.id: s.id for s in self.sessions.values() for e in s.inbox if e.handed_entry and e.owes}
        # a seat's own question: the person's answer to it fills the seat too (§4.9b, TD-1051)
        seats = {s.id for s in self.sessions.values() if s.seat}
        inboxes: dict[str, dict[str, list[tuple[str, str]]] | None] = {}  # askers' replies, once a read
        # a node's asker's board is the home's checkout of its repo, named at each read and never stored, so
        # a checkout registered later is named at the next (§4.10, TD-2562): "" where the home holds none
        boards: dict[str, str] = {}
        # a build stage's look whose entry is a live check keeps the open line's road, so its standing is
        # that road's (§4.10 *A live check's look keeps the road above*, TD-2562): read here, never stored
        live: set[str] = set()
        for e in held:
            if isinstance(e.orphaned, dict) and e.open and self._node_asker(e.orphaned):
                name, root = await self._orphan_board(e.orphaned, e.repo)
                boards[e.id] = name if root else ""
            if isinstance(e.orphaned, dict) and e.open and await self._orphan_live_check(e):
                live.add(e.id)
        # the repo whose claims an orphaned question's answer reaches, as the press reads it (TD-4130): only
        # where the stamp's path alone would name another
        names = queue_mod.repo_roots(self._repos)
        claims: dict[str, str] = {}
        for e in held:
            if isinstance(e.orphaned, dict) and e.open:
                repo = boards.get(e.id) or mail.claim_repo(e.orphaned, names)
                if repo != mail.claim_repo(e.orphaned):
                    claims[e.id] = repo
        review = settings_mod.director(settings_mod.load())["review"]
        box = {
            "id": PERSON,
            "entries": [
                {
                    **mail.read_answers(e.to_dict()),  # labels and consequences (§4.10, TD-913)
                    "from_role": mail.from_role(self._graph(), PERSON, e.from_, controllers=self._ctl),
                    # the director's act record drawn as `director.review` says, read at this draw (§4.9b *How
                    # the person sees the acts*, TD-1936)
                    **({"review": review} if e.shows == "act" else {}),
                    # a question a reply to which fills its seat — on a handed entry's thread
                    # (TD-218) or a seat's own (TD-1051): the Reply composer's line is `refill`
                    "on_handed": e.open
                    and e.kind in ("ask", "steer")
                    and (handed.get(e.root) == e.from_ or e.from_ in seats),
                    # the person's newest reply on an answered question still owing (§4.5 screen 12 *A
                    # press is never left stranded*, TD-1843): an exited asker's press line says it
                    **(
                        {"replied_at": self._person_replied_at(e, inboxes)}
                        if e.kind in ("ask", "steer") and e.closed_reason in ("replied", "go_with_it") and not e.outcome
                        else {}
                    ),
                    **(
                        {
                            "orphaned": {
                                **(e.orphaned or {}),
                                **({"board": boards[e.id]} if e.id in boards else {}),
                                **({"live_check": True} if e.id in live else {}),
                                **({"claim_repo": claims[e.id]} if e.id in claims else {}),
                            }
                        }
                        if e.id in boards or e.id in live or e.id in claims
                        else {}
                    ),
                }
                for e in held
            ],
        }
        if only:
            return {**box, "handed": handed_list(self._graph(), only)}
        return {
            **box,
            # work the person handed a session (§4.10 *An entry handed to a seat*, TD-218 slice 3):
            # its one copy is the holder's, so the person's read lists it beside the inbox —
            # while it owes its outcome, or came back `blocked` — for the row under *Waiting on
            # them*; Dismiss names its id, and its outcome is written on that copy
            "handed": handed_list(self._graph()),
            # the restart rows that stop someone, as §4.10's list holds them now: the page draws those under
            # *Alerts* and the other restart rows under *Also for you* (§4.5d *The row's kind says which are alerts*)
            "stops": sorted(self._notify_restart_rows(self._graph(), {})),
            "threads": {},
            "sends": [],
            "unread": sum(1 for e in self.person_inbox if not e.read_at),
            "rev": self.person_store.rev,  # the revision the `inbox` push names (§4.4, TD-616)
            # design §4.10 *The Inbox is a queue* (TD-079): the endings of the state rows
            # the Inbox showed, newest first, and the person's *not now* on a state row.
            # Neither is mail and both belong to the home, so the person's read carries
            # them here rather than making the page ask twice.
            "trail": [dict(e) for e in self.trail],
            "attention_snoozed": dict(self.attention_snoozed),
            # the FYI heading's *· n moved to the archive this week* (§4.10 *The person inbox sheds its
            # own*, §4.5a *Inbox: FYI, the archive line*, TD-2639): by age or the cap, in the last 7 days
            "archived_week": self.person_archive.week(datetime.now(UTC)),
        }

    def _person_questions(self, caller: Any) -> dict[str, Any]:
        """`ao inbox --person-questions` (design §4.7, §4.8, §4.9b *Woken by the home*, TD-1934): the open `ask`s and
        `steer`s in the person inbox, by id, sender, kind, `about` and subject, marking nothing — the one read of the
        person inbox a session is given, the director seat's alone under its `work` grant; refused to every other
        caller, the person included (who reads the Inbox)."""
        me = self._is_director_seat(str(caller)) if not mail.is_person(caller) else None
        if me is None:
            raise RpcError(
                "--person-questions is the director seat's read under its work grant (design §4.9b): a session reads "
                "no inbox but its own"
            )
        if not self._director_works(me):
            raise RpcError(director_work.WORK_OFF)
        return {
            "id": PERSON,
            "questions": [
                {
                    "id": e.id,
                    "from": e.from_,
                    "kind": e.kind,
                    "about": e.about,
                    "subject": e.subject,
                    "at": e.at,
                }
                for e in self.person_inbox
                if e.kind in ("ask", "steer") and e.open and e.from_ != PERSON
            ],
        }

    async def rpc_inbox_ack(self, ids: list[str] | None = None, caller: Any = None) -> dict[str, Any]:
        """`inbox_ack {ids}` (design §4.10 *What survives a restart and a dropped link*, TD-2595): the CLI's
        word that it printed a held read's entries. A session's own: the person's, or a call with no caller, is
        refused. It stamps `read_at`, at the ack's time, on the caller's own unread entries among `ids` and passes
        over every other id — read already, deleted or moved since the read, not the caller's — so it never
        fails on mail that went. Where it stamps any it writes `last_read_at`, clears the bell, saves (synced)
        and pushes; where it stamps none it leaves `last_read_at` where it was. The reply's `mail` line, added
        after the method ran, is the count after the ack."""
        if mail.is_person(caller):
            raise RpcError("an inbox ack is a session's own: a person's read marks nothing (design §4.10)")
        s = self._find(self._addr(caller))
        want = {str(i) for i in ids or []}
        at = now_iso()
        acked = []
        for e in s.inbox:
            if e.id in want and not e.read_at:
                e.read_at = at
                acked.append(e.id)
        if acked:
            s.last_read_at = at  # the newest read, which the doorbell's run is read against (§4.10, TD-2592)
            self._bell_cleared(s)  # a read answers the bell (§4.10, TD-347)
            self._save(s, sync=True)
            await self._push_changes()
        return {"id": self._address(s), "acked": acked, "unread": s.unread()}

    def _person_replied_at(
        self, e: MailEntry, inboxes: dict[str, dict[str, list[tuple[str, str]]] | None]
    ) -> str | None:
        """When the person last replied on `e`, a question they answered (§4.5 screen 12 *A press is never left
        stranded*, TD-1843): the `at` of the newest message in its asker's inbox `from` the person whose `reply_to`
        is its id and which is not the answer that closed it (`closed_by`; a `go_with_it` close has none, so its
        first such reply counts). The asker's inbox is found through `_find`, wherever its host is, and indexed once
        per read by `reply_to`; None where there is no such reply, or no record."""
        asker = self._addr(e.from_)
        if asker not in inboxes:
            try:
                box = self._find(asker).inbox
            except RpcError:
                inboxes[asker] = None
            else:
                index: dict[str, list[tuple[str, str]]] = {}
                for x in box:
                    if x.from_ == PERSON and x.reply_to and x.at:
                        index.setdefault(x.reply_to, []).append((x.id, x.at))
                inboxes[asker] = index
        got = [at for mid, at in (inboxes[asker] or {}).get(e.id, ()) if mid != e.closed_by]
        return max(got) if got else None

    def _sent(self, id: str | None, caller: Any) -> dict[str, Any]:
        if mail.is_person(caller):
            if not id or id == PERSON:
                raise RpcError("the person inbox keeps no sent list: name the session whose sent mail to read")
            s = self._find(self._addr(id))
        else:
            me = self._addr(caller)
            if id and self._addr(id) != me:
                raise RpcError(f"{me} cannot read {id}'s sent mail: nobody reads another session's mail (design §4.10)")
            s = self._find(me)
        return {
            "id": self._address(s),
            "sent": True,
            "entries": [e.to_dict() for e in s.outbox],
            "unread": s.unread(),
        }

    async def rpc_pr_reads(self, id: str, pr: int, caller: Any = None) -> dict[str, Any]:
        """`pr_reads {id, pr}` (design §4.9c *What this replaces*, the first shape's "Whose turn it is", TD-315 slice
        2): the `ask`s session
        `id` sent carrying `pr`, oldest first, each one's addressees, time, whether it is open, and
        the `verdict` of its last reply with that reply's time — structured fields and never text, as
        `prs_waiting` is. Answered to the author itself, to a session one of those asks is addressed
        to, and to a person; the home answers it and times nothing. A read, marking nothing."""
        try:
            pr = int(pr)
        except (TypeError, ValueError):
            raise RpcError(f"pr is a PR's number, not {pr!r}") from None
        s = self._find(self._addr(id))
        asks = [e for e in s.outbox if e.kind == "ask" and e.pr == pr]
        # an extra seat answers for its seat (§4.9 *A scaled seat holds its review stage*, TD-1547): each
        # addressee reads as its seat, so `ao pr held` matches an ask the extra holds to the seat's link
        extras = held_mod.extras_of(self._graph().values())
        if not mail.is_person(caller) and not self._is_self(s, caller):
            me = held_mod.seat_address(self._addr(caller), extras)
            if not any(held_mod.seat_address(self._addr(x), extras) == me for e in asks for x in e.to):
                raise RpcError(
                    f"{me} cannot read {id}'s reads of PR #{pr}: its author, a reader it asked, or a person "
                    f"reads them (design §4.9c)"
                )
        replies: dict[str, MailEntry] = {}
        for e in s.inbox:  # the replies landed in the asker's inbox, oldest first
            if e.kind == "reply" and e.reply_to:
                replies[e.reply_to] = e
        reads = []
        for e in sorted(asks, key=lambda e: e.at):
            if e.routed and any(x.closed_reason == "rerouted" and x.root == e.root for x in asks):
                continue  # a moved copy is read through the reader's ask it was moved from, below
            # a reader's ask moved from a reader that could not answer (§4.9b, TD-1480) reads as its moved copy
            # does: the PR stays asked while the copy is out, and the person's reply to it is the PR's read
            now_at = e
            if e.closed_reason == "rerouted":
                moved = [x for x in s.outbox if x.root == e.root and x.routed and x.id != e.id and x.at >= e.at]
                now_at = moved[-1] if moved else e
            last = replies.get(now_at.id)
            reads.append(
                {
                    "id": e.id,
                    "to": [held_mod.seat_address(x, extras) for x in e.to],
                    "at": e.at,
                    "open": now_at.open,
                    "verdict": last.verdict if last else None,
                    "replied_at": last.at if last else None,
                }
            )
        return {"id": self._address(s), "pr": pr, "asks": reads}

    async def rpc_thread(self, msg: str, caller: Any = None) -> dict[str, Any]:
        """`ao inbox --thread <id>` and the Inbox's message page (design §4.7, §4.5 screen 6,
        TD-136, TD-2430): one entry and its whole thread — every entry sharing its `root`, gathered
        across the person inbox and every record's inbox and outbox the home holds (the one graph,
        a node's records among them), one per id (the person inbox's copy first, then the first
        found), oldest first. The person's own replies are in it though the person inbox keeps no
        sent list: they live in the askers' inboxes. `pruned` says the root itself is held nowhere
        any more, so the thread starts after a gap. A read, marking nothing; **a person's only, and
        an own end's** — a thread spans other sessions' mailboxes, which no other session reads
        (§4.10); an own end (`mail.own_end`) reads it whatever its `controllers`, so a session the
        person started from a Queue card's mail item reads the item it was started on (§4.8
        *`thread` passes an own end*, TD-1066).

        For the person alone (`mail.as_person`; an own end reads only what the person inbox holds) an
        id the person inbox does not hold is looked up in every mailbox, and last, where no mailbox
        holds it, in the person inbox's archive (§4.5 screen 6 *An entry no row of the page holds*).
        `entry` is the copy found — the person inbox's, else its (first) addressee's inbox, else its
        sender's outbox, ties by record id — `to` its addressees, and `held_by` where that copy is:
        `person`, `inbox`, `outbox` or `archive`."""
        agent_common.person_only(
            caller, "read a thread, gathered across every session's mailbox", "§4.10", self._graph(), own_end_ok=True
        )
        graph = self._graph()
        # an `@<host>` id reads as it always did: the person inbox alone
        wide = mail.as_person(caller, graph) and "@" not in msg
        held = next((e for e in self.person_inbox if e.id == msg), None)
        held_by, archived = "person", None
        if held is None and wide:
            held, held_by = self._held_copy(graph, msg)
            if held is None:
                line = await asyncio.to_thread(self.person_archive.find, msg)  # reads files
                if line is not None:
                    held, held_by, archived = MailEntry.from_dict(line), "archive", line.get("archived_at")
                    graph = self._graph()  # read again: the loop ran meanwhile
        if held is None:
            raise RpcError(f"nothing holds {msg}" if wide else f"the person inbox holds no entry {msg}")
        root = held.root
        boxes = [self.person_inbox, *(box for s in graph.values() for box in (s.inbox, s.outbox))]
        if archived is not None:
            boxes.append([held])
        found: dict[str, MailEntry] = {}
        chains: list[list[str]] = []  # each mailbox's thread entries in the order they landed there
        for box in boxes:
            chain = [e.id for e in box if e.root == root]
            for e in box:
                if e.root == root:
                    found.setdefault(e.id, e)
            chains.append(chain)

        def read(e: MailEntry) -> dict[str, Any]:
            return {
                **mail.read_answers(e.to_dict()),
                "from_role": mail.from_role(graph, PERSON, e.from_, controllers=self._ctl),
            }

        return {
            "id": msg,
            "root": root,
            "entry": {**read(held), **({"archived_at": archived} if archived is not None else {})},
            "to": list(held.to),
            "held_by": held_by,
            "entries": [read(e) for e in _oldest_first(found, chains)],
            "pruned": root not in found,
        }

    def _held_copy(self, graph: Mapping[str, Session], msg: str) -> tuple[MailEntry | None, str]:
        """The copy of `msg` a session's mailbox holds, for an id the person inbox does not (design §4.5 screen 6
        *An entry no row of the page holds*): its addressee's inbox (the first addressee's, for one sent to
        several), else its sender's outbox, ties by record id; and which, `inbox` or `outbox`."""
        best: tuple[tuple[int, int, str], MailEntry, str] | None = None
        for address, s in graph.items():
            for kind, rank, box in (("inbox", 0, s.inbox), ("outbox", 1, s.outbox)):
                for e in box:
                    if e.id != msg:
                        continue
                    place = e.to.index(address) if not rank and address in e.to else len(e.to)
                    key = (rank, place, address)
                    if best is None or key < best[0]:
                        best = (key, e, kind)
        return (best[1], best[2]) if best else (None, "")

    async def rpc_inbox_delete(self, msg: str, id: str | None = None, caller: Any = None) -> dict[str, Any]:
        """The Inbox panel's delete (design §4.10 lifecycle, §4.5a): a person removes one entry
        from one session's inbox — that record's copy only, so the sender's and any other
        addressee's copies stay, and a thread stays one thread on their side. Refused to every
        session, itself included: a session's inbox is read-only to it through the RPCs, and an
        entry leaves outside its lifecycle only with its record or by a person's hand. Naming no
        session (or `person`) deletes from the org's person inbox — the top bar's delete — and the
        sender's copy stays there too.

        **Deleting is declining, and nothing vanishes at once** (design §4.10, 2026-09-19): in the
        person inbox, deleting an *open* `ask` or `steer` closes it `declined` — a deletion is an
        answer, and silence is not — and the entry stays for the retention window like any closed
        one; the asker is told by a `system` note that wakes it as a person's reply does. A `note`,
        or anything already closed, is removed outright, as it always was."""
        agent_common.person_only(caller, "delete mail", "§4.10", self._graph())
        if not id or id == PERSON:
            held = [e for e in self.person_inbox if e.id == msg]
            if not held:
                raise RpcError(f"the person inbox holds no entry {msg}")
            self._being_answered(msg)  # a lifting answer is being written (§4.10, TD-1833)
            if held[0].open:
                e = held[0]
                self._close_entry(msg, "declined", now_iso())
                self._system_note(e.from_, f"{e.kind} {msg} declined by the person", wake="person", ends=e)
                await self._push_changes()
                return {
                    "id": PERSON,
                    "deleted": msg,
                    "declined": True,
                    "unread": sum(1 for x in self.person_inbox if not x.read_at),
                }
            kept = [e for e in self.person_inbox if e.id != msg]
            self.person_inbox = kept
            self.person_store.save(kept)
            # the closed branch says how it had closed: a Delete drawn while open meets a withdrawn
            # entry and removes it, and the page says so (§4.10 *Withdrawing a question*)
            return {
                "id": PERSON,
                "deleted": msg,
                "declined": False,
                "closed_reason": held[0].closed_reason,
                "unread": sum(1 for e in kept if not e.read_at),
            }
        s = self._find(self._addr(id))
        kept = [e for e in s.inbox if e.id != msg]
        if len(kept) == len(s.inbox):
            raise RpcError(f"{s.id}'s inbox holds no entry {msg}")
        # **A debt is not deleted away** (design §4.8a *An alarm's answers*, §4.10 *Outcomes*;
        # review of PR #318). A handed entry is the first debt-bearing mail that lives in an
        # ordinary session's **inbox** rather than in the asker's outbox, so it is the first that
        # this delete could reach — and it computes `owes` from the entry, so deleting the object
        # would discharge the debt with no outcome, no trail and nobody told. Dismiss it from the
        # person's Inbox instead, which ends it *and* tells the session, or let it report one. (A
        # question passed up owes on its asker's outbox, never on a copy here: `owes_for`.)
        if owing := [e for e in s.inbox if e.id == msg and e.owes_for(session_inbox=True)]:
            raise RpcError(
                f"{msg} is work the person handed {s.id} and it still owes an outcome: deleting it would "
                "settle nothing and tell nobody. Let it report one — ao msg person --outcome "
                f'done|blocked|dropped "<line>" --for {msg} — or Dismiss the row, which ends the debt '
                "and says so (design §4.8a, §4.10 *Outcomes*)",
                owes=owing[0].id,
            )
        s.inbox = kept
        _prune_tallies(s)  # a delete is the other way an entry leaves (review of PR #214)
        self._save(s)
        await self._push_changes()
        return {"id": self._address(s), "deleted": msg, "unread": s.unread()}
