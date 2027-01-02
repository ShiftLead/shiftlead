"""TD-2406, design §4.5a *Inbox row: promote* (**Promote `<sha7>`**) and *Queue page, Recently completed: promote
line* (§4.5 screen 12 *Recently completed*, §6 *The newest green commit*): the page side of the newest commit the
home's precheck passed. Where the promote reading carries `green`, the Inbox row and the Queue's Recently completed
group each draw *passed precheck: `<sha7>` …* and **Promote `<sha7>`**, whose press calls `promote` with `green` and
that commit; without one neither draws it. The Queue line is keyed `promote-<repo>`, at the head of the group's panel
above any kept card, in no count; its patch code (`AO.qPromoteDiff`, `AO.qPromoteSettle`, `AO.qPromoteDraw`,
`AO.qPromoteGone`, `AO.qPromoteRestore`) runs here under node on `test_ui_press_draw`'s small DOM."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_ui_press_draw import APP_JS, PROBE
from test_ui_queue import client, fake, queue

from shiftlead.ui import app as uiapp
from shiftlead.ui import common, needs
from shiftlead.ui.app import inbox_sections, promote_rows, templates

LIVE, MAIN, GREEN = "4" * 40, "9" * 40, "7" * 40
AT = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def reading(**kw) -> dict:
    return {
        "live": LIVE,
        "main": MAIN,
        "ahead": 3,
        "checks": "pending",
        "auto": False,
        "moved": "2026-12-16T11:00:00+00:00",
        "green": {"sha": GREEN, "subject": "TD-1: a fix", "at": (AT - timedelta(minutes=5)).isoformat(), "behind": 2},
        **kw,
    }


PASSED = " · passed precheck: 7777777 5m, 2 behind main"


def row(**kw) -> dict:
    (r,) = promote_rows({"shiftlead": reading(**kw)}, AT)
    return r


def promote_lines(promotes, at) -> list[dict]:
    """The Queue's promote lines as the page makes them (§4.5d *The promote line*): from the FYI promote rows."""
    return needs.promote_lines({"fyi": promote_rows(promotes, at)})


def render(r: dict, section: str) -> str:
    return templates.get_template("inbox_rows.html").render(rows=[r], section=section)


# ── the Inbox row ────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_row_adds_the_green_commit_after_its_checks_part_on_every_form_that_draws_promote():
    r = row()  # `auto` off, counted
    assert r["text"] == "shiftlead · live 4444444 · main 9999999, 3 commits ahead · checks pending" + PASSED
    assert r["green"] == {"sha": GREEN, "sha7": "7777777", "age": "5m", "behind": 2, "subject": "TD-1: a fix",
                          "at": reading()["green"]["at"]}  # fmt: skip
    assert inbox_sections([], states=[r])["count"] == 1  # in no count of its own: the row's one
    # under `auto`, in FYI: the clause after the checks part, `auto`'s words after it
    r = row(auto=True, acts={"settles_in": 360})
    assert r["auto_row"] and r["fyi"] and r["green"]
    assert r["text"].endswith(" · checks pending" + PASSED + " · auto on · settles in 6 min")
    assert inbox_sections([], states=[r])["count"] == 0  # it moves the row to no other heading
    # the standing wait's
    r = row(auto=True, stale={"since": "2026-12-16T09:00:00+00:00", "why": "checks pending"})
    assert r["stale"] and r["green"] and (" · checks pending" + PASSED + " · auto has not promoted") in r["text"]
    # a failed precheck on main's head's
    r = row(precheck_failed={"sha": MAIN, "log": "/l", "tail": ["boom"]})
    assert r["precheck_failed"] and r["text"].endswith(" · checks failed on 9999999" + PASSED)
    # a failure's, at any commit
    failed = {"sha": "8" * 40, "blocks": "8" * 40, "at": "2026-12-16T11:30:00+00:00", "why": "it broke", "log": "/l"}
    for auto in (False, True):
        r = row(auto=auto, failed=failed)
        assert r["failed"] and r["green"] and PASSED in r["text"]


def test_no_form_that_green_cannot_be_read_beside_draws_it():
    flight = {"sha": MAIN, "at": "2026-12-16T11:55:00+00:00", "by": "person", "log": "/l"}
    held = {"sha": LIVE, "from": "6" * 40, "main": MAIN, "at": "2026-12-16T10:00:00+00:00"}
    for kw in ({"inflight": flight}, {"held": held}, {"live": MAIN, "ahead": 0, "by_hand": True}):
        r = row(**kw)
        assert r["green"] is None and "passed precheck" not in r["text"], kw
    assert row(green=None)["green"] is None and "passed precheck" not in row(green=None)["text"]


def test_the_rows_button_follows_promote_and_sends_green_and_the_commit():
    html = render(row(), "needs")
    green = '<button class="btn sm" type="button" data-act="promote" data-id="person" data-repo="shiftlead"'
    green += f' data-green="1" data-sha="{GREEN}"'
    assert green in html and 'data-tip="promote-green"' in html
    assert ">Promote 7777777</button>" in html
    assert html.index(">Promote</button>") < html.index('data-green="1"') < html.index("Snooze ▾")
    html = render(row(auto=True), "fyi")
    assert html.index(">Promote now</button>") < html.index('data-green="1"')
    assert 'data-green="1"' not in render(row(green=None), "needs")
    flight = {"sha": MAIN, "at": "2026-12-16T11:55:00+00:00", "by": "person", "log": "/l"}
    assert 'data-green="1"' not in render(row(inflight=flight), "fyi")


# ── the press ────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def page(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    (home / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    calls: list[tuple[str, dict]] = []
    refuse: list[str] = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            calls.append((method, params))
            if method == "promote" and refuse:
                from sessionorc.client import AgentError

                raise AgentError(refuse[0])
            if method == "promote":
                return {"repo": "shiftlead", "sha": params.get("sha") or MAIN, "started": "t", "log": "/l",
                        "green": bool(params.get("green")), "behind": 2}  # fmt: skip
            return {}

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    with TestClient(uiapp.create_app()) as c:
        yield c, calls, refuse


def test_the_press_calls_promote_with_green_and_the_commit_shown(page):
    c, calls, _ = page
    got = c.post("/api/person/promote", json={"repo": "shiftlead", "green": True, "sha": GREEN.upper()})
    assert got.status_code == 200 and got.json()["sha"] == GREEN and got.json()["green"] is True
    assert [p for m, p in calls if m == "promote"] == [{"repo": "shiftlead", "green": True, "sha": GREEN}]
    # the commit it shows is the commit it sends: never none
    assert c.post("/api/person/promote", json={"repo": "shiftlead", "green": True}).status_code == 400
    # the plain press is as it was
    calls.clear()
    assert c.post("/api/person/promote", json={"repo": "shiftlead"}).status_code == 200
    assert [p for m, p in calls if m == "promote"] == [{"repo": "shiftlead"}]


def test_a_refusal_comes_back_in_the_rpcs_words_and_is_drawn_in_place(page):
    c, _, refuse = page
    refuse.append("promote shiftlead --green refused — 7777777 is not ahead of live")
    got = c.post("/api/person/promote", json={"repo": "shiftlead", "green": True, "sha": GREEN})
    assert got.status_code != 200 and "7777777 is not ahead of live" in got.text
    # the page draws it in place: the Queue line by its key, the Inbox row by its kept press error (left, refreshed)
    js = APP_JS.read_text()
    assert 'if (action === "promote" && atPromote) AO.qPromoteRefused(atPromote, `not promoted: ${e.message}`);' in js
    body = 'body = { repo: b.dataset.repo, green: true, sha: b.dataset.sha || "" };'
    assert f'if (action === "promote" && b.dataset.green) {body}' in js
    assert "AO.qPromotePressed(atPromote, String(res.sha || b.dataset.sha" in js


# ── the Queue's promote line ─────────────────────────────────────────────────────────────────────────────────────


def test_one_line_per_fyi_repo_in_repo_name_order_with_the_rows_sentence_and_the_commits_subject():
    promotes = {
        "zz": reading(auto=True),
        "aa": reading(auto=True, acts={"settles": "2026-12-16T12:04:00+00:00"}),
        "mm": reading(green=None, auto=True),
        # each needs the person, so its row is in Also for you and it has no line (§4.5d)
        "nn": reading(),
        "ff": reading(auto=True, checks="failed", failed={"sha": MAIN, "why": "x"}),
    }
    got = promote_lines(promotes, AT)
    assert [x["repo"] for x in got] == ["aa", "mm", "zz"] and got[0]["qid"] == "promote-aa"
    texts = [common.said_text(x["parts"]) for x in got]
    assert "passed precheck: 7777777 TD-1: a fix · 5m, 2 behind main" in texts[0] and "auto on" in texts[0]
    assert "passed precheck" not in texts[1] and got[1]["block"] == {"css": "open", "word": "3", "sub": "not live yet"}
    assert got[0]["block"] == {"css": "done", "word": "1", "sub": "ready to go live"} and got[0]["button"] == "now"
    assert got[0]["green"]["sha"] == GREEN
    assert promote_lines({}, AT) == []


def test_each_fyi_form_of_the_row_has_its_line():
    flight = {"sha": MAIN, "by": "person", "at": AT.isoformat()}
    failed = {"sha": "8" * 40, "why": "smoke", "exit": 2, "tail": ["boom"]}
    forms = {
        "inflight": reading(inflight=flight),
        "retry": reading(auto=True, failed=failed),
        "notnow": reading(auto=True, unmet={"name": "clean", "text": "the checkout is dirty"}),
        "byhand": reading(live=MAIN, by_hand=True),
    }
    got = {x["repo"]: x for x in promote_lines(forms, AT)}
    assert sorted(got) == sorted(forms)
    assert got["inflight"]["button"] == "" and got["inflight"]["block"] == {
        "css": "done",
        "word": "Going live",
        "sub": MAIN[:7],
    }
    assert got["retry"]["failed"] == failed and got["retry"]["button"] == "promote" and got["retry"]["unmet"] is None
    assert got["notnow"]["unmet"] == "the checkout is dirty"
    assert got["byhand"]["block"]["word"] == "Not tagged" and got["byhand"]["button"] == "promote"


def test_the_line_is_in_no_count():
    sections = inbox_sections([], states=promote_rows({"s": reading(auto=True)}, AT), now=AT)
    assert sections["count"] == 0 and needs.promote_lines(sections)[0]["qid"] == "promote-s"


class _Host:
    """`fake`'s client with the home's promote reading on `host`."""

    def __init__(self, q, promotes):
        self.base, self.promotes = fake(q), promotes

    def __call__(self, *a, **k):
        base, promotes = self.base(), self.promotes

        class C:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def call(self, method, **kw):
                if method == "host":
                    return {"name": "kmaster", "promotes": promotes}
                return await base.call(method, **kw)

        return C()


def _completed(html: str) -> str:
    return html[html.index('id="qcompleted"') : html.index('id="qinprogress"')]


def test_the_queue_draws_the_line_at_the_head_of_recently_completed_keyed_and_uncounted(tmp_path, monkeypatch):
    bare = client(monkeypatch, tmp_path, _Host(queue(), {})).get("/queue?part=1").text
    html = client(monkeypatch, tmp_path, _Host(queue(), {"s": reading(auto=True)})).get("/queue?part=1").text
    g = _completed(html)
    line = 'id="promote-s" data-qid="promote-s" data-repo="s"'
    assert line in g and html.count('data-qid="promote-s"') == 1
    assert g.index(line) < g.index('class="rlist qdone"')  # at the panel's head, above the lines
    assert (
        "s · live 4444444 · main 9999999, 3 commits ahead · checks pending · passed precheck: 7777777 TD-1: a fix" in g
    )
    assert f'data-repo="s" data-green="1" data-sha="{GREEN}"' in g
    assert ">Promote 7777777</button>" in g
    # in no group's count and no number: the headings and the counts read as without it
    heads = lambda h: re.findall(r'class="qshare" data-of="(\d+)"', h)  # noqa: E731
    assert heads(html) == heads(bare) and _completed(bare).count("qpromote") == 0
    assert re.findall(r"<b>(\d+)</b>", html) == re.findall(r"<b>(\d+)</b>", bare)


def test_the_line_is_drawn_above_a_kept_card_whatever_the_picks_and_though_no_line_is_listed(tmp_path, monkeypatch):
    q = queue()
    q["completed"] = []  # the window lists no line: the panel is drawn for it, its count (0)
    q["cards"][0]["rows"], q["cards"][0]["done"] = [], 0
    html = client(monkeypatch, tmp_path, _Host(q, {"s": reading(auto=True)})).get("/queue?part=1").text
    g = _completed(html)
    assert 'data-qid="promote-s"' in g and '<span class="qshare" data-of="0">' in g
    src = (APP_JS.parents[1] / "templates" / "queue_part.html").read_text()
    head, kept = "{{ promote_lines_html(q.promote) }}\n  {#- a kept card", '{% if q.kept %}<div class="qcards qkepts">'
    assert src.index(head) < src.index(kept)
    # a find that names nothing in it, and **Needs you**, hide it (§4.5d *The filters*)
    for query in ("find=nothing-at-all", "filter=needs-you"):
        hidden = client(monkeypatch, tmp_path, _Host(q, {"s": reading(auto=True)})).get(f"/queue?part=1&{query}").text
        assert 'class="qpromote tkt row gap wrap qoff"' in hidden


# ── the line's patch code, under node ────────────────────────────────────────────────────────────────────────────

CASES = r"""
global.CSS = { escape: (s) => s };
const line = (repo, sha) => h("div", "qpromote", { "data-qid": "promote-" + repo, "data-sha": sha }, [
  h("span", "qptext", { text: repo + " · passed precheck: " + sha }),
  h("span", "qpact", {}, [h("button", "btn sm", { "data-act": "promote", "data-green": "1", "data-sha": sha })])]);
const panel = (lines) => h("section", "qgroup", { "data-group": "completed" }, [h("div", "qpromotes", {}, lines)]);
out.diff_same = AO.qPromoteDiff(panel([line("a", "7")]), panel([line("a", "8")]), false);
out.diff_arrive = AO.qPromoteDiff(panel([]), panel([line("a", "7"), line("b", "7")]), false);
out.diff_leave = AO.qPromoteDiff(panel([line("a", "7")]), panel([]), false);
out.diff_own = AO.qPromoteDiff(panel([line("a", "7")]), panel([]), false, (k) => k === "promote-a");
out.diff_folded = AO.qPromoteDiff(panel([line("a", "7")]), panel([line("b", "7")]), true);
// gone — refresh: its button hidden by `qgone`, its words drawn once, taken off again
const g = line("a", "7");
AO.qPromoteGone(g, true); AO.qPromoteGone(g, true);
out.gone = { cls: g.className, words: g.querySelectorAll(".qgonew").map((x) => x.textContent) };
AO.qPromoteGone(g, false);
out.ungone = { cls: g.className, words: g.querySelectorAll(".qgonew").length };
// its own press: the button hidden, *promoting <sha7> · started <t>* in its place, a refusal and a gone mark cleared
const p = line("a", "7777777aaaa");
p.appendChild(h("span", "qprefused", { text: "not promoted: x" }));
AO.qPromoteGone(p, true);
AO.qPromoteDraw(p, { sha: "7777777aaaa", at: "2026-12-16T12:00:00Z" });
AO.qPromoteDraw(p, { sha: "7777777aaaa", at: "2026-12-16T12:00:00Z" });
out.pressed = { act: p.querySelector(".qpact").hidden, words: p.querySelectorAll(".qppress").map((x) => x.textContent),
  at: p.querySelector(".qppress .localtime").dataset.at, refused: p.querySelectorAll(".qprefused").length,
  gone: p.classList.contains("qgone") };
// after a whole draw: kept where the reading still draws the line, let go where it does not
AO.qPromoted = { "promote-a": { sha: "7777777aaaa", at: "t" }, "promote-z": { sha: "1", at: "t" } };
const root = panel([line("a", "7777777aaaa")]);
AO.qPromoteReapply(root);
out.reapply = { kept: Object.keys(AO.qPromoted), act: root.querySelector(".qpact").hidden };
// a second green commit after an accepted press (§6's case: merges outpacing the precheck): the keep applies only to
// the pressed commit's line, so the reading's later commit is the line's value, its button shown
const pressed = (sha) => { const el = line("a", sha); AO.qPromoteDraw(el, { sha, at: "t" }); return el; };
let drawn = panel([pressed("a11ce51")]);
AO.qPromoted = { "promote-a": { sha: "a11ce51", at: "t" } };
let own = AO.qPromoteSettle(drawn, panel([line("a", "b0b0b0b")]));
out.second = { kept: Object.keys(AO.qPromoted), own: own("promote-a"),
  diff: AO.qPromoteDiff(drawn, panel([line("a", "b0b0b0b")]), false, own) };
AO.qPromoted = { "promote-a": { sha: "a11ce51", at: "t" } };
const whole = panel([line("a", "b0b0b0b")]);
AO.qPromoteReapply(whole);
out.second_whole = { kept: Object.keys(AO.qPromoted), act: whole.querySelector(".qpact").hidden,
  words: whole.querySelectorAll(".qppress").length };
// the reading drops the pressed line: its own leaving, never counted or drawn gone, and the keep let go, so a later
// commit's line is the reading's
drawn = panel([pressed("a11ce51")]);
AO.qPromoted = { "promote-a": { sha: "a11ce51", at: "t" } };
own = AO.qPromoteSettle(drawn, panel([]));
out.left = { kept: Object.keys(AO.qPromoted), own: own("promote-a"),
  mark: drawn.querySelector(".qpromote").dataset.qpleft,
  diff: AO.qPromoteDiff(drawn, panel([]), false, own) };
own = AO.qPromoteSettle(drawn, panel([line("a", "b0b0b0b")]));
out.left_back = { kept: Object.keys(AO.qPromoted),
  diff: AO.qPromoteDiff(drawn, panel([line("a", "b0b0b0b")]), false, own) };
// the same commit still offered: kept
drawn = panel([pressed("a11ce51")]);
AO.qPromoted = { "promote-a": { sha: "a11ce51", at: "t" } };
AO.qPromoteSettle(drawn, panel([line("a", "a11ce51")]));
out.still = Object.keys(AO.qPromoted);
// a refusal drawn in place is drawn again on the line a re-read puts in, while it offers the refused commit
AO.qPromoted = {};
const page = panel([line("a", "a11ce51")]);
const was = document.querySelector;
document.querySelector = (sel) => page.querySelector(sel);
AO.qPromoteRefused("promote-a", "not promoted: main moved");
document.querySelector = was;
const reread = line("a", "a11ce51");  // the re-read's copy, as `swapIn` puts it in
AO.qPromoteRestore(reread);
out.refused_reread = reread.querySelectorAll(".qprefused").map((x) => x.textContent);
const wholeR = panel([line("a", "a11ce51")]);
AO.qPromoteReapply(wholeR);
out.refused_whole = wholeR.querySelectorAll(".qprefused").map((x) => x.textContent);
const later = line("a", "b0b0b0b");
AO.qPromoteRestore(later);
out.refused_later = { words: later.querySelectorAll(".qprefused").length, kept: Object.keys(AO.qPromoteRefusals) };
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def got(tmp_path_factory) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    probe = tmp_path_factory.mktemp("promote_line") / "promote_line_probe.js"
    probe.write_text(PROBE.split("// ---- fixtures")[0] + "const out = {};\n" + CASES)
    run = subprocess.run(["node", str(probe), str(APP_JS)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_a_value_change_counts_nothing_an_arrival_is_new_and_a_leaving_done(got):
    assert got["diff_same"] == {"new": 0, "done": 0, "gone": []}
    assert got["diff_arrive"] == {"new": 2, "done": 0, "gone": []}
    assert got["diff_leave"] == {"new": 0, "done": 1, "gone": ["promote-a"]}


def test_a_leaving_its_own_press_caused_is_neither_gone_nor_counted_and_a_folded_group_counts_nothing(got):
    assert got["diff_own"] == {"new": 0, "done": 0, "gone": []}
    assert got["diff_folded"] == {"new": 0, "done": 0, "gone": ["promote-a"]}


def test_gone_refresh_is_drawn_once_and_withdrawn(got):
    assert got["gone"] == {"cls": "qpromote qgone", "words": ["gone — refresh"]}
    assert got["ungone"] == {"cls": "qpromote", "words": 0}


def test_its_own_press_hides_the_button_and_draws_what_it_started(got):
    p = got["pressed"]
    assert p["act"] is True and len(p["words"]) == 1 and p["words"][0].startswith("promoting 7777777 · started ")
    assert p["at"] == "2026-12-16T12:00:00Z" and p["refused"] == 0 and p["gone"] is False
    assert got["reapply"] == {"kept": ["promote-a"], "act": True}


def test_a_second_green_commit_after_an_accepted_press_is_offered(got):
    # the reading offers b0b0b0b after a11ce51 was pressed: the keep is let go, nothing counted (a value of the line)
    assert got["second"] == {"kept": [], "own": False, "diff": {"new": 0, "done": 0, "gone": []}}
    # and a whole draw shows its button, not *promoting a11ce51*
    assert got["second_whole"] == {"kept": [], "act": False, "words": 0}
    assert got["still"] == ["promote-a"]


def test_the_press_is_let_go_once_the_reading_drops_its_line_and_its_leaving_is_never_counted(got):
    assert got["left"] == {"kept": [], "own": True, "mark": "1", "diff": {"new": 0, "done": 0, "gone": []}}
    assert got["left_back"] == {"kept": [], "diff": {"new": 0, "done": 0, "gone": []}}


def test_a_refusal_survives_a_re_read_of_its_commit_and_goes_with_another(got):
    assert got["refused_reread"] == ["not promoted: main moved"]
    assert got["refused_whole"] == ["not promoted: main moved"]
    assert got["refused_later"] == {"words": 0, "kept": []}


def test_the_patch_and_the_whole_draw_carry_the_line():
    js = APP_JS.read_text()
    q = js[js.index("function patchCard(el, r, same, errs)") :]
    p = q[q.index("    function patch() {") : q.index("    function drawBar(diff) {")]
    assert "patchLines();\n      patchPromote(pd, own);" in p
    pp = p[p.index("function patchPromote(") :]
    # the arrivals and leavings are counted with the cards', before the lines are patched (TD-3481)
    assert "diff.new += pd.new; diff.done += pd.done;" in q[q.index("    function count(own) {") :]
    assert "const own = AO.qPromoteSettle(lists, reading);" in p and "if (!r && own(k)) return;" in pp
    assert 'if (!quiet(el) || el.matches(":hover")) {' in pp  # held as a card's values are
    assert 'recs.delete("promote:" + k)' in pp and "AO.qPromoteRestore(n);" in pp  # a re-read keeps a refusal
    w = js[js.index("    function drawWhole(opts) {") :]
    assert "AO.qPromoteReapply(lists);" in w[: w.index("    function slide(was)")]
