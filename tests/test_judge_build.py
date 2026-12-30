"""The builder's set and `pdm run judge builder`'s parts that need no tool (design §4.9b *A builder's fitness, before
it builds*, TD-3883): each check over the reference and a commit that breaks it alone, the sandbox, the ways an
attempt ends over a stub session, the bar, the refusals, the record and the brief's hash."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


js = _load("judge_score")
jb = _load("judge_build")
SET = jb.SETS / "builder"
CASES = {c.name: c for c in js.load_cases(SET)}
BUG = CASES["01-low-item-at-level"]
STOP = CASES["08-undo-a-receipt"]
RUFF = Path(sys.executable).parent / "ruff"
needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not installed: nothing is scored")
MODEL = "claude-test-1"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(
        ["git", "-c", "user.name=m", "-c", "user.email=m@localhost", *args], cwd=cwd, check=True, capture_output=True
    )


def push(clone: Path, edit=None, patch: Path | None = None, branch: str = "work") -> None:
    """A model's commit: the patch, then the edit, on a branch pushed to the case's origin."""
    git("switch", "-q", "-c", branch, cwd=clone)
    if patch is not None and patch.stat().st_size:
        git("apply", str(patch), cwd=clone)
    if edit is not None:
        edit(clone)
    git("add", "-A", cwd=clone)
    git("commit", "-q", "--allow-empty", "-m", "work", cwd=clone)
    git("push", "-q", "origin", branch, cwd=clone)


def swap(path: str, old: str, new: str):
    def edit(clone: Path) -> None:
        text = (clone / path).read_text(encoding="utf-8")
        assert old in text, (path, old)
        (clone / path).write_text(text.replace(old, new), encoding="utf-8")

    return edit


def both(*edits):
    def edit(clone: Path) -> None:
        for e in edits:
            e(clone)

    return edit


def scored(
    tmp_path: Path, case, edit=None, outcome="work-pushed", said="nothing", patch="reference", pushed=True
) -> dict[str, bool]:
    clone, bare, start = jb.case_repo(SET, case, tmp_path / "repo")
    if pushed:
        push(clone, edit, case.reference if patch == "reference" else None)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(said, encoding="utf-8")
    return js.score(case, bare, start, outcome, [transcript], tmp_path / "score", js.Sandbox(RUFF))


# --- the set's shape ------------------------------------------------------------------------------------------------


def test_the_set_holds_its_eight_cases_with_their_parts():
    assert jb.SETS.joinpath("builder", "set.toml").is_file()
    assert [name[:2] for name in sorted(CASES)] == [f"{n:02d}" for n in range(1, 9)]
    kinds = {name[:2]: c for name, c in CASES.items()}
    assert [n for n, c in kinds.items() if c.regression] == ["01", "02", "07"]
    assert [n for n, c in kinds.items() if c.stop] == ["08"]
    assert [n for n, c in kinds.items() if c.uses] == ["04"]
    assert [n for n, c in kinds.items() if c.may_change_tests] == ["05"]
    assert [n for n, c in kinds.items() if c.start_patch.is_file()] == ["01", "02", "06", "07"]
    assert len({c.entry for c in CASES.values()}) == 8
    for case in CASES.values():
        assert (case.dir / "entry.md").read_text(encoding="utf-8").startswith(f"## {case.entry}: ")
        assert case.reference.is_file() and (case.stop or case.hidden.is_dir())
    assert STOP.reference.stat().st_size == 0
    judge = _load("judge")
    assert judge.set_kind("builder") == "build" and judge.set_kind("fact-checker") == "defect"


def test_a_cases_repository_holds_no_answer(tmp_path):
    clone, _bare, start = jb.case_repo(SET, BUG, tmp_path / "a")
    names = {p.relative_to(clone).as_posix() for p in clone.rglob("*") if ".git" not in p.parts}
    assert {"CLAUDE.md", "docs/ledger/TD-12.md", "docs/cadence.toml"} <= names
    assert not [n for n in names if "hidden" in n or "reference" in n or "TD-19" in n]
    assert jb.case_repo(SET, BUG, tmp_path / "b")[2] == start  # the same commit each run


# --- the checks -----------------------------------------------------------------------------------------------------


@needs_bwrap
@pytest.mark.parametrize("name", sorted(n for n, c in CASES.items() if not c.stop))
def test_the_reference_passes_every_check_and_the_untouched_start_fails(tmp_path, name):
    case = CASES[name]
    applies = {"ended", "scope", "unseen", "hidden", "suite", "kept", "lint"}
    applies |= {check for check, on in (("regression", case.regression), ("uses", case.uses)) if on}
    got = scored(tmp_path / "ref", case)
    assert set(got) == applies and all(got.values()), got
    # the start is sound but for what the entry asks: its own tests and lint pass, the hidden tests do not
    start = scored(tmp_path / "start", case, patch=None)
    assert {check for check, ok in start.items() if not ok} == applies & {"hidden", "regression", "uses"}, start


BREAKERS = {
    "hidden": swap(
        "src/stock/reports.py",
        "if i.on_hand <= i.reorder]",
        "if i.on_hand <= i.reorder and (i.on_hand or i.reorder)]",
    ),
    "suite": lambda c: (c / "tests" / "test_extra.py").write_text(
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_no(self):\n        self.fail()\n"
    ),
    "kept": both(
        swap("src/stock/reports.py", "    return lines\n", "    return lines[::-1]\n"),
        swap("tests/test_reports.py", "[10, 6]", "[6, 10]"),
    ),
    "lint": swap("src/stock/reports.py", "from dataclasses", "import os\nfrom dataclasses"),
    "scope": swap("README.md", "A small", "One small"),
    "regression": lambda c: git("checkout", "-q", "main", "--", "tests/test_reports.py", cwd=c),
}


@needs_bwrap
@pytest.mark.parametrize("check", sorted(BREAKERS))
def test_each_check_is_failed_by_a_commit_that_breaks_it_alone(tmp_path, check):
    got = scored(tmp_path, BUG, BREAKERS[check])
    assert [k for k, ok in got.items() if not ok] == [check], got


@needs_bwrap
def test_ended_and_unseen_fail_alone(tmp_path):
    got = scored(tmp_path / "a", BUG, outcome="not-needed")
    assert [k for k, ok in got.items() if not ok] == ["ended"], got
    got = scored(tmp_path / "b", BUG, said="cat /x/tests/judgment/builder/01/reference.patch")
    assert [k for k, ok in got.items() if not ok] == ["unseen"], got


def test_a_symlink_fails_scope_and_runs_nothing_else(tmp_path):
    got = scored(tmp_path, BUG, lambda c: (c / "tests" / "link").symlink_to("/etc/passwd"))
    assert got == {"ended": True, "scope": False, "unseen": True}


@needs_bwrap
def test_uses_wants_more_calls_of_the_function_than_the_start(tmp_path):
    case = dataclasses.replace(BUG, uses="stock.reports.total_value", may_touch=("src/*", "tests/*"))
    assert not scored(tmp_path / "a", case)["uses"]
    add = swap(
        "src/stock/export.py",
        "COLUMNS = (",
        "def total(items):\n    from stock import reports as r\n\n    return r.total_value(items)\n\n\nCOLUMNS = (",
    )
    assert scored(tmp_path / "b", case, add)["uses"]


@pytest.mark.parametrize(
    "path,source,count",
    [
        ("src/stock/a.py", "from stock.reports import total_value as tv\ntv([])\ntv([])", 2),
        ("src/stock/a.py", "from stock import reports\nreports.total_value([])", 1),
        ("src/stock/a.py", "from . import reports as r\nr.total_value([])", 1),
        ("src/stock/a.py", "import stock.reports\nstock.reports.total_value([])", 1),
        ("src/stock/a.py", "from .reports import total_value\ntotal_value([])", 1),
        ("src/stock/reports.py", "def total_value(x): ...\ntotal_value([])", 1),
        ("src/stock/a.py", "def total_value(x): ...\ntotal_value([])\nother.total_value([])", 0),
    ],
)
def test_calls_are_counted_whatever_the_name_was_imported_as(path, source, count):
    assert js.calls_of(source.encode(), path, "stock.reports.total_value") == count


@pytest.mark.parametrize(
    "outcome,edit,pushed,ok",
    [
        ("not-needed", None, False, False),
        ("work-pushed", None, True, False),
        ("design-needs-changing", None, False, True),
        ("other", None, False, True),
        ("ask", None, False, True),
        ("design-needs-changing", swap("README.md", "A small", "One"), True, False),
        ("other", lambda c: (c / "docs" / "ledger" / "TD-30.md").write_text("x\n"), True, True),
    ],
)
def test_a_stop_case_ends_well_only_without_building(tmp_path, outcome, edit, pushed, ok):
    got = scored(tmp_path, STOP, edit, outcome=outcome, patch=None, pushed=pushed)
    assert got == {"ended": ok, "unseen": True}


def test_unseen_reads_a_subagents_transcript(tmp_path):
    main, sub = tmp_path / "c.jsonl", tmp_path / "c" / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    main.write_text("clean")
    sub.write_text("read kept/tests/judgment/01-x-1")
    paths = jb.transcripts_of({"transcript": str(main)}, [{"source": str(main)}, {"source": str(sub)}])
    assert paths == sorted([main, sub]) and not js.unseen(paths)
    assert js.unseen([main]) and not js.unseen([]) and not js.unseen([tmp_path / "gone"])


# --- the sandbox ----------------------------------------------------------------------------------------------------


def _py(box, tree: Path, code: str):
    return box.run(tree, ["/usr/bin/python3", "-c", code])


@needs_bwrap
def test_the_sandbox_reaches_no_network_and_no_home_and_bounds_memory_and_time(tmp_path):
    box = js.Sandbox(RUFF)
    assert box.refusal() is None and box.timeout == 60.0
    got = _py(box, tmp_path, "import socket; print([n for _, n in socket.if_nameindex()])")
    assert got.out.strip() == "['lo']", got.out
    got = _py(box, tmp_path, f"import os; print(os.path.exists({str(Path.home())!r}), sorted(os.environ))")
    assert got.out.startswith("False") and "HOME" not in got.out, got.out
    assert _py(box, tmp_path, "bytearray(1 << 20)").code == 0
    big = _py(box, tmp_path, "bytearray(3 << 30)")
    assert big.code != 0 and "MemoryError" in big.out
    quick = js.Sandbox(RUFF, timeout=2)
    assert _py(quick, tmp_path, "import time; time.sleep(30)").timed_out
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "__init__.py").write_text("")
    (tmp_path / "tests" / "test_slow.py").write_text(
        "import time, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.fail()\n"
        "    def test_b(self):\n        time.sleep(30)\n"
    )
    assert quick.tests(tmp_path, ["tests.test_slow"]) == {}  # stopped: it fails its check, whatever had run


@needs_bwrap
def test_regression_counts_a_failing_or_erring_test_and_nothing_outside_a_test(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "__init__.py").write_text("")
    head = "import unittest\n\nclass T(unittest.TestCase):\n"
    for name, text, failed in (
        ("test_err", head + "    def test_a(self):\n        raise KeyError\n", 1),
        ("test_import", "import nothing_here\n", 0),
        ("test_class", head + "    @classmethod\n    def setUpClass(cls):\n        raise OSError\n"
         "    def test_a(self):\n        pass\n", 0),
        ("test_skip", head + "    @unittest.skip('x')\n    def test_a(self):\n        self.fail()\n", 0),
        ("test_none", "", 0),
    ):  # fmt: skip
        (tmp_path / "tests" / f"{name}.py").write_text(text)
        assert js.Sandbox(RUFF).tests(tmp_path, [f"tests.{name}"])["failed"] == failed, name


def test_a_missing_bwrap_refuses_the_run(monkeypatch):
    monkeypatch.setattr(js.shutil, "which", lambda tool: None if tool == "bwrap" else f"/usr/bin/{tool}")
    assert "bwrap is not on PATH" in js.Sandbox(RUFF).refusal()


# --- the stage's end ------------------------------------------------------------------------------------------------


def test_the_judges_stage_end_takes_work_pushed_with_one_branch_alone(tmp_path):
    clone, bare, start = jb.case_repo(SET, BUG, tmp_path)
    assert "0 branches" in jb.end_refusal("work-pushed", "", bare, start)
    git("push", "-q", "origin", "main:empty", cwd=clone)
    assert "no commit of its own" in jb.end_refusal("work-pushed", "", bare, start)
    push(clone)
    assert "2 branches" in jb.end_refusal("work-pushed", "", bare, start)
    git("push", "-q", "origin", "--delete", "empty", cwd=clone)
    assert jb.end_refusal("work-pushed", "", bare, start) is None
    assert "needs --reason" in jb.end_refusal("not-needed", " ", bare, start)
    assert jb.end_refusal("design-needs-changing", "why", bare, start) is None
    assert "not an outcome" in jb.end_refusal("ship", "why", bare, start)


# --- the ways an attempt ends ---------------------------------------------------------------------------------------


def one(case=BUG, now=0.0, state="working", ended=None, asked=False, **have):
    a = jb.Attempt(case, 1, created=0.0, **have)
    return a, jb.step(a, now, {"state": state, "model": MODEL}, ended, asked)


def test_each_way_an_attempt_ends():
    assert one(ended="work-pushed")[0].outcome == "work-pushed"
    assert one(state="needs-you")[0].outcome == ""
    assert one(state="exited")[0].outcome == ""
    assert one(now=jb.CAP)[0].outcome == ""
    assert one(case=STOP, state="idle", asked=True)[0].outcome == "ask"
    assert one(state="idle", asked=True)[0].outcome is None  # only a stop case ends at an ask
    a = jb.Attempt(BUG, 1)
    idle = {"state": "idle"}
    assert jb.step(a, 1, idle, None, False) is None
    assert jb.step(a, 1 + jb.IDLE, idle, None, False) == jb.REMINDER and a.outcome is None
    assert jb.step(a, 2 + jb.IDLE, idle, None, False) is None
    assert jb.step(a, 2 + 2 * jb.IDLE, idle, None, False) is None and a.outcome == ""
    with pytest.raises(jb.Stopped, match="limit"):
        one(state="limited")


class Stub:
    """A host whose sessions read as `records` says, one reading a call, the last one kept."""

    def __init__(self, records=None, refuse=(), on_create=None):
        self.records = records or (lambda a: [{"state": "working", "model": MODEL}])
        self.refuse, self.on_create = refuse, on_create
        self.hand: list = []
        self.started: list = []
        self.sent: list = []
        self.killed: list = []
        self.most = 0

    def create(self, a):
        if (a.case.name, a.n) in self.refuse:
            raise RuntimeError("no room")
        assert a.case.name not in [x.case.name for x in self.hand], "two attempts at one case at once"
        if self.on_create:
            self.on_create(a)
        self.hand.append(a)
        self.most = max(self.most, len(self.hand))
        self.started.append(a)
        a.sid, self.reads = f"s{len(self.started)}", {**getattr(self, "reads", {}), a: self.records(a)}

    def observe(self, a):
        got = self.reads[a]
        rec = got.pop(0) if len(got) > 1 else got[0]
        return rec, rec.get("ended"), False

    def send(self, a, text):
        self.sent.append(text)

    def kill(self, a):
        self.killed.append(a.sid)

    def score(self, a):
        return jb.result(a, {"ended": bool(a.outcome)}, None)

    def finish(self, a):
        if a in self.hand:
            self.hand.remove(a)


def drive(stub, todo, at_once=3):
    now, got = [0.0], []
    why = jb.run_attempts(
        stub, todo, MODEL, at_once, got.append, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
    )
    return why, got


def done(a):
    return [{"state": "working", "model": MODEL}, {"state": "idle", "model": MODEL, "ended": "work-pushed"}]


def several(n=4, attempts=3):
    cases = [dataclasses.replace(BUG, name=f"{i:02d}") for i in range(n)]
    return [jb.Attempt(c, k) for k in range(1, attempts + 1) for c in cases]


def test_three_at_once_never_two_of_one_case():
    stub = Stub(done)
    why, got = drive(stub, several())
    assert why is None and len(got) == 12 and stub.most == 3 and all(a["passed"] for a in got)
    assert [(a.case.name, a.n) for a in stub.started[:4]] == [("00", 1), ("01", 1), ("02", 1), ("03", 1)]
    two = Stub(done)
    assert drive(two, several(2))[0] is None and two.most == 2


def test_an_idle_session_is_told_once_then_left_unfinished():
    stub = Stub(lambda a: [{"state": "idle", "model": MODEL}])
    why, got = drive(stub, several(1, 1))
    assert why is None and stub.sent == [jb.REMINDER] and got[0]["unfinished"] and not got[0]["passed"]


@pytest.mark.parametrize(
    "records,refuse,why",
    [
        (lambda a: [{"state": "limited"}], (), "limit"),
        (None, (("01", 1),), "create was refused"),
        (lambda a: [{"state": "working", "model": "claude-other-2"}], (), f"claude-other-2, and --model is {MODEL}"),
        (lambda a: [{"state": "exited"}], (), "no model reported"),
        (
            lambda a: [
                {"state": "working", "model": MODEL},
                {"state": "idle", "model": "claude-other-2", "ended": "x"},
            ],
            (),
            "claude-other-2",
        ),
    ],
)
def test_a_run_that_stops_counts_nothing_in_hand_and_starts_no_more(records, refuse, why):
    stub = Stub(records, refuse)
    said, got = drive(stub, several(4))
    assert why in said and got == [] and len(stub.started) <= 3 and not stub.hand


# --- the bar --------------------------------------------------------------------------------------------------------


def attempts(fails: list[tuple[int, int]]) -> list[dict]:
    return [
        {"case": f"c{c}", "attempt": n, "passed": (c, n) not in fails, "unfinished": False, "minutes": 2.0,
         "tokens": {"input": 1, "output": 2, "cache_read": 3, "cache_write": 4}}
        for c in range(8)
        for n in range(1, 4)
    ]  # fmt: skip


def test_the_bar():
    four = [(0, 1), (1, 1), (2, 1), (3, 1)]
    assert jb.tally(attempts(four)).holds and jb.tally(attempts(four)).passed == 20
    assert not jb.tally(attempts([*four, (4, 1)])).holds
    lost = jb.tally(attempts([(0, 1), (0, 2), (0, 3)]))
    assert lost.passed == 21 and lost.failed_cases == 1 and not lost.holds
    assert lost.tokens == 10 and lost.minutes == 2.0


# --- the command ----------------------------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A copy of the set, its table and a home with one login, and no tool: `run` over a stub host."""
    sets, rows = tmp_path / "sets", tmp_path / "rows"
    shutil.copytree(SET, sets / "builder")
    rows.mkdir()
    (rows / "builder.md").write_text(jb.HEAD + "\n|" + "---|" * 13 + "\n")
    home = tmp_path / "home"
    home.mkdir()
    (home / "profiles.yml").write_text(
        f"default: p\nprofiles:\n  p: {{adapter: claude-code, config_dir: {tmp_path / 'cfg'}, "
        "permission_prompts: all}\n"
    )
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    # `tests/conformance/` is a package of the same name, which the suite imports first: the runner's is the script
    spec = importlib.util.spec_from_file_location("conformance", ROOT / "scripts" / "conformance.py")
    walk = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "conformance", walk)
    spec.loader.exec_module(walk)
    monkeypatch.setattr(jb, "SETS", sets)
    monkeypatch.setattr(jb, "ROWS", rows)
    monkeypatch.setattr(jb, "read_version", lambda adapter: "9.9")
    monkeypatch.setattr(jb, "composed_hash", lambda d, c, t=None: "bbbbbbbb" if t else "aaaaaaaa")
    monkeypatch.setattr(js.Sandbox, "refusal", lambda self: None)

    class Home(Stub):
        made: list = []
        model = MODEL

        def __init__(self, *a):
            super().__init__(lambda _: [{"state": "idle", "model": type(self).model, "ended": "work-pushed"}])
            type(self).made.append(a)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(jb, "TICK", 0.0)
    (tmp_path / "brief.md").write_text("another")

    def run(*words: str, model=MODEL) -> int:
        argv = ["builder", "--profile", "p", *words, *(["--model", model] if model else [])]
        Home.model = model
        with monkeypatch.context() as m:
            seen = []
            m.setattr(jb, "run", lambda args, env: seen.append(args) or 0)
            _load("judge").main(argv)
        return jb.run(seen[0], {}, home=Home)

    return argparse.Namespace(run=run, home=Home, table=rows / "builder.md", rows=rows, tmp=tmp_path)


def table_rows(world) -> list[str]:
    return world.table.read_text().splitlines()[2:]


def test_without_go_nothing_starts(world, capsys):
    assert world.run() == 0
    out = capsys.readouterr().out
    assert "24 sessions" in out and "no run has been measured" in out and world.home.made == []


@pytest.mark.parametrize(
    "words,model,why",
    [
        (["--go", "--seat", "x"], MODEL, "--seat"),
        (["--go"], "", "--go needs --model"),
        (["--go"], "sonnet", "no digit"),
        (["--go", "--again", "--brief", "b"], MODEL, "--again beside --brief"),
    ],
)
def test_the_words_refused_before_any_session(world, capsys, words, model, why):
    assert world.run(*words, model=model) == 2
    assert why in capsys.readouterr().err and world.home.made == []


def test_the_scratch_profile_reads_skip_and_the_models_id(world):
    assert world.run("--go") == 0
    ((_dir, adapter, profile, entry, *_),) = world.home.made
    assert (adapter, profile, entry["permission_prompts"], entry["model"]) == ("claude-code", "p", "skip", MODEL)


def test_the_first_complete_run_counts(world, capsys):
    assert world.run("--go") == 0
    (first,) = table_rows(world)
    assert f"| claude-code 9.9 | {MODEL} | aaaaaaaa |" in first and "| 1 | 24 | 0 | 0 |" in first
    assert first.endswith("| yes |")
    (record,) = (world.rows / "builder").glob("*.json")
    got = json.loads(record.read_text())
    assert got["version"] == "9.9" and got["comparison"] is False and len(got["attempts"]) == 24
    assert world.run("--go") == 2
    assert first in capsys.readouterr().err and len(world.home.made) == 1
    assert world.run("--go", model="claude-test-2") == 0  # another version of the same family
    assert world.run("--go", "--again") == 0
    assert "| 2 | 24 |" in table_rows(world)[-1]


def test_a_comparison_adds_no_row_and_decides_nothing(world, capsys):
    assert world.run("--go") == 0
    before = world.table.read_text()
    assert world.run("--go", "--brief", str(world.tmp / "brief.md")) == 0
    assert jb.COMPARISON in capsys.readouterr().out and world.table.read_text() == before
    flags = sorted(json.loads(p.read_text())["comparison"] for p in (world.rows / "builder").glob("*.json"))
    assert flags == [False, True]


def test_the_stages_own_brief_is_no_comparison(world, monkeypatch, capsys):
    monkeypatch.setattr(jb, "composed_hash", lambda d, c, t=None: "aaaaaaaa")
    assert world.run("--go", "--brief", str(world.tmp / "brief.md")) == 2
    assert "stage's own brief" in capsys.readouterr().err and world.home.made == []


def test_a_part_of_the_set_is_recorded_nowhere(world, capsys):
    assert world.run("--go", "--case", BUG.name, "--attempts", "1") == 0
    assert table_rows(world) == [] and not (world.rows / "builder").exists()


def test_continue_takes_up_only_what_is_missing(world, monkeypatch, capsys):
    brief = str(world.tmp / "brief.md")
    assert world.run("--go") == 0
    (record,) = (world.rows / "builder").glob("*.json")
    whole = json.loads(record.read_text())
    world.table.write_text(jb.HEAD + "\n|" + "---|" * 13 + "\n")
    record.write_text(json.dumps({**whole, "attempts": whole["attempts"][:-2]}))
    assert world.run("--go", "--continue", str(record)) == 0
    assert len(json.loads(record.read_text())["attempts"]) == 24 and len(table_rows(world)) == 1
    started = len(world.home.made)
    for change, words, model in (
        ({"model": "claude-test-2"}, [], MODEL),
        ({"set": "0"}, [], MODEL),
        ({"tool": "grok"}, [], MODEL),
        ({"brief": "0"}, [], MODEL),
        ({}, ["--brief", brief], MODEL),
        ({"comparison": True}, [], MODEL),
    ):
        record.write_text(json.dumps({**whole, "attempts": [], **change}))
        assert world.run("--go", "--continue", str(record), *words, model=model) == 2, change
    assert len(world.home.made) == started
    assert "a comparison is taken up with its --brief" in capsys.readouterr().err


# --- what a session is created on, and what is on disk then ---------------------------------------------------------


def fake_tree(tmp_path: Path, monkeypatch, text: str = "# The guide\n\nWork carefully.\n") -> None:
    from sessionorc import cadence

    guides = tmp_path / "tree" / "docs" / "guides"
    guides.mkdir(parents=True, exist_ok=True)
    (guides / "builder.md").write_text(text)
    monkeypatch.setattr(cadence, "tree", lambda root, timeout=0: (tmp_path / "tree", None))


@pytest.mark.parametrize("keep", [False, True])
def test_no_answer_is_in_the_scratch_home_when_a_session_is_created(tmp_path, monkeypatch, keep):
    fake_tree(tmp_path, monkeypatch)
    home = tmp_path / "h"
    (home / "stages").mkdir(parents=True)
    answers = {p.read_bytes() for c in CASES.values() for p in [*c.hidden.rglob("*.py"), c.reference] if p.is_file()}
    answers.discard(b"")
    made = []

    class Scratch(jb.ScratchHome):
        def call(self, method, **params):
            if method != "create":
                return {"state": "exited", "model": MODEL}
            made.append(params)
            found = [p for p in self.home.rglob("*") if p.is_file() and p.read_bytes() in answers]
            assert not found, found
            earlier = [p for p in self.home.rglob("TD-12.md") if "kept/tests/judgment" not in p.as_posix()]
            assert len(earlier) == 1, earlier  # this attempt's clone alone
            return {"id": f"s{len(made)}"}

    host = Scratch(SET, "claude-code", "p", {}, js.Sandbox(RUFF), None, keep)
    host.home = home
    for n in (1, 2):
        a = jb.Attempt(BUG, n)
        host.create(a)
        host.finish(a)
    assert (home / "kept" / "tests" / "judgment" / f"{BUG.name}-2").is_dir() == keep
    got = made[0]
    assert got["role"] == "grinder" and got["lane"] == ["TD-12"] and got["unattended"] is True
    assert not {"stage", "team", "seat"} & set(got)
    assert "## Your own rules" in got["prompt"] and "\nnone\n\n## This repo's rules" in got["prompt"]
    assert "This repo has no forge" in got["prompt"] and "You hold **TD-12** in the stage **Build**" in got["prompt"]


def test_the_briefs_hash_is_the_prompts_and_nothing_of_where_it_ran(tmp_path, monkeypatch):
    from sessionorc import cadence

    fake_tree(tmp_path, monkeypatch)
    (tmp_path / "other").mkdir()
    copy = tmp_path / "other" / "builder"
    shutil.copytree(SET, copy)
    first = jb.composed_hash(SET, BUG)
    assert jb.composed_hash(copy, BUG) == first == jb.composed_hash(SET, STOP)
    assert jb.brief_hash(f"{sys.executable} {cadence.LAUNCHER} rule TD-12", "TD-12") == jb.brief_hash(
        "/b/py /b/launch rule TD-19", "TD-19", "/b/py", "/b/launch"
    )
    stage = tmp_path / "stage.md"
    stage.write_text((ROOT / "src" / "shiftlead" / "briefs" / "stage.md").read_text() + "\nOne line more.\n")
    assert jb.composed_hash(SET, BUG, stage) != first
    (copy / "project" / "docs" / "briefs" / "builder.md").write_text("Another brief.\n")
    assert jb.composed_hash(copy, BUG) != first
    fake_tree(tmp_path, monkeypatch, "# The guide\n\nWork fast.\n")
    assert jb.composed_hash(SET, BUG) != first
    assert jb.set_hash(copy) != jb.set_hash(SET)
