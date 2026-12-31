"""TD-3329 (design §4.5 *Browser mechanics*, *The Queue and a card's page take it too*): the Queue and a card's
page open `/events?light=1`, since they read only `rows`, `counts`, `usage` and `op` from their stream, and
each still reads its lists again on a `rows` move and on a `counts` move, and draws the counts.

Under node, with a fake clock, a fake socket and a fake `document` that dispatches: app.js is evaluated, each
page's stream block (from its `AO.rowsMoved` to its `ao:counts` listener) is run with the real
`connectEvents` and the real `AO.readGate` (TD-3364), and frames are said on the socket it opened."""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.unit

APP = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui" / "static" / "app.js"
JS = APP.read_text(encoding="utf-8")
END = "rev = r === undefined ? rev : r;\n    });"


def _block(start: str, stop: str) -> str:
    """The page's stream block: from its rows' handler to its counts listener's end."""
    page = JS[JS.index(start) :]
    page = page[: page.index(stop)]
    rows = page.index("const drawnRev =" if "const drawnRev =" in page else "const onRows = AO.rowsMoved(")
    drawn = "const lists = { dataset: {} }, box = null, $ = () => lists;\n"  # a page drawn with no `data-rev`
    return drawn + page[rows : page.index(END, rows) + len(END)]


BLOCKS = {
    "queue": _block("AO.queue = function", "AO.REPO_WINDOWS"),
    "card": _block("AO.cardPage = function", "AO.briefs = function"),
}
# the same pages drawn at a `rev` a build has passed by the time their stream joins (`data-rev`, TD-4704)
BEHIND = {f"{k}_behind": v.replace("dataset: {} }", 'dataset: { rev: "0" } }') for k, v in BLOCKS.items()}
BLOCKS |= BEHIND

PROBE = r"""
const fs = require("fs");
const SRC = fs.readFileSync(process.argv[2], "utf8");
const BLOCKS = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const noop = () => {};
let now = 1e9, timers = [];
Date.now = () => now;
const advance = async (ms) => {
  const end = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    const t = timers[0];
    if (!t || t.at > end) break;
    timers.shift(); now = t.at; t.f();
  }
  now = end;
  await new Promise((res) => setImmediate(res));  // a read's end is a promise's
};
global.setTimeout = (f, ms) => { const t = { f, at: now + (ms || 0) }; timers.push(t); return t; };
global.clearTimeout = (t) => { timers = timers.filter((x) => x !== t); };
Date.now = () => now;  // the gate spaces its unasked reads by the clock (TD-3482)
global.setInterval = noop;
global.sessionStorage = { getItem: () => null, setItem: noop, removeItem: noop };
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
global.CustomEvent = class { constructor(type, o) { this.type = type; this.detail = o && o.detail; } };
let sockets = [];
global.WebSocket = class {
  constructor(url) { this.url = url; this.readyState = 0; sockets.push(this); }
  send() {}
  close() { this.readyState = 3; }
};
const el = () => ({ dataset: {}, style: {}, classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  appendChild: noop, querySelector: () => null, querySelectorAll: () => [], contains: () => false,
  addEventListener: noop });
let listeners = {};
global.window = { addEventListener: noop };
global.document = { documentElement: el(), body: el(), createElement: () => el(), querySelector: () => null,
  querySelectorAll: () => [], visibilityState: "visible", currentScript: { src: "/static/app.js?v=abc123" },
  addEventListener: (t, f) => { (listeners[t] = listeners[t] || []).push(f); },
  dispatchEvent: (e) => { (listeners[e.type] || []).forEach((f) => f(e)); } };
global.location = { pathname: "/queue", protocol: "http:", host: "x", href: "http://x/queue", reload: noop };
eval(SRC);
const AO = window.AO;
AO.toast = noop;
const drawn = [];
const draw = AO.drawCounts;
AO.drawCounts = (got) => { drawn.push(got.rev); return draw(got); };
const out = {};
(async () => {
for (const [name, block] of Object.entries(BLOCKS)) {
  sockets = []; timers = []; listeners = {}; drawn.length = 0;
  let rereads = 0;
  const gate = AO.readGate({ send: () => { rereads++; } });
  new Function("connectEvents", "gate", "document", "AO", block)(AO.connectEvents, gate, document, AO);
  const s = sockets[sockets.length - 1];
  s.readyState = 1;
  const say = (ev) => s.onmessage({ data: JSON.stringify(ev) });
  const r = { url: s.url };
  say({ event: "rows", rev: 1 }); await advance(5000);
  r.first_rows = rereads;  // the stream's first `rows` is the page's own reading, read again by nobody
  say({ event: "rows", rev: 1 }); await advance(5000);
  r.same_rows = rereads;
  say({ event: "session", id: "s1", state: "working" }); await advance(5000);
  r.after_session = rereads;
  say({ event: "counts", rev: 7, needs: 2, queue_n: 1 }); await advance(5000);
  r.first_counts = rereads;
  // one change moves both: the counts come inside the wait the rows started
  say({ event: "rows", rev: 2 }); await advance(1000);
  r.rows_soon = rereads;
  say({ event: "counts", rev: 8, needs: 3, queue_n: 1 }); await advance(1000);
  r.both_moved = rereads;
  await advance(5000);
  r.later = rereads;
  say({ event: "counts", rev: 9, needs: 4, queue_n: 1 }); await advance(1600);
  r.counts_moved = rereads;
  r.drawn = drawn.slice();
  out[name] = r;
}
console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    d = tmp_path_factory.mktemp("light")
    (d / "probe.js").write_text(PROBE)
    (d / "blocks.json").write_text(json.dumps(BLOCKS))
    run = subprocess.run(
        [node, str(d / "probe.js"), str(APP), str(d / "blocks.json")], capture_output=True, text=True, timeout=30
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.parametrize("page", ["queue", "card"])
def test_the_queue_and_a_cards_page_open_the_light_stream(probe, page):
    assert probe[page]["url"].startswith("ws://x/events?light=1&"), probe[page]["url"]


@pytest.mark.parametrize("page", ["queue", "card"])
def test_each_reads_again_on_a_rows_move_and_draws_the_counts(probe, page):
    got = probe[page]
    assert (got["first_rows"], got["same_rows"], got["after_session"], got["first_counts"]) == (0, 0, 0, 0)
    # the counts are drawn as they come; a `rows` and a `counts` move inside one wait of 1.5 s are one read (TD-3364)
    assert got["drawn"] == [7, 8, 9]
    assert (got["rows_soon"], got["both_moved"], got["later"], got["counts_moved"]) == (0, 1, 1, 2)


@pytest.mark.parametrize("page", ["queue", "card"])
def test_a_page_drawn_behind_reads_again_on_the_streams_first_event(probe, page):
    assert probe[f"{page}_behind"]["first_rows"] == 1
