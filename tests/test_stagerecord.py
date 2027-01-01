"""The stage record on `shiftlead/state` and a move to the person (design §4.9c, §4.4, TD-2048), on a scratch repo,
its bare origin and the fake forge: a record survives a restart and reads from a second clone, the branch's writes
touch no checkout, a refused push is the flow's reason, and a move to the person lands one pull request holding the
gate, the Ask, the lifting Answers and the covering decide item, which a crash does not write twice."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
import threading
from pathlib import Path

import pytest
from _v3board import write_board

from sessionorc import board, gatesweep, ledgerboard
from sessionorc import ledger as ledger_mod
from shiftlead import stagerecord
from shiftlead.stage_acts import Reading, choose
from shiftlead.stagerecord import (
    NOT_YET_ANSWER,
    OTHER_ANSWER,
    StageStore,
    StateError,
    StateMoved,
    StateRefused,
    ask_words,
    flow_version,
    new_record,
)

BOARD = (
    "# User attention\n\nFormat: `- [ ] …`\n\nPeople: paul\n\n## Needs the user\n\n- [ ] 2026-09-21 (n/a) — filler.\n"
)
ENTRY = """## TD-{n}: A window to keep

**Priority:** Low
**Added:** 2026-11-01
**Owner:** grinder
**Status:** Open
{blocked}
**Why:** a test's.
"""
ANSWERS = {"Try again — a session builds it again": "build", "Back to design — a session designs it again": "design"}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, forge) -> Path:
    root = tmp_path / "repo"
    (root / "docs" / "ledger").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 2\n")
    (root / "docs" / "ledger" / "TD-190.md").write_text(ENTRY.format(n=190, blocked=""))
    (root / "docs" / "ledger" / "TD-191.md").write_text(ENTRY.format(n=191, blocked=""))
    (root / "docs" / "ledger" / "TD-192.md").write_text(ENTRY.format(n=192, blocked="**Blocked by:** TD-191\n"))
    write_board(root, BOARD)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    return root


def _clone(repo: Path, to: Path) -> Path:
    """A second clone of the repo's origin, for another writer or another checkout."""
    subprocess.run(["git", "clone", "-q", git(repo, "remote", "get-url", "origin"), str(to)], check=True)
    git(to, "config", "user.email", "t@example.com")
    git(to, "config", "user.name", "t")
    return to


def _push_from(other: Path, path: str, text: str) -> str:
    """A writer outside the home: `path` set to `text` on origin's state branch from the clone `other`, by plain git."""
    git(other, "fetch", "-q", "origin", stagerecord.BRANCH)
    git(other, "checkout", "-q", "-B", "racer", "FETCH_HEAD")
    (other / path).parent.mkdir(parents=True, exist_ok=True)
    (other / path).write_text(text)
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "another writer")
    git(other, "push", "-q", "origin", f"HEAD:{stagerecord.REF}")
    return git(other, "rev-parse", "HEAD")


def _on_main(root: Path, tid: str) -> str:
    git(root, "fetch", "-q", "origin")
    return git(root, "show", f"origin/main:docs/ledger/{tid}.md")


def _items(root: Path) -> list[ledgerboard.BoardItem]:
    git(root, "fetch", "-q", "origin")
    b = ledgerboard.load_board(board.BOARD.as_posix(), *ledger_mod.git_io(root, "origin/main", under="docs"))
    return [it for it in b.items if it.kind == "decide"]


def _asked(store: StageStore, tid: str = "TD-190") -> dict:
    store.ensure_branch()
    store.put_entry(new_record(tid, "build-review", "build", holder="s1"), "entered")
    ask = ask_words("build", "not-needed")
    return store.record_intent(
        tid, "paul", ask, "The fix landed with TD-1900. Nothing is left.", ANSWERS, blocked={"stage": "build"}
    )


def test_a_record_is_read_back_after_a_restart_and_from_another_clone(repo, tmp_path):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-190", "build-review", "build", holder="s1"), "entered")
    assert StageStore(repo).entry("TD-190")["holder"] == "s1"  # a new store is a restarted home: nothing was cached
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", git(repo, "remote", "get-url", "origin"), str(other)], check=True)
    assert StageStore(other).entries()["TD-190"]["stage"] == "build"


def test_a_write_is_one_commit_and_touches_no_checkout(repo):
    head, status = git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain")
    store = StageStore(repo)
    first = store.ensure_branch()
    second = store.put_entry(new_record("TD-190", "f", "build"), "entered")
    assert git(repo, "rev-parse", f"{second}^") == first
    assert store.put_entry(store.entry("TD-190"), "unchanged") == second  # no change, no commit
    assert (git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain")) == (head, status)
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"


def test_jobs_are_kept_by_key_apart_from_entries(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_job({"id": "board-9099da3b", "seat": "board-answers", "waits": None}, "offered")
    store.put_job({"id": "pr-4490", "seat": "unheld-pull-requests", "waits": "person"}, "to the person")
    assert store.job("board-9099da3b")["seat"] == "board-answers"
    assert set(store.jobs()) == {"board-9099da3b", "pr-4490"}
    assert store.entries() == {} and store.job("pr-1") is None
    store.put_job({"id": "pr-4490", "seat": "unheld-pull-requests", "waits": None}, "a new job")  # over the old one
    assert store.job("pr-4490")["waits"] is None
    store.write({"jobs/notes.json": "{}\n"}, "a stray file")
    assert set(store.jobs()) == {"board-9099da3b", "pr-4490"}
    for bad in ("TD-7", "board-XYZ", "pr-0", "../pr-1"):
        with pytest.raises(ValueError):
            store.put_job({"id": bad, "waits": None}, "x")
    with pytest.raises(ValueError):
        store.put_job({"id": "pr-3", "waits": "parts?"}, "x")


def test_audits_and_the_last_good_flow_are_kept_apart(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_audit("ao-grind", "docs", {"holder": "s2"})
    store.put_flow("ao-grind", "format: 3\n")
    assert store.audit("ao-grind", "docs") == {"holder": "s2"}
    assert store.flow("ao-grind") == "format: 3\n"
    assert store.entries() == {}
    store.put_audit("core", "tests", {"filing": 7})
    assert store.audits() == {("ao-grind", "docs"): {"holder": "s2"}, ("core", "tests"): {"filing": 7}}  # TD-3038
    with pytest.raises(ValueError):
        store.put_flow("../main", "x")


def test_a_push_the_forge_refuses_is_the_flows_reason(repo, monkeypatch):
    store = StageStore(repo)
    real = store._git

    def refused(*args, **kw):
        if args[0] == "push":
            return subprocess.CompletedProcess(args, 1, "", "remote: error: GH013: a rule forbids this branch\n")
        return real(*args, **kw)

    monkeypatch.setattr(store, "_git", refused)
    with pytest.raises(StateRefused) as e:
        store.ensure_branch()
    assert "a rule forbids this branch" in e.value.reason
    assert store.tip() is None


@pytest.mark.usefixtures("git_colour")
def test_a_push_origins_hook_refuses_reads_the_forges_line_whatever_the_colour_setting(repo):
    """TD-2788: the refusal is read from the push's own output, which a `color.ui = always` would colour: the
    `remote: error:` line is the reason, never the bare *pre-receive hook declined*."""
    hook = Path(git(repo, "remote", "get-url", "origin")) / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'error: GH006: Protected branch update failed.' >&2\nexit 1\n")
    hook.chmod(0o755)
    store = StageStore(repo)
    with pytest.raises(StateRefused) as e:
        store.ensure_branch()
    assert e.value.reason == "GH006: Protected branch update failed."


def test_a_push_that_lost_the_race_writes_nothing_and_raises_moved(repo, tmp_path):
    store = StageStore(repo)
    store.ensure_branch()
    real, raced = store._git, []

    def beaten(*args, **kw):
        if args[0] == "push" and not raced:
            raced.append(1)
            _push_from(_clone(repo, tmp_path / "racer"), "audits/t/a.json", '{"n": 1}\n')
        return real(*args, **kw)

    store._git = beaten
    with pytest.raises(StateMoved):
        store.put_entry(new_record("TD-190", "f", "build"), "entered")
    store._git = real
    assert raced and store.audit("t", "a") == {"n": 1} and store.entry("TD-190") is None  # one push, never retried


def test_the_ask_is_the_fallbacks_sentence_alone():
    assert ask_words("build", "not-needed") == "Build ended as not needed, what next?"


@pytest.mark.parametrize("stage", ["build", "protected-read", "src/x.py", "one two three four five six"])
def test_the_ask_passes_the_sentence_rule_whatever_the_stage(stage):
    ask = ask_words(stage, "not-needed")
    assert ledgerboard.person_text_problems(ask, question=True) == []
    assert ledgerboard.sentence_problems(ask, question=True, max_words=ledgerboard.SENTENCE_WORDS) == []
    assert "`" not in ask and "/" not in ask and "_" not in ask


def test_a_move_to_the_person_is_one_pull_request_with_the_gate_and_its_item(repo):
    store = StageStore(repo)
    _asked(store)
    assert store.intents() == ["TD-190"] and "decision" not in _on_main(repo, "TD-190")
    before = git(repo, "rev-parse", "origin/main")
    got = store.land_intent("TD-190")
    entry = _on_main(repo, "TD-190")
    assert git(repo, "rev-parse", "origin/main~1") == before  # one squash
    assert "**Blocked by:** decision (paul)" in entry and "**Ask:** Build ended as not needed" in entry
    assert OTHER_ANSWER in entry and "**Lifts:** Try again | Back to design | Something else: <what>" in entry
    item = next(it for it in _items(repo) if it.context.startswith("TD-190 decision (paul)"))
    assert got["id"] == item.id and item.lifts == ["Try again", "Back to design", "Something else: <what>"]
    record = store.entry("TD-190")
    assert record["waits"] == "person" and record["intent"] is None
    assert record["answers"]["Back to design"] == "design" and record["blocked"] == {"stage": "build"}


def _tree(repo: Path, rev: str) -> dict[str, str]:
    """`docs/` of `rev`, path to text: what a merge verdict reads."""
    names = git(repo, "ls-tree", "-r", "--name-only", rev, "--", "docs").splitlines()
    return {p: git(repo, "show", f"{rev}:{p}") + "\n" for p in names}


def test_the_landed_question_passes_the_gates_coverage_and_tripwire(repo):
    store = StageStore(repo)
    _asked(store)
    store.land_intent("TD-190")
    git(repo, "fetch", "-q", "origin")
    old, new = _tree(repo, "origin/main~1"), _tree(repo, "origin/main")
    subject = git(repo, "log", "-1", "--format=%s", "origin/main")
    assert ledgerboard.tripwire(old, new, subject, "repo") == []
    refusals, _flags = ledgerboard.uncovered_decisions(old, new, [], "repo")
    assert refusals == []
    io = [ledger_mod.git_io(repo, rev, under="docs") for rev in ("origin/main~1", "origin/main")]
    before, after = (ledgerboard.load_board(board.BOARD.as_posix(), *x) for x in io)
    assert [p for p in ledgerboard.board_problems(after, before) if not p[1].startswith("ℹ")] == []


def test_a_crash_after_the_merge_writes_nothing_twice(repo):
    store = StageStore(repo)
    record = _asked(store)
    got = store.land_intent("TD-190")
    store.put_entry({**store.entry("TD-190"), "intent": record["intent"], "waits": None}, "as if it crashed")
    head = git(repo, "rev-parse", "origin/main")
    again = store.land_intent("TD-190")
    assert again["already"] and got["id"]
    git(repo, "fetch", "-q", "origin")
    assert git(repo, "rev-parse", "origin/main") == head
    assert store.entry("TD-190")["waits"] == "person" and store.intents() == []


def test_a_crash_then_the_persons_answer_is_not_asked_again(repo):
    store = StageStore(repo)
    record = _asked(store)
    got = store.land_intent("TD-190")
    store.put_entry({**store.entry("TD-190"), "intent": record["intent"], "waits": None}, "as if it crashed")
    board.write_back(repo, None, "", "decide", key=got["key"], answer="Try again")
    git(repo, "fetch", "-q", "origin")
    head = git(repo, "rev-parse", "origin/main")
    assert store.land_intent("TD-190") == {"already": True}
    git(repo, "fetch", "-q", "origin")
    assert git(repo, "rev-parse", "origin/main") == head and store.entry("TD-190")["waits"] == "person"


def test_a_second_question_after_an_answer_is_asked(repo):
    store = StageStore(repo)
    _asked(store)
    first = store.land_intent("TD-190")
    board.write_back(repo, None, "", "decide", key=first["key"], answer="Try again")
    store.record_intent("TD-190", "paul", "Build ended as other. What next?", "A reason.", ANSWERS)
    second = store.land_intent("TD-190")
    assert second["id"] != first["id"] and "**Blocked by:** decision (paul)" in _on_main(repo, "TD-190")


def test_the_gate_joins_what_the_entry_is_already_blocked_by(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-192", "f", "build"), "entered")
    store.record_intent("TD-192", "paul", "Build ended as other. What next?", "A reason.", ANSWERS)
    store.land_intent("TD-192")
    assert "**Blocked by:** TD-191, decision (paul)" in _on_main(repo, "TD-192")
    assert any(it.context.startswith("TD-192 decision (paul)") for it in _items(repo))


def test_an_entry_already_waiting_on_a_decision_is_refused_and_keeps_its_intent(repo):
    (repo / "docs/ledger/TD-190.md").write_text(
        ENTRY.format(n=190, blocked="**Blocked by:** decision (paul)\n") + "\n**Ask:** Another question?\n"
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "gated")
    git(repo, "push", "-q", "origin", "main")
    store = StageStore(repo)
    _asked(store)
    with pytest.raises(board.QuestionRefused, match="asked once at a time"):
        store.land_intent("TD-190")
    assert store.intents() == ["TD-190"]


def _ask(repo: Path) -> dict:
    answers = ["Try again — a session builds it again", "Back to design — a session designs it again"]
    return board.ask_on_entry(
        repo, "TD-190", "paul", "What next?", "A reason.", answers, ["Try again", "Back to design"], nonce="n1"
    )


@pytest.mark.parametrize(
    "standing",
    ["decision (bob) — which of the two?", "decision (designer)", "hold"],
    ids=["old-form", "retired-role", "retired-hold"],
)
def test_an_entry_held_in_an_old_form_is_refused_with_nothing_written(repo, standing):
    """TD-2110: a second person is never added beside a hold written the old way."""
    (repo / "docs/ledger/TD-190.md").write_text(ENTRY.format(n=190, blocked=f"**Blocked by:** {standing}\n"))
    git(repo, "commit", "-aqm", "held")
    git(repo, "push", "-q", "origin", "main")
    head = git(repo, "rev-parse", "origin/main")
    with pytest.raises(board.QuestionRefused, match="already holds a decision"):
        _ask(repo)
    git(repo, "fetch", "-q", "origin")
    assert git(repo, "rev-parse", "origin/main") == head  # the ledger and the board as they were


def test_a_landed_question_is_the_shared_writers_bytes_and_passes_its_verdict(repo):
    """TD-2110: the entry lands as `ask_gate()` writes it, and the pull request carries the merge verdict."""
    before = _on_main(repo, "TD-190") + "\n"
    got = _ask(repo)
    entry = _on_main(repo, "TD-190") + "\n"
    today = entry.rstrip("\n").rpartition("\n")[2].removeprefix("- ").partition(":")[0]
    answers = ["Try again — a session builds it again", "Back to design — a session designs it again"]
    want = ledgerboard.ask_gate(
        before, "paul", "What next?", "A reason.", answers, ["Try again", "Back to design"], "n1", today
    )
    assert entry == want
    old, new = _tree(repo, "origin/main~1"), _tree(repo, "origin/main")
    files = git(repo, "diff", "--name-only", "origin/main~1", "origin/main").splitlines()
    subject = git(repo, "log", "-1", "--format=%s", "origin/main").rsplit(" (#", 1)[0]  # the forge's own suffix
    verdict = ledgerboard.ask_pr_verdict(old, new, files, subject, 1, today, today, "origin")
    assert got["id"] and verdict["review"] == [] and verdict["carve_out"]


def _raises(exc: type[Exception]):
    def refuse(*_a, **_kw):
        raise exc("refused here")

    return refuse


@pytest.mark.parametrize(
    "where",
    [
        (ledgerboard.__name__, "ask_gate"),  # the shared entry writer's own refusal
        (ledgerboard.board.__name__, "plan_add"),  # the `_plan` road
        (ledgerboard.__name__, "edit_entry"),  # beneath the entry writer
    ],
)
def test_the_writer_refusing_the_question_is_a_question_refused(repo, monkeypatch, where):
    """TD-3029: the ledger's or the board's own writer refusing the text is the resting kind, by either road."""
    import importlib

    monkeypatch.setattr(importlib.import_module(where[0]), where[1], _raises(ledgerboard.Refused))
    with pytest.raises(board.QuestionRefused, match="refused here"):
        _ask(repo)


def test_a_sweep_that_would_file_two_items_is_a_question_refused(repo, monkeypatch):
    item = {"kind": "decide", "text": "?"}
    monkeypatch.setattr(ledgerboard, "sweep", lambda *_a, **_kw: {"to_file": {"x": [item, item]}})
    with pytest.raises(board.QuestionRefused, match="would file 2 items"):
        _ask(repo)


def _plain(fn, match: str | None) -> None:
    with pytest.raises(board.Refused, match=match) as e:
        fn()
    assert not isinstance(e.value, board.QuestionRefused)


def test_a_failed_write_of_the_board_is_a_plain_refusal(repo, monkeypatch):
    monkeypatch.setattr(board.lb_board, "apply", _raises(OSError))
    _plain(lambda: _ask(repo), "could not be written")


def test_origin_out_of_reach_is_a_plain_refusal(repo, tmp_path):
    git(repo, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    _plain(lambda: _ask(repo), None)


def test_a_refused_push_is_a_plain_refusal(repo):
    hook = Path(git(repo, "remote", "get-url", "origin")) / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'error: no pushes today' >&2\nexit 1\n")
    hook.chmod(0o755)
    _plain(lambda: _ask(repo), None)


def test_an_archived_entry_clears_the_intent(repo):
    store = StageStore(repo)
    _asked(store)
    (repo / "docs/ledger/archive").mkdir()
    git(repo, "mv", "docs/ledger/TD-190.md", "docs/ledger/archive/TD-190.md")
    p = repo / "docs/ledger/archive/TD-190.md"
    p.write_text(p.read_text().replace("**Status:** Open", "**Status:** Resolved 2026-11-22"))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "archived")
    git(repo, "push", "-q", "origin", "main")
    assert store.land_intent("TD-190") == {"gone": True}
    assert store.entry("TD-190")["intent"] is None and store.entry("TD-190")["waits"] is None


def test_the_persons_press_lifts_the_gate_with_the_label_the_map_reads(repo):
    store = StageStore(repo)
    _asked(store)
    got = store.land_intent("TD-190")
    board.write_back(repo, None, "", "decide", key=got["key"], answer="Back to design")
    entry = _on_main(repo, "TD-190")
    assert "decision (paul)" not in entry.split("**Why:**")[0]
    assert 'answer "Back to design"' in entry
    assert store.entry("TD-190")["answers"]["Back to design"] == "design"


def test_the_person_s_own_words_fill_the_form_and_lift(repo):
    store = StageStore(repo)
    _asked(store)
    got = store.land_intent("TD-190")
    board.write_back(repo, None, "", "decide", key=got["key"], answer="Something else: split it in two")
    entry = _on_main(repo, "TD-190")
    assert "decision (paul)" not in entry.split("**Why:**")[0] and "split it in two" in entry


def test_only_the_stage_end_call_and_a_flows_save_read_the_store_so_far():
    src = Path(stagerecord.__file__).parent
    users = sorted(p.name for p in src.rglob("*.py") if p.name != "stagerecord.py" and "stagerecord" in p.read_text())
    assert users == [
        "flow_save.py",
        "homes.py",
        "homes_claims.py",
        "homes_files.py",
        "job_prs.py",
        "stage_audit_end.py",
        "stage_audit_measure.py",
        "stage_audit_pass.py",
        "stage_end.py",
        "stage_explain.py",
        "stage_explain_end.py",
        "stage_job.py",
        "stage_job_end.py",
        "stage_job_make.py",
        "stage_job_merge.py",
        "stage_job_pass.py",
        "stage_job_tick.py",
        "stage_make.py",
        "stage_merge.py",
        "stage_notices.py",
        "stage_pass.py",
        "stage_question.py",  # its rounds' words and the home's on an archive answer, never the store
        "stage_start.py",  # the head of *Something else*, never the store
        "stage_tick.py",
        "statebranch.py",  # names the store's module and reads nothing
        "team_show.py",
    ]  # stage_job takes only the job key's pattern, stage_job_make, stage_job_end and stage_job_merge write a job's
    # record, stage_job_pass and stage_job_tick read the seats' records, stage_audit_pass reads and writes an audit's
    # run record, stage_audit_measure writes a measure's states (TD-3040), stage_audit_end writes a run's end, and
    # team_show and job_prs (an open job's pull requests, TD-3150) only read; stage_explain and
    # stage_explain_end write the explainer's job records (TD-4167)


def test_the_home_archives_an_entry_in_one_pull_request_and_a_second_call_writes_nothing(repo):
    store = StageStore(repo)
    got = store.archive("TD-190", "the person's answer: Archive the entry")
    assert got["pr"]
    git(repo, "fetch", "-q", "origin")
    names = git(repo, "ls-tree", "-r", "--name-only", "origin/main", "docs/ledger").splitlines()
    assert "docs/ledger/archive/TD-190.md" in names and "docs/ledger/TD-190.md" not in names
    text = git(repo, "show", "origin/main:docs/ledger/archive/TD-190.md")
    assert "the person's answer: Archive the entry" in text
    head = git(repo, "rev-parse", "origin/main")
    assert store.archive("TD-190", "again") == {"gone": True}
    git(repo, "fetch", "-q", "origin")
    assert git(repo, "rev-parse", "origin/main") == head


def test_an_entry_another_is_blocked_by_can_be_archived_and_a_missing_one_is_gone(repo):
    store = StageStore(repo)
    assert store.archive("TD-999", "no such entry") == {"gone": True}
    assert store.archive("TD-191", "the person's answer")["pr"]


def _m(turns, figure, **kinds):
    return {"input": 0, "output": 0, **kinds, "turns": turns, "unweighed": 0, "figure": figure}


def test_a_runs_spend_is_the_reading_less_its_offers_apart_by_unit():
    before = {"opus": _m(2, {"≈$": 0.5}, input=10)}
    now = {"opus": _m(5, {"≈$": 0.5, "$": 0.3}, input=30)}  # it moved to a metered login on a later day
    assert stagerecord.spend_since(now, before) == {"opus": _m(3, {"≈$": 0.0, "$": 0.3}, input=20)}
    assert stagerecord.spend_since(now, {}) == now


@pytest.mark.parametrize(
    "now",
    [
        {"opus": _m(1, {"≈$": 0.5}, input=10)},  # fewer turns than at the offer
        {"opus": _m(5, {"$": 0.6}, input=30)},  # the offer's unit is gone: a day's unit changed after it
        {"sonnet": _m(5, {"≈$": 0.6}, input=30)},  # the offer's model is gone
        None,  # no reading
        {"opus": _m(5, {"≈$": "lots"}, input=30)},  # a value that is no number
    ],
)
def test_a_difference_below_zero_or_a_missing_model_or_unit_is_null(now):
    assert stagerecord.spend_since(now, {"opus": _m(2, {"≈$": 0.5}, input=10)}) is None


def test_a_forgotten_session_records_run_keeps_what_the_record_and_the_ledger_hold():
    record = {**new_record("TD-7", "f", "build", team="t"), "flow_hash": "h", "spent_before": {"s": {}}}
    run = stagerecord.run_of(record, "s@node", None, {"opus": _m(1, {"≈$": 0.1})}, ended="E")
    assert [k for k, v in run.items() if v is None] == [
        "model",
        "tool",
        "tool_version",
        "login",
        "login_moves",
        "started",
        "asks",
    ]
    assert (run["session"], run["team"], run["flow"], run["flow_hash"], run["ended"]) == ("s", "t", "f", "h", "E")
    assert run["models"] == {"opus": _m(1, {"≈$": 0.1})}


# -- a flow version (§4.9c *The flow's content hash*, TD-2158) ----------------------------------------------------


def test_a_flow_version_is_the_sha256_of_its_canonical_text():
    text, h = flow_version("name: f\n", [{"stage": "build", "text": "Make it — well."}])
    assert text == '{"briefs":[{"stage":"build","text":"Make it — well."}],"flow":"name: f\\n"}'
    assert h == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_flow_versions_differing_by_one_brief_or_the_flow_hash_apart():
    one = [{"stage": "build", "text": "a"}, {"stage": "review", "text": "b"}]
    base = flow_version("f", one)[1]
    assert flow_version("f", [one[0], {"stage": "review", "text": "b\n\nalso"}])[1] != base
    assert flow_version("g", one)[1] != base
    assert flow_version("f", list(reversed(one)))[1] != base, "the stages' order is part of the text"
    assert flow_version("f", [dict(b) for b in one])[1] == base


def test_a_version_is_named_by_its_hash_alone(tmp_path):
    with pytest.raises(ValueError, match="SHA-256"):
        StageStore.version_path("../x")


# -- the records are read once (§4.9c, TD-2585) -----------------------------------------------------------------------


def _counting(monkeypatch) -> list[list[str]]:
    """Every process the store starts, by its argv, from here on."""
    seen: list[list[str]] = []
    real = subprocess.run

    def run(argv, *a, **kw):
        seen.append(list(argv))
        return real(argv, *a, **kw)

    monkeypatch.setattr(stagerecord.subprocess, "run", run)
    return seen


def test_a_second_reading_of_an_unchanged_branch_starts_no_process_per_record(repo, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    for n in range(1, 13):
        record = new_record(f"TD-{n}", "build-review", "build")
        record["closed_at"] = "2026-11-30T10:00:00Z" if n > 6 else None
        store.put_entry(record, "entered")
    store.keep_closed([f"TD-{n}" for n in range(7, 13)], "closed")
    seen = _counting(monkeypatch)
    first = store.entries()
    assert set(first) == {f"TD-{n}" for n in range(1, 7)}
    cats = [a for a in seen if "cat-file" in a and "--batch" in a]
    assert len(cats) == 1 and not [a for a in seen if "show" in a]  # one process for the whole reading
    seen.clear()
    again = StageStore(repo)  # a new handle of the same checkout: the same store
    assert again.entries() == first
    assert seen == []  # the held tip, its tree and its contents: no process at all
    seen.clear()
    assert again.closed("TD-7")[0]["id"] == "TD-7"  # a copy's bytes are its record's: the store may hold them
    assert len([a for a in seen if "--batch" in a]) <= 1
    seen.clear()
    assert again.closed("TD-7")[0]["id"] == "TD-7" and not [a for a in seen if "--batch" in a]


def test_a_change_reads_only_the_contents_the_store_lacks_and_drops_the_gone(repo, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    for n in (1, 2, 3):
        store.put_entry(new_record(f"TD-{n}", "build-review", "build"), "entered")
    store.entries()
    record = store.entry("TD-2")
    record["stage"] = "review"
    store.put_entry(record, "moved")
    store.drop_entry("TD-3", "gone")
    seen = _counting(monkeypatch)
    got = store.entries()
    assert set(got) == {"TD-1", "TD-2"} and got["TD-2"]["stage"] == "review"
    assert len([a for a in seen if "--batch" in a]) == 1
    shared = store._shared
    assert set(shared.blobs) <= set(shared.tree.values())  # TD-3's old content and TD-2's old one are gone


def test_two_checkouts_of_one_origin_share_one_store_and_one_lock(repo, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", git(repo, "remote", "get-url", "origin"), str(other)], check=True)
    a, b = StageStore(repo), StageStore(other)
    assert a._shared is b._shared and a._shared.lock is b._shared.lock
    a.ensure_branch()
    a.put_entry(new_record("TD-5", "build-review", "build"), "entered")
    assert b.entry("TD-5")["stage"] == "build"
    lone = tmp_path / "lone"
    subprocess.run(["git", "init", "-q", str(lone)], check=True)
    assert StageStore(lone)._shared.lock is not a._shared.lock


def test_a_callers_change_to_a_record_reaches_no_other(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-8", "build-review", "build"), "entered")
    store.put_job({"id": "pr-7", "waits": None, "seen": {"a": 1}}, "a job")
    mine = store.entry("TD-8")
    mine["stage"] = "review"
    mine["counts"]["build"] = 9
    store.entries()["TD-8"]["history"].append("x")
    store.jobs()["pr-7"]["seen"]["a"] = 2
    store.job("pr-7")["seen"]["b"] = 3
    theirs = StageStore(repo).entry("TD-8")
    assert theirs["stage"] == "build" and theirs["counts"] == {} and theirs["history"] == []
    assert StageStore(repo).job("pr-7")["seen"] == {"a": 1}


def test_a_read_from_another_thread_is_answered_while_the_repos_lock_is_held(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-9", "build-review", "build"), "entered")
    got: dict[str, object] = {}

    def read() -> None:
        got["entry"] = StageStore(repo).entry("TD-9")
        got["entries"] = set(StageStore(repo).entries())

    with store.locked():
        t = threading.Thread(target=read)
        t.start()
        t.join(timeout=60)
        assert not t.is_alive()
    assert got["entry"]["id"] == "TD-9" and got["entries"] == {"TD-9"}


# -- a write is made only over the tip its act read (§4.9c, TD-2586) ------------------------------------------------


def _asks(seen: list[list[str]]) -> int:
    return len([a for a in seen if "ls-remote" in a and stagerecord.REF in a])


def test_a_pass_start_asks_origin_and_its_reads_after_ask_nothing(repo, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-1", "build-review", "build"), "entered")
    seen = _counting(monkeypatch)
    store.ask()
    store.entries(), store.jobs(), store.flow("t"), store.entry("TD-1"), store.audit("t", "a"), store.closed("TD-1")
    assert _asks(seen) == 1


def test_a_held_tip_over_two_minutes_old_is_asked_again_and_a_span_asks_at_most_once(repo, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-1", "build-review", "build"), "entered")
    seen = _counting(monkeypatch)
    store.entry("TD-1")
    assert _asks(seen) == 0  # the push made the held tip: fresh
    monkeypatch.setattr(stagerecord, "ASK_EVERY", 0.0)  # every held tip now over its age
    store.entry("TD-1"), store.entries()
    assert _asks(seen) == 2
    seen.clear()
    with store.locked():
        store.entry("TD-1"), store.entries()
        with store.locked():  # a nested span joins the outer one and never asks
            store.jobs()
            store.put_entry(new_record("TD-2", "build-review", "build"), "entered")
        store.entries()
    assert _asks(seen) == 1


def test_a_call_making_several_reads_sees_one_tip_though_a_push_lands_between_them(repo, tmp_path):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-1", "build-review", "build"), "entered")

    def push() -> None:
        StageStore(repo).put_entry(new_record("TD-2", "build-review", "build"), "entered")

    with store.reading():  # no lock: the other thread's write goes ahead
        assert store.entry("TD-1") is not None
        t = threading.Thread(target=push)
        t.start()
        t.join(timeout=60)
        assert not t.is_alive()
        assert set(store.entries()) == {"TD-1"}  # the reading's one tip
    assert set(store.entries()) == {"TD-1", "TD-2"}  # the home's own push is the held tip at once
    with store.locked():
        assert set(store.entries()) == {"TD-1", "TD-2"}
        _push_from(_clone(repo, tmp_path / "other"), "entries/TD-3.json", "{}\n")
        assert set(store.entries()) == {"TD-1", "TD-2"}  # a span's reads never ask


def test_a_read_in_a_checkout_that_lacks_the_held_commit_fetches_it(repo, tmp_path, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    other = _clone(repo, tmp_path / "other")
    sha = store.put_entry(new_record("TD-4", "build-review", "build"), "entered")
    assert subprocess.run(["git", "-C", str(other), "cat-file", "-e", sha], check=False).returncode != 0
    seen = _counting(monkeypatch)
    assert StageStore(other).entry("TD-4")["stage"] == "build"
    assert _asks(seen) == 0 and [a for a in seen if "fetch" in a]
    git(other, "cat-file", "-e", sha)


def test_a_record_another_writer_moved_since_the_acts_read_is_never_replaced(repo, tmp_path):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-1", "build-review", "build"), "entered")
    other = _clone(repo, tmp_path / "other")
    theirs = {**new_record("TD-1", "build-review", "review"), "holder": "s2"}
    with store.locked():
        mine = store.entry("TD-1")
        _push_from(other, "entries/TD-1.json", stagerecord.json.dumps(theirs, indent=1) + "\n")
        mine["holder"] = "s9"
        with pytest.raises(StateMoved) as e:
            store.put_entry(mine, "offered")
        assert isinstance(e.value, StateError)  # a failed write to a caller that knows no better
        with pytest.raises(StateMoved):  # the span keeps its pin and never asks: its writes stay moved
            store.put_job({"id": "pr-1", "waits": None}, "a job")
    got = store.entry("TD-1")  # the tip was dropped, so this read asks origin
    assert (got["stage"], got["holder"]) == ("review", "s2") and store.job("pr-1") is None


def test_a_record_this_process_moved_since_a_readings_read_is_never_replaced(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-1", "build-review", "build"), "entered")

    def offer() -> None:
        other = StageStore(repo)
        with other.locked():
            r = other.entry("TD-1")
            r["holder"] = "s2"
            other.put_entry(r, "offered")

    with store.reading():
        mine = store.entry("TD-1")
        t = threading.Thread(target=offer)
        t.start()
        t.join(timeout=60)
        mine["holder"] = "s9"
        with pytest.raises(StateMoved):
            store.put_entry(mine, "offered")
    assert store.entry("TD-1")["holder"] == "s2"


def test_a_push_that_timed_out_but_landed_is_read_as_landed(repo, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    real = store._git

    def slow(*args, **kw):
        got = real(*args, **kw)
        if args[0] == "push":
            raise StateError("git push did not finish in 60 s")
        return got

    monkeypatch.setattr(store, "_git", slow)
    with pytest.raises(StateError):
        store.put_entry(new_record("TD-6", "build-review", "build"), "entered")
    monkeypatch.setattr(store, "_git", real)
    assert store.entry("TD-6")["stage"] == "build"


def test_a_push_that_failed_another_way_drops_the_tip_and_the_next_read_asks(repo, monkeypatch):
    store = StageStore(repo)
    store.ensure_branch()
    real = store._git

    def down(*args, **kw):
        if args[0] == "push":
            return subprocess.CompletedProcess(args, 128, "", "fatal: the remote end hung up unexpectedly\n")
        return real(*args, **kw)

    monkeypatch.setattr(store, "_git", down)
    with pytest.raises(StateError) as e:
        store.put_entry(new_record("TD-6", "build-review", "build"), "entered")
    assert not isinstance(e.value, (StateMoved, StateRefused))
    seen = _counting(monkeypatch)
    assert store.entry("TD-6") is None and _asks(seen) == 1


def test_an_ask_of_origin_that_a_push_overtook_does_not_move_the_tip_back(repo, monkeypatch):
    store = StageStore(repo)
    old = store.ensure_branch()
    real, pushed = store._origin_tip, []

    def overtaken() -> str | None:
        got = real()  # origin's answer, then the home's own push lands before it is taken
        pushed.append(StageStore(repo).put_entry(new_record("TD-3", "build-review", "build"), "entered"))
        return got

    monkeypatch.setattr(store, "_origin_tip", overtaken)
    assert store.ask() == pushed[0] != old
    monkeypatch.setattr(store, "_origin_tip", real)
    assert store.tip() == pushed[0] and store.entry("TD-3") is not None


def test_put_flow_is_written_only_over_the_copy_its_choice_read(repo, tmp_path):
    """§4.9c: the copy the caller's choice read (`over`) is read again in the put's span, so a copy a Switch or another
    writer pushed since is never overwritten, whether the span's read sees it or the lease does."""
    store = StageStore(repo)
    store.ensure_branch()
    first = store.put_flow("t", "format: 3\n")
    assert store.put_flow("t", "format: 3\n", over=None) == first  # the copy already is it: no commit
    kept = store.flow("t")
    StageStore(repo).put_flow("t", "format: 3\n# switched\n")  # the home's own Switch, after the choice's read
    with pytest.raises(StateMoved):
        store.put_flow("t", "format: 3\n# mine\n", over=kept)
    assert store.flow("t") == "format: 3\n# switched\n"
    kept = store.flow("t")
    _push_from(_clone(repo, tmp_path / "other"), "flows/t.yml", "format: 3\n# theirs\n")
    with pytest.raises(StateMoved):  # the span reads the held tip, which lacks theirs: the lease is refused
        store.put_flow("t", "format: 3\n# mine\n", over=kept)
    assert store.flow("t") == "format: 3\n# theirs\n"
    store.put_flow("t", "format: 3\n# mine\n", over=store.flow("t"))
    assert store.flow("t") == "format: 3\n# mine\n"


# -- the question's parts (design §4.9c *What the item holds*, *The fallback*, TD-3412) -------------------------------

ROUNDS = [
    {"from": "review", "to": "build", "outcome": "changes-wanted", "by": "s2", "at": "2026-12-14T10:00:00Z"},
    {"from": "build", "to": "person", "outcome": "answer", "by": "paul", "at": "2026-12-15T10:00:00Z"},
    {"from": "review", "to": "build", "outcome": "changes-wanted", "by": "s3", "at": "2026-12-16T10:00:00Z"},
    {"from": "merge", "to": "build", "outcome": "refused", "by": "home", "at": "2026-12-17T10:00:00Z"},
]


def _item_of(repo: Path, tid: str = "TD-190") -> ledgerboard.BoardItem:
    return next(it for it in _items(repo) if (it.context or "").startswith(f"{tid} decision (paul)"))


def _with_rounds(store: StageStore, tid: str = "TD-190") -> dict:
    store.ensure_branch()
    record = new_record(tid, "build-review", "build", holder="s1")
    record.update(pr=12, history=list(ROUNDS))
    store.put_entry(record, "entered")
    return store.entry(tid)


def test_a_fallback_question_says_no_session_wrote_it_lists_its_rounds_and_ends_in_full(repo):
    store = StageStore(repo)
    record = _with_rounds(store)
    parts = store.fallback(record, "The session in Build ended it as not needed.", "The fix landed. Nothing is left.")
    store.record_intent(
        "TD-190", "paul", ask_words("build", "not-needed"), "The fix landed.", ANSWERS, base=record, parts=parts
    )
    store.land_intent("TD-190")
    item = _item_of(repo)
    raw = item.raw
    ctx = raw[raw.index("- **Context:**") :]
    assert ctx.startswith(f"- **Context:** {stagerecord.FALLBACK_OPENING} The session in Build ended it as not needed.")
    # the rounds since the person's last answer, each as stage and day with no line of its own; the link; In full last
    nested = [ln.strip() for ln in ctx.split("- **Question:**")[0].splitlines()[1:] if ln.strip()]
    assert nested == [
        "- Review, 16 December",
        "- Merge, 17 December",
        "- Pull request #12",
        "- **In full:** The fix landed. Nothing is left.",
    ]
    assert "**Recommended:** None: no session has weighed the answers." in raw
    assert item.default is None and "lift the gate" not in raw
    entry = _on_main(repo, "TD-190")
    assert "(default)" not in entry and "lift the gate" not in entry
    assert stagerecord.FALLBACK_OPENING in entry and "In full" not in entry and "- Review, 16 December" in entry


WEB = "https://github.com/o/r"


def _head_with(repo: Path, files: dict[str, str], base: str = "main") -> str:
    """A pull request's head holding `files`, on `base`; the checkout is left on main."""
    git(repo, "checkout", "-q", "-b", "pr-head", base)
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the pull request")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    return head


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(stagerecord.review, "repo_web", lambda _d: WEB)
    monkeypatch.setattr(stagerecord.review, "pr_url", lambda _d, n: f"{WEB}/pull/{n}")


@pytest.mark.parametrize("archived", [False, True])
def test_a_builds_question_links_its_designs_synopsis_at_the_pull_requests_head(repo, web, archived):
    # §4.9c *What the item holds*: the design's synopsis, which a build's head holds under its Part of's id
    entry = ENTRY.format(n=190, blocked="**Part of:** TD-189\n")
    where = "docs/ledger/archive/TD-190.md" if archived else "docs/ledger/TD-190.md"
    if archived:
        git(repo, "checkout", "-q", "-b", "archived")
        git(repo, "rm", "-q", "docs/ledger/TD-190.md")
        git(repo, "commit", "-q", "-m", "archive")
        git(repo, "checkout", "-q", "main")
    head = _head_with(
        repo, {where: entry, "docs/synopses/TD-189.md": "# TD-189: x\n"}, base="archived" if archived else "main"
    )
    store = StageStore(repo)
    record = _with_rounds(store)
    assert store.links(record, head) == [
        f"[Pull request #12]({WEB}/pull/12)",
        f"[Synopsis]({WEB}/blob/{head}/docs/synopses/TD-189.md)",
    ]
    parts = store.fallback(record, "The session in Build ended it as not needed.", head=head)
    store.record_intent("TD-190", "paul", ask_words("build", "not-needed"), "x", ANSWERS, base=record, parts=parts)
    store.land_intent("TD-190")
    raw = _item_of(repo).raw
    assert (
        f"[Pull request #12]({WEB}/pull/12)" in raw and f"[Synopsis]({WEB}/blob/{head}/docs/synopses/TD-189.md)" in raw
    )


def test_a_designs_question_links_its_own_synopsis_and_none_where_the_head_holds_none(repo, web):
    store = StageStore(repo)
    record = _with_rounds(store)
    own = _head_with(repo, {"docs/synopses/TD-190.md": "# TD-190: x\n"})
    assert store.links(record, own)[1:] == [f"[Synopsis]({WEB}/blob/{own}/docs/synopses/TD-190.md)"]
    git(repo, "branch", "-q", "-D", "pr-head")
    bare = _head_with(repo, {"docs/ledger/TD-190.md": ENTRY.format(n=190, blocked="**Part of:** TD-189\n")})
    assert store.links(record, bare) == [f"[Pull request #12]({WEB}/pull/12)"]  # no synopsis at the head
    assert store.links(record, None) == [f"[Pull request #12]({WEB}/pull/12)"]  # no head read


def test_a_recommended_answer_is_named_on_the_line_marked_default_and_its_lift_still_maps_to_its_move(repo):
    store = StageStore(repo)
    record = _with_rounds(store)
    parts = {
        "about": "This stops a session damaging the running copy.",
        "rounds": ["The check missed a restart.", "A trial run redirected every live session."],
        "open": "Only the last is open.",
        "links": ["Pull request #12"],
        "full": "The whole reason, long.",
        "recommend": "Back to design",
        "because": "Each read found one more place where it misbehaves.",
        "by": "s1",
    }
    store.record_intent("TD-190", "paul", "Drop it or fix it?", "x", ANSWERS, base=record, parts=parts)
    got = store.land_intent("TD-190")
    item = _item_of(repo)
    assert item.default == "Back to design" and item.answers[0] == "Back to design"  # written first, marked
    assert "**Recommended:** Back to design — Each read found one more place where it misbehaves." in item.raw
    assert "Still open: Only the last is open." in item.raw and "lift the gate" not in item.raw
    entry = _on_main(repo, "TD-190")
    assert "**Answers:** Back to design (default) — a session designs it again | Try again" in entry
    assert "The whole reason" not in entry and "- Still open: Only the last is open." in entry
    record = store.entry("TD-190")
    assert set(record["answers"]) == {"Back to design", "Try again", "Something else: <what>"}  # never the mark
    assert record["asked"]["parts"]["recommend"] == "Back to design" and record["asked"]["parts"]["by"] == "s1"
    board.write_back(repo, None, "", "decide", key=got["key"], answer="Back to design")
    assert 'answer "Back to design"' in _on_main(repo, "TD-190")
    assert stagerecord.answer_move(store.entry("TD-190")["answers"], "Back to design") == ("design", "Back to design")


def test_a_recommended_answer_not_offered_is_refused(repo):
    store = StageStore(repo)
    record = _with_rounds(store)
    parts = {"about": "x", "recommend": "Nope", "because": "y"}
    with pytest.raises(StateError, match="not among the answers"):
        store.record_intent("TD-190", "paul", "Which?", "x", ANSWERS, base=record, parts=parts)


def test_an_intent_written_before_its_parts_were_kept_still_lands_as_the_fallback(repo):
    store = StageStore(repo)
    record = _asked(store)
    old = dict(record["intent"])
    old.pop("parts")
    old["nonce"] = "abcdef012345"  # a mark of before: no digest
    store.put_entry({**store.entry("TD-190"), "intent": old}, "an intent of before")
    store.land_intent("TD-190")
    raw = _item_of(repo).raw
    assert f"**Context:** {stagerecord.FALLBACK_OPENING}" in raw
    assert "**In full:** The fix landed with TD-1900. Nothing is left." in raw
    assert "**Recommended:** None: no session has weighed the answers." in raw
    assert "asked by the stage record: abcdef012345" in _on_main(repo, "TD-190")


def test_the_mark_ends_with_the_digest_of_the_ask_and_answers_the_entry_holds(repo):
    store = StageStore(repo)
    record = _asked(store)
    store.land_intent("TD-190")
    entry = _on_main(repo, "TD-190")
    nonce = record["intent"]["nonce"]
    assert f"asked by the stage record: {nonce}" in entry
    assert board.mark_digest(nonce) == board.entry_digest(entry) is not None
    assert board.reasked(entry) == (None, board.NONE_FIRST_ASKED)
    first = [ln for ln in _item_of(repo).detail if board.IN_FULL not in ln]
    again = board.asked_context(entry)  # what the entry holds reads back as the item's own context (TD-3484)
    assert [f"- **Context:** {again[0]}", *(f"  - {x}" for x in again[1:])] == first[
        : first.index(next(ln for ln in first if ln.startswith("- **Question:**")))
    ]


# -- the gate sweep asks the same question again (§4.9c *What the item holds*) ----------------------------------------

DECIDED = """## TD-{n}: A window to keep

**Priority:** Low
**Added:** 2026-11-01
**Owner:** grinder
**Status:** Open
**Blocked by:** decision (paul)

**Why:** a test's.

**Ask:** {ask}

**Answers:** {answers}

**Lifts:** Try again | Back to design

**Log:**
- 2026-11-01: asked by the stage record: {nonce}
- 2026-11-02: kept waiting: decision (paul) — by paul; answer "Not yet"
"""
WRITTEN = ["Try again — a session builds it again", "Back to design — a session designs it again"]


def _decided(ask: str, answers: list[str], nonce: str, *, n: int = 190) -> str:
    return DECIDED.format(n=n, ask=ask, answers=" | ".join(answers), nonce=nonce)


def _swept(text: str, tmp_path: Path) -> dict:
    """The decision item ledgerboard's sweep files for `text`, its Not yet's wait over, as the home's gate sweep hands
    it on (`gatesweep._same_questions`)."""
    write_board(tmp_path, BOARD)
    boards = [("git@github.com:o/repo.git", "repo", board._board(tmp_path, board.BOARD))]
    out = ledgerboard.sweep([text], boards, {}, "2026-12-12", "2026-12-12", repo="o/repo")
    items = [it for got in out["to_file"].values() for it in got if it["kind"] == "decide"]
    assert len(items) == 1
    plain = copy.deepcopy(items[0])
    gatesweep._same_questions(items, text)
    return {"plain": plain, "item": items[0]}


@pytest.mark.parametrize("recommend", [1, None])
def test_the_sweep_asking_the_homes_question_again_names_one_label_or_none(recommend, tmp_path):
    ask = "Build ended as not needed, what next?"
    marked = board.marked_answers(WRITTEN, recommend)
    text = _decided(ask, marked, f"0123456789ab-{board.question_digest(ask, marked)}")
    got = _swept(text, tmp_path)
    assert "lift the gate" in got["plain"]["detail"]["recommended"]  # ledgerboard's own line, which is replaced
    item = got["item"]
    assert item["default"] == recommend and "lift the gate" not in item["detail"]["recommended"]
    assert item["detail"]["recommended"] == (board.FIRST_ASKED if recommend is not None else board.NONE_FIRST_ASKED)


@pytest.mark.parametrize(
    ("written", "same"),
    [("Build ended as not   needed,   what next?", True), ("Build ended as not\n  needed, what next?", False)],
)
def test_an_ask_spaced_afresh_on_its_line_is_still_the_same_question(written, same, tmp_path):
    """§4.9c *What the item holds*: the Ask is its lead's line (ledgerboard 4.0), so one wrapped by hand reads short."""
    ask = "Build ended as not needed, what next?"
    nonce = f"0123456789ab-{board.question_digest(ask, WRITTEN)}"
    text = _decided(written, WRITTEN, nonce)
    assert (board.reasked(text) is not None) is same
    if same:
        assert _swept(text, tmp_path)["item"]["detail"]["recommended"] == board.NONE_FIRST_ASKED


@pytest.mark.parametrize(
    ("ask", "answers"),
    [
        ("A later question a session put, what now?", WRITTEN),  # an Ask of its own
        ("Build ended as not needed, what next?", ["Try again — a session tries", WRITTEN[1]]),  # Answers of its own
    ],
)
def test_a_later_decision_on_the_same_entry_keeps_the_sweeps_own_item(ask, answers, tmp_path):
    first = "Build ended as not needed, what next?"
    text = _decided(ask, answers, f"0123456789ab-{board.question_digest(first, WRITTEN)}")
    got = _swept(text, tmp_path)
    assert got["item"] == got["plain"]


def test_a_mark_with_no_digest_changes_nothing(tmp_path):
    text = _decided("Build ended as not needed, what next?", WRITTEN, "0123456789ab")
    got = _swept(text, tmp_path)
    assert got["item"] == got["plain"] and board.reasked(text) is None


def test_a_missing_or_empty_record_reads_as_none_and_one_that_is_not_json_raises(repo, tmp_path):
    """§4.4 *A stage record is copied by its text* (TD-4488): the text is parsed at each call, so a read that fails
    fails every time."""
    store = StageStore(repo)
    store.ensure_branch()
    assert store.entry("TD-1") is None
    other = _clone(repo, tmp_path / "other")
    _push_from(other, "entries/TD-1.json", "")
    _push_from(other, "entries/TD-2.json", "{not json")
    store.ask()
    assert store.entry("TD-1") is None
    for _ in range(2):
        with pytest.raises(json.JSONDecodeError):
            store.entry("TD-2")
        with pytest.raises(json.JSONDecodeError):
            store.entries()


def test_a_record_a_caller_of_entries_or_entry_changes_is_unchanged_in_seen(repo):
    """TD-4630: `seen` and `seen_jobs` keep one record for each text, and `entries`, `jobs` and `entry` go on
    handing each caller a copy, so what a caller changes is its own."""
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-190", "build", "build", team="t"), "test")
    store.put_job({**new_record("board-1a2b3c4d", "build", "build", team="t"), "seat": "board-answers"}, "test")
    first, jobs = store.seen(), store.seen_jobs()
    for own in (store.entry("TD-190"), store.entries()["TD-190"], store.jobs()["board-1a2b3c4d"]):
        own["counts"]["build:failed"] = 3
        own["history"].append({"by": "test"})
    again = StageStore(repo)
    assert again.seen()["TD-190"] is first["TD-190"], "one record for one text, shared by every store of the origin"
    assert again.seen_jobs()["board-1a2b3c4d"] is jobs["board-1a2b3c4d"]
    assert again.seen() == again.entries() and again.seen_jobs() == again.jobs()
    assert first["TD-190"]["counts"] == {} and jobs["board-1a2b3c4d"]["history"] == []
    mine = store.seen()
    del mine["TD-190"]  # the mapping is the caller's own
    assert "TD-190" in store.seen()


def test_a_record_the_tip_dropped_is_dropped_from_what_is_kept(repo):
    """TD-4630: the parsed record goes with its text."""
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-190", "build", "build"), "test")
    store.put_entry(new_record("TD-191", "build", "build"), "test")
    store.seen()
    kept = store._shared.parsed
    assert sorted(r["id"] for r in kept.values()) == ["TD-190", "TD-191"]
    store.drop_entry("TD-191", "gone")
    assert list(store.seen()) == ["TD-190"]
    kept = store._shared.parsed
    assert [r["id"] for r in kept.values()] == ["TD-190"] and set(kept) <= set(store._shared.blobs)


@pytest.mark.parametrize("text", ["", "{not json", "[1, 2]\n"])
def test_a_file_that_is_empty_or_no_json_reads_through_seen_as_through_entries(repo, text):
    """TD-4630: the same answer, or the same failure, at each call."""
    store = StageStore(repo)
    store.ensure_branch()
    store.write({"entries/TD-190.json": text, "jobs/board-1a2b3c4d.json": text}, "test")

    def read(call):
        try:
            return call()
        except ValueError as e:
            return type(e)

    for _ in range(2):
        assert read(store.seen) == read(store.entries)
        assert read(store.seen_jobs) == read(store.jobs)


def _answers_of(entry: str) -> list[str]:
    line = re.search(r"^\*\*Answers:\*\* (.*)$", entry, re.MULTILINE).group(1)
    return [a.split(" — ")[0] for a in line.split(" | ")]


def test_every_question_offers_not_yet_second_to_last_and_it_lifts_nothing(repo):
    store = StageStore(repo)
    _asked(store)
    store.land_intent("TD-190")
    entry = _on_main(repo, "TD-190")
    assert _answers_of(entry) == ["Try again", "Back to design", "Not yet", "Something else: <what>"]
    assert NOT_YET_ANSWER in entry and "**Lifts:** Try again | Back to design | Something else: <what>" in entry
    assert "Not yet" not in store.entry("TD-190")["answers"]


@pytest.mark.parametrize("pick", [None, "Not yet"])
def test_a_sessions_own_not_yet_is_kept_once_in_its_words_and_place(repo, pick):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-190", "f", "build"), "entered")
    answers = {"Go — a session builds it": "build", "Not yet — I decide on Monday": dict(stagerecord.WAIT)}
    answers["Drop it — the home archives it"] = {"archive": True}
    parts = {"about": "A window.", "because": "It is early.", "recommend": pick}
    got = store.record_intent("TD-190", "paul", "Build it or drop it?", "x", answers, parts=parts)
    offered = list(got["intent"]["answers"])
    mine, rest = "Not yet — I decide on Monday", ["Go — a session builds it", "Drop it — the home archives it"]
    assert offered == ([mine, *rest] if pick else [rest[0], mine, rest[1]]) + [OTHER_ANSWER]


def test_a_question_set_again_gains_not_yet_before_something_else_which_stays_last(repo):
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(new_record("TD-190", "f", "build"), "entered")
    old = {"Back to design — a session designs it again": "design", OTHER_ANSWER: None}
    got = store.record_intent("TD-190", "paul", "Build ended as other. What next?", "x", old)
    assert list(got["intent"]["answers"]) == [next(iter(old)), NOT_YET_ANSWER, OTHER_ANSWER]
    again = store.record_intent("TD-190", "paul", "Build ended as other. What next?", "x", got["intent"]["answers"])
    assert list(again["intent"]["answers"]) == list(got["intent"]["answers"])


def test_not_yet_pressed_on_the_item_leaves_the_gate_and_the_record_waiting(repo):
    store = StageStore(repo)
    _asked(store)
    got = store.land_intent("TD-190")
    board.write_back(repo, None, "", "decide", key=got["key"], answer="Not yet")
    assert "**Blocked by:** decision (paul)" in _on_main(repo, "TD-190")
    record = store.entry("TD-190")
    assert record["waits"] == "person" and choose(record, Reading(gate=True)) is None
