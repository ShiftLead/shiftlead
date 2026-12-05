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
# builds TD-1951 and TD-1952 are open (TD-2730): while either is in the ledger and not archived, every passage of the
# design and the glossary that names TD-1920 says *designed, not built* beside it. The build that lands last removes
# the marks and archives its entry in the same pull request.
_TD1920_BUILDS = ("TD-1951", "TD-1952")


def _td1920_texts():
    yield from ((p.name, p.read_text(encoding="utf-8")) for p in DIR.glob("*.md"))
    glossary = DIR.parent / "glossary.md"
    yield glossary.name, glossary.read_text(encoding="utf-8")


def test_td_1920_passages_say_they_are_not_built():
    open_ = [b for b in _TD1920_BUILDS if (_LEDGER / f"{b}.md").exists()]
    if not open_:
        return  # built: the marks are the last builder's to remove
    unmarked = []
    for name, raw in _td1920_texts():
        text = re.sub(r"\s+", " ", raw)
        for m in re.finditer(r"TD-1920\b", text):
            near = text[max(0, m.start() - 260) : m.end() + 260]
            if not re.search(r"[Dd]esigned, not built\*?[,:][^.]*TD-195[12]\b", near):
                unmarked.append(f"{name}: …{text[max(0, m.start() - 80) : m.end() + 40]}…")
    assert not unmarked, f"names TD-1920 as built while {', '.join(open_)} is open:\n" + "\n".join(unmarked)
    lead = re.sub(r"\s+", " ", section("4.4"))
    at = lead.index("**A person's step reads as theirs, never *ready***")
    assert all(b in lead[at : at + 300] for b in _TD1920_BUILDS), "the rule's lead names its two builds"
