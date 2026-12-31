# ruff: noqa: F811
"""A press sent twice is carried out once (design §4.4, §4.5 screen 12 *After an answer*; TD-3496): the day's file of
presses, a repeat answered from it, the witness recorded once, and a live look's hand-off filed with its decide."""

from __future__ import annotations

import asyncio
import threading

import pytest
import test_board
import test_director_primer as primer
import test_ledger_lift_press as lift
from test_ask_lift import _worker

from sessionorc import agent_inbox, board, presses, witness
from sessionorc.agent import HostAgent
from sessionorc.client import AgentError, LocalClient

pytestmark = pytest.mark.integration


def _restart(agent) -> None:
    """What a new start of the home holds of the presses: the file alone."""
    agent._presses_file = presses.Presses()
    agent._taken = {}
    agent._ops = {}


def test_the_file_keeps_a_day_and_reads_back(tmp_path, monkeypatch):
    kept = presses.Presses(tmp_path / "p.jsonl")
    kept.begin("a", "msg", "mail:m-1", "now")
    kept.done("a", {"x": 1})
    kept.begin("b", "msg", "mail:m-2", "now")
    again = presses.Presses(tmp_path / "p.jsonl")
    assert again.get("a")["result"] == {"x": 1} and "state" not in again.get("b")
    again.drop("a")
    assert presses.Presses(tmp_path / "p.jsonl").get("a") is None
    monkeypatch.setattr(presses, "KEPT", -1.0)
    assert again.get("b") is None


async def test_a_ledger_answer_sent_twice_is_written_once(agent, tmp_path, monkeypatch, forge):
    repo = lift.make_repo(tmp_path, forge)
    root = await lift._home(agent, repo, monkeypatch, [lift._entry(190, gated=False)])
    async with LocalClient() as me:
        kw = {"repo": root, "id": "TD-190", "words": "Keep it", "op": "op-one", "wait": 5}
        first = await me.call("ledger_decide", **kw)
        head = lift.git(repo, "ls-remote", "origin", "main")
        second = await me.call("ledger_decide", **kw)
        _restart(agent)
        third = await me.call("ledger_decide", **kw)
        (told,) = (await me.call("ops", ids=["op-one"]))["ops"]
    assert second == {**first, "repeat": True} == third
    assert told["state"] == "done"
    assert lift.git(repo, "ls-remote", "origin", "main") == head


async def test_a_press_begun_and_never_ended_is_refused_after_a_restart(agent, tmp_path, monkeypatch, forge):
    repo = lift.make_repo(tmp_path, forge)
    root = await lift._home(agent, repo, monkeypatch, [lift._entry(190, gated=False)])
    presses.Presses().begin("op-cut", "ledger_decide", "ledger:repo#TD-190", "now")
    _restart(agent)
    head = lift.git(repo, "ls-remote", "origin", "main")
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="look before you press again"):
            await me.call("ledger_decide", repo=root, id="TD-190", words="Keep it", op="op-cut", wait=5)
        (told,) = (await me.call("ops", ids=["op-cut"]))["ops"]
    assert told["state"] == "failed" and told["sent"] and "restarted" in told["error"]
    assert lift.git(repo, "ls-remote", "origin", "main") == head


async def test_a_refused_press_may_be_sent_again_under_its_id(agent, tmp_path, monkeypatch, forge):
    repo = lift.make_repo(tmp_path, forge)
    root = await lift._home(agent, repo, monkeypatch, [lift._entry(190, gated=False)])
    async with LocalClient() as me:
        with pytest.raises(AgentError):
            await me.call("ledger_decide", repo=root, id="TD-999", words="x", op="op-ref", wait=5)
        assert presses.Presses().get("op-ref") is None
        got = await me.call("ledger_decide", repo=root, id="TD-190", words="Keep it", op="op-ref", wait=5)
    assert got["decided"]


async def test_a_reply_to_a_question_reaches_its_asker_once_and_a_new_reply_again(agent, tmp_path, monkeypatch, forge):
    repo = lift.make_repo(tmp_path, forge)
    async with LocalClient() as me:
        w = await _worker(me, repo)
        async with LocalClient(caller=w) as s:
            q = (await s.call("msg", to="person", kind="ask", text="Which one?"))["entry"]["id"]
        kw = {"text": "this", "kind": "reply", "reply_to": q, "op": "op-mail", "wait": 5}
        first = await me.call("msg", **kw)
        assert await me.call("msg", **kw) == {**first, "repeat": True}
        _restart(agent)
        await me.call("msg", **kw)
        await me.call("msg", **{**kw, "text": "and that", "op": "op-mail-2"})
    got = [e.text for e in agent._graph()[w].inbox if e.kind == "reply"]
    assert got == ["this", "and that"]


async def test_not_clear_sent_twice_is_counted_once_under_its_writer(agent, tmp_path, monkeypatch, forge):
    repo = lift.make_repo(tmp_path, forge)
    async with LocalClient() as me:
        w = await _worker(me, repo)
        async with LocalClient(caller=w) as s:
            q = (await s.call("msg", to="person", kind="ask", text="Which one?"))["entry"]["id"]
        kw = {"msg": q, "op": "op-nc", "wait": 5,
              "witness": {"word": "not-clear", "target": "{kind} {repo}:" + q + " {writer}"}}  # fmt: skip
        await me.call("inbox_not_clear", **kw)
        await me.call("inbox_not_clear", **kw)
        _restart(agent)
        await me.call("inbox_not_clear", **kw)
    await lift.park_ticks(agent)
    texts = [r["text"] for r in witness.records() if r["text"].startswith("not-clear ")]
    assert len(texts) == 1 and texts[0].endswith(f":{q} w"), texts


async def test_a_board_decide_and_a_filled_reply_write_once_and_hand_on_once(agent, tmp_path, monkeypatch, forge):
    repo = test_board.make_repo(tmp_path, forge)
    test_board._gated(repo)
    await test_board._registered(agent, repo, tmp_path, monkeypatch)
    item = next(
        it for b in agent._repos[str(repo)]["boards"]["boards"] for it in b["items"] if it.get("kind") == "decide"
    )
    from sessionorc import board

    path = str(repo / board.BOARD)
    filed: list[dict] = []

    async def entry_add(**kw):
        filed.append(kw)
        return {"id": "m-handed", "to": "techlead@x"}

    monkeypatch.setattr(agent, "rpc_entry_add", entry_add)
    hand = {"head": "Which window?", "type": "debt", "teams": [{"team": "a", "seat": "techlead@x", "name": "techlead"}]}
    base = {"board": path, "key": item["key"], "text": item["text"]}
    async with LocalClient() as me:
        # a decide that fails files nothing
        with pytest.raises(AgentError):
            await me.call("board_edit", **base, action="decide", answer="Nope", answers=["Keep it"], hand=hand)
        # a Reply that decides nothing files nothing
        await me.call("board_reply", **base, reply="a word", hand=hand, op="op-r", wait=5)
        await me.call("board_reply", **base, reply="a word", hand=hand, op="op-r", wait=5)
        assert not filed
        kw = {**base, "action": "decide", "answer": "Keep it", "answers": ["Keep it", "Lift it"], "op": "op-d"}
        first = await me.call("board_edit", **kw, wait=5, hand=hand)
        again = await me.call("board_edit", **kw, wait=5, hand=hand)
    assert first["handed"] == {"ok": True, "words": "handed to techlead · m-handed"}
    assert again == {**first, "repeat": True}
    assert len(filed) == 1 and filed[0]["text"] == "Which window? — Keep it"
    assert filed[0]["key"] == f"{repo.name}:{item['key']}"
    assert test_board.origin_item(repo, item["key"].split(":")[-1]).replies.__len__() == 1


async def test_one_id_sent_again_while_it_runs_and_after_it_failed_writes_once(agent, tmp_path, monkeypatch, forge):
    repo = lift.make_repo(tmp_path, forge)
    root = await lift._home(agent, repo, monkeypatch, [lift._entry(190, gated=False)])
    kw = {"repo": root, "id": "TD-190", "words": "Keep it", "op": "op-run", "wait": 30}
    async with LocalClient() as me, LocalClient() as other:
        first, second = await asyncio.gather(me.call("ledger_decide", **kw), other.call("ledger_decide", **kw))
    assert first["decided"] == second["decided"] and [first.get("repeat"), second.get("repeat")].count(True) == 1
    calls = []

    async def breaks(**params):
        calls.append(params)
        raise RuntimeError("the disk gave out")

    monkeypatch.setattr(agent, "rpc_ledger_decide", breaks)
    async with LocalClient() as me:
        for _ in range(2):
            with pytest.raises(AgentError):
                await me.call("ledger_decide", **{**kw, "op": "op-bad"})
            _restart(agent)
    assert len(calls) == 1


@pytest.mark.parametrize("bad", [-1, 31, 2.5, True, "5"])
async def test_an_undo_wait_outside_its_bounds_is_refused(agent, bad):
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="answer_undo"):
            await me.call("set_settings", person={"answer_undo": bad})
        await me.call("set_settings", person={"answer_undo": 0})


async def test_typed_words_that_fill_a_form_sent_twice_decide_once(agent, tmp_path, monkeypatch, forge):
    repo = test_board.make_repo(tmp_path, forge)
    test_board.push_board(repo, test_board.BOARD_TEXT + f"- [ ] {test_board.LOOK}\n", "asked")
    await test_board._registered(agent, repo, tmp_path, monkeypatch)
    from sessionorc import board

    item = next(
        it for b in agent._repos[str(repo)]["boards"]["boards"] for it in b["items"] if "keys" in it.get("text", "")
    )
    filed: list[dict] = []

    async def entry_add(**kw):
        filed.append(kw)
        return {"id": "m-handed", "to": "techlead@x"}

    monkeypatch.setattr(agent, "rpc_entry_add", entry_add)
    hand = {"head": "The keys", "type": "debt", "teams": [{"team": "a", "seat": "techlead@x", "name": "techlead"}]}
    kw = {"board": str(repo / board.BOARD), "text": test_board.LOOK, "key": item["key"],
          "reply": "Not right: the ring is amber", "hand": hand, "op": "op-form", "wait": 5}  # fmt: skip
    async with LocalClient() as me:
        first = await me.call("board_reply", **kw)
        head = test_board.git(repo, "ls-remote", "origin", "main")
        second = await me.call("board_reply", **kw)
        _restart(agent)
        third = await me.call("board_reply", **kw)
    assert first["decided"] == "Not right: the ring is amber"
    assert second == {**first, "repeat": True} == third
    assert test_board.git(repo, "ls-remote", "origin", "main") == head and len(filed) == 1


async def test_not_clear_on_a_question_a_director_passed_up_is_counted_under_its_writer(
    agent, tmp_path, monkeypatch, forge
):
    await lift.park_ticks(agent)
    async with LocalClient() as me:
        w = await primer._make(me, tmp_path, "w", team="ao-grind")
        tl = await primer._make(me, tmp_path, "tl", team="ao-grind")
        d = await primer._make(me, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, kind="ask", text="Which one?"))["entry"]["id"]
            await tc.call("pass_up", id=q, recommend="this one")
            await dc.call("pass_up", id=q, recommend="Go — I send it", question="Which one should go first?")
        (up,) = [e for e in agent.person_inbox if e.kind == "ask"]
        kw = {"msg": up.id, "op": "op-up", "wait": 5,
              "witness": {"word": "not-clear", "target": "{kind} {repo}:" + up.id + " {writer}"}}  # fmt: skip
        first = await me.call("inbox_not_clear", **kw)
        assert await me.call("inbox_not_clear", **kw) == {**first, "repeat": True}
    texts = [r["text"] for r in witness.records() if r["text"].startswith("not-clear ")]
    assert len(texts) == 1 and texts[0].endswith(f":{up.id} director"), texts


class _Link:
    """The node's link to the home, in process: a forwarded call run by the home's `_forwarded`, as a frame would."""

    def __init__(self, home) -> None:
        self.home = home

    async def request(self, method, timeout=None, **params):
        assert method == "forward"
        return await self.home._forwarded("laptop", params)

    async def notify(self, method, **params):
        pass


async def test_a_press_a_node_forwards_is_asked_after_at_the_home(agent, tmp_path, monkeypatch, forge):
    """From a node's page an answer whose write outlasts the page's wait is answered *running* with the home's start
    time; the page asks its node, which holds neither the operation nor the home's file of presses, and asks the home
    (§4.4 *A press sent twice is carried out once*, *On a node's page*). Without that the page reads a start time that
    moved and draws an answer that landed as failed, or one that arrived as *it did not reach shiftlead*."""
    repo = lift.make_repo(tmp_path, forge)
    test_board._registry(tmp_path, repo)
    (tmp_path / "home" / "hosts.yml").write_text(
        f"local:\n  repos_registry: {tmp_path / 'home' / 'repos.txt'}\nnodes:\n  laptop: {{}}\n"
    )
    node = HostAgent(tmux=agent.tmux)
    node.mode, node.host, node.home, node.started_at = "node", "laptop", agent.host, "the node's own start"
    node.home_link = {"up": True, "since": None, "why": "linked"}
    node._home_mux = _Link(agent)
    node._presses_file = presses.Presses(tmp_path / "node-presses.jsonl")

    async def at_the_node(method, **params):
        return await node._dispatch_inner({"id": 1, "method": method, "params": params})

    started, release, add = threading.Event(), threading.Event(), board.add

    def slow(*a, **kw):
        started.set()
        assert release.wait(30)
        return add(*a, **kw)

    monkeypatch.setattr(agent_inbox.board_mod, "add", slow)
    async with LocalClient() as me:
        q = await test_board._orphan(me, repo, tmp_path, "Which one?", "TD-149", kind="ask", answers=["this"])
    kw = {"text": "this", "kind": "reply", "reply_to": q, "answer": 0, "op": "op-node", "wait": 0.15}
    running = (await at_the_node("msg", **kw))["result"]
    assert running == {"op": "op-node", "state": "running", "started": agent.started_at}
    asked = (await at_the_node("ops", ids=["op-node"]))["result"]
    assert asked["started"] == agent.started_at and [o["state"] for o in asked["ops"]] == ["running"]
    node.home_link = {"up": False, "since": None, "why": "down"}
    refused = await at_the_node("ops", ids=["op-node"])
    assert "unreachable" in refused["error"], "left out, the id would read as ended"
    node.home_link = {"up": True, "since": None, "why": "linked"}
    release.set()
    for _ in range(600):
        (op,) = (await at_the_node("ops", ids=["op-node"]))["result"]["ops"]
        if op["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert op["state"] == "done", op
    # a load after a home's restart: the file alone, still the home's to answer from
    _restart(agent)
    (told,) = (await at_the_node("ops", ids=["op-node"]))["result"]["ops"]
    assert told["state"] == "done"
    # one the node holds is its own to say, the link down or not
    node._presses_file.begin("op-own", "close", "session:ao-x", "now")
    node.home_link = {"up": False, "since": None, "why": "down"}
    own = (await at_the_node("ops", ids=["op-own"]))["result"]
    assert own["started"] == node.started_at and [o["id"] for o in own["ops"]] == ["op-own"]
