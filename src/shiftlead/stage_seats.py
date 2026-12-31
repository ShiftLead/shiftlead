"""The built-in seats' records the home writes after the cut-over (design §4.9d *How each one runs*, TD-2065).

A seat is a record at a fixed name that holds the seat's mail and is closed while nothing is due; §6 rule 3 fills it
with a fresh session. After the cut-over no first-shape Start is left to write one, so the home's stage pass writes it:
where a switched team is started and no current record carries `builtin: techlead` for it, it writes
`techlead-<team>`, closed (`held`), with `seat: {trigger: asks, tags: true}`, unattended and supervised, and the launch
a fill replays: the `techlead` role with its brief from the package and the repo's supplement, the repo's registered
checkout on the team's host in a worktree of the seat's own name, the role's grants and no `controllers`. A first-shape
record that holds the very name is superseded by it, its mail kept.

The sweeper's record is the repo's, not a team's: `sweeper-<repo>`, written where a team of the repo is started, the
Settings sweep switch is on and the repo's own switch is not off, with `seat: {trigger: swept, after: <sweep.every>,
by: settings}` and no `team`, on the host of the first, by name, of the repo's started teams (*Where a seat's session
launches*).

The prompts seat's record is the repo's too: `prompts-<repo>`, written where a team of the repo is started and the org
has no director, with `seat: {trigger: prompt}`, no `team` and the director seat's `permit`, on the same host. Its brief
is the package's director brief with the Org block's place naming the repo instead: it answers that repo's prompts.

The director's record is the org's: where `org.yml` has `director:` and no record holds the seat, the home writes it
exactly as a first-shape Start does (`teamrun.write_director`), held for rule 3's `prompt` fill whatever teams are
started; once the key is gone it removes the director's records, as Forget does, when no session of them is live.
After the cut-over the record carries `director.model` and `director.logins` as its `seat_model` and `login_list`, which
its fill picks from (TD-2068); an ended record that carries others (one written before the cut-over, or before the key
changed) is written again in place, its mail kept, and a live one when its session has ended.

Where *Where a seat's session launches* gives a seat another host while its record is ended, the home writes the
record on that host and marks the old one superseded by it, its mail moved (`seat_moved`); a live or suspended record
stays where it is until it has ended. Rule 3's fill launches it on the built-in set's model and first usable login
(the tick's `_builtin_login`, TD-2068); a seat on a node is launched as before until the node half.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any

from sessionorc import brief as brief_mod
from sessionorc import person_words, teamstore
from sessionorc.models import Session, is_ended
from shiftlead import org as orgmod
from shiftlead import prefs, profiles, repoconfig, stage_start, teamrun, teams

log = logging.getLogger(__name__)

TECHLEAD = "techlead"  # the record's `builtin` mark and the seat's role; `builtinstore`'s set key is `tech-lead`
TECHLEAD_SEAT = {"trigger": "asks", "tags": True}
SWEEPER = teams.SWEEPER  # the sweeper's seat key and role
PROMPTS = "prompts"  # the prompts seat's key, `builtinstore`'s; it runs in the director seat's role
# The seats whose ended record is written again when a slot of the launch it was launched with changes (§4.9d *A change
# of either reaches the seat's record*, TD-2530, TD-3083), each with the slots compared: the tech lead's and the
# sweeper's the repo's rules and primer, the prompts seat's its repo paragraph; the director takes none
ORG_PLACEHOLDER = "{org}"
COMPARED = (repoconfig.REPO_PLACEHOLDER, repoconfig.CONTEXT_PLACEHOLDER)
REWRITTEN: dict[str, tuple[str, ...]] = {TECHLEAD: COMPARED, SWEEPER: COMPARED, PROMPTS: (ORG_PLACEHOLDER,)}


def sorter_brief() -> str:
    """The sorter's brief, the package's (design §4.9f *It can do nothing but propose*)."""
    return (Path(orgmod.__file__).parent / "briefs" / "sorter.md").read_text(encoding="utf-8")


def sorter_create(directory: Path) -> dict[str, Any]:
    """The `create` arguments that write the sorter's record (§4.9d *A seventh, the sorter*): held, unattended and
    supervised, on a `notes` trigger, in its own empty directory, holding no grant, no controller and no team. The
    home writes it whether or not any team is started, and fills it (`sessionorc.agent_sorter`)."""
    return {
        "name": "sorter",
        "dir": str(directory),
        "adapter": profiles.DEFAULT_ADAPTER,
        "profile": "",
        "unattended": True,
        "supervised": True,
        "held": True,
        "builtin": "sorter",
        "seat": {"trigger": "notes"},
        "prompt": sorter_brief(),
        "capabilities": [],
        "controllers": [],
        "lane": [],
    }


def techlead_name(team: str) -> str:
    """The tech lead's record name: `techlead-<team>`."""
    return f"{TECHLEAD}-{team}"


def techlead_of(graph: Mapping[str, Session], team: str) -> Session | None:
    """The team's current built-in tech lead record, or None: one marked `builtin: techlead` for `team` and superseded
    by none. A first-shape seat, whatever its name, is never one (§4.9d)."""
    for s in graph.values():
        if s.builtin == TECHLEAD and s.team == team and not s.superseded_by:
            return s
    return None


def sweeper_name(repo: str) -> str:
    """The sweeper's record name: `sweeper-<repo>`."""
    return f"{SWEEPER}-{repo}"


def sweeper_of(graph: Mapping[str, Session], repo: str) -> Session | None:
    """The repo's current built-in sweeper record, or None: `sweeper-<repo>` marked `builtin: sweeper` and superseded
    by none. A first-shape `sweep-<team>` is never one (§4.9d)."""
    name = sweeper_name(repo)
    for s in graph.values():
        if s.builtin == SWEEPER and s.name == name and not s.superseded_by:
            return s
    return None


def prompts_name(repo: str) -> str:
    """The prompts seat's record name: `prompts-<repo>`."""
    return f"{PROMPTS}-{repo}"


def prompts_of(graph: Mapping[str, Session], repo: str) -> Session | None:
    """The repo's current built-in prompts seat record, or None: `prompts-<repo>` marked `builtin: prompts` and
    superseded by none. The director's record carries no `builtin` and is never one (§4.9d)."""
    name = prompts_name(repo)
    for s in graph.values():
        if s.builtin == PROMPTS and s.name == name and not s.superseded_by:
            return s
    return None


def prompts_paragraph(repo: str, checkout: str) -> str:
    """What stands in the director brief's Org block for a repo's prompts seat: the one repo it answers for."""
    return (
        "## Your repo\n\n"
        f"You are **{repo}'s prompts seat** (`{prompts_name(repo)}`), not the org's director: the org has no director, "
        f"so you answer the permission prompts of {repo}'s unattended sessions alone — its teams' and its built-in "
        f"seats' — whose checkout is `{checkout}`. Where this brief says the org or any unattended session, read "
        f"{repo}'s: the home refuses your `ao allow` or `ao deny` on a session of another repo.\n\n"
        "You answer at **conservative**, always: only what a preference or a written decision plainly covers. The "
        "level is the director's setting and none is filled for you, so where this brief sends you to the line under "
        "*filled for* or to the *levels:* line for a level, read *conservative*. "
        f"{repo}'s preferences, the third layer, are `{Path(checkout) / '.shiftlead' / 'preferences.md'}`, in place "
        "of the path this brief says the *filled for* line carries. No primer path comes either: for a prompt you read "
        "the asking session's brief and claim, as *Each prompt* says."
    )


def prompts_launch(org: orgmod.Org, team: orgmod.TeamDef, *, host: str, here: str) -> teams.Launch:
    """The repo's prompts seat's launch, nothing created: the director seat's role on the checkout of `team`'s repo on
    `host` (the first of its started teams by name), the repo's record and no team's, a seat on `prompt` holding the
    director's `permit`, its brief the package's director brief with the Org block's place naming the repo (§4.9d)."""
    name = prompts_name(team.repo)
    where = f"team {team.name}: {name}"
    checkout, read = teams._checkout(org, team, team.repo, host, here, None, where)
    base = Path(orgmod.__file__).parent / "briefs" / "director.md"
    try:
        moved = repoconfig.moved_repo(repoconfig.load(checkout, read=read))  # this repo's words, not both (§4.4b)
    except (OSError, ValueError) as e:
        raise teams.TeamError(f"{where}: its repo cannot be read ({e})") from None
    words = {slot: {"text": person_words.passage(name, moved)} for name, slot in person_words.named(base.read_text())}
    slots = {ORG_PLACEHOLDER: {"text": prompts_paragraph(team.repo, str(checkout))}, **words}
    prompt_from = {"base": str(base), "slots": slots}
    try:
        prompt = brief_mod.fill(prompt_from, merged=False)[0]
    except brief_mod.Unreadable as e:
        raise teams.TeamError(f"{where}: its brief cannot be read ({e})") from None
    return teams.Launch(
        name=name,
        role=teams.DIRECTOR_ROLE,
        home=team.repo,
        dir=checkout,
        team="",
        project=org.project_of(team.repo),
        prompt=prompt,
        grants=[orgmod.DIRECTOR_GRANT],
        lane=[],
        seat=True,
        trigger={"trigger": orgmod.DIRECTOR_TRIGGER},
        host=host if host != here else "",
        prompt_from=prompt_from,
    )


def techlead_launch(org: orgmod.Org, team: orgmod.TeamDef, *, host: str, here: str) -> teams.Launch:
    """The tech lead's launch, nothing created: the `techlead` role on the repo's checkout on `host`, its brief the
    package's with the repo's supplement, its grants the role's, a seat on `asks` that tags (§4.9d)."""
    return _launch(
        org,
        team,
        techlead_name(team.name),
        TECHLEAD,
        {"trigger": TECHLEAD_SEAT["trigger"]},
        True,
        team.name,
        host,
        here,
    )


def sweeper_launch(org: orgmod.Org, team: orgmod.TeamDef, every: str, *, host: str, here: str) -> teams.Launch:
    """The repo's sweeper's launch, nothing created: the `sweeper` role on the checkout of `team`'s repo on `host` (the
    first of its started teams by name), the repo's record and no team's, a seat on `swept: <every>` made by the
    Settings switch (§4.9d)."""
    trigger = {"trigger": "swept", "after": every, "by": "settings"}
    return _launch(org, team, sweeper_name(team.repo), SWEEPER, trigger, False, "", host, here)


def _launch(
    org: orgmod.Org,
    team: orgmod.TeamDef,
    name: str,
    key: str,
    trigger: dict[str, Any],
    tags: bool,
    of_team: str,
    host: str,
    here: str,
) -> teams.Launch:
    """A built-in seat's launch: role `key` on the checkout of `team`'s repo on `host`, its brief the package's with the
    repo's supplement, its grants the role's, no lane; `of_team` the record's team, "" for a repo's seat."""
    where = f"team {team.name}: {name}"
    checkout, read = teams._checkout(org, team, team.repo, host, here, None, where)
    try:
        cfg = repoconfig.load(checkout, read=read)
        cfg.venv = teams.node_venv(host, here)
        role = repoconfig.resolve_role(cfg, key, org.roles)
    except (KeyError, ValueError, OSError) as e:
        raise teams.TeamError(f"{where}: {str(e).strip(chr(34))}") from None
    person, unlisted = teams._person(org, team.repo, role, here, where)
    try:
        prompt, made = role.compose([], read=read, person=person)
        missing = role.primer if role.primer_missing(read) else ""
    except ValueError as e:
        raise teams.TeamError(f"{where}: {e}") from None
    return teams.Launch(
        name=name,
        role=role.name,
        home=team.repo,
        dir=checkout,
        team=of_team,
        project=org.project_of(team.repo),
        prompt=prompt,
        grants=list(role.grants),
        lane=[],
        seat=True,
        trigger=trigger,
        tags=tags,
        ledger=cfg.ledger,
        host=host if host != here else "",
        context_bound=role.context_bound,
        prompt_from=made,
        unlisted=unlisted,
        missing_primer=missing,
    )


def create_params(x: teams.Launch, *, keep_mail: bool = False, builtin: str = TECHLEAD) -> dict[str, Any]:
    """The `create` RPC's arguments for a built-in seat's record: the launch's, held (closed, for rule 3 to fill),
    marked `builtin` with its seat key, with no controllers; with `keep_mail`, the mail of the record it supersedes
    moves to it."""
    return {**x.create_params([]), "held": True, "builtin": builtin, **({"keep_mail": True} if keep_mail else {})}


def write_techleads(
    call: Callable[..., Any],
    org: orgmod.Org | None,
    teams_cfg: Mapping[str, Mapping[str, Any]],
    graph: Mapping[str, Session],
    host_teams: Mapping[str, Any] | None,
    local: str,
) -> list[str]:
    """Write the record of each started team in `teams_cfg` that has no current built-in tech lead (`techlead_of`),
    and return the ids written. A team the org does not hold, a launch that cannot be made, a name a live session
    holds, or a refused create writes nothing this pass and is a log line; the next pass tries again."""
    if org is None:
        return []
    made: list[str] = []
    for team in sorted(teams_cfg):
        teamdef = org.teams.get(team)
        if teamdef is None or not stage_start.team_started(host_teams, team):
            continue
        entry = teams_cfg.get(team) or {}
        host = str(entry.get("host") or local)
        launch = partial(techlead_launch, org, teamdef, host=host, here=local)
        if got := _write_or_move(
            call, _currents(graph, TECHLEAD, team=team), host, local, launch, TECHLEAD, f"team {team}"
        ):
            made.append(got)
    return made


def write_sweepers(
    call: Callable[..., Any],
    org: orgmod.Org | None,
    teams_cfg: Mapping[str, Mapping[str, Any]],
    graph: Mapping[str, Session],
    host_teams: Mapping[str, Any] | None,
    local: str,
    switch: Mapping[str, Any] | None,
) -> list[str]:
    """Write the record of each repo of a started team in `teams_cfg` that has no current built-in sweeper
    (`sweeper_of`), while the sweep switch (`sweep_switch`'s answer) is on and the repo is not among its `off`, and
    return the ids written. The record is made from, and on the host of, the first of the repo's started teams by name
    (§4.9d *Where a seat's session launches*). As for a tech lead, what cannot be written this pass is a log line."""
    if org is None or not switch or switch.get("on") is not True:
        return []
    first = _first_started(org, teams_cfg, host_teams)
    every = str(switch.get("every") or "")
    made: list[str] = []
    for repo, team in sorted(first.items()):
        if repo in (switch.get("off") or ()):
            continue
        teamdef, host = org.teams[team], str((teams_cfg.get(team) or {}).get("host") or local)
        launch = partial(sweeper_launch, org, teamdef, every, host=host, here=local)
        if got := _write_or_move(
            call, _currents(graph, SWEEPER, name=sweeper_name(repo)), host, local, launch, SWEEPER, f"repo {repo}"
        ):
            made.append(got)
    return made


def write_prompts(
    call: Callable[..., Any],
    org: orgmod.Org | None,
    teams_cfg: Mapping[str, Mapping[str, Any]],
    graph: Mapping[str, Session],
    host_teams: Mapping[str, Any] | None,
    local: str,
) -> list[str]:
    """Write the record of each repo of a started team in `teams_cfg` that has no current built-in prompts seat
    (`prompts_of`), only where the org has no director (`org.yml`'s `director:`), and return the ids written. The
    record is made from, and on the host of, the first of the repo's started teams by name, as the sweeper's is."""
    if org is None or getattr(org, "director", None) is not None:
        return []
    made: list[str] = []
    for repo, team in sorted(_first_started(org, teams_cfg, host_teams).items()):
        teamdef, host = org.teams[team], str((teams_cfg.get(team) or {}).get("host") or local)
        launch = partial(prompts_launch, org, teamdef, host=host, here=local)
        if got := _write_or_move(
            call, _currents(graph, PROMPTS, name=prompts_name(repo)), host, local, launch, PROMPTS, f"repo {repo}"
        ):
            made.append(got)
    return made


# the repos' passes run in threads of their own and the director is the org's: one of them reads and writes it at a time
_DIRECTOR = threading.Lock()


def _director_in(graph: Mapping[str, Session], want: tuple[str, list[str]] | None = None) -> bool:
    """Whether the pass's snapshot holds a director record (`teamrun.is_director`'s reading, on a `Session`) that
    carries what the key gives (`_launch_of`), where it gives one."""
    return any(
        (s.seat or {}).get("trigger") == orgmod.DIRECTOR_TRIGGER
        and not (s.team or s.builtin or s.superseded_by)
        and (_persons(s.suspended, s.restart_ceiling, s.seat_filled) or not _stale(s.seat_model, s.login_list, want))
        for s in graph.values()
    )


def _launch_of(org: orgmod.Org) -> tuple[str, list[str]] | None:
    """The model and the ordered logins the director's record carries after the cut-over (§4.9e *The launch on a
    login*), from `org.yml`'s `director:`; None before it, or where the key gives no model or no logins (which
    `teams.director_create` refuses)."""
    d = getattr(org, "director", None)
    model, order = getattr(d, "model", None), getattr(d, "logins", None)
    if d is None or not model or not order or not teamstore.first_shape_off():
        return None
    return str(model), list(order)


def _stale(seat_model: Any, login_list: Any, want: tuple[str, list[str]] | None) -> bool:
    """Whether a director record carries another model or list than the key gives."""
    return want is not None and (str(seat_model or ""), list(login_list or ())) != want


def _prefs_stale(seat: Any, spec: Mapping[str, Any] | None) -> bool:
    """Whether a director record's `seat` carries another `{my_preferences}` spec than the person's preferences read
    as now (`prefs.own_spec`, §4.9b *Its first read*, TD-662): a record written before the slot (none on its seat), one
    written with no layer set or with the layers not read, once that has changed. Compared by the path and whether the
    layers were read, never by a failure's words, so a listing failing again in other words writes nothing; a reading
    that failed never replaces a record that carries one (its path, or none set), whose fill still reads the file at
    its path, so one failed listing never turns a good record into a not-read one. None (not read this pass) is never
    stale."""
    if spec is None:
        return False
    had = seat.get("prefs") if isinstance(seat, Mapping) else None
    if not isinstance(had, Mapping):
        return True
    if spec.get("why"):  # a reading that failed knows nothing new: the record's own path, or none set, stands
        return False
    return (had.get("own"), bool(had.get("why"))) != (spec.get("own"), bool(spec.get("why")))


def _persons(suspended: Any, ceiling: Any, filled: Any) -> bool:
    """Whether an ended director record is a person's to bring back, so the stage pass never writes it again (on the
    org's model and logins or on the person's preferences): suspended by a person (§4.8a: only a person lifts a
    suspension, and the pass's `create` has no caller, which `_refuse_suspended` lets through as a person's), past its
    restart ceiling (§6 rule 3: the tick stops and the seat is a person's, a held fill ceiling among them), or holding
    causes it was filled for (`seat_filled`, which a new record would forget, so a cause still standing would fill it
    again). The last waits only until those causes have gone; the first two until a person acts (TD-662)."""
    return bool(suspended) or bool(ceiling) or bool(filled)


def _ended_director(s: Session) -> bool:
    return (
        (s.seat or {}).get("trigger") == orgmod.DIRECTOR_TRIGGER
        and not (s.team or s.builtin or s.superseded_by)
        and is_ended(s)
        and not _persons(s.suspended, s.restart_ceiling, s.seat_filled)
    )


def _rewrite_director(
    call: Callable[..., Any], org: orgmod.Org, record: Mapping[str, Any], why: str = "on the org's model and logins"
) -> list[str]:
    """Write the ended director record again in place, on the key's model and logins and with the person's preferences
    as they read now (`why` says which brought it), its mail kept (a held `create` over an ended record of the name
    supersedes it, §6 rule 3)."""
    name = record.get("name") or record["id"]
    try:
        params = teams.director_create(org)
    except teams.TeamError as e:
        return [f"{name}: the org's director seat not written again — {e}"]
    if params is None:
        return []
    try:
        Path(params["dir"]).mkdir(parents=True, exist_ok=True)
        call("create", **params, keep_mail=True)
    except Exception as e:  # noqa: BLE001 — one not written is a log line and the next pass's to try again
        log.warning("the director record %s could not be written again: %s", record.get("id"), e)
        return []
    return [f"{name}: written again {why}"]


def write_director(  # noqa: C901 — TD-3724
    call: Callable[..., Any], org: orgmod.Org | None, graph: Mapping[str, Session] | None = None
) -> list[str]:
    """The org's director record after the cut-over (§4.9d *How each one runs*): where `org.yml` has `director:` and no
    record holds the seat, written as a first-shape Start writes it (`teamrun.write_director`); where the key is gone,
    each director record removed as Forget removes one, a live one kept until its session ends. Reads the home's
    records afresh (`list`), never the pass's snapshot, so two repos' passes write one record. Returns what was done,
    for the log; an org not read changes nothing. An ended director record whose `{my_preferences}` no longer reads as
    the person's preferences do now (`_prefs_stale`: written before the slot, with no layer set, or with the layers not
    read) is written again too, so a layer set later, or a listing that failed and answers since, reaches its next
    fill (§4.9b *Its first read*, TD-662); that reading is taken only while an ended director record stands. Where the
    pass's `graph` already reads as the key wants (a director record while the key is there, none once it is gone,
    and no ended one on stale preferences), nothing is asked of the home. A record a person holds (`_persons`:
    suspended, past its ceiling, or with causes remembered) is never written again, on either count."""
    if org is None:
        return []
    wanted = getattr(org, "director", None) is not None
    want = _launch_of(org) if wanted else None
    ended = [s for s in (graph or {}).values() if _ended_director(s)]
    spec = prefs.own_spec() if wanted and (graph is None or ended) else None
    if graph is not None and _director_in(graph, want) == wanted and not any(_prefs_stale(s.seat, spec) for s in ended):
        return []
    with _DIRECTOR:
        if wanted:
            for r in (call("list") or ()) if want is not None or spec is not None else ():
                if not teamrun.is_director(r) or not is_ended(r):
                    continue
                if _persons(r.get("suspended"), r.get("restart_ceiling"), r.get("seat_filled")):
                    continue
                if _stale(r.get("seat_model"), r.get("login_list"), want):
                    return _rewrite_director(call, org, r)
                if _prefs_stale(r.get("seat"), spec):
                    return _rewrite_director(call, org, r, "with the person's preferences as they read now")
            return teamrun.write_director(call, org)
        gone = []
        for r in call("list") or ():
            if not teamrun.is_director(r) or not is_ended(r):
                continue
            try:
                call("remove", id=r["id"])
            except Exception as e:  # noqa: BLE001 — one not removed is a log line and the next pass's to try again
                log.warning("the director record %s could not be removed: %s", r.get("id"), e)
                continue
            gone.append(f"{r.get('name') or r['id']}: removed, the org has no director")
        return gone


def _first_started(
    org: orgmod.Org, teams_cfg: Mapping[str, Mapping[str, Any]], host_teams: Mapping[str, Any] | None
) -> dict[str, str]:
    """Each repo of a started team in `teams_cfg` → the first, by name, of its started teams."""
    first: dict[str, str] = {}
    for team in sorted(teams_cfg):
        teamdef = org.teams.get(team)
        if teamdef is not None and stage_start.team_started(host_teams, team):
            first.setdefault(teamdef.repo, team)
    return first


def _currents(graph: Mapping[str, Session], key: str, *, team: str = "", name: str = "") -> list[Session]:
    """Every record of one built-in seat superseded by none: two only while a move is half made (`_write_or_move`)."""
    return [
        s
        for s in graph.values()
        if s.builtin == key and not s.superseded_by and (s.team == team if team else s.name == name)
    ]


def _write_or_move(
    call: Callable[..., Any],
    currents: list[Session],
    host: str,
    local: str,
    launch: Callable[[], teams.Launch],
    key: str,
    of: str,
) -> str:
    """Write the seat's record where none stands, or move the current one where *Where a seat's session launches* now
    gives another host (§4.9d *How each one runs*): the record written on `host`, then the old one marked superseded
    by it with its mail moved (`seat_moved`). The host is read again only while the record is ended and not suspended,
    since a seat's live session finishes where it runs; otherwise nothing is done. Where a record already stands on
    `host` beside an ended one elsewhere — a move whose `seat_moved` failed — only `seat_moved` is asked again.
    Where the one current record stands on `host`, a tech lead's, a sweeper's or a prompts seat's is written again in
    place when the launch it would get now differs from its own (`_rewrite`). Returns the id written, "" where nothing
    was."""
    if not currents:
        return _write(call, launch, key, of)

    def at(s: Session) -> str:
        return s.host or local

    def address(s: Session) -> str:
        return s.id if at(s) == local else f"{s.id}@{at(s)}"

    away = [s for s in currents if at(s) != host and is_ended(s) and not s.suspended]
    if here := [s for s in currents if at(s) == host]:
        for s in away:
            _moved(call, address(s), address(here[0]), of, key, host)
        if key in REWRITTEN and len(currents) == 1:
            return _rewrite(call, here[0], address(here[0]), launch, key, of)
        return ""
    if not away:
        return ""
    got = _write(call, launch, key, of, keep=False)
    if got:
        new = got if host == local or "@" in got else f"{got}@{host}"
        for s in away:
            _moved(call, address(s), new, of, key, host)
    return got


def _slots(prompt_from: Any, key: str) -> dict[str, Any] | None:
    """The slots of a launch's `prompt_from` compared for the seat `key` (`REWRITTEN`), as recorded (a file's path, or
    a text); None with none."""
    slots = prompt_from.get("slots") if isinstance(prompt_from, Mapping) else None
    return {k: slots.get(k) for k in REWRITTEN[key]} if isinstance(slots, Mapping) else None


def _rewrite(
    call: Callable[..., Any], s: Session, address: str, launch: Callable[[], teams.Launch], key: str, of: str
) -> str:
    """Write an ended seat record again in place where a slot `REWRITTEN` compares for `key` — a tech lead's or a
    sweeper's `{repo}` or `{context}`, a prompts seat's `{org}` — of the launch it would get now differs from its launch
    record's (§4.9d *A change of either reaches the seat's record*, TD-2530, TD-3083): its mail kept, and
    its `seat_filled` with it (the host agent's held `create` with `keep_mail` carries it onto the new record). A live,
    suspended or past-its-ceiling record is left (a person's to bring back, §4.8a, §6 rule 3), as is one whose launch
    record cannot be read (`get`'s `launch_slots` None), and a launch that cannot be composed changes nothing this pass.
    A slot is compared as recorded, so an edit inside the same file is no difference: a fill reads the file afresh.
    Returns the id written, "" where nothing was."""
    if not is_ended(s) or s.suspended or s.restart_ceiling:
        return ""
    try:
        got = call("get", id=address)
    except Exception:  # noqa: BLE001 — not read this pass: the next pass reads it again
        log.warning("%s: its %s record %s could not be read", of, key, address, exc_info=True)
        return ""
    had = got.get("launch_slots") if isinstance(got, Mapping) else None
    if not isinstance(had, Mapping):
        return ""  # no launch record to compare with: left as it is
    try:
        x = launch()
    except Exception as e:  # noqa: BLE001 — a launch that cannot be composed changes nothing this pass
        log.warning("%s: its %s launch could not be composed, so %s is left: %s", of, key, address, e)
        return ""
    now = _slots(x.prompt_from, key)
    if now is None or all(had.get(k) == now[k] for k in REWRITTEN[key]):
        return ""
    try:
        made = call("create", **create_params(x, keep_mail=True, builtin=key))
    except Exception:  # noqa: BLE001 — one not written is a log line and the next pass's to try again
        log.exception("%s: its %s record %s could not be written again", of, key, address)
        return ""
    log.info("%s: its %s record %s written again: a slot it launched with changed", of, key, address)
    _say_missing(x, of, key)
    return str(made["id"]) if isinstance(made, Mapping) and made.get("id") else ""


def _say_missing(x: teams.Launch, of: str, key: str) -> None:
    """The log line of a record written with its role's named primer not in the checkout (§4.9d)."""
    if x.missing_primer:
        log.warning("%s: its %s record was written with its primer %s not in the checkout", of, key, x.missing_primer)


def _moved(call: Callable[..., Any], old: str, new: str, of: str, key: str, host: str) -> None:
    """Ask the home to mark `old` superseded by `new` and move its mail; a refusal is a log line, and the next pass,
    reading both records still current, asks again."""
    try:
        call("seat_moved", old=old, new=new)
    except Exception:  # noqa: BLE001 — a log line; the next pass asks again
        log.exception("%s: its %s record moved to %s, but %s was not marked superseded", of, key, host, old)


def _write(
    call: Callable[..., Any], launch: Callable[[], teams.Launch], key: str, of: str, *, keep: bool = True
) -> str:
    """Create one built-in seat's record from `launch()` and return its id, "" where nothing was written: a name a
    live session holds waits for the next pass, a first-shape record of the very name is superseded with its mail kept
    (§4.9d), and a launch that cannot be made or a refused create is a log line."""
    try:
        x = launch()
        on = {"host": x.host} if x.host else {}
        check = call("name_check", dir=str(x.dir), name=x.name, repo=str(x.dir), **on) or {}
        if check.get("verdict") in ("live", "suspended"):
            log.warning("%s: a live session holds %s, so its %s record waits", of, x.name, key)
            return ""
        keep = keep and check.get("verdict") == "supersede" and check.get("holder_state") != "unrecorded"
        got = call("create", **create_params(x, keep_mail=keep, builtin=key))
        _say_missing(x, of, key)
    except Exception:  # noqa: BLE001 — one record failing is a log line, never another's or the pass
        log.exception("%s: its %s record could not be written", of, key)
        return ""
    return str(got["id"]) if isinstance(got, Mapping) and got.get("id") else ""
