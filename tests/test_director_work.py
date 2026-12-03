"""TD-1934, design §4.9b *The director works for the person* (its base), §6 rule 3 `watch`, §5 `director.work` and
`director.watch`, §4.8 the `work` grant, §4.7 `ao msg`'s director options, `ao board list` and `ao inbox
--person-questions`, §4.5 screen 6 (the director's rows), §4.5a the Director card's **work** control."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks
from design_doc import section

from sessionorc import director_work, reports, workorders
from sessionorc import settings as settings_mod
from sessionorc.agent_common import FILL_CEILING, RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, MailEntry, now_iso
from shiftlead.ui import queue as ui_queue
from shiftlead.ui.settings_page import director_card

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


def _reading(prs=(), entries=(), lines=(), at="2026-12-03T10:00:00Z") -> dict:
    """One repo's reading, `shiftlead`, as the host agent keeps it."""
    return {
        "/r/shiftlead": {
            "name": "shiftlead",
            "root": "/r/shiftlead",
            "at": at,
            "prs": {
                "at": at,
                "open": [{"number": n, "head": h, "checks": "green", "prechecked": True} for n, h in prs],
            },
            "ledger": {"at": at, "entries": [{"id": i} for i in entries], "path": "docs/ledger"},
            "boards": {
                "today": at[:10],
                "boards": [{"root": "/r/shiftlead", "items": [{"key": k, "kind": kind, **x} for k, kind, x in lines]}],
            },
        }
    }


# -- pure: settings, refs, the digest, the board list -----------------------------------------------------------


def test_work_is_off_and_the_watch_an_hour_by_default():
    d = settings_mod.director({})
    assert (d["work"], d["watch"]) == ("off", "1h") and not settings_mod.director_works({})
    on = {"director": {"work": True, "watch": "90m"}}
    assert settings_mod.director(on)["watch"] == "90m" and settings_mod.director_works(on)
    with pytest.raises(ValueError, match="director.work is on or off"):
        settings_mod.parse_director({"work": "maybe"})
    with pytest.raises(ValueError, match="director.watch is a duration"):
        settings_mod.parse_director({"watch": "soon"})


def test_a_director_ref_is_a_board_key_an_entry_a_pr_or_a_gap_key():
    kinds = [director_work.parse(r) for r in ("board:0a1b2c3d", "shiftlead#TD-12", "shiftlead#4081", "x#gap:no-check")]
    assert [(p.kind, p.repo, p.key) for p in kinds] == [
        ("board", None, "board:0a1b2c3d"),
        ("entry", "shiftlead", "TD-12"),
        ("pr", "shiftlead", "4081"),
        ("gap", "x", "no-check"),
    ]
    assert director_work.parse("TD-12") is None and director_work.parse("shiftlead#gap:Bad Slug") is None


def test_a_director_ask_ends_on_not_now():
    assert director_work.not_now_last(["File it (default) — I file it", "Not now — nothing is filed"])
    assert not director_work.not_now_last(["Not now — nothing is done", "Go — I do it"])
    assert not director_work.not_now_last([])


def test_the_digest_reads_named_fields_never_a_readings_times():
    one = director_work.watch_digest(
        _reading(prs=[(5, "a")], entries=["TD-1"], lines=[("board:00000001", "act", {})]), []
    )
    later = _reading(prs=[(5, "a")], entries=["TD-1"], lines=[("board:00000001", "act", {})], at="2026-12-03T11:00:00Z")
    assert director_work.watch_digest(later, []) == one, "a new time alone is no change"
    assert director_work.watch_digest(_reading(prs=[(5, "b")], entries=["TD-1"]), []) != one, "a new head is"
    assert director_work.watch_digest(_reading(prs=[(5, "a")], entries=["TD-1"]), ["m-1"]) != one


def test_ao_board_list_lists_open_lines_only():
    got = workorders.open_lines(
        _reading(
            lines=[
                ("board:00000001", "act", {"text": "**Do it.** now", "due": "2026-12-04"}),
                ("board:00000002", "decide", {"text": "decided", "decided": {"text": "Go", "date": "2026-12-01"}}),
                ("board:00000003", "fyi", {"text": "closed", "closed": {"date": "2026-12-01", "why": ""}}),
            ]
        )
    )
    assert [(x["key"], x["repo"], x["kind"], x["due"]) for x in got] == [
        ("board:00000001", "shiftlead", "act", "2026-12-04")
    ]
    assert workorders.open_lines(_reading(lines=[("board:00000001", "act", {})]), "other") == []


def test_refs_close_from_the_readings_and_a_gap_only_note_by_its_days_alone():
    r = _reading(prs=[(5, "a")], entries=["TD-1"], lines=[("board:00000001", "act", {})])
    assert not director_work.refs_closed(["shiftlead#5", "shiftlead#TD-1"], r)
    assert not director_work.refs_closed(["shiftlead#5", "shiftlead#TD-2"], r), "one still open keeps it"
    assert director_work.refs_closed(["shiftlead#6", "shiftlead#TD-2", "board:00000009"], r)
    assert not director_work.refs_closed(["shiftlead#gap:x"], r)
    assert not director_work.refs_closed(["other#6"], r), "no reading answers: unknown, never closed"


def test_a_director_note_draws_on_its_first_abouts_card_else_the_inbox():
    index = {"shiftlead#TD-7": ("card-7", "shiftlead#TD-7")}
    inbox = {"home": "inbox", "on_card": "", "on_row": "", "mentions": [], "tied": None}
    on = ui_queue.director_home({"shows": "fyi", "abouts": ["shiftlead#TD-7", "shiftlead#4"]}, index, inbox)
    assert (on["home"], on["on_card"]) == ("queue", "card-7")
    assert ui_queue.director_home({"shows": "watch", "abouts": ["shiftlead#TD-9"]}, index, inbox) is inbox
    assert ui_queue.director_home({"shows": "fyi", "abouts": ["shiftlead#gap:x"]}, index, inbox) is inbox
    assert ui_queue.want_of({"shows": "recommend", "kind": "note"}, "") == "read"
    assert ui_queue.want_of({"shows": "watch", "kind": "note"}, "") == "read"


def test_the_director_cards_work_control():
    row = next(
        line
        for line in section("4.5a").splitlines()
        if line.startswith("| Settings page: **Director** card, working for you | **work**, **delegate**")
    )
    assert "`director.work`" in row and "`director.watch`" in row
    card = director_card(True, {"level": "conservative", "work": "on", "watch": "2h"}, [])
    assert (card["work"], card["watch"], card["watch_default"]) == (True, "2h", "1h")
    off = director_card(True, {"level": "conservative"}, [])
    assert (off["work"], off["watch"]) == (False, "")


# -- the agent: the grant, the watch, the sends ------------------------------------------------------------------


async def _director(agent, person, tmp_path) -> str:
    (tmp_path / "director").mkdir(exist_ok=True)
    got = await person.call(
        "create", **SHELL, name="director", dir=str(tmp_path / "director"), prompt="brief", seat={"trigger": "prompt"}
    )
    return got["id"]


def _work(on: bool, watch: str = "1h") -> None:
    settings_mod.save({"director": {"work": "on" if on else "off", "watch": watch}})


async def test_the_work_grant_follows_the_setting_and_never_set_grants(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        assert "work" in rec.capabilities
        _work(False)
        await agent._director_work_pass(rec)
        assert "work" not in rec.capabilities
        with pytest.raises(AgentError, match="unknown grant work"):
            await person.call("set_grants", id=d, add=["work"])
        await person.call("kill", id=d)


async def test_the_watch_is_due_on_a_change_after_the_interval_and_at_once_on_the_persons_word(agent, tmp_path):
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        records = list(agent._graph().values())
        assert agent._watch_cause(rec, records, now) is None, "off: no watch"
        _work(True)
        agent._repos = _reading(prs=[(5, "a")])
        first = agent._watch_cause(rec, records, now)
        assert first["by"] == "watch", "none yet: at once"
        rec.watch_seen = {"at": now_iso(), "digest": first["seen"], "was": None}
        assert agent._watch_cause(rec, records, now + timedelta(hours=2)) is None, "nothing changed"
        agent._repos = _reading(prs=[(5, "a")], at="2026-12-03T12:00:00Z")
        assert agent._watch_cause(rec, records, now + timedelta(hours=2)) is None, "a new time alone"
        agent._repos = _reading(prs=[(5, "b")])
        assert agent._watch_cause(rec, records, now + timedelta(minutes=10)) is None, "before the interval"
        assert agent._watch_cause(rec, records, now + timedelta(hours=2))["by"] == "watch"
        # at once: the person's answer to one of its asks
        ask = MailEntry(id="m-a1", from_=d, to=[PERSON], at=now_iso(), kind="ask", text="q")
        rec.outbox.append(ask)
        rec.watch_seen = {"at": (now - timedelta(minutes=1)).isoformat(), "digest": "x"}
        reply = MailEntry(id="m-r1", from_=PERSON, to=[d], at=now_iso(), kind="reply", text="yes", reply_to="m-a1")
        rec.inbox.append(reply)
        assert agent._watch_cause(rec, records, now + timedelta(minutes=1))["by"] == "watch"
        # never past all but one of its fills in the hour
        rec.restarts = [{"why": "fill", "at": now_iso()} for _ in range(FILL_CEILING - 1)]
        assert agent._watch_cause(rec, records, now + timedelta(minutes=1)) is None
        await person.call("kill", id=d)


async def test_with_work_off_a_file_it_alone_makes_a_filing_watch(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(False)
        ask = MailEntry(id="m-g1", from_=d, to=[PERSON], at=now_iso(), kind="ask", text="q", about="x#gap:y")
        ask.abouts = ["x#gap:y"]
        ask.answers = ["File it (default) — I file it in x", "Not now — nothing is filed"]
        rec.outbox.append(ask)
        rec.inbox.append(
            MailEntry(id="m-r", from_=PERSON, to=[d], at=now_iso(), kind="reply", text="", reply_to="m-g1", answer=0)
        )
        got = agent._watch_cause(rec, list(agent._graph().values()), datetime.now(UTC))
        assert got == {"by": "watch", "filing": ["m-g1"]}
        await person.call("kill", id=d)


async def _send(agent, d, **kw):
    return (await agent.rpc_msg(caller=d, to=["person"], **kw))["entry"]


@pytest.fixture
def live(monkeypatch):
    states: dict[str, tuple[str, str]] = {}
    monkeypatch.setattr(director_work, "live", lambda p, named, here: states.get(p.ref, ("open", "")))
    return states


async def test_each_director_send_refusal(agent, tmp_path, live):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path)))["id"]
        rec = agent.sessions[d]
        # a non-director's --shows or second --about
        with pytest.raises(RpcError, match="--shows is the director seat's alone"):
            await agent.rpc_msg(caller=w, to=["person"], text="x", shows="fyi", about="shiftlead#TD-1")
        with pytest.raises(RpcError, match="second --about"):
            await agent.rpc_msg(caller=w, to=["person"], text="x", about=["shiftlead#TD-1", "shiftlead#TD-2"])
        # director.work off
        _work(False)
        with pytest.raises(RpcError, match="director.work is off"):
            await _send(agent, d, text="x", shows="fyi", about="shiftlead#TD-1")
        _work(True)
        await agent._director_work_pass(rec)
        with pytest.raises(RpcError, match="name what they are about"):
            await _send(agent, d, text="x", shows="fyi")
        live["shiftlead#4081"] = ("closed", "merged")
        with pytest.raises(RpcError, match="stale about: shiftlead#4081 merged"):
            await _send(agent, d, text="x", shows="fyi", about=["shiftlead#TD-1", "shiftlead#4081"])
        live["board:0000000a"] = ("unknown", "")
        with pytest.raises(RpcError, match="unknown about: board:0000000a"):
            await _send(agent, d, text="x", shows="fyi", about="board:0000000a")
        live["far#gap:x"] = ("unknown", "")  # a gap key in a repo not checked out here
        with pytest.raises(RpcError, match="unknown about: far#gap:x"):
            await _send(agent, d, text="x", shows="fyi", about="far#gap:x")
        with pytest.raises(RpcError, match="ends on the answer that does nothing"):
            await _send(agent, d, kind="ask", text="Go?", about="shiftlead#TD-1", answers=["Go — I do it"])
        with pytest.raises(RpcError, match="no open question"):
            await _send(agent, d, text="x", shows="recommend", about="shiftlead#TD-1")
        with pytest.raises(RpcError, match="no open question"):
            await _send(agent, d, kind="note", text="x", shows="recommend", about="shiftlead#TD-1", reply_to="m-none")
        with pytest.raises(RpcError, match="a watch names at least one ref"):
            await _send(agent, d, text="x", shows="watch", about="shiftlead#gap:y")
        sent = await _send(agent, d, text="It waits on the review of the fix.", shows="watch", about="shiftlead#TD-1")
        held = next(e for e in agent.person_inbox if e.id == sent["id"])
        assert (held.shows, held.abouts) == ("watch", ["shiftlead#TD-1"])
        with pytest.raises(RpcError, match=f"already open: {sent['id']}"):
            await _send(agent, d, text="Still waiting.", shows="watch", about="shiftlead#TD-1")
        for sid in (d, w):
            await person.call("kill", id=sid)


async def test_recommend_joins_a_question_and_notes_close_as_designed(agent, tmp_path, live):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        agent._repos = _reading(entries=["TD-1"], lines=[("board:0000000b", "decide", {"text": "Which?"})])
        q = MailEntry(id="m-q", from_="ao-seat", to=[PERSON], at=now_iso(), kind="ask", text="Which?")
        agent.person_inbox.append(q)
        by_reply = await _send(agent, d, kind="note", text="Take A.", shows="recommend", about="shiftlead#TD-1",
                               reply_to="m-q")  # fmt: skip
        by_line = await _send(agent, d, text="Take B.", shows="recommend", about="board:0000000b")
        fyi = await _send(agent, d, text="It merged.", shows="fyi", about="shiftlead#TD-1")
        watch = await _send(agent, d, text="It waits.", shows="watch", about="shiftlead#TD-1")
        joins = {e.id: e.joins for e in agent.person_inbox}
        assert (joins[by_reply["id"]], joins[by_line["id"]]) == ("m-q", "board:0000000b")
        q.closed_reason = "replied"
        agent._repos = _reading(entries=["TD-1"])
        await agent._director_notes(datetime.now(UTC))
        left = {e.id for e in agent.person_inbox}
        assert by_reply["id"] not in left and by_line["id"] not in left, "a recommend closes with its question"
        assert {fyi["id"], watch["id"]} <= left
        agent._repos = _reading(entries=[])
        await agent._director_notes(datetime.now(UTC))
        assert not {fyi["id"], watch["id"]} & {e.id for e in agent.person_inbox}, "every ref closed"
        # an fyi seven days old closes; a watch closes when director.work turns off
        gap = await _send(agent, d, text="Nobody filed this.", shows="fyi", about="shiftlead#gap:z")
        w2 = await _send(agent, d, text="It waits.", shows="watch", about=["shiftlead#gap:z", "other#4"])
        await agent._director_notes(datetime.now(UTC) + timedelta(days=director_work.FYI_DAYS))
        assert gap["id"] not in {e.id for e in agent.person_inbox}
        assert w2["id"] in {e.id for e in agent.person_inbox}, "its PR is no reading's: unknown, kept"
        _work(False)
        await agent._director_notes(datetime.now(UTC))
        assert w2["id"] not in {e.id for e in agent.person_inbox}
        await person.call("kill", id=d)


async def test_a_depth_refused_send_leaves_the_watch_as_it_was(agent, tmp_path, live, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        rec.watch_seen = {"at": now_iso(), "digest": "new", "was": "old"}

        def full(sender, *, question):
            raise RpcError("the person inbox holds 12 FYIs: the person is away")

        monkeypatch.setattr(agent, "_check_person_depth", full)
        with pytest.raises(RpcError, match="the person inbox holds"):
            await _send(agent, d, text="It merged.", shows="fyi", about="shiftlead#TD-1")
        assert rec.watch_seen["digest"] == "old"
        await person.call("kill", id=d)


async def test_turning_work_off_closes_the_running_watch_fill(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        rec.watch_seen = {"at": now_iso(), "digest": "x"}  # this run is its watch fill's
        _work(False)
        assert await agent._director_work_pass(rec)
        assert agent.sessions[d].state in ("closed", "exited")


async def test_person_questions_are_the_director_seats_read_alone(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path)))["id"]
        agent.person_inbox.append(MailEntry(id="m-q", from_=w, to=[PERSON], at=now_iso(), kind="ask", text="Which?"))
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        got = await agent.rpc_inbox(caller=d, person_questions=True)
        assert [(q["id"], q["from"], q["kind"]) for q in got["questions"]] == [("m-q", w, "ask")]
        assert agent.person_inbox[-1].read_at is None, "marks nothing"
        with pytest.raises(RpcError, match="director seat's read"):
            await agent.rpc_inbox(caller=w, person_questions=True)
        _work(False)
        with pytest.raises(RpcError, match="director.work is off"):
            await agent.rpc_inbox(caller=d, person_questions=True)
        for sid in (d, w):
            await person.call("kill", id=sid)
