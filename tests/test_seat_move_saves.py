"""A scaled seat's mover and a failed fill save the side the mail lands on first, and the mover drops a kill's leftover
(design §4.10 *A move outside a send saves the side the mail lands on first*, its mover and failed-fill sub-bullets,
TD-2605, TD-2687): a save that raises after the receiving record's leaves the entry in both files, never in neither; a
copy a kill left on a record the mover reads, which another record of the seat holds in its inbox while neither `to`
nor `copies` names that record, is dropped with nothing appended or filled and `to` naming the holder; a copy a send
put on two records, a controller's copy, the seat's own mail to itself and a live extra's copy are left alone."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from conftest import park_ticks
from test_seat_policy import seats_run

from sessionorc import models
from sessionorc.agent_mail import _moved_to
from sessionorc.client import LocalClient


@pytest.fixture(autouse=True)
def _seats(request, monkeypatch):
    """The seats here are built-in tech leads' records, the one kind a switched home reads (§4.9e)."""
    if "agent" in request.fixturenames:
        seats_run(request.getfixturevalue("agent"), monkeypatch)


AGENT = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"]}
HOOK = "2026-11-11T08:00:00Z"


async def _mk(person, tmp_path, name, **kw):
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    kw.setdefault("unattended", True)
    return (await person.call("create", name=name, dir=str(d), **AGENT, **kw))["id"]


async def _seat(agent, person, tmp_path, *, own_live: bool, live_extras: int = 0):
    """A techlead seat `tl` of team beta: its own record (live or held) and its extras `tl-2`, `tl-3` in place order,
    the first `live_extras` of them live, the rest held; and an asker `w1` of team alpha."""
    seat = {"trigger": "asks"}
    own = await _mk(
        person, tmp_path, "tl", team="beta", seat=seat, supervised=True, **({} if own_live else {"held": True})
    )
    made = []
    for k in (2, 3):
        held = {} if k - 2 < live_extras else {"held": True}
        made.append(
            await _mk(
                person, tmp_path, f"tl-{k}", team="beta", seat=seat, scale={"line": "tl"}, supervised=True, **held
            )
        )
    for sid in (own, *made):
        agent.sessions[sid].git = {"dirty": 0, "unpushed": 0}
    w1 = await _mk(person, tmp_path, "w1", team="alpha")
    return own, made, w1


def _put(agent, sid: str, mid: str, *, frm: str, to: list[str], kind: str = "ask", copies: list[str] | None = None):
    """A copy of one message in `sid`'s inbox, as a send, a move or a kill between a move's saves left it."""
    e = models.MailEntry(id=mid, from_=frm, to=list(to), at=HOOK, kind=kind, text="read it?", root=mid)
    e.copies = list(copies or [])
    agent.sessions[sid].inbox.append(e)
    return e


def _sent(agent, frm: str, mid: str, to: list[str], kind: str = "ask") -> None:
    agent.sessions[frm].outbox.append(models.MailEntry(id=mid, from_=frm, to=list(to), at=HOOK, kind=kind, text="q"))


def _ids(agent, sid: str) -> list[str]:
    return [e.id for e in agent.sessions[sid].inbox]


def _to(agent, sid: str, mid: str) -> list[list[str]]:
    return [e.to for e in agent.sessions[sid].holds(mid)]


@pytest.fixture
def no_fill(agent, monkeypatch):
    """`_replay` recorded and never run: a fill the mover starts is seen, and nothing is launched."""
    calls: list[str] = []

    async def replay(s, why, **kw):
        calls.append(s.id)

    monkeypatch.setattr(agent, "_replay", replay)
    return calls


def _raise_on(agent, monkeypatch, sid: str) -> list[str]:
    """`_save` that writes as it does, recording the order, and raises at `sid`'s save — a kill between two saves."""
    saved: list[str] = []
    real = agent._save

    def save(s, *, sync=False):
        saved.append(s.id)
        if s.id == sid:
            raise OSError("killed between the saves")
        real(s, sync=sync)

    monkeypatch.setattr(agent, "_save", save)
    return saved


# -- the receiving record is saved first ----------------------------------------------------------------------------


@pytest.mark.first_shape
@pytest.mark.integration
async def test_the_movers_save_writes_the_receiving_record_first(agent, tmp_path, monkeypatch, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-1", frm=w1, to=[tl3])
        _sent(agent, w1, "m-1", [tl3])
        for sid in (own, tl3, w1):
            agent._save(agent.sessions[sid], sync=True)
        saved = _raise_on(agent, monkeypatch, tl3)
        with pytest.raises(OSError):
            await agent._seat_move(datetime.now(UTC))
        assert saved == [own, tl3], "the record it moves to, then the record it leaves"
        assert [e.id for e in agent.store.load(own).inbox] == ["m-1"]
        assert [e.id for e in agent.store.load(tl3).inbox] == ["m-1"], "in both files: a repeat, never neither"


@pytest.mark.integration
async def test_a_failed_fills_save_writes_the_own_record_first(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (tl2, _tl3), w1 = await _seat(agent, person, tmp_path, own_live=True)
        _put(agent, tl2, "m-1", frm=w1, to=[tl2])
        _put(agent, tl2, "m-2", frm=w1, to=[tl2], kind="note")
        for sid in (own, tl2):
            agent._save(agent.sessions[sid], sync=True)
        saved = _raise_on(agent, monkeypatch, tl2)
        with pytest.raises(OSError):
            agent._send_fill_failed(agent.sessions[tl2], own)
        assert saved == [own, tl2], "the seat's own record, holding the mail, before the extra it leaves"
        assert [e.id for e in agent.store.load(own).inbox] == ["m-1", "m-2"]
        assert [e.id for e in agent.store.load(tl2).inbox] == ["m-1", "m-2"]


@pytest.mark.integration
async def test_a_failed_fill_appends_nothing_the_own_record_already_holds(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (tl2, _tl3), w1 = await _seat(agent, person, tmp_path, own_live=True)
        _put(agent, tl2, "m-1", frm=w1, to=[tl2])
        _put(agent, own, "m-1", frm=w1, to=[tl2])  # a run killed before this one saved the own record
        agent._send_fill_failed(agent.sessions[tl2], own)
        assert _ids(agent, own) == ["m-1"] and not _ids(agent, tl2)
        assert _to(agent, own, "m-1") == [[own]]


# -- the leftover rule ----------------------------------------------------------------------------------------------


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_killed_moves_leftover_on_a_held_extra_is_dropped_and_nothing_filled(agent, tmp_path, no_fill):
    """Both saves landed, the mark did not: the held extra and the own record hold one unread ask, each `to` naming
    the extra. The tick drops the extra's copy, appends nothing, fills nothing, and `to` names the own record."""
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-1", frm=w1, to=[tl3])
        _put(agent, own, "m-1", frm=w1, to=[tl3])
        _sent(agent, w1, "m-1", [tl3])
        await agent._seat_move(datetime.now(UTC))
        assert not _ids(agent, tl3) and _ids(agent, own) == ["m-1"], "dropped, nothing appended"
        assert no_fill == [] and not agent._send_filling, "nothing filled"
        assert _to(agent, own, "m-1") == [[own]] and _to(agent, w1, "m-1") == [[own]]
        assert [e.id for e in agent.store.load(tl3).inbox] == [], "the record it read is saved"


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_failed_fills_leftover_note_on_a_held_extra_goes_as_an_ask_does(agent, tmp_path, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (tl2, _tl3), w1 = await _seat(agent, person, tmp_path, own_live=True)
        agent.sessions[own].set_state("working", confidence="hook")
        agent.sessions[own].hook_seen_at = HOOK
        _put(agent, tl2, "m-n", frm=w1, to=[tl2], kind="note")
        _put(agent, own, "m-n", frm=w1, to=[tl2], kind="note")
        _sent(agent, w1, "m-n", [tl2], kind="note")
        await agent._seat_move(datetime.now(UTC))
        assert not _ids(agent, tl2) and _ids(agent, own) == ["m-n"]
        assert no_fill == [] and not agent._send_filling
        assert _to(agent, own, "m-n") == [[own]] and _to(agent, w1, "m-n") == [[own]]


@pytest.mark.integration
async def test_a_live_extras_copy_is_left_alone(agent, tmp_path, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (tl2, _tl3), w1 = await _seat(agent, person, tmp_path, own_live=False, live_extras=1)
        agent.sessions[tl2].set_state("working", confidence="hook")
        agent.sessions[tl2].hook_seen_at = HOOK
        _put(agent, tl2, "m-1", frm=w1, to=[tl2], kind="note")
        _put(agent, own, "m-1", frm=w1, to=[tl2], kind="note")
        await agent._seat_move(datetime.now(UTC))
        assert _ids(agent, tl2) == ["m-1"] and _ids(agent, own) == ["m-1"], "a live record reads its own mail"


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_seat_whose_records_hold_different_ids_is_moved_as_today(agent, tmp_path, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-a", frm=w1, to=[tl3])
        _put(agent, own, "m-b", frm=w1, to=[own])
        _sent(agent, w1, "m-a", [tl3])
        await agent._seat_move(datetime.now(UTC))
        assert not _ids(agent, tl3) and _ids(agent, own) == ["m-b", "m-a"]
        assert _to(agent, w1, "m-a") == [[own]] and no_fill == []


@pytest.mark.integration
async def test_a_send_naming_the_own_record_and_an_extra_keeps_its_copy_on_each(agent, tmp_path, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-1", frm=w1, to=[own, tl3], kind="note")
        _put(agent, own, "m-1", frm=w1, to=[own, tl3], kind="note")
        await agent._seat_move(datetime.now(UTC))
        assert _ids(agent, tl3) == ["m-1"] and _ids(agent, own) == ["m-1"]
        assert _to(agent, own, "m-1") == [[own, tl3]]


@pytest.mark.integration
async def test_the_own_records_ask_in_a_held_extras_inbox_is_left_alone(agent, tmp_path, no_fill):
    """Mail one record of a seat sends another sits in the sender's outbox and the addressee's inbox: never a
    leftover, and the seat's own mail to itself is never moved."""
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), _w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-o", frm=own, to=[tl3])
        _sent(agent, own, "m-o", [tl3])
        await agent._seat_move(datetime.now(UTC))
        assert _ids(agent, tl3) == ["m-o"] and not _ids(agent, own)
        assert [e.id for e in agent.sessions[own].outbox] == ["m-o"]


@pytest.mark.integration
async def test_a_controllers_copy_named_in_copies_is_left_alone(agent, tmp_path, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-c", frm=w1, to=[tl3], kind="note", copies=[own])
        _put(agent, own, "m-c", frm=w1, to=[tl3], kind="note", copies=[own])
        await agent._seat_move(datetime.now(UTC))
        assert _ids(agent, tl3) == ["m-c"] and _ids(agent, own) == ["m-c"]


# -- the mark of `to` -----------------------------------------------------------------------------------------------


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_move_whose_to_no_longer_names_its_record_adds_the_target_and_drops_the_seat_records_without_it(
    agent, tmp_path, no_fill
):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-1", frm=w1, to=["ao-other", tl2])  # a kill cut a mark short: `to` names tl2
        _sent(agent, w1, "m-1", ["ao-other", tl2])
        await agent._seat_move(datetime.now(UTC))
        assert _ids(agent, own) == ["m-1"] and not _ids(agent, tl3)
        assert _to(agent, own, "m-1") == [["ao-other", own]] and _to(agent, w1, "m-1") == [["ao-other", own]]


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_move_to_a_record_already_holding_the_id_appends_nothing(agent, tmp_path, no_fill):
    await park_ticks(agent)
    async with LocalClient() as person:
        own, (_tl2, tl3), w1 = await _seat(agent, person, tmp_path, own_live=False)
        _put(agent, tl3, "m-1", frm=w1, to=[own, tl3])
        _put(agent, own, "m-1", frm=w1, to=[own, tl3])
        await agent._seat_move(datetime.now(UTC))
        assert _ids(agent, own) == ["m-1"] and not _ids(agent, tl3)
        assert _to(agent, own, "m-1") == [[own]], "named once"


def _rec(sid: str, held: list[str]) -> models.Session:
    s = models.Session(id=sid, name=sid, kind="claude", adapter="claude-code", dir=f"/{sid}")
    s.inbox = [models.MailEntry(id=m, from_="ao-w", to=[], at=HOOK, kind="ask", text="q") for m in held]
    return s


@pytest.mark.unit
def test_moved_to_replaces_the_record_left_and_keeps_every_other_name_once():
    own, e2, e3 = _rec("ao-tl", ["m"]), _rec("ao-tl-2", []), _rec("ao-tl-3", ["m"])
    records = {r.id: r for r in (own, e2, e3)}
    e = models.MailEntry(id="m", from_="ao-w", to=["ao-x", "ao-tl-2", "ao-tl-3"], at=HOOK, kind="ask", text="q")
    assert _moved_to(records, [own, e2, e3], e, e2, own) == ["ao-x", "ao-tl", "ao-tl-3"]
    e.to = ["ao-tl", "ao-tl-2"]
    assert _moved_to(records, [own, e2, e3], e, e2, own) == ["ao-tl"]
    e.to = ["ao-x", "ao-tl-2"]  # names neither the record left nor the target: e2 holds nothing, e3 still does
    assert _moved_to(records, [own, e2, e3], e, _rec("ao-tl-4", []), own) == ["ao-x", "ao-tl"]
    e.to = ["ao-tl-3"]
    assert _moved_to(records, [own, e2, e3], e, e2, own) == ["ao-tl-3", "ao-tl"], "e3 still holds it: kept"
