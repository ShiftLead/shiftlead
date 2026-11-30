"""TD-1155, design §4.5 *A tab's icon* (TD-1150) and §4.5a **tab icon**: every page that extends
`base.html` links its own tile, Focus its state's with every state's URL in `data-icons`; the thirty-one
files under `static/icons/` (nine page tiles, eleven state tiles and each one's `-unseen` twin), and
`state-own.svg` with its twin (working on its own, TD-1502), are tiles of the colours `app.css` names, drawn as
paths, a twin being its plain tile with the unseen dot (§4.5 *A tab's icon*, TD-2372); and they are served as
`app.css` is, hashed and kept."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from conftest import scratch_dir
from test_ui import client  # noqa: F401 — the fixture, by name
from test_ui_build_chip_pages import PAGES
from test_ui_entry import client as entry_client
from test_ui_entry import fake, world
from test_ui_inbox import send, sender_session

from shiftlead.ui import cards
from shiftlead.ui.common import static_url

UI = pathlib.Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui"
ICONS = UI / "static" / "icons"

# the Fix's map, written out: each template's icon (Focus's is its state's, read below)
ICON = {
    "org.html": "page-sessions",
    "inbox.html": "page-inbox",
    "inbox_entry.html": "page-inbox",
    "queue.html": "page-queue",
    "card_page.html": "page-queue",
    "repo.html": "page-repo",
    "settings.html": "page-settings",
    "help.html": "page-help",
    "spend.html": "page-spend",
    "tools.html": "page-settings",
    "flows.html": "page-settings",
    "briefs.html": "page-settings",
    "team.html": "page-settings",
    "builtins.html": "page-settings",
    "new.html": "page-new",
    "transcript.html": "page-transcript",
    "focus.html": "state-",
}
ENDED = {"scheduled", "exited", "closed", "oncall", "unreachable"}
# §4.5 *A tab's icon* (TD-2372): the unseen dot, the one element a twin adds to its plain tile
CIRCLE = '<circle cx="12.6" cy="3.4" r="3" fill="#fff" stroke="#1c2128" stroke-width="1.2"/>'
KEYS = cards.STATE_ICON_CLASSES | {"own"}
ALL_KEYS = KEYS | {f"{k}-unseen" for k in KEYS}
LINK = re.compile(
    r'<link rel="icon" type="image/svg\+xml" href="(/static/icons/([a-z-]+)\.svg\?v=[0-9a-f]{12})"([^>]*)>'
)


def light_tokens() -> dict[str, str]:
    css = (UI / "static" / "app.css").read_text()
    block = css[css.index(":root") :]
    block = block[: block.index("}")]
    return dict(re.findall(r"--([a-z-]+):\s*([^;]+);", block))


def tile(name: str) -> tuple[str, str]:
    """A file's tile: its first rect's fill and stroke."""
    m = re.search(
        r'<rect x="\.5" y="\.5" width="15" height="15" rx="3\.5" fill="([^"]+)" stroke="([^"]+)"',
        (ICONS / f"{name}.svg").read_text(),
    )
    assert m, name
    return m.group(1), m.group(2)


def icon_of(html: str) -> tuple[str, str, str]:
    (got,) = LINK.findall(html)
    return got


@pytest.mark.unit
def test_the_map_names_every_page_and_each_page_file_exists():
    assert set(ICON) == set(PAGES)
    pages = {p.stem for p in ICONS.glob("page-*.svg")}
    assert pages == {v for v in ICON.values() if v.startswith("page-")}


@pytest.mark.unit
def test_the_state_classes_are_the_state_files():
    files = {p.stem.removeprefix("state-") for p in ICONS.glob("state-*.svg")}
    assert files == ALL_KEYS
    assert len(cards.STATE_ICON_CLASSES) == 11 and {"needs", "stalled", "oncall", "waiting"} <= cards.STATE_ICON_CLASSES
    assert "own" not in cards.STATE_ICON_CLASSES  # keyed by the view's `own_work`, never a state (TD-1502)
    assert set(cards.state_icons()) == ALL_KEYS


@pytest.mark.unit
def test_each_twin_is_its_plain_tile_with_the_unseen_dot():
    """§4.5 *A tab's icon* (TD-2372): `state-<key>-unseen.svg` is `state-<key>.svg` with the one `<circle>` put
    right before `</svg>`, outside the scaled glyph, and nothing else changed."""
    for k in KEYS:
        plain = (ICONS / f"state-{k}.svg").read_text()
        assert plain.replace("</svg>", CIRCLE + "</svg>") == (ICONS / f"state-{k}-unseen.svg").read_text(), k


@pytest.mark.unit
def test_state_icons_carries_both_urls_for_every_key():
    icons = cards.state_icons()
    for k in KEYS:
        assert icons[k] == static_url(f"icons/state-{k}.svg")
        assert icons[f"{k}-unseen"] == static_url(f"icons/state-{k}-unseen.svg")


@pytest.mark.unit
def test_each_tile_is_its_tokens_colour_and_no_file_holds_text():
    tokens = light_tokens()
    for c in cards.STATE_ICON_CLASSES:
        assert tile(f"state-{c}") == (tokens["ended" if c in ENDED else c], "rgba(0,0,0,.18)"), c
    # working on its own: the working tile outlined, its pale fill, a green edge 1.4 wide, a green ∿ (TD-1502)
    assert tile("state-own") == ("#dcfce7", tokens["working"])
    own = (ICONS / "state-own.svg").read_text()
    assert 'stroke-width="1.4"' in own and own.count('stroke="#16a34a"') == 2
    for p in ICONS.glob("page-*.svg"):
        assert tile(p.stem) == (tokens["top"], tokens["muted"]), p.stem
    for p in ICONS.glob("*.svg"):
        body = p.read_text()
        assert 'viewBox="0 0 16 16"' in body and "<text" not in body, p.name


@pytest.mark.integration
def test_every_page_links_its_own_icon_and_focus_its_states(client, tmp_path, monkeypatch):  # noqa: F811
    sid = sender_session(client, tmp_path, name="icons")
    mid = send(sid, text="merge #9?", kind="ask")["id"]
    try:
        for template, path in PAGES.items():
            if template == "repo.html":
                continue  # a registered repo: the next test
            got = client.get(path.format(sid=sid, mid=mid))
            assert got.status_code == 200, path
            url, name, attrs = icon_of(got.text)
            assert url == static_url(f"icons/{name}.svg"), path
            if template != "focus.html":
                assert name == ICON[template] and not attrs, path
                continue
            assert name.startswith("state-") and name.removeprefix("state-") in ALL_KEYS
            icons = re.search(r"data-icons='([^']+)'", attrs)
            assert icons and set(json.loads(icons.group(1))) == ALL_KEYS
    finally:
        client.post(f"/api/sessions/{sid}/kill")


@pytest.mark.unit
def test_the_repo_page_links_its_icon(tmp_path, monkeypatch):
    repo = world(tmp_path)
    root = str(repo)
    reading = {"name": "samscrape", "root": root, "ledger": {"path": "docs/technical_debt.md", "entries": []}}

    class Fake(fake([])):
        async def call(self, method, **kw):
            if method == "repos":
                return {root: reading}
            return await super().call(method, **kw)

    got = entry_client(monkeypatch, tmp_path, Fake).get(PAGES["repo.html"])
    assert got.status_code == 200 and icon_of(got.text)[1] == "page-repo"


@pytest.mark.unit
def test_an_icon_is_served_as_svg_and_kept(tmp_path, monkeypatch):
    world(tmp_path)
    c = entry_client(monkeypatch, tmp_path, fake([]))
    got = c.get(static_url("icons/state-working.svg"))
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("image/svg+xml")
    assert got.headers["cache-control"] == "public, max-age=31536000, immutable"


PROBE = r"""
const fs = require("fs");
const noop = () => {};
const el = (o) => Object.assign({
  dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false,
}, o);
const icons = process.argv[3];
const link = el({ href: "/static/icons/state-idle.svg?v=1", dataset: icons === "-" ? {} : { icons } });
const heard = [];
const document = { documentElement: el(), body: el(), createElement: () => el(),
  addEventListener: (t, f) => { if (t === "visibilitychange") heard.push(f); },
  visibilityState: process.argv[5] || "hidden",
  querySelector: (s) => (s === "link[rel=icon]" ? link : null), querySelectorAll: () => [] };
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
let src = fs.readFileSync(process.argv[2], "utf8");
const GONE = process.argv[4] === "gone-tab" || process.argv[4] === "gone-popped";
if (GONE) {
  // `AO.focus`'s own `gone` branch (TD-2415), its text lifted out of the stream's handler into a function of the
  // same module scope, so it sets the real `focusGone`, without standing up the terminal the rest of Focus needs
  const at = src.indexOf("  AO.focus = function (s, popped) {"), end = src.indexOf("\n  };\n", at);
  const open = '\n      if (ev.event === "gone" && ev.id === id) {';
  const from = src.indexOf(open, at), to = src.indexOf("\n      }\n", from);
  if (at < 0 || from < 0 || to < 0 || to > end || src.lastIndexOf(open, end) !== from) {
    throw new Error("AO.focus no longer has the one `gone` branch this probe drives");
  }
  const fn = "  AO.probeGone = (ev, id, s, popped, banner) => {" + src.slice(from, to) + "\n      }\n  };\n";
  src = src.slice(0, at) + fn + src.slice(at);
}
eval(src);
const AO = window.AO, out = [];
if (GONE) {
  const change = (state) => { document.visibilityState = state; for (const f of heard) f(); out.push(link.href); };
  const popped = process.argv[4] === "gone-popped", s = { id: "a", name: "x" };
  const gone = (id) => AO.probeGone({ event: "gone", id }, s.id, s, popped, (m) => out.push(m));
  document.visibilityState = "visible";
  const look = AO.focusIconLook(document, AO.focusIcon);
  look({ state_class: "idle", unseen: true });
  gone("b"); change("hidden"); change("visible");
  gone("a"); change("hidden"); change("visible");
  console.log(JSON.stringify(out));
  process.exit(0);
}
if (process.argv[4] === "look") {
  // `AO.focusIconLook` (TD-2372): an unseen record drawn visible, then hidden, then visible again, then gone
  const change = (state) => { document.visibilityState = state; for (const f of heard) f(); out.push(link.href); };
  document.visibilityState = "visible";
  const look = AO.focusIconLook(document, AO.focusIcon);
  look({ state_class: "idle", unseen: true }); out.push(link.href);
  change("hidden"); change("visible");
  AO.focusForgotten("x"); out.push(link.href);
  change("hidden");
  console.log(JSON.stringify(out));
  process.exit(0);
}
const views = process.argv[4] ? JSON.parse(process.argv[4]) : null;
if (views) {
  for (const v of views) { AO.focusIcon(v); out.push(link.href); }
  out.push(AO.focusTitle({ name: "w", state: "idle", state_label: "working", own_work: "working · 1 shell" }));
  console.log(JSON.stringify(out));
  process.exit(0);
}
for (const c of ["working", "nosuch", "exited"]) { AO.focusIcon({ state_class: c }); out.push(link.href); }
link.dataset.icons = JSON.stringify({ working: "/changed" });  // read once: a later change is not read
AO.focusIcon({ state_class: "working" }); out.push(link.href);
console.log(JSON.stringify(out));
"""


def probe(icons: str, views: list[dict] | str | None = None, visibility: str = "hidden") -> list[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    f = scratch_dir() / "tab_icon_probe.js"
    f.write_text(PROBE)
    out = subprocess.run(
        [
            node,
            str(f),
            str(UI / "static" / "app.js"),
            icons,
            views if isinstance(views, str) else json.dumps(views) if views is not None else "",
            visibility,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.unit
def test_focus_icon_follows_the_state_and_leaves_what_it_cannot_name():
    """`AO.focusIcon`: a class with a URL sets the link's `href`, one without leaves it; `data-icons`
    is read once; a missing or unreadable `data-icons` leaves the icon as it is."""
    urls = {"working": "/w.svg", "exited": "/x.svg"}
    assert probe(json.dumps(urls)) == ["/w.svg", "/w.svg", "/x.svg", "/w.svg"]
    first = "/static/icons/state-idle.svg?v=1"
    assert probe("-") == [first, first, first, first]  # read once, missing: never read again
    assert probe("{not json") == [first, first, first, first]


@pytest.mark.unit
def test_focus_icon_draws_working_on_its_own_outlined_and_the_title_reads_own_work():
    """TD-1502 (§4.5 *A tab's icon*): a view whose `own_work` is set takes `own`'s URL, one without it its
    state class's; a page whose `data-icons` has no `own` falls back to the state's; the title reads
    `own_work`, never the state label (§4.5 screen 2 *Pop out*)."""
    own, plain = {"state_class": "working", "own_work": "working · 1 shell"}, {"state_class": "working"}
    got = probe(json.dumps({"working": "/w.svg", "own": "/o.svg"}), [own, plain, own])
    assert got == ["/o.svg", "/w.svg", "/o.svg", "w · working · 1 shell"]
    assert probe(json.dumps({"working": "/w.svg"}), [own])[:1] == ["/w.svg"]


@pytest.mark.unit
def test_focus_icon_draws_the_unseen_twin_only_on_a_hidden_page():
    """§4.5 *A tab's icon* (TD-2372): an unseen view takes its key's `-unseen` URL while the page is not visible,
    `own`'s twin with `own_work`; a visible page, a seen view, or a `data-icons` with no twin draws the plain URL."""
    icons = {"idle": "/i.svg", "idle-unseen": "/iu.svg", "working": "/w.svg", "own": "/o.svg", "own-unseen": "/ou.svg"}
    unseen, own = {"state_class": "idle", "unseen": True}, {"state_class": "working", "own_work": "w", "unseen": True}
    seen = {"state_class": "idle"}
    assert probe(json.dumps(icons), [unseen, seen, own])[:3] == ["/iu.svg", "/i.svg", "/ou.svg"]
    assert probe(json.dumps(icons), [unseen, own], "visible")[:2] == ["/i.svg", "/o.svg"]
    assert probe(json.dumps({"idle": "/i.svg"}), [unseen])[:1] == ["/i.svg"]


@pytest.mark.unit
def test_focus_icon_look_redraws_on_a_visibility_change_until_the_record_is_gone():
    """`AO.focusIconLook` (TD-2372): drawn at once (visible: the plain tile), the twin on going hidden, the plain
    tile on the switch back, and nothing more once `AO.focusForgotten` has set `focusGone` (its `exited` has no
    URL here, so the tile stays)."""
    icons = json.dumps({"idle": "/i.svg", "idle-unseen": "/iu.svg"})
    assert probe(icons, "look") == ["/i.svg", "/iu.svg", "/i.svg", "/i.svg", "/i.svg"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("window", "after"),
    [("gone-tab", ["session removed", "/i.svg", "/i.svg"]), ("gone-popped", ["/x.svg", "/x.svg"])],
)
def test_the_streams_gone_stops_the_redraw_on_a_visibility_change(window, after):
    """§4.5 *A tab's icon* (TD-2372, TD-2415): the stream's `gone` for the page's own record stops the redraw, on a
    tab (its last draw kept) as on a popped window (the ended tile), so a forgotten record never takes the dot;
    another record's `gone` leaves it running."""
    icons = json.dumps({"idle": "/i.svg", "idle-unseen": "/iu.svg", "exited": "/x.svg", "exited-unseen": "/xu.svg"})
    assert probe(icons, window) == ["/iu.svg", "/i.svg", *after]


def _focus_of(monkeypatch, tmp_path, rec: dict) -> str:
    tmp_path.mkdir()
    world(tmp_path)

    class Fake(fake([rec])):
        async def call(self, method, **kw):
            if method in ("get", "seen"):
                return rec
            return await super().call(method, **kw)

    got = entry_client(monkeypatch, tmp_path, Fake).get(f"/focus/{rec['id']}")
    assert got.status_code == 200, got.text[:400]
    return got.text


@pytest.mark.unit
def test_a_focus_working_on_its_own_links_the_outlined_tile(tmp_path, monkeypatch):
    """TD-1502: an idle record with a live background shell is served `state-own` and titled
    `<name> · working · 1 shell`; a record whose turn is running is served `state-working`."""
    shell = {"pid": 7, "start": 1, "cmd": "timeout 1500 gh pr checks 1893 --watch", "since": "2026-11-07T10:00:00Z"}
    base = {"id": "ao-w", "name": "w", "kind": "agent", "adapter": "claude-code", "dir": str(tmp_path), "pane": True}
    base |= {"since": "2026-11-07T10:00:00Z", "created": "2026-11-07T09:00:00Z", "confidence": "hook"}
    base |= {"unattended": True, "tail": ["❯ "]}
    own = _focus_of(monkeypatch, tmp_path / "a", {**base, "state": "idle", "shells": [shell], "shells_live": True})
    assert icon_of(own)[1] == "state-own"
    assert re.search(r"<title>\s*w · working · 1 shell\s*</title>", own), own[own.index("<title") :][:200]
    running = _focus_of(monkeypatch, tmp_path / "b", {**base, "state": "working"})
    assert icon_of(running)[1] == "state-working"
    assert re.search(r"<title>\s*w · working\s*</title>", running)


@pytest.mark.unit
def test_a_focus_of_an_unseen_record_links_the_twin(tmp_path, monkeypatch):
    """§4.5 *A tab's icon* (TD-2372): the first draw names the `-unseen` twin while the record is unseen (the page's
    script corrects a visible page), idle and working on its own alike; a seen record links the plain tile."""
    shell = {"pid": 7, "start": 1, "cmd": "sleep 600", "since": "2026-11-07T10:00:00Z"}
    base = {"id": "ao-w", "name": "w", "kind": "agent", "adapter": "claude-code", "dir": str(tmp_path), "pane": True}
    base |= {"since": "2026-11-07T10:00:00Z", "created": "2026-11-07T09:00:00Z", "confidence": "hook"}
    base |= {"unattended": False, "tail": ["❯ "], "state": "idle"}  # the mark is an interactive record's (§4.2)
    turn = {"turn_at": "2026-11-07T10:00:00Z"}
    unseen = _focus_of(monkeypatch, tmp_path / "a", {**base, **turn, "seen_at": "2026-11-07T09:30:00Z"})
    assert icon_of(unseen)[1] == "state-idle-unseen"
    own = _focus_of(
        monkeypatch,
        tmp_path / "b",
        {**base, **turn, "shells": [shell], "shells_live": True, "seen_at": "2026-11-07T09:30:00Z"},
    )
    assert icon_of(own)[1] == "state-own-unseen"
    seen = _focus_of(monkeypatch, tmp_path / "c", {**base, **turn, "seen_at": "2026-11-07T10:30:00Z"})
    assert icon_of(seen)[1] == "state-idle"


@pytest.mark.unit
def test_focus_sets_the_icon_wherever_it_sets_the_title():
    """TD-1168: the probe above pins `AO.focusIcon`, not that Focus calls it. Each `document.title = …`
    in Focus's code — the first paint, `render` on every feed event, the *forgotten* window — is followed
    by the icon of the same state, or the tab keeps the tile it was served with (§4.5 *A tab's icon*)."""
    js = (UI / "static" / "app.js").read_text()
    focus = js[js.index("AO.focus = function") :]
    focus = focus[: focus.index("\n  };\n")]
    lines = [line.strip() for line in focus.splitlines() if line.strip()]
    titled = [(line, lines[i + 1]) for i, line in enumerate(lines) if line.startswith("document.title = ")]
    assert titled == [
        ("document.title = AO.focusTitle(s);", "iconLook(s);"),
        ("document.title = AO.focusTitle(v);", "iconLook(v);"),
    ]
    assert "const iconLook = AO.focusIconLook(document, AO.focusIcon);" in lines
    # the *forgotten* window's, shared by the `gone` event and a scheduled page's popped Cancel (TD-1997)
    gone = js[js.index("AO.focusForgotten = (name) => {") :]
    gone = [line.strip() for line in gone[: gone.index("\n  };\n")].splitlines() if line.strip()]
    i = gone.index("document.title = `${name} · forgotten`;")
    assert gone[i + 1] == 'AO.focusIcon({ state_class: "exited" });'
    assert "else AO.focusForgotten(s.name);" in focus
