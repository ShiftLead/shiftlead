# ruff: noqa: E501 — the driver's statements read as one line each
"""TD-3902, design §4.5d *The page holds still*, in a browser: a row of *Alerts* or *Also for you* that the person's own
press ended is never *gone*, one that ended elsewhere is, and brings **Refresh** up, and a new row the find hides is in
no count of the bar."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_queue_alerts import mail, state
from test_ui_queue import client, fake, queue

from sessionorc.client import AgentError

pytestmark = [pytest.mark.integration, pytest.mark.keeps_rows]

QUESTION = mail("m-ask", text="which database?", answers=["Postgres", "SQLite"])
OTHER = mail("m-other", text="which cache?")
ALLOW = state("p", "permission", call="c1", state="needs-you")
REFUSED = state("q", "permission", call="c2", state="needs-you")


def _snooze(entries: list, mid: str, until: str | None) -> None:
    entries[:] = [{**e, "snoozed_until": until} if e["id"] == mid else e for e in entries]


def _home(fake_home, entries: list, build):
    """The fake home, storing a snooze, and refusing `q`'s decide."""

    class Home(fake_home):
        async def call(self, method, **kw):
            if method == "inbox_snooze":
                _snooze(entries, kw["msg"], kw.get("until"))
                return await build()
            if method == "decide" and kw.get("id") == "q":
                raise AgentError("the tool had already moved on")
            return await super().call(method, **kw)

    return Home


@pytest.fixture
def served(tmp_path, monkeypatch):
    from shiftlead.ui import app as ui
    from shiftlead.ui import rows

    entries, states = [QUESTION, OTHER], [dict(ALLOW), dict(REFUSED)]
    real = ui.Readings.person_states

    async def with_states(self, *a, **k):
        return [*await real(self, *a, **k), *(dict(s) for s in states)]

    monkeypatch.setattr(ui.Readings, "person_states", with_states)
    keepers: list = []
    made = rows.RowsKeeper.__init__

    def init(self, *a, **k):
        made(self, *a, **k)
        keepers.append(self)

    monkeypatch.setattr(rows.RowsKeeper, "__init__", init)
    Fake = fake(queue(), entries)

    # the fake home holds no record: each permission is pending as its row says
    monkeypatch.setattr(ui, "permission_entry", lambda s, call: {"tool_use_id": call})
    app = client(monkeypatch, tmp_path, _home(Fake, entries, lambda: build())).app

    async def build():
        if keepers:
            await keepers[-1].build_once()

    @app.get("/_test/drop/{key}")
    async def drop(key: str):
        entries[:] = [e for e in entries if e["id"] != key]
        states[:] = [s for s in states if s["sid"] != key]
        await build()

    @app.get("/_test/snooze/{mid}")
    async def snooze(mid: str):
        _snooze(entries, mid, "2099-01-03T09:00:00+00:00")
        await build()

    @app.get("/_test/add/{mid}")
    async def add(mid: str):
        entries.append(mail(mid, "steer", text="the new one", bound=864000))
        await build()

    yield from _serve(app)


RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
base, name = sys.argv[1], sys.argv[2]
out, errs = {}, []
CARD = "k => { const c = document.querySelector(`.qneed[data-need=\"${k}\"]`); return !c ? 'none' : c.offsetParent === null ? 'hidden' : c.querySelector('.mailrow.qgone') ? 'gone' : 'drawn'; }"
with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 1400, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    pg.route_web_socket("**/events*", lambda ws: None)  # the fake home has no stream: a dropped one reloads
    pg.goto(base + "/queue")
    pg.wait_for_function("() => window.AO && document.querySelector('#qneeds .qneed')")
    pg.wait_for_timeout(800)
    def card(k): return pg.evaluate(CARD, k)
    def reread():
        pg.evaluate("() => AO.refreshInboxPage()")
        pg.wait_for_timeout(1500)
    def drop(k):
        pg.request.get(base + "/_test/drop/" + k)
        reread()
    def bar():
        return [" ".join(pg.locator("#qbar").inner_text().split()), pg.locator("#qbar button:has-text('Refresh')").is_visible()]
    def heading(): return pg.locator("#qalerts .qneedn").inner_text()
    if name == "answer":
        row = pg.locator('.mailrow[data-msg="m-ask"]')
        row.locator("button.answer", has_text="Postgres").click()
        pg.wait_for_selector('.mailrow[data-msg="m-ask"] [data-answer-undo]')
        out["held"] = card("m-ask")
        row.locator("[data-answer-undo]").click()
        out["undone"] = row.locator("button.answer", has_text="Postgres").is_visible()
        row.locator("button.answer", has_text="Postgres").click()
        pg.wait_for_selector('.mailrow[data-msg="m-ask"].qsent, .qsent .mailrow[data-msg="m-ask"]', timeout=30000)
        pg.wait_for_timeout(500)
        drop("m-ask")
        out["after"] = card("m-ask")
        out["words"] = "Postgres" in pg.locator('.qneed[data-need="m-ask"] .qhold').inner_text()
        out["bar"] = bar()[1]
    elif name == "elsewhere":
        drop("m-other")
        out["card"] = card("m-other")
        out["title"] = pg.locator('.qneed[data-need="m-other"] .qgonew').get_attribute("title")
        words, refresh = bar()
        out["bar"] = ["1 done" in words, refresh]
        pg.locator("#qbar button:has-text('Refresh')").click()
        pg.wait_for_timeout(500)
        out["refreshed"] = card("m-other")
    elif name == "allow":
        out["before"] = heading()
        pg.locator('.qneed[data-need="p:permission"] [data-act="allow"]').click()
        pg.wait_for_timeout(800)
        out["pressed"] = [card("p:permission"), heading()]
        reread()  # a re-read that still holds the row draws nothing back over the press
        drop("p")
        out["after"] = [card("p:permission"), heading(), bar()[1]]
    elif name == "refused":
        pg.locator('.qneed[data-need="q:permission"] [data-act="allow"]').click()
        pg.wait_for_selector('.qneed[data-need="q:permission"] [data-act="allow"]', timeout=10000)
        pg.mouse.move(0, 0)
        pg.wait_for_timeout(800)
        out["card"] = card("q:permission")
        drop("q")
        out["later"] = card("q:permission")
    elif name in ("snooze", "only-snoozed"):
        def line():
            got = pg.locator("#qalerts .qsnoozed")
            return " ".join(got.inner_text().split()) if got.count() else ""
        def head(): return heading() if pg.locator("#qalerts .rsh").is_visible() else ""
        def press(k, when):
            c = pg.locator(f'.qneed[data-need="{k}"]')
            c.locator("summary", has_text="Snooze").click()
            c.locator(f'[data-act="snooze"][data-when="{when}"]').click()
            pg.wait_for_timeout(2000)
            reread()
        if name == "snooze":
            press("m-other", "1h")
            out["snoozed"] = [card("m-other"), head(), line()[:10]]
            reread()
            out["later"] = [card("m-other"), head()]
            pg.locator("#qalerts .qsnoozeshow").click()
            out["shown"] = card("m-other")
            press("m-other", "now")
            out["woken"] = [card("m-other"), head(), line()]
        else:
            for k in ("p", "q"):
                drop(k)
            pg.locator("#qbar button:has-text('Refresh')").click()
            pg.wait_for_timeout(800)
            press("m-ask", "1h")
            press("m-other", "1h")
            out["all"] = [head(), line()[:10]]
            pg.reload()
            pg.wait_for_function("() => window.AO && document.querySelector('#qalerts .qsnoozeshow')")
            pg.wait_for_timeout(800)
            pg.locator("#qalerts .qsnoozeshow").click()
            press("m-ask", "now")
            out["woken"] = [card("m-ask"), head(), line()[:10]]
    elif name == "hidden":
        pg.fill("#qfindbox", "database")
        pg.wait_for_timeout(500)
        pg.request.get(base + "/_test/add/m-new")
        reread()
        out["found"] = "new ask" in bar()[0]
        pg.fill("#qfindbox", "")
        pg.wait_for_timeout(800)
        out["all"] = "1 new ask" in bar()[0]
    br.close()
out["errors"] = errs
print(json.dumps(out))
"""


def _run(py: str, base: str, name: str) -> dict:
    run = subprocess.run([py, "-c", RUN, base, name], capture_output=True, text=True, timeout=200)
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got.pop("errors") == []
    return got


def test_the_persons_own_answer_is_undone_and_once_sent_is_never_gone(browser_python, served):
    got = _run(browser_python, served, "answer")
    assert got == {"held": "drawn", "undone": True, "after": "drawn", "words": True, "bar": False}


def test_a_row_that_ended_elsewhere_is_gone_and_brings_refresh_up(browser_python, served):
    got = _run(browser_python, served, "elsewhere")
    assert got == {
        "card": "gone",
        "title": "This item was answered or closed elsewhere; Refresh takes it away.",
        "bar": [True, True],
        "refreshed": "none",
    }


def test_an_allow_takes_its_card_with_it_and_is_never_gone(browser_python, served):
    got = _run(browser_python, served, "allow")
    assert got == {"before": "(4)", "pressed": ["hidden", "(3)"], "after": ["none", "(3)", False]}


def test_a_refused_allow_draws_its_row_again(browser_python, served):
    got = _run(browser_python, served, "refused")
    assert got == {"card": "drawn", "later": "gone"}


def test_a_snooze_takes_its_card_to_the_sections_line_and_now_brings_it_back(browser_python, served):
    got = _run(browser_python, served, "snooze")
    assert got == {
        "snoozed": ["hidden", "(3)", "1 snoozed,"],
        "later": ["hidden", "(3)"],
        "shown": "drawn",
        "woken": ["drawn", "(4)", ""],
    }


def test_a_section_whose_rows_are_all_snoozed_is_the_line_alone_without_a_reload(browser_python, served):
    got = _run(browser_python, served, "only-snoozed")
    assert got == {"all": ["", "2 snoozed,"], "woken": ["drawn", "(1)", "1 snoozed,"]}


def test_a_new_row_the_find_hides_is_in_no_count(browser_python, served):
    assert _run(browser_python, served, "hidden") == {"found": False, "all": True}
