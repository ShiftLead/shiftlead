"""What waits for room on a host, as the home keeps it (design §4.9 *Room on a host*, *What waits is said*, TD-2887).

The `host` record's `room_waits`, by host::

    {<host>: {"since": iso, "last": iso, "room": {host, why, live, cap, share_free, free_bytes?},
              "repos": {<repo>: {"returned": iso, "refs": {<ref>: {"scope": str, "held": iso, "kept"?: iso}}}}}}

`since` is the first refusal of the spell, `last` the latest, `room` the latest refusal's reading. Each repo keeps
`returned`, the time its last returned pass was written, and each ref that pass held takes that same time as `held`;
`kept` is when a running pass of the repo last renewed it. A ref's time is the later of `held` and `kept`, and it lapses
`ROOM_STALE` after it for every reader; the next write drops it. Pure functions: the host agent calls them on its loop
and saves what they return."""

from __future__ import annotations

import copy
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sessionorc.instants import instant
from sessionorc.notify import size_text

ROOM_STALE = timedelta(minutes=30)  # a ref no pass holds again or renews lapses this long after its time
ROOM_WAIT = timedelta(minutes=15)  # a wait this old is an Inbox row, *Waiting for room*
JOBS_ALL = "jobs:*"  # a running pass's covers: every seat's jobs, where it was handed `orders` and `pr_orders` both
SHOWN = 3  # the refs the row's line names before *+<k> more*


def iso(t: datetime) -> str:
    return t.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ref_time(ref: Mapping[str, Any]) -> datetime | None:
    """A ref's time: the later of `held` and `kept`."""
    times = [t for t in (instant(ref.get("held")), instant(ref.get("kept"))) if t is not None]
    return max(times) if times else None


def _live(ref: Any, now: datetime) -> bool:
    t = ref_time(ref) if isinstance(ref, Mapping) else None
    return t is not None and now - t <= ROOM_STALE


def standing(waits: Mapping[str, Any] | None, now: datetime | None = None) -> dict[str, dict[str, Any]]:
    """The waits as every reader reads them: each lapsed ref left out, a repo with none left out, and a host with no
    ref left out. A copy; a record a hand or another build left odd costs that part, never the reader."""
    at = now or datetime.now(UTC)
    out: dict[str, dict[str, Any]] = {}
    for host, wait in (waits or {}).items() if isinstance(waits, Mapping) else ():
        if not isinstance(wait, Mapping) or not isinstance(wait.get("repos"), Mapping):
            continue
        repos: dict[str, Any] = {}
        for repo, kept in wait["repos"].items():
            if not isinstance(kept, Mapping) or not isinstance(kept.get("refs"), Mapping):
                continue
            refs = {str(r): dict(v) for r, v in kept["refs"].items() if _live(v, at)}
            if refs:
                repos[str(repo)] = {**copy.deepcopy(dict(kept)), "refs": refs}
        if repos:
            out[str(host)] = {**copy.deepcopy(dict(wait)), "repos": repos}
    return out


def _scope_team(scope: str) -> str | None:
    for head in ("team:", "audits:"):
        if scope.startswith(head):
            return scope[len(head) :]
    return None


def merge(  # noqa: C901 — TD-3723
    waits: Mapping[str, Any] | None,
    repo: str,
    held: Iterable[Mapping[str, Any]],
    unread: Collection[str],
    settled: Collection[str],
    started: Collection[str] | None,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """`waits` after one returned pass of `repo` (§4.9 *What waits is said*): each start it held `{ref, scope, room}`,
    the refs whose own step it did not read, and what it settled (refs, and scopes read in full). `started` is the
    teams the pass was handed started; a `team:<t>` or `audits:<t>` ref of a team not among them is settled (a stopped
    team, or one taken out of the switched teams); None leaves that rule out. Ref by ref, in that order: held again
    takes the new `held`; unread is kept as it was, whatever its scope; settled, by itself or its scope, drops out;
    any other is kept as it was. Lapsed refs are dropped first, on every host and repo; `since` is kept while a host
    has any ref and set afresh when a host with none gains one."""
    when = iso(now)
    out = standing(waits, now)
    by_host: dict[str, list[Mapping[str, Any]]] = {}
    for h in held:
        room = h.get("room") if isinstance(h.get("room"), Mapping) else {}
        if h.get("ref"):
            by_host.setdefault(str(room.get("host") or ""), []).append(h)
    held_refs = {str(h["ref"]) for hs in by_host.values() for h in hs}
    settled_set, unread_set = set(settled), set(unread)
    for host in sorted(set(out) | set(by_host)):
        wait = out.get(host) or {}
        repos = dict(wait.get("repos") or {})
        mine = dict((repos.get(repo) or {}).get("refs") or {})
        here = {str(h["ref"]): h for h in by_host.get(host, ())}
        refs: dict[str, Any] = {}
        for ref, kept in mine.items():
            scope = str(kept.get("scope") or "")
            team = _scope_team(scope)
            if ref in here:
                refs[ref] = {"scope": str(here[ref].get("scope") or scope), "held": when}
                if kept.get("kept"):
                    refs[ref]["kept"] = kept["kept"]
            elif ref in unread_set:
                refs[ref] = kept
            elif ref in held_refs or ref in settled_set or scope in settled_set:
                continue  # held on another host now, or read and not held
            elif team is not None and started is not None and team not in started:
                continue  # its team was not handed, or was handed stopped
            else:
                refs[ref] = kept
        for ref, h in here.items():
            if ref not in refs:
                refs[ref] = {"scope": str(h.get("scope") or ""), "held": when}
        if refs:
            repos[repo] = {"returned": when, "refs": refs}
        else:
            repos.pop(repo, None)
        if not repos:
            out.pop(host, None)
            continue
        new = {**wait, "repos": dict(sorted(repos.items()))}
        if not wait:
            new["since"] = when
        if here:
            new["last"] = when
            new["room"] = dict(list(here.values())[-1].get("room") or {})
        new.setdefault("last", new.get("since", when))
        out[host] = new
    return out


def renew(waits: Mapping[str, Any] | None, repo: str, covers: Collection[str], now: datetime) -> dict[str, Any] | None:
    """`waits` with `kept` set to now on each ref of `repo`, on every host, that the last returned pass held (its
    `held` is the repo's `returned`), whose scope the running pass reads (`covers`; `JOBS_ALL` for every `jobs:`
    scope) and that has not lapsed; None where no ref changed. A lapsed ref is never revived."""
    if not isinstance(waits, Mapping):
        return None
    out = copy.deepcopy(dict(waits))
    changed = False
    for wait in out.values():
        kept = (wait.get("repos") or {}).get(repo) if isinstance(wait, Mapping) else None
        if not isinstance(kept, dict) or not isinstance(kept.get("refs"), dict):
            continue
        for ref in kept["refs"].values():
            if not isinstance(ref, dict) or ref.get("held") != kept.get("returned") or not _live(ref, now):
                continue
            scope = str(ref.get("scope") or "")
            if scope in covers or (scope.startswith("jobs:") and JOBS_ALL in covers):
                ref["kept"] = iso(now)
                changed = True
    return out if changed else None


def covers(teams: Iterable[str], started: Collection[str], jobs: bool) -> frozenset[str]:
    """The scopes a pass handed out will read: `team:<t>` and `audits:<t>` for each team handed started, and every
    seat's jobs where it was handed `orders` and `pr_orders` both."""
    out = {f"{head}:{t}" for t in teams if t in started for head in ("team", "audits")}
    return frozenset(out | ({JOBS_ALL} if jobs else set()))


def count(wait: Mapping[str, Any]) -> int:
    return sum(len((k or {}).get("refs") or {}) for k in (wait.get("repos") or {}).values())


def refs_text(wait: Mapping[str, Any], shown: int | None = None) -> str:
    """The refs held, grouped under their repos' names in the repos' name order, each repo's refs in the order they
    were first held: *shiftlead: TD-5, audit:core/nightly; samscrape: TD-5*. `shown` names the first so many and then
    *+<k> more*."""
    pairs = [(repo, str(ref)) for repo, kept in sorted((wait.get("repos") or {}).items()) for ref in kept["refs"]]
    over = 0
    if shown is not None and len(pairs) > shown:
        over, pairs = len(pairs) - shown, pairs[:shown]
    groups: dict[str, list[str]] = {}
    for repo, ref in pairs:
        groups.setdefault(repo, []).append(ref)
    text = "; ".join(f"{repo}: {', '.join(refs)}" for repo, refs in groups.items())
    return f"{text} +{over} more" if over else text


def _disk_free(room: Mapping[str, Any]) -> str:
    """A full disk's free space: *1.4 GB free* where bytes are short, else *3% free*; empty where it was not read."""
    if isinstance(short := room.get("free_bytes"), int):
        return f"{size_text(short)} free"
    share = room.get("share_free")
    return f"{int(share * 100)}% free" if isinstance(share, int | float) else ""


def why_text(room: Mapping[str, Any] | None) -> str:
    """*full, <live> live of <cap>*, *memory, <n>% free*, *disk full, <n>% free* or *disk full, <n> GB free*."""
    room = room or {}
    if room.get("why") == "disk":
        free = _disk_free(room)
        return f"disk full, {free}" if free else "disk full"
    if room.get("why") == "memory":
        share = room.get("share_free")
        return f"memory, {int(share * 100)}% free" if isinstance(share, int | float) else "memory"
    return f"full, {room.get('live')} live of {room.get('cap')}"


def row_text(host: str, wait: Mapping[str, Any]) -> str:
    """The *Waiting for room* row's line (§4.5a): *<host>: <n> sessions wait for room — full, <live> live of <cap>*,
    then the first three refs, grouped under their repos, and *+<k> more*."""
    n = count(wait)
    what = "1 session waits" if n == 1 else f"{n} sessions wait"
    return f"{host}: {what} for room — {why_text(wait.get('room'))} · {refs_text(wait, SHOWN)}"


def age_text(since: Any, now: datetime | None = None) -> str:
    """How long a wait has stood: *for 23m* or *for 2h 5m*; *since <since>* where it cannot be read."""
    t = instant(since)
    if t is None:
        return f"since {since}"
    mins = max(0, int(((now or datetime.now(UTC)) - t).total_seconds() // 60))
    return f"for {mins // 60}h {mins % 60}m" if mins >= 60 else f"for {mins}m"


def due(wait: Mapping[str, Any], now: datetime) -> bool:
    """Whether a standing wait is a row: its `since` is `ROOM_WAIT` old."""
    since = instant(wait.get("since"))
    return since is not None and now - since >= ROOM_WAIT


def room_words(room: Mapping[str, Any] | None) -> str:
    """The person's own start over the host's limit (§4.7 `ao new`): *kmaster is full: 31 live of 30*, *kmaster is
    short of memory: 14% free*, or *kmaster's temporary disk is full: 3% free* (*1.4 GB free* where a disk is short of
    bytes); empty where the host had room."""
    room = room or {}
    host = room.get("host") or "the host"
    if room.get("why") == "full":
        return f"{host} is full: {room.get('live')} live of {room.get('cap')}"
    if room.get("why") == "memory":
        share = room.get("share_free")
        free = f": {int(share * 100)}% free" if isinstance(share, int | float) else ""
        return f"{host} is short of memory{free}"
    if room.get("why") == "disk":
        free = _disk_free(room)
        return f"{host}'s temporary disk is full" + (f": {free}" if free else "")
    return ""


def room_line(room: Mapping[str, Any] | None) -> str:
    """`ao disk`'s room line: *room: 28 of 30 live, 34% memory free* (*no memory reading* where none; *no cap* where
    the host has none)."""
    room = room or {}
    cap = room.get("cap")
    live = f"{room.get('live')} of {cap} live" if cap else f"{room.get('live')} live, no cap"
    share = room.get("share_free")
    if room.get("why") == "disk":  # the share free is the pool's, not memory's
        return f"room: {live}, {why_text(room)}"
    mem = f"{int(share * 100)}% memory free" if isinstance(share, int | float) else "no memory reading"
    return f"room: {live}, {mem}"
