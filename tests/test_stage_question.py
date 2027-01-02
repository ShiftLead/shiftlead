"""The question the session that ends a stage writes (design §4.9c *The stage's question*, TD-3413): its check, the end
refused without one, and the question landed and answered on a scratch repo and the fake forge."""

from __future__ import annotations

import asyncio
import copy
import json
import re
import textwrap
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_stage_end import FLOW, HEAD, ME, Fake, Store, _Agent, _pr
from test_stagerecord import _item_of, _items, _on_main, git
from test_stagerecord import repo as repo  # the scratch repo's fixture, by name

from sessionorc import agent_stage, board, ledgerboard
from sessionorc.mail import ANSWER_LINE_CAP
from shiftlead import flow3, stage_end, stage_make, stage_question, stage_start, stagerecord
from shiftlead.stage_acts import Act, Reading, choose
from shiftlead.stage_end import Refused, end
from shiftlead.stage_job import pr_objects
from shiftlead.stage_make import make
from shiftlead.stagerecord import StageStore, new_record

FIXTURES = Path(__file__).parent / "fixtures" / "stage_question"
AS_ASKED = (FIXTURES / "td3344-as-asked.yml").read_text(encoding="utf-8")
REWRITTEN = (FIXTURES / "td3344-rewritten.yml").read_text(encoding="utf-8")
DAYS = ("13 December", "14 December", "15 December", "16 December")
FOUR = stage_question.Choice(
    why="First read has sent it back 3 times, its limit",
    stages=("design", "first-read", "build"),
    stopped="design",
    required=("carry-on",),
    rounds=tuple((f"First read, {d}", "why") for d in DAYS),
)
ONE = replace(FOUR, rounds=())  # no round to account for


def good(**over) -> dict:
    doc = {
        "ask": "Should the window be kept, or dropped?",
        "answers": [
            {"label": "Keep it", "leads": "a session builds it as it stands", "move": "carry-on"},
            {"label": "Drop it", "leads": "a session designs it again without one", "move": "design"},
            {"label": "Not yet", "leads": "nobody works on it, and you are asked again in 30 days", "move": "not-yet"},
        ],
        "recommend": 1,
        "because": "Nothing else needs it.",
        "context": {"about": "This keeps a window open.", "open": "Nothing more is open."},
    }
    return {**doc, **over}


def answer(i: int, **over) -> dict:
    doc = good()
    doc["answers"][i].update(over)
    return doc


def context(**over) -> dict:
    doc = good()
    doc["context"].update(over)
    return doc


def problems(doc: dict | str, c: stage_question.Choice = ONE) -> str:
    got, bad = stage_question.read(doc if isinstance(doc, str) else yaml.safe_dump(doc, allow_unicode=True), c)
    assert (got is None) == bool(bad)
    return "\n".join(bad)


# -- the check -------------------------------------------------------------------------------------------------------


def test_the_designs_example_passes_and_the_question_it_rewrites_is_refused():
    text = (Path(__file__).parents[1] / "docs/design/4.9c-flows.md").read_text(encoding="utf-8")
    block = re.search(r"  ```yaml\n(  ask: .*?)  ```\n", text, re.DOTALL)
    assert block and textwrap.dedent(block.group(1)) == REWRITTEN, "the fixture is the design's example"
    got, bad = stage_question.read(REWRITTEN, FOUR)
    assert bad == [] and got is not None
    assert got.parts["rounds"][0].startswith("First read, 13 December: The check for a damaged copy missed")
    assert got.parts["recommend"] == "Drop the added Python"
    assert list(got.answers.values()) == [{"blocked": True}, {"blocked": True}, {"wait": True}]
    said = problems(AS_ASKED, FOUR)
    assert "`ask` is a template (what next, ended as)" in said
    assert "answer 1's label, 'Carry on', is the home's own wording" in said
    assert "`about` holds code" in said
    assert "`rounds` has 0 lines and there are 4 rounds" in said


def test_a_good_question_passes():
    assert problems(good()) == ""
    assert problems(good(recommend="none")) == ""
    assert problems(good(recommend=3)) == ""  # *Not yet* may be recommended


@pytest.mark.parametrize(
    ("doc", "words"),
    [
        (good(ask="Keep the window."), "rule 1"),
        (good(ask="Keep it? Or drop it?"), "rule 1"),
        (good(ask=""), "`ask` is missing"),
        (good(ask="The build is done, What  Next?"), "a template"),
        (good(ask="It left the flow, which stage next?"), "a template"),
        (good(ask="Why is it that Build ended as other?"), "a template"),
        (answer(0, leads="it is built as it stands"), "rule 2: answer 1"),
        (answer(0, label="CARRY ON with it"), "home's own wording"),
        (answer(0, label="Back to build"), "home's own wording"),
        (answer(0, label="Try the merge again."), "home's own wording"),
        (answer(0, label="Hold: <note>"), "is a form"),
        (answer(0, label="Keep it — all"), "a dash set apart"),
        (answer(0, label="Keep it (default)"), "a dash set apart or *(default)*"),
        (answer(0, label="k" * 81), "81 characters, past 80"),
        (answer(0, leads="a session " + "k" * 200), f"past {ANSWER_LINE_CAP}"),
        (answer(0, leads="a session builds | you read"), "holds a `|`"),
        (answer(0, label=""), "answer 1 has no `label`"),
        (answer(0, leads=""), "answer 1 has no `leads`"),
        (answer(0, move=""), "answer 1 has no `move`"),
        (answer(0, move="merge"), "`merge`, is not open here"),
        (answer(0, move="polish"), "`polish`, is not open here"),
        (answer(0, move="design"), "no answer makes `carry-on`"),
        (answer(1, label="keep it."), "two answers have the label"),
        (good(answers=good()["answers"][:1]), "give 2 to 4"),
        (good(answers=[*good()["answers"], *good()["answers"]]), "give 2 to 4"),
        (good(answers="Keep it"), "give 2 to 4"),
        (good(recommend=4), "1 to 3, or none"),
        (good(recommend="Keep it"), "1 to 3, or none"),
        (good(recommend=""), "`recommend` is missing"),
        (good(because=""), "`because` is missing"),
        (good(because="so " * 31), "`because` has 31 words, past 30"),
        (good(because="See ask_words() for it."), "`because` holds code (ask_words())"),
        (good(context="words"), "`about` is missing"),
        (context(about="so " * 61), "`about` has 61 words, past 60"),
        (context(about="As §4 says."), "`about` holds code (§)"),
        (context(open=""), "`open` is missing"),
        (context(open="so " * 61), "`open` has 61 words, past 60"),
        (context(open="Read `x.py` first."), "`open` holds code"),
        (context(rounds=["One that was never made."]), "`rounds` has 1 lines and there are 0"),
        (good(because="Keep it — nothing else needs it."), "cannot hold it"),
        ("ask: a: b: c", "is not YAML"),
        ("- ask", "is not a mapping"),
        ("[" * 5000, "nested too deeply"),
        ("ask: " + "k" * 16_400, "past 16 KB"),
    ],
)
def test_each_rule_of_the_check_has_a_refusal_of_its_own(doc, words):
    assert words in problems(doc)


def test_a_rounds_line_is_held_to_its_length_and_to_plain_words_and_every_problem_is_listed_at_once():
    two = replace(ONE, rounds=(("First read, 1 May", ""), ("First read, 2 May", "")))
    said = problems(context(rounds=["so " * 31, "It broke `x`."]), two)
    assert "`rounds 1` has 31 words, past 30" in said and "`rounds 2` holds code" in said
    assert "there are 2 rounds" in problems(good(), two)  # required wherever there is one


@pytest.mark.parametrize("label", ["Not yet", "NOT YET.", "Keep waiting", "keep  waiting."])
@pytest.mark.parametrize("move", ["carry-on", "design", "archive"])
def test_a_waiting_label_goes_with_no_move_that_lifts(label, move):
    doc = good(answers=[*good()["answers"][:2], {"label": label, "leads": "a session waits", "move": move}])
    assert "only waits" in problems(doc)


@pytest.mark.parametrize("label", ["Keep waiting", "Keep waiting.", "Park it"])
def test_not_yet_is_the_one_label_of_its_move(label):
    assert "whose label is *Not yet*" in problems(answer(2, label=label))


def test_yes_and_no_are_labels_though_yaml_reads_them_as_truth():
    text = (
        "ask: Is the window kept?\nanswers:\n  - {label: Yes, leads: a session keeps it, move: carry-on}\n"
        "  - {label: No, leads: a session drops it, move: design}\nrecommend: none\nbecause: Either will do.\n"
        "context: {about: A window., open: Nothing.}\n"
    )
    got, bad = stage_question.read(text, ONE)
    assert bad == [] and list(got.answers) == ["Yes — a session keeps it", "No — a session drops it"]


def test_the_homes_words_on_an_archive_answer_are_added_once_and_counted():
    held = replace(ONE, pr=9)
    doc = answer(1, label="Drop it", leads="the home archives the entry.", move="archive")
    got, bad = stage_question.read(yaml.safe_dump(doc), held)
    assert bad == []
    assert "Drop it — the home archives the entry; its open pull request is closed too" in got.answers
    doc["answers"][1]["leads"] = "the home archives it; its open pull request is closed too."
    got, _ = stage_question.read(yaml.safe_dump(doc), held)
    assert list(got.answers)[1].count("closed too") == 1
    got, _ = stage_question.read(yaml.safe_dump(doc | {"answers": answer(1, move="archive")["answers"]}), ONE)
    assert not any("closed too" in a for a in got.answers), "no pull request is named"
    doc["answers"][1]["leads"] = "the home archives " + "k" * 150
    assert "37 of them the home's own words" in problems(doc, held)
    assert problems(doc, ONE) == ""


def test_the_flows_own_answer_is_added_where_none_of_the_sessions_goes_to_its_stage():
    flow = {"Design it — a session takes it to design": "design", "Build it — a session takes it to build": "build"}
    c = stage_question.Choice(why="w", stages=("design", "build"), flow=flow)
    doc = good(answers=[good()["answers"][1], good()["answers"][2]])
    got, bad = stage_question.read(yaml.safe_dump(doc), c)
    assert bad == [] and list(got.answers)[2:] == ["Build it — a session takes it to build"]
    doc["answers"][0]["label"] = "Build it"
    assert "the flow's own answers are among them" in problems(doc, c)


@pytest.mark.parametrize("label", ["Not yet", "keep waiting."])
def test_a_flows_answer_that_only_waits_is_refused_by_the_flows_check(label):
    doc = copy.deepcopy(FLOW)
    doc["stages"][0]["other"] = {"to": "person", "answers": {label: "review"}}
    assert "only waits" in " ".join(flow3.check(doc).problems)
    doc["stages"][0]["other"] = {"to": "person", "answers": {"Read it": "review"}}
    assert "only waits" not in " ".join(flow3.check(doc).problems)


# -- the end ---------------------------------------------------------------------------------------------------------


class Facts(Fake):
    """The forge's facts with the entry's `Blocked by` on the default branch."""

    blocked = ""

    def text_at(self, path, ref):
        if ref != "trunk":
            return None  # `work-pushed` reads the entry's list at the pull request's own refs, which has no `Group:`
        assert path == "docs/ledger/TD-7.md"
        by = f"**Blocked by:** {self.blocked}\n" if self.blocked else ""
        return f"## TD-7: x\n\n**Status:** Open\n{by}\n**Why:** x\n"


def _ended(store, outcome, reason="why", question=None, *, facts=None, doc=FLOW, can_ask=True):
    if isinstance(question, dict):
        question = yaml.safe_dump(question, allow_unicode=True)
    return end(
        store,
        "TD-7",
        ME,
        outcome,
        reason,
        doc,
        facts or Facts(_pr()),
        "paul",
        review_counts=(1, 1),
        question=question,
        can_ask=can_ask,
        default="trunk",
    )


def _store(stage="build", **kw) -> Store:
    return Store({**new_record("TD-7", "t", stage, holder=ME), **kw})


def _row(stage, outcome, day, reason):
    return {"from": stage, "to": "build", "outcome": outcome, "reason": reason, "at": f"2026-12-{day}T10:00:00Z"}


def at_limit() -> Store:
    history = [
        _row("review", "changes-wanted", "10", "before the answer"),
        {**_row("build", "answer", "11", "Go"), "by": "paul"},
        _row("review", "changes-wanted", "12", "the first thing " + "x" * 400),
        _row("build", "work-pushed", "13", ""),
        _row("merge", "refused", "14", "the gate failed on ledger"),
    ]
    return _store("review", branch="td7-x", pr=9, counts={"review:changes-wanted": 3}, moves=6, history=history)


FLOW_SENDS = copy.deepcopy(FLOW)
FLOW_SENDS["stages"][0]["other"] = {"to": "person", "answers": {"Read it": "review"}}


@pytest.mark.parametrize(
    ("store", "outcome", "doc", "words"),
    [
        (at_limit, "changes-wanted", FLOW, "Review has sent it back 3 times, its limit"),
        (lambda: _store(moves=25), "work-pushed", FLOW, "it has made 25 moves between stages"),
        (_store, "not-needed", FLOW, "Build ended as not needed, which its flow leaves to them"),
        (_store, "other", FLOW_SENDS, "the flow sends other from Build to them"),
    ],
)
def test_an_end_that_goes_to_the_person_is_refused_without_its_question(store, outcome, doc, words):
    store, facts = store(), Facts(_pr())
    was = copy.deepcopy(store.record)
    with pytest.raises(Refused) as e:
        _ended(store, outcome, doc=doc, facts=facts)
    said = str(e.value)
    assert words in said and "--question <file>" in said and "recommend:" in said and "`not-yet`" in said
    assert "The home adds it where none of your answers makes this move" in said
    assert store.record == was and store.writes == 0 and facts.posted == []


def test_the_refusal_names_the_moves_and_each_round_with_the_opening_of_its_reason():
    with pytest.raises(Refused) as e:
        _ended(at_limit(), "changes-wanted", "the newest thing")
    said = str(e.value)
    assert "At least one answer makes each of: `carry-on`." in said and "to the stage build" in said
    assert "#9 is closed too" in said
    rounds = re.findall(r"^\d\. (.*)$", said, re.MULTILINE)
    assert len(rounds) == 3 and "before the answer" not in said
    assert rounds[0].startswith("Review, 12 December: the first thing") and rounds[0].endswith("…")
    assert rounds[1] == "Merge, 14 December: the gate failed on ledger"
    assert rounds[2].startswith("Review, ") and rounds[2].endswith(": the newest thing")
    with pytest.raises(Refused, match="each of: `archive`, `build`"):
        _ended(_store(), "not-needed")
    with pytest.raises(Refused, match="Read it — a session takes it to review"):
        _ended(_store(), "other", doc=FLOW_SENDS)


def limit_question() -> dict:
    doc = good()
    doc["answers"][1]["move"] = "build"
    doc["context"]["rounds"] = ["It lost a window.", "The merge was held.", "It lost another."]
    return doc


def test_the_same_end_with_its_question_is_taken_in_the_sessions_words():
    store, facts = at_limit(), Facts(_pr())
    assert _ended(store, "changes-wanted", "the newest  thing", limit_question(), facts=facts)["went"] == "person"
    r, intent = store.record, store.intent
    assert r["blocked"] == {"to": "build", "count": "review:changes-wanted"} and r["holder"] is None
    assert len(facts.posted) == 1 and r["verdicts"]["review"]["outcome"] == "changes-wanted"
    assert intent["ask"] == "Should the window be kept, or dropped?"
    assert list(intent["answers"].values()) == [{"blocked": True}, "build", {"wait": True}]
    parts = intent["parts"]
    assert parts["by"] == ME and parts["full"] == "the newest thing" and parts["links"] == ["Pull request #9"]
    assert parts["rounds"][0] == "Review, 12 December: It lost a window." and parts["recommend"] == "Keep it"
    assert store.linked == HEAD


def test_a_question_that_fails_is_refused_with_every_problem_and_nothing_is_posted():
    store, facts = at_limit(), Facts(_pr())
    doc = limit_question() | {"ask": "Review ended as changes wanted, what next?", "because": ""}
    with pytest.raises(Refused) as e:
        _ended(store, "changes-wanted", "x", doc, facts=facts)
    assert "a template" in str(e.value) and "`because` is missing" in str(e.value)
    assert store.writes == 0 and facts.posted == []


@pytest.mark.parametrize("question", [None, "not: [read"])
def test_an_end_that_goes_elsewhere_is_taken_with_or_without_a_question(question):
    assert _ended(_store(), "work-pushed", "", question)["went"] == "review"


def test_no_question_is_asked_of_an_old_client_or_where_the_entry_already_waits_on_the_person():
    store = _store()
    assert _ended(store, "not-needed", can_ask=False)["went"] == "person"
    assert store.intent["parts"]["about"].startswith(stagerecord.FALLBACK_OPENING)
    facts = Facts(_pr())
    facts.blocked = "TD-3, decision (Paul)"
    store = _store()
    assert _ended(store, "not-needed", facts=facts)["went"] == "person"
    assert store.intent["parts"]["by"] is None
    facts.blocked = "decision (ana)"
    with pytest.raises(Refused, match="--question"):
        _ended(_store(), "not-needed", facts=facts)


def test_the_fact_is_checked_before_the_question_is_asked_for():
    with pytest.raises(Refused, match="precheck is not green"):
        _ended(_store(moves=25), "work-pushed", facts=Facts(_pr(precheck=False)))


def test_the_fallbacks_archive_answer_says_the_open_pull_request_is_closed():
    closed = f"{stage_end.ARCHIVE}; its open pull request is closed too"
    store = _store(pr=9)
    _ended(store, "not-needed", can_ask=False)
    assert store.intent["answers"][closed] == {"archive": True} and stage_end.ARCHIVE not in store.intent["answers"]
    store = _store()
    _ended(store, "not-needed", can_ask=False, facts=Facts(None))
    assert stage_end.ARCHIVE in store.intent["answers"]


@pytest.mark.parametrize("ref", ["audit:core/docs", "pr:41", "board:1a2b3c4d"])
def test_an_audits_and_a_jobs_end_refuse_a_question(monkeypatch, tmp_path, ref):
    import contextlib

    class Nothing:
        def __init__(self, _root):
            pass

        def locked(self):
            return contextlib.nullcontext()

    monkeypatch.setattr(stage_end, "StageStore", Nothing)
    where = {"root": str(tmp_path), "directory": str(tmp_path), "team": "t", "caller": ME}
    got = stage_end.call(**where, tid=ref, outcome="other", reason="x", question="ask: x", can_ask=True)
    assert "an audit's and a job's end take none" in got["refused"]


# -- the command, the host agent and the prompt ----------------------------------------------------------------------


def test_the_command_sends_the_file_whole_and_always_says_it_can_send_one(monkeypatch, tmp_path, capsys):
    from shiftlead import cli

    sent: list[dict] = []
    monkeypatch.setattr(cli, "_own_session", lambda _args: ME)
    monkeypatch.setattr(
        cli, "call_sync", lambda _m, **kw: sent.append(kw) or {"entry": "TD-7", "outcome": "ship", "went": "merge"}
    )
    parser = cli.build_parser()

    def run(*argv):
        args = parser.parse_args(["stage", "end", "other", "--reason", "x", *argv])
        return args.fn(args)

    file = tmp_path / "q.yml"
    file.write_text(REWRITTEN)
    assert run() == 0 and run("--question", str(file)) == 0
    assert sent[0]["can_ask"] is True and "question" not in sent[0]
    assert sent[1]["can_ask"] is True and sent[1]["question"] == REWRITTEN
    assert run("--question", str(tmp_path / "none.yml")) == 1
    file.write_text("k" * (16 * 1024 + 1))
    assert run("--question", str(file)) == 1
    assert len(sent) == 2 and "past 16 KB" in capsys.readouterr().err


def test_the_host_agent_passes_the_question_and_what_the_client_can_do(monkeypatch):
    got: list[dict] = []
    body = SimpleNamespace(call=lambda **kw: got.append(kw) or {"entry": "TD-7", "went": "person"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)
    monkeypatch.setattr(agent_stage.gatesweep, "origin_url", lambda _root: "git@github.com:o/r.git")
    asyncio.run(_Agent().rpc_stage_end(ME, "other", reason="x", caller=ME, question="ask: x", can_ask=True))
    asyncio.run(_Agent().rpc_stage_end(ME, "other", reason="x", caller=ME))
    assert (got[0]["question"], got[0]["can_ask"]) == ("ask: x", True)
    assert "question" not in got[1] and "can_ask" not in got[1]


def test_a_stages_session_is_told_its_end_to_the_person_is_refused_once():
    for stage, key in ((FLOW["stages"][0], "build"), (FLOW["stages"][1], "review")):
        told = stage_start.told(stage, key, stage_start.Work(entry="TD-7"), adds_review=False)
        assert "refused once" in told and "`--question <file>`" in told
    job = stage_start.told(FLOW["stages"][1], "review", stage_start.Work(entry="pr:41"), adds_review=False)
    assert "--question" not in job, "a job's end takes no question"
    skill = (Path(stage_start.__file__).parent / "skill.md").read_text(encoding="utf-8")
    assert "`--question <file>`" in skill


# -- landed, and answered --------------------------------------------------------------------------------------------


def _doc() -> dict:
    return copy.deepcopy(FLOW)


def _landed(repo: Path, question: dict, **over) -> StageStore:
    """The question an end at a limit raised, landed on the entry and the board."""
    store = StageStore(repo)
    store.ensure_branch()
    record = new_record("TD-190", "t", "review", holder=ME)
    record.update(counts={"review:changes-wanted": 3, "build:work-pushed": 1}, moves=7, branch="td190-x", pr=9)
    store.put_entry({**record, **over}, "entered")
    end(
        store,
        "TD-190",
        ME,
        "changes-wanted",
        "The whole review, long.",
        _doc(),
        Facts(_pr(branch="td190-x")),
        "paul",
        review_counts=(1, 1),
        question=yaml.safe_dump(question),
        can_ask=True,
    )
    store.land_intent("TD-190")
    return store


def _choices() -> dict:
    return {
        "ask": "Should the window be kept, or dropped?",
        "answers": [
            {"label": "Keep it whole", "leads": "a session keeps it as it is", "move": "carry-on"},
            {"label": "Keep half of it", "leads": "a session cuts it down", "move": "carry-on"},
            {"label": "Drop it", "leads": "the home archives it", "move": "archive"},
            {"label": "Not yet", "leads": "nobody works on it, and you are asked again in 30 days", "move": "not-yet"},
        ],
        "recommend": 2,
        "because": "Half of it is all anyone uses.",
        "context": {"about": "A window.", "rounds": ["It lost a window."], "open": "Nothing else."},
    }


def _press(store: StageStore, repo: Path, label: str) -> str:
    """The person's decide on the item, and the mark of the question it answered."""
    item = _item_of(repo)
    board.write_back(repo, None, "", "decide", key=f"board:{item.id[-8:]}", answer=label)
    return store.entry("TD-190")["asked"]["nonce"]


def _answered(store: StageStore, label: str, nonce: str, **reading):
    s = Reading(lifted=label, lifted_for=nonce, **reading)
    act = choose(store.entry("TD-190"), s)
    assert act == Act("answer")
    return make(store, "TD-190", act, s, _doc(), "paul")


def test_the_landed_question_states_the_decision_its_choices_its_rounds_and_one_recommendation(repo):
    store = _landed(repo, _choices())
    item, entry = _item_of(repo), _on_main(repo, "TD-190")
    assert item.words == "Should the window be kept, or dropped?"
    assert item.default == "Keep half of it" and item.answers[0] == "Keep half of it"
    assert "**Recommended:** Keep half of it — Half of it is all anyone uses." in item.raw
    assert re.search(r"- Review, \d+ \w+: It lost a window\.", item.raw)
    assert "Still open: Nothing else." in item.raw and "- Pull request #9" in item.raw
    assert "**In full:** The whole review, long." in item.raw and "The whole review" not in entry
    assert "Drop it — the home archives it; its open pull request is closed too" in item.raw
    assert "Drop it — the home archives it; its open pull request is closed too" in entry
    lifts = re.search(r"^\*\*Lifts:\*\* (.*)$", entry, re.MULTILINE).group(1)
    assert lifts == "Keep half of it | Keep it whole | Drop it | Something else: <what>"
    record = store.entry("TD-190")
    assert set(record["answers"]) == {"Keep half of it", "Keep it whole", "Drop it", "Something else: <what>"}
    assert record["asked"]["parts"]["by"] == ME


def test_not_yet_leaves_the_gate_standing_and_the_record_waiting(repo):
    store = _landed(repo, _choices())
    _press(store, repo, "Not yet")
    entry = _on_main(repo, "TD-190")
    assert "**Blocked by:** decision (paul)" in entry and "kept waiting: decision (paul)" in entry
    assert not [it for it in _items(repo) if it.closed is None and "TD-190" in (it.context or "")]
    assert choose(store.entry("TD-190"), Reading(gate=True)) is None
    assert board.reasked(entry) == (0, board.FIRST_ASKED)  # the sweep asks the same question again


@pytest.mark.parametrize(
    ("label", "words"),
    [
        ("Keep it whole", "Keep it whole — a session keeps it as it is"),
        ("Keep half of it", "Keep half of it — a session cuts it down"),
    ],
)
def test_two_answers_with_one_move_reach_the_next_session_as_different_words(repo, label, words):
    store = _landed(repo, _choices())
    nonce = _press(store, repo, label)
    assert f'answer "{label}"' in _on_main(repo, "TD-190")
    assert _answered(store, label, nonce, pr_state="open").made
    got = store.entry("TD-190")
    assert got["stage"] == "build" and got["answer"] == words and got["history"][-1]["reason"] == words
    assert got["counts"] == {"build:work-pushed": 1} and got["moves"] == 0
    assert stage_make._came(got, "build") == ("The whole review, long. (`changes-wanted` at `review`)", words)


def test_an_answer_at_a_limit_that_names_a_stage_restarts_the_counts_too(repo):
    doc = _choices()
    doc["answers"][0] = {"label": "Read it again", "leads": "a session reads it afresh", "move": "Review"}
    store = _landed(repo, doc)
    nonce = _press(store, repo, "Read it again")
    assert _answered(store, "Read it again", nonce, pr_state="open").made
    got = store.entry("TD-190")
    assert (got["stage"], got["moves"], got["counts"]) == ("review", 0, {"build:work-pushed": 1})


def test_an_answer_elsewhere_restarts_no_count(repo):
    store = StageStore(repo)
    store.ensure_branch()
    asked = {"nonce": "n1", "answers": {"Read it — a session reads it": "review"}}
    record = {**new_record("TD-190", "t", "build"), "waits": "person", "asked": asked, "answers": {"Read it": "review"}}
    store.put_entry({**record, "counts": {"build:work-pushed": 2}, "moves": 5}, "waits")
    assert _answered(store, "Read it", "n1").made
    got = store.entry("TD-190")
    assert (got["stage"], got["moves"], got["counts"]) == ("review", 5, {"build:work-pushed": 2})


# -- an answer that archives -----------------------------------------------------------------------------------------


def _reads_closed(monkeypatch) -> None:
    """The forge as an archiving answer reads it after its close: closed unmerged, with nothing filed (§4.9c)."""
    closed = stage_end.PullRequest(9, "a" * 40, "td190-x", "CLOSED", False, True, ("src/x.py",))
    monkeypatch.setattr(stage_end.ForgeFacts, "pull_request", lambda *_a: closed)
    monkeypatch.setattr(stage_end.ForgeFacts, "files_of", lambda *_a: ["src/x.py"])


@pytest.fixture
def dropped(repo, monkeypatch):
    """A record whose person pressed *Drop it*, with what closed and archived, in order."""
    store = StageStore(repo)
    store.ensure_branch()
    asked = {"nonce": "n1", "answers": {"Drop it — the home archives it": {"archive": True}}}
    record = {**new_record("TD-190", "t", "build"), "waits": "person", "pr": 9, "branch": "td190-x"}
    store.put_entry({**record, "asked": asked, "answers": {"Drop it": {"archive": True}}}, "waits")
    did: list[tuple] = []

    def close(_self, number, comment, branch):
        did.append(("close", number, branch, comment))

    monkeypatch.setattr(stage_end.ForgeFacts, "close_pull_request", close)
    _reads_closed(monkeypatch)
    monkeypatch.setattr(StageStore, "archive", lambda _self, tid, why: did.append(("archive", tid, why)) or {"pr": 5})
    return SimpleNamespace(store=store, did=did)


def test_an_answer_that_archives_closes_the_open_pull_request_and_then_archives(dropped):
    assert _answered(dropped.store, "Drop it", "n1", pr_state="open").made
    (close, archive) = dropped.did
    assert close[:3] == ("close", 9, "td190-x")
    assert "TD-190" in close[3] and "Drop it — the home archives it" in close[3]
    assert archive == ("archive", "TD-190", "the person's answer: Drop it — the home archives it")
    # closed, it is no order of the seat for pull requests nobody holds, whose readings hold open ones alone
    assert pr_objects([], dropped.store.entries(), {}) == {}


@pytest.mark.parametrize("state", ["closed", None])
def test_a_pull_request_already_closed_or_none_archives_at_once(dropped, state):
    if state is None:
        dropped.store.put_entry({**dropped.store.entry("TD-190"), "pr": None, "branch": None}, "none")
    assert _answered(dropped.store, "Drop it", "n1", pr_state=state).made
    assert [d[0] for d in dropped.did] == ["archive"]


def test_a_close_that_fails_archives_nothing_and_the_next_pass_tries_both(dropped, monkeypatch):
    was = dropped.store.entry("TD-190")
    tries = []

    def close(_self, number, _comment, _branch):
        tries.append(number)
        if len(tries) == 1:
            raise Refused("the forge did not answer: try again")

    monkeypatch.setattr(stage_end.ForgeFacts, "close_pull_request", close)
    got = _answered(dropped.store, "Drop it", "n1", pr_state="open")
    assert not got.made and "could not be closed" in got.why
    assert dropped.did == [] and dropped.store.entry("TD-190") == was
    assert _answered(dropped.store, "Drop it", "n1", pr_state="open").made
    assert tries == [9, 9] and [d[0] for d in dropped.did] == ["archive"]


def test_one_that_merged_before_the_close_is_read_as_merged_on_the_next_pass(dropped, monkeypatch):
    def close(*_a):
        raise Refused("the forge did not answer (it was already merged): try again")

    monkeypatch.setattr(stage_end.ForgeFacts, "close_pull_request", close)
    assert not _answered(dropped.store, "Drop it", "n1", pr_state="open").made
    noted = []
    monkeypatch.setattr(StageStore, "note_unapplied", lambda _self, *a: noted.append(a) or {"commit": "abc"})
    assert _answered(dropped.store, "Drop it", "n1", pr_state="merged").made
    assert noted == [("TD-190", "Drop it", "n1")] and dropped.did == []


def test_the_archive_lands_on_the_entry_with_the_answers_words(repo, monkeypatch):
    monkeypatch.setattr(stage_end.ForgeFacts, "close_pull_request", lambda *_a: None)
    _reads_closed(monkeypatch)
    store = _landed(repo, _choices())
    nonce = _press(store, repo, "Drop it")
    assert _answered(store, "Drop it", nonce, pr_state="open").made
    git(repo, "fetch", "-q", "origin")
    text = git(repo, "show", "origin/main:docs/ledger/archive/TD-190.md")
    assert "the person's answer: Drop it — the home archives it; its open pull request is closed too" in text


def test_a_question_the_home_asks_after_a_merge_or_a_close_says_nothing_of_closing():
    answers = {stage_end.ARCHIVE: {"archive": True}, "Back — a session": "build"}
    assert stagerecord.with_closing(answers, 9, "merged") == answers
    assert stagerecord.with_closing(answers, 9, "closed") == answers
    assert stagerecord.with_closing(answers, None) == answers
    once = stagerecord.with_closing(answers, 9, "open")
    assert stagerecord.with_closing(once, 9) == once and len(once) == 2


def test_the_trial_the_check_makes_is_the_writers_own_refusal():
    parts = {"about": "x", "rounds": [], "open": "y", "because": "z"}
    assert board.question_refused("Which?", ["A — a session", "Not yet — you wait"], parts, 1) is None
    assert board.question_refused("Which?", ["A — a session", "A — you wait"], parts, None)
    assert json.dumps(stagerecord.WAIT) == '{"wait": true}' and ledgerboard.waiting_only("Not yet")
