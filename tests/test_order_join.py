"""Work orders joined to the designer that reported on the design (TD-1705), and the `released` mark a member's own drop
of a work order leaves (TD-1706), which the join reads."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc.agent_common import RpcError, _lane
from sessionorc.client import LocalClient
from sessionorc.ledger import lane_matches
from sessionorc.models import ProgressEntry, lane_refs, report_line

pytestmark = pytest.mark.integration


def _e(id: str, pickable: str = "yes", kind: str = "build") -> dict:
    return {"id": id, "title": id, "priority": "medium", "owner": "grinder", "kind": kind, "pickable": pickable}


def test_a_lane_word_matches_by_the_header():
    assert lane_matches(["free-pick"], _e("TD-1")) and not lane_matches(["free-pick"], _e("TD-1", pickable="no"))
    assert not lane_matches(["free-pick"], _e("TD-1", kind="design-first"))
    assert lane_matches(["design-first"], _e("TD-1", kind="design-first"))
    assert not lane_matches(["design-first"], _e("TD-1", kind="design-first", pickable="no"))
    assert not lane_matches(["design-first"], _e("TD-1"))
    for word in ("TD-001", "hunt", ""):
        assert not lane_matches([word], _e("TD-1"))


def test_an_owner_word_narrows_the_lane_and_is_no_reference():
    """TD-227 slice 1: `[free-pick, owner:grinder]` takes an entry owned by grinder or by nobody and
    leaves the anchor's out; the word alone matches nothing; it is never counted as a reference."""
    lane = ["free-pick", "owner:grinder"]
    assert lane_matches(lane, _e("TD-1")) and lane_matches(lane, {**_e("TD-1"), "owner": ""})
    assert not lane_matches(lane, {**_e("TD-1"), "owner": "anchor"})
    assert lane_matches(["free-pick", "owner:anchor", "owner:Grinder"], _e("TD-1"))
    assert lane_matches(["free-pick"], {**_e("TD-1"), "owner": "anchor"}), "no owner word: as it was"
    assert not lane_matches(["owner:grinder"], _e("TD-1"))
    assert lane_refs(["free-pick", "owner:grinder"]) == [] and lane_refs(["TD-001", "owner:x", "design-first"]) == [
        "TD-001"
    ]
    assert report_line({"lane": ["TD-001", "owner:grinder"], "progress": []}) == "0/1 done"
    assert _lane(["free-pick", "Owner:Grinder"]) == ["free-pick", "owner:grinder"]
    assert _lane(["td-7", "owner:grinder", "owner:grinder"]) == ["TD-007", "owner:grinder"]
    for bad in (["owner:grinder"], ["free-pick", "owner:"], ["free-pick", "TD-001", "owner:grinder"]):
        with pytest.raises(RpcError):
            _lane(bad)


async def _finished(agent, person, tmp_path, name: str, lane: list[str], entries: list[dict], **fields) -> str:
    """A supervised, unattended member of `tmp_path`'s repo that declared out of work, and the
    repo's ledger reading holding `entries`."""
    (tmp_path / name).mkdir()
    sid = (
        await person.call(
            "create", name=name, dir=str(tmp_path / name), adapter="shell", argv=["bash", "--norc"],
            unattended=True, supervised=True, lane=lane,
        )
    )["id"]  # fmt: skip
    rec = agent.sessions[sid]
    rec.repo = str(tmp_path)
    rec.out_of_work = {"at": "2026-09-27T20:00:00Z", "why": "nothing pickable"}
    for k, v in fields.items():
        setattr(rec, k, v)
    agent._repos[str(tmp_path)] = {"name": "r", "root": str(tmp_path), "ledger": {"entries": entries}}
    return sid


async def test_parking_the_ticks_lands_a_detached_pass_still_in_flight(agent):
    """TD-858: the case above failed once in a full run, its note unsent, when a promote reading the
    fixture's first tick started landed after the test had set `_promotes`, and put back a reading
    without its live commit. `park_ticks` lets such a pass land first, so what the test sets stands."""
    import asyncio

    landed = []

    async def late() -> None:
        await asyncio.sleep(0.2)  # a reading's thread, slow on a loaded machine
        agent._promotes = {}
        landed.append(True)  # its last step: set only by a pass that ran to its end

    agent._late_task = asyncio.create_task(late())  # beside the first tick's own `_promote_task`
    await park_ticks(agent)
    assert landed == [True] and agent._late_task.done(), "park_ticks returned before the pass landed"
    agent._promotes["repo"] = {"live": "abc"}
    await asyncio.sleep(0)  # nothing is left to land over it
    assert agent._promotes == {"repo": {"live": "abc"}}


async def test_parking_the_ticks_cancels_a_pass_past_its_drain_and_returns(agent, monkeypatch):
    """TD-868: a pass not finished in `PASS_DRAIN` is cancelled, so a hung reading never holds the test;
    the drain is the conftest's, patched short here, and the pass sleeps well past it."""
    import asyncio

    monkeypatch.setitem(park_ticks.__globals__, "PASS_DRAIN", 0.05)
    landed = []

    async def hung() -> None:
        await asyncio.sleep(30)
        landed.append(True)

    agent._hung_task = asyncio.create_task(hung())
    started = asyncio.get_running_loop().time()
    await park_ticks(agent)
    assert asyncio.get_running_loop().time() - started < 5, "park_ticks waited out the pass, not its drain"
    assert agent._hung_task.cancelled() and landed == []


async def _as(caller, method: str, **kw):
    """`method` called as `caller` (a session id), or as the person where it is None."""
    async with LocalClient(caller=caller) as c:
        return await c.call(method, **kw)


def _line(i: str, text: str = "Go", date: str = "2026-11-11") -> dict:
    from sessionorc import workorders

    return workorders.entry({"id": i, "title": i, "decided": {"text": text, "date": date}})


async def _dropped_by_itself(agent, person, tmp_path, name: str, orders: list[dict], ref: str) -> str:
    """A supervised member of `tmp_path`'s repo that claimed `ref`, dropped it itself and declared out of
    work, the repo's reading holding `orders` (its board's decided lines and its red PRs)."""
    sid = await _finished(agent, person, tmp_path, name, ["free-pick"], [_e("TD-001")])
    facts = agent._repos[str(tmp_path)]
    facts.update(
        work_orders={"orders": [o for o in orders if o["id"].startswith("board:")], "at": "2026-09-27T19:00:00Z"},
        prs={"open": []},
        pr_orders={"orders": [o for o in orders if o["id"].startswith("pr:")]},
    )
    await _as(sid, "progress", id=sid, ref=ref, status="claimed")
    await _as(sid, "progress", id=sid, ref=ref, status="dropped", why="the designer's")
    agent.sessions[sid].out_of_work = {"at": "2026-09-27T20:00:00Z", "why": "nothing pickable"}
    return sid


async def test_only_the_members_own_applied_drop_of_a_held_order_writes_a_mark(agent, tmp_path):
    """TD-1706: a person's drop of the member's claim and another session's write no mark, nor a repeat drop, a
    drop of a ledger id, or one of an order the reading does not hold; the member's claim of the order clears
    its mark."""
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _finished(agent, person, tmp_path, "w", ["free-pick"], [_e("TD-001")])
        rec = agent.sessions[sid]
        agent._repos[str(tmp_path)].update(work_orders={"orders": [_line("board:aa")]})
        (tmp_path / "o").mkdir()
        other = (await person.call("create", name="o", dir=str(tmp_path / "o"), adapter="shell", argv=["bash"]))["id"]
        for caller in (None, other):  # the person, then another session
            await _as(sid, "progress", id=sid, ref="board:aa", status="claimed")
            await _as(caller, "progress", id=sid, ref="board:aa", status="dropped", why="x")
            assert not rec.released
        for ref in ("TD-001", "board:bb"):
            await _as(sid, "progress", id=sid, ref=ref, status="claimed")
            await _as(sid, "progress", id=sid, ref=ref, status="dropped", why="x")
            assert not rec.released, ref
        await _as(sid, "progress", id=sid, ref="board:aa", status="claimed")
        await _as(sid, "progress", id=sid, ref="board:aa", status="dropped", why="x")
        assert list(rec.released) == ["board:aa"]
        rec.released = None
        await _as(sid, "progress", id=sid, ref="board:aa", status="dropped", why="again")
        assert not rec.released, "a repeat drop is not applied"
        rec.released = {"board:aa": {"at_drop": None, "told": None}}
        await _as(sid, "progress", id=sid, ref="board:aa", status="claimed")
        assert not rec.released, "claimed again: the mark goes"
        for x in (sid, other):
            await person.call("kill", id=x)


async def test_a_released_mark_goes_with_its_order_and_crosses_a_rename(agent, tmp_path):
    """TD-1706: the tick's pass over every record removes a mark whose order the reading no longer holds, for
    a member at work too; a reading that carries `error`, or none, removes none; `_carry` copies the mark."""
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _dropped_by_itself(agent, person, tmp_path, "w", [_line("board:aa"), _line("pr:7")], "board:aa")
        rec = agent.sessions[sid]
        await _as(sid, "progress", id=sid, ref="TD-001", status="claimed")  # at work
        rec.released["pr:7"] = {"at_drop": None, "told": None}
        facts = agent._repos[str(tmp_path)]
        facts["work_orders"] = {"orders": [], "error": "git failed"}
        facts["pr_orders"] = {"orders": [_line("pr:7")]}
        agent._released_prune(rec)
        assert set(rec.released) == {"board:aa", "pr:7"}, "a failed board reading removes nothing"
        del facts["work_orders"]
        agent._released_prune(rec)
        assert set(rec.released) == {"board:aa", "pr:7"}, "nor does no reading"
        facts["work_orders"] = {"orders": []}
        await agent._keep_running(datetime.now(UTC))
        assert set(rec.released) == {"pr:7"}, "the line closed: its mark goes"
        (tmp_path / "n").mkdir()
        new = (await person.call("create", name="n", dir=str(tmp_path / "n"), adapter="shell", argv=["bash"]))["id"]
        agent._carry(rec, agent.sessions[new])
        assert agent.sessions[new].released == {"pr:7": {"at_drop": None, "told": None}}
        facts["pr_orders"] = {"orders": []}
        agent._released_prune(rec)
        assert rec.released is None
        for x in (sid, new):
            await person.call("kill", id=x)


async def test_a_designs_answer_is_joined_for_its_designer(agent, tmp_path):
    """TD-1705 (design §6 rule 6 *save a design's answer*, TD-1590's ledgerboard case): the person's answer to a
    design's end-of-rounds item — a decided line whose Context is `TD-9 decision (paul)`, TD-9 an open design-
    first entry — is joined on the tick to the designer that reported `done` on TD-9 (`for`). Its successor, not
    the superseded record, is the `for` once the name is restarted."""
    from sessionorc import workorders

    await park_ticks(agent)
    now = datetime.now(UTC)
    text = "End of rounds on TD-9: go, one more round, or hold?"  # the item's words; its Context a field (v3.0)
    line = workorders.entry(
        {
            "id": "board:1a2b3c4d",
            "title": "End",
            "text": text,
            "context": "TD-9 decision (paul)",
            "decided": {"text": "One more round", "date": "2026-11-11"},
        }
    )
    led = [_e("TD-001"), {**_e("TD-9", pickable="no", kind="design-first"), "owner": "designer"}]
    async with LocalClient() as person:
        gri = await _finished(agent, person, tmp_path, "g", ["free-pick", "owner:grinder"], led, team="t")
        des = await _finished(agent, person, tmp_path, "d", ["design-first", "owner:designer"], led, team="t")
        agent.sessions[des].progress = [ProgressEntry(ref="TD-9", status="done", pr=5)]
        agent._repos[str(tmp_path)]["work_orders"] = {"orders": [line]}
        await agent._keep_running(now)
        [got] = agent._repos[str(tmp_path)]["work_orders"]["orders"]
        assert (got["lane"], got["design"], got["owner"], got["for"]) == ("design-first", "TD-9", "designer", des)
        # the name restarted: the new record carries none of the old one's words but `done` is read along the line
        facts = agent._repos[str(tmp_path)]
        new = await _finished(agent, person, tmp_path, "d2", ["design-first", "owner:designer"], led, team="t")
        agent._repos[str(tmp_path)] = facts  # `_finished` writes a fresh reading: the joined one stands
        agent.sessions[des].superseded_by = new
        await agent._keep_running(now + timedelta(minutes=1))
        assert agent._repos[str(tmp_path)]["work_orders"]["orders"][0]["for"] == new
        # no designer to reach any more (its lane is a grinder's): free-pick's again
        agent.sessions[new].lane = ["free-pick"]
        await agent._keep_running(now + timedelta(minutes=2))
        assert "lane" not in agent._repos[str(tmp_path)]["work_orders"]["orders"][0]
        for sid in (gri, des, new):
            await person.call("kill", id=sid)


async def test_a_designs_answer_is_joined_before_either_store_of_a_fresh_board_reading(agent, tmp_path, monkeypatch):
    """TD-1705 (design §6 rule 6 *save a design's answer*): the tick's repo pass and a press's re-read each hand
    back fresh, unjoined orders, and each joins them before it stores them, so no reader sees the routed line as
    free-pick's — and the pass's compare sees an unchanged board as unchanged, with nothing pushed."""
    from sessionorc import hosts, workorders

    await park_ticks(agent)
    text = "End of rounds on TD-9?"  # the item's words; its Context a field (ledgerboard v3.0, TD-1881)
    fresh = {"id": "board:1a2b3c4d", "title": "End", "text": text, "context": "TD-9 decision (paul)"}
    fresh["decided"] = {"text": "Go", "date": "2026-11-11"}
    led = {"entries": [_e("TD-001"), {**_e("TD-9", pickable="no", kind="design-first"), "owner": "designer"}]}
    root = str(tmp_path)
    reg = hosts.default_repos_registry()
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(f"{root}\n")
    pushed: list[dict] = []

    async def broadcast(ev):
        if ev.get("event") == "repos":
            pushed.append(ev)

    def read(todo, prev, *a, **kw):
        wos = {"orders": [workorders.entry(fresh)], "at": "x"}
        return {r: {"name": "r", "root": r, "ledger": led, "boards": {"boards": []}, "work_orders": wos} for r in todo}

    async with LocalClient() as person:
        des = await _finished(
            agent, person, tmp_path, "d", ["design-first", "owner:designer"], led["entries"], team="t"
        )
        agent.sessions[des].progress = [ProgressEntry(ref="TD-9", status="done", pr=5)]
        monkeypatch.setattr(agent, "_broadcast", broadcast)
        monkeypatch.setattr(agent, "_read_repos", read)
        agent._repos_read_at = float("-inf")
        await agent._refresh_repos()
        assert agent._repos[root]["work_orders"]["orders"][0]["for"] == des
        assert len(pushed) == 1
        agent._repos_read_at = float("-inf")
        await agent._refresh_repos()
        assert len(pushed) == 1, "the same board read again is no change once joined"
        await agent._join_orders()
        assert len(pushed) == 1, "the tick's own join over an unchanged reading pushes nothing"
        # a ledger read that failed: the fresh board's orders keep the stored routing, never free-pick's
        good = dict(led)
        led.clear()
        led.update({**good, "error": "unreadable"})
        agent._repos_read_at = float("-inf")
        await agent._refresh_repos()
        kept = {k: agent._repos[root]["work_orders"]["orders"][0].get(k) for k in workorders.ROUTED}
        assert kept == {"lane": "design-first", "design": "TD-9", "owner": "designer", "for": des}
        led.clear()
        led.update(good)

        # a join that raises: logged, and the stored routing carried the same way
        designers = agent._designers

        def boom(*a, **kw):
            raise KeyError("id")

        monkeypatch.setattr(agent, "_designers", boom)
        agent._repos_read_at = float("-inf")
        await agent._refresh_repos()
        assert agent._repos[root]["work_orders"]["orders"][0].get("for") == des
        monkeypatch.setattr(agent, "_designers", designers)
        # a press's re-read stores its orders joined too
        agent._repos[root]["work_orders"] = {"orders": []}
        monkeypatch.setattr(
            agent,
            "_reread_repo",
            lambda r, old, here, live, fetched=None: ({"boards": []}, read([r], {})[r]["work_orders"], None, None),
        )
        await agent._reread_board(root)
        assert agent._repos[root]["work_orders"]["orders"][0]["for"] == des
        await person.call("kill", id=des)


async def test_who_is_a_designer_to_reach(agent, tmp_path):
    """TD-1705 (design §6 rule 6 *save a design's answer*): a supervised member of the repo whose lane holds
    `design-first` is a designer to reach while live; a seat, an extra, another repo's or a sat-out one never is;
    one that ended never counts."""
    await park_ticks(agent)
    led = [_e("TD-001")]
    async with LocalClient() as person:
        gri = await _finished(agent, person, tmp_path, "g", ["free-pick"], led, team="t", out_of_work=None)
        des = await _finished(agent, person, tmp_path, "d", ["design-first"], led, team="t")
        root = str(tmp_path)
        assert [d["id"] for d in agent._designers(root)] == [des]
        rec = agent.sessions[des]
        for k, v in (("seat", {"trigger": "questions"}), ("scale", {"of": "d"}), ("repo", "/elsewhere"),
                     ("closed_for", {"why": "sit_out"}), ("run_only", True), ("supervised", False)):  # fmt: skip
            was = getattr(rec, k)
            setattr(rec, k, v)
            assert agent._designers(root) == [], k
            setattr(rec, k, was)
        rec.state = "closed"  # ended, declared or not: nothing starts a dead designer for work
        assert agent._designers(root) == []
        rec.state = "idle"
        for sid in (gri, des):
            await person.call("kill", id=sid)
