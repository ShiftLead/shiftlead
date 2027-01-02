"""A design begun after a build starts clean (design §4.9c, TD-3852): when a move sets a build's work aside, what the
move writes, the tick's act over the real state branch and the real ledger writer against a fake forge, and what the
sessions around it are told."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from test_stagerecord import _on_main, repo  # noqa: F401 — the scratch repo, its bare origin and the fake `gh`

from sessionorc import board, reports
from sessionorc.models import Session
from shiftlead import flow3, stage_make, stage_merge, stage_pass, stage_question
from shiftlead.stage_acts import Act, Reading, choose
from shiftlead.stage_end import CARRY_ON, ForgeFacts, PullRequest, Refused, aside_stages, end, sets_aside
from shiftlead.stage_fetch import RepoFacts, SessionsRead, build_live
from shiftlead.stage_make import make, offer, set_aside, sweep_closed
from shiftlead.stage_read import EntryFacts, EntryLedger, ledger_on, reading_on
from shiftlead.stage_start import Work, told
from shiftlead.stage_work import aside_work
from shiftlead.stagerecord import OTHER, StageStore, new_record

WISE = yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8"))
TID = "TD-190"
NOW = datetime(2026, 12, 24, tzinfo=UTC)

# a flow whose design and code share one pull request: a review of the design leads on to a build stage
SHARED = {
    "format": 3,
    "name": "shared",
    "stages": [
        {"name": "design", "does": "design", "model": "opus", "takes": "design-first", "work-pushed": "build"},
        {"name": "build", "does": "build", "model": "sonnet", "takes": "other", "work-pushed": "merge",
         "design-needs-changing": "design"},
    ],
}  # fmt: skip


def record(**over: Any) -> dict[str, Any]:
    return {**new_record(TID, "design-wise", "build"), **over}


# -- when ----------------------------------------------------------------------------------------------------------


def test_design_wise_sends_a_build_back_to_design_and_its_design_merges_by_itself():
    build = next(st for st in WISE["stages"] if st["name"] == "Build")
    assert build["design-needs-changing"] == {"to": "design", "limit": 3}
    assert flow3.merges_alone(WISE, "design")
    assert not flow3.merges_alone(WISE, "build") and not flow3.merges_alone(WISE, "first-read")
    assert not flow3.merges_alone(SHARED, "design")
    answered = {**SHARED["stages"][0], "work-pushed": {"to": "person", "answers": {"Build it": "build"}}}
    assert not flow3.merges_alone({**SHARED, "stages": [answered, SHARED["stages"][1]]}, "design")


def test_the_last_design_or_build_stage_decides():
    assert sets_aside(record(), WISE, "design")
    after_a_review = record(stage="review", history=[{"from": "build", "to": "review"}])
    assert sets_aside(after_a_review, WISE, "design")
    of_a_design = record(stage="first-read", history=[{"from": "build", "to": "design"}, {"from": "design"}])
    assert not sets_aside(of_a_design, WISE, "design")  # a review sending a design back closes nothing
    assert not sets_aside(record(), WISE, "design", live_check=True)
    assert not sets_aside(record(), WISE, "review")
    assert not sets_aside(record(), SHARED, "design")  # one pull request by the flow's own shape
    gone = record(stage="dropped")
    assert sets_aside(gone, WISE, "design") and not sets_aside(gone, WISE, "design", design=True)
    assert "design" in aside_stages(record(), WISE)


# -- the move ------------------------------------------------------------------------------------------------------


class Facts:
    """`ao stage end`'s facts: the entry's `Kind:` on the default branch, nothing else asked."""

    def __init__(self, kind: str = "build") -> None:
        self.kind = kind

    def text_at(self, path: str, ref: str) -> str | None:
        return f"## {TID}: x\n\n**Priority:** Low\n**Kind:** {self.kind}\n**Status:** Open\n\n**Why:** y.\n"

    def names_at(self, path: str, ref: str) -> list[str]:
        return []

    def fetched_head(self, branch: str) -> str | None:
        return None

    def branch(self) -> str | None:
        return None

    def pull_request(self, branch: str | None, number: int | None) -> PullRequest | None:
        return None


class Store:
    def __init__(self, rec: dict[str, Any]) -> None:
        self.rec, self.asked = rec, []

    def entry(self, _tid: str) -> dict[str, Any]:
        return self.rec

    def locked(self):
        from contextlib import nullcontext

        return nullcontext()

    def put_entry(self, rec: dict[str, Any], _why: str, **_kw) -> None:
        self.rec = rec

    def links(self, _record: Any, _head: Any) -> list[str]:
        return []

    def fallback(self, *_a: Any, **_k: Any) -> dict[str, Any]:
        return {}

    def record_intent(self, *a: Any, **_k: Any) -> None:
        self.asked.append(a)


def _end(rec: dict[str, Any], facts: Facts, **kw: Any) -> Store:
    store = Store({**rec, "holder": "me"})
    end(store, TID, "me", "design-needs-changing", "the design misses a case", WISE, facts, "paul", **kw)
    return store


def test_a_build_that_ends_design_needs_changing_marks_the_record_and_asks_nobody():
    got = _end(record(pr=5, branch="td190-x"), Facts()).rec
    assert got["stage"] == "design" and got["waits"] is None
    assert got["set_aside_from"] == {"stage": "build", "reason": "the design misses a case", "closed": []}
    assert (got["pr"], got["branch"]) == (5, "td190-x")


def test_a_live_check_is_refused_with_its_words():
    with pytest.raises(Refused, match="is a live check.*check-waits"):
        _end(record(), Facts(kind="live-check #40"))


def test_the_fourth_asks_and_its_carry_on_says_the_pull_request_is_closed_too():
    store = _end(record(pr=5, counts={"build:design-needs-changing": 3}), Facts())
    answers = store.asked[0][4]
    assert store.rec["stage"] == "build" and "set_aside_from" not in store.rec
    carry = next(a for a, move in answers.items() if move == {"blocked": True})
    assert carry.endswith("its open pull request is closed too")


def test_a_written_question_says_what_closes():
    where = {"to": "person"}
    stopped = {"to": "design", "count": "build:design-needs-changing"}
    c = stage_question.choice(
        record(pr=5), WISE, "build", "design-needs-changing", where, stopped, {}, aside_stages(record(), WISE)
    )
    assert c.closes("design") and c.closes("carry-on") and c.closes("archive") and not c.closes("review")
    assert not replace(c, pr=None).closes("design")


# -- the act ---------------------------------------------------------------------------------------------------------


class Forge:
    """The act's forge: pull requests by number, each `{branch, state, files, author, outside}`."""

    def __init__(self, root: Any, prs: dict[int, dict[str, Any]] | None = None) -> None:
        self.directory, self.prs = str(root), prs or {}
        self.closed: list[tuple[int, str, str]] = []
        self.list_fails = self.files_fail = self.close_fails = False

    def add(self, n: int, *, files: tuple[str, ...] = ("src/x.py",), **over: Any) -> None:
        self.prs[n] = {"branch": f"build-td-190-{n}", "state": "OPEN", "files": list(files), **over}

    def pull_request(self, _branch: Any, n: int) -> PullRequest:
        p = self.prs[n]
        return PullRequest(n, f"head{n}", p["branch"], p["state"], False, True, tuple(p["files"]))

    def open_pull_requests(self) -> list[dict[str, Any]]:
        if self.list_fails:
            raise Refused("the forge did not answer: try again")
        return [
            {"number": n, "branch": p["branch"], "head": f"head{n}", "state": "open", "outside": p.get("outside")}
            for n, p in self.prs.items()
            if p["state"] == "OPEN"
        ]

    def files_of(self, n: int) -> list[str]:
        if self.files_fail:
            raise Refused("files unread")
        return self.prs[n]["files"]

    def close_pull_request(self, n: int, comment: str, branch: str) -> None:
        if self.close_fails:
            raise Refused("the close failed")
        assert self.prs[n]["state"] == "OPEN"
        self.closed.append((n, comment, branch))
        self.prs[n]["state"] = "CLOSED"


def marked(repo: Any, **over: Any) -> StageStore:  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    mark = {"stage": "build", "reason": "the design misses a case", "closed": []}
    rec = record(stage="design", set_aside_from=mark, verdicts={"review": {}})
    store.put_entry({**rec, **over}, "test")
    return store


def act(store: StageStore, forge: Forge, s: Reading | None = None, *, holds: Any = None, jobs: Any = ()) -> Any:
    s = s or Reading()
    chosen = choose(store.entry(TID), s)
    assert chosen is not None and chosen.name == "reconcile"
    return set_aside(store, TID, chosen, s, WISE, forge, holds=holds or (lambda _rows: set()), jobs=jobs)


def test_the_mark_is_acted_on_and_nothing_is_offered_while_it_stands():
    rec = record(stage="design", set_aside_from={"stage": "build", "reason": "r", "closed": []})
    ready = Reading(may_start=True, within_size=True)
    assert choose(rec, ready) == Act("reconcile", "set-aside")
    assert choose(rec, replace(ready, build_live=True)) is None  # the build's session has gone first
    assert choose({**rec, "pr": 4}, replace(ready, pr_state="merged")) == Act("reconcile", "unset-aside")
    assert choose({**rec, "pr": 4}, replace(ready, pr_state="closed")) == Act("reconcile", "set-aside")


def test_the_pull_requests_are_closed_the_entry_made_a_design_and_the_record_cleared(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, files=("src/x.py",))
    forge.add(6, files=("docs/ledger/TD-900.md", "docs/ledger/TD-190.md", "docs/user_attention/a.md"))
    forge.add(7, branch="unrelated-td-900")
    store = marked(repo, pr=5, branch="build-td-190-5")
    assert act(store, forge).made
    assert [(n, b) for n, _, b in forge.closed] == [(5, "build-td-190-5"), (6, "build-td-190-6")]
    assert "design misses a case" in forge.closed[0][1]
    got = store.entry(TID)
    assert "set_aside_from" not in got and got["pr"] is None and got["branch"] is None and got["verdicts"] == {}
    assert [(x["pr"], x["filed"]) for x in got["set_aside"]] == [
        (5, []),
        (6, ["docs/ledger/TD-900.md", "docs/user_attention/a.md"]),
    ]
    text = _on_main(repo, TID)
    assert "**Kind:** design-first" in text and "**Owner:** designer" in text
    assert "back to design from Build: the design misses a case; pull requests #5 and #6 are closed" in text
    assert choose(got, Reading(may_start=True, within_size=True, design=True)) == Act("offer")


def test_a_failed_list_leaves_the_mark_and_the_entry_and_a_later_pass_goes_on(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    forge.list_fails = True
    store = marked(repo)
    before = _on_main(repo, TID)
    got = act(store, forge)
    assert not got.made and "did not answer" in got.why
    assert store.entry(TID)["set_aside_from"] and _on_main(repo, TID) == before and not forge.closed
    forge.list_fails = False
    assert act(store, forge).made and [n for n, *_ in forge.closed] == [5]


def test_a_crash_after_a_close_repeats_no_comment_and_loses_no_number(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    forge.files_fail = True  # the close lands, the write after it does not
    store = marked(repo)
    assert not act(store, forge).made
    assert store.entry(TID)["pr"] == 5 and forge.prs[5]["state"] == "CLOSED"
    forge.files_fail = False
    assert act(store, forge).made and len(forge.closed) == 1
    got = store.entry(TID)
    assert [x["pr"] for x in got["set_aside"]] == [5] and "#5" in _on_main(repo, TID)


def test_a_crash_after_the_entry_edit_adds_no_second_log_line(repo):  # noqa: F811
    store = marked(repo)
    store.design_again(TID, "Build", "why", [5])
    assert store.design_again(TID, "Build", "why", [5]) == {"nothing": True}
    assert _on_main(repo, TID).count("back to design from Build") == 1


def test_a_close_that_fails_leaves_the_mark_and_starts_no_session(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    forge.close_fails = True
    store = marked(repo, pr=5, branch="b")
    got = act(store, forge)
    assert not got.made and got.why == "the close failed" and store.entry(TID)["set_aside_from"]


@pytest.mark.parametrize(
    ("over", "holds", "jobs"),
    [({}, lambda _r: {5}, ()), ({"outside": reports.LOGIN_UNREAD}, None, ()), ({}, lambda _r: None, ())],
)
def test_one_held_or_unread_waits_with_the_mark_standing(repo, over, holds, jobs):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, **over)
    store = marked(repo)
    assert act(store, forge, holds=holds, jobs=jobs).made
    assert store.entry(TID)["set_aside_from"] and not forge.closed


@pytest.mark.parametrize(("over", "jobs"), [({"outside": "author x is not the home's", "author": "x"}, ()), ({}, {5})])
def test_anothers_and_an_open_jobs_are_left_open_and_hold_nothing_up(repo, over, jobs):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, **over)
    store = marked(repo)
    assert act(store, forge, jobs=jobs).made and not forge.closed
    got = store.entry(TID)
    assert "set_aside_from" not in got and got["pr"] is None and got["set_aside"][0]["left"]
    # once its job has ended or it is handed over, the match still passes it over
    row = {"number": 5, "branch": "td-190", "state": "open", "head": "h", "filing_head": "h", "filing": False}
    facts = EntryFacts(TID, "paul", "t", NOW, WISE, ledger=EntryLedger("open"), text="## TD-190: x\n", rows=(row,))
    assert reading_on(got, facts).work.state == "none"
    assert reading_on({**got, "set_aside": []}, facts).work.state == "take"


def test_a_filing_pull_request_is_counted_without_its_files():
    rows = [{"number": 6, "branch": "td-190-filing", "outside": None, "filing": True}]
    assert [a.standing for a in aside_work(TID, rows)] == ["close"]
    skipped = [
        {"number": 1, "branch": "td-190", "fork": True},
        {"number": 2, "branch": "cadence-sync-td-190"},
        {"number": 3, "branch": "td-190-td-900"},
    ]
    assert aside_work(TID, skipped) == [] and aside_work(TID, rows, passed={6}) == []


def test_one_that_merged_first_removes_the_mark_and_puts_the_stage_back(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, state="MERGED")
    store = marked(repo, pr=5, branch="b")
    assert act(store, forge, Reading(pr_state="merged")).made
    got = store.entry(TID)
    assert "set_aside_from" not in got and (got["stage"], got["pr"], got["branch"]) == ("build", 5, "b")
    assert choose(got, Reading(pr_state="merged")) == Act("reconcile", "merged-entry-open")


def test_a_merge_between_the_reading_and_the_close_is_read_by_the_act(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, state="MERGED")
    store = marked(repo, pr=5, branch="b")
    assert act(store, forge, Reading(pr_state="open")).made
    assert store.entry(TID)["stage"] == "build" and not forge.closed


def test_a_filing_pull_request_that_merged_leaves_the_mark_and_the_act_goes_on(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, state="MERGED", files=("docs/ledger/TD-900.md",))
    store = marked(repo, pr=5, branch="b")
    assert act(store, forge, Reading(pr_state="merged")).made
    got = store.entry(TID)
    assert got["set_aside_from"] and got["pr"] is None and got["stage"] == "design"
    assert act(store, forge).made and "set_aside_from" not in store.entry(TID)
    assert "**Kind:** design-first" in _on_main(repo, TID)


def test_one_closed_by_hand_is_listed_with_no_second_close(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, state="CLOSED")
    store = marked(repo, pr=5, branch="b")
    assert act(store, forge, Reading(pr_state="closed")).made and not forge.closed
    assert [x["pr"] for x in store.entry(TID)["set_aside"]] == [5] and "#5" in _on_main(repo, TID)


# -- the person's answer ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("state", "pr"), [("open", 5), ("closed", 5), ("merged", None)])
def test_an_answer_naming_design_marks_the_record_and_keeps_an_unmerged_number(repo, state, pr):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    rec = record(
        stage="review",
        pr=5,
        branch="b",
        waits="person",
        history=[{"from": "build", "to": "review"}],
        answers={"Design it again": "design", OTHER: None},
        asked={"after_merge": True, "nonce": "n"},
    )
    store.put_entry(rec, "test")
    s = Reading(pr_state=state, lifted="Design it again", lifted_for="n")
    assert make(store, TID, choose(store.entry(TID), s), s, WISE, "paul").made
    got = store.entry(TID)
    assert got["stage"] == "design" and got["set_aside_from"]["stage"] == "review" and got["pr"] == pr


# -- the build's session ----------------------------------------------------------------------------------------


def _facts(sessions: dict[str, Session], read_nodes: set[str] = frozenset(), checkouts: Any = None) -> RepoFacts:
    return RepoFacts(
        root="/r", ref="m", read=None, person="p", team="t", now=NOW, doc=WISE,
        seen_by=SessionsRead(sessions, frozenset(read_nodes), frozenset()),
        checkouts=checkouts or {"here": ["/r"]}, local="here",
    )  # fmt: skip


def test_a_live_build_session_or_an_unread_node_holds_the_act():
    s = Session(
        id="build-td-190", name="b", kind="agent", adapter="shell", dir="/r", stage="build", lane=[TID], repo="/r",
        state="idle",
    )  # fmt: skip
    assert build_live(_facts({s.id: s}), TID)
    assert not build_live(_facts({s.id: replace(s, state="exited")}), TID)
    assert not build_live(_facts({s.id: replace(s, stage="review")}), TID)
    assert not build_live(_facts({}), TID)
    assert build_live(_facts({}, checkouts={"here": ["/r"], "n": ["/n"]}), TID)


# -- what is told --------------------------------------------------------------------------------------------------

LISTED = ({"pr": 5, "head": "h", "filed": ["docs/ledger/TD-900.md"]}, {"pr": 7, "left": "x's"})


def _told(kind: str, work: Work) -> str:
    return told({"name": kind, "does": kind, "model": "m"}, kind, work, adds_review=False, aside=True)


def test_each_session_around_a_build_set_aside_is_told_its_part():
    design = _told("design", Work(TID, set_aside=LISTED))
    assert "Pull request #5, closed, keeps what it wrote" in design and "#7 names this entry and is x's" in design
    assert "docs/ledger/TD-900.md" in design and "Carry over what that build changed in this entry's own" in design
    review = _told("review", Work(TID, set_aside=LISTED))
    assert "to be carried here: docs/ledger/TD-900.md, from pull request #5" in review
    build = _told("build", Work(TID, set_aside=LISTED, rebuilt=True))
    assert "Before `design-needs-changing`" in build and "An earlier build of this entry was set aside" in build
    assert "docs/ledger/TD-900.md" in build
    nothing = _told("build", Work(TID, rebuilt=True))
    assert "An earlier build" in nothing and "closed, keeps" not in nothing and "Carry over" not in nothing
    assert "An earlier build" not in _told("build", Work(TID))
    bare = ({"pr": 5, "head": "h", "filed": []},)
    assert "Carry over" in _told("design", Work(TID, set_aside=bare))
    assert "also filed" not in _told("design", Work(TID, set_aside=bare))
    assert "set aside" not in _told("review", Work(TID, set_aside=bare))


def test_the_entry_writer_reads_an_archived_entry_as_gone(repo):  # noqa: F811
    board.archive_entry(repo, TID, "test")
    assert board.design_again(repo, TID, "Build", "why", []) == {"gone": True}


def _offered(store: StageStore, s: Reading) -> Work:
    seen: list[Work] = []

    def start(_key: str, work: Work) -> str:
        seen.append(work)
        return "s2"

    assert offer(store, TID, Act("offer"), s, WISE, start, lambda _h, _t: None, team="t").made
    return seen[0]


def test_from_build_to_design_to_its_end_and_back_to_a_build(repo):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(record(holder="me", pr=5, branch="build-td-190-5", team="t"), "test")
    end(store, TID, "me", "design-needs-changing", "the design misses a case", WISE, Facts(), "paul")
    forge = Forge(repo)
    forge.add(5)
    assert act(store, forge).made
    ready = Reading(may_start=True, within_size=True, design=True)
    work = _offered(store, ready)
    assert work.branch is None and work.pr is None and "misses a case" in str(work.came)
    assert [x["pr"] for x in work.set_aside] == [5]
    # its design merges with a build filed: it waits for its parts, and the last part's merge archives it unasked
    rec = store.entry(TID)
    merged = Reading(pr_state="merged", design=True, had_parts=True, open_parts=1)
    assert choose({**rec, "holder": None, "pr": 9}, merged) == Act("reconcile", "wait-for-parts")
    assert choose({**rec, "waits": "parts", "holder": None}, replace(merged, open_parts=0, pr_state=None)) == Act(
        "reconcile", "archive-design"
    )
    # or the design needed no change: the next build is told to start a new branch
    end(store, TID, "s2", "no-design-needed", "the design holds", WISE, Facts(), "paul")
    work = _offered(store, replace(ready, design=False))
    assert work.rebuilt and work.branch is None and [x["pr"] for x in work.set_aside] == [5]


def test_a_review_offered_after_a_design_is_told_it_reads_one(repo):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(record(holder="me", stage="design", pr=5, branch="design-td-190-5", team="t"), "test")
    ready = Reading(may_start=True, within_size=True, design=True)
    rec = store.entry(TID)
    row = {"from": "design", "outcome": "work-pushed", "to": "first-read"}
    store.put_entry({**rec, "stage": "first-read", "holder": None, "history": [row]}, "test")
    assert _offered(store, ready).design_read


def test_a_crash_between_two_closes_loses_neither(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    forge.add(6, files=("docs/ledger/TD-900.md",))
    store = marked(repo)
    close = forge.close_pull_request

    def once(n: int, comment: str, branch: str) -> None:
        if n == 6 and not getattr(once, "failed", False):
            once.failed = True  # type: ignore[attr-defined]
            raise Refused("died here")
        close(n, comment, branch)

    forge.close_pull_request = once  # type: ignore[method-assign]
    assert not act(store, forge).made
    assert act(store, forge).made and [n for n, *_ in forge.closed] == [5, 6]
    assert [x["pr"] for x in store.entry(TID)["set_aside"]] == [5, 6]
    assert "#5 and #6" in _on_main(repo, TID)


# -- a live check is never one, on any road through an end ----------------------------------------------------------


def _naming_design() -> dict[str, Any]:
    """`design-wise` with Build's `other` and a refused merge after Review naming the design stage."""
    doc = deepcopy(WISE)
    stages = {st["name"]: st for st in doc["stages"]}
    stages["Build"]["other"] = "design"
    stages["Review"]["ship"] = {"to": "merge", "refused": {"to": "design", "limit": 3}}
    return doc


@pytest.mark.parametrize(("kind", "marked_"), [("build", True), ("live-check #40", False)])
def test_an_other_that_names_design_marks_a_build_and_never_a_live_check(kind, marked_):
    store = Store({**record(pr=5, branch="b"), "holder": "me"})
    end(store, TID, "me", "other", "r", _naming_design(), Facts(kind), "paul")
    assert store.rec["stage"] == "design" and bool(store.rec.get("set_aside_from")) is marked_
    assert (store.rec["pr"], store.rec["branch"]) == (5, "b")


@pytest.mark.parametrize(("kind", "closes"), [("build", True), ("live-check #40", False)])
def test_the_question_of_a_live_check_never_says_its_pull_request_closes(kind, closes):
    rec = record(pr=5, branch="b")
    with pytest.raises(Refused) as told_:  # the session's own question: what it is told a move to `design` does
        end(Store({**rec, "holder": "me"}), TID, "me", "other", "r", WISE, Facts(kind), "paul", can_ask=True)
    said = next(x for x in str(told_.value).splitlines() if x.startswith("- `design`:"))
    assert ("#5 is closed too" in said) is closes  # archiving closes any entry's, so the design line alone is read
    doc = _naming_design()  # the home's own answers, at a limit: the stopped move is to design
    next(st for st in doc["stages"] if st["name"] == "Build")["other"] = {"to": "design", "limit": 1}
    store = Store({**rec, "holder": "me", "counts": {"build:other": 1}})
    end(store, TID, "me", "other", "r", doc, Facts(kind), "paul")
    carry = next(a for a, move in store.asked[0][4].items() if move == {"blocked": True})
    assert ("closed too" in carry) is closes


@pytest.mark.parametrize(("live", "marked_"), [(False, True), (True, False)])
def test_a_refused_merge_that_names_design_never_marks_a_live_check(repo, live, marked_):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    merging = {"head": "a" * 40, "stage": "review", "outcome": "ship"}
    history = [{"from": "build", "to": "review"}]
    store.put_entry(record(stage="review", pr=5, waits="merging", merging=merging, history=history), "test")
    s = Reading(pr_state="open", head="a" * 40, live_check=live)
    gate = {"verdict": "fail", "failed": ["ci"]}
    args = (store, TID, stage_merge.MERGING, s, _naming_design(), "paul", lambda _p, _h: gate, lambda _p, _h: None)
    assert stage_merge.run(*args, NOW).made
    got = store.entry(TID)
    assert got["stage"] == "design" and bool(got.get("set_aside_from")) is marked_


# -- the person's answer, from each road to the question -----------------------------------------------------------

DESIGN_IT = "Design it again — a session redesigns it"


def _asked_from_build(store: StageStore) -> None:
    store.put_entry(record(pr=5, branch="b", waits="person", answers={OTHER: None}), "test")


def _asked_at_a_limit(store: StageStore) -> None:
    rec = record(pr=5, branch="b", holder="me", counts={"build:design-needs-changing": 3})
    store.put_entry(rec, "test")
    end(store, TID, "me", "design-needs-changing", "a fourth time", WISE, Facts(), "paul")


def _asked_after_a_refused_merge(store: StageStore) -> None:
    merging = {"head": "a" * 40, "stage": "protected-read", "outcome": "ship"}
    rec = record(stage="protected-read", pr=5, branch="b", waits="merging", merging=merging)
    rec["history"] = [{"from": "build", "to": "review"}, {"from": "review", "to": "protected-read"}]
    store.put_entry({**rec, "counts": {"protected-read:refused": 3}}, "test")
    s = Reading(pr_state="open", head="a" * 40)
    gate = {"verdict": "fail", "failed": ["ci"]}
    args = (store, TID, stage_merge.MERGING, s, WISE, "paul", lambda _p, _h: gate, lambda _p, _h: None)
    assert stage_merge.run(*args, NOW).made


def _asked_after_a_second_loss(store: StageStore) -> None:
    store.put_entry(record(pr=5, branch="b", holder="s9", offers=1), "test")
    chosen = Act("offer-again", "to-person")
    s = Reading(pr_state="open")
    rec = store.entry(TID)
    assert stage_make._offer_again(store, rec, chosen, s, WISE, "paul", None).made


@pytest.mark.parametrize(
    ("road", "pick", "by_hand"),
    [
        (_asked_from_build, DESIGN_IT, False),
        (_asked_at_a_limit, CARRY_ON, False),
        (_asked_after_a_refused_merge, DESIGN_IT, False),
        (_asked_after_a_second_loss, DESIGN_IT, False),
        (_asked_after_a_second_loss, DESIGN_IT, True),
    ],
    ids=["from-build", "at-a-limit", "after-a-refused-merge", "after-a-second-loss", "closed-by-hand"],
)
def test_the_persons_answer_naming_design_sets_the_build_aside(repo, road, pick, by_hand):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    road(store)
    rec = store.entry(TID)
    answers = dict((rec.get("intent") or {}).get("answers") or rec["answers"])
    if pick == DESIGN_IT:  # the person's own word for a stage, as the map of an answer holds it
        answers[DESIGN_IT] = "design"
    label = next(a for a in answers if a.startswith(pick))
    landed = {**rec, "intent": None, "holder": None, "waits": "person", "answers": answers}
    store.put_entry({**landed, "asked": {"after_merge": False, "nonce": "n"}}, "test")
    s = Reading(pr_state="closed" if by_hand else "open", lifted=label, lifted_for="n")
    assert make(store, TID, choose(store.entry(TID), s), s, WISE, "paul").made
    got = store.entry(TID)
    assert got["stage"] == "design" and got["set_aside_from"] and got["pr"] == 5
    forge = Forge(repo)
    forge.add(5, state="CLOSED" if by_hand else "OPEN")
    assert act(store, forge, Reading(pr_state=s.pr_state)).made
    assert [n for n, *_ in forge.closed] == ([] if by_hand else [5])
    assert [x["pr"] for x in store.entry(TID)["set_aside"]] == [5]
    text = _on_main(repo, TID)
    assert "**Kind:** design-first" in text and "#5" in text
    work = _offered(store, Reading(may_start=True, within_size=True, design=True))
    assert work.pr is None and "#5" in _told("design", work)


# -- the real forge read --------------------------------------------------------------------------------------------

FAKE_GH = """#!/usr/bin/env python3
import json, os, subprocess, sys
pages = json.loads(os.environ["FAKE_PAGES"])
for page in pages:
    jq = sys.argv[sys.argv.index("--jq") + 1]
    subprocess.run(["jq", "-c", "-r", jq], input=json.dumps(page), text=True, check=True)
sys.stdout.flush()
print(os.environ.get("FAKE_TAIL", ""), end="")
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""


@pytest.fixture
def gh(tmp_path, monkeypatch):
    """A `gh` on PATH that runs each page through the real `--jq` filter, then may cut the answer short or fail."""
    (tmp_path / "gh").write_text(FAKE_GH, encoding="utf-8")
    (tmp_path / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def says(*pages: list[dict[str, Any]], tail: str = "", code: int = 0) -> None:
        monkeypatch.setenv("FAKE_PAGES", json.dumps(list(pages)))
        monkeypatch.setenv("FAKE_TAIL", tail)
        monkeypatch.setenv("FAKE_EXIT", str(code))

    return says


def _pull(n: int, author: str, head_repo: str | None) -> dict[str, Any]:
    repo_ = {"full_name": head_repo} if head_repo else None
    head = {"ref": f"td-190-{n}", "sha": f"s{n}", "repo": repo_}
    base = {"repo": {"full_name": "o/r"}}
    return {"number": n, "head": head, "user": {"login": author}, "draft": False, "base": base}


def test_the_open_pull_requests_are_parsed_across_pages_with_whose(gh, tmp_path):
    gh([_pull(1, "me", "o/r"), _pull(2, "x", "x/r")], [_pull(3, "me", None)])  # 3: a deleted fork's null repo
    facts = ForgeFacts(tmp_path, lambda pr: reports.outside(pr, "me"))
    rows = facts.open_pull_requests()
    assert [(r["number"], r["branch"], r["head"], r["fork"], r["state"]) for r in rows] == [
        (1, "td-190-1", "s1", False, "open"),
        (2, "td-190-2", "s2", True, "open"),
        (3, "td-190-3", "s3", True, "open"),
    ]
    assert [r["outside"] for r in rows] == [None, reports.FORKED, reports.FORKED]
    assert [a.standing for a in aside_work(TID, rows)] == ["close"]


@pytest.mark.parametrize(("tail", "code"), [("", 1), ('{"number": 2, "bra', 0), ('{"branch": "b"}\n', 0)])
def test_a_failed_or_cut_short_list_is_refused_never_a_short_list(gh, tmp_path, tail, code):
    gh([_pull(1, "me", "o/r")], tail=tail, code=code)
    with pytest.raises(Refused):
        ForgeFacts(tmp_path).open_pull_requests()


def test_files_of_reads_a_renamed_files_old_name_and_refuses_a_failed_read(gh, tmp_path):
    gh([{"filename": "b", "previous_filename": "a"}])
    forge = ForgeFacts(tmp_path)
    assert forge.files_of(5) == ["b", "a"]
    gh([], code=1)
    with pytest.raises(Refused, match="files of pull request #5"):
        forge.files_of(5)


# -- the pass's wiring ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("holds", "jobs", "closed", "mark_stands"),
    [(lambda _r: set(), (), [5], False), (lambda _r: {5}, (), [], True), (lambda _r: set(), {5}, [], False)],
    ids=["free", "held", "an-open-jobs"],
)
def test_the_pass_hands_the_act_its_forge_holds_and_jobs(repo, holds, jobs, closed, mark_stands):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    store = marked(repo)
    f = SimpleNamespace(tid=TID, doc=WISE, holds=holds, jobs=jobs)
    made = stage_pass._make(store, Act("reconcile", "set-aside"), Reading(), f, SimpleNamespace(forge=forge))
    assert made.made and [n for n, *_ in forge.closed] == closed
    assert bool(store.entry(TID).get("set_aside_from")) is mark_stands


# -- **Back to design…** (§4.4b, TD-3853) ----------------------------------------------------------------------------

LEDGER_V4 = "# Ledger\n\nLedgerboard: 4\n"
BUILT = [{"from": "build", "to": "review"}]


def _back_facts(rec: dict[str, Any], *, moved: bool = True, rows: tuple[dict[str, Any], ...] = ()) -> Reading:
    """The home's reading of `rec`'s entry after the press, over the real ledger reader."""
    head = LEDGER_V4 if moved else "# Ledger\n\nLedgerboard: 2\n"
    text = (
        f"## {TID}: x\n\n**Priority:** Low\n**Kind:** design-first\n**Status:** Open\n\n**Why:** y.\n\n**Log:**\n"
        "- 2026-12-24: sent back to design — by paul\n"
    )
    ledger = ledger_on(TID, f"{head}\n{text}", "")
    facts = EntryFacts(TID, "paul", "t", NOW, WISE, ledger=ledger, text=text, rows=rows)
    got = reading_on(rec, facts)
    assert got is not None
    return replace(got, may_start=True, within_size=True, pickable=True)


def _row(n: int, **over: Any) -> dict[str, Any]:
    head = {"number": n, "branch": f"build-td-190-{n}", "state": "open", "head": f"h{n}"}
    return {**head, "filing_head": f"h{n}", "filing": False, **over}


def pressed(repo: Any, **over: Any) -> StageStore:  # noqa: F811
    """A record in Build, holding a session and naming no pull request unless `over` says so."""
    store = StageStore(repo)
    store.ensure_branch()
    store.put_entry(record(**{"holder": "me", "team": "t", **over}), "test")
    return store


def _back_act(store: StageStore, forge: Forge, **kw: Any) -> Any:
    """One pass of the home on a sent-back record: whichever act it chooses."""
    pr = store.entry(TID)["pr"]
    s = _back_facts(store.entry(TID), rows=(_row(pr),) if pr else ())  # the home reads the record's by its number
    chosen = choose(store.entry(TID), s)
    assert chosen is not None and chosen.name == "reconcile", chosen
    if chosen.case in stage_make.SET_ASIDE:
        return set_aside(store, TID, chosen, s, WISE, forge, holds=kw.pop("holds", lambda _r: set()), **kw)
    return make(store, TID, chosen, s, WISE, "paul")


@pytest.mark.parametrize(
    ("over", "case"),
    [
        ({}, "sent-back-mark"),
        ({"stage": "review", "history": BUILT}, "sent-back-mark"),
        ({"stage": "first-read", "history": [{"from": "design", "to": "first-read"}]}, "sent-back"),
        ({"live_check": True}, "sent-back"),
    ],
    ids=["build", "review", "design-in-review", "live-check"],
)
def test_back_to_design_sets_aside_only_what_a_build_wrote(over, case):
    s = _back_facts(record(**over))
    assert choose(record(**over), s) == Act("reconcile", case)


def test_a_repo_not_yet_moved_closes_no_pull_request():
    s = _back_facts(record(pr=5), moved=False, rows=(_row(5),))
    assert choose(record(pr=5), s) == Act("reconcile", "sent-back")


@pytest.mark.parametrize("stage", ["build", "review"])
def test_back_to_design_closes_the_pull_request_then_the_record_and_the_design_starts_fresh(repo, stage):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    forge.add(6, files=("docs/ledger/TD-900.md",))
    over = {"stage": stage, "history": BUILT if stage == "review" else []}
    store = pressed(repo, pr=5, branch="build-td-190-5", **over)
    before = _on_main(repo, TID)

    released = _back_act(store, forge)  # the holder is let go first, so its session is ended
    assert released.made and released.end == "me" and not forge.closed
    waiting = replace(_back_facts(store.entry(TID), rows=(_row(5),)), build_live=True)
    assert choose(store.entry(TID), waiting) is None
    assert _back_act(store, forge).made
    got = store.entry(TID)
    assert got["closed_at"] and got["pr"] is None and "set_aside_from" not in got
    assert [(x["pr"], x["filed"]) for x in got["set_aside"]] == [(5, []), (6, ["docs/ledger/TD-900.md"])]
    assert [n for n, *_ in forge.closed] == [5, 6] and "sent it back to design" in forge.closed[0][1]
    assert _on_main(repo, TID) == before  # the press wrote the entry: the act writes nothing on it

    # a reading some minutes old still shows it open: the design is not given it
    seen: list[Work] = []

    def start(_key: str, work: Work) -> str:
        seen.append(work)
        return "s2"

    s = _back_facts(got, rows=(_row(5), _row(6)))
    assert s.work.state == "none"
    assert offer(store, TID, choose(got, s), s, WISE, start, lambda _h, _t: None, team="t").made
    work, new = seen[0], store.entry(TID)
    assert work.branch is None and work.pr is None and new["stage"] == "design"
    assert [x["pr"] for x in work.set_aside] == [5, 6] == [x["pr"] for x in new["set_aside"]]
    said = _told("design", work)
    assert "#5" in said and "docs/ledger/TD-900.md" in said
    assert "docs/ledger/TD-900.md" in _told("review", work)
    # the design needed no change: the build that follows carries what was filed and starts a new branch
    end(store, TID, "s2", "no-design-needed", "the design holds", WISE, Facts(), "paul")
    build = _offered(store, replace(s, design=False))
    assert build.rebuilt and "docs/ledger/TD-900.md" in _told("build", build)


@pytest.mark.parametrize("stored", [(), (_row(5, filing=True),)], ids=["not-in-the-stored-reading", "filing-only"])
def test_back_to_design_closes_one_the_record_does_not_name(repo, stored):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, files=("docs/ledger/TD-900.md",))
    store = pressed(repo, holder=None)
    assert _back_facts(store.entry(TID), rows=stored).back_aside
    assert _back_act(store, forge).made  # marked
    assert _back_act(store, forge).made
    assert [n for n, *_ in forge.closed] == [5] and store.entry(TID)["closed_at"]


@pytest.mark.parametrize("fails", ["list_fails", "close_fails"])
def test_back_to_design_keeps_the_record_open_where_the_forge_fails(repo, fails):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    setattr(forge, fails, True)
    store = pressed(repo, holder=None)
    _back_act(store, forge)
    got = _back_act(store, forge)
    assert not got.made and got.why
    rec = store.entry(TID)
    s = _back_facts(rec, rows=(_row(5),) if rec["pr"] else ())
    assert not rec["closed_at"] and choose(rec, s) == Act("reconcile", "sent-back-aside")  # nothing is offered
    setattr(forge, fails, False)
    assert _back_act(store, forge).made and [n for n, *_ in forge.closed] == [5]


def test_back_to_design_keeps_the_number_where_the_step_after_a_close_fails(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5)
    forge.files_fail = True
    store = pressed(repo, holder=None)
    _back_act(store, forge)
    assert not _back_act(store, forge).made and store.entry(TID)["pr"] == 5
    forge.files_fail = False
    assert _back_act(store, forge).made and len(forge.closed) == 1
    assert [x["pr"] for x in store.entry(TID)["set_aside"]] == [5]


def test_back_to_design_leaves_anothers_open_and_the_design_starts_beside_it(repo):  # noqa: F811
    forge = Forge(repo)
    forge.add(5, outside="author x is not the home's", author="x")
    store = pressed(repo, holder=None)
    _back_act(store, forge)
    assert _back_act(store, forge).made and not forge.closed
    got = store.entry(TID)
    assert got["closed_at"] and got["set_aside"][0]["left"]
    s = _back_facts(got, rows=(_row(5),))
    assert s.work.state == "none" and choose(got, s) == Act("offer", work=s.work)


def test_an_entry_with_no_record_keeps_its_pull_request():
    s = _back_facts(None, rows=(_row(5),))  # type: ignore[arg-type]
    assert s.work.state == "take" and choose(None, s) == Act("offer", work=s.work)


def test_a_closed_record_of_a_reopened_entry_hands_nothing_on():
    rec = {**record(), "closed_at": "2026-12-20T00:00:00Z", "set_aside": [{"pr": 5}]}
    assert _back_facts(rec, rows=(_row(5),)).work.state == "take"


@pytest.mark.parametrize(
    ("kept", "case"),
    [({"design_first": True}, "sent-back"), ({}, "sent-back"), ({"design_first": False}, "sent-back-mark")],
    ids=["design-first", "written-before-the-field", "a-build"],
)
def test_back_to_design_counts_a_stage_the_flow_lacks_by_the_records_own_kind(kept, case):
    history = [{"from": "design", "to": "first-read"}, {"from": "first-read", "to": "renamed-read"}]
    rec = {k: v for k, v in record(stage="renamed-read", history=history, pr=5).items() if k != "design_first"}
    s = _back_facts({**rec, **kept}, rows=(_row(5),))
    assert choose({**rec, **kept}, s) == Act("reconcile", case)


def test_the_first_offer_keeps_what_kind_the_entry_was_and_the_set_aside_act_rewrites_it(repo):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    s = Reading(pickable=True, may_start=True, within_size=True, design=True)
    assert offer(store, TID, choose(None, s), s, WISE, lambda _k, _w: "s1", lambda _h, _t: None, team="t").made
    assert store.entry(TID)["design_first"] is True
    forge = Forge(repo)
    forge.add(5)
    store = marked(repo, pr=5, design_first=False)
    assert act(store, forge).made and store.entry(TID)["design_first"] is True


def test_a_sent_back_record_with_a_set_aside_outlives_its_thirty_days(repo):  # noqa: F811
    store = StageStore(repo)
    store.ensure_branch()
    old = {**record(), "closed_at": "2026-01-01T00:00:00Z", "sent_back_closed": True}
    store.put_entry({**old, "set_aside": [{"pr": 5}]}, "test")
    assert sweep_closed(store, NOW) == []
    store.put_entry(old, "test")  # nothing set aside: swept as any closed record
    assert sweep_closed(store, NOW) == [TID]
