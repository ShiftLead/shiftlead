"""The stage record (design §4.9c *The stage record*, §4.4 *The stage record is a file on the repo's `shiftlead/state`
branch*, TD-2048): where each entry is in its flow, kept as one file per entry on one dedicated branch of the repo.

**The home is the branch's one writer.** Every write here is one commit pushed over the tip it read, never a pull
request and never through a checkout: the commit is built with git's plumbing on a private index, so no working tree
is touched. A push the forge refuses raises `StateRefused`, whose reason makes the team's flow *not usable*.

**The records are read once** (§4.9c, TD-2585): every `StageStore` of one origin shares one `_Shared` — the repo's
lock and the text of the files of the branch's tip kept by their blob ids, read with one `ls-tree` and one
`git cat-file --batch` for whatever it does not hold yet. `entries`, `jobs` and `entry` hand each caller a copy of
its own, parsed from that text (§4.4 *A stage record is copied by its text*, TD-4488); `seen` and `seen_jobs` hand a
caller that only reads the one record parsed from each text and kept as long as it, which nobody changes (§4.4 *A
stage pass uses again what has not moved*, TD-4630). The store starts empty with the host agent: a restarted or reset
home reads its records back from the branch.

**The held tip** (§4.9c, TD-2586) is the branch's commit as origin last gave it or as the home's own push made it;
origin is asked for it at a repo's pass's start (`ask`), where none is held, and where the one held was given over
`ASK_EVERY` seconds ago, and an answer a push overtook is not taken. **A write is made only over the tip its act read**:
`locked()` is a span of the repo's lock, whose first read pins the tip for every read and write of the span (an inner
span joins it and never asks); `write` commits on that tip and pushes once with a lease on it, and a lease refused
raises `StateMoved`, the act to be chosen again. `reading()` pins one tip for a caller's several reads without the lock.

**Where another home is listed** (§4.4c *Two writers on one branch*, TD-3957) a span asks origin at its start, and a
write its writer says may be made again (`again=True`: one on work this home already holds) is committed on the new
tip and pushed again where only the other homes' own files moved (`statebranch.may_remake`), `REMAKES` times at most.
The store learns this home's id from whoever holds it (`home`); until then it is as a home alone.

A **move to the person** is written in the design's order: the record's intent (`record_intent`), the one pull
request holding the entry's gate and its board item (`land_intent`, through `sessionorc.board.ask_on_entry`), then
the record's wait. A crash between leaves an intent with no wait, which `land_intent` lands again and which writes
nothing twice.

`ao stage end` (`shiftlead.stage_end`, TD-2050) is its first reader; the tick's six acts are later builds.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import board, entryid, gitinfo
from sessionorc import ledger as ledger_mod
from sessionorc.agent_ids import origin_key
from sessionorc.ledgerboard import parse_part_of
from shiftlead import review, statebranch

BRANCH = "shiftlead/state"
REF = f"refs/heads/{BRANCH}"
GIT_TIMEOUT = 60.0
ASK_EVERY = 120.0  # seconds a held tip is read before origin is asked again (§4.9c *The records are read once*)
REMAKES = 5  # times a write refused for its lease is made again where another home is listed (§4.4c)
README = (
    "# shiftlead/state\n\nShiftLead's own record of where each ledger entry is in its flow. The home is this "
    "branch's one writer; no session pushes here (design §4.9c *The stage record*).\n"
)
WAITS = (None, "person", "parts", "merging")
OTHER = "Something else: <what>"
OTHER_ANSWER = f"{OTHER} — a session takes your words back to the stage that asked"
NOT_YET_ANSWER = "Not yet — nobody works on it, and you are asked again in 30 days"

_ID = re.compile(entryid.ID)
CLOSED = "closed"
_COPY = re.compile(rf"{CLOSED}/(?P<id>{entryid.ID})@(?P<day>\d{{4}}-\d\d-\d\d)(?:-(?P<n>[2-9]|[1-9]\d+))?\.json")
# a built-in seat's job (§4.9d *How each one runs*)
JOB_KEY = re.compile(rf"board-[0-9a-f]{{8}}|answer-{entryid.ID}|pr-[1-9]\d{{0,6}}|explain-{entryid.ID}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class _Shared:
    """One repo's store, shared by every `StageStore` of its origin (§4.9c *The records are read once*): the repo's
    lock (re-entrant: a caller holds it from a record's read to its write) and, under `guard`, a short lock never
    held over git, the held tip, the tree of the last tip read, each file of it by its blob id and, by the same id,
    the record `seen` parsed from it. `local` is each
    thread's span or reading: how deep, and the tip it pinned."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.home = ""  # this home's id, set by the homes' calls (§4.4c); "" while unknown
        self.guard = threading.Lock()
        self.local = threading.local()
        self.held = False  # a tip is held: `tip` is the branch's commit, None where origin lacks the branch
        self.tip: str | None = None
        self.given = 0.0  # `time.monotonic()` when origin gave the held tip or the home's push made it
        self.epoch = 0  # moves at each change of what is held, so an ask a push overtook is not taken
        self.here: dict[str, str] = {}  # a checkout's path -> the commit last seen to be in it
        self.tree_tip: str | None = None
        self.tree: dict[str, str] = {}  # path -> blob id, of `tree_tip`
        self.blobs: dict[str, str] = {}  # blob id -> its text
        self.parsed: dict[str, Any] = {}  # blob id -> the record parsed from that text, for reading alone


ANY = object()  # `put_flow`'s `over` not given: the copy is written over whatever its span reads
_SHARED: dict[str, _Shared] = {}  # an origin's key -> its store
_KEYS: dict[str, str] = {}  # a checkout's resolved path -> its origin's key, found once and kept
_SHARED_GUARD = threading.Lock()


def _origin_of(root: Path) -> str:
    """The key of the checkout's origin (`agent_ids.origin_key`, so ssh and https are one), found once for each path;
    a checkout with no origin is a store of its own, by its path."""
    path = str(root.resolve())
    with _SHARED_GUARD:
        if path in _KEYS:
            return _KEYS[path]
    try:
        cp = subprocess.run(
            ["git", "-C", path, "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
        url = cp.stdout.strip() if cp.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        url = ""
    key = f"origin:{origin_key(url)}" if url else f"path:{path}"
    with _SHARED_GUARD:
        return _KEYS.setdefault(path, key)


def _forget_origin(root: Path) -> None:
    """The path's origin is found again at its next read (after a read of origin failed: the remote may have moved)."""
    with _SHARED_GUARD:
        _KEYS.pop(str(root.resolve()), None)


def _shared(root: Path) -> _Shared:
    key = _origin_of(root)
    with _SHARED_GUARD:
        return _SHARED.setdefault(key, _Shared())


def _universal(raw: bytes) -> str:
    """A blob's text as `git show` in text mode handed it before: UTF-8, newlines made universal."""
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


class StateError(Exception):
    """The branch could not be read or written, and nothing was changed on it."""


class StateMoved(StateError):
    """The tip moved under the act: another writer pushed since its span read the branch, so nothing was written and
    the act is chosen again (§4.9c *A write is made only over the tip its act read*)."""

    def __init__(self) -> None:
        super().__init__(f"{BRANCH} moved since this act read it; nothing was written, and the act is to be run again")


class StateRefused(StateError):
    """The forge refused a push to the branch: the team's flow is not usable, for `reason`."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"origin refused the push to {BRANCH} ({reason})")
        self.reason = reason


def _closed_day(closed_at: Any) -> str:
    """The UTC day a record closed, from its `closed_at`; today's where that is not a time the home wrote."""
    day = str(closed_at or "")[:10]
    return day if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else _now()[:10]


def _day(copy: str) -> str:
    """The UTC day a closed copy's name carries."""
    m = _COPY.fullmatch(copy)
    if m is None:
        raise ValueError(f"not a closed copy's name: {copy!r}")
    return m["day"]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_record(
    tid: str, flow: str, stage: str, *, team: str | None = None, holder: str | None = None
) -> dict[str, Any]:
    """A record of an entry entering its flow's first stage, with every field §4.4 names. `team` is whose it is: two
    teams of one repo may run one flow, so the flow's name does not tell their entries apart (§4.9d)."""
    return {
        "id": tid,
        "team": team,
        "flow": flow,
        "stage": stage,
        "holder": holder,
        "branch": None,
        "pr": None,
        "entered_at": _now(),
        "counts": {},
        "moves": 0,
        "offers": 1 if holder else 0,
        "waits": None,
        "blocked": None,
        "answers": None,
        "asked": None,
        "answer": None,
        "verdicts": {},
        "history": [],
        "intent": None,
        "closed_at": None,
        "sent_back": 0,  # the entry's `sent back to design` lines when this record was written (§4.4b)
        "live_check": False,  # the entry's `Kind:` was `live-check` then, which **Back to design…** rewrites (§4.9c)
        # the entry was `design-first`: what a stage its flow has dropped counts as, after a press rewrote `Kind:`
        "design_first": False,
        "spent_before": {},
        "flow_hash": None,
    }


VERSIONS = statebranch.VERSIONS


def flow_version(text: str, briefs: list[Mapping[str, Any]]) -> tuple[str, str]:
    """A flow version's canonical text and its hash (§4.9c *The flow's content hash*): the JSON object of the flow
    file's text and each stage's resolved brief in the stages' order, sorted and compact, its SHA-256 in hex over the
    UTF-8 bytes. The text is what `flows/versions/<hash>.json` keeps."""
    obj = {"flow": text, "briefs": [{"stage": str(b["stage"]), "text": str(b["text"])} for b in briefs]}
    canon = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return canon, hashlib.sha256(canon.encode("utf-8")).hexdigest()


PLAIN_STAGE_WORDS = 4  # the most of a stage's name an Ask says (§4.9c)


def stage_words(stage: str) -> str:
    """A stage's name as the person reads it, capitalised: a name that is not a few plain words is *This stage*, since
    the flow chooses it (§4.9c *The fallback*)."""
    words = str(stage).replace("-", " ").split()
    name = " ".join(words) if 0 < len(words) <= PLAIN_STAGE_WORDS and all(w.isalpha() for w in words) else "this stage"
    return f"{name[0].upper()}{name[1:]}"


def ask_words(stage: str, outcome: str) -> str:
    """The fallback's Ask (§4.9c *The fallback*): one plain sentence from the stage and the outcome alone. The reason
    never enters it, whose rules (§4.10 rule 1) it could break; it goes to the context's **In full:**."""
    return f"{stage_words(stage)} ended as {outcome.replace('-', ' ')}, what next?"


FALLBACK_OPENING = "No session wrote this question: the home did, from its own record."
FALLBACK_BECAUSE = "no session has weighed the answers."
ROUND_OUTCOMES = ("changes-wanted", "design-needs-changing", "refused")  # a round: a move that sent the entry back


def _said_day(at: Any) -> str | None:
    try:
        d = datetime.strptime(str(at)[:10], "%Y-%m-%d")
    except ValueError:
        return None
    return f"{d.day} {d.strftime('%B')}"


def round_rows(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The record's rounds (§4.9c *The context is short and whole*): each `changes-wanted`, `design-needs-changing` or
    `refused` row of its history since its last `answer` row, or since it began."""
    history = list(record.get("history") or [])
    last = max((k for k, row in enumerate(history) if row.get("outcome") == "answer"), default=-1)
    return [row for row in history[last + 1 :] if row.get("outcome") in ROUND_OUTCOMES]


def round_name(row: Mapping[str, Any]) -> str:
    """A round as the person reads it, its stage said plainly and its day: *First read, 16 December*, the stage alone
    where its time cannot be read."""
    stage, day = stage_words(str(row.get("from") or "")), _said_day(row.get("at"))
    return f"{stage}, {day}" if day else stage


CLOSES_PR = "its open pull request is closed too"
WAIT: Mapping[str, Any] = {"wait": True}  # the move of *Not yet*: it lifts nothing, so no answer map holds it


def closing_words(leads: str) -> str:
    """What an answer that archives leads to, with the home's words that the open pull request is closed, once (§4.9c
    *The answers are choices, each with a move*)."""
    said = leads.rstrip(" .")
    return leads if said.casefold().endswith(CLOSES_PR) else f"{said}; {CLOSES_PR}"


def with_closing(
    answers: Mapping[str, Any],
    pr: Any,
    pr_state: str | None = None,
    *,
    aside: Collection[str] = (),
    stopped: str | None = None,
) -> dict[str, Any]:
    """`answers` (each line to its move) with `closing_words` on each that closes the open pull request, wherever the
    record names one, `pr`, not read as merged or closed: each that archives, and each that goes to a stage of `aside`,
    which would set it aside (§4.9c *The person is told what an answer closes*), the stopped move to `stopped` among
    them."""
    if not pr or pr_state in ("merged", "closed"):
        return dict(answers)
    out: dict[str, Any] = {}
    for line, move in answers.items():
        closes = isinstance(move, str) and move in aside
        if isinstance(move, Mapping):
            closes = bool(move.get("archive")) or (bool(move.get("blocked")) and stopped in aside)
        if closes:
            label, _, leads = line.partition(" — ")
            line = f"{label} — {closing_words(leads)}"
        out[line] = move
    return out


def waits_on(move: Any) -> bool:
    """Whether a move is *Not yet*'s, which lifts nothing."""
    return isinstance(move, Mapping) and bool(move.get("wait"))


def fallback_parts(
    record: Mapping[str, Any], facts: str, full: str | None = None, *, links: list[str] | None = None
) -> dict[str, Any]:
    """**The fallback's question parts** (§4.9c *The fallback*), the one helper every question the home writes uses:
    its context opens with the fixed sentence, then the case's own `facts`, its rounds as *<stage>, <day>* with no line
    of their own, the `links`, and **In full:** `full` (the facts where nothing longer is known). It recommends no
    answer, `by` null: no session wrote it."""
    said = " ".join(str(facts or "").split())
    return {
        "about": f"{FALLBACK_OPENING} {said}".strip(),
        "rounds": [round_name(row) for row in round_rows(record)],
        "open": None,
        "links": list(links or []),
        "full": " ".join(str(full or said).split()) or None,
        "recommend": None,
        "because": FALLBACK_BECAUSE,
        "by": None,
    }


PART_KEYS = ("about", "rounds", "open", "links", "full", "recommend", "because", "by")


def answer_move(answers: Mapping[str, Any], label: str) -> tuple[Any, str]:
    """The move the person's lifted `label` makes, by the record's answer map, and the words kept for the next session
    (§4.9c act 2). A form (`Hold: <note>`) matches by its head, whatever the case; any other is *Something else*."""
    if label in answers:
        return answers[label], label
    if ":" in label:
        head = label.split(":", 1)[0].strip().casefold()
        for offered, move in answers.items():
            is_form = offered != OTHER and offered.endswith(">") and ":" in offered
            if is_form and offered.split(":", 1)[0].strip().casefold() == head:
                return move, label
    return answers.get(OTHER), label


def answer_words(record: Mapping[str, Any], label: str) -> str:
    """The lifted `label` with what it leads to, as the question the record asked offered it (§4.9c *What the next
    session is told*), so two answers with one move reach the next session as different words; a form's fill, and a
    label the question did not offer, as it is."""
    offered = (record.get("asked") or {}).get("answers") or {}
    return next((line for line in offered if line.split(" — ", 1)[0] == label), label)


def _span(method: Callable[..., Any]) -> Callable[..., Any]:
    """The method as one span of the repo's lock: its reads and its write are over one tip."""

    @functools.wraps(method)
    def spanned(self: StageStore, *args: Any, **kw: Any) -> Any:
        with self.locked():
            return method(self, *args, **kw)

    return spanned


class StageStore:
    """The records of the repo whose checkout is at `root`, read from and written to origin's `shiftlead/state`."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._held: _Shared | None = None

    @property
    def _shared(self) -> _Shared:
        """The store this checkout's origin shares with every other checkout of it, found at the first read."""
        if self._held is None:
            self._held = _shared(self.root)
        return self._held

    @property
    def home(self) -> str:
        """This home's id as the store knows it, "" while unknown."""
        return self._shared.home

    @home.setter
    def home(self, hid: str) -> None:
        self._shared.home = hid

    def has_origin(self) -> bool:
        """Whether the checkout has an `origin` to keep the branch on."""
        return not _origin_of(self.root).startswith("path:")

    @contextmanager
    def locked(self) -> Iterator[None]:
        """A span of the repo's lock, for a caller that reads a record and writes it back as one step (§4.9c: one repo's
        calls are taken one at a time). Its first read pins the tip, which every read and the write of the span are
        over; a span inside another joins it and never asks origin, and the pin goes when the outermost ends. Where
        another home is listed the outermost span asks origin at its start, whatever the held tip's age."""
        with self._shared.lock:
            outer = not getattr(self._shared.local, "depth", 0)
            with self.reading():
                if outer:
                    self._open_span()
                yield

    def _open_span(self) -> None:
        """An outermost span's pin where this home's id is known: the held tip, asked of origin again where it lists
        another home. A held tip not read here is left to the span's first read, which raises as it does alone."""
        if not self.home:
            return
        try:
            tip = self._held_tip(ask=False)
            self._here(tip)
        except StateError:
            return
        if self._beside(tip):
            tip = self._held_tip(ask=True)
            self._here(tip)
        loc = self._shared.local
        loc.pinned, loc.pin = True, tip

    def beside(self) -> bool:
        """Whether the tip this read is over lists another home (§4.4c): never while this home's id is unknown."""
        return self._beside(self.tip())

    def _beside(self, tip: str | None) -> bool:
        me = self.home
        if not me or tip is None:
            return False
        if all(statebranch.home_of_path(p) == me for p in self._list(tip, statebranch.DIR)):
            return False  # no other home's file: nothing more is read
        shared = self._mapping(tip, statebranch.SHARED)
        return bool(statebranch.others_listed(self._home_files(tip), shared, me, datetime.now(UTC)))

    def _mapping(self, tip: str | None, path: str) -> dict[str, Any] | None:
        """The file's JSON object, None where the tip has none or it is no object."""
        try:
            got = self._json(tip, path)
        except ValueError:
            return None
        return got if isinstance(got, dict) else None

    def _home_files(self, tip: str | None) -> dict[str, dict[str, Any]]:
        """Every home's file of the tip that is a JSON object, by id."""
        out: dict[str, dict[str, Any]] = {}
        for path in self._list(tip, statebranch.DIR):
            hid = statebranch.home_of_path(path)
            if hid is not None and (got := self._mapping(tip, path)) is not None:
                out[hid] = got
        return out

    @contextmanager
    def reading(self) -> Iterator[None]:
        """One tip for the reads of one call, without the repo's lock: the first read's, pinned until the outermost
        `reading` or span ends."""
        loc = self._shared.local
        loc.depth = getattr(loc, "depth", 0) + 1
        try:
            yield
        finally:
            loc.depth -= 1
            if loc.depth == 0:
                loc.pinned, loc.pin = False, None

    # -- git ---------------------------------------------------------------------------------------------

    def _git(
        self, *args: str, env: Mapping[str, str] | None = None, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [*gitinfo.GIT, "-C", str(self.root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",  # a flow version's text is kept as its exact UTF-8 bytes, whatever the locale
                timeout=GIT_TIMEOUT,
                check=False,
                input=stdin,
                env={**os.environ, "LC_ALL": "C", **(env or {})},
            )
        except subprocess.TimeoutExpired:
            raise StateError(f"git {args[0]} did not finish in {GIT_TIMEOUT:g} s") from None
        except OSError as e:
            raise StateError(f"git could not be run: {e}") from None

    def _ok(self, *args: str, env: Mapping[str, str] | None = None, stdin: str | None = None) -> str:
        cp = self._git(*args, env=env, stdin=stdin)
        if cp.returncode != 0:
            raise StateError(f"git {args[0]}: {(cp.stderr or cp.stdout).strip()[:200]}")
        return cp.stdout.strip()

    def tip(self) -> str | None:
        """The tip this read is over, its objects here; None where the branch does not exist yet. In a span or a
        `reading`, the one its first read pinned; else the held tip, origin asked where none is held or the one held
        was given over `ASK_EVERY` seconds ago."""
        loc = self._shared.local
        if getattr(loc, "depth", 0) and getattr(loc, "pinned", False):
            tip = loc.pin
        else:
            tip = self._held_tip(ask=False)
            if getattr(loc, "depth", 0):
                loc.pinned, loc.pin = True, tip
        self._here(tip)
        return tip

    def ask(self) -> str | None:
        """Origin asked for the tip now, at a repo's pass's start; inside a span or a `reading`, its pinned tip, never
        asked."""
        loc = self._shared.local
        if getattr(loc, "depth", 0):
            return self.tip()
        tip = self._held_tip(ask=True)
        self._here(tip)
        return tip

    def _held_tip(self, *, ask: bool) -> str | None:
        sh = self._shared
        with sh.guard:
            if sh.held and not ask and time.monotonic() - sh.given < ASK_EVERY:
                return sh.tip
            began = sh.epoch
        got = self._origin_tip()
        with sh.guard:
            if sh.epoch == began:  # nothing moved the held tip while origin was asked
                sh.held, sh.tip, sh.given, sh.epoch = True, got, time.monotonic(), sh.epoch + 1
            elif sh.held:  # a push overtook the ask: the held tip is the newer
                got = sh.tip
        return got

    def _origin_tip(self) -> str | None:
        """The branch's commit as origin gives it, None where origin lacks the branch."""
        cp = self._git("ls-remote", "--exit-code", "origin", REF)
        if cp.returncode == 2:
            return None
        if cp.returncode != 0:
            _forget_origin(self.root)
            raise StateError(f"origin could not be read: {(cp.stderr or '').strip()[:200]}")
        return cp.stdout.split()[0]

    def _here(self, tip: str | None) -> None:
        """The tip's commit fetched into this checkout where it lacks it."""
        if tip is None:
            return
        path, sh = str(self.root), self._shared
        with sh.guard:
            if sh.here.get(path) == tip:
                return
        if self._git("cat-file", "-e", f"{tip}^{{commit}}").returncode != 0:
            self._ok("fetch", "-q", "--no-tags", "origin", REF)
            if self._git("cat-file", "-e", f"{tip}^{{commit}}").returncode != 0:
                self._ok("fetch", "-q", "--no-tags", "origin", tip)
        with sh.guard:
            sh.here[path] = tip

    def _made(self, sha: str) -> None:
        """The home's own push landed `sha`: it is the held tip and the span's."""
        sh = self._shared
        with sh.guard:
            sh.held, sh.tip, sh.given, sh.epoch = True, sha, time.monotonic(), sh.epoch + 1
            sh.here[str(self.root)] = sha
        loc = sh.local
        if getattr(loc, "depth", 0):
            loc.pinned, loc.pin = True, sha

    def _drop(self) -> None:
        """No tip is held: the next read outside a span asks origin. A span going on keeps its pin."""
        sh = self._shared
        with sh.guard:
            sh.held, sh.tip, sh.epoch = False, None, sh.epoch + 1

    # -- reading, from the shared store (§4.9c *The records are read once*) --------------------------------------

    def _tree(self, tip: str | None) -> dict[str, str]:
        """Every file of the tip, path to blob id: the store's where it holds this tip's, else one `ls-tree`, after
        which the contents the tip no longer has are dropped."""
        if tip is None:
            return {}
        sh = self._shared
        with sh.guard:
            if sh.tree_tip == tip:
                return sh.tree
        tree: dict[str, str] = {}
        for line in self._ok("ls-tree", "-r", "-z", "--full-tree", tip).split("\0"):
            meta, _tab, path = line.partition("\t")
            parts = meta.split()
            if path and len(parts) == 3 and parts[1] == "blob":
                tree[path] = parts[2]
        with sh.guard:
            sh.tree_tip, sh.tree = tip, tree
            held = set(tree.values())
            sh.blobs = {b: v for b, v in sh.blobs.items() if b in held}
            sh.parsed = {b: v for b, v in sh.parsed.items() if b in sh.blobs}
        return tree

    def _load(self, tip: str | None, paths: list[str]) -> dict[str, str]:
        """The texts of `paths` (those the tip has), the contents it lacks read in one `cat-file --batch`."""
        tree = self._tree(tip)
        want = {p: tree[p] for p in paths if p in tree}
        sh = self._shared
        with sh.guard:
            got = {b: sh.blobs[b] for b in set(want.values()) if b in sh.blobs}
        missing = sorted(set(want.values()) - set(got))
        if missing:
            for blob, raw in self._cat(missing).items():
                got[blob] = _universal(raw)
            with sh.guard:
                if sh.tree_tip == tip:
                    for blob in missing:
                        if blob in got:
                            got[blob] = sh.blobs.setdefault(blob, got[blob])
        return {p: got[b] for p, b in want.items() if b in got}

    def _cat(self, blobs: list[str]) -> dict[str, bytes]:
        """The blobs' bytes, from one `git cat-file --batch`."""
        try:
            cp = subprocess.run(
                ["git", "-C", str(self.root), "cat-file", "--batch"],
                capture_output=True,
                timeout=GIT_TIMEOUT,
                check=False,
                input="".join(f"{b}\n" for b in blobs).encode(),
                env={**os.environ, "LC_ALL": "C"},
            )
        except subprocess.TimeoutExpired:
            raise StateError(f"git cat-file did not finish in {GIT_TIMEOUT:g} s") from None
        except OSError as e:
            raise StateError(f"git could not be run: {e}") from None
        if cp.returncode != 0:
            raise StateError(f"git cat-file: {cp.stderr.decode(errors='replace').strip()[:200]}")
        out, at, data = {}, 0, cp.stdout
        while at < len(data):
            end = data.index(b"\n", at)
            head = data[at:end].decode().split()
            at = end + 1
            if len(head) != 3:  # `<id> missing`
                continue
            size = int(head[2])
            out[head[0]] = data[at : at + size]
            at += size + 1
        return out

    def _read(self, tip: str | None, path: str) -> str | None:
        """The file's text at the tip, None where the tip has none."""
        return self._load(tip, [path]).get(path)

    def _json(self, tip: str | None, path: str, text: str | None = None) -> Any:
        """The file's JSON at the tip, parsed from the held text at each call, so what is handed out is the caller's
        own; None where the tip has no such file or it is empty."""
        text = text if text is not None else self._read(tip, path)
        return json.loads(text) if text else None

    def _seen(self, tip: str | None, paths: list[str]) -> dict[str, dict[str, Any]]:
        """The record of each of `paths` the tip has, by the file's stem: the one kept for its blob, parsed only where
        none is. A record is kept only beside its text, so both are dropped together; a file that is empty or is no
        JSON is read as `_json` reads it."""
        tree, sh, out = self._tree(tip), self._shared, {}
        for path, text in self._load(tip, paths).items():
            blob = tree[path]
            with sh.guard:
                got = sh.parsed.get(blob)
            if got is None and (got := self._json(tip, path, text)) is not None:
                with sh.guard:
                    if blob in sh.blobs:
                        got = sh.parsed.setdefault(blob, got)
            if got is not None:
                out[Path(path).stem] = got
        return out

    def _list(self, tip: str | None, under: str) -> list[str]:
        return [p for p in self._tree(tip) if p.startswith(f"{under}/")]

    def write(self, changes: Mapping[str, str | None], message: str, *, again: bool = False) -> str:
        """One commit of `changes` (a path to its text, None removing it) over the tip its span read, pushed with a
        lease on that tip: the commit's sha, or the tip where nothing changes. Another writer's push landing first
        raises `StateMoved`, a refusal `StateRefused`, and either leaves the branch as it was; a push that failed
        another way or timed out may have landed, so the held tip is dropped and the next read shows which.
        `again`: the write is on work this home already holds, so one refused for its lease where only other homes'
        own files moved is made again on the new tip (§4.4c *Two writers on one branch*, `_remade`). A write that takes
        work, or that was chosen by reading another home's file or `shared.json`, never says so."""
        with self.locked():
            tip = self.tip()
            for refused in range(REMAKES + 1):
                sha = self._commit(tip, changes, message)
                if sha == tip:
                    return tip
                lease = f"--force-with-lease={REF}:{tip or ''}"
                try:
                    cp = self._git("push", "-q", "--no-verify", lease, "origin", f"{sha}:{REF}")
                except StateError:
                    self._drop()
                    raise
                if cp.returncode == 0:
                    self._made(sha)
                    return sha
                said = cp.stderr or cp.stdout or ""
                if "stale info" in said or "fetch first" in said or "non-fast-forward" in said:
                    self._drop()
                    if not again or refused == REMAKES:
                        break
                    tip = self._remade(tip, changes)
                    continue
                reason = board._push_refusal(cp)
                if reason is not None:
                    raise StateRefused(reason)
                self._drop()
                raise StateError(f"origin could not be reached: {said.strip()[:200]}")
            raise StateMoved()

    def _remade(self, old: str | None, writes: Collection[str]) -> str:
        """The new tip on which the refused write of `writes` over `old` may be committed again, pinned for the span;
        `StateMoved` where no other home is listed or `statebranch.may_remake` says no."""
        new = self._held_tip(ask=True)
        self._here(new)
        if old is None or new is None or not self._beside(new):
            raise StateMoved()
        was, now = self._tree(old), self._tree(new)
        paths = sorted(p for p in {*was, *now} if was.get(p) != now.get(p))
        before_text, after_text = self._load(old, paths), self._load(new, paths)
        changed = {p: (before_text.get(p), after_text.get(p)) for p in paths}
        if not statebranch.may_remake(changed, writes, self.home, self._home_files(old), self._home_files(new)):
            raise StateMoved()
        loc = self._shared.local
        loc.pinned, loc.pin = True, new
        return new

    def _commit(self, tip: str | None, changes: Mapping[str, str | None], message: str) -> str:
        with tempfile.TemporaryDirectory(prefix="stage-index") as d:
            env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
            if tip:
                self._ok("read-tree", tip, env=env)
            for path, text in changes.items():
                if text is None:
                    self._ok("update-index", "--force-remove", "--", path, env=env)
                    continue
                blob = self._ok("hash-object", "-w", "--stdin", stdin=text)
                self._ok("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
            tree = self._ok("write-tree", env=env)
        if tip and self._ok("rev-parse", f"{tip}^{{tree}}") == tree:
            return tip
        parent = ["-p", tip] if tip else []
        return self._ok(*board._identity(self.root), "commit-tree", tree, *parent, "-m", message)

    def ensure_branch(self) -> str:
        """The branch, created at a team's first start with a README and no other file (§4.4)."""
        with self.locked():
            return self.tip() or self.write({"README.md": README}, "shiftlead: start the state branch")

    # -- entries -----------------------------------------------------------------------------------------

    @staticmethod
    def _entry_path(tid: str) -> str:
        if not _ID.fullmatch(tid):
            raise ValueError(f"an entry's id is TD-n, not {tid!r}")
        return f"entries/{tid}.json"

    def entry(self, tid: str) -> dict[str, Any] | None:
        """The entry's record, by its id as the ledger writes it, else by the same number written another way: a
        session's lane holds the normalized ref (`TD-008`, `models.normalize_ref`) where the record is filed under the
        ledger's own `TD-8` (TD-2422). The record's `id` is the ledger's; a caller that found it so goes on with it."""
        tip = self.tip()
        got = self._json(tip, self._entry_path(tid))
        if got is None:
            n = entryid.number(tid)  # `_entry_path` has checked it is TD-<digits>
            kept = (p for p in self._list(tip, "entries") if _ID.fullmatch(Path(p).stem))
            same = [p for p in kept if entryid.number(Path(p).stem) == n]
            got = self._json(tip, same[0]) if len(same) == 1 else None
        return got

    def entries(self) -> dict[str, dict[str, Any]]:
        """Every record on the branch, read back whole, by entry id."""
        tip = self.tip()
        out: dict[str, dict[str, Any]] = {}
        for path, text in self._load(tip, self._list(tip, "entries")).items():
            if (got := self._json(tip, path, text)) is not None:
                out[Path(path).stem] = got
        return out

    def seen(self) -> dict[str, dict[str, Any]]:
        """`entries`, **for reading alone**: a new mapping of the records the store keeps, each parsed once for as
        long as its text stands and shared by every caller, so none may change one or hand it to what does. A caller
        that does takes its own from `entry` or `entries`."""
        tip = self.tip()
        return self._seen(tip, self._list(tip, "entries"))

    def put_entry(
        self, record: Mapping[str, Any], why: str, *, also: Mapping[str, str] | None = None, again: bool = False
    ) -> str:
        """The record, and `also`'s files (a path to its text) in the same commit."""
        tid = str(record["id"])
        if record.get("waits") not in WAITS:
            raise ValueError(f"a record waits on one of {WAITS}, not {record.get('waits')!r}")
        text = json.dumps(record, indent=1) + "\n"  # in order: the answers are offered as the flow lists them
        return self.write({**(also or {}), self._entry_path(tid): text}, f"shiftlead: {tid} {why}", again=again)

    def drop_entry(self, tid: str, why: str) -> str:
        return self.write({self._entry_path(tid): None}, f"shiftlead: {tid} {why}")

    def drop_entries(self, tids: list[str], why: str) -> str:
        """Several records removed in one commit."""
        return self.write({self._entry_path(t): None for t in tids}, f"shiftlead: {why}")

    def move_entry(self, record: Mapping[str, Any], old: str, why: str, *, again: bool = False) -> str:
        """A renumbered entry's record, under its new id, and its old file gone, in one commit, with the entry's closed
        copies renamed beside it, the `id` each holds rewritten as the live record's is (§4.4 *The stage record*)."""
        with self.locked():
            return self._move_entry(record, old, why, again)

    def _move_entry(self, record: Mapping[str, Any], old: str, why: str, again: bool) -> str:
        new = str(record["id"])
        text = json.dumps(record, indent=1) + "\n"
        tip = self.tip()
        changes: dict[str, str | None] = {self._entry_path(old): None, self._entry_path(new): text}
        taken = set(self._list(tip, CLOSED))
        for path in self._copies(tip, old):
            kept = self._json(tip, path) or {}
            kept["id"] = new
            changes[path] = None
            taken.discard(path)
            to = self._copy_path(new, _day(path), taken)
            taken.add(to)
            changes[to] = json.dumps(kept, indent=1) + "\n"
        return self.write(changes, f"shiftlead: {new} {why}", again=again)

    # -- closed copies (§4.9c *A closed record is kept thirty days*): no pass reads them and nothing removes them ----

    @staticmethod
    def _copy_path(tid: str, day: str, taken: set[str]) -> str:
        """`closed/<id>@<day>.json`, or `-2` and on after the day where that name is taken."""
        n = 1
        while (path := f"{CLOSED}/{tid}@{day}{'' if n == 1 else f'-{n}'}.json") in taken:
            n += 1
        return path

    def _copies(self, tip: str | None, tid: str) -> list[str]:
        self._entry_path(tid)  # an id that is not TD-n is refused here too
        found = [(m["day"], int(m["n"] or 1), p) for p in self._list(tip, CLOSED) if (m := _COPY.fullmatch(p))]
        return [p for _day, _n, p in sorted(found) if _COPY.fullmatch(p)["id"] == tid]  # a day's first, then its -2

    def copy_closed(self, tid: str, tip: str | None = None) -> dict[str, str]:
        """The change that copies the entry's closed record, its bytes unchanged, to its next free name: for a write
        the caller makes, beside whatever else that commit holds. Nothing where the entry has no closed record."""
        tip = tip if tip is not None else self.tip()
        text = self._read(tip, self._entry_path(tid))
        closed = json.loads(text).get("closed_at") if text else None
        if not text or not closed:
            return {}
        return {self._copy_path(tid, _closed_day(closed), set(self._list(tip, CLOSED))): text}

    def keep_closed(self, tids: list[str], why: str) -> str:
        """Several closed records moved to their copies, bytes unchanged, in one commit."""
        with self.locked():
            return self._keep_closed(tids, why)

    def _keep_closed(self, tids: list[str], why: str) -> str:
        tip = self.tip()
        changes: dict[str, str | None] = {}
        taken = set(self._list(tip, CLOSED))
        self._load(tip, [self._entry_path(t) for t in tids])  # one read for them all
        for tid in tids:
            text = self._read(tip, self._entry_path(tid))
            if not text:
                continue
            to = self._copy_path(tid, _closed_day(json.loads(text).get("closed_at")), taken)
            taken.add(to)
            changes.update({to: text, self._entry_path(tid): None})
        return self.write(changes, f"shiftlead: {why}")

    def closed(self, tid: str) -> list[dict[str, Any]]:
        """The entry's closed copies, in the order of their `closed_at` (a `-2` after its day's first where two
        closed in one second), from the branch's head."""
        tip = self.tip()
        got = []
        for path, text in self._load(tip, self._copies(tip, tid)).items():
            if (kept := self._json(tip, path, text)) is not None:
                got.append((str(kept.get("closed_at") or ""), int(_COPY.fullmatch(path)["n"] or 1), kept))
        return [kept for _at, _n, kept in sorted(got, key=lambda g: g[:2])]

    # -- the jobs of the two built-in seats (§4.9d *How each one runs*) ------------------------------------------

    @staticmethod
    def _job_path(key: str) -> str:
        if not JOB_KEY.fullmatch(key):
            raise ValueError(f"a job's key is board-<id>, answer-TD-<n>, pr-<number> or explain-TD-<n>, not {key!r}")
        return f"jobs/{key}.json"

    def job(self, key: str) -> dict[str, Any] | None:
        """The job's record by its key, an answer job's else by its entry's number written another way, as `entry`
        reads one (`answer-TD-042` for the record filed `answer-TD-42`): its session's reference is the normalized
        one. The record's `id` is the ledger's; a caller that found it so goes on with it."""
        tip = self.tip()
        got = self._json(tip, self._job_path(key))
        tid = key.removeprefix("answer-")
        if got is None and tid != key:
            n = entryid.number(tid)
            kept = (p for p in self._list(tip, "jobs") if (s := Path(p).stem).startswith("answer-") and
                    JOB_KEY.fullmatch(s) and entryid.number(s.removeprefix("answer-")) == n)  # fmt: skip
            same = list(kept)
            got = self._json(tip, same[0]) if len(same) == 1 else None
        return got

    def jobs(self) -> dict[str, dict[str, Any]]:
        """Every job record on the branch, read back whole, by key."""
        tip = self.tip()
        out: dict[str, dict[str, Any]] = {}
        for path, text in self._load(tip, self._job_paths(tip)).items():
            if (got := self._json(tip, path, text)) is not None:
                out[Path(path).stem] = got
        return out

    def seen_jobs(self) -> dict[str, dict[str, Any]]:
        """`jobs`, for reading alone, as `seen` gives the entries'."""
        tip = self.tip()
        return self._seen(tip, self._job_paths(tip))

    def _job_paths(self, tip: str | None) -> list[str]:
        return [p for p in self._list(tip, "jobs") if JOB_KEY.fullmatch(Path(p).stem)]

    def put_job(self, record: Mapping[str, Any], why: str, *, again: bool = False) -> str:
        """A job's record, written over a closed one of the same key (an object that came back is a new job)."""
        key = str(record["id"])
        if record.get("waits") not in WAITS:
            raise ValueError(f"a record waits on one of {WAITS}, not {record.get('waits')!r}")
        text = json.dumps(record, indent=1) + "\n"
        return self.write({self._job_path(key): text}, f"shiftlead: {key} {why}", again=again)

    # -- audits and the team's last good flow ---------------------------------------------------------------

    @staticmethod
    def _named(kind: str, name: str) -> str:
        if not _NAME.fullmatch(name):
            raise ValueError(f"a {kind} name is letters, digits, dots, dashes and underscores, not {name!r}")
        return name

    def audit(self, team: str, name: str) -> dict[str, Any] | None:
        path = f"audits/{self._named('team', team)}/{self._named('audit', name)}.json"
        return self._json(self.tip(), path)

    def audits(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Every audit's run record on the branch, by `(team, audit)` (TD-3038: the filings the gate still holds)."""
        tip = self.tip()
        out: dict[tuple[str, str], dict[str, Any]] = {}
        paths = [p for p in self._list(tip, "audits") if p.count("/") == 2 and p.endswith(".json")]
        for path, text in self._load(tip, paths).items():
            if (got := self._json(tip, path, text)) is not None:
                _, team, name = path.split("/")
                out[(team, name.removesuffix(".json"))] = got
        return out

    def audit_versions(self, team: str, name: str, limit: int = 200) -> Iterator[dict[str, Any]]:
        """The audit's run record as each commit of the state branch's history wrote it, newest first, at most `limit`
        commits back: what a record kept before `read_from` was is given one from (§4.9c, TD-3037). A version that is
        no JSON object is skipped."""
        path = f"audits/{self._named('team', team)}/{self._named('audit', name)}.json"
        tip = self.tip()
        if tip is None:
            return
        for sha in self._ok("log", f"--max-count={limit}", "--format=%H", tip, "--", path).split():
            cp = self._git("show", f"{sha}:{path}")
            if cp.returncode != 0:
                continue  # the commit removed the file
            try:
                got = json.loads(cp.stdout)
            except ValueError:
                continue
            if isinstance(got, dict):
                yield got

    def put_audit(self, team: str, name: str, run: Mapping[str, Any], *, again: bool = False) -> str:
        """The audit's run record: the store alone (what a run writes here, its lease and its count are TD-2053's)."""
        path = f"audits/{self._named('team', team)}/{self._named('audit', name)}.json"
        text = json.dumps(run, indent=1, sort_keys=True) + "\n"
        return self.write({path: text}, f"shiftlead: audit {team}/{name}", again=again)

    def put_fix(
        self,
        team: str,
        name: str,
        run: Mapping[str, Any],
        job: Mapping[str, Any],
        why: str,
        *,
        again: bool = False,
    ) -> str:
        """An audit run's end that hands on its fix pull request and that pull request's job record, in one commit, so
        neither stands without the other (§4.9c *An audit may fix the docs itself*, TD-3039)."""
        path = f"audits/{self._named('team', team)}/{self._named('audit', name)}.json"
        if job.get("waits") not in WAITS:
            raise ValueError(f"a record waits on one of {WAITS}, not {job.get('waits')!r}")
        changes = {
            path: json.dumps(run, indent=1, sort_keys=True) + "\n",
            self._job_path(str(job["id"])): json.dumps(job, indent=1) + "\n",
        }
        return self.write(changes, f"shiftlead: audit {team}/{name} {why}", again=again)

    def flow(self, team: str) -> str | None:
        return self._read(self.tip(), f"flows/{self._named('team', team)}.yml")

    def put_flow(self, team: str, text: str, *, over: str | None | object = ANY, again: bool = False) -> str:
        """The copy of the flow `team`'s records are written under; the caller has passed it through the check. The
        copy is read again in the write's span, and a copy that already is `text` writes nothing. `over` is the copy
        the caller's choice of `text` read (None: no copy): where the span reads another, a writer moved it since, so
        nothing is written and `StateMoved` is raised (§4.9c: every read that decides a write is in its span)."""
        with self.locked():
            copy_now = self.flow(team)
            if copy_now == text:
                return self.tip() or ""
            if over is not ANY and copy_now != over:
                raise StateMoved()
            path = f"flows/{self._named('team', team)}.yml"
            return self.write({path: text}, f"shiftlead: last good flow of {team}", again=again)

    @staticmethod
    def version_path(flow_hash: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", flow_hash):
            raise ValueError(f"a flow version is named by its SHA-256 in hex, not {flow_hash!r}")
        return f"{VERSIONS}/{flow_hash}.json"

    def version(self, flow_hash: str) -> str | None:
        """The text a flow version hashed to, as its offer kept it, or None where the branch keeps none."""
        return self._read(self.tip(), self.version_path(flow_hash))

    # -- a move to the person --------------------------------------------------------------------------------

    def links(self, record: Mapping[str, Any], head: str | None = None) -> list[str]:
        """The question's links (§4.9c *What the item holds*): to the record's pull request, and to the design's
        synopsis where the pull request's `head` holds it: the entry's own (a design's), else that of the entry its
        `Part of:` names at that head (a build's). A forge with no web address gives the number bare and no synopsis
        link."""
        out: list[str] = []
        pr = record.get("pr")
        if pr:
            url = review.pr_url(str(self.root), int(pr))
            out.append(f"[Pull request #{pr}]({url})" if url else f"Pull request #{pr}")
        base = review.repo_web(str(self.root)) if head else ""
        if base and head:
            for tid in (str(record.get("id") or ""), self._part_of_at(str(record.get("id") or ""), head)):
                path = f"docs/synopses/{tid}.md"
                if tid and self._git("cat-file", "-e", f"{head}:{path}").returncode == 0:
                    out.append(f"[Synopsis]({base}/blob/{head}/{path})")
                    break
        return out

    def _part_of_at(self, tid: str, head: str) -> str:
        """The id the entry's `Part of:` names in its file at `head`, open or archived there; "" where none is read."""
        ledger_dir = ledger_mod.ledger_path(self.root)
        for path in (f"{ledger_dir}/{tid}.md", f"{ledger_dir}/archive/{tid}.md"):
            got = self._git("show", f"{head}:{path}")
            m = re.search(r"^\*\*Part of:\*\*(.*)$", got.stdout, re.M) if got.returncode == 0 else None
            if m and (parent := parse_part_of(m.group(1))[0]):
                return entryid.as_held(parent, str(self.root))  # the synopsis file is named as the entry is spelled
        return ""

    def fallback(
        self, record: Mapping[str, Any], facts: str, full: str | None = None, *, head: str | None = None
    ) -> dict[str, Any]:
        """`fallback_parts` with the record's links."""
        return fallback_parts(record, facts, full, links=self.links(record, head))

    @_span
    def record_intent(
        self,
        tid: str,
        person: str,
        ask: str,
        context: str,
        answers: Mapping[str, Any],
        *,
        blocked: Any = None,
        base: dict[str, Any] | None = None,
        after_merge: bool = False,
        kept: bool = False,
        parts: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The first of the move's three writes: that the entry is to go to the person, with the answer map (each
        offered `<label> — <consequence>` to the move it makes) and what was `blocked`. Returns at once; the tick
        lands it. Every question offers *Not yet* and then *Something else*, last (§4.9c *Every question can be told
        to wait*): the store adds *Not yet* where no answer handed in makes its move, and *Something else*, whose
        move is the record's default, where it is not among them. `base` is the record as a caller holding the lock
        has already changed it, so the move and its intent are one commit.
        `after_merge`: the question is asked knowing the pull request has merged, so that merge does not make its
        answer one applied to nothing. `kept`: the question is set again in place of a standing decision the record
        adopted, so its wait stays the gate's (§4.9c *A decision already standing is adopted*, TD-3029).
        `parts` (§4.9c *What the item holds*, TD-3412): the context's parts, `recommend` the recommended answer's label
        or None, `because` and `by`; none given, the fallback's from `context` (`fallback_parts`). The recommended
        answer is put first. The mark (`nonce`) ends with the digest of the Ask and Answers the entry will hold."""
        record = base if base is not None else self.entry(tid)
        if record is None:
            raise StateError(f"{tid} has no stage record")
        offered = {str(k): v for k, v in answers.items()}
        other = offered.pop(OTHER_ANSWER, None)
        if not any(waits_on(move) for move in offered.values()):
            offered[NOT_YET_ANSWER] = dict(WAIT)
        offered[OTHER_ANSWER] = other
        got = dict(parts) if parts is not None else fallback_parts(record, context)
        got = {k: got.get(k) for k in PART_KEYS}
        pick = got["recommend"]
        if pick is not None:
            first = next((a for a in offered if a.split(" — ", 1)[0] == pick), None)
            if first is None:
                raise StateError(f"the recommended answer {pick!r} is not among the answers offered")
            offered = {first: offered[first], **{a: m for a, m in offered.items() if a != first}}
        written = board.marked_answers(list(offered), 0 if pick is not None else None)
        record["intent"] = {
            "person": person,
            "ask": ask,
            "context": context,
            "answers": offered,
            "parts": got,
            "at": _now(),
            # names this question in the entry's Log, so it is never landed twice; its digest says it is the same
            "nonce": f"{uuid.uuid4().hex[:12]}-{board.question_digest(ask, written)}",
            "after_merge": after_merge,
            **({"kept": True} if kept else {}),
        }
        record["blocked"] = blocked
        self.put_entry(record, "to the person: intent", again=True)
        return record

    def intents(self) -> list[str]:
        """The entries with a question recorded and not yet landed, for reconcile."""
        return sorted(tid for tid, r in self.entries().items() if r.get("intent"))

    def archive(self, tid: str, why: str) -> dict[str, Any]:
        """The home archives the entry in a pull request of its own (§4.9c *Who archives the entry*). The record is not
        touched: it closes when the ledger on the default branch reads the entry archived."""
        return board.archive_entry(self.root, tid, why)

    def design_again(self, tid: str, left: str, reason: str, prs: Sequence[int]) -> dict[str, Any]:
        """The pull request making an entry whose build is set aside a design again (§4.9c *A design begun after a
        build starts clean*). The record is not touched: its caller clears the mark once this returns."""
        return board.design_again(self.root, tid, left, reason, prs)

    def note_unapplied(self, tid: str, label: str, mark: str) -> dict[str, Any]:
        """The pull request saying on the entry's Log that the person's answer moved nothing (§4.9c act 2). The record
        is not touched: its caller clears the question once this returns."""
        return board.note_unapplied(self.root, tid, label, mark)

    def clear_question(self, tid: str, person: str, nonce: str, why: str = board.MOVED_WHY) -> dict[str, Any]:
        """The pull request clearing the question this record set on its entry: one moved to another team, or a live
        check's whose pull request merged (§4.9c). The record is not touched: its caller closes it once this returns."""
        return board.clear_question(self.root, tid, person, nonce, why)

    @_span
    def land_intent(self, tid: str) -> dict[str, Any]:
        """The second and third writes: the one pull request, then the record's wait. Run again after a crash it
        writes nothing twice. An entry gone meanwhile clears the intent, and the reply says `gone`."""
        record = self.entry(tid)
        if record is None:
            raise StateError(f"{tid} has no stage record")
        intent = record.get("intent")
        if not intent:
            return {"nothing": True}
        offered = list(intent["answers"])
        labels = [a.split(" — ", 1)[0] for a in offered]
        lifts = [label for label, move in zip(labels, intent["answers"].values(), strict=True) if not waits_on(move)]
        parts = question_parts(intent, record)
        pick = parts.get("recommend")
        got = board.ask_on_entry(
            self.root,
            tid,
            intent["person"],
            intent["ask"],
            intent["context"],
            offered,
            lifts,
            nonce=intent["nonce"],
            parts={**parts, "recommend": labels.index(pick) if pick in labels else None},
        )
        record["intent"] = None
        if got.get("gone"):
            self.put_entry(record, "to the person: the entry is gone", again=True)
            return got
        record["waits"] = "person"
        record["answers"], record["asked"] = asked_from(intent)
        self.put_entry(record, "waits on the person", again=True)
        return got


def question_parts(question: Mapping[str, Any], record: Mapping[str, Any]) -> dict[str, Any]:
    """An intent's or an `asked`'s parts; one written before TD-3412 has none, and is the fallback's from its context
    (§4.9c *The fallback*)."""
    parts = question.get("parts")
    if isinstance(parts, Mapping) and parts.get("about") and parts.get("because"):
        return {k: parts.get(k) for k in PART_KEYS}
    return fallback_parts(record, "", str(question.get("context") or ""))


def asked_from(intent: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The record's `answers` (each lifting label to its move, never carrying the `(default)` mark) and `asked`
    as a landed or adopted `intent` writes them, its parts among them."""
    answers = {a.split(" — ", 1)[0]: move for a, move in intent["answers"].items() if not waits_on(move)}
    asked = {
        **{k: intent[k] for k in ("nonce", "ask", "context", "answers")},
        **({"parts": intent["parts"]} if intent.get("parts") else {}),
        "at": intent.get("at"),
        "after_merge": bool(intent.get("after_merge")),
        **({"kept": True} if intent.get("kept") else {}),
    }
    return answers, asked


HOME = "home"  # the `by` of a row the home writes (§4.9c)
SESSION_FIELDS = ("model", "tool", "tool_version", "login", "login_moves", "created", "person_asks")
"""What a row's `run` copies from the holder's session record (§4.9c *Each holder leaves a `run`*), as the host agent
hands it: `tool` the record's adapter, `created` its `started`, `person_asks` its `asks`."""


def session_fields(s: Any) -> dict[str, Any]:
    """`SESSION_FIELDS` from a session record (`sessionorc.models.Session`), as the host agent hands them to
    `ao stage end`'s row: what the home's own rows copy from the holder's record, a node's session's as mirrored."""
    return {
        "model": getattr(s, "model", None),
        "tool": getattr(s, "adapter", None),
        "tool_version": getattr(s, "tool_version", None),
        "login": getattr(s, "login", None),
        "login_moves": getattr(s, "login_moves", None),
        "created": getattr(s, "created", None),
        "person_asks": getattr(s, "person_asks", None),
    }


HOME_ROWS = ("lost", "ended", "ask")
"""The outcomes of the rows the home writes as it ends a holder or asks the person, which move nothing (§4.9c)."""


def bare(holder: Any) -> str:
    """A holder's session id as `seat_spend.json` keys it: the home's `<id>@<node>` without its `@<node>`."""
    return str(holder).split("@", 1)[0]


def spend_since(now: Any, before: Any) -> dict[str, Any] | None:
    """`run.models` (§4.9c): per model `now` less `before`, each a reading of `seats.record_reading`'s `models`, each
    figure apart by unit and rounded to 4 places. None where either is not a reading, where a model, field or unit of
    `before` is absent from `now`, or where any difference is below zero: the run's spend unknown, never guessed."""
    try:
        return _since(now, before)
    except (TypeError, ValueError):  # a stored value edited by hand into no number: unknown, never a failed end
        return None


def _since(now: Any, before: Any) -> dict[str, Any] | None:
    if not isinstance(now, Mapping) or not isinstance(before, Mapping):
        return None
    if any(name not in now for name in before):
        return None
    out: dict[str, Any] = {}
    for name, n in now.items():
        b = before.get(name) or {}
        if not isinstance(n, Mapping) or not isinstance(b, Mapping):
            return None
        row: dict[str, Any] = {}
        for k in {*n, *b} - {"figure"}:
            if k not in n:
                return None
            d = int(n.get(k) or 0) - int(b.get(k) or 0)
            if d < 0:
                return None
            row[k] = d
        nf, bf = n.get("figure") or {}, b.get("figure") or {}
        if not isinstance(nf, Mapping) or not isinstance(bf, Mapping) or any(u not in nf for u in bf):
            return None
        figure = {u: round(float(f) - float(bf.get(u) or 0.0), 4) for u, f in nf.items()}
        if any(f < 0 for f in figure.values()):
            return None
        out[str(name)] = {**dict(sorted(row.items())), "figure": figure}
    return out


def run_of(
    record: Mapping[str, Any], holder: Any, session: Mapping[str, Any] | None, now: Any, *, ended: str | None = None
) -> dict[str, Any]:
    """The `run` a row that ends `holder` carries (§4.9c *Each holder leaves a `run`*): `session` the holder's
    session record's fields (`SESSION_FIELDS`), None where it is forgotten, which leaves `null` what it supplies;
    `now` that id's `models` reading at this moment, None where it could not be read. `team`, `flow` and `flow_hash`
    are the record's as it stands, and `spent_before` the id's sums at its offer, which `models` is taken less."""
    sid = bare(holder)
    before = (record.get("spent_before") or {}).get(sid)
    s = session or {}
    return {
        "session": sid,
        "team": record.get("team"),
        "flow": record.get("flow"),
        "model": s.get("model"),
        "tool": s.get("tool"),
        "tool_version": s.get("tool_version"),
        "login": s.get("login"),
        "login_moves": s.get("login_moves"),
        "started": s.get("created"),
        "ended": ended or _now(),
        "models": spend_since(now, before) if before is not None else None,
        "spent_before": before,
        "asks": s.get("person_asks"),
        "flow_hash": record.get("flow_hash"),
    }


def where_now(record: Mapping[str, Any]) -> str:
    """Where an entry is now, in the words `ao stage end` answers with (§4.9c, §4.7): `done` for a closed record,
    `person` where it waits on the person, `merge` where it waits `merging` or for its `parts`, else its stage."""
    if record.get("closed_at"):
        return "done"
    if record.get("waits") == "person":
        return "person"
    if record.get("waits") in ("merging", "parts"):
        return "merge"
    return str(record.get("stage"))
