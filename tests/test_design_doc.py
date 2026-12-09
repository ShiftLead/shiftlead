"""The design's files and its index agree (TD-346, built by TD-351): every file under
`docs/design/` begins with the heading of the section it is named for, and the index links every
file once — so `section()` and `whole()` in `tests/design_doc.py` read the whole design."""

from __future__ import annotations

import pathlib
import re

import pytest
from design_doc import DIR, INDEX, files, section, whole

from sessionorc.models import ALL_GRANTS

pytestmark = pytest.mark.unit


def test_every_file_begins_with_the_heading_it_is_named_for():
    for path in DIR.glob("*.md"):
        num = path.name.split("-", 1)[0]
        first = path.read_text(encoding="utf-8").split("\n", 1)[0]
        assert re.match(rf"^#{{2,3}} {re.escape(num)}[. ]", first), f"{path.name} begins {first!r}"


def test_the_index_links_every_file_once():
    linked = [p.name for p in files()]
    assert len(linked) == len(set(linked)), f"linked twice: {sorted({n for n in linked if linked.count(n) > 1})}"
    assert sorted(linked) == sorted(p.name for p in DIR.glob("*.md"))
    assert not re.search(r"^##", INDEX.read_text(encoding="utf-8"), re.M), "the index holds a section heading"


def test_section_and_whole_read_the_files():
    assert section("4.5a").startswith("### 4.5a Controls")
    assert section("9").startswith("## 9. Invariants")
    assert whole().startswith("## 1. Problem") and section("4.9c") in whole()


def test_grants_list_names_the_grants_the_code_has():
    """§4.8 *Grants*: one item per grant a record can hold (`ALL_GRANTS`), any other marked designed (TD-2454)."""
    text = section("4.8")
    grants = text[text.index("**Grants** — gated") : text.index("**Membership: `controllers` on the target.**")]
    items = re.findall(r"^- (.*)", grants, re.M)
    names = [re.match(r"`(\w+)`(.*)", i) for i in items]
    assert items and all(names), f"an item that is no grant: {[i for i, n in zip(items, names, strict=True) if not n]}"
    built = [n[1] for n in names if not n[2].startswith(" (designed,")]
    assert sorted(built) == sorted(ALL_GRANTS)


def test_invariant_11_names_the_permit_exception():
    inv = section("9")
    inv = inv[inv.index("\n11. ") : inv.index("\n12. ")]
    assert "`permit`" in inv and "`decide`" in inv


def test_a_tools_own_messaging_has_one_rule():
    """§4.10: the early paragraph and *The tool's own peer channel* agree on an unattended launch (TD-2457)."""
    text = section("4.10")
    early = text[text.index("**A tool's own messaging") : text.index("**Portability: the mailbox is core")]
    assert "An interactive launch keeps the tool's default; an unattended one refuses" in " ".join(early.split())
    later = "The tool's own peer channel is refused on an unattended session"
    assert f"*{later}*" in " ".join(early.split()) and f"**{later} (TD-064).**" in text
    assert "does not switch it off" not in text and "own messaging is left alone" not in text


def test_settings_writers_name_every_key_of_the_block():
    """§5 `settings.yml` (TD-2469): no key count and no sole writer anywhere in the bullet; every top-level key of its
    block, and the two the text adds (`builtins`, `cut_over`), is named whole in the writers list, and `set_settings`
    is named with the keys the RPC takes."""
    text = section("5")
    start = text.index("- **The settings a person moves**")
    lead = text[start : text.index("```yaml", start)]
    writers = lead[lead.index("Its writers, and the keys each writes:") :]
    block = text[text.index("```yaml", start) + 7 :]
    block = block[: block.index("```")]
    assert not re.search(r"\b(only by|under (one|two|three|four|five|six|seven|eight|nine|ten|\d+) keys)\b", lead)

    def named(k: str, where: str) -> bool:
        return re.search(rf"`{k}[`.]", where) is not None

    keys = set(re.findall(r"^([a-z_]+):", block, re.M)) | {"builtins", "cut_over"}
    assert len(keys) > 6
    assert not [k for k in sorted(keys) if not named(k, writers)]
    rpc = writers[writers.index("**`set_settings`**") : writers.index("**`set_reach`**")]
    for k in ("usage_gate", "usage", "settle", "spend", "sweep", "person", "notify", "director", "repos", "teams"):
        assert named(k, rpc), k
    hand = writers[writers.index("**The person's hand**") :]
    assert named("reach", hand) and "`reach` aside" in " ".join(hand.split())


def test_the_private_functions_section_4_4a_names_exist():
    """§4.4a names each private function it likens a rule to (`_reconcile`, `_apply_event`, …); each is defined
    under `src/` (TD-2478: it named `_reconcile_external`, gone)."""
    src = pathlib.Path(__file__).resolve().parent.parent / "src"
    defined = {m for f in src.rglob("*.py") for m in re.findall(r"^\s*(?:async )?def (_\w+)", f.read_text(), re.M)}
    named = set(re.findall(r"`(_[a-z]\w*)`", section("4.4a")))
    assert named, "§4.4a names no private function"
    assert named <= defined, f"§4.4a names functions that do not exist: {sorted(named - defined)}"


def test_section_4_5_draws_no_due_strip_as_present():
    """§4.5 names the Due strip only as not built (TD-2555): §7 lists it as not built, and the UI draws none.

    The emphasis marks go first, so `**Due** strip` is a mention; each mention is followed, within 60
    characters, by words that say it is not built — a bare *built* nearby is not enough."""
    text = re.sub(r"\s+", " ", re.sub(r"[*_`]", "", section("4.5")))
    mentions = list(re.finditer(r"due strip", text, re.I))
    assert mentions, "§4.5 no longer names the Due strip"
    not_built = re.compile(r"not built|once it is built|when it is built|§7: not yet", re.I)
    for m in mentions:
        after = text[m.end() : m.end() + 60]
        assert not_built.search(after), f"§4.5 draws the Due strip as present: …{text[m.start() - 80 : m.end() + 60]}…"


# §4.7's commands and flags whose builds are open (TD-2610): each is in the parser, or a paragraph that names it says
# *designed, not built* with the build that brings it.
_UNBUILT_47 = [
    ("ao inbox --person-questions", ["inbox", "--person-questions"], "TD-1934"),
    ("--green", ["promote", "--green"], "TD-2405"),
    ("ao prefs groom", ["prefs", "groom"], "TD-663"),
    ("ao director brief", ["director", "brief"], "TD-1938"),
    ("ao pr merge", ["pr", "merge", "1"], "TD-1936"),
    ("ao pr show", ["pr", "show", "1"], "TD-1936"),
    ("ao td add --approved", ["td", "add", "--approved", "m-1", "words"], "TD-1937"),
    ("ao board list", ["board", "list"], "TD-1934"),
    ("--shows", ["msg", "s-1", "words", "--shows", "fyi"], "TD-1934"),
]


@pytest.mark.parametrize(("named", "argv", "build"), _UNBUILT_47, ids=[n for n, _, _ in _UNBUILT_47])
def test_section_4_7_marks_what_the_parser_lacks(named, argv, build, capsys):
    from shiftlead.cli import build_parser

    try:
        build_parser().parse_args(argv)
    except SystemExit:
        pass
    else:
        return  # built: the parser takes it
    capsys.readouterr()
    paragraphs = [re.sub(r"\s+", " ", p) for p in re.split(r"\n\s*\n", section("4.7"))]
    naming = [p for p in paragraphs if named in p]
    assert naming, f"§4.7 no longer names {named}"
    marked = [p for p in naming if re.search(rf"\*?[Dd]esigned, not built\*?[,:][^.]*{build}\b", p)]
    assert marked, f"§4.7 names {named} as working, but the parser lacks it: mark it *designed, not built*, {build}"


# §4.10 *A move outside a send saves the side the mail lands on first* (TD-2605) is designed and its builds are open
# (TD-2728): while a road's build is in the ledger and not archived, that road's bullet says *designed, not built*
# and names it. The build that lands removes the mark and archives its entry in the same pull request.
_LEDGER = pathlib.Path(__file__).resolve().parent.parent / "docs" / "ledger"
_TD2605_ROADS = [
    ("**The mover**", "TD-2687"),
    ("**A failed fill's move back**", "TD-2687"),
    ("**A pass up**", "TD-2688"),
    ("**Not clear's undo**", "TD-2688"),
    ("**A carry**", "TD-2686"),
]


@pytest.mark.parametrize(("road", "build"), _TD2605_ROADS, ids=[r.strip("*") for r, _ in _TD2605_ROADS])
def test_section_4_10_marks_each_unbuilt_move_road(road, build):
    if not (_LEDGER / f"{build}.md").exists():
        return  # archived: built, and the mark is its builder's to remove
    text = section("4.10")
    lead = text.index("**A move outside a send saves the side the mail lands on first")
    bullet = text[lead : text.index("\nWhat this does not do:", lead)]
    assert re.search(rf"designed, not built\*?:[^)]*{build}\b", bullet[:600]), f"the bullet's lead names no {build}"
    at = bullet.index(f"  - {road}")
    head = re.sub(r"\s+", " ", bullet[at : at + 300])
    assert re.search(rf"[(;] ?\*designed, not built\*, {build}\b", head), (
        f"§4.10 states {road} as built while {build} is open: mark it *designed, not built*, {build}"
    )


def _transcript_reads_ended_runs() -> bool:
    """TD-2680 has landed once `ao transcript` takes `--ended`."""
    from shiftlead.cli import build_parser

    try:
        build_parser().parse_args(["transcript", "s-1", "--ended", "1"])
    except SystemExit:
        return False
    return True


def _pass_closes_ended_sessions() -> bool:
    """TD-2679 has landed once the stage pass's `Reach` carries its `close_ended` call."""
    from shiftlead.stage_pass import Reach

    return "close_ended" in Reach.__dataclass_fields__


# The passages the TD-2599 design wrote in the present tense (TD-2727): each says *designed, not built* with its
# open build, within a few words after the phrase that names it, until that build lands.
_UNBUILT_2599 = [
    ("4.1", "a finished session, live or ended (§4.9c act 5, TD-2599", "TD-2679", _pass_closes_ended_sessions),
    ("4.5", "no record holds (§4.7 *Transcript*, TD-2599", "TD-2680", _transcript_reads_ended_runs),
    ("4.5a", "on an ended run's page, its `run`, §4.5 screen 9", "TD-2680", _transcript_reads_ended_runs),
    ("4.6", "never on an ended run's page, which no record holds (§4.5 screen 9, TD-2599", "TD-2680",
     _transcript_reads_ended_runs),
    ("4.6", "the stage pass's close of an ended session (§4.9c act 5", "TD-2679", _pass_closes_ended_sessions),
    ("4.6", "in `ended.json` under the home (TD-2599", "TD-2680", _transcript_reads_ended_runs),
    ("4.7", "**An ended run is still read** (TD-2599", "TD-2680", _transcript_reads_ended_runs),
    ("4.9c", "**An ended session is closed once nothing names it** (TD-2599", "TD-2679", _pass_closes_ended_sessions),
]  # fmt: skip


@pytest.mark.parametrize(("num", "named", "build", "built"), _UNBUILT_2599, ids=[f"{n}:{b}:{i}" for i, (n, _, b, _) in
                         enumerate(_UNBUILT_2599)])  # fmt: skip
def test_td_2599_passages_say_they_are_not_built(num, named, build, built):
    text = re.sub(r"\s+", " ", section(num))
    at = text.find(named)
    assert at >= 0, f"§{num} no longer names {named!r}"
    after = text[at + len(named) : at + len(named) + 60]
    marked = re.search(rf"\*designed, not built\*, {build}\b", after)
    if built():
        assert not marked, f"{build} has landed: remove §{num}'s *designed, not built* mark after {named!r}"
    else:
        assert marked, (
            f"§{num} states {named!r} as working, but {build} has not landed: mark it *designed, not built*, {build}"
        )


def _records_carry_login_set() -> bool:
    """TD-2624 has landed once a session record carries `login_set`."""
    from sessionorc.models import Session

    return "login_set" in Session.__dataclass_fields__


# The passages the TD-2544 design wrote in the present tense (TD-2729): a session on a built-in set's list is under no
# team's reserve at a node's fill, the gate and the move, and its record carries `login_set`. Only the home's fill is
# built; each other passage says *designed, not built*, TD-2624, right after the phrase that names it, until it lands.
_UNBUILT_2544 = [
    ("4.4a", "a launch on a login was sent with, §4.9e, §4.9d; `login_set`"),
    ("4.5a", "which is under its account's reserve alone (§6 *Usage gate*, TD-2544;"),
    ("4.5a", "for no built-in seat's or job's (§6 *Usage gate*, TD-2544;"),
    ("4.7", "never a built-in seat's or a job's, TD-2544;"),
    ("4.9d", "are not under it (*The login a seat starts on*;"),
    ("4.9d", "**A session on a set's list is under no team's reserve, wherever it is read** (TD-2544;"),
    ("4.9e", "on a seat's or a job's launch from a set's list, §4.9d;"),
    ("4.9e", "with `login_set` on a launch from a built-in set's list ("),
    ("4.9e", "or `builtin` with its `login_list`, as at the gate, §6 *Usage gate*;"),
    ("4.9e", "on a seat's or a job's launch, §4.9d;"),
    ("4.9e", "team the record carries (§4.9d *The login a seat starts on*, TD-2544;"),
    ("6", "before it (*Usage gate*, TD-2544;"),
    ("6", "never a session on a built-in set's list ("),
    ("6", "whether it is over its line (§4.9d *The login a seat starts on*, TD-2544;"),
    ("glossary", "never for a built-in seat's or a job's (TD-2544;"),
]  # fmt: skip


@pytest.mark.parametrize(("num", "named"), _UNBUILT_2544, ids=[f"{n}:{i}" for i, (n, _) in enumerate(_UNBUILT_2544)])
def test_td_2544_passages_say_they_are_not_built(num, named):
    raw = (DIR.parent / "glossary.md").read_text(encoding="utf-8") if num == "glossary" else section(num)
    text = re.sub(r"\s+", " ", raw)
    at = text.find(named)
    assert at >= 0, f"§{num} no longer names {named!r}"
    marked = re.match(r" ?\*designed, not built\*, TD-2624\b", text[at + len(named) :])
    if _records_carry_login_set():
        assert not marked, f"TD-2624 has landed: remove §{num}'s *designed, not built* mark after {named!r}"
    else:
        assert marked, f"§{num} states {named!r} as working, but TD-2624 has not landed: mark it *designed, not built*"


def test_td_2544_config_sample_says_it_is_not_built():
    """§5's `teams.<team>.reserve` comment, in a code block, carries the plain mark."""
    text = section("5")
    marked = "never a built-in seat's or a job's (§4.9d; designed, not built, TD-2624)" in text
    assert marked != _records_carry_login_set(), "§5's teams.<team>.reserve comment: mark it while TD-2624 is open"


# TD-1920's design (a person's own step reads *yours to <verb>*, its card *yours*, in indigo) is designed and its
# builds are open (TD-2730): TD-1951 builds the reading, the words, `start` and the owner predicate, TD-1952 the indigo.
# Each passage that states one as working says *designed, not built* and names that build within a few words after
# the phrase below (which stops short of the mark's own comma or semicolon, so it outlives the mark), while the build
# is in the ledger and not archived. Each build removes its own marks and archives its entry in the same pull request;
# the other build's marks stay until it lands.
_UNBUILT_1920 = [
    ("4.4", "the same for every repo the home reads (TD-1920", "TD-1951"),
    ("4.4", "an open entry the person owns that nothing holds, *The card's status*; TD-1920", "TD-1951"),
    ("4.4", "where the blocker is a person's step (*The card's status*, TD-1920", "TD-1951"),
    ("4.4", "(*yours*, a person's step, TD-1920, below", "TD-1951"),
    ("4.4", "(*after your TD-n* where it is a person's step, TD-1920", "TD-1951"),
    ("4.4", "(*yours* where a member is a person's step, TD-1920", "TD-1951"),
    ("4.4", "accepted. A person's step (TD-1920", "TD-1951"),
    ("4.4", "(*after your TD-n* for a person's step", "TD-1951"),
    ("4.4", "**A person's step reads as theirs, never *ready*** (TD-1920", "TD-1951"),
    ("4.4", "its colour is its own, **indigo** (`--yours`, §4.5 screen 1 *Colour*", "TD-1952"),
    ("4.4", "and each person's step (*The card's status*, TD-1920", "TD-1951"),
    ("4.4", "else its first person's step by key (*The card's status*, TD-1920", "TD-1951"),
    ("4.4", "the person's owner words of *The page's kinds*, TD-1920", "TD-1951"),
    ("4.5", "that nothing holds and nothing asks (§4.4 *The card's status*, TD-1920", "TD-1952"),
    ("4.5", "for a *yours* status (a person's step, §4.4 *The card's status*, TD-1920", "TD-1952"),
    ("4.5", "(*yours*, indigo, TD-1920", "TD-1952"),
    ("4.5", "indigo a person's step (*yours to <verb>*, TD-1920", "TD-1952"),
    ("4.5", "a person's step included (§4.4 *The card's status*, TD-1920", "TD-1951"),
    ("4.5", "(teal *waiting*, indigo *yours*, the latter", "TD-1952"),
    ("4.5a", "| display only (TD-1920", "TD-1951"),
    ("4.5a", "its indigo", "TD-1952"),
    ("4.5a", "a settling, claimed or waiting row, and a person's step (TD-1920", "TD-1951"),
    ("4.5a", "so a card whose one item is a step draws the header's (TD-1920", "TD-1951"),
    ("glossary", "(design §4.4 *The card's status*, TD-1920", "TD-1951"),
    ("glossary", "its indigo", "TD-1952"),
]  # fmt: skip


def _td1920_texts() -> dict[str, str]:
    """Each design file by its section number, and the glossary, whitespace folded."""
    paths = {p.name.split("-", 1)[0]: p for p in DIR.glob("*.md")} | {"glossary": DIR.parent / "glossary.md"}
    return {num: re.sub(r"\s+", " ", p.read_text(encoding="utf-8")) for num, p in paths.items()}


@pytest.mark.parametrize(("num", "named", "build"), _UNBUILT_1920, ids=[f"{n}:{b}:{i}" for i, (n, _, b) in
                         enumerate(_UNBUILT_1920)])  # fmt: skip
def test_td_1920_passages_say_they_are_not_built(num, named, build):
    text = _td1920_texts()[num]
    at = text.find(named)
    open_ = (_LEDGER / f"{build}.md").exists()
    if at < 0 and not open_:
        return  # the phrase was the mark's own clause, removed with it
    assert at >= 0, f"§{num} no longer names {named!r}"
    after = text[at + len(named) : at + len(named) + 60]
    marked = re.search(rf"\*?designed, not built\*?, {build}\b", after)
    if open_:
        assert marked, f"§{num} states {named!r} as working while {build} is open: mark it *designed, not built*"
    else:
        assert not marked, f"{build} is archived: remove §{num}'s *designed, not built* mark after {named!r}"


def test_td_1920_mentions_are_each_in_the_table():
    """While a build is open, a new passage naming TD-1920 needs a row above, so it cannot read as built unmarked: a
    mention counts as covered only from a row's phrase to its mark's window (60 characters past it, as the per-row
    test reads), so an unmarked one written just after a marked one is still caught."""
    if not any((_LEDGER / f"{b}.md").exists() for _, _, b in _UNBUILT_1920):
        return  # both built: the table's rows check that the marks are gone
    loose = []
    for num, text in _td1920_texts().items():
        spans = [(a, a + len(n) + 60) for m, n, _ in _UNBUILT_1920 if m == num and (a := text.find(n)) >= 0]
        loose += [f"§{num}: …{text[max(0, t.start() - 80) : t.end()]}" for t in re.finditer(r"TD-1920\b", text)
                  if not any(a <= t.start() <= b for a, b in spans)]  # fmt: skip
    assert not loose, "a passage names TD-1920 with no row in _UNBUILT_1920:\n" + "\n".join(loose)


# TD-2512's design (the sessions the home starts on its own wait for room on their host, and the person is told) is
# designed and its builds are open (TD-2971): TD-2886 builds the room test and the holding, TD-2887 the telling (the
# Inbox row, `ao disk`'s room line, `ao new`'s warning and the form's note). Each passage that states one as working
# says *designed, not built* and names that build just after the phrase below (which stops short of the mark's own
# semicolon or parenthesis, so it outlives the mark) while the build is in the ledger and not archived. Each build
# removes its own marks and archives its entry in the same pull request; the other build's marks stay until it lands.
_UNBUILT_2512 = [
    ("4.4a", "a create's for want of room (§4.9 *Room on a host*", "TD-2886"),
    ("4.5a", "**Room** (§4.9 *Room on a host*, TD-2512", "TD-2887"),
    ("4.5a", "| Inbox row: waiting for room | **Snooze ▾** | (TD-2512", "TD-2887"),
    ("4.6", "the memory half of a host's room (§4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("4.7", "samscrape: TD-5* (§4.9 *Room on a host*, TD-2512", "TD-2887"),
    ("4.7", "the create's reply carrying `room` (§4.9 *Room on a host*, TD-2512", "TD-2887"),
    ("4.9", "but a start that asks to wait for room (*Room on a host*, below", "TD-2886"),
    ("4.9", "(one that waits is, *Room on a host*", "TD-2886"),
    ("4.9", "**Room on a host** (TD-2512", "TD-2886"),
    ("4.9", "what the person is told of a wait,", "TD-2887"),
    ("4.9", "**One test, under one lock, at the take, before anything is made**", "TD-2886"),
    ("4.9", "**What a refusal does**", "TD-2886"),
    ("4.9", "a host that refused is tried no more that pass**", "TD-2886"),
    ("4.9", "**Offer again waits too, after the old holder is ended**", "TD-2886"),
    ("4.9", "**The order a short room is shared in**", "TD-2886"),
    ("4.9", "The person is told before and after", "TD-2887"),
    ("4.9", "**What waits is said**", "TD-2887"),
    ("4.9", "**A ref's time, and its lapse**", "TD-2887"),
    ("4.9c", "a refusal spends no offer (§4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("4.9c", "within the team's size and its host's room (§4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("4.9c", "like an offer's, starts only where its host has room (§4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("4.9d", "held starts in it (§4.9 *Room on a host*, *The order a short room is shared in*, TD-2512", "TD-2886"),
    ("4.9d", "the home offers a session only where its host has room (§4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("4.9d", "but started only where its host has room (§4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("4.9d", "waits for room on its host (§4.9 *Room on a host*", "TD-2886"),
    ("4.10", "for 15 minutes (§4.9 *Room on a host*, TD-2512", "TD-2887"),
    ("6", "waits for room and may be, §4.9 *Room on a host*, TD-2512", "TD-2886"),
    ("glossary", "(design §4.9 *Room on a host*, TD-2512", "TD-2886"),
]  # fmt: skip


@pytest.mark.parametrize(("num", "named", "build"), _UNBUILT_2512, ids=[f"{n}:{b}:{i}" for i, (n, _, b) in
                         enumerate(_UNBUILT_2512)])  # fmt: skip
def test_td_2512_passages_say_they_are_not_built(num, named, build):
    text = _td1920_texts()[num]
    at = text.find(named)
    open_ = (_LEDGER / f"{build}.md").exists()
    if at < 0 and not open_:
        return  # the phrase was the mark's own clause, removed with it
    assert at >= 0, f"§{num} no longer names {named!r}"
    after = text[at + len(named) : at + len(named) + 60]
    marked = re.search(rf"\*?designed, not built\*?, {build}\b", after)
    if open_:
        assert marked, f"§{num} states {named!r} as working while {build} is open: mark it *designed, not built*"
    else:
        assert not marked, f"{build} is archived: remove §{num}'s *designed, not built* mark after {named!r}"


def test_td_2512_mentions_are_each_in_the_table():
    """While a build is open, a new passage citing *Room on a host* or TD-2512 needs a row above, so it cannot read as
    built unmarked; a row's mark covers its phrase and the 60 characters past it, or, for a §4.5a table row (its
    phrase begins `|`), the rest of the row's cell. §6's *Not here*, which says a host's room is not that section's,
    claims nothing."""
    if not any((_LEDGER / f"{b}.md").exists() for _, _, b in _UNBUILT_2512):
        return  # both built: the table's rows check that the marks are gone
    loose = []
    for num, text in _td1920_texts().items():
        spans = [(a, text.find(" |", a + len(n)) if n.startswith("|") else a + len(n) + 60)
                 for m, n, _ in _UNBUILT_2512 if m == num and (a := text.find(n)) >= 0]  # fmt: skip
        loose += [f"§{num}: …{text[max(0, t.start() - 80) : t.end()]}"
                  for t in re.finditer(r"TD-2512\b|\*Room on a host\*", text)
                  if not any(a <= t.start() <= b for a, b in spans)
                  and not text[t.start() : t.end() + 30].startswith("TD-2512) and who sets")]  # fmt: skip
    assert not loose, "a passage cites TD-2512's room with no row in _UNBUILT_2512:\n" + "\n".join(loose)


# TD-2354's design (a repo whose main cannot be read keeps the `promote:` block last read at main's head, in
# `block.json`, and so its promote row, its standing wait and the press's words) is designed and its build, TD-2363,
# is open (TD-2731). Each passage it added says *designed, not built* and names TD-2363 just after the phrase below
# (which stops short of the mark's own semicolon, so it outlives the mark) while TD-2363 is in the ledger and not
# archived; TD-2363 removes the marks and archives its entry in the same pull request.
_UNBUILT_2354 = [
    ("6", "a block already read stands while main cannot be read (below"),
    ("6", "**A main that cannot be read keeps its block** (TD-2354"),
    ("6", "or unread (*A main that cannot be read keeps its block*"),
    ("6", "since *Which commit* asks `origin/main` (TD-2354"),
    ("6", "it asks only that main be read at all (above, TD-2354"),
    ("4.5a", "the block the home keeps (§6 *A main that cannot be read keeps its block*, TD-2354"),
    ("4.5a", "or main cannot be read (§6 *A main that cannot be read keeps its block*"),
    ("4.5a", "**While main cannot be read** (TD-2354"),
    ("4.7", "while main is unread (§6 *A main that cannot be read keeps its block*, TD-2354"),
]  # fmt: skip


@pytest.mark.parametrize(("num", "named"), _UNBUILT_2354, ids=[f"{n}:{i}" for i, (n, _) in enumerate(_UNBUILT_2354)])
def test_td_2354_passages_say_they_are_not_built(num, named):
    text = _td1920_texts()[num]
    assert text.count(named) == 1, f"§{num} names {named!r} {text.count(named)} times, not once"
    after = text[text.find(named) + len(named) :][:60]
    marked = re.search(r"\*designed, not built\*, TD-2363\b", after)
    if (_LEDGER / "TD-2363.md").exists():
        assert marked, f"§{num} states {named!r} as working while TD-2363 is open: mark it *designed, not built*"
    else:
        assert not marked, f"TD-2363 is archived: remove §{num}'s *designed, not built* mark after {named!r}"


def test_td_2354_mentions_are_each_in_the_table():
    """While TD-2363 is open, a new passage naming TD-2354 needs a row above, so it cannot read as built unmarked."""
    if not (_LEDGER / "TD-2363.md").exists():
        return
    loose = []
    for num, text in _td1920_texts().items():
        spans = [(a, a + len(n)) for m, n in _UNBUILT_2354 if m == num and (a := text.find(n)) >= 0]
        loose += [f"§{num}: …{text[max(0, t.start() - 80) : t.end()]}" for t in re.finditer(r"TD-2354\b", text)
                  if not any(a <= t.start() <= b for a, b in spans)]  # fmt: skip
    assert not loose, "a passage names TD-2354 with no row in _UNBUILT_2354:\n" + "\n".join(loose)


# TD-2740: the Ready to close checklist is one fixed list in the pages' view (`ready_to_close`); a passage naming a
# merged PR, the ledger, or a repo's `ready_when` as a check says it is not built, until a build makes it so.
_UNBUILT_2740 = [
    ("2", "a merged PR and an updated ledger/attention board"),
    ("4.2", "`.shiftlead.yml`'s `ready_when` naming them"),
    ("4.2", "`gh pr view --json state` merged (when the branch has a PR)"),
    ("4.2", "The ledger/attention board touched since the session started (agent-cadence repos)"),
    ("4.2", "Each item is to be a named check in `.shiftlead.yml`"),
    ("5", "A directory session (no repo) is to reduce to `ready_when: [no_subagents]`"),
]  # fmt: skip


@pytest.mark.parametrize(("num", "named"), _UNBUILT_2740, ids=[f"{n}:{i}" for i, (n, _) in enumerate(_UNBUILT_2740)])
def test_td_2740_ready_to_close_passages_say_they_are_not_built(num, named):
    text = _td1920_texts()[num]
    assert text.count(named) == 1, f"§{num} names {named!r} {text.count(named)} times, not once"
    after = text[text.find(named) + len(named) :][:200]
    assert re.search(r"\*designed, not built\*", after), f"§{num} states {named!r} as built: mark it"


def test_td_2740_the_skill_names_the_checklist_not_ready_when():
    skill = (pathlib.Path(__file__).parents[1] / "src/shiftlead/skill.md").read_text(encoding="utf-8")
    assert "ready_when" not in skill and "**Ready to close** checklist" in skill
