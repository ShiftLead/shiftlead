"""The rows a page draws, kept once by the UI process (design §4.4 *The rows a page draws*, §4.5 *Responsiveness*
rule 1; TD-3192, TD-3217).

What the Inbox, the Queue, a card's page, `/api/person/inbox` and a ledger row's fold draw from the ledger, the
boards, the person inbox and the home's `queue` reading — every open board row with its standing and doer, the
`queue` reading itself, and **a person's view** of them by name (the ledger's rows that wait on them, `ledger`, and
the cards' mail, `sections` and `later`) — is derived here, on a worker thread, and never by a request: a request
takes the reading from memory: a copy of its own (`get`), or, for the Queue and a card's page, the **kept pair**
shared and never written (`pair`; §4.5 *The Queue's own time*, TD-4704). The `RowsKeeper` builds it at the UI's
start and keeps it as long as the UI process runs, not as long as a page's stream is open, so the first page after
an idle hour finds it.

**When it builds.** An input that carries a revision — an `inbox` event, a `gone`, a press this process answered, a
settings write (`stir`) — asks for a build at once; a session's delta that moves what a row reads (`SHAPE_KEYS`,
`LIGHT_KEYS`) is gathered for `GATHER` seconds, as a recount is; the minute builds for what falls due. A `repos` or
`queue` event asks one only where the kept reading does not **meet** the counts it names (`meets`; TD-3581): it is kept
with when it was heard until a build put in place meets it, and asks for no second build after the one that begins after
it. Those events' ask is apart from every other (`_event_due` beside `_due`), so a build put in place takes back theirs
alone; one still unmet after `EVENT_KEEP` is dropped. An event that names no counts asks as the others do.
One build runs at a time and at most one waits, whatever the burst. A build that fails — the host agent down, or a
surprise inside the build — keeps the rows last built, is logged (its first failure, and each new reason, with the
traceback; its recovery), and is tried again after `RETRY`. While builds fail with none ever kept (`failing`), a read
answers `None` at once and the request derives, as a process with no keeper does, so the page says what the
derivation meets rather than *still loading* for good.

**What it was made from.** A build answers, beside its rows, `counts` — each repo reading's `n`, the person inbox's
`rev` and the rank's serial it was made from (`readcount`), each the lower of the `repos` reading's and the `queue`
reading's where the queue names it, and the `queue` reading's `q` — and `whole`, whether its `queue` reading was
derived from the repo readings it read (or names no counts, as one held after a restart does).

**What a request waits for.** A request before the first build waits for it, `WAIT` seconds at most, and is
answered `None` past it: the page is drawn as still loading, never a list's empty state, and re-reads on `rows`
(`ao card`'s road and the counts, which have no such note, derive). `WAIT` bounds a request, not a read: one that
reads the kept rows more than once passes each read what its first wait left (`get`'s `wait`). A
request that names counts — a press's, which the home answered and this process handed the page (`COOKIE`), or a
`queue` reading's the page read — waits, `WAIT` at most, for rows made from readings at or past them, so a re-read
after a press never draws its row back (§4.5 *Responsiveness* rule 1). The Queue and a card's page read no `queue`
reading where the kept pair stands, and behind a press made here ask the RPC instead (§4.5 *The Queue's own time*).
A press answered *running* is no different: its operation's end (an `op` event, TD-3193) carries the counts its
write moved, which the page writes as its `rows_at` (`AO.opEnded`, TD-3255), so only its own re-read waits on them;
the keeper takes the end as an input moved and builds at once. While the last build to end failed, no read waits:
the host agent cannot be read, and the rows last built, or none, are the answer.

**`rev`** moves when a whole build's rows differ from the last kept, when its `queue` reading has another `q` or rank
serial than the last kept one's, or when a `queue` event naming no `q` came since the last build; a build that is not
whole keeps its rows but leaves the move to the next whole one, so a page that re-reads on `rows` never draws the repo
readings past the cards under them. Every page's stream is sent `{event: "rows", rev}` when it moves, as `counts` is,
and a page re-reads on it.

**The Queue's view of the reading** (§4.5 *The Queue's own time* item 4; TD-4824): `of_reading(queue, last=step)` is
made of the build's `queue` reading and the last build's half (`last`, whose unchanged lines it keeps) in its end, on
the end's thread, and kept in the pair (`Pair.step`), so a load of the kept pair does not make it, nor does the find's
index, which is handed it. It is shared and never written. One that raises is logged and the pair has none.

**The find's index** (§4.4 *The find's index is made after the rows are kept*; TD-4157) is no part of a build. The
keeper keeps the build's `queue` reading beside the kept one, and `index(queue, got, step)` makes from them and that
half, on a worker thread, what the Queue's find matches against: at an ask (`found`) where the kept reading has none,
and, for `IN_USE`
after the last ask, after each reading is put in place and its `rows` event sent. A reading put in place drops the old
index. One is made at a time, by a task apart from the builder's (`_maker`): asks that need the same one wait for it
together, of the readings put in place meanwhile only the newest is made next, and an ask whose reading was replaced
while its index was made is answered from it. A making that raises is logged and answers None: the ask derives.

**The Inbox's boxes** (§4.5 *The Inbox's own time*; TD-4820) are no part of a build either, nor of the reading, its
pickle or its comparisons: the keeper keeps **one set** as `boxes_of(got, origin)` draws it from a reading for one
address, with what it was drawn from (`Drawn`). One test (`_stands`) says whether a set, kept or being made, stands for
a reading: the reading's `inbox_rev`, the count of changes to the person's settings, the address, and the reading put
in place less than `STANDS` after the set's; nothing marks a set, and nothing asks what a build moved. A set is made
after a reading is put in place, while a page's stream is open and an address has been asked for, and at an ask
(`boxes`) where none stands; one at a time, by a task apart from the builder's (`_boxer`), of the newest reading asked
for. The count is the keeper's own (`settings_changed`, which `uiconf.listen` is given).

**The Inbox's part** (TD-3262). A person's view also carries the Inbox's own rows — the person inbox as drawn, the
state rows, the sections, the horizon, *Later*'s ledger rows and the rail's rows — which the Inbox page, its poll, its
counts and the message page read from memory. A build's two comparisons (`parts`) move **`rev`** on everything else
with the **card part** (the sections' rows a Queue card draws, *Later*'s rows, `director_open`), and **`inbox_rev`** on
the Inbox part, both without `CLOCK_KEYS`; the `rows` event carries both. A record's delta asks a build when it moves
`SHAPE_KEYS`, `LIGHT_KEYS` or `ROW_KEYS`, at once where it moves a prompt or an alarm (`URGENT_KEYS`). Every write
this process answers but `NO_WAIT`'s takes a **press serial** (`press`), and only a read that sends it back waits, for
a build begun after it; the rows a press took away are **held** (`hold`, `held`) out of every read until such a build
keeps a reading, and a hold that ends over a row still standing moves the revision it is in. A lost subscription, or a
build the host agent did not answer (`agent_gone`), marks the kept reading **down** until a build keeps one.

**Its end** (§4.4 *What a build costs, and what is not kept*; TD-3411) — the two comparisons, their compare with the
last, each repo's part compared with its last where the two stand, no copy made (TD-4842), and the pickle — runs on
one worker thread (`_end`) and in pieces, since one C call holds the interpreter whatever
thread makes it: `same` walks in Python `LEVELS` down, and `pickled` gives the interpreter up at each frame. The
reading is then put in place in one step on the loop (`_put`), with no await in it, and the one it replaces is freed
on a thread after it, in pieces too (`let_go`).

**The answers kept beside it** (§4.5 *The Queue's own time* item 6; TD-4893). So that a load of the Queue or a card's
page asks the home nothing while the pair stands, a build also hands over its `list` and its `host`, `usage`, `gate`,
`whoami` and `intake` answers (`answers`), outside the reading, its revisions and every comparison, shared and never
written. The records are live: each one pushed since the build began is laid over its `list`, and each gone since is
taken out. `intake` is left out while an `intake` event heard is newer than the kept answer's build; that event asks no
build. A reading put in place over `PAIR_STANDS` ago does not stand.

**Its time** is kept as a page's steps are (`timing.RECENT["rows"]`, the last `timing.KEPT` builds), answered by each
page as `X-Rows-Build` and, less its wait for the host agent's answers, `X-Rows-Work`, and appended to the home's rows
file (`keep`, `timing.keep_build`) as a `rows` line: `build_ms`, `read_ms`, `reads` (each host agent call's
own wait), `work_ms`, the end's `keep_ms`, `moved`, how many repos' readings had another `n` than at the last build
kept, and, where the build met an event kept for it, `told_ms`, the longest wait of those. The smoke's note tells the
week's median `told_ms` against two seconds (§4.4 *What a build costs*) — a file of its own, never TD-3191's press
file, whose presses a build a minute would push out of the week."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import operator
import pickle
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, NamedTuple

from sessionorc import readcount
from sessionorc.client import AgentUnavailable, LocalClient

from . import timing
from .org import LIGHT_KEYS, SHAPE_KEYS

KEEP = True  # off, the keeper builds nothing and every read derives, as before it (the suite's default, TD-3192)
GATHER = 5.0  # seconds a session's delta waits for others: a burst of deltas is one build
TICK = 60.0  # the minute's build, for what falls due
RETRY = 5.0  # a failed build, or a lost subscription, is tried again after this
IN_USE = 120.0  # seconds after the last ask in which each reading kept has its find index made (§4.4, TD-4157)
STANDS = 60.0  # the Inbox's kept boxes stand for a reading put in place less than this after theirs (TD-4820)
PAIR_STANDS = 120.0  # a reading put in place longer ago than this does not stand: a home that hangs ends no build
EVENT_KEEP = 60.0  # an event still unmet this long after it was heard is dropped, untimed (TD-3581)
CLEAR_AFTER = 0.1  # seconds `clear` gives a push that moved two readers of it to ask this one's build
WAIT = 2.0  # the most a request waits for a first build, or for rows at or past the counts it names
SEND_WAIT = 2.0  # one page's socket that takes longer than this to take a push is skipped, not waited on
LEVELS = 5  # how deep `same` walks in Python; what lies below is compared by one `==` each (TD-3411)
SMALL = 3  # from this many levels left, a repo's part is small enough for one `==` before any walk (TD-4842)
COOKIE = "rows_at"  # the counts a press was answered with, handed to the page for its re-reads (TD-3217)
COOKIE_AGE = 10  # seconds the page sends them: past the wait's bound, short of a later press's
# the record's own fields `view()` and `state_rows` read beyond `SHAPE_KEYS` and `LIGHT_KEYS` (§4.5 *The Inbox's own
# time*, *How fresh*; TD-3262): a delta that moves one asks a build. Never a name `view()` gives what it derives
# (`alarms`, `flag`, `where`, `ready`): the keeper reads the host agent's records, where
# those are `identity_alarms` and `git`. A test reads which fields the two read, changes each
# over records in each state and finds every change that moves a state row moving `_shape`
ROW_KEYS = (
    "pending",
    "pendings",
    "identity_alarms",  # the alarm row
    "git",  # the unpushed row's flag and where, and Ready to close
    "dir",
    "repo",
    "review",
    "restart_wanted",
    "restart_ceiling",
    "doing",
    "title",
    "suspended",
    "since",
    "turn_at",
    "permission_channel",
    "killed_row",
    "adapter_id",
    "agent",
    "adapter_missing",  # its tool's adapter is not on its host (§4.3, TD-3443)
    "by_person",
    "role",
    "host",
    "host_note",  # a stalled row's words
    "confidence",  # a scraped state's pill
    "supervised",
    "superseded_by",
    "seat",
    "seat_unable",
    "seat_routed_to",
    "capabilities",  # who manages a team, which an idle member's open-work row reads
    "nudged_at",
    "mode_at",
    "mode_by",
    "mode_via",
    "limited_reset",  # a limited row's Wait
    # the pill and its hover: how it ended, what runs on its own, its unread mail
    "ended",
    "exit_code",
    "shells",
    "shells_live",
    "subagents",
    "subagents_live",
    "unread",
)
# a permission has a deadline, and Allow answers the call drawn; an alarm is for a person at once
URGENT_KEYS = ("pending", "pendings", "identity_alarms")
# the words a clock moves, which the Inbox's revision and the card part's comparison leave out (§4.5 *Two revisions*):
# a row's age, its countdown, its unseen mark's age and a snooze's words, each rendered from the build's `now`; a test
# builds twice a minute apart and finds the Inbox part equal but for them
CLOCK_KEYS = frozenset(
    {
        "age",
        "left",
        "until_words",
        "at_words",  # an alarm's first and last time
        "last_words",
        "for_words",  # a trail row's *up for*
        # a row's other ages, each words from the build's `now`
        "unseen_age",
        "standing_age",
        "since_words",
        "replied_age",
        "taken_age",
        "outcome_age",
        "came_age",
        "rerun_age",
        "owed_age",
        "owed_replied_age",
        "asked_age",
    }
)

Build = Callable[[], Awaitable[dict[str, Any]]]
log = logging.getLogger("uvicorn.error")  # the logger uvicorn already shows on the console


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _shape(s: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(json.dumps(s.get(k), sort_keys=True, default=str) for k in SHAPE_KEYS + LIGHT_KEYS + ROW_KEYS)


def _urgent(s: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(json.dumps(s.get(k), sort_keys=True, default=str) for k in URGENT_KEYS)


def unclocked(x: Any) -> Any:
    """`x` without `CLOCK_KEYS`, at every depth: what the Inbox's and the cards' comparisons read."""
    if isinstance(x, Mapping):
        return {k: unclocked(v) for k, v in x.items() if k not in CLOCK_KEYS}
    if isinstance(x, list | tuple):
        return [unclocked(v) for v in x]
    return x


def _kind(x: Any) -> type | None:
    """The container `x` is walked as: a dict, list or tuple, a subclass that compares as one among them; else None."""
    for k in (dict, list, tuple):
        if isinstance(x, k):
            return k if type(x).__eq__ is k.__eq__ else None
    return None


def same(a: Any, b: Any, levels: int = LEVELS) -> bool:
    """`a == b`, in pieces (TD-3411): dicts, lists and tuples are walked in Python `levels` down, so another thread may
    run between two of them, stopping at the first difference; `==` compares what lies below."""
    if a is b:
        return True
    kind, other = _kind(a), _kind(b)
    if levels <= 0 or (kind is None and other is None):
        return bool(operator.eq(a, b))
    if kind is not other:  # one is no container, or they are two kinds of one: only a comparison of its own says equal
        odd = b if other is None else a if kind is None else None
        return isinstance(odd, dict | list | tuple) and bool(operator.eq(a, b))
    if len(a) != len(b):
        return False
    if kind is dict:
        return all(k in b and same(v, b[k], levels - 1) for k, v in a.items())
    return all(same(x, y, levels - 1) for x, y in zip(a, b, strict=True))


def same_unclocked(a: Any, b: Any, levels: int = LEVELS) -> bool:
    """`unclocked(a) == unclocked(b)` read where the two stand, in pieces as `same` is, with no copy made of either
    (TD-4842). A value both hold is not walked at all."""
    if a is b or (levels <= SMALL and operator.eq(a, b)):  # equal with the clock's words is equal without them
        return True
    kind = _kind(a)
    if levels <= 0 or kind is None or kind is not _kind(b):  # a copy is made only of what differs, and is small
        return bool(operator.eq(unclocked(a), unclocked(b)))
    if kind is dict:
        keys = a.keys() - CLOCK_KEYS
        return keys == b.keys() - CLOCK_KEYS and all(same_unclocked(a[k], b[k], levels - 1) for k in keys)
    return len(a) == len(b) and all(same_unclocked(x, y, levels - 1) for x, y in zip(a, b, strict=True))


class _Frames:
    """What `pickled` writes to: each frame kept, and the interpreter given up after it."""

    def __init__(self) -> None:
        self.kept: list[bytes] = []

    def write(self, frame: Any) -> int:
        self.kept.append(bytes(frame))
        time.sleep(0)
        return len(frame)


def pickled(x: Any) -> bytes:
    """`pickle.dumps(x)`, written a frame of about 64 KB at a time with the interpreter given up at each (TD-3411): in
    one call it would hold every thread until the last byte. A value shared within `x` reads back shared."""
    out = _Frames()
    pickle.Pickler(out).dump(x)
    return b"".join(out.kept)


def let_go(held: list[Any], levels: int = LEVELS) -> None:
    """Drop the values in `held`, the last references to a reading put out of place, in pieces (TD-3411): freed in one
    go a reading is one call of some milliseconds. Each container of the first `levels` is dropped before what it
    holds, which is then freed one by one; none is written, since a repo's kept rows may share them."""
    order, at = held[:], 0
    held.clear()
    for _ in range(levels):
        stop = len(order)
        for i in range(at, stop):
            x = order[i]
            if isinstance(x, dict | list | tuple):
                order.extend(x.values() if isinstance(x, dict) else x)
        at = stop
    x = None
    order.reverse()
    while order:
        order.pop()


def repos_moved(n: Mapping[str, Any] | None, was: Mapping[str, Any] | None) -> int | None:
    """How many repos' readings had another `n` than at the last build kept (`was`): every one at the first, and always
    a reading with no `n`. None for a build that names no readings."""
    if n is None:
        return None
    return sum(1 for root, v in n.items() if v is None or was is None or was.get(root) != v)


class Ended(NamedTuple):
    """A build's end as its thread made it (`RowsKeeper._end`), for the step that puts the reading in place."""

    parts: tuple[Any, Any]
    by_repo: dict[str, Any]  # each repo's part of the rows, by name
    changed: set[str]  # …and those whose part differs from the last kept
    moved: bool  # what moves `rev` differs from the last kept
    inbox_moved: bool
    blob: bytes
    ms: float
    step: Any = None  # `of_reading`'s, of the build's `queue` reading


def agent_gone(e: BaseException) -> bool:
    """Whether a build failed because the host agent did not answer (§4.5 *The host agent down*): `agent_call`'s 503
    (its form of `AgentUnavailable`, which every RPC of a build makes through `Readings.call`), or an
    `AgentUnavailable` raised outside it. Every other status or exception is a build that failed otherwise."""
    return isinstance(e, AgentUnavailable) or getattr(e, "status_code", None) == 503


Hold = frozenset[tuple[str, ...]]


def made_from(repos: Any, inbox_rev: Any, queue_counts: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """A build's `counts` and `whole` (module docstring), from the `repos` reading it read (each view's `n`), the
    person inbox's `rev` and the `queue` reading's `counts`. A reading with no `n` (an older home) names none."""
    n = {str(root): v["n"] for root, v in (repos or {}).items() if isinstance(v, dict) and v.get("n") is not None}
    counts: dict[str, Any] = {"n": n, "rev": inbox_rev, "rank": None}
    if not queue_counts:
        return counts, True
    qn = queue_counts.get("n") or {}
    whole = readcount.at_or_past({"n": qn, "rev": queue_counts.get("rev")}, {"n": n, "rev": inbox_rev})
    counts["n"] = {r: min(v, qn[r]) if qn.get(r) is not None else v for r, v in n.items()}
    if queue_counts.get("rev") is not None and inbox_rev is not None:
        counts["rev"] = min(inbox_rev, queue_counts["rev"])
    counts["rank"] = queue_counts.get("rank")
    if queue_counts.get("q") is not None:
        counts["q"] = queue_counts["q"]
    return counts, whole


def meets(have: Mapping[str, Any] | None, named: Mapping[str, Any]) -> bool:
    """Whether readings counted `have` meet an event naming `named` (§4.4 *When an event is met*, TD-3581): `have`
    names every count the event names, each at or past the event's. A count or a root `have` does not name is **not
    met**: stricter than `readcount.at_or_past`, which a page's re-read uses, since it must not wait on one."""
    if not have:
        return False
    hn = have.get("n") or {}
    for root, v in (named.get("n") or {}).items():
        if hn.get(root) is None or hn[root] < v:
            return False
    return all(
        (at := have.get(k)) is not None and at >= v for k in ("rev", "rank", "q") if (v := named.get(k)) is not None
    )


def named_by(ev: Mapping[str, Any]) -> dict[str, Any] | None:
    """The counts a `repos` or `queue` event names, for `meets`; None for one that names none (a repo dropped, a held
    reading's `queue` event, an older home's, whose `queue` event names no `q`)."""
    if ev.get("event") == "repos":
        repo = ev.get("repo")
        n = repo.get("n") if isinstance(repo, Mapping) else None
        return None if n is None or ev.get("root") is None else {"n": {str(ev["root"]): n}}
    counts = ev.get("counts")
    if not isinstance(counts, Mapping) or counts.get("q") is None:
        return None
    return {k: counts[k] for k in ("n", "rev", "rank", "q") if counts.get(k) is not None}


class Pair(NamedTuple):
    """The **kept pair** as one step took it (§4.5 screen 12 *The Queue's own time* item 2, TD-4704): the build's
    `queue` reading and the kept reading made with it, both **shared and never to be written**, the rows presses hold
    out, the `rev` of these rows, and whether the pair stands."""

    queue: Any
    got: Mapping[str, Any]
    held: Hold
    rev: int
    stands: bool
    inbox_rev: int
    at: float  # when `got` was put in place (monotonic)
    step: Any = None  # what `of_reading` made of `queue` at its build, None where there is none


def laid(fleet: list[dict[str, Any]], pushed: Mapping[str, tuple[int, dict[str, Any] | None]]) -> list[dict[str, Any]]:
    """A build's `list` with each record `pushed` since laid over it, a new one last, and each one gone taken out: a new
    list of records shared with their holders."""
    rest = {sid: record for sid, (_seq, record) in pushed.items()}
    over = [rest.pop(str(s.get("id")), s) for s in fleet]
    return [s for s in [*over, *rest.values()] if s is not None]


class Stamp(NamedTuple):
    """A reading as the Inbox's boxes know it: its `inbox_rev` and when it was put in place (monotonic)."""

    inbox_rev: int
    at: float


class Drawn(NamedTuple):
    """What a set of boxes was drawn from: the reading's `Stamp`, the settings' count as the drawing began, and the
    address its links are drawn against."""

    inbox_rev: int
    settings: int
    origin: str
    at: float


class Boxing:
    """A set of boxes to be made, or being made, from `got`, the asks that wait for it sharing `made`, which is
    answered `(drawn, boxes)`, or None where the making raised."""

    def __init__(self, drawn: Drawn, got: Any, made: asyncio.Future[Any]) -> None:
        self.drawn, self.got, self.made = drawn, got, made


class Making:
    """A find index to be made, or being made: of the reading `serial` names, the asks that wait sharing `made`."""

    def __init__(self, serial: int, queue: Any, got: Any, step: Any, made: asyncio.Future[Any]) -> None:
        self.serial, self.queue, self.got, self.step, self.made = serial, queue, got, step, made


class Heard(NamedTuple):
    """A `repos` or `queue` event the kept reading did not meet, kept until a build put in place does (TD-3581)."""

    seq: int  # its order among those heard: a build begun after it is the one it asked for
    at: float  # when it was heard (monotonic)
    named: dict[str, Any]


def said(raw: str | None) -> dict[str, Any] | None:
    """The counts a page's request names (`COOKIE`'s value), None for none or for one that does not read."""
    if not raw:
        return None
    try:
        got = json.loads(raw)
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def later(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The later of two counts, count by count: what a request waits for when it names two."""
    if not a or not b:
        return dict(a or b) if (a or b) else None
    n = dict(a.get("n") or {})
    for r, v in (b.get("n") or {}).items():
        n[r] = v if n.get(r) is None else max(n[r], v)
    out: dict[str, Any] = {"n": n}
    for k in ("rev", "rank"):
        xs = [x for x in (a.get(k), b.get(k)) if x is not None]
        out[k] = max(xs) if xs else None
    return out


class RowsKeeper:
    """The kept `rows` reading (module docstring). `build()` derives it — a dict of rows, with its `counts`, `whole`,
    `read_ms`, `repos_n` (each repo reading's `n`) and `queue` (its `queue` reading, None without one) beside them,
    which the keeper takes off — on the host agent's readings; `index(queue, got)` makes the find's index of them;
    `boxes_of(got, origin)` draws the Inbox's boxes from them;
    `streams()` gives every page's open stream (the counts keeper's), which a moved `rev` is pushed to;
    `moved()` is told after each move (the counts recount from the kept rows); `keep(record)` is given each build's
    time, a `rows` line for the rows file."""

    def __init__(
        self,
        build: Build,
        client: Callable[[], LocalClient] = LocalClient,
        streams: Callable[[], Iterable[Any]] = tuple,
        moved: Callable[[], None] | None = None,
        omit: tuple[str, ...] = (),
        keep: Callable[[dict[str, Any]], None] | None = None,
        parts: Callable[[dict[str, Any]], tuple[Any, Any]] | None = None,
        present: Callable[[dict[str, Any], Hold], tuple[bool, bool]] | None = None,
        index: Callable[[Any, dict[str, Any], Any], Any] | None = None,
        of_reading: Callable[..., Any] | None = None,
        boxes_of: Callable[[dict[str, Any], str], Any] | None = None,
        repo_parts: Callable[[dict[str, Any], Any], dict[str, Any]] | None = None,
    ) -> None:
        self._build = build
        # what of the Queue's view the `queue` reading alone decides, made at each build's end (§4.5 *The Queue's own
        # time* item 4, TD-4824): shared by every load of the kept pair and never written
        self._of_reading = of_reading
        self._step: Any = None
        # a reading's two comparisons (§4.5 *Two revisions*, TD-3262): what moves `rev`, and the Inbox part, which
        # moves `inbox_rev`; without it the reading whole moves `rev` and there is no Inbox part
        self._parts = parts or (lambda got: (got, None))
        # whether a hold's rows stand in a kept reading: (in the Inbox part, in the card part)
        self._present = present or (lambda got, keys: (False, False))
        # each repo's part of a reading, by name, which its Repo page draws (§4.5 *The Repo page's own time*, TD-4775)
        self._repo_parts = repo_parts or (lambda got, queue: {})
        self._kept_by_repo: dict[str, Any] = {}
        # each repo's number, by name, a new one at each move of its part: a count of its own, since a hold that ends
        # in the Inbox part alone moves a page's rows and not `rev`
        self.repo_revs: dict[str, int] = {}
        self._repo_serial = 0
        self._unsaid_repos: set[str] = set()  # repos moved by builds that were not whole, not yet said
        self._unsaid_all = False  # …and whether one of those could not say whose rows moved
        self._omit = omit  # a `repos` event is only an ask here: sent without what no page draws
        self._client = client
        self._streams = streams
        self._moved = moved
        self._keep = keep
        self._blob: bytes | None = None  # the kept reading, pickled: every `get` is its own copy
        # the find's index (§4.5 screen 12 *The read*, TD-3942, TD-4157): the build's `queue` reading, outside the
        # reading and its pickle, what makes the index of them, and the index of the kept reading once made — shared by
        # every ask and never written, `(serial, index)`, the serial `builds`' as the reading was put in place
        self._queue: Any = None
        self._make_index = index
        self._index: tuple[int, Any] | None = None
        self._asked_at: float | None = None  # when the find was last asked (monotonic)
        self._making: Making | None = None  # the one being made
        self._next_making: Making | None = None  # …and the newest one asked for meanwhile
        self._maker_task: asyncio.Task[None] | None = None
        # the Inbox's boxes (TD-4820): what draws them, the set kept, the one being made and the newest asked for
        # meanwhile, the address last asked for and the count of changes to the person's settings
        self._boxes_of = boxes_of
        self._boxes: tuple[Drawn, Any] | None = None
        self._boxing: Boxing | None = None
        self._next_boxing: Boxing | None = None
        self._boxer_task: asyncio.Task[None] | None = None
        self._origin: str | None = None
        self.settings = 0
        self._put_at = 0.0  # when the kept reading was put in place (monotonic)
        # the kept build's `list` and its answers beside it (`answers`), with what has moved since (module docstring)
        self._fleet: list[dict[str, Any]] | None = None
        self._answers: dict[str, Any] = {}
        self._pushed: dict[str, tuple[int, dict[str, Any] | None]] = {}  # by id: when heard, the record or None, gone
        self._intake_at = 0  # when the last `intake` event was heard, on `_seq`'s count
        self._began = 0  # `_seq` as the kept reading's build began
        # `_seq` as the subscription now held was answered, None from its loss to the next: the pair stands on a build
        # begun since (0 before any loss or answer, so a keeper's first build stands)
        self._heard_from: int | None = 0
        # the build's records as a mail read draws with them (TD-3962): outside the reading, so none moves `rev`
        self._records: list[dict[str, Any]] | None = None
        self._kept: dict[str, Any] | None = None  # …and as built, compared with the next build's
        self.counts: dict[str, Any] | None = None  # what the kept reading was made from (`made_from`)
        self.rev = 0
        self.inbox_rev = 0  # the Inbox part's own revision (TD-3262)
        self._kept_parts: tuple[Any, Any] | None = None  # the kept reading's two comparisons
        self.presses = 0  # the press serials given (`press`)
        self._kept_press = 0  # …as many as had been when the kept reading's build began
        self._holds: list[tuple[int, Hold]] = []  # (serial, the rows its press took away), until a build past it
        self.down: str | None = None  # when the host agent was last found not answering, None while it answers
        self.builds = 0  # builds that kept a reading
        self.took_ms: float | None = None  # the last build's time
        self.work_ms: float | None = None  # …less its wait for the host agent's answers (TD-3411)
        self._kept_n: Mapping[str, Any] | None = None  # each repo reading's `n` at the last build kept
        self._queue_moved = False  # a `queue` event since the last build: the next whole one moves `rev`
        self._unsaid = False  # a build that was not whole changed the rows: the next whole one moves `rev`
        self._due: float | None = None  # when the next build is due (monotonic), None for none asked
        self._event_due: float | None = None  # …and the one the events ask for, kept apart (TD-3581)
        self._events: list[Heard] = []  # those no build put in place has met yet
        self._seq = 0  # orders what is heard against a build's start
        self._failed = False  # whether the last build to end failed
        self.error: str | None = None  # why the last build to end failed, None once one has kept a reading
        self._ends = 0  # builds ended, kept or failed
        self._building = False  # a build is under way, up to its reading put in place
        self._wake = asyncio.Event()
        self._built = asyncio.Event()  # set, and replaced, at each build's end
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- the reads a request makes ----

    def start(self) -> None:
        """Run the keeper from here on: its first build at once. Idempotent; started at the UI's first request."""
        if not KEEP:
            return
        loop = asyncio.get_running_loop()
        if self._loop is not loop:  # a loop of its own (a test's client per request): the events are that loop's
            self._loop, self._task, self._wake, self._built = loop, None, asyncio.Event(), asyncio.Event()
            self._maker_task, self._making, self._next_making = None, None, None
            self._boxer_task, self._boxing, self._next_boxing = None, None, None
        if self._task is None or self._task.done():
            self._ask(urgent=True)
            # a context of its own: never the request's that started it, whose memo and figures end with it
            self._task = loop.create_task(self._run(), context=contextvars.Context())

    async def stop(self) -> None:
        task, self._task = self._task, None
        maker, self._maker_task = self._maker_task, None
        boxer, self._boxer_task = self._boxer_task, None
        for t in (task, maker, boxer):
            if t is not None:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
        for m in (self._making, self._next_making, self._boxing, self._next_boxing):
            if m is not None:
                m.made.cancel()
        self._making = self._next_making = None
        self._boxing = self._next_boxing = None

    @property
    def failing(self) -> bool:
        """Whether builds fail with no reading ever kept: a read then derives, never waits on *still loading*."""
        return self._failed and self._blob is None

    def ready(self, at: Mapping[str, Any] | None = None, press: int = 0) -> bool:
        """Whether a reading is kept, made from readings at or past `at`, by a build begun after press `press`."""
        return self._blob is not None and self._kept_press >= press and readcount.at_or_past(self.counts, at)

    def after(self, press: int) -> bool:
        """Whether the kept reading was built after press `press` (`X-Rows-After`, TD-3262)."""
        return self._blob is not None and self._kept_press >= press

    async def get(
        self, at: Mapping[str, Any] | None = None, wait: float | None = None, press: int = 0
    ) -> dict[str, Any] | None:
        """The kept reading, a copy of its own; None before a first build that has not come within `wait`. A read
        that names counts (`at`) waits — `wait` at most — for rows made from readings at or past them, and asks for
        a build; one that sends a press serial (`press`, the pressing page's own re-read) waits so for a build begun
        after that press, and no read waits on a serial it does not send. While the last build to end failed, a read
        waits for none, or for the one build it asks where it names counts or a press, and no longer."""
        if not KEEP:
            return None
        await self._wait(at, wait, press)
        return pickle.loads(self._blob) if self._blob is not None else None

    async def pair(self, at: Mapping[str, Any] | None = None, wait: float | None = None, press: int = 0) -> Pair | None:
        """The kept pair, not copied; None where no rows are kept. A read that names counts (`at`) or a press serial
        waits for them first, as `get` does; any other waits for nothing. The pair **stands** while the last build to
        end kept a reading, the keeper is not down, the pair's build began after the last press serial given, sent by
        this read or not, its counts are at or past `at`, it was put in place within `PAIR_STANDS`, and its build began
        after the subscription now held was answered: none stands between a loss and the next."""
        if not KEEP:
            return None
        self.start()
        if at or press:
            await self._wait(at, wait, press)
        if self._kept is None:
            return None
        stands = (
            not self._failed
            and self.down is None
            and self._heard_from is not None
            and self._began >= self._heard_from
            and self._kept_press >= self.presses
            and readcount.at_or_past(self.counts, at)
            and time.monotonic() - self._put_at <= PAIR_STANDS
        )
        return Pair(self._queue, self._kept, self.held(), self.rev, stands, self.inbox_rev, self._put_at, self._step)

    def answers(self) -> dict[str, Any]:
        """The home's answers a page of a standing pair takes from here, by method (§4.5 *The Queue's own time* item 6,
        TD-4893): each one the kept build got, and `list`, live. **Shared and never to be written.** One that is not
        here is the page's to ask. Read with `pair`, with no await between."""
        got = {k: v for k, v in self._answers.items() if k != "intake" or self._intake_at <= self._began}
        if self._fleet is not None:
            got["list"] = laid(self._fleet, self._pushed)
        return got

    def kept_now(self) -> tuple[dict[str, Any], Hold] | None:
        """The kept reading and the rows presses hold out of it, read in one step with no await: shared with every
        reader and never written. None before a first build."""
        return None if self._kept is None else (self._kept, self.held())

    async def found(
        self, at: Mapping[str, Any] | None = None, wait: float | None = None, press: int = 0
    ) -> tuple[Any, bool]:
        """The find's index of the kept reading, waited for as `get` waits, and whether any reading is kept: no copy
        is made. The ask marks the find in use for `IN_USE` and makes the index where the reading has none; None where
        it has no `queue` reading or the making failed. The making, or the wait for it, is the step `index`."""
        if not KEEP:
            return None, False
        self._asked_at = time.monotonic()
        with timing.step("rows"):
            await self._wait(at, wait, press)
        if self._blob is None:
            return None, False
        if self._index is not None and self._index[0] == self.builds:
            return self._index[1], True
        if (made := self._want()) is None:
            return None, True
        with timing.step("index"):  # shielded: an ask that goes away takes the others' index with it no further
            return await asyncio.shield(made), True

    def _want(self) -> asyncio.Future[Any] | None:
        """The future of the kept reading's index: the one being made or waiting to be, else a new one in the waiting
        place, taking over the waiters of an older one not yet begun. None where there is nothing to make."""
        if self._queue is None or self._make_index is None or self._kept is None:
            return None
        for m in (self._making, self._next_making):
            if m is not None and m.serial == self.builds:
                return m.made
        older = self._next_making
        made = older.made if older is not None else asyncio.get_running_loop().create_future()
        self._next_making = Making(self.builds, self._queue, self._kept, self._step, made)
        if self._maker_task is None or self._maker_task.done():
            # a context of its own: never the asking request's, whose memo and figures end with it
            self._maker_task = asyncio.get_running_loop().create_task(self._maker(), context=contextvars.Context())
        return made

    async def _maker(self) -> None:
        """Make the indexes asked for, one at a time, apart from the builder: a build never waits for one."""
        while (m := self._next_making) is not None:
            self._making, self._next_making = m, None
            index = None
            try:
                index = await asyncio.to_thread(self._make_index, m.queue, m.got, m.step)  # type: ignore[arg-type]
            except Exception:  # an ask then derives, and says what it meets
                log.warning("rows: the find's index could not be made", exc_info=True)
            held = [m.queue, m.got, m.step]
            m.queue = m.got = m.step = None
            if m.serial == self.builds:  # a failed one too: not tried again for this reading
                self._index = (m.serial, index)
            m.made.set_result(index)
            self._making = None
            if m.serial != self.builds:  # a reading put out of place while its index was made: freed in pieces
                await asyncio.to_thread(let_go, held)

    # ---- the Inbox's boxes (TD-4820) ----

    async def boxes(self, of: Stamp | None, origin: str, *, own: bool) -> Any:
        """The Inbox's boxes for the reading `of`, drawn against `origin`: the kept set where it stands, else one
        being made that would, else one made and kept. None where the caller draws its own: `own` (it sends a long
        list whole, a row is held out, or the reading is marked down), another address than the last ask's (which the
        next making is then for), no reading, a reading no longer the newest that no set stands for, and a making that
        raised or no longer stands."""
        if self._boxes_of is None:
            return None
        other, self._origin = self._origin not in (None, origin), origin
        if other or own or of is None:
            return None
        if self._boxes is not None and self._stands(self._boxes[0], of, origin):
            return self._boxes[1]
        waited = (self._boxing, self._next_boxing)
        made = next((m.made for m in waited if m is not None and self._stands(m.drawn, of, origin)), None)
        if made is None:
            if of.at != self._put_at:
                return None
            made = self._want_boxes(origin)
        got = await asyncio.shield(made)  # an ask that goes away takes the others' set with it no further
        return got[1] if got is not None and self._stands(got[0], of, origin) else None

    def _stands(self, drawn: Drawn, of: Stamp, origin: str) -> bool:
        """Whether boxes `drawn` so, made or being made, stand for the reading `of` asked for at `origin` now."""
        return (drawn.inbox_rev, drawn.settings, drawn.origin) == (of.inbox_rev, self.settings, origin) and (
            of.at - drawn.at < STANDS
        )

    def _want_boxes(self, origin: str) -> asyncio.Future[Any]:
        """Ask for the kept reading's boxes: in the waiting place, taking over the waiters of an older ask not yet
        begun."""
        older = self._next_boxing
        made = older.made if older is not None else asyncio.get_running_loop().create_future()
        self._next_boxing = Boxing(Drawn(self.inbox_rev, self.settings, origin, self._put_at), self._kept, made)
        if self._boxer_task is None or self._boxer_task.done():
            # a context of its own: never the asking request's, whose memo and figures end with it
            self._boxer_task = asyncio.get_running_loop().create_task(self._boxer(), context=contextvars.Context())
        return made

    def _boxes_after_put(self) -> None:
        """A reading was put in place: with a page's stream open and an address asked for, make its boxes where
        neither the kept set nor the one being made stands for it. Where one does, a set still waiting its turn for
        another address is dropped: made after it, it would take its place."""
        if self._boxes_of is None or (origin := self._origin) is None or not list(self._streams()):
            return
        of = Stamp(self.inbox_rev, self._put_at)
        drawn = (self._boxes[0] if self._boxes else None, self._boxing.drawn if self._boxing else None)
        if not any(d is not None and self._stands(d, of, origin) for d in drawn):
            self._want_boxes(origin)
        elif (m := self._next_boxing) is not None and m.drawn.origin != origin:
            self._next_boxing = None
            m.made.set_result(None)  # whoever waits on it draws its own

    async def _boxer(self) -> None:
        """Make the sets of boxes asked for, one at a time, apart from the builder: a build never waits for one."""
        while (m := self._next_boxing) is not None:
            m.drawn = m.drawn._replace(settings=self.settings)  # taken on the loop, before the thread starts
            self._boxing, self._next_boxing = m, None
            got = None
            try:
                got = (m.drawn, await asyncio.to_thread(self._boxes_of, m.got, m.drawn.origin))  # type: ignore[arg-type]
                self._boxes = got  # kept with what it was drawn from, whatever has moved since: `_stands` turns it away
            except Exception:  # an ask then draws its own, and says what it meets
                log.warning("rows: the Inbox's boxes could not be drawn", exc_info=True)
            held = [m.got]
            m.got = None
            m.made.set_result(got)
            self._boxing = None
            if held[0] is not self._kept:  # a reading put out of place while its boxes were drawn: freed in pieces
                await asyncio.to_thread(let_go, held)

    @property
    def in_use(self) -> bool:
        return self._asked_at is not None and time.monotonic() - self._asked_at < IN_USE

    async def _wait(self, at: Mapping[str, Any] | None, wait: float | None, press: int) -> None:
        self.start()
        deadline = time.monotonic() + (WAIT if wait is None else wait)
        asked, ends = False, self._ends
        while not self.ready(at, press):
            if self._failed and ((at is None and not press) or self._ends > ends):  # the host agent cannot be read
                break
            if not asked and (self._blob is not None or self._failed):  # behind what it names: a build of its own
                self._ask(urgent=True)
                asked, ends = True, self._ends
            left = deadline - time.monotonic()
            if left <= 0:
                break
            built = self._built
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(built.wait(), left)

    def settings_changed(self) -> None:
        """The person's settings, which say what a row draws, changed (`uiconf.listen`): kept boxes drawn before
        stand no longer, and a build at once."""
        self.settings += 1
        self.stir()

    def stir(self) -> None:
        """An input moved that the keeper may not hear pushed — a press this process answered, the person's
        settings written through it: a build at once."""
        self._ask(urgent=True)

    def press(self) -> int:
        """A write this process answered (TD-3262): its serial, one more than the last, kept with the build that
        begins after it. Only the pressing page's re-read, which sends it back, waits on it (`get`'s `press`)."""
        self.presses += 1
        self._ask(urgent=True)
        return self.presses

    def hold(self, keys: Iterable[tuple[str, ...]], serial: int) -> None:
        """Hold the rows press `serial` took away out of every read (`held`) until a build begun after it keeps a
        reading (§4.5 *What a press took away is held out*), and ask the counts' recount."""
        keys = frozenset(keys)
        if not keys or serial <= self._kept_press:
            return
        self._holds.append((serial, keys))
        if self._moved is not None:
            self._moved()

    def peek(self) -> dict[str, Any] | None:
        """The kept reading as built, shared and never to be written: what a press's hold is read against."""
        return self._kept

    def records(self) -> list[dict[str, Any]] | None:
        """The last build's records (`ui.app.mail_records`), shared and never to be written; None before one."""
        return self._records

    def held(self) -> Hold:
        """Every row a press holds out now."""
        return frozenset(k for serial, keys in self._holds if serial > self._kept_press for k in keys)

    def lost(self) -> None:
        """The subscription to the host agent's events was lost: the kept reading is marked down at once, and the
        events kept are dropped (a subscription made again builds at once), and no reading stands as a pair until a
        build begun after that one is answered, whatever a build under way keeps meanwhile."""
        self._events, self._event_due = [], None
        self._heard_from = None
        self._mark_down()

    def _answered(self) -> None:
        """The home has answered the subscribe: what it pushes from now on is missed by no build begun after, so the
        pair stands on such a build alone, asked at once."""
        self._seq += 1
        self._heard_from = self._seq
        self._ask(urgent=True)

    def _mark_down(self) -> None:
        was, self.down = self.down, _now()
        if was is None and self._moved is not None:
            self._moved()  # the counts are the down shape now

    # ---- the builds ----

    def _ask(self, urgent: bool) -> None:
        now = time.monotonic()
        at = now if urgent else now + GATHER
        self._due = at if self._due is None else min(self._due, at)
        self._wake.set()

    def _heard(self, ev: Mapping[str, Any]) -> None:
        """A `repos` or `queue` event (§4.4 *What an event asks*, TD-3581): one the kept reading meets asks nothing;
        any other asks a build at once and is kept until a build put in place meets it. One that names no counts
        asks as every other input does, and a `queue` event then moves `rev` at the next build."""
        named = named_by(ev)
        if named is None:
            if ev.get("event") == "queue":
                self._queue_moved = True
            self._ask(urgent=True)
            return
        if meets(self.counts, named):
            return
        now = time.monotonic()
        self._seq += 1
        self._events = [e for e in self._events if now - e.at < EVENT_KEEP] + [Heard(self._seq, now, named)]
        self._event_due = now
        self._wake.set()

    def _next_due(self) -> float | None:
        return min((t for t in (self._due, self._event_due) if t is not None), default=None)

    @property
    def busy(self) -> bool:
        """Whether a build is under way, or asked for now."""
        due = self._next_due()
        return self._building or (due is not None and due <= time.monotonic())

    async def clear(self, bound: float = WAIT) -> None:
        """Wait, `bound` seconds at most, until no build is under way or asked for now: what is drawn off the loop and
        may come a moment later (the Sessions page's headers) waits here, since two threads that compute share one
        interpreter and each takes as long as both (§4.4 *What a build costs*, TD-3463). The push that asks for such
        a drawing asks for a build too, heard on a connection of its own, so it is given `CLEAR_AFTER` to be heard."""
        if not KEEP or self._task is None or self._task.done():
            return
        deadline = time.monotonic() + bound
        await asyncio.sleep(min(CLEAR_AFTER, bound))
        while self.busy and (left := deadline - time.monotonic()) > 0:
            built = self._built
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(built.wait(), left)

    async def build_once(self) -> bool:
        """One build now; whether it kept a reading. A build that fails keeps the rows last built."""
        queue_moved, press, began = self._queue_moved, self.presses, self._seq
        self._queue_moved, self._building = False, True
        t0 = time.perf_counter()
        # in a context of its own: what the build sets for its reads (`_DERIVING`, its memo) never reaches this
        # task's, whose `moved` starts the counts' recount
        task = asyncio.get_running_loop().create_task(self._build(), context=contextvars.Context())
        try:
            got = await asyncio.shield(task)
            took = (time.perf_counter() - t0) * 1000
            said_beside = ("counts", "read_ms", "repos_n", "work", "queue", "records", "fleet", "answers")
            facts = {k: got.pop(k, None) for k in said_beside}
            whole = bool(got.pop("whole", True))
            # the end, in pieces on a thread of its own; then the one step, with no await in it (TD-3411)
            end = await asyncio.to_thread(self._end, got, self._kept_parts, facts["queue"])
            old = [self._kept, self._kept_parts, self._kept_by_repo, self._queue, self._step, self._index]  # freed
            old += [self._fleet, self._answers]
            numbers = dict(self.repo_revs)
            line, moved, inbox_moved, ended = self._put(got, end, facts, whole, took, press, queue_moved, began)
        except asyncio.CancelledError:
            task.cancel()
            self._building = False
            raise
        except Exception as e:  # noqa: BLE001 — the host agent down, or a surprise: the rows last built stand
            self._queue_moved = self._queue_moved or queue_moved
            why = f"{type(e).__name__}: {e}"
            if why != self.error:  # its first failure, or a new reason: logged once, not every RETRY
                log.warning("rows: the build failed (%s), the rows last built stand", why, exc_info=True)
            self.error = why
            if agent_gone(e):  # the host agent did not answer: the kept reading is down (TD-3262)
                self._mark_down()
            if self._keep is not None:  # the rows file says it failed and why, which the smoke's note reads
                with contextlib.suppress(Exception):
                    line = {"at": _now(), "control": "rows", "failed": True, "why": why}
                    await asyncio.to_thread(self._keep, line)
            self._ended(failed=True)
            return False
        if (moved or inbox_moved or ended) and self._moved is not None:
            self._moved()  # a hold that ended over nothing standing too: the counts recount without it
        self._boxes_after_put()  # before the push: the re-reads it brings wait for this making
        # a repo's number can move with neither revision: a build that was not whole keeps its repos for the next
        if moved or inbox_moved or self.repo_revs != numbers:
            await self._push({"event": "rows", "rev": self.rev, "inbox": self.inbox_rev, "repos": self.repo_revs})
        if self.in_use:  # after the `rows` event, so no page waits for it (TD-4157)
            self._want()
        await asyncio.to_thread(let_go, old)
        if self._keep is not None:  # the rows file, its `told_ms` judged by the smoke's note (§4.5, TD-3581)
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self._keep, line)
        return True

    def _end(self, got: dict[str, Any], was: tuple[Any, Any] | None, queue: Any) -> Ended:
        """A build's end, on a worker thread (module docstring): nothing here is the keeper's until `_put`."""
        t0 = time.perf_counter()
        rest, inbox = self._parts(got)
        moved = was is None or not same(rest, was[0])
        inbox_moved = was is None or not same(inbox, was[1])
        by_repo = self._repo_parts(got, queue)
        last = self._kept_by_repo  # replaced by `_put`, never changed in place
        changed = {n for n, part in by_repo.items() if n not in last or not same_unclocked(part, last[n])}
        blob = pickled(got)
        step = None
        if queue is not None and self._of_reading is not None:
            try:
                step = self._of_reading(queue, last=self._step)
            except Exception:  # a load then makes it itself, and says what it meets
                log.warning("rows: the Queue's view of the reading could not be made", exc_info=True)
        ms = (time.perf_counter() - t0) * 1000
        return Ended((rest, inbox), by_repo, changed, moved, inbox_moved, blob, ms, step)

    def _put(  # noqa: C901 — TD-3721
        self,
        got: dict[str, Any],
        end: Ended,
        facts: Mapping[str, Any],
        whole: bool,
        took: float,
        press: int,
        queue_moved: bool,
        began: int,
    ) -> tuple[dict[str, Any], bool, bool, list[Hold]]:
        """The reading put in place in one step on the loop: the rows, their pickle, counts and comparisons, the
        revisions and the holds it ends. `press` is the serial taken as the build began; the holds are read as they
        stand now, so a press made since keeps its own. Answers the build's `rows` line, whether `rev` and `inbox_rev`
        moved, and the holds ended. `began` is the events' count as the build began (`Heard.seq`)."""
        was, now_counts = self.counts, facts["counts"]
        # a `queue` reading of another `q` or rank serial than the kept one's, named against unnamed among them
        requeued = (
            was is not None
            and now_counts is not None
            and (was.get("q"), was.get("rank")) != (now_counts.get("q"), now_counts.get("rank"))
        )
        moved, inbox_moved = end.moved or queue_moved or requeued or self._unsaid, end.inbox_moved
        # the holds a build begun after their press ends; one whose rows still stand moves the revisions, since the
        # read's drop is outside the comparison that moves them (§4.5 *A hold that ends with its row still in it*)
        ended = [keys for serial, keys in self._holds if serial <= press]
        standing = False
        for keys in ended:
            in_inbox, in_card = self._present(got, keys)
            inbox_moved, moved = inbox_moved or in_inbox, moved or in_card
            standing = standing or in_inbox or in_card
        # where a build cannot say whose rows moved, or a page may have drawn ahead of them, every repo's number moves
        # (§4.5 *The kept rows are told by repo*, TD-4775): the first build, a `queue` event naming no `q`, a moved rank
        # serial and a hold that ends with its row standing
        every = (
            self._kept is None
            or queue_moved
            or standing
            or (was is not None and now_counts is not None and was.get("rank") != now_counts.get("rank"))
        )
        repo_moved = set(end.changed) | self._unsaid_repos
        every = every or self._unsaid_all
        # nothing above wrote: a surprise there leaves the rows last built, and what they were made from, as they were
        self._holds = [(serial, keys) for serial, keys in self._holds if serial > press]
        line: dict[str, Any] = {"at": _now(), "control": "rows", "build_ms": round(took, 1)}
        self.took_ms, self.work_ms = took, None
        if (read_ms := facts["read_ms"]) is not None:
            self.work_ms = took - read_ms
            line["read_ms"] = round(read_ms, 1)
            line["work_ms"] = round(line["build_ms"] - line["read_ms"], 1)
        if (work := facts["work"]) is not None:  # what the build ran itself, and where its time went (TD-3463)
            line["cpu_ms"], line["gc_ms"] = round(work["cpu_ms"], 1), round(work["gc_ms"], 1)
            line["parts"] = {k: round(v, 1) for k, v in work["parts"].items()}
            line["reads"] = {k: round(v, 1) for k, v in work["reads"].items()}
        line["keep_ms"] = round(end.ms, 1)
        if (n_moved := repos_moved(facts["repos_n"], self._kept_n)) is not None:
            line["moved"] = n_moved
        self._kept_n, self.builds = facts["repos_n"], self.builds + 1
        timing.RECENT.setdefault("rows", deque(maxlen=timing.KEPT)).append({"build": line["build_ms"]})
        self._kept, self._blob, self.counts = got, end.blob, facts["counts"]
        self._queue, self._step, self._index = facts.get("queue"), end.step, None
        self._records = facts.get("records")
        self._fleet, self._answers = facts.get("fleet"), facts.get("answers") or {}
        self._pushed = {sid: heard for sid, heard in self._pushed.items() if heard[0] > began}
        self._began = began
        self._put_at = time.monotonic()
        self._kept_parts, self._kept_press = end.parts, press
        self._kept_by_repo = end.by_repo
        # the events this reading meets are timed and dropped; one heard since the build began that it does not meet
        # has the next build run at once, and one it was begun after asks for no more (TD-3581)
        now = time.monotonic()
        fresh = [e for e in self._events if now - e.at < EVENT_KEEP]
        if met := [now - e.at for e in fresh if meets(self.counts, e.named)]:
            line["told_ms"] = round(max(met) * 1000, 1)
        self._events = [e for e in fresh if not meets(self.counts, e.named)]
        self._event_due = now if any(e.seq > began for e in self._events) else None
        if self._event_due is not None:
            self._wake.set()
        # a build that keeps a reading: the host agent answers; a page that drew the agent-down note re-reads, and the
        # counts recount out of the down shape, though the parts compared equal (review of #6262)
        inbox_moved = inbox_moved or self.down is not None
        self.down = None
        if self.error is not None:
            log.info("rows: a build kept a reading again, after %s", self.error)
            self.error = None
        if not whole:  # the repo readings past the cards under them: the next whole build says it
            self._unsaid_repos, self._unsaid_all = repo_moved, every
            if moved:
                self._unsaid, self._queue_moved = True, self._queue_moved or queue_moved
                moved = False
        else:
            if moved:
                self._unsaid = False
                self.rev += 1
            if every or repo_moved:
                self._repo_serial += 1
                for name in end.by_repo if every else repo_moved:
                    self.repo_revs[name] = self._repo_serial
            self._unsaid_repos, self._unsaid_all = set(), False
        # a repo that has gone leaves the map
        self.repo_revs = {n: v for n, v in self.repo_revs.items() if n in end.by_repo}
        if inbox_moved:
            self.inbox_rev += 1
        self._ended(failed=False)
        return line, moved, inbox_moved, ended

    def _ended(self, failed: bool) -> None:
        self._failed, self._ends, self._building = failed, self._ends + 1, False
        built, self._built = self._built, asyncio.Event()
        built.set()

    async def join(self, ws: Any) -> None:
        """A page's stream opened: it is told the `rev` held now, which its page compares with the one it drew."""
        if self._blob is not None:
            with contextlib.suppress(Exception):
                msg = {"event": "rows", "rev": self.rev, "inbox": self.inbox_rev, "repos": self.repo_revs}
                await asyncio.wait_for(ws.send_text(json.dumps(msg)), SEND_WAIT)

    async def _push(self, msg: dict[str, Any]) -> None:
        line = json.dumps(msg)

        async def one(ws: Any) -> None:
            with contextlib.suppress(Exception):  # a closing or stalled socket: its own handler cleans up
                await asyncio.wait_for(ws.send_text(line), SEND_WAIT)

        await asyncio.gather(*(one(ws) for ws in list(self._streams())))

    async def _builder(self) -> None:
        while True:
            await self._wake.wait()
            while (due := self._next_due()) is not None and (left := due - time.monotonic()) > 0:
                self._wake.clear()  # a nearer ask wakes the wait
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), left)
            self._wake.clear()
            if self._next_due() is None:
                continue
            self._due = self._event_due = None  # asks from here on are the one build that waits
            if not await self.build_once():
                self._due = time.monotonic() + RETRY if self._due is None else self._due
                self._wake.set()

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            self._ask(urgent=True)

    async def _run(self) -> None:
        workers = [asyncio.ensure_future(self._builder()), asyncio.ensure_future(self._ticker())]
        try:
            while True:
                try:
                    await self._follow()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 — the host agent went: its events are followed again after RETRY
                    pass
                self.lost()  # the subscription is gone: the kept reading is down until a build keeps one (TD-3262)
                await asyncio.sleep(RETRY)
        finally:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    async def _follow(self) -> None:
        known: dict[str, tuple[Any, ...]] = {}
        urgent: dict[str, tuple[Any, ...]] = {}
        self._events, self._event_due = [], None
        async with self._client() as c:
            with contextlib.suppress(Exception):
                fleet = await c.call("list")
                known = {str(s["id"]): _shape(s) for s in fleet}
                urgent = {str(s["id"]): _urgent(s) for s in fleet}
            self._ask(urgent=True)  # a (re)subscribed keeper builds at once: what moved meanwhile is unheard
            async for ev in c.subscribe(list(self._omit) or None, answered=self._answered):
                kind = ev.get("event")
                if kind == "session":
                    s = ev.get("session") or {}
                    sid, shape, now_urgent = str(s.get("id")), _shape(s), _urgent(s)
                    self._seq += 1
                    self._pushed[sid] = (self._seq, s)
                    if known.get(sid) != shape:
                        known[sid] = shape
                        # a prompt pushed or answered, an alarm raised: a build at once, with no gather (TD-3262) — on a
                        # record heard of before, or a new one that comes with one
                        was = urgent.get(sid)
                        moved = now_urgent != was if was is not None else any(s.get(k) for k in URGENT_KEYS)
                        self._ask(urgent=moved)
                    urgent[sid] = now_urgent
                elif kind == "op":
                    # a press's operation ended (TD-3193): a failed one's line is laid over its row, and the page
                    # that waits on it re-reads naming the counts its end carries (TD-3255), which this build meets
                    if (ev.get("op") or {}).get("state") != "running":
                        self._ask(urgent=True)
                elif kind in ("repos", "queue"):
                    self._heard(ev)
                elif kind == "intake":  # asks no build: a load asks `intake` until one begun after this is kept
                    self._seq += 1
                    self._intake_at = self._seq
                elif kind in ("inbox", "gone"):
                    if kind == "gone":
                        self._seq += 1
                        self._pushed[str(ev.get("id"))] = (self._seq, None)
                        known.pop(str(ev.get("id")), None)
                        urgent.pop(str(ev.get("id")), None)
                    self._ask(urgent=True)
