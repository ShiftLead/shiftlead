"""The explainer's jobs and its end (design §4.9i, TD-4167), on a scratch state branch."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from test_stage_job_pass import NOW, World, facts, git, session, store  # noqa: F401 — `store` is a fixture
from test_stage_job_tick import a_run

from sessionorc import board, builtinstore
from sessionorc.agent_stage import held_ref
from shiftlead import stage_end, stage_explain, stage_explain_end, stage_job, stage_question
from shiftlead.stage_end import Refused
from shiftlead.stage_fetch import started_by_pass
from shiftlead.stage_job_start import brief_of, lane_of, name_of, told
from shiftlead.stagerecord import new_record

ASK = "Should the weekly audit read the notes?"
ANSWERS = ["Go — sessions build it", "Drop it — the home archives it"]
ENTRY = f"""## TD-5: Nothing reads the notes

**Priority:** High
**Status:** Open
**Blocked by:** decision (paul)

**Ask:** {ASK}

**Answers:** {ANSWERS[0]} | {ANSWERS[1]}

**Why:** because.

**Log:**
- 2026-11-20: kept waiting: decision (paul) — by paul; answer "Not yet"
"""

GOOD = """about: Sessions already write down any tool message that misled them, and nothing reads the notes.
matters: A weekly audit would read them and file what is still wrong.
recommend: 1
because: It is cheap.
wait: Little is lost.
"""


def need(state="now", kind="decision", answered=None, person="paul"):
    return {
        "kind": kind,
        "person": person,
        "state": state,
        "sentence": ASK,
        "answered": answered,
        "answers": [{"label": "Go", "consequence": "sessions build it", "recommended": True}],
    }


def entry(n=need, **kw):
    n = need() if n is need else n
    return {"id": "TD-5", "title": "Nothing reads the notes", "moved": True, "need": n, "blocked_ids": [], **kw}


class Ends(World):
    """A `World` whose session can refuse to be ended."""

    end_fails = False

    def reach(self):
        def end(holder):
            if self.end_fails:
                raise RuntimeError("no answer from its host")
            self.ended.append(holder)

        return replace(super().reach(), end=end)


class Run:
    """One pass after another over a store: `entries` the ledger's reading, `text` each open entry's file."""

    def __init__(self, store, world: World) -> None:  # noqa: F811
        self.store, self.world = store, world
        self.entries, self.text = [entry()], {"TD-5": ENTRY}

    def __call__(self, now=NOW, **kw):
        records = self.store.entries()
        q = stage_explain.read_questions(self.entries, records, self.text.get, now=now)
        f = facts(**{"now": now, **kw})
        return stage_explain.seat_pass(
            self.store, q, f, self.world.reach(), entries=self.entries, text_of=self.text.get
        )

    def record(self):
        return self.store.job("explain-TD-5")


@pytest.fixture
def run(store):  # noqa: F811
    return Run(store, Ends())


def holder(run, **kw):
    sid = run.record()["holder"]
    return {sid: session(sid, ref="explain:TD-5", **kw)}


def test_a_gated_entry_starts_one_explainer_and_keeps_what_it_is_told(run):
    run()
    run(sessions={"s-1": session("s-1", ref="explain:TD-5")})
    got = run.record()
    assert run.world.started == ["explain-TD-5"] and run.world.claims == [("s-1", "explain:TD-5")]
    assert got["holder"] == "s-1" and got["team"] == "t" and got["question"] == board.entry_digest(ENTRY)
    assert got["asked"]["answers"] == ["Go — sessions build it"] and got["asked"]["recommend"] == "Go"
    assert got["asked"]["given"] == ['2026-11-20: kept waiting: decision (paul) — by paul; answer "Not yet"']
    words = brief_of("explainer", record=got)
    assert ASK in words and "1. Go — sessions build it" in words and "**TD-5**" in words
    assert "ao stage end explained --explanation" in told(got, team="t", adds_review=False)
    assert lane_of(got) == "explain:TD-5" and name_of(got) == "job-explain-td-5"
    assert held_ref("explain:TD-5", jobs=True) and not held_ref("explain:TD-5")
    assert started_by_pass("job-explain-td-5", ["explain:TD-5"], "t", {})


@pytest.mark.parametrize(
    "row",
    [
        entry(need(kind="step")),
        entry(need(state="waiting")),
        entry(need(state="early")),
        entry(need(state="answered", answered={"words": "Go"})),
        entry(need(person="ann")),
        entry(None),
    ],
)
def test_a_step_a_put_off_early_or_answered_question_and_anothers_start_none(run, row):
    run.entries = [row]
    run()
    assert run.world.started == [] and run.record() is None


def test_with_no_team_started_the_record_and_its_due_are_written_and_nothing_starts(run):
    run(started=(), docs={}, may_start=False)
    got = run.record()
    assert run.world.started == [] and got["due"] and got["holder"] is None and got["team"] is None
    run(now=NOW + timedelta(days=1))
    assert run.world.started == ["explain-TD-5"] and run.record()["due"] == got["due"]


def test_one_session_at_a_time_the_oldest_due_first(run):
    run.entries = [entry(id="TD-9"), entry()]
    run.text = {"TD-9": ENTRY, "TD-5": ENTRY}
    run.entries = [run.entries[0]]
    run(started=(), may_start=False)
    run.entries = [entry(id="TD-9"), entry()]
    run(now=NOW + timedelta(minutes=5))
    assert run.world.started == ["explain-TD-9"]
    run(sessions={"s-1": session("s-1", ref="explain:TD-9")})
    assert run.world.started == ["explain-TD-9"]


def test_a_stages_question_is_explained_from_the_records_intent_and_the_record_it_waits_on_is_untouched(run):
    run.entries, run.text = [entry(None)], {"TD-5": "## TD-5: x\n\n**Status:** Open\n"}
    record = new_record("TD-5", "flow", "build", team="t")
    run.store.put_entry(record, "test")
    record = run.store.record_intent("TD-5", "paul", ASK, "the full reason", {a: "build" for a in ANSWERS}, base=record)
    before = run.store.entry("TD-5")
    run()
    got = run.record()
    assert run.world.started == ["explain-TD-5"]
    assert got["question"] == board.mark_digest(record["intent"]["nonce"])
    assert got["asked"]["context"] == "the full reason" and got["asked"]["answers"][0] == ANSWERS[0]
    assert run.store.entry("TD-5") == before


def test_an_answer_ends_the_live_explainer_and_closes_the_record(run):
    run()
    run.entries = [entry(need(state="answered", answered={"words": "Go"}))]
    run(sessions=holder(run))
    assert run.world.ended == ["s-1"] and run.record()["closed_at"] and run.record()["holder"] is None


def test_a_question_in_other_words_keeps_due_and_is_explained_afresh(run):
    run()
    due = run.record()["due"]
    run.text = {"TD-5": ENTRY.replace(ASK, "Shall the audit read them?")}
    run(sessions=holder(run))
    got = run.record()
    assert run.world.ended == ["s-1"] and run.world.started == ["explain-TD-5"] * 2
    assert got["due"] == due and got["words"] is None and got["question"] == board.entry_digest(run.text["TD-5"])


def test_an_early_question_holds_its_record_and_starts_nothing(run):
    run(started=(), may_start=False)
    run.entries = [entry(need(state="early"))]
    run()
    assert run.world.started == [] and not run.record()["closed_at"]


def test_a_second_loss_gives_up_with_no_notice_and_is_not_tried_again(run):
    run()
    for _ in range(3):
        sid = run.record().get("holder")
        run(sessions={sid: session(sid, state="exited", ref="explain:TD-5")} if sid else {})
    got = run.record()
    assert run.world.started == ["explain-TD-5"] * 2
    assert got["holder"] is None and got["given_up"] == got["question"] and got["waits"] is None
    assert "person_reason" not in got and not got["closed_at"]


def test_a_stages_question_the_ledger_reading_shows_tells_its_records_pull_request(run):
    record = new_record("TD-5", "flow", "build", team="t")
    run.store.put_entry(record, "test")
    record = run.store.record_intent("TD-5", "paul", ASK, "why", {a: "build" for a in ANSWERS}, base=record)
    asked = record["intent"]
    run.store.put_entry({**record, "pr": 41, "intent": None, "waits": "person", "asked": asked}, "landed", again=True)
    run.text = {"TD-5": f"{ENTRY}\n<!-- {asked['nonce']} -->\n"}  # its mark: the question is the reading's to give
    run()
    assert run.record()["asked"]["answers"] == ["Go — sessions build it"]  # the reading's words, not the record's
    assert "- Its pull request: #41\n" in brief_of("explainer", record=run.record())


@pytest.mark.parametrize(
    "prs, line",
    [([7069], "- Its pull request: #7069\n"), ([70, 82], "- Its pull requests, oldest first: #70, #82\n")],
)
def test_an_entry_with_a_design_pr_tells_its_numbers(run, prs, line):
    run.entries = [entry(design_pr=prs)]
    run()
    assert line in brief_of("explainer", record=run.record())


@pytest.mark.parametrize(
    "more, line",
    [
        ({}, "at the default branch: `docs/synopses/TD-5.md`\n"),
        (
            {"part_of": "TD-3", "design_pr": [70]},
            "at that pull request's head: `docs/synopses/TD-5.md`; where it has none, that of the entry it is part "
            "of, `docs/synopses/TD-3.md`\n",
        ),
    ],
)
def test_the_synopsis_named_first_is_the_entrys_own_then_its_parents(run, more, line):
    run.entries = [entry(**more)]
    run()
    assert f"- Its synopsis, where there is one, {line}" in brief_of("explainer", record=run.record())


def test_a_question_that_comes_back_after_not_yet_is_told_the_words_marked_not_clear(run):
    run()
    run.entries = [entry(need(state="answered", answered={"words": "Not clear"}))]
    run()
    run.entries = [entry(need(state="waiting", answered={"words": "Not yet"}))]
    run(sessions=holder(run))
    assert run.record()["closed_at"]
    run.entries = [entry()]
    run()
    assert not run.record()["closed_at"] and run.record()["unclear"]["ask"] == ASK
    assert "was marked Not clear" in brief_of("explainer", record=run.record())


def put_entry_file(store, text):  # noqa: F811
    root = store.root
    path = root / "docs" / "ledger" / "TD-5.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / "README.md").write_text("Ledgerboard: 4\n")
    path.write_text(text)
    git(root, "add", "docs")
    git(root, "commit", "-q", "-m", "ledger")
    git(root, "push", "-q", "origin", "main")


def end(run, outcome="explained", reason="", text=GOOD, caller="s-1"):
    with run.store.locked():
        return stage_explain_end.end(run.store, str(run.store.root), "explain:TD-5", caller, outcome, reason, text)


def test_explained_words_go_on_the_record_and_are_not_written_again(run):
    put_entry_file(run.store, ENTRY)
    run()
    assert end(run)["went"] == "the words are on the question"
    got = run.record()
    assert got["words"]["recommend"] == "Go" and got["words"]["matters"] and got["explained"] and not got["holder"]
    run()
    assert run.world.started == ["explain-TD-5"]


def test_words_for_a_question_that_changed_meanwhile_are_thrown_away_and_the_new_one_is_explained(run):
    put_entry_file(run.store, ENTRY)
    run()
    run.text = {"TD-5": ENTRY.replace(ASK, "Shall the audit read them?")}
    put_entry_file(run.store, run.text["TD-5"])
    assert end(run)["went"] == stage_explain_end.THROWN
    assert run.record()["words"] is None
    run()
    assert run.world.started == ["explain-TD-5"] * 2 and run.record()["holder"] == "s-2"


def test_a_late_end_after_the_answer_is_taken_and_thrown_away(run):
    put_entry_file(run.store, ENTRY)
    run()
    run.entries = [entry(need(state="answered", answered={"words": "Go"}))]
    run(sessions=holder(run))
    assert end(run)["went"] == stage_explain_end.THROWN and run.record()["words"] is None


def test_other_leaves_the_question_as_it_is_and_is_not_tried_again(run):
    run()
    with pytest.raises(Refused, match="--reason"):
        end(run, "other", "", None)
    end(run, "other", "cannot tell", None)
    run()
    got = run.record()
    assert run.world.started == ["explain-TD-5"] and got["given_up"] == got["question"] and got["waits"] is None


def test_the_end_is_the_holders_alone_and_takes_its_two_outcomes_alone(run):
    run()
    with pytest.raises(Refused, match="no longer this session's"):
        end(run, caller="someone")
    with pytest.raises(Refused, match="not `work-pushed`"):
        end(run, "work-pushed")
    with pytest.raises(Refused, match="--explanation"):
        end(run, text=None)


def test_the_designs_file_passes():  # the design's own example, its lines as it wraps them
    text = """about: Unattended sessions already write down any tool message that misled them, and nothing reads the notes. A weekly
  audit would read them and file what is still wrong, so you need not remember to.
matters: The design promises not to repeat a request that another project turned down. It cannot keep that. The reply
  goes to a session that has usually closed, so the next week's run never sees it.
weigh:
  - Its privacy check would also reject any entry with your name in it, questions meant for you included.
recommend: 1
because: Earlier reviews kept finding faults in how replies are tracked, so dropping that is simpler than mending it
  again. At worst one request is repeated a month.
wait: Little is lost. On 15 January a reminder has a session gather the notes by hand if the audit is not running.
"""  # noqa: E501
    words, problems = stage_question.read_explanation(text, ["Go — a", "Not yet — b"])
    assert problems == [] and words["recommend"] == "Go" and len(words["weigh"]) == 1


def test_every_problem_of_a_file_is_refused_in_one_answer():
    text = f"""about: {"word " * 46}
matters: See `stage_end.py` in §4.
weigh: [a, b, c]
recommend: 2
note: send this
"""
    words, problems = stage_question.read_explanation(text, ["Go — a", "Something else: <what> — b"])
    said = "\n".join(problems)
    assert words is None
    for want in ("`about` has 46", "`matters` holds code", "`weigh` has 3", "never recommended", "`note`",
                 "`because` is missing", "`wait` is missing"):  # fmt: skip
        assert want in said
    assert "answer's number" in stage_question.read_explanation("recommend: 9", ["Go"])[1][-1]


def test_a_sets_pick_of_the_explainers_model_is_kept_and_read():
    assert "explainer" in builtinstore.SEAT_KEYS
    assert builtinstore.model(builtinstore.sets({})["default"], "explainer") == "opus"
    doc = {"builtins": {"default": {"models": {"explainer": "haiku"}}}}
    assert builtinstore.model(builtinstore.sets(doc)["default"], "explainer") == "haiku"


def test_the_tick_runs_the_explainer_beside_the_two_seats(store):  # noqa: F811
    started: list[str] = []
    got = a_run(store, started, entries=[entry()], text_of={"TD-5": ENTRY}.get)
    assert "explain-TD-5" in started and set(got) == {*stage_job.SEATS, "explainer"}
    assert store.job("explain-TD-5")["holder"]


def test_ao_stage_end_takes_explained_from_the_explainer_alone(run):
    put_entry_file(run.store, ENTRY)
    run()
    store = run.store  # noqa: F811
    store.put_flow("t", "stages: []\n")

    def call(tid, caller, outcome, **kw):
        return stage_end.call(
            root=str(store.root), directory=str(store.root), team="t", tid=tid, caller=caller, outcome=outcome,
            reason="", **kw,
        )  # fmt: skip

    assert "alone" in call("TD-5", "other-session", "explained")["refused"]
    assert "alone" in call("pr:4", "other-session", "work-pushed", explanation=GOOD)["refused"]
    assert call("explain:TD-5", "s-1", "explained", explanation=GOOD)["went"] == "the words are on the question"


def test_a_repo_that_has_not_moved_explains_a_decide_item_until_it_is_answered_or_put_off(run):
    old = {"id": "TD-5", "title": "t", "blocked_by": ["decision (paul)"], "owner": "grinder", "ask": ASK}
    run.entries = [old]
    boards = {"boards": [{"items": [{"key": "board:1a2b3c4d", "context": "decision (paul) TD-5", "refs": ["TD-5"]}]}]}
    assert stage_explain.items_of(boards) == {"TD-5": ["board:1a2b3c4d"]}
    kept = {**old, "kept_waiting": {"decision (paul)": "2026-11-20"}}
    read = stage_explain.read_questions
    assert set(read([old], {}, run.text.get, now=NOW)) == {"TD-5"}
    assert read([kept], {}, run.text.get, now=NOW) == {}
    assert read([old], {}, run.text.get, now=NOW, orders=[{"context": "decision (paul) TD-5", "refs": ["TD-5"]}]) == {}


def landed(run, *log):
    """A stage's question landed: the mark in the entry's text, the home's ledger reading still without it."""
    record = new_record("TD-5", "flow", "build", team="t")
    run.store.put_entry(record, "test")
    moves = {a: "build" for a in ANSWERS}
    record = run.store.record_intent("TD-5", "paul", ASK, "the full reason", moves, base=record)
    nonce = f"build-{board.entry_digest(ENTRY)}"  # the mark a landing of these words ends with
    record["intent"]["nonce"] = nonce
    run.store.put_entry(record, "test", again=True)
    run.entries = [entry(None)]
    run.text = {"TD-5": "## TD-5: x\n\n**Status:** Open\n"}
    run()
    record = run.store.entry("TD-5")
    record.update(intent=None, waits="person", asked={"nonce": nonce, "ask": ASK, "answers": moves})
    run.store.put_entry(record, "waits on the person", again=True)
    lines = [f"- 2026-12-01: gate added: decision (paul) — by build (stage record: {nonce})", *log]
    run.text = {"TD-5": ENTRY.split("**Log:**")[0] + "**Log:**\n" + "\n".join(lines) + "\n"}


def test_a_landed_question_the_ledger_reading_does_not_show_yet_keeps_its_live_explainer(run):
    landed(run)
    run(sessions=holder(run))
    got = run.record()
    assert not got["closed_at"] and got["holder"] == "s-1" and run.world.ended == []
    assert run.world.started == ["explain-TD-5"]


def test_a_landed_question_the_ledger_reading_does_not_show_yet_keeps_its_words(run):
    landed(run)
    run.store.put_job({**run.record(), "holder": None, "words": {"about": "a"}}, "explained", again=True)
    run()
    got = run.record()
    assert not got["closed_at"] and got["words"] == {"about": "a"} and run.world.started == ["explain-TD-5"]


@pytest.mark.parametrize(
    "line",
    [
        '- 2026-11-30: answered: decision (paul) — by paul; answer "Go"',
        '- 2026-11-30: kept waiting: decision (paul) — by paul; answer "Not yet"; asks again 2026-12-30',
    ],
)
def test_a_landed_question_the_text_shows_answered_or_put_off_closes(run, line):
    landed(run)
    day = NOW.date().isoformat()
    line = line.replace("2026-11-30", day).replace("2026-12-30", (NOW + timedelta(days=30)).date().isoformat())
    text = run.text["TD-5"] + line + "\n"
    if "asks again" in line:  # a *Not yet* writes the day in the entry's header too
        back = line.rsplit(" ", 1)[1]
        gate = "**Blocked by:** decision (paul)\n"
        text = text.replace(gate, f"{gate}**Asks again:** {back}\n")
    run.text = {"TD-5": text}
    run(sessions=holder(run))
    assert run.record()["closed_at"] and run.world.ended == ["s-1"]


def test_a_reworded_questions_session_that_cannot_be_ended_keeps_the_record_and_is_tried_again(run):
    put_entry_file(run.store, ENTRY)
    run()
    run.text = {"TD-5": ENTRY.replace(ASK, "Shall the audit read them?")}
    put_entry_file(run.store, run.text["TD-5"])
    live, run.world.end_fails = holder(run), True
    run(sessions=live)
    assert run.record()["holder"] == "s-1" and run.record()["question"] == board.entry_digest(ENTRY)
    assert end(run)["went"] == stage_explain_end.THROWN and run.record()["words"] is None
    run.world.end_fails = False
    run(sessions=live)
    assert run.record()["question"] == board.entry_digest(run.text["TD-5"])


def test_an_old_explainer_of_a_reworded_question_puts_no_words_on_it_even_holding_its_lease(run):
    put_entry_file(run.store, ENTRY)
    run()
    run.text = {"TD-5": ENTRY.replace(ASK, "Shall the audit read them?")}
    put_entry_file(run.store, run.text["TD-5"])
    run(may_start=False)
    got = stage_end.call(
        root=str(run.store.root), directory=str(run.store.root), team="t", tid="explain:TD-5", caller="s-1",
        outcome="explained", reason="", explanation=GOOD, leased=True,
    )  # fmt: skip
    assert "no longer this session's" in got["refused"] and run.record()["words"] is None


def test_the_words_of_the_latest_not_clear_are_the_ones_kept(run):
    run()
    for ask in (ASK, "Shall the audit read them?"):
        row = need(state="answered", answered={"words": "Not clear"})
        run.entries = [entry({**row, "sentence": ask})]
        run()
        assert run.record()["unclear"]["ask"] == ask
