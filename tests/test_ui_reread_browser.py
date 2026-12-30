# ruff: noqa: E501 — the page's and the driver's statements read as one line each
"""TD-3364 (TD-3348's build), design §4.5 *Responsiveness* rule 4: a re-read touches only what moved. On the seeded home of
`test_ui_page_bytes` at the live counts, in a browser: each case loads a page, answers the page's own `part=1` reads with
the home's answer as the case edits it, and counts what left the lists (a `MutationObserver`). A press is drawn by the
calls the click handler makes, in its order, with no request behind it."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_page_bytes import NOW, WAITING, _app, _home

pytestmark = pytest.mark.integration

TWO, THREE, ONE = (f"samscrape#TD-{n}" for n in (20200, 20400, 20800))  # In progress cards with board decides


def _seed(root: str):
    """The seeded home with board decides on three In progress cards: two, three and one of them."""
    repos, fleet, doing = _home(root)
    board = repos[root]["boards"]["boards"][0]
    # every other board item goes, so some of Up next's first thirty are plain cards
    items = board["items"] = [it for it in board["items"] if it["at"] % 2 == 0]
    for card, n in ((20200, 2), (20400, 3), (20800, 1)):
        for k in range(n):
            items.append(
                {
                    "at": card + k,
                    "text": f"decide 2026-12-15 — **Should TD-{card} go road {k}?** Either road is open. "
                    f"Context: TD-{card}. Due: {NOW.date().isoformat()}.",
                    "context": f"TD-{card}",
                    "kind": "decide",
                    "answers": ["Yes — go on", "No — stop"],
                    "due": NOW.date().isoformat(),
                    "refs": [f"TD-{card}"],
                    "key": f"board:d{card + k:07x}",
                    "due_tag": "due today",
                }
            )
    return repos, fleet, doing


@pytest.fixture
def served(tmp_path, monkeypatch):
    yield from _serve(_app(tmp_path, monkeypatch, home=_seed, waiting=WAITING))


INIT = r"""
(() => {
  window.WebSocket = class { constructor() { this.readyState = 0; } send() {} close() {} };
  const every = window.setInterval; window.setInterval = (f, ms, ...a) => (ms >= 10000 ? 0 : every(f, ms, ...a));
  let hidden = false;
  Object.defineProperty(document, "hidden", { get: () => hidden });
  const real = window.fetch.bind(window);
  const T = window.T = { sent: [], html: null, base: null, gate: null, left: [],
    real, hide: (v) => { hidden = v; document.dispatchEvent(new Event("visibilitychange")); },
    show: () => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })) };
  window.fetch = async (u, ...o) => {
    const s = String((u && u.url) || u);
    if (T.html === null || !/^\/(queue|card)/.test(s) || !s.includes("part=1")) return real(u, ...o);
    T.sent.push(s);
    const html = s.includes("open=up_next") && T.rest ? T.rest : T.html, g = s.includes("open=up_next") && T.restGate || T.gate;
    if (g) await g.p;
    return new Response(html, { status: 200, headers: { "Content-Type": "text/html" } });
  };
  const gate = () => { const g = {}; g.p = new Promise((r) => { g.open = r; }); return g; };
  T.shut = () => { T.gate = gate(); }; T.open = () => { const g = T.gate; T.gate = null; g.open(); };
  T.shutRest = () => { T.restGate = gate(); }; T.openRest = () => { const g = T.restGate; T.restGate = null; g.open(); };
  T.settle = () => new Promise((r) => setTimeout(r, 150));
  // the home's answer, as `edit` leaves it, is what every read gets from here
  T.put = (edit) => { const d = new DOMParser().parseFromString(T.base, "text/html"); if (edit) edit(d); T.html = d.body.innerHTML; };
  T.ready = async (path) => {
    T.base = await (await real(path)).text(); T.put(null);
    T.obs = new MutationObserver((ms) => ms.forEach((m) => m.removedNodes.forEach((n) => { if (n.nodeType === 1) T.left.push(n); })));
    T.obs.observe(document.querySelector("#queuelists, #cardlists"), { childList: true, subtree: true });
  };
  T.read = async () => { await AO.refreshInboxPage(); await T.settle(); };
  T.gone = () => { const g = T.left.map((n) => (n.matches(".qcard, .qpromote, .qdline, .qother") ? "whole " : "") + (n.dataset.card || n.dataset.key || n.className || n.tagName)); T.left = []; return g; };
  T.wholes = () => T.left.filter((n) => n.matches('.qgroup[data-group="up_next"]') || n.querySelector('.qgroup[data-group="up_next"]')).length;
  T.card = (id, root) => [...(root || document).querySelectorAll(".qgroup .qcard[data-card]")].find((c) => c.dataset.card === id);
  T.row = (c, msg) => [...c.querySelectorAll(".mailrow")].find((r) => r.dataset.msg === msg);
  T.msgs = (c) => [...c.querySelectorAll(".qsec-decide .mailrow")].map((r) => r.dataset.msg);
  // the Queue's ticket card (TD-3494) has no pill and no section heading: its block's word is what says it wants you
  T.look = (c) => { const p = c.querySelector(".qwpill") || (c.matches(".tkt.b-you") && c.querySelector(".qblock .qbword")), h = c.querySelector(".qsec-decide .qsech span[data-n]");
    return { pill: p ? p.textContent : "", hd: h ? h.textContent : "", status: c.dataset.status || "", wants: c.classList.contains("wants"),
      needs: c.classList.contains("edge-needs") }; };
  // a card's Decide block in the reading set to these items, its heading and pill the server's words for their number
  T.decides = (c, msgs) => {
    const s = c.querySelector(".qsec-decide"), rows = [...s.querySelectorAll(".mailrow")], like = rows[0], box = like.parentElement;
    const made = msgs.map((m) => { const n = (rows.find((r) => r.dataset.msg === m) || like).cloneNode(true); n.dataset.msg = m; return n; });
    rows.forEach((r) => r.remove()); made.forEach((n) => box.appendChild(n));
    if (c.matches(".tkt")) return;
    const h = s.querySelector(".qsech span[data-n]"); h.dataset.n = msgs.length; h.textContent = AO.qCountWords("decide", msgs.length);
    c.querySelector(".qwpill").textContent = AO.qPillText(msgs.length, 0);
  };
  // a reading that brings a plain card its first Decide item, as the card `from` draws one
  T.firstDecide = (d, id, from, msg) => {
    const c = T.card(id, d), f = T.card(from, d), s = f.querySelector(".qsec-decide").cloneNode(true);
    c.querySelector(".qbody").insertBefore(s, c.querySelector(".qbody > .qmatch"));
    c.querySelector(".qblock").replaceWith(f.querySelector(".qblock").cloneNode(true));
    [...c.classList].filter((x) => x.startsWith("b-")).forEach((x) => c.classList.remove(x)); c.classList.add("b-you");
    c.dataset.status = "needs you"; [...c.classList].filter((x) => /^(edge|st)-/.test(x)).forEach((x) => c.classList.remove(x));
    c.classList.add("edge-needs", "st-needs-you", "wants"); T.decides(c, [msg]);
  };
  // Up next's card at `from` moved before the one at `to` in the reading: its place, its node and every number
  T.move = (d, from, to) => {
    const cs = () => [...d.querySelectorAll("#qcards > .qcard[data-card]")], q = d.querySelector("#qcards"), c = cs();
    const a = c[from], b = c[to], order = JSON.parse(q.dataset.upnext).filter((x) => x !== a.dataset.card);
    order.splice(order.indexOf(b.dataset.card), 0, a.dataset.card); q.dataset.upnext = JSON.stringify(order);
    const rank = JSON.parse(q.dataset.uprank).filter((x) => x !== a.dataset.card);  // its key moved, so its place counts
    rank.splice(rank.indexOf(b.dataset.card), 0, a.dataset.card); q.dataset.uprank = JSON.stringify(rank);
    b.before(a); cs().forEach((x, i) => x.querySelectorAll(".qhead > .qplace, .qblock .qplace").forEach((p) => { p.textContent = p.textContent.replace(/\d+/, String(i + 1)); }));
  };
  T.plain = () => [...document.querySelectorAll("#qcards > .qcard[data-card]")].find((c) => !c.querySelector(".qsec-decide, .qsec-do, .qwpill")).dataset.card;
  // a board line decided: the item's keep, the pill and the row drawn, as the press and its answer draw them
  T.decide = (c, msg, until) => { const r = T.row(c, msg), text = "decided: Yes — landing on the board";
    AO.qcardOff(r, msg); AO.drawDecided(r, text); AO.drawOff(r);
    AO.inflight[msg] = { leaves: false, verb: "deciding…", kind: "decided", out: false, text, until: until || Date.now() + 60000 }; };
  T.done = (c, msg) => { const r = T.row(c, msg);
    AO.qcardOff(r, msg); AO.inflight[msg] = { leaves: true, verb: "done…", kind: "left", until: Date.now() + 60000 };
    AO.qPressDrawn(r); r.remove(); };
  T.lapse = (msg) => { AO.inflight[msg].until = Date.now() - 1; };
  T.bar = () => document.querySelector("#qbar").textContent.replace(/\s+/g, " ").trim();
  T.refresh = () => { const b = document.querySelector("#qbar button"); return !!b && b.offsetParent !== null && !b.disabled; };
})();
"""

RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, name, INIT = sys.argv[1], sys.argv[2], sys.stdin.read()
TWO, THREE, ONE = (f"samscrape#TD-{n}" for n in (20200, 20400, 20800))
CASES = {}
case = lambda f: CASES.setdefault(f.__name__, f)

def load(pg, path="/queue", part=None):
    pg.goto(url + path, wait_until="load")
    pg.evaluate("(p) => T.ready(p)", part or path + ("&" if "?" in path else "?") + "part=1" + ("&win=day" if "/queue" in path else ""))

def hover(pg, card):
    h = pg.locator(f'.qgroup .qcard[data-card="{card}"] .qtitle').first
    h.scroll_into_view_if_needed(); h.hover()

off = lambda pg: pg.mouse.move(2, 2)
card_path = lambda c: "/card/" + c.replace("#", "%23")

@case
def unchanged(pg):
    load(pg)
    first = pg.evaluate("async () => { await T.read(); return [T.gone(), T.bar()]; }")
    minute = pg.evaluate('''async () => { T.put((d) => d.querySelectorAll(".age[data-since]").forEach((x) => { x.textContent = "59m"; }));
      await T.read(); return T.gone(); }''')
    return {"first": first[0], "minute": minute}

@case
def one_card(pg):
    load(pg)
    edit = '''async (w) => { const id = T.plain(); T.put((d) => { T.card(id, d).querySelector(".qtitle").textContent = w; });
      T.base = T.html; await T.read();
      const g = T.gone().filter((x) => x !== "qplace"); await T.read();  // the new node is given the drawn place
      return { one: g.length === 1 && g[0] === "whole " + id, says: T.card(id).querySelector(".qtitle").textContent, again: T.gone() }; }'''
    move = '''async () => { const cs = (r) => [...r.querySelectorAll("#qcards > .qcard[data-card]")]; const was = cs(document).map((c) => c.dataset.card);
      T.put((d) => T.move(d, 9, 2));
      await T.read(); return { gone: T.gone(), bar: /1 card moved/.test(T.bar()), still: cs(document).map((c) => c.dataset.card).join() === was.join() }; }'''
    out = {"changed": pg.evaluate(edit, "other words"), "moved": pg.evaluate(move)}
    out["refresh"] = pg.evaluate('''async () => { document.querySelector("#qbar button").click(); await T.settle(); T.gone(); T.base = T.html; await T.read(); return T.gone(); }''')
    out["changed_after"] = pg.evaluate(edit, "more words")
    out["moved_after"] = pg.evaluate(move)
    return out

@case
def held(pg):
    load(pg)
    card = pg.evaluate("T.plain()")
    hover(pg, card)
    was = pg.evaluate('''async (id) => { T.put((d) => { T.card(id, d).querySelector(".qtitle").textContent = "held words"; });
      await T.read(); await T.read(); const c = T.card(id); return { waits: c.dataset.waits, drawn: c.querySelector(".qtitle").textContent === "held words" }; }''', card)
    off(pg)
    return {**was, "after": pg.evaluate("async (id) => { await T.settle(); return T.card(id).querySelector('.qtitle').textContent; }", card)}

# an Up next stub under a new id, its old one now a member of it: the two lists and the numbers, on the two roads that
# rewrite a stub's id (§4.5 screen 12 *The page holds both orders*). `_renamed` edits a reading so; `_after` reads the
# rest, moves a card below the renamed one and reads back both lists and every drawn card's number
RENAMED = '''(d, [old, neu]) => {
  const q = d.querySelector("#qcards");
  ["upnext", "uprank"].forEach((k) => { q.dataset[k] = JSON.stringify(JSON.parse(q.dataset[k]).map((x) => (x === old ? neu : x))); });
  if (q.dataset.past) q.dataset.past = JSON.stringify(JSON.parse(q.dataset.past).map((s) => (s.id === old ? { ...s, id: neu, ids: [neu, old] } : s)));
  const c = T.card(old, d); if (c) { c.dataset.card = neu; c.dataset.ids = neu + " " + old; }
}'''
LISTS = '''() => { const q = document.querySelector("#qcards"); return [JSON.parse(q.dataset.upnext), JSON.parse(q.dataset.uprank)]; }'''
NUMBERS = '''() => [...document.querySelectorAll("#qcards > .qcard[data-card]")].map((c) => { const b = c.querySelector(":scope > .qblock");
  return [c.dataset.card, b.classList.contains("b-next") ? Number(b.querySelector(".qbword").textContent)
    : Number((b.textContent.match(/No\\. (\\d+)/) || [])[1])]; })'''

def _rest_of(pg, names):
    pg.evaluate(f'''async (names) => {{ const html = await (await T.real("/queue?part=1&win=day&open=up_next")).text();
      const d = new DOMParser().parseFromString(html, "text/html"); ({RENAMED})(d, names); T.rest = d.body.innerHTML; }}''', names)

def _after(pg, names, was):
    old, neu = names
    pg.click("#qmore")
    pg.wait_for_function("() => !document.querySelector('#qcards').hasAttribute('data-past')")
    read = pg.evaluate(LISTS)
    pg.route("**/api/rank/move", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))
    want = [neu if x == old else x for x in was]
    k = want.index(neu) + 3  # a card below the renamed one goes up one: every number is counted again
    pg.evaluate("(id) => T.card(id).querySelector('.qdots .qmove[data-move=up]').click()", want[k])
    pg.wait_for_timeout(300)
    want[k - 1], want[k] = want[k], want[k - 1]
    moved, nums = pg.evaluate(LISTS), pg.evaluate(NUMBERS)
    return {"read": read == [[neu if x == old else x for x in was]] * 2, "moved": moved == [want, want],
            "drawn": len(nums) == len(was), "numbers": [n for n in nums if n[1] != want.index(n[0]) + 1][:3]}

def _stubbed(pg):
    load(pg)
    was = pg.evaluate(LISTS)
    old = pg.evaluate("() => JSON.parse(document.querySelector('#qcards').dataset.past)[3].id")
    assert was[0] == was[1] and old in was[0]  # one repo: the drawn order is the key order
    return [old, "samscrape#TD-99999"], was[0]

@case
def stub_retopped(pg):
    names, was = _stubbed(pg)
    _rest_of(pg, names)
    pg.evaluate(f"async (names) => {{ T.put((d) => ({RENAMED})(d, names)); await T.read(); }}", names)
    stub = pg.evaluate(LISTS) == [[names[1] if x == names[0] else x for x in was]] * 2
    return {"reread": stub, **_after(pg, names, was)}

@case
def rest_renames_a_stub(pg):
    names, was = _stubbed(pg)
    _rest_of(pg, names)
    return _after(pg, names, was)

@case
def stub_status(pg):
    load(pg)
    return pg.evaluate('''async () => {
      const id = T.plain(), look = () => { const c = T.card(id); return [c.dataset.status || "", [...c.classList].filter((x) => x.startsWith("st-")).sort().join(), (c.querySelector(".qright .qstatus") || {}).textContent || ""]; };
      const was = look();
      T.put((d) => { const q = d.querySelector("#qcards"), c = T.card(id, d), past = JSON.parse(q.dataset.past);
        past.unshift({ ...past[0], id, status: "stalled", msgs: [] }); q.dataset.past = JSON.stringify(past); c.remove(); });
      await T.read(); const stub = look();
      T.put(null); await T.read(); const back = look();
      return { stub: stub[0], changed: stub.join() !== was.join(), back: back.join() === was.join() }; }''')

@case
def first_decide(pg):
    load(pg)
    return pg.evaluate('''async (from) => { const id = T.plain(); T.put((d) => T.firstDecide(d, id, from, "m-new"));
      const el = T.card(id); await T.read(); const a = T.look(T.card(id)); T.gone(); await T.read();
      return { same: T.card(id) === el, look: a, again: T.gone(), still: T.look(T.card(id)).pill }; }''', ONE)

# a card's page's *About the question* panels, and where what lies under them starts
PANELS = '''() => ({ panels: document.querySelectorAll('.qaboutp').length,
  below: Math.round(document.querySelector('.qaboutp:last-of-type').getBoundingClientRect().bottom + scrollY) })'''

# a question answered elsewhere: its item and its panel gone from the reading
@case
def about_gone(pg):
    load(pg, card_path(THREE))
    pg.locator(".qaboutp").first.scroll_into_view_if_needed(); pg.locator(".qaboutp").first.hover()
    was = pg.evaluate(PANELS)
    gone = pg.evaluate('''async () => { const id = document.querySelector('.qaboutp').dataset.about;
      T.put((d) => { const c = d.querySelector('.qcard'); c.querySelector(`.qaboutp[data-about="${CSS.escape(id)}"]`).remove();
        T.row(c, id).closest('.qask').remove(); });
      await T.read(); return T.row(document.querySelector('.qcard'), id).classList.contains('qgone'); }''')
    off(pg)
    pg.evaluate("T.settle()")
    return {"item": gone, "stands": pg.evaluate(PANELS) == was, "panels": was["panels"]}

# a panel under the pointer keeps its words until the pointer leaves it
@case
def about_held(pg):
    load(pg, card_path(THREE))
    pg.locator(".qaboutp").first.scroll_into_view_if_needed(); pg.locator(".qaboutp .qpbox").first.hover()
    says = "() => document.querySelector('.qaboutp .qpbox').textContent.includes('new words')"
    pg.evaluate('''async () => { T.put((d) => { d.querySelector('.qaboutp .qpbox').textContent = 'new words'; });
      await T.read(); }''')
    held = pg.evaluate(says)
    off(pg)
    pg.evaluate("T.settle()")
    return {"held": held, "after": pg.evaluate(says)}

# *Something else…* open over a card that leaves the Queue: its words kept, its send disabled, and back again
@case
def box_left(pg):
    load(pg, card_path(THREE))
    pg.evaluate("() => { AO.compose({ row: document.querySelector('.qcard .mailrow').dataset.msg, id: 'person' }); }")
    pg.fill(".qsay textarea", "keep these words")
    look = '''() => ({ off: document.querySelector('.qsay button.primary').disabled,
      said: (document.querySelector('.qsay .cardleftw') || {}).textContent || '',
      words: document.querySelector('.qsay textarea').value })'''
    pg.evaluate('''async () => { T.put((d) => { d.querySelector('#cardfound').dataset.found = '';
      d.querySelector('.qgroup').remove(); }); await T.read(); }''')
    left = pg.evaluate(look)
    pg.press(".qsay textarea", "Control+Enter")
    pg.evaluate("T.settle()")
    after_keys = pg.evaluate(look)
    pg.evaluate("async () => { T.put(null); await T.read(); }")
    return {"left": left, "keys": after_keys == left, "back": pg.evaluate(look)}

def decide_twice(pg, card):
    return pg.evaluate('''async (id) => { const m = T.msgs(T.card(id)), n = m.length; T.decide(T.card(id), m[0]); const out = [T.look(T.card(id))];
      for (let i = 0; i < 2; i++) { await T.read(); out.push(T.look(T.card(id))); }
      return { n, looks: out, drawn: /decided: Yes/.test(T.row(T.card(id), m[0]).textContent) }; }''', card)

@case
def decide_queue(pg):
    load(pg)
    return decide_twice(pg, TWO)

@case
def decide_card(pg):
    load(pg, card_path(THREE))
    return decide_twice(pg, THREE)

@case
def press_then_new_ask(pg):
    out = {}
    for key, card in (("two", TWO), ("only", ONE)):
        load(pg)
        pressed = pg.evaluate("(id) => { const c = T.card(id); T.decide(c, T.msgs(c)[0]); return T.look(c); }", card)
        hover(pg, card)
        pg.evaluate('''async (id) => { T.put((d) => { const c = T.card(id, d); T.decides(c, [...T.msgs(c).slice(1), "m-new"]); }); await T.read(); }''', card)
        off(pg)
        out[key] = [pressed, pg.evaluate("async (id) => { await T.settle(); return T.look(T.card(id)); }", card)]
    return out

BACK = '''async () => { const cs = (r) => [...r.querySelectorAll("#qcards > .qcard[data-card]")], c = cs(document);
  const ids = T.ids = { on: c[3].dataset.card, other: c[4].dataset.card }; T.el = c[3];
  T.put((d) => { T.card(ids.on, d).querySelector(".qtitle").textContent = "on words"; T.card(ids.other, d).querySelector(".qtitle").textContent = "other words";
    T.move(d, 12, 0); }); return ids; }'''
SAW = '''async () => { await T.settle(); const c = T.card(T.ids.on), w = T.wholes();
  return { same: c === T.el, waits: c.dataset.waits === "1", on: c.querySelector(".qtitle").textContent === "on words",
    other: T.card(T.ids.other).querySelector(".qtitle").textContent === "other words", moved: /1 card moved/.test(T.bar()), wholes: w }; }'''

@case
def return_to_tab(pg):
    out = {}
    for key in ("hold", "waited", "gone_again", "none", "hidden"):
        load(pg)
        ids = pg.evaluate(BACK)
        pg.evaluate("T.shut()")
        if key == "waited":
            pg.evaluate("() => { AO.refreshInboxPage(); }")
        if key == "hidden":
            pg.evaluate("() => { AO.refreshInboxPage(); T.hide(true); }")
        else:
            pg.evaluate("() => { T.hide(true); T.hide(false); }")
        if key in ("hold", "waited", "gone_again"):
            hover(pg, ids["on"])
        if key == "gone_again":
            off(pg)
        pg.evaluate("T.open()")
        out[key] = pg.evaluate(SAW)
    return out

@case
def one_return(pg):
    load(pg)
    stored = '''(past) => { const c = [...document.querySelectorAll("#qcards > .qcard[data-card]")][8], id = past || c.dataset.card;
      sessionStorage.setItem("qcardfrom", JSON.stringify({ card: id, group: "up_next", top: 300, after: [] })); return id; }'''
    top = "(id) => Math.round(T.card(id).getBoundingClientRect().top)"
    card = pg.evaluate(stored, None)
    got = pg.evaluate("async () => { T.hide(true); T.hide(false); T.show(); await T.settle(); await T.settle(); return [T.sent.length, T.wholes()]; }")
    out = {"plain": {"sent": got[0], "wholes": got[1], "top": pg.evaluate(top, card)}}
    for key in ("own_first", "rest_first"):
        load(pg)
        pg.evaluate("async () => { T.rest = await (await T.real('/queue?part=1&win=day&open=up_next')).text(); T.sent = []; T.left = []; T.shut(); T.shutRest(); }")
        card = pg.evaluate("() => JSON.parse(document.querySelector('#qcards').dataset.past)[5].id")
        pg.evaluate(stored, card)
        pg.evaluate("() => { T.hide(true); T.hide(false); T.show(); }")
        for gate in (("T.open()", "T.openRest()") if key == "own_first" else ("T.openRest()", "T.open()")):
            pg.evaluate("async () => { " + gate + "; await T.settle(); await T.settle(); }")
        got = pg.evaluate("() => [T.sent.filter((s) => s.includes('open=up_next')).length, T.sent.length, T.wholes()]")
        out[key] = {"rest": got[0], "sent": got[1], "wholes": got[2], "top": pg.evaluate(top, card)}
    return out

@case
def done_never_lands(pg):
    out = {}
    for key, path in (("queue", "/queue"), ("card", card_path(TWO))):
        load(pg, path)
        out[key] = pg.evaluate('''async (id) => { const m = T.msgs(T.card(id))[0], was = T.look(T.card(id)).pill; T.done(T.card(id), m);
          await T.read(); const within = [T.look(T.card(id)).pill, T.refresh()];
          T.lapse(m); await T.read(); const past = [T.look(T.card(id)).pill, T.refresh(), /1 new (ask|item)/.test(T.bar())];
          document.querySelector("#qbar button").click(); await T.settle(); const r = T.row(T.card(id), m);
          return { was, within, past, back: !!r && !!r.querySelector("button:not([disabled])") }; }''', TWO)
    return out

@case
def decide_never_lands(pg):
    load(pg)
    return pg.evaluate('''async (id) => { const first = T.look(T.card(id)), m = T.msgs(T.card(id))[0]; T.decide(T.card(id), m); await T.read();
      T.lapse(m); await T.read(); const c = T.card(id), r = T.row(c, m), look = T.look(c); T.gone(); await T.read();
      return { same: JSON.stringify(look) === JSON.stringify(first), answers: !/decided: Yes/.test(r.textContent) && !!r.querySelector("button:not([disabled])"), again: T.gone() }; }''', TWO)

@case
def pressed_then_stub(pg):
    load(pg)
    return pg.evaluate('''async (from) => { const id = T.plain(); T.put((d) => T.firstDecide(d, id, from, "m-new")); await T.read();
      document.querySelector("#qbar button").click(); await T.settle();  // the new item is drawn by Refresh
      T.decide(T.card(id), "m-new"); const was = T.look(T.card(id));
      T.put((d) => { const q = d.querySelector("#qcards"), past = JSON.parse(q.dataset.past); past.unshift({ ...past[0], id, status: "needs you", msgs: ["m-new"] });
        q.dataset.past = JSON.stringify(past); T.card(id, d).remove(); });
      await T.read(); return { stands: JSON.stringify(T.look(T.card(id))) === JSON.stringify(was), pill: was.pill }; }''', ONE)

@case
def held_refusal(pg):
    load(pg)
    return pg.evaluate('''async (id) => { const m = T.msgs(T.card(id))[0], line = (root) => T.row(T.card(id, root), m).querySelector(".rowerr");
      T.put((d) => { const e = line(d); e.hidden = false; e.textContent = "not decided: the board moved";
        Object.assign(e.dataset, { op: "op-1", words: "the board moved", sent: "", changed: "", answers: "", actor: "person" }); }); await T.read();
      const says = () => /the board moved/i.test(T.row(T.card(id), m).textContent); const drawn = says();
      AO.opEndsLines({ id: "op-2", target: m }); const ended = !says();
      await T.read(); const again = says(); T.gone(); await T.read(); return { drawn, ended, again, gone: T.gone() }; }''', TWO)

@case
def picks_and_address(pg):
    load(pg)
    find = pg.evaluate('''async () => { const f = document.querySelector("#qfind, [data-qfind], input[type=search]"); f.value = "TD-20200"; f.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 900)); const off = document.querySelectorAll(".qcard.qoff").length; T.gone(); await T.read(); return { off: off > 0, gone: T.gone() }; }''')
    load(pg, "/queue")
    line = pg.evaluate('''async () => { const l = document.querySelector(".qdline[data-key]"), k = l.dataset.key, of = (r) => [...r.querySelectorAll(".qdline[data-key]")].find((x) => x.dataset.key === k);
      T.put((d) => { of(d).querySelector(".qtitle").textContent = "line words"; }); await T.read(); const a = of(document).querySelector(".qtitle").textContent;
      T.put(null); await T.read(); return { drew: a === "line words", back: of(document).querySelector(".qtitle").textContent !== "line words" }; }''')
    return {"find": find, "line": line}

@case
def selection(pg):
    load(pg)
    return pg.evaluate('''async (id) => { const w = document.createTreeWalker(T.row(T.card(id), T.msgs(T.card(id))[0]).querySelector(".body, .sentence, .subj"), NodeFilter.SHOW_TEXT);
      let n; do { n = w.nextNode(); } while (n && n.data.trim().length < 8); const s = getSelection(); s.setBaseAndExtent(n, 0, n, 8); const was = s.toString();
      T.put((d) => d.querySelectorAll(".age[data-since]").forEach((x) => { x.textContent = "59m"; })); await T.read();
      return { kept: s.toString() === was && was.length === 8, there: n.isConnected, gone: T.gone() }; }''', TWO)

@case
def localtime(pg):
    load(pg, card_path(TWO))
    return pg.evaluate('''async (id) => { const m = T.msgs(T.card(id))[0], of = () => T.row(T.card(id), m), at = () => of().querySelector(".localtime");
      T.put((d) => { const t = document.createElement("span"); t.className = "localtime"; t.dataset.at = t.textContent = "2026-12-16T08:00:00Z"; T.row(T.card(id, d), m).append(" ", t); });
      await T.read(); const row = of(), was = at().dataset.at; await new Promise((r) => setTimeout(r, 1300)); const ticked = at().textContent !== was;
      T.gone(); await T.read(); return { ticked, same: of() === row, gone: T.gone() }; }''', TWO)

@case
def compared(pg):
    load(pg, card_path(TWO))
    return pg.evaluate('''async () => { const make = (h) => { const d = document.createElement("div"); d.innerHTML = h; return d.firstElementChild; };
      const c = (cls, place) => make(`<div class="${cls}"><div class="qhead"><span class="qplace">${place}</span><b>t</b></div></div>`);
      const eq = (a, b) => AO.compared(a) === AO.compared(b), kept = c("qcard  g-x qoff", 3); AO.compared(kept);
      const later = new Date(Date.now() + 30 * 86400000).toISOString();  // days ahead on any day, so it counts in days
      const end = (t) => make(`<div><span class="endsin" data-deadline="${later}" data-lead=": its reason ends in ">${t}</span></div>`);
      const live = end("x").firstElementChild, gone = live.cloneNode(true); gone.dataset.deadline = "2020-01-01T00:00:00Z"; document.body.append(live, gone);
      await new Promise((r) => setTimeout(r, 1300));
      return { place: eq(c("qcard g-x", 3), c("qcard g-x", 4)), off: eq(c("qcard  g-x qoff", 3), c("qcard  g-x", 3)), other: eq(c("qcard g-x", 3), c("qcard g-y", 3)),
        untouched: kept.className, ends: eq(end("a"), end("b")), ticks: /^: its reason ends in \\d+d$/.test(live.textContent), past: gone.textContent }; }''')

# the words box holds Refresh, and its words live through a press on it
@case
def say_refresh(pg):
    load(pg)
    pg.evaluate("(id) => { const r = T.card(id).querySelector('.mailrow'); r.querySelector('[data-act$=\"reply\"]').click(); }", ONE)
    pg.wait_for_selector(".qsay")
    pg.fill(".qsay textarea", "keep these words")
    held = pg.evaluate('''async (id) => { T.put((d) => { T.card(id, d).querySelector(".qtitle").textContent = "moved on"; T.move(d, 9, 2); });
      await T.read(); const b = document.querySelector("#qrefresh"); const off = b.disabled && !b.hidden; b.click(); await T.settle();
      return { off, box: !!document.querySelector(".qsay") }; }''', TWO)
    words = pg.input_value(".qsay textarea")
    pg.click(".qsay button.ghost")
    return {**held, "words": words, "after": pg.evaluate("!document.querySelector('#qrefresh').disabled")}

# a press on another question refused while the words box is open (§4.5 *The buttons*): the box and its words stay, and
# the values that waited are drawn round it, the counts, the bar and the reason among them
@case
def say_refused(pg):
    load(pg)
    pg.evaluate("(id) => T.card(id).querySelector('.mailrow [data-act$=reply]').click()", TWO)
    pg.wait_for_selector(".qsay")
    pg.fill(".qsay textarea", "keep these words")
    got = pg.evaluate('''async (id) => { const other = T.card(id).querySelectorAll(".mailrow")[1].dataset.msg;
      T.put((d) => { const c = T.card(id, d); c.querySelector(".qtitle").textContent = "moved on";
        T.row(c, other).append("refused here");
        c.querySelector(".qsaid").innerHTML = '<b class="qwhy1">It waits until Dec 19</b>';
        c.querySelector(".qtally").innerHTML = '<a class="qcount">3 of 4 done</a><a class="qnotesn">4 notes</a>';
        const bar = c.querySelector(":scope > .qtrack"); bar.hidden = false; bar.innerHTML = '<u style="width: 75%"></u>'; });
      const btn = T.row(T.card(id), other).querySelector("button:not([hidden])"); btn.focus();
      await T.read(); const held = T.card(id).querySelector(".qtitle").textContent !== "moved on";
      btn.focus(); document.dispatchEvent(new CustomEvent("ao:refused", { detail: { card: id } })); await T.settle();
      const c = T.card(id), bar = c.querySelector(":scope > .qtrack");
      return { held, title: c.querySelector(".qtitle").textContent, other: T.row(c, other).textContent.includes("refused here"),
        said: c.querySelector(".qsaid").textContent, tally: c.querySelector(".qtally").textContent,
        bar: !bar.hidden && bar.firstElementChild.style.width, box: !!c.querySelector(".qsay") }; }''', TWO)
    got["words"] = pg.input_value(".qsay textarea") if got["box"] else ""
    return got

# every proxy of a card's ⋯ menus beside the control it presses
PROXIES = '''(id) => (T.card(id).querySelectorAll("details.qdots:not(.qhid)").forEach((d) => AO.fillMenu(d)),
  [...T.card(id).querySelectorAll(".qproxy")]).map((p) => {
  const x = T.row(T.card(id), p.dataset.pxMsg).querySelector(`[data-px="${p.dataset.px}"]:not(.qproxy)`);
  return [p.textContent.trim(), x ? x.dataset.pxl : null]; })'''

# the two boxes of `id`'s card marked, and every press of a row's own control caught and recorded in `hit`
SPY = '''(id) => { window.hit = [];
  T.card(id).querySelectorAll(".qask.boxed > details.qdots").forEach((d, i) => { d.dataset.probe = i; });
  document.addEventListener("click", (e) => { const x = e.target.closest("[data-px]:not(.qproxy)");
    if (!x) return; e.preventDefault(); e.stopImmediatePropagation();
    window.hit.push([x.closest(".mailrow").dataset.msg, x.dataset.pxl]); }, true); }'''

# a second question reaches a one-question card: the drawn question keeps its ⋯ controls
@case
def second_question(pg):
    load(pg)
    before = pg.evaluate(PROXIES, ONE)
    pg.evaluate('''async (id) => { T.put((d) => { const c = T.card(id, d), q = c.querySelector(".qask"), n = q.cloneNode(true);
      n.querySelector(".mailrow").dataset.msg = "m-new"; q.classList.add("boxed"); n.classList.add("boxed"); q.after(n);
      c.querySelectorAll(".qhead .qproxy").forEach((p) => p.remove()); }); await T.read(); }''', ONE)
    after = pg.evaluate(PROXIES, ONE)
    return {"some": bool(before), "kept": after == before, "asks": pg.evaluate("(id) => T.card(id).querySelectorAll('.qask').length", ONE)}

# a row swapped with another control first in it: each ⋯ item presses the control it names
@case
def renumbered(pg):
    load(pg)
    pg.evaluate(PROXIES, TWO)  # its ⋯ opened before the re-read: the patch keeps its names right (TD-4342)
    pg.evaluate('''async (id) => { T.put((d) => { const r = T.card(id, d).querySelector(".mailrow");
      const xs = [...r.querySelectorAll("[data-px]")]; xs.forEach((x) => { x.dataset.px = String(Number(x.dataset.px) + 1); });
      const b = d.createElement("button"); b.className = "btn sm qhid"; b.dataset.px = "0"; b.dataset.pxl = "Lift the hold"; b.textContent = "Lift the hold";
      xs[0].before(b); }); await T.read(); }''', TWO)
    got = pg.evaluate(PROXIES, TWO)
    return {"named": all(a == b for a, b in got), "lift": "Lift the hold" in [a for a, _ in got]}

# Up next's numbers all raised by one: no card is replaced
@case
def renumber_all(pg):
    load(pg)
    return pg.evaluate('''async () => { await T.read(); T.gone(); let n = 0;
      T.put((d) => d.querySelectorAll("#qcards .qblock .qplace").forEach((x) => { x.textContent = x.textContent.replace(/\\d+/, (v) => { n += 1; return String(Number(v) + 1); }); }));
      await T.read(); return { numbered: n > 1, gone: T.gone() }; }''')

# the pointer and the focus off every card, which holds no card against a patch
def let_go(pg):
    pg.mouse.move(2, 2)
    pg.evaluate("() => document.activeElement.blur()")

# a box of a card with two questions: its ⋯ opened by a press, `Enter` and the arrows lists one set of names, and each
# presses its own box's control (TD-4342). The controls are caught before they act: what is under test is which is pressed
@case
def box_menu(pg):
    out = {}
    for how in ("press", "Enter", "ArrowDown"):
        load(pg)
        pg.evaluate(SPY, TWO)
        for i in (0, 1):
            mark = pg.locator(f'[data-probe="{i}"] > summary')
            want = pg.evaluate("(i) => [...document.querySelectorAll(`[data-probe='${i}'] ~ .qmail [data-px]`)]"
                               ".map((x) => [x.closest('.mailrow').dataset.msg, x.dataset.pxl])", str(i))
            listed = []
            for k in range(len(want)):
                if how == "press":
                    mark.click()
                else:
                    mark.focus()
                    pg.keyboard.press(how)
                names = pg.locator(f'[data-probe="{i}"] .menu [role="menuitem"]')
                listed = names.all_inner_texts()
                pg.evaluate("() => { window.hit = []; }")
                names.nth(k).click()
                out.setdefault("hit", []).append(pg.evaluate("window.hit") == [want[k]])
            said = mark.get_attribute("aria-label").removeprefix("more: ").split(", ")
            out.setdefault("same", []).append(bool(want) and listed == [n for _, n in want] == said)
    return {"same": all(out["same"]), "hit": bool(out["hit"]) and all(out["hit"])}

# the row swapped: a ⋯ whose item has no names left is hidden, and one never opened lists the new row's
@case
def menu_emptied(pg):
    load(pg)
    pg.evaluate(SPY, TWO)
    pg.locator('[data-probe="0"] > summary').click()
    pg.keyboard.press("Escape")
    let_go(pg)  # a card the person is on holds (§4.5 screen 12)
    pg.evaluate('''async (id) => { T.put((d) => { const [a, b] = T.card(id, d).querySelectorAll(".qask.boxed .mailrow");
      a.querySelectorAll("[data-px]").forEach((x) => x.remove());
      const x = b.querySelector("[data-px]"); x.dataset.pxl = "A new name"; x.textContent = "A new name"; });
      await T.read(); }''', TWO)
    got = pg.evaluate('''(id) => [...T.card(id).querySelectorAll(".qask.boxed > details.qdots")].map((d) =>
      [d.hidden, d.querySelector("summary").getAttribute("aria-label")])''', TWO)
    mark = pg.locator(f'.qcard[data-card="{TWO}"] .qask.boxed > details.qdots').nth(1)
    mark.locator("summary").click()
    return {"hidden": [h for h, _ in got], "emptied": got[0][1] == "more: ", "renamed": "A new name" in got[1][1],
            "listed": "A new name" in mark.locator('[role="menuitem"]').all_inner_texts()}

# a question's ⋯ opened and closed on the card's page is no change to its re-read. A one-question card's is its
# header's, which the re-read compares whole (`AO.sameDrawn`): a change swaps it for a new node
@case
def menu_on_card_page(pg):
    load(pg, card_path(ONE))
    pg.evaluate("async () => { await T.read(); T.gone(); }")
    mark = pg.locator(".qcard > .qhead .qright > details.qdots")
    mark.locator("summary").click()
    built = mark.locator(".qproxy").count()
    # taken before the menu closes: the page patches the reading it holds as soon as the card is let go
    pg.evaluate('() => { T.qright = document.querySelector(".qcard > .qhead .qright"); }')
    pg.keyboard.press("Escape")
    let_go(pg)
    # another word of the header moves, so the re-read is patched in: the ⋯'s part of it is not swapped
    got = pg.evaluate('''async () => { T.put((d) => { d.querySelector(".qcard > .qhead .qtitle").textContent = "other words"; }); await T.read();
      return { patched: document.querySelector(".qcard > .qhead .qtitle").textContent === "other words", kept: T.qright.isConnected }; }''')
    return {"built": built > 0, "open": mark.get_attribute("open"), **got}

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    got = CASES[name](pg)
    b.close()
print(json.dumps({"got": got, "errs": errs}))
"""


def _look(pill: str, hd: str, on: bool = True) -> dict:
    return {"pill": pill, "hd": hd, "status": "needs you" if on else "", "wants": on, "needs": on}


YOU = _look("You", "")  # the ticket card, on the Queue and its own page: its block, and no section heading
CHANGED = {"one": True, "again": []}
PATCHED = {"same": True, "waits": True, "on": False, "other": True, "moved": True, "wholes": 0}
LET_GO = {**PATCHED, "waits": False, "on": True}
WHOLE = {"same": False, "waits": False, "on": True, "other": True, "moved": False, "wholes": 1}
TKT_NEVER = {"was": "You", "within": ["You", False], "past": ["You", True, True], "back": True}

EXPECTED = {
    "unchanged": {"first": [], "minute": []},
    "one_card": {
        "changed": {**CHANGED, "says": "other words"},
        "moved": {"gone": [], "bar": True, "still": True},
        "refresh": [],
        "changed_after": {**CHANGED, "says": "more words"},
        "moved_after": {"gone": [], "bar": True, "still": True},
    },
    "held": {"waits": "1", "drawn": False, "after": "held words"},
    "say_refresh": {"off": True, "box": True, "words": "keep these words", "after": True},
    "say_refused": {
        "held": True,
        "title": "moved on",
        "other": True,
        "said": "It waits until Dec 19",
        "tally": "3 of 4 done4 notes",
        "bar": "75%",
        "box": True,
        "words": "keep these words",
    },
    "about_gone": {"item": True, "stands": True, "panels": 3},
    "about_held": {"held": False, "after": True},
    "box_left": {
        "left": {"off": True, "said": "the card has left the Queue", "words": "keep these words"},
        "keys": True,
        "back": {"off": False, "said": "", "words": "keep these words"},
    },
    "second_question": {"some": True, "kept": True, "asks": 1},
    "renumbered": {"named": True, "lift": True},
    "box_menu": {"same": True, "hit": True},
    "menu_emptied": {"hidden": [True, False], "emptied": True, "renamed": True, "listed": True},
    "menu_on_card_page": {"built": True, "open": None, "patched": True, "kept": True},
    "renumber_all": {"numbered": True, "gone": []},
    "stub_status": {"stub": "stalled", "changed": True, "back": True},
    "stub_retopped": {"reread": True, "read": True, "moved": True, "drawn": True, "numbers": []},
    "rest_renames_a_stub": {"read": True, "moved": True, "drawn": True, "numbers": []},
    # the pill and the look are the reading's; the item and its block are drawn by Refresh
    "first_decide": {"same": True, "look": YOU, "again": [], "still": "You"},
    "decide_queue": {"n": 2, "looks": [YOU, YOU, YOU], "drawn": True},
    "decide_card": {"n": 3, "looks": [YOU, YOU, YOU], "drawn": True},
    # the new ask waits for Refresh, and the block says You while the reading has one
    "press_then_new_ask": {
        "two": [YOU, YOU],
        "only": [_look("", "", False), YOU],
    },
    "one_return": {
        "plain": {"sent": 1, "wholes": 1, "top": 300},
        "own_first": {"rest": 1, "sent": 2, "wholes": 1, "top": 300},
        "rest_first": {"rest": 1, "sent": 2, "wholes": 1, "top": 300},
    },
    "done_never_lands": {"queue": TKT_NEVER, "card": TKT_NEVER},
    "decide_never_lands": {"same": True, "answers": True, "again": []},
    "pressed_then_stub": {"stands": True, "pill": ""},
    "held_refusal": {"drawn": True, "ended": True, "again": True, "gone": []},
    "picks_and_address": {"find": {"off": True, "gone": []}, "line": {"drew": True, "back": True}},
    "localtime": {"ticked": True, "same": True, "gone": []},
    "selection": {"kept": True, "there": True, "gone": []},
    "compared": {
        "place": True,
        "off": True,
        "other": False,
        "untouched": "qcard  g-x qoff",
        "ends": True,
        "ticks": True,
        "past": "",
    },
}


def _run(browser_python, served, name) -> dict:
    p = subprocess.run(
        [browser_python, "-c", RUN, served, name], input=INIT, capture_output=True, text=True, timeout=240
    )
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    return out["got"]


@pytest.mark.parametrize("name", EXPECTED)
def test_a_reread(served, browser_python, name):
    assert _run(browser_python, served, name) == EXPECTED[name]


def test_a_return_to_the_tab_is_whole_only_where_no_hold_began(served, browser_python):
    got = _run(browser_python, served, "return_to_tab")
    assert got["hold"] == PATCHED and got["waited"] == PATCHED
    # gone off the card again before the answer: still a patch, the card it left patched with the rest
    assert {**got["gone_again"], "same": True} == LET_GO
    assert got["none"] == WHOLE and got["hidden"] == WHOLE
