"""What the top bar's readings draw in the room they have (design §4.5a *the bar's three groups* **Widths**, the
**usage** chip's *On a phone*, TD-3167, TD-3187): `AO.nearestAccount`'s pick and `fitUsage`'s order of giving way, run
as themselves under node against a strip whose widths are its words' lengths, one unit a character."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from conftest import scratch_dir

pytestmark = pytest.mark.unit

UI = pathlib.Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui"
CSS = (UI / "static" / "app.css").read_text(encoding="utf-8")

PROBE = """
const fs = require("fs");
const noop = () => {};
const cls = (...a) => { const set = new Set(a); return { set, contains: (c) => set.has(c), add: (c) => set.add(c),
  remove: (c) => set.delete(c), toggle: (c, on) => (on ? set.add(c) : set.delete(c)) }; };
const el = (more) => { const e = { dataset: {}, style: {}, title: "", textContent: "", classList: cls(),
  addEventListener: noop, appendChild(a) { this.textContent += a.textContent; }, querySelector: () => null,
  querySelectorAll: () => [], ...more };
  Object.defineProperty(e, "className", { get: () => [...e.classList.set].join(" "),
    set: (v) => { e.classList = cls(...String(v).split(" ").filter(Boolean)); } });
  return e; };
const year = new Date().getFullYear();
const { width, room, accounts, rest } = JSON.parse(process.argv[3]);
const spans = accounts.map((a) => { const s = el({ textContent: a.text, title: `hover ${a.text}`, dataset: {
  near: a.near ? "1" : "", pct: String(a.pct), gap: a.gap === null ? "" : String(a.gap),
  short: a.short, num: a.num } });
  s.className = a.cls || ""; return s; });
const more = el(), build = el({ title: "a1b2c3d a commit", dataset: { at: `${year}-10-10T15:41:00Z`, rest } });
const chip = el({ querySelectorAll: () => spans });
const strip = el();
const shown = (e) => (e.classList.contains("hidden") ? 0 : e.textContent.length);
const chipWidth = () => [...spans, more].reduce((n, e) => n + shown(e), 0);
Object.defineProperty(chip, "scrollWidth", { get: chipWidth }); chip.clientWidth = room;
Object.defineProperty(strip, "scrollWidth", { get: () => chipWidth() + build.textContent.length
  + (width <= 720 || strip.classList.contains("nohost") ? 0 : "kmaster".length) });
strip.clientWidth = room;
const ids = { "#usagechip": chip, "#usagemore": more, "#readings": strip, "#buildchip": build };
global.window = { matchMedia: (q) => ({ matches: width <= Number((/max-width: (\\d+)px/.exec(q) || [0, 0])[1]),
  addEventListener: noop }), addEventListener: noop };
global.document = { documentElement: el(), body: el(), addEventListener: noop, createElement: () => el(),
  querySelector: (s) => ids[s] || null, querySelectorAll: () => [] };
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
console.log(JSON.stringify({
  drawn: spans.filter((s) => shown(s)).map((s) => s.textContent), titles: spans.map((s) => s.title),
  more: more.classList.contains("hidden") ? null : more.textContent, worst: more.className, moreTitle: more.title,
  build: build.textContent, buildTitle: build.title, strip: strip.className,
  pick: window.AO.nearestAccount(accounts),
}));
"""


def _acct(name: str, pct: float, line: float | None = None, cls: str = "") -> dict:
    full = f"Claude · {name} · week {pct}%" + (f" / {line}%" if line else "")
    short = f"{pct}% / {line}%" if line else f"{pct}%"
    gap = (line or 100) - pct
    return {"text": full, "short": short, "num": f"{pct}%", "pct": pct, "gap": gap, "near": bool(cls), "cls": cls}


NONE = {"text": "Claude · api: no reading yet", "short": "usage ?", "num": "usage ?", "pct": 0, "gap": None,
        "near": False, "cls": "unknown"}  # fmt: skip
NEAR = _acct("paul", 67, 70, "near")
NEARER = _acct("grind", 79, 80, "near")
CAP = _acct("sam", 100, None, "cap")
FAR, FURTHER = _acct("far", 40, 80), _acct("further", 20, 80)


def _draw(accounts: list[dict], width: int = 390, room: int = 1000, rest: str = " · main +14") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the fit is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "bar_fit_probe.js"
    probe.write_text(PROBE)
    given = json.dumps({"width": width, "room": room, "accounts": accounts, "rest": rest})
    argv = [node, str(probe), str(UI / "static" / "app.js"), given]
    out = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_account_drawn_is_the_nearest_its_line():
    assert _draw([FAR, NEAR, NEARER])["pick"] == 2, "the smallest gap"
    # an account at or near a cap first, though another's gap is smaller (near with no line is 80%: a gap of 18)
    assert _draw([_acct("a", 59, 70), _acct("b", 82, None, "near")])["pick"] == 1
    assert _draw([_acct("a", 50, 60), _acct("b", 70, 80)])["pick"] == 1, "an equal gap: the higher number"
    assert _draw([_acct("a", 50, 60), _acct("b", 50, 60)])["pick"] == 0, "equal in both: the order drawn"
    assert _draw([NONE, FURTHER])["pick"] == 1, "no number to offer comes last"
    assert _draw([NONE, NONE])["pick"] == 0 and _draw([])["pick"] == -1


def test_a_phone_draws_one_account_and_counts_the_rest_in_their_worst_colour():
    got = _draw([FAR, NEAR, NEARER])
    assert got["drawn"] == ["79% / 80%"] and got["more"] == "+2" and got["worst"] == "near"
    assert got["titles"][2].startswith(NEARER["text"] + "\nhover "), "the title keeps the whole reading"
    assert FAR["text"] in got["moreTitle"] and NEAR["text"] in got["moreTitle"]
    assert _draw([CAP, _acct("over", 120, 80, "cap")])["worst"] == "cap"
    alone = _draw([FAR])
    assert alone["drawn"] == ["40% / 80%"] and alone["more"] is None
    plain = _draw([FAR, FURTHER])
    assert plain["more"] == "+1" and plain["worst"] == ""
    assert _draw([NONE])["drawn"] == ["usage ?"]


def test_a_phones_build_chip_leaves_out_its_time_where_it_has_more_to_say():
    got = _draw([FAR])
    assert got["build"] == "main +14" and re.match(r"live 10-1\d \d\d:41 · main \+14\na1b2c3d", got["buildTitle"])
    quiet = _draw([FAR], rest="")
    assert quiet["build"].startswith("live 10-1") and quiet["buildTitle"] == "a1b2c3d a commit"
    wide = _draw([FAR], width=1440)
    assert wide["build"].startswith("live 10-1") and wide["buildTitle"] == "a1b2c3d a commit"


def test_a_phone_with_no_room_gives_way_in_order():
    build = len("main +14")
    whole, line, count = len("40% / 80%"), len("40%"), len("+1")
    step = [_draw([FAR, FURTHER], room=r + build) for r in (whole + count, line + count, line, line - 2)]
    assert [(s["drawn"], s["more"], s["strip"]) for s in step] == [
        (["40% / 80%"], "+1", ""),
        (["40%"], "+1", ""),
        (["40%"], None, ""),
        (["40%"], None, "cut"),
    ]
    assert FURTHER["text"] in step[2]["titles"][0], "what the +n listed is on the drawn one's title"
    kept = _draw([NEAR, NEARER], room=3 + build)
    assert kept["more"] == "+1" and kept["strip"] == "cut", "a +n that counts a near account is never dropped"


@pytest.mark.parametrize("width", [721, 820, 1100, 1101, 1440])
def test_wider_than_a_phone_the_hosts_name_goes_then_the_far_accounts_then_all_but_one(width):
    build = len("live 10-10 15:41 · main +14")
    near = len(NEAR["text"]) + len(NEARER["text"])
    accounts = [FAR, NEAR, NEARER]
    full = near + len(FAR["text"]) + build
    roomy = _draw(accounts, width=width, room=full + 7)
    assert len(roomy["drawn"]) == 3 and roomy["strip"] == ""
    nohost = _draw(accounts, width=width, room=full)
    assert len(nohost["drawn"]) == 3 and nohost["strip"] == "nohost"
    fewer = _draw(accounts, width=width, room=near + 2 + build)
    assert fewer["drawn"] == [NEAR["text"], NEARER["text"]] and fewer["more"] == "+1" and fewer["worst"] == ""
    one = _draw(accounts, width=width, room=near + build)
    assert one["drawn"] == ["79% / 80%"] and one["more"] == "+2" and one["worst"] == "near"
    assert one["build"].startswith("live "), "the build chip keeps its time there"


@pytest.mark.parametrize("width", [1101, 1440])
def test_a_desk_cuts_no_number_of_accounts_near_their_lines(width):
    build = len("live 10-10 15:41 · main +14")
    third = _acct("third", 88, 90, "near")
    for near in ([NEAR, NEARER], [NEAR, NEARER, third]):
        texts = [a["text"] for a in near]
        whole = _draw(near, width=width, room=sum(map(len, texts)) + build)
        assert whole["drawn"] == texts and whole["more"] is None and whole["strip"] == "nohost"
        one = _draw(near, width=width, room=sum(map(len, texts)) + build - 2)
        assert one["drawn"] == ["79% / 80%"] and one["more"] == f"+{len(near) - 1}" and one["worst"] == "near"


def test_the_stylesheet_gives_the_chip_no_width_of_its_own_and_the_strip_its_rows_room():
    """What `fitUsage` measures at every width (TD-3187): a fixed chip cut a second near account's number on a desk."""
    rules = [r for r in CSS.splitlines() if r.startswith("#usagechip {")]
    assert rules and not any("width" in r or "overflow" in r for r in rules)
    strip = next(r for r in CSS.splitlines() if r.startswith(".readings {"))
    assert "min-width: 0;" in strip and "overflow: hidden;" in strip
    assert "\n.readings > * { flex: none; }\n" in CSS and ".barend > :not(.readings) { flex: none; }" in CSS
    ring = next(r for r in CSS.splitlines() if r.startswith(".readings { padding:"))
    assert "padding: 4px; margin: -4px;" in ring, "the clipped strip keeps a link's focus ring"
    assert "pointer-events: none; } .readings > * { pointer-events: auto; }" in ring, "its room takes no tab's press"
    end = next(r for r in CSS.splitlines() if r.startswith(".barend {"))
    assert "flex-wrap" not in end and "min-width: 0;" in end


def test_the_stylesheet_gives_a_phones_bar_two_rows_a_finger_high():
    phone = next(b for b in CSS.split("\n@media (max-width: 720px) {")[1:] if ".wordmark" in b.split("\n}\n", 1)[0])
    assert ".topbar :is(.wordmark, .grow, #hostchip, #shellform) { display: none; }" in phone
    assert ".tabs { flex: 1 1 100%; }" in phone and ".barend { flex: 1 1 100%;" in phone
    touch = "\n@media (max-width: 720px), (pointer: coarse) {\n  .topbar { padding-block: 4px; row-gap: 0; }"
    block = CSS.split(touch, 1)[1].split("\n}\n", 1)[0]
    assert ".topbar :is(.tab, .tools .btn.light, #entrybtn, #newmenu > summary) { height: 40px;" in block
