"""A press is an operation (design §4.4 *A press is an operation*, §4.5 *Responsiveness* rule 2; TD-3193).

On the slow home (`tests/slow_home.py`, TD-3199), the board's write held at a gate the test opens — never a sleep —
a page's press (a call naming a wait) is answered *running* and its work goes on; `ao`'s (no wait) is answered at the
end; each move is an `op` event; a failed press of a page's leaves its line, which the UI's rows lay over the row."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from slow_home import SlowHome as Gate
from test_board import GATED, _gated, _registered, repo  # noqa: F401 — `repo` is the fixture

from sessionorc import agent_ops, board, client
from sessionorc import queue as queue_mod
from sessionorc.client import AgentError, LocalClient
from shiftlead.ui import ops as opsmod


async def _decide_item(agent, repo) -> dict:  # noqa: F811
    return next(
        it for b in agent._repos[str(repo)]["boards"]["boards"] for it in b["items"] if it.get("kind") == "decide"
    )


def _press(repo, key: str, **more: Any) -> dict[str, Any]:  # noqa: F811
    return {"board": str(repo / board.BOARD), "text": GATED, "action": "decide", "answer": "Go",
            "answers": ["Go", "Not yet"], "key": key, **more}  # fmt: skip


async def _ops_heard(agent) -> list[dict]:
    heard: list[dict] = []
    real = agent._broadcast

    async def tap(ev: dict) -> None:
        if ev.get("event") == "op":
            heard.append(ev["op"])
        await real(ev)

    agent._broadcast = tap
    return heard


async def test_a_pages_press_answers_running_and_ends_by_its_event(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """The press answers *running* while the write is held; the row reads its verb (the mark, on the board item and
    on the Queue as served) until the gate opens; then the operation ends *done* with the call's result, its event
    sent after the re-read, and the mark is gone."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    await agent._queue_pass(datetime.now(UTC))
    key = (await _decide_item(agent, repo))["key"]
    gate = Gate(monkeypatch)
    async with LocalClient() as me:
        box: dict[str, Any] = {}
        client.counts_box.set(box)
        n0 = agent._repos.n[str(repo)]
        got = await me.call("board_edit", **_press(repo, key, op="op-page-1", wait=0.15, was="sig-1"))
        # the mark moved the repo's count, so the answer names the counts a re-read waits for (TD-3217)
        assert box["counts"]["n"][str(repo)] == agent._repos.n[str(repo)] > n0
        assert got == {"op": "op-page-1", "state": "running", "started": agent.started_at}
        await gate.reached()
        ops = await me.call("ops", ids=["op-page-1"])
        (op,) = ops["ops"]
        assert op["state"] == "running" and op["kind"] == "board_edit" and op["target"] == key
        assert op["actor"] == "person" and op["was"] == "sig-1" and op["words"] == "decide" and op["answer"] == "Go"
        assert ops["started"] == agent.started_at
        # the row reads its verb meanwhile: the mark on the item, laid over the Queue as it is served
        view = agent._repo_view(str(repo))
        item = next(it for b in view["boards"]["boards"] for it in b["items"] if it.get("key") == key)
        assert item["applying"]["act"] == "decide" and item["applying"]["op"] == "op-page-1"
        served = await me.call("queue")
        member = next(
            r for c in served["cards"] for r in [c["top"], *c["rows"]] if r and r.get("qid", "").endswith("#TD-190")
        )
        assert member["state"] == "answered — applying"
        # another read answers while it runs: the home is not held by the press
        assert (await me.call("ops", failed=True))["ops"] == []
        gate.open()
        for _ in range(3000):
            if any(o["id"] == "op-page-1" and o["state"] != "running" for o in heard):
                break
            await asyncio.sleep(0.01)
        end = [o for o in heard if o["id"] == "op-page-1"][-1]
        assert end["state"] == "done" and end["result"]["action"] == "decide" and end["result"]["answer"] == "Go"
        # its end carries the counts its write moved (TD-3255): the repo's, past the running answer's, and the
        # Queue's pass, which the mark's clearing ran, is at them; the inbox and the rank it did not move
        assert end["counts"]["n"] == {str(repo): agent._repos.n[str(repo)]}
        assert end["counts"]["n"][str(repo)] > box["counts"]["n"][str(repo)]
        assert end["counts"]["rev"] is None and end["counts"]["rank"] is None
        assert agent._queue_counts["n"][str(repo)] == end["counts"]["n"][str(repo)]
        assert "_c0" not in end, "what the home keeps unread is never told"
        assert agent._applying == {}, "the mark ended with the write, before the operation"
        assert (await me.call("ops", ids=["op-page-1"]))["ops"][0]["state"] == "done", "kept, for a page that asks"
    assert [o["state"] for o in heard if o["id"] == "op-page-1"][0] == "running"


@pytest.mark.keeps_rows
async def test_a_build_while_a_press_runs_draws_its_row_applying(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """The rows' build keeps a repo's board rows while its count holds (TD-3217): setting a press's mark moves the
    count, so a build on the same `Readings` while the write is held draws the row under way — as a fresh one does —
    and its `queue` reading stays whole at the new count, the running marks laid over it as it is served; the
    mark's clear moves it again, and the build after draws the row untouched."""
    from shiftlead.ui import app as ui
    from shiftlead.ui import rows as rows_mod

    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    await agent._queue_pass(datetime.now(UTC))
    key = (await _decide_item(agent, repo))["key"]
    root = str(repo)

    def row(built: dict) -> dict:
        return next(r for r in built["board"][0] if r.get("key") == key)

    rd = ui.Readings()
    before = await rd.rows_build()
    assert row(before)["applying"] is None and before["whole"]
    n0 = agent._repos.n[root]
    gate = Gate(monkeypatch)
    async with LocalClient() as me:
        box: dict[str, Any] = {}
        client.counts_box.set(box)
        assert (await me.call("board_edit", **_press(repo, key, op="op-page-2", wait=0.15)))["state"] == "running"
        await gate.reached()
        said = box["counts"]  # the running answer's: the mark moved the count
        assert said["n"][root] == agent._repos.n[root] > n0
        during = await rd.rows_build()
        assert row(during)["applying"]["act"] == "decide", "the kept rows drew the pressed row as untouched"
        assert row(await ui.Readings().rows_build())["applying"]["act"] == "decide"
        assert during["whole"] and rows_mod.readcount.at_or_past(during["counts"], said)
        n1 = agent._repos.n[root]
        gate.open()
        for _ in range(3000):
            if not agent._applying:
                break
            await asyncio.sleep(0.01)
        assert agent._repos.n[root] > n1
        after = await rd.rows_build()
        assert all(r.get("key") != key or r.get("applying") is None for r in after["board"][0])


async def test_ao_naming_no_wait_is_answered_at_the_end(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """`ao board edit` names no wait: the same press, on the same home, is answered when the write has landed."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    key = (await _decide_item(agent, repo))["key"]
    gate = Gate(monkeypatch)
    async with LocalClient() as me:
        call = asyncio.ensure_future(me.call("board_edit", **_press(repo, key)))
        await gate.reached()
        await asyncio.sleep(0.3)  # past a page's wait: still not answered
        assert not call.done()
        gate.open()
        got = await call
    assert got["action"] == "decide" and "op" not in got


async def test_a_failed_pages_press_leaves_its_line_until_the_next_press(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """A write made to fail ends the operation *failed*, with the home's words and nothing sent for a refusal; it is
    kept for every page (`ops` with `failed`) until the target's next operation, which ends it. `ao`'s failure keeps
    nothing. A refusal the home's memory gives is answered at once and is no operation."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    key = (await _decide_item(agent, repo))["key"]
    gate = Gate(monkeypatch, fail=board.Refused("the line moved on origin"))
    async with LocalClient() as me:
        got = await me.call("board_edit", **_press(repo, key, op="op-fail", wait=0.15, was="sig-x"))
        assert got["state"] == "running"
        gate.open()
        for _ in range(3000):
            if any(o["id"] == "op-fail" and o["state"] == "failed" for o in heard):
                break
            await asyncio.sleep(0.01)
        (op,) = (await me.call("ops", failed=True))["ops"]
        assert op["id"] == "op-fail" and op["error"] == "the line moved on origin" and op["sent"] is False
        assert agent._applying == {}
        # a refusal from memory: at once, no operation, and the failed one stands
        with pytest.raises(AgentError, match="word for word"):
            await me.call("board_edit", **_press(repo, key, answer="Maybe", op="op-bad", wait=0.15))
        assert [o["id"] for o in (await me.call("ops", failed=True))["ops"]] == ["op-fail"]
        assert not any(o["id"] == "op-bad" for o in heard)
        # `ao`'s failure: answered its refusal, nothing kept — and, the target's next operation, the line ends
        gate2 = Gate(monkeypatch, fail=board.Refused("still moved"))
        gate2.open()
        with pytest.raises(AgentError, match="still moved"):
            await me.call("board_edit", **_press(repo, key))
        assert (await me.call("ops", failed=True))["ops"] == []


async def test_a_pages_press_failed_within_its_wait_names_its_operation(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """A write that fails inside the page's wait is answered as the call's refusal, but its operation opened: the
    refusal names it (`op` in its data, `X-AO-Op` on the page's route), so the page's line ends at the target's next
    operation as the home's does (§4.4, TD-3199). A refusal from memory opened none and names none."""
    from fastapi import HTTPException

    from shiftlead.ui.app import agent_call

    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    key = (await _decide_item(agent, repo))["key"]
    gate = Gate(monkeypatch, fail=board.Refused("the line moved on origin"))
    gate.open()  # the write fails as soon as it is reached: well inside a 5 s wait
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="the line moved on origin") as got:
            await me.call("board_edit", **_press(repo, key, op="op-within", wait=5))
        assert got.value.data.get("op") == "op-within"
        (op,) = (await me.call("ops", failed=True))["ops"]
        assert op["id"] == "op-within" and op["sent"] is False
        with pytest.raises(AgentError, match="word for word") as mem:
            await me.call("board_edit", **_press(repo, key, answer="Maybe", op="op-mem", wait=5))
        assert "op" not in mem.value.data
    # the page's route: the same refusal, its operation in a header, a 400 as a refusal that wrote nothing
    with pytest.raises(HTTPException) as http:
        await agent_call("board_edit", **_press(repo, key, op="op-within-2", wait=5))
    assert http.value.status_code == 400 and http.value.headers == {"X-AO-Op": "op-within-2"}
    with pytest.raises(HTTPException) as http:
        await agent_call("board_edit", **_press(repo, key, answer="Maybe", op="op-mem-2", wait=5))
    assert not http.value.headers


async def test_an_operation_with_no_call_around_it_ends_with_its_mark(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """A mark taken in-process (no press's call: an orphaned question's answer) is an operation of the home's own
    making: it opens and ends with its write, and a failure keeps no line."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    key = (await _decide_item(agent, repo))["key"]
    async with agent._applying_mark(str(repo), f"board:{key}", "done"):
        (op,) = agent._ops_of().values()
        assert op["state"] == "running" and op["page"] is False
    assert op["state"] == "done"
    with pytest.raises(RuntimeError):
        async with agent._applying_mark(str(repo), f"board:{key}", "done"):
            raise RuntimeError("boom")
    assert all(o["state"] != "failed" for o in agent._ops_of().values()), "no page pressed: no line kept"
    await _until(lambda: len(heard) >= 4, "the four events, each sent by a task of its own")
    assert [o["state"] for o in heard] == ["running", "done", "running", "failed"]


def test_a_press_takes_its_call_fields_out_of_the_params():
    """`op`, `wait` and `was` are the call's: taken out before the method sees them; a page's id is kept, `ao`'s is
    the home's own; a wait is bounded and `was` cut to 64 characters."""
    p = {"op": "op-1", "wait": 0.15, "was": "x" * 100, "key": "k"}
    press = agent_ops.Press.take(p, "board_edit", None)
    assert p == {"key": "k"} and press.id == "op-1" and press.page and len(press.was) == 64 and press.actor == "person"
    press = agent_ops.Press.take({"op": "op-2"}, "board_edit", "ao-w")
    assert press.id.startswith("op-") and press.id != "op-2" and not press.page and press.actor == "ao-w"
    assert agent_ops.Press.take({"wait": 99}, "board_edit", None).wait == agent_ops.WAIT_MAX
    with pytest.raises(agent_ops.RpcError):
        agent_ops.Press.take({"wait": "soon"}, "board_edit", None)


def _row(**kw: Any) -> dict[str, Any]:
    return {"row": "board", "key": "abc", "root": "/r", "text": "decide … Answers: Go | Not yet", "kind": "decide",
            "answers": ["Go", "Not yet"], "decided": None, "default": "", **kw}  # fmt: skip


def test_the_rows_lay_a_failed_operation_over_its_row():
    """The rows build makes each row's signature from its data and lays a failed operation's line over its item's
    row: its words, nothing sent, the presser; once the row reads otherwise than `was`, *It now reads as above*, with
    *press again* only where the row still draws an answer; a row that reads as `was` again stops saying it."""
    row = _row()
    opsmod.lay([row], [])
    sig = row["sig"]
    assert len(sig) <= agent_ops.WAS_MAX and row["op_err"] is None
    op = {"id": "op-f", "state": "failed", "root": "/r", "target": "board:abc", "words": "decide",
          "error": "the line moved", "sent": False, "was": sig, "actor": "person",
          "ended": "2026-12-14T10:00:00+00:00"}  # fmt: skip
    rows = [_row(), _row(key="other")]
    opsmod.lay(rows, [op])
    err = rows[0]["op_err"]
    assert err["words"] == "not decided: the line moved" and err["changed"] is False and err["actor"] == "person"
    assert err["line"] == "Not decided: the line moved. Nothing was sent."
    assert rows[1]["op_err"] is None
    moved = _row(answers=["Go", "Not yet", "Later"])
    opsmod.lay([moved], [op])
    assert moved["op_err"]["line"].endswith("It now reads as above; press again to answer it.")
    decided = _row(decided={"answer": "Go"})
    opsmod.lay([decided], [op])
    assert decided["op_err"]["line"].endswith("It now reads as above.")
    back = _row()
    opsmod.lay([back], [op])
    assert back["op_err"]["changed"] is False, "compared at each build, with no latch"


def test_a_ledger_rows_signature_and_its_line():
    row = {"row": "ledger", "name": "r", "id": "TD-60", "root": "/r", "title": "t", "answers": ["Go"], "answered": None}
    op = {"id": "op-l", "state": "failed", "root": "/r", "target": f"ledger:{queue_mod.qid('r', 'TD-60')}",
          "words": "lift", "error": "no", "sent": True, "was": "", "actor": "person", "ended": "x"}  # fmt: skip
    opsmod.lay([row], [op])
    assert row["op_err"]["words"] == "hold not lifted: no" and row["op_err"]["changed"] is False
    assert row["op_err"]["line"] == "Hold not lifted: no."


def _failed(**kw: Any) -> dict[str, Any]:
    """A failed operation on `_row()`, pressed when the row read otherwise (`was`)."""
    return {"id": "op-f", "state": "failed", "root": "/r", "target": "board:abc", "words": "decide",
            "error": "the line moved", "sent": False, "was": "another", "actor": "person",
            "ended": "2026-12-14T10:00:00+00:00", **kw}  # fmt: skip


def test_an_operation_and_a_row_with_no_root_meet_on_no_root(monkeypatch, tmp_path):
    """No root is the empty root, however it is missing — never the directory the UI runs in, whose own row a
    rootless operation's line would then be drawn on (TD-3285)."""
    monkeypatch.chdir(tmp_path)
    rows = [_row(root=None), _row(root=""), _row(root=str(tmp_path))]
    opsmod.lay(rows, [_failed(root=None)])
    assert [bool(r["op_err"]) for r in rows] == [True, True, False]
    assert opsmod.board_target(rows[0]) == ("", "board:abc")


def test_a_root_that_cannot_be_resolved_is_compared_as_it_is_written(monkeypatch, tmp_path):
    """A root whose resolve raises `OSError` (a relative one, the working directory gone) is its own words: the rows
    are still built, and the line is laid where the words agree (TD-3285)."""
    gone = tmp_path / "gone"
    gone.mkdir()
    rows = [_row(root="rel"), _row(root="other")]
    with monkeypatch.context() as m:
        m.chdir(gone)
        gone.rmdir()
        with pytest.raises(OSError):
            Path("rel").resolve()
        opsmod.lay(rows, [_failed(root="rel")])
        assert opsmod.board_target(rows[0]) == ("rel", "board:abc")
    assert rows[0]["op_err"]["op"] == "op-f" and rows[1]["op_err"] is None


@pytest.mark.parametrize("more", [{"applying": {"act": "decide"}}, {"then_yours": ["TD-61"]}])
@pytest.mark.parametrize("kind", ["board", "ledger"])
def test_a_row_under_way_or_not_yet_the_readers_is_never_offered_a_press_again(kind, more):
    """A row a press is under way on, or that is the reader's only once something else lands (`then_yours`), draws no
    answer: its line says the row reads otherwise and never *press again* (§4.5 *Responsiveness* rule 2, TD-3285)."""
    led = {"row": "ledger", "name": "r", "id": "TD-60", "root": "/r", "title": "t", "answers": ["Go"]}
    target = "board:abc" if kind == "board" else f"ledger:{queue_mod.qid('r', 'TD-60')}"
    plain, held = ({**(_row() if kind == "board" else led), **m} for m in ({}, more))
    opsmod.lay([plain, held], [_failed(target=target)])
    assert plain["op_err"]["line"].endswith("It now reads as above; press again to answer it.")
    assert held["op_err"]["answers"] is False
    assert held["op_err"]["line"].endswith("It now reads as above.")


def test_a_failed_done_is_worded_by_its_row():
    """A failed *done* reads *not done* on a ledger row and *not checked off* on a board line (TD-3285)."""
    led = {"row": "ledger", "name": "r", "id": "TD-60", "root": "/r", "title": "t", "answers": ["Go"]}
    brd = _row()
    opsmod.lay([led, brd], [_failed(id="op-l", target=f"ledger:{queue_mod.qid('r', 'TD-60')}", words="done"),
                            _failed(id="op-b", words="done")])  # fmt: skip
    assert led["op_err"]["words"] == "not done: the line moved"
    assert brd["op_err"]["words"] == "not checked off: the line moved"


def test_the_newest_failure_on_a_target_is_the_one_drawn():
    """Whatever order the home lists them in, the failure that ended last is drawn, and an operation that has not
    failed — one running, one done since — is never drawn as a failure (TD-3285)."""
    old = _failed(id="op-old", error="first", ended="2026-12-14T10:00:00+00:00")
    new = _failed(id="op-new", error="second", ended="2026-12-14T10:05:00+00:00")
    done = _failed(id="op-done", state="done", error=None, ended="2026-12-14T10:09:00+00:00")
    running = _failed(id="op-run", state="running", error=None, ended=None)
    for ops in ([old, new], [new, old], [done, new, old, running], [running, old, new, done]):
        row = _row()
        opsmod.lay([row], ops)
        assert row["op_err"]["op"] == "op-new" and row["op_err"]["words"] == "not decided: second"
    row = _row()
    opsmod.lay([row], [running, done])
    assert row["op_err"] is None


def test_the_newest_failure_on_a_mail_entry_is_the_one_drawn():
    """A mail row holds the same rule as a board's or a ledger's (`lay_mail`): whatever order the home lists an
    entry's operations in, the failure that ended last is drawn, never one running or done (TD-3384)."""
    old = _failed(id="op-old", target="mail:m-1", error="first", ended="2026-12-14T10:00:00+00:00")
    new = _failed(id="op-new", target="mail:m-1", error="second", ended="2026-12-14T10:05:00+00:00")
    done = _failed(id="op-done", target="mail:m-1", state="done", error=None, ended="2026-12-14T10:09:00+00:00")
    running = _failed(id="op-run", target="mail:m-1", state="running", error=None, ended=None)
    for ops in ([old, new], [new, old], [done, new, old, running], [running, old, new, done]):
        row = {"id": "m-1", "kind": "ask", "text": "Back it up?"}
        opsmod.lay_mail([row], ops)
        assert row["op_err"]["op"] == "op-new" and row["op_err"]["words"] == "not decided: second"
    for ops in ([running], [done], [running, done]):
        row = {"id": "m-1", "kind": "ask", "text": "Back it up?"}
        opsmod.lay_mail([row], ops)
        assert row["op_err"] is None


def _witness_tasks(agent) -> list[asyncio.Task[Any]]:
    """The home's witness tasks still running (`OpsMixin._op_witness`'s own)."""
    return [t for t in list(agent.__dict__.get("_bg", ())) if "_op_witness" in t.get_coro().__qualname__]


async def test_a_pages_not_clear_is_witnessed_only_once_its_operation_ends_done(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """A page's **Not clear** names its witness with the press: the home records it once the operation ends done,
    never when the call is answered *running*, and a write that then fails records nothing (§4.4 *The home keeps a
    log of what it witnesses*: after the act succeeds)."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    seen: list[tuple[str, str]] = []

    async def witnessed(word: str, target: str, dir: Any) -> dict:
        seen.append((word, target))
        return {"id": "w-1"}

    monkeypatch.setattr(agent, "_witness_press_of", witnessed)
    key = (await _decide_item(agent, repo))["key"]
    wit = {"word": "not-clear", "target": f"decide r:{key} -"}

    async def ended(oid: str) -> dict:
        for _ in range(3000):
            if ends := [o for o in heard if o["id"] == oid and o["state"] != "running"]:
                # the witness runs in a task of its own, made before the end's event is sent: wait for it to finish
                await asyncio.wait_for(asyncio.gather(*_witness_tasks(agent)), 5)
                return ends[-1]
            await asyncio.sleep(0.01)
        raise AssertionError(f"{oid} never ended")

    async with LocalClient() as me:
        gate = Gate(monkeypatch, fail=board.Refused("the line moved on origin"))
        got = await me.call("board_edit", **_press(repo, key, op="op-nc-1", wait=0.15, witness=wit))
        assert got["state"] == "running" and seen == [], "answered running: nothing witnessed yet"
        gate.open()
        assert (await ended("op-nc-1"))["state"] == "failed"
        assert seen == [] and not _witness_tasks(agent), "a failed act sends nothing"
        gate.hold_again()  # the same gate, held again, the write going through this time
        got = await me.call("board_edit", **_press(repo, key, op="op-nc-2", wait=0.15, witness=wit))
        assert got["state"] == "running" and seen == []
        gate.open()
        assert (await ended("op-nc-2"))["state"] == "done"
        assert seen == [("not-clear", f"decide r:{key} -")]
    with pytest.raises(agent_ops.RpcError):
        agent_ops.Press.take({"witness": {"word": "nope", "target": "x"}}, "board_edit", None)


@pytest.mark.parametrize(
    "raw",
    [
        "not-clear decide r:k -",
        ["not-clear", "decide r:k -"],
        {"target": "decide r:k -"},
        {"word": "not-clear"},
        {"word": " ", "target": "decide r:k -"},
        {"word": "not-clear", "target": ""},
    ],  # fmt: skip
)
def test_a_witness_that_names_no_word_or_no_target_is_refused(raw):
    """A witness is a mapping naming its word and its target; any other is refused at once (§4.4)."""
    with pytest.raises(agent_ops.RpcError, match="names its word and its target"):
        agent_ops.Press.take({"witness": raw}, "board_edit", None)


class _WitnessHome(agent_ops.OpsMixin):
    """The mixin alone: a home whose witness call is the test's."""

    def __init__(self, of: Any = None, mode: str = "home") -> None:
        self.mode = mode
        if of is not None:
            self._witness_press_of = of


def _witnessed_press(actor: str = "person") -> agent_ops.Press:
    return agent_ops.Press(id="op-w", kind="board_edit", actor=actor, wait=1.0,
                           witness=("not-clear", "decide r:k -"))  # fmt: skip


@pytest.mark.parametrize(("actor", "mode"), [("person", "home"), ("ao-s1", "home"), ("person", "node")])
async def test_only_the_persons_press_at_the_home_is_witnessed(actor, mode):
    """The person's press at the home is witnessed; a session's press, or the person's on a node, is not (§4.4)."""
    seen: list[tuple[str, str, Any]] = []

    async def of(word: str, target: str, dir: Any) -> dict:
        seen.append((word, target, dir))
        return {}

    home = _WitnessHome(of, mode=mode)
    home._op_witness(_witnessed_press(actor))
    await asyncio.wait_for(asyncio.gather(*_witness_tasks(home)), 5)
    want = [("not-clear", "decide r:k -", None)] if (actor, mode) == ("person", "home") else []
    assert seen == want
    if not want:
        assert not home.__dict__.get("_bg"), "nothing is started for a press that is not witnessed"


async def test_a_home_with_no_witness_call_starts_nothing(caplog):
    """A home with no `_witness_press_of` ends the press without a witness task, and logs no failed witness."""
    home = _WitnessHome()
    with caplog.at_level("INFO", logger="sessionorc.agent_ops"):
        home._op_witness(_witnessed_press())
        await asyncio.sleep(0)
    assert not home.__dict__.get("_bg")
    assert "not witnessed" not in caplog.text


async def test_a_witness_that_raises_is_swallowed_since_the_act_stands(caplog):
    """The witness call's refusal is logged and swallowed: its task ends without an exception (§4.4)."""

    async def of(word: str, target: str, dir: Any) -> dict:
        raise RuntimeError("the log refused it")

    home = _WitnessHome(of)
    with caplog.at_level("INFO", logger="sessionorc.agent_ops"):
        home._op_witness(_witnessed_press())
        tasks = _witness_tasks(home)
        assert len(tasks) == 1
        await asyncio.wait_for(asyncio.gather(*tasks), 5)  # raises here were the refusal not swallowed
    assert tasks[0].exception() is None
    assert "not-clear decide r:k -: the press was not witnessed" in caplog.text


def test_an_unchanged_ledger_row_signs_the_same_at_two_builds():
    """What a build derives from its time — the answer's age, a blocked outcome's `replied_age` — is no part of the
    signature, so a failed Lift on an unchanged row never says *It now reads as above*."""
    from datetime import timedelta

    from shiftlead.ui import inbox as inbox_mod

    replied = {"at": "2026-12-14T10:00:05+00:00"}
    got = {"mid": "m-1", "asker": "ao-w", "kind": "ask", "closed_at": "2026-12-14T10:00:00+00:00",
           "outcome": {"state": "blocked", "text": "stuck", "replied": replied}}  # fmt: skip
    t0 = datetime(2026, 12, 14, 10, 0, 40, tzinfo=UTC)

    def row(now: datetime) -> dict[str, Any]:
        lift = {"root": "/r", "id": "TD-60", "go_builds": []}
        answered = inbox_mod._held_answered(got, [], {}, now, lift)
        return {"row": "ledger", "name": "r", "id": "TD-60", "root": "/r", "title": "t", "answers": [],
                "answered": answered, "lift_item": "TD-60"}  # fmt: skip

    a, b = row(t0), row(t0 + timedelta(seconds=30))
    assert a["answered"]["age"] != b["answered"]["age"], "the ages moved between the builds"
    assert opsmod.sig(a) == opsmod.sig(b)
    op = {"id": "op-l", "state": "failed", "root": "/r", "target": f"ledger:{queue_mod.qid('r', 'TD-60')}",
          "words": "lift", "error": "no", "sent": True, "was": opsmod.sig(a), "actor": "person"}  # fmt: skip
    opsmod.lay([b], [op])
    assert b["op_err"]["changed"] is False and "now reads" not in b["op_err"]["line"]


async def test_a_failed_lifts_line_on_a_build_ends_at_that_builds_next_operation(agent):
    """A failed operation's `also` targets (a lift's builds) end there at their own next operation, as its target's
    does; its line on the target stands."""
    agent._ops_of()["op-lift"] = {"id": "op-lift", "state": "failed", "root": "/r", "target": "ledger:a",
                                  "also": ["ledger:b", "ledger:c"], "_t": time.monotonic()}  # fmt: skip
    token = agent_ops.PRESS.set(agent_ops.Press(id="op-next", kind="ledger_decide", actor="person", wait=0.15))
    try:
        agent._op_open("/r", "ledger:b", "decide", "Go")
    finally:
        agent_ops.PRESS.reset(token)
    assert agent._ops_of()["op-lift"]["also"] == ["ledger:c"] and agent._ops_of()["op-lift"]["target"] == "ledger:a"


async def _until(cond, what: str) -> None:
    """Wait on `cond` under a bound (its events are sent by tasks of their own), never for a fixed time."""
    for _ in range(3000):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"not within 30 s: {what}")


async def test_a_moved_mark_moves_its_running_operation_and_tells_the_pages(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """A Reply the reading turned into a decide (`_remark`, TD-1698): the mark is drawn as the decide with its filled
    answer, and its operation, still running, moves with it — its words and answer, an `op` event saying so, and
    `repos` pushed again with the moved mark (TD-3281)."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    key = (await _decide_item(agent, repo))["key"]
    root = str(repo)
    async with agent._applying_mark(root, key, "reply", "is it go?") as token:
        (op,) = agent._ops_of().values()
        await _until(lambda: any(o["id"] == op["id"] for o in heard), "the running event")
        n0 = agent._repos.n[root]
        agent._remark(token, "decide", "  Go \n now ")
        mark = agent._applying[root][key][token]
        assert mark["act"] == "decide" and mark["answer"] == "Go now"
        assert op["state"] == "running" and op["words"] == "decide" and op["answer"] == "Go now"
        await _until(lambda: any(o["words"] == "decide" for o in heard), "the moved operation's event")
        (told,) = [o for o in heard if o["words"] == "decide"]
        assert told["id"] == op["id"] and told["state"] == "running" and told["answer"] == "Go now"
        await _until(lambda: agent._repos.n[root] > n0, "the moved mark's push")
        view = agent._repo_view(root)
        item = next(it for b in view["boards"]["boards"] for it in b["items"] if it.get("key") == key)
        assert item["applying"]["act"] == "decide" and item["applying"]["answer"] == "Go now"
    agent._remark(token, "reply", "too late")  # a token already cleared changes nothing
    assert op["words"] == "decide" and agent._applying == {}


async def test_a_failed_mark_push_is_a_log_line_and_the_press_goes_on(agent, repo, tmp_path, monkeypatch, caplog):  # noqa: F811
    """Setting a mark pushes `repos` and a `queue` event (`_applying_start`); a push that raises is logged, never
    raised into the press, which goes on to its write (TD-3281)."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    key = (await _decide_item(agent, repo))["key"]

    async def broken(ev: dict) -> None:
        if ev.get("event") in ("repos", "queue"):
            raise RuntimeError("the stream broke")

    monkeypatch.setattr(agent, "_broadcast", broken)
    with caplog.at_level("ERROR"):
        await agent._applying_start(str(repo))
        async with agent._applying_mark(str(repo), key, "decide", "Go"):
            ran = True
    assert ran
    assert [r for r in caplog.records if r.getMessage() == f"pushing the press mark of {repo} failed"]


async def test_a_press_whose_call_fields_are_refused_is_answered_its_error(agent):
    """A press RPC whose `wait` or `witness` is malformed is refused at once, as any bad parameter is: the reply
    carries the request's id and the error, and no operation opens (TD-3281)."""
    got = await agent._dispatch({"id": 7, "method": "board_edit", "params": {"wait": "soon", "op": "op-w"}})
    assert got == {"id": 7, "error": "a press's wait is a number of seconds, not 'soon'"}
    got = await agent._dispatch({"id": 8, "method": "board_edit", "params": {"wait": 1, "witness": {"word": "x"}}})
    assert got == {"id": 8, "error": "a press's witness names its word and its target (design §4.4)"}
    assert agent._ops_of() == {}


def test_the_pages_ops_route_asks_the_home_for_at_most_fifty_ids(monkeypatch):
    """`GET /api/ops?ids=…` (§4.4 *A press is an operation*, TD-3193): the ids split on commas, blanks dropped, at
    most fifty, and the home's `ops` answer passed back as it came (TD-3281)."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    calls: list[tuple[str, dict]] = []

    async def call(m, **p):
        calls.append((m, p))
        return {"ops": [{"id": "op-a", "state": "done"}], "started": "s0"} if m == "ops" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    ids = ",".join(["op-a", " op-b ", "", *(f"op-{i}" for i in range(60))])
    with TestClient(app_mod.create_app()) as c:
        r = c.get("/api/ops", params={"ids": ids})
        assert r.status_code == 200 and r.json() == {"ops": [{"id": "op-a", "state": "done"}], "started": "s0"}
        assert c.get("/api/ops").status_code == 200
    asked = [p["ids"] for m, p in calls if m == "ops"]
    assert asked == [["op-a", "op-b", *(f"op-{i}" for i in range(48))], []]


def _opened(home: Any, press: agent_ops.Press, root: str, target: str) -> dict[str, Any]:
    """`press`'s operation on `target`, opened as a mark opens it: inside its call's context."""
    token = agent_ops.PRESS.set(press)
    try:
        return home._op_open(root, target, "decide", "Go")[1]
    finally:
        agent_ops.PRESS.reset(token)


async def test_a_page_id_sent_twice_is_a_second_press(agent):
    """A page's id is its own, but one sent twice is a second press: it opens under a new id of the home's, and the
    first operation stands as it was (TD-3283)."""
    once = agent_ops.Press(id="op-twice", kind="board_edit", actor="person", wait=0.15)
    first = _opened(agent, once, "/r", "board:a")
    again = agent_ops.Press(id="op-twice", kind="board_edit", actor="person", wait=0.15)
    second = _opened(agent, again, "/r", "board:b")
    assert again.id != "op-twice" and again.id.startswith("op-") and second["id"] == again.id
    ops = agent._ops_of()
    assert ops["op-twice"] is first and first["target"] == "board:a" and first["state"] == "running"
    assert ops[again.id] is second and second["target"] == "board:b"


async def test_an_operation_ends_once(agent):
    """`_op_end` ends a running operation; one with no operation, or one already ended, is left as it is — a failure
    after a done end never turns it failed, nor moves its end (TD-3283)."""
    bare = agent_ops.Press(id="op-none", kind="board_edit", actor="person", wait=0.15)
    agent._op_end(bare, None, {})  # no operation opened: nothing to end
    assert bare.op is None and agent._ops_of() == {}
    press = agent_ops.Press(id="op-once", kind="board_edit", actor="person", wait=0.15)
    op = _opened(agent, press, "/r", "board:a")
    agent._op_end(press, None, {"ok": True})
    ended = dict(op)
    assert op["state"] == "done" and op["result"] == {"ok": True}
    agent._op_end(press, RuntimeError("late"), None)
    assert op == ended and agent._ops_of()["op-once"]["state"] == "done"


class _BareHome(agent_ops.OpsMixin):
    """A home of the mixin alone, driven with no event loop running: the person's home that witnesses presses."""

    mode = "home"

    def __init__(self) -> None:
        self.told: list[dict] = []
        self.witnessed: list[tuple[str, str]] = []

    async def _broadcast(self, ev: dict) -> None:
        self.told.append(ev)

    async def _witness_press_of(self, word: str, target: str, dir: Any) -> dict:
        self.witnessed.append((word, target))
        return {}


def test_with_no_event_loop_an_operation_is_told_nobody_and_its_witness_is_let_go(monkeypatch):
    """Outside the home's loop an operation still opens and ends: its `op` event is told nobody, and a witness whose
    task cannot be made is let go, since the act stands whether or not it is recorded (TD-3283)."""
    with pytest.raises(RuntimeError):
        asyncio.get_running_loop()
    home = _BareHome()
    press = agent_ops.Press(id="op-loopless", kind="board_edit", actor="person", wait=0.15,
                            witness=("not-clear", "decide r:k -"))  # fmt: skip
    op = _opened(home, press, "/r", "board:a")  # told: no loop, so no event
    assert op["state"] == "running" and home.told == [] and "_bg" not in home.__dict__

    def no_task(coro: Any) -> Any:
        coro.close()  # as asyncio leaves a coroutine it cannot schedule: never awaited, never warned of
        raise RuntimeError("no running event loop")

    monkeypatch.setattr(agent_ops.asyncio, "ensure_future", no_task)
    home._op_end(press, None, {})
    assert op["state"] == "done" and home.witnessed == [] and home.told == [] and "_bg" not in home.__dict__


def _aged(oid: str, state: str, age: float, target: str = "board:a") -> dict[str, Any]:
    """An operation on the record whose last move was `age` seconds ago."""
    return {"id": oid, "state": state, "root": "/r", "target": target, "_t": time.monotonic() - age}


async def test_an_operation_past_its_bound_is_let_go():
    """A done operation is kept ten minutes and a failed one a day (§4.4 *A press is an operation*); a running one is
    kept however old. Both the `ops` read and the next operation's opening let the old ones go (TD-3284)."""
    assert (agent_ops.DONE_KEPT, agent_ops.FAILED_KEPT) == (600.0, 86400.0)

    def home() -> _WitnessHome:
        h = _WitnessHome()
        for op in (
            _aged("done-old", "done", agent_ops.DONE_KEPT + 60),
            _aged("done-new", "done", agent_ops.DONE_KEPT - 60),
            _aged("failed-old", "failed", agent_ops.FAILED_KEPT + 60),
            _aged("failed-new", "failed", agent_ops.FAILED_KEPT - 60),
            _aged("running-old", "running", agent_ops.FAILED_KEPT + 60),
        ):
            h._ops_of()[op["id"]] = op
        return h

    kept = {"done-new", "failed-new", "running-old"}
    read = home()
    assert {o["id"] for o in (await read.rpc_ops(failed=True))["ops"]} == {"failed-new"}
    assert set(read._ops_of()) == kept
    pressed = home()
    _press_, op = pressed._op_open("/r", "board:b", "done", "")
    assert set(pressed._ops_of()) == kept | {op["id"]}


async def test_ops_asked_with_neither_ids_nor_failed_lists_every_operation():
    """`ops` with neither `ids` nor `failed` answers every operation the home knows, whatever its state, without the
    fields it keeps unread; with `ids`, an empty list is none of them (TD-3284)."""
    home = _WitnessHome()
    home.started_at = "s0"
    for oid, state in (("op-r", "running"), ("op-d", "done"), ("op-f", "failed")):
        home._ops_of()[oid] = _aged(oid, state, 0)
    got = await home.rpc_ops()
    assert got["started"] == "s0"
    assert [(o["id"], o["state"]) for o in got["ops"]] == [("op-r", "running"), ("op-d", "done"), ("op-f", "failed")]
    assert all("_t" not in o for o in got["ops"])
    assert (await home.rpc_ops(ids=[]))["ops"] == []


@pytest.mark.parametrize(
    ("sent", "passed"),
    [
        ({"op": "op-1"}, {"op": "op-1", "wait": 0.15, "was": ""}),
        ({"op": "op-1", "wait": None, "was": "sig"}, {"op": "op-1", "wait": 0.15, "was": "sig"}),
        ({"op": "op-1", "wait": 2}, {"op": "op-1", "wait": 2.0, "was": ""}),
        ({"op": "op-1", "wait": 0}, {"op": "op-1", "wait": 0.0, "was": ""}),
        ({"op": "op-1", "wait": -3}, {"op": "op-1", "wait": 0.0, "was": ""}),
        ({"op": "op-1", "wait": 99}, {"op": "op-1", "wait": 5.0, "was": ""}),
        ({"op": "op-1", "wait": "soon"}, {"op": "op-1", "wait": 0.15, "was": ""}),
        ({"op": "op-1", "wait": [1]}, {"op": "op-1", "wait": 0.15, "was": ""}),
        ({"op": "o" * 100, "was": "w" * 100}, {"op": "o" * 64, "wait": 0.15, "was": "w" * 64}),
        ({"op": " ", "wait": 2, "was": "sig"}, {}),
        ({"wait": 2, "was": "sig"}, {}),
    ],
)
def test_a_press_posted_through_the_page_passes_its_operations_fields(monkeypatch, sent, passed):
    """A press posted with an `op` reaches the home with its id, its wait — 150 ms where it names none or an unreadable
    one, held to 0 to 5 s — and its row's signature, the id and the signature cut to 64 characters; one with no `op`
    passes none of the three, so it is answered at the end (§4.4 *A press is an operation*, TD-3284)."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    calls: list[dict] = []

    async def call(m, **p):
        if m == "board_reply":
            calls.append(p)
        return {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    body = {"action": "reply", "board": "/r/b.md", "text": "the item", "reply": "yes", "key": "board:a", **sent}
    with TestClient(app_mod.create_app()) as c:
        r = c.post("/api/person/board", json=body)
    assert r.status_code == 200, r.text
    (got,) = calls
    assert got["reply"] == "yes" and got["key"] == "board:a"
    assert {k: got[k] for k in ("op", "wait", "was") if k in got} == passed


def test_the_rows_lay_passes_over_a_row_of_another_reading():
    """Only a board row or a ledger row takes a signature and a failed operation's line from `lay`: a row of another
    reading, though it names the same entry, and a thing that is no row are left as they are (TD-3284)."""
    named = {"name": "r", "id": "TD-60", "root": "/r", "title": "t"}
    op = {"id": "op-l", "state": "failed", "root": "/r", "target": f"ledger:{queue_mod.qid('r', 'TD-60')}",
          "words": "lift", "error": "no", "sent": True, "was": "", "actor": "person", "ended": "x"}  # fmt: skip
    other, bare, ledger = {"row": "pr", **named}, dict(named), {"row": "ledger", **named}
    opsmod.lay([other, bare, "no row", ledger], [op])
    assert other == {"row": "pr", **named} and bare == named
    assert ledger["op_err"]["op"] == "op-l", "the row after them still takes its line"
