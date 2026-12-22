"""A repo's settings for a built-in flow's audits where a flow is picked, switched to and checked (design §4.9c *A repo
sets a built-in flow's audits without copying it*, §4.9d *The flow pick and a switch*, TD-3177): the pick, the preview,
Switch now and a switch a restart finishes, and `ao org check`. The flow itself is `test_flow3.py`'s and the pass
`test_stage_tick.py`'s."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from sessionorc import ledger
from shiftlead import flow3, orgcheck, team_show
from shiftlead import org as orgmod
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.integration

SETS = "flows: {{design-wise: {{audits: {{docs-audit: {{{keys}}}}}}}}}\n"
TOUCHING = SETS.format(keys="touching: [src/**]")
COVERS = SETS.format(keys="coverage: {tools: [{name: py, paths: ['src/**'], run: make cov, format: lcov}]}")
BAD = SETS.format(keys="fixes: null")
WORDS = "unknown: r's .shiftlead.yml could not be read at origin/main"
ROWS = {"claude:a": {"state": "signed_in", "account": "x", "models": ["opus", "sonnet", "fable"]}}


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def merged(root: Path, text: str) -> None:
    (root / ".shiftlead.yml").write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "settings")
    git(root, "push", "-q", "origin", "main")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A checkout whose own flow, `mine`, stands beside the built-ins."""
    origin, root = tmp_path / "o.git", tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "remote", "add", "origin", str(origin))
    pin = root / "docs" / "cadence.toml"
    pin.parent.mkdir()
    pin.write_text('[agent-cadence]\nsource = "https://github.com/ShiftLead/agent-cadence"\nref = "' + "a" * 40 + '"\n')
    mine = root / flow3.REPO_DIR / "mine" / flow3.FILE
    mine.parent.mkdir(parents=True)
    mine.write_text(package("build").replace("name: build\n", "name: mine\n", 1), encoding="utf-8")
    merged(root, TOUCHING)
    StageStore(root).ensure_branch()
    return root


def package(name: str) -> str:
    return (flow3.PACKAGE_DIR / name / flow3.FILE).read_text(encoding="utf-8")


def doc(**team: Any) -> dict[str, Any]:
    entry = {"repo": "r", "host": "home", "flow": "build", "logins": ["claude:a"], **team}
    return {"cut_over": "2026-12-01", "teams": {"t": entry}}


def picks(root: Path, **team: Any) -> dict[str, Any]:
    return {c["name"]: c["cannot_run"] for c in team_show.choices("t", doc(**team), ROWS, "home", [root])}


def push(root: Path, flow: str = "design-wise", check: bool = True, **team: Any) -> None:
    team_show.switch_push(team="t", flow=flow, doc=doc(**team), rows=ROWS, here="home", roots=[root], check=check)


def preview(root: Path, flow: str = "design-wise") -> Any:
    return team_show.switch_preview(team="t", flow=flow, doc=doc(), rows=ROWS, here="home", roots=[root])["refused"]


def blind(monkeypatch: pytest.MonkeyPatch) -> None:
    real = ledger._git
    monkeypatch.setattr(
        ledger,
        "_git",
        lambda where, *a, **k: None if a[0] == "ls-tree" and a[-1] == ".shiftlead.yml" else real(where, *a, **k),
    )


def test_a_switch_pushes_the_builtin_as_the_repo_sets_it(root: Path) -> None:
    assert picks(root) == {"design-wise": None, "build-review": None, "build": None, "mine": None}
    assert preview(root) is None
    push(root)
    text = str(StageStore(root).flow("t"))
    assert "repo-set:" in text and "src/**" in text
    push(root, "build-review")
    assert StageStore(root).flow("t") == package("build-review"), "with no settings, the package's text"


@pytest.mark.parametrize("check", [True, False], ids=["Switch now", "at a restart"])
def test_unread_settings_refuse_each_builtin_and_leave_the_repos_own_flow(
    root: Path, monkeypatch: pytest.MonkeyPatch, check: bool
) -> None:
    blind(monkeypatch)
    assert picks(root) == {"design-wise": WORDS, "build-review": WORDS, "build": WORDS, "mine": None}
    assert WORDS in preview(root) and preview(root, "mine") is None
    with pytest.raises(ValueError, match=WORDS):
        push(root, check=check)
    assert StageStore(root).flow("t") is None, "no built-in is pushed without its settings"
    push(root, "mine", check=check)
    assert StageStore(root).flow("t") == (root / flow3.REPO_DIR / "mine" / flow3.FILE).read_text(encoding="utf-8")


@pytest.mark.parametrize("check", [True, False], ids=["Switch now", "at a restart"])
def test_a_wrong_setting_refuses_that_flow_in_the_checks_words(root: Path, check: bool) -> None:
    merged(root, BAD)
    why = picks(root)
    assert why["design-wise"].startswith("cannot run here: .shiftlead.yml: flows.design-wise.audits.docs-audit.fixes: ")
    assert [why[n] for n in ("build-review", "build", "mine")] == [None] * 3
    assert "flows.design-wise" in preview(root)
    with pytest.raises(ValueError, match="cannot run here"):
        push(root, check=check)


def test_a_node_team_whose_repo_sets_coverage_cannot_follow_the_flow(root: Path) -> None:
    merged(root, COVERS)
    assert picks(root)["design-wise"] is None
    why = picks(root, host="box")["design-wise"]
    assert why == "not followable: Docs audit measures coverage on the home's host, and t runs on box"
    with pytest.raises(ValueError, match="not followable"):
        push(root, check=False, host="box")


def test_a_team_with_no_copy_is_drawn_as_the_repo_sets_it_and_as_defined_while_that_is_not_read(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def drawn() -> Any:
        return team_show._flow_doc("t", "design-wise", None, [root], "r")

    plain = flow3.lay("design-wise", package("design-wise"), flow3.RepoFlows()).doc
    assert drawn()["repo-set"] == {"docs-audit": ["touching"]}
    with monkeypatch.context() as m:
        blind(m)
        assert drawn() == plain
    merged(root, BAD)
    assert drawn() == plain


def lacks(root: Path, stand_in: dict[str, Path] | None = None) -> list[str]:
    org, notes = orgmod.with_repos(orgmod.Org(), [root], stand_in=stand_in)
    got = orgcheck.check(org, notes, "h", [str(root)], [], settings={}, stand_in=stand_in)
    return [x for x in got["lacks"] if ".shiftlead.yml" in x]


def test_ao_org_check_has_a_lack_for_each_problem_of_the_file_as_it_stands(root: Path, tmp_path: Path) -> None:
    assert lacks(root) == []
    (root / ".shiftlead.yml").write_text("flows: {mine: 1, design-wise: {audits: {docs-audit: {fixes: null}}}}\n")
    unknown, null = lacks(root)
    assert unknown.startswith(f"{root}: .shiftlead.yml: flows.mine: no built-in flow has that name")
    assert null.startswith(f"{root}: .shiftlead.yml: flows.design-wise.audits.docs-audit.fixes: ")
    (root / ".shiftlead.yml").write_text("flows: [\n")
    assert len(lacks(root)) == 1, "a file that is no YAML is one lack"
    branch = tmp_path / "branch"
    branch.mkdir()
    (branch / ".shiftlead.yml").write_text(BAD)
    (only,) = lacks(root, {str(root): branch})
    assert only.startswith(f"{branch}: .shiftlead.yml: flows.design-wise")


@pytest.mark.parametrize("bad", ["bytes", "dir"], ids=["not UTF-8", "refused"])
def test_settings_that_cannot_be_read_are_a_problem_not_none(tmp_path: Path, bad: str) -> None:
    """A `.shiftlead.yml` that cannot be read says so as a problem, by its error's name, never as *no settings*
    (TD-3233)."""
    path = tmp_path / ".shiftlead.yml"
    if bad == "bytes":
        path.write_bytes(b"flows: {}\n\xff\xfe\n")
        want = "UnicodeDecodeError"
    else:
        path.mkdir()
        want = "IsADirectoryError"
    got = flow3.repo_flows_in(tmp_path)
    assert got.problem == f".shiftlead.yml: the file could not be read ({want})"
