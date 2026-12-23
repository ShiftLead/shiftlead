"""TD-2589: the Queue's reading is derived at the home at most every ten seconds with nothing moved (§4.4 *One
owner*), counted from the last reading that succeeded; a press derives it in its own call whatever the ten seconds; a
claim, the person inbox saved, a repo's reading replaced and a home holding none are drawn at the next tick; and the
`queue` event carries no reading."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from test_queue import NOW, _entry, _rec, _repo, archives

from sessionorc import queue as queue_mod
from sessionorc.agent_tick import QUEUE_EVERY
from sessionorc.models import MailEntry, ProgressEntry


@pytest.fixture
async def home(agent, tmp_path, monkeypatch):
    """The fixture's agent with its ticks parked, one repo read, and `queue.reading` counted."""
    from conftest import park_ticks

    await park_ticks(agent)
    root, r = _repo(tmp_path, "r", [_entry(1, "x", Priority="Low"), _entry(2, "y", Priority="High")])
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    agent._queue = agent._queue_read = agent._queue_ok = None  # as a home holding none: the fixture's ticks ran
    agent.read = []  # the times `queue.reading` was called
    real = queue_mod.reading

    def counted(*a: Any, **kw: Any) -> dict[str, Any]:
        agent.read.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(queue_mod, "reading", counted)
    agent.sent = []

    async def push(ev: dict[str, Any]) -> None:
        agent.sent.append(ev)

    monkeypatch.setattr(agent, "_broadcast", push)
    agent.root = root
    return agent


async def test_a_home_holding_none_derives_at_once_and_then_waits_ten_seconds(home):
    assert home._queue is None and home._queue_due(NOW)
    await home._queue_pass(NOW)
    assert len(home.read) == 1
    for s in (0, 1, 5, 9.9):
        assert not home._queue_due(NOW + timedelta(seconds=s))
    assert home._queue_due(NOW + QUEUE_EVERY) and timedelta(seconds=10) == QUEUE_EVERY


async def test_the_ten_seconds_count_from_the_last_reading_that_succeeded(home, monkeypatch):
    await home._queue_pass(NOW)

    def boom(*a: Any, **kw: Any) -> dict[str, Any]:
        raise RuntimeError("a surprise")

    monkeypatch.setattr(queue_mod, "reading", boom)
    later = NOW + QUEUE_EVERY
    await home._queue_pass(later)  # raises inside: a log line, the last reading stands
    assert home._queue is not None
    assert home._queue_due(later + timedelta(seconds=1))  # tried again at the next tick, not ten seconds on


async def test_a_tick_with_nothing_moved_does_not_read_the_queue(home, monkeypatch):
    async def unread() -> None:  # the repo facts' pass would replace the reading, which is a change (below)
        return None

    monkeypatch.setattr(home, "_refresh_repos", unread)
    home.mode = "home"
    await home.tick()
    await home.tick()
    assert len(home.read) == 1  # the first tick derived it (the home held none); the second is inside ten seconds
    home._queue_ok -= QUEUE_EVERY
    await home.tick()
    assert len(home.read) == 2


async def test_a_press_is_drawn_at_once_whatever_the_ten_seconds(home):
    await home._queue_pass(datetime.now(UTC))  # the press's own call reads the real clock: inside the ten seconds
    await home._applying_push(home.root)
    assert len(home.read) == 2


async def test_a_press_that_raises_is_tried_again_at_the_next_tick(home, monkeypatch):
    now = datetime.now(UTC)
    await home._queue_pass(now)

    def boom(*a: Any, **kw: Any) -> dict[str, Any]:
        raise RuntimeError("a surprise")

    monkeypatch.setattr(queue_mod, "reading", boom)
    await home._applying_push(home.root)  # inside the ten seconds, and a press's marks are no trigger of their own
    assert home._queue_due(now + timedelta(seconds=1))


async def test_a_repo_reading_replaced_is_drawn_at_the_next_tick(home):
    await home._queue_pass(NOW)
    soon = NOW + timedelta(seconds=1)
    assert not home._queue_due(soon)
    home._repos[home.root] = dict(home._repos[home.root])  # every writer replaces the reading
    assert home._queue_due(soon)
    await home._queue_pass(soon)
    assert not home._queue_due(soon + timedelta(seconds=1))
    home._repos.pop(home.root)  # a repo dropped from the registry is a change too
    assert home._queue_due(soon + timedelta(seconds=1))


async def test_the_person_inbox_saved_is_drawn_at_the_next_tick(home):
    await home._queue_pass(NOW)
    soon = NOW + timedelta(seconds=1)
    assert not home._queue_due(soon)
    note = MailEntry(id="m-1", from_="w", to=["person"], at=NOW.isoformat(), kind="note", text="a note")
    home.person_inbox.append(note)
    home.person_store.save(home.person_inbox)
    assert home._queue_due(soon)


async def test_a_claim_is_drawn_at_the_next_tick_and_a_state_waits(home):
    w = _rec("w", home.root, state="working")
    home.sessions["w"] = w
    await home._queue_pass(NOW)
    soon = NOW + timedelta(seconds=1)
    assert not home._queue_due(soon)
    w.state = "idle"  # a session's state is up to ten seconds late, which is taken
    assert not home._queue_due(soon)
    w.progress.append(ProgressEntry(ref="TD-001", at=NOW.isoformat()))
    assert home._queue_due(soon)
    await home._queue_pass(soon)
    assert not home._queue_due(soon)
    w.progress[-1].pr = 7  # the claim's pull request, as the reading counts it
    assert home._queue_due(soon)


async def test_the_queue_event_carries_no_reading(home):
    await home._queue_pass(NOW)
    assert [{k: v for k, v in e.items() if k != "counts"} for e in home.sent] == [{"event": "queue"}]
    assert all(isinstance(e.get("counts"), dict) for e in home.sent)  # the counts it was derived from (TD-3217)
    assert [c["id"] for c in (await home.rpc_queue())["cards"]] == ["r#TD-002", "r#TD-001"]


async def test_a_reading_held_for_its_archive_is_read_again_at_the_next_tick(home):
    await home._queue_pass(NOW)
    home._archived = {}  # as after a restart: the repo's archive not read yet, so the last cards are held
    await home._queue_pass(NOW + timedelta(seconds=1))
    assert len(home.read) == 1 and home._queue is not None  # held, not derived
    assert home._queue_due(NOW + timedelta(seconds=2))  # not counted a success: the archive is drawn when it lands


async def test_a_reading_held_back_names_no_counts(home):
    """§4.4 *It is never behind a press* (TD-3217): a reading held back for an unread archive derived nothing from
    the readings, so it names none, and its event says so."""
    await home._queue_pass(NOW)
    assert home._queue_said() is not None
    home._archived = {}
    home.sent.clear()
    await home._queue_pass(NOW + QUEUE_EVERY)
    assert home._queue_said() is None
    assert home.sent == [{"event": "queue", "counts": None}]


async def test_counts_that_moved_under_the_same_cards_are_told(home):
    """§4.4 *It is never behind a press* (TD-3217): a build that waits on the counts hears of them though no card
    changed; a pass that moved neither tells nothing."""
    await home._queue_pass(NOW)
    q = home._queue_q
    home.sent.clear()
    await home._queue_pass(NOW + QUEUE_EVERY)
    assert home.sent == []
    n = home._repos.bump(home.root)
    await home._queue_pass(NOW + 2 * QUEUE_EVERY)
    assert home._queue_q == q  # the cards are the same
    assert [(e["event"], e["counts"]["n"]) for e in home.sent] == [("queue", {home.root: n})]
