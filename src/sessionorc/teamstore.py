"""A team's settings after the cut-over (design §4.9d *What a team is*, *Sessions at once*, *The logins, in order*,
TD-2060): the keys under `settings.yml` `teams.<team>` that only the team page writes, the `cut_over` marker that gates
those writes, and the one function that picks a login for a model.

Pure, but for `first_shape_off`: each function takes the settings document, or the rows a caller read, and neither
reads nor writes a file. The host agent's `team_set` makes the write. No launch calls `pick` yet: that is the launch
path's (§4.9e, TD-1976).
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sessionorc import adapters, logins, reading
from sessionorc import settings as settings_mod
from sessionorc.instants import instant
from sessionorc.store import HostStore

STORE_KEYS = ("label", "repo", "host", "logins", "at_once", "most")
SET_KEYS = ("label", "logins", "at_once", "most")  # what `team_set` writes; `repo` and `host` never change
LABEL_MAX = 60
BEFORE = "after the switch-over"
STALE = "changed since this page read it — reload"
GONE = "this went at the switch-over: use the team page"  # a first-shape verb or control, §4.9e
GONE_SET = (  # `ao team size` and `ao team max` after the cut-over (§4.7 *`ao team set`*, TD-3001)
    "this went at the switch-over: use the team page, or `ao team set <team> --at-once <stage>=<n>` or `--most <n>`"
)
NO_PR_HELD = "no pull request is held after the switch-over"  # `ao pr held`'s answer, §4.9e
FIRST_SHAPE_KEYS = ("on_work", "flow", "size", "max")  # `settings.yml` team keys only the first shape's verbs write


class TeamError(ValueError):
    """A team write refused, its words the person's to read."""


def cut_over(doc: Mapping[str, Any]) -> str | None:
    """The cut-over's marker, the one reading of it (§4.9d *What the cut-over's move must produce*): its date, or
    None before the window has written it."""
    value = doc.get("cut_over")
    return str(value) if value else None


def first_shape_off() -> bool:
    """Whether the first shape is off, for a reader outside the tick (§4.9e *What decides which shape runs*): the
    marker in `settings.yml`, and where that file does not read, the home's last reading in `host.json`. Read once a
    reading (`reading.once`, TD-3410)."""
    return reading.once(("teamstore.first_shape_off",), _first_shape_off)


def _first_shape_off() -> bool:
    doc = settings_mod.read()
    return cut_over(doc) is not None if doc is not None else HostStore().load().get("first_shape_off") is True


def _entry(doc: Mapping[str, Any], team: str) -> Mapping[str, Any]:
    teams = doc.get("teams")
    entry = teams.get(team) if isinstance(teams, Mapping) else None
    return entry if isinstance(entry, Mapping) else {}


def login_list(doc: Mapping[str, Any], team: str) -> list[str]:
    """A switched team's logins in order as its setting holds them (§4.9d); none for a team that is not switched."""
    listed = _entry(doc, team).get("logins") if switched(doc, team) else None
    return [lk for lk in listed if isinstance(lk, str)] if isinstance(listed, list) else []


def own_login(order: Iterable[str], held: Iterable[str], tool: str = "") -> str | None:
    """The login a session the person starts in a team defaults to (§4.9e *A session the person starts*, TD-3418): the
    first of the team's list, of `tool` where one is named, that its host holds; None where there is none."""
    here = set(held)
    return next((lk for lk in order if lk in here and (not tool or logins.split(lk)[0] == tool)), None)


def switched(doc: Mapping[str, Any], team: str) -> bool:
    """Whether a team is switched (§4.9d *Before and after the cut-over*): `settings.yml` holds its `repo`."""
    repo = _entry(doc, team).get("repo")
    return isinstance(repo, str) and bool(repo.strip())


def version(doc: Mapping[str, Any], team: str) -> str:
    """The version of what the team page's writes change: its store keys and its flow. The running settings save on
    their own road (`set_settings`), so a changed stop time does not refuse a press on a page drawn before it."""
    entry = _entry(doc, team)
    held = {k: entry[k] for k in (*STORE_KEYS, "flow") if entry.get(k) is not None}
    return hashlib.sha256(json.dumps(held, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _label(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TeamError("a label is text")
    text = value.strip()
    if "\n" in text or "\r" in text:
        raise TeamError("a label is one line")
    if len(text) > LABEL_MAX:
        raise TeamError(f"a label is at most {LABEL_MAX} characters")
    return text or None


def _logins(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise TeamError("logins is the whole list, each <tool>:<name>")
    out: list[str] = []
    for lk in value:
        tool, name = logins.split(lk) if isinstance(lk, str) else ("", "")
        if not tool or not logins.valid_name(name):
            raise TeamError(f"{lk!r} is not a login: each is <tool>:<name>")
        if lk in out:
            raise TeamError(f"{lk} is in the list twice")
        out.append(lk)
    return out


def _number(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise TeamError(f"{what} is a whole number of 1 or more, not {value!r}")
    return value


def _at_once(current: Any, value: Any) -> dict[str, int]:
    """`current` with `value`'s keys laid over it: a number sets a stage's, None removes it."""
    if not isinstance(value, Mapping) or not value:
        raise TeamError("at_once names a stage and its number")
    out = dict(current) if isinstance(current, Mapping) else {}
    for key, n in value.items():
        if not isinstance(key, str) or not key or key != key.strip().lower().replace(" ", "-"):
            raise TeamError(f"{key!r} is not a stage's key")
        if n is None:
            out.pop(key, None)
        else:
            out[key] = _number(n, f"at_once.{key}")
    return out


def plan(  # noqa: C901 — TD-3726
    doc: Mapping[str, Any], team: str, change: Mapping[str, Any], sent: str | None, *, clear: str | None = None
) -> dict[str, Any]:
    """Every refusal of one `team_set` (§4.9d *Controls and verbs*, TD-3001), in its order, and each key's new value:
    before the cut-over, a team that is not switched, a newer version, then each value. `change` holds one or more of
    `SET_KEYS`; `clear` may name `most` beside the others, never beside `most`. `at_once` comes back merged over the
    held map, None where it empties; a None value clears its key. Writes nothing."""
    if not cut_over(doc):
        raise TeamError(BEFORE)
    if not switched(doc, team):
        raise TeamError(f"no switched team {team!r}")
    if sent is None or sent != version(doc, team):
        raise TeamError(STALE)
    if clear is not None and (clear != "most" or "most" in change):
        raise TeamError("team_set clears most, and never beside most")
    if any(k not in SET_KEYS for k in change) or not (change or clear):
        raise TeamError(f"team_set takes one or more of {', '.join(SET_KEYS)}")
    entry = _entry(doc, team)
    out: dict[str, Any] = {}
    if "label" in change:
        out["label"] = _label(change["label"])
    if "logins" in change:
        out["logins"] = _logins(change["logins"])
    if "at_once" in change:
        out["at_once"] = _at_once(entry.get("at_once"), change["at_once"]) or None
    if "most" in change:
        out["most"] = None if change["most"] is None else _number(change["most"], "most")
    if clear is not None:
        out["most"] = None
    return out


def added(doc: Mapping[str, Any], team: str, new: Mapping[str, Any]) -> list[str]:
    """The logins `new`'s list adds to the team's held one, in order: what the home checks against its own `tools`
    read for a team on the home (a login already in the list passes)."""
    held = {str(lk) for lk in _entry(doc, team).get("logins") or ()}
    return [lk for lk in new.get("logins") or () if lk not in held]


def write(doc: dict[str, Any], team: str, new: Mapping[str, Any]) -> tuple[str, dict[str, dict[str, Any]]]:
    """`plan`'s values on the document, in place, each key equal to what the team holds left out (`at_once` stage by
    stage): its words for the commit line, and `set`, `{<key>: {was, now}}` with keys `label`, `logins`, `most` and
    `at_once.<stage>`, `{}` where nothing changed and nothing was written."""
    entry = doc["teams"][team]
    done: dict[str, dict[str, Any]] = {}
    words: list[str] = []
    for key in SET_KEYS:
        if key not in new:
            continue
        was, now = entry.get(key), new[key]
        if key == "at_once":
            held = was if isinstance(was, Mapping) else {}
            got = now or {}
            moved = {
                f"at_once.{k}": {"was": held.get(k), "now": got.get(k)}
                for k in dict.fromkeys([*held, *got])
                if held.get(k) != got.get(k)
            }
            if not moved:
                continue
            done.update(moved)
        else:
            if was == now:
                continue
            done[key] = {"was": was, "now": now}
        if now is None:
            entry.pop(key, None)
        else:
            entry[key] = now
        words.append(f"{key} {'cleared' if now is None else 'set'}")
    return (f"{team} {', '.join(words)}" if words else f"{team}: nothing to change"), done


def apply(
    doc: dict[str, Any], team: str, change: Mapping[str, Any], sent: str | None, *, clear: str | None = None
) -> tuple[str, dict[str, dict[str, Any]]]:
    """One `team_set` on the document, in place: `plan`'s refusals, then `write`. The login check against the home's
    `tools` read is the caller's, between the two (`rpc_team_set`)."""
    return write(doc, team, plan(doc, team, change, sent, clear=clear))


def switch(doc: dict[str, Any], team: str, flow: str, sent: str | None, keys: Iterable[str]) -> str:
    """A switch's write (§4.9d *The flow pick and a switch*, TD-2062), in place: `flow` set, and `at_once` keeping the
    numbers of the stage keys the new flow has, `keys`. Refused before the cut-over, for a team that is not switched,
    over a newer version and to the flow it runs."""
    if not cut_over(doc):
        raise TeamError(BEFORE)
    if not switched(doc, team):
        raise TeamError(f"no switched team {team!r}")
    if sent is None or sent != version(doc, team):
        raise TeamError(STALE)
    entry = doc["teams"][team]
    if not isinstance(flow, str) or not flow.strip():
        raise TeamError("a switch names a flow")
    if flow == entry.get("flow"):
        raise TeamError(f"{team} already runs {flow}")
    entry["flow"] = flow
    held = entry.get("at_once")
    if isinstance(held, Mapping):
        kept = {k: n for k, n in held.items() if k in set(keys)}
        if kept:
            entry["at_once"] = kept
        else:
            entry.pop("at_once", None)
    return f"{team} switched to {flow}"


def new(doc: dict[str, Any], name: str, *, label: Any, repo: str, host: str, flow: str) -> str:
    """**+ New team**'s write (§4.9d *New team*, TD-2063), in place: the team stopped, with an empty login list. Its
    name follows a login's rule, is unique compared case-folded and is fixed once made. Refused before the cut-over."""
    if not cut_over(doc):
        raise TeamError(BEFORE)
    if not logins.valid_name(name):
        raise TeamError(f"{name!r} is not a team's name: letters, digits, dashes and underscores, at most 24")
    teams = doc.get("teams")
    held = teams if isinstance(teams, dict) else {}
    if name.casefold() in {str(n).casefold() for n in held}:
        raise TeamError(f"there is already a team named {name}")
    for what, value in (("repo", repo), ("host", host), ("flow", flow)):
        if not isinstance(value, str) or not value.strip():
            raise TeamError(f"a new team needs a {what}")
    entry: dict[str, Any] = {"repo": repo, "host": host, "flow": flow, "logins": []}
    if (words := _label(label)) is not None:
        entry["label"] = words
    doc["teams"] = {**held, name: entry}
    return f"{name} made"


def delete(doc: dict[str, Any], team: str, sent: str | None) -> str:
    """**Delete**'s write (§4.9d *Delete*, TD-2063), in place: `teams.<team>` goes. Refused before the cut-over, for a
    team that is not switched and over a newer version; what else refuses it is the caller's to read."""
    if not cut_over(doc):
        raise TeamError(BEFORE)
    if not switched(doc, team):
        raise TeamError(f"no switched team {team!r}")
    if sent is None or sent != version(doc, team):
        raise TeamError(STALE)
    del doc["teams"][team]
    if not doc["teams"]:
        del doc["teams"]
    return f"{team} deleted"


def declared_line(names: Iterable[str], declared: Iterable[str]) -> str:
    """What a repo's ledger writes on its `Fields:` line to declare `names` (§4.4 *The move from one team to two*): the
    names it already declares first, in their order."""
    have = [str(d) for d in declared]
    known = {d.casefold() for d in have}
    return "Team = " + " | ".join([*have, *(n for n in names if n.casefold() not in known)])


def declared_names(repo: str, readings: Mapping[str, Any]) -> list[str] | None:
    """The team names `repo`'s ledger declares, or None for a ledger not read."""
    r = next((v for v in readings.values() if isinstance(v, Mapping) and v.get("name") == repo), None)
    led = (r or {}).get("ledger")
    if not isinstance(led, Mapping) or "error" in led or "declared_teams" not in led:
        return None
    return [str(t) for t in led.get("declared_teams") or ()]


def undeclared(team: str, repo: str, teams: Mapping[str, list[str]], readings: Mapping[str, Any]) -> str | None:
    """The line a repo's ledger still needs while it has two or more teams and does not declare `team` (§4.9d *New
    team*, TD-2063), or None. A ledger not read marks nothing, as a Start on it passes."""
    names = teams.get(repo) or []
    declared = declared_names(repo, readings)
    if len(names) < 2 or declared is None:
        return None
    return None if team.casefold() in {d.casefold() for d in declared} else declared_line(names, declared)


def switched_by_repo(doc: Mapping[str, Any]) -> dict[str, list[str]]:
    """`{repo: its switched teams}`, by name, as `settings.yml` holds them (`sessionorc` reads no `org.yml`)."""
    teams = doc.get("teams")
    out: dict[str, list[str]] = {}
    for n in sorted(teams if isinstance(teams, Mapping) else {}, key=lambda x: str(x).casefold()):
        if switched(doc, str(n)):
            out.setdefault(str(_entry(doc, str(n))["repo"]).strip(), []).append(str(n))
    return out


def undeclared_refusal(team: str, repo: str, line: str) -> str:
    """Start's refusal of an undeclared team (§4.9d *New team*, TD-2670), in the team page's words."""
    return (
        f"{team}: undeclared in {repo}'s ledger, so its Start is refused. "
        f"A pull request to that repo's ledger writes on its Fields: line: {line}"
    )


STARTED_BY = ("person", "schedule")  # who sets the started mark (§4.9d *Started is a mark the home keeps*)
STOPPED_BY = ("person", "until", "taken")  # who clears it: Wind down, the stop time, or another home's list


def started(host_teams: Mapping[str, Any] | None, team: str) -> bool:
    """Whether the team is started: the home's `host` record's `teams.<team>.started` (§4.9d *Started is a mark the
    home keeps*). Every *while the team is started* after the cut-over reads this and nothing else."""
    rec = (host_teams or {}).get(team)
    return isinstance(rec, Mapping) and isinstance(rec.get("started"), Mapping)


def mark_started(host_teams: dict[str, Any], team: str, by: str, at: str) -> bool:
    """**Start**'s write, in place: `started: {since, by}` set and `stopped` deleted, the person's Start or the
    schedule's alike. False, and nothing written, where the team is already started."""
    if by not in STARTED_BY:
        raise ValueError(f"a team is started by {' or '.join(STARTED_BY)}, not {by!r}")
    rec = host_teams.setdefault(team, {})
    if isinstance(rec.get("started"), Mapping):
        return False
    rec.pop("stopped", None)
    rec["started"] = {"since": at, "by": by}
    return True


def mark_stopped(host_teams: dict[str, Any], team: str, by: str, at: str) -> bool:
    """**Wind down**'s write and the stop time's, in place: the mark cleared and `stopped: {at, by}` written beside it.
    Only a set mark is cleared, so a stop on a team that is not started writes nothing and never overwrites a stop the
    person made (§6 *Team stop time*): False then."""
    if by not in STOPPED_BY:
        raise ValueError(f"a team is stopped by {' or '.join(STOPPED_BY)}, not {by!r}")
    rec = host_teams.get(team)
    if not isinstance(rec, dict) or not isinstance(rec.get("started"), Mapping):
        return False
    del rec["started"]
    rec["stopped"] = {"at": at, "by": by}
    return True


def stop_time_due(host_teams: Mapping[str, Any] | None, team: str, until: Any, now: datetime) -> bool:
    """Whether the team's stop time clears its started mark now (§6 *Team stop time*, *After the cut-over*): the
    instant has passed and the mark was set before it. A stop time is one instant and spent once passed, so a Start
    after it (the mark's `since` at or past the instant) is not stopped by it again, and a team that is not started
    has nothing to clear. An instant or a `since` that does not parse clears nothing."""
    rec = (host_teams or {}).get(team)
    mark = rec.get("started") if isinstance(rec, Mapping) else None
    if not isinstance(mark, Mapping):
        return False
    inst, since = instant(until), instant(mark.get("since"))
    return inst is not None and since is not None and since < inst <= now


def rekey(doc: dict[str, Any], flow: str, renames: Mapping[str, str]) -> list[str]:
    """Each switched team on `flow` with its `at_once` keys renamed, in place (§4.9c *A switch or a rename re-keys the
    records*): the teams changed. Renames are applied at once, so a swap of two names holds, and a renamed stage's
    number wins over a stale key."""
    changed: list[str] = []
    teams = doc.get("teams")
    if not renames or not isinstance(teams, dict):
        return changed
    for team, entry in teams.items():
        if not switched(doc, team) or entry.get("flow") != flow or not isinstance(entry.get("at_once"), dict):
            continue
        held = entry["at_once"]
        now = {k: n for k, n in held.items() if k not in renames}  # a stale key a stage is renamed onto gives way
        now.update({renames[k]: n for k, n in held.items() if k in renames})
        if now != entry["at_once"]:
            entry["at_once"] = now
            changed.append(str(team))
    return changed


def _at_reserve(entry: Mapping[str, Any] | None, extra: int, now: datetime, metered: bool = False) -> bool:
    """Whether an account's `gate` entry is at its reserve for one login, the team's `reserve` added (§6 *Usage gate*).
    A metered window's line is its amount, reserve 0 as the gate reads it, since its `pct` is the spend over the amount.
    An account whose logins disagree on billing is read by the rows of this login's billing alone. A window the gate
    has no number for is never over."""
    rows = [dict(r) for r in (entry or {}).get("windows") or () if isinstance(r, Mapping)]
    if (entry or {}).get("billing") == "mixed":
        rows = [r for r in rows if bool(r.get("metered")) == metered]
    rows = [r for r in rows if r.get("metered") or r.get("reserve") is not None]
    by_label = {str(r.get("label")): 0 if r.get("metered") else r["reserve"] for r in rows}
    return settings_mod.crossed(settings_mod.lines(by_label, rows, now, extra)) is not None


def login_rows(
    read: Mapping[str, Any], accounts: Mapping[str, Any], extra: int = 0, now: datetime | None = None
) -> dict[str, dict[str, Any]]:
    """`pick`'s rows from the host's `tools` read and the `gate` reply's `accounts`, by login key: each login's
    `state`, `account`, `mismatch` (§4.2b *Matching across a restart*), `pin`, `version` (its entry's) and `host` (the
    read's), which Clear pin sends, `asks` (its `unattended_args` leave its prompts on), its account's model `models`,
    `models_unread` where the account's model table was not read (no families, marked unconfirmed), and `at_reserve`
    with the team's `extra` added."""
    when = now or datetime.now(UTC)
    out: dict[str, dict[str, Any]] = {}
    for card in read.get("tools") or ():
        by_key = {str(a.get("key")): a for a in card.get("accounts") or ()}
        needs_ok = _needs_ok(card, read.get("host"))
        for lg in card.get("logins") or ():
            account = lg.get("account")
            held = by_key.get(str(account)) or {}
            out[logins.key(str(card.get("adapter")), str(lg.get("name")))] = {
                "label": lg.get("label"),
                "state": lg.get("state"),
                "account": account,
                "mismatch": bool(lg.get("mismatch")),
                "pin": lg.get("pin"),
                "version": lg.get("version"),
                "host": read.get("host"),
                "needs_ok": needs_ok,
                "asks": asks(str(card.get("adapter")), (lg.get("settings") or {}).get("unattended_args")),
                "models": list((held.get("models") or {}).get("families") or ()),
                "models_unread": bool(account)
                and not (held.get("models") or {}).get("families")
                and bool((held.get("models") or {}).get("unconfirmed", True)),
                "at_reserve": bool(account)
                and _at_reserve(
                    accounts.get(str(account)),
                    extra,
                    when,
                    (lg.get("settings") or {}).get("billing") == "metered",
                ),
            }
    return out


def _needs_ok(card: Mapping[str, Any], host: Any) -> list[str]:
    """What the tool of a `tools` card lacks on `host`, the read's own, and the person has not allowed (§4.3 *Unattended
    work needs a usage reading and a limit*): a node's login is judged by what the node's own adapter lacks."""
    said = card.get("unattended")
    if not isinstance(said, Mapping):
        return []
    lacks = [k for k, at in (said.get("lacks") or {}).items() if host in (at or ())]
    return adapters.unallowed(str(card.get("adapter")), lacks, {"unattended_ok": {card.get("adapter"): said.get("ok")}})


def asks(tool: str, args: Any) -> bool:
    """Whether an unattended launch on a login's `unattended_args` leaves its prompts on (§4.9d *How each one runs*):
    they are given and lack one of the tool's `skip_args` (§4.3). False where the tool has no adapter here or names
    no `skip_args`, unread, and where none are given, since the launch then passes its own."""
    try:
        skip = getattr(adapters.get(tool), "skip_args", None)
    except KeyError:
        return False
    if not isinstance(skip, (list, tuple)) or not skip:
        return False
    given = [str(a) for a in args] if isinstance(args, (list, tuple)) else []
    return bool(given) and not all(a in given for a in skip)


def offers(row: Mapping[str, Any], model: str) -> bool:
    """Whether a login offers a model family: its account's `models`, narrowed by its `pin` (§4.9d)."""
    if row.get("needs_ok"):
        return False  # its tool needs the person's OK (§4.3): it offers no model to a pick
    families = row.get("models") or ()
    pin = row.get("pin")
    return model in families and (not pin or pin == model)


def unusable(row: Mapping[str, Any]) -> str | None:
    """Why a login is not usable now, or None (§4.9d *The logins, in order*). The smoke pass is TD-2046's, unread."""
    state = row.get("state")
    if state == "limited":
        return "limited"
    if state != "signed_in":
        return "not signed in"
    if not row.get("account"):
        return "its account is not named"
    if row.get("mismatch"):
        return "its account's logins read different accounts"
    if row.get("at_reserve"):
        return "at its reserve"
    return None


def reasons(order: Iterable[str], rows: Mapping[str, Mapping[str, Any]]) -> dict[str, str | None]:
    """Why each login of the list is not usable, in order, or None: `unusable`, and a login on an account an earlier
    unusable login of the list shares is unusable too (§4.9d *The logins, in order*). The pick and the page read it."""
    barred: set[str] = set()
    out: dict[str, str | None] = {}
    for lk in order:
        row = rows.get(lk) or {}
        account = row.get("account")
        if row.get("needs_ok"):
            out[lk] = "needs your OK on Tools"  # it bars no login that shares its account (§4.9d)
            continue
        why = unusable(row)
        if why is None and account in barred:
            why = "shares an account with an unusable login above it"
        if why is not None and account:
            barred.add(str(account))
        out[lk] = why
    return out


# the two refusals of a create that picks on its own host (§4.9e *A team on a node*): the home reads which by the words
NO_LOGIN_USABLE = "no login usable"
NO_LOGIN_OFFERS = "no login offers"


def models_unread(order: Iterable[str], rows: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The usable logins of `order` whose account's model table was not read (§4.9d *A team on a node*, TD-2582): a
    pick that finds no login offering a model while one of these stands waits, never *no login offers*."""
    return [lk for lk, why in reasons(order, rows).items() if why is None and (rows.get(lk) or {}).get("models_unread")]


HOLD_FIRST = timedelta(minutes=10)  # a node's refusal holds its model back this long (§4.9d *A team on a node*)
HOLD_MOST = timedelta(hours=2)  # and twice as long after each refusal that follows, up to this


@dataclass
class Hold:
    """One model held back on one node (`NodeHolds`): the node's words, how many refusals in a row, till when, and
    when the last refusal was, which a report that ends the hold is later than (TD-2769)."""

    words: str
    refusals: int
    until: datetime
    refused_at: datetime


class NodeHolds:
    """The home's memory of a node's *no login offers <model>* (§4.9d *A team on a node*, *Where a seat's session
    launches*, TD-2582): per owner (a team, or a built-in set's seat), node and model, held back with a back-off —
    `HOLD_FIRST`, doubled after each refusal that follows, up to `HOLD_MOST` — and ended by a launch the node takes,
    a changed list, or a later report of the node's in which a login of the list offers the model (TD-2769).
    Kept in memory alone, so a restart of the home starts with none. The stage pass and the tick's fill both read it,
    from their own threads, so every read and write takes the lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: dict[tuple[str, str, str], Hold] = {}

    def held(self, owner: str, host: str, model: str, now: datetime | None = None) -> str | None:
        """The node's words while the hold stands, else None (none, or its back-off lapsed: ask the node again)."""
        with self._lock:
            got = self._held.get((owner, host, model))
            return got.words if got is not None and (now or datetime.now(UTC)) < got.until else None

    def refuse(self, owner: str, host: str, model: str, words: str, now: datetime | None = None) -> Hold:
        """Hold `model` back for `owner` on `host` after the node's refusal, for twice as long as the last."""
        when = now or datetime.now(UTC)
        with self._lock:
            n = (got.refusals if (got := self._held.get((owner, host, model))) is not None else 0) + 1
            span = min(HOLD_FIRST * (2 ** min(n - 1, 16)), HOLD_MOST)
            hold = self._held[(owner, host, model)] = Hold(words, n, when + span, when)
            return hold

    def on(self, host: str) -> list[tuple[str, str, datetime]]:
        """Each hold on `host`: its owner, its model and when its last refusal was."""
        with self._lock:
            return [(o, m, h.refused_at) for (o, at, m), h in self._held.items() if at == host]

    def drop(self, owner: str) -> int:
        """End every hold of `owner` on every node and model: its list changed, so the node is asked afresh."""
        with self._lock:
            gone = [k for k in self._held if k[0] == owner]
            for k in gone:
                del self._held[k]
            return len(gone)

    def clear(self, owner: str, host: str, model: str) -> bool:
        """End the hold: the node took a launch on `model`. Whether one stood."""
        with self._lock:
            return self._held.pop((owner, host, model), None) is not None


NODE_HOLDS = NodeHolds()  # the home's one memory of them, the stage pass's and the tick's


def team_owner(team: str) -> str:
    """A team's key in `NODE_HOLDS`."""
    return f"team:{team}"


def seat_owner(set_name: str, seat: str) -> str:
    """A built-in set's seat's key in `NODE_HOLDS`."""
    return f"set:{set_name}/{seat}"


def drop_changed_holds(before: Mapping[str, Any], doc: Mapping[str, Any]) -> list[str]:
    """End the holds of each team, and each built-in set's seats, whose login list a settings write changed (or
    removed), so the node is asked afresh with the new list (TD-2582). The owners whose holds went."""
    gone: list[str] = []

    def lists(d: Mapping[str, Any], key: str) -> dict[str, Any]:
        got = d.get(key)
        return {str(n): (e or {}).get("logins") for n, e in got.items()} if isinstance(got, Mapping) else {}

    old, new = lists(before, "teams"), lists(doc, "teams")
    for name in old.keys() | new.keys():
        if old.get(name) != new.get(name) and NODE_HOLDS.drop(team_owner(name)):
            gone.append(team_owner(name))
    old, new = lists(before, "builtins"), lists(doc, "builtins")
    for name in old.keys() | new.keys():
        if old.get(name) != new.get(name):
            for seat in builtins_seat_keys():
                if NODE_HOLDS.drop(seat_owner(name, seat)):
                    gone.append(seat_owner(name, seat))
    return gone


def drop_cured_holds(doc: Mapping[str, Any], host: str, read: Mapping[str, Any], passed_at: Any) -> list[str]:
    """End each hold on node `host` that its report cures (§4.9d *A team on a node*, TD-2769): `read`, stamped
    `passed_at`, came strictly after the hold's last refusal and a login of the owner's list offers the model in it.
    The owners whose holds went."""
    at = instant(passed_at)
    held = NODE_HOLDS.on(host)
    if at is None or not held:
        return []
    rows = login_rows(read, {})
    lists: dict[str, Any] = {}
    teams, sets = doc.get("teams"), doc.get("builtins")
    for name, e in teams.items() if isinstance(teams, Mapping) else ():
        lists[team_owner(str(name))] = e.get("logins") if isinstance(e, Mapping) else None
    for name, e in sets.items() if isinstance(sets, Mapping) else ():
        for seat in builtins_seat_keys():
            lists[seat_owner(str(name), seat)] = e.get("logins") if isinstance(e, Mapping) else None
    gone = []
    for owner, model, refused_at in held:
        order = lists.get(owner)
        if at <= refused_at or not isinstance(order, list):
            continue
        if any(offers(rows.get(str(lk)) or {}, model) for lk in order) and NODE_HOLDS.clear(owner, host, model):
            gone.append(owner)
    return gone


@dataclass
class HostLogins:
    """A host's logins as the home reads them (§4.9d *A team on a node*, TD-2769): `rows` (`login_rows`) and the
    `tools` read they come from, the home's own or a node's last report, which carries `passed_at` and whether the
    node's link is `up`. `read` is None where the home holds no report of the node, `why` then saying so."""

    host: str
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    read: Mapping[str, Any] | None = None
    why: str = ""
    passed_at: str | None = None
    up: bool = True

    def __post_init__(self) -> None:
        if self.read is None and not self.why:
            self.why = f"{self.host} has not reported its logins"

    @property
    def held(self) -> bool:
        return self.read is not None

    def absent(self, lk: str) -> str | None:
        """Why a login of a list is in no row of this report, or None where it is in one: its tool is a supported one
        the host has not installed (a read draws no login of a tool it does not find), else it is not there."""
        if lk in self.rows:
            return None
        tool = logins.split(lk)[0]
        return f"{tool} is not installed on {self.host}" if self.not_installed(tool) else f"not on {self.host}"

    def not_installed(self, tool: str) -> bool:
        """Whether `tool` is a supported one this host's read did not find."""
        return any(
            c.get("adapter") == tool and c.get("supported") and not c.get("installed")
            for c in (self.read or {}).get("not_ready") or ()
            if isinstance(c, Mapping)
        )

    def pick(self, order: Iterable[str], model: str, *, unasked: bool = False) -> dict[str, Any]:
        """`pick` on this host's rows, as a node's own pick answers it: where no login offers `model` and a usable one
        has not had its account's models read, it waits, never *none* (§4.9d)."""
        order = list(order)
        if not self.held:
            return {"login": None, "state": "not_read", "why": f"not checked: {self.why}"}
        got = pick(order, model, self.rows, unasked=unasked)
        if got["state"] == "none" and (unread := models_unread(order, self.rows)):
            why = "; ".join(f"{lk}: its models are not read" for lk in unread)
            return {"login": None, "state": "waits", "why": why}
        return got

    def cures(self, at: Any, order: Iterable[str], model: str) -> bool:
        """Whether this report leaves a mark written `at` unread: it came strictly later, and a login of the list
        offers the mark's model in it."""
        passed, marked = instant(self.passed_at), instant(at)
        if not self.held or passed is None or marked is None or passed <= marked:
            return False
        return any(offers(self.rows.get(lk) or {}, model) for lk in order)


def builtins_seat_keys() -> tuple[str, ...]:
    """The built-in seats' keys, read late: `builtinstore` imports this module."""
    from sessionorc import builtinstore

    return tuple(builtinstore.SEAT_KEYS)


def pick(
    order: Iterable[str], model: str, rows: Mapping[str, Mapping[str, Any]], *, unasked: bool = False
) -> dict[str, Any]:
    """The first usable login of `order` that offers `model` (§4.9d *The logins, in order*): `{login, state, why}`,
    `state` `usable`, `waits` (only unusable logins offer it) or `none` (no login offers it). A login on an account an
    earlier unusable login of the list shares is unusable too, whichever models that earlier login offers. With
    `unasked` (the director and a prompts seat, §4.9d *How each one runs*), a login whose row `asks` is passed over as
    one that leaves its prompts on, and where every login offering the model does, the pick waits."""
    waiting: list[str] = []
    for lk, why in reasons(order, rows).items():
        row = rows.get(lk) or {}
        if why is None and unasked and row.get("asks"):
            why = "leaves its prompts on"
        if why is None:
            if offers(row, model):
                return {"login": lk, "state": "usable", "why": None}
            continue
        if offers(row, model):
            waiting.append(f"{lk}: {why}")
    if waiting:
        return {"login": None, "state": "waits", "why": "; ".join(waiting)}
    return {"login": None, "state": "none", "why": f"no login in its list offers {model}"}


def next_login(
    order: Iterable[str], current: str, model: str, rows: Mapping[str, Mapping[str, Any]], *, unasked: bool = False
) -> str | None:
    """Where a running session on `current` moves (§4.9e *A session moves down the list*, TD-2069): None while
    `current` is still usable, or where it is not in `order`; else the first login after it in `order` that is usable
    and offers `model`, by `reasons`, so one on an account an unusable login above it shares is passed over. None where
    none is, and the session waits where it is. Never a login above `current`: a session does not move back up. With
    `unasked` (the director and a prompts seat), a login whose row `asks` is passed over, as `pick` passes it over."""
    listed = list(order)
    if current not in listed:
        return None
    # an OK withdrawn neither moves nor stops a session already running (§4.3): the current login is read without it
    why = reasons(listed, {**rows, current: {**rows.get(current, {}), "needs_ok": []}})
    if why.get(current) is None:
        return None
    for lk in listed[listed.index(current) + 1 :]:
        row = rows.get(lk) or {}
        if why.get(lk) is None and offers(row, model) and not (unasked and row.get("asks")):
            return lk
    return None


def cannot_run(
    team: str,
    flow: str,
    models: Iterable[str],
    order: Iterable[str],
    rows: Mapping[str, Mapping[str, Any]],
    *,
    host: str = "",
) -> str | None:
    """Why a team cannot run its flow, in the page's words (§4.9d *A team that cannot run says why*), or None. A model
    offered only by logins unusable right now is a wait, not this. `host` names the node the rows are a report of
    (§4.9d *A team on a node*): there a usable login whose account's models were not read is a wait too."""
    listed = list(order)
    if not listed:
        return f"{team} cannot run {flow}: its login list is empty"
    model = unoffered(models, listed, rows, host=host)
    if model is None:
        return None
    return f"{team} cannot run {flow}: no login in its list offers {model}{f' on {host}' if host else ''}"


def unoffered(
    models: Iterable[str], order: Iterable[str], rows: Mapping[str, Mapping[str, Any]], *, host: str = ""
) -> str | None:
    """The first of `models` no login of `order` offers, which `cannot_run` names; `host` as there."""
    listed = list(order)
    if host and models_unread(listed, rows):
        return None
    return next((m for m in models if not any(offers(rows.get(lk) or {}, m) for lk in listed)), None)
