"""A pull request whose entry waits on the person, a date or an event is no work order (design §4.4 *A pull request
whose entry waits is no work order*, TD-3762)."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta

import pytest
from test_queue import _cards, _rec, _repo
from test_queue import _entry as _entry_text
from test_stage_job_pass import World, facts, put, session, store  # noqa: F401 — `store` is a fixture

from sessionorc import workorders
from shiftlead import stage_job, stage_job_pass, teamrun
from shiftlead.ui import ticket

T0 = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
TODAY = date(2026, 10, 12)


def _entry(*blocked: str, tid: str = "TD-663", **gates) -> dict:
    return {"id": tid, "blocked_by": list(blocked), "gates": gates, "priority": "Medium"}


def _row(n: int = 5, branch: str = "td663-x", **kw) -> dict:
    return {"number": n, "state": "open", "title": "a change", "branch": branch, "checks": "green", "failing": [],
            "conflicting": True, "red_since": T0.isoformat(), "author": "a", "url": f"https://x/{n}", **kw}  # fmt: skip


PAUL = _entry("decision (paul)")
UNTIL = _entry("until 2026-10-26", until=["2026-10-26"])
EVENT = _entry("event (flake)", events=[{"name": "flake"}])


def _wait(pr: dict, *entries: dict, waits: dict | None = None, today: date = TODAY):
    return workorders.entry_wait(pr, entries, waits or {}, today=today)


@pytest.mark.parametrize(
    ("entry", "on", "why"),
    [
        (PAUL, "person", "TD-663 waits on your decision"),
        (UNTIL, "until", "TD-663 waits until 2026-10-26"),
        (EVENT, "event", "TD-663 waits on event (flake)"),
        (_entry("decision (techlead)"), "decision", "TD-663 waits on decision (techlead)"),
        (_entry("TD-9", "until 2026-10-26", until=["2026-10-26"]), "until", "TD-663 waits until 2026-10-26"),
    ],
)
def test_a_gate_holds_the_entrys_pull_request(entry, on, why):
    assert _wait(_row(), entry) == {"entry": "TD-663", "on": on, "why": why}


def test_another_open_entry_a_part_or_a_date_come_holds_nothing():
    assert _wait(_row(), _entry("TD-9")) is None
    assert _wait(_row(), _entry()) is None
    assert _wait(_row(), UNTIL, today=date(2026, 10, 26)) is None, "the date's UTC day has come"


@pytest.mark.parametrize(
    "pr",
    [
        _row(branch="sweep/2026-11-15"),
        _row(sync=True),
        _row(head="abc", filing_head="abc", filing=True),
        _row(fork=True),
        _row(handed=True, handed_since=T0.isoformat()),
        _row(branch="td663-td664"),
        _row(branch="fix", title="TD-663 a change"),
    ],
    ids=["sweep", "sync", "filing", "fork", "handed", "two ids", "title alone"],
)
def test_what_a_gate_never_holds(pr):
    assert _wait(pr, PAUL, _entry("decision (paul)", tid="TD-664")) is None


def test_a_stage_record_holds_its_pull_request_by_number_on_any_branch():
    pr = _row(branch="fix")
    person = {"5": {"by": "stage", "why": "person", "entry": "TD-663"}}
    mine = {"entry": "TD-663", "on": "person", "why": "TD-663 waits on your decision"}
    assert _wait(pr, _entry(), waits=person) == mine
    words = "TD-663 waits until 2026-10-26"
    gate = {"5": {"by": "stage", "why": "gate", "entry": "TD-663", "on": "until", "words": words}}
    assert _wait(pr, _entry(), waits=gate) == {"entry": "TD-663", "on": "until", "why": words}
    assert _wait(pr, _entry(), waits={"5": {"by": "job", "why": "person"}}) is None


def test_a_held_pull_request_is_no_order_and_tells_no_holder_and_the_wait_ending_needs_no_second_hour():
    from test_workorders import _rec

    holder = _rec(git={"branch": "td663-x"})
    held = {"5": {"entry": "TD-663", "on": "until", "why": "TD-663 waits until 2026-10-26"}}
    later = T0 + 3 * HOUR
    assert workorders.red_prs([_row()], [], later, {}, HOUR, entry_waits=held) == ([], {}, [])
    assert workorders.red_prs([_row()], [holder], later, {}, HOUR, entry_waits=held) == ([], {}, [])
    (order,) = workorders.red_prs([_row()], [], later, {}, HOUR, entry_waits={})[0]
    assert order["id"] == "pr:5"
    # a holder told before the gate went on is not told again after it
    _, told, notes = workorders.red_prs([_row()], [holder], T0 + HOUR, {}, HOUR)
    assert notes
    _, kept, notes = workorders.red_prs([_row()], [holder], later, told, HOUR, entry_waits=held)
    assert kept == told and notes == []


async def test_the_tick_keeps_the_map_and_orders_the_pull_request_once_the_gate_lifts(agent, tmp_path):
    from conftest import park_ticks

    await park_ticks(agent)
    root = str(tmp_path / "repo")

    def reading(entry):
        return {"name": "repo", "root": root, "prs": {"open": [_row()]}, "ledger": {"entries": [entry]}}

    for entry, on in ((PAUL, "person"), (UNTIL, "until"), (EVENT, "event")):
        agent._repos[root] = reading(entry)
        await agent._red_prs(T0 + 2 * HOUR)
        po = agent._repos[root]["pr_orders"]
        assert po["orders"] == [] and po["entry_waits"]["5"]["on"] == on
        # the gate lifted: an order at the next tick, with no second hour
        agent._repos[root] = {**agent._repos[root], "ledger": {"entries": [_entry()]}}
        await agent._red_prs(T0 + 2 * HOUR + timedelta(seconds=1))
        po = agent._repos[root]["pr_orders"]
        assert [o["id"] for o in po["orders"]] == ["pr:5"] and po["entry_waits"] == {}
    # a stage record's pull request, its entry with no gate yet: held by the record's number
    agent._pr_waits = {"repo": {"5": {"by": "stage", "why": "person", "entry": "TD-663"}}}
    agent._repos[root] = {**reading(_entry()), "prs": {"open": [_row(branch="fix")]}}
    await agent._red_prs(T0 + 2 * HOUR)
    assert agent._repos[root]["pr_orders"]["orders"] == []


@pytest.mark.parametrize("draft", [False, True], ids=["gated", "made a draft"])
def test_a_job_already_open_goes_on_and_a_lost_one_is_offered_again(store, draft):  # noqa: F811
    """§4.4, *A job already open goes on*: its pull request is no order any more, and the job is read as before."""
    row = _row(draft=draft)
    held = {"5": {"entry": "TD-663", "on": "until", "why": "TD-663 waits until 2027-01-10"}}
    orders, _, _ = workorders.red_prs([row], [], T0 + 3 * HOUR, {}, HOUR, entry_waits=held)
    objects = stage_job.pr_objects(orders, {}, {})
    assert orders == [] and objects == {}
    put(store, "pr-5", "unheld-pull-requests", holder="s-9", pr=5)
    live = stage_job_pass.live_keys(orders, [row])

    def run(**sessions):
        w = World()
        f = facts(live=live, rows=(row,), sessions=sessions)
        (got,) = stage_job_pass.seat_pass(store, "unheld-pull-requests", objects, f, w.reach())
        return got, w

    got, w = run(**{"s-9": session("s-9", ref="pr:5")})
    assert got.act is None and w.started == w.ended == [] and not store.job("pr-5").get("closed_at")
    got, w = run()  # its session is lost
    assert got.act.name == "offer-again" and w.started == ["pr-5"] and not store.job("pr-5").get("closed_at")


def _card_of(tmp_path, wait: Mapping[str, str], blocked: str, *, claimed: bool = False) -> dict:
    """The Queue card of one entry whose green pull request `wait` holds, read through the tick's map."""
    gates = {"Blocked_by": blocked} if blocked else {}
    root, r = _repo(tmp_path, "r", [_entry_text(663, "a change", Priority="High", **gates)])
    r["prs"]["open"] = [{"number": 5, "branch": "td663-x", "checks": "green"}]
    r["pr_orders"] = {"entry_waits": {"5": dict(wait)}}
    records = [_rec("build-1", root, "TD-663")] if claimed else []
    (card,) = _cards({root: r}, records)["cards"]
    return card


@pytest.mark.parametrize(
    ("on", "why", "blocked", "word", "said"),
    [
        ("until", "TD-663 waits until 2027-01-10", "", "Jan 10", "waits until then"),
        ("event", "TD-663 waits on event (flake)", "", "Event", "waits on event (flake)"),
        ("decision", "TD-663 waits on decision (techlead)", "decision (techlead)", "Blocked",
         "waits on decision (techlead)"),
    ],
)  # fmt: skip
def test_the_card_of_a_green_pull_request_whose_entry_waits_says_the_wait(tmp_path, on, why, blocked, word, said):
    card = _card_of(tmp_path, {"entry": "TD-663", "on": on, "why": why}, blocked)
    assert card["group"] == "in_progress"
    b = ticket.block(card)
    assert (b["word"], [x["text"] for x in b["lines"]], b["css"]) == (word, [said, "#5"], "waiting")


@pytest.mark.parametrize(
    "pr",
    [
        {"checks": "green"},
        {"checks": "green", "conflicting": True},
        {"checks": "green", "conflicting": True, "red_since": "2026-10-01T00:00:00Z"},
    ],
    ids=["green", "conflicting", "for more than a day"],
)
def test_the_row_of_a_record_behind_an_entry_reads_waiting_whatever_its_pull_request(tmp_path, pr):
    wait = {"entry": "TD-663", "on": "entry", "why": "TD-663 waits for TD-3507"}
    entries = [_entry_text(663, "a change", Blocked_by="TD-3507"), _entry_text(3507, "a design")]
    root, r = _repo(tmp_path, "r", entries)
    r["prs"]["open"] = [{"number": 5, "branch": "td663-x", **pr}]
    r["pr_orders"] = {"entry_waits": {"5": wait}}

    def row() -> dict:
        cards = _cards({root: r}, [])["cards"]
        return next(x for c in cards for x in c["rows"] if x["id"] == "TD-663")

    got = row()
    assert got["state"] == "waiting" and "TD-3507" in str(got["after"])
    # an answer went past the blocker: the tick holds nothing, and the row reads by its pull request
    r["pr_orders"] = {"entry_waits": {}}
    assert row()["state"] != "waiting"


async def test_a_conflicting_pull_request_of_a_record_behind_an_entry_is_no_order(agent, tmp_path):
    """§4.4 (TD-3768): held by the record's number, on a branch that holds no id."""
    from conftest import park_ticks

    await park_ticks(agent)
    root = str(tmp_path / "repo")
    why = "TD-3343 waits for TD-3507"
    entry = {"id": "TD-3343", "blocked_by": ["TD-3507"]}
    agent._pr_waits = {"repo": {"5": {"by": "stage", "why": "gate", "on": "entry", "words": why, "entry": "TD-3343"}}}
    row = _row(branch="fix", conflicting=True)
    agent._repos[root] = {"name": "repo", "root": root, "prs": {"open": [row]}, "ledger": {"entries": [entry]}}
    await agent._red_prs(T0 + 2 * HOUR)
    po = agent._repos[root]["pr_orders"]
    assert po["orders"] == [] and po["entry_waits"]["5"] == {"entry": "TD-3343", "on": "entry", "why": why}
    (got,) = teamrun.red_prs({"root": root, "prs": {"open": [row]}, "pr_orders": po}, [], T0 + 2 * HOUR)
    assert got["whose"] == f"no order: {why}"


def test_a_pull_request_no_record_names_behind_an_entry_stays_an_order():
    entry = {"id": "TD-663", "blocked_by": ["TD-3507"]}
    assert _wait(_row(), entry) is None


def test_a_claimed_entrys_card_reads_in_review_as_before(tmp_path):
    wait = {"entry": "TD-663", "on": "until", "why": "TD-663 waits until 2027-01-10"}
    assert ticket.block(_card_of(tmp_path, wait, "", claimed=True))["word"] == "In review"


def _page_reading(root: str, waits: dict, **kw) -> dict:
    return {"name": "r", "root": root, "prs": {"open": [_row(**kw)]}, "pr_orders": {"entry_waits": waits}}


HELD = {"5": {"entry": "TD-663", "on": "until", "why": "TD-663 waits until 2026-12-26"}}


def test_the_pages_word_says_no_order_and_why():
    now = T0 + 3 * HOUR
    (row,) = teamrun.red_prs(_page_reading("/r", HELD), [], now)
    assert row["whose"] == "no order: TD-663 waits until 2026-12-26"
    (row,) = teamrun.red_prs(_page_reading("/r", HELD, draft=True), [], now)
    assert row["whose"] == teamrun.DRAFT_WHOSE


def test_a_repo_no_team_services_draws_no_red_pr_row_for_a_held_one():
    orders, _, _ = workorders.red_prs([_row()], [], T0 + 3 * HOUR, {}, HOUR, entry_waits=HELD)
    assert workorders.red_row_orders({"pr_orders": {"orders": orders}}, "/r", []) == []


def test_ao_repo_says_no_order_on_the_pull_requests_line(tmp_path, monkeypatch, capsys):
    from shiftlead import cli

    root = tmp_path / "r"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True)
    r = _page_reading(str(root), HELD)
    r["ledger"] = {"path": "docs/technical_debt.md", "entries": [], "by_priority": {}, "by_kind": {}}
    served = {"repos": {str(root): r}, "list": [], "doing_log": {}, "queue": {}, "inbox": {}}
    monkeypatch.setattr(cli, "call_sync", lambda rpc, **kw: served[rpc])
    monkeypatch.chdir(root)
    assert cli.main(["repo"]) == 0
    assert f"(red since {T0.isoformat()}: no order: TD-663 waits until 2026-12-26)" in capsys.readouterr().out
