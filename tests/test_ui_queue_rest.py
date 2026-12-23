"""TD-3246, design §4.5 screen 12 *Up next*: *Only what is shown* (TD-3223): the Queue's holds-still comparison reads
Up next's stubs as cards. `AO.qModel` reads a copy's `data-past` as undrawn Up next cards at their places in
`data-upnext`; `AO.qDiff` counts the cards that cross the thirty or leave from past it (*moved*, never *done* or
*new*, unless the card left), the asks past the thirty, and patches a drawn card that became a stub from what the
stub holds; `AO.qStatusPatch` draws that status. Run under node on `test_ui_press_draw`'s small DOM, as
`test_ui_holds_still` runs the comparison it extends; the page's wiring is pinned by its source."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_ui_holds_still import CASES as HOLDS
from test_ui_press_draw import APP_JS, PROBE

DOM = PROBE.split("// ---- fixtures")[0]
HELPERS = HOLDS.split("// a value change alone")[0]  # the holds-still cases' card, group and page builders

CASES = r"""
// a copy whose Up next is stubbed: the probe's `#qcards` is a copy's first descendant, so it leads the page
const stub = (id, o) => ({ id, ids: o.ids || [id], done: o.done || [], msgs: o.msgs || [], repos: o.repos || ["s"],
  status: o.status || "ready", director: !!o.director, keys: o.keys || [] });
const stubbed = (upnext, past, groups) => h("div", "", {}, [
  h("div", "qcards", { id: "qcards", "data-upnext": JSON.stringify(upnext), "data-past": JSON.stringify(past) }, []),
  ...groups]);
const sdiff = (a, b, folded, off) => {
  const d = AO.qDiff(AO.qModel(a, off), AO.qModel(b, off), new Set(folded || []), () => false);
  return { asks: d.asks, done: d.done, moved: d.moved, new: d.new, gone: d.gone, doneUnits: d.doneUnits,
    asStub: d.asStub, retop: d.retop, words: AO.qBarParts(d) };
};
const ups = (...cs) => group("up_next", cs);
const B = () => card("B", { up: 1 }), C = () => card("C", { up: 1, decide: ["m1"] });

// the model: a stub is an undrawn Up next card, at its place in `data-upnext` among the drawn ones
const m = AO.qModel(stubbed(["B", "X", "C", "Y"], [stub("X", { done: ["x0"] }), stub("Y", { ids: ["Y", "y1"] })],
  [group("in_progress", [card("A", {})]), ups(B(), C())]), (s) => s.id === "Y");
const mx = m.cards.get("X");
out.model = { order: m.order, x: { group: mx.group, done: [...mx.done], stub: !!mx.stub },
  y: { off: m.cards.get("Y").off, holds: [...m.cards.get("Y").holds].sort() } };
out.model_whole = AO.qModel(page([ups(B(), C())])).order;

const drawn = () => stubbed(["B", "C", "X"], [stub("X", { keys: ["m5"] })], [ups(B(), C())]);
// both copies alike: nothing
out.same = sdiff(drawn(), drawn());
// a card crossing the bound downward: moved; its archived row named by the stub *done*, its vanished ask *gone*,
// and no other unit
const C2 = () => card("C", { up: 1, decide: ["m1", "m2"], rows: ["c1", "c2"] });
out.down = sdiff(stubbed(["B", "C", "X"], [stub("X", {})], [ups(B(), C2())]),
  stubbed(["B", "X", "C"], [stub("C", { keys: ["m1"], done: ["c1"] })], [ups(B(), card("X", { up: 1 }))]));
// a card crossing upward, its open ask named by its stub: moved, never new, and the ask not new
out.up = sdiff(stubbed(["B", "C", "X"], [stub("X", { keys: ["m5"] })], [ups(B(), C())]),
  stubbed(["X", "B", "C"], [stub("C", { keys: ["m1"] })], [ups(card("X", { up: 1, decide: ["m5"] }), B())]));
// …and one it does not name is a new ask
out.up_new_ask = sdiff(stubbed(["B", "C", "X"], [stub("X", {})], [ups(B(), C())]),
  stubbed(["X", "B", "C"], [stub("C", { keys: ["m1"] })], [ups(card("X", { up: 1, do: ["m6"] }), B())]));
// a stubbed card moving to In progress: moved, never new
out.to_progress = sdiff(drawn(), stubbed(["B", "C"], null, [group("in_progress", [card("X", {})]), ups(B(), C())]));
// a stubbed card completing: done
out.completing = sdiff(drawn(), stubbed(["B", "C"], [], [ups(B(), C())]));
// a new ask key in a stub, nowhere in the drawn copy: counted; with Up next folded, nothing
const newAsk = () => stubbed(["B", "C", "X"], [stub("X", { keys: ["m5", "m9"] })], [ups(B(), C())]);
out.past_ask = sdiff(drawn(), newAsk());
out.past_ask_folded = sdiff(drawn(), newAsk(), ["up_next"]);
// a key a drawn card names is not new when the reading's stub names it
out.past_ask_drawn = sdiff(drawn(),
  stubbed(["B", "X", "C"], [stub("C", { keys: ["m1"] })], [ups(B(), card("X", { up: 1, decide: ["m5"] }))]));
// a stub re-topped (its card under another id, matched by its open members): the same card, nothing done or new
out.retop = sdiff(stubbed(["B", "C", "X"], [stub("X", { ids: ["X", "x1"] })], [ups(B(), C())]),
  stubbed(["B", "C", "x1"], [stub("x1", { ids: ["x1"] })], [ups(B(), C())]));
// under the switch, a drawn card whose need was answered elsewhere: stubbed in the reading and hidden by the pick there
// (its status no longer *needs you*) — moved, never done
const needs = (s) => s.status !== "needs you";
out.answered = sdiff(
  stubbed(["B", "X"], [stub("X", { status: "needs you" })], [ups(card("B", { up: 1, decide: ["m1"] }))]),
  stubbed(["X", "B"], [stub("B", { status: "ready" })], [ups(card("X", { up: 1 }))]), [], needs);

// a drawn card's status patched from its stub: the word as the header draws it, its class and its director flag
const qc = (cls, status) => h("div", `qcard ${cls}`, { "data-card": "Z", "data-status": status }, [
  h("div", "qhead", {}, [h("span", "qright", {}, [h("span", "qstatus needsyou", { text: "Needs you" })])])]);
const z = qc("g-up_next st-needs-you", "needs you");
AO.qStatusPatch(z, "ready", true);
const right = z.children[0].children[0];
out.status = { status: z.dataset.status, cls: z.className, director: z.dataset.director !== undefined,
  words: right.children.map((x) => [x.className, x.textContent]) };
AO.qStatusPatch(z, "needs you", false);
out.status_back = { words: right.children.map((x) => [x.className, x.textContent]),
  director: z.dataset.director !== undefined };
// a *stalled* from a stub with its link is a link to its holder with the stub's title; with none, plain words; a
// card that reads *stalled* in both is patched again where the holder differs, never keeping the earlier link (TD-3421)
const words = (el) => el.children[0].children[0].children.map((x) => [x.tagName, x.className, x.textContent,
  x.getAttribute("href"), x.getAttribute("title")]);
const s1 = qc("g-up_next st-ready", "ready");
AO.qStatusPatch(s1, "stalled", false, { id: "w 1", title: "idle since 06:29 · open w" });
out.stalled_link = words(s1);
out.stalled_key_drawn = AO.qStalledKey(s1);
AO.qStatusPatch(s1, "stalled", false, { id: "v", title: "idle since 07:00 · open v" });
out.stalled_other = words(s1);
const s2 = qc("g-up_next st-ready", "ready");
AO.qStatusPatch(s2, "stalled", false);
out.stalled_plain = words(s2);
AO.qStatusPatch(s2, "stalled", false, { id: "v", title: "open v" });
out.stalled_plain_to_link = words(s2);
// a server-drawn link, as the template draws it: its key is its holder's id and title
const s3 = h("div", "qcard g-up_next st-stalled", { "data-card": "Z", "data-status": "stalled" }, [
  h("div", "qhead", {}, [h("span", "qright", {}, [
    h("a", "qstatus s-stalled", { href: "/focus/w", title: "open w", text: "stalled" })])])]);
out.stalled_key_server = [AO.qStalledKey(s3), AO.qStubStalledKey("stalled", { id: "w", title: "open w" }),
  AO.qStubStalledKey("ready", { id: "w", title: "open w" }), AO.qStubStalledKey("stalled", undefined)];

// ---- Waiting's stubs (TD-3330): on `#qwaiting`, `data-wpast` and `data-waiting`, placed in Waiting by its order ----
const wsec = (order, past, cards) => h("section", "qgroup", { id: "qwaiting", "data-group": "waiting",
  "data-waiting": JSON.stringify(order), ...(past ? { "data-wpast": JSON.stringify(past) } : {}) },
  [h("div", "qcards", {}, cards)]);
const usec = (upnext, past, cards) => h("section", "qgroup", { id: "qupnext", "data-group": "up_next" },
  [h("div", "qcards", { id: "qcards", "data-upnext": JSON.stringify(upnext),
    ...(past ? { "data-past": JSON.stringify(past) } : {}) }, cards)]);
const both = (w, u) => h("div", "", {}, [group("in_progress", [card("A", {})]), w, u]);
const W = (id) => card(id, {});
// both groups stubbed: each stub in its own group at its place in its own order, Waiting before Up next
const bm = AO.qModel(both(wsec(["P", "Q", "R"], [stub("Q", {})], [W("P"), W("R")]),
  usec(["B", "X"], [stub("X", {})], [B()])));
out.wmodel = { order: bm.order, q: bm.cards.get("Q").group, x: bm.cards.get("X").group, waiting: bm.waiting,
  past: AO.qPast(both(wsec(["P", "Q"], [stub("Q", {})], [W("P")]), usec(["B"], null, [B()])))
    .map((x) => [x.id, x.group]) };
// a page whose only stubs are Waiting's is stubbed; one with neither is whole
out.wstubbed = AO.qPast(both(wsec(["P"], [], [W("P")]), usec(["B"], null, [B()]))) !== null;
out.wwhole = AO.qPast(both(wsec(["P"], null, [W("P")]), usec(["B"], null, [B()])));
// with no Up next card: Waiting's stubs alone, and no `#qcards`
out.wonly = AO.qModel(h("div", "", {}, [wsec(["P", "Q"], [stub("Q", {})], [W("P")])])).order;
const wdrawn = () => both(wsec(["P", "Q"], [stub("Q", { keys: ["m5"] })], [W("P")]), usec(["B"], null, [B()]));
out.wsame = sdiff(wdrawn(), wdrawn());
// a Waiting stub's card that completes: done; that ends its wait and is drawn in Up next: moved; that is an Up next
// stub in the reading: moved
out.wdone = sdiff(wdrawn(), both(wsec(["P"], [], [W("P")]), usec(["B"], null, [B()])));
const onlyP = () => wsec(["P"], [], [W("P")]);
out.wto_up = sdiff(wdrawn(), both(onlyP(), usec(["B", "Q"], null, [B(), card("Q", { up: 1, decide: ["m5"] })])));
out.wto_up_stub = sdiff(wdrawn(), both(onlyP(), usec(["B", "Q"], [stub("Q", { keys: ["m5"] })], [B()])));
// a new ask on a Waiting stub nowhere drawn: counted
out.wask = sdiff(wdrawn(),
  both(wsec(["P", "Q"], [stub("Q", { keys: ["m5", "m9"] })], [W("P")]), usec(["B"], null, [B()])));
// a re-top rewrites the card's place in `data-waiting`
const rt = both(wsec(["P", "Q"], null, [W("P")]), usec(["B"], null, [B()]));
AO.qRetop(rt.querySelector("#qwaiting .qcard"), card("p1", {}), rt);
out.wretop = JSON.parse(rt.querySelector("#qwaiting").dataset.waiting);
console.log(JSON.stringify(out));
"""

JS = Path(APP_JS)


@pytest.fixture(scope="module")
def got(tmp_path_factory) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    probe = tmp_path_factory.mktemp("queue_rest") / "queue_rest_probe.js"
    probe.write_text(DOM + HELPERS + CASES)
    run = subprocess.run(["node", str(probe), str(APP_JS)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(run.stdout.strip().splitlines()[-1])


def _counts(d: dict) -> tuple:
    return d["asks"], d["done"], d["moved"], d["new"]


def test_a_stub_is_an_undrawn_up_next_card_at_its_place(got):
    assert got["model"]["order"] == ["A", "B", "X", "C", "Y"]
    assert got["model"]["x"] == {"group": "up_next", "done": ["r:x0"], "stub": True}
    assert got["model"]["y"] == {"off": True, "holds": ["Y", "y1"]}
    assert got["model_whole"] == ["B", "C"]  # a whole copy is read as before


def test_stubs_alike_in_both_copies_count_nothing(got):
    assert _counts(got["same"]) == (0, 0, 0, 0) and got["same"]["words"] == []


def test_a_card_crossing_the_bound_downward_is_moved_its_values_from_the_stub(got):
    d = got["down"]
    assert _counts(d) == (0, 0, 2, 0)  # C past the thirty, X up into it: each moved, neither done nor new
    assert d["doneUnits"] == [["C", "r:c1"]]  # the row the stub names archived is drawn done
    assert d["gone"] == [["C", "m:m2"]]  # the ask the stub no longer names; m1 and c2 untouched
    assert d["asStub"] == [["C", "C"]]


def test_a_card_crossing_upward_is_moved_and_its_named_ask_is_not_new(got):
    assert _counts(got["up"]) == (0, 0, 2, 0)
    asks, done, moved, new = _counts(got["up_new_ask"])
    assert (asks, done, new) == (1, 0, 0) and moved == 1  # X's new Do item is an ask; C moved past the thirty


def test_a_stubbed_card_moving_to_in_progress_is_moved_and_one_completing_is_done(got):
    assert _counts(got["to_progress"]) == (0, 0, 1, 0)
    assert _counts(got["completing"]) == (0, 1, 0, 0) and got["completing"]["words"] == ["1 done"]


def test_an_ask_past_the_thirty_is_counted_unless_up_next_is_folded(got):
    assert _counts(got["past_ask"]) == (1, 0, 0, 0) and got["past_ask"]["words"] == ["1 new ask for you"]
    assert _counts(got["past_ask_folded"]) == (0, 0, 0, 0)
    assert got["past_ask_drawn"]["asks"] == 0  # m5 is named by the drawn copy's stub


def test_a_retopped_stub_is_the_same_card(got):
    assert _counts(got["retop"]) == (0, 0, 0, 0) and got["retop"]["retop"] == [["X", "x1"]]


def test_a_card_whose_need_was_answered_elsewhere_is_moved_never_done(got):
    asks, done, moved, new = _counts(got["answered"])
    assert done == 0 and new == 0 and moved >= 1


def test_a_drawn_cards_status_is_patched_from_its_stub(got):
    assert got["status"] == {
        "status": "ready",
        "cls": "qcard g-up_next st-ready",
        "director": True,
        "words": [["qstatus s-ready", "ready"]],
    }
    assert got["status_back"] == {"words": [["qstatus needsyou", "Needs you"]], "director": False}


def test_a_stalled_status_from_a_stub_opens_its_holder_with_the_stubs_title(got):
    title = "idle since 06:29 · open w"
    assert got["stalled_link"] == [["A", "qstatus s-stalled", "stalled", "/focus/w%201", title]]
    assert got["stalled_key_drawn"] == "w 1\n" + title
    assert got["stalled_plain"] == [["SPAN", "qstatus s-stalled", "stalled", None, None]]


def test_a_card_stalled_in_both_takes_the_new_holders_link(got):
    assert got["stalled_other"] == [["A", "qstatus s-stalled", "stalled", "/focus/v", "idle since 07:00 · open v"]]
    assert got["stalled_plain_to_link"] == [["A", "qstatus s-stalled", "stalled", "/focus/v", "open v"]]
    assert got["stalled_key_server"] == ["w\nopen w", "w\nopen w", "", ""]


def test_the_stub_patch_compares_the_stalled_link():
    q = _queue_js()
    assert "AO.qStalledKey(el) === AO.qStubStalledKey(st.stub.status, st.stub.stalled)" in q
    assert "AO.qStatusPatch(el, st.stub.status, said, st.stub.stalled)" in q


# ---- the page's wiring, pinned by its source ----


def _queue_js() -> str:
    js = JS.read_text()
    return js[js.index("  AO.queue = function () {") : js.index("  // the Repo page's windows, narrowest first")]


def test_the_rest_is_read_once_by_part_1_with_open_up_next():
    q = _queue_js()
    rest = q[q.index("    function readRest() {") :]
    rest = rest[: rest.index("\n    }\n")]
    assert 'q.set("open", "up_next")' in rest and "if (restRead) return restRead;" in rest
    assert "askedRest = true;" in rest
    assert "!AO.qStubbed(fresh)" in rest  # only a whole reading is the rest: no group cut, the lines among them
    # every later re-read of a page that asked for it, or draws Up next whole, reads it whole
    assert 'if (askedRest || !stubbed()) q.set("open", "up_next");' in q
    # a stubbed reading on a whole page is dropped, a whole one on a stubbed page is the rest
    assert "if (shaped && !stubbed()) return;" in q and "restIn(fresh, html, res, q); return; }" in q


def test_the_line_reads_its_states_and_counts_the_stubs_the_picks_pass():
    q = _queue_js()
    assert '"reading…"' in q and '"could not read — press again"' in q and "`+${n} more ${word}`" in q
    assert '["#qwmore", "waiting", "waiting"]' in q
    assert '["#qdmore", "completed", "completed"]' in q  # TD-3331
    assert 'if (e.target.closest("#qmore, #qwmore, #qdmore")) { restFailed = false; readRest(); return; }' in q
    assert "!pastOf().some((st) => !stubOff(st))" in q  # #qnone: no drawn card and no stub the picks pass


def test_every_trigger_reads_the_rest_first():
    q = _queue_js()
    assert "if (stubbed()) readRest();  // a pick made in the browser" in q  # setPicks
    assert "if (stubbed()) readRest();  // a find's first keystroke" in q
    assert "if (restRead) restRead.then((ok) => { if (ok) decide(); });" in q  # Enter waits
    assert "if (stubbed() && stubNames(id, true)) {" in q  # an anchor, a message id among them
    assert "if (!at && stubbed() && stubNames(hid, false)) {" in q  # a holds link
    assert "if (stubbed() && land) { readRest().then(() => { drop(); land(); }); return true; }" in q  # hidden()
    assert "beyond: (order, id, how) => {" in q and "rest: () => readRest()," in q  # a move past the last drawn card
    js = JS.read_text()
    assert "if (!scope && still && still.beyond && still.beyond(before, card.dataset.card, how)) {" in js


def test_history_entries_carry_qrest_while_up_next_is_whole():
    q = _queue_js()
    assert "if (!stubbed()) st.qrest = 1; else if (!keepRest) delete st.qrest;" in q
    assert 'history.pushState(restMark(null), "", url + location.hash)' in q
    assert 'history.replaceState(restMark(history.state), "", url + location.hash)' in q
    assert "history.replaceState(null" not in q  # no history write of the page's drops its state
    assert 'window.addEventListener("pagehide"' in q and "qy: window.scrollY" in q
    assert 'navType === "back_forward" && !!(history.state || {}).qrest' in q
    base = (JS.parent.parent / "templates" / "base.html").read_text()
    assert 'history.replaceState(history.state, "", "/queue?" + p + location.hash)' in base
    assert "history.replaceState(null" not in base


def test_the_heads_restore_is_one_bounded_read_drawn_whole_or_dropped():
    q = _queue_js()
    restore = q[q.index("    if (!bootRest && stubbed() && sentPicks !== undefined && sentPicks !== madeWith) {") :]
    restore = restore[: restore.index("\n    }\n")]
    assert 'q.set("open"' not in restore  # bounded, as a load with those picks is
    assert 'if (askedRest || AO.qQuery({ ...picks, find: "" }) !== madeWith) return;' in restore
    assert "!document.documentElement.dataset.qpend) { readRest(); return; }" in restore
    assert "drawWhole();" in restore


def test_a_kept_card_the_reading_holds_as_a_stub_keeps_its_node_at_the_foot():
    q = _queue_js()
    assert "into.appendChild(k.node); setPast(past.filter((x) => x.id !== k.node.dataset.card));" in q
    assert "into = was && boxIn(lists, was.group)" in q  # at its own group's foot, Waiting's too (TD-3330)


def test_the_message_pages_order_puts_each_stubs_items_at_its_place():
    q = _queue_js()
    order = q[q.index("    AO.qEntryOrder = () => {") :]
    order = order[: order.index("\n    };\n")]
    assert "picks.find ? []" in order and "out.push(...(st.msgs || []))" in order
    # each stubbed group's stubs at their places in its own order, Waiting's by `data-waiting` (TD-3330)
    assert "AO.qOrderOf(lists, g).forEach" in order and "st.group === g" in order
    assert '[["waiting", $("#qwaiting", lists)], ["up_next", $("#qupnext", lists)]]' in order
    assert re.search(r"queue && !card && AO\.qEntryOrder \? AO\.qEntryOrder\(\)", JS.read_text())


# ---- Waiting's stubs (§4.5 screen 12 *Waiting*: *Only what is shown*, TD-3330) ----


def test_a_waiting_stub_is_an_undrawn_waiting_card_at_its_place_in_data_waiting(got):
    w = got["wmodel"]
    assert w["order"] == ["A", "P", "Q", "R", "B", "X"]  # each stub in its own group, Waiting before Up next
    assert (w["q"], w["x"], w["waiting"]) == ("waiting", "up_next", ["P", "Q", "R"])
    assert w["past"] == [["Q", "waiting"]]  # each stub marked with its group
    assert got["wstubbed"] is True and got["wwhole"] is None
    assert got["wonly"] == ["P", "Q"]  # no Up next card: Waiting's stubs on its own group


def test_a_waiting_stub_counts_as_up_nexts_do(got):
    assert _counts(got["wsame"]) == (0, 0, 0, 0)
    assert _counts(got["wdone"]) == (0, 1, 0, 0)  # its card completed
    assert _counts(got["wto_up"]) == (0, 0, 1, 0)  # its wait ended, drawn in Up next: moved, its ask not new
    assert _counts(got["wto_up_stub"]) == (0, 0, 1, 0)  # a stub in both, in another group: moved
    assert _counts(got["wask"]) == (1, 0, 0, 0)


def test_a_retop_rewrites_data_waiting(got):
    assert got["wretop"] == ["p1", "Q"]
