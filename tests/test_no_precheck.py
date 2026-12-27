"""TD-2421: a team whose repo sets no `precheck` can build and review but never finish a pull request, so the
switch-over check blocks on it and the team page says it, each with the cure (design §4.9d *A team whose repo sets
no precheck says so*, §4.9e *Blockers*)."""

from __future__ import annotations

import contextlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from sessionorc import cadence
from shiftlead import cli, switchover, team_show

FLOW = {"stages": [{"name": "Build", "model": "opus"}], "audits": []}
WORDS = "gd sets no precheck, so its pull requests cannot finish"
CURE = "set precheck in gd's docs/cadence.toml"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _repo(tmp_path: Path, toml: str | None, name: str = "gd") -> Path:
    """A checkout named `name` on `main`, its `docs/cadence.toml` holding `toml` (none where None)."""
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "README").write_text("x\n")
    if toml is not None:
        (root / "docs").mkdir()
        (root / "docs" / "cadence.toml").write_text(toml)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "first")
    return root


BARE = [None, "[agent-cadence]\nref = 'abc'\n", "precheck = '  '\n"]


@pytest.mark.parametrize("toml", BARE)
def test_a_repo_with_no_precheck_on_its_default_branch_sets_none(tmp_path, toml):
    assert cadence.sets_no_precheck(_repo(tmp_path, toml))


def test_a_repo_that_sets_one_or_cannot_be_read_is_not_said_to_set_none(tmp_path):
    assert not cadence.sets_no_precheck(_repo(tmp_path, "precheck = 'pdm run test'\n"))
    assert not cadence.sets_no_precheck(_repo(tmp_path, "precheck = [\n", name="broken"))
    plain = tmp_path / "plain"
    plain.mkdir()
    assert not cadence.sets_no_precheck(plain)  # no git here: not known, so not said


def test_origins_default_branch_is_read_before_the_local_one(tmp_path):
    """The default branch as `origin` last showed it is what a pull request's precheck is read against."""
    up = _repo(tmp_path, "precheck = 'pdm run test'\n", name="up")
    clone = tmp_path / "gd"
    subprocess.run(["git", "clone", "-q", str(up), str(clone)], check=True, capture_output=True)
    _git(clone, "config", "user.email", "t@example.com")
    _git(clone, "config", "user.name", "t")
    (clone / "docs" / "cadence.toml").write_text("")
    _git(clone, "commit", "-q", "-am", "drop it locally")
    assert not cadence.sets_no_precheck(clone)
    _git(up, "rm", "-q", "docs/cadence.toml")
    _git(up, "commit", "-q", "-m", "drop it upstream")
    _git(clone, "fetch", "-q", "origin")
    assert cadence.sets_no_precheck(clone)


def _plan(roots, repo="gd"):
    org = SimpleNamespace(teams={"grind": SimpleNamespace(repo=repo, host="")}, unlanded={})
    made = [switchover.Login("claude-code", Path("/a"), "paul", ["p"], ["k"], models=["opus"])]
    doc = {"teams": {"grind": {"flow": "design-wise", "logins": ["claude-code:paul"]}}}
    offered = lambda _r: [{"name": "design-wise", "place": "builtin", "doc": FLOW, "problems": []}]  # noqa: E731
    return switchover.teams(org, doc, "h", made, roots, nodes={}, offered=offered)


def test_the_check_blocks_beforehand_on_a_team_whose_repo_sets_no_precheck(tmp_path):
    _, blockers = _plan([_repo(tmp_path, None)])
    assert blockers == [switchover.Blocker("team grind", WORDS, CURE)]
    assert not blockers[0].day  # cured beforehand: the check exits non-zero
    text = "\n".join(switchover.report("h", [], blockers))
    assert "blockers to cure beforehand" in text and WORDS in text and CURE in text


def test_the_check_names_nothing_for_a_repo_that_sets_one_or_is_not_a_checkout_here(tmp_path):
    assert _plan([_repo(tmp_path, "precheck = 'pdm run test'\n")])[1] == []
    assert _plan([])[1] == []


def _doc():
    entry = {"repo": "gd", "host": "home", "flow": "build", "logins": ["claude:a"]}
    return {"cut_over": "2026-12-01", "teams": {"t": entry}}


class _Store:
    def __init__(self, root):
        self.root = root

    def flow(self, team):
        return None

    def entries(self):
        return {}

    def reading(self):
        return contextlib.nullcontext()


@pytest.mark.parametrize(("toml", "said"), [(None, True), ("precheck = 'pdm run test'\n", False)])
def test_the_team_page_says_a_repo_sets_no_precheck_with_the_cure(tmp_path, monkeypatch, toml, said):
    root = _repo(tmp_path, toml)
    monkeypatch.setattr(team_show, "StageStore", _Store)
    monkeypatch.setattr(team_show, "audit_rounds", lambda *a, **k: {})
    monkeypatch.setattr(team_show, "_flow_doc", lambda *a: {"name": "build", **FLOW})
    head = {"word": "stopped"}
    got = team_show.call(team="t", doc=_doc(), rows={}, head=head, here="home", roots=[root])
    assert got["no_precheck"] == (f"{WORDS}: {CURE}" if said else None)
    assert got["cannot_run"] != got["no_precheck"]  # not *cannot run*: the home still starts its sessions


def test_ao_team_show_prints_that_a_repo_sets_no_precheck_with_the_cure(capsys):
    """`ao team show` says it beside *cannot run*, as the page does on the flow band (§4.9d, TD-2569)."""
    head = {"word": "stopped", "sessions": 0}
    cli._team_show_prose({"team": "t", "head": head, "no_precheck": f"{WORDS}: {CURE}"})
    assert f"{WORDS}: {CURE}" in capsys.readouterr().out.splitlines()
    cli._team_show_prose({"team": "t", "head": head, "no_precheck": None})
    assert WORDS not in capsys.readouterr().out
