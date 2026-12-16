"""The readings' counts (design §4.4 *The rows a page draws*: *It is never behind a press*, TD-3217).

The home counts each repo's reading: `n`, moved each time the reading is replaced, and when what the `repos` view
lays over it (a press's mark, a team's balance mark) moves. It is carried by the `repos` event and RPC (the view's
`n`), named by the `queue` reading for each reading it was derived from, and carried by every answer to a call that
is not a read (`counts`), so a page that re-reads after a press can wait for rows made from readings at or past it.

The counts of one process are one serial, begun at the start's milliseconds: a restart's counts are past every count
the last process gave, so a page that holds an old one is never held back by the new process."""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from typing import Any


class Counted(dict[str, Any]):
    """The repo readings by root, each replacement moving its `n` (`self.n`, by root). A root removed keeps a moved
    `n`, so a count that names it is still answered."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.n: dict[str, int] = {}
        self._serial = time.time_ns() // 1_000_000
        for root in self:
            self.bump(root)

    def bump(self, root: str) -> int:
        """Move `root`'s count: its reading, or what is laid over it, changed."""
        self._serial += 1
        self.n[str(root)] = self._serial
        return self._serial

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        self.bump(key)

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        self.bump(key)

    _MISSING = object()

    def pop(self, key: str, default: Any = _MISSING) -> Any:  # type: ignore[override]
        if key in self:
            got = super().pop(key)
            self.bump(key)
            return got
        if default is Counted._MISSING:
            raise KeyError(key)
        return default

    def update(self, *args: Any, **kw: Any) -> None:  # type: ignore[override]
        for k, v in dict(*args, **kw).items():
            self[k] = v

    def setdefault(self, key: str, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self[key]

    def clear(self) -> None:
        for k in list(self):
            del self[k]


def at_or_past(have: Mapping[str, Any] | None, want: Mapping[str, Any] | None) -> bool:
    """Whether readings counted `have` are at or past `want` (both `{n: {root: n}, rev, rank}`): every count `want`
    names that `have` also names is reached. A count `have` does not name holds nothing back (a repo the rows hold
    nothing of draws nothing back), and neither does a `want` that names none: one held after a restart."""
    if not want:
        return True
    if not have:
        return False
    hn, wn = have.get("n") or {}, want.get("n") or {}
    for root, n in wn.items():
        if root in hn and _num(hn[root]) < _num(n):
            return False
    for k in ("rev", "rank"):
        if want.get(k) is not None and have.get(k) is not None and _num(have[k]) < _num(want[k]):
            return False
    return True


def _num(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def of(n: Mapping[str, int], roots: Iterable[str] | None = None) -> dict[str, int]:
    """The counts of `roots` (every root, with none)."""
    return {r: v for r, v in n.items() if roots is None or r in roots}
