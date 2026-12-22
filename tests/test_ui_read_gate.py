"""TD-3364 (TD-3348's build), design §4.5 *Responsiveness* rule 4 *One read answers a burst of moves*: the Queue's and a
card's page's reads go through one gate, `AO.readGate`. Under node, with a fake clock and a `send` whose reads end when
the test says so."""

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
const AO = {};
let now = 0, timers = [];
const setTimeout = (f, ms) => { const t = { f, at: now + (ms || 0) }; timers.push(t); return t; };
const settle = () => new Promise((res) => setImmediate(res));
const advance = async (ms) => {
  const end = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    if (!timers[0] || timers[0].at > end) break;
    const t = timers.shift(); now = t.at; t.f(); await settle();
  }
  now = end; await settle();
};
/*GATE*/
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
  g.gate.moved(); await advance(900); g.gate.moved(); await advance(500);
  out.burst_waits = g.sent.length;
  await advance(200); out.burst = g.sent.length;
  await g.end(); await advance(9000); out.burst_after = g.sent.length;

  g = made();
  g.gate.ask(); g.gate.moved(); g.gate.moved(); await advance(9000);
  out.move_during = g.sent.length;
  await g.end(); out.move_after = g.sent.length;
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
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def got(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the gate is JavaScript, and nothing else runs it")
    gate = JS[JS.index("  AO.readGate = function") :]
    gate = gate[: gate.index("\n  };\n") + 5]
    probe = tmp_path_factory.mktemp("gate") / "gate.js"
    probe.write_text(PROBE.replace("/*GATE*/", gate))
    run = subprocess.run([node, str(probe)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_two_moves_within_a_second_send_one_read(got):
    assert (got["burst_waits"], got["burst"], got["burst_after"]) == (0, 1, 1)


def test_a_move_while_a_read_is_out_sends_exactly_one_more_when_it_ends(got):
    assert (got["move_during"], got["move_after"], got["move_done"]) == (1, 2, 2)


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
