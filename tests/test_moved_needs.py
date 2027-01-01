"""TD-3595, design §4.4b *What needs the person is on its entry*: a moved repo's questions and steps are read from
its entries (`person_needs`), one item each on the Queue, the Inbox and the Repo page, counted once, beside a repo
that has not moved, which reads as it did."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from markupsafe import Markup
from test_queue import NOW, _cards, _entry, _repo

from sessionorc import ledger, queue, settle
from shiftlead import cardtext, teamrun
from shiftlead.ui import org as org_mod
from shiftlead.ui import ticket
from shiftlead.ui.app import board_in_full, ledger_for_you, templates
from shiftlead.ui.common import short_date
from shiftlead.ui.queue import attach, card_index, queue_view, split_later

ONE = templates.get_template("queue_mail.html")
CARD = templates.env.get_template("queue_card.html").module.card
TODAY = NOW.date()
PREAMBLE = "Ledgerboard: 4\nPeople: paul\n\n"


def _day(back: int) -> str:
    return (TODAY - timedelta(days=back)).isoformat()


def _q(n: int, title: str, blocked: str = "decision (paul)", body: str = "", **fields: str) -> str:
    """One moved entry: its header, then `body`'s sections."""
    head = {"Owner": "grinder", "Kind": "build", "Priority": "High", **fields}
    if blocked:
        head["Blocked_by"] = blocked
    return _entry(n, title, **head) + body


def _ask(words: str = "Do it?", *, extra: str = "", log: str = "") -> str:
    got = f"**Ask:** {words}\n\n**Answers:** Go — I do it (default) | Hold: <note>\n\n**Lifts:** Go\n\n{extra}"
    return got + (f"**Log:**\n{log}\n\n" if log else "")


def _answered(back: int, words: str = "Hold: not this week") -> str:
    return (
        f"- {_day(back + 1)}: gate added: decision (paul) — by x\n"
        f'- {_day(back)}: answered: decision (paul) — by paul; answer "{words}"'
    )


def _moved(tmp: Path, *entries: str, name: str = "m") -> tuple[str, dict]:
    root, r = _repo(tmp, name, [PREAMBLE, *entries])
    settle.mark_waits(r["ledger"]["entries"], NOW)  # as the home marks them
    return root, r


def _by_id(r: dict) -> dict[str, dict]:
    return {e["id"]: e for e in r["ledger"]["entries"]}


def _view(repos: dict, whole: bool = False) -> dict:
    """The Queue page's view as the page builds it, or a card's own page's (`whole`)."""
    q = _cards(repos, [])
    lf = ledger_for_you(repos, [], {}, now=NOW)
    later = split_later(lf, [], card_index(q), entries=lf.get("entries"))[2]
    mail = attach(
        {},
        lambda e, sec: Markup(
            ONE.render(e=e, section=sec, board_choices={}, own=e.get("name") or "", whole_folds=whole)
        ),
        later,
        lambda c, item, on_row, *_: {"repo": "m", "ref": item},
    )
    return queue_view(q, NOW, mail)


def _cards_of(v: dict) -> dict[str, tuple[str, dict]]:
    return {c["id"]: (g, c) for g in ("in_progress", "waiting", "up_next") for c in v.get(g) or ()}


def _rows(repos: dict) -> dict[str, dict]:
    return {x["row_id"]: x for g in ledger_for_you(repos, [], {}, now=NOW)["groups"] for x in g["rows"]}


@pytest.mark.unit
def test_each_state_of_the_record_counts_and_draws_as_the_table_says(tmp_path):
    root, r = _moved(
        tmp_path,
        _q(1, "now", body=_ask()),
        _q(2, "a step", "step (paul)", "**Last step:** Deploy it.\n\n"),
        _q(3, "waiting", body=_ask(), **{"Asks_again": _day(-9)}),
        _q(4, "answered", body=_ask(log=_answered(1))),
        _q(5, "returned", body=_ask(log=_answered(3))),
        _q(6, "early", "TD-007, decision (paul)", _ask()),
        _q(7, "a build in flight", ""),
    )
    assert r["ledger"]["moved"]
    got = {i: (e.get("need") or {}).get("state") for i, e in _by_id(r).items() if e["id"] != "TD-007"}
    assert got == {
        "TD-001": "now", "TD-002": "now", "TD-003": "waiting", "TD-004": "answered", "TD-005": "returned",
        "TD-006": "early",
    }  # fmt: skip
    counted = {i: (ledger.classify(e)["counts"], ledger.classify(e)["why"]) for i, e in _by_id(r).items()}
    assert counted["TD-001"] == ("for-you", "waits on your decision")
    assert counted["TD-002"] == ("for-you", "yours to do")
    assert counted["TD-003"] == ("blocked", f"you said not yet, asks again {_day(-9)}")
    assert counted["TD-004"] == ("blocked", "your answer waits for a session")
    assert counted["TD-005"][0] == counted["TD-006"][0] == "for-you"
    assert r["ledger"]["by_kind"]["for-you"] == 4 and r["ledger"]["by_kind"]["blocked"] == 2

    rows = _rows({root: r})
    assert set(rows) == {f"ledger:m:TD-00{n}" for n in (1, 2, 3, 5, 6)}, "answered is a session's move"
    assert rows["ledger:m:TD-002"]["kind"] == "ledger · yours" and rows["ledger:m:TD-002"]["why"] == "yours"
    assert rows["ledger:m:TD-001"]["kind"] == "ledger · your decision"
    assert rows["ledger:m:TD-001"]["answers"] == ["Go", "Hold: <note>"]
    assert rows["ledger:m:TD-001"]["default"] == "Go" and rows["ledger:m:TD-001"]["ask"] == "Do it?"
    said = "you answered “Hold: not this week” 3 days ago, and nobody has acted on it"
    assert rows["ledger:m:TD-005"]["answer_line"] == said
    assert ledger_for_you({root: r}, [], {}, now=NOW)["n"] == 3, "the one put off and the early one are counted nowhere"

    v = _view({root: r})
    cards = _cards_of(v)
    items = [m["item"] for _g, c in cards.values() for k in ("decide", "do") for m in c["wants"].get(k) or ()]
    assert sorted(items) == ["m#TD-001", "m#TD-002", "m#TD-005"], "one item each, the early one in the grey section"
    assert sum(c["wants"]["n"]["decide"] + c["wants"]["n"]["do"] for _g, c in cards.values()) == 3
    html = "".join(str(CARD(c)) for _g, c in cards.values())
    assert "You answered “Hold: not this week” 3 days ago, and nobody has acted on it." in html
    state = cards["m#TD-004"][1]["top"]["state"]
    assert state == "your answer waits for a session"


@pytest.mark.unit
def test_a_press_on_an_answer_that_came_back_keeps_what_was_answered(tmp_path):
    """The mark ends the row's need, not the line that says what was answered: a fresh reading says what a held one
    keeps (`queue.lay_held`)."""
    root, r = _moved(tmp_path, _q(1, "returned", body=_ask(log=_answered(3))))
    before = _cards({root: r}, [])
    _by_id(r)["TD-001"]["applying"] = {"label": "Go"}
    row = _cards({root: r}, [])["cards"][0]["top"]
    assert row["needs"] is None and row["applying"] == {"label": "Go"}
    said = "you answered “Hold: not this week” 3 days ago, and nobody has acted on it"
    assert row["answer_line"] == before["cards"][0]["top"]["answer_line"] == said


@pytest.mark.unit
def test_an_answer_turns_returned_on_its_third_day_and_outranks_a_blocker_in_flight(tmp_path):
    for back, state in ((2, "answered"), (3, "returned")):
        q = _q(1, "q", "TD-002, decision (paul)", _ask(log=_answered(back)))
        _root, r = _moved(tmp_path / str(back), q, _q(2, "b", ""))
        assert _by_id(r)["TD-001"]["need"]["state"] == state, "never `early`: what was said is no question to come"


@pytest.mark.unit
@pytest.mark.parametrize(("body", "state"), [(_ask(), "now"), (_ask(log=_answered(1)), "answered")])
def test_a_covered_part_has_no_item_and_reads_waiting_on_its_question(tmp_path, body, state):
    root, r = _moved(
        tmp_path,
        _q(1, "the design", body=body.replace("**Lifts:**", "**Covers:** TD-002\n\n**Lifts:**")),
        _q(2, "a part", **{"Part_of": "TD-001"}),
    )
    e = _by_id(r)
    assert e["TD-001"]["need"]["state"] == state
    assert "need" not in e["TD-002"] and e["TD-002"]["covered_by"] == "TD-001"
    assert ledger.classify(e["TD-002"]) | {} == {
        "page": "blocked", "counts": "blocked", "held": "covered", "why": "waits on TD-001's question"
    }  # fmt: skip
    assert "ledger:m:TD-002" not in _rows({root: r})
    rows = [x for c in _cards({root: r}, [])["cards"] for x in (c["top"], *c["rows"]) if x["qid"] == "m#TD-002"]
    assert rows[0]["state"] == "waits on TD-001's question"


@pytest.mark.unit
def test_a_covered_part_of_a_waiting_question_waits_on_it_too(tmp_path):
    body = _ask(extra="**Covers:** TD-002\n\n")
    root, r = _moved(
        tmp_path, _q(1, "the design", body=body, **{"Asks_again": _day(-5)}), _q(2, "a part", **{"Part_of": "TD-001"})
    )
    assert ledger.classify(_by_id(r)["TD-002"])["why"] == "waits on TD-001's question"
    group, c = _cards_of(_view({root: r}))["m#TD-001"]
    assert group == "waiting" and not c["wants"]["n"]["decide"]


@pytest.mark.unit
def test_a_gate_with_no_sentence_and_no_cover_is_drawn_by_the_entrys_title(tmp_path):
    root, r = _moved(tmp_path, _q(1, "the old title", "step (paul)"))
    row = _rows({root: r})["ledger:m:TD-001"]
    assert (row["ask"], row["why"], row["answers"]) == ("the old title", "yours", [])
    assert _cards_of(_view({root: r}))["m#TD-001"][1]["wants"]["n"]["do"] == 1
    lf = ledger_for_you({root: r}, [], {}, now=NOW)
    html = str(templates.get_template("ledger_for_you.html").render(lf=lf, origin=""))
    assert ">Done</button>" in html, "a step draws Done on the Repo page's row and in *Later* too"


@pytest.mark.unit
def test_an_unnumbered_entry_is_drawn_by_title_with_no_number_and_no_press(tmp_path):
    loose = (
        "## Buy the thing\n<!-- ledgerboard: unnumbered/2026-12-01-deadbeef.md -->\n\n**Priority:** Low\n"
        "**Blocked by:** step (paul)\n\n**Last step:** Buy it.\n"
    )
    root, r = _moved(tmp_path, _q(1, "a build", ""), loose)
    assert [u["title"] for u in r["ledger"]["unnumbered"]] == ["Buy the thing"]
    lf = ledger_for_you({root: r}, [], {}, now=NOW)
    (row,) = lf["groups"][0]["rows"]
    assert row["unnumbered"] and row["title"] == "Buy the thing" and lf["n"] == 1
    html = str(templates.get_template("ledger_for_you.html").render(lf=lf, origin=""))
    assert "no number yet" in html and 'data-act="' not in html.split("mfoot")[1]


@pytest.mark.unit
def test_a_waiting_question_alone_on_its_card_waits_under_its_date_with_every_control(tmp_path):
    root, r = _moved(tmp_path, _q(1, "q", body=_ask(), **{"Asks_again": _day(-9)}))
    group, c = _cards_of(_view({root: r}))["m#TD-001"]
    assert group == "waiting" and c["status"] == "waiting" and not c["lneed"]
    assert (c["wait"]["id"], c["wait"]["phrase"]) == ("m#TD-001", "asks you again Oct 25")
    assert not c["wants"]["n"]["decide"]
    html = str(CARD(c))
    for kept in ("Go", "Hold", "Lift the hold", "Start session", ">Open</a>"):
        assert kept in html, kept
    assert 'data-moved="1"' in html  # its ⋯ says the words go to the ledger (§4.4b)
    assert "asks you again Oct 25" in html and "waits until" not in html
    block = ticket.block(c)
    assert (block["word"], block["lines"][0]["text"]) == ("Oct 25", "asks you again then")
    assert f"You said not yet, asks again {short_date(_day(-9), today=date.today())}." in html
    assert "waits on you, with no date" not in html
    assert "needsyou" not in html and "qwpill" not in html


@pytest.mark.unit
def test_an_answer_that_came_back_and_was_put_off_still_says_what_was_answered(tmp_path):
    kept = f'- {_day(1)}: kept waiting: decision (paul) — by paul; answer "Not yet"; asks again {_day(-9)}'
    log = f"{_answered(5)}\n{kept}"
    root, r = _moved(tmp_path, _q(1, "q", body=_ask(log=log), **{"Asks_again": _day(-9)}))
    assert _by_id(r)["TD-001"]["need"]["state"] == "waiting"
    row = _rows({root: r})["ledger:m:TD-001"]
    assert row["answer_line"] == "you answered “Hold: not this week” 5 days ago"
    html = str(CARD(_cards_of(_view({root: r}))["m#TD-001"][1]))
    said = html.index("You answered “Hold: not this week” 5 days ago.")
    later = html.index("You said not yet, asks again")
    assert said < later and "nobody has acted" not in html
    lf = ledger_for_you({root: r}, [], {}, now=NOW)
    assert lf["n"] == 0, "the one put off is counted nowhere"
    inbox = split_later(lf, [], {}, entries=lf["entries"])[0]  # as the Inbox builds its list, no card holding it
    page = str(templates.get_template("ledger_for_you.html").render(lf=inbox, origin=""))
    assert 'data-ref="TD-001"' in page, "it stays in its place though nothing counts"
    assert "Hold: not this week” 5 days ago." in page and "waits on you, with no date" not in page
    assert settle.wait_refusal(_by_id(r)["TD-001"]) is None, "an answer stands: a session may take it"


@pytest.mark.unit
@pytest.mark.parametrize("gates", ["decision (paul), step (heather)", "decision (heather), decision (paul)"])
def test_two_peoples_gates_on_one_entry_never_hide_the_persons(tmp_path, gates):
    root, r = _moved(tmp_path, _q(1, "q", gates, _ask()))
    assert _by_id(r)["TD-001"]["need"]["person"] == "paul"
    assert ledger.classify(_by_id(r)["TD-001"])["counts"] == "for-you"
    assert "ledger:m:TD-001" in _rows({root: r})


@pytest.mark.unit
def test_a_put_off_question_is_said_to_wait_in_its_refusal_and_wait_words(tmp_path):
    _root, r = _moved(tmp_path, _q(1, "q", body=_ask(), **{"Asks_again": _day(-9)}))
    e = _by_id(r)["TD-001"]
    assert settle.wait_refusal(e).startswith(f"TD-001 is waiting: you are asked again {_day(-9)}")
    assert teamrun.wait_words(e) == f"asks you again {_day(-9)}"


@pytest.mark.unit
def test_a_waiting_question_beside_a_member_that_can_go_on_leaves_the_card_where_it_was(tmp_path):
    root, r = _moved(
        tmp_path,
        _q(1, "q", body=_ask(), **{"Asks_again": _day(-9)}),
        _q(2, "a build", "", **{"Part_of": "TD-001"}),
    )
    group, c = _cards_of(_view({root: r}))["m#TD-001"]
    assert group == "up_next" and not c["wants"]["n"]["decide"]


@pytest.mark.unit
def test_on_its_day_a_waiting_question_is_a_need_again(tmp_path):
    root, r = _moved(tmp_path, _q(1, "q", body=_ask(), **{"Asks_again": _day(0)}))
    assert _by_id(r)["TD-001"]["need"]["state"] == "now"
    group, c = _cards_of(_view({root: r}))["m#TD-001"]
    assert c["status"] == "needs you" and c["wants"]["n"]["decide"] == 1


@pytest.mark.unit
def test_a_repo_that_has_not_moved_reads_as_it_did_beside_one_that_has(tmp_path):
    old = [
        _entry(1, "held", Owner="grinder", Priority="High", Blocked_by="decision (paul)", Answers="Go | Not yet"),
        _entry(2, "mine", Owner="paul", Priority="High"),
    ]
    oroot, o = _repo(tmp_path, "o", old)
    mroot, m = _moved(tmp_path, _q(1, "q", body=_ask()))
    assert "moved" not in o["ledger"] and not any("moved" in e or "need" in e for e in o["ledger"]["entries"])

    def old_rows(repos: dict) -> list[dict]:
        return next(g for g in ledger_for_you(repos, [], {}, now=NOW)["groups"] if g["repo"] == "o")["rows"]

    assert old_rows({oroot: o}) == old_rows({oroot: o, mroot: m})
    html = lambda repos: str(templates.get_template("ledger_for_you.html").render(lf={"n": 1, "groups": [  # noqa: E731
        g for g in ledger_for_you(repos, [], {}, now=NOW)["groups"] if g["repo"] == "o"]}, origin=""))  # fmt: skip
    assert html({oroot: o}) == html({oroot: o, mroot: m})


@pytest.mark.unit
@pytest.mark.parametrize(
    ("day", "age"), [("2026-03-10", " today"), ("2026-03-09", " yesterday"), ("2026-03-06", " 4 days ago"), ("x", "")]
)
def test_an_answer_that_came_back_says_its_age(day, age):
    need = {"state": "returned", "answered": {"words": "Go", "date": day, "delegate": "director"}}
    got = ledger.answer_line(need, date(2026, 3, 10))
    assert got == f"director answered “Go” for you{age}, and nobody has acted on it"


@pytest.mark.unit
def test_ao_card_says_what_was_answered_and_that_it_was_put_off(tmp_path):
    kept = f'- {_day(1)}: kept waiting: decision (paul) — by paul; answer "Not yet"; asks again {_day(-9)}'
    log = f"{_answered(5)}\n{kept}"
    root, r = _moved(tmp_path, _q(1, "q", body=_ask(log=log), **{"Asks_again": _day(-9)}))
    row = _rows({root: r})["ledger:m:TD-001"]
    lines = cardtext._card_item_lines({"item": "m#TD-001", "row": row}, True)
    said = lines.index("    You answered “Hold: not this week” 5 days ago.")
    assert lines[said + 1] == f"    You said not yet, asks again {_day(-9)}."


WHY_FIX = "**Why:** It broke.\n\n**Fix:** Mend it.\n\n"
SAID = (
    "**Context:** The plan for the move.\n\n- round one said no\n- **In full:** The whole of the reason,\n"
    "  on a second line.\n\n**Recommended:** Go, because it is cheap.\n\n**Caveats:** Nothing is undone.\n\n"
)


def _drawn(repos: dict) -> tuple[str, str]:
    """The item as a Queue card draws it (the card's page takes the same item) and as its Inbox row does."""
    queue = "".join(str(CARD(c)) for _g, c in _cards_of(_view(repos)).values())
    lf = ledger_for_you(repos, [], {}, now=NOW)
    return queue, str(templates.get_template("ledger_for_you.html").render(lf=lf, origin=""))


@pytest.mark.unit
def test_a_questions_context_recommended_and_caveats_are_drawn_with_in_full_folded(tmp_path):
    root, r = _moved(tmp_path, _q(1, "q", body=WHY_FIX + _ask(extra=SAID)))
    row = _rows({root: r})["ledger:m:TD-001"]
    split = board_in_full(row["detail"])
    assert split["full"] == "The whole of the reason,\non a second line."
    assert "- **Context:** The plan for the move." in split["rest"] and "  - round one said no" in split["rest"]
    assert "- **Recommended:** Go, because it is cheap." in split["rest"]
    assert "- **Caveats:** Nothing is undone." in split["rest"] and "In full" not in split["rest"]

    queue, inbox = _drawn({root: r})
    card = _cards_of(_view({root: r}, whole=True))["m#TD-001"][1]
    whole = str(templates.env.get_template("queue_ticket.html").module.ticket(card, "m", True))
    for name, html in (("queue card", queue), ("card page", whole), ("inbox row", inbox)):
        assert "Go, because it is cheap." in html and "Nothing is undone." in html, name
        assert "round one said no" in html and "Mend it." not in html, name
        assert "The plan for the move.<ul><li>round one said no" in html, f"{name}: the list is nested under Context"
        # the card's page moves *context* to *About the question* and names its full fold as a board item's there
        said = "The reviewer’s full notes" if name == "card page" else "in full"
        assert re.search(rf'<details class="fold infull" data-fold="full:[^"]*"><summary>{said}</summary>', html), name
        if name != "card page":
            assert re.search(r'<details class="fold" data-fold="ledger:m:TD-001" open>', html), name


@pytest.mark.unit
def test_a_question_with_none_of_the_three_draws_its_why_and_fix(tmp_path):
    root, r = _moved(tmp_path, _q(1, "q", body=WHY_FIX + _ask()))
    assert _rows({root: r})["ledger:m:TD-001"]["detail"] == "**Why:** It broke.\n**Fix:** Mend it."
    _queue, inbox = _drawn({root: r})
    assert "Mend it." in inbox and "infull" not in inbox


@pytest.mark.unit
def test_after_not_clear_the_item_says_it_is_being_rewritten(tmp_path):
    _root, r = _moved(tmp_path, _q(1, "q", body=_ask(log=_answered(1, "Not clear"))))
    e = _by_id(r)["TD-001"]
    assert ledger.put_off(e) == "being rewritten — you can still answer it as it was"


@pytest.mark.unit
def test_three_days_after_not_clear_the_item_comes_back_as_any_unacted_answer(tmp_path):
    _root, r = _moved(tmp_path, _q(1, "q", body=_ask(log=_answered(3, "Not clear"))))
    e = _by_id(r)["TD-001"]
    assert (e["need"]["state"], ledger.put_off(e)) == ("returned", "")
    assert ledger.classify(e)["counts"] == "for-you"
    assert ledger.answer_line(e["need"], TODAY) == "you answered “Not clear” 3 days ago, and nobody has acted on it"


@pytest.mark.unit
def test_each_bar_hovers_parts_add_up_to_its_segment(tmp_path):
    covering = _ask().replace("**Lifts:**", "**Covers:** TD-007\n\n**Lifts:**")
    step = "**Last step:** Deploy it.\n\n"
    _root, r = _moved(
        tmp_path,
        _q(1, "a question", body=covering),
        _q(2, "a step", "step (paul)", step),
        _q(3, "mine to start", "", Owner="person"),
        _q(4, "put off", body=_ask(log=_answered(1, "Not clear"))),
        _q(5, "answered", body=_ask(log=_answered(1, "Go"))),
        _q(6, "on another", "TD-003"),
        _q(7, "covered", Part_of="TD-001"),
        _q(8, "not yet", body=_ask(), **{"Asks_again": _day(-9)}),
    )
    r["ledger"]["by_kind"] = ledger.counts(r["ledger"]["entries"])
    titles = org_mod.repo_facet(r, NOW)["ledger"]["kind_titles"]
    for kind in ("for-you", "blocked"):
        total, _, parts = titles[kind].partition(": ")
        got = [int(n) for n in re.findall(r"(?:^|, )(\d+) ", parts)]
        assert int(total.split()[0]) == sum(got) == r["ledger"]["by_kind"][kind], titles[kind]
    assert "1 yours to do" in titles["for-you"]
    for words in ("on another entry's question", "put off or being rewritten", "answered, waiting for a session"):
        assert words in titles["blocked"]


@pytest.mark.unit
def test_another_persons_step_is_placed_and_counted_as_their_decision_is(tmp_path):
    step = "**Last step:** Deploy it.\n\n"
    _root, r = _moved(tmp_path, _q(1, "s", "step (heather)", step), _q(2, "d", "decision (heather)", _ask()))
    got = [(e["for_page"], ledger.classify(e)["counts"]) for e in r["ledger"]["entries"]]
    assert got == [("other", "other"), ("other", "other")]


@pytest.mark.unit
def test_an_answered_step_is_not_waiting(tmp_path):
    body = "**Last step:** Deploy it.\n\n**Log:**\n" + _answered(1, "Done").replace("decision", "step") + "\n\n"
    root, r = _moved(tmp_path, _q(1, "s", "step (paul)", body))
    assert _by_id(r)["TD-001"]["need"]["state"] == "answered"
    group, c = _cards_of(_view({root: r}))["m#TD-001"]
    assert (group, c["status"]) == ("up_next", "ready")


@pytest.mark.unit
def test_a_covered_part_with_a_step_of_its_own_counts_as_it_is_drawn(tmp_path):
    body = _ask(extra="**Covers:** TD-002\n\n")
    part = _q(2, "a part", "step (paul)", "**Last step:** Deploy it.\n\n", **{"Part_of": "TD-001"})
    _root, r = _moved(tmp_path, _q(1, "the design", body=body), part)
    e = _by_id(r)["TD-002"]
    e["covered_by"] = "TD-001"  # the writers refuse such an entry, so the mark is set by hand
    assert (e["for_page"], ledger.classify(e)["counts"]) == ("for-you", "for-you")


@pytest.mark.unit
def test_the_repo_page_draws_a_held_put_off_entry_and_counts_it_nowhere(tmp_path, monkeypatch):
    from test_ui_repo_page import client, fake, reading, rec

    root = str(tmp_path / "samscrape")
    _m, moved = _moved(tmp_path, _q(1, "put off", body=_ask(), **{"Asks_again": _day(-9)}))
    r = reading(root)
    r["ledger"] = moved["ledger"]
    claim = {"ref": "TD-001", "status": "claimed", "at": (NOW - timedelta(hours=1)).isoformat()}
    holder = rec("grinder-ao-1", root, unattended=True, progress=[claim])
    html = client(monkeypatch, tmp_path, fake({root: r}, [holder])).get("/repo/samscrape").text
    debt = html[html.index('id="debt"') :]
    column = debt[debt.index('id="col-foryou"') :].split('<div class="bcol"')[0]
    assert 'data-qid="samscrape#TD-001"' in column and f"asks again {_day(-9)}" in column
    assert "nothing here" not in column
    assert "0 for you" in debt


def _old(tmp: Path) -> tuple[str, dict]:
    """The reviewer's two entries in a repo that has not moved: a question held by a free build."""
    head = {"Owner": "grinder", "Priority": "High"}
    held = _entry(1, "q", Blocked_by="TD-002, decision (paul)", Answers="Go | Not yet", **head)
    return _repo(tmp, "m", [held, _entry(2, "b", Kind="build", **head)])


def _holding(view: dict, q: str) -> tuple[str, dict, dict]:
    """The card holding `q`, its group, and `q`'s row on it: a card's own key is its top entry's."""
    return next((g, c, x) for g, c in _cards_of(view).values() for x in (c["top"], *c["rows"]) if x["qid"] == q)


def _early_reading(repos: dict) -> dict:
    return _early_reading_of(_view(repos), repos, "once TD-002 closes")


def _early_reading_of(view: dict, repos: dict, line: str) -> dict:
    """What each page says of TD-001: its row, its card's status and pills, and what counts it."""
    group, c, row = _holding(view, "m#TD-001")
    lf = ledger_for_you(repos, [], {}, now=NOW)
    html = str(CARD(c))
    return {
        "row": (row["state"], row["early_line"]),
        "card": (group, c["status"], c["wants"]["n"]["decide"], c["wants"]["n"]["do"], c["wants"]["n"].get("early")),
        "edge": ("needsyou" in html, f"Asked early: your answer acts {line}." in html),
        "later": (lf["n"], [(x["early"], x["early_line"]) for x in _rows(repos).values()]),
    }


@pytest.mark.unit
@pytest.mark.parametrize("gate", ["decision (paul)", "step (paul)"])
def test_a_question_or_step_held_by_a_blocker_is_drawn_grey_and_counted_nowhere(tmp_path, gate):
    body = _ask() if gate.startswith("decision") else "**Last step:** Deploy it.\n\n"
    root, r = _moved(tmp_path / "moved", _q(1, "q", f"TD-002, {gate}", body), _q(2, "b", ""))
    assert _by_id(r)["TD-001"]["need"]["state"] == "early"
    got = _early_reading({root: r})
    assert got == {
        "row": ("asked early", "once TD-002 closes"),
        "card": ("up_next", "ready", 0, 0, 1),
        "edge": (False, True),
        "later": (0, [(True, "once TD-002 closes")]),
    }
    assert ledger.classify(_by_id(r)["TD-001"])["counts"] == "for-you", "the kind bar still says whose it is"
    lf = ledger_for_you({root: r}, [], {}, now=NOW)
    later = split_later(lf, [], {}, entries=lf["entries"])[0]  # as the Inbox builds *Later*, no card holding it
    page = str(templates.get_template("ledger_for_you.html").render(lf=later, origin=""))
    assert "Asked early: your answer acts once TD-002 closes" in page
    if gate.startswith("decision"):
        oroot, o = _old(tmp_path / "old")
        assert _early_reading({oroot: o}) == got, "as a repo that has not moved draws it"


@pytest.mark.unit
def test_the_repo_page_draws_an_early_question_with_its_line(tmp_path, monkeypatch):
    from test_ui_repo_page import client, fake, reading

    root = str(tmp_path / "samscrape")
    _m, moved = _moved(tmp_path, _q(1, "q", "TD-002, decision (paul)", _ask()), _q(2, "b", ""))
    r = reading(root)
    r["ledger"] = moved["ledger"]
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    debt = html[html.index('id="debt"') :]
    column = debt[debt.index('id="col-foryou"') :].split('<div class="bcol"')[0]
    assert 'data-qid="samscrape#TD-001"' in column
    assert "Asked early: your answer acts once TD-002 closes" in column and "needsyou" not in column


@pytest.mark.unit
def test_a_card_whose_rest_waits_is_waiting_with_its_early_question(tmp_path):
    root, r = _moved(
        tmp_path,
        _q(1, "q", "TD-002, decision (paul)", _ask()),
        _q(2, "b", f"until {(TODAY + timedelta(days=9)).isoformat()}"),
    )
    group, c, _row = _holding(_view({root: r}), "m#TD-001")
    assert (group, c["status"], c["wants"]["n"]["decide"]) == ("waiting", "waiting", 0)


@pytest.mark.unit
def test_a_design_with_a_question_is_asked_as_any_while_blocked(tmp_path):
    body = _ask(extra="**Covers:** TD-002\n\n")
    root, r = _moved(
        tmp_path,
        _q(1, "the design", "TD-003, decision (paul)", body),
        _q(2, "a part", **{"Part_of": "TD-001"}),
        _q(3, "a build", ""),
    )
    assert _by_id(r)["TD-001"]["need"]["state"] == "early" and _by_id(r)["TD-001"]["need"]["covers"]
    _group, c = _cards_of(_view({root: r}))["m#TD-001"]
    assert (c["status"], c["wants"]["n"]["decide"]) == ("needs you", 1)
    assert ledger_for_you({root: r}, [], {}, now=NOW)["n"] == 1


@pytest.mark.unit
@pytest.mark.parametrize("gate", ["decision (paul)", "step (paul)"])
def test_a_design_with_either_gate_of_the_persons_is_not_done(gate):
    e = {"kind": "design-first", "parts_open": ["TD-002"], "blocked_by": [gate]}
    assert not queue.design_done(e)
    assert queue.design_done({**e, "blocked_by": []})


_LATER = (TODAY + timedelta(days=9)).isoformat()


@pytest.mark.unit
@pytest.mark.parametrize(
    "wait,line", [(f"until {_LATER}", f"once {_LATER}"), ("event (vendor)", "once its event lands")]
)
@pytest.mark.parametrize("gate,owner", [("decision (paul)", "grinder"), ("step (paul)", "grinder"),
                                        ("decision (paul)", "paul")])  # fmt: skip
def test_a_question_or_step_held_by_its_own_date_or_event_is_drawn_grey(tmp_path, wait, line, gate, owner):
    body = _ask() if gate.startswith("decision") else "**Last step:** Deploy it.\n\n"
    root, r = _moved(tmp_path / "moved", _q(1, "q", f"{wait}, {gate}", body, Owner=owner))
    assert _by_id(r)["TD-001"]["need"]["state"] == "now", "ledgerboard calls no dated gate early"
    got = _early_reading_of(_view({root: r}), {root: r}, line)
    assert got == {
        "row": ("asked early", line),
        "card": ("waiting", "waiting", 0, 0, 1),
        "edge": (False, True),
        "later": (0, [(True, line)]),
    }
    assert ledger.classify(_by_id(r)["TD-001"])["counts"] == "for-you"
    if gate.startswith("decision") and owner == "grinder":
        head = {"Owner": "grinder", "Priority": "High"}
        held = _entry(1, "q", Blocked_by=f"{wait}, decision (paul)", Answers="Go | Not yet", **head)
        oroot, o = _repo(tmp_path / "old", "m", [held])
        settle.mark_waits(o["ledger"]["entries"], NOW)
        assert _early_reading_of(_view({oroot: o}), {oroot: o}, line) == got, "as a repo that has not moved draws it"


@pytest.mark.unit
def test_an_unnumbered_entry_held_by_its_own_date_is_counted_nowhere(tmp_path):
    loose = (
        "## Buy the thing\n<!-- ledgerboard: unnumbered/2026-12-01-deadbeef.md -->\n\n**Priority:** Low\n"
        f"**Blocked by:** until {_LATER}, step (paul)\n\n**Last step:** Buy it.\n\n"
    )
    root, r = _moved(tmp_path, loose)
    lf = ledger_for_you({root: r}, [], {}, now=NOW)
    (row,) = [x for g in lf["groups"] for x in g["rows"]]
    assert (row["early"], row["early_line"], lf["n"]) == (True, f"once {_LATER}", 0)
