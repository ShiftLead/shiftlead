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


def test_sections_4_4_and_4_5a_draw_no_due_strip_as_present():
    """§4.4 and §4.5a name the Due strip only as not built (TD-2866), or inside a row's name they cite.

    A row scoped to the strip alone says so itself; one naming it beside a built surface is covered by the
    one paragraph above §4.5a's table."""
    cited = re.compile(r"\*(Inbox row / Queue card / )?Due strip( / Inbox\s+board row)?[^*]*\*(?!\*)")
    assert "due strip" not in cited.sub("", section("4.4")).lower()

    intro, table = section("4.5a").split("| Where | Control | Does |", 1)
    assert "The **Due strip** is not built (§7" in intro
    shared = 0
    for line in table.splitlines():
        if not line.startswith("| "):
            assert "due strip" not in line.lower(), line
            continue
        where, rest = line[1:].split(" | ", 1)
        if where.strip() == "Due strip":
            assert "Not built, as the strip" in rest, line
        elif "Due strip" in where:
            assert " / " in where, line
            shared += 1
        assert "due strip" not in cited.sub("", rest).lower(), f"a row draws the Due strip as present: {line[:120]}"
    assert shared, "no row names the Due strip beside another surface: the paragraph above the table is stale"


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
    ("4.4", "the same for every repo the home reads (TD-1920", "TD-3486"),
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
    ("4.4", "the person's owner words of *The page's kinds*, TD-1920", "TD-3486"),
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


_MARK_2740 = r"\*designed,\s+not\s+built\*"


def _raw_2740(num: str) -> str:
    return next(p for p in DIR.glob("*.md") if p.name.split("-", 1)[0] == num).read_text(encoding="utf-8")


def _marked_2740(raw: str, named: str) -> bool:
    """Whether `named`'s own paragraph or list item marks it *designed, not built* within 200 characters after it
    (TD-3009): the window stops at a blank line or the next list item, so a neighbour's mark never counts."""
    blocks = [re.sub(r"\s+", " ", b) for b in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)", raw)]
    own = [b for b in blocks if named in b]
    return len(own) == 1 and bool(re.search(_MARK_2740, own[0][own[0].find(named) + len(named) :][:200]))


@pytest.mark.parametrize(("num", "named"), _UNBUILT_2740, ids=[f"{n}:{i}" for i, (n, _) in enumerate(_UNBUILT_2740)])
def test_td_2740_ready_to_close_passages_say_they_are_not_built(num, named):
    text = _td1920_texts()[num]
    assert text.count(named) == 1, f"§{num} names {named!r} {text.count(named)} times, not once"
    assert _marked_2740(_raw_2740(num), named), f"§{num} states {named!r} as built: mark it"


@pytest.mark.parametrize(("num", "named"), _UNBUILT_2740, ids=[f"{n}:{i}" for i, (n, _) in enumerate(_UNBUILT_2740)])
def test_td_3009_each_ready_to_close_case_fails_with_its_own_mark_removed(num, named):
    # TD-3009: a neighbour's mark once fell inside the ledger row's window; each row's case reads only its own mark.
    raw = _raw_2740(num)
    at = re.search(r"\s+".join(map(re.escape, named.split())), raw)
    assert at, f"§{num} no longer names {named!r}"
    mark = re.compile(_MARK_2740).search(raw, at.end())
    assert mark, f"§{num} has no mark after {named!r}"
    assert not _marked_2740(raw[: mark.start()] + raw[mark.end() :], named), f"§{num}: {named!r} passes unmarked"


def test_td_2740_the_skill_names_the_checklist_not_ready_when():
    skill = (pathlib.Path(__file__).parents[1] / "src/shiftlead/skill.md").read_text(encoding="utf-8")
    assert "ready_when" not in skill and "**Ready to close** checklist" in skill


def test_td_2711_every_role_the_host_agent_acts_on_is_named_in_invariant_9():
    """§9 invariant 9 names each read of `role` that acts (TD-2711): every `.role == "<name>"` (or `!=`) in
    `src/sessionorc` compares against a role the invariant names, and the person's own shell's *no role* is named."""
    src = pathlib.Path(__file__).parents[1] / "src/sessionorc"
    found = {
        m.group(1)
        for path in src.rglob("*.py")
        for m in re.finditer(r"\.role\s*[!=]=\s*\"([^\"]+)\"", path.read_text(encoding="utf-8"))
    }
    assert found == {"fact-checker", "anchor", "techlead"}, f"name each in §9 invariant 9: {found}"
    inv = section("9")
    start = inv.index("**What `role` is read for** (TD-2711)")
    named = inv[start : inv.index("A new read of `role` that acts is a change to this list first.", start)]
    for role in sorted(found):
        assert f"`{role}`" in named, f"§9 invariant 9 does not name the read of role {role!r}"
    assert "**the person's own shell has no role**" in named
    assert "and not record.role" in (src / "mail.py").read_text(encoding="utf-8")


def test_td_2783_glossary_and_ui_name_settings_writers_as_section_5_does():
    # TD-2783: §5 lists several writers of settings.yml (set_reach, the team page's calls, the person's hand), so
    # neither the glossary's *setting* nor §4.5 screen 8 may say every setting is written only through set_settings.
    five = re.sub(r"\s+", " ", section("5"))
    assert "**`set_reach`**" in five and "**The person's hand**" in five and "never by `set_settings`" in five
    glossary = (DIR.parent / "glossary.md").read_text(encoding="utf-8")
    entry = re.sub(r"\s+", " ", glossary[glossary.index("- **setting** —") :].split("\n- **", 1)[0])
    assert "written only through `set_settings`" not in entry
    assert "the writers §5 lists" in entry and "`set_reach`" in entry and "hand" in entry
    ui = re.sub(r"\s+", " ", section("4.5"))
    assert "(§5), written only through `set_settings`" not in ui
    assert "which this page writes only through `set_settings` (§5 lists the file's other writers)" in ui


def test_td_2810_glossary_early_names_what_restart_reading_reads_not_early():
    # TD-2810: `_restart_reading` reads a pushed commit and a context reading over its bound as not early, and a
    # repeat of a reported `done` as early even after a push; the glossary's *early* says the same.
    src = (DIR.parent.parent / "src" / "sessionorc" / "agent_common.py").read_text(encoding="utf-8")
    assert "not early: pushed " in src and '"not early: context over its bound"' in src
    glossary = (DIR.parent / "glossary.md").read_text(encoding="utf-8")
    entry = re.sub(r"\s+", " ", glossary[glossary.index("- **early** —") :].split("\n- **", 1)[0])
    assert "TD-249 lands" not in entry
    assert "*A pushed commit is new work*" in entry and "*not early: pushed <sha> this run*" in entry
    assert "*three runs running*" in entry and "reported `done` stays early" in entry
    assert "*A run past its context bound is not early*" in entry and "*not early: context over its bound*" in entry


@pytest.mark.parametrize("num", ["4.4", "4.8", "4.9b"])
def test_td_2836_design_names_cadence_scripts_as_agent_cadences_not_this_repos(num):
    # This repo pins agent-cadence: `check_cadence.py` and `ledger.py` run as `agent-cadence run …`, and no
    # `scripts/` copy of either is synced here (§4.7 is TD-2660's; the id script's passages are TD-2651's).
    text = section(num)
    named = re.findall(r"(?<!files/)scripts/(?:check_cadence|ledger)\.py", text)
    assert not named, f"§{num} names {named} as a file of this repository"
    synced = re.findall(r"synced[^.]{0,40}`ledger\.py`|`(?:scripts/)?ledger\.py`[^.]{0,40}synced", text)
    assert not synced, f"§{num} calls ledger.py synced: {synced}"


@pytest.mark.parametrize("num", ["5", "6"])
def test_td_2836_served_repo_passages_name_scripts_paths_only_for_synced_copies(num):
    # §5 and §6 speak of every served repo: a `scripts/` path of the gate or the ledger script is given only
    # beside the synced copies it belongs to, or in an unserved repo's error text, never as every repo's form.
    text = " ".join(section(num).split())
    for m in re.finditer(r"(?<!files/)scripts/(?:check_cadence|ledger)\.py", text):
        near = text[max(0, m.start() - 300) : m.end() + 100]
        assert re.search(r"synced copies|unserved|no gate|reads its path in the checkout", near), (
            f"§{num} gives {m.group()} unqualified: …{text[max(0, m.start() - 120) : m.end() + 40]}…"
        )


def test_td_2836_layout_slots_passage_names_the_forms_repoconfig_fills(tmp_path):
    # §5 *The layout slots* and the `ledger:` key say what `repoconfig.layout` fills in a pinned repo and in one
    # with synced copies: the resolver's commands there, `python3 scripts/…` only here.
    from shiftlead import repoconfig

    (tmp_path / "docs").mkdir()
    synced = repoconfig.layout(repoconfig.load_text(None, tmp_path))
    (tmp_path / "docs" / "cadence.toml").write_text(f'[agent-cadence]\nsource = "/src"\nref = "{"a" * 40}"\n')
    cfg = repoconfig.load_text(None, tmp_path)
    cfg.venv = "/v"
    pinned = repoconfig.layout(cfg)
    said = " ".join(section("5").split())
    for slot, words in (
        ("{gate}", "agent-cadence run check_cadence.py"),
        ("{merge}", "agent-cadence run forge.py"),
        ("{ledger_check}", "agent-cadence run ledger.py --check"),
    ):
        assert f"/v/bin/{words}" in pinned[slot] and f"*{words}" in said, slot
    for slot, words in (
        ("{gate}", "python3 scripts/check_cadence.py"),
        ("{merge}", "python3 scripts/forge.py"),
        ("{ledger_check}", "python3 scripts/ledger.py --check"),
    ):
        at = [m.start() for m in re.finditer(re.escape(f"`{words}"), said)]
        assert words in synced[slot] and at, slot
        assert all("synced copies" in said[max(0, i - 80) : i] for i in at), slot


ROOT = INDEX.parent.parent
# a `§4.9c *…*` citation, and the italics listed after it (`*A*, *B*`, `*A* and *B*`, `act 5 *A*`)
CITE_4_9C = re.compile(r"§4\.9c(?: act \d+)? (\*[^*]+\*(?:(?:, | and )\*[^*]+\*)*)")


def _flat(text: str) -> str:
    """`text` with a wrap's newline, indent and comment hash read as one space, and a string literal's implicit
    join (`"… " "…"`) as none, as a citation is read."""
    return re.sub(r'"\s+f?"', "", re.sub(r"\n[ \t]*(?:# ?)?", " ", text))


def test_td_2862_every_4_9c_citation_in_code_and_tests_names_a_passage_of_4_9c():
    # TD-2862: a `§4.9c *…*` under src/ or tests/ names text §4.9c has, an elided `*… …*` each of its parts; a
    # first-shape rule TD-1954 removed is cited as *What this replaces*, its old name in plain words.
    # test_design_prep.py's citations are made-up fixtures.
    said = " ".join(re.sub(r"[*`\\]", "", section("4.9c")).split())
    stale = []
    for path in sorted([*(ROOT / "src").rglob("*"), *(ROOT / "tests").glob("*.py")]):
        if path.suffix not in {".py", ".md", ".html", ".js", ".yml"} or path.name == "test_design_prep.py":
            continue
        for m in CITE_4_9C.finditer(_flat(path.read_text(encoding="utf-8"))):
            for cite in re.findall(r"\*([^*]+)\*", m.group(1)):
                parts = [p.strip(" .,") for p in re.split(r"…", " ".join(re.sub(r"[`\\]", "", cite).split()))]
                if not all(p in said for p in parts if p):
                    stale.append(f"{path.relative_to(ROOT)}: *{cite}*")
    assert not stale, "\n".join(stale)


def test_td_2961_glossary_design_and_reader_agree_on_pickable():
    # TD-2961: the glossary's *pickable* and design 4.4's *Pickable is derived* name every gate the reader holds
    # on, and say that an archived blocker releases only when it closed done or was superseded to one that did.
    from sessionorc import ledgerboard as lb

    def entry(n: int, blocked: str = "", status: str = "Open") -> str:
        line = f"**Blocked by:** {blocked}\n" if blocked else ""
        return f"## TD-{n}: entry {n}\n\n**Status:** {status}\n{line}\n"

    cases = {
        1: ("", True),
        2: ("until 2099-01-01", False),
        3: ("event (x)", False),
        4: ("TD-90", True),
        5: ("TD-91", False),
        6: ("TD-92", True),
        7: ("TD-93", False),
        8: ("until 2000-01-01", True),
        9: ("TD-94", False),
    }
    live = "# Ledger\n\n" + "".join(entry(n, b) for n, (b, _) in cases.items())
    archive = "# Archive\n\n" + "".join(
        entry(n, status=s)
        for n, s in [
            (90, "Resolved"),
            (91, "Dropped"),
            (92, "Superseded by TD-90"),
            (93, "Superseded by TD-91"),
            (94, "Frobbed"),
        ]
    )
    got = {e["id"]: e["pickable"] for e in lb.pickable(live, archive, today="2026-12-15")["entries"]}
    assert got == {f"TD-{n}": want for n, (_, want) in cases.items()}

    glossary = (DIR.parent / "glossary.md").read_text(encoding="utf-8")
    words = re.sub(r"\s+", " ", glossary[glossary.index("- **pickable** —") :].split("\n- **", 1)[0])
    design = re.sub(r"\s+", " ", section("4.4"))
    rule = design[design.index("**Pickable is derived, never written**") :][:3000]
    for text in (words, rule):
        for gate in ("decision (<person>)", "event (<name>)", "until YYYY-MM-DD", "retired", "Superseded", "Dropped"):
            assert gate in text, gate
    assert "every entry it names archived" not in words
