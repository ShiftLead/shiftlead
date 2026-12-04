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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sessionorc import adapters, logins
from sessionorc import settings as settings_mod
from sessionorc.store import HostStore

STORE_KEYS = ("label", "repo", "host", "logins", "at_once", "most")
SET_KEYS = ("label", "logins", "at_once", "most")  # what `team_set` writes; `repo` and `host` never change
LABEL_MAX = 60
BEFORE = "after the switch-over"
STALE = "changed since this page read it — reload"
GONE = "this went at the switch-over: use the team page"  # a first-shape verb or control, §4.9e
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
    marker in `settings.yml`, and where that file does not read, the home's last reading in `host.json`."""
    doc = settings_mod.read()
    return cut_over(doc) is not None if doc is not None else HostStore().load().get("first_shape_off") is True


def _entry(doc: Mapping[str, Any], team: str) -> Mapping[str, Any]:
    teams = doc.get("teams")
    entry = teams.get(team) if isinstance(teams, Mapping) else None
    return entry if isinstance(entry, Mapping) else {}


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


def apply(doc: dict[str, Any], team: str, change: Mapping[str, Any], sent: str | None) -> str:
    """One `team_set` on the document, in place; its words for the commit line. Refused before the cut-over, for a team
    that is not switched, over a newer version, and unless `change` holds exactly one of `SET_KEYS`."""
    if not cut_over(doc):
        raise TeamError(BEFORE)
    if not switched(doc, team):
        raise TeamError(f"no switched team {team!r}")
    if sent is None or sent != version(doc, team):
        raise TeamError(STALE)
    if len(change) != 1 or next(iter(change)) not in SET_KEYS:
        raise TeamError(f"team_set takes one of {', '.join(SET_KEYS)}")
    key, value = next(iter(change.items()))
    entry = doc["teams"][team]
    if key == "label":
        new: Any = _label(value)
    elif key == "logins":
        new = _logins(value)
    elif key == "at_once":
        new = _at_once(entry.get("at_once"), value) or None
    else:
        new = None if value is None else _number(value, "most")
    if new is None:
        entry.pop(key, None)
    else:
        entry[key] = new
    return f"{team} {key} {'cleared' if new is None else 'set'}"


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


STARTED_BY = ("person", "schedule")  # who sets the started mark (§4.9d *Started is a mark the home keeps*)
STOPPED_BY = ("person", "until")  # who clears it: Wind down, or the stop time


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
    try:
        inst = datetime.fromisoformat(str(until))
        since = datetime.fromisoformat(str(mark.get("since")))
    except (TypeError, ValueError):
        return False
    inst, since = (t if t.tzinfo else t.replace(tzinfo=UTC) for t in (inst, since))
    return since < inst <= now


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
    `state`, `account`, `pin`, `asks` (its `unattended_args` leave its prompts on), its account's model `models`,
    `models_unread` where the account's model table was not read (no families, marked unconfirmed), and `at_reserve`
    with the team's `extra` added."""
    when = now or datetime.now(UTC)
    out: dict[str, dict[str, Any]] = {}
    for card in read.get("tools") or ():
        by_key = {str(a.get("key")): a for a in card.get("accounts") or ()}
        for lg in card.get("logins") or ():
            account = lg.get("account")
            held = by_key.get(str(account)) or {}
            out[logins.key(str(card.get("adapter")), str(lg.get("name")))] = {
                "label": lg.get("label"),
                "state": lg.get("state"),
                "account": account,
                "pin": lg.get("pin"),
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
    """One model held back on one node (`NodeHolds`): the node's words, how many refusals in a row, and till when."""

    words: str
    refusals: int
    until: datetime


class NodeHolds:
    """The home's memory of a node's *no login offers <model>* (§4.9d *A team on a node*, *Where a seat's session
    launches*, TD-2582): per owner (a team, or a built-in set's seat), node and model, held back with a back-off —
    `HOLD_FIRST`, doubled after each refusal that follows, up to `HOLD_MOST` — and ended by a launch the node takes.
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
            hold = self._held[(owner, host, model)] = Hold(words, n, when + span)
            return hold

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
    why = reasons(listed, rows)
    if why.get(current) is None:
        return None
    for lk in listed[listed.index(current) + 1 :]:
        row = rows.get(lk) or {}
        if why.get(lk) is None and offers(row, model) and not (unasked and row.get("asks")):
            return lk
    return None


def cannot_run(
    team: str, flow: str, models: Iterable[str], order: Iterable[str], rows: Mapping[str, Mapping[str, Any]]
) -> str | None:
    """Why a team cannot run its flow, in the page's words (§4.9d *A team that cannot run says why*), or None. A model
    offered only by logins unusable right now is a wait, not this."""
    listed = list(order)
    if not listed:
        return f"{team} cannot run {flow}: its login list is empty"
    for model in models:
        if not any(offers(rows.get(lk) or {}, model) for lk in listed):
            return f"{team} cannot run {flow}: no login in its list offers {model}"
    return None
