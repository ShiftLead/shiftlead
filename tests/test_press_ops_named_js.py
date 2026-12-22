"""TD-3242, design §4.4 *A press is an operation*, §4.5 *How it is known*: the page's half, run as itself under node
against stubs of the page. A running press another page made reads the rows' *by you, on another page* words, this
page's own keeps its words; a press answered *running* is timed to its operation's end (`end_ms`), its answer figure
the frame that drew it under way, and a press answered at once has none; a page that goes before the end sends the
answer alone; an orphaned question's answer is sent as an operation, any other reply is not."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"

PROBE = r"""
const fs = require("fs");
const noop = () => {};
const tick = () => new Promise((r) => setImmediate(r));
function el(props) {
  return Object.assign({
    dataset: {}, style: {}, textContent: "", hidden: false,
    classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
    addEventListener: noop, querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    setAttribute: noop, remove: noop, appendChild: noop, insertBefore: noop,
  }, props || {});
}
const store = {};
global.sessionStorage = {
  getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); },
};
global.localStorage = { getItem: () => null, setItem: noop };
global.setTimeout = () => 0; global.clearTimeout = noop; global.setInterval = noop;
const frames = [];
global.requestAnimationFrame = (f) => { frames.push(f); return frames.length; };
let T = 0;
global.performance = { now: () => T };
const beacons = [];
global.Blob = class { constructor(parts) { this.text = parts.join(""); } };
// node's own `navigator` is a getter: defined over, not assigned
Object.defineProperty(globalThis, "navigator", {
  value: { sendBeacon: (url, b) => { beacons.push(JSON.parse(b.text)); return true; } }, configurable: true,
});
const listeners = {};
const document = {
  documentElement: el(), body: el(), addEventListener: noop, removeEventListener: noop, createElement: () => el(),
  querySelector: () => null, querySelectorAll: () => [], visibilityState: "visible",
};
global.window = { addEventListener: (t, f) => { listeners[t] = f; } }; global.document = document;
global.matchMedia = () => ({ matches: false });
global.location = { pathname: "/inbox", protocol: "http:", host: "x", search: "" };
global.CSS = { escape: (s) => s };
global.Event = class { constructor(t) { this.type = t; } };
let answer = {};
const posted = [];
global.fetch = async (url, init) => {
  const body = init && init.body ? JSON.parse(init.body) : null;
  posted.push({ path: String(url), body });
  return { ok: true, json: async () => (answer.state === "running" ? { ...answer, op: body.op } : answer) };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
AO.toast = noop;
const flush = () => { while (frames.length) frames.shift()(); };
async function run() {
  const out = {};
  // another page's running press reads the rows' words; this page's own keeps its words
  AO.opMineAdd("op-mine");
  const by = "deciding — by you, on another page", was = "answered — applying";
  const other = el({ dataset: { opby: "op-else", opother: by }, textContent: was });
  const mine = el({ dataset: { opby: "op-mine", opother: by }, textContent: was });
  AO.drawOpBy({ querySelectorAll: (sel) => (sel === "[data-opby]" ? [other, mine] : []) });
  out.drawn = { other: other.textContent, mine: mine.textContent };
  // a press answered *running*: marked at 5, answered (under way) at 40, its operation ended and drawn at 300
  const clock = AO.pressClock();
  T = 0; AO.pressSent(clock, "board_decide");
  T = 5; flush();
  answer = { state: "running", started: "S1" };
  const p = AO.act("person", "board", { action: "decide" }, { was: "", msg: "m1", clock });
  await tick(); await tick();
  T = 40; flush();
  const id = posted[posted.length - 1].body.op;
  out.before_end = beacons.length;
  T = 250; AO.opHeard({ id, state: "done", result: { decided: "Go" } });
  await p;
  AO.pressDrawn(clock);
  T = 300; flush();
  out.running = beacons.slice();
  // a press answered at once: no third figure
  beacons.length = 0;
  const c2 = AO.pressClock();
  T = 1000; AO.pressSent(c2, "board_done");
  T = 1010; flush();
  answer = { ok: true };
  await AO.act("person", "board", { action: "done" }, { was: "", msg: "m2", clock: c2 });
  T = 1060; AO.pressDrawn(c2); flush();
  out.at_once = beacons.slice();
  // a page that goes before the operation's end sends its answer alone
  beacons.length = 0;
  const c3 = AO.pressClock();
  T = 2000; AO.pressSent(c3, "ledger");
  answer = { state: "running", started: "S1" };
  AO.act("person", "ledger", { id: "TD-1" }, { was: "", msg: "m3", clock: c3 });
  await tick(); await tick();
  T = 2030; flush();
  listeners.pagehide();
  out.gone = beacons.slice();
  // an orphaned question's answer is sent as an operation; another reply is not
  answer = { ok: true, id: "m-r" };
  await AO.act("person", "reply", { reply_to: "m-o", text: "this" }, { was: "sig-o", msg: "m-o", orphan: true });
  const sentOrphan = posted[posted.length - 1].body;
  await AO.act("person", "reply", { reply_to: "m-p", text: "this" }, { was: "sig-p", msg: "m-p" });
  const sentPlain = posted[posted.length - 1].body;
  await AO.act("person", "gowithit", { msg: "m-s" }, { was: "", msg: "m-s", orphan: true });
  const sentGo = posted[posted.length - 1].body;
  out.orphan = { op: !!sentOrphan.op, wait: sentOrphan.wait, was: sentOrphan.was };
  out.plain = { op: !!sentPlain.op };
  out.go = { op: !!sentGo.op, path: posted[posted.length - 1].path };
  console.log(JSON.stringify(out));
}
run().catch((e) => { console.error(e); process.exit(1); });
"""


def _run(tmp_path: Path) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page's half is JavaScript, and nothing else runs it")
    script = tmp_path / "press_named_probe.js"
    script.write_text(PROBE)
    out = subprocess.run([node, str(script), str(APP)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.unit
def test_the_page_names_anothers_press_and_times_one_to_its_end(tmp_path):
    got = _run(tmp_path)
    assert got["drawn"] == {"other": "deciding — by you, on another page", "mine": "answered — applying"}
    # answered *running*: nothing sent until the operation ends; then one figure, its answer the frame under way
    assert got["before_end"] == 0
    (fig,) = got["running"]
    assert fig["control"] == "board_decide" and fig["ok"] is True and fig["page"] == "/inbox"
    assert (fig["mark_ms"], fig["answer_ms"], fig["end_ms"]) == (5, 40, 300)
    (fig,) = got["at_once"]
    assert (fig["mark_ms"], fig["answer_ms"], fig["end_ms"]) == (10, 60, None)
    (fig,) = got["gone"]
    assert fig["control"] == "ledger" and fig["answer_ms"] == 30 and fig["end_ms"] is None
    assert got["orphan"] == {"op": True, "wait": 0.15, "was": "sig-o"}
    assert got["plain"] == {"op": False}
    assert got["go"] == {"op": True, "path": "/api/person/gowithit"}
