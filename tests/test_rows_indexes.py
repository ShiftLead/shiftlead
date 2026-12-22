"""The scans a rows' build shares (design §4.4 *The rows a page draws*, *What a build costs, and what is not kept*;
TD-3410): each is an index made once a build, on its first ask, and made again by the next; the rows are those derived
outside a reading, where nothing is indexed; and a build asks the home only for what its rows read. Counted, never
timed."""

from __future__ import annotations

import asyncio
import contextlib
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from test_ui_rows import _Home, _home_app

from sessionorc import mail, models, queue, reading
from sessionorc import reading as reading_mod
from shiftlead.ui import rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

GATE = "decision (paul)"


def _ago(**kw) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat(timespec="seconds").replace("+00:00", "Z")


def _entry(n: int, **kw) -> dict:
    return {"id": f"TD-{n}", "title": f"entry {n}", "for_page": "for-you", "priority": "high", "owner": "grinder",
            "blocked_by": [GATE], "ask": f"Should {n} go?", "answers": [],
            "key": f"{n:06}", "added": "2026-12-01", **kw}  # fmt: skip


def _line(key: str, ref: str, **kw) -> dict:
    return {"id": f"2026-12-01-{key}", "key": f"board:{key}", "kind": "decide", "text": f"Go on with {ref}?",
            "context": f"{ref} {GATE}", "refs": [ref], "parts": [], "answers": ["Go", "Not yet"],
            "consequences": ["", ""],
            "default": None, "decided": None, "decided_by": None, "due": "2026-12-01", "overdue_days": 3,
            "needs": "due",
            "added": "2026-12-01", "session": None, "at": 1, "detail": [], "replies": [], **kw}  # fmt: skip


def _rec(sid: str, root: str, *claims: str, **kw) -> dict:
    progress = [{"ref": r, "status": "claimed", "source": "declared", "at": _ago(hours=1)} for r in claims]
    return {"id": sid, "name": sid, "state": "working", "kind": "agent", "team": "grind", "repo": root, "dir": root,
            "unattended": True, "progress": progress, **kw}  # fmt: skip


def _full_home(tmp_path, monkeypatch, held: int = 4, lines: int = 3, workers: int = 3):
    """Two repos with held entries, lines that cover, hold and name them, claims, a manager with members, and merged
    pull requests the records report."""
    home = _Home(tmp_path, roots=("samscrape", "contractmatch"))
    one, two = home.roots
    for root in home.roots:
        r = home.repos[root]
        r["name"] = root.rpartition("/")[2]
        r["prs"]["recent"] = [{"number": 900 + i, "state": "merged", "url": f"https://x/{900 + i}"} for i in range(6)]
    a = home.repos[one]["ledger"]["entries"]
    a += [_entry(500 + i) for i in range(held)]
    a += [_entry(600, part_of="TD-500"), _entry(601, owner="paul"), _entry(602, for_page="pickable", blocked_by=[])]
    home.repos[two]["ledger"]["entries"] += [_entry(700), _entry(701)]
    items = [_line(f"0000000{i}", f"TD-{500 + i}", session="worker-1" if i else "gone-9") for i in range(lines)]
    items += [
        _line("000000a0", "TD-602", context="TD-602", kind="act", refs=["TD-602"]),
        _line("000000a1", "TD-503", decided={"date": "2026-12-16", "text": "Go"}, needs=None, session="worker-2"),
        _line("000000a2", "TD-601", due="2099-01-01", needs=None, overdue_days=None),
    ]
    board = {"label": "samscrape", "board": f"{one}/docs/user_attention.md", "root": one, "items": items, "carried": [
        {"key": "board:000000c0", "refs": ["TD-501"], "parts": [], "gate": GATE, "at": 1, "to": ["TD-602"], "by": None,
         "decided": {"date": "2026-12-15", "text": "Go"},
         "closed": {"date": "2026-12-15", "why": "carried to TD-602"}}],
        "people": ["paul"], "delegates": [], "swept": {"at": "2026-12-10"}}  # fmt: skip
    home.repos[one]["boards"] = {"boards": [board], "today": "2026-12-17"}
    home.entries = [
        {"id": "m-1", "from": "worker-0", "kind": "ask", "about": "TD-500", "text": "Which?",
         "subject": "which", "at": _ago(hours=2)},
        {"id": "m-2", "from": "lead", "kind": "note", "about": "contractmatch#TD-700", "text": "Done.",
         "subject": "d", "at": _ago(hours=3)},
    ]  # fmt: skip
    home.handed = [{"id": "m-h", "at": _ago(hours=1), "holder": "worker-1", "to": "worker-1", "kind": "ask",
                    "from": "person",
                    "entry": {"refs": ["contractmatch#TD-701"], "handed_at": _ago(hours=1),
                              "key": f"samscrape:{one}"}}]  # fmt: skip
    done = {"ref": "TD-500", "status": "done", "source": "declared", "pr": 901, "at": _ago(hours=2)}
    fleet = [_rec("lead", one, seat=None, capabilities=["control"])]
    fleet += [_rec(f"worker-{i}", one, f"TD-{500 + i}", controllers=["lead"]) for i in range(workers)]
    fleet += [
        _rec("finisher", one, controllers=["lead"], state="idle", progress=[done]),
        _rec("late", one, progress=[{"ref": "TD-502", "status": "claimed", "source": "declared", "at": _ago(days=3)}]),
        _rec("other", two, "TD-700", state="exited", progress=[{**done, "ref": "TD-700", "pr": 903}]),
    ]
    ui = _home_app(monkeypatch, tmp_path, home)
    calls: list[tuple[str, dict]] = []
    base = home.client(fleet)

    class Client(base):
        async def call(self, method, **kw):
            calls.append((method, kw))
            return await super().call(method, **kw)

    monkeypatch.setattr(ui, "LocalClient", Client)
    return home, ui, calls


def _count(monkeypatch, at, name: str, key, seen: Counter) -> None:
    real = getattr(at, name)

    def run(*a, **k):
        seen[name, key(*a, **k)] += 1
        return real(*a, **k)

    monkeypatch.setattr(at, name, run)


def test_each_scan_a_builds_rows_share_is_made_once_a_build_and_again_by_the_next(tmp_path, monkeypatch):
    """However many records, board lines and held entries a build lays: each repo's pull requests are read for their
    marks once, the records' claims once, each board line's named entries once, and *Later* is split once."""
    _home, ui, _calls = _full_home(tmp_path, monkeypatch, held=6, lines=5, workers=5)
    seen: Counter = Counter()
    _count(monkeypatch, models, "_pr_marks", lambda r: r["name"], seen)
    _count(monkeypatch, mail, "_leases", lambda records, now, only=None: only, seen)
    _count(monkeypatch, queue, "_read_board_lines", lambda boards: "", seen)
    _count(monkeypatch, queue, "_read_line_named", lambda ln, refs_open: ln["key"], seen)
    _count(monkeypatch, queue, "_case_d_lines", lambda boards, repo: repo, seen)
    _count(monkeypatch, queue, "_asker_repos", lambda *a: "", seen)
    _count(monkeypatch, ui, "split_later", lambda *a, **k: "", seen)

    async def run():
        rd = ui.Readings()
        for _ in range(2):  # nothing is kept between builds: a whole second build reads each again
            rd.for_you_kept.clear()
            seen.clear()
            await rd.rows_build()
            assert seen["_pr_marks", "samscrape"] == 1 and seen["_pr_marks", "contractmatch"] == 1
            assert {k: n for k, n in seen.items() if k[0] == "_leases"} == {("_leases", None): 1}
            named = {k[1]: n for k, n in seen.items() if k[0] == "_read_line_named"}
            assert len(named) >= 6 and set(named.values()) == {1}, named
            assert seen["split_later", ""] == 1
            assert set(seen.values()) == {1}, seen

    asyncio.run(run())


def test_the_rows_of_a_build_are_those_derived_where_nothing_is_indexed(tmp_path, monkeypatch):
    """Over held entries, covering lines, claims, a manager with members and merged pull requests, a build's rows equal
    the same derivation made outside a reading, where each scan is made at each ask."""
    _home, ui, _calls = _full_home(tmp_path, monkeypatch)
    indexed = asyncio.run(ui.Readings().rows_build())
    made: list[object] = []

    @contextlib.contextmanager
    def none_kept():
        made.append(reading.memo())
        yield None

    monkeypatch.setattr(reading_mod, "one_reading", none_kept)
    plain = asyncio.run(ui.Readings().rows_build())
    assert made == [None]
    assert indexed.pop("read_ms") >= 0 and plain.pop("read_ms") >= 0  # each build's own wait, no row
    assert indexed.pop("work") and plain.pop("work")  # …and its own work (TD-3463)
    assert rows.unclocked(indexed) == rows.unclocked(plain)
    # the rows hold what the indexes answer: else the equality says nothing
    mine = plain["people"][ui.PERSON]
    held = {r["id"]: r for g in mine["ledger"]["groups"] for r in g["rows"]}
    assert {"TD-500", "TD-700", "TD-701"} <= set(held) and "TD-503" not in held, "its open decided line is its row"
    assert held["TD-701"]["answered"]["kind"] == "handed", "the hand-off holds its entry"
    assert not held["TD-500"]["lift_item"], "an open undecided line asks TD-500's hold (case (d))"
    assert held["TD-700"]["lift_item"]
    standing = {e["key"]: (e.get("standing") or {}).get("text") for e in mine["sections"]["needs"] if e.get("key")}
    assert "still on TD-500 — worker-0 holds it" in standing.values(), standing


def test_an_index_is_kept_with_its_objects_and_made_at_each_ask_outside_a_reading():
    """`reading.once_of`: one answer a reading for the same object; another object's own, even where the first has been
    let go, since the index holds what it was made from; nothing kept outside a reading."""
    made: list[list[int]] = []

    def ask(of: list[int]) -> int:
        return reading.once_of("sum", (of,), lambda: made.append(of) or sum(of))

    a = [1, 2]
    assert ask(a) == ask(a) == 3 and len(made) == 2
    made.clear()
    with reading.one_reading() as memo:
        assert ask(a) == ask(a) == 3 and len(made) == 1
        assert ask([1, 2]) == 3 and len(made) == 2, "an equal object is another"
        assert [ask([n]) for n in range(50)] == list(range(50)), "an identity was another object's"
        assert any(v[0] == (a,) for v in memo.values())


def test_the_records_of_a_repo_are_read_from_one_index_and_a_caller_writes_its_own_list(tmp_path):
    from shiftlead import teamrun

    one, two = str(tmp_path / "a"), str(tmp_path / "b")
    fleet = [
        {"id": "1", "repo": one},
        {"id": "2", "repo": two},
        {"id": "3", "repo": one, "superseded_by": "1"},
        {"id": "4"},
    ]
    plain = [teamrun.in_repo(fleet, r) for r in (one, two, str(tmp_path / "c"))]
    assert [[s["id"] for s in got] for got in plain] == [["1"], ["2"], []]
    with reading.one_reading():
        teamrun.in_repo(fleet, one).clear()
        assert [teamrun.in_repo(fleet, r) for r in (one, two, str(tmp_path / "c"))] == plain


def test_a_build_asks_the_home_for_what_its_rows_read(tmp_path, monkeypatch):
    """No `doing_log`, which no row reads, and a `repos` call that leaves `completed` at the home."""
    _home, ui, calls = _full_home(tmp_path, monkeypatch)
    asyncio.run(ui.Readings().rows_build())
    asked = [m for m, _ in calls]
    assert "doing_log" not in asked and asked.count("repos") == 1, asked
    assert "completed" in next(kw for m, kw in calls if m == "repos")["omit"]
