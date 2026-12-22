"""Pop out (design §4.5 screen 2 *Pop out*, §4.5a **Pop out** / **Focus** / **title**, TD-046): a
session's Focus in its own browser window, for the OS window switcher. The window's mechanics are
the browser's, so what is pinned here is what the page decides: the chromeless render, the controls
that open it, the title a switcher shows, and the JavaScript rules run as themselves under node."""

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from conftest import scratch_dir
from fastapi.testclient import TestClient

UI = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui"

BASE = {
    "id": "ao-x-9", "name": "w", "kind": "agent", "adapter": "claude-code", "dir": "/tmp",
    "state": "idle", "since": "2026-09-23T16:00:00Z", "confidence": "hook", "pane": True, "tail": ["…"],
    "created": "2026-09-23T15:00:00Z", "seen_at": "2026-09-23T16:00:01Z",
}  # fmt: skip


def _focus(monkeypatch, tmp_path, popped, **rec):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import templates, view

    v = view({**BASE, "dir": str(tmp_path), **rec})
    return templates.get_template("focus.html").render(
        s={**v, "grants_all": [], "ready": []}, host="h", active="Sessions", popped=popped
    )


@pytest.mark.unit
def test_a_popped_out_focus_is_the_session_and_nothing_else(tmp_path, monkeypatch):
    """`?window=1` drops the top bar and the Org link and keeps everything Focus carries — the
    composer, the acts, the side panels: *a window that cannot answer a permission or wrap up is a
    worse Focus, not a lighter one*. A Focus in a tab keeps its chrome and offers Pop out."""
    tab = _focus(monkeypatch, tmp_path, False)
    assert 'class="topbar"' in tab and "← Sessions" in tab and 'data-act="popout"' in tab
    assert "AO.focus(" in tab and ", false);" in tab
    win = _focus(monkeypatch, tmp_path, True)
    assert 'class="topbar"' not in win and "← Sessions" not in win and 'data-act="popout"' not in win
    assert '<body data-host="h" class="popped">' in win and ", true);" in win
    for kept in (
        'id="composer"',
        'data-act="wrapup"',
        'data-act="kill"',
        'id="checks"',
        'id="inboxcard"',
        'id="mailbox"',
    ):
        assert kept in win, kept


@pytest.mark.unit
def test_every_focus_is_titled_by_its_name_and_state(tmp_path, monkeypatch):
    """§4.5a **title**: `<name> · <state>`, `▲ ` in front while it needs you — popped out or not,
    since the tab's title is what a switcher shows too. The page keeps it current (`AO.focusTitle`)."""
    assert "<title>w · idle</title>" in _focus(monkeypatch, tmp_path, False)
    pend = {"kind": "permission", "text": "Bash: ls", "tool_use_id": "t"}
    assert "<title>▲ w · needs you</title>" in _focus(monkeypatch, tmp_path, True, state="needs-you", pending=pend)
    assert "<title>w · working</title>" in _focus(monkeypatch, tmp_path, True, state="working")
    # ` · unseen` from the mark, not the pill (§4.5a *Focus: title*, TD-1228)
    assert "<title>w · idle · unseen</title>" in _focus(monkeypatch, tmp_path, False, seen_at=None)
    assert "<title>w · working · unseen</title>" in _focus(
        monkeypatch, tmp_path, False, state="working", seen_at=None, turn_at="2026-09-23T16:00:00Z"
    )


@pytest.mark.unit
def test_the_card_offers_pop_out_in_more_and_marks_its_focus_link(tmp_path, monkeypatch):
    """§4.5a **Pop out** sits in the card's *more ▾*; **Focus** stays a plain link — a modifier is
    the browser's — carrying the id the page relabels to *Focus window* while it is popped out."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import templates, view

    html = templates.get_template("card.html").render(s=view({**BASE, "dir": str(tmp_path)}))
    menu = html[html.index('class="menu"') :]
    assert 'data-act="popout" data-id="ao-x-9"' in menu
    assert re.search(r'<a class="btn sm \w+" href="/focus/ao-x-9" data-focus="ao-x-9"', html)


PROBE = """
const fs = require("fs");
const noop = () => {};
const el = (o) => Object.assign({
  dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false,
}, o);
const link = el({ dataset: { focus: "a" }, textContent: "▣ Focus", classList: { toggle: noop } });
const other = el({ dataset: { focus: "b" }, textContent: "▣ Details", classList: { toggle: noop } });
const document = { documentElement: el(), body: el(),
  querySelector: () => null, querySelectorAll: (s) => (s === "a[data-focus]" ? [link, other] : []),
  addEventListener: noop, createElement: () => el() };
const opened = [];
let existing = null;
const window = { open(url, name, features) {
  opened.push({ url, name, features });
  if (existing) return existing;
  return { location: { pathname: "blank", href: "about:blank" }, focus: noop };
} };
global.window = window; global.document = document;
const saved = {};
global.localStorage = { getItem: (k) => (k in saved ? saved[k] : null), setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const out = {};
out.title_idle = AO.focusTitle({ name: "w", state: "idle", state_label: "idle", unseen: true });
out.title_seen = AO.focusTitle({ name: "w", state: "working", state_label: "working", unseen: false });
// the look (§4.2 *Unseen*, TD-1228): a page loaded hidden sends nothing until it is shown; a turn that
// ended while hidden is sent on the switch back; a seen record sends nothing
const vdoc = { visibilityState: "hidden", fns: [], addEventListener(k, f) { this.fns.push(f); } };
const sent = [];
const looked = AO.unseenLook(vdoc, () => sent.push(vdoc.visibilityState));
looked({ unseen: true });
out.look_hidden = sent.length;
vdoc.visibilityState = "visible"; vdoc.fns.forEach((f) => f());
out.look_shown = sent.length;
looked({ unseen: false });
vdoc.visibilityState = "hidden"; vdoc.fns.forEach((f) => f());
looked({ unseen: true });
out.look_hidden_turn = sent.length;
vdoc.visibilityState = "visible"; vdoc.fns.forEach((f) => f());
out.look_back = sent.length;
looked({ unseen: false }); vdoc.fns.forEach((f) => f());
out.look_seen = sent.length;
looked({ unseen: true });
out.look_visible_delta = sent.length;
// a page under automation is never the look (TD-3314): visible, unseen, switched back to, it sends nothing
const wdoc = { visibilityState: "visible", fns: [], addEventListener(k, f) { this.fns.push(f); } };
const wsent = [];
const wlooked = AO.unseenLook(wdoc, () => wsent.push(1), { webdriver: true });
wlooked({ unseen: true }); wdoc.fns.forEach((f) => f());
out.look_webdriver = wsent.length;
out.title_needs = AO.focusTitle({ name: "w", state: "needs-you", state_label: "needs you" });
out.features_default = AO.popFeatures(null);
out.features_saved = AO.popFeatures({ w: 900, h: 700, x: 10, y: 20 });
out.features_junk = AO.popFeatures({ w: 0, h: "x" });
// a first press: a blank window comes back and is sent to the chromeless Focus
saved["ao.win.a"] = JSON.stringify({ w: 900, h: 700, x: 1, y: 2 });
let w1 = null; window.open = ((o) => (url, name, f) => { w1 = o(url, name, f); return w1; })(window.open);
AO.popOut("a");
out.first = { call: opened[0], href: w1.location.href };
// a second press finds the window by name and does not reload it
existing = { location: { pathname: "/focus/a", href: "keep" }, focus() { this.raised = true; } };
AO.popOut("a");
out.second = { call: opened[1], href: existing.location.href, raised: !!existing.raised };
// a window of that name on another origin cannot be read: it is sent to the Focus all the same
const foreign = { location: {}, focus: noop };
Object.defineProperty(foreign.location, "pathname", { get() { throw new Error("cross-origin"); } });
existing = foreign;
AO.popOut("a");
out.foreign = foreign.location.href;
// the cards: only a popped session's link reads *window*, and it reads back when the window goes
AO.popped.add("a"); AO.markPopped();
out.marked = [link.textContent, other.textContent];
AO.popped.delete("a"); AO.markPopped();
out.unmarked = link.textContent;
console.log(JSON.stringify(out));
"""


@pytest.mark.unit
def test_the_pop_out_rules_run_as_themselves():
    """The JavaScript half, under node: the title, the window's features (the person's size and
    position, else one that fits 100 columns), a first press that opens the chromeless Focus, a
    second that finds the window by name and raises it without a reload, and the card relabel."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "popout_probe.js"
    probe.write_text(PROBE)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["title_idle"] == "w · idle · unseen" and got["title_needs"] == "▲ w · needs you"
    assert got["title_seen"] == "w · working"
    assert (got["look_hidden"], got["look_shown"]) == (0, 1)  # loaded hidden: cleared only once shown
    assert (got["look_hidden_turn"], got["look_back"]) == (1, 2)  # a turn ended while hidden: on the switch back
    assert (got["look_seen"], got["look_visible_delta"]) == (2, 3)  # seen sends nothing; a visible delta sends
    assert got["look_webdriver"] == 0  # a page under automation never looks (TD-3314)
    assert got["features_default"] == "popup,width=1184,height=860"
    assert got["features_saved"] == "popup,width=900,height=700,left=10,top=20"
    assert got["features_junk"] == "popup,width=1184,height=860"
    assert got["first"] == {
        "call": {"url": "", "name": "ao-focus-a", "features": "popup,width=900,height=700,left=1,top=2"},
        "href": "/focus/a?window=1",
    }
    assert got["second"]["call"] == got["first"]["call"]  # the same name, and still no URL: no reload
    assert got["second"]["href"] == "keep" and got["second"]["raised"] is True
    assert got["foreign"] == "/focus/a?window=1"
    assert got["marked"] == ["▣ Focus window", "▣ Details"] and got["unmarked"] == "▣ Focus"


@pytest.fixture
def client(subprocess_agent):
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.mark.integration
def test_the_focus_route_renders_chromeless_on_window_1(client, tmp_path):
    """The route: `/focus/{sid}?window=1` is the popped-out render, `/focus/{sid}` the full page —
    one route, one record, nothing written to it about the window."""
    r = client.post("/shell", data={"dir": str(tmp_path), "name": "pop"}, follow_redirects=False)
    sid = r.headers["location"].rsplit("/", 1)[-1]
    full, win = client.get(f"/focus/{sid}"), client.get(f"/focus/{sid}?window=1")
    assert full.status_code == win.status_code == 200
    assert 'class="topbar"' in full.text and 'class="topbar"' not in win.text
    assert "<title>pop · " in win.text
    rec = next(x for x in client.get("/api/sessions").json() if x["id"] == sid)
    assert not any("window" in k or "popped" in k for k in rec)


SHELL_PROBE = """
const fs = require("fs");
const noop = () => {};
const el = (o) => Object.assign({
  dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false,
}, o);
const document = { documentElement: el(), body: el(), querySelector: () => null, querySelectorAll: () => [],
  addEventListener: noop, createElement: () => el() };
const opened = [];
let block = false;
const window = { open(url, name, features) {
  if (block) return null;
  const w = { url, name, features, location: { href: "about:blank" }, document: { title: "", body: {} },
    closed: false, close() { this.closed = true; } };
  opened.push(w);
  return w;
} };
global.window = window; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/focus/a", protocol: "http:", host: "x", href: "/focus/a" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const toasts = [];
AO.toast = (t, ok, href, wait, sticky) => toasts.push([t, !!ok, href || null, !!wait, !!sticky]);
const snap = (w) => ({ name: w.name, features: w.features, href: w.location.href, title: w.document.title,
  text: w.document.body.textContent, closed: w.closed });
(async () => {
  const out = {};
  let seen = null;
  // the placeholder is written before the create answers: read it from inside the RPC
  AO.act = async (id, action) => { seen = snap(opened[opened.length - 1]); return { id: "ao-sh-1" }; };
  await AO.shellHere("a", "/repo/x", false);
  out.tab = { during: seen, after: snap(opened[0]) };
  await AO.shellHere("a", "/repo/x", true);
  out.win = snap(opened[1]);
  AO.act = async () => { throw new Error("refused: no such dir"); };
  try { await AO.shellHere("a", "/repo/x", false); out.refused = "no throw"; } catch (e) { out.refused = e.message; }
  out.refusedWin = snap(opened[2]);
  block = true;
  let called = false;
  AO.act = async () => { called = true; return { id: "x" }; };
  out.blocked = await AO.shellHere("a", "/repo/x", true);
  out.blockedTab = await AO.shellHere("a", "/repo/x", false);
  out.blockedCalled = called;
  block = false;
  // a create that answers without an id: the placeholder is closed, not left reading "opening…"
  AO.act = async () => ({});
  out.noId = await AO.shellHere("a", "/repo/x", false);
  out.noIdTab = snap(opened[3]);
  // a card whose data-dir is empty: the placeholder names the session's directory
  AO.act = async () => { seen = snap(opened[opened.length - 1]); return { id: "ao-sh-2" }; };
  await AO.shellHere("a", "", false);
  out.noDir = seen;
  // a press while the session's shell is open: the placeholder goes to that shell, and the page says so
  AO.act = async () => ({ id: "ao-sh-1", reused: true });
  await AO.shellHere("a", "/repo/x", false);
  out.reused = snap(opened[opened.length - 1]);
  out.toasts = toasts;
  out.pageHref = location.href;
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.unit
def test_open_shell_here_opens_beside_the_page_it_was_pressed_on():
    """§4.5a *Focus: Open shell here* (TD-577, TD-810): a tab (or, asked for, a window as Pop out opens
    one) is opened in the press and reads *opening a shell in <dir>…* until the create answers, then goes
    to the shell's Focus — the one already open on a `reused` answer, said in a toast; a refused create
    leaves it open reading the refusal and *close this tab*, and throws to the press's error path; a
    blocked open creates nothing and says so in a toast that stays until pressed. The pressing page's own
    location is never touched."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "shell_probe.js"
    probe.write_text(SHELL_PROBE)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    line = "opening a shell in /repo/x…"
    assert got["tab"]["during"] == {
        "name": "_blank",
        "href": "about:blank",
        "title": line,
        "text": line,
        "closed": False,
    }  # a tab: no window features
    assert got["tab"]["after"]["href"] == "/focus/ao-sh-1" and not got["tab"]["after"]["closed"]
    assert got["win"]["features"] == "popup,width=1184,height=860"
    assert got["win"]["name"] == "ao-focus-ao-sh-1" and got["win"]["href"] == "/focus/ao-sh-1?window=1"
    assert got["refused"] == "refused: no such dir" and got["refusedWin"]["closed"] is False
    said = "refused: no such dir — close this tab"
    assert got["refusedWin"]["title"] == said and got["refusedWin"]["text"] == said
    assert got["blocked"] is None and got["blockedTab"] is None and got["blockedCalled"] is False
    # the plain press opens a tab, and its blocked toast says so (TD-622)
    assert got["toasts"] == [
        ["the browser blocked the window — allow pop-ups for this page", False, None, False, True],
        ["the browser blocked the tab — allow pop-ups for this page", False, None, False, True],
        ["your shell here was already open — opened it", True, None, False, False],
    ]  # a blocked open's toast is sticky: the page is the only place it shows
    assert got["reused"]["href"] == "/focus/ao-sh-1" and not got["reused"]["closed"]
    assert got["noId"] == {} and got["noIdTab"]["closed"] is True and got["noIdTab"]["href"] == "about:blank"
    fallback = "opening a shell in this session's directory…"
    assert got["noDir"]["title"] == fallback and got["noDir"]["text"] == fallback
    assert got["pageHref"] == "/focus/a"


TOAST_PROBE = r"""
const fs = require("fs");
const noop = () => {};
const made = [];
const el = (o) => Object.assign({
  dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false,
}, o);
const box = el({ appendChild(c) { c.shown = true; } });
const document = { documentElement: el(), body: el(), querySelectorAll: () => [], addEventListener: noop,
  querySelector: (q) => (q === "#toasts" ? box : null),
  createElement: () => {
    const e = el({ removed: false, remove() { this.removed = true; } });
    made.push(e);
    return e;
  } };
const timers = [];
global.window = { open: () => null }; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.clearTimeout = noop;
global.setTimeout = (fn, ms) => { timers.push(ms); };
global.location = { pathname: "/focus/a", protocol: "http:", host: "x", href: "/focus/a" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const out = {};
const plain = AO.toast("said", false);
out.plain = { timers: timers.slice(), click: typeof plain.onclick };
timers.length = 0;
const sticky = AO.toast("stays", false, null, false, true);
out.sticky = { timers: timers.slice(), cursor: sticky.style.cursor, shown: !!sticky.shown };
sticky.onclick();
out.sticky.removed = sticky.removed;
const before = made.length;
let called = false;
AO.act = async () => { called = true; return { id: "x" }; };
AO.popOut("a");  // a blocked Pop out: the same sticky toast
const pop = made[before];
out.pop = { text: pop.textContent, cursor: pop.style.cursor, removed: pop.removed, called };
console.log(JSON.stringify(out));
"""


@pytest.mark.unit
def test_a_blocked_opens_toast_stays_until_it_is_pressed():
    """§4.5a *Focus: Open shell here* (TD-810): a blocked open sends no request, so its toast is the only
    place it shows — `AO.toast`'s `sticky` starts no clock and is removed by a press; **Pop out**'s blocked
    toast is one too. A plain toast keeps its clock."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "toast_probe.js"
    probe.write_text(TOAST_PROBE)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["plain"] == {"timers": [7000], "click": "undefined"}
    assert got["sticky"] == {"timers": [], "cursor": "pointer", "shown": True, "removed": True}
    assert got["pop"] == {
        "text": "the browser blocked the window — allow pop-ups for this page",
        "cursor": "pointer",
        "removed": False,
        "called": False,
    }


@pytest.mark.unit
def test_open_shell_here_never_moves_the_pressing_page(tmp_path, monkeypatch):
    """The press handler hands `shell-here` to `AO.shellHere` with Shift or a popped-out window as the
    window form, and no line of app.js sends the pressing page to the shell; both buttons carry the
    directory the placeholder names and a title that says where the shell opens."""
    js = (UI / "static" / "app.js").read_text()
    # the hand-off comes before the handler's first await: a window opened after one is no longer
    # inside the click, and the browser blocks it as a pop-up
    handler = js[js.index('document.addEventListener("click", async (ev) => {') :]
    hand = re.search(
        r'if \(action === "shell-here"\) \{\s*(?:AO\.pressSent\(clock, key\);[^\n]*\s*)?'
        r"await AO\.shellHere\(id, b\.dataset\.dir, ev\.shiftKey \|\| !!AO\.poppedId\);\s*return;",
        handler,
    )
    assert hand and hand.start() < handler.index("await "), "shell-here is not handed off before any await"
    assert not re.search(r'shell-here"[^\n]*location\.href', js)
    # a refusal is shown on the pressing page under the control's name, not its wire name
    assert '"shell-here": "Open shell here"' in js
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import templates, view

    card = templates.get_template("card.html").render(s=view({**BASE, "dir": str(tmp_path)}))
    focus = _focus(monkeypatch, tmp_path, False)
    title = "a shell session in this session's directory, in a new tab (Shift: a window)"
    for html in (card, focus):
        btn = re.search(r'<button[^>]*data-act="shell-here"[^>]*>', html).group(0)
        assert f'data-dir="{tmp_path}"' in btn and title in btn, btn
