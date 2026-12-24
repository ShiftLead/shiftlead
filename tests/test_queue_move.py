"""TD-3580, design §4.4 *What a build costs, and what is not kept*: the Queue's pass is one reading; a move's
`queue` event goes before its `repos` event, and the tick derives it no second time; `q` moves when the reading
does."""

from __future__ import annotations

import copy
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import park_ticks
from test_queue import NOW, _entry, _repo, archives
from test_rows_indexes import _line

from sessionorc import queue
from sessionorc.agent_mail import handed_list
from sessionorc.client import LocalClient


def _held_repo(tmp_path):
    """A repo of held entries, with board lines that name them: each row reads the lines."""
    held = [_entry(n, f"held {n}", Priority="High", Blocked_by="decision (paul)") for n in range(1, 7)]
    root, r = _repo(tmp_path, "r", held)
    items = [_line(f"0000000{i}", f"TD-00{i}") for i in range(1, 5)]
    board = {"label": "r", "board": f"{root}/docs/user_attention.md", "root": root, "items": items, "carried": [],
             "people": ["paul"], "delegates": [], "swept": {}}  # fmt: skip
    r["boards"] = {"boards": [board]}
    return root, r


async def test_the_pass_reads_each_board_line_once_and_gives_the_same_reading(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    root, r = _held_repo(tmp_path)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    seen: Counter = Counter()
    real = queue._read_line_named

    def counted(ln, refs_open):
        seen[ln["key"]] += 1
        return real(ln, refs_open)

    monkeypatch.setattr(queue, "_read_line_named", counted)
    await agent._queue_pass(NOW)
    assert len(seen) == 4 and set(seen.values()) == {1}, seen
    seen.clear()
    plain = queue.reading(
        dict(agent._repos), list(agent._graph().values()), NOW, doing={}, questions=list(agent.person_inbox),
        archived=agent._archived, host=agent.host, handed=handed_list(agent._graph()),
    )  # fmt: skip
    assert max(seen.values()) > 1, "outside one reading each row reads the lines again: the count above says something"
    assert plain == agent._queue_read


async def _moved_home(agent, tmp_path, monkeypatch):
    """A home whose roster is one repo, read once, and whose next reading of it is `moved`'s; the events told."""
    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", [_entry(1, "x", Priority="Low")])
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "repos.txt").write_text(f"{root}\n")
    (home / "hosts.yml").write_text(f"local:\n  repos_registry: {home / 'repos.txt'}\n")
    now = {"reading": r}

    def read(todo, prev, full, roots, live, ledgers, boards, keys, emit, side):
        side["archived"].update(archives({root: now["reading"]}))
        return {root: copy.deepcopy(now["reading"])}

    monkeypatch.setattr(agent, "_read_repos", read)
    told: list[dict[str, Any]] = []

    async def broadcast(ev: dict[str, Any]) -> None:
        if ev.get("event") in ("repos", "queue"):
            told.append(ev)

    monkeypatch.setattr(agent, "_broadcast", broadcast)

    async def refresh() -> None:
        agent._repos_read_at = float("-inf")
        await agent._refresh_repos()

    await refresh()

    def move() -> None:
        now["reading"] = _repo(tmp_path / "moved", "r", [_entry(1, "x", Priority="Low"), _entry(2, "y")])[1]
        now["reading"]["root"] = root
        told.clear()

    return root, told, refresh, move


async def test_a_moved_repo_tells_its_queue_first_and_the_tick_runs_no_second_pass(agent, tmp_path, monkeypatch):
    root, told, refresh, move = await _moved_home(agent, tmp_path, monkeypatch)
    move()
    await refresh()
    assert [e["event"] for e in told] == ["queue", "repos"]
    assert told[0]["counts"]["n"] == {root: agent._repos.n[root]}
    assert {c["id"] for c in (await agent.rpc_queue())["cards"]} == {"r#TD-001", "r#TD-002"}  # the moved reading's
    passes: list[datetime] = []

    async def pass_(now: datetime) -> None:
        passes.append(now)

    monkeypatch.setattr(agent, "_queue_pass", pass_)
    await agent._due_queue(datetime.now(UTC))
    assert passes == []
    await refresh()  # nothing changed or went: no pass, no event
    assert passes == [] and len(told) == 2


@pytest.mark.parametrize("where", ["in the derivation", "out of the pass", "held back"])
async def test_the_repos_event_goes_out_where_the_pass_fails(agent, tmp_path, monkeypatch, where):
    root, told, refresh, move = await _moved_home(agent, tmp_path, monkeypatch)
    move()

    def raises(*a, **k):
        raise RuntimeError("no Queue")

    async def pass_raises(now: datetime) -> None:
        raise RuntimeError("no Queue")

    if where == "in the derivation":
        monkeypatch.setattr(queue, "reading", raises)
    elif where == "out of the pass":
        monkeypatch.setattr(agent, "_queue_pass", pass_raises)
    else:  # no archive yet: the last cards are kept, and the reading names no counts
        read = agent._read_repos

        def no_archive(*args):
            got = read(*args)
            args[-1]["archived"].clear()
            agent._archived.clear()
            return got

        monkeypatch.setattr(agent, "_read_repos", no_archive)
    await refresh()
    assert [e["event"] for e in told if e["event"] == "repos"] == ["repos"]
    assert told[-1]["repo"]["ledger"]["entries"][-1]["id"] == "TD-002"


async def test_q_moves_with_the_reading_alone_and_is_in_no_presss_answer(agent, tmp_path):
    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", [_entry(1, "x", Priority="Low")])
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    await agent._queue_pass(NOW)
    q = (await agent.rpc_queue())["counts"]["q"]
    await agent._queue_pass(NOW + timedelta(seconds=10))  # nothing but `at`
    assert (await agent.rpc_queue())["counts"]["q"] == q
    agent._repos[root] = dict(r)  # its count moves, and the reading is the same
    await agent._queue_pass(NOW + timedelta(seconds=20))
    assert (await agent.rpc_queue())["counts"]["q"] == q
    agent._repos[root] = _repo(tmp_path / "moved", "r", [_entry(1, "another title", Priority="Low")])[1]
    await agent._queue_pass(NOW + timedelta(seconds=30))
    assert (await agent.rpc_queue())["counts"]["q"] > q
    # a press's answer: the call's counts and the operation's
    assert "q" not in agent._counts() and "q" not in agent._op_moved({"_c0": agent._counts()})
    async with LocalClient() as me:
        assert "q" in (await me.call("queue"))["counts"]
