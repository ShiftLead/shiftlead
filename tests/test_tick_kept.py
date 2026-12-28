"""What the tick reads of an unmoved repo or Queue is kept (design §4.4, TD-4486): the Queue's card index, and per
repo the entry each pull request names and what of the repo the person already has — each made once while nothing
moves, again when what it was made from does, and never drawn differently for being kept."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

import pytest
from test_stuck import NOW, ROOT, _z, home, member, person_ask, pr, prs, put  # noqa: F401 — `home` is a fixture

from sessionorc import entryid, tickkept
from sessionorc import queue as queue_mod
from sessionorc import stuck as stuck_mod

OTHER = "/repos/other"


@pytest.fixture
def made(monkeypatch):
    """How often each of the three is made, by name, and for the repo's two which repo."""
    got: Counter[str] = Counter()
    index, names, person = queue_mod.card_index, stuck_mod.pr_entries, stuck_mod.with_the_person

    def card_index(reading):
        got["index"] += 1
        return index(reading)

    def pr_entries(name, rows):
        got[f"names {name}"] += 1
        return names(name, rows)

    def with_the_person(reading, by):
        got[f"person {reading.get('name')}"] += 1
        return person(reading, by)

    monkeypatch.setattr(queue_mod, "card_index", card_index)
    monkeypatch.setattr(stuck_mod, "pr_entries", pr_entries)
    monkeypatch.setattr(stuck_mod, "with_the_person", with_the_person)
    return got


def cards(*ids: str, **extra) -> dict:
    qids = [queue_mod.qid("fx", t) for t in ids]
    return {"cards": [{"id": q, "key": str(k), "top": {"qid": q}, "rows": []} for k, q in enumerate(qids)], **extra}


def lifts_row() -> dict:
    row = pr(5, title="ledger: gate sweep — 1 gate lifted", branch="lifts/2026-11-10T0607Z")
    row["lifts"] = [{"id": "TD-7", "gate": "event (x-merged)"}]
    return row


SEVEN = {"id": "TD-7", "gates": {"until": [], "events": [{"name": "x-merged"}]}}


def two_repos(home) -> None:  # noqa: F811
    put(home, member("w", "working"))
    prs(home, lifts_row(), entries=[SEVEN])
    prs(home, pr(6, title="TD-8: a change"), root=OTHER)
    home._queue = cards("TD-7")


@pytest.mark.integration
async def test_two_passes_of_each_with_nothing_moved_make_each_once(home, made):  # noqa: F811
    two_repos(home)
    for minutes in (0, 1):
        await home._stuck_pass(NOW + timedelta(minutes=minutes))
        home._notify_pass(NOW + timedelta(minutes=minutes))
    assert made == {"index": 1, "names fx": 1, "names other": 1, "person fx": 1, "person other": 1}


def whole() -> dict:
    """A reading with something under each of the six parts, so `card_index` runs every branch."""
    q = "fx#TD-007"
    row = {"qid": q}
    return {
        "cards": [{"id": q, "key": "1", "top": row, "rows": [row]}],
        "completed": [{"id": "fx#TD-002", "ids": ["fx#TD-002"]}],
        "origins": {"fx": "o/fx"},
        "pr_refs": {"fx#5": q},
        "holds": [{"sid": "ao-w", "qid": q, "source": "declared", "at": _z(NOW), "n": 0}],
        "design_prs": {q: {"n": 9, "root": ROOT, "only": True, "own": True, "synopsis": {"exists": True}}},
        "other_work": [],
        "at": _z(NOW),
    }


@pytest.mark.unit
def test_card_index_asks_the_reading_for_no_key_but_the_six():
    asked: set[str] = set()

    class Asked(dict):
        def get(self, key, default=None):
            asked.add(key)
            return super().get(key, default)

        def __getitem__(self, key):
            asked.add(key)
            return super().__getitem__(key)

        def __contains__(self, key):
            asked.add(key)
            return super().__contains__(key)

    queue_mod.card_index(Asked(whole()))
    assert asked == set(queue_mod.INDEXED)


@pytest.mark.unit
@pytest.mark.parametrize("part", ["cards", "completed", "origins", "pr_refs", "holds", "design_prs"])
def test_replacing_one_part_alone_makes_the_index_again(made, part):
    kept, reading = tickkept.Kept(), whole()
    kept.index(reading)
    kept.index({**reading, "at": _z(NOW + timedelta(seconds=10)), "other_work": []})
    assert made["index"] == 1, "no part it is made from moved"
    moved = {**reading, part: type(reading[part])(reading[part])}
    assert moved[part] == reading[part] and moved[part] is not reading[part]
    kept.index(moved)
    kept.index(moved)
    assert made["index"] == 2


def repo(name: str, root: str) -> dict:
    return {"name": name, "root": root, "prs": {"open": []}, "ledger": {"entries": []}, "boards": {"boards": []}}


def both(kept: tickkept.Kept, *readings: dict) -> None:
    for r in readings:
        kept.pr_entries(r["root"], r["name"], r["prs"])
        kept.with_the_person(r["root"], r, {r["name"]})


@pytest.mark.unit
@pytest.mark.parametrize("part", ["prs", "ledger", "boards"])
def test_replacing_a_repos_part_makes_only_what_it_was_made_from_and_no_other_repos(made, part):
    kept, fx, other = tickkept.Kept(), repo("fx", ROOT), repo("other", OTHER)
    both(kept, fx, other)
    made.clear()
    both(kept, {**fx, part: dict(fx[part])}, other)
    assert made == {("names fx" if part == "prs" else "person fx"): 1}


@pytest.mark.unit
def test_a_newly_held_id_makes_both_again(made, monkeypatch):
    monkeypatch.setitem(entryid._REPO_PREFIXES, "fx", ("SL", "TD"))
    monkeypatch.setitem(entryid._REPO_IDS, "fx", ("SL-001",))
    kept, fx = tickkept.Kept(), repo("fx", ROOT)
    both(kept, fx)
    made.clear()
    both(kept, fx)
    assert not made
    monkeypatch.setitem(entryid._REPO_IDS, "fx", ("SL-001", "SL-002"))
    both(kept, fx)
    assert made == {"names fx": 1, "person fx": 1}


@pytest.mark.integration
async def test_a_queue_pass_that_moved_only_its_at_makes_no_index(home, made):  # noqa: F811
    two_repos(home)
    home._archived = {ROOT: [], OTHER: []}
    await home._queue_pass(NOW)
    first = home._queue
    home._kept.index(first)
    await home._queue_pass(NOW + timedelta(seconds=10))
    assert home._queue is not first and home._queue["at"] != first["at"]
    home._kept.index(home._queue)
    assert made["index"] == 1


@pytest.mark.integration
async def test_a_repo_dropped_from_the_readings_leaves_nothing_kept(home, monkeypatch):  # noqa: F811
    from sessionorc import hosts

    two_repos(home)
    await home._stuck_pass(NOW)
    assert set(home._kept._names) == set(home._kept._person) == {ROOT, OTHER}
    monkeypatch.setattr(hosts.Host, "repos", lambda self: [ROOT])
    await home._refresh_repos()
    assert OTHER not in home._repos
    assert OTHER not in home._kept._names and OTHER not in home._kept._person


@pytest.mark.integration
async def test_holds_alone_moves_a_stopped_sessions_rows_to_the_new_claims_card(home):  # noqa: F811
    w = member("w", "needs-you", restart_ceiling={"at": _z(NOW), "count": 3})
    put(home, w)
    home._attention = {f"{w.id}|state": ("permission", _z(NOW), "git push")}

    def holds(tid: str) -> list:
        return [{"sid": w.id, "qid": queue_mod.qid("fx", tid), "source": "declared", "at": _z(NOW), "n": 0}]

    home._queue = cards("TD-7", "TD-8", holds=holds("TD-7"))

    def told() -> set:
        rows = home._notify_rows()
        return {rows[f"{w.id}|permission"].card[0], rows[f"{w.id}|restart"].card[0]}

    assert told() == {queue_mod.qid("fx", "TD-7")}
    home._queue = {**home._queue, "holds": holds("TD-8")}
    assert told() == {queue_mod.qid("fx", "TD-8")}


@pytest.mark.integration
async def test_pr_refs_alone_moves_a_question_that_carries_only_a_pull_request(home):  # noqa: F811
    put(home, member("w", "working"))
    prs(home)
    home.person_inbox.append(person_ask("m-pr", about="", repo="fx", pr=5))
    seven, eight = queue_mod.qid("fx", "TD-7"), queue_mod.qid("fx", "TD-8")
    home._queue = cards("TD-7", "TD-8", pr_refs={"fx#5": seven})
    assert home._notify_rows()["m-pr"].card[0] == seven
    home._queue = {**home._queue, "pr_refs": {"fx#5": eight}}
    assert home._notify_rows()["m-pr"].card[0] == eight


class Unkept(tickkept.Kept):
    """Everything made at every ask, as before TD-4486."""

    def index(self, reading):
        return queue_mod.card_index(reading)

    def pr_entries(self, root, name, rows):
        return stuck_mod.pr_entries(name, rows)

    def with_the_person(self, root, reading, names):
        return stuck_mod.with_the_person(reading, names)


@pytest.mark.integration
async def test_the_stuck_reading_and_the_devices_rows_are_the_same_as_unkept(home):  # noqa: F811
    put(home, member("w", "working"))
    eight = pr(6, title="TD-8: a change", branch="b-6")
    nine = {"id": "TD-9", "blocked_by": ["decision (paul)"]}  # an entry the person holds
    prs(home, lifts_row(), eight, entries=[SEVEN, {"id": "TD-8"}, nine])
    home.person_inbox.append(person_ask("m-pr", about="TD-99", repo="fx"))
    home._queue = cards("TD-7", "TD-8", pr_refs={"fx#6": queue_mod.qid("fx", "TD-8")})
    kept = home._kept

    async def read() -> tuple:
        home._host_rec.pop("stuck", None)
        home._host_rec.pop("stuck_open", None)
        await home._stuck_pass(NOW)
        return dict(home._host_rec.get("stuck") or {}), home._notify_rows()

    async def same() -> tuple:
        home._kept = kept
        got = await read()
        home._kept = Unkept()
        assert got == await read()
        return got

    def move(**parts) -> None:
        home._repos = {ROOT: {**home._repos[ROOT], **parts}}

    before = await same()
    assert {"pr:fx#5", "pr:fx#6"} <= set(before[0])
    # the pull request: retitled for an entry the person holds, so it is left to them
    move(prs={"open": [lifts_row(), {**eight, "title": "TD-9: a change"}], "recent": []})
    moved_pr = await same()
    assert "pr:fx#6" not in moved_pr[0]
    # the lifts pull request: it lifts another gate
    lifted = {**lifts_row(), "lifts": [{"id": "TD-8", "gate": "event (y-merged)"}]}
    eight_gated = {"id": "TD-8", "gates": {"until": [], "events": [{"name": "y-merged"}]}}
    move(prs={"open": [lifted, eight], "recent": []}, ledger={"entries": [SEVEN, eight_gated, nine]})
    moved_lifts = await same()
    assert moved_lifts[0]["pr:fx#5"] != before[0]["pr:fx#5"]
    # a board line: an open item names the entry, which leaves its pull request to the person
    line = {"key": "k", "text": "look", "kind": "decide", "context": "TD-8"}
    move(boards={"boards": [{"fetch_case": "current", "items": [line], "carried": []}]})
    assert "pr:fx#6" not in (await same())[0]
    # the ask moves
    home.person_inbox[:] = [person_ask("m-two", about="TD-7", repo="fx")]
    assert "m-two" in (await same())[1]
