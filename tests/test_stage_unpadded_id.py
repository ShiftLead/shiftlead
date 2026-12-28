"""A repo whose ledger writes its ids unpadded (`TD-8`) keeps its stage records under that spelling, while a stage
session's lane holds the normalized ref (`TD-008`, `models.normalize_ref`): `ao stage end` and `ao stage show` find
the record by either spelling and go on with the ledger's (TD-2422). Seen on guardians-devenv, the first team started
after the switch-over: its build stage of TD-8 could not end, *TD-008 has no stage record*."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from sessionorc.models import normalize_ref
from shiftlead import stage_end
from shiftlead.stage_end import PullRequest, end
from shiftlead.stagerecord import StageStore, new_record

pytestmark = pytest.mark.unit

ME = "ao-repo-build-td-8"
HEAD = "a" * 40
FLOW = {
    "format": 3,
    "name": "t",
    "max-moves": 25,
    "stages": [
        {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "review"},
        {"name": "Review", "does": "review", "model": "sonnet", "ship": {"to": "merge"}},
    ],
}


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def store(tmp_path: Path) -> StageStore:
    origin, root = tmp_path / "o.git", tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "remote", "add", "origin", str(origin))
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    git(root, "push", "-q", "origin", "main")
    s = StageStore(root)
    s.ensure_branch()
    return s


class Facts:
    def branch(self):
        return "td-8-modes"

    def worktree_head(self):
        return HEAD

    def fetched_head(self, _branch):
        return HEAD

    def pull_request(self, _branch, _number):
        return PullRequest(
            number=45,
            head=HEAD,
            branch="td-8-modes",
            state="OPEN",
            fork=False,
            precheck=True,
            files=("docs/x.md", "docs/ledger/archive/TD-8.md"),
        )

    def text_at(self, _path, _ref):
        return None

    def post_review(self, _number, _body):
        pass


def test_the_lanes_normalized_ref_finds_the_record_filed_under_the_ledgers_spelling(store):
    assert normalize_ref("TD-8") == "TD-008", "the premise: a lane holds the padded ref"
    store.put_entry(new_record("TD-8", "t", "build", holder=ME), "offered")
    assert store.entry("TD-8")["id"] == "TD-8"
    assert store.entry("TD-008")["id"] == "TD-8"
    assert store.entry("TD-80") is None and store.entry("TD-9") is None


def test_a_stage_of_an_unpadded_entry_ends_by_its_lanes_ref_and_writes_the_ledgers_id(store):
    store.put_entry(new_record("TD-8", "t", "build", holder=ME), "offered")
    got = end(store, "TD-008", ME, "work-pushed", "", FLOW, Facts(), "paul")
    assert got == {"entry": "TD-8", "outcome": "work-pushed", "went": "review", "repeat": False}
    r = store.entry("TD-8")
    assert (r["id"], r["stage"], r["holder"], r["pr"]) == ("TD-8", "review", None, 45)
    assert store.entries().keys() == {"TD-8"}, "no second record under the padded spelling"


def test_stage_show_answers_the_lanes_ref(store):
    store.put_entry(new_record("TD-8", "t", "build", holder=ME), "offered")
    assert stage_end.show(root=str(store.root), tid="TD-008")["id"] == "TD-8"


def test_stage_show_closed_answers_the_lanes_ref(store):
    store.put_entry({**new_record("TD-8", "t", "build"), "closed_at": "2026-11-28T10:00:00Z"}, "closed")
    store.keep_closed(["TD-8"], "kept")
    got = stage_end.show(root=str(store.root), tid="TD-008", closed=True)
    assert [c["id"] for c in got["closed"]] == ["TD-8"]
