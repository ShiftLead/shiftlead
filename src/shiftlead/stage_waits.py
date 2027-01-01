"""A build whose entry has to wait (design §4.9c *A build whose entry has to wait*, TD-4336): `build-waits`'s facts
beyond those of any pull request, the road it goes by, and the words its readers are given.

Pure but for `Around`, which reads what the pull request's own files do not hold: another repo's ledger through
`ledger.Registry`, and the entry's parts at the default branch in the home's checkout.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from sessionorc import entryid, ledger, ledgerboard
from shiftlead import flow3

BUILD_WAITS = "build-waits"
WAITS_ASKED = 3  # the entry's waits before the next one goes to the person
NOTE = "build waits: "
GIT_TIMEOUT = 30.0

WAIT_WORDS = (
    "This pull request builds nothing: it makes its entry wait, and the gate it adds, or the parts it files, say for "
    "what. Judge the wait, in place of the entry's Done when. Is what it waits for real, and not here yet? Can nothing "
    "in the entry be done before it? {last} Where work can be done now, ask for changes and say which."
)
LIFTS_BY_ITSELF = "Will the gate lift by itself once it is here, and not long after?"
MAY_BE_THE_PERSONS = "The gate may be the person's, and then it need not lift by itself."


def words(*, check: bool = False) -> str:
    """The wait's words, whole: a live check's (`check`) with its one change."""
    return WAIT_WORDS.format(last=MAY_BE_THE_PERSONS if check else LIFTS_BY_ITSELF)


def wait_lines(text: str | None) -> int:
    """The `build waits:` lines of an entry's Log in its file's `text`."""
    try:
        lines = ledgerboard.log_lines(text) if text else []
    except ledgerboard.Refused:
        return 0
    return sum(1 for line in lines if line.get("kind") == "note" and str(line.get("text") or "").startswith(NOTE))


def road(doc: Mapping[str, Any], stage: Mapping[str, Any]) -> dict[str, Any]:
    """Where a `build-waits` of `stage` goes: where its `work-pushed` leads, past any build stage, a stage met twice
    being the person. `{to}`, with the last move's `refused` where it merges and `answers` where it asks."""
    stages = {flow3.key_of(s.get("name")): s for s in doc.get("stages") or [] if isinstance(s, Mapping)}
    seen = {flow3.key_of(stage.get("name"))}
    at: Mapping[str, Any] = stage
    while True:
        raw = at.get("work-pushed", "person")
        move = dict(raw) if isinstance(raw, Mapping) else {"to": raw}
        to = str(move.get("to"))
        if to not in flow3.FIXED:
            to = flow3.key_of(to)
        found = stages.get(to)
        if to in flow3.FIXED or found is None or found.get("does") != "build":
            return {k: v for k, v in {**move, "to": to}.items() if k != "limit"}
        if to in seen:
            return {"to": "person"}
        seen.add(to)
        at = found


@dataclass
class Around:
    """What `build-waits` reads beyond the pull request's files: `roots`, the checkouts the home lists, and `root`,
    this repo's, whose ledger lies at `ledger_dir`."""

    roots: tuple[str, ...] = ()
    root: str = ""
    ledger_dir: str = "docs/ledger"
    ref: str = "origin/main"

    def other(self, item: str) -> tuple[str | None, str]:
        """`(why another repo's entry `item` is no open one, its text)`: why is None where it is open."""
        registry = ledger.Registry(list(self.roots))
        got = registry(item)
        state = got.get("state") if isinstance(got, dict) else got[0]
        if state != "open":
            why = got.get("why") if isinstance(got, dict) else got[1]
            return why or f"{item} is {state}", ""
        return None, registry.entry_text(item) or ""

    def waits_for(self, item: str, text: str, tid: str) -> bool:
        """Whether the other repo's entry `item`, whose file is `text`, names `tid` of this repo in its
        `Blocked by`."""
        found = ledgerboard.entries(text)
        if not found or not self.root:
            return False
        registry = ledger.Registry(list(self.roots))
        here = Path(self.root).resolve()
        for raw in ledgerboard.parse_gates(found[0].get("blocked_raw"), moved=True)["ids"]:
            m = ledgerboard.XREPO_ITEM_RE.match(raw)
            if m and entryid.number(m.group(2)) == entryid.number(tid):
                root = registry.root_of(m.group(1))
                if root is not None and root.resolve() == here:
                    return True
        return False

    def has_part(self, tid: str) -> bool:
        """Whether an entry at the default branch, open or archived, names `tid` in `Part of:`. Raises `OSError` where
        git could not say."""
        number = entryid.number(tid)
        pattern = rf"^\*\*Part of:\*\* *{entryid.prefix_of(tid)}-0*{number}([^0-9]|$)"
        try:
            cp = subprocess.run(
                ["git", "-C", self.root, "grep", "-q", "-E", pattern, self.ref, "--", self.ledger_dir],
                capture_output=True,
                text=True,
                timeout=GIT_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise OSError("git grep timed out") from None
        if cp.returncode not in (0, 1):
            raise OSError((cp.stderr or "").strip() or "git grep failed")
        return cp.returncode == 0


def _new_gates(now: Mapping[str, Any], before: Mapping[str, Any], kind: str) -> list[str]:
    had = {str(x).lower() for x in before.get(kind) or ()}  # `steps` is a moved ledger's gate alone
    return [x for x in now.get(kind) or () if str(x).lower() not in had]


def _comes_back(tid: str, item: str, read: Callable[[str], str | None]) -> bool:
    """Whether the open entry `item` of this ledger waits, by whatever chain of `Blocked by`, for `tid`."""
    seen: set[int] = set()
    todo = [item]
    while todo:
        at = todo.pop()
        found = ledgerboard.entries(read(at) or "")
        if not found:
            continue
        for raw in ledgerboard.parse_gates(found[0].get("blocked_raw"), moved=True)["ids"]:
            if "#" in raw:
                continue
            if entryid.number(raw) == entryid.number(tid):
                return True
            if entryid.number(raw) not in seen:
                seen.add(entryid.number(raw))
                todo.append(raw)
    return False


def no_wait(
    tid: str,
    entry: Mapping[str, Any],
    base: Mapping[str, Any],
    *,
    moved: bool,
    today: date,
    read: Callable[[str], str | None],
    parts: list[str],
    around: Around,
) -> str | None:
    """Why the pull request does not make `tid` wait, or None: it adds a person's gate, or nothing that holds. `entry`
    is its entry at the head and `base` at the default branch, `read` an open entry's file of this ledger at the head
    (None where it is not there), `parts` the entries the pull request files with `Part of:` this one."""
    now = ledgerboard.parse_gates(entry.get("blocked_raw"), moved=moved)
    before = ledgerboard.parse_gates(base.get("blocked_raw"), moved=moved)
    for kind in ("decisions", "steps"):
        if added := _new_gates(now, before, kind):
            return (
                f"it adds `{kind[:-1]} ({added[0]})`, a person's gate: what waits on their answer is asked with "
                f"`{flow3.OTHER}`, and their last step is left by `work-pushed`"
            )
    why: list[str] = []
    ids = [*_new_gates(now, before, "ids"), *parts]
    if any(_id_holds(tid, item, read, around, why) for item in ids):
        return None
    for day in _new_gates(now, before, "until"):
        if day > today.isoformat():
            return None
        why.append(f"`until {day}` is not after today")
    text = str(entry.get("text") or "")
    if any(_event_holds(text, name, why) for name in _new_gates(now, before, "events")):
        return None
    return "; ".join(why) or (
        f"nothing is added: an open entry's id, `<repo>#{entryid.prefix_of(tid)}-n`, an `until` after today, an "
        f"`event` with its `check:` line, or open entries filed with `Part of: {tid}`"
    )


def _id_holds(tid: str, item: str, read: Callable[[str], str | None], around: Around, why: list[str]) -> bool:
    """Whether the entry `item` holds `tid` back; where it does not, `why` gains the reason."""
    if "#" in item:
        said, text = around.other(item)
        if said is not None:
            why.append(f"{said}, so a near `until` serves until it is there")
        elif around.waits_for(item, text, tid):
            why.append(f"{item} itself waits for {tid}")
        else:
            return True
    elif read(item) is None:
        why.append(f"{item} is not an open entry at the pull request's head")
    elif _comes_back(tid, item, read):
        why.append(f"{item} itself waits for {tid}")
    else:
        return True
    return False


def _event_holds(text: str, name: str, why: list[str]) -> bool:
    """Whether the entry's `text` says what lifts `event (name)`; where it does not, `why` gains the reason."""
    sections = [s for s in ledgerboard.event_sections(text) if s["name"] == name]
    if any(s["problem"] is None and s["check"] for s in sections):
        return True
    said = sections[0]["problem"] if sections else "the entry has no section for it"
    why.append(f"`event ({name})` has no `check:` line that can be read: {said}")
    return False
