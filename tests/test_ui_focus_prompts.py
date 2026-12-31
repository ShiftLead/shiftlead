"""The Focus Prompts card (design §4.5 *The Prompts card*, §4.5a *Focus side panel* **Prompts**, §4.6 *A jump
to a prompt*; TD-975, built by TD-977): the page's half — the rows and their senders, what a press sends,
one press pending at a time and its frame, and the Transcript's `?at=` seek. The bridge's half is
`test_pty_bridge_jump.py`."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from conftest import scratch_dir

from shiftlead.ui import help as helpmod
from shiftlead.ui.cards import view

pytestmark = pytest.mark.unit

UI = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui"

PROBE = r"""
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [] });
const document = { documentElement: el(), body: el(), querySelector: () => null, querySelectorAll: () => [],
  addEventListener: noop, createElement: el };
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x", search: "" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const P = [
  { at: "2026-10-22T10:05:00Z", text: "yes", drawn: "❯ yes", whole: true, reply: "Done.\nmore", from: "person" },
  { at: "2026-10-22T10:04:00Z", text: "[pasted]", drawn: null, whole: false, reply: null, from: "s-1",
    from_name: "techlead" },
  { at: "2026-10-22T10:03:00Z", text: "the brief\nline two", drawn: "❯ the brief", whole: true, reply: null,
    from: "brief" },
  { at: "2026-10-22T10:02:00Z", text: "pause", drawn: "❯ pause", whole: false, reply: "ok", from: "system" },
];
// timers the test drives: `fire()` runs the pending timeout
const timers = () => {
  let f = null;
  return { set: (fn, ms) => { f = { fn, ms }; return 1; }, clear: () => { f = null; }, fire: () => f && f.fn(),
    get ms() { return f && f.ms; } };
};
(async () => {
  const out = {};
  out.senders = P.map(AO.promptSender).concat([AO.promptSender({ from: "s-9" })]);
  out.openings = [0, 1, 2, 3].map((i) => AO.jumpOpenings(P, i));
  // a press, then its frame; a second press while one waits is ignored; a frame with none pending dropped
  let sent = [], t = timers();
  let j = AO.jumper((ops) => { sent.push(ops); return true; }, t);
  const first = j.press([{ drawn: "❯ yes", whole: true }]);
  out.second = j.press([{ drawn: "❯ x", whole: true }]);
  out.wait = t.ms;
  out.pending = j.frame({ jumped: true });
  out.landed = await first;
  out.none_pending = j.frame({ jumped: false });
  out.sent = sent.length;
  // a miss frame; no frame in time; a socket that closed first; a socket not open
  const miss = j.press([]); j.frame({ jumped: false }); out.miss = await miss;
  const late = j.press([]); t.fire(); out.late = await late;
  const shut = j.press([]); j.closed(); out.shut = await shut;
  j = AO.jumper(() => false, timers()); out.unsent = await j.press([]);
  const thrower = AO.jumper(() => { throw new Error("closing"); }, timers());
  out.threw = await thrower.press([]); out.threwBusy = thrower.busy();
  out.busy = j.busy();
  out.html = AO.promptsHtml(P, "ao x", new Set(["2026-10-22T10:04:00Z"]), false);
  out.gone = AO.promptsHtml(P.slice(0, 1), "ao x", new Set(), true);
  out.summary = AO.promptsSummary(P);
  out.none = AO.promptsSummary([]);
  // the Transcript's seek: found after two fetches; the file's start; fifty fetches; a failed fetch
  const seek = async (findAt, moreFn) => {
    let n = 0;
    const more = () => { n++; return Promise.resolve(moreFn(n)); };
    const r = await AO.transcriptSeek(() => (n >= findAt ? "el" : null), more);
    return { ...r, n };
  };
  out.found = await seek(2, () => true);
  out.start = await seek(99, (n) => (n >= 3 ? null : true));
  out.further = await seek(999, () => true);
  out.failed = await seek(99, () => false);
  console.log(JSON.stringify(out));
})();
"""


def _probe() -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the card's logic is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "prompts_probe.js"
    probe.write_text(PROBE)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def got() -> dict:
    return _probe()


def test_the_sender_is_drawn_where_it_is_not_the_person(got):
    assert got["senders"] == ["", "techlead", "the brief", "the policy", "s-9"]


def test_a_press_sends_the_openings_from_the_newest_down_to_the_pressed_one(got):
    yes, brief, pause = (
        {"drawn": d, "whole": w} for d, w in (("❯ yes", True), ("❯ the brief", True), ("❯ pause", False))
    )
    assert got["openings"][0] == [yes]
    assert got["openings"][1] is None  # no drawn opening: a miss at the page, nothing sent
    assert got["openings"][2] == [yes, brief]  # the pasted one left out on the way
    assert got["openings"][3] == [yes, brief, pause]


def test_one_press_pending_and_its_frame(got):
    assert got["second"] is None and got["sent"] == 1  # a press while one waits is ignored
    assert got["wait"] == 7000  # JUMP_WITHIN and two seconds more
    assert got["landed"] is True
    assert got["pending"] is True and got["none_pending"] is False  # a frame says whether a press was pending
    assert got["miss"] is False and got["late"] is False and got["shut"] is False
    assert got["unsent"] is False and got["busy"] is False  # a socket not open: a miss at the page
    assert got["threw"] is False and got["threwBusy"] is False  # a send that throws frees the press


def test_the_rows(got):
    html = got["html"]
    assert html.count('class="prbtn"') == 4 and 'data-i="3"' in html
    assert '<span class="prtext">yes</span>' in html and '<span class="prreply">Done.</span>' in html
    assert '<span class="prfrom">techlead</span>' in html and '<span class="prfrom">the brief</span>' in html
    assert '<span class="prtext">the brief</span>' in html  # the first line alone
    assert 'title="the brief\nline two"' in html  # the hover holds the opening
    # the missed row, and only it, says so with the Transcript at it, URL-encoded
    assert html.count("not in the terminal's history") == 1
    assert 'href="/transcript/ao%20x?at=2026-10-22T10%3A04%3A00Z" target="_blank" rel="noopener">Transcript</a>' in html
    gone = got["gone"]
    assert "disabled" in gone and "Transcript" in gone and "not in the terminal" not in gone
    assert got["summary"].startswith("4 · last ") and got["summary"].endswith(" ago")
    assert got["none"] == ""


def test_the_transcript_seek(got):
    assert got["found"] == {"found": "el", "n": 2}
    assert got["start"] == {"why": "start", "n": 3}
    assert got["further"] == {"why": "further", "n": 50}
    assert got["failed"] == {"why": "failed", "n": 1}


def test_the_frame_is_never_written_to_the_terminal():
    js = (UI / "static" / "app.js").read_text()
    focus = js[js.index("AO.focus = function") :]
    onmsg = focus[focus.index("ws.onmessage = (m) => {") :]
    frame = 'if (c && "jumped" in c) {\n            if (!jumper.frame(c)) return;'
    assert frame in onmsg and onmsg.index(frame) < onmsg.index("term.write(")
    # a landing shows its row at the top of the rows shown and keeps them; a miss ends any keep (§4.6, TD-1919)
    assert "keeper.land(c.row, c.cursor, viewAt().maxStart);" in onmsg and "} else keeper.release();" in onmsg
    # a socket that closes, a reattach, and the pane's end each resolve the pending press as a miss
    assert focus.count("jumper.closed();") == 3
    assert "ws.send(JSON.stringify({ jump: ops }))" in focus


def test_the_card_sits_between_working_and_git_folded():
    html = (UI / "templates" / "focus.html").read_text()
    card = html[html.index('data-side="prompts"') - 80 :]
    assert html.index('data-side="working"') < html.index('data-side="prompts"') < html.index('data-side="git"')
    tag = card[card.index("<details") : card.index(">", card.index("<details"))]
    assert " open" not in tag and "{% if s.agent %}" in html[html.index('data-side="prompts"') - 120 :][:120]
    assert "help_attr('prompts')" in card[:600]


def test_the_view_names_each_prompts_sender():
    s = {
        "id": "a",
        "name": "w",
        "state": "idle",
        "prompts": [{"at": "t1", "from": "b"}, {"at": "t2", "from": "person"}],
    }
    v = view(s, [s, {"id": "b", "name": "techlead", "state": "idle"}])
    assert [p["from_name"] for p in v["prompts"]] == ["techlead", "person"]
    assert view({**s, "prompts": [{"at": "t", "from": "gone"}]}, [s])["prompts"][0]["from_name"] == "gone"


def test_the_help_carries_prompts_under_focus():
    h = {x.key: x for x in helpmod.HELP}["prompts"]
    assert h.name == "Prompts" and h.where == "Focus side panel"
    assert h.text.startswith("What this conversation was sent, and your saved prompts, in two tabs.")
    assert "prompts" in dict((g[0], g[2]) for g in helpmod.SCREENS)["focus"]


# -- the Saved tab and the filter (§4.5 *The Prompts card*, *Two tabs*, *The filter*; *Saved prompts*; TD-3249) -----

SAVED_PROBE = r"""
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [] });
const document = { documentElement: el(), body: el(), querySelector: () => null, querySelectorAll: () => [],
  addEventListener: noop, createElement: el };
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x", search: "" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const link = { url: "vscode://file/h/prompts/x.md:1", label: "VS Code", folder: null, wait: 1 };
const rows = [
  { file: "10-a.md", title: "Close out", pinned: true, body: "Is there <anything>?", first: "Is there <anything>?",
    opening: "Is there <anything>?", error: "", file_link: link },
  { file: "20-b.md", title: "Review", pinned: false, body: "Review PR #<n>\nthen go", first: "Review PR #<n>",
    opening: "Review PR #<n>\nthen go", error: "", file_link: null },
  { file: "30-bad.md", title: "bad", pinned: false, body: "", first: "", opening: "",
    error: "its header does not read", file_link: link },
];
const out = {};
out.tabs = [
  AO.promptTab("sent", true, true), AO.promptTab("saved", true, true), AO.promptTab("saved", true, false),
  AO.promptTab("sent", false, true), AO.promptTab(null, true, true), AO.promptTab("saved", false, false),
];
out.html = AO.savedHtml(rows, 0, "20-b.md", "");
out.off = AO.savedHtml(rows.slice(0, 1), 0, "", "a permission is pending: answer above");
out.none = AO.savedHtml([], 0, "", "");
out.more = AO.savedHtml(rows.slice(0, 1), 7, "", "");
out.foot = AO.savedFoot({ folder: "/h/prompts", file_form: true,
  folder_link: { url: "vscode://file/h/prompts?windowId=_blank", label: "VS Code" } });
out.nofoot = AO.savedFoot({ folder: "/h/prompts", file_form: false, folder_link: null });
const nine = Array.from({ length: 9 }, (_, i) => ({ text: i === 4 ? "Deploy THE thing" : `prompt ${i}` }));
out.past = AO.PROMPT_FILTER_PAST;
out.keepSent = AO.filterKeep(AO.sentFilterTexts(nine), "the THING");
out.keepAll = AO.filterKeep(AO.sentFilterTexts(nine), "");
out.savedTexts = AO.savedFilterTexts(rows);
out.chip = AO.pinChipHtml({ file: "a.md", title: "A title longer than twenty-four", body: "say <x>",
  opening: "say <x>" }, "btn sm chip", 2, false);
const nav = (v) => Object.defineProperty(globalThis, "navigator", { value: v, configurable: true, writable: true });
nav({ userActivation: { isActive: false } }); out.lapsed = AO.mayFollow();
nav({ userActivation: { isActive: true } }); out.active = AO.mayFollow();
nav({}); out.unknown = AO.mayFollow();
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def saved() -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the card's logic is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "saved_tab_probe.js"
    probe.write_text(SAVED_PROBE)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_tab_shown_is_the_one_chosen_where_drawn_else_sent(saved):
    assert saved["tabs"] == ["sent", "saved", "sent", "saved", "sent", None]


def test_a_saved_row_its_pin_its_edit_and_its_mark(saved):
    html = saved["html"]
    first = html[: html.index('data-i="1"')]
    assert ">Close out<" in first and ">pinned<" in first and ">Is there &lt;anything&gt;?<" in first
    assert 'title="Is there &lt;anything&gt;?"' in first  # the hover: the body's opening
    assert 'class="editor sedit" href="vscode://file/h/prompts/x.md:1"' in first
    second = html[html.index('<div class="prow srow picked" data-i="1">') : html.index('data-i="2"')]
    assert "sedit" not in second and ">pinned<" not in second  # the last picked; no file form: no ✎
    assert html.count("srow picked") == 1


def test_a_row_that_does_not_read_has_its_edit_and_no_press(saved):
    bad = saved["html"][saved["html"].index('class="prow srow bad"') :]
    assert ">30-bad.md<" in bad and ">its header does not read<" in bad
    assert "<button" not in bad and "sedit" in bad


def test_a_disabled_composer_gives_its_reason_on_the_rows_hover(saved):
    assert 'title="a permission is pending: answer above" aria-disabled="true"' in saved["off"]


def test_an_empty_tab_and_past_two_hundred(saved):
    assert ">no saved prompts<" in saved["none"]
    assert ">and 7 more in the folder, not read<" in saved["more"]


def test_the_foot_new_and_open_folder_else_the_path(saved):
    assert 'id="savednew"' in saved["foot"] and ">+ New<" in saved["foot"]
    assert 'class="btn sm editor" href="vscode://file/h/prompts?windowId=_blank"' in saved["foot"]
    assert ">Open folder<" in saved["foot"]
    no = saved["nofoot"]
    assert "savednew" not in no and "Open folder" not in no and ">/h/prompts<" in no


def test_the_filter_past_eight_rows_case_ignored_in_order(saved):
    assert saved["past"] == 8
    assert saved["keepSent"] == [False] * 4 + [True] + [False] * 4 and all(saved["keepAll"])
    assert saved["savedTexts"] == [
        "Close out\nIs there <anything>?",
        "Review\nReview PR #<n>\nthen go",
        "30-bad.md\nits header does not read",
    ]


def test_the_chip_drawn_again_as_the_template_draws_it(saved):
    assert saved["chip"] == (
        '<button type="button" data-i="2" class="btn sm chip pinchip" data-text="say &lt;x&gt;" data-file="a.md"'
        ' title="A title longer than twenty-four&#10;say &lt;x&gt;">A title longer than twe…</button>'
    )


def test_plus_new_follows_its_link_only_while_the_press_is_active(saved):
    assert (saved["lapsed"], saved["active"], saved["unknown"]) == (False, True, True)


def test_the_page_wires_the_tabs_the_read_and_the_filter():
    js = (UI / "static" / "app.js").read_text()
    focus = js[js.index("AO.focus = function") :]
    # the read: on the tab's opening alone — never from a delta's render — and it draws the pinned chips again
    assert focus.count('fetch("/api/saved_prompts")') == 1
    draw_tabs = focus[focus.index("function drawTabs()") : focus.index("function renderPrompts(v)")]
    assert "if (savedInView && !savedSeen) readSaved();" in draw_tabs
    read = focus[focus.index("async function readSaved()") : focus.index("function drawTabs()")]
    assert "drawPins(savedRead.rows)" in read
    # a delta's redraw of the Sent rows applies the filter again
    sent = focus[focus.index("function drawSent()") : focus.index("function drawSaved()")]
    assert 'applyListFilter($("#pfsent"), $("#promptlist"), AO.sentFilterTexts(promptsV));' in sent
    rp = focus[focus.index("function renderPrompts(v)") : focus.index("if (pcard) {")]
    assert "drawSent();" in rp and "readSaved" not in rp
    # the Saved tab goes with the composer: a Take over's delta draws it
    assert 'savedOn = !v.unattended && !["exited", "closed", "scheduled"].includes(v.state);' in rp
    # a press: the shared insert, the last picked marked; Enter presses the first row left, Esc empties
    assert "AO.insertSaved(compose, r.body, unfoldComposer)" in focus and "savedPicked = r.file;" in focus
    assert 'e.key === "Escape"' in focus and "find((x) => x && !x.disabled" in focus


# the card's own lines of `AO.focus`, run as they are over stub elements, for the probes below. `load()` is a page load,
# so two over one storage are a page and its reload; a probe's own lines follow in `_card_probe`.
CARD_STUBS = r"""
const fs = require("fs");
const noop = () => {};
const el = (extra) => {
  const on = {}, set = new Set(), attrs = {};
  let html = "", rows = [];
  return Object.assign({ on, attrs, dataset: {}, style: {}, value: "", hidden: false, open: false, disabled: false,
    tabIndex: 0, textContent: "", appendChild: noop, setAttribute: (k, v) => { attrs[k] = v; },
    addEventListener: (k, f) => { (on[k] = on[k] || []).push(f); },
    fire: (k, e) => { for (const f of on[k] || []) f(e); },
    classList: { contains: (c) => set.has(c), add: (c) => set.add(c), remove: (c) => set.delete(c),
      toggle: (c, want) => ((want === undefined ? !set.has(c) : want) ? set.add(c) : set.delete(c)) },
    querySelector: () => null, querySelectorAll: (sel) => (sel === ".prow" || sel === ".srow" ? rows : []),
    get innerHTML() { return html; },
    set innerHTML(v) {
      html = v;
      rows = [...v.matchAll(/<div class="(prow[^"]*)" data-i="(\d+)"|class="prow/g)].map((m) => {
        const r = el(); r.dataset.i = m[2];
        (m[1] || "prow").split(" ").forEach((c) => r.classList.add(c));
        return r;
      });
    } }, extra);
};
let els = {};
const document = { documentElement: el(), body: el(), querySelector: (sel) => els[sel] || null,
  querySelectorAll: () => [], addEventListener: noop, createElement: () => el() };
const kept = {};
global.window = {}; global.document = document;
global.localStorage = { getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = v; } };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x", search: "" };
let savedRows = [], made = {};
global.fetch = async (url) => ({ ok: true, json: async () => (url === "/api/saved_prompts/new" ? made
  : { rows: savedRows, more: 0, folder: "/h", file_form: false }) });
const src = fs.readFileSync(process.argv[2], "utf8");
eval(src);
const AO = window.AO;
const part = (from, to) => {
  const a = src.indexOf(from), b = src.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error(`the card's source has moved: ${a < 0 ? from : to}`);
  return src.slice(a, b);
};
const card = new Function("AO", "compose", "banner", "drawPins", "id", "paneGone", "unfoldComposer",
  part("const $ = (sel, root)", "// ---- theme") + part("let promptsV = []", "function render(v) {")
  + "return { renderPrompts };");
let box = null;  // the composer's box
let drawPins = noop;  // the pinned prompts' redraw, for a probe that runs the page's own
const load = () => {
  els = {}; box = el();
  for (const i of ["promptscard", "ptabs", "ptabsent", "ptabsaved", "ppsent", "ppsaved", "pfsent", "pfsaved",
    "promptlist", "savedlist", "savedfoot", "ptsentn", "ptsavedn", "promptscount", "composehint",
    "toasts"]) els[`#${i}`] = el();
  els["#ptabsent"].dataset.tab = "sent"; els["#ptabsaved"].dataset.tab = "saved";
  return card(AO, box, (text) => { throw new Error(text); }, (rows) => drawPins(rows), "ao-p", false, noop);
};
const tick = () => new Promise((r) => setImmediate(r));
const press = (tab) => els["#ptabs"].fire("click", { target: { closest: () => els[`#ptab${tab}`] } });
const tab = (t) => { const b = els[`#ptab${t}`]; return { drawn: !b.hidden, on: b.classList.contains("on"),
  lone: b.classList.contains("lone"), selected: b.attrs["aria-selected"], tabIndex: b.tabIndex,
  pane: !els[`#pp${t}`].hidden }; };
const heading = () => ({ sent: tab("sent"), saved: tab("saved"), open: els["#promptscard"].open,
  kept: kept["ao.focus.tab.prompts"] || null });
const prompts = (n) => Array.from({ length: n }, (_, i) => ({ at: `2026-12-15T16:00:0${i}Z`, text: `prompt ${i}`,
  drawn: null, whole: false, reply: null, from: "person" }));
const mine = (n, extra) => ({ state: "idle", unattended: false, prompts: prompts(n), ...extra });
const field = (f, list) => ({ drawn: !els[f].hidden, rows: els[list].querySelectorAll(".prow").map((r) => !r.hidden) });
const saveRows = (n) => { savedRows = Array.from({ length: n }, (_, i) => (
  { file: `${i}.md`, title: `t${i}`, body: `go ${i}`, first: `go ${i}`, opening: `go ${i}`, error: "" })); };
const openSaved = async () => { press("saved"); els["#promptscard"].fire("toggle", {}); await tick(); };
"""

# the heading's tabs, the press on one, and the filter's field (TD-3302)
HEADING_PROBE = r"""
(async () => {
  const out = {};
  // a lone tab, each way, and a press on it
  load().renderPrompts(mine(0)); press("saved"); out.loneSaved = heading();
  load().renderPrompts(mine(2, { unattended: true })); press("sent"); out.loneSent = heading();
  // both tabs: at first, Saved pressed, and the page loaded again
  load().renderPrompts(mine(2)); out.first = heading();
  press("saved"); await tick(); out.pressed = heading();
  load().renderPrompts(mine(2)); out.reloaded = heading();
  press("sent"); out.back = heading();
  // the filter's field over eight rows and nine, in each tab, and nine narrowed
  out.sent = {}; out.saved = {};
  for (const n of [8, 9]) {
    saveRows(n);
    load().renderPrompts(mine(n)); out.sent[n] = field("#pfsent", "#promptlist");
    await openSaved();
    out.saved[n] = field("#pfsaved", "#savedlist");
  }
  els["#pfsent"].value = "PROMPT 4"; els["#pfsent"].fire("input", {}); out.narrowed = field("#pfsent", "#promptlist");
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def _card_probe(name: str, lines: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the card's logic is JavaScript, and nothing else runs it")
    probe = scratch_dir() / f"{name}.js"
    probe.write_text(CARD_STUBS + lines)
    out = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def heading() -> dict:
    return _card_probe("prompts_card_probe", HEADING_PROBE)


def test_a_lone_tab_is_the_heading_alone_with_no_press(heading):
    for got, tab, other in (
        (heading["loneSaved"], "saved", "sent"),
        (heading["loneSent"], "sent", "saved"),
    ):
        assert got[tab]["drawn"] and got[tab]["pane"] and not got[other]["drawn"] and not got[other]["pane"]
        assert got[tab]["lone"] and got[tab]["tabIndex"] == -1
        assert got["kept"] is None and got["open"] is False  # the press chose nothing and unfolded nothing
    both = heading["first"]
    assert not both["sent"]["lone"] and not both["saved"]["lone"]
    assert both["sent"]["tabIndex"] == both["saved"]["tabIndex"] == 0


def test_a_pressed_tab_is_shown_and_is_this_browsers_choice(heading):
    def shown(got: dict) -> list[str]:
        return [t for t in ("sent", "saved") if got[t]["on"] and got[t]["pane"] and got[t]["selected"] == "true"]

    assert shown(heading["first"]) == ["sent"]
    assert shown(heading["pressed"]) == ["saved"] and heading["pressed"]["open"] is True  # a press unfolds the card
    assert heading["pressed"]["kept"] == '"saved"' and shown(heading["reloaded"]) == ["saved"]
    assert shown(heading["back"]) == ["sent"] and heading["back"]["kept"] == '"sent"'


def test_the_filters_field_is_drawn_over_nine_rows_and_not_over_eight(heading):
    for tab in ("sent", "saved"):
        assert heading[tab]["8"] == {"drawn": False, "rows": [True] * 8}, tab
        assert heading[tab]["9"] == {"drawn": True, "rows": [True] * 9}, tab
    assert heading["narrowed"]["rows"] == [i == 4 for i in range(9)]


# a press in the Saved tab, Esc in each tab's filter, and + New's answer (TD-3303)
PRESS_PROBE = r"""
const pick = (i) => els["#savedlist"].fire("click", { target: { closest: () => ({ dataset: { i: String(i) } }) } });
const list = () => ({ html: els["#savedlist"].innerHTML, box: box.value,
  picked: els["#savedlist"].querySelectorAll(".srow").filter((r) => r.classList.contains("picked"))
    .map((r) => r.dataset.i) });
const active = (v) => Object.defineProperty(globalThis, "navigator",
  { value: { userActivation: { isActive: v } }, configurable: true, writable: true });
(async () => {
  const out = {};
  // a row pressed on an open box, and on a disabled one, each with the delta that follows it
  saveRows(3);
  for (const off of [false, true]) {
    const c = load();
    els["#composehint"].textContent = "a permission is pending: answer above";
    box.disabled = off;
    c.renderPrompts(mine(1)); await openSaved(); const drawn = list();
    pick(1); const pressed = list();
    c.renderPrompts(mine(1));
    out[off ? "off" : "on"] = { drawn, pressed, after: list() };
  }
  // Esc in each tab's filter, narrowed to one row first
  saveRows(9); load().renderPrompts(mine(9)); await openSaved();
  out.esc = {};
  for (const [f, rows, typed] of [["#pfsent", "#promptlist", "prompt 4"], ["#pfsaved", "#savedlist", "t4"]]) {
    els[f].value = typed; els[f].fire("input", {}); const narrowed = field(f, rows);
    const kept = [];
    els[f].fire("keydown", { key: "Escape", preventDefault: () => kept.push("default"),
      stopPropagation: () => kept.push("page") });
    out.esc[f] = { narrowed, value: els[f].value, after: field(f, rows), kept };
  }
  // + New: its answer while the press is active, once it has lapsed, and with no link
  const opened = [];
  AO.openEditor = (url, label) => opened.push([url, label]);
  document.createElement = () => {  // a toast and its link
    const kids = [];
    return el({ appendChild: (k) => kids.push(k), querySelector: (t) => (t === "a" ? kids[0] || null : null) });
  };
  const link = { url: "vscode://file/h/untitled.md:1", label: "VS Code" };
  out.made = {};
  for (const [name, isActive, fl] of [["active", true, link], ["lapsed", false, link], ["nolink", true, null]]) {
    load(); active(isActive); made = { file: "untitled.md", file_link: fl }; opened.length = 0;
    const toasts = []; els["#toasts"].appendChild = (t) => toasts.push(t);
    const b = { disabled: false };
    els["#savedfoot"].fire("click", { target: { closest: () => b } });
    await tick(); await tick();
    out.made[name] = { opened: [...opened], disabled: b.disabled, toasts: toasts.map((t) => {
      const a = t.querySelector("a");
      return { text: t.textContent,
        link: a && { href: a.href, cls: a.className, text: a.textContent, label: a.dataset.label } };
    }) };
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def presses() -> dict:
    return _card_probe("saved_press_probe", PRESS_PROBE)


def test_a_saved_rows_press_fills_the_composer_and_marks_the_row(presses):
    on = presses["on"]
    assert on["drawn"]["picked"] == [] and on["pressed"]["box"] == "go 1"
    assert on["pressed"]["picked"] == on["after"]["picked"] == ["1"]  # marked at once, and on the next delta's redraw


def test_a_press_on_a_disabled_composer_puts_nothing_and_marks_nothing(presses):
    off = presses["off"]
    for at in ("pressed", "after"):
        assert off[at]["box"] == "" and off[at]["picked"] == [], at


def test_the_page_hands_the_disabled_boxs_reason_to_the_rows(presses):
    why = 'title="a permission is pending: answer above" aria-disabled="true"'
    assert presses["off"]["drawn"]["html"].count(why) == 3
    on = presses["on"]["drawn"]["html"]
    assert "aria-disabled" not in on and 'title="go 1"' in on


def test_esc_empties_the_filter_and_shows_every_row(presses):
    for field, got in presses["esc"].items():
        assert got["narrowed"]["rows"] == [i == 4 for i in range(9)], field
        assert got["value"] == "" and got["after"] == {"drawn": True, "rows": [True] * 9}, field
        assert got["kept"] == ["default", "page"], field  # the key goes no further than the field


def test_plus_new_opens_its_file_while_the_press_is_active_else_a_toast_holds_open(presses):
    url, made = "vscode://file/h/untitled.md:1", presses["made"]
    assert made["active"] == {"opened": [[url, "VS Code"]], "disabled": False, "toasts": []}
    link = {"href": url, "cls": "editor", "text": " Open", "label": "VS Code"}
    assert made["lapsed"] == {
        "opened": [],
        "disabled": False,
        "toasts": [{"text": "untitled.md made", "link": link}],
    }
    assert made["nolink"]["opened"] == [] and made["nolink"]["toasts"] == [{"text": "untitled.md made", "link": None}]


# the pinned prompts' places drawn again by the Saved tab's read (TD-3304): `drawPins` as the page has it, on a bar that
# is not shown, so nothing is measured and what it draws itself is what stands
PINS_PROBE = r"""
global.ResizeObserver = class { observe() {} };
const pinPart = part('const pinMore = $("#pinmore");', "// design §4.5a *Focus composer* **Attach** / drop / paste");
const places = () => {
  for (const i of ["promptchips", "pinbar", "pinrow", "composerbar"]) els[`#${i}`] = el();
  const inMore = { summary: el(), ".menu": el() };
  els["#pinmore"] = el({ querySelector: (sel) => inMore[sel] || null });
  drawPins = new Function("AO", "wirePins", part("const $ = (sel, root)", "// ---- theme") + pinPart
    + "return drawPins;")(AO, noop);
  return inMore;
};
const count = (html) => (html.match(/pinchip/g) || []).length;
(async () => {
  const out = {};
  for (const n of [0, 1, 4, 5, 6]) {
    saveRows(8); savedRows.forEach((r, i) => { r.pinned = i < n; });
    const c = load(), inMore = places();
    // as the last render could have left them: the wrong way round from what the read says
    els["#pinmore"].hidden = n > 4;
    for (const i of ["#promptchips", "#pinbar"]) els[i].classList.toggle("nopins", n > 0);
    c.renderPrompts(mine(1)); await openSaved();
    out[n] = { chips: count(els["#promptchips"].innerHTML), bar: count(els["#pinrow"].innerHTML),
      menu: count(inMore[".menu"].innerHTML), moreHidden: els["#pinmore"].hidden, more: inMore.summary.textContent,
      nopins: ["#promptchips", "#pinbar"].map((i) => els[i].classList.contains("nopins")) };
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_the_saved_tabs_read_draws_the_pinned_prompts_again():
    got = _card_probe("saved_pins_probe", PINS_PROBE)
    for n, row in got.items():
        pins = int(n)
        assert row["chips"] == row["menu"] == pins and row["bar"] == min(pins, 4), n
        assert row["moreHidden"] is (pins <= 4), n  # no +n menu over four or fewer
        assert row["nopins"] == [pins == 0] * 2, n
    assert got["5"]["more"] == "+1 ▾" and got["6"]["more"] == "+2 ▾"


def _css_rules() -> list[tuple[list[str], str]]:
    css = re.sub(r"/\*.*?\*/", "", (UI / "static" / "app.css").read_text(encoding="utf-8"), flags=re.S)
    return [
        ([" ".join(one.split()) for one in sel.split(",")], body)
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    ]


def test_a_place_with_no_pinned_prompt_is_not_drawn():
    """Both places' `nopins` hides them, the bar's under `.composerbar`: less would lose to its `display: flex`."""
    rules = _css_rules()
    for place in (".promptchips.nopins", ".composerbar .pinbar.nopins"):
        assert any(place in sels and "display: none" in body for sels, body in rules), place


def _render(monkeypatch, tmp_path, rec: dict, saved_count: int = 2) -> str:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as uiapp

    base = {"id": "ao-p", "name": "mine", "kind": "agent", "adapter": "claude-code", "dir": str(tmp_path),
            "repo": str(tmp_path), "state": "idle", "role": "plain", "unattended": False, "pane": True, "tail": [],
            "since": "2026-12-15T16:00:00Z", "created": "2026-12-15T15:00:00Z", "confidence": "hook"}  # fmt: skip
    v = uiapp.view({**base, **rec})
    return uiapp.templates.get_template("focus.html").render(
        s={**v, "grants_all": [], "ready": []}, host="h", active="Sessions", pinned=[], saved_count=saved_count
    )


def _card(html: str) -> str:
    return html[html.index('id="promptscard"') - 120 : html.index('data-side="git"')]


def test_each_tab_drawn_as_the_record_has_it(monkeypatch, tmp_path):
    # a record whose prompts are empty: the Saved tab alone, its count the render's
    card = _card(_render(monkeypatch, tmp_path, {"prompts": []}))
    assert 'prompts hidden"' not in card
    assert 'data-tab="sent" id="ptabsent" hidden>' in card and 'data-tab="saved" id="ptabsaved">' in card
    assert '<span class="ptn" id="ptsavedn">2</span>' in card
    # unattended: the Sent tab alone (a Take over's delta draws Saved: `renderPrompts`)
    said = [{"at": "2026-12-15T16:00:00Z", "text": "go", "from": "person"}]
    card = _card(_render(monkeypatch, tmp_path, {"unattended": True, "prompts": said}))
    assert 'data-tab="sent" id="ptabsent">' in card and 'data-tab="saved" id="ptabsaved" hidden>' in card
    # neither: no card; an ended record draws no Saved tab
    assert 'prompts hidden"' in _card(_render(monkeypatch, tmp_path, {"unattended": True, "prompts": []}))
    for state in ("exited", "closed", "scheduled"):
        card = _card(_render(monkeypatch, tmp_path, {"state": state, "prompts": said}))
        assert 'id="ptabsent">' in card and 'id="ptabsaved" hidden>' in card, state
        assert 'prompts hidden"' in _card(_render(monkeypatch, tmp_path, {"state": state, "prompts": []})), state
    # the filter fields and the Saved pane are there to be shown; no file form is drawn by the page
    card = _card(_render(monkeypatch, tmp_path, {"prompts": said}))
    assert 'id="pfsent"' in card and 'id="pfsaved"' in card and 'id="savedlist"' in card
    assert "<form" not in card and "<textarea" not in card


def test_the_tabs_never_shrink_into_the_count_line():
    """TD-3295: the heading's tabs box does not shrink, so its last tab's count cannot run under the count line;
    the summary's `.row.gap` gap stands between them and the count line gives way (ellipsis)."""
    css = re.sub(r"/\*.*?\*/", "", (UI / "static" / "app.css").read_text(encoding="utf-8"), flags=re.S)
    rules = {" ".join(sel.split()): body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)}
    tabs = rules[".ptabs"]
    assert "flex: none" in tabs and "min-width: 0" not in tabs
    count = rules[".prompts > summary #promptscount"]
    assert "min-width: 0" in count and "text-overflow: ellipsis" in count
    card = (UI / "templates" / "focus.html").read_text(encoding="utf-8")
    assert '<summary class="row gap"><span class="h2"{{ help_attr(\'prompts\') }}>Prompts</span>' in card
