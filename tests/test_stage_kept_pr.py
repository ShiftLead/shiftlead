"""An end that hands nothing over keeps its pull request (design §4.9c *An end that hands nothing over keeps its pull
request*, TD-4337): what `other` and `not-needed` write, the wait's mark, a live check's pull request a review has read,
and a review stage's record with nothing to read."""

from __future__ import annotations

from typing import Any

import pytest
import test_stage_merge
from test_stage_build_waits import BUILD, WISE, asked, builtin, facts
from test_stage_end import HEAD, ME, Fake, _pr, _store
from test_stage_make import act_on, put, store  # noqa: F401 — `store` is the fixture
from test_stage_merge import READ, go
from test_stage_merge import put as put_merging

from sessionorc import reports
from shiftlead import stage_start
from shiftlead.stage_acts import Reading, choose
from shiftlead.stage_end import ARCHIVE, Refused, _read_verdict, end
from shiftlead.stage_make import _came
from shiftlead.stage_start import Work
from shiftlead.stage_work import EntryWork

LEDGER_ONLY = ("docs/ledger/TD-7.md",)


def handed(record, facts_, outcome="other", doc=WISE):
    return end(record, "TD-7", ME, outcome, "a question", doc, facts_, "paul")


def again(record, stage=None):
    record.record["holder"] = ME
    if stage:
        record.record["stage"] = stage


@pytest.mark.parametrize("outcome", ["other", "not-needed"])
def test_the_record_names_the_pull_request_the_end_leaves_and_the_question_links_it(outcome):
    record = _store()
    assert handed(record, facts(), outcome)["went"] == "person"
    assert (record.record["branch"], record.record["pr"], record.record["build_waits"]) == ("td7-thing", 9, 9)
    assert record.linked == HEAD  # the head as this worktree last fetched it


@pytest.mark.parametrize("verdict", ["ship", "changes-wanted"])
def test_a_review_the_person_asks_for_has_the_pull_request_to_give_its_verdict_on(verdict):
    record = _store()
    handed(record, facts())
    again(record, "review")
    counts = (1, 1) if verdict == "changes-wanted" else None
    got = end(record, "TD-7", ME, verdict, "read", WISE, facts(), "paul", review_counts=counts)
    assert got["outcome"] == verdict and record.record["build_waits"] == 9, "the verdict leaves the mark"


@pytest.mark.parametrize("over", [{"blocked": "until 2999-01-01"}, {"blocked": "event (live)"}, {"blocked": "TD-8"}])
def test_a_wait_is_marked_without_its_log_line_and_with_a_red_precheck(over):
    extra = '\n**Event (live):** The build is live.\ncheck: file-contains origin/main docs/x "y"\n'
    record = _store()
    handed(record, facts(added=0, precheck=False, extra=extra, **over))
    assert record.record["build_waits"] == 9


@pytest.mark.parametrize(
    "over",
    [
        {"files": ("docs/ledger/TD-7.md", "src/x.py")},
        {"blocked": "decision (paul), until 2999-01-01"},
        {"blocked": ""},
        {"files": ("docs/ledger/archive/TD-7.md",)},
        {"kind": "design-first"},
    ],
)
def test_one_that_does_not_make_its_entry_wait_is_named_and_not_marked(over):
    record = _store(build_waits=9)
    handed(record, facts(**over))
    assert (record.record["pr"], record.record["build_waits"], record.record.get("check_waits")) == (9, None, None)


@pytest.mark.parametrize(
    "facts_",
    [
        Fake(None),
        Fake(_pr(), on="td8-thing"),
        Fake(_pr(), on="td7-td8"),
        Fake(_pr(fork=True)),
        Fake(_pr(state="CLOSED")),
        Fake(_pr(outside="author m is not the home's")),
    ],
)
def test_with_no_pull_request_of_the_entrys_own_the_end_is_taken_and_nothing_written(facts_):
    record = _store()
    assert handed(record, facts_)["went"] == "person"
    assert record.record.get("branch") is None and record.record.get("pr") is None


class Silent(Fake):
    def pull_request(self, _branch, _number):
        raise Refused("the forge did not answer (x): try again")


@pytest.mark.parametrize("facts_", [Silent(), Fake(_pr(outside=reports.LOGIN_UNREAD))])
def test_a_forge_that_does_not_say_refuses_the_end(facts_):
    record = _store()
    with pytest.raises(Refused, match="try again"):
        handed(record, facts_)
    assert record.writes == 0


def test_not_needed_says_archiving_closes_the_pull_request():
    record = _store()
    handed(record, facts(), "not-needed")
    assert record.intent["answers"][f"{ARCHIVE}; its open pull request is closed too"] == {"archive": True}


def check_facts(blocked="TD-8", **kw: Any):
    return facts(blocked, kind="live-check #4", **kw)


def test_a_live_checks_wait_is_marked_through_reviews_and_cleared_by_an_archive():
    record = _store()
    handed(record, check_facts(added=0))
    assert record.record["check_waits"] == 9 and record.record["build_waits"] is None
    again(record, "review")
    end(record, "TD-7", ME, "changes-wanted", "the date is wrong", WISE, check_facts(), "paul", review_counts=(1, 1))
    assert record.record["check_waits"] == 9 and record.record["stage"] == "build"
    again(record)
    got = end(record, "TD-7", ME, "check-waits", "mended", WISE, check_facts("until 2999-01-01"), "paul")
    assert got["went"] == "review" and record.record["check_waits"] == 9, "a read pull request is not merged past"
    again(record)
    end(record, "TD-7", ME, "ship", "", WISE, check_facts(), "paul")
    assert record.record["check_waits"] == 9
    again(record, "build")
    end(record, "TD-7", ME, "work-pushed", "", WISE, Fake(_pr()), "paul")
    assert record.record["check_waits"] is None


@pytest.mark.parametrize("mark", ["check_waits", "build_waits"])
def test_a_merge_of_a_marked_pull_request_closes_the_record_while_the_question_stands(store, monkeypatch, mark):  # noqa: F811
    put(store, pr=4, waits="person", asked={"nonce": "n1"}, **{mark: 4})
    seen = []
    monkeypatch.setattr(store, "clear_question", lambda *a: seen.append(a) or {"commit": "x"})
    assert act_on(store, Reading(pr_state="merged", gate=True)).made
    assert store.entry("TD-7")["closed_at"] and len(seen) == 1


@pytest.mark.parametrize("doc", [WISE, builtin("build")])
def test_words_of_the_persons_own_at_the_cap_send_a_check_back_to_the_stage_that_asked(store, doc):  # noqa: F811
    asked(store, doc, {"to": "review", "count": "build:check-waits", "cap": True})
    assert act_on(store, Reading(lifted="Something else: not yet", head=HEAD), doc).made
    assert store.entry("TD-7")["stage"] == "build"


def bare(store, **over):  # noqa: F811
    return put(store, stage="review", answer="Review it: please", **over)


def test_a_review_with_nothing_to_read_goes_to_the_way_in_with_the_persons_words(store):  # noqa: F811
    bare(store, offers=2, moves=3, counts={"build:other": 1})
    assert act_on(store, Reading(at_review=True, live_check=True, may_start=True, within_size=True), WISE).made
    got = store.entry("TD-7")
    assert (got["stage"], got["offers"], got["moves"], got["counts"]) == ("build", 0, 3, {"build:other": 1})
    why, answer = _came(got, "build")
    assert answer == "Review it: please" and "no pull request" in why
    told = stage_start.told(
        WISE["stages"][_build(WISE)], "build", Work("TD-7", came=why, answer=answer, live_check=True), adds_review=False
    )
    assert "This entry is a live check" in told


def _build(doc):
    return next(n for n, s in enumerate(doc["stages"]) if s["name"] == "Build")


@pytest.mark.parametrize(
    ("over", "reading"),
    [
        ({"merged": 4}, {}),
        ({"pr": 4}, {}),
        ({"branch": "td7-x"}, {}),
        ({"holder": "s1"}, {}),
        ({"waits": "person"}, {"gate": True}),
        ({}, {"work": EntryWork("unread", {"number": 4})}),
        ({}, {"at_review": False}),
    ],
)
def test_a_review_record_with_something_to_read_or_to_wait_for_is_left(store, over, reading):  # noqa: F811
    record = bare(store, **over)
    act = choose(record, Reading(**{"at_review": True, **reading}))
    assert act is None or act.case != "nothing-to-review"


def told_of(doc, adds_review, given):
    work = Work("TD-7", "td7-thing", 9, live_check=True, verdict_given=given)
    return stage_start.told(doc["stages"][_build(doc)], "build", work, adds_review=adds_review)


def test_a_live_check_whose_pull_request_has_a_verdict_is_told_it_goes_to_the_review_again():
    plain, read = told_of(WISE, False, False), told_of(WISE, False, True)
    assert "run the cadence's fact-check" in plain and "fact-check a `check-waits` end asks for" in plain
    assert "goes to the review again" in read and "fact-check of the pull request" not in read
    assert "fact-check a `check-waits` end asks for" not in read
    alone = told_of(BUILD, True, True)
    assert "goes to the review again" not in alone and "you run no fact-check" not in alone
    assert "run the cadence's review first" in alone
    assert "Before `check-waits` run that review too" in told_of(BUILD, True, True)
    assert "Before `check-waits` run that review too" not in told_of(BUILD, True, False)


def refuse_a_check(store, monkeypatch, flow, stage, verdicts):  # noqa: F811
    merging = {"head": HEAD, "stage": stage, "outcome": "check-waits"}
    put_merging(store, stage=stage, merging=merging, check_waits=4, verdicts=verdicts)
    monkeypatch.setattr(test_stage_merge, "FLOW", flow)
    made, landed = go(store, {"verdict": "fail", "failed": ["ci"]}, READ)
    assert made.made and not landed
    return store.entry("TD-7")


def read_of(pr=None, **over):
    return {"review": {"head": HEAD, "stage": "review", "outcome": "ship", **({"pr": pr} if pr else {}), **over}}


@pytest.mark.parametrize("pr", [4, None], ids=["named", "written-before-verdicts-named-one"])
def test_a_refused_merge_of_a_read_checks_pull_request_goes_where_work_pusheds_refused_says(store, monkeypatch, pr):  # noqa: F811
    # a switch to a flow whose build merges: the road's `refused` is not the one a `check-waits` takes by itself
    refused = {"to": "design", "limit": 3}
    build = {"name": "build", "does": "build", "work-pushed": {"to": "merge", "refused": refused}}
    flow = {"stages": [{"name": "design", "does": "design"}, build]}
    got = refuse_a_check(store, monkeypatch, flow, "build", read_of(pr))
    assert (got["stage"], got["waits"], got["check_waits"]) == ("design", None, 4)


@pytest.mark.parametrize(
    "verdicts",
    [read_of(3), {"review": {"head": HEAD, "passed": True}}],
    ids=["an-earlier-pull-request", "a-stage-only-passed"],
)
def test_a_refused_merge_of_a_check_no_review_read_comes_back_to_its_stage(store, monkeypatch, verdicts):  # noqa: F811
    got = refuse_a_check(store, monkeypatch, WISE, WISE["stages"][_build(WISE)]["name"].lower(), verdicts)
    assert (got["stage"], got["waits"], got["counts"]["build:refused"]) == ("build", None, 1)


def test_a_verdict_names_the_pull_request_it_read_and_speaks_for_no_later_one():
    record = _store()
    handed(record, facts())
    again(record, "review")
    end(record, "TD-7", ME, "ship", "", WISE, facts(), "paul")
    assert record.record["verdicts"]["review"]["pr"] == 9
    # closed by hand and built again: the record names a new pull request, which nobody has read
    assert _read_verdict(record.record, 9) and not _read_verdict({**record.record, "pr": 10}, 10)
