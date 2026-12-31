"""The host agent's settings a person moves (design §5 `settings.yml`, §6 *Usage gate*, TD-100).

`settings.yml` sits beside `hosts.yml` in the shiftlead home of each session host. The host agent
reads it on every tick, so a change takes effect on the next tick with no restart, a hand edit's too. Its
writers, and the keys each writes, are §5's list (*The settings a person moves*), `set_settings` (a person's own)
writing most of them. Its first
key is the usage gate's reserves, per account — `<adapter>:<account>`, the usage key (§6 *A reserve is the
account's*, TD-1581) — per window label as the adapter names them (§4.3):

    usage_gate:
      claude-code:paul: {"5h": 30, wk: {per_day: 10}}

Among its keys (§5 *The settings a person moves*, TD-146, TD-233, TD-319, TD-641, TD-647, TD-830, TD-2469):
`usage_gate`, `usage` (`max_age`), `teams`, `repos`, `person`, `notify`, `spend` (`weights`), `permissions`
(hand-edited: the host reads it at the hook, and `set_settings` writes none of it) and `reach` (the UI's route
port reads it from the file; `set_settings` writes none of it). Each has a reader here that drops whatever is not
valid — a hand edit can put anything in the file, and a malformed entry must act on nothing — and a
`parse_*` that raises, which is what `set_settings` validates a write with. `person:` is the person's
own and reaches no policy: the gate and the tick read the file by key and never that one.

A **reserve** is what a person keeps back for their own interactive work, and the gate's **line**
is computed from it, never typed: a flat percent `30` makes the line `100 − 30`; a percent per day
`{per_day: 10}` makes it `100 − 10 × days_left`, where `days_left` is the whole days until the
window's `resets`, today counted whole (`ceil`, never below 1), clamped to 0–100. A per-day reserve
on a window that carries no `resets` makes no line, as no reserve does. Tool-agnostic: the labels
are whatever the adapter reports, and nothing here knows one by name.
"""

from __future__ import annotations

import math
import os
import re
import threading
import weakref
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from sessionorc import paths, yamltext
from sessionorc.instants import instant, must
from sessionorc.store import _atomic_write

DAY = timedelta(days=1)


def settings_file() -> Path:
    return paths.home() / "settings.yml"


def load(path: Path | None = None) -> dict[str, Any]:
    """The whole file, `{}` when it is missing or unreadable: a broken file gates nothing, which is
    the side a person would pick — a gate that pauses on a typo stops a team for no reason. Each key is read as
    written, so a hand-typed `on:` is the key `on`, never YAML 1.1's boolean (§5, TD-2739)."""
    try:
        doc = yamltext.load_file(path or settings_file(), keys_as_written=True)
    except (OSError, yaml.YAMLError):
        return {}
    return doc if isinstance(doc, dict) else {}


def read(path: Path | None = None) -> dict[str, Any] | None:
    """The whole file as it was read, or None when it is **absent or broken** — missing, unreadable,
    not YAML, not a mapping — where `load` answers `{}` for all of them. An empty file is `{}`.
    What the home sends its nodes (§4.4a *Settings, replicated*, TD-147): a broken file is not
    settings, and a node keeps the replica it has rather than take nothing over it."""
    try:
        doc = yamltext.load_file(path or settings_file(), keys_as_written=True)
    except (OSError, yaml.YAMLError):
        return None
    if doc is None:
        return {}
    return doc if isinstance(doc, dict) else None


# what is told after each save in this process (design §4.4 *A push builds the records that changed*, TD-2588): the
# host agent's whole-push flag, held weakly so a host agent that has gone is never kept alive by it
_save_hooks: list[weakref.WeakMethod[Callable[[], None]]] = []
_save_hooks_lock = threading.Lock()


def add_save_hook(hook: Callable[[], None]) -> None:
    """`hook`, a bound method, is called after every `save` in this process, from whatever thread saved."""
    with _save_hooks_lock:
        _save_hooks.append(weakref.WeakMethod(hook))


def save(doc: dict[str, Any], path: Path | None = None) -> None:
    p = path or settings_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, yaml.safe_dump(doc, sort_keys=True, default_flow_style=False))
    with _save_hooks_lock:
        _save_hooks[:] = [ref for ref in _save_hooks if ref() is not None]
        hooks = [ref() for ref in _save_hooks]
    for hook in hooks:
        if hook is not None:
            hook()


def ui_yml() -> Path:
    """The retired `ui.yml` (§5: its one key, `open_in:`, lives under `person:` now). One still on disk
    is named as *migrate* and never read."""
    return paths.home() / "ui.yml"


def account_key(key: Any) -> bool:
    """Whether a `usage_gate:` key is an account's, `<adapter>:<account>` (§6 *A reserve is the account's*,
    TD-1581): one holding a `:`, whether or not a profile here names it. A key holding none is a profile's,
    which no reader reads; the home's migration moves it to its account."""
    return ":" in str(key)


def reserves(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """`usage_gate` as `{account: {label: reserve}}`, the account keys alone (`account_key`), every entry
    that is not a valid reserve dropped (a hand edit can put anything there, and a malformed one must
    gate nothing)."""
    gate = doc.get("usage_gate")
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(gate, dict):
        return out
    for prof, by_label in gate.items():
        if not isinstance(by_label, dict) or not account_key(prof):
            continue
        good = {}
        for label, r in by_label.items():
            try:
                good[str(label)] = parse_reserve(r)
            except ValueError:
                continue
        if good:
            out[str(prof)] = good
    return out


def amounts(doc: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    """A metered account's reserves under `usage_gate` (§6 *Usage gate*, TD-151, TD-1581): `{account:
    {label: {value, unit}}}` from every entry written as an amount — `"$5"`, `"2M tok"` — and nothing else,
    the account keys alone (`account_key`); `reserves` reads the percents and drops these, so each reader
    sees only its own billing's kind."""
    gate = doc.get("usage_gate")
    out: dict[str, dict[str, dict[str, Any]]] = {}
    if not isinstance(gate, dict):
        return out
    for prof, by_label in gate.items():
        if not isinstance(by_label, dict) or not account_key(prof):
            continue
        good = {}
        for label, r in by_label.items():
            try:
                good[str(label)] = parse_amount(r)
            except ValueError:
                continue
        if good:
            out[str(prof)] = good
    return out


def parse_amount(value: Any) -> dict[str, Any]:
    """An amount per window (§6 *Usage gate*): `$n` in the account's currency, or `n tok` / `nM tok`
    in tokens. `{value, unit}` with `unit` `$` or `tok`; anything else raises."""
    text = str(value).strip() if isinstance(value, str) else ""
    try:
        if text.startswith("$"):
            n = float(text[1:].replace(",", ""))
            unit = "$"
        elif text.endswith("tok"):
            num = text[:-3].strip()
            scale = 1_000_000 if num[-1:] in ("M", "m") else 1
            n = float(num[:-1] if scale > 1 else num) * scale
            unit = "tok"
        else:
            raise ValueError
    except (ValueError, IndexError):
        raise ValueError(f"an amount is $n or n tok (nM tok), not {value!r}") from None
    if not math.isfinite(n) or n <= 0:
        raise ValueError(f"an amount is more than nothing, not {value!r}")
    return {"value": n, "unit": unit}


def parse_reserve(value: Any) -> int | dict[str, int]:
    """A reserve as stored: an int 0–100 (flat) or `{per_day: int 0–100}`. Anything else raises."""
    if isinstance(value, dict):
        if set(value) != {"per_day"}:
            raise ValueError(f"a per-day reserve is {{per_day: N}}, not {value!r}")
        return {"per_day": _pct(value["per_day"])}
    return _pct(value)


def _pct(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError(f"a reserve is a whole percent from 0 to 100, not {value!r}")
    return value


def days_left(resets: datetime, now: datetime) -> int:
    return max(1, math.ceil((resets - now) / DAY))


def line(reserve: int | dict[str, int], resets: Any, now: datetime) -> int | None:
    """The window's line under this reserve, or None when it makes none (a per-day reserve on a
    window with no `resets`)."""
    if isinstance(reserve, dict):
        when = instant(resets)
        if when is None:
            return None
        return max(0, min(100, 100 - reserve["per_day"] * days_left(when, now)))
    return max(0, min(100, 100 - reserve))


def moves(reserve: int | dict[str, int], resets: Any, now: datetime) -> datetime | None:
    """When this window's line next changes: the next day boundary counted back from `resets` for
    a per-day reserve, or the reset itself — whichever is sooner, as design §6's `next` is."""
    when = instant(resets)
    if when is None or when <= now:
        return None  # a reset already past: a reading kept through failed polls (TD-087) — not known
    if isinstance(reserve, dict):
        step = when - (days_left(when, now) - 1) * DAY
        return step if step > now else when
    return when


def lines(
    by_label: dict[str, Any], windows: list[dict[str, Any]] | None, now: datetime, extra: int = 0
) -> list[dict[str, Any]]:
    """Every reported window that has a reserve, with its line: `{label, pct, line, resets, next,
    reserve}` (`line` None where the reserve makes none). Windows without a reserve are left out.
    `extra` is a team's reserve priority (§6 *Usage gate*, TD-146), added to the reserve on every
    window that has one — it lowers a line, never makes one — and carried on the row when it is set.
    A window whose `resets` has passed carries `unknown: "reset"` (§6 *Usage gate*: *a window that is
    unknown pauses nothing*): its number is the last window's, not this one's, so `crossed` skips it
    while the row still shows what was last read. A window the one reader marked (`usage.project`)
    carries its mark: `unknown: "rate"`, or `projected`, whose `pct` is then the projection."""
    out = []
    for w in windows or []:
        label = str(w.get("label"))
        if label not in by_label:
            continue
        r = by_label[label]
        nxt = moves(r, w.get("resets"), now)
        ended = (t := instant(w.get("resets"))) is not None and t <= now
        unknown = "reset" if ended else w.get("unknown")  # `rate`: past max_age with none to project by
        out.append(
            {
                "label": label,
                "pct": w.get("pct"),
                "line": _lowered(line(r, w.get("resets"), now), extra),
                "resets": w.get("resets"),
                "next": nxt.isoformat().replace("+00:00", "Z") if nxt else None,
                "reserve": r,
                **({"extra": extra} if extra else {}),
                **({"unknown": unknown} if unknown else {}),
                **({"age": w["age"]} if unknown == "rate" and "age" in w else {}),
                **({"projected": w["projected"]} if w.get("projected") and not ended else {}),
            }
        )
    return out


def _lowered(line_: int | None, extra: int) -> int | None:
    return None if line_ is None else max(0, line_ - max(0, extra))


def crossed(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The first window at or over its line, or None when every window is under its line. A window
    past its reset (`unknown`) is never over: the gate has no number for it (§6 *Usage gate*)."""
    for row in rows:
        if row.get("unknown"):
            continue
        if row["line"] is not None and isinstance(row["pct"], int | float) and row["pct"] >= row["line"]:
            return row
    return None


# -- usage: max_age (§5 `usage.max_age`, §6 *A reading the gate can no longer trust*, TD-233) -------

USAGE_KEYS = ("max_age",)
MAX_AGE_DEFAULT = "1h"
MAX_AGE_BOUNDS = (5 * 60, 7 * 86400)  # five minutes to a week: shorter projects a reading still fresh
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_max_age(value: Any) -> str:
    """`off`, or an age as `90m`, `1h`, `2d` or whole seconds — kept as written, normalised to one
    unit. Raises on anything else, as every `parse_*` does."""
    if isinstance(value, str) and value.strip().lower() == "off":
        return "off"
    if isinstance(value, bool):
        raise ValueError(f"max_age is an age like 1h or 90m, or off — not {value!r}")
    m = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", str(value)) if isinstance(value, int | str) else None
    if m is None:
        raise ValueError(f"max_age is an age like 1h or 90m, or off — not {value!r}")
    secs = int(m.group(1)) * _UNITS[m.group(2) or "s"]
    lo, hi = MAX_AGE_BOUNDS
    if not lo <= secs <= hi:
        raise ValueError(f"max_age is from 5m to 7d, not {value!r}")
    return f"{m.group(1)}{m.group(2) or 's'}"


def _off(value: Any) -> Any:
    """A hand-written `max_age: off` as YAML reads it, `False`, is the word `off` (the RPC keeps
    refusing a boolean: only the file's own spelling is read this way)."""
    return "off" if value is False else value


def max_age(doc: dict[str, Any]) -> float | None:
    """The age in seconds past which the gate projects a reading, None under `off`. An unset or
    malformed value is the default hour: a hand edit's typo must not switch the projection off."""
    raw = doc.get("usage")
    raw = _off(raw.get("max_age")) if isinstance(raw, dict) else None
    try:
        kept = parse_max_age(MAX_AGE_DEFAULT if raw is None else raw)
    except ValueError:
        kept = MAX_AGE_DEFAULT
    if kept == "off":
        return None
    return float(int(kept[:-1]) * _UNITS[kept[-1]])


def usage(doc: dict[str, Any]) -> dict[str, Any]:
    """The `usage:` key as kept: `{max_age}`, the default when unset or malformed."""
    raw = doc.get("usage")
    try:
        return {"max_age": parse_max_age(_off(raw["max_age"]))} if isinstance(raw, dict) and "max_age" in raw else {}
    except ValueError:
        return {}


# -- unattended_ok: what the person allows a tool to run unattended without (§4.3, §5, TD-3522) -------------


def unattended_ok(doc: dict[str, Any]) -> dict[str, dict[str, str]]:
    """`unattended_ok:` as `{tool: {lack: the day it was allowed}}`; a hand's date reads as its ISO word."""
    held = doc.get("unattended_ok")
    out: dict[str, dict[str, str]] = {}
    for tool, lacks in (held if isinstance(held, dict) else {}).items():
        if isinstance(lacks, dict) and lacks:
            out[str(tool)] = {str(k): str(v) for k, v in lacks.items()}
    return out


# -- unattended_keep: how long an unattended record that ended badly is kept (§5, §4.4 *An ended unattended record goes
# by how it ended*, TD-3025) ------------------------------------------------------------------------------------------
UNATTENDED_KEEP = (5, 1440)  # minutes, from five to a day
UNATTENDED_KEEP_DEFAULT = 30


def parse_unattended_keep(value: Any) -> int:
    """`unattended_keep:` as `set_settings` takes it: a whole number of minutes from 5 to 1440."""
    lo, hi = UNATTENDED_KEEP
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"unattended_keep is a whole number from {lo} to {hi} minutes, not {value!r}")
    return value


def unattended_keep(doc: dict[str, Any]) -> int:
    """The minutes an unattended record that ended badly is kept after its end (§5 `unattended_keep`): the file's
    value, else `UNATTENDED_KEEP_DEFAULT`, which a value the file cannot hold reads too."""
    try:
        return parse_unattended_keep(doc.get("unattended_keep", UNATTENDED_KEEP_DEFAULT))
    except ValueError:
        return UNATTENDED_KEEP_DEFAULT


# -- spend (§5 `spend.weights`, §4.4 *Spend per seat*, TD-830) ---------------------------------------

SPEND_KEYS = ("weights",)
WEIGHT_KINDS = ("input", "output", "cache_read", "cache_write")


def parse_spend(value: Any, drop: bool = False) -> dict[str, Any]:  # noqa: C901 — TD-3719
    """`spend: {weights: {as_of?, <model prefix>: {<kind>: $ per million}}}`, checked as a profile's
    `prices:` is: a known kind, a number at or above zero. Raises on anything else — or, with `drop`
    (the reader's side), leaves the key out."""
    if drop and not isinstance(value, dict):
        return {}
    spend = _fields(value, SPEND_KEYS, "spend", drop)
    if "weights" not in spend:
        return spend
    raw = spend["weights"]
    if not isinstance(raw, dict):
        if drop:
            return {}
        raise ValueError(f"spend.weights is a mapping of model prefixes to prices per kind, not {raw!r}")
    out: dict[str, Any] = {}
    for key, w in raw.items():
        try:
            if key == "as_of":
                out["as_of"] = str(w.isoformat() if hasattr(w, "isoformat") else must(str(w)).date())
                continue
            if not str(key).strip() or not isinstance(w, dict) or not w:
                raise ValueError(f"spend.weights.{key} is a mapping of {', '.join(WEIGHT_KINDS)} to $ per million")
            kinds: dict[str, float] = {}
            for kind, v in w.items():
                if kind not in WEIGHT_KINDS:
                    raise ValueError(f"spend.weights.{key}.{kind} is not a token kind ({', '.join(WEIGHT_KINDS)})")
                if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or v < 0:
                    raise ValueError(f"spend.weights.{key}.{kind} is $ per million tokens, not {v!r}")
                kinds[str(kind)] = float(v)
            out[str(key)] = kinds
        except ValueError:
            if not drop:
                raise
    return {"weights": out}


def weights(doc: dict[str, Any]) -> dict[str, Any]:
    """The weights the seat pass reads: the design's default (`seats.WEIGHTS`), each key the person
    set replacing that key whole, and their `as_of` when given."""
    from sessionorc.seats import WEIGHTS  # the default lives with the ledger that reads it

    mine = parse_spend(doc.get("spend"), drop=True).get("weights") or {}
    return {**WEIGHTS, **mine}


# -- scale (§5 `scale`, §4.9 *The bounds*, td-max TD-1545) -------------------------------------------

SCALE_KEYS = ("live", "suites", "migrated")
SESSION_GB = 0.5  # §4.9 *The bounds*: what one live session is taken to need


def parse_scale(value: Any, drop: bool = False) -> dict[str, Any]:  # noqa: C901 — TD-3719
    """`scale: {live: {<host>: <n ≥ 1>}, suites: {<host>: <n ≥ 1>}, migrated: <date>}` (§5): `live`, a host's cap
    on every live session there; `suites`, the most full test suites at a time on it (§6 *Suites at once*, TD-2591);
    `migrated`, the home's stamp of the one-time `max: off` write. Raises on anything else — or, with `drop` (the
    reader's side), leaves the key out."""
    if drop and not isinstance(value, dict):
        return {}
    got = _fields(value, SCALE_KEYS, "scale", drop)
    out: dict[str, Any] = {}
    for key, what in (("live", "live sessions"), ("suites", "test suites at once")):
        if key not in got:
            continue
        raw = got[key]
        if not isinstance(raw, dict):
            if not drop:
                raise ValueError(f"scale.{key} is a mapping of host names to numbers of {what}, not {raw!r}")
            continue
        per: dict[str, int] = {}
        for host, n in raw.items():
            if not str(host or "").strip() or isinstance(n, bool) or not isinstance(n, int) or n < 1:
                if drop:
                    continue
                raise ValueError(f"scale.{key}.{host} is a whole number of {what}, 1 or more, not {n!r}")
            per[str(host)] = n
        out[key] = per
    if "migrated" in got:
        try:
            m = got["migrated"]
            m = m if hasattr(m, "isoformat") else must(str(m))
            out["migrated"] = (m.date() if isinstance(m, datetime) else m).isoformat()  # a day, whatever was written
        except ValueError:
            if not drop:
                raise ValueError(f"scale.migrated is a date, not {got['migrated']!r}") from None
    return out


def migrate_scale(doc: dict[str, Any], known: Iterable[str], today: str) -> list[str] | None:
    """td-max's one-time write (§4.9 *On by default, with default ceilings*, TD-1545): with no `scale.migrated`
    stamp in `doc`, `max: off` for every team it knows — each key under `teams:` and each of `known`, the
    teams a record carries — and the stamp `today`, in place, in the one document the caller saves; the teams
    written, sorted. None where the stamp stands: a home that finds it writes nothing, so a team defined or
    first started later is on td-max."""
    raw = doc.get("scale")
    if isinstance(raw, dict) and raw.get("migrated"):
        return None
    teams = doc.get("teams") if isinstance(doc.get("teams"), dict) else {}
    names = sorted({str(n) for n in teams} | {str(n) for n in known if n})
    for name in names:
        t = teams.get(name)
        teams[name] = {**(t if isinstance(t, dict) else {}), "max": "off"}
    if teams:
        doc["teams"] = teams
    doc["scale"] = {**(raw if isinstance(raw, dict) else {}), "migrated": today}
    return names


def _who(prof: str) -> str:
    return prof or "the default profile"


def _word(value: Any) -> str:
    """A reserve or an entry as the migration's note says it: `5`, `10/day`, `$5`, `week 5, 5h 30`."""
    if isinstance(value, dict) and set(value) == {"per_day"}:
        return f"{value['per_day']}/day"
    if isinstance(value, dict):
        return ", ".join(f"{label} {_word(v)}" for label, v in sorted(value.items(), key=lambda kv: str(kv[0])))
    return str(value)


def _fit(value: Any, metered: bool) -> Any:
    """`value` as the account keeps it when its unit fits the account's billing — an amount's text for a
    metered account, a parsed percent for a subscription — else None."""
    try:
        if metered:
            parse_amount(value)
            return value.strip()
        return parse_reserve(value)
    except ValueError:
        return None


def _rank(value: Any, metered: bool) -> tuple[Any, ...]:
    """The order the migration keeps a reserve by (§6 *The migration*): the line lowest on the window's last
    day first — a flat `r` is `100 − r`, a per-day `d` is `100 − d` — a per-day one first on a tie; for a
    metered account the smallest amount, money before tokens, which no reading converts."""
    if metered:
        amount = parse_amount(value)
        return (amount["unit"] != "$", amount["value"])
    if isinstance(value, dict):
        return (100 - value["per_day"], 0)
    return (100 - value, 1)


def migrate_reserves(  # noqa: C901 — TD-3719
    doc: dict[str, Any], accounts: dict[str, str | None], billing: dict[str, set[str]]
) -> list[str] | None:
    """The per-profile `usage_gate:` moved to its accounts in place (§6 *A reserve is the account's*, *The
    migration*, TD-1581): each key holding no `:` to `accounts[key]`, its profile's account key, or removed
    where that is None (a profile no adapter here resolves). Per window label the account keeps one reserve
    from its profiles' and its own entry's whose unit fits its billing (`billing[account]`, the billings of
    its profiles; two of them is a disagreement, and then no value moves, its own entry staying), the one
    `_rank` puts first, ties to the account's own entry, then the first profile by name; one that does not
    fit is removed. What the person's note says, one sentence a move — each profile's value, each removed,
    and each profile whose line may rise, a flat reserve kept over its per-day one (whose line
    `100 − d × days_left` is below the flat `100 − r` once `d × days_left > r`: every such profile is named,
    since the core knows no window's length). A key `accounts` does not hold — written since the caller
    resolved — is left for the next call. None where no key it holds lacks a `:`: nothing to do."""
    gate = doc.get("usage_gate")
    if not isinstance(gate, dict):
        return None
    legacy = [k for k in gate if not account_key(k) and ("" if k is None else str(k)) in accounts]
    if not legacy:
        return None
    said: list[str] = []
    profiles: dict[str, dict[str, Any]] = {}
    by_acct: dict[str, list[str]] = {}
    for k in legacy:
        name = "" if k is None else str(k)
        if name not in accounts:
            continue  # written since the caller resolved: the next tick's
        value = gate.pop(k)
        acct = accounts[name]
        if not isinstance(value, dict) or not value:
            said.append(f"{_who(name)} had no reserve: its key is removed")
            continue
        if acct is None:
            said.append(f"{_who(name)} had {_word(value)}: no adapter here resolves it, so it is removed")
            continue
        profiles[name] = value
        by_acct.setdefault(acct, []).append(name)
    for acct, names in sorted(by_acct.items()):
        names.sort()
        own = gate.get(acct) if isinstance(gate.get(acct), dict) else None
        kinds = billing.get(acct) or {"subscription"}
        if len(kinds) > 1:
            had = "; ".join(f"{_who(p)} had {_word(profiles[p])}" for p in names)
            stays = f"; its own entry ({_word(own)}) stays as it is" if own else ""
            said.append(f"{acct}'s profiles disagree on billing, so no reserve moved to it: {had}{stays}")
            continue
        metered = kinds == {"metered"}
        kept = dict(own or {})
        labels = sorted({str(label) for p in names for label in profiles[p]} | {str(label) for label in kept})
        for label in labels:
            cands: list[tuple[str | None, Any]] = [(None, kept[label])] if label in kept else []  # None: its own
            cands += [(p, profiles[p][label]) for p in names if label in profiles[p]]
            fits, gone = [], []
            for src, value in cands:
                got = _fit(value, metered)
                (gone if got is None else fits).append((src, value if got is None else got))
            for src, value in gone:
                whose = f"{_who(src)}'s" if src is not None else f"{acct}'s own"
                said.append(f"{whose} {label} {_word(value)} does not fit its billing, so it is removed")
            if not fits:
                kept.pop(label, None)
                continue
            src, value = min(fits, key=lambda c: (*_rank(c[1], metered), c[0] is not None, c[0] or ""))
            if src is None and len(fits) == 1:
                continue  # the account's own, alone: nothing moved on this label
            kept[label] = value
            others = ", ".join(
                f"{_who(p) if p is not None else 'its own entry'} had {_word(v)}"
                for p, v in fits
                if (p, v) != (src, value)
            )
            said.append(
                f"{acct} takes {label} {_word(value)} (from {_who(src) if src is not None else 'its own entry'}"
                + (f"; {others}" if others else "")
                + ")"
            )
            if not metered and not isinstance(value, dict):
                rising = [_who(p) for p, v in fits if p is not None and isinstance(v, dict)]
                if rising:
                    said.append(
                        f"the {label} line of {', '.join(rising)} may rise: a flat {value} is kept over "
                        "a per-day reserve, whose line falls below it near the window's start"
                    )
        if kept:
            gate[acct] = kept
        else:
            gate.pop(acct, None)
    return said


def move_reserve(
    doc: dict[str, Any], src: str, dst: str, metered: bool | None, told: Callable[[str], str] = str
) -> list[str] | None:
    """The reserve of the account `src`, whose last login has joined `dst`, given to `dst` in place (§4.2b *A login
    changes account*, TD-1581's rule): per window label, where its unit fits `dst`'s billing (`metered`; None where
    `dst`'s logins disagree on it, so nothing fits), the one `_rank` puts first kept where both have one (as the
    migration keeps it: the larger percent, a per-day one on a tie; the smaller amount, money before tokens), `dst`'s
    own on a tie; one that does not fit is dropped. One sentence a label, the change's words, each account named as
    `told` tells it (its label, where the caller has one: §4.2b *Where it lives*). None where `src` holds no reserve:
    nothing to do."""
    gate = doc.get("usage_gate")
    if not isinstance(gate, dict) or not isinstance(gate.get(src), dict):
        return None
    theirs = gate.pop(src)
    a, b = told(src), told(dst)
    own = gate.get(dst) if isinstance(gate.get(dst), dict) else {}
    kept = dict(own)
    said: list[str] = []
    for label, value in sorted(theirs.items(), key=lambda kv: str(kv[0])):
        got = None if metered is None else _fit(value, metered)
        if got is None:
            why = "its logins disagree on billing" if metered is None else "it does not fit its billing"
            said.append(f"{a}'s {label} reserve {_word(value)} is dropped: {b} takes it nowhere, as {why}")
            continue
        mine = _fit(kept[label], bool(metered)) if label in kept else None
        if mine is not None and _rank(mine, bool(metered)) <= _rank(got, bool(metered)):
            said.append(f"{b} keeps its {label} reserve {_word(mine)} over {a}'s {_word(got)}")
            continue
        kept[label] = got
        had = f" over its own {_word(mine)}" if mine is not None else ""
        said.append(f"{b} takes {a}'s {label} reserve {_word(got)}{had}")
    if kept:
        gate[dst] = kept
    else:
        gate.pop(dst, None)
    return said


def scale(doc: dict[str, Any]) -> dict[str, Any]:
    """The `scale:` key as kept, each field that is not valid dropped."""
    return parse_scale(doc.get("scale"), drop=True)


def default_live_cap(memory_bytes: int | None, cores: int | None) -> int | None:
    """A host's cap on its live sessions when `scale.live` names none (§4.9 *The bounds*): half its memory at
    `SESSION_GB` a session, capped at twice its cores — 30 for 30 GB and 16 cores. None where neither is read."""
    caps = []
    if memory_bytes:
        caps.append(int(memory_bytes / 2 / (SESSION_GB * (1 << 30))))
    if cores:
        caps.append(2 * cores)
    return max(1, min(caps)) if caps else None


def machine_live_cap() -> int | None:
    """This machine's default cap (`default_live_cap`), read from its memory and cores; None where unreadable."""
    try:
        mem = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        mem = None
    return default_live_cap(mem, os.cpu_count())


def live_cap(doc: dict[str, Any], host: str, default: int | None = None) -> int | None:
    """The most live sessions of every kind `host` runs (§5 `scale.live`): the setting's, else `default` — the
    host's own machine cap, read by its host agent at its start."""
    return scale(doc).get("live", {}).get(host, default)


def suites_set(doc: dict[str, Any], host: str) -> int | None:
    """The most full test suites at a time `host` runs as `scale.suites` sets it (§6 *Suites at once*, TD-2591);
    None where it names none, and the host's own default holds."""
    return scale(doc).get("suites", {}).get(host)


# -- teams, repos, person (§5, TD-146)-------------------------------------------------------------

TEAM_KEYS = ("schedule", "until", "reserve", "balance", "on_work", "flow", "size", "max")
# a team's `schedule` (§6 *Schedule*, TD-133): the start, and the profile and window whose reset it is; a switched
# team's names a login of its list in the profile's place, and none means the first (§4.9d *When it runs*, TD-2091)
SCHEDULE_KEYS = frozenset({"start", "profile", "login", "window"})
ON_WORK = (
    "ask",
    "start",
    "off",
)  # §6 rule 8: what a team does when a lane of it gains work (wound down, or a finished member)
ON_WORK_DEFAULT = (
    "start"  # §6 rule 8, §5: what a team with no `on_work` key has (Paul, 2026-10-08, TD-457; `ask` until then)
)
BALANCE_KEYS = ("prs", "oldest", "review")
TERMINAL_KEYS = ("size", "face", "copy_on_select", "grid")
TERMINAL_SIZE = (8, 32)  # a readable monospace size in px, either way of the Focus pane's default 13
# §4.6 *Attach behaviour with another client present*, §5 `person.terminal.grid` (TD-1919): the columns and rows a
# pinned window may take, the setting's bounds and the bridge's `fit`'s, and the grid when nothing is set
TERMINAL_GRID = ((20, 500), (5, 200))
TERMINAL_GRID_DEFAULT = (120, 40)
INBOX_KEYS = ("board_show",)
BOARD_SHOW_DEFAULT = "next:10"  # §4.5 screen 6 *The board's horizon*: what the page reads when nothing is set
BOARD_SHOW_NEXT = (1, 50)  # `next:<n>`, the soonest n per repo
BOARD_SHOW_DAYS = (1, 365)  # `<n>d`, what falls due within n days
ATTACH_KEYS = ("max",)
ATTACH_MAX_DEFAULT = "256M"  # §4.4 *Attachment drop*: the most a Focus attachment may be when nothing is set
ATTACH_MAX = (1 << 20, 4 << 30)  # `1M` to `4G`: the bound is for the disk the sweep frees, not for the tool
COMPOSER = ("folded", "open")  # §4.5a *Focus composer* **the bar** (TD-491): the first is the default
FILE_LINK_KEYS = ("folder_first", "wait")
FILE_LINK_WAIT = (0, 4)  # §4.6: seconds between a file link's launches, under the browser's five-second activation
PERSON_KEYS = ("open_in", "file_link", "terminal", "inbox", "attach", "composer", "answer_undo")
ANSWER_UNDO = (0, 30)  # §4.5 screen 12 *After an answer*: seconds a pressed answer is held, 0 to send at once
ANSWER_UNDO_DEFAULT = 5


def _keyed(doc: dict[str, Any], key: str, parse: Any) -> dict[str, Any]:
    """`doc[key]` as `{name: parse(value)}`, every name whose value does not parse dropped."""
    raw = doc.get(key)
    out: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for name, value in raw.items():
        try:
            got = parse(value, drop=True)
        except ValueError:
            continue
        if got:
            out[str(name)] = got
    return out


def teams(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """`teams:` as `{team: {schedule?, until?, reserve?, balance?, on_work?, flow?, size?}}` — each field that is not
    valid dropped."""
    return _keyed(doc, "teams", parse_team)


def repos(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """`repos:` as `{repo: {promote: {auto: bool}, pull: bool, sync: {auto: bool}, sweep: bool}}` — the
    switches a person flips per repo."""
    return _keyed(doc, "repos", parse_repo)


def personal(doc: dict[str, Any]) -> str:
    """`personal: {repo: <path>}`, the Personal repo's checkout (§5, §4.9f *The Personal repo*), "" where none is
    set or what is written is no path."""
    got = doc.get("personal")
    path = got.get("repo") if isinstance(got, dict) else None
    return path.strip() if isinstance(path, str) else ""


def same_checkout(a: str | Path, b: str | Path) -> bool:
    """Whether two paths are one checkout, a symlink or a `~` on either side resolved."""
    return os.path.realpath(os.path.expanduser(a)) == os.path.realpath(os.path.expanduser(b))


def person(doc: dict[str, Any]) -> dict[str, Any]:
    """`person:` with every field that is not valid dropped. Its shape is checked here; what an
    `open_in` template may point at (the scheme) is the UI's check, which draws the refusal."""
    try:
        return parse_person(doc.get("person") or {}, drop=True)
    except ValueError:
        return {}


def _fields(value: Any, keys: tuple[str, ...], what: str, drop: bool = False) -> dict[str, Any]:
    """`value` as a mapping of `keys`. An unknown key is refused — or, with `drop` (the reader's side),
    left out, so one stray hand-edited key costs that key and not the entry."""
    if not isinstance(value, dict):
        raise ValueError(f"{what} is a mapping of {', '.join(keys)}, not {value!r}")
    if unknown := sorted(set(map(str, value)) - set(keys)):
        if drop:
            return {k: v for k, v in value.items() if k in keys}
        raise ValueError(f"{what}: unknown key {', '.join(unknown)} (known: {', '.join(keys)})")
    return value


def _each(value: dict[str, Any], checks: dict[str, Any], drop: bool) -> dict[str, Any]:
    """Each present field through its check; with `drop`, a field that fails is left out rather than
    raising — the reader's side of the one set of rules."""
    out: dict[str, Any] = {}
    for key, check in checks.items():
        if key not in value:
            continue
        try:
            out[key] = check(value[key])
        except ValueError:
            if not drop:
                raise
    return out


def utc_stamp(value: Any) -> str:
    """An ISO instant with its offset, normalised to UTC `…Z` — the clients parse `06:00` and `+8h`
    in the caller's clock and hand an instant over, as `ao until` does. A YAML timestamp a hand edit
    left unquoted arrives as a `datetime` and is taken the same way."""
    value = value.strip() if isinstance(value, str) else value
    must(value)
    t = instant(value, no_offset="unreadable")
    if t is None:
        raise ValueError(f"an instant needs its timezone: {value!r}")
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_team(value: Any, drop: bool = False, switched: bool | None = None) -> dict[str, Any]:  # noqa: C901 — TD-3719
    """One team's settings: `schedule` (§6 *Schedule*: `{start: reset, profile, window}`; for a switched team
    `{start: reset, login?, window}`, §4.9d *When it runs*: `switched`, or on the reader's side the entry's own `repo`
    key, says which), `until` (an
    instant, §6 *Team stop time*) and `reserve` (a flat percent added to the profile's reserve
    for the team's sessions, §6 *Usage gate*), `balance` (§6 *Balance*),
    `on_work` (§6 rule 8: `ask`, `start` or `off`) and `flow` (§4.9c: the name of the flow the team
    runs now — the client checks it against the team's `flows:`; this code, `sessionorc`, reads no definition) and
    `size` (§4.9 *A team's size*: `{<member line>: <n ≥ 0>}`, the whole map replaced; the client names the
    lines), and `max` (§4.9 *Scaling with the work*, td-max: a map validated as `size`'s, keyed by a member line's
    or a seat's name, or the string `off`, none for the team; `off` as one name's value is refused)."""

    by_login = bool(
        switched
        if switched is not None
        else drop and isinstance(value, dict) and isinstance(value.get("repo"), str) and value["repo"].strip()
    )

    def schedule(v: Any) -> dict[str, str]:
        # §6 *Schedule* (TD-133): `{start: reset, profile, window}` — the one start designed is at a window's
        # reset; which windows a profile's adapter reports is the client's to check, as `ao gate` does
        if not isinstance(v, dict) or not v:
            raise ValueError(f"schedule is a mapping (§6 *Schedule*), not {v!r}")
        if set(v) - SCHEDULE_KEYS:
            raise ValueError(
                f"schedule takes {', '.join(sorted(SCHEDULE_KEYS))}, not {', '.join(sorted(set(v) - SCHEDULE_KEYS))}"
            )
        if v.get("start") != "reset":
            raise ValueError(f"schedule.start is reset, the one start designed (§6 *Schedule*), not {v.get('start')!r}")
        if "login" in v and not by_login:
            raise ValueError("schedule.login is a switched team's; this team's schedule names a profile (§4.9d)")
        if "profile" in v and by_login and not drop:
            raise ValueError("schedule.profile: a switched team's schedule names a login of its list (§4.9d)")
        out = {"start": "reset"}
        for key in ("window",) if by_login and "profile" not in v else ("profile", "window"):
            word = v.get(key).strip() if isinstance(v.get(key), str) else ""
            if not word:
                raise ValueError(f"schedule.{key} is needed: the profile and the window whose reset starts the team")
            out[key] = word
        if by_login and v.get("login") not in (None, ""):  # empty: the page's rule on an empty list, none named
            word = v["login"].strip() if isinstance(v["login"], str) else ""
            if ":" not in word:
                raise ValueError(f"schedule.login is a login as <tool>:<name>, not {v['login']!r}")
            out["login"] = word
        return out

    def on_work(v: Any) -> str:
        if v not in ON_WORK:
            raise ValueError(f"on_work is ask, start or off (§6 rule 8), not {v!r}")
        return str(v)

    def flow(v: Any) -> str:
        word = v.strip() if isinstance(v, str) else ""
        if not word or any(c.isspace() for c in word):
            raise ValueError(f"flow is the name of a flow the team lists (§4.9c), not {v!r}")
        return word

    def size(v: Any) -> dict[str, int]:
        # §4.9 *A team's size*: member line name → sessions; which lines the team has is the client's to read
        if not isinstance(v, dict):
            raise ValueError(f"size is a mapping of member line names to numbers (§4.9 *A team's size*), not {v!r}")
        out: dict[str, int] = {}
        for line, n in v.items():
            if not isinstance(line, str) or not line.strip():
                if drop:  # the reader's side drops the one key, as a bad number below
                    continue
                raise ValueError("size: a member line's name is needed")
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                if drop:
                    continue
                raise ValueError(f"size.{line} is a whole number of sessions, 0 or more, not {n!r}")
            out[str(line)] = n
        return out

    def ceiling(v: Any) -> str | dict[str, int]:
        # §4.9 *Scaling with the work* (TD-1545): `off` for the whole team, or `size`'s map; `off` per name refused
        if v == "off" or (drop and v is False):  # a hand-written `max: off` as YAML reads it (`_off`)
            return "off"
        if isinstance(v, dict) and not drop and (off := [str(k) for k, n in v.items() if n == "off"]):
            raise ValueError(
                f"max.{off[0]}: off is the whole team's (ao team max <team> off), never one line's; "
                "0 is no scaling for a line (§4.9 *Scaling with the work*)"
            )
        if not isinstance(v, dict):
            raise ValueError(
                f"max is off or a mapping of line and seat names to numbers (§4.9 *Scaling with the work*), not {v!r}"
            )
        return {k: n for k, n in size(v).items()}

    value = _fields(value, TEAM_KEYS, "a team's settings", drop)
    checks = {
        "schedule": schedule,
        "until": utc_stamp,
        "reserve": _pct,
        "balance": lambda v: parse_balance(v, drop),
        "on_work": on_work,
        "flow": flow,
        "size": size,
        "max": ceiling,
    }
    return _each(value, checks, drop)


def parse_balance(value: Any, drop: bool = False) -> dict[str, Any]:
    """A team's balance lines (§6 *Balance*, TD-239): `{prs: <int ≥ 1>, oldest: <n>[mhd], review: <bool>}`,
    each optional and any one enough. An empty mapping is refused — it draws no line, and *off* is
    the key's absence — as is one whose every line failed on the reader's side."""
    if isinstance(value, dict) and not value:
        raise ValueError("balance draws at least one line: prs, oldest or review (off is no balance key)")

    def prs(n: Any) -> int:
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError(f"balance.prs is a whole number of open pull requests, 1 or more, not {n!r}")
        return n

    def oldest(d: Any) -> str:
        word = d.strip() if isinstance(d, str) else ""
        if not re.fullmatch(r"[1-9][0-9]*[mhd]", word):
            raise ValueError(f"balance.oldest is a duration such as 12h or 2d, not {d!r}")
        return word

    def review(b: Any) -> bool:
        if not isinstance(b, bool):
            raise ValueError(f"balance.review is true or false, not {b!r}")
        return b

    got = _each(_fields(value, BALANCE_KEYS, "balance", drop), {"prs": prs, "oldest": oldest, "review": review}, drop)
    if not got:
        raise ValueError("balance draws at least one line: prs, oldest or review")
    return got


REPO_KEYS = ("promote", "pull", "sync", "sweep", "director", "about")
ABOUT_MAX = 300  # what a repo is, in a line (§4.9f *The accounts*), the person's own or the repo's


def clip_about(text: str) -> str:
    """`text` as one line, at most `ABOUT_MAX` characters, an ellipsis where it was cut."""
    line = " ".join(text.split())
    return line if len(line) <= ABOUT_MAX else line[: ABOUT_MAX - 1].rstrip() + "…"


def parse_repo(value: Any, drop: bool = False) -> dict[str, Any]:  # noqa: C901 — TD-3719
    """One repo's settings: `promote: {auto: bool}` (§6 *Promote*; `run` and `check` stay in the
    repo's `.shiftlead.yml`), `pull: bool` (§6 *Pull*; absent is true) and `sync: {auto: bool}` (§6 *Sync*,
    TD-685; absent is on), `sweep: bool` (§4.9b *The sweep*, TD-1091; absent is on), `director: {level}` (§4.9b *A
    level the person sets*, TD-662; absent is the org's level) and `about:` (§4.9f *The accounts*, TD-3634: one line of
    at most 300 characters; with `drop`, a longer one is cut)."""

    def promote(v: Any) -> dict[str, bool]:
        _fields(v, ("auto",), "promote")
        if not isinstance(v.get("auto"), bool):
            raise ValueError(f"promote.auto is true or false, not {v.get('auto')!r}")
        return {"auto": v["auto"]}

    def pull(v: Any) -> bool:
        if not isinstance(v, bool):
            raise ValueError(f"pull is true or false, not {v!r}")
        return v

    def sync(v: Any) -> dict[str, bool]:
        _fields(v, ("auto",), "sync")
        if not isinstance(v.get("auto"), bool):
            raise ValueError(f"sync.auto is true or false, not {v.get('auto')!r}")
        return {"auto": v["auto"]}

    def sweep(v: Any) -> bool:
        if not isinstance(v, bool):
            raise ValueError(f"sweep is on or off, not {v!r}")
        return v

    def director(v: Any) -> dict[str, str]:
        _fields(v, ("level",), "director")
        return {"level": parse_level(v.get("level"))}

    def about(v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"about is a line of text, not {v!r}")
        line = " ".join(v.split())
        if len(line) <= ABOUT_MAX or drop:
            return clip_about(line)
        raise ValueError(f"about is at most {ABOUT_MAX} characters, and this is {len(line)}")

    value = _fields(value, REPO_KEYS, "a repo's settings", drop)
    checks = {"promote": promote, "pull": pull, "sync": sync, "sweep": sweep, "director": director, "about": about}
    return _each(value, checks, drop)


# -- director: the level the director seat answers at, and its groom pass (§5, §4.9b, TD-657, TD-662) ---------------
DIRECTOR_KEYS = ("level", "groom", "work", "watch", "delegate", "merge_paths", "review", "digest_at")
# §4.9b *Acting by delegation*: what `director.delegate` may list (`merge` TD-1936, `direct` TD-1938, `decide` TD-3131)
DELEGATIONS = ("merge", "direct", "decide")
MERGE_PATHS_DOCS = "docs"  # `director.merge_paths`' default: each repo's docs globs less what steers behaviour
REVIEWS = ("none", "digest", "each")  # §4.9b *How the person sees the acts*: the first is the default
DIGEST_AT = "08:00"  # `director.digest_at`, a local time, read only under `review: digest`
_CLOCK = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
LEVELS = ("conservative", "extrapolate", "liberal")  # §4.9b *A level the person sets*: the first is the default
LEVEL_MEANS = {
    "conservative": "answers only what a preference or a written decision plainly covers",
    "extrapolate": "also what one covers by a reasonable extension, naming the line it extends",
    "liberal": "answers unless nothing written relates, citing the nearest line",
}
GROOM_EVERY = "7d"
WATCH_EVERY = "1h"  # §4.9b *Woken by the home*: `director.watch`, read while `director.work` is on (TD-1934)


def parse_level(v: Any) -> str:
    if v not in LEVELS:
        raise ValueError(f"director.level is {', '.join(LEVELS)}, not {v!r}")
    return str(v)


def parse_director(value: Any, drop: bool = False) -> dict[str, Any]:  # noqa: C901 — TD-3719
    """`director:` (design §5, §4.9b *A level the person sets*, *Grown and groomed*, TD-662): `level`, one of
    `LEVELS`, and `groom`, a duration (`7d`, `36h`, `90m`) or `off`; `work`, `on` or `off` (YAML's booleans read as
    them), and `watch`, a duration (§4.9b *The director works for the person*, TD-1934); `delegate`, a list of
    `DELEGATIONS` (TD-1938), kept in `DELEGATIONS`' order; `merge_paths`, `docs` or a non-empty list of globs;
    `review`, one of `REVIEWS`; and `digest_at`, a local `HH:MM` (§4.9b *Acting by delegation*, *How the person sees
    the acts*, TD-1936)."""

    def work(v: Any) -> str:
        if v is True or v == "on":
            return "on"
        if v is False or v == "off":
            return "off"
        raise ValueError(f"director.work is on or off, not {v!r}")

    def watch(d: Any) -> str:
        if not isinstance(d, str) or not _SWEEP_EVERY.fullmatch(d.strip()):
            raise ValueError(f"director.watch is a duration like 1h, 90m or 2d, not {d!r}")
        return d.strip()

    def groom(d: Any) -> str:
        if d is False or d == "off":
            return "off"
        if not isinstance(d, str) or not _SWEEP_EVERY.fullmatch(d.strip()):
            raise ValueError(f"director.groom is a duration like 7d, 36h or 90m, or off, not {d!r}")
        return d.strip()

    def delegate(v: Any) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list) or any(x not in DELEGATIONS for x in v):
            raise ValueError(f"director.delegate is a list of {', '.join(DELEGATIONS)}, not {v!r}")
        return [x for x in DELEGATIONS if x in v]

    def merge_paths(v: Any) -> str | list[str]:
        if v == MERGE_PATHS_DOCS:
            return MERGE_PATHS_DOCS
        if not isinstance(v, list) or not v or any(not isinstance(g, str) or not g.strip() for g in v):
            raise ValueError(f"director.merge_paths is docs or a list of globs, not {v!r}")
        return list(dict.fromkeys(g.strip() for g in v))

    def review(v: Any) -> str:
        if v not in REVIEWS:
            raise ValueError(f"director.review is {', '.join(REVIEWS)}, not {v!r}")
        return str(v)

    def digest_at(v: Any) -> str:
        if not isinstance(v, str) or not _CLOCK.fullmatch(v.strip()):
            raise ValueError(f"director.digest_at is a local time like 08:00, not {v!r}")
        return v.strip()

    return _each(
        _fields(value, DIRECTOR_KEYS, "director", drop),
        {
            "level": parse_level,
            "groom": groom,
            "work": work,
            "watch": watch,
            "delegate": delegate,
            "merge_paths": merge_paths,
            "review": review,
            "digest_at": digest_at,
        },
        drop,
    )


def director(doc: dict[str, Any]) -> dict[str, Any]:
    """The director's settings as the Settings page and `ao prefs` read them: `{level, groom, work, watch, delegate,
    merge_paths, review, digest_at, repos: {<repo>: level}}` — the org's level (`conservative` when absent), `groom`
    (`7d` when absent), `work` (`off` when absent, TD-1934), `watch` (`1h` when absent), `delegate` (none when absent),
    `merge_paths` (`docs`), `review` (`none`), `digest_at` (`08:00`; TD-1936) and each repo's override, every field
    that is not valid read as absent."""
    try:
        got = parse_director(doc.get("director"), drop=True) if isinstance(doc.get("director"), dict) else {}
    except ValueError:
        got = {}
    over = {name: r["director"]["level"] for name, r in repos(doc).items() if "director" in r}
    return {
        "level": got.get("level") or LEVELS[0],
        "groom": got.get("groom") or GROOM_EVERY,
        "work": got.get("work") or "off",
        "watch": got.get("watch") or WATCH_EVERY,
        "delegate": list(got.get("delegate") or []),
        "merge_paths": got.get("merge_paths") or MERGE_PATHS_DOCS,
        "review": got.get("review") or REVIEWS[0],
        "digest_at": got.get("digest_at") or DIGEST_AT,
        "repos": over,
    }


def director_works(doc: dict[str, Any]) -> bool:
    """`director.work` is on (§4.9b *On by the person's choice*, TD-1934): the director seat holds the `work` grant
    and is due by `watch`; off, the default, it answers only."""
    return director(doc)["work"] == "on"


def merge_delegated(doc: dict[str, Any]) -> bool:
    """The director may merge for the person (§4.9b *Acting by delegation*, TD-1936): `work` on and `merge` in
    `director.delegate`."""
    d = director(doc)
    return d["work"] == "on" and "merge" in d["delegate"]


def director_directs(doc: dict[str, Any]) -> bool:
    """The director may mail the seats under `direct` (§4.9b *Acting by delegation*, TD-1938): `director.work` is on and
    `direct` is in `director.delegate`. Read at each send and each read of the mark, so taking either away ends it."""
    d = director(doc)
    return d["work"] == "on" and "direct" in d["delegate"]


def decide_delegated(doc: dict[str, Any]) -> bool:
    """The director may answer a board `decide` item for the person where the item's board grants it (§4.9b *Acting by
    delegation*, *`decide`*, TD-3131): `director.work` is on and `decide` is in `director.delegate`."""
    d = director(doc)
    return d["work"] == "on" and "decide" in d["delegate"]


def level(doc: dict[str, Any], repo: str | None) -> str:
    """The level in force for a question of `repo` (a registry name; None or empty for one with no repo): the repo's
    override where it has one, else the org's (§4.9b *A level the person sets*: a repo's override wins for its
    questions)."""
    d = director(doc)
    return str(d["repos"].get(repo or "") or d["level"])


SWEEP_KEYS = ("on", "every", "profile")
SWEEP_EVERY = "7d"  # under the cadence's `sweep-every` (10 days), at which `/attention` warns (§4.9b)
_SWEEP_EVERY = re.compile(r"[1-9][0-9]*[mhd]")


def parse_sweep(value: Any, drop: bool = False) -> dict[str, Any]:
    """`sweep:` (design §5, §4.9b *The sweep*, TD-1091): `on` (true or false), `every` (a duration,
    `7d`) and `profile` (a profile's name, absent leaving the role's precedence)."""

    def on(b: Any) -> bool:
        if not isinstance(b, bool):
            raise ValueError(f"sweep.on is true or false, not {b!r}")
        return b

    def every(d: Any) -> str:
        if not isinstance(d, str) or not _SWEEP_EVERY.fullmatch(d.strip()):
            raise ValueError(f"sweep.every is a duration like 7d, 36h or 90m, not {d!r}")
        return d.strip()

    def profile(n: Any) -> str:
        if not isinstance(n, str) or not n.strip():
            raise ValueError(f"sweep.profile is a profile's name, not {n!r}")
        return n.strip()

    checks = {"on": on, "every": every, "profile": profile}
    return _each(_fields(value, SWEEP_KEYS, "sweep", drop), checks, drop)


def sweep(doc: dict[str, Any]) -> dict[str, Any]:
    """The sweep switch as `sweep_switch` answers it: `{on, every, profile?, off: [<repo>…]}` — `on`
    false and `every` `7d` when absent, `off` the repos whose `repos.<repo>.sweep` is false (on when
    absent), every field that is not valid read as absent. Nothing else of the file, none of it secret."""
    try:
        got = parse_sweep(doc.get("sweep"), drop=True) if isinstance(doc.get("sweep"), dict) else {}
    except ValueError:
        got = {}
    off = sorted(name for name, r in repos(doc).items() if r.get("sweep") is False)
    profile = {"profile": got["profile"]} if "profile" in got else {}
    return {"on": got.get("on") is True, "every": got.get("every") or SWEEP_EVERY, **profile, "off": off}


def parse_open_in(v: Any) -> str | dict[str, str]:
    """`open_in:`'s shape (§5): `vscode`, `none`, or `{label, url, file}` with `file` optional (TD-536) —
    any other word is kept too, so the UI can name it (`cursor` is refused there with the reason, not
    silently dropped here)."""
    if isinstance(v, str) and v.strip():
        return v.strip()
    if (
        isinstance(v, dict)
        and {"label", "url"} <= set(v) <= {"label", "url", "file"}
        and all(isinstance(x, str) and x.strip() for x in v.values())
    ):
        return {k: v[k].strip() for k in ("label", "url", "file") if k in v}
    raise ValueError(f"open_in is vscode, none or {{label, url, file}}, not {v!r}")


def parse_file_link(v: Any, drop: bool = False) -> dict[str, Any]:
    """`person.file_link` (§5, §4.6; TD-536): `{folder_first: bool, wait: 0–4}`, what a file link sends."""

    def folder_first(b: Any) -> bool:
        if not isinstance(b, bool):
            raise ValueError(f"file_link.folder_first is true or false, not {b!r}")
        return b

    def wait(n: Any) -> int | float:
        lo, hi = FILE_LINK_WAIT
        if isinstance(n, bool) or not isinstance(n, (int, float)) or not lo <= n <= hi:
            raise ValueError(f"file_link.wait is a number of seconds from {lo} to {hi}, not {n!r}")
        return n

    return _each(_fields(v, FILE_LINK_KEYS, "file_link", drop), {"folder_first": folder_first, "wait": wait}, drop)


def parse_answer_undo(n: Any) -> int:
    """`person.answer_undo` (§5, TD-3496): a whole number of seconds within `ANSWER_UNDO`."""
    lo, hi = ANSWER_UNDO
    if isinstance(n, bool) or not isinstance(n, int) or not lo <= n <= hi:
        raise ValueError(f"answer_undo is a whole number of seconds from {lo} to {hi}, not {n!r}")
    return n


def parse_terminal_grid(g: Any) -> list[int]:
    """`person.terminal.grid` (§5, TD-1919): `[columns, rows]`, two whole numbers within `TERMINAL_GRID` —
    the grid a new session's window is pinned at (§4.6)."""
    (clo, chi), (rlo, rhi) = TERMINAL_GRID
    if (
        not isinstance(g, (list, tuple))
        or len(g) != 2
        or any(isinstance(n, bool) or not isinstance(n, int) for n in g)
        or not clo <= g[0] <= chi
        or not rlo <= g[1] <= rhi
    ):
        raise ValueError(
            f"terminal.grid is [columns, rows], columns from {clo} to {chi} and rows from {rlo} to {rhi}, not {g!r}"
        )
    return [g[0], g[1]]


def parse_person(value: Any, drop: bool = False) -> dict[str, Any]:
    """`person:` — `open_in`, `file_link: {folder_first, wait}` (TD-536), `terminal: {size, face,
    copy_on_select, grid}` (§5, goal 12, TD-164, TD-1919), `inbox: {board_show}` (TD-220), `attach: {max}` (TD-478) and
    `composer` (TD-500)."""

    def terminal(v: Any) -> dict[str, Any]:
        v = _fields(v, TERMINAL_KEYS, "terminal", drop)

        def size(n: Any) -> int:
            lo, hi = TERMINAL_SIZE
            if isinstance(n, bool) or not isinstance(n, int) or not lo <= n <= hi:
                raise ValueError(f"terminal.size is a whole number of px from {lo} to {hi}, not {n!r}")
            return n

        def face(f: Any) -> str:
            if not isinstance(f, str) or not f.strip() or len(f) > 80:
                raise ValueError(f"terminal.face is a font family's name, not {f!r}")
            return f.strip()

        def flag(b: Any) -> bool:
            if not isinstance(b, bool):
                raise ValueError(f"terminal.copy_on_select is true or false, not {b!r}")
            return b

        return _each(v, {"size": size, "face": face, "copy_on_select": flag, "grid": parse_terminal_grid}, drop)

    def inbox(v: Any) -> dict[str, Any]:
        return _each(_fields(v, INBOX_KEYS, "inbox", drop), {"board_show": parse_board_show}, drop)

    def attach(v: Any) -> dict[str, Any]:
        return _each(_fields(v, ATTACH_KEYS, "attach", drop), {"max": parse_attach_max}, drop)

    value = _fields(value, PERSON_KEYS, "person", drop)
    return _each(
        value,
        {
            "open_in": parse_open_in,
            "file_link": lambda v: parse_file_link(v, drop),
            "terminal": terminal,
            "inbox": inbox,
            "attach": attach,
            "composer": parse_composer,
            "answer_undo": parse_answer_undo,
        },
        drop,
    )


def parse_composer(v: Any) -> str:
    """`person.composer` (§5, §4.5a *Focus composer* **the bar**, TD-500): `folded`, Focus's composer one
    bar under the terminal, or `open`, drawn open under it as before the bar."""
    if v in COMPOSER:
        return v
    raise ValueError(f"composer is {' or '.join(COMPOSER)}, not {v!r}")


def parse_attach_max(v: Any) -> str:
    """`person.attach.max` (§5, §4.4 *Attachment drop*, TD-478): a count of MiB or GiB, `<n>M` or
    `<n>G`, from `1M` to `4G`; kept as written with its leading zeros dropped."""
    m = re.fullmatch(r"([0-9]+)([MG])", v.strip()) if isinstance(v, str) else None
    if m and ATTACH_MAX[0] <= attach_bytes(f"{int(m.group(1))}{m.group(2)}") <= ATTACH_MAX[1]:
        return f"{int(m.group(1))}{m.group(2)}"
    raise ValueError(f"attach.max is <n>M or <n>G from 1M to 4G, not {v!r}")


def attach_bytes(word: str) -> int:
    """A parsed `attach.max` (`256M`, `1G`) as bytes."""
    return int(word[:-1]) << (20 if word[-1] == "M" else 30)


def attach_max(doc: dict[str, Any]) -> int:
    """The bound on a Focus attachment in bytes: `person.attach.max`, or `ATTACH_MAX_DEFAULT`."""
    return attach_bytes(person(doc).get("attach", {}).get("max", ATTACH_MAX_DEFAULT))


def terminal_grid(doc: dict[str, Any]) -> tuple[int, int]:
    """The grid a new session's window is pinned at (§4.6, §5 `person.terminal.grid`, TD-1919): the person's
    setting, or `TERMINAL_GRID_DEFAULT`."""
    g = person(doc).get("terminal", {}).get("grid")
    return (g[0], g[1]) if g else TERMINAL_GRID_DEFAULT


def parse_board_show(v: Any) -> str:
    """`person.inbox.board_show` (§5, §4.5 screen 6 *The board's horizon*, TD-220): which board items the
    Inbox lists before they are due — `next:<n>` per repo (n from 1 to 50), `due`, `<n>d` (n from 1 to
    365) or `all`. What is due is shown under every mode; this moves only what comes up ahead."""
    word = v.strip() if isinstance(v, str) else ""
    if word in ("due", "all"):
        return word
    for pattern, (lo, hi) in ((r"next:([0-9]+)", BOARD_SHOW_NEXT), (r"([0-9]+)d", BOARD_SHOW_DAYS)):
        if (m := re.fullmatch(pattern, word)) and lo <= int(m.group(1)) <= hi:
            return pattern.replace("([0-9]+)", str(int(m.group(1))))
    raise ValueError(
        f"inbox.board_show is next:<n> (n from {BOARD_SHOW_NEXT[0]} to {BOARD_SHOW_NEXT[1]}), due, "
        f"<n>d (n from {BOARD_SHOW_DAYS[0]} to {BOARD_SHOW_DAYS[1]}) or all, not {v!r}"
    )


# -- notify: telegram (§5 `notify:`, §4.10 *Told on Telegram when nobody is looking*, TD-319) ----------

NOTIFY_KEYS = ("telegram", "push")
TELEGRAM_KEYS = ("on", "secrets", "link")
PUSH_KEYS = ("on", "telegram", "secrets")  # §4.10 *Told on the home-screen app too* (TD-1302)
PUSH_TELEGRAM = ("both", "fallback")
_SECRETS = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_LINK = re.compile(r"https?://[^\s/]+(/\S*)?")


def parse_telegram(value: Any, drop: bool = False) -> dict[str, Any]:
    """`notify.telegram`: `on` (true or false), `secrets` — the Doppler `project/config` that holds
    `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, a name and never a value — and `link`, the
    `http(s)://` address the person's phone reaches the UI at, kept without a trailing slash."""

    def on(b: Any) -> bool:
        if not isinstance(b, bool):
            raise ValueError(f"telegram.on is true or false, not {b!r}")
        return b

    def secrets(s: Any) -> str:
        if not isinstance(s, str) or not _SECRETS.fullmatch(s.strip()):
            raise ValueError(f"telegram.secrets is a Doppler project/config like samscrape/prd, not {s!r}")
        return s.strip()

    def link(u: Any) -> str:
        if not isinstance(u, str) or not _LINK.fullmatch(u.strip()):
            raise ValueError(f"telegram.link is an http:// or https:// address, not {u!r}")
        return u.strip().rstrip("/")

    return _each(_fields(value, TELEGRAM_KEYS, "telegram", drop), {"on": on, "secrets": secrets, "link": link}, drop)


def parse_push(value: Any, drop: bool = False) -> dict[str, Any]:
    """`notify.push` (§4.10 *Told on the home-screen app too*, TD-1302): `on` (true or false; absent, on),
    `telegram` — `both` or `fallback` — and `secrets`, the Doppler `project/config` holding
    `VAPID_PRIVATE_KEY`, a name and never a value. The devices are `push.json`'s, never here."""

    def on(b: Any) -> bool:
        if not isinstance(b, bool):
            raise ValueError(f"push.on is true or false, not {b!r}")
        return b

    def telegram(t: Any) -> str:
        if t not in PUSH_TELEGRAM:
            raise ValueError(f"push.telegram is both or fallback, not {t!r}")
        return str(t)

    def secrets(s: Any) -> str:
        if not isinstance(s, str) or not _SECRETS.fullmatch(s.strip()):
            raise ValueError(f"push.secrets is a Doppler project/config like samscrape/prd, not {s!r}")
        return s.strip()

    return _each(_fields(value, PUSH_KEYS, "push", drop), {"on": on, "telegram": telegram, "secrets": secrets}, drop)


def notify(doc: dict[str, Any]) -> dict[str, Any]:
    """`notify:` as kept: `{telegram: {on?, secrets?, link?}, push: {on?, telegram?, secrets?}}`, every field
    that is not valid dropped."""
    raw = doc.get("notify")
    out: dict[str, Any] = {}
    for name, parse in (("telegram", parse_telegram), ("push", parse_push)):
        part = raw.get(name) if isinstance(raw, dict) else None
        try:
            got = parse(part, drop=True) if part is not None else {}
        except ValueError:
            got = {}
        if got:
            out[name] = got
    return out


def push(doc: dict[str, Any]) -> dict[str, Any]:
    """`notify.push` as the tick reads it: `on` (absent, on), `telegram` (absent, both) and `secrets` — its
    own, else Telegram's for sending (§4.10 *The key*), else None; `own_secrets` is its own alone, the one
    config **Make key** writes to."""
    p = notify(doc).get("push") or {}
    tg = notify(doc).get("telegram") or {}
    return {
        "on": p.get("on") is not False,
        "telegram": p.get("telegram") or "both",
        "secrets": p.get("secrets") or tg.get("secrets"),
        "own_secrets": p.get("secrets"),
    }


def telegram(doc: dict[str, Any]) -> dict[str, Any] | None:
    """The switch as the tick reads it: `{secrets, link}` when `on` is true and secrets are set, else
    None — absent, off, or a hand edit with no secrets sends nothing."""
    tg = notify(doc).get("telegram") or {}
    if tg.get("on") is not True or not tg.get("secrets"):
        return None
    return {"secrets": tg["secrets"], "link": telegram_link(doc)}


def telegram_link(doc: dict[str, Any]) -> str:
    """The address a Telegram note links to (§4.5b *The setting*, TD-648): `notify.telegram.link`, or,
    absent, `reach.url` — the link a phone opens — or nothing."""
    return (notify(doc).get("telegram") or {}).get("link") or (reach(doc) or {}).get("url") or ""


# -- reach: the person's route to the UI's route port (§5 `reach:`, §4.5b *The setting*, TD-647) ----------

REACH_KEYS = ("route", "url", "allow", "team", "aud")
REACH_ROUTES = ("tailscale", "cloudflare")
_HTTPS = re.compile(r"https://[^\s/:]+(:[0-9]+)?/?")


def parse_reach(value: Any, drop: bool = False) -> dict[str, Any]:  # noqa: C901 — TD-3719
    """`reach:`: `route` (tailscale or cloudflare), `url` — the `https://` address a phone opens, kept
    without a trailing slash, no path — `allow`, the logins the route port lets in (a list of strings,
    kept lower-cased: compared without case), and for cloudflare `team` and `aud`. Written by hand
    until `ao connect` (TD-648); the UI's route port reads it from the file itself (§4.5b)."""

    def route(v: Any) -> str:
        if v not in REACH_ROUTES:
            raise ValueError(f"reach.route is {' or '.join(REACH_ROUTES)}, not {v!r}")
        return v

    def url(u: Any) -> str:
        if not isinstance(u, str) or not _HTTPS.fullmatch(u.strip()):
            raise ValueError(
                f"reach.url is an https:// address with no path, like https://home.tail1234.ts.net, not {u!r}"
            )
        return u.strip().rstrip("/")

    def allow(v: Any) -> list[str]:
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise ValueError(f"reach.allow is a list of logins, not {v!r}")
        return [x.strip().casefold() for x in v]

    def word(key: str) -> Any:
        def check(v: Any) -> str:
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"reach.{key} is a name, not {v!r}")
            return v.strip()

        return check

    got = _each(
        _fields(value, REACH_KEYS, "reach", drop),
        {"route": route, "url": url, "allow": allow, "team": word("team"), "aud": word("aud")},
        drop,
    )
    if not drop:
        for key in ("route", "url", "allow"):
            if key not in got:
                raise ValueError(f"reach: {key} is required")
    return got


def reach(doc: dict[str, Any]) -> dict[str, Any] | None:
    """`reach:` as the route port reads it: the checked mapping, or None when it is absent or not valid
    — a malformed route lets nobody in (§4.5b: the checks fail closed). A field that is not valid makes
    the whole reading None, never a route with a field missing."""
    raw = doc.get("reach")
    if raw is None:
        return None
    try:
        return parse_reach(raw)
    except ValueError:
        return None


# -- permissions: the person's rules per role (§5 `permissions:`, §4.9b *The director seat*, TD-641) ---

PERMISSION_KEYS = ("allow", "deny")


def permissions(doc: dict[str, Any]) -> tuple[dict[str, dict[str, list[str]]], list[str]]:  # noqa: C901 — TD-3719
    """`permissions:` as `({role: {allow: [rule], deny: [rule]}}, malformed)`: each rule a non-empty
    string in the adapter's own syntax (§4.3), which this package never reads; whatever is not — a
    role that is not a mapping, a key other than `allow` and `deny`, a list that is not a list of
    strings — is named in `malformed` and acts on nothing, as every reader here drops what is not
    valid. The role is the badge that says which sessions a person's rule is about (§9 invariant 9)."""
    raw = doc.get("permissions")
    rules: dict[str, dict[str, list[str]]] = {}
    bad: list[str] = []
    if raw is None:
        return rules, bad
    if not isinstance(raw, dict):
        return rules, [f"permissions is a mapping of role to allow and deny lists, not {raw!r}"]
    for role, value in raw.items():
        if not isinstance(value, dict):
            bad.append(f"permissions.{role} is a mapping of allow and deny, not {value!r}")
            continue
        bad += [f"permissions.{role}: unknown key {k} (known: allow, deny)" for k in value if k not in PERMISSION_KEYS]
        mine: dict[str, list[str]] = {}
        for key in PERMISSION_KEYS:
            got = value.get(key)
            if got is None:
                continue
            if not isinstance(got, list):
                bad.append(f"permissions.{role}.{key} is a list of rules, not {got!r}")
                continue
            for rule in got:
                if isinstance(rule, str) and rule.strip():
                    mine.setdefault(key, []).append(rule.strip())
                else:
                    bad.append(f"permissions.{role}.{key}: a rule is a line like Bash(pdm run test:*), not {rule!r}")
        if mine:
            rules[str(role)] = mine
    return rules, bad


def team_extra(doc: dict[str, Any], team: str) -> int:
    """The reserve priority of `team` (§6 *Usage gate*): 0 for no team, or a team with none."""
    return int((teams(doc).get(team) or {}).get("reserve") or 0) if team else 0


def merge(current: Any, change: dict[str, Any]) -> dict[str, Any]:
    """`change` laid over `current` one level down: a name set to None is removed, a field set to
    None is cleared, anything else replaces that field — so `{ao-grind: {until: None}}` clears the
    stop time and keeps the reserve. A name left with no fields goes."""
    out = (
        {str(k): dict(v) for k, v in (current or {}).items() if isinstance(v, dict)}
        if isinstance(current, dict)
        else {}
    )
    for name, fields in change.items():
        if fields is None:
            out.pop(str(name), None)
            continue
        mine = out.get(str(name), {})
        for key, value in fields.items():
            if value is None:
                mine.pop(key, None)
            else:
                mine[key] = value
        if mine:
            out[str(name)] = mine
        else:
            out.pop(str(name), None)
    return out
