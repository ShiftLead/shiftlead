"""What can move a **Repo** page's lists (design §4.5 *Responsiveness*, *The Repo page's own time*, item 2; TD-4775):
the repos an event of the events run names in `lists`, when each was last named, and each repo's part of the kept rows,
which the rows keeper compares between builds. A page re-reads its lists where one of the two names it, and on no other
event."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from sessionorc.reading import resolved

from ..ending import shells_of
from .org import team_repo

# the record's own fields the Repo page's lists, columns, people and standings read; a delta that moves none of them
# (a terminal's last line, a context reading) redraws the card alone. Of `git` it is the branch alone, and of `shells`
# whether there is any (`_read_of`): with `subagents_live` and `shells_live` they are what draws an idle member
# *working* on a column's heading (`ending.own_work`), whatever their count. A test draws the page, changes each field
# of a record it read and finds every change that moves a list's markup named here
LIST_KEYS = (
    "name",
    "team",
    "repo",
    "role",
    "state",
    "unattended",
    "seat",
    "scale",
    "superseded_by",
    "suspended",
    "git",
    "progress",
    "waits_on",
    "review_pr",
    "lane",
    "out_of_work",
    "closed_for",
    "sit_out",
    "subagents_live",
    "shells_live",
    "shells",
)


def _read_of(rec: Mapping[str, Any], key: str) -> object:
    if key == "shells":
        return bool(shells_of(rec))
    got = rec.get(key)
    return (got or {}).get("branch") if key == "git" and isinstance(got, Mapping) else got


def moved_lists(was: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """Whether a record is new, or a delta moved a field the lists read."""
    return not was or any(_read_of(was, k) != _read_of(now, k) for k in LIST_KEYS)


def record_repos(
    rec: Mapping[str, Any],
    repos: Mapping[str, Any],
    fleet: Collection[Mapping[str, Any]],
    defined: Mapping[str, str],
    switched: Mapping[str, str],
) -> set[str]:
    """A record's repos, by name: the registered checkout it works in, and its team's as `team_groups` finds it — the
    definition's (`defined`), else the switched team's in its setting, else where most of the team's records in
    `fleet` sit."""
    out: set[str] = set()
    if root := rec.get("repo"):
        want = str(resolved(root))
        for key, r in repos.items():
            if isinstance(r, Mapping) and str(resolved(key)) == want and r.get("name"):
                out.add(str(r["name"]))
    if team := str(rec.get("team") or ""):
        out |= team_repos(team, repos, fleet, defined, switched)
    return out


def team_repos(
    team: str,
    repos: Mapping[str, Any],
    fleet: Collection[Mapping[str, Any]],
    defined: Mapping[str, str],
    switched: Mapping[str, str],
) -> set[str]:
    """The team's repo, by name, as a set: empty where none is found."""
    name = str(defined.get(team) or switched.get(team) or "")
    if not name:
        found = team_repo([dict(s) for s in fleet if s.get("team") == team], repos)
        name = str((found or {}).get("name") or "")
    return {name} if name else set()


def _without(x: Any, keys: tuple[str, ...]) -> Any:
    return {k: v for k, v in x.items() if k not in keys} if isinstance(x, Mapping) else x


def _unread(reading: Any) -> Any:
    """A repo's reading without its count and the instants it was read at, which move with each pass."""
    if not isinstance(reading, Mapping):
        return reading
    out = dict(_without(reading, ("n", "at")))
    for part in ("ledger", "prs", "boards", "work_orders"):
        if part in out:
            out[part] = _without(out[part], ("at", "failed_at"))
    return out


def reading_differs(was: Any, now: Any) -> bool:
    """Whether a `repos` event's reading says anything the one held did not."""
    return _unread(was) != _unread(now)


def named_since(listed_at: Mapping[str, float], since: float | None, every: Collection[str]) -> list[str]:
    """The repos an event named at or after `since`, a page's asked-for instant; every repo where that is unknown or
    before the run was seeded (`since` None)."""
    if since is None:
        return sorted(every)
    return sorted(n for n, at in listed_at.items() if at >= since)


def _card_of(card: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    """A Queue card as the Repo page of `name` draws it: without its place in the whole order, its rows' synopsis
    commit, and every other repo's numbers."""

    def row(r: Any) -> Any:
        if not isinstance(r, Mapping) or not isinstance(syn := r.get("synopsis"), Mapping):
            return r
        return {**r, "synopsis": _without(syn, ("sha",))}

    out = {**card, "top": row(card.get("top")), "rows": [row(r) for r in card.get("rows") or ()]}
    out.pop("place", None)
    for k in ("places", "would_be"):
        if k in out:
            out[k] = [p for p in out[k] or () if isinstance(p, Mapping) and p.get("repo") == name]
    return out


def repo_parts(got: Mapping[str, Any], queue: Any, roots: Mapping[str, str], person: str) -> dict[str, Any]:
    """Each repo's part of a rows build, by name (`roots`: name → checkout): its lists' kept part, its open board
    rows, its group of For you and the Queue's cards that hold an entry of its, in the reading's order. The parts hold
    the build's own objects, and the words a clock moves are the comparison's to leave out (`rows.same_unclocked`)."""
    board = (got.get("board") or ([], ""))[0]
    ledger = (((got.get("people") or {}).get(person)) or {}).get("ledger") or {}
    groups = {str(g.get("repo") or ""): g for g in ledger.get("groups") or () if isinstance(g, Mapping)}
    cards = [c for c in (queue or {}).get("cards") or () if isinstance(c, Mapping)]
    out: dict[str, Any] = {}
    for name, root in roots.items():
        want = str(resolved(root))
        out[name] = {
            "lists": (got.get("lists") or {}).get(root),
            "board": [b for b in board if str(resolved(str(b.get("root") or ""))) == want],
            "ledger": groups.get(name),
            "cards": [_card_of(c, name) for c in cards if name in (c.get("repos") or ())],
        }
    return out
