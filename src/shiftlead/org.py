"""Org definitions: projects, teams and an org-wide `roles:` overlay, declared once per UI host in
`~/.shiftlead/org.yml` (design §4.9, §5).

```yaml
projects:                             # headings on repos (§4.9 *Projects*): a repo in at most one
  guardians:
    title: Guardians
    repos: {guardians: {devenv: /workspaces/guardians}, guardians-api: {devenv: /workspaces/guardians/api}}
teams:
  ao-grind:
    repo: shiftlead                     # one repo per team (§4.9 *Teams*): a project's, or a registered checkout
    manager: {role: manager, name: manager-ao-1}
    techlead: {name: techlead-ao-1, context: docs/briefs/techlead-context.md}   # optional: the go-between (§4.9b)
    seats: [{name: docs-audit-ao-1, role: auditor, trigger: {prs: 10}}]   # optional: seats with a trigger (§4.9b)
    entries: {feature: designer}      # optional: the role Add entry's session takes, per Type (§4.9)
    members:
      - {role: grinder, count: 2, name: grinder-ao, lane: free-pick}
  cm-grind:
    repo: contractmatch
    host: contractmatch               # every session lands on that node (§4.4a "Teams across hosts")
    manager: {role: manager}
    members: [{role: grinder}]
roles:
  grinder: {profile: grind}
place:
  sam-grind: devenv                   # a repo-defined team that lands on a node (§4.9 *Where a repo's team lands*)
director: {profile: grind}            # optional: the org's one seat of no team, answering prompts (§4.9b)
                                      # after the cut-over: {model: opus, logins: ["claude-code:paul"]} (§4.9e)
```

A repo's `.shiftlead.yml` may carry `teams:` of its own (teams on that repo, `repo:` unsaid), and
the org a client sees is the aggregate (§4.9 *The org is an aggregate*, TD-229): `with_repos` folds
in the teams of every checkout in the host's registry, the org file winning a name collision (the
repo's reads *shadowed*) and a name two repos define refused in both, and says where each of a
repo's teams lands (`landing`: the org file's `place:`, else this host). The file is read by the
clients (`ao team`, `ao new`, the UI) on every use and cached nowhere, and by the code the host agent runs
through the `shiftlead.home_calls` entry points (the stage pass, the Flows page's calls and `builtins_show`, switched
or not, and, on a switched home, a switched team's `team_show`, and `team_switch` and `team_switch_preview` of a
team on a node; design §5 *Who reads them*);
`sessionorc`'s own code never reads it — it stores `team` and `project` as two plain strings on the record;
nothing that acts keys on them but a team's own settings and the mail gate (§4.10, §9 invariant 9). With no
file the org is empty.
"""

from __future__ import annotations

import copy
import dataclasses
import posixpath
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from sessionorc import hosts, paths, teamstore, yamltext
from sessionorc import settings as settings_mod
from sessionorc.models import GRANTS
from sessionorc.seats import INTERACTIVE, OUTSIDE
from shiftlead import repoconfig

DEFAULT_MANAGER_ROLE = "manager"
PERSON = "person"  # a manager role meaning the person manages: no manager session is started (§4.9)

# A host's registered checkouts, in its registry's order (the home's `host_repos`). Raises `OSError`
# when they cannot be told — an unreachable node, an older build — which is never *holds no repo*.
ReposOf = Callable[[str], list[str]]


@dataclass
class Project:
    """A heading on repos (design §4.9 *Projects*, TD-722): its repos' names, each with its checkout
    per host as the org file writes it, and the words the Sessions page draws (`title`, else the name)."""

    name: str
    repos: dict[str, dict[str, Path]] = field(default_factory=dict)  # repo name → host name → checkout
    title: str = ""


# What a `manager:` with no `on_call` means (design §4.9): a seat on call, since the tick reads the
# `team` trigger and the mail sweep spares a question to a closed seat (TD-259 slices 2 and 3). A team
# keeps the shape it was started with until its next Start; `on_call: false` asks for a standing one.
ON_CALL_DEFAULT = True
# What fills a manager on call, in the card's words (design §4.5 *The card's anatomy*, TD-259)
MANAGER_WHEN = "comes when a member needs a reading"


@dataclass
class ManagerDef:
    role: str = DEFAULT_MANAGER_ROLE
    name: str = ""  # default `<team>-lead`, filled by the loader
    profile: str | None = None  # overrides the role's
    lane: list[str] = field(default_factory=list)
    brief: str | None = None  # overrides the role's template — the manager brief a repo keeps
    grants: list[str] | None = None  # None: the role's (`control` for `manager`)
    unattended: bool = True
    # a seat filled on §6 rule 3's `team` trigger and closed when it has acted, or a standing session (§4.9, TD-247)
    on_call: bool = ON_CALL_DEFAULT


DIRECTOR_NAME = "director"  # the org's one director seat's session name (§4.9b *The director seat*, TD-642)
DIRECTOR_TRIGGER = "prompt"  # its trigger, the director's alone (§6 rule 3)
DIRECTOR_GRANT = "permit"  # its grant (§4.8): the director seat's, and a prompts seat's on its own repo


@dataclass
class DirectorDef:
    """The org's director seat (design §4.9b *The director seat*, §5 `org.yml` `director:`, TD-642): one per
    org, the first seat of no team and no project, trigger `prompt`, holding `permit`. `profile` the profile
    it launches on (the role's precedence where unsaid), `brief` a file overriding the package's `director.md`. After
    the cut-over (§4.9e *The launch on a login*) `model` and the ordered `logins` stand in for `profile`."""

    profile: str | None = None
    brief: str | None = None
    model: str | None = None
    logins: list[str] = field(default_factory=list)
    name: str = DIRECTOR_NAME


@dataclass
class TechleadDef:
    """A team's techlead seat (design §4.9b): always the `techlead` role, always a session — a
    person answering questions is the person, which every team already has. The last three fields
    are fixed, so a launch reads the seat as it reads a member: no lane, the role's grants (none)."""

    name: str = ""  # default `<team>-techlead`, filled by the loader
    profile: str | None = None
    brief: str | None = None  # overrides the preset's `techlead.md`
    context: str | None = None  # the primer, a path in the team's checkout: the brief's `{context}`
    lane: list[str] = field(default_factory=list)
    grants: list[str] | None = None
    unattended: bool = True


@dataclass
class SeatDef:
    """A seat with a trigger (design §4.9b *Seats with a trigger*, TD-098): a session its manager
    fills when `trigger` is met and that ends on its own — `asks` (a question landed, the
    techlead's), `prs` (that many PRs merged since it last came), `every` (a duration since it
    last came, `6h`) or `swept` (the repo's board's `Swept:` stamp that old, or absent — a
    sweeper's, TD-1090). It holds no grants, declares nothing and is not counted in a wind-down, so
    `grants` is fixed empty and there is no lane; the role is any preset, `auditor` and `sweeper` the
    designed ones."""

    name: str = ""  # default `<team>-<role>`, filled by the loader
    role: str = ""
    trigger: str = "asks"  # `asks` | `prs` | `every` | `swept`
    after: str = ""  # the trigger's value: `prs`' count, `every`'s or `swept`'s duration as written; "" for `asks`
    profile: str | None = None
    brief: str | None = None  # overrides the role's template
    lane: list[str] = field(default_factory=list)
    grants: list[str] | None = field(default_factory=list)  # [], never None: the role's grants are not read (§4.9b)
    unattended: bool = True
    # `pool:` (§4.9b *A seat as an ordered pool*, TD-1476): on a definition's line, its profiles in order, in
    # place of `profile:`; [] on a line with none and on each member `members()` gives
    pool: list[str] = field(default_factory=list)
    # on a pool's member (`members()`): the pool's name (its line's `name`), its place from 1, and the
    # definition's member count — what its `seat` field and its when-words are made from; "" / 0 otherwise
    pool_name: str = ""
    rank: int = 0
    pool_size: int = 0

    def members(self) -> list[SeatDef]:
        """The records the line starts (§4.9b *The members*): itself, or for a `pool:` one `SeatDef` per
        profile — the first named as the line, the k-th `<name>-p<k>` — each with its profile, the pool's
        name and its rank, so a trigger, a when-line and a launch stay per record."""
        if not self.pool:
            return [self]
        n = len(self.pool)
        return [
            replace(
                self,
                name=pool_member_name(self.name, k),
                profile=prof,
                pool=[],
                pool_name=self.name,
                rank=k,
                pool_size=n,
            )
            for k, prof in enumerate(self.pool, start=1)
        ]

    def when(self) -> str:
        """What would make it come, in the card's words (§4.5 *on call — runs after 10 PRs*); a pool's
        member after the first, *backup k−1 of n−1 — comes when <the members before it> cannot answer*
        (§4.9b *How it is drawn*)."""
        if self.rank > 1:
            before = " and ".join(pool_member_name(self.pool_name, k) for k in range(1, self.rank))
            return f"backup {self.rank - 1} of {self.pool_size - 1} — comes when {before} cannot answer"
        if self.trigger == "prs":
            return f"runs after {self.after} PR" + ("" if self.after == "1" else "s")
        if self.trigger == "every":
            return f"runs every {self.after}"
        if self.trigger == "swept":
            # §4.9b *What a sweep seat's card says*: *sweeps when unswept 7 d*
            return "sweeps when unswept " + re.sub(r"(\d+)([mhd])", r"\1 \2", self.after)
        return "comes on the next question"


def pool_member_name(name: str, rank: int) -> str:
    """A pool's k-th member's name (§4.9b *The members*): the line's `name` for the first, `<name>-p<k>`
    after it."""
    return name if rank == 1 else f"{name}-p{rank}"


@dataclass
class MemberDef:
    role: str = ""
    count: int = 1
    name: str = ""  # the prefix; default the role
    lane: list[str] = field(default_factory=list)
    brief: str | None = None  # overrides the role's template
    profile: str | None = None
    grants: list[str] | None = None  # None: the role's
    unattended: bool = True
    # `teams.<team>.size.<name>` (§4.9 *A team's size*, TD-1164): how many sessions the line runs, the
    # setting's — `with_settings` writes it on the client's copy, no file sets it. None: its `count:`
    size: int | None = None

    def names(self, n: int | None = None) -> list[str]:
        """The session names this member line starts at `n` (default: its size, else its count) — the
        definition's names first, then the next numbers, so no name moves when the number does (§4.9 *The
        names never move*): a `count: 1` line is the bare prefix, then `-2`, `-3`; a counted line `-1` … `-n`."""
        k = n if n is not None else self.size if self.size is not None else self.count
        if self.count == 1:
            return [self.name if i == 1 else f"{self.name}-{i}" for i in range(1, k + 1)]
        return [f"{self.name}-{i}" for i in range(1, k + 1)]


@dataclass
class TeamDef:
    name: str
    repo: str = ""  # the one repo every session of the team works in (design §4.9 *Teams*, TD-722)
    manager: ManagerDef = field(default_factory=ManagerDef)
    members: list[MemberDef] = field(default_factory=list)
    techlead: TechleadDef | None = None  # the seat (§4.9b), when the definition has one
    seats: list[SeatDef] = field(default_factory=list)  # seats with a trigger (§4.9b, TD-098)
    source: Path | None = None  # the file it was read from (`ao team list` names it)
    host: str = ""  # where every session lands (design §4.4a "Teams across hosts"); "" is the host the start runs on
    # the role a person's entry session takes, per Type (design §4.9 *Add an entry to the ledger*, TD-219):
    # only the keys the definition says; `entry_role` reads a missing one as the techlead
    entries: dict[str, str] = field(default_factory=dict)
    # the flows the team may run, the first its default (design §4.9c, TD-309): names only — a flow
    # is found and judged where the team's repo is read (`teams.plan`, `flowdefs`); empty: no flow
    flows: list[str] = field(default_factory=list)
    # `teams.<team>.flow` in `settings.yml` (§4.9c, §5): the flow a person picked — the setting, not
    # the definition, so no file sets it; `with_settings` does, on the client's own copy. "" is none
    flow: str = ""
    # `teams.<team>.size` (§4.9 *A team's size*, §5): member line name → sessions, as the setting holds it,
    # a key no line names included (`ao org check` says so); each line's own is on its `MemberDef.size`
    size: dict[str, int] = field(default_factory=dict)
    # `teams.<team>.max` (§4.9 *Scaling with the work*, td-max, §5): None where the settings carry no key (the
    # default ceilings), `off` for none on the team, else line or seat name → ceiling as the setting holds it;
    # `with_settings` writes it on the client's copy, no file sets it
    max: dict[str, int] | str | None = None
    # a definition written before TD-722 (§4.9): each old key as written, `projects` or `<who>.home`
    # → its value, which `_validate` refuses by name, saying the fix
    old: dict[str, Any] = field(default_factory=dict)

    def staffed(self) -> set[str]:
        """The roles the definition **and its sizes** start a member of — a line sized 0 starts none
        (§4.9c *What this replaces*, the first shape's "Every listed flow must be followable", §4.9 *A team's size*)."""
        return {m.role for m in self.members if m.role and m.names()}

    def unsized(self) -> list[str]:
        """The `size` keys no member line of the definition names, which are ignored (§4.9 *A team's size*)."""
        lines = {m.name for m in self.members}
        return [k for k in self.size if k not in lines]

    def line(self, name: str) -> MemberDef:
        """The member line called `name` (its `name:`, the role where it writes none), or a ValueError
        naming the lines there are."""
        for m in self.members:
            if m.name == name:
                return m
        lines = ", ".join(m.name for m in self.members) or "none"
        raise ValueError(f"team {self.name} has no member line {name!r} (its lines: {lines})")

    def next_free(self, line: str, records: Collection[Mapping[str, Any]], from_: int | None = None) -> str:
        """The first of `line`'s names at or past position `from_` (from 0; default its size, so the name
        past its last) that no current record of the team holds (§4.9 *A team's size*, TD-1164): a record
        resumed as another, or closed `sit_out` or `run_ended`, holds none — the create supersedes it."""
        m = self.line(line)
        held = {
            str(r.get("name"))
            for r in records
            if not r.get("superseded_by")
            and not (isinstance(c := r.get("closed_for"), Mapping) and c.get("why") in ("sit_out", "run_ended"))
        }
        i = len(m.names()) if from_ is None else from_
        while (name := m.names(i + 1)[i]) in held:
            i += 1
        return name

    def scale_refusal(self, name: str) -> str:
        """Why the line or seat `name` may not scale, in the Members dialog's words, or "" where it may (§4.9
        *Scaling with the work*): a member line, the `techlead:` seat and an `asks` seat may; the manager, a
        seat on another trigger and a pooled seat may not. A `plain` role and a lane in no stage are read
        where the roles and the flow are, not here."""
        if self.techlead is not None and name == self.techlead.name:
            return ""
        if name == self.manager.name and self.manager.role != PERSON:
            return "one lead per team"
        for s in self.seats:
            if s.name == name:
                if s.pool:
                    return "a pool is a fallback, not capacity"
                return "" if s.trigger == "asks" else "one pass covers the repo"
        if any(m.name == name for m in self.members):
            return ""
        return f"team {self.name} has no member line or seat {name!r}"

    def _sized(self, name: str) -> int:
        """The sessions a line or seat runs at its size: a member line's names, a seat's 1."""
        line = next((m for m in self.members if m.name == name), None)
        return len(line.names()) if line is not None else 1

    def ceiling(self, name: str) -> int:
        """The most sessions the line or seat `name` runs at once (§4.9 *Scaling with the work*): its written
        `max`, else the default ceiling, its size + 2; 0 — no scaling — on a team at `off` and on one that may
        not scale. A ceiling at or below the size is no scaling either, so `extra_names` gives none."""
        if self.max == "off" or self.scale_refusal(name):
            return 0
        if isinstance(self.max, dict) and name in self.max:
            return self.max[name]
        return self._sized(name) + 2

    def extra_names(self, name: str) -> list[str]:
        """The names of the line's or seat's extras, past its size up to its ceiling (§4.9 *Scaling with the
        work*, *Names, the size and the ceiling*): a member line's sized names past its size (`grinder-ao-4`,
        `-5` past a size of 3), a seat's `<name>-2`, `-3`, as a `count: 1` line's are."""
        size, top = self._sized(name), self.ceiling(name)
        if top <= size:
            return []
        line = next((m for m in self.members if m.name == name), None)
        if line is not None:
            return line.names(top)[size:]
        return [f"{name}-{i}" for i in range(size + 1, top + 1)]

    def entry_role(self, type_: str) -> str:
        """The role **Open a session** on the Add entry form starts for `type_` (`debt` | `feature`)."""
        return self.entries.get(type_, TECHLEAD_ROLE)

    def session_names(self, extras: bool = True) -> list[str]:
        """Every session name the definition names, as often as it names it: the manager (when a
        session manages), the techlead seat, then each member entry's (design §4.9 *Add
        or remove a member from the team card*: a name the definition holds is never added again, TD-268),
        then the extras of the techlead seat and each member line (§4.9 *Names, the size and the ceiling*,
        TD-1545). `extras=False` leaves them out: a reader at parse, before `with_settings` merges `max`, would
        read a team the migration wrote `off` as on its default ceilings."""
        out = [self.manager.name] if self.manager.role != PERSON and self.manager.name else []
        if self.techlead is not None:
            out.append(self.techlead.name)
        out += [n for m in self.members for n in m.names()]
        if extras:
            lines = [self.techlead.name] if self.techlead is not None else []
            out += [n for line in lines + [m.name for m in self.members] for n in self.extra_names(line)]
        return out

    def started_names(self, extras: bool = True) -> list[str]:
        """Every session name a start of the team gives — its manager, techlead, seats and members, and
        with `extras` every line's and seat's extras — which no other team on its repo may give (design §4.9
        *Names are the org's*, *Names, the size and the ceiling*)."""
        seats = [s.name for s in self.seat_records()]
        if extras:
            seats += [n for s in self.seats if not s.pool for n in self.extra_names(s.name)]
        return self.session_names(extras) + seats

    def held_names(self) -> list[str]:
        """`session_names` and an `asks` seat's extras: the names a member line may never take (design §4.9
        *Names, the size and the ceiling*) — what the twice-named check, Add member's default and its duplicate
        check read. A seat's own name is the seat's, read where seats are."""
        return self.session_names() + [n for s in self.seats if not s.pool for n in self.extra_names(s.name)]

    def seat_records(self) -> list[SeatDef]:
        """Each record the `seats:` lines start, in order: a line, or each member of its `pool:` (§4.9b
        *A seat as an ordered pool*) — what every reader that knows a seat by its name reads."""
        return [m for s in self.seats for m in s.members()]

    def twice_named(self) -> list[str]:
        """The names the definition holds more than once, in order — what `ao org check` and the
        Members dialog say (TD-268) — an extra's among them (§4.9 *Names, the size and the ceiling*, TD-1545),
        save the extras of a line one of whose sized names is held twice, which that name already says."""
        seen: list[str] = []
        names = self.held_names()
        for n in names:
            if names.count(n) > 1 and n not in seen:
                seen.append(n)
        sized = {
            **({self.techlead.name: [self.techlead.name]} if self.techlead is not None else {}),
            **{m.name: m.names() for m in self.members},
        }
        echo = {e for line, own in sized.items() if set(own) & set(seen) for e in self.extra_names(line)}
        return [n for n in seen if n not in echo or n in self.session_names(extras=False)]

    def next_name(self, role: str) -> str:
        """The name **Add member** defaults to for `role` (design §4.9): the next of a counted entry
        of that role (the `count:` an add bumps), else the team's pattern for it — the last entry of
        the role, its trailing number dropped — with the first number no name of the team holds
        (`grinder-dc-1` → `grinder-dc-2`); a role the team has no entry of, the role itself while
        free. Otherwise never a name the definition already holds (TD-268), its extras' included (§4.9 *Names,
        the size and the ceiling*): a counted entry's next is the first of its names past its size that none
        holds, and Add refuses a name another entry or an extra holds."""
        taken = set(self.held_names())
        same = [m for m in self.members if m.role == role]
        counted = next((m for m in same if m.count > 1), None)
        if counted is not None:  # past its size and its extras (§4.9 *A team's size*, *Names, the size …*)
            k = len(counted.names()) + 1
            while f"{counted.name}-{k}" in taken:
                k += 1
            return f"{counted.name}-{k}"
        base = same[-1].name if same else role
        stem = re.sub(r"-\d+$", "", base)
        if not same and base not in taken:
            return base
        n = 1 if stem != base else 2
        while f"{stem}-{n}" in taken:
            n += 1
        return f"{stem}-{n}"


@dataclass
class Org:
    projects: dict[str, Project] = field(default_factory=dict)
    teams: dict[str, TeamDef] = field(default_factory=dict)
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)  # the org-wide overlay (§4.9 precedence)
    path: Path | None = None
    # a repo's definition the org file's of the same name wins over: team → the repo files (§4.9)
    shadowed: dict[str, list[Path]] = field(default_factory=dict)
    # a name two repos define, refused in both (§4.9 *Names are the org's*): team → why, naming each
    refused: dict[str, str] = field(default_factory=dict)
    # where a repo-defined team lands when no repo may say (§4.9 *Where a repo's team lands*): team → host
    place: dict[str, str] = field(default_factory=dict)
    # where each repo-defined team lands and why: team → (host, *place* | *registered here*)
    landed: dict[str, tuple[str, str]] = field(default_factory=dict)
    # a repo-defined team whose landing cannot be told, which no start goes past: team → why
    unlanded: dict[str, str] = field(default_factory=dict)
    # where each repo is checked out, per host (design §4.9 *Projects*, TD-722): every project's `repos:`
    # and each registered checkout — the one store `checkout` reads, a project keeping only the names
    checkouts: dict[str, dict[str, Path]] = field(default_factory=dict)
    # the org's director seat where `director:` defines it, else None: no director (§4.9b, TD-642)
    director: DirectorDef | None = None

    def copy(self) -> Org:
        """A copy whose maps can be written without touching this one's (`with_repos` lands teams on it)."""
        return dataclasses.replace(
            self,
            projects=dict(self.projects),
            teams=dict(self.teams),
            roles=dict(self.roles),
            shadowed={k: list(v) for k, v in self.shadowed.items()},
            refused=dict(self.refused),
            place=dict(self.place),
            landed=dict(self.landed),
            unlanded=dict(self.unlanded),
            checkouts={k: dict(v) for k, v in self.checkouts.items()},
        )

    def checkout(self, repo: str, host: str) -> Path | None:
        """Where `repo` is checked out on `host`; None when either is unknown."""
        return (self.checkouts.get(repo) or {}).get(host)

    def heading(self, repo: str) -> Project | None:
        """The project that lists `repo` — a repo sits in at most one (§4.9 *Projects*) — else None."""
        return next((p for p in self.projects.values() if repo in p.repos), None)

    def project_of(self, repo: str) -> str:
        """The badge a session of `repo` carries (§4.9 *Home and reach*): the project that lists it,
        else the repo's own name — so two teams on one repo always share one."""
        p = self.heading(repo)
        return p.name if p is not None else repo

    def team_repos(self, team: TeamDef) -> list[str]:
        """The team's repo as a list — kept for §4.9c's `held:` union, which reads a team's repos."""
        return [team.repo] if team.repo else []


def org_file() -> Path:
    return paths.home() / "org.yml"


def load(path: Path | None = None) -> Org:  # noqa: C901 — TD-3726
    """Read `org.yml`; a missing file is an empty Org, a malformed one a ValueError naming the key."""
    path = path or org_file()
    if not path.is_file():
        return Org(path=path)
    data = yamltext.load(path.read_text(encoding="utf-8")) or {}
    label = path.name
    if not isinstance(data, dict):
        raise ValueError(f"{label}: the top level must be a mapping with `projects:`, `teams:`, `roles:`")
    org = Org(path=path)
    for pname, raw in _mapping(data.get("projects"), f"{label}: projects").items():
        org.projects[str(pname)] = _project(str(pname), raw, f"{label}: projects.{pname}")
    for p in org.projects.values():
        for rname, by_host in p.repos.items():
            if rname in org.checkouts:  # a repo sits in at most one project (§4.9 *Projects*, TD-722)
                first = next(q.name for q in org.projects.values() if rname in q.repos)
                raise ValueError(
                    f"{label}: projects: repo {rname!r} is listed by {first} and by {p.name} — a repo sits in at "
                    "most one project; keep it under one heading"
                )
            org.checkouts[rname] = dict(by_host)
    for tname, raw in _mapping(data.get("teams"), f"{label}: teams").items():
        org.teams[str(tname)] = _team(str(tname), raw, f"{label}: teams.{tname}", source=path)
    for rname, raw in _mapping(data.get("roles"), f"{label}: roles").items():
        # checked per key as a repo's `roles:` is (TD-149 (4)): a typo is a line naming the key when
        # the file is read, never a preset that silently gains a key nothing reads
        org.roles[str(rname)] = repoconfig._role_block(str(rname), raw, f"{label}: roles")
    for tname, raw in _mapping(data.get("place"), f"{label}: place").items():
        host = _str(raw, f"{label}: place.{tname}").strip()
        if not host:
            raise ValueError(f"{label}: place.{tname}: name the host the team lands on")
        if str(tname) in org.teams:
            raise ValueError(
                f"{label}: place.{tname}: {tname!r} is defined in this file, where its own `host:` places it — "
                "`place:` is for a team a repo defines (design §4.9 *Where a repo's team lands*)"
            )
        org.place[str(tname)] = host
    if data.get("director") is not None:
        org.director = _director(data["director"], f"{label}: director")
    _validate(org, label)
    for team in org.teams.values():
        _entries_resolve(org, team, f"{label}: teams.{team.name}.entries", ())
    return org


def merge_repo_teams(  # noqa: C901 — TD-3726
    org: Org,
    repo_root: Path,
    repo_teams: dict[str, Any] | None,
    repo_roles: Collection[str] = (),
    *,
    stands_for: Path | None = None,
) -> Org:
    """Fold a repo's `.shiftlead.yml` `teams:` into the org (design §4.9): each is a team on that
    repo, so a repo can ship its own grind team beside its code. The org file wins
    a name collision, and the repo's is recorded in `shadowed`; each definition keeps its `source`.
    Returns a new Org; `org` is untouched. `repo_roles` names the roles the repo's own file defines,
    which its teams' `entries:` may name.

    The repo is the team's repo, unsaid (TD-722): the checkout's directory name, on this host at
    `repo_root` — a path the org file's project already gives for this host is used as it stands —
    and its project the heading that lists it, else none. A `repo:` naming another repo is refused;
    so is placing, which is the org file's: a `projects:` key and a `host:` are each refused naming the
    key (§4.9 *The org is an aggregate*), and a `{team: …}` member is refused as it is in the org file.

    `stands_for` is the registered checkout `repo_root` stands in for (`ao org check --root`, §4.7,
    TD-942): the repo's name is that checkout's directory name, and its path on this host is
    `repo_root`, written over a path the org file's project gives for this host."""
    repo_root = Path(repo_root).expanduser().resolve()
    rname = Path(stands_for).expanduser().resolve().name if stands_for is not None else repo_root.name
    merged = org.copy()
    source = paths.repo_file(repo_root)
    label = f"{source}"
    teams = _mapping(repo_teams, f"{label}: teams")
    for tname, raw in teams.items():
        key = f"{label}: teams.{tname}"
        raw = _mapping(raw, key)
        for k in ("repo", "projects"):
            if k in raw:
                raise ValueError(
                    f"{key}.{k}: a repo's team works its own repo, {rname}, unsaid — delete the key "
                    "(design §4.9 *The org is an aggregate*)"
                )
        if "host" in raw:
            raise ValueError(
                f"{key}.host: a repo's team lands where the org places it — `host:` is the org file's "
                "(`place:`, design §4.9 *The org is an aggregate*)"
            )
        for i, m in enumerate(raw.get("members") or []):
            if isinstance(m, dict) and "team" in m:  # before the shadow check: a refused shape is refused anywhere
                raise ValueError(f"{key}.members[{i}].team: {NO_NESTING}")
    if stands_for is not None:  # the branch's checkout is the repo's on this host (§4.7 `--root`)
        merged.checkouts.setdefault(rname, {})[hosts.local_host().name] = repo_root
    elif teams:  # no project is made for it: a repo in no project is a heading of its own (§4.9 *Projects*)
        merged.checkouts.setdefault(rname, {}).setdefault(hosts.local_host().name, repo_root)
    for tname, raw in teams.items():
        tname = str(tname)
        if tname in org.teams:
            merged.shadowed.setdefault(tname, []).append(source)  # the org file wins
            continue
        raw = dict(_mapping(raw, f"{label}: teams.{tname}"))
        raw["repo"] = rname
        team = _team(tname, raw, f"{label}: teams.{tname}", source=source)
        if team.old:  # a `home:` on one of its sessions (TD-722): the repo is the file's own
            raise ValueError(
                f"{label}: teams.{tname}: `home:` is gone — a repo's team works its own repo, {rname}; delete "
                "the key (design §4.9 *A definition written before TD-722*)"
            )
        merged.teams[tname] = team
    _validate(merged, label)
    for tname in teams:  # only the teams this repo adds: each is checked once, against its own repo's roles
        team = merged.teams.get(str(tname))
        if team is not None and team.source == source:
            _entries_resolve(merged, team, f"{label}: teams.{tname}.entries", repo_roles)
    return merged


def landing(team: str, place: dict[str, str], here: str) -> tuple[str, str]:
    """Where a repo-defined team lands, and why (design §4.9 *Where a repo's team lands*): `place:`
    when it names the team, else this host — a definition is read at the home and only there, from a
    checkout its registry holds (§4.9 *A definition is read at the home*). `(host, why)`, the why in
    `ao org`'s words."""
    if place.get(team):
        return place[team], "place"
    return here, "registered here"


def _named(repos: Collection[str], repo: str) -> list[str]:
    """The registry entries that are `repo`: a checkout is its directory's name (§4.9)."""
    return [str(r) for r in repos if Path(str(r)).name == repo]


def _land(org: Org, here: str, repos_of: ReposOf | None) -> None:
    """Give each repo-defined team of `org` its landing, in place (`org` is `with_repos`' own copy):
    `landed`, and for one that lands on another host its `host` and the repo's path there — that
    host's registry entry (§4.9 *The repo is the team's repo*), asked through `repos_of`, written
    into `Org.checkouts`. A path the org file already gives for the landing host is used as it
    stands and nothing is asked. A landing that cannot be told is `unlanded`, with the reason a
    start gives: where a heading lists the repo, its fix is a path under that heading; where none
    does, a checkout registered on that host."""
    for team in org.teams.values():
        if team.source is None or team.source == org.path or not team.repo:
            continue  # the org file's own: its `host:` places it
        repo = team.repo
        host, why = landing(team.name, org.place, here)
        org.landed[team.name] = (host, why)
        if host == here:
            continue
        team.host = host
        try:
            got = host_checkout(org, repo, host, repos_of)
        except OSError as e:
            org.unlanded[team.name] = (
                f"team {team.name}: `place:` puts it on {host}, whose registry could not be read ({e}) — "
                "nothing was started"
            )
            continue
        if isinstance(got, str):
            org.unlanded[team.name] = f"team {team.name}: `place:` puts it on {host}, whose registry {got}"
            continue
        org.checkouts.setdefault(repo, {})[host] = got


def host_checkout(org: Org, repo: str, host: str, repos_of: ReposOf | None) -> Path | str:
    """Where `repo` is checked out on `host`, as a team start finds it (§4.9 *The repo is the team's repo*): the path
    the org file gives under the repo's heading for that host, used as it stands with nothing asked; else the one
    entry of the host's registry, asked through `repos_of`, that is `repo`. Where the registry holds none or several,
    what it holds and the fix, in a start's words (*holds no checkout named …* — the caller says *whose registry*);
    a registry that cannot be read raises `OSError`."""
    if (at := org.checkout(repo, host)) is not None:
        return at
    p = org.heading(repo)
    fix = (
        f"add `{host}: <path>` under `projects.{p.name}.repos.{repo}` in org.yml"
        if p is not None
        else f"register the one checkout of {repo} on {host} (design §5 *Repos*)"
    )
    if repos_of is None:
        raise OSError("nothing here asks a host for its registry")
    found = _named(repos_of(host), repo)
    if len(found) == 1:
        return Path(found[0])
    held = f"holds {repo} {len(found)} times ({', '.join(found)})" if found else f"holds no checkout named {repo}"
    return f"{held} — {fix}"


def with_repos(  # noqa: C901 — TD-3726
    org: Org,
    roots: Collection[Path | str],
    *,
    repos_of: ReposOf | None = None,
    stand_in: Mapping[str, Path] | None = None,
    first_shape_off: bool | None = None,
) -> tuple[Org, list[str]]:
    """The org a client sees (design §4.9 *The org is an aggregate*, TD-229): `org` — the org file —
    plus the `teams:` of every checkout in `roots` (the host's repos registry), as each is checked
    out. `ao team` and the pages both read this one function, so they cannot disagree.

    A name two repos define is refused in both, each naming the other, and kept in `refused`: a
    team's name keys its settings and its badge, and the later repo winning silently is how a start
    would run the wrong team. The org file still wins a name over any repo (`shadowed`). A repo
    whose `.shiftlead.yml` cannot be read, or whose teams are refused, is skipped and named in the
    returned notes — one broken file must not empty the page or `ao team list`.

    Each repo's team is then given where it lands (`landing`, `_land`): the org file's `place:`,
    else this host, whose registry is what `roots` is. `repos_of` asks another host for its
    registry — the path of a placed team's checkout there — and is only called for a team that
    `place:` puts on another host. One that cannot be landed stays listed, `unlanded` saying why.

    `stand_in` maps a registry entry, as written, to the directory read in its place (`ao org check
    --root <dir>`, §4.7, TD-942): its `.shiftlead.yml` is the one at `<dir>`, under the registered
    checkout's name, and its checkout on this host is `<dir>`.

    After the cut-over (§4.9e *What decides which shape runs*, TD-2604) a repo file's `teams:` block is not
    read, so no repo adds a team, and a `place:` naming a team no repo defines is no note: a team's host is
    then `settings.yml`'s `host`. `first_shape_off` None reads the marker (`teamstore.first_shape_off`)."""
    marker: list[bool] = [] if first_shape_off is None else [first_shape_off]

    def off() -> bool:  # read only where a block or a `place:` asks: a bare home's read makes no directory
        if not marker:
            marker.append(teamstore.first_shape_off())
        return marker[0]

    notes: list[str] = []
    file_org = org
    stand_in = stand_in or {}
    found: list[tuple[repoconfig.RepoConfig, dict[str, Any], Path | None]] = []
    seen: dict[Path, None] = {}  # the registry's order: the first of two checkouts of one name is the one read
    stood: dict[str, Path] = {}  # repo name → the directory standing in for its checkout
    for root in roots:
        where = Path(root).expanduser().resolve()
        if where in seen:  # one checkout written twice (a trailing slash, a symlink) is one repo, not two
            continue
        seen[where] = None
        at = stand_in.get(str(root))
        if at is not None:
            stood[where.name] = Path(at).expanduser().resolve()
        try:
            cfg = repoconfig.load(Path(at if at is not None else root).expanduser())
        except (OSError, ValueError) as e:
            notes.append(f"{at if at is not None else root}: {str(e).strip(chr(34))}")
            continue
        if cfg.teams and cfg.root and not off():  # left from before the switch-over: `ao org check` names it
            found.append((cfg, dict(cfg.teams), where if at is not None else None))
    by_name: dict[str, list[Path]] = {}
    for cfg, teams, _ in found:
        for tname in teams:
            by_name.setdefault(str(tname), []).append(cfg.path or Path(cfg.root) / repoconfig.FILE)
    twice = {n: files for n, files in by_name.items() if len(files) > 1 and n not in org.teams}
    for cfg, teams, stands_for in found:
        mine = {k: v for k, v in teams.items() if str(k) not in twice}
        try:
            org = (
                merge_repo_teams(org, Path(cfg.root), mine, repoconfig.role_names(cfg), stands_for=stands_for)
                if mine
                else org
            )
        except (OSError, ValueError) as e:
            notes.append(f"{cfg.root}: {str(e).strip(chr(34))}")
    if org is file_org:  # a copy of our own before anything is written on it
        org = org.copy()
    here = hosts.local_host().name
    for where in seen:  # a repo no heading lists is its registered checkout's directory name (§4.9 *Teams*)
        if org.heading(where.name) is None:
            org.checkouts.setdefault(where.name, {}).setdefault(here, where)
    for rname, at in stood.items():  # over the registry's path and a heading's for this host alike (§4.7)
        org.checkouts.setdefault(rname, {})[here] = at
    if twice:
        for n, files in twice.items():
            org.refused[n] = (
                f"team {n!r} is defined twice — in {' and in '.join(map(str, files))} — so neither starts: "
                "a team's name is the org's; rename one (design §4.9 *Names are the org's*)"
            )
            notes.append(org.refused[n])
    _land(org, here, repos_of)
    notes.extend(org.unlanded.values())
    notes.extend(v for v in org.refused.values() if v not in notes)
    for tname, host in org.place.items():  # a mistyped name would otherwise place nothing, silently
        if not off() and tname not in org.teams and tname not in org.refused:
            notes.append(f"place.{tname}: no registered repo defines a team {tname!r} — nothing is placed on {host}")
    return org, notes


def with_settings(org: Org, teams: Mapping[str, Any] | None) -> Org:
    """`org` with each team's `teams.<team>.flow` from the home's `settings.yml` (§4.9c *What this replaces*, the first
    shape's "A team lists its flows, and the person picks one"), as the agent's `settings` read gives `teams`, and its
    `teams.<team>.size` on the team and each member line it names, whatever flow is picked (§4.9 *A team's
    size*, TD-1164), and its `teams.<team>.max` on the team (§4.9 *Scaling with the work*). A copy: the
    definition is read and cached elsewhere, and a setting is never written into it. A flow the team no
    longer lists is kept as read — `teams.current_flow` reads it as the first, and says so."""
    picked: dict[str, dict[str, Any]] = {}
    for name, t in (teams or {}).items():
        if not isinstance(t, dict) or name not in org.teams:
            continue
        got: dict[str, Any] = {}
        if t.get("flow"):
            got["flow"] = str(t["flow"])
        if isinstance(t.get("size"), dict):
            size = {str(k): v for k, v in t["size"].items() if isinstance(v, int) and not isinstance(v, bool)}
            lines = org.teams[name].members
            members = [dataclasses.replace(m, size=size[m.name]) if m.name in size else m for m in lines]
            got.update(size=size, members=members)
        ceiling = t.get("max")  # §4.9 *Scaling with the work*: `off`, or a map as `size`'s; absent, the defaults
        if ceiling == "off":
            got["max"] = "off"
        elif isinstance(ceiling, dict):
            got["max"] = {str(k): v for k, v in ceiling.items() if isinstance(v, int) and not isinstance(v, bool)}
        if got:
            picked[name] = got
    if not picked:
        return org
    out = copy.copy(org)
    out.teams = {n: dataclasses.replace(t, **picked[n]) if n in picked else t for n, t in org.teams.items()}
    return out


def with_home_settings(org: Org) -> Org:
    """`with_settings` from the home's own `settings.yml`, read here: a client that reads the org runs
    on the home (a node reads no org, §4.4a), and the agent's `settings` read is a person's own — so a
    session's `ao new --team` or a lead's start would otherwise compile a flow the person did not pick."""
    return with_settings(org, settings_mod.teams(settings_mod.load()))


def with_switched(
    org: Org,
    teams: Mapping[str, Any] | None,
    root: Path | str,
    here: str,
    checkouts: Mapping[str, Collection[str]] | None = None,
    registries: Mapping[str, Collection[str]] | None = None,
) -> Org:
    """`org` with each switched team of `teams` defined from its setting (§4.9d *A switched team is its setting*: a
    team is switched when `settings.yml` holds `teams.<team>.repo`), for the home's stage pass over one repo (TD-2403,
    TD-2417): `root` is this host's registered checkout of that repo (`agent_stage`'s pass gives it), `here` this
    host's name, `checkouts` each host's checkouts of the repo as the pass holds them (its registry's and its sessions'
    repos), and `registries` each node's registry's alone. After the cut-over a team made by **+ New team**, or one
    whose repo's `teams:` block is gone, has no other definition, and the pass would start no stage and write no
    built-in seat for it. The team's `repo`, `host` and `flow` are the setting's, never a first-shape definition's: a
    team the org file also defines keeps that definition's members' lines, seats and the rest, which a stage's launch
    reads for a supplement and profile, and takes those three from the setting. A repo's `teams:` block is not read
    here (the pass's org is `load`'s, the org file alone), so a team only a repo defines is made with no members. The
    repo's checkout on a host is the one the org file names under the repo's heading; else, on `here`, `root`; else,
    on another host, the one checkout of it that host's registry holds in `registries` (as `host_checkout` reads a
    registry), or, where the registry gave none, the one its sessions' repos in `checkouts` name; none where there are
    two or more. Two spellings of one path (a trailing slash, a doubled one) are one checkout. A copy: `org` is
    untouched."""
    made: dict[str, TeamDef] = {}
    for name, entry in (teams or {}).items():
        if not isinstance(entry, Mapping):
            continue
        repo = entry.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            continue  # not switched: the first shape's reading stands
        host = entry.get("host")
        flow = entry.get("flow")
        said = {
            "repo": repo.strip(),
            "host": host.strip() if isinstance(host, str) else "",
            "flow": flow.strip() if isinstance(flow, str) else "",
        }
        was = org.teams.get(str(name))
        made[str(name)] = dataclasses.replace(was, **said) if was is not None else TeamDef(name=str(name), **said)
    if not made:
        return org
    out = copy.copy(org)
    out.teams = {**org.teams, **made}
    out.checkouts = {repo: dict(by_host) for repo, by_host in org.checkouts.items()}
    for team in made.values():
        by_host = out.checkouts.setdefault(team.repo, {})
        by_host.setdefault(here, Path(root))
        for at in {**(checkouts or {}), **(registries or {})}:
            found = _one_checkout((registries or {}).get(at) or (checkouts or {}).get(at) or ())
            if at not in by_host and found is not None:
                by_host[at] = Path(found)
    return out


def _one_checkout(held: Collection[str]) -> str | None:
    """The one path `held` names, counting two spellings of one path (`/r/` and `/r`, `//r`) once, in its first
    spelling; None where it names none or two or more."""
    found: dict[str, str] = {}
    for p in held:
        found.setdefault(posixpath.normpath(str(p)), str(p))
    return next(iter(found.values())) if len(found) == 1 else None


# ── parsing ───────────────────────────────────────────────────────────────────────────────────


def _mapping(raw: Any, key: str) -> dict[Any, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{key} must be a mapping, not {type(raw).__name__}")
    return raw


def _str(raw: Any, key: str, default: str = "") -> str:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, str | int | float):
        raise ValueError(f"{key} must be a string, not {type(raw).__name__}")
    return str(raw)


def _opt_str(raw: Any, key: str) -> str | None:
    return None if raw is None else _str(raw, key)


def _project(name: str, raw: Any, key: str) -> Project:
    raw = _mapping(raw, key)
    _no_stray(raw, PROJECT_KEYS, key)
    repos: dict[str, dict[str, Path]] = {}
    for rname, by_host in _mapping(raw.get("repos"), f"{key}.repos").items():
        hosts_map = _mapping(by_host, f"{key}.repos.{rname}")
        repos[str(rname)] = {
            str(h): Path(_str(p, f"{key}.repos.{rname}.{h}")).expanduser() for h, p in hosts_map.items()
        }
    return Project(name, repos, title=_str(raw.get("title"), f"{key}.title"))


def _lane(raw: Any, key: str) -> list[str]:
    """`lane: free-pick`, `lane: TD-027,TD-019` or `lane: [TD-027, TD-019]` → the list, as `ao new
    --lane` takes it; the agent canonicalises the references at create."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [_str(r, key) for r in raw]
    return [r.strip() for r in _str(raw, key).split(",") if r.strip()]


def _count(raw: Any, key: str) -> int:
    if raw is None:
        return 1
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"{key} must be a positive integer, not {raw!r}")
    return raw


def _flag(raw: Any, key: str, default: bool) -> bool:
    if raw is None:
        return default
    if not isinstance(raw, bool):
        raise ValueError(f"{key} must be true or false, not {raw!r}")
    return raw


def _grants(raw: Any, key: str) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError(f"{key} must be a list of grants")
    grants = list(dict.fromkeys(_str(g, key) for g in raw))
    if bad := [g for g in grants if g not in GRANTS]:
        raise ValueError(f"{key}: unknown grant {bad[0]!r} (known: {', '.join(GRANTS)})")
    return grants


PROJECT_KEYS = ("repos", "title")
MANAGER_KEYS = ("role", "name", "profile", "lane", "brief", "grants", "unattended", "on_call")
# a member is never on call (§4.9): the key is the manager's alone, so on a member it is a stray one
MEMBER_KEYS = (*(k for k in MANAGER_KEYS if k != "on_call"), "count")
# a member that is `{team: <name>}` is refused by name, in the design's words (§4.9 *Teams*, TD-722, TD-775)
NO_NESTING = (
    "no team holds another — teams that work together are teams on one repo, or on repos under one heading, "
    "and settle things by mail: delete the entry and start that team on its own (design §4.9 *Teams*)"
)
TEAM_KEYS = ("repo", "manager", "techlead", "anchor", "seats", "members", "host", "entries", "flows")
# the ledger's `Type:` values (cadence §2.11), each a key `entries:` may carry (§4.9, TD-219)
ENTRY_TYPES = ("debt", "feature")
# the ledger's `Priority:` values, the Add entry form's **Priority** pick (§4.9, TD-851)
ENTRY_PRIORITIES = ("high", "medium", "low")
TECHLEAD_KEYS = ("name", "profile", "brief", "context")
DIRECTOR_KEYS = ("profile", "brief", "model", "logins")
TECHLEAD_ROLE = "techlead"
# `anchor:` on a team is retired (design §4.9b *No anchor seat*, §4.9 *A definition written before
# TD-722*, TD-757): kept among the keys so `anchor: false`, which says what is now true, is passed over;
# any other value is refused by `_team` in these words
ANCHOR_RETIRED = "`anchor:` is retired — the anchor seat is gone (§4.9b *No anchor seat*); delete the key"
# the seat ledger reads the person's own sessions and the unowned turns under these (§4.9 *Names are the org's*)
RESERVED = (INTERACTIVE, OUTSIDE)
SEAT_KEYS = ("name", "role", "trigger", "brief", "profile", "pool")
# A definition written before TD-722 (design §4.9): `projects:` on a team and `home:` on any of its
# sessions pass `_no_stray` so `_validate` can refuse them by name, saying the fix (`_refuse_old`)
OLD_TEAM_KEYS = ("projects",)
OLD_KEYS = ("home",)
TRIGGERS = ("asks", "prs", "every", "swept")
_DURATION = re.compile(r"[1-9]\d*[mhd]")


def _no_stray(raw: dict[str, Any], known: tuple[str, ...], key: str, old: tuple[str, ...] = ()) -> None:
    """A key nobody reads is a typo, and silence about it is how a manager's `brief:` disappears into
    a file that looks right (found while writing the first real org.yml, 2026-09-13). `old` keys pass
    here, and are refused by name, with their fix, where the definition is validated (TD-722)."""
    stray = sorted(k for k in raw if k not in known and k not in old)
    if stray:
        raise ValueError(f"{key}: unknown key(s) {stray}; known: {list(known)}")


def _old(raw: dict[str, Any], who: str, key: str, into: dict[str, Any]) -> None:
    """Keep `who`'s old `home:` (TD-722) in `into` for `_validate` to refuse, under `<who>.home`."""
    if "home" in raw:
        into[f"{who}.home"] = _str(raw["home"], f"{key}.home")


def _member(raw: Any, key: str, old: dict[str, Any], who: str) -> MemberDef:
    raw = _mapping(raw, key)
    if "team" in raw:
        raise ValueError(f"{key}.team: {NO_NESTING}")
    _no_stray(raw, MEMBER_KEYS, key, OLD_KEYS)
    _old(raw, who, key, old)
    role = _str(raw.get("role"), f"{key}.role")
    if not role:
        raise ValueError(f"{key}.role is required")
    return MemberDef(
        role=role,
        count=_count(raw.get("count"), f"{key}.count"),
        name=_str(raw.get("name"), f"{key}.name", default=role),
        lane=_lane(raw.get("lane"), f"{key}.lane"),
        brief=_opt_str(raw.get("brief"), f"{key}.brief"),
        profile=_opt_str(raw.get("profile"), f"{key}.profile"),
        grants=_grants(raw.get("grants"), f"{key}.grants"),
        unattended=_flag(raw.get("unattended"), f"{key}.unattended", default=True),
    )


def _team(name: str, raw: Any, key: str, *, source: Path) -> TeamDef:
    raw = _mapping(raw, key)
    _no_stray(raw, TEAM_KEYS, key, OLD_TEAM_KEYS)
    if name in RESERVED:
        raise ValueError(
            f"{key}: `{name}` is reserved — the seat ledger reads the person's own sessions as `interactive` "
            "and turns no session owns as `outside` (design §4.9 *Names are the org's*); rename the team"
        )
    if "anchor" in raw and raw["anchor"] is not False:
        raise ValueError(f"{key}: {ANCHOR_RETIRED}")
    old: dict[str, Any] = {}
    if "projects" in raw:  # a definition written before TD-722: read by `_validate`, with a warning
        projects = raw["projects"]
        if isinstance(projects, str):
            projects = [projects]
        if not isinstance(projects, list):
            raise ValueError(f"{key}.projects must be a list of project names")
        old["projects"] = [_str(p, f"{key}.projects") for p in projects]
    manager_raw = _mapping(raw.get("manager"), f"{key}.manager")
    if "pool" in manager_raw:
        raise ValueError(f"{key}.manager.pool: " + POOL_NOT_HERE.format(who="manager"))
    _no_stray(manager_raw, MANAGER_KEYS, f"{key}.manager", OLD_KEYS)
    _old(manager_raw, "manager", f"{key}.manager", old)
    manager_role = _str(manager_raw.get("role"), f"{key}.manager.role", default=DEFAULT_MANAGER_ROLE)
    if manager_role == PERSON and "on_call" in manager_raw:
        raise ValueError(f"{key}.manager.on_call: a person manages this team, so no session is started to fill")
    manager = ManagerDef(
        role=manager_role,
        name=_str(manager_raw.get("name"), f"{key}.manager.name", default=f"{name}-lead"),
        profile=_opt_str(manager_raw.get("profile"), f"{key}.manager.profile"),
        lane=_lane(manager_raw.get("lane"), f"{key}.manager.lane"),
        brief=_opt_str(manager_raw.get("brief"), f"{key}.manager.brief"),
        grants=_grants(manager_raw.get("grants"), f"{key}.manager.grants"),
        unattended=_flag(manager_raw.get("unattended"), f"{key}.manager.unattended", default=True),
        # a person's team starts nothing, so it is never on call whatever the default; and the default
        # is the `manager` role's alone — the one whose template has a seat's shape
        # (`repoconfig.ON_CALL_BRIEFS`): another role managing is a seat only where its definition says so
        on_call=manager_role != PERSON
        and _flag(
            manager_raw.get("on_call"),
            f"{key}.manager.on_call",
            default=ON_CALL_DEFAULT and manager_role == DEFAULT_MANAGER_ROLE,
        ),
    )
    members_raw = raw.get("members")
    if members_raw is None:
        members_raw = []
    if not isinstance(members_raw, list):
        raise ValueError(f"{key}.members must be a list")
    members = [_member(m, f"{key}.members[{i}]", old, f"members[{i}]") for i, m in enumerate(members_raw)]
    team = TeamDef(
        name,
        _str(raw.get("repo"), f"{key}.repo").strip(),
        manager,
        members,
        techlead=_techlead(name, raw.get("techlead"), f"{key}.techlead", old) if "techlead" in raw else None,
        seats=_seats(name, raw.get("seats"), f"{key}.seats", old),
        source=source,
        host=_str(raw.get("host"), f"{key}.host"),
        entries=_entries(raw.get("entries"), f"{key}.entries"),
        flows=_flows(raw.get("flows"), f"{key}.flows"),
        old=old,
    )
    _pool_names(team, f"{key}.seats")
    return team


def _pool_names(team: TeamDef, key: str) -> None:
    """A pool member's name that another record of the team holds is refused, naming its line (§4.9b
    *Where it is refused*): `qa-1` with `pool: [a, b]` makes `qa-1-p2`, which no other session or seat
    of the team may be called."""
    others = team.session_names(extras=False)  # at parse: `max` is not merged yet (`session_names`)
    for i, line in enumerate(team.seats):
        if not line.pool:
            continue
        rest = others + [r.name for j, s in enumerate(team.seats) if j != i for r in s.members()]
        for m in line.members():
            if m.name in rest:
                raise ValueError(
                    f"{key}[{i}].pool: its member {m.name} is the name of another session of the team — "
                    f"rename one (design §4.9b *A seat as an ordered pool*)"
                )


def _flows(raw: Any, key: str) -> list[str]:
    """`flows: [td, build-review]` (design §4.9c): flow names, each once. Whether each names a usable
    flow the team can follow is read with the team's repo (`teams.plan`)."""
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(f, str) and f.strip() for f in raw):
        raise ValueError(f"{key} must be a list of flow names, e.g. [td, build-review]")
    names = [f.strip() for f in raw]
    if twice := [n for n in dict.fromkeys(names) if names.count(n) > 1]:
        raise ValueError(f"{key}: {twice[0]!r} is listed twice")
    return names


def _entries(raw: Any, key: str) -> dict[str, str]:
    """`entries: {feature: <role>, debt: <role>}` (design §4.9, TD-219): either key optional; an
    unknown key is refused naming it, and so is a value that is not a role name. Whether the role
    resolves is `_validate`'s, which knows the org's roles."""
    raw = _mapping(raw, key)
    stray = sorted(str(k) for k in raw if k not in ENTRY_TYPES)
    if stray:
        raise ValueError(f"{key}: unknown key(s) {stray}; known: {list(ENTRY_TYPES)} (the ledger's Type)")
    out: dict[str, str] = {}
    for t in ENTRY_TYPES:
        if t in raw:
            role = _str(raw[t], f"{key}.{t}")
            if not role:
                raise ValueError(f"{key}.{t}: a role name, e.g. `techlead`")
            if role == PERSON:
                raise ValueError(f"{key}.{t}: {PERSON!r} is not a role a session takes")
            out[t] = role
    return out


def _director(raw: Any, key: str) -> DirectorDef:
    """`director: {profile, brief}` (design §5 `org.yml`, §4.9b *The director seat*, TD-642): the org file's
    alone, since a repo's `.shiftlead.yml` defines teams on its own repo and the director is no team's. Its
    name, trigger and grant are fixed, so a key for them is refused as a typo is; `director: {}` is a
    director on the defaults."""
    raw = _mapping(raw, key)
    _no_stray(raw, DIRECTOR_KEYS, key)
    order = raw.get("logins")
    if order is not None and (not isinstance(order, list) or not all(isinstance(x, str) and x for x in order)):
        raise ValueError(f"{key}.logins is the logins' keys in order, <tool>:<name> each (design §4.9e)")
    return DirectorDef(
        profile=_opt_str(raw.get("profile"), f"{key}.profile"),
        brief=_opt_str(raw.get("brief"), f"{key}.brief"),
        model=_opt_str(raw.get("model"), f"{key}.model"),
        logins=list(order or ()),
    )


def _techlead(team: str, raw: Any, key: str, old: dict[str, Any]) -> TechleadDef:
    """`techlead: {name, profile, brief, context}` (design §4.9b). No `role:` — the seat is the role —
    and no `grants:`: the preset holds none (identity alarms go to the person, §4.8a).
    `techlead: person` is refused as any non-mapping is."""
    raw = _mapping(raw, key)
    if "pool" in raw:
        raise ValueError(f"{key}.pool: " + POOL_NOT_HERE.format(who="techlead"))
    _no_stray(raw, TECHLEAD_KEYS, key, OLD_KEYS)
    _old(raw, "techlead", key, old)
    return TechleadDef(
        name=_str(raw.get("name"), f"{key}.name", default=f"{team}-techlead"),
        profile=_opt_str(raw.get("profile"), f"{key}.profile"),
        brief=_opt_str(raw.get("brief"), f"{key}.brief"),
        context=_opt_str(raw.get("context"), f"{key}.context"),
    )


def _seats(team: str, raw: Any, key: str, old: dict[str, Any]) -> list[SeatDef]:
    """`seats: [{name, role, trigger, brief, profile}]` (design §4.9b *Seats with a trigger*).
    `trigger` is `asks`, `{prs: <n>}`, `{every: <n>m|h|d}` or `{swept: <n>m|h|d}`, and is required: a
    seat nobody says when to fill is a member that never runs. A seat is a session and never `person`, and holds no
    `grants:` and no `lane:` — the design gives it none, so a key for them is refused as a typo is."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{key} must be a list")
    out: list[SeatDef] = []
    for i, item in enumerate(raw):
        skey = f"{key}[{i}]"
        item = _mapping(item, skey)
        _no_stray(item, SEAT_KEYS, skey, OLD_KEYS)
        _old(item, f"seats[{i}]", skey, old)
        role = _str(item.get("role"), f"{skey}.role")
        if not role:
            raise ValueError(f"{skey}.role is required")
        if role in (PERSON, DEFAULT_MANAGER_ROLE, TECHLEAD_ROLE):
            raise ValueError(
                f"{skey}.role: {role!r} is not a seat's role — a seat is a session its manager fills on a trigger "
                "(the techlead has its own `techlead:` key)"
            )
        trigger, after = _trigger(item.get("trigger"), f"{skey}.trigger")
        out.append(
            SeatDef(
                name=_str(item.get("name"), f"{skey}.name", default=f"{team}-{role}"),
                role=role,
                trigger=trigger,
                after=after,
                profile=_opt_str(item.get("profile"), f"{skey}.profile"),
                brief=_opt_str(item.get("brief"), f"{skey}.brief"),
                pool=_pool(item, trigger, skey),
            )
        )
    return out


def _pool(item: dict[str, Any], trigger: str, key: str) -> list[str]:
    """A `seats:` line's `pool:` (§4.9b *Where it is refused*): two or more profiles, in order, a profile
    repeating as often as it likes, on an `asks` line with no `profile:` beside it; [] for a line with none."""
    if "pool" not in item:
        return []
    raw = item["pool"]
    if "profile" in item:
        raise ValueError(f"{key}: pool: names its members' profiles — drop profile: beside it (design §4.9b)")
    if trigger != "asks":
        raise ValueError(
            f"{key}.pool: a pool is an asks seat's — its questions go to the first able member (design §4.9b)"
        )
    if not isinstance(raw, list) or not all(isinstance(p, str) and p.strip() for p in raw):
        raise ValueError(f"{key}.pool must be a list of profile names")
    if len(raw) < 2:
        raise ValueError(f"{key}.pool: a pool is two or more profiles — one is a seat's profile: (design §4.9b)")
    return [p.strip() for p in raw]


POOL_NOT_HERE = (
    "pool: is an asks seat's, under seats: — a {who} is one session (design §4.9b *A seat as an ordered pool*)"
)


def _trigger(raw: Any, key: str) -> tuple[str, str]:
    """`asks` | `{prs: <n>}` | `{every: <duration>}` | `{swept: <duration>}` → `(kind, value as written)`."""
    if raw is None:
        raise ValueError(f"{key} is required: `asks`, `{{prs: <n>}}`, `{{every: <n>m|h|d}}` or `{{swept: <n>m|h|d}}`")
    if raw == "asks":
        return "asks", ""
    if not isinstance(raw, dict) or len(raw) != 1 or next(iter(raw)) not in TRIGGERS[1:]:
        raise ValueError(
            f"{key}: expected `asks`, `{{prs: <n>}}`, `{{every: <n>m|h|d}}` or `{{swept: <n>m|h|d}}`, got {raw!r}"
        )
    kind, value = next(iter(raw.items()))
    if kind == "prs":
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key}.prs must be a whole number of PRs, 1 or more (got {value!r})")
        return "prs", str(value)
    # `swept` is parsed in `every`'s units (§4.9b *The sweep*)
    if not isinstance(value, str) or not _DURATION.fullmatch(value):
        raise ValueError(f"{key}.{kind} must be a duration like 30m, 6h or 1d (got {value!r})")
    return kind, value


# ── validation ────────────────────────────────────────────────────────────────────────────────


def _validate(org: Org, label: str) -> None:
    """The cross-references and the one-repo rule (§4.9 *Teams*), reported one at a time, first
    error first. A team written before TD-722 is refused here by name (`_refuse_old`)."""
    for team in list(org.teams.values()):
        key = f"{label}: teams.{team.name}"
        if team.old:
            _refuse_old(org, team, key)
        if not team.repo:
            raise ValueError(
                f"{key}.repo: a team works one repo — name it, `repo: <repo>`: a repo a project lists, "
                "or a registered checkout's directory name (design §4.9 *Teams*)"
            )
    _names_per_repo(org, label)


def _refuse_old(org: Org, team: TeamDef, key: str) -> None:
    """Refuse a definition written before TD-722 by name, saying the fix (design §4.9 *A definition
    written before TD-722*): its `projects:` and every `home:` name the repos it meant — the homes
    where any is written, else the projects' repos. One: *write `repo: <it>`*. More: the team spans
    them, and is to be split into a team per repo under their heading. There is no release of warnings."""
    projects = team.old.get("projects", [])
    for pname in projects:
        if pname not in org.projects:
            raise ValueError(f"{key}.projects: {pname!r} is not a defined project ({sorted(org.projects)})")
    homes = [v for k, v in team.old.items() if k.endswith(".home") and v]
    named = list(dict.fromkeys([*([team.repo] if team.repo else []), *homes]))
    if not homes:
        named = list(dict.fromkeys([*named, *(r for p in projects for r in org.projects[p].repos)]))
    if len(named) > 1:
        heading = org.heading(named[0])
        where = heading.name if heading is not None else (projects[0] if projects else named[0])
        raise ValueError(
            f"{key}: {team.name} spans {', '.join(named[:-1])} and {named[-1]}: a team works one repo — split it "
            f"into a team per repo under the {where} heading (design §4.9 *Teams*)"
        )
    gone = list(dict.fromkeys(["projects" if k == "projects" else "home" for k in team.old]))
    words = " and ".join(f"`{k}:`" for k in gone)
    fix = f"write `repo: {named[0]}`" if named else "write `repo: <repo>`"
    raise ValueError(
        f"{key}: {words} {'is' if len(gone) == 1 else 'are'} gone — {fix} (design §4.9 "
        "*A definition written before TD-722*)"
    )


def _names_per_repo(org: Org, label: str) -> None:
    """An agent's name is its repo's (design §4.9 *Names are the org's*): a session's id is
    `ao-<repo>-<name>`, so a name two teams on one repo both start is refused, naming both. Read at parse,
    before `max` is merged, so without the extras; `ao org check` reads them on the merged org."""
    for other, team, n in shared_names(org, extras=False):
        raise ValueError(
            f"{label}: teams {other} and {team.name} both start a session called {n!r} on {team.repo} — "
            f"an agent's name is its repo's; rename one (design §4.9 *Names are the org's*)"
        )


def shared_names(org: Org, extras: bool = True) -> list[tuple[str, TeamDef, str]]:
    """Each name two teams on one repo both start — `(the first team's name, the second team, the name)`,
    in definition order — with `extras` each line's and seat's extras among the names (§4.9 *Names are the
    org's*, *Names, the size and the ceiling*): what the parse refuses without them, and `ao org check` says of
    the merged org with them."""
    held: dict[tuple[str, str], str] = {}
    out: list[tuple[str, TeamDef, str]] = []
    for team in org.teams.values():
        for n in dict.fromkeys(team.started_names(extras)):
            other = held.setdefault((team.repo, n), team.name)
            if other != team.name:
                out.append((other, team, n))
    return out


def _entries_resolve(org: Org, team: TeamDef, key: str, repo_roles: Collection[str]) -> None:
    """Each role `entries:` names resolves (design §4.9, TD-219): a built-in preset, the org's
    `roles:`, an org role directory, a role the repo defines (its directories, design §4.9c), or one
    the team's own definition starts."""
    known = [*repoconfig.role_names(repoconfig.RepoConfig()), *org.roles, *repo_roles]
    known += [m.role for m in team.members if m.role] + [s.role for s in team.seats]
    for t, role in team.entries.items():
        if role not in known:
            raise ValueError(f"{key}.{t}: unknown role {role!r}; known: {', '.join(dict.fromkeys(known))}")


# ── Members… (design §4.9 *Add or remove a member from the team card*, TD-163, built by TD-172) ──

_KEY = re.compile(r"^(?P<ind>[ \t]*)(?P<key>[^\s#:][^:#]*?):[ \t]*(?P<rest>[^\n]*?)\s*$")
_ITEM = re.compile(r"^(?P<ind>[ \t]*)- (?P<body>.*?)\s*$")
_COUNT = re.compile(r"(\bcount:\s*)(\d+)")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _quiet(line: str) -> bool:
    """A blank line or a comment: neither ends a block nor belongs to it."""
    return not line.strip() or line.lstrip().startswith("#")


def _members_block(lines: list[str], team: str) -> tuple[int, list[tuple[int, dict[str, Any], bool]]]:  # noqa: C901 — TD-3726
    """Where `teams.<team>.members` is in the text, and its items: `(members line index, [(line index,
    the item parsed, whether it is one line)])`. Raises ValueError with the reason when the team or
    its block cannot be edited as one line (design §4.9)."""
    top = next(
        (i for i, ln in enumerate(lines) if _indent(ln) == 0 and re.match(r"^teams:\s*(#.*)?$", ln.rstrip())), None
    )
    if top is None:
        raise ValueError(f"org.yml has no teams: block to find {team} in")
    t_at = t_ind = child = None
    for i in range(top + 1, len(lines)):
        ln = lines[i]
        if _quiet(ln):
            continue
        if _indent(ln) == 0:
            break
        child = _indent(ln) if child is None else child  # the teams' own keys sit at the first indent
        if _indent(ln) != child:
            continue
        m = _KEY.match(ln.rstrip("\n"))
        if m and m["key"].strip().strip("'\"") == team:
            t_at, t_ind = i, _indent(ln)
            if m["rest"] and not m["rest"].startswith("#"):
                raise ValueError(f"team {team} is written on one line in org.yml — edit it by hand")
            break
    if t_at is None:
        raise ValueError(f"org.yml does not define a team {team}")
    m_at = m_ind = None
    for i in range(t_at + 1, len(lines)):
        ln = lines[i]
        if _quiet(ln):
            continue
        if _indent(ln) <= t_ind:
            break
        m = _KEY.match(ln.rstrip("\n"))
        if m and m["key"].strip() == "members":
            if m["rest"] and not m["rest"].startswith("#"):
                raise ValueError(f"team {team}'s members: is written on one line — edit it by hand")
            m_at, m_ind = i, _indent(ln)
            break
    if m_at is None:
        raise ValueError(f"team {team} has no members: block in org.yml — add the first member by hand")
    items: list[tuple[int, dict[str, Any], bool]] = []
    dash = None  # the items' own indent: a dash deeper than it is inside an item, not a new one
    for i in range(m_at + 1, len(lines)):
        ln = lines[i]
        if _quiet(ln):
            continue
        if _indent(ln) < m_ind or (_indent(ln) == m_ind and not ln.lstrip().startswith("- ")):
            break
        it = _ITEM.match(ln.rstrip("\n"))
        if dash is None and it is not None:
            dash = _indent(ln)
        if it is None or _indent(ln) != dash:
            if items:
                items[-1] = (items[-1][0], items[-1][1], False)  # a continuation: that item is multi-line
                continue
            raise ValueError(f"team {team}'s members: block is not a list of - items")
        try:
            body = yamltext.load(it["body"])
        except yaml.YAMLError:
            body = None
        items.append((i, body if isinstance(body, dict) else {}, isinstance(body, dict)))
    return m_at, items


def edit_members(  # noqa: C901 — TD-3726
    path: Path, team: str, *, add: dict[str, Any] | None = None, remove: int | None = None, role: str = ""
) -> str:
    """Add or remove one member of `team` in `org.yml`, **as text, in place** (design §4.9 *Add or
    remove a member from the team card*): comments, order and spacing stay, because nothing is
    re-serialised. **Add** (`{role, name, lane}`) appends one `- {role, name, lane}` line after the
    block's last item and never bumps a `count:`, which is the size's (§4.9 *Add member and Remove keep
    the definition's share*, TD-1165); a name the team's **sized** names already hold is refused.
    **Remove** (`remove`, the entry's index in the block, `role` its role, checked) deletes that whole
    line, whatever its count. Refused with the reason when the edit cannot be one
    line: a multi-line member, a team without a `members:` block. After the
    write the file is parsed again; a parse that fails restores the bytes and refuses, so a
    definition is never left unreadable. Returns what was done, in words."""
    if path.name == repoconfig.FILE:  # a repo's team is changed by PR (§4.9 *The org is an aggregate*, TD-229)
        raise ValueError(f"{path}: a repo's .shiftlead.yml is changed by PR — Members… edits the org file only")
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    lines = text.splitlines(keepends=True)
    m_at, items = _members_block(lines, team)
    if add is not None:
        want = str(add.get("role") or "")
        if not want:
            raise ValueError("a member needs a role")
        try:  # the names the line's sizes give, not its counts alone (§4.9 *A team's size*, TD-1165)
            held = with_home_settings(load(path)).teams[team].held_names()
        except Exception:  # an unreadable file is refused by the re-parse below, in its words
            held = []
        entry = {"role": want}
        if add.get("name"):
            entry["name"] = str(add["name"])
        if entry.get("name", want) in held:  # refused before anything is written (TD-268)
            raise ValueError(f"{team} already has {entry.get('name', want)}")
        lane = [str(x) for x in add.get("lane") or [] if str(x).strip()]
        if lane:
            entry["lane"] = lane
        flow = yaml.safe_dump(entry, default_flow_style=True, sort_keys=False, width=10_000).strip()
        if items:
            last = items[-1][0]
            ind = " " * _indent(lines[last])
            at = last + 1
            while at < len(lines) and not _quiet(lines[at]) and _indent(lines[at]) > _indent(lines[last]):
                at += 1  # past a multi-line last item's continuation
        else:
            ind = " " * (_indent(lines[m_at]) + 2)
            at = m_at + 1
        if at > 0 and not lines[at - 1].endswith("\n"):
            lines[at - 1] += "\n"
        lines.insert(at, f"{ind}- {flow}\n")
        did = f"added {entry.get('name') or want} ({want})"
    elif remove is not None:
        if not 0 <= remove < len(items):
            raise ValueError(f"team {team} has no member entry {remove + 1} — reload and try again")
        i, body, one = items[remove]
        if not one:
            raise ValueError(f"team {team}'s member entry {remove + 1} spans several lines — edit it by hand")
        if role and body.get("role") != role:
            raise ValueError(f"team {team}'s member entry {remove + 1} is not a {role} any more — reload and try again")
        del lines[i]  # the whole line: a count is the size's to lower (TD-1165)
        did = f"removed {body.get('name') or body.get('role')}"
    else:
        raise ValueError("nothing to edit: add or remove")
    path.write_text("".join(lines), encoding="utf-8")
    try:
        load(path)
    except Exception as e:
        path.write_bytes(raw)  # restored: a definition is never left unreadable (design §4.9)
        raise ValueError(f"the edit would not parse, so org.yml is as it was: {e}") from e
    return did
