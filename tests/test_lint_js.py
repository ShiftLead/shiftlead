"""The linter of the pages' JavaScript (design §6 *The pages' JavaScript is linted for errors*, TD-3448)."""

from __future__ import annotations

import importlib.util
import shutil
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path("src/shiftlead/ui/static")

spec = importlib.util.spec_from_file_location("lint_js", ROOT / "scripts" / "lint_js.py")
lint_js = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint_js)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A copy of what the linter reads, to plant a fault in."""
    shutil.copytree(ROOT / STATIC, tmp_path / STATIC)
    shutil.copy(ROOT / ".oxlintrc.json", tmp_path)
    return tmp_path


def branches(name: str, ifs: int) -> str:
    """A function of complexity `ifs` + 1."""
    body = " ".join(f"if (a === {i}) return {i};" for i in range(ifs))
    return f"const {name} = function (a) {{ {body} return 0; }}; void {name};"


ELEVEN, TEN = branches("eleven", 10), branches("ten", 9)


def test_a_complexity_of_ten_passes(tree: Path, capfd: pytest.CaptureFixture[str]) -> None:
    plant(tree, "app.js", TEN)
    code, out = run(tree, capfd)
    assert code == 0, out


def run(root: Path, capfd: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = lint_js.main(["--root", str(root)])
    got = capfd.readouterr()
    return code, got.out + got.err


def plant(tree: Path, name: str, line: str) -> None:
    with (tree / STATIC / name).open("a") as f:
        f.write(f"\n{line}\n")


def test_lint_runs_it() -> None:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["pdm"]["scripts"]
    assert "python scripts/lint_js.py" in scripts["lint"]["composite"]


def test_the_tree_passes(tree: Path, capfd: pytest.CaptureFixture[str]) -> None:
    code, out = run(tree, capfd)
    assert code == 0, out


@pytest.mark.parametrize(
    ("name", "line", "said"),
    [
        ("app.js", "misspelt();", "'misspelt' is not defined"),
        ("sw.js", "misspelt();", "'misspelt' is not defined"),
        # a service worker has no page, and `AO` is the pages'
        ("sw.js", "window.close();", "'window' is not defined"),
        ("sw.js", "AO.queue();", "'AO' is not defined"),
        ("team.js", "const unread = 1;", "no-unused-vars"),
        ("team.js", "void { a: 1, a: 2 };", "no-dupe-keys"),
        ("team.js", "(function () { return; void 0; })();", "no-unreachable"),
        ("team.js", "(function (a) { if (a = 1) return a; })();", "no-cond-assign"),
        # the style that can hide a fault (TD-3450)
        ("team.js", "(function (a) { if (a == 1) return a; })();", "eqeqeq"),
        ("team.js", "(function (a) { [a].forEach((a) => a); })();", "no-shadow"),
        ("team.js", "(function () { let a = 1; return a; })();", "prefer-const"),
        ("sw.js", "function added() {} added();", "no-implicit-globals"),
        ("team.js", "void /\\x1b/;", "no-control-regex"),
        ("team.js", "// oxlint-disable-next-line no-undef -- excuses nothing\nvoid 0;", "Unused oxlint-disable"),
        # a complexity of eleven fails (TD-3735), and so does a mark whose function is at ten or under
        ("app.js", ELEVEN, "has a complexity of 11"),
        ("sw.js", f"(function () {{ {ELEVEN} eleven(1); }})();", "has a complexity of 11"),
        ("team.js", f"// oxlint-disable-next-line complexity -- TD-1\n{TEN}", "Unused oxlint-disable"),
    ],
)
def test_a_fault_fails_it(tree: Path, capfd: pytest.CaptureFixture[str], name: str, line: str, said: str) -> None:
    plant(tree, name, line)
    code, out = run(tree, capfd)
    assert code != 0 and said in out and name in out, out


def test_equal_to_null_is_let_by(tree: Path, capfd: pytest.CaptureFixture[str]) -> None:
    plant(tree, "team.js", "(function (a) { if (a == null) return a; })();")
    code, out = run(tree, capfd)
    assert code == 0, out


def test_a_new_file_is_read_and_a_vendored_one_is_not(tree: Path, capfd: pytest.CaptureFixture[str]) -> None:
    (tree / STATIC / "vendor" / "added.js").write_text("misspelt();\n")
    assert run(tree, capfd)[0] == 0
    (tree / STATIC / "added.js").write_text("misspelt();\n")
    code, out = run(tree, capfd)
    assert code != 0 and "added.js" in out, out


def test_the_served_helps_js_is_read(
    tree: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftlead.ui import help as helpmod

    monkeypatch.setattr(helpmod, "helps_js", lambda: b"misspelt();\n")
    code, out = run(tree, capfd)
    assert code != 0 and helpmod.HELPS_JS in out, out


def test_no_javascript_is_a_failure(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    code, out = run(tmp_path, capfd)
    assert code != 0 and "no JavaScript" in out, out


def test_a_machine_without_the_binary_is_told_the_install_line(
    capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lint_js.sysconfig, "get_path", lambda name: "/nonexistent")
    code, out = run(ROOT, capfd)
    assert code != 0 and lint_js.CURE in out, out
