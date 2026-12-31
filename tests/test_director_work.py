"""TD-1934, design §4.9b *The director works for the person* (its base), §6 rule 3 `watch`, §5 `director.work` and
`director.watch`, §4.8 the `work` grant, §4.7 `ao msg`'s director options, `ao board list` and `ao inbox
--person-questions`, §4.5 screen 6 (the director's rows), §4.5a the Director card's **work** control."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from _v3board import ref_of, write_board
from conftest import park_ticks
from design_doc import section

from sessionorc import director_work, ledger, reports, workorders
from sessionorc import settings as settings_mod
from sessionorc.agent_common import FILL_CEILING, RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, MailEntry, now_iso
from shiftlead.ui import queue as ui_queue
from shiftlead.ui.settings_page import director_card

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}


@pytest.fixture(autouse=True)
def _fills(request, monkeypatch):
    """A fill on a switched home picks its login from the record's list (`test_director_on_login`'s); here it replays
    its launch as it stands."""
    if "agent" in request.fixturenames:
        monkeypatch.setattr(request.getfixturevalue("agent"), "_builtin_login", AsyncMock(return_value={}))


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
            "ledger": {
                "at": at,
                "entries": [{"id": i, "status": "open"} if isinstance(i, str) else i for i in entries],
                "path": "docs/ledger",
            },
            "boards": {
                "today": at[:10],
                "at": at,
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
    # review of #5164, finding 2: a ref filed or opened after the reading was taken is not read closed from it
    sent = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
    assert not director_work.refs_closed(["shiftlead#TD-5"], r, sent)
    assert not director_work.refs_closed(["shiftlead#9"], r, sent)
    assert not director_work.refs_closed(["board:00000009"], r, sent)
    assert director_work.refs_closed(["shiftlead#TD-5", "shiftlead#9", "board:00000009"], r, sent - timedelta(hours=1))
    assert not director_work.refs_closed(["shiftlead#TD-1"], r, sent), "one listed is open whatever its age"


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
    # `groom` off: the seed's pass, due on a director never groomed, is test_prefs_groom's
    settings_mod.save({"director": {"work": "on" if on else "off", "watch": watch, "groom": "off"}})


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
    # `again`: these tests send the same words twice to meet the director's checks, which a repeat would fold into
    # the first send unchecked (§4.10 *What survives a restart and a dropped link*, TD-2541)
    return (await agent.rpc_msg(caller=d, to=["person"], **{"again": True, **kw}))["entry"]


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
        fresh = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()  # a reading taken after the sends
        agent._repos = _reading(entries=["TD-1"], at=fresh)
        await agent._director_notes(datetime.now(UTC))
        left = {e.id for e in agent.person_inbox}
        assert by_reply["id"] not in left and by_line["id"] not in left, "a recommend closes with its question"
        assert {fyi["id"], watch["id"]} <= left
        agent._repos = _reading(entries=[])  # taken before the sends: it never reads them closed (review of #5164)
        await agent._director_notes(datetime.now(UTC))
        assert {fyi["id"], watch["id"]} <= {e.id for e in agent.person_inbox}, "a reading older than the send"
        agent._repos = _reading(entries=[], at=fresh)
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


# -- the review of #5164: each finding's test -------------------------------------------------------------------


def test_a_board_key_closes_only_once_every_repos_board_was_read():
    """Finding 2: a board key names its line on whichever board holds it, so one repo's board unread leaves it
    unknown — never closed because another repo's board was read."""
    r = _reading(lines=[("board:00000001", "act", {})])
    other = {"/r/other": {"name": "other", "root": "/r/other", "boards": {"error": "unreadable"}}}
    assert director_work.ref_open(director_work.parse("board:00000009"), r) is False, "every board read"
    assert director_work.ref_open(director_work.parse("board:00000009"), {**r, **other}) is None
    assert director_work.ref_open(director_work.parse("board:00000001"), {**r, **other}) is True
    assert not director_work.refs_closed(["board:00000009"], {**r, **other})
    absent = {"/r/other": {"name": "other", "root": "/r/other"}}
    assert director_work.ref_open(director_work.parse("board:00000009"), {**r, **absent}) is None


def test_the_digest_sees_an_entrys_status_and_the_ledger_reading_carries_it():
    """Finding 5: the ledger reading's entries carry `status`, and a Status change is a change to the watch."""
    one = _reading(entries=[{"id": "TD-1", "status": "open"}])
    two = _reading(entries=[{"id": "TD-1", "status": "resolved"}])
    assert director_work.watch_digest(one, []) != director_work.watch_digest(two, [])
    text = (
        "## TD-1: A thing\n\n**Priority:** Low\n**Type:** debt\n**Added:** 2026-12-01\n**Owner:** grinder\n"
        "**Kind:** build\n**Status:** Open\n\n**Why:** x\n"
    )
    assert [(e["id"], e["status"]) for e in ledger.entries(text)] == [("TD-1", "open")]


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


OPEN_LINE = "- [ ] act 2026-10-01 (session n/a) — **Rotate the token.** Context: TD-1. Due: 2026-10-02."
DECIDED_LINE = (
    "- [ ] decide 2026-10-01 (session n/a) — **Keep the backup?** Context: TD-1. Due: 2026-10-02. "
    "Answers: keep | drop. Decided: keep (2026-10-03)."
)


@pytest.fixture
def origin_repo(tmp_path):
    """A repo checked out from a real origin: TD-1 open and TD-2 archived in a split ledger, a board with one open
    line and one decided — what `director_work.live` reads at the send, fetched now."""
    origin, seed, clone = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "shiftlead"
    _git("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    _git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=seed)
    _git("config", "user.name", "t", cwd=seed)
    led = seed / "docs" / "ledger"
    (led / "archive").mkdir(parents=True)
    (led / "TD-1.md").write_text("## TD-1: Open\n\n**Status:** Open\n")
    (led / "archive" / "TD-2.md").write_text("## TD-2: Closed\n\n**Status:** Resolved\n")
    write_board(seed, "\n".join(["# User Attention Board", "", "## Needs the user", "", OPEN_LINE, DECIDED_LINE, ""]))
    _git("add", "-A", cwd=seed)
    _git("commit", "-qm", "first", cwd=seed)
    _git("push", "-q", "origin", "main", cwd=seed)
    _git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    named = {"shiftlead": {"name": "shiftlead", "root": str(clone), "ledger": {"path": "docs/ledger"}}}
    return clone, named


def test_the_live_read_at_the_send_reads_origin_and_the_forge(origin_repo, monkeypatch):
    """Finding 7: `director_work.live` itself, with no fixture in its place — an entry and a board line from origin
    fetched now, a PR from the forge, and a gap key only where its repo is registered and checked out here."""
    clone, named = origin_repo
    here = [str(clone)]

    def state(ref: str, where=here, repos=named) -> tuple[str, str]:
        return director_work.live(director_work.parse(ref), repos, where)

    assert state("shiftlead#TD-1") == ("open", "")
    assert state("shiftlead#TD-2") == ("closed", "archived")
    assert state("shiftlead#TD-3") == ("unknown", "")
    assert state(ref_of(OPEN_LINE)) == ("open", "")
    assert state(ref_of(DECIDED_LINE)) == ("closed", "done or decided")
    assert state("board:0badf00d") == ("unknown", "")
    monkeypatch.setattr(reports, "pr_state_row", lambda root, n: {"state": "merged"} if n == 7 else None)
    assert state("shiftlead#7") == ("closed", "merged")
    assert state("shiftlead#8") == ("unknown", "")
    # a gap key: its repo registered and checked out on the home's host, else unknown
    assert state("shiftlead#gap:no-check") == ("open", "")
    assert state("shiftlead#gap:no-check", where=[]) == ("unknown", ""), "registered, checked out elsewhere"
    assert state("far#gap:no-check") == ("unknown", ""), "not registered"
    assert state("shiftlead#TD-1", where=[]) == ("unknown", ""), "an entry of a repo not checked out here"


async def test_a_gap_key_in_a_repo_not_checked_out_here_is_refused_by_the_real_read(agent, tmp_path):
    """Finding 7: the refusal through `ao msg` with the live read as built — the home's host checks out no repo."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        agent._repos = _reading()
        with pytest.raises(RpcError, match="unknown about: shiftlead#gap:x"):
            await _send(agent, d, text="Nobody filed this.", shows="fyi", about="shiftlead#gap:x")
        with pytest.raises(RpcError, match="unknown about: far#gap:x"):
            await _send(agent, d, text="Nobody filed this.", shows="fyi", about="far#gap:x")
        await person.call("kill", id=d)


async def test_a_done_note_closes_its_wait_on_the_thread(agent, tmp_path, live):
    """Finding 1: `--shows done --reply-to <the wait>` closes the wait and itself, on the wait's thread; one naming
    no open wait of the seat's is refused."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        agent._repos = _reading(entries=["TD-1"])
        wait = await _send(agent, d, text="It waits on the review.", shows="watch", about="shiftlead#TD-1")
        with pytest.raises(RpcError, match="ends one of your open waits"):
            await _send(agent, d, text="Done.", shows="done", about="shiftlead#TD-1")
        with pytest.raises(RpcError, match="ends one of your open waits"):
            await _send(agent, d, text="Done.", shows="done", reply_to="m-none")
        done = await _send(agent, d, text="The review passed: nothing waits.", shows="done", reply_to=wait["id"])
        assert done["root"] == wait["id"] and done["abouts"] == ["shiftlead#TD-1"]
        left = {e.id for e in agent.person_inbox}
        assert wait["id"] not in left and done["id"] not in left, "both closed, drawn nowhere"
        sent = {e.id: e for e in agent.sessions[d].outbox}
        assert sent[wait["id"]].closed_reason == "done"
        with pytest.raises(RpcError, match="ends one of your open waits"):
            await _send(agent, d, text="Again.", shows="done", reply_to=wait["id"])
        await person.call("kill", id=d)


async def test_a_watch_cause_after_a_fill_is_never_that_fills(agent, tmp_path):
    """Finding 3: an at-once cause that comes after a watch fill stamped `watch_seen` is due at once, whatever entry
    `seat_filled` keeps for that fill."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        records = list(agent._graph().values())
        _work(True)
        agent._repos = _reading(prs=[(5, "a")])
        first = agent._watch_cause(rec, records, now)
        assert first["since"] is None
        # the fill made for it: the cause kept on the record, the digest stamped
        filled = now - timedelta(minutes=5)
        rec.seat_filled = [{**first, "at": filled.isoformat()}]
        rec.watch_seen = {"at": filled.isoformat(), "digest": first["seen"], "was": None}
        assert agent._seat_due(rec, now, records) is None, "nothing new"
        ask = MailEntry(id="m-a1", from_=d, to=[PERSON], at=filled.isoformat(), kind="ask", text="q")
        rec.outbox.append(ask)
        at = (now - timedelta(minutes=1)).isoformat()
        rec.inbox.append(MailEntry(id="m-r1", from_=PERSON, to=[d], at=at, kind="reply", text="", reply_to="m-a1"))
        for later in (now, now + timedelta(hours=2), now + timedelta(hours=24)):
            due = agent._seat_due(rec, later, records)
            assert due is not None and due["by"] == "watch" and due["since"] == filled.isoformat()
        await person.call("kill", id=d)


async def test_already_asked_holds_thirty_days_past_the_mails_twelve_hours(agent, tmp_path, live):
    """Finding 4: the director's ask about a gap is kept in its outbox thirty days — dismissed or answered, its
    outcome reported — so *already asked* refuses the same gap, and `ao inbox --sent` lists it, all month."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        at = datetime.now(UTC) - timedelta(hours=13)
        ask = MailEntry(id="m-g", from_=d, to=[PERSON], at=at.isoformat(), kind="ask", text="File this?",
                        about="shiftlead#gap:x")  # fmt: skip
        ask.abouts = ["shiftlead#gap:x"]
        ask.closed_reason, ask.closed_at = "replied", at.isoformat()
        ask.outcome = {"state": "dropped", "text": "Not now", "at": at.isoformat()}  # its outcome reported
        now = datetime.now(UTC)
        assert agent._keep(ask, now, inbox=False), "13 h after it closed: kept"
        assert not agent._keep(ask, now + timedelta(days=30), inbox=False), "past thirty days: pruned"
        plain = MailEntry(id="m-p", from_=d, to=[PERSON], at=at.isoformat(), kind="ask", text="Go?",
                          about="shiftlead#TD-1")  # fmt: skip
        plain.closed_reason, plain.closed_at = "replied", at.isoformat()
        plain.outcome = dict(ask.outcome)
        assert not agent._keep(plain, now, inbox=False), "an ask about no gap keeps the mail's window"
        rec.outbox.append(ask)
        with pytest.raises(RpcError, match="already asked: m-g"):
            await _send(
                agent, d, kind="ask", text="File this?", about="shiftlead#gap:x",
                answers=["File it (default) — I file it", "Not now — nothing is filed"],
            )  # fmt: skip
        await person.call("kill", id=d)


def test_a_recommend_draws_under_its_question_and_a_board_key_note_on_its_lines_card():
    """Finding 6: a `recommend` leaves its own place and is drawn under the question it joins
    — a seat's ask by its id, a `decide` line by its key — wherever that row is; a note about a board line takes
    that line's home; either, where its question or line is drawn nowhere, keeps its own (the Inbox)."""
    card = {"home": "queue", "on_card": "card-7", "on_row": "shiftlead#TD-7", "mentions": [], "tied": None}
    inbox = {"home": "inbox", "on_card": "", "on_row": "", "mentions": [], "tied": None}
    ask = {"id": "m-q", "kind": "ask", "text": "Which?", **card}
    line = {"id": "board:/r:1", "row": "board", "key": "board:0000000b", "kind": "decide", **card}
    fyi_line = {"id": "board:/r:2", "row": "board", "key": "board:0000000c", "kind": "act", **inbox}
    rec_q = {"id": "m-1", "kind": "note", "shows": "recommend", "joins": "m-q", "text": "Take A.", **inbox}
    rec_l = {"id": "m-2", "kind": "note", "shows": "recommend", "joins": "board:0000000b", "text": "Take B.", **inbox}
    rec_gone = {"id": "m-3", "kind": "note", "shows": "recommend", "joins": "m-gone", "text": "Take C.", **inbox}
    on_line = {"id": "m-4", "kind": "note", "shows": "fyi", "abouts": ["board:0000000b"], "text": "Seen.", **inbox}
    on_inbox_line = {"id": "m-5", "kind": "note", "shows": "watch", "abouts": ["board:0000000c"], **card}
    out = {"needs": [ask, line, fyi_line], "fyi": [rec_q, rec_l, rec_gone, on_line, on_inbox_line], "snoozed": []}
    ui_queue.director_joins(out)
    assert ask["director_recommends"] == [{"id": "m-1", "text": "Take A.", "repo": ""}]
    assert line["director_recommends"] == [{"id": "m-2", "text": "Take B.", "repo": ""}]
    assert [e["id"] for e in out["fyi"]] == ["m-3", "m-4", "m-5"], "a joined recommend is drawn only under it"
    assert (rec_gone["home"], on_line["home"], on_line["on_card"]) == ("inbox", "queue", "card-7")
    assert on_line["tied"] == {"by": "about", "ref": "board:0000000b"}
    assert (on_inbox_line["home"], on_inbox_line["on_card"]) == ("inbox", ""), "its line is in the Inbox"


def test_a_director_ask_draws_by_its_first_about_never_its_words():
    """Review of #5164, finding 1 (§4.5 screen 6 *The director's mail to the person*): an `ask` is drawn as the
    director's notes are, by its first `--about` — a PR on its entry's card, a board key on its line's card, a gap
    key on none, whatever entry its words name."""
    index = {
        "shiftlead#TD-7": ("card-7", "shiftlead#TD-7"),
        "shiftlead#TD-9": ("card-9", "shiftlead#TD-9"),
        "pr:shiftlead#4081": ("card-7", "shiftlead#TD-7"),
    }
    base = {"id": "m-a", "kind": "ask", "from": "director", "to": [PERSON], "answers": ["Go — I go", "Not now — no"]}
    on_pr = ui_queue.item_home({**base, "about": "shiftlead#4081", "abouts": ["shiftlead#4081"]}, index, needs=True)
    assert (on_pr["home"], on_pr["on_card"], on_pr["tied"]) == (
        "queue", "card-7", {"by": "about", "ref": "shiftlead#TD-7"}
    )  # fmt: skip
    loose = ui_queue.item_home({**base, "about": "shiftlead#77", "abouts": ["shiftlead#77"]}, index, needs=True)
    assert (loose["home"], loose["on_card"]) == ("queue", "loose:shiftlead#77"), "a PR naming no entry: its loose card"
    gap = {**base, "about": "shiftlead#gap:x", "abouts": ["shiftlead#gap:x"], "text": "File this? See TD-9."}
    assert ui_queue.item_home(gap, index, needs=True)["home"] == "inbox", "a gap key: no card, never by its words"
    on_key = {**base, "about": "board:0000000b", "abouts": ["board:0000000b"], "text": "Which? TD-9"}
    homed = {**on_key, **ui_queue.item_home(on_key, index, needs=True)}
    assert homed["home"] == "inbox"
    line = {"id": "board:/r:1", "row": "board", "key": "board:0000000b", "kind": "decide", "home": "queue",
            "on_card": "card-7", "on_row": "shiftlead#TD-7", "mentions": [], "tied": None}  # fmt: skip
    out = {"needs": [line, homed], "snoozed": []}
    ui_queue.director_joins(out)
    assert (homed["home"], homed["on_card"], homed["tied"]) == (
        "queue",
        "card-7",
        {"by": "about", "ref": "board:0000000b"},
    )
    assert ui_queue.want_of(homed, "needs") != "read", "an ask is counted as a question is"


async def test_a_watch_fill_stamps_what_it_watches_at_the_fill_and_a_replay_carries_it(agent, tmp_path):
    """Review of #5164, findings 3 and 5: the fill stamps the digest read at the fill, not the one its due was first
    set on (a due that waited would be due again with nothing changed since the fill); a later replay carries it."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        _work(True)
        await person.call("kill", id=d)
        rec = agent.sessions[d]
        agent._repos = _reading(prs=[(5, "a")])
        waited = agent._watch_cause(rec, list(agent._graph().values()), datetime.now(UTC))
        agent._repos = _reading(prs=[(5, "b")])  # the reading moved while the due waited
        now_seen = agent._watch_digest(rec)
        assert now_seen != waited["seen"]
        rec.seat_due = {"at": now_iso(), **waited}
        await agent._fill(rec, datetime.now(UTC), list(agent._graph().values()))
        new = agent.sessions[d]
        assert new is not rec, "the fill was made"
        assert new.watch_seen["digest"] == now_seen, "the digest at the fill"
        assert agent._watch_cause(new, list(agent._graph().values()), datetime.now(UTC) + timedelta(hours=2)) is None
        stamped = dict(new.watch_seen)
        await person.call("kill", id=d)
        new.seat_due = {"at": now_iso(), "by": "prompt", "member": "x", "prompt": "p-1"}
        await agent._fill(new, datetime.now(UTC), list(agent._graph().values()))
        again = agent.sessions[d]
        assert again is not new and again.watch_seen == stamped, "a replay carries the last watch"
        await person.call("kill", id=d)


async def test_the_watch_is_due_at_once_on_a_persons_sessions_note(agent, tmp_path):
    """Review of #5164, finding 5: a note from a session the person started, after the last watch fill, is due at
    once; one from any other session waits for the interval and a change."""
    await park_ticks(agent)
    now = datetime.now(UTC)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        agent._repos = _reading(prs=[(5, "a")])
        rec.watch_seen = {"at": (now - timedelta(minutes=1)).isoformat(), "digest": agent._watch_digest(rec)}
        (tmp_path / "mine").mkdir()
        mine = (await person.call("create", **SHELL, name="mine", dir=str(tmp_path / "mine")))["id"]
        agent.sessions[mine].by_person = True
        (tmp_path / "seat").mkdir()
        seat = (await person.call("create", **SHELL, name="seat", dir=str(tmp_path / "seat")))["id"]
        agent.sessions[seat].by_person = False
        records = list(agent._graph().values())
        rec.inbox.append(MailEntry(id="m-s1", from_=seat, to=[d], at=now_iso(), kind="note", text="fyi"))
        digest = agent._watch_digest(rec)
        rec.watch_seen["digest"] = digest  # the seat's note alone changes nothing the interval would read
        assert agent._watch_cause(rec, records, now + timedelta(minutes=2)) is None, "another session's note waits"
        rec.inbox.append(MailEntry(id="m-p1", from_=mine, to=[d], at=now_iso(), kind="note", text="brief me"))
        assert agent._watch_cause(rec, records, now + timedelta(minutes=2))["by"] == "watch", "the person's session"
        for x in (mine, seat, d):
            await person.call("kill", id=x)


async def test_a_director_reply_with_no_addressee_meets_the_person_checks(agent, tmp_path, live):
    """Review of #5164, finding 4: `ao msg --reply-to <a person's message> "…"` with no addressee reaches the person,
    so it meets the checks a send naming `person` does: --about needed, read live, a second --about allowed."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        said = await agent.rpc_msg(caller="person", to=[d], kind="note", text="What is going on with TD-1?")
        mid = said["entry"]["id"]
        with pytest.raises(RpcError, match="name what they are about"):
            await agent.rpc_msg(caller=d, reply_to=mid, kind="reply", text="It waits on its review.")
        live["shiftlead#4081"] = ("closed", "merged")
        with pytest.raises(RpcError, match="stale about: shiftlead#4081"):
            await agent.rpc_msg(caller=d, reply_to=mid, kind="reply", text="x", about="shiftlead#4081")
        got = await agent.rpc_msg(
            caller=d, reply_to=mid, kind="reply", text="It waits.", about=["shiftlead#TD-1", "shiftlead#TD-2"]
        )
        held = next(e for e in agent.person_inbox if e.id == got["entry"]["id"])
        assert held.abouts == ["shiftlead#TD-1", "shiftlead#TD-2"] and held.to == [PERSON]
        await person.call("kill", id=d)


# -- the review of #5164 at b0afdf5d4 --------------------------------------------------------------------------------


async def test_with_work_on_a_prompt_passed_up_names_its_session_and_lands(agent, tmp_path, live):
    """Finding 1: *Pass it up* is a plain note whose one `--about` is the session whose permission prompt waits —
    with `director.work` on it lands, read live from that record, and is refused once the prompt is answered."""
    from sessionorc.models import Pending

    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path)))["id"]
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        rw = agent.sessions[w]
        rw.state, rw.confidence, rw.pending = "needs-you", "hook", Pending("permission", "Bash(x)")
        text = "The worker asks to run a tool I do not know; I left it for you because I cannot read its effect."
        with pytest.raises(RpcError, match="name what they are about"):
            await _send(agent, d, kind="note", text=text, subject=f"{w}'s prompt")
        got = await _send(agent, d, kind="note", text=text, subject=f"{w}'s prompt", about=w)
        held = next(e for e in agent.person_inbox if e.id == got["id"])
        assert (held.about, held.shows) == (w, None)
        rw.state, rw.pending = "working", None
        with pytest.raises(RpcError, match=f"stale about: {w} has no prompt pending"):
            await _send(agent, d, kind="note", text=text, subject=f"{w}'s prompt", about=w)
        for sid in (d, w):
            await person.call("kill", id=sid)


@pytest.mark.parametrize("how", ["not_clear", "withdraw"])
async def test_already_asked_lets_a_gap_ask_sent_back_or_withdrawn_be_asked_again(agent, tmp_path, live, how):
    """Finding 2: *already asked* counts the seat's gap asks open or answered; one the person sent back as Not clear,
    or the seat withdrew, holds nothing, so its rewrite reaches the person."""
    await park_ticks(agent)
    answers = ["File it (default) — I file it in shiftlead", "Not now — nothing is filed"]
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        first = await _send(agent, d, kind="ask", text="File this gap?", about="shiftlead#gap:x", answers=answers)
        with pytest.raises(RpcError, match=f"already (open|asked): {first['id']}"):
            await _send(agent, d, kind="ask", text="File this gap?", about="shiftlead#gap:x", answers=answers)
        if how == "not_clear":
            await person.call("inbox_not_clear", msg=first["id"])
        else:
            await agent.rpc_msg_withdraw(id=first["id"], caller=d)
        sent = {e.id: e for e in agent.sessions[d].outbox}
        assert sent[first["id"]].closed_reason == ("not_clear" if how == "not_clear" else "withdrawn")
        again = await _send(
            agent, d, kind="ask", text="Should the director file this gap?", about="shiftlead#gap:x", answers=answers
        )
        assert again["id"] != first["id"]
        with pytest.raises(RpcError, match=f"already (open|asked): {again['id']}"):
            await _send(agent, d, kind="ask", text="File this gap?", about="shiftlead#gap:x", answers=answers)
        await person.call("kill", id=d)


async def test_an_open_director_note_stays_in_its_outbox_while_the_person_inbox_holds_it(agent, tmp_path, live):
    """Finding 3: a director wait (or report, or recommendation) stays in the seat's outbox — what `ao inbox --sent`
    reads — while the person inbox still holds it, past the mail's twelve hours; once it leaves there, the window."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        wait = await _send(agent, d, text="It waits on the review.", shows="watch", about="shiftlead#TD-1")
        mine = next(e for e in agent.sessions[d].outbox if e.id == wait["id"])
        later = datetime.now(UTC) + timedelta(hours=13)
        held = frozenset(e.id for e in agent.person_inbox)
        assert wait["id"] in held
        assert agent._keep(mine, later, inbox=False, held=held), "open in the person inbox: kept"
        assert not agent._keep(mine, later, inbox=False), "gone from the person inbox: the mail's window"
        await person.call("kill", id=d)


def test_pass_up_refuses_shows(capsys):
    """Finding 4: `--shows` is no option of `--pass-up`, which keeps the asker's question as it was."""
    from shiftlead import cli

    assert cli.main(["msg", "--pass-up", "m-9", "--recommend", "go", "--shows", "fyi"]) == 2
    assert "--shows does not apply" in capsys.readouterr().err


@pytest.mark.parametrize("close", ["seat", "work-off", "person", "a-day"])
async def test_the_seats_questions_outlive_its_close_and_the_answer_reaches_the_next_fill(
    agent, tmp_path, live, monkeypatch, close
):
    """Review of #5164 at ce5da03a1 (§4.9b *Its questions outlive its fills*, §4.10 `asker_gone`): rule 3's close of
    an idle, done fill, the `director.work` turn-off's and a person's Close leave the seat's open asks to the person
    open — a gap's *File this?* and one about an entry alike, neither closed nor orphaned — and the person's answer
    lands in the seat's inbox, makes it due and is read by its next fill, under the same id."""
    await park_ticks(agent)
    monkeypatch.setattr(agent, "_unfillable_word", lambda *a: None)
    answers = ["File it (default) — I file it in shiftlead", "Not now — nothing is filed"]
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        gap = await _send(agent, d, kind="ask", text="File this gap?", about="shiftlead#gap:x", answers=answers)
        entry = await _send(
            agent,
            d,
            kind="ask",
            text="Should TD-1 go first?",
            about="shiftlead#TD-1",
            answers=["Yes — a session builds it next", "Not now — nothing is done"],
        )
        if close == "seat":
            await agent.rpc_close(d, closer={"by": "tick", "why": "seat"})
        elif close == "work-off":
            rec.watch_seen = {"at": now_iso(), "digest": "x"}  # the running run is its watch fill
            _work(False)
            assert await agent._director_work_pass(rec)
        elif close == "person":
            await person.call("close", id=d)
        else:  # review of #5164 at e0d21c940: rule 3's close, then the reconcile a day and a minute later
            await agent.rpc_close(d, closer={"by": "tick", "why": "seat"})
            agent.sessions[d].closed_at = (datetime.now(UTC) - timedelta(days=1, minutes=1)).isoformat()
            agent._reconcile({}, {}, datetime.now(UTC))
            assert d in agent.sessions, "the reconcile's day keeps the director seat's record (§4.4)"
            assert any(e.id == gap["id"] for e in agent.sessions[d].outbox), "its gap ask stays in its outbox"
        assert agent.sessions[d].state in ("closed", "exited")
        for sent in (gap, entry):
            held = next(e for e in agent.person_inbox if e.id == sent["id"])
            assert (held.open, held.closed_reason, held.orphaned) == (True, None, None), (close, sent["id"])
        await person.call("msg", kind="reply", reply_to=gap["id"], text="File it", answer=0)
        assert any(e.reply_to == gap["id"] and e.from_ == PERSON for e in agent.sessions[d].inbox)
        cause = agent._watch_cause(agent.sessions[d], list(agent._graph().values()), datetime.now(UTC))
        assert cause is not None and cause["by"] == "watch"
        if close == "work-off":
            assert cause["filing"] == [gap["id"]], "work off: the File it alone, a filing fill"
        rec = agent.sessions[d]
        rec.seat_due = {**cause, "at": now_iso()}
        await agent._fill(rec, datetime.now(UTC), list(agent._graph().values()))
        filled = agent.sessions[d]
        assert filled.state not in ("closed", "exited"), "filled again under its id"
        assert any(e.reply_to == gap["id"] and e.from_ == PERSON for e in filled.inbox), "the answer is the fill's"
        assert next(e for e in agent.person_inbox if e.id == entry["id"]).open, "the other still waits"
        await person.call("kill", id=d)


async def test_a_forgotten_seats_gap_ask_closes_asker_gone_and_counts_as_never_asked(agent, tmp_path, live):
    """Only a forget of the seat's record is a gone asker (§4.9b *Its questions outlive its fills*): its gap ask
    closes `asker_gone`, which *already asked* counts as never answered."""
    await park_ticks(agent)
    answers = ["File it (default) — I file it in shiftlead", "Not now — nothing is filed"]
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _work(True)
        await agent._director_work_pass(rec)
        gap = await _send(agent, d, kind="ask", text="File this gap?", about="shiftlead#gap:x", answers=answers)
        agent._asker_gone(rec, agent._address(rec), how="forgotten")
        held = next(e for e in rec.outbox if e.id == gap["id"])
        assert held.closed_reason == "asker_gone"
        assert "asker_gone" in director_work.UNASKED
        again = await _send(agent, d, kind="ask", text="File this gap now?", about="shiftlead#gap:x", answers=answers)
        assert again["id"] != gap["id"]
        await person.call("kill", id=d)
