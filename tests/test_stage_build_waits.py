"""A build whose entry has to wait ends `build-waits` (design §4.9c *A build whose entry has to wait*, TD-4336): what is
refused, the road it goes by, the fourth wait, and what the record and its readers keep of it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from test_stage_end import HEAD, ME, Fake, _pr, _store
from test_stage_make import READY, act_on, put, store  # noqa: F401 — `store` is the fixture
from test_stage_merge import NOW, READ, go
from test_stage_merge import put as put_merging

from shiftlead import flow3, stage_end, stage_question, stage_waits
from shiftlead.stage_acts import Reading, choose
from shiftlead.stage_end import Refused, end
from shiftlead.stage_make import offer
from shiftlead.stage_merge import MERGING, run
from shiftlead.stage_waits import Around
from shiftlead.stagerecord import OTHER

BASE = "main"
FLOWS = Path(flow3.__file__).parent / "flows3"


def builtin(name: str) -> dict[str, Any]:
    import yaml

    return yaml.safe_load((FLOWS / name / "flow.yml").read_text(encoding="utf-8"))


BUILD, WISE = builtin("build"), builtin("design-wise")
TWO_BUILDS = {
    "format": 3,
    "name": "t",
    "stages": [
        {"name": "Tests", "does": "build", "model": "m", "takes": "any", "work-pushed": "build"},
        {"name": "Build", "does": "build", "model": "m", "work-pushed": "review"},
        {"name": "Review", "does": "review", "model": "m", "ship": "merge", "changes-wanted": {"to": "build"}},
    ],
}
# a build that leads to a review which runs only sometimes, and to no other
ONLY = {
    "format": 3,
    "name": "only",
    "stages": [
        {"name": "Build", "does": "build", "model": "sonnet", "takes": "any", "work-pushed": "protected-read"},
        {
            "name": "Protected read",
            "does": "review",
            "model": "opus",
            "only-when": "protected-files",
            "ship": {"to": "merge", "refused": {"to": "build", "limit": 3}},
            "changes-wanted": {"to": "build", "limit": 3},
        },
    ],
}
LINE = "- 2026-12-2{n}: build waits: TD-8 has to land first\n"
EVENT = '\n**Event (live):** The build is live.\ncheck: file-contains origin/main docs/x "y"\n'


def entry(blocked: str = "", waits: int = 0, extra: str = "", kind: str = "build", tid: str = "TD-7") -> str:
    log = "".join(LINE.format(n=n) for n in range(waits))
    head = f"## {tid}: An entry\n\n**Priority:** Low\n**Kind:** {kind}\n**Blocked by:** {blocked}\n"
    return f"{head}\n**Why:** It.\n{extra}\n**Log:**\n- 2026-12-01: filed\n{log}"


@dataclass
class Forge(Fake):
    files: dict = None  # (path, ref) -> text

    def text_at(self, path, ref):
        return self.files.get((path, ref))

    def names_at(self, _path, _ref):
        return []


def facts(blocked="TD-8", *, waits=0, added=1, extra="", base="", kind="build", files=None, more=None, **pr):
    at = {
        ("docs/ledger/TD-7.md", BASE): entry(base, waits, kind=kind),
        ("docs/ledger/TD-7.md", HEAD): entry(blocked, waits + added, extra, kind=kind),
        ("docs/ledger/TD-8.md", HEAD): entry(tid="TD-8"),
        **(more or {}),
    }
    got = _pr(files=files or ("docs/ledger/TD-7.md",), base=BASE, **pr)
    return Forge(got, files=at)


def ended(record, doc=WISE, facts_=None, reason="it waits for TD-8", around=None, outcome="build-waits"):
    return end(record, "TD-7", ME, outcome, reason, doc, facts_ or facts(), "paul", around=around)


def filed_part(blocked=""):
    return {("docs/ledger/TD-9.md", HEAD): entry(blocked, extra="**Part of:** TD-7\n", tid="TD-9")}


class Others(Around):
    """Another repo's entries, by item."""

    def __init__(self, open_=None, waiting=(), parted=False):
        super().__init__()
        self.open, self.waiting, self.parted = open_ or set(), set(waiting), parted

    def other(self, item):
        return (None, "x") if item in self.open else (f"{item} is in neither the ledger nor its archive", "")

    def waits_for(self, item, _text, _tid):
        return item in self.waiting

    def has_part(self, _tid):
        return self.parted


@pytest.mark.parametrize(
    ("over", "around"),
    [
        ({"blocked": "until 2999-01-01"}, None),
        ({"blocked": "event (live)", "extra": EVENT}, None),
        ({"blocked": "TD-8"}, None),  # another open entry, filed in the same pull request or standing
        ({"blocked": "other#TD-3"}, Others({"other#TD-3"})),
        ({"blocked": "", "more": filed_part(), "files": ("docs/ledger/TD-7.md", "docs/ledger/TD-9.md")}, None),
    ],
)
def test_each_gate_that_holds_takes_the_entry_to_its_review_which_ships_it_to_the_merge(over, around):
    record = _store()
    got = ended(record, facts_=facts(**over), around=around)
    assert got["went"] == "review" and record.record["build_waits"] == 9
    assert record.record["stage"] == "review" and record.record["moves"] == 1
    record.record["holder"] = ME
    assert ended(record, facts_=facts(), outcome="ship", reason="")["went"] == "protected-read"
    assert record.record["build_waits"] == 9, "a review's verdict leaves the mark"


@pytest.mark.parametrize(
    ("over", "said"),
    [
        ({"files": ("docs/ledger/TD-7.md", "src/x.py")}, "changes src/x.py, outside the ledger"),
        ({"files": ("docs/ledger/archive/TD-7.md",)}, "archives TD-7"),
        ({"added": 0}, "no note .* `build waits: `"),
        ({"precheck": False}, "precheck is not green"),
        ({"blocked": ""}, "nothing is added"),
        ({"blocked": "until 2000-01-01"}, "not after today"),
        ({"blocked": "until 2999-01-01", "base": "until 2999-01-01"}, "nothing is added"),
        ({"blocked": "event (live)"}, "no section"),
        ({"blocked": "event (live)", "extra": "\n**Event (live):** The build is live.\n"}, "check:"),
        ({"blocked": "TD-5"}, "TD-5 is not an open entry"),  # archived: no file at the head
        ({"blocked": "TD-8", "more": {("docs/ledger/TD-8.md", HEAD): entry("TD-7", tid="TD-8")}}, "itself waits"),
        (
            {
                "blocked": "TD-8",
                "more": {
                    ("docs/ledger/TD-8.md", HEAD): entry("TD-9", tid="TD-8"),
                    ("docs/ledger/TD-9.md", HEAD): entry("TD-7", tid="TD-9"),
                },
            },
            "itself waits",
        ),
        ({"blocked": "", "more": filed_part("TD-7"), "files": ("docs/ledger/TD-9.md",)}, "itself waits"),
        ({"blocked": "other#TD-3"}, "a near `until` serves"),
        ({"blocked": "decision (paul)"}, "a person's gate"),
        ({"blocked": "step (paul), until 2999-01-01"}, "a person's gate"),
        ({"blocked": "TD-8, decision (paul)"}, "a person's gate"),
        ({"kind": "live-check #4"}, "is a live check: end with `check-waits`"),
    ],
)
def test_build_waits_is_refused_naming_the_fact(over, said):
    record = _store()
    if "step (" in str(over.get("blocked")):  # `step` is a gate of a moved ledger alone
        over = {**over, "more": {("docs/ledger/README.md", BASE): "# L\n\nLedgerboard: 4\nPeople: paul\n"}}
    with pytest.raises(Refused, match=said):
        ended(record, facts_=facts(**over), around=Others())
    assert record.writes == 0


def test_another_repos_entry_that_waits_for_this_one_does_not_count():
    with pytest.raises(Refused, match="itself waits"):
        ended(_store(), facts_=facts("o#TD-3"), around=Others({"o#TD-3"}, waiting={"o#TD-3"}))


def test_a_design_with_a_part_is_refused_and_one_with_none_is_taken():
    with pytest.raises(Refused, match="design with a part: end with `design-needs-changing`"):
        ended(_store(), facts_=facts(kind="design-first"), around=Others(parted=True))
    assert ended(_store(), facts_=facts(kind="design-first"), around=Others())["went"] == "review"


@pytest.mark.parametrize("stage", ["design", "first-read"])
def test_build_waits_is_a_build_stages_alone(stage):
    with pytest.raises(Refused, match="not an outcome"):
        ended(_store(stage))


def test_it_needs_a_reason():
    with pytest.raises(Refused, match="needs --reason"):
        ended(_store(), reason="")


def test_no_flow_file_may_name_it():
    stage = {**BUILD["stages"][0], "build-waits": "person"}
    import yaml

    got = flow3.check_text(yaml.safe_dump({**BUILD, "stages": [stage]}), place="package")
    assert any("build-waits" in p for p in got.problems)


def test_a_repeat_is_answered_the_same():
    record = _store()
    first = ended(record)
    assert ended(record) == {**first, "repeat": True}


def test_changes_wanted_brings_it_back_and_a_work_pushed_that_archives_clears_the_mark():
    record = _store()
    ended(record)
    record.record["holder"] = ME
    end(record, "TD-7", ME, "changes-wanted", "build it", WISE, facts(), "paul", review_counts=(1, 1))
    assert record.record["stage"] == "build" and record.record["build_waits"] == 9
    record.record["holder"] = ME
    assert ended(record)["went"] == "review" and record.record["build_waits"] == 9
    record.record.update(holder=ME, stage="build")
    ended(record, outcome="work-pushed", facts_=Fake(_pr()), reason="")
    assert record.record["build_waits"] is None


@pytest.mark.parametrize(("doc", "stage", "went"), [(BUILD, "build", "merge"), (TWO_BUILDS, "tests", "review")])
def test_it_goes_where_work_pushed_leads_past_any_build_stage(doc, stage, went):
    record = _store(stage)
    assert ended(record, doc)["went"] == went


def test_build_stages_that_lead_round_to_each_other_go_to_the_person():
    doc = {
        "stages": [
            {"name": "A", "does": "build", "work-pushed": "b"},
            {"name": "B", "does": "build", "work-pushed": "a"},
        ]
    }
    assert stage_waits.road(doc, doc["stages"][0]) == {"to": "person"}


def test_a_merge_takes_work_pusheds_refused_and_keeps_the_mark(store):  # noqa: F811
    put_merging(store, stage="build", merging={"head": HEAD, "stage": "build", "outcome": "build-waits"}, build_waits=4)
    flow = {"stages": [{"name": "build", "does": "build", "work-pushed": BUILD["stages"][0]["work-pushed"]}]}
    import test_stage_merge

    original = test_stage_merge.FLOW
    test_stage_merge.FLOW = flow
    try:
        made, landed = go(store, {"verdict": "fail", "failed": ["review"]}, READ)
    finally:
        test_stage_merge.FLOW = original
    record = store.entry("TD-7")
    assert made.made and not landed
    assert (record["stage"], record["build_waits"], record["counts"]["build:refused"]) == ("build", 4, 1)


@pytest.mark.parametrize("waits", ["merging", "person"])
def test_a_merge_by_anybody_closes_the_record_and_clears_the_homes_question(store, monkeypatch, waits):  # noqa: F811
    over = {"asked": {"nonce": "n1"}} if waits == "person" else {}
    put(store, pr=4, build_waits=4, waits=waits, **over)
    seen = []
    monkeypatch.setattr(store, "clear_question", lambda *a: seen.append(a) or {"commit": "x"})
    assert act_on(store, Reading(pr_state="merged", gate=waits == "person")).made
    assert store.entry("TD-7")["closed_at"]
    assert [a[3] for a in seen] == (["its entry waits behind the blocker its build merged"] if over else [])


def test_the_only_when_flow_is_a_flow_whose_build_runs_its_own_review():
    import yaml

    assert flow3.check_text(yaml.safe_dump(ONLY), place="repo").problems == []
    assert flow3.independent_review(ONLY) == {"build"}


# by flow: where a wait's pull request is on its way to
ROADS = [(BUILD, "merge"), (WISE, "review"), (ONLY, "protected-read")]


@pytest.mark.parametrize(("doc", "to"), ROADS)
def test_two_waits_are_taken_and_the_fourth_goes_to_the_person(doc, to):
    assert ended(_store(), doc, facts(waits=2))["went"] != "person"
    record = _store()
    assert ended(record, doc, facts(waits=3))["went"] == "person"
    got = record.record
    assert got["blocked"]["waits"] == 3 and got["blocked"]["count"] == "build:build-waits"
    assert got["blocked"]["to"] == to and got["stage"] == "build"
    assert got["build_waits"] == 9
    assert record.intent["answers"][stage_end.CARRY_ON_WAITS] == {"blocked": True}
    assert stage_end.CARRY_ON not in record.intent["answers"]


def test_a_third_waits_question_says_the_wait_goes_on_and_is_asked_about_again():
    with pytest.raises(Refused) as e:
        end(_store(), "TD-7", ME, "build-waits", "r", BUILD, facts(waits=3), "paul", can_ask=True)
    said = str(e.value)
    assert "waited 3 times" in said and "is merged by the home, and the next wait is asked about too" in said
    assert "count started again" not in said
    choice = stage_question.choice(
        {"history": []}, BUILD, "build", "build-waits", {"to": "merge"}, {"to": "merge", "cap": True}, {}
    )
    assert "its count started again" in "\n".join(stage_question._moves_told(choice)), "the cap's stays as it was"


def stopped(to, cap=False):
    extra = {"cap": True} if cap else {"waits": 3, "head": HEAD}
    return {"to": to, "count": "build:build-waits", **extra}


def asked(store, doc, blocked, **over):  # noqa: F811
    put(
        store,
        waits="person",
        stage="build",
        moves=25,
        pr=4,
        branch="td7-x",
        blocked=blocked,
        answers={"Carry on": {"blocked": True}, OTHER: None},
        build_waits=4,
        **over,
    )


@pytest.mark.parametrize(("doc", "to"), ROADS)
@pytest.mark.parametrize("cap", [False, True])
def test_words_of_the_persons_own_go_back_to_the_build(store, doc, to, cap):  # noqa: F811
    asked(store, doc, stopped(to, cap))
    assert act_on(store, Reading(lifted="Something else: build the rest now", head=HEAD), doc).made
    got = store.entry("TD-7")
    assert (got["stage"], got["waits"], got["merging"], got["moves"]) == ("build", None, None, 0)
    assert (got["pr"], got["branch"]) == (4, "td7-x") and got["answer"].endswith("build the rest now")
    offered, started = offer_by(store, doc)
    assert offered.made
    ((key, work),) = started
    assert (key, work.pr, work.branch) == ("build", 4, "td7-x") and work.answer.endswith("build the rest now")


@pytest.mark.parametrize("doc", [BUILD, ONLY])
def test_a_wait_no_review_stage_reads_is_not_merged_without_the_cadences_review(store, doc):  # noqa: F811
    taken = _store()
    ended(taken, doc)
    store.put_entry({**taken.record, "holder": None, "intent": None}, "the wait taken")
    if doc is ONLY:  # its records match nothing `held:` names: the stage passes, and a passed stage posts no review
        assert act_on(store, Reading(nothing_to_read=True, head=HEAD), doc).made
        assert store.entry("TD-7")["verdicts"] == {"protected-read": {"head": HEAD, "passed": True}}
    landed: list[int] = []
    # the gate's `review` row is agent-cadence's: it fails a pull request with no `cadence-review:` comment
    got = run(
        store,
        "TD-7",
        MERGING,
        READ,
        doc,
        "paul",
        lambda _pr, _head: {"verdict": "fail", "failed": ["review"]},
        lambda pr, _head: landed.append(pr),
        NOW,
    )
    record = store.entry("TD-7")
    assert got.made and not landed
    assert (record["stage"], record["build_waits"], record["merging"]) == ("build", 9, None)


def test_the_entry_is_offered_afresh_at_build_once_the_gate_has_lifted(store):  # noqa: F811
    put(store, holder=None, pr=4, branch="td7-x", build_waits=4, waits="merging", merging={"head": HEAD})
    assert act_on(store, Reading(pr_state="merged"), WISE).made
    assert store.entry("TD-7")["closed_at"]
    assert choose(store.entry("TD-7"), replace(READY, pickable=False)) is None, "not while its gate holds"
    offered, started = offer_by(store, WISE)
    assert offered.made
    ((key, work),) = started
    assert (key, work.pr, work.branch, work.wait_mark) == ("build", None, None, "")
    got = store.entry("TD-7")
    assert got["closed_at"] is None and got.get("build_waits") is None


def offer_by(store, doc):  # noqa: F811
    """One offer of TD-7 under `doc`, once it may start: what `offer` made, and each session it started."""
    started: list[tuple[str, Any]] = []
    act = choose(store.entry("TD-7"), READY)
    assert act is not None and act.name == "offer"

    def start(key, work):
        started.append((key, work))
        return "s9"

    return offer(store, "TD-7", act, READY, doc, start, lambda *_a: None, team="t"), started


def test_carry_on_takes_the_wait_to_its_review_or_to_the_merge(store):  # noqa: F811
    asked(store, WISE, stopped("review"))
    assert act_on(store, Reading(lifted="Carry on", head=HEAD), WISE).made
    assert (store.entry("TD-7")["stage"], store.entry("TD-7")["moves"]) == ("review", 0)
    asked(store, BUILD, stopped("merge"))
    assert act_on(store, Reading(lifted="Carry on", head=HEAD), BUILD).made
    got = store.entry("TD-7")
    assert got["waits"] == "merging" and got["merging"] == {"head": HEAD, "stage": "build", "outcome": "build-waits"}
    assert got["moves"] == 0 and got["history"][-1]["to"] == "merge"
    assert choose(got, Reading(pr_state="merged")).case == "check-merged"


def test_own_words_at_another_limit_still_take_the_stopped_move(store):  # noqa: F811
    asked(store, WISE, {"to": "review", "count": "build:work-pushed"})
    assert act_on(store, Reading(lifted="Something else: ok"), WISE).made
    assert store.entry("TD-7")["stage"] == "review"


def test_wait_lines_are_the_notes_ledger_py_writes():
    text = entry(waits=2) + "- 2026-12-29: it says build waits: in passing\n"
    assert stage_waits.wait_lines(text) == 2
    assert stage_waits.wait_lines(None) == 0


def test_around_reads_another_repos_ledger_and_this_ones_parts(tmp_path):
    import subprocess

    def repo(name: str, files: dict[str, str]) -> Path:
        root = tmp_path / name
        root.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        for path, text in {"docs/ledger/README.md": "# L\n\nLedgerboard: 2\n", **files}.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
        for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(root), *args], check=True)
        return root

    mine = repo("mine", {"docs/ledger/TD-9.md": entry(extra="**Part of:** TD-007\n", tid="TD-9")})
    other = repo("other", {"docs/ledger/TD-003.md": entry("mine#TD-7", tid="TD-003")})
    around = Around((str(mine), str(other)), str(mine), "docs/ledger", "main")
    said, text = around.other("other#TD-3")
    assert said is None and around.waits_for("other#TD-3", text, "TD-7")
    assert not around.waits_for("other#TD-3", text, "TD-70")
    assert "neither" in around.other("other#TD-4")[0]
    assert around.other("gone#TD-3")[0]
    assert around.has_part("TD-7") and not around.has_part("TD-70")
    with pytest.raises(OSError):
        replace(around, ref="no-such-ref").has_part("TD-7")
