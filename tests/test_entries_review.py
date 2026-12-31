"""The Queue's **Entries to review** (design §4.9f *Entries to review*, TD-3639): the plain records it draws from the
home's `intake` reading, and its two routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sessionorc import intake
from shiftlead.ui import entries_review

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
AT = (NOW - timedelta(hours=1)).isoformat()


def part(n: int, words: str, *, state: str = "ready", place: str = "alpha", nid: str = "n-00000001", **more):
    p = intake.new_part(nid, n, words, state=state, place=place)
    shown = {"techlead": place == "alpha", "no_techlead": "", "away": ""}
    if place not in ("", "personal", "alpha"):
        shown["no_techlead"] = f"{place} has no techlead, so a session files it with you."
    return {**p, **shown, **more}


def note(*parts, nid: str = "n-00000001", state: str = "sorted", **more):
    return {"id": nid, "at": AT, "state": state, "why": "", "source": "page", "parts": list(parts), **more}


def view(*notes, personal: bool = False, titles=None):
    reading = {"notes": list(notes), "personal": personal, "repos": ["alpha", "beta"], "unreadable": []}
    return entries_review.view(reading, NOW, titles)


def labels(card) -> list[str]:
    return [c["label"] for c in [*card["answers"], *card["controls"]]]


def filled(card) -> list[str]:
    return [c["label"] for c in [*card["answers"], *card["controls"]] if c["filled"]]


def test_nothing_waiting_has_no_card_and_a_done_part_is_in_earlier_alone():
    done = part(1, "sent already", state="sent", done_at=AT, ask="m-1")
    got = view(note(done))
    assert (got["left"], got["sorting"], got["approve"]) == (0, 0, [])
    assert [(e["said"], e["href"], e["back"]) for e in got["earlier"]] == [("Sent to alpha", "/inbox/m-1", False)]


def test_a_ready_part_has_approve_and_one_with_no_techlead_has_start_session_filled():
    got = view(
        note(part(1, "one", type="feature"), part(2, "two", place="beta", whose="you"), part(3, "three", type="debt"))
    )
    one, two, three = got["groups"]["ready"]
    assert labels(one) == ["Approve", "Fix it", "Drop it", "Start session"] and filled(one) == ["Approve"]
    assert one["type"] == "Feature" and three["type"] == "Bug" and two["type"] == ""
    assert one["block"] == {"word": "alpha", "sub": "for the team", "css": "you"}
    assert two["block"]["sub"] == "yours"
    assert labels(two) == ["Start session", "Fix it", "Drop it"] and filled(two) == ["Start session"]
    assert two["notes"][0]["text"] == "beta has no techlead, so a session files it with you."
    assert got["approve"] == [one["part"], three["part"]]  # never the one with no techlead
    assert (got["left"], got["of"]) == (3, 3)


def test_a_question_is_asked_with_its_answers_and_as_is_only_where_the_place_takes_it():
    answers = [
        {"label": "Answer…", "kind": "words", "place": ""},
        {"label": "File it, decide later", "kind": "as_is", "place": ""},
        {"label": "Drop it", "kind": "drop", "place": ""},
    ]
    here = part(1, "a", state="clarify", question="What must work?", answers=answers)
    there = part(2, "b", state="clarify", place="beta", question="What must work?", answers=answers)
    got = view(note(here, there))
    a, b = got["groups"]["clarify"]
    assert [c["label"] for c in a["answers"]] == ["Answer…", "File it, decide later", "Drop it"]
    assert [c["rv"] for c in a["answers"]] == ["open-answer", "answer", "answer"]
    assert [c["pick"] for c in a["answers"]] == [None, 1, 2]
    assert [c["label"] for c in b["answers"]] == ["Answer…", "Drop it"]
    assert [c["label"] for c in a["controls"]] == ["Fix it", "Start session"]  # the answer drops: no second button
    assert got["approve"] == []
    # the one answer that carries the part on is filled, never *File it* or a drop; of two, neither
    assert filled(a) == ["Answer…"]
    two = [{"label": "alpha's", "kind": "choice", "place": "alpha"}, {"label": "beta's", "kind": "choice", "place": ""}]
    for offered in (two, [answers[2]]):
        (card,) = view(note(part(1, "c", state="clarify", question="Whose?", answers=offered)))["groups"]["clarify"]
        assert filled(card) == []


def test_a_card_has_one_button_that_drops():
    """TD-4113: where an answer drops the part, the card draws no **Drop it** of its own."""
    drop = {"label": "Drop it", "kind": "drop", "place": ""}
    words = {"label": "Answer…", "kind": "words", "place": ""}
    offers = part(1, "a", state="clarify", question="Still?", answers=[words, drop])
    elsewhere = part(2, "b", state="clarify", question="Still?", answers=[words, {**drop, "label": "Leave it"}])
    seen = part(3, "c", state="clarify", seen="alpha#TD-214")
    offers_none = part(4, "d", state="clarify", question="What?", answers=[words])
    a, b, c, d = view(note(offers, elsewhere, seen, offers_none))["groups"]["clarify"]
    assert labels(a) == ["Answer…", "Drop it", "Fix it", "Start session"]
    assert labels(b) == ["Answer…", "Leave it", "Fix it", "Start session"]
    assert labels(c) == ["Yes, drop it", "No, send it", "Fix it", "Start session"]
    assert labels(d) == ["Answer…", "Fix it", "Drop it", "Start session"]


def test_a_part_that_may_be_an_entry_is_asked_that_first():
    plain = part(1, "a", state="clarify", seen="alpha#TD-214")
    asks = part(2, "b", state="clarify", seen="beta#TD-3", question="And where?")
    got = view(note(plain, asks), titles={"alpha#TD-214": "Mark items that are out of stock"})
    a, b = got["groups"]["clarify"]
    assert a["question"]["link"] == "TD-214, “Mark items that are out of stock”"
    assert a["question"]["href"] == "/queue#alpha%23TD-214"
    assert [c["label"] for c in a["answers"]] == ["Yes, drop it", "No, send it"]
    assert b["question"]["link"] == "beta#TD-3"
    assert [(c["label"], c["held"]) for c in b["answers"]] == [("Yes, drop it", True), ("No, it is new", False)]


def test_a_part_that_is_no_repos_is_asked_where_it_is_kept_while_no_personal_repo_is_set():
    mine = part(1, "renew the passports", place="personal")
    none = view(note(mine))["groups"]
    (card,) = none["clarify"]
    assert card["question"]["text"] == entries_review.NO_PERSONAL_Q and card["block"]["word"] == "Not sure"
    assert "Approve" not in labels(card) and filled(card) == ["Set up Personal…"]
    (card,) = view(note(mine), personal=True)["groups"]["ready"]
    assert card["block"]["word"] == "Personal" and filled(card) == ["Approve"]


@pytest.mark.parametrize("refused", [False, True])
def test_a_personal_part_not_filed_yet_fills_try_again_or_where_ledgerboard_refused_fix_it(refused):
    p = part(1, "buy milk", state="failed", place="personal", why="no", refused=refused)
    (card,) = view(note(p), personal=True)["groups"]["ready"]
    assert labels(card) == ["Try again", "Fix it", "Drop it", "Start session"]
    assert filled(card) == (["Fix it"] if refused else ["Try again"])
    assert card["notes"][0]["text"].startswith("Not filed yet: no")


def test_a_part_with_no_place_names_its_best_guess():
    p = part(1, "a", state="clarify", place="", maybe="beta", question="Whose?")
    (card,) = view(note(p))["groups"]["clarify"]
    assert card["block"] == {"word": "Not sure", "sub": "maybe beta", "css": "you"}
    assert card["fix"]["place"] == ""


def test_a_note_not_yet_sorted_is_counted_for_two_minutes_and_then_drawn_with_why():
    def unsorted(**more):
        whole = part(0, "order list search", state="whole", place="")
        return note(whole, state=more.pop("state", "new"), **more)

    young = view(unsorted(at=(NOW - timedelta(seconds=90)).isoformat()))
    assert (young["sorting"], young["left"]) == (1, 0)
    (card,) = view(unsorted(at=(NOW - timedelta(minutes=2)).isoformat()))["groups"]["unsorted"]
    assert card["notes"][0]["text"] == "Still being sorted."
    assert card["controls"][0]["label"] == "Sort again" and card["controls"][0]["disabled"] and filled(card) == []
    assert card["fix"]["full"] is False  # **Fix it** there takes a place alone
    # at once where no login can run it, its page linked
    why = "no login can run the sorting: see Built-in seats"
    (card,) = view(unsorted(at=NOW.isoformat(), why=why))["groups"]["unsorted"]
    assert card["notes"][0] == {"text": why[0].upper() + why[1:] + ".", "href": "/builtins", "bad": False}
    (card,) = view(unsorted(state="unsorted", why="the sorting gave no usable answer"))["groups"]["unsorted"]
    assert filled(card) == ["Sort again"] and not card["controls"][0]["disabled"]
    # sorted again: the two minutes are counted from that press
    again = view(unsorted(since=NOW.isoformat()))
    assert again["sorting"] == 1


def test_a_part_being_read_again_keeps_its_group_and_says_why_after_two_minutes():
    p = part(1, "a", state="rereading", was="clarify", added=["on a phone"], asked_at=NOW.isoformat(), why="")
    (card,) = view(note(p))["groups"]["clarify"]
    assert card["busy"] == "Being read again" and labels(card) == ["Drop it", "Fix it"] and card["notes"] == []
    assert card["fix"] == {"place": "alpha", "whose": "", "words": "", "full": False}
    (card,) = view(note({**p, "asked_at": AT, "why": "at its limit until 14:00"}))["groups"]["clarify"]
    assert card["notes"] == [{"text": "At its limit until 14:00.", "href": "", "bad": False}]


def test_a_refused_hand_off_says_why_and_an_unread_change_opens_fix_it_with_its_words():
    refused = part(1, "a", why="no techlead seat answers")
    unread = part(2, "b", why="Your change could not be read: it stopped", added=["say phone"])
    a, b = view(note(refused, unread))["groups"]["ready"]
    assert a["notes"] == [{"text": "Not handed over: no techlead seat answers.", "href": "", "bad": True}]
    assert b["notes"][0]["text"] == "Your change could not be read: it stopped."
    assert b["fix"]["words"] == "say phone"


def test_oldest_note_first_and_the_count_is_of_the_notes_that_still_wait():
    first = note(part(1, "a"), part(2, "b", state="dropped", done_at=AT))
    second = note(part(1, "c", nid="n-00000002"), nid="n-00000002")
    over = note(part(1, "d", state="sent", done_at=AT, nid="n-00000003"), nid="n-00000003")
    got = view(first, second, over)
    assert [c["title"] for c in got["groups"]["ready"]] == ["a", "c"]
    assert (got["left"], got["of"]) == (2, 3)
    assert [e["title"] for e in got["earlier"]] == ["d", "c", "b", "a"]
    assert [e["back"] for e in got["earlier"]] == [False, False, True, False]


def test_a_part_done_past_the_fourteen_days_leaves_earlier():
    old = part(1, "a", state="dropped", done_at=(NOW - timedelta(days=15)).isoformat())
    assert view(note(old, part(2, "b")))["earlier"][0]["title"] == "b"
    assert len(view(note(old, part(2, "b")))["earlier"]) == 1


@pytest.mark.parametrize("personal", [False, True])
def test_a_personal_part_that_may_be_an_entry_offers_what_its_place_takes(personal):
    answers = [{"label": "File it later", "kind": "as_is", "place": ""}]
    plain = part(1, "a", state="clarify", place="personal", seen="errands#ME-009")
    asks = part(2, "b", state="clarify", place="personal", seen="errands#ME-009", question="When?", answers=answers)
    only = part(3, "c", state="clarify", place="personal", question="When?", answers=answers)
    a, b, c = view(note(plain, asks, only), personal=personal)["groups"]["clarify"]
    assert [x["label"] for x in a["answers"]] == ["Yes, drop it", "No, send it" if personal else "No, it is new"]
    assert [x["label"] for x in b["answers"]] == ["Yes, drop it", "No, it is new"]
    assert [x["label"] for x in c["answers"]] == (["File it later"] if personal else [])
