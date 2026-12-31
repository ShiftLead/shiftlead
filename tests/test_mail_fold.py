"""Design §4.10 *What survives a restart and a dropped link*, its send bullet (TD-2592, built by TD-2541): a session's
send repeated within `SEND_KEY_SECONDS` lands once, matched by its content (`fp`) on an entry of its own outbox that
is not closed, and answered as the first with `repeat`; `again` sends it anyway, a person's send never folds, and a
refused send is never remembered. The send's writes run in the design's order — the addressees, the person inbox,
the marks and closes, the sender's outbox copy last — and so do the three roads that move a question, so a process
killed at any save leaves a retry that lands, is refused by the person's open copy, or folds onto mail that landed;
never one folded over mail that never landed, and never a question in neither place."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks
from test_handed_entry import _registry
from test_seat_policy import seats_run

from sessionorc import store as store_mod
from sessionorc.agent_common import RpcError
from sessionorc.agent_mail import send_fp
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON
from sessionorc.store import PersonInboxStore, SessionStore
from shiftlead import cli


@pytest.fixture(autouse=True)
def _seats(request, monkeypatch):
    """The seats here are built-in tech leads' records, the one kind a switched home reads (§4.9e)."""
    if "agent" in request.fixturenames:
        seats_run(request.getfixturevalue("agent"), monkeypatch)


INBOX = "person_inbox.json"


class Killed(BaseException):
    """The process ends at this write: nothing after it runs, and no `except Exception` sees it."""


def _kill(monkeypatch, when, *, after: bool = False) -> None:
    """End the process at the first store write `when(name, text)` picks: before it, or just after it lands."""
    real = store_mod._atomic_write

    def write(path, text, *, mode=None, sync=False):
        if when(Path(path).name, text):
            if after:
                real(path, text, mode=mode, sync=sync)
            monkeypatch.setattr(store_mod, "_atomic_write", real)  # one kill
            raise Killed
        real(path, text, mode=mode, sync=sync)

    monkeypatch.setattr(store_mod, "_atomic_write", write)


def _file(sid: str):
    return lambda name, text: name == f"{sid}.json"


def _outbox_grows(sid: str, agent):
    """The sender's write that adds its outbox copy: the last write of a send or a move."""
    k = len(agent.sessions[sid].outbox)
    return lambda name, text: name == f"{sid}.json" and len(json.loads(text).get("outbox") or []) > k


def _restart(agent) -> None:
    """What a new home process reads: every record and the person inbox as they are on disk."""
    agent.sessions.clear()
    agent.sessions.update(SessionStore().load_all())
    agent.person_inbox[:] = PersonInboxStore().load()


async def _mk(person, tmp_path, n: str, **kw) -> str:
    d = tmp_path / n
    d.mkdir(exist_ok=True)
    kw.setdefault("unattended", True)
    kw.setdefault("team", "beta")
    got = await person.call("create", name=n, dir=str(d), adapter="agentshell", argv=["bash", "--norc"], **kw)
    return got["id"]


def _holds(agent, sid: str, text: str) -> int:
    return sum(1 for e in agent.sessions[sid].inbox if e.text == text)


def _at_person(agent, text: str) -> list:
    return [e for e in agent.person_inbox if e.text == text]


def _copies(agent, mid: str) -> list:
    return [e for r in agent.sessions.values() for e in r.holds(mid)] + [e for e in agent.person_inbox if e.id == mid]


def _limited(agent, sid: str) -> None:
    agent.sessions[sid].state, agent.sessions[sid].limited_reset = "limited", None


async def _team(person, tmp_path):
    tl = await _mk(person, tmp_path, "tl", builtin="techlead", seat={"trigger": "asks", "tags": True})
    rv = await _mk(person, tmp_path, "rv", builtin="techlead", seat={"trigger": "asks"})
    w = await _mk(person, tmp_path, "w")
    return tl, rv, w


# --- the content -------------------------------------------------------------------------------------------------


BASE = {"text": "is this right?", "to": ["ao-b"], "kind": "ask", "about": "TD-9"}


@pytest.mark.unit
@pytest.mark.parametrize(
    "change",
    [
        {"reply_to": "m-1"},
        {"for_": "m-1", "outcome": "done"},
        {"text": "is this wrong?"},
        {"team": "beta", "to": None},
        {"verdict": "pass"},
        {"outcome": "blocked"},
        {"to": ["ao-c"]},
        {"kind": "note"},
        {"bound": 60.0},
        {"lift": ["Go"]},
        {"form": 0},
    ],
)
def test_any_argument_that_changes_what_the_send_means_makes_another_fp(change):
    assert send_fp({**BASE, **change}) != send_fp(BASE)


@pytest.mark.unit
def test_the_fp_is_the_canonical_json_of_what_was_given():
    assert send_fp(BASE) == send_fp(dict(reversed(list(BASE.items()))))
    assert send_fp({**BASE, "pr": None, "subject": None}) == send_fp(BASE), "a parameter left unset is not part of it"


# --- the fold ------------------------------------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["note", "ask", "reply"])
async def test_the_same_send_twice_lands_once_and_again_after_a_restart(agent, tmp_path, kind):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    to, reply_to, text = b, None, f"the {kind}"
    if kind == "reply":
        async with LocalClient(caller=b) as cb:
            reply_to = (await cb.call("msg", to=a, text="is it done?", kind="ask"))["entry"]["id"]
        to = None
    async with LocalClient(caller=a) as ca:
        first = await ca.call("msg", to=to, text=text, kind=kind, reply_to=reply_to)
        again = await ca.call("msg", to=to, text=text, kind=kind, reply_to=reply_to)
    assert not first.get("repeat") and again["repeat"] is True
    assert again["entry"] == first["entry"] and again["delivered"] == first["delivered"] == [b]
    assert again["copies"] == first["copies"] and set(again["read_when"]) == {b}
    assert _holds(agent, b, text) == 1
    _restart(agent)
    async with LocalClient(caller=a) as ca:
        after = await ca.call("msg", to=to, text=text, kind=kind, reply_to=reply_to)
    assert after["repeat"] is True and after["entry"]["id"] == first["entry"]["id"]
    assert _holds(agent, b, text) == 1 and [e.fp for e in agent.sessions[b].inbox if e.text == text] != [None]


@pytest.mark.integration
async def test_two_identical_sends_at_once_land_one(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    real = agent._record_repo

    async def slow(r):  # both sends pass the first match before either lands
        await asyncio.sleep(0)
        return await real(r)

    monkeypatch.setattr(agent, "_record_repo", slow)
    x, y = await asyncio.gather(*(agent.rpc_msg(text="at once", to=b, caller=a) for _ in range(2)))
    assert sorted([bool(x.get("repeat")), bool(y.get("repeat"))]) == [False, True]
    assert x["entry"]["id"] == y["entry"]["id"] and _holds(agent, b, "at once") == 1


@pytest.mark.integration
async def test_a_different_text_or_reply_to_lands_twice(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    async with LocalClient(caller=b) as cb:
        q1 = (await cb.call("msg", to=a, text="first?", kind="ask"))["entry"]["id"]
        q2 = (await cb.call("msg", to=a, text="second?", kind="ask"))["entry"]["id"]
    async with LocalClient(caller=a) as ca:
        assert not (await ca.call("msg", to=b, text="one")).get("repeat")
        assert not (await ca.call("msg", to=b, text="two")).get("repeat")
        assert not (await ca.call("msg", text="yes", kind="reply", reply_to=q1)).get("repeat")
        assert not (await ca.call("msg", text="yes", kind="reply", reply_to=q2)).get("repeat")
    assert _holds(agent, b, "yes") == 2


@pytest.mark.integration
async def test_past_the_window_and_with_again_it_lands_twice(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    async with LocalClient(caller=a) as ca:
        await ca.call("msg", to=b, text="old news")
        old = agent.sessions[a].outbox[-1]
        old.at = (datetime.now(UTC) - timedelta(seconds=601)).isoformat().replace("+00:00", "Z")
        assert not (await ca.call("msg", to=b, text="old news")).get("repeat")
        assert not (await ca.call("msg", to=b, text="old news", again=True)).get("repeat")
    assert _holds(agent, b, "old news") == 3


@pytest.mark.integration
async def test_a_closed_question_asked_again_lands_as_new(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    async with LocalClient(caller=a) as ca:
        q = (await ca.call("msg", to=b, text="ready?", kind="ask"))["entry"]["id"]
        async with LocalClient(caller=b) as cb:
            await cb.call("msg", text="not yet", kind="reply", reply_to=q)
        again = await ca.call("msg", to=b, text="ready?", kind="ask")
    assert not again.get("repeat") and again["entry"]["id"] != q and _holds(agent, b, "ready?") == 2


@pytest.mark.integration
async def test_a_persons_repeat_lands_twice(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        b = await _mk(person, tmp_path, "b")
        for _ in range(2):
            assert not (await person.call("msg", to=b, text="twice, on purpose")).get("repeat")
    assert _holds(agent, b, "twice, on purpose") == 2


@pytest.mark.integration
async def test_a_refused_send_retried_once_its_cause_is_gone_lands(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w")
    second = "Keep last week's figures in the report?"
    async with LocalClient(caller=w) as c:
        on = {"to": PERSON, "kind": "ask", "about": "TD-1", "subject": "Last week's figures"}
        first = await c.call("msg", text="Should the report keep last week's figures?", **on)
        with pytest.raises(AgentError, match=f"you have {first['entry']['id']} open"):
            await c.call("msg", text=second, **on)
        await c.call("msg_withdraw", id=first["entry"]["id"])
        got = await c.call("msg", text=second, **on)
    assert not got.get("repeat") and len(_at_person(agent, second)) == 1


@pytest.mark.integration
async def test_a_rerouted_question_folds_onto_its_moved_copy_until_that_is_answered(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        first = (await c.call("msg", to=rv, text="which test covers this?", kind="ask", about="TD-9"))["entry"]
        _limited(agent, rv)
        await agent._reroute_waiting(datetime.now(UTC))
        moved = next(e for e in agent.sessions[tl].inbox if e.root == first["root"] and e.id != first["id"])
        assert moved.fp == next(e for e in agent.sessions[rv].inbox if e.id == first["id"]).fp
        again = await c.call("msg", to=rv, text="which test covers this?", kind="ask", about="TD-9")
        assert again["repeat"] is True and again["entry"]["id"] == moved.id and again["delivered"] == [tl]
        async with LocalClient(caller=tl) as t:
            await t.call("msg", text="test_parser", kind="reply", reply_to=moved.id)
        third = await c.call("msg", to=rv, text="which test covers this?", kind="ask", about="TD-9")
    assert not third.get("repeat") and third["entry"]["id"] != moved.id


@pytest.mark.unit
def test_ao_msg_says_a_repeat_was_folded_and_names_again(monkeypatch, capsys):
    sent: list[dict] = []
    entry = {"id": "m-1", "kind": "note", "at": "2026-12-04T10:00:00Z", "to": ["ao-b"]}

    def fake_call(method, **params):
        sent.append(params)
        return {"entry": entry, "delivered": ["ao-b"], "copies": [], "read_when": {}, "repeat": True}

    monkeypatch.setattr(cli, "call_sync", fake_call)
    assert cli.main(["msg", "ao-b", "hello"]) == 0
    out = capsys.readouterr().out
    assert "folded" in out and "--again" in out and "m-1" in out
    assert sent[0]["again"] is None, "unset, it is dropped by the client"
    assert cli.main(["msg", "ao-b", "hello", "--again"]) == 0
    assert sent[1]["again"] is True


# --- a send killed at each save --------------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_send_killed_before_the_senders_save_lands_its_retry(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    _kill(monkeypatch, _file(a))
    with pytest.raises(Killed):
        await agent.rpc_msg(text="landed?", to=b, caller=a)
    _restart(agent)
    assert _holds(agent, b, "landed?") == 1 and not agent.sessions[a].outbox
    got = await agent.rpc_msg(text="landed?", to=b, caller=a)
    assert not got.get("repeat") and _holds(agent, b, "landed?") == 2, "an accepted repeat, never a loss"


@pytest.mark.integration
async def test_a_question_to_the_person_killed_before_the_senders_save_is_refused_on_retry(
    agent, tmp_path, monkeypatch
):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w")
    text = "Should the report keep last week's figures?"
    _kill(monkeypatch, _file(w))
    with pytest.raises(Killed):
        await agent.rpc_msg(text=text, to=[PERSON], kind="ask", caller=w)
    _restart(agent)
    (held,) = _at_person(agent, text)
    with pytest.raises(RpcError, match=f"you have {held.id} open"):
        await agent.rpc_msg(text=text, to=[PERSON], kind="ask", caller=w)
    assert len(_at_person(agent, text)) == 1


@pytest.mark.integration
@pytest.mark.parametrize("after", [False, True])
async def test_a_question_to_the_person_copied_to_controllers_is_never_lost(agent, tmp_path, monkeypatch, after):
    """Killed before the person inbox's save it lands whole on retry; killed just after, every controller's copy is
    already saved."""
    await park_ticks(agent)
    async with LocalClient() as person:
        w, lead, c1, c2 = [await _mk(person, tmp_path, n) for n in ("w", "lead", "c1", "c2")]
        await person.call("set_controllers", id=w, add=[lead, c1, c2])
    text = "Should the report keep last week's figures?"
    _kill(monkeypatch, lambda name, t: name == INBOX, after=after)
    with pytest.raises(Killed):
        await agent.rpc_msg(text=text, to=[PERSON], kind="ask", about=w, caller=lead)
    _restart(agent)
    assert _holds(agent, c1, text) == 1 and _holds(agent, c2, text) == 1, "the copies are saved before the person's"
    if after:
        (held,) = _at_person(agent, text)
        with pytest.raises(RpcError, match=f"you have {held.id} open"):
            await agent.rpc_msg(text=text, to=[PERSON], kind="ask", about=w, caller=lead)
    else:
        assert _at_person(agent, text) == []
        got = await agent.rpc_msg(text=text, to=[PERSON], kind="ask", about=w, caller=lead)
        assert not got.get("repeat") and sorted(got["copies"]) == sorted([c1, c2])
        assert _holds(agent, c1, text) == 2, "the session copies an accepted repeat; the person's is whole"
    assert len(_at_person(agent, text)) == 1


@pytest.mark.integration
@pytest.mark.parametrize("after", [False, True])
async def test_a_thread_follow_up_killed_at_the_person_inbox_never_closes_the_taken_question_alone(
    agent, tmp_path, monkeypatch, after
):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, _rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        q = (await c.call("msg", to=tl, text="Rename the flag?", kind="ask", about="TD-9"))["entry"]["id"]
    up = "tl has not answered: should the flag be renamed?"
    _kill(monkeypatch, lambda name, t: name == INBOX, after=after)
    with pytest.raises(Killed):
        await agent.rpc_msg(text=up, to=[PERSON], kind="ask", thread=q, caller=w)
    _restart(agent)
    taken = next(e for e in agent.sessions[tl].inbox if e.id == q)
    if after:
        assert len(_at_person(agent, up)) == 1, "the follow-up is at the person"
        assert taken.open or taken.closed_reason == "asked_person"
        with pytest.raises(RpcError):  # nothing lands at the person twice
            await agent.rpc_msg(text=up, to=[PERSON], kind="ask", thread=q, caller=w)
        assert len(_at_person(agent, up)) == 1
    else:
        assert taken.open and _at_person(agent, up) == []
        got = await agent.rpc_msg(text=up, to=[PERSON], kind="ask", thread=q, caller=w)
        assert not got.get("repeat") and len(_at_person(agent, up)) == 1
        assert next(e for e in agent.sessions[tl].inbox if e.id == q).closed_reason == "asked_person"


@pytest.mark.integration
async def test_a_reply_that_closes_a_question_killed_after_its_mark_lands_again_on_retry(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    async with LocalClient(caller=b) as cb:
        q = (await cb.call("msg", to=a, text="is it done?", kind="ask"))["entry"]["id"]
    _kill(monkeypatch, _file(a), after=True)  # the replier's first save is `_mark`'s close of the question
    with pytest.raises(Killed):
        await agent.rpc_msg(text="done", kind="reply", reply_to=q, caller=a)
    _restart(agent)
    assert next(e for e in agent.sessions[a].inbox if e.id == q).closed_reason == "replied"
    assert not any(e.text == "done" for e in agent.sessions[a].outbox)
    got = await agent.rpc_msg(text="done", kind="reply", reply_to=q, caller=a)
    assert not got.get("repeat") and _holds(agent, b, "done") == 2


# --- a move killed at each save ----------------------------------------------------------------------------------


async def _move(agent) -> None:
    await agent._reroute_waiting(datetime.now(UTC))


@pytest.mark.integration
@pytest.mark.parametrize("after", [False, True])
async def test_a_reroute_to_a_seat_killed_at_the_targets_save_leaves_it_in_one_place_or_both(
    agent, tmp_path, monkeypatch, after
):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        first = (await c.call("msg", to=rv, text="which test?", kind="ask", about="TD-9"))["entry"]
    _limited(agent, rv)
    _kill(monkeypatch, _file(tl), after=after)
    with pytest.raises(Killed):
        await _move(agent)
    _restart(agent)
    assert next(e for e in agent.sessions[rv].inbox if e.id == first["id"]).open, "the original stays open"
    assert _holds(agent, tl, "which test?") == (1 if after else 0)


@pytest.mark.integration
@pytest.mark.parametrize("after", [False, True])
async def test_a_reroute_to_the_person_killed_at_its_save_leaves_it_in_one_place_or_both(
    agent, tmp_path, monkeypatch, after
):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, _rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        first = (await c.call("msg", to=tl, text="may I drop it?", kind="ask", about="TD-9"))["entry"]
    _limited(agent, tl)
    _kill(monkeypatch, lambda name, t: name == INBOX, after=after)
    with pytest.raises(Killed):
        await _move(agent)
    _restart(agent)
    assert next(e for e in agent.sessions[tl].inbox if e.id == first["id"]).open
    assert len(_at_person(agent, "may I drop it?")) == (1 if after else 0)


@pytest.mark.integration
@pytest.mark.parametrize("after", [False, True])
async def test_an_entry_moved_to_its_techlead_seat_killed_at_its_save_is_never_lost(
    agent, tmp_path, monkeypatch, after
):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        mid = (await c.call("msg", to=rv, text="file: the parser drops rows", kind="ask"))["entry"]["id"]
    agent._mark(mid, entry={"repo": "beta", "type": "debt", "team": "beta", "priority": "medium"}, bound=None)
    _limited(agent, tl)
    _kill(monkeypatch, _file(tl), after=after)
    with pytest.raises(Killed):
        await _move(agent)
    _restart(agent)
    assert next(e for e in agent.sessions[rv].inbox if e.id == mid).open
    assert _holds(agent, tl, "file: the parser drops rows") == (1 if after else 0)


@pytest.mark.integration
@pytest.mark.parametrize("after", [False, True])
async def test_a_handed_entry_moved_to_another_team_killed_at_its_save_is_never_lost(
    agent, tmp_path, monkeypatch, after
):
    from test_handed_entry import _seat_session

    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    async with LocalClient() as person:
        first = await _seat_session(person, tmp_path / "a", team="db", repo=str(repo), name="tl-a")
        second = await _seat_session(person, tmp_path / "b", repo=str(repo), name="tl-b")
        teams = [{"team": "db", "seat": first}, {"team": "ao-grind", "seat": second}]
        _limited(agent, second)
        blank = await person.call("entry_add", repo="shiftlead", type="debt", text="blank", teams=teams)
    assert blank["to"] == first
    _limited(agent, first)
    agent.sessions[second].state = "idle"
    _kill(monkeypatch, _file(second), after=after)
    with pytest.raises(Killed):
        await _move(agent)
    _restart(agent)
    assert next(e for e in agent.sessions[first].inbox if e.id == blank["id"]).open
    assert _holds(agent, second, "blank") == (1 if after else 0)


@pytest.mark.integration
async def test_a_reroute_killed_after_its_close_lands_the_retry_on_a_seat(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        first = (await c.call("msg", to=rv, text="which test?", kind="ask", about="TD-9"))["entry"]
    _limited(agent, rv)
    _kill(monkeypatch, _outbox_grows(w, agent))
    with pytest.raises(Killed):
        await _move(agent)
    _restart(agent)
    assert all(e.closed_reason == "rerouted" for e in _copies(agent, first["id"]))
    assert _holds(agent, tl, "which test?") == 1
    got = await agent.rpc_msg(text="which test?", to=[rv], kind="ask", about="TD-9", caller=w)
    assert not got.get("repeat") and got["entry"]["id"] != first["id"], "folded onto nothing: it lands again"


@pytest.mark.integration
async def test_a_reroute_to_the_person_killed_after_its_close_refuses_the_retry_naming_the_copy(
    agent, tmp_path, monkeypatch
):
    await park_ticks(agent)
    async with LocalClient() as person:
        tl, _rv, w = await _team(person, tmp_path)
    async with LocalClient(caller=w) as c:
        first = (await c.call("msg", to=tl, text="may I drop it?", kind="ask", about="TD-9"))["entry"]
    _limited(agent, tl)
    _kill(monkeypatch, _outbox_grows(w, agent))
    with pytest.raises(Killed):
        await _move(agent)
    _restart(agent)
    (moved,) = _at_person(agent, "may I drop it?")
    assert all(e.closed_reason == "rerouted" for e in _copies(agent, first["id"]))
    with pytest.raises(RpcError, match=f"you have {moved.id} open"):
        await agent.rpc_msg(text="may I drop it?", to=[tl], kind="ask", about="TD-9", caller=w)
    assert len(_at_person(agent, "may I drop it?")) == 1
