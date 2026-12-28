"""A moved repo's answered entry is the board answers seat's job (design §4.4b *The person's words go to a session,
and come back*, TD-3597): offered once, keyed `answer-TD-n`, its session claiming the entry; ended by the gate gone,
asked again or the entry archived; its covered parts' gates gone with it; and read by rule 13 and *Left to the person*
as a decided line is."""

from __future__ import annotations

import copy
import json
import subprocess
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sessionorc import ledger, models, settle, stuck, workorders
from sessionorc.ledgerboard import ledger as lb_ledger
from sessionorc.models import ProgressEntry, Session
from shiftlead import stage_job, stage_job_end, stage_job_pass, stage_job_start, stage_notices
from shiftlead.stage_end import PullRequest, Refused
from shiftlead.stagerecord import StageStore
from shiftlead.ui import inbox

pytestmark = pytest.mark.unit

README = "# Ledger\n\nLedgerboard: 4\nPeople: paul\n\n"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
ME = "ao-repo-job-answer-td-190"
HEAD, BASE = "b" * 40, "a" * 40
BOARD = "docs/user_attention"


def day(back: int) -> str:
    return (NOW.date() - timedelta(days=back)).isoformat()


def entry(n: int, blocked: str = "", body: str = "", **fields: str) -> str:
    head = {"Priority": "Low", "Type": "debt", "Added": "2026-11-01", "Owner": "grinder", "Kind": "build",
            "Status": "Open", **{k.replace("_", " "): v for k, v in fields.items()}}  # fmt: skip
    if blocked:
        head["Blocked by"] = blocked
    lines = "\n".join(f"**{k}:** {v}" for k, v in head.items())
    said = "**Why:** a test's.\n\n**Fix:** fix it.\n\n**Done when:** ok."
    return f"## TD-{n}: A window to keep\n\n{lines}\n\n{said}\n{body}"


def answered(words: str = "Hold: not this week", back: int = 1, extra: str = "", more: str = "") -> str:
    return (
        "\n**Ask:** Do it?\n\n**Answers:** Go — I do it (default) | Hold: <note>\n\n**Lifts:** Go\n"
        f"{extra}\n**Log:**\n- {day(back + 1)}: gate added: decision (paul)\n"
        f'- {day(back)}: answered: decision (paul) — by paul; answer "{words}"\n{more}'
    )


def write_ledger(root: Path, entries: dict[int, str]) -> Path:
    led = root / "docs" / "ledger"
    (led / "archive").mkdir(parents=True, exist_ok=True)
    (led / "README.md").write_text(README)
    for n, text in entries.items():
        (led / f"TD-{n}.md").write_text(text)
    return root


def reading(root: Path) -> dict:
    led = ledger.reading(root, NOW, with_history=False)
    settle.mark_waits(led["entries"], NOW)
    return {"root": str(root), "ledger": led}


def one(tmp_path: Path, **kw: str) -> dict:
    return reading(write_ledger(tmp_path, {190: entry(190, "decision (paul)", answered(**kw))}))


def objects(r: dict, records: dict | None = None) -> dict:
    return stage_job.board_objects(workorders.answer_orders(r), records or {})


def test_an_answered_entry_is_one_job_keyed_and_named_by_its_id(tmp_path):
    got = objects(one(tmp_path))
    assert list(got) == ["answer-TD-190"]
    assert got["answer-TD-190"].since == day(1) and got["answer-TD-190"].need["answered"]["words"].startswith("Hold")
    assert stage_job.key_of("board-answers", "TD-190") == "answer-TD-190"
    record = stage_job.new_job("board-answers", "TD-190", "core", day(1))
    assert record["id"] == "answer-TD-190"
    assert stage_job_start.lane_of(record) == "TD-190", "the session claims the entry"
    assert stage_job_start.name_of(record) == "job-answer-td-190"


@pytest.mark.parametrize(
    "kw",
    [{"back": 0}, {"back": 5}, {"more": f'- {day(0)}: kept waiting: decision (paul) — by paul; answer "Not yet"; '
                                        f"asks again {day(-9)}\n"}],
    ids=["answered", "returned", "put off again"],
)  # fmt: skip
def test_an_answer_is_offered_whatever_its_state(tmp_path, kw):
    assert list(objects(one(tmp_path, **kw))) == ["answer-TD-190"]


def test_an_answer_with_a_blocker_in_flight_is_offered_and_any_team_may_claim_it(tmp_path):
    root = write_ledger(tmp_path, {190: entry(190, "TD-191, decision (paul)", answered(back=5), Team="db"),
                                   191: entry(191)})  # fmt: skip
    r = reading(root)
    assert list(objects(r)) == ["answer-TD-190"]
    e = next(e for e in r["ledger"]["entries"] if e["id"] == "TD-190")
    assert settle.wait_refusal(e) is None and settle.team_refusal(e, "core") is None


def test_no_job_for_an_unanswered_gate_nor_for_one_the_home_applies_or_holds(tmp_path):
    asked = "\n**Ask:** Do it?\n\n**Answers:** Go | Hold: <note>\n\n**Lifts:** Go\n"
    assert objects(reading(write_ledger(tmp_path / "a", {190: entry(190, "decision (paul)", asked)}))) == {}
    r = one(tmp_path / "b")
    assert objects(r, {"TD-190": {"waits": "person", "asked": {}}}) == {}, "the home applies it"
    assert objects(r, {"TD-190": {"intent": {"to": "person"}}}) == {}
    assert list(objects(r, {"TD-190": {"waits": "person", "asked": {"adopted": True}}})) == ["answer-TD-190"]
    assert objects(r, {"TD-190": {"holder": "grinder-1"}}) == {}, "two claims on one entry"
    assert list(objects(r, {"TD-190": {"holder": "x", "closed_at": day(0)}})) == ["answer-TD-190"]


def test_a_held_job_is_not_offered_again(tmp_path):
    held = {**stage_job.new_job("board-answers", "TD-190", "core", day(1)), "holder": ME, "offers": 1}
    assert stage_job.choose(held, stage_job.JobReading(may_start=True)) is None


class Store:
    def __init__(self, record, entry_record=None):
        self.record, self.entry_record = record, entry_record
        self.writes: list[str] = []

    def locked(self):
        return threading.RLock()

    def job(self, key):
        return copy.deepcopy(self.record) if key == self.record["id"] else None

    def entry(self, _tid):
        return self.entry_record

    def put_job(self, record, why, **_kw):
        self.record = copy.deepcopy(dict(record))
        self.writes.append(why)


class Facts:
    """A forge and worktree on one pull request whose base and head hold the given files."""

    def __init__(self, base: Path, plan: lb_ledger.Plan | None = None, files: tuple[str, ...] | None = None):
        self.base = {str(p.relative_to(base)): p.read_text() for p in (base / "docs").rglob("*") if p.is_file()}
        self.head = dict(self.base)
        for path, text in (plan.changes if plan else {}).items():
            rel = str(Path(path).resolve().relative_to(base.resolve()))
            if text is None:
                self.head.pop(rel, None)
            else:
                self.head[rel] = text
        self.files = files if files is not None else tuple(
            p for p in {*self.base, *self.head} if self.base.get(p) != self.head.get(p)
        )  # fmt: skip

    def branch(self):
        return "answer"

    def worktree_head(self):
        return HEAD

    def fetched_head(self, _branch):
        return HEAD

    def pull_request(self, _branch, _number):
        return PullRequest(number=41, head=HEAD, branch="answer", state="OPEN", fork=False, precheck=True,
                           files=self.files, base=BASE)  # fmt: skip

    def text_at(self, path, ref):
        return (self.head if ref == HEAD else self.base).get(path)


FLOW = {
    "format": 3,
    "name": "t",
    "max-moves": 25,
    "stages": [
        {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "review"},
        {"name": "Review", "does": "review", "model": "sonnet", "ship": "merge", "changes-wanted": "build"},
    ],
}


def end(facts: Facts) -> dict:
    record = {**stage_job.new_job("board-answers", "TD-190", "core", day(1)), "holder": ME, "offers": 1}
    store = Store(record)
    return stage_job_end.end_job(store, "TD-190", ME, "work-pushed", "", FLOW, facts, board=BOARD)


def opened(root: Path) -> lb_ledger.Ledger:
    return lb_ledger.Ledger.open(str(root / "docs" / "ledger"))


ASK = "**Ask:** Then next week?\n\n**Answers:** Go — I do it (default) | Hold: <note>\n\n**Lifts:** Go"


def applied(root: Path, **kw):
    return lb_ledger.plan_applied(opened(root), "TD-190", "did it", ME, today=NOW.date(), **kw)


def asked_again(root: Path, **kw):
    return lb_ledger.plan_ask(opened(root), "TD-190", ASK, session=ME, today=NOW.date(), **kw)


def test_each_of_the_three_ends_closes_the_job(tmp_path):
    root = write_ledger(tmp_path, {190: entry(190, "decision (paul)", answered())})
    assert end(Facts(root, applied(root)))["went"] == "review"
    assert end(Facts(root, asked_again(root)))["went"] == "review"
    facts = Facts(root)
    facts.head["docs/ledger/archive/TD-190.md"] = facts.head.pop("docs/ledger/TD-190.md")
    facts.files = ("docs/ledger/archive/TD-190.md", "docs/ledger/TD-190.md")
    assert end(facts)["went"] == "review"


def test_an_end_that_leaves_the_gate_as_it_was_is_refused(tmp_path):
    root = write_ledger(tmp_path, {190: entry(190, "decision (paul)", answered())})
    with pytest.raises(Refused, match="still holds the answered gate"):
        end(Facts(root, files=("docs/ledger/TD-190.md",)))
    with pytest.raises(Refused, match="does not change TD-190"):
        end(Facts(root, files=("src/x.py",)))
    facts = Facts(root, files=("docs/ledger/TD-190.md",))
    del facts.head["docs/ledger/TD-190.md"]
    with pytest.raises(Refused, match="never removed"):
        end(facts)


def covering(root: Path) -> Path:
    """TD-190 asks, covering its part TD-191, and the answer lifts nothing."""
    return write_ledger(
        root,
        {
            190: entry(190, "decision (paul)", answered(extra="\n**Covers:** TD-191\n")),
            191: entry(
                191, "decision (paul)", "\n**Log:**\n- 2026-12-01: gate added: decision (paul)\n", Part_of="TD-190"
            ),  # fmt: skip
        },
    )


def test_applied_takes_the_covered_parts_gates_off_in_the_same_pull_request(tmp_path):
    root = covering(tmp_path)
    facts = Facts(root, applied(root))
    part = facts.head["docs/ledger/TD-191.md"]
    assert "**Blocked by:**" not in part and "gate applied: decision (paul)" in part and "covered by TD-190" in part
    assert end(facts)["went"] == "review"


def test_asking_again_keeps_the_parts_covered_and_offered_to_nobody(tmp_path):
    root = covering(tmp_path)
    plan = asked_again(root)
    assert end(Facts(root, plan))["went"] == "review"
    lb_ledger.write(plan.changes)
    r = reading(root)
    assert objects(r) == {}
    assert next(e for e in r["ledger"]["entries"] if e["id"] == "TD-191")["covered_by"]


@pytest.mark.parametrize("road", ["applied", "release"])
def test_a_part_let_go_may_be_asked_its_own_question_in_the_same_pull_request(tmp_path, road):
    root = covering(tmp_path)
    facts = Facts(root)
    lb_ledger.write((applied(root) if road == "applied" else asked_again(root, release=["TD-191"])).changes)
    lb_ledger.write(lb_ledger.plan_ask(opened(root), "TD-191", ASK, session=ME, today=NOW.date()).changes)
    facts.head = Facts(root).base
    facts.files = ("docs/ledger/TD-190.md", "docs/ledger/TD-191.md")
    assert "decision (paul)" in facts.head["docs/ledger/TD-191.md"]
    assert end(facts)["went"] == "review"


def test_a_covered_part_left_with_a_gate_and_no_cover_is_refused(tmp_path):
    root = covering(tmp_path)
    facts = Facts(root, applied(root))
    facts.head["docs/ledger/TD-191.md"] = facts.base["docs/ledger/TD-191.md"]
    with pytest.raises(Refused, match="TD-191 is left with decision .paul."):
        end(facts)


def test_the_call_is_the_jobs_only_where_the_job_record_says_so():
    record = {**stage_job.new_job("board-answers", "TD-190", "core", day(1)), "holder": ME}
    assert stage_job_end.answer_ref(Store(record), "TD-190", ME)
    assert not stage_job_end.answer_ref(Store(record), "TD-190", "grinder-1"), "an entry's stage session"
    assert not stage_job_end.answer_ref(Store(record), "TD-191", ME)
    assert stage_job_end.key_of_ref("TD-190") == "answer-TD-190"
    unrecorded = {**record, "holder": None}
    assert stage_job_end.answer_ref(Store(unrecorded), "TD-190", ME, leased=True)
    assert not stage_job_end.answer_ref(Store(unrecorded, {"holder": ME}), "TD-190", ME, leased=True)


@pytest.mark.parametrize("doer, said", [("team db", "team db"), ("samscrape", "samscrape")])
def test_the_brief_prints_a_steps_doer_as_written(tmp_path, doer, said):
    step = f"\n**Step:** Press it.\n\n**Log:**\n- {day(2)}: gate added: step (paul)\n" + (
        f'- {day(1)}: answered: step (paul) — by paul; answer "Have a session do it"\n'
    )
    root = write_ledger(tmp_path, {190: entry(190, "step (paul)", step, Doer=doer)})
    got = objects(reading(root))["answer-TD-190"]
    record = stage_job.new_job("board-answers", "TD-190", "core", day(1))
    record["asked"] = json.loads(json.dumps({**got.need, "title": got.title}))  # as the state branch keeps it
    assert f"The step's `Doer:`: {said}\n" in stage_job_start.brief_of("board-answers", "", record)


def test_the_brief_gives_the_question_the_words_and_the_ways_to_end(tmp_path):
    got = objects(one(tmp_path, words="Hold: after the audit", extra="\n**Covers:** TD-191\n"))["answer-TD-190"]
    record = stage_job.new_job("board-answers", "TD-190", "core", day(1))
    record["asked"] = {**got.need, "title": got.title, "covers": ["TD-191"]}
    text = stage_job_start.brief_of("board-answers", "", record)
    for said in ("TD-190", "Do it?", "Hold: after the audit", "TD-191", "applied TD-190",
                 "ask TD-190", "have a session do it", "only you can do this", "--release"):  # fmt: skip
        assert said in text, said
    told = stage_job_start.told(record, team="core", adds_review=False)
    assert "asked again" in told and "no entry is archived" not in told


def git_store(tmp_path: Path) -> StageStore:
    origin, clone = tmp_path / "origin.git", tmp_path / "clone"
    for args in (["init", "-q", "--bare", str(origin)], ["clone", "-q", str(origin), str(clone)]):
        subprocess.run(["git", *args], check=True, capture_output=True)
    store = StageStore(clone)
    store.ensure_branch()
    return store


@pytest.mark.parametrize("n", [8, 42])
def test_a_job_on_an_id_below_100_is_found_by_the_sessions_own_spelling(tmp_path, n):
    me, lane = f"ao-repo-job-answer-td-{n}", models.normalize_ref(f"TD-{n}")
    assert lane != f"TD-{n}"
    store = git_store(tmp_path)
    record = {**stage_job.new_job("board-answers", f"TD-{n}", "core", day(1)), "holder": me, "offers": 1}
    store.put_job(record, "offered")
    assert stage_job_end.answer_ref(store, lane, me) and stage_job_end.answer_ref(store, lane, me, leased=True)
    root = write_ledger(tmp_path / "w", {n: entry(n, "decision (paul)", answered())})
    led = root / "docs" / "ledger"
    (led / f"TD-{n}.md").rename(led / f"{lane}.md")  # the file is padded where the id is not
    plan = lb_ledger.plan_applied(opened(root), f"TD-{n}", "did it", me, today=NOW.date())
    got = stage_job_end.end_job(store, lane, me, "work-pushed", "", FLOW, Facts(root, plan), board=BOARD)
    assert got["went"] == "review" and got["entry"] == f"TD-{n}"
    assert [k for k in store.jobs()] == [f"answer-TD-{n}"], "written under its own id"


def test_the_pass_reads_a_holders_claim_below_100_as_the_claim_spells_it():
    old = (datetime(2026, 12, 20, tzinfo=UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    s = Session(id="j", name="j", kind="agent", adapter="claude-code", dir="/r", state="idle", unattended=True,
                created=old, turn_at=NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
                progress=[ProgressEntry(ref="TD-008", at=old)])  # fmt: skip
    record = {**stage_job.new_job("board-answers", "TD-8", "core", day(1)), "holder": "j"}
    facts = stage_job_pass.JobFacts(now=NOW, live={"answer-TD-8"}, sessions={"j": s}, started=("core",))
    got = stage_job_pass.reading_on(record, "answer-TD-8", facts, seat_busy=False)
    assert got.holder.lease_lapsed


def test_a_question_asked_and_answered_again_before_a_pass_read_the_gap_is_offered(tmp_path):
    first = objects(one(tmp_path / "a"))["answer-TD-190"]
    again = objects(one(tmp_path / "b", words="Go", back=0))["answer-TD-190"]
    asked = json.loads(json.dumps({**first.need, "title": first.title}))
    record = {**stage_job.new_job("board-answers", "TD-190", "core", day(1)), "waits": "merging", "pr": 41,
              "asked": asked}  # fmt: skip
    assert not stage_job.answered_again(record, first.need), "the answer the job was offered with"
    assert stage_job.answered_again(record, again.need)
    s = stage_job.JobReading(own_pr="merged", may_start=True, answered_again=True)
    assert stage_job.choose(record, s) == stage_job.JobAct("reconcile", "answered-again")
    assert stage_job.choose(record, replace(s, answered_again=False)) is None, "a reading from before the merge"
    assert stage_job.choose(record, replace(s, own_pr="open")) is None
    closed = stage_job.closed(record)
    assert stage_job.choose(closed, s) == stage_job.JobAct("offer", "new")


def test_stuck_reads_an_answered_entry_as_a_decided_line(tmp_path):
    r = one(tmp_path, back=5)
    got = stuck.orders(r, "m")
    assert [(o["id"], o["ref"]) for o in got] == [("board:m#TD-190", "TD-190")]
    assert got[0]["entry"]["id"] == "TD-190" and got[0]["entry"]["work_order"]
    rows = inbox.stuck_rows({got[0]["id"]: {"repo": "m", "reason": {"why": "no_team", "team": "core"}}}, now=NOW)
    assert rows[0]["work"]["about"] == "TD-190" and "your answer on m's TD-190" in str(rows[0])


def test_stuck_names_an_entry_below_100_as_its_claim_does(tmp_path):
    root = write_ledger(tmp_path, {8: entry(8, "decision (paul)", answered())})
    assert [o["ref"] for o in stuck.orders(reading(root), "m")] == ["TD-008"]


def test_a_pull_request_the_person_has_is_not_stuck_work(tmp_path):
    step = "\n**Step:** Press it.\n"
    names = "\n**Ask:** Do it?\n\n**Answers:** Go | Hold: <note>\n\n**Lifts:** Go\n\n**Context:** TD-193\n"
    pr_named = names.replace("**Context:** TD-193", "**Context:** #41")
    root = write_ledger(
        tmp_path,
        {
            190: entry(190, "step (paul)", step),
            191: entry(191, "decision (paul)", answered()),
            192: entry(192, "decision (paul)", names),
            194: entry(194, "decision (paul)", pr_named),
        },
    )
    entries, prs = stuck.with_the_person(reading(root), ["m"])
    assert {"TD-190", "TD-191", "TD-192", "TD-193"} <= entries and prs == {41}
    # another entry that names one only while its record is unanswered or waiting
    root = write_ledger(tmp_path / "b", {196: entry(196, "decision (paul)", answered(extra="\n**Context:** TD-197\n"))})
    entries, _prs = stuck.with_the_person(reading(root), ["m"])
    assert entries == {"TD-196"}, "answered: TD-197's pull request is read as stuck work again"


def test_a_job_that_waits_on_the_person_draws_its_notice(tmp_path):
    r = one(tmp_path)
    record = {**stage_job.new_job("board-answers", "TD-190", "core", day(1)), "waits": "person",
              "person_reason": "it could not"}  # fmt: skip
    got = stage_notices.notices({record["id"]: record}, {}, rows=[], orders=workorders.answer_orders(r), docs={})
    assert [(n["key"], n["object"], n["entry"]) for n in got] == [("answer-TD-190", "TD-190", "TD-190")]
    assert stage_notices.notices({record["id"]: record}, {}, rows=[], orders=[], docs={}) == []


def test_an_unmoved_repo_has_no_answer_orders():
    assert workorders.answer_orders({"ledger": {"entries": [{"id": "TD-1", "blocked_by": []}]}}) == []
    assert workorders.answer_orders({"ledger": {"error": "no"}}) == []
