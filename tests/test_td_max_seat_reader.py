"""An extra seat answers for its seat (design §4.9 *A scaled seat holds its review stage*, TD-1547): a record
carrying `seat` whose `scale.line` names a seat is read as that seat wherever a reader is matched by name — the
read of a held PR (`pr_reads`, which `ao pr held` walks, and a chain link's `addressed`)."""

from __future__ import annotations

import pytest
from test_review import _no_gh, _own  # noqa: F401 — the fixture, by name

from sessionorc import held
from sessionorc.client import AgentError, LocalClient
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
    # the host is kept where the address is read whole (`pr_reads`)
    assert held.seat_address(f"{EXTRA}@laptop", {EXTRA: SEAT}) == f"{SEAT}@laptop"
    assert held.seat_address(EXTRA, {EXTRA: SEAT}) == SEAT
    assert held.seat_address("ao-x-other@laptop", {EXTRA: SEAT}) == "ao-x-other@laptop"


@pytest.mark.integration
async def test_pr_reads_names_an_extras_ask_as_its_seats_and_lets_either_read_it(agent, tmp_path):
    """`pr_reads` gives each addressee as its seat, so `ao pr held`'s walk matches an ask an extra holds to the
    seat's link, and the seat's own record and its extra may each read the author's reads."""
    async with LocalClient() as person:

        async def mk(n: str, **kw):
            params = {"name": n, "dir": _own(tmp_path, n), "adapter": "agentshell", "argv": ["bash", "--norc"], **kw}
            return (await person.call("create", **params))["id"]

        w = await mk("w", team="t", unattended=True, review={"reader": "techlead"})
        tl = await mk("tl", team="t", unattended=True)
        extra = await mk("tl-2", team="t", unattended=True, seat={"trigger": "asks"}, scale={"line": "tl"})
        stranger = await mk("o", team="t", unattended=True)
        async with (
            LocalClient(caller=w) as wc,
            LocalClient(caller=tl) as tc,
            LocalClient(caller=extra) as xc,
            LocalClient(caller=stranger) as oc,
        ):
            asked = (await wc.call("msg", to=extra, text="#12: the core", kind="ask", pr=12))["entry"]
            await xc.call("msg", reply_to=asked["id"], kind="reply", text="merged #12", verdict="merged")
            got = await wc.call("pr_reads", id=w, pr=12)
            assert [(a["to"], a["verdict"]) for a in got["asks"]] == [([tl], "merged")]
            assert (await tc.call("pr_reads", id=w, pr=12)) == got, "the seat reads its extra's ask"
            assert (await xc.call("pr_reads", id=w, pr=12)) == got
            with pytest.raises(AgentError, match="cannot read .* reads of PR #12"):
                await oc.call("pr_reads", id=w, pr=12)
        for sid in (w, tl, extra, stranger):
            await person.call("kill", id=sid)
