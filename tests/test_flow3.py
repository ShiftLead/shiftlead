"""TD-2047, design §4.9c *A flow is usable only when it flows*: the format-3 reader and check, its built-ins and
standard briefs, `ao flow check` and `ao flow list`, and that nothing a running team reads changes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from shiftlead import cli, flow3, flowdefs, repoconfig


def flow(**top) -> dict:
    """A small good flow: Build (takes any) → Review → merge."""
    return {
        "format": 3,
        "name": "f",
        "stages": [
            {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "review"},
            {
                "name": "Review",
                "does": "review",
                "model": "sonnet",
                "ship": {"to": "merge", "refused": {"to": "build", "limit": 3}},
                "changes-wanted": {"to": "build", "limit": 3},
            },
        ],
        **top,
    }


def problems(doc, **kw) -> str:
    return "\n".join(flow3.check(doc, **kw).problems)


def edit(stage: int, **keys) -> dict:
    doc = flow()
    doc["stages"][stage].update(keys)
    return doc


def test_a_good_flow_passes_and_says_what_goes_to_the_person():
    got = flow3.check(flow())
    assert got.usable, got.problems
    assert any("Build: goes to the person on" in i for i in got.info)
    assert any("after 25 moves" in i for i in got.info)


@pytest.mark.parametrize("name", flow3.BUILTIN)
def test_each_format3_builtin_passes(name):
    assert flow3.check_file(flow3.PACKAGE_DIR / name / flow3.FILE).usable


@pytest.mark.parametrize(
    "doc, words",
    [
        (
            edit(0, **{"work-pushed": "nowhere"}),
            "Build: `work-pushed` goes to `nowhere`, which is not a stage (rule 1)",
        ),
        (edit(0, other="merge"), "Build: `other`: only `work-pushed` or `ship` can go to merge (rule 1)"),
        (
            flow(audits=[{"name": "Sweep", "model": "sonnet", "every": "1 days", "brief": "docs"}])
            | {"stages": edit(0, **{"work-pushed": "sweep"})["stages"]},
            "Build: `work-pushed` goes to the audit `sweep`",
        ),
        (edit(0, ship="review"), "Build: `ship` is not an outcome of a build stage"),
        (edit(0, **{"closed-unmerged": "review"}), "Build: unknown key `closed-unmerged`"),  # a job's outcome alone
        (edit(1, **{"closed-unmerged": "merge"}), "Review: unknown key `closed-unmerged`"),
        (edit(1, **{"changes-wanted": "build"}, ship="build"), "a loop through it has no limit"),
        (edit(0, **{"work-pushed": "build", "other": "build"}), "(rule 3)"),
        (edit(0, **{"work-pushed": "done"}), "Build: `work-pushed: done` is not a destination"),
        (edit(0, takes=None), "new `design-first` entries need exactly one stage"),
        (edit(1, takes="other"), "a review stage cannot take new entries"),
        (edit(1, name="Build"), "the name is already used"),
        (edit(1, name="Merge"), "a reserved word"),
        (edit(0, model="gpt"), "Build: model must be one of"),
        (edit(0, does="merge"), "merge is a destination, not a stage"),
        (edit(0, does=["build", "review"]), "a stage does one kind of work"),
        (flow(**{"max-moves": 1}), "`max-moves` is a whole number, 2 or more (rule 9)"),
        (flow(audits=[{"name": "A", "model": "sonnet", "every": "often", "brief": "docs"}]), "`every` is written like"),
        (flow(audits=[{"name": "A", "model": "sonnet", "every": "1 days"}]), "an audit needs a `brief:`"),
        (flow(audits=[{"model": "sonnet"}]), "audit 1 has no name"),
        (edit(0, brief="review"), "the standard review brief, not a build one"),
        (edit(0, brief="nobody"), "`brief: nobody` is no standard brief"),
    ],
)
def test_each_rule_refuses_naming_the_stage_and_outcome(doc, words):
    assert words in problems(doc)


@pytest.mark.parametrize(
    "doc, words",
    [
        (edit(1, ship={"to": "merge", "refused": "build"}, **{"changes-wanted": "person"}), "(rule 3)"),
        (edit(1, ship={"to": "merge", "refused": "done"}), "`ship.refused: done` is not a destination"),
        (edit(1, ship={"to": "merge", "limit": 2}), "put it on `refused`"),
        (edit(1, ship={"to": "person", "limit": 2}), "a limit sits on a move to a stage"),
        (edit(0, name=3), "stage 1 has no name"),
        (flow(audits=[{"name": "A", "model": "sonnet", "every": "1 hours\n", "brief": "docs"}]), "`every` is written"),
    ],
)
def test_a_refused_move_a_misplaced_limit_and_a_name_that_is_not_text_are_refused(doc, words):
    assert words in problems(doc)


def test_two_stages_taking_one_kind_of_entry_are_refused():
    doc = flow()
    doc["stages"].append({"name": "Other", "does": "build", "model": "opus", "takes": "other", "work-pushed": "review"})
    assert "new `other` entries need exactly one stage that takes them; found 2 (rule 6)" in problems(doc)


def test_the_builtins_are_the_paths_the_design_names():
    def path(name):
        doc = yaml.safe_load((flow3.PACKAGE_DIR / name / flow3.FILE).read_text())
        return [(s["name"], s["does"], s.get("takes"), s.get("only-when")) for s in doc["stages"]], doc.get(
            "audits", []
        )

    wise, audits = path("design-wise")
    assert wise == [
        ("Design", "design", "design-first", None),
        ("First read", "review", None, None),
        ("Second read", "review", None, None),
        ("Fact-check", "review", None, None),
        ("Build", "build", "other", None),
        ("Review", "review", None, None),
        ("Protected read", "review", None, "protected-files"),
    ]
    stages = yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text())["stages"]
    models = {s["name"]: s["model"] for s in stages}
    assert (models["Build"], models["Review"], models["Protected read"]) == ("sonnet", "opus", "opus")
    every = "20 merged-pull-requests"
    assert [(a["brief"], a["every"]) for a in audits] == [
        ("docs", every),
        ("tests", every),
        ("code", "40 merged-pull-requests"),
        ("waste", "60 days"),
    ]
    records = ["!docs/ledger/**", "!docs/user_attention/**", "!docs/user_attention.md", "!docs/claude-memory/**"]
    assert all(a["touching"] == [*records, "!docs/reviews/**"] for a in audits[:3])  # §4.9c *The built-in flows*
    assert path("build-review")[0] == [("Build", "build", "any", None), ("Review", "review", None, None)]
    assert path("build")[0] == [("Build", "build", "any", None)]


def test_a_pull_request_with_no_way_out_is_refused():
    """Rule 4: a build whose every move goes round, with limits, never reaches a merge or the person."""
    doc = {
        "format": 3,
        "stages": [
            {
                "name": "Build",
                "does": "build",
                "model": "opus",
                "takes": "any",
                "work-pushed": {"to": "again", "limit": 2},
            },
            {"name": "Again", "does": "build", "model": "opus", "work-pushed": {"to": "build", "limit": 2}},
        ],
    }
    assert "Build: its pull request can never reach a merge or the person (rule 4)" in problems(doc)


def test_a_stage_nothing_reaches_is_refused():
    doc = flow()
    doc["stages"].append({"name": "Lost", "does": "review", "model": "sonnet", "ship": "person"})
    assert "Lost: nothing can reach this stage (rule 8)" in problems(doc)


@pytest.mark.parametrize("key, value", [("support", {"tech-lead": "opus"}), ("flows", [])])
def test_a_stray_top_key_is_refused_by_name(key, value):
    assert f"unknown key at the top: `{key}`" in problems(flow(**{key: value}))


def test_rule_11_says_which_stages_carry_the_independent_review():
    said = flow3.check_file(flow3.PACKAGE_DIR / "build" / flow3.FILE).info
    assert any(i.startswith("Build: merge can be reached with no review") for i in said)
    assert not any("merge can be reached" in i for i in flow3.check(flow()).info)
    only = flow()
    only["stages"][1]["only-when"] = "protected-files"
    assert any("Build: merge can be reached" in i for i in flow3.check(only).info), "a passed only-when is no review"


def test_a_review_on_its_writers_model_warns_and_is_not_refused():
    got = flow3.check(edit(1, model="opus"))
    assert got.usable and any(i.startswith("warning: Review reviews on opus") for i in got.info)


def test_a_merge_destination_needs_the_repos_gate(tmp_path):
    bare = tmp_path / "plain"
    bare.mkdir()
    assert "no pinned agent-cadence" in problems(flow(), repo_root=bare)
    pinned = tmp_path / "pinned"
    (pinned / "docs").mkdir(parents=True)
    (pinned / "docs" / "cadence.toml").write_text(
        '[agent-cadence]\nsource = "https://github.com/ShiftLead/agent-cadence"\nref = "' + "a" * 40 + '"\n'
    )
    assert problems(flow(), repo_root=pinned) == ""
    ask = edit(1, ship="person")
    assert problems(ask, repo_root=bare) == "", "with no merge destination the gate is not needed"


def _own(d: Path, name: str, kind: str | None) -> None:
    (d / "briefs").mkdir(parents=True, exist_ok=True)
    head = f"---\nkind: {kind}\n---\n" if kind else ""
    (d / "briefs" / f"{name}.md").write_text(head + "Do it.\n")


def test_a_briefs_kind_and_where_it_lives(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    d = tmp_path / "repo" / ".shiftlead" / "flows" / "mine"
    _own(d, "sec", "review")
    _own(d, "bare", None)
    assert problems(edit(1, brief="sec"), place="repo", flow_dir=d) == ""
    assert "a review brief, not a build one" in problems(edit(0, brief="sec"), place="repo", flow_dir=d)
    assert "writes no `kind:`" in problems(edit(1, brief="bare"), place="repo", flow_dir=d)
    _own(tmp_path / "home", "orgs", "review")
    assert "one of the org's" in problems(edit(1, brief="orgs"), place="repo", flow_dir=d)
    assert problems(edit(1, brief="orgs"), place="org", flow_dir=tmp_path / "home" / "flows" / "x") == ""


def test_the_standard_briefs_ship_one_per_kind_and_four_for_audits():
    assert sorted(flow3.STANDARD) == ["build", "code", "design", "docs", "review", "tests", "waste"]
    for name in flow3.STANDARD:
        assert (flow3.STANDARD_DIR / f"{name}.md").read_text().strip()


def test_a_directory_may_not_take_a_builtins_name(tmp_path):
    d = tmp_path / ".shiftlead" / "flows" / "design-wise"
    d.mkdir(parents=True)
    (d / "flow.yml").write_text(yaml.safe_dump(flow()))
    got = flow3.check_text((d / "flow.yml").read_text(), place="repo", flow_dir=d)
    assert any("a built-in flow's name" in p for p in got.problems)


def test_a_node_team_follows_a_repo_flow_its_checkout_holds(tmp_path):
    d = tmp_path / ".shiftlead" / "flows" / "mine"
    doc = edit(1, brief="sec")
    held = {d / "flow.yml": "x", d / "briefs" / "sec.md": "y"}
    assert flow3.node_reasons(doc, "repo", d, "cm", "node1", held.get) == ([], True)
    held.pop(d / "briefs" / "sec.md")
    why, known = flow3.node_reasons(doc, "repo", d, "cm", "node1", held.get)
    assert known and "briefs/sec.md is not in node1's checkout" in why[0]

    def down(_p):
        raise OSError("no link")

    assert flow3.node_reasons(doc, "repo", d, "cm", "node1", down) == (["node1 did not answer"], False)
    assert "an org flow" in flow3.node_reasons(doc, "org", d, "cm", "node1", held.get)[0][0]
    assert flow3.node_reasons(doc, "package", d, "cm", "node1", held.get) == ([], True)


def test_a_first_shape_flow_is_read_as_before_and_a_teams_name_resolves_to_it():
    for name in flowdefs.BUILTIN:
        got = flowdefs.find(name)
        assert got.dir == flowdefs.PACKAGE_DIR / name and got.stages, "the first shape's built-in, still in use"
        assert got.problems == []
    assert flowdefs.find("design-wise") is None, "a format-3 built-in is reachable by check and list alone"


@pytest.mark.first_shape
def test_a_format3_file_is_no_flow_a_team_can_run(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    d = tmp_path / "repo" / ".shiftlead" / "flows" / "mine"
    d.mkdir(parents=True)
    (d / "flow.yml").write_text(yaml.safe_dump(flow()))
    cfg = repoconfig.load(tmp_path / "repo")
    got = flowdefs.load("mine", cfg)
    assert not got.usable and "no team runs until the cut-over" in got.problems[0]
    (row,) = [r for r in flowdefs.visible([tmp_path / "repo"]) if r["name"] == "mine"]
    assert row["format"] == 3 and row["in_use"] is False
    assert not row["usable"] and "no pinned agent-cadence" in row["problems"][0], "judged by its own check"


def test_ao_flow_check_prints_problems_and_exit_codes(tmp_path, capsys):
    good = tmp_path / "good.yml"
    good.write_text(yaml.safe_dump(flow()))
    assert cli.main(["flow", "check", str(good)]) == 0
    assert capsys.readouterr().out.rstrip().endswith("OK")
    bad = tmp_path / "bad.yml"
    bad.write_text(yaml.safe_dump(edit(0, **{"work-pushed": "nowhere"})))
    assert cli.main(["flow", "check", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "PROBLEM: Build: `work-pushed` goes to `nowhere`" in out and "3 problem(s)" in out
    assert cli.main(["flow", "check", str(good), "--repo", str(tmp_path)]) == 1
    assert "no pinned agent-cadence" in capsys.readouterr().out
    assert cli.main(["--json", "flow", "check", str(bad)]) == 1
    assert json.loads(capsys.readouterr().out)["usable"] is False


@pytest.mark.first_shape
def test_ao_flow_list_marks_the_format3_builtins_not_yet_in_use(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    assert cli.main(["flow", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    wise = [ln for ln in lines if ln.startswith("flow design-wise")]
    assert len(wise) == 1 and "usable  format 3, not yet in use" in wise[0]
    assert any(ln.startswith("flow td") and "format 3" not in ln for ln in lines), "the first shape's stay in use"


def test_on_a_switched_home_ao_flow_list_marks_no_format3_flow_not_yet_in_use(tmp_path, monkeypatch, capsys):
    """TD-2467: once the cut-over's marker is written, the format-3 flows are the ones teams run, so the list marks
    none of them *not yet in use*, the built-ins nor the home's own nor a repo's, and `--json` says `in_use` for each
    (TD-2703: the home's own flow)."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    d = tmp_path / "repo" / ".shiftlead" / "flows" / "mine"
    d.mkdir(parents=True)
    (d / "flow.yml").write_text(yaml.safe_dump(flow()))
    o = home / "flows" / "ours"
    o.mkdir(parents=True)
    (o / "flow.yml").write_text(yaml.safe_dump(flow()))

    (home / "settings.yml").write_text("cut_over: '2026-11-29'\n")
    after = {r["name"]: r for r in flowdefs.visible([tmp_path / "repo"]) if r["name"] in ("mine", "ours")}
    assert after["mine"]["in_use"] is True
    assert after["ours"]["in_use"] is True and after["ours"]["format"] == flow3.FORMAT, after["ours"]
    assert all(r["in_use"] is True for r in flow3.builtins())
    assert cli.main(["flow", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert not any("not yet in use" in ln for ln in lines), lines
    assert any(ln.startswith("flow ours") for ln in lines), lines
    wise = [ln for ln in lines if ln.startswith("flow design-wise")]
    assert len(wise) == 1 and wise[0].split("[")[0].rstrip().endswith("usable  format 3")
    assert cli.main(["--json", "flow", "list"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert all(r["in_use"] is True for r in rows if r.get("format") == flow3.FORMAT)


@pytest.mark.first_shape
def test_before_the_marker_the_homes_own_format3_flow_is_not_in_use(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    for d in (tmp_path / "repo" / ".shiftlead" / "flows" / "mine", home / "flows" / "ours"):
        d.mkdir(parents=True)
        (d / "flow.yml").write_text(yaml.safe_dump(flow()))
    rows = {r["name"]: r for r in flowdefs.visible([tmp_path / "repo"]) if r["name"] in ("mine", "ours")}
    assert rows["mine"]["in_use"] is False, "before the marker, a repo's format-3 flow is not in use"
    assert rows["ours"]["in_use"] is False, "before the marker, the home's own format-3 flow is not in use"


def test_a_flow_nested_past_the_parsers_depth_is_one_problem():
    """TD-2135: a file nested past the YAML parser's depth reads as text that is no YAML, never a RecursionError."""
    deep = "format: 3\nstages: " + "[" * 5000
    got = flow3.check_text(deep)
    assert len(got.problems) == 1 and got.problems[0].startswith("the file is not valid YAML")
    assert flow3.is_format3(deep) is False


# -- a repo's settings for a built-in flow's audits (§4.9c *A repo sets a built-in flow's audits without copying it*) --

FIXES = {"paths": ["docs/**"], "to": "fact-check"}
PIN = '[agent-cadence]\nsource = "https://github.com/ShiftLead/agent-cadence"\nref = "' + "a" * 40 + '"\n'
COVERAGE = {"tools": [{"name": "py", "paths": ["src/**"], "run": "make cov", "format": "lcov"}]}


def package(name: str = "design-wise") -> str:
    return (flow3.PACKAGE_DIR / name / flow3.FILE).read_text(encoding="utf-8")


def laid(flows, name: str = "design-wise") -> flow3.Laid:
    return flow3.lay(name, package(name), flow3.repo_flows(yaml.safe_dump({"flows": flows})))


def docs_audit(keys) -> dict:
    return {"design-wise": {"audits": {"docs-audit": keys}}}


@pytest.mark.parametrize("text", [None, "", "board: docs/b.md\n", "flows: {}\n", "flows: {build: {audits: {a: 1}}}\n"])
def test_with_no_settings_a_builtin_is_the_packages_text_byte_for_byte(text):
    got = flow3.lay("design-wise", package(), flow3.repo_flows(text))
    assert got.text == package() and got.problems == []


def test_a_setting_replaces_the_flows_key_whole_and_the_stages_stay():
    got = laid(docs_audit({"coverage": COVERAGE, "fixes": FIXES, "touching": ["src/**"]}))
    assert got.problems == []
    doc, was = yaml.safe_load(got.text), yaml.safe_load(package())
    assert doc == got.doc and list(doc)[-1] == flow3.REPO_SET
    assert doc[flow3.REPO_SET] == {"docs-audit": ["touching", "coverage", "fixes"]}
    assert doc["stages"] == was["stages"] and doc["audits"][1] == was["audits"][1]
    audit = doc["audits"][0]
    assert list(audit) == [*was["audits"][0], "coverage", "fixes"], (
        "in place, or after the last key in AUDIT_KEYS' order"
    )
    assert (audit["touching"], audit["fixes"], audit["coverage"]) == (["src/**"], FIXES, COVERAGE)
    turned = laid(docs_audit({"touching": ["src/**"], "fixes": FIXES, "coverage": COVERAGE}))
    assert turned.text == got.text, "the same settings in another order are the same text"
    assert flow3.check_text(got.text).problems == ["unknown key at the top: `repo-set`"], "a flow file may not carry it"


def test_null_takes_the_flows_key_off():
    got = laid(docs_audit({"touching": None}))
    assert got.problems == [] and "touching" not in got.doc["audits"][0]
    assert got.doc[flow3.REPO_SET] == {"docs-audit": ["touching"]}


AT = ".shiftlead.yml: flows"
DW = f"{AT}.design-wise"


@pytest.mark.parametrize(
    "flows, words",
    [
        ({"design-wise": {"audits": {"no-audit": {"touching": ["a"]}}}}, f"{DW}.audits.no-audit: the flow has no such"),
        (docs_audit({"model": "opus"}), f"{DW}.audits.docs-audit.model: may not be set"),
        ({"design-wise": {"stages": []}}, f"{DW}.stages: may not be set"),
        (docs_audit({"coverage": None}), f"{DW}.audits.docs-audit.coverage: has nothing under it"),
        (docs_audit(None), f"{DW}.audits.docs-audit: has nothing under it"),
        (docs_audit(["touching"]), f"{DW}.audits.docs-audit: must be a mapping"),
        ({"design-wise": None}, f"{DW}: has nothing under it"),
        ({"design-wise": "x"}, f"{DW}: must be a mapping"),
        ({"design-wise": {"audits": {}}}, f"{DW}.audits: has nothing under it"),
        ({"design-wise": {"audits": [1]}}, f"{DW}.audits: must be a mapping"),
        (
            {"design-wise": {"audits": {"docs-audit": {"touching": ["a"]}, "Docs audit": {"touching": ["b"]}}}},
            f"{DW}.audits.",
        ),
        (docs_audit({"fixes": {**FIXES, "to": "gone"}}), f"{DW}: Docs audit: `fixes:` `to` names a review stage"),
        (docs_audit({"touching": "src"}), f"{DW}: Docs audit: `touching:` is a list of globs"),
    ],
)
def test_each_problem_of_one_flows_settings_is_named_by_its_path_and_is_that_flows_alone(flows, words):
    got = laid(flows)
    assert any(p.startswith(words) for p in got.problems), got.problems
    assert got.text == package(), "no text that nobody could run is written"
    assert laid(flows, "build-review").problems == []


def test_one_audit_in_two_spellings_is_refused():
    (why,) = laid(
        {"design-wise": {"audits": {"docs-audit": {"fixes": FIXES}, "Docs audit": {"fixes": FIXES}}}}
    ).problems
    assert "written a second time" in why


@pytest.mark.parametrize(
    "text, words",
    [
        ("flows: 3\n", f"{AT}: must be a mapping"),
        ("flows:\n", f"{AT}: has nothing under it"),
        ("flows: {mine: {audits: {a: {touching: [b]}}}}\n", f"{AT}.mine: no built-in flow has that name"),
        ("flows: [\n", ".shiftlead.yml: the file is not valid YAML"),
        ("- flows\n", ".shiftlead.yml: its top level is no mapping"),
    ],
)
def test_a_problem_that_is_no_one_flows_is_every_builtins(text, words):
    for name in flow3.BUILTIN:
        (why,) = flow3.lay(name, package(name), flow3.repo_flows(text)).problems
        assert why.startswith(words)


def test_a_value_that_holds_itself_is_a_problem_and_never_a_crash():
    text = "flows: {design-wise: {audits: {docs-audit: {fixes: &a {paths: [x], to: *a}}}}}\n"
    assert flow3.lay("design-wise", package(), flow3.repo_flows(text)).problems


def test_ao_flow_check_takes_a_builtins_name_and_reads_the_repos_settings_as_the_file_stands(tmp_path, capsys):
    pin = tmp_path / "docs" / "cadence.toml"
    pin.parent.mkdir()
    pin.write_text(PIN)
    file = tmp_path / ".shiftlead.yml"
    file.write_text(yaml.safe_dump({"flows": docs_audit({"fixes": FIXES})}))
    by_name = ["flow", "check", "design-wise", "--repo", str(tmp_path)]
    assert cli.main(by_name) == 0
    assert capsys.readouterr().out.rstrip().endswith("OK")
    file.write_text(yaml.safe_dump({"flows": docs_audit({"fixes": None})}))
    by_file = ["flow", "check", str(flow3.PACKAGE_DIR / "design-wise" / flow3.FILE), "--repo", str(tmp_path)]
    for argv in (by_name, by_file):
        assert cli.main(argv) == 1
        assert f"PROBLEM: {DW}.audits.docs-audit.fixes: " in capsys.readouterr().out
    assert cli.main(["flow", "check", "design-wise"]) == 0, "without --repo it is checked as defined"
    assert cli.main(["flow", "check", "no-such-flow"]) == 1


@pytest.mark.parametrize("every", ["180 days", "never"])
def test_a_repo_sets_an_audits_every_and_the_builtins_touching_goes_with_a_time_clock(every):
    """TD-3644 (§4.9c *`every: never` turns an audit off*): the audits of `design-wise` that count merges carry a
    `touching:`, which rule 10 allows beside a count of merged pull requests or `never` alone; the *Waste audit*, on a
    clock of days, has none."""
    counted = ("docs-audit", "tests-audit", "code-audit")
    names = (*counted, "waste-audit")
    got = laid({"design-wise": {"audits": {name: {"every": every} for name in names}}})
    assert got.problems == []
    for audit in got.doc["audits"]:
        assert audit["every"] == every
        kept = every == "never" and audit["name"] != "Waste audit"
        assert ("touching" in audit) is kept, "`never` keeps the built-in's globs"
    keys = ["every"] if every == "never" else ["every", "touching"]
    assert got.doc[flow3.REPO_SET] == {**{name: keys for name in counted}, "waste-audit": ["every"]}


def test_a_repos_own_touching_beside_hours_or_days_is_refused():
    got = laid(docs_audit({"every": "180 days", "touching": ["src/**"]}))
    assert any("`touching:` stands only beside" in p for p in got.problems), got.problems
    assert laid(docs_audit({"every": "never", "touching": ["src/**"]})).problems == []
    assert laid(docs_audit({"every": "3 weeks"})).problems != []


def test_ao_flow_check_passes_a_repo_that_turns_an_audit_off_or_slows_it(tmp_path, capsys):
    pin = tmp_path / "docs" / "cadence.toml"
    pin.parent.mkdir()
    pin.write_text(PIN)
    for every in ("180 days", "never"):
        (tmp_path / ".shiftlead.yml").write_text(yaml.safe_dump({"flows": docs_audit({"every": every})}))
        assert cli.main(["flow", "check", "design-wise", "--repo", str(tmp_path)]) == 0, capsys.readouterr().out


def test_a_repo_sets_batch_and_null_is_refused_under_coverage():
    """TD-4407: `batch:` is a key a repo sets; its value replaces the built-in's, and `coverage:` still needs it."""
    got = laid(docs_audit({"batch": {"findings": 5, "files": 1}}))
    assert got.problems == [] and flow3.batch_of(got.doc["audits"][0]) == flow3.Batch(5, 1)
    assert flow3.batch_of(got.doc["audits"][1]) == flow3.Batch(15, 3)
    assert laid(docs_audit({"batch": None})).problems == []
    why = laid(docs_audit({"batch": None, "coverage": COVERAGE})).problems
    assert any("`coverage:` stands only beside `batch:`" in p for p in why), why
