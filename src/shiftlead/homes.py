"""Several homes on one repo (design §4.4c *The homes' files*, *A team belongs to one home*, TD-3956).

Each home keeps one file on the repo's `shiftlead/state` branch, `homes/<id>.json`, and writes no other home's (but for
*Take over*). The rule is one line: a team belongs to one home, and what a team holds is its home's alone. This module
holds the file's reading, the pure questions asked of the reading (whose a team is, whether the home is held back),
the homes' step and the person's acts over the files. It never changes the host agent's records itself: the step's
caller applies what it returns (`StepResult`).
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import secrets
import subprocess
import sys
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from sessionorc import gatesweep, gitinfo, yamltext
from sessionorc import ledgerboard as lb
from sessionorc import promote as promote_mod
from sessionorc.instants import instant
from shiftlead import flow3, stage_job
from shiftlead.stage_audit import lease_ref
from shiftlead.stage_fetch import pushed_branches
from shiftlead.stage_job_start import lane_of
from shiftlead.stagerecord import HOME, StageStore, StateError, StateMoved, StateRefused, stage_words
from shiftlead.statebranch import (
    DIR,
    SHARED,
    Elsewhere,
    canon_ref,
    does_shared,
    listed,
    name_of,
    others_listed,
    same_ref,
    shared_taker,
    teams_of,
)
from shiftlead.statebranch import elsewhere as _elsewhere

log = logging.getLogger(__name__)

FORMAT = 1
WAIT = timedelta(minutes=10)  # at a foreign mark (§4.4c *Two machines with one id*)
HOURLY = timedelta(hours=1)
ID_WORD = "shiftlead-home"
UNLISTED = "unlisted"
UNLISTED_WORDS = "a home that has not said it is there"

WAIT_WORDS = "checking whether another machine runs as this home: press again in ten minutes"


def held_words(name: str, repo: str) -> str:
    return f"{name} runs a newer ShiftLead on {repo}: promote this one"


def listed_words(repo: str, team: str, name: str) -> str:
    return f"{repo} already has a team {team}, on {name}: make this one under another name"


def unheard_words(repo: str, team: str) -> str:
    return (
        f"{team} has work on {repo} from a home that has not said it is there: promote that home first, "
        "or take its work over"
    )


def account_words(repo: str, name: str, theirs: str, mine: str) -> str:
    return (
        f"{repo} is worked from {name} as {theirs}, and this machine is signed in to the code host as {mine}: sign "
        "both in to one account"
    )


def differ_words(repo: str, name: str, theirs: str, mine: str) -> str:
    return (
        f"{name} works {repo} as {theirs} and this machine as {mine}, so neither works the other's pull requests: "
        "sign both in to one account"
    )


def quiet_words(repo: str, name: str, since: str, entries: int, prs: int, shared: bool) -> str:
    holds = [f"{entries} {'entry' if entries == 1 else 'entries'}"] if entries else []
    parts = [f"It holds {holds[0]}" if holds else ""]
    if prs:
        waiting = f"{prs} open pull request{'' if prs == 1 else 's'} wait{'s' if prs == 1 else ''} for its teams"
        parts = [f"{parts[0]}, and {waiting}" if parts[0] else waiting[0].upper() + waiting[1:]]
    if shared:
        parts.append("It does the repo's shared work")
    said = "".join(f" {x}." for x in parts if x)
    return f"{name} has not been heard from on {repo} since {since}.{said} Take its work over if it is not coming back."


def make_team_words(repo: str, team: str, name: str, may_start: bool) -> str:
    start = f"start a team on {repo} here first, or " if may_start else ""
    return f"{start}make one named {team}, as {name}'s is"


def which_team_words(candidates: Collection[str]) -> str:
    return f"name which of this home's teams takes what no team of the same name does: {', '.join(candidates)}"


# a press that would write `taken` out of the home's file before the step has handled it (§4.4c *A home that is gone*)
UNTOLD_WORDS = (
    "another machine took this repo's work over, and this one has not stopped its sessions yet: press again in a minute"
)


def stopped_words(repo: str, teams: Iterable[str], name: str) -> str:
    return (
        f"{repo}'s teams {', '.join(sorted(teams))} are {name}'s, so this home has stopped them. If {name} is this "
        "home's old machine, take its work over"
    )


def elsewhere_words(name: str, repo: str) -> str:
    return f"{name} promotes {repo}: press it there"


def copy_words(repo: str) -> str:
    """`aside_words` as a promote is refused with it (§4.4c *Work that belongs to no team*)."""
    return f"another machine runs as this home on {repo}: run `ao repo homes --new-id` on the copy"


def aside_words(repo: str) -> str:
    return (
        f"Another machine runs as this home on {repo}, so this one has stopped its teams there. If one of them is a "
        "copy of the other, run `ao repo homes --new-id` on the copy"
    )


def taken_words(repo: str, name: str) -> str:
    return f"{repo}'s work was taken over by {name} while this one was away: its teams there are stopped"


# -- the home's id (§4.4c *The homes' files*) --------------------------------------------------------------


def machine_id() -> str | None:
    """The machine's own id: `/etc/machine-id`, or macOS's `IOPlatformUUID`; None where it has neither."""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True, timeout=10
            ).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        for line in out.splitlines():
            if "IOPlatformUUID" in line:
                return line.split("=", 1)[-1].strip().strip('"') or None
        return None
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            got = Path(path).read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if got:
            return got
    return None


def worked_out_id(machine: str, home: Path | str) -> str:
    """Eight hex characters of a hash of the machine's id, the home's directory and a word of ShiftLead's own."""
    return hashlib.sha256(f"{machine}\n{Path(home).resolve()}\n{ID_WORD}".encode()).hexdigest()[:8]


def home_id(rec: dict[str, Any], home: Path | str) -> str:
    """This home's id: the one `--new-id` kept on the `host` record's `homes` section (`rec`), else the worked-out one,
    else, on a machine with no id of its own, a random one kept there."""
    if got := rec.get("id"):
        return str(got)
    if machine := machine_id():
        return worked_out_id(machine, home)
    rec["id"] = secrets.token_hex(4)
    return str(rec["id"])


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


def _iso(now: datetime) -> str:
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


def record_elsewhere(me: str, branch: Branch | None, now: datetime | None = None) -> Callable[[str | None], bool]:
    """Whether rule 13 reads a record of `team` (None: a job with no team) as another home's (§4.4c *Stuck work another
    home has*, 1 and 4): another listed home's team's, and one of a team no home lists, or of none, on every home but
    the one that does the shared work."""
    at = now or datetime.now(UTC)

    def ask(team: str | None) -> bool:
        if branch is None:
            return False
        if team and (got := whose(str(team), me, branch, at).kind) != NOBODY:
            return got == OTHER
        return not does_shared(branch.shared, me)

    return ask


def listed_by_none(branch: Branch | None) -> Callable[[str | None], bool]:
    """Whether no home's file lists `team`: one never started, deleted, or left by a take-over, whose audit filing
    still to be merged holds nothing back (§4.4c *A home that is gone*). With no home's file read, none is."""
    known = {t for d in branch.files.values() if not d.get("taken") for t in teams_of(d)} if branch else set()

    def ask(team: str | None) -> bool:
        return bool(team) and branch is not None and bool(branch.files) and str(team) not in known

    return ask


# -- what live sessions hold and no record says (§4.4c *A claim no team made*) -----------------------------

CLAIM_PUSHES = 6  # a claim's push, and the five times it is made again where origin refuses it for its lease
UNTOLD_MOVED = "the branch moved at every push"


def elsewhere(me: str, branch: Branch | None, now: datetime | None = None) -> Elsewhere:
    """What the other listed homes hold, from one reading of the branch; nothing where none was taken."""
    if branch is None:
        return Elsewhere()
    return _elsewhere(branch.files, branch.shared, me, now or datetime.now(UTC))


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


@dataclass(frozen=True)
class _Holds:
    """This home's file's `claims` and `branches`, and the new claims another home holds, `(session, ref, words)`."""

    claims: Mapping[str, Any]
    branches: Mapping[str, Any]
    lost: tuple[tuple[str, str, str], ...] = ()


def _kept(doc: Mapping[str, Any] | None) -> _Holds:
    """What the home's file lists now; nothing where it was taken."""
    if not doc or doc.get("taken"):
        return _Holds({}, {})
    return _Holds(dict(doc.get("claims") or {}), dict(doc.get("branches") or {}))


def _holds(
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
) -> _Holds:
    """`live_holds` over this home's open records, but for a claim the file does not list yet which another home holds
    by now: that one is `lost`, unless it was forced (§4.4c: *the step that next writes it reads the others first*)."""
    had = _kept(doc)
    if not any(s.get("claims") or (s.get("branch") and s.get("branch") != default) for s in live):
        return _Holds({}, {})  # nothing to list: no record is read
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
    return _Holds(claims, branches, tuple(lost))


def claim(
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
                holds = _holds(
                    store, me.id, branch, doc, live,
                    repo=repo, default=gitinfo.default_branch(store.root), pushed=None, now=now,
                )  # fmt: skip
                out = {"overridden": holder.words} if holder is not None else {}
                if not any(same_ref(ref, x, repo) for x in holds.claims):
                    return out  # its record says it already
                base = _file(me, {}) if doc is None or doc.get("taken") else _bare(doc)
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


def begins_here(
    me: str,
    branch: Branch | None,
    *,
    team: str = "",
    takes: bool = False,
    mine_pr: bool = True,
    now: datetime | None = None,
) -> bool:
    """Whether this home is the one that would begin work no record carries and no session holds: a decided line, or
    an open pull request (§4.4c *Stuck work another home has*, 4). `team` is the one the pull request's entry names and
    `takes` whether a session of that team could take the entry now: then the home that lists it. Everything else is
    the shared-work home's; with no `shared.json` each home's. A pull request this home's own account opened (`mine_pr`)
    leaves out the homes on another account, and is begun here where that leaves none."""
    if branch is None or not branch.shared or not branch.shared.get("home"):
        return True
    chosen = _beginner(me, branch, team, takes, now or datetime.now(UTC))
    if chosen == me:
        return True
    return mine_pr and another_account(branch.files.get(me), branch.files.get(chosen))


def _beginner(me: str, branch: Branch, team: str, takes: bool, now: datetime) -> str:
    """The id of the home rule 13's order gives work no record carries to, `shared.json` naming one."""
    if takes and team:
        want = team.casefold()
        listed_here = {me: branch.files.get(me) or {}, **others(branch, me, now)}
        for hid, doc in listed_here.items():
            if not doc.get("taken") and want in {t.casefold() for t in teams_of(doc)}:
                return hid
    return str((branch.shared or {}).get("home") or "")


def given_to(
    me: str,
    branch: Branch,
    *,
    team: str = "",
    takes: bool = False,
    carried: bool = False,
    now: datetime | None = None,
) -> str:
    """The name of the other home rule 13's order gives a pull request to, for the words a press on it is refused
    with: the home of the record that carries it (`carried`, `team` its record's), else the one that would begin the
    work (`team` its entry's, `takes` as `begins_here`)."""
    at = now or datetime.now(UTC)
    if carried:
        return press_on(team, me, branch, at)
    return name_of(_beginner(me, branch, team, takes, at), branch.files)


def another_account(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> bool:
    """Whether two home files are on another account: both read, and different, letter case aside."""
    one, two = (a or {}).get("login"), (b or {}).get("login")
    return bool(one and two) and str(one).casefold() != str(two).casefold()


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


# -- the shared work (§4.4c *Work that belongs to no team*) ------------------------------------------------

YES, NO, CHECK = "yes", "no", "check"


def shared_text(hid: str, now: datetime, by: str) -> str:
    return json.dumps({"home": hid, "at": _iso(now), "by": by}, indent=1) + "\n"


def shared_word(state: Mapping[str, Any], branch: Branch, repo: str, me: str) -> str:
    """Whether this home begins a duty of the shared work, from a reading of the branch. A home held back does none,
    whatever `shared.json` says, asked first: two machines with one id are both named there. `check`: the reading
    found a foreign mark or a higher `format`, so the homes' step is to run in the duty's place. Else yes where the
    branch or the file is absent, or it names this home."""
    if foreign_mark(branch.files.get(me), state) and not (state.get("wait") or state.get("aside")):
        return CHECK
    if higher_format(branch) or held_back(state, branch, repo, me):
        return NO
    return YES if not branch.present or does_shared(branch.shared, me) else NO


def promoter(
    *, each_home: bool, branch: Branch | None, repo: str, me: str, held: str | None
) -> tuple[str | None, str, bool]:
    """Whether this home promotes `repo` (§4.4c *The repo's file says whether each home has a live copy of its own*),
    from one reading of the branch (None: none taken) and why it is `held` back (`held_back`): `(elsewhere, refusal,
    named)`. `elsewhere` is None where this home promotes, else the other home's name ("" where it is held back),
    `refusal` the words a press is refused with, `named` whether `shared.json` names this home."""
    named = bool(branch and branch.present and (branch.shared or {}).get("home") == me)
    if each_home:
        return None, "", named
    if held:
        return "", copy_words(repo) if held == aside_words(repo) else held, named
    if branch is None or not branch.present or does_shared(branch.shared, me):
        return None, "", named
    name = shared_name(branch, me)
    return name, elsewhere_words(name, repo), named


def promoter_asked(store: StageStore, me: Me, state: Mapping[str, Any], *, repo: str) -> dict[str, Any]:
    """`promoter` over a tip asked of origin now, as a duty asks (§4.4c *A duty asks whose the work is as it begins*),
    of a repo with no `each_home`: `{elsewhere, refused, named, check}`, `check` as `shared_word`'s. A repo with no
    origin has one home. Raises `StateError` where origin cannot be asked."""
    store.home = me.id
    if not store.has_origin():
        return {"elsewhere": None, "refused": "", "named": False, "check": False}
    store.ask()
    branch = read(store)
    held = held_back(state, branch, repo, me.id)
    elsewhere, refused, named = promoter(each_home=False, branch=branch, repo=repo, me=me.id, held=held)
    check = shared_word(state, branch, repo, me.id) == CHECK
    return {"elsewhere": elsewhere, "refused": refused, "named": named, "check": check}


def _note_move(store: StageStore, me: str, branch: Branch, now: datetime) -> None:
    """The wait after a move (§4.4c *`auto` waits for one press after a move*): the mark beside `last.json`, written
    before `shared.json` is changed from another home's id to this one's. A change that writes the file does this."""
    old = str((branch.shared or {}).get("home") or "")
    if old and old != me:
        promote_mod.note_move(store.root.name, name_of(old, branch.files), now)


def ours(store: StageStore, me: str) -> bool:
    """Whether the shared work is this home's by the tip this read is over: a duty that begins with a write on the
    branch asks in that write's span, whose lease is on the tip read (§4.4c). `me` "" (no home known) is a home
    alone."""
    if not me:
        return True
    branch = read(store)
    return not branch.present or (higher_format(branch) is None and does_shared(branch.shared, me))


def shared_work(store: StageStore, me: Me, state: Mapping[str, Any], *, repo: str) -> str:
    """`shared_word` over a tip asked of origin now, whatever the held one's age (§4.4c *A duty asks whose the work is
    as it begins*). A repo with no origin has one home. Raises `StateError` where origin cannot be asked: the duty is
    then not begun."""
    store.home = me.id
    if not store.has_origin():
        return YES
    store.ask()
    return shared_word(state, read(store), repo, me.id)


# -- the homes' step (§4.4c *The homes' files*) ------------------------------------------------------------


@dataclass
class StepResult:
    """What one step leaves its caller to do. `held`: why no pass is taken on the repo (None: passes run); `stop`: the
    teams whose started mark to clear (`teamstore` `taken`); `end`: the teams whose stage, job and audit sessions to
    end; `notes`: `(fold, text)` to tell the person once; `branch` the reading taken, None where origin has none or it
    was not read; `teams`: the teams this home lists; `newer`: the words where another home's `format` is higher than
    this build knows, which a started team's page says too."""

    held: str | None = None
    stop: list[str] = field(default_factory=list)
    end: list[str] = field(default_factory=list)
    notes: list[tuple[str, str]] = field(default_factory=list)
    branch: Branch | None = None
    teams: tuple[str, ...] = ()
    refused: dict[str, str] = field(default_factory=dict)  # why each team not started here may not be, for the pages
    newer: str | None = None
    lost: tuple[tuple[str, str, str], ...] = ()  # `(session, ref, words)`: claims here that another home holds
    view: dict[str, Any] | None = None  # `view` of the reading, for the Repo page's band
    marks: dict[str, dict[str, Any]] = field(default_factory=dict)  # `held_on`, by entry id
    unread: bool = False  # `view` or `marks` could not be read, which says nothing: the pages keep their last reading


def _start_wait(state: dict[str, Any], now: datetime, seen: Any = None) -> None:
    """Begin the ten minutes. `seen` is the foreign mark in the home's file then (for a home that stands aside, the
    other machine's last): it is what began the wait, so only another is a second one, though the file still holds it
    because this home's own write did not land."""
    state["wait"] = {"since": _iso(now), **({"seen": seen} if seen else {})}
    state.pop("waited", None)


def _marks(state: dict[str, Any], branch: Branch, me: str, now: datetime) -> str:
    """Apply the reading of the home's mark to `state` (§4.4c *Two machines with one id*): `ok`, `wait` (the ten
    minutes, to be written once where `state` has no `waited`), or `aside`. A second foreign mark within the wait is
    another machine that is running: standing aside, returned `stands` once."""
    wait, aside = state.get("wait"), state.get("aside")
    doc = branch.files.get(me)
    confirm_writing(doc, state)
    seen = wait.get("seen") if isinstance(wait, Mapping) else None
    foreign = foreign_mark(doc, state) and (doc or {}).get("mark") != seen
    since = instant(wait.get("since")) if isinstance(wait, Mapping) else None
    over = since is not None and now - since >= WAIT
    if foreign:
        if wait and not over:
            if not aside:
                state["aside"] = {"since": _iso(now)}
                state.pop("wait", None)
                state.pop("waited", None)
                return "stands"
            state.pop("wait", None)  # a Start's ten minutes found the other still running
            state.pop("waited", None)
            return "aside"
        if aside:  # read after the ten minutes: the other still runs, and a Start begins them again
            state.pop("wait", None)
            state.pop("waited", None)
            return "aside"
        _start_wait(state, now, (doc or {}).get("mark"))
        return "wait"
    if wait and not over:
        return "aside" if aside else "wait"
    state.pop("wait", None)
    state.pop("waited", None)
    if wait:
        state.pop("aside", None)  # a Start's ten minutes passed clean
        if seen and doc and doc.get("mark") == seen:
            state["mark"] = seen  # that mark is the last word on the file, and begins no second wait
        return "ok"
    return "aside" if aside else "ok"


def _entry(doc: Any) -> dict[str, Any]:
    return dict(doc) if isinstance(doc, Mapping) else {}


def _team_entry(mark: Any, kept: Any, now: datetime, *, keep: bool = False) -> dict[str, Any]:
    """A listed team's `{started}` or `{stopped}`: the `host` record's mark, else stopped, from when the file first
    said so, else from now (§4.4c *The homes' files*). `keep`: the settings cannot be read, so a kept `started` stands.
    """
    rec = mark if isinstance(mark, Mapping) else {}
    if isinstance(started := rec.get("started"), Mapping):
        return {"started": str(started.get("since") or _iso(now))}
    if isinstance(stopped := rec.get("stopped"), Mapping):
        return {"stopped": str(stopped.get("at") or _iso(now))}
    had = _entry(kept)
    return had if had and (keep or "started" not in had) else {"stopped": _iso(now)}


def _marked(mark: Any) -> str:
    if not isinstance(mark, Mapping):
        return ""
    if isinstance(mark.get("started"), Mapping):
        return "started"
    return "stopped" if isinstance(mark.get("stopped"), Mapping) else ""


def _file(me: Me, teams: Mapping[str, Any], holds: _Holds | None = None) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "name": me.name,
        "teams": dict(sorted(teams.items())),
        **({"login": me.login} if me.login else {}),
        "claims": dict(sorted(holds.claims.items())) if holds else {},
        "branches": dict(sorted(holds.branches.items())) if holds else {},
    }


def _bare(doc: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in ("seen", "mark")}


def _path(hid: str) -> str:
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
    text = json.dumps({**doc, "seen": _iso(now), "mark": mark}, indent=1) + "\n"
    store.write({**(also or {}), _path(hid): text}, message, again=again)
    state["mark"] = mark
    state["wrote"] = _iso(now)
    state.pop("refused", None)
    save()


def step(
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    repo: str,
    marks: Mapping[str, Any] | None,
    set_up: Collection[str] | None,
    now: datetime | None = None,
    first: bool = False,
    live: Collection[Mapping[str, Any]] | None = None,
    rows: Collection[Mapping[str, Any]] = (),
    entries: Collection[Mapping[str, Any]] = (),
) -> StepResult:
    """`_step` and, for the pages, why each of `set_up`'s teams that is not started may not be, and a newer home's words
    (`newer`), which a started team's page says. A read that fails there leaves the step's result standing."""
    out = _step(store, me, state, save, repo=repo, marks=marks, set_up=set_up, now=now, first=first, live=live)
    if out.branch is not None and not out.held:
        try:
            _tell(out, store, me, state, save, repo, now or datetime.now(UTC), live or (), rows, entries)
        except StateError:  # told at a later pass; what the step decided stands
            log.warning("what to tell of the other homes of %s could not be read", repo, exc_info=True)
    if out.branch is not None:
        try:
            with store.reading():
                out.view = view(store, me, state, repo=repo, set_up=set_up, now=now)
                out.marks = held_on(store, me.id, out.branch, now or datetime.now(UTC))
        except StateError:
            out.view, out.unread = None, True
            log.warning("what the other homes of %s hold could not be read", repo, exc_info=True)
    newer = higher_format(out.branch) if out.branch is not None else None
    out.newer = held_words(newer, repo) if newer else None
    try:
        for team in sorted(set_up or ()):
            if out.newer:
                out.refused[team] = out.newer
            elif _marked((marks or {}).get(team)) != "started" and (
                words := start_refusal(store, me, state, team=team, repo=repo, marks=marks, now=now)
            ):
                out.refused[team] = words
    except StateError:  # a page draws **Start** enabled and the press says why
        log.warning("why a team of %s may not start could not be read", repo, exc_info=True)
    return out


def _step(
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    repo: str,
    marks: Mapping[str, Any] | None,
    set_up: Collection[str] | None,
    now: datetime | None,
    first: bool,
    live: Collection[Mapping[str, Any]] | None,
) -> StepResult:
    """The homes' step of one repo: reads the home's file and every other's, settles the list and writes. `marks` is the
    `host` record's teams, `set_up` the teams this home's settings put on the repo (None: the settings cannot be read,
    so no team joins the list), `first` the step's first run since the host agent started, `live` the repo's live
    sessions (`live_holds`), None where the caller reads none, so the file's claims and branches stand. A read that
    fails raises `StateError`."""
    store.home = me.id
    now = now or datetime.now(UTC)
    out = StepResult()
    if not store.has_origin():
        return out
    before = (bool(state.get("wait")), bool(state.get("aside")))
    default, pushed = "", frozenset[str]()
    if live is not None:  # origin is asked for its branches before the span, and only where a session stands on one
        default = gitinfo.default_branch(store.root)
        if any(s.get("branch") and s.get("branch") != default for s in live):
            pushed = pushed_branches(store.root)
    with store.locked():
        branch = read(store)
        if not branch.present:
            out.held = held_back(state, branch, repo, me.id)
            return out
        out.branch = branch
        doc = branch.files.get(me.id)
        if doc and (taken := doc.get("taken")) and isinstance(taken, Mapping):
            if set_up is None and state.get("told_taken") != _taken_key(taken):
                # which teams to stop is in the settings: no act, and the file left as it is, until they can be read
                out.held = taken_words(repo, name_of(str(taken.get("by") or ""), branch.files))
                return out
            doc = _taken(out, state, branch, repo, taken, marks, set_up, doc)
            save()  # told before the push, so a push that fails tells and ends nothing a second time
            # the caller clears these marks: settled as stopped, so the person is not told a second time
            marks = {**(marks or {}), **{t: {"stopped": {}} for t in out.stop}}
        if name := higher_format(branch):
            out.held = held_words(name, repo)
            out.teams = tuple(teams_of(doc))
            save()
            return out
        read_as = _marks(state, Branch({**branch.files, **({me.id: doc} if doc else {})}, branch.shared), me.id, now)
        if read_as == "stands":
            out.held = aside_words(repo)
            on_repo = set(set_up or ()) | set(teams_of(doc))
            out.stop = sorted(t for t in on_repo if _marked((marks or {}).get(t)) == "started")
            out.end = sorted(on_repo)
            out.notes.append((f"homes-aside:{repo}", aside_words(repo)))
            save()
            return out
        if read_as == "aside":
            out.held = aside_words(repo)
            out.teams = tuple(teams_of(doc))
            if before != (bool(state.get("wait")), bool(state.get("aside"))):
                save()
            return out
        if read_as == "wait":
            out.held = WAIT_WORDS
            out.teams = tuple(teams_of(doc))
            save()
            if not state.get("waited"):
                state["waited"] = True
                try:
                    write_file(
                        store, me.id, _bare(doc or _file(me, {})), state, save, now, f"shiftlead: home {me.name} checks"
                    )
                except StateError:  # written again at the next pass; what the step decided stands
                    log.warning("the home file of %s was not written; tried again next pass", repo, exc_info=True)
                    state.pop("waited", None)
                    save()
            return out
        if before != (bool(state.get("wait")), bool(state.get("aside"))):
            save()  # the wait, or the standing aside, ended
        holds = (
            _kept(doc)
            if live is None
            else _holds(store, me.id, branch, doc, live, repo=repo, default=default, pushed=pushed, now=now)
        )
        out.lost = holds.lost
        _settle(out, store, me, state, save, branch, doc, repo, marks, set_up, now, first, holds)
    return out


def untold_take_over(doc: Mapping[str, Any] | None, state: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The home's file's `taken` where the step has not handled it, else None. A write of the file now would take it
    off before the step has ended the sessions it must (§4.4c *A home that is gone*)."""
    taken = (doc or {}).get("taken")
    if isinstance(taken, Mapping) and state.get("told_taken") != _taken_key(taken):
        return taken
    return None


def _taken_key(taken: Mapping[str, Any]) -> str:
    return f"{taken.get('by')}@{taken.get('at')}"


def _taken(
    out: StepResult,
    state: dict[str, Any],
    branch: Branch,
    repo: str,
    taken: Mapping[str, Any],
    marks: Mapping[str, Any] | None,
    set_up: Collection[str] | None,
    doc: Mapping[str, Any],
) -> Mapping[str, Any]:
    """The home finds its own file taken: it stops the teams it is set up with, ends their sessions and tells its
    person once. The file returned is read as holding no team, so its next write takes `taken` off."""
    key = _taken_key(taken)
    if state.get("told_taken") != key:
        teams = sorted(set(set_up or ()))
        out.stop = [t for t in teams if _marked((marks or {}).get(t)) == "started"]
        out.end = teams
        by = str(taken.get("by") or "")
        if teams:
            out.notes.append((f"homes-taken:{repo}", taken_words(repo, name_of(by, branch.files))))
        state["told_taken"] = key
    state.pop("mark", None)
    state.pop("writing", None)
    return doc


def _settle(
    out: StepResult,
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    branch: Branch,
    doc: Mapping[str, Any] | None,
    repo: str,
    marks: Mapping[str, Any] | None,
    set_up: Collection[str] | None,
    now: datetime,
    first: bool,
    holds: _Holds,
) -> None:
    marks = marks or {}
    was_taken = bool(doc and doc.get("taken"))
    theirs = others(branch, me.id, now)
    their_teams = {t: name_of(h, branch.files) for h, d in sorted(theirs.items()) for t in teams_of(d)}
    mine = {} if was_taken else teams_of(doc)
    stopped: dict[str, str] = {}
    for team in sorted(set_up or ()):
        how = _marked(marks.get(team))
        if how == "started" and team in their_teams:
            stopped[team] = their_teams[team]
        elif how and team not in mine and team not in their_teams:
            mine[team] = _team_entry(marks.get(team), None, now)
    for team, kept in list(mine.items()):
        mark = marks.get(team) if set_up is None or team in set_up else None
        mine[team] = _team_entry(mark, kept, now, keep=set_up is None)
    if stopped:
        out.stop = sorted(stopped)
        by: dict[str, list[str]] = {}
        for team, name in stopped.items():
            by.setdefault(name, []).append(team)
        for name, teams in sorted(by.items()):
            out.notes.append((f"homes-listed:{repo}:{name}", stopped_words(repo, teams, name)))
    out.teams = tuple(sorted(mine))
    taking = shared_taker(branch.files, branch.shared, me.id, mine, now)
    named = bool(taking) or (branch.shared or {}).get("home") == me.id
    wanted = _file(me, mine, holds) if mine or holds.claims or holds.branches or named else None
    wrote = instant(state.get("wrote"))
    refused = instant(state.get("refused"))
    if refused is not None and now - refused < HOURLY:
        return
    changed = was_taken or (wanted is not None and (doc is None or _bare(doc) != wanted))
    due = first or wrote is None or now - wrote >= HOURLY
    try:
        if wanted is None:
            if doc is not None:
                store.write({_path(me.id): None}, f"shiftlead: home {me.name} has nothing to list")
                state.pop("mark", None)
                state.pop("writing", None)
                save()
        elif changed or due or taking:
            # only the hourly `seen` rests on nothing the other homes hold; a change of the list, or of who does the
            # shared work, does
            also = {SHARED: shared_text(me.id, now, "start" if taking == "first" else "pass")} if taking else None
            if taking:
                _note_move(store, me.id, branch, now)
            again = not changed and not taking
            write_file(store, me.id, wanted, state, save, now, f"shiftlead: home {me.name}", also, again=again)
    except StateMoved:
        log.info("the home file of %s moved under its step; chosen again next pass", repo)
    except StateRefused:  # no right to push: tried again an hour later, and holds nothing else back
        state["refused"] = _iso(now)
        save()
    except StateError:  # origin away between the read and the push: what the step decided stands (§4.4c)
        log.warning("the home file of %s was not written; tried again next pass", repo, exc_info=True)


# -- what the person is told of another home (§4.4c *One account on the code host*, *A home that is gone*) ------

QUIET_HOME = timedelta(hours=24)  # a home unheard from this long, with something waiting for it, is told of once


def _tell(
    out: StepResult,
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    repo: str,
    now: datetime,
    live: Collection[Mapping[str, Any]],
    rows: Collection[Mapping[str, Any]],
    entries: Collection[Mapping[str, Any]],
) -> None:
    """The notes of one step: an account that differs from this home's, once until it changes, which stops nothing;
    and a quiet home with something waiting for it, once a spell. What was told is kept in `state`."""
    branch = out.branch
    assert branch is not None
    theirs = others(branch, me.id, now)
    told = dict(state.get("accounts") or {})
    quiet = dict(state.get("quiet") or {})
    mine_login = me.login
    for hid, doc in sorted(theirs.items()):
        name = name_of(hid, branch.files)
        login = doc.get("login")
        if mine_login and login and str(mine_login).casefold() == str(login).casefold():
            told.pop(hid, None)
        elif out.teams and teams_of(doc) and another_account({"login": mine_login}, doc):
            pair = f"{str(mine_login).casefold()}|{str(login).casefold()}"
            if told.get(hid) != pair:
                out.notes.append((f"homes-account:{repo}:{hid}", differ_words(repo, name, str(login), str(mine_login))))
                told[hid] = pair
        seen = instant(doc.get("seen"))
        if seen is None or now - seen < QUIET_HOME:
            quiet.pop(hid, None)
            continue
        if quiet.get(hid):
            continue
        open_entries = {k: r for k, r in store.entries().items() if not r.get("closed_at")}
        open_jobs = [r for r in store.jobs().values() if not r.get("closed_at")]
        held = sum(1 for r in open_entries.values() if r.get("team") in teams_of(doc))
        jobs = any(r.get("team") in teams_of(doc) for r in open_jobs)  # a reason to tell, and no entry
        prs = _waiting_for(doc, repo, me, branch, now, open_entries, open_jobs, live, rows, entries)
        shared = (branch.shared or {}).get("home") == hid
        if held or jobs or prs or shared:
            since = seen.astimezone().strftime("%Y-%m-%d %H:%M")
            out.notes.append((f"homes-quiet:{repo}:{hid}", quiet_words(repo, name, since, held, prs, shared)))
            quiet[hid] = True
    for key, got in (("accounts", told), ("quiet", quiet)):
        if got != (state.get(key) or {}):
            if got:
                state[key] = got
            else:
                state.pop(key, None)
            save()


def _waiting_for(
    doc: Mapping[str, Any],
    repo: str,
    me: Me,
    branch: Branch,
    now: datetime,
    records: Mapping[str, Mapping[str, Any]],
    jobs: Collection[Mapping[str, Any]],
    live: Collection[Mapping[str, Any]],
    rows: Collection[Mapping[str, Any]],
    entries: Collection[Mapping[str, Any]],
) -> int:
    """How many open pull requests, no draft, that no record carries and nobody holds are the home `doc`'s to begin,
    by the team their entry names, as rule 13 gives it away from this home (§4.4c *Stuck work another home has*, 4)."""
    from shiftlead.stage_job_tick import (  # its module imports the stage pass, which imports this one
        begins_pr,
        pr_teams,
    )

    teams = pr_teams(entries, records, rows, repo)
    begins = functools.partial(begins_here, me.id, branch, now=now)
    theirs = {t.casefold() for t in teams_of(doc)}
    carried = stage_job.carried_prs([*records.values(), *jobs], rows)
    there = elsewhere(me.id, branch, now)
    here = {s.get("branch") for s in live if s.get("branch")}
    held = [str(c["ref"]) for s in live for c in s.get("claims") or ()]
    n = 0
    for row in rows:
        number = row.get("number")
        if row.get("state") != "open" or row.get("draft") or number in carried:
            continue
        if row.get("branch") in here or there.holds_pr(row, repo):
            continue
        if any(same_ref(f"pr:{number}", x, repo) for x in held):
            continue
        team, takes = teams.get(number, ("", False)) if isinstance(number, int) else ("", False)
        n += bool(takes and team.casefold() in theirs and not begins_pr(int(number), begins, teams, rows))
    return n


# -- a Start, a Delete and the person's acts --------------------------------------------------------------


def _open_of(store: StageStore, team: str) -> bool:
    records = [*store.entries().values(), *store.jobs().values()]
    return any(r.get("team") == team and not r.get("closed_at") for r in records)


def start_refusal(
    store: StageStore,
    me: Me,
    state: Mapping[str, Any],
    *,
    team: str,
    repo: str,
    marks: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> str | None:
    """Why this team's Start is refused here, in the design's words, or None. Writes nothing: the pages' and the
    act's one answer. A home that only stands aside is not refused, since the press begins its ten minutes."""
    now = now or datetime.now(UTC)
    if not store.has_origin():
        return None
    with store.reading():
        branch = read(store)
        if not branch.present:
            return None
        if name := higher_format(branch):
            return held_words(name, repo)
        if state.get("wait") or (foreign_mark(branch.files.get(me.id), state) and not state.get("aside")):
            return WAIT_WORDS
        if state.get("aside"):
            return None
        theirs = others(branch, me.id, now)
        for hid, doc in sorted(theirs.items()):
            if team in teams_of(doc):
                return listed_words(repo, team, name_of(hid, branch.files))
        for hid, doc in sorted(theirs.items()):
            if teams_of(doc) and another_account({"login": me.login}, doc):
                return account_words(repo, name_of(hid, branch.files), str(doc.get("login")), str(me.login))
        mine = team in teams_of(branch.files.get(me.id))
        known = any(team in teams_of(d) for d in branch.files.values() if not d.get("taken"))
        if not mine and not known and not _marked((marks or {}).get(team)) and _open_of(store, team):
            return unheard_words(repo, team)
    return None


def start(
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    team: str,
    repo: str,
    marks: Mapping[str, Any] | None,
    person: bool = False,
    now: datetime | None = None,
) -> str | None:
    """A Start, the person's or the schedule's, before the started mark is set: the team listed in the same span of the
    lock that read the other files, so of two Starts of one name one push lands and the other is chosen again and
    refused. The refusal's words, or None where the team may start. Only the person's (`person`) begins the ten minutes
    on a home that stands aside; the schedule's writes nothing there. Raises `StateError` where the branch cannot be
    read or written."""
    store.home = me.id
    now = now or datetime.now(UTC)
    if not store.has_origin():
        return None
    if state.get("aside") and not person:
        return aside_words(repo)
    for attempt in (1, 2, 3):
        try:
            store.ask()  # before the span, inside which origin is never asked
            with store.locked():
                store.ensure_branch()
                branch = read(store)
                if untold_take_over(branch.files.get(me.id), state):
                    return UNTOLD_WORDS
                confirm_writing(branch.files.get(me.id), state)
                if foreign_mark(branch.files.get(me.id), state) and not state.get("aside") and not state.get("wait"):
                    _start_wait(state, now, branch.files[me.id].get("mark"))
                    save()
                if state.get("aside") and not state.get("wait") and not higher_format(branch):
                    # the press begins the ten minutes, standing aside still
                    _start_wait(state, now, (branch.files.get(me.id) or {}).get("mark"))
                    state["waited"] = True
                    save()
                    return WAIT_WORDS
                if refusal := start_refusal(store, me, state, team=team, repo=repo, marks=marks, now=now):
                    return refusal
                doc = branch.files.get(me.id)
                mine = {} if doc is None or doc.get("taken") else teams_of(doc)
                new = team not in mine
                mine[team] = {"started": _iso(now)}
                also: dict[str, str | None] = {}
                copy = f"flows/{store._named('team', team)}.yml"
                # a copy left under the name by a team no home lists; a team marked here ran it, so keeps it
                known = any(team in teams_of(d) for d in branch.files.values() if not d.get("taken"))
                if new and not known and not _marked((marks or {}).get(team)) and store.flow(team) is not None:
                    also[copy] = None
                if branch.shared is None:  # the first home to list a team does the shared work, in this commit
                    also[SHARED] = shared_text(me.id, now, "start")
                write_file(
                    store, me.id, _file(me, mine, _kept(doc)), state, save, now, f"shiftlead: {team} listed", also
                )
                return None
        except StateMoved:
            if attempt == 3:
                raise
    return None


def delete_team(
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    team: str,
    now: datetime | None = None,
) -> None:
    """**Delete**'s write (§4.4c *Delete leaves no job behind under the name*): one commit removing the team's copy of
    its flow and its name from this home's list, and letting go of its open job records. A team that is another's or
    nobody's touches nothing on the branch. A home held back from the repo writes nothing: `StateError`, in the
    words."""
    store.home = me.id
    now = now or datetime.now(UTC)
    with store.locked():
        branch = read(store)
        if not branch.present or whose(team, me.id, branch, now).kind != MINE:
            return
        confirm_writing(branch.files.get(me.id), state)
        if words := held_back(state, branch, store.root.name, me.id):
            raise StateError(words)
        changes: dict[str, str | None] = {}
        if store.flow(team) is not None:
            changes[f"flows/{store._named('team', team)}.yml"] = None
        for key, record in store.jobs().items():
            if record.get("team") != team or record.get("closed_at"):
                continue
            job = {**stage_job.moved(record, None), "merging": None}  # a merge under way is started over
            job.pop("holder", None)  # nothing of the team is live: the job pass offers it again
            if job.get("waits") == "merging":
                job["waits"] = None
            changes[store._job_path(key)] = json.dumps(job, indent=1) + "\n"
        doc = branch.files.get(me.id)
        mine = teams_of(doc)
        if doc and not doc.get("taken") and team in mine:
            del mine[team]
            if mine or doc.get("claims") or doc.get("branches") or (branch.shared or {}).get("home") == me.id:
                write_file(
                    store, me.id, {**_bare(doc), "teams": mine}, state, save, now, f"shiftlead: {team} deleted", changes
                )
                return
            changes[_path(me.id)] = None
            state.pop("mark", None)
            state.pop("writing", None)
        if changes:
            store.write(changes, f"shiftlead: {team} deleted")
            save()


@dataclass(frozen=True)
class _Plan:
    """What a take-over would move: from which home (`source`, None for `unlisted`), its teams, the ones gained under
    their own names, the rest, and the team of this home the rest's open records go to ("" where they have none)."""

    source: str | None
    who: str
    teams: tuple[str, ...]
    gained: tuple[str, ...]
    rest: tuple[str, ...]
    to: str
    candidates: tuple[str, ...]


def _plan(
    branch: Branch,
    me: Me,
    state: Mapping[str, Any],
    records: Mapping[str, Mapping[str, Any]],
    jobs: Mapping[str, Mapping[str, Any]],
    *,
    name: str,
    repo: str,
    set_up: Collection[str],
    to: str,
    now: datetime,
) -> _Plan | dict[str, str]:
    """The two ways a take-over goes (§4.4c *A home that is gone*), or `{refused}` in its words."""
    if not branch.present:
        return {"refused": f"{repo} has no shiftlead/state branch, so no other home works it"}
    if reason := held_back(state, branch, repo, me.id):
        return {"refused": reason}
    if untold_take_over(branch.files.get(me.id), state):
        return {"refused": UNTOLD_WORDS}
    open_records = [r for r in [*records.values(), *jobs.values()] if not r.get("closed_at")]
    source: str | None = None
    if name == UNLISTED:
        known = {t for d in branch.files.values() if not d.get("taken") for t in teams_of(d)}
        teams = sorted({str(r["team"]) for r in open_records if r.get("team") and r["team"] not in known})
        if not teams:
            return {"refused": f"{repo} holds no open record of a team no home lists"}
        who = UNLISTED_WORDS
    else:
        theirs = others(branch, me.id, now)
        found = [h for h in theirs if name in (name_of(h, branch.files), str(theirs[h].get("name")), h)]
        if len(found) != 1:
            have = ", ".join(sorted(name_of(h, branch.files) for h in theirs)) or "none"
            return {"refused": f"{repo} has no one other home named {name}: it lists {have}"}
        source = found[0]
        teams = sorted(teams_of(theirs[source]))
        who = name_of(source, branch.files)
    doc = branch.files.get(me.id)
    mine = {} if doc is None or doc.get("taken") else teams_of(doc)
    gained = tuple(t for t in teams if t in set_up)
    rest = tuple(t for t in teams if t not in set_up)
    candidates = tuple(sorted({*mine, *gained}))
    stranded = sorted({str(r["team"]) for r in open_records if r.get("team") in rest})
    if to and to not in candidates:
        have = ", ".join(candidates) or "none"
        return {"refused": f"{to} is no team of this home's on {repo}: it has {have}"}
    if stranded and not candidates:
        may_start = not (source and another_account({"login": me.login}, branch.files[source]))
        return {"refused": make_team_words(repo, stranded[0], who, may_start)}
    if stranded and not to:
        if len(candidates) > 1:
            return {"refused": which_team_words(candidates)}
        to = candidates[0]
    return _Plan(source, who, tuple(teams), gained, rest, to if stranded else "", candidates)


def _moving(plan: _Plan, record: Mapping[str, Any]) -> bool:
    return not record.get("closed_at") and record.get("team") in plan.teams


def take_over(
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    name: str,
    repo: str,
    set_up: Collection[str],
    to: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """`ao repo homes <repo> --take-over <name>` (§4.4c *A home that is gone*): each of the other home's teams goes to
    this home's team of the same name, the rest to `to`. `name` is a listed home's, or `unlisted` for the open records
    of teams no home lists. `{refused}` in its words where it cannot; else `{teams, entries, jobs, to, ...}`."""
    store.home = me.id
    now = now or datetime.now(UTC)
    store.ask()  # before the span, inside which origin is never asked
    with store.locked():
        branch = read(store)
        confirm_writing(branch.files.get(me.id), state)
        records, jobs = (store.entries(), store.jobs()) if branch.present else ({}, {})
        plan = _plan(branch, me, state, records, jobs, name=name, repo=repo, set_up=set_up, to=to, now=now)
        if isinstance(plan, dict):
            return plan
        changes: dict[str, str | None] = {}
        moved: dict[str, int] = {"entries": 0, "jobs": 0}
        for kind, got, path in (("entries", records, store._entry_path), ("jobs", jobs, store._job_path)):
            for key, record in got.items():
                if not _moving(plan, record):
                    continue
                new = {**record, "offers": 0}
                new.pop("holder", None)
                if record.get("team") in plan.rest:
                    new["team"] = plan.to
                row = {
                    "from": record.get("stage"),
                    "to": record.get("stage"),
                    "outcome": "ended",
                    "by": HOME,
                    "reason": f"taken over from {plan.who}",
                    "at": _iso(now),
                }
                new["history"] = [*(record.get("history") or []), row]
                changes[path(key)] = json.dumps(new, indent=1) + "\n"
                moved[kind] += 1
        doc = branch.files.get(me.id)
        mine = {} if doc is None or doc.get("taken") else teams_of(doc)
        for team in plan.gained:
            mine.setdefault(team, {"stopped": _iso(now)})
        shared = False
        if plan.source is not None:
            if branch.shared and branch.shared.get("home") == plan.source:
                _note_move(store, me.id, branch, now)
                changes[SHARED] = shared_text(me.id, now, "take-over")
                shared = True
            gone = {"name": branch.files[plan.source].get("name"), "taken": {"by": me.id, "at": _iso(now)}}
            changes[_path(plan.source)] = json.dumps(gone, indent=1) + "\n"
        write_file(
            store, me.id, _file(me, mine, _kept(doc)), state, save, now, f"shiftlead: taken over from {plan.who}",
            changes,
        )  # fmt: skip
        return {
            "teams": list(plan.teams),
            **moved,
            "to": plan.to,
            "rest": list(plan.rest),
            "shared": shared,
            "from": plan.who,
        }


RUNNING = timedelta(hours=2)  # a home seen this lately is said to be running before a take-over writes


def take_over_preview(
    store: StageStore,
    me: Me,
    state: Mapping[str, Any],
    *,
    name: str,
    repo: str,
    set_up: Collection[str],
    to: str = "",
    rows: Collection[Mapping[str, Any]] = (),
    now: datetime | None = None,
) -> dict[str, Any]:
    """What a take-over's second press says before it writes (§4.4c *A home that is gone*): `{refused}`, with
    `candidates` where a team is to be picked, else `{lines, entries, jobs, teams, to}`."""
    store.home = me.id
    now = now or datetime.now(UTC)
    store.ask()
    with store.reading():
        branch = read(store)
        records, jobs = (store.entries(), store.jobs()) if branch.present else ({}, {})
        plan = _plan(branch, me, state, records, jobs, name=name, repo=repo, set_up=set_up, to=to, now=now)
        if isinstance(plan, dict):
            doc = branch.files.get(me.id) if branch.present else None
            mine = {} if doc is None or doc.get("taken") else teams_of(doc)
            theirs = others(branch, me.id, now) if branch.present else {}
            got = [h for h in theirs if name in (name_of(h, branch.files), str(theirs[h].get("name")), h)]
            gained = [t for h in got for t in teams_of(theirs[h]) if t in set_up]
            asks = plan["refused"] == which_team_words(tuple(sorted({*mine, *gained})))
            return {**plan, **({"candidates": sorted({*mine, *gained})} if asks else {})}
        entries = sum(1 for r in records.values() if _moving(plan, r))
        njobs = sum(1 for r in jobs.values() if _moving(plan, r))
    lines = []
    source = branch.files.get(plan.source) if plan.source else None
    seen = instant(source.get("seen")) if source else None
    if seen is not None and now - seen < RUNNING:
        lines.append(f"{plan.who} is running: it was heard from {age_words(now - seen)} ago.")
    count = f"{entries} {'entry' if entries == 1 else 'entries'} and {njobs} {'job' if njobs == 1 else 'jobs'}"
    lines.append(f"{count} move to this home. Work not pushed by the sessions of {plan.who} is left behind.")
    if plan.to:
        lines.append(f"What no team of the same name takes ({', '.join(plan.rest)}) goes to {plan.to}.")
    if source and another_account({"login": me.login}, source):
        login = str(source.get("login")).casefold()
        nums = sorted(
            int(r["number"])
            for r in rows
            if r.get("state") == "open" and str(r.get("author") or "").casefold() == login
        )
        if nums:
            listed_ = ", ".join(f"#{n}" for n in nums)
            one = len(nums) == 1
            lines.append(
                f"{len(nums)} open pull request{'' if one else 's'} of {source.get('login')}, another account, "
                f"({listed_}) {'waits' if one else 'wait'}, with {'its entry' if one else 'their entries'}, until you "
                "hand each over."
            )
    return {"lines": lines, "entries": entries, "jobs": njobs, "teams": list(plan.teams), "to": plan.to}


def age_words(gap: timedelta) -> str:
    """A short age: *30 min*, *5 h*, *3 d*."""
    mins = max(0, int(gap.total_seconds() // 60))
    return f"{mins} min" if mins < 60 else f"{mins // 60} h" if mins < 2880 else f"{mins // 1440} d"


def held_on(store: StageStore, me: str, branch: Branch, now: datetime) -> dict[str, dict[str, Any]]:
    """The entries another home holds, as the pages draw them in progress (§4.4c *On the pages*): one with an open
    record of another listed home's team reads *at <stage> on <name>*, one a session there has claimed *claimed on
    <name>*. No session is named: there is none here to open."""
    out: dict[str, dict[str, Any]] = {}
    for claim_ in elsewhere(me, branch, now).claims:
        if not canon_ref(claim_.ref).startswith(("pr:", "board:")):
            out[claim_.ref] = {"by": "home", "on": claim_.name, "why": f"claimed on {claim_.name}"}
    for tid, record in store.entries().items():
        if record.get("closed_at"):
            continue
        theirs = whose(str(record.get("team") or ""), me, branch, now)
        if theirs.kind == OTHER:
            stage = stage_words(str(record.get("stage") or ""))
            out[tid] = {"by": "home", "on": theirs.name, "why": f"at {stage} on {theirs.name}"}
    return out


def share_blocked(branch: Branch, me: str, state: Mapping[str, Any], repo: str, now: datetime) -> str | None:
    """Why **Do the shared work here** is refused on this home, or None (§4.4c *A home that is gone*): a home held back
    from the repo, or with no started team there."""
    if reason := held_back(state, branch, repo, me):
        return reason
    doc = branch.files.get(me)
    teams = {} if doc is None or doc.get("taken") else teams_of(doc)
    if not any(isinstance(e, Mapping) and "started" in e for e in teams.values()):
        return f"start a team on {repo} here first"
    return None


def shared_here(
    store: StageStore,
    me: Me,
    state: dict[str, Any],
    save: Callable[[], None],
    *,
    repo: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """**Do the shared work here**, the person's: `shared.json` names this home. `{refused}` or `{change}`."""
    store.home = me.id
    now = now or datetime.now(UTC)
    store.ask()
    with store.locked():
        branch = read(store)
        if not branch.present:
            return {"refused": f"{repo} has no shiftlead/state branch, so no other home works it"}
        confirm_writing(branch.files.get(me.id), state)
        if reason := share_blocked(branch, me.id, state, repo, now):
            return {"refused": reason}
        if (branch.shared or {}).get("home") == me.id:
            return {"refused": f"this home does the shared work of {repo} already"}
        _note_move(store, me.id, branch, now)
        doc = branch.files[me.id]
        write_file(
            store, me.id, _bare(doc), state, save, now, f"shiftlead: {me.name} does the shared work",
            {SHARED: shared_text(me.id, now, "press")},
        )  # fmt: skip
        return {"change": f"this home does the shared work of {repo} now"}


def view(
    store: StageStore,
    me: Me,
    state: Mapping[str, Any],
    *,
    repo: str,
    set_up: Collection[str] | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """`ao repo homes`: each home this one knows of, this one first, with its teams, the open entries it holds and its
    account; the open records of teams no home lists; and why this home stands aside or is held back."""
    store.home = me.id
    now = now or datetime.now(UTC)
    branch = read(store) if store.has_origin() else Branch(present=False)
    records = [r for r in store.entries().values() if not r.get("closed_at")] if branch.present else []
    jobs = [r for r in store.jobs().values() if not r.get("closed_at")] if branch.present else []
    homes = []
    theirs = others(branch, me.id, now)
    ids = [me.id, *sorted(theirs, key=lambda h: name_of(h, branch.files))]
    logins = {
        str(d.get("login")).casefold()
        for h, d in branch.files.items()
        if (h == me.id or h in theirs) and teams_of(d) and d.get("login")
    }
    for hid in ids:
        doc = branch.files.get(hid) or {}
        teams = {} if doc.get("taken") else teams_of(doc)
        homes.append(
            {
                "id": hid,
                "name": name_of(hid, branch.files) if doc else me.name,
                "this": hid == me.id,
                "listed": bool(doc) and not doc.get("taken"),
                "seen": doc.get("seen"),
                "teams": {t: "started" if "started" in _entry(v) else "stopped" for t, v in sorted(teams.items())},
                "entries": sum(1 for r in records if r.get("team") in teams),
                "login": doc.get("login"),
                "shared": (branch.shared or {}).get("home") == hid,
                "not_set_up": sorted(t for t in teams if hid == me.id and set_up is not None and t not in set_up),
                **({"ago": age_words(now - at)} if hid != me.id and (at := instant(doc.get("seen"))) else {}),
                **(
                    {"not_set_up_entries": {t: sum(1 for r in records if r.get("team") == t) for t in missing}}
                    if hid == me.id and set_up is not None and (missing := sorted(t for t in teams if t not in set_up))
                    else {}
                ),
            }
        )
    known = {t for d in branch.files.values() if not d.get("taken") for t in teams_of(d)}
    unlisted = sorted({str(r["team"]) for r in [*records, *jobs] if r.get("team") and r["team"] not in known})
    out: dict[str, Any] = {"repo": repo, "homes": homes, "unlisted": unlisted}
    if unlisted:
        out["unlisted_entries"] = sum(1 for r in records if r.get("team") in unlisted)
    if len(logins) > 1:
        out["accounts_differ"] = True
    if branch.present and (branch.shared or {}).get("home") != me.id:
        out["share_blocked"] = share_blocked(branch, me.id, state, repo, now) or ""
    for name in [*(h["id"] for h in homes if not h["this"]), *([UNLISTED] if unlisted else [])]:
        plan = _plan(
            branch, me, state, {str(i): r for i, r in enumerate(records)},
            {str(i): r for i, r in enumerate(jobs)}, name=name, repo=repo, set_up=set_up or (), to="", now=now,
        )  # fmt: skip
        if isinstance(plan, dict) and not plan["refused"].startswith("name which"):
            out.setdefault("take_blocked", {})[name] = plan["refused"]
    # the band is drawn only where there is something to say (§4.4c *On the pages*)
    out["band"] = bool(len(homes) > 1 or unlisted or homes[0]["not_set_up"] or (state.get("aside") and branch.present))
    if reason := held_back(state, branch, repo, me.id):
        out["held"] = reason
        if aside := state.get("aside"):
            out["aside"] = aside.get("since")
    return out


def new_id(rec: dict[str, Any], save: Callable[[], None]) -> str:
    """`ao repo homes --new-id`: a random id kept on the `host` record in place of the worked-out one, for every repo,
    and every repo's marks and standing aside forgotten."""
    rec["id"] = secrets.token_hex(4)
    rec.pop("repos", None)
    save()
    return str(rec["id"])


def listed_teams(branch: Branch, now: datetime | None = None) -> list[str]:
    """Every team a listed home lists (§4.4 *A stale team* reads them beside this home's own)."""
    now = now or datetime.now(UTC)
    return sorted({t for h, d in branch.files.items() if listed(h, d, branch.shared, now) for t in teams_of(d)})


def shared_name(branch: Branch, me: str) -> str:
    """The name of the home `shared.json` names, "" where it names none or this one."""
    named = str((branch.shared or {}).get("home") or "")
    return name_of(named, branch.files) if named and named != me else ""


def press_on(team: str, me: str, branch: Branch, now: datetime | None = None) -> str:
    """The home a press that writes a record of `team` ("" a job with no team) is to be made on, "" where it is this
    one: another listed home's team is its own, and one no home lists, or none, is the shared-work home's (§4.4c *An
    answer may be given on either page*)."""
    at = now or datetime.now(UTC)
    if team and (got := whose(team, me, branch, at)).kind != NOBODY:
        return got.name
    return "" if does_shared(branch.shared, me) else shared_name(branch, me)


def audits_left(
    store: StageStore, me: str, branch: Branch, keys: Collection[str], now: datetime | None = None
) -> dict[str, str]:
    """Of the audits this home's started teams declare (`keys`, by the audit's key), those another home runs, each
    with that home's name (§4.4c *One home runs an audit that both homes' flows declare*): where several homes declare
    it, read from the flow copies of every listed team that is started, the shared-work home runs it if it is one of
    them, else the one whose id sorts first."""
    at = now or datetime.now(UTC)
    declared: dict[str, set[str]] = {}
    with store.reading():
        for hid, doc in others(branch, me, at).items():
            for team, entry in teams_of(doc).items():
                if not (isinstance(entry, Mapping) and "started" in entry):
                    continue
                try:
                    flow = yamltext.load(store.flow(team) or "")
                except (yaml.YAMLError, ValueError):
                    log.warning("the flow copy of %s, another home's team, could not be read", team, exc_info=True)
                    continue
                for audit in (flow or {}).get("audits") or [] if isinstance(flow, Mapping) else []:
                    if isinstance(audit, Mapping) and audit.get("name") and audit.get("every") != flow3.NEVER:
                        declared.setdefault(flow3.key_of(audit["name"]), set()).add(hid)
    shared = str((branch.shared or {}).get("home") or "")
    out: dict[str, str] = {}
    for key in set(keys) & set(declared):
        among = declared[key] | {me}
        chosen = shared if shared in among else min(among)
        if chosen != me:
            out[key] = name_of(chosen, branch.files)
    return out


def services(branch: Branch, me: str, now: datetime | None = None) -> bool | None:
    """Whether a started team of any listed home services the repo, one on another account apart, which works none of
    this home's pull requests; None with no other home listed, where this home's own records answer as they did
    (§4.4c *Work that belongs to no team*)."""
    at = now or datetime.now(UTC)
    theirs = others(branch, me, at)
    if not theirs:
        return None
    mine = branch.files.get(me)
    homes_on = [mine or {}, *(d for d in theirs.values() if not another_account(mine, d))]
    return any(isinstance(e, Mapping) and "started" in e for d in homes_on for e in teams_of(d).values())


def page_reading(branch: Branch, me: str, repo: str, now: datetime | None = None) -> dict[str, Any]:
    """What the pages read of one repo's homes: every listed home's `teams`, and by casefolded name the words for
    each name another home holds (`taken`), which **+ New team** says as it is typed."""
    now = now or datetime.now(UTC)
    taken = {
        str(t).casefold(): listed_words(repo, str(t), name_of(h, branch.files))
        for h, d in sorted(others(branch, me, now).items())
        for t in teams_of(d)
    }
    return {"teams": listed_teams(branch, now), "taken": taken}


# -- which home a live check is offered by (§4.4c *A wait each home answers from its own log*) --------------

PRESS_FIRST = timedelta(days=7)  # how long after its lift a check is left to the home that saw the press
_EVENT = "event ("


@dataclass(frozen=True)
class PressOffer:
    """Whether this home may offer a live check, and `made_on`: the home whose log holds the press it waited on,
    "" where this home's does or no press is in question."""

    may: bool = True
    made_on: str = ""


def press_offer(
    text: str, *, me: str, held: Collection[str], others: Mapping[str, Mapping[str, Any]], today: date
) -> PressOffer:
    """A first offer of the `Kind: live-check` entry `text` on the home named `me`, whose log holds the record ids
    `held`; `others` the other listed homes' files by name, `today` UTC. An entry with a `Team:` line is its team's
    home's, decided elsewhere. The gate looked at is the newest `event` gate the Log says was lifted whose section
    has a `host-log` check; only a `kind press` one orders anything."""
    sections = {x["name"]: x["check"] for x in lb.event_sections(text) if not x["problem"] and x["check"]}
    for line in reversed(lb.log_lines(text)):
        if line.get("kind") != "gate-lifted" or not str(line.get("gate")).startswith(_EVENT):
            continue
        check = sections.get(line["gate"][len(_EVENT) : -1])
        if check and check.get("type") == "host-log":
            break
    else:
        return PressOffer()
    if check.get("kind") != "press" or line.get("via") != "check":
        return PressOffer()
    if str(line.get("evidence")).removeprefix(f"{check['source']}/") in held:
        return PressOffer()
    by = str(line["by"])
    named = {gatesweep.by_token(name): (name, doc) for name, doc in others.items()}
    made_on = named[by][0] if by in named else ("" if by == gatesweep.by_token(me) else by)
    fields = (lb.entries(text) or [{"fields": {}}])[0]["fields"]
    if fields.get("team") or by not in named or not _started(named[by][1]):
        return PressOffer(made_on=made_on)
    try:
        lifted = date.fromisoformat(str(line["date"]))
    except ValueError:
        return PressOffer(made_on=made_on)
    return PressOffer(may=today - lifted > PRESS_FIRST, made_on=made_on)


def _started(doc: Mapping[str, Any]) -> bool:
    return any(isinstance(e, Mapping) and "started" in e for e in teams_of(doc).values())


def press_names(branch: Branch, me: str, now: datetime) -> tuple[str, dict[str, Mapping[str, Any]]]:
    """This home's name and each other listed home's file by name, as `press_offer` takes them. The names are the
    files' own, which a lift's line is signed with, not `name_of`'s, which tells two alike apart for drawing: where
    two other homes' names are one token (`gatesweep.by_token`), one with a started team stands for both."""
    theirs: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for hid, doc in sorted(others(branch, me, now).items()):
        name = str(doc.get("name") or hid)
        token = gatesweep.by_token(name)
        if token not in theirs or _started(doc):
            theirs[token] = (name, doc)
    return str((branch.files.get(me) or {}).get("name") or me), dict(theirs.values())


# -- the host agent's one way in (`shiftlead.home_calls` `homes`) ------------------------------------------


def call(
    op: str,
    *,
    root: str | Path,
    me: Mapping[str, Any],
    state: dict[str, Any],
    save: Callable[[], None],
    **kw: Any,
) -> Any:
    """The host agent's call: `op` of the repo at `root`, this home as `me` (`{id, name, login}`), its kept `state`
    of that repo and `save` to keep it."""
    store, mine = StageStore(root), Me(str(me["id"]), str(me["name"]), me.get("login"))
    if op == "shared":
        return shared_work(store, mine, state, **kw)
    if op == "promoter":
        return promoter_asked(store, mine, state, **kw)
    if op == "promoter_last":
        branch, held = kw["branch"], kw["held"]
        return promoter(each_home=False, branch=branch, repo=kw["repo"], me=mine.id, held=held)
    if op == "step":
        return step(store, mine, state, save, **kw)
    if op == "start":
        return start(store, mine, state, save, **kw)
    if op == "claim":
        return claim(store, mine, state, save, **kw)
    if op == "delete":
        return delete_team(store, mine, state, save, **kw)
    if op == "take_over":
        return take_over(store, mine, state, save, **kw)
    if op == "take_over_preview":
        return take_over_preview(store, mine, state, **kw)
    if op == "shared_here":
        return shared_here(store, mine, state, save, **kw)
    if op == "view":
        return view(store, mine, state, **kw)
    if op == "whose":
        branch = read(store) if store.has_origin() else Branch(present=False)
        got = whose(str(kw["team"]), mine.id, branch, datetime.now(UTC))
        return {"kind": got.kind, "name": got.name}
    if op == "read":
        if store.has_origin() and kw.get("ask"):
            store.ask()  # a tip of now, for a caller about to act on it (`HomesMixin._homes_look`)
        branch = read(store) if store.has_origin() else Branch(present=False)
        held = held_back(state, branch, str(kw.get("repo") or ""), mine.id)
        return {"branch": branch, "held": held, "listed": listed_teams(branch)}
    raise ValueError(f"no such homes call: {op}")
