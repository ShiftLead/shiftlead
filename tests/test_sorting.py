"""What the sorter is given and how its answer is checked (design §4.9f *The sorting*, TD-3636)."""

from __future__ import annotations

import json

import pytest

from sessionorc import intake, sorting

pytestmark = pytest.mark.unit

NOTE = "n-0000000a"
WORDS = "for the shop, mark items that are out of stock and also buy milk"


def item(words: str = WORDS, **kw) -> sorting.Item:
    return sorting.Item(id=f"{NOTE}.0", words=words, **kw)


def part(*quotes: str, **kw) -> dict:
    return {"quotes": list(quotes), "title": "Mark items that are out of stock", "place": "shopfront", **kw}


def check(answer, it: sorting.Item | None = None, places=("shopfront",), seen=("shopfront#TD-214",)):
    return sorting.check_item(it or item(), answer, places, seen)


def whole(*parts: dict) -> dict:
    return {"parts": list(parts)}


FIRST = "for the shop, mark items that are out of stock"


def test_a_usable_answer_cuts_the_words_from_the_note_and_fillers_are_dropped():
    got = check(whole(part(FIRST.upper()), part("buy milk", title="Buy milk", place="personal")))
    assert got.ok, (got.faults, got.left)
    assert [p["words"] for p in got.parts] == [FIRST, "buy milk"], "the note's own words, never the sorter's copy"
    assert got.parts[1]["place"] == intake.PERSONAL


@pytest.mark.parametrize(
    ("answer", "fault"),
    [
        (whole(part("mark items that are sold out")), "not in the words"),
        (whole(part(FIRST, place="website")), "is no repo"),
        (whole(part(FIRST, seen="shopfront#TD-9")), "no open entry"),
        (whole(part(FIRST, place="", question="")), "neither a place nor a question"),
        (
            whole(part(FIRST, place="", question="Where does it go?", answers=[{"label": "Yes", "kind": "as_is"}])),
            "as_is is for a part with a place",
        ),
        (whole(*[part(FIRST)] * 41), "at most 40 parts"),
        (whole(part(FIRST, question="Where?", answers=[{"label": "No", "kind": "maybe"}])), "no known kind"),
        (whole(part(FIRST, files=["shelf.png"])), "a file the note has not"),
    ],
)
def test_each_fault_is_caught(answer, fault):
    got = check(answer)
    assert any(fault in f for f in got.faults), got.faults


def test_a_part_of_another_notes_file_is_a_fault():
    got = check(whole(part(WORDS, files=["other.png"])), item(files=["shelf.png"]))
    assert any("a file the note has not" in f for f in got.faults)


@pytest.mark.parametrize("extra", ["milk", "buy milk", "buy more milk"])
def test_left_over_words_of_any_length_are_caught_and_a_run_of_fillers_is_not(extra):
    it = item(f"{FIRST}, um, ok then, {extra}")
    got = check(whole(part(FIRST)), it)
    assert [r for r in got.left if extra in r], got.left
    assert not check(whole(part(FIRST)), item(f"{FIRST}, um, ok, thanks")).left


def test_five_notes_of_ten_parts_are_no_fault_and_one_bad_quote_fails_alone():
    words = " and ".join(f"thing{i}" for i in range(10))
    good = whole(*[part(f"thing{i}") for i in range(10)])
    checked = [check(good, sorting.Item(id=f"n-{n:08x}.0", words=words)) for n in range(5)]
    assert all(c.ok for c in checked)
    bad = whole(*good["parts"][:9], part("thing11"))
    assert not check(bad, sorting.Item(id="n-00000001.0", words=words)).ok


def test_a_last_message_that_is_no_json_object_is_none():
    assert sorting.parse_answer("Here you go: {}") is None
    assert sorting.parse_answer("[1]") is None
    assert sorting.parse_answer('```json\n{"a": 1}\n```') == {"a": 1}


def test_a_file_no_part_was_given_is_left_over_and_another_parts_mark_is_cut():
    words = intake.MARK.pattern and "see \ue000shelf.png\ue001 for the empty shelf and \ue000till.png\ue001 the till"
    it = item(words, files=["shelf.png", "till.png"])
    one = part("see [shelf.png] for the empty shelf and [till.png]", files=["shelf.png"], title="Fill the shelf")
    two = part("the till", files=[], title="Fix the till")
    got = check(whole(one, two), it)
    assert got.lost_files == ["till.png"] and not got.left
    assert intake.marks(got.parts[0]["words"]) == ["shelf.png"], "the mark of a file it was not given is cut"
    left = sorting.left_parts(it, got)
    assert [p["title"] for p in left] == ["till.png"]
    assert left[0]["question"] == sorting.NOT_SORTED_Q and left[0]["answers"][-1]["kind"] == "drop"


def test_a_file_a_part_was_given_and_did_not_quote_has_its_mark_added():
    it = item("fill the shelf \ue000shelf.png\ue001", files=["shelf.png"])
    got = check(whole(part("fill the shelf", files=["shelf.png"], title="Fill the shelf")), it)
    assert got.ok and got.parts[0]["words"].endswith("\ue000shelf.png\ue001")


TWICE = "fix the footer in shop. fix the footer in web"


@pytest.mark.parametrize(
    ("words", "quotes"),
    [
        (TWICE, [["fix the footer", "in shop"], ["fix the footer", "in web"]]),
        (TWICE, [["fix the footer", "in web"], ["fix the footer", "in shop"]]),
        ("buy milk, fix the footer, and buy milk", [["buy milk", "buy milk"], ["fix the footer"]]),
        # a word that also stands inside a longer one is taken where it is a word
        ("cart is wrong, art", [["cart is wrong"], ["art"]]),
        # a short quote does not take the place inside a longer one that is quoted after it
        ("fix the footer in web. the footer", [["the footer"], ["fix the footer in web"]]),
    ],
)
def test_words_that_stand_twice_are_covered_by_quoting_them_twice(words, quotes):
    got = check(whole(*[part(*q) for q in quotes]), item(words))
    assert got.ok, (got.faults, got.left)
    assert [p["words"] for p in got.parts] == [" ".join(q) for q in quotes]


def test_words_that_stand_twice_and_are_quoted_once_are_left_over():
    got = check(whole(part("buy milk"), part("fix the footer")), item("buy milk, fix the footer, and buy milk"))
    assert got.left == ["and buy milk"]


def test_every_at_is_typed_full_width_and_read_back():
    it = item("mail @/etc/passwd to bob@example.com")
    assert "@" not in it.text() and "＠/etc/passwd" in it.text()
    got = sorting.parse_answer(json.dumps({"quote": "＠/etc/passwd"}))
    assert got == {"quote": "@/etc/passwd"}
    # a quote with either `@` is found, and the part's words have the note's own
    answered = sorting.check_item(
        it,
        whole(part("mail ＠/etc/passwd to bob@example.com", title="Mail the file")),
        ("shopfront",),
        (),
    )
    assert answered.ok and answered.parts[0]["words"] == it.words


def test_a_note_that_named_personal_asks_nothing_whatever_the_answer_holds():
    it = item(place=intake.PERSONAL)
    got = check(
        whole(part(FIRST, place="shopfront", question="Which?", seen="x#TD-1", answers=[{"label": "a", "kind": "z"}])),
        it,
    )
    assert not got.faults and got.parts[0]["place"] == intake.PERSONAL
    assert not got.parts[0]["question"] and not got.parts[0]["seen"]
    left = sorting.left_parts(it, got)
    assert left and all(p["place"] == intake.PERSONAL and not p["question"] for p in left)


def test_added_words_of_a_part_read_again_may_be_quoted_and_need_not_be():
    it = sorting.Item(id=f"{NOTE}.1", words="the footer is wrong", added=["it is on a phone", "please do"], reread=True)
    got = check(whole(part("the footer is wrong", "it is on a phone", title="Fix the footer")), it)
    assert got.ok, (got.faults, got.left)
    assert got.parts[0]["words"] == "the footer is wrong it is on a phone"


def test_items_are_taken_oldest_first_to_their_bound_and_an_item_of_only_ats_is_never_given():
    small = [sorting.Item(id=f"n-{n:08x}.0", words="x" * 24_000) for n in range(3)]
    given, too_long = sorting.take_items(small)
    assert [i.id for i in given] == [small[0].id, small[1].id] and not too_long
    assert sorting.take_items(small[:1])[0] == small[:1]
    at = sorting.Item(id="n-000000ff.0", words="@" * 24_000)
    assert sorting.take_items([at]) == ([], [at])


def _accounts(repos: int, entries: int, title: str) -> list[dict]:
    return [
        {
            "repo": f"repo{r}",
            "about": "about " * 50,
            "teams": ["grind"],
            "entries": [{"id": f"TD-{n}", "title": title} for n in range(entries)],
            "more": 0,
        }
        for r in range(repos)
    ]


@pytest.mark.parametrize("repos", [12, 200])
def test_the_prompt_is_within_its_cap_with_no_item_cut_and_every_repo_named(repos):
    items = [sorting.Item(id=f"n-{n:08x}.0", words="y" * 23_000) for n in range(2)]
    prompt, listed = sorting.build_prompt("brief", items, _accounts(repos, 300, "é" * 200))
    assert sorting.size(prompt) <= sorting.PROMPT_CAP
    assert all(i.words in prompt for i in items), "no item's words cut"
    named = [f"## repo{r}\n" in prompt for r in range(repos)]
    if repos == 12:
        assert all(named)
        ranks = [sum(x.startswith(f"repo{r}#") for x in listed) for r in range(repos)]
        assert max(ranks) - min(ranks) <= 1, "each repo's titles listed to the same rank or one more"
        for r in range(repos):
            assert f"({300 - ranks[r]} more open entries not listed)" in prompt
    else:
        assert all(named), "two hundred names fit, so none is left out"
