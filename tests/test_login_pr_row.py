# ruff: noqa: E501 — the fixture rows read as one line each
"""TD-3151, design §4.5a *Inbox row: another login's PR*, §4.5 screen 11 *Review*, §4.4 *Another login's PR is no work
order either*: the person's counted row for a PR another account opened, its **Hand over** (`pr_hand`), its place on a
Queue card, and the Repo page's **<login>'s** and **handed** tags."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import park_ticks, plain_ages, queue_needs, unaged
from test_fork_pr_line import client, fake, fork_row, now, pinned_root, reading, rec

from sessionorc import modes, reports, seams, workorders
from sessionorc.agent_common import RpcError
from sessionorc.client import LocalClient
from shiftlead import teamrun
from shiftlead.ui.inbox import fork_pr_rows, login_pr_rows, red_pr_rows

ROOT = "/r/samscrape"
LINE = "cd /r/samscrape && agent-cadence run precheck.py --pr 901"
WHOSE = "author mallory is not the home's"


def pr(n: int = 901, **kw) -> dict:
    """Another login's open PR, not handed over, as the reading leaves it."""
    row = {"author": "mallory", "outside": WHOSE, "fork": False, "branch": "patch-1", "head": "h1"}
    return fork_row(n, **{**row, "title": "a fix", "precheck_line": LINE.replace("901", str(n)), **kw})


def red() -> dict:
    """Red for three hours as of the call: a time taken at import ages through a long suite."""
    return {"checks": "red", "failing": ["test"], "red_since": (now() - timedelta(hours=3)).isoformat()}


def rows(*prs: dict, fleet=(), **over) -> list[dict]:
    return login_pr_rows({ROOT: {**reading(ROOT, *prs), **over}}, fleet, "kmaster", now())


# -- the reading's line --------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_line_has_no_fork_ok_and_goes_once_handed_over(tmp_path):
    from sessionorc.agent_tick import TickMixin

    root = pinned_root(tmp_path)
    prs = {"open": [pr(1, precheck_line=None), pr(2, outside=reports.LOGIN_UNREAD), pr(3, outside=None, handed=True)]}
    got = {p["number"]: p.get("precheck_line") for p in TickMixin._fork_lines(str(root), prs)["open"]}
    assert got == {1: f"cd '{root}' && agent-cadence run precheck.py --pr 1", 2: None, 3: None}


# -- the row -------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_row_says_whose_it_is_its_state_and_the_line():
    (row,) = rows(pr(), fleet=[rec("g1", ROOT)])
    assert row["text"] == "samscrape #901 · mallory's · CI green"
    assert (row["row"], row["sid"], row["id"]) == ("login_pr", "login_pr:samscrape:901", "login_pr:samscrape:901")
    assert row["url"].endswith("/pull/901/files") and row["subject"] == "another login's PR · samscrape #901"
    assert row["line"] == LINE and "--fork-ok" not in row["line"]
    assert row["hand"]["toast"] == "handed to the sessions" and row["hand"]["title"].endswith("later pushes too")
    (alone,) = rows(pr())
    assert alone["hand"]["title"].endswith(", once a team takes it")
    assert alone["hand"]["toast"] == "handed over: no team services samscrape yet"


@pytest.mark.unit
def test_the_states_conflicting_first_and_a_syncs_reason():
    since = (now() - timedelta(hours=3)).isoformat()
    for kw, want in (
        ({"checks": "red", "failing": ["test", "lint"], "red_since": since}, "red 3h 0m · test, lint"),
        ({"checks": "red", "conflicting": True, "red_since": since}, "conflicting 3h 0m"),
        ({"checks": "pending"}, "checks pending"),
        ({"checks": "not_run"}, "CI never ran"),
        ({"checks": "none"}, "no CI on this head yet"),
        ({"sync": True, "checks": "red", "failing": ["test"]}, "sync · test"),
        ({"sync": True, "checks": "pending"}, "sync · checks pending"),
        ({"sync": True, "sync_why": WHOSE}, f"sync · {WHOSE}"),
    ):
        (row,) = rows(pr(**kw))
        assert row["text"].startswith(f"samscrape #901 · mallory's · {want}"), (kw, row["text"])
    assert rows(pr(conflicting=True))[0]["line"] == "" and rows(pr(prechecked=True))[0]["line"] == ""


@pytest.mark.unit
def test_no_row_for_a_draft_a_fork_the_orgs_own_a_handed_one_or_an_unread_login():
    for kw in ({"draft": True}, {"fork": True, "outside": reports.FORKED}, {"outside": None},
               {"outside": None, "handed": True}, {"outside": reports.LOGIN_UNREAD}):  # fmt: skip
        assert rows(pr(**kw)) == [], kw
    assert fork_pr_rows({ROOT: reading(ROOT, pr())}, [], "kmaster", now()) == []


@pytest.mark.unit
def test_an_unserved_repos_row_has_no_hand_over():
    lacks = {"seams": {"serve": {"ok": False, "lacks": [{"key": "ledger", "words": "without a ledger"}]}}}
    assert seams.unserved(lacks)
    (row,) = rows(pr(), **lacks)
    assert row["hand"] is None


@pytest.mark.unit
def test_a_repo_entry_that_is_no_mapping_is_passed_over_and_the_others_rows_drawn():
    """TD-3238: one bad entry in the reading never takes the Inbox build down; it sorts before and after the good one."""
    repos = {"/r/a-broken": "not a mapping", ROOT: reading(ROOT, pr()), "/r/z-broken": ["nor", "this"]}
    assert [r["sid"] for r in login_pr_rows(repos, [], "kmaster", now())] == ["login_pr:samscrape:901"]


# -- the pages -----------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_inbox_draws_and_counts_the_row_and_the_press_reaches_the_home(tmp_path, monkeypatch):
    root = str(tmp_path / "samscrape")
    calls: list = []
    Fake = fake({root: reading(root, pr())}, [rec("g1", root)])
    real = Fake.call

    async def call(self, method, **kw):
        if method == "pr_hand":
            calls.append(kw)
            return {"repo": kw["repo"], "pr": kw["n"]}
        return await real(self, method, **kw)

    Fake.call = call
    c = client(monkeypatch, tmp_path, Fake)
    html = queue_needs(c)
    drawn = html.split('data-msg="login_pr:samscrape:901"')[1].split('role="alert"')[0]
    assert 'data-act="pr_hand" data-id="person" data-repo="samscrape" data-n="901" data-head="h1"' in drawn
    assert f'data-copy="{LINE.replace("&", "&amp;")}"' in drawn and "/pull/901/files" in drawn
    assert 'data-sid="login_pr:samscrape:901" data-row="login_pr" data-when="1w"' in drawn
    assert "Start session" not in drawn and "qdots" not in drawn
    assert c.get("/api/person/inbox").json()["needs"] == 1
    assert c.post("/api/person/pr_hand", json={"repo": "samscrape", "n": 901, "head": "h1"}).json()["ok"] is True
    assert calls == [{"repo": "samscrape", "n": 901, "head": "h1"}]
    assert c.post("/api/person/pr_hand", json={"repo": "samscrape"}).status_code == 400


@pytest.mark.unit
def test_the_repo_page_tags_whose_it_is_then_handed(tmp_path, monkeypatch):
    root = str(tmp_path / "samscrape")
    long_red = {"checks": "red", "failing": ["test"], "red_since": (now() - timedelta(hours=3)).isoformat()}
    html = unaged(
        client(monkeypatch, tmp_path, fake({root: reading(root, pr(**long_red))}, [rec("g1", root)]))
        .get("/repo/samscrape")
        .text
    )
    assert (
        ">mallory&#39;s</span>" in html and "opened by mallory, not the home&#39;s account: no session works it" in html
    )
    assert "red 3h 0m · its author&#39;s" in html
    assert f'data-copy="{LINE.replace("&", "&amp;")}">Copy</button>' in html and "/pull/901/files" in html
    for kw, tag in (({"checks": "pending"}, ">handed</span>"), ({}, ">handed 2h")):
        own = pr(
            outside=None, handed=True, handed_since=(now() - timedelta(hours=2)).isoformat(), precheck_line=None, **kw
        )
        html = unaged(
            client(monkeypatch, tmp_path, fake({root: reading(root, own)}, [rec("g1", root)]))
            .get("/repo/samscrape")
            .text
        )
        assert tag in html and html.count(">handed") == 1 and "yours, after reading the diff:" not in html


# -- the Queue ----------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_card_is_its_branchs_entrys_else_its_titles():
    from shiftlead.ui.queue import attach, item_home, item_id, item_ref, items_n, want_of

    idx = {"s#TD-010": ("s#TD-10", "s#TD-10"), "s#TD-030": ("s#TD-30", "s#TD-30")}
    e = {"row": "login_pr", "id": "login_pr:s:9", "repo": "s", "pr": 9, "title": "TD-10: a fix", "branch": "TD-030/fix"}
    got = item_home(e, idx)
    assert (got["home"], got["on_row"], got["tied"]) == ("card", "s#TD-30", {"by": "pr", "ref": "s#TD-030"})
    assert item_home({**e, "branch": "patch-1"}, idx)["on_row"] == "s#TD-10"
    assert item_home({**e, "branch": "td-30-td-31"}, idx)["home"] == "notes", "two ids: no one entry waits on it"
    assert item_home({**e, "branch": "td-99"}, idx)["home"] == "notes", "its branch's entry alone, never its title's"
    assert want_of(e, "needs") == "do" and item_ref(e) == "" and item_id(e) == "login PR s#9"
    called: list = []
    out = attach({"needs": [{**e, **got}]}, lambda x, sec: "", start=lambda *a: called.append(a) or {"x": 1}, raw=True)
    (item,) = out["cards"]["s#TD-30"]["needs"]
    assert called == [] and item["repo"] == "s" and items_n({"do": [item]}) == 0


@pytest.mark.unit
def test_ao_prints_the_row_as_a_login_pr():
    from shiftlead.cardtext import _card_item_lines

    row = {"row": "login_pr", "title": "a fix", "text": "s #9 · mallory's · CI green"}
    got = _card_item_lines({"item": "login PR s#9", "on_row": "s#TD-30", "row": row}, cut=True)
    assert got == ["  login PR s#9 · login PR · on s#TD-30", "    a fix", "    s #9 · mallory's · CI green"]


@pytest.mark.unit
def test_on_a_card_hand_over_is_the_bars_first_slot_never_outlined():
    from test_queue_answer_bar import RIGHT, card, slots

    (e,) = rows(pr())
    html = card(e, "do")
    assert slots(html) == ["Hand over", RIGHT, "Copy", "Open"] and "qdots" not in html
    assert "rec" not in html.split('data-act="pr_hand"')[0].rsplit("<button", 1)[1]
    assert slots(card({**e, "hand": None, "line": ""}, "do")) == [RIGHT, "Open"]


@pytest.mark.unit
def test_on_a_card_it_says_whose_its_state_and_yours_to_read():
    from test_queue_answer_bar import card

    for kw, state in (
        ({}, "CI green"),
        (red(), "red 3h 0m · test"),
        ({"sync": True, "checks": "pending"}, "sync · checks pending"),
    ):
        (e,) = rows(pr(**kw))
        html = plain_ages(card(e, "do")).replace("&#39;", "'")
        assert f'<div class="body">#901 mallory\'s — {state}, yours to read — a fix</div>' in html, kw
        assert e["text"] not in html, "the Inbox row's words are the Inbox's"
    assert LINE.replace("&", "&amp;") in card(rows(pr())[0], "do")


# -- the press ----------------------------------------------------------------------------------------------


@pytest.fixture
async def home(agent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(seams, "unserved", lambda r, but=(): ["no ledger"] if r.get("bare") else [])
    agent._repos = {
        ROOT: reading(
            ROOT,
            pr(**red()),
            pr(902, outside=None),
            pr(903, fork=True, outside=reports.FORKED),
            pr(904, outside=reports.LOGIN_UNREAD),
        )
    }
    return agent


async def test_a_red_one_nobody_services_has_this_row_alone_then_the_red_row_once_handed_over(home):
    async def drawn() -> tuple[list, list]:
        await home._red_prs(now())
        return (
            [r["pr"] for r in login_pr_rows(home._repos, [])],
            [r["pr"] for r in red_pr_rows(home._repos, []) if r["pr"] == 901],
        )

    assert await drawn() == ([901], [])
    async with LocalClient() as person:
        got = await person.call("pr_hand", repo="samscrape", n=901, head="h1")
    assert got["pr"] == 901 and got["head"] == "h1"
    kept = json.loads(Path(home.attention_store.path).read_text())["handed"]
    assert kept == {"samscrape#901": {"at": got["at"], "head": "h1"}}
    row = home._repos[ROOT]["prs"]["open"][0]
    assert "outside" not in row and "precheck_line" not in row and row["handed_since"] == got["at"]
    assert workorders.is_handed_order(row) and home._repos_fresh is True, "the next tick reads the PRs again"
    assert await drawn() == ([], [901])
    async with LocalClient() as person:  # a second press leaves the first's line
        assert (await person.call("pr_hand", repo="samscrape", n=901, head="h2"))["head"] == "h1"
        home._repos[ROOT]["prs"]["open"][0] = pr(**red())  # a pass begun before the press lands the old word over it
        assert await drawn() == ([901], [])
        again = await person.call("pr_hand", repo="samscrape", n=901, head="h2")
    assert (again["at"], again["head"]) == (got["at"], "h1")
    assert json.loads(Path(home.attention_store.path).read_text())["handed"] == kept
    assert await drawn() == ([], [901]), "and the row leaves again"


async def test_a_hand_over_another_home_is_to_take_is_refused_naming_it(home, monkeypatch):
    monkeypatch.setattr(home, "_homes_root", lambda _repo: ROOT)
    home._repos[ROOT]["homes"] = {"elsewhere_prs": {"901": "beta"}}
    assert login_pr_rows(home._repos, []) == []
    with pytest.raises(RpcError, match="press it on beta"):
        await home.rpc_pr_hand("samscrape", 901, "h1")


async def test_the_press_is_the_persons_and_another_logins_in_a_served_repo(home):
    with pytest.raises(RpcError, match="cannot hand a pull request over: a person's own act"):
        await home.rpc_pr_hand("samscrape", 901, "h1", caller="ao-samscrape-g1")
    for n, why in (
        (902, "the org's own"),
        (903, "a fork's"),
        (904, "login is unread: try again"),
        (999, "is not among the open"),
    ):
        with pytest.raises(RpcError, match=why):
            await home.rpc_pr_hand("samscrape", n, "h1")
    with pytest.raises(RpcError, match="no repo this home reads"):
        await home.rpc_pr_hand("other", 901)
    home._repos = {ROOT: {**home._repos[ROOT], "bare": True}}
    with pytest.raises(RpcError, match="no team can take a pull request of this repo"):
        await home.rpc_pr_hand("samscrape", 901, "h1")
    assert home.attention_store.handed == {}
    assert "pr_hand" in modes.HOME_EDITS and "pr_hand" in modes.FORWARDED


async def test_a_snooze_of_the_row_is_taken(home):
    async with LocalClient() as person:
        got = await person.call("attention_snooze", id="login_pr:samscrape:901", kind="login_pr", until="2030-01-01")
    assert got["row"] == "login_pr:samscrape:901|login_pr"


@pytest.mark.unit
def test_its_authors_past_the_bound():
    red = pr(red_since=(now() - timedelta(hours=3)).isoformat(), checks="red", draft=True)
    assert [x["whose"] for x in teamrun.red_prs(reading(ROOT, red), [rec("g1", ROOT)], now())] == [teamrun.FORK_WHOSE]


def test_a_collaborators_pr_another_home_asks_about_has_no_row_here():
    over = {"homes": {"elsewhere_prs": {"901": True}}}
    assert [r["pr"] for r in rows(pr(901), pr(902), **over)] == [902]
