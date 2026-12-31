# ruff: noqa: F811 — `repo` fixtures are made by the cases, never named by an argument here
"""Every press that is an operation, under the slow home (design §4.5 *Responsiveness*, *How it is known*; TD-3199).

For each kind the host agent runs as an operation (`agent_ops.PRESS_RPCS`): with its write held at the slow home's
gate (`tests/slow_home.py`), a page's call (one naming a wait) answers *running* before the gate opens — a call that
awaits its work fails here, never hangs — and another page's reads (`queue`, `inbox`, `list`, `repos`, `ops`) answer
meanwhile; then the gate opens and the operation ends *done* by its `op` event. A kind registered as an operation with
no case here fails `test_every_operation_kind_has_a_case`."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
import test_board
import test_ledger_lift_press
import test_prefs_groom
from slow_home import SlowHome
from test_ask_lift import _worker
from test_ledger_lift_reply import _stopped

from sessionorc import agent_ops, board, intake, personal, prefs_groom
from sessionorc import settings as settings_mod
from sessionorc.client import AgentError, LocalClient
from sessionorc.tmux import ARG_LIMIT
from shiftlead import homes, stage_job, stage_tick
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.integration

ANSWERED_WITHIN = 5.0  # a call answered *running* answers after the page's 150 ms; this bound is only the failure's
READS = ("queue", "inbox", "list", "repos")  # what another page reads while the press runs


# each case makes its home and answers the press's parameters, the call's own (`op`, `wait`) left to the test
Case = Callable[[Any, Path, Any, Any, LocalClient], Awaitable[dict[str, Any]]]


async def _board_home(agent, tmp_path: Path, monkeypatch, forge) -> tuple[Path, str]:
    repo = test_board.make_repo(tmp_path, forge)
    test_board._gated(repo)
    await test_board._registered(agent, repo, tmp_path, monkeypatch)
    key = next(
        it["key"]
        for b in agent._repos[str(repo)]["boards"]["boards"]
        for it in b["items"]
        if it.get("kind") == "decide"
    )
    return repo, key


async def _board_edit(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    repo, key = await _board_home(agent, tmp_path, monkeypatch, forge)
    return {"board": str(repo / board.BOARD), "text": test_board.GATED, "action": "decide", "answer": "Go",
            "answers": ["Go", "Not yet"], "key": key}  # fmt: skip


async def _board_reply(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    repo, key = await _board_home(agent, tmp_path, monkeypatch, forge)
    return {"board": str(repo / board.BOARD), "text": test_board.GATED, "reply": "rebase it first", "key": key}


async def _ledger_decide(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    repo, _ = await _board_home(agent, tmp_path, monkeypatch, forge)
    return {"repo": str(repo), "id": "TD-190", "words": "blue"}


async def _ledger_lift_reply(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    repo = test_ledger_lift_press.make_repo(tmp_path, forge)
    root = await test_ledger_lift_press._home(agent, repo, monkeypatch, [test_ledger_lift_press._entry(190)])
    w = await _worker(me, repo)
    async with LocalClient(caller=w) as c:
        q = await _stopped(me, c, w)
    return {"repo": root, "id": "TD-190", "msg": q}


async def _orphaned(agent, tmp_path, monkeypatch, forge, me, kind: str, **kw) -> str:
    repo = test_board.make_repo(tmp_path, forge)
    test_board._registry(tmp_path, repo)
    return await test_board._orphan(me, repo, tmp_path, "Which fetcher first?", "TD-149", kind=kind, **kw)


async def _msg(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    # an orphaned question's answer: the one `msg` that is an operation (TD-3242), written on its repo's board
    q = await _orphaned(agent, tmp_path, monkeypatch, forge, me, "ask", answers=["this", "that"])
    return {"text": "this", "kind": "reply", "reply_to": q, "answer": 0}


async def _inbox_go_with_it(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    # an orphaned steer's Go with it: its default written on its repo's board (TD-3242)
    return {"msg": await _orphaned(agent, tmp_path, monkeypatch, forge, me, "steer", default="the DIU one")}


def _shell(tmp_path: Path, name: str) -> dict[str, Any]:
    where = tmp_path / name
    where.mkdir()
    return {"name": name, "dir": str(where), "adapter": "shell", "argv": ["bash", "--norc"]}


async def _create(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return _shell(tmp_path, "w")


async def _close(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"id": (await me.call("create", **_shell(tmp_path, "w")))["id"]}


async def _notice(agent, tmp_path, monkeypatch, forge, me) -> str:
    """A repo whose one job waits on the person, its notice in the home's memory as a stage pass leaves it."""
    repo = test_board.make_repo(tmp_path, forge)
    record = stage_job.new_job("unheld-pull-requests", 7, "t", "2026-11-24")
    StageStore(str(repo)).put_job(stage_job.to_person(record, "why"), "to the person")
    agent._keep_notices(str(repo), [{"key": "pr-7"}])
    return str(repo)


async def _notice_offer(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"root": await _notice(agent, tmp_path, monkeypatch, forge, me), "key": "pr-7"}


async def _notice_dismiss(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"root": await _notice(agent, tmp_path, monkeypatch, forge, me), "key": "pr-7", "reason": "why"}


async def _intake_add(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"words": "buy a lamp"}


async def _intake_act(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    nid = (await me.call("intake_add", words="buy a lamp"))["id"]
    return {"part": f"{nid}.0", "act": "drop"}


async def _intake_approve(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    repo = test_board.make_repo(tmp_path, forge)
    test_board._registry(tmp_path, repo)
    # a part ready for a repo with a techlead, the hand-off itself answered for it: the write held is the note's
    monkeypatch.setattr(agent, "_can_hand", lambda place: True)

    async def sent(**kw):
        return {"id": "m-1"}

    monkeypatch.setattr(agent, "rpc_entry_add", sent)
    nid = "n-0000000a"
    part = intake.new_part(nid, 1, "buy a lamp", state="ready", place=repo.name)
    intake.write_note({"id": nid, "words": "buy a lamp", "at": "", "place": "", "priority": "medium", "team": "",
                       "draft": "", "state": "sorted", "why": "", "parts": [part]})  # fmt: skip
    return {"parts": [f"{nid}.1"]}


async def _personal_set(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"make": "local", "folder": str(tmp_path / "errands")}


def _layer_file(tmp_path: Path) -> Path:
    _up, _clone, target = test_prefs_groom._layer(tmp_path)
    return target


async def _prefs_accept(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    target = _layer_file(tmp_path)
    prefs_groom.propose("- Mine.\n", "1 added", "person", base=prefs_groom.ABSENT)
    return {"target": str(target)}


async def _prefs_interview(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"prompt": "interview", "adapter": "claude-code"}


async def _team(agent, tmp_path, monkeypatch, forge) -> str:
    """A switched team, stopped, on a registered checkout with a bare origin: its homes' files are written and read
    through `shiftlead.homes.call`, the code host's half of a Start and a Delete."""
    repo = test_board.make_repo(tmp_path, forge)
    await test_board._registered(agent, repo, tmp_path, monkeypatch)
    team = {"repo": repo.name, "flow": "build", "logins": ["claude:a"]}
    settings_mod.save({**settings_mod.load(), "cut_over": "2026-12-01", "teams": {"db": team}})
    return "db"


async def _team_mark(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    return {"team": await _team(agent, tmp_path, monkeypatch, forge), "started": True}


async def _team_delete(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    team = await _team(agent, tmp_path, monkeypatch, forge)
    return {"team": team, "version": (await me.call("team_show", team=team))["version"]}


async def _repo_homes_act(agent, tmp_path, monkeypatch, forge, me) -> dict[str, Any]:
    """A take-over of a home that lists a team and holds nothing: one write on the state branch."""
    await _team(agent, tmp_path, monkeypatch, forge)
    repo = next(iter(settings_mod.load()["teams"].values()))["repo"]
    store = StageStore(agent._homes_root(repo))
    store.ensure_branch()
    other = {"format": 1, "name": "other", "teams": {"night": {"stopped": "2026-12-01T00:00:00Z"}}}
    store.write({"homes/aaaaaaaa.json": json.dumps(other)}, "another home")
    return {"repo": repo, "take_over": "other"}


# an intake's press waits in its write of the note
INTAKE = ("intake_add", "intake_act", "intake_approve")


# what each session press waits in, held beside the board's writes: a start's tmux pane, a close's kill
HOLDS = {"create": "_start", "close": "tmux.kill_session", "prefs_interview": "_start"}
# a notice's press waits in its write of the record, which `sessionorc` reaches through the entry point
NOTICES = ("notice_offer", "notice_dismiss")


def _held(agent, kind: str) -> tuple[tuple[Any, str], ...]:
    if kind in INTAKE:
        return ((intake, "write_note"),)
    if kind == "personal_set":  # the repo made: its git init, commit and push, in a worker thread
        return ((personal, "make"),)
    if kind == "prefs_accept":  # the layer clone's fetch and commit
        return ((prefs_groom, "commit_to_layer"),)
    if kind in NOTICES:
        return ((stage_tick, "notice_press"),)
    if kind in (
        "team_mark",
        "team_delete",
        "repo_homes_act",
    ):  # the state branch's reads and writes, in a worker thread
        return ((homes, "call"),)
    if kind not in HOLDS:
        return ()
    obj, _, name = HOLDS[kind].rpartition(".")
    return ((getattr(agent, obj) if obj else agent, name),)


CASES: dict[str, Case] = {
    "create": _create,
    "close": _close,
    "board_edit": _board_edit,
    "board_reply": _board_reply,
    "ledger_decide": _ledger_decide,
    "ledger_lift_reply": _ledger_lift_reply,
    "msg": _msg,
    "inbox_go_with_it": _inbox_go_with_it,
    "notice_offer": _notice_offer,
    "notice_dismiss": _notice_dismiss,
    "intake_add": _intake_add,
    "intake_act": _intake_act,
    "intake_approve": _intake_approve,
    "personal_set": _personal_set,
    "prefs_accept": _prefs_accept,
    "prefs_interview": _prefs_interview,
    "team_mark": _team_mark,
    "team_delete": _team_delete,
    "repo_homes_act": _repo_homes_act,
}


@pytest.mark.unit
def test_every_operation_kind_has_a_case():
    """A kind the home runs as an operation (`PRESS_RPCS`) and no case here holds is a press nothing keeps quick."""
    # a **Not clear** is a press so that it is carried out once (§4.4 *A press sent twice*, TD-3496); it opens no
    # operation, as a mail question's answer opens none, so it has no write to hold (`test_presses.py` holds it)
    assert set(CASES) == set(agent_ops.PRESS_RPCS) - {"inbox_not_clear"}, (
        "each kind in agent_ops.PRESS_RPCS needs a case in CASES, held at the slow home (design §4.5 *How it is known*)"
    )


@pytest.mark.parametrize("kind", sorted(CASES))
async def test_a_press_answers_before_its_write_and_the_home_reads_meanwhile(agent, tmp_path, monkeypatch, forge, kind):
    heard: list[dict[str, Any]] = []
    real = agent._broadcast

    async def tap(ev: dict[str, Any]) -> None:
        if ev.get("event") == "op":
            heard.append(ev["op"])
        await real(ev)

    async with LocalClient() as me:
        params = await CASES[kind](agent, tmp_path, monkeypatch, forge, me)
        agent._broadcast = tap
        home = SlowHome(monkeypatch, also=_held(agent, kind))
        oid = f"op-slow-{kind}"
        call = asyncio.ensure_future(me.call(kind, **params, op=oid, wait=0.15))
        try:
            try:
                got = await asyncio.wait_for(asyncio.shield(call), ANSWERED_WITHIN)
            except TimeoutError:
                pytest.fail(f"{kind}: the call awaited its work — a page's press must answer *running* (§4.4)")
            assert got == {"op": oid, "state": "running", "started": agent.started_at}, got
            await home.reached()
            assert not home.release.is_set()
            # another page reads while the write is held, each read answering, none waiting on the press
            async with LocalClient() as other:
                for read in READS:
                    await asyncio.wait_for(other.call(read), ANSWERED_WITHIN)
                (op,) = (await other.call("ops", ids=[oid]))["ops"]
            assert op["state"] == "running" and op["kind"] == kind and op["actor"] == "person"
        finally:
            home.open()
        for _ in range(3000):
            if any(o["id"] == oid and o["state"] != "running" for o in heard):
                break
            await asyncio.sleep(0.01)
        end = [o for o in heard if o["id"] == oid][-1]
        assert end["state"] == "done", end


async def test_a_wind_down_and_a_start_of_a_started_team_open_no_operation(agent, tmp_path, monkeypatch, forge):
    """Only the Start that lists the team on the branch waits on the code host (§4.4 *A press is an operation*)."""
    async with LocalClient() as me:
        team = await _team(agent, tmp_path, monkeypatch, forge)
        for oid, started in (("op-start", True), ("op-again", True), ("op-stop", False)):
            got = await me.call("team_mark", team=team, started=started, op=oid, wait=5)
            assert got["team"] == team, got
        assert [o["id"] for o in (await me.call("ops"))["ops"]] == ["op-start"]


@pytest.mark.parametrize("kind", ["create", "close"])
async def test_a_session_press_that_names_no_wait_keeps_no_operation(agent, tmp_path, monkeypatch, forge, kind):
    """`ao`, a session and the home's own starts and closes are answered at the end, and leave no record (§4.4)."""
    async with LocalClient() as me:
        params = await CASES[kind](agent, tmp_path, monkeypatch, forge, me)
        got = await me.call(kind, **params)
        assert got["id"] and (await me.call("ops"))["ops"] == []


@pytest.mark.parametrize(
    "bad",
    [
        {"prompt": "x" * ARG_LIMIT},
        {"adapter": "no-such-tool"},
        {"start_context": "a shell carries none"},
        {"held": True},
        {"start_of": "ao-nothing"},
        {"draft": "no-such-draft"},
        {"seat": {}},
    ],
    ids=lambda bad: next(iter(bad)),
)
async def test_a_start_its_arguments_refuse_is_no_operation(agent, tmp_path, bad):
    """A refusal from the call's own arguments is answered at once and leaves no failed line behind (§4.4)."""
    async with LocalClient() as me:
        with pytest.raises(AgentError):
            await me.call("create", **{**_shell(tmp_path, "w"), **bad}, op="op-refused", wait=0.15)
        assert (await me.call("ops", ids=["op-refused"]))["ops"] == []


async def test_a_start_that_fails_after_running_ends_failed_in_the_homes_words(agent, tmp_path, monkeypatch, forge):
    params = _shell(tmp_path, "w")
    home = SlowHome(monkeypatch, fail=RuntimeError("tmux would not start"), also=_held(agent, "create"))
    async with LocalClient() as me:
        got = await me.call("create", **params, op="op-fails", wait=0.15)
        assert got["state"] == "running"
        home.open()
        for _ in range(3000):
            (op,) = (await me.call("ops", ids=["op-fails"]))["ops"]
            if op["state"] != "running":
                break
            await asyncio.sleep(0.01)
    assert op["state"] == "failed" and "tmux would not start" in op["error"] and op["sent"] is True
    assert op["target"].startswith("session:ao-") and op["target"].endswith("w")
