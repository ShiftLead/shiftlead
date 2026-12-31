"""TD-3713, design §6 *How a slice lands*: the branches of `queue.py`, `rank.py` and `agent_rank.py` that no test
ran before their functions were cut into parts. Each passes on the code as it was."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_queue import NOW, _cards, _entry, _rec, _repo
from test_rank import FIVE, _home, _spy_land
from test_rank import _cards as _rank_cards
from test_rank import _repo as _rank_repo

from sessionorc import queue, rank

pytestmark = pytest.mark.unit


def test_a_move_of_no_card_or_beside_an_unknown_one_is_refused(tmp_path):
    root, r = _rank_repo(tmp_path, "r", FIVE)
    cards = _rank_cards({root: r})
    with pytest.raises(rank.Refused, match="names the card's ids"):
        rank.intent(cards, [], None, None, "paul", NOW.isoformat(), "r")
    with pytest.raises(rank.Refused, match="r#TD-099 is not on an open card"):
        rank.intent(cards, ["r#TD-002"], "r#TD-099", None, "paul", NOW.isoformat(), "r")


def test_an_intent_with_no_scope_goes_to_the_top_or_the_end_when_its_neighbours_are_gone(tmp_path):
    root, r = _rank_repo(tmp_path, "r", FIVE)
    cards = _rank_cards({root: r})
    keys: dict[str, str] = {}
    _, top = rank.derive({"ids": ["r#TD-003"], "prev": None, "next": "r#TD-099"}, cards, keys)
    assert top < min(str(c["key"]) for c in cards if c["id"] != "r#TD-003")
    _, end = rank.derive({"ids": ["r#TD-003"], "prev": "r#TD-099", "next": None}, cards, {})
    assert end > max(str(c["key"]) for c in cards if c["id"] != "r#TD-003")


def test_the_card_index_passes_over_what_names_no_entry():
    card = {"id": "a#TD-001", "key": "1", "top": {"qid": "a#TD-001"}, "rows": [{"qid": "no-repo"}]}
    index = queue.card_index(
        {
            "cards": [None, {"id": "topless"}, card],
            "completed": [None, {}, {"id": "a#TD-009", "ids": ["no-repo", "a#TD-009"]},
                          {"id": "b#TD-009", "ids": ["b#TD-009"]}],
            "design_prs": {"no-repo": {"n": 1}, "a#TD-002": None, "a#TD-003": {"n": "4"},
                           "a#TD-004": {"n": 4, "only": True}, "b#TD-004": {"n": 5, "only": False}},
        }
    )  # fmt: skip
    assert "no-repo" not in index
    assert queue.KEPT + "a#TD-009" in index
    assert queue.KEPT + "TD-009" not in index  # two repos' completed cards hold the bare id
    assert index["a#TD-001"] == index["TD-001"] == ("a#TD-001", "a#TD-001")


def test_a_press_laid_over_a_held_queue_leaves_what_is_no_open_row(tmp_path):
    root, r = _repo(tmp_path, "r", [_entry(1, "pressed", Priority="High")])
    marked = {**r, "ledger": {**r["ledger"], "entries": [None, {}, *r["ledger"]["entries"]]}}
    marked["ledger"]["entries"][2] = {**r["ledger"]["entries"][0], "applying": {"label": "Go"}}
    row = {"qid": "r#TD-001", "needs": "x", "state": ""}
    done = {"qid": "r#TD-001", "archived": True}
    card = {"top": row, "rows": [done, "not a row"], "order": ["r#TD-001", "gone#TD-002"], "status": "as drawn"}
    out = queue.lay_held({"cards": [None, card]}, {root: marked})
    assert out["cards"][0] is None
    got = out["cards"][1]
    assert got["top"]["needs"] is None and got["top"]["applying"] == {"label": "Go"}
    assert got["rows"] == [done, "not a row"]
    assert got["status"] == "as drawn"  # a member is in no reading: the status is not read again


def test_the_reading_passes_over_bad_readings_and_blocks_on_an_unreadable_item(tmp_path):
    root, r = _repo(tmp_path, "r", [
        _entry(1, "waits on words", Priority="High", Blocked_by="the vendor"),
        _entry(2, "part of nothing", Priority="Low", Part_of="TD-050"),
        _entry(3, "claimed with a PR", Priority="Low"),
    ])  # fmt: skip
    r["ledger"]["entries"] += [None, {}]
    r["completed"] = [None, {}]
    r["prs"] = {"open": [{"number": "7"}, {"number": 8, "title": "t", "branch": "unrelated"}]}
    rec = _rec("w", root, "TD-003")
    rec.progress[0].pr = 8
    cards = {c["id"]: c for c in _cards({root: r}, [rec])["cards"]}
    assert cards["r#TD-001"]["wait"]["phrase"] == "blocked: 'the vendor' unresolved"
    assert cards["r#TD-002"]["top"]["depth"] == 0 and not cards["r#TD-002"]["rows"]
    assert cards["r#TD-003"]["top"]["pr"] == 8


def test_a_moved_early_member_with_no_blocker_of_its_own_waits_on_its_parents():
    need = {"state": "early", "person": "paul"}
    entries = {
        "r#TD-001": {"repo": "r", "blocked_ids": ["TD-003"], "key": "1"},
        "r#TD-002": {"repo": "r", "part_of": "TD-001", "moved": True, "need": need, "key": "2"},
        "r#TD-003": {"repo": "r", "key": "3"},
    }
    counted = queue.counted_work(entries, lambda _item: None, {}, today=NOW.date().isoformat())
    assert counted.wide["r#TD-002"] == ["r#TD-003"]


def test_a_red_pr_a_live_record_holds_is_not_stalled():
    pr = {"number": 4, "checks": "red", "branch": "b", "red_since": (NOW - timedelta(days=9)).isoformat()}
    holder = _rec("w", "/r")
    holder.git = {"branch": "b"}
    assert queue._state_word({}, [], pr, [holder], NOW) == "#4 failing"
    assert queue._state_word({}, [], pr, [], NOW) == "stalled"


def test_a_cycle_of_part_of_lines_draws_every_member_once(tmp_path):
    root, r = _repo(tmp_path, "r", [
        _entry(1, "top", Priority="High"),
        _entry(2, "one half", Priority="Low", Part_of="TD-003", Blocked_by="TD-001"),
        _entry(3, "the other", Priority="Low", Part_of="TD-002"),
    ])  # fmt: skip
    (card,) = _cards({root: r})["cards"]
    assert sorted([card["top"]["id"], *(x["id"] for x in card["rows"])]) == ["TD-001", "TD-002", "TD-003"]


def test_a_wait_that_is_no_mapping_reads_as_no_wait():
    open_ = {"r#TD-001": {"repo": "r", "waiting": True}}
    empty = {"r#TD-001": set()}
    assert queue._wait(["r#TD-001"], open_, empty, empty, {"r#TD-001": "1"}, "r#TD-001") is None


def test_a_completed_card_with_no_readable_date_is_not_drawn():
    archived = {"r#TD-001": {"repo": "r", "id": "TD-001", "fields": {}}}
    closed_at = {"r#TD-001": {"closed": "not a date"}}
    assert queue._completed(archived, {}, {}, closed_at, lambda _item: None, NOW) == []


async def test_a_flush_drops_a_dead_move_and_skips_a_repo_it_no_longer_reads(agent, tmp_path, monkeypatch):
    root, r = _rank_repo(tmp_path, "r", FIVE)
    cards = await _home(agent, {root: r})
    landed = _spy_land(monkeypatch)
    gone = {"ids": ["r#TD-099"], "prev": "r#TD-001", "by": "paul"}
    lost = {"ids": ["r#TD-003"], "scope": "r", "prev": "r#TD-098", "next": None, "by": "paul"}
    moved = rank.intent(cards, ["r#TD-003"], None, "r#TD-001", "paul", NOW.isoformat(), "r")
    for repos in (agent._rank_repos(), {}):
        with agent.rank_store.lock:
            state = agent.rank_store.load()
            state["intents"], state["moved_at"] = [gone, lost, moved], 0
            agent.rank_store.save(state)
        assert agent._rank_flush(cards, repos) == ({root} if repos else set())
        assert agent.rank_store.load()["intents"] == []
    assert len(landed) == 1
