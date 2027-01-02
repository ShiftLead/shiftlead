"""`ao stage end` (design §4.9c, §4.7, TD-2050): each outcome refused when its fact does not hold and taken when it
does, one holder, a repeat answered with where the entry went, and limits and the cap going to the person."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import importlib
import json
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from homes_stub import NoHomes

from sessionorc import agent_stage, identity, modes, reports
from sessionorc.agent_common import RpcError
from sessionorc.agent_ids import IdsMixin
from shiftlead import flow3, stage_end
from shiftlead.stage_end import PullRequest, Refused, end
from shiftlead.stagerecord import new_record

ME = "ao-repo-build-td-7"
HEAD = "a" * 40
FLOW = {
    "format": 3,
    "name": "t",
    "max-moves": 25,
    "stages": [
        {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "review"},
        {
            "name": "Review",
            "does": "review",
            "model": "sonnet",
            "ship": {"to": "merge", "refused": {"to": "build", "limit": 3}},
            "changes-wanted": {"to": "build", "limit": 3},
        },
    ],
}


class Store:
    """The record in memory: the git store is `test_stagerecord`'s."""

    def __init__(self, record):
        self.record = record
        self.intent = None
        self.writes = 0

    def locked(self):
        import threading

        return threading.RLock()

    def entry(self, _tid):
        import copy

        return copy.deepcopy(self.record)

    def put_entry(self, record, _why, **_kw):
        self.record = record
        self.writes += 1

    def links(self, record, head=None):
        self.linked = head
        return [f"Pull request #{record['pr']}"] if record.get("pr") else []

    def fallback(self, record, facts, full=None, *, head=None):
        from shiftlead.stagerecord import fallback_parts

        self.linked = head  # the head the question's links are read at (TD-3412)
        return fallback_parts(record, facts, full)

    def record_intent(self, tid, person, ask, context, answers, *, blocked=None, base=None, parts=None):
        base["intent"] = {"person": person, "ask": ask, "context": context, "answers": dict(answers), "parts": parts}
        base["blocked"] = blocked
        self.put_entry(base, "intent")
        self.intent = base["intent"]
        return base


@dataclass
class Fake:
    pr: PullRequest | None = None
    local: str = HEAD
    fetched: str = HEAD
    on: str = "td7-thing"
    posted: list = field(default_factory=list)

    def branch(self):
        return self.on

    def worktree_head(self):
        return self.local

    def fetched_head(self, _branch):
        return self.fetched

    def text_at(self, _path, _ref):
        return None

    def pull_request(self, _branch, _number):
        return self.pr

    def post_review(self, number, body):
        self.posted.append((number, body))


def _pr(**kw) -> PullRequest:
    base = {
        "number": 9,
        "head": HEAD,
        "branch": "td7-thing",
        "state": "OPEN",
        "fork": False,
        "precheck": True,
        "files": ("src/x.py", "docs/ledger/archive/TD-7.md"),
    }
    return PullRequest(**{**base, **kw})


def _store(stage="build", **kw) -> Store:
    return Store({**new_record("TD-7", "t", stage, holder=ME), **kw})


def _end(store, outcome, reason="", facts=None, doc=FLOW, caller=ME, counts=None):
    return end(store, "TD-7", caller, outcome, reason, doc, facts or Fake(_pr()), "paul", review_counts=counts)


def test_work_pushed_is_taken_and_writes_the_branch_and_pull_request():
    store = _store()
    got = _end(store, "work-pushed")
    assert got == {"entry": "TD-7", "outcome": "work-pushed", "went": "review", "repeat": False}
    r = store.record
    assert (r["stage"], r["holder"], r["branch"], r["pr"], r["moves"]) == ("review", None, "td7-thing", 9, 1)
    assert r["counts"] == {"build:work-pushed": 1} and r["history"][-1]["by"] == ME


@pytest.mark.parametrize(
    ("facts", "words"),
    [
        (Fake(None), "no open pull request"),
        (Fake(_pr(), local="b" * 40), "push your work"),
        (Fake(_pr(precheck=False)), "precheck"),
        (Fake(_pr(files=("src/x.py",))), "does not archive"),
        (Fake(_pr(state="CLOSED")), "not open"),
        (Fake(_pr(fork=True)), "not open"),
        (Fake(_pr(outside="author m is not the home's")), "#9 is not the org's own: author m is not the home's"),
        (Fake(_pr(outside=reports.LOGIN_UNREAD)), "^the home's login is unread: try again$"),
        (Fake(_pr(), on="some-branch"), "does not name"),
    ],
)
def test_work_pushed_is_refused_when_its_fact_does_not_hold(facts, words):
    store = _store()
    with pytest.raises(Refused, match=words):
        _end(store, "work-pushed", facts=facts)
    assert store.writes == 0 and store.record["holder"] == ME


def test_a_build_whose_next_is_a_build_may_end_red_and_unarchived():
    doc = {
        **FLOW,
        "stages": [
            {"name": "Tests", "does": "build", "model": "opus", "takes": "any", "work-pushed": "build"},
            {"name": "Build", "does": "build", "model": "opus", "work-pushed": "person"},
        ],
    }
    store = _store("tests")
    assert _end(store, "work-pushed", facts=Fake(_pr(precheck=False, files=())), doc=doc)["went"] == "build"


def test_a_design_stage_whose_next_is_a_build_still_needs_a_green_precheck():
    doc = {
        **FLOW,
        "stages": [
            {"name": "Design", "does": "design", "model": "opus", "takes": "any", "work-pushed": "build"},
            {"name": "Build", "does": "build", "model": "opus", "work-pushed": "person"},
        ],
    }
    with pytest.raises(Refused, match="precheck"):
        _end(_store("design"), "work-pushed", facts=Fake(_pr(precheck=False)), doc=doc)


def test_ship_records_the_verdict_posts_the_comment_and_marks_merging():
    store = _store("review", branch="td7-thing", pr=9)
    facts = Fake(_pr())
    assert _end(store, "ship", facts=facts)["went"] == "merge"
    r = store.record
    assert r["waits"] == "merging" and r["merging"] == {"head": HEAD, "stage": "review", "outcome": "ship"}
    assert r["verdicts"]["review"] == {"head": HEAD, "stage": "review", "outcome": "ship", "pr": 9}
    assert facts.posted[0][1].startswith("cadence-review: SHIP · sonnet · code · 0 findings")
    assert r["history"][-1]["findings"] == {"all": 0, "blocking": 0}, "a ship given no counts reads 0 for both"


def test_ship_is_refused_when_the_head_moved_since_it_was_read():
    store = _store("review", branch="td7-thing", pr=9)
    facts = Fake(_pr(), fetched="c" * 40)
    with pytest.raises(Refused, match="read again"):
        _end(store, "ship", facts=facts)
    assert not facts.posted and store.writes == 0


def test_changes_wanted_needs_a_reason_and_posts_a_block():
    store = _store("review", branch="td7-thing", pr=9)
    with pytest.raises(Refused, match="needs --reason"):
        _end(store, "changes-wanted")
    facts = Fake(_pr())
    assert _end(store, "changes-wanted", "the test is wrong", facts=facts, counts=(4, 2))["went"] == "build"
    assert facts.posted[0][1].startswith("cadence-review: BLOCK · sonnet · code · 4 findings")
    assert store.record["history"][-1]["findings"] == {"all": 4, "blocking": 2}, "the row's count is the comment's"
    assert "the test is wrong" in facts.posted[0][1]


def test_changes_wanted_is_taken_when_the_head_moved_since_it_was_read():
    store = _store("review", branch="td7-thing", pr=9)
    facts = Fake(_pr(), fetched="d" * 40)
    got = _end(store, "changes-wanted", "the test is wrong", facts=facts, counts=(1, 1))
    assert got["went"] == "build", "only ship needs it"
    assert facts.posted[0][1].startswith("cadence-review: BLOCK · sonnet · code · 1 findings")
    assert store.record["verdicts"]["review"]["head"] == "d" * 40, "the verdict names the head the review read"


@pytest.mark.parametrize("outcome", ["not-needed", "design-needs-changing", "other"])
def test_a_reasoned_outcome_needs_its_reason(outcome):
    with pytest.raises(Refused, match="needs --reason"):
        _end(_store(), outcome)


def test_an_outcome_of_another_kind_is_refused():
    with pytest.raises(Refused, match="not an outcome of a build stage"):
        _end(_store(), "ship")
    with pytest.raises(Refused, match="not an outcome"):
        _end(_store(), "nothing-found", "x")


def test_a_call_from_a_session_that_is_not_the_holder_is_refused():
    store = _store()
    with pytest.raises(Refused, match="this entry is not yours"):
        _end(store, "work-pushed", caller="someone-else")
    assert store.writes == 0


def test_a_repeated_call_is_answered_with_where_the_entry_went():
    store = _store()
    _end(store, "work-pushed")
    writes = store.writes
    got = _end(store, "work-pushed")
    assert got["repeat"] is True and got["went"] == "review" and store.writes == writes


def test_a_limits_fourth_move_goes_to_the_person_with_carry_on():
    store = _store("review", branch="td7-thing", pr=9, counts={"review:changes-wanted": 3}, moves=6)
    got = _end(store, "changes-wanted", "still wrong", facts=Fake(_pr()))
    assert got["went"] == "person"
    r = store.record
    assert r["stage"] == "review" and r["moves"] == 6
    assert r["blocked"] == {"to": "build", "count": "review:changes-wanted"}
    assert store.intent["answers"][stage_end.CARRY_ON] == {"blocked": True}


def test_the_26th_move_at_a_cap_of_25_goes_to_the_person():
    store = _store(moves=25)
    assert _end(store, "work-pushed")["went"] == "person"
    assert store.record["blocked"]["cap"] is True and store.record["moves"] == 25
    store = _store(moves=24)
    assert _end(store, "work-pushed")["went"] == "review" and store.record["moves"] == 25


def test_not_needed_offers_archive_and_build_it_anyway():
    store = _store()
    assert _end(store, "not-needed", "already done", facts=Fake(None))["went"] == "person"
    answers = store.intent["answers"]
    assert answers[stage_end.ARCHIVE] == {"archive": True} and answers[stage_end.BUILD_ANYWAY] == "build"
    assert store.intent["context"] == "already done"
    parts = store.intent["parts"]  # the home wrote it: the fallback's parts, the reason in full (TD-3412)
    assert parts["about"].startswith("No session wrote this question") and parts["full"] == "already done"
    assert parts["recommend"] is None and parts["by"] is None


def test_a_question_an_end_raises_links_what_the_pull_requests_head_holds():
    # §4.9c *What the item holds*: the synopsis link is read at the head, on every path a session's end reaches the
    # person by: a limit after a pushed head, and an outcome that reads no pull request, at the branch as fetched
    store = _store(moves=25)
    assert _end(store, "work-pushed")["went"] == "person" and store.linked == HEAD
    store = _store(branch="td7-thing")
    assert _end(store, "not-needed", "done", facts=Fake(_pr(), fetched="f" * 40))["went"] == "person"
    assert store.linked == "f" * 40
    store = _store()  # no branch and no pull request: nothing to read, so no synopsis link
    assert _end(store, "not-needed", "done", facts=Fake(None))["went"] == "person" and store.linked is None


@pytest.mark.parametrize(
    ("branch", "held"),
    [("td7-thing", True), ("TD-7-x", True), ("td-007", False), ("td70-x", False), ("td7-td8", False), ("x", False)],
)
def test_a_branch_names_its_entry_alone_by_the_match_the_offer_uses(branch, held):
    store = _store()
    facts = Fake(pr=_pr(branch=branch), on=branch)
    if held:
        assert _end(store, "work-pushed", facts=facts)["went"] == "review"
    else:
        with pytest.raises(Refused, match="does not name"):
            _end(store, "work-pushed", facts=facts)


def _git(cwd, *args):
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(cwd), *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def test_a_siblings_push_does_not_move_what_a_reviewers_worktree_fetched(tmp_path):
    origin, builder, reviewer = tmp_path / "origin.git", tmp_path / "builder", tmp_path / "reviewer"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(builder))
    _git(builder, "checkout", "-q", "-b", "td-7")
    _git(builder, "commit", "-q", "--allow-empty", "-m", "A")
    a = _git(builder, "rev-parse", "HEAD")
    _git(builder, "push", "-q", "origin", "td-7")
    _git(builder, "worktree", "add", "-q", "--detach", str(reviewer), a)
    facts = stage_end.ForgeFacts(reviewer)
    assert facts.fetched_head("td-7") is None  # this worktree has fetched nothing yet
    _git(reviewer, "fetch", "-q", "origin")  # a plain fetch: its FETCH_HEAD has a line per branch
    assert facts.fetched_head("td-7") == a
    assert facts.fetched_head("td") is None
    _git(builder, "commit", "-q", "--allow-empty", "-m", "B")
    b = _git(builder, "rev-parse", "HEAD")
    _git(builder, "push", "-q", "origin", "td-7")
    assert _git(reviewer, "rev-parse", "refs/remotes/origin/td-7") == b  # the shared ref moved
    assert facts.fetched_head("td-7") == a


# -- a review's counts (§4.9c *A review counts its findings*, TD-2159) ----------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "n", "m", "words"),
    [
        ("work-pushed", 1, None, "a review's"),
        ("other", 0, None, "a review's"),
        ("nothing-found", 2, None, "a review's"),
        ("closed-unmerged", 1, 0, "a review's"),
        ("changes-wanted", None, None, "at least 1"),
        ("changes-wanted", 3, None, "at least 1"),
        ("changes-wanted", 3, 0, "at least 1"),
        ("ship", 2, 1, "is changes-wanted"),
        ("ship", None, 0, "needs --findings"),
        ("changes-wanted", None, 1, "needs --findings"),
        ("changes-wanted", 1, 2, "more than --findings"),
        ("ship", -1, None, "0 or more"),
    ],
)
def test_a_reviews_counts_are_refused_where_they_do_not_hold(outcome, n, m, words):
    with pytest.raises(Refused, match=words):
        stage_end.counts(outcome, n, m)


@pytest.mark.parametrize(
    ("outcome", "n", "m", "want"),
    [
        ("ship", None, None, (0, 0)),
        ("ship", 3, None, (3, 0)),
        ("ship", 3, 0, (3, 0)),
        ("changes-wanted", 3, 1, (3, 1)),
        ("changes-wanted", 2, 2, (2, 2)),
        ("work-pushed", None, None, None),
        ("other", None, None, None),
    ],
)
def test_a_reviews_counts_are_read_where_they_hold(outcome, n, m, want):
    assert stage_end.counts(outcome, n, m) == want


class _NoRoute:
    """A store whose flow, and every route, fails the test: a refused count is refused before any of them."""

    def __init__(self, root):
        pass

    def locked(self):
        return contextlib.nullcontext()

    def flow(self, team):
        pytest.fail("a refused count reached the flow")


def test_a_call_whose_write_found_the_branch_moved_is_answered_to_run_again(monkeypatch, tmp_path):
    """§4.9c (TD-2586): the end's write found the state branch moved since its span read it; nothing was written."""
    from shiftlead.stagerecord import StateMoved

    def moved(*_a, **_k):
        raise StateMoved()

    monkeypatch.setattr(stage_end, "StageStore", _NoRoute)
    monkeypatch.setattr(stage_end, "_call", moved)
    got = stage_end.call(
        root=str(tmp_path), directory=str(tmp_path), team="t", tid="TD-7", caller=ME, outcome="work-pushed", reason="x"
    )
    assert "moved" in got["refused"] and "run `ao stage end` again" in got["refused"]


@pytest.mark.parametrize(
    ("tid", "outcome", "kw"),
    [
        ("TD-7", "work-pushed", {"findings": 1}),
        ("TD-7", "changes-wanted", {}),
        ("TD-7", "ship", {"findings": 2, "blocking": 1}),
        ("pr:41", "work-pushed", {"findings": 0}),
        ("board:1a2b3c4d", "changes-wanted", {"findings": 2, "blocking": 0}),
        ("audit:t/docs", "nothing-found", {"findings": 1}),
        ("audit:t/docs", "findings-filed", {"blocking": 1}),
    ],
)
def test_the_call_refuses_a_bad_count_before_any_route_so_nothing_is_posted(monkeypatch, tmp_path, tid, outcome, kw):
    from shiftlead import stage_audit_end, stage_job_end

    monkeypatch.setattr(stage_end, "StageStore", _NoRoute)
    monkeypatch.setattr(stage_audit_end, "end_audit", lambda *a, **k: pytest.fail("the audit route was taken"))
    monkeypatch.setattr(stage_job_end, "end_job", lambda *a, **k: pytest.fail("the job route was taken"))
    monkeypatch.setattr(stage_end, "end", lambda *a, **k: pytest.fail("the entry route was taken"))
    got = stage_end.call(
        root=str(tmp_path), directory=str(tmp_path), team="t", tid=tid, caller=ME, outcome=outcome, reason="x", **kw
    )
    assert "refused" in got


@pytest.mark.parametrize(
    ("tid", "kw", "want"),
    [
        ("TD-7", {"findings": 3}, (3, 0)),
        ("TD-7", {}, (0, 0)),
        ("pr:41", {"findings": 5, "blocking": 0}, (5, 0)),
    ],
)
def test_the_call_hands_each_route_the_counts_it_read(monkeypatch, tmp_path, tid, kw, want):
    from shiftlead import stage_job_end

    seen = {}

    class _Flow(_NoRoute):
        def flow(self, team):
            return "format: 3\nname: t\nstages: []\n"

    def entry_end(*a, review_counts, **k):
        seen["counts"] = review_counts
        return {"entry": tid}

    def job_end(*a, review_counts, **k):
        seen["counts"] = review_counts
        return {"entry": tid}

    monkeypatch.setattr(stage_end, "StageStore", _Flow)
    monkeypatch.setattr(stage_end, "_person_of", lambda root: "paul")
    monkeypatch.setattr(stage_end, "end", entry_end)
    monkeypatch.setattr(stage_job_end, "end_job", job_end)
    stage_end.call(
        root=str(tmp_path), directory=str(tmp_path), team="t", tid=tid, caller=ME, outcome="ship", reason="", **kw
    )
    assert seen["counts"] == want


def test_the_call_hands_an_entrys_end_the_callers_record_and_spend_reader(monkeypatch, tmp_path):
    seen = {}

    class _Flow(_NoRoute):
        def flow(self, team):
            return "format: 3\nname: t\nstages: []\n"

    monkeypatch.setattr(stage_end, "StageStore", _Flow)
    monkeypatch.setattr(stage_end, "_person_of", lambda root: "paul")
    monkeypatch.setattr(stage_end, "end", lambda *a, **k: seen.update(k) or {"entry": "TD-7"})
    session = {"model": "claude-opus-5-5", "tool": "claude-code"}

    def spent():
        return {"claude-opus-5-5": {"turns": 3}}

    stage_end.call(
        root=str(tmp_path),
        directory=str(tmp_path),
        team="t",
        tid="TD-7",
        caller=ME,
        outcome="work-pushed",
        reason="",
        session=session,
        spent=spent,
    )
    assert seen["session"] is session, "the caller's record fields reach the entry's row's run (§4.9c)"
    assert seen["spent"] is spent, "the caller's spend reader reaches the entry's row's run (§4.9c)"


def test_a_repeated_ship_is_answered_as_the_first_with_its_changed_counts_ignored():
    store = _store("review", branch="td7-thing", pr=9)
    facts = Fake(_pr())
    _end(store, "ship", facts=facts, counts=(2, 0))
    writes = store.writes
    got = _end(store, "ship", facts=facts, counts=(7, 0))
    assert got["repeat"] is True and got["went"] == "merge" and store.writes == writes
    assert len(facts.posted) == 1 and store.record["history"][-1]["findings"] == {"all": 2, "blocking": 0}


def test_only_a_reviews_row_carries_findings():
    store = _store()
    _end(store, "work-pushed")
    assert "findings" not in store.record["history"][-1]


def test_a_review_stage_is_told_the_counts_and_its_brief_names_them():
    from shiftlead import stage_start

    work = stage_start.Work(entry="TD-7")
    review = stage_start.told(FLOW["stages"][1], "review", work, adds_review=False)
    assert '`ao stage end <outcome> [--reason "…"] [--findings <n> [--blocking <m>]]`' in review
    assert "--findings <n>" in review and "--blocking <m>" in review
    build = stage_start.told(FLOW["stages"][0], "build", work, adds_review=False)
    assert "--findings" not in build, "a build stage's session is told no count"
    brief = (Path(stage_start.__file__).parent / "briefs" / "standard" / "review.md").read_text()
    assert "--findings <n>" in brief and "--blocking <m>" in brief


def test_the_command_sends_the_counts_and_leaves_out_those_not_given(monkeypatch):
    from shiftlead import cli

    sent = []
    monkeypatch.setenv("SHIFTLEAD_SESSION", ME)
    monkeypatch.setattr(cli, "_own_session", lambda args: ME)
    monkeypatch.setattr(
        cli, "call_sync", lambda method, **kw: sent.append(kw) or {"entry": "TD-7", "outcome": "ship", "went": "merge"}
    )
    parser = cli.build_parser()
    for argv in (["stage", "end", "ship", "--findings", "3"], ["stage", "end", "ship"]):
        args = parser.parse_args(argv)
        assert args.fn(args) == 0
    assert (sent[0]["findings"], sent[0]["blocking"]) == (3, None)
    assert (sent[1]["findings"], sent[1]["blocking"]) == (None, None)


def test_the_host_agent_passes_the_counts_to_the_body(monkeypatch):
    got = {}
    body = SimpleNamespace(call=lambda **kw: got.update(kw) or {"entry": "TD-7", "went": "build"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    s = _node_session()
    s.lane = ["TD-7"]
    agent = _NodeAgent(s, NODE_READING)
    asyncio.run(agent.rpc_stage_end(ME, "changes-wanted", reason="x", caller=f"{ME}@node", findings=3, blocking=1))
    assert (got["findings"], got["blocking"]) == (3, 1)


# -- the host agent's layer ------------------------------------------------------------------------------------------


class _Session:
    id = ME
    host = "here"
    repo = "/repo"
    dir = "/repo/wt"
    team = "t"
    lane: ClassVar[list[str]] = ["TD-7"]
    progress: ClassVar[list] = []
    model = "claude-opus-5-5"
    adapter = "claude-code"
    tool_version = "2.3.1"
    created = "2026-11-25T10:00:00Z"
    person_asks = 2


@pytest.fixture(autouse=True)
def _origin(monkeypatch):
    """Every checkout these agents place an end in reads as one origin (`_stage_end_pool`)."""
    monkeypatch.setattr(agent_stage.gatesweep, "origin_url", lambda _root: "git@github.com:o/r.git")


class _Agent(NoHomes, agent_stage.StageMixin, IdsMixin):
    host = "here"
    _repos: ClassVar[dict] = {}

    def __init__(self, s=None):
        self.s = s or _Session()

    def _find(self, _sid):
        return self.s

    def _is_self(self, s, caller):
        return caller == s.id

    def _address(self, s):
        return s.id

    def _claim_repo(self, _s):
        return "r"

    def _live_claims(self, ref=None, repo=""):
        return iter(())

    def _outside(self, _root, _pr):
        return None


def test_only_the_session_itself_ends_its_stage(monkeypatch):
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: pytest.fail("the body was reached"))
    with pytest.raises(RpcError, match="not yours"):
        asyncio.run(_Agent().rpc_stage_end(ME, "work-pushed", caller="someone-else"))


class _NodeAgent(_Agent):
    """The home, with a node whose worktree reads as `reading` and a registry holding `/home-checkout`."""

    def __init__(self, s, reading):
        super().__init__(s)
        self.reading = reading
        self.asked: list = []
        self.reported: list = []

    def _address(self, s):
        return f"{s.id}@{s.host}"

    def _is_self(self, s, caller):
        return caller == self._address(s)

    async def _ask_node(self, host, method, **params):
        self.asked.append((host, method, params))
        return self.reading

    async def _ids_repo(self, want, _by):
        if want != "o/r":
            raise RpcError(f"no registered checkout has the origin {want!r}")
        return "/home-checkout", want, "r"

    async def rpc_progress(self, id, **kw):
        self.reported.append((id, kw))
        return {}


def _node_session():
    s = _Session()
    s.host = "node"
    s.repo, s.dir = "/node/repo", "/node/repo/wt"
    s.progress = [SimpleNamespace(ref="TD-7", status="claimed")]
    return s


NODE_READING = {"branch": "td7-x", "head": "a" * 40, "fetched": {"td7-x": "b" * 40}, "origin": "git@github.com:o/r.git"}


def test_a_session_on_a_node_ends_its_stage_with_its_own_worktrees_facts(monkeypatch):
    got = {}
    body = SimpleNamespace(call=lambda **kw: got.update(kw) or {"entry": "TD-7", "went": "review"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    agent = _NodeAgent(_node_session(), NODE_READING)
    asyncio.run(agent.rpc_stage_end(ME, "work-pushed", caller=f"{ME}@node"))
    assert agent.asked == [("node", "stage_worktree", {"dir": "/node/repo/wt"})]
    assert got["root"] == "/home-checkout" and got["seen"] == NODE_READING and got["caller"] == f"{ME}@node"
    assert got["session"] == {
        "model": "claude-opus-5-5",
        "tool": "claude-code",
        "tool_version": "2.3.1",
        "login": None,
        "login_moves": None,
        "created": "2026-11-25T10:00:00Z",
        "person_asks": 2,
    }
    mine = {"claude-opus-5-5": {"turns": 3, "figure": 1.5}}
    theirs = {"claude-sonnet-4-6": {"turns": 9, "figure": 4.0}}
    agent._seats = {"days": {"2026-11-25": {ME: {"models": mine}, "somebody-else": {"models": theirs}}}}
    spent = got["spent"]()
    assert set(spent) == {"claude-opus-5-5"} and spent["claude-opus-5-5"]["turns"] == 3, (
        "the node's session's spend is read by its bare id from the home's seat ledger, and no other session's"
    )
    assert agent.reported == [(f"{ME}@node", {"ref": "TD-7", "status": "done", "caller": f"{ME}@node"})]


def test_node_facts_are_the_nodes_reading_and_the_forge_is_asked_from_the_homes_checkout():
    facts = stage_end.NodeFacts("/home-checkout", NODE_READING)
    assert facts.branch() == "td7-x" and facts.worktree_head() == "a" * 40
    assert facts.fetched_head("td7-x") == "b" * 40 and facts.fetched_head("other") is None
    assert facts.directory == "/home-checkout"


def test_a_worktree_reading_holds_what_the_home_checks(tmp_path):
    work = tmp_path / "w"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(work)]
    work.mkdir()
    for args in (["init", "-q", "-b", "td7-x"], ["commit", "-q", "--allow-empty", "-m", "c"]):
        subprocess.run([*git, *args], check=True)
    subprocess.run([*git, "remote", "add", "origin", "git@github.com:o/r.git"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    (work / ".git" / "FETCH_HEAD").write_text(f"{'c' * 40}\t\tbranch 'td7-x' of github.com:o/r\n", encoding="utf-8")
    assert stage_end.worktree_reading(str(work)) == {
        "branch": "td7-x",
        "head": head,
        "fetched": {"td7-x": "c" * 40},
        "origin": "git@github.com:o/r.git",
    }


@pytest.mark.parametrize(
    ("reading", "words"),
    [
        ({"refused": "the session's worktree could not be read: try again"}, "could not be read"),
        ({**NODE_READING, "origin": None}, "no origin"),
        ({**NODE_READING, "origin": "git@github.com:someone/else.git"}, "no registered checkout"),
        (None, "no reading"),
    ],
)
def test_a_node_session_the_home_cannot_place_is_refused_in_words(monkeypatch, reading, words):
    body = SimpleNamespace(call=lambda **_kw: pytest.fail("the body was reached"))
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    with pytest.raises(RpcError, match=words):
        asyncio.run(_NodeAgent(_node_session(), reading).rpc_stage_end(ME, "work-pushed", caller=f"{ME}@node"))


def test_a_refusal_from_the_body_is_the_calls_error(monkeypatch):
    body = SimpleNamespace(call=lambda **_kw: {"refused": "the precheck is not green"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    with pytest.raises(RpcError, match="precheck"):
        asyncio.run(_Agent().rpc_stage_end(ME, "work-pushed", caller=ME))


def test_a_stage_module_that_will_not_load_refuses_the_call_and_nothing_more(monkeypatch):
    def broken():
        raise ImportError("no")

    ep = SimpleNamespace(name=agent_stage.NAME, load=broken)
    monkeypatch.setattr(agent_stage, "entry_points", lambda group: [ep] if group == agent_stage.GROUP else [])
    with pytest.raises(RpcError, match="could not be loaded"):
        agent_stage.stage_calls()
    monkeypatch.setattr(agent_stage, "entry_points", lambda group: [])
    with pytest.raises(RpcError, match="no shiftlead.home_calls"):
        agent_stage.stage_calls()


def test_every_home_call_in_pyproject_resolves():
    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    group = data["project"]["entry-points"][agent_stage.GROUP]
    assert agent_stage.NAME in group
    assert agent_stage.FLOW in group
    for target in group.values():
        assert callable(importlib.import_module(target).call)
    assert callable(importlib.import_module(group[agent_stage.NAME]).show)


def test_stage_show_from_a_persons_shell_reads_the_named_entry_of_a_registered_repo(monkeypatch):
    seen = {}
    body = SimpleNamespace(show=lambda **kw: seen.update(kw) or {"id": kw["tid"]})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    monkeypatch.setattr("sessionorc.agent._registered_checkout", lambda r: Path(r) if r == "/repo" else None)
    assert asyncio.run(_Agent().rpc_stage_show(entry="TD-7", repo="/repo")) == {"id": "TD-7"}
    assert seen == {"root": "/repo", "tid": "TD-7", "closed": False}
    for kw in ({"entry": "TD-7", "repo": "/elsewhere"}, {"repo": "/repo"}):
        with pytest.raises(RpcError, match="registered repo"):
            asyncio.run(_Agent().rpc_stage_show(**kw))
    assert "stage_show" in identity.READS


def test_stage_show_closed_reads_the_named_entrys_copies(monkeypatch):
    seen = {}
    body = SimpleNamespace(show=lambda **kw: seen.update(kw) or {"entry": kw["tid"], "closed": []})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    monkeypatch.setattr("sessionorc.agent._registered_checkout", lambda r: Path(r))
    got = asyncio.run(_Agent().rpc_stage_show(entry="TD-7", repo="/repo", closed=True))
    assert got == {"entry": "TD-7", "closed": []} and seen["closed"] is True
    with pytest.raises(RpcError, match="name the entry"):
        asyncio.run(_Agent().rpc_stage_show(repo="/repo", closed=True))


def test_a_stage_end_is_refused_offline_and_its_show_too():
    for method in ("stage_end", "stage_show"):
        said = modes.offline_refusal(method, ME, {"id": ME}, host="node", home="home", records={})
        assert said and "unreachable" in said
    assert "stage_end" not in modes.PERSON_NODE_BOUND


def test_a_review_comment_is_skipped_only_when_it_is_the_latest(monkeypatch):
    facts = stage_end.ForgeFacts("/nowhere")
    calls: list[tuple] = []
    ship, block = "cadence-review: SHIP · a", "cadence-review: BLOCK · b"

    def gh(*args):
        calls.append(args)
        return json.dumps({"comments": [{"body": ship}, {"body": block}, {"body": "a remark"}]})

    monkeypatch.setattr(facts, "_gh", gh)
    facts.post_review(9, block)
    assert len(calls) == 1
    facts.post_review(9, ship)  # an earlier SHIP under a later BLOCK is posted again
    assert calls[-1][:3] == ("pr", "comment", "9")


def test_closing_a_pull_request_touches_no_local_git_and_deletes_its_branch_on_the_forge(monkeypatch, caplog):
    """`gh pr close --delete-branch` inside the repo checks out the default branch and deletes the local branch first,
    which fails where a worktree holds either (TD-3039): the close and the delete are the forge's alone."""
    facts = stage_end.ForgeFacts("/nowhere")
    calls: list[tuple] = []
    said: list[str] = []

    def answer(*a):
        calls.append(a)
        return json.dumps({"comments": [{"body": b} for b in said]}) if a[:2] == ("pr", "view") else ""

    monkeypatch.setattr(facts, "_gh", answer)
    monkeypatch.setattr(facts, "_git", lambda *a: pytest.fail(f"git {a} run on a close"))
    facts.close_pull_request(77, "closed by the home", "audit/core/docs-audit-1")
    calls.pop(0)  # its comments, read first
    assert [c[:3] for c in calls] == [("pr", "comment", "77"), ("pr", "close", "77"), ("api", "-X", "DELETE")]
    assert calls[1] == ("pr", "close", "77"), "no --delete-branch"
    assert calls[2][3] == "repos/{owner}/{repo}/git/refs/heads/audit/core/docs-audit-1"

    def gh(*a):
        calls.append(a)
        if a[0] == "api":
            raise stage_end.Refused("the forge did not answer (Reference does not exist): try again")
        return answer(*a) if calls.pop() else ""

    monkeypatch.setattr(facts, "_gh", gh)
    calls.clear()
    facts.close_pull_request(78, "closed by the home", "gone")  # a failed delete after the close refuses nothing
    assert [c[:2] for c in calls] == [("pr", "view"), ("pr", "comment"), ("pr", "close"), ("api", "-X")]
    said.append("closed by the home")  # a close tried again after its comment landed posts no second one
    calls.clear()
    facts.close_pull_request(78, "closed by the home", "gone")
    assert [c[:2] for c in calls] == [("pr", "view"), ("pr", "close"), ("api", "-X")]
    assert "#78 is closed but its branch gone was not deleted" in caplog.text


# what `gh pr view --json` offers in gh 2.46.0, of the fields a read here could want: it has no `baseRefOid`
GH_FIELDS = frozenset(
    {
        "additions",
        "assignees",
        "author",
        "autoMergeRequest",
        "baseRefName",
        "body",
        "changedFiles",
        "closed",
        "closedAt",
        "comments",
        "commits",
        "createdAt",
        "deletions",
        "files",
        "headRefName",
        "headRefOid",
        "headRepository",
        "headRepositoryOwner",
        "id",
        "isCrossRepository",
        "isDraft",
        "labels",
        "latestReviews",
        "mergeCommit",
        "mergeStateStatus",
        "mergeable",
        "mergedAt",
        "mergedBy",
        "number",
        "reviewDecision",
        "reviews",
        "state",
        "statusCheckRollup",
        "title",
        "updatedAt",
        "url",
    }
)


def _real_fields(a: tuple) -> None:
    """Refuse a `--json` field the installed gh does not have, as gh does (TD-3531)."""
    if "--json" in a and (unknown := set(a[a.index("--json") + 1].split(",")) - GH_FIELDS):
        raise stage_end.Refused(f'the forge did not answer (Unknown JSON field: "{min(unknown)}"): try again')


def _too_large(monkeypatch, facts, listed: list[str], calls: list | None = None) -> None:
    """A forge that refuses the diff as too large and lists a pull request's files by REST (TD-3531)."""

    def gh(*a, **_kw):
        if calls is not None:
            calls.append(a)
        _real_fields(a)
        if a[:2] == ("pr", "diff"):
            raise stage_end.Refused("the forge did not answer (PullRequest.diff too_large): try again")
        if a[0] == "api":
            return "".join(f"{f}\n" for f in listed)
        files = [{"path": f} for f in listed[: stage_end.FILES_CAP]]
        row = {"number": 9, "headRefOid": HEAD, "state": "CLOSED", "files": files}
        return json.dumps([row] if a[:2] == ("pr", "list") else row)

    monkeypatch.setattr(facts, "_gh", gh)


@pytest.mark.parametrize("count", [100, 301, 2999])
def test_every_file_is_read_where_the_forge_refuses_the_diff(monkeypatch, count):
    facts = stage_end.ForgeFacts("/nowhere")
    listed = [f"f{i}.py" for i in range(count)]
    calls: list = []
    _too_large(monkeypatch, facts, listed, calls)
    assert facts.pull_request(None, 9).files == tuple(listed)
    assert [c[1] for c in calls if c[0] == "api"] == ["repos/{owner}/{repo}/pulls/9/files?per_page=100"]
    assert "--paginate" in calls[-1]
    assert facts.pull_request("build-td-9", None).files == tuple(listed), "found by its branch too"


def _git_repo(tmp_path, count: int) -> tuple[Path, str, str]:
    """A clone of a bare origin whose branch changes `count` files on a base that has since moved on."""
    origin, work, clone = tmp_path / "origin.git", tmp_path / "work", tmp_path / "clone"
    run = functools.partial(subprocess.run, check=True, capture_output=True, text=True)
    run(["git", "init", "--bare", "-b", "main", str(origin)])
    run(["git", "clone", str(origin), str(work)])

    def git(*a):
        return run(["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@t", *a]).stdout.strip()

    def commit(name: str) -> str:
        git("add", "-A")
        git("commit", "-m", name)
        return git("rev-parse", "HEAD")

    (work / "a").write_text("a")
    commit("root")
    git("push", "origin", "HEAD:main")
    run(["git", "clone", str(origin), str(clone)])
    git("checkout", "-b", "big")
    for i in range(count):
        (work / f"f{i:04}").write_text(str(i))
    head = commit("big")
    git("push", "origin", "big")
    git("checkout", "main")
    (work / "elsewhere").write_text("x")
    base = commit("main moved")
    git("push", "origin", "main")
    return clone, base, head


def test_a_list_the_forge_cuts_short_is_read_from_git(monkeypatch, tmp_path):
    monkeypatch.setattr(stage_end, "REST_FILES_CAP", 100)
    clone, base, head = _git_repo(tmp_path, 120)
    facts = stage_end.ForgeFacts(clone)
    fetch_head = clone / ".git" / "FETCH_HEAD"
    fetch_head.write_text("what the session fetched\n")
    row = {"number": 9, "headRefOid": head, "files": [{"path": "x"}] * stage_end.FILES_CAP}
    listed = "".join(f"f{i:04}\n" for i in range(100))
    monkeypatch.setattr(facts, "_gh", lambda *a, **_kw: f"{base}\n" if ".base.sha" in a else listed)
    assert facts._files(row) == tuple(f"f{i:04}" for i in range(120)), "every file, none of the base's own"
    assert fetch_head.read_text() == "what the session fetched\n"


def test_files_of_reads_a_cut_list_from_git_both_names_of_a_rename(monkeypatch, tmp_path):
    clone, base, head = _git_repo(tmp_path, 3)
    facts = stage_end.ForgeFacts(clone)
    monkeypatch.setattr(stage_end.held, "paged_files", lambda *_a: stage_end.held.FILES_CUT)
    monkeypatch.setattr(facts, "_gh", lambda *a, **_kw: f"{base}\n" if ".base.sha" in a else f"{head}\n")
    calls: list = []
    real = subprocess.run
    monkeypatch.setattr(stage_end.subprocess, "run", lambda a, **kw: calls.append(a) or real(a, **kw))
    assert facts.files_of(9) == [f"f{i:04}" for i in range(3)]
    assert "--no-renames" in calls[-1], "a carry job's check counts a renamed file's old name"


def test_a_cut_list_git_cannot_complete_is_refused_naming_the_limit(monkeypatch, tmp_path):
    facts = stage_end.ForgeFacts(tmp_path)  # no repository: the fetch fails
    row = {"number": 9, "headRefOid": HEAD, "files": [{"path": "x"}] * stage_end.FILES_CAP}
    listed = "".join(f"f{i}\n" for i in range(stage_end.REST_FILES_CAP))
    monkeypatch.setattr(facts, "_gh", lambda *a, **_kw: "b" * 40 if ".base.sha" in a else listed)
    said = r"more files than the forge lists \(3000\).*git fetch: .*person merges it by hand"
    with pytest.raises(stage_end.Refused, match=said):
        facts._files(row)


@pytest.mark.parametrize(
    ("fails", "limit"), [("files?per_page=100", "100 files or more"), (".base.sha", "more files than the forge lists")]
)
def test_a_long_list_the_forge_does_not_answer_for_is_refused_naming_the_limit(monkeypatch, fails, limit):
    facts = stage_end.ForgeFacts("/nowhere")
    row = {"number": 9, "headRefOid": HEAD, "files": [{"path": "x"}] * stage_end.FILES_CAP}

    def gh(*a, **_kw):
        if any(fails in x for x in a):
            raise stage_end.Refused("the forge could not be asked: try again")
        return "".join(f"f{i}\n" for i in range(stage_end.REST_FILES_CAP))

    monkeypatch.setattr(facts, "_gh", gh)
    said = rf"{limit}.*\(the forge could not be asked\): try again.*person merges it by hand"
    with pytest.raises(stage_end.Refused, match=said):
        facts._files(row)


def test_the_state_of_a_too_large_pull_request_reads_no_files(monkeypatch):
    facts = stage_end.ForgeFacts("/nowhere")
    calls: list = []
    _too_large(monkeypatch, facts, [f"f{i}" for i in range(4000)], calls)
    assert facts.pull_state(None, 9) == (9, HEAD, "CLOSED")
    assert [c[:2] for c in calls] == [("pr", "view")] and "files" not in calls[0][-1]


def test_the_forge_facts_read_one_open_pull_request_of_this_repo(monkeypatch):
    row = {
        "number": 9,
        "headRefOid": HEAD,
        "headRefName": "td7-thing",
        "state": "OPEN",
        "isCrossRepository": False,
        "statusCheckRollup": [{"context": "cadence/precheck", "state": "SUCCESS"}],
        "files": [{"path": "docs/ledger/archive/TD-7.md"}],
    }
    fork = {**row, "number": 10, "isCrossRepository": True}
    facts = stage_end.ForgeFacts("/nowhere")
    monkeypatch.setattr(facts, "_gh", lambda *_a: json.dumps([row, fork]))
    pr = facts.pull_request("td7-thing", None)
    assert (pr.number, pr.precheck, pr.files) == (9, True, ("docs/ledger/archive/TD-7.md",))
    monkeypatch.setattr(facts, "_gh", lambda *_a: json.dumps([{**row, "statusCheckRollup": []}]))
    assert facts.pull_request("td7-thing", None).precheck is False
    monkeypatch.setattr(facts, "_gh", lambda *_a: "[]")
    assert facts.pull_request("td7-thing", None) is None


def test_the_forge_facts_say_whose_a_pull_request_is_by_the_homes_word(monkeypatch):
    """TD-3150: its author read with it and judged by what the home hands down, a node's session's too; with no word
    of the home's it is not known, so no end takes it."""
    row = {"number": 9, "headRefOid": HEAD, "headRefName": "td7-thing", "state": "OPEN", "author": {"login": "m"}}

    def whose(pr):
        return reports.outside(pr, "home", {10})

    for facts, want in (
        (stage_end.ForgeFacts("/nowhere", whose), "author m is not the home's"),
        (stage_end.NodeFacts("/nowhere", {}, whose), "author m is not the home's"),
        (stage_end.ForgeFacts("/nowhere"), reports.LOGIN_UNREAD),
    ):
        monkeypatch.setattr(facts, "_gh", lambda *a: json.dumps(row))
        pr = facts.pull_request(None, 9)
        assert (pr.author, pr.outside) == ("m", want)
    facts = stage_end.ForgeFacts("/nowhere", whose)
    monkeypatch.setattr(facts, "_gh", lambda *a: json.dumps({**row, "number": 10}))
    assert facts.pull_request(None, 10).outside is None, "handed over: the org's own"


@pytest.mark.parametrize("ref", ["board:1a2b3c4d", "pr:41", "audit:t/docs"])
def test_a_jobs_or_an_audits_session_ends_with_the_reference_it_holds_and_its_claim_released(monkeypatch, ref):
    got = {}
    body = SimpleNamespace(call=lambda **kw: got.update(kw) or {"entry": ref, "went": "done"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    s = _node_session()
    s.lane = [ref]
    s.progress = [SimpleNamespace(ref=ref, status="claimed")]
    agent = _NodeAgent(s, NODE_READING)
    asyncio.run(agent.rpc_stage_end(ME, "nothing-found", reason="looked", caller=f"{ME}@node"))
    assert got["tid"] == ref and got["outcome"] == "nothing-found" and got["reason"] == "looked"
    assert agent.reported == [(f"{ME}@node", {"ref": ref, "status": "done", "caller": f"{ME}@node"})]


@pytest.mark.parametrize("lane", [["board:xyz"], ["pr:0"], ["audit:t"], ["#41"], ["board:1a2b3c4d", "TD-7"], []])
def test_a_lane_holding_no_one_stage_job_or_audit_is_refused(monkeypatch, lane):
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: pytest.fail("the body was reached"))
    s = _Session()
    s.lane = lane
    with pytest.raises(RpcError, match="holds no stage"):
        asyncio.run(_Agent(s).rpc_stage_end(ME, "work-pushed", caller=ME))


def test_stage_show_reads_an_entrys_record_alone(monkeypatch):
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: pytest.fail("the body was reached"))
    s = _Session()
    s.lane = ["audit:t/docs"]
    with pytest.raises(RpcError, match="holds no stage"):
        asyncio.run(_Agent(s).rpc_stage_show(ME))


# `check-waits`: a live check's pull request that leaves its entry open behind a blocker (§4.9c *A live check under a
# flow*, TD-2120)
BASE_SHA = "main"
LIVE = "## TD-7: A check\n\n**Priority:** Low\n**Kind:** live-check #40\n**Blocked by:** {blocked}\n\n**Why:** It.\n"
DECIDE = (
    "## Is it right?\n\n**Kind:** decide\n**Added:** 2026-11-20\n**Context:** TD-7 decision (paul)\n"
    "**Due:** 2026-11-30\n**Answers:** Yes | Not yet\n**Lifts:** Yes\n"
)
ITEM = "2026-11-20-0123abcd.md"


@dataclass
class Checked(Fake):
    """A forge with the entry's file on the default branch and at the pull request's head, and the board there."""

    files: dict = field(default_factory=dict)  # (path, ref) -> text

    def text_at(self, path, ref):
        return self.files.get((path, ref))

    def names_at(self, path, ref):
        return [p.rpartition("/")[2] for (p, r) in self.files if r == ref and p.rpartition("/")[0] == path]


def _waits(blocked="TD-8", *, base_kind="live-check #40", files=None, board=None, extra=None, **pr):
    at = {
        ("docs/ledger/TD-7.md", BASE_SHA): LIVE.format(blocked="").replace("live-check #40", base_kind),
        ("docs/ledger/TD-7.md", HEAD): LIVE.format(blocked=blocked),
        ("docs/ledger/TD-8.md", HEAD): "## TD-8: The fix\n\n**Priority:** Low\n\n**Why:** It.\n",
    }
    if board is not None:
        at[(f"docs/user_attention/{ITEM}", HEAD)] = board
    at.update(extra or {})
    got = _pr(files=files or ("docs/ledger/TD-7.md", "docs/ledger/TD-8.md"), base=BASE_SHA, **pr)
    return Checked(got, files=at)


def test_check_waits_on_a_live_check_behind_an_open_entry_goes_to_merge_past_review_and_marks_the_record():
    store = _store()
    got = _end(store, "check-waits", "TD-8 says what is wrong", _waits())
    assert got["went"] == "merge"
    record = store.record
    assert (record["waits"], record["check_waits"], record["pr"]) == ("merging", 9, 9)
    assert record["merging"] == {"head": HEAD, "stage": "build", "outcome": "check-waits"}


@pytest.mark.parametrize(
    ("blocked", "board", "extra"),
    [
        ("until 2999-01-01", None, None),
        (
            "event (live-2)",
            None,
            {
                ("docs/ledger/TD-7.md", HEAD): LIVE.format(blocked="event (live-2)")
                + "\n**Event (live-2):** The build is live.\n"
            },
        ),
        ("decision (paul)", DECIDE, None),
    ],
)
def test_check_waits_takes_each_gate_that_holds(blocked, board, extra):
    store = _store()
    got = _end(store, "check-waits", "waits", _waits(blocked, board=board, extra=extra))
    assert got["went"] == "merge" and store.record["check_waits"] == 9


@pytest.mark.parametrize(
    ("blocked", "board"),
    [
        ("TD-9", None),  # an id whose entry is archived: no file at the head
        ("until 2000-01-01", None),  # a reached day
        ("event (live-2)", None),  # an event with no section
        ("decision (paul)", None),  # a decision with no board item
        ("decision (paul)", DECIDE.replace("TD-7 decision", "TD-70 decision")),  # its item names another entry
        ("", None),  # nothing added at all
    ],
)
def test_check_waits_is_refused_where_the_head_adds_no_blocker_that_holds(blocked, board):
    store = _store()
    with pytest.raises(Refused, match="adds no blocker that holds"):
        _end(store, "check-waits", "waits", _waits(blocked, board=board))
    assert store.writes == 0


def test_a_blocker_the_default_branch_already_holds_is_not_added():
    facts = _waits("TD-8")
    facts.files[("docs/ledger/TD-7.md", BASE_SHA)] = LIVE.format(blocked="TD-8")
    with pytest.raises(Refused, match="adds no blocker that holds"):
        _end(_store(), "check-waits", "waits", facts)


@pytest.mark.parametrize(
    ("over", "said"),
    [
        ({"base_kind": "build"}, "is not a live check"),
        ({"files": ("docs/ledger/TD-7.md", "src/x.py")}, "changes src/x.py, outside the ledger and the board"),
        ({"files": ("docs/ledger/archive/TD-7.md",)}, "archives TD-7: a check that holds ends with work-pushed"),
        ({"precheck": False}, "precheck is not green"),
    ],
)
def test_check_waits_is_refused_on_a_build_entry_an_archive_a_code_file_and_a_red_precheck(over, said):
    store = _store()
    with pytest.raises(Refused, match=said):
        _end(store, "check-waits", "waits", _waits(**over))
    assert store.writes == 0


@pytest.mark.parametrize(
    ("verdict", "went"),
    [({"outcome": "ship"}, "review"), ({"outcome": "changes-wanted"}, "review"), ({"passed": True}, "merge")],
)
def test_check_waits_on_a_pull_request_a_review_stage_has_read_goes_by_work_pusheds_road(verdict, went):
    store = _store(pr=9, branch="td7-thing", verdicts={"review": {"head": HEAD, **verdict}})
    assert _end(store, "check-waits", "waits", _waits())["went"] == went
    assert store.record["check_waits"] == 9 and store.record["build_waits"] is None


def test_check_waits_is_no_review_stages_outcome():
    store = _store("review")
    with pytest.raises(Refused, match="is not an outcome of a review stage"):
        _end(store, "check-waits", "waits", _waits())


def test_check_waits_needs_a_reason():
    with pytest.raises(Refused, match="needs --reason"):
        _end(_store(), "check-waits", "", _waits())


def test_check_waits_is_a_fixed_move_back_to_its_stage_three_times_on_a_refused_merge():
    build = FLOW["stages"][0]
    assert stage_end.destination(build, "check-waits") == {"to": "merge", "refused": {"to": "build", "limit": 3}}


def test_any_other_outcome_clears_the_check_waits_mark():
    store = _store(check_waits=9)
    _end(store, "other", "something else")
    assert store.record["check_waits"] is None


def test_closed_unmerged_is_refused_from_a_stages_session():
    store = _store()
    with pytest.raises(Refused, match="closed-unmerged ends a pull request's job alone"):
        _end(store, "closed-unmerged", "closed it")
    assert store.record["holder"] == ME


SESSION = {
    "model": "claude-opus-5-5",
    "tool": "claude-code",
    "tool_version": "2.3.1",
    "login": None,
    "login_moves": None,
    "created": "2026-11-25T10:00:00Z",
    "person_asks": 1,
}
BEFORE = {"opus": {"input": 10, "output": 5, "turns": 2, "unweighed": 0, "figure": {"≈$": 0.5}}}
NOW = {
    "opus": {"input": 25, "output": 9, "turns": 5, "unweighed": 1, "figure": {"≈$": 1.25}},
    "haiku": {"input": 3, "output": 1, "turns": 1, "unweighed": 0, "figure": {"$": 0.01}},
}


def _end_run(store, outcome="work-pushed", reason="", *, session=SESSION, spent=lambda: NOW, caller=ME, **kw):
    return end(store, "TD-7", caller, outcome, reason, FLOW, Fake(_pr()), "paul", session=session, spent=spent, **kw)


def test_an_accepted_end_leaves_the_holders_run_on_its_row():
    store = _store(flow_hash="f" * 64, spent_before={ME: BEFORE}, team="t")
    _end_run(store)
    run = store.record["history"][-1]["run"]
    assert {k: run[k] for k in ("session", "team", "flow", "flow_hash", "spent_before")} == {
        "session": ME,
        "team": "t",
        "flow": "t",
        "flow_hash": "f" * 64,
        "spent_before": BEFORE,
    }
    assert (run["model"], run["tool"], run["tool_version"], run["started"], run["asks"]) == (
        "claude-opus-5-5",
        "claude-code",
        "2.3.1",
        "2026-11-25T10:00:00Z",
        1,
    )
    assert run["login"] is None and run["login_moves"] is None and run["ended"]
    assert run["models"] == {
        "haiku": {"input": 3, "output": 1, "turns": 1, "unweighed": 0, "figure": {"$": 0.01}},
        "opus": {"input": 15, "output": 4, "turns": 3, "unweighed": 1, "figure": {"≈$": 0.75}},
    }


def test_a_node_holders_run_names_its_bare_session_id():
    store = _store(holder=f"{ME}@node", spent_before={ME: BEFORE})
    _end_run(store, caller=f"{ME}@node")
    run = store.record["history"][-1]["run"]
    assert run["session"] == ME and run["spent_before"] == BEFORE and run["models"] is not None


def _boom():
    raise OSError("the seat ledger is gone")


@pytest.mark.parametrize(
    ("kw", "before"),
    [
        ({}, None),  # no value at the offer: the run's spend unknown
        ({"spent": _boom}, BEFORE),  # the end-side reading raises
        ({"spent": None}, BEFORE),  # no reader
    ],
)
def test_a_row_whose_spend_cannot_be_taken_is_written_with_models_null(kw, before):
    store = _store(spent_before={ME: before} if before else {})
    assert _end_run(store, **kw)["went"] == "review"
    run = store.record["history"][-1]["run"]
    assert run["models"] is None and run["spent_before"] == before


def test_a_blocked_move_keeps_its_blocked_on_its_row():
    store = _store("review", branch="td7-thing", pr=9, counts={"review:changes-wanted": 3}, moves=6)
    _end_run(store, "changes-wanted", "still wrong")
    row = store.record["history"][-1]
    assert row["blocked"] == {"to": "build", "count": "review:changes-wanted"} == store.record["blocked"]
    assert "run" in row


@pytest.mark.parametrize(
    ("after", "went"),
    [
        ({"waits": "merging"}, "merge"),
        ({"waits": "parts"}, "merge"),
        ({"waits": "person"}, "person"),
        ({"closed_at": "2026-11-25T12:00:00Z"}, "done"),
        ({"stage": "build"}, "build"),  # re-entered by the home
    ],
)
def test_a_retry_after_a_home_row_is_answered_with_where_the_entry_is_now(after, went):
    store = _store()
    _end_run(store)
    writes = store.writes
    store.record["history"].append({"from": "review", "outcome": "ended", "by": "home", "to": "review"})
    store.record.update(after)
    got = _end_run(store)
    assert got["repeat"] is True and got["went"] == went and store.writes == writes


def test_a_later_runs_session_under_the_same_id_is_not_taken_for_the_holder():
    store = _store()
    _end_run(store)
    with pytest.raises(Refused, match="not yours"):
        _end_run(store, session={**SESSION, "created": "2026-11-26T09:00:00Z"})


def test_a_retry_whose_last_row_has_no_run_is_matched_on_its_by():
    store = _store()
    _end(store, "work-pushed")
    store.record["history"][-1].pop("run", None)
    assert _end_run(store, session={**SESSION, "created": "another"})["repeat"] is True


def test_a_retry_after_the_persons_answer_row_is_still_refused():
    store = _store()
    _end_run(store)
    store.record["history"].append({"from": "review", "outcome": "answer", "by": "paul", "to": "review"})
    with pytest.raises(Refused, match="not yours"):
        _end_run(store)


def test_ao_stage_show_closed_names_the_entry_and_asks_for_its_copies(monkeypatch, capsys):
    """`ao stage show --closed TD-n` (§4.7, TD-2160): the named entry's closed copies; with no entry it is refused."""
    from shiftlead import cli

    calls = []
    monkeypatch.setattr(cli, "call_sync", lambda rpc, **kw: calls.append((rpc, kw)) or {"entry": "TD-7", "closed": []})
    monkeypatch.setenv("SHIFTLEAD_SESSION", ME)
    assert cli.main(["stage", "show", "--closed", "td-7"]) == 0
    assert calls == [("stage_show", {"id": ME, "entry": "TD-7", "closed": True})]
    assert json.loads(capsys.readouterr().out) == {"entry": "TD-7", "closed": []}
    assert cli.main(["stage", "show", "--closed"]) == 2 and len(calls) == 1
    assert cli.main(["stage", "show"]) == 0 and calls[-1] == ("stage_show", {"id": ME, "entry": None})


# -- an end between an offer's create and its record (§4.9c act 5, TD-2587) -------------------------------------------


def _leased(store, outcome="work-pushed", caller=ME, leased=True):
    return end(store, "TD-7", caller, outcome, "", FLOW, Fake(_pr()), "paul", leased=leased)


@pytest.mark.parametrize("record", [None, new_record("TD-7", "t", "build")], ids=["absent", "open-holderless"])
def test_an_end_by_the_session_being_created_is_told_to_run_it_again(record):
    store = Store(record)
    with pytest.raises(Refused, match="your start is not recorded yet, run it again"):
        _leased(store)
    assert store.writes == 0


@pytest.mark.parametrize("record", [None, new_record("TD-7", "t", "build")], ids=["absent", "open-holderless"])
def test_an_end_by_a_session_holding_no_live_lease_is_refused_as_today(record):
    with pytest.raises(Refused, match="has no stage record|this entry is not yours") as e:
        _leased(Store(record), leased=False)  # another session, or one whose claim lapsed
    assert "run it again" not in str(e.value)


@pytest.mark.parametrize(
    "kw", [{"waits": "person"}, {"waits": "merging"}, {"closed_at": "2026-11-01T00:00:00Z"}, {"holder": "other"}]
)
def test_an_end_on_a_record_that_waits_is_closed_or_is_held_is_refused_as_today(kw):
    store = Store({**new_record("TD-7", "t", "build"), **kw})
    with pytest.raises(Refused, match="this entry is not yours"):
        _leased(store)
    assert store.writes == 0


def test_a_repeat_of_an_end_already_taken_on_a_holderless_record_answers_as_a_repeat():
    store = _store()
    _end(store, "work-pushed")
    assert store.record["holder"] is None and not store.record.get("waits")  # holderless, waiting on nothing
    got = _leased(store)
    assert got["repeat"] is True and got["went"] == "review" and store.writes == 1


def test_the_call_hands_the_lease_to_each_route(monkeypatch, tmp_path):
    seen = {}

    def fake(_store, tid, *_a, leased=False, **_k):
        seen[tid] = leased
        return {"entry": tid}

    from shiftlead import stage_audit_end, stage_job_end

    monkeypatch.setattr(stage_end, "end", fake)
    monkeypatch.setattr(stage_job_end, "end_job", fake)
    monkeypatch.setattr(stage_audit_end, "end_audit", fake)
    monkeypatch.setattr(stage_end, "_person_of", lambda _root: "paul")
    monkeypatch.setattr(stage_end.StageStore, "flow", lambda _self, _team: "format: 3\nname: t\nstages: []\n")
    for tid in ("TD-7", "board:1a2b3c4d", "audit:t/docs"):
        got = stage_end.call(
            root=str(tmp_path),
            directory=str(tmp_path),
            team="t",
            tid=tid,
            caller=ME,
            outcome="other",
            reason="r",
            leased=True,
        )
        assert got == {"entry": tid}, got
    assert seen == {"TD-7": True, "board:1a2b3c4d": True, "audit:t/docs": True}


def test_the_host_agent_reads_the_callers_own_live_declared_lease():
    now = agent_stage.datetime(2026, 12, 4, 12, 0, tzinfo=agent_stage.UTC)
    fresh, old = "2026-12-04T11:00:00Z", "2026-12-03T23:00:00Z"
    s = _Session()

    def holds(*rows):
        s.progress = [SimpleNamespace(ref=r, status=st, source=so, at=a) for r, st, so, a in rows]
        return agent_stage.own_lease(s, "TD-7", now)

    assert holds(("TD-7", "claimed", "declared", fresh))
    assert not holds(("TD-7", "claimed", "declared", old))  # lapsed: past its twelve hours
    assert not holds(("TD-7", "done", "declared", fresh))
    assert not holds(("TD-7", "claimed", "derived", fresh))
    assert not holds(("TD-8", "claimed", "declared", fresh))


def test_the_host_agent_hands_the_body_its_lease(monkeypatch):
    got = {}
    body = SimpleNamespace(call=lambda **kw: got.update(kw) or {"entry": "TD-7", "went": "build"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    monkeypatch.setattr(agent_stage, "own_lease", lambda s, ref: ref == "TD-7")
    asyncio.run(_Agent().rpc_stage_end(ME, "work-pushed", caller=ME))
    assert got["leased"] is True


def test_the_host_agent_hands_the_body_what_other_sessions_of_the_repo_claim(monkeypatch):
    got = {}
    body = SimpleNamespace(call=lambda **kw: got.update(kw) or {"entry": "TD-7", "went": "build"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    agent = _Agent()
    mine, theirs = SimpleNamespace(id=ME), SimpleNamespace(id="ao-r-other")
    agent._live_claims = lambda ref=None, repo="": iter([(mine, "TD-7", ""), (theirs, "TD-9", "")])
    asyncio.run(agent.rpc_stage_end(ME, "work-pushed", caller=ME))
    assert got["claimed"] == ("TD-9",)


def test_an_end_runs_on_a_thread_of_its_origins_own_and_never_on_the_default_pool(monkeypatch):
    import threading

    names = []

    def body(**_kw):
        names.append(threading.current_thread().name)
        return {"entry": "TD-7", "went": "build"}

    monkeypatch.setattr(agent_stage, "stage_calls", lambda: SimpleNamespace(call=body))
    agent = _Agent()

    async def run():
        await agent.rpc_stage_end(ME, "work-pushed", caller=ME)
        one = await agent._stage_end_pool("/repo")
        same = await agent._stage_end_pool("/repo")
        return one, same

    one, same = asyncio.run(run())
    assert names and names[0].startswith("stage-end") and one is same


def test_ends_of_two_origins_take_two_threads_and_one_origins_are_taken_one_after_another(monkeypatch):
    urls = {"/a": "git@github.com:o/a.git", "/a2": "https://github.com/o/a", "/b": "git@github.com:o/b.git"}
    monkeypatch.setattr(agent_stage.gatesweep, "origin_url", lambda root: urls[root])
    agent = _Agent()

    async def pools():
        return [await agent._stage_end_pool(r) for r in ("/a", "/a2", "/b")]

    a, a2, b = asyncio.run(pools())
    assert a is a2 and a is not b and a._max_workers == 1  # ssh and https of one origin are one key


def test_an_end_the_home_cannot_place_is_refused_with_the_reason(monkeypatch):
    monkeypatch.setattr(agent_stage.gatesweep, "origin_url", lambda _root: "")
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: SimpleNamespace(call=lambda **_: pytest.fail("reached")))
    with pytest.raises(RpcError, match="cannot place this end: /repo has no origin"):
        asyncio.run(_Agent().rpc_stage_end(ME, "work-pushed", caller=ME))


def test_many_ends_waiting_on_one_repos_lock_leave_the_default_pool_free(monkeypatch):
    """More ends waiting than the default pool has threads: a create's call on the default pool still goes on."""
    import threading

    gate = threading.Event()
    waiting = []

    def body(**_kw):
        waiting.append(1)
        gate.wait(10)  # as an end waits for the repo's lock while a create holds the pass
        return {"entry": "TD-7", "went": "build"}

    monkeypatch.setattr(agent_stage, "stage_calls", lambda: SimpleNamespace(call=body))
    agent = _Agent()

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(__import__("concurrent.futures").futures.ThreadPoolExecutor(2))
        ends = [asyncio.create_task(agent.rpc_stage_end(ME, "work-pushed", caller=ME)) for _ in range(6)]
        await asyncio.sleep(0.2)
        created = await asyncio.wait_for(asyncio.to_thread(lambda: "created"), 5)  # the default pool is free
        gate.set()
        await asyncio.gather(*ends)
        return created

    assert asyncio.run(run()) == "created"


def test_an_audits_filing_pull_request_is_read_on_the_forge_with_whose_it_is(tmp_path: Path) -> None:
    """`--filing <n>` reads the pull request on the forge and builds its checked facts from that reading (TD-3038): the
    entries it adds against its base, its head, and whose it is (`not_ours`, TD-3234) — another login's is refused by
    the end, the org's own goes on to the entries it adds."""
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    head = "f" * 40
    reads: list[tuple[str, str]] = []

    class Forge:
        outside: str | None = None

        def pull_request(self, _branch: str | None, number: int | None) -> PullRequest:
            files = ("docs/ledger/TD-1.md", "docs/ledger/TD-2.md")
            return PullRequest(7, head, "f", "OPEN", False, True, files, outside=self.outside)

        def text_at(self, path: str, ref: str) -> str | None:
            reads.append((path, ref))
            return "x" if path == "docs/ledger/TD-2.md" and ref == "main" else None

    forge = Forge()
    forge.outside = "author m is not the home's"
    why, at = stage_end._check_filing(forge, str(tmp_path), None, ["TD-1"], 7, {}, flow3.Batch(15, 3), {"TD-1"}, ())
    assert (why, at) == ("#7 is not the org's own: author m is not the home's", head)
    forge.outside = reports.LOGIN_UNREAD
    why = stage_end._check_filing(forge, str(tmp_path), None, ["TD-1"], 7, {}, flow3.Batch(15, 3), {"TD-1"}, ())[0]
    assert why == f"{reports.LOGIN_UNREAD}: try again"
    forge.outside = None
    why, at = stage_end._check_filing(
        forge, str(tmp_path), None, ["TD-1", "TD-2"], 7, {}, flow3.Batch(15, 3), {"TD-1", "TD-2"}, ()
    )
    assert why == "TD-2: #7 does not add its file" and at == head, "TD-2 is at the base: only TD-1 is added"
    assert ("docs/ledger/TD-2.md", "main") in reads


# -- a moved repo's last step (§4.4b *What finishes an entry's work stays on it*, TD-3598) --------------------

README = "# Ledger\n\nLedgerboard: 4\nPeople: paul\n"
STEPPED = (
    "## TD-7: A build\n\n**Priority:** Low\n**Kind:** {kind}\n**Blocked by:** {blocked}\n\n**Why:** It.\n\n{extra}"
)
LAST = "**Last step:** Deploy the Worker.\n"
NOT_LAST = "**Step:** Deploy the Worker.\n"


def _moved(blocked="step (paul)", extra=LAST, *, readme=README, kind="build", base_blocked="", **pr):
    at = {
        ("docs/ledger/README.md", BASE_SHA): readme,
        ("docs/ledger/TD-7.md", BASE_SHA): STEPPED.format(kind=kind, blocked=base_blocked, extra=""),
        ("docs/ledger/TD-7.md", HEAD): STEPPED.format(kind=kind, blocked=blocked, extra=extra),
    }
    pr = {"files": ("src/x.py", "docs/ledger/TD-7.md"), "base": BASE_SHA, **pr}
    return Checked(_pr(**pr), files=at)


def test_a_moved_repos_build_ends_work_pushed_behind_a_last_step_in_place_of_the_archive():
    store = _store()
    assert _end(store, "work-pushed", facts=_moved())["went"] == "review"
    assert store.record["last_step"] == 9 and store.record["pr"] == 9


@pytest.mark.parametrize(
    ("blocked", "extra", "readme"),
    [
        ("step (paul), TD-8", LAST, README),  # another blocker
        ("step (paul), until 2999-01-01", LAST, README),
        ("step (paul)", NOT_LAST, README),  # a Step that is not the last
        ("step (paul)", "", README),  # no sentence
        ("step (sam)", LAST, README),  # a person the ledger does not name
        ("", LAST, README),  # no gate
        ("step (paul)", LAST, "# Ledger\n\nLedgerboard: 3\nPeople: paul\n"),  # a repo that has not moved
    ],
)
def test_work_pushed_is_refused_as_unarchived_where_the_entry_is_not_left_to_a_last_step_alone(blocked, extra, readme):
    store = _store()
    with pytest.raises(Refused, match="does not archive TD-7"):
        _end(store, "work-pushed", facts=_moved(blocked, extra, readme=readme))
    assert store.writes == 0


def test_a_later_work_pushed_that_archives_clears_the_last_step_mark():
    store = _store(last_step=9)
    _end(store, "work-pushed", facts=_moved(files=("docs/ledger/archive/TD-7.md",)))
    assert store.record["last_step"] is None


@pytest.mark.parametrize(
    ("blocked", "extra"),
    [
        ("step (paul)", LAST + "\n**Answers:** Works | Not right: <what>\n\n**Lifts:** Works\n"),
        ("step (paul)", NOT_LAST),
        ("decision (paul)", "**Ask:** Keep it?\n\n**Answers:** Keep — a | Drop — b\n\n**Lifts:** Keep\n"),
    ],
)
def test_check_waits_in_a_moved_repo_takes_a_persons_gate_with_its_sentence_and_no_board_item(blocked, extra):
    store = _store()
    facts = _moved(blocked, extra, kind="live-check #40", files=("docs/ledger/TD-7.md",))
    assert _end(store, "check-waits", "a look", facts)["went"] == "merge"
    assert store.record["check_waits"] == 9 and store.record["last_step"] is None


@pytest.mark.parametrize(
    ("blocked", "extra"),
    [
        ("step (paul)", ""),
        ("decision (paul)", ""),
        ("decision (paul)", "**Ask:** Keep it?\n"),  # no answer that lifts
        ("step (sam)", LAST),
    ],
)
def test_check_waits_in_a_moved_repo_is_refused_on_a_gate_that_does_not_hold(blocked, extra):
    store = _store()
    facts = _moved(blocked, extra, kind="live-check #40", files=("docs/ledger/TD-7.md",))
    with pytest.raises(Refused, match="with its sentence on the entry"):
        _end(store, "check-waits", "a look", facts)
    assert store.writes == 0


def test_an_old_repos_check_waits_takes_no_step():
    facts = _waits("step (paul)", extra={("docs/ledger/TD-7.md", HEAD): LIVE.format(blocked="step (paul)") + LAST})
    with pytest.raises(Refused, match="with its open `decide` item"):
        _end(_store(), "check-waits", "a look", facts)


# -- who a stage asks (§4.4b *Whose question it is*, TD-4351) --------------------------------------------------

NAMELESS = "# User Attention Board\n\nLedgerboard: 3\n"


def _asking_repo(tmp_path: Path, readme: str, board: str | None) -> Path:
    for rel, text in {"docs/ledger/README.md": readme, "docs/user_attention/README.md": board}.items():
        if text is not None:
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("readme", "board", "asked"),
    [
        (README, NAMELESS, "paul"),
        (README, None, "paul"),  # a moved repo may keep no board
        (README, NAMELESS + "People: sam\n", "paul"),  # the ledger's line counts, not one left on the board
        ("# Ledger\n\nLedgerboard: 3\nPeople: paul\n", NAMELESS + "People: sam\n", "sam"),  # not moved
    ],
)
def test_an_end_that_goes_to_the_person_asks_the_one_the_repos_layout_names(
    monkeypatch, tmp_path, readme, board, asked
):
    root = _asking_repo(tmp_path, readme, board)
    store = _store()
    monkeypatch.setattr(stage_end, "StageStore", lambda _root: store)
    monkeypatch.setattr(store, "flow", lambda _team: json.dumps(FLOW), raising=False)
    monkeypatch.setattr(stage_end, "ForgeFacts", lambda *_a, **_k: Fake(_pr()))
    got = stage_end.call(
        root=str(root),
        directory=str(root),
        team="t",
        tid="TD-7",
        caller=ME,
        outcome="not-needed",
        reason="already done",
    )
    assert got.get("went") == "person", got
    assert store.intent["person"] == asked


@pytest.mark.parametrize(
    ("readme", "board", "why"),
    [
        ("# Ledger\n\nLedgerboard: 4\n", NAMELESS + "People: sam\n", "the repo's ledger names no person to ask"),
        ("# Ledger\n\nLedgerboard: 3\n", NAMELESS, "the repo's board names no person to ask"),
    ],
)
def test_who_to_ask_is_refused_naming_the_file_that_names_nobody(tmp_path, readme, board, why):
    with pytest.raises(Refused, match=why):
        stage_end._person_of(_asking_repo(tmp_path, readme, board))


def test_a_ledger_that_cannot_be_read_is_refused_and_not_read_as_unmoved(tmp_path):
    root = _asking_repo(tmp_path, "", NAMELESS + "People: sam\n")
    (root / "docs/ledger/README.md").write_bytes(b"\xff\xfe\xff")
    with pytest.raises(Refused, match="ledger could not be read"):
        stage_end._person_of(root)
