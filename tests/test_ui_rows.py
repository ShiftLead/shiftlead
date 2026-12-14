"""The rows a page draws, kept by the UI process (design §4.4 *The rows a page draws*, §4.5 *Responsiveness* rule 1;
TD-3192): a page request derives no ledger or board rows once a build has kept them, the first page after every
stream has closed reads them, a re-read after a press waits for a build begun after it, and a build reads the
`repos` reading once."""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from test_ui_repo_page import fake, reading, rec

from shiftlead.ui import rows, timing

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]


def _reading(root: str) -> dict:
    r = reading(root)
    r["ledger"]["entries"].append(
        {"id": "TD-399", "title": "pick a mirror", "for_page": "for-you", "priority": "high", "owner": "paul"}
    )
    return r


def _app(monkeypatch, tmp_path, derived: list[str], calls: list[str] | None = None):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    root = str(tmp_path / "samscrape")
    base = fake({root: _reading(root)}, [rec("grinder-1", root)])

    class Counted(base):
        async def call(self, method, **kw):
            if calls is not None:
                calls.append(method)
            return await super().call(method, **kw)

    def counted(name, fn):
        def run(*a, **k):
            # a derivation a page request ran: the request's figures are set (`timing.begin`), the build's are not
            derived.append(name if timing._STEPS.get() is not None else f"build:{name}")
            return fn(*a, **k)

        return run

    monkeypatch.setattr(ui, "ledger_for_you", counted("ledger", ui.ledger_for_you))
    monkeypatch.setattr(ui, "board_reading", counted("board", ui.board_reading))
    monkeypatch.setattr(ui, "LocalClient", Counted)
    return ui


@pytest.mark.parametrize("route", ["/queue", "/inbox", "/queue?part=1", "/api/person/inbox"])
def test_a_page_request_derives_nothing_once_the_rows_are_kept(tmp_path, monkeypatch, route):
    derived: list[str] = []
    ui = _app(monkeypatch, tmp_path, derived)
    with TestClient(ui.create_app()) as c:
        assert c.get("/settings").status_code == 200  # the first request starts the keeper
        derived.clear()
        r = c.get(route)
        assert r.status_code == 200
    assert not [d for d in derived if not d.startswith("build:")], derived


def test_the_first_page_after_every_stream_closed_reads_the_kept_rows(tmp_path, monkeypatch):
    """The keeper lives as long as the UI process, not as long as a stream: with none ever open, a page reads what
    the build kept, and its `Server-Timing` `ledger` and `board` steps hold a read; the build's time is answered."""
    derived: list[str] = []
    ui = _app(monkeypatch, tmp_path, derived)
    with TestClient(ui.create_app()) as c:
        c.get("/settings")
        r = c.get("/inbox")
        assert r.status_code == 200 and float(r.headers["x-rows-build"]) >= 0
        assert "TD-399" in r.text  # the kept ledger row is drawn
    assert derived and all(d.startswith("build:") for d in derived)


def test_the_kept_rows_are_the_rows_a_request_derived(tmp_path, monkeypatch):
    """The same functions, the same readings: what the build keeps is what a request derived before it — the
    board for everyone, and the person's view by their name: their ledger rows and the cards' mail."""
    ui = _app(monkeypatch, tmp_path, [])

    async def both():
        kept = await ui.Readings().rows_build()
        rd = ui.Readings()
        fleet = await rd.call("list")
        inbox = await rd.person_inbox(fleet)
        lf = await rd.ledger_view(fleet, inbox["entries"], inbox.get("handed") or ())
        sections, later = await ui.mail_reading(rd, fleet, ui.card_index({}))
        return kept, {"board": await rd.board_all(), "ledger": lf, "sections": sections, "later": later}

    kept, derived = asyncio.run(both())
    mine = kept["people"]["person"]
    assert kept["board"] == derived["board"]
    assert {k: mine[k] for k in ("ledger", "sections", "later")} == {
        k: derived[k] for k in ("ledger", "sections", "later")
    }
    assert mine["ledger"]["n"] >= 1 and set(kept) == {"board", "people", "counts", "whole"}


def test_a_build_reads_the_repos_reading_once(tmp_path, monkeypatch):
    calls: list[str] = []
    ui = _app(monkeypatch, tmp_path, [], calls)
    asyncio.run(ui.Readings().rows_build())
    assert calls.count("repos") == 1, calls  # every repo's ledger and boards, in the one reading


def _counts(n: int, root: str = "r", rank: int | None = None) -> dict:
    return {"n": {root: n}, "rev": 1, "rank": rank}


def test_a_reread_naming_a_presss_counts_waits_for_rows_at_or_past_them():
    """A press answered quickly, then re-read with the counts its answer carried, never draws its row back: the read
    waits for a build made from readings at or past them, here held at a gate the test opens; a read naming none
    takes what is kept at once (§4.4 *It is never behind a press*, TD-3217)."""

    async def run():
        home = {"row": "before", "n": 1}
        gate = asyncio.Event()
        held = {"on": False}

        async def build():
            row, n = home["row"], home["n"]
            if held["on"]:
                await gate.wait()
            return {"board": ([{"id": row}], ""), "counts": _counts(n), "whole": True}

        keeper = rows.RowsKeeper(build, client=_never)
        assert (await keeper.get())["board"][0][0]["id"] == "before"
        held["on"], home["row"], home["n"] = True, "after", 2  # the press lands; its answer says n 2
        reread = asyncio.ensure_future(keeper.get(at=_counts(2)))
        await asyncio.sleep(0.1)
        assert not reread.done()  # held: no build at or past the press's counts has ended
        assert (await keeper.get())["board"][0][0]["id"] == "before"  # a read naming none: at once
        gate.set()
        got = await asyncio.wait_for(reread, 1)
        assert got["board"][0][0]["id"] == "after" and keeper.counts == _counts(2) and keeper.rev == 2
        await keeper.stop()

    asyncio.run(run())


def test_a_press_by_another_process_holds_no_reread_back_past_a_build_whose_cards_are_behind():
    """A press made by `ao` (no press of this process): the home's `repos` reading moves first and its `queue` reading
    after. A build between the two is not whole — its repo readings are past the cards under them — so it moves no
    `rev`, and a read naming the `queue` reading's counts waits for the build that is whole (TD-3217)."""

    async def run():
        home = {"row": "before", "n": 1, "qn": 1}
        built = asyncio.Event()

        async def build():
            built.set()
            got = {"board": ([{"id": home["row"]}], "")}
            counts, whole = rows.made_from({"r": {"n": home["n"]}}, 1, {"n": {"r": home["qn"]}, "rev": 1, "rank": 7})
            return {**got, "counts": counts, "whole": whole}

        keeper = rows.RowsKeeper(build, client=_never)
        await keeper.get()
        assert keeper.rev == 1
        home["row"], home["n"] = "after", 2  # `ao`'s write landed: the repo reading moved, the Queue not yet
        assert await keeper.build_once()
        assert keeper.rev == 1 and keeper.counts["n"] == {"r": 1}  # kept, but behind its cards: no `rows` push
        reread = asyncio.ensure_future(keeper.get(at={"n": {"r": 2}, "rev": 1, "rank": 7}))  # the queue's counts
        await asyncio.sleep(0.1)
        assert not reread.done()
        home["qn"] = 2  # the Queue derived again, its event a build
        keeper.stir()
        got = await asyncio.wait_for(reread, 1.5)
        assert got["board"][0][0]["id"] == "after" and keeper.rev == 2  # the whole build says the move
        await keeper.stop()

    asyncio.run(run())


def test_the_counts_a_build_was_made_from():
    repos = {"a": {"n": 5}, "b": {"n": 9}, "c": {}}
    assert rows.made_from(repos, 3, None) == ({"n": {"a": 5, "b": 9}, "rev": 3, "rank": None}, True)
    # the queue's names the readings it was derived from: the lower of the two, and whether it is under them
    got, whole = rows.made_from(repos, 3, {"n": {"a": 5, "b": 8}, "rev": 3, "rank": 4})
    assert got == {"n": {"a": 5, "b": 8}, "rev": 3, "rank": 4} and not whole
    assert rows.made_from(repos, 3, {"n": {"a": 5, "b": 9}, "rev": 3, "rank": 4})[1]
    assert not rows.made_from(repos, 3, {"n": {"a": 5, "b": 9}, "rev": 2, "rank": 4})[1]  # the inbox moved since
    assert rows.later({"n": {"a": 1}, "rev": 4, "rank": None}, {"n": {"a": 3, "b": 2}, "rev": 2, "rank": 6}) == {
        "n": {"a": 3, "b": 2},
        "rev": 4,
        "rank": 6,
    }


def test_a_failed_build_keeps_the_rows_last_built_and_ends_the_wait():
    async def run():
        up = {"on": True}

        async def build():
            if not up["on"]:
                raise ConnectionError("the host agent is down")
            return {"board": ([{"id": "x"}], ""), "counts": _counts(1), "whole": True}

        keeper = rows.RowsKeeper(build, client=_never)
        assert await keeper.get() is not None
        up["on"] = False
        got = await asyncio.wait_for(keeper.get(at=_counts(2)), 1.5)  # not the whole two seconds: its build failed
        assert got["board"][0][0]["id"] == "x" and keeper.rev == 1
        await keeper.stop()

    asyncio.run(run())


def test_a_moved_rev_is_pushed_on_the_streams_and_a_same_build_moves_nothing():
    async def run():
        sent: list[str] = []

        class Ws:
            async def send_text(self, t):
                sent.append(t)

        value = {"row": "a"}

        async def build():
            return {"board": ([{"id": value["row"]}], ""), "ledger": {"n": 0, "groups": []}}

        moved: list[int] = []
        keeper = rows.RowsKeeper(build, client=_never, streams=lambda: [Ws()], moved=lambda: moved.append(1))
        assert await keeper.build_once() and await keeper.build_once()
        assert keeper.rev == 1 and len(sent) == 1 and moved == [1]
        value["row"] = "b"
        await keeper.build_once()
        assert keeper.rev == 2 and sent[-1] == '{"event": "rows", "rev": 2}'

    asyncio.run(run())


def test_a_refused_press_never_leaves_its_row_applying():
    """§4.4 *A press is drawn as it lands*: a failure never leaves a row applying. A build during the press keeps
    its `applying` mark; the press is refused, the mark cleared — which moves the repo's count, and the refusal
    carries it; the re-read that puts the row back waits for rows at or past it, never answering the mark."""

    async def run():
        home = {"mark": None, "n": 1}

        async def build():
            return {"board": ([{"id": "r", "applying": home["mark"]}], ""), "counts": _counts(home["n"])}

        keeper = rows.RowsKeeper(build, client=_never)
        await keeper.get()
        home["mark"], home["n"] = "deciding", 2  # the press's mark, set before its write-back
        assert await keeper.build_once()  # a build during the press keeps it
        home["mark"], home["n"] = None, 3  # refused: the mark cleared, its count moved, the refusal says 3
        got = await asyncio.wait_for(keeper.get(at=_counts(3)), 1.5)
        assert got["board"][0][0]["applying"] is None
        await keeper.stop()

    asyncio.run(run())


def test_while_builds_fail_a_read_waits_for_none():
    """While the last build failed a read answers at once, before a first build and after one alike; a read naming a
    press's counts waits for the one build it asks, and no longer."""

    async def run():
        up = {"on": False}

        async def build():
            if not up["on"]:
                raise ConnectionError("the host agent is down")
            return {"board": ([{"id": "x"}], ""), "counts": _counts(2)}

        keeper = rows.RowsKeeper(build, client=_never)
        assert await asyncio.wait_for(keeper.get(), 1.5) is None  # the first build failed
        t0 = asyncio.get_running_loop().time()
        for _ in range(2):
            assert await keeper.get() is None
        assert await asyncio.wait_for(keeper.get(at=_counts(2)), 1.5) is None  # its own build failed: no full wait
        assert asyncio.get_running_loop().time() - t0 < 1.0  # none of them waited the two seconds
        up["on"] = True
        got = await asyncio.wait_for(keeper.get(at=_counts(2)), 1.5)  # the press after the failure: its build
        assert got["board"][0][0]["id"] == "x"
        await keeper.stop()

    asyncio.run(run())


class _Home:
    """A home the app reads through a fake client, its readings moved by the test as the home's writes move them:
    each repo reading's `n`, the person inbox's `rev`, and the `queue` reading's counts."""

    def __init__(self, tmp_path, roots=("samscrape",)):
        self.roots = [str(tmp_path / r) for r in roots]
        self.repos = {
            root: {**_reading(root), "n": 1, "boards": {"boards": [], "for_test": root}} for root in self.roots
        }
        self.queue_n: dict[str, int] | None = {root: 1 for root in self.roots}
        self.rev = 1
        self.gate: threading.Event | None = None  # set: the next build waits on it, off the loop

    def press(self, root: str) -> dict:
        """`ao`'s write: the entry answered (no longer for you), the repo reading replaced, the Queue derived again."""
        r = self.repos[root]
        r["ledger"]["entries"] = [e for e in r["ledger"]["entries"] if e["id"] != "TD-399"]
        r["n"] += 1
        self.queue_n = {k: v["n"] for k, v in self.repos.items()}
        return {"n": {k: v["n"] for k, v in self.repos.items()}, "rev": self.rev, "rank": 1}

    def client(self, fleet):
        home = self
        base = fake(self.repos, fleet)

        class Client(base):
            async def call(self, method, **kw):
                if method == "queue":
                    counts = None if home.queue_n is None else {"n": dict(home.queue_n), "rev": home.rev, "rank": 1}
                    return {"cards": [], "completed": [], "other_work": [], "at": None, "counts": counts}
                if method == "inbox":
                    return {"entries": [], "rev": home.rev}
                return await super().call(method, **kw)

        return Client


def _home_app(monkeypatch, tmp_path, home: _Home, derived: list[str] | None = None):
    ui = _app(monkeypatch, tmp_path, derived if derived is not None else [])
    monkeypatch.setattr(ui, "LocalClient", home.client([rec("grinder-1", home.roots[0])]))
    build = ui.Readings.rows_build

    async def gated(self):
        got = await build(self)
        if home.gate is not None:  # held after its reads, as a build that is still deriving is
            for _ in range(250):  # five seconds at most
                if home.gate.is_set():
                    break
                await asyncio.sleep(0.02)
        return got

    monkeypatch.setattr(ui.Readings, "rows_build", gated)
    return ui


def test_a_press_through_ao_then_a_page_reread_never_draws_its_row_back(tmp_path, monkeypatch):
    """§4.4 *It is never behind a press* (TD-3217): `ao` answers an entry — a write by another process, which this
    UI never saw — and a page re-reads while the build after it is held at a gate. The re-read reads the `queue`
    reading first, whose counts are past the kept rows, so it waits for the build at or past them and draws the entry
    gone; without the counts it would draw the row the press took away."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        assert "TD-399" in c.get("/api/person/inbox").text  # the kept rows, before the press
        home.gate = threading.Event()
        home.press(home.roots[0])  # by `ao`: nothing passes through this UI
        threading.Timer(0.4, home.gate.set).start()
        t0 = time.monotonic()
        r = c.get("/api/person/inbox")
        assert r.status_code == 200 and "TD-399" not in r.text, "the press's row was drawn back"
        assert time.monotonic() - t0 >= 0.3  # it waited for the build held at the gate


def test_a_presss_answer_hands_its_counts_to_the_page_whose_reread_waits_for_them(tmp_path, monkeypatch):
    """A press through this UI is answered with the counts its write produced (`counts_box`, from the home's reply),
    handed to the page as a cookie for `COOKIE_AGE`; a re-read sending it waits for rows at or past them."""
    from sessionorc import client as client_mod

    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)

    app = ui.create_app()

    @app.post("/api/person/test_press")
    async def test_press() -> dict:
        said = home.press(home.roots[0])
        client_mod.counts_box.get()["counts"] = said  # as `LocalClient.call` does with the home's reply
        return {"ok": True}

    app.router.routes.insert(0, app.router.routes.pop())  # before the catch-all person route
    with TestClient(app) as c:
        assert "TD-399" in c.get("/api/person/inbox").text
        home.queue_n = None  # a queue reading that names no counts: only the press's hold the re-read
        home.gate = threading.Event()
        r = c.post("/api/person/test_press")
        assert r.status_code == 200 and rows.COOKIE in r.cookies
        threading.Timer(0.4, home.gate.set).start()
        got = c.get("/api/person/inbox")
        assert "TD-399" not in got.text, "the press's row was drawn back"


def test_a_card_mail_request_derives_nothing_once_the_rows_are_kept(tmp_path, monkeypatch):
    """The cards' mail is the person's view kept by the build: a Queue page, its re-read and `ao card`'s road through
    the UI draw it from memory, and the counter on its derivation sees the build's alone (TD-3217)."""
    derived: list[str] = []
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home, derived)

    def counted(fn):
        async def run(*a, **k):
            derived.append("mail" if not ui._DERIVING.get() else "build:mail")
            return await fn(*a, **k)

        return run

    monkeypatch.setattr(ui, "mail_reading", counted(ui.mail_reading))
    with TestClient(ui.create_app()) as c:
        assert c.get("/settings").status_code == 200
        c.get("/api/person/inbox")  # the first build kept
        derived.clear()
        for route in ("/queue", "/queue?part=1", "/api/queue/card?id=samscrape%23TD-399"):
            c.get(route)
    assert "mail" not in derived, derived


def test_a_build_derives_again_only_the_repos_whose_reading_moved(tmp_path, monkeypatch):
    """Each repo's board rows are kept by the build with the `n` they were read from: a build after one repo's
    reading moved derives that repo's alone (TD-3217)."""
    from shiftlead.ui import inbox

    home = _Home(tmp_path, roots=("samscrape", "contractmatch"))
    ui = _home_app(monkeypatch, tmp_path, home)
    seen: list[str] = []
    real = inbox.board_rows

    def counted(got, *a, **k):
        seen.append(got.get("for_test"))
        return real(got, *a, **k)

    monkeypatch.setattr(inbox, "board_rows", counted)

    async def run():
        rd = ui.Readings()
        first = await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)
        seen.clear()
        again = await rd.rows_build()
        assert seen == [] and again["board"] == first["board"]  # nothing moved: nothing derived
        home.repos[home.roots[1]]["n"] += 1
        await rd.rows_build()
        assert seen == [home.roots[1]]

    asyncio.run(run())


def test_a_page_before_the_first_build_reads_as_still_loading(tmp_path, monkeypatch):
    """A request past the first build's wait is drawn as still loading — never a list's empty state — and the page
    reads again while it says so (`data-rows-loading`); once the build is kept, the rows are drawn (TD-3217)."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(rows, "WAIT", 0.2)
    monkeypatch.setattr(rows, "RETRY", 0.05)
    home.gate = threading.Event()
    with TestClient(ui.create_app()) as c:
        got = c.get("/api/person/inbox").json()
        assert got["board_note"] == ui.ROWS_LOADING_NOTE and got["rows_loading"]
        page = c.get("/inbox").text
        assert "data-rows-loading" in page and ui.ROWS_LOADING_NOTE in page
        part = c.get("/queue?part=1").text
        assert "data-rows-loading" in part and "qcounts" not in part  # the page keeps reading until it is drawn
        home.gate.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and c.get("/api/person/inbox").json().get("rows_loading"):
            time.sleep(0.05)
        got = c.get("/api/person/inbox").json()
        assert not got["rows_loading"] and "TD-399" in json.dumps(got)


def test_a_build_that_keeps_failing_is_logged_and_the_page_derives(tmp_path, monkeypatch, caplog):
    """A surprise inside the build, with no reading ever kept: the reason is logged, once, with its traceback, and a
    page derives as before — never *still loading* for good; once a build keeps a reading, the kept rows are read
    again and the recovery is logged (review of #6061, TD-3217)."""
    import logging

    derived: list[str] = []
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home, derived)
    monkeypatch.setattr(rows, "WAIT", 0.2)
    monkeypatch.setattr(rows, "RETRY", 0.05)
    build = ui.Readings.rows_build
    broken = {"on": True}

    async def surprising(self):
        if broken["on"]:
            raise KeyError("a surprise")
        return await build(self)

    monkeypatch.setattr(ui.Readings, "rows_build", surprising)
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    with TestClient(ui.create_app()) as c:
        c.get("/settings")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any("the build failed" in r.message for r in caplog.records):
            time.sleep(0.05)
        time.sleep(0.2)  # a few retries: the same reason, not logged again
        got = c.get("/api/person/inbox").json()
        assert not got.get("rows_loading") and got["board_note"] != ui.ROWS_LOADING_NOTE and "TD-399" in json.dumps(got)
        derived.clear()
        page = c.get("/inbox").text
        assert "data-rows-loading" not in page and "TD-399" in page
        assert "ledger" in derived  # derived by the page's request, as before the keeper
        page = c.get("/queue?part=1").text
        assert "data-rows-loading" not in page
        failed = [r for r in caplog.records if "the build failed" in r.message]
        assert len(failed) == 1 and "KeyError: 'a surprise'" in failed[0].getMessage() and failed[0].exc_info
        broken["on"] = False
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any("kept a reading again" in r.message for r in caplog.records):
            time.sleep(0.05)
        assert any("kept a reading again" in r.message for r in caplog.records)
        derived.clear()
        got = c.get("/api/person/inbox").json()
        assert "TD-399" in json.dumps(got) and not [d for d in derived if not d.startswith("build:")], derived


def test_an_operations_end_makes_a_read_wait_for_a_build_begun_after_it():
    """An `op` event's end names no counts (TD-3255): the keeper takes it as a press it did not answer, so a read waits
    for a build begun after it — here held at a gate — and draws what the operation wrote (TD-3193, TD-3217)."""

    async def run():
        state = {"v": 1}
        gate = asyncio.Event()
        gate.set()

        async def build():
            v = state["v"]
            await gate.wait()
            return {"board": ([], str(v))}

        keeper = rows.RowsKeeper(build, client=_never)
        try:
            assert (await keeper.get(wait=2))["board"][1] == "1"
            gate.clear()
            state["v"] = 2  # the operation's write, which the next build reads
            keeper.pressed()
            reader = asyncio.ensure_future(keeper.get(wait=2))
            await asyncio.sleep(0.1)
            assert not reader.done()  # it waits for the build begun after the end
            gate.set()
            assert (await reader)["board"][1] == "2"
        finally:
            await keeper.stop()

    asyncio.run(run())


class _never:
    """A client whose subscription never connects: the keeper builds on its asks alone."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        raise ConnectionError("no host agent in this test")

    async def __aexit__(self, *a):
        return False


def test_a_sessions_state_moving_derives_no_repos_board_rows_again(tmp_path, monkeypatch):
    """What every repo's board rows read beside their reading is what a doer resolves by — the teams and the built-in
    tech leads' seats — never a session's state: one session going working to idle derives no repo again, and a seat
    that moved derives every repo again (review of #6061, TD-3217)."""
    from sessionorc import teamstore
    from shiftlead.ui import inbox

    home = _Home(tmp_path, roots=("samscrape", "contractmatch"))
    ui = _home_app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)  # a doer resolves through the records
    seat = {**rec("tl-1", home.roots[0]), "builtin": "techlead", "team": "grind", "state": "idle"}
    fleet = [rec("grinder-1", home.roots[0]), seat]

    async def call(method, **kw):
        if method == "list":
            return [dict(f) for f in fleet]
        return await ui.agent_call(method, **kw)

    seen: list[str] = []
    real = inbox.board_rows

    def counted(got, *a, **k):
        seen.append(got.get("for_test"))
        return real(got, *a, **k)

    monkeypatch.setattr(inbox, "board_rows", counted)

    async def run():
        rd = ui.Readings(call=call)
        await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)
        seen.clear()
        fleet[0]["state"] = "idle"
        seat["state"] = "working"
        await rd.rows_build()
        assert seen == [], "a session's state derived the board rows again"
        seat["name"] = "tl-2"
        await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)

    asyncio.run(run())


def test_a_pages_read_hands_no_counts_to_the_page(tmp_path, monkeypatch):
    """A `GET` is a page's read, never a press: whatever a call under it was answered with, it sets no `rows_at` and
    asks for no build (review of #6061: every page read set the cookie and stirred the keeper)."""
    from sessionorc import client as client_mod

    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    app = ui.create_app()

    @app.get("/api/person/test_read")
    async def test_read() -> dict:
        client_mod.counts_box.get()["counts"] = {"n": {home.roots[0]: 99}, "rev": 99, "rank": 99}
        return {"ok": True}

    app.router.routes.insert(0, app.router.routes.pop())  # before the catch-all person route
    with TestClient(app) as c:
        c.get("/api/person/inbox")  # the first build kept
        stirred: list[int] = []
        monkeypatch.setattr(ui.RowsKeeper, "stir", lambda self: stirred.append(1))
        r = c.get("/api/person/test_read")
        assert r.status_code == 200 and rows.COOKIE not in r.cookies and stirred == []


def test_the_inbox_draws_no_empty_line_while_the_rows_are_loading():
    """Before the first build no section is empty, only still loading: the Inbox's script keeps each section's empty
    line hidden while the page holds `data-rows-loading` (review of #6061, TD-3217)."""
    from pathlib import Path

    js = (Path(rows.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    at = js.index('const empty = $(".note.empty", sec);')
    rule = js[at : js.index("\n", js.index("empty.hidden", at))]
    assert '$("[data-rows-loading]")' in rule, rule
