"""TD-3197, design §4.5 *Responsiveness* rule 4 and *Page loads* (*Only what is shown*): on a seeded home — 300 open
entries, 100 board items, 30 sessions and a doing log of 3,000 calls — the Sessions page and the Repo page each send
under 150 KB gzipped and 1 MB decoded. The Doing log was the most of both on the live home (4,809 rows on Sessions,
3,691 drawn twice on the Repo page, 2026-12-14): a team card sends its newest fifty and links the rest to the Repo
page, whose Doing sends its newest fifty and their doers' chips, every count whole, and the rest on *+n more* or a
pick, by the page's `part=1` read with `open=doing`.

TD-3300 (design TD-3294): the Queue's groups beside Up next at the live Queue's counts of 2026-12-15 — In progress,
Waiting, the kept cards and the day's completed lines (`_groups`), the cards shaped as the live ones were — hold
`/queue` and its switch under both sizes, and under 1 MB decoded with Waiting at twice the live count. Each card's
title and resolved text is its own (`_text`), so the seed compresses as the live page did (about 13:1 against 12:1),
and the decoded bound is the one held close while the gzipped one has room.

TD-3330 (design TD-3324): Waiting is cut as Up next is — its first ten cards and a stub for each of the rest on
`#qwaiting` (`data-wpast`, `data-waiting` its whole order), the page cut or whole as one (`bound_queue`).

TD-3331 (design TD-3324): Recently completed's window is cut as well — its newest thirty lines and a stub for each of
the rest on the group's list (`data-dpast`), the day window's thirty-five lines a term of the page's judgement, and the
lines sent whole on a whole reading and on a find, as stubs alone under the switch.

TD-3332 (design TD-3324): the seed is at the live counts of 2026-12-16 (26 kept cards, 98 day lines; In progress and
Waiting above the live 7 and 43), and the Queue has a bound of its own, 850 KB decoded, beside rule 4's 1 MB, so it
has some 150 KB to grow between reads of it. There `/queue` sends 48 KB gzipped and 590 KB decoded, and its switch
40 KB and 551 KB; with Waiting, the kept cards and the day's lines each at twice the live counts, 740 KB and 701 KB
decoded, under the 1 MB."""

from __future__ import annotations

import gzip
import json
import random
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
from fastapi.testclient import TestClient

from sessionorc import queue as queue_mod
from sessionorc import rank as rank_mod
from shiftlead.ui.org import DOING_SHOWN, doing_shown
from shiftlead.ui.queue import (
    COMPLETED_SHOWN,
    COMPLETED_WHOLE_AT,
    DIRECTOR_PICK,
    UP_NEXT_SHOWN,
    UP_NEXT_WHOLE_AT,
    WAITING_SHOWN,
    WAITING_WHOLE_AT,
    bound_queue,
    queue_view,
    up_next_stub,
)
from shiftlead.ui.repo import doing_sent

pytestmark = pytest.mark.unit

NOW = datetime.now(UTC)
WIRE, DECODED = 150 * 1024, 1024 * 1024  # §4.5 *Page loads*' budget, and rule 4's decoded bound
QUEUE_DECODED = 850 * 1024  # the Queue's own, at the live counts (*Page loads*: *Only what is shown*, TD-3332)
TEAMS = ("grind", "design", "audit")


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _home(root: str) -> tuple[dict, list, dict]:
    """The seeded home: one repo of 300 open entries and 100 board items, 30 sessions over three teams, and each
    team's doing log a thousand calls over two hundred doers (each stage's session its own doer, as on the live
    home)."""
    entries = [
        {
            "id": f"TD-{n}",
            "title": f"an open entry, {_text(n, 'ledger', 85)}",  # test_ui_menu_fill_browser reads its first words
            "for_page": ("pickable", "design", "for-you", "other")[n % 4],
            "priority": ("high", "medium", "low")[n % 3],
            "owner": "grinder",
            **({"blocked_by": [f"TD-{n - 1}"]} if n % 5 == 0 else {}),
        }
        for n in range(1000, 1300)
    ]
    items = [
        {
            "at": n,
            "text": f"act 2026-12-01 — **A seeded board item, number {n}.** Something a person must do. "
            f"Context: TD-{1000 + n}. Due: {(NOW.date() + timedelta(days=n % 3 - 1)).isoformat()}.",
            "context": f"TD-{1000 + n}",
            "kind": "act",
            "due": (NOW.date() + timedelta(days=n % 3 - 1)).isoformat(),
            "refs": [f"TD-{1000 + n}"],
            "key": f"board:{n:08x}",
            **({"overdue_days": 1, "due_tag": "overdue 1d"} if n % 3 == 0 else {"due_tag": "due today"}),
        }
        for n in range(100)
    ]
    reading = {
        "name": "samscrape",
        "root": root,
        "remote": "git@github.com:eye/samscrape.git",
        "ledger": {
            "path": "docs/technical_debt.md",
            "entries": entries,
            "by_priority": {"high": 100, "medium": 100, "low": 100},
            "by_kind": {"pickable": 75, "design": 75, "for-you": 75, "other": 75},
        },
        "boards": {
            "today": NOW.date().isoformat(),
            "boards": [{"root": root, "board": f"{root}/docs/user_attention.md", "items": items}],
        },
        "prs": {"open": [], "windows": {w: {"opened": 0, "closed": 0} for w in ("day", "week", "month")}},
        "at": _iso(NOW),
    }
    fleet = [
        {
            "id": f"{t}-{n}",
            "name": f"{t}-{n}",
            "state": "working",
            "kind": "agent",
            "team": t,
            "repo": root,
            "dir": root,
            "unattended": True,
            "doing": {"text": "a member's word for what it is on", "at": _iso(NOW)},
        }
        for t in TEAMS
        for n in range(10)
    ]
    doing = {
        t: [
            {
                "id": f"{t}-stage-{n % 200}",
                "text": f"TD-{1000 + n % 300}: a doing line as long as a live one, step {n}",
                "at": _iso(NOW - timedelta(minutes=1000 - n)),
            }
            for n in range(1000)
        ]
        for t in TEAMS
    }
    return {root: reading}, fleet, doing


# The live Queue's other groups on 2026-12-16 (TD-3332, design TD-3324; TD-3300 seeded 2026-12-15's): 7 In progress,
# 43 Waiting cards, 26 kept cards on Recently completed each with a board Do item, and 98 completed lines in the day
# window. The seed holds at least as many of each, the cards as heavy as the live ones.
IN_PROGRESS, WAITING, KEPT, COMPLETED_DAY, COMPLETED_WEEK = 10, 45, 26, 98, 27
# the room the design counts on: Waiting, the kept cards and the day's lines each at twice the live counts, still
# under rule 4's 1 MB (§4.5 *Page loads*: *Only what is shown*)
WAITING_ROOM, KEPT_ROOM, DAY_ROOM = 2 * 43, 2 * 26, 2 * 98
# Words the seeded titles and resolved lines are drawn from, so no two cards repeat one text and the page compresses
# as the live one does (about 12:1, 2026-12-15), not as one text said three hundred times would.
WORDS = (
    "queue card page row seat stage build review merge promote precheck ledger board entry design history test "
    "session team repo host agent mail inbox ask steer reply note person director lead worker grinder audit "
    "the a of to in on for with by from its each every one two once when where while after before until "
    "shows sends draws reads writes holds keeps drops moves opens closes folds counts checks names files "
    "live scratch seeded bound size width theme phone tablet desk menu title help key filter switch window "
    "waiting progress completed kept next done open closed held blocked parked ready stalled limited exited "
    "fold link chip badge banner header footer column group part parent child order rank place stub read "
    "press answer pick bound default outcome lapse wake doorbell turn prompt pane composer tmux socket port "
    "gzip bytes decoded wire load paint task script listener template macro attribute element focus hover"
)


def _text(n: int, salt: str, chars: int = 100) -> str:
    """A text of about `chars` characters, drawn from `WORDS` by its own `n` and `salt`, the same on every run."""
    rng, out = random.Random(f"{salt}-{n}"), []
    while sum(len(w) + 1 for w in out) < chars:
        out.append(rng.choice(WORDS.split()))
    return " ".join(out)


def _row(tid: str, n: int, **kw) -> dict:
    """A row of a seeded group's card, its title of live length."""
    return {"qid": f"samscrape#{tid}", "repo": "samscrape", "id": tid, "title": _text(n, tid),
            "priority": ("High", "Medium", "Low")[n % 3], "state": "ready", "needs": None, "pr": None, "holder": None,
            "key": "", "lined": False, "archived": False, "parent": None, "depth": 0, "after": [], **kw}  # fmt: skip


def _done(tid: str, n: int, hours: float, parent: str) -> dict:
    """A finished part, folded under its parent's **✓ n done**, closed before the month's window so it adds no
    completed line of its own."""
    closed = (NOW - timedelta(hours=hours)).isoformat()
    resolved = f"2026-11-01 (grind-{n % 10}, #{5000 + n}) — built: {_text(n, tid + ' resolved')}"
    return _row(tid, n, state=f"done #{5000 + n}", pr=5000 + n, archived=True, depth=1, parent=parent,
                closed=closed, resolved=resolved)  # fmt: skip


def _synopsis(root: str, tid: str) -> dict:
    return {"editor_path": f"{root}/docs/synopses/{tid}.md", "branch": "main", "path": f"docs/synopses/{tid}.md",
            "root": root}  # fmt: skip


def _group_card(base: int, n: int, group: str, root: str) -> dict:
    """A seeded In progress or Waiting card, shaped as the live ones were on 2026-12-15: most a bare top entry, every
    fourth with two open parts and three finished ones under a **✓ 3 done** fold, and the group's second card a big
    one (In progress's of eighteen open parts and fourteen finished, Waiting's of twelve and eight, as live), every
    other open part a design with its synopsis link; a synopsis link on every fifth top entry. Every third card
    carries an ask about its top entry (`_group_mail`)."""
    top = f"TD-{base + 100 * n}"
    q = f"samscrape#{top}"
    big = (18, 14) if group == "in_progress" else (12, 8)
    opened, finished = big if n == 1 else (2, 3) if n % 4 == 1 else (0, 0)
    parts = [
        _row(f"TD-{base + 100 * n + k}", n + k, depth=1, parent=q, after=[q] if k == 1 else [],
             state="waiting" if k > 1 else "ready", **({"synopsis": _synopsis(root, top)} if n == 1 and k % 2 else {}))
        for k in range(1, opened + 1)
    ]  # fmt: skip
    parts += [_done(f"TD-{base + 100 * n + opened + k}", n + k, 24 * 45, q) for k in range(1, finished + 1)]
    head = _row(top, n, **({"synopsis": _synopsis(root, top)} if n % 5 == 0 else {}))
    members = [head["qid"], *(r["qid"] for r in parts if not r["archived"])]
    card = {"id": q, "key": f"1{n:04d}", "lined": True, "top": head, "rows": parts, "done": finished,
            "of": len(parts) + 1, "status": "ready", "group": group, "place": None, "places": [], "order": members,
            "repos": ["samscrape"], "passed_over": [], "start": q, "wait": None, "would_be": []}  # fmt: skip
    if group == "in_progress":
        head.update(state=f"held by grind-{n}", holder={"id": f"grind-{n}", "name": f"grind-{n}", "state": "working"})
        head["pr"] = 6000 + n
    else:
        when = (NOW.date() + timedelta(days=1 + n % 20)).strftime("%b %d")
        card.update(status="waiting", wait={"column": when, "phrase": f"waits until {when}", "id": top},
                    would_be=[{"repo": "samscrape", "n": 1 + n}])  # fmt: skip
        head["state"] = "waiting"
    return card


def _group_mail(waiting: int) -> list[dict]:
    """An ask about every third seeded In progress and Waiting card's top entry, each a Decide item on its card."""
    tops = [20000 + 100 * n for n in range(IN_PROGRESS)] + [30000 + 100 * n for n in range(waiting)]
    return [
        {
            "id": f"m-group{t}",
            "from": "grind-1",
            "from_name": "grind-1",
            "to": "person",
            "kind": "ask",
            "about": f"TD-{t}",
            "subject": f"a question about TD-{t}",
            "text": f"Should TD-{t} go the long way round? A question as long as the live ones run.",
            "at": _iso(NOW - timedelta(minutes=t % 60)),
            "answers": ["Yes — I go on", "No — I stop"],
        }
        for i, t in enumerate(tops)
        if i % 3 == 0
    ]


def _completed(base: int, n: int, hours: float, entries: int) -> dict:
    """A completed card of `entries` entries, closed `hours` ago, each with its `Resolved:` text."""
    at = (NOW - timedelta(hours=hours)).isoformat()
    ids = [f"samscrape#TD-{base + 100 * n + k}" for k in range(entries)]
    ents = [{"qid": q, "id": q.partition("#")[2], "title": _text(n, q),
             "priority": "medium", "closed": at, "pr": 7000 + n, "sha": f"{n:040x}",
             "resolved": f"2026-12-15 (grind-{n % 10}, #{7000 + n}) — built: {_text(n, q + ' resolved')}"}
            for q in ids]  # fmt: skip
    return {"id": ids[0], "ids": ids, "titles": {}, "closed": at[:10], "pr": 7000 + n, "at": at, "entries": ents}


def _groups(queue: dict, root: str, waiting: int, day: int = COMPLETED_DAY, kept: int = KEPT) -> dict:
    """The reading with the live Queue's other groups beside its Up next: In progress, Waiting, the kept cards and
    the day's completed lines (`IN_PROGRESS`, `waiting`, `kept`, `day`, by default `KEPT` and `COMPLETED_DAY`)."""
    cards = [_group_card(20000, n, "in_progress", root) for n in range(IN_PROGRESS)]
    cards += [_group_card(30000, n, "waiting", root) for n in range(waiting)]
    # the seeded ledger's own Waiting cards (its entries blocked by one it does not hold) wait no more: Waiting is
    # `waiting` cards of the live ones' shapes, and Up next the ledger's 300
    up_next = [{**c, "group": "up_next", "wait": None} if c["group"] == "waiting" else c for c in queue["cards"]]
    completed = [_completed(50000, n, 1 + n % 20, 20 if n == 0 else 1) for n in range(kept)]  # one big, as live
    completed += [_completed(60000, n, 1 + n * 20 / max(day, 1), 1 + n % 3) for n in range(day)]
    # and the week's lines past the day, as many as the live page sent (27, of 79 lines)
    completed += [_completed(70000, n, 30 + n * 5, 1 + n % 3) for n in range(COMPLETED_WEEK)]
    cards += up_next
    rank_mod.number(cards)  # as the home numbers a reading, so every Up next card has its `places`
    return {**queue, "cards": cards, "completed": completed + list(queue.get("completed") or [])}


def _kept_items(kept: int = KEPT) -> list[dict]:
    """A board Do item about each kept card's top entry, which keeps it on Recently completed as a card."""
    return [
        {
            "at": 100 + n,
            "text": f"act 2026-12-15 — **Read the live copy for TD-{50000 + 100 * n}.** Something a person must do "
            f"after the promote. Context: TD-{50000 + 100 * n}. Due: {(NOW.date() - timedelta(days=1)).isoformat()}.",
            "context": f"TD-{50000 + 100 * n}",
            "kind": "act",
            "due": (NOW.date() - timedelta(days=1)).isoformat(),
            "refs": [f"TD-{50000 + 100 * n}"],
            "key": f"board:{100 + n:08x}",
            "overdue_days": 1,
            "due_tag": "overdue 1d",
        }
        for n in range(kept)
    ]


def _app(
    tmp_path,
    monkeypatch,
    home=None,
    waiting: int | None = None,
    up_next: int | None = None,
    day: int = COMPLETED_DAY,
    kept: int = KEPT,
):
    """The UI's app on the seeded home, its host agent a fake that answers from `_home` (or `home`, a browser test's
    own seed built on it); with `waiting`, the Queue's other groups at the live counts too, Waiting at `waiting`
    cards, the kept cards at `kept` and the day window at `day` completed lines (`_groups`); with `up_next`, the
    reading keeps that many of its Up next cards, the first in key order."""
    root = str(tmp_path / "samscrape")
    repos, fleet, doing = (home or _home)(root)
    if waiting is not None:
        repos[root]["boards"]["boards"][0]["items"] += _kept_items(kept)
    # the Queue's reading of those 300 entries (TD-3246), and the person's mail about some of them: an ask and an
    # fyi about every tenth entry, so Up next's cards past the thirty carry Decide and Read items
    queue = queue_mod.reading(repos, [], NOW)
    if waiting is not None:
        queue = _groups(queue, root, waiting, day, kept)
    if up_next is not None:
        ups = [c for c in queue["cards"] if c["group"] == "up_next"][:up_next]
        queue = {**queue, "cards": [c for c in queue["cards"] if c["group"] != "up_next" or c in ups]}
    mail = [
        {
            "id": f"m-{kind}{n:04d}",
            "from": f"grind-{n % 10}",
            "from_name": f"grind-{n % 10}",
            "to": "person",
            "kind": kind,
            "about": f"TD-{n}",
            "subject": f"a question about TD-{n}",
            "text": f"Should TD-{n} go the long way round? A question as long as the live ones run.",
            "at": _iso(NOW - timedelta(minutes=n % 60)),
            **({"answers": ["Yes — I go on", "No — I stop"]} if kind == "ask" else {}),
        }
        for n in range(1000, 1300, 10)
        for kind in ("ask", "note")
    ] + (_group_mail(waiting) if waiting is not None else [])

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                return {"entries": mail}
            if method == "queue":
                return queue
            return {"repos": repos, "doing_log": doing, "list": fleet, "usage": {}, "host": {"name": "kmaster"}}.get(
                method, {}
            )

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    return ui.create_app()


def _client(tmp_path, monkeypatch) -> TestClient:
    return TestClient(_app(tmp_path, monkeypatch))


def _sizes(html: str) -> tuple[int, int]:
    raw = html.encode()
    return len(gzip.compress(raw)), len(raw)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/repo/samscrape",
        # the Queue (TD-3246): with no pick, with a team chip (a repo no team names is its own chip) and with the
        # switch in its address, and `/queue#TD-n`'s archive read (`findHash`'s, answered stubbed)
        "/queue",
        "/queue?team=samscrape",
        "/queue?filter=needs-you",
        "/queue?part=1&win=month&find=TD-1100",
    ],
)
def test_each_page_on_the_seeded_home_is_within_both_sizes(tmp_path, monkeypatch, path):
    c = _client(tmp_path, monkeypatch)
    res = c.get(path)
    assert res.status_code == 200
    wire, decoded = _sizes(res.text)
    assert wire < WIRE and decoded < DECODED, f"{path}: {wire} B gzipped, {decoded} B decoded"


# ---- the Queue's other groups at the live counts (§4.5 *Page loads*: *Only what is shown*, *Each fixed text once a
# page*; TD-3300, design TD-3294) ----


def _groups_of(html: str) -> Counter:
    return Counter(re.findall(r'<div class="qcard [^"]*\bg-([a-z_]+)\b', html))


def test_the_seeded_queue_holds_the_live_counts_and_shapes(tmp_path, monkeypatch):
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING)).get("/queue").text
    groups = _groups_of(html)
    # Up next past its thirty and Waiting past its ten, stubbed (TD-3246, TD-3330)
    assert groups == {"in_progress": IN_PROGRESS, "waiting": WAITING_SHOWN, "kept": KEPT, "up_next": UP_NEXT_SHOWN}
    assert len(_past(html)) > UP_NEXT_SHOWN and len(_wpast(html)) == WAITING - WAITING_SHOWN
    # the day's lines are what the group sends (the week's on the window's pick): its newest thirty, and a stub for
    # each of the rest (TD-3331)
    days = re.findall(r'<div class="qdline[^"]*"[^>]*data-w="([^"]*)"', html)
    assert len(days) == COMPLETED_SHOWN and all("day" in w.split() for w in days)
    assert len(_dpast(html)) == COMPLETED_DAY - COMPLETED_SHOWN
    cards = re.split(r'(?=<div class="qcard )', html)[1:]
    kept = [c for c in cards if " g-kept" in c[:200]]
    assert all('data-kind="board" data-rkind="board" data-section="needs"' in c for c in kept)  # each its Do item
    for group in ("in_progress", "waiting"):
        drawn = [c for c in cards if f" g-{group}" in c[:200]]
        # as heavy as the live ones: a big card, folds, synopsis links and Decide items about some
        # a ticket draws no rows, folds or synopsis links (TD-3494): its entries are its data
        assert max(c.split("data-entries=", 1)[1].split("'")[1].count('"q":') for c in drawn) >= 20, group
        assert sum('data-msg="m-group' in c for c in drawn) >= len(drawn) // 3, group


@pytest.mark.parametrize("path", ["/queue", "/queue?filter=needs-you"])
def test_the_queue_at_the_live_counts_is_within_its_850_kb(tmp_path, monkeypatch, path):
    """At the live counts of 2026-12-16 the Queue is under 150 KB gzipped and its own 850 KB decoded, so it has some
    150 KB to grow under rule 4's 1 MB between reads of it (§4.5 *Page loads*: *Only what is shown*, TD-3332)."""
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING)).get(path).text
    assert _groups_of(html)["waiting"] + len(_wpast(html)) == WAITING
    wire, decoded = _sizes(html)
    assert wire < WIRE and decoded < QUEUE_DECODED, f"{path}: {wire} B gzipped, {decoded} B decoded"


@pytest.mark.parametrize("path", ["/queue", "/queue?filter=needs-you"])
def test_the_queue_with_its_growing_groups_at_twice_the_live_counts_is_under_1_mb(tmp_path, monkeypatch, path):
    """With Waiting, the kept cards and the day's lines each at twice the live counts, the decoded bound still holds:
    the room the design counts on. Waiting and the lines are stubbed past their first n; the kept cards are whole."""
    app = _app(tmp_path, monkeypatch, waiting=WAITING_ROOM, day=DAY_ROOM, kept=KEPT_ROOM)
    html = TestClient(app).get(path).text
    assert _groups_of(html)["waiting"] + len(_wpast(html)) == WAITING_ROOM
    # under the switch the lines are stubs alone (TD-3331)
    lines = DAY_ROOM if "filter" in path else DAY_ROOM - COMPLETED_SHOWN
    assert _groups_of(html)["kept"] == KEPT_ROOM and len(_dpast(html)) == lines
    wire, decoded = _sizes(html)
    assert decoded < DECODED, f"{path}, at twice the live counts: {decoded} B decoded"


def test_a_team_card_sends_its_newest_fifty_and_links_the_rest_to_the_repo_page(tmp_path, monkeypatch):
    html = _client(tmp_path, monkeypatch).get("/").text
    for t in TEAMS:
        card = html[html.index(f'id="tsum-{t}"') :]
        card = card[: card.find('id="tsum-', 1) if 'id="tsum-' in card[1:] else None]
        feed = card[card.index('class="dfeed"') :]
        rows = re.findall(r'<div class="drow"><span class="dage', feed)
        assert len(rows) == DOING_SHOWN
        # newest first: the last call of the log is the first row
        assert "step 999<" in feed.split('<div class="drow">')[1] and "step 950<" in feed and "step 949<" not in feed
        assert f'href="/repo/samscrape#doing">+{1000 - DOING_SHOWN} more on the Repo page</a>' in feed


def test_the_repo_pages_doing_sends_its_newest_rows_and_the_rest_on_its_read(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)

    def doing(html: str) -> str:
        return html[html.index('<section class="rsec" id="doing">') :]

    page = doing(c.get("/repo/samscrape").text)
    # what the team cards send: each of the three teams' newest fifty, cut team by team
    assert len(re.findall(r'class="rrow drow"', page)) == 3 * DOING_SHOWN
    for t in TEAMS:
        assert len(re.findall(rf'class="rrow drow" data-who="[^"]*" data-team="{t}"', page)) == DOING_SHOWN
    assert f'data-unfold="doing" data-unsent>+{3000 - 3 * DOING_SHOWN} more</button>' in page
    # every count whole: a team's chip and *all* count the whole log; a doer's chip only where its rows are sent
    assert ">all (3000)<" in page and ">grind (1000)<" in page
    assert len(re.findall(r'data-who="[^"]+" aria-pressed', page)) < 3 * 200
    # …and the read the *+n more* or a pick makes sends it whole, every doer's chip with it
    whole = doing(c.get("/repo/samscrape?part=1&open=doing").text)
    assert len(re.findall(r'class="rrow drow"', whole)) == 3000 and 'data-unfold="doing"' not in whole
    assert len(re.findall(r'data-who="[^"]+" aria-pressed', whole)) == 3 * 200


def test_doing_sent_cuts_rows_and_chips_but_never_a_count():
    rows = [{"id": f"d{n % 7}", "name": f"d{n % 7}", "team": "t", "text": str(n)} for n in range(DOING_SHOWN + 5)]
    rows += [{"id": "quiet", "name": "quiet", "team": "t", "text": "old"}]
    chips = [{"who": "", "label": "all", "n": len(rows)}, {"who": "quiet", "label": "quiet", "n": 1}] + [
        {"who": f"d{n}", "label": f"d{n}", "n": 8} for n in range(7)
    ]
    sent, shown, more = doing_sent(rows, chips, ())
    assert sent == rows[:DOING_SHOWN] and more == len(rows) - DOING_SHOWN
    assert [c["who"] for c in shown] == ["", *(f"d{n}" for n in range(7))]  # *quiet* has no row sent
    assert doing_sent(rows, chips, ("doing",)) == (rows, chips, 0)
    assert doing_sent(rows[:3], chips, ()) == (rows[:3], chips, 0)  # a short log goes whole


def test_a_members_newest_five_are_sent_past_the_fifty_and_a_past_doers_are_not():
    """TD-705 stands: a seldom member, an auditor, keeps its newest five on the card past a busy member's fifty;
    a doer that is no member now (an ended stage's session) is past the fifty only on the Repo page's read."""
    busy = [{"id": "busy", "name": "busy", "text": f"busy {n}"} for n in range(DOING_SHOWN)]
    old = [{"id": who, "name": who, "text": f"{who} {n}"} for who in ("auditor", "ended") for n in range(7)]
    sent = doing_shown(busy + old, {"busy", "auditor"})
    assert sent == busy + old[:5]
    _, shown, more = doing_sent(
        busy + old, [{"who": w, "n": 1} for w in ("", "busy", "auditor", "ended")], (), {"auditor"}
    )
    assert more == 9 and [c["who"] for c in shown] == ["", "busy", "auditor"]


def test_the_repo_pages_doing_cuts_each_team_as_its_card_does():
    """Two servicing teams, one busy and one quiet: the quiet team's newest rows are sent though all of them are older
    than the busy team's fifty, as its own card sends them (§4.5a *Repo page: doing filters*: what the cards send)."""
    busy = [{"id": "b", "name": "b", "team": "busy", "text": f"busy {n}"} for n in range(2 * DOING_SHOWN)]
    quiet = [{"id": f"q{n}", "name": f"q{n}", "team": "quiet", "text": f"quiet {n}"} for n in range(DOING_SHOWN + 3)]
    sent, _, more = doing_sent(busy + quiet, [], ())
    assert sent == busy[:DOING_SHOWN] + quiet[:DOING_SHOWN] and more == DOING_SHOWN + 3


# ---- the Queue's Up next (§4.5 screen 12 *Up next*: *Only what is shown*, TD-3246) ----


def _stubs(got: list) -> list:
    """Card stubs with their usual values back, as `AO.qPast` puts them (`test_ui_queue_sent` holds the two to one
    answer)."""
    return [
        {"ids": [s["id"]], "repos": [s["id"].partition("#")[0]], "status": "ready", "done": [], "msgs": [], "keys": [],
         "director": False} | s
        for s in got
    ]  # fmt: skip


def _past(html: str) -> list | None:
    got = re.search(r"data-past='([^']*)'", html)
    return _stubs(json.loads(unescape(got.group(1)))) if got else None


def _upnext(html: str) -> str:
    return html[html.index('id="qupnext"') :]


def _waiting(html: str) -> str:
    return html[html.index('id="qwaiting"') : html.index('id="qupnext"')]


def _wpast(html: str) -> list | None:
    got = re.search(r"data-wpast='([^']*)'", _waiting(html))
    return _stubs(json.loads(unescape(got.group(1)))) if got else None


def _worder(html: str) -> list:
    return json.loads(unescape(re.search(r"data-waiting='([^']*)'", _waiting(html)).group(1)))


def test_the_queue_draws_up_nexts_first_thirty_and_a_stub_for_each_of_the_rest(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    html = c.get("/queue").text
    up = _upnext(html)
    order = json.loads(unescape(re.search(r"data-upnext='([^']*)'", up).group(1)))
    drawn = re.findall(r'class="qcard [^"]*" data-card="([^"]+)"', up)
    past = _past(up)
    assert len(order) == 224 and drawn == order[:UP_NEXT_SHOWN] and [s["id"] for s in past] == order[UP_NEXT_SHOWN:]
    # the heading's count whole, and the line at the foot
    assert 'Up next <span class="qshare" data-of="224">(224)</span>' in up
    assert f'id="qmore" title="read the rest of Up next">+{224 - UP_NEXT_SHOWN} more up next</button>' in up
    # every mail item a stub's card draws, a Read item's among them, and its Decide and Do keys
    msgs = {m for s in past for m in [*s["msgs"], *s.get("notes", [])]}
    assert any(m.startswith("m-ask") for m in msgs) and any(m.startswith("m-note") for m in msgs)
    assert {k for s in past for k in s["keys"]} >= {m for m in msgs if m.startswith("m-ask")}
    assert all(set(s) - {"notes"} == {"id", "ids", "done", "msgs", "repos", "status", "director", "keys"} for s in past)


def test_the_switch_bounds_by_what_it_passes_and_counts_whole(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    up = _upnext(c.get("/queue?filter=needs-you").text)
    past = _past(up)
    drawn = re.findall(r'class="qcard [^"]*" data-card="[^"]+" data-ids="[^"]*" data-up="1" data-status="([^"]*)"', up)
    # the first thirty that need the person, and every other card a stub: the ones it hides among them
    assert len(drawn) == UP_NEXT_SHOWN and set(drawn) == {"needs you"}
    assert len(drawn) + len(past) == 224 and any(s["status"] != "needs you" for s in past)
    more = sum(1 for s in past if s["status"] == "needs you")
    assert f">+{more} more up next</button>" in up
    assert f'data-of="224">({UP_NEXT_SHOWN + more} of 224)</span>' in up


def test_up_next_is_sent_whole_on_its_own_read_and_on_a_load_with_a_find(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    for path in ("/queue?part=1&open=up_next", "/queue?find=TD-1100"):
        up = _upnext(c.get(path).text)
        assert _past(up) is None and 'id="qmore"' not in up, path
        assert len(re.findall(r'class="qcard [^"]*" data-card=', up)) == 224, path
    # a `part=1` read with a find and no `open=up_next` (the archive read) is stubbed, its find judged before the cut
    part = c.get("/queue?part=1&win=month&find=TD-1299").text
    assert _past(part) is not None
    assert len(re.findall(r'class="qcard [^"]*" data-card=', _upnext(part))) == UP_NEXT_SHOWN


def _cards(n: int, repos=("s",), group: str = "up_next", base: int = 0) -> list[dict]:
    return [
        {"id": f"{repos[i % len(repos)]}#TD-{base + i}", "ids": [f"{repos[i % len(repos)]}#TD-{base + i}"],
         "rows": [], "repos": [repos[i % len(repos)]], "group": group,
         "status": "needs you" if i % 3 == 0 else "ready", "wants": {}, "find": ""}
        for i in range(n)
    ]  # fmt: skip


def _view(n: int, repos=("s",), waiting: int = 0) -> dict:
    cards, waits = _cards(n, repos), _cards(waiting, repos, "waiting", 1000)
    return {"up_next": cards, "upnext": [c["id"] for c in cards], "waiting": waits, "waits": [c["id"] for c in waits]}


NO_PICKS = {"filter": "", "team": [], "find": ""}


def test_a_load_of_thirty_five_cards_is_whole_and_a_reread_of_thirty_one_stubs_one():
    v = bound_queue(_view(35), NO_PICKS, {}, whole=False, load=True)
    assert v["past"] is None and len(v["up_next"]) == 35
    v = bound_queue(_view(31), NO_PICKS, {}, whole=False, load=False)
    assert [s["id"] for s in v["past"]] == ["s#TD-30"] and len(v["up_next"]) == 30 and v["more"] == 1
    v = bound_queue(_view(30), NO_PICKS, {}, whole=False, load=False)
    assert v["past"] is None  # nothing past the thirty: whole
    v = bound_queue(_view(36), NO_PICKS, {}, whole=False, load=True)
    assert len(v["past"]) == 6 and v["upnext"] == [f"s#TD-{i}" for i in range(36)]  # the whole order kept


def test_a_team_chip_draws_the_first_thirty_it_passes_each_at_its_place():
    v = bound_queue(_view(100, ("a", "b")), {**NO_PICKS, "team": ["b"]}, {}, whole=False, load=True)
    drawn = [c["id"] for c in v["up_next"]]
    assert drawn == [f"b#TD-{i}" for i in range(1, 61, 2)]  # b's first thirty, in the whole order
    assert {s["id"] for s in v["past"]} == {c for c in v["upnext"] if c not in drawn}
    assert v["more"] == 20  # b's cards past its thirtieth; a's stubs are hidden by the chip
    v = bound_queue(_view(100, ("a", "b")), {**NO_PICKS, "team": ["b"], "find": "x"}, {}, whole=False, load=True)
    assert [c["id"] for c in v["up_next"]] == drawn and v["more"] == 20  # a find picks no card and leaves every stub


def _director_view() -> dict:
    """A hundred cards, repos a and b in turn, every tenth (a's) carrying the director's open mail."""
    v = _view(100, ("a", "b"))
    for c in v["up_next"][::10]:
        c["wants"] = {"director": True}
    return v


def test_the_director_chip_beside_a_team_chip_draws_and_counts_its_cards_too():
    # TD-3293: a's cards with the director's open mail pass beside b's, drawn in the thirty and counted past it
    picks = {**NO_PICKS, "team": [DIRECTOR_PICK, "b"]}
    v = bound_queue(_director_view(), picks, {}, whole=False, load=True)
    passed = [i for i in range(100) if i % 2 or i % 10 == 0]
    assert [c["id"] for c in v["up_next"]] == [f"{'ab'[i % 2]}#TD-{i}" for i in passed[:UP_NEXT_SHOWN]]
    assert v["more"] == len(passed) - UP_NEXT_SHOWN
    assert any(s["director"] for s in v["past"])  # one of the director's is among those counted past the thirty
    # alone it passes the director's cards and no other
    v = bound_queue(_director_view(), {**NO_PICKS, "team": [DIRECTOR_PICK]}, {}, whole=False, load=True)
    assert [c["id"] for c in v["up_next"]] == [f"a#TD-{i}" for i in range(0, 100, 10)] and v["more"] == 0
    # and off, the director's mail passes nothing
    v = bound_queue(_director_view(), {**NO_PICKS, "team": ["b"]}, {}, whole=False, load=True)
    assert {c["repos"][0] for c in v["up_next"]} == {"b"} and v["more"] == 20


def test_the_switch_draws_up_nexts_first_thirty_it_passes_and_counts_the_rest():
    v = bound_queue(_view(100), {**NO_PICKS, "filter": "needs-you"}, {}, whole=False, load=True)
    assert [c["id"] for c in v["up_next"]] == [f"s#TD-{i}" for i in range(0, 90, 3)]  # every third needs the person
    assert len(v["past"]) == 70 and v["more"] == 4  # the stubs needing the person; the switch hides the others
    # within a chip it narrows: a card passes both
    v = bound_queue(
        _view(100, ("a", "b")), {**NO_PICKS, "team": ["b"], "filter": "needs-you"}, {}, whole=False, load=True
    )
    assert [c["id"] for c in v["up_next"]] == [f"b#TD-{i}" for i in range(3, 100, 6)] and v["more"] == 0


# ---- Waiting cut as Up next is, the page cut or whole as one (§4.5 screen 12 *Waiting*: *Only what is shown*;
# *Up next*: *A page is cut or whole as one*; TD-3330, design TD-3324) ----


def _cut(v: dict) -> tuple:
    """A cut view's shape: Up next drawn and stubbed, Waiting drawn and stubbed."""
    return len(v["up_next"]), len(v["past"] or ()), len(v["waiting"]), len(v["wpast"] or ())


def test_waiting_draws_its_first_ten_and_a_stub_for_each_of_the_rest():
    v = bound_queue(_view(40, waiting=45), NO_PICKS, {}, whole=False, load=True)
    assert [c["id"] for c in v["waiting"]] == [f"s#TD-{1000 + i}" for i in range(WAITING_SHOWN)]
    assert [s["id"] for s in v["wpast"]] == [f"s#TD-{1000 + i}" for i in range(WAITING_SHOWN, 45)]
    assert v["wmore"] == 35 and v["waits"] == [f"s#TD-{1000 + i}" for i in range(45)]  # the whole order kept
    assert all(set(s) == {"id", "ids", "done", "msgs", "repos", "status", "director", "keys"} for s in v["wpast"])


def test_the_switch_draws_waitings_first_ten_it_passes_each_at_its_place():
    v = bound_queue(_view(40, waiting=45), {**NO_PICKS, "filter": "needs-you"}, {}, whole=False, load=True)
    drawn = [c["id"] for c in v["waiting"]]
    assert drawn == [f"s#TD-{1000 + i}" for i in range(0, 30, 3)]  # every third needs the person
    assert {s["id"] for s in v["wpast"]} == {c for c in v["waits"] if c not in drawn}
    assert v["wmore"] == 5  # those needing the person past the ten; the rest are hidden by the switch


def test_a_page_is_sent_whole_only_where_every_group_is_within_its_whole_at():
    within = bound_queue(_view(UP_NEXT_WHOLE_AT, waiting=WAITING_WHOLE_AT), NO_PICKS, {}, whole=False, load=True)
    assert _cut(within) == (35, 0, 15, 0) and within["wmore"] == within["more"] == 0
    assert _cut(bound_queue(_view(35, waiting=12), NO_PICKS, {}, whole=False, load=True)) == (35, 0, 12, 0)
    # one group past its whole-at cuts both, each at its own n, however few are past it
    assert _cut(bound_queue(_view(35, waiting=16), NO_PICKS, {}, whole=False, load=True)) == (30, 5, 10, 6)
    assert _cut(bound_queue(_view(36, waiting=12), NO_PICKS, {}, whole=False, load=True)) == (30, 6, 10, 2)
    # the mixed load of the Done when: thirty-three Up next beside forty-three Waiting
    mixed = bound_queue(_view(33, waiting=43), NO_PICKS, {}, whole=False, load=True)
    assert _cut(mixed) == (30, 3, 10, 33)
    # a re-read without `open=up_next` keeps both cuts, so no drawn card comes back a stub
    again = bound_queue(_view(33, waiting=43), NO_PICKS, {}, whole=False, load=False)
    assert _cut(again) == _cut(mixed)
    assert [c["id"] for c in again["waiting"]] == [c["id"] for c in mixed["waiting"]]
    # `open=up_next` (and a load with a find, which app.py passes as `whole`) sends every group whole
    assert _cut(bound_queue(_view(33, waiting=43), NO_PICKS, {}, whole=True, load=False)) == (33, 0, 43, 0)


def test_a_stub_names_every_archived_row_and_mail_item_its_card_draws():
    from test_ui_queue import card, row

    top = row("s", "TD-10", "open")
    parent = row("s", "TD-11", "an archived parent", archived=True, parent="s#TD-10", depth=1)
    part = row("s", "TD-12", "its open part", parent="s#TD-11", depth=2)
    leaf = row("s", "TD-13", "a finished part", archived=True, parent="s#TD-10", depth=1)
    reading = {"cards": [card(top, [parent, part, leaf])], "other_work": [], "completed": [], "at": NOW.isoformat()}
    (c,) = queue_view(reading, NOW)["up_next"]
    assert sorted(up_next_stub(c)["done"]) == ["s#TD-11", "s#TD-13"]  # in place under an open part, and folded

    def item(mid: str, page: bool = True) -> dict:
        tag = f'<div class="mailrow" tabindex="0"{' data-page="/inbox/' + mid + '"' if page else ""} data-msg="{mid}">'
        return {"id": mid, "html": tag + "…</div>"}

    shaped = {
        "id": "s#TD-10",
        "ids": ["s#TD-10"],
        "rows": [],
        "repos": ["s"],
        "status": "needs you",
        "wants": {
            "decide": [item("m-1")],
            "do": [item("board:ab&amp;c", page=False)],
            "with_you": [],
            "answered": [],
            "read": {"fyi": [item("m-3")], "answered": [item("m-2")]},
            "director": True,
        },
    }
    st = up_next_stub(shaped)
    assert st["msgs"] == ["m-1"] and st["notes"] == ["m-2", "m-3"]  # a Read note is drawn on no Queue card
    assert st["keys"] == ["m-1", "board:ab&c"] and st["director"] is True and st["status"] == "needs you"


def test_the_queue_draws_waitings_first_ten_and_a_stub_for_each_of_the_rest(tmp_path, monkeypatch):
    """The Done when's seeded home of 45 Waiting cards: ten drawn, 35 stubs on `#qwaiting`, its `data-waiting` all
    45 in key order, every count whole, the line at Waiting's foot; `data-wpast` never on `#qcards`."""
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING)).get("/queue").text
    w, order, past = _waiting(html), _worder(html), _wpast(html)
    drawn = re.findall(r'class="qcard [^"]*" data-card="([^"]+)"', w)
    assert len(order) == WAITING and order == sorted(order, key=lambda q: int(q.rpartition("-")[2]))
    assert drawn == order[:WAITING_SHOWN] and [s["id"] for s in past] == order[WAITING_SHOWN:]
    assert f'Waiting <span class="qshare" data-of="{WAITING}">({WAITING})</span>' in w
    assert f'id="qwmore" title="read the rest of Waiting">+{WAITING - WAITING_SHOWN} more waiting</button>' in w
    assert any(m.startswith("m-group") for s in past for m in s["msgs"])  # a stub names its card's Decide items
    assert "data-wpast" not in _upnext(html)


@pytest.mark.parametrize("path", ["/queue?part=1&open=up_next", "/queue?find=TD-1100"])
def test_waiting_is_sent_whole_on_the_rest_and_on_a_load_with_a_find(tmp_path, monkeypatch, path):
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING)).get(path).text
    assert _wpast(html) is None and 'id="qwmore"' not in html and _past(html) is None
    assert len(re.findall(r'class="qcard [^"]*" data-card=', _waiting(html))) == WAITING
    assert len(_worder(html)) == WAITING


def test_with_no_up_next_card_waitings_stubs_order_and_line_are_on_its_own_group(tmp_path, monkeypatch):
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING, up_next=0)).get("/queue").text
    assert 'id="qcards"' not in html and "nothing is waiting to be picked" in html
    assert len(_wpast(html)) == WAITING - WAITING_SHOWN and len(_worder(html)) == WAITING
    assert f"+{WAITING - WAITING_SHOWN} more waiting</button>" in _waiting(html)


def test_fifteen_waiting_beside_thirty_five_up_next_are_sent_whole(tmp_path, monkeypatch):
    """Through the page: thirty-five Up next cards beside fifteen Waiting are sent whole; a sixteenth cuts both."""
    app = _app(tmp_path, monkeypatch, waiting=WAITING_WHOLE_AT, up_next=UP_NEXT_WHOLE_AT, day=COMPLETED_WHOLE_AT)
    html = TestClient(app).get("/queue").text
    assert len(re.findall(r'class="qcard [^"]*" data-card=', _upnext(html))) == UP_NEXT_WHOLE_AT
    assert _past(html) is None and _wpast(html) is None
    assert len(re.findall(r'class="qcard [^"]*" data-card=', _waiting(html))) == WAITING_WHOLE_AT
    app = _app(tmp_path, monkeypatch, waiting=WAITING_WHOLE_AT + 1, up_next=UP_NEXT_WHOLE_AT, day=COMPLETED_WHOLE_AT)
    html = TestClient(app).get("/queue").text
    assert len(_past(html)) == UP_NEXT_WHOLE_AT - UP_NEXT_SHOWN
    assert len(_wpast(html)) == WAITING_WHOLE_AT + 1 - WAITING_SHOWN


# ---- Recently completed's window cut as Up next is (§4.5 screen 12 *Recently completed*: *Only the window's newest
# thirty lines are sent*, *Which rule sends the lines*; TD-3331, design TD-3324) ----

LIVE_DAY = COMPLETED_DAY  # the live Queue's day lines on 2026-12-16


def _dpast(html: str) -> list | None:
    got = re.search(r"data-dpast='([^']*)'", html)
    if not got:
        return None
    return [{"n": 1, "repos": [s["ids"][0].partition("#")[0]]} | s for s in json.loads(unescape(got.group(1)))]


def _lines(html: str) -> list[str]:
    """The drawn completed lines' keys, in the page's order."""
    return re.findall(r'<div class="qdline[^"]*"[^>]*data-key="([^"]*)"', html)


def _day_count(html: str) -> str:
    """The heading's day count, as drawn."""
    return re.search(r'data-wv="day"> <span class="qshare" data-of="(\d+)">\(([^)]*)\)</span>', html).group(2)


def test_the_day_window_of_98_lines_draws_thirty_and_a_stub_for_each_of_the_rest(tmp_path, monkeypatch):
    """The Done when's seeded home: thirty lines and 68 stubs, newest first, every count whole, the line under the
    thirtieth; under the switch no line is drawn and no *+n more completed*."""
    c = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING, day=LIVE_DAY))
    html = c.get("/queue").text
    drawn, past = _lines(html), _dpast(html)
    assert len(drawn) == COMPLETED_SHOWN and len(past) == LIVE_DAY - COMPLETED_SHOWN
    assert all(set(st) == {"key", "ids", "n", "repos", "w"} for st in past)
    assert all("day" in st["w"] for st in past) and not set(drawn) & {st["key"] for st in past}
    whole = c.get("/queue?part=1&open=up_next").text
    assert _lines(whole) == drawn + [st["key"] for st in past]  # newest first, the stubs after the thirty
    entries = sum(st["n"] for st in past) + sum(int(n) for n in re.findall(r'class="qdline[^"]*" data-n="(\d+)"', html))
    assert _day_count(html) == str(entries) == _day_count(whole)
    assert f">Day ({entries})</button>" in html  # the window picker's count, whole
    more = f'id="qdmore" title="read the rest of Recently completed">+{LIVE_DAY - COMPLETED_SHOWN} more completed'
    assert more in html
    switch = c.get("/queue?filter=needs-you").text
    assert (
        _lines(switch) == []
        and len(_dpast(switch)) == LIVE_DAY
        and 'id="qdmore"' not in switch.replace('qmore qoff" type="button" id="qdmore"', "")
    )


@pytest.mark.parametrize(
    "path",
    [
        "/queue?find=TD-1100",  # a load with a find
        "/queue?part=1&open=up_next",  # the rest
        "/queue?part=1&open=up_next&filter=needs-you",  # the rest with the switch on: the switch loses
        "/queue?filter=needs-you&find=x",  # a load with the switch and a find: the find wins
    ],
)
def test_a_whole_reading_sends_every_line_whatever_the_switch(tmp_path, monkeypatch, path):
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING, day=LIVE_DAY)).get(path).text
    assert _dpast(html) is None and 'id="qdmore"' not in html
    assert len(_lines(html)) == LIVE_DAY


def test_the_archive_read_sends_the_lines_whole_and_stubs_the_cards(tmp_path, monkeypatch):
    html = (
        TestClient(_app(tmp_path, monkeypatch, waiting=WAITING, day=LIVE_DAY))
        .get("/queue?part=1&win=month&find=TD-60100")
        .text
    )
    assert _dpast(html) is None and _past(html) is not None and _wpast(html) is not None
    assert len(_lines(html)) == LIVE_DAY + COMPLETED_WEEK  # the month's every line


def test_a_wider_windows_read_on_a_stubbed_page_is_cut_however_few_are_past(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING, day=10))
    week = c.get("/queue?part=1&win=week").text
    assert len(_lines(week)) == COMPLETED_SHOWN and len(_dpast(week)) == 10 + COMPLETED_WEEK - COMPLETED_SHOWN
    assert all("week" in st["w"] for st in _dpast(week))


def test_no_lines_find_text_repeats_a_word(tmp_path, monkeypatch):
    html = TestClient(_app(tmp_path, monkeypatch, waiting=WAITING, day=LIVE_DAY)).get("/queue?find=TD-1100").text
    finds = [unescape(f) for f in re.findall(r'<div class="qdline[^"]*"[^>]*data-find="([^"]*)"', html)]
    assert len(finds) == LIVE_DAY
    for f in finds:
        words = f.split()
        assert len(words) == len(set(words)), f
    # each entry's id still found, whole and bare
    assert (
        "samscrape#td-60000" in finds[-1].split()
        and "td-60000" in finds[-1].split()
        or any("td-60000" in f.split() for f in finds)
    )


def _line(n: int, repo: str = "s", hours: float = 1.0) -> dict:
    wins = ["4h", "day", "week", "month"] if hours <= 4 else ["day", "week", "month"] if hours <= 24 else ["month"]
    return {"kind": "card", "show": f"{repo}#TD-{9000 + n}", "ids": [f"{repo}#TD-{9000 + n}"], "repo": repo,
            "n": 1, "wins": wins, "off": False, "find": ""}  # fmt: skip


def _lview(n: int, waiting: int = 0, day: int = 0, repos=("s",)) -> dict:
    v = _view(n, waiting=waiting)
    lines = [_line(i, repos[i % len(repos)]) for i in range(day)]
    v["completed"] = {"lines": lines, "counts": {}, "sent": list(lines), "loaded": "day"}
    return v


def _cut3(v: dict) -> tuple:
    return (*_cut(v), len(v["completed"]["sent"]), len((v["completed"].get("past")) or ()))


def test_the_day_window_is_a_term_of_the_pages_judgement():
    # thirty-five Up next, fifteen Waiting and thirty-five lines: whole
    assert _cut3(bound_queue(_lview(35, 15, 35), NO_PICKS, {}, whole=False, load=True)) == (35, 0, 15, 0, 35, 0)
    # thirty-one, twelve and forty: every group cut, each at its own n
    assert _cut3(bound_queue(_lview(31, 12, 40), NO_PICKS, {}, whole=False, load=True)) == (30, 1, 10, 2, 30, 10)
    # a thirty-sixth line alone cuts the page
    assert _cut3(bound_queue(_lview(20, 5, 36), NO_PICKS, {}, whole=False, load=True)) == (20, 0, 5, 0, 30, 6)
    # a re-read cuts the lines however few are past the thirty
    assert _cut3(bound_queue(_lview(20, 5, 31), NO_PICKS, {}, whole=False, load=False)) == (20, 0, 5, 0, 30, 1)


def test_the_rules_that_send_the_lines_in_their_order():
    switch = {**NO_PICKS, "filter": "needs-you"}
    # a whole reading: every line, the switch on or off
    v = bound_queue(_lview(40, 0, 40), switch, {}, whole=True, load=False)
    assert len(v["completed"]["sent"]) == 40 and v["completed"]["past"] is None
    # any other request with a find: the lines whole, the cards stubbed
    v = bound_queue(_lview(40, 0, 40), {**switch, "find": "x"}, {}, whole=False, load=False)
    assert len(v["completed"]["sent"]) == 40 and v["completed"]["past"] is None and v["past"]
    # then the switch: every line a stub, none drawn, no line under them
    v = bound_queue(_lview(40, 0, 40), switch, {}, whole=False, load=True)
    assert v["completed"]["sent"] == [] and len(v["completed"]["past"]) == 40 and v["completed"]["more"] == 0
    # else the newest thirty
    v = bound_queue(_lview(40, 0, 40), NO_PICKS, {}, whole=False, load=True)
    assert [ln["show"] for ln in v["completed"]["sent"]] == [f"s#TD-{9000 + i}" for i in range(30)]
    assert v["completed"]["more"] == 10


def test_a_team_chip_draws_the_newest_thirty_lines_its_repos_pass():
    from shiftlead.ui.queue import apply_picks

    v = _lview(40, 0, 100, repos=("a", "b"))
    v["completed"]["lines"] = v["completed"]["sent"]
    for c in [*v["up_next"], *v["waiting"]]:
        c["off"] = False
    picks = {**NO_PICKS, "team": ["b"]}
    apply_picks(v, picks, {})
    v = bound_queue(v, picks, {}, whole=False, load=True)
    drawn = [ln["show"] for ln in v["completed"]["sent"]]
    assert drawn == [f"b#TD-{9000 + i}" for i in range(1, 61, 2)]  # b's newest thirty
    past = v["completed"]["past"]
    assert len(past) == 70 and v["completed"]["more"] == 20  # b's lines past its thirtieth; a's hidden by the chip
