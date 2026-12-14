"""The ledger's own rules, checked against the ledger and archive that state them.

The ledger says IDs are "assigned in order and never reused", and its v1 summary table listed
"exactly the entries that have a body in this file". Both were broken on 2026-09-13:
TD-043 was assigned twice — once for a tmux paste-buffer race that was fixed and archived, and
once, hours later and by a different session, for a vocabulary entry — because nothing reads the
two files together. A concurrent fleet re-reads a resolved entry's number all the time; these
tests are the check the prose asked for.
"""

import importlib.util
import re
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

import pytest
from conftest import pinned_script, repo_ledger

from sessionorc import ledger
from sessionorc import ledgerboard as lb

# The ledger and its archive as the home reads them, in either layout (TD-1195): `docs/ledger/` joins
# its README and one file per entry into the text the v1 file held, without its summary table.
OPEN, ARCHIVE = "the ledger", "the archive"
TEXTS = dict(zip((OPEN, ARCHIVE), repo_ledger(), strict=True))


def text(path):
    # The entry template lives in an HTML comment and is headed TD-001, which is a real id.
    return ledger.strip_comments(TEXTS[path])


def headings(path):
    # the reader's own heading (ledgerboard's, TD-585): these tests read what the page counts
    return [m[1] for m in lb.HEADING_RE.finditer(text(path))]


def entries(path):
    """(id, body) for each entry, the body running to the next heading."""
    t = text(path)
    return list(zip(headings(path), re.split(r"^## TD-\d{3,}:", t, flags=re.M)[1:], strict=True))


def test_no_id_is_used_twice_anywhere_in_the_ledger():
    both = headings(OPEN) + headings(ARCHIVE)
    repeated = sorted(id_ for id_, n in Counter(both).items() if n > 1)
    assert not repeated, f"TD ids are never reused, but these have two entries: {repeated}"


def test_an_open_entry_and_an_archived_one_never_share_a_number():
    # The dangerous half of a reuse: the archive's copy is what a merged PR, a test docstring and
    # a board line point at, so a new entry taking that number silently redirects all of them.
    clash = sorted(set(headings(OPEN)) & set(headings(ARCHIVE)))
    assert not clash, f"resolved and open entries share a number: {clash}"


def test_ids_are_assigned_in_order_within_each_file():
    for path in (OPEN, ARCHIVE):
        ids = headings(path)
        assert ids, f"{path} has no entries"
        # The archive is append-ordered by resolution, not by id; only the open file is sorted.
        if path == OPEN:
            # by number: past TD-999 a string sort puts TD-1000 before TD-993
            assert ids == sorted(ids, key=lambda i: int(i[3:])), f"{path}'s entries are out of id order: {ids}"


def test_every_entry_has_a_body_and_not_someone_elses():
    """The failure that hid the reuse: an archived entry can lose its body entirely.

    Four entries (TD-007, TD-009, TD-012, TD-013) had their four bodies stacked under the last
    heading, and TD-015 and TD-016 were archived with TD-017's body pasted under their titles —
    so the archive claimed `send --wait` was a seen-state feature. A heading with no fields of
    its own is the shape both bugs take.
    """
    for path in (OPEN, ARCHIVE):
        for id_, body in entries(path):
            assert "**Priority:**" in body, f"{path} {id_} has a heading but no entry under it"
            assert "**Why:**" in body, f"{path} {id_} has no **Why:**"
        for id_, body in entries(ARCHIVE):
            assert archived_with_its_outcome(id_, body), f"an archived entry records how it was resolved: {id_}"


def archived_with_its_outcome(id_: str, body: str) -> bool:
    """An archived entry says how it ended (TD-1678): a `**Resolved:**` line, or ledgerboard's other archived
    forms (SPEC *Superseded and dropped*, v2.4) — a Status `Superseded <date> by TD-m` or `Dropped <date>`,
    read by ledgerboard's own reader, with its why on an `archived: Superseded|Dropped — …` Log line."""
    if "**Resolved:**" in body:
        return True
    (e,) = lb.entries(f"## {id_}: x{body}")
    status = e["fields"].get("status") or ""
    word = lb.first_word(status)
    # the successor as ledgerboard reads it: `TD-m`, or another repo's `<repo>#TD-m`
    if word == "superseded" and not re.search(rf"\bby[ \t]+{lb.LOG_ID}(?![\w#/-]|\.\w)", status, re.I):
        return False
    return word in ("superseded", "dropped") and bool(
        re.search(rf"^- \d{{4}}-\d{{2}}-\d{{2}}: archived: {word.capitalize()} — \S", body, re.M)
    )


@pytest.mark.parametrize("how", ["resolved", "superseded", "superseded-elsewhere", "dropped"])
def test_ledgerboards_own_archived_forms_pass_the_body_check(how):
    """The archive writer's three forms (`ledger.py archive`, `--superseded-by`, `--dropped`) each pass the
    body check, so the helper's output and this test cannot drift apart again (TD-1678: #3447's precheck
    went red on a `--superseded-by` archive); an archived entry with none of them still fails it."""
    entry = (
        "## TD-9001: a test entry\n\n**Priority:** low\n**Type:** debt\n**Added:** 2026-11-11\n**Status:** Open\n\n"
        "**Why:** because.\n\n**Fix:** do it.\n\n**Done when:** done.\n"
    )
    how_args = {
        "resolved": {"pr": 1, "pointer": "tests"},
        "superseded": {"superseded_by": "TD-9002"},
        "superseded-elsewhere": {"superseded_by": "other#TD-9002"},
        "dropped": {"dropped": True},
    }[how]
    done = lb.edit_entry(entry, "archive", today="2026-11-11", why="the reason", **how_args)
    id_, body = re.match(r"## (TD-\d+):[^\n]*(.*)", done, re.S).groups()
    assert archived_with_its_outcome(id_, body), done
    assert ("**Resolved:**" in body) == (how == "resolved")
    bare = re.sub(r"^- [^\n]*archived:[^\n]*\n?", "", body, flags=re.M).replace("**Resolved:**", "**Gone:**")
    assert not archived_with_its_outcome(id_, bare), bare
    open_body = entry.split(":", 1)[1].split("\n", 1)[1]
    assert not archived_with_its_outcome("TD-9001", open_body)


def test_no_two_entries_share_a_body():
    """Corruption #3 in isolation: a well-formed body pasted under the wrong title.

    TD-015 and TD-016 were each archived with TD-017's seen-state body beneath them. Every entry
    was then structurally perfect — a Priority, a Why, a Resolved — and the archive still said
    `send --wait` was a phone-triage seen mark. Nothing about the *shape* of such an entry is
    wrong, so the signal is that two ids carry the same prose.

    The limit, and it is inherent: two entries whose bodies are *swapped* rather than duplicated
    leave every paragraph unique and pass this. No shape check can catch that — it is a claim
    about meaning, and only a reader comparing an entry to the code it describes will see it.
    """
    for path in (OPEN, ARCHIVE):
        whys: dict[str, str] = {}
        for id_, body in entries(path):
            why = body[body.index("**Why:**") :].split("\n\n")[0].strip() if "**Why:**" in body else ""
            if why and why in whys.values():
                other = next(k for k, v in whys.items() if v == why)
                raise AssertionError(f"{path}: {id_} and {other} have the same **Why:** — one is under the wrong title")
            whys[id_] = why


def test_no_entry_body_dangles_below_the_entry_it_belongs_to():
    """The other half of the stacking bug, and what a bad repair leaves behind: a `Location`/`Why`/
    `Resolved` block with no heading over it, adopted by whichever entry happens to sit above it.

    Two of these had been hanging off TD-001 since 2026-09-09 — they were TD-015's and TD-016's
    real bodies — and reading the file top to bottom does not reveal them, because they look like
    a continuation of the entry above.
    """
    for path in (OPEN, ARCHIVE):
        for id_, body in entries(path):
            # Anchored to the line start: an entry may legitimately name these fields in its prose.
            # `Resolved` and `Related` are counted too: an orphan carrying only those would sit
            # below an entry unnoticed otherwise (re-review of PR #138).
            for fld in ("Location", "Why", "Resolved", "Related"):
                n = len(re.findall(rf"^\*\*{fld}:\*\*", body, re.M))
                assert n <= 1, f"{path}: {id_} has {n} {fld} lines — an unheaded entry is dangling below it"


def test_the_open_file_holds_open_work_only():
    """`technical_debt.md` says of itself: "This file holds open work only."

    An entry whose Status begins Done or Resolved has been finished and belongs in the archive
    with its summary row deleted (cadence §2). TD-040 and TD-041 sat in the open file for a day
    after they were finished, which is how a reader counting open work gets the wrong number and
    how a session picking one up finds the work already merged. A *partly* done entry stays —
    that is the whole point of the Status field — so this checks only the two words that mean
    finished, at the start of the line where the convention puts them.
    """
    done = [id_ for id_, body in entries(OPEN) if re.search(r"^\*\*Status:\*\*\s*(Done|Resolved)\b", body, re.M)]
    assert not done, f"finished entries still in the open file (move them to the archive, cadence §2): {done}"


def _script():
    """agent-cadence's `scripts/ledger.py`, loaded from the pinned tree: the reader of the preamble's `Fields:` line."""
    spec = importlib.util.spec_from_file_location("cadence_ledger", pinned_script("ledger.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # its dataclasses look their module up by name
    spec.loader.exec_module(mod)
    return mod


# TD-248: one list of words, not two. The ledger's preamble declares them (cadence §2.12) and
# agent-cadence's script reads them, so the test and the script cannot disagree about what an Owner is.
# A fixture, not a module constant: where the pinned tree does not resolve, its tests skip, not the file.
class Declared(NamedTuple):
    words: dict
    flags: list
    owners: set
    kinds: set


@pytest.fixture(scope="module")
def declared() -> Declared:
    words, flags = _script().declared(TEXTS[OPEN])
    return Declared(words, flags, set(words.get("owner", ())), set(words.get("kind", ())))


HEADER = re.compile(
    r"^\*\*Added:\*\*[^\n]*\n\*\*Owner:\*\* (?P<owner>\S+)\n\*\*Kind:\*\* (?P<kind>\S+)(?P<rest>[^\n]*)\n",
    re.M,
)


def test_the_preamble_declares_the_owner_and_kind_words(declared):
    """TD-248: the `Fields:` line is read whole, and it is where both sets come from.

    A line the script cannot read is a flag there and an empty set here, which would fail every
    entry below with *unknown Owner* and hide the cause; this says it first. The words of the
    paragraph above the line are prose, so they are held to the line too.
    """
    DECLARED, OWNERS, KINDS = declared.words, declared.owners, declared.kinds
    assert not declared.flags, declared.flags
    assert OWNERS and KINDS, f"the preamble's Fields: line declares Owner and Kind, read as {DECLARED}"
    pre = TEXTS[OPEN].split("\n## ", 1)[0]
    prose = {"Owner": OWNERS, "Kind": KINDS}
    for name, words in prose.items():
        said = re.search(rf"\*\*{name}\*\* — [^(]*\(([^)]*)\)", pre)
        assert said, f"the preamble's paragraph names the {name} words in brackets"
        assert set(re.findall(r"`([^`]+)`", said[1])) == words, f"{name}: the paragraph and the Fields: line differ"


def test_the_template_offers_the_declared_owner_and_kind_words(declared):
    """TD-2442: a new entry is copied from the preamble's template, so its words are the `Fields:` line's.

    The template offered `dev-cadence` as an Owner the line did not declare, which a session copying
    it would write and the ledger's check would then flag.
    """
    template = re.search(r"<!-- Entry template:(.*?)-->", TEXTS[OPEN], re.S)
    assert template, "the preamble carries an entry template in a comment"
    for name, words in {"Owner": declared.owners, "Kind": declared.kinds}.items():
        line = re.search(rf"^\*\*{name}:\*\* (.+)$", template[1], re.M)
        assert line, f"the template has an {name} line"
        assert {w.strip() for w in line[1].split("|")} == words, f"{name}: the template and the Fields: line differ"


def test_the_template_carries_the_type_line_after_priority():
    """TD-2881: the template has cadence §2.11's `Type`, right after Priority, with the pinned script's words."""
    template = re.search(r"<!-- Entry template:(.*?)-->", TEXTS[OPEN], re.S)
    assert template, "the preamble carries an entry template in a comment"
    line = re.search(r"^\*\*Priority:\*\* [^\n]+\n\*\*Type:\*\* (.+)$", template[1], re.M)
    assert line, "the template has a Type line right after Priority"
    assert {w.strip() for w in line[1].split("|")} == set(_script().TYPES)


def test_every_open_entry_carries_the_header_in_order_with_known_values(declared):
    """TD-118: `Owner` and `Kind` after `Added`, so an out-of-work search filters on them.

    Every open entry has both, right after `Added`, with a value from the preamble's list — a
    missing header or a typo'd owner would drop an entry out of every filter silently.
    """
    OWNERS, KINDS = declared.owners, declared.kinds
    for id_, body in entries(OPEN):
        m = HEADER.search(body)
        assert m, f"{id_}: Owner and Kind go together, in that order, right after Added"
        assert m["owner"] in OWNERS, f"{id_}: unknown Owner {m['owner']!r} (one of {sorted(OWNERS)})"
        assert m["kind"] in KINDS, f"{id_}: unknown Kind {m['kind']!r} (one of {sorted(KINDS)})"
        # TD-323: a live check names its build after the word (`live-check #<n>`, design §4.9b); no
        # other kind is followed by anything
        rest = m["rest"].strip()
        assert not rest or (m["kind"] == "live-check" and re.fullmatch(r"#\d+(?:[ ,]+#\d+)*", rest)), (
            f"{id_}: after the Kind's word only a live check's build PRs (#<n>), read {rest!r}"
        )


def test_no_entry_writes_a_pickable_line(declared):
    """TD-228 slice 3: pickable is derived from `Blocked by:` (cadence §2.4), never written.

    A written `**Pickable:** no` with no blocker hid two entries from every lane (TD-248); a line
    that cannot be written cannot disagree with the derived reading. The template in the preamble's
    comment is held to it too, since a new entry is copied from there.
    """
    lines = [ln for ln in TEXTS[OPEN].splitlines() if ln.startswith("**Pickable:**")]
    assert not lines, f"the ledger writes Pickable on {len(lines)} line(s): say what blocks it as Blocked by"
    assert "pickable" not in declared.words, "the preamble's Fields: line declares no Pickable words"


def test_the_readme_writes_every_ledger_command_as_the_pinned_script_runs():
    """TD-2441: the README's ledger commands run as written in a fresh worktree.

    The repo carries no `scripts/ledger.py` (it pins agent-cadence, TD-129), so a command written as
    `python3 scripts/ledger.py …` or a bare `ledger.py set …` fails as typed. Every backticked command
    naming the script is `agent-cadence run ledger.py …`, and each subcommand or option it starts with
    is one the pinned script's parser accepts.
    """
    import subprocess

    readme = (Path(__file__).resolve().parents[1] / "docs/ledger/README.md").read_text()
    commands = [c for c in re.findall(r"`([^`\n]*ledger\.py[^`\n]*)`", readme) if c != "tests/test_ledger.py"]
    assert commands, "the README names no ledger.py command"
    bad = [c for c in commands if not c.startswith("agent-cadence run ledger.py")]
    assert not bad, f"not runnable as written: {bad}"
    script = pinned_script("ledger.py")
    for head in sorted({c.split()[3] for c in commands}):
        option = head.startswith("--")
        args = ["--help"] if option else [head, "--help"]
        out = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)
        assert out.returncode == 0, f"ledger.py {head}: {out.stderr}"
        assert not option or head in out.stdout, f"ledger.py has no option {head}"
