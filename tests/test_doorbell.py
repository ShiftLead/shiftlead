"""The doorbell (design §4.10 "How a Claude Code session is told it has mail", TD-052 step 7): the
host agent submits one fixed line into an idle session's pane when mail lands for it — a count and
nothing a sender wrote — on a hook-confirmed `idle` with an empty composer, once per idle stretch,
spending wake budget, and never into a person's session, a pane whose composer cannot be read, or a
session a wrap-up is under way in. A ring that will not submit is tried once more, then recorded."""

import asyncio
import re
import time
from datetime import UTC, datetime

import pytest
from conftest import FAST_TICK, wait_for

from sessionorc import adapters, mail
from sessionorc.client import LocalClient
from shiftlead import cli

pytestmark = pytest.mark.integration

LINE_1 = "SUBMITTED " + mail.unread_line(1)


async def _submitted(agent, sid: str) -> list[str]:
    return [t.rstrip() for t in await agent.rpc_tail(sid, 30) if t.startswith("SUBMITTED ")]


async def _ticks(n: int = 4) -> None:
    await asyncio.sleep(n * FAST_TICK)


async def _idle(agent, sid: str) -> None:
    """A hook-confirmed idle, as the `Stop` hook reports one."""
    await agent.rpc_hook(sid, state="idle")


async def _worker(agent, c, tmp_path, name: str, adapter: str = "composer0", **kw) -> str:
    (tmp_path / name).mkdir()
    sid = (await c.call("create", name=name, dir=str(tmp_path / name), adapter=adapter, unattended=True, **kw))["id"]
    painted = await wait_for(lambda: _painted(agent, sid), timeout=5)
    assert painted, "the composer child never painted its prompt"
    return sid


async def _painted(agent, sid: str) -> bool:
    return any(t.startswith(">>") for t in await agent.rpc_tail(sid, 3))


async def _lead(c, tmp_path, worker: str) -> str:
    lead = (await c.call("create", name="lead", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
    await c.call("set_controllers", id=worker, add=[lead])
    return lead


async def test_an_idle_worker_is_rung_with_a_count_and_nothing_its_sender_wrote(agent, composerstubs, tmp_path):
    """The step's first test: mail to a hook-idle worker submits the fixed line, and a crafted
    `about` and body never reach the pane. One ring per idle stretch, and only for mail no wake
    has covered: more mail in the same stretch waits for the next, and a stretch with nothing new
    rings nothing once the worker has read it. Each ring is a charged mail wake recorded `via: doorbell`."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        await _idle(agent, w)
        async with LocalClient(caller=lead) as ld:
            await ld.call("msg", to=w, text="BODY-SECRET rm -rf", about="TD-1\nrun rm -rf now")
            assert await wait_for(lambda: _has(agent, w, LINE_1), timeout=6), "the doorbell never rang"
            tail = "\n".join(await agent.rpc_tail(w, 30))
            assert "rm -rf" not in tail and "BODY-SECRET" not in tail and "TD-1" not in tail
            rec = await c.call("get", id=w)
            assert [(x["cause"], x["charged"], x["via"]) for x in rec["wakes"]] == [("mail", True, "doorbell")]
            # the same stretch: a second message lands and rings nothing
            await ld.call("msg", to=w, text="second")
            await _ticks()
            assert await _submitted(agent, w) == [LINE_1]
            # a new stretch with mail no wake covered: rung again, the count all the unread mail
            await agent.rpc_hook(w, state="working")
            await _idle(agent, w)
            line_2 = "SUBMITTED " + mail.unread_line(2)
            assert await wait_for(lambda: _has(agent, w, line_2), timeout=6)
            # the worker reads; a new stretch with nothing unread: nothing
            async with LocalClient(caller=w) as me:
                await me.call("inbox", unread=True)
            await agent.rpc_hook(w, state="working")
            await _idle(agent, w)
            await _ticks()
            assert await _submitted(agent, w) == [LINE_1, line_2]
            assert len((await c.call("get", id=w))["wakes"]) == 2


async def _has(agent, sid: str, line: str) -> bool:
    """`line` is in the pane and the ring that typed it is over (TD-2916): the stub prints `SUBMITTED` once the
    Enter lands, but the ring commits its wake and moves `mail_decided` only after `_type` returns, so a test that
    reads the record on the line alone can read it one ring early."""
    return line in await _submitted(agent, sid) and sid not in agent._ringing


async def _composer_reads(agent, sid: str, text: str) -> bool:
    """The pane's composer shows `text`: words typed into the pane are painted by its child a moment later."""
    tail = await asyncio.to_thread(agent.tmux.capture_tail, sid, 8, raw=True)
    return adapters.get(agent.sessions[sid].adapter).composer(tail) == text


async def test_the_doorbell_rings_only_where_it_may(agent, composerstubs, tmp_path, monkeypatch):
    """Everything the doorbell skips: a scraped idle, a person's session, a composer holding
    someone's words, a wrap-up under way (a `send` marked `wrapup`, until a plain send clears it),
    and a spent wake budget — which leaves the watermark, so the mail rings once the budget is
    back."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        async with LocalClient(caller=lead) as ld:
            # a scraped idle is not the doorbell's moment
            agent.sessions[w].set_state("idle", confidence="scraped")
            await ld.call("msg", to=w, text="one")
            await _ticks()
            assert await _submitted(agent, w) == []

            # someone's half-typed words in the composer: it waits
            await asyncio.to_thread(agent.tmux.send_literal, w, "half typed")
            assert await wait_for(lambda: _composer_reads(agent, w, "half typed"), timeout=5)
            await _idle(agent, w)
            await _ticks()
            assert await _submitted(agent, w) == [] and (await c.call("get", id=w))["wakes"] == []
            # …and rings once the composer is empty again (whoever was typing sent their words)
            await asyncio.to_thread(agent.tmux.send_key, w, "Enter")
            assert await wait_for(lambda: _has(agent, w, LINE_1), timeout=6)

            # a wrap-up under way: the wrap-up is typed, the session settles, mail rings nothing
            await agent.rpc_hook(w, state="working")
            await c.call("send", id=w, text="wrap up now", wrapup=True)
            assert (await c.call("get", id=w))["wrapup_at"]
            await ld.call("msg", to=w, text="two")
            await _idle(agent, w)
            await _ticks()
            assert "SUBMITTED " + mail.unread_line(2) not in await _submitted(agent, w)
            # a plain send is a run carrying on: the stamp goes, and the next idle rings
            await c.call("send", id=w, text="carry on")
            assert (await c.call("get", id=w))["wrapup_at"] is None
            await agent.rpc_hook(w, state="working")
            await _idle(agent, w)
            assert await wait_for(lambda: _has(agent, w, "SUBMITTED " + mail.unread_line(2)), timeout=6)

            # a spent budget: the mail lands, nothing rings, the watermark stays
            monkeypatch.setattr(mail, "WAKE_BUDGET", 0)
            mark = (await c.call("get", id=w))["mail_decided"]
            await ld.call("msg", to=w, text="three")
            await agent.rpc_hook(w, state="working")
            await _idle(agent, w)
            await _ticks()
            line_3 = "SUBMITTED " + mail.unread_line(3)
            assert line_3 not in await _submitted(agent, w)
            assert (await c.call("get", id=w))["mail_decided"] == mark
            monkeypatch.setattr(mail, "WAKE_BUDGET", 30)  # the window refilled: the same mail rings
            assert await wait_for(lambda: _has(agent, w, line_3), timeout=6)

        # a person's session is never rung
        (tmp_path / "p").mkdir()
        p = (await c.call("create", name="p", dir=str(tmp_path / "p"), adapter="composer0"))["id"]
        assert await wait_for(lambda: _painted(agent, p), timeout=5)
        await _idle(agent, p)
        await c.call("msg", to=p, text="for the person's session")
        await _ticks()
        assert await _submitted(agent, p) == []


async def test_a_ring_never_types_into_the_middle_of_a_send(agent, composerstubs, tmp_path, monkeypatch):
    """TD-094: a `send` holds the pane from its paste to its confirmed submit. The send clears a
    wrap-up stamp before it types, and a ring whose tick read the composer in that gap found it
    empty, was decided, and pasted into the middle of the send's text — one submitted line, and
    mail the watermark had passed, so it never rang again. Here the send's paste is held back for
    several ticks with mail waiting on a hook-idle worker: the ring waits for the send and then
    rings on its own line."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        async with LocalClient(caller=lead) as ld:
            await c.call("send", id=w, text="wrap up now", wrapup=True)
            await ld.call("msg", to=w, text="one")
            await _idle(agent, w)
            await _ticks()
            assert await _submitted(agent, w) == ["SUBMITTED wrap up now"]
            paste = agent.tmux.paste

            def slow_paste(sid: str, text: str) -> None:
                if text == "carry on":
                    time.sleep(6 * FAST_TICK)  # the ticks in this gap see an empty composer
                paste(sid, text)

            monkeypatch.setattr(agent.tmux, "paste", slow_paste)
            await c.call("send", id=w, text="carry on")
            assert await wait_for(lambda: _has(agent, w, LINE_1), timeout=6), "the doorbell never rang"
            assert await _submitted(agent, w) == ["SUBMITTED wrap up now", "SUBMITTED carry on", LINE_1]


async def test_a_ring_that_will_not_submit_is_tried_once_more_then_recorded(
    agent, composerstubs, tmp_path, monkeypatch, capsys
):
    """A pane that swallows every Enter: the first ring sticks, the retry finds the line still in
    the composer and types nothing more, and the failure is written to the record — once, and
    charged nothing, since a ring counts once it is typed (§4.10, TD-2592)."""
    monkeypatch.setattr("sessionorc.agent_common.SUBMIT_SECONDS", 0.3)
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w", adapter="composer2")
        lead = await _lead(c, tmp_path, w)
        await _idle(agent, w)
        async with LocalClient(caller=lead) as ld:
            await ld.call("msg", to=w, text="one")

            async def failed() -> dict | None:
                return (await c.call("get", id=w))["doorbell_failed"]

            assert await wait_for(failed, timeout=10), "the second failure was never recorded"
            assert "prompt-stuck" in (await failed())["error"]
            await _ticks()
            assert await _submitted(agent, w) == []
            tail = await agent.rpc_tail(w, 5)
            assert sum(t.count("unread messages") for t in tail) == 1, "the line was typed more than once"
            assert (await c.call("get", id=w))["wakes"] == []
            # where the sender reads it: its members in `ao status -v`
            capsys.readouterr()
            assert await asyncio.to_thread(cli.main, ["status", "-v"]) == 0
            assert re.search(r"doorbell failed \S+: prompt-stuck", capsys.readouterr().out)


async def _answer_ring(agent, w: str, k: int, n: int, *, read: bool = False) -> None:
    """The bell's `k`th line, with `n` unread, is submitted; its turn runs — reading its inbox or not —
    and its `Stop` reports idle: one ring, judged at that Stop (§4.10, TD-347). The count of lines is
    the test's to keep, since a ring answered with nothing read is rung again at once (TD-1488)."""

    async def rung() -> bool:
        got = await _submitted(agent, w)
        return len(got) >= k and got[k - 1] == "SUBMITTED " + mail.unread_line(n) and w not in agent._ringing

    assert await wait_for(rung, timeout=6), f"ring {k} never came"
    await agent.rpc_hook(w, state="working", prompt=True)  # the ring's UserPromptSubmit
    if read:
        async with LocalClient(caller=w) as me:
            await me.call("inbox", unread=True)
    await _idle(agent, w)


async def _next_second() -> None:
    """Into the next whole second: a read is stamped in whole seconds and a ring in the read's own second counts
    as answered by it (§4.10, TD-2592), so a ring meant to come after a read waits for the clock."""
    await asyncio.sleep(1.02 - datetime.now(UTC).microsecond / 1e6)


async def test_a_ring_answered_with_nothing_read_is_rung_again_in_the_next_stretch(agent, composerstubs, tmp_path):
    """TD-1488: on 2026-11-05 a seat's `ao inbox` was refused by its tool's permission check, the ring's
    turn ended with the mail unread, and the next ring came 4.5 hours later with new mail — the ring had
    covered the mail, and a ring was rung only for mail past that watermark. A ring answered by a turn
    that read nothing is now rung again in the next idle stretch: the same mail, the same count, charged
    as a ring, `covered: 0`, the watermark where it was. A turn that reads ends it (design §4.10)."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        await _idle(agent, w)
        async with LocalClient(caller=lead) as ld:
            await ld.call("msg", to=w, text="one")
            await _answer_ring(agent, w, 1, 1)  # the read failed: nothing read

            async def again() -> bool:
                return await _submitted(agent, w) == [LINE_1, LINE_1] and w not in agent._ringing

            assert await wait_for(again, timeout=6), "a ring answered with nothing read was never rung again"
            rec = await c.call("get", id=w)
            decided = rec["mail_decided"]
            assert [(x["charged"], x["covered"], x["via"]) for x in rec["wakes"]] == [
                (True, 1, "doorbell"),
                (True, 0, "doorbell"),
            ]
            assert len(mail.doorbell_run(agent.sessions[w])) == 2  # read from the record (TD-2592)
            await agent.rpc_hook(w, state="working", prompt=True)
            async with LocalClient(caller=w) as me:
                await me.call("inbox", unread=True)
            await _idle(agent, w)
            await _ticks()
            assert await _submitted(agent, w) == [LINE_1, LINE_1], "a read ends it"
            assert mail.doorbell_run(agent.sessions[w]) == []
            assert (await c.call("get", id=w))["mail_decided"] == decided


async def test_three_rings_answered_with_nothing_read_hold_the_bell_until_a_read(
    agent, composerstubs, tmp_path, capsys
):
    """TD-343's seat was rung by each fresh entry and answered every ring by re-saying it was
    holding, some thirty turns. After `DOORBELL_HELD` rings in a row each answered by a turn that
    left its unread count no lower, the record carries `doorbell_held` and the bell is silent for
    it whatever lands; `ao inbox` marking an entry read lifts it (design §4.10, TD-347). The run is
    read from the record: the doorbell wakes later than its last read (TD-2592)."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        await _idle(agent, w)
        async with LocalClient(caller=lead) as ld:
            # a read in the run ends it: an unread ring, the same mail rung again and answered by a read
            await ld.call("msg", to=w, text="mail 1")
            await _answer_ring(agent, w, 1, 1)
            await _answer_ring(agent, w, 2, 1, read=True)
            assert mail.doorbell_run(agent.sessions[w]) == [] and agent.sessions[w].doorbell_held is None
            await _next_second()  # a ring in the read's own second would count as answered by it
            # three rings in a row with nothing read: one entry, rung again after each turn (TD-1488)
            await ld.call("msg", to=w, text="mail 2")
            for k in (3, 4, 5):
                await _answer_ring(agent, w, k, 1)

            async def held() -> dict | None:
                return (await c.call("get", id=w))["doorbell_held"]

            assert await wait_for(held, timeout=6), "three unread rings never held the bell"
            assert (await held())["rings"] == mail.DOORBELL_HELD
            assert agent._bell_blocked(agent.sessions[w], datetime.now(UTC)) == "holding its mail unread"
            rung = await _submitted(agent, w)
            await ld.call("msg", to=w, text="mail 3")
            await _ticks()
            assert await _submitted(agent, w) == rung, "the bell is silent while held"
            # `ao status -v` says it on the mail line
            capsys.readouterr()
            assert await asyncio.to_thread(cli.main, ["status", "-v"]) == 0
            assert "mail:   2 unread · doorbell held · 3 unread rings" in capsys.readouterr().out
            # a read lifts it, and the next mail rings again
            async with LocalClient(caller=w) as me:
                await me.call("inbox", unread=True)
            assert agent.sessions[w].doorbell_held is None
            await ld.call("msg", to=w, text="mail 4")

            async def rung_again() -> bool:
                return (await _submitted(agent, w))[len(rung) :] == [LINE_1]

            assert await wait_for(rung_again, timeout=6), "a read lifted the hold, and the next mail rings"


async def test_a_persons_send_lifts_a_held_doorbell(agent, composerstubs, tmp_path):
    """A person's act toward the session refills its budget and lifts the mark (§4.10 *Time and a
    person's act*, TD-347)."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        await _idle(agent, w)
        async with LocalClient(caller=lead) as ld:
            await ld.call("msg", to=w, text="mail 1")
            for k in (1, 2, 3):
                await _answer_ring(agent, w, k, 1)

        async def held() -> bool:
            return bool(agent.sessions[w].doorbell_held)

        assert await wait_for(held, timeout=6), "three unread rings never held the bell"
        await c.call("send", id=w, text="read your mail")
        assert agent.sessions[w].doorbell_held is None and mail.doorbell_run(agent.sessions[w]) == []


def _pause(s) -> None:
    """The usage gate's mark, as its tick writes one (`agent_tick`), its pause line already sent: the gate's own pass
    leaves it standing, types nothing and moves no `rev` until `RESUME_MIN` has passed."""
    at = datetime.now(UTC).isoformat()
    s.gated = {"profile": s.profile, "label": "5h", "pct": 95, "line": 90, "since": at, "next": None, "sent_at": at}


def _while_the_ring_reads(agent, monkeypatch, sid: str, change) -> list[int]:
    """Run `change` on the record inside the ring's own read of the composer (TD-2630): the ring's pane read, made
    while a ring of `sid` is under way, with the tick's own look already passed. A field set there moves no `rev`,
    so only the ring's second look after the read can see it. Returns the count of reads it changed."""
    capture, seen = agent.tmux.capture_tail, []

    def read(name: str, lines: int = 8, raw: bool = False, **kw):
        tail = capture(name, lines, raw, **kw)
        if name == sid and raw and name in agent._ringing:
            change(agent.sessions[sid])
            seen.append(1)
        return tail

    monkeypatch.setattr(agent.tmux, "capture_tail", read)
    return seen


async def test_a_ring_types_nothing_once_the_usage_gate_paused_it_during_the_read(
    agent, composerstubs, tmp_path, monkeypatch
):
    """TD-2630: the usage gate's pause lands while a first ring reads the composer. It moves no `rev`, and the
    weigh does not read `gated`, so the ring's second look (`_bell_blocked` after the read) is what keeps the line
    out of the pane (§4.10: mail never pushes a session past a usage pause)."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        seen = _while_the_ring_reads(agent, monkeypatch, w, _pause)
        await _idle(agent, w)
        rev = agent.sessions[w].rev
        async with LocalClient(caller=lead) as ld:
            await ld.call("msg", to=w, text="one")
            assert await wait_for(lambda: bool(seen), timeout=6), "no ring read the composer"
            await _ticks()
            assert agent.sessions[w].rev == rev, "the pause moved rev: the test no longer reaches the second look"
            assert await _submitted(agent, w) == [] and (await c.call("get", id=w))["wakes"] == []


async def test_a_retry_types_nothing_once_the_usage_gate_paused_it_during_the_read(
    agent, composerstubs, tmp_path, monkeypatch
):
    """TD-2630: a first ring whose paste tmux refused leaves the composer empty and is tried again. The retry decides
    no wake before its read, and the usage gate pauses it while it reads the composer: the second look keeps the
    line out. A person's takeover in that read is caught by the weigh too (`mail_wakes`), and a stop time moves `rev`
    on its own tick, so the pause is the change only the second look sees. Lifted, the same retry rings."""
    async with LocalClient() as c:
        w = await _worker(agent, c, tmp_path, "w")
        lead = await _lead(c, tmp_path, w)
        paste, refused = agent.tmux.paste, []

        def refuse_once(sid: str, text: str) -> None:
            if sid == w and "unread" in text and not refused:
                refused.append(text)
                raise RuntimeError("tmux refused the paste")
            paste(sid, text)

        monkeypatch.setattr(agent.tmux, "paste", refuse_once)
        paused = {"on": False}

        def at_the_retry(s) -> None:
            if refused and not paused["on"]:
                _pause(s)
                paused["on"] = True

        _while_the_ring_reads(agent, monkeypatch, w, at_the_retry)
        await _idle(agent, w)
        rev = agent.sessions[w].rev
        async with LocalClient(caller=lead) as ld:
            await ld.call("msg", to=w, text="one")
            assert await wait_for(lambda: paused["on"], timeout=6), "the retry never read the composer"
            await _ticks()
            assert agent.sessions[w].rev == rev, "the pause moved rev: the test no longer reaches the second look"
            assert await _submitted(agent, w) == [] and (await c.call("get", id=w))["wakes"] == []
            # the pause lifted, the same stretch's retry rings: the test's ring was a real one
            agent.sessions[w].gated = None
            assert await wait_for(lambda: _has(agent, w, LINE_1), timeout=6), "the retry never rang"
