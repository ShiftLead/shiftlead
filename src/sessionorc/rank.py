"""The rank's moves and their flush (design §4.4 *The Queue*: *The rank file*, *A move lands*, TD-769).

A move is the person's: `rank_move {ids, prev, next, scope}` (`ao rank`, a drag on the Queue) stores an
**intent** in `ranks.json` beside `repos.json`, and `RANK_FLUSH` after the last move the home
re-derives every intent against the cards as they are then and writes the lines — one key per open
member of the moved card, the one new key between the keys of the two cards it now sits between —
on each repo's rank file, one `queue: rank` PR per repo, landed by the board's road. The same flush
writes a `queue: join` for an open member of a lined card whose line is not the card's key, a PR of its
own kind. The lines of a card wholly archived go with whichever of the two next writes their file, and
never by a PR of their own. This module holds
the pure half — the intent, its re-derivation, what a join or a prune is — and the store; the landing
is `board.land_rank`, and the agent's half is `agent_rank`.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sessionorc import entryid, paths
from sessionorc import ledgerboard as lb
from sessionorc.store import _atomic_write

# A flush runs this long after the last move (§4.4 *A move lands*), and this long after a join is
# first found, so a run of drags lands as one PR per repo
RANK_FLUSH = 60.0
TOOL = "shiftlead"  # the `(<tool>)` of every rank PR's subject (ledgerboard's `queue_subject`)
NEIGHBOURS_KEPT = 5  # the cards on each side of the place an intent remembers, for a neighbour that is gone


# the groups a card that does not move is in, as a refusal names them (§4.4 *A move lands*)
GROUPS = {"in_progress": "In progress", "waiting": "Waiting"}


class Refused(Exception):
    """A move the rank refuses, in words the caller is shown."""


def split(q: str) -> tuple[str, str]:
    """`shiftlead#TD-769` → (`shiftlead`, `TD-769`)."""
    repo, _, tid = q.partition("#")
    return repo, tid


def _sort(c: Mapping[str, Any]) -> tuple[tuple[int, ...], int, str]:
    repo, tid = split(str(c["id"]))
    return lb.key_order(str(c.get("key") or "")), entryid.number(tid), repo


def order(cards: list[dict[str, Any]], keys: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Every open card in rank order — In progress and Up next alike, every card having a key — with
    `keys` (card id → key) standing in for a card's own key."""
    keys = keys or {}
    return sorted(cards, key=lambda c: _sort({**c, "key": keys.get(c["id"], c.get("key") or "")}))


def card_of(cards: list[dict[str, Any]], q: str) -> dict[str, Any] | None:
    """The open card one of whose open members is `q`."""
    return next((c for c in cards if q in (c.get("order") or ())), None)


def up_next(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Up next cards in rank order (§4.4 *A move lands*)."""
    return [c for c in order(cards) if c.get("group") == "up_next"]


def turns(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Up next as it is drawn, the repos taking turns (§4.5 screen 12 *The repos take turns*): every repo's 1,
    then every repo's 2, a card at the smallest number in its `places` (`number`), and the cards of one number
    as the key order has them. The browser's copy is read against the same table of cases."""
    return in_turns(up_next(cards))


def in_turns(ups: list[Any]) -> list[Any]:
    """`turns` of Up next cards already in key order, as the page's view holds them."""
    return sorted(ups, key=lambda c: min((p["n"] for p in c.get("places") or ()), default=0))


def _moved_card(cards: list[dict[str, Any]], ids: list[str], scope: str | None) -> dict[str, Any]:
    """The Up next card a move of `ids` names in the repo `scope`, or the refusal."""
    if not ids:
        raise Refused("a move names the card's ids")
    if not scope:
        raise Refused("a move names the repo it is made in")
    card = card_of(cards, ids[0])
    if card is None:
        raise Refused(f"{ids[0]} is not on an open card")
    if any(card_of(cards, q) is not card for q in ids):
        raise Refused(f"{', '.join(ids)} are not one card's")
    if card.get("group") != "up_next":
        raise Refused(f"{card['id']}'s card is {GROUPS.get(card.get('group'), 'In progress')}, which does not move")
    return card


def _neighbour(cards: list[dict[str, Any]], card: Mapping[str, Any], q: str | None) -> dict[str, Any] | None:
    """The card a move names as a neighbour by `q`: another Up next card, or the refusal; None for no `q`."""
    if q is None:
        return None
    c = card_of(cards, q)
    if c is None:
        raise Refused(f"{q} is not on an open card")
    if c is card:
        raise Refused(f"{q} is on the moved card itself")
    if c.get("group") != "up_next":
        raise Refused(
            f"{q}'s card is {GROUPS.get(c.get('group'), 'In progress')}, not in Up next: "
            "a card moves only among Up next cards"
        )
    return c


def _place(
    card: Mapping[str, Any],
    rest: list[dict[str, Any]],
    p: dict[str, Any] | None,
    n: dict[str, Any] | None,
    scope: str,
) -> int | None:
    """Where among `rest` the moved card lands, as the flush derives it: just after `p`, else just before `n`; None
    where neither is named. Refused: neighbours that give no place in `scope`, or out of order."""
    at_p = rest.index(p) if p is not None else -1
    at_n = rest.index(n) if n is not None else len(rest)
    if scope not in (card.get("repos") or ()):
        raise Refused(f"{card['id']}'s card has no entry of {scope}, the repo it is moved in")
    named = [c for c in (p, n) if c is not None]
    if not named:
        return None  # it names no place: nothing lands
    if all(scope not in (c.get("repos") or ()) for c in named):
        raise Refused(f"no neighbour named has an entry of {scope}: a card moves among its own repo's cards")
    if at_n <= at_p:
        raise Refused("the neighbours are not in order in the Up next order")
    return at_p + 1 if p is not None else at_n


def intent(
    cards: list[dict[str, Any]],
    ids: list[str],
    prev: str | None,
    next_: str | None,
    by: str,
    at: str,
    scope: str | None = None,
) -> dict[str, Any] | None:
    """The intent of a move of the card holding `ids` to between the cards holding `prev` and `next_`, or None
    for a move that changes nothing. Refused: an id no open card holds, ids of two cards, a card In progress,
    a neighbour not in Up next or the card itself.

    Every move carries **`scope`**, a repo (§4.4 *A move names one card and a repo*), and is judged among that
    repo's Up next cards: one neighbour (`prev`, just after it, or `next_`, just before it) or, from a Repo page,
    two. The card lands just after `prev`, else just before `next_`, whatever stands on the other side. None
    where that leaves the order of the scope's cards as it is. Refused also: no `scope`, a card with no member
    in `scope`, neighbours named where none has one, and two neighbours out of order."""
    card = _moved_card(cards, ids, scope)
    ups = up_next(cards)
    rest = [c for c in ups if c is not card]
    p, n = (_neighbour(cards, card, q) for q in (prev, next_))
    at_card = _place(card, rest, p, n, str(scope))
    if at_card is None:
        return None  # it names no place: nothing lands
    landed = [*rest[:at_card], card, *rest[at_card:]]

    def mine(cs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [c for c in cs if scope in (c.get("repos") or ())]

    if [c["id"] for c in mine(landed)] == [c["id"] for c in mine(ups)]:
        return None  # the repo's order is as it was: accepted, and nothing lands
    # the repo's cards on each side of the place, for a named neighbour that is gone by the flush
    before = [c for c in mine(rest[:at_card]) if c is not p and c is not n]
    after = [c for c in mine(rest[at_card:]) if c is not p and c is not n]
    out = {
        "ids": list(card.get("order") or ids),
        "prev": prev,
        "next": next_,
        "prevs": [c["id"] for c in reversed(before[-NEIGHBOURS_KEPT:])],
        "nexts": [c["id"] for c in after[:NEIGHBOURS_KEPT]],
        "by": by,
        "at": at,
        "scope": scope,
    }
    return out


def number(cards: list[dict[str, Any]]) -> None:
    """Number the Up next cards of `cards`, in the order given (§4.4 *The Queue*, §4.5 screen 12 *Up next*;
    TD-901): `place` the card's place in the whole Up next order, from 1, and `places`, one `{repo, n}` per
    repo an open member of it is in, `n` its place among the Up next cards with a member in that repo, so
    two repos' leaders both read 1. A card In progress or Waiting gets `place` None and no `places`; a
    Waiting card gets `would_be` (§4.4 *Waiting*, TD-918), one `{repo, n}` per repo: one more than the Up next
    cards with a member in that repo whose key sorts before its own — its place once the wait ends."""
    whole = 0
    per: dict[str, int] = {}
    for c in cards:
        c["would_be"] = []
        if c.get("group") != "up_next":
            c["place"], c["places"] = None, []
            continue
        whole += 1
        c["place"] = whole
        c["places"] = []
        for repo in c.get("repos") or ():
            per[repo] = per.get(repo, 0) + 1
            c["places"].append({"repo": repo, "n": per[repo]})
    ups = [c for c in cards if c.get("group") == "up_next"]
    for c in cards:
        if c.get("group") == "waiting":
            at = _sort(c)
            c["would_be"] = [
                {"repo": r, "n": 1 + sum(1 for u in ups if r in (u.get("repos") or ()) and _sort(u) < at)}
                for r in c.get("repos") or ()
            ]


def place(cards: list[dict[str, Any]], card_id: str, keys: Mapping[str, str]) -> int | None:
    """The card's place in Up next (from 1) with `keys` standing in, or None when it is not in Up next."""
    ups = [c for c in order(cards, keys) if c.get("group") == "up_next"]
    return next((i for i, c in enumerate(ups, 1) if c["id"] == card_id), None)


def places(cards: list[dict[str, Any]], card_id: str, keys: Mapping[str, str]) -> list[dict[str, Any]]:
    """The card's `places` (`number`) with `keys` standing in: its number in each of its repos."""
    ordered = [dict(c) for c in order(cards, keys)]
    number(ordered)
    return next((c["places"] for c in ordered if c["id"] == card_id), [])


def _key_of(c: Mapping[str, Any] | None, keys: Mapping[str, str]) -> str | None:
    """A card's key, `keys` standing in; None for no card."""
    return None if c is None else keys.get(c["id"], str(c.get("key") or ""))


def _first_there(cards: list[dict[str, Any]], qs: list[Any]) -> dict[str, Any] | None:
    """The card of the first of `qs` that is still on one."""
    for q in qs:
        if q and (c := card_of(cards, str(q))) is not None:
            return c
    return None


def _between(
    it: Mapping[str, Any], card: Mapping[str, Any], whole: list[dict[str, Any]], keys: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """The keys an intent's moved card goes between, in the whole order without it (`whole`); None for an end."""
    above = [it.get("prev"), *(it.get("prevs") or ())]
    below = [it.get("next"), *(it.get("nexts") or ())]
    p, n = _first_there(whole, above), _first_there(whole, below)
    # a move naming `next` alone lands just before a card: the cards below the place come first
    if it.get("scope") and it.get("prev") is None and n is not None:
        p = None
    if p is not None:  # just after the card ranked before it, whatever now follows that one
        i = whole.index(p)
        lo, hi = _key_of(p, keys), _key_of(whole[i + 1], keys) if i + 1 < len(whole) else None
    elif n is not None:  # just before the card after it, whatever now precedes that one
        i = whole.index(n)
        lo, hi = _key_of(whole[i - 1], keys) if i > 0 else None, _key_of(n, keys)
    elif it.get("scope"):  # never to the top or the end of the whole order for want of a neighbour
        raise Refused(f"every card remembered beside the place of {card['id']}'s card is gone: it keeps its key")
    elif it.get("prev") is None:  # the top, its next gone
        lo, hi = None, _key_of(whole[0], keys) if whole else None
    else:  # every neighbour gone: the end of the order
        lo, hi = _key_of(whole[-1], keys) if whole else None, None
    return lo, hi


def derive(it: Mapping[str, Any], cards: list[dict[str, Any]], keys: dict[str, str]) -> tuple[dict, str] | None:
    """An intent re-derived against the cards as they are now (§4.4 *A move lands*): the moved card (its
    current open members) and its new key, between the keys of the cards it sits between in the whole
    order — `keys` standing in for the keys of cards an earlier intent of the same flush moved. The named
    neighbour decides while it is there; gone, it is replaced by the nearest surviving card the intent
    remembers: beyond it, then (a move naming one neighbour) across the place. None when no member is open
    any more. Refused when no key fits between the two (two cards of one key), and for a move with a `scope`
    that has no remembered card left, so the card keeps its key; one kept with no `scope` goes to the top or
    the end."""
    card = next((c for q in it.get("ids") or () if (c := card_of(cards, q)) is not None), None)
    if card is None:
        return None
    whole = [c for c in order(cards, keys) if c is not card]

    lo, hi = _between(it, card, whole, keys)
    try:
        new = lb.midpoint(lo, hi)
    except lb.Refused as e:
        raise Refused(f"no key fits between the neighbours of {card['id']}'s card: {e}") from None
    keys[card["id"]] = new
    return card, new


def _members(c: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in [c.get("top") or {}, *(c.get("rows") or ())] if r and not r.get("archived")]


def joins(cards: list[dict[str, Any]], keys: Mapping[str, str] | None = None) -> dict[str, str]:
    """`{qid: key}` for every open member of a lined card whose line is not the card's key — a build filed
    later, two lined cards merged (§4.4 *The rank file*), the moved cards of `keys` left out."""
    keys = keys or {}
    out: dict[str, str] = {}
    for c in cards:
        if not c.get("lined") or c["id"] in keys:
            continue
        for r in _members(c):
            if not r.get("lined") or r.get("key") != c.get("key"):
                out[str(r["qid"])] = str(c["key"])
    return out


def prunes(cards: list[dict[str, Any]], lined: Mapping[str, list[str]]) -> dict[str, None]:
    """`{qid: None}` for every line of a repo's rank file (`lined`: repo → its ids with a line) whose card
    is wholly archived: neither an open member nor an archived row of an open card (§4.4 *The rank
    file*: a lined entry archived while its card is open keeps its line)."""
    alive = {str(r["qid"]) for c in cards for r in [c.get("top") or {}, *(c.get("rows") or ())] if r.get("qid")}
    return {q: None for repo, ids in lined.items() for t in ids if (q := f"{repo}#{t}") not in alive}


def by_repo(lines: Mapping[str, str | None]) -> dict[str, dict[str, str | None]]:
    """`{qid: key}` → `{repo: {TD-n: key}}`."""
    out: dict[str, dict[str, str | None]] = {}
    for q, k in lines.items():
        repo, tid = split(q)
        out.setdefault(repo, {})[tid] = k
    return out


def changed(text: str, lines: Mapping[str, str | None]) -> dict[str, str | None]:
    """The lines of `lines` the rank file's `text` does not already say."""
    have = lb.rank(text)[0]
    return {t: k for t, k in lines.items() if have.get(t) != k and not (k is None and t not in have)}


def lined_ids(text: str) -> list[str]:
    """The ids a rank file gives a line."""
    return list(lb.rank(text)[0])


class RankStore:
    """`ranks.json`: the intents not yet landed, when the last move was made, the cards whose rank PR
    failed after its retry (`not_landed`, card id → why), when a join was first found, and what
    the last flush found (`flushed`), so a checkout that has not caught up is not flushed again, and the keys
    landed moves gave (`landed`, card id → {key, at}) until the reading shows them. Written
    whole; a missing or unreadable file is no intents (an intent not landed is lost on a machine change,
    accepted — §4.4)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.home() / "ranks.json"
        self.lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        return {
            "intents": [i for i in raw.get("intents") or () if isinstance(i, dict)],
            "moved_at": raw.get("moved_at"),
            "found_at": raw.get("found_at"),
            "not_landed": {str(k): str(v) for k, v in (raw.get("not_landed") or {}).items()},
            "flushed": [list(x) for x in raw.get("flushed") or () if isinstance(x, list)],
            "landed": {str(k): v for k, v in (raw.get("landed") or {}).items() if isinstance(v, dict)},
        }

    def save(self, state: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.path, json.dumps(state, indent=1))
