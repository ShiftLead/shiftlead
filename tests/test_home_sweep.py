"""The disk sweep's *home files* rule (design §4.6 *The disk sweep*, TD-2115): status-line, start-context and launch
files past `runs_keep_days` that no record names go, one a record names in any state stays, and a launch record is
never read."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks

from sessionorc import agent as agent_mod
from sessionorc import board as board_mod
from sessionorc import diskbook, homesweep, hosts, paths
from sessionorc.models import NODE_OWNED, SAME_SESSION, Session

DAY = 86400


def rec(id: str = "x", adapter_id: str | None = None, context_id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(id=id, adapter_id=adapter_id, context_id=context_id)


def put(home: Path, rel: str, days: float = 30, body: str = "x") -> Path:
    p = home / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    at = time.time() - days * DAY
    os.utime(p, (at, at))
    return p


def run(home: Path, records: list, keep: int = 14, dry: bool = False) -> diskbook.Tally:
    t = diskbook.Tally()
    homesweep.sweep(home, keep, time.time(), lambda: list(records), t, dry=dry)
    return t


FOUR = ("statusline/a.json", "statusline/context/c.json", "launch/c.context.md", "launch/a.sh")


@pytest.mark.unit
def test_each_kind_past_the_age_with_no_record_goes(tmp_path):
    files = [put(tmp_path, r) for r in FOUR]
    t = run(tmp_path, [])
    assert not any(f.exists() for f in files)
    assert set(t.gone_paths) == {str(f) for f in files}


@pytest.mark.unit
@pytest.mark.parametrize(
    "rel, holder",
    [
        ("statusline/a.json", rec("a")),
        ("statusline/context/c.json", rec(adapter_id="c")),
        ("launch/c.context.md", rec(adapter_id="c")),
        ("launch/c.context.md", rec(adapter_id="new", context_id="c")),  # a cleared session's old file
        ("launch/a.sh", rec("a")),
    ],
)
def test_one_a_record_names_is_kept_and_says_why(tmp_path, rel, holder):
    f = put(tmp_path, rel)
    t = run(tmp_path, [holder])
    assert f.exists()
    assert t.kept == [(str(f), "live record")]


@pytest.mark.unit
def test_a_young_file_and_keep_days_zero_remove_nothing(tmp_path):
    young = put(tmp_path, "statusline/y.json", days=1)
    assert run(tmp_path, []).kept == [] and young.exists()
    old = [put(tmp_path, r) for r in FOUR]
    t = run(tmp_path, [], keep=0)
    assert all(f.exists() for f in old) and t.removed == 0
    assert str(old[0]) in t.listed  # still held in the book


@pytest.mark.unit
def test_a_dead_writer_s_tmp_goes_whatever_the_records_say(tmp_path):
    tmp = put(tmp_path, "statusline/a.123.tmp")
    ctx = put(tmp_path, "statusline/context/c.123.tmp")
    fresh = put(tmp_path, "statusline/b.456.tmp", days=1)
    run(tmp_path, [rec("a"), rec(adapter_id="c")])
    assert not tmp.exists() and not ctx.exists() and fresh.exists()


@pytest.mark.unit
def test_a_launch_record_and_any_other_name_is_never_read(tmp_path):
    kept = [put(tmp_path, "launch/a@node.json"), put(tmp_path, "launch/a.json"), put(tmp_path, "launch/other.txt")]
    t = run(tmp_path, [])
    assert all(f.exists() for f in kept)
    assert not t.listed


@pytest.mark.unit
def test_a_dry_run_removes_nothing_and_counts_what_it_would(tmp_path):
    files = [put(tmp_path, r, body="12345") for r in FOUR]
    t = run(tmp_path, [], dry=True)
    assert all(f.exists() for f in files)
    assert t.removed == 20 and set(t.gone_paths) == {str(f) for f in files}


@pytest.mark.unit
def test_a_record_made_or_a_file_rewritten_after_the_weigh_keeps_it(tmp_path):
    made = put(tmp_path, "statusline/a.json")
    records: list = []
    reads = 0

    def later() -> list:
        nonlocal reads
        reads += 1
        return [rec("a")] if reads > 1 else list(records)

    t = diskbook.Tally()
    homesweep.sweep(tmp_path, 14, time.time(), later, t)
    assert made.exists() and t.kept == [(str(made), "live record")]

    rewritten = put(tmp_path, "launch/b.sh")
    t = diskbook.Tally()
    t.measure(rewritten, 1)
    os.utime(rewritten)
    homesweep._remove(str(rewritten), time.time() - 14 * DAY, lambda: False, t, False)
    assert rewritten.exists()


@pytest.mark.unit
def test_a_symlink_is_removed_as_a_link_and_its_target_stays(tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    link = tmp_path / "statusline" / "gone.json"
    link.parent.mkdir()
    link.symlink_to(target)
    at = time.time() - 30 * DAY
    os.utime(link, (at, at), follow_symlinks=False)
    run(tmp_path, [])
    assert not link.is_symlink() and target.read_text() == "keep"


@pytest.mark.unit
def test_context_id_is_the_node_s_and_no_ground_for_refusing_a_copy():
    assert "context_id" in NODE_OWNED and "context_id" not in SAME_SESSION
    s = Session(id="a", name="a", kind="interactive", adapter="shell", dir="/d", adapter_id="n", context_id="o")
    assert Session.from_dict(s.to_dict()).context_id == "o"


@pytest.mark.unit
def test_a_resume_refreshes_a_kept_file_and_reads_a_missing_one_as_gone(tmp_path):
    f = put(tmp_path, "launch/c.context.md")
    before = f.stat().st_mtime
    assert agent_mod._keep_file(f) and f.stat().st_mtime > before
    assert not agent_mod._keep_file(tmp_path / "launch" / "none.context.md")


async def test_a_forget_keeps_a_file_a_cleared_session_still_names(agent):
    await park_ticks(agent)
    file = paths.context_file("old")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("brief")
    base = {"kind": "interactive", "adapter": "shell", "dir": "/d"}
    cleared = Session(id="cleared", name="cleared", adapter_id="new", context_id="old", **base)
    other = Session(id="other", name="other", adapter_id="old", **base)
    agent.sessions.update(cleared=cleared, other=other)
    agent._forget("other")
    assert file.exists()
    agent._forget("cleared")
    assert not file.exists()


async def test_the_pass_counts_the_home_kind_and_the_dry_run_names_it(agent):
    await park_ticks(agent)
    f = put(paths.home(), "statusline/nobody.json")
    dry = await agent.rpc_disk_dry_run()
    entry = dry if "kinds" in dry else dry[agent.host]
    assert [g["path"] for g in entry["kinds"]["home"]["would_remove"]] == [str(f)]
    assert f.exists()
    tallied = agent._prune_runs(datetime.now(UTC), set())
    assert not f.exists() and tallied["home"]["removed"] == 1
    assert hosts.local_host().runs_keep_days > 0


GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(d: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(d), *args], env=GIT_ENV, check=True, capture_output=True, text=True).stdout


def aged(path: Path, days: float = 30) -> None:
    when = time.time() - days * DAY
    for d, dirs, files in os.walk(path, topdown=False):
        for n in files + dirs:
            os.utime(os.path.join(d, n), (when, when), follow_symlinks=False)
        os.utime(d, (when, when))


def board_tree(tmp_path: Path, name: str = "gone") -> tuple[Path, Path, Path]:
    """(home, the repo, its board tree), a real linked worktree at `boards/<name>/tree`, written 30 days ago."""
    home, repo = tmp_path / "home", tmp_path / "src" / name
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "f").write_text("x")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "c")
    tree = home / "boards" / name / "tree"
    tree.parent.mkdir(parents=True)
    git(repo, "worktree", "add", "-q", "--detach", str(tree))
    aged(tree)
    return home, repo, tree


def boards(home: Path, names: list[str], dry: bool = False, keep: int = 14, transcripts=()) -> diskbook.Tally:
    t = diskbook.Tally()
    pairs = [(f"/r/{n}", {"root": f"/r/{n}"}) for n in names]
    homesweep.sweep(home, keep, time.time(), list, t, dry=dry, repos=lambda: list(pairs), transcripts=transcripts)
    return t


@pytest.mark.unit
def test_an_unregistered_repo_s_board_tree_goes_with_its_registration(tmp_path):
    home, repo, tree = board_tree(tmp_path)
    t = boards(home, ["other"])
    assert not tree.exists() and not tree.parent.exists() and str(tree) in t.gone_paths
    assert str(tree) not in git(repo, "worktree", "list", "--porcelain")


@pytest.mark.unit
def test_a_registered_repo_s_board_tree_is_kept_and_named(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    t = boards(home, ["gone"])
    assert tree.exists() and (str(tree), homesweep.REGISTERED) in t.kept


@pytest.mark.unit
def test_a_reading_s_root_keeps_a_board_tree_under_another_key(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    t = diskbook.Tally()
    homesweep.sweep(home, 14, time.time(), list, t, repos=lambda: [("/k/alias", {"root": "/r/gone"})])
    assert tree.exists() and (str(tree), homesweep.REGISTERED) in t.kept


@pytest.mark.unit
def test_a_home_with_no_registered_repo_removes_no_board_tree(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    t = boards(home, [])
    assert tree.exists() and str(tree) in t.listed and not t.gone_paths


@pytest.mark.unit
def test_a_board_tree_mid_press_is_kept_busy(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    with board_mod.tree_lock_named(tree.parent.name):
        t = boards(home, ["other"])
    assert tree.exists() and (str(tree), homesweep.BUSY) in t.kept


@pytest.mark.unit
def test_a_press_on_another_repo_s_tree_keeps_no_board_tree_busy(tmp_path):
    """§4.4 *One lock a tree* (TD-3194): the sweep skips only the tree whose lock is held."""
    home, _repo, tree = board_tree(tmp_path)
    with board_mod.tree_lock_named("other"):
        t = boards(home, ["other"])
    assert not tree.exists() and str(tree) in t.gone_paths


@pytest.mark.unit
def test_a_repo_registered_since_the_weigh_keeps_its_board_tree(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    reads = iter([[("/r/other", {})], [("/r/gone", {})]])
    t = diskbook.Tally()
    homesweep.sweep(home, 14, time.time(), list, t, repos=lambda: next(reads))
    assert tree.exists() and (str(tree), homesweep.REGISTERED) in t.kept


@pytest.mark.unit
@pytest.mark.parametrize("kind", ["no .git", "a directory", "another path", "not a worktree", "a missing path"])
def test_a_tree_whose_git_is_not_a_board_tree_s_is_kept(tmp_path, kind):
    home, repo, tree = board_tree(tmp_path)
    dot = tree / ".git"
    if kind == "no .git":
        dot.unlink()
    elif kind == "a directory":
        dot.unlink()
        dot.mkdir()
    elif kind == "another path":
        (repo / ".git" / "worktrees" / "tree" / "gitdir").write_text(str(tmp_path / "elsewhere" / ".git") + "\n")
    elif kind == "not a worktree":
        dot.write_text(f"gitdir: {repo / '.git'}\n")
    else:  # a path that is not there and no `worktrees/<x>`: not a board tree, never one whose repo is gone
        dot.write_text(f"gitdir: {tmp_path / 'missing' / 'admin'}\n")
    aged(tree)
    t = boards(home, ["other"])
    assert tree.exists() and (str(tree), homesweep.NOT_BOARD) in t.kept


@pytest.mark.unit
@pytest.mark.parametrize("gone", ["repo", "registration"])
def test_a_board_tree_whose_repo_or_registration_is_gone_goes_as_a_directory(tmp_path, gone):
    home, repo, tree = board_tree(tmp_path)
    shutil.rmtree(repo if gone == "repo" else repo / ".git" / "worktrees")
    t = boards(home, ["other"])
    assert not tree.exists() and str(tree) in t.gone_paths


@pytest.mark.unit
def test_a_locked_worktree_is_kept_as_not_removed(tmp_path):
    home, repo, tree = board_tree(tmp_path)
    git(repo, "worktree", "lock", str(tree))
    aged(tree)
    t = boards(home, ["other"])
    assert tree.exists() and (str(tree), homesweep.NOT_REMOVED) in t.kept


@pytest.mark.unit
def test_a_young_board_tree_stays_and_keeps_no_reason(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    aged(tree, 1)
    t = boards(home, ["other"])
    assert tree.exists() and not t.kept and str(tree) in t.listed


@pytest.mark.unit
def test_a_dry_run_counts_a_board_tree_and_removes_nothing_even_mid_press(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    with board_mod.tree_lock_named(tree.parent.name):
        t = boards(home, ["other"], dry=True)
    assert tree.exists() and str(tree) in t.gone_paths


@pytest.mark.unit
@pytest.mark.parametrize("named", [False, True], ids=["store not named", "store inside"])
def test_a_board_tree_that_could_hold_a_transcript_store_is_kept(tmp_path, named):
    home, _repo, tree = board_tree(tmp_path)
    t = boards(home, ["other"], transcripts=[tree / "projects"] if named else None)
    assert tree.exists() and (str(tree), homesweep.HOLDS_TRANSCRIPTS) in t.kept


@pytest.mark.unit
def test_a_link_at_a_board_s_tree_is_never_followed(tmp_path):
    home = tmp_path / "home"
    target = tmp_path / "precious"
    target.mkdir()
    (target / "f").write_text("x")
    (home / "boards" / "gone").mkdir(parents=True)
    (home / "boards" / "gone" / "tree").symlink_to(target)
    t = boards(home, ["other"])
    assert (target / "f").exists() and not t.listed


@pytest.mark.unit
def test_a_board_s_directory_that_is_a_link_is_never_followed(tmp_path):
    real, _repo, tree = board_tree(tmp_path)
    home = tmp_path / "linked"
    (home / "boards").mkdir(parents=True)
    (home / "boards" / "gone").symlink_to(real / "boards" / "gone")
    t = boards(home, ["other"])
    assert tree.exists() and not t.listed and not t.gone_paths


@pytest.mark.unit
def test_a_board_tree_written_after_the_weigh_is_kept(tmp_path):
    home, _repo, tree = board_tree(tmp_path)
    reads = 0

    def repos():
        nonlocal reads
        reads += 1
        if reads == 2:  # the second read is the one under the lock, after the weigh
            (tree / "new").write_text("x")
        return [("/r/other", {})]

    t = diskbook.Tally()
    homesweep.sweep(home, 14, time.time(), list, t, repos=repos)
    assert reads == 2 and tree.exists() and (tree / "new").exists() and not t.gone_paths


@pytest.mark.unit
def test_a_relative_gitdir_under_a_symlinked_home_is_read_from_the_physical_tree(tmp_path):
    home, repo, tree = board_tree(tmp_path)
    admin = repo / ".git" / "worktrees" / "tree"
    (tree / ".git").write_text(f"gitdir: {os.path.relpath(admin, tree)}\n")
    aged(tree)
    link = tmp_path / "a" / "b" / "link"
    link.parent.mkdir(parents=True)
    link.symlink_to(home)
    boards(link, ["other"])
    assert not tree.exists() and not admin.exists()


@pytest.mark.integration
@pytest.mark.parametrize("blind", [True, False], ids=["an adapter blind", "every store named"])
async def test_the_host_agent_keeps_board_trees_while_an_adapter_cannot_name_its_stores(
    agent, tmp_path, monkeypatch, blind
):
    """TD-2564, design §9 invariant 16, §4.6 *home files*: where an adapter raised from `transcript_roots`, the host
    agent hands the home-files rule no stores, so an aged board tree of an unregistered repo stays (its other home
    files still go); with every store named the same tree goes."""
    from sessionorc import adapters
    from shiftlead.adapters.claude_code import ClaudeCodeAdapter

    await park_ticks(agent)
    home, _repo, tree = board_tree(tmp_path)
    assert home.resolve() == paths.home().resolve()  # the agent fixture's home is a link (TD-3066)
    f = put(home, "statusline/nobody.json")
    monkeypatch.setattr(agent, "_repos", {"/r/other": {"root": "/r/other"}})
    if blind:

        def cannot(self):
            raise OSError("no profile file")

        monkeypatch.setattr(ClaudeCodeAdapter, "transcript_roots", cannot)
    assert bool(adapters.transcript_roots()[1]) is blind
    agent._prune_runs(datetime.now(UTC), set())
    assert tree.exists() is blind
    assert not f.exists()
