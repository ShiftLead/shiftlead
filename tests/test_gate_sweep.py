"""TD-1376, design §4.4 *An entry says what it waits for*: the event runner. Once a UTC day the home's tick
sweeps each registered repo that pins agent-cadence and keeps a split ledger: each event gate's check through
the pinned `event_checks.py`, ledgerboard's `sweep()` on the vendored module, and its writes as PRs the home
opens — every lift of a pass through `ledger.py lift` in one PR on `lifts/<time>` (TD-3632), which the home
lands (`test_lifts_land.py`), the board items on `sweep/<date>`, which it merges none of."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC as ZONE
from datetime import date, datetime
from pathlib import Path

import pytest
from _v3board import write_board  # noqa: E402 — tests/ is on the path
from conftest import fake_gh_bin, park_ticks, pinned_script, with_origin

from sessionorc import cadence, gatesweep
from sessionorc import ledgerboard as lb

EVENT = """## TD-7: Waits on a PR

**Priority:** Low
**Added:** 2026-11-01
**Status:** Open
**Blocked by:** event (x-merged)

**Why:** w.

**Event (x-merged):** the PR merges.
check: pr-merged o/r#5

**Fix:** f.
"""
PERSON = """## TD-8: Waits on the person

**Priority:** Low
**Added:** 2026-11-01
**Status:** Open
**Blocked by:** decision (paul)

**Why:** w.

**Ask:** Should it go?

**Fix:** f.
"""
BOARD = "# Needs\n\nPeople: paul\n\n## Needs the user\n\n"
COVER = "- [ ] decide 2026-11-04 (session n/a) — Should it go? Context: TD-8 decision (paul). Due: 2026-11-09.\n"
UTC, LOCAL = date(2026, 11, 5), date(2026, 11, 5)
PASSED = {"id": "TD-7", "name": "x-merged", "outcome": "passed", "evidence": "o/r#5", "why": None}


def _v3(text: str, archive: str = "") -> lb.Board:
    """A v2 board's text split as `board.py split` splits it, read whole as a v3 Board (ledgerboard v3.0, TD-1881)."""
    files = {f"b/{k}": v for k, v in lb.split_board(text, archive).items()}
    return lb.load_board("b", lb._dict_ls(files), files.get)


def _sweep(results: dict, board: str = BOARD) -> dict:
    return lb.sweep(
        [EVENT + "\n" + PERSON], [("git@github.com:o/r.git", "r", _v3(board))], results, UTC, LOCAL, repo="o/r"
    )


# ── what sweep() decides, on the vendored module ──────────────────────────────────────────────


def test_an_event_whose_check_passed_is_lifted_with_its_evidence():
    got = _sweep({("TD-7", "x-merged"): ("passed", "o/r#5")})
    assert got["lifts"] == [{"id": "TD-7", "gate": "event (x-merged)", "kind": "event", "evidence": "o/r#5"}]
    for results in ({("TD-7", "x-merged"): ("not yet", None)}, {("TD-7", "x-merged"): ("error", None)}, {}):
        assert _sweep(results)["lifts"] == [], results


def test_a_gate_nothing_covers_gets_its_board_item():
    [item] = _sweep({})["to_file"]["github.com/o/r"]
    assert (item["kind"], item["context"], item["text"]) == ("decide", "TD-8 decision (paul)", "Should it go?")
    assert "TD-8 decision (paul)" not in json.dumps(_sweep({}, BOARD + COVER)["to_file"]), "covered: nothing filed"


def test_the_pure_parts():
    assert gatesweep.due(None, UTC) and gatesweep.due(date(2026, 11, 4), UTC) and not gatesweep.due(UTC, UTC)
    assert gatesweep.lifts_branch(UTC, datetime(2026, 11, 5, 6, 7, tzinfo=ZONE)) == "lifts/2026-11-05T0607Z"
    got = {
        "checks": [PASSED],
        "lifts": [{"id": "TD-7", "gate": "event (x-merged)"}],
        "to_file": {"b": [{}]},
        "to_close": {},
        "applied": ["lift TD-7 event (x-merged): opened u"],
    }
    assert gatesweep.summary(got) == (
        "1 event check(s); lifts: TD-7 event (x-merged); 1 item(s) to file, 0 to close\n"
        "  → lift TD-7 event (x-merged): opened u"
    )


@pytest.fixture
def real(monkeypatch):
    """The real functions, which conftest's guard replaces."""
    monkeypatch.setattr(gatesweep, "eligible", gatesweep.ELIGIBLE)
    monkeypatch.setattr(gatesweep, "sweep", gatesweep.SWEEP)


def test_which_roots_are_swept(real, monkeypatch, tmp_path):
    pinned, tree = {"on": False}, {"at": None, "why": "fetch failed"}
    monkeypatch.setattr(cadence, "pinned", lambda root: pinned["on"])
    monkeypatch.setattr(cadence, "tree", lambda root: (tree["at"], tree["why"]))
    assert gatesweep.eligible(tmp_path) == (False, "not pinned")
    pinned["on"] = True
    assert gatesweep.eligible(tmp_path) == (False, "no docs/ledger/README.md")
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    (tmp_path / "docs" / "ledger" / "README.md").write_text("Ledgerboard: 2\n")
    assert gatesweep.eligible(tmp_path) == (False, "pinned, no tree: fetch failed")
    payload = tmp_path / "payload"
    (payload / "scripts").mkdir(parents=True)
    tree.update(at=payload, why=None)
    assert gatesweep.eligible(tmp_path) == (False, "no scripts/event_checks.py in the pinned tree")
    (payload / "scripts" / "event_checks.py").write_text("")
    (payload / "scripts" / "ledger.py").write_text("")
    assert gatesweep.eligible(tmp_path) == (True, None)


# ── a sweep end to end: a repo with a bare origin, the fake forge, the vendored ledger writer ──


def _git(*a: str) -> str:
    return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(real, monkeypatch, tmp_path):
    """A repo whose origin holds TD-7 (an event gate) and TD-8 (the person's gate, uncovered); `cadence.command`
    runs `event_checks.py` as a stub printing `checks.json`'s rows, and `ledger.py` as the pinned agent-cadence's
    own, whose `--check --since` the sweep reads; `gh` is the fake forge."""
    root = tmp_path / "r"
    (root / "docs" / "ledger").mkdir(parents=True)
    (root / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 2\n")
    (root / "docs" / "ledger" / "TD-7.md").write_text(EVENT)
    (root / "docs" / "ledger" / "TD-8.md").write_text(PERSON)
    write_board(root, BOARD)  # a v3 board, committed whole (ledgerboard v3.0, TD-1881)
    _git("init", "-q", "-b", "main", str(root))
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "seed")
    with_origin(root)
    ledger_py = pinned_script("ledger.py")  # before `cadence.command` is replaced
    monkeypatch.setenv("PATH", f"{fake_gh_bin(tmp_path / 'bin')}:{Path(sys.executable).parent}:/usr/bin:/bin")
    rows = tmp_path / "checks.json"
    rows.write_text(json.dumps({"checks": [PASSED]}))
    stub = tmp_path / "event_checks_stub.py"
    stub.write_text(f"print(open({str(rows)!r}).read())\n")
    ran: list[tuple[str, ...]] = []

    def command(where, word, script, *args):
        ran.append((script, *args))
        if script == "event_checks.py":
            return [sys.executable, str(stub)], None
        return [sys.executable, str(ledger_py), *args], None

    monkeypatch.setattr(cadence, "command", command)
    return root, ran


def _branch(root: Path, branch: str, path: str) -> str:
    """`path` at `branch` on `root`'s origin; for the board's stub, every file of the board's directory there, joined
    (a v3 board is one file per item, ledgerboard v3.0, TD-1881)."""
    bare = root.parent / f"{root.name}-origin.git"
    if path == "docs/user_attention.md":
        names = _git("--git-dir", str(bare), "ls-tree", "-r", "--name-only", branch, "--", "docs/user_attention")
        return "\n".join(_git("--git-dir", str(bare), "show", f"{branch}:{n}") for n in names.split())
    return _git("--git-dir", str(bare), "show", f"{branch}:{path}")


NOW = datetime(2026, 11, 5, 6, 7, tzinfo=ZONE)
LIFTS = "lifts/2026-11-05T0607Z"


def _swept(root: Path, **kw) -> dict:
    got, why = gatesweep.sweep(
        root, [], today_utc=UTC, today_local=LOCAL, by="kmaster", login="me", now=kw.pop("now", NOW), **kw
    )
    assert why is None, why
    return got


def _prs(root: Path) -> dict:
    return json.loads((root.parent / f"{root.name}-origin.git" / "fake-gh.json").read_text())["prs"]


def _set_prs(root: Path, prs: dict) -> None:
    state_file = root.parent / f"{root.name}-origin.git" / "fake-gh.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    state_file.write_text(json.dumps({**state, "prs": prs}))


def _add_entries(root: Path, **texts: str) -> None:
    for tid, text in texts.items():
        (root / "docs" / "ledger" / f"{tid.replace('_', '-')}.md").write_text(text)
    _commit_push(root, "more entries")


def _until(n: int, extra: str = "", head: str = "**Priority:** Low\n") -> str:
    return (
        f"## TD-{n}: Waits a day\n\n{head}**Added:** 2026-11-01\n**Status:** Open\n"
        f"**Blocked by:** until 2026-11-05\n\n**Why:** w.\n\n{extra}**Fix:** f.\n"
    )


def test_three_lifts_are_one_pr_with_one_commit_and_the_entry_is_saved_before_the_push(repo):
    root, ran = repo
    _add_entries(root, TD_9=_until(9), TD_10=_until(10))
    saved: list = []

    def save(branch, entry):
        heads = _git("--git-dir", str(root.parent / "r-origin.git"), "branch", "--list", "lifts/*")
        saved.append((branch, entry, heads))

    got = _swept(root, save=save)
    assert got["applied"][0] == (
        "lifts: opened https://github.com/o/r/pull/1 — TD-7 event (x-merged), TD-9 until 2026-11-05, "
        "TD-10 until 2026-11-05"
    )
    lift_pr = _prs(root)["1"]
    assert lift_pr["head"] == LIFTS and lift_pr["title"] == "ledger: gate sweep 2026-11-05 — 3 gates lifted"
    assert re.findall(r"^- lift: .*$", lift_pr["body"], re.M) == [
        "- lift: TD-7 event (x-merged) — o/r#5",
        "- lift: TD-9 until 2026-11-05 — date reached",
        "- lift: TD-10 until 2026-11-05 — date reached",
    ]
    bare = str(root.parent / "r-origin.git")
    assert _git("--git-dir", bare, "rev-list", "--count", f"main..{LIFTS}").strip() == "1", "one commit"
    lifted = _branch(root, LIFTS, "docs/ledger/TD-7.md")
    assert "gate lifted: event (x-merged)" in lifted and "o/r#5" in lifted
    [(branch, entry, heads)] = saved
    assert branch == LIFTS and not heads.strip(), "saved before the push"
    assert entry["head"] == _git("--git-dir", bare, "rev-parse", LIFTS).strip() and entry["verdict"] == ""
    assert [p["state"] for p in _prs(root).values()] == ["open", "open"], "the sweep merges none"
    assert _git("-C", str(root), "branch", "--list", "lifts/*", "sweep/*") == "", "no local branch is left"
    assert len(_git("-C", str(root), "worktree", "list").splitlines()) == 1, "no worktree is left"


def test_an_entry_the_save_refuses_pushes_nothing(repo):
    root, _ = repo

    def save(branch, entry):
        raise gatesweep.SweepError("the repo left the registry")

    got = _swept(root, save=save)
    assert got["applied"][0] == "lifts: not done — the repo left the registry"
    assert not _git("--git-dir", str(root.parent / "r-origin.git"), "branch", "--list", "lifts/*").strip()


@pytest.mark.parametrize(
    "bad",
    [
        _until(9, head=""),  # no Priority: plain --check only notes it, --check --since fails on it
        _until(9, "**Ask:** Go?\n\n"),  # an Ask with no decision gate
    ],
    ids=["no-priority", "ask-no-gate"],
)
def test_a_lift_the_check_fails_is_left_out_and_asked_about_once_and_lifted_once_mended(repo, bad):
    root, _ = repo
    _add_entries(root, TD_9=bad)
    got = _swept(root)
    assert got["applied"][0].startswith("lift TD-9 until 2026-11-05: not written — "), got["applied"]
    assert got["applied"][1] == "lifts: opened https://github.com/o/r/pull/1 — TD-7 event (x-merged)"
    board = _branch(root, f"sweep/{UTC.isoformat()}", "docs/user_attention.md")
    assert board.count("**Context:** TD-9 until 2026-11-05 lift") == 1
    assert "until 2026-11-05 on TD-9 could not be written" in board
    assert "until 2026-11-05" in _branch(root, LIFTS, "docs/ledger/TD-9.md"), "taken back out of the tree"
    prs = _prs(root)
    prs["1"]["state"] = "merged"
    _set_prs(root, prs)
    _add_entries(root, TD_9=_until(9))  # mended
    later = _swept(root, now=NOW.replace(hour=9))
    assert "lifts: opened https://github.com/o/r/pull/3" in later["applied"][-2], later["applied"]
    assert "TD-9 until 2026-11-05" in later["applied"][-2]
    assert not any("Lift of" in line for line in later["applied"])


def test_an_event_that_stops_passing_before_the_merge_is_not_in_the_second_writing(repo, tmp_path):
    """*What stops it*: the home closes a conflicting PR and sweeps again, and that pass reads each check anew."""
    root, _ = repo
    _add_entries(root, TD_9=_until(9))
    _swept(root)
    assert "- lift: TD-7 event (x-merged)" in _prs(root)["1"]["body"]
    _set_prs(root, {"1": {**_prs(root)["1"], "state": "closed"}})
    _git("--git-dir", str(root.parent / "r-origin.git"), "branch", "-D", LIFTS)
    (tmp_path / "checks.json").write_text(json.dumps({"checks": [{**PASSED, "outcome": "not yet", "evidence": None}]}))
    _swept(root, now=NOW.replace(hour=9))
    [second] = [p for p in _prs(root).values() if p["state"] == "open" and p["head"].startswith("lifts/")]
    assert re.findall(r"^- lift: (\S+)", second["body"], re.M) == ["TD-9"]
    assert "gate lifted" not in _branch(root, second["head"], "docs/ledger/TD-7.md")


def test_a_gate_an_open_pr_of_the_orgs_own_holds_is_left_alone_and_the_others_lifted(repo):
    root, _ = repo
    _add_entries(root, TD_9=_until(9))
    body = "- lift: TD-7 event (x-merged) — o/r#5\n"  # a session took the gate out of the diff since: still held
    old = {"base": "main", "head": "lifts/2026-11-04T0000Z", "title": "t", "body": body, "state": "open"}
    _set_prs(root, {"1": old})
    got = _swept(root)
    assert got["applied"][0] == "lift TD-7 event (x-merged): PR #1 holds it — nothing to do"
    assert "TD-9 until 2026-11-05" in got["applied"][1] and "TD-7" not in got["applied"][1]
    assert _prs(root)["1"]["state"] == "open", "a pass closes none"


@pytest.mark.parametrize(
    "over",
    [{"fork": True}, {"author": "mallory"}, {"state": "closed"}, {"state": "merged"}],
    ids=["fork", "another-login", "closed", "merged"],
)
def test_a_fork_another_login_and_a_closed_or_merged_pr_hold_nothing(repo, over):
    root, _ = repo
    body = "- lift: TD-7 event (x-merged) — o/r#5\n"
    old = {"base": "main", "head": "lifts/2026-11-04T0000Z", "title": "t", "body": body, "state": "open", **over}
    _set_prs(root, {"1": old})
    assert _swept(root)["applied"][0] == "lifts: opened https://github.com/o/r/pull/2 — TD-7 event (x-merged)"


def test_another_logins_pr_handed_over_holds_its_gates_and_an_unread_login_counts_a_branch_of_this_repo(repo):
    root, _ = repo
    body = "- lift: TD-7 event (x-merged) — o/r#5\n"
    old = {"base": "main", "head": "lifts/2026-11-04T0000Z", "title": "t", "body": body, "state": "open",
           "author": "mallory"}  # fmt: skip
    _set_prs(root, {"1": old})
    held = "lift TD-7 event (x-merged): PR #1 holds it — nothing to do"
    assert _swept(root, handed={1})["applied"][0] == held
    got, _ = gatesweep.sweep(root, [], today_utc=UTC, today_local=LOCAL, by="kmaster", login=None, now=NOW)
    assert got["applied"][0] == held


def test_a_second_sweep_writes_nothing_twice(repo):
    root, _ = repo
    _swept(root)
    got = _swept(root, now=NOW.replace(hour=9))
    assert got["applied"] == [
        "lift TD-7 event (x-merged): PR #1 holds it — nothing to do",
        "board: an earlier sweep PR #2 is open — 1 to file, 0 to close wait for it",
    ]


GO_CLOSED = (
    "- [x] decide 2026-11-01 (session n/a) — Should it go? Context: TD-8 decision (paul). Due: 2026-11-09. "
    "Answers: Go | Not yet. Decided: Go (by paul) (2026-11-03). Closed: 2026-11-03 — lifted.\n"
)


def test_a_go_closed_while_its_gate_still_stands_gets_one_act_item_not_a_new_question(repo):
    """TD-1459 (TD-1425's gap, ledgerboard v2.7's `unlifted`): the person's Go on TD-8 was closed as lifted by hand
    (as Paul's Go on TD-1392 was, #2955) while `decision (paul)` still stands on it. Neither `covers()` nor the
    re-ask window holds a lifting answer, so the sweep once asked *Go | Not yet* again; now its board PR files
    one act item, *answered with a lift but still stands: lift it*, and no new question."""
    root, _ = repo
    write_board(root, BOARD, GO_CLOSED)
    _commit_push(root, "Paul's Go on TD-8, closed before its lift")
    got, why = gatesweep.sweep(root, [], today_utc=UTC, today_local=LOCAL, by="kmaster", login="me")
    assert why is None, why
    [item] = _filed(got, "TD-8")
    assert item["kind"] == "act" and item["context"] == "TD-8 decision (paul) lift", item
    assert item["text"] == (
        "decision (paul) on TD-8 was answered with a lift on 2026-11-03 but still stands on TD-8: lift it."
    )
    assert "board: opened https://github.com/o/r/pull/2" in got["applied"]
    bare, branch = str(root.parent / "r-origin.git"), f"sweep/{UTC.isoformat()}"
    names = _git("--git-dir", bare, "ls-tree", "-r", "--name-only", branch, "--", "docs/user_attention").split()
    opened = [_git("--git-dir", bare, "show", f"{branch}:{n}") for n in names if "/archive/" not in n]
    td8 = [t for t in opened if "TD-8 decision (paul)" in t]
    assert len(td8) == 1 and "**Kind:** act" in td8[0] and "**Context:** TD-8 decision (paul) lift" in td8[0], td8
    again, _ = gatesweep.sweep(root, [], today_utc=UTC, today_local=LOCAL, by="kmaster")
    assert again["applied"][-1].startswith("board: an earlier sweep PR #2 is open"), "a second sweep files it once"


def test_a_check_with_no_answer_is_left_out_and_a_failed_check_run_is_no_reading(repo, tmp_path):
    root, _ = repo
    (tmp_path / "checks.json").write_text(json.dumps({"checks": [{**PASSED, "outcome": None}]}))
    got, _ = gatesweep.sweep(root, [], today_utc=UTC, today_local=LOCAL, by="kmaster")
    assert got["lifts"] == [] and got["applied"] == ["board: opened https://github.com/o/r/pull/1"]
    (tmp_path / "checks.json").write_text("not json")
    assert gatesweep.sweep(root, [], today_utc=UTC, today_local=LOCAL, by="kmaster") == (
        None,
        "event_checks.py: exit 0, output is not its --json",
    )


@pytest.fixture
def other(repo, tmp_path):
    """`repo` with no `People:` on its own board, and a second registered repo `x` whose board names the person:
    sweep() files `r`'s uncovered person gate there (TD-229)."""
    root, _ = repo
    write_board(root, "# Needs\n\n## Needs the user\n\n")
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "no people")
    _git("-C", str(root), "push", "-q", "origin", "main")
    x = tmp_path / "x"
    (x / "docs").mkdir(parents=True)
    write_board(x, BOARD)
    _git("init", "-q", "-b", "main", str(x))
    _git("-C", str(x), "add", "-A")
    _git("-C", str(x), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "seed")
    with_origin(x)
    return root, x


WAITS = """## TD-9: Waits on the person and on another repo's work

**Priority:** Low
**Added:** 2026-11-01
**Status:** Open
**Blocked by:** x#TD-3, decision (paul)

**Why:** w.

**Ask:** Should it go once x's work lands?

**Fix:** f.
"""
X_WORK = """## TD-3: Work in x

**Priority:** Low
**Added:** 2026-11-01
**Status:** {status}

**Why:** w.

**Fix:** f.
"""


def _commit_push(root: Path, msg: str) -> None:
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", msg)
    _git("-C", str(root), "push", "-q", "origin", "main")


def _filed(p: dict, tid: str) -> list:
    return [i for items in p["to_file"].values() for i in items if tid in json.dumps(i)]


def test_a_decision_waiting_on_another_repos_open_entry_is_deferred_until_it_is_archived(other):
    """TD-1977 (ledgerboard v3.5, TD-150): the home's sweep resolves `<repo>#TD-n` over the registered repos, so a
    decision whose entry also waits on open work in another repo is not asked; once that work is archived it is."""
    root, x = other
    write_board(root, BOARD)  # the person's board is this repo's own again
    (root / "docs" / "ledger" / "TD-9.md").write_text(WAITS)
    _commit_push(root, "TD-9")
    (x / "docs" / "ledger").mkdir(parents=True)
    (x / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 2\n")
    (x / "docs" / "ledger" / "TD-3.md").write_text(X_WORK.format(status="Open"))
    _commit_push(x, "TD-3")
    p = gatesweep.plan(root, [x], today_utc=UTC, today_local=LOCAL)
    assert _filed(p, "TD-8"), "an uncovered decision with nothing in flight is still asked"
    assert not _filed(p, "TD-9"), f"x#TD-3 is open, so TD-9's decision waits: {p['to_file']}"
    (x / "docs" / "ledger" / "TD-3.md").unlink()
    (x / "docs" / "ledger" / "archive").mkdir()
    (x / "docs" / "ledger" / "archive" / "TD-3.md").write_text(X_WORK.format(status="Done"))
    _commit_push(x, "archive TD-3")
    p = gatesweep.plan(root, [x], today_utc=UTC, today_local=LOCAL)
    assert _filed(p, "TD-9"), f"x#TD-3 is archived, so TD-9's decision is asked: {p['to_file']}"


def _forge(root: Path) -> dict:
    return json.loads((root.parent / f"{root.name}-origin.git" / "fake-gh.json").read_text())


def _set_forge(root: Path, **kw) -> None:
    f = root.parent / f"{root.name}-origin.git" / "fake-gh.json"
    state = json.loads(f.read_text()) if f.exists() else {"prs": {}}
    f.write_text(json.dumps({**state, **kw}))


def test_another_repos_board_gets_one_notices_pr_there_with_qualified_ids(other):
    root, x = other
    got, why = gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    assert why is None, why
    (line,) = [a for a in got["applied"] if a.startswith("board ") and "x" in a.split(":")[0]]
    assert line.endswith("opened https://github.com/o/r/pull/1"), got["applied"]
    slug = got["repo"].replace("/", "-").strip("-")
    (pr,) = _forge(x)["prs"].values()
    assert pr["head"] == f"notices/{slug}-sweep-{UTC.isoformat()}"
    assert pr["state"] == "open", "opened there, merged by none"
    board = _branch(x, pr["head"], "docs/user_attention.md")
    assert f"**Context:** {got['repo']}#TD-8" in board, board
    assert _git("-C", str(x), "branch", "--list", "notices/*") == "", "no local branch is left in that clone"
    assert len(_git("-C", str(x), "worktree", "list").splitlines()) == 1, "no worktree is left there"


def test_a_second_sweep_files_nothing_there_while_the_first_notices_pr_is_open(other):
    root, x = other
    gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    got, _ = gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    (line,) = [a for a in got["applied"] if "from this repo is open there" in a]
    assert "#1" in line and len(_forge(x)["prs"]) == 1


def test_an_open_notices_pr_older_than_the_newest_300_still_holds_the_next(other):
    """The one-open rule reads open PRs alone: an open one past the newest 300 of every state still counts."""
    root, x = other
    gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    state = _forge(x)
    for n in range(2, 303):
        state["prs"][str(n)] = {"base": "main", "head": f"other-{n}", "title": "t", "body": "", "state": "merged"}
    _set_forge(x, prs=state["prs"])
    got, _ = gatesweep.sweep(root, [x], today_utc=date(2026, 11, 6), today_local=date(2026, 11, 6), by="kmaster")
    assert any("from this repo is open there" in a for a in got["applied"]), got["applied"]
    assert len(_forge(x)["prs"]) == 302


def test_a_notices_pr_merged_or_closed_past_the_reask_window_and_another_repos_sweep_branch_hold_nothing(other):
    root, x = other
    gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    state = _forge(x)
    state["prs"]["1"].update(state="merged", merged_at="2026-09-01T10:00:00Z")  # past lb.SWEEP_REASK_DAYS
    state["prs"]["2"] = {"base": "main", "head": "notices/x-sweep-sweep-2026-11-05", "title": "t", "body": "",
                         "state": "open"}  # fmt: skip
    _set_forge(x, prs=state["prs"])
    got, _ = gatesweep.sweep(root, [x], today_utc=date(2026, 11, 6), today_local=date(2026, 11, 6), by="kmaster")
    assert any(a.endswith("pull/3") for a in got["applied"]), got["applied"]


@pytest.mark.parametrize("how", ["closed", "merged"])
def test_a_notices_pr_closed_unmerged_or_merged_unfetched_holds_its_items_for_the_reask_window(other, how):
    """TD-1425: a notices PR the person closed unmerged is their no for the re-ask window, and one merged that
    the clone has not fetched has filed the item already: neither is filed again until the window ends."""
    root, x = other
    gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    state = _forge(x)
    state["prs"]["1"].update(state=how, **{f"{how}_at": "2026-11-05T12:00:00Z"})
    _set_forge(x, prs=state["prs"])
    nov6 = date(2026, 11, 6)
    got, _ = gatesweep.sweep(root, [x], today_utc=nov6, today_local=nov6, by="kmaster")
    (line,) = [a for a in got["applied"] if a.startswith("board ")]
    assert "nothing to file — held by a notices PR merged or closed there" in line and "by #1" in line, line
    assert len(_forge(x)["prs"]) == 1, "nothing filed twice"
    late = date(2026, 12, 6)  # 31 days on: the window is over and the item is asked again
    got, _ = gatesweep.sweep(root, [x], today_utc=late, today_local=late, by="kmaster")
    assert any(a.endswith("pull/2") for a in got["applied"]), got["applied"]


def test_every_gh_call_names_its_repo_and_an_at_name_reaches_the_pr_body_in_a_code_span(other, monkeypatch):
    """TD-1425: `gh` infers its repo from the directory and may pick an upstream remote, so every call names the
    clone's own (`repo view` as its argument); an item's `@name` copied into another repo's PR body would
    notify, so it goes in a code span there."""
    root, x = other
    ask = PERSON.replace("**Ask:** Should it go?", "**Ask:** Should it go, @someone? Ask `run @kept` too")
    (root / "docs" / "ledger" / "TD-8.md").write_text(ask)
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "at")
    _git("-C", str(root), "push", "-q", "origin", "main")
    real_url = gatesweep.origin_url

    def github(r):  # the bare origin `<name>-origin.git` read as github.com/o/<name>
        return f"git@github.com:o/{Path(real_url(r)).name.removesuffix('-origin.git')}.git"

    monkeypatch.setattr(gatesweep, "origin_url", github)
    real_sweep = gatesweep.lb.sweep

    def titled(*a, **kw):  # a Context carrying an @ (an entry's title in it): it reaches the body in a span too
        out = real_sweep(*a, **kw)
        for items in out["to_file"].values():
            for it in items:
                it["context"] = f"{it['context']} @titled"
        return out

    monkeypatch.setattr(gatesweep.lb, "sweep", titled)
    got, why = gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    assert why is None, why
    assert any(a.endswith("pull/1") for a in got["applied"] if a.startswith("board ")), got["applied"]
    for forge, slug in ((_forge(root), "github.com/o/r"), (_forge(x), "github.com/o/x")):
        assert forge["calls"], "the sweep called gh"
        for call in forge["calls"]:
            named = call[2] if call[:2] == ["repo", "view"] else call[call.index("--repo") + 1]
            assert named == slug, call
    (pr,) = _forge(x)["prs"].values()
    body = pr["body"]
    assert "`@someone`" in body and "@someone" not in body.replace("`@someone`", ""), body
    assert "`run @kept`" in body and "``" not in body, "a span already there is left whole"
    assert "`@titled`" in body and "@titled" not in body.replace("`@titled`", ""), body
    assert "@someone?" in _branch(x, pr["head"], "docs/user_attention.md"), "the board keeps the words as written"


def test_qualify_leaves_an_id_inside_a_path_as_written_and_qualifies_a_standalone_one():
    # TD-1868: #3913's item for ledgerboard's TD-109 named docs/plans/ledgerboard#TD-109-decision-missing.md
    it = {
        "kind": "decide",
        "context": "ledgerboard#TD-109 decision (paul)",
        "text": "Read docs/plans/TD-109-decision-missing.md and TD-109.md, then decide TD-109.",
        "detail": {"question": "Is TD-109 done, as docs/plans/TD-109-decision-missing.md says?", "x": ["see TD-109"]},
    }
    got = gatesweep._qualify("Ledgerboard", it)
    assert got["text"] == ("Read docs/plans/TD-109-decision-missing.md and TD-109.md, then decide ledgerboard#TD-109.")
    assert got["detail"] == {
        "question": "Is ledgerboard#TD-109 done, as docs/plans/TD-109-decision-missing.md says?",
        "x": ["see ledgerboard#TD-109"],
    }, got["detail"]
    assert gatesweep._qualify("x", {**it, "text": "TD-1090 and x#TD-109 and TD-109"})["text"] == (
        "TD-1090 and x#TD-109 and x#TD-109"
    )
    # what the old pattern rightly qualified still is (review of #3935); a longer name around the id is left
    for text in ["TD-109's", "`TD-109`", "(TD-109)", "TD-109:", "TD-109 — x", "TD-109,", "**TD-109**", "TD-109"]:
        assert gatesweep._qualify("x", {**it, "text": text})["text"] == text.replace("TD-109", "x#TD-109"), text
    for text in ["foo-TD-109", "a.TD-109", "TD-109/x", "TD-109-x", "TD-109.5"]:
        assert gatesweep._qualify("x", {**it, "text": text})["text"] == text, text


def test_unmention_puts_each_at_name_in_a_code_span_and_leaves_the_rest():
    assert gatesweep.unmention("ask @paul and @org/team, not a@b.c or `@kept`") == (
        "ask `@paul` and `@org/team`, not a@b.c or `@kept`"
    )
    # a span already there is left whole, never wrapped again (review of #3040): `run @paul` stays one span
    assert (
        gatesweep.unmention("try `run @paul` then @bob, or ``a `@x` b``")
        == "try `run @paul` then `@bob`, or ``a `@x` b``"
    )
    # a backtick with no closing partner is plain text, so the name after it is wrapped (TD-3078)
    # and is escaped, so it cannot pair with the span put round a later name and leave that name bare
    assert gatesweep.unmention("a `@c, no closing") == "a \\``@c`, no closing"
    assert gatesweep.unmention("`x @d and ``@e y") == "\\`x `@d` and \\`\\``@e` y"
    # a single backtick is closed by the next single one, past a longer run: that is one span, left whole
    assert gatesweep.unmention("`x @d and ``@e` y") == "`x @d and ``@e` y"
    # a backtick escaped already is plain text too, and a run closed only by one of another length stays open
    assert gatesweep.unmention("\\`@f ``g` @h") == "\\``@f` \\`\\`g\\` `@h`"
    # an escaped backslash does not escape the backtick after it, which opens a span kept whole (review of #6177)
    assert gatesweep.unmention("run it on \\\\`host as @octocat` here") == "run it on \\\\`host as @octocat` here"
    assert gatesweep.unmention("\\\\\\`@i") == "\\\\\\``@i`"
    # a wrap straight after a span's closer, or before its opener, is kept apart from it, so the two runs cannot
    # merge and leave the wrap's last backtick to pair with a later span and unmask @b (review of #6177)
    assert gatesweep.unmention("see ``x``@a then `y` and @b") == "see ``x``<!-- -->`@a` then `y` and `@b`"
    assert gatesweep.unmention("see @a``x`` then `y` and @b") == "see `@a`<!-- -->``x`` then `y` and `@b`"


def test_a_board_more_visible_than_this_repo_is_not_written(other):
    root, x = other
    _set_forge(x, visibility="PUBLIC")
    got, _ = gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    assert any("not written — it is public, more visible than this repo (private)" in a for a in got["applied"])
    assert _forge(x)["prs"] == {}


def test_a_board_whose_visibility_cannot_be_read_is_not_written(other, monkeypatch):
    # TD-2804: an unread visibility writes nothing, never taken as private (design §4.4)
    root, x = other
    _set_forge(x, visibility="PRIVATE", visibility_fails=True)
    got, _ = gatesweep.sweep(root, [x], today_utc=UTC, today_local=LOCAL, by="kmaster")
    (line,) = [a for a in got["applied"] if a.startswith("board ") and "x" in a.split(":")[0]]
    assert "not done" in line and "its visibility on its forge could not be read" in line, line
    assert _forge(x)["prs"] == {}
    assert _git("-C", str(x), "branch", "--list", "notices/*") == "", "no branch is made there"
    monkeypatch.setattr(gatesweep, "forge_visibility", lambda root, remote: None)
    with pytest.raises(gatesweep.SweepError, match="could not be read"):
        gatesweep.visibility(root)


def test_a_board_with_no_registered_clone_is_said_not_done(repo):
    root, _ = repo
    p = {"own": "r", "repo": "o/r", "base": "origin/main", "lifts": [], "to_file": {"o/x": [{}]}, "to_close": {}}
    assert gatesweep.apply(root, p, today_utc=UTC, today_local=LOCAL, by="kmaster") == [
        "board o/x: not done — no registered clone of it (1 to file, 0 to close)"
    ]


# ── the tick ───────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
async def agent(agent):
    """The tick parked: its own pass would race the test's."""
    await park_ticks(agent)
    return agent


async def test_the_tick_sweeps_each_sweepable_root_once_a_day(agent, monkeypatch, caplog, tmp_path):
    ran: list[tuple[str, list]] = []
    swept, plain = str(tmp_path / "swept"), str(tmp_path / "plain")
    (tmp_path / "plain").mkdir()
    ok = {swept: (True, None), plain: (False, "not pinned")}
    monkeypatch.setattr(gatesweep, "eligible", lambda root: ok[root])

    def sweep(root, others, **kw):
        ran.append((root, others))
        return {"checks": [PASSED], "lifts": [], "to_file": {}, "to_close": {}, "applied": []}, None

    monkeypatch.setattr(gatesweep, "sweep", sweep)
    agent._repos[swept], agent._repos[plain] = {}, {}
    caplog.set_level(logging.INFO, logger="shiftlead.agent")
    await agent._sweep_pass(UTC)
    assert ran == [(swept, [plain])], "a root the home cannot sweep is not run; every other root's board is read"
    assert "gate sweep — 1 event check(s); lifts: none" in caplog.text
    await agent._sweep_pass(UTC)
    assert len(ran) == 1, "once a UTC day"
    await agent._sweep_pass(date(2026, 11, 6))
    assert len(ran) == 2 and caplog.text.count("no gate sweep — not pinned") == 1, (
        "the next day it runs again, and a standing reason is logged once"
    )


async def test_a_failed_sweep_waits_for_the_next_day(agent, monkeypatch, caplog):
    ran: list[str] = []
    monkeypatch.setattr(gatesweep, "eligible", lambda root: (True, None))

    def sweep(root, others, **kw):
        ran.append(root)
        return None, "no origin/<default>"

    monkeypatch.setattr(gatesweep, "sweep", sweep)
    agent._repos["/r"] = {}
    caplog.set_level(logging.INFO, logger="shiftlead.agent")
    await agent._sweep_pass(UTC)
    await agent._sweep_pass(UTC)
    assert ran == ["/r"] and "the gate sweep gave no reading — no origin/<default>" in caplog.text


async def test_a_rewritten_lifts_pr_is_swept_again_and_the_new_heads_entry_says_again(agent, repo, monkeypatch):
    root, _ = repo
    passes: list[bool] = []
    run = agent._sweep_root

    async def sweep_root(*a, again=False):
        passes.append(again)
        await run(*a, again=again)

    async def host_args(r):
        return {"repo": "o/r", "visibility": "public", "host_file": Path("/store/host-log.toml")}

    monkeypatch.setattr(agent, "_sweep_root", sweep_root)
    monkeypatch.setattr(agent, "_host_log_args", host_args)
    monkeypatch.setattr(agent, "_home_login", lambda remote: "me")
    monkeypatch.setattr(gatesweep, "eligible", lambda r: (True, None))
    old = "lifts/2026-11-04T0000Z"
    entry = {"head": "a" * 40, "verdict": "rewritten", "closed": True}
    agent._repos[str(root)] = {"remote": "git@github.com:o/r.git", "lifts": {old: entry}}
    await agent._lift_resweep(str(root))
    assert passes == [True] and not agent._sweeping
    [(branch, got)] = agent._repos[str(root)]["lifts"].items()
    assert branch != old and got["again"] is True and got["ended"] and got["verdict"] == ""
    assert got["head"] == _git("--git-dir", str(root.parent / "r-origin.git"), "rev-parse", branch).strip()


# ── host-log: the home runs agent-cadence's reader per gate (§4.4 *The check*, TD-1388) ─────────

HOSTLOG = """## TD-9: Waits on a press

**Priority:** Low
**Added:** 2026-11-01
**Status:** Open
**Blocked by:** event (applied)

**Why:** w.

**Event (applied):** the person applies ao-grind.
check: host-log witnessed kind press "apply ao-grind"

**Fix:** f.

**Log:**
- 2026-11-04: gate added: event (applied)
"""
SOURCES = '[sources.witnessed]\nshape = "directory"\npath = "~/.shiftlead/witnessed"\n'
WITNESSED_TABLE = """[sources.witnessed]
shape = "directory"
path = "~/.shiftlead/witnessed"
match = ["*.jsonl"]
records = "jsonl"
fields = { at = "at", kind = "kind", text = "text", id = "id", repo = "repo" }
"""
HOST = {"repo": "o/r", "visibility": "public", "host_file": Path("/store/host-log.toml")}
GATE = {
    "id": "TD-9",
    "name": "applied",
    "check": lb.parse_check('host-log witnessed kind press "apply ao-grind"'),
    "since": "2026-11-04",
}


@pytest.fixture
def reader(monkeypatch, tmp_path):
    """`hostlog.py` as a stub: it records its argv and standard input, then prints `out` and exits `code`
    (`sleep` seconds first); `cadence.command` hands it out for `hostlog.py` and records the call."""
    rec = tmp_path / "reader.json"
    said = {"out": json.dumps({"outcome": "passed", "evidence": "witnessed/w-1"}), "code": 0, "sleep": 0}
    conf = tmp_path / "reader-conf.json"
    stub = tmp_path / "hostlog_stub.py"
    stub.write_text(
        "import json, sys, time\n"
        f"c = json.load(open({str(conf)!r}))\n"
        f"json.dump({{'argv': sys.argv[1:], 'stdin': sys.stdin.read()}}, open({str(rec)!r}, 'w'))\n"
        "time.sleep(c['sleep'])\n"
        "print(c['out'])\n"
        "sys.exit(c['code'])\n"
    )
    calls: list[tuple] = []
    prev = cadence.command  # the `repo` fixture's, where it ran first: every other script still goes there

    def command(where, word, *args):
        if args[:1] != ("hostlog.py",):
            return prev(where, word, *args)
        calls.append((str(where), word, *args))
        conf.write_text(json.dumps(said))
        return [sys.executable, str(stub), *args[1:]], dict(os.environ)

    monkeypatch.setattr(cadence, "command", command)
    monkeypatch.setattr(cadence, "pinned", lambda root: True)
    monkeypatch.setattr(cadence, "is_source", lambda root: False)
    monkeypatch.setattr(cadence, "tree", lambda root: (tmp_path, None))

    def ran() -> dict | None:
        return json.loads(rec.read_text()) if rec.exists() else None

    return said, calls, ran


def test_host_log_gates_are_the_open_entries_host_log_checks():
    assert gatesweep.host_log_gates(EVENT + "\n" + HOSTLOG + "\n" + PERSON) == [GATE]
    undated = HOSTLOG.split("**Log:**")[0]
    assert gatesweep.host_log_gates(undated)[0]["since"] is None
    assert gatesweep.host_log_gates(HOSTLOG.replace("**Status:** Open", "**Status:** Resolved 2026-11-05")) == []
    assert gatesweep.check_line(GATE["check"]) == 'host-log witnessed kind press "apply ao-grind"'
    many = lb.parse_check('host-log witnessed times 3 "x y"')
    assert gatesweep.check_line(many) == 'host-log witnessed times 3 "x y"'


def test_the_reader_is_run_with_the_homes_host_file_and_the_check_last(reader, tmp_path):
    said, calls, ran = reader
    got = gatesweep.host_log(tmp_path, GATE, conf=SOURCES, host=HOST)
    assert got == {"outcome": "passed", "evidence": "witnessed/w-1", "why": None}
    [call] = calls
    assert call[:4] == (str(tmp_path), "run", "hostlog.py", "check")
    assert ran()["argv"] == [
        "check", "--repo-config", "-", "--host-config", "/store/host-log.toml", "--repo", "o/r",
        "--visibility", "public", "--since", "2026-11-04", 'host-log witnessed kind press "apply ao-grind"',
    ]  # fmt: skip
    assert ran()["stdin"] == SOURCES, "the repo's log-sources.toml on standard input"
    gatesweep.host_log(tmp_path, {**GATE, "since": None}, conf="", host={**HOST, "visibility": "private"})
    assert "--since" not in ran()["argv"] and ran()["stdin"] == ""
    assert ran()["argv"][ran()["argv"].index("--visibility") + 1] == "private"
    gatesweep.host_log(tmp_path, GATE, conf="", host={**HOST, "visibility": "internal"})
    assert ran()["argv"][ran()["argv"].index("--visibility") + 1] == "public", "internal is passed as public"


def test_each_reader_answer_maps_to_its_outcome(reader, tmp_path, monkeypatch):
    said, _, _ = reader

    def answer(out: str, code: int = 0) -> dict:
        said.update(out=out, code=code)
        return gatesweep.host_log(tmp_path, GATE, conf="", host=HOST)

    assert answer(json.dumps({"outcome": "not yet", "count": 0})) == {
        "outcome": "not yet",
        "evidence": None,
        "why": "0 counted",
    }
    assert answer(json.dumps({"outcome": "error", "problem": "outside every root"}))["outcome"] == "error"
    assert answer(json.dumps({"outcome": "none", "problem": "no host file"})) == {
        "outcome": None,
        "evidence": None,
        "why": "no host file",
    }
    assert answer(json.dumps({"outcome": "passed", "evidence": "e"}), code=1)["outcome"] == "error", "non-zero"
    assert answer("not json")["outcome"] == "error"
    assert answer(json.dumps(["passed"]))["outcome"] == "error", "not one JSON object"
    assert answer(json.dumps({"outcome": "maybe"}))["outcome"] == "error"
    monkeypatch.setattr(gatesweep, "HOSTLOG_TIMEOUT", 0.5)
    said["sleep"] = 5
    got = answer(json.dumps({"outcome": "passed"}))
    assert got["outcome"] == "error" and "gave no answer in" in got["why"], "the hard timeout"


def test_a_repo_the_reader_cannot_run_for_is_error_without_a_run(reader, tmp_path, monkeypatch):
    _, calls, _ = reader
    assert "no <repo> id" in gatesweep.host_log(tmp_path, GATE, conf="", host={**HOST, "repo": None})["why"]
    monkeypatch.setattr(cadence, "tree", lambda root: (None, "fetch failed"))
    assert gatesweep.host_log(tmp_path, GATE, conf="", host=HOST) == {
        "outcome": "error",
        "evidence": None,
        "why": "agent-cadence's pinned tree could not be made: fetch failed",
    }
    monkeypatch.setattr(cadence, "pinned", lambda root: False)
    assert gatesweep.host_log(tmp_path, GATE, conf="", host=HOST)["outcome"] == "error"
    assert calls == [], "none of them ran the reader"
    monkeypatch.setattr(cadence, "tree", lambda root: (tmp_path, None))
    monkeypatch.setattr(cadence, "is_source", lambda root: True)
    assert gatesweep.host_log(tmp_path, GATE, conf="", host=HOST)["outcome"] == "passed", "agent-cadence's own source"
    assert len(calls) == 1


def test_a_source_checkout_is_what_cadence_is_source_reads(tmp_path):
    (tmp_path / "files").mkdir()
    (tmp_path / "launcher").mkdir()
    (tmp_path / "launcher" / "INTERFACE").write_text("1\n")
    assert cadence.is_source(tmp_path) and not cadence.pinned(tmp_path)


def test_the_homes_answers_replace_event_checks_rows_for_host_log_gates(reader, tmp_path, caplog):
    said, calls, ran = reader
    root = tmp_path / "h"
    (root / "docs" / "ledger").mkdir(parents=True)
    (root / gatesweep.LOG_SOURCES).write_text(SOURCES)
    _git("init", "-q", "-b", "main", str(root))
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "seed")
    (root / gatesweep.LOG_SOURCES).write_text("# a working-tree edit, not the base's\n")
    theirs = [PASSED, {"id": "TD-9", "name": "applied", "outcome": None, "evidence": None, "why": "no host file"}]
    said["out"] = json.dumps({"outcome": "error", "problem": "the source is private"})
    caplog.set_level(logging.INFO, logger="shiftlead.agent")
    got = gatesweep.host_log_rows(root, "main", EVENT + "\n" + HOSTLOG, theirs, HOST)
    assert got == [
        PASSED,
        {"id": "TD-9", "name": "applied", "outcome": "error", "evidence": None, "why": "the source is private"},
    ]
    assert ran()["stdin"] == SOURCES, "read from the base the ledger was read from"
    assert "TD-9 event (applied), host-log error — the source is private" in caplog.text, "the problem is logged"
    (root / gatesweep.LOG_SOURCES).unlink()
    _git("-C", str(root), "rm", "-q", "--cached", gatesweep.LOG_SOURCES)
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "drop")
    gatesweep.host_log_rows(root, "main", HOSTLOG, [], HOST)
    assert ran()["stdin"] == "", "no file: empty input"
    calls.clear()
    assert gatesweep.host_log_rows(root, "main", EVENT, [PASSED], HOST) == [PASSED] and calls == []


def test_a_passed_host_log_gate_is_lifted_with_the_readers_evidence_and_a_none_is_left_out(repo, reader):
    root, ran = repo
    said, _, _ = reader
    (root / "docs" / "ledger" / "TD-9.md").write_text(HOSTLOG)
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "td9")
    _git("-C", str(root), "push", "-q", "origin", "main")
    _git("-C", str(root), "fetch", "-q", "origin")
    said["out"] = json.dumps({"outcome": "none", "problem": "no host file"})
    p = gatesweep.plan(root, [], today_utc=UTC, today_local=LOCAL, host=HOST)
    assert {x["id"] for x in p["lifts"]} == {"TD-7"} and "TD-9" not in json.dumps(p["to_file"]), "none: left out"
    said["out"] = json.dumps({"outcome": "passed", "evidence": "witnessed/w-3"})
    p = gatesweep.plan(root, [], today_utc=UTC, today_local=LOCAL, host=HOST)
    assert {"id": "TD-9", "gate": "event (applied)", "kind": "event", "evidence": "witnessed/w-3"} in p["lifts"]


def test_forge_visibility_reads_gh_and_glab(monkeypatch, tmp_path):
    seen: list = []

    def gh(root, *args):
        seen.append(("gh", str(root), args))
        return subprocess.CompletedProcess(args, 0, "INTERNAL\n", "")

    monkeypatch.setattr(gatesweep, "_gh", gh)
    assert gatesweep.forge_visibility(tmp_path, "git@github.com:o/r.git") == "internal"
    assert seen[0][2] == ("repo", "view", "--json", "visibility", "--jq", ".visibility")
    monkeypatch.setattr(gatesweep, "_gh", lambda root, *a: subprocess.CompletedProcess(a, 1, "", "no"))
    assert gatesweep.forge_visibility(tmp_path, "git@github.com:o/r.git") is None

    def glab(directory, host, path, timeout):
        seen.append(("glab", host, path))
        return {"visibility": "private"}, None

    monkeypatch.setattr(gatesweep.reports, "_glab_api", glab)
    assert gatesweep.forge_visibility(tmp_path, "git@gitlab.com:g/sub/r.git") == "private"
    assert seen[-1] == ("glab", "gitlab.com", "projects/g%2Fsub%2Fr")
    assert gatesweep.forge_visibility(tmp_path, "git@example.org:o/r.git") is None, "no forge it can ask"


async def test_the_tick_hands_the_sweep_the_repo_id_visibility_and_host_file(agent, monkeypatch, tmp_path):
    from sessionorc import witness

    root = str(tmp_path / "s")
    reads: list[str] = []
    answers = iter([None, "private"])

    def vis(r, remote):
        reads.append(remote)
        return next(answers)

    hosts: list = []

    def sweep(root, others, **kw):
        hosts.append(kw["host"])
        return {"checks": [], "lifts": [], "to_file": {}, "to_close": {}, "applied": []}, None

    monkeypatch.setattr(gatesweep, "eligible", lambda r: (True, None))
    monkeypatch.setattr(gatesweep, "forge_visibility", vis)
    monkeypatch.setattr(gatesweep, "sweep", sweep)
    agent._repos[root] = {"remote": "git@github.com:o/r.git"}
    await agent._sweep_pass(UTC)
    assert hosts[-1] == {"repo": "o/r", "visibility": "public", "host_file": witness.host_file()}, "unread: public"
    await agent._sweep_pass(date(2026, 11, 6))
    assert hosts[-1]["visibility"] == "private", "a failed read is tried again at the next due reading"
    await agent._sweep_pass(date(2026, 11, 7))
    assert hosts[-1]["visibility"] == "private" and len(reads) == 2, "a read once made is kept for the agent's life"


async def test_a_root_whose_host_log_arguments_raise_is_still_swept_with_no_repo_id(agent, monkeypatch, tmp_path):
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    hosts: dict[str, dict] = {}

    def sweep(root, others, **kw):
        hosts[root] = kw["host"]
        return {"checks": [], "lifts": [], "to_file": {}, "to_close": {}, "applied": []}, None

    async def args(root):
        if root == a:
            raise ValueError("a malformed remote")
        return {"repo": "o/b", "visibility": "public", "host_file": "h"}

    monkeypatch.setattr(gatesweep, "eligible", lambda r: (True, None))
    monkeypatch.setattr(gatesweep, "sweep", sweep)
    monkeypatch.setattr(agent, "_host_log_args", args)
    agent._repos[a] = {"remote": "x"}
    agent._repos[b] = {"remote": "git@github.com:o/b.git"}
    await agent._sweep_pass(date(2026, 11, 6))
    assert hosts[a]["repo"] is None, "its host-log gates answer error, as a root with no origin id"
    assert hosts[b]["repo"] == "o/b", "the pass goes on to the next root"


def test_against_the_real_reader_a_press_today_lifts_a_gate_added_yesterday_and_one_yesterday_does_not(tmp_path):
    """The pinned `hostlog.py` itself, through `cadence.command` for this checkout, on a test home whose
    `witnessed/start` predates yesterday and whose host file the home wrote, with this repo's committed
    `log-sources.toml` (the design's table) on standard input."""
    from datetime import UTC, datetime, timedelta

    from conftest import pinned_script

    from sessionorc import witness

    pinned_script("hostlog.py")  # skips where the pinned tree cannot be reached
    root = Path(__file__).resolve().parents[1]
    store = Path(os.path.realpath(tmp_path / "store"))
    log_dir = store / "witnessed"
    now = datetime.now(UTC)
    witness.ensure_start(now - timedelta(days=3), root=log_dir)
    assert witness.ensure_host_file(store)
    host = {"repo": "o/r", "visibility": "public", "host_file": witness.host_file(store)}
    committed = root / gatesweep.LOG_SOURCES  # #2996's; the design's table until it merges
    conf = committed.read_text(encoding="utf-8") if committed.is_file() else WITNESSED_TABLE
    gate = {**GATE, "since": (now - timedelta(days=1)).date().isoformat()}
    witness.append("press", "o/r", "apply ao-grind", at=now - timedelta(days=1), root=log_dir)
    witness.append("press", "elsewhere/r", "apply ao-grind", at=now, root=log_dir)  # another repo's
    got = gatesweep.host_log(root, gate, conf=conf, host=host)
    assert got["outcome"] == "not yet", got
    rec = witness.append("press", "o/r", "apply ao-grind", at=now, root=log_dir)
    got = gatesweep.host_log(root, gate, conf=conf, host=host)
    assert got["outcome"] == "passed" and got["evidence"] == f"witnessed/{rec['id']}", got


def test_a_local_branch_of_the_sweeps_name_is_refused_and_kept_with_its_commit(tmp_path):
    """TD-2803: the tree refuses a branch name that exists locally (*someone's work: left alone*), and the
    refusal's clean-up deletes no branch it did not make: the person's branch and its unpushed commit stay."""
    root = tmp_path / "r"
    root.mkdir()
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    _git("init", "-q", "-b", "main", str(root))
    _git("-C", str(root), *who, "commit", "-q", "--allow-empty", "-m", "seed")
    _git("-C", str(root), "branch", "lift/TD-7/x-merged")
    _git("-C", str(root), "checkout", "-q", "lift/TD-7/x-merged")
    _git("-C", str(root), *who, "commit", "-q", "--allow-empty", "-m", "the person's own, unpushed")
    _git("-C", str(root), "checkout", "-q", "main")
    mine = _git("-C", str(root), "rev-parse", "lift/TD-7/x-merged").strip()
    tree = gatesweep.Tree(root, "main", "lift/TD-7/x-merged")
    with pytest.raises(gatesweep.SweepError, match="left alone"), tree:
        pass
    assert _git("-C", str(root), "rev-parse", "lift/TD-7/x-merged").strip() == mine
    assert not tree.dir.exists()
    with gatesweep.Tree(root, "main", "sweep/2026-11-05") as made:  # one it made is gone after it
        assert made.is_dir()
    assert _git("-C", str(root), "branch", "--list", "sweep/2026-11-05") == ""


@pytest.mark.unit
@pytest.mark.usefixtures("git_colour")
def test_a_refused_push_of_the_sweeps_branch_is_raised_in_gits_own_words(tmp_path):
    """TD-3023 (TD-2788): a person's `color.push = always` makes git's refusal of the sweep's push nothing but a
    terminal escape, so the sweep's error says why only while the push runs with colour off."""
    root = tmp_path / "r"
    root.mkdir()
    _git("-C", str(root), "init", "-q", "-b", "main")
    _git("-C", str(root), "config", "user.name", "t")
    _git("-C", str(root), "config", "user.email", "t@example.invalid")
    (root / "a").write_text("a")
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "commit", "-q", "-m", "a")
    hook = with_origin(root) / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'protected ref' >&2\nexit 1\n")
    hook.chmod(0o755)
    (root / "b").write_text("b")
    with pytest.raises(gatesweep.SweepError) as got:
        gatesweep._ship(root, root, "sweep/x", "main", "s", "b")
    assert "\x1b" not in str(got.value) and "failed to push some refs" in str(got.value), str(got.value)


REASKED = """## TD-9: Waits on the person, asked by the home

**Priority:** Low
**Added:** 2026-11-01
**Status:** Open
**Blocked by:** decision (paul)

**Why:** w.

**Ask:** {ask}

{context}**Answers:** {answers}

**Lifts:** Try again | Back to design

**Log:**
- 2026-11-01: asked by the stage record: 0123456789ab-{digest}
- 2026-11-02: kept waiting: decision (paul) — by paul; answer "Not yet"
"""


@pytest.mark.parametrize("recommend", [1, None])
def test_the_plan_asks_the_homes_question_again_with_one_label_or_none(repo, recommend):
    """Design §4.9c *What the item holds* (TD-3412): `plan` itself hands the sweep's items for this repo's own board to
    the same-question pass, so the item filed again after *Not yet* names the marked answer or none, never the list of
    the answers that lift."""
    from sessionorc import board

    root, _ = repo
    ask = "Build ended as not needed, what next?"
    written = board.marked_answers(
        ["Try again — a session builds it again", "Back to design — a session designs it again"], recommend
    )
    digest = board.question_digest(ask, written)
    text = REASKED.format(ask=ask, context="", answers=" | ".join(written), digest=digest)
    (root / "docs" / "ledger" / "TD-9.md").write_text(text)
    _commit_push(root, "TD-9")
    later = date(2026, 12, 12)  # the Not yet's wait is over
    p = gatesweep.plan(root, [], today_utc=later, today_local=later)
    (item,) = [i for i in _filed(p, "TD-9") if i["kind"] == "decide"]
    assert item["default"] == recommend and "lift the gate" not in item["detail"]["recommended"]
    want = board.FIRST_ASKED if recommend is not None else board.NONE_FIRST_ASKED
    assert want in item["detail"]["recommended"]


def test_the_plan_asks_the_homes_question_again_with_its_context_nested_as_at_first(repo):
    """Design §4.9c *What the item holds* (TD-3484): asked again after *Not yet*, the item nests the rounds, *Still
    open* and the links under its context as the first asking did, all but **In full:**, which the entry never held."""
    from sessionorc import board

    root, _ = repo
    ask = "Build ended as not needed, what next?"
    parts = {
        "about": "This stops a session - any session - damaging the running copy.",
        "rounds": ["Review, 16 December", "Merge, 17 December"],
        "open": "Only the last is open.",
        "links": ["[Pull request #12](https://github.com/o/r/pull/12)", "[Synopsis](https://github.com/o/r/s.md)"],
        "full": "The whole reason.",
        "recommend": None,
        "because": "no session has weighed the answers.",
    }
    first, context = board.question_detail(ask, parts)
    written = ["Try again — a session builds it again", "Back to design — a session designs it again"]
    digest = board.question_digest(ask, written)
    text = REASKED.format(ask=ask, context=f"**Context:** {context}\n\n", answers=" | ".join(written), digest=digest)
    (root / "docs" / "ledger" / "TD-9.md").write_text(text)
    _commit_push(root, "TD-9")
    later = date(2026, 12, 12)
    p = gatesweep.plan(root, [], today_utc=later, today_local=later)
    (item,) = [i for i in _filed(p, "TD-9") if i["kind"] == "decide"]
    assert item["detail"]["context"] == first["context"][:-1] and first["context"][-1].startswith(board.IN_FULL)
    path = root / "docs" / "user_attention.md"
    gatesweep._write_board(str(path), [item], [], later, "kmaster", "x", name="repo")
    (filed,) = [i for i in board.lb_board.load_v3(str(path)).items if "TD-9 decision" in (i.context or "")]
    assert filed.detail[:5] == [
        f"- **Context:** {parts['about']}",
        "  - Review, 16 December",
        "  - Merge, 17 December",
        "  - Still open: Only the last is open.",
        "  - " + " · ".join(parts["links"]),
    ]


@pytest.mark.parametrize(
    ("section", "want"),
    [
        ("", None),
        (
            "**Context:** About it,\nwrapped.\n\n- One\n  wrapped.\n- Two.\n\n",
            ["About it, wrapped.", "One wrapped.", "Two."],
        ),
        ("**Context**: About it.\n\n", None),  # ledgerboard 4.0: a bold run with no colon inside it opens no section
        ("**Context:**\n\n- One.\n- Two.\n\n", ["One.", "Two."]),
    ],
)
def test_the_entrys_context_is_read_back_as_its_lead_and_its_bullets(section, want):
    from sessionorc import board

    assert board.asked_context(REASKED.format(ask="Go?", context=section, answers="Go", digest="0" * 16)) == want


# ── a moved repo (§4.4b *What the daily gate sweep does*, TD-3600) ──────────────────────────────


def _move(root: Path, extra: dict[str, str] | None = None) -> None:
    """The fixture's repo moved to `Ledgerboard: 4`: TD-8's question as a moved ledger writes one."""
    led = root / "docs" / "ledger"
    (led / "README.md").write_text("# Ledger\n\nLedgerboard: 4\nPeople: paul\n")
    asked = "**Ask:** Should it go?"
    (led / "TD-8.md").write_text(PERSON.replace(asked, f"{asked}\n**Answers:** Go | No"))
    for tid, text in (extra or {}).items():
        (led / f"{tid}.md").write_text(text)
    _commit_push(root, "moved")


def _rows(root: Path, **over) -> None:
    (root.parent / "checks.json").write_text(json.dumps({"checks": [{**PASSED, **over}]}))


def _ids(n: list[int]):
    def reserve(count: int) -> list[tuple[str, str | None]]:
        first = 40 + len(n)
        n.extend(range(first, first + count))
        return [(f"TD-{i}", None) for i in range(first, first + count)]

    return reserve


def _sweep_pr(root: Path) -> list[dict]:
    return [p for p in _prs(root).values() if p["head"].startswith("sweep/")]


def test_a_moved_repos_broken_check_files_one_entry_and_no_board_item(repo):
    root, _ = repo
    _move(root)
    _rows(root, outcome="error", evidence="no such pull request")
    taken: list[int] = []
    got = _swept(root, reserve=_ids(taken))
    assert got["moved"] and not got["to_file"] and len(got["builds"]) == 1
    [pr] = _sweep_pr(root)
    assert pr["title"] == "ledger: gate sweep 2026-11-05 — 1 filed, 0 closed"
    branch = "sweep/2026-11-05"
    new = _branch(root, branch, "docs/ledger/TD-040.md")
    assert "A check that another entry waits on is broken" in new and "**Kind:** build" in new
    assert "Repair the check, drop the gate, or ask the person on TD-7." in new
    assert "check filed: event (x-merged)" in _branch(root, branch, "docs/ledger/TD-7.md")
    assert "decide" not in _branch(root, branch, "docs/user_attention.md")
    assert not [p for p in _prs(root).values() if p["head"].startswith("notices/")]
    # while that pull request is open, and once it has merged, no second is filed and no id is spent
    _swept(root, reserve=_ids(taken), now=NOW.replace(day=6))
    assert len(_sweep_pr(root)) == 1 and len(taken) == 1
    _git("-C", str(root), "fetch", "-q", "origin", branch)
    _git("-C", str(root), "merge", "-q", "--ff-only", "FETCH_HEAD")
    _git("-C", str(root), "push", "-q", "origin", "main")
    _set_prs(root, {n: {**p, "state": "merged"} for n, p in _prs(root).items()})
    got = _swept(root, reserve=_ids(taken), now=NOW.replace(day=7))
    assert not got["builds"] and len(_sweep_pr(root)) == 1 and len(taken) == 1


def test_a_moved_repos_lift_that_cannot_be_written_is_a_build_entry(repo, monkeypatch):
    root, _ = repo
    _move(root)

    def refuse(tree, x, by):
        raise gatesweep.SweepError("ledger.py lift: refused")

    monkeypatch.setattr(gatesweep, "_write_lift", refuse)
    got = _swept(root, reserve=_ids([]))
    [pr] = _sweep_pr(root)
    assert "TD-040 (about TD-7 event (x-merged): unwritten)" in pr["body"], got["applied"]
    assert "A finished wait could not be lifted" in _branch(root, "sweep/2026-11-05", "docs/ledger/TD-040.md")


def test_a_moved_repo_with_no_board_is_swept_and_with_no_counter_files_nothing(repo):
    root, _ = repo
    _move(root)
    shutil.rmtree(root / "docs" / "user_attention")
    (root / "docs" / "user_attention.md").unlink()
    _commit_push(root, "no board")
    _rows(root, outcome="impossible")
    got = _swept(root)
    assert "1 entries not filed — no id counter" in " ".join(got["applied"]) and not _sweep_pr(root)


def test_a_moved_repos_old_note_is_archived_and_nothing_else_is_written_to_the_board(repo):
    root, _ = repo
    shutil.rmtree(root / "docs" / "user_attention")
    write_board(root, BOARD + "- [ ] fyi 2026-09-01 (session n/a) — an old note. Context: x.\n")
    _move(root)
    _rows(root, outcome="not yet")
    got = _swept(root)
    assert [len(v) for v in got["to_close"].values()] == [1] and not got["to_file"] and not got["builds"]
    [pr] = _sweep_pr(root)
    assert pr["title"] == "board: gate sweep 2026-11-05 — 0 filed, 1 closed"
    changed = _git("-C", str(root), "diff", "--name-only", "origin/main", f"origin/{pr['head']}").splitlines()
    [closed] = [p for p in changed if "/archive/" in p]
    text = _branch(root, pr["head"], closed)
    assert "the gate sweep: a note 30 days old is archived" in text and "no longer holds" not in text
