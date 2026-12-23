"""TD-3364 (TD-3348's build), design §4.5 *Responsiveness* rule 4 *One read answers a burst of moves*: the Queue's and a
card's page's reads go through one gate, `AO.readGate`, and (TD-3482, *Unasked reads are spaced*) a read nobody asked
for is held 5 s from the gate's making and from the last read's end, save a move inside the page's own press. The page's
script run as itself under node, with a fake clock and a `send` whose reads end when the test says so."""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.unit

APP = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui" / "static" / "app.js"
JS = APP.read_text(encoding="utf-8")

PROBE = r"""
const fs = require("fs");
const noop = () => {};
let now = 1000000, timers = [];
Date.now = () => now;
const realImmediate = setImmediate;
const settle = () => new Promise((res) => realImmediate(res));
global.setTimeout = (f, ms) => { const t = { f, at: now + (ms || 0) }; timers.push(t); return t; };
global.clearTimeout = (t) => { timers = timers.filter((x) => x !== t); };
global.setInterval = noop;
const advance = async (ms) => {
  const end = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    if (!timers[0] || timers[0].at > end) break;
    const t = timers.shift(); now = t.at; t.f(); await settle();
  }
  now = end; await settle();
};
let store = {};
global.sessionStorage = {
  getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); },
};
global.localStorage = { getItem: () => null, setItem: noop };
const el = () => ({ dataset: {}, style: {}, classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  addEventListener: noop, querySelector: () => null, querySelectorAll: () => [], setAttribute: noop, appendChild: noop });
global.document = { cookie: "", documentElement: el(), body: el(), addEventListener: noop, createElement: el,
  querySelector: () => null, querySelectorAll: () => [] };
global.window = {};
global.matchMedia = () => ({ matches: false });
global.location = { pathname: "/queue", protocol: "http:", host: "x", search: "" };
let opsAnswer = { started: "S1", ops: [] };
global.fetch = async () => ({ ok: true, json: async () => opsAnswer });
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
AO.toast = noop;
// a gate whose reads are kept in `sent`, each ended by `end()`; what a read was drawn as is its ask when it ends
const made = (o) => {
  const sent = [], drawn = [];
  const gate = AO.readGate({ ...o, send: (ask) => new Promise((res) => sent.push(() => {
    drawn.push([ask.whole, ask.anchor]); res();
  })) });
  return { gate, sent, drawn, end: async () => { sent[sent.length - 1](); await settle(); } };
};
const out = {};
(async () => {
  let g = made();
  await advance(5000);
  g.gate.moved(); await advance(900); g.gate.moved(); await advance(500);
  out.burst_waits = g.sent.length;
  await advance(200); out.burst = g.sent.length;
  await g.end(); await advance(9000); out.burst_after = g.sent.length;

  g = made();
  g.gate.ask(); g.gate.moved(); g.gate.moved(); await advance(9000);
  out.move_during = g.sent.length;
  await g.end(); await advance(4999); out.move_held = g.sent.length;
  await advance(1); out.move_after = g.sent.length;
  await g.end(); await advance(9000); out.move_done = g.sent.length;

  g = made();
  g.gate.ask(); g.gate.ask(); g.gate.ask();
  out.ask_during = g.sent.length;
  await g.end(); out.ask_after = g.sent.length;
  await g.end(); out.ask_done = g.sent.length;

  g = made();
  g.gate.ask(); g.gate.ask({ whole: true, anchor: "A" }); g.gate.ask();
  await g.end(); await g.end(); out.whole_next = g.drawn;

  g = made();
  g.gate.ask({ whole: true, anchor: "A" }); g.gate.ask({ whole: true, anchor: "B" });
  g.gate.held(); await g.end(); await g.end();
  g.gate.ask({ whole: true, anchor: "C" }); await g.end();
  out.held = g.drawn;

  g = made();
  g.gate.ask({ whole: false, returned: true }); g.gate.ask({ whole: true, anchor: "A", returned: true });
  await g.end(); out.returned = { sent: g.sent.length, drawn: g.drawn };
  g = made();
  g.gate.ask(); g.gate.ask({ returned: true }); g.gate.ask({ whole: true, anchor: "A", returned: true });
  await g.end(); await g.end(); out.returned_waiting = { sent: g.sent.length, drawn: g.drawn };
  g = made();
  g.gate.ask({ returned: true }); g.gate.hidden(); g.gate.ask({ returned: true });
  await g.end(); await g.end(); out.hidden_between = g.sent.length;

  let dragging = true;
  g = made({ blocked: () => dragging });
  g.gate.ask(); out.dragged = g.sent.length;
  dragging = false; g.gate.go(); out.dropped = g.sent.length;

  // a read that fails lets the next one go, and `ask` answers at its own read's end
  let n = 0, ended = 0;
  const gate = AO.readGate({ send: () => { n++; throw new Error("no"); } });
  gate.ask().then(() => ended++); await settle(); gate.ask().then(() => ended++); await settle();
  out.failed = [n, ended];
  // ---- TD-3482: unasked reads spaced ----
  // a gate that ends each read at once, its sends timed from its making
  const timed = (road) => {
    const at = [], t0 = now;
    const gate = AO.readGate({ send: () => { at.push(now - t0); } });
    return { gate, at, t0, road: () => gate[road]() };
  };
  for (const road of ["moved", "poll"]) {
    g = timed(road);
    for (let i = 0; i < 10; i++) { g.road(); await advance(i < 9 ? 1000 : 999); }
    out[`${road}_first_ten`] = g.at.slice();
    g = timed(road);
    await advance(20000); g.gate.ask(); await settle(); await advance(100); g.road(); await advance(20000);
    out[`${road}_after_end`] = g.at;
  }

  // inside the page's own press: the wait alone, from the answer and at the end of a read that is out
  store = {};
  g = timed("moved");
  AO.pressKeep("3");
  g.road(); await advance(2000); out.press = g.at.slice();
  await advance(9000); g.road(); await advance(20000); out.press_past = g.at.slice();
  g = made();
  AO.pressKeep("4");
  g.gate.ask(); g.gate.moved(); await advance(100); out.press_out = g.sent.length;
  await g.end(); out.press_out_end = g.sent.length;
  // …a spaced read already waiting is brought forward by a move inside a press
  store = {};
  g = timed("moved");
  g.road(); await advance(1000); AO.pressKeep("5"); g.road(); await advance(9000); out.press_forward = g.at;

  // a press answered *running*, its operation ending 9 s after the answer
  const running = async () => {
    store = {};
    const h = timed("moved");
    await advance(20000);
    AO.pressKeep("7");
    opsAnswer = { started: "S1", ops: [{ id: "op-1", state: "running" }] };  // the poll beneath the stream
    const done = AO.opWait("op-1", "S1", "m1").then(() => h.gate.ask());
    await advance(9000);
    AO.opHeard({ id: "op-1", state: "done", result: {} }); await done; await settle();
    h.end = now - h.t0;
    return h;
  };
  g = await running();
  await advance(3000);
  out.op_press_sent = AO.withPress(new URLSearchParams()).toString();
  g.road(); await advance(2000);
  out.op_near = g.at.map((t) => t - g.end);
  g = await running();
  await advance(11000); g.gate.ask(); await settle(); await advance(100); g.road(); await advance(6000);
  out.op_far = g.at.map((t) => t - g.end);
  // …failed, it opens the window too
  store = {};
  const failed = AO.opWait("op-2", "S1", "m2").catch(() => {});
  AO.opHeard({ id: "op-2", state: "failed", error: "no" }); await failed;
  out.op_failed = AO.pressNear();

  // a load finds one of the tab's operations ended, or unknown to the home: the window opens from that load
  for (const [name, ops] of [["ended", [{ id: "op-3", state: "done", result: {} }]], ["unknown", []]]) {
    store = { "ao.ops": JSON.stringify({ "op-3": { started: "S1", msg: "" } }) };
    opsAnswer = { started: "S1", ops };
    await advance(20000);
    g = timed("moved");
    await AO.opsResume();
    g.road(); await advance(9000);
    out[`load_${name}`] = g.at;
  }

  // an ask is sent at once, and an unasked read waiting joins it
  store = {};
  g = timed("moved");
  g.road(); await advance(100); g.gate.ask(); await settle(); await advance(20000);
  out.ask_joins = g.at;
  g = made();
  g.gate.ask(); g.gate.moved(); g.gate.ask(); await g.end(); await g.end(); await advance(20000);
  out.ask_joins_owed = g.sent.length;

  // a drag holds a due unasked read to its end, and a move meanwhile joins it
  dragging = true;
  g = made({ blocked: () => dragging });
  g.gate.moved(); await advance(6000); g.gate.moved(); await advance(6000); out.drag_held = g.sent.length;
  dragging = false; g.gate.go(); await g.end(); await advance(20000); out.drag_done = g.sent.length;
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def got(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the gate is JavaScript, and nothing else runs it")
    probe = tmp_path_factory.mktemp("gate") / "gate.js"
    probe.write_text(PROBE)
    run = subprocess.run([node, str(probe), str(APP)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_two_moves_within_a_second_send_one_read(got):
    assert (got["burst_waits"], got["burst"], got["burst_after"]) == (0, 1, 1)


def test_a_move_while_a_read_is_out_sends_exactly_one_more_when_it_ends(got):
    assert (got["move_during"], got["move_held"], got["move_after"], got["move_done"]) == (1, 1, 2, 2)


def test_an_explicit_read_during_a_read_is_sent_once_after_it(got):
    assert (got["ask_during"], got["ask_after"], got["ask_done"]) == (1, 2, 2)


def test_a_whole_ask_during_a_patched_read_leaves_that_one_patched(got):
    assert got["whole_next"] == [[False, None], [True, "A"]]


def test_a_hold_makes_the_reads_already_asked_patches_and_leaves_a_later_one_whole(got):
    assert got["held"] == [[False, None], [False, None], [True, "C"]]


def test_one_return_is_one_read(got):
    assert got["returned"] == {"sent": 1, "drawn": [[True, "A"]]}
    assert got["returned_waiting"] == {"sent": 2, "drawn": [[False, None], [True, "A"]]}
    assert got["hidden_between"] == 2


def test_a_read_due_during_a_drag_is_sent_when_the_drag_ends(got):
    assert (got["dragged"], got["dropped"]) == (0, 1)


def test_a_read_that_fails_holds_back_no_later_one(got):
    assert got["failed"] == [2, 2]


@pytest.mark.parametrize("road", ["moved", "poll"])
def test_the_ten_seconds_after_a_load_hold_one_unasked_read(got, road):
    assert got[f"{road}_first_ten"] == [5000]


@pytest.mark.parametrize("road", ["moved", "poll"])
def test_an_unasked_read_just_after_a_read_waits_five_seconds_from_its_end(got, road):
    assert got[f"{road}_after_end"] == [20000, 25000]


def test_a_move_inside_the_pages_own_press_waits_its_wait_alone(got):
    assert got["press"] == [1500]
    assert got["press_past"] == [1500, 12500]  # the press's age past: spaced again (11000 + its wait, 5 s from 1500 done)
    assert (got["press_out"], got["press_out_end"]) == (1, 2)
    assert got["press_forward"] == [2500]


def test_an_operations_end_opens_the_press_window_again(got):
    assert got["op_press_sent"] == ""  # the press's own age is past: no `press=`
    assert got["op_near"][-2:] == [0, 4500]  # the end's own re-read, then the move 3 s later, 1.5 s behind it
    assert got["op_far"][-2:] == [11000, 16000]  # 11 s after the end: spaced
    assert got["op_failed"] is True


@pytest.mark.parametrize("name", ["ended", "unknown"])
def test_a_load_that_finds_an_operation_over_opens_the_window(got, name):
    assert got[f"load_{name}"][-1] == 1500


def test_an_asked_read_is_sent_at_once_and_the_waiting_unasked_one_joins_it(got):
    assert got["ask_joins"] == [100]
    assert got["ask_joins_owed"] == 2


def test_a_drag_holds_a_due_unasked_read_and_the_moves_join_it(got):
    assert (got["drag_held"], got["drag_done"]) == (0, 1)


def test_both_pages_give_the_top_bars_tick_and_their_own_poll_the_unasked_road():
    assert "if (AO.pollInboxPage) AO.pollInboxPage(); else if (AO.refreshInboxPage)" in JS
    for start in ("  AO.cardPage = function", "  AO.queue = function"):
        body = JS[JS.index(start) :]
        body = body[: body.index("\n  };\n")]
        assert "AO.pollInboxPage = () => gate.poll();" in body
        assert "if (!streamsUp) gate.poll(); }, 30000)" in body
        assert "AO.refreshInboxPage = " in body  # a press's re-read stays asked
