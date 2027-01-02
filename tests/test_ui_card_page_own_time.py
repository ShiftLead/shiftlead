"""A card's page and the Queue wait on the home once (design §4.5 *Responsiveness*, *The card page's own time*,
TD-4833): `whoami` is asked beside their other reads, once a load, and a settings read that is only due again is not
waited for."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from test_card_page_one_card import frozen, url
from test_queue_kept_pair import Home, Ui

from shiftlead.ui import timing

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

PAGES = ["/queue", "/queue?part=1", url("s#TD-20", False), url("s#TD-20")]
UNKNOWN = {"channel": "unknown", "session": None, "signal": "cgroup", "person": False, "mode": "enforce"}


class Slow(Home):
    """`Home` whose reads a test answers for: `answers` a read's answer, `fail` what it raises, `before` an awaitable
    run ahead of a page request's read, and `asked` the methods page requests asked."""

    def __init__(self) -> None:
        super().__init__()
        self.answers: dict[str, object] = {}
        self.fail: dict[str, Exception] = {}
        self.before: dict[str, object] = {}
        self.asked: list[str] = []

    def client(self):
        home, base = self, super().client()

        class Client(base):
            async def call(self, method, **kw):
                if timing._STEPS.get() is not None:  # a page request's: the keeper builds in a context of its own
                    home.asked.append(method)
                    if (hook := home.before.get(method)) is not None:
                        await hook()
                if method in home.fail:
                    raise home.fail[method]
                if method in home.answers:
                    return home.answers[method]
                return await super().call(method, **kw)

        return Client


@pytest.fixture
def made(monkeypatch, tmp_path):
    u = frozen(Ui(monkeypatch, tmp_path, Slow()))
    with u.client:
        u.started()
        yield u
        u.gate.set()


@pytest.fixture
def asks_all(monkeypatch):
    """The pages' reads asked, as where the keeper holds no answer for them (`test_queue_kept_answers` has the road
    where it does, TD-4893)."""
    from shiftlead.ui import rows

    monkeypatch.setattr(rows.RowsKeeper, "answers", lambda self: {})


async def _until(pred, bound: float = 5.0) -> bool:
    end = time.monotonic() + bound
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.01)
    return False


@pytest.mark.parametrize("path", PAGES)
def test_whoami_is_asked_once_beside_list_and_host(made, path, asks_all):
    home = made.home
    started = {m: threading.Event() for m in ("whoami", "list", "host")}
    seen: dict[str, bool] = {}

    def hook(name: str, others: tuple[str, ...]):
        async def before() -> None:
            started[name].set()
            seen[name] = await _until(lambda: all(started[o].is_set() for o in others))

        return before

    home.before = {m: hook(m, tuple(o for o in started if o != m)) for m in started}
    home.asked.clear()
    assert made.client.get(path).status_code == 200
    assert seen == {"whoami": True, "list": True, "host": True}
    assert home.asked.count("whoami") == 1, home.asked


@pytest.mark.parametrize("path", PAGES)
def test_the_banner_is_this_loads_whoami_and_a_failed_one_keeps_the_last(made, path, asks_all):
    home, c = made.home, made.client

    async def late() -> None:
        await asyncio.sleep(0.2)  # answered after the other reads

    part = "part=1" in path  # a part draws no top bar, so its banner is the page's
    full = path.replace("?part=1", "").replace("&part=1", "")
    assert "whonote" not in c.get(full).text
    home.answers["whoami"], home.before["whoami"] = UNKNOWN, late
    home.asked.clear()
    r = c.get(path)
    assert r.status_code == 200 and "whoami" in home.asked
    assert part or "whonote" in r.text
    assert "whonote" in c.get(full).text
    home.fail["whoami"] = RuntimeError("no answer")
    r = c.get(full)
    assert r.status_code == 200 and "whonote" in r.text


@pytest.mark.parametrize("path", PAGES)
def test_a_due_settings_read_does_not_hold_the_page_and_a_new_or_stale_one_does(monkeypatch, tmp_path, path):
    from shiftlead.ui import app as ui

    u = frozen(Ui(monkeypatch, tmp_path, Slow()))
    monkeypatch.setattr(ui, "DEFS_TTL", 0.0)  # every read of the settings is due
    release = threading.Event()

    async def held() -> None:
        await _until(release.is_set)

    def waits() -> bool:
        """Whether the load waits on a held settings read, which a timer then releases."""
        release.clear()
        timer = threading.Timer(0.6, release.set)
        timer.start()
        t0 = time.monotonic()
        assert u.client.get(path).status_code == 200
        took = time.monotonic() - t0
        release.set()
        timer.cancel()
        return took >= 0.55

    with u.client:
        u.home.before["settings"] = held
        assert waits(), "never made"
        assert not waits(), "only due again"
        r = u.client.post("/api/settings/person", json={"terminal": {"copy_on_select": True}})
        assert r.status_code == 200, r.text
        assert waits(), "made stale by a write here"
