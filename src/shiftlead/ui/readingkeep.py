"""What a Repo facet makes from a repo reading alone, kept from one draw to the next (design §4.5 *The Sessions
page's own time* item 3; TD-4959).

A reading is replaced when it moves and is never written (§4.4 *The rows a page draws*), so what is made from one of its
objects stands for as long as that object is the one held. Nothing that reads the clock is kept here. What is handed
out is shared by every draw: read it, never write it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# (what is made, the repo's name) → the object it was made from, and what was made. One slot a repo, so a reading that
# has gone is let go at the next draw of its repo. Two threads may make one value at once: each is right.
_KEPT: dict[tuple[str, str], tuple[object, Any]] = {}


def made_of[T](what: str, repo: str, of: object, make: Callable[[], T]) -> T:
    """`make()`, kept under `what` and `repo` while `of` is the very object it was made from."""
    got = _KEPT.get((what, repo))
    if got is None or got[0] is not of:
        got = _KEPT[what, repo] = (of, make())
    return got[1]
