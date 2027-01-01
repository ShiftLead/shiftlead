"""TD-103 slice (4), design §6 *Keeping a team running* rule 4. The idle nudge: a member idle for `IDLE_NUDGE` with open
work is sent one fixed line naming it, once per idle stretch. And the ticks that follow a restart of the tick's own:
rule 1's replay leaves one entry, and a person's Close is never undone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks, wait_for

from sessionorc.agent import IDLE_NUDGE
from sessionorc.agent_common import FIRST_PROMPT_NO_HOOK
from sessionorc.client import LocalClient
from sessionorc.models import MailEntry, ProgressEntry

pytestmark = pytest.mark.integration


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


async def _member(agent, person, tmp_path, name="w", **kw) -> str:
    (tmp_path / name).mkdir()
    params = {
        "name": name,
        "dir": str(tmp_path / name),
        "adapter": "composer0",
        "unattended": True,
        "supervised": True,
        "prompt": "the brief",
    }
    sid = (await person.call("create", **{**params, **kw}))["id"]
    assert await wait_for(lambda: _painted(agent, sid), timeout=5), "the composer child never painted its prompt"
    return sid


async def _painted(agent, sid: str) -> bool:
    return any(t.startswith(">>") for t in await agent.rpc_tail(sid, 3))


async def _shows(agent, sid: str, text: str) -> bool:
    return any(text in t.replace(" ", "") for t in await agent.rpc_tail(sid, 3))


async def _submitted(agent, sid: str) -> list[str]:
    return [t.rstrip() for t in await agent.rpc_tail(sid, 30) if t.startswith("SUBMITTED ")]


async def _idle_for(agent, sid: str, now: datetime, long: timedelta) -> None:
    """A hook-confirmed idle that began `long` before `now`."""
    await agent.rpc_hook(sid, state="idle")
    agent.sessions[sid].since = _iso(now - long)


@pytest.mark.first_shape
async def test_an_idle_member_with_open_work_is_nudged_once_per_stretch(agent, composerstubs, tmp_path):
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        sid = await _member(agent, person, tmp_path, lane=["TD-1", "TD-2"])
        rec = agent.sessions[sid]
        await _idle_for(agent, sid, now, IDLE_NUDGE - timedelta(minutes=1))
        await agent._keep_running(now)
        assert await _submitted(agent, sid) == [] and rec.nudged_at is None, "not yet twenty minutes"
        await _idle_for(agent, sid, now, IDLE_NUDGE + timedelta(minutes=1))
        await agent._keep_running(now)
        lines = await _submitted(agent, sid)
        assert len(lines) == 1 and "`TD-001` open" in lines[0] and "ao progress restart --why" in lines[0]
        assert rec.nudged_at and rec.sends[-1].from_ == "system"
        await agent._keep_running(now + timedelta(minutes=30))
        assert len(await _submitted(agent, sid)) == 1, "never a second in the same stretch"
        # it answered by working and went idle again: a new stretch, and the next open reference
        await agent.rpc_hook(sid, state="working")
        rec.progress = [ProgressEntry(ref="TD-001", status="done", pr=5)]
        await _idle_for(agent, sid, now + timedelta(hours=1), IDLE_NUDGE + timedelta(minutes=1))
        await agent._keep_running(now + timedelta(hours=1))
        lines = await _submitted(agent, sid)
        assert len(lines) == 2 and "`TD-002` open" in lines[1]
        await person.call("kill", id=sid)


async def test_what_the_nudge_leaves_alone(agent, composerstubs, tmp_path):
    """Nothing open, a declaration, an unsupervised or attended member, and a pane with words in
    its composer are not nudged."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        cases = {
            "done": {"progress": [ProgressEntry(ref="TD-001", status="done", pr=1)]},
            "declared": {"out_of_work": {"at": _iso(now), "why": "nothing open"}},
            "unsupervised": {"supervised": False},
            "attended": {"unattended": False},
        }
        ids = {}
        for n, fields in cases.items():
            sid = await _member(agent, person, tmp_path, name=n, lane=["TD-1"])
            await _idle_for(agent, sid, now, IDLE_NUDGE + timedelta(minutes=1))
            for k, v in fields.items():
                setattr(agent.sessions[sid], k, v)
            ids[n] = sid
        typed = await _member(agent, person, tmp_path, name="typed", lane=["TD-1"])
        await agent.rpc_keys(typed, ["h", "i"])  # someone's half-typed words in the composer
        assert await wait_for(lambda: _shows(agent, typed, ">>hi"), timeout=5)
        await _idle_for(agent, typed, now, IDLE_NUDGE + timedelta(minutes=1))
        await agent._keep_running(now)
        for n, sid in ids.items():
            assert await _submitted(agent, sid) == [] and agent.sessions[sid].nudged_at is None, n
            await person.call("kill", id=sid)
        assert await _submitted(agent, typed) == [] and agent.sessions[typed].nudged_at is None, "words typed"
        await person.call("kill", id=typed)


def _answered(mid: str, at: str) -> MailEntry:
    """The member's own copy of a question the person answered: it owes an outcome (§4.10)."""
    return MailEntry(id=mid, from_="w", to=["person"], at=at, kind="ask", text="which?", closed_reason="replied")


async def test_an_owed_outcome_is_open_work_and_named_apart(agent, composerstubs, tmp_path):
    """Rule 4's owed clause (TD-258 slice 4): a member with nothing in its lane and an outcome owed
    is nudged about the outcome alone; one with both reads both, the debt after its reference; four
    owed are three named and one counted; a finished member is never sent to."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    long = IDLE_NUDGE + timedelta(minutes=1)
    async with LocalClient() as person:
        alone = await _member(agent, person, tmp_path, name="alone")
        rec = agent.sessions[alone]
        rec.builtin = "techlead"  # after the cut-over rule 4 reads a built-in seat's record, never a member's
        rec.outbox = [_answered("m-1", _iso(now))]
        assert rec.owed() == ["m-1"]
        await _idle_for(agent, alone, now, long)
        await agent._keep_running(now)
        lines = await _submitted(agent, alone)
        assert len(lines) == 1 and "open" not in lines[0]
        assert "idle 20 minutes: you owe 1 outcome on m-1 — `ao msg person --outcome" in lines[0]
        assert lines[0].endswith("--for m-1`") and rec.nudged_at
        await agent._keep_running(now + timedelta(minutes=30))
        assert len(await _submitted(agent, alone)) == 1, "once per stretch"

        both = await _member(agent, person, tmp_path, name="both", lane=["TD-1"])
        agent.sessions[both].builtin = "techlead"
        agent.sessions[both].outbox = [_answered(f"m-{i}", _iso(now)) for i in range(4)]
        await _idle_for(agent, both, now, long)
        await agent._keep_running(now)
        lines = await _submitted(agent, both)
        assert len(lines) == 1 and "`TD-001` open" in lines[0]
        assert lines[0].endswith("; you owe 4 outcomes on m-0, m-1, m-2 and 1 more — "
                                 '`ao msg person --outcome done|blocked|dropped "…" --for <id>`')  # fmt: skip

        settled = await _member(agent, person, tmp_path, name="settled")
        e = _answered("m-9", _iso(now))
        e.outcome = {"status": "done", "text": "PR #1", "at": _iso(now)}
        agent.sessions[settled].builtin = "techlead"
        agent.sessions[settled].outbox = [e]
        finished = await _member(agent, person, tmp_path, name="finished")
        agent.sessions[finished].builtin = "techlead"
        agent.sessions[finished].outbox = [_answered("m-8", _iso(now))]
        agent.sessions[finished].out_of_work = {"at": _iso(now), "why": "declared before the answer"}
        for sid in (settled, finished):
            await _idle_for(agent, sid, now, long)
        await agent._keep_running(now)
        for sid in (settled, finished):
            assert await _submitted(agent, sid) == [] and agent.sessions[sid].nudged_at is None
        for sid in (alone, both, settled, finished):
            await person.call("kill", id=sid)


async def test_a_seat_owing_an_outcome_is_nudged_with_no_question_waiting(agent, composerstubs, tmp_path):
    """Seat or not: a seat's own question the person answered is named, with nothing in its inbox."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        sid = await _member(agent, person, tmp_path, name="tl")
        rec = agent.sessions[sid]
        rec.seat = {"role": "techlead"}
        rec.outbox = [_answered("m-5", _iso(now))]
        await _idle_for(agent, sid, now, IDLE_NUDGE + timedelta(minutes=1))
        assert agent._nudge_line(rec) == (
            '[shiftlead] you owe 1 outcome on m-5 — `ao msg person --outcome done|blocked|dropped "…" --for m-5`'
        )
        rec.outbox = []
        assert agent._nudge_line(rec) is None
        await person.call("kill", id=sid)


def _asked(mid: str, to: str, at: str, from_: str = "ao-peer", **kw) -> MailEntry:
    """A question addressed to the member, read already unless `read_at` is given."""
    return MailEntry(id=mid, from_=from_, to=[to], at=at, kind="ask", text="which?", **{"read_at": at, **kw})


@pytest.mark.first_shape
async def test_a_member_that_is_no_seat_is_nudged_for_the_questions_waiting_on_it(agent, composerstubs, tmp_path):
    """Rule 4 (TD-1435, TD-1456): a question waiting on a member that is no seat, read or not, is named
    — alone, after its open reference, from the person too — once per stretch; a closed one, an
    answer to its own question and a finished member are not; and questions alone mark no
    *idle · open work*. A seat's line is unchanged."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    long = IDLE_NUDGE + timedelta(minutes=1)
    at = _iso(now)
    async with LocalClient() as person:
        sid = await _member(agent, person, tmp_path, name="w")
        rec = agent.sessions[sid]
        rec.inbox = [_asked("m-1", sid, at)]
        await _idle_for(agent, sid, now, long)
        await agent._keep_running(now)
        lines = await _submitted(agent, sid)
        assert lines == [
            "SUBMITTED [shiftlead] you have been idle 20 minutes: you have 1 questions waiting — run `ao inbox`"
        ]
        assert rec.nudged_at
        await agent._keep_running(now + timedelta(minutes=30))
        assert len(await _submitted(agent, sid)) == 1, "once per stretch"
        # questions alone are not *idle · open work*, however long it stays idle after the nudge
        await agent._idle_open(rec, now + 3 * IDLE_NUDGE)
        assert rec.idle_open is None

        # the person's question counts too, unread or not; with a claim open the claim comes first
        rec.inbox.append(_asked("m-2", sid, at, from_="person", read_at=None))
        rec.progress = [ProgressEntry(ref="TD-004", status="claimed", source="declared")]
        line = agent._nudge_line(rec)
        assert line and line.startswith("[shiftlead] you have been idle 20 minutes with `TD-004` open — end the run")
        assert line.endswith("`ao progress restart --why`; you have 2 questions waiting — run `ao inbox`")
        rec.progress = []

        # a replied or lapsed question is closed; an unread answer to its own question is the doorbell's
        rec.inbox = [
            _asked("m-3", sid, at, closed_reason="replied"),
            _asked("m-4", sid, at, closed_reason="lapsed"),
            MailEntry(id="m-6", from_="ao-peer", to=[sid], at=at, kind="reply", text="this one", reply_to="m-5"),
        ]
        rec.outbox = [
            MailEntry(id="m-5", from_=sid, to=["ao-peer"], at=at, kind="ask", text="?", closed_reason="replied",
                      closed_by="m-6")
        ]  # fmt: skip
        assert agent._nudge_line(rec) is None

        # a passed-up question is the person's now; a handed entry is named once, as the outcome it owes
        rec.inbox = [
            _asked("m-8", sid, at, passed_up=True),
            _asked("m-9", sid, at, from_="person", handed=True),
        ]
        rec.outbox = []
        assert rec.owed() == ["m-9"]
        assert agent._nudge_line(rec) == (
            "[shiftlead] you have been idle 20 minutes: you owe 1 outcome on m-9 — "
            '`ao msg person --outcome done|blocked|dropped "…" --for m-9`'
        )

        # a member that declared is not nudged for its questions
        rec.inbox, rec.outbox = [_asked("m-7", sid, at)], []
        rec.out_of_work = {"at": at, "why": "nothing open"}
        await agent.rpc_hook(sid, state="working")
        await _idle_for(agent, sid, now + timedelta(hours=1), long)
        rec.out_of_work = {"at": at, "why": "nothing open"}
        await agent._keep_running(now + timedelta(hours=1))
        assert len(await _submitted(agent, sid)) == 1

        # a seat's line is unchanged: its questions are named only once `seat_due` is set
        rec.out_of_work = None
        rec.seat = {"role": "techlead"}
        assert agent._nudge_line(rec) is None
        rec.seat_due = {"at": at, "cause": "asks"}
        assert agent._nudge_line(rec) == "[shiftlead] you have 1 questions waiting — run `ao inbox`"
        await person.call("kill", id=sid)


def _crash(agent, sid: str) -> None:
    rec = agent.sessions[sid]
    rec.state, rec.pane, rec.exit_code = "exited", True, 1
    agent.store.save(rec)


@pytest.mark.first_shape
async def test_a_crash_restart_and_its_next_ticks_leave_one_entry(agent, composerstubs, tmp_path):
    """TD-186: the run a restart replaced may end after the new one is created under the same id. Its `SessionEnd`,
    carrying the old run's tool id, is not the new run's exit and is ignored; and a crash read inside `RESTART_SETTLE`
    of a restart is not judged. So the ticks that follow leave the one entry."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        sid = await _member(agent, person, tmp_path)
        agent.sessions[sid].adapter_id = "old-run"
        _crash(agent, sid)
        await agent._keep_running(now)
        new = agent.sessions[sid]
        assert [r["why"] for r in new.restarts] == ["crash"]
        new.adapter_id = "new-run"
        await agent.rpc_hook(sid, state="exited", adapter_id="old-run")  # the old run's late SessionEnd
        assert new.state != "exited" and new.adapter_id == "new-run"
        # even an exit read at once (a tool with no id to tell the runs apart) waits out the settle
        new.state, new.pane = "exited", True
        for tick in (now, now + timedelta(seconds=2), now + timedelta(seconds=4)):
            await agent._keep_running(tick)
        assert agent.sessions[sid] is new and [r["why"] for r in new.restarts] == ["crash"]
        assert new.restart_ceiling is None
        # the run's own exit still lands: same tool id
        new.state, new.pane = "idle", True
        await agent.rpc_hook(sid, state="exited", adapter_id="new-run")
        assert new.state == "exited"
        await person.call("kill", id=sid)


@pytest.mark.first_shape
async def test_the_ticks_own_failed_close_is_marked_and_a_person_s_close_clears_it(
    agent, composerstubs, tmp_path, monkeypatch
):
    """TD-235, TD-237: the tick writes `closed_for` after its own close, so its failed restart is retried; a person's
    Close clears it, even in the same second as the failed entry, and is never undone."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        sid = await _member(agent, person, tmp_path)
        rec = agent.sessions[sid]
        await _idle_for(agent, sid, now, timedelta(minutes=1))
        rec.first_prompt_error = FIRST_PROMPT_NO_HOOK  # a lost brief: a restart that closes first
        real_close = agent._close

        async def close_then_fail(id, **kw):
            await real_close(id, **kw)
            raise RuntimeError("push failed")

        monkeypatch.setattr(agent, "_close", close_then_fail)
        await agent._keep_running(now)
        monkeypatch.setattr(agent, "_close", real_close)
        assert rec.state == "closed" and rec.closed_for == {"why": "lost-brief", "closed_at": rec.closed_at}
        assert rec.restarts[-1]["error"]
        await person.call("close", id=sid)  # the person's Close, within the second
        assert rec.closed_for is None
        for tick in (now, now + timedelta(minutes=5)):
            await agent._keep_running(tick)
        assert agent.sessions[sid] is rec and rec.state == "closed" and len(rec.restarts) == 1
