# ruff: noqa: E501 — the fixture rows read as one line each
"""TD-3364, design §4.5 *Responsiveness* rule 4 (*What did not move is not touched*): a word the server writes from its
build's clock sits in an element that names its instant, so the same readings drawn a minute and then an hour later are
the same card. Held by the page's own `AO.compared` in a browser, so no list of clock words is kept here; and a row's
sentence in `parts` is its plain `text`."""

from __future__ import annotations

import importlib
import json
import pkgutil
import subprocess
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
from fastapi.testclient import TestClient
from test_help_tip_browser import _serve
from test_ui_page_bytes import WAITING, _app

import shiftlead.ui as pkg
from shiftlead.ui import common
from shiftlead.ui import inbox as ib
from shiftlead.ui.app import templates
from shiftlead.ui.queue import promote_lines

T0 = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
AHEAD = (timedelta(minutes=1), timedelta(hours=1))  # on one day


def ago(**kw) -> str:
    return (T0 - timedelta(**kw)).isoformat()


def left(**kw) -> str:
    return (T0 + timedelta(**kw)).isoformat()


GREEN = {"sha": "a" * 40, "at": ago(hours=2, minutes=5), "behind": 1, "subject": "a change"}
PROMOTES = {
    "back": {"live": "1" * 40, "main": "2" * 40, "checks": "green", "held": {"from": "3" * 40, "at": ago(hours=3)}},
    "green": {"live": "1" * 40, "main": "2" * 40, "checks": "green", "auto": True, "green": GREEN},
}


def _order(n: int, **kw) -> dict:
    base = {"id": f"pr:{n}", "pr": n, "title": f"PR {n}", "pr_order": True, "work_order": True, "author": "eye"}
    return {**base, "url": f"https://x/{n}", "checks": "red", "failing": ["test"], "red_since": ago(hours=3), **kw}


def _prs() -> dict:
    orders = [
        _order(1),
        _order(2, checks="green", conflicting=True),
        _order(3, lift=True, lift_since=ago(hours=2), entry="TD-9", gate="until 2026-12-20"),
        _order(4, handed=True, handed_since=ago(hours=5), reason="review and merge it"),
        _order(5, sync=True, sync_since=ago(hours=1), reason="conflicts"),
    ]
    other = {"number": 901, "author": "mallory", "outside": "author mallory is not the home's", "fork": False}
    other |= {"branch": "p", "head": "h1", "title": "a fix", "created": ago(days=2), "url": "https://x/901"}
    other |= {"checks": "red", "failing": ["test"], "red_since": ago(hours=3)}
    return {"/r/s": {"name": "s", "root": "/r/s", "prs": {"open": [other]}, "pr_orders": {"orders": orders}}}


def _stuck() -> dict:
    work = {"from": "g2", "from_name": "grinder-2", "to_names": ["techlead-1"], "about": "TD-21", "repo": "s"}
    one = {
        "since": ago(minutes=90),
        "reason": {"state": "limited", "name": "techlead-1", "cap": "resets 08:00"},
        "actor": {"id": "g7", "host": "h", "name": "techlead-1", "more": 0},
        "work": work,
    }
    return {"ask:m-1": one, "ask:m-2": {**one, "waiting": True, "waiting_until": left(hours=3)}}


def said_rows(now: datetime) -> list[dict]:
    """The rows whose one sentence holds an age, as their builders make them at `now`."""
    idle = {"id": "g1", "name": "g1", "state": "idle", "supervised": True, "team": "t", "since": ago(minutes=40)}
    idle["idle_open"] = {"at": ago(minutes=30), "ref": "TD-070"}
    return [
        *ib.stuck_rows(_stuck(), now=now),
        *ib.red_pr_rows(_prs(), [], now),
        *ib.login_pr_rows(_prs(), [], "kmaster", now),
        *ib.promote_rows(PROMOTES, now),
        {"row": "idle_open", **dict(zip(("at", "parts"), ib.idle_open_said(idle, [idle], now), strict=True)),
         "text": ib.idle_open_mark(idle, [idle], now)[1]},
    ]  # fmt: skip


def mail_rows(now: datetime) -> list[dict]:
    """Mail answered, owing, reported, blocked and replied to, its asker or holder saying what it is on; and a held
    entry's row for each shape of its answer."""
    rec = {"id": "g1", "name": "g1", "state": "exited", "doing": {"text": "the tests", "at": ago(minutes=20)}}
    replied = {"at": ago(minutes=50), "text": "try again"}
    blocked = {"state": "blocked", "text": "no key", "at": ago(hours=2), "replied": replied}
    ask = {"id": "m-1", "from": "g1", "from_name": "g1", "to": ["person"], "kind": "ask", "at": ago(hours=6)}
    ask |= {"text": "Should it go?", "subject": "a question", "closed_reason": "answered", "closed_at": ago(hours=4)}
    out = []
    for extra in ({}, {"replied_at": ago(hours=1)}, {"outcome": {"state": "done", "text": "built", "at": ago(hours=1)}},
                  {"outcome": blocked}, {"outcome": {"state": "done", "text": "ok", "at": ago(hours=1), "was": blocked}}):  # fmt: skip
        e = {**ask, **extra}
        ib._owing(e, rec, now)
        out.append(e)
    out += ib.handed_rows([{**ask, "holder": "g1", "holder_name": "g1", "outcome": blocked}], {"g1": rec}, now)
    base = {"mid": "m-1", "asker": "g1", "kind": "ask", "closed_at": ago(hours=4)}
    for got in ({**base, "kind": "handed"}, base, {**base, "outcome": {"state": "done", "text": "built"}}, {**base, "outcome": blocked}):  # fmt: skip
        out.append({"row": "ledger", "id": "TD-5", "name": "s", "kind": "ledger · yours", "subject": "a step",
                    "answered": ib._held_answered(got, [], {"g1": "g1"}, now)})  # fmt: skip
    return out


def drawn(now: datetime) -> list[str]:
    """Each row as a card draws it, and the promote lines. The Inbox page's own rows also carry `data-find`, the
    sentence's plain words, which no card sends (`queue_mail.html`)."""
    card = templates.get_template("queue_mail.html")
    got = []
    for e in [*said_rows(now), *mail_rows(now)]:
        got += [str(card.render(e={**e, "want": w}, section="needs", own="s")) for w in (None, "do")]
    said = templates.get_template("clock_words.html").module.said
    return got + [f"<div>{said(p['parts'])}</div>" for p in promote_lines(PROMOTES, now)]


@pytest.mark.unit
def test_a_sentences_parts_worded_from_one_now_are_its_text():
    for now in (T0, *(T0 + a for a in AHEAD)):
        rows = [*said_rows(now), *promote_lines(PROMOTES, now)]
        assert {r["row"] for r in rows if "row" in r} == {"stuck", "red_pr", "login_pr", "promote", "idle_open"}
        for r in rows:
            again = [
                p if isinstance(p, str)
                else common.ends_in(p["until"], now, p["lead"]) if "until" in p
                else common.aged(p["since"], now)
                for p in r["parts"]
            ]  # fmt: skip
            assert common.said_text(again) == r["text"], r
        assert sum(any(isinstance(p, dict) for p in r["parts"]) for r in rows) >= 9


@pytest.mark.unit
def test_a_held_start_says_its_reset_and_its_last_start_in_its_parts():
    held = {"why": "usage", "profile": "p", "resets": left(hours=2)}
    assert ib.work_held(held, T0) == "p is over its line, resets in 2h 0m"
    assert ib.work_held(held, T0 + timedelta(hours=3)) == "p is over its line"
    assert ib.work_held_said(held, T0)[1]["until"] == held["resets"]
    early = ib.work_held_said({"why": "early", "started": ago(minutes=5)}, T0)
    assert common.said_text(early) == "started 5m ago and wound down again" and early[1]["since"] == ago(minutes=5)
    assert ib.work_held({"why": "early"}, T0) == "started just now and wound down again"


COMPARE = r"""
import json, sys
from playwright.sync_api import sync_playwright
pages = json.load(sys.stdin)
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.add_init_script("window.WebSocket = class { send() {} close() {} };")
    pg.goto(sys.argv[1] + "/card/samscrape%23TD-20000", wait_until="load")
    print(json.dumps(pg.evaluate('''(sets) => {
      const parse = (h) => { const d = document.createElement("div"); d.innerHTML = h; return d; };
      const out = { moved: 0, differ: [], bare: [] };
      for (const [a, b] of sets) {
        const x = parse(a), y = parse(b);
        if (x.innerHTML !== y.innerHTML) out.moved++;
        const one = AO.compared(x), two = AO.compared(y);
        if (one !== two) { let i = 0; while (one[i] === two[i]) i++; out.differ.push([one.slice(i - 160, i + 60), two.slice(i - 20, i + 60)]); }
        x.querySelectorAll(".age, .endsin, .timeleft, .countdown, .localtime").forEach((el) => {
          const at = el.dataset.since || el.dataset.deadline || el.dataset.at;
          if (el.textContent.trim() && !at && !el.matches(".timeleft")) out.bare.push(el.outerHTML);
        });
      }
      return out;
    }''', pages)))
    b.close()
"""  # noqa: E501


@pytest.mark.integration
def test_the_same_readings_a_minute_and_an_hour_later_are_equal_compared_forms(tmp_path, monkeypatch, browser_python):
    app = _app(tmp_path, monkeypatch, waiting=WAITING)
    client, pages = TestClient(app), ["/queue?part=1", *(f"/card/samscrape%23TD-{n}?part=1" for n in (20000, 1010))]
    real, real_left, clock = common._age, common._left, [timedelta()]
    for m in pkgutil.iter_modules(pkg.__path__):
        mod = importlib.import_module(f"shiftlead.ui.{m.name}")
        if getattr(mod, "_age", None) is real:
            monkeypatch.setattr(mod, "_age", lambda iso, at: real(iso, at + clock[0]))
        if getattr(mod, "_left", None) is real_left:
            monkeypatch.setattr(mod, "_left", lambda iso, at: real_left(iso, at + clock[0]))
    sets = []
    first = [client.get(u).text for u in pages]
    for ahead in AHEAD:
        clock[0] = ahead
        sets += [list(pair) for pair in zip(first, [client.get(u).text for u in pages], strict=True)]
    clock[0] = timedelta()
    rows = drawn(T0)
    for ahead in AHEAD:
        sets += [list(pair) for pair in zip(rows, drawn(T0 + ahead), strict=True)]
    assert "its reason ends in 3h 0m" in unescape("".join(rows))
    served = _serve(app)
    p = subprocess.run([browser_python, "-c", COMPARE, next(served)], input=json.dumps(sets), capture_output=True,
                       text=True, timeout=120)  # fmt: skip
    served.close()
    assert p.returncode == 0, p.stderr[-3000:]
    got = json.loads(p.stdout)
    assert got["moved"] > len(sets) // 2  # the clock's words did move in the markup
    assert got["differ"] == [] and got["bare"] == []
