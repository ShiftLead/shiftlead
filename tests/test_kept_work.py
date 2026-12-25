"""An ended run's git work is saved, not kept in place (design §4.6, TD-3856): on real git repos, each shape of work
is saved, read back equal from the file alone and its directory removed; the directory stays whole where a step
fails, a bound is passed or the home is not the default path."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import stat
import subprocess
import tarfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import diskbook, hosts, keptwork, paths, scratch

ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}
HOUR = 3600


def git(d, *args) -> str:
    return subprocess.run(["git", "-C", str(d), *args], env=ENV, check=True, capture_output=True, text=True).stdout


def commit(d, name: str, text: str, msg: str = "c") -> str:
    p = Path(d) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    git(d, "add", "-A")
    git(d, "commit", "-qm", msg)
    return git(d, "rev-parse", "HEAD").strip()


def repo(d: Path) -> Path:
    d.mkdir(parents=True)
    git(d, "init", "-q", "-b", "main")
    return d


def age(path: Path, seconds: float = 2 * HOUR) -> None:
    t = time.time() - seconds
    for dirpath, dirs, files in os.walk(path):
        for n in dirs + files:
            os.utime(os.path.join(dirpath, n), (t, t), follow_symlinks=False)
    os.utime(path, (t, t))


@pytest.fixture(autouse=True)
def _no_git_config(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "scr"
    r.mkdir()
    yield r
    # a failed test's folder of mode 000 would stop pytest removing its tree
    subprocess.run(["chmod", "-R", "u+rwX", str(r)], check=True)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


def made(root: Path, home: Path, rid: str = "ao-x-1") -> Path:
    p = scratch.parent(root)
    p.mkdir(mode=0o700, exist_ok=True)
    d = p / secrets.token_hex(4)
    d.mkdir(mode=0o700)
    scratch.write_owner(d, rid, home)
    return d


def run(root, home, saver=None, live=lambda _p: False, **kw):
    """One hourly pass's scratch rule and its flush; returns what was kept."""
    saver = saver or keptwork.Saver(home, "h")
    kept = scratch.sweep(root, home, {}, 24, time.time(), live, [], saver=saver, **kw)
    return kept + saver.flush()


def saved(home: Path) -> list[Path]:
    return sorted(keptwork.directory(home).glob("*.tar.gz"))


def unpack(home: Path, to: Path) -> tuple[dict, Path]:
    """The one saved file, extracted, and its `work.json`."""
    [file] = saved(home)
    to.mkdir(parents=True, exist_ok=True)
    with tarfile.open(file) as tar:
        tar.extractall(to, filter="tar")
    return json.loads((to / "work.json").read_text()), to


def store(meta: dict, path: str) -> dict:
    [got] = [s for s in meta["stores"] if s["path"] == path]
    return got


def restore(out: Path, got: dict, to: Path, base: Path | None = None) -> Path:
    """The store's commits in a new repo (or a clone of `base`), every ref of its bundle under `refs/kept/`, after the
    lower-numbered bundles of the same file, which it may need."""
    if base is None:
        to.mkdir(parents=True)
        git(to, "init", "-q", "--bare")
    else:
        git(base.parent, "clone", "-q", "--bare", str(base), str(to))
    for n in range(1, got["n"]):
        if (earlier := out / str(n) / "commits.bundle").exists():
            git(to, "fetch", "-q", str(earlier), f"refs/*:refs/earlier/{n}/*")
    if (own := out / str(got["n"]) / "commits.bundle").exists():
        git(to, "fetch", "-q", str(own), "refs/*:refs/kept/*")
    return to


def show(where: Path, rev: str, name: str) -> str:
    return git(where, "show", f"{rev}:{name}")


# -- each shape is saved, read back equal and removed -------------------------------------------------------------


def test_a_clone_of_a_local_repo_restores_once_that_repo_is_gone(root, home, tmp_path):
    """A path remote is not one: its commits are saved, so the file alone restores them."""
    d = made(root, home)
    source = repo(tmp_path / "source")
    base = commit(source, "a.txt", "a\n")
    git(d, "clone", "-q", str(source), str(d / "repo"))
    tip = commit(d / "repo", "b.txt", "b\n")
    (d / "repo" / "a.txt").write_text("changed\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    shutil.rmtree(source)
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "repo")
    assert got["needs"] == [] and got["head"] == tip and got["branch"] == "main" and " M a.txt" in got["status"]
    back = restore(out, got, tmp_path / "back")
    assert show(back, "refs/kept/heads/main", "b.txt") == "b\n" and show(back, base, "a.txt") == "a\n"
    assert (out / str(got["n"]) / "files" / "a.txt").read_text() == "changed\n"


def test_a_network_remote_s_commits_are_left_out(root, home, tmp_path):
    d = made(root, home)
    source = repo(tmp_path / "source")
    commit(source, "a.txt", "a\n")
    git(d, "clone", "-q", str(source), str(d / "repo"))
    git(d / "repo", "remote", "set-url", "origin", "https://example.invalid/x.git")
    base = git(d / "repo", "rev-parse", "HEAD").strip()
    commit(d / "repo", "b.txt", "b\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "repo")
    assert got["needs"] == [base] and got["remotes"] == {"origin": "https://example.invalid/x.git"}
    back = restore(out, got, tmp_path / "back", base=source)
    assert show(back, "refs/kept/heads/main", "b.txt") == "b\n"


@pytest.mark.parametrize(
    ("url", "net"),
    [
        ("https://github.com/a/b.git", True),
        ("ssh://git@host.example/a", True),
        ("git@github.com:a/b.git", True),
        ("host:a/b", True),
        ("/srv/a.git", False),
        ("../a", False),
        ("file:///srv/a.git", False),
        ("https://localhost/a", False),
        ("ssh://127.0.0.1/a", False),
        ("ext::sh -c x", False),
        ("C:/x", False),
        ("", False),
    ],
)
def test_only_a_network_address_is_a_remote_that_holds_work(url, net):
    assert keptwork.network_url(url) is net


def test_stashes_staged_modified_untracked_and_a_tag_only_commit(root, home, tmp_path):
    d = made(root, home)
    c = repo(d / "repo")
    commit(c, "a.txt", "a\n")
    commit(c, ".gitignore", "*.log\n")
    git(c, "checkout", "-q", "-b", "side")
    tagged = commit(c, "t.txt", "tagged\n")
    git(c, "tag", "v1")
    git(c, "checkout", "-q", "main")
    git(c, "branch", "-q", "-D", "side")
    for text in ("one\n", "two\n"):
        (c / "a.txt").write_text(text)
        git(c, "stash", "-q")
    (c / "staged.txt").write_text("staged\n")
    git(c, "add", "staged.txt")
    (c / "staged.txt").write_text("staged, then changed\n")
    (c / "a.txt").write_text("modified\n")
    (c / "sub").mkdir()
    (c / "sub" / "new file").write_text("untracked\n")
    (c / "link").symlink_to("a.txt")
    (c / "ignored.log").write_text("no\n")
    (d / "notes.md").write_text("loose\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "repo")
    files = out / str(got["n"]) / "files"
    assert (files / "a.txt").read_text() == "modified\n"
    assert (files / "staged.txt").read_text() == "staged, then changed\n"
    assert (files / "sub" / "new file").read_text() == "untracked\n"
    assert os.readlink(files / "link") == "a.txt"
    everything = [str(p.relative_to(out)) for p in out.rglob("*")]
    assert not any("ignored.log" in n or "notes.md" in n for n in everything)
    back = restore(out, got, tmp_path / "back")
    assert [show(back, f"refs/kept/kept/stash/{i}", "a.txt") for i in (0, 1)] == ["two\n", "one\n"]
    assert show(back, "refs/kept/tags/v1", "t.txt") == "tagged\n" and git(back, "rev-parse", "refs/kept/tags/v1")
    assert git(back, "rev-parse", "refs/kept/tags/v1").strip() == tagged
    check = tmp_path / "apply"
    git(tmp_path, "clone", "-q", str(back), str(check))
    git(check, "fetch", "-q", "origin", "refs/kept/heads/main")
    git(check, "checkout", "-q", "FETCH_HEAD")
    git(check, "apply", "--index", str(out / str(got["n"]) / "staged.patch"))
    assert (check / "staged.txt").read_text() == "staged\n"


def test_a_detached_head_a_repo_with_no_commit_and_a_bare_repo(root, home, tmp_path):
    d = made(root, home)
    det = repo(d / "detached")
    commit(det, "a.txt", "a\n")
    git(det, "checkout", "-q", "--detach")
    lone = commit(det, "d.txt", "d\n")
    fresh = repo(d / "fresh")
    (fresh / "only.txt").write_text("only\n")
    (fresh / "added.txt").write_text("added\n")
    git(fresh, "add", "added.txt")
    bare = d / "bare.git"
    git(d, "clone", "-q", "--bare", str(det), str(bare))
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "detached")
    assert got["branch"] is None and got["head"] == lone
    assert got["refs"]["refs/kept/HEAD"] == lone
    assert show(restore(out, got, tmp_path / "b1"), lone, "d.txt") == "d\n"  # by sha: an earlier bundle may hold it
    got = store(meta, "fresh")
    assert got["head"] is None and not (out / str(got["n"]) / "commits.bundle").exists()
    assert (out / str(got["n"]) / "files" / "only.txt").read_text() == "only\n"
    assert "added.txt" in (out / str(got["n"]) / "staged.patch").read_text()
    got = store(meta, "bare.git")
    assert not (out / str(got["n"]) / "files").exists()
    assert show(restore(out, got, tmp_path / "b2"), got["refs"]["refs/heads/main"], "a.txt") == "a\n"


def test_a_worktree_is_saved_by_its_own_branch_and_pruned(root, home, tmp_path):
    d = made(root, home)
    main = repo(tmp_path / "main")
    commit(main, "a.txt", "a\n")
    git(main, "branch", "other")
    git(main, "worktree", "add", "-q", "-b", "work", str(d / "wt"))
    tip = commit(d / "wt", "w.txt", "w\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    assert str(d / "wt") not in git(main, "worktree", "list")
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "wt")
    heads = git(tmp_path, "bundle", "list-heads", str(out / str(got["n"]) / "commits.bundle"))
    assert f"{tip} refs/heads/work" in heads and "refs/heads/other" not in heads


def test_a_nested_repo_is_a_store_of_its_own(root, home, tmp_path):
    d = made(root, home)
    outer = repo(d / "outer")
    commit(outer, "a.txt", "a\n")
    inner = repo(outer / "inner")
    commit(inner, "i.txt", "i\n")
    (inner / "i.txt").write_text("inner changed\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "outer/inner")
    assert (out / str(got["n"]) / "files" / "i.txt").read_text() == "inner changed\n"
    assert not (out / str(store(meta, "outer")["n"]) / "files" / "inner").exists()


@pytest.mark.parametrize("how", ["gone-worktree", "bad-head"])
def test_a_store_git_cannot_read_is_saved_whole(how, root, home, tmp_path):
    d = made(root, home)
    if how == "gone-worktree":
        main = repo(tmp_path / "main")
        commit(main, "a.txt", "a\n")
        git(main, "worktree", "add", "-q", "-b", "work", str(d / "wt"))
        shutil.rmtree(main)
        kept, name = d / "wt", "wt"
    else:
        kept, name = repo(d / "repo"), "repo"
        commit(kept, "a.txt", "a\n")
        (kept / ".git" / "HEAD").write_text("garbage\n")
    age(d)
    want = {str(p.relative_to(kept)): p.read_bytes() for p in kept.rglob("*") if p.is_file()}
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, name)
    files = out / str(got["n"]) / "files"
    assert got["whole"] and {str(p.relative_to(files)): p.read_bytes() for p in files.rglob("*") if p.is_file()} == want


def test_history_two_clones_share_is_saved_once_and_both_restore(root, home, tmp_path):
    d = made(root, home)
    source = repo(tmp_path / "source")
    commit(source, "a.txt", "a\n")
    for name in ("one", "two", "three"):
        git(d, "clone", "-q", str(source), str(d / name))
        (d / name / "a.txt").write_text(f"{name}\n")
    commit(d / "three", "own.txt", "own\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    shutil.rmtree(source)
    meta, out = unpack(home, tmp_path / "out")
    bundles = sorted(str(p.relative_to(out)) for p in out.rglob("commits.bundle"))
    first, third = store(meta, "one"), store(meta, "three")  # in path order: one, three, two
    assert bundles == [f"{first['n']}/commits.bundle", f"{third['n']}/commits.bundle"]
    assert store(meta, "two")["needs"] == [] and store(meta, "two")["refs"]["refs/heads/main"] in third["needs"]
    assert show(restore(out, third, tmp_path / "back"), "refs/kept/heads/main", "own.txt") == "own\n"


def test_a_test_run_s_own_trees_are_neither_weighed_nor_saved(root, home, tmp_path):
    only = made(root, home, "ao-t-1")
    fixture = repo(only / "pytest-of-x" / "pytest-0" / "r")
    (fixture / "f").write_text("f\n")
    age(only)
    assert run(root, home) == [] and not only.exists() and not saved(home)  # nothing to save: it just goes
    both = made(root, home, "ao-t-2")
    fixture = repo(both / "pytest-of-x" / "pytest-0" / "r")
    (fixture / "f").write_text("f\n")
    (repo(both / "mine") / "g").write_text("g\n")
    age(both)
    assert run(root, home) == [] and not both.exists()
    meta, _ = unpack(home, tmp_path / "out")
    assert [s["path"] for s in meta["stores"]] == ["mine"]


# -- what the review of #6861 found ------------------------------------------------------------------------------


def test_a_tracking_branch_with_a_commit_of_its_own_is_saved(root, home, tmp_path):
    """The weigh of such a branch merges it into its upstream, which writes objects: a save that wrote in the
    store would then read *written during the save* on every pass."""
    origin = repo(tmp_path / "origin")
    commit(origin, "a.txt", "a\n")
    d = made(root, home)
    git(d, "clone", "-q", str(origin), "c")
    c = d / "c"
    git(c, "remote", "set-url", "origin", "https://example.invalid/r.git")
    git(c, "checkout", "-q", "-b", "f", "origin/main")
    mine = commit(c, "mine.txt", "mine\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "c")
    assert show(restore(out, got, tmp_path / "back", base=origin), mine, "mine.txt") == "mine\n"


def restore_alone(out: Path, got: dict, to: Path) -> Path:
    """A store's commits in an empty repo, as *Reading it back* says: the lower-numbered bundles it may need, then
    its `shallow` file where it has one, then its own bundle."""
    to.mkdir(parents=True)
    git(to, "init", "-q", "--bare")
    for n in range(1, got["n"]):
        if (earlier := out / str(n) / "commits.bundle").exists() and not (out / str(n) / "shallow").exists():
            git(to, "fetch", "-q", str(earlier), f"refs/*:refs/earlier/{n}/*")
    if (cut := out / str(got["n"]) / "shallow").exists():
        shutil.copyfile(cut, to / "shallow")
    git(to, "fetch", "-q", str(out / str(got["n"]) / "commits.bundle"), "refs/*:refs/kept/*")
    git(to, "fsck", "--connectivity-only")
    return to


def _history(at: Path) -> list[str]:
    repo(at)
    return [commit(at, f"{i}.txt", f"{i}\n") for i in range(4)]


def test_a_shallow_clone_restores_from_the_file_alone(root, home, tmp_path):
    source = tmp_path / "source"
    _history(source)
    d = made(root, home)
    git(d, "clone", "-q", "--depth", "1", f"file://{source}", "s")
    mine = commit(d / "s", "mine.txt", "mine\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    shutil.rmtree(source)
    meta, out = unpack(home, tmp_path / "out")
    back = restore_alone(out, store(meta, "s"), tmp_path / "back")
    assert show(back, mine, "mine.txt") == "mine\n" and show(back, mine, "3.txt") == "3\n"


@pytest.mark.parametrize("shallow", ["a-shallow", "c-shallow"])
def test_a_shallow_clone_s_tips_are_left_out_of_no_other_bundle(shallow, root, home, tmp_path):
    """The shallow store holds its tip without that commit's parents: before or after it, the full repo keeps
    them all."""
    d = made(root, home)
    shas = _history(d / "b-full")
    git(d, "clone", "-q", "--depth", "1", f"file://{d / 'b-full'}", shallow)
    (d / shallow / "new.txt").write_text("n\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    back = restore_alone(out, store(meta, "b-full"), tmp_path / "back")
    assert git(back, "rev-list", shas[-1]).split() == shas[::-1]
    cut = store(meta, shallow)
    if (out / str(cut["n"]) / "commits.bundle").exists():  # none where the full repo's bundle holds its tip
        restore_alone(out, cut, tmp_path / "cut")


@pytest.mark.parametrize("remote", ["local", "network"])
def test_a_shallow_clone_s_own_commit_restores_on_what_it_needs(remote, root, home, tmp_path):
    """On a full store's lower-numbered bundle, or in a clone of its network remote."""
    d = made(root, home)
    source = d / "b-full" if remote == "local" else tmp_path / "source"
    _history(source)
    git(d, "clone", "-q", "--depth", "1", f"file://{source}", "c-shallow")
    if remote == "network":
        git(d / "c-shallow", "remote", "set-url", "origin", "https://example.invalid/r.git")
    mine = commit(d / "c-shallow", "mine.txt", "mine\n")
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, "c-shallow")
    assert got["shallow"] and got["needs"]
    if remote == "network":
        back = restore(out, got, tmp_path / "back", base=source)
    else:
        back = restore_alone(out, got, tmp_path / "back")
    assert show(back, mine, "mine.txt") == "mine\n" and show(back, mine, "3.txt") == "3\n"


def test_a_store_saved_whole_at_its_bundle_leaves_nothing_out_of_the_others(root, home, tmp_path, monkeypatch):
    d = made(root, home)
    shas = _history(d / "b-full")
    git(d, "clone", "-q", str(d / "b-full"), "a-first")
    (d / "a-first" / "new.txt").write_text("n\n")
    age(d)
    real = keptwork._bundle

    def broken(store, *a):
        if store.name == "a-first":
            raise keptwork._Unreadable("missing objects")
        return real(store, *a)

    monkeypatch.setattr(keptwork, "_bundle", broken)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    assert store(meta, "a-first")["whole"]
    back = restore_alone(out, store(meta, "b-full"), tmp_path / "back")
    assert git(back, "rev-list", shas[-1]).split() == shas[::-1]


@pytest.mark.parametrize("pressure", [False, True])
def test_a_directory_saved_but_not_removed_is_not_saved_again(pressure, root, home, monkeypatch):
    d = _dirty(root, home)
    real = scratch._remove

    def denied(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(scratch, "_remove", denied)
    kept = [(str(d), keptwork.UNREMOVED)]
    for _ in range(3):  # each pass reads the mark from disk.json, as a restarted host agent does
        assert run(root, home, saver=keptwork.Saver(home, "h", pressure=pressure)) == kept
    assert len(saved(home)) == 1 and d.exists()
    (d / "repo" / "later.txt").write_text("later\n")
    age(d)
    assert run(root, home) == kept and len(saved(home)) == 2  # changed, so saved again
    saved(home)[0].unlink()
    saved(home)[0].unlink()
    assert run(root, home) == kept and len(saved(home)) == 1  # its file gone, so saved again
    monkeypatch.setattr(scratch, "_remove", real)
    assert run(root, home) == [] and not d.exists() and len(saved(home)) == 1
    assert diskbook.unfit_state(home) == {}


def _tracking(root, home, tmp_path) -> Path:
    """A directory with a clone whose branch tracks its upstream and has a commit of its own: the weigh that makes a
    trial merge writes into such a store."""
    origin = repo(tmp_path / "origin")
    commit(origin, "a.txt", "a\n")
    d = made(root, home)
    git(d, "clone", "-q", str(origin), "c")
    git(d / "c", "remote", "set-url", "origin", "https://example.invalid/r.git")
    git(d / "c", "checkout", "-q", "-b", "f", "origin/main")
    commit(d / "c", "mine.txt", "mine\n")
    return d


def _ended(root, home, d: Path, saver=None) -> list[tuple[str, str]]:
    """One hourly pass over `d`, its record long ended: a part removal writes in the directory, which would hold an
    unnamed one for an hour."""
    saver = saver or keptwork.Saver(home, "h")
    named = {str(d): ("ao-x-1", time.time() - 48 * HOUR)}
    kept = scratch.sweep(root, home, named, 24, time.time(), lambda _p: False, [], saver=saver)
    return kept + saver.flush()


def _stuck(monkeypatch) -> Callable[[], None]:
    """Any file named `stuck` cannot be removed, as another user's cannot. Returns the cure."""
    real = os.unlink

    def unlink(p, *a, **k):
        if os.path.basename(os.fspath(p)) == "stuck":
            raise PermissionError(13, "Permission denied")
        return real(p, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    return lambda: monkeypatch.setattr(os, "unlink", real)


@pytest.mark.parametrize("pressure", [False, True])
def test_a_removal_that_fails_part_way_is_tried_again_and_saves_once(pressure, root, home, tmp_path, monkeypatch):
    d = _tracking(root, home, tmp_path)
    (d / "sub").mkdir()
    (d / "sub" / "stuck").write_text("s\n")
    age(d)
    cure = _stuck(monkeypatch)
    for _ in range(4):
        got = _ended(root, home, d, keptwork.Saver(home, "h", pressure=pressure))
        assert got == [(str(d), keptwork.UNREMOVED)]
        assert scratch.owner(d), "the next pass knows whose it is"
    assert len(saved(home)) == 1
    cure()
    assert _ended(root, home, d) == [] and not d.exists() and len(saved(home)) == 1


def test_a_removal_that_fails_with_no_git_work_says_so(root, home, monkeypatch):
    d = made(root, home)
    (d / "sub").mkdir()
    (d / "sub" / "stuck").write_text("s\n")
    age(d)
    _stuck(monkeypatch)
    for _ in range(2):
        assert _ended(root, home, d) == [(str(d), keptwork.UNREMOVED)]
        assert scratch.owner(d)


def test_a_tracking_branch_saved_and_not_removed_is_not_saved_again(root, home, tmp_path, monkeypatch):
    d = _tracking(root, home, tmp_path)
    age(d)

    def denied(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(scratch, "_remove", denied)
    for _ in range(4):
        assert _ended(root, home, d) == [(str(d), keptwork.UNREMOVED)]
    assert len(saved(home)) == 1


# -- the directory stays whole ------------------------------------------------------------------------------------


def _dirty(root, home, rid="ao-x-1") -> Path:
    d = made(root, home, rid)
    (repo(d / "repo") / "new.txt").write_text("n\n")
    age(d)
    return d


def _whole(d: Path, home: Path) -> None:
    assert (d / "repo" / "new.txt").read_text() == "n\n" and not saved(home)
    left = list(keptwork.directory(home).iterdir()) if keptwork.directory(home).exists() else []
    assert left == []  # no `.part`, no throwaway repo


def test_a_process_holding_a_path_keeps_it(root, home):
    d = _dirty(root, home)
    p = subprocess.Popen(["sleep", "30"], cwd=d / "repo")
    try:
        assert run(root, home) == [(str(d), keptwork.IN_USE)]
    finally:
        p.kill()
        p.wait()
    _whole(d, home)


def test_a_write_since_the_save_began_keeps_it(root, home, monkeypatch):
    d = _dirty(root, home)
    real = keptwork._read_back

    def late(*a):
        real(*a)
        (d / "repo" / "late.txt").write_text("late\n")

    monkeypatch.setattr(keptwork, "_read_back", late)
    assert run(root, home) == [(str(d), keptwork.WRITTEN)]
    _whole(d, home)


def test_a_record_live_again_keeps_it(root, home, monkeypatch):
    d = _dirty(root, home)
    state = {"live": False}
    real = keptwork._read_back

    def resume(*a):
        real(*a)
        state["live"] = True

    monkeypatch.setattr(keptwork, "_read_back", resume)
    assert run(root, home, live=lambda _p: state["live"]) == [(str(d), "live record")]
    _whole(d, home)


@pytest.mark.parametrize("how", ["branch", "only-work", "bare", "stash-log", "broken-ref"])
def test_a_repo_git_reads_in_part_is_saved_whole(how, root, home, tmp_path):
    d = made(root, home)
    r = repo(d / "r")
    commit(r, "a", "a\n")
    git(r, "switch", "-qc", "other")
    lost = commit(r, "a", "other\n")
    git(r, "switch", "-q", "main")
    if how == "only-work":  # main is pushed, so nothing but the skipped branch is work
        git(tmp_path, "clone", "-q", "--bare", "--single-branch", "--branch", "main", str(r), str(tmp_path / "up.git"))
        git(r, "remote", "add", "origin", str(tmp_path / "up.git"))
        git(r, "fetch", "-q", "origin")
        git(r, "branch", "-q", "--set-upstream-to=origin/main", "main")
    at = r / ".git" / "refs" / "heads" / "other"
    if how == "stash-log":
        for text in ("one\n", "two\n"):
            (r / "a").write_text(text)
            git(r, "stash", "-q")
        at = r / ".git" / "logs" / "refs" / "stash"
        lost = git(r, "rev-parse", "stash@{1}").strip()
    kept = r
    if how == "bare":
        kept = d / "b.git"
        git(d, "clone", "-q", "--bare", str(r), str(kept))
        shutil.rmtree(r)
        at = kept / "refs" / "heads" / "other"
        if not at.exists():  # a local clone packs its refs
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_text(lost + "\n")
    if how == "broken-ref":
        at.write_text("")
    else:
        os.chmod(at, 0)
    age(d)
    assert run(root, home) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    got = store(meta, str(kept.relative_to(d)))
    assert got["whole"]
    files = out / str(got["n"]) / "files"
    back = files / ".git" if how != "bare" else files
    assert git(back, "cat-file", "-t", lost).strip() == "commit"
    if how != "broken-ref":
        saved_at = files / at.relative_to(kept)
        assert stat.S_IMODE(saved_at.stat().st_mode) == 0
        saved_at.chmod(0o600)
        ref = "stash@{1}" if how == "stash-log" else "other"
        assert git(back, "rev-parse", ref).strip() == lost


@pytest.mark.parametrize("name", [".git/refs/heads", ".git/logs"])
def test_a_git_directory_that_cannot_be_listed_is_opened_and_its_work_saved(name, root, home, tmp_path):
    d = _dirty(root, home)
    r = d / "repo"
    commit(r, "a", "a\n")
    (r / "a").write_text("stashed\n")
    git(r, "stash", "-q")
    tip, stashed = (git(r, "rev-parse", ref).strip() for ref in ("HEAD", "stash@{0}"))
    age(d)
    os.chmod(r / name, 0)
    assert _ended(root, home, d) == [] and not d.exists()
    meta, out = unpack(home, tmp_path / "out")
    back = restore(out, store(meta, "repo"), tmp_path / "back")
    for sha in (tip, stashed):
        assert git(back, "cat-file", "-t", sha).strip() == "commit"


@pytest.mark.parametrize("name", [".git/refs/heads", ".git/logs"])
def test_a_git_directory_that_cannot_be_opened_keeps_the_directory(name, root, home, monkeypatch):
    d = _dirty(root, home)
    commit(d / "repo", "a", "a\n")
    at = d / "repo" / name
    mode = stat.S_IMODE(at.stat().st_mode)
    age(d)
    os.chmod(at, 0)
    real = os.chmod

    def chmod(p, *a, **k):
        if os.fspath(p) == str(at):
            raise PermissionError(p)
        return real(p, *a, **k)

    monkeypatch.setattr(os, "chmod", chmod)
    try:
        assert _ended(root, home, d) == [(str(d), keptwork.FAILED)] and d.exists() and not saved(home)
    finally:
        real(at, mode)


@pytest.mark.parametrize("how", ["clone", "whole"])
def test_a_file_with_no_read_permission_is_saved_with_its_mode_and_the_directory_goes(how, root, home, tmp_path):
    d = made(root, home)
    r = repo(d / "r")
    commit(r, "tracked", "committed\n")
    (r / "tracked").write_text("edited\n")
    (r / "untracked").write_text("new\n")
    if how == "whole":
        (r / ".git" / "HEAD").write_text("not a ref\n")
    for name in ("tracked", "untracked"):
        os.chmod(r / name, 0)
    age(d)
    assert run(root, home) == [] and not d.exists()
    [file] = saved(home)
    with tarfile.open(file) as tar:
        meta = json.load(tar.extractfile("work.json"))
        assert bool(meta["stores"][0].get("whole")) == (how == "whole")
        for name, text in (("tracked", b"edited\n"), ("untracked", b"new\n")):
            member = tar.getmember(f"1/files/{name}")
            assert member.mode == 0 and tar.extractfile(member).read() == text


@pytest.mark.parametrize("fails", [False, True])
def test_a_file_s_mode_is_put_back_after_its_open(fails, root, home, monkeypatch):
    d = _dirty(root, home)
    at = d / "repo" / "locked"
    at.write_text("x")
    os.chmod(at, 0o020)
    age(d)
    real_open = os.open
    if fails:  # the second open, after the mode is given, fails too

        def refused(path, *a, **k):
            if Path(path) == at:
                raise PermissionError(13, "Permission denied")
            return real_open(path, *a, **k)

        monkeypatch.setattr(os, "open", refused)
    seen: list[int] = []
    real_unchanged = keptwork.unchanged

    def look(*a):
        seen.append(stat.S_IMODE(at.stat().st_mode))
        return real_unchanged(*a)

    monkeypatch.setattr(keptwork, "unchanged", look)
    got = run(root, home)
    if fails:
        assert got == [(str(d), keptwork.FAILED)] and stat.S_IMODE(at.stat().st_mode) == 0o020
    else:
        assert got == [] and seen == [0o020]


def test_an_unreadable_file_of_another_uid_still_fails_the_save(root, home, monkeypatch):
    d = _dirty(root, home)
    at = d / "repo" / "locked"
    at.write_text("x")
    os.chmod(at, 0)
    age(d)
    uid = os.getuid()
    real = keptwork._open

    def as_another(path, st):
        monkeypatch.setattr(os, "getuid", lambda: uid + 1)
        try:
            return real(path, st)
        finally:
            monkeypatch.setattr(os, "getuid", lambda: uid)

    monkeypatch.setattr(keptwork, "_open", as_another)
    assert run(root, home) == [(str(d), keptwork.FAILED)]
    assert d.exists() and stat.S_IMODE(at.stat().st_mode) == 0


@pytest.mark.parametrize("how", ["no-room", "reads-back-wrong"])
def test_a_save_that_fails_keeps_it_and_is_tried_again_after_the_untried(how, root, home, monkeypatch):
    d = _dirty(root, home)
    if how == "no-room":

        def full(*_a, **_k):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(keptwork, "_write", full)
    else:
        real = keptwork._write
        monkeypatch.setattr(keptwork, "_write", lambda *a: {n: (k, "0" * 64) for n, (k, _v) in real(*a).items()})
    assert run(root, home) == [(str(d), keptwork.FAILED)]
    _whole(d, home)
    mark = diskbook.unfit_state(home)[str(d)]
    assert mark["why"] == keptwork.FAILED and not mark["cut"]
    monkeypatch.undo()
    assert run(root, home) == [] and not d.exists()  # the next pass
    assert diskbook.unfit_state(home) == {}


@pytest.mark.parametrize(
    ("bound", "value", "why"), [("WORK_SAVE_S", 0.0, keptwork.CUT), ("WORK_SAVE_MAX", 10, keptwork.TOO_LARGE)]
)
def test_a_save_past_a_bound_is_remembered_for_a_day_a_restart_included(bound, value, why, root, home, monkeypatch):
    d = _dirty(root, home)
    monkeypatch.setattr(keptwork, bound, value)
    assert run(root, home) == [(str(d), why)]
    _whole(d, home)
    monkeypatch.undo()
    # a new saver reads the mark from `disk.json`, as a restarted host agent does, and a pass's write carries it over
    diskbook.write(home, "h", {}, {}, "now", datetime.now(UTC))
    assert run(root, home) == [(str(d), why)] and d.exists()
    got = json.loads((home / diskbook.FILE).read_text())
    got["unfit"][str(d)]["at"] -= keptwork.WORK_SAVE_RETRY + 1
    (home / diskbook.FILE).write_text(json.dumps(got))
    assert run(root, home) == [] and not d.exists()


def test_the_untried_go_first_so_five_that_never_fit_do_not_stop_a_sixth(root, home, monkeypatch):
    never = [_dirty(root, home, f"ao-n-{i}") for i in range(5)]
    now = time.time() - keptwork.WORK_SAVE_RETRY - 1
    diskbook.set_unfit(home, "h", {str(d): {"why": keptwork.CUT, "at": now, "cut": True} for d in never})
    sixth = _dirty(root, home, "ao-s-6")
    order: list[str] = []
    real = keptwork.save

    def spy(path, *a):
        order.append(str(path))
        if path != sixth:
            raise keptwork.Cut
        return real(path, *a)

    monkeypatch.setattr(keptwork, "save", spy)
    run(root, home)
    assert order[0] == str(sixth) and not sixth.exists() and all(d.exists() for d in never)


def test_the_pass_starts_no_save_once_its_budget_is_spent(root, home, monkeypatch):
    a, b = _dirty(root, home, "ao-a-1"), _dirty(root, home, "ao-b-2")
    saver = keptwork.Saver(home, "h")
    saver.budget = 0.0
    assert sorted(run(root, home, saver)) == sorted([(str(a), scratch.GIT_WORK), (str(b), scratch.GIT_WORK)])
    assert a.exists() and b.exists() and diskbook.unfit_state(home) == {}


def test_a_save_the_pressure_pass_cuts_is_not_marked(root, home, monkeypatch):
    d = _dirty(root, home)
    saver = keptwork.Saver(home, "h", pressure=True)
    assert saver.budget == keptwork.WORK_SAVE_PRESSURE_S

    def cut(*_a):
        raise keptwork.Cut

    monkeypatch.setattr(keptwork, "save", cut)
    assert run(root, home, saver) == [(str(d), keptwork.CUT)]
    assert diskbook.unfit_state(home) == {}
    monkeypatch.undo()
    assert run(root, home) == [] and not d.exists()  # the next hourly pass


def test_rule_two_saves_and_removes_an_ended_run_s_directory(root, home):
    d = _dirty(root, home)
    saver = keptwork.Saver(home, "h", pressure=True)
    named = {str(d): ("ao-x-1", time.time() - 2 * HOUR)}
    import threading

    got = scratch.reclaim(root, home, named, lambda _p: False, [], lambda: 0.1, time.time(), threading.Lock(), saver)
    assert not d.exists() and len(saved(home)) == 1 and got["removed"] > 0


def test_a_live_run_s_is_untouched_and_a_dry_run_writes_nothing(root, home, tmp_path):
    live, ended = _dirty(root, home, "ao-l-1"), _dirty(root, home, "ao-e-2")
    tally = diskbook.Tally()
    saver = keptwork.Saver(home, "h", dry=True)
    named = {str(live): ("ao-l-1", None), str(ended): ("ao-e-2", time.time() - 25 * HOUR)}
    kept = scratch.sweep(root, home, named, 24, time.time(), lambda _p: False, [], tally, dry=True, saver=saver)
    assert kept + saver.flush() == []
    assert list(tally.gone_paths) == [str(ended)] and live.exists() and ended.exists()
    assert not keptwork.directory(home).exists() and not (home / diskbook.FILE).exists()


def test_a_file_of_a_taken_name_gets_a_number(root, home, tmp_path):
    first = _dirty(root, home)
    run(root, home)
    [one] = saved(home)
    again = scratch.parent(root) / first.name  # a run's twin has the run's own token
    again.mkdir(mode=0o700)
    scratch.write_owner(again, "ao-x-1", home)
    (repo(again / "repo") / "new.txt").write_text("n\n")
    age(again)
    run(root, home)
    assert [p.name for p in saved(home)] == [one.name.replace(".tar.gz", "-2.tar.gz"), one.name]
    assert one.stat().st_mode & 0o777 == 0o600 and keptwork.directory(home).stat().st_mode & 0o777 == 0o700
    assert keptwork.reading(home) == {
        "dir": str(keptwork.directory(home)),
        "count": 2,
        "bytes": sum(p.stat().st_size for p in saved(home)),
    }


@pytest.mark.parametrize(("days", "goes"), [(30, True), (0, False)])
def test_a_saved_file_goes_after_its_days_and_never_at_zero(days, goes, home):
    out = keptwork.directory(home)
    out.mkdir(mode=0o700)
    old, young = out / "2026-01-01-a-0.tar.gz", out / "2026-02-01-b-0.tar.gz"
    part, tmp = out / ".0123.part", out / ".tmp-0123"
    for f in (old, young, part):
        f.write_bytes(b"x")
    tmp.mkdir()
    for f, age_days in ((old, 31), (young, 29)):
        os.utime(f, (time.time() - age_days * 86_400,) * 2)
    for f in (part, tmp):
        os.utime(f, (time.time() - 2 * HOUR,) * 2)
    tally = diskbook.Tally()
    keptwork.expire(home, days, time.time(), tally)
    assert old.exists() is not goes and young.exists() and not part.exists() and not tmp.exists()
    assert str(young) in tally.listed


# -- who saves ----------------------------------------------------------------------------------------------------


async def test_only_the_default_home_saves_and_it_takes_a_gone_home_s(agent, monkeypatch, short):
    """A scratch home keeps a directory with git work, its own ended run's and a gone home's alike; the default home
    saves and removes them, through the hourly pass."""
    await park_ticks(agent)
    root = short / "r"
    root.mkdir()
    local = hosts.local_host()
    monkeypatch.setattr(local, "scratch_root", str(root), raising=False)
    monkeypatch.setattr(local, "copies_root", "", raising=False)
    monkeypatch.setattr(hosts, "local_host", lambda: local)
    mine = _dirty(root, paths.home(), "ao-m-1")
    gone = _dirty(root, short / "gone", "ao-g-2")
    named = {str(mine): ("ao-m-1", time.time() - 25 * HOUR)}
    agent._prune_runs(datetime.now(UTC), set(), set(), None, named)
    assert mine.exists() and gone.exists() and not saved(paths.home())
    agent._work_scope = True
    agent._prune_runs(datetime.now(UTC), set(), set(), None, named)
    assert not mine.exists() and not gone.exists() and len(saved(paths.home())) == 2
    assert keptwork.reading(paths.home())["count"] == 2


def _locked(d: Path) -> Path:
    """A repo in `d` with an untracked folder of mode 000 holding a file, one level down too."""
    r = repo(d / "r")
    commit(r, "tracked", "committed\n")
    (r / "locked" / "inner").mkdir(parents=True)
    (r / "locked" / "f").write_text("f\n")
    (r / "locked" / "inner" / "g").write_text("g\n")
    os.chmod(r / "locked" / "inner", 0)
    os.chmod(r / "locked", 0)
    return r


def _age_locked(d: Path) -> None:
    with scratch.opened(d):  # `age` cannot walk a folder of mode 000
        age(d)


@pytest.mark.parametrize("how", ["clone", "whole", "pressure"])
def test_a_folder_that_cannot_be_listed_is_saved_and_the_directory_goes(how, root, home):
    d = made(root, home)
    r = _locked(d)
    if how == "whole":
        (r / ".git" / "HEAD").write_text("not a ref\n")
    _age_locked(d)
    saver = keptwork.Saver(home, "h", pressure=how == "pressure")
    assert run(root, home, saver=saver) == [] and not d.exists()
    [file] = saved(home)
    with tarfile.open(file) as tar:
        for name, text in (("locked/f", b"f\n"), ("locked/inner/g", b"g\n")):
            assert tar.extractfile(f"1/files/{name}").read() == text


def test_a_folder_s_mode_is_put_back_where_the_directory_stays(root, home, monkeypatch):
    d = made(root, home)
    r = _locked(d)
    _age_locked(d)
    state = {"live": False}
    real = keptwork._read_back

    def resume(*a):
        real(*a)
        state["live"] = True

    monkeypatch.setattr(keptwork, "_read_back", resume)
    assert run(root, home, live=lambda _p: state["live"]) == [(str(d), "live record")]
    assert stat.S_IMODE((r / "locked").stat().st_mode) == 0 and not saved(home)
    os.chmod(r / "locked", 0o700)
    assert stat.S_IMODE((r / "locked" / "inner").stat().st_mode) == 0
    os.chmod(r / "locked" / "inner", 0o700)


def test_a_folder_that_cannot_be_listed_saved_and_not_removed_is_not_saved_again(root, home, monkeypatch):
    d = made(root, home)
    r = _locked(d)
    os.chmod(r / "locked", 0o700)
    (r / "locked" / "stuck").write_text("s\n")
    os.chmod(r / "locked", 0)
    _age_locked(d)
    release = _stuck(monkeypatch)
    assert _ended(root, home, d) == [(str(d), keptwork.UNREMOVED)]
    [file] = saved(home)
    monkeypatch.setattr(keptwork, "save", lambda *_a: pytest.fail("saved again"))
    assert _ended(root, home, d) == [(str(d), keptwork.UNREMOVED)]
    release()
    assert _ended(root, home, d) == [] and not d.exists() and saved(home) == [file]


def test_a_folder_of_another_uid_that_cannot_be_listed_keeps_the_directory(root, home, monkeypatch):
    d = made(root, home)
    r = _locked(d)
    _age_locked(d)
    monkeypatch.setattr(scratch, "opened", lambda _p: contextlib.nullcontext())  # as where no bit is ours to give
    assert _ended(root, home, d) == [(str(d), keptwork.FAILED)]
    assert d.exists() and stat.S_IMODE((r / "locked").stat().st_mode) == 0 and not saved(home)
    os.chmod(r / "locked", 0o700)
    os.chmod(r / "locked" / "inner", 0o700)


@pytest.mark.parametrize("owned", [True, False])
def test_a_removal_gets_through_a_folder_that_cannot_be_listed(owned, root, home):
    d = made(root, home)
    _locked(d)
    if not owned:
        (d / scratch.OWNER).unlink()
    scratch._remove(d)
    assert not d.exists()
