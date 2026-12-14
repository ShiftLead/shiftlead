"""The rows a page draws, kept by the UI process (design §4.4 *The rows a page draws*, §4.5 *Responsiveness* rule 1;
TD-3192): a page request derives no ledger or board rows once a build has kept them, the first page after every
stream has closed reads them, a re-read after a press waits for a build begun after it, and a build reads the
`repos` reading once."""

from __future__ import annotations

import asyncio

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
    """The same functions, the same readings: what the build keeps is what a request derived before it."""
    ui = _app(monkeypatch, tmp_path, [])

    async def both():
        kept = await ui.Readings().rows_build()
        rd = ui.Readings()
        fleet = await rd.call("list")
        inbox = await rd.person_inbox(fleet)
        derived = {
            "board": await rd.board_all(),
            "ledger": await rd.ledger_view(fleet, inbox["entries"], inbox.get("handed") or ()),
        }
        return kept, derived

    kept, derived = asyncio.run(both())
    assert kept == derived and kept["ledger"]["n"] >= 1


def test_a_build_reads_the_repos_reading_once(tmp_path, monkeypatch):
    calls: list[str] = []
    ui = _app(monkeypatch, tmp_path, [], calls)
    asyncio.run(ui.Readings().rows_build())
    assert calls.count("repos") == 1, calls  # every repo's ledger and boards, in the one reading


def test_a_reread_after_a_press_waits_for_a_build_begun_after_it():
    """A press answered quickly, then re-read, never draws its row back: the read waits for the build that began
    after the press, here held at a gate the test opens; a read with no press meanwhile takes what is kept."""

    async def run():
        state = {"row": "before"}
        gate = asyncio.Event()
        held = {"on": False}

        async def build():
            row = state["row"]
            if held["on"]:
                await gate.wait()
            return {"board": ([{"id": row}], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)
        assert (await keeper.get())["board"][0][0]["id"] == "before"
        held["on"], state["row"] = True, "after"
        keeper.pressed()
        reread = asyncio.ensure_future(keeper.get())
        await asyncio.sleep(0.1)
        assert not reread.done()  # held: the press's build has not ended
        gate.set()
        got = await asyncio.wait_for(reread, 1)
        assert got["board"][0][0]["id"] == "after" and keeper.rev == 2
        await keeper.stop()

    asyncio.run(run())


def test_a_failed_build_keeps_the_rows_last_built_and_ends_the_wait():
    async def run():
        up = {"on": True}

        async def build():
            if not up["on"]:
                raise ConnectionError("the host agent is down")
            return {"board": ([{"id": "x"}], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)
        assert await keeper.get() is not None
        up["on"] = False
        keeper.pressed()
        got = await asyncio.wait_for(keeper.get(), 1.5)  # not the whole two seconds: the build failed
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


def test_a_write_on_a_press_path_is_a_press_whatever_its_end():
    assert rows.a_press("POST", "/api/person/board_decide")
    assert rows.a_press("POST", "/api/rank/move")
    assert not rows.a_press("GET", "/api/person/inbox")
    assert not rows.a_press("POST", "/api/settings/you")


def test_a_refused_press_never_leaves_its_row_applying():
    """§4.4 *A press is drawn as it lands*: a failure never leaves a row applying. A build during the press keeps
    its `applying` mark; the press is refused, the mark cleared; the re-read that puts the row back waits for a
    build begun after the refusal, never answering the mark kept during it."""

    async def run():
        state = {"mark": None}

        async def build():
            return {"board": ([{"id": "r", "applying": state["mark"]}], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)
        await keeper.get()
        state["mark"] = "deciding"  # the press's mark, set before its write-back
        assert await keeper.build_once()  # a build during the press keeps it
        state["mark"] = None  # refused: the mark cleared
        if rows.a_press("POST", "/api/person/board_decide"):  # as the UI's middleware does, at a 409
            keeper.pressed()
        got = await asyncio.wait_for(keeper.get(), 1.5)
        assert got["board"][0][0]["applying"] is None
        await keeper.stop()

    asyncio.run(run())


def test_a_refused_press_through_the_ui_asks_for_a_build(tmp_path, monkeypatch):
    ui = _app(monkeypatch, tmp_path, [])
    made: list[rows.RowsKeeper] = []

    class Seen(rows.RowsKeeper):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(ui, "RowsKeeper", Seen)
    with TestClient(ui.create_app(), raise_server_exceptions=False) as c:
        c.get("/settings")
        before = made[0]._asked
        r = c.post("/api/person/no-such-action", json={})
        assert r.status_code >= 400
        assert made[0]._asked == before + 1


def test_while_builds_fail_a_read_waits_for_none():
    """A build that failed after what a read waits for was asked answers the read at once, before a first build
    and after a press alike; a press after the failure still waits for its own build's end."""

    async def run():
        up = {"on": False}

        async def build():
            if not up["on"]:
                raise ConnectionError("the host agent is down")
            return {"board": ([{"id": "x"}], ""), "ledger": {"n": 0, "groups": []}}

        keeper = rows.RowsKeeper(build, client=_never)
        assert await asyncio.wait_for(keeper.get(), 1.5) is None  # the first build failed
        t0 = asyncio.get_running_loop().time()
        for _ in range(2):
            assert await keeper.get() is None
        keeper.pressed()
        assert await asyncio.wait_for(keeper.get(), 1.5) is None  # the press's own build failed: no full wait
        assert await keeper.get() is None
        assert asyncio.get_running_loop().time() - t0 < 1.0  # none of the four waited the two seconds
        up["on"] = True
        keeper.pressed()
        got = await asyncio.wait_for(keeper.get(), 1.5)  # the press after the failure waits for its own build
        assert got["board"][0][0]["id"] == "x"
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
