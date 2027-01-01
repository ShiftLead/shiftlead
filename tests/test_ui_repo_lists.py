"""TD-4775 (design §4.5 *Responsiveness*, *The Repo page's own time* item 2): a Repo page re-reads its lists only where
an event names its repo in `lists` or its repo's part of the kept rows moved, and the re-read brings only the boxes
that moved."""

# ruff: noqa: F811 — the fixtures are imported by name and taken as parameters

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import pathlib
import re
import shutil
import subprocess
from datetime import timedelta

import pytest
from conftest import scratch_dir
from fastapi.testclient import TestClient
from test_rank_per_repo import _two
from test_ui_repo_own_time import PAGE, asked_of, on_the_repo, run_of  # noqa: F401
from test_ui_sessions_own_time import NOW, Page, app, ask, built, home, member, reading, until  # noqa: F401

from sessionorc import rank
from sessionorc.models import Session
from shiftlead.ui import listnews, repo_boxes
from shiftlead.ui import rows as rows_mod
from shiftlead.ui.common import part_etag

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

UI = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui"


@pytest.fixture
def two(home, monkeypatch, tmp_path):
    """The home with a second registered repo, `other`, no team's, and no rows' keeper in the way of the events."""
    monkeypatch.setattr(rows_mod, "KEEP", False)
    other = str(tmp_path / "other")
    home.other = other
    home.repos[other] = {**reading(other), "name": "other", "n": 1}
    return home


def lists_of(page: Page) -> list[list[str]]:
    return [e["lists"] for e in page.got if "lists" in e]


def joined(page: Page) -> list[list[str]]:
    return [e["lists"] for e in page.got if e.get("event") == "joined"]


class Stream:
    """A full stream of a seeded run, joined as a page asked for after the seeding is."""

    def __init__(self, c: TestClient) -> None:
        self.c = c

    def __enter__(self):
        with self.c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
        asked = asked_of(self.c.get(PAGE).text)
        self.ctx = self.c.websocket_connect(f"/events?asked={asked}")
        ws = self.ctx.__enter__()
        self.page = Page(ws)
        assert until(self.page.groups)
        self.settle()
        self.page.got.clear()
        return self

    def __exit__(self, *a):
        return self.ctx.__exit__(*a)

    def settle(self) -> None:
        run = run_of(self.c)
        assert until(lambda: not len(run.waiting))
        asyncio.run(asyncio.sleep(0.3))


@pytest.fixture
def stream(two):
    with TestClient(app()) as c, Stream(c) as s:
        s.home = two
        yield s


def push(s: Stream, ev: dict) -> list[list[str]]:
    s.page.got.clear()
    s.home.push(ev)
    s.settle()
    return lists_of(s.page)


def session(home, sid: str, **kw) -> dict:
    s = {**next((x for x in home.fleet if x["id"] == sid), member(sid, home.root)), **kw}
    home.fleet = [x for x in home.fleet if x["id"] != sid] + [s]
    return {"event": "session", "session": s}


# -- what an event names ---------------------------------------------------------------------------

READ = {
    "name": "renamed",
    "role": "designer",
    "state": "working",
    "unattended": False,
    "seat": {"trigger": "asks"},
    "git": {"branch": "td301"},
    "progress": [{"ref": "TD-301", "status": "claimed", "at": NOW}],
    "waits_on": ["TD-301"],
    "review_pr": 811,
    "lane": ["TD-301"],
    "out_of_work": True,
    "suspended": True,
    "closed_for": {"why": "sit_out"},
    "subagents_live": True,
    "shells_live": True,
    "shells": [{"cmd": "sleep 9", "since": NOW}],
}


@pytest.mark.parametrize("field", sorted(READ))
def test_a_field_the_lists_read_names_the_records_repo(stream, field):
    assert push(stream, session(stream.home, "g2", **{field: READ[field]})) == [["samscrape"]]


@pytest.mark.parametrize("field,value", [("tail", ["a line"]), ("context", {"tokens": 5}), ("git", {"dirty": True})])
def test_a_delta_the_lists_do_not_read_names_none(stream, field, value):
    assert push(stream, session(stream.home, "g2", **{field: value})) == []


# values a field is tried with, over what the record holds; `PLAIN` covers a field with none of its own
SHELL = {"cmd": "sleep 9", "since": NOW}
CHANGES = {
    "git": [{"branch": "td301"}, {"branch": "td302", "dirty": True}, {"branch": "td302", "unpushed": 3}],
    "shells": [[SHELL, SHELL], []],
    "subagents": [2, 0],
    "state": ["working", "exited", "needs-you"],
}
PLAIN = [True, False, "x", NOW, {"at": NOW, "why": "w"}, [], None]
# an idle grinder with a claim, its own subagent and shell there to be read as live, and one already drawn *working*
IDLE = {
    "role": "grinder",
    "git": {"branch": "td302"},
    "progress": [{"ref": "TD-301", "status": "claimed", "at": NOW}],
    "subagents": 1,
    "shells": [SHELL],
    "subagents_live": False,
    "shells_live": False,
}
SHAPES = {"idle": IDLE, "own subagent": {**IDLE, "subagents_live": True}, "own shell": {**IDLE, "shells_live": True}}


class _Reads(dict):
    """A record, or its view, that notes each field read off it."""

    def __init__(self, d: dict, seen: set) -> None:
        super().__init__(d)
        self.seen = seen

    def get(self, k, default=None):
        self.seen.add(k)
        return super().get(k, default)

    def __getitem__(self, k):
        self.seen.add(k)
        return super().__getitem__(k)

    def __contains__(self, k):
        self.seen.add(k)
        return super().__contains__(k)


def _tried(digests, base: dict, rec: dict, k: str) -> tuple[str, object]:
    """`k` changed to each value in turn: `("", None)` where no change moves a box, `("missed", value)` for the first
    move the events run would not name, else `("named", None)`."""
    found = ""
    for v in CHANGES.get(k, []) + PLAIN:
        if v == rec.get(k):
            continue
        changed = {**rec, k: v}
        try:
            after = digests(changed)
        except Exception:  # noqa: BLE001 — a value of a shape the record never carries
            continue
        if after is None or after == base:
            continue
        if not listnews.moved_lists(rec, changed):
            return "missed", v
        found = "named"
        if k in listnews.LIST_KEYS and k not in ("git", "shells"):
            break  # compared whole: every other change of it is named too
    return found, None


def test_every_field_the_pages_draw_reads_that_moves_a_list_is_named(two, monkeypatch):
    """The page's own part, drawn over records that note each field read: each of those changed in turn, and every
    change that moves a box's digest is one the events run names the repo for."""
    from shiftlead.ui import app as ui

    org = pathlib.Path(two.root).parent / "home" / "org.yml"
    org.write_text(org.read_text().replace("  grind:\n", "  grind:\n    flows: [build-review]\n", 1))
    seen: set = set()
    real_view, fake = ui.view, ui.LocalClient
    real_call = fake.call

    async def call(self, method, **kw):
        if method == "list":
            return [_Reads(s, seen) for s in two.fleet]
        return await real_call(self, method, **kw)

    monkeypatch.setattr(fake, "call", call)
    monkeypatch.setattr(ui, "view", lambda s, *a, **k: _Reads(real_view(s, *a, **k), seen))
    moved: set[str] = set()
    missed = []
    with TestClient(app()) as c:

        def digests(rec: dict) -> dict | None:
            two.fleet = [rec]
            got = c.get(PAGE + "?part=1")
            if got.status_code != 200:  # a value of a shape the record never carries
                return None
            return dict(re.findall(r'data-box="([^"]+)" data-have="([^"]+)"', got.text))

        for shape, extra in SHAPES.items():
            rec = member("g2", two.root, **extra)
            seen.clear()
            base = digests(rec)
            assert ">grind:</span> g2 · " in c.get(PAGE).text, "a column's heading names it"
            # the fields a record carries, of those the draw read: the rest are the view's own words
            carried = {f.name for f in dataclasses.fields(Session)} | set(rec)
            for k in sorted((seen & carried) - {"id"}):
                got, value = _tried(digests, base, rec, k)
                if got:
                    moved.add(k)
                if got == "missed":
                    missed.append((shape, k, value))
    assert not missed, missed
    assert {"name", "state", "role", "out_of_work", "subagents_live", "shells_live", "shells"} <= moved, moved


def test_the_heading_is_moved_by_whether_its_own_work_is_live_not_by_how_much():
    rec = {**IDLE, "subagents_live": True, "shells_live": True}
    assert not listnews.moved_lists(rec, {**rec, "subagents": 5, "shells": [SHELL, SHELL]})
    assert listnews.moved_lists(rec, {**rec, "shells": []})


@pytest.mark.parametrize("how", ["new", "ends", "gone", "moves", "serviced", "doing"])
def test_the_repo_is_named_once_and_a_repo_not_its_own_never(stream, how):
    h = stream.home
    if how == "new":  # no card drawn yet
        ev = session(h, "g9")
        want = [["samscrape"]]
    elif how == "ends":  # one with no team
        push(stream, session(h, "n1", team="", repo=h.root))
        ev = session(h, "n1", state="exited")
        want = [["samscrape"]]
    elif how == "gone":
        ev = {"event": "gone", "id": "g2"}
        want = [["samscrape"]]
    elif how == "moves":  # to a team of another repo, whose page reads too
        h.org_other = True
        ev = session(h, "g2", team="", repo=h.other)
        want = [["other", "samscrape"]]
    elif how == "serviced":  # a session in another checkout whose team services this repo
        ev = session(h, "g9", repo=h.other)
        want = [["other", "samscrape"]]
    else:
        ev = {"event": "doing", "team": "grind", "entry": {"id": "g2", "text": "reading", "at": NOW}}
        want = [["samscrape"]]
    assert push(stream, ev) == want


def test_the_same_changes_in_another_repo_name_it_alone(stream):
    h = stream.home
    assert push(stream, session(h, "n1", team="", repo=h.other)) == [["other"]]
    assert push(stream, session(h, "n1", state="exited")) == [["other"]]
    assert push(stream, {"event": "gone", "id": "n1"}) == [["other"]]


def test_a_repos_event_names_its_repo_only_where_the_reading_says_more(stream):
    h = stream.home
    held = h.repos[h.root]
    same = {**held, "n": 9, "at": "2030-01-01T00:00:00Z"}
    assert push(stream, {"event": "repos", "root": h.root, "repo": same}) == []
    prs = copy.deepcopy(held["prs"])
    prs["open"].append({"number": 900, "title": "another", "created": NOW, "checks": "red", "red_since": NOW})
    assert push(stream, {"event": "repos", "root": h.root, "repo": {**held, "prs": prs}}) == [["samscrape"]]
    closed = {**held, "prs": {**prs, "open": []}}
    assert push(stream, {"event": "repos", "root": h.root, "repo": closed}) == [["samscrape"]]
    other = {**h.repos[h.other], "prs": {"open": []}}
    assert push(stream, {"event": "repos", "root": h.other, "repo": other}) == [["other"]]
    assert push(stream, {"event": "repos", "root": h.other, "repo": None}) == [["other"]]


# -- a stream that joins ---------------------------------------------------------------------------


def test_a_claim_moved_between_a_load_and_its_join_is_named_once(two):
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
        asked = asked_of(c.get(PAGE).text)
        two.push(session(two, "g2", progress=READ["progress"]))
        assert until(lambda: not len(run_of(c).waiting))
        asyncio.run(asyncio.sleep(0.3))
        with c.websocket_connect(f"/events?asked={asked}") as ws:
            page = Page(ws)
            assert until(page.groups)
            assert until(lambda: joined(page))
            assert joined(page) == [["samscrape"]]


def test_a_join_with_nothing_named_since_says_nothing(two):
    with TestClient(app()) as c, Stream(c) as s:
        s.settle()
        assert joined(s.page) == []
        asked = asked_of(c.get(PAGE).text)
        with c.websocket_connect(f"/events?asked={asked}") as ws:
            page = Page(ws)
            assert until(page.groups)
            s.settle()
            assert joined(page) == []


def test_the_first_page_of_a_new_run_is_told_to_read_every_repo(two):
    with TestClient(app()) as c:
        asked = asked_of(c.get(PAGE).text)
        with c.websocket_connect(f"/events?asked={asked}") as ws:
            page = Page(ws)
            assert until(page.groups)
            assert until(lambda: joined(page))
            assert joined(page) == [["other", "samscrape"]]


# -- the kept rows by repo -------------------------------------------------------------------------

ROOTS = {"r": "/repos/r", "o": "/repos/o"}


def card(qid: str, repo: str, **kw) -> dict:
    return {
        "id": qid,
        "repos": [repo],
        "group": "up_next",
        "place": 3,
        "places": [{"repo": repo, "n": 1}],
        "top": {"qid": qid, "repo": repo, "id": qid.split("#")[1], "title": "t", "holder": None,
                "synopsis": {"sha": "a1", "text": "s"}},
        "rows": [],
        **kw,
    }  # fmt: skip


class Built:
    """A rows build whose readings a test moves."""

    def __init__(self) -> None:
        self.q, self.rank, self.whole = 1, 1, True
        self.lists = {root: {"lists": [{"key": "pickable", "rows": [{"id": "TD-1"}]}]} for root in ROOTS.values()}
        self.board = [{"id": "b1", "root": "/repos/r", "title": "do"}, {"id": "b2", "root": "/repos/o", "title": "do"}]
        self.cards = [card("r#TD-1", "r"), card("o#TD-2", "o")]
        self.present = (False, False)

    async def __call__(self) -> dict:
        return copy.deepcopy(
            {
                "counts": {"n": {}, "rev": 1, "rank": self.rank, "q": self.q},
                "whole": self.whole,
                "queue": {"cards": self.cards},
                "roots": ROOTS,
                "lists": self.lists,
                "board": (self.board, ""),
                "people": {"person": {"ledger": {"groups": []}}},
            }
        )

    def keeper(self) -> rows_mod.RowsKeeper:
        return rows_mod.RowsKeeper(
            self,
            client=lambda: None,
            present=lambda got, keys: self.present,
            repo_parts=lambda got, queue: listnews.repo_parts(got, queue, got["roots"], "person"),
        )


def move(change, *, q: bool = True) -> tuple[bool, bool, bool]:
    """Two builds, `change` between them: whether `rev` moved, and `r`'s number and `o`'s."""

    async def run():
        b = Built()
        k = b.keeper()
        assert await k.build_once()
        rev, was = k.rev, dict(k.repo_revs)
        change(b)
        if q:
            b.q += 1
        assert await k.build_once()
        return k.rev > rev, k.repo_revs["r"] != was["r"], k.repo_revs["o"] != was["o"]

    return asyncio.run(run())


OTHERS = {
    "ledger rows": lambda b: b.lists["/repos/o"]["lists"][0]["rows"].append({"id": "TD-9"}),
    "board rows": lambda b: b.board[1].update(title="more"),
    "a holder": lambda b: b.cards[1]["top"].update(holder={"id": "x"}),
    "its place above": lambda b: b.cards[1].update(places=[{"repo": "o", "n": 2}], place=1),
}


@pytest.mark.parametrize("what", sorted(OTHERS))
def test_another_repos_change_moves_rev_and_not_this_repos_number(what):
    assert move(OTHERS[what]) == (True, False, True)


@pytest.mark.parametrize(
    "what",
    [
        lambda b: b.lists["/repos/r"]["lists"][0]["rows"].append({"id": "TD-9"}),
        lambda b: b.board[0].update(title="more"),
        lambda b: b.cards[0]["top"].update(holder={"id": "x"}),
        lambda b: b.cards[0].update(places=[{"repo": "r", "n": 2}]),
    ],
)
def test_this_repos_own_change_moves_its_number_alone(what):
    assert move(what) == (True, True, False)


def test_a_card_that_holds_an_entry_of_both_moves_both():
    def both(b):
        b.cards.append(card("r#TD-3", "r", repos=["r", "o"]))

    assert move(both) == (True, True, True)


@pytest.mark.parametrize(
    "what",
    [
        lambda b: b.lists["/repos/r"]["lists"][0]["rows"][0].update(age="2m"),
        lambda b: b.cards[0]["top"].update(age="2m"),
    ],
)
def test_a_word_the_clock_moved_moves_no_number(what):
    assert move(what, q=False)[1:] == (False, False)  # `rev` is this keeper's default compare's, clock and all


def test_a_repos_part_holds_the_builds_own_lists_and_no_copy_of_them():
    got = {"lists": {"/repos/r": {"lists": [{"key": "pickable", "rows": []}]}}}
    assert listnews.repo_parts(got, None, {"r": "/repos/r"}, "person")["r"]["lists"] is got["lists"]["/repos/r"]


def test_the_minutes_build_with_nothing_moved_moves_none():
    assert move(lambda b: None, q=False) == (False, False, False)


CARD_FIELDS = ["group", "places", "would_be", "wait", "ids", "order", "status", "new", "id", "repos"]
ROW_FIELDS = ["qid", "title", "holder", "priority", "state", "archived", "after", "id", "repo", "design", "synopsis"]


@pytest.mark.parametrize("field", CARD_FIELDS + [f"top.{f}" for f in ROW_FIELDS] + [f"rows.{f}" for f in ROW_FIELDS])
def test_every_field_of_a_card_and_a_row_the_page_draws_moves_the_number(field):
    base = card("r#TD-1", "r", rows=[{"qid": "r#TD-4", "title": "u"}])
    moved = copy.deepcopy(base)
    value: object = [{"repo": "r", "n": 7}] if field in ("places", "would_be") else "changed"
    if field == "repos":
        value = ["r", "z"]
    if field.startswith("top."):
        moved["top"][field[4:]] = value
    elif field.startswith("rows."):
        moved["rows"][0][field[5:]] = value
    else:
        moved[field] = value
    a, b = (listnews.repo_parts({}, {"cards": [c]}, {"r": "/repos/r"}, "person") for c in (base, moved))
    assert a != b


def test_what_is_left_out_is_what_the_page_draws_nowhere():
    base = card("r#TD-1", "r")
    moved = copy.deepcopy(base)
    moved.update(place=9, places=[{"repo": "r", "n": 1}, {"repo": "z", "n": 4}])
    moved["top"]["synopsis"]["sha"] = "b2"
    a, b = (listnews.repo_parts({}, {"cards": [c]}, {"r": "/repos/r"}, "person") for c in (base, moved))
    assert a == b


@pytest.mark.parametrize("why", ["first build", "a queue event with no q", "a moved rank serial", "a standing hold"])
def test_a_build_that_cannot_say_whose_rows_moved_moves_every_number(why):
    async def run():
        b = Built()
        k = b.keeper()
        assert await k.build_once()
        if why == "first build":
            return dict(k.repo_revs), {}
        was = dict(k.repo_revs)
        if why == "a queue event with no q":
            k._heard({"event": "queue"})
        elif why == "a moved rank serial":
            b.rank += 1
        else:
            b.present = (False, True)
            k.hold([("id", "m-1")], k.press())
        assert await k.build_once()
        return dict(k.repo_revs), was

    now, was = asyncio.run(run())
    assert set(now) == {"r", "o"} and all(now[n] != was.get(n) for n in now)


def test_a_build_that_is_not_whole_leaves_its_repos_moves_to_the_next_whole_one():
    async def run():
        b = Built()
        k = b.keeper()
        assert await k.build_once()
        was = dict(k.repo_revs)
        b.whole, b.q = False, 2
        b.board[0]["title"] = "moved"
        assert await k.build_once()
        assert k.repo_revs == was
        b.whole = True
        b.board[1]["title"] = "moved too"
        b.q = 3
        assert await k.build_once()
        assert k.repo_revs["r"] != was["r"] and k.repo_revs["o"] != was["o"]

    asyncio.run(run())


def test_a_repos_number_that_moves_with_neither_revision_is_still_sent():
    """A hold ending over a row of the Inbox part alone in a build that is not whole: the numbers move at the next
    whole build, which moves neither `rev` nor `inbox_rev`, and its `rows` event says them."""

    async def run():
        b = Built()
        k = b.keeper()
        assert await k.build_once()
        sent: list[dict] = []

        async def push(msg):
            sent.append(copy.deepcopy(msg))

        k._push = push
        b.whole, b.present = False, (True, False)
        k.hold([("id", "m-1")], k.press())
        assert await k.build_once()
        was, revs, sent[:] = dict(k.repo_revs), (k.rev, k.inbox_rev), []
        b.whole = True
        assert await k.build_once()
        assert (k.rev, k.inbox_rev) == revs and k.repo_revs["r"] != was["r"]
        assert sent == [{"event": "rows", "rev": k.rev, "inbox": k.inbox_rev, "repos": k.repo_revs}]
        sent.clear()
        assert await k.build_once()
        assert sent == [], "a build with nothing moved says nothing"

    asyncio.run(run())


# -- the boxes -------------------------------------------------------------------------------------


def box(key: str, inner: str) -> str:
    return f'{repo_boxes.boxmark(key)}<div class="x">{inner}</div>{repo_boxes.boxend()}'


def test_a_reader_with_no_digests_is_answered_whole_and_one_with_them_only_what_moved():
    html = box("debt", "h " + box("col-a", "one") + box("col-b", "two")) + box("doing", "d")
    whole = repo_boxes.boxed(html)
    assert whole.count("data-box=") == 4 and "one" in whole and "<!--" not in whole
    have = dict(re.findall(r'data-box="([^"]+)" data-have="([^"]+)"', whole))
    assert repo_boxes.boxed(html, have) == ""
    moved = repo_boxes.boxed(html.replace("two", "2"), have)
    assert "col-b" in moved and "col-a" not in moved and "debt" not in moved and "doing" not in moved
    section = repo_boxes.boxed(html.replace("h ", "H "), have)
    assert 'data-box="debt"' in section and "one" in section and "two" in section and "doing" not in section
    gone = repo_boxes.boxed(box("debt", "h " + box("col-a", "one")) + box("doing", "d"), have)
    assert 'data-box="debt"' in gone and "col-b" not in gone, "a column coming or going moves the section"


def test_text_a_page_draws_is_no_mark():
    assert repo_boxes.boxed("<p><!--box-nope:x--></p>") == "<p><!--box-nope:x--></p>"


def test_a_moved_age_does_not_move_a_digest():
    a = '<span class="dage meta" data-doing-at="2026-01-01T00:00:00Z">5m</span>'
    assert part_etag(a.encode()) == part_etag(a.replace("5m", "1h").encode())


@pytest.fixture
def seeded_part(two, monkeypatch):
    """The part of a repo with Doing rows, an open and a red PR, a closed entry and a live divider with a promote."""
    from shiftlead.ui import app as ui

    r = two.repos[two.root]
    r["prs"]["open"].append(
        {"number": 900, "title": "another", "created": NOW, "checks": "red", "red_since": NOW, "author": "eye"}
    )
    r["ledger"]["entries"] = [
        {"id": "TD-222", "title": "decide it", "for_page": "for-you", "kind": "decision", "owner": "grinder",
         "priority": "medium", "blocked_by": ["decision (paul)"], "pickable": "no"},
    ]  # fmt: skip
    r["homes"] = {"band": {"homes": [{"name": "laptop", "this": False, "seen": NOW, "teams": {}, "entries": 1}]}}
    two.entries = [{**ask("g3"), "closed_at": NOW, "closed_reason": "replied"}]
    r["completed"] = [{"id": "TD-8", "title": "done", "closed": NOW, "sha": "a" * 40, "pr": 5}]
    two.host = {
        "promotes": {
            "samscrape": {
                "root": two.root,
                "live": "a" * 40,
                "pending": [],
                "promoted": {"by": "auto", "at": NOW, "subject": "x (#2)"},
            }
        }
    }
    clock = {"now": ui.datetime.now(ui.UTC)}

    class Then(ui.datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz) if tz else clock["now"].replace(tzinfo=None)

    monkeypatch.setattr(ui, "datetime", Then)
    return two, clock


def test_the_part_drawn_a_minute_and_an_hour_apart_has_equal_digests(seeded_part):
    two, clock = seeded_part
    with TestClient(app()) as c:

        def digests() -> dict:
            html = c.get(PAGE + "?part=1").text
            return dict(re.findall(r'data-box="([^"]+)" data-have="([^"]+)"', html))

        html = c.get(PAGE).text
        assert "answered — waiting on g3" in html and "homeline" in html, "the answered row and the second home"
        first = digests()
        assert {"head", "size", "debt", "waiting", "doing", "col-review", "col-merged"} <= set(first)
        for later in (timedelta(minutes=1), timedelta(hours=1)):
            clock["now"] += later
            assert digests() == first


def test_a_reread_with_nothing_moved_sends_no_box_and_a_doing_line_sends_doing(two):
    with TestClient(app()) as c:
        first = c.get(PAGE + "?part=1").text
        have = ",".join(f"{k}:{d}" for k, d in re.findall(r'data-box="([^"]+)" data-have="([^"]+)"', first))
        assert "data-box" not in c.get(PAGE, params={"part": "1", "have": have}).text
        two.doing["grind"].insert(0, {"id": "g2", "text": "a new line", "at": NOW})
        got = c.get(PAGE, params={"part": "1", "have": have}).text
        assert 'data-box="doing"' in got and "a new line" in got and 'data-box="waiting"' not in got


def test_another_repos_card_moved_in_up_next_leaves_this_pages_columns_as_they_were(two, monkeypatch):
    from shiftlead.ui import app as ui

    two.repos[two.root]["ledger"]["entries"] = [
        {"id": f"TD-{n}", "title": "t", "for_page": "pickable", "kind": "build", "owner": "grinder",
         "priority": "medium", "blocked_by": [], "pickable": "yes"}
        for n in (1, 2)
    ]  # fmt: skip

    def queued(qid: str, repo: str, place: int) -> dict:
        top = {"qid": qid, "repo": repo, "id": qid.split("#")[1], "title": "t", "state": "", "holder": None}
        return {"id": qid, "repos": [repo], "group": "up_next", "place": place, "places": [], "top": top, "rows": []}

    order = ["samscrape#TD-1", "other#TD-7", "other#TD-8", "samscrape#TD-2"]
    fake = ui.LocalClient
    real = fake.call

    async def call(self, method, **kw):
        if method == "queue":
            cards = [queued(q, q.split("#")[0], n) for n, q in enumerate(order, 1)]
            return {"cards": cards, "completed": [], "other_work": [], "at": None}
        return await real(self, method, **kw)

    monkeypatch.setattr(fake, "call", call)
    with TestClient(app()) as c:

        def columns() -> dict:
            html = c.get(PAGE + "?part=1").text
            assert "samscrape#TD-2" in html and "data-uprank" in html
            return {k: d for k, d in re.findall(r'data-box="([^"]+)" data-have="([^"]+)"', html) if "col-" in k}

        was = columns()
        order[:] = ["other#TD-8", "samscrape#TD-1", "samscrape#TD-2", "other#TD-7"]
        assert columns() == was
        order[:] = ["samscrape#TD-2", "samscrape#TD-1", "other#TD-7", "other#TD-8"]
        assert columns() != was, "a move of this repo's own is seen"


# -- the move's neighbours -------------------------------------------------------------------------


def test_a_move_on_the_repos_page_lands_where_it_did(tmp_path):
    """⤒ names the column's first card as `next` alone, past the last its last as `prev` alone: the home lands the card
    where it lands with the old whole-order neighbour beside them."""
    cards = _two(tmp_path)
    for move_id, scope, old, new in (
        ("b#TD-006", "b", ("a#TD-001", "b#TD-002"), (None, "b#TD-002")),
        ("a#TD-001", "a", ("a#TD-005", "b#TD-006"), ("a#TD-005", None)),
    ):
        got = [rank.intent(cards, [move_id], p, n, "person", NOW, scope=scope) for p, n in (old, new)]
        assert got[0] is not None and got[1] is not None
        landed = []
        for it in got:
            moved = copy.deepcopy(cards)
            rank.derive(it, moved, keys := {})
            landed.append([c["id"] for c in rank.order(moved, keys)])
        assert landed[0] == landed[1] != [c["id"] for c in rank.order(cards)]


# -- the page --------------------------------------------------------------------------------------

PROBE = r"""
const fs = require("fs");
const noop = () => {};
const el = (extra) => Object.assign({ dataset: {}, style: {}, hidden: false, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false }, contains: () => true,
  querySelector: () => null, querySelectorAll: () => [] }, extra);
global.window = {};
global.document = el({ documentElement: el(), body: el(), createElement: el, getElementById: () => null,
  visibilityState: "visible" });
global.window.addEventListener = noop;
global.CSS = { escape: (s) => s };
const socks = [];
global.WebSocket = function () { const s = el({ close: noop, send: noop }); socks.push(s); return s; };
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.clearTimeout = noop;
const later = [];
global.setTimeout = (f) => { later.push(f); return later.length; };
global.location = { pathname: "/repo/r", protocol: "http:", host: "x", search: "", hash: "" };
const asked = [];
const answers = [];
global.fetch = (url) => { asked.push(decodeURIComponent(url)); return new Promise((ok) => answers.push(ok)); };
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const read = (events, rev) => {
  const Q = {}, find = { querySelector: (s) => Q[s] || null, querySelectorAll: () => [] };
  Object.assign(document, find);
  Q["#repopage"] = el({ ...find, dataset: { repo: "r" } });
  Q["#repolists"] = el({ ...find, dataset: rev === undefined ? {} : { rev: String(rev) } });
  Q["#groups"] = el(find);
  socks.length = 0; asked.length = 0; later.length = 0;
  AO.repo();
  return events.map((ev) => {
    const before = later.length;
    socks[socks.length - 1].onmessage({ data: JSON.stringify(ev) });
    return later.length > before;
  });
};
const out = {};
const flush = () => new Promise((r) => setImmediate(r));
// an event while a read for the same rows is out, and a poll while one is: what is asked once the read answers
const during = async (second) => {
  read([{ event: "doing", lists: ["r"] }]);
  answers.length = 0;
  later.pop()();  // the gather's end: the read goes out
  second();
  answers.shift()({ ok: true, text: async () => "" });
  await flush(); await flush();
  while (later.length) later.shift()();
  return asked.filter((u) => u.startsWith("/repo/")).length;
};
out.lists = read([{ event: "doing", lists: ["r"] }, { event: "doing", lists: ["o"] }, { event: "doing" },
  { event: "joined", lists: ["o", "r"] }]);
out.rows = read([{ event: "rows", rev: 9, repos: { r: 4, o: 9 } }, { event: "rows", rev: 10, repos: { r: 4, o: 10 } },
  { event: "rows", rev: 11, repos: { r: 11 } }, { event: "rows", rev: 12, repos: { o: 12 } }], 4);
out.missed = read([{ event: "rows", rev: 9, repos: { r: 9 } }], 4);
out.top = AO.rankMoveScoped(["a", "b", "c"], ["a", "b", "c"], "c", "top");
out.last = AO.rankMoveScoped(["a", "b", "c"], ["a", "b", "c"], "a", { after: "c" });
out.between = AO.rankMoveScoped(["a", "b", "c"], ["a", "b", "c"], "a", "down");
(async () => {
  out.told = await during(() => {
    socks[socks.length - 1].onmessage({ data: JSON.stringify({ event: "doing", lists: ["r"] }) });
    later.pop()();
  });
  out.polled = await during(() => AO.refreshInboxPage());
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def probed() -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the Repo page's read is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "repo_lists_probe.js"
    probe.write_text(PROBE)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_reads_where_lists_names_it_and_on_no_other_event(probed):
    assert probed["lists"] == [True, False, False, True]


def test_an_event_while_a_read_is_out_is_read_after_it(probed):
    assert probed["told"] == 2
    assert probed["polled"] == 1, "a read asked for no event is answered by the one out"


def test_the_page_reads_on_rows_where_its_repos_number_moved(probed):
    assert probed["rows"] == [False, False, True, False]
    assert probed["missed"] == [True], "a build kept between the load and the stream is read"


def test_a_move_names_one_neighbour_at_an_end(probed):
    assert (probed["top"]["prev"], probed["top"]["next"]) == (None, "a")
    assert (probed["last"]["prev"], probed["last"]["next"]) == ("c", None)
    assert (probed["between"]["prev"], probed["between"]["next"]) == ("b", "c")
