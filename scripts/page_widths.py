#!/usr/bin/env python3
"""Every page read at a phone's, a tablet's and a desk's width (design §4.5 *Widths*, *How it is checked*; TD-3170).

Opens each page of a running UI in a headless browser at four windows — 390 x 844, 844 x 390 and 820 x 1180 with
touch, 1440 x 900 with a mouse — in both themes, and at the narrowest window of each shape (360, 721 and 1101 px
wide, 800 high, with touch, in one theme), and prints what breaks the rules a machine can read:

- a page wider than its window, by how much, and what sticks out;
- text of over twelve characters in a box under three characters wide;
- on a touch window, a field under 16 px of type or 40 px of height, a press area under 40 px of height (probed with
  `elementFromPoint` above and below the control's middle, at most forty of a class on a page, with a line for how many
  it passed over; a link inside a sentence is left out, but in the settings area), and two press areas that overlap.

The narrowest windows are read for the first two alone, which depend on the room and nothing else.

    python scripts/page_widths.py http://127.0.0.1:<port>                 # a scratch home's (scripts/look_home.py)
    python scripts/page_widths.py http://127.0.0.1:<port> --page /tools   # that page alone; again for more

The pages are those with an address of their own (`PAGES`), and one each of a repo's, a team's, a built-in set's, a
card's, a message's, a session's (Focus) and a transcript's, found from the links the pages carry; a kind no page
links to is told as not read. It sends GETs alone: any other request a page's scripts make is dropped. It never tells
the home that a person is looking, which would hold their notes back (§4.10 *Looking*): the page's event stream is never
opened, and the `watching` its count reads carry is taken out. Focus is left out unless the address is a loopback port
that is not the installed unit's, since a Focus that is looked at marks its session seen (§4.2).

Each page's shot goes to a directory of the run's own under `$SHIFTLEAD_SCRATCH/shots/`. Exit 0 with nothing found, 1
with findings, 2 where it could not read (no Playwright, no browser, or a page that did not load).

It needs Playwright and its Chromium: `scripts/smoke.py --setup`, run once by hand, makes a venv that has both, so
`~/.local/share/shiftlead-smoke/bin/python scripts/page_widths.py …` runs it.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke  # noqa: E402 — the installed unit's address and the venv that has Playwright

PAGES = ("/", "/inbox", "/queue", "/spend", "/new", "/settings", "/tools", "/flows", "/briefs", "/help")
# one page of each kind, by the links the pages above carry. The settings rail's own link is the last resort for a
# team's and a set's: it opens the first of them
KINDS = (
    ("a repo's page", r"/repo/[^/?#]+", None),
    ("a team's page", r"/teams/[^/?#]+", "/teams"),
    ("a built-in set's page", r"/builtins/[^/?#]+", "/builtins"),
    ("a card's page", r"/card/[^/?#]+", None),
    ("a message's page", r"/inbox/[^/?#]+", None),
    ("a session's page (Focus)", r"/focus/[^/?#]+", None),
    ("a transcript", r"/transcript/[^/?#]+", None),
)
FOCUS = "a session's page (Focus)"
WINDOWS = ((390, 844, True), (844, 390, True), (820, 1180, True), (1440, 900, False))  # width, height, touch
NARROWEST = ((360, 800, True), (721, 800, True), (1101, 800, True))  # each shape's, for the room's two readings
THEMES = ("light", "dark")
LOOPBACK = ("127.0.0.1", "localhost", "::1")
ROUTE_PORT = 8766  # service.DEFAULT_ROUTE_PORT: the live UI's other listener on the home

TEXT_OVER = 12  # characters a box's text must pass before its width is asked
CHARS_WIDE = 3  # and the characters it must have room for
FIELD_TYPE = 16  # px
PRESS = 40  # px
SLACK = 1  # px a press area or a field may read under its size: probed a pixel at a time, at a fraction's offset
OF_A_CLASS = 40  # press areas probed of one class on a page
LOAD_BOUND = 30.0  # seconds
WIDER = "wider than its window"
UNPROBED = "not probed"  # no fault: told under a page's findings and counted in none
SHOT_HEIGHT = 8000  # px of a page a shot holds
FOCUS_TRIES = 20  # Focus pages whose HTML is asked for a transcript's link

# What a page's reading functions share. A control's key is its tag and classes: the "class" of the forty, and what
# like findings are grouped by.
LIB = (
    f"const OVER = {TEXT_OVER}, ACROSS = {CHARS_WIDE}, PRESS = {PRESS}, MOST = {OF_A_CLASS};"
    + r"""
const SEL = 'a[href], button, summary, input:not([type=hidden]), select, textarea, [tabindex="0"], [role=button],'
  + ' [role=tab], [role=menuitem], [role=switch], [role=link]';
const FIELD = 'select, textarea, input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=range])'
  + ':not([type=button]):not([type=submit]):not([type=reset]):not([type=file]):not([type=color]):not([type=image])';
const shown = (e) => {
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && e.checkVisibility({ checkVisibilityCSS: true });
};
const key = (e) => e.tagName.toLowerCase() + (e.id && !/\d/.test(e.id) && !e.classList.length ? '#' + e.id : '')
  + [...e.classList].sort().map((c) => '.' + c).join('');
const words = (s) => (s || '').replace(/\s+/g, ' ').trim();
const said = (e) => words(e.getAttribute('aria-label') || e.innerText || e.getAttribute('placeholder')
  || e.getAttribute('title') || e.name || e.id).slice(0, 40);
const blockOf = (e) => {
  while (e && ['inline', 'contents'].includes(getComputedStyle(e).display)) e = e.parentElement;
  return e;
};
const hiddenAway = (e) => {  // words for a screen reader alone: a 1 px or clipped box
  for (; e && e !== document.body; e = e.parentElement) {
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (s.position === 'absolute' && (s.clipPath !== 'none' || s.clip !== 'auto' || (r.width <= 1 && r.height <= 1)))
      return true;
  }
  return false;
};
"""
)

# The document's width, and the outermost thing that reaches furthest past the window's edge
WIDE = (
    "(width) => {"
    + LIB
    + r"""
  const doc = document.documentElement.scrollWidth, at = document.documentElement.scrollLeft;
  if (doc <= width) return { doc, what: null };
  const cut = (e) => {
    for (let p = e.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement)
      if (getComputedStyle(p).overflowX !== 'visible') return true;
    return false;
  };
  let far = null, right = width + 0.5;
  for (const e of document.body.querySelectorAll('*')) {
    const r = e.getBoundingClientRect();
    if (r.right + at > right && shown(e) && !cut(e)) { right = r.right + at + 0.5; far = e; }
  }
  return { doc, what: far ? key(far) : null };
}"""
)

# Each box with text of its own, its characters, and how many of its font's it has room for across
BOXES = (
    "() => {"
    + LIB
    + r"""
  const text = new Map();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const s = words(n.data), p = n.parentElement;
    if (!s || !p || p.closest('script, style, noscript, template, svg, option, textarea, .xterm')) continue;
    if (!p.checkVisibility({ checkVisibilityCSS: true })) continue;
    const box = blockOf(p);
    if (box) text.set(box, (text.has(box) ? text.get(box) + ' ' : '') + s);
  }
  const pen = document.createElement('canvas').getContext('2d'), out = [];
  for (const [e, s] of text) {
    if (s.length <= OVER) continue;
    const c = getComputedStyle(e), size = parseFloat(c.fontSize);
    if (!size) continue;
    const room = e.getBoundingClientRect().width - ['paddingLeft', 'paddingRight', 'borderLeftWidth',
      'borderRightWidth'].reduce((t, k) => t + (parseFloat(c[k]) || 0), 0);
    if (room > size * ACROSS * 2) continue;  // no character is twice its type's size across
    pen.font = `${c.fontStyle} ${c.fontWeight} ${c.fontSize} ${c.fontFamily}`;
    if (hiddenAway(e)) continue;
    out.push({ key: key(e), text: s.slice(0, 40), chars: s.length, room, ch: pen.measureText('0').width });
  }
  return out;
}"""
)

# Each field's type and height. The terminal's own hidden input is no field
FIELDS = (
    "() => {"
    + LIB
    + r"""
  return [...document.querySelectorAll(FIELD)].filter((e) => shown(e) && !e.closest('.xterm')).map((e) => ({
    key: key(e), text: said(e), type: parseFloat(getComputedStyle(e).fontSize),
    height: e.getBoundingClientRect().height,
    several: e.tagName === 'TEXTAREA' || (e.tagName === 'SELECT' && (e.multiple || e.size > 1)),
  }));
}"""
)

# Each control that takes a press: the height found by probing, null where it was not probed or something else lies
# over its middle, and where its area lies, for the overlaps
PRESSES = (
    "() => {"
    + LIB
    + r"""
  const inSentence = (e) => {  // a link in a run of words, which keeps its line; in the settings area none is
    if (e.tagName !== 'A' || e.closest('.setarea') || getComputedStyle(e).display !== 'inline') return false;
    const block = blockOf(e), walk = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    let s = '';
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      const p = n.parentElement, c = p.closest(SEL);
      // a control's own words are not the sentence's; a row that takes focus and holds the block is no such control
      if ((!c || c.contains(block)) && blockOf(p) === block && p.checkVisibility()) s += ' ' + n.data;
    }
    return (s.match(/\p{L}{2,}/gu) || []).length >= 3;
  };
  const owner = (e) => {  // the control a press on e works
    const c = e && e.closest(SEL + ', label');
    return c && c.tagName === 'LABEL' ? c.control : c;
  };
  const tick = (e) => e.tagName === 'INPUT' && ['checkbox', 'radio'].includes(e.type);
  const parts = (e) => [e, ...(tick(e) ? e.labels || [] : [])].filter(shown);
  const boxes = (e) => {  // where a press lands, in the window's px: its boxes and an ::after's or ::before's
    const inline = getComputedStyle(e).display === 'inline';
    const out = [...(inline ? e.getClientRects() : [e.getBoundingClientRect()])]
      .map((r) => [r.left, r.top, r.right, r.bottom]);
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (s.position !== 'static' && !inline) for (const side of ['::after', '::before']) {
      const a = getComputedStyle(e, side);
      if (a.content === 'none' || a.position !== 'absolute' || a.pointerEvents === 'none') continue;
      const px = (k) => parseFloat(a[k]);
      const l = r.left + parseFloat(s.borderLeftWidth) + px('left');
      const t = r.top + parseFloat(s.borderTopWidth) + px('top');
      if ([l, t, px('width'), px('height')].every(Number.isFinite)) out.push([l, t, l + px('width'), t + px('height')]);
    }
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {  // what a scrolling box shows of it
      if (getComputedStyle(p).overflow === 'visible') continue;
      const c = p.getBoundingClientRect();
      for (const b of out) {
        b[0] = Math.max(b[0], c.left); b[1] = Math.max(b[1], c.top);
        b[2] = Math.min(b[2], c.right); b[3] = Math.min(b[3], c.bottom);
      }
    }
    return out.filter((b) => b[2] - b[0] > 1 && b[3] - b[1] > 1);
  };
  const layers = [], layer = (e) => {  // what is held over the page lies over what scrolls under it
    for (; e && e !== document.body; e = e.parentElement)
      if (['fixed', 'sticky'].includes(getComputedStyle(e).position)) break;
    if (!layers.includes(e)) layers.push(e);
    return layers.indexOf(e);
  };
  const holder = (e) => {  // the nearest control it lies in, by its place in the list
    for (let p = e.parentElement; p; p = p.parentElement) {
      const c = p.tagName === 'LABEL' && p.control !== e ? p.control : p;  // a field among a radio's own words
      if (all.includes(c)) return all.indexOf(c);
    }
    return -1;
  };
  scrollTo(0, 0);
  const all = [...document.querySelectorAll(SEL)]
    .filter((e) => parts(e).length && !e.closest('.xterm') && !hiddenAway(parts(e)[0]) && !inSentence(e));
  const out = all.map((e) => ({
    key: key(e), text: said(tick(e) && e.labels && e.labels[0] || e), field: e.matches(FIELD),
    height: null, over: false, layer: layer(e), inside: holder(e), boxes: parts(e).flatMap(boxes),
  }));
  const count = {};
  all.forEach((e, i) => {
    if (out[i].field || !out[i].boxes.length) return;
    const k = out[i].key;
    if ((count[k] = (count[k] || 0) + 1) > MOST) { out[i].over = true; return; }
    const p = parts(e).find((x) => x.getBoundingClientRect().height > 4) || parts(e)[0];
    p.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
    const r = [...p.getClientRects()].sort((a, b) => b.width - a.width)[0];
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const at = (dy) => document.elementFromPoint(x, y + dy);
    if (owner(at(0)) !== e) return;
    // one that holds controls of its own (a row that is a tab stop, with its buttons) is read with them: its press
    // area is its box, not the gap the probe happens to find between two of its buttons
    const holds = out.some((o) => o.inside === i);
    const mine = (dy) => owner(at(dy)) === e || (holds && e.contains(at(dy)));
    let up = 0, down = 0;
    while (up + down + 1 < PRESS && mine(-(up + 1))) up++;
    while (up + down + 1 < PRESS && mine(down + 1)) down++;
    out[i].height = up + down + 1;
  });
  scrollTo(0, 0);
  return out;
}"""
)

LINKS = """() => [...document.querySelectorAll('a[href], [data-page]')]
  .map((e) => e.dataset.page || e.getAttribute('href')).filter((h) => h && h.startsWith('/'))"""


def wide(got: dict[str, Any], width: int) -> list[dict[str, Any]]:
    """The page wider than its window: `{rule, key, said}` of each finding, as every reading below gives."""
    if got["doc"] <= width:
        return []
    by = got["doc"] - width
    return [{"rule": WIDER, "key": got["what"] or "", "said": f"by {by} px"}]


def squeezed(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Text of over `TEXT_OVER` characters in a box under `CHARS_WIDE` characters wide."""
    return [
        {"rule": "squeezed", "key": b["key"], "text": b["text"], "said": f"{max(0, b['room']):.0f} px wide"}
        for b in boxes
        if b["chars"] > TEXT_OVER and b["ch"] > 0 and b["room"] < CHARS_WIDE * b["ch"]
    ]


def small_fields(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A field under `FIELD_TYPE` of type, or under `PRESS` high where it is not a box of several lines."""
    out = []
    for f in fields:
        why = [f"{f['type']:g} px type"] if f["type"] < FIELD_TYPE else []
        if not f["several"] and f["height"] < PRESS - SLACK:
            why.append(f"{f['height']:.0f} px high")
        if why:
            out.append({"rule": "small field", "key": f["key"], "text": f["text"], "said": ", ".join(why)})
    return out


def small_presses(presses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A press area under `PRESS` high, of those probed."""
    return [
        {"rule": "small press area", "key": p["key"], "text": p["text"], "said": f"{p['height']} px high"}
        for p in presses
        if p["height"] is not None and p["height"] < PRESS - SLACK
    ]


def unprobed(presses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each class with more than `OF_A_CLASS` press areas on the page, and how many of them were passed over."""
    over = Counter(p["key"] for p in presses if p["over"])
    return [{"rule": UNPROBED, "key": k, "said": f"{n} past the first {OF_A_CLASS}"} for k, n in over.items()]


def overlapping(presses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two press areas that share more than `SLACK` px each way: neither inside the other in the page, both in the
    page or both in the same held bar."""

    def within(i: int, j: int) -> bool:
        while i >= 0:
            if i == j:
                return True
            i = presses[i]["inside"]
        return False

    flat = sorted((tuple(b), i) for i, p in enumerate(presses) for b in p["boxes"])
    flat.sort(key=lambda f: f[0][1])  # by their tops, so a pair is looked for only as far down as a box reaches
    out, told = [], set()
    for n, (a, i) in enumerate(flat):
        for b, j in flat[n + 1 :]:
            if b[1] >= a[3] - SLACK:
                break
            across, down = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
            if i == j or across <= SLACK or down <= SLACK or (min(i, j), max(i, j)) in told:
                continue
            if presses[i]["layer"] != presses[j]["layer"] or within(i, j) or within(j, i):
                continue
            told.add((min(i, j), max(i, j)))
            one, two = sorted((presses[i], presses[j]), key=lambda p: p["key"])
            out.append(
                {"rule": "press areas overlap", "key": f"{one['key']} and {two['key']}"}
                | {"text": f"{one['text']} / {two['text']}", "said": f"by {across:.0f} x {down:.0f} px"}
            )
    return out


def read_page(pg: Any, width: int, touch: bool, narrowest: bool) -> list[dict[str, Any]]:
    """What a loaded page breaks at this window."""
    found = wide(pg.evaluate(WIDE, width), width) + squeezed(pg.evaluate(BOXES))
    if touch and not narrowest:
        presses = pg.evaluate(PRESSES)
        found += small_fields(pg.evaluate(FIELDS)) + small_presses(presses) + overlapping(presses)
        found += unprobed(presses)
    return found


def windows_of(at: dict[str, str]) -> str:
    """`{window: what was read there}` in few words: the windows of one reading together, a window's two themes said
    once where they read the same."""
    both: dict[str, str] = {}
    for w, said in at.items():
        size, _, theme = w.partition(" ")
        same = theme and all(at.get(f"{size} {t}") == said for t in THEMES)
        both[size if same else w] = said
    by: dict[str, list[str]] = {}
    for w, said in both.items():
        by.setdefault(said, []).append(w)
    return "; ".join(f"{said} at {', '.join(ws)}" for said, ws in by.items())


def lines_of(found: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """A page's findings, each `(window, finding)`, as lines: one a rule and class, with the first's words, how many
    there are at one window at most, and the first's reading at each window."""
    by: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
    for at, f in found:
        if f["rule"] == WIDER:  # one line whatever sticks out at each width
            f = {**f, "key": "", "said": f["said"] + (f" ({f['key']})" if f["key"] else "")}
        by.setdefault((f["rule"], f["key"]), {}).setdefault(at, []).append(f)
    out = []
    for (rule, k), at in by.items():
        most, text = max(len(v) for v in at.values()), next(iter(at.values()))[0].get("text")
        head = rule + (f" {k}" if k else "") + (f" “{text}”" if text else "") + (f" (1 of {most})" if most > 1 else "")
        out.append(f"{head}: {windows_of({w: v[0]['said'] for w, v in at.items()})}")
    return out


def reads_focus(url: str, unit: Path = smoke.UNIT) -> bool:
    """Whether Focus may be opened there: on a loopback port that is neither of the installed unit's. An address that
    is not this machine's own may be the live copy's by its route, so it is left out too."""
    at = urlsplit(url)
    return at.hostname in LOOPBACK and at.port is not None and at.port not in (smoke.address(unit)[1], ROUTE_PORT)


def of_kinds(links: list[str]) -> dict[str, str]:
    """The first link to each kind of page, by the kind's name."""
    got = {}
    for name, pattern, rail in KINDS:
        hit = next((m.group(0) for h in links if (m := re.match(pattern, h)) and m.group(0) != "/teams/-"), None)
        if hit or (rail and rail in links):
            got[name] = hit or rail
    return got


def unwatched(url: str) -> str:
    """The address without its `watching`, by which a visible page's count read tells the home that the person is
    looking: for two minutes after it no note that falls due is told (§4.10 *Looking*)."""
    at = urlsplit(url)
    kept = [q for q in at.query.split("&") if unquote_plus(q.partition("=")[0]) != "watching"]
    return urlunsplit(at._replace(query="&".join(kept)))


def let_through(route: Any) -> None:
    """A page's request on its way to the server: a read, told as nobody's look; anything else is dropped."""
    if route.request.method not in ("GET", "HEAD"):
        route.abort()
    elif (url := unwatched(route.request.url)) != route.request.url:
        route.continue_(url=url)
    else:
        route.continue_()


def transcript_link(base: str, links: list[str]) -> str | None:
    """A transcript's address from a Focus page's HTML, which only its own menu links to: a GET that runs no script, so
    it is no look at the session (§4.2 *Unseen*). None where no session asked has one."""
    ids = list(dict.fromkeys(m.group(0) for h in links if (m := re.match(r"/focus/[^/?#]+", h))))
    for focus in ids[:FOCUS_TRIES]:
        with contextlib.suppress(OSError, ValueError):
            with urllib.request.urlopen(base + focus, timeout=LOAD_BOUND) as r:
                page = r.read().decode("utf-8", errors="replace")
            for tag in re.findall(r"<a\b[^>]*>", page):
                m = re.search(r'href="(/transcript/[^"?#]+)', tag)
                if m and not re.search(r'class="[^"]*\bhidden\b', tag):
                    return m.group(1)
    return None


def shots_dir() -> Path:
    """This run's own directory of shots, under `$SHIFTLEAD_SCRATCH/shots/` where there is one."""
    scratch = os.environ.get("SHIFTLEAD_SCRATCH")
    root = Path(scratch or tempfile.gettempdir()) / "shots"
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=time.strftime("widths-%Y%m%d-%H%M%S-"), dir=root))


class Reader:
    """A browser on one UI: opens a page at a window and a theme, GETs alone, and reads it."""

    def __init__(self, browser: Any, base: str, shots: Path) -> None:
        self.browser, self.base, self.shots = browser, base, shots
        self.contexts: dict[tuple[int, int, bool, str], Any] = {}

    def context(self, window: tuple[int, int, bool], theme: str) -> Any:
        if (*window, theme) not in self.contexts:
            width, height, touch = window
            view = {"width": width, "height": height}
            ctx = self.browser.new_context(viewport=view, has_touch=touch, color_scheme=theme, service_workers="block")
            ctx.route("**/*", let_through)
            # answered here and never reaching the server: the page reads as connected and hears nothing
            ctx.route_web_socket(re.compile(r"/events(\?|$)"), lambda ws: None)
            self.contexts[(*window, theme)] = ctx
        return self.contexts[(*window, theme)]

    def open(self, route: str, window: tuple[int, int, bool], theme: str) -> Any:
        """The page loaded, at rest and laid out whole; raises `OSError` on a status that is not 200, or where the page
        is not laid out whole."""
        pg = self.context(window, theme).new_page()
        try:
            got = pg.goto(self.base + route, wait_until="load", timeout=LOAD_BOUND * 1000)
            if got is not None and got.status != 200:
                raise OSError(f"status {got.status}")
            with contextlib.suppress(Exception):  # a page that keeps asking is read as it stands
                pg.wait_for_load_state("networkidle", timeout=3000)
            try:
                pg.wait_for_function(smoke.WHOLE, timeout=LOAD_BOUND * 1000)
            except Exception as e:
                raise OSError(f"not read whole, `data-soon` still on the page after {LOAD_BOUND:g} s: {why_of(e)}") from e
            pg.evaluate("() => document.fonts.ready.then(() => null)")
        except Exception:
            pg.close()
            raise
        return pg

    def links(self, route: str) -> list[str]:
        pg = self.open(route, WINDOWS[-1], THEMES[0])
        try:
            return pg.evaluate(LINKS)
        finally:
            pg.close()

    def read(self, route: str) -> list[tuple[str, dict[str, Any]]]:
        """A page's findings at every window, each with the window's name."""
        found = []
        for window, theme, narrowest in [(w, t, False) for w in WINDOWS for t in THEMES] + [
            (w, THEMES[0], True) for w in NARROWEST
        ]:
            width, height, touch = window
            at = f"{width}x{height}" + ("" if narrowest else f" {theme}")
            pg = self.open(route, window, theme)
            try:
                name = re.sub(r"[^A-Za-z0-9]+", "-", route).strip("-") or "sessions"
                tall = min(pg.evaluate("() => document.documentElement.scrollHeight"), SHOT_HEIGHT)
                clip = {"x": 0, "y": 0, "width": width, "height": max(tall, height)}
                shot = str(self.shots / f"{name}-{at.replace(' ', '-')}.png")
                with contextlib.suppress(Exception):  # a shot that cannot be taken stops no reading
                    pg.screenshot(path=shot, full_page=True, clip=clip)
                found += [(at, f) for f in read_page(pg, width, touch, narrowest)]
            finally:
                pg.close()
        return found


def why_of(e: Exception) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0]


def run(browser: Any, url: str, only: list[str], unit: Path = smoke.UNIT) -> int:
    base = url.rstrip("/")
    shots = shots_dir()
    reader = Reader(browser, base, shots)
    unread: list[str] = []
    routes = list(only or PAGES)
    if not only:
        links: list[str] = []
        for route in PAGES:
            try:
                links += reader.links(route)
            except Exception as e:
                print(f"{route}: its links were not read: {why_of(e)}", flush=True)
        kinds = of_kinds(links)
        if "a transcript" not in kinds and (t := transcript_link(base, links)):
            kinds["a transcript"] = t
        for name, *_ in KINDS:
            if name == FOCUS and not reads_focus(url, unit):
                print(f"not read: {name}: this address may be the live copy's, where a look marks a session seen")
            elif name in kinds:
                routes.append(kinds[name])
            else:
                print(f"not read: {name}: no page links to one", flush=True)
    count = 0
    for route in routes:
        try:
            found = reader.read(route)
        except Exception as e:
            unread.append(route)
            print(f"{route}: could not be read: {why_of(e)}", flush=True)
            continue
        lines = lines_of([f for f in found if f[1]["rule"] != UNPROBED])
        count += len(lines)
        print(f"{route}: " + (f"{len(lines)} found" if lines else "nothing found"), flush=True)
        for line in lines + lines_of([f for f in found if f[1]["rule"] == UNPROBED]):
            print(f"  {line}", flush=True)
    print(f"shots: {shots}")
    said = f"{count} found on {len(routes) - len(unread)} pages" if count else f"nothing found on {len(routes)} pages"
    if unread:
        print(f"could not read {', '.join(unread)}; {count} found on the others", flush=True)
        return 2
    print(said, flush=True)
    return 1 if count else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="page_widths.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("url", help="the UI's address, such as the one scripts/look_home.py prints")
    ap.add_argument("--page", action="append", default=[], metavar="PATH", help="read this page alone (repeatable)")
    args = ap.parse_args(argv)
    if any(not p.startswith("/") for p in args.page):
        ap.error("--page takes a path, such as /tools")
    if any(p.startswith("/focus/") for p in args.page) and not reads_focus(args.url):
        ap.error("Focus is not read at this address: a look there may mark a live session seen")
    try:
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
    except Exception as e:
        print(
            f"page_widths: no Playwright under {sys.executable} ({why_of(e)}). `scripts/smoke.py --setup`, run once by "
            f"hand, makes a venv that has it; then run this with {smoke.SMOKE_VENV}/bin/python",
            file=sys.stderr,
        )
        return 2
    try:
        try:
            browser = pw.chromium.launch()
        except Exception as e:
            print(f"page_widths: no browser: {why_of(e)}; `scripts/smoke.py --setup` gets one", file=sys.stderr)
            return 2
        try:
            return run(browser, args.url, args.page)
        finally:
            browser.close()
    finally:
        pw.stop()


if __name__ == "__main__":
    sys.exit(main())
