"""The vendored ledgerboard (ADR 2026-10-12 *How ledgerboard is consumed*, design §8, TD-585, TD-1330): the
wheel's package `src/sessionorc/ledgerboard/` (the module as `__init__.py`, its board writer `board.py`) is an
intact release — the one `tests/ledgerboard.vendored` names — each file byte-equal to `scripts/ledgerboard/` in
the agent-cadence tree this repo pins (dev-cadence TD-129), and as `scripts/vendor_ledgerboard.sh` wrote it.
The release's fixtures are not copied here (TD-3512): a wrong release is ledgerboard's checks to catch, a wrong
copy these."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from conftest import pinned_script

from sessionorc.seams import RELEASE_HEADER

ROOT = Path(__file__).resolve().parent.parent
WHEEL = ROOT / "src" / "sessionorc" / "ledgerboard"
PACKAGE_FILES = ("__init__.py", "board.py", "ledger.py")
MANIFEST = ROOT / "tests" / "ledgerboard.vendored"


def _manifest(path: Path = MANIFEST) -> tuple[str, dict[str, str]]:
    tag, files = "", {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("tag: "):
            tag = line.removeprefix("tag: ").strip()
        elif line.startswith("file: "):
            name, digest = line.removeprefix("file: ").rsplit(" ", 1)
            files[name] = digest
    return tag, files


def test_the_wheels_copy_is_byte_equal_to_the_pinned_one():
    """One release in the repo: an agent-cadence bump that brings a new `scripts/ledgerboard/` runs
    `vendor_ledgerboard.sh` in the same PR, or this fails — never two versions (TD-1014: a pinned repo's
    ledgerboard release is its pinned tree's)."""
    assert sorted(f.name for f in WHEEL.glob("*.py")) == sorted(PACKAGE_FILES)
    assert not (WHEEL.parent / "ledgerboard.py").exists(), "the single file goes with the package (TD-1330)"
    for name in PACKAGE_FILES:
        pinned = pinned_script(f"ledgerboard/{name}")
        got = (WHEEL / name).read_bytes() == pinned.read_bytes()
        assert got, f"{name}: run scripts/vendor_ledgerboard.sh <the pinned header's tag>"


def test_the_release_header_is_intact_and_names_the_manifests_tag():
    tag, _ = _manifest()
    for name in PACKAGE_FILES:
        first, _, body = (WHEEL / name).read_bytes().partition(b"\n")
        header = RELEASE_HEADER.match(first.decode("utf-8"))
        assert header, f"{name}: the first line is not a release header: {first!r}"
        assert f"v{header.group(1)}" == tag, f"{name} is v{header.group(1)}, {MANIFEST.name} names {tag}"
        assert hashlib.sha256(body).hexdigest() == header.group(2), f"{name}: edited after its release"


def test_every_vendored_file_is_as_vendored():
    _, files = _manifest()
    assert set(files) == {f"src/sessionorc/ledgerboard/{n}" for n in PACKAGE_FILES}
    drift = [f for f, h in files.items() if not (ROOT / f).is_file() or _sha256(ROOT / f) != h]
    assert not drift, f"missing, or edited since vendored (scripts/vendor_ledgerboard.sh owns them): {drift}"


def test_the_wheels_copy_imports_as_sessionorc_ledgerboard():
    from sessionorc import ledgerboard
    from sessionorc.ledgerboard import board

    assert Path(ledgerboard.__file__).resolve() == WHEEL / "__init__.py"
    assert Path(board.__file__).resolve() == WHEEL / "board.py"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _vendor(tmp_path, run_py=""):
    """Run the script on a made-up release, from a copy of it, so it writes into a tree of its own; `run_py` is the
    release's own header check, run from the tag."""
    source, tree = tmp_path / "source", tmp_path / "tree"
    body = b"# a module\n"
    header = f"# ledgerboard v9.9 sha256:{hashlib.sha256(body).hexdigest()}\n".encode()
    (source / "ledgerboard").mkdir(parents=True)
    for name in PACKAGE_FILES:
        (source / "ledgerboard" / name).write_bytes(header + body)
    (source / "fixtures").mkdir()
    (source / "fixtures" / "run.py").write_text(run_py)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t"}
    env |= {"GIT_COMMITTER_EMAIL": "t@t", "LEDGERBOARD_SRC": str(source)}
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "r"], ["tag", "v9.9"]):
        subprocess.run(["git", "-C", str(source), *args], env=env, check=True, timeout=30)
    (tree / "scripts").mkdir(parents=True)
    (tree / "tests").mkdir()
    (tree / "src" / "sessionorc").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "vendor_ledgerboard.sh", tree / "scripts")

    got = subprocess.run(
        ["bash", str(tree / "scripts" / "vendor_ledgerboard.sh"), "v9.9"],
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    return got, source, tree


def test_the_vendoring_script_copies_the_package_and_no_fixtures(tmp_path):
    got, source, tree = _vendor(tmp_path)
    assert got.returncode == 0, got.stdout + got.stderr
    tag, files = _manifest(tree / "tests" / "ledgerboard.vendored")
    assert tag == "v9.9"
    assert files == {f"src/sessionorc/ledgerboard/{n}": _sha256(source / "ledgerboard" / n) for n in PACKAGE_FILES}
    assert sorted(p.name for p in (tree / "tests").iterdir()) == ["ledgerboard.vendored"]


def test_the_vendoring_script_stops_when_the_releases_header_check_fails(tmp_path):
    """The tag's own run.py is still run: a release whose header check fails is not vendored."""
    got, _, tree = _vendor(tmp_path, run_py="import sys\nsys.exit(1)\n")
    assert got.returncode != 0
    assert not (tree / "tests" / "ledgerboard.vendored").exists()
