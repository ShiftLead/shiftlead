"""TD-3668, design §4.4 *A move names one card and a repo*, §4.5 screen 12 *The repos take turns* and §4.7 `ao
rank`: Up next drawn in turns (`rank.turns`, its cases a table the browser's copy is read against too), a move
made among one repo's cards — one neighbour and a `scope` — and re-derived when that neighbour is gone, and `ao
rank` sending it."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest
from test_rank import NOW, _cards, _entry, _repo, _ups

from sessionorc import ledger, rank
from sessionorc import ledgerboard as lb
from shiftlead import cli

CASES = json.loads((pathlib.Path(__file__).parent / "fixtures" / "rank_turns" / "cases.json").read_text())
AT = NOW.isoformat()


@pytest.mark.unit
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_turns_follows_the_table(case):
    # the table's cards are in key order; their keys say so to `rank.order`
    cards = [
        {"id": c["id"], "repos": c["repos"], "group": "up_next", "key": f"1|0|{i:06d}|x"}
        for i, c in enumerate(case["cards"])
    ]
    rank.number(cards)
    assert [c["id"] for c in rank.turns(cards)] == case["turns"]


def _world(tmp_path, repos: dict[str, list[str]], archive: dict[str, list[str]] | None = None, lines=None):
    out = {}
    for name, entries in repos.items():
        root, r = _repo(tmp_path, name, entries, (archive or {}).get(name, []), (lines or {}).get(name))
        out[root] = r
    return out


def _mine(cards: list[dict[str, Any]], repo: str, keys: dict[str, str] | None = None) -> list[str]:
    by = {c["id"]: c for c in cards}
    return [i for i in _ups(cards, keys) if repo in by[i]["repos"]]


def _short(ids: list[str]) -> list[str]:
    return [f"{q[0]}{int(q.rsplit('-', 1)[1])}" for q in ids]


def _e(n: int, priority: str = "Medium", **more: str) -> str:
    return _entry(n, f"entry {n}", Priority=priority, **more)


# three repos, mixed ids and Priorities, and one card (a#TD-040, blocked by b#TD-002) spanning a and b
def _three() -> dict[str, list[str]]:
    return {
        "a": [_e(1, "High"), _e(3), _e(5, "Low"), *(_e(n) for n in range(100, 112)), _e(40, Blocked_by="b#TD-002")],
        "b": [_e(2), _e(4, "High"), *(_e(n) for n in range(200, 212))],
        "c": [_e(300, "Low"), _e(301, "High"), *(_e(n) for n in range(302, 314))],
    }


@pytest.mark.unit
def test_every_repos_1_then_every_2_by_key_within_each_and_a_pick_stays_in_turns(tmp_path):
    cards = _cards(_world(tmp_path, _three()))
    ups = rank.up_next(cards)
    drawn = rank.turns(cards)
    assert sorted(c["id"] for c in drawn) == sorted(c["id"] for c in ups) and len(drawn) > 30
    nums = [min(p["n"] for p in c["places"]) for c in drawn]
    assert nums == sorted(nums)
    for n in set(nums):  # within a turn, the key order's
        turn = [c["id"] for c, m in zip(drawn, nums, strict=True) if m == n]
        assert turn == [c["id"] for c in ups if min(p["n"] for p in c["places"]) == n]
    spanning = next(c for c in drawn if len(c["repos"]) == 2)
    assert nums[drawn.index(spanning)] == min(p["n"] for p in spanning["places"])
    for repo in "abc":
        assert any({"repo": repo, "n": 1} in c["places"] for c in drawn[:30])
    # a pick of two repos' cards is still in turns by their own numbers, a card drawn out of its turn aside
    picked = [c for c in drawn if {"a", "b"} & set(c["repos"])]
    for repo in "ab":
        own = [p["n"] for c in picked if len(c["repos"]) == 1 for p in c["places"] if p["repo"] == repo]
        assert own == sorted(own)
    assert [min(p["n"] for p in c["places"]) for c in picked] == sorted(
        min(p["n"] for p in c["places"]) for c in picked
    )


def _two_repos() -> dict[str, list[str]]:
    """Up next a1 b2 a3 b4 a5 b6 a7 b8 a9 b10: two repos in turn by their ids."""
    return {"a": [_e(n) for n in (1, 3, 5, 7, 9)], "b": [_e(n) for n in (2, 4, 6, 8, 10)]}


def _qid(short: str) -> str:
    return f"{short[0]}#TD-{int(short[1:]):03d}"


def _move(cards, moved: str, prev: str | None = None, next_: str | None = None, scope: str = "a"):
    return rank.intent(
        cards, [_qid(moved)], prev and _qid(prev), next_ and _qid(next_), "person", AT, scope=scope
    )  # fmt: skip


@pytest.mark.unit
@pytest.mark.parametrize(
    "moved, prev, next_, want",
    [
        ("a5", None, "a1", ["a5", "a1", "a3", "a7", "a9"]),  # up, just before
        ("a9", "a1", None, ["a1", "a9", "a3", "a5", "a7"]),  # up, just after
        ("a1", "a7", None, ["a3", "a5", "a7", "a1", "a9"]),  # down, just after
        ("a3", None, "a9", ["a1", "a5", "a7", "a3", "a9"]),  # down, just before
    ],
)
def test_a_move_beside_a_card_of_its_repo_takes_that_place_and_leaves_the_other_repos(
    tmp_path, moved, prev, next_, want
):
    world = _world(tmp_path, _two_repos())
    cards = _cards(world)
    ledger_b = [e["id"] for e in sorted(_led(tmp_path, "b"), key=lambda e: e["order"])]
    it = _move(cards, moved, prev, next_)
    card, key = rank.derive(it, cards, keys := {})
    assert _short(_mine(cards, "a", keys)) == want
    assert _mine(cards, "b", keys) == _mine(cards, "b")
    # what `ao repo` prints for the repo no line was written to is as before, and the moved repo's is the order
    for repo, lines in rank.by_repo({q: key for q in card["order"]}).items():
        (tmp_path / repo / "docs" / "technical_debt_rank.yml").write_text(lb.set_rank("", lines), encoding="utf-8")
    assert [e["id"] for e in sorted(_led(tmp_path, "b"), key=lambda e: e["order"])] == ledger_b
    after = [f"a#{e['id']}" for e in sorted(_led(tmp_path, "a"), key=lambda e: e["order"])]
    assert _short(after) == want


def _led(tmp_path, repo: str) -> list[dict[str, Any]]:
    return ledger.reading(tmp_path / repo, NOW, with_history=False)["entries"]


@pytest.mark.unit
def test_a_spanning_card_lands_one_key_on_each_open_member_and_no_change_keeps_no_intent(tmp_path):
    repos = _two_repos()
    repos["a"].append(_e(11, Blocked_by="b#TD-012"))
    repos["b"].append(_e(12))
    cards = _cards(_world(tmp_path, repos))
    span = next(c for c in cards if len(c["repos"]) == 2)
    it = rank.intent(cards, [span["id"]], None, "a#TD-003", "person", AT, scope="a")
    card, key = rank.derive(it, cards, {})
    assert card is span and {q.split("#")[0] for q in card["order"]} == {"a", "b"}
    assert rank.by_repo({q: key for q in card["order"]}).keys() == {"a", "b"}
    # a3 already follows a1 among a's cards, though b2 stands between them: nothing lands, whichever way named
    assert _move(cards, "a3", prev="a1") is None
    assert _move(cards, "a3", next_="a5") is None
    assert _move(cards, "a1", next_="a3") is None


@pytest.mark.unit
def test_the_refusals_of_a_scoped_move(tmp_path):
    cards = _cards(_world(tmp_path, _two_repos()))
    with pytest.raises(rank.Refused, match="no entry of a"):
        _move(cards, "b2", next_="a1")
    with pytest.raises(rank.Refused, match="no neighbour named has an entry of a"):
        _move(cards, "a5", prev="b2")
    assert _move(cards, "a5") is None  # it names no place


def _gone(tmp_path, *shorts: str) -> list[dict[str, Any]]:
    """The two repos' cards with `shorts` archived."""
    repos, archive = _two_repos(), {"a": [], "b": []}
    for s in shorts:
        n = int(s[1:])
        repos[s[0]] = [e for e in repos[s[0]] if not e.startswith(f"## TD-{n:03d}:")]
        archive[s[0]].append(_entry(n, "done", Resolved="2026-10-16"))
    return _cards(_world(tmp_path, repos, archive))


@pytest.mark.unit
@pytest.mark.parametrize(
    "moved, prev, next_, gone, want",
    [
        ("a9", "a1", None, "a1", ["a9", "a3", "a5", "a7"]),  # a prev, the repo's first
        ("a1", "a9", None, "a9", ["a3", "a5", "a7", "a1"]),  # a prev, its last
        ("a9", "a5", None, "a5", ["a1", "a3", "a9", "a7"]),  # a prev, one between
        ("a9", None, "a1", "a1", ["a9", "a3", "a5", "a7"]),  # a next, the first
        ("a1", None, "a9", "a9", ["a3", "a5", "a7", "a1"]),  # a next, the last
        ("a9", None, "a5", "a5", ["a1", "a3", "a9", "a7"]),  # a next, one between
    ],
)
def test_a_neighbour_gone_by_the_flush_is_replaced_from_the_scopes_cards(tmp_path, moved, prev, next_, gone, want):
    it = _move(_cards(_world(tmp_path, _two_repos())), moved, prev, next_)
    later = _gone(tmp_path, gone)
    rank.derive(it, later, keys := {})
    assert _short(_mine(later, "a", keys)) == want
    whole = _ups(later, keys)
    assert whole[0] != _qid(moved) or want[0] == moved  # never to the top for want of a neighbour
    assert whole[-1] != _qid(moved) or want[-1] == moved


@pytest.mark.unit
def test_with_every_remembered_card_gone_the_card_keeps_its_key_and_the_named_one_decides(tmp_path):
    cards = _cards(_world(tmp_path, _two_repos()))
    it = _move(cards, "a9", prev="a3")
    assert _short(it["prevs"]) == ["a1"] and _short(it["nexts"]) == ["a5", "a7"]
    with pytest.raises(rank.Refused, match="keeps its key"):
        rank.derive(it, _gone(tmp_path, "a1", "a3", "a5", "a7"), keys := {})
    assert keys == {}
    # the named neighbour is there: it decides, whatever is remembered on the other side
    later = _cards(_world(tmp_path, _two_repos()))
    rank.derive(it, later, keys := {})
    assert _short(_ups(later, keys))[:4] == ["a1", "b2", "a3", "a9"]
    # a named `next` decides too, with a remembered card above still there: just before it, past b4
    above = _move(later, "a9", next_="a5")
    assert _short(above["prevs"]) == ["a3", "a1"]
    rank.derive(above, later, keys := {})
    assert _short(_ups(later, keys)) == ["a1", "b2", "a3", "b4", "a9", "a5", "b6", "a7", "b8", "b10"]


@pytest.mark.unit
def test_an_intent_with_no_scope_still_derives(tmp_path):
    cards = _cards(_world(tmp_path, _two_repos()))
    it = rank.intent(cards, ["a#TD-009"], None, "a#TD-001", "person", AT, scope="a")
    assert it and it.pop("scope") == "a"  # one kept from before every move named its repo, which remembered every
    ups = [c["id"] for c in rank.up_next(cards) if c["id"] != "a#TD-009"]  # repo's cards around the place
    it["nexts"] = ups[ups.index("a#TD-001") + 1 :][:5]
    later = _gone(tmp_path, "a1")
    rank.derive(it, later, keys := {})
    assert _ups(later, keys)[0] == "a#TD-009"


# -- ao rank ---------------------------------------------------------------------------------------------------


@pytest.fixture
def ao(monkeypatch, tmp_path):
    """`ao rank` over `repos`, its `rank_move` answered by the home's own `rank.intent`."""
    state: dict[str, Any] = {"sent": []}

    def set_up(repos: dict[str, list[str]]):
        state["cards"] = _cards(_world(tmp_path, repos))
        return state

    def call(method, **p):
        cards = state["cards"]
        if method == "queue":
            return {"cards": cards}
        if method == "repos":
            return {}
        state["sent"].append(p)
        it = rank.intent(cards, p["ids"], p["prev"], p["next"], "person", AT, scope=p["scope"])
        keys: dict[str, str] = {}
        if it:
            rank.derive(it, cards, keys)
        card = rank.card_of(cards, p["ids"][0])
        return {
            "moved": it is not None,
            "card": card["id"],
            "entries": len(card["order"]),
            "places": rank.places(cards, card["id"], keys),
        }

    monkeypatch.setattr(cli, "call_sync", call)
    monkeypatch.setattr(cli, "_td_repo", lambda repo: (f"/x/{repo or 'a'}", f"/x/{repo or 'a'}"))
    return set_up


def _rank(capsys, *argv: str) -> str:
    assert cli.main(["rank", *argv]) == 0
    return capsys.readouterr().out.strip()


@pytest.mark.unit
def test_ao_rank_sends_one_neighbour_and_a_scope_and_prints_the_numbers(ao, capsys):
    state = ao(_two_repos())
    assert _rank(capsys, "TD-9", "--above", "TD-3") == (
        "TD-009's card (1 entry) is now 2 in a, just above TD-003 — lands within a minute"
    )
    assert _rank(capsys, "TD-1", "--below", "TD-5") == (
        "TD-001's card (1 entry) is now 3 in a, just below TD-005 — lands within a minute"
    )
    assert "is now 1 in a, just above TD-001 " in _rank(capsys, "TD-9", "--top")
    assert [(s["ids"], s["prev"], s["next"], s["scope"]) for s in state["sent"]] == [
        (["a#TD-009"], None, "a#TD-003", "a"),
        (["a#TD-001"], "a#TD-005", None, "a"),
        (["a#TD-009"], None, "a#TD-001", "a"),
    ]
    assert _rank(capsys, "TD-1", "--top") == "TD-001's card (1 entry) is already there: nothing lands"
    # already next to it in the repo, though b's card stands between them in the whole order
    assert "already there" in _rank(capsys, "TD-3", "--below", "TD-1")
    with pytest.raises(cli.AgentError, match="TD-003 and b#TD-004 share no repo: a card moves among its own"):
        cli.cmd_rank(cli.build_parser().parse_args(["rank", "TD-3", "--above", "b#TD-004"]))


@pytest.mark.unit
@pytest.mark.parametrize(
    "order, side, want",
    [
        ("XZY", "--below", "b"),  # Y just below X in a, b's Z between them in b
        ("YZX", "--above", "b"),  # Y just above X in a, b's Z between
        ("XYZ", "--below", None),  # neighbours in both: already there
    ],
)
def test_ao_rank_takes_the_first_shared_repo_by_name_whose_order_changes(ao, capsys, order, side, want):
    # X and Y each span a and b; Z is b's alone. High goes before Medium, Medium before Low.
    band = dict(zip(order, ("High", "Medium", "Low"), strict=True))
    state = ao(
        {
            "a": [_e(10, band["X"], Blocked_by="b#TD-011"), _e(30, band["Y"], Blocked_by="b#TD-031")],
            "b": [_e(11, band["X"]), _e(31, band["Y"]), _e(20, band["Z"])],
        }
    )
    ids = {c["id"]: c for c in state["cards"]}
    x = next(i for i, c in ids.items() if "a#TD-010" in c["order"])
    y = next(i for i, c in ids.items() if "a#TD-030" in c["order"])
    out = _rank(capsys, "TD-30", side, "TD-10")
    assert x != y
    if want:
        assert state["sent"][-1]["scope"] == want and "lands within a minute" in out
        assert " in a, " in out and " in b, " in out
    else:
        assert "already there" in out


@pytest.mark.unit
def test_ao_rank_list_draws_up_next_in_turns(ao, capsys):
    repos = _two_repos()
    repos["a"].append(_e(11, Blocked_by="b#TD-012"))
    repos["b"].append(_e(12))
    state = ao(repos)
    lines = _rank(capsys, "--list").splitlines()
    assert [ln.split()[0] for ln in lines[:4]] == ["1", "1", "2", "2"]
    assert lines[-1].lstrip().startswith("6 in a, 6 in b")
    assert cli.main(["--json", "rank", "--list"]) == 0
    got = [c["id"] for c in json.loads(capsys.readouterr().out)["cards"]]
    assert got == [c["id"] for c in rank.turns(state["cards"])]
    # one repo's is that repo's order and numbers
    assert [ln.split()[0] for ln in _rank(capsys, "--list", "--repo", "b").splitlines()] == list("123456")
