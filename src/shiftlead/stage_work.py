"""Which open pull request is an entry's work (design §4.9e *Work in flight*, §4.9c *Ways in*, TD-2051).

The one function the Offer act, the seat for pull requests nobody holds (TD-2053) and the switch-over's check (TD-2071)
all call, so the three can never disagree. It reads the rows `sessionorc.reports` keeps of a repo's pull requests and
changes nothing.

A caller that asks of many entries makes a `RowIndex` of its rows once and passes that in their place (§4.4 *A stage
pass uses again what has not moved*).

The match is the **branch name** holding the entry's id as a whole token, whatever its case; the title is not read. A
fork's pull request, a filing pull request (the gate sweep's and a sync's among them, which only touch records) and a
branch holding two entries' ids are never an entry's work. Of several matches the newest is taken. Where that one is
a draft, is held by a live session or named by an open job record, or is another login's the person has not handed over
(TD-3150), the entry waits, offered to nobody; so it does while its files, or the home's login, are unread.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sessionorc import entryid, reports

State = Literal["none", "take", "wait", "unread"]


@dataclass(frozen=True)
class EntryWork:
    """What an entry's open pull requests mean for its offer.

    `none`: no pull request is its work, so it is offered afresh. `take`: `pr` is its work, and its first record carries
    that branch and number. `wait`: `pr` is its work and is a draft, held by a live session, an open job's or another
    login's, so it is offered to nobody while that lasts. `unread`: whether `pr` is a filing pull request is not known
    at its head yet, or whose it is while the home's login is unread, so nothing is decided on this reading. `ours`
    False: `pr` is another login's or a job's, which no record of the entry may take as its own.
    """

    state: State
    pr: Mapping[str, Any] | None = None
    why: str = ""
    ours: bool = True


def branch_ids(branch: object, prefixes: Sequence[str] = entryid.PREFIXES, held: Iterable[str] = ()) -> frozenset[str]:
    """The entry ids a branch name holds as whole tokens: `td2051-acts` and `TD-2051/acts` hold TD-2051, `td-205-1`
    holds TD-205 alone, and `xtd2051` and `td2051b` hold none."""
    if not isinstance(branch, str):
        return frozenset()
    held = tuple(held)
    return frozenset(x for t in entryid.branch_ids(branch, prefixes) if (x := entryid.held_as(t, held)))


def named_ids(branch: object, tid: str, repo: str | None = None) -> frozenset[str]:
    """The ids of a branch compared with the one entry `tid` of `repo`: `tid`'s prefix and that repo's are read, never
    another repo's. An id of `tid`'s number is `tid`; any other counts as another's, held or not, so a branch of two
    names neither alone."""
    if not isinstance(branch, str):
        return frozenset()
    found = entryid.branch_ids(branch, (entryid.prefix_of(tid), *entryid.prefixes_of(repo)))
    return frozenset(entryid.held_as(t, (tid,)) or t for t in found)


def _filing(row: Mapping[str, Any]) -> bool | None:
    """Whether the row is a filing pull request's, as read at its current head; None where it was not read there."""
    head = row.get("head")
    if not head or row.get("filing_head") != head or not isinstance(row.get("filing"), bool):
        return None
    return row["filing"]


def _newest(row: Mapping[str, Any]) -> tuple[str, int]:
    return str(row.get("created") or ""), int(row["number"])


def may_be_work(row: Mapping[str, Any]) -> bool:
    """Whether an open pull request's row may be some entry's work at all: not a fork's, a sync's, the gate sweep's,
    or a filing pull request's as read at its head. Another login's may be: its entry waits for it (§4.9e). The
    switch-over's check reads the same test for the branches it names nobody's work."""
    return (
        isinstance(row.get("number"), int)
        and row.get("state") == "open"
        and not row.get("fork")
        and not row.get("sync")
        and not reports.gate_head(row.get("branch"))  # the sweep's own: its files are never read for `filing`
        and _filing(row) is not True
    )


class RowIndex:
    """One list of pull request rows, indexed once for every entry asked of them: the open rows that may be some
    entry's work by each number their branch writes (`candidates`), each row by its number, the first where two share
    one (`row`), and the titles of the open ones (`titled`), by which the home's archive pull requests are found. What
    matches an entry is still `entry_work`'s own test, asked of the candidates alone."""

    def __init__(self, rows: Iterable[Mapping[str, Any]]) -> None:
        work: dict[int, list[Mapping[str, Any]]] = {}
        numbered: dict[Any, Mapping[str, Any]] = {}
        titles: set[str] = set()
        for row in rows:
            numbered.setdefault(row.get("number"), row)
            if row.get("state") == "open" and isinstance(title := row.get("title"), str):
                titles.add(title)
            if may_be_work(row):
                for n in entryid.branch_numbers(row.get("branch")):
                    work.setdefault(n, []).append(row)
        self._work, self._numbered, self._titles = work, numbered, frozenset(titles)

    @classmethod
    def of(cls, rows: Iterable[Mapping[str, Any]] | RowIndex) -> RowIndex:
        """`rows` as an index: itself where it is one."""
        return rows if isinstance(rows, RowIndex) else cls(rows)

    def candidates(self, tid: str) -> Sequence[Mapping[str, Any]]:
        """The rows, in their order, that may be `tid`'s work: none for what is no entry's id."""
        return self._work.get(entryid.number(tid), ()) if entryid.is_id(tid) else ()

    def row(self, number: int) -> Mapping[str, Any] | None:
        return self._numbered.get(number)

    def titled(self, title: str) -> bool:
        """Whether an open pull request has this title."""
        return title in self._titles


@dataclass(frozen=True)
class Aside:
    """One open pull request of an entry whose build is being set aside (§4.9c *How the act finds them*). `standing`
    `close`: the build's, to be closed; `wait`: held by a live session; `unread`: whose it is is not known while the
    home's login is unread; `left`: another login's or an open job's, left open, `why` saying whose."""

    row: Mapping[str, Any]
    standing: Literal["close", "wait", "unread", "left"]
    why: str = ""


def aside_work(
    tid: str,
    prs: Iterable[Mapping[str, Any]],
    *,
    held: Collection[int] = (),
    jobs: Collection[int] = (),
    passed: Collection[int] = (),
    repo: str | None = None,
) -> list[Aside]:
    """The open pull requests `tid`'s set-aside act takes, from the forge's own list: those whose branch holds this
    entry's id and no other's, a fork's, a sync's and one on a head the gate sweep uses passed over as `entry_work`
    does, and those of `passed` (already set aside or left). **A filing pull request counts**, so no files are read."""
    out: list[Aside] = []
    for row in sorted(prs, key=_newest):
        number, branch = row.get("number"), str(row.get("branch") or "")
        if (
            not isinstance(number, int)
            or number in passed
            or row.get("fork")
            or row.get("sync")
            or branch.startswith(reports.SYNC_BRANCH)
            or reports.gate_head(branch)
            or named_ids(branch, tid, repo) != {tid}
        ):
            continue
        whose = row.get("outside")
        if whose == reports.LOGIN_UNREAD:
            out.append(Aside(row, "unread", whose))
        elif whose:
            out.append(Aside(row, "left", f"{row.get('author') or '(unknown)'}'s"))
        elif number in jobs:
            out.append(Aside(row, "left", "an open job's"))
        elif number in held:
            out.append(Aside(row, "wait", "held by a live session"))
        else:
            out.append(Aside(row, "close"))
    return out


def entry_work(
    tid: str,
    prs: Iterable[Mapping[str, Any]] | RowIndex,
    *,
    held: Collection[int] = (),
    jobs: Collection[int] = (),
    passed: Collection[int] = (),
    repo: str | None = None,
) -> EntryWork:
    """What `tid`'s open pull requests mean for its offer. `prs` are the repo's rows, or their `RowIndex`, `passed` the
    numbers of those that are no match here (set aside, or left as another's) and `held` the numbers of those a live
    session holds, which the caller reads with its own view of who is live (the switch-over's check passes the
    view with every session it will have ended taken as gone). `jobs` are the numbers an open job record names
    (`stage_job.named_prs`). `repo`, the entry's, says whose prefixes a branch is read by."""
    rows = prs.candidates(tid) if isinstance(prs, RowIndex) else (row for row in prs if may_be_work(row))
    matches = [
        row for row in rows if row.get("number") not in passed and named_ids(row.get("branch"), tid, repo) == {tid}
    ]
    if not matches:
        return EntryWork("none")
    row = max(matches, key=_newest)
    number = row["number"]
    if _filing(row) is None:
        return EntryWork("unread", row, f"#{number}'s files have not been read at its head")
    whose = row.get("outside")
    if whose == reports.LOGIN_UNREAD:
        return EntryWork("unread", row, f"#{number}: {whose}, so whose it is is not known", ours=False)
    if whose:
        return EntryWork("wait", row, f"#{number} is {row.get('author') or '(unknown)'}'s, not handed over", ours=False)
    if number in jobs:
        return EntryWork("wait", row, f"#{number} is an open job's", ours=False)
    if number in held:
        return EntryWork("wait", row, f"#{number} is held by a live session")
    if row.get("draft"):
        return EntryWork("wait", row, f"#{number} is a draft")
    return EntryWork("take", row)


def may_carry(record: Mapping[str, Any], work: EntryWork) -> bool:
    """Whether reconcile's `found-pr` would write `work`'s pull request on the open `record`, which names none: its
    holder opened one, never another login's or a job's, and no record waiting on an adopted gate matches anything
    (§4.9c *Reconcile's cases*). The one test `found-pr` and `stage_job.carried_prs` ask, the
    latter for the job pass and rule 13's reading (§4.4c *A team belongs to one home*)."""
    asked = record.get("asked") or {}
    if asked.get("adopted") or asked.get("kept"):
        return False
    return not record.get("pr") and work.state in ("take", "wait") and work.ours
