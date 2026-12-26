"""TD-2604, design §4.9e *What decides which shape runs*, §4.4 *An entry no lane takes is marked* and *A stale team*
(TD-1573's re-read): after the cut-over a repo file's `teams:` block adds no team and `ao org check` notes it; no
entry is marked *no lane*, nothing draws it and no note is sent; a stale team reads the teams `settings.yml` holds;
and the Sessions page's Teams strip reads the switched teams. Each is tested with the marker set and unset."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from sessionorc import hosts, ledger, no_lane, paths, teamstore
from sessionorc.models import Session
from shiftlead import cli, orgcheck
from shiftlead import org as orgmod
from shiftlead.ui import common, uiconf
from shiftlead.ui import org as org_ui
from shiftlead.ui import repo as repo_ui

pytestmark = pytest.mark.unit

DESIGNER = ["design-first", "owner:designer"]


@pytest.fixture(params=[True, False], ids=["cut-over", "before"])
def off(request, monkeypatch) -> bool:
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: request.param)
    return request.param


def _repo(tmp_path: Path, name: str = "sam", team: str = "sam-grind") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True)
    member = {"role": "grinder", "profile": "grind-ask"}  # a profile profiles.yml lacks: a start's refusal
    (repo / ".shiftlead.yml").write_text(yaml.safe_dump({"teams": {team: {"members": [member]}}}))
    return repo


def _org(tmp_path: Path, **extra) -> orgmod.Org:
    f = tmp_path / "org.yml"
    f.write_text(yaml.safe_dump({"projects": {}, **extra}))
    return orgmod.load(f)


# ── 1. a repo file's teams block ─────────────────────────────────────────────────────────────────


def test_a_repo_files_teams_block_adds_no_team_after_the_cut_over(tmp_path, off):
    repo = _repo(tmp_path)
    agg, notes = orgmod.with_repos(_org(tmp_path), [repo])
    assert notes == []
    assert ("sam-grind" in agg.teams) is not off


def test_ao_org_check_notes_the_left_over_block_and_does_not_check_it(tmp_path, off):
    repo = _repo(tmp_path)
    agg, notes = orgmod.with_repos(_org(tmp_path), [repo])
    got = orgcheck.check(agg, notes, hosts.local_host().name, [str(repo)], [], settings={})
    left = [w for w in got["warnings"] if orgcheck.LEFT_OVER in w]
    if off:
        assert left == [f"{repo}: {orgcheck.LEFT_OVER}"]  # a note, never a lack
        assert not any("sam-grind" in line for line in got["lacks"]), "the block is not checked"
    else:
        assert left == []
        assert any("sam-grind" in line for line in got["lacks"]), "before, its definition is checked as ever"


# ── 2. the mark on the home ──────────────────────────────────────────────────────────────────────


def _e(tid: str) -> dict:
    return {
        "id": tid, "for_page": "design", "kind": "design-first", "owner": "techlead", "pickable": "yes",
        "blocked_by": [], "priority": "Medium",
    }  # fmt: skip


def _led(*ents: dict) -> dict:
    got = list(ents)
    return {
        "path": "docs/ledger",
        "entries": got,
        "by_kind": {k: sum(1 for e in got if e["for_page"] == k) for k in ledger.KINDS},
        "needs_team": [],
    }


def _registered(tmp_path: Path) -> str:
    root = tmp_path / "repo"
    root.mkdir()
    reg = hosts.default_repos_registry()
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(f"{root}\n")
    return str(root)


@pytest.mark.parametrize("cut", [True, False], ids=["cut-over", "before"])
async def test_nothing_is_marked_or_noted_and_no_clock_is_written_after_the_cut_over(agent, tmp_path, monkeypatch, cut):
    from conftest import park_ticks

    await park_ticks(agent)
    agent._first_shape_off = cut
    root = _registered(tmp_path)
    # a format-3 stage record carries its entry's id as its lane: what marked every design entry (TD-2604)
    agent.sessions["ao-b"] = Session(
        id="ao-b", name="build-td-1", kind="interactive", adapter="shell", dir="/tmp", state="idle", repo=root,
        lane=["TD-001"], team="t", host=agent.host,
    )  # fmt: skip
    sent: list = []
    monkeypatch.setattr(agent, "_system_note", lambda *a, **kw: sent.append(a))
    stale = {"ledger": {**_led(_e("TD-058")), "no_lane": [{"id": "TD-058", "why": "old"}]}}
    stale["ledger"]["entries"][0]["no_lane"] = {"case": "kind", "why": "old"}
    agent._mark_lanes(root, stale)
    led = stale["ledger"]
    if cut:
        assert "no_lane" not in led["entries"][0] and led["no_lane"] == []
        assert led["by_kind"]["no-lane"] == 0 and led["by_kind"]["design"] == 1
        assert not paths.no_lane_noted_file().exists(), "nothing writes no_lane_noted.json"
    else:
        assert led["no_lane"] == [{"id": "TD-058", "why": "no lane takes design-first"}]
        assert led["by_kind"]["no-lane"] == 1 and paths.no_lane_noted_file().exists()
    assert sent == []  # a first pass notes nothing either way


@pytest.mark.parametrize("cut", [True, False], ids=["cut-over", "before"])
async def test_a_checkout_the_registry_drops_touches_no_clock_after_the_cut_over(agent, tmp_path, monkeypatch, cut):
    from conftest import park_ticks

    await park_ticks(agent)
    agent._first_shape_off = cut
    root = _registered(tmp_path)
    here = str(Path(root).resolve())
    key = "k"
    no_lane.save({key: {"roots": {here: {"from": "2026-12-01T00:00:00+00:00", "marked": {}}}, "ids": []}})
    agent._repos[root] = {"remote": ""}
    hosts.default_repos_registry().write_text("")
    monkeypatch.setattr(agent, "_read_repos", lambda todo, *a, **kw: {})
    agent._repos_read_at = float("-inf")
    await agent._refresh_repos()
    assert (here in no_lane.load()[key]["roots"]) is cut, "a file left from before stays as it is"


@pytest.mark.parametrize("cut", [True, False], ids=["cut-over", "before"])
async def test_a_repo_with_no_team_marks_nothing(agent, tmp_path, cut):
    from conftest import park_ticks

    await park_ticks(agent)
    agent._first_shape_off = cut
    root = _registered(tmp_path)
    reading = {"ledger": _led(_e("TD-058"))}
    agent._mark_lanes(root, reading)
    assert reading["ledger"]["no_lane"] == [] and reading["ledger"]["by_kind"]["no-lane"] == 0


# ── 3. what draws it ─────────────────────────────────────────────────────────────────────────────


def test_the_legend_and_the_rollup_name_no_lane_only_before_the_cut_over(off):
    keys = [k for k, _ in org_ui.templates.env.globals["kind_bars"]]
    assert ("no-lane" in keys) is not off
    assert ("under-way" in keys) is off
    cut = {"no-lane", "under-way"}
    assert [k for k, _ in ledger.KIND_LABELS if k not in cut] == [k for k in keys if k not in cut]
    html = org_ui.templates.env.from_string("{% for k, l in kind_bars %}{{ l }};{% endfor %}").render()
    assert ("no lane;" in html) is not off


def test_the_repo_page_has_no_no_lane_list_after_the_cut_over(off):
    r = {"name": "r", "root": "/r", "ledger": _led(_e("TD-058"))}
    keys = [x["key"] for x in repo_ui.ledger_lists(r, [])]
    assert ("no-lane" in keys) is not off
    assert {"evaluation", "other", "design"} <= set(keys)


def test_ao_repos_first_line_names_no_lane_only_before_the_cut_over():
    r = {"name": "r", "prs": {"open": []}, "ledger": ledger.mark_no_lane(_led(_e("TD-058")), [])}
    assert " 0 no lane," in cli._repo_line(r)
    after = cli._repo_line(r, True)
    assert "no lane" not in after and " 1 design, 0 for you, 0 live check, 0 under way, 0 blocked," in after


# ── 4. a stale team reads the switched teams ─────────────────────────────────────────────────────


def _reading(declared: list[str], *ents: dict) -> dict:
    return {"/x/lb": {"name": "lb", "ledger": {**_led(*ents), "declared_teams": declared}}}


def _tagged(tid: str, team: str) -> dict:
    return {**_e(tid), "team": team}


def test_a_declared_team_settings_does_not_hold_for_the_repo_is_stale_naming_its_entries():
    switched = {"lb-a": "lb", "db": "other"}  # db is held, but for another repo
    got = orgcheck.team_lacks(
        orgmod.Org(), "h", _reading(["lb-a", "db"], _tagged("TD-1", "db"), _tagged("TD-2", "lb-a")), None, switched
    )
    assert got == [
        "lb: its ledger declares team db, which no definition of the repo holds (TD-1 carry it) — drop it from the "
        "Fields: line's Team, or add it back, by PR (design §4.4 A stale team)"
    ]


def test_a_stopped_switched_team_is_not_stale_and_two_flag_the_one_left_out():
    # `settings.yml` holds both, started or not: none is started here
    got = orgcheck.team_lacks(orgmod.Org(), "h", _reading(["lb-a"]), None, {"lb-a": "lb", "lb-b": "lb"})
    assert len(got) == 1 and "has 2 teams and its ledger's Fields: line does not declare lb-b" in got[0]
    assert orgcheck.team_lacks(orgmod.Org(), "h", _reading(["lb-a"]), None, {"lb-a": "lb"}) == []


def test_a_repo_with_no_team_and_no_declaration_lacks_nothing():
    assert orgcheck.team_lacks(orgmod.Org(), "h", _reading([]), None, {}) == []


def test_ao_org_check_reads_the_settings_teams_after_the_cut_over(tmp_path, off):
    settings = {"cut_over": "2026-11-29", "teams": {"lb-a": {"repo": "lb", "flow": "build"}}}
    got = orgcheck.check(
        orgmod.Org(path=tmp_path / "org.yml"), [], "h", [], [], settings=settings, readings=_reading(["lb-a"])
    )
    stale = [line for line in got["lacks"] if "its ledger declares team" in line]
    # before the cut-over the definitions are the first shape's, and none holds lb-a
    assert (stale == []) is off


def test_ao_org_check_pairs_a_stood_in_reading_with_the_same_teams_by_name(tmp_path, monkeypatch):
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    reading = _reading(["lb-a"])
    stood = {"/x/lb": tmp_path / "branch"}  # a branch carries no team definition after the cut-over
    got = orgcheck.team_lacks(orgmod.Org(), "h", reading, stood, {"lb-a": "lb"})
    assert got == []


def test_ao_org_check_says_no_needs_team_lack_after_the_cut_over(tmp_path):
    reading = _reading(["lb-a", "lb-b"], _e("TD-3"))
    reading["/x/lb"]["ledger"]["needs_team"] = ["TD-3"]
    after = orgcheck.team_lacks(orgmod.Org(), "h", reading, None, {"lb-a": "lb", "lb-b": "lb"})
    before = orgcheck.team_lacks(orgmod.Org(), "h", reading, None, None)
    assert not any("need a team" in line for line in after), "the built-in tech lead tags them"
    assert any("need a team" in line for line in before)


def test_the_repo_pages_stale_notes_read_the_switched_teams(tmp_path, monkeypatch, off):
    uiconf.set_read({"cut_over": "2026-11-29", "switched_teams": {"lb-a": "lb", "lb-b": "lb", "x": "other"}})
    r = {"name": "lb", "root": str(tmp_path / "lb")}
    org = orgmod.Org(teams={"first": orgmod.TeamDef(name="first", repo="lb")}, checkouts={"lb": {"h": tmp_path / "lb"}})
    got = repo_ui.stale_defs(org, r, "h", off)
    assert got == (["lb-a", "lb-b"] if off else ["first"])


# ── 5. the Teams strip ───────────────────────────────────────────────────────────────────────────


def test_the_strip_reads_the_switched_teams_after_the_cut_over(monkeypatch, off):
    monkeypatch.setattr(common, "org_here", lambda: (orgmod.Org(path=Path("/h/org.yml")), []))
    uiconf.set_read({"cut_over": "2026-11-29", "switched_teams": {"cm-grind": "cm"}})
    got = common.teams_view([])
    assert got["none"] is not off and got["cut_over"] is off
    assert got["switched"] == (["cm-grind"] if off else [])
    uiconf.set_read({"cut_over": "2026-11-29", "switched_teams": {}})
    assert common.teams_view([])["none"] is True


def test_the_strips_none_line_names_the_team_page_after_the_cut_over(off):
    strip = {"teams": [], "source": "/h/org.yml", "notes": [], "elsewhere": "", "none": True, "cut_over": off}
    t = org_ui.templates.env.get_template("org.html")
    src = t.environment.loader.get_source(t.environment, "org.html")[0]
    block = src[src.index("{% set none_line") : src.index("{% for n in strip.notes %}")]
    html = t.environment.from_string(block + "{% endif %}").render(strip=strip)
    assert ('a team is made on the <a href="/teams">team page</a>' in html) is off
    assert ("in a repo's <code>.shiftlead.yml</code>" in html) is not off


def test_a_place_naming_no_repos_team_is_no_note_after_the_cut_over(tmp_path, off):
    agg, notes = orgmod.with_repos(_org(tmp_path, place={"cm-grind": "contractmatch"}), [])
    assert (notes == []) is off
    got = orgcheck.check(agg, notes, "h", [], [], settings={})
    assert any("place.cm-grind" in line for line in got["lacks"] + got["warnings"]) is not off
