"""Where the Inbox's own time goes, and every page's loop lag (design §4.5 *Responsiveness*, *The Inbox's own
time* item 1; *Page loads*, *Measured on every load*; TD-3261): the Inbox page, its poll and its counts read name
their own work as `sections` and `cards`, and every page route answers `lag`, how long the UI's loop could run
nothing while it ran, beside its steps and never added to them."""

from __future__ import annotations

import asyncio
import re
import time

import httpx
import pytest
from fastapi.responses import PlainTextResponse

from shiftlead.ui import timing

pytestmark = pytest.mark.unit


def _app(monkeypatch, tmp_path):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            return {"list": [], "inbox": {"entries": []}, "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setattr(ui, "LocalClient", Fake)
    monkeypatch.setattr(timing, "RECENT", {})
    monkeypatch.setattr(timing, "LAG", timing.LoopLag())
    return ui.create_app()


def _steps(header: str) -> dict[str, float]:
    return {name: float(dur) for name, dur in re.findall(r"([\w.]+);dur=([\d.]+)", header)}


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("/inbox", "/inbox"),
        ("/api/person/inbox", "/api/person/inbox"),
        ("/api/person/inbox?counts=1", "/api/person/inbox?counts=1"),
    ],
)
async def test_the_inbox_its_poll_and_its_counts_name_their_sections_and_cards(tmp_path, monkeypatch, url, key):
    app = _app(monkeypatch, tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as c:
        r = await c.get(url)
    assert r.status_code == 200
    steps = _steps(r.headers["server-timing"])
    assert {"sections", "cards", "rpc_queue", "lag"} <= set(steps) and list(steps)[-2:] == ["lag", "total"]
    assert list(timing.RECENT) == [key] and "sections" in timing.RECENT[key][-1]


def _with_pages(monkeypatch, app):
    """Two page routes of the test's own: one that waits half a second without holding the loop, one that holds
    the loop for `ms` milliseconds."""
    monkeypatch.setattr(
        timing,
        "PAGE_ROUTES",
        (*timing.PAGE_ROUTES, (re.compile(r"/t/wait"), "/t/wait"), (re.compile(r"/t/hold"), "/t/hold")),
    )

    async def wait(s: float = 0.5):
        await asyncio.sleep(s)
        return PlainTextResponse("waited")

    async def hold(ms: int = 200):
        time.sleep(ms / 1000)  # the loop held: nothing else runs
        return PlainTextResponse("held")

    app.add_api_route("/t/wait", wait)
    app.add_api_route("/t/hold", hold)


async def test_a_page_whose_loop_is_held_meanwhile_says_so_as_lag_and_an_idle_loop_does_not(tmp_path, monkeypatch):
    app = _app(monkeypatch, tmp_path)
    _with_pages(monkeypatch, app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as c:
        idle = _steps((await c.get("/t/wait?s=0.3")).headers["server-timing"])

        async def held_later():
            await asyncio.sleep(0.1)  # the page's request is under way
            return await c.get("/t/hold?ms=200")

        page, other = await asyncio.gather(c.get("/t/wait"), held_later())
        own = await c.get("/t/hold?ms=200")  # a page that holds the loop itself, ended before the sampler wakes
    assert idle["lag"] < 20 and idle["total"] >= 300
    held = _steps(page.headers["server-timing"])
    assert held["lag"] >= 150 and _steps(other.headers["server-timing"])["lag"] >= 150
    assert _steps(own.headers["server-timing"])["lag"] >= 150
    # beside the steps, never added in: the total is the request's wall time, as before
    assert held["total"] < 500 + held["lag"] and held["total"] >= 500
    assert [list(x)[-2:] for x in timing.RECENT["/t/wait"]] == [["lag", "total"]] * 2  # kept with the steps


def test_lag_counts_only_lateness_past_the_floor_and_only_within_the_span():
    lag = timing.LoopLag()
    lag.wakes.extend([(10.0, 0.004), (10.5, 0.105), (11.0, 0.300)])  # jitter, a late wake, one late from before
    lag.due = None
    assert lag.since(10.8, 11.2) == pytest.approx(200.0)  # the 300 ms wake counted from the span's start alone
    assert lag.since(10.0, 10.6) == pytest.approx(100.0)  # the jitter is nothing, the late wake past its floor
    lag.due = 11.4  # a wake overdue at the end: the loop held when the request finished
    assert lag.since(11.1, 11.5) == pytest.approx(95.0)
    assert lag.since(12.0, 13.0) == pytest.approx(1000.0)  # overdue since before the span: its span's share
