"""The intake (design §4.9f *The intake*, *The hand-off, and what comes back*; TD-3635): a note on disk before it is
answered, its parts, the file marks, the hand-off to a techlead by `entry_add` and the 14 days."""

from __future__ import annotations

import base64
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks
from test_seat_policy import seats_run

from sessionorc import agent_common, intake, mail, paths, presses
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient


@pytest.fixture(autouse=True)
def _seats(request, monkeypatch):
    """The seats here are built-in tech leads' records, the one kind a switched home reads (§4.9e)."""
    if "agent" in request.fixturenames:
        seats_run(request.getfixturevalue("agent"), monkeypatch)


def _registry(tmp_path: Path, *names: str) -> dict[str, Path]:
    repos = {}
    for name in names:
        (tmp_path / name).mkdir(exist_ok=True)
        repos[name] = tmp_path / name
    home = paths.home()
    (home / "repos.txt").write_text("".join(f"{r}\n" for r in repos.values()))
    (home / "hosts.yml").write_text(f"local:\n  repos_registry: {home / 'repos.txt'}\n")
    return repos


async def _techlead(agent, person, repo: Path, team: str = "grind") -> str:
    """A techlead seat's record for `repo`, as a team's first Start writes it."""
    where = repo.parent / f"tl-{team}-{repo.name}"
    where.mkdir(exist_ok=True)
    sid = (
        await person.call(
            "create",
            name=f"tl-{team}-{repo.name}",
            dir=str(where),
            adapter="agentshell",
            argv=["bash", "--norc", "--noprofile"],
            unattended=True,
            supervised=True,
            prompt="the seat's brief",
            builtin="techlead",
            seat={"trigger": "asks", "tags": True},
        )  # fmt: skip
    )["id"]
    rec = agent.sessions[sid]
    rec.team, rec.repo = team, str(repo)
    agent.store.save(rec)
    return sid


def _asks(agent, seat: str) -> list:
    return [e for e in agent.sessions[seat].inbox if e.handed_entry]


async def _notes(person) -> list[dict]:
    return (await person.call("intake"))["notes"]


async def _part(person, pid: str) -> dict:
    return next(p for n in await _notes(person) for p in n["parts"] if p["id"] == pid)


def _seed(nid: str, *parts: dict, **more) -> dict:
    """A sorted note, as the sorter's answer leaves it (TD-3636)."""
    note = {
        "id": nid,
        "words": " ".join(p["words"] for p in parts),
        "at": datetime.now(UTC).isoformat(),
        "place": "",
        "priority": "medium",
        "team": "",
        "draft": "",
        "files": [],
        "source": "page",
        "state": "sorted",
        "why": "",
        "press": "",
        "parts": list(parts),
    } | more
    intake.write_note(note)
    return note


def _p(nid: str, n: int, words: str, **more) -> dict:
    more.setdefault("state", "ready")
    return intake.new_part(nid, n, words, **more)


async def _draft(person, *names: str) -> tuple[str, list[str]]:
    draft, out = "", []
    for name in names:
        got = await person.call("attach", draft=draft, name=name, data=base64.b64encode(name.encode()).decode())
        draft = got["draft"]
        out.append(got["path"])
    return draft, out


# -- the records --------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_title_the_home_makes_is_one_line_of_80():
    words = "\n\n  " + "word  " * 4000
    title = intake.title_of(words)
    assert len(title) <= 80 and title.endswith("word…") and "\n" not in title and "  " not in title
    assert intake.title_of("short\nsecond") == "short"


@pytest.mark.unit
def test_only_the_drafts_own_paths_become_marks(tmp_path):
    folder = tmp_path / "draft-00000001"
    words = f"see {folder}/a.png. and {folder}/a.png.bak, not /etc/a.png or a.png or [a.png]"
    text, files = intake.to_marks(words, folder, ["a.png", "a.png.bak", "unused.png"])
    assert files == ["a.png", "a.png.bak"]
    assert intake.drawn(text) == "see [a.png]. and [a.png.bak], not /etc/a.png or a.png or [a.png]"
    assert str(folder) not in text
    assert intake.to_paths(text, folder) == words
    for after in ("--see it", ".Then", "_x", "s", ".bak2"):
        text, files = intake.to_marks(f"{folder}/a.png{after}", folder, ["a.png"])
        assert files == ["a.png"] and intake.drawn(text) == f"[a.png]{after}", after


@pytest.mark.unit
def test_an_answer_after_a_press_on_the_whole_part_is_thrown_away():
    note = {"state": "new", "parts": [_p("n-00000001", 0, "x", state="whole")]}
    intake.settle(note)
    assert intake.apply_answer(note, [_p("n-00000001", 1, "y")]) is False
    assert [p["id"] for p in note["parts"]] == ["n-00000001.0"]
    fresh = {"state": "sorting", "parts": []}
    assert intake.apply_answer(fresh, [_p("n-00000001", 1, "y")]) and fresh["state"] == "sorted"


@pytest.mark.unit
def test_the_14_days_never_take_a_note_with_a_part_waiting():
    now = datetime.now(UTC)
    old = (now - timedelta(days=30)).isoformat()
    sent = _p("n-00000001", 1, "x") | {"state": "sent", "done_at": old}
    assert intake.expired({"parts": [sent]}, now)
    assert not intake.expired({"parts": [sent, _p("n-00000001", 2, "y")]}, now)
    young = sent | {"done_at": (now - timedelta(days=13)).isoformat()}
    assert not intake.expired({"parts": [sent, young]}, now)


@pytest.mark.unit
def test_the_hand_off_keys():
    from sessionorc.agent_inbox import HAND_KEY_RE

    assert HAND_KEY_RE.fullmatch("intake:n-0a1b2c3d.2") and HAND_KEY_RE.fullmatch("shiftlead:board:0a1b2c3d")
    for bad in ("intake:n-0a1b2c3d", "intake:n-0a1b2c3d.02", "intake:x.1", "shiftlead:intake:n-0a1b2c3d.1"):
        assert not HAND_KEY_RE.fullmatch(bad), bad


# -- adding -------------------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_note_is_on_disk_before_the_call_answers_and_one_id_is_one_note(agent, tmp_path):
    _registry(tmp_path)
    await park_ticks(agent)
    async with LocalClient() as c:
        got = await c.call("intake_add", words="buy a lamp\nand fix the footer", op="op-one", wait=5)
        note = intake.read_note(got["id"])
        assert note and note["state"] == "new" and [p["state"] for p in note["parts"]] == ["whole"]
        assert note["parts"][0]["title"] == "buy a lamp" and note["parts"][0]["id"] == f"{got['id']}.0"
        assert stat.S_IMODE(intake.note_file(got["id"]).stat().st_mode) == 0o600
        again = await c.call("intake_add", words="buy a lamp\nand fix the footer", op="op-one", wait=5)
        assert again["id"] == got["id"] and len(await _notes(c)) == 1


@pytest.mark.integration
async def test_an_add_cut_short_runs_again_and_writes_one_note(agent, tmp_path):
    """§4.4 *A press sent twice is carried out once*: a home stopped under an Add leaves its line with no end, and the
    same id again finds the note it wrote, or writes the one it did not."""
    _registry(tmp_path, "alpha")
    async with LocalClient() as person:
        first = await person.call("intake_add", words="w", op="op-lost", wait=5)
        for oid in ("op-lost", "op-unwritten"):  # begun, never ended: after the write, and before it
            presses.Presses().begin(oid, "intake_add", "intake:new", "now")
        agent._presses_file = presses.Presses()
        again = await person.call("intake_add", words="w", op="op-lost", wait=5)
        other = await person.call("intake_add", words="v", op="op-unwritten", wait=5)
    assert again["id"] == first["id"] != other["id"]
    notes, bad = intake.read_notes()
    assert bad == [] and sorted(n["words"] for n in notes) == ["v", "w"]


async def test_a_note_one_byte_over_is_refused_with_nothing_written(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        for bad, said in (
            ({"words": "x" * (intake.NOTE_CAP + 1)}, r"too long to add in one go \(25 of 24 KB\). Add it in two."),
            ({"words": "  "}, "no words"),
            ({"words": "x", "place": "nowhere"}, "no registered repo"),
            ({"words": "x", "place": "personal"}, "no Personal repo"),
            ({"words": "x", "priority": "urgent"}, "priority"),
        ):
            with pytest.raises(AgentError, match=said):
                await c.call("intake_add", **bad)
        assert repos and not list(intake.intake_dir().glob("*"))


@pytest.mark.integration
async def test_a_session_is_refused_every_call(agent, tmp_path):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _techlead(agent, person, tmp_path / "shop")
    async with LocalClient(caller=sid) as s:
        for name, params in (
            ("intake_add", {"words": "x"}),
            ("intake", {}),
            ("intake_act", {"part": "n-00000000.0", "act": "drop"}),
            ("intake_approve", {"parts": ["n-00000000.0"]}),
        ):
            with pytest.raises(AgentError, match="a person's own act"):
                await s.call(name, **params)
    assert {"intake_add", "intake", "intake_act", "intake_approve"} <= mail.PERSON_ONLY


# -- the hand-off -------------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_named_repos_note_of_24_kb_arrives_whole_and_again_when_moved(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    words = "the first line\nthe second line\n" + "é" * ((intake.NOTE_CAP - 31) // 2)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"], team="alpha")
        other = await _techlead(agent, c, repos["shop"], team="beta")
        got = await c.call("intake_add", words=words, place="shop", priority="high")
        assert got["handed"] is True and got["why"] == ""
        (e,) = _asks(agent, seat)
        assert e.id == got["ask"] and e.text == words.strip() and e.subject == "the first line"
        assert e.entry["key"] == f"intake:{got['part']}" and e.entry["type"] == ""
        assert e.entry["title"] == "the first line"
        assert e.entry["priority"] == "high" and "owner" not in e.entry
        # a move to another seat carries the text as it is; a pass-up is refused, the question being the person's
        assert [t["team"] for t in e.entry["teams"]] == ["alpha", "beta"]
        agent.sessions[seat].state, agent.sessions[seat].limited_reset = "limited", None
        await agent._reroute_waiting(datetime.now(UTC))
        (moved,) = [x for x in _asks(agent, other) if x.open]
        assert moved.text == words.strip() and moved.entry["team"] == "beta" and moved.entry["key"] == e.entry["key"]
        async with LocalClient(caller=other) as tl:
            with pytest.raises(AgentError, match="the person's own question"):
                await tl.call("pass_up", id=moved.id, recommend="File it", question="Should the shop keep this note?")


@pytest.mark.integration
async def test_every_other_message_is_still_refused_past_4_kb(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    long = "x" * (mail.TEXT_CAP + 1)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        with pytest.raises(AgentError, match="over 4096"):
            await c.call("msg", to=seat, kind="note", text=long)
        with pytest.raises(AgentError, match="over 4096"):
            await c.call("entry_add", repo="shop", type="debt", text=long)
        with pytest.raises(AgentError, match="over 4096"):  # a board line's hand-off among them
            await c.call("entry_add", repo="shop", type="debt", text=long, key="shop:board:0a1b2c3d")
        with pytest.raises(AgentError, match="hand-off's key"):
            await c.call("entry_add", repo="shop", type="debt", text="x", key="shop:other:0a1b2c3d")
        # a board key's subject is still the second line; an intake key's is never it
        got = await c.call("entry_add", repo="shop", type="debt", text="relay\nthe line", key="shop:board:0a1b2c3d")
        assert next(e for e in _asks(agent, seat) if e.id == got["id"]).subject == "the line"
        got = await c.call("entry_add", repo="shop", type="", text="one\ntwo", key="intake:n-00000001.1")
        assert next(e for e in _asks(agent, seat) if e.id == got["id"]).subject == "one"


@pytest.mark.integration
async def test_an_approved_part_of_48_kb_with_files_and_an_open_question_arrives_whole(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        draft, (path,) = await _draft(c, "shelf.png")
        nid = "n-00000001"
        mark, files = intake.to_marks(path, paths.attachments_dir() / draft, ["shelf.png"])
        words = mark + " " + "w" * (intake.PART_CAP - len(path) - 1)
        answers = [{"label": "File it, decide later", "kind": "as_is", "place": ""}]
        part = _p(nid, 1, words, place="shop", state="clarify", question="Which shelf is it?", answers=answers)
        _seed(nid, part, draft=draft, files=files)
        got = await c.call("intake_act", part=part["id"], act="answer", pick=0)
        assert got["sent"], got
        (e,) = _asks(agent, seat)
        copy = e.text.split()[0]
        assert Path(copy).read_bytes() == b"shelf.png" and Path(copy).parent.name != draft
        claim = json.loads((Path(copy).parent / paths.DRAFT_CLAIM).read_text())
        assert claim["by"] == f"hand:{e.id}"
        assert e.text.endswith("Still open, to decide later: Which shelf is it?")
        assert e.text.count("w") >= intake.PART_CAP - len(path) - 1


@pytest.mark.integration
async def test_two_files_in_two_parts_each_get_their_own_copy_alone(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        draft, found = await _draft(c, "one.png", "two.png")
        folder = paths.attachments_dir() / draft
        nid = "n-00000002"
        parts = []
        for n, (path, name) in enumerate(zip(found, ["one.png", "two.png"], strict=True), 1):
            text, _ = intake.to_marks(f"part {n} {path}", folder, [name])
            parts.append(_p(nid, n, text, place="shop", title=f"part {n}"))
        _seed(nid, *parts, draft=draft, files=["one.png", "two.png"])
        got = await c.call("intake_approve", parts=[p["id"] for p in parts])
        assert [r["sent"] for r in got["results"]] == [True, True]
        for e, mine, other in zip(_asks(agent, seat), ["one.png", "two.png"], ["two.png", "one.png"], strict=True):
            path = Path(e.text.split()[-1])
            assert path.name == mine
            assert [f.name for f in path.parent.iterdir() if f.name != paths.DRAFT_CLAIM] == [mine]
            assert other not in e.text and draft not in e.text


@pytest.mark.integration
async def test_a_note_with_a_named_repo_hands_over_copies_and_a_node_is_told(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        draft, (path,) = await _draft(c, "shelf.png")
        outside = "/etc/hostname"
        got = await c.call("intake_add", words=f"look {path} and {outside}", place="shop", draft=draft)
        (e,) = _asks(agent, seat)
        copy = e.text.split()[1]
        assert got["handed"] and draft not in e.text and outside in e.text and Path(copy).is_file()
        assert "cannot open them" not in e.text
        rec = agent.sessions[seat]
        real = agent._question_seat

        async def on_node(*a, **kw):
            agent._question_seat = real  # the intake's own read alone: the send goes to the real record
            found = await real(*a, **kw)
            far = type(found).from_dict(found.to_dict())
            far.host = "contractmatch"
            return far

        agent._question_seat = on_node
        draft, (path,) = await _draft(c, "far.png")
        await c.call("intake_add", words=f"far {path}", place="shop", draft=draft)
        text = [x for x in _asks(agent, rec.id) if "far" in x.text][-1].text
        assert text.endswith(f"The pictures are on {agent.host}, and this machine cannot open them.")


@pytest.mark.integration
async def test_no_word_of_another_part_goes_and_approve_all_takes_only_what_it_may(agent, tmp_path):
    repos = _registry(tmp_path, "shop", "bare")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        nid = "n-00000003"
        parts = [
            _p(nid, 1, "secret alpha", place="nowhere"),
            _p(nid, 2, "no place gamma"),
            _p(nid, 3, "bare delta", place="bare"),
            _p(nid, 4, "good epsilon", place="shop"),
            _p(nid, 5, "not asked zeta", place="shop"),
        ]
        _seed(nid, *parts)
        got = await c.call("intake_approve", parts=[p["id"] for p in parts[:4]])
        said = {r["part"]: r for r in got["results"]}
        assert [said[p["id"]]["sent"] for p in parts[:4]] == [False, False, False, True]
        assert said[parts[2]["id"]]["why"] == "bare has no techlead, so a session files it with you."
        assert "no place" in said[parts[1]["id"]]["why"]
        (e,) = _asks(agent, seat)
        assert e.text == "good epsilon"
        assert (await _part(c, parts[4]["id"]))["state"] == "ready"
        with pytest.raises(AgentError, match="has no techlead"):
            await c.call("intake_act", part=parts[2]["id"], act="approve")


@pytest.mark.integration
async def test_approving_twice_is_one_ask(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        nid = "n-00000004"
        _seed(nid, _p(nid, 1, "once", place="shop"))
        a = await c.call("intake_act", part=f"{nid}.1", act="approve")
        b = await c.call("intake_act", part=f"{nid}.1", act="approve")
        assert a["sent"] and b["sent"] and a["ask"] == b["ask"] and len(_asks(agent, seat)) == 1


@pytest.mark.integration
async def test_a_refused_hand_off_leaves_its_part_and_approve_sends_it_once(agent, tmp_path, monkeypatch):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        real = agent.rpc_entry_add

        async def refuse(**kw):
            raise RpcError("its mailbox is full")

        agent.rpc_entry_add = refuse
        got = await c.call("intake_add", words="try me", place="shop")
        assert got["handed"] is False and got["why"] == "its mailbox is full"
        p = await _part(c, got["part"])
        assert p["state"] == "ready" and p["why"] == "its mailbox is full"
        agent.rpc_entry_add = real
        said = await c.call("intake_act", part=got["part"], act="approve")
        assert said["sent"] and len(_asks(agent, seat)) == 1


@pytest.mark.integration
@pytest.mark.parametrize("stop", ["before_send", "after_send"])
async def test_a_home_stopped_while_sending_sends_it_once(agent, tmp_path, stop):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        real = agent.rpc_entry_add

        async def stopped(**kw):
            if stop == "after_send":
                await real(**kw)
            raise ConnectionError("the home stopped")

        agent.rpc_entry_add = stopped
        with pytest.raises(AgentError):
            await c.call("intake_add", words="keep me", place="shop")
        (note,) = await _notes(c)
        assert note["parts"][0]["state"] == "sending" and note["words"] == "keep me"
        agent.rpc_entry_add = real
        if stop == "after_send":
            assert (await c.call("intake_act", part=note["parts"][0]["id"], act="approve"))["sent"]
        await agent._intake_resume()
        (note,) = await _notes(c)
        assert note["parts"][0]["state"] == "sent" and len(_asks(agent, seat)) == 1
        await agent._intake_resume()
        assert len(_asks(agent, seat)) == 1


@pytest.mark.integration
async def test_two_teams_take_a_part_with_no_team_picked_in_the_ledgers_order(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        first = await _techlead(agent, c, repos["shop"], team="alpha")
        second = await _techlead(agent, c, repos["shop"], team="beta")
        got = await c.call("intake_add", words="either", place="shop")
        assert got["handed"], got
        assert [len(_asks(agent, s)) for s in (first, second)] == [1, 0]
        agent._repos[str(repos["shop"])] = {"ledger": {"declared_teams": ["beta", "alpha"]}}
        got = await c.call("intake_add", words="other", place="shop")
        assert got["handed"] and len(_asks(agent, second)) == 1
        with pytest.raises(RpcError, match="name one with --team"):  # a question, not an entry
            await agent._question_seat(repo="shop")


@pytest.mark.integration
async def test_a_blank_pick_passes_over_a_stopped_first_team(agent, tmp_path):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    del agent._builtin_hold  # the hold is this test's subject: each team's started or stopped mark
    agent._host_rec["teams"] = {
        t: {"started": {"since": "2026-12-01T09:00:00Z", "by": "person"}} for t in ("alpha", "beta")
    }
    async with LocalClient() as c:
        first = await _techlead(agent, c, repos["shop"], team="alpha")
        second = await _techlead(agent, c, repos["shop"], team="beta")
        await c.call("kill", id=first)  # the person stops alpha: its seat is held, and still able
        agent._host_rec["teams"]["alpha"] = {"stopped": {"at": "2026-12-01T10:00:00Z", "by": "person"}}
        assert agent._seat_held(agent.sessions[first], list(agent._graph().values()))
        got = await c.call("intake_add", words="either", place="shop")
        assert got["handed"], got
        assert [len(_asks(agent, s)) for s in (first, second)] == [0, 1]


@pytest.mark.integration
async def test_a_stopped_team_takes_a_part_and_one_never_started_refuses_it(agent, tmp_path):
    repos = _registry(tmp_path, "shop", "new")
    await park_ticks(agent)
    (paths.home() / "settings.yml").write_text(f"teams:\n  t:\n    repo: {repos['new']}\n")
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        rec = agent.sessions[seat]
        await c.call("kill", id=seat)
        rec.state = "closed"
        agent.store.save(rec)
        nid = "n-00000005"
        _seed(nid, _p(nid, 1, "a", place="shop"), _p(nid, 2, "b", place="new"))
        assert (await c.call("intake_act", part=f"{nid}.1", act="approve"))["sent"]
        with pytest.raises(AgentError, match="new's team has never been started"):
            await c.call("intake_act", part=f"{nid}.2", act="approve")


# -- the whole part, the answers and the days ----------------------------------------------------


@pytest.mark.integration
async def test_a_whole_part_is_dropped_brought_back_placed_and_refused(agent, tmp_path):
    repos = _registry(tmp_path, "shop", "bare")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        got = await c.call("intake_add", words="sort me")
        pid = f"{got['id']}.0"
        for act in ("approve", "answer"):
            with pytest.raises(AgentError):
                await c.call("intake_act", part=pid, act=act, pick=0)
        with pytest.raises(AgentError, match="place alone"):
            await c.call("intake_act", part=pid, act="fix", words="on a phone")
        await c.call("intake_act", part=pid, act="priority", priority="high")
        assert (await _notes(c))[0]["priority"] == "high"
        assert (await c.call("intake_act", part=pid, act="drop"))["state"] == "dropped"
        (note,) = await _notes(c)
        assert note["state"] == "sorted" and [p["state"] for p in note["parts"]] == ["dropped"]
        with pytest.raises(AgentError):
            await c.call("intake_act", part=pid, act="approve")
        await c.call("intake_act", part=pid, act="bring_back")
        (note,) = await _notes(c)
        assert note["state"] == "unsorted" and note["why"] == "you brought it back"
        assert note["parts"][0]["state"] == "whole"
        await c.call("intake_act", part=pid, act="sort_again")
        assert (await _notes(c))[0]["state"] == "new"
        got = await c.call("intake_act", part=pid, act="fix", place="shop")
        assert got["sent"] and _asks(agent, seat)[0].text == "sort me"
        with pytest.raises(AgentError, match="sorted since"):
            _seed("n-00000009", _p("n-00000009", 1, "x"))
            await c.call("intake_act", part="n-00000009.0", act="drop")


@pytest.mark.integration
async def test_a_part_that_may_be_an_entry_is_asked_both_in_turn(agent, tmp_path):
    repos = _registry(tmp_path, "shop", "bare")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        nid = "n-00000006"
        answers = [{"label": "Drop it", "kind": "drop", "place": ""}]
        _seed(
            nid,
            _p(nid, 1, "both", place="shop", state="clarify", seen="shop#TD-1", question="Is it?", answers=answers),
            _p(nid, 2, "only seen", place="shop", state="clarify", seen="shop#TD-2"),
            _p(nid, 3, "bare seen", place="bare", state="clarify", seen="bare#TD-3"),
        )
        with pytest.raises(AgentError, match="first: is this shop#TD-1"):
            await c.call("intake_act", part=f"{nid}.1", act="answer", pick=0)
        with pytest.raises(AgentError, match="first: is this"):
            await c.call("intake_act", part=f"{nid}.1", act="answer", choice="send")
        assert (await c.call("intake_act", part=f"{nid}.1", act="answer", choice="new"))["state"] == "clarify"
        assert (await c.call("intake_act", part=f"{nid}.1", act="answer", pick=0))["state"] == "dropped"
        got = await c.call("intake_act", part=f"{nid}.2", act="answer", choice="send")
        assert got["sent"] and _asks(agent, seat)[0].text == "only seen"
        assert (await c.call("intake_act", part=f"{nid}.3", act="answer", choice="new"))["state"] == "ready"


@pytest.mark.integration
async def test_answers_place_as_is_and_words_and_the_added_bounds(agent, tmp_path):
    repos = _registry(tmp_path, "shop", "bare")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        nid = "n-00000007"
        here = [{"label": "shop's", "kind": "place", "place": "shop"}]
        bare = [{"label": "bare's", "kind": "place", "place": "bare"}]
        _seed(
            nid,
            _p(nid, 1, "a", state="clarify", question="Where?", answers=here),
            _p(nid, 2, "b", state="clarify", question="Where?", answers=bare),
            _p(nid, 3, "c", place="shop", state="clarify", question="Which?"),
            _p(nid, 4, "d" * (intake.PART_CAP - 10), place="shop", state="clarify", question="Which?"),
        )
        assert (await c.call("intake_act", part=f"{nid}.1", act="answer", pick=0))["sent"]
        got = await c.call("intake_act", part=f"{nid}.2", act="answer", pick=0)
        assert got["state"] == "ready" and not got["sent"] and (await _part(c, f"{nid}.2"))["place"] == "bare"
        with pytest.raises(AgentError, match="too long"):
            await c.call("intake_act", part=f"{nid}.3", act="answer", words="x" * (intake.ADD_CAP + 1))
        with pytest.raises(AgentError, match="too long"):
            await c.call("intake_act", part=f"{nid}.4", act="answer", words="x" * 20)
        got = await c.call("intake_act", part=f"{nid}.3", act="answer", words="the footer")
        assert got["state"] == "rereading" and (await _part(c, f"{nid}.3"))["added"] == ["the footer"]
        assert len(_asks(agent, seat)) == 1
        got = await c.call("intake_act", part=f"{nid}.2", act="fix", place="shop", owner="you")
        assert got["sent"] and _asks(agent, seat)[-1].entry["owner"] == "person"


@pytest.mark.integration
async def test_a_session_on_a_part_marks_it_once_the_create_lands(agent, tmp_path):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        draft, (path,) = await _draft(c, "shelf.png")
        got = await c.call("intake_add", words=f"file {path}", draft=draft)
        pid = f"{got['id']}.0"
        start = await c.call("intake_act", part=pid, act="session")
        assert start["words"] == f"file {paths.attachments_dir() / start['draft']}/shelf.png"
        assert (await _part(c, pid))["state"] == "whole", "a form left there changes nothing"
        args = {"name": "w", "dir": str(tmp_path), "adapter": "shell", "argv": ["bash", "--norc"]}
        with pytest.raises(AgentError):
            await c.call("create", **{**args, "dir": str(tmp_path / "missing")}, draft=start["draft"], intake_part=pid)
        assert (await _part(c, pid))["state"] == "whole"
        s = await c.call("create", **args, draft=start["draft"], intake_part=pid)
        p = await _part(c, pid)
        assert p["state"] == "session" and p["session"] == s["id"]
        assert json.loads((paths.attachments_dir() / start["draft"] / paths.DRAFT_CLAIM).read_text())["by"] == s["id"]
        with pytest.raises(AgentError, match="that entry is session"):
            await c.call("create", **{**args, "name": "w2", "dir": str(tmp_path / "shop")}, intake_part=pid)
        await c.call("kill", id=s["id"])


@pytest.mark.integration
async def test_a_node_sessions_draft_is_claimed_at_the_home(agent, tmp_path, monkeypatch):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    sent: list[dict] = []

    async def route(name, params, caller, target):
        sent.append(dict(params))
        if params.get("name") == "refused":
            raise RpcError("no")
        return {"id": "ao-w"}

    monkeypatch.setattr(agent, "_route_act", route)
    monkeypatch.setattr(agent, "_act_host", lambda name, params: "far" if name == "create" else None)
    async with LocalClient() as c:
        draft, (path,) = await _draft(c, "shelf.png")
        got = await c.call("intake_add", words=f"file {path}", draft=draft)
        pid = f"{got['id']}.0"
        start = await c.call("intake_act", part=pid, act="session")
        base = {"dir": "/x", "host": "far", "draft": start["draft"], "intake_part": pid}
        with pytest.raises(AgentError):
            await c.call("create", name="refused", **base)
        assert (await _part(c, pid))["state"] == "whole"
        await c.call("create", name="w", **base)
        assert all("draft" not in p and "intake_part" not in p for p in sent)
        claim = json.loads((paths.attachments_dir() / start["draft"] / paths.DRAFT_CLAIM).read_text())
        assert claim["by"] == "ao-w@far" and (await _part(c, pid))["session"] == "ao-w@far"


@pytest.mark.integration
@pytest.mark.parametrize("later", [{"start_at": "2027-01-01T00:00:00Z"}, {"held": True}])
async def test_a_node_create_on_a_part_is_not_started_later(agent, tmp_path, monkeypatch, later):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    sent: list[dict] = []

    async def route(name, params, caller, target):
        sent.append(dict(params))
        return {"id": "ao-w"}

    monkeypatch.setattr(agent, "_route_act", route)
    monkeypatch.setattr(agent, "_act_host", lambda name, params: "far" if name == "create" else None)
    async with LocalClient() as c:
        pid = f"{(await c.call('intake_add', words='later'))['id']}.0"
        with pytest.raises(AgentError, match="started now"):
            await c.call("create", name="w", dir="/x", host="far", intake_part=pid, **later)
        assert not sent and (await _part(c, pid))["state"] == "whole"


@pytest.mark.integration
async def test_a_team_picked_at_the_add_stays_with_its_repo(agent, tmp_path):
    repos = _registry(tmp_path, "shop", "catalog")
    await park_ticks(agent)
    async with LocalClient() as c:
        got = await c.call("intake_add", words="move me", place="shop", team="alpha")
        assert not got["handed"], "shop has no techlead yet"
        seat = await _techlead(agent, c, repos["catalog"], team="cat")
        moved = await c.call("intake_act", part=got["part"], act="fix", place="catalog")
        assert moved["sent"], moved
        assert len(_asks(agent, seat)) == 1


@pytest.mark.integration
@pytest.mark.parametrize("change", [{"owner": "you"}, {"place": "shop", "owner": "you"}, {"words": "more"}])
async def test_fix_it_on_a_part_read_again_takes_a_place_alone(agent, tmp_path, change):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["shop"])
        nid = "n-00000009"
        _seed(nid, _p(nid, 1, "a", place="shop"))
        pid = f"{nid}.1"
        assert (await c.call("intake_act", part=pid, act="fix", words="on a phone"))["state"] == "rereading"
        with pytest.raises(AgentError, match="takes a place alone"):
            await c.call("intake_act", part=pid, act="fix", **change)
        assert (await _part(c, pid))["state"] == "rereading" and not _asks(agent, seat)
        assert (await c.call("intake_act", part=pid, act="fix", place="shop"))["sent"]


@pytest.mark.integration
async def test_a_note_and_its_folder_go_after_14_days(agent, tmp_path):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        draft, (path,) = await _draft(c, "shelf.png")
        got = await c.call("intake_add", words=f"old {path}", draft=draft)
        kept = await c.call("intake_add", words="waits")
        await c.call("intake_act", part=f"{got['id']}.0", act="drop")
        folder = paths.attachments_dir() / draft
        now = datetime.now(UTC)
        await agent._intake_prune(now + timedelta(days=13))
        assert folder.is_dir() and len(await _notes(c)) == 2
        agent._prune_runs(now + timedelta(days=13), set(), set())
        assert folder.is_dir(), "a note's folder is kept while the note is"
        await agent._intake_prune(now + timedelta(days=15))
        assert [n["id"] for n in await _notes(c)] == [kept["id"]] and not folder.exists()


@pytest.mark.integration
async def test_fix_it_with_an_owner_alone_keeps_the_question_of_a_part_with_no_place(agent, tmp_path):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        nid = "n-00000007"
        ask = {"question": "where?", "answers": [{"label": "shop", "kind": "place", "place": "shop"}]}
        _seed(nid, _p(nid, 1, "a", state="clarify", **ask))
        got = await c.call("intake_act", part=f"{nid}.1", act="fix", owner="you")
        part = await _part(c, f"{nid}.1")
        assert got["state"] == part["state"] == "clarify" and part["whose"] == "you"
        assert part["question"] == "where?" and part["answers"] == ask["answers"]


@pytest.mark.integration
async def test_a_part_dropped_while_read_again_comes_back_with_the_state_it_left(agent, tmp_path):
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        nid = "n-00000008"
        _seed(nid, _p(nid, 1, "a", state="clarify", question="which?"))
        pid = f"{nid}.1"
        assert (await c.call("intake_act", part=pid, act="answer", words="the big one"))["state"] == "rereading"
        await c.call("intake_act", part=pid, act="drop")
        assert (await c.call("intake_act", part=pid, act="bring_back"))["state"] == "rereading"
        part = await _part(c, pid)
        assert part["was"] == "clarify" and "left" not in part


@pytest.mark.integration
async def test_a_draft_left_unclaimed_by_a_stopped_home_is_claimed_at_the_start(agent, tmp_path, monkeypatch):
    repos = _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as c:
        await _techlead(agent, c, repos["shop"])
        draft, (path,) = await _draft(c, "shelf.png")
        folder = paths.attachments_dir() / draft

        def stopped(*_a):
            raise OSError("the home stopped")

        with monkeypatch.context() as m:
            m.setattr(agent_common, "claim_draft", stopped)
            got = await c.call("intake_add", words=f"see {path}", draft=draft)
        assert not (folder / paths.DRAFT_CLAIM).exists()
        await agent._intake_resume()
        assert json.loads((folder / paths.DRAFT_CLAIM).read_text())["by"] == f"intake:{got['id']}"
        agent._prune_runs(datetime.now(UTC) + timedelta(days=2), set(), set())
        assert folder.is_dir()


@pytest.mark.integration
async def test_when_a_part_started_waiting_anew_is_kept(agent, tmp_path):
    """The Queue counts its two minutes from the press that set a part waiting again (§4.9f, TD-3639)."""
    _registry(tmp_path, "shop")
    await park_ticks(agent)
    async with LocalClient() as person:
        nid = (await person.call("intake_add", words="one thing"))["id"]
        await person.call("intake_act", part=f"{nid}.0", act="sort_again")
        assert intake.read_note(nid)["since"]
        note = intake.read_note(nid)
        intake.apply_answer(note, [intake.new_part(nid, 1, "one thing", state="ready", place="shop")])
        intake.write_note(note)
        got = await person.call("intake_act", part=f"{nid}.1", act="fix", words="on a phone")
    assert got["state"] == "rereading" and got["place"] == "shop"
    assert intake.read_note(nid)["parts"][0]["asked_at"]


async def test_each_teams_machine_is_said_for_the_pick(agent, tmp_path):
    """§4.9f *Files and a team on another machine*: **Team** moves the line, so the reading names each team's host."""
    repos = _registry(tmp_path, "alpha")
    async with LocalClient() as person:
        await _techlead(agent, person, repos["alpha"], "near")
        far = await _techlead(agent, person, repos["alpha"], "far")
        agent.sessions[far].host = "node1"
        (place,) = (await person.call("intake"))["places"]
    assert place["team_away"] == {"near": "", "far": "node1"}


async def test_intake_says_what_became_of_an_unheard_add(agent, tmp_path):
    """§4.9f *The words are not lost*: the form asks by the press's id before it sends the words again."""
    _registry(tmp_path, "alpha")
    async with LocalClient() as person:
        assert (await person.call("intake", press="op-none"))["press"] == {"state": "nothing"}
        added = await person.call("intake_add", words="w", op="op-one", wait=5)
        said = (await person.call("intake", press="op-one"))["press"]
    assert said == {"state": "added", **added}
