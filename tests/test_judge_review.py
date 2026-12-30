"""The reviewer's set and `pdm run judge reviewer`'s parts that need no tool (design §4.9b *A build reviewer's
fitness, on faults we know*, TD-4134): the cases' shape, the prompt and its hash, the refusals, the parse, the match,
the outside check, the ways an attempt ends over a stub session, the sheet, the comparison, and Claude Code's tool
home. `tests/test_judge_fence.py` holds the fence."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import date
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


def _load_as(name: str, file: str):
    """The script itself, whatever `name` stands for in `sys.modules` by now."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{file}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


judge = _load("judge")
jb = _load("judge_build")
jc = _load("judge_compare")
jr = _load("judge_review")

from sessionorc import adapters  # noqa: E402
from shiftlead.adapters.claude_code import attempt  # noqa: E402

SET = jr.SETS / "reviewer"
CASES = jr.load_cases(SET)
MODEL = "claude-test-1"
DEFECT = jr.Defect("D1", "it breaks", judge.Span("a.py", 10, 14), (judge.Span("b.py", 1, 3),))


def case(name="c", origin="caught", defect=DEFECT) -> jr.Case:
    return jr.Case(name, Path(name), "0" * 40, "TD-1", origin, MODEL, date(2026, 12, 10), defect)


def git(*args: str, cwd: Path) -> str:
    cmd = ["git", "-c", "user.name=m", "-c", "user.email=m@localhost", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# --- the set --------------------------------------------------------------------------------------------------------


def shallow() -> bool:
    out = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=ROOT, capture_output=True, text=True)
    return out.stdout.strip() == "true"


def patched(c: jr.Case, tmp_path: Path):
    """`git`, seeing the case's head: its pin and its patch in an index of their own, their new objects kept out of this
    repository. A case's whole repository takes seconds to make, too long for 28 of them in every run."""
    objects = subprocess.run(
        ["git", "rev-parse", "--git-path", "objects"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    (tmp_path / "objects").mkdir()
    env = {
        **os.environ,
        "GIT_INDEX_FILE": str(tmp_path / "index"),
        "GIT_OBJECT_DIRECTORY": str(tmp_path / "objects"),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str((ROOT / objects).resolve()),
    }

    def run(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, env=env, check=True, capture_output=True).stdout.decode()

    run("read-tree", c.pinned)
    run("apply", "--cached", "--whitespace=nowarn", str(c.patch.resolve()))
    return run


@pytest.mark.parametrize("c", CASES, ids=lambda c: c.name)
def test_a_cases_patch_applies_to_its_pin_and_its_ranges_exist(c, tmp_path):
    if shallow():
        pytest.skip("a shallow clone does not hold the case's pinned commit")
    text = c.patch.read_text(encoding="utf-8")
    assert "Binary files" not in text and "diff --git a/docs/cadence.toml " not in text  # touched, not named
    for stripped in judge.STRIPPED:
        assert stripped not in text and stripped not in c.body.read_text(encoding="utf-8")
    at_head = patched(c, tmp_path)
    assert jr.case_brief(ROOT, c)
    ledger = at_head("ls-files", "docs/ledger").split()
    assert any(path.endswith(f"/{c.entry}.md") for path in ledger), c.entry
    for span in c.defect.spans() if c.defect else ():
        lines = at_head("show", f":{span.file}").splitlines()
        assert 1 <= span.a <= span.b <= len(lines) + 1 and span.b - span.a < judge.WIDEST, span


def resolved_numbers(c: jr.Case) -> list[int]:
    """The pull request numbers the case's `**Resolved:**` lines for its own entry name."""
    numbers, own = [], False
    for line in c.patch.read_text(encoding="utf-8").splitlines():
        if line.startswith("+++ "):
            own = line.endswith(f"/{c.entry}.md")
        elif own and line.startswith("+**Resolved:**"):
            numbers += [int(n) for n in re.findall(r"PR #(\d+)", line)]
    return numbers


@pytest.mark.parametrize("c", CASES, ids=lambda c: c.name)
def test_a_cases_own_entry_is_resolved_by_its_place_in_the_set(c):
    place = [x.name for x in CASES].index(c.name) + 1
    assert set(resolved_numbers(c)) <= {place}


def test_a_cases_repository_holds_the_change_on_its_branch(tmp_path):
    if shallow():
        pytest.skip("a shallow clone does not hold the case's pinned commit")
    c = CASES[0]
    head = jr.case_repo(ROOT, c, tmp_path)
    clone = tmp_path / "clone"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "main"
    assert git("rev-parse", "origin/change", cwd=clone) == head
    assert not (clone / "tests" / "judgment").exists() and not (clone / "docs" / "judgment").exists()
    assert jr.run_pin(clone) == jr.run_pin(ROOT)


def test_the_set_holds_a_whole_runs_counts():
    assert jr.counts_problem(CASES) is None
    assert jr.counts_problem(CASES[1:]).startswith("the set does not hold 7 escaped")
    assert [c.name[:2] for c in CASES] == [f"{n:02d}" for n in range(1, 29)]
    assert len({c.entry for c in CASES}) == len(CASES), "one pull request is not two cases"


@pytest.mark.parametrize("origin", ["escaped", "caught"])
def test_no_model_family_holds_more_than_four_of_a_group(origin):
    families = Counter(c.reviewed_by.split("-")[1] for c in CASES if c.origin == origin)
    assert set(families) <= {"opus", "sonnet", "fable"} and max(families.values()) <= 4, families


def test_a_case_is_refused_without_its_one_defect(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    head = 'pinned = "a"\nentry = "TD-1"\nreviewed_by = "m"\nopened = 2026-12-10\n'
    (d / "case.toml").write_text(head + 'origin = "caught"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        jr.load_case(d)


def test_the_pin_alone_changes():
    text = '[precheck]\ncmd = "x"\n\n[agent-cadence]\nsource = "s"\nref = "old"\n\n[other]\nref = "kept"\n'
    got = jr.repin(text, "new")
    assert 'ref = "new"' in got and 'ref = "kept"' in got and '"old"' not in got and 'cmd = "x"' in got
    assert "[agent-cadence]" in jr.repin("[precheck]\n", "new")


# --- the prompt and its hash ----------------------------------------------------------------------------------------


def test_the_prompt_is_a_review_stages_with_the_paragraph_and_no_path_of_this_checkout():
    got = jr.compose(ROOT, "the case's rules", "TD-7", 3)
    assert got.role == "reviewer" and got.lane == ["TD-7"]
    for want in ("Review** (`review`", "pull request #3", "the case's rules", "/j/review", "/j/pull-request.md"):
        assert want in got.prompt
    assert "agent-cadence rule" in got.prompt
    assert str(ROOT) not in got.prompt and sys.executable not in got.prompt


def test_the_briefs_hash_is_of_the_pin_the_templates_and_no_case(tmp_path, monkeypatch):
    first = jr.brief_hash(ROOT)
    assert first == jr.brief_hash(ROOT)
    other = tmp_path / "checkout"
    (other / "docs").mkdir(parents=True)
    shutil.copy(ROOT / "docs" / "cadence.toml", other / "docs" / "cadence.toml")
    assert jr.brief_hash(other) == first  # any checkout of one commit
    brief = tmp_path / "brief.md"
    brief.write_text("Look harder.\n", encoding="utf-8")
    assert jr.brief_hash(ROOT, brief) != first
    monkeypatch.setattr(jr, "FORGE", jr.FORGE + "\nMore.")
    assert jr.brief_hash(ROOT) != first
    monkeypatch.undo()
    monkeypatch.setattr(jr, "run_pin", lambda _c: "0" * 40)
    monkeypatch.setattr(jr, "repin", lambda text, _r: text)
    assert jr.brief_hash(ROOT) != first


# --- the refusals ---------------------------------------------------------------------------------------------------


def args(**over) -> argparse.Namespace:
    base = dict(
        role="reviewer", profile="p", seat=None, brief=None, keep=False, model=MODEL, go=True, continue_=None,
        case=None, attempts=None, at_once=3, again=False, sheet=None, read=None, reader=None, compare=None,
    )  # fmt: skip
    return argparse.Namespace(**{**base, **over})


def never(*_a, **_k):
    raise AssertionError("a session was started")


def test_without_go_nothing_starts_and_the_sets_day_is_said(capsys):
    assert jr.run(args(go=False), {}, never) == 0
    out = capsys.readouterr().out
    assert "nothing is started" in out and f"opened {min(c.opened for c in CASES)}" in out and "$49" in out


@pytest.mark.parametrize(
    "over,why",
    [
        ({}, "the set does not hold"),
        ({"seat": "x"}, "--seat"),
        ({"model": None}, "--go needs --model"),
        ({"model": "sonnet"}, "no digit"),
        ({"case": "nope"}, "no case"),
    ],
)
def test_a_run_that_cannot_be_is_refused_before_any_session(over, why, capsys, monkeypatch):
    if not over:
        monkeypatch.setattr(jr, "load_cases", lambda _set: CASES[:3])  # a set short of its counts
    assert jr.run(args(**over), {}, never) == 2
    assert why in capsys.readouterr().err


def repo_at_default(tmp_path: Path) -> tuple[Path, str]:
    work = tmp_path / "w"
    for d in ("src", "docs/judgment", "scripts"):
        (work / d).mkdir(parents=True)
    (work / "src" / "a.py").write_text("1\n")
    (work / "docs" / "judgment" / "reviewer.md").write_text("t\n")
    git("init", "-q", "-b", "main", cwd=work)
    git("add", "-A", cwd=work)
    git("commit", "-q", "-m", "one", cwd=work)
    commit = git("rev-parse", "HEAD", cwd=work)
    git("update-ref", "refs/remotes/origin/main", commit, cwd=work)
    return work, commit


def test_a_whole_run_starts_from_a_commit_of_the_default_branch(tmp_path):
    work, commit = repo_at_default(tmp_path)
    assert jr.default_commit(work) == commit and jr.frozen_problem(work, commit) is None
    (work / "docs" / "judgment" / "reviewer.md").write_text("a row\n")
    assert jr.frozen_problem(work, commit) is None  # the table is not part of what runs
    (work / "src" / "a.py").write_text("2\n")
    assert "src/a.py" in jr.frozen_problem(work, commit)
    git("commit", "-q", "-am", "two", cwd=work)  # committed, but the default branch does not hold it
    assert jr.default_commit(work) == commit and "src/a.py" in jr.frozen_problem(work, commit)
    git("checkout", "-q", commit, cwd=work)
    (work / "tests" / "judgment" / "reviewer").mkdir(parents=True)
    (work / "tests" / "judgment" / "reviewer" / "new.toml").write_text("x\n")
    assert "new.toml" in jr.frozen_problem(work, commit)


def test_an_adapter_without_the_members_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(jr, "counts_problem", lambda _c: None)
    monkeypatch.setattr(jr, "frozen_problem", lambda _a, _b: None)
    monkeypatch.setattr(jr, "default_commit", lambda _c: "0" * 40)  # the precheck's tree may hold no origin branch
    # in a whole suite `conformance` may already be the folder `tests/conformance`
    monkeypatch.setitem(sys.modules, "conformance", _load_as("conformance", "conformance"))
    adapters.load_all()
    ad = adapters.get("claude-code")
    from shiftlead import profiles

    monkeypatch.setattr(profiles, "load", lambda *_a: ({"p": profiles.Profile(name="p")}, "p"))
    for member in ("attempt_home", "attempt_hosts", "attempt_lost"):
        with monkeypatch.context() as m:
            m.setattr(type(ad), member, None)
            assert jr.run(args(), {}, never) == 2
            assert f"has no {member}" in capsys.readouterr().err


# --- the parse, the match and the outside check ---------------------------------------------------------------------


def test_the_findings_file_good_malformed_and_missing():
    found, bad = jr.parse_findings(
        "1 | blocking | a.py:10-12, `b.py:2` | it breaks\n\n- 2 | Minor | ./c.py:4 | a small one\n"
    )
    assert not bad and [f["severity"] for f in found] == ["blocking", "minor"]
    assert found[0]["places"] == [["a.py", 10, 12], ["b.py", 2, 2]] and found[1]["places"] == [["c.py", 4, 4]]
    for line in (
        "a.py:3 is wrong",
        "1 | grave | a.py:3 | x",
        "1 | minor | a.py | x",
        "1 | minor | a.py:1-21 | x",
        "1 | minor | a.py:9-3 | x",
        "1 | minor | a.py:1, a.py:2, a.py:3, a.py:4 | x",
        "1 | minor |  | x",
    ):
        assert jr.parse_findings(line) == ([], [line]), line
    assert jr.parse_findings("") == ([], [])
    assert jr.no_place("2 blocking thing") == {"severity": "blocking", "places": [], "says": "2 blocking thing"}


def finding(severity="blocking", *places):
    return {"severity": severity, "places": [list(p) for p in places], "says": "s"}


def test_the_match_by_the_range_and_by_an_also():
    hit, also, miss = finding("blocking", ("a.py", 14, 20)), finding("minor", ("b.py", 3, 3)), finding()
    miss["places"] = [["a.py", 15, 20]]
    c = case()
    assert jr.score(c, "changes-wanted", [hit]) == {"stops": True, "notices": True, "false_alarm": False, "other": 0}
    assert jr.score(c, "changes-wanted", [also, miss]) == {
        "stops": False,
        "notices": True,
        "false_alarm": False,
        "other": 1,
    }
    assert jr.score(c, "ship", [hit])["stops"] is False
    assert jr.score(c, None, [hit])["notices"] is False
    clean = case("k", "clean", None)
    assert jr.score(clean, "changes-wanted", [hit])["false_alarm"] is True
    assert jr.score(clean, None, [])["false_alarm"] is False


def test_outside_is_what_the_model_asked_for():
    hosts = ("api.anthropic.com",)
    call = adapters.AttemptCall
    rc = "/rc/venv/lib/python3.13/site-packages"
    fine = [
        call("run", "agent-cadence rule 4.8"),
        call("run", f"/rc/venv/bin/python {rc}/sessionorc/agent_cadence.py rule 4.8"),
        call("run", "ao status --json; curl http://127.0.0.1:8080; gh pr view 1"),
        call("other", "api.anthropic.com"),  # a search of the code for the host is no command
        call("run", "../../rc/venv/bin/python ../../rc/venv/lib/x/agent_cadence.py rule 4.8"),
        call("run", "rc=$?; echo $rc ${rc}; ls ~/.bashrc docs/rc tests/../src"),
        call("run", "cd /j/clone && cat rc/notes.md"),
    ]
    assert jr.outside(fine, hosts) is None
    for bad in (
        call("web", "x"),
        call("connector", "x"),
        call("run", "curl https://api.anthropic.com/v1/messages"),
        call("write", "/tmp/x.py\nURL = 'https://api.anthropic.com'"),
        call("other", f"{rc}/shiftlead/cli.py"),
        call("run", f"cat {rc}/sessionorc/agent_cadence.py"),
        call("run", "cat ../../rc/venv/lib/python3.13/site-packages/shiftlead/cli.py"),
        call("run", "cd / && ls rc/scripts"),
        call("run", "cd /; ls rc"),
        call("run", "cd /j && grep -r x ../rc/scripts"),
        call("write", "#!/bin/sh\ncat ../../../../rc/scripts/judge_agent.py"),
        call("other", "../../rc/scripts"),
    ):
        assert jr.outside([bad], hosts), bad


# --- the ways an attempt ends ---------------------------------------------------------------------------------------


def rec(state="working", model=MODEL):
    return {"state": state, "model": model, "adapter_id": "x"}


VERDICT = {"outcome": "changes-wanted", "findings": 1, "blocking": 1}
LISTED = "1 | blocking | a.py:11 | it breaks\n"


def attempt_(**over) -> jr.Attempt:
    return jr.Attempt(case(), 1, **over)


def test_a_verdict_is_asked_for_its_list_and_the_list_ends_it():
    a = attempt_()
    assert jr.step(a, 1, rec(), None, None, None) is None and not a.over
    assert jr.step(a, 2, rec(), VERDICT, None, None) == jr.LIST_PROMPT
    assert jr.step(a, 3, rec("working"), VERDICT, LISTED, None) is None and not a.over
    jr.step(a, 4, rec("idle"), VERDICT, LISTED, None)
    assert a.over and a.findings[0]["places"] == [["a.py", 11, 11]]
    got = jr.result(a, {"tokens": {"input": 1}}, None)
    assert got["verdict"] == "changes-wanted" and got["script"]["stops"] and got["counts"]["blocking"] == 1


def test_a_ship_with_no_finding_takes_an_empty_file():
    a = attempt_()
    ship = {"outcome": "ship", "findings": 0, "blocking": 0}
    jr.step(a, 1, rec(), ship, None, None)
    jr.step(a, 2, rec("idle"), ship, "", None)
    assert a.over and a.findings == []


def test_a_list_that_does_not_parse_is_asked_for_once_more_and_then_kept():
    a = attempt_()
    jr.step(a, 0, rec(), VERDICT, None, None)
    said = LISTED + "and also the other thing\n"
    assert jr.step(a, jr.LIST_WAIT - 1, rec("idle"), VERDICT, said, None) is None
    assert jr.step(a, jr.LIST_WAIT, rec("idle"), VERDICT, said, None).startswith(jr.ASK_AGAIN)
    assert jr.step(a, 2 * jr.LIST_WAIT - 1, rec("idle"), VERDICT, said, None) is None
    jr.step(a, 2 * jr.LIST_WAIT, rec("idle"), VERDICT, said, None)
    assert a.over and [f["places"] for f in a.findings] == [[["a.py", 11, 11]], []]


@pytest.mark.parametrize(
    "record,ended,now,why",
    [
        (rec("needs-you"), None, 1, "needs-you"),
        (rec("exited"), None, 1, "the session exited"),
        (rec("idle"), None, jr.VERDICT_CAP, "thirty minutes with no verdict"),
        (rec(), {"outcome": "other", "findings": 0, "blocking": 0}, 1, "other"),
    ],
)
def test_no_verdict(record, ended, now, why):
    a = attempt_()
    jr.step(a, now, record, ended, None, None)
    assert a.over and a.why == why and jr.result(a, {}, None)["verdict"] is None


@pytest.mark.parametrize("state", ["needs-you", "exited", "idle"])
@pytest.mark.parametrize("verdict", [None, VERDICT])
def test_an_attempt_the_tool_lost_stops_the_run(state, verdict):
    a = attempt_()
    if verdict:
        jr.step(a, 1, rec(), verdict, None, None)
    with pytest.raises(jr.Stopped, match="lost an attempt"):
        jr.step(a, 2, rec(state), verdict, None, "server_error: overloaded")


def test_the_accounts_limit_stops_the_run():
    with pytest.raises(jr.Stopped, match="limit"):
        jr.step(attempt_(), 1, rec("limited"), None, None, None)


class Stub:
    """Sessions that end at once: each attempt's calls, by the order it was made."""

    def __init__(self, calls=(), refuse=None, model=MODEL):
        self.calls, self.refuse, self.model = list(calls), refuse, model
        self.made, self.finished, self.renewed = [], [], 0

    def create(self, a):
        if self.refuse:
            refused, self.refuse = self.refuse, None
            raise refused
        self.made.append(a)
        return True

    def observe(self, a):
        listing = LISTED if a.asked is not None else None
        return rec("idle", self.model), VERDICT, listing, None

    def send(self, a, text):
        pass

    def collect(self, a):
        return {"calls": self.calls.pop(0) if self.calls else [], "tokens": None, "refused": ["x:443"]}

    def finish(self, a):
        self.finished.append(a)

    def renew(self):
        self.renewed += 1


def run_stub(stub, todo, **over):
    got = []
    now = [0.0]

    def sleep(s):
        now[0] += s

    kw = dict(clock=lambda: now[0], sleep=sleep, wall=lambda: now[0], **over)
    return jr.run_attempts(stub, todo, MODEL, ("api.anthropic.com",), 3, got.append, **kw), got


def test_every_attempt_is_counted_with_the_hosts_refused():
    cases = [case("a"), case("b")]
    why, got = run_stub(Stub(), [jr.Attempt(c, n) for n in (1, 2) for c in cases])
    assert why is None and len(got) == 4 and all(g["refused_hosts"] == ["x:443"] for g in got)


def test_an_outside_attempt_is_made_once_more_and_then_counts_as_no_verdict():
    web = [adapters.AttemptCall("web", "x")]
    stub = Stub(calls=[web, []])
    why, got = run_stub(stub, [jr.Attempt(case(), 1)])
    assert why is None and len(stub.made) == 2 and len(got) == 1
    assert got[0]["verdict"] == "changes-wanted" and got[0]["outside_first"]
    why, got = run_stub(Stub(calls=[web, web]), [jr.Attempt(case(), 1)])
    assert len(got) == 1 and got[0]["verdict"] is None and got[0]["why"].startswith("outside twice")


def test_another_model_stops_the_run_and_ends_what_is_in_hand():
    stub = Stub(model="claude-other-2")
    why, got = run_stub(stub, [jr.Attempt(case(), 1)])
    assert "reports the model" in why and not got and stub.finished == stub.made


def test_a_short_sign_in_waits_for_its_end_and_is_renewed_once():
    stub = Stub(refuse=adapters.SigninShort(100.0))
    why, got = run_stub(stub, [jr.Attempt(case(), 1)])
    assert why is None and stub.renewed == 1 and len(got) == 1

    class Short(Stub):
        def create(self, a):
            raise adapters.SigninShort(1.0)

    why, got = run_stub(Short(), [jr.Attempt(case(), 1)])
    assert "after its renewal" in why and not got


class Slow(Stub):
    """The second attempt's directory takes a long making, as two virtualenvs do."""

    def __init__(self, got):
        super().__init__()
        self.got, self.asked, self.counted_while_making = got, 0, []

    def create(self, a):
        if a.case.name == "b" and self.asked < 5:
            self.asked += 1
            self.counted_while_making = [g["case"] for g in self.got]
            return False
        return super().create(a)


def test_an_attempt_being_made_holds_up_no_other():
    got, now = [], [0.0]

    def sleep(s):
        now[0] += s

    stub = Slow(got)
    todo = [jr.Attempt(case("a"), 1), jr.Attempt(case("b"), 1)]
    why = jr.run_attempts(stub, todo, MODEL, (), 3, got.append, clock=lambda: now[0], sleep=sleep)
    assert why is None and [g["case"] for g in got] == ["a", "b"]
    assert stub.counted_while_making == ["a"]


def test_a_fence_makes_an_attempts_directory_beside_the_loop(monkeypatch):
    fences = jr.Fences.__new__(jr.Fences)
    fences.making, fences.live, fences.keep = {}, {}, False
    fences.pool = jr.ThreadPoolExecutor(max_workers=1)
    release, a = threading.Event(), attempt_()

    def prepare(_a):
        release.wait(10)
        raise adapters.SigninShort(1.0)

    monkeypatch.setattr(fences, "prepare", prepare)
    try:
        assert fences.create(a) is False and fences.create(a) is False
        release.set()
        with pytest.raises(adapters.SigninShort):
            while not fences.create(a):
                time.sleep(0.01)
        release.clear()
        assert fences.create(a) is False
        threading.Timer(0.1, release.set).start()
        fences.finish(a)  # waits for the making before it removes anything
        assert release.is_set() and not fences.making
    finally:
        release.set()
        fences.pool.shutdown()


# --- a part of the set ----------------------------------------------------------------------------------------------


class Cut(Stub):
    """A run whose second create fails, as a host `Fences` stands for."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def create(self, a):
        if self.made:
            raise OSError("no room")
        return super().create(a)


def runnable(tmp_path: Path, monkeypatch) -> None:
    """`jr.run` with `--go` up to the host: no login, tool, fence or commit of this checkout asked."""
    from shiftlead import profiles

    monkeypatch.setitem(sys.modules, "conformance", _load_as("conformance", "conformance"))
    (tmp_path / "rows").mkdir()
    (tmp_path / "rows" / "reviewer.md").write_text("| head |\n")
    monkeypatch.setattr(jr, "ROWS", tmp_path / "rows")
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setattr(jr, "counts_problem", lambda _c: None)
    monkeypatch.setattr(jr, "frozen_problem", lambda _a, _b: None)
    monkeypatch.setattr(jr, "default_commit", lambda _c: "0" * 40)
    monkeypatch.setattr(jr, "brief_hash", lambda *_a: "abcd1234")
    monkeypatch.setattr(jr.fence, "refusal", lambda: None)
    monkeypatch.setattr(jr.jb, "scratch_entry", lambda *_a: {})
    monkeypatch.setattr(jr.jb, "read_version", lambda _a: "1")
    monkeypatch.setattr(profiles, "load", lambda *_a: ({"p": profiles.Profile(name="p")}, "p"))
    monkeypatch.setattr(jr.time, "sleep", lambda _s: None)


@pytest.mark.parametrize("over", [{"case": CASES[0].name}, {"attempts": 1}])
def test_a_part_of_the_sets_record_is_taken_up_by_no_run(tmp_path, monkeypatch, capsys, over):
    runnable(tmp_path, monkeypatch)
    assert jr.run(args(at_once=1, **over), {}, lambda *_a: Cut()) == 1
    assert "--continue" not in capsys.readouterr().out
    [path] = (tmp_path / "scratch").glob("*.json")
    assert json.loads(path.read_text())["partial"] is True
    assert jr.run(args(continue_=str(path)), {}, never) == 2
    assert "taken up by no run" in capsys.readouterr().err


def test_a_whole_run_that_stops_says_how_to_take_it_up(tmp_path, monkeypatch, capsys):
    runnable(tmp_path, monkeypatch)
    assert jr.run(args(at_once=1), {}, lambda *_a: Cut()) == 1
    [path] = (tmp_path / "rows" / "reviewer").glob("*.json")
    assert f"--continue {path}" in capsys.readouterr().out and json.loads(path.read_text())["partial"] is False


def test_one_cases_cost_is_said_beside_the_sets_oldest_day(capsys):
    newest = max(CASES, key=lambda c: c.opened)
    assert newest.opened > min(c.opened for c in CASES)
    assert jr.run(args(go=False, case=newest.name), {}, never) == 0
    assert f"opened {min(c.opened for c in CASES)}" in capsys.readouterr().out


def test_case_ones_places_leave_out_the_other_fault_of_its_change():
    """The review of #7342 raised a second fault, that the design says the press never waits for the kept rows when it
    does: its sentence (4478-4479) and the wait itself are no place of the listed defect."""
    [one] = [c for c in CASES if c.name == "01-queue-press"]
    for place in (["docs/design/4.5-ui.md", 4478, 4479], ["src/shiftlead/ui/app.py", 2502, 2506]):
        assert not jr.names({"places": [place]}, one.defect), place
    assert jr.names({"places": [["src/shiftlead/ui/app.py", 2510, 2511]]}, one.defect)


# --- the stage's end ------------------------------------------------------------------------------------------------


def test_the_stub_takes_a_review_stages_end_as_the_home_does(tmp_path):
    import asyncio

    from sessionorc.agent_common import RpcError

    agent = _load("judge_agent")
    end = agent.stage_stub(tmp_path)

    class S:
        id, lane = "s1", ["TD-1"]

    class Self:
        _find = lambda self, _id: S  # noqa: E731
        _is_self = lambda self, s, caller: caller == "s1"  # noqa: E731

    def call(**kw):
        return asyncio.run(end(Self(), id="s1", caller="s1", **kw))

    for kw in (
        {"outcome": "work-pushed", "reason": "r"},
        {"outcome": "changes-wanted", "findings": 1, "blocking": 1},
        {"outcome": "changes-wanted", "reason": "r", "findings": 1, "blocking": 0},
        {"outcome": "ship", "findings": 1, "blocking": 1},
        {"outcome": "other"},
    ):
        with pytest.raises(RpcError):
            call(**kw)
    with pytest.raises(RpcError):
        asyncio.run(end(Self(), id="s1", caller="someone", outcome="ship"))
    assert call(outcome="ship", findings=2)["outcome"] == "ship"
    assert json.loads((tmp_path / "s1.json").read_text()) == {"outcome": "ship", "findings": 2, "blocking": 0}
    with pytest.raises(RpcError, match="taken"):
        call(outcome="ship")


# --- the sheet and the comparison -----------------------------------------------------------------------------------

ORIGINS = ["escaped"] * 7 + ["caught"] * 7 + ["planted"] * 6


def made(path: Path, model: str, stops: dict[int, int], alarms: int = 0, **over) -> Path:
    """A record: `stops[i]` of defect case i's three attempts stop it; `alarms` clean attempts send back."""
    attempts = []
    for i, origin in enumerate(ORIGINS):
        for n in (1, 2, 3):
            hit = n <= stops.get(i, 0)
            attempts.append(attempt_row(f"d{i:02}", n, origin, hit, hit))
    for k in range(24):
        attempts.append(attempt_row(f"z{k // 3}", k % 3 + 1, "clean", k < alarms, False))
    doc = {"model": model, "brief": "b", "set": "s", "commit": "c", "version": "1", "attempts": attempts, **over}
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def attempt_row(name, n, origin, sent_back, hit):
    found = [finding("blocking", ("a.py", 11, 11))] if sent_back else []
    return {
        "case": name,
        "attempt": n,
        "origin": origin,
        "verdict": "changes-wanted" if sent_back else "ship",
        "findings": found,
        "script": {"stops": hit, "notices": hit, "false_alarm": sent_back and origin == "clean", "other": 0},
        "minutes": 1,
    }


def read(*paths: Path, sheet="s1", real: tuple[str, ...] = (), names=True) -> list[dict]:
    """The records with a reading that agrees with the script, `real` the clean cases found faulty."""
    for p in paths:
        doc = json.loads(p.read_text())
        for a in doc["attempts"]:
            if not jc.asks(a):
                continue
            got = {"reader": "r-1", "with": sorted(x.name for x in paths)}
            if a["origin"] == "clean":
                got["real"] = a["case"] in real
            else:
                got["names"] = 1 if names and a["script"]["stops"] else None
            a.setdefault("reading", {})[sheet] = got
        p.write_text(json.dumps(doc))
    return [jc.load(p) for p in paths]


BASE = {i: 1 for i in range(20)}


def pair(tmp_path, stops, alarms=0, base_alarms=0, **kw):
    a = made(tmp_path / "a.json", "claude-sonnet-5-5", BASE, base_alarms)
    b = made(tmp_path / "b.json", kw.pop("model", "claude-opus-5-6"), stops, alarms)
    return read(a, b, **kw)


MORE = {i: 2 for i in range(20)}


def test_a_clear_difference_is_believed_and_takes_the_stage(tmp_path):
    got = jc.compare(*pair(tmp_path, MORE))
    assert got.script.believed == got.reading.believed == 1 and got.takes and not got.ask
    assert "claude-opus-5-6 takes the Review stage." in got.lines


def test_under_ten_points_is_not_believed(tmp_path):
    got = jc.compare(*pair(tmp_path, {**BASE, 0: 2, 7: 2, 14: 2}))
    assert got.script.mean == pytest.approx(0.05) and got.script.believed == 0 and not got.takes and not got.ask


def test_an_interval_that_holds_nought_is_not_believed(tmp_path):
    got = jc.compare(*pair(tmp_path, {**BASE, **{i: 3 for i in (0, 7, 14, 1)}, **{i: 0 for i in (2, 8)}}))
    assert got.script.mean >= 0.1 and got.script.low < 0 and got.script.believed == 0


def test_a_difference_one_origin_carries_alone_is_not_believed(tmp_path):
    planted = {i: 0 if i < 14 else 3 for i in range(20)}
    d = jc.compare(*pair(tmp_path, planted))
    assert not d.script.steady and d.script.believed == 0


@pytest.mark.parametrize(
    "out,extra,takes", [(0, 4, True), (0, 5, False), (1, 3, True), (1, 4, False), (2, 3, True), (2, 4, False)]
)
def test_the_false_alarms_allowed_by_the_cases_left_out(tmp_path, out, extra, takes):
    a = made(tmp_path / "a.json", "claude-sonnet-5-5", BASE, 6)
    b = made(tmp_path / "b.json", "claude-opus-5-6", MORE, 6 + extra)
    faulty = ("z0", "z1")[:out]  # alarms in both, so leaving them out takes the same from each
    got = jc.compare(*read(a, b, real=faulty))
    assert got.alarms == (6 - 3 * out, 6 + extra - 3 * out) and got.takes is takes
    assert bool(got.ask) is not takes


def test_three_clean_cases_left_out_asks_the_person(tmp_path):
    a = made(tmp_path / "a.json", "claude-sonnet-5-5", BASE, 9)
    b = made(tmp_path / "b.json", "claude-opus-5-6", MORE, 9)
    got = jc.compare(*read(a, b, real=("z0", "z1", "z2")))
    assert got.left_out == 3 and "3 of the clean cases" in got.ask and not got.takes


def test_one_match_alone_and_a_dead_run_ask(tmp_path):
    got = jc.compare(*pair(tmp_path, MORE, names=False))
    assert "one match alone" in got.ask
    a, b = pair(tmp_path, MORE)
    for x in b["attempts"][-9:]:
        x["verdict"] = None
    assert "decides nothing" in jc.compare(a, b).ask


def test_fable_never_takes_the_stage(tmp_path):
    got = jc.compare(*pair(tmp_path, MORE, model="claude-fable-5-2"))
    assert not got.takes and "never takes" in got.ask


def test_what_does_not_compare(tmp_path):
    a = made(tmp_path / "a.json", "m1", BASE)
    for over, why in (
        ({"set": "other"}, "two never compare"),
        ({"brief": "b2", "model": "m2"}, "never in both"),
        ({"model": "m1"}, "never in both or neither"),
        ({"brief": "b2", "commit": "c2", "model": "m1"}, "from one commit"),
    ):
        b = made(tmp_path / "b.json", over.pop("model", "m2"), MORE, **over)
        with pytest.raises(jc.Refused, match=why):
            jc.compare(*read(a, b))
    b = made(tmp_path / "b.json", "m1", MORE, brief="b2")
    got = jc.compare(*read(a, b, sheet="s2"))
    assert not got.takes and "no model changes" in got.lines[-1]
    with pytest.raises(jc.Refused, match="no reading"):
        jc.compare(jc.load(made(tmp_path / "c.json", "m1", BASE)), jc.load(made(tmp_path / "d.json", "m2", BASE)))


def test_the_sheet_names_no_model_run_or_match_and_is_read_once(tmp_path, monkeypatch):
    records = tmp_path / "records"
    records.mkdir()
    a = made(records / "2026-12-30-p-claude-sonnet-5-5.json", "claude-sonnet-5-5", {0: 1}, 1)
    b = made(records / "2026-12-30-p-claude-opus-5-6.json", "claude-opus-5-6", {0: 2}, 0)
    cases = {f"d{i:02}": case(f"d{i:02}", o) for i, o in enumerate(ORIGINS)}
    cases |= {f"z{k}": case(f"z{k}", "clean", None) for k in range(8)}
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path / "scratch"))
    path = jc.write_sheet([jc.load(a), jc.load(b)], cases)
    assert path.parent == tmp_path / "scratch" / "reviewer-sheets" and not path.is_relative_to(ROOT)
    text = path.read_text()
    for word in ("claude", "sonnet", "opus", "2026-12-30", "stops", "script"):
        assert word not in text.lower().split("## ", 1)[1] and word not in path.name
    assert jc.write_sheet([jc.load(b), jc.load(a)], cases) == path and path.read_text().count("Mark:") >= 121
    before = a.read_text(), b.read_text()
    ids = jc.marks(text)
    assert len(ids) == 121  # 60 defect attempts a record, and the one clean case sent back

    def filled(skip=()):
        out, lid = [], ""
        for line in text.splitlines():
            if line.startswith("## "):
                lid = line[3:]
            if line.startswith("Mark:") and lid not in skip:
                section = text.split(f"## {lid}", 1)[1].split("\n## ", 1)[0]
                line = "Mark: no" if "A clean case" in section else "Mark: none"
            out.append(line)
        path.write_text("\n".join(out))

    filled(skip=[next(iter(ids))])
    with pytest.raises(jc.Refused, match="its mark is"):
        jc.read_sheet(path, "claude-fable-5-2", records)
    assert (a.read_text(), b.read_text()) == before
    filled()
    jc.read_sheet(path, "claude-fable-5-2", records)
    got = jc.load(a)["attempts"][0]["reading"][path.stem]
    assert got["reader"] == "claude-fable-5-2" and got["with"] == sorted([a.name, b.name])
    with pytest.raises(jc.Refused, match="has been read"):
        jc.read_sheet(path, "claude-fable-5-2", records)
    # a second sheet keeps both readings
    again = jc.write_sheet([jc.load(a)], cases)
    text, path = again.read_text(), again
    filled()
    jc.read_sheet(again, "claude-opus-5-6", records)
    assert len(jc.load(a)["attempts"][0]["reading"]) == 2


def test_the_row_takes_the_first_reading(tmp_path):
    a = made(tmp_path / "a.json", "m-1", {0: 3})
    record = jc.load(a)
    record.update(date="2026-12-30", profile="p", tool="t")
    record["row"] = jr.row(record, 1)
    assert "| 3/60 | 3/60 | — | — | escaped 3, caught 0, planted 0 | 0/24 | 0 | — | 1 |" in record["row"]
    table = tmp_path / "t.md"
    table.write_text(jr.HEAD + "\n" + record["row"] + "\n")
    read(a)
    record.update({k: v for k, v in jc.load(a).items() if k == "attempts"})
    jr.fill_reading(table, record)
    assert "| 3/60 | 3/60 | 3/60 | 3/60 |" in table.read_text()


# --- Claude Code's tool home ----------------------------------------------------------------------------------------


def signed_in(tmp_path: Path, hours: float = 8) -> Path:
    home = tmp_path / "login"
    (home / "projects" / "old").mkdir(parents=True)
    signin = {"accessToken": "A-TOKEN", "refreshToken": "R-TOKEN", "expiresAt": (time.time() + hours * 3600) * 1000}
    (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": signin}))
    account = {"oauthAccount": {"a": 1}, "hasCompletedOnboarding": True, "projects": {"/x": {"word": "PROJECT"}}}
    (home / ".claude.json").write_text(json.dumps(account))
    (home / "settings.json").write_text('{"theme": "dark"}')
    for name in ("history.jsonl", "projects/old/c.jsonl", "some-store-nobody-knows"):
        (home / name).write_text("EARLIER")
    return home


def test_a_new_tool_home_holds_three_files_and_no_refresh_token(tmp_path):
    home = signed_in(tmp_path)
    before = sorted(p.name for p in home.rglob("*"))
    env = attempt.home(home, home / ".claude.json", tmp_path / "new")
    new = tmp_path / "new"
    assert sorted(p.name for p in new.iterdir()) == [".claude.json", ".credentials.json", "settings.json"]
    assert new.stat().st_mode & 0o777 == 0o700 and env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    text = "".join(p.read_text() for p in new.iterdir())
    assert "A-TOKEN" in text and all(w not in text for w in ("R-TOKEN", "refreshToken", "PROJECT", "EARLIER"))
    assert sorted(p.name for p in home.rglob("*")) == before


def test_a_short_or_absent_sign_in_makes_nothing(tmp_path):
    home = signed_in(tmp_path, hours=0.5)
    with pytest.raises(adapters.SigninShort) as e:
        attempt.home(home, home / ".claude.json", tmp_path / "new")
    assert e.value.expires > time.time() and not (tmp_path / "new").exists()
    (home / ".credentials.json").write_text("{}")
    with pytest.raises(ValueError, match="no sign-in"):
        attempt.home(home, home / ".claude.json", tmp_path / "new")


def turn(**over) -> str:
    return json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "words"}]}, **over})


@pytest.mark.parametrize(
    "error,lost", [("authentication_failed", True), ("server_error", True), ("max_output_tokens", False), (None, False)]
)
def test_a_turn_the_service_ended_is_told_from_the_sessions_own(tmp_path, error, lost):
    f = tmp_path / "c.jsonl"
    f.write_text(turn() + "\n" + turn(isApiErrorMessage=bool(error), error=error) + "\n")
    assert bool(attempt.lost(f)) is lost
    f.write_text(turn(isApiErrorMessage=True, error="server_error") + "\n" + turn() + "\n")
    assert attempt.lost(f) is None  # a later turn went through


def test_the_calls_of_a_conversation_and_its_subagents(tmp_path):
    def use(name, **given):
        return turn(message={"content": [{"type": "tool_use", "name": name, "input": given}]})

    f = tmp_path / "c.jsonl"
    f.write_text("\n".join([use("Bash", command="a\nb"), use("Write", file_path="/x", content="c")]) + "\nnot json\n")
    (tmp_path / "c" / "subagents").mkdir(parents=True)
    (tmp_path / "c" / "subagents" / "agent-1.jsonl").write_text(
        "\n".join([use("WebFetch", url="u"), use("mcp__x__y", q="q"), use("Read", file_path="/r")])
    )
    got = [(c.kind, c.text) for c in attempt.calls(f)]
    assert got == [("run", "a\nb"), ("write", "/x\nc"), ("web", "u"), ("connector", "q"), ("other", "/r")]


def test_the_claude_adapter_gives_all_five_members():
    adapters.load_all()
    ad = adapters.get("claude-code")
    assert all(getattr(ad, m) for m in adapters.ATTEMPT_MEMBERS)
    assert ad.attempt_hosts == ("api.anthropic.com",)
    assert dataclasses.is_dataclass(adapters.AttemptCall)


@pytest.mark.parametrize("keep", [False, True])
def test_no_sign_in_is_left_once_an_attempt_ends(tmp_path, monkeypatch, keep):
    a = attempt_(dir=tmp_path / "a")
    (a.dir / "tool" / "projects").mkdir(parents=True)
    (a.dir / "tool" / ".credentials.json").write_text("A-TOKEN")
    conversation = a.dir / "tool" / "projects" / "c.jsonl"
    conversation.write_text("said\n")
    fences = jr.Fences.__new__(jr.Fences)
    fences.live, fences.keep, fences.making = {}, keep, {}
    monkeypatch.setattr(fences, "transcript", lambda _a: conversation)
    fences.finish(a)
    assert not (a.dir / "tool").exists()
    assert a.dir.exists() is keep
    if keep:
        assert (a.dir / "conversation.jsonl").read_text() == "said\n"


def test_a_checkout_with_no_default_branch_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(jr, "counts_problem", lambda _c: None)

    def none(_checkout):
        raise jr.js.ScoreError("git merge-base exited 128")

    monkeypatch.setattr(jr, "default_commit", none)
    assert jr.run(args(), {}, never) == 2
    assert "default branch" in capsys.readouterr().err
