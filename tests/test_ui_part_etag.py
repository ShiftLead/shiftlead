"""TD-3481, design §4.5 *Responsiveness* rule 4 *A re-read that would bring the same part brings no body*: the Queue's
part and a card's page's part carry a weak `ETag`, the digest of their markup with each clock word emptied, and a
re-read sent it is answered `304`. On the seeded home of `test_ui_page_bytes` at the live counts; the page's side is
`test_ui_part_304_browser`'s."""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta
from html import unescape
from urllib.parse import quote

import pytest
import test_ui_page_bytes as seed
from fastapi.testclient import TestClient

from shiftlead.ui.common import CLOCK_WORDS, part_etag

pytestmark = pytest.mark.unit


def _later(monkeypatch, delta: timedelta) -> None:
    """Every `datetime.now` the UI and the readers it draws from call answers `delta` later."""

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + delta

    for name, mod in list(sys.modules.items()):
        if name.startswith(("shiftlead", "sessionorc")) and getattr(mod, "datetime", None) is datetime:
            monkeypatch.setattr(mod, "datetime", Later)


def _paths(client: TestClient) -> list[str]:
    part = client.get("/queue?part=1&win=day").text
    ids = [unescape(i) for i in re.findall(r'data-card="([^"]+)"', part)]
    with_mail = next(i for i in ids if i.startswith("samscrape#TD-"))
    return ["/queue?part=1&win=day", f"/card/{quote(with_mail, safe='')}?part=1"]


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    # no completed line within an hour of leaving the 4 h window: a line that ages out of a window between two reads
    # is a change to the page, and its count on the group's heading is a new body
    completed = seed._completed

    def clear_of_4h(base, n, hours, entries):
        return completed(base, n, 4.5 if 2.5 < hours < 4 else hours, entries)

    monkeypatch.setattr(seed, "_completed", clear_of_4h)
    return TestClient(seed._app(tmp_path, monkeypatch, waiting=seed.WAITING))


def test_a_reread_over_the_same_readings_a_minute_and_an_hour_later_is_304(client, monkeypatch):
    for path in _paths(client):
        first = client.get(path)
        tag = first.headers["etag"]
        assert tag.startswith('W/"') and "cache-control" not in first.headers
        for delta in (timedelta(minutes=1), timedelta(hours=1)):
            with monkeypatch.context() as m:
                _later(m, delta)
                again = client.get(path, headers={"If-None-Match": tag})
                assert (again.status_code, again.content, again.headers["etag"]) == (304, b"", tag), (path, delta)
                assert "cache-control" not in again.headers
        other = client.get(path, headers={"If-None-Match": 'W/"not-it"'})
        assert other.status_code == 200 and other.headers["etag"] == tag


def test_a_changed_cards_word_is_answered_200_with_another_validator(tmp_path, monkeypatch):
    from sessionorc import queue as queue_mod

    real, built = queue_mod.reading, {}

    def reading(*a, **k):
        built["got"] = real(*a, **k)
        return built["got"]

    monkeypatch.setattr(queue_mod, "reading", reading)
    client = TestClient(seed._app(tmp_path, monkeypatch))
    card = built["got"]["cards"][0]
    for path in ("/queue?part=1&win=day", f"/card/{quote(card['id'], safe='')}?part=1"):
        tag = client.get(path).headers["etag"]
        card["top"]["title"] += " and other words"
        changed = client.get(path, headers={"If-None-Match": tag})
        assert changed.status_code == 200 and changed.headers["etag"] != tag, path


@pytest.mark.parametrize("path", ["/queue", f"/card/{quote('samscrape#TD-1000', safe='')}"])
def test_the_full_page_carries_the_validator_its_first_read_is_answered_with(client, path):
    page = client.get(path)
    (tag,) = re.findall(r'id="(?:queuelists|cardlists)" data-etag="([^"]+)"', page.text)
    query = "part=1&win=day&open=up_next" if path == "/queue" else "part=1"
    if path == "/queue" and "data-past=" in page.text:
        query = "part=1&win=day"  # a stubbed page's re-read asks for no rest
    read = client.get(f"{path}?{query}", headers={"If-None-Match": unescape(tag)})
    assert read.status_code == 304


def test_the_servers_clock_words_are_app_jss(client):
    js = client.get("/static/app.js").text
    listed = re.search(r'const CLOCKED = "([^"]+)";', js)[1]
    # …and `[data-doing-at]` with no `dage` class (TD-4811)
    assert listed == ", ".join([*(f".{c}[{a}]" for c, a in CLOCK_WORDS), "[data-doing-at]"])


def test_the_digest_empties_each_clock_words_text_and_nothing_else():
    at = '<span class="age" data-since="2026-12-01T00:00:00Z">{}</span>'
    assert part_etag(at.format("1m").encode()) == part_etag(at.format("2h").encode())
    for cls, attr in CLOCK_WORDS:
        one = f'<span class="qsub {cls}" {attr}="x">soon</span>'
        assert part_etag(one.encode()) == part_etag(one.replace("soon", "later").encode())
    # no instant to write from, a class that only contains the word, and a plain element are words like any other
    for one in (
        '<span class="age">1m</span>',
        '<span class="pager" data-since="x">1m</span>',
        '<span class="ru-age" data-since="x">1m</span>',
        '<span data-class="age" data-since="x">1m</span>',
        '<span class="qtitle">1m</span>',
    ):
        assert part_etag(one.encode()) != part_etag(one.replace("1m", "2m").encode()), one
    # the instant itself is read
    assert part_etag(at.format("1m").encode()) != part_etag(at.format("1m").replace("12-01", "12-02").encode())
