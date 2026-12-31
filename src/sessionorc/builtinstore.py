"""The built-in sets (design §4.9d *The built-in seats and their page*, TD-2066): `settings.yml`'s `builtins.<set>` and
`repos.<repo>.builtins`, the page's four writes on them, and the one function that gives a repo's set and a seat's model
and login.

Pure: each function takes the settings document, or the rows a caller read, and neither reads nor writes a file. The
host agent's `builtins_*` calls make the write. Rule 3's fill of a built-in seat reads `seat` (the tick's
`_builtin_login`, §4.9e *The launch on a login*, TD-2068).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from sessionorc import adapters, logins, teamstore
from sessionorc.teamstore import BEFORE, STALE, TeamError

DEFAULT = "default"
# key, the row's name, the words in a *cannot run* line, what it does, whom it acts for
SEATS: tuple[tuple[str, str, str, str, str], ...] = (
    ("tech-lead", "Tech lead", "the tech lead", "answers sessions' questions, tags new entries", "each team"),
    ("prompts", "Prompts", "the prompts seat", "answers permission prompts", "the repo"),
    ("board-answers", "Board answers", "board answers", "carries out what you decided on the board", "the repo"),
    (
        "unheld-pull-requests",
        "Pull requests nobody holds",
        "pull requests nobody holds",
        "cures a red or orphaned pull request",
        "the repo",
    ),
    ("sweeper", "Sweeper", "the sweeper", "the periodic sweep for stranded work", "the repo"),
    ("explainer", "Explainer", "the explainer", "puts each question that waits on you in plain words", "the repo"),
)
# the sixth, the sorter (§4.9f *The sorting*, TD-3636): the home's alone and no repo's, so only the `default` set has it
SORTER = "sorter"
SORTER_SEAT = (SORTER, "Sorter", "the sorter", "what you add", "every repo")
SEAT_KEYS = tuple(s[0] for s in SEATS)
PROMPTS = "prompts"
# the package's models (§4.9d *The store*): what a seat a set leaves out runs on
PACKAGE_MODELS: dict[str, str] = {
    "tech-lead": "opus",
    "prompts": "sonnet",
    "board-answers": "sonnet",
    "unheld-pull-requests": "sonnet",
    "sweeper": "haiku",
    "explainer": "opus",
    SORTER: "sonnet",
}
SET_KEYS = ("label", "models", "logins")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _held(doc: Mapping[str, Any]) -> Mapping[str, Any]:
    value = doc.get("builtins")
    return value if isinstance(value, Mapping) else {}


def seats_of(name: str) -> tuple[tuple[str, str, str, str, str], ...]:
    """The seats a set's page draws and its *cannot run* lines read: the five, and on `default` the sorter too."""
    return (*SEATS, SORTER_SEAT) if name == DEFAULT else SEATS


def _keys_of(name: str) -> tuple[str, ...]:
    return tuple(s[0] for s in seats_of(name))


def _clean_models(value: Any, name: str = DEFAULT) -> dict[str, str]:
    """A set's `models` as written: a hand edit's unknown seat or non-text model is left out, so that seat reads the
    package's."""
    if not isinstance(value, Mapping):
        return {}
    return {k: v for k, v in value.items() if k in _keys_of(name) and isinstance(v, str) and _MODEL.fullmatch(v)}


def _clean_logins(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for lk in value:
        if isinstance(lk, str) and lk not in out:
            tool, name = logins.split(lk)
            if tool and logins.valid_name(name):
                out.append(lk)
    return out


def _read(entry: Any, name: str = DEFAULT) -> dict[str, Any]:
    row = entry if isinstance(entry, Mapping) else {}
    label = row.get("label")
    return {
        "label": label if isinstance(label, str) and label else None,
        "models": _clean_models(row.get("models"), name),
        "logins": _clean_logins(row.get("logins")),
    }


def sets(doc: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Every set, `default` first and the rest by name. Where the file holds no `default`, it reads as the package's
    models and an empty list (§4.9d *The store*)."""
    held = _held(doc)
    first = _read(held[DEFAULT]) if DEFAULT in held else {"label": None, "models": dict(PACKAGE_MODELS), "logins": []}
    names = sorted(
        (n for n in held if isinstance(n, str) and n != DEFAULT), key=str.casefold
    )  # a hand edit's other key
    rest = {n: _read(held[n], n) for n in names}
    return {DEFAULT: first, **rest}


def repo_set(doc: Mapping[str, Any], repo: str) -> str:
    """The set a repo uses: the one it names, else `default`; a name no set holds, a hand edit's, reads `default`."""
    repos = doc.get("repos")
    row = repos.get(repo) if isinstance(repos, Mapping) else None
    named = row.get("builtins") if isinstance(row, Mapping) else None
    return named if isinstance(named, str) and named in sets(doc) else DEFAULT


def named_by(doc: Mapping[str, Any], name: str) -> list[str]:
    """The repos whose `builtins` key names this set, by name. A repo with no pick names none, `default` included."""
    repos = doc.get("repos")
    if not isinstance(repos, Mapping):
        return []
    return sorted(str(r) for r, row in repos.items() if isinstance(row, Mapping) and row.get("builtins") == name)


def host_teams(doc: Mapping[str, Any], host: str, home: str) -> list[str]:
    """The switched teams that run on `host`, by name: a team whose entry names no host is the home's."""
    teams = doc.get("teams")
    names = sorted((t for t in teams if isinstance(t, str)), key=str.casefold) if isinstance(teams, Mapping) else []
    return [t for t in names if teamstore.switched(doc, t) and str(teams[t].get("host") or home) == host]


def host_sets(doc: Mapping[str, Any], teams: Iterable[str]) -> list[str]:
    """The built-in sets the repos of `teams` use, once each, in the teams' order."""
    return list(dict.fromkeys(repo_set(doc, str(doc["teams"][t]["repo"])) for t in teams))


def set_nodes(doc: Mapping[str, Any], name: str, home: str) -> list[str]:
    """The nodes a set is read on (§4.9d *Where a seat's session launches*): each one a switched team of a repo using
    the set runs on, by name."""
    teams = doc.get("teams")
    nodes = {
        str(e.get("host"))
        for t, e in (teams.items() if isinstance(teams, Mapping) else ())
        if teamstore.switched(doc, t) and e.get("host") and repo_set(doc, str(e["repo"])) == name
    }
    return sorted(nodes - {home}, key=str.casefold)


def team_logins(doc: Mapping[str, Any], team: str) -> list[str]:
    """A switched team's login list as it stands; a hand edit's other shape reads as none."""
    held = doc["teams"][team].get("logins")
    return [lk for lk in held if isinstance(lk, str)] if isinstance(held, list) else []


def login_lists(doc: Mapping[str, Any], host: str, home: str) -> dict[str, dict[str, Any]]:
    """Each login of `host` any list names (§4.2b *The page*, *The home's read of a node*; TD-2064, TD-2767): the
    switched teams on that host, and the built-in sets — every one for the `home`'s own, for a node those its teams'
    repos use — whose login list holds it, each `{name, label}`, teams by name and sets in `sets`' order."""
    out: dict[str, dict[str, Any]] = {}

    def add(lk: str, kind: str, name: str, label: Any) -> None:
        row = out.setdefault(lk, {"teams": [], "sets": []})
        if not any(x["name"] == name for x in row[kind]):
            row[kind].append({"name": name, "label": label if isinstance(label, str) and label else None})

    teams = host_teams(doc, host, home)
    for team in teams:
        for lk in team_logins(doc, team):
            add(lk, "teams", team, doc["teams"][team].get("label"))
    used = None if host == home else host_sets(doc, teams)
    for name, entry in sets(doc).items():
        if used is None or name in used:
            for lk in entry["logins"]:
                add(lk, "sets", name, entry["label"])
    return out


def login_holders(doc: Mapping[str, Any], lk: str, host: str, home: str, containers: Iterable[str] = ()) -> list[str]:
    """What keeps a login of `host` from being forgotten, in words (§4.2b *⋯ on a login*, *A change is sent to the
    node*): the lists `login_lists` finds, a switched team of the home whose `schedule.login` still names it, and, for
    the home's login, each team on a node of `containers` whose list names the key, since `ao host up` copies that
    node's login from the home's. A node team's schedule names none: its reset start is refused."""
    row = login_lists(doc, host, home).get(lk) or {"teams": [], "sets": []}
    out = [f"team {t['name']}" for t in row["teams"]] + [f"built-in set {s['name']}" for s in row["sets"]]
    if host != home:
        return out
    for team in host_teams(doc, home, home):
        schedule = doc["teams"][team].get("schedule")
        if isinstance(schedule, Mapping) and schedule.get("login") == lk:
            out.append(f"team {team}'s schedule")
    for node in sorted(containers, key=str.casefold):
        out += [f"team {t} on {node}" for t in host_teams(doc, node, home) if lk in team_logins(doc, t)]
    return out


def model(entry: Mapping[str, Any], seat: str) -> str:
    """The model a set gives a seat: its own, else the package's."""
    return str((entry.get("models") or {}).get(seat) or PACKAGE_MODELS[seat])


def order_for(order: Iterable[str], key: str) -> list[str]:
    """A list as a seat reads it: the sorter's passes over a login whose tool cannot be launched with no tools at all
    (§4.3 `no_tools_args`, §4.9f *It can do nothing but propose*)."""
    if key != SORTER:
        return list(order)
    out = []
    for lk in order:
        ad = adapters.find(logins.split(lk)[0])
        # a tool with no adapter here launches nothing at all, and is read as any other seat reads it
        if ad is None or getattr(ad, "no_tools_args", None):
            out.append(lk)
    return out


def seat(doc: Mapping[str, Any], repo: str, key: str, rows: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The one reading of a repo's built-in seat (§4.9d *The login a seat starts on*): the repo's `set`, the seat's
    `model` and teamstore's first-usable-login `pick` on the set's list, with no team's reserve added. The prompts
    seat's pick passes over a login whose `unattended_args` leave its prompts on (§4.9d *How each one runs*)."""
    name = repo_set(doc, repo)
    entry = sets(doc)[name]
    held = model(entry, key)
    order = order_for(entry["logins"], key)
    return {"set": name, "model": held, "now": teamstore.pick(order, held, rows, unasked=key == PROMPTS)}


def cannot_run(
    name: str, entry: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], *, director: bool = False
) -> list[str]:
    """Each seat this set cannot run, in the page's words (§4.9d): its list is empty, or no login in it offers the
    seat's model. A login offering it but unusable right now is a wait, not this. Where the org has a director the
    prompts seat is not written, so it is not read."""
    order = list(entry.get("logins") or ())
    out: list[str] = []
    for key, _shown, words, _does, _for in seats_of(name):
        if director and key == PROMPTS:
            continue
        held = model(entry, key)
        if not order:
            out.append(f"{name} cannot run {words}: its login list is empty")
        elif not any(teamstore.offers(rows.get(lk) or {}, held) for lk in order_for(order, key)):
            out.append(f"{name} cannot run {words}: no login in its list offers {held}")
    return out


def version(doc: Mapping[str, Any]) -> str:
    """The version of what the page writes: every set and every repo's pick. The page draws one form of them, and a
    repo's other switches save on their own road, so they do not move it."""
    repos = doc.get("repos")
    picks = (
        {str(r): row["builtins"] for r, row in repos.items() if isinstance(row, Mapping) and "builtins" in row}
        if isinstance(repos, Mapping)
        else {}
    )
    return hashlib.sha256(
        json.dumps([{str(k): v for k, v in _held(doc).items()}, picks], sort_keys=True, default=str).encode()
    ).hexdigest()[:12]


def _gate(doc: Mapping[str, Any], sent: str | None) -> None:
    if not teamstore.cut_over(doc):
        raise TeamError(BEFORE)
    if sent is None or sent != version(doc):
        raise TeamError(STALE)


def _models(value: Any, name: str = DEFAULT) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TeamError("models names a seat and its model")
    out: dict[str, str] = {}
    keys = _keys_of(name)
    for key, held in value.items():
        if key not in keys:
            raise TeamError(f"{key!r} is not a built-in seat of {name}: {', '.join(keys)}")
        if not isinstance(held, str) or not _MODEL.fullmatch(held):
            raise TeamError(f"{held!r} is not a model")
        out[key] = held
    return out


def _writable(doc: dict[str, Any]) -> dict[str, Any]:
    """`builtins:` as a mapping to write in, with `default` in it as it reads, so a first write keeps the package's."""
    held = doc.get("builtins")
    out = held if isinstance(held, dict) else {}
    if DEFAULT not in out:
        out[DEFAULT] = {"models": dict(PACKAGE_MODELS), "logins": []}
    doc["builtins"] = out
    return out


def new(doc: dict[str, Any], name: str, label: Any = None) -> str:
    """**+ New set**'s write, in place: `default`'s models and an empty list. Its name follows a team's rule: a login's
    characters, unique compared case-folded, fixed once made. Refused before the cut-over."""
    if not teamstore.cut_over(doc):
        raise TeamError(BEFORE)
    if not isinstance(name, str) or not logins.valid_name(name):
        raise TeamError(f"{name!r} is not a set's name: letters, digits, dashes and underscores, at most 24")
    if name.casefold() in {n.casefold() for n in sets(doc)}:
        raise TeamError(f"there is already a set named {name}")
    words = teamstore._label(label)
    models = {k: v for k, v in sets(doc)[DEFAULT]["models"].items() if k != SORTER}
    held = _writable(doc)
    held[name] = {**({"label": words} if words else {}), "models": models, "logins": []}
    return f"built-in set {name} made"


def apply(doc: dict[str, Any], name: str, change: Mapping[str, Any], sent: str | None) -> str:
    """One `builtins_set` on the document, in place: its words for the commit line. `models` is the whole mapping; an
    empty label clears the label."""
    _gate(doc, sent)
    if name not in sets(doc):
        raise TeamError(f"no built-in set {name!r}")
    if len(change) != 1 or next(iter(change)) not in SET_KEYS:
        raise TeamError(f"builtins_set takes one of {', '.join(SET_KEYS)}")
    key, value = next(iter(change.items()))
    if key == "label":
        new_value: Any = teamstore._label(value)
    elif key == "models":
        new_value = _models(value, name)
    else:
        new_value = teamstore._logins(value)
    store = _writable(doc)
    entry = store[name] if isinstance(store.get(name), dict) else store.setdefault(name, {})
    if not isinstance(entry, dict):  # a hand edit's non-mapping: this write replaces it
        entry = store[name] = {}
    if new_value is None:
        entry.pop(key, None)
    else:
        entry[key] = new_value
    return f"built-in set {name} {key} {'cleared' if new_value is None else 'set'}"


def delete(doc: dict[str, Any], name: str, sent: str | None) -> str:
    """**Delete**'s write, in place: refused for `default`, and for a set a repo names until its pick moves."""
    _gate(doc, sent)
    if name == DEFAULT:
        raise TeamError("the default set always exists")
    if name not in sets(doc):
        raise TeamError(f"no built-in set {name!r}")
    if using := named_by(doc, name):
        raise TeamError(f"{name} is used by {', '.join(using)}: move their pick first")
    del doc["builtins"][name]
    return f"built-in set {name} deleted"


def pick(doc: dict[str, Any], repo: str, name: str, sent: str | None) -> str:
    """`repo_builtins`' write, in place: the set a repo uses. `default` is the key's absence (§4.9d *The store*)."""
    _gate(doc, sent)
    if not isinstance(repo, str) or not repo:
        raise TeamError("name the repo")
    if name not in sets(doc):
        raise TeamError(f"no built-in set {name!r}")
    repos = doc.get("repos")
    held = repos if isinstance(repos, dict) else {}
    row = held.get(repo)
    entry = dict(row) if isinstance(row, Mapping) else {}
    if name == DEFAULT:
        entry.pop("builtins", None)
    else:
        entry["builtins"] = name
    if entry:
        held[repo] = entry
    else:
        held.pop(repo, None)
    if held:
        doc["repos"] = held
    else:
        doc.pop("repos", None)
    return f"{repo} uses built-in set {name}"


def using(doc: Mapping[str, Any], name: str, repos: Iterable[str]) -> list[str]:
    """The registered repos that use this set, `default` taking every repo that names none."""
    return [r for r in repos if repo_set(doc, r) == name]
