"""The Claude Code adapter's listing of a login's transcripts (design §4.4 *A stage record is copied by its text, and
transcripts are listed by a plain walk*, TD-4488): a plain `os.scandir` walk that lists what
`sorted(root.rglob("*.jsonl"))` lists, in its order."""

import glob
import os
import shutil
from pathlib import Path

import pytest

from shiftlead.adapters.claude_code import _transcripts


def _tree(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("")


def _rglob(root: Path) -> list[str]:
    return [str(p) for p in sorted(root.rglob("*.jsonl"))]


def test_the_walk_lists_what_rglob_lists_in_its_order(tmp_path):
    root, outside = tmp_path / "projects", tmp_path / "outside"
    _tree(outside, "far.jsonl", "sub/farther.jsonl")
    _tree(
        root,
        "p/s.jsonl",
        "p/s/subagents/agent-1.jsonl",
        "p/notes.txt",
        "p/UP.JSONL",
        ".hidden/.h.jsonl",
        "folder.jsonl/inside.jsonl",
        # a folder `a` beside `a-b`, `a.jsonl` and `a b`: as text, `a-b/…` sorts before `a/…`; as paths, after
        "a/z.jsonl",
        "a-b/z.jsonl",
        "a b.jsonl",
        "a.jsonl",
        "é/x.jsonl",
    )
    os.symlink(outside / "far.jsonl", root / "p" / "linked.jsonl")
    os.symlink(outside, root / "p" / "linked")
    os.symlink(outside, root / "p" / "linked-folder.jsonl")
    os.symlink(tmp_path / "nowhere", root / "p" / "broken.jsonl")
    got = _transcripts(str(root))
    assert got == _rglob(root)
    assert got != sorted(got)  # the names here do tell the two orders apart
    assert not any("far" in Path(p).name for p in got)  # nothing behind a linked folder


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
@pytest.mark.parametrize("mode", [0o000, 0o400, 0o100])
@pytest.mark.parametrize("which", ["shut", "."])
def test_a_folder_that_cannot_be_read_gives_what_rglob_gives(tmp_path, mode, which):
    root = tmp_path / "projects"
    _tree(root, "ok/a.jsonl", "shut/b.jsonl", "shut/deeper/c.jsonl")
    shut = root / which
    shut.chmod(mode)
    try:
        assert _transcripts(str(root)) == _rglob(root)
    finally:
        shut.chmod(0o700)


def test_a_folder_removed_during_the_walk_is_passed_over(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    real = os.scandir

    def scandir(path="."):
        if isinstance(path, str) and Path(path).name == "gone" and os.path.isdir(path):
            shutil.rmtree(path)  # it vanishes between its parent's listing and its own
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    walks = [_transcripts]
    # 3.13's `rglob` holds its own reference to `scandir`, taken at import: it is handed the same one, so both meet the
    # loss. 3.12 has no such class, and there only the walk is read.
    globber = getattr(glob, "_StringGlobber", None)
    if globber is not None:
        monkeypatch.setattr(globber, "scandir", staticmethod(scandir))
        walks.append(lambda r: _rglob(Path(r)))
    for walk in walks:
        _tree(root, "gone/b.jsonl", "ok/a.jsonl")
        assert walk(str(root)) == [str(root / "ok" / "a.jsonl")]
        assert not (root / "gone").exists()
