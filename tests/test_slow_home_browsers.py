"""Two browsers on one row, on the slow home (design §4.5 *Responsiveness* rule 2 and *How it is known*; TD-3199).

The UI served from the test's own host agent, its board writes held at the slow home's gate (`tests/slow_home.py`),
and two browsers — two contexts, so two tabs' storage — on the Queue, where an item on a card is drawn (§4.5 screen 6
*Where a row is drawn*). One row, pressed in turn by each:

1. A presses **Go** and the write is held: A's row reads its verb, and B's offers no answer while A's runs, reading
   *gone — refresh*: the press moved the item to its card's waiting group, and a Queue that holds still draws a moved
   item so (§4.5a *Queue card: gone — refresh*). A third tab loaded meanwhile draws the row where it now is, with the
   other's press and its name, *by you, on another page* (TD-3242), as B would after its **Refresh**. Run
   twice: once with A's call answered *running* before the gate opens (the failure is the operation's end), once
   with the gate opened inside A's wait (A's call itself is refused, naming the operation that opened).
2. The write fails: both draw the same line, the one the home holds, B by the first's operation's end alone — it
   pressed nothing and loaded nothing — and both offer the answer again.
3. B presses **Go** and the write is held: A's row offers no answer, a third tab loaded meanwhile draws B's press *by
   you, on another page*, and the line the home held is drawn nowhere, since it ended at the row's next press.
4. The write lands: B's row reads decided, and A's offers no answer and draws no line — the two end the same.

What is not built is not held here: the Inbox's re-read on the rows' `rev` (§4.5 rule 1)."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from datetime import UTC, datetime
from typing import Any

import pytest
import uvicorn
from slow_home import SlowHome
from test_slow_home import _board_home

from sessionorc import board

pytestmark = [pytest.mark.integration, pytest.mark.keeps_rows]

FAILED = "Not decided: the line moved on origin."
ELSEWHERE = "by you, on another page"  # another page's press, drawn with its name (TD-3242)
STEP_WITHIN = 20.0  # a step's condition, polled in the page; the bound is only the failure's

DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, key = sys.argv[1], sys.argv[2]
ROW = f'.mailrow[data-msg$=":{key}"]'
STATE = r'''(sel) => {
  const r = document.querySelector(sel), seen = (el) => !!el && el.checkVisibility({visibilityProperty: true});
  // the operations this page waits on, answered *running* (`ao.ops`): a step opens the gate only past the press's wait
  const waits = Object.keys(JSON.parse(sessionStorage.getItem("ao.ops") || "{}")).length;
  if (!r) return {row: false, loads: window.__loads, waits};
  const refused = ".qpress.qp-err, .qpress.qhold.qp-stalled, .rowerr";
  const line = [...r.querySelectorAll(refused)].filter(seen).map((e) => e.innerText.trim()).join(" ");
  return {row: true, loads: window.__loads, waits, go: seen(r.querySelector('button[data-answer="Go"]')), line,
          text: r.innerText.replace(/\s+/g, " ").trim()};
}'''
WHEN = {  # each step's condition on (A, B)
  "held_a": "(a, b) => /landing on the board|Being written/.test(a.text) && a.waits && !a.go && !b.go",
  # the failure within A's wait: A's call is still out, so A waits on no operation yet
  "held_a_within": "(a, b) => /landing on the board|Being written/.test(a.text) && !a.go && !b.go",
  # A gave the answer here, so its line is *Not sent* in the refused one's place, its buttons giving way (TD-3496)
  "failed": "(a, b) => !a.go && b.go && a.line && b.line",
  "held_b": "(a, b) => /landing on the board|Being written/.test(b.text) && b.waits && !b.go && !a.go && !a.line",
  "done": "(a, b) => /decided: Go|You answered: Go\\\\. A session/.test(b.text)"
          " && !/landing|Being written/.test(b.text) && !a.go && !a.line && !b.line",
}
HELD = ("held_a", "held_a_within", "held_b")
def say(**kw):
    print(json.dumps(kw), flush=True)
def third():
    # a tab of its own (no operation of its own), loaded while the press is held: every row of the item it draws, a
    # folded group's too (its text, not what is on the screen)
    ctx = b.new_context(viewport={"width": 1300, "height": 900})
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector(ROW, state="attached")  # `AO.opsResume` drew the other's press (`AO.drawOpBy`) by `load`
    text = pg.evaluate(f"() => [...document.querySelectorAll('{ROW}')].map((r) => r.textContent).join(' ')")
    ctx.close()
    return " ".join(text.split())
with sync_playwright() as p:
    b = p.chromium.launch()
    pages, errors = {}, []
    for who in ("A", "B"):
        ctx = b.new_context(viewport={"width": 1300, "height": 900})
        # this file reads what another page draws of a press, not the undo wait (TD-3496): sent at once
        ctx.add_init_script("addEventListener('DOMContentLoaded', () => { document.body.dataset.undo = '0'; })")
        ctx.add_init_script("window.__loads = (Number(sessionStorage.getItem('loads')) || 0) + 1;"
                            "sessionStorage.setItem('loads', window.__loads)")
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector(ROW)
        pages[who] = pg
    def step(name, timeout):
        cond = WHEN[name]
        met = False
        for _ in range(int(timeout * 10)):
            a, bb = pages["A"].evaluate(STATE, ROW), pages["B"].evaluate(STATE, ROW)
            if pages["A"].evaluate(f"([a, b]) => ({cond})(a, b)", [a, bb]):
                met = True
                break
            pages["A"].wait_for_timeout(100)
        say(step=name, met=met, A=a, B=bb, C=third() if name in HELD else "", errors=errors)
        sys.stdin.readline()
    timeout, within = float(sys.argv[3]), sys.argv[4] == "within"
    say(step="loaded"); sys.stdin.readline()
    if within:  # A's call waits past the gate's opening (the home caps it at its WAIT_MAX)
        pages["A"].evaluate("AO.OP_WAIT = 25")
    pages["A"].click(f'{ROW} button[data-answer="Go"]')
    step("held_a_within" if within else "held_a", timeout)
    step("failed", timeout)
    pages["B"].click(f'{ROW} button[data-answer="Go"]')
    step("held_b", timeout)
    step("done", timeout)
    b.close()
"""


def _serve(app: Any) -> tuple[uvicorn.Server, threading.Thread, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    return server, t, f"http://127.0.0.1:{port}"


@pytest.mark.parametrize("when", ["running", "within"])
async def test_two_browsers_on_one_row_draw_each_others_press_and_end_the_same(
    agent, tmp_path, monkeypatch, forge, browser_python, when
):
    """`running`: A's call is answered *running* before the gate opens, so the failure is the operation's end.
    `within`: the gate opens inside A's wait, so A's call itself is refused — the refusal names the operation that
    opened (`X-AO-Op`), and A's line ends at B's press as B's does (the review of 04e521da6)."""
    from shiftlead.ui.app import create_app

    _repo, key = await _board_home(agent, tmp_path, monkeypatch, forge)
    await agent._queue_pass(datetime.now(UTC))  # the item on its card, where the Queue draws it
    home = SlowHome(monkeypatch, fail=board.Refused("the line moved on origin"))
    server, thread, url = _serve(create_app())
    proc = None
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started
        proc = await asyncio.create_subprocess_exec(
            browser_python, "-c", DRIVE, url, key, str(STEP_WITHIN), when,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip

        async def next_step() -> dict[str, Any]:
            assert proc is not None and proc.stdout is not None
            line = await asyncio.wait_for(proc.stdout.readline(), STEP_WITHIN * 3 + 60)
            if not line:
                err = await proc.stderr.read() if proc.stderr else b""
                raise AssertionError(f"the browsers ended early: {err.decode()[-3000:]}")
            return json.loads(line)

        async def go_on() -> None:
            assert proc is not None and proc.stdin is not None
            proc.stdin.write(b"\n")
            await proc.stdin.drain()

        assert (await next_step())["step"] == "loaded"
        await go_on()
        # 1. A's press held: its verb on A, gone on B, no answer, *by you, on another page* on a tab loaded meanwhile
        got = await next_step()
        assert got["step"].startswith("held_a") and got["met"], got
        assert "gone — refresh" in got["B"]["text"], got["B"]["text"]
        assert ELSEWHERE in got["C"] and ELSEWHERE not in got["A"]["text"], (got["A"]["text"], got["C"])
        await home.reached()
        home.open()
        await go_on()
        # 2. the write failed: the same line on both, B by the first's operation's end, never a load or a press
        got = await next_step()
        assert got["met"], got
        a, b = got["A"], got["B"]
        why = FAILED.removeprefix("Not decided: ")  # the home's own words, the refused line's prefix the page's
        assert a["line"].startswith(f"Not sent: Go. {why[0].upper()}{why[1:]}") and b["line"].startswith(FAILED), (
            a["line"],
            b["line"],
        )
        assert a["loads"] == b["loads"] == 1
        home.hold_again()  # the next write held, and going through
        await go_on()
        # 3. B's press held: no answer on A, *by you, on another page* on a tab loaded meanwhile, no line anywhere
        got = await next_step()
        assert got["step"] == "held_b" and got["met"], got
        assert ELSEWHERE in got["C"] and ELSEWHERE not in got["B"]["text"], (got["B"]["text"], got["C"])
        await home.reached()
        home.open()
        await go_on()
        # 4. it landed: the two end the same — decided on B, nothing to answer and no line on either
        got = await next_step()
        assert got["step"] == "done" and got["met"], got
        assert got["A"]["loads"] == got["B"]["loads"] == 1
        assert got["errors"] == []
        await go_on()
        assert await asyncio.wait_for(proc.wait(), 60) == 0
    finally:
        home.open()
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        server.should_exit = True
        await asyncio.to_thread(thread.join, 10)
