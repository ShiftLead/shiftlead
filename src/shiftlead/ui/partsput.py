"""What each full events stream was last put (design §4.5 *Responsiveness*, *What an open page is sent*, item 2;
TD-4811): the digest and time of each part, so what is the same is left out.

The parts are each card, each item's `html`, `summary`, `plus` and `lanes`, and the rollup. An item is its key and
repo. A `lanes` part is remembered as each member's count, since a card put draws the same count by another road."""

from __future__ import annotations

from typing import Any

from .common import part_etag

PARTS = ("html", "summary", "plus")  # an item's marked-up parts; its `lanes` is remembered member by member
RESEND = 60.0  # a part last put this long ago is put again, the same or not: what bounds what the memory cannot see
_NEVER = object()  # no list has been put

Item = tuple[str, str]  # an item of the list: its key and its repo


def digest(markup: str) -> str:
    return part_etag(markup.encode())


class Card:
    """A record's delta as a full stream takes it, its card digested once however many pages are open."""

    def __init__(self, event: dict[str, Any], html: str, lane: str) -> None:
        self.event, self.html, self.lane = event, html, lane  # `event` carries no `html`; `lane` is `lanecount`'s
        self.id = str(event["id"])
        self.digest = digest(html)


class Making:
    """One making of the groups and the rollup, digested once (on the making's own thread)."""

    def __init__(self, got: dict[str, Any]) -> None:
        groups = got.get("groups")
        self.listed: list[dict[str, Any]] | None = None  # the list: each item without its parts
        self.items: dict[Item, dict[str, tuple[str, str]]] = {}  # item -> part -> (digest, markup)
        self.lanes: dict[Item, dict[str, str]] = {}
        self.where: dict[str, Item] = {}  # member id -> the item that lists it
        self.rollup = (digest(got["rollup"]), got["rollup"]) if "rollup" in got else None
        if groups is None:
            return
        self.listed = []
        for g in groups:
            item = (str(g.get("key", g.get("team", ""))), str(g.get("repo", "")))
            self.listed.append({k: v for k, v in g.items() if k not in PARTS and k != "lanes"})
            self.items[item] = {p: (digest(g[p]), g[p]) for p in PARTS if p in g}
            if "lanes" in g:
                self.lanes[item] = g["lanes"]
            self.where.update(dict.fromkeys(g.get("ids") or (), item))

    def key(self, n: int) -> Item:
        e = self.listed[n] if self.listed is not None else {}
        return (str(e.get("key", e.get("team", ""))), str(e.get("repo", "")))


class Sent:
    """What one page was last put. **What is forgotten here costs bytes, never a stale page.**"""

    def __init__(self) -> None:
        self.cards: dict[str, tuple[str, float]] = {}
        self.parts: dict[tuple[Item, str], tuple[str, float]] = {}
        self.lanes: dict[Item, tuple[dict[str, str], float]] = {}
        self.rollup: tuple[str, float] | None = None
        self.listed: Any = _NEVER
        self.where: dict[str, Item] = {}

    @property
    def has_list(self) -> bool:
        return self.listed is not _NEVER

    def message(
        self,
        base: dict[str, Any],
        now: float,
        *,
        card: Card | None = None,
        making: Making | None = None,
        always: bool = False,
    ) -> tuple[dict[str, Any] | None, set[str]]:
        """`base` with what goes in of `card` and `making`, remembered as put, and the ids whose cards are to be
        redrawn for this page. The list goes whole with the parts that go in, and none of it where no part goes in and
        the list is the last one put (`always`, a reshaping delta or a `gone`, carries it). `None` for a `groups`
        message with nothing to carry; every other message goes."""
        msg = dict(base)
        carried: set[str] = set()
        if msg.get("event") == "gone":
            self.cards.pop(str(msg.get("id")), None)
        if card is not None and _due(self.cards.get(card.id), card.digest, now):
            msg["html"] = card.html
            carried.add(card.id)
            self.cards[card.id] = (card.digest, now)
            item = self.where.get(card.id)  # written before any `lanes` of this message is compared
            if item in self.lanes and card.id in self.lanes[item][0]:
                self.lanes[item][0][card.id] = card.lane
        again = self._groups(msg, making, now, always, carried) if making is not None else set()
        if msg.get("event") == "groups" and "groups" not in msg:
            return None, again
        return msg, again

    def _groups(self, msg: dict[str, Any], making: Making, now: float, always: bool, carried: set[str]) -> set[str]:
        going = {
            (item, p): (d, markup)
            for item, parts in making.items.items()
            for p, (d, markup) in parts.items()
            if _due(self.parts.get((item, p)), d, now)
        }
        lanes = {
            item: counts
            for item, counts in making.lanes.items()
            if (was := self.lanes.get(item)) is None or was[0] != counts or now - was[1] >= RESEND
        }
        roll = making.rollup if making.rollup and _due(self.rollup, making.rollup[0], now) else None
        if not (always or going or lanes or roll or making.listed != self.listed):
            return set()
        msg["groups"] = None
        if making.listed is not None:
            out = []
            for n, entry in enumerate(making.listed):
                item = making.key(n)
                g = dict(entry)
                g.update({p: going[(item, p)][1] for p in PARTS if (item, p) in going})
                if item in lanes:
                    g["lanes"] = lanes[item]
                out.append(g)
            msg["groups"] = out
        self.parts.update({k: (d, now) for k, (d, _) in going.items()})
        self.lanes.update({item: (dict(counts), now) for item, counts in lanes.items()})
        if roll:
            msg["rollup"] = roll[1]
            self.rollup = (roll[0], now)
        return self._list_put(making, carried)

    def _list_put(self, making: Making, carried: set[str]) -> set[str]:
        """The list just put: forget the parts of an item it does not name, and the cards of each id it moved to
        another item, which are redrawn (those this message carries aside). A first list is only noted."""
        again: set[str] = set()
        if self.has_list:
            again = {i for i, item in making.where.items() if self.where.get(i) != item and i not in carried}
            for i in again:
                self.cards.pop(i, None)
        self.listed, self.where = making.listed, making.where
        self.parts = {k: v for k, v in self.parts.items() if k[0] in making.items}
        self.lanes = {k: v for k, v in self.lanes.items() if k in making.items}
        return again


def _due(was: tuple[str, float] | None, now_digest: str, now: float) -> bool:
    return was is None or was[0] != now_digest or now - was[1] >= RESEND
