"""Where a path really is, is kept for a minute (design §4.4, TD-4445): `paths.real`, the two places that read it,
and the guards that go on asking the disk."""

from __future__ import annotations

import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc import adapters, paths, witness
from sessionorc.models import ProgressEntry, Session
from shiftlead import profiles


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(paths, "_clock", lambda: now[0])
    return now


@pytest.fixture
def asked(monkeypatch, tmp_path):
    """How often the disk was asked where each path under `tmp_path` really is."""
    got: Counter[str] = Counter()
    real = os.path.realpath

    def counted(path, *args, **kw):
        if str(path).startswith(str(tmp_path)):
            got[str(path)] += 1
        return real(path, *args, **kw)

    monkeypatch.setattr(os.path, "realpath", counted)
    return got


def _point(link: Path, target: Path) -> None:
    link.unlink(missing_ok=True)
    link.symlink_to(target)


def _record(agent, sid: str, dir: Path, repo: str | None = None, ref: str = "") -> Session:
    s = Session(id=sid, name=sid, kind="interactive", adapter="claude-code", dir=str(dir), state="working", repo=repo)
    if ref:
        s.progress = [ProgressEntry(ref=ref, at=datetime.now(UTC).isoformat())]
    agent.sessions[sid] = s
    return s


async def test_live_claims_asks_the_disk_once_a_minute_for_each_path(agent, tmp_path, clock, asked):
    from conftest import park_ticks

    await park_ticks(agent)
    roots = [tmp_path / n for n in ("one", "two", "three")]
    agent._repos = {str(r): {"root": str(r), "name": r.name} for r in roots}
    wanted = {str(r) for r in roots}
    for n in range(20):
        root = roots[n % 3]
        d = root / "wt" / str(n)
        d.mkdir(parents=True)
        if n % 2:  # a worktree's record names its main checkout; a main checkout's has only its `dir`
            _record(agent, f"ao-{n}", d, repo=str(root), ref=f"TD-{n}")
        else:
            _record(agent, f"ao-{n}", d, ref=f"TD-{n}")
            wanted.add(str(d))
    asked.clear()

    assert len(list(agent._live_claims())) == 20
    assert len(list(agent._live_claims())) == 20
    assert asked == dict.fromkeys(wanted, 1)

    clock[0] += paths.REAL_KEPT - 1
    list(agent._live_claims())
    assert asked == dict.fromkeys(wanted, 1)
    clock[0] += 1
    list(agent._live_claims())
    assert asked == dict.fromkeys(wanted, 2)


def test_a_relative_path_and_one_that_raised_are_never_kept(tmp_path, monkeypatch, clock):
    for name in ("a", "b"):
        (tmp_path / name / "x").mkdir(parents=True)
        monkeypatch.chdir(tmp_path / name)
        assert paths.real("x") == os.path.realpath(tmp_path / name / "x")
    assert not paths._real

    real = os.path.realpath

    def refused(path, *args, **kw):
        raise OSError("the disk did not answer")

    monkeypatch.setattr(os.path, "realpath", refused)
    assert witness.repo_named(str(tmp_path / "a"), [str(tmp_path)]) is None
    with pytest.raises(OSError):
        paths.real(tmp_path / "a")
    assert not paths._real
    monkeypatch.setattr(os.path, "realpath", real)
    assert witness.repo_named(str(tmp_path / "a"), [str(tmp_path)]) == (str(tmp_path), tmp_path.name)


def test_what_is_past_its_minute_is_dropped_as_a_new_path_is_kept(tmp_path, clock):
    paths.real(tmp_path / "a")
    clock[0] += paths.REAL_KEPT / 2
    paths.real(tmp_path / "b")
    clock[0] += paths.REAL_KEPT / 2
    paths.real(tmp_path / "c")
    assert set(paths._real) == {str(tmp_path / "b"), str(tmp_path / "c")}


def test_a_link_pointed_elsewhere_is_read_as_it_is_now_once_the_minute_is_over(tmp_path, monkeypatch, clock):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    checkout, home = tmp_path / "checkout", tmp_path / ".claude"
    _point(checkout, one)
    _point(home, one)
    entry = {"folder": str(one), "account": "claude-code:paul"}
    roots = [str(one), str(two)]

    def read() -> tuple[str, Path | None]:
        got = witness.repo_named(str(checkout), roots)
        assert got is not None
        return got[1], profiles._login_profile("claude-code:default", entry).config_dir

    assert read() == ("one", None)
    _point(checkout, two)
    _point(home, two)
    assert read() == ("one", None)
    clock[0] += paths.REAL_KEPT
    assert read() == ("two", one)


async def test_the_guards_of_a_folder_see_a_link_moved_a_moment_ago(agent, tmp_path, clock):
    from conftest import park_ticks

    await park_ticks(agent)
    one, two, link = tmp_path / "one", tmp_path / "two", tmp_path / "link"
    one.mkdir()
    two.mkdir()
    _point(link, one)
    assert paths.real(link) == os.path.realpath(one)
    _record(agent, "ao-in-two", two)
    assert not adapters.same_home(link, two) and agent.occupants(link) == []
    _point(link, two)
    assert paths.real(link) == os.path.realpath(one), "what is kept still says one"
    assert adapters.same_home(link, two)
    assert agent.occupants(link) == ["ao-in-two (working)"]
