"""TD-4743 (design §4.5 *The Sessions page's own time* item 1): a load of the Sessions page draws what is kept, asks
what is still to be asked together and makes the page off the loop. The Inbox's numbers and the *asked you* lines come
from the kept rows, the repo readings and the Doing log from the live events run, what each card waits on from the
load's own `inbox`."""

from __future__ import annotations

import asyncio
import contextlib
import json
import queue
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_ui_events_readings import org_yml
from test_ui_waiting_wiring import NOW, member, reading

from sessionorc.client import AgentError, AgentUnavailable
from shiftlead import teamrun
from shiftlead.ui import app as ui
from shiftlead.ui import rows as rows_mod
from shiftlead.ui import timing

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

WAIT = 20.0  # a backstop a passing run never reaches
UNKNOWN = {"channel": "unknown", "session": None, "signal": "cgroup", "person": False, "mode": "enforce"}
DOWN, REFUSED = AgentUnavailable("no socket"), AgentError("refused: not yours")


def ask(sender: str, ident: str = "m-a") -> dict:
    return {"id": ident, "from": sender, "to": ["person"], "kind": "ask", "about": "TD-222", "text": "q?", "at": NOW}


class Home:
    """The host agent as the page sees it: what each read answers, the failures a test sets, every read asked and by
    whom (a page's request, else the rows' build or the events run), and each subscriber's own queue of pushes."""

    def __init__(self, tmp_path) -> None:
        self.root = str(tmp_path / "samscrape")
        self.fleet = [member("g2", self.root), member("g3", self.root, supervised=True, idle_open={"at": NOW})]
        self.repos = {self.root: {**reading(self.root), "n": 1}}
        self.entries = [ask("g3")]
        self.handed: list[dict] = []
        self.doing: dict = {"grind": [{"id": "g2", "text": "reading the fetcher", "at": NOW}]}
        self.who: dict = {}
        self.host: dict = {}
        self.fail: dict[str, Exception] = {}
        self.slow: dict[str, float] = {}
        self.asked: list[tuple[str, bool]] = []  # (method, whether a page request asked it)
        self.subscribers: list[queue.SimpleQueue] = []
        self.order: list[str] = []
        self.on_call = None  # an awaitable hook, `(method) -> None`, run before each answer

    def request_reads(self) -> list[str]:
        return [m for m, request in self.asked if request]

    def push(self, ev: dict) -> None:
        for q in list(self.subscribers):
            q.put(ev)

    def client(self):
        return type("Client", (_Client,), {"home": self})


class _Client:
    home: Home

    def __init__(self, *a, **k) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def call(self, method, **kw):
        self.home.asked.append((method, timing._STEPS.get() is not None))
        if self.home.on_call is not None:
            await self.home.on_call(method)
        if method in self.home.slow:
            await asyncio.sleep(self.home.slow[method])
        if method in self.home.fail:
            raise self.home.fail[method]
        if method == "inbox":
            return {"entries": [dict(e) for e in self.home.entries], "handed": list(self.home.handed), "rev": 1}
        if method == "queue":
            counts = {"n": {r: v["n"] for r, v in self.home.repos.items()}, "rev": 1, "rank": 1}
            return {"cards": [], "completed": [], "other_work": [], "at": None, "counts": counts}
        answers = {
            "list": [dict(s) for s in self.home.fleet],
            "repos": {r: dict(v) for r, v in self.home.repos.items()},
            "doing_log": {t: list(v) for t, v in self.home.doing.items()},
            "whoami": self.home.who,
            "host": self.home.host,
        }
        return answers.get(method, {})

    async def subscribe(self, omit=None, answered=None):
        q: queue.SimpleQueue = queue.SimpleQueue()
        self.home.subscribers.append(q)
        try:
            run = list(omit or ()) == list(ui.REPOS_OMIT_PAGE)  # the events run's, never a keeper's
            if run:
                await asyncio.sleep(0.05)
                self.home.order.append("the run's subscribe answered")
            if answered:
                answered()
            while True:
                try:
                    yield q.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.01)
        finally:
            self.home.subscribers.remove(q)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    (h / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    fake = Home(tmp_path)
    (h / "org.yml").write_text(org_yml(fake.root))
    monkeypatch.setattr(ui, "LocalClient", fake.client())
    monkeypatch.setattr(teamrun, "lanes", lambda call, org, name, host: None)
    return fake


@pytest.fixture
def drawn(monkeypatch):
    """The context of each Sessions page drawn, the newest last."""
    pages: list[dict] = []
    real = ui.templates.TemplateResponse

    def keep(request, name, context, *a, **k):
        if name == "org.html":
            pages.append(context)
        return real(request, name, context, *a, **k)

    monkeypatch.setattr(ui.templates, "TemplateResponse", keep)
    return pages


def app():
    return ui.create_app()


def built(c: TestClient) -> None:
    """The first build of the kept rows is in: the Inbox page waits for it."""
    assert c.get("/inbox").status_code == 200


def asked_of(page: dict) -> list[dict]:
    """Each team's *asked you* line, as the page's groups hold it."""
    return [g["summary"]["asked"] for g in page["groups"] or () if (g.get("summary") or {}).get("asked")]


def waiting(page: dict) -> set[str]:
    return {v["id"] for v in page["sessions"] if v["pill_word"] == "waiting" or v.get("state_label") == "waiting"}


def until(pred, timeout: float = WAIT) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


class Page:
    """One open `/events` socket, its messages read on a thread."""

    def __init__(self, ws) -> None:
        self.got: list[dict] = []

        def read() -> None:
            with contextlib.suppress(Exception):
                while True:
                    self.got.append(json.loads(ws.receive_text()))

        threading.Thread(target=read, daemon=True).start()

    def groups(self) -> list[dict]:
        return [e for e in self.got if "groups" in e]


def test_a_load_with_rows_kept_and_a_run_live_asks_no_queue_repos_or_doing_log(home, drawn):
    with TestClient(app()) as c:
        built(c)
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(page.groups), "the join marks the groups"
            home.asked.clear()
            assert c.get("/").status_code == 200
    reads = home.request_reads()
    assert not {"queue", "repos", "doing_log"} & set(reads), reads
    assert reads.count("inbox") == 1
    (got,) = drawn
    assert got["person_needs"] == 2  # the ask and g3's state row
    assert [a["n"] for a in asked_of(got)] == [1]
    assert waiting(got) == {"g3"}


def test_the_lanes_of_a_team_with_no_session_are_read_from_the_loads_repos(home, drawn, monkeypatch):
    handed: list = []

    def lanes(call, org, name, host):
        handed.append(call("repos"))

    monkeypatch.setattr(teamrun, "lanes", lanes)
    monkeypatch.setattr(ui, "DEFS_TTL", 0)  # the lanes' reading is always past its time
    with TestClient(app()) as c:
        built(c)
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(page.groups)
            home.asked.clear()
            assert c.get("/").status_code == 200
            assert "repos" not in home.request_reads()
    assert handed and all(list(r) == [home.root] for r in handed)


def test_a_count_past_the_runs_asks_the_repos(home, monkeypatch):
    monkeypatch.setattr(rows_mod, "WAIT", 0.1)
    with TestClient(app()) as c:
        built(c)
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(page.groups)
            home.asked.clear()
            c.cookies.set(rows_mod.COOKIE, ui._pack({"n": {home.root: 99}, "rev": 1, "rank": 1}))
            assert c.get("/").status_code == 200
    reads = home.request_reads()
    assert "repos" in reads and "doing_log" not in reads


@pytest.mark.parametrize("kept", [True, False], ids=["kept", "none-kept"])
@pytest.mark.parametrize("kind", ["down", "node", "banner", "refused"])
def test_an_inbox_that_failed(home, drawn, monkeypatch, kept, kind):
    monkeypatch.setattr(rows_mod, "KEEP", kept)
    moved: list = []
    monkeypatch.setattr(ui, "tell_runs", lambda ids: moved.append(ids))
    with TestClient(app()) as c:
        built(c)
        assert c.get("/").status_code == 200
        moved.clear()
        if kind == "node":
            home.host = {"mode": "node"}
        if kind == "banner":
            home.who = UNKNOWN
        home.fail["inbox"] = DOWN if kind == "down" else REFUSED
        drawn.clear()
        r = c.get("/")
        held = c.get("/api/sessions").json()
    if kind == "refused":
        assert r.status_code == 400 and not drawn
    elif kind == "down":
        assert r.status_code == 200 and drawn[0]["agent_down"] and not drawn[0]["sessions"]
    else:
        assert r.status_code == 200
        assert drawn[0]["person_needs"] == 1 and not waiting(drawn[0]) and not asked_of(drawn[0])
    waits = {v["id"] for v in held if v["pill_word"] == "waiting"}
    assert waits == ({"g3"} if kind in ("down", "refused") else set())
    if kind in ("down", "refused"):
        assert not [ids for ids in moved if ids], "no open page's card is redrawn"


def test_with_no_rows_kept_the_sections_hold_the_loads_mail_and_handed_rows(home, monkeypatch):
    monkeypatch.setattr(rows_mod, "KEEP", False)
    seen: list = []
    real = ui.inbox_sections
    monkeypatch.setattr(ui, "inbox_sections", lambda e, **k: seen.append((e, k["handed"])) or real(e, **k))
    home.handed = [{"id": "m-h", "from": "g2", "to": ["g3"], "kind": "note", "text": "take it", "at": NOW}]
    with TestClient(app()) as c:
        assert c.get("/").status_code == 200
    ((entries, handed),) = seen
    assert [e["id"] for e in entries] == ["m-a"] and len(handed) == 1


def test_a_refused_list_decides_before_an_unanswered_host(home):
    home.fail = {"list": REFUSED, "host": DOWN}
    with TestClient(app()) as c:
        r = c.get("/")
    assert r.status_code == 400 and "refused: not yours" in r.text


def test_the_banners_whoami_answered_last_counts_no_mail_on_the_page_or_the_next_making(home, drawn):
    with TestClient(app()) as c:
        built(c)  # rows kept that hold the person's mail, an ask of a member's among them
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(lambda: page.groups() and "asked you" in json.dumps(page.groups()[-1]))
            home.who, home.fail["inbox"], home.slow["whoami"] = UNKNOWN, REFUSED, 0.3
            n = len(page.groups())
            assert c.get("/").status_code == 200
            assert until(lambda: len(page.groups()) > n), "the refused mark marks the groups"
            assert "asked you" not in json.dumps(page.groups()[-1])
    (got,) = drawn
    assert got["person_needs"] == 1 and not waiting(got) and not asked_of(got)


def test_a_refused_list_answered_before_the_whoami_still_draws_the_banner(home):
    home.who, home.slow["whoami"], home.fail["list"] = UNKNOWN, 0.3, REFUSED
    with TestClient(app()) as c:
        r = c.get("/")
    assert r.status_code == 400 and "whonote" in r.text


def test_the_reads_are_asked_together_and_the_page_is_made_off_the_loop(home, monkeypatch):
    monkeypatch.setattr(rows_mod, "KEEP", False)
    together = {"whoami", "list", "usage", "gate", "host", "inbox", "settings", "identity", "repos", "doing_log"}
    out: set[str] = set()
    everyone = asyncio.Event
    state = SimpleNamespace(event=None)

    async def hold(method: str) -> None:
        state.event = state.event or everyone()
        if method in together:
            out.add(method)
            if out == together:
                state.event.set()
            await asyncio.wait_for(state.event.wait(), 5)  # asked in turn, the first would never be released

    threads: list[tuple[str, bool]] = []
    real = ui.team_groups

    def groups(*a, **k):
        try:
            asyncio.get_running_loop()
            threads.append(("groups", True))
        except RuntimeError:
            threads.append(("groups", False))
        return real(*a, **k)

    monkeypatch.setattr(ui, "team_groups", groups)
    home.on_call = hold
    with TestClient(app()) as c:
        r = c.get("/")
    assert r.status_code == 200 and out == together
    assert threads == [("groups", False)], "made on a worker thread, the loop left running"
    assert {"flows", "groups", "render"} <= set(r.headers["server-timing"].replace(";", ",").split(", ")) | {
        part.split(";")[0] for part in r.headers["server-timing"].split(", ")
    }


@pytest.mark.parametrize("failed", ["doing_log", "repos"])
def test_a_reading_the_seed_could_not_have_is_asked_by_the_next_load(home, drawn, monkeypatch, failed):
    monkeypatch.setattr(rows_mod, "KEEP", False)
    home.fail[failed] = REFUSED
    with TestClient(app()) as c, c.websocket_connect("/events") as ws:
        page = Page(ws)
        assert until(page.groups)
        del home.fail[failed]
        home.asked.clear()
        assert c.get("/").status_code == 200
        reads = home.request_reads()
    assert failed in reads and ({"doing_log", "repos"} - {failed}).isdisjoint(reads)
    assert "reading the fetcher" in json.dumps(drawn[-1]["groups"], default=str)


@pytest.mark.parametrize("when", ["before the seed is read", "after the seed is read"])
def test_what_moves_as_the_run_starts_is_held_once(home, drawn, monkeypatch, when):
    """A line said and a repo dropped after the subscribe is answered: the run holds the line once and the repo not at
    all, whether the seed's own reads saw them or not."""
    monkeypatch.setattr(rows_mod, "KEEP", False)
    line = {"id": "g2", "text": "said meanwhile", "at": NOW}
    order = home.order
    seeded = threading.Event()

    async def move(method: str) -> None:
        if method != "doing_log" or seeded.is_set():
            return
        seeded.set()
        order.append("the seed's doing log asked")
        said = {"event": "doing", "team": "grind", "entry": line}
        if when == "before the seed is read":
            home.doing["grind"] = [*home.doing["grind"], line]
            home.repos = {}
        home.push(said)
        home.push({"event": "repos", "root": home.root, "repo": None})

    home.on_call = move
    with TestClient(app()) as c, c.websocket_connect("/events") as ws:
        page = Page(ws)
        assert until(lambda: any(e.get("event") == "repos" for e in page.got))
        home.on_call = None
        home.asked.clear()
        assert c.get("/").status_code == 200
        assert not {"repos", "doing_log"} & set(home.request_reads())
    assert order == ["the run's subscribe answered", "the seed's doing log asked"]
    assert not any(g.get("facet") for g in drawn[-1]["groups"]), "the dropped repo is not at all"
    (grind,) = [g for g in drawn[-1]["groups"] if g.get("team") == "grind"]
    assert [d["text"] for d in grind["summary"]["doing"]].count("said meanwhile") == 1


def test_an_ask_the_build_meets_late_reaches_the_page_with_no_other_event(home, drawn, monkeypatch):
    """The load's `inbox` holds an ask the kept rows do not yet: once a build puts it there, the open page is sent the
    groups with the asker's line and the rollup's *Needs you* one more."""
    home.entries = []
    with TestClient(app()) as c:
        built(c)
        home.entries = [ask("g3")]
        assert c.get("/").status_code == 200
        assert not asked_of(drawn[-1]) and waiting(drawn[-1]) == {"g3"}
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(page.groups)
            assert "asked you" not in json.dumps(page.groups()[-1])
            home.push({"event": "queue"})  # the keeper's ask for a build; no record's delta and no `repos`
            assert until(lambda: "asked you" in json.dumps(page.groups()[-1]))


def test_with_no_other_page_open_a_join_is_sent_what_moved_while_the_page_loaded(home):
    """This build does not keep the run past its last stream: the new page's stream starts a run, and the home's
    subscription begins with every record as it now stands."""
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
        assert until(lambda: c.app is not None)
        home.fleet[0] = {**home.fleet[0], "state": "needs-you", "pending": {"kind": "question", "text": "which?"}}
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(lambda: page.groups() and "which?" in json.dumps(page.groups()[-1]))


def keeper(needs: list[dict]):
    """A `Readings` whose kept rows are `needs`, and the runs told."""
    rd = ui.Readings()
    mine = {"sections": {"needs": needs}, "inbox": {}}
    rd.rows = SimpleNamespace(kept_now=lambda: ({"people": {ui.PERSON: mine}}, frozenset()))
    return rd, mine


def test_the_groups_are_marked_only_where_the_asks_move(monkeypatch):
    monkeypatch.setattr(rows_mod, "KEEP", True)
    told: list = []
    monkeypatch.setattr(ui, "tell_runs", told.append)
    rd, mine = keeper([])
    rd.tell_asks()
    assert told == [set()], "the first build of all"
    mine["sections"]["needs"] = [{"row": "board", "text": "a board row"}, {**ask("g3"), "kind": "steer"}]
    rd.tell_asks()
    assert len(told) == 1, "a build that moves other rows marks no groups"
    mine["sections"]["needs"] = [ask("g3")]
    rd.tell_asks()
    assert len(told) == 2 and rd.asked_rows() == [ask("g3")]
    mine["sections"]["needs"] = []  # answered elsewhere, as the rows leave it
    rd.tell_asks()
    assert len(told) == 3
    mine["sections"]["needs"] = [ask("g3")]
    rd.asks_refused = True
    rd.tell_asks()
    assert len(told) == 3 and rd.asked_rows() == []


async def test_a_read_of_inbox_begun_before_the_held_one_changes_nothing(monkeypatch):
    told: list = []
    monkeypatch.setattr(ui, "tell_runs", told.append)
    release, slow = asyncio.Event(), {"on": True}

    async def call(method, **kw):
        if slow.pop("on", False):
            await release.wait()
            return {"entries": [ask("g1")]}
        return {"entries": [ask("g3")]}

    rd = ui.Readings(call)
    rd.waits_cache["waits"] = {}

    async def settle(answer):
        return ui.waits_of(answer["entries"])

    older = asyncio.ensure_future(rd.person_waits(fresh=True, settle=settle))
    await asyncio.sleep(0.01)
    waits, _ = await rd.person_waits(fresh=True, settle=settle)
    assert set(waits) == {"g3"} and told == [{"g3"}]
    release.set()
    held, answer = await older
    assert set(held) == {"g3"} and told == [{"g3"}], "the older answer is set aside"
    assert [e["from"] for e in answer["entries"]] == ["g1"], "the load still has its own answer"


async def test_the_loads_read_hands_back_the_failure_it_met():
    async def call(method, **kw):
        raise HTTPException(503, "down")

    rd = ui.Readings(call)
    rd.waits_cache["waits"] = {"g3": {}}

    async def settle(answer):
        return None

    waits, answer = await rd.person_waits(fresh=True, settle=settle)
    assert isinstance(answer, HTTPException) and waits == {"g3": {}}


def test_a_summary_that_shapes_only_the_rows_it_sends_draws_what_the_whole_one_draws():
    members = [member("g1", "/r/samscrape"), member("g2", "/r/samscrape")]
    doing = {"grind": [{"id": "gone-doer-with-a-long-name", "text": "old", "at": NOW}]}
    doing["grind"] += [{"id": "g1", "text": f"line {i}", "at": NOW} for i in range(70)]
    whole = ui.team_summary("grind", members, {}, doing)
    cut = ui.team_summary("grind", members, {}, doing, shown_only=True)
    for key in ("doing_sent", "doing_more", "doer_w", "face"):
        assert cut[key] == whole[key], key
    assert len(cut["doing"]) == len(cut["doing_sent"]) < len(whole["doing"])
