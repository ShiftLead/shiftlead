"""TD-3600, design §4.4b *Giving the number*: an entry filed with no number is given one once, under the lock on the
branch `cadence/numbers`, in one pull request the home merges. `numbering` is run on real repos with a bare origin,
the fake forge and the vendored writer; the home's passes (`agent_numbers`) with every outward call stubbed."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import fake_gh_bin, park_ticks, with_origin

from sessionorc import agent_numbers, board, cadence, gatesweep, numbering, promote, reports, seams, sync, workorders

STEM = "2026-11-01-deadbeef"
ENTRY = "## Buy the thing\n\n**Priority:** Low\n**Type:** debt\n**Status:** Open\n\n**Why:** w.\n\n**Fix:** f.\n"
README = "# Ledger\n\nLedgerboard: 4\nPeople: paul\n"


def _git(*a: str) -> str:
    return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout


def _bare(root: Path) -> str:
    return str(root.parent / f"{root.name}-origin.git")


def _commit(root: Path, msg: str) -> None:
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", msg)


def _push(root: Path, msg: str) -> None:
    _commit(root, msg)
    _git("-C", str(root), "push", "-q", "origin", "main")


def _state(root: Path) -> dict:
    f = Path(_bare(root)) / "fake-gh.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _set_state(root: Path, **kw) -> None:
    (Path(_bare(root)) / "fake-gh.json").write_text(json.dumps({"prs": {}, **_state(root), **kw}))


def _heads(root: Path) -> list[str]:
    return _git("--git-dir", _bare(root), "for-each-ref", "--format=%(refname:short)", "refs/heads").split()


def _ids():
    """A counter as the home's: each call takes the next ids."""
    taken: list[int] = []

    def reserve(count: int) -> list[tuple[str, str | None]]:
        first = 40 + len(taken)
        taken.extend(range(first, first + count))
        return [(f"TD-{n}", None) for n in range(first, first + count)]

    reserve.taken = taken
    return reserve


def _make(tmp_path: Path, monkeypatch, toml: str = "") -> Path:
    root = tmp_path / "r"
    unnumbered = root / "docs" / "ledger" / "unnumbered"
    unnumbered.mkdir(parents=True)
    (root / "docs" / "ledger" / "README.md").write_text(README)
    (unnumbered / f"{STEM}.md").write_text(ENTRY)
    if toml:
        (root / "docs" / "cadence.toml").write_text(toml)
    _git("init", "-q", "-b", "main", str(root))
    _git("-C", str(root), "config", "user.name", "t")
    _git("-C", str(root), "config", "user.email", "t@example.com")
    _commit(root, "seed")
    with_origin(root)
    monkeypatch.setenv("PATH", f"{fake_gh_bin(tmp_path / 'bin')}:{Path(sys.executable).parent}:/usr/bin:/bin")
    return root


@pytest.fixture
def repo(tmp_path, monkeypatch):
    return _make(tmp_path, monkeypatch)


def test_an_unnumbered_entry_is_numbered_once_and_keeps_its_text(repo):
    reserve = _ids()
    got = numbering.give(repo, reserve)
    assert got is not None and got.pr == 1
    pr = _state(repo)["prs"]["1"]
    assert pr["head"] == "cadence/numbers" and pr["base"] == "main"
    assert pr["title"] == f"shiftlead: person number TD-040={STEM} (session n/a)"
    assert _git("--git-dir", _bare(repo), "log", "-1", "--format=%s", "cadence/numbers").strip() == pr["title"]
    after = _git("--git-dir", _bare(repo), "show", "cadence/numbers:docs/ledger/TD-040.md")
    assert after == ENTRY.replace("## Buy the thing", "## TD-040: Buy the thing")
    listed = _git("--git-dir", _bare(repo), "ls-tree", "-r", "--name-only", "cadence/numbers")
    assert STEM not in listed
    assert "statuses" not in _state(repo), "a repo with no precheck gets no written status"
    # a second giver, this home or another, stops at the open pull request and takes no id
    assert numbering.give(repo, reserve) is None and reserve.taken == [40]
    assert list(_state(repo)["prs"]) == ["1"]


def test_the_homes_own_status_is_written_before_the_pull_request_is_created(tmp_path, monkeypatch):
    root = _make(tmp_path, monkeypatch, 'precheck = "true"\n')
    got = numbering.give(root, _ids())
    state = _state(root)
    assert [(s["sha"], s["context"], s["state"]) for s in state["statuses"]] == [
        (got.head, "cadence/precheck", "success")
    ]
    calls = [c[:2] for c in state["calls"]]
    assert calls.index(["api", "-X"]) < calls.index(["pr", "create"])


def test_a_status_that_cannot_be_written_still_opens_the_pull_request(tmp_path, monkeypatch):
    root = _make(tmp_path, monkeypatch, 'precheck = "true"\n')
    monkeypatch.setenv("FAKE_GH_STATUS", "fail")
    assert numbering.give(root, _ids()).pr == 1


def test_a_clone_fetched_before_the_others_merge_opens_nothing_and_deletes_its_branch(repo, tmp_path):
    other = tmp_path / "other"
    _git("clone", "-q", _bare(repo), str(other))

    def reserve(count):  # between the take and the push, the other giver's pull request merges
        (other / "docs" / "ledger" / "unnumbered" / f"{STEM}.md").rename(other / "docs" / "ledger" / "TD-39.md")
        _push(other, "numbered elsewhere")
        return [("TD-40", None)]

    assert numbering.give(repo, reserve) is None
    assert "cadence/numbers" not in _heads(repo) and not _state(repo).get("prs")


def test_a_giver_that_pushed_first_keeps_the_lock(repo, tmp_path):
    other = tmp_path / "other"
    _git("clone", "-q", _bare(repo), str(other))

    def reserve(count):  # another giver pushes the branch before this one does
        _git("-C", str(other), "push", "-q", "origin", "HEAD:refs/heads/cadence/numbers")
        return [("TD-40", None)]

    before = _git("--git-dir", _bare(repo), "rev-parse", "main")
    assert numbering.give(repo, reserve) is None
    assert _git("--git-dir", _bare(repo), "rev-parse", "cadence/numbers") == before and not _state(repo).get("prs")


def test_a_dead_givers_branch_is_taken_over_after_ten_minutes_and_not_before(repo):
    _git("-C", str(repo), "push", "-q", "origin", "HEAD:refs/heads/cadence/numbers")
    reserve = _ids()
    made = int(_git("-C", str(repo), "show", "-s", "--format=%ct", "HEAD").strip())
    assert numbering.give(repo, reserve, now=made + 599) is None and reserve.taken == []
    assert numbering.give(repo, reserve, now=made + 600).pr == 1


def test_a_forks_branch_of_that_name_holds_nothing_back(repo):
    _set_state(repo, prs={"1": {"head": "cadence/numbers", "state": "open", "fork": True, "base": "main"}})
    assert numbering.give(repo, _ids()).pr == 2


def test_a_pull_request_the_forge_would_not_open_leaves_no_branch(repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL", "create")
    with pytest.raises(gatesweep.SweepError, match="deleted again"):
        numbering.give(repo, _ids())
    assert "cadence/numbers" not in _heads(repo)


def test_a_faulty_file_and_a_repo_that_has_not_moved_wait(repo):
    (repo / "docs" / "ledger" / "unnumbered" / "2026-11-02-0badf00d.md").write_text("no heading\n")
    _push(repo, "a faulty one")
    assert numbering.waiting(repo, "origin/main") == [STEM]
    (repo / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 3\n")
    _push(repo, "not moved")
    assert numbering.waiting(repo, "origin/main") == []


def test_one_pull_request_holds_what_its_title_holds():
    stems = [f"2026-11-01-{n:08x}" for n in range(20)]
    batch = numbering.fits(stems)
    assert 5 <= len(batch) < 20 and batch == stems[: len(batch)]
    assert len(numbering.subject([("TD-999999999", s) for s in batch])) <= numbering.TITLE_MAX


def test_the_verdict_passes_a_number_write_and_nothing_else(repo):
    head = numbering.give(repo, _ids()).head
    now = datetime.now(UTC).isoformat()
    assert numbering.verdict(repo, head, "origin/main", now) == (True, "")
    title = _git("-C", str(repo), "log", "-1", "--format=%s", head).strip()

    def head_of(message: str, extra: str = "") -> str:
        wt = repo.parent / f"wt-{len(list(repo.parent.glob('wt-*')))}"
        _git("-C", str(repo), "worktree", "add", "-q", "--detach", str(wt), head)
        if extra:
            (wt / "docs" / "ledger" / "TD-040.md").write_text(ENTRY + extra)
        _git("-C", str(wt), "add", "-A")
        _git("-C", str(wt), "commit", "-q", "--amend", "--allow-empty", "-m", message)
        return _git("-C", str(wt), "rev-parse", "HEAD").strip()

    other = head_of("shiftlead: person answer TD-040 (session n/a)")
    assert numbering.verdict(repo, other, "origin/main", now) == (
        False,
        "its commit's subject does not name a number write",
    )
    tampered = head_of(title, "\nA line no writer wrote.\n")
    ok, why = numbering.verdict(repo, tampered, "origin/main", now)
    assert ok is False and why.startswith("the verdict does not pass it")


def _add(name: str):
    def change(wt: Path) -> None:
        (wt / "src").mkdir(exist_ok=True)
        (wt / "src" / name).write_text("print()\n")
        _git("-C", str(wt), "add", "-A")

    return change


def _gitlink(wt: Path) -> None:
    head = _git("-C", str(wt), "rev-parse", "HEAD").strip()
    _git("-C", str(wt), "update-index", "--add", "--cacheinfo", f"160000,{head},vendor/lib")


def _executable(wt: Path) -> None:
    _git("-C", str(wt), "update-index", "--chmod=+x", "docs/ledger/README.md")


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(_add("plain.py"), id="plain"),
        pytest.param(_add("é.py"), id="non-ascii"),
        pytest.param(_add('a"b.py'), id="quote"),
        pytest.param(_add("a\\b.py"), id="backslash"),
        pytest.param(_add("a\nb.py"), id="newline"),
        pytest.param(_add("a\udcff.py"), id="not-utf8"),
        pytest.param(_gitlink, id="gitlink"),
        pytest.param(_executable, id="mode"),
    ],
)
def test_the_verdict_refuses_a_number_write_that_changes_anything_more(repo, change):
    head = numbering.give(repo, _ids()).head
    _git("-C", str(repo), "config", "diff.ignoreSubmodules", "all")
    wt = repo.parent / "wt"
    _git("-C", str(repo), "worktree", "add", "-q", "--detach", str(wt), head)
    change(wt)
    _git("-C", str(wt), "commit", "-q", "--amend", "--no-edit")
    tampered = _git("-C", str(wt), "rev-parse", "HEAD").strip()
    assert tampered != head
    ok, why = numbering.verdict(repo, tampered, "origin/main", datetime.now(UTC).isoformat())
    assert ok is False and why.startswith("the verdict does not pass it")
    why.encode()


# ── the home's passes ─────────────────────────────────────────────────────────────────────────

HEAD = "a" * 40
ROOT = "/r/shiftlead"


def _pr(**over) -> dict:
    pr = {
        "number": 7,
        "branch": "cadence/numbers",
        "head": HEAD,
        "author": "me",
        "draft": False,
        "conflicting": False,
        "checks": "green",
        "fork": False,
        "created": datetime.now(UTC).isoformat(),
        "prechecked": True,
    }
    return {**pr, **over}


@pytest.fixture
async def agent(agent):
    await park_ticks(agent)
    return agent


@pytest.fixture
def out(agent, monkeypatch):
    state = {
        "gate": {"verdict": "pass", "failed": []},
        "land": None,
        "head": (HEAD, "open"),
        "command": (None, None),
        "verdict": (True, ""),
        "login": "me",
        "run": None,
        "calls": [],
    }

    def call(name, *a):
        state["calls"].append((name, *a))

    class Body:
        conflicts = staticmethod(lambda why: "conflict" in (why or ""))

        @staticmethod
        def call(root, host_config=None):
            def gate(pr, head):
                call("gate", pr)
                return state["gate"]

            def land(pr, head):
                call("land", pr)
                return state["land"]

            return gate, land

    async def reread(root, **kw):
        return True

    async def give(root):
        call("give")

    def start(root, repo, n, sha):
        call("start", n)
        return {"pid": 1}, None

    monkeypatch.setattr(agent_numbers, "home_call", lambda name: Body)
    monkeypatch.setattr(numbering, "verdict", lambda *a: state["verdict"])
    monkeypatch.setattr(numbering, "drop_branch", lambda root, head: call("drop"))

    def merge(root, pr, head):
        call("merge", pr, head)
        return state["land"]

    monkeypatch.setattr(sync, "merge", merge)
    monkeypatch.setattr(board, "_own_status", lambda *a: call("own-status"))
    monkeypatch.setattr(cadence, "head", lambda root, n: state["head"])
    monkeypatch.setattr(cadence, "precheck_command", lambda root, rev: state["command"])
    monkeypatch.setattr(sync, "precheck_blocked", lambda root, repo: None)
    monkeypatch.setattr(promote, "start_precheck_pr", start)
    monkeypatch.setattr(promote, "precheck_pr_bound", lambda *a: None)
    monkeypatch.setattr(promote, "precheck_pr_run", lambda repo: state["run"])
    monkeypatch.setattr(promote, "clear", lambda repo, name: state.update(run=None))
    monkeypatch.setattr(promote, "_going", lambda f: False)
    monkeypatch.setattr(promote, "_write", lambda path, f: state.update(run=f))
    monkeypatch.setattr(workorders, "default_branch", lambda root: "main")
    monkeypatch.setattr(agent, "_home_login", lambda remote: state["login"])
    monkeypatch.setattr(agent, "_sync_on", lambda: {})
    monkeypatch.setattr(agent, "_reread_board", reread)
    monkeypatch.setattr(agent, "_numbers_give", give)
    return state


def _reading(agent, *prs, **over) -> None:
    agent._repos = {ROOT: {"remote": "git@github.com:o/r.git", "prs": {"open": list(prs)}, **over}}


def _names(out) -> list[str]:
    return [c[0] for c in out["calls"] if c[0] != "give"]


def _entry(agent) -> dict:
    return agent._repos[ROOT].get("numbers") or {}


async def _pass(agent) -> None:
    await agent._numbers_repo(ROOT)


@pytest.mark.parametrize("checks", ["green", "none"])
async def test_one_found_open_in_a_repo_with_no_precheck_is_merged_with_no_precheck(agent, out, checks):
    _reading(agent, _pr(checks=checks, prechecked=False))
    await _pass(agent)
    assert _names(out) == ["gate", "land", "drop"]
    assert (_entry(agent)["verdict"], _entry(agent)["tries"]) == ("merged", 0)


@pytest.mark.parametrize("checks", ["running", "red"])
async def test_pending_and_red_checks_are_not_gated_and_count_no_try(agent, out, checks):
    _reading(agent, _pr(checks=checks, prechecked=False))
    await _pass(agent)
    assert _names(out) == [] and (_entry(agent)["verdict"], _entry(agent)["tries"]) == ("", 0)


async def test_one_left_with_no_status_is_prechecked_then_merged_with_sync_off(agent, out, monkeypatch):
    monkeypatch.setattr(agent, "_sync_on", lambda: {"shiftlead": False})
    out["command"] = ("pdm run test", None)
    _reading(agent, _pr(checks="none", prechecked=False))
    await _pass(agent)
    assert _names(out) == ["start"], "no own status, no gate"
    out["calls"].clear()
    _reading(agent, _pr(), numbers=_entry(agent))
    await _pass(agent)
    assert _names(out) == ["gate", "land", "drop"]


async def test_one_with_another_homes_status_is_merged_with_no_precheck(agent, out):
    out["command"] = ("pdm run test", None)
    _reading(agent, _pr())
    await _pass(agent)
    assert _names(out) == ["gate", "land", "drop"]


async def test_a_toml_that_does_not_parse_is_looked_at_again_uncounted(agent, out):
    out["command"] = (None, "docs/cadence.toml does not parse")
    _reading(agent, _pr())
    await _pass(agent)
    assert _names(out) == [] and (_entry(agent)["verdict"], _entry(agent)["tries"]) == ("", 0)


@pytest.mark.parametrize(
    "over",
    [{"draft": True}, {"fork": True}, {"author": "someone-else"}],
    ids=["draft", "fork", "another login"],
)
async def test_one_that_is_not_the_homes_to_land_is_left_alone(agent, out, over):
    out["command"] = ("pdm run test", None)
    _reading(agent, _pr(prechecked=False, checks="none", **over))
    await _pass(agent)
    assert _names(out) == []


async def test_an_unserved_repo_is_left_alone(agent, out, monkeypatch):
    monkeypatch.setattr(seams, "unserved", lambda r, but=(): ["no ledger"])
    _reading(agent, _pr())
    await _pass(agent)
    assert _names(out) == []


async def test_a_head_the_verdict_does_not_pass_is_refused_and_never_prechecked(agent, out):
    out["command"] = ("pdm run test", None)
    out["verdict"] = (False, "its commit's subject does not name a number write")
    _reading(agent, _pr(prechecked=False, checks="none"))
    await _pass(agent)
    assert _names(out) == []
    assert (_entry(agent)["verdict"], _entry(agent)["why"]) == ("refused", out["verdict"][1])


async def test_a_refused_head_is_not_gated_again_and_a_new_head_starts_afresh(agent, out):
    out["gate"] = {"verdict": "fail", "failed": ["review"]}
    _reading(agent, _pr())
    await _pass(agent)
    await _pass(agent)
    assert _names(out) == ["gate"] and _entry(agent)["verdict"] == "refused"
    _reading(agent, _pr(head="b" * 40), numbers=_entry(agent))
    out["gate"], out["head"] = {"verdict": "pass"}, ("b" * 40, "open")
    await _pass(agent)
    assert _entry(agent)["verdict"] == "merged"


async def test_a_refused_merge_stays_open_and_is_counted_to_error(agent, out):
    out["land"] = "the required status check cadence/precheck is missing"
    _reading(agent, _pr())
    for _ in range(sync.SYNC_TRIES):
        await _pass(agent)
    assert _names(out).count("land") == sync.SYNC_TRIES and "drop" not in _names(out)
    assert _entry(agent)["verdict"] == "error"


async def test_the_entry_goes_when_no_pull_request_of_the_branch_is_open(agent, out):
    _reading(agent, numbers={"head": HEAD, "verdict": "refused"})
    await _pass(agent)
    assert _entry(agent) == {}


async def test_the_one_just_written_is_merged_at_once_with_no_precheck_and_no_gate(agent, out):
    out["command"] = ("pdm run test", None)
    _reading(agent)
    await agent._numbers_merge_written(ROOT, numbering.Given(7, HEAD, "numbers: opened"))
    assert out["calls"] == [("merge", 7, HEAD), ("drop",)]


async def test_a_merge_that_fails_on_the_one_just_written_closes_nothing(agent, out):
    out["land"] = "Pull request is not mergeable"
    _reading(agent)
    await agent._numbers_merge_written(ROOT, numbering.Given(7, HEAD, "numbers: opened"))
    assert _names(out) == ["merge"]


async def test_a_status_that_cannot_be_written_still_has_the_merge_asked_for(agent, tmp_path, monkeypatch):
    root = _make(tmp_path, monkeypatch, 'precheck = "true"\n')
    monkeypatch.setenv("FAKE_GH_STATUS", "fail")
    given = numbering.give(root, _ids())
    asked = []
    monkeypatch.setattr(sync, "merge", lambda *a: asked.append(a) or "the status is required")
    await agent._numbers_merge_written(str(root), given)
    assert asked == [(str(root), given.pr, given.head)]


def test_a_numbers_precheck_run_is_counted_in_its_own_entry(monkeypatch):
    run = {"pid": 1, "pr": 7, "sha": HEAD}
    monkeypatch.setattr(promote, "precheck_pr_bound", lambda *a: None)
    monkeypatch.setattr(promote, "precheck_pr_run", lambda repo: run)
    monkeypatch.setattr(promote, "_going", lambda f: False)
    monkeypatch.setattr(promote, "_write", lambda path, f: None)
    pr = _pr(prechecked=False, checks="none")
    book: dict = {}
    sync_book: dict = {}
    assert sync.tend_precheck("/r", "r", [pr], sync_book, "2026-11-05T00:00:00Z") is None and not sync_book
    assert sync.tend_precheck("/r", "r", [pr], sync_book, "2026-11-05T00:00:00Z", numbers=book) == "7"
    assert book["7"]["tries"] == 1 and not sync_book
    assert pr["branch"] == reports.NUMBERS_BRANCH
    # its own pass counts it, so a lifts precheck does not wait behind the sync pass for it
    assert not sync.uncounted("r", [pr], {})
    assert sync.uncounted("r", [{**pr, "branch": "bump/x"}], {})


async def test_a_give_takes_its_ids_from_the_home(agent, monkeypatch):
    async def td_next(repo="", count=1, branch="", caller=None):
        return {"reserved": True, "ids": [f"TD-{40 + n}" for n in range(count)], "id_take": "n1", "why": ""}

    monkeypatch.setattr(agent, "rpc_td_next", td_next)
    reserve = agent._numbers_reserve(ROOT)
    assert await asyncio.to_thread(reserve, 2) == [("TD-40", "n1"), ("TD-41", "n1")]

    async def refused(**kw):
        return {"reserved": False, "ids": [], "why": "no"}

    monkeypatch.setattr(agent, "rpc_td_next", refused)
    with pytest.raises(gatesweep.SweepError, match="no id was given"):
        await asyncio.to_thread(agent._numbers_reserve(ROOT), 1)


async def test_the_pass_gives_a_waiting_file_a_number_and_merges_it(agent, repo, monkeypatch):
    merged: list[int] = []
    ids = _ids()

    async def merge(root, got):
        merged.append(got.pr)

    async def td_next(repo="", count=1, branch="", caller=None):
        return {"reserved": True, "ids": [t for t, _ in ids(count)], "id_take": None, "why": ""}

    monkeypatch.setattr(gatesweep, "eligible", lambda root: (True, None))
    monkeypatch.setattr(agent, "rpc_td_next", td_next)
    monkeypatch.setattr(agent, "_numbers_merge_written", merge)
    agent._repos = {str(repo): {}}
    await agent._numbers_give(str(repo))
    assert merged == [1] and ids.taken == [40]


async def test_a_give_that_failed_is_not_tried_again_on_the_same_main(agent, repo, monkeypatch):
    tried: list[int] = []

    async def td_next(repo="", count=1, branch="", caller=None):
        tried.append(count)
        return {"reserved": False, "ids": [], "why": "the counter is unread"}

    monkeypatch.setattr(gatesweep, "eligible", lambda root: (True, None))
    monkeypatch.setattr(agent, "rpc_td_next", td_next)
    agent._repos = {str(repo): {}}
    await agent._numbers_give(str(repo))
    await agent._numbers_give(str(repo))
    assert tried == [1]
