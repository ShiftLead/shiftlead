"""A techlead's side of a hand-off (design §4.9f *The hand-off, and what comes back*, TD-3638): `ao entry back`, and the
pictures kept while an entry they became is open."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks
from test_intake import _asks, _draft, _notes, _registry, _techlead
from test_seat_policy import seats_run

from sessionorc import intake, ledger, paths, sorting
from sessionorc.client import AgentError, LocalClient
from shiftlead.ui import entries_review


@pytest.fixture(autouse=True)
def _seats(request, monkeypatch):
    """The seats here are built-in tech leads' records, the one kind a switched home reads (§4.9e)."""
    if "agent" in request.fixturenames:
        seats_run(request.getfixturevalue("agent"), monkeypatch)


async def _handed(c, agent, seat: str, words: str, place: str = "catalog", **more) -> object:
    got = await c.call("intake_add", words=words, place=place, **more)
    return next(e for e in _asks(agent, seat) if e.id == got["ask"])


async def _back(seat: str, ask: str, words: str, title: str = "Fix the shop's till", **more) -> dict:
    async with LocalClient(caller=seat) as tl:
        return await tl.call("entry_back", ask=ask, words=words, title=title, **more)


async def _note(c, nid: str) -> dict:
    return next(n for n in await _notes(c) if n["id"] == nid)


@pytest.mark.integration
async def test_only_the_holder_sends_back_and_only_words_the_ask_has(agent, tmp_path):
    repos = _registry(tmp_path, "catalog", "shopfront")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        other = await _techlead(agent, c, repos["shopfront"])
        e = await _handed(c, agent, seat, "Tidy the index.\nThe till drops receipts.")
        with pytest.raises(AgentError, match="not in"):
            await _back(seat, e.id, "the till eats receipts")
        with pytest.raises(AgentError, match="hold no entry"):
            await _back(other, e.id, "the till drops receipts")
        with pytest.raises(AgentError, match="not yours"):
            await c.call("entry_back", ask=e.id, words="the till drops receipts", title="x")
        with pytest.raises(AgentError, match="--title"):
            await _back(seat, e.id, "The till drops receipts", title="Fix src/till.py")
        assert [n for n in await _notes(c) if n["source"] == "back"] == []


@pytest.mark.integration
async def test_a_named_repo_is_ready_to_send_and_any_other_name_is_sorted(agent, tmp_path):
    repos = _registry(tmp_path, "catalog", "shopfront", "bare")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        await _techlead(agent, c, repos["shopfront"])
        e = await _handed(c, agent, seat, "Tidy the index.\nThe till drops receipts. A lamp is broken. Ring mum.")
        got = await _back(seat, e.id, "the till  drops receipts.", looks="shopfront", why="the till is the shop's")
        assert got["place"] == "shopfront"
        note = await _note(c, got["id"])
        (p,) = note["parts"]
        assert (note["state"], p["state"], p["place"], p["words"]) == (
            "sorted",
            "ready",
            "shopfront",
            "The till drops receipts.",
        )
        assert p["techlead"] and p["title"] == "Fix the shop's till"
        assert entries_review._sent_back(note) == (
            "You sent this to catalog. Its techlead says it is shopfront's: the till is the shop's."
        )
        # a repo with no techlead takes nothing: the card draws Start session and no Approve
        got = await _back(seat, e.id, "A lamp is broken.", title="Mend the lamp", looks="bare")
        (p,) = (await _note(c, got["id"]))["parts"]
        assert p["place"] == "bare" and not p["techlead"] and p["no_techlead"]
        # any other name, or the repo it came from, goes to the sorting and never straight back
        for looks in ("catalog", "nowhere", ""):
            got = await _back(seat, e.id, "Ring mum", title="Ring mum", looks=looks)
            note = await _note(c, got["id"])
            assert (note["state"], note["place"], note["parts"][0]["state"]) == ("new", "", "whole"), looks
        assert len([n for n in await _notes(c) if n["source"] == "back"]) == 3  # the same words are one note
        waiting, _held = await agent._sorter_items()
        item = next(w.item for w in waiting if w.item.id == f"{got['id']}.0")
        assert "catalog's techlead says this is not catalog's." in sorting.Item.text(item)


@pytest.mark.integration
async def test_a_sorted_parts_card_names_no_project_the_techlead_did_not(agent, tmp_path):
    repos = _registry(tmp_path, "catalog", "shopfront")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        e = await _handed(c, agent, seat, "We sell nothing.")
        got = await _back(seat, e.id, "We sell nothing.", title="Sell something", why="we sell nothing")
        line = "You sent this to catalog. Its techlead says it is not catalog's: we sell nothing."

        async def card() -> dict:
            view = entries_review.view(await c.call("intake"), datetime.now(UTC) + timedelta(minutes=3))
            (r,) = [r for group in view["groups"].values() for r in group]
            return r

        assert (await card())["sent_back"] == line  # waiting for the sorting
        note = next(n for n in intake.read_notes()[0] if n["id"] == got["id"])
        note["state"], note["why"] = "unsorted", "the sorting failed"
        intake.write_note(note)
        assert (await card())["sent_back"] == line
        part = intake.new_part(note["id"], 1, "We sell nothing.", state="ready", place="shopfront", whose="team")
        assert intake.apply_answer(note, [part])
        intake.write_note(note)
        r = await card()
        assert r["block"]["word"] == "shopfront" and r["sent_back"] == line


@pytest.mark.integration
async def test_a_part_sent_back_outlives_its_first_note_and_is_a_new_ask_when_approved(agent, tmp_path):
    repos = _registry(tmp_path, "catalog", "shopfront")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        far = await _techlead(agent, c, repos["shopfront"])
        e = await _handed(c, agent, seat, "The till drops receipts.")
        got = await _back(seat, e.id, "The till drops receipts.", looks="shopfront")
        await agent._intake_prune(datetime.now(UTC) + timedelta(days=15))
        assert [n["id"] for n in await _notes(c)] == [got["id"]]
        assert (await c.call("intake_act", part=got["part"], act="approve"))["sent"]
        (again,) = _asks(agent, far)
        assert again.text == "The till drops receipts." and again.id != e.id
        assert again.entry["key"] == f"intake:{got['part']}"


@pytest.mark.integration
async def test_a_part_from_the_end_of_a_long_hand_off_is_found(agent, tmp_path):
    repos = _registry(tmp_path, "catalog")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        words = "a line about the index\n" * 2700 + "and the very last thing is the till"
        got = await c.call("entry_add", repo="catalog", type="", text=words, key="intake:n-00000009.1")
        assert len(words) > 59 * 1024
        sent = await _back(seat, got["id"], "the very last thing is the till")
        assert (await _note(c, sent["id"]))["words"] == "the very last thing is the till"


@pytest.mark.integration
@pytest.mark.parametrize("node", [False, True])
async def test_a_part_takes_the_pictures_in_its_words_and_no_other(agent, tmp_path, node):
    repos = _registry(tmp_path, "catalog", "shopfront")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        far = await _techlead(agent, c, repos["shopfront"])
        draft, (till, index) = await _draft(c, "till.png", "index.png")
        e = await _handed(c, agent, seat, f"index {index}\ntill {till} broken", draft=draft)
        if node:
            agent.sessions[seat].host = "faraway"
        mine = next(line for line in e.text.splitlines() if line.startswith("till "))
        got = await _back(f"{seat}@faraway" if node else seat, e.id, mine, looks="shopfront")
        note = await _note(c, got["id"])
        assert note["files"] == ["till.png"] and "[till.png]" in note["parts"][0]["words"]
        assert (await c.call("intake_act", part=got["part"], act="approve"))["sent"]
        (again,) = _asks(agent, far)
        copy = Path(again.text.split()[1])
        assert copy.name == "till.png" and copy.read_bytes() == b"till.png"
        assert [f.name for f in copy.parent.iterdir() if f.name != paths.DRAFT_CLAIM] == ["till.png"]
        assert "index" not in again.text


@pytest.mark.integration
async def test_pictures_are_kept_while_a_named_entry_is_open(agent, tmp_path):
    repos = _registry(tmp_path, "catalog")
    ledger = repos["catalog"] / "docs" / "ledger"
    (ledger / "archive").mkdir(parents=True)
    (ledger / "README.md").write_text("Ledgerboard: 2\n")

    def entry(n: int, archived: bool = False) -> None:
        for old in (ledger / f"TD-{n}.md", ledger / "archive" / f"TD-{n}.md"):
            old.unlink(missing_ok=True)
        where = ledger / "archive" if archived else ledger
        status = "Resolved 2026-12-25" if archived else "Open"
        (where / f"TD-{n}.md").write_text(f"## TD-{n}: a thing\n\n**Priority:** Low\n**Status:** {status}\n")

    for n in (1, 2, 3):
        entry(n)
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        draft, (path,) = await _draft(c, "till.png")
        e = await _handed(c, agent, seat, f"see {path}", draft=draft)
        folder = paths.attachments_dir() / e.draft
        async with LocalClient(caller=seat) as tl:
            said = "TD-1, ShiftLead/catalog#TD-2, catalog#TD-3, ShiftLead/other#TD-9 — PR #4"
            await tl.call("msg", to="person", kind="note", outcome="done", for_=e.id, text=said)
        claim = json.loads((folder / paths.DRAFT_CLAIM).read_text())
        assert claim["entries"] == ["TD-1", "TD-2", "TD-3"] and claim["repo"] == "catalog"
        keep = 30
        later = datetime.now(UTC) + timedelta(days=keep + 5)
        entry(1, archived=True)
        entry(2, archived=True)
        agent._prune_runs(later, set(), set())
        assert folder.is_dir()  # the third is open
        entry(3, archived=True)
        agent._prune_runs(later, set(), set())
        assert folder.is_dir()  # archived now: the days count from here
        agent._prune_runs(later + timedelta(days=keep - 1), set(), set())
        assert folder.is_dir()
        agent._prune_runs(later + timedelta(days=keep + 1), set(), set())
        assert not folder.is_dir()


@pytest.mark.integration
async def test_an_entry_the_persons_is_offered_to_no_session_in_the_hand_off(agent, tmp_path):
    repos = _registry(tmp_path, "catalog")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        nid = "n-00000007"
        intake.write_note(
            {
                "id": nid,
                "words": "ring the printer",
                "at": datetime.now(UTC).isoformat(),
                "place": "",
                "priority": "low",
                "team": "",
                "draft": "",
                "files": [],
                "source": "page",
                "state": "sorted",
                "why": "",
                "press": "",
                "parts": [intake.new_part(nid, 1, "ring the printer", state="ready", place="catalog", whose="you")],
            }
        )
        assert (await c.call("intake_act", part=f"{nid}.1", act="approve"))["sent"]
        (e,) = _asks(agent, seat)
        assert e.entry["owner"] == "person"


@pytest.mark.unit
@pytest.mark.parametrize("gate", ["step (paul)", "decision (paul)"])
def test_the_persons_own_entry_is_offered_to_no_session(gate):
    head = "Ledgerboard: 4\nFields: Owner = grinder | paul\n\n"
    text = (
        head
        + f"## TD-1: Ring the printer\n\n**Priority:** Low\n**Owner:** paul\n**Kind:** build\n**Blocked by:** {gate}\n"
    )
    (e,) = ledger.entries(text)
    assert e["pickable"] == "no" and not ledger.lane_matches(["free-pick"], e)


@pytest.mark.integration
async def test_all_of_it_sent_back_closes_the_hand_off_as_an_fyi(agent, tmp_path):
    repos = _registry(tmp_path, "catalog", "shopfront")
    await park_ticks(agent)
    async with LocalClient() as c:
        seat = await _techlead(agent, c, repos["catalog"])
        e = await _handed(c, agent, seat, "The till drops receipts.")
        await _back(seat, e.id, "The till drops receipts.", looks="shopfront")
        async with LocalClient(caller=seat) as tl:
            await tl.call(
                "msg", to="person", kind="note", outcome="dropped", for_=e.id,
                text="all of it sent back to you to place",
            )  # fmt: skip
            with pytest.raises(AgentError, match="settled"):
                await tl.call("entry_back", ask=e.id, words="The till drops receipts.", title="Again")
        (fyi,) = [m for m in agent.person_inbox if m.text == "all of it sent back to you to place"]
        assert fyi.kind == "note" and fyi.open is False
