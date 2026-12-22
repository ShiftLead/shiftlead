"""One reading's memo (design §6 *A reserve is the account's*, *The profiles on an account*; TD-3125).

A reader that asks every adapter about every profile — the `gate` RPC's `_gate_accounts` — would otherwise make each
adapter parse `logins.yml` and `profiles.yml` again for each question, profiles × adapters parses on the loop. Inside
`one_reading()` a reader of those files (`logins.load`, `shiftlead.profiles.load`) keeps what it read in `memo()` and
answers the rest of the reading from it; outside one, `memo()` is None and every call reads the files as before. The
memo lives in a context variable, so it is the one reading's and never another task's; what it hands out is read,
never changed. A web page's rows' build is one reading too (TD-3372): it awaits, and its threads (`asyncio.to_thread`
copies the context) share its memo, so two of them may each make a value and the last kept stands.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

_MEMO: ContextVar[dict[Any, Any] | None] = ContextVar("sessionorc_reading_memo", default=None)


@contextmanager
def one_reading() -> Iterator[dict[Any, Any]]:
    """A memo for the reading inside; nested, the outer reading's memo is kept."""
    held = _MEMO.get()
    if held is not None:
        yield held
        return
    memo: dict[Any, Any] = {}
    token = _MEMO.set(memo)
    try:
        yield memo
    finally:
        _MEMO.reset(token)


def memo() -> dict[Any, Any] | None:
    """The current reading's memo, or None outside one."""
    return _MEMO.get()


def once[T](key: Any, make: Callable[[], T]) -> T:
    """`make()`, kept in the current reading's memo under `key` and answered from it for the rest of the reading
    (TD-3372); outside a reading, `make()` each time. A `make` that raises keeps nothing."""
    memo = _MEMO.get()
    if memo is None:
        return make()
    if key not in memo:
        memo[key] = make()
    return memo[key]


def once_of[T](key: Any, of: tuple[Any, ...], make: Callable[[], T]) -> T:
    """`once` for an index made over objects (TD-3410): kept under `key` and the identity of each of `of`, with the
    objects themselves, so an identity is never another object's while the reading lives. What it hands out is read,
    never written, and the objects are not changed while the reading lasts. Outside a reading, `make()` each time."""
    return once(("of", key, *map(id, of)), lambda: (of, make()))[1]


def resolved(path: Any) -> Path:
    """`path` resolved, once per reading: a build asks for the same few checkouts of every record and row."""
    return once(("reading.resolved", str(path)), lambda: Path(str(path)).resolve())
