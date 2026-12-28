"""An audit a repo adds of its own to a built-in flow (design §4.9c *A repo adds an audit of its own to a built-in
flow*, TD-4124): the check, the readings of its brief, a run of it from the laid copy, and both pages."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from test_repo_flow_settings import git, merged, root  # noqa: F401 — a checkout with an origin
from test_repo_set_pages import drawn
from test_stage_audit_end import Store as EndStore
from test_stage_audit_pass import NOW, World, one

from shiftlead import (
    flow3,
    stage_audit_end,
    stage_audit_pass,
    stage_audit_start,
    stage_fetch,
    stage_start,
    stage_tick,
    team_show,
    teams,
)
from shiftlead.stage_audit_pass import AuditFacts
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.integration

PATH = "docs/briefs/friction-audit.md"
WORDS = "LOOK FOR WHAT MISLED A SESSION"
FRICTION = {
    "name": "Friction audit",
    "model": "sonnet",
    "every": "7 days",
    "batch": {"by": "cause", "max": 5},
    "brief": PATH,
}
AT = ".shiftlead.yml: flows.design-wise"


def settings(block: dict[str, Any], key: str = "friction-audit") -> str:
    return yaml.safe_dump({"flows": {"design-wise": {"audits": {key: block}}}}, sort_keys=False)


def write(directory: Path, text: str, brief: str | None = f"---\nx: y\n---\n{WORDS}\n") -> None:
    (directory / ".shiftlead.yml").write_text(text, encoding="utf-8")
    if brief is not None:
        (directory / PATH).parent.mkdir(parents=True, exist_ok=True)
        (directory / PATH).write_text(brief, encoding="utf-8")


def problems(directory: Path) -> list[str]:
    return flow3.check_file("design-wise", repo=directory).problems


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    pin = tmp_path / "docs" / "cadence.toml"
    pin.parent.mkdir()
    pin.write_text('[agent-cadence]\nsource = "https://github.com/ShiftLead/agent-cadence"\nref = "' + "a" * 40 + '"\n')
    return tmp_path


def test_the_check_passes_a_repo_that_adds_an_audit(repo: Path) -> None:
    write(repo, settings(FRICTION))
    assert problems(repo) == []


@pytest.mark.parametrize(
    "key,change,said",
    [
        ("friction-audit", {"name": None}, "friction-audit.name: is no name"),
        ("friction", {}, "`Friction audit` is the key `friction-audit`, not the block's `friction`"),
        ("docs-audit", {"name": "Docs audit"}, "the flow has `docs-audit` already"),
        ("build", {"name": "Build"}, "the flow has `build` already"),
        ("friction-audit", {"every": None}, "friction-audit.every: has nothing under it"),
        ("friction-audit", {"also": "more"}, "friction-audit.also: may not be set"),
        ("friction-audit", {"colour": "red"}, "friction-audit.colour: may not be set"),
        ("friction-audit", {"brief": "/etc/motd.md"}, "`brief: /etc/motd.md` is absolute or leaves the repo"),
        ("friction-audit", {"brief": "../x.md"}, "`brief: ../x.md` is absolute or leaves the repo"),
        ("friction-audit", {"brief": "docs/none.md"}, "`brief: docs/none.md` is not a file of the repo"),
        ("friction-audit", {"brief": "friction"}, "`brief: friction` is no standard brief and no path"),
        ("friction-audit", {"brief": "design"}, "`brief: design` is the standard design brief, not an audit one"),
        ("friction-audit", {"model": "gpt"}, "Friction audit: model must be one of"),
    ],
)
def test_the_check_names_each_problem_of_an_added_audit(repo: Path, key: str, change: dict, said: str) -> None:
    write(repo, settings({**FRICTION, **change}, key))
    assert any(said in p and p.startswith(AT) for p in problems(repo)), problems(repo)


def test_a_block_with_no_name_for_an_audit_the_flow_lacks_is_no_audit(repo: Path) -> None:
    write(repo, settings({k: v for k, v in FRICTION.items() if k != "name"}))
    [said] = problems(repo)
    assert said.startswith(f"{AT}.audits.friction-audit: the flow has no such audit")
    assert said.endswith("to add one, give it a `name:`")


def test_a_brief_that_links_out_of_the_repo_is_not_read(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("out") / "secret.md"
    outside.write_text("SECRET")
    write(repo, settings(FRICTION), brief=None)
    (repo / PATH).parent.mkdir(parents=True)
    (repo / PATH).symlink_to(outside)
    assert any("is not a file of the repo" in p for p in problems(repo))


@pytest.mark.parametrize("brief", ["", " \n", "---\nx: y\n---\n\n"])
def test_a_brief_with_no_text_is_a_problem_and_launches_nothing(repo: Path, brief: str) -> None:
    write(repo, settings(FRICTION), brief=brief)
    assert any(f"`brief: {PATH}` has no text" in p for p in problems(repo)), problems(repo)
    with pytest.raises(teams.TeamError, match="has no text"):
        stage_start.brief_for({**FRICTION, "also": None}, "package", None, None, repo)


def test_a_brief_that_is_a_link_at_origins_default_branch_is_not_read(root: Path) -> None:  # noqa: F811
    write(root, settings(FRICTION), brief=None)
    (root / PATH).parent.mkdir(parents=True, exist_ok=True)
    (root / "words.md").write_text(WORDS, encoding="utf-8")
    (root / PATH).symlink_to("../../words.md")
    git(root, "add", "words.md", PATH)
    merged(root, settings(FRICTION))
    got = stage_fetch.repo_flows_at(root, "origin/main")
    assert got is not None and got.briefs == {PATH: None}
    _, why = stage_tick.flow_now(root, "design-wise", ref="origin/main")
    assert any("is not a file of the repo" in p for p in why), why


def test_a_linked_repo_file_is_still_no_mapping_and_protects_nothing_silently(root: Path) -> None:  # noqa: F811
    (root / "real.yml").write_text("held: [src/x.py]\n" + settings(FRICTION), encoding="utf-8")
    (root / ".shiftlead.yml").unlink(missing_ok=True)
    (root / ".shiftlead.yml").symlink_to("real.yml")
    git(root, "add", "real.yml", ".shiftlead.yml")
    git(root, "commit", "-qm", "a linked repo file")
    assert stage_fetch.protected_at(root, "HEAD") is None
    got = stage_fetch.repo_flows_at(root, "HEAD")
    assert got is not None and "no mapping" in str(got.problem), got


def test_the_pass_reads_the_brief_at_origins_default_branch_and_not_the_checkouts(root: Path) -> None:  # noqa: F811
    write(root, settings(FRICTION))
    merged(root, settings(FRICTION))
    (root / PATH).unlink()
    got = stage_fetch.repo_flows_at(root, "origin/main")
    assert got is not None and WORDS in str(got.briefs[PATH])
    text, why = stage_tick.flow_now(root, "design-wise", ref="origin/main")
    assert why == () and "Friction audit" in str(text)
    git(root, "rm", "-q", "--cached", PATH)
    merged(root, settings(FRICTION))
    text, why = stage_tick.flow_now(root, "design-wise", ref="origin/main")
    assert any("is not a file of the repo" in p for p in why), why


def test_a_brief_git_cannot_read_leaves_the_settings_unread(
    root: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write(root, settings(FRICTION))
    merged(root, settings(FRICTION))
    real = stage_fetch.ledger._git
    monkeypatch.setattr(
        stage_fetch.ledger, "_git", lambda where, *a, **k: None if a[-1] == PATH else real(where, *a, **k)
    )
    assert stage_fetch.repo_flows_at(root, "origin/main") is None


def laid(directory: Path) -> dict[str, Any]:
    text = (flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8")
    got = flow3.lay("design-wise", text, flow3.repo_flows_in(directory))
    assert got.problems == []
    return yaml.safe_load(got.text)


def test_the_copy_holds_the_added_audit_after_the_flows_own_with_all_its_keys(repo: Path) -> None:
    write(repo, settings(FRICTION))
    doc = laid(repo)
    assert doc["audits"][-1] == FRICTION
    assert doc[flow3.REPO_SET] == {"friction-audit": ["name", "model", "every", "batch", "brief"]}


def test_an_added_audit_runs_ends_and_comes_due_by_its_clock_and_not_once_taken_out(
    root: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = root
    write(repo, settings(FRICTION))
    doc = laid(repo)
    doc["audits"] = doc["audits"][-1:]  # the flow's own audits are not this test's
    store = StageStore(repo)
    facts = AuditFacts(now=NOW, started=("t",), docs={"t": doc}, may_start=True)

    w = World(head="c0ffee")
    got = one(store, facts, w)
    assert got.act.case == "first" and w.started == [("t", "friction-audit", "c0ffee", None)]

    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    (repo / "rules.md").write_text("THE AUDITORS SUPPLEMENT\n")
    org = SimpleNamespace(
        checkout=lambda _r, _h: str(repo), roles={}, project_of=lambda r: r, checkouts={"r": str(repo)}
    )
    line = SimpleNamespace(role="auditor", brief="rules.md", profile=None)
    team = SimpleNamespace(name="t", repo="r", members=[line])
    prompt = stage_audit_start.launch(org, team, doc, "friction-audit", host="h", here="h").launch.prompt
    assert WORDS in prompt and "THE AUDITORS SUPPLEMENT" in prompt and "x: y" not in prompt

    record = store.audit("t", "friction-audit")
    ended = EndStore(record)
    stage_audit_end.end_audit(
        ended, "audit:t/friction-audit", record["holder"], "nothing-found", "looked", team="t",
        given=lambda: [], now=lambda: NOW,
    )  # fmt: skip
    store.put_audit("t", "friction-audit", ended.record)

    w = World()
    at = lambda days: AuditFacts(now=NOW + timedelta(days=days), started=("t",), docs={"t": doc}, may_start=True)  # noqa: E731
    assert one(store, at(6), w).act is None and w.started == []
    assert one(store, at(8), w).act.name == "start" and len(w.started) == 1

    write(repo, "{}\n")
    bare = laid(repo)
    assert "Friction audit" not in [a["name"] for a in bare["audits"]]
    bare["audits"] = []
    w = World()
    later = AuditFacts(now=NOW + timedelta(days=30), started=("t",), docs={"t": bare}, may_start=True)
    assert all(s.act is None for s in stage_audit_pass.audit_pass(store, later, w.reach())) and w.started == []


def test_a_node_teams_launch_reads_the_brief_from_its_checkout() -> None:
    audit = {**FRICTION, "also": None}
    held = {Path("/node/r") / PATH: WORDS}
    got = stage_start.brief_for(audit, "package", None, held.get, Path("/node/r"))
    assert got == WORDS
    with pytest.raises(teams.TeamError, match="cannot be read"):
        stage_start.brief_for(audit, "package", None, {}.get, Path("/node/r"))


def test_a_login_is_known_to_run_the_prompts_an_added_audit_writes(
    root: Path,  # noqa: F811
) -> None:
    block = {**FRICTION, "prompts": "all"}
    write(root, settings(block))
    merged(root, settings(block))
    doc = {"cut_over": "2026-12-01", "teams": {"t": {"repo": "r", "flow": "design-wise", "logins": ["claude:a"]}}}
    assert "all" in stage_tick.login_prompts("claude:a", doc, roots=[str(root)])


def test_the_team_page_reads_an_added_audit_as_added(repo: Path) -> None:
    write(repo, settings(FRICTION))
    doc = {"cut_over": "2026-12-01", "teams": {"t": {"repo": "r", "host": "h", "flow": "design-wise", "logins": []}}}
    got = team_show.view("t", doc, {}, {"word": "stopped"}, "h", laid(repo), ())
    by_name = {a["name"]: (a["added_by_repo"], a["set_by_repo"]) for a in got["audits"]}
    assert by_name["Friction audit"] == (True, []) and by_name["Docs audit"] == (False, [])


def test_the_flows_page_leaves_out_what_an_added_audits_block_lacks(tmp_path: Path) -> None:
    sets = {"friction-audit": {"name": "Friction audit"}}
    got = drawn(tmp_path, [{"repo": "one", "sets": sets, "problems": ["x"]}])["wise"]
    [line] = got["added"]
    assert line == "one adds, in its .shiftlead.yml: Friction audit"


def test_the_flows_page_draws_a_line_for_an_added_audit(tmp_path: Path) -> None:
    sets = {"friction-audit": {**FRICTION, "prompts": "ask"}}
    got = drawn(tmp_path, [{"repo": "one", "sets": sets, "problems": []}])["wise"]
    [line] = got["added"]
    assert line == (
        "one adds, in its .shiftlead.yml: Friction audit · Sonnet · every 7 days · docs/briefs/friction-audit.md · "
        "up to 5 findings in 3 files an entry · its permission prompts: ask what the tool's mode asks"
    )
