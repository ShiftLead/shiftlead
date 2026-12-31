"""*Entries to review* in a browser (design §4.9f, TD-3639): a real host agent, its intake seeded, the UI served from
it, and the page driven by each press of the entry's *Done when*."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import uvicorn
from conftest import park_ticks
from test_intake import _asks, _draft, _registry, _techlead

from sessionorc import intake, paths
from sessionorc.client import LocalClient
from shiftlead.ui.app import create_app

pytestmark = pytest.mark.integration


def _ago(**kw) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat()


def _write(n: int, parts: list[dict], *, state: str = "sorted", at: str = "", why: str = "") -> str:
    nid = f"n-{n:08x}"
    made = [intake.new_part(nid, p.pop("n", i + 1), p.pop("words"), **p) for i, p in enumerate(parts)]
    intake.write_note(
        {
            "id": nid,
            "words": "\n".join(p["words"] for p in made),
            "at": at or _ago(hours=10 - n),
            "place": "",
            "priority": "medium",
            "team": "",
            "draft": "",
            "files": [],
            "source": "page",
            "state": state,
            "why": why,
            "press": "",
            "parts": made,
        }
    )
    return nid


def _seed() -> None:
    drop = {"label": "Drop it", "kind": "drop", "place": ""}
    asked = [{"label": "Answer…", "kind": "words", "place": ""}, {"label": "File it", "kind": "as_is", "place": ""}]
    _write(
        1,
        [
            {"words": "first ready one", "state": "ready", "place": "alpha", "type": "feature"},
            {"words": "second ready one", "state": "ready", "place": "alpha", "type": "debt"},
            {"words": "third ready one", "state": "ready", "place": "alpha"},
            {"words": "for the repo nobody runs", "state": "ready", "place": "beta"},
        ],
    )
    _write(
        2,
        [
            {
                "words": "a question to answer",
                "state": "clarify",
                "place": "alpha",
                "question": "What must work?",
                "answers": asked,
            },
            {
                "words": "a question to drop",
                "state": "clarify",
                "place": "alpha",
                "question": "Still?",
                "answers": [drop],
            },
            {"words": "maybe done already", "state": "clarify", "place": "beta", "seen": "beta#TD-7"},
        ],
    )
    _write(3, [{"n": 0, "words": "sorting failed for these words", "state": "whole"}], state="unsorted",
           why="the sorting gave no usable answer")  # fmt: skip
    _write(4, [{"n": 0, "words": "waiting on a login", "state": "whole"}], state="new",
           why="no login can run the sorting: see Built-in seats")  # fmt: skip
    _write(5, [{"n": 0, "words": "just added", "state": "whole"}], state="new", at=_ago(seconds=5))


SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, stage, shots, out = sys.argv[1], sys.argv[2], sys.argv[3], {}

def card(pg, words):
    return pg.locator(".qplain", has=pg.locator(".qpwords", has_text=words))

def acts(pg, words):
    return card(pg, words).evaluate(
        "c => [...c.querySelectorAll('.qanswers button')].map(b => [b.textContent.trim(),"
        " b.classList.contains('primary'), b.disabled])")

def done(pg, words):
    return pg.locator(".qrvdone", has_text=words)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    pg = ctx.new_page()
    errors, sent = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("request", lambda r: sent.append(json.loads(r.post_data or "{}")) if "/api/intake/" in r.url else None)
    pg.goto(url + "/queue", wait_until="load")
    if stage == "empty":
        out = {"sections": pg.locator("#qreviewsec").count()}
    elif stage == "look":
        out["heading"] = pg.locator("#qreviewsec .rsh").first.inner_text()
        out["sorting"] = pg.locator(".qrvsorting").inner_text()
        out["all"] = pg.locator("[data-rv=approve-all]").inner_text()
        for k, w in (("ready", "first ready one"), ("nobody", "nobody runs"), ("failed", "sorting failed"),
                     ("login", "waiting on a login"), ("seen", "maybe done already")):
            out[k] = acts(pg, w)
        wide = []
        for width, height, scheme, name in ((400, 800, "dark", "phone-dark"), (400, 800, "light", "phone-light"),
                                            (1200, 900, "dark", "desk-dark"), (1200, 900, "light", "desk-light")):
            pg.set_viewport_size({"width": width, "height": height})
            pg.evaluate("s => document.documentElement.dataset.theme = s", scheme)  # the theme the page draws by
            pg.wait_for_timeout(200)
            wide.append(pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"))
            if shots:
                pg.locator("#qreview").screenshot(path=f"{shots}/review-{name}.png")
        out["overflow"] = wide
        # the find and the picks read `.qgroup` alone, and a move takes `#qcards`' cards alone
        out["grouped"] = pg.locator(".qgroup .qplain, #qcards .qplain, .qplain [draggable], .qplain .qgrip").count()
    elif stage == "press":
        # Undo sends nothing
        card(pg, "a question to drop").get_by_role("button", name="Drop it").first.click()
        card(pg, "a question to drop").get_by_role("button", name="Undo").click()
        pg.wait_for_timeout(2500)
        out["undone"] = len(sent)
        # a redraw keeps an open box and its words
        card(pg, "a question to answer").get_by_role("button", name="Answer…").click()
        card(pg, "a question to answer").locator('[data-box=answer] textarea').fill("half typed")
        # an answer that drops it, held and sent: one quiet line
        card(pg, "a question to drop").get_by_role("button", name="Drop it").first.click()
        pg.wait_for_selector(".qrvdone")
        out["dropped"] = done(pg, "a question to drop").inner_text()
        pg.wait_for_timeout(800)
        out["kept"] = card(pg, "a question to answer").locator('[data-box=answer] textarea').input_value()
        card(pg, "a question to answer").locator('[data-box=answer]').get_by_role("button", name="Cancel").click()
        # *No, it is new* sends at once and sends nothing on
        card(pg, "maybe done already").get_by_role("button", name="No, it is new").click()
        card(pg, "maybe done already").locator(".qpq").wait_for(state="detached")
        out["new"] = acts(pg, "maybe done already")
        # Fix it with a place alone sends
        c = card(pg, "nobody runs")
        c.get_by_role("button", name="Fix it").click()
        c.locator('[data-f=place]').select_option("alpha")
        c.locator('[data-box=fix]').get_by_role("button", name="Send").click()
        done(pg, "nobody runs").wait_for()
        out["placed"] = done(pg, "nobody runs").inner_text()
        # …and with words it is read again
        c = card(pg, "third ready one")
        c.get_by_role("button", name="Fix it").click()
        c.locator('[data-box=fix] textarea').fill("on a phone too")
        c.locator('[data-box=fix]').get_by_role("button", name="Send").click()
        card(pg, "third ready one").locator(".qpbusy").wait_for(timeout=10000)
        out["reread"] = [card(pg, "third ready one").locator(".qpbusy").inner_text(), acts(pg, "third ready one")]
        card(pg, "first ready one").locator("select[data-rv=priority]").select_option("high")
        pg.wait_for_timeout(800)
        # a note not yet sorted is dropped, is in Earlier, and comes back
        card(pg, "sorting failed").get_by_role("button", name="Drop it").click()
        done(pg, "sorting failed").wait_for()
        pg.locator("#qrvearlier > summary").click()
        line = pg.locator(".qrvline", has_text="sorting failed")
        out["earlier"] = line.locator("span").first.inner_text()
        line.get_by_role("button", name="Bring back").click()
        card(pg, "sorting failed").wait_for()
        out["back"] = card(pg, "sorting failed").evaluate("c => c.closest('[data-rvgroup]').dataset.rvgroup")
        # Start session: its words and its part go to the create
        made = []
        def answer(route):
            made.append(json.loads(route.request.post_data))
            route.fulfill(status=409, body=json.dumps({"detail": "not in this test"}), content_type="application/json")
        pg.route("**/api/entry/session", answer)
        card(pg, "second ready one").get_by_role("button", name="Start session").click()
        pg.wait_for_timeout(1500)
        out["session"] = {k: made[0].get(k) for k in ("repo", "type", "words", "intake_part")} if made else None
    elif stage == "arrives":
        out["before"] = pg.locator("#qreviewsec").count()
        import pathlib
        pathlib.Path(shots).write_text("loaded")
        card(pg, "added while you look").wait_for(timeout=15000)
        card(pg, "added while you look").get_by_role("button", name="Drop it").click()
        done(pg, "added while you look").wait_for()
        out["held_line"] = done(pg, "added while you look").inner_text()
        # nothing waits any more: **Earlier** is still reached by its address
        pg.goto(url + "/queue", wait_until="load")
        out["after"] = pg.locator("#qreviewsec").count()
        pg.goto(url + "/queue?earlier=1", wait_until="load")
        out["earlier"] = pg.locator(".qrvline").all_inner_texts()
    elif stage == "noplace":
        card(pg, "look at").get_by_role("button", name="Start session").click()
        pg.wait_for_url("**/new?*")
        pg.wait_for_function("document.querySelector('textarea[name=prompt]').value !== ''")
        pg.reload(wait_until="load")  # a reload keeps both the words and the part
        pg.wait_for_function("document.querySelector('textarea[name=prompt]').value !== ''")
        out["prompt"] = pg.input_value("textarea[name=prompt]")
        # the person picks a shell, a directory and a name, and presses **Start**
        pick = pg.locator("select#profile, select#login").first
        pick.select_option(pick.locator("option[data-adapter=shell]").get_attribute("value"))
        pg.select_option("#repo", value="")
        pg.fill("input[name=name]", "w")
        pg.fill("form[action='/new'] input[name=dir]", shots)
        pg.check("input[name=where][value=here]")
        pg.locator("form[action='/new'] button[type=submit]").click()
        pg.wait_for_url("**/focus/**")
        out["session"] = pg.url.rsplit("/", 1)[1]
    elif stage == "home_down":
        import pathlib
        def step(name, wait):
            pathlib.Path(f"{shots}.{name}").write_text("x")
            while not pathlib.Path(f"{shots}.{wait}").exists():
                pg.wait_for_timeout(50)
        step("loaded", "down")
        c = card(pg, "a question to drop")
        c.get_by_role("button", name="Drop it").first.click()
        c.locator(".qhold[data-state^=failed]").wait_for(timeout=15000)
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # and a poll's read
        pg.wait_for_timeout(1500)
        out["cards"] = pg.locator(".qplain").count()
        out["line"] = c.locator(".qhold").inner_text()
        out["kept"] = pg.evaluate("localStorage.getItem('ao.unsent')")
        step("tried", "up")
        c.get_by_role("button", name="Try again").click()
        done(pg, "a question to drop").wait_for(timeout=15000)
        out["ids"] = len({s.get("op") for s in sent})
        out["sends"] = len(sent)
    elif stage == "unread":
        import pathlib
        pathlib.Path(f"{shots}.loaded").write_text("x")
        while not pathlib.Path(f"{shots}.broken").exists():
            pg.wait_for_timeout(50)
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        pg.wait_for_selector(".qrvwhy")
        out["why"] = pg.locator(".qrvwhy").inner_text()
        out["cards"] = pg.locator(".qplain").count()
    elif stage == "refused":
        # a refused **Priority** redraws its own card, and no box on another loses its words
        import pathlib
        card(pg, "a question to answer").get_by_role("button", name="Answer…").click()
        card(pg, "a question to answer").locator("[data-box=answer] textarea").fill("half typed")
        pathlib.Path(f"{shots}.typed").write_text("x")
        while not pathlib.Path(f"{shots}.sorted").exists():
            pg.wait_for_timeout(50)
        card(pg, "waiting on a login").locator("select[data-rv=priority]").select_option("high")
        card(pg, "sorted meanwhile").wait_for(timeout=15000)
        out["whole"] = card(pg, "waiting on a login").count()
        out["box"] = card(pg, "a question to answer").locator("[data-box=answer] textarea").input_value()
        # **Refresh** keeps the open box too, and takes a done part's line
        card(pg, "a question to drop").get_by_role("button", name="Drop it").first.click()
        done(pg, "a question to drop").wait_for()
        pg.evaluate("document.querySelector('#qrefresh').click()")
        done(pg, "a question to drop").wait_for(state="detached")
        out["after_refresh"] = card(pg, "a question to answer").locator("[data-box=answer] textarea").input_value()
    elif stage == "leave":
        card(pg, "first ready one").get_by_role("button", name="Approve", exact=True).click()
        pg.goto(url + "/settings", wait_until="load")
        pg.wait_for_timeout(1500)
        out["sent"] = [s["act"] for s in sent]
    elif stage == "approve_all":
        out["all"] = pg.locator("[data-rv=approve-all]").inner_text()
        pg.locator("[data-rv=approve-all]").click()
        out["asks"] = pg.locator(".qrvall").inner_text()
        pg.locator("[data-rv=approve-yes]").click()
        done(pg, "second ready one").wait_for()
        pg.wait_for_timeout(1000)
        out["parts"] = [s["parts"] for s in sent if "parts" in s]
        out["lines"] = pg.locator(".qrvdone").all_inner_texts()
        out["refused"] = card(pg, "third ready one").locator(".qpnote.bad").all_inner_texts()
        # a later press on the refused part takes **Approve all**'s why
        c = card(pg, "third ready one")
        c.get_by_role("button", name="Fix it").click()
        c.locator('[data-box=fix] textarea').fill("on a phone too")
        c.locator('[data-box=fix]').get_by_role("button", name="Send").click()
        card(pg, "third ready one").locator(".qpbusy").wait_for(timeout=10000)
        out["after"] = card(pg, "third ready one").locator(".qpnote.bad").all_inner_texts()
    elif stage == "approve_reread":
        import pathlib
        pg.locator("[data-rv=approve-all]").click()
        pg.locator("[data-rv=approve-yes]").click()
        done(pg, "second ready one").wait_for()
        card(pg, "third ready one").locator(".qpnote.bad").wait_for()
        pg.wait_for_timeout(1000)
        pathlib.Path(f"{shots}.refused").write_text("x")
        while not pathlib.Path(f"{shots}.changed").exists():
            pg.wait_for_timeout(50)
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        card(pg, "third ready one").locator(".qpbusy").wait_for(timeout=10000)
        out["after"] = card(pg, "third ready one").locator(".qpnote.bad").all_inner_texts()
    elif stage == "change":
        # the send fails, the page is loaded again, and **Change answer** puts the box back with what was typed
        pg.route("**/api/intake/act", lambda r: r.fulfill(
            status=409, body=json.dumps({"detail": "not in this test"}), content_type="application/json"))
        def fail_and_change(words, send):
            send(card(pg, words))
            card(pg, words).locator(".qhold[data-state^=failed]").wait_for(timeout=15000)
            pg.reload(wait_until="load")
            card(pg, words).locator(".qhold[data-state^=failed]").wait_for()
            card(pg, words).get_by_role("button", name="Change answer").click()
        def answer(c):
            c.get_by_role("button", name="Answer…").click()
            c.locator("[data-box=answer] textarea").fill("my long answer")
            c.locator("[data-box=answer]").get_by_role("button", name="Send").click()
        fail_and_change("a question to answer", answer)
        box = card(pg, "a question to answer").locator("[data-box=answer]")
        out["answer"] = [box.is_visible(), box.locator("textarea").input_value()]
        def fix(c):
            c.get_by_role("button", name="Fix it").click()
            c.locator("[data-f=place]").select_option("beta")
            c.locator("[data-f=owner]").select_option("you")
            c.locator("[data-box=fix] textarea").fill("and on a phone")
            c.locator("[data-box=fix]").get_by_role("button", name="Send").click()
        fail_and_change("first ready one", fix)
        box = card(pg, "first ready one").locator("[data-box=fix]")
        out["fix"] = [box.is_visible()] + [box.locator(f"[data-f={f}]").input_value()
                                           for f in ("place", "owner", "words")]
    elif stage == "cancel":
        pg.locator("[data-rv=approve-all]").click()
        pg.locator("[data-rv=approve-no]").click()
        # well inside the Queue's 30 s poll, which would draw it again whatever Cancel had done
        pg.wait_for_selector("[data-rv=approve-all]", timeout=5000)
        out["all"] = pg.locator("[data-rv=approve-all]").inner_text()
        out["sent"] = len(sent)
    elif stage == "late_read":
        held = []
        def late(route):
            if held:
                return route.continue_()
            headers = {k: v for k, v in route.request.headers.items() if k != "if-none-match"}
            held.append((route, route.fetch(headers=headers)))  # read now, and handed to the page after the answer
        pg.route("**/queue/review*", late)
        card(pg, "a question to drop").get_by_role("button", name="Drop it").first.click()
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        done(pg, "a question to drop").wait_for()
        out["held_reads"] = len(held)
        held[0][0].fulfill(response=held[0][1])
        pg.wait_for_timeout(1500)
        out["lines"] = done(pg, "a question to drop").count()
        out["cards"] = card(pg, "a question to drop").count()
    elif stage == "answers":
        out["all"] = pg.locator("[data-rv=approve-all]").inner_text()
        for words, label in (("goes to the other repo", "beta"), ("goes to this repo", "alpha"),
                             ("file it as it is", "File it")):  # fmt: skip
            card(pg, words).get_by_role("button", name=label, exact=True).click()
        done(pg, "goes to this repo").wait_for()
        done(pg, "file it as it is").wait_for()
        card(pg, "goes to the other repo").locator(".qpq").wait_for(state="detached")
        c = card(pg, "say it in words")
        c.get_by_role("button", name="Answer…").click()
        c.locator('[data-box=answer] textarea').fill("the list, on a phone")
        c.locator('[data-box=answer]').get_by_role("button", name="Send").click()
        card(pg, "say it in words").locator(".qpbusy").wait_for(timeout=10000)
        c = card(pg, "fix it to the other repo")
        c.get_by_role("button", name="Fix it").click()
        c.locator('[data-f=place]').select_option("beta")
        c.locator('[data-box=fix]').get_by_role("button", name="Send").click()
        pg.wait_for_function("document.querySelector('[data-rv=approve-all]').textContent === 'Approve all 2'")
        out["by_answer"] = acts(pg, "goes to the other repo")
        out["by_fix"] = acts(pg, "fix it to the other repo")
        out["approves"] = json.loads(pg.locator("[data-rv=approve-all]").get_attribute("data-parts"))
    elif stage == "sorted":
        # a press on a note sorted meanwhile says so and redraws
        card(pg, "waiting on a login").get_by_role("button", name="Drop it").click()
        import pathlib
        pathlib.Path(shots).write_text("pressed")
        pg.get_by_text("sorted since", exact=False).first.wait_for(timeout=15000)
        out["toast"] = pg.get_by_text("sorted since", exact=False).first.inner_text()
        pg.wait_for_timeout(1000)
        out["whole"] = card(pg, "waiting on a login").count()
        out["parts"] = card(pg, "sorted meanwhile").count()
    out["errors"] = errors
    ctx.close()
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
async def served(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    repos = _registry(tmp_path, "alpha", "beta")
    for root in repos.values():
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    async with LocalClient() as person:
        seat = await _techlead(agent, person, repos["alpha"])
    (paths.home() / "settings.yml").write_text("person:\n  answer_undo: 2\n")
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


async def _drive(browser_python: str, url: str, stage: str, marker: str = "") -> dict:
    args = [browser_python, "-c", SCRIPT, url, stage, marker or os.environ.get("REVIEW_SHOTS", "")]
    p = await asyncio.to_thread(subprocess.run, args, capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr[-4000:]
    got = json.loads(p.stdout)
    assert got.pop("errors") == []
    return got


def _part(pid: str) -> dict:
    note = intake.read_note(pid.partition(".")[0])
    return next(p for p in note["parts"] if p["id"] == pid)


async def test_nothing_waiting_draws_no_section(served, browser_python):
    url, _ = served
    assert await _drive(browser_python, url, "empty") == {"sections": 0}


@pytest.mark.first_shape
async def test_the_section_is_drawn_and_fits_a_phone(served, browser_python):
    url, _ = served
    _seed()
    got = await _drive(browser_python, url, "look")
    assert got["heading"].startswith("Entries to review") and "9 of 9 left" in got["heading"]
    assert got["sorting"] == "1 being sorted" and got["all"] == "Approve all 3"
    assert got["ready"] == [["Approve", True, False], ["Fix it", False, False], ["Drop it", False, False],
                            ["Start session", False, False]]  # fmt: skip
    assert got["nobody"][0] == ["Start session", True, False] and "Approve" not in [a[0] for a in got["nobody"]]
    assert got["failed"][0] == ["Sort again", True, False]
    assert got["login"][0] == ["Sort again", False, True] and not any(a[1] for a in got["login"])
    assert [a[0] for a in got["seen"]][:2] == ["Yes, drop it", "No, it is new"]
    assert got["overflow"] == [0, 0, 0, 0]
    assert got["grouped"] == 0  # the find does not read it, and a card is no mate in a move


@pytest.mark.first_shape
async def test_each_press_does_its_effect(served, browser_python):
    url, _ = served
    _seed()
    got = await _drive(browser_python, url, "press")
    assert got["undone"] == 0 and got["kept"] == "half typed"
    assert got["dropped"].startswith("Dropped") and _part("n-00000002.2")["state"] == "dropped"
    assert _part("n-00000002.3")["seen"] == "" and got["new"][0][0] == "Start session"
    assert got["placed"].startswith("Sent to alpha")
    assert _part("n-00000001.4")["state"] == "sent"
    assert got["reread"][0] == "Being read again"
    assert [a[0] for a in got["reread"][1]] == ["Drop it", "Fix it"]
    assert _part("n-00000001.3")["added"] == ["on a phone too"]
    assert _part("n-00000001.1")["priority"] == "high"
    assert got["earlier"] == "Dropped" and got["back"] == "unsorted"
    assert _part("n-00000003.0")["state"] == "whole"
    assert got["session"] == {"repo": "alpha", "type": "debt", "words": "second ready one",
                              "intake_part": "n-00000001.2"}  # fmt: skip
    assert _part("n-00000001.2")["state"] == "ready"  # the create was refused: the part still waits


@pytest.mark.first_shape
async def test_leaving_the_page_sends_a_held_answer_once(served, agent, browser_python):
    url, seat = served
    _seed()
    await _drive(browser_python, url, "leave")
    assert _part("n-00000001.1")["state"] == "sent" and len(_asks(agent, seat)) == 1


@pytest.mark.first_shape
async def test_approve_all_sends_what_was_drawn_and_leaves_a_refused_one_with_its_why(
    served, agent, browser_python, monkeypatch
):
    url, seat = served
    _seed()
    real = agent._intake_hand

    async def hand(note, p):
        if p["words"] == "third ready one":
            from sessionorc.agent_common import RpcError

            raise RpcError("nobody to take it just now")
        return await real(note, p)

    monkeypatch.setattr(agent, "_intake_hand", hand)
    got = await _drive(browser_python, url, "approve_all")
    assert got["all"] == "Approve all 3" and got["asks"].startswith("Approve these 3?")
    assert got["parts"] == [["n-00000001.1", "n-00000001.2", "n-00000001.3"]]
    assert [ln.split(" ")[0] for ln in got["lines"]] == ["Sent", "Sent"]
    assert got["refused"] == ["Not handed over: nobody to take it just now."]
    assert got["after"] == []
    assert len(_asks(agent, seat)) == 2


@pytest.mark.first_shape
async def test_approve_all_s_why_goes_once_the_part_reads_otherwise(
    served, agent, browser_python, tmp_path, monkeypatch
):
    url, _ = served
    _seed()
    mark = tmp_path / "m"
    real = agent._intake_hand

    async def hand(note, p):
        if p["words"] == "third ready one":
            from sessionorc.agent_common import RpcError

            raise RpcError("nobody to take it just now")
        return await real(note, p)

    monkeypatch.setattr(agent, "_intake_hand", hand)

    async def reread() -> None:
        await _until(Path(f"{mark}.refused"))
        note = intake.read_note("n-00000001")
        note["parts"][2].update(state="rereading", was="ready", why="", asked_at=_ago(seconds=1))
        intake.write_note(note)
        Path(f"{mark}.changed").write_text("x")

    got, _ = await asyncio.gather(_drive(browser_python, url, "approve_reread", str(mark)), reread())
    assert got["after"] == []


async def test_change_answer_after_a_load_puts_the_box_back_with_what_was_typed(served, browser_python):
    url, _ = served
    _seed()
    got = await _drive(browser_python, url, "change")
    assert got == {"answer": [True, "my long answer"], "fix": [True, "beta", "you", "and on a phone"]}


async def test_a_read_that_began_before_an_answer_was_written_does_not_take_its_line(served, browser_python):
    url, _ = served
    _seed()
    assert await _drive(browser_python, url, "late_read") == {"held_reads": 1, "lines": 1, "cards": 0}


@pytest.mark.first_shape
async def test_cancel_on_approve_all_puts_the_button_back_and_sends_nothing(served, browser_python):
    url, _ = served
    _seed()
    assert await _drive(browser_python, url, "cancel") == {"all": "Approve all 3", "sent": 0}
    assert _part("n-00000001.1")["state"] == "ready"


@pytest.mark.first_shape
async def test_each_answer_kind_does_its_effect_and_a_repo_with_no_techlead_is_never_approved(
    served, agent, browser_python
):
    url, seat = served
    _write(
        1,
        [
            {"words": "first ready one", "state": "ready", "place": "alpha"},
            {"words": "second ready one", "state": "ready", "place": "alpha"},
            {"words": "fix it to the other repo", "state": "ready", "place": "alpha"},
        ],
    )

    def asked(words: str, label: str, kind: str, to: str = "", place: str = "alpha") -> dict:
        answers = [{"label": label, "kind": kind, "place": to}]
        return {"words": words, "state": "clarify", "place": place, "question": "Which?", "answers": answers}

    _write(
        2,
        [
            asked("goes to the other repo", "beta", "place", "beta", place=""),
            asked("goes to this repo", "alpha", "place", "alpha", place=""),
            asked("file it as it is", "File it", "as_is"),
            asked("say it in words", "Answer…", "words"),
        ],
    )
    got = await _drive(browser_python, url, "answers")
    assert got["all"] == "Approve all 3"
    for acts in (got["by_answer"], got["by_fix"]):
        assert acts[0] == ["Start session", True, False] and "Approve" not in [a[0] for a in acts]
    assert got["approves"] == ["n-00000001.1", "n-00000001.2"]
    moved = [_part(p) for p in ("n-00000002.1", "n-00000001.3")]
    assert [(p["place"], p["state"]) for p in moved] == [("beta", "ready")] * 2
    there = _part("n-00000002.2")
    assert (there["place"], there["state"]) == ("alpha", "sent")
    as_is = _part("n-00000002.3")
    assert (as_is["state"], as_is["still_open"]) == ("sent", "Which?")
    said = _part("n-00000002.4")
    assert (said["state"], said["added"]) == ("rereading", ["the list, on a phone"])
    assert len(_asks(agent, seat)) == 2


async def test_a_press_on_a_note_sorted_meanwhile_says_so_and_redraws(served, browser_python, tmp_path):
    url, _ = served
    _seed()
    marker = tmp_path / "pressed"

    async def sort_it() -> None:
        while not marker.exists():  # the page is up and its Drop held, on a 2 s wait
            await asyncio.sleep(0.05)
        nid = "n-00000004"
        note = intake.read_note(nid)
        intake.apply_answer(note, [intake.new_part(nid, 1, "sorted meanwhile", state="ready", place="alpha")])
        intake.write_note(note)

    got, _ = await asyncio.gather(_drive(browser_python, url, "sorted", str(marker)), sort_it())
    assert "sorted since" in got["toast"] and got["whole"] == 0 and got["parts"] == 1


async def test_what_is_added_arrives_on_the_open_page_and_earlier_is_reached_when_nothing_waits(
    served, browser_python, tmp_path
):
    url, _ = served
    marker = tmp_path / "loaded"

    async def add() -> None:
        while not marker.exists():
            await asyncio.sleep(0.05)
        async with LocalClient() as person:
            await person.call("intake_add", words="added while you look", place="beta")

    got, _ = await asyncio.gather(_drive(browser_python, url, "arrives", str(marker)), add())
    assert got["before"] == 0 and got["held_line"].startswith("Dropped")
    assert got["after"] == 0
    assert got["earlier"] and got["earlier"][0].startswith("Dropped added while you look")


async def test_start_session_on_a_part_with_no_place_names_the_part_at_the_create(served, browser_python, tmp_path):
    url, _ = served
    async with LocalClient() as person:
        draft, (path,) = await _draft(person, "shelf.png")
        got = await person.call("intake_add", words=f"look at {path}", draft=draft)
    note = intake.read_note(got["id"])
    note["state"] = "unsorted"  # drawn under *Not sorted yet* at once
    intake.write_note(note)
    pid = f"{got['id']}.0"
    there = tmp_path / "work"
    there.mkdir()
    drive = await _drive(browser_python, url, "noplace", str(there))
    assert drive["prompt"].startswith(f"look at {paths.attachments_dir()}/") and drive["prompt"].endswith("shelf.png")
    p = _part(pid)
    assert p["state"] == "session" and p["session"] == drive["session"]
    claimed = Path(drive["prompt"].removeprefix("look at ")).parent / paths.DRAFT_CLAIM
    assert json.loads(claimed.read_text())["by"] == p["session"]  # the copies are the session's: no sweep takes them
    async with LocalClient() as person:
        await person.call("kill", id=p["session"])


async def _until(path: Path) -> None:
    while not path.exists():
        await asyncio.sleep(0.05)


async def test_a_home_that_does_not_answer_keeps_the_section_and_the_held_answer(served, browser_python, tmp_path):
    url, _ = served
    _seed()
    mark = tmp_path / "m"
    sock, away = paths.socket_path(), paths.socket_path().with_suffix(".away")

    async def down_and_up() -> None:
        await _until(Path(f"{mark}.loaded"))
        sock.rename(away)
        Path(f"{mark}.down").write_text("x")
        await _until(Path(f"{mark}.tried"))
        away.rename(sock)
        Path(f"{mark}.up").write_text("x")

    got, _ = await asyncio.gather(_drive(browser_python, url, "home_down", str(mark)), down_and_up())
    assert got["cards"] == 9
    assert got["line"].startswith("Not sent") and "did not respond" in got["line"] and "Try again" in got["line"]
    assert "n-00000002.2" in got["kept"]
    assert got["sends"] == 2 and got["ids"] == 1  # the same id sent again
    assert _part("n-00000002.2")["state"] == "dropped"


async def test_a_read_the_home_refuses_is_said_above_the_section_which_stays(
    served, agent, browser_python, tmp_path, monkeypatch
):
    url, _ = served
    _seed()
    mark = tmp_path / "m"

    async def refuse(*a, **k):
        from sessionorc.agent_common import RpcError

        raise RpcError("the intake folder is locked")

    async def break_it() -> None:
        await _until(Path(f"{mark}.loaded"))
        monkeypatch.setattr(agent, "rpc_intake", refuse)
        Path(f"{mark}.broken").write_text("x")

    got, _ = await asyncio.gather(_drive(browser_python, url, "unread", str(mark)), break_it())
    assert got["why"].startswith("Entries to review could not be read:") and "locked" in got["why"]
    assert got["cards"] == 9


async def test_a_refused_priority_redraws_its_card_alone_and_refresh_keeps_an_open_box(
    served, browser_python, tmp_path
):
    url, _ = served
    _seed()
    mark = tmp_path / "m"

    async def sort_it() -> None:
        await _until(Path(f"{mark}.typed"))
        nid = "n-00000004"
        note = intake.read_note(nid)
        intake.apply_answer(note, [intake.new_part(nid, 1, "sorted meanwhile", state="ready", place="alpha")])
        intake.write_note(note)
        Path(f"{mark}.sorted").write_text("x")

    got, _ = await asyncio.gather(_drive(browser_python, url, "refused", str(mark)), sort_it())
    assert got == {"whole": 0, "box": "half typed", "after_refresh": "half typed"}


async def test_the_reading_says_why_a_place_takes_nothing_and_the_places(agent, tmp_path):
    repos = _registry(tmp_path, "alpha", "beta")
    await park_ticks(agent)
    (paths.home() / "settings.yml").write_text(f"teams:\n  idle:\n    repo: {repos['beta']}\n")
    _write(1, [{"words": "x", "state": "ready", "place": "beta"}, {"words": "y", "state": "ready", "place": "alpha"}])
    async with LocalClient() as person:
        got = await person.call("intake")
    assert got["repos"] == ["alpha", "beta"]
    one, two = got["notes"][0]["parts"]
    assert one["no_techlead"] == "beta's team has never been started, so a session files it with you."
    assert two["no_techlead"] == "alpha has no techlead, so a session files it with you."
    assert one["away"] == two["away"] == ""
