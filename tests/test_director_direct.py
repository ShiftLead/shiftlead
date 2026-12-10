"""TD-1938, design §4.9b *Acting by delegation* (`direct`) and *Brief me*, §4.10 *A session may message* (*from the
director*) and the `[director]` mark, §4.7 `ao msg --for` and `ao director brief`, §5 `director.delegate`, §4.5a the
Director card's **delegate** and **Brief me**."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks
from design_doc import section

from sessionorc import director_work, mail
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, SYSTEM, MailEntry, now_iso
from shiftlead.ui.settings_page import director_card

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
ABOUT = "shiftlead#TD-7"
ANSWERS = ["Build it (default) — the grinders build it", "Not now — nothing is done"]


def _settings(work: bool = True, direct: bool = True) -> None:
    settings_mod.save({"director": {"work": "on" if work else "off", "delegate": ["direct"] if direct else []}})


# -- pure: the setting and the --for check ----------------------------------------------------------------------


def test_delegate_is_empty_by_default_and_direct_needs_work():
    assert settings_mod.director({})["delegate"] == [] and not settings_mod.director_directs({})
    on = {"director": {"work": "on", "delegate": ["direct", "merge"]}}
    assert settings_mod.director(on)["delegate"] == ["merge", "direct"] and settings_mod.director_directs(on)
    assert not settings_mod.director_directs({"director": {"work": "off", "delegate": ["direct"]}})
    assert not settings_mod.director_directs({"director": {"work": "on", "delegate": ["merge"]}})
    with pytest.raises(ValueError, match="director.delegate is a list of merge, direct"):
        settings_mod.parse_director({"delegate": ["decide"]})


def _ask(at: datetime, about: str = ABOUT, frm: str = "d1") -> MailEntry:
    e = MailEntry(id="m-ask", from_=frm, to=[PERSON], at=at.isoformat(), kind="ask", text="Build it?", about=about)
    e.abouts, e.answers = [about], list(ANSWERS)
    return e


def _answer(at: datetime, pick: int | None = 0, frm: str = PERSON, kind: str = "reply") -> MailEntry:
    return MailEntry(id="m-ans", from_=frm, to=["d1"], at=at.isoformat(), kind=kind, text="", reply_to="m-ask",
                     answer=pick)  # fmt: skip


def test_the_for_check_refuses_each_fact_and_passes_a_good_answer():
    now = datetime.now(UTC)
    check = director_work.direct_for_problem
    good = (_answer(now), _ask(now), {"d1"}, ABOUT, now)
    assert check("m-ans", *good, person=PERSON) is None
    assert check("m-ans", _answer(now, pick=None), _ask(now), {"d1"}, ABOUT, now, person=PERSON) is None, "typed"
    assert "no answer m-x" in check("m-x", None, None, {"d1"}, ABOUT, now, person=PERSON)
    dismissal = _answer(now, frm=SYSTEM, kind="note")
    assert "a dismissal or a note approves nothing" in check("m-ans", dismissal, _ask(now), {"d1"}, ABOUT, now,
                                                             person=PERSON)  # fmt: skip
    other = _ask(now, frm="w1")
    assert "another's question" in check("m-ans", _answer(now), other, {"d1"}, ABOUT, now, person=PERSON)
    assert "another's question" in check("m-ans", _answer(now), None, {"d1"}, ABOUT, now, person=PERSON)
    nothing = _answer(now, pick=len(ANSWERS) - 1)
    assert "does nothing (Not now)" in check("m-ans", nothing, _ask(now), {"d1"}, ABOUT, now, person=PERSON)
    old = _answer(now - timedelta(days=15))
    assert "more than 14 days old" in check("m-ans", old, _ask(now), {"d1"}, ABOUT, now, person=PERSON)
    assert check("m-ans", _answer(now - timedelta(days=13)), _ask(now), {"d1"}, ABOUT, now, person=PERSON) is None
    assert "not shiftlead#TD-8" in check("m-ans", _answer(now), _ask(now), {"d1"}, "shiftlead#TD-8", now,
                                         person=PERSON)  # fmt: skip
    assert "a send with no --about" in check("m-ans", _answer(now), _ask(now), {"d1"}, None, now, person=PERSON)
    used = _answer(now)
    used.used_by = "m-sent"
    assert "already used: m-sent" in check("m-ans", used, _ask(now), {"d1"}, ABOUT, now, person=PERSON)


def test_the_director_edge_and_the_mark_in_the_gate():
    """§4.10 *from the director*: the edge is tried before the question seat and never reaches an interactive
    record; the mark reads `[director]` only when the caller passes the live reading."""
    from sessionorc.models import Session

    def rec(sid, **kw):
        return Session(id=sid, name=sid, adapter="agentshell", dir="/tmp", kind="interactive", **kw)

    records = {
        "d1": rec("d1", unattended=True, seat={"trigger": "prompt"}),
        "w1": rec("w1", unattended=True, team="t"),
        "q1": rec("q1", unattended=True, team="u", seat={"trigger": "asks"}),
        "i1": rec("i1", unattended=False),
    }
    assert mail.message_edge(records, "d1", "w1", kind="steer", direct=True) == "director"
    assert mail.message_edge(records, "d1", "w1", kind="steer") is None, "no --for, no edge"
    assert mail.message_edge(records, "d1", "q1", kind="ask", direct=True) == "director", "before the question seat"
    assert mail.message_edge(records, "d1", "i1", kind="note", direct=True) is None, "never an interactive record"
    assert mail.message_edge(records, "d1", "w1", kind="reply", direct=True) is None
    refused = mail.message_gate(records, "d1", "w1", kind="note")
    assert "nor from the director under `direct`" in refused
    assert mail.from_role(records, "w1", "d1", direct=True) == "director"
    assert mail.from_role(records, "w1", "d1") == "other"


def test_the_director_cards_delegate_and_brief_me():
    row = next(
        line
        for line in section("4.5a").splitlines()
        if line.startswith("| Settings page: **Director** card, working for you | **work**, **delegate**, **review**, "
                           "**Brief me**")
    )  # fmt: skip
    assert "`ao director brief`" in row and "drawn only while **work** is on" in row
    card = director_card(True, {"level": "conservative", "work": "on", "delegate": ["merge", "direct"]}, [])
    assert (card["direct"], card["delegate_kept"]) == (True, ["merge"])
    off = director_card(True, {"level": "conservative"}, [])
    assert (off["work"], off["direct"], off["delegate_kept"]) == (False, False, [])


def test_the_settings_template_draws_brief_me_only_while_work_is_on():
    from pathlib import Path

    text = (Path(__file__).parents[1] / "src/shiftlead/ui/templates/settings.html").read_text()
    head = text.index("{% if director.work %}\n")
    assert "setdirbrief" in text[head : text.index("{% endif %}", head)]
    assert 'name="director_direct"' in text


# -- the agent: the sends, the mark, the retention, Brief me ------------------------------------------------------


async def _director(person, tmp_path) -> str:
    (tmp_path / "director").mkdir(exist_ok=True)
    got = await person.call(
        "create", **SHELL, name="director", dir=str(tmp_path / "director"), prompt="brief", seat={"trigger": "prompt"}
    )
    return got["id"]


def _asked(agent, d: str, *, rid: str = "m-ans", aid: str = "m-ask", pick: int | None = 0, about: str = ABOUT,
           age: timedelta = timedelta(minutes=5), frm: str | None = None) -> MailEntry:  # fmt: skip
    """The director's ask to the person, answered: the ask in its outbox and the person inbox, the answer in its
    inbox, as the send path leaves them."""
    rec = agent.sessions[d]
    at = (datetime.now(UTC) - age).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    ask = MailEntry(id=aid, from_=frm or d, to=[PERSON], at=at, kind="ask", text="Build it?", about=about)
    ask.abouts, ask.answers = [about], list(ANSWERS)
    ask.closed_reason, ask.closed_at, ask.closed_by, ask.answer = "replied", at, rid, pick
    rec.outbox.append(ask)
    agent.person_inbox.append(MailEntry.from_dict(ask.to_dict()))
    answer = MailEntry(id=rid, from_=PERSON, to=[d], at=at, kind="reply", text="", reply_to=aid, answer=pick)
    rec.inbox.append(answer)
    return answer


async def _send(agent, d, to, **kw):
    return await agent.rpc_msg(caller=d, to=[to], **{"again": True, "kind": "steer", "default": "I build it", **kw})


async def test_direct_passes_with_a_good_for_and_reads_director_until_taken_away(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(person, tmp_path)
        (tmp_path / "w").mkdir()
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path / "w"), team="t"))["id"]
        rec = agent.sessions[d]
        _settings(work=True, direct=False)
        await agent._director_work_pass(rec)
        answer = _asked(agent, d)
        # without direct: a --for is refused, and no --for finds no edge
        with pytest.raises(RpcError, match="direct is not delegated"):
            await _send(agent, d, w, text="Build TD-7 as you answered.", about=ABOUT, for_=answer.id)
        with pytest.raises(RpcError, match="nor from the director under `direct`"):
            await _send(agent, d, w, text="Build TD-7.", about=ABOUT)
        _settings(work=True, direct=True)
        with pytest.raises(RpcError, match="nor from the director under `direct`"):
            await _send(agent, d, w, text="Build TD-7.", about=ABOUT)  # direct, but no --for
        got = await _send(agent, d, w, text="Build TD-7: you chose Build it.", about=ABOUT, for_=answer.id)
        sent = got["entry"]
        assert sent["direct_for"] == answer.id
        assert next(e for e in rec.inbox if e.id == answer.id).used_by == sent["id"]
        read = await agent.rpc_inbox(caller=w)
        mine = next(e for e in read["entries"] if e["id"] == sent["id"])
        assert (mine["from_role"], mine["direct_for"]) == ("director", answer.id)
        with pytest.raises(RpcError, match=f"already used: {sent['id']}"):
            await _send(agent, d, w, text="Build TD-7 again.", about=ABOUT, for_=answer.id)
        # read live: [other] once direct is taken away, or work is off
        _settings(work=True, direct=False)
        assert (
            next(e for e in (await agent.rpc_inbox(caller=w))["entries"] if e["id"] == sent["id"])["from_role"]
            == "other"
        )
        _settings(work=False, direct=True)
        assert (
            next(e for e in (await agent.rpc_inbox(caller=w))["entries"] if e["id"] == sent["id"])["from_role"]
            == "other"
        )
        for sid in (d, w):
            await person.call("kill", id=sid)


async def test_each_direct_refusal(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(person, tmp_path)
        (tmp_path / "w").mkdir()
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path / "w"), team="t"))["id"]
        (tmp_path / "i").mkdir()
        mine = (await person.call("create", **{**SHELL, "unattended": False, "supervised": False}, name="i",
                                  dir=str(tmp_path / "i")))["id"]  # fmt: skip
        rec = agent.sessions[d]
        _settings()
        await agent._director_work_pass(rec)
        good = _asked(agent, d)
        old = _asked(agent, d, rid="m-old", aid="m-ask-old", age=timedelta(days=15))
        nothing = _asked(agent, d, rid="m-nothing", aid="m-ask-n", pick=len(ANSWERS) - 1)
        theirs = _asked(agent, d, rid="m-theirs", aid="m-ask-w", frm=w)
        dismissal = MailEntry(id="m-dis", from_=SYSTEM, to=[d], at=now_iso(), kind="note", text="dismissed",
                              reply_to="m-ask")  # fmt: skip
        rec.inbox.append(dismissal)
        say = "Build TD-7: you chose Build it."
        cases = [
            ({"for_": "m-missing"}, "no answer m-missing"),
            ({"for_": old.id}, "more than 14 days old"),
            ({"for_": good.id, "about": "shiftlead#TD-8"}, "approves work on shiftlead#TD-7, not shiftlead#TD-8"),
            ({"for_": nothing.id}, "the answer that does nothing"),
            ({"for_": dismissal.id}, "a dismissal or a note approves nothing"),
            ({"for_": theirs.id}, "another's question"),
        ]
        for extra, words in cases:
            with pytest.raises(RpcError, match=words):
                await _send(agent, d, w, text=say, **{"about": ABOUT, **extra})
        monkeypatch.setattr(director_work, "live", lambda p, named, here: ("open", ""))  # the about, read at the send
        with pytest.raises(RpcError, match="never the person"):
            await _send(agent, d, PERSON, text=say, about=ABOUT, for_=good.id)
        # to an interactive record: no edge, whatever the --for
        with pytest.raises(RpcError, match="nor from the director under `direct`"):
            await _send(agent, d, mine, text=say, about=ABOUT, for_=good.id)
        # from a non-director: refused unless it rides --outcome
        with pytest.raises(RpcError, match="--for names the question an outcome settles"):
            await agent.rpc_msg(caller=w, to=[d], kind="note", text="x", for_=good.id)
        # past a depth: the mailbox's
        monkeypatch.setattr(mail, "MAILBOX_DEPTH", 1)
        agent.sessions[w].inbox.append(MailEntry(id="m-u", from_=d, to=[w], at=now_iso(), kind="note", text="u"))
        with pytest.raises(RpcError, match="unread"):
            await _send(agent, d, w, text=say, about=ABOUT, for_=good.id)
        assert next(e for e in rec.inbox if e.id == good.id).used_by is None, "a refused send uses nothing"
        for sid in (d, w, mine):
            await person.call("kill", id=sid)


async def test_an_outcomes_for_stays_every_sessions(agent, tmp_path):
    """§4.7: `--outcome … --for <ask id>` is every session's; only a --for with no outcome is the director's."""
    await park_ticks(agent)
    async with LocalClient() as person:
        (tmp_path / "w").mkdir()
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path / "w")))["id"]
        asked = (await agent.rpc_msg(caller=w, to=["person"], kind="ask", text="Should I go on with this?"))["entry"]
        await person.call("msg", to=[w], kind="reply", text="yes", reply_to=asked["id"])
        got = await agent.rpc_msg(caller=w, to=["person"], kind="note", text="done", outcome="done", for_=asked["id"])
        assert got["entry"]["kind"] == "note"
        await person.call("kill", id=w)


async def test_a_director_ask_with_for_skips_the_one_open_question_rule(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(person, tmp_path)
        (tmp_path / "q").mkdir()
        q = (await person.call("create", **SHELL, name="q", dir=str(tmp_path / "q"), team="u",
                               seat={"trigger": "asks"}))["id"]  # fmt: skip
        _settings()
        await agent._director_work_pass(agent.sessions[d])
        one, two = _asked(agent, d), _asked(agent, d, rid="m-ans2", aid="m-ask2")
        for a in (one, two):
            await agent.rpc_msg(caller=d, to=[q], kind="ask", text="Which repo holds it?", about=ABOUT, for_=a.id,
                                again=True)  # fmt: skip
        assert sum(1 for e in agent.sessions[q].inbox if e.from_ == d and e.kind == "ask" and e.open) == 2
        for sid in (d, q):
            await person.call("kill", id=sid)


async def test_the_directors_answers_and_asks_are_kept_fourteen_days(agent):
    now = datetime.now(UTC)
    at = (now - timedelta(days=3)).isoformat()
    answer = MailEntry(id="m-a", from_=PERSON, to=["d"], at=at, kind="reply", text="", reply_to="m-q", answer=0)
    answer.read_at = at
    ask = MailEntry(id="m-q", from_="d", to=[PERSON], at=at, kind="ask", text="Go?", about=ABOUT)
    ask.closed_reason, ask.closed_at, ask.outcome = "replied", at, {"state": "done", "text": "", "at": at}
    assert agent._keep(answer, now, inbox=True, director=True) and agent._keep(ask, now, inbox=False, director=True)
    assert not agent._keep(answer, now, inbox=True) and not agent._keep(ask, now, inbox=False), "a seat's: 12 h"
    later = now + timedelta(days=12)
    assert not agent._keep(answer, later, inbox=True, director=True)
    assert not agent._keep(ask, later, inbox=False, director=True)


async def test_brief_me_starts_the_persons_own_session_in_its_own_directory(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(director_work, "BRIEF_DIR", str(tmp_path / "director-brief"))
    async with LocalClient() as person:
        d = await _director(person, tmp_path)
        (tmp_path / "w").mkdir()
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path / "w")))["id"]
        _settings(work=False)
        with pytest.raises(AgentError, match="director.work is off"):
            await person.call("director_brief", prompt="talk")
        _settings(work=True)
        with pytest.raises(RpcError, match="a person's own act"):
            await agent.rpc_director_brief(prompt="talk", caller=w)
        got = await person.call("director_brief", prompt="Brief me, filled", prompt_from={"base": "x", "slots": {}})
        rec = agent.sessions[got["id"]]
        assert (rec.name, rec.dir, rec.by_person, rec.unattended, rec.kind) == (
            "director-brief", str(tmp_path / "director-brief"), True, False, "interactive"
        )  # fmt: skip
        assert rec.dir != agent.sessions[d].dir and "work" not in rec.capabilities
        again = await person.call("director_brief", prompt="Brief me, filled")
        assert (again["id"], again["existing"]) == (got["id"], True), "one session per directory"
        # its note reaches the director by the own edge, and makes the director due at once
        sent = await agent.rpc_msg(caller=got["id"], to=[d], kind="note", text="The person chose Build it on TD-7.")
        assert sent["entry"]["id"] in {e.id for e in agent.sessions[d].inbox}
        rec_d = agent.sessions[d]
        rec_d.watch_seen = {"at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(), "digest": "x"}
        cause = agent._watch_cause(rec_d, list(agent._graph().values()), datetime.now(UTC) + timedelta(minutes=1))
        assert cause and cause["by"] == "watch"
        for sid in (got["id"], d, w):
            await person.call("kill", id=sid)


async def test_brief_me_runs_on_the_seats_logins_else_its_profile_else_the_launch_given(agent, tmp_path, monkeypatch):
    """§4.9b *Brief me*: the director seat's logins and model where it has them, else its tool and profile; with no
    seat record, the launch the caller read from org.yml's director; with neither, refused (sessionorc names no
    tool)."""
    await park_ticks(agent)
    monkeypatch.setattr(director_work, "BRIEF_DIR", str(tmp_path / "director-brief"))
    _settings(work=True)
    made: list[dict] = []

    async def fake_create(**kw):
        made.append(kw)
        return {"id": f"b{len(made)}"}

    real_create = agent.rpc_create
    monkeypatch.setattr(agent, "rpc_create", fake_create)
    given = {"adapter": "tool-b", "profile": "p-given", "argv": ["x"]}
    with pytest.raises(RpcError, match="no director seat record and no launch"):
        await agent.rpc_director_brief(prompt="talk", caller=None)
    await agent.rpc_director_brief(prompt="talk", launch=given, caller=None)
    assert {k: made[-1].get(k) for k in ("adapter", "profile", "argv")} == {
        "adapter": "tool-b", "profile": "p-given", "argv": None
    }, "with no seat record, the launch given, and only its launch fields"  # fmt: skip
    async with LocalClient() as person:
        monkeypatch.setattr(agent, "rpc_create", real_create)
        d = await _director(person, tmp_path)
        monkeypatch.setattr(agent, "rpc_create", fake_create)
        seat = agent.sessions[d]
        seat.profile = "p-seat"
        await agent.rpc_director_brief(prompt="talk", launch=given, caller=None)
        assert (made[-1]["adapter"], made[-1]["profile"], made[-1].get("login_list")) == ("agentshell", "p-seat", None)
        seat.login_list, seat.seat_model = ["tool-a:work", "tool-a:home"], "model-x"
        await agent.rpc_director_brief(prompt="talk", launch=given, caller=None)
        assert (made[-1]["adapter"], made[-1]["login_list"], made[-1]["seat_model"], made[-1].get("profile")) == (
            "agentshell", ["tool-a:work", "tool-a:home"], "model-x", None
        ), "the seat's logins and model, handed to create with no login of its own"  # fmt: skip
        assert "login" not in made[-1]
        await person.call("kill", id=d)


def test_brief_me_md_is_filled_with_the_directors_brief_and_preferences(tmp_path, monkeypatch):
    from shiftlead import director_brief, teams
    from shiftlead import org as orgmod

    monkeypatch.setattr(teams, "DIRECTOR_DIR", str(tmp_path / "director"))
    monkeypatch.setattr(teams, "director_create", lambda org: {
        "prompt_from": {"base": str(director_brief.TEMPLATE.with_name("director.md")),
                        "slots": {"{org}": {"text": "THE ORG"}, "{preferences}": {"text": "PACKAGE PREFS"},
                                  "{my_preferences}": {"text": "MY PREFS"}}},
    })  # fmt: skip
    got = director_brief.spec(orgmod.Org())
    text = got["prompt"]
    assert text.startswith("You are **the person's own session**")
    assert "You are the org's **director seat**" in text, "the director's brief, for reference"
    assert all(w in text for w in ("THE ORG", "PACKAGE PREFS", "MY PREFS")) and "{director_brief}" not in text
    assert "ao msg director" in text
    assert list(got["prompt_from"]["slots"])[0] == director_brief.DIRECTOR_SLOT
    assert got["launch"] == {}, "the stubbed create names no tool"
