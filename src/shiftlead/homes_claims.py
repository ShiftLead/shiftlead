"""What a home's live sessions hold and no record says (design §4.4c *A claim no team made*, TD-3959): told to the
other homes in this home's file, asked of theirs, and pushed as a new claim before its command answers.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sessionorc import gitinfo
from sessionorc.instants import instant
from shiftlead.homes_files import (
    UNLISTED_WORDS,
    Branch,
    Holds,
    Me,
    bare,
    confirm_writing,
    elsewhere,
    held_back,
    home_file,
    not_mine,
    others,
    read,
    taken_words,
    untold_take_over,
    whose,
    write_file,
)
from shiftlead.stage_audit import lease_ref
from shiftlead.stage_job_start import lane_of
from shiftlead.stagerecord import StageStore, StateError, StateMoved, stage_words
from shiftlead.statebranch import canon_ref, name_of, same_ref

CLAIM_PUSHES = 6  # a claim's push, and the five times it is made again where origin refuses it for its lease
UNTOLD_MOVED = "the branch moved at every push"


def live_holds(
    live: Iterable[Mapping[str, Any]],
    *,
    repo: str,
    records: Mapping[str, Mapping[str, Any]],
    jobs: Mapping[str, Mapping[str, Any]],
    audits: Mapping[tuple[str, str], Mapping[str, Any]],
    default: str,
    pushed: Collection[str] | None,
    had: Collection[str] = (),
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """A home file's `claims` and `branches`, from the repo's live sessions (`{id, branch, claims: [{ref, at}]}`) and
    this home's open records. Left out is what a record says already: the claim on what an open record is for, and a
    branch an open record names together with its pull request. `pushed` are origin's branches; None, origin not read,
    keeps a branch `had` listed and adds none."""
    open_entries = {k: r for k, r in records.items() if not r.get("closed_at")}
    open_jobs = [r for r in jobs.values() if not r.get("closed_at")]
    said = [*open_entries, *(lane_of(r) for r in open_jobs), *(lease_ref(t, a) for t, a in audits)]
    named = {str(r.get("branch")) for r in [*open_entries.values(), *open_jobs] if r.get("branch") and r.get("pr")}
    claims: dict[str, dict[str, str]] = {}
    branches: dict[str, dict[str, str]] = {}
    for s in live:
        for c in s.get("claims") or ():
            ref, at = str(c["ref"]), str(c["at"])
            if any(same_ref(ref, x, repo) for x in said):
                continue
            if ref not in claims or claims[ref]["at"] < at:
                claims[ref] = {"by": str(s["id"]), "at": at}
        b = s.get("branch")
        if b and b != default and b not in named and b in (had if pushed is None else pushed):
            branches.setdefault(str(b), {"by": str(s["id"])})
    return claims, branches


@dataclass(frozen=True)
class Holder:
    """Who on another home holds a reference: by a `record` or a `claim`, and the words a claim is refused with."""

    kind: str
    words: str


def _clock(at: Any) -> str:
    when = instant(at)
    return when.astimezone().strftime("%H:%M") if when is not None else "an unknown time"


CANNOT_ASK = "that home cannot be asked from here"


def held_by(
    ref: str,
    *,
    repo: str,
    me: str,
    branch: Branch,
    records: Mapping[str, Mapping[str, Any]],
    jobs: Mapping[str, Mapping[str, Any]],
    now: datetime,
) -> Holder | None:
    """Whether another home's open record or claim holds `ref` (§4.4c *A claim no team made*), a record first."""
    theirs = not_mine(me, branch, now)
    rows = [(tid, r) for tid, r in records.items()] + [(lane_of(r), r) for r in jobs.values() if not r.get("closed_at")]
    for what, r in rows:
        if r.get("closed_at") or not theirs(r.get("team")):
            continue
        refs = [what, *([f"pr:{r['pr']}"] if r.get("pr") else [])]
        if not any(same_ref(ref, x, repo) for x in refs):
            continue
        team = str(r.get("team"))
        name = whose(team, me, branch, now).name or UNLISTED_WORDS
        stage = f", in {stage_words(str(r['stage']))}" if r.get("stage") else ""
        since = _clock(r.get("entered_at") or r.get("opened_at"))
        return Holder("record", f"{ref} is with {team} on {name}{stage} since {since}; {CANNOT_ASK}")
    if claim := elsewhere(me, branch, now).claim(ref, repo):
        return Holder("claim", f"{ref} is claimed on {claim.name} since {_clock(claim.at)}; {CANNOT_ASK}")
    return None


def listed_holds(doc: Mapping[str, Any] | None) -> Holds:
    """What the home's file lists now; nothing where it was taken."""
    if not doc or doc.get("taken"):
        return Holds({}, {})
    return Holds(dict(doc.get("claims") or {}), dict(doc.get("branches") or {}))


def holds_now(
    store: StageStore,
    me: str,
    branch: Branch,
    doc: Mapping[str, Any] | None,
    live: Collection[Mapping[str, Any]],
    *,
    repo: str,
    default: str,
    pushed: Collection[str] | None,
    now: datetime,
) -> Holds:
    """`live_holds` over this home's open records, but for a claim the file does not list yet which another home holds
    by now: that one is `lost`, unless it was forced (§4.4c: *the step that next writes it reads the others first*)."""
    had = listed_holds(doc)
    if not any(s.get("claims") or (s.get("branch") and s.get("branch") != default) for s in live):
        return Holds({}, {})  # nothing to list: no record is read
    records, jobs, audits = store.entries(), store.jobs(), store.audits()
    theirs = not_mine(me, branch, now)
    claims, branches = live_holds(
        live,
        repo=repo,
        records={k: r for k, r in records.items() if not theirs(r.get("team"))},
        jobs={k: r for k, r in jobs.items() if not theirs(r.get("team"))},
        audits={k: r for k, r in audits.items() if not theirs(k[0])},
        default=default,
        pushed=pushed,
        had=had.branches,
    )
    forced = {canon_ref(str(c["ref"])) for s in live for c in s.get("claims") or () if c.get("forced")}
    lost = []
    for ref, claim in list(claims.items()):
        if canon_ref(ref) in forced or any(same_ref(ref, x, repo) for x in had.claims):
            continue
        holder = held_by(ref, repo=repo, me=me, branch=branch, records=records, jobs=jobs, now=now)
        if holder is not None:
            del claims[ref]
            lost.append((claim["by"], ref, holder.words))
    return Holds(claims, branches, tuple(lost))


def claim(  # noqa: C901 — TD-3726
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    repo: str,
    ref: str,
    live: Collection[Mapping[str, Any]],
    force: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """A new claim where another home is listed (§4.4c *A claim no team made*): the others' records and claims read,
    and the claim pushed in this home's file before the command answers. `{refused}` where one holds it; `{untold}`,
    why, where the branch could not be read or written and the claim stands here alone; else `{}`, with `overridden`
    where `force` passed another home's claim. A record is never passed."""
    store.home = me.id
    now = now or datetime.now(UTC)
    if not store.has_origin():
        return {}
    for _attempt in range(CLAIM_PUSHES):
        try:
            store.ask()  # before the span, inside which origin is never asked
            with store.locked():
                branch = read(store)
                if not branch.present:
                    return {}
                if words := held_back(state, branch, repo, me.id):
                    return {"untold": words}
                if not others(branch, me.id, now):
                    return {}
                holder = held_by(
                    ref, repo=repo, me=me.id, branch=branch, records=store.entries(), jobs=store.jobs(), now=now
                )
                if holder is not None and (holder.kind == "record" or not force):
                    return {"refused": holder.words}
                doc = branch.files.get(me.id)
                if taken := untold_take_over(doc, state):
                    return {"untold": taken_words(repo, name_of(str(taken.get("by") or ""), branch.files))}
                confirm_writing(doc, state)
                holds = holds_now(
                    store, me.id, branch, doc, live,
                    repo=repo, default=gitinfo.default_branch(store.root), pushed=None, now=now,
                )  # fmt: skip
                out = {"overridden": holder.words} if holder is not None else {}
                if not any(same_ref(ref, x, repo) for x in holds.claims):
                    return out  # its record says it already
                base = home_file(me, {}) if doc is None or doc.get("taken") else bare(doc)
                write_file(
                    store,
                    me.id,
                    {**base, "claims": holds.claims},
                    state,
                    save,
                    now,
                    f"shiftlead: home {me.name} claims",
                )
                return out
        except StateMoved:
            continue
        except StateError as e:
            return {"untold": str(e)}
    return {"untold": UNTOLD_MOVED}
