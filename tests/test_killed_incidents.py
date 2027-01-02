"""The person is told once when the machine kills sessions (design §4.2 *A session the machine ended*, *The incident
store* to *What the clients read*; §4.5a *Inbox row: sessions killed*; §4.10 *What is told*; TD-2641, built by
TD-2820): the take and its left-outs, the join, the snapshot of what a session held, the tell, settle and drop, the
row's words, the state row's exception, the Dismiss and the push once."""

from __future__ import annotations

import asyncio
import json
import os
import signal
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks, wait_state

from sessionorc import killed, modes
from sessionorc import settings as settings_mod
from sessionorc.client import LocalClient
from sessionorc.mail import PERSON_ONLY
from sessionorc.models import ProgressEntry, Session
from shiftlead.ui import help as help_mod
from shiftlead.ui.inbox import killed_held, killed_rows, killed_title, state_kind

SHELL = ["bash", "--norc", "--noprofile"]
T0 = datetime(2026, 12, 2, 22, 14, 3, tzinfo=UTC)


def _z(t: datetime) -> str:
    return killed.stamp(t)


def _rec(sid: str, at: datetime, **kw) -> SimpleNamespace:
    """A record as the pass reads it."""
    base = {
        "id": sid,
        "name": kw.pop("name", sid),
        "state": "exited",
        "host": "kmaster",
        "ended": {"how": "signal", "at": _z(at), "signal": 9, "oom": _z(at)},
        "unattended": False,
        "team": "",
        "progress": [],
        "git": None,
        "repo": None,
        "created": _z(at - timedelta(hours=1)),
        "superseded_by": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _book(since: datetime = T0 - timedelta(days=1)) -> dict:
    return {"since": _z(since), "incidents": []}


# -- the take, its left-outs and the join -----------------------------------------------------------------------------


@pytest.mark.unit
def test_the_take_reads_machine_ended_and_leaves_out_tools_shells_quits_and_old_endings():
    book = _book()
    graph = {
        "ao-a-1": _rec("ao-a-1", T0),
        "ao-gone-1": _rec("ao-gone-1", T0 + timedelta(seconds=5), ended={"how": "gone", "at": _z(T0), "found": _z(T0)}),
        "ao--tools-x": _rec("ao--tools-x", T0),  # a tools shell
        "ao-quit-1": _rec("ao-quit-1", T0, ended={"how": "signal", "at": _z(T0), "signal": 2}),  # the person's ^C
        "ao-pane-1": _rec("ao-pane-1", T0, ended={"how": "pane", "at": _z(T0), "code": None}),
        "ao-kill-1": _rec("ao-kill-1", T0, ended={"how": "kill", "at": _z(T0), "by": "person"}),
        "ao-live-1": _rec("ao-live-1", T0, state="idle"),
        "ao-old-1": _rec("ao-old-1", T0 - timedelta(days=2)),  # before `since`: the build's first run
        "ao-closed-1": _rec("ao-closed-1", T0 + timedelta(seconds=9), state="closed"),
    }
    assert killed.take(book, graph, T0 + timedelta(seconds=10), home="kmaster")
    [inc] = book["incidents"]
    assert [ln["id"] for ln in inc["sessions"]] == ["ao-a-1", "ao-gone-1", "ao-closed-1"], "in `ended.at` order"
    assert not killed.take(book, graph, T0 + timedelta(seconds=20), home="kmaster"), "never a session taken twice"


@pytest.mark.unit
def test_the_first_pass_stamps_since_and_takes_nothing_older():
    book = killed.empty()
    graph = {"ao-a-1": _rec("ao-a-1", T0)}
    assert killed.take(book, graph, T0 + timedelta(seconds=1), home="kmaster")
    assert book["since"] == _z(T0 + timedelta(seconds=1)) and book["incidents"] == []


@pytest.mark.unit
def test_every_kill_joins_the_untold_incident_in_order_its_key_fixed_at_the_opening():
    book = _book()
    later = _rec("ao-b-1", T0 + timedelta(seconds=40))
    killed.take(book, {"ao-b-1": later}, T0 + timedelta(seconds=41), home="kmaster")
    [inc] = book["incidents"]
    key = inc["key"]
    assert key == f"killed:kmaster:{_z(T0 + timedelta(seconds=40))}"
    # an earlier ending found later (a node's copy arriving late) moves `from`, never the key
    earlier = _rec("ao-a-1", T0)
    third = _rec("ao-c-1", T0 + timedelta(seconds=70))
    killed.take(book, {"ao-b-1": later, "ao-a-1": earlier, "ao-c-1": third}, T0 + timedelta(seconds=71), home="kmaster")
    [inc] = book["incidents"]
    assert inc["key"] == key and inc["from"] == _z(T0) and inc["to"] == _z(T0 + timedelta(seconds=70))
    assert [ln["id"] for ln in inc["sessions"]] == ["ao-b-1", "ao-a-1", "ao-c-1"], "each joins as it is taken"
    # a node's record joins its own host's incident, under its graph address
    node = _rec("ao-n-1", T0 + timedelta(seconds=72), host="node1")
    killed.take(book, {"ao-n-1@node1": node}, T0 + timedelta(seconds=73), home="kmaster")
    assert [i["host"] for i in book["incidents"]] == ["kmaster", "node1"]
    assert book["incidents"][1]["sessions"][0]["id"] == "ao-n-1@node1"


@pytest.mark.unit
def test_a_told_or_dismissed_incident_takes_no_more_the_next_kill_opens_a_new_one():
    book = _book()
    killed.take(book, {"ao-a-1": _rec("ao-a-1", T0)}, T0, home="kmaster")
    book["incidents"][0]["told"] = _z(T0 + timedelta(minutes=2))
    killed.take(book, {"ao-b-1": _rec("ao-b-1", T0 + timedelta(minutes=3))}, T0 + timedelta(minutes=3), home="kmaster")
    assert len(book["incidents"]) == 2
    book["incidents"][1]["dismissed"] = _z(T0 + timedelta(minutes=3))
    killed.take(book, {"ao-c-1": _rec("ao-c-1", T0 + timedelta(minutes=4))}, T0 + timedelta(minutes=4), home="kmaster")
    assert len(book["incidents"]) == 3 and [len(i["sessions"]) for i in book["incidents"]] == [1, 1, 1]


@pytest.mark.unit
def test_what_a_session_held_is_copied_as_it_joins():
    rec = _rec(
        "ao-a-1",
        T0,
        unattended=True,
        team="grind",
        progress=[ProgressEntry("TD-2621"), ProgressEntry("TD-9", status="done")],
        git={"branch": "td-node-logins", "dirty": 2, "unpushed": 1, "files": ["M docs/a.md", "?? b.py", " M c", "D d"]},
        repo="/r",
    )
    detached = _rec("ao-d-1", T0 + timedelta(seconds=1), git={"branch": "(detached)", "dirty": 0, "unpushed": 0})
    plain = _rec("ao-p-1", T0 + timedelta(seconds=2))
    opened = [{"number": 5121, "branch": "td-node-logins"}, {"number": 7, "branch": "(detached)"}]
    book = _book()
    killed.take(book, {"ao-a-1": rec, "ao-d-1": detached, "ao-p-1": plain}, T0, home="kmaster", opened=lambda r: opened)
    a, d, p = book["incidents"][0]["sessions"]
    assert a["holds"] == {
        "claims": ["TD-2621"],
        "branch": "td-node-logins",
        "pr": 5121,
        "dirty": 2,
        "unpushed": 1,
        "files": ["docs/a.md", "b.py", "c"],
    }
    assert a["attended"] is False and a["team"] == "grind" and a["seen"] == _z(T0)
    assert d["holds"]["branch"] is None and d["holds"]["pr"] is None, "none on a detached HEAD"
    assert p["holds"] == dict.fromkeys(("claims", "branch", "pr", "dirty", "unpushed", "files")), "null where none"
    assert p["attended"] is True and p["team"] is None


# -- the tell, settle and drop ----------------------------------------------------------------------------------------


@pytest.mark.unit
def test_an_incident_is_told_after_two_quiet_minutes_or_fifteen_at_most_and_never_once_dismissed():
    book = _book()
    killed.take(book, {"a": _rec("a", T0)}, T0, home="kmaster")
    assert not killed.tell(book, T0 + timedelta(seconds=119))
    assert killed.tell(book, T0 + timedelta(seconds=120)) and book["incidents"][0]["told"] == _z(
        T0 + timedelta(seconds=120)
    )
    # a steady drip: a kill every minute is told fifteen minutes after its first
    drip = _book()
    for m in range(15):
        at = T0 + timedelta(minutes=m)
        killed.take(drip, {f"d{m}": _rec(f"d{m}", at)}, at, home="kmaster")
        assert not killed.tell(drip, at + timedelta(seconds=59)), m
    assert killed.tell(drip, T0 + timedelta(minutes=15)), "fifteen minutes after its first, whatever joins"
    assert len(drip["incidents"][0]["sessions"]) == 15
    late = T0 + timedelta(minutes=15, seconds=1)
    killed.take(drip, {"d15": _rec("d15", late)}, late, home="kmaster")
    assert len(drip["incidents"]) == 2, "a kill after the tell opens a new incident"
    # dismissed before it is ready: never told
    gone = _book()
    killed.take(gone, {"a": _rec("a", T0)}, T0, home="kmaster")
    killed.dismiss(gone, gone["incidents"][0]["key"], T0 + timedelta(seconds=30))
    assert not killed.tell(gone, T0 + timedelta(hours=1)) and gone["incidents"][0]["told"] is None


@pytest.mark.unit
def test_each_line_settles_as_resumed_restarted_closed_or_forgotten():
    at = T0
    book = _book()
    recs = {
        "res": _rec("res", at),
        "rst": _rec("rst", at, unattended=True),
        "sup": _rec("sup", at),
        "cls": _rec("cls", at),
        "fgt": _rec("fgt", at),
        "stay": _rec("stay", at),
    }
    killed.take(book, recs, at, home="kmaster")
    later = at + timedelta(minutes=5)
    graph = {
        "res": _rec("res", at, state="idle", ended=None, created=_z(later)),
        "rst": _rec("rst", at, state="working", ended=None, created=_z(later), unattended=True),
        "sup": _rec("sup", at, superseded_by="sup2"),
        "sup2": _rec("sup2", at, state="idle", ended=None),
        "cls": _rec("cls", at, state="closed"),
        "stay": recs["stay"],
    }
    assert killed.settle(book, graph, later)
    words = {ln["id"]: (ln.get("settled") or {}).get("word") for ln in book["incidents"][0]["sessions"]}
    assert words == {
        "res": "resumed",
        "rst": "restarted",
        "sup": "resumed",
        "cls": "closed",
        "fgt": "forgotten",
        "stay": None,
    }
    assert killed.rows_of(book, later) == {("stay", _z(at)): book["incidents"][0]["key"]}


@pytest.mark.unit
def test_the_row_stands_a_day_past_its_last_settled_line_or_a_week_past_its_last_kill():
    book = _book()
    killed.take(book, {"a": _rec("a", T0)}, T0, home="kmaster")
    inc = book["incidents"][0]
    assert killed.shown(inc, T0 + timedelta(days=6, hours=23))
    assert not killed.shown(inc, T0 + timedelta(days=7)), "a week after its last kill"
    killed.settle(book, {}, T0 + timedelta(hours=1))  # forgotten
    assert killed.shown(inc, T0 + timedelta(hours=24, minutes=59))
    assert not killed.shown(inc, T0 + timedelta(hours=25)), "a day after its last line settled"


@pytest.mark.unit
def test_dismissed_a_day_passes_and_the_next_pass_raises_no_new_row():
    """The incident stays in the file while a record still holds its ending, so no pass takes it twice; once no record
    holds it and its row is not shown, it is dropped."""
    book = _book()
    rec = _rec("a", T0)
    graph = {"a": rec}
    killed.take(book, graph, T0, home="kmaster")
    killed.dismiss(book, book["incidents"][0]["key"], T0 + timedelta(minutes=1))
    day = T0 + timedelta(days=1, minutes=2)
    assert not killed.drop(book, graph, day), "the record still holds its ending: kept"
    assert not killed.take(book, graph, day, home="kmaster") and len(book["incidents"]) == 1
    assert killed.standing(book, day) == [] and killed.rows_of(book, day) == {}
    assert killed.drop(book, {}, day) and book["incidents"] == [], "forgotten: dropped"


@pytest.mark.unit
def test_the_store_writes_whole_and_an_unreadable_file_is_set_aside(tmp_path: Path):
    p = tmp_path / "killed.json"
    book = _book()
    killed.take(book, {"a": _rec("a", T0)}, T0, home="kmaster")
    killed.write(book, p)
    assert killed.load(p) == json.loads(p.read_text()) == book
    p.write_text("{not json")
    assert killed.load(p) == killed.empty()
    assert (tmp_path / "killed.json.bad").read_text() == "{not json" and not p.exists()
    assert killed.load(tmp_path / "none.json") == killed.empty()


# -- the words --------------------------------------------------------------------------------------------------------


def _inc(lines: list[dict], **kw) -> dict:
    return {
        "key": "killed:kmaster:x",
        "host": "kmaster",
        "from": _z(T0),
        "to": _z(T0 + timedelta(minutes=7)),
        "told": None,
        "dismissed": None,
        "sessions": lines,
        **kw,
    }


def _ln(sid: str, ended: dict, attended=True, **kw) -> dict:
    holds = dict.fromkeys(("claims", "branch", "pr", "dirty", "unpushed", "files"))
    return {
        "id": sid,
        "name": sid,
        "seen": _z(T0),
        "ended": ended,
        "attended": attended,
        "team": None,
        "holds": holds,
        **kw,
    }


@pytest.mark.unit
def test_the_told_line_counts_the_sessions_the_cause_and_the_persons_own():
    oom = {"how": "signal", "at": _z(T0), "signal": 9, "oom": _z(T0)}
    gone = {"how": "gone", "at": _z(T0), "found": _z(T0)}
    inc = _inc([_ln("a", oom), _ln("b", oom, attended=False), _ln("c", oom)])
    assert killed.notify_text(inc) == "kmaster: 3 sessions killed · out of memory — 2 of yours"
    assert killed.notify_text(_inc([_ln("a", gone, attended=False)])) == "kmaster: 1 session killed · panes gone"
    mixed = _inc([_ln("a", oom), _ln("b", gone, attended=False)])
    assert killed.notify_text(mixed) == "kmaster: 2 sessions killed — 1 of yours", "no cause where they differ"


@pytest.mark.unit
def test_the_rows_words_and_what_each_line_held():
    assert killed_held(
        {
            "claims": ["TD-2621"],
            "branch": "td-x",
            "pr": 5121,
            "dirty": 1,
            "unpushed": 2,
            "files": ["docs/ledger/TD-2621.md"],
        }
    ) == ["holds TD-2621", "branch td-x", "PR #5121", "1 uncommitted: docs/ledger/TD-2621.md", "2 unpushed"]
    assert killed_held({"dirty": 0, "unpushed": 0}) == ["nothing uncommitted or unpushed"]
    assert killed_held({}) == []
    # the live reading, while the record is exited and still that run
    live = {"branch": "td-y", "dirty": 0, "unpushed": 0, "files": []}
    assert killed_held({"branch": "td-x", "dirty": 3}, live) == ["branch td-y", "nothing uncommitted or unpushed"]
    oom = {"how": "signal", "at": _z(T0), "signal": 9, "oom": _z(T0)}
    one = _inc([_ln("a", oom)], to=_z(T0))
    assert killed_title(one, T0).startswith("kmaster: 1 session killed at ") and killed_title(one, T0).endswith(
        " · out of memory"
    )
    assert "kmaster: 2 sessions killed, " in killed_title(_inc([_ln("a", oom), _ln("b", oom)]), T0)
    same = killed_title(_inc([_ln("a", oom), _ln("b", oom)], to=_z(T0 + timedelta(seconds=5))), T0)
    assert " sessions killed, " in same and "–" in same, "two in one minute still read as the range"


@pytest.mark.unit
def test_the_row_draws_resume_for_a_line_standing_and_the_settled_word_after():
    oom = {"how": "signal", "at": _z(T0), "signal": 9, "oom": _z(T0)}
    inc = _inc(
        [
            _ln("ao-a-1", oom),
            _ln("ao-w-1", {**oom, "at": _z(T0 + timedelta(seconds=30))}, attended=False, team="grind"),
            _ln(
                "ao-s-1", {"how": "gone", "at": _z(T0 + timedelta(seconds=40))}, settled={"word": "resumed", "at": "x"}
            ),
            _ln("ao-sh-1", {**oom, "at": _z(T0 + timedelta(seconds=50))}),
        ]
    )
    views = [
        {"id": "ao-a-1", "state": "exited", "ended": oom, "adapter_id": "u1", "git": {"dirty": 0, "unpushed": 0}},
        {
            "id": "ao-w-1",
            "state": "exited",
            "ended": {**oom, "at": _z(T0 + timedelta(seconds=30))},
            "adapter_id": "u2",
            "resume_confirm": "Resume ao-w-1 attended? …",
        },
        {"id": "ao-s-1", "state": "idle", "adapter_id": "u3"},
        {"id": "ao-sh-1", "state": "exited", "ended": {**oom, "at": _z(T0 + timedelta(seconds=50))}},  # a shell
    ]
    [row] = killed_rows([inc], views, T0)
    assert (
        row["row"] == "killed" and row["id"] == row["sid"] == "killed:kmaster:x" and row["subject"] == "Sessions killed"
    )
    a, w, s, sh = row["lines"]
    assert a["ending"] == "killed · out of memory" and a["resume"] and a["held"] == ["nothing uncommitted or unpushed"]
    assert w["member"] == "grind" and w["resume"] and w["resume_confirm"].startswith("Resume ao-w-1 attended?")
    assert s["settled"] == "resumed" and not s["resume"] and s["open"]
    assert not sh["resume"] and sh["open"], "a shell's line has no Resume"
    assert killed_rows([{**inc, "dismissed": "x"}], views, T0) == []


@pytest.mark.unit
def test_the_state_row_waits_while_the_killed_row_names_the_same_work():
    v = {"state": "exited", "flag": True, "ready": [("pushed", False)]}
    assert state_kind(v) == "unpushed"
    assert state_kind({**v, "killed_row": "killed:kmaster:x"}) == "", "said in one place"


@pytest.mark.unit
def test_dismiss_is_the_persons_own_a_home_edit_and_has_its_help():
    assert (
        "killed_dismiss" in PERSON_ONLY and "killed_dismiss" in modes.HOME_EDITS and "killed_dismiss" in modes.FORWARDED
    )
    got = {h.key: h for h in help_mod.HELP}["killed-dismiss"]
    assert got.name == "Dismiss" and got.where == "Inbox row: sessions killed"


# -- the home's pass, the view and the tell, on a running agent -------------------------------------------------------


async def _member(person, tmp_path, name="w"):
    return (
        await person.call(
            "create",
            name=name,
            dir=str(tmp_path),
            adapter="shell",
            argv=SHELL,
            unattended=True,
            supervised=True,
            prompt="the brief",
        )
    )["id"]


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_member_killed_and_restarted_in_one_tick_is_on_its_incident_with_what_it_held(agent, tmp_path):
    """The pass runs before §6's rules: rule 1 restarts the killed member in the tick that saw it die, and the line is
    there with what the record held then."""
    agent._killed = _book(datetime.now(UTC) - timedelta(minutes=1))
    async with LocalClient() as person:
        sid = await _member(person, tmp_path)
        await wait_state(person, sid, "idle")
        await park_ticks(agent)
        rec = agent.sessions[sid]
        rec.progress = [ProgressEntry("TD-2621")]
        agent.store.save(rec)
        os.kill(agent.tmux.pane_pid(sid), signal.SIGKILL)
        for _ in range(50):
            await agent.tick()
            if agent._killed["incidents"]:
                break
            await asyncio.sleep(0.05)
        [inc] = agent._killed["incidents"]
        [line] = inc["sessions"]
        assert line["id"] == sid and line["ended"]["how"] == "signal" and line["holds"]["claims"] == ["TD-2621"]
        assert line["attended"] is False
        now = agent.sessions[sid]
        assert now is not rec and now.restarts, "rule 1 restarted it in the same tick"
        assert agent._killed_marked is False and json.loads(Path(killed.path()).read_text())["incidents"], "written"
        await person.call("kill", id=sid)


@pytest.mark.integration
async def test_the_view_carries_killed_row_for_this_hosts_record_and_a_nodes(agent, tmp_path):
    await park_ticks(agent)
    at = datetime.now(UTC) - timedelta(seconds=5)
    agent._killed = _book(at - timedelta(minutes=1))
    ended = {"how": "signal", "at": _z(at), "signal": 9}
    born = _z(at - timedelta(hours=1))  # a run that began before it ended: a later `created` is a new run
    here = Session(id="ao-h-1", name="h", kind="agent", adapter="shell", dir=str(tmp_path), state="exited", ended=ended)
    here.host, here.created = agent.host, born
    node = Session(id="ao-n-1", name="n", kind="agent", adapter="shell", dir="/x", state="exited", ended=dict(ended))
    node.host, node.created = "node1", born
    agent.sessions[here.id] = here
    agent.remote["node1"] = {node.id: node}
    try:
        agent._killed_pass(at + timedelta(seconds=1))
        keys = {i["host"]: i["key"] for i in agent._killed["incidents"]}
        assert agent._view(here)["killed_row"] == keys[agent.host]
        assert agent._view(node)["killed_row"] == keys["node1"], "a node's record, under its address"
        await agent.rpc_killed_dismiss(keys["node1"])
        assert "killed_row" not in agent._view(node), "at Dismiss the state row returns"
        assert "killed_row" in agent._view(here)
        agent.mode = "node"
        assert "killed_row" not in agent._view(here), "never on a node"
    finally:
        agent.mode = "home"
        agent.sessions.pop(here.id, None)
        agent.remote.pop("node1", None)


@pytest.fixture
def sent(agent, monkeypatch):
    got: list[tuple[str, str]] = []

    async def record(secrets: str, text: str) -> str | None:
        got.append((secrets, text))
        return None

    monkeypatch.setattr(agent, "_notify_run", record)
    settings_mod.save({"notify": {"telegram": {"on": True, "secrets": "samscrape/prd", "link": "http://kmaster:8765"}}})
    return got


async def _tell(agent, now: datetime) -> None:
    agent._notify_pass(now)
    for _ in range(20):  # the send is a detached task
        if not agent._bg:
            break
        await asyncio.sleep(0.01)


@pytest.mark.integration
async def test_an_incident_is_told_once_and_its_host_read_carries_it(agent, sent):
    await park_ticks(agent)
    now = datetime.now(UTC)
    agent._killed = _book(now - timedelta(hours=1))
    oom = {"how": "signal", "at": _z(now - timedelta(minutes=3)), "signal": 9, "oom": _z(now)}
    inc = _inc([_ln("ao-a-1", oom), _ln("ao-b-1", oom, attended=False)], key="killed:kmaster:k")
    inc["from"] = inc["to"] = oom["at"]
    agent._killed["incidents"] = [inc]
    await _tell(agent, now)
    assert sent == [], "not told before it is ready"
    killed.tell(agent._killed, now)
    await _tell(agent, now + timedelta(seconds=61))
    await _tell(agent, now + timedelta(seconds=130))
    assert sent == [
        (
            "samscrape/prd",
            "shiftlead · kmaster: 2 sessions killed · out of memory — 1 of yours\n"
            "http://kmaster:8765/queue?row=killed%3Akmaster%3Ak",
        )
    ]
    got = await agent.rpc_host()
    assert [i["key"] for i in got["killed"]] == ["killed:kmaster:k"]
    whole_at_push: list[bool] = []
    real_push = agent._push_changes

    async def push() -> None:  # a Dismiss changes no record, so its push must build every one (TD-2588)
        whole_at_push.append(agent._whole_due)
        await real_push()

    agent._push_changes = push
    await agent.rpc_killed_dismiss("killed:kmaster:k")
    agent._push_changes = real_push
    assert whole_at_push == [True], "the records' killed_row is pushed away"
    assert (await agent.rpc_host())["killed"] == []
    with pytest.raises(Exception, match="no sessions killed row"):
        await agent.rpc_killed_dismiss("killed:kmaster:none")
