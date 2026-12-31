"""The Inbox reads itself once and sends only what moved (design §4.5 *Responsiveness*, *The Inbox's own time*;
TD-4769): the kept reading is never written by the page, its poll or the message page, and the page is made off the
loop; *Answered for you* and FYI send their newest ten and every promote row; a re-read that names what it holds gets
the boxes that moved, and nothing else."""

from __future__ import annotations

import asyncio
import pickle
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_ui_inbox_kept import NOW, Home, _app, _asking, _iso, _mail, _perm

from shiftlead.ui import inbox_boxes, rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]


def _note(i: int) -> dict:
    return _mail(f"m-note-{i:02}", kind="note", text=f"note {i}", at=_iso(NOW - timedelta(minutes=i)))


def _answer(i: int) -> dict:
    said = {"question": f"which road {i}?", "asker": "grinder-1", "answerer": "techlead-1", "source": "design §1"}
    return {**_mail(f"m-ans-{i:02}", kind="note", at=_iso(NOW - timedelta(minutes=i))), "answered": said}


def _promote(hours: int) -> dict:
    """A promote row as `state_rows` draws one in FYI, `hours` old."""
    at = _iso(NOW - timedelta(hours=hours))
    return {
        "row": "promote", "sid": "promote:samscrape", "id": "promote:samscrape", "name": "samscrape",
        "repo": "samscrape", "subject": "promote", "team": "", "at": at, "age": "1d", "text": "main +3", "parts": [],
        "fyi": True,
    }  # fmt: skip


def _full_home(tmp_path) -> Home:
    home = Home(tmp_path)
    home.entries = [_answer(i) for i in range(30)] + [_note(i) for i in range(30)] + [_mail("m-ask")]
    home.fleet = [_asking("grinder-1", home.root, _perm("t1"), _perm("t2", "Bash: rm"))]
    return home


def _ids(html: str) -> list[str]:
    return re.findall(r'class="[^"]*mailrow[^"]*"[^>]*?data-msg="([^"]+)"', html)


def _box(page: str, key: str) -> str:
    start = page.index(f'id="rows-{key}"')
    end = page.find('class="note empty"', start)
    return page[start:end]


def _served(monkeypatch, tmp_path, home: Home):
    """The app over `home`, and the rows' keeper it makes."""
    keepers: list = []
    made = rows.RowsKeeper.__init__

    def init(self, *a, **k):
        made(self, *a, **k)
        keepers.append(self)

    monkeypatch.setattr(rows.RowsKeeper, "__init__", init)
    return _app(monkeypatch, tmp_path, home).create_app(), keepers


@pytest.mark.parametrize("held", [False, True])
def test_the_page_its_poll_and_the_message_page_leave_the_kept_reading_alone(tmp_path, monkeypatch, held):
    home = _full_home(tmp_path)
    app, keepers = _served(monkeypatch, tmp_path, home)
    with TestClient(app) as c:
        c.get("/inbox")
        if held:  # a press holds its row out while the build after it waits
            home.gate = __import__("threading").Event()
            r = c.post("/api/sessions/grinder-1/allow", json={"call": "t2"})
            assert r.status_code == 200
        before = pickle.dumps(keepers[-1]._kept)
        for url in ("/inbox", "/api/person/inbox", "/api/person/inbox?have=", "/inbox/m-ask", "/inbox/m-note-03"):
            assert c.get(url).status_code == 200, url
        assert pickle.dumps(keepers[-1]._kept) == before
        assert bool(keepers[-1].held()) is held
        if held:
            home.gate.set()


def test_the_loop_runs_while_the_page_is_made(tmp_path, monkeypatch):
    """The rail and the template run on a worker thread: a task on the UI's loop goes on while they do."""
    home = _full_home(tmp_path)
    app, keepers = _served(monkeypatch, tmp_path, home)
    ran: list[str] = []
    drawing = inbox_boxes.draw

    def slow(*a, **k):
        loop = holder["loop"]
        done = asyncio.run_coroutine_threadsafe(asyncio.sleep(0, "ran"), loop)
        ran.append(done.result(timeout=5))  # times out where this call holds the loop
        return drawing(*a, **k)

    holder: dict = {}

    @app.get("/loop-probe")
    async def probe():
        holder["loop"] = asyncio.get_running_loop()

    with TestClient(app) as c:
        c.get("/loop-probe")
        monkeypatch.setattr(inbox_boxes, "draw", slow)
        assert c.get("/inbox").status_code == 200
    assert ran == ["ran"]


def test_a_long_list_sends_its_newest_ten_and_the_numbers_of_every_row(tmp_path, monkeypatch):
    home = _full_home(tmp_path)
    app, keepers = _served(monkeypatch, tmp_path, home)
    with TestClient(app) as c:
        whole = c.get("/inbox?all=answered,fyi").text
        cut = c.get("/inbox").text
        picked = c.get("/inbox?team=grind").text
    assert len(_ids(_box(whole, "answered"))) == 30 and len(_ids(_box(whole, "fyi"))) == 30
    assert _ids(_box(cut, "answered")) == [f"m-ans-{i:02}" for i in range(10)]
    assert _ids(_box(cut, "fyi")) == [f"m-note-{i:02}" for i in range(10)]
    assert cut.count("+20 more") == 2
    assert len(_ids(_box(picked, "fyi"))) == 30  # a load with a pick is sent whole
    # every rail line and heading reads as the page sent whole, and the other sections are whole
    for pattern in (r'class="railn">([^<]*)<', r'class="meta" id="n-\w+">([^<]*)<'):
        assert re.findall(pattern, cut) == re.findall(pattern, whole)
    for key in ("needs", "steering", "waiting", "later", "snoozed"):
        assert _ids(_box(cut, key)) == _ids(_box(whole, key)), key


def test_a_promote_row_older_than_ten_is_sent_in_its_place_and_not_counted_in_n():
    listed = [{"id": f"n{i}", "at": str(30 - i)} for i in range(15)]
    listed.insert(12, {"id": "promote:samscrape", "row": "promote"})
    listed.append({"id": "queued", "home": "queue"})  # drawn on its card, never here
    sent, more = inbox_boxes.newest(listed)
    assert [e["id"] for e in sent] == [*(f"n{i}" for i in range(10)), "promote:samscrape"]
    assert more == 5


def test_the_page_and_its_poll_send_a_promote_row_beside_the_ten(tmp_path, monkeypatch):
    home = _full_home(tmp_path)
    from shiftlead.ui import app as ui

    states = ui.Readings.person_states

    async def with_promote(self, *a, **k):
        return [*await states(self, *a, **k), _promote(48)]

    monkeypatch.setattr(ui.Readings, "person_states", with_promote)
    app, keepers = _served(monkeypatch, tmp_path, home)
    with TestClient(app) as c:
        page = c.get("/inbox").text
        poll = c.get("/api/person/inbox?have=").json()
    for html in (_box(page, "fyi"), poll["html"]["fyi"]):
        assert _ids(html) == [*(f"m-note-{i:02}" for i in range(10)), "promote:samscrape"]
        assert 'id="promote-samscrape"' in html
    assert poll["more"] == {"answered": 20, "fyi": 20}


def _have(got: dict) -> str:
    return ",".join(f"{k}:{v}" for k, v in got["have"].items())


def test_a_re_read_carries_only_the_boxes_that_moved(tmp_path, monkeypatch):
    home = _full_home(tmp_path)
    app, keepers = _served(monkeypatch, tmp_path, home)
    with TestClient(app) as c:
        page = c.get("/inbox").text
        first = c.get("/api/person/inbox?have=").json()
        assert "entries" not in first and first["html"]["fyi"] and first["rail"]["heads"]["fyi"]["all"] == 30
        # the page's own digests are the poll's: nothing it drew is sent again
        drawn = dict(re.findall(r'id="(?:rows-)?(\w+)" data-have="(\w+)"', page))
        renamed = {"boardhorizon": "horizon", "ledgerforyou": "ledger"}
        drawn = {renamed.get(k, k): v for k, v in drawn.items() if k not in ("railteams", "railrepos")}
        assert drawn and drawn.items() <= first["have"].items()
        again = c.get(f"/api/person/inbox?have={_have(first)}").json()
        assert again["html"] == {} and "entries" not in again and again["have"] == first["have"]
        home.entries = [e for e in home.entries if e["id"] != "m-note-03"]
        home.rev += 1
        _build(c, keepers[-1])
        moved = c.get(f"/api/person/inbox?have={_have(first)}").json()
        assert list(moved["html"]) == ["fyi"]
        # whole where `all=` names the list, and a reader that sends no `have` is answered as before
        whole = c.get("/api/person/inbox?have=&all=fyi").json()
        assert len(_ids(whole["html"]["fyi"])) == 29 and len(_ids(whole["html"]["answered"])) == 10
        old = c.get("/api/person/inbox").json()
        assert old["entries"] and len(_ids(old["html"]["answered"])) == 30 and "have" not in old and "rail" not in old


def _build(c: TestClient, keeper) -> None:
    async def build():
        assert await keeper.build_once()

    c.portal.call(build)


def test_the_same_rows_a_minute_and_an_hour_apart_give_the_same_digests(tmp_path, monkeypatch):
    home = _full_home(tmp_path)
    home.fleet = [_asking("grinder-1", home.root, _perm("t1", mins=600))]
    from shiftlead.ui import app as ui
    from shiftlead.ui import inbox as inbox_mod

    clock = {"at": datetime.now(UTC)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["at"].astimezone(tz) if tz else clock["at"].replace(tzinfo=None)

    monkeypatch.setattr(ui, "datetime", Clock)
    monkeypatch.setattr(inbox_mod, "datetime", Clock)
    app, keepers = _served(monkeypatch, tmp_path, home)
    seen = []
    with TestClient(app) as c:
        c.get("/inbox")
        for step in (timedelta(0), timedelta(minutes=1), timedelta(hours=1)):
            clock["at"] += step
            _build(c, keepers[-1])
            seen.append(c.get("/api/person/inbox?have=").json()["have"])
    assert seen[0] == seen[1] == seen[2]
