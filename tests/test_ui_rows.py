"""The rows a page draws, kept by the UI process (design §4.4 *The rows a page draws*, §4.5 *Responsiveness* rule 1;
TD-3192): a page request derives no ledger or board rows once a build has kept them, the first page after every
stream has closed reads them, a re-read after a press waits for a build begun after it, and a build reads the
`repos` reading once; the keeper follows the host agent's events, each kind asking for a build or not (TD-3236), and
its stop ends it."""

from __future__ import annotations

import asyncio
import json
import pickle
import sys
import threading
import time
from collections import Counter, OrderedDict, defaultdict
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_ui_repo_page import fake, reading, rec

from shiftlead.ui import repo as repo_mod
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
    # the Repo page's lists' kept part, which `ledger_lists` derives too (TD-3244)
    monkeypatch.setattr(repo_mod, "ledger_kept", counted("lists", repo_mod.ledger_kept))
    monkeypatch.setattr(ui, "LocalClient", Counted)
    return ui


@pytest.mark.parametrize(
    "route", ["/queue", "/inbox", "/queue?part=1", "/api/person/inbox", "/repo/samscrape", "/repo/samscrape?part=1"]
)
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
    assert mine["ledger"]["n"] >= 1 and set(kept) == {
        *("board", "choices", "lists", "people", "roots"),
        *("counts", "whole", "read_ms", "repos_n", "work", "queue", "records", "fleet", "answers"),  # the keeper's
    }


def _fixed(monkeypatch, at: datetime) -> None:
    """Every read of the clock in the UI's modules is `at`: pages drawn a moment apart say the same ages (TD-3397)."""

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz else at.astimezone().replace(tzinfo=None)

    for name, module in list(sys.modules.items()):
        if name.startswith("shiftlead.ui") and getattr(module, "datetime", None) is datetime:
            monkeypatch.setattr(module, "datetime", Fixed)


def test_the_repo_pages_lists_from_the_kept_rows_are_the_lists_a_request_derived(tmp_path, monkeypatch):
    """The Repo page's lists, the kept part passed after the read, are the lists `ledger_lists` derives on the same
    reading, the motion and the lanes moving who holds a row and which teams take an order (TD-3244); and the page
    drawn from the kept rows is the page drawn by a request that derives them, both at one instant."""
    ui = _app(monkeypatch, tmp_path, [])
    root = str(tmp_path / "samscrape")
    r = _reading(root)
    motion = [{"ref": "TD-301", "members": [{"name": "grinder-1"}], "pr": 811, "pr_url": "u"}]
    lanes = {"grind": {"pickable": ["TD-310"]}}
    kept = asyncio.run(ui.Readings().rows_build())
    now = datetime.now(UTC)
    passed = ui.ledger_pass(kept["lists"][root], motion, lanes, now, {})
    assert passed == ui.ledger_lists(r, motion, lanes, now, {})
    assert [x["held"] for x in passed[0]["rows"] if x["id"] == "TD-301"] == ["grinder-1"]

    _fixed(monkeypatch, now)

    def page(keep: bool) -> str:
        monkeypatch.setattr(rows, "KEEP", keep)
        with TestClient(ui.create_app()) as c:
            c.get("/settings")
            got = c.get("/repo/samscrape?part=1")
            assert got.status_code == 200
            return got.text

    kept_page, derived_page = page(True), page(False)
    assert "TD-399" in kept_page and "TD-301" in kept_page
    assert " ago)" in kept_page  # the page says an age, so the fixed clock is what holds the two equal
    assert kept_page == derived_page


def test_a_build_derives_again_only_the_lists_of_the_repo_whose_reading_moved():
    """A repo's kept part of its lists is derived again only when its reading's `n`, or the first shape's cut-over,
    moved; a reading with no `n` always is, and a repo no longer read is dropped (TD-3244)."""
    a, b = reading("/r/a"), reading("/r/b")
    repos = {"/r/a": {**a, "n": 1}, "/r/b": {**b, "n": 1}}
    kept: dict = {}
    seen: list[str] = []
    real = repo_mod.ledger_kept

    def counted(r, off):
        seen.append(r["root"])
        return real(r, off)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(repo_mod, "ledger_kept", counted)
        first = repo_mod.lists_reading(repos, kept, False)
        assert sorted(seen) == ["/r/a", "/r/b"] and set(first) == {"/r/a", "/r/b"}
        seen.clear()
        repos["/r/b"] = {**b, "n": 2}
        again = repo_mod.lists_reading(repos, kept, False)
        assert seen == ["/r/b"] and again["/r/a"] == first["/r/a"]
        seen.clear()
        repo_mod.lists_reading(repos, kept, True)  # the cut-over: every repo's lists lose *no lane*
        assert sorted(seen) == ["/r/a", "/r/b"]
        seen.clear()
        repo_mod.lists_reading({"/r/a": {**a}}, kept, True)  # no `n`: derived; `/r/b` no longer read
        assert seen == ["/r/a"] and set(kept) == {"/r/a"}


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


def test_the_builds_records_are_kept_beside_the_reading_and_move_no_rev():
    """A record's name or *read when* note is read by a mail read (TD-3962) and by no page: it moves no `rev`."""

    async def run():
        home = {"note": "now"}

        async def build():
            recs = [{"id": "s1", "read_when": {"note": home["note"]}}]
            return {"board": ([], ""), "counts": _counts(1), "whole": True, "records": recs}

        keeper = rows.RowsKeeper(build, client=_never)
        assert keeper.records() is None
        assert "records" not in await keeper.get()
        home["note"] = "later"
        await keeper.build_once()
        assert keeper.records()[0]["read_when"]["note"] == "later" and keeper.rev == 1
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
    got, whole = rows.made_from(repos, 3, {"n": {"a": 5, "b": 9}, "rev": 2, "rank": 4})
    assert not whole and got["rev"] == 2  # the inbox moved since: the rows claim no `rev` their queue is behind
    assert rows.later({"n": {"a": 1}, "rev": 4, "rank": None}, {"n": {"a": 3, "b": 2}, "rev": 2, "rank": 6}) == {
        "n": {"a": 3, "b": 2},
        "rev": 4,
        "rank": 6,
    }


def test_the_counts_a_build_was_made_from_carry_the_queue_readings_q():
    repos = {"a": {"n": 5}}
    assert rows.made_from(repos, 3, {"n": {"a": 5}, "rev": 3, "rank": 4, "q": 11})[0]["q"] == 11
    assert "q" not in rows.made_from(repos, 3, None)[0]  # a held reading names no counts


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
        assert keeper.rev == 2 and sent[-1] == '{"event": "rows", "rev": 2, "inbox": 1, "repos": {}}'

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
        self.entries: list[dict] = []  # the person inbox's
        self.handed: list[dict] = []  # the holders' copies the person handed, which move no `rev`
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
                    return {
                        "entries": [dict(e) for e in home.entries],
                        "handed": [dict(h) for h in home.handed],
                        "rev": home.rev,
                    }
                return await super().call(method, **kw)

        return Client


def _home_app(monkeypatch, tmp_path, home: _Home, derived: list[str] | None = None):
    ui = _app(monkeypatch, tmp_path, derived if derived is not None else [])
    monkeypatch.setattr(ui, "LocalClient", home.client([rec("grinder-1", home.roots[0])]))
    build = ui.Readings.rows_build

    async def gated(self):
        got = await build(self)
        if home.gate is not None:  # held after its reads, as a build that is still deriving is
            for _ in range(3000):  # a minute at most: past any test's requests on a loaded machine
                if home.gate.is_set():
                    break
                await asyncio.sleep(0.02)
        return got

    monkeypatch.setattr(ui.Readings, "rows_build", gated)
    return ui


def test_a_press_through_ao_then_a_reread_naming_its_counts_never_draws_its_row_back(tmp_path, monkeypatch):
    """§4.4 *It is never behind a press* (TD-3217): `ao` answers an entry — a write by another process, which this
    UI never saw — and a page naming the counts it was answered with re-reads while the build after it is held at a
    gate: it waits for the build at or past them and draws the entry gone. A Queue re-read naming nothing waits for
    none, and is put right by that build's `rows` event (§4.5 *The Queue's own time* item 2, TD-4704). The Inbox reads
    no `queue` reading since TD-3262, and waits here on the counts alone."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        assert "TD-399" in c.get("/api/person/inbox").text  # the kept rows, before the press
        home.gate = threading.Event()
        said = home.press(home.roots[0])  # by `ao`: nothing passes through this UI
        c.cookies.set(rows.COOKIE, ui._pack(said))
        threading.Timer(0.4, home.gate.set).start()
        t0 = time.monotonic()
        assert c.get("/queue?part=1").status_code == 200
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


def test_an_operations_end_holds_only_the_reread_that_names_its_counts():
    """An operation's end carries the counts its write moved (TD-3255): the keeper hears the end as an input moved
    and builds, the re-read that names the end's counts waits for rows at or past them — the build held at a gate —
    and a read that names none (another page's) takes what is kept at once; no read waits on the end itself."""

    async def run():
        home = {"row": "before", "n": 1}
        gate = asyncio.Event()
        gate.set()

        async def build():
            row, n = home["row"], home["n"]
            await gate.wait()
            return {"board": ([{"id": row}], ""), "counts": _counts(n), "whole": True}

        keeper = rows.RowsKeeper(build, client=_never)
        try:
            assert (await keeper.get(wait=2))["board"][0][0]["id"] == "before"
            gate.clear()
            home["row"], home["n"] = "after", 2  # the operation's write, its end saying n 2
            assert not hasattr(keeper, "pressed")
            end = {"n": {"r": 2}, "rev": None, "rank": None}
            reread = asyncio.ensure_future(keeper.get(at=end, wait=2))
            await asyncio.sleep(0.1)
            assert not reread.done()  # held: no build at or past the end's counts has ended
            other = await asyncio.wait_for(keeper.get(wait=2), 0.5)  # another page's read: at once
            assert other["board"][0][0]["id"] == "before"
            gate.set()
            assert (await asyncio.wait_for(reread, 1))["board"][0][0]["id"] == "after"
        finally:
            await keeper.stop()

    asyncio.run(run())


async def _until(ok, within: float = 5.0) -> None:
    t0 = asyncio.get_running_loop().time()
    while not ok():
        assert asyncio.get_running_loop().time() - t0 < within, "not within the bound"
        await asyncio.sleep(0.02)


class _Feed:
    """A client whose `list` answers `sessions` and whose subscription yields what the test puts on `events`; the
    queue's `join()` returns once the keeper has handled every event put, since the next is asked for only then."""

    def __init__(self, sessions: list[dict]) -> None:
        self.sessions = sessions
        self.events: asyncio.Queue = asyncio.Queue()
        self.subscribed = asyncio.Event()
        self.entered = 0

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        self.entered += 1
        return self

    async def __aexit__(self, *a):
        return False

    async def call(self, method, **kw):
        assert method == "list", method
        return [dict(s) for s in self.sessions]

    async def subscribe(self, omit=None, answered=None):
        if answered:
            answered()
        self.subscribed.set()
        while True:
            ev = await self.events.get()
            if ev is None:
                self.events.task_done()
                raise ConnectionError("the subscription is lost")
            yield ev
            self.events.task_done()


async def _following(feed: _Feed, build=None):
    """A started keeper on `feed`, subscribed, its asks recorded from here on (`True` urgent, `False` gathered)."""

    async def constant():
        return {"board": ([], ""), "ledger": {"n": 0, "groups": []}}

    keeper = rows.RowsKeeper(build or constant, client=feed)
    keeper.start()
    await asyncio.wait_for(feed.subscribed.wait(), 1)
    asks: list = []
    ask = keeper._ask

    def record(urgent):
        asks.append(urgent)
        ask(urgent)

    keeper._ask = record
    return keeper, asks


async def _send(feed: _Feed, *events: dict) -> None:
    for ev in events:
        feed.events.put_nowait(ev)
    await asyncio.wait_for(feed.events.join(), 1)


_S1 = {"id": "s1", "state": "idle", "name": "grinder-1"}


@pytest.mark.parametrize(
    ("event", "asked"),
    [
        ({"event": "session", "session": {**_S1, "state": "working"}}, [False]),  # moved: gathered
        ({"event": "session", "session": {**_S1, "cpu": 3}}, []),  # nothing a row reads moved
        ({"event": "session", "session": {"id": "s2", "state": "idle"}}, [False]),  # one not known yet
        ({"event": "inbox"}, [True]),
        ({"event": "repos"}, [True]),
        ({"event": "queue"}, [True]),
        ({"event": "gone", "id": "s1"}, [True]),
        ({"event": "op", "op": {"state": "running"}}, []),
        ({"event": "op", "op": {"state": "done"}}, [True]),  # its counts are the page's to name (TD-3255)
        ({"event": "counts"}, []),
    ],
)
def test_each_event_the_keeper_hears_asks_for_its_build_or_none(event, asked):
    async def run():
        feed = _Feed([_S1])
        keeper, asks = await _following(feed)
        await _send(feed, event)
        assert asks == asked  # a `queue` event's move of `rev` is the end-to-end test's
        await keeper.stop()

    asyncio.run(run())


def test_a_session_moved_twice_the_same_way_asks_once_and_a_gone_one_is_forgotten():
    async def run():
        feed = _Feed([_S1])
        keeper, asks = await _following(feed)
        working = {"event": "session", "session": {**_S1, "state": "working"}}
        await _send(feed, working, working)
        assert asks == [False]
        await _send(feed, {"event": "gone", "id": "s1"}, working)  # back under the same id: news again
        assert asks == [False, True, False]
        await keeper.stop()

    asyncio.run(run())


def test_the_events_build_and_a_queue_event_moves_rev_on_the_same_rows(monkeypatch):
    """End to end: a moved session's delta builds once `GATHER` has passed, an unmoved one never, and a `queue`
    event builds at once and moves `rev` though the rows built are the same (a Queue card is read with them)."""
    monkeypatch.setattr(rows, "GATHER", 0.05)

    async def run():
        feed = _Feed([_S1])
        built = asyncio.Event()
        begun = [0]

        async def build():
            begun[0] += 1
            built.set()
            return {"board": ([], ""), "ledger": {"n": 0, "groups": []}}

        keeper, _ = await _following(feed, build)

        async def settled():  # none asked and none under way: every build begun has ended
            while keeper._due is not None or keeper.builds < max(begun[0], 1):
                await asyncio.sleep(0.01)

        await asyncio.wait_for(settled(), 1)
        builds, rev = keeper.builds, keeper.rev
        await _send(feed, {"event": "session", "session": {**_S1, "cpu": 9}})
        await asyncio.sleep(0.2)
        assert keeper.builds == builds  # nothing a row reads moved
        built.clear()
        await _send(feed, {"event": "session", "session": {**_S1, "state": "working"}})
        await asyncio.wait_for(built.wait(), 1)
        await asyncio.wait_for(settled(), 1)
        assert keeper.builds == builds + 1 and keeper.rev == rev  # the same rows: no move
        built.clear()
        await _send(feed, {"event": "queue"})
        await asyncio.wait_for(built.wait(), 1)
        await asyncio.wait_for(settled(), 1)
        assert keeper.builds == builds + 2 and keeper.rev == rev + 1
        await keeper.stop()

    asyncio.run(run())


def test_the_keepers_stop_ends_its_following_and_never_follows_again():
    """`stop()` cancels the task while it follows: the cancel is passed on, never taken for a lost subscription
    that is followed again after `RETRY`."""

    async def run():
        feed = _Feed([_S1])
        keeper, _ = await _following(feed)
        task = keeper._task
        await asyncio.wait_for(keeper.stop(), 1)
        assert task is not None and task.done() and task.cancelled()
        await asyncio.sleep(0.05)
        assert feed.entered == 1

    asyncio.run(run())


class _never:
    """A client whose subscription never connects: the keeper builds on its asks alone."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        raise ConnectionError("no host agent in this test")

    async def __aexit__(self, *a):
        return False


class _waits(_never):
    """A client whose subscription is always about to connect: none is lost, so only a build can mark the rows down."""

    async def __aenter__(self):
        await asyncio.Event().wait()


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


def test_a_board_reading_that_could_not_be_had_builds_nothing_and_keeps_the_last_rows(tmp_path, monkeypatch):
    """The `repos` reading down: the board's note says so, and the build raises rather than keep an empty board; the
    keeper answers the rows last built (TD-3235)."""
    ui = _app(monkeypatch, tmp_path, [])
    Fake = ui.LocalClient
    down = {"on": False}

    async def call(method, **kw):
        if method == "repos" and down["on"]:
            raise ConnectionError("the host agent is down")
        async with Fake() as c:
            return await c.call(method, **kw)

    async def run():
        rd = ui.Readings(call=call)
        keeper = rows.RowsKeeper(rd.rows_build, client=_never)
        first = await keeper.get()
        assert first is not None and any(v["ledger"]["n"] >= 1 for v in first["people"].values())
        down["on"] = True
        with pytest.raises(RuntimeError, match="board items are not shown"):
            await rd.rows_build()
        assert not await keeper.build_once()  # nothing kept from the failed build
        assert await keeper.get() == first and keeper.rev == 1 and keeper.builds == 1
        await keeper.stop()

    asyncio.run(run())


def test_a_read_whose_wait_runs_out_answers_with_what_is_held():
    """A build that does not end within the read's wait: before a first build the read answers None, after a press
    the rows last kept — never waiting past `wait` (TD-3235)."""

    async def run():
        gate = asyncio.Event()
        held = {"on": True}

        async def build():
            if held["on"]:
                await gate.wait()
            return {"board": ([{"id": "x"}], ""), "ledger": {"n": 0, "groups": []}, "counts": _counts(1)}

        keeper = rows.RowsKeeper(build, client=_never)
        assert await asyncio.wait_for(keeper.get(wait=0.1), 1) is None  # the first build is held
        gate.set()
        kept = await keeper.get()
        assert kept is not None
        held["on"], gate = True, asyncio.Event()
        # a press's re-read naming counts the held build has not reached: what is kept
        assert await asyncio.wait_for(keeper.get(at=_counts(2), wait=0.1), 1) == kept
        gate.set()
        await keeper.stop()

    asyncio.run(run())


def test_a_stream_joining_is_told_the_rev_held():
    """A page's stream that opens before a first build is told nothing; once rows are kept, it is told their `rev`
    (TD-3235)."""

    async def run():
        sent: list[str] = []

        class Ws:
            async def send_text(self, t):
                sent.append(t)

        async def build():
            return {"board": ([{"id": "x"}], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)
        await keeper.join(Ws())
        assert sent == []
        assert await keeper.build_once()
        await keeper.join(Ws())
        assert sent == ['{"event": "rows", "rev": 1, "inbox": 1, "repos": {}}']

    asyncio.run(run())


def test_a_wake_with_no_build_due_builds_nothing(monkeypatch):
    """The builder woken with nothing asked goes back to waiting; an ask then builds (TD-3235)."""
    monkeypatch.setattr(rows, "TICK", 3600.0)

    async def run():
        async def build():
            return {"board": ([], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)
        assert await keeper.get() is not None and keeper.builds == 1
        keeper._wake.set()  # woken, with no build due
        await asyncio.sleep(0.1)
        assert keeper.builds == 1
        keeper.stir()
        await _until(lambda: keeper.builds == 2)
        await keeper.stop()

    asyncio.run(run())


def test_the_ticker_builds_every_tick_with_nothing_pushed(monkeypatch):
    """Rows moved by nothing pushed — what falls due — are built by the minute's tick, so none stays old (TD-3235)."""
    monkeypatch.setattr(rows, "TICK", 0.05)

    async def run():
        n = {"built": 0}

        async def build():
            n["built"] += 1
            return {"board": ([{"id": n["built"]}], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)  # no subscription: no event asks for a build
        await keeper.get()
        await _until(lambda: keeper.builds >= 3)
        assert keeper.rev >= 3
        await keeper.stop()

    asyncio.run(run())


def _request_reads(monkeypatch, ui) -> list[list[float]]:
    """Each read of the kept rows a request makes from here on, as the seconds it asked to wait, one per wait: empty
    for a read that waited for nothing. What was asked, never what it took, so a loaded machine moves none of it."""
    reads: list[list[float]] = []
    get = rows.RowsKeeper.get

    async def read(self, *a, **k):
        if ui._ROWS_DEADLINE.get() is not None:  # a request's: the keeper runs in a context of its own
            reads.append([])
        return await get(self, *a, **k)

    class Asyncio:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        @staticmethod
        async def wait_for(aw, timeout):
            if ui._ROWS_DEADLINE.get() is not None:
                reads[-1].append(timeout)
            return await asyncio.wait_for(aw, timeout)

    pair = rows.RowsKeeper.pair

    async def paired(self, *a, **k):
        reads.append([])
        return await pair(self, *a, **k)

    monkeypatch.setattr(rows.RowsKeeper, "get", read)
    monkeypatch.setattr(rows.RowsKeeper, "pair", paired)
    monkeypatch.setattr(rows, "asyncio", Asyncio())
    return reads


def test_one_request_waits_for_the_kept_rows_wait_in_all_never_once_a_read(tmp_path, monkeypatch):
    """A Queue request that names counts the kept rows are short of, with the build held past the wait, waits `WAIT`
    in all and once: the pair's wait, then the RPC with no second one (§4.5 *The Queue's own time* item 2, TD-4704).
    One that names none waits for nothing, however far the home is past the kept reading, and so does the Inbox
    (TD-3262). The waits are counted, not timed: a ceiling on a request's time is one a loaded machine passes
    (TD-3352)."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        assert "TD-399" in c.get("/api/person/inbox").text  # the first build kept
        monkeypatch.setattr(rows, "WAIT", 0.2)  # only now: the first build has the whole wait to come in
        reads = _request_reads(monkeypatch, ui)
        home.gate = threading.Event()  # every build from here on held, past the wait
        said = home.press(home.roots[0])  # the home past the kept rows
        try:
            for route in ("/queue", "/queue?part=1"):
                reads.clear()
                assert c.get(route).status_code == 200
                assert reads and not any(reads), (route, reads)  # it names nothing: it waits for nothing
            c.cookies.set(rows.COOKIE, ui._pack(said))
            for route in ("/queue", "/queue?part=1"):
                reads.clear()
                assert c.get(route).status_code == 200
                waited = [r for r in reads if r]
                assert len(waited) == 1, (route, reads)
                assert all(0 < t <= rows.WAIT for t in waited[0]), (route, reads)
            c.cookies.clear()
            for route in ("/inbox", "/api/person/inbox"):  # read no `queue` reading, and wait on no serial (TD-3262)
                reads.clear()
                assert c.get(route).status_code == 200
                assert reads and not any(reads), (route, reads)
        finally:
            home.gate.set()


def test_ao_card_and_the_counts_before_the_first_build_derive_rather_than_read_no_rows(tmp_path, monkeypatch):
    """`ao card`'s road through the UI and the top bar's counts have no *still loading* to say: before a first build
    that has not come within the wait they derive, as a process with no keeper does, so the card's mail is there and
    the counts count the board's rows, derived (review of #6061, TD-3217)."""
    home = _Home(tmp_path)
    derived: list[str] = []
    ui = _home_app(monkeypatch, tmp_path, home, derived)
    monkeypatch.setattr(rows, "WAIT", 0.2)
    seen: list = []
    view = ui.card_view

    def card_view(queue, mail, id, *a, **k):
        seen.append(mail)
        return view(queue, mail, id, *a, **k)

    monkeypatch.setattr(ui, "card_view", card_view)
    client = home.client([rec("grinder-1", home.roots[0])])

    class WithCard(client):
        async def call(self, method, **kw):
            got = await super().call(method, **kw)
            if method == "queue":
                got["cards"] = [{"id": "c1", "top": {"qid": "samscrape#TD-399"}, "rows": []}]
            return got

    monkeypatch.setattr(ui, "LocalClient", WithCard)
    home.gate = threading.Event()  # the first build held past the wait
    try:
        with TestClient(ui.create_app()) as c:
            assert c.get("/api/person/inbox").json()["rows_loading"]  # a page says still loading
            c.get("/api/queue/card?id=samscrape%23TD-399")
            assert seen and "TD-399" in json.dumps(seen[-1], default=str), seen

            async def counts():
                rd = ui.Readings(call=lambda method, **kw: _call(WithCard, method, **kw))
                rd.rows = rows.RowsKeeper(_held(home), client=_never)
                derived.clear()
                held = await rd.counts_now(watching=False)
                assert [d for d in derived if d.endswith("board")], derived  # derived, never the loading view's
                return held, await _derived_counts(ui, WithCard)

            held, alone = asyncio.run(counts())
            assert held == alone  # what a process with no keeper counts
    finally:
        home.gate.set()


async def _call(client, method, **kw):
    async with client() as c:
        return await c.call(method, **kw)


def _held(home):
    async def build():
        while not home.gate.is_set():
            await asyncio.sleep(0.02)
        raise RuntimeError("held")

    return build


async def _derived_counts(ui, client):
    rd = ui.Readings(call=lambda method, **kw: _call(client, method, **kw))
    return await rd.counts_now(watching=False)


def _ledger_home(tmp_path, monkeypatch):
    """Two repos whose ledgers each hold an entry that waits on the person, each reading named by its root, and the
    ledger's derivation counted by repo (`inbox._ledger_group`) at a minute the test holds still."""
    from datetime import UTC, datetime

    from shiftlead.ui import inbox

    home = _Home(tmp_path, roots=("samscrape", "contractmatch"))
    for root in home.roots:
        home.repos[root]["name"] = root.rpartition("/")[2]
    ui = _home_app(monkeypatch, tmp_path, home)
    clock = {"now": datetime(2026, 12, 16, 9, 30, 5, tzinfo=UTC)}
    real_lf = ui.ledger_for_you

    def at_clock(repos, fleet, named=None, now=None, *a, **k):
        return real_lf(repos, fleet, named, now or clock["now"], *a, **k)

    monkeypatch.setattr(ui, "ledger_for_you", at_clock)
    seen: list[str] = []
    real = inbox._ledger_group

    def counted(root, r, c):
        seen.append(str(root))
        return real(root, r, c)

    monkeypatch.setattr(inbox, "_ledger_group", counted)
    return home, ui, clock, seen


def test_a_build_derives_again_only_the_ledger_rows_of_the_repo_whose_reading_moved(tmp_path, monkeypatch):
    """Each repo's ledger rows that wait on the person are kept by the build with the `n` they were read from and what
    they read beside it: a build after one repo's reading moved derives that repo's alone, and the rows a page draws
    are the rows a whole build derives (TD-3245)."""
    home, ui, _clock, seen = _ledger_home(tmp_path, monkeypatch)

    async def run():
        rd = ui.Readings()
        first = await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)
        assert [g["repo"] for g in first["people"][ui.PERSON]["ledger"]["groups"]] == ["samscrape", "contractmatch"]
        seen.clear()
        again = await rd.rows_build()
        assert seen == [] and again["people"][ui.PERSON]["ledger"] == first["people"][ui.PERSON]["ledger"]
        home.repos[home.roots[1]]["n"] += 1  # its reading replaced, its ledger and boards as they were
        moved = await rd.rows_build()
        assert seen == [home.roots[1]], seen
        whole = await ui.Readings().rows_build()  # a build that keeps nothing derives every repo
        assert moved["people"][ui.PERSON]["ledger"] == whole["people"][ui.PERSON]["ledger"]

    asyncio.run(run())


def test_what_every_repos_ledger_rows_read_beside_their_reading_derives_every_repo_again(tmp_path, monkeypatch):
    """What a repo's ledger rows read beside its own reading moves them all (TD-3245): another repo's ledger (an entry
    or a line of one can cover, hold or gate another's), the person inbox, the minute (an answer's age, a claim's
    lease); a session's
    state moving turn by turn derives none, nor the person inbox's questions stamped with it, until the inbox's
    `rev` moves."""
    home, ui, clock, seen = _ledger_home(tmp_path, monkeypatch)
    fleet = [rec("grinder-1", home.roots[0])]
    # a question the session asked: the UI's read stamps it with its asker's state and its age
    home.entries = [{"id": "m-1", "from": "grinder-1", "kind": "ask", "text": "which?", "at": "2026-12-16T09:00:00Z"}]

    async def call(method, **kw):
        if method == "list":
            return [dict(f) for f in fleet]
        return await ui.agent_call(method, **kw)

    async def run():
        from datetime import timedelta

        rd = ui.Readings(call=call)
        await rd.rows_build()
        seen.clear()
        fleet[0]["state"] = "idle"
        await rd.rows_build()
        assert seen == [], "a session's state derived the ledger rows again"
        home.rev += 1  # the person inbox written: its questions are what every repo's rows read
        await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)
        seen.clear()
        r = home.repos[home.roots[0]]
        r["ledger"]["entries"] = [*r["ledger"]["entries"], {"id": "TD-400", "title": "new", "for_page": "pickable"}]
        r["n"] += 1
        built = await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)
        assert "samscrape#TD-400" in built["people"][ui.PERSON]["ledger"]["entries"]
        seen.clear()
        clock["now"] += timedelta(minutes=1)
        await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)
        seen.clear()
        fleet[0]["state"] = "exited"  # a session that ended: a claim of its holds nothing
        await rd.rows_build()
        assert sorted(seen) == sorted(home.roots)

    asyncio.run(run())


def test_a_hand_off_added_or_dismissed_derives_the_ledger_rows_again_with_the_inbox_rev_unchanged(
    tmp_path, monkeypatch
):
    """A hand-off is the holder's copy, in its session inbox, so the person inbox's `rev` does not move when **Have a
    session do it** sends one or **Dismiss** closes it: the kept rows are told by what a row reads of it (TD-3245).
    Added, the entry reads *handed to* its seat; dismissed, it is the person's again; each as a whole build reads it."""
    home, ui, clock, seen = _ledger_home(tmp_path, monkeypatch)
    root = home.roots[0]
    fleet = [rec("grinder-1", root, unattended=True)]
    home.queue_n = None

    async def call(method, **kw):
        if method == "list":
            return [dict(f) for f in fleet]
        return await ui.agent_call(method, **kw)

    def answered(built):
        groups = built["people"][ui.PERSON]["ledger"]["groups"]
        row = next(r for g in groups if g["repo"] == "samscrape" for r in g["rows"] if r["id"] == "TD-399")
        return (row.get("answered") or {}).get("kind")

    async def whole():
        return answered(await ui.Readings(call=call).rows_build())

    async def run():
        rd = ui.Readings(call=call)
        assert answered(await rd.rows_build()) is None
        seen.clear()
        sent = (clock["now"]).isoformat()
        home.handed = [
            {
                "id": "m-h1",
                "holder": "grinder-1",
                "holder_name": "grinder-1",
                "holder_state": "working",
                "at": sent,
                "entry": {"key": "samscrape:TD-399", "refs": ["TD-399"], "handed_at": sent},
                "outcome": None,
            }
        ]
        got = answered(await rd.rows_build())
        assert seen, "a hand-off added derived no ledger rows again"
        assert got == "handed" == await whole()
        seen.clear()
        home.handed[0]["holder_state"] = "idle"  # the holder's state stamped on the copy moves no row
        await rd.rows_build()
        assert seen == [], seen
        home.handed = []  # dismissed: the holder's copy is closed and the `inbox` read lists it no more
        got = answered(await rd.rows_build())
        assert seen, "a hand-off dismissed derived no ledger rows again"
        assert got is None and await whole() is None

    asyncio.run(run())


def test_a_build_is_one_reading_whose_files_are_read_once(tmp_path, monkeypatch):
    """The rows' build is one reading (`sessionorc.reading.one_reading`, TD-3372): this host's entry and each
    checkout's board path, which it asks for for every row it links and lays, are read once a build, and again the
    next build; outside a build nothing is kept."""
    from sessionorc import hosts, reading, workorders

    home, ui, _clock, _seen = _ledger_home(tmp_path, monkeypatch)
    hosts_read: list[str] = []
    boards_read: list[str] = []
    real_host, real_board = hosts._local_host, workorders._board_path

    def host_counted():
        hosts_read.append("local")
        return real_host()

    def board_counted(root):
        boards_read.append(str(root))
        return real_board(root)

    monkeypatch.setattr(hosts, "_local_host", host_counted)
    monkeypatch.setattr(workorders, "_board_path", board_counted)

    async def run():
        rd = ui.Readings()
        first = await rd.rows_build()
        assert hosts_read == ["local"], hosts_read
        assert len(boards_read) == len(set(boards_read)), boards_read
        hosts_read.clear()
        boards_read.clear()
        again = await rd.rows_build()
        assert hosts_read == ["local"], "a build read what the last one kept"
        assert again["people"][ui.PERSON]["ledger"] == first["people"][ui.PERSON]["ledger"]
        assert again["board"] == first["board"]

    asyncio.run(run())
    assert reading.memo() is None
    hosts_read.clear()
    hosts.local_host()
    hosts.local_host()
    assert hosts_read == ["local", "local"], "outside a reading each ask reads"


def test_once_keeps_a_value_for_the_reading_and_nothing_that_raised():
    """`reading.once` (TD-3372): outside a reading `make` runs each time; inside, once per key; a `make` that raises
    keeps nothing, so the next ask runs it again."""
    from sessionorc import reading

    made: list[int] = []

    def make():
        made.append(1)
        return len(made)

    assert reading.once("k", make) == 1 and reading.once("k", make) == 2
    with reading.one_reading():
        assert reading.once("k", make) == 3 and reading.once("k", make) == 3
        assert reading.once("other", make) == 4

        def fails():
            raise OSError("gone")

        with pytest.raises(OSError):
            reading.once("bad", fails)
        assert reading.once("bad", make) == 5
    assert reading.once("k", make) == 6


def test_kept_copy_is_a_copy_of_its_own():
    """The kept rows are copied for each build by a pickle's round trip (TD-3372): the copy equals what was kept, a
    write into it reaches nothing kept, and a value pickle refuses is copied as before."""
    from shiftlead.ui import inbox

    kept = [{"row": "board", "at": datetime(2026, 12, 16, tzinfo=UTC), "answers": [{"label": "Go"}], "t": (1, 2)}]
    got = inbox.kept_copy(kept)
    assert got == kept and got is not kept
    got[0]["answers"][0]["label"] = "Not yet"
    got[0]["sig"] = "x"
    assert kept[0]["answers"][0]["label"] == "Go" and "sig" not in kept[0]
    odd = [{"f": lambda: 1}]  # no pickle takes a lambda
    assert inbox.kept_copy(odd)[0]["f"] is odd[0]["f"]


# ---- a build's end (TD-3411) ----


def _large(rows_n: int = 400) -> dict:
    """A reading whose pickle is past ten frames, one value standing in it twice."""
    shared = {"id": "TD-1", "title": "one value"}
    board = [{"id": f"r-{i}", "title": f"row {i} " + chr(97 + i % 26) * 2000, "n": i} for i in range(rows_n)]
    return {"board": (board, ""), "people": {"person": {"later": [shared], "cards": {"c": shared}}}}


def test_the_pickle_is_written_in_frames_and_gives_the_interpreter_up_at_each(monkeypatch):
    sizes: list[int] = []
    given: list[int] = []  # how many frames had been written at each give-up
    real = rows._Frames.write

    def write(self, frame):
        sizes.append(len(frame))
        return real(self, frame)

    monkeypatch.setattr(rows._Frames, "write", write)
    monkeypatch.setattr(rows.time, "sleep", lambda s: given.append(len(sizes)) if s == 0 else None)
    got = _large()
    back = rows.pickle.loads(rows.pickled(got))
    assert len(sizes) > 10 and max(sizes) <= 128 * 1024
    assert given == list(range(1, len(sizes) + 1))
    assert back == got
    person = back["people"]["person"]
    assert person["later"][0] is person["cards"]["c"], "a shared value reads back shared"


def _nested(depth: int, leaf):
    """`leaf` under `depth` containers, dicts, lists and tuples in turn, each with a sibling before it."""
    for i in range(depth):
        leaf = ({"a": i, "k": leaf}, [i, leaf], (i, leaf))[i % 3]
    return leaf


@pytest.mark.parametrize("depth", range(9))
def test_the_compare_answers_as_equality_does_at_every_depth(depth):
    nan = float("nan")
    leaves = [
        ({"x": 1}, {"x": 1}),
        ({"x": 1}, {"x": 2}),  # a value
        ({"x": 1}, {"y": 1}),  # a key
        ({"x": None}, {"y": None}),
        ({"x": 1}, {"x": 1, "y": 2}),  # a length
        ([1, 2], [1, 2, 3]),
        ([1, 2], [2, 1]),
        ([1, 2], (1, 2)),  # a type
        ([], {}),
        ({"x": 1}, None),
        (1, [1]),
        (1, 1.0),
        (1, True),
        ("1", 1),
        ([nan], [nan]),  # the one object: equal within a container
        ([float("nan")], [float("nan")]),
        (Counter(a=1, b=0), Counter(a=1)),  # subclasses with a comparison of their own
        (Counter(a=1), {"a": 1}),
        (OrderedDict(a=1, b=2), OrderedDict(b=2, a=1)),
        (defaultdict(list, a=1), {"a": 1}),
    ]
    for a, b in leaves:
        x, y = _nested(depth, a), _nested(depth, b)
        assert rows.same(x, y) is (x == y), (depth, a, b)
        assert rows.same(y, x) is (y == x), (depth, b, a)


def test_the_compare_hands_equality_no_container_of_its_first_levels(monkeypatch):
    def containers(x, level: int = 1) -> dict[int, int]:
        if not isinstance(x, dict | list | tuple):
            return {}
        out = {id(x): level}
        for v in x.values() if isinstance(x, dict) else x:
            out |= containers(v, level + 1)
        return out

    handed: list = []
    real = rows.operator.eq
    monkeypatch.setattr(rows.operator, "eq", lambda a, b: handed.extend((a, b)) or real(a, b))
    a, b = _nested(8, "leaf"), json.loads(json.dumps("leaf"))
    b = _nested(8, b)
    levels = containers(a) | containers(b)
    assert rows.same(a, b)
    assert sorted({levels[id(x)] for x in handed if id(x) in levels}) == [rows.LEVELS + 1]
    handed.clear()
    assert not rows.same(_nested(3, [1]), _nested(3, {"x": 1})) and not rows.same(_nested(2, [1]), _nested(2, 1))
    assert not [x for x in handed if isinstance(x, dict | list | tuple)], "two kinds are told apart without it"
    handed.clear()
    assert not rows.same([1, 2, 3], [0, 2, 3]) and handed == [1, 0], "it stops at the first difference"


@pytest.mark.parametrize("depth", range(9))
def test_the_compare_without_the_clocks_words_answers_as_two_unclocked_copies_do(depth):
    leaves = [
        ({"x": 1, "age": "1m"}, {"x": 1, "age": "2m"}),  # a clock's word alone
        ({"x": 1, "age": "1m"}, {"x": 1}),
        ({"x": 1, "age": "1m"}, {"x": 2, "age": "1m"}),
        ({"x": 1}, {"x": 1, "y": 2}),
        ([{"left": "3h"}], [{"left": "2h"}]),
        ([{"left": "3h"}], [{"left": "3h"}, {}]),
        (({"age": 1},), [{"age": 2}]),  # a tuple reads as a list once copied
        ({"x": 1}, None),
        ([1, 2], [2, 1]),
    ]
    for a, b in leaves:
        x, y = _nested(depth, a), _nested(depth, b)
        want = rows.unclocked(x) == rows.unclocked(y)
        assert rows.same_unclocked(x, y) is want, (depth, a, b)
        assert rows.same_unclocked(y, x) is want, (depth, b, a)


def test_the_compare_without_the_clocks_words_copies_nothing_of_what_stands_equal(monkeypatch):
    def copied(x):
        raise AssertionError("a copy of an equal value")

    a = _nested(8, [{"id": "TD-1", "age": "1m"}])
    monkeypatch.setattr(rows, "unclocked", copied)
    assert rows.same_unclocked(a, _nested(8, [{"id": "TD-1", "age": "1m"}]))


def test_a_reading_put_out_of_place_is_let_go_piece_by_piece_and_never_written():
    """Each container of the first levels is gone before what it holds, and a part shared elsewhere stands as it was."""

    class Row(dict):
        """A row that says when it is freed, and how many of its fellows had been."""

        def __del__(self):
            freed.append(self["id"])

    freed: list[str] = []
    shared = [Row(id="kept")]
    held = [{"board": ([Row(id="a"), Row(id="b")], ""), "lists": {"/r": shared}}]
    held.append((held[0], None))  # the comparisons share the reading's own values
    rows.let_go(held)
    assert not held and sorted(freed) == ["a", "b"] and shared == [{"id": "kept"}]


async def _until(said, bound: float = 5.0) -> None:
    """Wait for `said()`, on the loop, failing past `bound`."""
    end = time.monotonic() + bound
    while not said():
        assert time.monotonic() < end, "never came"
        await asyncio.sleep(0.005)


def test_while_a_build_ends_the_loop_answers_the_last_rows_and_a_press_keeps_its_hold():
    """The end is held at a gate on its thread: a read is answered meanwhile, with the last rows. A press during the
    build and one during its end keep their holds past the step, and the kept reading's serial is the one from the
    build's start, so both re-reads wait for the next build, which ends both holds."""

    async def run():
        home = {"row": "a"}
        reads, gate, ending = asyncio.Event(), threading.Event(), threading.Event()
        reads.set()
        gate.set()

        async def build():
            row = home["row"]
            await reads.wait()
            return {"board": ([{"id": row}], "")}

        def parts(got):
            ending.set()
            assert gate.wait(10)
            return got, None

        keeper = rows.RowsKeeper(build, client=_never, parts=parts)
        before = keeper.press()
        keeper.hold([("id", "m-0")], before)
        assert await keeper.build_once() and not keeper.held()

        home["row"] = "b"
        reads.clear()
        gate.clear()
        ending.clear()
        one = asyncio.ensure_future(keeper.build_once())
        await asyncio.sleep(0)
        during_build = keeper.press()
        keeper.hold([("id", "m-1")], during_build)
        reads.set()
        await _until(ending.is_set)
        assert pickle.loads(keeper._blob)["board"][0] == [{"id": "a"}] and keeper.ready()
        assert keeper.peek()["board"][0] == [{"id": "a"}] and keeper.rev == 1, "nothing is in place before the step"
        during_end = keeper.press()
        keeper.hold([("id", "m-2")], during_end)
        assert not one.done()
        gate.set()
        assert await one
        assert keeper.peek()["board"][0] == [{"id": "b"}] and keeper.rev == 2
        assert keeper.held() == {("id", "m-1"), ("id", "m-2")}
        assert keeper.after(before) and not keeper.after(during_build) and not keeper.after(during_end)
        assert await keeper.build_once()
        assert not keeper.held() and keeper.after(during_end)

    asyncio.run(run())


def test_a_page_is_answered_with_the_last_rows_while_a_build_ends(tmp_path, monkeypatch):
    """The same over the app: a page's read of the kept rows comes back while the end is held on its thread."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    gate, ending = threading.Event(), threading.Event()
    gate.set()
    real = ui.rows_parts

    def parts(got):
        ending.set()
        assert gate.wait(30)
        return real(got)

    monkeypatch.setattr(ui, "rows_parts", parts)
    with TestClient(ui.create_app()) as c:
        assert "TD-399" in c.get("/api/person/inbox").text
        ending.clear()
        gate.clear()
        try:
            home.press(home.roots[0])  # the entry goes at the home; the build that learns it is held at its end
            assert c.post("/api/settings/nothing", json={}).status_code >= 400  # any write asks a build
            assert ending.wait(10)
            r = c.get("/api/person/inbox")
            assert r.status_code == 200 and "TD-399" in r.text and not gate.is_set()
        finally:
            gate.set()


def test_an_end_that_raises_is_a_build_that_failed(monkeypatch, caplog):
    """A surprise in the end, on its thread or in the step: the rows last built stand, whole, and the next is tried."""
    monkeypatch.setattr(rows, "RETRY", 0.01)

    async def run(at: str):
        home = {"row": "a", "n": 1}
        bad = {"on": False}
        lines: list[dict] = []

        async def build():
            return {"board": ([{"id": home["row"]}], ""), "counts": _counts(home["n"]), "repos_n": {"r": home["n"]}}

        def surprise(x, *_a):
            if bad["on"]:
                raise ValueError("a bad row")
            return (x, None) if at == "parts" else (False, False)

        keeper = rows.RowsKeeper(build, client=_waits, keep=lines.append, **{at: surprise})
        assert await keeper.get() is not None
        took = keeper.took_ms
        home.update(row="b", n=2)
        bad["on"] = True
        keeper.hold([("id", "m-1")], keeper.press())  # asks the build that fails, and is `present`'s to read
        await _until(lambda: keeper.error is not None)
        assert keeper.error == "ValueError: a bad row"
        assert (await keeper.get())["board"][0] == [{"id": "a"}]
        assert (keeper.rev, keeper.builds, keeper.took_ms, keeper.counts) == (1, 1, took, _counts(1))
        assert keeper.held() == {("id", "m-1")} and keeper.down is None
        bad["on"] = False
        await _until(lambda: keeper.builds == 2)
        assert (await keeper.get())["board"][0] == [{"id": "b"}] and keeper.error is None and not keeper.held()
        await _until(lambda: not lines[-1].get("failed"))  # its line is written after the step
        await keeper.stop()
        failed = [x for x in lines if x.get("failed")]
        assert failed and all(set(x) == {"at", "control", "failed", "why"} for x in failed)
        assert [x["moved"] for x in lines if not x.get("failed")] == [1, 1], "judged against the last build kept"

    for at in ("parts", "present"):
        asyncio.run(run(at))


def test_a_builds_line_says_its_wait_its_own_work_its_end_and_the_repos_that_moved(tmp_path, monkeypatch):
    home = _Home(tmp_path, roots=("samscrape", "contractmatch"))
    ui = _home_app(monkeypatch, tmp_path, home)

    async def slow(method, **kw):
        if method == "list":
            await asyncio.sleep(0.05)
        async with ui.LocalClient() as c:
            return await c.call(method, **kw)

    async def run():
        lines: list[dict] = []
        rd = ui.Readings(call=slow)
        keeper = rows.RowsKeeper(rd.rows_build, client=_never, parts=ui.rows_parts, keep=lines.append)
        for move in ((), (), home.roots[:1], home.roots):
            for root in move:
                home.repos[root]["n"] += 1
            assert await keeper.build_once()
        return lines, keeper

    lines, keeper = asyncio.run(run())
    assert [x["moved"] for x in lines] == [2, 0, 1, 2]  # every repo at the first build
    for x in lines:
        assert sum(x["reads"].values()) == pytest.approx(x["read_ms"], abs=0.5) and "list" in x["reads"]
        assert set(x) == {"at", "control", "build_ms", "read_ms", "reads", "work_ms", "keep_ms", "moved"} | {
            *("cpu_ms", "gc_ms", "parts")  # what the build ran itself, and where its time went (TD-3463)
        }
        assert x["cpu_ms"] > 0 and 0 <= x["gc_ms"] <= x["cpu_ms"] + 1
        assert {"inbox", "board", "lists", "ledger", "states", "sections", "later"} <= set(x["parts"])
        assert x["work_ms"] == pytest.approx(x["build_ms"] - x["read_ms"]) and x["work_ms"] > 0
        assert x["read_ms"] >= 50 and x["keep_ms"] >= 0
    assert keeper.work_ms == pytest.approx(lines[-1]["work_ms"], abs=0.2)
    assert not {"read_ms", "repos_n", "counts", "whole", "work"} & set(keeper.peek())


def test_a_reading_with_no_n_always_moved():
    assert rows.repos_moved({"a": 1, "b": 2}, None) == 2
    assert rows.repos_moved({"a": 1, "b": None}, {"a": 1, "b": None}) == 1
    assert rows.repos_moved({"a": 1, "c": 1}, {"a": 1, "b": 2}) == 1  # a repo first read; one gone is no reading
    assert rows.repos_moved(None, {"a": 1}) is None


def test_a_page_answers_the_builds_time_and_its_own_work(tmp_path, monkeypatch):
    ui = _home_app(monkeypatch, tmp_path, _Home(tmp_path))
    with TestClient(ui.create_app()) as c:
        c.get("/settings")
        r = c.get("/inbox")
        assert 0 < float(r.headers["x-rows-work"]) <= float(r.headers["x-rows-build"])


# ---- an event the kept rows already hold asks for no build (TD-3581) ----


def _q(q: int, n: int = 1, root: str = "r", rank: int | None = 1, rev: int = 1) -> dict:
    return {"n": {root: n}, "rev": rev, "rank": rank, "q": q}


def _queue_ev(q: int, **kw) -> dict:
    return {"event": "queue", "counts": _q(q, **kw)}


def _repos_ev(n: int, root: str = "r") -> dict:
    return {"event": "repos", "root": root, "repo": {"n": n}}


class _Gated:
    """A build answering the counts `home` held as it began, held at `gate` while it is closed."""

    def __init__(self) -> None:
        self.home = _q(1)
        self.gate = asyncio.Event()
        self.gate.set()
        self.begun = 0
        self.fail = False

    async def __call__(self):
        self.begun += 1
        counts = {**self.home, "n": dict(self.home["n"])}
        await self.gate.wait()
        if self.fail:
            self.fail = False
            raise RuntimeError("no")
        return {"board": ([], ""), "counts": counts, "whole": True}


async def _idle(keeper, build) -> None:
    await _until(lambda: not keeper.busy and keeper._next_due() is None and keeper.builds >= 1)


async def _started(build) -> tuple[rows.RowsKeeper, _Feed, list]:
    lines: list[dict] = []
    feed = _Feed([_S1])
    keeper = rows.RowsKeeper(build, client=feed, keep=lines.append)
    keeper.start()
    await asyncio.wait_for(feed.subscribed.wait(), 1)
    await _idle(keeper, build)
    return keeper, feed, lines


def test_an_event_the_kept_reading_meets_asks_no_build():
    async def run():
        build = _Gated()
        keeper, feed, _ = await _started(build)
        begun = build.begun
        await _send(feed, _queue_ev(1), _repos_ev(1))
        assert keeper._next_due() is None and not keeper._events
        await asyncio.sleep(0.1)
        assert build.begun == begun
        await keeper.stop()

    asyncio.run(run())


@pytest.mark.parametrize(("during", "more"), [(2, 0), (3, 1)])
def test_an_event_heard_during_a_build_leaves_one_waiting_only_where_the_build_does_not_meet_it(during, more):
    async def run():
        build = _Gated()
        keeper, feed, lines = await _started(build)
        begun = build.begun
        build.gate.clear()
        build.home = _q(2)
        await _send(feed, _queue_ev(2))
        await _until(lambda: build.begun == begun + 1)
        await _send(feed, _queue_ev(during))  # not met by the kept reading, still q 1
        build.home = _q(during)
        build.gate.set()
        await _until(lambda: build.begun == begun + 1 + more)
        await _idle(keeper, build)
        await asyncio.sleep(0.1)
        assert build.begun == begun + 1 + more and not keeper._events
        assert all(x["told_ms"] > 0 for x in lines[1:])
        await keeper.stop()

    asyncio.run(run())


@pytest.mark.parametrize("event", [{"event": "repos", "root": "r", "repo": None}, {"event": "queue", "counts": None},
                                   {"event": "queue", "counts": {"n": {"r": 1}, "rev": 1, "rank": 1}}])  # fmt: skip
def test_an_event_naming_no_counts_asks_and_is_not_timed(event):
    async def run():
        build = _Gated()
        keeper, feed, lines = await _started(build)
        begun = build.begun
        await _send(feed, event)
        await _until(lambda: build.begun == begun + 1)
        await _idle(keeper, build)
        assert not keeper._events and "told_ms" not in lines[-1]
        await keeper.stop()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("kept", "event"),
    [
        (_q(1), _queue_ev(2)),  # `q` alone
        ({"n": {"r": 1}, "rev": 1, "rank": None}, _queue_ev(2)),  # the first counted one after a held reading
        (_q(1), _repos_ev(1, "new")),  # a root the kept counts lack
        (_q(1), _queue_ev(1, root="new")),
    ],
)
def test_an_event_for_a_count_the_kept_reading_does_not_name_or_has_not_reached_asks_a_build(kept, event):
    async def run():
        build = _Gated()
        build.home = kept
        keeper, _, _ = await _started(build)
        assert not rows.meets(keeper.counts, rows.named_by(event))
        keeper._heard(event)
        assert keeper._event_due is not None
        await keeper.stop()

    asyncio.run(run())


def test_an_event_no_reading_meets_asks_one_build_and_is_dropped_untimed_a_minute_later(monkeypatch):
    monkeypatch.setattr(rows, "EVENT_KEEP", 0.3)

    async def run():
        build = _Gated()
        keeper, feed, lines = await _started(build)
        begun = build.begun
        await _send(feed, _queue_ev(99))
        await _until(lambda: build.begun == begun + 1)
        await _idle(keeper, build)
        await asyncio.sleep(0.1)
        assert build.begun == begun + 1 and keeper._events  # kept for its timing alone
        await asyncio.sleep(0.3)
        build.home = _q(99)
        keeper.stir()  # a build that would meet it
        await _until(lambda: build.begun == begun + 2)
        await _idle(keeper, build)
        assert not keeper._events and all("told_ms" not in x for x in lines)
        await keeper.stop()

    asyncio.run(run())


_OTHER_ASKS = ("press", "stir", "get", "session", "gone", "inbox", "op", "resubscribe", "retry", "minute")


@pytest.mark.parametrize("other", _OTHER_ASKS)
def test_every_ask_but_an_events_runs_its_build_when_the_build_under_way_meets_every_event(monkeypatch, other):  # noqa: C901 — TD-3730
    monkeypatch.setattr(rows, "GATHER", 0.05)
    monkeypatch.setattr(rows, "RETRY", 0.05)

    async def run():  # noqa: C901 — TD-3730
        build = _Gated()
        if other == "minute":
            monkeypatch.setattr(rows, "TICK", 0.5)
        keeper, feed, _ = await _started(build)
        await _idle(keeper, build)
        build.gate.clear()
        build.home = _q(2)
        begun = build.begun
        await _send(feed, _queue_ev(2))
        await _until(lambda: build.begun == begun + 1)
        await _send(feed, _queue_ev(2))  # this build meets it: alone it leaves no build waiting
        held = None
        if other == "press":
            keeper.press()
        elif other == "stir":
            keeper.stir()
        elif other == "get":
            held = asyncio.ensure_future(keeper.get(at={"n": {"r": 5}}, wait=0.2))
        elif other == "session":
            await _send(feed, {"event": "session", "session": {**_S1, "state": "working"}})
        elif other == "gone":
            await _send(feed, {"event": "gone", "id": "s1"})
        elif other == "inbox":
            await _send(feed, {"event": "inbox"})
        elif other == "op":
            await _send(feed, {"event": "op", "op": {"state": "done"}})
        elif other == "resubscribe":
            feed.subscribed.clear()
            feed.events.put_nowait(None)  # not an event: the subscription is lost, and made again
            await asyncio.wait_for(feed.subscribed.wait(), 1)
        elif other == "retry":
            build.fail = True
        elif other == "minute":
            await asyncio.sleep(0.55)
        await asyncio.sleep(0.02)
        build.gate.set()
        await _until(lambda: build.begun >= begun + 2)
        if held is not None:
            await held
        await keeper.stop()

    asyncio.run(run())


def test_a_build_of_another_q_or_rank_moves_rev_though_its_rows_are_the_same():
    async def run():
        build = _Gated()
        keeper = rows.RowsKeeper(build, client=_never)
        assert await keeper.build_once()
        revs = []
        for counts in (_q(1), _q(2), _q(2, rank=7), {"n": {"r": 1}, "rev": 1, "rank": None}, _q(2, rank=7)):
            build.home = counts
            assert await keeper.build_once()
            revs.append(keeper.rev)
        assert revs == [1, 2, 3, 4, 5]

    asyncio.run(run())


def test_told_ms_is_the_longest_wait_of_the_events_a_build_met_and_absent_where_it_met_none():
    async def run():
        build, lines = _Gated(), []
        keeper = rows.RowsKeeper(build, client=_never, keep=lines.append)
        assert await keeper.build_once()
        keeper._heard(_queue_ev(2))
        await asyncio.sleep(0.2)
        keeper._heard(_repos_ev(2))
        await asyncio.sleep(0.05)
        build.home = _q(2, n=2)
        assert await keeper.build_once()
        assert await keeper.build_once()
        first, met, after = lines
        assert "told_ms" not in first and "told_ms" not in after and 250 <= met["told_ms"] < 2000

    asyncio.run(run())
