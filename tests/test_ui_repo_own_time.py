"""TD-4774 (design §4.5 *Responsiveness*, *The Repo page's own time* item 1): a load of the Repo page draws what is
kept, asks the rest together and makes the page off the loop. The events run outlives its last stream by a minute, and
a stream that joins a live run is sent what moved since its page was asked for."""

# ruff: noqa: F811 — the fixtures are imported by name and taken as parameters

from __future__ import annotations

import asyncio
import copy
import json
import re
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_ui_sessions_own_time import NOW, WAIT, Page, app, built, home, member, reading, until  # noqa: F401

from shiftlead import teamrun
from shiftlead.ui import app as ui
from shiftlead.ui import fanout, timing
from shiftlead.ui import rows as rows_mod

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

PAGE = "/repo/samscrape"
ASKED = re.compile(r'data-asked="([^"]*)"')


def asked_of(html: str) -> str:
    return ASKED.search(html).group(1)


@pytest.fixture(autouse=True)
def on_the_repo(home, tmp_path, monkeypatch):
    """The teams' `repo:` is the reading's own name, so the page draws them; `get` answers a Focus page."""
    org = tmp_path / "home" / "org.yml"
    org.write_text(org.read_text().replace("      r: ", "      samscrape: ").replace("repo: r\n", "repo: samscrape\n"))
    fake = ui.LocalClient
    real = fake.call

    async def call(self, method, **kw):
        if method == "get":
            return next((dict(s) for s in self.home.fleet if s["id"] == kw["id"]), {})
        if method == "ops" and self.home.failed_ops:
            self.home.asked.append((method, True))
            return {"ops": self.home.failed_ops}
        return await real(self, method, **kw)

    home.failed_ops = []
    home.fleet = [{**s, "created": NOW} for s in home.fleet]
    monkeypatch.setattr(fake, "call", call)


@pytest.fixture
def drawn(monkeypatch):
    """The context of each Repo page drawn, the newest last."""
    pages: list[dict] = []
    real = ui.templates.TemplateResponse

    def keep(request, name, context, *a, **k):
        if name == "repo.html":
            pages.append(context)
        return real(request, name, context, *a, **k)

    monkeypatch.setattr(ui.templates, "TemplateResponse", keep)
    return pages


def run_of(c: TestClient):
    return c.app.state.fan.run


def seeded(c: TestClient) -> bool:
    run = run_of(c)
    return run is not None and run.state is not None


def settle(c: TestClient) -> None:
    """Every event pushed so far has been stepped."""
    assert until(lambda: not len(run_of(c).waiting))
    time.sleep(0.1)


def of(page: Page, kind: str) -> list[dict]:
    return [e for e in page.got if e.get("event") == kind]


def sessions_sent(page: Page) -> list[str]:
    return [e["id"] for e in of(page, "session")]


@pytest.fixture
def alone(home, monkeypatch):
    """The home, with a run kept and no rows' keeper in the way of the events."""
    monkeypatch.setattr(rows_mod, "KEEP", False)
    return home


@pytest.fixture
def kept_run(alone):
    """A client whose run is seeded, its one stream gone: the minute's."""
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
        assert until(lambda: run_of(c) is not None and not run_of(c).live)
        yield c


# -- what a load asks ------------------------------------------------------------------------------


def test_a_load_with_a_standing_pair_and_a_live_run_asks_for_neither_and_writes_into_neither(home, drawn, monkeypatch):
    pairs: list = []
    real = rows_mod.RowsKeeper.pair

    async def pair(self, *a, **k):
        got = await real(self, *a, **k)
        pairs.append((got, copy.deepcopy((got.got, got.queue)) if got else None))
        return got

    monkeypatch.setattr(rows_mod.RowsKeeper, "pair", pair)
    home.repos[home.root]["ledger"]["entries"].append(
        {"id": "TD-900", "title": "decide it", "for_page": "for-you", "why": "decision", "priority": "High"}
    )
    with TestClient(app()) as c:
        built(c)
        assert c.get(PAGE).status_code == 200  # the waits are read
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
            run = run_of(c)
            state = copy.deepcopy((run.state.repos, run.state.doing))
            home.failed_ops = [
                {
                    "op": "o1",
                    "state": "failed",
                    "target": "ledger:samscrape#TD-900",
                    "root": home.root,
                    "error": "no room",
                    "words": "decide",
                    "kind": "x",
                }
            ]
            home.asked.clear()
            pairs.clear()
            r = c.get(PAGE)
            assert r.status_code == 200 and "no room" in r.text, "the failed press's line is drawn"
            reads = home.request_reads()
            assert not {"queue", "repos", "doing_log"} & set(reads)
            assert "inbox" not in reads, "its reading is not five seconds old"
            ((got, before),) = pairs
            assert got.stands and (got.got, got.queue) == before
            assert (run.state.repos, run.state.doing) == state


def test_an_inbox_reading_over_its_age_is_asked_once(home, drawn, monkeypatch):
    monkeypatch.setattr(ui, "DEFS_TTL", 0.0)
    with TestClient(app()) as c:
        built(c)
        home.asked.clear()
        assert c.get(PAGE).status_code == 200
        assert home.request_reads().count("inbox") == 1


@pytest.mark.parametrize("what", ["a count past the run's", "a run whose seed failed", "no events run"])
def test_a_reading_the_run_cannot_give_is_asked(home, drawn, what):
    if what == "a run whose seed failed":
        home.fail["doing_log"] = ui.AgentUnavailable("no")
    with TestClient(app()) as c:
        built(c)
        cookies = {}
        if what == "a count past the run's":
            cookies = {rows_mod.COOKIE: ui._pack({"n": {home.root: 9}, "rev": 1, "rank": 1})}
        if what == "no events run":
            home.asked.clear()
            assert c.get(PAGE).status_code == 200
        else:
            with c.websocket_connect("/events") as ws:
                assert until(Page(ws).groups)
                home.fail.clear()
                home.asked.clear()
                c.cookies.update(cookies)
                assert c.get(PAGE).status_code == 200
        assert {"repos", "doing_log"} <= set(home.request_reads())


def test_the_reads_are_asked_together_and_the_page_is_made_off_the_loop(alone, monkeypatch):
    """`whoami` and a due settings read among them: none is answered until all are asked."""
    together = {"whoami", "settings", "list", "host", "usage", "gate", "queue", "repos", "doing_log", "repo_size"}
    seen: set[str] = set()
    state: dict = {}

    async def hold(method: str) -> None:
        if method in together and "event" in state:
            seen.add(method)
            if seen >= together:
                state["event"].set()
            await asyncio.wait_for(state["event"].wait(), 5)  # asked in turn, the first would never be released

    on_loop: list[bool] = []
    real = ui.team_groups

    def groups(*a, **k):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(*a, **k)

    monkeypatch.setattr(ui, "team_groups", groups)
    alone.on_call = hold
    with TestClient(app()) as c:

        async def event() -> None:
            state["event"] = asyncio.Event()

        c.portal.call(event)
        assert c.get(PAGE).status_code == 200
    assert seen == together
    assert on_loop == [False]


def test_no_summary_or_facet_is_made_for_another_repo(alone, drawn, monkeypatch, tmp_path):
    from shiftlead.ui import repo as repo_mod

    other = str(tmp_path / "other")
    alone.repos[other] = {**reading(other), "name": "other", "n": 1}
    alone.fleet.append({**member("z1", other), "team": "elsewhere"})
    made: list[str] = []
    real_summary, real_line = repo_mod.team_summary, repo_mod.repo_line
    monkeypatch.setattr(
        repo_mod, "team_summary", lambda team, *a, **k: made.append(team) or real_summary(team, *a, **k)
    )
    monkeypatch.setattr(repo_mod, "repo_line", lambda name, *a, **k: made.append(name) or real_line(name, *a, **k))
    with TestClient(app()) as c:
        assert c.get(PAGE).status_code == 200
    assert "grind" in made and "samscrape" in made
    assert not {"elsewhere", "other"} & set(made)


# -- the run's minute --------------------------------------------------------------------------------


def test_a_run_is_kept_a_minute_takes_what_is_told_and_asks_nothing(kept_run, alone, monkeypatch):
    c = kept_run
    run = run_of(c)
    alone.asked.clear()
    alone.repos[alone.root] = {**alone.repos[alone.root], "n": 2}
    alone.push({"event": "repos", "root": alone.root, "repo": dict(alone.repos[alone.root])})
    alone.push({"event": "doing", "team": "grind", "entry": {"id": "g2", "text": "in the minute", "at": NOW}})
    alone.push({"event": "usage", "profile": "p"})
    alone.push({"event": "session", "session": {**alone.fleet[0], "run_until": "2031-01-01T00:00:00Z"}})
    alone.push({"event": "op", "op": {"id": "o", "kind": "team_mark", "state": "done"}})
    settle(c)
    assert run_of(c) is run and run.state.repos[alone.root]["n"] == 2
    assert "in the minute" in json.dumps(run.state.doing)
    assert not {"usage", "gate", "host", "settings"} & {m for m, _ in alone.asked}
    with c.websocket_connect("/events") as ws:
        page = Page(ws)
        assert until(lambda: of(page, "usage") or {"usage", "host"} <= {m for m, _ in alone.asked})
        assert until(lambda: {"usage", "host", "settings"} <= {m for m, _ in alone.asked})
        assert run_of(c) is run, "the same run"


def test_the_run_ends_after_its_minute(alone, monkeypatch):
    monkeypatch.setattr(fanout, "KEEP_RUN", 0.2)
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
        run = run_of(c)
        assert run is not None
        assert until(lambda: run.task.done() and run_of(c) is None)


@pytest.mark.parametrize("failed", ["list", "usage", "repos", "doing_log"])
def test_a_run_whose_seed_had_a_read_unanswered_ends_with_its_last_stream(alone, failed):
    alone.fail[failed] = ui.AgentError("refused")
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(lambda: seeded(c))
            run = run_of(c)
            del page
        assert until(lambda: run.task.done())
        assert run_of(c) is None


def test_a_shutdown_in_the_minute_waits_on_nothing(kept_run):
    run = run_of(kept_run)
    started = time.monotonic()
    kept_run.portal.call(kept_run.app.state.fan.close)
    assert time.monotonic() - started < 5 and run.task.done() and run.expiry is None


# -- a stream that joins a live run ---------------------------------------------------------------------


def move(alone, tmp_path) -> None:
    """A record changed, one removed, one added and a repo's reading moved, each with no stream open."""
    alone.fleet[0] = {**alone.fleet[0], "state": "needs-you", "pending": {"kind": "question", "text": "which?"}}
    alone.push({"event": "session", "session": dict(alone.fleet[0])})
    alone.push({"event": "gone", "id": "g3"})
    alone.fleet = [alone.fleet[0], member("g4", alone.root)]
    alone.push({"event": "session", "session": dict(alone.fleet[1])})
    alone.repos[alone.root] = {**alone.repos[alone.root], "n": 2}
    alone.push({"event": "repos", "root": alone.root, "repo": dict(alone.repos[alone.root])})


@pytest.mark.parametrize("path", ["/", PAGE])
def test_a_join_is_sent_what_moved_since_its_page_was_asked_for(kept_run, alone, tmp_path, path):
    c = kept_run
    asked = asked_of(c.get(path).text)
    alone.fleet.append(member("g1", alone.root))  # a record that does not move after the page
    move(alone, tmp_path)
    settle(c)
    with c.websocket_connect(f"/events?asked={asked}") as ws:
        page = Page(ws)
        assert until(lambda: of(page, "gone") and {"g2", "g4"} <= set(sessions_sent(page)) and of(page, "repos"))
        time.sleep(0.2)
        assert sorted(sessions_sent(page)) == ["g2", "g4"]
        assert [e["id"] for e in of(page, "gone")] == ["g3"]
        assert [(e["root"], e["pr_marks"]) for e in of(page, "repos")] == [(alone.root, {})]
        g2 = next(e for e in of(page, "session") if e["id"] == "g2")
        assert "which?" in g2["html"]
        assert any("g4" in json.dumps(e.get("groups")) for e in page.got), "the new card with the groups placing it"


@pytest.mark.parametrize("focus", ["g2", "g3"], ids=["the changed record", "the removed one"])
def test_a_focus_page_that_joins_is_sent_its_own_record(kept_run, alone, tmp_path, focus):
    c = kept_run
    asked = asked_of(c.get(f"/focus/{focus}").text)
    move(alone, tmp_path)
    settle(c)
    with c.websocket_connect(f"/events?light=1&focus={focus}&asked={asked}") as ws:
        page = Page(ws)
        assert until(lambda: of(page, "gone") and "g4" in sessions_sent(page))
        time.sleep(0.2)
        whole = [e for e in of(page, "session") if "session" in e]
        assert [e["id"] for e in whole] == ([focus] if focus == "g2" else [])


def test_a_focus_page_whose_member_alone_changed_is_sent_its_record_again(kept_run, alone):
    c = kept_run
    asked = asked_of(c.get("/focus/g2").text)
    alone.fleet[1] = {**alone.fleet[1], "controllers": ["g2"]}
    alone.push({"event": "session", "session": dict(alone.fleet[1])})
    settle(c)
    with c.websocket_connect(f"/events?light=1&focus=g2&asked={asked}") as ws:
        page = Page(ws)
        assert until(lambda: any("session" in e for e in of(page, "session")))
        time.sleep(0.2)
        assert [e["id"] for e in of(page, "session") if "session" in e] == ["g2"]


def test_a_second_tab_beside_an_open_one_sends_the_first_nothing(alone, tmp_path):
    with TestClient(app()) as c, c.websocket_connect("/events") as a:
        first = Page(a)
        assert until(first.groups)
        asked = asked_of(c.get(PAGE).text)
        move(alone, tmp_path)
        settle(c)
        had = len([e for e in first.got if e.get("event") != "counts"])
        with c.websocket_connect(f"/events?asked={asked}") as b:
            second = Page(b)
            assert until(lambda: of(second, "gone") and of(second, "repos"))
            time.sleep(0.2)
            assert len([e for e in first.got if e.get("event") != "counts"]) == had


@pytest.mark.parametrize("instant", ["", "0000:12.0", "before the seeding"])
def test_a_join_with_no_instant_it_can_use_is_sent_every_record_once(alone, instant):
    before = ui.asked_now()
    time.sleep(0.01)
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
        asked = before if instant == "before the seeding" else instant
        with c.websocket_connect(f"/events?asked={asked}") as ws:
            page = Page(ws)
            assert until(lambda: len(of(page, "session")) >= 2)
            time.sleep(0.2)
            assert sorted(sessions_sent(page)) == ["g2", "g3"]


def test_a_join_with_nothing_moved_is_sent_no_record_and_the_groups(kept_run):
    c = kept_run
    asked = asked_of(c.get("/").text)
    with c.websocket_connect(f"/events?asked={asked}") as ws:
        page = Page(ws)
        assert until(page.groups)
        time.sleep(0.3)
        assert not of(page, "session") and not of(page, "gone")


def test_a_record_that_changes_while_a_join_is_being_sent_is_sent_newest_last(kept_run, alone, monkeypatch):
    c = kept_run
    real = ui.view
    changed = threading.Event()

    def slow(s, *a, **k):
        if not changed.is_set():
            changed.set()
            alone.fleet[1] = {**alone.fleet[1], "name": "g3-newest"}
            alone.push({"event": "session", "session": dict(alone.fleet[1])})
            time.sleep(0.1)
        return real(s, *a, **k)

    monkeypatch.setattr(ui, "view", slow)
    with c.websocket_connect("/events") as ws:
        page = Page(ws)
        assert until(lambda: "g3-newest" in json.dumps(of(page, "session")))
        time.sleep(0.3)
        assert "g3-newest" in [e["html"] for e in of(page, "session") if e["id"] == "g3"][-1]


def test_the_page_draws_what_a_join_sends(kept_run, alone, tmp_path):
    """The Sessions and Repo pages' one client path (`AO.orgGroupsEvent`), fed the events a join sent."""
    from test_ui_repo_org import REPO_PROBE

    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    c = kept_run
    asked = asked_of(c.get(PAGE).text)
    move(alone, tmp_path)
    settle(c)
    with c.websocket_connect(f"/events?asked={asked}") as ws:
        page = Page(ws)
        assert until(lambda: of(page, "gone") and {"g2", "g4"} <= set(sessions_sent(page)) and of(page, "repos"))
        time.sleep(0.3)
        events = [e for e in page.got if e.get("event") in ("session", "gone", "groups")]
    probe = REPO_PROBE[: REPO_PROBE.index('AO.orgGroupsEvent({ event: "session", id: "a"')]
    probe += "document.getElementById = () => null;\n"  # the help marks a swapped header looks its notes up by
    probe += (
        "El.prototype.after = function (n) { const p = this.parentElement; n.parentElement = p; "
        "p.children.splice(p.children.indexOf(this) + 1, 0, n); };\n"
    )
    probe += "for (const ev of " + json.dumps(events) + ") AO.orgGroupsEvent(ev, 'samscrape');\n"
    probe += "console.log(JSON.stringify({ n: " + str(len(events)) + " }));\n"
    path = tmp_path / "join.js"
    path.write_text(probe)
    run = subprocess.run([node, str(path), str(ui.HERE / "static" / "app.js")], capture_output=True, text=True,
                         timeout=WAIT)  # fmt: skip
    assert run.returncode == 0, run.stderr


def test_a_press_held_past_the_pair_has_the_queue_asked(home, drawn, monkeypatch):
    """The pair does not stand until a build is past the press: the cards are read from `queue`, which holds what
    the press did."""
    real = rows_mod.RowsKeeper.pair

    async def held(self, *a, **k):
        got = await real(self, *a, **k)
        return SimpleNamespace(got=got.got, queue=got.queue, stands=False) if got else None

    monkeypatch.setattr(rows_mod.RowsKeeper, "pair", held)
    with TestClient(app()) as c:
        built(c)
        home.asked.clear()
        assert c.get(PAGE).status_code == 200
        assert home.request_reads().count("queue") == 1


def test_a_run_not_yet_seeded_has_the_readings_asked(alone):
    release = threading.Event()

    async def hold(method: str) -> None:
        if method == "doing_log" and timing._STEPS.get() is None:  # the run's seed, never a page's read
            while not release.is_set():
                await asyncio.sleep(0.02)

    alone.on_call = hold
    with TestClient(app()) as c:
        with c.websocket_connect("/events") as ws:
            page = Page(ws)
            assert until(lambda: ("doing_log", False) in alone.asked)
            assert run_of(c).state is None
            alone.asked.clear()
            assert c.get(PAGE).status_code == 200
            assert {"repos", "doing_log"} <= set(alone.request_reads())
            release.set()
            assert until(page.groups)


def test_a_team_no_session_is_on_has_its_lanes_read_from_the_runs_repos(home, monkeypatch):
    def lanes(call, org, name, host):
        assert call("repos"), "the load's one reading of the repos"
        return {"line": "grinder: 2 pickable", "empty": False, "ids": ["TD-1", "TD-2"], "roles": {}}

    monkeypatch.setattr(teamrun, "lanes", lanes)
    monkeypatch.setattr(ui, "DEFS_TTL", 0.0)  # its reading is over its age at every load
    home.fleet = []
    with TestClient(app()) as c:
        built(c)
        with c.websocket_connect("/events") as ws:
            assert until(Page(ws).groups)
            home.asked.clear()
            r = c.get(PAGE)
            assert r.status_code == 200 and "lanes hold 2" in r.text
            assert "repos" not in home.request_reads()
