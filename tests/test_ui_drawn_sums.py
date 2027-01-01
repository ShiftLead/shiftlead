"""TD-4830 (design §4.5 *Responsiveness*, *What a page that has just loaded does with its stream's first message*):
the load carries a digest of each part it drew, the stream's first sending of a part carries its digest, and the page
leaves drawn what the two agree on. The server's side is read on the app's own page and stream; the page's is run
under node over the fake DOM of `test_ui_parts_put`, loaded with the markup the templates print."""

from __future__ import annotations

import asyncio
import hashlib
import json
import pathlib
import random
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from test_ui_parts_put import APP, PROBE, Page, World, move_at_random
from test_ui_repo_page import client, fake, reading, rec

from shiftlead.ui.app import templates
from shiftlead.ui.common import CLOCK_WORDS, part_etag
from shiftlead.ui.partsput import RESEND, Sent, load_sums

pytestmark = pytest.mark.unit


# -- the digest --------------------------------------------------------------------------------------------------

_CLASSES = "|".join(c for c, _ in CLOCK_WORDS)
_DOING_AT = r'(?<![\w-])data-doing-at="'
_EVERY_TAG = re.compile(
    rf'(<[a-z]+\s[^<>]*?(?:(?<![\w-])class="(?:[^"]*\s)?(?:{_CLASSES})(?:\s[^"]*)?"|{_DOING_AT})[^<>]*>)' r"[^<]+"
)


def tried_at_every_tag(html: bytes) -> str:
    """The validator as it was made before TD-4830, trying every tag for a clock word."""

    def empty(m: re.Match[str]) -> str:
        tag = m[1]
        found = re.search(r'(?<![\w-])class="([^"]*)"', tag)
        classes = found[1].split() if found else []
        clocked = re.search(_DOING_AT, tag) or any(
            c in classes and re.search(rf"\s{a}(?=[=\s/>])", tag) for c, a in CLOCK_WORDS
        )
        return tag if clocked else m[0]

    text = _EVERY_TAG.sub(empty, html.decode())
    return f'W/"{hashlib.blake2b(text.encode(), digest_size=16).hexdigest()}"'


def shapes() -> list[str]:
    """Every shape of a clock word, and of what only looks like one."""
    out = []
    for cls, attr in (*CLOCK_WORDS, ("other", "data-doing-at"), ("pager", "data-since")):
        out += [
            f'<span class="{cls}" {attr}="x">1m</span>',
            f'<span {attr}="x" class="a {cls} b">1m</span> and 2m',
            f'<span class="{cls}" {attr}>1m</span>',
            f'<span class="{cls}" {attr}="x" />1m',
            f'<span class="{cls}" {attr}="x"></span>1m',
            f'<span class="{cls}" {attr}="x">1m',
            f'<h2 class="{cls}" {attr}="x">1m</h2>',
            f'<span class="{cls}x" {attr}="x">1m</span>',
            f'<span class="x-{cls}" {attr}="x">1m</span>',
            f'<span class="{cls}" x-{attr}="x">1m</span>',
            f'<span class="{cls}" {attr}="x" title="a > b">1m</span>',
            f'<span class="{cls}" title="a < b" {attr}="x">1m</span>',
            f'<p>{attr} is a word here, {cls} too</p><b {attr}="x">1m</b>',
            f'<a><span class="{cls}" {attr}="x" data-since="y">1m</span><span class="{cls}" {attr}="z">2h</span></a>',
        ]
    return out


def fleet(root: str, teams: bool = True) -> list[dict[str, Any]]:
    """A team at work, and a stopped one whose summary holds its Repo facet alone."""
    long_ago = (datetime.now(UTC) - timedelta(days=2, hours=12)).isoformat().replace("+00:00", "Z")
    of = {"team": "grind"} if teams else {"team": ""}
    work = [{"ref": "TD-301", "status": "claimed", "at": long_ago, "pr": 811}]
    got = [
        rec("g1", root, progress=work, git={"branch": "td301"}, since=long_ago, created=long_ago, **of),
        rec("g2", root, state="idle", since=long_ago, created=long_ago, **of),
    ]
    if teams:
        got.append(rec("old-1", root, team="old", state="exited", since=long_ago, created=long_ago))
    return got


def seeded(monkeypatch, tmp_path, teams: bool = True):
    """The app on a fake home whose stream can be read: a subscription that answers and pushes nothing."""
    root = str(tmp_path / "samscrape")
    r = reading(root)
    # a bare age (*read 2d ago*) is rightly in the digest: old enough that none turns within the test
    r["read_at"] = r["at"] = (datetime.now(UTC) - timedelta(days=2, hours=12)).isoformat()
    Fake = fake({root: r}, fleet(root, teams))
    call = Fake.call

    async def sized(self, method, **kw):
        if method == "repo_size":
            figures = {"name": "source", "now": 111, "was": None, "on": ""}
            return {"size": {"source": figures, "tests": None, "read_on": "2026-12-23"}}
        return await call(self, method, **kw)

    async def subscribe(self, omit=None, answered=None):
        if answered:
            answered()
        await asyncio.Event().wait()
        yield {}

    Fake.call, Fake.subscribe = sized, subscribe
    return client(monkeypatch, tmp_path, Fake)


def drawn_sums(html: str) -> dict[str, str]:
    (found,) = re.findall(r'<script type="application/json" id="drawnsums">(.*?)</script>', html, re.S)
    return json.loads(found)


def test_the_cheaper_digest_answers_as_the_one_that_tried_every_tag(tmp_path, monkeypatch):
    for one in shapes():
        assert part_etag(one.encode()) == tried_at_every_tag(one.encode()), one
    with seeded(monkeypatch, tmp_path) as c:
        for path in ("/", "/repo/samscrape"):
            page = c.get(path).content
            assert part_etag(page) == tried_at_every_tag(page), path


def first_message(c, load: dict[str, str]) -> dict[str, str]:
    """The digests a stream joining after the load is sent with its first groups message and first cards. A first
    stream holds the run live, so the one that is read joins a seeded run, which sends it every record kept."""
    sums: dict[str, str] = {}
    waiting = {k for k in load if k.startswith("card:")}
    groups = False
    with c.websocket_connect("/events") as held:
        while "groups" not in held.receive_json():
            pass
        with c.websocket_connect("/events") as ws:
            for _ in range(200):
                ev = ws.receive_json()
                sums.update(ev.get("sums") or {})
                groups = groups or "groups" in ev
                waiting -= set(ev.get("sums") or {})
                if groups and not waiting:
                    return sums
    raise AssertionError(f"the stream never sent {waiting}")


@pytest.mark.parametrize("teams", [True, False], ids=["teams", "no team"])
@pytest.mark.parametrize("path", ["/", "/repo/samscrape"], ids=["sessions", "repo"])
def test_a_load_and_the_stream_after_it_hold_equal_digests(tmp_path, monkeypatch, path, teams):
    with seeded(monkeypatch, tmp_path, teams) as c:
        page = c.get(path).text
        load = drawn_sums(page)
        stream = first_message(c, load)
    shared = set(load) & set(stream)
    cards = {k for k in load if k.startswith("card:")}
    assert cards == {f"card:{s['id']}" for s in fleet("", teams)} and cards <= shared
    if path == "/":
        assert "rollup" in shared
    if teams:
        assert shared == set(load)  # every part and card the page drew
        assert "html::repo:samscrape" in shared and any(k.startswith("summary:samscrape:") for k in shared)
        assert {k for k in shared if k.startswith("facet:")} == {f"facet:samscrape:team:{t}" for t in ("grind", "old")}
    assert {k: load[k] for k in shared} == {k: stream[k] for k in shared}


def test_the_repo_pages_team_summaries_carry_the_repo_facet_and_the_size_line_is_the_pages_own(tmp_path, monkeypatch):
    with seeded(monkeypatch, tmp_path) as c:
        page = c.get("/repo/samscrape").text
    top = page[page.index('id="groups"') : page.index('id="repolists"')]
    line = top[: top.index("<section")]
    assert line.count('id="sizeline"') == 1 and top.count('id="sizeline"') == 1
    old = top[top.index('data-key="team:old"') :]
    old = old[: old.index("</section>")]
    assert 'class="facet frepo"' in old and "fmotion" not in old and "fface" not in old


def test_a_part_put_again_carries_no_digest():
    w, s = World(), Sent()
    w.team("t", "a")
    msg, _ = s.message({"event": "session", "id": "a"}, 0.0, card=w.card("a"), making=w.making(), always=True)
    assert set(msg["sums"]) == {
        "card:a",
        "html::repo:r",
        "html:r:team:t",
        "summary:r:team:t",
        "facet:r:team:t",
        "rollup",
    }
    w.cards["a"]["text"] = w.teams["t"]["head"] = w.rollup = "moved"
    msg, _ = s.message({"event": "session", "id": "a"}, 1.0, card=w.card("a"), making=w.making(), always=True)
    assert "sums" not in msg and "html" in msg
    msg, _ = s.message({"event": "groups"}, 1.0 + RESEND, making=w.making())
    assert msg is not None and "sums" not in msg


# -- the page, under node ----------------------------------------------------------------------------------------

LOAD_PROBE = (
    PROBE[: PROBE.index("let kept = null;")]
    + r"""
groups.innerHTML = input.load.page;
rollup.innerHTML = input.load.rollup;
const sums = input.load.sums;
if (sums) body.appendChild(new El("script", { id: "drawnsums" })).textContent = JSON.stringify(sums);
const every = () => [...groups.all(), ...rollup.all()];
let kept = every();
const out = [];
for (const step of input.steps) {
  if (step === "keep") { kept = every(); continue; }
  if (step === "look") {
    const now = every();
    const name = (e) => (String(e.id).startsWith("card-") ? e.id : [...e.classes].join(".") || e.tagName);
    out.push({ page: [ser(groups), ser(rollup)], gone: kept.filter((e) => !now.includes(e)).map(name),
      came: now.filter((e) => !kept.includes(e)).map(name) });
    continue;
  }
  if (step.later) { clock += step.later; continue; }
  AO.orgGroupsEvent(step, input.repo);
}
console.log(JSON.stringify(out));
"""
)
# `outerHTML` as a browser's is: what an element is, so a lane count drawn as the message has it is known for it
LOAD_PROBE = LOAD_PROBE.replace('return this._html || "";', "return JSON.stringify(ser(this));")
_CLOCK = "let clock = 1e12; Date.now = () => clock;\n"  # set before `app.js` runs: its load's instant
LOAD_PROBE = LOAD_PROBE.replace("eval(fs.readFileSync", _CLOCK + "eval(fs.readFileSync")


def loaded(w: World, repo: str = "", sums: bool = True) -> dict[str, Any]:
    """The page as a load of `w` draws it: the items by `org_item.html`, and `#drawnsums`."""
    m = w.making()
    items = [{**e, **{k: html for k, (_, html) in m.items[m.key(n)].items()}} for n, e in enumerate(m.listed or [])]
    if repo:
        items = [g for g in items if g["key"] == f"repo:{repo}" or (g["kind"] == "team" and g["repo"] == repo)]
    cards = {i: w.card(i).html for g in items for i in g.get("ids") or ()}
    rollup = None if repo else m.rollup[1]
    page = "".join(templates.get_template("org_item.html").render(g=g, cards=cards) for g in items)
    return {"page": page, "rollup": rollup or "", "sums": load_sums(items, cards, rollup) if sums else None}


def run(tmp_path: pathlib.Path, load: dict[str, Any], steps: list[Any], repo: str = "") -> list[dict[str, Any]]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe, data = tmp_path / "load_probe.js", tmp_path / "load.json"
    probe.write_text(LOAD_PROBE)
    data.write_text(json.dumps({"repo": repo, "load": load, "steps": steps}))
    got = subprocess.run([node, str(probe), str(APP), str(data)], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    return json.loads(got.stdout)


def named(look: dict[str, Any]) -> set[str]:
    return {n.split(".")[0] for n in look["came"]}


def two() -> tuple[World, Page]:
    w = World()
    w.team("t", "a", "b")
    w.team("u", "z")
    w.cards["a"]["count"] = 2
    return w, Page(w)


def join(p: Page) -> list[Any]:
    """The first groups message and the first cards of a stream that joins now."""
    p.s, p.steps = Sent(), []
    p.make()
    for sid in sorted(p.w.cards):
        p.card(sid)
    return p.steps


def test_the_first_message_over_an_unmoved_fleet_leaves_every_element(tmp_path):
    w, p = two()
    load = loaded(w)
    (got,) = run(tmp_path, load, [*join(p), "look"])
    assert got["came"] == [] and got["gone"] == []
    (drawn,) = run(tmp_path, {**load, "sums": None}, [*join(p), "look"])
    assert {"card-a", "card-z", "head", "tsum", "rline", "rollup"} <= named(drawn)


def test_a_message_with_one_part_moved_draws_that_part_alone(tmp_path):
    w, p = two()
    load = loaded(w)
    w.teams["t"]["head"] = "claimed"
    (got,) = run(tmp_path, load, [*join(p), "look"])
    assert got["came"] == ["head"] and got["gone"] == ["head"]


@pytest.mark.parametrize("what", ["card", "head", "summary", "line", "rollup"])
def test_a_part_that_went_a_b_a_after_the_load_is_drawn(tmp_path, what):
    w, p = two()
    load = loaded(w)
    steps = join(p) + ["look"]
    p.steps = []
    for value in ("9", "0" if what in ("card", "head", "summary") else "1"):
        if what == "card":
            w.cards["b"]["text"] = value
        elif what in ("head", "summary"):
            w.teams["t"][what] = value
        else:
            setattr(w, what, value)
        p.now += 1.0
        p.make()
        p.card("b")
        steps += [*p.steps, "look"]
        p.steps = []
    first, b, a = run(tmp_path, load, steps)
    assert b["page"] != first["page"] and a["page"] == first["page"]


def test_a_cards_digest_is_good_once_though_the_server_sends_it_again_as_forgotten(tmp_path):
    """The load's A is compared and left; B is drawn; the card then moves items, so the server forgets it and sends
    A with its digest again, which the page must draw: it no longer shows the load's."""
    w, p = two()
    load = loaded(w)
    steps = join(p)
    p.steps, p.now = [], 1.0
    w.cards["b"]["text"] = "9"
    p.card("b")
    steps += [*p.steps, "look"]
    p.steps, p.now = [], 2.0
    w.cards["b"]["text"] = "0"
    w.teams["t"]["ids"].remove("b")
    w.teams["u"]["ids"].append("b")
    p.make()
    assert any("card:b" in (s.get("sums") or {}) for s in p.steps)
    b, a = run(tmp_path, load, [*steps, *p.steps, "look"])
    assert '["v", "9"]' in json.dumps(b["page"]) and '["v", "9"]' not in json.dumps(a["page"])


def test_an_item_gone_from_the_first_list_and_back_is_drawn(tmp_path):
    w, p = two()
    load = loaded(w)
    u = w.teams.pop("u")
    z = w.cards.pop("z")
    steps = [*join(p), "look"]
    w.teams["u"], w.cards["z"] = u, z
    p.steps, p.now = [], 1.0
    p.make()
    p.card("z")
    away, back = run(tmp_path, load, [*steps, *p.steps, "look"])
    assert '"team:u"' not in json.dumps(away["page"])
    said = json.dumps(back["page"])
    assert "card-z" in said and said.count('"tsum"') == 2


def test_a_card_whose_lane_count_moved_is_drawn_as_the_load_had_it(tmp_path):
    """A `lanes` moves the pill with no card sent; the card then put, as the load had it, is drawn."""
    w, p = two()
    load = loaded(w)
    w.cards["a"]["count"] = 5  # a sibling's claim: the making carries it
    p.make()
    moved = p.steps + ["look", "keep"]
    w.cards["a"]["count"] = 2
    p.steps = []
    p.card("a")  # the stream's first card of `a`, its markup the load's
    first, after = run(tmp_path, load, [*moved, *p.steps, "look"])
    assert "card-a" in after["came"]


def test_a_card_the_repo_page_dropped_and_puts_again_is_drawn(tmp_path):
    w, p = two()
    load = loaded(w, repo="r")
    w.teams["u"]["repo"] = "other"
    p.make()
    steps = [*p.steps, "look"]
    w.teams["u"]["repo"] = "r"
    p.steps, p.now = [], 1.0
    p.make()
    p.card("z")
    away, back = run(tmp_path, load, [*steps, *p.steps, "look"], repo="r")
    assert "card-z" not in json.dumps(away["page"]) and "card-z" in json.dumps(back["page"])


@pytest.mark.parametrize("why", ["a minute later", "no sums", "no drawnsums"])
def test_what_is_missed_costs_a_draw(tmp_path, why):
    w, p = two()
    load = loaded(w, sums=why != "no drawnsums")
    steps = join(p)
    if why == "no sums":
        steps = [{k: v for k, v in s.items() if k != "sums"} for s in steps]
    if why == "a minute later":
        steps = [{"later": int(RESEND * 1000)}, *steps]
    (got,) = run(tmp_path, load, [*steps, "look"])
    assert {"card-a", "card-z", "head", "tsum", "rline", "rollup"} <= named(got)


@pytest.mark.parametrize("repo", ["", "r"], ids=["sessions", "repo"])
@pytest.mark.parametrize("seed", range(12))
def test_a_loaded_page_is_what_a_page_that_draws_all_it_is_sent_draws(tmp_path, seed, repo):
    """From a load on, random deltas, moves, `gone`s and makings, some before the stream joins."""
    rnd = random.Random(seed)
    w = World()
    w.team("t", "a", "b")
    w.team("u", "c")
    w.team("v", "d", repo="other")
    load = loaded(w, repo=repo)
    p = Page(w)
    every_op = Page(w)
    for _ in range(rnd.randrange(3)):  # what moved while the page loaded
        move_at_random(rnd, p, every_op, f"m{_}")
    join(p)
    p.steps.append("look")
    for n in range(20):
        p.now += rnd.choice((1.0, 1.0, 5.0, 61.0))
        move_at_random(rnd, p, every_op, f"n{n}")
        if rnd.random() < 0.6:
            p.make()
        if rnd.random() < 0.4 and w.cards:
            p.card(rnd.choice(sorted(w.cards)))
        p.steps.append("look")
    mine = run(tmp_path, load, p.steps, repo)
    theirs = run(tmp_path, {**load, "sums": None}, p.steps, repo)
    assert [m["page"] for m in mine] == [t["page"] for t in theirs]
