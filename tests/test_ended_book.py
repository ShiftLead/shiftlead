"""An ended run's transcript can still be read (design §4.6 *Told what finished sessions left running*, §4.7
*Transcript*, §4.5 screen 9; TD-2599, built by TD-2680): `ended.json` keeps an unattended run's way to its
transcript for ninety days after its record is forgotten or replaced, and the `transcript` RPC, `ao transcript` and
the Transcript page read it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from conftest import park_ticks

from sessionorc import adapters, endedbook, paths
from sessionorc.adapters import Transcript, TranscriptEntry
from sessionorc.agent import HostAgent
from sessionorc.agent_common import RpcError
from sessionorc.agent_remote import RemoteMixin
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import Session
from sessionorc.scratch import LEFT_ENDED_KEEP, LEFT_ENDED_RUNS
from shiftlead.cli import build_parser, ended_head


def _z(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rec(sid: str, conversation: str | None = "c1", unattended: bool = True, **kw) -> Session:
    s = Session(id=sid, name=sid, dir="/w/x", adapter="tstub", kind="agent", unattended=unattended, profile="p")
    s.adapter_id, s.login, s.state = conversation, "tstub:p", "closed"
    s.created = kw.pop("created", _z(time.time() - 3600))
    for k, v in kw.items():
        setattr(s, k, v)
    return s


class TranscriptStub:
    """An adapter whose file holds whatever it is asked for, but the conversation `gone`."""

    name = "tstub"

    def read_transcript(self, session_id, cwd, profile, *, before=None, turns=20, raw=False):
        if session_id == "gone":
            return None
        e = TranscriptEntry(kind="prompt", text=f"{session_id} {cwd} {profile} {before}")
        return Transcript(path=f"/t/{session_id}.jsonl", size=10, turns=1, entries=[e])


# -- the book --------------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_run_is_kept_with_its_fields_and_a_field_the_record_lacks_is_left_out():
    run = endedbook.run_of(_rec("ao-a"), "2026-12-01T00:00:00Z")
    assert run is not None and set(run) == {"from", "to", "adapter", "conversation", "dir", "profile", "login"}
    assert (run["adapter"], run["conversation"], run["dir"], run["profile"], run["login"]) == (
        "tstub",
        "c1",
        "/w/x",
        "p",
        "tstub:p",
    )
    bare = endedbook.run_of(_rec("ao-b", profile="", login=None), "2026-12-01T00:00:00Z")
    assert bare is not None and "profile" not in bare and "login" not in bare


@pytest.mark.unit
def test_a_cancels_a_hookless_and_an_attended_run_are_not_kept():
    now = "2026-12-01T00:00:00Z"
    assert endedbook.run_of(_rec("ao-cancel", conversation=None), now) is None  # no tool session id
    assert endedbook.run_of(_rec("ao-shell", adapter=""), now) is None
    assert endedbook.run_of(_rec("ao-person", unattended=False), now) is None


@pytest.mark.unit
def test_to_is_the_exit_first_then_the_close_then_the_forget():
    """F84, F93: a record closed after it exited ended at its exit; one closed without an exit at its close; one
    forgotten while exited at its exit; one with neither at the forget."""
    now = "2026-12-03T00:00:00Z"
    exit_at, close_at = "2026-12-01T10:00:00Z", "2026-12-01T12:00:00Z"
    assert endedbook.run_to(_rec("a", ended={"how": "x", "at": exit_at}, closed_at=close_at), now) == exit_at
    assert endedbook.run_to(_rec("b", closed_at=close_at), now) == close_at
    assert endedbook.run_to(_rec("c", ended={"at": exit_at}), now) == exit_at
    assert endedbook.run_to(_rec("d"), now) == now
    reopened = _rec("e", ended={"at": "2026-12-02T00:00:00Z"}, closed_at=close_at)  # an exit after the close
    assert endedbook.run_to(reopened, now) == close_at


@pytest.mark.unit
def test_a_resume_carrying_the_conversation_extends_the_run_and_an_id_keeps_twenty():
    book = endedbook.keep({}, "ao-a", {"from": "f1", "to": "t1", "adapter": "a", "conversation": "c1"})
    book = endedbook.keep(book, "ao-a", {"from": "f2", "to": "t2", "adapter": "a", "conversation": "c1"})
    assert book["ao-a"] == [{"from": "f1", "to": "t2", "adapter": "a", "conversation": "c1"}], "extended, not added"
    book = endedbook.keep(book, "ao-a", {"from": "f3", "to": "t3", "adapter": "a", "conversation": "c2"})
    assert [r["from"] for r in book["ao-a"]] == ["f1", "f3"]
    for i in range(30):
        book = endedbook.keep(book, "ao-a", {"from": f"g{i}", "to": "t", "adapter": "a", "conversation": f"x{i}"})
    assert len(book["ao-a"]) == LEFT_ENDED_RUNS and book["ao-a"][-1]["from"] == "g29"


@pytest.mark.unit
def test_a_run_is_trimmed_ninety_days_after_its_to():
    now = time.time()
    old, fresh = _z(now - LEFT_ENDED_KEEP - 60), _z(now - LEFT_ENDED_KEEP + 3600)
    book = {
        "ao-a": [{"from": old, "to": old, "conversation": "c1"}, {"from": old, "to": fresh, "conversation": "c2"}],
        "ao-b": [{"from": old, "to": old, "conversation": "c3"}],
    }
    assert endedbook.trim(book, now) == {"ao-a": [book["ao-a"][1]]}


@pytest.mark.unit
def test_a_run_is_found_by_count_or_by_from_and_listed_newest_first():
    book = {"ao-a": [{"from": f"f{i}", "to": f"t{i}", "conversation": f"c{i}"} for i in range(3)]}
    assert endedbook.find(book, "ao-a")["from"] == "f2"
    assert endedbook.find(book, "ao-a", ended=3)["from"] == "f0"
    assert endedbook.find(book, "ao-a", ended=4) is None
    assert endedbook.find(book, "ao-a", run="f1")["conversation"] == "c1"
    assert endedbook.find(book, "ao-a", run="nope") is None and endedbook.find(book, "ao-z") is None
    assert [r["from"] for r in endedbook.listed(book, "ao-a")] == ["f2", "f1", "f0"]


@pytest.mark.unit
def test_a_missing_file_reads_as_empty_and_an_unreadable_one_is_renamed_bad(tmp_path):
    """F89, F90: loaded once; a file that does not parse is set aside as `ended.json.bad`, never overwritten."""
    p = tmp_path / "ended.json"
    assert endedbook.load(p) == {}
    endedbook.write({"ao-a": [{"from": "f", "to": "t", "conversation": "c"}]}, p)
    assert endedbook.load(p) == {"ao-a": [{"from": "f", "to": "t", "conversation": "c"}]}
    p.write_text("{not json")
    assert endedbook.load(p) == {}
    assert not p.exists() and (tmp_path / "ended.json.bad").read_text() == "{not json"
    p.write_text(json.dumps([1, 2]))
    assert endedbook.load(p) == {}


# -- the host agent --------------------------------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_forget_and_a_replace_keep_the_run_and_the_tick_writes_it_at_its_end(agent, monkeypatch):
    await park_ticks(agent)
    agent.sessions["ao-u"] = forgotten = _rec("ao-u")
    agent.sessions["ao-cancel"] = _rec("ao-cancel", conversation=None)
    agent.sessions["ao-i"] = _rec("ao-i", unattended=False)
    for sid in ("ao-u", "ao-cancel", "ao-i"):
        agent._forget(sid)
    assert list(agent._ended) == ["ao-u"] and agent._ended["ao-u"][0]["from"] == forgotten.created
    assert agent._ended_marked and not endedbook.path().exists(), "kept in memory, written by the tick"
    monkeypatch.setattr(agent.tmux, "kill_session", lambda *_a: None)
    agent.sessions["ao-r"] = held = _rec("ao-r", conversation="c9")
    await agent._take_name(held)
    agent.sessions.pop("ao-r", None)
    assert agent._ended["ao-r"][0]["conversation"] == "c9", "a new run replaces it in place"

    async def boom() -> None:
        raise RuntimeError("a pass that raises")

    monkeypatch.setattr(agent, "_tick_pass", boom)
    with pytest.raises(RuntimeError):
        await agent.tick()
    assert set(endedbook.load()) == {"ao-u", "ao-r"} and not agent._ended_marked, "written in the tick's finally"


@pytest.mark.integration
async def test_the_book_is_loaded_at_start_and_written_on_the_agents_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from conftest import kill_private_server, private_socket_name, wait_for

    from sessionorc.tmux import Tmux

    endedbook.write({"ao-old": [{"from": _z(time.time() - 60), "to": _z(time.time()), "conversation": "c"}]})
    sock_name = private_socket_name()
    monkeypatch.setenv("SHIFTLEAD_TMUX_SOCKET", sock_name)
    tmux = Tmux(socket_name=sock_name)
    a = HostAgent(tmux=tmux)
    assert list(a._ended) == ["ao-old"], "loaded as the agent starts"
    task = asyncio.create_task(a.serve(paths.socket_path()))
    try:
        assert await wait_for(lambda: a._ticker is not None, timeout=5.0, step=0.05)
        await park_ticks(a)
        a.sessions["ao-s"] = _rec("ao-s")
        a._forget("ao-s")
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        kill_private_server(tmux)
    assert set(endedbook.load()) == {"ao-old", "ao-s"}


@pytest.mark.integration
async def test_an_ended_run_is_read_by_count_by_from_and_by_an_id_alone(agent, monkeypatch):
    await park_ticks(agent)
    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, "tstub", TranscriptStub())
    for i, conv in enumerate(("c1", "c2")):
        agent.sessions["ao-seat"] = _rec("ao-seat", conversation=conv, created=_z(time.time() - 7200 + i))
        agent._forget("ao-seat")
    first = agent._ended["ao-seat"][0]["from"]
    async with LocalClient() as person:
        got = await person.call("transcript", id="ao-seat")  # no record holds it: the newest run
        assert got["entries"][0]["text"] == "c2 /w/x p None"
        assert got["ended_run"]["conversation"] == "c2" and set(got["ended_run"]) == {
            "from",
            "to",
            "adapter",
            "conversation",
            "dir",
            "profile",
        }
        assert [r["conversation"] for r in got["runs"]] == ["c2", "c1"]
        assert (await person.call("transcript", id="ao-seat", ended=2))["ended_run"]["conversation"] == "c1"
        # a read by `run` finds that run as later runs end
        agent.sessions["ao-seat"] = _rec("ao-seat", conversation="c3", created=_z(time.time() - 60))
        agent._forget("ao-seat")
        assert (await person.call("transcript", id="ao-seat", run=first))["ended_run"]["conversation"] == "c1"
        assert (await person.call("transcript", id="ao-seat", ended=2))["ended_run"]["conversation"] == "c2"
        # `--ended 2` while a record holds the id again
        agent.sessions["ao-seat"] = _rec("ao-seat", conversation="live")
        assert (await person.call("transcript", id="ao-seat"))["entries"][0]["text"].startswith("live ")
        assert "ended_run" not in await person.call("transcript", id="ao-seat")
        assert (await person.call("transcript", id="ao-seat", ended=2))["ended_run"]["conversation"] == "c2"
        agent.sessions.pop("ao-seat")
        with pytest.raises(AgentError, match="no ended run 9 of ao-seat"):
            await person.call("transcript", id="ao-seat", ended=9)
        with pytest.raises(AgentError, match="no ended run nope of ao-seat"):
            await person.call("transcript", id="ao-seat", run="nope")
        for bad in ({"ended": 1, "run": first}, {"ended": 1, "adapter_id": "x"}, {"run": first, "adapter_id": "x"}):
            with pytest.raises(AgentError, match="transcript needs one of id, ended, run or adapter_id"):
                await person.call("transcript", id="ao-seat", **bad)
        # an unknown id, and an attended record forgotten: *no session*, as before
        with pytest.raises(AgentError, match="no session ao-nobody"):
            await person.call("transcript", id="ao-nobody")
        agent.sessions["ao-mine"] = _rec("ao-mine", unattended=False)
        agent._forget("ao-mine")
        with pytest.raises(AgentError, match="no session ao-mine"):
            await person.call("transcript", id="ao-mine")
        # a file the tool cleaned up: refused as today
        agent.sessions["ao-gone"] = _rec("ao-gone", conversation="gone")
        agent._forget("ao-gone")
        with pytest.raises(AgentError, match="the tool's file is not on"):
            await person.call("transcript", id="ao-gone")


# -- the home's routing ----------------------------------------------------------------------------------------------


class _Mux:
    def __init__(self) -> None:
        self.asked: dict = {}

    async def request(self, name, timeout=None, **kw):
        self.asked = {"name": name, **kw}
        return {"ended_run": {"from": "f"}}


def _home(build: str) -> SimpleNamespace:
    mux = _Mux()
    home = SimpleNamespace(
        remote={"node": {}}, links={"node": {"up": True, "build": build}}, host="home", _node_mux=lambda host: mux
    )
    home._from_host = lambda a, host: a
    home._registered_node = lambda host: RemoteMixin._registered_node(home, host)
    home.mux = mux
    return home


@pytest.mark.unit
async def test_a_forgotten_id_at_a_node_is_routed_by_its_suffix_for_transcript_alone(monkeypatch):
    monkeypatch.setattr("sessionorc.containers.home_build", lambda: "b1")
    monkeypatch.setattr("sessionorc.hosts.nodes", lambda: {})
    home = _home("b1")
    await RemoteMixin._route_read(home, "transcript", {"id": "gone@node"}, "node")
    assert home.mux.asked["params"] == {"id": "gone"}
    await RemoteMixin._route_read(home, "transcript", {"id": "gone@node", "ended": 2}, "node")
    assert home.mux.asked["params"] == {"id": "gone", "ended": 2}
    with pytest.raises(RpcError, match="no session gone@node"):
        await RemoteMixin._route_read(home, "tail", {"id": "gone@node"}, "node")
    with pytest.raises(RpcError, match="no session gone@elsewhere"):  # a node not registered: as today
        await RemoteMixin._route_read(home, "transcript", {"id": "gone@elsewhere"}, "elsewhere")


@pytest.mark.unit
async def test_an_older_build_node_is_refused_an_ended_or_run_read(monkeypatch):
    monkeypatch.setattr("sessionorc.containers.home_build", lambda: "b2")
    home = _home("b1")
    for kw in ({"ended": 1}, {"run": "f"}):
        with pytest.raises(RpcError, match="node runs an older build"):
            await RemoteMixin._route_read(home, "transcript", {"id": "gone@node", **kw}, "node")
    await RemoteMixin._route_read(home, "transcript", {"id": "gone@node"}, "node")  # the fallback is the node's own


# -- `ao transcript` -------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_ao_transcript_takes_ended_and_prints_the_runs_head_line():
    assert build_parser().parse_args(["transcript", "ao-a", "--ended", "2"]).ended == 2
    with pytest.raises(SystemExit):
        build_parser().parse_args(["transcript", "ao-a", "--ended"])  # N required
    run = {"from": "2026-12-01T10:00:00Z", "to": "2026-12-01T12:00:00Z", "conversation": "c1", "dir": "/w/x",
           "profile": "p"}  # fmt: skip
    assert ended_head({"ended_run": run}, "ao-a") == (
        "ended run of 2026-12-01T10:00:00Z to 2026-12-01T12:00:00Z · conversation c1 · /w/x · p · "
        "/transcript/ao-a?run=2026-12-01T10%3A00%3A00Z"
    )
    assert ended_head({}, "ao-a") is None


@pytest.mark.unit
@pytest.mark.parametrize(
    ("argv", "sent"),
    [([], {}), (["--raw"], {}), (["--ended", "2"], {"ended": 2}), (["--ended", "2", "--raw"], {"ended": 2})],
)
def test_ao_transcript_sends_ended_and_prints_the_head_line_first(monkeypatch, capsys, argv, sent):
    """TD-3059: `cmd_transcript` itself, with the RPC faked: `ended=` is sent only with `--ended`, and the head line
    `ended_head` makes is the first line printed, plain and `--raw`; a live read prints none."""
    import shiftlead.cli as cli

    run = {"from": "2026-12-01T10:00:00Z", "to": "2026-12-01T12:00:00Z", "conversation": "c1"}
    asked: list[dict] = []

    def fake(rpc, **kw):
        asked.append({"rpc": rpc, **kw})
        return {"ended_run": run, "raw": "RAW", "path": "/t/c1.jsonl", "size": 10, "entries": []}

    monkeypatch.setattr(cli, "call_sync", fake)
    args = build_parser().parse_args(["transcript", "ao-a", *argv])
    assert cli.cmd_transcript(args) == 0
    assert asked[0]["rpc"] == "transcript" and asked[0]["id"] == "ao-a"
    assert {k: asked[0][k] for k in ("ended",) if k in asked[0]} == sent
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == ended_head({"ended_run": run}, "ao-a")
    assert lines[1] == ("RAW" if "--raw" in argv else "/t/c1.jsonl · 10 bytes · ? → ?")
    monkeypatch.setattr(cli, "call_sync", lambda rpc, **kw: {"raw": "RAW", "path": "/t/x", "size": 1, "entries": []})
    assert cli.cmd_transcript(args) == 0
    assert not capsys.readouterr().out.startswith("ended run"), "a live read has no head line"


# -- the tick's trim -------------------------------------------------------------------------------------------------


@pytest.mark.integration
async def test_the_ticks_trim_drops_a_run_past_ninety_days_and_marks_the_book(agent):
    """TD-3059: `_trim_ended_runs` (the walk's result, on the loop) trims the book by `endedbook.trim` and marks it
    for the tick's write; a book with nothing to trim is left unmarked."""
    await park_ticks(agent)
    now = time.time()
    old, fresh = _z(now - LEFT_ENDED_KEEP - 60), _z(now - 3600)
    agent._ended = {
        "ao-old": [{"from": old, "to": old, "conversation": "c1"}],
        "ao-new": [{"from": fresh, "to": fresh, "conversation": "c2"}],
    }
    agent._ended_marked = False
    agent._trim_ended_runs()
    assert agent._ended == {"ao-new": [{"from": fresh, "to": fresh, "conversation": "c2"}]}
    assert agent._ended_marked, "marked for the tick to write"
    agent._ended_marked = False
    agent._trim_ended_runs()
    assert not agent._ended_marked, "nothing trimmed, nothing marked"
