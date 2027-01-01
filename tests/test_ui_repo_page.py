# ruff: noqa: E501 — the fixture rows read as one line each
"""TD-176 slice 5, design §4.5 screen 11 *Repo*: the servicing team's three facets, then Open PRs,
Technical debt, Waiting on you and Doing — and a page for a registered repo no team services."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import unaged
from fastapi.testclient import TestClient
from markupsafe import Markup

pytestmark = pytest.mark.unit


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


NOW = datetime.now(UTC)


def reading(root: str) -> dict:
    return {
        "name": "samscrape",
        "root": root,
        "remote": "git@github.com:eye/samscrape.git",
        "ledger": {
            "path": "docs/technical_debt.md",
            "entries": [
                {"id": "TD-301", "title": "recover stuck notices", "for_page": "pickable", "priority": "high", "owner": "grinder"},
                *(
                    {"id": f"TD-3{n}", "title": f"entry {n}", "for_page": "pickable", "priority": "medium", "owner": "grinder"}
                    for n in range(10, 15)
                ),
                {
                    "id": "TD-283",
                    "title": "decide the trail rows",
                    "for_page": "for-you",
                    "priority": "low",
                    "owner": "paul",
                    "blocked_by": ["TD-200", "decision (Paul)"],
                },
            ],
            "by_priority": {"high": 1, "medium": 5, "low": 1},
            "by_kind": {"pickable": 6, "design": 0, "for-you": 1, "other": 0},
        },
        "prs": {
            "open": [
                {"number": 805, "title": "docs: the cadence week", "created": _iso(NOW - timedelta(days=3)), "author": "eye", "branch": "docs", "url": "https://x/805"},
                {"number": 811, "title": "TD-301: recover", "created": _iso(NOW - timedelta(days=2)), "author": "eye", "branch": "td301", "url": "https://x/811", "draft": True},
            ],
            "windows": {w: {"opened": 1, "closed": 1} for w in ("day", "week", "month")},
        },
        "at": _iso(NOW),
    }  # fmt: skip


def fake(repos, fleet, doing=None, inbox=None):
    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":  # a seat's sent mail is keyed `<id>/sent`
                key = f"{kw.get('id')}/sent" if kw.get("sent") else kw.get("id")
                return (inbox or {}).get(key, {"entries": []})
            return {
                "repos": repos,
                "doing_log": doing or {},
                "list": fleet,
                "usage": {},
                "host": {"name": "kmaster"},
            }.get(method, {})

    return Fake


def rec(sid, root, **kw):
    return {
        "id": sid,
        "name": sid,
        "state": "working",
        "kind": "agent",
        "team": "grind",
        "repo": root,
        "dir": root,
        "unattended": True,
        **kw,
    }


def client(monkeypatch, tmp_path, Fake):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    return TestClient(ui.create_app())


def test_the_repo_page_draws_the_facets_and_the_four_lists(tmp_path, monkeypatch):
    root = str(tmp_path / "samscrape")
    fleet = [
        rec("tdgrind-1", root, git={"branch": "td301"}, progress=[{"ref": "TD-301", "status": "claimed", "pr": 811}]),
        rec("techlead-1", root, state="exited", role="techlead"),
        rec("ui-reader-1", root, role="ui-reader", seat={"trigger": "asks"}),  # a seat at work is read too
    ]
    doing = {
        "grind": [
            {"id": "tdgrind-1", "text": "pushing the branch", "at": _iso(NOW)},
            {"id": "techlead-1", "text": "read #805", "at": _iso(NOW)},
        ]
    }
    # the standing is the reading's `pr_orders.reads` (TD-704), aged against the clock when the page renders
    r = reading(root)
    r["pr_orders"] = {
        "reads": {
            "811": [
                {"id": "m-a", "to": "ui-reader-1", "at": _iso(NOW - timedelta(hours=1)), "state": "answered",
                 "verdict": "pass", "again": False},
                {"id": "m-b", "to": "techlead-1", "at": _iso(datetime.now(UTC) - timedelta(minutes=40)),
                 "state": "open", "verdict": "", "again": False},
            ],
            "805": [{"id": "m-c", "to": "techlead-1", "at": _iso(NOW), "state": "answered", "verdict": "pass",
                     "again": False}],
        }
    }  # fmt: skip
    c = client(monkeypatch, tmp_path, fake({root: r}, fleet, doing))
    html = unaged(c.get("/repo/samscrape").text)
    assert 'class="tsum"' in html and "Technical debt (7 open)" in html  # the team's facets
    # Review (the board's, TD-903): newest last, the author the member whose branch it is, draft, the standing
    prs = html[html.index('id="prs"') : html.index('id="completed"')]
    assert prs.index("#805") < prs.index("#811")
    assert 'href="/focus/tdgrind-1">tdgrind-1</a>' in prs and ">draft<" in prs
    # each reader named, its answer's verdict said (§4.9c *What this replaces*, the first shape's "What is shown",
    # TD-315 slice 5b)
    assert (
        '"tag wait">passed by ui-reader-1 · waiting on techlead-1 · 40m<' in prs
        and '"tag done">passed by techlead-1<' in prs
    )
    # the board (TD-903): the claimed row first in Build with its holder's doing line, the five queued after
    # it; TD-283 waits on the person, so it is For you's, drawn as the Inbox's ledger row
    build = html[html.index('id="col-build"') : html.index('id="prs"')]
    assert "held by tdgrind-1" in build and build.index("TD-301") < build.index("TD-310")
    assert '<div class="meta bdoing">tdgrind-1 · pushing the branch</div>' in build
    foryou = html[html.index('id="col-foryou"') : html.index('id="col-design"')]
    assert 'id="TD-283"' in foryou and "ledger · yours" in foryou and "TD-283" not in build
    # Doing: the chips and the rows
    assert 'data-who="tdgrind-1"' in html and "all (2)" in html and "pushing the branch" in html
    # the part is the same content without the chrome, for the page's re-read
    part = c.get("/repo/samscrape?part=1").text
    assert "<html" not in part and 'id="board"' in part and "Review" in part


def test_a_repo_no_team_services_has_its_repo_facet_alone_and_an_unknown_one_is_404(tmp_path, monkeypatch):
    root = str(tmp_path / "samscrape")
    c = client(monkeypatch, tmp_path, fake({root: reading(root)}, []))
    html = c.get("/repo/samscrape").text
    assert "no team services this repo" in html and "Answer needed" not in html
    assert "Technical debt (7 open)" in html
    assert c.get("/repo/nope").status_code == 404


def test_the_ledger_lists_sort_by_priority_then_id_and_the_chips_count():
    from shiftlead.ui.app import doing_chips, ledger_lists, pr_standing

    lists = {x["key"]: x for x in ledger_lists(reading("/r"), [])}
    assert [e["id"] for e in lists["pickable"]["rows"]][:2] == ["TD-301", "TD-310"] and lists["pickable"]["fold"] == 2
    assert lists["design"]["rows"] == []
    rows = [{"name": "a"}, {"name": "b"}, {"name": "a"}]
    assert [(c["label"], c["n"]) for c in doing_chips(rows)] == [("all", 3), ("a", 2), ("b", 1)]
    got = pr_standing({"5": [{"id": "m", "to": "tl", "at": _iso(NOW), "state": "closed"}]}, {}, NOW)
    assert got == {}  # an ask closed unanswered stands for nothing


def test_a_team_given_the_repo_with_nothing_live_keeps_its_facets(tmp_path, monkeypatch):
    """Review of slice 5: a team the definitions assign to the repo, all its sessions exited, is
    still the servicing team — the header and the facets agree, and its claims and feed stand."""
    root = str(tmp_path / "samscrape")
    fleet = [rec("g1", root, state="exited", progress=[{"ref": "TD-301", "status": "claimed", "pr": 811}])]
    doing = {"grind": [{"id": "g1", "text": "stopped for the night", "at": _iso(NOW)}]}
    c = client(monkeypatch, tmp_path, fake({root: reading(root)}, fleet, doing))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(
        ui, "repo_teams", lambda org, host, switched=None: {str(tmp_path.joinpath("samscrape").resolve()): "grind"}
    )
    html = c.get("/repo/samscrape").text
    assert "serviced by" in html and "no team services this repo" not in html
    assert "TDs in motion (1)" in html and "stopped for the night" in html and "Technical debt (7 open)" in html


def test_a_live_check_row_says_whether_its_build_is_live(tmp_path, monkeypatch):
    """TD-323 slice 2 (design §4.9b *A live check is a grinder's once its build is live*): a live
    check whose build is live is marked *live check* with its build's PR, one whose build is not says
    it waits, both on the *live check* list (TD-418); a build's row says neither."""
    root = str(tmp_path / "samscrape")
    r = reading(root)
    r["ledger"]["entries"] += [
        {"id": "TD-320", "title": "check the lane", "for_page": "live-check", "priority": "high", "owner": "grinder", "kind": "live-check", "built": [1051], "live": "yes"},
        {"id": "TD-321", "title": "check the slices", "for_page": "live-check", "priority": "low", "owner": "grinder", "kind": "live-check", "built": [1060, 1061], "live": "no"},
    ]  # fmt: skip
    c = client(monkeypatch, tmp_path, fake({root: r}, []))
    # eight queued in Build: seven sent, the eighth (TD-321, Low) by the column's read (TD-903)
    assert "+1 more up next" in c.get("/repo/samscrape").text
    html = c.get("/repo/samscrape?open=build:queued").text
    row = html[html.index('id="TD-320"') :]
    assert row[: row.index("</div>")].count("· live check #1051</span>") == 1
    # both in Build, the column whose lane takes free-pick, its heading saying the kinds (TD-903)
    build = html[html.index('id="col-build"') : html.index('id="prs"')]
    assert 'id="TD-320"' in build and 'id="TD-321"' in build and "build · live check" in build
    row = html[html.index('id="TD-321"') :]
    assert "· waits for its build to be live #1060 #1061</span>" in row[: row.index("</div>")]
    row = html[html.index('id="TD-301"') :]
    assert "live" not in row[: row.index("</div>")]


@pytest.mark.first_shape
def test_the_count_line_carries_the_lanes_line_of_each_team_servicing_the_repo(tmp_path, monkeypatch):
    """§4.5 screen 11 (§4.4 *In a team's lanes*, TD-361): the Technical debt heading's count line has
    its lanes line once per team servicing the repo, from the one reader; the lists are not split."""
    root = str(tmp_path / "samscrape")
    r = reading(root)
    for x in r["ledger"]["entries"]:
        x["pickable"] = "yes"
    fleet = [rec("tdgrind-1", root, lane=["free-pick", "owner:grinder"])]
    c = client(monkeypatch, tmp_path, fake({root: r}, fleet))
    html = c.get("/repo/samscrape").text
    debt = html[html.index('id="debt"') :]
    line = debt[debt.index('class="meta laneline"') :].split("</div>")[0]
    assert "in grind's lanes: " in line and 'href="#debt-pickable"' in line
    assert debt.count('class="meta laneline"') == 1
    fleet[0].pop("lane")
    assert 'class="meta laneline"' not in c.get("/repo/samscrape").text  # no lane on any record: none drawn


def _held_elsewhere(tmp_path):
    """TD-364: a grind member out of work on `[free-pick, owner:grinder]`, and a live record of the
    same repo in another team holding every grinder entry claimed."""
    root = str(tmp_path / "samscrape")
    r = reading(root)
    for x in r["ledger"]["entries"]:
        x.update(pickable="yes", kind="build")
    ids = [x["id"] for x in r["ledger"]["entries"] if x["owner"] == "grinder"]
    oow = {"at": _iso(NOW), "why": "nothing pickable"}
    fleet = [
        rec("g1", root, state="idle", lane=["free-pick", "owner:grinder"], out_of_work=oow),
        rec("h1", root, team="other", progress=[{"ref": i, "status": "claimed"} for i in ids]),
    ]
    return root, r, fleet


@pytest.mark.first_shape
def test_the_team_card_reads_what_is_held_across_the_fleet_not_its_members_alone(tmp_path, monkeypatch):
    """§4.4 *In a team's lanes* (TD-361, TD-364): what is held is read from every live record of the
    repo, so a member out of work is not warned for entries a record outside its team holds — through
    `team_groups`, the card's own caller; with nobody holding them it is."""
    root, r, fleet = _held_elsewhere(tmp_path)
    c = client(monkeypatch, tmp_path, fake({root: r}, fleet))
    html = c.get("/repo/samscrape").text
    assert "in grind's lanes: " in html and "lanewarn" not in html
    fleet[1]["progress"] = []
    assert "g1</a> out of work with 6 in its lane" in c.get("/repo/samscrape").text


ORDER = {
    "id": "board:1a2b3c4d",
    "title": "Keep the nightly backup?",
    "priority": "High",
    "for_page": "pickable",
    "pickable": "yes",
    "work_order": True,
    "decided": {"text": "keep", "date": "2026-10-03"},
    "refs": ["TD-777"],
}


@pytest.mark.parametrize(
    "before", [pytest.param(True, marks=pytest.mark.first_shape, id="first"), pytest.param(False, id="switched")]
)
def test_a_decided_board_line_is_first_in_pickable_with_its_answer_and_who_holds_it(tmp_path, monkeypatch, before):
    """TD-384 slice 2 (§4.5a *Repo page: decided lines*): a work order heads the *pickable* list —
    `board:<key>`, its head text, *decided <answer> · <date>*, *pickable by <team>* or *held by* —
    is counted in the kind bar's *pickable* and the lanes line, and not in the priorities."""
    from shiftlead.ui.app import ledger_lists, repo_facet

    root = str(tmp_path / "samscrape")
    r = {**reading(root), "work_orders": {"orders": [ORDER]}}
    lists = {
        x["key"]: x for x in ledger_lists(r, [], {"grind": {"orders": ["board:1a2b3c4d"], "pickable": ["TD-301"]}})
    }
    first = lists["pickable"]["rows"][0]
    assert (first["id"], first["pickable_by"], first["held"]) == ("board:1a2b3c4d", ["grind"], "")
    assert [e["id"] for e in lists["pickable"]["rows"][1:3]] == ["TD-301", "TD-310"]
    held = ledger_lists(r, [{"ref": "board:1a2b3c4d", "members": [{"name": "g1"}]}])
    assert held[0]["rows"][0]["held"] == "g1"
    # the ledger unread: the order still draws, and says nothing of lanes nobody could read
    unread = {**r, "ledger": {**r["ledger"], "entries": None}}
    (order,) = ledger_lists(unread, [], {})[0]["rows"]
    assert order["id"] == "board:1a2b3c4d" and order["pickable_by"] is None
    facet = repo_facet(r, NOW)["ledger"]
    assert {b["key"]: b["n"] for b in facet["kind"]}["pickable"] == 6  # a work order is in no kind (TD-3487)
    assert sum(b["n"] for b in facet["priority"]) == 7  # the ledger's own seven, the order not among them

    fleet = [rec("g1", root, lane=["free-pick"])]
    c = client(monkeypatch, tmp_path, fake({root: r}, fleet))
    html = c.get("/repo/samscrape").text
    debt = html[html.index('id="debt"') :]
    assert debt.index("board:1a2b3c4d") < debt.index("TD-301")
    assert "decided keep · 2026-10-03" in debt
    if not before:  # who takes it by lane, and the lanes line, are the first shape's
        return
    assert "pickable by grind" in debt
    # the lanes line: six pickable and no work order among them (TD-3487): the ledger's six by owner
    assert "6 pickable · 0 in grind&#39;s lanes · grinder 6" in re.findall(r"\d+ pickable · [^<\"]*", html)


@pytest.mark.parametrize(
    "before", [pytest.param(True, marks=pytest.mark.first_shape, id="first"), pytest.param(False, id="switched")]
)
def test_a_designs_answer_is_drawn_for_its_designer_from_the_stored_order(tmp_path, monkeypatch, before):
    """TD-1705 step 4 (§4.5a *Repo page: decided lines*): a decided line whose stored order the join routed to the
    `design-first` lanes reads its fields there — *pickable by <team>* from the lanes, which take it by its `for`,
    and *for <designer>*, the record's name — never re-derived from the board."""
    from shiftlead.ui.app import ledger_lists

    root = str(tmp_path / "samscrape")
    routed = {**ORDER, "lane": "design-first", "design": "TD-301", "owner": "designer", "for": "ao-d1"}
    r = {**reading(root), "work_orders": {"orders": [routed]}}
    first = ledger_lists(r, [], {"grind": {"orders": ["board:1a2b3c4d"]}}, NOW, {"ao-d1": "designer-1"})[0]["rows"][0]
    assert (first["id"], first["pickable_by"], first["for_name"]) == ("board:1a2b3c4d", ["grind"], "designer-1")
    assert ledger_lists(r, [], None, NOW)[0]["rows"][0]["for_name"] == "ao-d1"  # no name known: the address
    assert "for_name" not in ledger_lists({**r, "work_orders": {"orders": [ORDER]}}, [], None, NOW)[0]["rows"][0]
    fleet = [rec("g1", root, lane=["free-pick"]), {**rec("ao-d1", root, lane=["design-first"]), "name": "designer-1"}]
    html = client(monkeypatch, tmp_path, fake({root: r}, fleet)).get("/repo/samscrape").text
    debt = html[html.index('id="debt"') :]
    assert "for designer-1" in debt
    if before:  # *pickable by <team>* is read from the lanes
        assert "pickable by grind" in debt


def test_a_claimed_work_order_is_in_motion_with_the_lines_head_text():
    """TD-384 slice 2: the team card's TDs in motion draws a claim on `board:<key>` as any reference."""
    from shiftlead.ui.app import motion_rows

    r = {**reading("/r"), "work_orders": {"orders": [ORDER]}}
    m = rec("g1", "/r", progress=[{"ref": "board:1a2b3c4d", "status": "claimed"}])
    (row,) = motion_rows([m], r)
    assert motion_rows([m], {**r, "ledger": {"entries": None}})[0]["title"] == "Keep the nightly backup?"
    assert (row["ref"], row["title"], row["stage"], row["priority"]) == (
        "board:1a2b3c4d",
        "Keep the nightly backup?",
        "session",
        "high",
    )


def test_the_repo_page_draws_a_stopped_teams_card_as_the_org_draws_it(tmp_path, monkeypatch):
    """TD-740 (§4.5 screen 11, in place of TD-476): the page draws the team's whole card by the Org's
    partials, so a stopped team's card draws only the facets that hold something, as on the Org (TD-418)
    — its header still there — and the repo's facet shown once, on its line."""
    root = str(tmp_path / "samscrape")
    fleet = [rec("g1", root, state="exited")]
    from shiftlead.ui import org as uiorg

    c = client(monkeypatch, tmp_path, fake({root: reading(root)}, fleet))
    from shiftlead.ui import app as ui

    (g,) = ui.team_groups([{**fleet[0], "rank": 1}], (), {root: reading(root)}, {})
    assert uiorg.drawn_facets(g["summary"]) == ["repo"]  # the card's: the repo alone holds something
    html = c.get("/repo/samscrape").text
    assert "serviced by" in html
    top = html[html.index('id="groups"') : html.index('id="repolists"')]
    # the Repo facet on the line, and in the team's summary as the making draws it, hidden by the style (TD-4830)
    assert 'class="rline' in top and top[: top.index("<section")].count('class="facet frepo"') == 1
    assert 'data-key="team:grind"' in top and 'class="row gap wrap ghead"' in top  # the team's card, its header
    assert "TDs in motion (0)" not in top and '<span class="kind">Doing</span>' not in top


def test_the_warnings_draw_under_the_title_and_each_lack_in_place_of_technical_debt(tmp_path, monkeypatch):
    """TD-591 slice 2, TD-1011 (§4.5a *Repo page: missing seams*): from the repo facts' `seams` alone — each
    warning under the title, and each lack that leaves the repo unserved one warning line where Technical
    debt was, its cure drawn as code."""
    root = str(tmp_path / "samscrape")
    cure = f"`ao repo add {root} --adopt`"
    r = reading(root)
    r["seams"] = {
        "ledger": {"path": "docs/technical_debt.md", "state": "absent", "major": None, "entries": None, "why": "no ledger"},
        "board": {"state": "defaulted", "value": "docs/user_attention.md"},
        "worktree_setup": {"state": "absent", "value": None},
        "serve": {"ok": False, "lacks": [
            {"key": "gate", "words": f"unserved: no gate (no scripts/check_cadence.py) — {cure}"},
            {"key": "ledger", "words": f"unserved: no ledger at docs/technical_debt.md — {cure}"},
        ]},
        "warnings": ["no worktree setup"],
    }  # fmt: skip
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    seams = html[html.index('id="seams"') : html.index('id="groups"')]
    assert re.findall(r'class="seamline">([^<]*)<', seams) == ["no worktree setup"]
    # each lack, its cure as code, is the warning in place of the ledger's part; Review and Merged stand (TD-903)
    debt = html[html.index('id="debt"') : html.index('id="prs"')]
    assert re.findall(r'class="unservedline">(.*?)</div>', debt) == [
        f"unserved: no gate (no scripts/check_cadence.py) — <code>ao repo add {root} --adopt</code>",
        f"unserved: no ledger at docs/technical_debt.md — <code>ao repo add {root} --adopt</code>",
    ]
    assert "Technical debt" not in debt and "TD-301" not in debt
    r["seams"] = {**r["seams"], "ledger": {"path": "docs/technical_debt.md", "state": "ok", "major": 1, "entries": 7, "why": None}, "serve": {"ok": True, "lacks": []}, "warnings": []}  # fmt: skip
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    assert 'id="seams"' not in html and 'id="unserved"' not in html and "TD-301" in html
    # a vendored ledgerboard at another release than the wheel's is one more line there (TD-1013)
    r["seams"] = {**r["seams"], "ledgerboard": {"release": "1.2", "wheel": "1.3"}}
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    seams = html[html.index('id="seams"') : html.index('id="groups"')]
    assert re.findall(r'class="seamline">([^<]*)<', seams) == ["ledgerboard v1.2 here, v1.3 in this build"]


def test_the_repo_pages_for_you_draws_the_entries_with_no_number_yet(tmp_path, monkeypatch):
    """§4.5 screen 11 *For you* (TD-4093): a moved repo's entry with no number yet that waits on the person is in the
    column by its title, with no number yet and no press; one put off is drawn and counted nowhere."""
    root = str(tmp_path / "samscrape")

    def loose(n: int, title: str, **need) -> dict:
        nid = f"unnumbered/2026-12-0{n}-deadbeef.md"
        return {"title": title, "need": {"id": nid, "person": "paul", "kind": "step", "state": "now", **need}}

    r = reading(root)
    r["ledger"]["unnumbered"] = [loose(1, "Buy the thing"), loose(2, "Post the letter")]
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    foryou = html.split('id="col-foryou"')[1].split('class="bcol"')[0]
    assert foryou.index('id="TD-283"') < foryou.index("Buy the thing") < foryou.index("Post the letter")
    assert foryou.count("no number yet</span>") == 2
    assert '<span class="meta bcount">3</span>' in foryou, "they are in the column's count"
    for row in foryou.split('data-msg="ledger:samscrape:unnumbered/')[1:]:
        foot = row[row.index("mfoot") :]
        assert "data-act=" not in foot and ">Open</a>" not in foot, "no press, and no link to this same page"
    # alone, and put off: drawn, counted nowhere, and the column does not read *nothing here*
    r["ledger"]["entries"] = []
    r["ledger"]["unnumbered"] = [loose(1, "Buy the thing", state="waiting", asks_again="2999-01-01")]
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    foryou = html.split('id="col-foryou"')[1].split('class="bcol"')[0]
    assert "Buy the thing" in foryou and '<span class="meta bcount">0</span>' in foryou
    assert "nothing here" not in foryou


def test_the_repo_pages_for_you_row_carries_its_signature_and_a_failed_press_line(tmp_path, monkeypatch):
    """The Repo page's For you rows are laid as the Inbox's are (§4.4 *A press is an operation*, TD-3193): each row
    carries its `data-sig`, and a failed operation on its entry draws its line there, as on every other page."""
    from sessionorc import queue as queue_mod

    root = str(tmp_path / "samscrape")
    op = {"id": "op-lift-1", "state": "failed", "root": root, "target": f"ledger:{queue_mod.qid('samscrape', 'TD-283')}",
          "words": "lift", "error": "the ledger moved", "sent": True, "was": "", "actor": "person",
          "ended": _iso(NOW)}  # fmt: skip
    base = fake({root: reading(root)}, [])

    class WithOps(base):
        async def call(self, method, **kw):
            if method == "ops":
                return {"ops": [op]} if kw.get("failed") else {"ops": []}
            return await super().call(method, **kw)

    html = client(monkeypatch, tmp_path, WithOps).get("/repo/samscrape").text
    foryou = html[html.index('id="col-foryou"') : html.index('id="col-design"')]
    row = foryou[foryou.index('data-msg="') :]
    assert 'data-sig="' in foryou, "the row's signature, which a press sends as `was`"
    assert 'data-op="op-lift-1"' in foryou and "Hold not lifted: the ledger moved." in row
    # with no failed operation the row carries its signature and no line
    html = client(monkeypatch, tmp_path, base).get("/repo/samscrape").text
    foryou = html[html.index('id="col-foryou"') : html.index('id="col-design"')]
    assert 'data-sig="' in foryou and "data-op=" not in foryou


def test_the_band_of_other_homes_says_each_home_and_why_a_press_is_off():
    """§4.5a *Repo page: other homes*, TD-3960."""
    from shiftlead.ui.repo import homes_band

    band = {
        "homes": [
            {"id": "b", "name": "beta", "this": True, "teams": {"bo": "stopped"}, "entries": 1, "login": "heather"},
            {"id": "a", "name": "alpha", "teams": {"ao": "started"}, "entries": 2, "shared": True, "login": "paul",
             "seen": _iso(NOW - timedelta(minutes=12))},
        ],
        "accounts_differ": True,
        "share_blocked": "start a team on x here first",
        "take_blocked": {"a": "no team here"},
        "unlisted": ["ghost"],
        "unlisted_entries": 1,
    }  # fmt: skip
    this, other, unlisted = homes_band({"homes": {"band": band}}, NOW)["lines"]
    assert this["facts"] == ["this home", "bo (stopped)", "1 entry", "account heather"]
    assert this["share"] == "start a team on x here first" and "take" not in this
    assert Markup(other["facts"][0]).striptags() == "seen 12m ago"
    assert other["facts"][1:] == ["ao", "2 entries", "account paul", "does the shared work"]
    assert other["take"] == "a" and other["blocked"] == "no team here"
    assert unlisted["take"] == "unlisted" and unlisted["facts"] == ["ghost", "1 entry"]
    assert homes_band({"homes": {}}, NOW) is None


def test_the_homes_routes_ask_the_agent_for_the_preview_and_the_act(tmp_path, monkeypatch):
    calls: list[tuple[str, dict]] = []

    class Fake(fake({}, [])):
        async def call(self, method, **kw):
            calls.append((method, kw))
            return {"preview": {"lines": ["x"]}} if method == "repo_homes" else {"change": "done"}

    c = client(monkeypatch, tmp_path, Fake)
    assert c.get("/api/repos/samscrape/homes", params={"take_over": "a", "to": "bo"}).json() == {"lines": ["x"]}
    assert calls[-1] == ("repo_homes", {"repo": "samscrape", "take_over": "a", "to": "bo"})
    for body, act in (
        ({"act": "shared_here"}, {"shared_here": True}),
        ({"act": "take_over", "take_over": "a", "to": "bo"}, {"take_over": "a", "to": "bo"}),
    ):
        assert c.post("/api/repos/samscrape/homes", json=body).status_code == 200
        method, kw = calls[-1]
        assert method == "repo_homes_act" and {k: kw[k] for k in act} == act and kw["repo"] == "samscrape"
