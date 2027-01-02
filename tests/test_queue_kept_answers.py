"""A load of the Queue or a card's page asks the home nothing while the kept pair stands (design §4.5 screen 12 *The
Queue's own time* item 6, TD-4893): `host`, `usage`, `gate`, `whoami` and `intake` are the last build's, and `list` is
the build's with each record pushed since laid over it."""

from __future__ import annotations

import asyncio
import copy
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from test_queue_kept_pair import CARD, PAGES, Home, Ui
from test_ui_queue import done_entry, queue

from sessionorc.client import AgentError
from shiftlead.ui import common, rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

PART = "/queue?part=1"
FOUR = ("usage", "gate", "whoami", "intake")
# what a load of each page asks where the pair does not stand
ASKS = {
    "/queue": {"list", "host", "usage", "gate", "whoami", "intake"},
    PART: {"list", "host", "whoami"},
    CARD: {"list", "host", "usage", "gate", "whoami"},
    CARD + "?part=1": {"list", "host", "whoami"},
}
SHA = "a" * 40


def promoting(pending: list[str], green: bool = False) -> dict:
    reading = {"live": "b" * 40, "main": "c" * 40, "pending": [{"sha": s} for s in pending]}
    if green:
        reading["green"] = {"sha": "d" * 40, "at": queue()["at"], "behind": 0, "subject": "a newer one"}
    return {"s": reading}


class Live(Home):
    """A `Home` that pushes events, and answers the five reads kept beside the rows."""

    def __init__(self) -> None:
        super().__init__()
        self.answers: dict = {
            "list": [],
            "host": {"name": "kmaster", "promotes": promoting([SHA])},
            "usage": {},
            "gate": {},
            "whoami": {"channel": "person", "person": True},
            "intake": {"rev": 0, "repos": [], "places": [], "unreadable": [], "notes": []},
        }
        self.failing: set[str] = set()
        self.events: asyncio.Queue | None = None
        self.heard = 0  # events the keeper has taken and come back for the next
        self.gone = False  # the home is restarting: no subscribe is answered
        self.subscribed = 0  # subscribes answered

    def client(self):
        home, base = self, super().client()

        class Client(base):  # type: ignore[misc, valid-type]
            async def subscribe(self, omit=None, answered=None):
                if home.gone:
                    raise AgentError("the home is restarting")
                home.events = asyncio.Queue()
                if answered:
                    answered()
                home.subscribed += 1
                while (event := await home.events.get()) is not None:  # None: the subscription drops
                    yield event
                    home.heard += 1

            async def call(self, method, **kw):
                got = await super().call(method, **kw)
                if method in home.failing:
                    raise AgentError(f"{method} failed")
                return copy.deepcopy(home.answers[method]) if method in home.answers else got

        return Client


@pytest.fixture
def ui(monkeypatch, tmp_path):
    home = Live()
    now = (datetime.now(UTC) - timedelta(hours=2)).isoformat()  # the completed lines in today's window
    for c in home.queue["completed"]:
        c["at"] = c["closed"] = now
        c["entries"] = [{**done_entry("TD-2", "its build", c["at"], 12), "sha": SHA}]
    next(c for c in home.queue["cards"] if c["id"] == "s#TD-20")["start"] = "s#TD-20"
    u = Ui(monkeypatch, tmp_path, home)
    u.blocking: list[str] = []  # the blocking client's calls (`repos_of`'s)

    def blocking(method, **kw):
        u.blocking.append(method)
        return {}

    monkeypatch.setattr(common, "_call_sync", blocking)
    with u.client:
        u.started()
        u.until(lambda: home.events is not None)
        yield u
        u.gate.set()


def asked(ui, path: str, **kw) -> tuple[set[str], object]:
    """A load, and what it asked the home, a settings read that was due aside."""
    r = ui.get(path, **kw)
    return set(ui.home.calls) - {"settings"}, r


def page(r) -> str:
    """A page's bytes but for the stamp each request has of its own."""
    return re.sub(r'data-asked="[^"]*"', "", r.text)


def push(ui, event: dict) -> None:
    """One event to the keeper, taken before this returns."""
    was = ui.home.heard
    ui.client.portal.call(ui.home.events.put, event)
    ui.until(lambda: ui.home.heard > was)


def settle(ui) -> None:
    ui.until(lambda: not ui.keeper.busy)


SESSIONS = "is running inside the session"
A_SESSION = {"channel": "session", "person": False, "session": "ao-x"}


def drop(ui) -> None:
    """The home goes: the subscription drops, and none is answered until `back`."""
    ui.home.gone = True
    ui.client.portal.call(ui.home.events.put, None)
    ui.until(lambda: ui.keeper._heard_from is None)


def back(ui) -> None:
    """The home answers again: the keeper subscribes, and the build it then asks ends."""
    subscribed, ends = ui.home.subscribed, ui.keeper._ends
    ui.home.gone = False
    ui.until(lambda: ui.home.subscribed > subscribed and ui.keeper._ends > ends and not ui.keeper.busy)


def record(name: str, ref: str) -> dict:
    return {
        "id": f"ao-s-{name}",
        "name": name,
        "dir": "/x/s",
        "repo": "/x/s",
        "state": "working",
        "unattended": False,
        "progress": [{"ref": ref, "status": "claimed"}] if ref else [],
    }


@pytest.mark.parametrize("path", PAGES)
def test_a_load_on_a_standing_pair_calls_the_home_for_nothing_and_draws_the_same(ui, monkeypatch, path):
    calls, r = asked(ui, path)
    assert calls == set() and not ui.blocking
    assert not {s for s in r.headers["server-timing"].split(", ") if s.startswith("rpc_")} - {"rpc_settings"}
    with monkeypatch.context() as every:
        every.setattr(rows.RowsKeeper, "answers", lambda self: {})
        calls, as_asked = asked(ui, path)
    assert calls == ASKS[path]
    assert page(as_asked) == page(r)


def stands_not(ui, monkeypatch, how: str) -> None:
    if how == "a press":
        ui.gate.clear()
        ui.keeper.presses += 1
    elif how == "a failed build":
        ui.keeper._failed = True
    elif how == "the keeper down":
        ui.keeper.down = "2026-10-17T00:00:00+00:00"
    elif how == "no rows":
        monkeypatch.setattr(ui.keeper, "_kept", None)
        monkeypatch.setattr(rows, "WAIT", 0.05)
    else:
        ui.keeper._put_at = time.monotonic() - rows.PAIR_STANDS - 1


@pytest.mark.parametrize("how", ["a press", "a failed build", "the keeper down", "no rows", "two minutes old"])
@pytest.mark.parametrize("path", PAGES)
def test_where_the_pair_does_not_stand_a_load_asks_what_it_asked(ui, monkeypatch, path, how):
    stands_not(ui, monkeypatch, how)
    calls, _ = asked(ui, path)
    assert calls >= ASKS[path] | {"queue"}


def upnext_button(html: str) -> tuple[bool, bool]:
    return ">Start session<" in html, ">Open session<" in html


def test_a_record_pushed_after_the_build_is_drawn_and_one_gone_is_not(ui):
    card = "/card/" + quote("s#TD-20", safe="") + "?part=1"
    ui.home.entries = []  # no item of the card's own, so its header draws the button
    ui.build()
    assert upnext_button(ui.get(card).text) == (True, False)
    builds = ui.keeper.builds
    ui.gate.clear()  # no build comes between
    push(ui, {"event": "session", "session": record("with-td-20", "s#TD-20")})
    calls, r = asked(ui, card)
    assert calls == set() and upnext_button(r.text) == (False, True) and ui.keeper.builds == builds
    push(ui, {"event": "gone", "id": "ao-s-with-td-20"})
    assert upnext_button(ui.get(card).text) == (True, False)


def test_a_record_pushed_while_a_build_is_under_way_is_not_lost(ui):
    ui.gate.clear()
    ends = ui.keeper._ends
    ui.client.portal.call(ui.keeper.stir)
    ui.until(lambda: ui.keeper._building)
    push(ui, {"event": "session", "session": record("with-td-20", "s#TD-20")})
    ui.gate.set()  # its `list` holds no such record
    ui.until(lambda: ui.keeper._ends > ends)
    ui.gate.clear()
    assert [s["id"] for s in ui.keeper.answers()["list"]] == ["ao-s-with-td-20"]


def test_a_push_is_laid_over_the_builds_list():
    a, b = {"id": "a", "n": 1}, {"id": "b", "n": 1}
    over = rows.laid([a, b], {"a": (1, None), "b": (2, {"id": "b", "n": 2}), "c": (3, {"id": "c"}), "d": (4, None)})
    assert over == [{"id": "b", "n": 2}, {"id": "c"}]
    assert rows.laid([a, b], {}) == [a, b] and a == {"id": "a", "n": 1}


def test_an_intake_event_has_the_next_loads_ask_intake_alone(ui):
    ui.gate.clear()
    builds = ui.keeper.builds
    push(ui, {"event": "intake", "rev": 1})
    assert ui.keeper.builds == builds and not ui.keeper.busy, "the event asks no build"
    assert asked(ui, "/queue")[0] == {"intake"}
    assert asked(ui, "/queue")[0] == {"intake"}
    assert asked(ui, CARD)[0] == set()
    ui.gate.set()
    ui.build()
    assert asked(ui, "/queue")[0] == set()


def test_an_intake_event_heard_during_a_build_has_intake_asked(ui):
    ui.gate.clear()
    ends = ui.keeper._ends
    ui.client.portal.call(ui.keeper.stir)
    ui.until(lambda: ui.keeper._building)
    push(ui, {"event": "intake", "rev": 1})
    ui.gate.set()
    ui.until(lambda: ui.keeper._ends > ends)
    assert asked(ui, "/queue")[0] == {"intake"}
    ui.build()
    assert asked(ui, "/queue")[0] == set()


@pytest.mark.parametrize("method", FOUR)
def test_one_that_fails_in_a_build_is_asked_alone(ui, method):
    ui.home.failing = {method}
    was = ui.keeper.builds
    ui.build()
    assert ui.keeper.builds == was + 1 and not ui.keeper.error
    calls, r = asked(ui, "/queue")
    assert calls == {method}
    with ui.monkeypatch.context() as every:  # its failure draws what it drew when every read was asked
        every.setattr(rows.RowsKeeper, "answers", lambda self: {})
        assert page(asked(ui, "/queue")[1]) == page(r)


def test_a_home_that_restarts_in_another_identity_mode_has_the_new_banner(ui, monkeypatch):
    monkeypatch.setattr(rows, "RETRY", 0.05)
    assert SESSIONS not in ui.get("/queue").text
    ui.home.answers["whoami"] = A_SESSION
    drop(ui)
    calls, r = asked(ui, "/queue")
    assert "whoami" in calls and SESSIONS in r.text
    ui.build()  # a build with no subscription: nothing pushed would be heard, so it does not make the pair stand
    calls, r = asked(ui, "/queue")
    assert "whoami" in calls and SESSIONS in r.text
    back(ui)
    calls, r = asked(ui, "/queue")
    assert calls == set() and SESSIONS in r.text


def test_a_build_under_way_when_the_home_goes_does_not_make_the_pair_stand(ui, monkeypatch):
    """The old home had answered the build's reads: what it keeps is the old home's `whoami`."""
    monkeypatch.setattr(rows, "RETRY", 60.0)  # no subscription again while the test looks
    deriving, go_on = threading.Event(), threading.Event()
    real = ui.ui.lists_reading

    def held(*a, **k):
        deriving.set()
        assert go_on.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(ui.ui, "lists_reading", held)
    ends = ui.keeper._ends
    ui.client.portal.call(ui.keeper.stir)
    assert deriving.wait(10)
    ui.home.answers["whoami"] = A_SESSION
    drop(ui)
    monkeypatch.setattr(ui.ui, "lists_reading", real)
    ui.gate.clear()  # no build after this one
    go_on.set()
    ui.until(lambda: ui.keeper._ends > ends)
    assert ui.keeper.answers()["whoami"]["person"], "the build kept the old home's answer"
    calls, r = asked(ui, "/queue")
    assert "whoami" in calls and SESSIONS in r.text


def test_the_promote_reading_moves_the_parts_etag(ui):
    """A completed line turned live is no row's move; a *ready to go live* reading is the Inbox's promote row, which the
    Queue's **Also for you** draws (TD-3902), so it moves both revisions as any row does."""
    first = ui.get(PART)
    tag, revs = first.headers["ETag"], (ui.keeper.rev, ui.keeper.inbox_rev)
    assert "not yet live" in first.text
    for promotes, moved in ((promoting([]), False), (promoting([], green=True), True)):
        ui.home.answers["host"] = {"name": "kmaster", "promotes": promotes}
        ui.build()
        r = ui.get(PART, headers={"If-None-Match": tag})
        assert r.status_code == 200 and "not yet live" not in r.text
        assert ("Promote ddddddd" in r.text) is moved
        tag = r.headers["ETag"]
        assert (ui.keeper.rev != revs[0], ui.keeper.inbox_rev != revs[1]) == (moved, moved)


def test_the_other_four_alone_move_nothing(ui):
    tag = ui.get(PART).headers["ETag"]
    revs = (ui.keeper.rev, ui.keeper.inbox_rev)
    ui.home.answers["usage"] = {"p": {"tool": "t", "account": "a", "windows": [{"label": "5h", "pct": 50}]}}
    ui.home.answers["gate"] = {"accounts": {"a": {"profiles": ["p"], "windows": [{"label": "5h", "line": 60}]}}}
    ui.home.answers["whoami"] = {"channel": "person", "person": True, "session": "x"}
    ui.home.answers["intake"] = {**ui.home.answers["intake"], "rev": 9}
    ui.build()
    assert ui.get(PART, headers={"If-None-Match": tag}).status_code == 304
    assert (ui.keeper.rev, ui.keeper.inbox_rev) == revs


def test_two_loads_and_a_build_share_the_answers_and_no_draw_writes_them(ui):
    ui.home.answers["list"] = [record("grinder-9", "s#TD-20")]
    ui.home.answers["usage"] = {"p": {"tool": "t", "account": "a", "windows": [{"label": "5h", "pct": 50}]}}
    ui.home.answers["gate"] = {"accounts": {"a": {"profiles": ["p"], "windows": [{"label": "5h", "line": 60}]}}}
    ui.build()
    ui.gate.clear()
    shared = ui.keeper.answers()
    was = copy.deepcopy(shared)
    assert set(was) == {"list", "host", *FOUR}
    for _ in range(2):
        for path in PAGES:
            ui.get(path)
    assert shared == was and ui.keeper.answers() == was
    assert all(ui.keeper.answers()[m] is shared[m] for m in ("host", *FOUR))


def test_a_team_placed_on_another_host_adds_host_repos_and_no_more_often_than_its_ttl(ui, monkeypatch):
    teams = ui.ui.org_here

    def placed():
        common.repos_of("laptop")
        return teams()

    monkeypatch.setattr(ui.ui, "org_here", placed)
    monkeypatch.setattr(common, "_place_cache", {})
    monkeypatch.setattr(common.teamrun, "repos_via", lambda call: lambda host: call("host_repos", host=host) and [])
    monkeypatch.setattr(ui.ui, "DEFS_TTL", -1.0)  # the definitions read again on every load
    for _ in range(3):
        calls, _r = asked(ui, "/queue")
        assert calls == set()
    assert ui.blocking == ["host_repos"]


def test_the_build_keeps_no_row_of_them(ui):
    kept = ui.keeper.peek()
    assert not {"answers", "fleet", *FOUR, "host", "list"} & set(kept)
    assert re.fullmatch(r"[a-z_]+", next(iter(kept)))
