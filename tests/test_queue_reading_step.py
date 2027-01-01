"""The half of the Queue's view the `queue` reading alone decides is made once a build and shared by every load of it
(design §4.5 screen 12 *The Queue's own time* item 4, TD-4824): a load that draws a standing kept pair does not make
it, and draws what it would have drawn making it."""

from __future__ import annotations

import asyncio
import copy
import re
from datetime import timedelta

import pytest
from test_card_page_one_card import frozen, home
from test_queue_kept_pair import Ui
from test_ui_queue import NOW

from shiftlead.ui import queue as queue_mod
from shiftlead.ui import rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

LOADS = ["/queue", "/queue?part=1", "/queue?part=1&win=month", "/queue?part=1&filter=needs-you", "/queue?find=thing"]


@pytest.fixture
def ui(monkeypatch, tmp_path):
    u = frozen(Ui(monkeypatch, tmp_path, home()))
    with u.client:
        u.started()
        yield u
        u.gate.set()


def made(monkeypatch) -> list[int]:
    """One entry for each reading's half a request makes."""
    got: list[int] = []
    real = queue_mod.reading_step

    def spy(*a, **k):
        got.append(1)
        return real(*a, **k)

    monkeypatch.setattr(queue_mod, "reading_step", spy)
    return got


def text(u: Ui, path: str) -> str:
    return re.sub(r' data-asked="[^"]*"', "", u.get(path).text)


def test_a_load_of_a_standing_pair_does_not_make_the_readings_half(ui, monkeypatch):
    calls = made(monkeypatch)
    got = {p: text(ui, p) for p in LOADS}
    assert calls == []
    pair = ui.client.portal.call(ui.keeper.pair)
    assert pair.stands and pair.step is not None

    # the same bytes as a load that makes it, and the kept one is left as it was
    monkeypatch.setattr(ui.keeper, "_step", None)
    assert got == {p: text(ui, p) for p in LOADS}
    assert len(calls) == len(LOADS)


def test_the_finds_index_of_the_kept_reading_does_not_make_the_half_again(ui, monkeypatch):
    calls = made(monkeypatch)
    got = ui.client.get("/api/queue/find", params={"q": "a"})
    assert got.status_code == 200 and "index;dur=" in got.headers["server-timing"]
    assert calls == []


def test_a_load_that_reads_the_queue_rpc_makes_its_own(ui, monkeypatch):
    calls = made(monkeypatch)
    ui.gate.clear()  # the press's build does not come, so the pair does not stand
    ui.client.post("/api/person/test_move")
    ui.get("/queue?part=1")
    assert "queue" in ui.home.calls and calls == [1]


def view(q, now, step=None):
    got = queue_mod.queue_view(q, now, step=step)
    for ln in got["completed"]["lines"]:
        ln.pop("later", None)  # drawn lines have none; a line past the window's cut holds its own partial
    return got


def test_a_half_made_before_is_laid_by_the_loads_own_clock_and_never_written():
    q = home().queue
    step = queue_mod.reading_step(q)
    before = copy.deepcopy([(k.rows, k.find, [ln.fields["find"] for ln in k.lines]) for k in step.cards])
    for now in (NOW, NOW + timedelta(days=2), NOW + timedelta(days=45)):
        assert view(q, now, step) == view(q, now)
    windows = [view(q, NOW + timedelta(days=d), step)["completed"]["counts"] for d in (0, 2, 45)]
    assert windows[0] != windows[1] != windows[2]
    assert before == [(k.rows, k.find, [ln.fields["find"] for ln in k.lines]) for k in step.cards]
    assert all("off" not in o for o in step.other)
    assert all(not {"age", "wins", "live", "off", "entries"} & set(ln.fields) for _, _, ln in step.completed)


def test_a_half_that_cannot_be_made_costs_the_build_nothing_and_is_said(monkeypatch):
    async def build() -> dict:
        return {"rows": [], "queue": {"cards": []}}

    def fails(queue, last=None):
        raise ValueError("no such shape")

    async def run():
        keeper = rows.RowsKeeper(build, client=lambda: None, of_reading=fails)
        assert await keeper.build_once()
        return keeper

    # the logger itself: what another test leaves of the logging set-up decides what `caplog` sees
    said: list[str] = []
    monkeypatch.setattr(rows.log, "warning", lambda msg, *a, **k: said.append(msg))
    keeper = asyncio.run(run())
    assert keeper._step is None and keeper._queue == {"cards": []}
    assert any("could not be made" in m for m in said)


def done_card(n: int, title: str = "a closed thing") -> dict:
    qid = f"r#TD-{n:03}"
    entry = {"qid": qid, "title": title, "resolved": "done", "pr": n, "sha": "a" * 40}
    return {"id": qid, "closed": NOW.isoformat(), "entries": [entry]}


def told(step) -> list:
    """Each completed line's words, and what it opens to."""
    out = []
    for _, _, line in step.completed:
        opened: dict = {}
        line.fields["later"](opened)
        out.append(({k: v for k, v in line.fields.items() if k != "later"}, opened, line.at, line.sha))
    return out


def writes(monkeypatch) -> list[str]:
    """The id of each completed card whose line is written."""
    got: list[str] = []
    real = queue_mod._completed_card_line

    def spy(c, one_repo):
        got.append(c["id"])
        return real(c, one_repo)

    monkeypatch.setattr(queue_mod, "_completed_card_line", spy)
    return got


def test_a_completed_card_that_has_not_changed_keeps_its_lines_words(monkeypatch):
    """TD-4885: the words are most of what a build's half costs."""
    first = queue_mod.reading_step({"completed": [done_card(1), done_card(2)]})
    after = {"completed": [done_card(3), done_card(1), done_card(2, "another title")]}  # a fresh reading, as read
    wrote = writes(monkeypatch)
    step = queue_mod.reading_step(after, last=first)
    assert wrote == ["r#TD-003", "r#TD-002"]
    assert told(step) == told(queue_mod.reading_step(after))
    # what the kept line opens to is read from this reading, so the last one's entries are let go
    (_, card, line) = step.completed[1]
    assert line.fields["later"].args[0][0] is card["entries"][0]


@pytest.mark.parametrize("moved", ["repos", "prefixes"])
def test_a_completed_line_is_written_anew_where_what_its_words_are_written_from_moved(monkeypatch, moved):
    q = {"completed": [done_card(1)]}
    first = queue_mod.reading_step(q)
    if moved == "repos":  # a second repo: the line names its own
        q = {"completed": [done_card(1), {**done_card(2), "entries": [{"qid": "s#TD-002"}], "id": "s#TD-002"}]}
    else:
        monkeypatch.setattr(queue_mod.entryid, "prefix_map", lambda: {"r": ["TD", "SL"]})
    wrote = writes(monkeypatch)
    step = queue_mod.reading_step(q, last=first)
    assert "r#TD-001" in wrote
    assert told(step) == told(queue_mod.reading_step(q))


def test_a_builds_half_is_made_from_the_last_builds():
    handed: list = []

    async def build() -> dict:
        return {"rows": [], "queue": {"cards": []}}

    def of(queue, last=None):
        handed.append(last)
        return queue_mod.reading_step(queue, last=last)

    async def run():
        keeper = rows.RowsKeeper(build, client=lambda: None, of_reading=of)
        assert await keeper.build_once()
        kept = keeper._step
        assert await keeper.build_once()
        return kept

    kept = asyncio.run(run())
    assert kept is not None and handed == [None, kept]
