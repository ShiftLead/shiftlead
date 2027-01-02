"""An extra seat answers for its seat (design §4.9 *A scaled seat holds its review stage*, TD-1547): a record
carrying `seat` whose `scale.line` names a seat is read as that seat wherever a reader is matched by name."""

from __future__ import annotations

import pytest

from sessionorc import held
from sessionorc.models import Session

SEAT, EXTRA = "ao-x-techlead-ao-1", "ao-x-techlead-ao-1-2"


def _seat(sid: str, name: str, scale: dict | None = None) -> Session:
    s = Session(id=sid, name=name, kind="agent", adapter="shell", dir="", seat={"trigger": "asks"})
    s.scale = scale
    return s


GRAPH = [_seat(SEAT, "techlead-ao-1"), _seat(EXTRA, "techlead-ao-1-2", {"line": "techlead-ao-1"})]


@pytest.mark.unit
def test_extras_of_maps_an_extra_seat_to_its_seat_and_nothing_else():
    worker_extra = Session(id="ao-x-grind-3", name="grind-3", kind="agent", adapter="shell", dir="")
    worker_extra.scale = {"line": "grind"}  # a worker line's extra carries no `seat`: rule 14's, no reader
    plain = _seat("ao-x-fc-ao-1", "fc-ao-1")
    assert held.extras_of([*GRAPH, worker_extra, plain]) == {EXTRA: SEAT}
    assert held.as_seat(f"{EXTRA}@laptop", {EXTRA: SEAT}) == SEAT
    assert held.as_seat("ao-x-other", {EXTRA: SEAT}) == "ao-x-other"
    # the host is kept where the address is read whole
    assert held.seat_address(f"{EXTRA}@laptop", {EXTRA: SEAT}) == f"{SEAT}@laptop"
    assert held.seat_address(EXTRA, {EXTRA: SEAT}) == SEAT
    assert held.seat_address("ao-x-other@laptop", {EXTRA: SEAT}) == "ao-x-other@laptop"
