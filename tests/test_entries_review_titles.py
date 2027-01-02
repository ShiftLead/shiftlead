"""*Entries to review* looks a title up only where a part asks about its entry (design §4.5 *Responsiveness*, *The
Queue's own time* item 6, TD-4892): in one walk of the `queue` reading, and for its own re-read from the kept pair."""

from __future__ import annotations

from html import unescape

import pytest
from test_entries_review import note, part
from test_queue_kept_pair import Home, Ui
from test_ui_queue import client, fake, queue

from shiftlead.ui import entries_review, rows

pytestmark = pytest.mark.unit

FIRST, SECOND, NONE = "s#TD-10", "s#TD-20", "s#TD-999"


def reading(*seen: str) -> dict:
    """An `intake` reading with one part asking *Is this …?* about each of `seen`, and one that asks nothing."""
    parts = [part(n, f"words {n}", state="clarify", seen=q) for n, q in enumerate(seen, 2)]
    return {"notes": [note(part(1, "plain"), *parts)], "personal": False, "repos": ["alpha"], "unreadable": []}


@pytest.fixture
def walks(monkeypatch) -> list[frozenset[str]]:
    """The ids each walk of the `queue` reading for titles looked for."""
    got: list[frozenset[str]] = []
    search = entries_review._search

    def spy(q, wanted):
        got.append(wanted)
        return search(q, wanted)

    monkeypatch.setattr(entries_review, "_search", spy)
    return got


def drawn(monkeypatch, tmp_path, intake: dict) -> str:
    base = fake(queue())

    class Fake(base):
        async def call(self, method, **kw):
            return intake if method == "intake" else await super().call(method, **kw)

    r = client(monkeypatch, tmp_path, Fake).get("/queue")
    assert "review;dur=" in r.headers["server-timing"]
    return unescape(r.text[r.text.index('id="qreview"') :])


def test_no_part_asking_walks_the_queue_reading_not_at_all(tmp_path, monkeypatch, walks):
    drawn(monkeypatch, tmp_path, reading())
    assert walks == []


def test_parts_that_ask_are_answered_by_one_walk_and_an_id_no_card_holds_stands_alone(tmp_path, monkeypatch, walks):
    titles = entries_review.titles(queue(), {FIRST, SECOND})
    walks.clear()
    html = drawn(monkeypatch, tmp_path, reading(FIRST, SECOND, NONE))
    assert walks == [{FIRST, SECOND, NONE}]
    assert set(titles) == {FIRST, SECOND}
    for q in (FIRST, SECOND):
        assert f"{q}, “{titles[q]}”" in html
    assert f">{NONE}</a>" in html


def test_a_parts_seen_that_asks_nothing_is_not_looked_for():
    done = part(1, "a", state="dropped", seen=FIRST)
    ready = part(2, "b", seen=SECOND)
    assert entries_review.asked({"notes": [note(done, ready)]}) == frozenset()


def test_the_walk_ends_once_it_has_them_all_and_takes_the_first_title_as_a_whole_walk_did():
    class Unwalked(dict):
        def values(self):
            raise AssertionError("walked past the last wanted title")

    got = entries_review.titles(
        [{"qid": FIRST, "title": "first"}, {"qid": FIRST, "title": "second"}, Unwalked()], {FIRST}
    )
    assert got == {FIRST: "first"}


class Intake(Home):
    """`Home` with an `intake` reading."""

    def __init__(self, intake: dict) -> None:
        super().__init__()
        self.intake = intake

    def client(self):
        home, base = self, super().client()

        class Client(base):
            async def call(self, method, **kw):
                if method == "intake":
                    home.calls.append(method)
                    return home.intake
                return await super().call(method, **kw)

        return Client


@pytest.mark.keeps_rows
@pytest.mark.parametrize("asking", [(), (SECOND,)])
def test_the_sections_re_read_asks_no_queue_while_the_pair_stands(monkeypatch, tmp_path, asking):
    u = Ui(monkeypatch, tmp_path, Intake(reading(*asking)))
    with u.client:
        u.started()
        html = u.get("/queue/review").text
        assert "queue" not in u.home.calls
        assert (f"{SECOND}, “" in html) == bool(asking)


@pytest.mark.keeps_rows
@pytest.mark.parametrize("asking", [(), (SECOND,)])
def test_behind_a_press_the_re_read_asks_the_queue_only_where_a_part_asks(monkeypatch, tmp_path, asking):
    u = Ui(monkeypatch, tmp_path, Intake(reading(*asking)))
    with u.client:
        u.started()
        monkeypatch.setattr(rows, "WAIT", 0.2)
        u.gate.clear()
        u.client.post("/api/person/test_move")
        html = u.get("/queue/review").text
        assert ("queue" in u.home.calls) == bool(asking)
        assert (f"{SECOND}, “" in html) == bool(asking)
        u.gate.set()
