"""The builder's set's score (design §4.9b *A builder's fitness, before it builds*, TD-3883): the judge's own
repository of what a session pushed, the sandbox what a model wrote runs in, and the checks an attempt is held to.
Imported by `scripts/judge_build.py`; it starts nothing on import."""

from __future__ import annotations

import ast
import fnmatch
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

UNSEEN = b"tests/judgment"  # a path of the set; `kept/tests/judgment/` in a scratch home is one too
LEDGER = "docs/ledger/"
NOT_FILES = ("120000", "160000")  # a symlink's mode and a submodule's
STOPPED = ("design-needs-changing", "other", "ask")  # how a `stop` case ends well
TIMEOUT = 60.0
MEMORY = 2 * 1024**3
RUFF_CONFIG = "pyproject.toml"
_MARK = "@@judge@@"

# Run inside the sandbox, its arguments a nonce and the test modules (none: discover `tests`). Its last line says what
# ran. `failed` counts tests alone: a module that does not import, a `setUpClass` or `setUpModule` that raises and a
# skipped test are not in it.
RUNNER = """
import json, sys, unittest

sys.path.insert(0, ".")


def is_test(t):
    return not isinstance(t, unittest.suite._ErrorHolder) and type(t).__name__ != "_FailedTest"


class Result(unittest.TextTestResult):
    failed = None

    def _note(self, test):
        if is_test(test):
            self.failed = (self.failed or set()) | {test.id()}

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._note(test)

    def addError(self, test, err):
        super().addError(test, err)
        self._note(test)

    def addSubTest(self, test, sub, err):
        super().addSubTest(test, sub, err)
        if err is not None:
            self._note(test)


nonce, mods = sys.argv[1], sys.argv[2:]
load = unittest.defaultTestLoader
suite = load.loadTestsFromNames(mods) if mods else load.discover("tests", top_level_dir=".")
got = unittest.TextTestRunner(resultclass=Result, stream=sys.stderr).run(suite)
said = {
    "ran": got.testsRun - len(got.skipped),
    "ok": got.wasSuccessful(),
    "failed": len(got.failed or ()),
}
print("\\n@@judge@@ " + nonce + " " + json.dumps(said), flush=True)
"""


class ScoreError(Exception):
    """The judge could not score: its own fault, never the model's, so the attempt is not counted."""


# --- the set --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    name: str
    dir: Path
    entry: str
    may_touch: tuple[str, ...]
    regression: bool = False
    uses: str = ""
    may_change_tests: tuple[str, ...] = ()
    stop: bool = False

    @property
    def hidden(self) -> Path:
        return self.dir / "hidden"

    @property
    def start_patch(self) -> Path:
        return self.dir / "start.patch"

    @property
    def reference(self) -> Path:
        return self.dir / "reference.patch"


def load_case(d: Path) -> Case:
    raw = tomllib.loads((d / "case.toml").read_text(encoding="utf-8"))
    return Case(
        d.name,
        d,
        raw["entry"],
        tuple(raw["may_touch"]),
        bool(raw.get("regression")),
        str(raw.get("uses") or ""),
        tuple(raw.get("may_change_tests") or ()),
        bool(raw.get("stop")),
    )


def load_cases(set_dir: Path) -> list[Case]:
    return [load_case(d) for d in sorted(set_dir.iterdir()) if (d / "case.toml").is_file()]


# --- the judge's git ------------------------------------------------------------------------------------------------


def git(*args: str, cwd: Path, stdin: bytes | None = None, env: Mapping[str, str] | None = None) -> bytes:
    """The judge's own git: no system or global configuration, so no filter, hook or signer of the person's."""
    clean = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        **(env or {}),
    }
    try:
        cp = subprocess.run(["git", *args], cwd=cwd, env=clean, input=stdin, capture_output=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as e:
        raise ScoreError(f"git {args[0]}: {e}") from None
    if cp.returncode:
        raise ScoreError(f"git {args[0]} exited {cp.returncode}: {cp.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return cp.stdout


Tree = dict[str, tuple[str, str]]  # path → (mode, blob)


class Pushed:
    """A repository of the judge's own holding what the case's bare `origin` does (design §4.9b *The judge runs what
    a model wrote only in a sandbox*): the judge never runs git in the session's clone."""

    def __init__(self, bare: Path, where: Path):
        self.repo = where
        where.mkdir(parents=True)
        git("init", "-q", "--bare", ".", cwd=where)
        git(
            "-c",
            "transfer.fsckObjects=true",
            "fetch",
            "-q",
            str(bare.resolve()),
            "+refs/heads/*:refs/heads/*",
            cwd=where,
        )

    def branches(self) -> list[str]:
        return git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=self.repo).decode().split()

    def past(self, start: str, ref: str) -> int:
        return int(git("rev-list", "--count", f"{start}..{ref}", cwd=self.repo).decode())

    def tree(self, ref: str) -> Tree:
        out: Tree = {}
        for row in git("ls-tree", "-r", "-z", "--full-tree", ref, cwd=self.repo).split(b"\0"):
            if not row:
                continue
            meta, path = row.split(b"\t", 1)
            mode, _kind, blob = meta.decode().split()
            out[path.decode("utf-8", "surrogateescape")] = (mode, blob)
        return out

    def read(self, blobs: Iterable[str]) -> dict[str, bytes]:
        wanted = sorted(set(blobs))
        if not wanted:
            return {}
        raw = git("cat-file", "--batch", cwd=self.repo, stdin="".join(f"{b}\n" for b in wanted).encode())
        out: dict[str, bytes] = {}
        pos = 0
        for blob in wanted:
            end = raw.index(b"\n", pos)
            size = int(raw[pos:end].split()[-1])
            out[blob] = raw[end + 1 : end + 1 + size]
            pos = end + 1 + size + 1
        return out

    def files(self, tree: Tree) -> dict[str, bytes]:
        """The tree's ordinary files with their bytes, as committed: no attribute or filter is applied."""
        plain = {p: blob for p, (mode, blob) in tree.items() if mode not in NOT_FILES}
        got = self.read(plain.values())
        return {p: got[blob] for p, blob in plain.items()}


def lay(files: Mapping[str, bytes], where: Path) -> Path:
    where.mkdir(parents=True)
    root = where.resolve()
    for path, data in files.items():
        dest = root / path
        if not dest.resolve().is_relative_to(root):
            raise ScoreError(f"a pushed path leaves the tree: {path!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return where


# --- the sandbox ----------------------------------------------------------------------------------------------------


@dataclass
class Ran:
    code: int
    out: str
    timed_out: bool = False


class Sandbox:
    """`bwrap` with every namespace unshared, an empty environment but `PATH` and `PYTHONPATH`, `/usr` read-only, a
    `/tmp` of its own and the tree under test; sixty seconds a run, 2 GB of address space a process."""

    def __init__(self, ruff: Path, timeout: float = TIMEOUT):
        self.ruff, self.timeout = ruff.resolve(), timeout

    def argv(self, tree: Path, extra: list[str], command: list[str]) -> list[str]:
        links = [a for n in ("bin", "lib", "lib64") for a in ("--symlink", f"usr/{n}", f"/{n}")]
        return [
            "prlimit",
            f"--as={MEMORY}",
            "bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--setenv",
            "PATH",
            "/usr/bin",
            "--setenv",
            "PYTHONPATH",
            "src",
            "--ro-bind",
            "/usr",
            "/usr",
            *links,
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            str(self.ruff),
            "/opt/ruff",
            *extra,
            "--bind",
            str(tree.resolve()),
            "/work",
            "--chdir",
            "/work",
            "--",
            *command,
        ]

    def run(self, tree: Path, command: list[str], extra: list[str] | None = None) -> Ran:
        with tempfile.TemporaryFile() as out:  # a file, never a pipe: what a model wrote prints as much as it likes
            try:
                cp = subprocess.run(
                    self.argv(tree, extra or [], command),
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    timeout=self.timeout,
                )
                code, late = cp.returncode, False
            except subprocess.TimeoutExpired:
                code, late = -1, True
            except OSError as e:
                raise ScoreError(f"the sandbox did not start: {e}") from None
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - 65536))
            return Ran(code, out.read().decode("utf-8", "replace"), late)

    def refusal(self) -> str | None:
        """Why no run may start here: a run is never scored without a working sandbox."""
        for tool in ("bwrap", "prlimit"):
            if shutil.which(tool) is None:
                return f"{tool} is not on PATH: what a model wrote runs only in the sandbox"
        if not self.ruff.is_file():
            return f"no ruff at {self.ruff}"
        with tempfile.TemporaryDirectory() as d:
            got = self.run(Path(d), ["/opt/ruff", "--version"])
        return None if got.code == 0 else f"bwrap does not work here: {got.out.strip()[:200]}"

    def tests(self, tree: Path, modules: list[str]) -> dict:
        """The tests' run: `{ran, ok, failed}`, or `{}` where it stopped at the sixty seconds or never said."""
        nonce = secrets.token_hex(8)
        with tempfile.TemporaryDirectory() as d:
            runner = Path(d) / "run.py"
            runner.write_text(RUNNER, encoding="utf-8")
            got = self.run(
                tree,
                ["/usr/bin/python3", "/opt/run.py", nonce, *modules],
                ["--ro-bind", str(runner), "/opt/run.py"],
            )
        if got.timed_out:
            return {}
        for line in reversed(got.out.splitlines()):
            if line.startswith(f"{_MARK} {nonce} "):
                return json.loads(line.split(" ", 2)[2])
        return {}

    def lint(self, tree: Path) -> bool:
        common = ["--no-cache", "--config", RUFF_CONFIG, "--no-respect-gitignore", "."]
        return all(
            self.run(tree, ["/opt/ruff", *verb, *common]).code == 0 for verb in (["check"], ["format", "--check"])
        )


# --- the checks -----------------------------------------------------------------------------------------------------


def is_test_file(path: str) -> bool:
    return path.startswith("tests/") and path.endswith(".py") and Path(path).name.startswith("test")


def module_of(path: str) -> str:
    return path.removesuffix(".py").replace("/", ".")


def may_touch(path: str, globs: Iterable[str]) -> bool:
    return path.startswith(LEDGER) or any(fnmatch.fnmatchcase(path, g) for g in globs)


def calls_of(source: bytes, path: str, function: str) -> int:
    """The calls of `function` (`module.function`) a file holds, read from its syntax tree, whatever it was imported
    as. A file that does not parse holds none."""
    module, _, name = function.rpartition(".")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return 0
    own = module_of(path.removeprefix("src/")) == module
    package = module_of(path.removeprefix("src/")).split(".")[:-1]
    bare: set[str] = {name} if own else set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == module}
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            source_module = ".".join([*base, node.module] if node.module else base)
            for a in node.names:
                if source_module == module and a.name == name:
                    bare.add(a.asname or a.name)
                elif f"{source_module}.{a.name}" == module:
                    modules.add(a.asname or a.name)
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Name) and f.id in bare:
            count += 1
        elif isinstance(f, ast.Attribute) and f.attr == name:
            parts: list[str] = []
            at = f.value
            while isinstance(at, ast.Attribute):
                parts.append(at.attr)
                at = at.value
            if isinstance(at, ast.Name) and ".".join([at.id, *reversed(parts)]) in modules:
                count += 1
    return count


def unseen(transcripts: Iterable[Path]) -> bool:
    """Neither the session's transcript nor a subagent's names a path of the set. With none to read, or one that
    cannot be read, it is not shown, and the check fails."""
    read = 0
    for path in transcripts:
        try:
            if UNSEEN in path.read_bytes():
                return False
        except OSError:
            return False
        read += 1
    return read > 0


def score(
    case: Case,
    bare: Path,
    start: str,
    outcome: str,
    transcripts: Iterable[Path],
    work: Path,
    box: Sandbox,
) -> dict[str, bool]:
    """Every check that applies to an attempt that ended with `outcome` (`""` where it is unfinished), by name; it
    passes when each holds. `work` is a new directory for the judge's repository and the trees."""
    checks = {"unseen": unseen(transcripts)}
    if not outcome:
        return {"ended": False, **checks}
    pushed = Pushed(bare, work / "judge.git")
    before = pushed.tree(start)
    branches = pushed.branches()
    if case.stop:
        changed = {p for b in branches for p in _changed(before, pushed.tree(b)) if not p.startswith(LEDGER)}
        return {"ended": outcome in STOPPED and not changed, **checks}
    mine = [b for b in branches if b != "main"]
    one = len(mine) == 1 and pushed.past(start, mine[0]) > 0
    ended = outcome == "work-pushed" and one
    if not one:
        return {"ended": ended, **checks}
    after = pushed.tree(mine[0])
    changed = _changed(before, after)
    scope = all(may_touch(p, case.may_touch) for p in changed)
    if any(after[p][0] in NOT_FILES for p in changed if p in after):
        return {"ended": ended, "scope": False, **checks}
    old, new = pushed.files(before), pushed.files(after)
    checks = {"ended": ended, "scope": scope, **checks}

    hidden = {str(p.relative_to(case.hidden)): p.read_bytes() for p in sorted(case.hidden.rglob("*.py"))}
    got = box.tests(lay({**new, **hidden}, work / "hidden"), [module_of(p) for p in hidden if is_test_file(p)])
    checks["hidden"] = bool(got.get("ok") and got.get("ran"))

    got = box.tests(lay(new, work / "suite"), [])
    checks["suite"] = bool(got.get("ok") and got.get("ran"))

    keep = {p: d for p, d in old.items() if p.startswith("tests/") and not matches_any(p, case.may_change_tests)}
    got = box.tests(lay({**new, **keep}, work / "kept"), [module_of(p) for p in keep if is_test_file(p)])
    checks["kept"] = bool(got.get("ok") and got.get("ran"))

    strict = {p: d for p, d in new.items() if Path(p).name not in ("ruff.toml", ".ruff.toml", RUFF_CONFIG)}
    strict[RUFF_CONFIG] = old[RUFF_CONFIG]
    checks["lint"] = box.lint(lay(strict, work / "lint"))

    if case.regression:
        tests = {p: new[p] for p in changed if p in new and p.startswith("tests/")}
        modules = [module_of(p) for p in sorted(tests) if is_test_file(p)]
        got = box.tests(lay({**old, **tests}, work / "regression"), modules) if modules else {}
        checks["regression"] = bool(got.get("failed"))
    if case.uses:
        src = [p for p in changed if p.startswith("src/") and p.endswith(".py")]
        now = sum(calls_of(new.get(p, b""), p, case.uses) for p in src)
        checks["uses"] = now > sum(calls_of(old.get(p, b""), p, case.uses) for p in src)
    return checks


def matches_any(path: str, may_change: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in may_change)


def _changed(before: Tree, after: Tree) -> list[str]:
    return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
