"""TD-4959, design §4.5 *The Sessions page's own time* (*What `groups` keeps*): a Repo facet keeps what it makes from
the reading alone for as long as that reading is held, never what reads the clock, and no card's view is kept."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from shiftlead.ui import org
from shiftlead.ui.cards import view

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


def _reading(high: int = 2, closed: str = "TD-1") -> dict:
    """A repo reading as the home sends it, a new object at every call."""
    return {
        "name": "r",
        "at": NOW.isoformat(),
        "ledger": {
            "entries": [{"id": "TD-9", "title": "t", "blocked_by": [], "kind": "build", "pickable": "yes"}],
            "by_priority": {"high": high},
            "by_kind": {"pickable": 1},
            "windows": {"day": {"opened": 1, "closed": 1}},
        },
        "completed": [{"id": closed, "title": "done", "closed": (NOW - timedelta(hours=1)).isoformat()}],
    }


def _priority(facet: dict) -> dict:
    return {b["key"]: b["n"] for b in facet["ledger"]["priority"]}


@pytest.fixture
def made(monkeypatch) -> list[str]:
    """Each time the entries' hovers and the closed rows' instants are made."""
    calls: list[str] = []

    def counting(name: str):
        real = getattr(org, name)

        def count(arg):
            calls.append(name)
            return real(arg)

        return count

    for name in ("held_titles", "instant"):
        monkeypatch.setattr(org, name, counting(name))
    return calls


@pytest.mark.unit
def test_a_held_reading_is_read_once_and_a_moved_one_again(made):
    r = _reading()
    first = org.repo_facet(r, NOW)
    assert org.repo_facet(r, NOW) == first
    assert sorted(made) == ["held_titles", "instant"]
    # the repo moves: a new reading takes the held one's place, and the facet is made again from it
    moved = org.repo_facet(_reading(high=3, closed="TD-2"), NOW)
    assert _priority(first) == {"high": 2} and _priority(moved) == {"high": 3}
    assert first["ledger"]["closed_titles"]["day"] == "TD-1 done"
    assert moved["ledger"]["closed_titles"]["day"] == "TD-2 done"
    assert sorted(made) == ["held_titles", "held_titles", "instant", "instant"]


@pytest.mark.unit
def test_what_reads_the_clock_is_not_kept():
    r = _reading()
    today, later = org.repo_facet(r, NOW), org.repo_facet(r, NOW + timedelta(days=2))
    assert today["ledger"]["closed_titles"] == {"day": "TD-1 done", "week": "TD-1 done", "month": "TD-1 done"}
    assert later["ledger"]["closed_titles"] == {"day": "", "week": "TD-1 done", "month": "TD-1 done"}
    assert today["read"] != later["read"]


@pytest.mark.unit
def test_a_moved_records_card_is_made_again():
    s = {"id": "ao-1", "name": "one", "state": "working", "adapter": "shell"}
    assert view(s, [s])["state_label"] == "working"
    s["state"] = "idle"
    assert view(s, [s])["state_label"] == "idle"
