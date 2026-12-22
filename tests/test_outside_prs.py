"""TD-3150, design §4.4 *Another login's PR is no work order either*: whose an open PR is, read by one test, stamped on
the reading's rows by the home's own login and the person's hand-overs, and the hand-overs' store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import reports, seams, sync, workorders
from sessionorc.agent_tick import ORPHAN_AFTER, TickMixin
from sessionorc.store import AttentionStore
from shiftlead import cli, teamrun
from shiftlead.ui.inbox import red_pr_rows
from shiftlead.ui.org import repo_facet

MALLORY = "author mallory is not the home's"
REMOTE = "git@github.com:o/r.git"


def _pr(n: int = 5, author: str = "home", **over) -> dict:
    row = {"number": n, "title": f"pr {n}", "url": f"https://github.com/o/r/pull/{n}", "branch": f"b{n}", "head": "h"}
    row |= {"author": author, "state": "open", "checks": "green", "failing": [], "draft": False, "conflicting": False}
    return {**row, "fork": False, **over}


# -- the one test ------------------------------------------------------------------------------------


@pytest.mark.unit
def test_outside_names_a_forks_another_logins_and_one_not_known():
    assert reports.outside(_pr(), "Home") is None, "logins are case-insensitive"
    assert reports.outside(_pr(author="mallory"), "home") == MALLORY
    assert reports.outside(_pr(author=""), "home") == "author (unknown) is not the home's"
    assert reports.outside(_pr(), None) == reports.LOGIN_UNREAD
    assert reports.outside(_pr(author="mallory"), "home", {5}) is None, "handed over"
    assert reports.outside(_pr(author="mallory"), None, {5}) is None, "the org's own throughout, the login unread too"
    for login in ("home", None):
        assert reports.outside(_pr(fork=True), login, {5}) == reports.FORKED, "a fork's is never handed over"


@pytest.mark.unit
def test_the_sync_decline_is_the_same_test_with_no_hand_over():
    for pr in (_pr(), _pr(author="mallory"), _pr(author=""), _pr(fork=True)):
        assert sync.decline(pr, "home") == reports.outside(pr, "home")


@pytest.mark.unit
def test_the_homes_login_is_each_forges_own(monkeypatch):
    asked = []
    monkeypatch.setattr(sync, "_gh", lambda root, args, timeout=0: asked.append(args) or (None, "home\n"))
    monkeypatch.setattr(reports, "_glab_api", lambda d, host, path, t: ({"username": f"me@{host}/{path}"}, None))
    assert sync.home_login(*sync.login_host(REMOTE)) == "home" and asked[-1] == ["api", "user", "--jq", ".login"]
    assert sync.home_login(*sync.login_host("git@ghe.corp:o/r.git")) == "home"
    assert asked[-1] == ["api", "--hostname", "ghe.corp", "user", "--jq", ".login"]
    assert sync.home_login(*sync.login_host("git@gitlab.com:g/s/r.git")) == "me@gitlab.com/user"
    monkeypatch.setattr(reports, "_glab_api", lambda *a: (None, "glab could not be asked"))
    assert sync.home_login("gitlab", "gitlab.com") is None


# -- the store -------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_hand_overs_are_kept_beside_the_trail_and_a_bad_one_is_none(tmp_path):
    f = tmp_path / "attention.json"
    store = AttentionStore(f)
    store.handed = {"r#5": {"at": "t", "head": "h"}}
    store.save([], {})
    again = AttentionStore(f)
    assert again.load() == ([], {}) and again.handed == {"r#5": {"at": "t", "head": "h"}}
    f.write_text('{"handed": ["r#5"], "trail": [], "snoozed": {}}')
    assert AttentionStore(f).load() == ([], {})


# -- the reading -----------------------------------------------------------------------------------------


@pytest.fixture
async def home(agent, tmp_path, monkeypatch):
    """The home over one checkout, its PR read answered from `state["open"]`, one PR by its number from
    `state["one"]` and `gh api user` from `state["login"]`."""
    await park_ticks(agent)
    root = tmp_path / "r"
    root.mkdir()
    state: dict = {"open": [], "one": {}, "login": "home", "asked": 0, "error": None}

    def reading(directory, now, **kw):
        if state["error"]:
            return {"error": state["error"]}
        return {"open": [dict(p) for p in state["open"]], "at": now.isoformat()}

    def login(host=""):
        state["asked"] += 1
        return state["login"]

    monkeypatch.setattr(reports, "pr_reading", reading)
    monkeypatch.setattr(reports, "pr_state_row", lambda d, n, timeout=30.0: state["one"].get(n))
    monkeypatch.setattr(reports, "_git", lambda d, *a, **k: REMOTE if a[:1] == ("remote",) else None)
    monkeypatch.setattr(sync, "gh_login", login)
    agent._logins.clear()
    old: dict = {}

    def read() -> dict[int, dict]:
        closed: list = []
        side = {"archived": {}, "branches": {}, "moved": set(), "stamp": agent._outside_stamp(closed)}
        got = TickMixin._read_repos([str(root)], {str(root): dict(old)}, {str(root)}, side=side)
        agent._drop_handed(closed)
        old.clear()
        old.update(got[str(root)])
        agent._repos = got
        return {p["number"]: p for p in got[str(root)]["prs"]["open"]}

    return agent, str(root), state, read


async def test_the_reading_stamps_whose_each_open_pr_is_and_asks_the_login_once(home):
    agent, root, state, read = home
    state["open"] = [_pr(1), _pr(2, "mallory"), _pr(3, "mallory", fork=True), _pr(4, "mallory")]
    agent.attention_store.handed = {"r#4": {"at": "t", "head": "h"}, "other#2": {"at": "t", "head": "h"}}
    got = read()
    assert "outside" not in got[1] and "handed" not in got[1]
    assert (got[2]["outside"], got[3]["outside"]) == (MALLORY, reports.FORKED)
    assert got[4]["handed"] is True and "outside" not in got[4]
    assert got[4]["handed_since"] == "t" and all("handed_since" not in got[n] for n in (1, 2, 3))
    read()
    assert state["asked"] == 1


async def test_an_unread_login_is_asked_again_by_the_next_pass_and_a_failed_read_is_stamped_too(home):
    agent, root, state, read = home
    state.update(open=[_pr(1), _pr(2, "mallory")], login=None)
    assert {p["outside"] for p in read().values()} == {reports.LOGIN_UNREAD} and state["asked"] == 1
    state.update(login="home", error="gh timed out")  # the rows kept from the last read are judged again
    got = read()
    assert "outside" not in got[1] and got[2]["outside"] == MALLORY


async def test_a_hand_over_is_dropped_only_once_its_pr_is_read_closed(home):
    """Out of the open list, which is capped, the PR is asked for by its number: still open or not read, the line
    stays; closed or merged, it goes from the store."""
    agent, root, state, read = home
    line = {"at": "t", "head": "h"}
    agent.attention_store.handed = {"r#4": line}
    agent.attention_store.save(agent.trail, agent.attention_snoozed)  # as the press saves it
    read()  # the number could not be read
    state["one"] = {4: {"number": 4, "state": "open"}}
    read()
    state["error"] = "gh timed out"  # an outage is never a closed PR
    state["one"] = {4: {"number": 4, "state": "closed"}}
    read()
    assert agent.attention_store.handed == {"r#4": line}
    state.update(error=None, open=[_pr(4, "mallory", draft=True)])
    assert read()[4]["handed"] is True, "a draft keeps its hand-over"
    state["open"] = []
    read()
    assert agent.attention_store.handed == {}
    fresh = AttentionStore(agent.attention_store.path)
    fresh.load()
    assert fresh.handed == {}
    state["open"] = [_pr(4, "mallory")]  # opened again: the person's again
    assert read()[4]["outside"] == MALLORY


async def test_another_logins_red_pr_is_no_order_until_handed_over_and_draws_no_red_row(home, monkeypatch):
    """Past `ORPHAN_AFTER`, in a repo no team services: no order, no note and no *Inbox row: red PR*; handed over, an
    order and that row, as the org's own; while the login is unread, the org's own gives none either."""
    agent, root, state, read = home
    monkeypatch.setattr(seams, "unserved", lambda r, but=(): [])  # a served repo, with no team
    now = datetime.now(UTC)
    red = {"checks": "red", "failing": ["test"], "red_since": (now - 3 * ORPHAN_AFTER).isoformat()}
    state["open"] = [_pr(5, "mallory", **red)]

    async def orders() -> list[str]:
        read()
        await agent._red_prs(now + timedelta(seconds=1))
        rows = red_pr_rows(agent._repos, [], now)
        got = [o["id"] for o in (agent._repos[root].get("pr_orders") or {}).get("orders") or []]
        assert [f"pr:{r['pr']}" for r in rows] == got
        return got

    assert await orders() == []
    agent.attention_store.handed = {"r#5": {"at": "t", "head": "h"}}
    assert await orders() == ["pr:5"]
    agent.attention_store.handed = {}
    state["open"] = [_pr(5, **red)]
    assert await orders() == ["pr:5"]
    agent._logins.clear()
    state["login"] = None
    assert await orders() == []


@pytest.mark.unit
def test_ao_repo_names_no_lift_outside_the_orgs():
    lift = {"number": 9, "branch": "lift/TD-7/live"}
    assert cli._lifts({"prs": {"open": [lift]}}) == {"TD-7": [9]}
    for over in ({"fork": True}, {"outside": MALLORY}, {"outside": reports.LOGIN_UNREAD}):
        assert cli._lifts({"prs": {"open": [{**lift, **over}]}}) == {}


async def test_a_handed_green_pr_is_an_order_at_the_next_reading_and_on_the_inbox_until_a_team_services_it(
    home, monkeypatch
):
    """TD-3162, §4.4 *What a hand-over gives*: the press's time is the row's stamp, no hour is waited, and the *Inbox
    row: red PR* stands in a repo no team services alone."""
    agent, root, state, read = home
    monkeypatch.setattr(seams, "unserved", lambda r, but=(): [])
    now = datetime.now(UTC)
    at = (now - timedelta(minutes=5)).isoformat()
    state["open"] = [_pr(5, "mallory"), _pr(6)]
    agent.attention_store.handed = {"r#5": {"at": at, "head": "h"}}
    read()
    await agent._red_prs(now)
    (order,) = agent._repos[root]["pr_orders"]["orders"]
    assert (order["id"], order["handed"], order["handed_since"]) == ("pr:5", True, at)
    (row,) = red_pr_rows(agent._repos, [], now)
    assert row["text"] == "r #5 · handed 5m · review and merge it · mallory" and row["at"] == at
    member = {"id": "g1", "name": "g1", "team": "grind", "repo": root}
    assert red_pr_rows(agent._repos, [member], now, cut_over=True) == [] == red_pr_rows(agent._repos, [member], now)
    # an unserved repo: no session works any PR, so no order of any kind
    monkeypatch.setattr(seams, "unserved", lambda r, but=(): ["ledger"])
    await agent._red_prs(now)
    assert agent._repos[root]["pr_orders"]["orders"] == [] == agent._repos[root]["pr_orders"]["person"]


@pytest.mark.unit
def test_the_pages_name_a_handed_pr_and_the_facet_counts_only_a_red_one():
    now = datetime.now(UTC)
    over = {"handed": True, "handed_since": (now - timedelta(hours=2)).isoformat(), "created": now.isoformat()}
    red = {"checks": "red", "failing": ["test"], "red_since": (now - timedelta(days=2)).isoformat()}
    prs = [_pr(5, "mallory", **over), _pr(6, "mallory", **over, **red), _pr(7, "mallory", checks="pending", **over)]
    r = {"name": "r", "root": "/r", "prs": {"open": prs}, "pr_orders": {"orders": [], "held": {"6": ["g1"]}}}
    r["pr_orders"]["orders"] = [workorders.pr_order(prs[0])]
    member = {"id": "g1", "name": "g1", "team": "grind", "repo": "/r"}
    got = {x["number"]: (x["word"], x["what"], x["whose"], x["since"]) for x in teamrun.red_prs(r, [member], now)}
    since = over["handed_since"]
    assert got == {
        5: ("handed", "review and merge it", "nobody's — the grinders' order", since),
        6: ("handed", "test", "held by g1", since),
    }
    assert [x["number"] for x in repo_facet(r, now, fleet=[member])["prs"]["red"]] == [6]
