"""The Queue's lists as the page sends them (design §4.5 *Page loads*: *A stub leaves out what its id says*,
TD-4343): the one writer of a card's stub (`queue.up_next_stub`), a completed line's (`queue.line_stub`), an entry in a
card's data (`ticket.entry_data`) and Up next's and Waiting's orders. Those functions give the full shape, for the
server's own readers; a field at its usual value is left out here, and `app.js`'s readers (`AO.qPast`, `AO.qLinePast`,
`AO.qEntries`) put it back."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from jinja2.utils import htmlsafe_json_dumps
from markupsafe import Markup


def _repo_of(ref: str) -> str | None:
    """An id's own repo, what stands before its `#`; None where it has none, so nothing is its usual value."""
    repo, hash_, _ = ref.partition("#")
    return repo if hash_ else None


def _card(stub: Mapping[str, Any]) -> dict[str, Any]:
    usual = {
        "ids": [stub["id"]],
        "repos": [_repo_of(stub["id"])],
        "status": "ready",
        "done": [],
        "msgs": [],
        "keys": [],
        "director": False,
    }
    return {k: v for k, v in stub.items() if k not in usual or v != usual[k]}


def _line(stub: Mapping[str, Any]) -> dict[str, Any]:
    ids = stub["ids"]
    usual = {"n": 1, "repos": [_repo_of(ids[0]) if ids else None]}
    return {k: v for k, v in stub.items() if k not in usual or v != usual[k]}


def _entry(e: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in e.items() if k != "s" or v != e["q"]}


_SHAPES: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {"card": _card, "line": _line, "entry": _entry}


def sent(items: Sequence[Any], shape: str = "") -> Markup:
    """`items` as JSON for a single-quoted attribute: no space after a comma or a colon, keys sorted and escaped as
    `tojson` does both. `shape` (`card`, `line`, `entry`) leaves out each item's usual values; none, as an order."""
    short = _SHAPES.get(shape)
    out = [short(x) for x in items] if short else list(items)
    return htmlsafe_json_dumps(out, separators=(",", ":"), sort_keys=True)
