"""TD-2688, design §4.10 *A move outside a send saves the side the mail lands on first*, its **A pass up** and
**Not clear's undo** roads: a pass up saves the copy that lands — the person's or the director's, built from the
passer's own copy and carrying the pass — before it marks the other copies; the passer's retry after a kill between
finds the pass landed, marks the rest and answers `repeat: true`; `_mark_pass` adds one passer's pass once; and Not
clear's undo clears the pass on the session copies, resuming a paused `steer`, before it drops the person's copy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import mail
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import SYSTEM

pytestmark = pytest.mark.integration

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True}
QUESTION = "Should the old flag be dropped?"
REC = "Keep it — a session keeps the flag"


async def _mk(person, tmp_path, name: str, **kw) -> str:
    (tmp_path / name).mkdir(exist_ok=True)  # one directory each (§9 invariant 2)
    return (await person.call("create", **{**SHELL, "name": name, "dir": str(tmp_path / name), **kw}))["id"]


def _copies(agent, mid: str) -> list:
    return [e for r in agent.sessions.values() for e in r.holds(mid)] + [e for e in agent.person_inbox if e.id == mid]


def _session_copies(agent, mid: str) -> list:
    return [e for r in agent.sessions.values() for e in r.holds(mid)]


def _killed(*a, **kw):
    raise RuntimeError("killed between the two saves")


async def test_a_pass_to_the_person_lands_first_and_its_retry_repeats_it(agent, tmp_path, monkeypatch):
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="t")
        tl = await _mk(person, tmp_path, "tl", team="t")
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            with monkeypatch.context() as m:  # a kill after the landing save, before any mark
                m.setattr(agent, "_mark_pass", _killed)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q, recommend=REC, answers=["Drop it"], question=QUESTION)
            (landed,) = [e for e in agent.person_inbox if e.id == q]
            assert [(p["by"], p["to"]) for p in landed.passes] == [(tl, "person")], "the copy carries the pass"
            assert landed.recommend["by"] == tl and landed.passed_up and landed.read_at is None
            assert landed.answers == [REC, "Drop it"]
            assert all(not e.passes and e.passed_up is None for e in _session_copies(agent, q)), "nothing marked"
            # the retry finds the pass landed: the depth check, which would count the landed copy, is not read
            monkeypatch.setattr(mail, "PERSON_INBOX_DEPTH", 1)
            got = await tc.call("pass_up", id=q, recommend="another line", question="Another question?")
            assert got["repeat"] is True and got["id"] == "person" and got["msg"] == q and "answers" not in got
            assert got["passed_up"] == landed.passed_up and got["recommend"] == landed.recommend
            assert len([e for e in agent.person_inbox if e.id == q]) == 1, "one copy on the receiver"
            for e in _copies(agent, q):
                assert [(p["by"], p["to"]) for p in e.passes] == [(tl, "person")]
                assert e.recommend["text"] == REC
            assert next(e for e in agent.sessions[w].outbox if e.id == q).passed_up == landed.passed_up
            # once the whole pass stands, the passer's own copy is marked: a third is refused passed up once
            with pytest.raises(AgentError, match="passes a question up once"):
                await tc.call("pass_up", id=q, recommend=REC, question=QUESTION)
        for sid in (w, tl):
            await person.call("kill", id=sid)


async def test_a_pass_to_the_director_lands_first_and_its_retry_repeats_it(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="ao-grind")
        tl = await _mk(person, tmp_path, "tl", team="ao-grind")
        d = await _mk(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"}, supervised=True)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            with monkeypatch.context() as m:
                m.setattr(agent, "_mark_pass", _killed)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q, recommend="keep it", answers=["rename it"])
            (landed,) = [e for e in agent.sessions[d].inbox if e.id == q]
            assert [(p["by"], p["to"]) for p in landed.passes] == [(tl, d)] and d in landed.to
            assert landed.answers == ["keep it", "rename it"] and landed.read_at is None
            assert landed.from_ == w and landed.text == "rename the flag?"
            others = [e for r in agent.sessions.values() if r.id != d for e in r.holds(q)]
            assert others and all(not e.passes and d not in e.to for e in others), "nothing marked"
            pokes: list[int] = []
            poke = agent._poke_waits
            monkeypatch.setattr(agent, "_poke_waits", lambda: (pokes.append(1), poke())[1])
            got = await tc.call("pass_up", id=q, recommend="another line")
            assert pokes, "the retry pokes a director blocked in ao wait (its push does), as the first call does"
            assert got["repeat"] is True and got["id"] == d and "answers" not in got
            assert got["recommend"] == {"by": tl, "text": "keep it"}
            assert len([e for e in agent.sessions[d].inbox if e.id == q]) == 1
            for e in _copies(agent, q):
                assert [(p["by"], p["to"]) for p in e.passes] == [(tl, d)] and d in e.to
            with pytest.raises(AgentError, match="passes a question up once"):
                await tc.call("pass_up", id=q, recommend="keep it")
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


async def test_a_landing_save_that_raises_leaves_the_copies_it_would_mark_as_they_were(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="t")
        tl = await _mk(person, tmp_path, "tl", team="t")
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            with monkeypatch.context() as m:
                m.setattr(agent.person_store, "save", _killed)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q, recommend=REC, question=QUESTION)
            assert not [e for e in agent.person_inbox if e.id == q], "not landed in memory either"
            assert all(not e.passes and e.passed_up is None for e in _copies(agent, q))
            # nothing half-done: the pass then goes as a first one
            got = await tc.call("pass_up", id=q, recommend=REC, question=QUESTION)
            assert "repeat" not in got and got["answers"] == [REC]
        d = await _mk(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"}, supervised=True)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q2 = (await wc.call("msg", to=tl, text="squash it?", kind="ask"))["entry"]["id"]
            real = agent._save

            def landing_fails(r, *a, **kw):
                if r.id == d:
                    raise RuntimeError("the director's save failed")
                return real(r, *a, **kw)

            with monkeypatch.context() as m:
                m.setattr(agent, "_save", landing_fails)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q2, recommend="keep it")
            assert not [e for e in agent.sessions[d].inbox if e.id == q2], "the landing is taken back"
            assert all(not e.passes and d not in e.to for e in _copies(agent, q2))
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


async def test_mark_pass_run_twice_adds_the_pass_once(agent, tmp_path):
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="t")
        tl = await _mk(person, tmp_path, "tl", team="t")
        async with LocalClient(caller=w) as wc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
        one = {"by": tl, "at": "2026-12-09T10:00:00Z", "to": "person", "recommend": {"by": tl, "text": REC}}
        agent._mark_pass(q, one)
        agent._mark_pass(q, {**one, "at": "2026-12-09T11:00:00Z"})
        copies = _copies(agent, q)
        assert copies and all(len(e.passes) == 1 and e.passed_up == "2026-12-09T10:00:00Z" for e in copies)
        for sid in (w, tl):
            await person.call("kill", id=sid)


async def test_a_not_clear_killed_before_its_drop_leaves_the_persons_copy_and_a_second_drops_it(
    agent, tmp_path, monkeypatch
):
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="t")
        tl = await _mk(person, tmp_path, "tl", team="t")
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = await wc.call("msg", to=tl, text="rename the flag?", kind="steer", default="keep", bound=600)
            q = q["entry"]["id"]
            await tc.call("pass_up", id=q, recommend=REC, question=QUESTION)
        await person.call("inbox_pause", msg=q)
        held = (datetime.now(UTC) - timedelta(minutes=30)).replace(microsecond=0)
        for e in _copies(agent, q):
            e.paused_at = held.isoformat().replace("+00:00", "Z")
        before = next(e for e in agent.sessions[w].outbox if e.id == q).bound
        real = agent.person_store.save

        def drop_killed(entries, *a, **kw):
            if not any(x.id == q for x in entries):
                raise RuntimeError("killed at the drop")
            return real(entries, *a, **kw)

        with monkeypatch.context() as m:
            m.setattr(agent.person_store, "save", drop_killed)
            with pytest.raises(AgentError):
                await person.call("inbox_not_clear", msg=q)
        (mine,) = [e for e in agent.person_inbox if e.id == q]
        assert [p["by"] for p in mine.passes] == [tl] and mine.passed_up and mine.paused_at, "as it was"
        sessions = _session_copies(agent, q)
        assert sessions and all(not e.passes and e.passed_up is None and e.recommend is None for e in sessions)
        # the paused steer is resumed before the person's copy goes: its bound moved later, the asker told
        assert all(e.paused_at is None and e.bound > before for e in sessions)
        resumed = [n for n in agent.sessions[w].inbox if n.from_ == SYSTEM and "resumed by the person" in n.text]
        assert len(resumed) == 1
        assert not [n for n in agent.sessions[tl].inbox if n.from_ == SYSTEM and n.reply_to == q], "passer not told"
        # the person's second press undoes the pass again and drops the copy
        assert (await person.call("inbox_not_clear", msg=q))["writer"] == "tl"
        assert not [e for e in agent.person_inbox if e.id == q]
        assert all(not e.passes and e.passed_up is None and e.open for e in _session_copies(agent, q))
        assert len([n for n in agent.sessions[tl].inbox if n.from_ == SYSTEM and n.reply_to == q]) == 1
        for sid in (w, tl):
            await person.call("kill", id=sid)


async def test_a_second_not_clear_leaves_one_pass_history(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="ao-grind")
        tl = await _mk(person, tmp_path, "tl", team="ao-grind")
        d = await _mk(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"}, supervised=True)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            await tc.call("pass_up", id=q, recommend="keep it")
            await dc.call("pass_up", id=q, recommend=REC, question=QUESTION)
        first = next(e for e in agent.sessions[tl].inbox if e.id == q).passes[0]
        real = agent.person_store.save

        def drop_killed(entries, *a, **kw):
            if not any(x.id == q for x in entries):
                raise RuntimeError("killed at the drop")
            return real(entries, *a, **kw)

        with monkeypatch.context() as m:
            m.setattr(agent.person_store, "save", drop_killed)
            with pytest.raises(AgentError):
                await person.call("inbox_not_clear", msg=q)
        assert [e for e in agent.person_inbox if e.id == q]
        await person.call("inbox_not_clear", msg=q)
        assert not [e for e in agent.person_inbox if e.id == q]
        for e in _session_copies(agent, q):
            assert e.passes == [first] and e.passed_up == first["at"], "the director's pass undone, the techlead's kept"
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


async def test_a_director_holding_the_question_lands_nothing_and_a_retry_after_a_partial_mark_repeats(
    agent, tmp_path, monkeypatch
):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="ao-grind")
        tl = await _mk(person, tmp_path, "tl", team="ao-grind")
        d = await _mk(
            person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"}, supervised=True, team="ao-grind"
        )
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=[tl, d], text="rename the flag?", kind="ask"))["entry"]["id"]
            assert len([e for e in agent.sessions[d].inbox if e.id == q]) == 1
            # a kill inside the marks, after the director's copy and before the passer's: the director's copy, an
            # addressee's, carries the pass to it, and the passer's own copy is unmarked
            real = agent._mark_pass

            def director_first(msg, one):
                (mine,) = [e for e in agent.sessions[d].inbox if e.id == msg]
                agent._apply_pass(mine, one)
                agent._save(agent.sessions[d], sync=True)
                raise RuntimeError("killed inside the marks")

            with monkeypatch.context() as m:
                m.setattr(agent, "_mark_pass", director_first)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q, recommend="keep it")
            assert len([e for e in agent.sessions[d].inbox if e.id == q]) == 1, "nothing landed beside it"
            assert not next(e for e in agent.sessions[tl].inbox if e.id == q).passes
            assert agent._mark_pass == real
            got = await tc.call("pass_up", id=q, recommend="another line")
            assert got["repeat"] is True and got["id"] == d
            assert len([e for e in agent.sessions[d].inbox if e.id == q]) == 1
            for e in _copies(agent, q):
                assert [(p["by"], p["to"]) for p in e.passes] == [(tl, d)]
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


async def test_a_closed_copy_carrying_the_pass_is_no_landed_pass(agent, tmp_path, monkeypatch):
    """TD-3088: `_landed_pass` counts only an open copy. A closed copy (answered or dropped) in the person inbox or a
    seat's inbox whose `passes` holds the caller's pass to where it sits is not the pass landed: the pass-up sends in
    full and answers no `repeat`."""
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="ao-grind")
        tl = await _mk(person, tmp_path, "tl", team="ao-grind")
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            with monkeypatch.context() as m:  # the person's copy lands carrying the pass, then the kill
                m.setattr(agent, "_mark_pass", _killed)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q, recommend=REC, question=QUESTION)
            (landed,) = [e for e in agent.person_inbox if e.id == q]
            assert [(p["by"], p["to"]) for p in landed.passes] == [(tl, "person")]
            landed.closed_reason = "answered"
            assert not landed.open
            got = await tc.call("pass_up", id=q, recommend=REC, question=QUESTION)
            assert "repeat" not in got and got["answers"] == [REC], "a closed copy is no landed pass"
            assert [e for e in agent.person_inbox if e.id == q and e.open], "the pass sent in full"
        d = await _mk(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"}, supervised=True)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q2 = (await wc.call("msg", to=tl, text="squash it?", kind="ask"))["entry"]["id"]
            with monkeypatch.context() as m:  # the director's copy lands carrying the pass, then the kill
                m.setattr(agent, "_mark_pass", _killed)
                with pytest.raises(AgentError):
                    await tc.call("pass_up", id=q2, recommend="keep it")
            (landed,) = [e for e in agent.sessions[d].inbox if e.id == q2]
            assert [(p["by"], p["to"]) for p in landed.passes] == [(tl, d)]
            landed.closed_reason = "dropped"
            assert not landed.open
            got = await tc.call("pass_up", id=q2, recommend="keep it")
            assert "repeat" not in got and got["id"] == d, "a closed copy is no landed pass"
            mine = next(e for e in agent.sessions[tl].inbox if e.id == q2)
            assert [(p["by"], p["to"]) for p in mine.passes] == [(tl, d)], "the pass sent in full: the rest marked"
        for sid in (w, tl, d):
            await person.call("kill", id=sid)
