"""One function decides whether a checkout is clean and pushed (TD-3431, design §6 rule 2: unknown is work
left): `gitinfo.clean_and_pushed`, `work_left`'s yes-or-no form, which every close asks; the two words a person
reads — the Inbox's *unpushed* row and its *pushed* outcome — draw on a known count alone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sessionorc.agent import SEAT_IDLE_GRACE, HostAgent
from sessionorc.agent_common import _ended_by
from sessionorc.gitinfo import clean_and_pushed
from sessionorc.models import Session, attention_kind

# (the reading, clean and pushed, the exited record's row, the row's outcome once it ends)
TABLE = [
    ("zero", {"dirty": 0, "unpushed": 0}, True, "", "pushed"),
    ("a number unpushed", {"dirty": 0, "unpushed": 2}, False, "unpushed", ""),
    ("a number uncommitted", {"dirty": 3, "unpushed": 0}, False, "unpushed", ""),
    ("empty unpushed", {"dirty": 0, "unpushed": ""}, False, "", ""),
    ("missing unpushed", {"dirty": 0}, False, "", ""),
    ("missing dirty", {"unpushed": 0}, False, "", ""),
    ("an empty reading", {}, False, "", ""),
    ("no reading at all", None, False, "", ""),
    ("a count not a number", {"dirty": None, "unpushed": 0}, False, "", ""),
    # a known non-zero count draws the row whatever the other is; a truthy count that is not a number draws none
    ("a number uncommitted, unpushed missing", {"dirty": 3}, False, "unpushed", ""),
    ("a number unpushed, dirty not a number", {"dirty": None, "unpushed": 2}, False, "unpushed", ""),
    ("a number unpushed, dirty missing", {"unpushed": 2}, False, "unpushed", ""),
    ("a string uncommitted", {"dirty": "3", "unpushed": 0}, False, "", ""),
    ("a string unpushed", {"dirty": 0, "unpushed": "2"}, False, "", ""),
    ("a bool uncommitted", {"dirty": True, "unpushed": 0}, False, "", ""),
]
IDS = [row[0] for row in TABLE]


def _rec(git, **kw) -> Session:
    return Session(id="ao-w", name="w", kind="interactive", adapter="claude-code", dir="/w", git=git, **kw)


@pytest.mark.unit
@pytest.mark.parametrize(("what", "git", "clean", "row", "outcome"), TABLE, ids=IDS)
def test_clean_and_pushed_takes_only_known_nothing_as_clean(what, git, clean, row, outcome):
    assert clean_and_pushed(git) is clean


@pytest.mark.unit
@pytest.mark.parametrize(("what", "git", "clean", "row", "outcome"), TABLE, ids=IDS)
def test_the_unpushed_row_and_its_pushed_outcome_draw_on_a_known_count(what, git, clean, row, outcome):
    """An unknown count draws no *unpushed* row and never claims *pushed*: both are words a person reads."""
    rec = _rec(git, state="exited")
    assert attention_kind(rec) == row
    assert _ended_by(rec, "state", "unpushed") == outcome


@pytest.mark.unit
@pytest.mark.parametrize(("what", "git", "clean", "row", "outcome"), TABLE, ids=IDS)
def test_the_pages_row_reads_the_same_counts(what, git, clean, row, outcome):
    """The parity pair (`attention_kind`'s docstring): the page's card flag, which `inbox.state_kind` reads, is set
    on the same known counts, so the page draws the row exactly when the home does."""
    from shiftlead.ui.cards import view
    from shiftlead.ui.inbox import state_kind

    v = view({**_rec(git, state="exited").to_dict(), "git": git})
    assert state_kind(v) == row


@pytest.mark.unit
@pytest.mark.parametrize(("what", "git", "clean", "row", "outcome"), TABLE, ids=IDS)
def test_a_seat_whose_count_is_unknown_is_not_closed(what, git, clean, row, outcome):
    """Rule 3's seat close (`_seat_has_run`) asks the one test: a seat past its grace closes only when clean."""
    now = datetime.now(UTC)
    seat = _rec(git, seat={"trigger": "every", "after": "6h"})
    seat.set_state("idle", confidence="hook")
    seat.since = (now - SEAT_IDLE_GRACE - timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
    assert HostAgent._seat_has_run(None, seat, now) is clean  # type: ignore[arg-type]
