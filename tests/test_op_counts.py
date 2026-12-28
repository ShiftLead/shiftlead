"""An operation's end names the counts its write made, so the re-read after it waits on them (design §4.4 *It is never
behind a press*, TD-3255).

On a test's host agent, the write held at a gate the test opens — never a sleep: a page's press answered *running*
ends carrying `counts`, the readings' counts its write moved; the UI's kept rows, following the home, are held from a
re-read naming them until a build reaches them, while a read naming none is answered at once; a page's orphaned answer,
which moves the person inbox, ends only once the Queue is derived from the `rev` it names."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import park_ticks
from test_board import _orphan, _registered, _registry, repo  # noqa: F401 — `repo` is the fixture
from test_press_ops import Gate, _decide_item, _gated, _ops_heard, _press
from test_press_ops_named import _ended

from sessionorc import agent_inbox, readcount
from sessionorc.client import LocalClient


@pytest.mark.keeps_rows
async def test_a_reread_on_done_waits_for_rows_at_or_past_the_ends_counts(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """The press runs at a gate; its end carries the repo's count as the mark's clearing left it. The keeper, its
    builds held at a gate of their own once the operation has ended, holds the re-read naming the end's counts until a
    build reaches them, draws the row decided, and answers another page's read at once: it has no `pressed` wait."""
    from shiftlead.ui import app as ui
    from shiftlead.ui import rows as rows_mod

    _gated(repo)
    await _registered(agent, repo, tmp_path, monkeypatch)
    await agent._queue_pass(datetime.now(UTC))
    key = (await _decide_item(agent, repo))["key"]
    root = str(repo)
    heard = await _ops_heard(agent)
    rd = ui.Readings()
    builds = asyncio.Event()
    builds.set()

    async def build() -> dict[str, Any]:
        await builds.wait()
        return await rd.rows_build()

    keeper = rows_mod.RowsKeeper(build, client=lambda: _Never())
    assert not hasattr(keeper, "pressed")
    try:
        kept = await keeper.get(wait=10)
        assert kept is not None
        gate = Gate(monkeypatch)
        async with LocalClient() as me:
            got = await me.call("board_edit", **_press(repo, key, op="op-td3255", wait=0.15, was="sig"))
            assert got["state"] == "running"
            await gate.reached()
            builds.clear()  # no build of the keeper's ends until the test says so
            gate.open()
            end = await _ended(heard, "op-td3255")
        assert end["state"] == "done"
        counts = end["counts"]
        assert counts["n"] == {root: agent._repos.n[root]} and counts["rev"] is None and counts["rank"] is None
        assert not readcount.at_or_past(keeper.counts, counts), "the kept rows are from before the write"
        keeper.stir()  # the `op` event's end, which the keeper hears from the home's stream
        reread = asyncio.ensure_future(keeper.get(at=counts, wait=10))
        await asyncio.sleep(0.2)
        assert not reread.done(), "the re-read waits for rows at or past the end's counts"
        other = await asyncio.wait_for(keeper.get(wait=10), 1)  # another page's read: no wait on the end
        assert any(r.get("key") == key for r in other["board"][0]), "what is kept, the row before the write"
        builds.set()
        after = await asyncio.wait_for(reread, 10)
        assert readcount.at_or_past(keeper.counts, counts)
        before = [r for r in other["board"][0] if r.get("key") == key]
        assert len(before) == 1 and before[0]["decided"] is None, "undecided before the write"
        # decided, the board item is closed: the re-read draws it gone, never the undecided row from before
        assert [r for r in after["board"][0] if r.get("key") == key] == []
    finally:
        await keeper.stop()


class _Never:
    """A host agent the keeper never hears from: the test asks its builds itself."""

    async def __aenter__(self):
        raise ConnectionError("no stream in this test")

    async def __aexit__(self, *a):
        return False


async def test_a_pages_orphaned_answer_ends_once_the_queue_holds_its_rev(agent, repo, tmp_path, monkeypatch):  # noqa: F811
    """An orphaned question's answer moves the person inbox; a page's press of it is answered *running*, and its end
    names the inbox `rev` it moved — with the Queue derived from that `rev` before it ends, so a re-read naming it
    waits on no tick of the home's."""
    _registry(tmp_path, repo)
    heard = await _ops_heard(agent)
    started, release = threading.Event(), threading.Event()
    real = agent_inbox.board_mod.add

    def held(*a: Any, **kw: Any) -> Any:
        started.set()
        assert release.wait(30), "the test never opened the gate"
        return real(*a, **kw)

    async with LocalClient() as me:
        q = await _orphan(me, repo, tmp_path, "Which fetcher first?", "TD-149", kind="ask", answers=["this", "that"])
        await agent._queue_pass(datetime.now(UTC))
        rev0 = agent.person_store.rev
        assert agent._queue_counts["rev"] == rev0
        monkeypatch.setattr(agent_inbox.board_mod, "add", held)
        got = await me.call("msg", text="this", kind="reply", reply_to=q, answer=0, op="op-orph-3255", wait=0.15)
        assert got["state"] == "running"
        for _ in range(3000):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        release.set()
        end = await _ended(heard, "op-orph-3255")
    assert end["state"] == "done", end
    assert end["counts"]["rev"] == agent.person_store.rev and end["counts"]["rev"] != rev0
    assert agent._queue_counts["rev"] == end["counts"]["rev"], "the Queue was derived before the end"


async def test_a_new_mapping_of_readings_carries_the_counts_on(agent):
    """Readings assigned as a new mapping start a serial at the clock: it carries on from the old one's, so counts that
    have run past the clock never go back (TD-3217, TD-3355)."""
    agent._repos = {"/r/a": {"name": "a"}}
    agent._repos._serial += 10**9  # counts run past the clock
    was = agent._repos.bump("/r/a")
    agent._repos = {"/r/a": {"name": "a"}}
    assert agent._repos.n["/r/a"] > was


async def test_a_press_mark_cleared_moves_the_repos_count(agent, monkeypatch):
    """The mark is laid over the repo's view, so clearing it moves the repo's count, and the `repos` push carries the
    moved one (TD-3217, TD-3355)."""
    await park_ticks(agent)  # the pass the clear runs yields, and a tick would drop a repo no registry names
    told: list[dict[str, Any]] = []

    async def broadcast(ev: dict[str, Any]) -> None:
        told.append(ev)

    monkeypatch.setattr(agent, "_broadcast", broadcast)
    agent._repos["/r/a"] = {"name": "a"}
    was = agent._repos.n["/r/a"]
    await agent._applying_push("/r/a")
    pushed = [e for e in told if e["event"] == "repos"]
    assert [e["root"] for e in pushed] == ["/r/a"]
    assert pushed[0]["repo"]["n"] == agent._repos.n["/r/a"] > was
