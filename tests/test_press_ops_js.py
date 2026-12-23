"""TD-3193, design §4.4 *A press is an operation*: the page's half (`act`, `AO.opWait`, `AO.opHeard`, the poll beneath
the stream, `AO.opsResume`, `AO.restoreRowErrs` with the line the home holds), run as itself under node against stubs
of the page. A press answered *running* ends by its `op` event, a failed one rejecting with its operation's id; a poll
that finds the home restarted ends it with the restart's words, and so does a load that asks after it; the page's own
copy of a refusal gives way to the rows' line of that operation alone, never to an earlier one's."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shiftlead.ui import rows
from shiftlead.ui.app import _unpack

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
const timers = [];
global.setTimeout = (f) => { timers.push(f); return timers.length; };
global.clearTimeout = noop; global.setInterval = noop;
const rows = {};
const document = {
  cookie: "",
  documentElement: el(), body: el(), addEventListener: noop, createElement: () => el(),
  querySelector: (sel) => { const m = /data-msg="([^"]*)"/.exec(sel); return m ? rows[m[1]] || null : null; },
  querySelectorAll: () => [],
};
global.window = {}; global.document = document;
global.matchMedia = () => ({ matches: false });
global.location = { pathname: "/queue", protocol: "http:", host: "x", search: "" };
global.CSS = { escape: (s) => s };
global.Event = class { constructor(t) { this.type = t; } };
let answer = {}, opsAnswer = { started: "S1", ops: [] };
const posted = [];
global.fetch = async (url, init) => {
  const path = String(url).split("?")[0];
  if (path === "/api/ops") return { ok: true, json: async () => opsAnswer };
  const body = init && init.body ? JSON.parse(init.body) : null;
  posted.push({ path, body });
  // the home answers *running* with the page's own id
  return { ok: true, json: async () => (answer.state === "running" ? { ...answer, op: body.op } : answer) };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
AO.toast = noop;
const settle = async (p) => {
  try { return { ok: true, v: await p }; }
  catch (e) { return { ok: false, msg: e.message, status: e.status, op: e.op }; }
};
function row(msg, held) {
  const er = el({ dataset: held ? { ...held } : {}, hidden: !held });
  const q = (s) => (s === ".rowerr" ? er : s === ".rowerr[data-op]" && held ? er : null);
  const r = el({ dataset: { msg }, querySelector: q });
  er.closest = () => r;
  rows[msg] = r;
  return { r, er };
}
function root(list) {
  const all = (sel) => (sel === ".mailrow[data-msg] .rowerr" ? list.map((x) => x.er)
    : sel === ".mailrow[data-msg]" ? list.map((x) => x.r) : []);
  return { querySelectorAll: all };
}
async function run() {
  const out = {};
  // a press answered *running*, ended by its failed operation's event
  answer = { state: "running", started: "S1" };
  const p1b = settle(AO.act("person", "board", { action: "decide" }, { was: "sig-a", msg: "m1" }));
  await tick(); await tick();
  const sent = posted[posted.length - 1].body, id2 = sent.op;
  out.sent = { wait: sent.wait, was: sent.was, has_op: !!sent.op, mine: AO.opMine(sent.op) };
  out.kept = JSON.parse(store["ao.ops"] || "{}");
  AO.opHeard({ id: id2, state: "running" });
  AO.opHeard({ id: id2, state: "failed", error: "the line moved", sent: false });
  out.failed = await p1b;
  out.failed.id = id2;
  out.kept_after = Object.keys(JSON.parse(store["ao.ops"] || "{}"));
  // done by its event: the call's result
  const p2 = settle(AO.act("person", "ledger", { id: "TD-1" }, { was: "", msg: "m2" }));
  await tick(); await tick();
  const counts2 = { n: { "/r/é": 7 }, rev: 3, rank: null };
  AO.opHeard({ id: posted[posted.length - 1].body.op, state: "done", result: { decided: "x" }, counts: counts2 });
  out.done = await p2;
  out.cookie = document.cookie;  // the end's counts, written as the re-read's `rows_at` (TD-3255)
  // a second end that moved nothing (refused on origin) leaves the first's counts standing
  const p2b = settle(AO.act("person", "ledger", { id: "TD-2" }, { was: "", msg: "m2b" }));
  await tick(); await tick();
  AO.opHeard({ id: posted[posted.length - 1].body.op, state: "failed", error: "moved", sent: false,
    counts: { n: {}, rev: null, rank: null } });
  await p2b;
  out.cookie_empty = document.cookie;
  // a third on another repo, with an older rev: merged, the later of each count
  const p2c = settle(AO.act("person", "ledger", { id: "TD-3" }, { was: "", msg: "m2c" }));
  await tick(); await tick();
  AO.opHeard({ id: posted[posted.length - 1].body.op, state: "done", result: {},
    counts: { n: { "/r/b": 4, "/r/é": 5 }, rev: 2, rank: 9 } });
  await p2c;
  out.cookie_merged = document.cookie;
  // the poll beneath the stream: the home restarted, the operation unknown — the restart's words
  const p3 = settle(AO.act("person", "board", {}, { was: "", msg: "m3" }));
  await tick(); await tick();
  opsAnswer = { started: "S2", ops: [] };
  while (timers.length) { await timers.shift()(); await tick(); }
  out.restarted = await p3;
  // a load asks after what this tab waited on: the home restarted, so the row draws the restart's words
  store["ao.ops"] = JSON.stringify({ "op-gone": { started: "S1", msg: "m4" } });
  const r4 = row("m4");
  await AO.opsResume();
  const left = Object.keys(JSON.parse(store["ao.ops"]));
  out.resume = { err: (AO.pressErrs.m4 || {}).words, drawn: r4.er.textContent, kept: left };
  // …and one still running is waited on again
  store["ao.ops"] = JSON.stringify({ "op-run": { started: "S2", msg: "m5" } });
  opsAnswer = { started: "S2", ops: [{ id: "op-run", state: "running" }] };
  await AO.opsResume();
  out.rewait = Object.keys(JSON.parse(store["ao.ops"]));
  AO.opHeard({ id: "op-run", state: "done", result: {} });
  await tick();
  out.rewait_after = Object.keys(JSON.parse(store["ao.ops"]));
  // a load finds an operation it waited on ended while the tab was away: its counts merged in, one re-read
  let rereads = 0;
  AO.refreshInboxPage = () => { rereads += 1; };
  store["ao.ops"] = JSON.stringify({ "op-away": { started: "S2", msg: "m8" } });
  const away = { n: { "/r/b": 6 }, rev: null, rank: null };
  opsAnswer = { started: "S2", ops: [{ id: "op-away", state: "done", result: {}, counts: away }] };
  await AO.opsResume();
  out.away = { cookie: document.cookie, rereads, kept: Object.keys(JSON.parse(store["ao.ops"])) };
  AO.refreshInboxPage = undefined;
  // the held line: the page's copy of op-new stands over a row still carrying op-old's line...
  AO.pressErrs = {};
  AO.pressErrs.m6 = AO.pressErr("not decided: fresh", false, "", "op-new");
  const old = row("m6", { op: "op-old", words: "not decided: old", sent: "", actor: "person" });
  AO.restoreRowErrs(root([old]), {});
  out.older = { kept: !!AO.pressErrs.m6, drawn: old.er.textContent };
  // ...and gives way once the rows carry op-new's, drawn as the rows say with no *by* on the pressing tab
  AO.opMineAdd("op-new");
  const fresh = row("m6", {
    op: "op-new", words: "not decided: fresh", sent: "", changed: "1", answers: "1", actor: "person",
  });
  AO.restoreRowErrs(root([fresh]), {});
  out.match = { kept: !!AO.pressErrs.m6, drawn: fresh.er.textContent };
  // another page's line, with no copy here: *Pressed by you, on another page.*
  const other = row("m7", { op: "op-elsewhere", words: "not done: no", sent: "1", actor: "person" });
  AO.restoreRowErrs(root([other]), {});
  out.other = other.er.textContent;
  // a session's Close is an operation too, its end the call's answer (TD-3195); any other session press is not
  opsAnswer = { started: "S1", ops: [] };
  answer = { state: "running", started: "S1" };
  const c1 = settle(AO.act("ao-r-w", "close", {}, { was: "", msg: "" }));
  await tick(); await tick();
  const closing = posted[posted.length - 1];
  AO.opHeard({ id: closing.body.op, state: "done", result: { id: "ao-r-w", state: "closed" } });
  out.close = { path: closing.path, wait: closing.body.wait, got: await c1 };
  answer = { ok: true };
  await AO.act("ao-r-w", "kill", {}, { was: "", msg: "" });
  out.kill_body = posted[posted.length - 1].body;
  // a start answered *running*: its operation's result names the session, and a failure lands on the form
  const run = { ok: true, op: "op-s", state: "running", started: "S1", name: "td-9", form_on_fail: "/new?name=td-9" };
  const s1 = AO.startedOr(run, { msg: "" });
  AO.opHeard({ id: "op-s", state: "done", result: { id: "ao-r-td-9", name: "td-9" } });
  out.started = await s1;
  const s2 = AO.startedOr({ ...run, op: "op-t" }, { msg: "" });
  AO.opHeard({ id: "op-t", state: "failed", error: "no room & more", sent: false });
  out.unstarted = await s2;
  out.at_once = await AO.startedOr({ ok: false, form: "/new", why: "taken" }, {});
  // the operation no longer kept and the home not restarted: no session to name, so no Focus page to go to
  const s3 = AO.startedOr({ ...run, op: "op-old" }, { msg: "" });
  opsAnswer = { started: "S1", ops: [] };
  while (timers.length) { await timers.shift()(); await tick(); }
  out.lost = await s3;
  // …and **Resume** and **Reopen and push**, run as themselves over the real `act` and `startedOr`
  const js = fs.readFileSync(process.argv[2], "utf8");
  const block = js.slice(js.indexOf('if (action === "resume" || action === "reopen-push") {'),
    js.indexOf("// §4.5a **Have a session do it** on a line naming"));
  const press = new Function("action", "act", "id", "AO", "pressed", "say", "opPress", "location",
    "return (async () => { let moving = false; " + block + " })();");
  const resume = async (action, end) => {
    answer = { ok: true, state: "running", started: "S1", name: "w", form_on_fail: "/new?name=w" };
    opsAnswer = { started: "S1", ops: [] };
    const said = [], loc = { href: "/" };
    const done = settle(press(action, AO.act, "ao-r-w", AO, noop, (t) => said.push(t), { msg: "" }, loc));
    await tick(); await tick();
    const sent = posted[posted.length - 1];
    if (end) AO.opHeard({ id: sent.body.op, ...end });
    else while (timers.length) { await timers.shift()(); await tick(); }
    const got = await done;
    return { path: sent.path, push: sent.body.push, ok: got.ok, said, href: loc.href };
  };
  out.resumed = await resume("resume", { state: "done", result: { id: "ao-r-w", name: "w" } });
  out.unresumed = await resume("reopen-push", { state: "failed", error: "no room", sent: false });
  out.lost_resume = await resume("resume", null);
  console.log(JSON.stringify(out));
}
run().catch((e) => { console.error(e); process.exit(1); });
"""


def _run(tmp_path: Path) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page's half is JavaScript, and nothing else runs it")
    script = tmp_path / "press_ops_probe.js"
    script.write_text(PROBE)
    out = subprocess.run([node, str(script), str(APP)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.unit
def test_the_page_waits_on_its_operation_and_draws_the_homes_line(tmp_path):
    got = _run(tmp_path)
    # a press is sent as an operation: the page's id, its wait and the row's signature
    assert got["sent"] == {"wait": 0.15, "was": "sig-a", "has_op": True, "mine": True}
    assert got["failed"]["id"] in got["kept"], "kept in the tab's session storage while it runs"
    # a failed operation's event rejects the press as a refusal (nothing sent: 409), carrying its operation's id
    assert got["failed"]["ok"] is False and got["failed"]["msg"] == "the line moved"
    assert got["failed"]["status"] == 409 and got["failed"]["op"] == got["failed"]["id"]
    assert got["failed"]["id"] not in got["kept_after"]
    assert got["done"] == {"ok": True, "v": {"decided": "x"}}
    # the done end's counts are the page's `rows_at` cookie, packed as the UI packs a press's (TD-3255)
    value, *attrs = got["cookie"].split("; ")
    name, packed = value.split("=", 1)
    assert name == rows.COOKIE and f"max-age={rows.COOKIE_AGE}" in attrs and "path=/" in attrs
    assert rows.said(_unpack(packed)) == {"n": {"/r/é": 7}, "rev": 3, "rank": None}
    # an end that names nothing writes nothing: the first end's counts still stand (the reviewer's case on #6250)
    assert got["cookie_empty"] == got["cookie"]

    def held(cookie: str) -> dict:
        return rows.said(_unpack(cookie.split("; ")[0].split("=", 1)[1]))

    # a later end merges in, the later of each count, as `rows.later` takes two
    want = {"n": {"/r/é": 7, "/r/b": 4}, "rev": 3, "rank": 9}
    assert held(got["cookie_merged"]) == want
    assert want == rows.later(held(got["cookie"]), {"n": {"/r/b": 4, "/r/é": 5}, "rev": 2, "rank": 9})
    # a load that finds its operation ended while away writes its counts and re-reads once
    assert got["away"] == {"cookie": got["away"]["cookie"], "rereads": 1, "kept": []}
    assert held(got["away"]["cookie"]) == {"n": {"/r/é": 7, "/r/b": 6}, "rev": 3, "rank": 9}
    # the poll finds the home restarted with the operation gone: the restart's words, a verdict unknown
    restart = "the home restarted while this was under way — look before you press again"
    assert got["restarted"] == {"ok": False, "msg": restart, "status": 503}
    # a load: the restart's words on the row, the operation let go; a running one waited on again until it ends
    assert got["resume"] == {"err": restart, "drawn": restart, "kept": []}
    assert got["rewait"] == ["op-run"] and got["rewait_after"] == []
    # the page's copy gives way to the rows' line of its own operation alone
    assert got["older"] == {"kept": True, "drawn": "not decided: fresh"}
    assert got["match"]["kept"] is False
    again = "It now reads as above; press again to answer it."
    assert got["match"]["drawn"] == f"Not decided: fresh. Nothing was sent. {again}"
    assert got["other"] == "Not done: no. Pressed by you, on another page."


def test_a_sessions_close_and_start_wait_on_their_operation(tmp_path):
    got = _run(tmp_path)
    assert got["close"]["path"] == "/api/sessions/ao-r-w/close" and got["close"]["wait"] == 0.15
    assert got["close"]["got"] == {"ok": True, "v": {"id": "ao-r-w", "state": "closed"}}
    assert got["kill_body"] == {}, "a control the home does not run as an operation is sent as before"
    assert got["started"]["id"] == "ao-r-td-9" and got["started"]["name"] == "td-9"
    assert got["unstarted"] == {"ok": False, "form": "/new?name=td-9&why=no%20room%20%26%20more",
                                "why": "no room & more"}  # fmt: skip
    assert got["at_once"] == {"ok": False, "form": "/new", "why": "taken"}
    words = "started — the page lost its answer: it is on Sessions"
    assert got["lost"] == {"ok": False, "lost": True, "why": words}
    path = "/api/sessions/ao-r-w/resume"
    assert got["resumed"] == {
        "path": path, "push": False, "ok": True, "href": "/focus/ao-r-w",
        "said": ["resumed — same name, same record, its mail came with it"],
    }  # fmt: skip
    assert got["unresumed"] == {
        "path": path, "push": True, "ok": True, "href": "/new?name=w&why=no%20room",
        "said": ["resume needs the form: no room"],
    }  # fmt: skip
    assert got["lost_resume"] == {"path": path, "push": False, "ok": True, "href": "/", "said": [words]}
