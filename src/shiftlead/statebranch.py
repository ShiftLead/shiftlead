"""What the state branch's files say of the homes that write it (design §4.4c *The homes' files*, *Two writers on one
branch*): which homes are listed, and whether a write refused for its lease may be made again on the new tip.

Pure: every function takes what was read. The reading and the writing are `shiftlead.stagerecord`'s."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sessionorc import entryid, mail, stuck
from sessionorc.instants import instant

DIR = "homes"
SHARED = "shared.json"
QUIET = timedelta(hours=12)  # a file with no team counts for nothing this long after its `seen`
VERSIONS = "flows/versions"
RECORDS = ("entries", "jobs", "closed")  # the directories whose files are records that name their `team`


def teams_of(doc: Mapping[str, Any] | None) -> dict[str, Any]:
    got = doc.get("teams") if doc else None
    return dict(got) if isinstance(got, Mapping) else {}


def listed(hid: str, doc: Mapping[str, Any], shared: Mapping[str, Any] | None, now: datetime) -> bool:
    """A home is listed while its file has no `taken`; one with no team and no shared work reads as absent once `seen`
    is 12 hours old, whatever it claims, since its claims and branches lapse by then too."""
    if doc.get("taken"):
        return False
    if teams_of(doc):
        return True
    if shared and shared.get("home") == hid:
        return True
    seen = instant(doc.get("seen"))
    return seen is not None and now - seen < QUIET


NIGHT = timedelta(hours=24)  # a home whose teams stopped within this keeps the shared work (§4.4c)


def does_shared(shared: Mapping[str, Any] | None, me: str) -> bool:
    """Whether `shared.json` gives this home the repo's shared work: it names it, or there is no such file."""
    return shared is None or not shared.get("home") or shared.get("home") == me


def _ran_lately(doc: Mapping[str, Any], now: datetime) -> bool:
    """Whether a home's file lists a team that is started, or one stopped within the last 24 hours."""
    for entry in teams_of(doc).values():
        if not isinstance(entry, Mapping):
            continue
        if "started" in entry:
            return True
        stopped = instant(entry.get("stopped"))
        if stopped is not None and now - stopped < NIGHT:
            return True
    return False


def shared_taker(
    files: Mapping[str, Mapping[str, Any]],
    shared: Mapping[str, Any] | None,
    me: str,
    mine: Mapping[str, Any],
    now: datetime,
) -> str | None:
    """How this home, whose teams are `mine` (its file's `teams`), takes `shared.json` (§4.4c *Work that belongs to
    no team*): `first` where the branch has no such file and it lists a team, started or stopped; `pass` where it has
    a started team and the home named has no file (or a taken one), or lists no started team and none stopped within
    24 hours; else None."""
    if shared is None or not shared.get("home"):
        return "first" if mine else None
    named = str(shared["home"])
    if named == me or not any(isinstance(e, Mapping) and "started" in e for e in mine.values()):
        return None
    doc = files.get(named)
    return "pass" if not doc or doc.get("taken") or not _ran_lately(doc, now) else None


def others_listed(
    files: Mapping[str, Mapping[str, Any]], shared: Mapping[str, Any] | None, me: str, now: datetime
) -> dict[str, Mapping[str, Any]]:
    """The other listed homes' files, by id."""
    return {h: d for h, d in files.items() if h != me and listed(h, d, shared, now)}


def name_of(hid: str, files: Mapping[str, Mapping[str, Any]]) -> str:
    """The home's name; two alike are drawn with four characters of their ids."""
    name = str((files.get(hid) or {}).get("name") or hid)
    if sum(1 for d in files.values() if str(d.get("name")) == name) > 1:
        return f"{name} ({hid[:4]})"
    return name


# -- what another home's live sessions hold (§4.4c *A claim no team made*) ---------------------------------

_PR_REF = re.compile(r"(?:pr:|#)(\d+)")


def canon_ref(ref: str) -> str:
    """A claim's reference in one spelling: a pull request's `#12` and `pr:12` are one."""
    m = _PR_REF.fullmatch(ref)
    return f"pr:{int(m[1])}" if m else ref


def same_ref(one: str, other: str, repo: str) -> bool:
    """Whether two references of `repo` are one, by the test a lease is read by (`mail.same_claim`)."""
    return mail.same_claim(mail.claim_key(canon_ref(one), repo), canon_ref(other), repo)


@dataclass(frozen=True)
class Claim:
    """One claim another home's file carries: its reference, that home's name and the claim's instant."""

    ref: str
    name: str
    at: str


@dataclass(frozen=True)
class Elsewhere:
    """What the other listed homes' live sessions hold and no record of theirs says, as it counts now."""

    claims: tuple[Claim, ...] = ()
    branches: Mapping[str, str] = field(default_factory=dict)  # a branch: the name of the home standing on it

    def claim(self, ref: str, repo: str) -> Claim | None:
        return next((c for c in self.claims if same_ref(c.ref, ref, repo)), None)

    def claimed(self, ref: str, repo: str) -> bool:
        return self.claim(ref, repo) is not None

    def holds_pr(self, row: Mapping[str, Any], repo: str) -> bool:
        """Whether an open pull request is held there: claimed, on a branch a session there stands on, or for an entry
        claimed there. A fork's branch is no branch of this repo, whatever its name."""
        if isinstance(n := row.get("number"), int):
            if self.claimed(f"pr:{n}", repo):
                return True
            if self.claims and any(self.claimed(e, repo) for e in _entries_of(row, n, repo)):
                return True
        return not row.get("fork") and row.get("branch") in self.branches


def _entries_of(row: Mapping[str, Any], number: int, repo: str) -> set[str]:
    """The entries an open pull request is for: the one id its branch holds, wherever in the name, as an offer matches
    it (`stage_work.named_ids`), and the one rule 13 reads it by, from the branch's start or else the title."""
    ids = set(entryid.branch_ids(str(row.get("branch") or ""), entryid.prefixes_of(repo)))
    out = ids if len(ids) == 1 else set()
    if named := stuck.pr_entries(repo, {"open": [row]}).get(number):
        out = out | {named}
    return out


NOWHERE = Elsewhere()  # a home alone, or one whose branch was not read


def elsewhere(
    files: Mapping[str, Mapping[str, Any]], shared: Mapping[str, Any] | None, me: str, now: datetime
) -> Elsewhere:
    """The other listed homes' claims, each for `LEASE_TTL` from its `at`, and their branches for as long from their
    file's `seen`, so a home that stopped keeps nothing past half a day."""
    claims: list[Claim] = []
    branches: dict[str, str] = {}
    for hid, doc in sorted(others_listed(files, shared, me, now).items()):
        name = name_of(hid, files)
        got = doc.get("claims")
        for ref, claim in sorted(got.items()) if isinstance(got, Mapping) else ():
            at = instant(claim.get("at")) if isinstance(claim, Mapping) else None
            if at is not None and now - at < mail.LEASE_TTL:
                claims.append(Claim(str(ref), name, str(claim["at"])))
        seen = instant(doc.get("seen"))
        theirs = doc.get("branches")
        if isinstance(theirs, Mapping) and seen is not None and now - seen < mail.LEASE_TTL:
            for branch in theirs:
                branches.setdefault(str(branch), name)
    return Elsewhere(tuple(claims), branches)


def home_of_path(path: str) -> str | None:
    """The id of the home whose file `path` is, or None where it is no home's file."""
    parts = path.split("/")
    return parts[1].removesuffix(".json") if len(parts) == 2 and parts[0] == DIR and path.endswith(".json") else None


def their_teams(files: Mapping[str, Mapping[str, Any]], me: str) -> set[str]:
    """The teams the other homes' files list and this home's does not."""
    theirs = {t for h, d in files.items() if h != me and not d.get("taken") for t in teams_of(d)}
    return theirs - set(teams_of(files.get(me)))


def _team_of(text: str) -> str | None:
    """A record's `team`, None where the text is no record or names none."""
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    got = doc.get("team") if isinstance(doc, Mapping) else None
    return got if isinstance(got, str) and got else None


def _theirs(path: str, sides: tuple[str | None, str | None], me: str, teams: set[str]) -> bool:
    """Whether the change of `path` (its text on each tip, None where the tip lacks it) is another home's own."""
    if (hid := home_of_path(path)) is not None:
        return hid != me
    if path.startswith(f"{VERSIONS}/"):
        return True
    parts = path.split("/")
    if len(parts) == 2 and parts[0] == "flows":
        return parts[1].removesuffix(".yml") in teams
    if len(parts) == 3 and parts[0] == "audits":
        return parts[1] in teams
    if len(parts) == 2 and parts[0] in RECORDS:
        return all(_team_of(text) in teams for text in sides if text is not None)
    return False


def may_remake(
    changed: Mapping[str, tuple[str | None, str | None]],
    writes: Collection[str],
    me: str,
    before: Mapping[str, Mapping[str, Any]],
    after: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Whether a write refused for its lease may be committed again on the new tip (§4.4c *Two writers on one
    branch*). `changed` is every path that differs between the tip written over and the new one, with its text on each;
    `writes` the paths this write changes; `before` and `after` the homes' files of the two tips. Each changed path must
    be another home's own (its file, a record, audit, job or flow copy of a team it lists on both tips, or a flow
    version), and none a path this write changes."""
    teams = their_teams(before, me) & their_teams(after, me)
    return all(path not in writes and _theirs(path, sides, me, teams) for path, sides in changed.items())
