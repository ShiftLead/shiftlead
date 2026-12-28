"""TD-4344, design §4.5 *Page loads* (*Only what is shown*): the Queue's two bounds, on a seeded home at the live
Queue's counts of 2026-12-28, read from `/queue`, `/queue?filter=needs-you` and `/queue?part=1&open=up_next` by GET.
The rows drawn under the cards are the largest part of the page, so they are seeded by kind and by card, each about as
heavy as a live one.

A card is written `(entries, rows)`: how many entries its data holds, and one letter for each row drawn under it: `b`
a board line that is due, `c` one that is not yet, `l` a ledger question, `a` a mail ask."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import timedelta
from html import unescape

import pytest
from fastapi.testclient import TestClient
from test_ui_page_bytes import (
    DECODED,
    NOW,
    WIRE,
    _completed,
    _dpast,
    _groups_of,
    _home,
    _iso,
    _lines,
    _past,
    _row,
    _serve,
    _sizes,
    _text,
    _wpast,
)

from sessionorc import queue as queue_mod
from sessionorc import rank as rank_mod
from shiftlead.ui.queue import COMPLETED_SHOWN, UP_NEXT_SHOWN, WAITING_SHOWN

pytestmark = pytest.mark.unit

QUEUE_DECODED = 850 * 1024  # the Queue's own bound (*Page loads*: *Only what is shown*, TD-3332)

IN_PROGRESS = [(58, ""), (27, "l"), (2, "bb")] + [(n, "") for n in (1, 1, 2, 1, 1, 1, 1, 1)]
# Waiting: the ten a load draws, then the rest, which it sends as stubs (`rest=True` draws them all)
WAITING_DRAWN = [(5, ""), (4, ""), (27, "aa"), (21, ""), (3, ""), (3, "l"), (1, "b"), (5, ""), (20, "llll"), (1, "")]
# …the first seven after them that need the person, which the switch draws to make ten, then the others
_WAITING = ["c"] * 5 + ["bl", "cl"] + ["l"] * 9 + ["b"] * 2
WAITING_REST = [(1, r) for r in _WAITING + [""] * (59 - len(_WAITING))]
# Up next: the thirty a load draws; then the fourteen more it takes for the switch to draw thirty; then the rest
UP_NEXT_DRAWN = list(
    zip(
        (5, 1, 1, 1, 1, 3, 6, 10, 1, 1, 1, 1, 1, 1, 10, 188, 1, 1, 2, 6, 4, 1, 1, 1, 1, 2, 7, 1, 1, 3),
        ("", "", "", "l", "l", "", "", "b", "l", "", "c", "bb", "", "", "", "llllllllllbbba")
        + ("l", "b", "l", "", "llb", "l", "", "b", "", "", "", "b", "b", "llb"),
        strict=True,
    )
)
_NEEDY = [(1, r) for r in ["bl"] * 2 + ["l"] * 2 + ["c"] * 3 + ["b"] * 7]
_ROWS = ["a"] * 5 + ["c"] * 12 + ["l"] * 30 + ["b"] * 92  # 139 rows on 117 cards: one of nine, fourteen of two
_REST = ["".join(_ROWS[:9])] + ["".join(_ROWS[9 + 2 * i : 11 + 2 * i]) for i in range(14)] + _ROWS[37:]
UP_NEXT_REST = _NEEDY + [(1, r) for r in _REST]
UP_NEXT_CARDS = 728
UP_NEXT_REST += [(1, "")] * (UP_NEXT_CARDS - len(UP_NEXT_DRAWN) - len(UP_NEXT_REST))
# Recently completed: the grouped steps box's lines (a board `act` line about a finished entry, or a moved repo's step,
# whose open card the box takes from Up next), the kept tickets, and the day's lines by their entry counts
ACT_STEPS, MOVED_STEPS = 25, 10
KEPT_TICKETS = [(9, "b"), (1, "b"), (1, "a")]
DAY_LINES = [57, 3, 3] + [1] * 188
WEEK_LINES = 27


def _day(n: int) -> str:
    return (NOW.date() + timedelta(days=n)).isoformat()


def _answers(tid: str, count: int) -> tuple[list[str], list[str]]:
    return (
        [f"{w} {i}" for i, w in enumerate(("Go", "Hold", "Change it", "Drop it", "Ask me")[:count])],
        [f"you decide and {_text(i, tid + ' leads to', 70)}" for i in range(count)],
    )


def _detail(tid: str) -> list[str]:
    return [f"- **Context:** {_text(1, tid + ' context', 500)}", f"- **In full:** {_text(2, tid + ' full', 800)}"]


class _Home:
    """What the seed writes as it lays its cards out: the board's lines, the ledger's entries, the person's mail."""

    def __init__(self, root: str):
        self.root, self.items, self.entries, self.mail = root, [], [], []

    def board(self, tid: str, *, due: int = -1, step: bool = False, question: bool = False) -> None:
        """A board line: a question, with four or five answers each with what it leads to, on every third; else, as
        most live ones are, a line to do (`step` makes it one)."""
        n = len(self.items)
        asks = question or (not step and n % 3 == 0)
        answers, consequences = _answers(tid, 4 + n % 2) if asks else ([], [])
        self.items.append(
            {
                "at": n,
                "id": f"{n:08x}",
                "key": f"board:{n:08x}",
                "path": f"docs/user_attention/2026-12-24-{n:08x}.md",
                "added": _day(-4),
                "text": f"**{_text(n, tid + ' head', 70)}.** {_text(n, tid + ' body', 80)}. Context: {tid}.",
                "context": tid,
                "refs": [tid] if tid else [],
                "replies": [],
                "kind": "decide" if asks else "act",
                "due": _day(due),
                "due_tag": f"overdue {-due}d" if due < 0 else f"due {_day(due)}",
                **({"overdue_days": -due} if due < 0 else {}),
                "detail": [] if step else _detail(tid or str(n)),
                "answers": answers,
                "consequences": consequences,
                "decided": None,
            }
        )

    def question(self, tid: str) -> None:
        answers, consequences = _answers(tid, 3)
        self.entries.append(
            {
                "id": tid,
                "title": _text(1, tid + " entry", 85),
                "for_page": "for-you",
                "blocked_by": ["decision (paul)"],
                "priority": "medium",
                "owner": "grinder",
                "added": _day(-4),
                "ask": f"Should sessions {_text(2, tid + ' ask', 90)}?",
                "answers": answers,
                "consequences": consequences,
                "default": 0,
                "detail": _detail(tid),
            }
        )

    def step(self, tid: str) -> None:
        self.entries.append(
            {
                "id": tid,
                "title": _text(1, tid + " entry", 85),
                "for_page": "for-you",
                "blocked_by": ["step (paul)"],
                "priority": "medium",
                "owner": "grinder",
                "added": _day(-4),
                "moved": True,
                "need": {
                    "id": tid,
                    "person": "paul",
                    "kind": "step",
                    "state": "now",
                    "sentence": f"{_text(3, tid + ' step', 110)}.",
                },
            }
        )

    def ask(self, tid: str) -> None:
        n = len(self.mail)
        answers, consequences = _answers(tid, 2)
        self.mail.append(
            {
                "id": f"m-live{n:05d}",
                "from": f"grind-{n % 10}",
                "from_name": f"grind-{n % 10}",
                "to": "person",
                "kind": "ask",
                "about": tid,
                "subject": f"a question about {tid}",
                "text": f"Should {tid} go the long way round?\n\n{_text(4, tid + ' mail', 1200)}",
                "at": _iso(NOW - timedelta(minutes=n)),
                "answers": answers,
                "consequences": consequences,
            }
        )

    def rows(self, tids: list[str], rows: str, *, question: bool = False) -> None:
        """The rows drawn under a card of these entries, one for each letter. A ledger question takes an entry of its
        own, and a board line beside one an entry no question is on, so that neither covers the other."""
        asked = iter(tids)
        rest = [t for t in tids[rows.count("l") :]] or tids
        for i, r in enumerate(rows):
            if r == "l":
                self.question(next(asked))
            elif r == "a":
                self.ask(rest[i % len(rest)])
            else:
                self.board(rest[i % len(rest)], due=-1 if r == "b" else 5, question=question)


def _card(home: _Home, base: int, spec: tuple[int, str], group: str) -> dict:
    entries, rows = spec
    # a ledger question takes an entry of its own, which no other row's board line is about
    entries = max(entries, rows.count("l") + bool(rows.strip("l")))
    q = f"samscrape#TD-{base}"
    head = _row(f"TD-{base}", base)
    parts = [
        _row(f"TD-{base}{k:03d}", base + k, depth=1, parent=q, state="waiting" if k > 1 else "ready")
        for k in range(1, entries)
    ]
    home.rows([f"TD-{base}", *(r["id"] for r in parts)], rows)
    status = "needs you" if rows else "ready"
    card = {"id": q, "key": f"{base}", "lined": True, "top": head, "rows": parts, "done": 0, "of": entries,
            "status": status, "group": group, "place": None, "places": [],
            "order": [q, *(r["qid"] for r in parts)], "repos": ["samscrape"], "passed_over": [], "start": q,
            "wait": None, "would_be": []}  # fmt: skip
    if group == "in_progress":
        head.update(state=f"held by grind-{base % 10}", pr=base,
                    holder={"id": f"grind-{base % 10}", "name": f"grind-{base % 10}", "state": "working"})  # fmt: skip
    elif group == "waiting":
        when = (NOW.date() + timedelta(days=1 + base % 20)).strftime("%b %d")
        card.update(status="needs you" if rows else "waiting",
                    wait={"column": when, "phrase": f"waits until {when}", "id": head["id"]},
                    would_be=[{"repo": "samscrape", "n": 1}])  # fmt: skip
        head["state"] = "waiting"
    return card


def live_app(tmp_path, monkeypatch, *, waiting: int = 1, up_next: int = 1, kept: int = 1, day: int = 1):
    """The UI's app on the seeded home at the live counts; each argument is how many times over its group is seeded."""
    root = str(tmp_path / "samscrape")
    repos, fleet, doing = _home(root)
    home = _Home(root)
    cards = [_card(home, 20000 + i, s, "in_progress") for i, s in enumerate(IN_PROGRESS)]
    cards += [_card(home, 30000 + i, s, "waiting") for i, s in enumerate((WAITING_DRAWN + WAITING_REST) * waiting)]
    # Up next: the drawn thirty, the rest after them, and twice over for a doubled group
    specs = (UP_NEXT_DRAWN + UP_NEXT_REST) * up_next
    cards += [_card(home, 40000 + i, s, "up_next") for i, s in enumerate(specs)]
    for i in range(MOVED_STEPS * kept):  # the box takes these from Up next
        card = _card(home, 45000 + i, (1, ""), "up_next")
        card["status"] = card["top"]["state"] = "needs you"
        home.step(card["top"]["id"])
        cards.append(card)
    completed = []
    for i in range(ACT_STEPS * kept):
        completed.append(_completed(50000, i, 1 + i % 20, 1))
        home.board(completed[-1]["entries"][0]["id"], step=True)
    for i, (entries, rows) in enumerate(KEPT_TICKETS * kept):
        completed.append(_completed(80000, i, 1 + i % 20, entries))
        # a question, since a line to do would be a step and go in the box
        home.rows([e["id"] for e in completed[-1]["entries"]], rows, question=True)
    lines = DAY_LINES * day
    completed += [_completed(100_000, i, 1 + i * 20 / len(lines), n) for i, n in enumerate(lines)]
    completed += [_completed(200_000, i, 30 + i * 5, 1 + i % 3) for i in range(WEEK_LINES)]
    home.board("TD-99999", due=-1)  # a line about an entry no card holds: the loose card
    rank_mod.number(cards)
    repos[root]["ledger"]["entries"] = home.entries
    repos[root]["boards"]["boards"][0]["items"] = home.items
    reading = queue_mod.reading(repos, [], NOW)
    queue = {**reading, "cards": cards, "completed": completed}
    return _serve(tmp_path, monkeypatch, repos, fleet, doing, queue, home.mail)


def _cards_of(html: str) -> list[tuple[str, str]]:
    """Each card the page draws as `(group, its markup)`."""
    return [(re.search(r"\bg-([a-z_]+)", c).group(1), c) for c in re.split(r'(?=<div class="qcard )', html)[1:]]


def _rows_of(html: str) -> Counter:
    """The rows drawn under the cards, by `(group, kind)`."""
    kinds = re.compile(r'data-kind="([a-z]+)" data-rkind')
    return Counter((group, k) for group, c in _cards_of(html) for k in kinds.findall(c))


def test_the_seeded_queue_is_at_the_live_counts_by_group_and_by_row(tmp_path, monkeypatch):
    """The counts read from the live Queue on 2026-12-28 (above), held in what is drawn."""
    c = TestClient(live_app(tmp_path, monkeypatch))
    whole = c.get("/queue?part=1&open=up_next").text
    assert _groups_of(whole) == {"in_progress": 11, "loose": 1, "waiting": 69, "kept": 38, "up_next": 728}
    assert len(_lines(whole)) == 191 and len(re.findall(r'class="qcard qstep ', whole)) == 35
    drawn = c.get("/queue").text
    assert _groups_of(drawn) == {"in_progress": 11, "loose": 1, "waiting": 10, "kept": 38, "up_next": 30}
    assert len(_past(drawn)) == 698 and len(_wpast(drawn)) == 59 and len(_dpast(drawn)) == 161
    assert _rows_of(drawn) == {
        ("in_progress", "board"): 2, ("in_progress", "ledger"): 1,
        ("waiting", "board"): 1, ("waiting", "ledger"): 5, ("waiting", "ask"): 2,
        ("kept", "board"): 27, ("kept", "ledger"): 10, ("kept", "ask"): 1,
        ("loose", "board"): 1,
        ("up_next", "board"): 13, ("up_next", "ledger"): 20, ("up_next", "ask"): 1,
    }  # fmt: skip
    # the card with the most questions, and the entries the drawn cards hold as data
    assert max(len(re.findall(r'data-kind="[a-z]+" data-rkind', card)) for _, card in _cards_of(drawn)) == 14
    held = re.findall(r"data-entries='([^']*)'", drawn)
    assert 480 <= sum(len(json.loads(unescape(e))) for e in held) <= 520  # 496 live
    # a board question is as heavy as a live one before the ticket cuts it: answers, consequences, the folds
    page = c.get("/card/samscrape%23TD-20002").text
    assert "In full" in page and "Context" in page and "you decide and" in page


@pytest.mark.parametrize("path", ["/queue", "/queue?filter=needs-you"])
def test_the_queue_at_the_live_counts_is_within_its_850_kb(tmp_path, monkeypatch, path):
    """At the live counts the Queue is under 150 KB gzipped and its own 850 KB decoded, so it has room to grow under
    rule 4's 1 MB between reads of it (§4.5 *Page loads*: *Only what is shown*, TD-3332, TD-4344). On 2026-12-28
    `/queue` sent 727 KB (live 707 KB) and its switch 766 KB (live 747 KB)."""
    wire, decoded = _sizes(TestClient(live_app(tmp_path, monkeypatch)).get(path).text)
    assert wire < WIRE and decoded < QUEUE_DECODED, f"{path}: {wire} B gzipped, {decoded} B decoded"


@pytest.mark.parametrize("path", ["/queue", "/queue?filter=needs-you"])
def test_the_queue_with_its_growing_groups_at_twice_the_live_counts_is_under_1_mb(tmp_path, monkeypatch, path):
    """With the kept cards, Waiting, Up next and the day's lines each at twice the live counts, the decoded bound still
    holds: the room the design counts on. All but the kept cards are stubbed past their first n."""
    html = TestClient(live_app(tmp_path, monkeypatch, waiting=2, up_next=2, kept=2, day=2)).get(path).text
    assert _groups_of(html)["kept"] == 76 and len(_wpast(html)) == 2 * 69 - WAITING_SHOWN
    assert len(_past(html)) == 2 * 728 - UP_NEXT_SHOWN
    # under the switch the lines are stubs alone (TD-3331)
    assert len(_dpast(html)) == 2 * 191 - (0 if "filter" in path else COMPLETED_SHOWN)
    wire, decoded = _sizes(html)
    assert decoded < DECODED, f"{path}, at twice the live counts: {decoded} B decoded"
