"""TD-769 slice 3, design §4.4 *The Queue*: *The rank file*, *A move lands*, and §4.7 `ao rank`: a move is an
intent kept at the home and re-derived at the flush against the cards as they are then, its lines landed on
each repo's rank file by the board's road, one PR per repo per kind; joins and prunes found and flushed; the
move the person's and an interactive session's alone."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import pinned_script
from test_queue import archives

from sessionorc import board, ledger, queue, rank
from sessionorc import ledgerboard as lb
from sessionorc.agent_common import RpcError
from sessionorc.models import ProgressEntry, Session

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)


def _entry(n: int, title: str, **fields: str) -> str:
    head = "".join(f"**{k.replace('_', ' ').capitalize()}:** {v}\n" for k, v in fields.items())
    return f"## TD-{n:03d}: {title}\n\n{head}\n"


def _repo(tmp: Path, name: str, entries: list[str], archive: list[str] = (), lines: str | None = None):
    root = tmp / name
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "technical_debt.md").write_text("# Technical Debt\n\n" + "".join(entries), encoding="utf-8")
    (root / "docs" / "technical_debt_archive.md").write_text("# Archive\n\n" + "".join(archive), encoding="utf-8")
    if lines is not None:
        (root / "docs" / "technical_debt_rank.yml").write_text(lines, encoding="utf-8")
    led = ledger.reading(root, NOW, with_history=False)
    return str(root), {"name": name, "root": str(root), "remote": f"git@github.com:o/{name}.git", "ledger": led,
                       "prs": {"open": []}}  # fmt: skip


def _rec(rid: str, repo: str, *refs: str, unattended: bool = True) -> Session:
    s = Session(id=rid, name=rid, kind="interactive", adapter="shell", dir=repo, repo=repo, state="working")  # type: ignore[arg-type]
    s.progress = [ProgressEntry(ref=r, at=(NOW - timedelta(hours=1)).isoformat()) for r in refs]
    s.unattended = unattended
    return s


def _cards(repos: dict[str, dict[str, Any]], records: list[Session] = ()) -> list[dict[str, Any]]:
    return queue.reading(repos, list(records), NOW, archived=archives(repos))["cards"]


def _ups(cards: list[dict[str, Any]], keys: dict[str, str] | None = None) -> list[str]:
    return [c["id"] for c in rank.order(cards, keys) if c["group"] == "up_next"]


PRIORITIES = ((1, "High"), (2, "High"), (3, "Medium"), (4, "Low"), (5, "Low"))
FIVE = [_entry(n, f"entry {n}", Priority=p) for n, p in PRIORITIES]


def test_a_move_is_an_intent_between_two_adjacent_up_next_cards(tmp_path):
    root, r = _repo(tmp_path, "r", FIVE)
    cards = _cards({root: r})
    assert _ups(cards) == ["r#TD-001", "r#TD-002", "r#TD-003", "r#TD-004", "r#TD-005"]
    it = rank.intent(cards, ["r#TD-005"], "r#TD-001", "r#TD-002", "person", NOW.isoformat(), scope="r")
    assert it["ids"] == ["r#TD-005"] and it["prev"] == "r#TD-001" and it["next"] == "r#TD-002"
    assert it["prevs"] == [] and it["nexts"] == ["r#TD-003", "r#TD-004"]
    card, key = rank.derive(it, cards, keys := {})
    assert card["id"] == "r#TD-005"
    assert lb.key_order(cards[0]["key"]) < lb.key_order(key) < lb.key_order(cards[1]["key"])
    assert _ups(cards, keys) == ["r#TD-001", "r#TD-005", "r#TD-002", "r#TD-003", "r#TD-004"]
    assert rank.place(cards, "r#TD-005", keys) == 2
    # the top: no prev, the first Up next card next
    top = rank.intent(cards, ["r#TD-004"], None, "r#TD-001", "person", NOW.isoformat(), scope="r")
    rank.derive(top, cards, keys)
    assert _ups(cards, keys)[0] == "r#TD-004"


def test_a_move_that_leaves_the_card_where_it_is_lands_nothing_and_the_refusals(tmp_path):
    root, r = _repo(tmp_path, "r", [*FIVE, _entry(6, "after 5", Priority="Low", Blocked_by="TD-005")])
    cards = _cards({root: r}, [_rec("w", root, "TD-001")])
    at = NOW.isoformat()
    assert rank.intent(cards, ["r#TD-003"], "r#TD-002", "r#TD-004", "person", at, scope="r") is None
    for ids, prev, nxt, why in (
        (["r#TD-099"], None, None, "not on an open card"),
        (["r#TD-001"], None, "r#TD-002", "In progress, which does not move"),
        (["r#TD-003", "r#TD-004"], None, None, "not one card's"),
        (["r#TD-005"], "r#TD-006", None, "on the moved card itself"),
        (["r#TD-004"], "r#TD-001", "r#TD-002", "not in Up next"),
        (["r#TD-004"], "r#TD-002", "r#TD-001", "not in Up next"),
    ):
        with pytest.raises(rank.Refused, match=why):
            rank.intent(cards, ids, prev, nxt, "person", at, scope="r")
    # every open member of the moved card gets the one key
    it = rank.intent(cards, ["r#TD-006"], None, "r#TD-002", "person", at, scope="r")
    assert sorted(it["ids"]) == ["r#TD-005", "r#TD-006"]


def test_an_intent_is_re_derived_after_its_neighbour_archives(tmp_path):
    root, r = _repo(tmp_path, "r", FIVE)
    cards = _cards({root: r})
    it = rank.intent(cards, ["r#TD-005"], "r#TD-002", "r#TD-003", "person", NOW.isoformat(), scope="r")
    # TD-002 and TD-003 archive before the flush: the nearest surviving card the intent remembers stands in
    root, r = _repo(tmp_path, "r", [FIVE[0], FIVE[3], FIVE[4]],
                    archive=[_entry(2, "e", Resolved="2026-10-16"), _entry(3, "x", Resolved="2026-10-16")])  # fmt: skip
    later = _cards({root: r})
    card, key = rank.derive(it, later, keys := {})
    assert _ups(later, keys) == ["r#TD-001", "r#TD-005", "r#TD-004"]
    # every member archived: nothing to land
    root, r = _repo(tmp_path, "r", FIVE[:4], archive=[_entry(5, "entry 5", Resolved="2026-10-16")])
    assert rank.derive(it, _cards({root: r}), {}) is None


def test_a_lined_card_keeps_its_place_through_a_priority_edit_and_joins_and_prunes(tmp_path):
    root, r = _repo(tmp_path, "r", FIVE, lines="# rank\nTD-005: 0|5\n")
    cards = _cards({root: r})
    assert _ups(cards)[0] == "r#TD-005"
    root, r = _repo(tmp_path, "r", [*FIVE[:4], _entry(5, "entry 5", Priority="High")], lines="# rank\nTD-005: 0|5\n")
    assert _ups(_cards({root: r}))[0] == "r#TD-005"  # its line, not its Priority
    # a build filed later under the lined card has no line: a join gives it the card's key
    root, r = _repo(
        tmp_path, "r", [*FIVE, _entry(7, "a later build", Priority="Low", Blocked_by="TD-005")], lines="TD-005: 0|5\n"
    )
    cards = _cards({root: r})
    assert rank.joins(cards) == {"r#TD-007": "0|5"}
    # a line whose whole card is archived goes; an archived row of an open card keeps its line
    done = [_entry(9, "done", Resolved="2026-10-16"), _entry(8, "d", Resolved="2026-10-16")]
    root, r = _repo(tmp_path, "r", [FIVE[0], _entry(2, "after 9", Priority="High", Blocked_by="TD-009")], archive=done)
    cards = _cards({root: r})
    assert rank.prunes(cards, {"r": ["TD-009", "TD-008"]}) == {"r#TD-008": None}


def test_two_cards_of_one_key_refuse_a_key_between_them(tmp_path):
    root, r = _repo(tmp_path, "r", FIVE, lines="TD-001: 0|5\nTD-002: 0|5\n")
    cards = _cards({root: r})
    it = rank.intent(cards, ["r#TD-005"], "r#TD-001", "r#TD-002", "person", NOW.isoformat(), scope="r")
    with pytest.raises(rank.Refused, match="no key fits"):
        rank.derive(it, cards, {})


def test_a_cross_repo_card_is_split_into_one_set_of_lines_per_repo():
    assert rank.by_repo({"a#TD-001": "0|5", "b#TD-002": "0|5", "a#TD-003": None}) == {
        "a": {"TD-001": "0|5", "TD-003": None},
        "b": {"TD-002": "0|5"},
    }
    assert rank.changed("TD-001: 0|5\n", {"TD-001": "0|5", "TD-002": "1", "TD-003": None}) == {"TD-002": "1"}


# -- the landing: the board's road ---------------------------------------------------------------------------


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, forge) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "docs" / "technical_debt.md").write_text("# Technical Debt\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    return root


def test_a_rank_flush_lands_its_lines_as_one_pr_and_a_second_on_the_new_head(repo):
    rel = "docs/technical_debt_rank.yml"
    got = board.land_rank(repo, rel, {"TD-005": "0|5"}, lb.queue_subject("shiftlead", "rank", ["TD-005"]))
    assert got["pr"] == 1
    git(repo, "fetch", "-q", "origin")
    assert git(repo, "log", "-1", "--format=%s", "origin/main") == "queue: rank TD-005 (shiftlead) (#1)"
    assert git(repo, "show", "--name-only", "--format=", "origin/main") == rel
    assert lb.rank(git(repo, "show", f"origin/main:{rel}"))[0] == {"TD-005": "0|5"}
    assert not (repo / rel).exists()  # the checkout is never written
    # a second flush on a line of its own; then one that changes nothing lands nothing
    board.land_rank(repo, rel, {"TD-007": "0|7", "TD-005": None}, "queue: rank TD-007 (shiftlead)")
    git(repo, "fetch", "-q", "origin")
    assert lb.rank(git(repo, "show", f"origin/main:{rel}"))[0] == {"TD-007": "0|7"}
    assert board.land_rank(repo, rel, {"TD-007": "0|7"}, "queue: rank TD-007 (shiftlead)") is None


# -- the home ------------------------------------------------------------------------------------------------


async def test_rank_move_is_the_persons_and_an_interactive_sessions(agent, tmp_path):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", FIVE)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    agent.sessions["ao-w"] = Session(id="ao-w", name="w", kind="agent", adapter="claude-code", dir="", unattended=True)
    agent.sessions["ao-i"] = Session(id="ao-i", name="i", kind="agent", adapter="claude-code", dir="", unattended=False)
    with pytest.raises(RpcError, match="ao-w is unattended, and the rank is the person's"):
        await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", caller="ao-w")
    with pytest.raises(RpcError, match="ao-gone is not a session this home holds"):
        await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", caller="ao-gone")
    assert agent.rank_store.load()["intents"] == []
    with pytest.raises(RpcError, match="a move names the repo it is made in"):
        await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", caller="ao-i")
    got = await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", scope="r", caller="ao-i")
    assert got["moved"] and got["card"] == "r#TD-005" and got["place"] == 1
    assert agent.rank_store.load()["intents"][0]["by"] == "ao-i"
    # applied on the reading at once, marked pending
    q = await agent.rpc_queue()
    assert [c["id"] for c in q["cards"]][0] == "r#TD-005" and q["cards"][0]["pending"] and q["cards"][0]["place"] == 1
    again = await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", scope="r")  # where it is
    assert not again["moved"] and len(agent.rank_store.load()["intents"]) == 1


async def test_the_flush_lands_per_repo_and_a_failed_pr_keeps_its_intent(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    a, ra = _repo(tmp_path, "a", FIVE)
    b, rb = _repo(tmp_path, "b", [_entry(9, "names a", Priority="Low", Blocked_by="a#TD-004")])
    agent._repos = {a: ra, b: rb}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    await agent.rpc_rank_move(ids=["b#TD-009"], prev=None, next="a#TD-001", scope="a")
    landed: list[tuple[str, dict, str]] = []

    def land(root, rel, lines, msg):
        if Path(root).name == "b":
            raise board.Refused("the forge refused it")
        landed.append((Path(root).name, dict(lines), msg))
        return {"pr": 7, "commit": "x", "message": msg}

    monkeypatch.setattr(board, "land_rank", land)
    cards = list(agent._queue["cards"])
    agent._rank_flush(cards, agent._rank_repos())
    assert landed == [] and len(agent.rank_store.load()["intents"]) == 1  # within RANK_FLUSH of the move: kept
    _age(agent)
    agent._rank_flush(cards, agent._rank_repos())
    assert [(n, m) for n, _, m in landed] == [("a", "queue: rank TD-004 (shiftlead)")]
    state = agent.rank_store.load()
    assert len(state["intents"]) == 1 and "the forge refused it" in state["not_landed"]["a#TD-004"]
    assert time.time() - state["moved_at"] < 5  # retried RANK_FLUSH on, not on the next tick
    assert (await agent.rpc_queue())["cards"][0]["not_landed"]
    # the next flush lands it, and the intent goes; its key stands in until the reading shows it
    called: set[str] = set()
    monkeypatch.setattr(board, "land_rank", lambda root, rel, lines, msg: called.add(str(root)) or {"pr": 8})
    _age(agent)
    got = agent._rank_flush(cards, agent._rank_repos())
    assert got and got == called, "the roots it landed in, for the re-read (TD-1508)"
    state = agent.rank_store.load()
    assert state["intents"] == [] and state["not_landed"] == {} and state["moved_at"] is None
    assert list(state["landed"]) == ["a#TD-004"]
    q = await agent.rpc_queue()
    assert q["cards"][0]["id"] == "a#TD-004" and "pending" not in q["cards"][0]
    # the checkout pulls the landed lines: the reading shows the key, and the stand-in goes
    key = state["landed"]["a#TD-004"]["key"]
    for v in agent._queue["cards"]:
        if v["id"] == "a#TD-004":
            v["key"] = key
    await agent._rank_pass(NOW)
    assert agent.rank_store.load()["landed"] == {}


def _age(agent) -> None:
    state = agent.rank_store.load()
    state["moved_at"] = float(state["moved_at"] or time.time()) - rank.RANK_FLUSH - 1
    agent.rank_store.save(state)


async def test_a_repo_whose_reading_is_empty_or_unknown_ids_are_never_pruned(agent, tmp_path):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", FIVE, archive=[_entry(9, "done", Resolved="2026-10-16")],
                    lines="TD-009: 0|1\nTD-077: 0|2\n")  # fmt: skip
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    assert agent._rank_lined(agent._rank_repos()) == {"r": ["TD-009"]}  # TD-077: in neither file
    agent._repos = {root: {**r, "ledger": {**r["ledger"], "entries": []}}}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    assert agent._rank_lined(agent._rank_repos()) == {}


async def test_a_flush_is_due_rank_flush_after_the_last_move(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", FIVE)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    flushed: list[int] = []
    monkeypatch.setattr(agent, "_rank_flush", lambda cards, repos, *_: flushed.append(len(cards)))
    await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", scope="r")
    await agent._rank_pass(NOW)
    assert flushed == []  # within RANK_FLUSH of the move
    state = agent.rank_store.load()
    state["moved_at"] -= rank.RANK_FLUSH + 1
    agent.rank_store.save(state)
    await agent._rank_pass(NOW)
    await agent._rank_task
    assert flushed == [5]


# TD-788: the joins of a flush, their timer and guard, the landed key's expiry, and the queue event


def _join_and_prune(tmp_path) -> tuple[str, dict[str, Any]]:
    """A lined card with a later build unlined (a join: TD-006) and a line whose card is all archived (TD-009)."""
    return _repo(tmp_path, "r", [*FIVE, _entry(6, "a later build", Priority="Low", Blocked_by="TD-001")],
                 archive=[_entry(9, "done", Resolved="2026-10-16")], lines="TD-001: 0|1\nTD-009: 0|2\n")  # fmt: skip


def _age_found(agent) -> None:
    state = agent.rank_store.load()
    state["found_at"] = float(state["found_at"]) - rank.RANK_FLUSH - 1
    agent.rank_store.save(state)


async def test_a_join_lands_rank_flush_after_it_is_found_and_takes_the_done_line_with_it(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _join_and_prune(tmp_path)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    landed: list[tuple[str, dict, str]] = []
    monkeypatch.setattr(
        board, "land_rank", lambda root, rel, lines, msg: landed.append((rel, dict(lines), msg)) or {"pr": 3}
    )
    await agent._rank_pass(NOW)
    state = agent.rank_store.load()
    assert state["found_at"] is not None and agent._rank_task is None and landed == []  # found: not due yet
    _age_found(agent)
    await agent._rank_pass(NOW)
    await agent._rank_task
    assert [(lines, msg) for _, lines, msg in landed] == [
        ({"TD-006": "0|1", "TD-009": None}, lb.queue_subject(rank.TOOL, "join", ["TD-006"])),
    ]
    assert {rel for rel, _, _ in landed} == {"docs/technical_debt_rank.yml"}
    state = agent.rank_store.load()
    assert state["found_at"] is None and state["flushed"] == [["r#TD-006", "0|1"]]
    # the checkout has not pulled the lines yet: the same join is found, and nothing is started
    agent._rank_task = None
    await agent._rank_pass(NOW)
    assert agent.rank_store.load()["found_at"] is None and agent._rank_task is None


@pytest.mark.parametrize(("asked", "again"), [(False, False), (None, True)], ids=["another's", "not asked"])
async def test_a_join_that_is_another_homes_is_not_found_again_and_one_not_asked_is(
    agent, tmp_path, monkeypatch, asked, again
):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _join_and_prune(tmp_path)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    await agent._queue_pass(NOW)
    landed: list[str] = []
    monkeypatch.setattr(board, "land_rank", lambda *a: landed.append(a[3]) or {"pr": 4})

    async def ask(_root):
        return asked

    monkeypatch.setattr(agent, "_does_shared_work", ask)
    await agent._rank_pass(NOW)
    _age_found(agent)
    await agent._rank_pass(NOW)
    await agent._rank_task
    assert landed == []
    assert (agent.rank_store.load()["flushed"] == []) is again


async def test_a_join_that_did_not_land_is_found_again(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _join_and_prune(tmp_path)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)

    def land(root, rel, lines, msg):
        if msg.startswith("queue: join"):
            raise board.Refused("the forge refused it")
        return {"pr": 4}

    monkeypatch.setattr(board, "land_rank", land)
    await agent._rank_pass(NOW)
    _age_found(agent)
    await agent._rank_pass(NOW)
    await agent._rank_task
    assert agent.rank_store.load()["flushed"] == []  # missed: the guard does not hide it
    agent._rank_task = None
    await agent._rank_pass(NOW)
    assert agent.rank_store.load()["found_at"] is not None  # found again, flushed RANK_FLUSH on


async def test_a_landed_key_stands_in_for_landed_keep_and_no_longer(agent, tmp_path):
    from conftest import park_ticks

    from sessionorc import agent_rank

    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", FIVE)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    state = agent.rank_store.load()
    t = time.time()
    state["landed"] = {
        "r#TD-005": {"key": "0|0", "at": t - agent_rank.LANDED_KEEP - 1},  # the reading never showed it
        "r#TD-004": {"key": "0|0a", "at": t},
    }
    agent.rank_store.save(state)
    await agent._rank_pass(NOW)
    assert list(agent.rank_store.load()["landed"]) == ["r#TD-004"]


async def test_a_move_tells_the_page_and_a_move_where_it_is_does_not(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", FIVE)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    told: list[dict[str, Any]] = []

    async def broadcast(ev):
        told.append(ev)

    monkeypatch.setattr(agent, "_broadcast", broadcast)
    serial = agent._rank_serial
    await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", scope="r")
    # a move kept steps the rank's serial, and the page is told the serial it is at (TD-3217, TD-3355)
    assert agent._rank_serial == serial + 1
    assert told[0]["counts"]["rank"] == serial + 1
    # no reading (TD-2589): the page asks, and is served the move laid over
    assert [{k: v for k, v in e.items() if k != "counts"} for e in told] == [{"event": "queue"}]
    assert all(isinstance(e.get("counts"), dict) for e in told)  # the counts it was derived from (TD-3217)
    assert (await agent.rpc_queue())["cards"][0]["id"] == "r#TD-005"
    told.clear()
    await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", scope="r")  # where it is now
    assert told == []
    assert agent._rank_serial == serial + 1  # nothing kept: the serial stays


# -- ao rank --------------------------------------------------------------------------------------------------


def test_ao_rank_names_the_neighbours_the_design_says(monkeypatch, tmp_path):
    from shiftlead import cli

    root, r = _repo(tmp_path, "r", FIVE)
    cards = _cards({root: r})
    sent: list[dict[str, Any]] = []

    def call(method, **p):
        if method == "queue":
            return {"cards": cards}
        if method == "repos":
            return {}
        sent.append(p)
        return {"moved": True, "card": p["ids"][0], "entries": 1, "place": 2}

    monkeypatch.setattr(cli, "call_sync", call)
    monkeypatch.setattr(cli, "_td_repo", lambda repo: ("/x/r", "/x/r"))
    assert cli.main(["rank", "TD-5", "--above", "TD-2"]) == 0
    assert cli.main(["rank", "TD-5", "--below", "TD-2"]) == 0
    assert cli.main(["rank", "TD-5", "--top"]) == 0
    assert cli.main(["rank", "r#TD-1", "--below", "TD-5"]) == 0
    assert [(s["ids"], s["prev"], s["next"], s["scope"]) for s in sent] == [
        (["r#TD-005"], None, "r#TD-002", "r"),
        (["r#TD-005"], "r#TD-002", None, "r"),
        (["r#TD-005"], None, "r#TD-001", "r"),
        (["r#TD-001"], "r#TD-005", None, "r"),
    ]
    with pytest.raises(cli.AgentError, match="own card"):
        cli.cmd_rank(cli.build_parser().parse_args(["rank", "TD-5", "--above", "TD-5"]))
    with pytest.raises(cli.AgentError, match="on no open card"):
        cli.cmd_rank(cli.build_parser().parse_args(["rank", "TD-50", "--top"]))


async def test_a_flush_rereads_each_repo_it_landed_in_at_once(agent, monkeypatch):
    """TD-1508 (§4.4 *Every write the home lands is read at once*): the rank's landing is read again as a press's is —
    `_rank_run` awaits `_reread_board` on each root the flush landed in, once the thread returns; a flush that
    raises re-reads nothing."""
    reread: list[str] = []

    async def spy(root, *, fetch=False):
        reread.append(str(root))

    monkeypatch.setattr(agent, "_reread_board", spy)
    monkeypatch.setattr(agent, "_rank_flush", lambda cards, repos, *_: {"/r/b", "/r/a"})
    serial = agent._rank_serial
    await agent._rank_run([], {})
    assert reread == ["/r/a", "/r/b"]
    assert agent._rank_serial == serial + 1  # a flush steps the rank's serial (TD-3217, TD-3355)
    reread.clear()

    def boom(cards, repos):
        raise RuntimeError("the forge is down")

    monkeypatch.setattr(agent, "_rank_flush", boom)
    await agent._rank_run([], {})
    assert reread == []


# TD-3631 (§4.4 *The rank file*): no PR is made to tidy the file; a done card's line goes with the next move or join


def _done_line(tmp_path, name: str = "r", extra: list[str] = ()) -> tuple[str, dict[str, Any]]:
    """A rank file holding TD-009's line, its card wholly archived, and TD-008's, an archived row of an open card."""
    after = _entry(2, "after 8", Priority="High", Blocked_by="TD-008")
    done = [_entry(9, "done", Resolved="2026-10-16"), _entry(8, "d", Resolved="2026-10-16")]
    return _repo(tmp_path, name, [FIVE[0], after, *FIVE[2:], *extra], archive=done,
                 lines="TD-008: 0|3\nTD-009: 0|2\n")  # fmt: skip


def _spy_land(monkeypatch) -> list[tuple[str, dict, str]]:
    landed: list[tuple[str, dict, str]] = []

    def land(root, rel, lines, msg):
        landed.append((Path(root).name, dict(lines), msg))
        return {"pr": 3}

    monkeypatch.setattr(board, "land_rank", land)
    return landed


async def _home(agent, repos: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    from conftest import park_ticks

    await park_ticks(agent)
    agent._repos = repos
    agent._archived = archives(repos)  # what the ledger reads hand the Queue
    await agent._queue_pass(NOW)
    return list(agent._queue["cards"])


async def test_a_done_cards_line_alone_makes_no_pull_request_on_any_tick(agent, tmp_path, monkeypatch):
    root, r = _done_line(tmp_path)
    await _home(agent, {root: r})
    landed = _spy_land(monkeypatch)
    for _ in range(3):
        await agent._rank_pass(NOW)
        assert agent._rank_task is None and agent.rank_store.load()["found_at"] is None
    assert landed == []


@pytest.mark.parametrize("flushed", [[["r#TD-009", None]], [["r#TD-006", "0|1"], ["r#TD-009", None]]])
async def test_a_ranks_json_from_before_holding_prunes_starts_no_flush(agent, tmp_path, monkeypatch, flushed):
    root, r = _join_and_prune(tmp_path) if len(flushed) > 1 else _done_line(tmp_path)
    await _home(agent, {root: r})
    state = agent.rank_store.load()
    state["flushed"] = flushed
    agent.rank_store.save(state)
    landed = _spy_land(monkeypatch)
    await agent._rank_pass(NOW)
    assert agent._rank_task is None and agent.rank_store.load()["found_at"] is None and landed == []


async def test_the_next_move_takes_the_done_lines_of_its_own_repo_alone(agent, tmp_path, monkeypatch):
    a, ra = _done_line(tmp_path, "a")
    b, rb = _repo(tmp_path, "b", [_entry(7, "b", Priority="Low")], archive=[_entry(9, "done", Resolved="2026-10-16")],
                  lines="TD-009: 0|2\n")  # fmt: skip
    cards = await _home(agent, {a: ra, b: rb})
    landed = _spy_land(monkeypatch)
    await agent.rpc_rank_move(ids=["a#TD-005"], prev=None, next="a#TD-001", scope="a")
    _age(agent)
    agent._rank_flush(cards, agent._rank_repos())
    assert [(n, m) for n, _, m in landed] == [("a", lb.queue_subject(rank.TOOL, "rank", ["TD-005"]))]
    lines = landed[0][1]
    assert set(lines) == {"TD-005", "TD-009"} and lines["TD-009"] is None and lines["TD-005"]


async def test_an_unreadable_ledger_takes_nothing_out(agent, tmp_path, monkeypatch):
    root, r = _done_line(tmp_path)
    cards = await _home(agent, {root: r})
    agent._repos = {root: {**r, "ledger": {**r["ledger"], "error": "it cannot be read"}}}
    landed = _spy_land(monkeypatch)
    await agent.rpc_rank_move(ids=["r#TD-005"], prev=None, next="r#TD-001", scope="r")
    _age(agent)
    agent._rank_flush(cards, agent._rank_repos())
    assert [set(lines) for _, lines, _ in landed] == [{"TD-005"}]


def test_a_reopened_entry_is_ranked_by_the_line_left_standing(tmp_path):
    root, r = _repo(tmp_path, "r", FIVE, lines="TD-005: 0|1\n")
    assert _ups(_cards({root: r}))[0] == "r#TD-005"
    done = [_entry(5, "entry 5", Resolved="2026-10-16")]
    root, r = _repo(tmp_path, "r", FIVE[:4], archive=done, lines="TD-005: 0|1\n")
    assert "r#TD-005" not in _ups(_cards({root: r}))
    root, r = _repo(tmp_path, "r", FIVE, lines="TD-005: 0|1\n")  # reopened
    assert _ups(_cards({root: r}))[0] == "r#TD-005"


@pytest.mark.parametrize("kind", ["rank", "join"])
def test_a_write_that_takes_a_done_line_out_passes_the_queue_row(repo, kind):
    """The line goes in the write's own commit, under its subject, and `check_cadence.py`'s queue-edit row passes
    it; a write whose keys origin already says lands nothing, whatever it would take out."""
    rel = "docs/technical_debt_rank.yml"
    board.land_rank(repo, rel, {"TD-009": "0|2"}, lb.queue_subject("shiftlead", "rank", ["TD-009"]))
    msg = lb.queue_subject("shiftlead", kind, ["TD-005"])
    assert board.land_rank(repo, rel, {"TD-009": None}, msg) is None
    got = board.land_rank(repo, rel, {"TD-005": "0|5", "TD-009": None}, msg)
    git(repo, "fetch", "-q", "origin")
    assert lb.rank(git(repo, "show", f"origin/main:{rel}"))[0] == {"TD-005": "0|5"}
    assert git(repo, "log", "-1", "--format=%s", "origin/main") == f"{msg} (#{got['pr']})"
    assert board.land_rank(repo, rel, {"TD-005": "0|5", "TD-007": None}, msg) is None
    row = pinned_script("check_cadence.py")
    sha = git(repo, "rev-parse", "origin/main")
    pr = {"title": msg, "files": [rel], "number": got["pr"], "state": "merged", "merge_sha": sha}
    code = (
        "import json,sys; sys.path.insert(0, sys.argv[1]); import check_cadence as c; "
        "c._merged_pr_commits = lambda pr: 1; "  # the forge's count of the PR's commits
        "print(json.dumps(c.row_queue_edit_pr(json.loads(sys.argv[2]), sys.argv[3])))"
    )
    out = subprocess.run([sys.executable, "-B", "-c", code, str(row.parent), json.dumps(pr), str(repo)],
                         capture_output=True, text=True, check=True)  # fmt: skip
    got_row = json.loads(out.stdout)
    assert got_row and got_row["carve_out"] == "queue-edit", got_row


async def test_a_repo_another_home_does_the_shared_work_of_gets_no_join(agent, tmp_path, monkeypatch):
    """§4.4c *Work that belongs to no team* (TD-3958): the joins are the shared-work home's."""
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _join_and_prune(tmp_path)
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    await agent._queue_pass(NOW)

    async def elsewhere(_root: str) -> bool:
        return False

    monkeypatch.setattr(agent, "_does_shared_work", elsewhere)
    landed = _spy_land(monkeypatch)
    await agent._rank_pass(NOW)
    _age_found(agent)
    await agent._rank_pass(NOW)
    if agent._rank_task is not None:
        await agent._rank_task
    assert not [lines for _, lines, _ in landed if "TD-006" in lines]
