"""The homes' files on a repo's `shiftlead/state` branch (design §4.4c *The homes' files*): the reading of them, the
pure questions asked of a reading (whose a team is, whether this home is held back) and the write of this home's own.
What `homes` and `homes_claims` both stand on.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shiftlead.stagerecord import StageStore
from shiftlead.statebranch import DIR, SHARED, Elsewhere, name_of, others_listed, teams_of
from shiftlead.statebranch import elsewhere as _elsewhere

log = logging.getLogger(__name__)

FORMAT = 1
UNLISTED_WORDS = "a home that has not said it is there"
WAIT_WORDS = "checking whether another machine runs as this home: press again in ten minutes"


def held_words(name: str, repo: str) -> str:
    return f"{name} runs a newer ShiftLead on {repo}: promote this one"


def aside_words(repo: str) -> str:
    return (
        f"Another machine runs as this home on {repo}, so this one has stopped its teams there. If one of them is a "
        "copy of the other, run `ao repo homes --new-id` on the copy"
    )


def taken_words(repo: str, name: str) -> str:
    return f"{repo}'s work was taken over by {name} while this one was away: its teams there are stopped"


@dataclass(frozen=True)
class Me:
    """This home: its id, its name (its host's in `hosts.yml`, else the machine's) and its account on the repo's code
    host, None while unread."""

    id: str
    name: str
    login: str | None = None


# -- reading (pure but for `read`) -------------------------------------------------------------------------


@dataclass(frozen=True)
class Branch:
    """One reading of the branch: every home's file, `shared.json`, and whether the branch is there at all."""

    files: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    shared: Mapping[str, Any] | None = None
    present: bool = True


def read(store: StageStore) -> Branch:
    """Every home's file and `shared.json`, of one tip. A file that is not a JSON object is left out."""
    with store.reading():
        tip = store.tip()
        if tip is None:
            return Branch(present=False)
        files: dict[str, Mapping[str, Any]] = {}
        for path in store._list(tip, DIR):
            if not path.endswith(".json") or path.count("/") != 1:
                continue
            try:
                got = store._json(tip, path)
            except ValueError:
                log.warning("the home file %s of %s is not JSON", path, store.root)
                continue
            if isinstance(got, Mapping):
                files[Path(path).stem] = got
        try:
            shared = store._json(tip, SHARED)
        except ValueError:
            shared = None
        return Branch(files, shared if isinstance(shared, Mapping) else None)


def iso(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def others(branch: Branch, me: str, now: datetime) -> dict[str, Mapping[str, Any]]:
    """The other listed homes' files, by id."""
    return others_listed(branch.files, branch.shared, me, now)


MINE, OTHER, NOBODY = "mine", "other", "nobody"


@dataclass(frozen=True)
class Whose:
    kind: str
    name: str = ""  # the home that lists it, where `other`


def whose(team: str, me: str, branch: Branch, now: datetime) -> Whose:
    """Whose a team is (§4.4c *A team belongs to one home*), asked before every read or write that goes by a team's
    name: this home's, another's by name, or nobody's. A home alone reads every team as its own, as it did before."""
    theirs = others(branch, me, now)
    for hid, doc in sorted(theirs.items()):
        if team in teams_of(doc):
            return Whose(OTHER, name_of(hid, branch.files))
    if team in teams_of(branch.files.get(me)):
        return Whose(MINE)
    if any(teams_of(d) for d in theirs.values()):
        return Whose(NOBODY)
    return Whose(MINE)


def not_mine(me: str, branch: Branch | None, now: datetime | None = None) -> Callable[[str | None], bool]:
    """Whether a record's team is another home's or nobody's, so this home's passes leave the record exactly as it is.
    A record with no team (a job a Delete let go) is left to no other home."""
    at = now or datetime.now(UTC)

    def ask(team: str | None) -> bool:
        return bool(team) and branch is not None and whose(str(team), me, branch, at).kind != MINE

    return ask


def elsewhere(me: str, branch: Branch | None, now: datetime | None = None) -> Elsewhere:
    """What the other listed homes hold, from one reading of the branch; nothing where none was taken."""
    if branch is None:
        return Elsewhere()
    return _elsewhere(branch.files, branch.shared, me, now or datetime.now(UTC))


def foreign_mark(doc: Mapping[str, Any] | None, state: Mapping[str, Any]) -> bool:
    """Whether the home's own file holds a mark neither the last it wrote nor the one it was about to write."""
    if not doc or doc.get("taken"):
        return False
    mark = doc.get("mark")
    return mark is not None and mark not in (state.get("mark"), state.get("writing"))


def confirm_writing(doc: Mapping[str, Any] | None, state: dict[str, Any]) -> None:
    """A push that landed though its answer was lost, found in the file: it is the last written, so a later push that
    fails, with its own mark about to be written, leaves it no foreign one."""
    if doc and (mark := doc.get("mark")) is not None and mark == state.get("writing"):
        state["mark"] = mark


def higher_format(branch: Branch) -> str | None:
    """The name of a home whose file's `format` is higher than this build knows, or None."""
    for hid, doc in sorted(branch.files.items()):
        got = doc.get("format")
        if isinstance(got, int) and got > FORMAT:
            return name_of(hid, branch.files)
    return None


def kept_held(state: Mapping[str, Any], repo: str) -> str | None:
    """`held_back` from what the `host` record alone holds, for when the branch is not read: the standing aside, or
    the ten minutes' wait."""
    if state.get("aside"):
        return aside_words(repo)
    return WAIT_WORDS if state.get("wait") else None


def held_back(state: Mapping[str, Any], branch: Branch, repo: str, me: str) -> str | None:
    """Why this home does nothing on the repo, or None: the ten minutes' wait, standing aside, or a higher `format`."""
    if name := higher_format(branch):
        return held_words(name, repo)
    if state.get("aside"):
        return aside_words(repo)
    if state.get("wait") or foreign_mark(branch.files.get(me), state):
        return WAIT_WORDS
    return None


@dataclass(frozen=True)
class Holds:
    """This home's file's `claims` and `branches`, and the new claims another home holds, `(session, ref, words)`."""

    claims: Mapping[str, Any]
    branches: Mapping[str, Any]
    lost: tuple[tuple[str, str, str], ...] = ()


def home_file(me: Me, teams: Mapping[str, Any], holds: Holds | None = None) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "name": me.name,
        "teams": dict(sorted(teams.items())),
        **({"login": me.login} if me.login else {}),
        "claims": dict(sorted(holds.claims.items())) if holds else {},
        "branches": dict(sorted(holds.branches.items())) if holds else {},
    }


def bare(doc: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in ("seen", "mark")}


def file_path(hid: str) -> str:
    return f"{DIR}/{hid}.json"


def write_file(
    store: StageStore,
    hid: str,
    doc: Mapping[str, Any],
    state: dict[str, Any],
    save: Callable[[], None],
    now: datetime,
    message: str,
    also: Mapping[str, str | None] | None = None,
    again: bool = False,
) -> None:
    """The home's file written with a new mark, and `also`'s files in the same commit: the mark is kept on the `host`
    record before the push, so a push whose answer is lost reads as no foreign mark. `again` is the hourly `seen`
    alone, which may be made again (§4.4c *Two writers on one branch*)."""
    mark = secrets.token_hex(8)
    state["writing"] = mark
    save()
    text = json.dumps({**doc, "seen": iso(now), "mark": mark}, indent=1) + "\n"
    store.write({**(also or {}), file_path(hid): text}, message, again=again)
    state["mark"] = mark
    state["wrote"] = iso(now)
    state.pop("refused", None)
    save()


def untold_take_over(doc: Mapping[str, Any] | None, state: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The home's file's `taken` where the step has not handled it, else None. A write of the file now would take it
    off before the step has ended the sessions it must (§4.4c *A home that is gone*)."""
    taken = (doc or {}).get("taken")
    if isinstance(taken, Mapping) and state.get("told_taken") != taken_key(taken):
        return taken
    return None


def taken_key(taken: Mapping[str, Any]) -> str:
    return f"{taken.get('by')}@{taken.get('at')}"
