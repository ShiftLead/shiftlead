"""The markup of the Queue's sent cards, kept by what it was drawn from (design §4.5 screen 12 *The Queue's own time*
item 5, TD-4841, built by TD-4846). A sent card, or a grouped step's item, is gathered into one value
(`queue.CardDrawing`), digested here with what every card of a load shares (`shared`), and drawn only where no markup is
kept under the digest. Nothing marks a piece stale: a changed card has another digest. Kept in the pages' process and
in memory only, `LIMIT` bytes at most, the longest unused going first; each load draws one of the kept pieces it sends
again and drops everything where that differs."""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import PurePath
from typing import Any

from markupsafe import Markup

from sessionorc import entryid, hosts
from shiftlead.ui import uiconf
from shiftlead.ui.common import part_etag, templates
from shiftlead.ui.queue import Painter, draw_card
from shiftlead.ui.ticket import kept_drawn, step_of

log = logging.getLogger("uvicorn.error")  # the logger uvicorn already shows on the console

LIMIT = 8 * 1024 * 1024  # of markup; every open card drawn (`open=up_next`) is some 3 MB

# The words left out of a digest, by a list of its own and never by `rows.CLOCK_KEYS`: each is drawn in the clock's own
# elements alone (`common.CLOCK_WORDS`), which the page's tick writes. A test changes each, alone, in every kind of
# row a card draws. Whether one is there stays in the digest, since a template may draw it or not by that.
CLOCKED = frozenset({"age", "left", "owed_age", "owed_replied_age", "outcome_age", "replied_age"})


def _clockless(x: Any) -> Any:
    """`x` with each `CLOCKED` word, at every depth, as whether it is there."""
    if isinstance(x, Mapping):
        # a `Painter` is how a piece is drawn and no part of what from
        return {k: bool(v) if k in CLOCKED else _clockless(v) for k, v in x.items() if not isinstance(v, Painter)}
    if isinstance(x, list | tuple):
        return [_clockless(v) for v in x]
    return x


def _plain(x: Any) -> Any:
    if isinstance(x, date | datetime):
        return x.isoformat()
    if isinstance(x, set | frozenset):
        return sorted(x)
    if isinstance(x, PurePath):
        return str(x)
    # never `repr`: an address in it would draw every time, and a reused one would keep an old card
    raise TypeError(f"{type(x).__name__} has no form to digest")


def digest(value: Any) -> str:
    text = json.dumps(_clockless(value), default=_plain, separators=(",", ":"))
    return hashlib.blake2b(text.encode(), digest_size=16).hexdigest()


def shared(origin: str, choices: Any, settings: int) -> str:
    """The digest of what every card of a load is drawn with beside its own value: the address its links are drawn
    against, the boards a row may be put on, the settings' writes, the known repos' prefixes, this host and the
    checkouts of its repos registry (`common.checkout_of`), and **today's date on the host**, by which a time of day
    gains its weekday and a due date its count."""
    h = hosts.local_host()
    return digest(
        [
            origin,
            choices,
            settings,
            uiconf.had_read(),
            entryid.named_repos(),
            entryid.only_repo(),
            [h.name, h.vscode_host, h.local],
            h.repos(),
            datetime.now().astimezone().date(),
        ]
    )


@dataclass
class _Piece:
    markup: Markup
    size: int
    checked: int  # when it was drawn or last checked, by the store's own count


class Store:
    """The kept markup, shared by every load and every re-read, on any thread."""

    def __init__(self, limit: int = LIMIT) -> None:
        self.limit = limit
        self.size = 0
        self._pieces: OrderedDict[str, _Piece] = OrderedDict()  # the longest unused first
        self._lock = threading.Lock()
        self._count = itertools.count()

    def __len__(self) -> int:
        return len(self._pieces)

    def get(self, key: str) -> tuple[Markup, int] | None:
        """The markup kept under `key` and when it was drawn or checked, now the last used."""
        with self._lock:
            if (piece := self._pieces.get(key)) is None:
                return None
            self._pieces.move_to_end(key)
            return piece.markup, piece.checked

    def put(self, key: str, markup: Markup) -> None:
        size = len(markup.encode())
        with self._lock:
            if old := self._pieces.pop(key, None):
                self.size -= old.size
            if size > self.limit:
                return
            self._pieces[key] = _Piece(markup, size, next(self._count))
            self.size += size
            while self.size > self.limit:
                self.size -= self._pieces.popitem(last=False)[1].size

    def checked(self, key: str) -> None:
        with self._lock:
            if piece := self._pieces.get(key):
                piece.checked = next(self._count)

    def clear(self) -> None:
        with self._lock:
            self._pieces.clear()
            self.size = 0


@dataclass
class _Sent:
    """A piece a load sends from the store."""

    checked: int
    key: str
    name: str
    draw: Callable[[], Markup]
    into: dict[str, Any]  # its `markup` is what is sent


class Load:
    """One load's pieces: each looked up, and drawn where not kept; then one of the kept ones checked."""

    def __init__(self, store: Store, shared_: str) -> None:
        self.store, self.shared = store, shared_
        self._kept: list[_Sent] = []

    def piece(self, into: dict[str, Any], name: str, value: Any, draw: Callable[[], Markup]) -> None:
        """`into["markup"]`: the markup of `value`, kept or drawn by `draw`, which reads `value` alone."""
        try:
            key = digest([self.shared, value])
        except (TypeError, ValueError):
            log.warning("the Queue's %s could not be digested and is drawn unkept", name, exc_info=True)
            into["markup"] = draw()
            return
        if got := self.store.get(key):
            into["markup"] = got[0]
            self._kept.append(_Sent(got[1], key, name, draw, into))
            return
        into["markup"] = markup = draw()
        self.store.put(key, markup)

    def check(self) -> None:
        """The kept piece drawn or checked longest ago is drawn again (some 4 ms for a card). Where it differs by
        more than its clock words, the fresh one is sent, everything kept is dropped and the log names it."""
        if not self._kept:
            return
        p = min(self._kept, key=lambda s: s.checked)
        fresh = p.draw()
        if part_etag(fresh.encode()) == part_etag(p.into["markup"].encode()):
            self.store.checked(p.key)
            return
        log.warning("the Queue's kept %s differs from a fresh drawing of it; everything kept is dropped", p.name)
        p.into["markup"] = fresh
        self.store.clear()


def _card(tk: Any, load: Load, c: dict[str, Any]) -> None:
    drawing = c.pop("later")
    value = drawing.gather(c)

    def draw() -> Markup:
        return tk.ticket(drawing.finish(value))

    load.piece(c, f"card {c.get('id')}", ["card", value], draw)


def _line(tk: Any, load: Load, x: dict[str, Any]) -> None:
    """A grouped step's item, `{c, m}`."""
    c = x["c"]
    drawing = c.pop("later")
    value = drawing.gather(c)

    def draw() -> Markup:
        drawn = drawing.finish(value)
        return tk.step_line({"c": drawn, "m": step_of(drawn)})

    load.piece(x, f"card {c.get('id')}, item {x['m'].get('item')}", ["step", value], draw)


def draw_sent(view: dict[str, Any], load: Load) -> None:
    """The second step of what a Queue view sends (`queue.draw_view`'s), each card's and grouped step's item's markup
    kept: `card["markup"]` on every sent card, `view["kept_drawn"]` for the kept cards (`ticket.kept_drawn`) with each
    line's `markup`; and the sent completed lines."""
    tk = templates.get_template("queue_ticket.html").module
    for group in ("in_progress", "waiting", "up_next", "loose"):
        for c in view.get(group) or ():
            _card(tk, load, c)
    view["kept_drawn"] = kept_drawn(view.get("kept") or ())
    for d in view["kept_drawn"]:
        if "steps" in d:
            for x in d["steps"]["lines"]:
                _line(tk, load, x)
        else:
            _card(tk, load, d["card"])
    load.check()
    done = view.get("completed") or {}
    for ln in done["sent"] if done.get("sent") is not None else done.get("lines") or ():
        draw_card(ln)
