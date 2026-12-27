"""Rule 13's reading of open pull requests, and the Queue's `Part of:` edges, in a repo with a name of its own (design
§4.4 *An entry's id carries its repo's short name*, §6 rule 13 *Left to the person*; TD-3604, the sixth review)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_first_shape_stuck import _mark
from test_stuck import NOW, ROOT, home  # noqa: F401 — `home` is a fixture

from sessionorc import entryid, queue, workorders
from shiftlead.stagerecord import StageStore

GATE = "decision (paul)"


@pytest.fixture(autouse=True)
def _forget_prefixes(monkeypatch):
    for held in ("_REPO_PREFIXES", "_REPO_IDS"):
        monkeypatch.setattr(entryid, held, {})


def _need(context: str) -> dict:
    return {"id": "SL-009", "blocked_by": [], "moved": True, "need": {"state": "waiting", "context": context}}


def _item(context: str) -> dict:
    return {"items": [{"kind": "decide", "context": context, "refs": [context]}], "fetch_case": "current"}


def _repo_reading(tid: str, *, gated: bool = False, need: str = "", line: str = "") -> dict:
    """One open pull request, three days untouched, on a branch and title naming `tid`."""
    number = entryid.number(tid)
    entries = [{"id": "SL-004", "blocked_by": [GATE] if gated else []}, {"id": "TD-003", "blocked_by": []}]
    if gated and tid == "TD-003":
        entries[1]["blocked_by"] = [GATE]
    if need:
        entries.append(_need(need))
    pr = {"number": 7, "branch": f"{entryid.prefix_of(tid).lower()}-{number}-x", "title": f"{tid}: do it"}
    pr["updated"] = (NOW - timedelta(days=3)).isoformat()
    return {
        "name": "fx",
        "root": ROOT,
        "boards": {"boards": [_item(line)] if line else []},
        "work_orders": {"orders": []},
        "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-004", "TD-003"], "entries": entries},
        "prs": {"open": [pr]},
    }


async def _stuck(agent, reading: dict) -> bool:
    _mark()
    agent._read_cut_over()
    agent._repos = {ROOT: reading}
    entryid.learn(agent._repos)
    agent._pr_waits = {"fx": {}}
    await agent._stuck_pass(NOW)
    await agent._stuck_pass(NOW + timedelta(minutes=1))
    return "pr:fx#7" in (agent._host_rec.get("stuck") or {})


@pytest.mark.parametrize("tid", ["SL-004", "TD-003"])
async def test_a_pull_request_of_an_entry_the_person_has_is_not_stuck(home, tid):  # noqa: F811
    assert await _stuck(home, _repo_reading(tid)), "the control: with nothing on the person it is stuck"
    assert not await _stuck(home, _repo_reading(tid, gated=True))


@pytest.mark.parametrize("context", ["SL-004", "SL-4", "TD-4", "TD-004"])
@pytest.mark.parametrize("by", ["need", "line"])
async def test_a_question_or_line_naming_the_entry_leaves_its_pull_request_to_the_person(home, by, context):  # noqa: F811
    assert not await _stuck(home, _repo_reading("SL-004", **{by: context}))


def _queue_reading(part_of: str, blocked: str = "") -> dict:
    ledger = {
        "prefixes": ["SL", "TD"],
        "ids": ["SL-004", "SL-005"],
        "entries": [{"id": "SL-004"}, {"id": "SL-005", "part_of": part_of, "xrepo_ids": [blocked] if blocked else []}],
    }
    return {"name": "r", "root": "/repos/r", "ledger": ledger}


@pytest.mark.parametrize("written", ["SL-4", "TD-4", "TD-004"])
def test_a_part_of_in_any_spelling_joins_its_parents_card(written):
    repos = {"/repos/r": _queue_reading(written)}
    entryid.learn(repos)
    member = {"repo": "r", "part_of": written}
    assert queue.parent_qid(member) == "r#SL-004"
    assert queue.qid("r", written) == "r#SL-004"
    assert queue.qid("other", "TD-4") == "other#TD-004", "a repo with no name of its own keeps what was written"
    cards = queue.reading(repos, [], NOW)["cards"]
    assert len(cards) == 1, cards


def test_a_lifts_line_in_the_old_spelling_holds_its_entry_up():
    entry = {"id": "SL-004", "gates": {"events": [{"name": "live"}]}}
    reading = {"ledger": {"prefixes": ["SL", "TD"], "entries": [entry]}}
    lifts = [{"id": "TD-4", "gate": "event (live)"}]
    assert workorders.lifts_held_up(reading, lifts) == ["SL-004"]


def test_a_parents_synopsis_is_looked_for_under_its_own_spelling():
    entryid.learn({"/repos/r": _queue_reading("TD-4")})
    shown = SimpleNamespace(returncode=0, stdout="**Part of:** TD-4\n")
    store = SimpleNamespace(root="/repos/r", _git=lambda *a: shown)
    assert StageStore._part_of_at(store, "SL-005", "abc") == "SL-004"
