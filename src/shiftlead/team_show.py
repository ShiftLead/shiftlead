"""`ao team show <team>`'s read (design §4.9d *Controls and verbs*, TD-2060): the head, the flow with each stage's
model, login now, number and entries, the audits, the built-in set its repo uses, the logins in order and the running
settings.

The host agent calls `call` in a thread through the `shiftlead.home_calls` entry point and hands it what only it holds:
the settings, the login rows and the head. Reads only. The page draws from this same reply.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Mapping
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from sessionorc import builtinstore, cadence, gitinfo, ledger, logins, teamstore
from sessionorc.cadence import NO_PRECHECK, NO_PRECHECK_CURE
from sessionorc.instants import instant
from sessionorc.models import Session
from shiftlead import cure, flow3, flow_save, flowdefs, homes, repoconfig, stage_audit, stage_audit_pass
from shiftlead import org as orgmod
from shiftlead.stage_acts import switch_case
from shiftlead.stage_fetch import SessionsRead, repo_flows_at, sessions_read
from shiftlead.stage_pass import addressed
from shiftlead.stage_read import flow_on
from shiftlead.stagerecord import StageStore, StateError

RUNNING_KEYS = ("schedule", "until", "reserve", "balance", "on_work")
UNREADABLE = (StateError, ValueError, OSError, yaml.YAMLError)
log = logging.getLogger(__name__)


def _root(repo: str, roots: Iterable[str | Path]) -> Path | None:
    return next((p for p in (Path(r).expanduser() for r in roots) if p.name == repo), None)


def repo_size(repo: str, roots: Iterable[str | Path]) -> dict[str, Any]:
    """The newest `size` among the run records of `repo`'s audits, whichever team's, with `error` saying why none
    could be read (design §4.5 screen 11 *The size line*, TD-3676). Nothing is counted here: a record's figures are
    what an audit's start read (§4.9c, `code_size`). A repo with no checkout or no origin here has no records."""
    root = _root(repo, roots)
    if root is None:
        return {"size": None}
    try:
        store = StageStore(root)
        records = store.audits() if store.has_origin() else {}
    except UNREADABLE as e:
        return {"size": None, "error": str(e) or type(e).__name__}
    held = [run for run in records.values() if isinstance(run.get("size"), Mapping)]
    newest = max(held, key=lambda r: (str(r["size"].get("day") or ""), str(r.get("started_at") or "")), default=None)
    return {"size": dict(newest["size"]) if newest else None}


def _as_set(rows: Iterable[Mapping[str, Any]], repo: str, roots: Iterable[str | Path]) -> list[Mapping[str, Any]]:
    """`rows` of flows with each built-in as `repo` sets its audits at origin's default branch (§4.9c *A repo sets a
    built-in flow's audits without copying it*, TD-3160): its text, its document and its problems, a wrong setting's
    among them. Where git could not read the settings a built-in is as it is defined, with `unread` saying so in the
    pick's words. A repo with no checkout here has none to read, which its callers say."""
    rows = list(rows)
    root = _root(repo, roots)
    if root is None or not any(r["place"] == "builtin" for r in rows):
        return rows
    ref = f"origin/{gitinfo.default_branch(root)}"
    settings = repo_flows_at(root, ref)
    out: list[Mapping[str, Any]] = []
    for r in rows:
        if r["place"] != "builtin":
            out.append(r)
        elif settings is None:
            out.append({**r, "unread": f"unknown: {repo}'s {repoconfig.FILE} could not be read at {ref}"})
        else:
            laid = flow3.lay(str(r["name"]), r["text"], settings)
            doc = r["doc"] if laid.problems else laid.doc
            out.append({**r, "text": laid.text, "doc": doc, "problems": laid.problems, "info": laid.checked.info})
    return out


def _flow_doc(team: str, name: str, store: StageStore | None, roots: Iterable[str | Path], repo: str) -> Any:
    """The team's own copy on the state branch, else the flow of that name the org can see, a built-in as the team's
    `repo` sets it: as it is defined where those settings are wrong or could not be read."""
    if store is not None:
        text = store.flow(team)
        if text:
            return repoconfig.parse_yaml(text)
    row = next((r for r in flow_save.listing(roots)["flows"] if r["name"] == name), None)
    return _as_set([row], repo, roots)[0]["doc"] if row else None


def _added_by_repo(flow_doc: Mapping[str, Any], audit: Any) -> bool:
    """Whether `audit` is one the repo adds to a built-in (TD-4124): its `repo-set:` keys then hold `name`."""
    by_audit = flow_doc.get(flow3.REPO_SET)
    keys = by_audit.get(flow3.key_of(audit)) if isinstance(by_audit, Mapping) else None
    return isinstance(keys, list) and "name" in keys


def _set_by_repo(flow_doc: Mapping[str, Any], audit: Any) -> list[str]:
    """The keys of `audit` the repo sets in the copy the team runs, its `repo-set:` (§4.9c *A repo sets a built-in
    flow's audits without copying it*, TD-3160); a hand-edited copy may hold anything there."""
    by_audit = flow_doc.get(flow3.REPO_SET)
    keys = by_audit.get(flow3.key_of(audit)) if isinstance(by_audit, Mapping) else None
    if not isinstance(keys, list) or "name" in keys:  # an added audit is all the repo's: `_added_by_repo` says it
        return []
    return [k for k in keys if k in flow3.REPO_KEYS]


def _maps(value: Any) -> list[Mapping[str, Any]]:
    """A flow's `stages:` or `audits:`, each row a mapping; a hand-edited copy may hold anything there."""
    return [x for x in value if isinstance(x, Mapping)] if isinstance(value, list) else []


def _on(audits: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The `audits` that run: one at `every: never` needs no model (§4.9c, TD-3644)."""
    return [a for a in audits if a.get("every") != flow3.NEVER]


def _now_on(
    order: list[str], model: Any, rows: Mapping[str, Mapping[str, Any]], node: teamstore.HostLogins | None
) -> dict[str, Any]:
    return teamstore.pick(order, str(model), rows) if node is None else node.pick(order, str(model))


def _stop(
    order: list[str], model: Any, rows: Mapping[str, Mapping[str, Any]], on: teamstore.HostLogins, node: bool
) -> dict[str, Any]:
    """A stop's login now, and, where none of the list offers its model, the cure (§4.9d *A team that cannot run says
    why*)."""
    now = _now_on(order, model, rows, on if node else None)
    return {"now": now, "cure": cure.read(order, str(model), on, node=node) if now["state"] == "none" else None}


def node_note(node: teamstore.HostLogins, now: datetime | None = None) -> str | None:
    """What a band read from a node's report says of the report (§4.9d *A team on a node*): that none is held, or,
    the node's link down, how old it is; None where the link is up."""
    if not node.held:
        return f"not checked: {node.why}"
    if node.up:
        return None
    at = instant(node.passed_at)
    if at is None:
        return f"as {node.host} last reported"
    secs = max(0, int(((now or datetime.now(UTC)) - at).total_seconds()))
    n, unit = next(((secs // s, u) for s, u in ((86400, "d"), (3600, "h"), (60, "m")) if secs >= s), (secs, "s"))
    return f"as {node.host} reported {n}{unit} ago"


def _entry(r: Mapping[str, Any]) -> dict[str, Any]:
    asked = r.get("asked")
    return {
        "id": r.get("id"),
        "stage": r.get("stage"),
        "holder": r.get("holder"),
        "waits": r.get("waits"),
        "since": r.get("entered_at"),
        "asked_at": asked.get("at") if isinstance(asked, Mapping) else None,
    }


def _open(records: Iterable[Mapping[str, Any]], team: str) -> list[Mapping[str, Any]]:
    held = [r for r in records if r.get("team") == team and not r.get("closed_at")]
    return sorted(held, key=lambda r: str(r.get("id")))


def _entries(records: Iterable[Mapping[str, Any]], team: str, key: str) -> list[dict[str, Any]]:
    return [_entry(r) for r in _open(records, team) if r.get("stage") == key]


def _login_row(
    lk: str,
    rows: Mapping[str, Mapping[str, Any]],
    names: set[str],
    node: teamstore.HostLogins | None,
    why: str | None,
) -> dict[str, Any]:
    tool, name = logins.split(lk)
    if node is not None and not node.held:
        return {"login": lk, "tool": None, "name": name, "state": "not_read"}
    if node is not None and (absent := node.absent(lk)):
        return {"login": lk, "tool": tool, "name": name, "state": "absent", "why": absent}
    row = rows.get(lk) or {}
    return {
        "login": lk,
        "tool": tool,
        "name": name,
        "label": row.get("label"),
        "state": row.get("state") or "unknown",
        "account": row.get("account"),
        "pin": row.get("pin"),
        "models": [m for m in row.get("models") or () if teamstore.offers(row, m)],
        "why": why,
        "runs_nothing": bool(names) and not any(teamstore.offers(row, m) for m in names),
    }


def _schedule_label(rule: Any, rows: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The label of the login a switched team's schedule names (§4.9d), from this host's login rows; None where it
    names none or the login has no label."""
    lk = rule.get("login") if isinstance(rule, Mapping) else None
    label = (rows.get(str(lk)) or {}).get("label") if lk else None
    return label if isinstance(label, str) and label else None


def view(
    team: str,
    doc: Mapping[str, Any],
    rows: Mapping[str, Mapping[str, Any]],
    head: Mapping[str, Any],
    here: str,
    flow_doc: Any,
    records: Iterable[Mapping[str, Any]],
    *,
    director: bool = False,
    rounds: Mapping[str, str] | None = None,
    node_mark: Mapping[str, Any] | None = None,
    set_marks: Mapping[str, Any] | None = None,
    node: teamstore.HostLogins | None = None,
    no_precheck: bool = False,
    unserved: Iterable[str] = (),
    own: teamstore.HostLogins | None = None,
    elsewhere: Collection[str] = (),
) -> dict[str, Any]:
    """The reply, from what was read. A team not switched has no flow or logins to show yet. `rounds` is when each
    audit, by key, next comes round (`audit_rounds`); one not read is drawn with none. A team on a node is read from
    `node`, the node's report as the home holds it, in place of `rows`, the home's own (§4.9d *A team on a node*,
    TD-2769): *cannot run* where the report says so, or where `node_mark` stands (`node_cannot_run`); with no report
    held the page makes no check. `set_marks` is the home's marks of every built-in set, by name. `no_precheck` marks a
    repo that sets no `precheck` (`cadence.sets_no_precheck`, TD-2421), said with its cure beside *cannot run*, which it
    is not: the team runs, and its pull requests cannot finish. `unserved` is the lack's words where the home reads the
    team's repo as unserved (`seams.unserved`), carried as a list, empty for a served repo: the head's line and its
    Start's refusal (§4.9d *A team whose repo is unserved is not started*, TD-2936), not *cannot run*. `own` is the
    home's read `rows` come from, which a cure reads for a tool not installed here, and `elsewhere` the logins hosts
    other than the team's hold, for its built-in set's line. Each *cannot run* carries its `cure` (`shiftlead.cure`,
    TD-2770): the flow's, each stage's and audit's, and `builtins_cures` by its words."""
    teams = doc.get("teams")
    entry: Mapping[str, Any] = (teams.get(team) if isinstance(teams, Mapping) else None) or {}
    switched = teamstore.switched(doc, team)
    most = entry.get("most") if switched else None
    out: dict[str, Any] = {
        "team": team,
        "switched": switched,
        "version": teamstore.version(doc, team),
        "label": entry.get("label") if switched else None,
        "repo": entry.get("repo") if switched else None,
        "host": entry.get("host") if switched else None,
        "head": {**head, "most": most},
        "settings": {k: entry[k] for k in RUNNING_KEYS if entry.get(k) is not None},
        # the login its schedule names, by its label where one is set, as the `settings` read carries it (§4.2b)
        "login_label": _schedule_label(entry.get("schedule"), rows),
        "flow": None,
        "audits": [],
        "builtins": None,
        "builtins_label": None,  # its built-in set's label, the `builtins_show` read's (§4.2b)
        "builtins_cannot_run": [],
        "builtins_cures": {},
        "logins": [],
        "cannot_run": None,
        "cure": None,
        "no_precheck": None,
        "unserved": [],
        "on_node": False,  # its host is not the home's
        "builtins_note": None,  # its set was not read on its node, and why
        "note": None if switched else teamstore.BEFORE,
    }
    if not switched:
        return out
    host = str(entry.get("host") or here)
    if host == here:
        node = None
    else:
        node = node or teamstore.HostLogins(host)
        rows = node.rows
    on = node or own or teamstore.HostLogins(here, {str(k): dict(r) for k, r in rows.items()}, {})
    out["on_node"] = node is not None
    out["login_label"] = _schedule_label(entry.get("schedule"), rows)
    if lack := [str(x) for x in unserved if x]:
        out["unserved"] = lack
    if no_precheck:
        repo = str(entry["repo"])
        out["no_precheck"] = f"{NO_PRECHECK.format(repo=repo)}: {NO_PRECHECK_CURE.format(repo=repo)}"
    out["builtins"] = builtinstore.repo_set(doc, str(entry["repo"]))
    out["builtins_label"] = builtinstore.sets(doc)[out["builtins"]]["label"]
    order = [str(lk) for lk in entry.get("logins") or ()]
    held_set = builtinstore.sets(doc)[out["builtins"]]
    if node is None or not held_set["logins"]:  # an empty list runs nothing on any host
        lines = _set_home_words(out["builtins"], held_set, on, director, elsewhere)
    else:
        marks = (set_marks or {}).get(out["builtins"])
        lines = _set_node_words(out["builtins"], held_set, marks, director, {host: node}, {host: elsewhere})
        out["builtins_note"] = None if node.held else node_note(node)
    out["builtins_cannot_run"], out["builtins_cures"] = list(lines), lines
    name = str(entry.get("flow") or "")
    good = isinstance(flow_doc, Mapping)
    stages = _maps(flow_doc.get("stages")) if good else []
    audits = _maps(flow_doc.get("audits")) if good else []
    models = list(dict.fromkeys(str(x["model"]) for x in (*stages, *_on(audits)) if x.get("model")))
    numbers = entry.get("at_once") if isinstance(entry.get("at_once"), Mapping) else {}
    keys = [flow3.key_of(s.get("name")) for s in stages]
    held = list(records)
    off_flow = [_entry(r) for r in _open(held, team) if r.get("stage") not in keys]  # all of them, a flow not read
    out["flow"] = {
        "name": name,
        "read": good,
        "lines": flow3.route_lines(stages),
        "gone": [e for e in off_flow if good and e["waits"] == "person"],  # *waiting on you, its stage is gone*
        "unplaced": [e for e in off_flow if not good or e["waits"] != "person"],
        "stages": [
            {
                "key": key,
                "name": s.get("name"),
                "does": s.get("does"),
                "only_when": s.get("only-when"),
                "model": s.get("model"),
                **_stop(order, s.get("model"), rows, on, node is not None),
                "at_once": numbers.get(key),
                "entries": _entries(held, team, key),
            }
            for key, s in zip(keys, stages, strict=True)
        ],
        "no_such_stage": {k: n for k, n in numbers.items() if good and k not in keys},
    }
    out["audits"] = [
        {
            "name": a.get("name"),
            "model": a.get("model"),
            "every": a.get("every"),
            "next": (rounds or {}).get(flow3.key_of(a.get("name"))) or None,
            "set_by_repo": _set_by_repo(flow_doc, a.get("name")),
            "added_by_repo": _added_by_repo(flow_doc, a.get("name")),
            **_stop(order, a.get("model"), rows, on, node is not None),
            **({"cure": None} if a.get("every") == flow3.NEVER else {}),  # one turned off needs no login (TD-3644)
        }
        for a in audits
    ]
    whys = teamstore.reasons(order, rows)
    out["logins"] = [_login_row(lk, rows, set(models), node, whys[lk]) for lk in order]
    if node is not None:
        out["note"] = node_note(node)
        read = teamstore.cannot_run(team, name, models, order, rows, host=host) if good and node.held else None
        out["cannot_run"] = read or node_cannot_run(team, name, order, node_mark, node, models if good else None)
        lacking = teamstore.unoffered(models, order, rows, host=host) if read else (node_mark or {}).get("model")
    elif good:
        out["cannot_run"] = teamstore.cannot_run(team, name, models, order, rows)
        lacking = teamstore.unoffered(models, order, rows)
    if out["cannot_run"]:
        out["cure"] = cure.read(order, str(lacking or ""), on, node=node is not None)
    return out


def node_cannot_run(
    team: str,
    flow: str,
    order: list[str],
    mark: Mapping[str, Any] | None,
    node: teamstore.HostLogins,
    models: list[str] | None = None,
) -> str | None:
    """A team on a node *cannot run* while the home's mark stands (§4.9d *A team on a node*, §4.9e, TD-2068): the node
    reported that no login of the list offers a model, and the mark holds until the team's list or its flow changes,
    so a mark written for another list or flow is read as none — and so is one whose model no stage or audit of the
    flow asks for any longer (`models`, the flow's as read; None, a flow not read, leaves the mark standing), and one
    a later report of the node's cures (`HostLogins.cures`, TD-2769)."""
    if not isinstance(mark, Mapping) or not mark.get("model"):
        return None
    if str(mark.get("flow") or "") != flow or [str(x) for x in mark.get("logins") or ()] != order:
        return None
    if models is not None and str(mark["model"]) not in models:
        return None
    if node.cures(mark.get("at"), order, str(mark["model"])):
        return None
    return f"{team} cannot run {flow}: no login in its list offers {mark['model']} on {node.host}"


def set_node_cannot_run(
    name: str,
    words: str,
    order: list[str],
    model: str,
    marks: Mapping[str, Any] | None,
    nodes: Mapping[str, teamstore.HostLogins],
) -> dict[str, str]:
    """The nodes of `nodes` a built-in set *cannot run* a seat on, `{node: words}` (§4.9d *Where a seat's session
    launches*, §4.9e, TD-2068, TD-2769): where the node's report holds no login of the list offering the seat's model,
    or the home's mark for that node stands — one written for another list or another model is read as none, and so is
    one a later report cures. An empty list is the set's own reading, on no node's line."""
    out: dict[str, str] = {}
    if not order:
        return out
    for host, node in nodes.items():
        mark = marks.get(host) if isinstance(marks, Mapping) else None
        stands = (
            isinstance(mark, Mapping)
            and mark.get("model") == model
            and [str(x) for x in mark.get("logins") or ()] == order
            and not node.cures(mark.get("at"), order, model)
        )
        if stands or node.pick(order, model)["state"] == "none":
            out[host] = f"{name} cannot run {words}: no login in its list offers {model} on {host}"
    return out


def _set_home_words(
    name: str, entry: Mapping[str, Any], on: teamstore.HostLogins, director: bool, elsewhere: Collection[str]
) -> dict[str, dict[str, Any]]:
    """The words of every seat a set cannot run on the home's logins (`builtinstore.cannot_run`), each with its cure."""
    order = list(entry.get("logins") or ())
    said = builtinstore.cannot_run(name, entry, on.rows, director=director)
    out: dict[str, dict[str, Any]] = {}
    for key, _shown, words, _does, _for in builtinstore.seats_of(name):
        line = next((c for c in said if c.startswith(f"{name} cannot run {words}:")), None)
        if line:
            held = builtinstore.order_for(order, key)
            out[line] = cure.read(held, builtinstore.model(entry, key), on, node=False, elsewhere=elsewhere)
    return out


def _set_node_words(
    name: str,
    entry: Mapping[str, Any],
    marks: Any,
    director: bool,
    nodes: Mapping[str, teamstore.HostLogins],
    elsewhere: Mapping[str, Collection[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """The words of every seat a set cannot run on a node of `nodes` (§4.9d *The page*: its tab's dot), each with its
    cure, seat by seat in the page's order; the prompts seat's are not read where the org has a director, as the home's
    own reading is not. `elsewhere` is, by node, the logins other hosts hold."""
    held = marks if isinstance(marks, Mapping) else {}
    order = list(entry.get("logins") or ())
    out: dict[str, dict[str, Any]] = {}
    for key, _shown, words, _does, _for in builtinstore.SEATS:
        if director and key == builtinstore.PROMPTS:
            continue
        model = builtinstore.model(entry, key)
        for host, line in set_node_cannot_run(name, words, order, model, held.get(key), nodes).items():
            out[line] = cure.read(order, model, nodes[host], node=True, elsewhere=(elsewhere or {}).get(host, ()))
    return out


def _has_director() -> bool:
    """Whether the org has a director, whose seat answers the prompts a prompts seat otherwise would (§4.9d). An
    `org.yml` that cannot be read names none, so the prompts row stays a pick."""
    try:
        return orgmod.load().director is not None
    except (ValueError, OSError, yaml.YAMLError):
        return False


def builtins_view(
    *,
    name: str,
    doc: Mapping[str, Any],
    rows: Mapping[str, Mapping[str, Any]],
    roots: Iterable[str | Path],
    director: bool | None = None,
    set_marks: Mapping[str, Any] | None = None,
    nodes: Mapping[str, teamstore.HostLogins] | None = None,
    here: str = "",
    own: teamstore.HostLogins | None = None,
) -> dict[str, Any]:
    """`ao builtins show [<set>]` and the Built-in seats page's read (§4.9d *The page*): `rows` are the home's logins,
    and `nodes` each node's report as the home holds it, by node (TD-2769). A set is read on each node a switched team
    of a repo using it runs on (`builtinstore.set_nodes`): each seat's `node_cannot_run` holds the words per node it
    cannot run on, by the report or by the home's mark there (`builtins_node_cannot`, `set_marks` every set's by name),
    and `node_now` the pick on each node's report, which a job's launch reads. Each set's row (the page's tab) carries
    the words of all its seats. `node_notes` says which of the set's nodes were not read, or how old a report is. A
    seat's `cure` goes with its `cannot_run`, and `node_cures`, by node, with `node_cannot_run` (TD-2770); `own` is the
    home's read `rows` come from."""
    held_nodes = nodes or {}
    own = own or teamstore.HostLogins(here, {str(k): dict(r) for k, r in rows.items()}, {})
    holds = {here: set(rows), **{h: set(n.rows) for h, n in held_nodes.items()}}

    def elsewhere(host: str) -> set[str]:
        """The logins a host other than `host` holds: a set's list is read on each."""
        return set().union(*(keys for h, keys in holds.items() if h != host))

    def nodes_of(n: str) -> dict[str, teamstore.HostLogins]:
        return {h: held_nodes.get(h) or teamstore.HostLogins(h) for h in builtinstore.set_nodes(doc, n, here)}

    has_director = _has_director() if director is None else director
    every = builtinstore.sets(doc)
    if name not in every:
        raise ValueError(f"no built-in set {name!r}")
    repos = [Path(r).expanduser().name for r in roots]
    entry = every[name]
    order = list(entry["logins"])
    whys = teamstore.reasons(order, rows)
    models = {builtinstore.model(entry, s[0]) for s in builtinstore.seats_of(name)}
    cut = teamstore.cut_over(doc)
    cures = _set_home_words(name, entry, own, has_director, elsewhere(here))
    cannot = list(cures)
    on = nodes_of(name)
    marks = (set_marks or {}).get(name)
    marks = marks if isinstance(marks, Mapping) else {}
    seats = []
    for key, shown, words, does, acts_for in builtinstore.seats_of(name):
        by_director = has_director and key == builtinstore.PROMPTS
        model = builtinstore.model(entry, key)
        line = next((c for c in cannot if c.startswith(f"{name} cannot run {words}:")), None)
        # the sorter is the home's alone and reads no node (§4.9f)
        home_only = by_director or key == builtinstore.SORTER
        on_nodes = {} if home_only else set_node_cannot_run(name, words, order, model, marks.get(key), on)
        seats.append(
            {
                "key": key,
                "name": shown,
                "does": does,
                "for": acts_for,
                "model": None if by_director else model,
                "director": by_director,
                "now": None
                if by_director
                else teamstore.pick(
                    builtinstore.order_for(order, key), model, rows, unasked=key == builtinstore.PROMPTS
                ),
                "cannot_run": line,
                "cure": cures.get(line) if line else None,
                "node_cannot_run": on_nodes,
                "node_cures": {h: cure.read(order, model, on[h], node=True, elsewhere=elsewhere(h)) for h in on_nodes},
                "node_now": {}
                if home_only
                else {h: n.pick(order, model, unasked=key == builtinstore.PROMPTS) for h, n in on.items()},
            }
        )
    return {
        "set": name,
        "label": entry["label"],
        "cut_over": cut,
        "note": None if cut else teamstore.BEFORE,
        "version": builtinstore.version(doc),
        "sets": [
            {
                "name": n,
                "label": e["label"],
                "cannot_run": builtinstore.cannot_run(n, e, rows, director=has_director),
                "node_cannot_run": list(_set_node_words(n, e, (set_marks or {}).get(n), has_director, nodes_of(n))),
            }
            for n, e in every.items()
        ],
        "used_by": builtinstore.using(doc, name, repos),
        "named_by": builtinstore.named_by(doc, name),
        "stored_models": dict(entry["models"]),  # what a model pick sends back, a seat with no pick kept
        "seats": seats,
        "logins": [
            _login_row(lk, rows, models, None, whys[lk]) if lk in rows else _node_login(lk, order, models, on)
            for lk in order
        ],
        "nodes": list(on),
        "node_notes": [n for node in on.values() if (n := node_note(node))],
        "order": order,
        "repos": [
            {"repo": r, "set": (s := builtinstore.repo_set(doc, r)), "set_label": every[s]["label"]} for r in repos
        ],
        "cannot_run": cannot,
    }


def _node_login(
    lk: str, order: list[str], models: set[str], nodes: Mapping[str, teamstore.HostLogins]
) -> dict[str, Any]:
    """A login of a set's list the home does not hold: drawn from the first of the set's nodes whose report holds it,
    `on` naming the node, else, a name no report holds, *not read here* (§4.9d *The page*)."""
    for host, node in nodes.items():
        if lk in node.rows:
            return {**_login_row(lk, node.rows, models, node, teamstore.reasons(order, node.rows)[lk]), "on": host}
    tool, name = logins.split(lk)
    return {"login": lk, "tool": tool, "name": name, "state": "not_read"}


def new_refusal(repo: str, flow: str, roots: Iterable[str | Path]) -> str | None:
    """Why **+ New team** cannot take this repo and flow (§4.9d *New team*, TD-2063), or None."""
    where = [Path(r).expanduser() for r in roots]
    if _root(repo, where) is None:
        return f"{repo} is not a registered checkout here"
    if flow not in {str(r["name"]) for r in flow_save.listing(where)["flows"]}:
        return f"there is no flow named {flow}"
    return None


def open_records(team: str, repo: str, roots: Iterable[str | Path]) -> list[str]:
    """The team's open stage records in **Delete**'s words (§4.9d *Delete*, TD-2063): *TD-2101 is in build*, *TD-2084
    waits on you*. A state branch that cannot be read raises: a record not read is never read as no record."""
    root = _root(repo, [Path(r).expanduser() for r in roots])
    if root is None:
        raise StateError(f"{repo} is not a registered checkout here")
    held = [r for r in StageStore(root).entries().values() if r.get("team") == team and not r.get("closed_at")]
    return [
        f"{r.get('id')} waits on you" if r.get("waits") == "person" else f"{r.get('id')} is in {r.get('stage')}"
        for r in sorted(held, key=lambda r: str(r.get("id")))
    ]


def _listed_round(
    team: str,
    key: str,
    every: stage_audit.Clock,
    own: Mapping[str, Any] | None,
    records: Mapping[tuple[str, str], Mapping[str, Any]],
    root: Path,
    f: stage_audit_pass.AuditFacts,
) -> str:
    """A `list:` audit's next round, from the records its key has under the repo's teams and what holds its start
    (§4.9c *When it starts*, `stage_audit.next_listed`): the repo is read only where it can decide the words. It writes
    nothing; a list closed unmerged is the pass's to drop."""
    if own and own.get("holder") and not every.off:
        return "running now"
    ref = f"origin/{gitinfo.default_branch(root)}"
    newest = stage_audit_pass.repo_newest({t: r for (t, k), r in records.items() if k == key}, team, f)
    if newest is None:
        born = None if every.off else stage_audit_pass.born(root, ref)()
        return stage_audit.next_listed(every, stage_audit.AuditReading(born=born), team, team, f.now)
    owner, run = newest
    s = stage_audit.AuditReading(repo_run=run, list_open=False)
    if stage_audit.next_listed(every, s, team, owner, f.now) == "due now" and (ends := run.get("ends")):
        end = ends[-1] if isinstance(ends, list) else None
        got = None  # a hand-edited end that is no object: unread, so the list counts as open
        if isinstance(end, Mapping):
            pr_state = stage_audit_pass.pr_state(root)
            entry_open = stage_audit_pass.entry_open(root, ref, ledger.ledger_path(root))
            got = stage_audit_pass.list_open(end, pr_state, entry_open)
        s = replace(s, list_open=False if got == "unfiled" else got)
    return stage_audit.next_listed(every, s, team, owner, f.now)


def audit_rounds(  # noqa: C901 — TD-3726
    team: str,
    flow_doc: Any,
    store: StageStore | None,
    root: Path | None,
    now: datetime | None = None,
    *,
    sessions: SessionsRead | None = None,
    started: Collection[str] = (),
    homes_read: tuple[Any, str] | None = None,
) -> dict[str, str]:
    """When each of the flow's audits next comes round (`stage_audit.next_round`), by key, from its run record on the
    state branch and, on a `merged-pull-requests` clock, the merges since its base on the default branch that its
    `touching:` counts (TD-3037). A `list:` audit's clock is the repo's, and `sessions` and the `started` teams say
    whether another team's run still holds it (TD-4101). An audit
    whose record cannot be read is left out, so the page draws it with no next clock."""
    if store is None or root is None or not isinstance(flow_doc, Mapping):
        return {}
    now = now or datetime.now(UTC)
    read = sessions or SessionsRead({}, frozenset(), frozenset())  # not read: another team's holder stands
    branch, home = homes_read or (None, "")
    facts = stage_audit_pass.AuditFacts(now=now, sessions=read.sessions, read_nodes=read.read_nodes, started=started)
    left: dict[str, str] = {}
    if branch is not None:
        keys = [flow3.key_of(a.get("name")) for a in _maps(flow_doc.get("audits"))]
        try:
            left = homes.audits_left(store, home, branch, keys, now)
        except UNREADABLE:
            log.warning("which home runs the audits of %s could not be read", team, exc_info=True)
        facts = replace(facts, foreign=homes.not_mine(home, branch, now))
    records: dict[tuple[str, str], dict[str, Any]] | None = None
    count = None
    out: dict[str, str] = {}
    for a in _maps(flow_doc.get("audits")):
        key, every = flow3.key_of(a.get("name")), stage_audit.clock(a.get("every"))
        listed = every is not None and flow3.list_of(a) is not None
        try:
            run = store.audit(team, key)
            if listed and records is None:
                records = store.audits()
        except UNREADABLE:
            continue
        if run is not None and not isinstance(run, Mapping):
            continue  # a hand-edited record that is no object: unread, never the page's failure
        if key in left and not (run and run.get("holder")):
            out[key] = f"run by {left[key]}"
            continue
        if listed:
            out[key] = _listed_round(team, key, every, run, records, root, facts)
            continue
        merged = None
        if facts.foreign is not None and branch is not None:
            try:  # the clock goes from the audit's last run, whichever home made it (§4.4c)
                run, waits = stage_audit_pass.last_run(store, team, key, run, facts)
            except UNREADABLE:
                continue
            if waits:
                out[key] = f"waits for {waits}'s run"
                continue
        if every is not None and every.unit == "merged-pull-requests" and run and run.get("base"):
            if count is None:
                count = stage_audit_pass.merged_since(root, f"origin/{gitinfo.default_branch(root)}")
            merged = count(str(run["base"]), stage_audit_pass.touching_of(a.get("touching")))
        out[key] = stage_audit.next_round(run, every, merged, now)
    return out


def call(
    *,
    team: str,
    doc: Mapping[str, Any],
    rows: Mapping[str, Mapping[str, Any]],
    head: Mapping[str, Any],
    here: str,
    roots: Iterable[str | Path],
    entries: bool = True,
    node_mark: Mapping[str, Any] | None = None,
    set_marks: Mapping[str, Any] | None = None,
    node: teamstore.HostLogins | None = None,
    unserved: Iterable[str] = (),
    own: teamstore.HostLogins | None = None,
    elsewhere: Collection[str] = (),
    marks: Mapping[str, Any] | None = None,
    graph: Mapping[str, Session] | None = None,
    snapshotted: Collection[str] = (),
    mine: bool = True,
    homes_read: tuple[Any, str] | None = None,
) -> dict[str, Any]:
    """The `team_show` RPC's body, in a thread of the host agent. `node_mark` is the home's *cannot run* mark of a
    team on a node (§4.9d *A team on a node*), as the host record keeps it, `set_marks` its marks of the built-in sets,
    `node` the node's logins as it last reported them, `own` the home's read for a team here, and `elsewhere` the logins
    hosts other than the team's hold, `graph` and `snapshotted` the home's sessions and the nodes whose snapshot has
    arrived, which say whether another team's `list:` run still holds. A state branch that cannot be read costs
    the entries and the team's own copy of its flow, said in `unread`, and never the rest of the read. A team that
    is not this home's on the repo (`mine` False, §4.4c) draws no entries and nothing of the branch."""
    where = [Path(r).expanduser() for r in roots]
    if not teamstore.switched(doc, team):
        return view(team, doc, rows, head, here, None, ())
    director = _has_director()
    teams = doc["teams"]
    root = _root(str(teams[team]["repo"]), where)
    store = StageStore(root) if root is not None and mine else None
    unread = None if root is not None else f"{teams[team]['repo']} is not a registered checkout here"
    records: list[dict[str, Any]] = []
    name = str(teams[team].get("flow") or "")
    flow_doc = None
    with store.reading() if store is not None else nullcontext():  # one tip for the page's reads (§4.9c)
        try:
            flow_doc = _flow_doc(team, name, store, where, str(teams[team]["repo"]))
            if store is not None and entries:
                records = list(store.entries().values())
        except UNREADABLE as e:
            unread = f"the state branch could not be read: {e}"
            if flow_doc is None:
                try:
                    flow_doc = _flow_doc(team, name, None, where, str(teams[team]["repo"]))
                except UNREADABLE as again:
                    unread = f"{unread}; the flow could not be read: {again}"
        rounds: dict[str, str] = {}
        if unread is None:
            read = None if graph is None else addressed(sessions_read(graph, snapshotted), here)
            started = tuple(t for t in teams if teamstore.started(marks, t))
            rounds = audit_rounds(team, flow_doc, store, root, sessions=read, started=started, homes_read=homes_read)
    bare = root is not None and cadence.sets_no_precheck(root)
    reply = view(
        team, doc, rows, head, here, flow_doc, records, director=director, rounds=rounds, node_mark=node_mark,
        set_marks=set_marks, node=node, no_precheck=bare, unserved=unserved, own=own, elsewhere=elsewhere,
    )  # fmt: skip
    return {**reply, "unread": unread}


# -- the flow pick and a switch (§4.9d *The flow pick and a switch*, TD-2062) ---------------------------------------

NODE_REPO_FLOW = "unknown: a node's checkout is not read here yet"
# which of a repo's flows a node's checkout holds (`{name: held}`), or why it was not read (§4.9d, TD-2062)
OnNode = Mapping[str, bool] | str | None
SWITCH_LINES = {
    "stays": "stays in {stage}, and its session carries on",
    "to-person": "its stage is gone: it comes to you, its branch and pull request kept",
    "re-enters": "its stage is gone and it has made no move: it enters again by {flow}'s way in, its pull request kept",
    "waits": "still waits on you",
    "merging": "merging, not touched",
}
ENDED = "; its session is ended, and what it had not pushed is lost"


def offered(repo: str, roots: Iterable[str | Path]) -> list[Mapping[str, Any]]:
    """The format-3 flows a team of `repo` could be given: the package's, each as the repo sets its audits (`_as_set`),
    the org's, and its own repo's."""
    where = list(roots)
    rows = flow_save.listing(where)["flows"]
    mine = [r for r in rows if r["doc"] is not None and (r["place"] != "repo" or r.get("repo") == repo)]
    return _as_set(mine, repo, where)


def _offered(team: str, doc: Mapping[str, Any], roots: Iterable[str | Path]) -> list[Mapping[str, Any]]:
    return offered(str(doc["teams"][team]["repo"]), roots)


def _unfit(team: str, row: Mapping[str, Any], node: str | None) -> str | None:
    """What of the flow itself keeps `team` from it, whatever its logins: the repo's settings of a built-in not read, a
    problem of the check, or a coverage audit for a team on `node`."""
    if row.get("unread"):
        return str(row["unread"])
    if row["problems"]:
        return f"cannot run here: {row['problems'][0]}"
    if node is not None and (measured := flow3.coverage_on_node(row.get("doc"), team, node)):
        return f"not followable: {measured}"
    return None


def cannot_pick(
    team: str,
    row: Mapping[str, Any],
    entry: Mapping[str, Any],
    rows: Mapping[str, Any] | None,
    here: str,
    on_node: OnNode = None,
) -> Any:
    """Why `team` cannot run the flow of `row`, *cannot run here: …*, or None. `rows` are the logins of the team's
    host, None for a node whose logins are not read, so its models are not checked. For a team on a node, a repo flow is
    judged by `on_node` (§4.9c *An org flow or role is not usable by a team on a node*): which of the repo's flows the
    node's checkout holds, as the host agent read them there (`node_flow_paths`), or why they were not read."""
    node = str(entry.get("host") or here)
    if unfit := _unfit(team, row, node if node != here else None):
        return unfit
    if node != here:
        if row["place"] == "own":
            return f"not followable: an org flow, and {team} runs on {node} — define it in the repo"
        if row["place"] == "repo":
            if on_node is None:
                return NODE_REPO_FLOW
            if isinstance(on_node, str):
                return f"unknown: {on_node}"
            if not on_node.get(str(row["name"])):
                return f"not followable: {row['name']} is not in {node}'s checkout of {entry.get('repo')} yet"
        if rows is None:
            return None
    doc = row["doc"]
    runs = (*_maps(doc.get("stages")), *_on(_maps(doc.get("audits"))))
    models = list(dict.fromkeys(str(x["model"]) for x in runs if x.get("model")))
    why = teamstore.cannot_run(
        team, str(row["name"]), models, [str(x) for x in entry.get("logins") or ()], rows or {},
        host=node if node != here else "",
    )  # fmt: skip
    return f"cannot run here: {why}" if why else None


def node_flow_paths(team: str, doc: Mapping[str, Any], here: str, roots: Iterable[str | Path]) -> dict[str, str]:
    """For a team on a node, the path in its repo's checkout of each of the repo's flows the home sees, `{name:
    path}`, for the host agent to ask the node for (§4.9c: a repo flow the node's checkout does not hold yet is not
    followable); none for a team here."""
    if str(doc["teams"][team].get("host") or here) == here:
        return {}
    where = [Path(r).expanduser() for r in roots]
    return {
        str(r["name"]): str(flowdefs.REPO_DIR / str(r["name"]) / "flow.yml")
        for r in _offered(team, doc, where)
        if r["place"] == "repo"
    }


def node_checkout(team: str, doc: Mapping[str, Any], repos_of: orgmod.ReposOf) -> str:
    """Where a node team's repo is checked out on its node, found as its start finds it (`org.host_checkout`: the org
    file's path for the node first, else the node's one registry entry of the repo, asked through `repos_of`), for
    the host agent to read its flows there (§4.9c). Where it cannot be told, raises with the start's reason, the node
    named first; the pick then reads each repo flow *unknown*."""
    entry = doc["teams"][team]
    host, repo = str(entry.get("host") or ""), str(entry.get("repo") or "")
    try:
        org = orgmod.load()
    except ValueError as e:  # a start refuses on the same file
        raise ValueError(f"{host}'s checkout of {repo} could not be told: {e}") from None
    try:
        got = orgmod.host_checkout(org, repo, host, repos_of)
    except OSError as e:
        raise ValueError(f"{host}'s registry could not be read ({e})") from None
    if isinstance(got, str):
        raise ValueError(f"{host}'s registry {got}")
    return str(got)


def choices(
    team: str,
    doc: Mapping[str, Any],
    rows: Mapping[str, Mapping[str, Any]] | None,
    here: str,
    roots: Iterable[str | Path],
    on_node: OnNode = None,
) -> list[dict[str, Any]]:
    """The flow pick (§4.9d): every flow the team could be given, each it cannot run with its reason, `current` the
    one it runs. One reading, which the switch is refused by too."""
    where = [Path(r).expanduser() for r in roots]
    entry = doc["teams"][team]
    return [
        {
            "name": r["name"],
            "place": r["place"],
            "current": r["name"] == entry.get("flow"),
            "cannot_run": cannot_pick(team, r, entry, rows, here, on_node),
        }
        for r in _offered(team, doc, where)
    ]


def _keys(flow_doc: Mapping[str, Any], old: Any = None) -> list[str]:
    """The new flow's stage keys whose sessions-at-once number a switch keeps: each the old flow has under the same
    kind, or does not have at all (§4.9d: a stage is kept by its key and kind)."""
    was = (
        {flow3.key_of(s.get("name")): s.get("does") for s in _maps(old.get("stages"))}
        if isinstance(old, Mapping)
        else {}
    )
    return [
        k
        for s in _maps(flow_doc.get("stages"))
        if (k := flow3.key_of(s.get("name"))) not in was or was[k] == s.get("does")
    ]


def _picked(
    team: str,
    flow: str,
    doc: Mapping[str, Any],
    rows: Any,
    here: str,
    where: list[Path],
    check: bool = True,
    on_node: OnNode = None,
) -> Mapping[str, Any]:
    """The flow row a switch to `flow` would run, refused (ValueError) where the team cannot run it; with `check`
    False, only where there is no such flow, for a switch a restart finishes, which was checked when it was pressed —
    and a built-in whose settings by the repo are unread or have since gone wrong, which would be pushed without
    them."""
    entry = doc["teams"][team]
    row = next((r for r in _offered(team, doc, where) if r["name"] == flow), None)
    if row is None:
        raise ValueError(f"there is no flow named {flow} that {team} could be given")
    if flow == entry.get("flow"):
        raise ValueError(f"{team} already runs {flow}")
    if check:
        why = cannot_pick(team, row, entry, rows, here, on_node)
    else:
        host = str(entry.get("host") or here)
        why = _unfit(team, row, host if host != here else None) if row["place"] == "builtin" else None
    if why:
        raise ValueError(f"{team} cannot be switched to {flow}: {why}")
    return row


def switch_lines(
    records: Iterable[Mapping[str, Any]], team: str, new: Mapping[str, Any], old: Any, live: Iterable[str]
) -> list[dict[str, Any]]:
    """What a switch to `new` does to each of the team's open records, from `old`, the flow they were written under
    where it reads: the line the preview draws and the case the tick's reconcile then takes, one function for both
    (`stage_acts.switch_case` over `stage_read.flow_on`). A session is said to be ended only where it is live."""
    alive = set(live)
    was = old if isinstance(old, Mapping) else None
    out = []
    for r in _open(records, team):
        known = flow_on(r, new, was).stage_known
        case = switch_case(r, known)
        holder = r.get("holder")
        ends = case in ("to-person", "re-enters") and bool(holder) and str(holder) in alive
        words = SWITCH_LINES[case].format(stage=r.get("stage"), flow=new.get("name"))
        out.append(
            {
                "id": r.get("id"),
                "stage": r.get("stage"),
                "holder": holder,
                "case": case,
                "ends": ends,
                "pr": r.get("pr"),
                "line": f"{words}{ENDED if ends else ''}",
            }
        )
    return out


def switch_preview(
    *,
    team: str,
    flow: str,
    doc: Mapping[str, Any],
    rows: Mapping[str, Mapping[str, Any]] | None,
    here: str,
    roots: Iterable[str | Path],
    live: Iterable[str] = (),
    on_node: OnNode = None,
    mine: bool = True,
) -> dict[str, Any]:
    """The switch preview (§4.9d): every open record of the team and what a switch to `flow` does to it, and the
    sessions-at-once numbers it drops. `refused` says why the team cannot run it, and Switch now is then disabled. A
    state branch that cannot be read is no preview: a record not read is never read as no record."""
    where = [Path(r).expanduser() for r in roots]
    if not teamstore.switched(doc, team):
        raise ValueError(f"no switched team {team!r}")
    entry = doc["teams"][team]
    out: dict[str, Any] = {
        "team": team,
        "flow": flow,
        "from": entry.get("flow"),
        "version": teamstore.version(doc, team),
    }
    try:
        row = _picked(team, flow, doc, rows, here, where, on_node=on_node)
    except ValueError as e:
        return {**out, "refused": str(e), "records": [], "drops": [], "none_ended": True}
    root = _root(str(entry["repo"]), where)
    if root is None:
        raise StateError(f"{entry['repo']} is not a registered checkout here")
    if mine:
        store = StageStore(root)
        with store.reading():  # the copy and the records over one tip (§4.9c *The records are read once*)
            old = _flow_doc(team, str(entry.get("flow") or ""), store, where, str(entry["repo"]))
            lines = switch_lines(store.entries().values(), team, row["doc"], old, live)
    else:  # another home's name has nothing of this team's on the branch (§4.4c)
        old = _flow_doc(team, str(entry.get("flow") or ""), None, where, str(entry["repo"]))
        lines = []
    keys = set(_keys(row["doc"], old))
    numbers = entry.get("at_once") if isinstance(entry.get("at_once"), Mapping) else {}
    return {
        **out,
        "refused": None,
        "records": lines,
        "drops": sorted(k for k in numbers if k not in keys),
        "none_ended": not any(x["ends"] for x in lines),
    }


def switch_push(
    *,
    team: str,
    flow: str,
    doc: Mapping[str, Any],
    rows: Mapping[str, Mapping[str, Any]] | None,
    here: str,
    roots: Iterable[str | Path],
    check: bool = True,
    on_node: OnNode = None,
    mine: bool = True,
) -> list[str]:
    """A switch's commit point (§4.9d): the team's copy of `flow` pushed to the state branch, unless the copy already
    is it (a switch a restart finishes). Its stage keys, for the numbers kept. Raises where the team cannot run the
    flow (ValueError) and where the branch is not written (`StateError`, a refused push `StateRefused`)."""
    where = [Path(r).expanduser() for r in roots]
    row = _picked(team, flow, doc, rows, here, where, check, on_node)
    repo = str(doc["teams"][team]["repo"])
    root = _root(repo, where)
    if root is None:
        raise StateError(f"{repo} is not a registered checkout here")
    if not mine:  # picking its flow writes its setting alone (§4.4c)
        return _keys(row["doc"], _flow_doc(team, str(doc["teams"][team].get("flow") or ""), None, where, repo))
    store = StageStore(root)
    with store.locked():
        old = _flow_doc(team, str(doc["teams"][team].get("flow") or ""), store, where, repo)
        if store.flow(team) != row["text"]:
            store.put_flow(team, row["text"], again=True)
    return _keys(row["doc"], old)
