"""The **Add entry** form and what **+ Session ▾** starts, in a browser (design §4.9f *The form*, TD-3637): a real host
agent, the UI served from it, and the page driven by the entry's *Done when*."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import threading
from pathlib import Path

import pytest
import uvicorn
from conftest import park_ticks
from test_intake import _asks, _registry, _techlead
from test_seat_policy import seats_run

from sessionorc import intake
from sessionorc.client import LocalClient
from shiftlead.ui.app import create_app

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, stage, out = sys.argv[1], sys.argv[2], {}

def settle(pg):
    pg.wait_for_function("document.querySelectorAll('#entryto option').length > 1", timeout=15000)

def form(pg):
    pg.click("#entrybtn")
    pg.wait_for_selector("#entrydlg[open]")
    settle(pg)

def is_open(pg):
    return pg.evaluate("document.querySelector('#entryfold').open")

def drawn(pg):
    return {k: pg.locator(s).is_visible() for k, s in (("priority", "#entryprirow"), ("team", "#entryteamrow"),
                                                       ("fold", "#entryfold"))}

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 400, "height": 800} if stage == "narrow" else {"width": 1200, "height": 800})
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(url + "/queue", wait_until="load")

    def shell():
        got = ctx.request.post(url + "/shell", form={"dir": sys.argv[3]}, headers={"Accept": "application/json"})
        return got.json()["id"]

    def landed(route):  # the page's own wait is 0.15s, which a busy machine outruns: ask until the home has finished
        body = {**route.request.post_data_json, "wait": 5}
        while route.fetch(post_data=body).json().get("state") == "running":
            pass

    def lose(route):  # the home takes the press and answers it; the page never hears the answer
        landed(route)
        route.abort()

    if stage == "lost":
        form(pg)
        pg.set_input_files("#entryattachfile", sys.argv[3])
        pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        pg.route("**/api/entry/add", lose)
        pg.click("#entryadd")
        pg.wait_for_selector("#entryerr:not([hidden])")
        out["kept"] = pg.input_value("#entrywhat") != ""
        pg.unroute("**/api/entry/add")
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
        out["after"] = pg.input_value("#entrywhat")
        out["toast"] = pg.inner_text("#toasts")
    elif stage in ("reopen", "edited"):
        # the answer is lost, the page reloaded: the picks are back at their defaults
        form(pg)
        pg.select_option("#entryto", "alpha")
        pg.fill("#entrywhat", "a slow query")
        if sys.argv[3]:
            pg.set_input_files("#entryattachfile", sys.argv[3])
            pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        sent = []
        pg.on("request", lambda r: sent.append(r.url) if r.url.endswith("/api/entry/add") else None)
        held = []
        if stage == "edited":  # the answer is lost after the person typed more
            pg.route("**/api/entry/add", lambda r: held.append(r))
            pg.click("#entryadd")
            pg.wait_for_timeout(300)
            pg.fill("#entrywhat", pg.input_value("#entrywhat") + " and a second")
            lose(held[0])
        else:
            pg.route("**/api/entry/add", lose)
            pg.click("#entryadd")
        pg.wait_for_selector("#entryerr:not([hidden])")
        pg.unroute("**/api/entry/add")
        pg.reload(wait_until="load")
        form(pg)
        pg.wait_for_selector("#entrygone:not([hidden])")
        out["said"] = pg.inner_text("#entrygone")
        out["box"] = pg.input_value("#entrywhat")
        out["sent"] = len(sent)
        pg.fill("#entrywhat", "another thing")
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
    elif stage == "unsent":  # the home never had it: the next press sends it, under the same id
        form(pg)
        pg.fill("#entrywhat", "a slow query")
        ids = []
        pg.on("request", lambda r: ids.append(r.post_data_json["op"]) if r.url.endswith("/api/entry/add") else None)
        pg.route("**/api/entry/add", lambda r: r.abort())
        pg.click("#entryadd")
        pg.wait_for_selector("#entryerr:not([hidden])")
        pg.unroute("**/api/entry/add")
        pg.reload(wait_until="load")
        form(pg)
        pg.select_option("#entryto", "alpha")
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
        out["ids"] = [len(ids), len(set(ids))]
    elif stage == "claimed":  # a draft something else claimed: the form lets it go and takes the words
        form(pg)
        pg.fill("#entrywhat", "see this:")
        pg.set_input_files("#entryattachfile", sys.argv[3])
        pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        pg.keyboard.press("Escape")
        folder = __import__("pathlib").Path(pg.input_value("#entrywhat").split()[-1]).parent
        (folder / "claimed.json").write_text('{"by": "someone", "at": "2026-12-26T00:00:00+00:00"}')
        form(pg)
        pg.wait_for_selector("#entrygone:not([hidden])")
        out["said"] = [pg.inner_text("#entrygone"), pg.input_value("#entrywhat").strip()]
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
    elif stage == "teams":  # the picture's line follows the Team pick
        pg.route("**/api/entry/form*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"places": [{"repo": "alpha", "techlead": True, "no_techlead": "", "away": "",
                         "team_away": {"near": "", "far": "node1"}}], "personal": False})))
        pg.route("**/api/entry/plan*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"teams": [{"team": "near"}, {"team": "far"}], "default": "entry-1", "line": "", "name_why": ""})))
        form(pg)
        pg.set_input_files("#entryattachfile", sys.argv[3])
        pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        pg.select_option("#entryto", "alpha")
        pg.wait_for_selector("#entryteamrow:not([hidden])")
        seen = [pg.locator("#entryaway").is_visible()]
        for t in ("far", "near"):
            pg.select_option("#entryteam", t)
            seen.append(pg.locator("#entryaway").is_visible())
        out["away"] = seen
    elif stage == "again":  # closed and opened while Open a session is out: no second press
        form(pg)
        pg.select_option("#entryto", "alpha")
        pg.wait_for_function("document.querySelector('#entryname').value !== ''")
        pg.evaluate("document.querySelector('#entryfold').open = true")
        held = []
        pg.route("**/api/entry/session", lambda r: held.append(r))
        pg.click("#entrygo")
        pg.wait_for_timeout(300)
        pg.keyboard.press("Escape")
        form(pg)
        pg.select_option("#entryto", "alpha")
        pg.wait_for_function("document.querySelector('#entryname').value !== ''")
        out["again"] = [pg.is_disabled("#entrygo"), len(held)]
        held[0].abort()
    elif stage == "gone":
        form(pg)
        pg.fill("#entrywhat", "see this:")
        pg.set_input_files("#entryattachfile", sys.argv[3])
        pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        pg.keyboard.press("Escape")
        folder = __import__("pathlib").Path(pg.input_value("#entrywhat").split()[-1]).parent
        __import__("shutil").rmtree(folder)  # the sweep's removal of a draft nothing claimed
        form(pg)
        pg.wait_for_selector("#entrygone:not([hidden])")
        out["gone"] = [pg.inner_text("#entrygone"), pg.input_value("#entrywhat").strip()]
        pg.set_input_files("#entryattachfile", sys.argv[3])  # a new file starts a new draft
        pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
    elif stage == "typed":
        form(pg)
        pg.fill("#entrywhat", "the first thing")
        held = []
        pg.route("**/api/entry/add", lambda r: held.append(r))
        pg.click("#entryadd")
        pg.wait_for_timeout(300)
        pg.fill("#entrywhat", "the second thing")
        held[0].continue_()
        pg.wait_for_function("document.querySelector('#toasts').textContent.includes('Added')")
        out["box"] = [pg.input_value("#entrywhat"), pg.locator("#entrydlg[open]").count()]
        pg.reload(wait_until="load")
        form(pg)
        out["reloaded"] = pg.input_value("#entrywhat")
    elif stage == "double":
        pg.click("#newmenu > summary")
        pg.click("#shellbtn")
        pg.fill("#shelldir", sys.argv[3])
        sent = []
        ctx.on("request", lambda r: sent.append(r.url) if r.method == "POST" and r.url.endswith("/shell") else None)
        with ctx.expect_page() as made:
            pg.evaluate("() => { const b = document.querySelector('#shellstart'); b.click(); b.click(); }")
        made.value.wait_for_url("**/focus/**", timeout=15000)
        out["sent"] = [len(sent), len(ctx.pages)]
    elif stage == "focus":
        pg.goto(url + "/focus/" + shell(), wait_until="load")
        pg.wait_for_selector("#term .xterm-screen")
        pg.click("#cbtext")
        pg.fill("#compose", "half a prompt")
        pg.evaluate("() => { window.wasTerm = document.querySelector('#term .xterm'); window.wasPage = 1; }")
        form(pg)
        pg.keyboard.press("Escape")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
        out["left"] = [pg.is_visible("#compose"), pg.input_value("#compose"), pg.evaluate(
            "() => window.wasPage === 1 && window.wasTerm === document.querySelector('#term .xterm')")]
    elif stage == "resume":
        sid = shell()
        got = ctx.request.post(url + f"/api/sessions/{sid}/kill", data={})
        assert got.ok, got.text()
        got = ctx.request.post(url + f"/api/sessions/{sid}/resume", data={"form": True})
        pg.goto(url + got.json()["form"], wait_until="load")
        out["pop"] = pg.locator("[name=pop]").count()
        pg.wait_for_selector("form[action='/new'] button[type=submit]:not([disabled])")
        pg.click("form[action='/new'] button[type=submit]")
        pg.wait_for_url("**/focus/**", timeout=15000)
        out["landed"] = [len(ctx.pages), "window=1" in pg.url]
    elif stage == "words":
        pg.evaluate("document.body.style.minHeight = '3000px'; scrollTo(0, 500)")
        at = pg.evaluate("scrollY")
        pg.keyboard.press("e")
        pg.wait_for_selector("#entrydlg[open]")
        settle(pg)
        pg.fill("#entrywhat", "the export button is gone")
        pg.keyboard.press("Escape")
        out["scroll"] = [at, pg.evaluate("scrollY")]
        pg.reload(wait_until="load")
        form(pg)
        out["reloaded"] = pg.input_value("#entrywhat")
        pg.route("**/api/entry/add", lambda r: r.fulfill(
            status=400, body=json.dumps({"detail": "not in this test"}), content_type="application/json"))
        pg.click("#entryadd")
        pg.wait_for_selector("#entryerr:not([hidden])")
        out["refused"] = [pg.inner_text("#entryerr"), pg.input_value("#entrywhat")]
        pg.fill("#entrywhat", "x" * (24 * 1024 + 1))
        out["long"] = [pg.inner_text("#entrylong"), pg.is_disabled("#entryadd"), len(pg.input_value("#entrywhat"))]
        pg.unroute("**/api/entry/add")
        pg.fill("#entrywhat", "the export button is gone")
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
        out["toast"] = pg.inner_text("#toasts")
        form(pg)
        out["after"] = pg.input_value("#entrywhat")
    elif stage == "places":
        form(pg)
        out["options"] = pg.eval_on_selector_all("#entryto option", "o => o.map(x => x.textContent)")
        out["sort"] = [drawn(pg), pg.inner_text("#entrysays")]
        pg.select_option("#entryto", "alpha")
        pg.wait_for_function("document.querySelector('#entryname').value !== ''")
        out["alpha"] = [drawn(pg), pg.inner_text("#entrysays"), is_open(pg)]
        pg.select_option("#entryto", "beta")
        pg.wait_for_function("document.querySelector('#entryname').value !== ''")
        out["beta"] = [drawn(pg), pg.inner_text("#entrysays"), is_open(pg)]
        pg.select_option("#entryto", "alpha")
        pg.fill("#entrywhat", "a slow query")
        pg.click("#entryadd")
        pg.wait_for_selector("#entrydlg:not([open])", state="attached")
        out["toast"] = pg.inner_text("#toasts")
    elif stage == "away":
        # a team on another machine takes the picture, with the line that says so
        pg.route("**/api/entry/form", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"places": [{"repo": "alpha", "techlead": True, "no_techlead": "", "away": "node1"}], "personal": False})))
        form(pg)
        pg.set_input_files("#entryattachfile", sys.argv[3])
        pg.wait_for_function("document.querySelector('#entrywhat').value.includes('/draft-')")
        out["sorting"] = pg.locator("#entryaway").is_visible()
        pg.select_option("#entryto", "alpha")
        out["named"] = [pg.inner_text("#entryaway"), pg.is_enabled("#entryadd")]
    elif stage == "narrow":
        form(pg)
        pg.select_option("#entryto", "alpha")
        pg.wait_for_function("document.querySelector('#entryname').value !== ''")
        d = "document.querySelector('#entrydlg')"
        out["over"] = [pg.evaluate(f"{d}.scrollWidth - {d}.clientWidth"),
                       pg.evaluate("document.documentElement.scrollWidth - innerWidth")]
    elif stage == "shell":
        pg.click("#newmenu > summary")
        pg.click("#shellbtn")
        pg.fill("#shelldir", str(__import__("pathlib").Path.home()))
        with ctx.expect_page() as made:
            pg.click("#shellstart")
        w = made.value
        w.wait_for_url("**/focus/**", timeout=15000)
        out["window"] = w.url.split("/focus/")[1].endswith("window=1")
        out["page"] = pg.url.rsplit("/", 1)[1]
    elif stage == "agent":
        pg.click("#newmenu > summary")
        pg.click("#newsession")
        pg.wait_for_url("**/new?pop=1")
        pg.fill("input[name=name]", "winsess")
        pick = pg.locator("select#profile, select#login").first
        pick.select_option(pick.locator("option[data-adapter=shell]").get_attribute("value"))
        pg.select_option("#repo", value="")
        pg.fill("form[action='/new'] input[name=dir]", sys.argv[3])
        pg.check("input[name=where][value=here]")
        # a refused create says so in the window and leaves the form as typed
        pg.route("**/new", lambda r: r.fulfill(status=409, body=json.dumps({"detail": "not in this test"}),
                                               content_type="application/json") if r.request.method == "POST"
                 else r.continue_())
        with ctx.expect_page() as made:
            pg.click("form[action='/new'] button[type=submit]")
        w = made.value
        pg.wait_for_selector("#starterr:not([hidden])")
        out["refused"] = [w.inner_text("body"), pg.input_value("input[name=name]"), pg.url.rsplit("/", 1)[1]]
        w.close()
        pg.unroute("**/new")
        # a blocked window creates nothing
        sent = []
        pg.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
        pg.evaluate("() => { window.realOpen = window.open; window.open = () => null; }")
        pg.click("form[action='/new'] button[type=submit]")
        pg.wait_for_function("document.querySelector('#toasts').textContent.includes('blocked')")
        pg.wait_for_timeout(500)
        out["blocked"] = [list(sent), pg.url.rsplit("/", 1)[1]]
        pg.evaluate("() => { window.open = window.realOpen; }")
        with ctx.expect_page() as made:
            pg.click("form[action='/new'] button[type=submit]")
        w = made.value
        w.wait_for_url("**/focus/**", timeout=15000)
        pg.wait_for_url(url + "/queue")
        out["window"] = w.url.endswith("window=1")
    out["errors"] = errors
    ctx.close()
    b.close()
print(json.dumps(out))
"""


@pytest.fixture(autouse=True)
def _seats(request, monkeypatch):
    """The seats here are built-in tech leads' records, the one kind a switched home reads (§4.9e)."""
    if "agent" in request.fixturenames or "served" in request.fixturenames:
        seats_run(request.getfixturevalue("agent"), monkeypatch)


@pytest.fixture
async def served(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    repos = _registry(tmp_path, "alpha", "beta")
    for root in repos.values():
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "docs").mkdir()
        (root / "docs" / "technical_debt.md").write_text("# Ledger\n")
    async with LocalClient() as person:
        seat = await _techlead(agent, person, repos["alpha"])
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}", seat
    server.should_exit = True
    await asyncio.to_thread(t.join, 10)


async def _drive(browser_python: str, url: str, stage: str, arg: str = "") -> dict:
    args = [browser_python, "-c", SCRIPT, url, stage, arg]
    p = await asyncio.to_thread(subprocess.run, args, capture_output=True, text=True, timeout=240, env=dict(os.environ))
    assert p.returncode == 0, p.stderr[-4000:]
    got = json.loads(p.stdout)
    assert got.pop("errors") == []
    return got


async def test_the_words_survive_a_close_a_reload_and_a_refusal_and_go_once_added(served, browser_python):
    url, _ = served
    got = await _drive(browser_python, url, "words")
    assert got["scroll"][0] == got["scroll"][1] > 0
    assert got["reloaded"] == "the export button is gone"
    assert got["refused"] == ["not in this test", "the export button is gone"]
    assert got["long"] == [
        "This is too long to add in one go (25 of 24 KB). Add it in two.",
        True,
        24 * 1024 + 1,
    ]
    assert "Added. It will be in the Queue once it is sorted." in got["toast"] and got["after"] == ""
    ((note, *_), bad) = intake.read_notes()
    assert bad == [] and note["words"] == "the export button is gone" and note["place"] == ""


async def test_goes_to_draws_what_the_pick_allows_and_a_named_repo_is_handed_over(served, agent, browser_python):
    url, seat = served
    got = await _drive(browser_python, url, "places")
    assert got["options"] == ["Sort it for me", "alpha", "beta"]
    assert got["sort"] == [
        {"priority": False, "team": False, "fold": False},
        "You approve each one in the Queue before any work starts.",
    ]
    assert got["alpha"] == [
        {"priority": True, "team": False, "fold": True},
        "Goes straight to its techlead, with nothing to approve.",
        False,
    ]
    assert got["beta"] == [
        {"priority": True, "team": False, "fold": True},
        "beta has no techlead, so a session files it with you.",
        True,
    ]
    assert "Handed to alpha." in got["toast"]
    (ask,) = _asks(agent, seat)
    assert "a slow query" in ask.text


async def test_a_picture_for_a_team_on_another_machine_is_taken_with_the_line(served, tmp_path, browser_python):
    url, _ = served
    shot = tmp_path / "shelf.png"
    shot.write_bytes(b"png")
    got = await _drive(browser_python, url, "away", str(shot))
    assert got["sorting"] is False
    assert got["named"] == ["Its team runs on node1 and cannot see the picture. Say what it shows.", True]


async def test_the_form_has_no_sideways_scroll_on_a_phone(served, browser_python):
    url, _ = served
    assert (await _drive(browser_python, url, "narrow"))["over"] == [0, 0]


async def test_a_shell_opens_in_a_window_of_its_own_and_leaves_the_page(served, agent, browser_python):
    url, _ = served
    assert await _drive(browser_python, url, "shell") == {"window": True, "page": "queue"}


async def test_a_session_opens_in_a_window_and_the_forms_tab_goes_back(served, agent, tmp_path, browser_python):
    url, _ = served
    where = tmp_path / "somewhere"
    where.mkdir()
    got = await _drive(browser_python, url, "agent", str(where))
    assert got["refused"] == ["not in this test — close this window", "winsess", "new?pop=1"]
    assert got["blocked"] == [[], "new?pop=1"]
    assert got["window"] is True
    assert [s for s in agent.sessions.values() if s.name == "winsess"]


async def test_resume_with_changes_lands_in_its_own_tab_as_before(served, tmp_path, browser_python):
    url, _ = served
    assert await _drive(browser_python, url, "resume", str(tmp_path)) == {"pop": 0, "landed": [1, False]}


async def test_the_form_leaves_a_focus_pages_open_composer_and_terminal(served, tmp_path, browser_python):
    url, _ = served
    got = await _drive(browser_python, url, "focus", str(tmp_path))
    assert got["left"] == [True, "half a prompt", True]


async def test_an_add_whose_answer_is_lost_is_one_note_when_pressed_again(served, agent, tmp_path, browser_python):
    url, _ = served
    shot = tmp_path / "shelf.png"
    shot.write_bytes(b"png")
    got = await _drive(browser_python, url, "lost", str(shot))
    assert got["kept"] is True and got["after"] == "" and "Added." in got["toast"]
    notes, bad = intake.read_notes()
    assert bad == [] and len(notes) == 1


async def test_a_swept_picture_is_said_and_the_words_are_still_taken(served, tmp_path, browser_python):
    url, _ = served
    shot = tmp_path / "shelf.png"
    shot.write_bytes(b"png")
    got = await _drive(browser_python, url, "gone", str(shot))
    assert got["gone"][0].startswith("The files you attached are no longer kept")
    assert got["gone"][1] == "see this:"
    ((note, *_), bad) = intake.read_notes()
    assert bad == [] and note["words"].startswith("see this:") and len(note["files"]) == 1


async def test_words_typed_while_an_add_is_out_stay(served, browser_python):
    url, _ = served
    got = await _drive(browser_python, url, "typed")
    assert got == {"box": ["the second thing", 1], "reloaded": "the second thing"}
    ((note, *_), _bad) = intake.read_notes()
    assert note["words"] == "the first thing"


async def test_start_pressed_twice_opens_one_shell(served, tmp_path, browser_python):
    url, _ = served
    assert await _drive(browser_python, url, "double", str(tmp_path)) == {"sent": [1, 2]}


@pytest.mark.parametrize("picture", [False, True])
async def test_an_add_whose_answer_is_lost_is_one_note_after_a_reload(served, agent, tmp_path, browser_python, picture):
    url, seat = served
    shot = tmp_path / "shelf.png"
    shot.write_bytes(b"png")
    got = await _drive(browser_python, url, "reopen", str(shot) if picture else "")
    assert got["said"].startswith("Your last Add went through. Handed to alpha.")
    assert got["box"] == "" and got["sent"] == 1
    notes, bad = intake.read_notes()
    assert bad == [] and [n["words"].startswith("a slow query") for n in notes] == [True, False]
    assert len(_asks(agent, seat)) == 1


async def test_words_changed_after_an_add_that_landed_are_not_added_unseen(served, browser_python):
    url, _ = served
    got = await _drive(browser_python, url, "edited")
    assert "take out what is already added" in got["said"]
    assert got["box"] == "a slow query and a second" and got["sent"] == 1
    notes, _bad = intake.read_notes()
    assert [n["words"] for n in notes] == ["a slow query", "another thing"]


async def test_an_add_the_home_never_had_is_sent_under_the_same_id(served, browser_python):
    url, _ = served
    assert (await _drive(browser_python, url, "unsent"))["ids"] == [2, 1]
    ((note, *rest), _bad) = intake.read_notes()
    assert rest == [] and note["place"] == "alpha"


async def test_a_claimed_draft_leaves_the_box_and_the_words_are_taken(served, tmp_path, browser_python):
    url, _ = served
    shot = tmp_path / "shelf.png"
    shot.write_bytes(b"png")
    got = await _drive(browser_python, url, "claimed", str(shot))
    assert got["said"] == [
        "The files you attached were already sent with an earlier press, so they were taken out of the box.",
        "see this:",
    ]
    ((note, *_), _bad) = intake.read_notes()
    assert note["words"].strip() == "see this:"


async def test_the_pictures_line_follows_the_team_pick(served, tmp_path, browser_python):
    url, _ = served
    shot = tmp_path / "shelf.png"
    shot.write_bytes(b"png")
    assert (await _drive(browser_python, url, "teams", str(shot)))["away"] == [False, True, False]


async def test_a_form_opened_again_does_not_start_a_second_session(served, browser_python):
    url, _ = served
    assert (await _drive(browser_python, url, "again"))["again"] == [True, 1]


def test_the_toast_says_what_the_home_did():
    """§4.9f *The form*: a hand-off refused after the note was kept says it is in the Queue, never *Handed to*."""
    import shutil

    from shiftlead.ui import app as ui

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    js = (Path(ui.__file__).parent / "static" / "app.js").read_text()
    start = js.index("  AO.entryAdded = (got) => {")
    body = js[start : js.index("  const ENTRY_WORDS", start)]
    probe = (
        "const AO = {};\n"
        + body
        + """
console.log(JSON.stringify([
  AO.entryAdded({place: ""}), AO.entryAdded({place: "personal"}),
  AO.entryAdded({place: "catalog", handed: true}),
  AO.entryAdded({place: "catalog", handed: true, waits_start: true, read_when: "waits for the team's Start"}),
  AO.entryAdded({place: "catalog", handed: false, why: "refused"}),
  AO.entryAdded({place: "catalog", handed: false, why: ""})]));
"""
    )
    run = subprocess.run([node, "-e", probe], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [
        "Added. It will be in the Queue once it is sorted.",
        "Saved to Personal.",
        "Handed to catalog.",
        "Handed to catalog. Waits for the team's Start.",
        "Added, but it could not be handed to catalog. It is in the Queue.",
        "Added. It is in the Queue.",
    ]


async def test_intake_says_what_each_repo_would_take(served, agent):
    """§4.9f *The form*: **Goes to** reads each repo's techlead, and the line where it has none."""
    async with LocalClient() as person:
        places = {p["repo"]: p for p in (await person.call("intake"))["places"]}
        added = await person.call("intake_add", words="w", place="alpha")
    assert places["alpha"] == {
        "repo": "alpha",
        "techlead": True,
        "no_techlead": "",
        "away": "",
        "team_away": {"grind": ""},
    }
    assert places["beta"]["techlead"] is False and "no techlead" in places["beta"]["no_techlead"]
    assert added["handed"] is True and added["waits_start"] is False


async def test_a_stopped_teams_repo_still_takes_the_words(served, agent):
    """§4.9f *Whether a repo has a techlead*: a Stop leaves the seat's record, so the words are handed to it."""
    _url, seat = served
    agent.sessions[seat].state = "exited"
    async with LocalClient() as person:
        added = await person.call("intake_add", words="a slow query", place="alpha")
    assert added["handed"] is True
