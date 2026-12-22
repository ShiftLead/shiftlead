"""A press under way says who pressed, carries its reading's count, and fails visibly on a mail row (design §4.4 *A
press is an operation*, §4.5 *Responsiveness*; TD-3242).

On a test's host agent, a write held at a gate the test opens — never a sleep: a running operation's mark names its
presser, so a row another page or a session pressed reads *deciding — by <name>*; a done operation carries its repo
reading's `n`; a Put on the board or an orphaned question's answer made to fail after it was answered *running* leaves
its line on the mail row, for every read of the person inbox, a reload's among them."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

import pytest
from test_board import _orphan, _registered, _registry, repo  # noqa: F401 — `repo` is the fixture
from test_press_ops import Gate, _decide_item, _gated, _ops_heard, _press

from sessionorc import agent_inbox, agent_ops, board
from sessionorc import queue as queue_mod
from sessionorc.client import LocalClient
from shiftlead.ui import common
from shiftlead.ui import ops as opsmod


class AddGate:
    """`board.add` (Put on the board's write, an orphaned question's answer's) held until `open()`, then failing."""

    def __init__(self, monkeypatch, fail: Exception) -> None:
        self.started, self.release, self.fail = threading.Event(), threading.Event(), fail

        def held(*a: Any, **kw: Any) -> Any:
            self.started.set()
            assert self.release.wait(30), "the test never opened the gate"
            raise self.fail

        monkeypatch.setattr(agent_inbox.board_mod, "add", held)

    async def reached(self) -> None:
        for _ in range(3000):
            if self.started.is_set():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the write never reached the gate")

    def open(self) -> None:
        self.release.set()


async def _ended(heard: list[dict], oid: str) -> dict:
    for _ in range(3000):
        if ends := [o for o in heard if o["id"] == oid and o["state"] != "running"]:
            return ends[-1]
        await asyncio.sleep(0.01)
    raise AssertionError(f"{oid} never ended")


@pytest.mark.unit
def test_a_running_press_reads_its_verb_with_the_pressers_name():
    """A session's press is named in the rows' own words; the person's carries the words a page that did not make it
    draws (`data-opother`), and a mark with no operation carries nothing."""
    session = {"act": "decide", "answer": "Go", "op": "op-s", "actor": "ao-w"}
    assert queue_mod.applying_words(session) == "deciding — by ao-w"
    assert queue_mod.applying_words({**session, "act": "done"}) == "checking off — by ao-w"
    assert queue_mod.applying_words({**session, "act": "back to design"}) == "sending back to design — by ao-w"
    assert queue_mod.applying_words({**session, "act": "odd"}) == "applying odd — by ao-w"
    person = {**session, "actor": "person"}
    assert queue_mod.applying_words(person) == "answered — applying", "whether it is this page's is the page's"
    assert queue_mod.applying_words({"act": "lift"}) == "applying lift", "a mark from before TD-3242: no actor"
    attrs = str(common.op_by(person))
    assert attrs == ' data-opby="op-s" data-opother="deciding — by you, on another page"'
    # a Queue item's press line: the whole line for the other page, with a capital and a stop
    line = str(common.op_by(person, common.Markup(": you answered &ldquo;Go&rdquo; — landing on r's board")))
    assert 'data-opother="Deciding — by you, on another page: you answered “Go” — landing on r&#39;s board."' in line
    assert str(common.op_by(session)) == "" and str(common.op_by({"act": "decide"})) == "" and common.op_by(None) == ""


async def test_a_running_press_marks_its_presser_and_ends_with_the_readings_count(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """The mark a page's press takes names its operation and its actor, laid over the repo's reading and the Queue as
    served; its end, after the write's re-read, carries the repo reading's `n` as it then stands."""
    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    await agent._queue_pass(datetime.now(UTC))
    key = (await _decide_item(agent, repo))["key"]
    root = str(repo)
    gate = Gate(monkeypatch)
    async with LocalClient() as me:
        got = await me.call("board_edit", **_press(repo, key, op="op-named", wait=0.15))
        assert got["state"] == "running"
        await gate.reached()
        view = agent._repo_view(root)
        item = next(it for b in view["boards"]["boards"] for it in b["items"] if it.get("key") == key)
        assert item["applying"]["actor"] == "person" and item["applying"]["op"] == "op-named"
        served = await me.call("queue")
        member = next(
            r for c in served["cards"] for r in [c["top"], *c["rows"]] if r and r.get("qid", "").endswith("#TD-190")
        )
        assert member["applying"]["actor"] == "person" and member["applying"]["op"] == "op-named"
        running = [o for o in heard if o["id"] == "op-named"][0]
        assert running["n"] is None, "a running operation's count is its end's"
        gate.open()
        end = await _ended(heard, "op-named")
        assert end["state"] == "done" and end["n"] == agent._repos.n[root]
        assert (await me.call("ops", ids=["op-named"]))["ops"][0]["n"] == end["n"]


async def _fyi(me, tmp_path) -> str:
    w = (await me.call("create", name="w", dir=str(tmp_path), adapter="shell", role="worker", argv=["bash", "--norc"]))[
        "id"
    ]
    async with LocalClient(caller=w) as worker:
        return (await worker.call("msg", to="person", text="check this Friday", about="TD-900"))["entry"]["id"]


def _row_html(e: dict[str, Any], section: str) -> str:
    return str(common.templates.env.get_template("inbox_row.html").module.row(e, section))


async def test_a_failed_put_on_the_board_leaves_its_line_on_the_fyi_row(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """Put on the board answered *running*, its write then refused: the operation on the mail entry is kept, and every
    read of the person inbox — a reload's as a first — lays its line over the FYI row, which draws it as its error
    line; the entry stays where it was. The page sends the row's signature, so a row that reads otherwise says so."""
    from shiftlead.ui import app as ui

    # the repo read before the press, the tick parked: the end's `n` is a reading's, never None (TD-3350)
    await _registered(agent, repo, tmp_path, monkeypatch)
    heard = await _ops_heard(agent)
    path = str(repo / board.BOARD)
    async with LocalClient() as me:
        mid = await _fyi(me, tmp_path)
        first = await ui.Readings().person_inbox([])
        row = next(e for e in first["entries"] if e["id"] == mid)
        assert row["op_err"] is None and row["sig"]
        gate = AddGate(monkeypatch, board.Refused("the board moved on origin"))
        got = await me.call(
            "board_edit", board=path, action="add", text="Check it", due="2026-10-02", entry=mid,
            op="op-add", wait=0.15, was=row["sig"],
        )  # fmt: skip
        assert got == {"op": "op-add", "state": "running", "started": agent.started_at}
        await gate.reached()
        gate.open()
        end = await _ended(heard, "op-add")
        assert end["state"] == "failed" and end["target"] == f"mail:{mid}" and end["sent"] is False
        assert end["n"] == agent._repos.n[str(repo)], "Put on the board writes the board's repo"
        assert mid in [e["id"] for e in (await me.call("inbox"))["entries"]], "the row stays"
        for _ in range(2):  # the page's read, then a reload's: the home holds the line
            again = await ui.Readings().person_inbox([])
            fyi = next(e for e in again["entries"] if e["id"] == mid)
            err = fyi["op_err"]
            assert err["op"] == "op-add" and err["actor"] == "person" and err["changed"] is False
            assert err["line"] == "Not put on the board: the board moved on origin. Nothing was sent."
            html = _row_html(fyi, "fyi")
            assert 'class="st rowerr" role="alert" data-op="op-add"' in html
            assert "Not put on the board: the board moved on origin. Nothing was sent." in html
            assert f'data-sig="{fyi["sig"]}"' in html
        # a row that reads otherwise than when it was pressed keeps its line, saying so
        moved = {**fyi, "text": "check this Saturday"}
        opsmod.lay_mail([moved], (await me.call("ops", failed=True))["ops"])
        assert moved["op_err"]["line"].endswith("It now reads as above.")


async def test_an_orphaned_answer_is_an_operation_with_its_line_on_the_row(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """A page's answer to an orphaned question names a wait: answered *running* while the board's write is held, and
    the write's refusal is the question's row's error line, the question still open. `ao`'s answer names none, and a
    reply that is no orphaned question's answer opens no operation."""
    from shiftlead.ui import app as ui

    _registry(tmp_path, repo)
    heard = await _ops_heard(agent)
    async with LocalClient() as me:
        q = await _orphan(me, repo, tmp_path, "Which fetcher first?", "TD-149", kind="ask", answers=["this", "that"])
        gate = AddGate(monkeypatch, board.Refused("the board moved on origin"))
        got = await me.call("msg", text="this", kind="reply", reply_to=q, answer=0, op="op-orphan", wait=0.15, was="s")
        assert got["state"] == "running" and got["op"] == "op-orphan"
        await gate.reached()
        (op,) = (await me.call("ops", ids=["op-orphan"]))["ops"]
        assert op["target"] == f"mail:{q}" and op["kind"] == "msg" and op["words"] == "decide"
        gate.open()
        end = await _ended(heard, "op-orphan")
        assert end["state"] == "failed" and end["error"] == "the board moved on origin"
        e = next(e for e in (await me.call("inbox"))["entries"] if e["id"] == q)
        assert e["closed_reason"] is None and e["orphaned"], "the question stays open"
        row = next(e for e in (await ui.Readings().person_inbox([]))["entries"] if e["id"] == q)
        assert row["op_err"]["line"].startswith("Not decided: the board moved on origin. Nothing was sent.")
        assert row["op_err"]["line"].endswith("It now reads as above; press again to answer it."), "it still asks"
        assert row["op_err"]["changed"] is True, "`s` is no row's signature"
        assert "data-orphaned" in _row_html(row, "needs")
        # a reply that is no orphaned question's answer opens none: answered at its end, as before
        w = (await me.call("create", name="w2", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"]))["id"]
        async with LocalClient(caller=w) as s:
            ask = (await s.call("msg", to="person", text="which?", kind="ask"))["entry"]["id"]
        before = set(agent._ops_of())
        got = await me.call("msg", text="that one", kind="reply", reply_to=ask, op="op-plain", wait=0.15)
        assert "entry" in got and "state" not in got and set(agent._ops_of()) == before
        await me.call("kill", id=w)
    assert "msg" in agent_ops.PRESS_RPCS and "inbox_go_with_it" in agent_ops.PRESS_RPCS
