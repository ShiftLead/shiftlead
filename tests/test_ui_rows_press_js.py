"""TD-3262, design §4.5 *A press asks a build; only its own page's re-read waits* and *Two revisions*: the page's
half, run as itself under node. A press's answer keeps its serial (`X-Rows-Press`) for `AO.PRESS_AGE` in the tab's
session storage, a refusal's too; a re-read's query carries it within that age and not after; and a `rows` event
moves a page only when the revision it reads moved since the last event it heard, never on the first."""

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
function el() {
  return { dataset: {}, style: {}, classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
    addEventListener: noop, querySelector: () => null, querySelectorAll: () => [], closest: () => null };
}
const store = {};
global.sessionStorage = {
  getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); },
};
global.localStorage = { getItem: () => null, setItem: noop };
global.setTimeout = noop; global.clearTimeout = noop; global.setInterval = noop;
global.window = {};
global.document = { documentElement: el(), body: el(), addEventListener: noop, createElement: el,
  querySelector: () => null, querySelectorAll: () => [] };
global.matchMedia = () => ({ matches: false });
global.location = { pathname: "/inbox", protocol: "http:", host: "x", search: "" };
global.CSS = { escape: (s) => s };
let serial = "7", ok = true;
global.fetch = async () => ({ ok, status: ok ? 200 : 409, statusText: "no",
  headers: { get: (k) => (k === "X-Rows-Press" ? serial : null) },
  json: async () => (ok ? { ok: true } : { detail: "no" }) });
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
(async () => {
  const out = {};
  await AO.act("s-1", "kill", {});
  out.kept = AO.pressNow();
  out.query = String(AO.withPress(new URLSearchParams("part=1")));
  out.later = AO.pressNow(Date.now() + AO.PRESS_AGE + 1);
  serial = "9"; ok = false;
  try { await AO.act("s-1", "kill", {}); } catch (e) { out.refused = e.message; }
  out.afterRefusal = AO.pressNow();
  const moved = AO.rowsMoved("inbox");
  out.moves = [
    moved({ event: "rows", rev: 1, inbox: 1 }), moved({ event: "rows", rev: 2, inbox: 1 }),
    moved({ event: "rows", rev: 2, inbox: 2 }), moved({ event: "counts", inbox: 3 }),
  ];
  // from a drawn revision (the message page's `data-inbox-rev`): the join's first event moves it where it passed it
  const past = AO.rowsMoved("inbox", 4), same = AO.rowsMoved("inbox", 5), none = AO.rowsMoved("inbox", NaN);
  out.drawn = [past({ event: "rows", rev: 1, inbox: 5 }), same({ event: "rows", rev: 1, inbox: 5 }),
    none({ event: "rows", rev: 1, inbox: 5 })];
  console.log(JSON.stringify(out));
})();
"""


def test_a_press_keeps_its_serial_and_a_rows_event_moves_on_its_own_revision(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page's half is JavaScript, and nothing else runs it")
    script = tmp_path / "probe.js"
    script.write_text(PROBE)
    run = subprocess.run([node, str(script), str(APP)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["kept"] == 7 and got["query"] == "part=1&press=7" and got["later"] == 0
    assert got["refused"] == "no" and got["afterRefusal"] == 9  # a refusal's serial too: its re-read puts the row back
    assert got["moves"] == [False, False, True, False]
    assert got["drawn"] == [True, False, False]
