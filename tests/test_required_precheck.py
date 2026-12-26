"""TD-3843: once GitHub requires `cadence/precheck` on main (design §4.9c *What the forge itself refuses on main*),
the pinned merge check's `ci` row must still judge every other check (agent-cadence#TD-426). Where the base requires
another check too, a red check nothing requires stays a note (TD-178)."""

from __future__ import annotations

import importlib.util
import sys

import pytest
from conftest import pinned_script

SHA = "a" * 40
PRECHECK = "cadence/precheck"


def _run(name: str, conclusion: str = "success") -> dict:
    return {"name": name, "status": "completed", "conclusion": conclusion}


class Forge:
    """The two reads the `ci` row makes of an open PR: the head's runs and the base's required names."""

    def __init__(self, required: list[str]):
        self.required = required

    def check_runs(self, sha: str) -> list[dict]:
        return [_run(PRECHECK), _run("build"), _run("fork-ci", "failure")]

    def required_checks(self, branch: str) -> list[str]:
        return self.required


@pytest.fixture
def gate(monkeypatch):
    path = pinned_script("check_cadence.py")
    monkeypatch.syspath_prepend(str(path.parent))  # its siblings, as it imports them itself
    spec = importlib.util.spec_from_file_location("ac_check_cadence_required", path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_precheck", lambda: ("pdm run test", None))  # this repo sets `precheck`
    return mod


def _ci(gate, monkeypatch, required: list[str]) -> dict:
    monkeypatch.setattr(gate, "FORGE", Forge(required))
    return gate._row_ci({"state": "open", "head_sha": SHA, "base": "main", "number": 7})


def test_a_red_check_fails_the_row_where_the_precheck_alone_is_required(gate, monkeypatch):
    row = _ci(gate, monkeypatch, [PRECHECK])
    assert row["status"] == "fail", row
    assert "fork-ci" in row["detail"]


def test_a_red_check_is_a_note_where_another_check_is_required_too(gate, monkeypatch):
    row = _ci(gate, monkeypatch, [PRECHECK, "build"])
    assert row["status"] == "pass", row
    assert "not required, not green: fork-ci" in row["detail"]
