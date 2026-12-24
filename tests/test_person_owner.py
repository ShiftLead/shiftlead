# ruff: noqa: F811 — `repo` is the imported fixture, named by each test's argument
"""TD-3486, design §4.4 *The page's kinds* (the person's owner words): an `Owner:` of `person`, agent-cadence's word,
reads as `paul` does on the Queue, the Inbox, the start press, the lift and the lanes, by one predicate,
`ledger.is_person_owner`; the launcher takes what it took."""

from __future__ import annotations

import pytest
from test_gate_pair import ASKED, _card_html, _pages, _pair, _row
from test_ledger_lift_press import (
    _entry,
    _home,
    repo,  # noqa: F401 — the `repo` fixture, which each test's argument names
)
from test_queue import _entry as ledger_entry
from test_queue_board_hold import _setup
from test_ui_inbox_ledger import MANAGER, _start_world

from sessionorc import ledger
from sessionorc.client import AgentError, LocalClient
from shiftlead import stage_read

WORDS = ["paul", "person", "Person"]


@pytest.mark.unit
def test_the_persons_owner_words_are_two():
    assert all(ledger.is_person_owner(w) for w in [*WORDS, " PAUL "])
    assert not any(ledger.is_person_owner(w) for w in ("", None, "anchor", "grinder", "people"))


@pytest.mark.unit
@pytest.mark.parametrize("word", WORDS)
def test_a_gated_entry_of_the_persons_reads_yours_to_do_with_done(tmp_path, monkeypatch, word):
    """With an `**Ask:**` and no `**Answers:**`, so an entry anyone else owned would be offered *Go | Not yet*."""
    root, r = _setup(tmp_path, [ledger_entry(1, "the step", **ASKED, Owner=word)])
    row = _row({root: r})
    assert (row["kind"], row["why"]) == ("ledger · yours", "yours")
    assert (row["answers"], row["gate_pair"], row["lift_item"]) == ([], False, False)
    html = _card_html({root: r})
    assert ">Done</button>" in html
    for page, got in {"queue": html, **_pages(monkeypatch, tmp_path, {root: r})}.items():
        assert not _pair(got) and "Lift the hold" not in got, page


@pytest.mark.unit
@pytest.mark.parametrize("word", WORDS)
def test_the_start_press_opens_it_as_the_persons_own(tmp_path, monkeypatch, word):
    _repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], owner=word)
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-9"})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert "it waits on me (its owner is me)" in kw["prompt"]


@pytest.mark.integration
@pytest.mark.parametrize("word", WORDS)
async def test_the_home_refuses_the_lift_and_offers_no_pair(agent, repo, monkeypatch, word):
    entry = {**_entry(191, owner=word), "answers": [], "default": None, "ask": "Should it go ahead?"}
    root = await _home(agent, repo, monkeypatch, [entry])
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="TD-191 is yours to do: its Done answers it"):
            await me.call("ledger_decide", repo=root, id="TD-191", lift=True)
        with pytest.raises(AgentError, match="TD-191 is yours to do: its own Done"):
            await me.call("ledger_decide", repo=root, id="TD-191", road="done", words="did it")
        for press in ({"answer": 0}, {"go": True}):
            with pytest.raises(AgentError, match="has no answer 0|marks no answer"):
                await me.call("ledger_decide", repo=root, id="TD-191", **press)
        d = repo.parent / "w"
        d.mkdir()
        got = await me.call("create", name="w", dir=str(d), adapter="agentshell", argv=["bash", "--norc"],
                            unattended=True)  # fmt: skip
        async with LocalClient(caller=got["id"]) as worker:
            with pytest.raises(AgentError, match="TD-191 is yours to do: its Done answers it"):
                await worker.call("msg", to="person", kind="ask", text="May the hold go?", about="repo#TD-191",
                                  answers=["Lift it", "Keep it"], lift=["Lift it"], subject="lift")  # fmt: skip


@pytest.mark.unit
@pytest.mark.parametrize("word", [*WORDS, "anchor"])
def test_no_lane_marks_it_and_no_stage_is_offered_it(word):
    entry = {"id": "TD-1", "for_page": "design", "kind": "design-first", "owner": word, "pickable": "yes"}
    assert not stage_read.pickable_on(entry, "ao-grind")
    if word != "anchor":
        assert ledger.lane_gap(entry, [(["free-pick"], "ao-grind")]) is None
