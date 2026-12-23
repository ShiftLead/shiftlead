"""TD-3669, design §4.5 screen 12 *The repos take turns* and *A move stays among its repo's cards*: what the server
draws, the browser's copy of the turns read against the same table as `rank.turns`, and, in node, the moves of a card
out of turn, the two lists a re-top rewrites and what the bar counts after a claim."""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest
from test_rank import NOW, _cards, _entry
from test_rank_turns import _world
from test_ui_press_draw import APP_JS, PROBE

from shiftlead.ui import queue as ui_queue

CASES = pathlib.Path(__file__).parent / "fixtures" / "rank_turns" / "cases.json"
DOM = PROBE.split("// ---- fixtures")[0]


def _number(cards: list[dict], cid: str) -> list[int]:
    return [p["n"] for p in next(c for c in cards if c["id"] == cid)["places"]]


def _view(tmp_path, per_repo: dict[str, int], teams: dict[str, str] | None = None, picks: tuple[str, ...] = ()):
    """The drawn Up next of repos holding `per_repo` entries each, the ids far apart and the Priorities mixed."""
    pri = ("High", "Low", "Medium", "High", "Medium", "Low")
    base = {name: 1000 * i for i, name in enumerate(per_repo)}
    repos = _world(
        tmp_path,
        {r: [_entry(base[r] + i, f"entry {i}", Priority=pri[i % 6]) for i in range(n)] for r, n in per_repo.items()},
    )
    reading = {"cards": _cards(repos), "completed": [], "other_work": [], "at": NOW.isoformat()}
    view = ui_queue.queue_view(reading, NOW)
    if picks:
        ui_queue.apply_picks(view, {"team": list(picks)}, teams or {})
    drawn = view["up_next"]
    return view, drawn


@pytest.mark.unit
def test_three_repos_are_drawn_each_1_then_each_2_then_each_3(tmp_path):
    view, drawn = _view(tmp_path, {"a": 12, "b": 12, "c": 12})
    ids = [c["id"] for c in drawn]
    numbers = [_number(drawn, i)[0] for i in ids]
    assert numbers == [n for n in range(1, 13) for _ in "abc"]
    for turn in range(12):
        assert {i.split("#")[0] for i in ids[3 * turn : 3 * turn + 3]} == {"a", "b", "c"}
    assert view["upnext"] == ids and sorted(view["uprank"]) == sorted(ids) and view["uprank"] != ids
    # within each turn, the key order
    at = view["uprank"].index
    assert all(at(ids[i]) < at(ids[i + 1]) for i in range(len(ids) - 1) if numbers[i] == numbers[i + 1])


@pytest.mark.unit
def test_the_first_thirty_hold_every_repos_1_while_there_are_at_most_thirty_repos(tmp_path):
    repos = {f"r{i:02d}": (8 if i == 0 else 2) for i in range(30)}
    _, drawn = _view(tmp_path, repos)
    assert {c["id"].split("#")[0] for c in drawn[: ui_queue.UP_NEXT_SHOWN]} == set(repos)


@pytest.mark.unit
@pytest.mark.parametrize("picks", [("ta", "tb"), ("ta", "tb", "tc"), ("ta", "ta2")])
def test_picks_keep_the_turns_and_the_numbers_and_draw_each_card_once(tmp_path, picks):
    per_repo = {"a": 4, "b": 4, "c": 4}
    teams = {"ta": "a", "ta2": "a", "tb": "b", "tc": "c"}
    _, everything = _view(tmp_path / "all", per_repo)
    view, drawn = _view(tmp_path / "picked", per_repo, teams, picks)
    wanted = {teams[t] for t in picks}
    shown = [c for c in drawn if not c.get("off")]
    assert [c["id"] for c in shown] == [c["id"] for c in everything if c["id"].split("#")[0] in wanted]
    assert all(c["places"] == next(x for x in everything if x["id"] == c["id"])["places"] for c in shown)
    assert len({c["id"] for c in shown}) == len(shown) == 4 * len(wanted)


def _node(script: str, tmp_path) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    probe = tmp_path / "probe.js"
    probe.write_text(DOM + script)
    run = subprocess.run([node, str(probe), str(APP_JS)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(run.stdout.strip().splitlines()[-1])


@pytest.mark.unit
def test_the_browsers_turns_follow_the_servers_table(tmp_path):
    cases = json.loads(CASES.read_text())
    got = _node(
        f"const cases = {json.dumps(cases)};\nconsole.log(JSON.stringify(cases.map((c) => AO.qTurns(c.cards))));\n",
        tmp_path,
    )
    assert got == [c["turns"] for c in cases]


# in key order: a1 · b1..b5 · x, of repos a and b, so 2 in a and 6 in b · b7
SPAN = r"""
const order = ["a1", "b1", "b2", "b3", "b4", "b5", "x", "b7"];
const cards = (off = []) => new Map(order.map((id) => [id,
  { repos: id === "x" ? ["a", "b"] : [id[0]], shown: !off.includes(id), el: {} }]));
const turns = (o, m) => AO.qTurns(o.map((id) => ({ id, repos: m.get(id).repos })));
const nums = (o, m) => AO.qNumbers(o, m).get("x");
const go = (m, how) => {
  const repo = AO.qMovingRepo(order, m, "x"), way = AO.qArrow(order, m, "x", how);
  if (!way) return { repo, way };
  const moved = AO.qMove(order, order, m, "x", way, repo);
  return { repo, way, sent: [moved.prev ?? null, moved.next ?? null, moved.scope], nums: nums(moved.order, m),
    drawn: turns(moved.order, m).indexOf("x") };
};
// let go between two of b's cards, by their number; x is 6 there and drawn among the 2s
const mates = ["b1", "b2", "b3", "b4", "b5", "b7"], ns = [1, 2, 3, 4, 5, 7], mids = ns.map((n) => 100 * n);
const let_go = (y) => AO.qSpot(mates, mids, ns, 6, 2, y);
const out = {
  nums: nums(order, cards()), drawn: turns(order, cards()),
  no_pick: go(cards(), "up"), b_picked: go(cards(["a1"]), "up"), top: go(cards(), "top"),
  // let go where it is drawn, between its 5 and 7, between 3 and 4, and below its 7
  where_drawn: let_go(250), same: let_go(600), up: let_go(350), down: let_go(900),
};
console.log(JSON.stringify(out));
"""


@pytest.mark.unit
def test_a_card_of_two_repos_is_drawn_once_at_its_smallest_and_moves_by_the_number_it_takes(tmp_path):
    got = _node(SPAN, tmp_path)
    assert got["nums"] == [["a", 2], ["b", 6]]
    assert got["drawn"] == ["a1", "b1", "b2", "x", "b3", "b4", "b5", "b7"]
    # with no pick it moves in a, where its number is smallest; with b picked alone, in b
    assert got["no_pick"]["repo"] == "a" and got["no_pick"]["sent"] == [None, "a1", "a"]
    assert got["b_picked"]["repo"] == "b" and got["b_picked"]["sent"] == [None, "b5", "b"]
    assert got["b_picked"]["nums"] == [["a", 2], ["b", 5]]
    # ⤒ is before the first card sharing any repo: the 1 of both
    assert got["top"]["nums"] == [["a", 1], ["b", 1]] and got["top"]["drawn"] == 0
    assert got["where_drawn"] is None and got["same"] is None, "no line, nothing sent"
    assert got["up"] == {"way": {"before": "b4"}, "n": 4}
    assert got["down"] == {"way": {"after": "b7"}, "n": 7}


LISTS = r"""
const q = (id, data) => ({ id, dataset: data });
const up = q("qcards", { upnext: '["a","s","b"]', uprank: '["a","b","s"]' });
const wait = q("qwaiting", { waiting: '["w"]' });
const root = { querySelector: (sel) => ({ "#qcards": up, "#qwaiting": wait })[sel] };
AO.qRename(root, "s", "t");
AO.qRename(root, "w", "v");
console.log(JSON.stringify([up.dataset, wait.dataset]));
"""


@pytest.mark.unit
def test_a_card_under_a_new_id_keeps_its_place_in_both_lists(tmp_path):
    up, wait = _node(LISTS, tmp_path)
    assert up == {"upnext": '["a","t","b"]', "uprank": '["a","b","t"]'} and wait == {"waiting": '["v"]'}


CLAIM = r"""
global.CSS = { escape: (s) => s };
const card = (id) => h("div", "qcard", { "data-card": id, "data-up": "1" },
  [h("div", "qhead", { "data-qid": id }, []), h("div", "qrows", {}, [])]);
const group = (g, cards, data) =>
  h("section", "qgroup", { "data-group": g }, [h("div", "qcards", data || {}, cards)]);
const page = (claimed, drawn, key) => h("div", "", {}, [
  group("in_progress", claimed.map(card)),
  group("up_next", drawn.map(card),
    { id: "qcards", "data-upnext": JSON.stringify(drawn), "data-uprank": JSON.stringify(key) }),
]);
// a's 1 is claimed: a2, a3 and a4 each come a turn earlier
const before = page([], ["a1", "b1", "a2", "b2", "a3", "b3", "a4"], ["a1", "a2", "a3", "a4", "b1", "b2", "b3"]);
const after = page(["a1"], ["a2", "b1", "a3", "b2", "a4", "b3"], ["a2", "a3", "a4", "b1", "b2", "b3"]);
const d = AO.qDiff(AO.qModel(before), AO.qModel(after), new Set(), () => false);
console.log(JSON.stringify({ moved: d.moved, new: d.new, done: d.done, gone: d.gone, words: AO.qBarParts(d) }));
"""


@pytest.mark.unit
def test_one_claim_of_a_repos_1_counts_one_card_in_the_bar(tmp_path):
    got = _node(CLAIM, tmp_path)
    assert got["moved"] == 1 and got["new"] == 0 and got["done"] == 0 and got["gone"] == [], got
