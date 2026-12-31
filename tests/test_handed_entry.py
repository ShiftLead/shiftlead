"""TD-218 slice 1, design §4.10 *An entry handed to a seat* and §4.9b `asks_waiting`: a handed entry
counts toward the seat it is addressed to while it owes its outcome, read or not, and not while a
question of the seat's own to the person on its thread is open; a person's answer on that thread
reads *fills this seat* to a seat on call, and the tick fills it."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks
from test_seat_policy import seats_run

from sessionorc import mail, modes
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, MailEntry, Session


@pytest.fixture(autouse=True)
def _seats(request, monkeypatch):
    """The seats here are built-in tech leads' records, the one kind a switched home reads (§4.9e)."""
    if "agent" in request.fixturenames:
        seats_run(request.getfixturevalue("agent"), monkeypatch)


NOW = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)


def _seat(state: str = "exited") -> Session:
    return Session(
        id="ao-tl", name="tl", kind="interactive", adapter="claude-code", dir="/r", state=state,
        unattended=True, builtin="techlead", seat={"trigger": "asks"},
    )  # fmt: skip


def _handed(mid: str = "m-entry", to: str = "ao-tl") -> MailEntry:
    e = MailEntry(id=mid, from_=PERSON, to=[to], at="2026-09-29T11:00:00Z", kind="ask", text="the parser drops …")
    e.handed, e.entry = True, {"repo": "shiftlead", "type": "debt"}
    return e


@pytest.mark.unit
def test_a_handed_entry_counts_while_it_owes_read_or_not():
    s = _seat()
    e = _handed()
    s.inbox.append(e)
    assert e.handed_entry and s.asks_waiting() == 1
    e.read_at = "2026-09-29T11:05:00Z"
    assert s.asks_waiting() == 1, "read is not settled: it owes its outcome"
    e.closed_reason, e.closed_at = "replied", "2026-09-29T11:10:00Z"
    assert s.asks_waiting() == 1, "a reply does not settle a handed entry"
    e.outcome = {"state": "done", "text": "TD-240, PR #800", "at": "t", "by": "m-x"}
    assert s.asks_waiting() == 0


@pytest.mark.unit
def test_a_question_of_the_seats_own_on_its_thread_stops_the_count_until_answered():
    s = _seat()
    s.inbox.append(_handed())
    q = MailEntry(id="m-q", from_="ao-tl", to=[PERSON], at="2026-09-29T11:20:00Z", kind="ask", text="which repo?")
    q.root = "m-entry"
    s.outbox.append(q)
    assert s.asks_waiting() == 0, "the seat waits on the person"
    other = MailEntry(id="m-o", from_="ao-tl", to=[PERSON], at="2026-09-29T11:21:00Z", kind="ask", text="unrelated")
    s.outbox.append(other)
    assert s.asks_waiting() == 0
    q.closed_reason = "replied"
    assert s.asks_waiting() == 1, "the person's answer counts it again"


@pytest.mark.unit
def test_a_handed_note_and_an_overrule_do_not_count():
    s = _seat()
    n = _handed()
    n.kind = "note"  # a board reply's handed note owes an outcome but fills no seat
    s.inbox.append(n)
    assert not n.handed_entry and s.asks_waiting() == 0


@pytest.mark.unit
def test_a_persons_answer_on_a_handed_thread_fills_a_seat_on_call():
    rw = mail.read_when
    seat = _seat()
    fills = "fills this seat: a session starts on the next tick and reads it first"
    assert rw(seat, "reply", NOW, refills=True) == fills
    assert rw(seat, "reply", NOW).startswith("waits in the seat's mailbox")
    idle = _seat("idle")
    idle.confidence = "hook"
    assert rw(idle, "reply", NOW, refills=True) == rw(idle, "note", NOW), "only a seat on call reads it so"


@pytest.mark.integration
async def test_the_seat_is_filled_for_a_handed_entry_and_waits_on_its_own_question(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="tl",
                dir=str(tmp_path),
                adapter="agentshell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="the seat's brief",
                builtin="techlead",
                seat={"trigger": "asks"},
            )  # fmt: skip
        )["id"]
        rec = agent.sessions[sid]
        rec.inbox.append(_handed(to=sid))
        async with LocalClient(caller=sid) as tl:
            q = (await tl.call("msg", to=PERSON, kind="ask", text="debt or feature?"))["entry"]
        for box in (rec.outbox, agent.person_inbox):  # on the entry's thread, as `--thread` will put it
            for e in box:
                if e.id == q["id"]:
                    e.root = "m-entry"
        rec.state, rec.pane, rec.exit_code = "exited", True, 0
        agent.store.save(rec)
        now = datetime.now(UTC)
        await agent._keep_running(now)
        assert agent.sessions[sid] is rec and rec.seat_due is None, "waiting on the person: not due"
        view = next(v for v in await person.call("list") if v["id"] == sid)
        assert view["read_when"]["refill"].startswith("fills this seat")
        mine = (await person.call("inbox"))["entries"]
        assert next(e for e in mine if e["id"] == q["id"])["on_handed"] is True
        got = await person.call("msg", to=sid, kind="reply", reply_to=q["id"], text="debt")
        assert got["read_when"][sid].startswith("fills this seat")
        await agent._keep_running(now)
        assert agent.sessions[sid] is not rec, "the answer counts the entry again, and the tick fills the seat"
        await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_reply_on_the_thread_that_closes_no_question_of_the_seats_reads_as_a_note(agent, tmp_path):
    """Review of #760: an outcome or an FYI from the seat on the entry's thread, answered by the
    person, refills nothing — the sentence says so, and the Reply dialog is not told otherwise."""
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="tl",
                dir=str(tmp_path),
                adapter="agentshell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="the seat's brief",
                builtin="techlead",
                seat={"trigger": "asks"},
            )  # fmt: skip
        )["id"]
        rec = agent.sessions[sid]
        rec.inbox.append(_handed(to=sid))
        async with LocalClient(caller=sid) as tl:
            fyi = (await tl.call("msg", to=PERSON, kind="note", text="drafting it on td240-x"))["entry"]
        for box in (rec.outbox, agent.person_inbox):
            for e in box:
                if e.id == fyi["id"]:
                    e.root = "m-entry"
        rec.state, rec.pane, rec.exit_code = "exited", True, 0
        agent.store.save(rec)
        mine = (await person.call("inbox"))["entries"]
        assert next(e for e in mine if e["id"] == fyi["id"])["on_handed"] is False
        got = await person.call("msg", to=sid, kind="reply", reply_to=fyi["id"], text="thanks")
        assert got["read_when"][sid].startswith("waits in the seat's mailbox")
        await person.call("kill", id=sid)


# -- slice 2: `entry_add`, the person's one RPC for Hand to the techlead and `ao td add` --------------


def _declared(agent, repo, *teams: str) -> None:
    """The order the repo's ledger declares its teams in, which a blank pick follows on a switched home (§4.10)."""
    agent._repos[str(repo)] = {"ledger": {"declared_teams": list(teams)}}


def _registry(tmp_path, *repos):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "repos.txt").write_text("".join(f"{r}\n" for r in repos))
    (home / "hosts.yml").write_text(f"local:\n  repos_registry: {home / 'repos.txt'}\n")


async def _seat_session(person, tmp_path, *, team: str = "ao-grind", repo: str = "", name: str = "tl") -> str:
    tmp_path.mkdir(exist_ok=True)
    return (
        await person.call(
            "create",
            name=name,
            dir=str(tmp_path),
            adapter="agentshell",
            argv=["bash", "--norc", "--noprofile"],
            unattended=True,
            supervised=True,
            prompt="the seat's brief",
            builtin="techlead",
            seat={"trigger": "asks"},
            team=team,
            repo=repo or str(tmp_path / "shiftlead"),  # a built-in tech lead is its team's, on its repo
        )  # fmt: skip
    )["id"]


@pytest.mark.unit
def test_entry_add_is_the_homes_edit():
    """Asked at a node it is forwarded to the home, and refused while the link is down: the mail and
    its debt are the home's (design §4.4a), as `identity_log`'s are."""
    assert "entry_add" in modes.HOME_EDITS
    why = modes.offline_refusal("entry_add", None, {}, host="laptop", home="kmaster")
    assert why and "kmaster (home) is unreachable" in why


@pytest.mark.integration
async def test_entry_add_hands_the_words_to_the_seat_with_no_bound(agent, tmp_path):
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _seat_session(person, tmp_path)
        teams = [{"team": "ao-grind", "seat": sid}, {"team": "other", "seat": "ao-x"}]
        got = await person.call(
            "entry_add", repo="shiftlead", type="Debt", text="  the parser drops a trailing line  ", teams=teams
        )
        assert (got["to"], got["team"], got["repo"], got["type"]) == (sid, "ao-grind", "shiftlead", "debt")
        assert "default bound" not in got["read_when"], "a handed entry never lapses, so the sentence names none"
        rec = agent.sessions[sid]
        e = next(e for e in rec.inbox if e.id == got["id"])
        assert e.kind == "ask" and e.from_ == PERSON and e.text == "the parser drops a trailing line"
        assert e.handed and e.bound is None
        assert e.entry == {
            "repo": "shiftlead",
            "type": "debt",
            "team": "ao-grind",
            "priority": "medium",
            "picked": False,
        }  # no `teams`: the client's list is not read, the records say who takes it (§4.9e)
        assert e.handed_entry and rec.asks_waiting() == 1
        # three days on, past any `ask`'s default bound, the sweep leaves it standing
        await agent._sweep_mail(datetime.now(UTC) + timedelta(days=3))
        assert e.open and e.expired_at is None
        # by path as well as by name — `ao td add` hands the checkout it runs in
        again = await person.call(
            "entry_add", repo=str(repo), type="feature", text="a second", teams=teams, priority=" Low "
        )
        assert again["repo"] == "shiftlead" and again["type"] == "feature"
        # the form's **Priority** pick rides as `entry.priority` (TD-851)
        assert (
            again["priority"] == "low" and next(e for e in rec.inbox if e.id == again["id"]).entry["priority"] == "low"
        )
        # a seat on call — its record exited — reads *fills this seat*, with no bound after it
        rec.state, rec.pane, rec.exit_code = "exited", True, 0
        agent.store.save(rec)
        third = await person.call("entry_add", repo="shiftlead", type="debt", text="a third", teams=teams)
        assert third["read_when"] == "fills this seat: a session starts on the next tick and reads it first"
        await person.call("kill", id=sid)


@pytest.mark.parametrize("switched", [pytest.param(False, marks=pytest.mark.first_shape, id="before"), True])
@pytest.mark.integration
async def test_entry_add_carries_the_team_pick_and_a_blank_one_takes_the_first_seat(agent, tmp_path, switched):
    """The form's **Team** pick and `ao td add --team` (§4.10 *An entry handed to a seat*, TD-764): the
    picked team's seat takes it and `entry.team` names the team; blank, the first team with an able seat in
    the order given takes it and `entry.team` names it, `picked` false (TD-1443); a team that does not service
    the repo is refused. On a switched home the records say who services it, never the client's list."""
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _seat_session(person, tmp_path)
        teams = [{"team": "db", "seat": ""}, {"team": "ao-grind", "seat": sid}]
        got = await person.call(
            "entry_add",
            repo="shiftlead",
            type="debt",
            text="picked",
            teams=teams,
            team="ao-grind" if switched else "AO-grind",
        )
        assert (got["to"], got["team"]) == (sid, "ao-grind")
        e = next(e for e in agent.sessions[sid].inbox if e.id == got["id"])
        assert e.entry == {
            "repo": "shiftlead",
            "type": "debt",
            "team": "ao-grind",
            "priority": "medium",
            "picked": True,
        }
        # blank: db comes first but has no seat, so the first team with one takes it, and names it unpicked
        blank = await person.call("entry_add", repo="shiftlead", type="debt", text="blank", teams=teams)
        assert (blank["to"], blank["team"]) == (sid, "ao-grind")
        held = next(e for e in agent.sessions[sid].inbox if e.id == blank["id"]).entry
        assert (held["team"], held["picked"]) == ("ao-grind", False)
        if switched:
            with pytest.raises(
                AgentError, match="ops has no seat record on shiftlead: the teams with one are ao-grind"
            ):
                await person.call("entry_add", repo="shiftlead", type="debt", text="x", team="ops")
            await person.call("kill", id=sid)
            return
        with pytest.raises(AgentError, match="ops does not service shiftlead: its teams are db, ao-grind"):
            await person.call("entry_add", repo="shiftlead", type="debt", text="x", teams=teams, team="ops")
        with pytest.raises(AgentError, match="db has no techlead seat"):
            await person.call("entry_add", repo="shiftlead", type="debt", text="x", teams=teams, team="db")
        await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_blank_pick_goes_to_the_first_able_techlead_and_a_persons_pick_waits(agent, tmp_path):
    """A seat that cannot answer is routed around (§4.9b, §4.10 *An entry handed to a seat*, TD-1443, TD-1473
    slice 3): with the first team's techlead `limited` and no reset, a blank pick goes to the next team whose
    techlead is able, `entry.team` that team's and `picked` false; with none able it lands on the first team's
    seat and waits; the person's own pick waits on that team's techlead."""
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    _declared(agent, repo, "db", "ao-grind")
    async with LocalClient() as person:
        first = await _seat_session(person, tmp_path / "a", team="db", repo=str(repo), name="tl-a")
        second = await _seat_session(person, tmp_path / "b", repo=str(repo), name="tl-b")
        teams = [{"team": "db", "seat": first}, {"team": "ao-grind", "seat": second}]
        agent.sessions[first].state, agent.sessions[first].limited_reset = "limited", None
        got = await person.call("entry_add", repo="shiftlead", type="debt", text="routed", teams=teams)
        assert (got["to"], got["team"]) == (second, "ao-grind")
        held = next(e for e in agent.sessions[second].inbox if e.id == got["id"])
        assert (held.entry["team"], held.entry["picked"]) == ("ao-grind", False)
        mine = await person.call("entry_add", repo="shiftlead", type="debt", text="mine", teams=teams, team="db")
        assert (mine["to"], mine["team"]) == (first, "db"), "the person's pick is kept and waits"
        rec = agent.sessions[second]
        rec.state, rec.stalled_ticks = "stalled?", 2
        waits = await person.call("entry_add", repo="shiftlead", type="debt", text="waits", teams=teams)
        assert (waits["to"], waits["team"]) == (first, "db"), "none able: the first team's seat, where it waits"
        # a closed seat is read through the record that continues it, as `_msg` follows it
        third = await _seat_session(person, tmp_path / "c", team="db", repo=str(repo), name="tl-c")
        rec.state, rec.stalled_ticks = "idle", 0
        old, new = agent.sessions[first], agent.sessions[third]
        old.state, old.superseded_by = "closed", third
        new.state, new.limited_reset = "limited", None
        chained = await person.call("entry_add", repo="shiftlead", type="debt", text="chained", teams=teams)
        assert (chained["to"], chained["team"]) == (second, "ao-grind"), "its successor is limited"
        for sid in (first, second, third):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_blank_pick_waiting_on_a_seat_that_turns_unable_moves_and_a_persons_pick_stays(agent, tmp_path):
    """A question already waiting (§4.9b, TD-1480): a handed entry with a blank pick on a techlead that turns
    unable moves the first tick another servicing team's techlead is able — closed `rerouted` (owing nothing
    there), its copy keeping `entry` (its `team` the new team's), `draft`, the handed mark and no bound, carrying
    `routed` — while the person's own pick, and an entry its seat already settled, stay on their seat; the old
    seat's outcome on it is refused."""
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    _declared(agent, repo, "db", "ao-grind")
    async with LocalClient() as person:
        first = await _seat_session(person, tmp_path / "a", team="db", repo=str(repo), name="tl-a")
        second = await _seat_session(person, tmp_path / "b", repo=str(repo), name="tl-b")
        teams = [{"team": "db", "seat": first}, {"team": "ao-grind", "seat": second}]
        agent.sessions[second].state, agent.sessions[second].limited_reset = "limited", None
        blank = await person.call("entry_add", repo="shiftlead", type="debt", text="blank", teams=teams)
        mine = await person.call("entry_add", repo="shiftlead", type="debt", text="mine", teams=teams, team="db")
        assert blank["to"] == first and mine["to"] == first
        settled = await person.call("entry_add", repo="shiftlead", type="debt", text="settled", teams=teams)
        async with LocalClient(caller=first) as c:
            await c.call("msg", to=PERSON, text="blocked on a decision", outcome="blocked", for_=settled["id"])
        agent.sessions[first].state, agent.sessions[first].limited_reset = "limited", None
        await agent._reroute_waiting(datetime.now(UTC))
        held = {e.id: e for e in agent.sessions[first].inbox}
        assert held[blank["id"]].open, "none able: it waits where it is"
        agent.sessions[second].state = "idle"
        await agent._reroute_waiting(datetime.now(UTC))
        old = held[blank["id"]]
        assert old.closed_reason == "rerouted" and not old.owes and agent.sessions[first].asks_waiting() == 1
        assert held[mine["id"]].open, "the person's pick waits on its own seat"
        assert held[settled["id"]].closed_reason is None, "a settled entry is not moved"
        assert not any(e.root == settled["id"] for e in agent.sessions[second].inbox)
        moved = next(e for e in agent.sessions[second].inbox if e.root == blank["id"])
        assert moved.handed_entry and moved.owes and moved.bound is None and moved.routed["seat"] == first
        assert (moved.entry["team"], moved.entry["picked"], moved.entry["repo"]) == ("ao-grind", False, "shiftlead")
        async with LocalClient(caller=first) as c:
            with pytest.raises(AgentError, match="routed around while you could not answer"):
                await c.call("msg", to=PERSON, text="done", outcome="done", for_=blank["id"])
        for sid in (first, second):
            await person.call("kill", id=sid)


@pytest.mark.parametrize("switched", [pytest.param(False, marks=pytest.mark.first_shape, id="before"), True])
@pytest.mark.integration
async def test_entry_add_is_refused_in_words(agent, tmp_path, switched):
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    teams = [{"team": "ao-grind", "seat": "ao-agentorc-techlead-ao-1"}]
    ok = {"repo": "shiftlead", "type": "debt", "text": "x", "teams": teams}
    async with LocalClient(caller="ao-some-worker") as worker:
        with pytest.raises(AgentError, match="a person's own act"):
            await worker.call("entry_add", **ok)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="no registered repo is 'samscrape'"):
            await person.call("entry_add", **{**ok, "repo": "samscrape"})
        with pytest.raises(AgentError, match="debt or feature, not 'chore'"):
            await person.call("entry_add", **{**ok, "type": "chore"})
        with pytest.raises(AgentError, match="priority is high, medium, low, not 'urgent'"):
            await person.call("entry_add", **{**ok, "priority": "urgent"})
        with pytest.raises(AgentError, match="has no words"):
            await person.call("entry_add", **{**ok, "text": "   "})
        if switched:  # the client's team list is not read: the records say who takes it, and here nobody does
            with pytest.raises(AgentError, match="shiftlead has no question seat"):
                await person.call("entry_add", **ok)
            return
        with pytest.raises(AgentError, match="no team services shiftlead"):
            await person.call("entry_add", **{**ok, "teams": []})
        with pytest.raises(AgentError, match="ao-grind has no techlead seat"):
            await person.call("entry_add", **{**ok, "teams": [{"team": "ao-grind", "seat": ""}]})


@pytest.mark.integration
async def test_entry_add_by_name_with_no_teams_hands_to_the_repos_question_seat(agent, tmp_path):
    """The person's shell on a node (§4.7 *Entries*, TD-1404): its registry has no such repo and it reads no
    `org.yml`, so the call carries the name and no `teams`; the home resolves the repo in its registry and the
    seat from its records, as a session's call is, and the entry is still the person's, handed. A name the
    home's registry lacks is refused there."""
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _seat_session(person, tmp_path)
        rec = agent.sessions[sid]
        rec.team, rec.repo, rec.seat = "ao-grind", str(repo), {"trigger": "asks", "tags": True}
        agent.store.save(rec)
        got = await person.call("entry_add", repo="shiftlead", type="debt", text="from the node", priority="high")
        assert (got["to"], got["team"], got["repo"], got["priority"]) == (sid, "ao-grind", "shiftlead", "high")
        e = next(e for e in rec.inbox if e.id == got["id"])
        assert e.kind == "ask" and e.from_ == PERSON and e.handed and e.bound is None
        assert e.entry == {"repo": "shiftlead", "type": "debt", "team": "ao-grind", "priority": "high", "picked": False}
        picked = await person.call("entry_add", repo="shiftlead", type="debt", text="picked", team="ao-grind")
        assert next(e for e in rec.inbox if e.id == picked["id"]).entry["team"] == "ao-grind"
        assert next(e for e in rec.inbox if e.id == picked["id"]).entry["picked"] is True
        with pytest.raises(AgentError, match="no registered repo is 'samscrape'"):
            await person.call("entry_add", repo="samscrape", type="debt", text="x")
        await person.call("kill", id=sid)


# -- slice 3: closed by its outcome — `--for`, `--thread` and the person's Dismiss -------------------


async def _seat_with_entry(person, agent, tmp_path) -> str:
    sid = (
        await person.call(
            "create",
            name="tl",
            dir=str(tmp_path),
            adapter="agentshell",
            argv=["bash", "--norc", "--noprofile"],
            unattended=True,
            supervised=True,
            prompt="the seat's brief",
            builtin="techlead",
            seat={"trigger": "asks"},
        )  # fmt: skip
    )["id"]
    agent.sessions[sid].inbox.append(_handed(to=sid))
    return sid


@pytest.mark.integration
async def test_a_question_on_a_handed_entrys_thread_leaves_its_debt_standing(agent, tmp_path):
    """Review of #760: `--thread <handed id>` took the entry as the caller's own question and wrote
    `asked_again` on it, so it stopped owing and never counted again. Now the question joins the
    entry's thread and settles nothing; the person's answer counts the entry again."""
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _seat_with_entry(person, agent, tmp_path)
        rec = agent.sessions[sid]
        async with LocalClient(caller=sid) as tl:
            q = (await tl.call("msg", to=PERSON, kind="ask", text="debt or feature?", thread="m-entry"))["entry"]
        e = next(x for x in rec.inbox if x.id == "m-entry")
        assert q["root"] == "m-entry", "on the entry's own thread"
        assert e.outcome is None and e.owes, "the entry still owes its outcome"
        assert rec.asks_waiting() == 0, "the seat waits on the person"
        await person.call("msg", to=sid, kind="reply", reply_to=q["id"], text="debt")
        assert rec.asks_waiting() == 1, "the answer counts the entry again"
        # a reply to the entry itself does not close it: an outcome does
        async with LocalClient(caller=sid) as tl:
            await tl.call("msg", to=PERSON, kind="note", outcome="done", for_="m-entry", text="TD-240, PR #800")
        assert e.outcome and e.outcome["state"] == "done" and rec.asks_waiting() == 0
        await person.call("kill", id=sid)


@pytest.mark.integration
async def test_the_persons_dismiss_ends_a_handed_entry_and_tells_the_seat(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _seat_with_entry(person, agent, tmp_path)
        rec = agent.sessions[sid]
        listed = (await person.call("inbox"))["handed"]
        assert [(e["id"], e["holder"], e["holder_name"]) for e in listed] == [("m-entry", sid, "tl")]
        assert all(e["id"] != "m-entry" for e in (await person.call("inbox"))["entries"]), "one copy: the seat's"
        got = await person.call("inbox_dismiss", msg=["m-entry"])
        assert got["dismissed"] == ["m-entry"]
        e = next(x for x in rec.inbox if x.id == "m-entry")
        assert e.outcome["state"] == "dismissed" and not e.owes and rec.asks_waiting() == 0
        assert any(x.from_ == "system" and "dismissed m-entry" in x.text for x in rec.inbox)
        assert (await person.call("inbox_dismiss", msg=["m-entry"]))["skipped"] == ["m-entry"]
        assert (await person.call("inbox"))["handed"] == [], "settled: no row waits on it"
        blocked = _handed("m-blocked", to=sid)
        blocked.outcome = {"state": "blocked", "text": "no repo", "at": "t", "by": "m-y"}
        rec.inbox.append(blocked)
        assert [e["id"] for e in (await person.call("inbox"))["handed"]] == ["m-blocked"]
        assert (await person.call("inbox_dismiss", msg=["m-blocked"]))["dismissed"] == ["m-blocked"]
        assert blocked.outcome["state"] == "dismissed" and (await person.call("inbox"))["handed"] == []
        await person.call("kill", id=sid)


@pytest.mark.integration
def test_the_seats_nudge_names_a_handed_entry_by_its_outcome(agent):
    s = _seat("idle")
    s.seat_due = {"at": "t", "by": "asks"}
    e = _handed(to=s.id)
    e.read_at = "2026-09-29T11:05:00Z"
    s.inbox.append(e)
    line = agent._nudge_line(s)
    assert "questions waiting" not in line and "1 entry the person handed you owes its outcome" in line
    q = MailEntry(id="m-q", from_="ao-mgr", to=[s.id], at="2026-09-29T11:00:00Z", kind="ask", text="?")
    s.inbox.append(q)
    assert agent._nudge_line(s).startswith("[shiftlead] you have 1 questions waiting — run `ao inbox`; 1 entry")


# -- TD-292 slice 4: Send to reviewer — a look handed to the techlead seat --------------------------


SHOT = "docs/mockups/reviews/2026-10-03-td292-row.png"
SHA = "0123456789abcdef0123456789abcdef01234567"


async def _look(person, tmp_path, *, kind: str = "ask") -> tuple[str, str, str]:
    async def mk(n: str, **kw) -> str:
        # one directory each: the anchor rule (§9 invariant 2); named for both, as an id is (§4.1)
        d = tmp_path / f"{tmp_path.name}-{n}"
        d.mkdir(exist_ok=True)
        return (await person.call("create", name=n, dir=str(d), adapter="agentshell", argv=["bash", "--norc"], **kw))[
            "id"
        ]

    builder, seat = (
        await mk("builder", unattended=True),
        await mk("tl", unattended=True, builtin="techlead", seat={"trigger": "asks"}),
    )
    extra = {"default": "Works"} if kind == "steer" else {"answers": ["Works", "Not right: x"]}
    async with LocalClient(caller=builder) as c:
        look = (
            await c.call(
                "msg",
                to="person",
                kind=kind,
                text="the row?",
                about="TD-292",
                shots=[SHOT],
                shots_at=SHA,
                shots_ref="td1307-shots-at",
                **extra,
            )
        )["entry"]["id"]
    return builder, seat, look


@pytest.mark.integration
async def test_send_to_reviewer_hands_a_look_to_the_seat_and_its_outcome_brings_it_back(agent, tmp_path):
    """Design §4.10 *A look*, §4.5a **Send to reviewer**: `inbox_hand` sends the seat a `handed` `ask`
    from the person with the look's text, `shots` and id and no bound, and snoozes the look until that
    debt closes; the seat's outcome clears the snooze and rides back on the look as `looked_by`."""
    await park_ticks(agent)
    async with LocalClient() as person:
        builder, seat, look = await _look(person, tmp_path)
        from sessionorc import witness

        agent._witness_repo = lambda d: witness.repo_named(d, [str(tmp_path)])
        agent._repos[str(tmp_path)] = {"root": str(tmp_path), "remote": "git@github.com:O/Repo.git"}
        got = await person.call("inbox_hand", msg=look, seat=seat)
        assert got["to"] == seat and got["msg"] == look
        # the press, witnessed inside the RPC (§4.4, TD-1386, TD-1390): its repo the sender's checkout's id
        assert [(r["repo"], r["text"]) for r in witness.records()] == [("o/repo", f"send-to-reviewer {look}")]
        rec = agent.sessions[seat]
        h = next(e for e in rec.inbox if e.id == got["handed"])
        assert (h.kind, h.from_, h.text, h.about) == ("ask", PERSON, "the row?", "TD-292")
        assert h.handed and h.shots == [SHOT] and h.look == look and h.bound is None
        assert (h.shots_at, h.shots_ref) == (SHA, "td1307-shots-at"), "the look's commit and branch handed too"
        assert h.handed_entry and rec.asks_waiting() == 1, "it fills the seat"
        mine = next(e for e in agent.person_inbox if e.id == look)
        assert mine.snoozed_for == h.id and mine.open, "set aside, still the person's to answer"
        assert agent.person_store.load()[-1].snoozed_for == h.id, "kept across a restart"
        with pytest.raises(AgentError, match="already with a reviewer"):
            await person.call("inbox_hand", msg=look, seat=seat)
        async with LocalClient(caller=seat) as tl:
            await tl.call("msg", to=PERSON, kind="note", outcome="done", for_=h.id, text="matches §4.5a Settings page")
        mine = next(e for e in agent.person_inbox if e.id == look)
        assert mine.snoozed_for is None and mine.open
        assert mine.looked_by == {"seat": seat, "text": "matches §4.5a Settings page"}
        assert rec.asks_waiting() == 0
        for sid in (builder, seat):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_handed_looks_wait_ends_by_unsnooze_or_dismiss_and_blocked_is_said(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        builder, seat, look = await _look(person, tmp_path)
        first = (await person.call("inbox_hand", msg=look, seat=seat))["handed"]
        # Unsnooze brings it back sooner; the handed ask still owes, and its outcome still lands on the look
        await person.call("inbox_snooze", msg=look)
        mine = next(e for e in agent.person_inbox if e.id == look)
        assert mine.snoozed_for is None
        async with LocalClient(caller=seat) as tl:
            await tl.call("msg", to=PERSON, kind="note", outcome="blocked", for_=first, text="no screenshot on main")
        assert mine.looked_by == {"seat": seat, "text": "blocked: no screenshot on main"}
        # handed again, then the person dismisses the handed row: the look returns with no line
        mine.looked_by = {"seat": seat, "text": "an earlier reading"}
        second = (await person.call("inbox_hand", msg=look, seat=seat))["handed"]
        assert mine.snoozed_for == second and mine.looked_by is None, "a new hand clears the old reading"
        await person.call("inbox_dismiss", msg=[second])
        assert mine.snoozed_for is None and mine.looked_by is None
        for sid in (builder, seat):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_send_to_reviewer_is_refused_in_words(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        builder, seat, look = await _look(person, tmp_path)
        async with LocalClient(caller=builder) as c:
            steer = (await c.call("msg", to="person", kind="steer", default="Works", text="the row?", shots=[SHOT]))[
                "entry"
            ]["id"]
            plain = (await c.call("msg", to="person", kind="ask", text="merge?"))["entry"]["id"]
        async with LocalClient(caller=seat) as tl:
            with pytest.raises(AgentError, match="a person's own act"):
                await tl.call("inbox_hand", msg=look, seat=seat)
        with pytest.raises(AgentError, match="is not a look"):
            await person.call("inbox_hand", msg=plain, seat=seat)
        with pytest.raises(AgentError, match="is a steer"):
            await person.call("inbox_hand", msg=steer, seat=seat)
        with pytest.raises(AgentError, match="has no techlead seat"):
            await person.call("inbox_hand", msg=look, seat="")
        with pytest.raises(AgentError, match="holds no entry m-nope"):
            await person.call("inbox_hand", msg="m-nope", seat=seat)
        await person.call("msg", to=builder, kind="reply", reply_to=look, text="Works", answer=0)
        with pytest.raises(AgentError, match="already answered"):
            await person.call("inbox_hand", msg=look, seat=seat)
        assert not any(e.look for e in agent.sessions[seat].inbox), "nothing was sent"
        # two presses at once send one ask: the second is refused while the first is in flight
        (tmp_path / "two").mkdir()
        _, seat2, look2 = await _look(person, tmp_path / "two")
        async with LocalClient() as tab1, LocalClient() as tab2:
            both = await asyncio.gather(
                tab1.call("inbox_hand", msg=look2, seat=seat2),
                tab2.call("inbox_hand", msg=look2, seat=seat2),
                return_exceptions=True,
            )
        assert sum(isinstance(x, dict) for x in both) == 1
        assert sum(1 for e in agent.sessions[seat2].inbox if e.look == look2) == 1
        for sid in (builder, seat):
            await person.call("kill", id=sid)


@pytest.mark.unit
def test_inbox_hand_travels_with_the_mailbox():
    assert "inbox_hand" in modes.MAILBOX


@pytest.mark.integration
async def test_a_withdrawn_look_leaves_its_handed_entry_owing(agent, tmp_path):
    """§4.10 *Withdrawing a question* (TD-1382): a look with a reviewer withdraws as any question does —
    the handed entry in the seat's inbox stands and owes, and `snoozed_for` is left as it is."""
    await park_ticks(agent)
    async with LocalClient() as person:
        builder, seat, look = await _look(person, tmp_path)
        got = await person.call("inbox_hand", msg=look, seat=seat)
        async with LocalClient(caller=builder) as c:
            assert (await c.call("msg_withdraw", id=look))["closed_reason"] == "withdrawn"
        h = next(e for e in agent.sessions[seat].inbox if e.id == got["handed"])
        assert h.owes and h.open, "the handed entry stands and owes"
        mine = next(e for e in agent.person_inbox if e.id == look)
        assert mine.closed_reason == "withdrawn" and mine.snoozed_for == h.id
        for sid in (builder, seat):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_read_of_one_entry_answers_that_entry_alone(agent, tmp_path):
    """`inbox {only}` (§4.5 *Page loads*, TD-3962): a mail fold's read, from `entries` or `handed`."""
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create", name="w", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc", "--noprofile"]
            )
        )["id"]
        async with LocalClient(caller=sid) as w:
            first = (await w.call("msg", to=PERSON, kind="ask", text="one?"))["entry"]["id"]
            await w.call("msg", to=PERSON, kind="note", text="two")
        handed = _handed(to=sid)
        agent.sessions[sid].inbox.append(handed)
        got = await person.call("inbox", id=PERSON, only=first)
        assert [e["id"] for e in got["entries"]] == [first] and got["handed"] == []
        assert "trail" not in got
        got = await person.call("inbox", id=PERSON, only=handed.id)
        assert got["entries"] == [] and [e["id"] for e in got["handed"]] == [handed.id]
        assert len((await person.call("inbox", id=PERSON))["entries"]) == 2


@pytest.mark.integration
async def test_a_looks_hand_off_passes_an_unable_first_tech_lead_and_names_the_seat_that_took_it(agent, tmp_path):
    """A live look's hand-off carries no team (§4.5 screen 12 *What follows an answer*), so the home chooses as for
    any blank pick (§4.9b *A handed entry*, TD-4095): past the first team's `limited` techlead to the next, `picked`
    false with both teams kept, and the press's words name the seat that took it."""
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    await park_ticks(agent)
    async with LocalClient() as person:
        first = await _seat_session(person, tmp_path / "a", team="ao", repo=str(repo), name="tl-ao")
        second = await _seat_session(person, tmp_path / "b", team="db", repo=str(repo), name="tl-db")
        agent.sessions[first].state, agent.sessions[first].limited_reset = "limited", None
        teams = [{"team": "ao", "seat": first, "name": "tl-ao"}, {"team": "db", "seat": second, "name": "tl-db"}]
        hand = {"head": "The ring", "type": "debt", "teams": teams}
        said = await agent._hand_on(repo, "board:0a1b2c3d", hand, "Not right: amber")
        got = next(e for e in agent.sessions[second].inbox if e.kind == "ask")
        assert said == {"ok": True, "words": f"handed to tl-db · {got.id}"}
        assert got.entry["picked"] is False and [t["team"] for t in got.entry["teams"]] == ["ao", "db"]
        await person.call("kill", id=first)
        await person.call("kill", id=second)
