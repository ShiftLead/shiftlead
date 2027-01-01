"""One repo's stage pass as the tick calls it (design §4.9c *The home acts only where no session will*, TD-2051).

`run` is the shiftlead half of the tick's wiring, reached through the `shiftlead.home_calls` entry point `stage_tick`
because `sessionorc` never imports `shiftlead`. The home passes what only it holds (its graph of sessions, the nodes
whose snapshot has arrived, every node's checkouts of the repo, the repo's pull request reading and ledger rows, its
`host` record's teams) and the switched teams of the repo from `settings.yml`; `run` reads the rest once from the repo
itself (the ledger at origin's default branch, the protected files, each team's flow and its check, the person) and
takes `stage_pass.repo_pass`. What one repo's passes keep between them (`Kept`) is the caller's to hold.

The pass is four sweeps, in the order a short room on a host is shared in (§4.9 *The order a short room is shared
in*, TD-2512): every team's open records (`repo_pass`'s `open`); then the built-in seats' records and, given the repo
reading's work orders, pull request orders and boards, the two seats' passes over their jobs (`stage_job_tick`,
TD-2053); then every team's new entries (`repo_pass`'s `new`); last, act 6 over the started teams' audits
(`stage_audit_pass`, TD-2053), a rested run's note to the person being the caller's. With no orders there are no jobs.
Each team's `Room` is read once, as the pass begins, and carried to its open records', its new entries' and its
audits' sweeps, whether or not the team's entries can be read; the hosts
that refused a start for room (`room_out`) hold every later start of the pass there. The pass says what it held for
room, did not read and settled (`accounts`).

A session starts only for a started team (`stage_start.team_started`, the home's started mark in the `host` record's
teams, TD-2065), and a team is read only after the cut-over, when the caller passes it.
"""

from __future__ import annotations

import dataclasses
import functools
import logging
import re
import subprocess
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import board, builtinstore, gitinfo, ledger, paths, promote, reports, teamstore, witness, workorders
from sessionorc import ledgerboard as lb
from sessionorc import settings as settings_mod
from sessionorc.models import Session
from shiftlead import (
    code_size,
    coverage,
    flow3,
    homes,
    stage_audit_add,
    stage_audit_measure,
    stage_audit_pass,
    stage_audit_start,
    stage_end,
    stage_explain,
    stage_job,
    stage_job_pass,
    stage_job_tick,
    stage_merge,
    stage_notices,
    stage_pass,
    stage_seats,
    stage_size,
    stage_start,
    stage_work,
)
from shiftlead import org as orgmod
from shiftlead.stage_fetch import (
    KeptLedger,
    TeamFlow,
    carries_branch,
    entry_on,
    flow_doc_of,
    held_read,
    kept_ledger,
    ledger_read,
    protected_at,
    pushed_branches,
    repo_flows_at,
    rows_of,
    sessions_read,
    team_flow,
    with_merging,
)
from shiftlead.stage_pass import Reach, RepoPass, RepoState
from shiftlead.stagerecord import ANY, StageStore, StateError, stage_words
from shiftlead.statebranch import NOWHERE, Elsewhere

log = logging.getLogger(__name__)


@dataclass
class Kept:
    """What one repo's passes keep from one to the next: `repo_pass`'s own state, the gate and land, whose gate
    keeps what it passed for the merge that follows it, and the pull requests the home read merged or closed."""

    state: RepoState = field(default_factory=RepoState)
    gate_land: tuple[stage_merge.Gate, stage_merge.Land] | None = None
    # the pull requests of `merging` records read merged or closed by their number, by number, kept while the repo's
    # pull request reading still shows them open (`with_merging`, TD-2579)
    shut: dict[int, dict[str, Any]] = field(default_factory=dict)
    ledger: KeptLedger | None = None  # the ledger at the default branch's commit, while neither it nor the path moves


def flow_file(root: Path | str, name: str) -> tuple[Path, str, Path | None] | None:
    """Where the format-3 flow `name` is: `(its file, its place, the repo root for a repo's)`. A built-in's name is
    resolved in the package (§4.9e *After the cut-over a built-in flow's name is resolved in `shiftlead/flows3/`*),
    then the org's over the repo's (§4.9c *Where flows and roles live*): the first that holds the file is the flow,
    whatever its format, which `flow_now` then refuses where it is not format 3. A name that could leave the flows'
    directory (empty, holding `/`, or starting `.`) is no flow, as `flowdefs.find` reads it. None: not found."""
    if name in flow3.BUILTIN:
        return flow3.PACKAGE_DIR / name / flow3.FILE, "package", None
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    for d, place, repo in (
        (paths.home() / "flows" / name, "org", None),
        (Path(root) / flow3.REPO_DIR / name, "repo", Path(root)),
    ):
        if (d / flow3.FILE).is_file():
            return d / flow3.FILE, place, repo
    return None


def flow_now(
    root: Path | str, name: Any, *, ref: str | None = None, team: str = "", node: str | None = None
) -> tuple[str | None, tuple[str, ...]]:
    """`repo_pass`'s `flows` value for a team whose flow is `name`: its text as read now and its check's problems.
    A flow not found, or unreadable, is `(None, why)`, so the team runs its last good copy.

    With `ref`, origin's default branch, a built-in is the flow as the repo's `.shiftlead.yml` there sets its audits
    (§4.9c *A repo sets a built-in flow's audits without copying it*, TD-3160), and `stage_pass.UNREAD` where git could
    not read that file. Without one it is the flow as defined: for a caller that reads only stages, which no repo sets,
    and for `login_prompts` where git cannot read the settings (an audit a repo adds may write `prompts:`). `node`
    is the host of `team` where that is not the home: an audit with `coverage:` is then a problem of a flow of any
    place, since the home measures on its own host."""
    if not isinstance(name, str) or not name.strip():
        return None, ("the team names no flow",)
    got = flow_file(root, name)
    if got is None:
        return None, (f"flow {name} is not found",)
    file, place, repo = got
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return None, (f"flow {name} could not be read ({type(e).__name__})",)
    if not flow3.is_format3(text):
        return None, (f"flow {name} ({file.parent}) is not a format-3 flow",)
    if place == "package" and ref is not None:
        settings = repo_flows_at(root, ref)
        if settings is None:
            return stage_pass.UNREAD
        laid = flow3.lay(name, text, settings)
        text, doc, problems = laid.text, laid.doc, laid.problems
    else:
        problems = flow3.check_text(text, place=place, flow_dir=file.parent, repo_root=repo).problems
        doc = flow_doc_of(text)
    measured = flow3.coverage_on_node(doc, team, node) if node else None
    return text, (*problems, *([measured] if measured else ()))


def _node_of(entry: Mapping[str, Any], local: str) -> str | None:
    """The team's host where it is not the home (`local`), else None."""
    host = str(entry.get("host") or local)
    return host if host != local else None


Flow = tuple[str | None, tuple[str, ...]]  # a team's flow as `flow_now` reads it: its text and its check's problems


def login_prompts(login: str, doc: Mapping[str, Any] | None = None, roots: Iterable[str] | None = None) -> set[str]:
    """The `prompts` words a login's sessions may launch under on a switched home (§4.3 *The third adapter: Grok
    Build*'s `doctor_profiles`, TD-2973): the `ask` and `all` of every stage and audit of the flow of each switched team
    of `settings.yml` (`doc`) whose logins list `login`. A team's flow is found as the stage pass finds it, a repo's
    in the registered checkout (`roots`) named as the team's repo; a flow that cannot be read adds nothing."""
    doc = settings_mod.load() if doc is None else doc
    if roots is None:
        from sessionorc import hosts

        roots = hosts.local_host().repos()
    by_name = {Path(r).name: Path(r) for r in roots}
    teams = doc.get("teams")
    words: set[str] = set()
    for team, entry in teams.items() if isinstance(teams, Mapping) else ():
        if not isinstance(entry, Mapping) or not teamstore.switched(doc, str(team)):
            continue
        if login not in (entry.get("logins") or ()):
            continue
        root = by_name.get(str(entry.get("repo")).strip(), Path("/nonexistent"))
        name = entry.get("flow")
        # a built-in as the repo sets it, for an audit it adds may write `prompts:` (TD-4124); as it is defined where
        # git cannot read the settings
        now = flow_now(root, name, ref=f"origin/{gitinfo.default_branch(root)}") if root.is_dir() else stage_pass.UNREAD
        flow = flow_doc_of((flow_now(root, name) if now == stage_pass.UNREAD else now)[0]) or {}
        for raw in (*(flow.get("stages") or ()), *(flow.get("audits") or ())):
            if isinstance(raw, Mapping) and (word := flow3.prompts_of(raw)):
                words.add(word)
    return words


def second_look(
    root: Path,
    team: str,
    pick: Any,
    flow: Flow,
    call: Callable[..., Any],
    ref: str,
    *,
    store: StageStore | None = None,
    copy: str | None | object = ANY,
    settings: Callable[[], Mapping[str, Any] | None] | None = None,
    node: str | None = None,
) -> Callable[[str | None], str | None]:
    """The readings an offer's second look takes again, under the repo's lock, once its session is created (§4.9c act
    5, TD-2587): what moved of them since the pass read them, or None. Every offer reads the team's flow pick (its
    `flow` in `settings.yml`, `pick` as the pass read it) and the flow as read now (`flow_now` at `ref`, for a team on
    `node` where that is given, `flow` as the pass read it: a reading of the repo's settings that has turned unread
    differs, so the offer is the next pass's); with `store`, the team's copy of its flow, against `copy` (a job's and an
    audit's: the copy their flow was read from, `_docs`); that the team is started (`host`, asked again), so a Stop
    during the create is read for an entry, a job and an audit alike; and given an entry `tid`, that the entry stands
    open under that id in the ledger at `ref` as the checkout now holds it."""

    def look(tid: str | None = None) -> str | None:
        teams = ((settings or settings_mod.read)() or {}).get("teams")
        entry = teams.get(team) if isinstance(teams, Mapping) else None
        if not isinstance(entry, Mapping) or entry.get("flow") != pick:
            return f"team {team}'s flow pick moved"
        if flow_now(root, pick, ref=ref, team=team, node=node) != flow:
            return f"team {team}'s flow {pick} moved"
        if store is not None and copy is not ANY and store.flow(team) != copy:
            return f"team {team}'s copy of its flow moved"
        if not stage_start.team_started((call("host") or {}).get("team_marks"), team):
            return f"team {team} is not started"
        if tid is None:
            return None
        read = ledger_read(root, ledger.ledger_path(root), ref)
        standing = entry_on(root, ref, read, tid).ledger if read is not None else None
        if standing is None or standing.entry != "open":
            return f"{tid} does not stand open under that id in the ledger at {ref}"
        return None

    return look


def _reach(
    call: Callable[..., Any],
    root: Path,
    entry: Mapping[str, Any],
    local: str,
    kept: Kept,
    team: str,
    org: Callable[[], orgmod.Org | None],
    doc: Mapping[str, Any],
    look: Callable[[str | None], str | None] | None = None,
    room_out: dict[str, dict[str, Any]] | None = None,
    whose: stage_end.Whose | None = None,
    pressed_on: Mapping[str, str] | None = None,
) -> Reach:
    """`team`'s `Reach`: the repo's one gate and land, kept between passes, and the session half through the host
    agent's `call`, launching from `doc`, the flow the pass runs — the last good copy while the team's flow fails its
    check (§4.9c). A stage's own brief is read from the flow's directory as found now; with no flow file found, only
    a standard brief can be read, so a stage naming its own fails its start. A team the org does not define can start
    nothing (the launch on a login is TD-2068's); its holders are still claimed and ended through the home. `org`
    reads the org once per pass, at the first team that asks."""
    if kept.gate_land is None:
        kept.gate_land = stage_merge.gate_and_land(root)
    gate, land = kept.gate_land
    forge = stage_end.ForgeFacts(root, whose)
    read = org()
    teamdef = read.teams.get(team) if read is not None else None
    if teamdef is None:
        return Reach(
            gate=gate,
            land=land,
            start=lambda _key, _work: None,
            claim=lambda holder, tid: stage_start.claim(call, holder, tid),
            end=lambda holder: stage_start.end(call, holder),
            finish=lambda holder, stamp: stage_start.finish(call, holder, stamp),
            head=stage_merge.head_of(root),
            close_ended=lambda holder, why: stage_start.close_ended(call, holder, why),
            nudge=lambda holder, rest, line: stage_start.nudge(call, holder, rest, line),
            forge=forge,
        )
    host = str(entry.get("host") or local)
    at = flow_file(root, str(entry.get("flow") or ""))
    place, flow_dir = (at[1], at[0].parent) if at is not None else ("package", None)
    got = stage_pass.reach_for(
        call,
        read,
        teamdef,
        dict(doc),
        gate,
        land,
        head=stage_merge.head_of(root),
        room_out=room_out,
        forge=forge,
        host=host,
        here=local,
        place=place,
        flow_dir=flow_dir,
        pressed_on=pressed_on,
    )
    return dataclasses.replace(got, look=look) if look is not None else got


def sorter_create(directory: Path) -> dict[str, Any]:
    """The sorter's record as the home writes it (`stage_seats.sorter_create`), reached through this entry point."""
    return stage_seats.sorter_create(directory)


def sorter_brief() -> str:
    """The sorter's brief (`stage_seats.sorter_brief`), read at each fill."""
    return stage_seats.sorter_brief()


def run(  # noqa: C901 — TD-3724
    *,
    root: Path | str,
    teams: Mapping[str, Mapping[str, Any]],
    entries: Collection[Mapping[str, Any]],
    prs: Mapping[str, Any] | None,
    graph: Mapping[str, Session],
    snapshotted: Collection[str],
    checkouts: Mapping[str, Collection[str]],
    host_teams: Mapping[str, Any] | None,
    local: str,
    call: Callable[..., Any],
    kept: Kept,
    now: datetime | None = None,
    orders: Collection[Mapping[str, Any]] | None = None,
    pr_orders: Collection[Mapping[str, Any]] | None = None,
    boards: Mapping[str, Any] | None = None,
    registries: Mapping[str, Collection[str]] | None = None,
    unserved: Collection[str] = (),
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None,
    whose: stage_end.Whose | None = None,
    branch_of_homes: homes.Branch | None = None,
    home: str = "",
    home_teams: Collection[str] = (),
    live_commit: str = "",
) -> RepoPass | None:
    """One pass over the switched `teams` of the repo at `root` (`settings.yml`'s `teams.<team>` whose `repo` is it).
    None: the repo's ledger or its person could not be read, so no record of it is read this pass. A gate the pass
    runs takes as long as the cadence check does, so the caller runs this in a thread of its own. With `orders` and
    `pr_orders` (`teamrun.work_orders` and `pr_orders` of the repo reading) and its `boards`, the built-in seats' jobs
    are passed over after the teams (`jobs`); without them, they are not. `registries` is each node's registry's
    checkouts of the repo, apart from `checkouts`, which adds its sessions' repos. `unserved` is the home's reading's
    lack words where the repo reads unserved (§5 *The seams*): then no team reads as started, so no entry, next stage
    or audit is offered, and no `merging` record's gate is run; the rest of the pass runs as on any (§4.9d *A team
    whose repo is unserved is not started*, TD-2936). `disk_full` is each host's full temporary disk spells, by host
    (§4.6, §4.9c act 4, TD-3461). `branch_of_homes` is the homes' files as the homes' step read them and `home` this
    home's id (§4.4c): the jobs' records of another home's team, or of one nobody lists, are left as they are; `teams`
    holds this home's alone, which the caller has seen to. A `Team:` line is then read against this home's teams
    (`home_teams`) and every listed home's, and against the ledger's declared names where no homes' files were read.
    `live_commit` is this home's live commit of the repo, "" unknown, which a live check is offered against where
    another home is listed and each has a copy of its own (§4.4c)."""
    root = Path(root)
    elsewhere = homes.not_mine(home, branch_of_homes, now)
    there = homes.elsewhere(home, branch_of_homes, now)

    def ours() -> bool:  # asked in the span of the write a shared duty begins with (§4.4c)
        return homes.ours(store, home)

    begins = None
    if branch_of_homes is not None:
        begins = functools.partial(homes.begins_here, home, branch_of_homes, now=now)
    moves_to = None
    if branch_of_homes is not None:
        moves_to = tuple(sorted({*teams, *home_teams, *homes.listed_teams(branch_of_homes, now)}))
    served = not unserved
    now = now or datetime.now(UTC)
    try:
        branch = gitinfo.default_branch(root)
        ref = f"origin/{branch}"
        prs, kept.shut = _merging_read(root, branch, prs, kept.shut)
        if pr_orders is not None and kept.shut:  # a pull request read merged or closed asks for no job
            pr_orders = [o for o in pr_orders if o.get("pr") not in kept.shut]
        # after `_merging_read`, which fetches the branch where a pull request has merged (§4.4 *A stage pass uses
        # again what has not moved*)
        at = kept.ledger = kept_ledger(root, ledger.ledger_path(root), ref, kept.ledger)
        if at is None:
            log.warning("the stage pass of %s: its ledger could not be read at %s", root, ref)
            return None
        person = stage_end._person_of(root)
        protected = protected_at(root, ref)
    except stage_end.Refused as e:
        log.warning("the stage pass of %s: %s", root, e)
        return None
    except Exception:  # noqa: BLE001 — a repo that cannot be read this pass is read again on the next
        log.exception("the stage pass of %s could not read the repo", root)
        return None
    sessions = sessions_read(graph, snapshotted)
    held_off: frozenset[str] = frozenset()  # live checks this home offers to no session this pass
    pressed_on: Mapping[str, str] = {}  # those whose press another home's log holds, by that home's name
    if branch_of_homes is not None:
        away, pressed_on = _pressed_checks(root, ref, entries, branch_of_homes, home, now)
        held_off = away
        if homes.services(branch_of_homes, home, now) is not None:
            held_off |= _not_live_checks(root, ref, entries, live_commit)
    flows = {
        team: flow_now(root, entry.get("flow"), ref=ref, team=team, node=_node_of(entry, local))
        for team, entry in teams.items()
    }

    pushed: list[frozenset[str] | None] = []  # origin's branches, read once a pass and only when a record needs them
    by_name: dict[str, Mapping[str, Any] | None] = {}  # a switched record's old flow, read once a pass by its name

    def named(name: str) -> Mapping[str, Any] | None:
        if name not in by_name:
            by_name[name] = flow_doc_of(flow_now(root, name)[0])
        return by_name[name]

    def facts(team: str, flow: TeamFlow, records: Mapping[str, Any]) -> Any:
        branches: frozenset[str] | None = frozenset()
        if carries_branch(records):
            if not pushed:
                pushed.append(pushed_branches(root))
            branches = pushed[0]
            if branches is None:  # a moved entry whose branch cannot be seen is not offered afresh in its place
                log.warning("the stage pass of %s: origin's branches could not be read", root)
                return None
        try:
            jobs = stage_job.named_prs(store.seen_jobs())
        except (StateError, ValueError):  # an entry whose pull request a job may hold is not told from one that waits
            log.exception("the stage pass of %s: the job records could not be read", root)
            return None
        return stage_pass.repo_facts(
            root,
            at.commit,
            at.read,
            index=at.index,
            person=person,
            team=team,
            now=now,
            flow=flow,
            entries=[dict(e) for e in entries],
            prs=prs,
            read_one=lambda n: reports.pr_state_row(root, n),
            records=records,
            sessions=sessions,
            checkouts=checkouts,
            local=local,
            host_teams=host_teams,
            protected=protected,
            branches=branches,
            started=served and stage_start.team_started(host_teams, team),
            named=named,
            limits=stage_size.limits(teams.get(team)),
            gates=served,
            jobs=jobs,
            disk_full=disk_full,
            moves_to=moves_to,
            there=there,
            held_off=held_off,
        )

    held: list[orgmod.Org | None] = []

    def org() -> orgmod.Org | None:
        if not held:
            try:
                # a switched team is its setting, its checkout on each host the pass holds (§4.9d, TD-2403, TD-2417)
                held.append(orgmod.with_switched(orgmod.load(), teams, root, local, checkouts, registries))
            except Exception:  # noqa: BLE001 — an unreadable org starts nothing; holders are still claimed and ended
                log.exception("the org could not be read for the stage pass of %s", root)
                held.append(None)
        return held[0]

    # the hosts that refused a start of this pass for room, shared by its stages', jobs' and audits' starts and kept
    # for this pass alone (§4.9 *Room on a host*, TD-2512); each team's one `Room` for the pass, in `carry`
    room_out: dict[str, dict[str, Any]] = {}

    def reach(team: str, doc: Mapping[str, Any]) -> Reach:
        entry = teams.get(team) or {}
        look = (
            second_look(root, team, entry.get("flow"), flows[team], call, ref, node=_node_of(entry, local))
            if team in flows
            else None
        )
        return _reach(call, root, entry, local, kept, team, org, doc, look, room_out, whose, pressed_on)

    store = StageStore(root)
    try:  # origin is asked for the state branch's tip once, at the pass's start (§4.9c *The records are read once*)
        store.ask()
    except StateError:  # every read that must ask raises in its turn, as each did before
        log.warning("the stage pass of %s: origin's state branch could not be read", root, exc_info=True)
    _retire_lines(store, root, boards)  # before the jobs' pass, which reads no board line (§4.4b)
    # each team's one `Room` for the pass, read as it begins and whether or not its entries can be read, carried to
    # its sweeps and its audits (§4.9 *Room on a host*, TD-2512)
    carry = stage_pass.Carry(
        rooms=stage_pass.read_rooms(store, flows, {t: stage_size.limits(e) for t, e in teams.items()})
    )
    # the four sweeps, in the order a short room is shared in (§4.9 *The order a short room is shared in*, TD-2512):
    # every team's open records, the seats' records and jobs, every team's new entries, then the audits
    stage_pass.repo_pass(
        store, kept.state, flows, facts, sessions, reach, local=local, now=now, which="open", carry=carry
    )
    _seat_records(call, root, org, teams, graph, host_teams, local)
    jobs: dict[str, Any] | None = None
    waits: list[dict[str, dict[str, Any]] | None] = []
    if orders is not None and pr_orders is not None:
        try:
            if kept.gate_land is None:  # the repo's one gate and land, the teams' pass's own where it made them
                kept.gate_land = stage_merge.gate_and_land(root)
            jobs = _jobs(
                store,
                root,
                teams,
                flows,
                orders,
                pr_orders,
                boards,
                prs,
                entries,
                sessions,
                checkouts,
                local,
                call,
                org,
                now,
                gate_land=kept.gate_land,
                host_teams=host_teams,
                waits=waits,
                ref=ref,
                room_out=room_out,
                protected=protected,
                disk_full=disk_full,
                elsewhere=elsewhere,
                there=there,
                ours=ours,
                begins=begins,
                gone=homes.listed_by_none(branch_of_homes),
                text_of=lambda tid: entry_on(root, ref, at.read, tid, at.index).text,
            )
        except Exception:  # noqa: BLE001 — the jobs' pass failing is a log line and never the teams' pass
            log.exception("the job pass of %s failed", root)
    got = stage_pass.repo_pass(
        store, kept.state, flows, facts, sessions, reach, local=local, now=now, which="new", carry=carry, ours=ours
    )
    audits: tuple[stage_audit_pass.AuditStep, ...] | None = None
    visited: list[str] = []
    try:
        audits = _audits(
            store,
            root,
            ref,
            teams,
            flows,
            sessions,
            local,
            call,
            org,
            now,
            host_teams if served else {},  # an unserved repo's audits start for no team (TD-2936)
            rooms=carry.rooms,
            room_out=room_out,
            visited=visited,
            gate_land=kept.gate_land or stage_merge.gate_and_land(root),
            disk_full=disk_full,
            branch_of_homes=branch_of_homes,
            home=home,
        )
        got = dataclasses.replace(got, audits=audits)
    except Exception:  # noqa: BLE001 — the audits' pass failing is a log line and never the teams' pass
        log.exception("the audit pass of %s failed", root)
    if jobs is not None:
        # records that were not read keep the home's last reading (None), never an empty one
        got = dataclasses.replace(got, jobs=jobs, board_waits=waits[0] if waits else None)
    got = dataclasses.replace(got, **accounts(got, jobs, audits, visited))
    if orders is not None:  # derived once every sweep is done, over the records as they left them (§4.4b)
        got = dataclasses.replace(got, notices=_notices(store, root, flows, orders, prs, branch_of_homes, home))
    got = dataclasses.replace(got, taken=_taken(store, root, entries, prs, sessions, checkouts, local, there))
    got = dataclasses.replace(got, explained=_explained(store, root))
    fresh = now or datetime.now(UTC)
    refused = {t: why for t, (at, why) in kept.state.refusals.items() if fresh - at < stage_pass.CLAIM_RETRY}
    got = dataclasses.replace(got, start_refused=refused)
    if pr_orders is None:
        return got
    started = [t for t in teams if served and stage_start.team_started(host_teams, t)]
    waits_on = _pr_waits(
        store,
        root,
        teams,
        flows,
        pr_orders,
        prs,
        entries,
        sessions,
        local,
        call,
        now,
        person=person,
        started=started,
        held=got.held,
        elsewhere=homes.record_elsewhere(home, branch_of_homes, now),
        begins=begins,
        checkouts=checkouts,
        branch_of_homes=branch_of_homes,
        given=_given(home, branch_of_homes, now),
        gone=homes.listed_by_none(branch_of_homes),
    )
    return dataclasses.replace(got, pr_waits=waits_on)


EVENT_LIVE = re.compile(r"^\*\*(Event \(live[^)]*\)):\*\*", re.M | re.I)


def _show(root: Path, spec: str) -> str | None:
    cp = subprocess.run(
        [*gitinfo.GIT, "-C", str(root), "show", spec], capture_output=True, text=True, timeout=30, check=False
    )
    return cp.stdout if cp.returncode == 0 else None


def _pressed_checks(
    root: Path, ref: str, entries: Collection[Mapping[str, Any]], branch: homes.Branch, home: str, now: datetime
) -> tuple[frozenset[str], dict[str, str]]:
    """Of the `Kind: live-check` entries, those this home leaves for now to the home that saw the press they waited
    on, and each whose press this home's log does not hold, by the name of the home whose does (§4.4c *A wait each
    home answers from its own log*). An entry or a log that cannot be read orders nothing."""
    me, others = homes.press_names(branch, home, now)
    where = ledger.ledger_path(root).removesuffix(".md")
    today = now.astimezone(UTC).date()
    held: set[str] | None = None
    away: set[str] = set()
    pressed: dict[str, str] = {}
    for e in entries:
        if e.get("kind") != "live-check":
            continue
        tid = str(e.get("id"))
        try:
            text = _show(root, f"{ref}:{where}/{tid}.md")
            if not text:
                continue
            if held is None:
                held = {str(r.get("id")) for r in witness.records()}
            got = homes.press_offer(text, me=me, held=held, others=others, today=today)
        except (OSError, ValueError, lb.Refused, subprocess.TimeoutExpired):
            log.warning("which home saw the press %s waited on could not be read in %s", tid, root, exc_info=True)
            continue
        if got.made_on:
            pressed[tid] = got.made_on
        if not got.may:
            away.add(tid)
    return frozenset(away), pressed


def _not_live_checks(root: Path, ref: str, entries: Collection[Mapping[str, Any]], live: str) -> frozenset[str]:
    """The `Kind: live-check` entries this home leaves (§4.4c *Its own copy each*): in a repo with `each_home`, each
    whose file on main has an `event (live…)` section that is not in that file at this home's live commit, or whose live
    commit is unknown. One with no such section, and any in a repo whose live copy is one for all, is offered as any
    other is. A block that cannot be read says each home has its own, the safe side: the entry waits."""
    try:
        block = promote.block(root, ref)
    except ValueError:
        log.warning("the promote block of %s could not be read for its live checks", root, exc_info=True)
        block = {"each_home": True}
    if not (block or {}).get("each_home"):
        return frozenset()
    where = ledger.ledger_path(root).removesuffix(".md")
    out: set[str] = set()
    for e in entries:
        if e.get("kind") != "live-check":
            continue
        tid = str(e.get("id"))
        try:
            text = _show(root, f"{ref}:{where}/{tid}.md")
            sections = EVENT_LIVE.findall(text or "")
            if not sections:
                continue
            built = _show(root, f"{live}:{where}/{tid}.md") if live else None
        except (OSError, subprocess.TimeoutExpired):
            log.warning("whether the build %s waits on is live in %s could not be read", tid, root, exc_info=True)
            out.add(tid)
            continue
        have = {s.casefold() for s in EVENT_LIVE.findall(built or "")}
        if any(s.casefold() not in have for s in sections):
            out.add(tid)
    return frozenset(out)


def _taken(
    store: StageStore,
    root: Path,
    entries: Collection[Mapping[str, Any]],
    prs: Mapping[str, Any] | None,
    sessions: Any,
    checkouts: Mapping[str, Collection[str]],
    local: str,
    there: Elsewhere = NOWHERE,
) -> dict[str, dict[str, Any]] | None:
    """The entries whose work has begun, so no pass offers them afresh (design §4.4 *Work already begun is counted
    apart*): one mark for each open stage record of any team, else one for each entry whose open pull request the
    offer waits on (`stage_work.entry_work` reads `wait` or `unread`, with the held pull requests and the jobs' the
    offer is called with). Where a node's sessions are unread no pull request reads as held, as no entry is offered
    afresh then anyway. A claim is the home's to mark, from its own records. None where the records or the pull
    requests cannot be read: the home keeps its last answer."""
    rows = rows_of(prs, (), lambda _n: None)
    if rows is None:
        return None
    index = stage_work.RowIndex(rows)
    try:
        records, jobs, _audits_ = _records(store)
        out: dict[str, dict[str, Any]] = {}
        for tid, record in records.items():
            if not record.get("closed_at"):
                out[tid] = _record_mark(record)
        held = held_read(rows, sessions, checkouts, local=local, there=there, repo=root.name) or ()
        named = stage_job.named_prs(jobs)
        for entry in entries:
            tid = str(entry.get("id") or "")
            if not tid or tid in out:
                continue
            work = stage_work.entry_work(tid, index, held=held, jobs=named, repo=root.name)
            if work.pr is not None and work.state in ("wait", "unread"):
                out[tid] = {"by": "pr", "pr": work.pr["number"], "why": work.why}
        return out
    except Exception:  # noqa: BLE001 — a reading: the home keeps its last one
        log.exception("what work of %s has begun could not be read", root)
        return None


def _record_mark(record: Mapping[str, Any]) -> dict[str, Any]:
    """An open stage record's `taken` mark, its words the design's: *at <stage>, …*."""
    stage = str(record.get("stage") or "")
    if record.get("waits") == "person":
        how = "waiting on you"
    elif record.get("holder"):
        how = "a session on it"
    elif record.get("waits") == "merging":
        how = "merging"
    else:
        how = "its next session not started yet"
    why = f"at {stage_words(stage)}, {how}"
    return {"by": "stage", "team": str(record.get("team") or ""), "stage": stage, "why": why}


def _retire_lines(store: StageStore, root: Path, boards: Mapping[str, Any] | None) -> None:
    """Close the board lines the home wrote before notices (`stage_notices.retire`, §4.4b). A failure is a log line
    and never the pass's."""

    def close(line: str) -> None:
        board.write_back(root, None, "", "done", key=f"{workorders.PREFIX}{line}", why="it is a notice now")

    try:
        stage_notices.retire(store, boards, close)
    except Exception:  # noqa: BLE001 — tried again at the next pass
        log.exception("the home's board lines of %s could not be retired", root)


# the rows the notices read by number and found merged or closed, by repo and number, for as long as the home runs: a
# repo no team names closes no job record, so a pass would ask the forge for its pull request again each time. One
# reopened is in the reading's open list, which is read before these
_shut_rows: dict[tuple[str, int], Mapping[str, Any]] = {}


def _notice_row(root: Path, pr: int) -> Mapping[str, Any] | None:
    """`reports.pr_state_row`, asked once for a pull request it reads merged or closed (§4.4b)."""
    if (held := _shut_rows.get((str(root), pr))) is not None:
        return held
    row = reports.pr_state_row(root, pr)
    if row and row.get("state") in ("merged", "closed"):
        _shut_rows[(str(root), pr)] = row
    return row


def _notices(
    store: StageStore,
    root: Path,
    flows: Mapping[str, tuple[str | None, tuple[str, ...]]],
    orders: Collection[Mapping[str, Any]],
    prs: Mapping[str, Any] | None,
    branch_of_homes: homes.Branch | None = None,
    home: str = "",
) -> list[dict[str, Any]] | None:
    """The repo's `notices` (`stage_notices.notices`, §4.4b), each to be pressed on another home saying which
    (`press_on`, §4.4c). None where the records or the pull requests cannot be read: the home keeps its last
    reading."""
    try:
        _records_, jobs, audits = _records(store)
        rows = rows_of(prs, stage_notices.pr_numbers(jobs), lambda n: _notice_row(root, n))
        if rows is None:
            return None
        docs, _copies = _docs(store, flows)
        got = stage_notices.notices(jobs, audits, rows=rows, orders=orders, docs=docs)
        if branch_of_homes is not None:
            for n in got:
                if on := homes.press_on(n["team"], home, branch_of_homes):
                    n["press_on"] = on
        return got
    except Exception:  # noqa: BLE001 — a reading: the home keeps its last one
        log.exception("the notices of %s could not be read", root)
        return None


def unteamed_notices(
    root: str | Path,
    orders: Collection[Mapping[str, Any]],
    boards: Mapping[str, Any] | None,
    prs: Mapping[str, Any] | None,
    branch_of_homes: homes.Branch | None = None,
    home: str = "",
) -> list[dict[str, Any]] | None:
    """A registered repo no team names: the home's old lines there retired, and its `notices` read, its audits' flows
    unread (§4.4b holds in every repo)."""
    store = StageStore(root)
    _retire_lines(store, Path(root), boards)
    return _notices(store, Path(root), {}, orders, prs, branch_of_homes, home)


def notice_press(root: str | Path, key: str, action: str, reason: str = "") -> dict[str, Any]:
    """The person's **Offer it again** or **Dismiss** on a notice (§4.5a): written on the record alone. A refusal is
    `{refused}` in its words."""
    store = StageStore(root)
    try:
        if action == "offer":
            stage_notices.offer_again(store, key, lambda n: reports.pr_state_row(root, n))
        else:
            stage_notices.dismiss(store, key, reason)
    except stage_end.Refused as e:
        return {"refused": str(e)}
    return {"key": key}


def _given(home: str, branch: homes.Branch | None, now: datetime | None) -> Callable[..., str] | None:
    """`homes.given_to` with this home and its reading bound, or None with no homes' files read."""
    return None if branch is None else functools.partial(homes.given_to, home, branch, now=now)


def _logins(branch: homes.Branch | None) -> tuple[str, ...]:
    """Every home's account on the code host, as its file says."""
    files = branch.files.values() if branch is not None else ()
    return tuple(str(d["login"]) for d in files if d.get("login"))


def _pr_waits(
    store: StageStore,
    root: Path,
    teams: Mapping[str, Mapping[str, Any]],
    flows: Mapping[str, tuple[str | None, tuple[str, ...]]],
    pr_orders: Collection[Mapping[str, Any]],
    prs: Mapping[str, Any] | None,
    entries: Collection[Mapping[str, Any]],
    sessions: Any,
    local: str,
    call: Callable[..., Any],
    now: datetime,
    *,
    person: str,
    started: Collection[str],
    held: Collection[Mapping[str, Any]],
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    begins: stage_job_tick.Begins | None = None,
    checkouts: Mapping[str, Collection[str]] | None = None,
    branch_of_homes: homes.Branch | None = None,
    given: Callable[..., str] | None = None,
    gone: Callable[[str | None], bool] = lambda _team: False,
) -> dict[str, dict[str, Any]] | None:
    """What each open pull request's work waits on, for rule 13 (`stage_job_tick.pr_waits`, §6 rule 13 *An open pull
    request, after the cut-over*, TD-3152): read once every sweep is done, over the records as they left them and the
    starts the pass held for room. None where the records or the pull requests cannot be read: the home keeps its last
    reading. A failure here is a log line and never the pass's."""
    rows = rows_of(prs, (), lambda _n: None)
    if rows is None:
        return None
    try:
        records, jobs, audits = _records(store)
        docs, _copies = _docs(store, flows)
        seen = stage_pass.addressed(sessions, local)
        repo = next((str(e["repo"]) for e in teams.values() if e.get("repo")), root.name)
        first = min(started) if started else None
        host = str((teams.get(first) or {}).get("host") or "") if first else ""
        return stage_job_tick.pr_waits(
            records,
            jobs,
            audits,
            stage_job_pass.JobFacts(
                now=now,
                live=(),
                rows=rows,
                sessions=seen.sessions,
                read_nodes=seen.read_nodes,
                started=tuple(started),
                docs=docs,
            ),
            entries=entries,
            person=person,
            orders=pr_orders,
            repo=root.name,
            limits={t: stage_size.limits(e) for t, e in teams.items()},
            held=held,
            local=local,
            cannot=lambda: seat_cannot_run(call, repo, stage_job_tick.PR_SEAT, host, local),
            team_cannot=lambda team: team_cannot_run(call, team),
            elsewhere=elsewhere,
            gone=gone,
            begins=begins,
            held_prs=held_read(rows, sessions, checkouts or {}, local=local) or (),
            logins=_logins(branch_of_homes),
            given=given,
        )
    except Exception:  # noqa: BLE001 — a reading: the home keeps its last one
        log.exception("what the pull requests of %s wait on could not be read for rule 13", root)
        return None


def _records(store: StageStore) -> tuple[dict[str, Any], dict[str, Any], dict[Any, Any]]:
    """The repo's stage, job and audit records, all of one tip, the stage and job records for reading alone."""
    with store.reading():
        read = (store.seen(), store.seen_jobs(), store.audits())
    records, jobs, audits = ({k: r for k, r in got.items() if isinstance(r, Mapping)} for got in read)
    return records, jobs, audits


def _explained(store: StageStore, root: Path) -> dict[str, Any] | None:
    """What the explainer's records draw (§4.9i *The card*), None where they cannot be read."""
    try:
        return stage_explain.published(store.seen_jobs())
    except (StateError, ValueError):
        log.exception("the explainer's records of %s could not be read for the Queue", root)
        return None


def team_cannot_run(call: Callable[..., Any], team: str) -> str | None:
    """The *cannot run* words the team page shows for `team` (§4.9d *A team that cannot run says why*), or None: it
    can, or the reading failed (TD-3152)."""
    try:
        got = call("team_show", team=team, entries=False)
    except Exception:  # noqa: BLE001 — a reading that fails names no reason, and the pull request reads on
        log.exception("the team %s could not be read for rule 13", team)
        return None
    words = (got or {}).get("cannot_run")
    return str(words) if words else None


def _seat_records(
    call: Callable[..., Any],
    root: Path,
    org: Callable[[], orgmod.Org | None],
    teams: Mapping[str, Mapping[str, Any]],
    graph: Mapping[str, Session],
    host_teams: Mapping[str, Any] | None,
    local: str,
) -> None:
    """The built-in seats' records, each written where none stands (§4.9d *How each one runs*); each failing is a log
    line and never the teams' pass."""
    try:  # a started team's built-in tech lead, written where none stands (§4.9d *How each one runs*)
        if wrote := stage_seats.write_techleads(call, org(), teams, graph, host_teams, local):
            log.info("the stage pass of %s wrote the built-in seat records %s", root, ", ".join(wrote))
    except Exception:  # noqa: BLE001 — the seats' records failing is a log line and never the teams' pass
        log.exception("the seat records of %s could not be written", root)
    try:  # the repo's built-in sweeper, written where none stands while the sweep switch is on (§4.9d)
        switch = call("sweep_switch") if any(stage_start.team_started(host_teams, t) for t in teams) else None
        if wrote := stage_seats.write_sweepers(call, org(), teams, graph, host_teams, local, switch):
            log.info("the stage pass of %s wrote the built-in seat records %s", root, ", ".join(wrote))
    except Exception:  # noqa: BLE001 — the sweeper's record failing is a log line and never the teams' pass
        log.exception("the sweeper record of %s could not be written", root)
    try:  # the repo's built-in prompts seat, written where none stands while the org has no director (§4.9d)
        if wrote := stage_seats.write_prompts(call, org(), teams, graph, host_teams, local):
            log.info("the stage pass of %s wrote the built-in seat records %s", root, ", ".join(wrote))
    except Exception:  # noqa: BLE001 — the prompts seat's record failing is a log line and never the teams' pass
        log.exception("the prompts seat record of %s could not be written", root)
    try:  # the org's director, written while `org.yml` has `director:` and removed once it has not (§4.9d)
        if done := stage_seats.write_director(call, org(), graph):
            log.info("the stage pass of %s: %s", root, "; ".join(done))
    except Exception:  # noqa: BLE001 — the director's record failing is a log line and never the teams' pass
        log.exception("the director record could not be written in the stage pass of %s", root)


def accounts(  # noqa: C901 — TD-3724
    got: RepoPass,
    jobs: Mapping[str, Any] | None,
    audits: Iterable[stage_audit_pass.AuditStep] | None,
    visited: Collection[str] = (),
) -> dict[str, tuple[Any, ...]]:
    """What the pass held for room, did not read and settled (§4.9 *What waits is said*, TD-2512), for `RepoPass`'s
    `held`, `unread_refs` and `settled`. A step held is `{ref, scope, room}`; a step with no reading is unread whatever
    its scope; a step read and not held is settled, and so is a scope read in full: `team:<t>` where both its sweeps
    had their reading, `audits:<t>` for each team the audit sweep visited where it returned (`audits` not None), and
    `jobs:<seat>` where the job sweep read that seat's rows. A sweep that raised settles nothing of its scopes."""
    held: list[dict[str, Any]] = []
    unread: list[str] = []
    settled: list[str] = []

    def take(ref: str, scope: str, read: bool, made: Any) -> None:
        room = getattr(made, "room", None)
        if room is not None:
            held.append({"ref": ref, "scope": scope, "room": dict(room)})
        elif not read:
            unread.append(ref)
        else:
            settled.append(ref)

    for team, tp in got.teams.items():
        for s in tp.steps:
            take(s.tid, f"team:{team}", s.read, s.made)
        if tp.read:
            settled.append(f"team:{team}")
    if audits is not None:
        for a in audits:
            take(f"audit:{a.team}/{a.audit}", f"audits:{a.team}", a.read, a.made)
        settled += [f"audits:{t}" for t in visited]
    for seat, steps in (jobs or {}).items():
        if steps is None:
            continue
        for j in steps:
            take(f"job:{seat}/{j.key}", f"jobs:{seat}", j.read, j.made)
        settled.append(f"jobs:{seat}")
    return {"held": tuple(held), "unread_refs": tuple(unread), "settled": tuple(settled)}


def _begun(call: Callable[..., Any], store: StageStore, root: Path, there: Elsewhere) -> Callable[[int], str | None]:
    """Why an audit's filing pull request is not to be merged (`stage_audit_add.merge_check`), its live claims asked
    of the host agent at the check, with what other homes' live sessions claim."""
    others = [c.ref for c in there.claims]
    return stage_audit_add.merge_check(store, root, lambda: stage_audit_add.claimed_refs(call("list"), root, others))


def _jobs(
    store: StageStore,
    root: Path,
    teams: Mapping[str, Mapping[str, Any]],
    flows: Mapping[str, tuple[str | None, tuple[str, ...]]],
    orders: Collection[Mapping[str, Any]],
    pr_orders: Collection[Mapping[str, Any]],
    boards: Mapping[str, Any] | None,
    prs: Mapping[str, Any] | None,
    entries: Collection[Mapping[str, Any]],
    sessions: Any,
    checkouts: Mapping[str, Collection[str]],
    local: str,
    call: Callable[..., Any],
    org: Callable[[], orgmod.Org | None],
    now: datetime,
    *,
    gate_land: tuple[stage_merge.Gate, stage_merge.Land],
    host_teams: Mapping[str, Any] | None = None,
    waits: list[dict[str, dict[str, Any]] | None] | None = None,
    ref: str = "",
    room_out: dict[str, dict[str, Any]] | None = None,
    protected: Collection[str] | None = None,
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None,
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    there: Elsewhere | None = None,
    ours: Callable[[], bool] | None = None,
    begins: stage_job_tick.Begins | None = None,
    gone: Callable[[str | None], bool] = lambda _team: False,
    text_of: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """The jobs' pass, once the teams' pass is done: each team's flow as its records read it, the last good copy
    while it fails (`team_flow`), and the rows, with each open board answer's own pull request read by its number.
    The repo's name, which picks its built-in set, is its teams' `repo`. A pull request reading that cannot be read
    passes over no job. A job waiting `merging` is merged through `gate_land`, the repo's one gate and land. `waits`,
    where given, gains what each open decided line's job waits on, for rule 13, or None where the records could not
    be read (`stage_job_tick.run`, TD-2539)."""
    docs, copies = _docs(store, flows)
    jobs = store.seen_jobs().values()
    wanted = sorted({r["pr"] for r in jobs if isinstance(r.get("pr"), int) and not r.get("closed_at")})
    rows = rows_of(prs, wanted, lambda n: reports.pr_state_row(root, n))
    if rows is None:
        return {}
    read = org()
    started = sorted(
        t for t in teams if read is not None and t in read.teams and stage_start.team_started(host_teams, t)
    )
    repo = next((str(e["repo"]) for e in teams.values() if e.get("repo")), root.name)
    hosts = {t: str(e.get("host") or "") for t, e in teams.items()}
    flows_at: dict[str, tuple[str, Path | None]] = {}
    for t, e in teams.items():
        at = flow_file(root, str(e.get("flow") or ""))
        flows_at[t] = (at[1], at[0].parent) if at is not None else ("package", None)
    looks = {
        t: second_look(
            root, t, e.get("flow"), flows[t], call, ref, store=store, copy=copies[t], node=_node_of(e, local)
        )
        for t, e in teams.items()
        if t in copies
    }
    reach = stage_job_tick.reach_for(
        call, org, root, repo, local=local, hosts=hosts, docs=docs, flows_at=flows_at, looks=looks, room_out=room_out
    )
    return stage_job_tick.run(
        store,
        reach,
        begun=_begun(call, store, root, there or NOWHERE),
        now=now,
        orders=orders,
        pr_orders=pr_orders,
        boards=boards,
        rows=rows,
        entries=entries,
        text_of=text_of,
        sessions=sessions,
        checkouts=checkouts,
        local=local,
        started=started,
        docs=docs,
        may_start=bool(started),
        gate_land=gate_land,
        waits=waits,
        cannot=lambda: board_cannot_run(call, repo, hosts.get(started[0], "") if started else "", local),
        reread=stage_merge.head_of(root),
        root=root,
        protected=protected,
        disk_full=disk_full,
        elsewhere=elsewhere,
        there=there,
        ours=ours,
        begins=begins,
        gone=gone,
    )


def _merging_read(
    root: Path, branch: str, prs: Mapping[str, Any] | None, shut: Mapping[int, Mapping[str, Any]]
) -> tuple[Mapping[str, Any] | None, dict[int, dict[str, Any]]]:
    """The pass's pull request reading with each `merging` record's pull request read by its number, entries' and
    jobs' alike, the default branch fetched where one has merged, and the rows read merged or closed on this pass or
    an earlier one (`shut`) ahead of it while it still shows them open (`with_merging`, TD-2579). Records that cannot
    be read leave the reading as it is, beside the kept rows: the pass then reads none of them either. A failed fetch
    is logged with its why."""
    store = StageStore(root)
    try:
        records = [*store.seen().values(), *store.seen_jobs().values()]
    except (StateError, ValueError):
        records = []

    def fetch() -> bool:
        got = workorders.fetch_origin(root, branch)
        if not got.ok:
            log.warning(
                "the stage pass of %s: origin/%s could not be fetched after a merge, so no pull request of it is "
                "read this pass: %s",
                root,
                branch,
                got.why,
            )
        return got.ok

    return with_merging(prs, records, lambda n: reports.pr_state_row(root, n), fetch, shut)


def unteamed_waits(
    root: str | Path,
    orders: Iterable[Mapping[str, Any]],
    *,
    local: str,
    now: datetime | None = None,
    branch_of_homes: homes.Branch | None = None,
    home: str = "",
) -> dict[str, dict[str, Any]] | None:
    """What each open decided line's job waits on in a repo no team of `settings.yml` names, for rule 13 after the
    cut-over (§4.9e *Rule 13*, TD-2539): its job records read with no team started, so *no team of `<repo>` is
    started* wherever no record says otherwise (`stage_job_tick.board_waits`). None where the records cannot be read:
    the home keeps its last reading."""
    try:
        records = {k: r for k, r in StageStore(root).seen_jobs().items() if isinstance(r, Mapping)}
    except (StateError, ValueError):
        log.exception("the job records of %s could not be read for rule 13", root)
        return None
    f = stage_job_pass.JobFacts(now=now or datetime.now(UTC), live=())
    return stage_job_tick.board_waits(
        records,
        orders,
        f,
        local=local,
        cannot=lambda: None,
        elsewhere=homes.record_elsewhere(home, branch_of_homes, now),
        there=homes.elsewhere(home, branch_of_homes, now),
        repo=Path(root).name,
        begins=None
        if branch_of_homes is None
        else functools.partial(homes.begins_here, home, branch_of_homes, now=now),
    )


def unteamed_pr_waits(
    root: str | Path,
    prs: Mapping[str, Any] | None,
    orders: Iterable[Mapping[str, Any]],
    entries: Iterable[Mapping[str, Any]] = (),
    *,
    local: str,
    now: datetime | None = None,
    branch_of_homes: homes.Branch | None = None,
    home: str = "",
    held_prs: Collection[int] = (),
) -> dict[str, dict[str, Any]] | None:
    """What each open pull request's work waits on in a repo no team of `settings.yml` names (§6 rule 13 *An open pull
    request, after the cut-over*, TD-3152), as `unteamed_waits` reads its decided lines: its records read with no team
    started, and `entries` the reading's ledger entries, whose gates park a record's pull request. `held_prs` are those
    a session here holds, which this home reads whoever does the shared work (§4.4c *Stuck work another home has*, 2).
    None where the records or the pull requests cannot be read: the home keeps its last reading."""
    rows = rows_of(prs, (), lambda _n: None)
    if rows is None:
        return None
    try:
        records, jobs, audits = _records(StageStore(root))
    except (StateError, ValueError):
        log.exception("the stage records of %s could not be read for rule 13", root)
        return None
    f = stage_job_pass.JobFacts(now=now or datetime.now(UTC), live=(), rows=rows)
    try:
        person = stage_end._person_of(Path(root))
    except stage_end.Refused as e:
        log.warning("rule 13's reading of %s: %s, so a decision is not told from another's", root, e)
        person = ""
    return stage_job_tick.pr_waits(
        records,
        jobs,
        audits,
        f,
        entries=entries,
        person=person,
        orders=orders,
        local=local,
        cannot=lambda: None,
        team_cannot=lambda _team: None,
        elsewhere=homes.record_elsewhere(home, branch_of_homes, now),
        gone=homes.listed_by_none(branch_of_homes),
        begins=None
        if branch_of_homes is None
        else functools.partial(homes.begins_here, home, branch_of_homes, now=now),
        held_prs=held_prs,
        logins=_logins(branch_of_homes),
        given=_given(home, branch_of_homes, now),
    )


def board_cannot_run(call: Callable[..., Any], repo: str, host: str = "", local: str = "") -> str | None:
    """`seat_cannot_run` of the board answers seat."""
    return seat_cannot_run(call, repo, "board-answers", host, local)


def seat_cannot_run(call: Callable[..., Any], repo: str, seat: str, host: str = "", local: str = "") -> str | None:
    """The *cannot run* words of `seat` in the built-in set `repo` uses, as the Built-in seats page reads them
    (`builtins_show`) of the logins of the host its job launches on — `host`, the first started team's, a node's from
    its report or its mark (§4.9d *Where a seat's session launches*, TD-2769), else the home's — or None: it can, or
    the reading failed (TD-2539). An empty list runs nothing on any host and is the set's own reading, on no node's
    line (`team_show.set_node_cannot_run`), so it is said of a node's job too."""
    try:
        name = builtinstore.repo_set(settings_mod.read() or {}, repo)
        got = call("builtins_show", set=name)
    except Exception:  # noqa: BLE001 — a reading that fails names no reason, and the line reads on
        log.exception("the built-in set of %s could not be read for rule 13", repo)
        return None
    for row in (got or {}).get("seats") or ():
        if isinstance(row, Mapping) and row.get("key") == seat:
            away = host and host != local and got.get("order")
            words = (row.get("node_cannot_run") or {}).get(host) if away else row.get("cannot_run")
            return str(words) if words else None
    return None


def _docs(
    store: StageStore, flows: Mapping[str, tuple[str | None, tuple[str, ...]]]
) -> tuple[dict[str, Mapping[str, Any]], dict[str, str | None]]:
    """Each team's flow as its records read it: the last good copy while it fails its check (`team_flow`); and each
    team's copy of its flow as read here, which a job's and an audit's second look compare, since their offers read
    their flow from it (§4.9c act 5)."""
    docs: dict[str, Mapping[str, Any]] = {}
    copies: dict[str, str | None] = {}
    with store.reading():  # every team's copy of one tip (§4.9c *The records are read once*)
        for team, (current, problems) in flows.items():
            copies[team] = store.flow(team)
            flow = team_flow(current, problems, copies[team])
            if flow is not None:
                docs[team] = flow.doc
    return docs, copies


def _audits(
    store: StageStore,
    root: Path,
    ref: str,
    teams: Mapping[str, Mapping[str, Any]],
    flows: Mapping[str, tuple[str | None, tuple[str, ...]]],
    sessions: Any,
    local: str,
    call: Callable[..., Any],
    org: Callable[[], orgmod.Org | None],
    now: datetime,
    host_teams: Mapping[str, Any] | None = None,
    *,
    rooms: Mapping[str, stage_size.Room] | None = None,
    room_out: dict[str, dict[str, Any]] | None = None,
    visited: list[str] | None = None,
    gate_land: tuple[stage_merge.Gate, stage_merge.Land] | None = None,
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None,
    branch_of_homes: homes.Branch | None = None,
    home: str = "",
) -> tuple[stage_audit_pass.AuditStep, ...]:
    """Act 6 over the started teams' audits. A run's session launches on its team's host from the flow in force, its
    own brief read from the flow's directory as `_reach` reads a stage's; the head and the count are read at `ref`. No
    team started reads nothing, not even a team's flow. Each team's room is its one `Room` of the pass (`rooms`), and
    a start is held where `room_out` holds its host (§4.9 *Room on a host*, TD-2512); `visited` gains the teams whose
    audits were swept with their room read. `gate_land` is the repo's one gate and land, with which an accepted filing
    pull request is merged (TD-3038)."""
    read = org()
    started = sorted(
        t for t in teams if read is not None and t in read.teams and stage_start.team_started(host_teams, t)
    )
    if not started:
        return ()
    docs, copies = _docs(store, {t: flows[t] for t in started if t in flows})

    def start(
        team: str,
        key: str,
        base: str | None,
        came: str | None,
        freed: bool = False,
        read_from: str | None = None,
        measured: Mapping[str, Any] | None = None,
        started_at: str | None = None,
        size: Mapping[str, Any] | None = None,
        listed: Mapping[str, Any] | None = None,
    ) -> str | None:
        got_org = org()
        teamdef = got_org.teams.get(team) if got_org is not None else None
        doc = docs.get(team)
        if got_org is None or teamdef is None or doc is None:
            return None
        entry = teams.get(team) or {}
        at = flow_file(root, str(entry.get("flow") or ""))
        place, flow_dir = (at[1], at[0].parent) if at is not None else ("package", None)
        got = stage_audit_start.launch(
            got_org,
            teamdef,
            dict(doc),
            key,
            host=str(entry.get("host") or local),
            here=local,
            base=base,
            came=came,
            read_from=read_from,
            measured=measured,
            started_at=started_at,
            size=size,
            listed=listed,
            place=place,
            flow_dir=flow_dir,
        )
        made = stage_start.start(call, got_org, teamdef, got, room_out=room_out, freed=freed)
        return stage_start.holder_of(got, made) if made else None

    looks = {
        t: second_look(
            root, t, e.get("flow"), flows[t], call, ref, store=store, copy=copies[t], node=_node_of(e, local)
        )
        for t, e in ((t, teams.get(t) or {}) for t in copies)
    }

    def look(team: str) -> str | None:
        got = looks.get(team)
        return got() if got is not None else f"team {team}'s flow was not read this pass"

    reach = stage_audit_pass.AuditReach(
        start=start,
        look=look,
        claim=lambda holder, lease: stage_start.claim(call, holder, lease),
        end=lambda holder: stage_start.end(call, holder, "its audit's run record no longer names it", ask=True),
        head=stage_audit_pass.head_of(root, ref),
        merged_since=stage_audit_pass.merged_since(root, ref),
        day_before=stage_audit_pass.day_before(root),
        pr_state=stage_audit_pass.pr_state(root),
        older=stage_audit_pass.older(root),
        gate=gate_land[0] if gate_land else None,
        land=gate_land[1] if gate_land else None,
        reread=stage_merge.head_of(root),
        measure=lambda team, key, audit, record: _measure(store, root, team, key, audit, record),
        other=lambda team, key, run, reason: _measure_other(store, root, team, key, run, reason),
        close_fix=stage_audit_pass.close_fix(root),
        size=code_size.reader(root),
        born=stage_audit_pass.born(root, ref),
        entry_open=stage_audit_pass.entry_open(root, ref, ledger.ledger_path(root)),
        nudge=lambda holder, rest, line: stage_start.nudge(call, holder, rest, line),
        begun=_begun(call, store, root, homes.elsewhere(home, branch_of_homes, now)),
    )
    seen = stage_pass.addressed(sessions, local)  # a holder may be written in the home's `id@<local>` form
    f = stage_audit_pass.AuditFacts(
        now=now,
        sessions=seen.sessions,
        read_nodes=seen.read_nodes,
        open_asks=seen.open_asks,
        started=tuple(started),
        docs=docs,
        may_start=True,
        limits={t: stage_size.limits(teams.get(t)) for t in started},
        agent_start=stage_audit_measure.AGENT_START,
        disk_full=disk_full,
        **_audit_homes(store, docs, branch_of_homes, home, now),
    )
    steps = stage_audit_pass.audit_pass(store, f, reach, rooms)
    if visited is not None:  # a team with no room read had its audits' starts untested: its scope is not read in full
        visited.extend(t for t in started if t in (rooms or {}))
    return steps


def _audit_homes(
    store: StageStore,
    docs: Mapping[str, Mapping[str, Any]],
    branch: homes.Branch | None,
    home: str,
    now: datetime,
) -> dict[str, Any]:
    """What the audits' pass reads of the other homes (§4.4c): which teams are not this home's, and the audits of
    `docs` another home runs. Nothing with no homes' files read."""
    if branch is None:
        return {}
    keys = [
        flow3.key_of(a.get("name"))
        for doc in docs.values()
        for a in doc.get("audits") or ()
        if isinstance(a, Mapping) and a.get("name")
    ]
    return {
        "foreign": homes.not_mine(home, branch, now),
        "left": homes.audits_left(store, home, branch, keys, now),
    }


def _measure_other(store: StageStore, team: str, key: str, run: Mapping[str, Any], reason: str) -> Any:
    """A run under measure ended `other` before any session, its notice on its record (TD-3040, §4.4b)."""
    from shiftlead import stage_audit_end

    return stage_audit_end.end_other(store, team, key, run, reason)


def _measure(
    store: StageStore, root: Path, team: str, key: str, audit: Mapping[str, Any], record: Mapping[str, Any]
) -> Any:
    """Begin a run's measure in a thread of its own (§4.9c *The home measures before the session starts*, TD-3040)."""
    cfg = coverage.config_of(audit)
    if cfg is None:
        raise ValueError(f"the audit {key} has no `coverage:` the check accepts")
    reach = stage_audit_measure.MeasureReach(
        take_slot=stage_audit_measure.slot_taker(root),
        files_at=stage_audit_measure.files_at(root),
        diff=stage_audit_measure.diff(root),
        checkout=stage_audit_measure.checkout(root),
        run_tool=stage_audit_measure.run_tool,
        other=lambda run, reason: _measure_other(store, team, key, run, reason),
    )
    return stage_audit_measure.spawn(store, team, key, cfg, record, reach)


def call(**kwargs: Any) -> RepoPass | None:
    """The `shiftlead.home_calls` entry point's call, as every home call module has one: `run`."""
    return run(**kwargs)
