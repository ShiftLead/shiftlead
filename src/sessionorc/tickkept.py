"""What the tick reads of an unmoved repo or Queue, kept (design §4.4 *What the tick reads of an unmoved repo or
Queue is kept*, TD-4486): the Queue's card index, and per repo root the entry each pull request names and what of the
repo the person already has. Each is made again when a part it was made from is another object (`is not`: a part of a
reading is replaced and never changed in place), and the last two also when the repo's name, prefixes or held ids
differ. The object is held with what was made from it, so no other takes its identity. What is returned is read,
never written. In memory alone."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from sessionorc import entryid
from sessionorc import queue as queue_mod
from sessionorc import stuck as stuck_mod

_Ids = tuple[str, tuple[str, ...], tuple[str, ...]]  # a repo's name, prefixes and held ids


def _ids(name: str) -> _Ids:
    return name, entryid.prefixes_of(name), entryid.held_of(name)


def _same(a: tuple[Any, ...], b: tuple[Any, ...]) -> bool:
    return all(x is y for x, y in zip(a, b, strict=True))


class Kept:
    def __init__(self) -> None:
        self._index: tuple[tuple[Any, ...], dict[str, tuple[str, ...]]] | None = None
        self._names: dict[str, tuple[Any, _Ids, dict[int, str]]] = {}
        self._person: dict[str, tuple[tuple[Any, Any], tuple[_Ids, frozenset[str]], tuple[set[str], set[int]]]] = {}

    def index(self, reading: Mapping[str, Any] | None) -> dict[str, tuple[str, ...]]:
        """`queue.card_index(reading)`, from the reading's parts `queue.INDEXED` names."""
        parts = tuple((reading or {}).get(k) for k in queue_mod.INDEXED)
        if self._index is None or not _same(self._index[0], parts):
            self._index = parts, queue_mod.card_index(reading)
        return self._index[1]

    def pr_entries(self, root: str, name: str, prs: Mapping[str, Any] | None) -> dict[int, str]:
        """`stuck.pr_entries(name, prs)` of the repo at `root`."""
        ids, got = _ids(name), self._names.get(root)
        if got is None or got[0] is not prs or got[1] != ids:
            got = self._names[root] = prs, ids, stuck_mod.pr_entries(name, prs)
        return got[2]

    def with_the_person(self, root: str, reading: Mapping[str, Any], names: Iterable[str]) -> tuple[set[str], set[int]]:
        """`stuck.with_the_person(reading, names)` of the repo at `root`."""
        parts = reading.get("ledger"), reading.get("boards")
        by = _ids(str(reading.get("name") or "")), frozenset(names)
        got = self._person.get(root)
        if got is None or not _same(got[0], parts) or got[1] != by:
            got = self._person[root] = parts, by, stuck_mod.with_the_person(reading, by[1])
        return got[2]

    def drop(self, root: str) -> None:
        """A repo that left the readings."""
        self._names.pop(root, None)
        self._person.pop(root, None)
