"""TD-4811 (design §4.5 *Responsiveness*, *What an open page is sent*, item 2): a part of the page is sent only where
it differs from what that page was last sent. The server's memory is read on its own and on the app's own events run;
the page is run under node over a fake DOM, fed by the server's own messages."""

from __future__ import annotations

import json
import pathlib
import random
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import test_ui_events_sent
import test_ui_waiting_wiring
from test_ui_events_sent import Home, sent
from test_ui_org_plus import PROBE as ORG_PROBE
from test_ui_waiting_wiring import member

from shiftlead.ui import fanout as fan_mod
from shiftlead.ui.common import part_etag, templates
from shiftlead.ui.fanout import Stream
from shiftlead.ui.partsput import RESEND, Card, Making, Sent

pytestmark = pytest.mark.unit

APP = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui" / "static" / "app.js"


def lane(n: int) -> str:
    count = {"text": str(n), "kind": "n", "title": "t"} if n else None
    return str(templates.get_template("lanecount.html").module.span(count))


# -- a world the server draws: a repo's line, teams with their members, the rollup --------------------------------


def summary_of(name: str, t: dict[str, Any]) -> str:
    """A team's summary: the Repo facet's empty place, where it draws one, and another facet."""
    slot = '<div data-slot="facet"></div>' if t["hasfacet"] else ""
    return (
        f'<div class="tsum" data-team="{name}" data-v="{t["summary"]}">{slot}'
        f'<div class="facet fmotion" data-v="{t["summary"]}">{t["summary"]}</div></div>'
    )


def facet_of(t: dict[str, Any]) -> str:
    """The Repo facet, with the two things this browser picks on it."""
    if not t["hasfacet"]:
        return ""
    v = t["facet"]
    return (
        f'<div class="facet frepo" data-v="{v}"><b class="fig">{v}</b>'
        '<div class="lv" data-lv="open">o</div><div class="lv" data-lv="week">w</div>'
        '<div class="wv" data-wv="day">d</div><div class="wv" data-wv="month">m</div></div>'
    )


class World:
    """What a making and a card's delta are drawn from. `parts` follows the server's `render_heads`."""

    def __init__(self) -> None:
        self.teams: dict[str, dict[str, Any]] = {}
        self.cards: dict[str, dict[str, Any]] = {}  # id -> {"text", "count"}
        self.rollup = self.line = "1"

    def team(self, name: str, *ids: str, repo: str = "r", **kw: Any) -> None:
        parts = {"head": "0", "summary": "0", "facet": "0", "hasfacet": True, "plus": True}
        self.teams[name] = {"repo": repo, "ids": list(ids), **parts, **kw}
        for i in ids:
            self.cards.setdefault(i, {"text": "0", "count": 0})

    def making(self, flat: bool = False) -> Making:
        rollup = f'<div class="rollup" data-v="{self.rollup}">{self.rollup}</div>'
        if flat:
            return Making({"groups": None, "rollup": rollup})
        line = f'<div class="rline" data-key="repo:r" data-repo="r" data-v="{self.line}">{self.line}</div>'
        groups: list[dict[str, Any]] = [{"kind": "repo", "key": "repo:r", "team": "", "html": line}]
        for name, t in self.teams.items():
            groups.append(
                {
                    "kind": "team",
                    "key": f"team:{name}",
                    "repo": t["repo"],
                    "project": "",
                    "team": name,
                    "manager": "",
                    "live": 1,
                    "ids": list(t["ids"]),
                    "html": f'<span class="head" data-v="{t["head"]}">{t["head"]}</span>',
                    "summary": summary_of(name, t),
                    "facet": facet_of(t),
                    "plus": f'<div class="card sc plus" data-plus="{name}">+</div>' if t["plus"] else "",
                    "lanes": {i: lane(self.cards[i]["count"]) for i in t["ids"]},
                }
            )
        return Making({"groups": groups, "rollup": rollup})

    def card(self, sid: str) -> Card:
        c = self.cards[sid]
        html = (
            f'<div id="card-{sid}" class="card sc" data-id="{sid}" data-name="{sid}" data-rank="1" data-state="idle">'
            f'<div class="r1"><span class="pill">{lane(c["count"])}</span></div>'
            f'<b class="t" data-v="{c["text"]}">{c["text"]}</b></div>'
        )
        return Card({"event": "session", "id": sid, "state": "idle", "rank": 1}, html, lane(c["count"]))


def making(s: Sent, w: World, now: float, **kw: Any) -> tuple[dict[str, Any] | None, set[str]]:
    return s.message({"event": "groups"}, now, making=w.making(**kw))


def delta(s: Sent, w: World, sid: str, now: float) -> dict[str, Any]:
    msg, _ = s.message({"event": "session", "id": sid}, now, card=w.card(sid))
    assert msg is not None
    return msg


def two() -> tuple[World, Sent]:
    w, s = World(), Sent()
    w.team("t", "a", "b")
    w.team("u", "z")
    for sid in w.cards:
        delta(s, w, sid, 0.0)
    making(s, w, 0.0)
    return w, s


def test_each_part_that_goes_a_b_a_is_sent_each_time():
    w, s = two()
    for i, value in enumerate(("B", "1")):
        now = 1.0 + i
        w.cards["a"]["text"] = value
        assert f'data-v="{value}"' in delta(s, w, "a", now)["html"]
        w.teams["t"]["head"] = w.teams["t"]["summary"] = w.rollup = w.line = value
        msg, _ = making(s, w, now)
        (line, t, u) = msg["groups"]
        assert f'data-v="{value}"' in line["html"]
        assert f'data-v="{value}"' in t["html"] and f'data-v="{value}"' in t["summary"]
        assert f'data-v="{value}"' in msg["rollup"]
        assert "html" not in u and "plus" not in t  # the list whole, those parts alone
        assert [g["key"] for g in msg["groups"]] == ["repo:r", "team:t", "team:u"] and u["ids"] == ["z"]
    assert making(s, w, 4.0) == (None, set())  # nothing moved: nothing sent
    w.teams["t"]["head"] = "B"
    msg, _ = making(s, w, 5.0)
    assert "rollup" not in msg
    assert [k for k in msg["groups"][1] if k in ("html", "summary", "plus", "lanes")] == ["html"]


def test_a_part_last_put_a_minute_ago_is_put_again_and_a_card_by_its_next_delta():
    w, s = two()
    assert making(s, w, RESEND - 0.1) == (None, set())
    assert "html" not in delta(s, w, "a", RESEND - 0.1)
    msg, _ = making(s, w, RESEND)
    assert set(msg) == {"event", "groups", "rollup"}
    assert {"html", "summary", "facet", "plus", "lanes"} <= set(msg["groups"][1])
    assert "html" in delta(s, w, "a", RESEND)


def test_a_siblings_claim_that_comes_and_goes_is_put_right():
    w, s = two()
    w.cards["a"]["count"] = 2  # a sibling's claim: the making moves the pill with no delta of a's
    msg, _ = making(s, w, 1.0)
    assert msg["groups"][1]["lanes"]["a"] == lane(2)
    w.cards["a"]["count"] = 0  # …and goes: a's own card is the one already put, and is not sent
    assert "html" not in delta(s, w, "a", 2.0)
    msg, _ = making(s, w, 3.0)
    assert msg["groups"][1]["lanes"]["a"] == ""  # so the making says it
    w.cards["a"]["count"] = 3
    assert "html" in delta(s, w, "a", 4.0)  # a card put with the count its item's lanes now has…
    assert making(s, w, 5.0) == (None, set())  # …so the next making is sent to nobody


def test_a_card_whose_item_changed_is_redrawn_and_a_first_list_only_noted():
    w, s = two()
    w.teams["t"]["repo"] = "other"
    msg, again = making(s, w, 1.0)
    assert again == {"a", "b"} and set(msg["groups"][1]) >= {"html", "summary", "plus", "lanes"}  # a new item: whole
    assert "a" not in s.cards and "z" in s.cards
    w.teams["t"]["repo"] = "r"
    msg, again = making(s, w, 2.0)
    assert again == {"a", "b"} and "html" in msg["groups"][1]  # back: forgotten meanwhile, so whole again
    assert making(Sent(), w, 2.0)[1] == set()
    u = w.teams.pop("u")
    making(s, w, 3.0)
    w.teams["u"] = u
    msg, again = making(s, w, 4.0)
    assert {"html", "summary", "plus"} <= set(msg["groups"][-1]) and again == {"z"}  # gone and back: sent whole
    making(s, w, 5.0, flat=True)
    msg, again = making(s, w, 6.0)
    assert {"html", "summary", "plus"} <= set(msg["groups"][1]) and again == {"a", "b", "z"}


def test_a_message_that_carries_the_card_redraws_it_no_second_time():
    w, s = two()
    w.teams["t"]["ids"].remove("b")
    w.teams["u"]["ids"].append("b")
    w.cards["b"]["text"] = "moved"
    msg, again = s.message({"event": "session", "id": "b"}, 1.0, card=w.card("b"), making=w.making(), always=True)
    assert "html" in msg and again == set()


def test_a_gone_forgets_its_card_and_carries_the_list():
    w, s = two()
    msg, _ = s.message({"event": "gone", "id": "a"}, 1.0, making=w.making(), always=True)
    assert "groups" in msg and "rollup" not in msg and "a" not in s.cards


def test_a_clock_that_moved_on_sends_no_part_whose_ages_the_page_moves_and_one_whose_bare_age_did():
    head = '<span class="dage" data-doing-at="x">{a}</span><span data-doing-at="y">{a}</span>read {b} ago'

    def made(a: str, b: str) -> Making:
        return Making({"groups": [{"key": "team:t", "ids": [], "html": head.format(a=a, b=b)}]})

    s = Sent()
    s.message({"event": "groups"}, 0.0, making=made("1m", "2m"))
    assert s.message({"event": "groups"}, 30.0, making=made("2m", "2m"))[0] is None
    assert s.message({"event": "groups"}, 31.0, making=made("2m", "3m"))[0] is not None
    assert part_etag(b'<span data-doing-at="x">1m</span>') == part_etag(b'<span data-doing-at="x">9h</span>')


# -- the app's own events run ----------------------------------------------------------------------------------


@pytest.fixture
async def home(monkeypatch, tmp_path):
    # a bare age (*read 6s ago*) is rightly in the digest, so the fixture's instants are old enough that none turns
    # within a test: at two and a half days each is drawn *2d* for twelve hours
    long_ago = (datetime.now(UTC) - timedelta(days=2, hours=12)).isoformat().replace("+00:00", "Z")
    for module in (test_ui_events_sent, test_ui_waiting_wiring):
        monkeypatch.setattr(module, "NOW", long_ago)
    h = Home(monkeypatch, tmp_path, member("d1", str(tmp_path / "samscrape"), team="db", state="working"))
    try:
        yield h
    finally:
        h.stop()


async def test_one_record_twice_is_one_card_and_two_events_and_a_later_stream_gets_its_own(home):
    def g1(s: Stream) -> list[bool]:
        """Whether each `session` event of `g1` put for `s` since the last look carried its card."""
        return ["html" in e for e in sent(s) if e["event"] == "session" and e["id"] == "g1"]

    first = await home.join()
    await home.quiet()
    sent(first)
    await home.delta(home.g1, tail=["b"])
    late = await home.join()
    assert g1(late) == [True]  # its own, though the first page has this one
    await home.delta(home.g1)
    assert g1(first) == [True, False] and g1(late) == [False]


async def test_one_teams_claim_sends_the_list_whole_and_that_teams_parts_alone(home):
    page = await home.join()
    await home.quiet()
    sent(page)
    await home.delta(home.g1, progress=[])
    await home.on(fan_mod.HEADS_DELTA_EVERY)
    (made,) = [e for e in sent(page) if "groups" in e]
    by_key = {g["key"]: g for g in made["groups"]}
    assert {"team:grind", "team:db"} <= set(by_key)
    assert not {"html", "summary", "plus", "lanes"} & set(by_key["team:db"])
    assert {"html", "summary", "lanes"} & set(by_key["team:grind"])


# -- the page, fed by the server's own messages, under node ----------------------------------------------------

PROBE = (
    ORG_PROBE[: ORG_PROBE.index("// the page: the filter box")]
    + r"""
El.prototype.replaceWith = function (n) {
  const p = this.parentElement; if (n.parentElement) n.remove();
  p.children[p.children.indexOf(this)] = n; n.parentElement = p; this.parentElement = null;
};
Object.defineProperty(El.prototype, "innerHTML", { set(html) {
  this.children = []; this._text = "";
  const stack = [this];
  for (const m of String(html).matchAll(/<(\/?)([a-z0-9]+)([^>]*)>|([^<]+)/g)) {
    if (m[4] !== undefined) { if (m[4].trim()) stack[stack.length - 1]._text += m[4].trim(); continue; }
    if (m[1]) { stack.pop(); continue; }
    const e = new El(m[2]);
    for (const a of m[3].matchAll(/([\w-]+)="([^"]*)"/g)) e.setAttribute(a[1], a[2]);
    stack[stack.length - 1].appendChild(e);
    stack.push(e);
  }
} });
El.prototype.after = function (n) {
  const p = this.parentElement; if (n.parentElement) n.remove();
  p.children.splice(p.children.indexOf(this) + 1, 0, n); n.parentElement = p;
};
const data = (e) => Object.entries(e.dataset).filter(([k]) => k !== "laid").sort();
const ser = (e) => [e.tagName, e.id || "", [...e.classes].sort(), data(e), !!e.hidden, e._text, e.children.map(ser)];
Object.defineProperty(El.prototype, "outerHTML", { get() { return this._html || ""; } });
El.prototype.insertAdjacentHTML = function (_w, html) {
  const t = document.createElement("template"); t.innerHTML = html; this.appendChild(t.content.firstElementChild);
};
const input = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const groups = body.appendChild(new El("div", { id: "groups" }));
const rollup = body.appendChild(new El("div", { id: "rollup" }));
for (const id of ["queuealerts", "queueneeds"]) body.appendChild(new El("span", { id }));
let kept = null;
const out = [];
for (const step of input.steps) {
  if (step === "keep") { kept = [...groups.all()]; continue; }
  if (step === "look") {
    const left = kept ? kept.filter((e) => !groups.all().includes(e)).length : 0;
    out.push({ page: [ser(groups), ser(rollup)], same: left });
    continue;
  }
  if (step.counts) { AO.drawCounts(step.counts); continue; }
  AO.orgGroupsEvent(step, input.repo);
}
console.log(JSON.stringify(out));
"""
)


def run_page(tmp_path, steps: list[Any], repo: str = "") -> list[dict[str, Any]]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe, data = tmp_path / "parts_probe.js", tmp_path / "parts.json"
    probe.write_text(PROBE)
    data.write_text(json.dumps({"repo": repo, "steps": steps}))
    got = subprocess.run([node, str(probe), str(APP), str(data)], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    return json.loads(got.stdout)


class Page:
    """One stream and what it is put: `steps` for the node probe, the redraws the server asks for run at once."""

    def __init__(self, w: World) -> None:
        self.w, self.s, self.steps, self.now = w, Sent(), [], 0.0

    def put(self, msg: dict[str, Any] | None, again: set[str]) -> None:
        if msg is not None:
            self.steps.append(msg)
        for sid in sorted(again):
            self.put(*self.s.message({"event": "session", "id": sid}, self.now, card=self.w.card(sid)))

    def make(self, flat: bool = False) -> None:
        self.put(*making(self.s, self.w, self.now, flat=flat))

    def card(self, sid: str, reshaped: bool = False) -> None:
        more = {"making": self.w.making(), "always": True} if reshaped else {}
        self.put(*self.s.message({"event": "session", "id": sid}, self.now, card=self.w.card(sid), **more))

    def gone(self, sid: str) -> None:
        self.put(*self.s.message({"event": "gone", "id": sid}, self.now, making=self.w.making(), always=True))


def test_the_page_keeps_every_other_part_as_the_same_elements(tmp_path):
    w = World()
    w.team("t", "a", "b")
    w.team("u", "z")
    p = Page(w)
    for sid in w.cards:
        p.card(sid, reshaped=True)
    p.make()
    p.steps.append("keep")
    w.teams["t"]["head"] = "claimed"
    p.now = 1.0
    p.make()
    p.steps.append("look")
    (got,) = run_page(tmp_path, p.steps)
    assert got["same"] == 1  # t's old head span alone left: every other element is the one there was
    assert "claimed" in json.dumps(got["page"])


def test_a_repo_page_keeps_its_list_and_draws_a_team_that_left_and_came_back(tmp_path):
    w = World()
    w.team("t", "a", "b")
    w.team("u", "z", repo="other")
    p = Page(w)
    p.make()
    p.card("a")
    p.card("b")
    p.card("z")
    p.steps.append("look")
    for repo in ("other", "r"):  # the team moves away and back, with no delta of its members
        w.teams["t"]["repo"] = repo
        p.now += 1.0
        p.make()
        p.steps.append("look")
    first, away, back = run_page(tmp_path, p.steps, repo="r")
    assert "card-z" not in json.dumps(first["page"])  # a card of another repo is dropped
    assert "card-a" not in json.dumps(away["page"])
    assert back["page"] == first["page"]


def test_a_card_with_no_list_is_put_in_the_item_that_names_it(tmp_path):
    w = World()
    w.team("t", "a")
    w.team("v", "b")
    p = Page(w)
    p.make()
    p.card("b")
    p.steps.append("look")
    (got,) = run_page(tmp_path, p.steps, repo="r")
    assert "card-b" in json.dumps(got["page"][0][6][-1])  # v's section, the last, not the first grid


def test_a_fleet_with_no_team_takes_its_deltas_and_nothing_drawn_goes(tmp_path):
    w = World()
    w.team("t", "a", "b")
    p = Page(w)
    p.make()
    p.card("a")
    p.card("b")
    p.make(flat=True)
    w.cards["a"]["text"] = "new"
    p.now = 1.0
    p.card("a")
    p.steps.append("look")
    (got,) = run_page(tmp_path, p.steps, repo="r")
    said = json.dumps(got["page"])
    assert "card-a" in said and "card-b" in said and "new" in said


def change_a_part(rnd: random.Random, w: World, op: str, team: str, sid: str) -> None:
    """A move that changes what one part draws."""
    if op == "text":
        w.cards[sid]["text"] = rnd.choice("xy")
    elif op == "count":
        w.cards[sid]["count"] = rnd.randrange(3)
    elif op in ("head", "summary", "facet"):
        w.teams[team][op] = rnd.choice("xy")
    elif op == "hasfacet":
        w.teams[team]["hasfacet"] = not w.teams[team]["hasfacet"]
    elif op == "plus":
        w.teams[team]["plus"] = not w.teams[team]["plus"]
    elif op == "line":
        w.line = rnd.choice("12")
    elif op == "rollup":
        w.rollup = rnd.choice("12")
    elif op == "repo":
        w.teams[team]["repo"] = rnd.choice(("r", "other"))


def move_at_random(rnd: random.Random, some: Page, every: Page, new_id: str) -> None:
    """One random move of the world `some` and `every` draw, and the delta, if any, that says it."""
    w = some.w
    parts = ("head", "summary", "facet", "hasfacet", "plus", "line", "rollup")
    ops = ("text", "count", *parts, "move", "repo", "gone", "new", "delta")
    op = rnd.choice(ops)
    team = rnd.choice(sorted(w.teams))
    sid = rnd.choice(sorted(w.cards))
    change_a_part(rnd, w, op, team, sid)
    if op in ("move", "gone") and len(w.cards) > 1:
        for t in w.teams.values():
            if sid in t["ids"]:
                t["ids"].remove(sid)
        if op == "move":
            w.teams[team]["ids"].append(sid)
        else:
            del w.cards[sid]
            some.gone(sid)
            every.steps.append({"event": "gone", "id": sid})
    elif op == "new":
        sid = new_id
        w.cards[sid] = {"text": "0", "count": 0}
        w.teams[team]["ids"].append(sid)
        some.card(sid, reshaped=True)
    says = op == "delta" or (op in ("text", "count") and rnd.random() < 0.7)
    if says and sid in w.cards:
        some.card(sid, reshaped=rnd.random() < 0.2)


@pytest.mark.parametrize("repo", ["", "r"], ids=["sessions", "repo"])
@pytest.mark.parametrize("seed", range(12))
def test_the_page_is_what_a_page_sent_every_part_every_time_draws(tmp_path, seed, repo):
    """A run of random deltas, moves between teams and repos, `gone`s and makings: the page sent only what differs
    draws the same markup as one sent every part every time."""
    rnd = random.Random(seed)
    w = World()
    w.team("t", "a", "b")
    w.team("u", "c")
    w.team("v", "d", repo="other")
    some, every = Page(w), Page(w)

    def full(extra: str = "") -> None:
        """The other page: the list, every card, the list again."""
        flat = bool(extra)
        for sid in [None, *w.cards, None]:
            every.s = Sent()
            every.make(flat=flat) if sid is None else every.card(sid)

    for sid in w.cards:
        some.card(sid, reshaped=True)
    some.make()
    full()
    for n in range(40):
        some.now += rnd.choice((1.0, 1.0, 5.0, 61.0))
        move_at_random(rnd, some, every, f"n{n}")
        # both pages have now had every card's latest delta and a making
        for i in sorted(w.cards):
            some.card(i)
        some.make()
        full()
        some.steps.append("look")
        every.steps.append("look")
    mine = run_page(tmp_path, some.steps, repo)
    theirs = run_page(tmp_path, every.steps, repo)
    assert [m["page"] for m in mine] == [t["page"] for t in theirs]


def card_of(node: list[Any], sid: str) -> list[Any] | None:
    """The card of `sid` in a serialised page (the probe's `ser`: the id second, the children last)."""
    if len(node) > 1 and node[1] == f"card-{sid}":
        return node
    return next((got for c in node[-1] if isinstance(c, list) and (got := card_of(c, sid))), None)


def test_the_page_shows_a_again_after_b_and_drops_the_marks_apply_moves(tmp_path):
    """A card, a header, a summary, a line and the rollup go A, B, A. With B an **Apply**'s marks (*flow changed*
    on the header and on a member's card), the next making and the member's next delta take them off."""
    w = World()
    w.team("t", "a", "b")
    p = Page(w)
    for sid in w.cards:
        p.card(sid, reshaped=True)
    p.make()
    p.steps.append("look")
    for value in ("flowchanged", None):
        t = w.teams["t"]
        t["head"] = t["summary"] = w.rollup = w.line = w.cards["a"]["text"] = value or "0"
        if value is None:
            w.rollup = w.line = "1"
        p.now += 1.0
        p.make()
        p.card("a")
        p.steps.append("look")
    first, marked, after = run_page(tmp_path, p.steps)
    assert "flowchanged" in json.dumps(card_of(marked["page"][0], "a")) and marked["page"] != first["page"]
    assert after["page"] == first["page"]


def test_the_top_bars_numbers_reach_the_rollup_at_the_next_poll_with_no_rollup_sent(tmp_path):
    w = World()
    w.team("t", "a")
    p = Page(w)
    rollup = (
        '<div class="rollup"><span data-queue-needs="">0</span>'
        '<span class="overdue hidden"><span data-inbox-overdue="">0</span></span></div>'
    )
    p.put({"event": "groups", "rollup": rollup}, set())
    p.steps += ["look", {"counts": {"needs": 13, "alerts_n": 6, "overdue_n": 4}}, "look"]
    before, after = run_page(tmp_path, p.steps)
    said = [json.dumps(x["page"][1]) for x in (before, after)]
    assert not any(f'"{n}"' in said[0] for n in (13, 4))
    assert all(f'"{n}"' in said[1] for n in (13, 4))  # *n on the Queue* is the two numbers' sum, 6 + 7


async def test_a_card_whose_item_moved_with_no_delta_of_its_own_is_redrawn_on_the_apps_run(home):
    page = await home.join()
    await home.quiet()
    sent(page)
    home.fan.run.state.known["d1"]["team"] = "web"  # its item changes, and no event of d1's says so
    await home.on(fan_mod.HEADS_IDLE_EVERY)
    got = sent(page)
    assert [e["event"] for e in got] == ["groups", "session"]
    assert got[1]["id"] == "d1" and "html" in got[1]


# -- presses and the rollup's menu ------------------------------------------------------------------------------


def test_apply_puts_its_button_back_on_success_too():
    js = APP.read_text()
    body = js[js.index("async function flowApply") :]
    body = body[: body.index("\n  }\n")]
    assert "} finally {" in body and body.index("} finally {") < body.index("btn.disabled = false;")


ROLLUP_PROBE = r"""
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [] });
const boxL = [];
const menu = { hidden: true, focus: noop, contains: () => false, querySelector: () => null, querySelectorAll: () => [],
  parentElement: { contains: () => false } };
const btn = { dataset: { menu: "more" }, isConnected: true, nextElementSibling: menu, focus: noop, setAttribute: noop,
  closest: (s) => (s === "[data-menu]" ? btn : s === "tr" ? { dataset: { row: "team:t" } } : null) };
const box = { innerHTML: "A", addEventListener: (type, fn) => boxL.push({ type, fn }) };
const document = { documentElement: el(), body: el(), activeElement: null, createElement: el,
  querySelector: (s) => (s === "#rollup" ? box : null), querySelectorAll: () => [], addEventListener: noop };
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
window.AO.rollupWire(box);
const press = () => boxL.filter((x) => x.type === "click").forEach((l) => l.fn({ target: btn, preventDefault: noop }));
press();
window.AO.swapRollup("B"); window.AO.swapRollup("A2");
const open = box.innerHTML;
press();
console.log(JSON.stringify([open, box.innerHTML]));
"""


def test_a_rollup_held_by_its_open_menu_draws_the_newest_once_it_closes(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    probe = tmp_path / "rollup.js"
    probe.write_text(ROLLUP_PROBE)
    got = subprocess.run([node, str(probe), str(APP)], capture_output=True, text=True, timeout=30)
    assert got.returncode == 0, got.stderr
    assert json.loads(got.stdout) == ["A", "A2"]
