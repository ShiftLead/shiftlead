# ledgerboard v4.2 sha256:bf2416254b73c8702921efa3c7bda7772a07057fde353e33794a5557bbb03a67
# SYNCED FILE — canonical copy: ShiftLead/ledgerboard ledgerboard/__init__.py (vendored by agent-cadence as files/scripts/ledgerboard/__init__.py)
# Edit it there and release; an edit made in a consumer's copy is overwritten by the next vendor or sync.
"""The ledger and board formats, defined once (SPEC.md).

A **ledger** (``docs/technical_debt.md``) is a file of ``## TD-NNN: title`` entries, each with a
header block of ``**Name:** value`` fields, a summary table, and an archive beside it — or, from
v2, a directory of one ``TD-NNN.md`` per entry (``docs/ledger/``) that ``load()`` reads as the same text. A **board** is a
set of items for a person: from v3.0 a directory (``docs/user_attention/``) of one file per item, named by its id
(``## <words>``, a header block, a detail block and a Log), a closed item filed under ``archive/<YYYY-MM>/``. A v2
board, one file (``docs/user_attention.md``) of ``- [ ] [kind] YYYY-MM-DD (session …) — text`` lines with its
archive file beside it, is read and never written; ``split_board()`` converts one.

Everything here is a pure function over text: no git, no network, no file system, no roster.
What a caller needs from outside the text is passed in — the cross-repo resolver of
``pickable()``, today's date. Two consumers vendor this package (agent-cadence's scripts, ShiftLead);
neither keeps a second parser of either format.

Sections: the ledger (entries, ``Fields:``, ``Blocked by``, ``Part of``, derived pickable, ``check``); the rank
(cards, keys, the rank file, the pick order); the board
(items, the item record, keys and refs); the ledger as a directory (``load``, ``split``); edits (composing an item, the commit
subject of a write and its parser); the board's item file (v3.0: its id, ``parse_item``, ``item_file``,
``edit_item``, ``item_file_problem``, ``canonical_item_file``); reading a board (v3.0: ``load_board`` of a v3
directory or a v2 board file alike, the ``Board`` every board reader takes, ``board_dir_problems``); line
predicates for diff walkers; ledger entries and their writers
(``canonical``, ``entry_text``, ``edit_entry``, v2.2; the Log, v2.4); the format version.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from dataclasses import replace as _dc_replace
from datetime import date, datetime, timedelta, timezone
from typing import Any, NamedTuple

logger = logging.getLogger("ledgerboard")

# ---------------------------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------------------------

# An entry's id (v4.0): `<PREFIX>-<n>`. Where a field or a file name can hold only an id it is read by this shape, and
# a prefix the ledger does not list is a named fault; prose reads `TD` and the ledger's own prefixes alone.
TD_PREFIX = "TD"  # every ledger reads it, and no `Prefix:` line writes it
PREFIX_SHAPE = r"[A-Z]{2,6}"
ID_SHAPE = rf"{PREFIX_SHAPE}-\d+"
# Words that stand before a number in ordinary text, so no repo takes one (v4.0).
REFUSED_PREFIXES = frozenset(("AES BASE CP CVE CWE EC GMT GPT HTTP IEEE IPV ISO MD PEP PR RFC RSA SHA SSL TLS USB "
                              "UTC UTF").split())
HEADING_RE = re.compile(rf"^## ({PREFIX_SHAPE}-(\d+)):[^\S\n]*(.*)$", re.MULTILINE)
SECTION_RE = re.compile(r"^## ", re.MULTILINE)
ROW_RE = re.compile(rf"^\|\s*({PREFIX_SHAPE}-(\d+))\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|", re.MULTILINE)
FIELD_RE = re.compile(r"^\*\*([A-Za-z][^*:\n]*?):\*\*[ \t]*(.*?)[ \t]*$")  # one line, one field
FIELDS_DECL_RE = re.compile(r"^Fields:[ \t]*(.*?)[ \t]*$", re.MULTILINE)  # the preamble's declaration
CADENCE_FIELDS = ("priority", "type", "added", "status", "blocked by", "location", "part of",
                  "escaped from", "id take", "tracker")  # the spec's own fields
HEADER_NAMES = tuple(k for k in CADENCE_FIELDS if k != "location")  # v2.8: a body section so named is misplaced
MISPLACED_FIELDS = ("title", "log")  # v2.8: never a header field — the heading's title, and the body's Log


def _named(key: str) -> str:
    """The pattern of a line-opening ``**Name:**`` whose name ``field_key()`` reads as ``key``: any case, its words
    parted by any run of spaces, ``-`` and ``_`` (v4.0), on one line. ``key`` is ASCII letters and spaces. A letter's
    cases are those ``lower()`` reads as it, the Kelvin sign among ``k``'s, never ``(?i)``'s wider set (``ı``, ``ſ``)."""
    words = ("".join(f"[{c}{c.upper()}{chr(0x212A) if c == 'k' else ''}]" for c in w) for w in key.split())
    return r"^\*\*" + r"(?:[-_]|[^\S\n])+".join(words) + r"[^\S\n]*:\*\*"


PRIORITY_RE = re.compile(_named("priority") + r"[ \t]*(.*?)[ \t]*$", re.MULTILINE)  # one line only
BLOCKED_RE = re.compile(_named("blocked by") + r"[ \t]*(.*?)[ \t]*$", re.MULTILINE)  # one line only
PART_OF_RE = re.compile(_named("part of") + r"[ \t]*(.*?)[ \t]*$", re.MULTILINE)  # one parent, same ledger (v2.1)
TYPE_RE = re.compile(_named("type") + r"[ \t]*(.*?)[ \t]*$", re.MULTILINE)
STATUS_RE = re.compile(_named("status") + r"[ \t]*(.*?)[ \t]*$", re.MULTILINE)  # read below an untitled header alone
TYPES = ("debt", "feature")  # pick order within a Priority; the first is the default
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)  # the seed template's example entry lives in one
ID_ITEM_RE = re.compile(rf"^{PREFIX_SHAPE}-(\d+)$")
# A repo in an id (v2.4): a name, or `/`-separated components (owner/name, or deeper for a nested
# group), each ASCII [A-Za-z0-9_.-]+, none `.` or `..`, none starting with `-`: no URL, no host, no traversal.
REPO_PART = r"(?!\.\.?(?![A-Za-z0-9_.-]))(?!-)[A-Za-z0-9_.-]+"
REPO = rf"{REPO_PART}(?:/{REPO_PART})*"
REPO_RE = re.compile(REPO)
XREPO_ITEM_RE = re.compile(rf"^({REPO})#({ID_SHAPE})$")
WORD_RE = re.compile(r"[^\s,;]+")
PRIORITIES = ("high", "medium", "low")
EDIT_ERRORS = ("pickable-disagrees", "undeclared-field", "cycle", "legacy-part", "priority", "ask-missing",
               "decision-missing", "gate-repeated", "blocker-superseded", "blocker-dropped",
               "blocker-unknown-status", "answers-unusable", "wrong-prefix",
               "two-person-gates", "gate-person-unknown", "gate-no-sentence", "preamble-line")  # information on a standing ledger, an error in a new edit

# A resolver answers one ``<repo>#TD-NNN`` item: ``(state, why)`` or a mapping carrying at least
# ``state`` and ``why`` (any other keys ride along into the entry's ``cross_repo``). ``state`` is
# ``open | archived | unresolved``; ``why`` says why it is unresolved, else "". From v2.4 an archived
# entry's mapping may carry ``status`` (its Status, read by its first word: Superseded, Dropped, a word
# this reader does not know (outside STATUS_WORDS: the block stays), else closed and done) and
# ``successor`` (a Superseded entry's id after ``by``, bare when in its own repo).
Resolve = Callable[[str], Any]


def _num(tid: str) -> int:
    return int(tid.split("-", 1)[1])


def _prefix_of(tid: str) -> str:
    return tid.split("-", 1)[0]


UNNUMBERED_DIR = "unnumbered"  # a moved ledger's entries with no number yet, one file each (v4.0)
UNNUMBERED_FILE_RE = re.compile(r"(?P<day>\d{4}-\d{2}-\d{2})-(?P<nonce>[0-9a-f]{8})\.md")  # matched whole
# the heading of such a file as load() gives it: the module's own comment below it names the file
UNNUMBERED_RE = re.compile(rf"^## (?P<title>[^\n]*)\n<!-- ledgerboard: (?P<file>{UNNUMBERED_DIR}/"
                           r"(?P<day>\d{4}-\d{2}-\d{2})-(?P<nonce>[0-9a-f]{8})\.md) -->(?=\n|\Z)", re.MULTILINE)


def _numbered_part(text: str) -> str:
    """``text`` up to its first entry with no number yet: such a file's lines are never the preamble's."""
    m = UNNUMBERED_RE.search(text)
    return text[: m.start()] if m else text


def _stand_in(name: str) -> str:
    """The stand-in id of the file ``name``, ``<YYYY-MM-DD>-<8 hex>.md``."""
    m = UNNUMBERED_FILE_RE.fullmatch(name)
    return f"{TD_PREFIX}-{m['day'].replace('-', '')}{int(m['nonce'], 16):010d}"


def _placeheld(text: str) -> tuple[str, dict[str, str]]:
    """(``text`` with each entry with no number yet headed by a stand-in id, {stand-in: its file}), so that the
    readers of entries read it too. A stand-in is 18 digits made from the file's name: no counter gives one, and one
    file has the same stand-in in both states an edit is judged by."""
    files: dict[str, str] = {}

    def held(m: re.Match) -> str:
        stand_in = _stand_in(f"{m['day']}-{m['nonce']}.md")
        files[stand_in] = m["file"]
        return f"## {stand_in}: {m['title']}"
    return UNNUMBERED_RE.sub(held, text), files


def unnumbered_problem(text: str) -> str | None:
    """Why ``text`` is not one entry with no number yet, or None: it opens with its one ``## <title>`` heading, no
    id in it, the only ``## `` line outside its HTML comments, and every comment is closed."""
    head = text.split("\n", 1)[0].rstrip("\r")
    if not head.startswith("## ") or not head[3:].strip() or "<!--" in head:
        return "it must open with a `## <title>` heading"
    if HEADING_RE.match(head):
        return "its heading is its title alone, with no id"
    if text.count("<!--") != len(COMMENT_RE.findall(text)):
        return "an HTML comment is not closed in the file"
    if len(SECTION_RE.findall(COMMENT_RE.sub("", text))) != 1:
        return "it holds a second `## ` heading — a file is one entry"
    return None


def _ledger_preamble(text: str) -> str:
    """The text above a ledger's first entry, HTML comments dropped."""
    text = COMMENT_RE.sub("", _numbered_part(text or ""))
    first = HEADING_RE.search(text)
    return text[: first.start() if first else len(text)]


PREFIX_LINE_RE = re.compile(r"^Prefix:(.*)$", re.MULTILINE)


def _prefix_line(ledger: str) -> tuple[tuple[str, ...], list[str], bool]:
    """(the names a ledger's `Prefix:` line lists, current first; why the line is bad; whether there is one)."""
    lines = PREFIX_LINE_RE.findall(_ledger_preamble(ledger))
    names: list[str] = []
    bad = ["a second `Prefix:` line — a ledger holds one"] if len(lines) > 1 else []
    for n, line in enumerate(lines):
        for word in (w.strip(" \t\r") for w in line.split(",")):
            if not re.fullmatch(PREFIX_SHAPE, word):
                bad.append(f"{word!r} is not a name of two to six capital letters")
            elif word == TD_PREFIX:
                bad.append("`TD` is never written on the line: every ledger reads it")
            elif word in REFUSED_PREFIXES:
                bad.append(f"{word!r} is refused: it stands before a number in ordinary text")
            elif n == 0 and word in names:
                bad.append(f"{word!r} is listed twice")
            elif n == 0:
                names.append(word)
    return tuple(names), bad, bool(lines)


def prefixes(ledger: str) -> tuple[str, ...]:
    """A ledger's prefixes (v4.0, SPEC *An entry's id*), the current one first and ``TD`` last; ``("TD",)`` for a
    ledger with no ``Prefix:`` line. ``ledger`` is ``load()``'s ledger text, or its ``README.md``. A name the line
    holds that is no prefix is left out: ``check()`` names it."""
    return _prefix_line(ledger)[0] + (TD_PREFIX,)


_NAMES: ContextVar[frozenset[str]] = ContextVar("ledgerboard_prefixes", default=frozenset())


@contextmanager
def prefixed(names: Iterable[str]):
    """Inside it, prose reads a bare id with any of ``names`` as well as ``TD`` (v4.0, SPEC *An entry's id*): a
    board's ``Context``, a title's labels. A caller that holds the ledger passes ``prefixes(ledger)``; one that reads
    a board or an archive alone passes what it read from the ledger. Scopes add up."""
    token = _NAMES.set(_NAMES.get() | frozenset(names))
    try:
        yield
    finally:
        _NAMES.reset(token)


def _bare_id() -> str:
    """The pattern of a bare id in prose: ``TD-n``, read as before, or one of the scope's names, never as the tail of
    a longer capital word."""
    names = sorted(_NAMES.get() - {TD_PREFIX}, key=lambda x: (-len(x), x))
    own = rf"|(?<![A-Z])(?:{'|'.join(map(re.escape, names))})" if names else ""
    return rf"(?:{TD_PREFIX}{own})-\d+"


def _spelled_names(texts: Iterable[str]) -> set[str]:
    """The prefixes the given entry texts are spelled with, by their headings alone: a ``Blocked by`` or a
    ``Part of`` may name one the ledger never had."""
    return {_prefix_of(e["id"]) for text in texts for e in entries(str(text or ""))}


def _tree_scoped(fn):
    """``fn`` run with the prefixes of every ledger among its tree arguments (each a path to text mapping)."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        names: set[str] = set()
        for a in (*args[:2], *kwargs.values()):
            if isinstance(a, Mapping):
                names.update(prefixes(a.get(f"docs/ledger/{LEDGER_README}") or a.get(LEDGER_V1_PATH) or ""))
        with prefixed(names):
            return fn(*args, **kwargs)
    return run


def _given_names(entries_by_id: object) -> set[str]:
    """The prefixes of a caller's ``{id: text}``: its keys' and its texts'; what was read before a mapping raises."""
    out: set[str] = set()
    try:
        for k, v in entries_by_id.items():
            if isinstance(k, str) and ID_ITEM_RE.match(k):
                out.add(_prefix_of(k))
            if isinstance(v, str):
                out |= _spelled_names([v])
    except Exception:  # noqa: BLE001 — the function's own reading says what is wrong with the mapping
        pass
    return out


def _entries_scoped(fn):
    """``fn(item, entries, …)`` run with the prefixes its ``{id: text}`` mapping is spelled with."""
    @functools.wraps(fn)
    def run(item, entries, *args, **kwargs):
        with prefixed(_given_names(entries)):
            return fn(item, entries, *args, **kwargs)
    return run


def heading_nums(text: str | None) -> set[int]:
    """The entry numbers with a ``## TD-NNN:`` heading in a ledger or archive (comments dropped)."""
    return {int(m.group(2)) for m in HEADING_RE.finditer(COMMENT_RE.sub("", text or ""))}


def field_key(name: str) -> str:
    """``Blocked by`` / ``blocked-by`` / ``BLOCKED_BY`` all read as ``blocked by``."""
    return re.sub(r"[-_\s]+", " ", name.strip()).lower()


def first_word(value: str | None) -> str:
    """A field's value: its first word, lower-cased; the rest of the line is a free comment."""
    m = WORD_RE.search(value or "")
    return m.group(0).strip("*_`").rstrip(".:").lower() if m else ""  # `**Decided` reads as decided


def _status_word(status: str | None) -> str:
    """An archived Status's word as written, for a flag (v2.4, TD-039): ``first_word()``'s strips without its
    lower-casing, or the first run itself when they leave nothing (``** Xyzzy`` names ``**``); ``""`` only
    for a Status with no first run, which reads as closed and done."""
    m = WORD_RE.search(status or "")
    if not m:
        return ""
    return m.group(0).strip("*_`").rstrip(".:") or m.group(0)


def _status_read(status: str) -> str:
    """How an archived entry's Status reads: ``superseded``, ``dropped``, ``unknown-status`` or ``resolved``
    (``_archived_status()`` says what each is)."""
    word = first_word(status)
    if word in ("superseded", "dropped"):
        return word
    return "resolved" if _status_word(status) == "" or word in STATUS_WORDS else "unknown-status"


def _holding_status(values: Sequence[str]) -> str:
    """Of several Status values under a heading with no title (v4.0), the one that holds what waits on the entry: the
    first Dropped, else the first unknown word, else the first Superseded, else the first that says something."""
    said = [v for v in values if v.strip()]  # v4.0: whitespace alone, a no-break space among it, says nothing
    rank = ("dropped", "unknown-status", "superseded", "resolved")
    return min(said, key=lambda v: rank.index(_status_read(v)), default="")  # min() keeps the first of equals


def _header_values(body: str) -> dict[str, list[str]]:
    """The header block's fields, each with every value a line of it gives, in order."""
    values: dict[str, list[str]] = {}
    started = False
    for line in body.split("\n"):
        if not line.strip():
            if started:
                break
            continue
        started = True
        m = FIELD_RE.match(line)
        if m:
            values.setdefault(field_key(m.group(1)), []).append(m.group(2))
    return values


def header_block(body: str) -> dict[str, str]:
    """Every ``**Name:** value`` line of the header block: after the heading's blank lines, up to the next blank line.
    Of a repeated field's lines (v4.0), one that says nothing (``_says()``) is passed over for one that says something: ``Blocked by`` is
    every such line's value, each different one once, so no line's blocker is lost, and any other field the first's."""
    fields = {}
    for key, values in _header_values(body).items():
        said = [v for v in values if _says(key, v)]
        if key == "blocked by" and len(said) > 1:
            fields[key] = ", ".join(dict.fromkeys(v.strip(" \t\r") for v in said))
        else:
            fields[key] = (said or values)[0]
    return fields


def _repeated(body: str, titled: bool) -> list[str]:
    """The names an entry's header block gives on more than one line (v4.0). Under a heading with no title a first
    paragraph with no field in it is passed over, as ``_untitled_header()`` passes it."""
    values = _header_values(body)
    if not values and not titled:
        values = _header_values(_below_paragraphs(body, 1))
    return [k for k, vs in values.items() if len(vs) > 1]


def _below_paragraphs(body: str, n: int) -> str:
    """The text below an entry body's first ``n`` paragraphs."""
    lines, i = body.split("\n"), 0
    for _ in range(n):
        while i < len(lines) and not lines[i].strip():
            i += 1
        while i < len(lines) and lines[i].strip():
            i += 1
    return "\n".join(lines[i:])


def _untitled_header(body: str) -> tuple[dict[str, str], list[str], int]:
    """``(fields, below, n)`` of an entry whose heading has no title (v4.0, SPEC *The header block*): ``fields`` its
    header block's, ``below`` the names read from under that block, which are flagged, ``n`` how many paragraphs were
    read or passed over. A first paragraph with no field in it (a title written below its heading) is passed over. A first paragraph of one field line alone is read with the
    paragraph after it, where that one names a field of ``ENTRY_ORDER`` or ``HEADER_NAMES``. Of several lines of one
    name, no hold is lost to another line: ``Blocked by`` is the items of every such line of the body, ``Status`` is
    ``_holding_status()``'s, and any other is the first that says something."""
    paras: list[list[str]] = [[]]
    for line in body.split("\n"):
        if line.strip():
            paras[-1].append(line)
        elif paras[-1]:
            paras.append([])
            if len(paras) > 2:
                break
    read = [[(field_key(m.group(1)), m.group(2).strip(" \t\r")) for m in map(FIELD_RE.match, p) if m] for p in paras]
    first, second = read[0], read[1] if len(read) > 1 else []
    n = 1
    if not first:
        first, second, n = second, [], 2
    elif len(paras[0]) > 1 or not any(k in HEADER_NAMES or k in map(field_key, ENTRY_ORDER) for k, _ in second):
        second = []
    else:
        n = 2
    values: dict[str, list[str]] = {}
    for key, value in first + second:
        values.setdefault(key, []).append(value)
    fields = {k: _holding_status(vs) if k == "status" else next((v for v in vs if _says(k, v)), vs[0])
              for k, vs in values.items()}
    below = list(dict.fromkeys(k for k, _ in second))
    if "blocked by" in fields:
        fields["blocked by"] = _below_header(body, "blocked by", BLOCKED_RE) or ""
        if "blocked by" not in below and len(BLOCKED_RE.findall(body)) > sum(k == "blocked by" for k, _ in first):
            below.append("blocked by")
    return fields, below, n


def declared(text: str) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """The preamble's ``Fields:`` vocabularies ({key: values}) and flags for what it cannot read."""
    text = COMMENT_RE.sub("", _numbered_part(text))
    first = HEADING_RE.search(text)
    pre = text[: first.start() if first else len(text)]
    vocab: dict[str, tuple[str, ...]] = {}
    flags = []
    for m in FIELDS_DECL_RE.finditer(pre):
        line = m.group(1).replace("`", "").split(" — ", 1)[0]
        for part in (p.strip() for p in line.split(";")):
            if not part:
                continue
            name, eq, vals = part.partition("=")
            key = field_key(name)
            values = tuple(v for v in (first_word(x) for x in vals.split("|")) if v)
            if not eq or not key or not values:
                flags.append(f"⚠ Fields: cannot read {part!r} — write Name = value | value")
            elif key in CADENCE_FIELDS:
                flags.append(f"⚠ Fields: {key!r} is the cadence's own field (cadence.md §2.12) — "
                             "its vocabulary is not redeclared; ignored")
            else:
                vocab[key] = values
    return vocab, flags


def declarations(text: str) -> list[str]:
    """The raw ``Fields:`` lines of the preamble, in order — what ``check`` compares across an edit."""
    text = COMMENT_RE.sub("", _numbered_part(text))
    first = HEADING_RE.search(text)
    return FIELDS_DECL_RE.findall(text[: first.start() if first else len(text)])


def _says(key: str, value: str) -> bool:
    """A line of this field says something (v4.0, SPEC *The ledger*). For a field one line of which is read, a value of
    whitespace alone, a no-break space among it, says nothing; of ``Blocked by`` it is an item that holds the entry."""
    one_line = key in ("priority", "type", "part of", "status")
    return bool(value.strip() if one_line else value.strip(" \t\r"))  # a CRLF file's line ending is no value


def _below_header(text: str, key: str, rx: re.Pattern) -> str | None:
    """The value of a field in ``text``, what is below the header block, or None for no such line (v4.0, SPEC *The
    ledger*). A line that says nothing (``_says()``) is read only where none says something. Of several that say something, ``Blocked by``
    is all their values, each different one once, so no line's blocker is lost to another's; ``Status``, read so under
    a heading with no title alone, is ``_holding_status()``'s; any other field is the first line in the format's own
    spelling, else the first."""
    found = list(rx.finditer(text))
    said = [m for m in found if _says(key, m.group(1))]
    if not said:
        return found[0].group(1) if found else None
    if key == "blocked by" and len(said) > 1:
        return ", ".join(dict.fromkeys(m.group(1).strip(" \t\r") for m in said))
    if key == "status":
        return _holding_status([m.group(1).strip(" \t\r") for m in said])
    return next((m for m in said if m.group(0).startswith(f"**{key.capitalize()}:**")), said[0]).group(1)


class _Run:
    """What one run (``one_run()``) has read: each text's entries, and each state ``check()`` has judged."""

    def __init__(self) -> None:
        self.parsed: dict[str, list[dict]] = {}
        self.judged: dict[tuple, tuple[Resolve | None, list[dict]]] = {}


_RUN: ContextVar[_Run | None] = ContextVar("ledgerboard_run", default=None)


@contextmanager
def one_run():
    """One run (SPEC *A run*): one command, or in a long-running process one write. Inside it ``entries()`` parses
    each different text once, and ``check()`` judges once each state it is given: the same ``ledger``, ``archive``,
    ``old``, ``rank_text``, ``today`` and ``resolve`` (the same object, which must answer one item the same way
    throughout the run). What is kept is dropped when the outermost run ends; a run opened inside one is that one.
    ``check()`` and ``gate()`` each run in one of their own, so a caller opens one only to share their work."""
    if _RUN.get() is not None:
        yield
        return
    token = _RUN.set(_Run())
    try:
        yield
    finally:
        _RUN.reset(token)


def entries(text: str) -> list[dict]:
    """The ledger's entry bodies, in file order: id, title, priority, blocked (raw or None), fields.

    HTML comments are dropped first: the seed ledger's entry template is a commented-out
    `## TD-001: …` that is not an entry. Priority, Type, Blocked by and Part of come from the
    header block; where it lacks one or leaves it blank, one written further down the body, its name in any spelling
    the header takes (v4.0), is still read (the safe direction) and flagged. Where one of several header Blocked by lines
    is blank, the lines below are read with the header's (v4.0). Under a heading with no title a Status is
    read so too, and ``_untitled_header()`` reads the header (v4.0). ``repeated`` names the fields the header block
    gives on more than one line (v4.0).

    Inside a run (``one_run()``) a text is parsed once; each call's records are the caller's own to change."""
    run = _RUN.get()
    if run is None:
        return _parse_entries(text)
    found = run.parsed.get(text)
    if found is None:
        found = run.parsed[text] = _parse_entries(text)
    return [dict(e, fields=dict(e["fields"]), below=list(e["below"]), repeated=list(e["repeated"])) for e in found]


def _parse_entries(text: str) -> list[dict]:
    """``entries()``, read from the text."""
    text = COMMENT_RE.sub("", text)
    out = []
    for m in HEADING_RE.finditer(text):
        nxt = SECTION_RE.search(text, m.end())  # a body ends at the next `## ` heading of any kind
        body = text[m.end(): nxt.start() if nxt else len(text)]
        title = m.group(3).strip()
        fields, below, n = (header_block(body), [], 1) if title else _untitled_header(body)
        rest = _below_paragraphs(body, n)
        for key, rx in (("priority", PRIORITY_RE), ("type", TYPE_RE), ("blocked by", BLOCKED_RE),
                        ("part of", PART_OF_RE), ("status", STATUS_RE)):
            # v4.0: a header line left blank hides no line below it that says something
            if not _says(key, fields.get(key) or "") and (key != "status" or not title):
                value = _below_header(rest, key, rx)
                # v4.0: a blank line below lifts nothing (TD-324, TD-340, TD-369): it is a misplaced section, and the
                # entry stays editable
                if value is not None and _says(key, value):
                    fields[key] = value
                    if key not in below:
                        below.append(key)
            elif key == "blocked by" and title and not all(v.strip(" \t\r") for v in _header_values(body)[key]):
                # v4.0: a header with a blank Blocked by line has not said all: the lines below hold the entry too
                if (_below_header(rest, key, rx) or "").strip(" \t\r"):
                    fields[key] = _below_header(body, key, rx) or ""
                    below.append(key)
        prio = first_word(fields.get("priority")) or None
        type_raw = fields.get("type") or None
        blocked = fields.get("blocked by") or None  # an empty field (the template's line left blank) blocks nothing
        out.append({"id": m.group(1), "title": title,
                    "priority": prio.capitalize() if prio else None,
                    "type_raw": (type_raw.split() or [None])[0] if type_raw else None,  # a value of only \r or NBSP is no Type
                    "blocked_raw": blocked, "part_of_raw": fields.get("part of") or None,
                    "fields": fields, "below": below, "repeated": _repeated(body, bool(title))})
    return out


_entries = entries  # for a function whose parameter is named entries (decide_lift's, as SPEC names it)


def rows(text: str) -> list[dict]:
    """The summary table's rows, in order: {id, title, priority} (comments dropped)."""
    return [{"id": m.group(1), "title": m.group(3), "priority": m.group(4)}
            for m in ROW_RE.finditer(COMMENT_RE.sub("", text))]


def parse_blocked(raw: str) -> tuple[list[str], list[str], list[str]]:
    """(entry ids — ``TD-NNN`` or ``<repo>#TD-NNN`` — decision holders, every other item) of one
    Blocked by value: ``parse_gates()`` seen as three lists. The third holds what is neither an id nor
    a decision: an ``until`` or ``event`` gate (v2.4) as the writers write it, and a retired or
    unreadable item as written —
    so a caller that reads the three as before keeps every block. A retired ``decision (designer)``
    is a decision holder; the old decision form ``decision (<who>) <text>`` (v3.0) names no holder, and its
    comma-split pieces are unreadable items, in the third list."""
    g = parse_gates(raw)
    who = g["decisions"] + [r["holder"] for r in g["retired"] if r["kind"] != "gate"]
    rest = [f"until {d}" for d in g["until"]] + [f"event ({n})" for n in g["events"]] + \
        [r["item"] for r in g["retired"] if r["kind"] == "gate"] + g["bad"]
    return g["ids"], who, rest


# The gates of `Blocked by` (v2.4, SPEC *The ledger*): after the ids, `decision (<person>)`,
# `until YYYY-MM-DD` and `event (<name>)`. The words are read in any case and written lower.
GATE_DECISION_RE = re.compile(r"^decision[ \t]*\((?P<who>[^()]*)\)\Z", re.IGNORECASE)  # a whole item (v3.0)
GATE_STEP_RE = re.compile(r"^step[ \t]*\((?P<who>[^()]*)\)\Z", re.IGNORECASE)  # v4.0, a moved ledger's
# The old decision form's head (v2's GATE_DECISION_RE, a prefix): what _old_form_item() finds (v3.0).
OLD_FORM_HEAD_RE = re.compile(r"^decision[ \t]*\((?P<who>[^()]*)\)", re.IGNORECASE)
GATE_UNTIL_RE = re.compile(r"^until[ \t]+(?P<date>\S+)$", re.IGNORECASE)
GATE_EVENT_RE = re.compile(r"^event[ \t]*\((?P<name>[^()]*)\)$", re.IGNORECASE)
EVENT_NAME_RE = re.compile(r"[a-z0-9-]+")
GATE_ITEM_SEP_RE = re.compile(r"[ \t]*,[ \t]*")
RETIRED_ROLES = ("designer",)  # a role in `decision (…)`, reserved by name (SPEC *Retired words*)
# The retired words (SPEC *Retired words*): each with what replaces it. The list grows only.
RETIRED_FIELDS = {"waits": "a gate in Blocked by — until YYYY-MM-DD or event (<name>)",
                  "taken by": "Id take, the counter take's nonce",
                  "resolved": "the **Resolved:** body line of an archived entry",
                  "location": "the **Location:** body section"}  # a header Location (v2.7)
# A retired error's cure on an open entry (v3.0, SPEC *Retired words*), by field; the old decision form's last.
RETIRED_CURES = {"waits": "remove it with set (an empty value)", "taken by": "remove it with set (an empty value)",
                 "location": "move its value with edit --section Location, then remove it with set",
                 "resolved": "move its value with edit --section Resolved, then remove it with set",
                 "old-form": "write its text with edit --section Ask, then rewrite it decision (<person>) with set"}
RETIRED_GATES = {"hold": "decision (<person>), with an **Ask:**"}


def parse_gates(raw: str | None, moved: bool = False) -> dict:
    """One Blocked by value read (v2.4, SPEC *The ledger*): ``{ids, decisions, until, events, retired,
    bad}``, each in the order written.

    - ``ids``: ``TD-n`` and ``<repo>#TD-n`` items; ``decisions``: each ``decision (<person>)``'s person;
      ``until``: each ``until YYYY-MM-DD``'s date (a real day); ``events``: each ``event (<name>)``'s name,
      ``[a-z0-9-]+``. The words ``decision``, ``until`` and ``event`` are read in any case.
    - ``retired``: ``[{item, replace, kind, holder}]``, each retired item with what replaces it: ``kind``
      ``role`` (a role in ``decision (…)``, its ``holder``) or ``gate`` (``hold``; ``holder`` None).
    - With ``moved`` (a ledger that declares ``Ledgerboard: 4``, SPEC *A moved ledger*), ``steps`` too: each
      ``step (<person>)``'s person. Without it there is no ``steps`` key and the item is ``bad``.
    - ``bad``: every other item, as written. An empty item between commas is skipped. The old decision form
      ``decision (<who>) <text>`` (v3.0) is read as no decision: each of its comma-split pieces is here.
    A retired or unreadable item keeps the block; ``pickable()`` reads the rest."""
    out: dict = {"ids": [], "decisions": [], "until": [], "events": [], "retired": [], "bad": []}
    if moved:
        out["steps"] = []
    rest = (raw or "").strip(" \t\r")  # a CRLF file's line ending is no part of the value
    while rest:
        m = GATE_ITEM_SEP_RE.search(rest)
        item, after = (rest[: m.start()], rest[m.end():]) if m else (rest, "")
        d = GATE_DECISION_RE.match(item)
        rest = after
        if not item:
            continue
        u, e = GATE_UNTIL_RE.match(item), GATE_EVENT_RE.match(item)
        step = GATE_STEP_RE.match(item) if moved else None
        if step and is_person(step.group("who")):
            out["steps"].append(step.group("who"))
        elif ID_ITEM_RE.match(item) or XREPO_ITEM_RE.match(item):
            out["ids"].append(item)  # a `<repo>#TD-NNN` item is resolved by pickable()'s resolver, not here
        elif d and d.group("who").lower() in RETIRED_ROLES:
            out["retired"].append({"item": item, "kind": "role", "holder": d.group("who"),
                                   "replace": f"decision (<person>): {d.group('who')} is a role, reserved by name"})
        elif d and is_person(d.group("who")):
            out["decisions"].append(d.group("who"))
        elif u and _real_day(u.group("date")):
            out["until"].append(u.group("date"))
        elif e and EVENT_NAME_RE.fullmatch(e.group("name")):
            out["events"].append(e.group("name"))
        elif item.lower() in RETIRED_GATES:
            out["retired"].append({"item": item, "replace": RETIRED_GATES[item.lower()], "kind": "gate", "holder": None})
        else:
            out["bad"].append(item)
    return out


def _old_form_item(value: str | None) -> str | None:
    """The old decision form's item in a Blocked by value (v3.0, SPEC *Retired words*), or None: the value split
    at commas as ``parse_gates()`` splits it, the first piece ``OLD_FORM_HEAD_RE`` matches with non-blank text
    after the match opens it, and it runs from that piece's start to the value's end, commas and all."""
    rest = (value or "").strip(" \t\r")
    while rest:
        m = GATE_ITEM_SEP_RE.search(rest)
        item, after = (rest[: m.start()], rest[m.end():]) if m else (rest, "")
        d = OLD_FORM_HEAD_RE.match(item)
        if d and item[d.end():].strip(" \t"):
            return rest
        rest = after
    return None


def _names_decision(value: str | None) -> bool:
    """A Blocked by value names a decision (v3.1, SPEC *The ledger*, ``decision-missing``): a readable
    ``decision (<person>)``, a retired item (``hold``, a role in ``decision (…)``), or an item in the old decision
    form — each of the last two has its own flag, whose cure writes a ``decision (<person>)``. An ``until``, an
    ``event`` and any other unreadable item are not one."""
    g = parse_gates(value)
    return bool(g["decisions"] or g["retired"]) or _old_form_item(value) is not None


def _real_day(text: str | None) -> bool:
    """``text`` is ``YYYY-MM-DD`` and a calendar day (``2026-02-30`` is not)."""
    try:
        return bool(text) and bool(ISO_DAY_RE.fullmatch(text)) and date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def gate_items(g: Mapping) -> list[str]:
    """The gates of a ``parse_gates()`` result, each as the writers write it, in the canonical order:
    decisions, then steps (v4.0), then ``until``, then events (each group in the order written)."""
    return ([f"decision ({w})" for w in g["decisions"]] + [f"step ({w})" for w in g.get("steps", ())]
            + [f"until {d}" for d in g["until"]]
            + [f"event ({n})" for n in g["events"]])


def gate_repeats(g: Mapping) -> list[str]:
    """What a ``parse_gates()`` result names more than the grammar allows: a second decision for one
    person (compared case-insensitively), a second ``until``, an event name twice."""
    out: list[str] = []
    seen: set[str] = set()
    for key, shown in ([(f"decision {w.lower()}", f"decision ({w})") for w in g["decisions"]]
                       + [(f"step {w.lower()}", f"step ({w})") for w in g.get("steps", ())]
                       + [(f"event {n}", f"event ({n})") for n in g["events"]]):
        if key in seen and shown not in out:
            out.append(shown)
        seen.add(key)
    if len(g["until"]) > 1:
        out.append(f"until (written {len(g['until'])} times)")
    return out


def _written_blocked(value: str) -> str:
    """A Blocked by value as a writer writes it (v2.4, SPEC *The ledger*): its ids in the order written,
    then its gates in the canonical order (``gate_items()``); a value holding an item the grammar does
    not read (the old decision form among them, v3.0) is written as given, for ``check()`` to flag."""
    g = parse_gates(value, moved=True)  # a step on a ledger below 4 is refused by check() all the same
    if g["bad"] or g["retired"]:
        return value
    return ", ".join(g["ids"] + gate_items(g))


def ref_key(ref: str) -> str:
    """A ref as compared (v2.4): ``<repo>#TD-n`` with its repo lowercased, any other ref as written.
    Only the comparison folds case; the text, and an item's key, keep the repo as written."""
    repo, _, rest = ref.rpartition("#")
    return f"{repo.lower()}#{rest}" if ID_ITEM_RE.match(rest) and REPO_RE.fullmatch(repo) else ref


ORIGIN_SCP_RE = re.compile(r"^(?:[^@/:\s]+@)?(?P<host>[A-Za-z0-9][A-Za-z0-9.-]*):(?P<path>[^/\s][^\s]*)$")
ORIGIN_URL_RE = re.compile(r"^(?:ssh|https)://(?:[^@/\s]*@)?(?P<host>[A-Za-z0-9][A-Za-z0-9.-]*)(?::\d+)?"
                           r"/(?P<path>[^\s]*)$", re.IGNORECASE)


def origin_key(url: str) -> str | None:
    """A repo's pick key from its origin URL (v2.4): ``<host>/<path>``, lowercased, every path
    component kept, a trailing ``/`` and ``.git`` stripped, userinfo and port dropped (a key never
    holds a credential). It reads ssh (``git@host:path``, ``ssh://user@host:port/path``) and https
    (``https://user:token@host:port/path``). None for anything else — ``file://``, a plain local
    path, another scheme — and for a path that is not the ``<repo>`` grammar: such a repo has no origin."""
    url = str(url or "").strip()
    m = ORIGIN_URL_RE.match(url) if "://" in url else ORIGIN_SCP_RE.match(url)
    if not m:
        return None
    path = m.group("path").lower().rstrip("/")
    path = path[:-4] if path.endswith(".git") else path
    path = path.rstrip("/")
    if not path or not re.fullmatch(REPO, path):
        return None
    return f"{m.group('host').lower()}/{path}"


def origin_path(url: str) -> str | None:
    """The repo an id names from its origin (v2.4): ``origin_key``'s path part (``owner/name``, or
    deeper for a nested group), lowercased; None when the origin is not readable."""
    key = origin_key(url)
    return key.split("/", 1)[1] if key else None


def parse_part_of(raw: str | None) -> tuple[str | None, str | None]:
    """(the parent's id, what cannot be read) of one Part of value (v2.1). The parent is the
    value's first item, a ``TD-NNN`` in the same ledger; the rest of the line is a free comment,
    except a second id after a comma, which names a second parent. Another repo's entry
    (``<repo>#TD-NNN``) is never a parent: a parent's pickable needs every entry naming it."""
    first, _, rest = (raw or "").strip().partition(",")
    item = first.split()[0].rstrip(".;:") if first.split() else ""
    if not item:
        return None, None
    if XREPO_ITEM_RE.match(item):
        return None, f"names {item}, another repo's entry — a parent is in the same ledger"
    if not ID_ITEM_RE.match(item):
        return None, f"cannot read {item!r} — write TD-NNN"
    second = rest.strip().split()[0].rstrip(".;:") if rest.strip() else ""
    if ID_ITEM_RE.match(second) or XREPO_ITEM_RE.match(second):
        return None, f"names a second parent ({second}) — an entry is part of one"
    return item, None


def _parents(live: list[dict], names: Sequence[str] | None = None
             ) -> tuple[dict[str, str], dict[str, tuple[str | None, str | None]]]:
    """({part: its open parent's id as the ledger spells it}, {id: parse_part_of() of its line}) of the
    live entries; a parent matches by number, as a blocker does (``TD-7`` is ``TD-007``)."""
    num: dict[int, str] = {}
    for e in live:
        num.setdefault(_num(e["id"]), e["id"])
    parent_of, part_of = {}, {}
    for e in live:
        if e.get("part_of_raw"):
            part_of[e["id"]] = parse_part_of(e["part_of_raw"])
            par = part_of[e["id"]][0]
            if par and _num(par) in num and (names is None or _prefix_of(par) in names):
                parent_of.setdefault(e["id"], num[_num(par)])
    return parent_of, part_of


def _descendants(tid: str, parts: Mapping[str, list[str]]) -> list[str]:
    """Every open part of ``tid``, and their parts, breadth first; a cycle ends the walk."""
    out, seen, todo = [], {tid}, list(parts.get(tid, ()))
    while todo:
        t = todo.pop(0)
        if t not in seen:
            seen.add(t)
            out.append(t)
            todo.extend(parts.get(t, ()))
    return out


def _legacy_parts(ids: Iterable[str], tid: str, parts: Mapping[str, list[str]], names: Sequence[str]) -> list[str]:
    """The ids of ``tid``'s ``Blocked by`` that name an open part of it, or a part's part, matched by number; one
    with a prefix outside ``names`` (the ledger's) names nothing."""
    below = {_num(d) for d in _descendants(tid, parts)}
    return [b for b in ids if "#" not in b and _num(b) in below and _prefix_of(b) in names]


def _legacy_edges(ledger: str) -> set[tuple[int, int]]:
    """Each legacy edge of ``ledger`` as (the parent's number, its blocking part's number)."""
    live = entries(ledger)
    names = prefixes(ledger)
    parts: dict[str, list[str]] = {}
    for c, par in _parents(live, names)[0].items():
        parts.setdefault(par, []).append(c)
    return {(_num(e["id"]), _num(b)) for e in live
            for b in _legacy_parts(parse_gates(e["blocked_raw"] or "")["ids"], e["id"], parts, names)}


def _waits_on(live: list[dict], parent_of: dict[str, str], names: Sequence[str]) -> dict[str, set[str]]:
    """The live entries' waits-on edges (v2.1): X → Y when X is Blocked by Y, P → C when C is
    Part of P (a parent waits on its parts); local ids only, matched by number, with a prefix in ``names``."""
    num = {}
    for e in live:
        num.setdefault(_num(e["id"]), e["id"])
    out: dict[str, set[str]] = {e["id"]: set() for e in live}
    for e in live:
        for b in parse_blocked(e["blocked_raw"] or "")[0]:
            if "#" not in b and _num(b) in num and _prefix_of(b) in names:
                out[e["id"]].add(num[_num(b)])
    for c, p in parent_of.items():
        out.setdefault(p, set()).add(c)
    return out


def _on_cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    """The strongly connected groups of ``edges`` that hold a cycle (two or more members, or one
    that waits on itself), each in its members' order of ``edges``; Tarjan's, iterative."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    found = []
    for root in edges:
        if root in index:
            continue
        work = [(root, iter(sorted(edges[root], key=_num)))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            w = next(it, None)
            if w is not None:
                if w not in index:
                    index[w] = low[w] = len(index)
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(edges.get(w, ()), key=_num))))
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                group = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    group.append(w)
                    if w == v:
                        break
                if len(group) > 1 or v in edges.get(v, ()):
                    pos = {t: i for i, t in enumerate(edges)}
                    found.append(sorted(group, key=pos.__getitem__))
    return found


def _resolved(item: str, resolve: Resolve | None) -> dict:
    """One cross-repo item as a record: the resolver's answer, or unresolved when there is none."""
    if resolve is None:
        return {"item": item, "state": "unresolved", "why": "no resolver for another repo's entries"}
    got = resolve(item)
    if isinstance(got, Mapping):
        out = {"item": item, **got}
    elif isinstance(got, (tuple, list)) and len(got) == 2:
        out = {"item": item, "state": got[0], "why": got[1]}
    else:
        return {"item": item, "state": "unresolved", "why": f"the resolver returned {got!r}"}
    out["why"] = out.get("why") or ""
    tid = item.rpartition("#")[2]
    theirs = out.get("prefixes")  # v4.0: the other repo's, where the resolver gives them
    if theirs and _prefix_of(tid) not in (*theirs, TD_PREFIX):
        out.update(state="unresolved", why=f"{_prefix_of(tid)} is no prefix of that repo, which has "
                                           f"{', '.join(dict.fromkeys((*theirs, TD_PREFIX)))}")
    if out.get("state") not in ("open", "archived", "unresolved"):
        out.update(state="unresolved", why=out["why"] or f"the resolver said {out.get('state')!r}")
    return out


def _archived_status(archive: str) -> dict[int, dict]:
    """Each archived entry's Status read (v2.4, SPEC *Superseded and dropped*), by number: ``{id, word,
    successor, status_word}`` — ``word`` ``superseded`` (``successor`` the id after its ``by``, or None),
    ``dropped``, ``unknown-status`` for a first word outside ``STATUS_WORDS`` (the block stays, TD-039), or
    ``resolved`` for any other Status (``Resolved``, ``Done``, ``Built``, ``Open``, no first run at all):
    closed and done. ``status_word`` is ``_status_word()`` of the Status, which a flag names."""
    out: dict[int, dict] = {}
    for e in entries(archive):
        status = e["fields"].get("status") or ""
        word = first_word(status)
        by = re.search(rf"\bby[ \t]+({LOG_ID})(?![\w#/-]|\.\w)", status, re.IGNORECASE) if word == "superseded" else None
        out.setdefault(_num(e["id"]), {"id": e["id"], "word": _status_read(status),
                                       "successor": by.group(1) if by else None, "status_word": _status_word(status)})
    return out


def _chain(start: str, live_nums: set[int], gone: Mapping[int, dict],
           resolve: Resolve | None) -> tuple[list[str], str, str]:
    """Where a blocker's requirement lives now (v2.4): ``start`` followed through each Superseded entry to its
    successor. ``(path, state, word)``: ``path`` the ids walked, ``start`` first and the end last; ``state``
    the end's — ``open``, ``resolved``, ``dropped``, ``unknown-status`` (archived with a Status word outside
    ``STATUS_WORDS``, locally or through the resolver: TD-039), ``unknown`` (no such entry), ``unresolved``
    (another repo's the resolver cannot answer, or a Superseded with no successor) or ``cycle``; ``word`` the
    end's Status word as written (``_status_word()``) when it is ``unknown-status``, else ``""``. A successor
    written bare in another repo's entry is that repo's."""
    path, seen = [], set()
    cur = start
    while True:
        key = ref_key(cur) if "#" in cur else f"#{_num(cur)}"
        if key in seen:
            return path + [cur], "cycle", ""
        seen.add(key)
        path.append(cur)
        if "#" in cur:
            x = _resolved(cur, resolve)
            if x["state"] != "archived":
                return path, x["state"], ""
            if x.get("status") is not None and not isinstance(x["status"], str):
                return path, "unresolved", ""  # a Status the resolver cannot have read: hold
            status, nxt = x.get("status") or "", x.get("successor")
            word, written = first_word(status), _status_word(status)
            if written == "":
                return path, "resolved", ""  # no first run (or no status given): closed and done, as before
            if word not in STATUS_WORDS:
                return path, "unknown-status", written
            if word == "dropped":
                return path, "dropped", ""
            if word != "superseded":
                return path, "resolved", ""
            if not isinstance(nxt, str) or not (ID_ITEM_RE.match(nxt) or XREPO_ITEM_RE.match(nxt)):
                return path, "unresolved", ""
            cur = nxt if "#" in nxt else f"{cur.rpartition('#')[0]}#{nxt}"
            continue
        n = _num(cur)
        if n in live_nums:
            return path, "open", ""
        st = gone.get(n)
        if st is None:
            return path, "unknown", ""
        if st["word"] != "superseded":
            return path, st["word"], st.get("status_word", "") if st["word"] == "unknown-status" else ""
        if st["successor"] is None:
            return path, "unresolved", ""
        cur = st["successor"]


class _Flags(list):
    """The flags as the sentences every mode prints (a list of str), with a record beside each
    for ``check``: level (error for ⚠, info for ℹ), entry id, field, kind."""

    def __init__(self) -> None:
        super().__init__()
        self.recs: list[dict] = []

    def add(self, text: str, tid: str | None, field: str, kind: str) -> None:
        self.append(text)
        self.recs.append({"level": "error" if text.startswith("⚠") else "info", "id": tid,
                          "field": field, "kind": kind, "text": text})


def pickable(ledger: str, archive: str, resolve: Resolve | None = None, undeclared: bool = False,
             rank_text: str | None = None, repo: str = "", *, today: date | str) -> dict:
    """Every live entry in pick order, with its derived pickable, open blockers and raw fields; plus flags.

    **Pickable is derived, never written:** an entry is pickable when it has no Blocked by field,
    or every entry it names is archived in a way that releases it (SPEC *Superseded and dropped*: not
    Dropped, not a Status word this reader does not know, not superseded by a chain that does not end
    Resolved) and it has no ``decision``, no ``event``, no ``until`` after ``today`` (v2.4) and, in a ledger at 4,
    no ``step`` (v4.0) — and no open entry is Part of it (v2.1; its ``parts_open``, kept apart from ``blocked_by``). An item that cannot be read, a retired item (``hold``, a role in ``decision (…)``), an
    entry in neither the ledger nor the archive, or another repo's entry the reader cannot resolve keeps the block.
    ``today`` is required: the UTC date, a date or ``YYYY-MM-DD`` (an aware datetime
    is taken as its UTC date). ``resolve`` answers a ``<repo>#TD-NNN`` item (see ``Resolve``); without
    one, such an item keeps its block. ``undeclared`` also flags a header field with no vocabulary,
    when the ledger declares any. A parent's record carries ``parts_gates`` (v2.4): each gate that holds
    on one of its open direct parts, keyed in its canonical form, with the parts carrying it.

    **Pick order is the rank** (SPEC *The rank*): ``rank_text`` is the rank file's text (None or
    "": no lines), ``repo`` the last component of an implicit key. Each record carries its ``key``
    (its line's, else its implicit key) and its ``card_key``; entries sort by card, then within a
    card by dependency (after its blockers and its parts), then key.

    An entry with no number yet (v4.0) has no record, and is never offered; it is an open part of the entry it is
    ``Part of`` all the same, so that one is not pickable, and ``parts_open`` and the flags name its file."""
    ledger, files = _placeheld(ledger)
    got = _pickable(ledger, archive, resolve, undeclared, rank_text, repo, today, hidden=files)
    if not files:
        return got
    for r in got["entries"]:
        r["parts_open"] = [files.get(t, t) for t in r["parts_open"]]
        r["parts_gates"] = {g: [files.get(t, t) for t in kids] for g, kids in r["parts_gates"].items()}
    got["flag_recs"] = [_named(r, files) for r in got["flag_recs"]]
    got["flags"] = [r["text"] for r in got["flag_recs"]]
    return got


def _pickable(ledger: str, archive: str, resolve: Resolve | None, undeclared: bool, rank_text: str | None,
              repo: str, today: date | str, hidden: Mapping[str, str]) -> dict:
    """``pickable()``, worked out, of a ledger text with no unmarked entry left. An entry of ``hidden`` (one with no
    number yet) is judged and holds its parent, and has no record and no place in a card."""
    try:
        day = utc_day(today, "pickable()'s today")
    except Refused as why:
        raise ValueError(str(why)) from None
    live = entries(ledger)
    texts = _entry_texts(ledger)
    live_nums = {_num(e["id"]) for e in live}
    archived = heading_nums(archive)
    gone = _archived_status(archive)
    names = prefixes(ledger)
    moved = format_major(ledger) >= MOVED_MAJOR
    people = ledger_people(ledger) if moved else None
    listed = {p.lower() for p in people or []}
    by_num = {_num(e["id"]): e for e in live}
    parent_of, part_of = _parents(live, names)
    spelled: dict[int, str] = {}  # each number's id as its heading spells it, open before archived
    for e in [*live, *entries(archive)]:
        spelled.setdefault(_num(e["id"]), e["id"])
    strange = _forget_unlisted(gone, names)  # v4.0
    parts_open: dict[str, list[str]] = {}
    for c, par in parent_of.items():
        parts_open.setdefault(par, []).append(c)
    table = {int(m.group(2)): m.group(4) for m in ROW_RE.finditer(COMMENT_RE.sub("", ledger))}
    vocab, decl_flags = declared(ledger)
    flags = _Flags()
    for text in decl_flags:
        flags.add(text, None, "fields", "fields-decl")
    if moved:
        for why in _ledger_line_problems(ledger):
            flags.add(f"⚠ {why}", None, "preamble", "preamble-line")
    for tid, to in strange:
        flags.add(f"⚠ {tid}: Superseded by {to}: {_no_prefix(to, names)}", tid, "status", "wrong-prefix")
    for st in gone.values():  # v4.0
        to = st["successor"]
        if to and "#" not in to and _wrong_prefix(to, spelled):
            flags.add(f"ℹ {st['id']}: Superseded by {to}, but the entry is {spelled[_num(to)]} — write it so",
                      st["id"], "status", "wrong-prefix")
    lines, rank_flags = rank(rank_text or "", names)
    lined = {_num(t): k for t, k in lines.items()}  # by number: a line for TD-7 is TD-007's
    for text in rank_flags:
        flags.add(text, None, "rank", "rank")
    for t in lines:
        if _wrong_prefix(t, spelled):  # v4.0
            flags.add(f"ℹ rank line {t}: the entry is {spelled[_num(t)]} — write it so", None, "rank", "rank")
    keys: dict[str, str] = {}
    pick, blocked = [], []
    holding: dict[str, list[str]] = {}  # each entry's gates that hold today, as written (parts_gates)
    for e in live:
        n = _num(e["id"])
        prio = e["priority"] or table.get(n) or "?"
        if first_word(prio) not in PRIORITIES:
            said = "has no Priority" if prio == "?" else f"Priority {prio!r} is not High, Medium or Low"
            flags.add(f"ℹ {e['id']}: {said} — read after Low; write High, Medium or Low",
                      e["id"], "priority", "priority")
        etype = (e["type_raw"] or TYPES[0]).lower()
        for key in e["below"]:
            flags.add(f"ℹ {e['id']}: its {key.capitalize()} line is below the header block — "
                      "read anyway; move it up (cadence.md §2.12)", e["id"], key, "below-header")
        for key in e["repeated"]:
            how, cure = ("every line's items hold the entry", "join them on one line") if key == "blocked by" else \
                ("one line's value is read", "keep one line")
            flags.add(f"ℹ {e['id']}: its header block names {key.capitalize()} more than once — {how}; "
                      f"{cure}, by hand", e["id"], key, "repeated-field")
        if etype not in TYPES:
            flags.add(f"⚠ {e['id']}: unknown Type {e['type_raw']!r} — write one of "
                      f"{' | '.join(TYPES)}; read as {TYPES[0]}", e["id"], "type", "type")
            etype = TYPES[0]
        for key, allowed in vocab.items():
            v = first_word(e["fields"].get(key))
            if v and v not in allowed and key != "ask":  # a question is free words: its declaration names the place
                flags.add(f"⚠ {e['id']}: {key} {v!r} is not in the preamble's Fields: vocabulary "
                          f"({' | '.join(allowed)})", e["id"], key, "vocabulary")
        if undeclared and vocab:
            for key in e["fields"]:
                if key not in CADENCE_FIELDS and key not in vocab and key not in MISPLACED_FIELDS \
                        and not (moved and key in GATE_FIELDS):  # v2.8: misplaced-name's
                    flags.add(f"ℹ {e['id']}: field {key!r} has no vocabulary on the preamble's Fields: line — "
                              "not validated; declare it (cadence.md §2.12)", e["id"], key, "undeclared-field")
        keys.setdefault(e["id"], lined.get(n) or implicit_key(prio, etype, e["id"], repo))
        rec = {"id": e["id"], "title": e["title"], "priority": prio, "type": etype,
               "blocked_by": [], "cross_repo": [], "pickable": True, "fields": e["fields"],
               "key": keys[e["id"]], "card_key": "", "part_of": None, "parts_open": [], "parts_gates": {}}
        par, why = part_of.get(e["id"], (None, None))
        if why:
            flags.add(f"⚠ {e['id']}: its Part of {why}", e["id"], "part of", "part-of-item")
        elif par and _prefix_of(par) not in names:
            flags.add(f"⚠ {e['id']}: Part of {par}: {_no_prefix(par, names)}", e["id"], "part of", "part-of-item")
        elif par:
            if _wrong_prefix(par, spelled):
                flags.add(f"ℹ {e['id']}: Part of {par}, but the entry is {spelled[_num(par)]} — write it so",
                          e["id"], "part of", "wrong-prefix")
            rec["part_of"] = par
            if _num(par) not in live_nums:
                if _num(par) in archived:
                    flags.add(f"ℹ {e['id']}: Part of {par}, which is archived — read as an open part of a "
                              "finished parent", e["id"], "part of", "part-of-archived")
                else:
                    flags.add(f"⚠ {e['id']}: Part of {par}, which names no entry in the ledger or the archive",
                              e["id"], "part of", "part-of-unknown")
        if parts_open.get(e["id"]):
            rec["parts_open"] = list(parts_open[e["id"]])
            rec["pickable"] = False
        if moved and first_word(e["fields"].get("owner")) in listed | {"person"} \
                and not any(parse_gates(e["blocked_raw"], True)[k] for k in ("decisions", "steps", "until", "events",
                                                                             "retired")):
            flags.add(f"ℹ {e['id']}: its Owner is a person and no gate holds it — say what the step is, with a "
                      "step (<person>) gate and its **Step:**", e["id"], "owner", "owner-no-step")
        if e["blocked_raw"] is not None:
            g = parse_gates(e["blocked_raw"], moved)
            ids, bad = g["ids"], g["bad"]
            for item in bad:
                flags.add(f"⚠ {e['id']}: cannot read Blocked by item {item!r} — write TD-n, <repo>#TD-n, "
                          "decision (<person>), until YYYY-MM-DD or event (<name>)", e["id"], "blocked by",
                          "blocked-item")
            for r in g["retired"]:
                flags.add(f"ℹ {e['id']}: Blocked by item {r['item']!r} is retired — write {r['replace']}; "
                          "it keeps the block (SPEC *Retired words*)", e["id"], "blocked by", "retired")
            rep = gate_repeats(g)
            if rep:
                flags.add(f"ℹ {e['id']}: Blocked by names {', '.join(rep)} more than once — at most one "
                          "decision per person, one until and differently named events", e["id"], "blocked by",
                          "gate-repeated")
            for d in g["until"]:
                if d <= day:
                    flags.add(f"ℹ {e['id']}: until {d} is reached — the gate no longer holds; drop it from "
                              "Blocked by", e["id"], "blocked by", "until-past")
            steps = g.get("steps", [])
            gates = [f"decision ({w})" for w in g["decisions"]] + [f"step ({w})" for w in steps] \
                + [f"until {d}" for d in g["until"] if d > day] \
                + [f"event ({x})" for x in g["events"]]
            holding[e["id"]] = gates + [f"decision ({r['holder']})" for r in g["retired"] if r["holder"] is not None]
            if not moved and g["decisions"] and "ask" not in e["fields"] and not _has_ask(texts.get(e["id"], "")):
                flags.add(f"ℹ {e['id']}: Blocked by names {', '.join(f'decision ({w})' for w in g['decisions'])} "
                          "and the entry has no **Ask:** — say what the person owes, a go included",
                          e["id"], "blocked by", "ask-missing")
            if moved:
                _person_gate_flags(flags, e, texts, by_num.get(_num(par)) if par else None, g, listed, people)
            open_ids = []
            for b in ids:
                if "#" in b:
                    x = _resolved(b, resolve)
                    rec["cross_repo"].append(x)
                    if x["state"] == "open":
                        open_ids.append(b)
                    elif x["state"] == "unresolved":
                        flags.add(f"⚠ {e['id']}: cannot resolve {b} — {x['why']}; the block stays",
                                  e["id"], "blocked by", "cross-repo")
                        open_ids.append(b)  # unresolved: keep the block — the safe direction
                    elif not _ended(e["id"], b, live_nums, gone, resolve, flags, cross=True):
                        open_ids.append(b)
                    continue
                bn = _num(b)
                if _prefix_of(b) not in names:
                    flags.add(f"⚠ {e['id']}: Blocked by {b}: {_no_prefix(b, names)}; the block stays",
                              e["id"], "blocked by", "blocked-unknown")
                    open_ids.append(b)
                    continue
                if _wrong_prefix(b, spelled):
                    flags.add(f"ℹ {e['id']}: Blocked by {b}, but the entry is {spelled[bn]} — write it so",
                              e["id"], "blocked by", "wrong-prefix")
                if bn in live_nums:
                    open_ids.append(b)
                elif bn not in archived:
                    flags.add(f"⚠ {e['id']}: Blocked by {b}, which names no entry in the ledger or the archive",
                              e["id"], "blocked by", "blocked-unknown")
                    open_ids.append(b)  # unknown: keep the block — the safe direction
                elif not _ended(e["id"], b, live_nums, gone, resolve, flags, cross=False):
                    open_ids.append(b)
            kept = [f"decision ({r['holder']})" if r["holder"] is not None else repr(r["item"]) for r in g["retired"]] \
                + [repr(b) for b in bad]  # a retired decision still names who it waits on
            if not open_ids and not gates and not kept:
                if ids:
                    now = "pickable; " if rec["pickable"] else "it still waits on its open parts; "
                    flags.add(f"ℹ {e['id']}: every blocker is archived ({', '.join(ids)}) — {now}"
                              "the Blocked by field can go", e["id"], "blocked by", "blockers-archived")
            else:
                rec["blocked_by"] = open_ids + gates + kept
                rec["pickable"] = False
            legacy = _legacy_parts(ids, e["id"], parts_open, names)
            if legacy:
                flags.add(f"ℹ {e['id']}: its Blocked by names {', '.join(legacy)}, Part of it — a parent's "
                          "parts keep it unpicked by their Part of line; drop them from Blocked by",
                          e["id"], "blocked by", "legacy-part")
        written = first_word(e["fields"].get("pickable"))
        if written in ("yes", "no") and (written == "yes") != rec["pickable"]:
            flags.add(f"ℹ {e['id']}: its Pickable line says {written}, the derived pickable is "
                      f"{'yes' if rec['pickable'] else 'no'} — the line is only a field (cadence.md §2.12)",
                      e["id"], "pickable", "pickable-disagrees")
        (pick if rec["pickable"] else blocked).append(rec)
    for group in _on_cycles(_waits_on(live, parent_of, names)):
        for t in group:
            on = f"on a waits-on cycle with {', '.join(x for x in group if x != t)}" if len(group) > 1 \
                else "waits on itself"
            flags.add(f"ℹ {t}: {on} — none of it can be picked; break it (a part is never blocked "
                      "by its parent or an ancestor)", t, "blocked by", "cycle")
    by_id = {r["id"]: r for r in pick + blocked}
    for par, kids in parts_open.items():
        if par not in by_id:
            continue
        pg: dict[str, list[str]] = {}
        canon: dict[str, str] = {}
        for kid in sorted(kids, key=_num):
            for gate in holding.get(kid, []):
                canon.setdefault(_gate_key(gate), gate)  # the lowest-numbered part's spelling
                carriers = pg.setdefault(canon[_gate_key(gate)], [])
                if kid not in carriers:  # a gate written twice on one part is one carrier
                    carriers.append(kid)
        by_id[par]["parts_gates"] = pg
    order = _card_order([e for e in live if e["id"] not in hidden], keys, lined,
                        {c: p for c, p in parent_of.items() if c not in hidden}, names)
    pick, blocked = ([r for r in lst if r["id"] not in hidden] for lst in (pick, blocked))
    for r in pick + blocked:
        r["card_key"] = order[r["id"]][1]
    for lst in (pick, blocked):
        lst.sort(key=lambda r: order[r["id"]][0])
    everything = sorted(pick + blocked, key=lambda r: order[r["id"]][0])
    return {"pickable": pick, "blocked": blocked, "entries": everything, "flags": list(flags),
            "flag_recs": flags.recs, "declared": {k: list(v) for k, v in vocab.items()}}


def _forget_unlisted(gone: Mapping[int, dict], names: Sequence[str]) -> list[tuple[str, str]]:
    """Each archived entry's local successor with a prefix not among ``names`` taken off its record, since it is no
    id of this ledger and its chain cannot be followed (v4.0): the (entry, successor) pairs taken."""
    out = []
    for st in gone.values():
        to = st["successor"]
        if to and "#" not in to and _prefix_of(to) not in names:
            out.append((st["id"], to))
            st["successor"] = None
    return out


def _no_prefix(tid: str, names: Sequence[str]) -> str:
    return f"{_prefix_of(tid)} is no prefix of this ledger, which has {', '.join(names)}"


def _wrong_prefix(tid: str, spelled: Mapping[int, str]) -> bool:
    """Whether ``tid`` finds an entry spelled with another prefix (v4.0)."""
    return _num(tid) in spelled and _prefix_of(tid) != _prefix_of(spelled[_num(tid)])


def _ended(tid: str, b: str, live_nums: set[int], gone: Mapping[int, dict], resolve: Resolve | None,
           flags: _Flags, *, cross: bool) -> bool:
    """Whether archived blocker ``b`` of ``tid`` releases it (v2.4, SPEC *Superseded and dropped*), flagging a
    blocker that was superseded, dropped or archived with a Status word this reader does not know. A
    Superseded one releases only when the end of its chain is Resolved; a Dropped one, one whose Status word
    is unknown (TD-039), or a chain that ends in Dropped, in an unknown word, in no entry or in a loop, keeps
    the block."""
    path, state, word = _chain(b, live_nums, gone, resolve)
    if len(path) == 1 and state == "resolved":
        return True
    where = "another repo's " if cross else ""
    if len(path) == 1 and state == "unknown-status":
        flags.add(f"ℹ {tid}: Blocked by {b}, {where}entry archived with a Status word this reader does not know "
                  f"({word}) — decide this entry: drop the blocker if its work is done, or block on what replaces "
                  "it; the block stays", tid, "blocked by", "cross-unknown-status" if cross else "blocker-unknown-status")
        return False
    if len(path) == 1 and state == "dropped":
        flags.add(f"ℹ {tid}: Blocked by {b}, {where}entry archived Dropped — decide this entry: drop the "
                  "blocker if it no longer applies, or block on what replaces it; the block stays",
                  tid, "blocked by", "cross-dropped" if cross else "blocker-dropped")
        return False
    chain = " → ".join(path)
    if state in ("open", "resolved"):
        then = "" if state == "open" else "; that entry is Resolved, so the block is lifted"
        flags.add(f"ℹ {tid}: Blocked by {b}, superseded ({chain}) — "
                  f"name {path[-1]} instead{then}",
                  tid, "blocked by", "cross-superseded" if cross else "blocker-superseded")
        return state == "resolved"
    why = {"dropped": "ends in an entry archived Dropped", "unknown": "ends in no entry", "cycle": "loops",
           "unresolved": "cannot be followed to its end",
           "unknown-status": "ends in an entry whose Status word this reader does not know"}[state]
    flags.add(f"ℹ {tid}: Blocked by {b}, superseded ({chain}), whose chain {why} — decide this entry; the block "
              "stays", tid, "blocked by", "cross-superseded" if cross else "blocker-superseded")
    return False


def check(ledger: str, archive: str, old: str | None = None, resolve: Resolve | None = None,
          rank_text: str | None = None, *, today: date | str) -> list[dict]:
    """The ledger's flags: {level, id, field, kind, text, standing}. ``old`` is the ledger before
    an edit (None: every ⚠ is an error and nothing is standing). With it, a flag on an entry whose
    fields are unchanged — ``entries()``'s, compared by name and value, those it lifts from below the header
    block among them — or a Fields: flag under an unchanged declaration — is standing:
    information, whatever it was. A ``legacy-part`` flag (v4.0) is not standing where the edit made an edge it
    names, whichever end it changed. An entry is matched to its old self by its id's number (``_old_ids()``), so a
    re-padded id (TD-12, TD-012) changes nothing. On a changed or new entry, EDIT_ERRORS are errors too. ``rank_text``
    adds the rank file's flags (never standing: the file is a tool's). Also with ``old`` (v2.2): an
    entry that left the ledger while an open entry is still Part of it is an error,
    ``archive-open-parts``, naming the parts — never standing, since only this edit made it. Each
    open entry's Log (v2.4) adds ``log-not-last`` and ``log-line`` (``log_problems()``), standing when the
    entry's whole text is unchanged; an archived entry's Log is not read. Each open entry's events (v2.4)
    add ``event-section``, ``event-check``, ``event-ungated`` and (v2.5) ``event-undated`` (``event_problems()``, given
    each entry's old text when ``old`` is given), scoped the same way, and
    ``gate-reassigned-often`` (info) for a decision reassigned more than twice to reach it (``reassigns()``).
    Last (v2.7), each
    entry's ``status`` (``_status_records()``): a Status outside the closed set, an error on every entry of a v2
    ledger, open or archived, with or without ``old``, never standing; then (v3.0) each entry's ``retired``
    (``_retired_records()``): a retired field or the old decision form, likewise. From v2.8, ``misplaced-name`` (ℹ, never an
    error, scoped by the entry's whole text): ``misplaced_names()`` of each open entry, the ledger's ``Fields:`` names
    its declared ones. From v3.1, ``decision-missing`` (``_decision_missing()``): an open entry with an Ask whose
    Blocked by names no decision and whose Log does not show it answered (``_ask_answered()``), scoped by the
    entry's whole text, an error on a rewritten one. From v3.3, the body's shape (``_body_records()``, SPEC *The body's
    shape*): ``lead-form``, ``glued-lead``, ``fence-open`` and ``field-lines`` on each open entry's raw body, counted
    per key against ``old``'s, its own scoping — a fault ``old`` has of a key is ℹ and standing, the rest errors.
    Also from v3.3, ``answers-unusable``: an open entry whose Blocked by names a decision and whose own answers
    ``entry_answers()`` refuses, scoped by the entry's whole text, an error on a rewritten one.
    ``today`` is ``pickable()``'s (v2.4): the UTC date, required. A ledger that declares 4 adds the flags of SPEC
    *A moved ledger* (v4.0).

    An entry with no number yet (v4.0) is judged as an open entry is, its flags' ``id`` its file, and an entry that
    names one is flagged ``names-unnumbered``.

    Inside a run (``one_run()``) a state already judged is not judged again."""
    ledger, files = _placeheld(ledger)
    if old is not None:
        old, gone = _placeheld(old)
        files = {**gone, **files}
    with one_run():
        run = _RUN.get()
        state = (ledger, archive, old, id(resolve), rank_text, today)
        kept = run.judged.get(state)
        if kept is None:  # the resolver is kept with its flags, so no other object takes its id during the run
            kept = run.judged[state] = (resolve, _judge(ledger, archive, old, resolve, rank_text, today)
                                        + _naming_records(ledger, files, old))
        return [_named(r, files) for r in kept[1]]


def _named(record: Mapping, files: Mapping[str, str]) -> dict:
    """A flag with each stand-in id put back to its file."""
    out = dict(record)
    for stand_in, file in files.items():
        if out["id"] == stand_in:
            out["id"] = file
        out["text"] = out["text"].replace(stand_in, file)
    return out


def _naming_records(ledger: str, files: Mapping[str, str], old: str | None) -> list[dict]:
    """``names-unnumbered``: an open entry that writes the name of a file in ``unnumbered/``. Nothing may name such
    an entry, since the name goes when its number is given. Standing where the edit left the entry's text alone."""
    if not files:
        return []
    texts = _entry_texts(ledger)
    here = {stand_in: file for stand_in, file in files.items() if stand_in in texts}
    before = _entry_texts(old) if old is not None else {}
    was = _old_ids(texts, before)
    out = []
    for tid, text in texts.items():
        for stand_in, file in here.items():
            name = file.rpartition("/")[2].removesuffix(".md")
            if stand_in == tid or name not in text:
                continue
            standing = old is not None and tid in was \
                and _after_id(before[was[tid]], was[tid]).strip() == _after_id(text, tid).strip()
            level, mark = ("info", "ℹ") if standing else ("error", "⚠")
            out.append({"level": level, "id": tid, "field": "blocked by", "kind": "names-unnumbered",
                        "text": f"{mark} {tid}: names {file}, which has no number yet — nothing may name it until it "
                                "has one", "standing": standing})
    return out


def _judge(ledger: str, archive: str, old: str | None, resolve: Resolve | None, rank_text: str | None,
           today: date | str) -> list[dict]:
    """``check()``, worked out."""
    recs = [dict(r, standing=False)
            for r in pickable(ledger, archive, resolve, undeclared=True, rank_text=rank_text,
                              today=today)["flag_recs"]]
    texts = _entry_texts(ledger)
    old_texts = _entry_texts(old) if old is not None else {}
    was = _old_ids(texts, old_texts)
    day = utc_day(today, "check()'s today")
    declared_fields = declared(ledger)[0]
    moved = format_major(ledger) >= MOVED_MAJOR
    for tid, text in texts.items():
        for kind, why in log_problems(text, moved):
            recs.append({"level": "error", "id": tid, "field": "log", "kind": kind, "text": f"⚠ {tid}: {why}",
                         "standing": False})
        for key, why in misplaced_names(text, declared_fields):  # v2.8: never an error
            recs.append({"level": "info", "id": tid, "field": key, "kind": "misplaced-name", "text": f"ℹ {tid}: {why}",
                         "standing": False})
        for level, kind, why in event_problems(text, old_texts.get(was.get(tid), "") if old is not None else None, day):
            recs.append({"level": level, "id": tid, "field": "event", "kind": kind,
                         "text": f"{'⚠' if level == 'error' else 'ℹ'} {tid}: {why}", "standing": False})
        e = entries(text)
        why = _decision_missing(text, tid, moved)  # v3.1: an Ask with no decision, unanswered
        if why:
            recs.append({"level": "info", "id": tid, "field": "blocked by", "kind": "decision-missing",
                         "text": f"ℹ {tid}: {why}", "standing": False})
        asked = parse_gates(e[0]["blocked_raw"], moved) if e else None
        if asked and (asked["decisions"] or asked.get("steps")) \
                and first_word(e[0]["fields"].get("status")) not in ARCHIVED_WORDS:
            try:  # v3.3: an entry's own answers the gate sweep cannot offer
                got = entry_answers(text)
                if not asked["decisions"] and got is not None and not _is_look(got):
                    recs.append({"level": "info", "id": tid, "field": "answers", "kind": "answers-unusable",
                                 "text": f"ℹ {tid}: a step offers Done, or is a look with the answers Works | Not "
                                         "right: <what> and Lifts: Works — these answers are neither "
                                         "(answers-unusable)", "standing": False})
            except Refused as unusable:
                recs.append({"level": "info", "id": tid, "field": "answers", "kind": "answers-unusable",
                             "text": f"ℹ {tid}: the gate sweep cannot offer its own answers (answers-unusable): "
                                     f"{unusable}{ANSWERS_UNUSABLE_TAIL}", "standing": False})
        for gate in (gate_items(parse_gates(e[0]["blocked_raw"])) if e else []):
            try:  # an entry _entry_parts() refuses (a field below its header block) has its ℹ already
                n = reassigns(text, gate) if gate.startswith("decision") else 0
            except Refused:
                n = 0
            if n > 2:
                recs.append({"level": "info", "id": tid, "field": "blocked by", "kind": "gate-reassigned-often",
                             "text": f"ℹ {tid}: {gate} was reassigned {n} times — is the decision stuck?",
                             "standing": False})
    statuses = _status_records(ledger, archive) + _retired_records(ledger, archive) \
        + _prefix_records(ledger, archive, old)
    body = _body_records(ledger, old)  # v3.3: the body's shape, counted per key against old, its own scoping
    if old is None:
        return recs + body + statuses
    before = {e["id"]: e["fields"] for e in entries(old)}
    changed = {e["id"] for e in entries(ledger) if before.get(was.get(e["id"])) != e["fields"]}
    rewritten = {t for t, x in texts.items()  # a Log flag's scope: the whole entry, its id's padding aside
                 if t not in was or _after_id(old_texts[was[t]], was[t]) != _after_id(x, t)}
    decl_changed = declarations(old) != declarations(ledger)
    lines_changed = _ledger_lines(old) != _ledger_lines(ledger)
    parents = _parents(entries(ledger), prefixes(ledger))[0]
    made = {parent for parent, _ in _legacy_edges(ledger) - _legacy_edges(old)}  # v4.0, from either end (TD-343)
    archived_now = {_num(t) for t in old_texts} - {_num(t) for t in texts}
    for r in recs:
        counts = True if r["kind"] == "rank" else lines_changed if r["kind"] == "preamble-line" else \
            decl_changed if r["id"] is None else r["id"] in (rewritten if r["kind"] in TEXT_KINDS else changed)
        if r["kind"] == "gate-person-unknown" and lines_changed:
            counts = True
        if r["kind"] == "gate-no-sentence" and r["id"] in parents and _num(parents[r["id"]]) in {_num(t) for t in rewritten}:
            counts = True  # its parent's Covers may be what this edit changed
        if r["kind"] == "wrong-prefix" and r["field"] == "status" and _num(r["id"]) in archived_now:
            counts = True  # v4.0: this edit archived it, so the Status is this edit's
        if r["kind"] == "legacy-part" and _num(r["id"]) in made:
            counts = True
        if not counts:
            r["standing"], r["level"] = True, "info"
        elif r["kind"] in EDIT_ERRORS:
            r["level"] = "error"
        r["text"] = ("⚠" if r["level"] == "error" else "ℹ") + r["text"][1:]
    return recs + body + _left_with_open_parts(old, ledger) + statuses


def _status_records(ledger: str, archive: str) -> list[dict]:
    """``status`` (v2.7, SPEC *The closed Status set*): ``status_problem()`` over each entry of the ledger, then
    of the archive, in file order — an error on a ledger that declares major 2, ℹ on a v1 ledger, never standing."""
    level = "error" if format_major(ledger) >= 2 else "info"
    out = []
    for text, archived in ((ledger, False), (archive, True)):
        for tid, one in _entry_texts(text).items():
            why = status_problem(one, archived=archived)
            if why:
                out.append({"level": level, "id": tid, "field": "status", "kind": "status", "standing": False,
                            "text": f"{'⚠' if level == 'error' else 'ℹ'} {tid}: {why}"})
    return out


def _retired_records(ledger: str, archive: str) -> list[dict]:
    """``retired`` (v3.0, SPEC *Retired words*): over each entry of the ledger, then of the archive, in file order,
    each retired field it holds — ``Waits``, ``Taken by``, a header ``Resolved``, a header ``Location`` — then the
    old decision form in its ``Blocked by`` (``_old_form_item()``): an error on a ledger that declares major 2, ℹ
    on a v1 ledger, never standing."""
    level = "error" if format_major(ledger) >= 2 else "info"
    mark = "⚠" if level == "error" else "ℹ"
    out = []
    for text in (ledger, archive):
        for tid, one in _entry_texts(text).items():
            found = entries(one)
            if not found:
                continue
            e = found[0]
            said = [(key, f"the {key.capitalize()} field is retired — write {RETIRED_FIELDS[key]}", RETIRED_CURES[key])
                    for key in e["fields"] if key in RETIRED_FIELDS]
            item = _old_form_item(e["blocked_raw"])
            if item is not None:
                said.append(("blocked by", f"Blocked by item {item!r} is in the old decision form — write "
                             "decision (<person>), with the text in an **Ask:** section", RETIRED_CURES["old-form"]))
            for key, what, cure in said:
                out.append({"level": level, "id": tid, "field": key, "kind": "retired", "standing": False,
                            "text": f"{mark} {tid}: {what} (SPEC *Retired words*); v3.0 reads no such form: on an "
                                    f"open entry {cure}; on an archived one by hand, then ledger.py fmt TD-n"})
    return out


def _prefix_records(ledger: str, archive: str, old: str | None) -> list[dict]:
    """The faults of a ledger's prefixes (v4.0, SPEC *An entry's id*), each an error, never standing:
    ``prefix-line`` (a `Prefix:` line that cannot be read), ``prefix-version`` (one under a major below 4), and on
    each entry, open or archived, spelled with a prefix the line does not list, ``prefix-dropped`` where ``old``'s
    line listed it, else ``prefix-unlisted``."""
    names, bad, written = _prefix_line(ledger)
    out: list[dict] = []

    def add(tid: str | None, kind: str, why: str) -> None:
        out.append({"level": "error", "id": tid, "field": "prefix", "kind": kind, "standing": False,
                    "text": f"⚠ {tid + ': ' if tid else ''}{why}"})

    for why in bad:
        add(None, "prefix-line", f"Prefix: {why}")
    if written and format_major(ledger) < 4:
        add(None, "prefix-version", "a ledger with a `Prefix:` line declares `Ledgerboard: 4`, which an older "
                                    "reader refuses whole")
    listed = prefixes(ledger)
    was = prefixes(old) if old is not None else ()
    for text in (ledger, archive):
        for tid in _entry_texts(text):
            name = _prefix_of(tid)
            if name in listed:
                continue
            if name in was:
                add(tid, "prefix-dropped", f"the `Prefix:` line dropped {name}, which this entry is still spelled "
                                           "with — put it back")
            else:
                add(tid, "prefix-unlisted", _no_prefix(tid, listed))
    return out


LOG_KINDS = ("log-not-last", "log-line")  # check()'s flags on an entry's Log (v2.4)
EVENT_KINDS = ("event-section", "event-check", "event-ungated", "event-undated")  # check()'s flags on an entry's events (v2.4; event-undated v2.5)
TEXT_KINDS = LOG_KINDS + EVENT_KINDS + ("ask-missing", "decision-missing", "gate-reassigned-often",
                                       "misplaced-name", "answers-unusable", "gate-no-sentence")  # flags that read the body: scoped by the entry's whole text


def _entry_texts(text: str) -> dict[str, str]:
    """Each entry's text (its heading to the next ``## `` heading), HTML comments dropped, by id."""
    text = COMMENT_RE.sub("", text)
    out = {}
    for m in HEADING_RE.finditer(text):
        nxt = SECTION_RE.search(text, m.end())
        out.setdefault(m.group(1), text[m.start(): nxt.start() if nxt else len(text)])
    return out


def _old_ids(now: Iterable[str], old: Iterable[str]) -> dict[str, str]:
    """Each id of ``now`` that ``old`` holds, to ``old``'s spelling of it: the same one, else (its padding changed)
    the first of its number that ``now`` no longer spells so, since one it still does is another entry."""
    now, old = set(now), list(old)
    respelled: dict[int, str] = {}
    for t in old:
        if t not in now:
            respelled.setdefault(_num(t), t)
    same = now & set(old)
    return {t: t if t in same else respelled[_num(t)] for t in now if t in same or _num(t) in respelled}


def _after_id(text: str, tid: str) -> str:
    """An entry's text after the id its heading opens with, so a re-padded id alone is no change."""
    return text[len(f"## {tid}"):]


def _left_with_open_parts(old: str, ledger: str) -> list[dict]:
    """``archive-open-parts`` (v2.2): each id in ``old`` and not in ``ledger`` (by number) that an open
    entry of ``ledger`` is still Part of — the parent archived, or renumbered, ahead of its parts. An entry with no
    number yet is such a part, named by its file."""
    old, _ = _placeheld(old)
    ledger, files = _placeheld(ledger)
    live = entries(ledger)
    names = prefixes(ledger)
    now = {_num(e["id"]) for e in live}
    left = {}
    for e in entries(old):
        if _num(e["id"]) not in now:
            left.setdefault(_num(e["id"]), e["id"])
    parts: dict[int, list[str]] = {}
    for e in live:
        par = parse_part_of(e["part_of_raw"])[0]
        if par and _num(par) in left and _prefix_of(par) in names:
            parts.setdefault(_num(par), []).append(files.get(e["id"], e["id"]))
    return [{"level": "error", "id": left[n], "field": "part of", "kind": "archive-open-parts", "standing": False,
             "text": f"⚠ {left[n]}: left the ledger while {', '.join(ps)} {'is' if len(ps) == 1 else 'are'} still "
                     "Part of it — archive its parts first, or point their Part of at its new id or another parent"}
            for n, ps in sorted(parts.items())]


# ---------------------------------------------------------------------------------------------
# The rank: the person's order of a ledger's entries, and the pick order it gives
# ---------------------------------------------------------------------------------------------

RANK_LINE_RE = re.compile(rf"^({ID_SHAPE}):[ \t]+(\S+)[ \t]*$")
KEY_RE = re.compile(r"^[0-9A-Za-z][|\w./-]*$", re.ASCII)  # never a leading `|`; the rest of a repo name may ride along
KEY_SEP = "|"  # the lowest character of the key order, below every other
KEY_NOTE_AT = 64  # a rank key longer than this is noted (ℹ, v2.3): respace the file, which keeps one equal to a fixed point or with no shorter keys of _spread()'s form between the fixed points beside it (v4.0); an implicit key is about 20
KEY_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"  # what midpoint() writes, in key order
SPREAD_DIGITS = KEY_SEP + KEY_DIGITS  # what a respace writes after a prefix of a fixed point (v4.0), in key order
BANDS = {"high": "1", "medium": "2", "low": "3"}  # an implicit key's first component; anything else is 4
RANK_HEADER = ("# The rank: one `TD-NNN: <key>` line per entry, sorted by key (ledgerboard SPEC, The rank).\n"
               "# Written by a tool; read only through ledgerboard's rank().\n")
QUEUE_ACTIONS = ("rank", "join", "prune", "respace")
QUEUE_SUBJECT_RE = re.compile(rf"^queue: (?:rank|join|prune|respace) {ID_SHAPE}(?:, {ID_SHAPE})* \([^()\s][^()]*\)$")


def rank_path(ledger_path: str) -> str:
    """The rank file of the ledger at ``ledger_path``: ``<ledger stem>_rank.yml`` beside a v1 file,
    ``rank.yml`` inside a v2 directory (a path not ending in ``.md``)."""
    if not ledger_path.endswith(".md"):
        return _sub(ledger_path, "rank.yml")
    head, sep, name = ledger_path.rpartition("/")
    stem = name[:-3] if name.endswith(".md") else name
    return f"{head}{sep}{stem}_rank.yml"


def key_order(key: str) -> tuple[int, ...]:
    """A key's sort value: code point order, except that ``|`` sorts below every other character."""
    return tuple(-1 if c == KEY_SEP else ord(c) for c in key)


def implicit_key(priority: str | None, etype: str | None, tid: str, repo: str = "") -> str:
    """The key of an entry with no rank line: Priority band, Type index, id number to six digits,
    then the repo name (``2|0|000642|shiftlead``); no repo, no last component."""
    band = BANDS.get((priority or "").lower(), "4")
    t = (etype or TYPES[0]).lower()
    k = f"{band}{KEY_SEP}{TYPES.index(t) if t in TYPES else 0}{KEY_SEP}{_num(tid):06d}"
    return f"{k}{KEY_SEP}{repo}" if repo else k


def midpoint(a: str | None, b: str | None) -> str:
    """A key strictly between ``a`` and ``b`` (None: that end is open), written from KEY_DIGITS after
    a shared prefix (a ``|`` only where nothing else fits). A key it writes past the prefix never ends
    in ``0``, so there is room again; one that only follows ``b``'s own characters may (``10``, between
    ``1`` and ``10|``)."""
    for k in (a, b):
        if k is not None and not KEY_RE.match(k):
            raise Refused(f"not a key: {k!r}")
    lo, hi = a or "", b
    if hi is not None and key_order(lo) >= key_order(hi):
        raise Refused(f"no key between {a!r} and {b!r}: they are not in order")
    out, i, between = [], 0, None
    while True:
        ca = lo[i] if i < len(lo) else None
        cb = hi[i] if hi is not None and i < len(hi) else None
        if hi is not None and cb is None:
            if between:  # b ran out while it was followed: the longest prefix of b above a is between
                return between
            raise Refused(f"no key between {a!r} and {b!r}")
        if ca is not None and ca == cb:
            out.append(ca)
            i += 1
            continue
        low = key_order(ca)[0] if ca is not None else -2
        high = key_order(cb)[0] if cb is not None else 1 << 21
        fits = [d for d in KEY_DIGITS[1:] if low < ord(d) < high]
        if fits:
            return "".join(out) + fits[len(fits) // 2]
        if ca is not None:  # keep a's character: from here on anything above a's rest is below b
            out.append(ca)
            hi = None
        elif ord(KEY_DIGITS[0]) < high:  # below b's character only the lowest digit fits: take it, b is passed
            out.append(KEY_DIGITS[0])
            hi = None
        elif cb == KEY_DIGITS[0] and i + 1 < len(hi) or cb == KEY_SEP or not out:  # follow b and go deeper
            out.append(cb)
            if len(out) > len(lo) and KEY_RE.match("".join(out)) and "".join(out) != hi:
                between = "".join(out)  # a proper prefix of b, longer than a: a fallback when b runs out
        else:  # the separator, the lowest character, is below b's: take it, b is passed
            out.append(KEY_SEP)
            hi = None
        i += 1


def rank(text: str, names: Sequence[str] | None = None) -> tuple[dict[str, str], list[str]]:
    """A rank file's ``{id: key}`` and flags: ⚠ for a line it cannot read or a repeated id (by
    number, v4.0: TD-7 is TD-007; the first wins, its id as written), ℹ for a blank line, a comment below
    the first entry, lines out of key order, or (v2.3) a key longer than KEY_NOTE_AT characters. With ``names``
    (v4.0: ``prefixes()``), a line whose prefix is none of them is not read, ⚠, so it hides no other line."""
    keys: dict[str, str] = {}
    flags: list[str] = []
    first: dict[int, str] = {}  # each number's id as its first line writes it
    seen_entry, last = False, None
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            flags.append(f"ℹ rank line {n}: blank — ignored")
            continue
        if line.startswith("#"):
            if seen_entry:
                flags.append(f"ℹ rank line {n}: a comment below the first entry — comments come first")
            continue
        m = RANK_LINE_RE.match(line)
        if not m or not KEY_RE.match(m.group(2)):
            flags.append(f"⚠ rank line {n}: cannot read {line!r} — write TD-NNN: <key>")
            continue
        seen_entry = True
        tid, key = m.groups()
        if names is not None and _prefix_of(tid) not in names:
            flags.append(f"⚠ rank line {tid}: {_no_prefix(tid, names)} — its line is not read")
            continue
        held = first.setdefault(_num(tid), tid)
        if held in keys:
            again = f"{tid} again" if held == tid else f"{tid} is {held} again"
            flags.append(f"⚠ rank line {n}: {again} — its first line holds ({keys[held]})")
            continue
        if last is not None and key_order(key) < key_order(last):
            flags.append(f"ℹ rank line {n}: {tid} is out of key order — the file is sorted by key")
        if len(key) > KEY_NOTE_AT:
            flags.append(f"ℹ rank line {n}: {tid}'s key is {len(key)} characters, over {KEY_NOTE_AT} — respace the file, which shortens it unless it equals a key the respace holds fixed or the fixed keys beside it leave no room for shorter keys of the form a respace writes")
        keys[tid], last = key, key
    return keys, flags


def set_rank(text: str, lines: Mapping[str, str | None]) -> str:
    """The rank file with the given ids' lines set (a key) or removed (None); every other line
    byte for byte. An id's lines are those of its number, however padded (v4.0: TD-7 is TD-007), and a line set
    is written with the id as given. A new line goes before the first entry line whose key sorts above it."""
    for tid, key in lines.items():
        if not ID_ITEM_RE.match(tid):
            raise Refused(f"not an entry id: {tid!r}")
        if key is not None and not KEY_RE.match(key):
            raise Refused(f"not a key: {key!r}")
    want: dict[int, str] = {}
    for tid, key in lines.items():
        if key is not None and want.setdefault(_num(tid), tid) != tid:
            raise Refused(f"{want[_num(tid)]} and {tid} are one entry: set it once")
    nums = {_num(t) for t in lines}
    nl = "\r\n" if "\r\n" in text else "\n"  # a new line takes the file's own ending
    src = text.splitlines(keepends=True) if text else [ln + nl for ln in RANK_HEADER.splitlines()]
    if src and not src[-1].endswith("\n"):
        src[-1] += nl
    kept = []
    for line in src:
        m = RANK_LINE_RE.match(line.rstrip("\r\n"))
        if not (m and _num(m.group(1)) in nums):
            kept.append(line)
    for tid, key in sorted(((t, k) for t, k in lines.items() if k is not None),
                           key=lambda tk: (key_order(tk[1]), _num(tk[0]))):
        at = len(kept)
        for j, line in enumerate(kept):
            m = RANK_LINE_RE.match(line.rstrip("\r\n"))
            if m and (key_order(m.group(2)), _num(m.group(1))) > (key_order(key), _num(tid)):
                at = j
                break
        kept.insert(at, f"{tid}: {key}{nl}")
    out = "".join(kept)
    got, _ = rank(out)
    if {t: k for t, k in got.items() if _num(t) in nums} != {t: k for t, k in lines.items() if k is not None}:
        raise Refused("the rank file does not read back as written")  # a repeated id it cannot set alone
    return out


def _spread(lo: str | None, hi: str | None, n: int, longest: int) -> list[str]:
    """`n` keys strictly between `lo` and `hi` (None: open), in order, each shorter than `longest`, or [] when no
    `n` such keys fit (v4.0). A key it writes is a prefix of `lo` or `hi` (perhaps empty) and then characters from
    SPREAD_DIGITS; it never ends in `|`, nor in `0` past that prefix, and is never `0` itself, so there is room below
    it again. Of those, it
    takes the shortest length at which `n` fit, and `n` keys evenly spaced among the keys that long or shorter."""
    def own(p: str) -> bool:  # p is itself a key between lo and hi
        return (bool(p) and p != KEY_DIGITS[0] and not p.endswith(KEY_SEP)
                and (not p.endswith(KEY_DIGITS[0]) or hi is not None and hi.startswith(p))
                and (lo is None or key_order(p) > key_order(lo)) and (hi is None or key_order(p) < key_order(hi)))

    def on_path(p: str) -> bool:
        return any(k is not None and k.startswith(p) for k in (lo, hi))

    def kids(p: str) -> list[str]:  # p's children whose keys may lie between lo and hi, in key order
        cs = set(SPREAD_DIGITS if p else KEY_DIGITS) | {k[len(p)] for k in (lo, hi)
                                                         if k is not None and k.startswith(p) and len(k) > len(p)}
        return [p + c for c in sorted(cs, key=key_order)
                if not (lo is not None and not lo.startswith(p + c) and key_order(p + c) < key_order(lo))
                and not (hi is not None and not hi.startswith(p + c) and key_order(p + c) >= key_order(hi))]
    memo: dict[tuple[str, int], int] = {}

    def count(p: str, size: int) -> int:  # the keys between lo and hi at most `size` long that start with p
        if len(p) > size:
            return 0
        if (p, size) not in memo:
            if p and not on_path(p):  # every key under it lies between lo and hi: p, then digits not ending `|` or `0`
                memo[p, size] = own(p) + sum((len(SPREAD_DIGITS) - 2) * len(SPREAD_DIGITS) ** (k - 1)
                                             for k in range(1, size - len(p) + 1))
            else:
                memo[p, size] = own(p) + sum(count(q, size) for q in kids(p))
        return memo[p, size]

    def nth(r: int, size: int) -> str:  # the r-th such key (from 0), in key order
        p = ""
        while True:
            if own(p):
                if r == 0:
                    return p
                r -= 1
            for q in kids(p):
                c = count(q, size)
                if r < c:
                    p = q
                    break
                r -= c
    if n <= 0:
        return []
    for size in range(1, longest):
        total = count("", size)
        if total >= n:  # n evenly spaced: the middle of each of n equal shares
            return [nth((2 * i + 1) * total // (2 * n), size) for i in range(n)]
    return []


def respace(text: str, ledger: str, *, fixed: Iterable[str] = (), repo: str = "") -> tuple[str, list[str]]:
    """The rank file with its keys shortened, and the ids whose keys changed (v2.3, SPEC *The rank*), moving
    nothing relative to a key it does not own. The fixed points are the keys of the ledger's open entries
    that have no line (their implicit keys, ``repo`` their last component), every key in ``fixed`` (another
    repo's, which a caller sorts beside these), the two ends of each band's range of implicit keys for ids past
    every id read (where an entry filed later sorts), any line's key equal to one of them or to a later entry's, and
    for a line's key inside such a range the two later entries' keys it lies between (v4.0). The other lines' keys
    between two consecutive fixed points are rewritten to short keys inside that same gap, in the same order,
    equal keys staying equal: the shortest keys of ``_spread()``'s form that fit, and only where they are shorter than
    the gap's longest key (v4.0). Every other line is kept byte for byte (``set_rank()``). Refused for a rank file
    the reader flags ⚠."""
    lines, flags = rank(text, prefixes(ledger))
    bad = [f for f in flags if f.startswith("⚠")]
    if bad:
        raise Refused("the rank file has lines the reader cannot use: " + "; ".join(bad))
    for k in fixed:
        if not KEY_RE.match(k):
            raise Refused(f"not a key: {k!r}")
    lined_nums = {_num(t) for t in lines}
    recs = pickable(ledger, "", lambda _x: ("unresolved", "respace reads no other repo"), rank_text="",
                    repo=repo, today=date.min)["entries"]  # keys and order only: neither reads today
    points = {r["key"] for r in recs if _num(r["id"]) not in lined_nums} | set(fixed)
    # an entry filed later has an implicit key in its band past every id read, where it sorts: no rewritten key
    # crosses one, so a respace never moves a line across where a new entry will sort
    nxt = min(max([_num(r["id"]) for r in recs] + [_num(t) for t in lines] + [0]) + 1, 999999)

    def imp(band: str, t: int, n: int) -> str:
        k = f"{band}{KEY_SEP}{t}{KEY_SEP}{n:06d}"
        return f"{k}{KEY_SEP}{repo}" if repo else k
    ranges = [(band, t) for band in sorted(set(BANDS.values()) | {"4"}) for t in range(len(TYPES))]

    def slot(k: str) -> tuple[str, int, int, bool] | None:
        """Where ``k`` lies among the implicit keys of ids past every id read: None outside every band's range of
        them, else its band, type, the highest such id whose key is not above ``k``, and whether ``k`` equals it."""
        o = key_order(k)
        for band, t in ranges:
            if key_order(imp(band, t, nxt)) <= o <= key_order(imp(band, t, 999999)):
                lo, hi = nxt, 999999  # implicit keys rise with the id: the highest at or below k
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    lo, hi = (mid, hi) if key_order(imp(band, t, mid)) <= o else (lo, mid - 1)
                return band, t, lo, imp(band, t, lo) == k
        return None
    points |= {imp(band, t, n) for band, t in ranges for n in (nxt, 999999)}
    # a line's key inside such a range lies between two later entries' keys, which are its fixed points; one equal
    # to a fixed point or to a later entry's key is itself fixed
    for k in lines.values():
        s = slot(k)
        if s and not s[3]:
            points |= {imp(s[0], s[1], s[2]), imp(s[0], s[1], s[2] + 1)}
    points |= {k for k in lines.values() if k in points or ((s := slot(k)) is not None and s[3])}
    order = sorted(points, key=key_order)
    gaps: dict[tuple[str | None, str | None], list[str]] = {}
    for k in sorted({k for k in lines.values() if k not in points}, key=key_order):
        lo = next((p for p in reversed(order) if key_order(p) < key_order(k)), None)
        hi = next((p for p in order if key_order(p) > key_order(k)), None)
        gaps.setdefault((lo, hi), []).append(k)
    new_key: dict[str, str] = {}
    for (lo, hi), ks in gaps.items():
        # a gap is rewritten only where that shortens its longest key
        new_key.update(zip(ks, _spread(lo, hi, len(ks), max(map(len, ks)))))
    changed = {t: new_key[k] for t, k in lines.items() if k in new_key and new_key[k] != k}
    if not changed:
        return text, []
    out = set_rank(text, changed)
    got, _ = rank(out)
    before = sorted(points | set(lines.values()), key=key_order)
    def rel(a: str, b: str) -> int:
        return (key_order(a) > key_order(b)) - (key_order(a) < key_order(b))
    after = {k: new_key.get(k, k) for k in before}
    # no input is known to reach this refusal: _spread() puts each key strictly inside its own gap, and set_rank()
    # has read every changed line back (tests/test_refusals.py reaches it by making _spread() answer wrongly)
    if any(rel(after[a], after[b]) != rel(a, b) for a in before for b in before) \
            or any(got[t] != new_key.get(k, k) for t, k in lines.items()):
        raise Refused("the respaced keys would not keep the file's order: nothing written")
    return out, sorted(changed, key=_num)


def components(ents: list[dict], names: Sequence[str] | None = None) -> list[dict]:
    """The connected components of ``ents`` (``entries()`` of a ledger or an archive) over their
    Blocked by ids and their Part of parent (v2.1), both directions: ``{ids, others, cross_repo}`` — the members in file order, the
    local ids they name that are not among ``ents`` (an archived or unknown entry: not a member,
    joins nothing), and the ``<repo>#TD-NNN`` ids they name, for a caller to join across repos.
    Components are in the file order of their first member. With ``names`` (``prefixes()``, v4.0), a local id
    with a prefix outside them joins nothing and is named nowhere."""
    order = [e["id"] for e in ents]
    present: dict[int, str] = {}  # by number, as pickable() reads a blocker: TD-7 is TD-007
    for t in order:
        present.setdefault(_num(t), t)
    parent = {t: t for t in order}

    def find(t: str) -> str:
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t
    named: dict[str, tuple[list[str], list[str]]] = {}
    for e in ents:
        ids = parse_blocked(e["blocked_raw"])[0] if e.get("blocked_raw") else []
        par = parse_part_of(e.get("part_of_raw"))[0]
        if par and all(_num(par) != _num(b) for b in ids if "#" not in b):
            ids = [*ids, par]  # another repo's entry is never a parent: parse_part_of() reads none
        others, xrepo = [], []
        if names is not None:
            ids = [b for b in ids if "#" in b or _prefix_of(b) in names]
        for b in ids:
            if "#" in b:
                xrepo.append(b)
            elif _num(b) in present:
                if _num(b) != _num(e["id"]):
                    parent[find(present[_num(b)])] = find(e["id"])
            else:
                others.append(b)
        named[e["id"]] = (others, xrepo)
    groups: dict[str, dict] = {}
    for t in order:
        g = groups.setdefault(find(t), {"ids": [], "others": [], "cross_repo": []})
        if t in g["ids"]:
            continue  # a repeated heading: one member
        g["ids"].append(t)
        for key, vals in zip(("others", "cross_repo"), named[t]):
            g[key].extend(v for v in vals if v not in g[key])
    return list(groups.values())


def _card_order(live: list[dict], keys: dict[str, str], lined: dict[int, str],
                parent_of: Mapping[str, str] | None = None,
                names: Sequence[str] | None = None) -> dict[str, tuple[tuple, str]]:
    """Each live entry's (sort value, card key). The card key is the best lined key among the card's
    members when any has a line, else the best implicit key; the sort value is that key, the card's
    lowest id, then the entry's place in the card — after every member it is blocked by and every
    part of it (``parent_of``: {part: parent}), else by key, then id number, then place in the file; a cycle is
    broken so among its own members."""
    out: dict[str, tuple[tuple, str]] = {}
    raw = {e["id"]: e["blocked_raw"] for e in live}
    for comp in components(live, names):
        ids = comp["ids"]
        card = min((keys[t] for t in ids if _num(t) in lined), key=key_order, default=None) \
            or min((keys[t] for t in ids), key=key_order)
        low = min(_num(t) for t in ids)
        num = {_num(t): t for t in ids}
        deps = {t: {num[_num(b)] for b in parse_blocked(raw[t] or "")[0]
                    if "#" not in b and _num(b) in num and num[_num(b)] != t
                    and (names is None or _prefix_of(b) in names)} for t in ids}
        for c, par in (parent_of or {}).items():
            if par in deps and c in deps and c != par:
                deps[par].add(c)
        at = {t: i for i, t in enumerate(ids)}  # components() gives the members in file order
        left, pos = set(ids), 0
        while left:
            ready = [t for t in left if not deps[t] & left]
            if not ready:  # a cycle: key order breaks it, among the cycles that wait on nothing outside themselves
                waits = {t: deps[t] & left for t in ids if t in left}
                ready = [t for group in _on_cycles(waits) if all(waits[t] <= set(group) for t in group) for t in group]
            nxt = min(ready, key=lambda t: (key_order(keys[t]), _num(t), at[t]))  # a full tie: file order (TD-335)
            out[nxt] = ((key_order(card), low, pos), card)
            left.discard(nxt)
            pos += 1
    return out


# ---------------------------------------------------------------------------------------------
# The board
# ---------------------------------------------------------------------------------------------

ITEM_RE = re.compile(r"^\s*-\s*\[ \]\s+(?P<text>.+)$")
# A v2 board's closed line: closing an item ticked it and appended `Closed: YYYY-MM-DD — why.` (v3.x reads it;
# a v3 item is closed by moving its file, *Edits*).
CLOSED_ITEM_RE = re.compile(r"^\s*-\s*\[[xX]\]\s+(?P<text>.+)$")
CLOSED_RE = re.compile(r"(?:^|(?<=[.?!]\s))Closed:\s*(?P<date>\d{4}-\d{2}-\d{2})\b.*$")
DUE_RE = re.compile(r"\bDue:\s*(?P<due>\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)
# Two optional TRAILING fields, in this order, after Due: —
#   … Due: YYYY-MM-DD. Answers: approve | hold. Decided: approve (YYYY-MM-DD).
# Answers: is written by whoever raised the item (`|`-separated, `\|` for a literal bar); Decided:
# only on a person's action. Both are anchored to the end of the line, start a sentence (line
# start, or after `. ` / `? ` / `! `), and are read only after the item's Due: when it has one —
# so "check Answers: yes" in an item's prose, dated or not, parses as neither field.
DECIDED_RE = re.compile(r"(?:^|(?<=[.?!]\s))Decided:\s*(?P<text>(?:(?!\bDecided:).)+?)\s*"
                        r"\((?P<date>\d{4}-\d{2}-\d{2})\)\.?\s*$")
ANSWERS_RE = re.compile(r"(?:^|(?<=[.?!]\s))Answers:\s*(?P<answers>(?:(?!\bAnswers:).)*?)"
                        r"(?:[.?!]\s+Lifts:.*|\.?\s*(?:\bDecided:.*)?)$")
# `Lifts: a | b.` (v2.3): which of a decide's answers lift the gate its Context names, after its Answers: and
# ahead of its Decided:; written only when it is not `Go` alone, so none means `Go`. What a lift does is v2.4's.
LIFTS_RE = re.compile(r"(?<=[.?!]\s)Lifts:\s*(?P<lifts>(?:(?!\b(?:Lifts|Answers):).)*?)\.?\s*(?:\bDecided:.*)?$")
END_FIELD_RE = re.compile(r"(?<=[.?!]\s)(?:Closed|Decided):")  # where a trailing field starts (v4.0)
# A reply — what the person said back on the item's own line: ` — <name>, YYYY-MM-DD: <words>`,
# after the item's Due: and ahead of its trailing Answers:/Decided:/Closed: fields, any number of
# them in a row. <name> is any short run with no comma or dash.
REPLY_TAIL_RE = re.compile(r" — (?P<by>[^\s,—][^,—]{0,39}), (?P<date>\d{4}-\d{2}-\d{2}): ")
ANSWER_SPLIT_RE = re.compile(r"\s*(?<!\\)\|\s*")
# A due date written in a shape DUE_RE cannot read (2026-9-5, 2026-02-30, "Due 2026-09-05"
# without the colon). Only a DATE-SHAPED token counts, so prose about the field is never one.
DUE_ATTEMPT_RE = re.compile(r"\bDue:?\s*(?P<raw>\d{1,4}[-/.]\d{1,2}(?:[-/.]\d{1,4})?)\b", re.IGNORECASE)
# An item's KIND — one optional word before its date, `- [ ] decide 2026-09-27 (…)`. Only a word
# followed by a date is a kind, so prose that happens to start with "act" is not.
KINDS = ("decide", "act", "look", "watch", "fyi")
KIND_RE = re.compile(r"^(?P<kind>decide|act|look|watch|fyi)\s+(?=\d{4}-\d{2}-\d{2}\b)", re.IGNORECASE)
# At most one answer's label ends in " (default)" — the asker's recommendation.
DEFAULT_MARK_RE = re.compile(r"\s*\(default\)$", re.IGNORECASE)
# An answer may say what it leads to after its first " — ": `<label> (default) — <consequence>`.
CONSEQUENCE_SEP = " — "
# A live look's (a `look`'s) answers, in exactly these words, so a tool can draw the same two buttons.
LIVE_LOOK_ANSWERS = ("Works", "Not right: <what>")
# The second of them is a FORM, its slot the person's words: offered as `Not right:` alone or with
# one `<…>` placeholder. `Not right: wrong repo` is a complete answer, not the form.
NOT_RIGHT = "Not right:"
NOT_RIGHT_FORM_RE = re.compile(r"Not right:\s*(?:<[^<>]*>)?")  # kept as a name (v2.8 reads FORM_RE)
# Any offered answer whose label is `<head>:` alone or with one `<…>` placeholder is a FORM (v2.8): its slot is
# the person's words. The head holds no `:`, `<` or `>` and starts with no whitespace; it compares in any case.
FORM_RE = re.compile(r"(?P<head>[^:<>\s][^:<>]*?)\s*:\s*(?:<[^<>]*>)?")
PLACEHOLDER_RE = re.compile(r"<[^<>]*>")
# An item's bold head: its first `**…**` run, the line's title where it has one.
BOLD_RE = re.compile(r"\*\*(?P<bold>.+?)\*\*")
# The head: `[kind] YYYY-MM-DD (session <name> on <host>…)`, name and host optionally backticked.
# Boards also write `(session `ab12cd34` / `worker-2` on host, branch x)`: the session is the
# first name, the host the first word after ` on ` anywhere inside the parentheses.
HEAD_RE = re.compile(r"^(?:[A-Za-z]+\s+)?\d{4}-\d{2}-\d{2}\s*\(session\s+`?(?P<session>[^\s`,;)]+)`?(?P<rest>[^)]*)")
HEAD_HOST_RE = re.compile(r"\bon\s+`?([^\s`,;)]+)")
CONTEXT_RE = re.compile(r"\bContext:\s*(?P<ctx>.*?)(?=\s+(?:Parts|Doer|Due|Hide until|Answers|Lifts|Decided|Closed):|$)")
# `Parts: TD-15, TD-16.` (v2.3): the parts of the parent a decide's Context names that the question asks about,
# right after Context: and ahead of Due:. Its ids are no Context refs. What a lift does with them is v2.4's.
PARTS_RE = re.compile(r"\s+Parts:\s*(?P<ids>.*?)(?=\s+(?:Doer|Due|Hide until|Answers|Lifts|Decided|Closed):|$)")
# `Hide until: D.` (v2.3): the item is left out of what needs the person until D, its Due: untouched. It
# starts a sentence and is read only after the item's Due:, or after its Context: when it has none (an fyi).
HIDE_RE = re.compile(r"(?:^|(?<=[.?!]\s))Hide until:\s*(?P<date>\d{4}-\d{2}-\d{2})\b")
HIDE_KEY_RE = re.compile(r"\s*\bHide until:\s*\d{4}-\d{2}-\d{2}\b\.?")  # what item_key strips, as it strips Due:
# A TD ref in prose (v2.4): `<repo>#TD-n` with the repo as XREPO_ITEM_RE has it, read only at the
# start or after whitespace, ASCII punctuation other than `/ . - @ : # _ \`, or a typographic dash or
# quote (REF_BEFORE), and not a repo whose first component is a `TD-n`; or a bare `TD-n` with no `#`
# before it. Anything else before a repo (a letter, a combining mark, a zero-width character, a path
# or URL) makes it the tail of a longer word, so a bad repo is no ref at all, never a shorter one.
REF_BEFORE = "\\s!\"$&'()*+,;<=>?\\[\\]^`{|}~—–“”‘’«»…"
@functools.lru_cache(maxsize=64)
def _ref_compiled(bare: str) -> re.Pattern:
    return re.compile(rf"(?<![^{REF_BEFORE}])(?!{bare}[/#]){REPO}#{ID_SHAPE}|(?<!#){bare}")


def _ref_re() -> re.Pattern:
    """A ref in prose: ``<repo>#<id>`` by shape, or a bare id with ``TD`` or one of the scope's names (v4.0)."""
    return _ref_compiled(_bare_id())


# A `Parts:` field holds only ids, so they are read by shape (v4.0).
PARTS_REF_RE = re.compile(rf"(?<![^{REF_BEFORE}]){REPO}#{ID_SHAPE}|(?<![#A-Z]){ID_SHAPE}")
REF_PR_RE = re.compile(r"\bPRs?\s*#\d+(?:\s*(?:/|,|&|and)\s*#\d+)*")  # PR #12 · PRs #12/#13 · PR #12, #13
REF_BRANCH_RE = re.compile(r"^(?P<said>branch\s+)?`?(?P<name>[A-Za-z0-9][\w./-]*)`?$")
REF_FILE_RE = re.compile(r"\.\w{1,5}$")  # docs/plans/x.md is a path, not a branch


def _trailer(text: str) -> str:
    """The part of an item the trailing fields may live in: after its Due:, if any."""
    m = DUE_RE.search(text)
    return text[m.end():] if m else text


def _raw_answers(text: str) -> list[str]:
    m = ANSWERS_RE.search(_trailer(text))
    if not m:
        return []
    parts = (a.replace("\\|", "|").strip() for a in ANSWER_SPLIT_RE.split(m.group("answers")))
    return [a for a in parts if a]


def split_answer(answer: str) -> tuple[str, str, bool]:
    """One written answer as (label, consequence, marked): split on its first ` — ` (a
    dashless answer is all label, its consequence ""), the ` (default)` mark read and
    stripped at the label's end — or at the answer's very end, where a whole answer was
    marked before v1.3."""
    label, sep, cons = answer.partition(CONSEQUENCE_SEP)
    label, cons = label.strip(), cons.strip()
    if not sep and label.endswith(CONSEQUENCE_SEP.rstrip()):
        label = label[: -len(CONSEQUENCE_SEP.rstrip())].rstrip() or label  # `B —`: an empty consequence
    marked = bool(DEFAULT_MARK_RE.search(label))
    if marked:
        label = DEFAULT_MARK_RE.sub("", label) or label
    elif sep and DEFAULT_MARK_RE.search(cons):
        marked, cons = True, DEFAULT_MARK_RE.sub("", cons)
    return label, cons, marked


def parse_answers(text: str) -> list[str]:
    """The item's `Answers:` labels, in order, any ` (default)` mark stripped and any
    ` — <consequence>` left out (parse_consequences); [] when none."""
    return [split_answer(a)[0] for a in _raw_answers(text)]


def parse_consequences(text: str) -> list[str]:
    """What each of the item's answers leads to, parallel to parse_answers(): the text after
    its first ` — `, "" for an answer that says none."""
    return [split_answer(a)[1] for a in _raw_answers(text)]


def parse_default(text: str) -> str | None:
    """The label marked ` (default)`, without the mark; None when no answer is marked, or
    more than one is (no single recommendation to show)."""
    marked = [label for label, _, m in map(split_answer, _raw_answers(text)) if m]
    return marked[0] if len(marked) == 1 and marked[0] else None


# A person's name (v2.3, target design §3.1): dot-separated runs of letters, digits, `_` and `-`, compared
# case-insensitively. `People:` lists them; `Decided: <label> (by <person>) (D).` records who answered.
PERSON = r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
PERSON_RE = re.compile(PERSON)
DECIDED_BY_RE = re.compile(r"^(?P<label>.*\S)\s+\(by (?P<by>" + PERSON + r")\)$")
PEOPLE_RE = re.compile(r"^People:(?P<names>.*)$")
CONTEXT_ANY_GATE_RE = re.compile(r"\b(?:decision \(" + PERSON + r"\)|event \([A-Za-z0-9][\w.-]*\))")  # a gate the Context names (v2.3: its one entry)
CONTEXT_GATE_RE = re.compile(r"\bdecision \((?P<person>" + PERSON + r")\)")


def _decided_parts(text: str) -> tuple[str, str | None, date] | None:
    """(label, by, date) of the item's `Decided:` field, or None (absent or a bad date). Only a final
    `(by <person>)` before the date, `<person>` in the person grammar, is split off as `by` (v2.3)."""
    m = DECIDED_RE.search(_trailer(text))
    if not m:
        return None
    try:
        day = datetime.strptime(m.group("date"), "%Y-%m-%d").date()  # noqa: DTZ007  # a civil date, as Due:
    except ValueError:
        return None
    b = DECIDED_BY_RE.match(m.group("text"))
    return (b.group("label"), b.group("by"), day) if b else (m.group("text"), None, day)


def parse_decided(text: str) -> tuple[str, date] | None:
    """The item's `Decided: <label> [(by <person>)] (YYYY-MM-DD)` field as (label, date), or None (absent or
    a bad date). The label is the answer alone: a final `(by <person>)` is parse_decided_by()'s (v2.3)."""
    got = _decided_parts(text)
    return (got[0], got[2]) if got else None


def parse_decided_by(text: str) -> str | None:
    """Who gave the item's `Decided:` answer — its final `(by <person>)` (v2.3) — or None."""
    got = _decided_parts(text)
    return got[1] if got else None


def is_person(name: object) -> bool:
    """Whether `name` is a person's name in the person grammar (v2.3)."""
    return isinstance(name, str) and PERSON_RE.fullmatch(name) is not None


def _a_board(board: object, what: str) -> "Board":
    """``board`` when it is a ``Board``; else ``Refused`` (v3.0: a board's readers take a ``Board``, read by
    ``load_board()``, and no text)."""
    if not isinstance(board, Board):
        raise Refused(f"{what} takes a Board, read by load_board(), not {type(board).__name__} (v3.0 removed the "
                      "text form)")
    return board


def _preamble(board: Board) -> tuple[str, bool]:
    """(the preamble's text, whether every line of it is preamble) of a ``Board`` (v3.0: `README.md` on a board
    read from a directory, every line of it; the text before the first item on one read from a file, read only
    above its first item)."""
    return board.preamble, board.form == "dir"


def _preamble_path(board: Board) -> str:
    """The path a ``Board``'s preamble problems are named under: `README.md` on a board read from a directory,
    else ``Board.path``'s basename."""
    return BOARD_README if board.form == "dir" else str(board.path).rstrip("/").rsplit("/", 1)[-1]


def _people_line(content: str, every: bool = False) -> tuple[int, str] | None:
    """(1-based line, names text) of the board's first `People:` line above its first item (``every``: on any
    line), or None."""
    for n, ln in enumerate(content.splitlines(), start=1):
        if ANY_ITEM_RE.match(ln) and not every:
            return None
        m = PEOPLE_RE.match(ln.rstrip())
        if m:
            return n, m.group("names")
    return None


def board_people(content: Board) -> list[str] | None:
    """The names the board's `People:` preamble line lists (v2.3), as written, in order — or None when
    it has none. The line is read only above the board's first item; its names are comma-separated.
    A name outside the person grammar, a duplicate or an empty list is returned as it stands, for
    board_problems() to flag; compare names case-insensitively. It takes a ``Board`` (v3.0), read from its
    preamble: every line of `README.md` on a board read from a directory."""
    got = _people_line(*_preamble(_a_board(content, "board_people()")))
    if got is None:
        return None
    return [n.strip() for n in got[1].split(",")] if got[1].strip() else []


def reply_span(text: str) -> tuple[int, int] | None:
    """(start, end) of the item's reply tails, or None: from the first ` — <name>, <date>: `
    after its Due: to its trailing Answers:/Decided:/Closed: fields, or the line's end. Read
    only after the Due: — prose shaped like a reply before it is the item's own."""
    due = DUE_RE.search(text)  # the item's own Due: is its first, as _trailer reads it — a reply may name one
    m = REPLY_TAIL_RE.search(text, due.end() if due else 0)
    if m is None:
        return None
    ends = [f.start() for f in (r.search(text, m.end()) for r in (ANSWERS_RE, DECIDED_RE, CLOSED_RE)) if f]  # a Lifts: follows Answers:
    end = min(ends) if ends else len(text)
    return m.start(), m.start() + len(text[m.start():end].rstrip())


def _hide_match(text: str) -> re.Match | None:
    """The item's `Hide until:` field as the reader finds it: after its Due:, or after its Context: when it
    has none, and ahead of its replies; None when it has none."""
    due = DUE_RE.search(text)
    if due:
        start = due.end()
    else:
        c = CONTEXT_RE.search(text)
        if c is None:
            return None
        start = c.start()
    # it ends at the first reply or trailing field: an answer's, a Decided: text's or a reply's words are no field
    span = reply_span(text)
    ends = [f.start() for f in (r.search(text, start) for r in (ANSWERS_RE, DECIDED_RE, CLOSED_RE)) if f]
    end = min([*ends, *([span[0]] if span else []), len(text)])
    return HIDE_RE.search(text, start, end)


def parse_lifts(text: str) -> list[str] | None:
    """The labels of the item's `Lifts:` field (v2.3), `\\|` read as a bar, or None when it has none (which
    means `Go`). Read as Answers: is, in the trailer after its Due:."""
    trailer = _trailer(text)
    a = ANSWERS_RE.search(trailer)
    if not a:
        return None  # it follows Answers: — a reply's or a Decided: text's words are never the field
    d = DECIDED_RE.search(trailer, a.start())
    m = LIFTS_RE.search(trailer[: d.start()] if d else trailer, a.start())
    if not m:
        return None
    parts = (a.replace("\\|", "|").strip() for a in ANSWER_SPLIT_RE.split(m.group("lifts")))
    return [a for a in parts if a]


def parse_parts(text: str) -> list[str]:
    """The ids of the item's `Parts:` field (v2.3), in order, each once, or [] when it has none: every
    `TD-NNN` (or `<repo>#TD-NNN`) in it. It is read only where the item's Context: ends, as its next field, and
    never inside a reply's words."""
    c = CONTEXT_RE.search(text)
    m = PARTS_RE.match(text, c.end()) if c else None
    span = reply_span(text)
    if m and span and span[0] <= m.start("ids") < span[1]:
        m = None
    out: list[str] = []
    for x in PARTS_REF_RE.finditer(m.group("ids") if m else ""):
        if ref_key(x.group(0)) not in {ref_key(o) for o in out}:
            out.append(x.group(0))
    return out


# `Doer: <repo>.` or `Doer: team <team>.` (v2.8): who should do an act's step, right after the Context (and a
# `Parts:` there), ahead of Due:. A team is a person's name after the word `team`; a doer's repo never ends in `.`.
DOER_RE = re.compile(r"\s+Doer:\s*")
DOER_TEAM_RE = re.compile(r"team[ \t]+(?P<name>" + PERSON + r")")


def doer_value(value: str) -> tuple[str, str] | None:
    """``("repo" | "team", name)`` for a doer's value as the field holds it (no final period), or None when it
    does not read: `team`, spaces or tabs, and a person's name; else a repo not ending in `.`."""
    m = DOER_TEAM_RE.fullmatch(value)
    if m:
        return "team", m.group("name")
    if REPO_RE.fullmatch(value) and not value.endswith("."):
        return "repo", value
    return None


def parse_doer(text: str) -> tuple[str, str, str] | None:
    """The item's `Doer:` (v2.8) as ``(kind, name, text)``: kind ``repo`` or ``team``, the name and the value as
    they stand on the line (its ends' whitespace and one final `.` taken off), or None: no `Doer:` where the
    Context (or the `Parts:` that follows it) ends, or a value that does not read. Never read inside a reply's
    words; read on any kind (``item_file_problem()`` faults it on all but an act, v3.0)."""
    c = CONTEXT_RE.search(text)
    if c is None:
        return None
    at = c.end()
    p = PARTS_RE.match(text, at)
    if p:
        at = p.end()
    m = DOER_RE.match(text, at)
    if m is None:
        return None
    start = m.end()
    span = reply_span(text)
    if span and span[0] <= start < span[1]:
        return None
    nxt = GATE_FIELD_RE.search(text, start)
    ends = [len(text), *([nxt.start()] if nxt else []), *([span[0]] if span and span[0] >= start else [])]
    value = text[start:min(ends)].strip()
    if value.endswith("."):
        value = value[:-1]
    got = doer_value(value)
    return (got[0], got[1], value) if got else None


def parse_hide_until(text: str) -> date | None:
    """The item's `Hide until:` date, or None: none, or not a date."""
    m = _hide_match(text)
    try:
        return date.fromisoformat(m.group("date")) if m else None
    except ValueError:
        return None


def parse_replies(text: str) -> list[tuple[str, str, str]]:
    """The item's replies in order, each (by, YYYY-MM-DD, words); [] when it has none."""
    span = reply_span(text)
    if span is None:
        return []
    tails = text[span[0]:span[1]]
    marks = list(REPLY_TAIL_RE.finditer(tails))
    return [(m.group("by"), m.group("date"), tails[m.end():(nxt.start() if nxt else len(tails))].strip())
            for m, nxt in zip(marks, [*marks[1:], None])]


@dataclass
class BoardItem:
    due: date | None
    line: int = 0  # a v2 item's 1-based line in its board file; 0 for an item file
    answers: list[str] = field(default_factory=list)  # the labels
    default: str | None = None  # the label marked ` (default)`
    consequences: list[str] = field(default_factory=list)  # parallel to answers; "" for none
    # A decided item is NOT done: it stays on the board, and stays due, until whoever acts on
    # it closes it — but it is no longer the person's to-do.
    decided: tuple[str, date] | None = None
    decided_by: str | None = None  # who gave the `Decided` answer, its `by <person>` (v2.3)
    bad_due: str | None = None  # the text after "Due:" when it is not a date
    kind: str | None = None  # decide | act | look | watch | fyi, or None when unmarked
    fyi_due: bool = False  # an fyi item that carries a Due: anyway — ignored, and flagged
    # The item's detail block. An item file's is its body: the lines between its header block and its `**Log:**`
    # (or its end), the blank ones at either end dropped. A v2 item's is the lines under it indented deeper than
    # its `-`, common indent removed. An edit leaves it as it is: an item file's fields are in its header and its
    # replies in its Log, a v2 item's both on its one line.
    detail: list[str] = field(default_factory=list)
    hide_until: date | None = None  # `Hide until:` (v2.3): left out of what needs the person until then
    lifts: list[str] | None = None  # `Lifts:` (v2.3): the answers that lift; None means `Go`
    parts: list[str] = field(default_factory=list)  # `Parts:` (v2.3): the parts a parent's question asks about
    doer: tuple[str, str, str] | None = None  # `Doer:` (v2.8): (kind, name, text), who should do an act's step
    scope: str | None = None  # `Scope` (v3.4): the kind of decision a decide is; None when absent or no name
    decided_delegate: str | None = None  # (v3.4) the delegate who wrote a delegated `Decided`; None otherwise
    decided_scope: str | None = None  # (v3.4) the scope a delegated `Decided` names; None otherwise
    # v3.0's fields, filled for either form: parse_item() reads an item file's, and the v2 reader (_v2_fill()) a v2
    # item's from its one line, all but `path`, which stays "".
    id: str | None = None  # `YYYY-MM-DD-<8 hex>`: from the file's name, None when it is no id; a v2 item's is made
    # from its date and its item_key(), None with no readable date
    path: str = ""  # the file's path relative to the board's directory; "" for a v2 item
    words: str = ""  # the item's words: an item file's heading, a v2 line less its prefix, fields and replies
    added: date | None = None  # `Added`, a day; None when absent or no day
    session: str | None = None  # `Session`'s name, None for none
    host: str | None = None  # `Session`'s host, after its ` on `
    context: str | None = None  # `Context`'s value; None when it has none
    closed: tuple[date | None, str | None] | None = None  # (date, why) of `Closed`; None while open
    replies: list[tuple[str, str, str]] = field(default_factory=list)  # (by, YYYY-MM-DD, words): the Log's, or a v2 line's
    # An item file's header fields, every one as written, in order; a v2 line's as its split file's header has them.
    fields: list[tuple[str, str]] = field(default_factory=list)
    raw: str = ""  # an item file's text as read, every byte; a v2 item's line as written, without its detail
    # A v2 item's detail block as its file indents it (each line right-trimmed, no indent cut), for show_board()
    # (v3.0, B3); [] for an item file, whose detail is at column 0.
    detail_source: list[str] = field(default_factory=list)

    def hidden(self, today: date) -> bool:
        """Left out of what needs the person today: a `Hide until:` still ahead. A decided item is a session's
        work order and is never hidden."""
        return self.hide_until is not None and self.decided is None and today < self.hide_until

    @property
    def todo(self) -> bool:
        """The person's to-do: decide, act, look, or unmarked."""
        return self.kind not in ("watch", "fyi")

    @property
    def waiting_on(self) -> str:
        """Who the item waits on: a decided item is a work order, no longer the person's."""
        return "session" if self.decided else "person"

    def overdue_days(self, today: date) -> int | None:
        """Days at-or-past due (0 = due today); None if no due date or not yet due."""
        if self.due is None or self.due > today:
            return None
        return (today - self.due).days


def item_key(line: str) -> str:
    """An item line with what an edit may change taken out — the tick, the Closed:, Decided: and
    Due: fields and `Hide until:` (v2.3; an edit may also end the sentence before them) and its reply tails — so the open
    and the closed copy of one item, or a snoozed or replied-to one, compare equal.

    Indentation is kept (a re-indented line is not an edit), and a collision needs the whole
    `date (session …) — text` equal. **Part of the format:** consumers persist keys derived from
    this text, so a change to what it returns for a given line is a major version."""
    line = re.sub(r"^(\s*-\s*)\[[ xX]\]", r"\1[ ]", line)
    line = re.sub(r"\s*" + CLOSED_RE.pattern, "", line)
    line = re.sub(r"\s*" + DECIDED_RE.pattern, "", line)
    span = reply_span(line)
    if span:
        line = line[: span[0]] + line[span[1]:]
    line = HIDE_KEY_RE.sub("", line)  # v2.3: a hide moves no key (the one exception to the rule above)
    line = re.sub(r"\s*(?:" + DUE_RE.pattern + r")\.?", "", line, flags=re.IGNORECASE)
    return line.rstrip(" .")


# A v2 line's prefix (v3.0): the tick, an optional word before a date, an optional date, then right after the date
# an optional one head of a form the format writes, then an optional ` — `. What follows it is the words' source.
ITEM_PREFIX_RE = re.compile(r"^\s*-\s*\[[ xX]\]\s+(?:[A-Za-z]+\s+(?=\d{4}-\d{2}-\d{2}\b))?"
                            r"(?:\d{4}-\d{2}-\d{2}\b(?:\s*\((?:n/a|person|session\s[^)]*)\))?)?(?:\s*—\s)?")


def _doer_span(text: str) -> tuple[int, int, str] | None:
    """(start, end, value as written) of a v2 line's `Doer:` field as ``parse_doer()`` finds it, or None."""
    c = CONTEXT_RE.search(text)
    if c is None:
        return None
    at = c.end()
    p = PARTS_RE.match(text, at)
    if p:
        at = p.end()
    m = DOER_RE.match(text, at)
    if m is None:
        return None
    start = m.end()
    span = reply_span(text)
    if span and span[0] <= start < span[1]:
        return None
    nxt = GATE_FIELD_RE.search(text, start)
    end = min([len(text), *([nxt.start()] if nxt else []), *([span[0]] if span and span[0] >= start else [])])
    return m.start(), end, text[start:end]


def _no_period(value: str) -> str:
    """A field's value as a header holds it: trimmed, its one final `.` dropped."""
    value = value.strip()
    return value[:-1].rstrip() if value.endswith(".") else value


def _v2_read(line: str) -> dict:
    """What v3.0 reads of a v2 item line (open or closed) beyond today's fields, read from the line as written:
    its ``words`` (``item_words()``), ``fields`` (the header fields its split file carries, in order), ``added``,
    ``id``, ``session``, ``host``, ``context`` (read with its replies cut), ``replies``, ``closed`` (a closed
    line's ``(date, why)``, ``(None, None)`` with no readable `Closed:` date; None for an open line) and ``raw``."""
    m = ITEM_RE.match(line) or CLOSED_ITEM_RE.match(line)
    if m is None:
        return {"words": "", "fields": [], "added": None, "id": None, "session": None, "host": None,
                "context": None, "replies": [], "closed": None, "raw": line}
    t = m.group("text").strip()
    is_closed = ITEM_RE.match(line) is None
    pm = ITEM_PREFIX_RE.match(line)
    pfx = min(max(0, pm.end() - m.start("text")), len(t)) if pm else 0
    spans: list[tuple[int, int]] = []
    found: dict[str, str] = {}

    def dot(end: int, text: str) -> int:
        return end + 1 if text[end:end + 1] == "." else end
    r, closed = t, None
    if is_closed:
        closed = (None, None)
        c = CLOSED_RE.search(t)
        if c:
            r = t[: c.start()].rstrip()
            day, de = c.group("date"), c.end("date")
            if t[de:].startswith(CONSEQUENCE_SEP):
                end, why = len(t), _no_period(t[de + len(CONSEQUENCE_SEP):]) or None
            else:
                end, why = dot(de, t), None
            spans.append((c.start(), end))
            if _real_day(day):
                closed = (date.fromisoformat(day), why)
                found["Closed"] = day + (f"{CONSEQUENCE_SEP}{why}" if why else "")
            else:
                found["Closed"] = _no_period(t[c.start("date"):end])
    rs = reply_span(r)
    if rs:
        spans.append(rs)
    body = _gate_body(r)
    cm = CONTEXT_RE.search(body)
    context = None
    if cm:
        context = _no_period(cm.group("ctx"))
        shift = (rs[1] - rs[0]) if rs else 0

        def at(p: int) -> int:
            return p + shift if rs and p > rs[0] else p
        spans.append((at(cm.start()), at(cm.end())))
        found["Context"] = context
    c0 = CONTEXT_RE.search(r)
    pm2 = PARTS_RE.match(r, c0.end()) if c0 else None
    if pm2 and not (rs and rs[0] <= pm2.start("ids") < rs[1]):
        spans.append((pm2.start(), pm2.end()))
    parts = parse_parts(r)
    if parts:
        found["Parts"] = ", ".join(parts)
    ds = _doer_span(r)
    if ds:
        v = ds[2].strip()
        if v.endswith(".") and not v[:-1].endswith((" ", "\t")):
            v = v[:-1]
        if v.strip(" \t."):
            spans.append((ds[0], ds[1]))
            found["Doer"] = v
    dm = DUE_RE.search(r)
    if dm and _real_day(dm.group("due")):
        spans.append((dm.start(), dot(dm.end(), r)))
        found["Due"] = dm.group("due")
    elif am := DUE_ATTEMPT_RE.search(r):
        spans.append((am.start(), dot(am.end(), r)))
        found["Due"] = am.group("raw")
    hm = _hide_match(r)
    if hm:
        spans.append((hm.start(), dot(hm.end(), r)))
        found["Hide until"] = hm.group("date")
    tr = _trailer(r)
    ts = len(r) - len(tr)
    a = ANSWERS_RE.search(tr)
    if a:
        spans.append((ts + a.start(), dot(ts + a.end("answers"), r)))
        if a.group("answers").strip():
            found["Answers"] = a.group("answers").strip()
        d = DECIDED_RE.search(tr, a.start())
        lm = LIFTS_RE.search(tr[: d.start()] if d else tr, a.start())
        if lm:
            spans.append((ts + lm.start(), dot(ts + lm.end("lifts"), r)))
            if lm.group("lifts").strip():
                found["Lifts"] = lm.group("lifts").strip()
    dd = DECIDED_RE.search(tr)
    if dd:
        spans.append((ts + dd.start(), ts + dd.end()))
        got = _decided_parts(r)
        found["Decided"] = (f"{got[2].isoformat()}{f' by {got[1]}' if got[1] else ''}{CONSEQUENCE_SEP}{got[0]}"
                            if got else _no_period(tr[dd.start("text"):]))
    cuts = sorted((max(s, pfx), e) for s, e in spans if e > max(s, pfx))
    pieces, pos = [], pfx
    for s, e in cuts:
        if s > pos:
            pieces.append(t[pos:s])
        pos = max(pos, e)
    pieces.append(t[pos:])
    words = " ".join(w for p in pieces for w in [" ".join(p.split())] if w)
    km = KIND_RE.match(r)
    if km:
        found["Kind"] = km.group("kind").lower()
    dm2 = ITEM_DATE_RE.match(t)
    added = date.fromisoformat(dm2.group(1)) if dm2 and _real_day(dm2.group(1)) else None
    if added:
        found["Added"] = added.isoformat()
    session, host = item_head(r)
    if session:
        found["Session"] = f"{session} on {host}" if host else session
    return {"words": words, "fields": [(n, found[n]) for n in ITEM_FIELDS if n in found], "added": added,
            "id": f"{added.isoformat()}-{key_id(item_key('- [ ] ' + t))}" if added else None,
            "session": session, "host": host, "context": context, "replies": parse_replies(r), "closed": closed,
            "raw": line}


def item_words(line: str) -> str:
    """A v2 item line's words (v3.0, SPEC *Reading a board*): every piece of the line after its prefix
    (``ITEM_PREFIX_RE``) outside the spans its fields and replies are read from, a field's span with the `.` ending
    it, each piece trimmed and its runs of whitespace collapsed, joined by one space. A closed line is read as
    written, its `Closed:` among its fields."""
    return _v2_read(line)["words"]


def _closed_lines(content: str) -> list[str]:
    """A v2 board's closed (`- [x]`) item lines (v3.0: private; ``closed_items()`` before it)."""
    return [ln for ln in content.splitlines() if CLOSED_ITEM_RE.match(ln)]


def parse_closed_items(content: str) -> list[BoardItem]:
    """The board's (or its archive's) closed items, in order, each read as parse_board() reads an open one
    (v2.4): its trailing `Closed:` field cut first, since the fields before it are anchored at the line's
    end. Each keeps its 1-based line and its detail block. Its ``raw``, ``closed``, ``fields``, ``words`` and
    ``context`` (v3.0) are read from the `- [x]` line as written."""
    lines = content.splitlines()
    shown = []
    for ln in lines:
        m = CLOSED_ITEM_RE.match(ln)
        if m is None:
            shown.append("" if ANY_ITEM_RE.match(ln) else ln)  # an open item is not read here; its line stays
            continue
        c = CLOSED_RE.search(m.group("text"))
        text = (m.group("text")[: c.start()] if c else m.group("text")).rstrip()
        shown.append(f"{ln[: m.start('text')].replace('[x]', '[ ]').replace('[X]', '[ ]')}{text}" if text else "")
    got = parse_board("\n".join(shown), warn=False)
    for it in got:
        _v2_fill(it, lines[it.line - 1])
    return got


def _v2_text(line: str) -> str:
    """A v2 item line's text after its tick, a closed line's trailing `Closed:` field cut, trimmed: what the v2
    readers parse its `Due:`, answers and replies from."""
    m = ITEM_RE.match(line) or CLOSED_ITEM_RE.match(line)
    if m is None:
        return line.strip()
    t = m.group("text")
    c = CLOSED_RE.search(t) if CLOSED_ITEM_RE.match(line) else None
    return (t[: c.start()] if c else t).strip()


def _v2_fill(it: BoardItem, line: str) -> BoardItem:
    """``it``'s v3.0 fields, read from its line as written (``_v2_read()``)."""
    r = _v2_read(line)
    for k in ("words", "fields", "added", "id", "session", "host", "context", "replies", "closed", "raw"):
        setattr(it, k, r[k])
    return it


# The answers that only keep a gate waiting (v2.4): they never lift, and an item whose Context names
# exactly one gate is closed by one (SPEC *Closing on the answer*).
WAITING_ONLY = ("keep waiting", "not yet")
NOT_YET_DAYS = 30  # how long a *Not yet* holds a gate waiting (v4.0, SPEC *What waits on a person*)
ANSWERED_BY_RE = re.compile(r"^Answered by:(?P<value>.*)$")
ANSWERED_BY = ("owner", "any")  # who may give a lifting answer on the board; absent means owner


def waiting_only(label: object) -> bool:
    """Whether ``label`` is one of the two waiting-only answers, `Keep waiting` and `Not yet`, compared
    case-insensitively (v2.4)."""
    return isinstance(label, str) and " ".join(label.split()).rstrip(".").lower() in WAITING_ONLY


def _answered_by_line(content: str, every: bool = False) -> tuple[int, str] | None:
    for n, ln in enumerate(content.splitlines(), start=1):
        if ANY_ITEM_RE.match(ln) and not every:
            return None
        m = ANSWERED_BY_RE.match(ln.rstrip())
        if m:
            return n, m.group("value")
    return None


def answered_by(content: Board) -> str | None:
    """The board's `Answered by:` preamble line (v2.4), its value stripped as written, or None when it has
    none (which means `owner`). Read only above the board's first item; a value other than `owner` or
    `any` (in any case) is returned as it stands, for board_problems() to flag. It takes a ``Board`` (v3.0),
    read from its preamble, as board_people() reads one."""
    got = _answered_by_line(*_preamble(_a_board(content, "answered_by()")))
    return got[1].strip() if got else None


def _as_item(item: BoardItem | str) -> BoardItem:
    """``item`` as the BoardItem a reader judges (v3.0, D7): a BoardItem as given, an item file's text through
    ``parse_item()``; refused (``Refused``) for any other string, a v2 line among them."""
    if isinstance(item, BoardItem):
        return item
    if isinstance(item, str) and _item_layout(item) is not None:
        return parse_item(item)
    raise Refused("not an item file: an item is a BoardItem or an item file's text (v3.0; a v2 line is read "
                  "through load_board())")


def _item_gate(item: BoardItem | str) -> tuple[str | None, str | None]:
    """(the one entry ref, the one gate) an item's Context names, each None when it names none or more
    than one. A BoardItem (v3.0) is read from its ``context``; an item file's text through ``parse_item()``."""
    return _context_gate(_as_item(item).context or "")


def _context_gate(ctx: str) -> tuple[str | None, str | None]:
    """(the one entry ref, the one gate) a bare Context value names (v3.0: an item file's header value, or a
    v2 line's Context words), each None when it names none or more than one."""
    refs = list(dict.fromkeys(ref_key(x.group(0)) for x in _ref_re().finditer(ctx)))
    gates = _context_gates(ctx)
    ref = next((x.group(0) for x in _ref_re().finditer(ctx)), None) if len(refs) == 1 else None
    return ref, gates[0] if len(gates) == 1 else None


def _context_gates(ctx: str) -> list[str]:
    """Every distinct gate a bare Context value names, each once, in order, its spaces collapsed."""
    return list(dict.fromkeys(" ".join(g.group(0).split()) for g in CONTEXT_ANY_GATE_RE.finditer(ctx)))


def _lifting(label: str, lifts: list[str] | None, offered: Sequence[str]) -> bool:
    """Whether ``label`` lifts: one of the item's `Lifts:` (`Go` when it has none), compared
    case-insensitively, or (v2.8) a fill of a form among ``offered`` (the item's answers) that `Lifts:` lists;
    never a waiting-only answer. An answer naming a form's head with no words fills nothing here."""
    if waiting_only(label):
        return False
    listed = {" ".join(x.split()).lower() for x in (lifts or ["Go"])}
    if " ".join(label.split()).lower() in listed:
        return True
    try:
        got = _form_filled(label, offered)
    except Refused:
        return False
    return got is not None and " ".join(_labels(offered)[got[0]].split()).lower() in listed


def closes(item: BoardItem | str, label: str, entries_after: Mapping[str, str]) -> bool:
    """Whether answering ``label`` on ``item`` (a BoardItem or an item file's text) closes it in the same
    write (v2.4, SPEC *Closing on the answer*): on an item whose Context names exactly one gate, a waiting-only
    answer, and a lifting one when the Context also names exactly one entry, this repo's (a bare ``TD-n``), and nothing listed still
    carries the gate after the write — neither that entry nor any `Parts:` id, read from ``entries_after`` (id to
    text; an id it lacks carries nothing). With no gate, or two or more, no answer closes it. Any other answer is a
    work order and leaves it open. A BoardItem, or an item file's text (v3.0, D7's one rule), is read from its fields; any other string, a v2 line among them, is refused."""
    got = _as_item(item)
    with prefixed({_prefix_of(k) for k in entries_after if _is_id(k)} | _spelled_names(entries_after.values())):
        ref, gate = _item_gate(got)
    lifts, offered, parts = got.lifts, got.answers, got.parts
    if gate is None:
        return False
    if waiting_only(label):
        return True
    if ref is None or "#" in ref or not _lifting(label, lifts, offered):
        return False
    by_num = {_num(k): v for k, v in entries_after.items() if _is_id(k)}
    return not any(_carried(by_num.get(_num(x)), gate) for x in [ref, *parts] if "#" not in x)


def detail_block(lines: list[str], lineno: int) -> list[str]:
    """The detail block under the item on 1-based line `lineno` — the run of lines right after it
    indented deeper than its `-`, ended by a blank line, a line no deeper than the item, or another
    item. Returned with the block's common indent removed, so its own nesting survives."""
    block = _detail_source(lines, lineno)
    cut = min(len(b) - len(b.lstrip()) for b in block) if block else 0
    return [b[cut:] for b in block]


def _detail_source(lines: list[str], lineno: int) -> list[str]:
    """The detail block under the item on 1-based line `lineno` as its file indents it (v3.0): each line
    right-trimmed, its indent kept; detail_block() cuts the block's common indent from these."""
    indent = len(lines[lineno - 1]) - len(lines[lineno - 1].lstrip())
    block = []
    for ln in lines[lineno:]:
        if not ln.strip() or len(ln) - len(ln.lstrip()) <= indent \
                or ITEM_RE.match(ln) or CLOSED_ITEM_RE.match(ln):
            break
        block.append(ln.rstrip())
    return block


def parse_board(content: str, *, warn: bool = True) -> list[BoardItem]:
    """The board's open items, in order, with their fields parsed (v3.0: every BoardItem field the line holds,
    its ``words``, ``fields``, ``id`` and the rest, read as ``_v2_read()`` reads them).

    An open item whose closed twin is also on the board (item_key equal) is closed: a merge that
    took both sides of a close keeps both lines, and the tick wins."""
    return _parse_open(content, warn=warn, twins=True)


def _parse_open(content: str, *, warn: bool = True, twins: bool = True) -> list[BoardItem]:
    """parse_board()'s body; ``twins`` False keeps an open line whose closed twin is on the board (load_board()
    applies its own twin rule, by id, across the board and its archive)."""
    items = []
    closed = {item_key(ln) for ln in _closed_lines(content)} if twins else set()
    lines = content.splitlines()
    for lineno, line in enumerate(lines, start=1):
        m = ITEM_RE.match(line)
        if not m or (closed and item_key(line) in closed):
            continue
        text = m.group("text").strip()
        due = None
        dm = DUE_RE.search(text)
        if dm:
            try:
                due = datetime.strptime(dm.group("due"), "%Y-%m-%d").date()  # noqa: DTZ007  # civil dates by design
            except ValueError:
                if warn:
                    logger.warning("Unparseable Due date in item, treating as undated: %s", text[:80])
        bad = None
        if due is None and (am := DUE_ATTEMPT_RE.search(text)):
            bad = am.group("raw")
        km = KIND_RE.match(text)
        kind = km.group("kind").lower() if km else None
        fyi_due = kind == "fyi" and (due is not None or bad is not None)
        if kind == "fyi":
            due, bad = None, None  # an fyi is never due
        items.append(_v2_fill(BoardItem(due=due, line=lineno, answers=parse_answers(text),
                                        default=parse_default(text), consequences=parse_consequences(text),
                                        decided=parse_decided(text), decided_by=parse_decided_by(text), bad_due=bad,
                                        kind=kind, fyi_due=fyi_due,
                                        detail=detail_block(lines, lineno), hide_until=parse_hide_until(text),
                                        detail_source=_detail_source(lines, lineno),
                                        lifts=parse_lifts(text), parts=parse_parts(text), doer=parse_doer(text)),
                              line))
    return items


def item_head(text: str) -> tuple[str | None, str | None]:
    """(session, host) from the item's `(session <name> on <host>)` head; None for what it lacks."""
    m = HEAD_RE.match(text)
    if not m:
        return None, None
    h = HEAD_HOST_RE.search(m.group("rest"))

    def named(v: str | None) -> str | None:
        return None if v is None or v.lower() == "n/a" else v  # the Format line's `or n/a`
    return named(m.group("session")), named(h.group(1) if h else None)


def item_refs(text: str) -> list[str]:
    """What `Context:` names, in order, each once: `TD-NNN` (or `<repo>#TD-NNN`), `PR #N`,
    `branch <name>`. TD ids and PR numbers are read wherever they stand (`PRs #12/#13` and
    `PR #12, #13` give both). A branch is best-effort: a part (`/` or `,` separated) that says
    `branch <name>`, or that is one bare token shaped like a branch name — it has a `-`, `_`
    or `/` and no file extension — so a word, a path to a file or a session id is not one."""
    m = CONTEXT_RE.search(text)
    return context_refs(m.group("ctx")) if m else []


def context_refs(ctx: str) -> list[str]:
    """What a bare Context value names (v3.0: an item file's header value, or a v2 item's ``context``), in order,
    each once, read as ``item_refs()`` reads a line's Context: ``item_refs(text)`` is this of ``CONTEXT_RE``'s
    ``ctx`` over ``text``."""
    found = [(x.start(), x.group(0)) for x in _ref_re().finditer(ctx)]
    spans = [x.span() for x in _ref_re().finditer(ctx)]
    for x in REF_PR_RE.finditer(ctx):
        spans.append(x.span())
        found += [(x.start() + n.start(), f"PR #{n.group(1)}") for n in re.finditer(r"#(\d+)", x.group(0))]
    for p in re.finditer(r"(?:(?!\s/\s|,).)+", ctx):
        if any(s < p.end() and e > p.start() for s, e in spans):
            continue
        b = REF_BRANCH_RE.match(p.group(0).strip(" /").rstrip("."))  # the scan leaves a separator's "/ " on a part
        if b and b.group("name").lower() != "n/a" and not REF_FILE_RE.search(b.group("name")) \
                and (b.group("said") or re.search(r"[-_/]", b.group("name"))):
            found.append((p.start(), f"branch {b.group('name')}"))
    refs: list[str] = []
    for _, ref in sorted(found):
        if ref_key(ref) not in {ref_key(r) for r in refs}:
            refs.append(ref)
    return refs


def due_tag(item: BoardItem, today: date) -> str:
    """4-way due tag: 'Nd overdue' / 'due today' / 'due YYYY-MM-DD' / 'no due date'."""
    days = item.overdue_days(today)
    if days is not None:
        return "due today" if days == 0 else f"{days}d overdue"
    if item.due is not None:
        return f"due {item.due.isoformat()}"
    return "no due date"


def item_notes(item: BoardItem, today: date) -> list[str]:
    """The item's notes on its `Hide until:` against ``today`` (v2.4), in rule order: they inform and never
    refuse, so no gate reads them. ``hide-spent``: a hide on an item not hidden today (its date has come, or the
    item is decided). ``hide-late``: a hidden item whose hide is after its readable `Due:`. At most one applies."""
    hide = item.hide_until
    if hide is None:
        return []
    if not item.hidden(today):
        if item.decided is not None:
            return [f"hide-spent: a decided item is never hidden, so Hide until: {hide.isoformat()} hides nothing"]
        return [f"hide-spent: Hide until: {hide.isoformat()} has come, so it hides nothing; a snooze replaces it"]
    if item.due is not None and hide > item.due:
        return [f"hide-late: Hide until: {hide.isoformat()} is after Due: {item.due.isoformat()}, "
                "so the item stays hidden past its deadline"]
    return []


def _why_bare(why: str | None) -> str | None:
    """A close's why as a record gives it (v3.0): one final period dropped, for either major (D4)."""
    return why[:-1] if why is not None and why.endswith(".") else why


def item_record(item: BoardItem, today: date) -> dict:
    """The item as one JSON-ready record — the board's API, and the fixtures' shape. The
    today-relative fields (``overdue_days``, ``due_tag``, ``hidden``, ``notes``) are computed against ``today``."""
    def day(d: date | None) -> str | None:
        return d.isoformat() if d is not None else None
    return {
        "id": item.id,  # v3.0
        "path": item.path,  # v3.0
        "added": day(item.added),  # v3.0
        "context": item.context,  # v3.0
        "closed": {"date": day(item.closed[0]), "why": _why_bare(item.closed[1])} if item.closed is not None else None,  # v3.0
        "text": item.words,  # v3.0: the item's words, for both majors
        "due": item.due.isoformat() if item.due else None,
        "overdue_days": item.overdue_days(today),
        "due_tag": due_tag(item, today),
        "answers": item.answers,
        "default": item.default,
        "consequences": item.consequences,
        "decided": ({"text": item.decided[0], "date": item.decided[1].isoformat()}
                    if item.decided else None),
        "decided_by": item.decided_by,  # v2.3
        "waiting_on": item.waiting_on,
        "due_error": item.bad_due,
        "kind": item.kind,
        "session": item.session,
        "host": item.host,
        "refs": context_refs(item.context) if item.context is not None else [],  # v3.0: never a reply's
        "replies": [{"by": by, "date": d, "text": t} for by, d, t in item.replies],
        "detail": item.detail,
        "hide_until": item.hide_until.isoformat() if item.hide_until else None,
        "hidden": item.hidden(today),
        "notes": item_notes(item, today),  # v2.4
        "lifts": item.lifts,  # v2.3
        "parts": item.parts,  # v2.3
        "doer": dict(zip(("kind", "name", "text"), item.doer)) if item.doer else None,  # v2.8
        "scope": item.scope,  # v3.4
        "decided_delegate": item.decided_delegate,  # v3.4
        "decided_scope": item.decided_scope,  # v3.4
    }


NEEDS_CLASSES = ("decided", "overdue", "due", "bad_due", "undated", "watch", "fyi")


def needs_you(board: Board, today: date) -> list[tuple[BoardItem, str, int | None]]:
    """What needs the person (v2.3): every open item not hidden (a decided one never is), each with one class
    and a signed `days`, in one order. A decided item (`decided`, `days` the decision's age) is a session's
    work order and comes first, oldest decision first. The person's to-do follow by date: `overdue` (days
    past due, most first), `due` (0 on the due date, negative days until it; soonest first), then `bad_due`
    (a Due: the reader cannot read) and `undated`, as the board orders them. Then every `watch` item, ordered
    the same way and carrying its signed days (None when undated), then every `fyi` (never due: days None).
    ``board`` is a ``Board`` (v3.0), ties in the board's order (*The board's order*)."""
    def days(it: BoardItem) -> int | None:
        return (today - it.due).days if it.due else None

    def dated(group: list[BoardItem]) -> list[BoardItem]:
        on = sorted((it for it in group if it.due), key=lambda it: (-days(it), pos[id(it)]))
        return on + [it for it in group if not it.due and it.bad_due is not None] + \
            [it for it in group if not it.due and it.bad_due is None]

    items = list(_a_board(board, "needs_you()").items)
    pos = {id(it): n for n, it in enumerate(items)}
    live = [it for it in items if not it.hidden(today)]
    decided = sorted((it for it in live if it.decided), key=lambda it: (it.decided[1], pos[id(it)]))
    rest = [it for it in live if not it.decided]
    out = [(it, "decided", (today - it.decided[1]).days) for it in decided]
    for it in dated([it for it in rest if it.todo]):
        d = days(it)
        cls = "overdue" if d is not None and d > 0 else "due" if d is not None else \
            "bad_due" if it.bad_due is not None else "undated"
        out.append((it, cls, d))
    out += [(it, "watch", days(it)) for it in dated([it for it in rest if it.kind == "watch"])]
    out += [(it, "fyi", None) for it in rest if it.kind == "fyi"]
    return out


def show_board(board: Board, today: date, hidden: bool = False) -> str:
    """The board for a person to read (v3.0, SPEC *The board writer*, `show`): for each item ``needs_you()``
    gives, in its order, a header line ``*<id> · <class>*`` and the item as its file holds it; with ``hidden``, then
    each hidden open item in the board's order, headed ``*<id> · hidden until <date>*``. An item file is its text
    with its trailing run of `\r` and `\n` cut to one `\n`; a v2 item its line and its detail block at the indent
    its file gives it. ``no id`` stands for the id of a v2 line with no readable date. One blank line between
    items, nothing after the last; ``""`` when there is no item to show."""
    def body(it: BoardItem) -> str:
        if it.path:
            return it.raw.rstrip("\r\n") + "\n"
        return "".join(f"{ln}\n" for ln in [it.raw, *it.detail_source])
    shown = [f"*{it.id or 'no id'} · {cls}*\n{body(it)}" for it, cls, _ in needs_you(board, today)]
    if hidden:
        shown += [f"*{it.id or 'no id'} · hidden until {it.hide_until.isoformat()}*\n{body(it)}"
                  for it in board.items if it.hidden(today)]
    return "\n".join(shown)


# ---------------------------------------------------------------------------------------------
# Edits: one item line rewritten, a new item composed, and the commit subject of each write
# ---------------------------------------------------------------------------------------------

EDIT_ACTIONS = ("snooze", "due", "done", "decide", "reply")  # `due` (v2.3) moves Due:; `snooze` hides until
EDIT_HEAD_CHARS = 60


class Refused(Exception):
    """The edit was not made, and why, in words a person reads."""


def bold_head(text: str, heading: bool = False) -> str | None:
    """The item's bold head — its first `**…**` run, whitespace collapsed — or None. A reply's
    words are the person's, never the head; the fallback and any clipping are the caller's. With ``heading``
    (v3.0) ``text`` is an item's words, an item file's heading, read whole: no reply is cut from it."""
    span = None if heading else reply_span(text)
    if span:
        text = text[: span[0]] + text[span[1] :]
    m = BOLD_RE.search(text)
    head = " ".join(m.group("bold").split()) if m else ""
    return head or None


def is_form(label: str) -> bool:
    """Whether an offered answer's label is a form (v2.8): whitespace collapsed, a head (no `:`, `<` or `>`, not
    starting with whitespace), any spaces, `:`, and nothing or one `<…>` placeholder."""
    return isinstance(label, str) and FORM_RE.fullmatch(" ".join(label.split())) is not None


def form_head(label: str) -> str | None:
    """A form's head (v2.8), trimmed, whitespace collapsed and lower-cased, as heads compare; None for a complete
    answer."""
    m = FORM_RE.fullmatch(" ".join(label.split())) if isinstance(label, str) else None
    return m.group("head").strip().lower() if m else None


def _labels(offered: Sequence[str]) -> list[str]:
    """Each offered answer's label, read through ``split_answer()``, whitespace collapsed."""
    return [split_answer(" ".join(str(a).split()))[0] for a in offered]


def _said_head(said: str) -> tuple[str, str] | None:
    """`said`'s text before its first `:`, trimmed and lower-cased, and the words after it, trimmed; None with
    no `:`."""
    before, sep, after = said.partition(":")
    return (before.strip().lower(), after.strip()) if sep else None


def _fill(head_as_offered: str, words: str) -> str:
    if not words or PLACEHOLDER_RE.fullmatch(words):
        raise Refused(f"{head_as_offered} needs its words")
    return f"{head_as_offered}: {words}"


def _form_filled(said: str, offered: Sequence[str], form: int | None = None) -> tuple[int, str] | None:
    """(the index of the form ``said`` fills among ``offered``, the fill), or None: ``fill_form()``'s reading."""
    if not isinstance(said, str):
        raise Refused(f"the answer is a string, not {type(said).__name__}")
    said = " ".join(said.split())
    labels = _labels(offered)
    if form is not None:
        if type(form) is not int or not 0 <= form < len(labels):
            raise Refused(f"form is the index of one of the {len(labels)} offered answers, not {form!r}")
        head = form_head(labels[form])
        if head is None:
            raise Refused(f"{labels[form]!r} is a complete answer, not a form")
        got = _said_head(said)
        words = got[1] if got and got[0] == head else said
        return form, _fill(FORM_RE.fullmatch(labels[form]).group("head").strip(), words)
    if said.lower() in {lbl.lower() for lbl in labels if not is_form(lbl)}:
        return None  # one of the complete answers is that answer
    got = _said_head(said)
    if got is None:
        return None
    for i, lbl in enumerate(labels):
        if form_head(lbl) == got[0]:
            return i, _fill(FORM_RE.fullmatch(lbl).group("head").strip(), got[1])
    return None


def fill_form(said: str, offered: Sequence[str], form: int | None = None) -> str | None:
    """The fill (v2.8) ``said`` writes into a form among ``offered`` (labels, or raw answers read through
    ``split_answer()``): the form's head as offered, `: `, and the words after ``said``'s first `:`; None when it
    fills none — it is one of the complete answers, or its text before its first `:` is no form's head (in any
    case; where two forms share a head, the first). With ``form``, the caller's choice, that form alone is filled:
    ``said``'s words after the head where it has it, else the whole of ``said``. Refused for a ``said`` that is no
    string, a ``form`` out of range or naming a complete answer, and words that are empty or one placeholder."""
    got = _form_filled(said, offered, form)
    return got[1] if got else None


def is_not_right_form(answer: str) -> bool:
    """Whether an offered answer is the live look's `Not right: <what>` form: ``is_form()`` with the head
    `not right`, in any case."""
    return form_head(answer) == "not right"


def fill_not_right(said: str, offered: list[str]) -> str | None:
    """The fill of a `Not right: <what>` form among `offered` (``fill_form()`` limited to that head); None when no
    such form is offered or `said` names another head or none. Refused when it says nothing past the form —
    `Not right:` alone, or the form as offered."""
    said = " ".join(str(said or "").split())
    forms = [lbl for lbl in _labels(offered) if is_not_right_form(lbl)]
    got = _said_head(said)
    if not forms or got is None or got[0] != "not right":
        return None
    try:
        return fill_form(said, forms)
    except Refused:
        raise Refused("Not right needs its words: say what is off") from None


def _sentence(body: str) -> str:
    """`body` ending a sentence, so a field written after it starts one (the reader's rule)."""
    head = body.rstrip()
    return head if head.endswith((".", "?", "!")) else f"{head}."


# The writer's rules for a new item (v2.3). The reader reads whatever a line carries; these say
# what a writer writes. An item with no kind takes act's rule.
DETAIL_PARTS = ("context", "question", "caveats", "recommended")  # a detail block's parts, in order
DETAIL_KEYS = (*DETAIL_PARTS, "otherwise")  # `otherwise` is written on the Recommended bullet
DECIDE_NEEDS = ("context", "question", "recommended")
DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
HEAD_NAME_BAD_RE = re.compile(r"[\s`,;()]")  # what no head-name holds (SPEC's grammar; ITEM_SESSION_RE, TD-277)


def _item_words(value: object, what: str) -> str:
    """`value` with its whitespace collapsed; refused when empty or more than one line. A field's name is words
    (v3.0: an item file's value is a line of its own)."""
    raw = str(value if value is not None else "").strip()
    if len(raw.splitlines()) > 1:
        raise Refused(f"{what} is one line: put the rest on that line")
    words = " ".join(raw.split())
    if not words:
        raise Refused(f"{what} is empty")
    return words


def _civil_date(value: object, what: str) -> str:
    """`value` when it is a date written YYYY-MM-DD; refused otherwise."""
    s = str(value)
    if DATE_ONLY_RE.fullmatch(s):
        try:
            date.fromisoformat(s)
            return s
        except ValueError:
            pass
    raise Refused(f"{what} as YYYY-MM-DD, not {value!r}")


def _detail_lines(detail: Mapping, label: str | None) -> list[str]:
    """The detail block's lines from `detail`'s parts, an item file's body (v3.0): each part a bullet at column 0,
    its further strings nested bullets two in. `label` opens Recommended (a decide's default). A field's name is
    words."""
    if not isinstance(detail, Mapping):
        raise Refused("detail is a mapping of the block's parts")
    unknown = sorted(str(k) for k in detail if k not in DETAIL_KEYS)
    if unknown:
        raise Refused(f"a detail block's parts are {', '.join(DETAIL_KEYS)}, not {', '.join(unknown)}")
    if not isinstance(detail.get("otherwise", ""), str):
        raise Refused("the detail block's otherwise is a string")
    if "otherwise" in detail and "recommended" not in detail:
        raise Refused("otherwise is written on the Recommended bullet: give recommended too")
    out = []
    for part in DETAIL_PARTS:
        if part not in detail:
            continue
        value = detail[part]
        if not isinstance(value, (str, list, tuple)) or not all(isinstance(v, str) for v in value):
            raise Refused(f"the detail block's {part} is a string, or a list of strings")
        values = [value] if isinstance(value, str) else list(value)
        if not values:
            raise Refused(f"the detail block's {part} is empty")
        said = _item_words(values[0], f"the detail block's {part}")
        words = _sentence(said)
        if part == "recommended":
            lead = f"{label}{CONSEQUENCE_SEP.rstrip()}".casefold() if label is not None else None
            if lead and (said.casefold() == lead or said.casefold().startswith(lead + " ")):
                raise Refused(f"the detail block's recommended opens with {label}{CONSEQUENCE_SEP.rstrip()}, which the "
                              "writer adds itself from the default answer's label — give the words after it")
            if label is not None:
                words = f"{label}{CONSEQUENCE_SEP}{words}"
            if "otherwise" in detail:
                other = _item_words(detail["otherwise"], "the detail block's otherwise")
                words += f" **Otherwise:** {_sentence(other)}"
        out.append(f"- **{part.capitalize()}:** {words}")
        out += [f"  - {_item_words(v, f'a nested bullet under {part}')}" for v in values[1:]]
    return out


def _answer_parts(answers: object) -> list[tuple[str, str]]:
    """Each offered answer as (label, consequence), whitespace collapsed; refused where the reader
    would read it otherwise. A field's name and a reply's shape are words (v3.0: an item file's `Answers` line)."""
    if not isinstance(answers, (list, tuple)) or not all(isinstance(a, str) for a in answers):
        raise Refused("answers is a list of strings, one answer each")
    parts = []
    for a in answers:
        said = _item_words(a, "an answer")
        label, _, cons = said.partition(CONSEQUENCE_SEP)
        label, cons = label.strip(), cons.strip()  # neither empty: `said` is collapsed and stripped, the separator spaced
        if DEFAULT_MARK_RE.search(label) or DEFAULT_MARK_RE.search(cons):
            raise Refused("an answer may not carry ` (default)`: the mark is the writer's — give default")
        parts.append((label, cons))
    labels = [p[0] for p in parts]
    if len(set(labels)) != len(labels):
        raise Refused("two answers have the same label: each answer needs its own")
    return parts


def _two_forms_one_head(labels: Sequence[str]) -> str | None:
    """The head as first offered of the first form whose head another form shares (v2.8), or None."""
    seen: set[str] = set()
    for lbl in labels:
        h = form_head(lbl)
        if h is not None:
            if h in seen:
                return next(FORM_RE.fullmatch(" ".join(x.split())).group("head").strip()
                            for x in labels if form_head(x) == h)
            seen.add(h)
    return None


def _a_kind(kind: str | None) -> str:
    return "an item with no kind" if kind is None else f"{'an' if kind[0] in 'aeiou' else 'a'} {kind}"


PART_ID_RE = re.compile(rf"{PREFIX_SHAPE}-[0-9]{{1,18}}")  # a part, or a snapshot's Context entry (v2.6): ASCII digits, capped
XREPO_PART_RE = re.compile(rf"{REPO}#{PREFIX_SHAPE}-[0-9]{{1,18}}")
PARTS_CONTEXT_FAULT = "context: not one entry and one decision"


def _part_id(x: object) -> bool:
    return isinstance(x, str) and bool(PART_ID_RE.fullmatch(x))


def _context_tail(ctx: str) -> str:
    """What a Context says after its first gate (v3.6, TD-159), its case kept: trailing dots are no words, any other
    text is; ``""`` when nothing follows or it names no gate. The sweep's qualifier, the `Parts:` check and the decide
    lift read it here, so the three cannot drift apart."""
    g = CONTEXT_ANY_GATE_RE.search(ctx)
    return " ".join(ctx[g.end():].strip().rstrip(".").split()) if g else ""


def _parts_fault(ctx: str, parts: list) -> str | None:
    """The first fault of a `Parts:` snapshot (v2.6) that the line alone shows, as a fixed string, or None:
    ``ctx`` the Context's words (its final `.` removed), ``parts`` the ids. The Context names exactly one entry,
    a bare ``TD-n``, and one gate, a ``decision (<p>)``, with nothing after the gate; then each part, its first
    fault (another repo's entry, not an id, the Context's entry, twice); then an empty list. ``item_file()`` and
    ``parts_problems()`` share it, so the two cannot drift."""
    refs = list(dict.fromkeys(ref_key(x.group(0)) for x in _ref_re().finditer(ctx)))
    ref = next((x.group(0) for x in _ref_re().finditer(ctx)), None)
    gates = list(dict.fromkeys(" ".join(g.group(0).split()) for g in CONTEXT_ANY_GATE_RE.finditer(ctx)))
    if (len(refs) != 1 or not _part_id(ref) or len(gates) != 1 or not CONTEXT_GATE_RE.fullmatch(gates[0])
            or _context_tail(ctx)):
        return PARTS_CONTEXT_FAULT
    seen: set[int] = set()
    for p in parts:
        if not isinstance(p, str):
            return f"{p!r}: not an id"
        if XREPO_PART_RE.fullmatch(p):
            return f"{p}: another repo's entry"
        if not PART_ID_RE.fullmatch(p):
            return f"{p}: not an id"
        if _num(p) == _num(ref):
            return f"{p}: the Context's entry"
        if _num(p) in seen:
            return f"{p}: twice"
        seen.add(_num(p))
    return None if parts else "no parts"


# The item gate's shared pieces (v2.3; v3.0 judges an item file, item_file_problem()). Each problem opens with
# its rule's tag.
GATE_FIELD_RE = re.compile(r"\b(?P<name>Context|Parts|Doer|Hide until|Answers|Lifts|Decided|Closed|(?i:due)):")
LOOK_ANSWERS = ("Works | Not right: <what>", "Works (default) | Not right: <what>")


def _gate_body(text: str) -> str:
    """An item's text after its `- [ ] `, with its reply tails and its `Decided:` field taken out:
    a reply's words and a Decided: text are the person's, and hold no field of the line's."""
    span = reply_span(text)
    if span:
        text = text[: span[0]] + text[span[1]:]
    trailer = _trailer(text)
    d = DECIDED_RE.search(trailer)
    if d:
        text = text[: len(text) - len(trailer) + d.start()].rstrip()
    return text


def people_problems(board: Board) -> list[tuple[str, str]]:
    """``(path, problem)`` for the board's `People:` preamble line (v2.3; v3.0 takes a ``Board``): a note,
    opening `ℹ`, when it has none — a lift on such a board takes ordinary review — and a fault for a line that
    lists no name, a name outside the person grammar, a name twice (case-insensitively), or a second
    `People:` line above the first item. The path is `README.md` on a board read from a directory and
    ``Board.path``'s basename on one read from a file."""
    board = _a_board(board, "people_problems()")
    return [(_preamble_path(board), p) for _, p in _people_problems(*_preamble(board))]


def _people_problems(board: str, every: bool = False) -> list[tuple[int, str]]:
    got = _people_line(board, every)
    if got is None:
        return [(0, "ℹ people: no `People:` line — nobody is named who may answer this board's items")]
    n, value = got
    names = [x.strip() for x in value.split(",")] if value.strip() else []
    out = []
    if not names:
        out.append((n, "people: `People:` lists no name"))
    bad = [x for x in names if not is_person(x)]
    if bad:
        out.append((n, f"people: not a person's name: {', '.join(repr(x) for x in bad)}"))
    seen: set[str] = set()
    twice = [x for x in names if is_person(x) and (x.lower() in seen or seen.add(x.lower()))]
    if twice:
        out.append((n, f"people: named twice: {', '.join(twice)}"))
    lines = board.splitlines()
    for m in range(n, len(lines)):
        if ANY_ITEM_RE.match(lines[m]) and not every:
            break
        if PEOPLE_RE.match(lines[m].rstrip()):
            out.append((m + 1, "people: a second `People:` line — the first is read"))
    return out


def answered_by_problems(board: Board) -> list[tuple[str, str]]:
    """``(path, problem)`` for the board's `Answered by:` preamble line (v2.4; v3.0 takes a ``Board``): a value
    other than `owner` or `any`, and a second such line above the first item. None means `owner`, and is no
    problem. Each is named as people_problems() names them."""
    board = _a_board(board, "answered_by_problems()")
    return [(_preamble_path(board), p) for _, p in _answered_by_problems(*_preamble(board))]


def _answered_by_problems(board: str, every: bool = False) -> list[tuple[int, str]]:
    got = _answered_by_line(board, every)
    if got is None:
        return []
    n, value = got
    out = []
    if value.strip().lower() not in ANSWERED_BY:
        out.append((n, f"answered by: `Answered by:` is owner or any, not {value.strip()!r}"))
    lines = board.splitlines()
    for m in range(n, len(lines)):
        if ANY_ITEM_RE.match(lines[m]) and not every:
            break
        if ANSWERED_BY_RE.match(lines[m].rstrip()):
            out.append((m + 1, "answered by: a second `Answered by:` line — the first is read"))
    return out


# `Not answers: a | b` (v4.0, TD-341): the texts a consumer writes as an item's `Decided:` that answer nothing (a
# person's "could not follow this"), declared on the board so that no consumer's wording lives in the package.
NOT_ANSWERS_RE = re.compile(r"^Not answers:(?P<value>.*)$")


def _not_answers_line(content: str, every: bool = False) -> tuple[int, str] | None:
    """(1-based line, value) of the board's first `Not answers:` line above its first item (``every``: on any
    line), or None (v4.0)."""
    for n, ln in enumerate(content.splitlines(), start=1):
        if ANY_ITEM_RE.match(ln) and not every:
            return None
        m = NOT_ANSWERS_RE.match(ln.rstrip())
        if m:
            return n, m.group("value")
    return None


def board_not_answers(content: Board) -> list[str] | None:
    """The texts the board's `Not answers:` preamble line declares (v4.0, TD-341): split as an `Answers` value is
    (``parse_answers_value()``), as written, in order — ``[]`` for a line that holds none, or None with no line.
    Read as board_people() reads `People:`."""
    got = _not_answers_line(*_preamble(_a_board(content, "board_not_answers()")))
    return None if got is None else parse_answers_value(got[1])


def _answer_text(label: str) -> str:
    return " ".join(label.split()).rstrip(".").lower()


def not_an_answer(label: object, not_answers: Sequence[str] | None) -> bool:
    """Whether ``label``, a `Decided:` label, is one of ``not_answers`` (board_not_answers()'s; None declares
    none), compared as waiting_only() compares: whitespace folded, a final period dropped, any case (v4.0)."""
    return isinstance(label, str) and _answer_text(label) in {_answer_text(x) for x in not_answers or []}


def not_answers_problems(board: Board) -> list[tuple[str, str]]:
    """``(path, problem)`` for the board's `Not answers:` preamble line (v4.0, TD-341): a line that declares no
    text, and a second such line. None declares none, and is no problem. Each is named as people_problems()
    names them."""
    board = _a_board(board, "not_answers_problems()")
    return [(_preamble_path(board), p) for _, p in _not_answers_problems(*_preamble(board))]


def _not_answers_problems(board: str, every: bool = False) -> list[tuple[int, str]]:
    got = _not_answers_line(board, every)
    if got is None:
        return []
    n, value = got
    out = []
    if not parse_answers_value(value):
        out.append((n, "not answers: `Not answers:` declares no text"))
    lines = board.splitlines()
    for m in range(n, len(lines)):
        if ANY_ITEM_RE.match(lines[m]) and not every:
            break
        if NOT_ANSWERS_RE.match(lines[m].rstrip()):
            out.append((m + 1, "not answers: a second `Not answers:` line — the first is read"))
    return out


DELEGATES_RE = re.compile(r"^Delegates:(?P<value>.*)$")
DELEGATE_GRANT_RE = re.compile(r"(?P<delegate>\S+) for (?P<person>\S+) \((?P<scopes>[^()]*)\)")


def _delegates_line(content: str, every: bool = False) -> tuple[int, str] | None:
    """(1-based line, value) of the board's first `Delegates:` line above its first item (``every``: on any
    line), or None (v3.4)."""
    for n, ln in enumerate(content.splitlines(), start=1):
        if ANY_ITEM_RE.match(ln) and not every:
            return None
        m = DELEGATES_RE.match(ln.rstrip())
        if m:
            return n, m.group("value")
    return None


def _delegates_lines(board: Board) -> list[str]:
    """Every `Delegates:` line a board's preamble holds, in order (v3.4): what an edit of the line changes, a
    second line among them."""
    text, every = _preamble(board)
    out = []
    for ln in text.splitlines():
        if ANY_ITEM_RE.match(ln) and not every:
            break
        m = DELEGATES_RE.match(ln.rstrip())
        if m:
            out.append(m.group("value"))
    return out


def _grants(value: str) -> list[tuple[str, str | None, list[str] | None]]:
    """A `Delegates:` value's grants as written (v3.4): split at `;`, each piece stripped and its inner whitespace
    folded to one space, an empty piece skipped; a piece outside `<delegate> for <person> (<scope>, …)` as
    ``(piece, None, None)``."""
    out: list[tuple[str, str | None, list[str] | None]] = []
    for piece in value.split(";"):
        piece = " ".join(piece.split())
        if not piece:
            continue
        m = DELEGATE_GRANT_RE.fullmatch(piece)
        scopes = [s.strip() for s in m.group("scopes").split(",")] if m else []
        if m is None or not is_person(m.group("delegate")) or not is_person(m.group("person")) \
                or not all(is_person(s) for s in scopes):
            out.append((piece, None, None))
        else:
            out.append((m.group("delegate"), m.group("person"), scopes))
    return out


def board_delegates(content: Board) -> list[tuple[str, str | None, list[str] | None]] | None:
    """The grants the board's `Delegates:` preamble line makes (v3.4), as written, each
    ``(delegate, person, scopes)`` — a piece outside the form as ``(piece, None, None)`` — ``[]`` for a line that
    holds no grant, or None when the board has no such line. Read as board_people() reads `People:`."""
    got = _delegates_line(*_preamble(_a_board(content, "board_delegates()")))
    return None if got is None else _grants(got[1])


def delegates_problems(board: Board, old: Board | None = None) -> list[tuple[str, str]]:
    """``(path, problem)`` for the board's `Delegates:` preamble line (v3.4): a grant outside the form, a person
    not on `People:`, a delegate on `People:`, a delegate granted for itself (neither `People:` fault is added for
    that grant; the others are), two grants of one delegate for one person, a scope named twice in a grant, a line
    that lists no grant, and a second line. A fault is an error when the edit introduces it — the board's
    `Delegates:` lines, a second among them, differ from ``old``'s, or ``old`` is None — and opens `ℹ` otherwise. Names are compared case-insensitively. Each is named as people_problems() names them."""
    board = _a_board(board, "delegates_problems()")
    found = _delegates_problems(*_preamble(board), board_people(board))
    if not found:
        return []
    if old is not None:
        old = _a_board(old, "delegates_problems()'s old")
        if _delegates_lines(board) == _delegates_lines(old):
            found = [(n, p if p.startswith("ℹ") else f"ℹ {p}") for n, p in found]
    return [(_preamble_path(board), p) for _, p in found]


def _delegates_problems(board: str, every: bool, people: list[str] | None) -> list[tuple[int, str]]:
    got = _delegates_line(board, every)
    if got is None:
        return []
    n, value = got
    on = {p.lower() for p in people or []}
    out: list[tuple[int, str]] = []
    grants = _grants(value)
    if not grants:
        out.append((n, "delegates: `Delegates:` lists no grant"))
    seen: set[tuple[str, str]] = set()
    for d, p, scopes in grants:
        if p is None or scopes is None:
            out.append((n, f"delegates: {d!r} is not `<delegate> for <person> (<scope>, …)`"))
            continue
        if d.lower() == p.lower():
            out.append((n, f"delegates: {d} is granted for itself"))
        else:
            if p.lower() not in on:
                out.append((n, f"delegates: {p} is not on the board's `People:`"))
            if d.lower() in on:
                out.append((n, f"delegates: {d} is on the board's `People:`: a delegate is not a person"))
        if (d.lower(), p.lower()) in seen:
            out.append((n, f"delegates: {d} for {p} is granted twice"))
        seen.add((d.lower(), p.lower()))
        folded = [s.lower() for s in scopes]
        twice = sorted({s for s in folded if folded.count(s) > 1})
        if twice:
            out.append((n, f"delegates: {d} for {p} names the scope {', '.join(twice)} twice"))
    lines = board.splitlines()
    for m in range(n, len(lines)):
        if ANY_ITEM_RE.match(lines[m]) and not every:
            break
        if DELEGATES_RE.match(lines[m].rstrip()):
            out.append((m + 1, "delegates: a second `Delegates:` line — the first is read"))
    return out


def delegation_covers(board: Board, delegate: str, person: str, scope: str) -> bool:
    """Whether the board's `Delegates:` line grants ``delegate`` the authority to answer for ``person`` on items of
    ``scope`` (v3.4): true only when delegates_problems() finds no fault in the line and a grant of that delegate,
    for that person, names that scope, all compared case-insensitively. No line, or a faulty one, grants nothing."""
    board = _a_board(board, "delegation_covers()")
    grants = board_delegates(board)
    if not grants or delegates_problems(board):
        return False
    for d, p, scopes in grants:
        if d.lower() == str(delegate).lower() and str(p).lower() == str(person).lower() \
                and str(scope).lower() in {s.lower() for s in scopes or []}:
            return True
    return False


DELEGATE_RULES = {
    1: "rule 1: the item has no Scope",
    2: "rule 2: no faultless Delegates: grant covers {delegate} for {person} ({scope})",
    3: "rule 3: {person} may not answer this item",
    4: "rule 4: the Context names a gate on another repo's entry",
    5: "rule 5: the gated Context is not one entry and one gate",
    6: "rule 6: the item is not a decide",
}


def _delegate_context_rule(ctx: str) -> int | None:
    """Rule 4 or 5 of a delegated answer (v3.4) on an item whose Context is ``ctx``, or None: a gated Context naming
    an entry ref with `#` (rule 4), or one that is not one entry and one gate (rule 5). A Context naming no gate
    meets neither."""
    if not CONTEXT_ANY_GATE_RE.search(ctx or ""):
        return None
    if any("#" in x.group(0) for x in _ref_re().finditer(ctx)):
        return 4
    ref, gate = _context_gate(ctx)
    return 5 if ref is None or gate is None else None


def delegate_problem(board: Board | str, item: BoardItem | str, delegate: str, person: str) -> str | None:
    """The first rule (v3.4, SPEC *Edits*) a delegated answer by ``delegate`` for ``person`` on ``item`` fails, as
    its fixed message, or None: 1, the item has a `Scope`; 2, ``delegation_covers()`` for that scope; 3, the person
    may answer the item as an undelegated answer is judged (a decision gate's person, or any of `People:` under
    `Answered by: any`; any of `People:` on an event gate or with no gate); 4, a gated Context names no entry with
    `#`; 5, a gated Context names one entry and one gate; 6, the item is a `decide` (v4.0, TD-279: a grant covers
    questions only). The board writer and ``lift_pr_verdict()`` share it.

    From v4.0 ``board`` may be a moved ledger's text and ``item`` one entry's (SPEC *Edits*): ``not a decision``,
    ``no Scope``, rule 2 or rule 3."""
    if isinstance(board, str):
        return _entry_delegate_problem(board, str(item), delegate, person)
    board = _a_board(board, "delegate_problem()")
    it = _as_item(item)
    if it.scope is None:
        return DELEGATE_RULES[1]
    if not delegation_covers(board, delegate, person, it.scope):
        return DELEGATE_RULES[2].format(delegate=delegate, person=person, scope=it.scope)
    on = {p.lower() for p in board_people(board) or []}
    ctx = it.context or ""
    decision = CONTEXT_GATE_RE.search(ctx)
    if decision is not None:
        anyone = (answered_by(board) or "").lower() == "any"
        may = person.lower() == decision.group("person").lower() or (anyone and person.lower() in on)
    else:
        may = person.lower() in on
    if not may:
        return DELEGATE_RULES[3].format(person=person)
    rule = _delegate_context_rule(ctx)
    if rule is not None:
        return DELEGATE_RULES[rule]
    return DELEGATE_RULES[6] if it.kind != "decide" else None


def _grant_set(board: Board) -> set[tuple[str, ...]] | None:
    grants = board_delegates(board)
    if grants is None:
        return None
    out: set[tuple[str, ...]] = set()
    for d, p, scopes in grants:
        if p is None or scopes is None:
            out.add((d,))
        else:
            out |= {(d.lower(), p.lower(), s.lower()) for s in scopes}
    return out


def delegates_changed(base: Board, head: Board) -> bool:
    """Whether the first `Delegates:` line's grants differ between two boards (v3.4): each read as a set of
    ``(delegate, person, scope)``, names case-folded, a piece outside the form as its whitespace-folded text.
    Reordering grants or scopes, or whitespace, is no change; no line and a line are a change."""
    return _grant_set(_a_board(base, "delegates_changed()")) != _grant_set(_a_board(head, "delegates_changed()"))


def board_problems(board: Board, old: Board | None = None) -> list[tuple[str, str]]:
    """The board's gate (v3.0, *The gate*), on a ``Board`` read from a directory: a consumer calls it on the
    board as the edit leaves it, with the board as the edit found it. First `README.md`'s `People:` problems
    (people_problems(), v2.3), whose note on a board with none opens `ℹ` and is no fault, and its
    `Answered by:` problems (answered_by_problems(), v2.4), as their pairs come, its `Delegates:` problems
    (delegates_problems(board, old), v3.4) and its `Not answers:` problems (not_answers_problems(), v4.0); then,
    with ``old`` None alone, ``(path, note)`` for each open item whose delegated answer the board's current
    `Delegates:` no longer covers (delegation_covers(), v3.4), a note that opens `ℹ` and is no fault; then
    ``(path, problem)`` for each open item whose id no item of ``old`` (a ``Board`` of either form, read whole; open or closed) has:
    ``item_file_problem()``'s fault and, on a new `decide` whose Context names a gate, a `People:` that does not
    list its person. ``old`` None judges every open item. A ``Board`` read from a file is refused (``Refused``):
    the gate judges item files."""
    return _board_gate(_a_board(board, "board_problems()"), None if old is None else _a_board(old, "board_problems()'s old"))


def _board_gate(board: Board, old: Board | None) -> list[tuple[str, str]]:
    """board_problems() of a ``Board`` (v3.0, *The gate*)."""
    if board.form == "file":
        raise Refused("the gate judges a board read from a directory (v3), and this one was read from a file "
                      "(a v2 board): its items are lines, not item files")
    known = None if old is None else {it.id for it in [*old.items, *old.closed] if it.id is not None}
    people = board_people(board)
    on = {x.lower() for x in people or []}
    out: list[tuple[str, str]] = [*people_problems(board), *answered_by_problems(board),
                                  *delegates_problems(board, old), *not_answers_problems(board)]
    if old is None:  # v3.4: on a standing board, a delegated answer the current line no longer covers is a note
        for it in board.items:
            if it.decided_delegate is not None and it.decided_by is not None \
                    and not delegation_covers(board, it.decided_delegate, it.decided_by, it.decided_scope or ""):
                out.append((it.path, f"ℹ delegates: the answer by {it.decided_delegate} for {it.decided_by} "
                                     f"({it.decided_scope}) is no longer covered by the board's `Delegates:`"))
    for it in board.items:
        if known is not None and it.id in known:
            continue
        problems = [p] if (p := item_file_problem(it.raw)) else []
        if people is not None and it.kind == "decide" and it.context:
            off = [g.group("person") for g in CONTEXT_GATE_RE.finditer(it.context) if g.group("person").lower() not in on]
            if off:
                problems.append(f"context: the gate's person {', '.join(off)} is not on the board's `People:`")
        if problems:
            out.append((it.path, "; ".join(problems)))
    return out


def _lf_lines(text: str) -> list[str]:
    """`text`'s lines, each with its own ending, split at `\\n` alone: a person's text may hold a
    character `str.splitlines()` also breaks at (U+2028, a form feed), and a move never splits a line."""
    return re.findall(r"[^\n]*\n|[^\n]+\Z", text)


# The commit subject of one board write: `<tool>: <action> <head>[ to <date> | : <answer>]
# (session <name>)`; for an append, `<tool>: append <head> (session <name>)`. A reply's words stay
# on the board, never in the subject.
EDIT_SUBJECT_RE = re.compile(r"^\S+: (?P<action>snooze|due|done|decide|reply) .+ \(session [^)]+\)$")
APPEND_SUBJECT_RE = re.compile(r"^\S+: append .+ \(session [^)]+\)$")
ARCHIVE_SUBJECT_RE = re.compile(r"^\S+: archive (?:1 closed item|(?:[2-9]|[1-9]\d+) closed items) \(session [^)\s]+\)\Z")  # v2.3
# The ledger's one-time migrate commit (v2.4, SPEC *The merge gate's verdicts*): the tripwire exempts it by subject.
MIGRATE_SUBJECT_RE = re.compile(r"^ledger: migrate v(?P<release>[0-9]{1,9}(?:\.[0-9]{1,9}){0,2}) \((?P<n>[0-9]{1,9}) entries\)\Z")
# Subjects one consumer wrote for an append before this format had one; still read, so a board PR
# in flight across the change classifies as before.
LEGACY_APPEND_SUBJECT_RES = (
    re.compile(r"^shiftlead: (?:board|answer) .+ \(from [^)]+\)$"),
    re.compile(r"^shiftlead: board decide \S+ \(person\)$"),
)


def subject(tool: str, action: str, text: str, *, id: str, to: date | str | None = None, answer: str | None = None,
            session: str | None = None) -> str:
    """The one-line commit subject of a board write by `tool` (v3.0): an edit of the item ``id`` or an `append` of
    it, `text` the item's words (an item file's heading). The subject carries the id after the action: the head
    is the words, every `*` dropped and whitespace collapsed, clipped to 60 characters, never cut at a ` — ` or a
    field's name; `session` is the caller's, else `n/a` (the caller passes the item's `Session` name when it has
    none of its own). v3.0 removed the form with no id."""
    if action not in (*EDIT_ACTIONS, "append"):
        raise Refused(f"unknown action {action}")
    if action in ("snooze", "due") and not to:
        raise Refused(f"a {action} needs its date")
    what = (f" to {to.isoformat() if isinstance(to, date) else to}" if action in ("snooze", "due")
            else f": {' '.join((answer or '').split())}" if action == "decide" else "")
    if not is_item_id(id):
        raise Refused(f"an item's id is YYYY-MM-DD-<8 hex>, a day of the calendar, not {id!r}")
    head = " ".join(str(text or "").replace("*", "").split())
    if not head:
        raise Refused("the item's words are empty")
    head = head if len(head) <= EDIT_HEAD_CHARS else head[: EDIT_HEAD_CHARS - 1] + "…"
    return f"{tool}: {action} {id} {head}{what} (session {session or 'n/a'})"


def queue_subject(tool: str, action: str, ids: list[str]) -> str:
    """The one-line commit subject of a rank file write by `tool`: ``queue: rank|join|prune|respace TD-a, TD-b
    (<tool>)``, the ids in id order. A rank sets a moved card's lines, a join a newcomer's (v4.0: either may also
    remove done cards' lines, which its subject does not name), a prune removes a done card's, and a respace rewrites the keys it shortens (``respace()``), naming the ids whose keys changed."""
    if action not in QUEUE_ACTIONS:
        raise Refused(f"unknown queue action {action}")
    if not ids or not all(ID_ITEM_RE.match(t) for t in ids):
        raise Refused(f"a queue subject names entry ids: {ids!r}")
    if not tool or not re.fullmatch(r"[^()\s][^()]*", tool):
        raise Refused(f"not a tool name: {tool!r}")
    return f"queue: {action} {', '.join(sorted(set(ids), key=_num))} ({tool})"


def subject_kind(line: str) -> str | None:
    """`edit`, `append` or `archive` for a board write's commit subject, `queue` for a rank file write's (or a PR
    title carrying one), `lift` for a ledger lift's (v3.3), `migrate` for the ledger's one-time migrate commit (v2.4); None
    otherwise."""
    if MIGRATE_SUBJECT_RE.match(line):
        return "migrate"
    if QUEUE_SUBJECT_RE.match(line):
        return "queue"
    if ARCHIVE_SUBJECT_RE.match(line):
        return "archive"
    if EDIT_SUBJECT_RE.match(line):
        return "edit"
    if APPEND_SUBJECT_RE.match(line) or any(r.match(line) for r in LEGACY_APPEND_SUBJECT_RES):
        return "append"
    if lift_subject_parts(line) is not None:  # v3.3
        return "lift"
    return None


def lift_subject(tid: str, gate: str, tool: str, session: str | None = None) -> str:
    """The one-line commit subject of a ledger lift (v3.3, SPEC *The commit subject of a ledger lift*):
    ``<tool>: lift decision (<p>) on TD-n (session <name>)``, the gate as ``_one_gate()`` spells it, the id as
    given, ``session`` else ``n/a``. Refused: a ``tid`` that is no bare ``TD-n`` of 1 to 18 ASCII digits, a gate
    that is no decision, and a ``tool`` or ``session`` that is no token of ``[A-Za-z0-9_.@/-]+``."""
    if not isinstance(tid, str) or not LIFT_TID_RE.fullmatch(tid):
        raise Refused(f"a lift's subject names a bare TD-n of 1 to 18 digits, not {tid!r}")
    g = _one_gate(gate)
    if not GATE_DECISION_RE.match(g):
        raise Refused(f"a lift's subject names a decision (<person>) gate, not {gate!r}")
    if not isinstance(tool, str) or not LOG_TOKEN_RE.fullmatch(tool):
        raise Refused(f"the tool, {tool!r}, is a token of [A-Za-z0-9_.@/-]")
    name = "n/a" if session is None else session
    if not isinstance(name, str) or not LOG_TOKEN_RE.fullmatch(name):
        raise Refused(f"the session, {session!r}, is a token of [A-Za-z0-9_.@/-]")
    return f"{tool}: lift {g} on {tid} (session {name})"


def lift_subject_parts(line: str) -> dict | None:
    """A ledger lift's commit subject read back (v3.3): ``{tool, gate, id, session}``, each part as written
    (``n/a`` too), or None for any other line."""
    m = LIFT_SUBJECT_RE.fullmatch(line) if isinstance(line, str) else None
    return None if m is None else {k: m.group(k) for k in ("tool", "gate", "id", "session")}


def sweep_subject(day: date | datetime | str, n: int) -> str:
    """The one-line commit subject of a gate sweep's lifts (v4.0, SPEC *The commit subject of a gate sweep's
    lifts*): ``ledger: gate sweep <day> — <n> gates lifted``, ``1 gate lifted`` for one. ``day`` is the pass's
    UTC date (``utc_day()``'s), ``n`` the number of gates lifted, 1 to 999999999."""
    d = utc_day(day, "a sweep's subject")
    if isinstance(n, bool) or not isinstance(n, int) or not 0 < n < 10 ** 9:
        raise Refused(f"a sweep's subject counts the gates lifted, 1 to 999999999, not {n!r}")
    return f"ledger: gate sweep {d} — {n} gate{'' if n == 1 else 's'} lifted"


def sweep_subject_parts(line: str) -> dict | None:
    """A gate sweep's commit subject read back (v4.0): ``{day, n}``, the day as written and ``n`` an int, or
    None for any other line, a day that is none of the calendar included."""
    m = SWEEP_SUBJECT_RE.fullmatch(line) if isinstance(line, str) else None
    if m is None or not _real_day(m.group("day")):
        return None
    return {"day": m.group("day"), "n": int(m.group("n") or 1)}


def ask_subject_parts(line: str) -> dict | None:
    """A tool's question's commit subject read back (v3.6, SPEC *Edits*): ``{tool, person, id, session}``, each part
    as written (``n/a`` too), or None for any other line."""
    m = ASK_SUBJECT_RE.fullmatch(line) if isinstance(line, str) else None
    return None if m is None else {k: m.group(k) for k in ("tool", "person", "id", "session")}


def edit_action(line: str) -> str | None:
    """The action of a board edit's commit subject (`snooze`, `due`, `done`, `decide` or `reply`), None for any
    other subject (v2.3). A `snooze … to D` meant a moved Due: before v2.3 and a hide since."""
    if subject_kind(line) != "edit":
        return None
    return EDIT_SUBJECT_RE.match(line).group("action")


# v3.0: the id an edit's or an append's subject carries after its action.
SUBJECT_ID_RE = re.compile(r"^\S+: (?:snooze|due|done|decide|reply|append) "
                           r"(?P<id>[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]{8}) .+ \(session [^)]+\)$")


# The writes person_pr_verdict() passes (v4.0, SPEC *The commit subject of a person's write*), each with what its
# subject names: the entry written, the files numbered, or the board notes closed.
PERSON_ACTIONS = ("answer", "ask", "step", "new", "left-answer", "done", "design", "archive", "number", "check-build",
                  "notes")
_PERSON_ARGS = {"number": rf"{PREFIX_SHAPE}-[0-9]{{1,18}}=[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}-[0-9a-f]{{8}}",
                "notes": r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]{8}"}
_PERSON_ARGS.update({a: rf"{PREFIX_SHAPE}-[0-9]{{1,18}}" for a in PERSON_ACTIONS if a not in _PERSON_ARGS})


def _person_args(action: str, args: Sequence[str]) -> bool:
    """Whether ``args`` are what ``action``'s subject names: one entry, or for ``check-build`` the waiting entry and
    the new one, or for ``number`` and ``notes`` one or more."""
    many = action in ("number", "notes")
    count = len(args) >= 1 if many else len(args) == (2 if action == "check-build" else 1)
    return count and all(re.fullmatch(_PERSON_ARGS[action], a) for a in args)


def person_subject(tool: str, action: str, args: Sequence[str], session: str | None = None) -> str:
    """The one-line commit subject of one write person_pr_verdict() passes (v4.0): ``<tool>: person <action>
    <args> (session <name>)``, ``session`` else ``n/a``. ``args`` are the entry's id; for ``check-build`` the waiting
    entry's and the new one's; for ``number`` each ``TD-n=<file's name without .md>``; for ``notes`` each item's id.
    Refused: an action none of ``PERSON_ACTIONS``, args that are not that action's, and a ``tool`` or ``session``
    that is no token of ``[A-Za-z0-9_.@/-]+``."""
    if action not in PERSON_ACTIONS:
        raise Refused(f"a person's write is one of {', '.join(PERSON_ACTIONS)}, not {action!r}")
    args = [args] if isinstance(args, str) else list(args)
    if not all(isinstance(a, str) for a in args) or not _person_args(action, args):
        raise Refused(f"a {action}'s subject does not name {args!r}")
    name = "n/a" if session is None else session
    for what, token in (("tool", tool), ("session", name)):
        if not isinstance(token, str) or not LOG_TOKEN_RE.fullmatch(token):
            raise Refused(f"the {what}, {token!r}, is a token of [A-Za-z0-9_.@/-]")
    return f"{tool}: person {action} {' '.join(args)} (session {name})"


def person_subject_parts(line: str) -> dict | None:
    """A person_subject() read back (v4.0): ``{tool, action, args, session}``, ``args`` a list, the rest as written,
    or None for any other line."""
    m = PERSON_SUBJECT_RE.fullmatch(line) if isinstance(line, str) else None
    if m is None or not _person_args(m.group("action"), m.group("args").split(" ")):
        return None
    return {"tool": m.group("tool"), "action": m.group("action"), "args": m.group("args").split(" "),
            "session": m.group("session")}


def subject_id(line: str) -> str | None:
    """The item id a board write's commit subject carries (v3.0), or None: a v2 subject, a legacy append, an
    archive, or any other line."""
    m = SUBJECT_ID_RE.match(line) if subject_kind(line) in ("edit", "append") else None
    return m.group("id") if m and is_item_id(m.group("id")) else None


# ---------------------------------------------------------------------------------------------
# The board's item file (v3.0): one item, its id, read, composed, edited and judged
# ---------------------------------------------------------------------------------------------

ITEM_ID_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]{8}")  # an item's id, matched whole: Added, a nonce
ITEM_NONCE_RE = re.compile(r"[0-9a-f]{8}")  # the id's eight lower-case hex digits
# An item file's header fields, in the order the writers write them.
ITEM_FIELDS = ("Kind", "Added", "Session", "Context", "Parts", "Doer", "Scope", "Due", "Hide until", "Answers",
               "Lifts", "Decided", "Closed")
ITEM_FIELD_KEYS = {field_key(n): n for n in ITEM_FIELDS}  # a name as field_key() folds it, to its spelling
ITEM_LOG_LEAD = "**Log:**"  # the Log's lead, a line of its own: the file's last part
# A Log line that is a reply: `- YYYY-MM-DD: <name>: <words>`, the name holding no `:`, at most 40 characters.
ITEM_REPLY_RE = re.compile(r"- (?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2}): (?P<by>[^\s:](?:[^:]{0,38}[^\s:])?): (?P<words>.*)")
ITEM_ENTRY_ID_RE = re.compile(rf"(?:{REPO}#)?{PREFIX_SHAPE}-[0-9]+")  # a `Parts` id, as the grammar's entry-id
ITEM_SESSION_RE = re.compile(r"[^ \t`,;()]+(?: on [^ \t`,;()]+)?")  # `<name>` or `<name> on <host>`
# The whitespace an item-text neither opens nor ends with (the grammar's `nonspace` excludes it).
ITEM_SPACE = "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0         " \
             "       　"


def is_item_id(s: object) -> bool:
    """Whether ``s`` is an item's id (v3.0): `YYYY-MM-DD-<8 hex>`, matched whole, its date a day of the calendar
    (`2026-02-30-abcd1234` is none)."""
    return isinstance(s, str) and ITEM_ID_RE.fullmatch(s) is not None and _real_day(s[:10])


def item_id(added: str, nonce: str) -> str:
    """The id of an item added on ``added`` (`YYYY-MM-DD`) with ``nonce`` (eight lower-case hex digits), v3.0;
    ValueError for anything that is no id. The module draws no nonce: the writer does."""
    if not isinstance(added, str) or not isinstance(nonce, str) or not _real_day(added) \
            or not ITEM_NONCE_RE.fullmatch(nonce) or not is_item_id(f"{added}-{nonce}"):
        raise ValueError(f"an item's id is a day as YYYY-MM-DD and eight lower-case hex digits, not {added!r} "
                         f"and {nonce!r}")
    return f"{added}-{nonce}"


def key_id(key: str) -> str:
    """The first 8 lower-case hex digits of the SHA-256 of ``key``'s UTF-8 bytes (v3.0): a v2 item's id is its
    line's date and this of its item key, which a consumer that persisted a hash of the key finds in it."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def item_path(id: str, closed: str | None = None) -> str:
    """An item file's path in the board's directory (v3.0): `<id>.md` while open, and
    `archive/<YYYY-MM>/<id>.md` for ``closed``, its `Closed:` date as `YYYY-MM-DD`. ValueError for an ``id`` that
    is no id and for a ``closed`` that is no day of the calendar in that form."""
    if not is_item_id(id):
        raise ValueError(f"an item's id is YYYY-MM-DD-<8 hex>, a day of the calendar, not {id!r}")
    if closed is None:
        return f"{id}.md"
    if not isinstance(closed, str) or not _real_day(closed):
        raise ValueError(f"a Closed: date is a day as YYYY-MM-DD, not {closed!r}")
    return f"archive/{closed[:7]}/{id}.md"


DECIDED_DELEGATED_RE = re.compile(rf"(?P<delegate>{PERSON}) for (?P<person>{PERSON}) \((?P<scope>{PERSON})\)")


def _decided_value(value: str) -> tuple[str, date, str | None, str | None, str | None] | None:
    """(label, date, by, delegate, scope) of an item file's `Decided` value, or None outside its form (v3.4)."""
    head, sep, label = str(value).partition(CONSEQUENCE_SEP)
    label = label.strip(" \t")
    day, by_sep, by = head.partition(" by ")
    if not sep or not label or not _real_day(day):
        return None
    if not by_sep:
        return label, date.fromisoformat(day), None, None, None
    if is_person(by):
        return label, date.fromisoformat(day), by, None, None
    m = DECIDED_DELEGATED_RE.fullmatch(by)
    if m is None:
        return None
    return label, date.fromisoformat(day), m.group("person"), m.group("delegate"), m.group("scope")


def parse_decided_value(value: str) -> tuple[str, date, str | None] | None:
    """An item file's `Decided` value, `<date>[ by <person>] — <label>`, as (label, date, by), ``by`` None when it
    names no one; None outside that form (v3.0). The person is only the `by <person>` before the first ` — `: the
    label runs to the line's end and is never split on a trailing `(by …)`. A delegated value (v3.4),
    `<date> by <delegate> for <person> (<scope>) — <label>`, returns the **person** as ``by``:
    parse_decided_delegation() reads its delegate and scope."""
    got = _decided_value(value)
    return got[:3] if got else None


def parse_decided_delegation(value: str) -> tuple[str, str] | None:
    """A delegated `Decided` value's ``(delegate, scope)`` (v3.4), or None for an undelegated value or one outside
    the form."""
    got = _decided_value(value)
    return (got[3], got[4]) if got and got[3] is not None else None


def _decided_render(day: date, by: str | None, delegate: str | None, scope: str | None, label: str) -> str:
    """A `Decided` value as the writers write it (v3.4): `<date>[ by <person>[ for …]]`, delegated as
    `<date> by <delegate> for <person> (<scope>) — <label>`."""
    if delegate is not None:
        return f"{day.isoformat()} by {delegate} for {by} ({scope}) — {label}"
    return f"{day.isoformat()}{f' by {by}' if by else ''} — {label}"


def parse_closed_value(value: str) -> tuple[date, str | None] | None:
    """An item file's `Closed` value, `<date>` or `<date> — <why>`, as (date, why), ``why`` None for a bare date;
    None outside that form (v3.0)."""
    day, sep, why = str(value).partition(CONSEQUENCE_SEP)
    why = why.strip(" \t")
    if not _real_day(day) or (sep and not why):
        return None
    return date.fromisoformat(day), why or None


def parse_answers_value(value: str) -> list[str]:
    """An item file's `Answers` (or `Lifts`) value as its written answers (v3.0): split on each bar not after a
    `\\`, `\\|` read as a bar, each trimmed, an empty one dropped (`Go | | No` offers `Go` and `No`)."""
    pieces = (a.replace("\\|", "|").strip() for a in ANSWER_SPLIT_RE.split(str(value)))
    return [a for a in pieces if a]


def _item_layout(text: str) -> tuple[list[str], list[str], int, int, int, int | None] | None:
    """An item file cut at `\\n` alone (``_lf_lines()``): (its lines with their endings, the same without them, its
    one trailing `\\r` dropped too, the heading's index, the header block's first and end index, the `**Log:**`
    lead's index or None), or None when the text is no item file: its first non-blank line does not open `## `,
    or the next non-blank line is no header field."""
    raw = _lf_lines(text)
    bare = [ln.removesuffix("\n").removesuffix("\r") for ln in raw]

    def blank(i: int) -> bool:
        return not bare[i].strip(" \t")
    h = next((i for i in range(len(bare)) if not blank(i)), None)
    if h is None or not bare[h].startswith("## "):
        return None
    a = next((i for i in range(h + 1, len(bare)) if not blank(i)), None)
    if a is None or not FIELD_RE.match(bare[a]):
        return None
    b = a
    while b < len(bare) and not blank(b):
        b += 1
    log = next((i for i in range(b, len(bare)) if bare[i].rstrip(" \t") == ITEM_LOG_LEAD), None)
    return raw, bare, h, a, b, log


def _item_reply(line: str) -> tuple[str, str, str] | None:
    """A Log line read as a reply, (by, YYYY-MM-DD, words), or None: another shape, or empty words."""
    m = ITEM_REPLY_RE.fullmatch(line)
    words = m.group("words").strip(" \t") if m else ""
    return (m.group("by"), m.group("date"), words) if words else None


def parse_item(text: str, path: str = "") -> BoardItem | None:
    """One item file (v3.0, SPEC *The board as a directory*) as a BoardItem, or None when the text is no item
    file. ``path`` is the file's path relative to the board's directory: its name gives the ``id`` (None when its
    stem is no id) and its place the ``closed``: under `archive/` the `Closed:` value, or (None, None) with none
    in its form; elsewhere the `Closed:` value, or None (open). Each header value is read bare by its own reader;
    one not in its form is kept in ``fields`` and read as the field absent, but `Due`, which is ``bad_due``. A
    field is read on any kind. ``text`` is ``""`` and ``line`` 0, as for no v2 line."""
    lay = _item_layout(text)
    if lay is None:
        return None
    _, bare, h, a, b, log = lay
    fields: list[tuple[str, str]] = []
    got: dict[str, str] = {}
    for ln in bare[a:b]:
        m = FIELD_RE.match(ln)
        if m:
            fields.append((m.group(1), m.group(2)))
            got.setdefault(field_key(m.group(1)), m.group(2))  # the first of a name wins

    def day(name: str) -> date | None:
        v = got.get(field_key(name))
        return date.fromisoformat(v) if v is not None and _real_day(v) else None
    kind = (got.get("kind") or "").lower()
    kind = kind if kind in KINDS else None
    due, bad = day("Due"), None
    if "due" in got and due is None:
        bad = got["due"]
    fyi_due = kind == "fyi" and (due is not None or bad is not None)
    if kind == "fyi":
        due, bad = None, None  # an fyi is never due
    raw_answers = parse_answers_value(got["answers"]) if "answers" in got else []
    split = [split_answer(x) for x in raw_answers]
    marked = [lbl for lbl, _, mk in split if mk]
    parts: list[str] = []
    if "parts" in got and all(ITEM_ENTRY_ID_RE.fullmatch(x) for x in got["parts"].split(", ")):
        for x in got["parts"].split(", "):
            if ref_key(x) not in {ref_key(o) for o in parts}:
                parts.append(x)
    doer = doer_value(got["doer"]) if "doer" in got else None
    decided = _decided_value(got["decided"]) if "decided" in got else None
    scope = got.get("scope")
    scope = scope if is_person(scope) else None
    closed = parse_closed_value(got["closed"]) if "closed" in got else None
    if str(path).startswith(f"{LEDGER_ARCHIVE}/"):
        closed = closed or (None, None)
    session, _, host = (got.get("session") or "").partition(" on ")
    name = str(path).rsplit("/", 1)[-1]
    stem = name.removesuffix(".md") if name.endswith(".md") else None
    end = log if log is not None else len(bare)
    detail = bare[b:end]
    while detail and not detail[0].strip(" \t"):
        detail.pop(0)
    while detail and not detail[-1].strip(" \t"):
        detail.pop()
    replies = [r for r in (_item_reply(ln) for ln in bare[log + 1:]) if r] if log is not None else []
    return BoardItem(
        due=due, answers=[lbl for lbl, _, _ in split], default=marked[0] if len(marked) == 1 else None,
        consequences=[c for _, c, _ in split], decided=decided[:2] if decided else None,
        decided_by=decided[2] if decided else None, decided_delegate=decided[3] if decided else None,
        decided_scope=decided[4] if decided else None, scope=scope, bad_due=bad, kind=kind, fyi_due=fyi_due, detail=detail,
        hide_until=day("Hide until"), lifts=parse_answers_value(got["lifts"]) if "lifts" in got else None,
        parts=parts, doer=(*doer, got["doer"]) if doer else None,
        id=stem if is_item_id(stem) else None, path=str(path), words=bare[h][3:].strip(" \t"), added=day("Added"),
        session=session or None, host=host or None, context=got.get("context"), closed=closed, replies=replies,
        fields=fields, raw=text)


def _item_read(it: BoardItem) -> tuple:
    """What a reader reads of an item file, every attribute but its spelling (``fields``, ``raw``), its place
    (``id``, ``path``) and its ``closed`` (an edit's own), for a read-back to compare."""
    return (it.words, it.kind, it.added, it.session, it.host, it.context, it.parts, it.doer, it.scope, it.due,
            it.bad_due, it.fyi_due, it.hide_until, it.answers, it.consequences, it.default, it.lifts, it.decided,
            it.decided_by, it.decided_delegate, it.decided_scope, it.detail, it.replies)


def _item_value(value: object, what: str, *, empty: bool = False) -> str:
    """``value`` as an item file's value (v3.0): whitespace collapsed, one line; refused when it is more than one
    line, or empty unless ``empty``. A field's name is words: the value is a line of its own."""
    raw = str(value if value is not None else "").strip()
    if len(raw.splitlines()) > 1:
        raise Refused(f"{what} is one line: put the rest on that line")
    words = " ".join(raw.split())
    if not words and not empty:
        raise Refused(f"{what} is empty")
    return words


def _item_render(heading: str, header: list[tuple[str, str]], body: list[str], log: list[str] | None = None) -> str:
    """An item file from its parts, `\\n`-ended, one blank line between them; ``log`` None for no Log."""
    parts = [f"## {heading}", "\n".join(f"**{n}:** {v}" for n, v in header)]
    parts += ["\n".join(body)] if body else []
    parts += ["\n".join([ITEM_LOG_LEAD, *log])] if log is not None else []
    return "\n\n".join(parts) + "\n"


def _written_answer(lbl: str, cons: str, marked: bool) -> str:
    """One answer as an `Answers` value writes it: the label, its mark, its consequence; a bar as `\\|`."""
    return (lbl.replace("|", "\\|") + (" (default)" if marked else "")
            + (CONSEQUENCE_SEP + cons.replace("|", "\\|") if cons else ""))


def item_file(text: str, due: str | None, today: str, session: str | None, host: str | None,
              context: str | None, *, kind: str | None = None, answers: list[str] | None = None,
              default: int | None = None, detail: Mapping | None = None, hide_until: str | None = None,
              lifts: list[str] | None = None, parts: list[str] | None = None, doer: str | None = None,
              scope: str | None = None) -> str:
    """A new item file (v3.0, SPEC *Edits*), `\\n`-ended: `## <text>`, a blank line, the header block
    (`Kind` when given, `Added: <today>`, `Session` when there is one, `Context`, then `Parts`, `Doer`, `Scope`, `Due`,
    `Hide until`, `Answers` and `Lifts` as given) and, after a blank line, the detail block at column 0. It takes
    the arguments v2's ``item_line()`` took and keeps its refusals that still mean something (a value of more than one line, a
    host with no session, a kind's rules, the `Parts` and `Lifts` rules, a look's fixed pair, a doubled
    Recommended label, a doer off an act or outside its form, a result that does not read back), a scope (v3.4) off
    a decide or that is no name, but no field's
    name is refused anywhere: each value is a line of its own. No period is added to the text."""
    if kind is not None and kind not in KINDS:
        raise Refused(f"a kind is one of {', '.join(KINDS)}, not {kind!r}")
    if parts is not None:
        if kind != "decide":
            raise Refused(f"only a decide lists its parts (parts), not {_a_kind(kind)}")
        if not isinstance(parts, (list, tuple)):
            raise Refused(f"parts is a list of ids, not {type(parts).__name__}")
        parts = list(parts)
    want_doer = None
    if doer is not None:
        if kind != "act":
            raise Refused(f"only an act names who does its step (doer), not {_a_kind(kind)}")
        got_doer = doer_value(doer) if isinstance(doer, str) else None
        if got_doer is None or (got_doer[0] == "team" and doer != f"team {got_doer[1]}"):
            raise Refused(f"a doer is a repo, `<repo>` not ending in `.`, or a team, `team <name>` with one space, "
                          f"not {doer!r}")
        want_doer = (*got_doer, doer)
    if scope is not None:
        if kind != "decide":
            raise Refused(f"only a decide names its scope, not {_a_kind(kind)}")
        if not is_person(scope):
            raise Refused(f"a scope is one name, not {scope!r}")
    words = _item_value(text, "an item's text")
    today = _civil_date(today, "today is written")
    if kind == "fyi":
        if due is not None:
            raise Refused("an fyi carries no Due date — give due as None")
    elif due is None:
        raise Refused(f"{_a_kind(kind)} needs its Due date")
    else:
        due = _civil_date(due, "an item's Due date is written")
    if host is not None and session is None:
        raise Refused("a host is written only with its session: give the session too")
    for what, name in (("session", session), ("host", host)):
        if name is not None and (not str(name) or HEAD_NAME_BAD_RE.search(str(name))):
            raise Refused(f"a {what} name holds no whitespace and none of ` , ; ( ) — not {name!r}")
    ctx = _item_value(context, "the context", empty=True).removesuffix(".").rstrip() or "none"
    if parts is not None:
        fault = _parts_fault(ctx, parts)
        if fault is not None:
            raise Refused(fault)
        parts = sorted(parts, key=_num)

    offered = _answer_parts(answers) if answers is not None else []
    if kind == "decide":
        if len(offered) < 2:
            raise Refused("a decide offers two or more answers")
        if default is not None and (type(default) is not int or not 0 <= default < len(offered)):
            raise Refused(f"default is the index of one of the {len(offered)} answers, not {default!r}")
        if (two := _two_forms_one_head([lbl for lbl, _ in offered])) is not None:
            raise Refused(f"two answers are forms with one head, {two}: a fill could not say which")
        if default is not None and is_form(offered[default][0]):
            raise Refused("a form cannot be the default: pressing it sends no words")
        missing = [p for p in DECIDE_NEEDS if p not in (detail or {})]
        if missing:
            raise Refused(f"a decide needs its detail block's {', '.join(missing)}")
    elif kind == "look":
        if answers is not None:
            raise Refused("a look's answers are the writer's (Works | Not right: <what>): give none")
        if default is not None and (type(default) is not int or default != 0):
            raise Refused("a look's default is 0 (Works), or None")
        offered = [(a, "") for a in LIVE_LOOK_ANSWERS]
    else:
        if answers is not None:
            raise Refused(f"{_a_kind(kind)} carries no answers: a question with answers is a decide")
        if default is not None:
            raise Refused("default marks one of a decide's or a look's answers: there are none")

    lifted: list[str] = []
    if lifts is not None:
        if kind != "decide":
            raise Refused("only a decide names the answers that lift (lifts)")
        by_label = {lbl.lower(): lbl for lbl, _ in offered}
        for x in lifts:
            name = " ".join(str(x or "").split())
            if name.lower() not in by_label:
                raise Refused(f"a lifting answer is one of the item's answers, not {name!r}")
            if by_label[name.lower()] in lifted:
                raise Refused(f"{name!r} is named twice among the lifting answers")
            lifted.append(by_label[name.lower()])
        if not lifted:
            raise Refused("lifts names one or more of the answers, or is None (`Go`)")
        if [x.lower() for x in lifted] == ["go"]:
            lifted = []  # `Go` alone is what no Lifts means: it is not written
    if kind == "decide" and (lifted or lifts is not None or CONTEXT_ANY_GATE_RE.search(ctx)) \
            and len({ref_key(x.group(0)) for x in _ref_re().finditer(ctx)}) != 1:
        raise Refused("a decide that lifts a gate names exactly one entry in its context")
    waits = [x for x in lifted if waiting_only(x)]
    if waits:
        raise Refused(f"{waits[0]!r} only keeps the gate waiting — it never lifts (v2.4)")
    label = offered[default][0] if offered and default is not None else None
    body = _detail_lines(detail, label if kind == "decide" else None) if detail is not None else []
    if parts is not None and not any(_lifting(lbl, lifted or None, [x for x, _ in offered]) for lbl, _ in offered):
        raise Refused("a decide with parts offers an answer that lifts (Go, or one named in lifts): "
                      "a snapshot no answer lifts is a question no press can act on")
    if hide_until is not None:
        hide_until = _civil_date(hide_until, "hide_until")

    header = [("Kind", kind)] if kind else []
    header.append(("Added", today))
    if session is not None:
        header.append(("Session", f"{session}{f' on {host}' if host is not None else ''}"))
    header.append(("Context", ctx))
    header += [("Parts", ", ".join(parts))] if parts else []
    header += [("Doer", doer)] if doer is not None else []
    header += [("Scope", scope)] if scope is not None else []
    header += [("Due", due)] if due is not None else []
    header += [("Hide until", hide_until)] if hide_until is not None else []
    if offered:
        header.append(("Answers", " | ".join(_written_answer(lbl, c, i == default) for i, (lbl, c) in enumerate(offered))))
    if lifted:
        header.append(("Lifts", " | ".join(x.replace("|", "\\|") for x in lifted)))
    new = _item_render(words, header, body)

    got = parse_item(new)
    if got is None or (got.words, got.kind, got.added and got.added.isoformat(), got.session, got.host, got.context,
                       got.due and got.due.isoformat(), got.answers, got.consequences, got.default, got.detail,
                       got.hide_until and got.hide_until.isoformat(), got.lifts, got.parts, got.doer, got.scope) \
            != (words, kind, today, session, host, ctx, due, [lbl for lbl, _ in offered], [c for _, c in offered],
                label, body, hide_until, lifted or None, parts or [], want_doer, scope) \
            or got.decided is not None or got.closed is not None or got.replies or got.fyi_due or got.bad_due \
            or [n for n, _ in got.fields] != [n for n, _ in header]:
        raise Refused("the board's reader would not read this item back as meant — rephrase it")
    return new


def decided_file(title: str, ref: str, answers: list[str], default: int | None, words: str, today: str,
                 by: str | None = None) -> str:
    """A new item file already decided (v3.0), for a person's answer given elsewhere (on a ledger entry):
    `## <title>`, a `decide` with no `Session`, its `Context` the ref, `Due` today, its `Answers` (a form written
    unmarked, its words as given) and `Decided: <today>[ by <by>] — <words>`, words that fill a form written as
    its fill, the head as offered (``fill_form()``, as a decide writes them). It takes the arguments v2's
    ``decided_line()`` took; refused for empty words, words that are a form unfilled (*<head> needs its words*),
    a value of more than one line, a ``by`` outside the person grammar, or a file the reader would not read back.
    An answer ending in `(by …)` is words."""
    today = _civil_date(today, "today is written")
    ref = _item_value(ref, "the ref")
    head = _item_value(title, "the title", empty=True) or ref
    said = _item_value(words, "a decision's words") if str(words or "").strip() else ""
    if not said:
        raise Refused("a decision needs its words: one of the entry's answers, or what you typed")
    by = " ".join(str(by or "").split()) or None
    if by is not None and not is_person(by):
        raise Refused(f"who answered, {by!r}, is not a person's name (letters, digits, `_`, `-`, dot-separated)")
    opts, given = [], []
    for i, a in enumerate(answers or ()):
        if not str(a).strip():
            continue
        given.append(_item_value(a, "an answer"))
        label, cons, _ = split_answer(given[-1])
        opts.append(_written_answer(label, cons, i == default and not is_form(label)))  # v2.8: no mark on a form
    said = fill_form(said, given) or said  # decide's rule (v2.8): a form's fill, the head as offered (unescaped)
    header = [("Kind", "decide"), ("Added", today), ("Context", ref), ("Due", today)]
    header += [("Answers", " | ".join(opts))] if opts else []
    header.append(("Decided", f"{today}{f' by {by}' if by else ''} — {said}"))
    new = _item_render(head, header, [])
    got = parse_item(new)
    if got is None or got.decided != (said, date.fromisoformat(today)) or got.decided_by != by:
        raise Refused(f"the board's reader would not read back 'Decided: {said}': say it in other words")
    if got.context != ref or got.words != head or got.session is not None or got.kind != "decide":
        raise Refused(f"the board's reader would not read back 'Context: {ref}' on this entry's item")
    return new


def edit_item(text: str, action: str, *, to: date | None = None, answer: str | None = None,
              why: str | None = None, reply: str | None = None, by: str | None = None,
              today: date | None = None, close: bool = False, delegate: str | None = None) -> str:
    """The open item file ``text`` after ``action`` (v3.0, SPEC *Edits*): snooze (`Hide until` set to
    ``to``), due (`Due` set to ``to``), done (`Closed: <today>[ — <why>]`), decide (`Decided: <today>[ by <by>] —
    <answer>`, a form's fill written as its fill; with ``close``, on an item whose Context names exactly one
    gate, also `Closed: <today> — kept waiting` or `— lifted`), reply (`- <today>: <by>: <reply>` appended to the
    Log, which it opens after the body when there is none). A field set that is there is rewritten in place; one added goes
    right after the last known field before it in the header order, or first in the header block. The line added
    or rewritten ends as the file's first line does; every other byte is kept. Raises Refused for a closed item
    and for any result the reader would not read back as meant. With ``delegate`` (v3.4, a decide only), the answer
    is written in the delegated form, `<date> by <delegate> for <by> (<scope>) — <answer>`, the scope read from the
    item's `Scope`: refused on an item with no `Scope` or that is not a `decide`, with no ``by``, or with a delegate
    that is no name or is ``by``. Whether a grant covers it is the caller's (delegate_problem())."""
    today = today or date.today()  # noqa: DTZ011  # a civil date, as the readers use
    lay = _item_layout(text)
    it = parse_item(text)
    if lay is None or it is None:
        raise Refused("the text is not an item file")
    if it.closed is not None:
        raise Refused("the item is closed: an edit changes an open item")
    if close and action != "decide":
        raise Refused("only a decide closes the item it answers (close)")
    if delegate is not None and action != "decide":
        raise Refused("--delegate is a decide's")
    raw, bare, _, a, b, _ = lay
    eol = "\r\n" if raw[0].endswith("\r\n") else "\n"
    lines = list(raw)

    def ended(i: int) -> None:  # a line something now follows ends as the file's lines do
        if not lines[i].endswith("\n"):
            lines[i] += eol

    def put(name: str, value: str) -> None:
        nonlocal b
        order = ITEM_FIELDS.index(name)
        at, after = None, None
        for i in range(a, b):
            m = FIELD_RE.match(bare[i])
            known = ITEM_FIELD_KEYS.get(field_key(m.group(1))) if m else None
            if known == name and at is None:
                at = i
            elif known is not None and ITEM_FIELDS.index(known) < order \
                    and (after is None or ITEM_FIELDS.index(known) >= after[1]):
                after = (i, ITEM_FIELDS.index(known))
        new_line = f"**{name}:** {value}"
        if at is not None:
            lines[at] = new_line + (eol if lines[at].endswith("\n") else "")
            bare[at] = new_line
            return
        i = after[0] + 1 if after else a
        if i > 0:
            ended(i - 1)
        lines.insert(i, new_line + eol)
        bare.insert(i, new_line)
        b += 1

    if action in ("snooze", "due"):
        if to is None:
            raise Refused(f"a {action} needs its date")
        put("Hide until" if action == "snooze" else "Due", to.isoformat())
    elif action == "done":
        why = _item_value(why, "why", empty=True)
        put("Closed", f"{today.isoformat()}{f' — {why}' if why else ''}")
    elif action == "decide":
        answer = _item_value(answer, "the answer", empty=True)
        if not answer:
            raise Refused("the answer is empty")
        answer = fill_form(answer, it.answers) or answer  # v2.8: a form's fill, the head as offered
        by = " ".join((by or "").split()) or None
        if by is not None and not is_person(by):
            raise Refused(f"who answered, {by!r}, is not a person's name (letters, digits, `_`, `-`, dot-separated)")
        scope = None
        if delegate is not None:
            delegate = " ".join(str(delegate).split())
            if not is_person(delegate):
                raise Refused(f"a delegate, {delegate!r}, is not a person's name (letters, digits, `_`, `-`, "
                              "dot-separated)")
            if by is None:
                raise Refused("a delegated answer names the person it is for (by)")
            if delegate.lower() == by.lower():
                raise Refused(f"a delegate answers for another: {delegate} is the person answering")
            scope = it.scope
            if scope is None:
                raise Refused(DELEGATE_RULES[1])
            if it.kind != "decide":  # v4.0, TD-279: a grant covers questions only
                raise Refused(DELEGATE_RULES[6])
        put("Decided", _decided_render(today, by, delegate, scope, answer))
        reason = None
        if close:  # v2.4: the answer closes the item in the same write
            if _context_gate(it.context or "")[1] is None:
                raise Refused("only an item whose Context names exactly one gate is closed by its answer")
            reason = "kept waiting" if waiting_only(answer) else "lifted" if _lifting(answer, it.lifts, it.answers) \
                else None
            if reason is None:
                raise Refused(f"{answer!r} neither lifts nor only keeps waiting — a work order stays open")
            put("Closed", f"{today.isoformat()} — {reason}")
    elif action == "reply":
        words = _item_value(reply, "the reply", empty=True)
        who = " ".join((by or "").split())
        if not words:
            raise Refused("the reply is empty — a reply needs its words")
        if not who or ":" in who or len(who) > 40:
            raise Refused(f"who replied is a name of at most 40 characters holding no `:`, not {who!r}")
        last = max(i for i in range(len(bare)) if bare[i].strip(" \t"))
        ended(last)
        add = [f"- {today.isoformat()}: {who}: {words}{eol}"]
        if lay[5] is None:
            add = [eol, f"{ITEM_LOG_LEAD}{eol}", *add]
        lines[last + 1:last + 1] = add
    else:
        raise Refused(f"unknown action {action}")

    new = "".join(lines)
    got = parse_item(new)
    want = {"snooze": {"hide_until": to}, "due": {"due": to, "bad_due": None}, "done": {}, "decide": {},
            "reply": {}}[action]
    if action == "decide":
        want = {"decided": (answer, today), "decided_by": by, "decided_delegate": delegate, "decided_scope": scope}
    if action == "reply":
        want = {"replies": [*it.replies, (who, today.isoformat(), words)]}
    meant = _item_read(_dc_replace(it, **want))
    closed = {"done": (today, why or None), "decide": (today, reason) if close else None}.get(action)
    if got is None or _item_read(got) != meant or got.closed != closed:
        raise Refused(f"the reader would not read the item back after the {action} with its other fields "
                      "unchanged — rephrase it")
    return new


def item_file_problem(text: str) -> str | None:
    """Why ``text`` is not an item file in the form the writers write (v3.0, SPEC *The form the writers write*),
    or None: a `## ` heading and one blank line; a header block of known fields, each once, in their order,
    spelled `**Name:** value` with one space; each value in its form; a kind's rules (a decided file may carry
    any answers or none); a body of detail bullets; a Log, when there is one, last and holding replies alone;
    one blank line between the parts and one `\\n` at the end. Each problem opens with its rule's tag; several
    are joined by `; `. It never judges the detail block's words."""
    if not text.endswith("\n") or text.endswith("\n\n"):
        return "file: ends in one newline"
    lines = text[:-1].split("\n")
    if any(ln.endswith("\r") for ln in lines):
        return "file: each line ends in `\\n` alone"
    problems: list[str] = []
    if not lines[0].startswith("## ") or not _item_text_ok(lines[0][3:]):
        problems.append("heading: the file opens `## <text>`, the text neither empty nor opening or ending in "
                        "whitespace")
    if len(lines) < 3 or lines[1] != "" or not lines[2]:
        return "; ".join([*problems, "heading: one blank line, then the header block"])
    b = 2
    while b < len(lines) and lines[b]:
        b += 1
    seen: dict[str, str] = {}
    last = -1
    for ln in lines[2:b]:
        m = FIELD_RE.match(ln)
        if m is None:
            problems.append(f"header: {ln!r} is no field")
            continue
        name = ITEM_FIELD_KEYS.get(field_key(m.group(1)))
        if name is None:
            problems.append(f"header: {m.group(1)} is no field of an item file")
            continue
        if name in seen:
            problems.append(f"header: {name} stands twice")
            continue
        seen[name] = m.group(2)
        if ln != f"**{name}:** {m.group(2)}":
            problems.append(f"header: written `**{name}:** <value>`, one space after the name and none at the "
                            f"line's end, not {ln!r}")
        if ITEM_FIELDS.index(name) < last:
            problems.append(f"header: {name} stands after {ITEM_FIELDS[last]}; the fields' order is "
                            f"{', '.join(ITEM_FIELDS)}")
        last = max(last, ITEM_FIELDS.index(name))
    problems += _item_values_problems(seen)
    rest = lines[b:]
    chunks: list[list[str]] = []
    for i, ln in enumerate(rest):
        if ln == "":
            if i + 1 < len(rest) and rest[i + 1] == "":
                problems.append("file: one blank line between the parts")
            chunks.append([])
        else:
            chunks[-1].append(ln)
    chunks = [c for c in chunks if c]
    logs = [i for i, c in enumerate(chunks) if c[0] == ITEM_LOG_LEAD]
    if logs and logs[0] != len(chunks) - 1:
        problems.append("log: the Log is the file's last part")
    for c in chunks[: logs[0] if logs else len(chunks)]:
        bad = [ln for ln in c if not re.fullmatch(r" *- .*", ln)]
        if bad:
            problems.append(f"body: {bad[0]!r} is no detail bullet (`- ` at column 0, or nested under one)")
    if len(chunks[: logs[0] if logs else len(chunks)]) > 1:
        problems.append("body: the detail block is one part, with no blank line inside it")
    for i in logs:
        replies = chunks[i][1:]
        if not replies:
            problems.append("log: `**Log:**` holds a reply or more")
        for ln in replies:
            r = _item_reply(ln)
            if r is None or not _real_day(r[1]) or ln != f"- {r[1]}: {r[0]}: {r[2]}" or not _item_text_ok(r[2]):
                problems.append(f"log: {ln!r} is no reply, `- YYYY-MM-DD: <name>: <words>`")
    return "; ".join(dict.fromkeys(problems)) or None


def _item_text_ok(s: str) -> bool:
    """``s`` is an item-text: not empty, opening and ending in no whitespace (the grammar's `nonspace`)."""
    return bool(s) and s[0] not in ITEM_SPACE and s[-1] not in ITEM_SPACE


def _item_values_problems(seen: Mapping[str, str]) -> list[str]:
    """The faults of an item file's header values (v3.0), ``seen`` each known field's first value: each value in
    its form, and a kind's rules as v2's ``item_problem()`` judged a line's."""
    out: list[str] = []
    kind_s = seen.get("Kind")
    kind = kind_s.lower() if kind_s is not None and kind_s.lower() in KINDS else None
    decided = "Decided" in seen
    if kind_s is not None:
        if kind is None:
            out.append(f"kind: {kind_s!r} is not a kind: one of {', '.join(KINDS)}, in lower case")
        elif kind_s != kind:
            out.append(f"kind: {kind_s!r} is written in lower case")
    if "Added" not in seen:
        out.append("added: no `Added`")
    elif not _real_day(seen["Added"]):
        out.append(f"added: {seen['Added']!r} is not a date as YYYY-MM-DD")
    if "Session" in seen and not ITEM_SESSION_RE.fullmatch(seen["Session"]):
        out.append(f"session: {seen['Session']!r} is not `<name>` or `<name> on <host>`")
    if "Context" not in seen:
        out.append("context: no `Context`")
    elif not _item_text_ok(seen["Context"]):
        out.append("context: empty, or opening or ending in whitespace")
    ctx = seen.get("Context", "")
    if "Parts" in seen:
        ids = seen["Parts"].split(", ")
        if kind != "decide":
            out.append(f"parts: {_a_kind(kind)} carries no `Parts`: only a decide asks about a parent's parts")
        if not all(ITEM_ENTRY_ID_RE.fullmatch(x) for x in ids):
            out.append("parts: `Parts` lists entry ids, `TD-n` or `<repo>#TD-n`, separated by `, `")
        elif len({ref_key(x) for x in ids}) != len(ids):
            out.append("parts: an id stands twice")
    if "Doer" in seen:
        got = doer_value(seen["Doer"])
        if kind != "act":
            out.append(f"doer: {_a_kind(kind)} carries no `Doer`: only an act names who does its step")
        if got is None:
            out.append("doer: `Doer` names a repo, `<repo>` not ending in `.`, or a team, `team <name>`")
        elif got[0] == "team" and seen["Doer"] != f"team {got[1]}":
            out.append("doer: written `team <name>`, one space after `team`")
    if "Scope" in seen:  # v3.4
        if kind != "decide":
            out.append(f"scope: {_a_kind(kind)} carries no `Scope`: only a decide names its scope")
        if not is_person(seen["Scope"]):
            out.append("scope: `Scope` is one name")
    if kind == "fyi":
        if "Due" in seen:
            out.append("due: an fyi carries no `Due`")
    elif "Due" not in seen:
        out.append("due: no `Due` (every kind but fyi carries one)")
    elif not _real_day(seen["Due"]):
        out.append(f"due: {seen['Due']!r} is not a date as YYYY-MM-DD")
    if "Hide until" in seen and not _real_day(seen["Hide until"]):
        out.append(f"hide: {seen['Hide until']!r} is not a date as YYYY-MM-DD")
    raw = seen.get("Answers")
    pieces = ANSWER_SPLIT_RE.split(raw) if raw is not None else []
    offered = [split_answer(x.replace("\\|", "|").strip()) for x in pieces]
    if raw is not None and not all(x.strip() for x in pieces):
        out.append("answers: an empty answer between bars")
    marks = sum(mk for _, _, mk in offered)
    if decided or "Closed" in seen:  # the form rules bind an open decide with no Decided alone (TD-075)
        if marks > 1:
            out.append("answers: more than one marked ` (default)`")
    elif kind == "decide":
        labels = [lb for lb, _, _ in offered]
        if len(offered) < 2:
            out.append("answers: a decide carries two or more answers")
        elif len(set(labels)) != len(labels) or not all(labels):
            out.append("answers: each answer has its own label")
        if marks > 1:
            out.append("answers: more than one marked ` (default)`")
        if (two := _two_forms_one_head(labels)) is not None:
            out.append(f"answers: two answers are forms with one head, {two}: a fill could not say which")
        if any(mk and is_form(lb) for lb, _, mk in offered):
            out.append("answers: a form cannot be the default: pressing it sends no words")
    elif kind == "look":
        if raw not in tuple(x for x in LOOK_ANSWERS):
            out.append("answers: a look carries exactly `Works | Not right: <what>`, `Works` marked ` (default)` or "
                       "not")
    elif raw is not None:
        out.append(f"answers: {_a_kind(kind)} carries no answers: a question with answers is a decide")
    if "Lifts" in seen:
        named = parse_answers_value(seen["Lifts"])
        labels = {lb.lower() for lb, _, _ in offered}
        if kind != "decide":
            out.append(f"lifts: {_a_kind(kind)} carries no `Lifts`: only a decide's answer lifts")
        if not named or not all(x.strip() for x in ANSWER_SPLIT_RE.split(seen["Lifts"])):
            out.append("lifts: `Lifts` names one or more of the answers")
        elif [x.lower() for x in named] == ["go"]:
            out.append("lifts: `Lifts: Go` is what no `Lifts` means: leave it out")
        else:
            off = [x for x in named if x.lower() not in labels]
            if off:
                out.append(f"lifts: not one of the item's answers: {', '.join(off)}")
            if len({x.lower() for x in named}) != len(named):
                out.append("lifts: an answer stands twice")
            waits = [x for x in named if waiting_only(x)]
            if waits:
                out.append(f"lifts: {', '.join(waits)} only keeps the gate waiting — it never lifts")
    if kind == "decide" and ("Parts" in seen or "Lifts" in seen or CONTEXT_ANY_GATE_RE.search(ctx)) \
            and len({ref_key(x.group(0)) for x in _ref_re().finditer(ctx)}) != 1:
        out.append("context: a decide that lifts a gate names exactly one entry in its Context")
    if decided:
        d = _decided_value(seen["Decided"])
        if d is None or seen["Decided"] != _decided_render(d[1], d[2], d[3], d[4], d[0]) or not _item_text_ok(d[0]):
            out.append("decided: `Decided` is `<date>[ by <person>[ for <person> (<scope>)]] — <label>`")
        elif d[3] is not None:  # v3.4: a delegated answer, judged on the item's text alone
            fault = _delegated_item_fault(d[3], d[2], d[4], seen.get("Scope"), ctx)
            if fault is not None:
                out.append(f"decided: {fault}")
    if "Closed" in seen:
        c = parse_closed_value(seen["Closed"])
        if c is None or seen["Closed"] != f"{c[0].isoformat()}{f' — {c[1]}' if c[1] else ''}" \
                or (c[1] is not None and not _item_text_ok(c[1])):
            out.append("closed: `Closed` is `<date>` or `<date> — <why>`")
    return out


def _delegated_item_fault(delegate: str, person: str, scope: str, item_scope: str | None, ctx: str) -> str | None:
    """Why a delegated `Decided` cannot stand on its item, read from the item's text alone (v3.4), or None: no
    `Scope`, a scope other than the item's, a delegate that is its person, a gate on another repo's entry (rule 4),
    a gated Context that is not one entry and one gate (rule 5)."""
    if item_scope is None:
        return "a delegated answer on an item with no `Scope`"
    if scope != item_scope:
        return f"a delegated answer's scope {scope} is not the item's `Scope`, {item_scope}"
    if delegate.lower() == person.lower():
        return f"a delegated answer's delegate {delegate} is its person"
    rule = _delegate_context_rule(ctx)
    if rule is not None:
        return f"a delegated answer: {DELEGATE_RULES[rule]}"
    return None


def canonical_item_file(text: str) -> str:
    """``text``, an item file, rewritten into the form the writers write (v3.0): line endings `\\n`, the known
    fields in their order and spelled so (`Kind` in lower case), any other field after them in the file's order,
    one blank line between the parts and one newline at the end. No key rests on a file's spelling, so it rewrites
    any field. Refused for no item file, for a header block it would have to lose or repeat a line of (a line that
    is no field, a repeated field), and for a result that would not read back as the same item. Idempotent."""
    lay = _item_layout(text)
    it = parse_item(text)
    if lay is None or it is None:
        raise Refused("the text is not an item file")
    _, bare, h, a, b, log = lay
    known: dict[str, str] = {}
    other: list[tuple[str, str]] = []
    keys: set[str] = set()
    for ln in bare[a:b]:
        m = FIELD_RE.match(ln)
        if m is None:
            raise Refused(f"header: {ln!r} is no field: make it one, or move it out of the header block")
        name = ITEM_FIELD_KEYS.get(field_key(m.group(1)))
        if field_key(m.group(1)) in keys:
            raise Refused(f"header: {m.group(1)} stands twice: keep one")
        keys.add(field_key(m.group(1)))
        if name is None:
            other.append((m.group(1), m.group(2)))
        else:
            known[name] = m.group(2).lower() if name == "Kind" else m.group(2)
    header = [(n, known[n]) for n in ITEM_FIELDS if n in known] + other
    logged = [ln for ln in bare[log + 1:] if ln.strip(" \t")] if log is not None else None
    new = _item_render(it.words, header, it.detail, logged)
    if new == text:
        return text
    got = parse_item(new)
    if got is None or _item_read(got) != _item_read(it) or got.closed != it.closed:
        raise Refused("the rewrite would change what the reader reads: fix the file by hand")
    return new


# ---------------------------------------------------------------------------------------------
# Reading a board (v3.0): a v3 directory and a v2 board file alike, as one Board
# ---------------------------------------------------------------------------------------------

BOARD_MAJOR = 3  # the newest board major this module reads; the ledger's is FORMAT_MAJOR
BOARD_README = "README.md"  # a v3 board's opening prose and preamble lines
BOARD_ARCHIVE = "archive"  # a v3 board's closed items, each under archive/<YYYY-MM>/
BOARD_MONTH_RE = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")  # an archive month's directory name
BOARD_FIRST_RE = re.compile(r"^(?:## [A-Z]{2,6}-\d+:|\s*-\s*\[[ xX]\]\s)", re.MULTILINE)  # where a file's preamble ends
BOARD_PROBLEMS_RULES = 10  # rules 1-10 are Board.problems'; 11-16 board_dir_problems()' alone


@dataclass
class Board:
    """A board as ``load_board()`` reads it (v3.0, SPEC *Reading a board*). ``form`` is how it was read: ``"dir"``
    from a directory (through a stub too), ``"file"`` from one file and its archive, None for an empty Board read
    from nothing; every reader turns on it. ``major`` serves the version check alone. ``path`` is the path
    ``load_board()`` was given. ``preamble`` is `README.md`'s text, or a file's text before its first item;
    ``items`` the open items and ``closed`` every closed item read, in the board's order; ``problems`` what the
    read skipped or could not settle, ``(path, problem)``."""
    form: str | None
    path: str
    major: int | None
    preamble: str = ""
    items: list[BoardItem] = field(default_factory=list)
    closed: list[BoardItem] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)


def _declared_major(text: str, file: bool) -> int | None:
    """The `Ledgerboard: N` a board declares, or None: on a file above its first item, as format_major() reads
    it; in a `README.md` on every line. HTML comments are no line of it."""
    pre = COMMENT_RE.sub("", text)
    if file:
        first = BOARD_FIRST_RE.search(pre)
        pre = pre[: first.start() if first else len(pre)]
    m = VERSION_RE.search(pre)
    return int(m.group(1)) if m else None


def board_major(text: str, file: bool = False) -> int:
    """A board's major (v3.0): the `Ledgerboard: N` it declares. ``file`` False reads a v3 board's `README.md`,
    every line of it outside HTML comments (3 when it declares none); ``file`` True a board file, the lines above
    its first item, as format_major() reads a ledger's, but 2 when it declares none: a board's v1 and v2 are one
    format."""
    got = _declared_major(text, file)
    return got if got is not None else (2 if file else 3)


def _basename(path: str) -> str:
    return str(path).rstrip("/").rsplit("/", 1)[-1]


def _sorted_problems(found: list[tuple[str, int, int, str]], every: bool) -> list[tuple[str, str]]:
    """Problems as ``(path, problem)``, sorted by path, then rule, then line (rules 1-10 alone unless ``every``)."""
    return [(p, msg) for p, rule, _, msg in sorted(found, key=lambda f: (f[0], f[1], f[2]))
            if every or rule <= BOARD_PROBLEMS_RULES]


def load_board(path: str, ls: Ls, read: Read, *, since: date | None = None) -> Board:
    """The board at ``path`` as a ``Board`` (v3.0, SPEC *Reading a board*), whichever major it is written in.

    In this order: ``ls(path)`` not None is a directory (``form`` ``"dir"``): `README.md`, each `<id>.md` in it,
    and each month under `archive/` and its files. Else ``read(path)`` a text is a stub (it declares
    `Ledgerboard: 3` or newer and holds no item: the directory beside it, its name less `.md`), a file declaring
    3 or newer that holds items (read as a file, rule 5), or a v2 board file read with its archive beside it
    (``<stem>_archive.md``) by the v2 line reader (``form`` ``"file"``). Else the path is missing: an empty Board,
    ``form`` and ``major`` None. ``since``, a date, leaves a directory's archive months before its month unread; a
    file ignores it. Never raises: what the read skipped or could not settle is in ``problems``."""
    return _load_board(path, ls, read, since, False)[0]


def unread_board_files(path: str, ls: Ls, read: Read) -> list[tuple[str, str]]:
    """``(file, why)`` for each ``.md`` file of the board directory at ``path`` that the read skipped: it may be an
    item still asking (SPEC *Moving a repo*)."""
    return [(p, why) for p, why in board_dir_problems(path, ls, read)
            if "/" not in p and p.endswith(".md") and p != BOARD_README
            and why.startswith(("no item:", "unreadable:", "name:"))]


def board_dir_problems(path: str, ls: Ls, read: Read) -> list[tuple[str, str]]:
    """Damage a hand edit or a merge can do to the board at ``path`` (v3.0), ``(path, problem)``, sorted by path,
    then rule, then line; never raises. On a board read from a directory every rule of *Reading a board*'s
    ``problems``, the board read whole (no ``since``); on one read from a file, ``Board.problems`` alone."""
    board, every = _load_board(path, ls, read, None, True)
    return every if board.form == "dir" else board.problems


def _load_board(path: str, ls: Ls, read: Read, since: date | None, full: bool
                ) -> tuple[Board, list[tuple[str, str]]]:
    names = ls(path)
    if names is not None:
        return _read_board_dir(path, names, ls, read, since, full, None, path)
    text = read(path)
    if text is None:
        return Board(None, path, None), []
    major = board_major(text, file=True)
    if major >= BOARD_MAJOR and not any(ANY_ITEM_RE.match(ln) for ln in text.splitlines()):
        d = str(path)[:-3] if str(path).endswith(".md") else None
        dn = ls(d) if d is not None else None
        if dn is None:
            got = [(_basename(path), f"stub: declares Ledgerboard: {major} and holds no item, but its directory, "
                                     f"{_basename(d or path)}/, is missing; nothing was read")]
            return Board(None, path, major, problems=got), got
        return _read_board_dir(d, dn, ls, read, since, full, major, path)
    board = _read_board_file(path, text, read(archive_path(path)) or "", major)
    return board, board.problems


def _read_board_file(path: str, text: str, archive: str, major: int) -> Board:
    """A board file and its archive read by the v2 line reader (v3.0): the twin rule by id across the two."""
    name, aname = _basename(path), _basename(archive_path(path))
    found: list[tuple[str, int, int, str]] = []
    if major >= BOARD_MAJOR:
        found.append((name, 5, 0, f"file: declares Ledgerboard: {major} and holds items, so it is no stub; read "
                                  "as a board file"))
    opens = _parse_open(text, warn=False, twins=False)
    on_board = parse_closed_items(text)
    in_archive = parse_closed_items(archive)

    def ident(it: BoardItem) -> tuple[str, str]:
        return ("id", it.id) if it.id is not None else ("key", item_key(it.raw))
    shut = {ident(it) for it in [*on_board, *in_archive]}
    items = [it for it in opens if ident(it) not in shut]
    for what, group in (("open", [(name, it) for it in items]),
                        ("closed", [*((name, it) for it in on_board), *((aname, it) for it in in_archive)])):
        by: dict[tuple[str, str], list[tuple[str, BoardItem]]] = {}
        for src, it in group:
            by.setdefault(ident(it), []).append((src, it))
        for (kind, key), held in by.items():
            if len(held) < 2:
                continue
            where = ", ".join(f"{src}:{it.line}" for src, it in held)
            src = name if any(s == name for s, _ in held) else aname
            first = min(it.line for s, it in held if s == src)
            found.append((src, 10, first, f"duplicate: {key} is the id of {len(held)} {what} lines ({where}); each is "
                                          "read" if kind == "id" else
                          f"duplicate: {len(held)} {what} lines with no date share one key ({where}); each is read"))
    pre: list[str] = []
    for ln in text.splitlines(keepends=True):
        if ANY_ITEM_RE.match(ln):
            break
        pre.append(ln)
    return Board("file", path, major, "".join(pre), items, [*on_board, *in_archive], _sorted_problems(found, False))


def _field_line(it: BoardItem, name: str) -> int:
    """The 1-based line of an item file's first header field named ``name`` (as field_key() compares), or 0."""
    for n, ln in enumerate(_lf_lines(it.raw), start=1):
        m = FIELD_RE.match(ln.removesuffix("\n").removesuffix("\r"))
        if m and field_key(m.group(1)) == field_key(name):
            return n
    return 0


def _item_dir_problems(it: BoardItem) -> list[tuple[int, int, str]]:
    """``(rule, line, problem)`` of rules 12-16 for one item file read from a directory (v3.0)."""
    out: list[tuple[int, int, str]] = []
    lay = _item_layout(it.raw)
    if lay is None:
        return out
    _, bare, _, a, b, _ = lay
    for i in range(a, b):
        if not FIELD_RE.match(bare[i]):
            out.append((12, i + 1, f"header: {bare[i]!r} is no field; it is kept, in no field"))
    if it.added is not None and it.id is not None and it.id[:10] != it.added.isoformat():
        out.append((13, _field_line(it, "Added"), f"added: {it.added.isoformat()} is not the id's date, {it.id[:10]}"))
    got: dict[str, str] = {}
    for n, v in it.fields:
        got.setdefault(field_key(n), v)
    kind = it.kind

    def fault(name: str, words: str) -> None:
        out.append((14, _field_line(it, name), words))
    if "decided" in got and parse_decided_value(got["decided"]) is None:
        fault("Decided", "decided: `Decided` is not `<date>[ by <person>[ for <person> (<scope>)]] — <label>`; read "
                         "as no answer")
    if "closed" in got and parse_closed_value(got["closed"]) is None:
        fault("Closed", "closed: `Closed` is not `<date>[ — <why>]`; read as no close")
    if "kind" in got:
        if got["kind"].lower() not in KINDS:
            fault("Kind", f"kind: {got['kind']!r} is not one of {', '.join(KINDS)}; read as a to-do, shown")
        elif got["kind"] != got["kind"].lower():
            fault("Kind", f"kind: {got['kind']!r} is not in lower case; read as {got['kind'].lower()}")
    if "hide until" in got and not _real_day(got["hide until"]):
        fault("Hide until", f"hide: {got['hide until']!r} is no day; read as not hidden")
    if "parts" in got and not all(ITEM_ENTRY_ID_RE.fullmatch(x) for x in got["parts"].split(", ")):
        fault("Parts", "parts: `Parts` is not entry ids separated by `, `; read as no parts")
    if "doer" in got:
        dv = doer_value(got["doer"])
        if dv is None:
            fault("Doer", "doer: `Doer` names no repo, `<repo>` not ending in `.`, and no team, `team <name>`; read "
                          "as no doer")
        elif dv[0] == "team" and got["doer"] != f"team {dv[1]}":
            fault("Doer", f"doer: written with more than one space, or a tab, after `team`; read as the team {dv[1]}")
    if "scope" in got and not is_person(got["scope"]):
        fault("Scope", "scope: `Scope` is no name; read as no scope")
    if kind == "fyi" and "due" in got:
        fault("Due", "due: an fyi carries no `Due`; read as fyi_due")
    for key, name, takes in (("parts", "Parts", ("decide",)), ("lifts", "Lifts", ("decide",)),
                             ("doer", "Doer", ("act",)), ("scope", "Scope", ("decide",)),
                             ("answers", "Answers", ("decide", "look"))):
        if key in got and kind not in takes:
            fault(name, f"{key}: {_a_kind(kind)} carries no `{name}`; read as written")
    archived = it.path.startswith(f"{BOARD_ARCHIVE}/")
    if not archived and it.closed is not None:
        out.append((15, _field_line(it, "Closed"), "closed: a `Closed` on a file outside archive/; read as closed"))
    if archived and it.closed is not None and it.closed[0] is not None \
            and it.path.split("/")[1] != it.closed[0].isoformat()[:7]:
        out.append((16, _field_line(it, "Closed"), f"closed: filed under archive/{it.path.split('/')[1]}/, but its "
                                                   f"`Closed` is {it.closed[0].isoformat()}; read as closed"))
    return out


def _read_board_dir(d: str, names: list[str], ls: Ls, read: Read, since: date | None, full: bool,
                    stub_major: int | None, given: str) -> tuple[Board, list[tuple[str, str]]]:
    """A v3 board's directory read (v3.0): `README.md`, its item files and its archive's months."""
    found: list[tuple[str, int, int, str]] = []
    readme = None
    if BOARD_README in names:
        readme = read(_sub(d, BOARD_README))
        if readme is None:
            found.append((BOARD_README, 1, 0, "unreadable: the file could not be read; skipped"))
    else:
        found.append((BOARD_README, 3, 0, "readme: no README.md; the board is read as Ledgerboard: 3"))
    declared = _declared_major(readme, False) if readme is not None else None
    if readme is not None and declared is None:
        found.append((BOARD_README, 3, 0, "readme: declares no `Ledgerboard:` major; the board is read as "
                                          "Ledgerboard: 3"))
    elif declared is not None and declared < BOARD_MAJOR:
        found.append((BOARD_README, 4, 0, f"readme: declares Ledgerboard: {declared}, but the board is a directory; "
                                          "read as a directory"))
    major = declared if declared is not None else BOARD_MAJOR
    if stub_major is not None:
        major = max(major, stub_major)
    files: list[str] = []
    for n in names:
        if n.endswith("/"):
            if n != f"{BOARD_ARCHIVE}/":
                found.append((n, 11, 0, "name: a directory other than archive/; not read"))
        elif n != BOARD_README:
            if n.endswith(".md") and is_item_id(n[:-3]):
                files.append(n)
            else:
                found.append((n, 11, 0, "name: not an item file, `<id>.md`; not read"))
    month_floor = since.isoformat()[:7] if since is not None else None
    for n in ls(_sub(d, BOARD_ARCHIVE)) or []:
        rel = f"{BOARD_ARCHIVE}/{n}"
        if not n.endswith("/"):
            found.append((rel, 11, 0, "name: a file directly in archive/, outside a month; not read"))
            continue
        if not BOARD_MONTH_RE.fullmatch(n[:-1]):
            found.append((rel, 11, 0, "name: not a month, `YYYY-MM`, under archive/; not read"))
            continue
        if month_floor is not None and n[:-1] < month_floor:
            continue
        for m in ls(_sub(d, rel.rstrip("/"))) or []:
            if m.endswith("/"):
                found.append((f"{rel}{m}", 11, 0, "name: a directory in a month; not read"))
            elif m.endswith(".md") and is_item_id(m[:-3]):
                files.append(f"{rel}{m}")
            else:
                found.append((f"{rel}{m}", 11, 0, "name: not an item file, `<id>.md`; not read"))
    read_items: list[BoardItem] = []
    for rel in files:
        text = read(_sub(d, rel))
        if text is None:
            found.append((rel, 1, 0, "unreadable: the file could not be read; skipped"))
            continue
        it = parse_item(text, rel)
        if it is None:
            found.append((rel, 2, 0, "no item: its first non-blank line does not open `## `, or the next non-blank "
                                     "line is no header field; skipped"))
            continue
        read_items.append(it)
        if it.added is None:
            had = any(field_key(n) == "added" for n, _ in it.fields)
            found.append((rel, 7, _field_line(it, "Added"), "added: `Added` is no day; the item is read with no "
                                                             "date added" if had else
                          "added: no `Added`; the item is read with no date added"))
        if rel.startswith(f"{BOARD_ARCHIVE}/") and it.closed == (None, None):
            found.append((rel, 9, 0, "closed: an archived file with no `Closed` in its form; read as closed, with no "
                                     "date"))
        found += [(rel, rule, line, msg) for rule, line, msg in _item_dir_problems(it)]
    by_id: dict[str, list[BoardItem]] = {}
    for it in read_items:
        by_id.setdefault(it.id, []).append(it)
    kept: list[BoardItem] = []
    for iid, held in by_id.items():
        if len(held) == 1:
            kept.append(held[0])
            continue
        shut = [it for it in held if it.path.startswith(f"{BOARD_ARCHIVE}/")]
        win = max(shut, key=lambda it: it.path) if shut else held[0]
        kept.append(win)
        found.append((win.path, 8, 0, f"duplicate: {iid} is held by {len(held)} files "
                                      f"({', '.join(sorted(it.path for it in held))}); this archived copy is read"))
    order = sorted(kept, key=lambda it: it.id or "", reverse=True)
    board = Board("dir", given, major, readme or "", [it for it in order if it.closed is None],
                  [it for it in order if it.closed is not None], _sorted_problems(found, False))
    return board, _sorted_problems(found, True)


# ---------------------------------------------------------------------------------------------
# Migration (v3.0, SPEC *The board as a directory*, *Migration*): a v2 board split into its directory
# ---------------------------------------------------------------------------------------------

SPLIT_PREAMBLE_LINE_RE = re.compile(r"^(?:People|Answered by|Delegates|Ledgerboard):")  # a line README.md would read
SPLIT_V2_NAMES = ("user_attention_archive.md", "user_attention.md", "Needs the user", "In-flight")
SPLIT_ARCHIVE = "(archive)"  # the path split_board_notes() gives a line of the v2 archive's own text
SPLIT_HEAD_RE = re.compile(r"^(?:[A-Za-z]+\s+)?\d{4}-\d{2}-\d{2}\s*\((?P<inner>session\s[^)]*)\)")
SPLIT_SESSION_RE = re.compile(r"session\s+`?[^\s`,;)]+`?")
UP_LINK_RE = re.compile(r"(?P<lead>!?(?<!\\)\[[^\]]*\]\()(?P<target><[^<>\n]*>|[^)\s]+)"
                        r"(?=(?:\s+\"[^\"]*\"|\s+'[^']*')?\s*\))")
UP_REF_RE = re.compile(r"^(?P<lead> {0,3}\[[^\]]+\]:[ \t]*)(?P<target><[^<>\n]*>|\S+)")
UP_SKIP_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|#|/")


def _up(target: str) -> str:
    """A link's target one directory up: `../` before a relative one (a leading `./` becoming `../`), inside its
    `<…>` when bracketed; a target with a scheme, or starting `#` or `/`, as written."""
    inner, wrap = (target[1:-1], True) if target.startswith("<") else (target, False)
    if not inner or UP_SKIP_RE.match(inner):
        return target
    new = "../" + (inner[2:] if inner.startswith("./") else inner)
    return f"<{new}>" if wrap else new


def _up_text(text: str, line_start: bool) -> str:
    text = UP_LINK_RE.sub(lambda m: m.group("lead") + _up(m.group("target")), text)
    if line_start:
        text = UP_REF_RE.sub(lambda m: m.group("lead") + _up(m.group("target")), text, count=1)
    return text


def _up_links(lines: list[str]) -> list[str]:
    """``lines`` with each relative link's target (an inline link's or image's, a reference definition's) one
    directory up, outside code spans and fenced code (v3.0, `README.md` moving into the board's directory)."""
    out, fence = [], ""
    for ln in lines:
        f = FENCE_RE.match(ln)
        if f:
            mark = f.group("fence")
            if not fence:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not f.group("info").strip():
                fence = ""
            out.append(ln)
            continue
        if fence:
            out.append(ln)
            continue
        pieces, pos = [], 0
        for m in INLINE_CODE_RE.finditer(ln):
            pieces += [_up_text(ln[pos:m.start()], pos == 0), m.group(0)]
            pos = m.end()
        pieces.append(_up_text(ln[pos:], pos == 0))
        out.append("".join(pieces))
    return out


def _fenced(lines: list[str]) -> set[int]:
    """The indexes of ``lines`` inside fenced code, each fence's own lines among them (CommonMark's closing rule:
    the same character, at least as long, no info string)."""
    out, fence = set(), ""
    for i, ln in enumerate(lines):
        f = FENCE_RE.match(ln)
        if f:
            mark = f.group("fence")
            if not fence:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not f.group("info").strip():
                fence = ""
            out.add(i)
        elif fence:
            out.add(i)
    return out


def _split_text(text: str, where: str) -> tuple[list[str], list[list[tuple[int, str]]]]:
    """A v2 board's (or archive's) lines before its first item, and its carried groups: each line after the first
    item that is no item, no detail block's line and not blank, in order, with its line number, a `## ` heading
    opening the group of the lines under it (a heading with none under it dropped). Refused for a carried line
    README.md would read."""
    lines = text.splitlines()
    first = next((i for i, ln in enumerate(lines) if ANY_ITEM_RE.match(ln)), len(lines))
    taken: set[int] = set()
    for i in range(first, len(lines)):
        if ITEM_RE.match(lines[i]) or CLOSED_ITEM_RE.match(lines[i]):
            taken.add(i)
            taken.update(range(i + 1, i + 1 + len(_detail_source(lines, i + 1))))
    groups: list[list[str]] = []
    head, open_group = None, False
    fenced = _fenced(lines)
    for i in range(first, len(lines)):
        ln = lines[i]
        if i in taken or (not ln.strip() and i not in fenced):
            continue
        if ln.startswith("## ") and i not in fenced:
            head, open_group = (i + 1, ln), False
            continue
        if SPLIT_PREAMBLE_LINE_RE.match(ln):
            raise Refused(f"{where}'s line {i + 1}, {ln.split(':', 1)[0]}:, stands below the first item, where no "
                          "v2 reader reads it, and README.md would read it: move or delete it first")
        if head is not None:
            groups.append([head])
            head, open_group = None, True
        elif not open_group:
            groups.append([])
            open_group = True
        groups[-1].append((i + 1, ln))
    return lines[:first], groups


def _split_readme(pre: list[str], carried: list[list[str]]) -> str:
    """`README.md` of a split (v3.0): the board's text before its first item, `Ledgerboard: 3` under its title, the
    `## ` heading nearest the first item dropped, then the carried groups; relative links one directory up."""
    fenced = _fenced(pre)
    keep = [i for i, ln in enumerate(pre) if i in fenced or not VERSION_RE.match(ln)]
    lines = [pre[i] for i in keep]
    heads = [n for n, i in enumerate(keep) if pre[i].startswith("## ") and i not in fenced]
    if heads:
        j = heads[-1] + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        del lines[heads[-1]:j]
    while lines and not lines[-1].strip():
        lines.pop()
    first = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first is not None and lines[first].startswith("# "):
        nxt = next((i for i in range(first + 1, len(lines)) if lines[i].strip()), None)
        if nxt is None:
            lines = [*lines[:first + 1], "", "Ledgerboard: 3"]
        else:
            lines = [*lines[:first + 1], *(lines[first + 1:nxt] or [""]), "Ledgerboard: 3", *lines[nxt:]]
    else:
        rest = lines[first:] if first is not None else []
        lines = ["Ledgerboard: 3", *([""] + rest if rest else [])]
    for group in carried:
        lines += ["", *group]
    return "\n".join(_up_links(lines)) + "\n"


def _split_due(where: str, it: BoardItem) -> None:
    """Refused where v2 reads the item's `Due` as unreadable and v3 would read it otherwise: on any kind but `fyi` a
    colonless `Due <day>`, and on any kind the `Due` v2 reads lying inside the Context's words or a reply's."""
    m = ITEM_RE.match(it.raw) or CLOSED_ITEM_RE.match(it.raw)
    if m is None:
        return
    r = m.group("text").strip()
    c = CLOSED_RE.search(r) if CLOSED_ITEM_RE.match(it.raw) else None
    if c:
        r = r[: c.start()].rstrip()
    dm = DUE_RE.search(r)
    if dm and _real_day(dm.group("due")):
        at = dm.start()
    else:
        am = DUE_ATTEMPT_RE.search(r)
        if am is None:
            return
        at = am.start()
        if r[at + 3:at + 4] != ":" and it.kind != "fyi" and _real_day(am.group("raw")):
            raise Refused(f"{where}'s line {it.line} carries `Due {am.group('raw')}` with no colon, which v2 reads "
                          f"as unreadable and v3 would read as a day: write `Due: {am.group('raw')}.` first")
    rs = reply_span(r)
    if rs and rs[0] <= at < rs[1]:
        raise Refused(f"{where}'s line {it.line}: the `Due` v2 reads stands in a reply's words, where v3 would not "
                      "read it: fix it first")
    cm = CONTEXT_RE.search(_gate_body(r))
    if cm:
        shift = (rs[1] - rs[0]) if rs else 0

        def pos(p: int) -> int:
            return p + shift if rs and p > rs[0] else p
        if pos(cm.start("ctx")) <= at < pos(cm.end("ctx")):
            raise Refused(f"{where}'s line {it.line}: the `Due` v2 reads stands in the Context's words, where v3 "
                          "would not read it: fix it first")


def _split_items(board: str, archive: str) -> dict:
    """What a split of a v2 board and its archive writes (v3.0), shared by split_board() and split_board_notes():
    ``items`` each ``(item, path, open twin or None)``, the item the v2 line that supplies its file; ``readme``;
    ``archive_pre`` the archive's own lines before its first item, ``(line number, line)``, its `# ` title left
    out. Refused by the ruling's two grounds (no id or no month; two lines of one id) and a declared major above 2."""
    major = board_major(board, file=True)
    if major > 2:
        raise Refused(f"not a v2 board: declares Ledgerboard: {major}")
    opens = [("the board", it) for it in _parse_open(board, warn=False, twins=False)]
    shut = [*(("the board", it) for it in parse_closed_items(board)),
            *(("the archive", it) for it in parse_closed_items(archive))]
    for where, it in [*opens, *shut]:
        if it.id is None:
            raise Refused(f"{where}'s line {it.line} has no date, or a date that is no day of the calendar: no id can "
                          "be given it; date it first")
    for where, it in shut:
        if it.closed is None or it.closed[0] is None:
            raise Refused(f"{where}'s line {it.line} is closed with no readable `Closed:` date: no month to file it "
                          "under; date it first")
    for what, group in (("open", opens), ("closed", shut)):
        by: dict[str, list[tuple[str, BoardItem]]] = {}
        for where, it in group:
            by.setdefault(it.id, []).append((where, it))
        for iid, held in by.items():
            if len(held) > 1:
                raise Refused(f"{iid} is the id of {len(held)} {what} lines "
                              f"({', '.join(f'{w} line {it.line}' for w, it in held)}): one file each cannot be "
                              "written; keep one first")
    closed_ids = {it.id for _, it in shut}
    twins = {it.id: it for _, it in opens if it.id in closed_ids}
    items = [(it, item_path(it.id), None) for _, it in opens if it.id not in closed_ids]
    items += [(it, item_path(it.id, it.closed[0].isoformat()), twins.get(it.id)) for _, it in shut]
    for where, it in [*((w, it) for w, it in opens if it.id not in closed_ids), *shut]:
        _split_due(where, it)
    pre, carried = _split_text(board, "the board")
    apre, acarried = _split_text(archive, "the archive")
    title = next((i for i, ln in enumerate(apre) if ln.strip()), None)
    archive_pre = [(n, ln) for n, ln in enumerate(apre, 1)
                   if ln.strip() and not (n - 1 == title and ln.startswith("# "))]
    groups = [*carried, *acarried]
    readme = _split_readme(pre, [[ln for _, ln in g] for g in groups])
    at = len(readme.splitlines()) - sum(1 + len(g) for g in groups)
    moved = []
    for where, gs in (("the board", carried), ("the archive", acarried)):
        for g in gs:
            at += 1
            for n, _ in g:
                at += 1
                moved.append((at, where, n))
    return {"items": items, "readme": readme, "archive_pre": archive_pre, "carried": moved}


def _split_file(it: BoardItem) -> str:
    """A v2 item's file (v3.0): its words the heading, the fields the v2 reader reads its header, its detail block
    the body and its replies the Log."""
    log = [f"- {d}: {by}: {words}" for by, d, words in it.replies]
    return _item_render(it.words, it.fields, it.detail, log or None)


def split_board(board: str, archive: str = "") -> dict[str, str]:
    """The v3 files of a v2 board and its archive (v3.0, SPEC *Migration*), ``{path in the directory: text}``,
    every line ending in LF: `README.md`, `<id>.md` for each open item and `archive/<YYYY-MM>/<id>.md` for each
    closed one. Refused, ``Refused``, only where it cannot give an item an id or a month, where two lines of one
    kind share an id, where the read-back's records of a v2 item and its file would differ, for a board declaring
    a major above 2, a carried line README.md would read, and a `Due` v2 and v3 would read differently."""
    got = _split_items(board, archive)
    files = {BOARD_README: got["readme"]}
    for it, path, _ in got["items"]:
        files[path] = _split_file(it)
    _split_check(board, archive, files)
    return files


def _split_check(board: str, archive: str, files: dict[str, str]) -> None:
    """Refused unless ``files`` read back as the v2 board reads (*Two reads of one board compared*, at the latest day
    any item names), and ``board_dir_problems()`` names nothing in them but rule 14's carried shapes."""
    old = _read_board_file("board.md", board, archive, 2)
    ls = _dict_ls(files)
    new = load_board("", ls, files.get)
    days = [d for it in [*old.items, *old.closed]
            for d in (it.added, it.closed[0] if it.closed else None) if d is not None]
    day = max(days) if days else date(1970, 1, 1)

    def recs(group: list[BoardItem]) -> dict[str, dict]:
        out = {}
        for it in group:
            r = item_record(it, day)
            r.pop("path")
            out[it.id] = r
        return out

    def ties(b: Board) -> list[set[str]]:
        out: list[tuple[tuple, set[str]]] = []
        for it, cls, d in needs_you(b, day):
            if out and out[-1][0] == (cls, d):
                out[-1][1].add(it.id)
            else:
                out.append(((cls, d), {it.id}))
        return [g for _, g in out]
    for what in ("items", "closed"):
        a, b = recs(getattr(old, what)), recs(getattr(new, what))
        diff = sorted(set(a) ^ set(b)) or sorted(k for k in a if a[k] != b[k])
        if diff:
            raise Refused(f"the split would not read back the same items: {diff[0]} reads differently — nothing "
                          "was split")
    # no input is known to reach the ties: they are read off the records just compared. The other three differ where
    # README.md's links move one directory up, inside the line itself
    if ties(old) != ties(new) or board_people(old) != board_people(new) or answered_by(old) != answered_by(new) \
            or board_delegates(old) != board_delegates(new) or board_not_answers(old) != board_not_answers(new):
        raise Refused("the split would not read back the same board: what needs the person, People:, Answered "
                      "by:, Delegates: or Not answers: reads differently — nothing was split")
    carried = set()
    for path, text in files.items():
        it = parse_item(text, path) if path != BOARD_README else None
        if it is not None:
            carried |= {(path, msg) for rule, _, msg in _item_dir_problems(it) if rule == 14}
    bad = [f"{p}: {m}" for p, m in board_dir_problems("", ls, files.get) if (p, m) not in carried]
    if bad:
        raise Refused(f"the split would not read as its files say ({'; '.join(bad)}) — nothing was split")


def _head_extra(line: str) -> tuple[str, str]:
    """The text a v2 line's head group holds beyond its session and host, which no file holds, as ``(run-on,
    rest)`` (v3.0; the run-on v3.3): the run-on is what follows the host's match, one closing backtick dropped, up
    to the group's first ``,`` or ``;``, collapsed; the rest is the group less the session, the host's match with
    that backtick, and the run-on, collapsed and trimmed of ``,``, ``;`` and spaces."""
    m = ITEM_RE.match(line) or CLOSED_ITEM_RE.match(line)
    g = SPLIT_HEAD_RE.match(m.group("text").strip()) if m else None
    if g is None:
        return "", ""
    inner = SPLIT_SESSION_RE.sub("", g.group("inner"), count=1)
    run_on = ""
    h = HEAD_HOST_RE.search(inner)
    if h:
        end = h.end() + (inner[h.end():h.end() + 1] == "`")
        tail = inner[end:]
        cut = next((i for i, c in enumerate(tail) if c in ",;"), len(tail)) if tail[:1].isspace() else 0
        run_on = _collapsed(tail[:cut])
        inner = inner[:h.start()] + tail[cut:]
    return run_on, _collapsed(inner).strip(",; ")


def _collapsed(text: str) -> str:
    return " ".join(text.split())


def _line_decided(line: str) -> list[tuple[str, str] | None]:
    """(words, date as written) of the `Decided:` that ends a v2 line at each of its ends, or None where none does
    (v4.0): the ends are the start of its first `Closed:`, of each `Closed:` and `Decided:` after that, then its own.
    The first is the one ``item_key()`` leaves out and a closed line's file holds; an open line's own end is where
    its reader reads one. A date that is no day counts, so an answer is seen even where ``parse_decided()`` reads
    none."""
    c = CLOSED_RE.search(line)
    ends = [c.start(), *(m.start() for m in END_FIELD_RE.finditer(line, c.end("date")))] if c else []
    found = [DECIDED_RE.search(line[:e]) for e in (*ends, len(line))]
    return [(_collapsed(m.group("text")), m.group("date")) if m else None for m in found]


def split_board_notes(files: Mapping[str, str], board: str, archive: str = "") -> list[tuple[str, int, str, str]]:
    """What a caller warns about after a split (v3.0, SPEC *Migration*), ``(path, line number, line, why)``, nothing
    rewritten: ``files`` is ``split_board(board, archive)``. `README.md`'s lines that may still describe the v2
    board; each line carried to `README.md` from below the first item, which no item holds; the archive's own lines
    before its first item, not carried (path ``(archive)``, the archive's line);
    an open twin whose detail block or line held what its closed twin's does not; each rule-14 shape the split
    carried, at its field's line; and each item whose v2 line's head group held more than its session and host, a
    host's run-on apart from the rest (v3.3)."""
    got = _split_items(board, archive)
    out: list[tuple[str, int, str, str]] = []
    for n, ln in enumerate(files.get(BOARD_README, "").splitlines(), 1):
        named = next((x for x in SPLIT_V2_NAMES if x in ln), None)
        if named:
            out.append((BOARD_README, n, ln, f"names {named}: the board is now this directory"))
        elif ln.startswith("Format:"):
            out.append((BOARD_README, n, ln, "a Format: line: it may describe the v2 board's lines"))
    readme = files.get(BOARD_README, "").splitlines()
    out += [(BOARD_README, at, readme[at - 1],
             f"carried from {where}'s line {n}, below an item: no item holds it")
            for at, where, n in got["carried"] if at <= len(readme) and readme[at - 1].strip()]
    out += [(SPLIT_ARCHIVE, n, ln, "archive preamble not carried") for n, ln in got["archive_pre"]]
    parsed = [(it, path, twin, parse_item(files[path], path)) for it, path, twin in got["items"] if path in files]
    for it, path, twin, p in parsed:
        if twin is None or p is None:
            continue
        head = files[path].splitlines()[0]
        if twin.detail and twin.detail != it.detail:
            out.append((path, 1, head, "open twin's detail not carried"))
        tt, ct = _v2_text(twin.raw), _v2_text(it.raw)
        ts, cs = reply_span(tt), reply_span(ct)
        tr = _collapsed(tt[ts[0]:ts[1]]) if ts else ""
        cr = _collapsed(ct[cs[0]:cs[1]]) if cs else ""
        if (tr and tr not in cr) or ((twin.due, twin.bad_due) != (None, None)
                                     and (twin.due, twin.bad_due) != (it.due, it.bad_due)) \
                or (twin.hide_until is not None and twin.hide_until != it.hide_until) \
                or set(_line_decided(twin.raw)) - {None, _line_decided(it.raw)[0]}:
            out.append((path, 1, head, "open twin's line not carried"))
    for it, path, _, p in parsed:
        if p is None:
            continue
        lines = files[path].splitlines()
        out += [(path, line, lines[line - 1] if line else "", msg)
                for rule, line, msg in _item_dir_problems(p) if rule == 14]
    for it, path, _, p in parsed:
        run_on, extra = _head_extra(it.raw)
        if (run_on or extra) and p is not None:
            line = _field_line(p, "Session") or 1
            text = files[path].splitlines()[line - 1]
            if run_on:
                out.append((path, line, text, f"host kept to its first word; not carried: {run_on}"))
            if extra:
                out.append((path, line, text, f"head text not carried: {extra}"))
    return out


def board_stub(title: str, name: str) -> str:
    """The stub `board.py split` leaves at a v2 board's path (v3.0): its title, `Ledgerboard: 3`, and a line naming
    the directory ``name`` beside it, which ``load_board()`` reads through it."""
    return (f"# {title}\n\nLedgerboard: 3\n\nThis board is the directory [{name}/]({name}/), one file per item "
            "(ledgerboard v3.0).\n")


# ---------------------------------------------------------------------------------------------
# Line predicates, for a reader that walks a diff line by line
# ---------------------------------------------------------------------------------------------

ANY_ITEM_RE = re.compile(r"^(\s*-\s*)\[[ xX]\]")
OPEN_ITEM_RE = re.compile(r"^\s*-\s*\[ \]\s+\S")
# A preamble stamp, `Name: <value>` — dated, `Name: YYYY-MM-DD (…)`, when no names are given. The
# shape is the format's; which names a consumer writes (`Swept:`, `Swept-deep:`) and what they
# mean are the consumer's.
STAMP_LINE_RE = re.compile(r"^(?P<name>[A-Z][\w-]*):\s")
DATED_STAMP_RE = re.compile(r"^[A-Z][\w-]*:\s+\d{4}-\d{2}-\d{2}\b")
_ENTRY_LINE_RE = re.compile(rf"^## ({ID_SHAPE}):")
_ROW_LINE_RE = re.compile(rf"^\|\s*({ID_SHAPE})\s*\|")


def entry_id(line: str) -> str | None:
    """The id of a ledger entry's heading line, or None."""
    m = _ENTRY_LINE_RE.match(line)
    return m.group(1) if m else None


def row_id(line: str) -> str | None:
    """The id of a ledger summary-table row, or None."""
    m = _ROW_LINE_RE.match(line)
    return m.group(1) if m else None


def is_item(line: str) -> bool:
    """A board item line, open or closed."""
    return bool(ANY_ITEM_RE.match(line))


def is_open_item(line: str) -> bool:
    """An open board item line with text."""
    return bool(OPEN_ITEM_RE.match(line))


def is_stamp(line: str, names: tuple[str, ...] | None = None) -> bool:
    """A stamp line: with `names`, any `Name: ` line of one of those names; without, a dated one."""
    if names is None:
        return bool(DATED_STAMP_RE.match(line))
    m = STAMP_LINE_RE.match(line)
    return bool(m) and m.group("name") in names


# ---------------------------------------------------------------------------------------------
# Links a move rewrites (v4.0): the ledger writer's moves and the board writer's close
# ---------------------------------------------------------------------------------------------

# An inline link's destination (bare, or <in brackets>) and its title ("…", '…' or (…), a character in it escaped by
# a backslash), kept as written; and a reference definition's destination, a footnote's (`[^1]: words`) being none.
LINK_RE = re.compile(r"(\]\()(<[^<>\n]*>|[^)\s<]+)"
                     r"((?:[ \t]+(?:\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|\((?:\\.|[^()\\\n])*\)))?[ \t]*\))")
REF_DEF_RE = re.compile(r"^( {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*)(<[^<>\n]*>|\S+)()", re.MULTILINE)
BACKTICKS_RE = re.compile(r"`+")
BLANK_LINE_RE = re.compile(r"\n[ \t\r]*\n")
MARKER_RE = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?= |$)")  # a list item's marker, its line's tabs expanded
BREAK_RE = re.compile(r"(?:(?:\* *){3,}|(?:- *){3,}|(?:_ *){3,})$")  # a thematic break, which `* * *` is, not an item
BLOCK_RE = re.compile(r"#{1,6}(?: |$)|>")  # a heading or a quote: never the running-on line of an item's paragraph
URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")


def _fenced_blocks(text: str) -> list[tuple[int, int]]:
    """Each fenced block's place in ``text``, to the end when unclosed: the module's fence line (``FENCE_RE``)
    opens and closes one; in a list item it may be indented any depth, and may open on the item's own line."""
    blocks: list[tuple[int, int]] = []
    at, start, fence, deep = 0, 0, "", False  # deep: the open fence is a list item's
    item: int | None = None  # the column the outermost open list item's text starts at
    runs_on = False  # the line before is one a paragraph could run on from
    for raw in text.split("\n"):
        end = min(at + len(raw) + 1, len(text))
        line = raw.rstrip("\r")
        if fence:
            m = FENCE_RE.match(line.lstrip(" \t") if deep else line)
            if m and m["fence"][0] == fence[0] and len(m["fence"]) >= len(fence) and not m["info"].strip():
                blocks.append((start, end))
                fence = ""
        elif not line.strip():
            runs_on = False
        else:
            flat = line.expandtabs(4)
            words = flat.lstrip(" ")
            indent = len(flat) - len(words)
            if item is not None and indent < item and not (runs_on and not BLOCK_RE.match(words)
                                                           and not BREAK_RE.match(words)):
                item = None
            marked = False
            while (item is not None or indent <= 3) and not BREAK_RE.match(words) and (k := MARKER_RE.match(words)):
                rest = words[k.end():].lstrip(" ")
                gap = len(words) - k.end() - len(rest)
                if item is None or indent < item:
                    item = indent + k.end() + (gap if rest and gap <= 4 else 1)
                marked = True
                indent, words = indent + k.end() + gap, rest
            own = item is not None and (marked or indent >= item)  # the line is the item's, not one its text runs on to
            m = FENCE_RE.match(words if own else line)
            if m:
                start, fence, deep = at, m["fence"], own
                item = item if own else None
            runs_on = not m and not BLOCK_RE.match(words)
        at = end
    if fence:
        blocks.append((start, len(text)))
    return blocks


def _code_spans(text: str) -> list[tuple[int, int]]:
    """Where ``text`` is code, not prose: each fenced block, and each code span between them, as SPEC *Text a
    person reads* reads one — a run of n backticks, text with no run of exactly n and no blank line, and n
    backticks; one with no partner is a plain character. An indented code block is prose."""
    blocks = _fenced_blocks(text)
    spans = list(blocks)
    for a, b in zip([0, *(e for _, e in blocks)], [*(s for s, _ in blocks), len(text)]):
        runs = [m.span() for m in BACKTICKS_RE.finditer(text, a, b)]
        k = 0
        while k < len(runs):
            s, e = runs[k]
            close = next((j for j in range(k + 1, len(runs)) if runs[j][1] - runs[j][0] == e - s), None)
            if close is None or BLANK_LINE_RE.search(text, e, runs[close][0]):
                k += 1
                continue
            spans.append((s, runs[close][1]))
            k = close + 1
    return spans


def _norm_path(path: str) -> str:
    """``path`` normalised as text, ``/`` its one separator: ``.`` and empty segments dropped, each ``..`` taking
    the segment before it where there is one (a relative path keeps a leading ``..``; a rooted one drops it)."""
    root, out = path.startswith("/"), []
    for seg in path.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if out and out[-1] != "..":
                out.pop()
                continue
            if root:
                continue
        out.append(seg)
    return ("/" if root else "") + "/".join(out) or "."


def _rel_path(to: str, frm: str) -> str | None:
    """Normalised path ``to`` written relative to directory ``frm``; None when text alone cannot say it: one
    path rooted and the other not, or ``frm`` climbing (``..``) further than ``to`` does."""
    if to.startswith("/") != frm.startswith("/"):
        return None
    t, f = ([s for s in p.split("/") if s not in ("", ".")] for p in (to, frm))
    i = 0
    while i < min(len(t), len(f)) and t[i] == f[i]:
        i += 1
    if ".." in f[i:]:
        return None
    return "/".join([".."] * (len(f) - i) + t[i:]) or "."


ANCHOR_RE = re.compile(r"td-0*(\d+)(?:-|$)", re.IGNORECASE)  # an entry heading's slug: `## TD-21: x` is #td-21-x


def relink(text: str, src: str, dst: str, moved: Mapping[str, str] | None = None, *,
           gone: Mapping[str, str] | None = None, targets: Mapping[int, str] | None = None,
           here: str | None = None, warns: list[str] | None = None) -> str:
    """``text``'s relative links (inline, ``](path)`` or ``](<path>)`` with any title, and reference
    definitions, ``[ref]: path``, never a footnote's, ``[^1]: words``), written from directory ``src``, rewritten
    to resolve from directory ``dst``, and a link to a file in ``moved`` (old path → new path) pointed at its new
    path; its anchor and title kept. A URL, an absolute path, a plain anchor and a link inside a code span or a
    fenced block (``_code_spans()``) are left (an indented code block is prose), and so is every link when ``src``
    is ``dst`` and nothing it names moved.

    A split's links: ``gone`` maps each v1 file the split removes to the directory replacing it, and
    ``targets`` each entry's number to its new file. A link into a gone file whose anchor is an entry
    heading's slug (``#td-21-…``) points at that entry's file, as does a bare ``#td-…`` anchor in a text that
    came from the gone file ``here``; one with no anchor points at the directory; any other anchor into a gone
    file is left, and said in ``warns``. Pure: paths are ``/``-separated text, normalised and compared as text,
    so a link that named no file before names none after; a link the text alone cannot write from ``dst`` (one
    path rooted and the other not, or ``dst`` climbing further than its target) is left. The writers pass
    absolute paths."""
    moved = {_norm_path(k): _norm_path(v) for k, v in (moved or {}).items()}
    gone = {_norm_path(k): _norm_path(v) for k, v in (gone or {}).items()}
    targets = {n: _norm_path(v) for n, v in (targets or {}).items()}
    here = _norm_path(here) if here else None
    src_a, dst_a = _norm_path(src or "."), _norm_path(dst or ".")

    def rel(to: str, slash: bool) -> str | None:
        r = _rel_path(to, dst_a)
        return None if r is None else r + ("/" if slash else "")

    def fix(m: re.Match, spans: Sequence[tuple[int, int]]) -> str:
        target = m.group(2)
        bracketed = target.startswith("<")
        path, hash_, frag = (target[1:-1] if bracketed else target).partition("#")
        wrap = (lambda d: f"{m.group(1)}{f'<{d}>' if bracketed else d}{m.group(3)}")  # noqa: E731
        if URL_RE.match(path) or path.startswith("/") or any(a <= m.start() < b for a, b in spans):
            return m.group(0)
        old = _norm_path(f"{src_a}/{path}") if path else here
        if old is None:
            return m.group(0)
        if old in gone:
            a = ANCHOR_RE.match(frag)
            if hash_ and a and int(a.group(1)) in targets:
                r = rel(targets[int(a.group(1))], False)
                return m.group(0) if r is None else wrap(r)
            if not hash_:
                r = rel(gone[old], True)
                return m.group(0) if r is None else wrap(r)
            if warns is not None:
                name = old.rsplit("/", 1)[-1]
                warns.append(f"{target}: an anchor into {name}, which the split removes — point it "
                             "at the entry's file by hand" + ("" if path else f" (in a text from {name})"))
            return m.group(0)
        if not path:
            return m.group(0)
        new = moved.get(old, old)
        if new == old and src_a == dst_a:
            return m.group(0)
        r = rel(new, path.endswith("/"))
        return m.group(0) if r is None else wrap(f"{r}{hash_}{frag}")

    for link in (LINK_RE, REF_DEF_RE):  # the code found again for each: the first pass moves what follows a link
        spans = _code_spans(text)
        text = link.sub(lambda m: fix(m, spans), text)  # noqa: B023
    return text


def relink_item(text: str, frm: str, to: str) -> str:
    """An item file's ``text`` moved from ``frm`` to ``to``, two paths in the board's directory written from it
    (``item_path()``'s): its relative links rewritten for ``to``'s directory as ``relink()`` rewrites them, a link to
    itself following it (v4.0, SPEC *The board as a directory*). Closing an item moves it so."""
    return relink(text, frm.rpartition("/")[0], to.rpartition("/")[0], {frm: to})


# ---------------------------------------------------------------------------------------------
# The ledger as a directory (v2): one file per entry, read back as one text
# ---------------------------------------------------------------------------------------------

LEDGER_README = "README.md"  # a v2 ledger's opening prose and preamble lines
LEDGER_ARCHIVE = "archive"  # a v2 ledger's archived entries, each file moved there
ENTRY_FILE_RE = re.compile(rf"^{PREFIX_SHAPE}-(\d+)\.md$")  # an entry's file, named as its heading spells the id

Ls = Callable[[str], "list[str] | None"]  # a directory's file names, or None when the path is not a directory
Read = Callable[[str], "str | None"]  # a file's text, or None when there is none


def _sub(path: str, name: str) -> str:
    return f"{path.rstrip('/')}/{name}" if path else name


def archive_path(ledger_path: str) -> str:
    """A v1 ledger's archive: ``<ledger stem>_archive.md`` beside it (``docs/technical_debt_archive.md``)."""
    return ledger_path[:-3] + "_archive.md" if ledger_path.endswith(".md") else ledger_path + "_archive.md"


def _entry_names(names: list[str]) -> list[str]:
    """The entry files among a directory's names, in id order (by number; then by name)."""
    found = [(int(m.group(1)), n) for n in names for m in [ENTRY_FILE_RE.match(n)] if m]
    return [n for _, n in sorted(found)]


def _joined(head: str | None, parts: list[str]) -> str:
    texts = [t.rstrip("\n") + "\n" for t in ([head] if head else []) + parts if t and t.strip()]
    return "\n".join(texts)


def _dir_text(path: str, names: list[str], read: Read, head: str | None = None) -> str:
    return _joined(head, [t for t in (read(_sub(path, n)) for n in _entry_names(names)) if t is not None])


def _unnumbered_texts(path: str, ls: Ls, read: Read) -> list[str]:
    """The well-formed files of ``unnumbered/``, in name order, each with the comment naming it below its heading."""
    d = _sub(path, UNNUMBERED_DIR)
    out = []
    for n in sorted(ls(d) or []):
        if not UNNUMBERED_FILE_RE.fullmatch(n):
            continue
        text = (read(_sub(d, n)) or "").replace("\r\n", "\n")
        if unnumbered_problem(text):
            continue
        head, _, rest = text.partition("\n")
        out.append(f"{head}\n<!-- ledgerboard: {UNNUMBERED_DIR}/{n} -->\n{rest}")
    return out


def load(path: str, ls: Ls, read: Read) -> tuple[str, str]:
    """(ledger text, archive text) of the ledger at ``path``, whichever major it is written in.

    A v1 ledger is a file: its text, and its archive's beside it (``archive_path()``). A v2 ledger is
    a directory: ``README.md`` and then every ``TD-NNN.md`` in id order, joined by blank lines, is
    the text a v1 ledger would hold without its summary table; ``archive/`` gives the archive's the
    same way. Every parser here reads that text unchanged. The module opens no file: ``ls`` and
    ``read`` are the caller's (a file system, or one ``git ls-tree`` and ``git cat-file --batch`` at
    a revision), so a read at a commit is the same call. A missing file reads as empty.

    A moved ledger's entries with no number yet (v4.0, ``unnumbered/``) end the ledger text, in file-name order, each
    under its own ``## <title>`` heading and a comment naming its file. The readers of numbered entries pass them by;
    ``check()`` and ``person_needs()`` read them. A file ``unnumbered_problem()`` faults is left out."""
    names = ls(path)
    if names is None:
        return read(path) or "", read(archive_path(path)) or ""
    arch = _sub(path, LEDGER_ARCHIVE)
    readme = read(_sub(path, LEDGER_README))
    text = _dir_text(path, names, read, head=readme)
    if readme and format_major(readme) >= MOVED_MAJOR:
        text = _joined(text, _unnumbered_texts(path, ls, read))
    return text, _dir_text(arch, ls(arch) or [], read)


def entry_path(path: str, tid: str, ls: Ls) -> str | None:
    """The one file holding entry ``tid`` (``TD-7`` finds ``TD-007.md``) in the v2 ledger at
    ``path``, open before archived; None when there is none, or when ``path`` is a v1 file, whose
    entries all live in the text ``load()`` reads."""
    names = ls(path)
    if names is None:
        return None
    want = _num(tid)
    for d, ns in ((path, names), (_sub(path, LEDGER_ARCHIVE), ls(_sub(path, LEDGER_ARCHIVE)) or [])):
        for n in _entry_names(ns):
            if int(ENTRY_FILE_RE.match(n).group(1)) == want:
                return _sub(d, n)
    return None


def _sections(text: str) -> list[tuple[str | None, str]]:
    """``text`` cut at each `## ` heading outside an HTML comment: (the TD id, or None for any other
    heading and for the text before the first), and the section's text byte for byte."""
    hidden = [m.span() for m in COMMENT_RE.finditer(text)]  # as entries() reads them
    cuts = [m.start() for m in SECTION_RE.finditer(text)
            if not any(a <= m.start() < b for a, b in hidden)]
    out = []
    for a, b in zip([0, *cuts], [*cuts, len(text)]):
        part = text[a:b]
        m = HEADING_RE.match(part) if a in cuts else None
        if part:
            out.append((m.group(1) if m else None, part))
    return out


def split(ledger: str, archive: str) -> dict[str, str]:
    """The v2 directory of a v1 ledger and its archive: {relative path: text}. Each entry's text,
    from its heading to the next `## ` heading, is its file (trailing blank lines trimmed to one
    newline); the ledger's text before its first `## ` heading is ``README.md``, with
    ``Ledgerboard: 2`` under its title, and the ``## Summary`` section's lines other than the table
    and blanks follow it (a ``Fields:`` line there stays in the preamble); the archive's text before
    its first entry is dropped. Refused for a ledger that is not v1, another `## ` section, an id
    twice, a result that would not read back the same entries (by id), ``Fields:`` and version, or
    one ``v2_problems()`` names (an HTML comment left open in an entry)."""
    if format_major(ledger) != 1:
        raise Refused(f"the ledger declares Ledgerboard: {format_major(ledger)} — only a v1 ledger splits")
    files: dict[str, str] = {}
    seen: set[int] = set()
    readme, kept = "", []
    for where, text in (("", ledger), (LEDGER_ARCHIVE, archive)):
        for i, (tid, part) in enumerate(_sections(text)):
            if tid is None:
                if i == 0 and not part.startswith("## "):
                    readme = readme if where else part
                    continue
                title, _, rest = part.partition("\n")
                if not where and title.strip().lower() == "## summary":
                    kept += _summary_kept(rest)
                    continue
                raise Refused(f"{title!r} in the {'archive' if where else 'ledger'} is not an entry — "
                              "move it into an entry or the README first; nothing was split")
            if _num(tid) in seen:
                raise Refused(f"{tid} appears twice — one file per entry cannot hold both; nothing was split")
            seen.add(_num(tid))
            files[_sub(where, f"{tid}.md")] = part.rstrip("\n") + "\n"
    files[LEDGER_README] = _v2_readme(readme, kept)
    new_ledger, new_archive = load("", _dict_ls(files), files.get)
    for old, new, what in ((ledger, new_ledger, "ledger"), (archive, new_archive, "archive")):
        if sorted(entries(old), key=lambda e: _num(e["id"])) != entries(new):
            raise Refused(f"the split {what} would not read back the same entries — nothing was split")
    # declared() is read off declarations()'s lines, so it differs only where they do
    if declared(ledger) != declared(new_ledger) or declarations(ledger) != declarations(new_ledger):
        raise Refused("the split README would not declare the same Fields: — nothing was split")
    if format_major(new_ledger) != 2:
        raise Refused("the split README would not read as Ledgerboard: 2 — nothing was split")
    problems = v2_problems("", _dict_ls(files), files.get)
    if problems:
        raise Refused(f"the split would not read as its files say ({'; '.join(problems)}) — nothing was split")
    return files


def _summary_kept(rest: str) -> list[str]:
    """The ``## Summary`` section's lines but its table, verbatim (v2.4): blank lines kept, the table's
    rows taken out, and of the blank lines on its two sides one kept; leading and trailing blanks dropped."""
    out: list[str] = []
    lines = rest.splitlines()
    hidden = set()  # the lines inside an HTML comment (a template's own rows are no table)
    pos, starts = 0, []
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1
    joined = "\n".join(lines)
    for m in COMMENT_RE.finditer(joined):
        hidden |= {n for n, at in enumerate(starts) if m.start() <= at < m.end()}

    def row(n: int) -> bool:
        return n not in hidden and lines[n].lstrip().startswith("|")

    i = 0
    while i < len(lines):
        if row(i):
            while i < len(lines) and row(i):
                i += 1
            if out and not out[-1].strip() and i < len(lines) and not lines[i].strip():
                i += 1  # the table stood between two blank lines: one of them stays
            continue
        out.append(lines[i])
        i += 1
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return out


def _v2_readme(text: str, kept: list[str]) -> str:
    """``README.md`` from a v1 ledger's opening prose: ``Ledgerboard: 2`` under its title (any
    ``Ledgerboard: 1`` line dropped), then ``kept`` — the Summary section's lines that are not table
    (``_summary_kept()``). A ``---`` that would follow the prose's own closing ``---`` with nothing
    between them (the pair that framed the table) is dropped (v2.4)."""
    lines = [ln for ln in text.rstrip("\n").split("\n") if not VERSION_RE.match(ln)] if text.strip() else []
    at = 1 if lines and lines[0].startswith("# ") else 0
    lines[at:at] = (["", "Ledgerboard: 2"] if at else ["Ledgerboard: 2", ""])
    out = "\n".join(lines).rstrip("\n") + "\n"
    kept = list(kept)
    if kept and kept[0].strip() == "---" and lines and lines[-1].strip() == "---":
        kept.pop(0)
        while kept and not kept[0].strip():
            kept.pop(0)
    return out + ("\n" + "\n".join(kept) + "\n" if kept else "")


SPLIT_TABLE_RE = re.compile(r"\b(?:summary table|table below|the table)\b", re.IGNORECASE)
INLINE_CODE_RE = re.compile(r"(`+).*?\1")  # a code span: no link inside one
SPLIT_LINK_RE = re.compile(r"(?<!\\)\[[^\]]*\]\((?![a-z][a-z0-9+.-]*:|#|/)(?P<target>[^)\s]+)\)"
                           r"|^ {0,3}\[[^\]]+\]:\s*(?![a-z][a-z0-9+.-]*:|#|/)(?P<ref>\S+)", re.IGNORECASE)
ANY_LINK_RE = re.compile(r"(?<!\\)\[[^\]]*\]\([^)]*\)|^ {0,3}\[[^\]]+\]:\s*\S+")  # a link or definition, any target
V1_NAME_RE = re.compile(r"(?<![\w.-])technical_debt(?:_archive)?\.md\b")  # the v1 files, by LEDGER_V1_PATH's name


def split_notes(readme: str) -> list[tuple[int, str, str]]:
    """The lines of a ``README.md`` that ``split()`` wrote which may still describe the v1 layout (v2.4), for a
    caller to warn about: ``(line number, line, why)`` for a line naming the summary table, which a v2 ledger
    has none of, for one holding a relative Markdown link, which the move from beside the v1 file into the
    v2 directory breaks (a link to the v1 archive file among them), or a reference definition doing the same,
    and for one naming a v1 file (``technical_debt.md``, ``technical_debt_archive.md``) outside a link, in a code
    span too. Best effort, for a warning: a line inside a fenced code block, and a link inside a code span, are skipped;
    nothing is rewritten."""
    out, fence = [], ""
    for n, line in enumerate(readme.splitlines(), 1):
        f = FENCE_RE.match(line)
        if f:
            mark = f.group("fence")
            if not fence:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not f.group("info").strip():
                fence = ""  # CommonMark: the same character, at least as long, and no info string
            continue
        if fence:
            continue
        if SPLIT_TABLE_RE.search(line):
            out.append((n, line, "names the summary table: a v2 ledger has none"))
        for m in SPLIT_LINK_RE.finditer(INLINE_CODE_RE.sub("", line)):
            target = m.group("target") or m.group("ref")
            out.append((n, line, f"links {target} relatively: the README moved into the ledger directory"))
        spans = " ".join(m.group(0) for m in INLINE_CODE_RE.finditer(line))  # a code span shows text, never a link
        named = V1_NAME_RE.search(spans) or V1_NAME_RE.search(ANY_LINK_RE.sub("", INLINE_CODE_RE.sub(" ", line)))
        if named:
            out.append((n, line, f"names {named.group(0)}, a v1 file: the ledger is now this directory"))
    return out


def v2_problems(path: str, ls: Ls, read: Read) -> list[str]:
    """Why the v2 ledger at ``path`` may not read as its files say, or []: each ``TD-NNN.md`` must
    open with its one `## TD-NNN:` heading, the number its name's, with every HTML comment closed in
    the file, and one file per number across the ledger and its archive. A hand edit can break each
    of these, and ``load()`` would then join a file into its neighbour; a consumer calls this beside
    ``version_problem()`` before it trusts a v2 read. [] for a v1 file."""
    names = ls(path)
    if names is None:
        return []
    out, seen = [], {}
    arch = _sub(path, LEDGER_ARCHIVE)
    for d, ns in ((path, names), (arch, ls(arch) or [])):
        for n in _entry_names(ns):
            rel, want = _sub(d, n), int(ENTRY_FILE_RE.match(n).group(1))
            if want in seen:
                out.append(f"{rel}: {_prefix_of(n)}-{want} has a file already ({seen[want]}) — one file per entry")
            seen.setdefault(want, rel)
            text = read(rel) or ""
            if text.count("<!--") != len(COMMENT_RE.findall(text)):
                out.append(f"{rel}: an HTML comment is not closed in the file — it would hide the next entry")
            heads = HEADING_RE.findall(COMMENT_RE.sub("", text))
            first = HEADING_RE.match(text)
            if not first or len(heads) != 1 or _num(first.group(1)) != want \
                    or _prefix_of(first.group(1)) != _prefix_of(n):
                out.append(f"{rel}: must open with its one `## {_prefix_of(n)}-{want}:` heading "
                           f"(found {', '.join(h[0] for h in heads) or 'none'})")
    d = _sub(path, UNNUMBERED_DIR)
    moved = format_major(read(_sub(path, LEDGER_README)) or "") >= MOVED_MAJOR
    for n in sorted((ls(d) or []) if moved else []):
        if not n.endswith(".md") or n == LEDGER_README:
            continue
        rel = _sub(d, n)
        why = "its name must be <YYYY-MM-DD>-<8 hex>.md" if not UNNUMBERED_FILE_RE.fullmatch(n) \
            else unnumbered_problem(read(rel) or "")
        if why:
            out.append(f"{rel}: {why}")
    return out


def _dict_ls(files: Mapping[str, str]) -> Ls:
    """``ls`` over a {relative path: text} mapping, as ``load()`` and ``load_board()`` take it ("" is the root):
    each subdirectory listed once, as ``<name>/`` (v3.0)."""
    def ls(path: str) -> list[str] | None:
        pre = f"{path.rstrip('/')}/" if path else ""
        under = [p[len(pre):] for p in files if p.startswith(pre)]
        if not under:
            return None
        return sorted({x if "/" not in x else x.split("/", 1)[0] + "/" for x in under})
    return ls


# ---------------------------------------------------------------------------------------------
# Ledger entries and their writers (v2.2): one entry's text, in canonical form
# ---------------------------------------------------------------------------------------------

# The canonical header order (SPEC *Ledger entries and their edits*), spelled as written there; any
# other field follows in the file's order — a retired field among them (v3.0). A place here is a
# rendering rule, not a declaration: Owner and Kind are not CADENCE_FIELDS.
ENTRY_ORDER = ("Priority", "Type", "Added", "Owner", "Kind", "Status", "Id take", "Blocked by", "Part of")
LEAD_RE = re.compile(r"^\*\*(?P<lead>[^*\n]+?)\*\*")  # a line's bold opening: a section's lead where it is strict (_lead())
# A strict lead, `**Name:**` (v3.3; from v4.0 the only form that opens a section, SPEC *The entry*).
STRICT_LEAD_RE = re.compile(r"^\*\*(?P<name>[^*\s][^*\n]*?)[ \t]*:\*\*")
FENCE_RE = re.compile(r"^ {0,3}(?P<fence>`{3,}(?=[^`]*$)|~{3,})(?P<info>.*)$")  # a code fence's line: no lead inside one


def _entry_problem(text: str) -> str | None:
    """Why ``text`` is not one entry a writer may render, or None: it opens with its one
    `## TD-n:` heading, the only one outside its HTML comments, and every comment is closed."""
    heads = HEADING_RE.findall(COMMENT_RE.sub("", text))
    if not HEADING_RE.match(text) or len(heads) != 1:
        return (f"not one entry: an entry's text opens with its one `## TD-n:` heading (found "
                f"{', '.join(h[0] for h in heads) or 'none'}) — a v1 ledger: split first")
    if text.count("<!--") != len(COMMENT_RE.findall(text)):
        return "an HTML comment is not closed in the entry — close it first"
    return None


def _entry_parts(text: str) -> tuple[re.Match, list[tuple[str, str]], str]:
    """(the heading's match, the header block as [(name as written, value)], the body with no
    leading or trailing blank lines) of one entry, line endings normalised; raises Refused for an
    entry ``canonical()`` refuses: not one entry, a header line that is not a field, a repeated
    field, or a field below the header block that ``entries()`` would lift."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    why = _entry_problem(text)
    if why:
        raise Refused(why)
    lines = text.split("\n")
    i = 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    header, seen = [], set()
    while i < len(lines) and lines[i].strip():
        m = FIELD_RE.match(lines[i])
        if not m and not header:
            raise Refused(f"the paragraph after its heading is its header block, and {lines[i]!r} is not a "
                          "field — an entry with a body needs its fields first; add them by hand")
        if not m:
            raise Refused(f"its header block holds a line that is not a field: {lines[i]!r} — "
                          "join it to its field's line, or move it below the header block, by hand")
        if field_key(m.group(1)) in seen:
            raise Refused(f"its header block names {m.group(1).strip()!r} twice — keep one, by hand")
        seen.add(field_key(m.group(1)))
        header.append((m.group(1), m.group(2)))
        i += 1
    below = entries(text)[0]["below"]
    if below:
        raise Refused(f"its {', '.join(k.capitalize() for k in below)} line is below the header block, "
                      "where the reader still lifts it — move it into the header block, by hand")
    j = len(lines)
    while j > i and not lines[j - 1].strip():
        j -= 1
    while i < j and not lines[i].strip():
        i += 1
    return HEADING_RE.match(text), header, "\n".join(lines[i:j])


def _render(tid: str, title: str, header: list[tuple[str, str]], body: str) -> str:
    """One entry in canonical form: heading, blank, the header in ENTRY_ORDER (the ordered fields
    spelled as it spells them, any other as given, in the given order), blank, the body."""
    place = {field_key(n): k for k, n in enumerate(ENTRY_ORDER)}
    ordered = sorted(enumerate(header), key=lambda x: (place.get(field_key(x[1][0]), len(ENTRY_ORDER)), x[0]))
    out = [f"## {tid}: {title.strip()}".rstrip()]
    fields = [f"**{ENTRY_ORDER[place[field_key(n)]] if field_key(n) in place else n}:** {v}".rstrip()
              for _, (n, v) in ordered]
    if fields:
        out += ["", *fields]
    if body:
        out += ["", body]
    return "\n".join(out) + "\n"


def _readback(text: str) -> tuple[str, str, dict[str, str], str]:
    """What the reader reads of an entry: (id, title, fields as ``entries()`` reads them, body)."""
    e = entries(text)[0]
    return e["id"], e["title"], e["fields"], _entry_parts(text)[2]


def canonical(text: str) -> str:
    """One entry's text (a v2 ledger's ``TD-NNN.md``) in canonical form (SPEC *Ledger entries and
    their edits*): line endings normalised to ``\\n``, the heading, a blank line, the header block in
    ENTRY_ORDER and then any other field in the file's order, a blank line, the body byte for byte,
    one trailing newline. Idempotent. Raises Refused for text that is not one entry, and for a header
    block whose rendering would lose or duplicate a line — a line that is not a field, a repeated
    field, a field below the header block that ``entries()`` would lift — which a person fixes; and
    whenever the result would not read back the same id, title, fields and body."""
    m, header, body = _entry_parts(text)
    out = _render(m.group(1), m.group(3), header, body)
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    if _readback(out) != _readback(norm):
        raise Refused("the canonical form would not read back the entry's fields and body unchanged — "
                      "nothing was written")
    return out


def _lead(line: str) -> re.Match | None:
    """``LEAD_RE``'s match of a line that opens with a lead, ``**Name:**`` (v4.0: no other bold opening is one)."""
    return LEAD_RE.match(line) if STRICT_LEAD_RE.match(line) else None


def _entry_sections(body: str) -> list[tuple[str | None, str]]:
    """The body's sections, in order: (the lead as written — the bold run's text, ``Why:`` — or None for
    the text before the first lead; the section's text). A section is a paragraph opening with a lead,
    ``**Name:**`` (``_lead()``; from v4.0 a bold run with no colon inside it opens none), and every paragraph
    after it up to the next that does; a paragraph inside a code fence never opens one. Each text runs to the
    next lead, its trailing blank lines trimmed."""
    out: list[tuple[str | None, list[str]]] = []
    fence, prev_blank = "", True  # the open fence's run (``` or ~~~, its length), or ""
    for line in body.split("\n"):
        m = _lead(line) if prev_blank and not fence else None
        if m or not out:
            out.append((m.group("lead") if m else None, []))
        out[-1][1].append(line)
        f = FENCE_RE.match(line)
        if f and not fence:
            fence = f.group("fence")
        elif f and f.group("fence")[0] == fence[0] and len(f.group("fence")) >= len(fence) \
                and not f.group("info").strip():
            fence = ""  # closed by a bare run of its own character, at least as long
        prev_blank = not line.strip()
    found = []
    for lead, ls in out:
        while ls and not ls[-1].strip():
            ls = ls[:-1]
        if lead is not None or ls:
            found.append((lead, "\n".join(ls)))
    return found


# The body's shape (v3.3, SPEC *The entry*, *The body's shape*): the prefix before an `**Ask:**` that hides it (up to
# three spaces, or a `>` quote, nested or not); a list item's mark.
ASK_PREFIX_RE = re.compile(r"^(?: {1,3}|(?: {0,3}>[ \t]*)+)(?=\*\*)")
LIST_ITEM_RE = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
BODY_KINDS = ("lead-form", "glued-lead", "fence-open", "field-lines")  # check()'s four flags on the body (v3.3)
# The section names this format reads, which a respelling may not make a label into (migrate-body, v3.3).
READ_SECTION_KEYS = frozenset({"why", "fix", "done when", "related", "ask", "answers", "lifts", "context", "location",
                               "step", "last step", "recommended", "caveats", "covers",  # v4.0, a moved ledger's
                               "log", "resolved", "title"})


def _body_lines(body: str) -> list[dict]:
    """Each line of a raw body as the body's shape reads it (v3.3, SPEC *The body's shape*): its text, its offset,
    ``blank`` (whitespace only), ``hidden`` (its start lies inside an HTML comment: after a span's start and before
    its end), its words outside the comment spans (``outside``), and its kind — ``blank``, ``text`` (words outside the
    spans), ``inside`` (hidden, no words outside) or ``comment`` (a comment-only line: a span clipped to it and only
    whitespace outside them), which is text to the glued rule, never to the Ask's."""
    spans = [m.span() for m in COMMENT_RE.finditer(body)]
    out, at = [], 0
    for line in body.split("\n"):
        a, b = at, at + len(line)
        cut = sorted((max(s, a) - a, min(e, b) - a) for s, e in spans if s < b and e > a)
        outside, k = [], 0
        for s, e in cut:
            if s > k:
                outside.append(line[k:s])
            k = max(k, e)
        outside.append(line[k:])
        words = "".join(outside)
        hidden = any(s < a < e for s, e in spans)
        kind = "blank" if not line.strip() else "text" if words.strip() else "inside" if hidden else "comment"
        out.append({"line": line, "at": a, "blank": not line.strip(), "hidden": hidden, "outside": words,
                    "kind": kind, "spans": bool(cut)})
        at = b + 1
    return out


def _fence_step(fence: str, line: str) -> str:
    """The open fence after ``line`` (``_entry_sections()``'s rule): a fence line opens one, and a bare run of its
    own character at least as long closes it."""
    f = FENCE_RE.match(line)
    if f and not fence:
        return f.group("fence")
    if f and fence and f.group("fence")[0] == fence[0] and len(f.group("fence")) >= len(fence) \
            and not f.group("info").strip():
        return ""
    return fence


def _section_spans(lines: Sequence[str], loose: Collection[int] = ()) -> list[tuple[str | None, int, int]]:
    """The body's sections as ``_entry_sections()`` cuts them, by line: (the lead as written, or None; the first
    line; one past the last, trailing blank lines trimmed). The unnamed section is left out when it is empty.
    ``loose``: the lines whose bold opening is read as a lead though it is not a strict one (``migrate_body()``'s,
    the ``lead-form`` lines it respells)."""
    starts: list[tuple[str | None, int]] = []
    fence, prev_blank = "", True
    for i, line in enumerate(lines):
        m = (LEAD_RE.match(line) if i in loose else _lead(line)) if prev_blank and not fence else None
        if m or not starts:
            starts.append((m.group("lead") if m else None, i))
        fence = _fence_step(fence, line)
        prev_blank = not line.strip()
    out = []
    for k, (lead, a) in enumerate(starts):
        b = starts[k + 1][1] if k + 1 < len(starts) else len(lines)
        while b > a and not lines[b - 1].strip():
            b -= 1
        if lead is not None or b > a:
            out.append((lead, a, b))
    return out


def _ask_spans(rows: Sequence[dict]) -> list[tuple[int, int, bool]]:
    """The sections named exactly ``Ask`` of a raw body's ``_body_lines()``, in order: (first line, one past the last,
    ``hidden``: the lead's line starts inside an HTML comment, so it is not the entry's Ask to ``_body_faults()``, the
    gate sweep or ``migrate_body()`` (v3.6, SPEC *The body's shape*))."""
    return [(a, b, rows[a]["hidden"]) for lead, a, b in _section_spans([r["line"] for r in rows])
            if lead is not None and _section_key(lead) == "ask"]


def _context_spans(rows: Sequence[dict]) -> list[tuple[int, int, bool]]:
    """The sections named exactly ``Context`` of a raw body's ``_body_lines()``, as ``_ask_spans()`` gives the Asks:
    one whose lead's line starts inside an HTML comment (``hidden``) is not counted by ``migrate_body()``'s refusal of
    a Context beside an Ask with more to move (v4.0, SPEC *The body's shape*)."""
    return [(a, b, rows[a]["hidden"]) for lead, a, b in _section_spans([r["line"] for r in rows])
            if lead is not None and _section_key(lead) == "context"]


def _ask_reading(rows: Sequence[dict], a: int, b: int) -> dict:
    """The one reading of an Ask section, lines ``a`` to ``b`` of a raw body's ``_body_lines()`` (v3.3): ``value``,
    the lead's line after its bold run, comments dropped, whitespace trimmed, which is all an Ask says (v4.0: a data
    field is its line); ``past``, the text lines after the lead's line (comment-only and in-comment lines, and blank
    ones, aside), a fault; and, for ``migrate_body()``, ``para_end``, the line after its first paragraph (the first
    blank line outside a comment, else ``b``), and ``para``, the text lines of its first paragraph, the lead's among
    them."""
    lead = rows[a]
    m = _lead(lead["line"])
    head = lead["outside"]
    value = (head[m.end():] if m and head.startswith(m.group(0)) else head).strip()
    past = [i for i in range(a + 1, b) if rows[i]["kind"] == "text"]
    end = next((i for i in range(a + 1, b) if rows[i]["blank"] and not rows[i]["hidden"]), b)
    para = [a] + [i for i in range(a + 1, end) if rows[i]["kind"] == "text"]
    return {"value": value, "past": past, "para_end": end, "para": para}


def _body_faults(body: str) -> list[tuple[str, str, str, int]]:
    """The body's shape faults (v3.3, SPEC *The body's shape*), in line order: (kind, key, how, line) — ``lead-form``
    (how ``form``), ``glued-lead`` (``glued``, or ``hidden`` for an indented or quoted Ask), ``fence-open``
    (``open``, key ``""``) and ``field-lines`` (``lines``, or ``empty``), read on the raw body as the writers read it."""
    rows = _body_lines(body)
    out: list[tuple[str, str, str, int]] = []
    fence, prev_blank = "", True
    for i, r in enumerate(rows):
        line = r["line"]
        if not fence and not r["hidden"]:
            lead, strict = LEAD_RE.match(line), STRICT_LEAD_RE.match(line)
            q = ASK_PREFIX_RE.match(line)
            hid = STRICT_LEAD_RE.match(line[q.end():]) if q else None
            if prev_blank and lead and not strict:
                out.append(("lead-form", _section_key(lead.group("lead")), "form", i))
            elif not prev_blank and strict:
                out.append(("glued-lead", field_key(strict.group("name")), "glued", i))
            elif hid and field_key(hid.group("name")) == "ask":
                out.append(("glued-lead", "ask", "hidden", i))
        fence = _fence_step(fence, line)
        prev_blank = r["blank"]
    if fence:
        out.append(("fence-open", "", "open", len(rows)))
    for a, b, hidden in _ask_spans(rows):
        if not hidden:
            got = _ask_reading(rows, a, b)
            if not got["value"] or got["past"]:
                out.append(("field-lines", "ask", "empty" if not got["value"] else "lines", a))
    return sorted(out, key=lambda f: (f[3], BODY_KINDS.index(f[0])))


def body_problems(text: str) -> list[tuple[str, str, str]] | None:
    """One entry's body-shape faults (v3.3, SPEC *The body's shape*), the raw text as the writers read it:
    [(kind, key, sentence)], each sentence naming the entry, the kind, the lead's key and its ordinal among the
    faults of that kind and key, never a line; None for an entry ``_entry_parts()`` refuses, which is not read."""
    try:
        m, _, body = _entry_parts(text)
    except Refused:
        return None
    tid, seen, out = m.group(1), Counter(), []
    for kind, key, how, _ in _body_faults(body):
        seen[(kind, key)] += 1
        nth = _ordinal(seen[(kind, key)])
        lead = f"`**{key}:**`" if key else "nameless"
        why = {
            "form": f"the {nth} {f'`**{key}**`' if key else 'nameless'} lead is not a strict `**Name:**` (lead-form), "
                    f"so it opens no section: write it `**{key or 'Name'}:**` to make it one (ledger.py migrate-body "
                    "respells it, or refuses and says why), or reword the paragraph to open with words",
            "glued": f"the {nth} {lead} lead is glued to the line above, so it opens no section (glued-lead): add a "
                     "blank line above it to make it the section its writer meant (migrate-body does), or reword the "
                     "line so it does not open with a lead",
            "hidden": f"the {nth} {lead} lead is indented or quoted, so it opens no section and the Ask is never read "
                      "(glued-lead): remove the indent or the quote",
            "open": f"the {nth} code fence opens and never closes (fence-open), so no lead after it is read: close it",
            "lines": f"the {nth} {lead} section runs past its lead's line (field-lines): an Ask is one line, "
                     "`**Ask:** <the question>` — move the rest under a `**Context:**` section after it (migrate-body "
                     "does)",
            "empty": f"the {nth} {lead} section has no question on its lead's line (field-lines): write the question "
                     "there, one line",
        }[how]
        out.append((kind, key, f"{tid}: {why}"))
    return out


def _ordinal(n: int) -> str:
    """``1st``, ``2nd``, ``3rd``, ``4th``, …, ``11th``, ``21st``."""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _raw_entry_texts(text: str) -> dict[str, str]:
    """Each entry's raw text (its heading to the next ``## `` heading outside an HTML comment, comments kept), by
    id, the first of an id winning, as ``_entry_texts()`` keeps."""
    out: dict[str, str] = {}
    for tid, part in _sections(text or ""):
        if tid is not None:
            out.setdefault(tid, part)
    return out


def _body_records(ledger: str, old: str | None) -> list[dict]:
    """``check()``'s four body-shape flags (v3.3, SPEC *The body's shape*) over the open entries' raw texts, counted
    per key (entry, kind, the lead's key): with no ``old`` each is ℹ; with it, the first j of a key are ℹ and
    standing where ``old``'s entry had j, the rest errors — an entry absent from ``old`` counting from 0, one
    ``old`` cannot read all ℹ, and where ``old``'s entry has ``fence-open``, its other three kinds ℹ."""
    olds = _raw_entry_texts(old) if old is not None else {}
    news = _raw_entry_texts(ledger)
    spelled = _old_ids(news, olds)
    out = []
    for tid, text in news.items():
        found = body_problems(text)
        if not found:
            continue
        had: Counter | None = Counter()
        fenced = False
        if tid in spelled:
            was = body_problems(olds[spelled[tid]])
            if was is None:
                had = None
            else:
                had.update((k, key) for k, key, _ in was)
                fenced = any(k == "fence-open" for k, _, _ in was)
        seen = Counter()
        for kind, key, why in found:
            seen[(kind, key)] += 1
            if old is None:
                level, standing = "info", False
            elif had is None or (fenced and kind != "fence-open") or seen[(kind, key)] <= had[(kind, key)]:
                level, standing = "info", True
            else:
                level, standing = "error", False
            out.append({"level": level, "id": tid, "field": key or "body", "kind": kind, "standing": standing,
                        "text": f"{'⚠' if level == 'error' else 'ℹ'} {why}"})
    return out


def _respelled(bold: str) -> str:
    """A label's strict spelling (v3.3, migrate-body): the bold text's whitespace trimmed, one trailing ``.`` or
    ``:`` dropped; the name alone, or ``""`` when none is left."""
    name = bold.strip()
    if name.endswith((".", ":")):
        name = name[:-1]
    return name.rstrip()


def _closer_opens(bold: str, after: str, rest: str) -> bool:
    """Whether the ``**`` that ends a bold opening in fact opens another bold run (v4.0, TD-404, migrate-body):
    ``bold`` is the text before it, ``after`` what follows it on its line, ``rest`` its paragraph from there on.
    It does when something but whitespace follows it, another ``**`` comes later, and it cannot close: a space or an
    opening bracket is before it, or punctuation before it and a letter or digit after it."""
    if not after or after[0].isspace() or "**" not in rest:
        return False
    last = bold[-1]
    return last.isspace() or last in "([{" or (not last.isalnum() and after[0].isalnum())


def migrate_body(text: str, declared_fields=()) -> str:
    """One entry rewritten so ``check()`` flags none of the body's four kinds (v3.3, SPEC *The ledger writer*,
    ``migrate-body``), in ``canonical()`` form; ``text`` itself when it needs no declared rewrite (already
    migrated). The rewrites, in order on the raw body: each non-strict lead respelled ``**Name:**``, a blank line
    above each glued lead, then a multi-line Ask's first paragraph joined to one line and the rest moved, byte for
    byte, under a ``**Context:**`` lead after it. Raises Refused for an entry ``_entry_parts()`` refuses, and on an
    entry with a fault for: ``fence-open``; an indented or quoted Ask; a label with no name, or one whose respelling
    changes its key to another section's, a name this format reads or a header name (``declared_fields``: the
    ledger's ``Fields:``); a bold opening whose closing ``**`` opens another bold run, or one that runs on into its
    paragraph (it ends in no ``.`` or ``:``, has no ``:`` after it, and names no section this format reads, no header
    and no declared field) (v4.0); a comment inside a label's bold run; two Asks (one whose lead is inside a comment is not counted,
    v3.6); an Ask whose lead's line is empty, whose first paragraph holds a list or a fence, or that must be joined and holds a comment, a code span, a line that is
    not plain text or a hard break; a Context beside an Ask with more to move (one whose lead is inside a comment is
    not counted, v4.0); and a rewrite that would not read
    back to the sections read before it under the declared rewrites alone. Before it, a ``lead-form`` line is read as
    the lead its writer meant, as v3 read it (here alone, v4.0); a non-strict lead inside a comment is prose."""
    m, header, body = _entry_parts(text)
    faults = _body_faults(body)
    if not faults:
        return text
    tid = m.group(1)
    if any(k == "fence-open" for k, *_ in faults):
        raise Refused(f"{tid}: a code fence never closes (fence-open), so its sections cannot be read — close it by "
                      "hand, then run again")
    if any(how == "hidden" for _, _, how, _ in faults):
        raise Refused(f"{tid}: an indented or quoted **Ask:** is not a rewrite this writer guesses — remove the indent "
                      "or the quote by hand")
    rows = _body_lines(body)
    lines = [r["line"] for r in rows]
    formed = {i for kind, _, _, i in faults if kind == "lead-form"}
    spans = _section_spans(lines, formed)
    keys = {i: (_section_key(lead) if lead is not None else None) for lead, i, _ in spans}
    reads = READ_SECTION_KEYS | set(HEADER_NAMES) | _declared_keys(declared_fields)
    expected: list[list] = []  # [key, text after the lead's bold run] per section, the declared rewrites applied
    glued = {i: k for kind, k, how, i in faults if kind == "glued-lead"}
    for lead, a, b in spans:
        cuts = [a, *sorted(i for i in glued if a < i < b), b]
        for x, y in zip(cuts, cuts[1:]):
            first = LEAD_RE.match(lines[x]) if (x == a and lead is not None) or x in glued else None
            key = keys[a] if x == a else glued[x]
            after = "\n".join([lines[x][first.end():] if first else lines[x], *lines[x + 1:y]])
            if x in formed:
                bold = first.group("lead")
                if any(s < rows[x]["at"] + first.end() and e > rows[x]["at"]
                       for s, e in (c.span() for c in COMMENT_RE.finditer(body))):
                    raise Refused(f"{tid}: a comment inside the label {lines[x][:first.end()]!r} — fix it by hand")
                stop = next((i for i in range(x + 1, len(rows)) if rows[i]["blank"] and not rows[i]["hidden"]),
                            len(rows))
                words = rows[x]["outside"][first.end():]
                more = [rows[i]["outside"] for i in range(x + 1, stop) if rows[i]["kind"] == "text"]
                if _closer_opens(bold, words, "\n".join([words, *more])):
                    raise Refused(f"{tid}: the `**` that ends {lines[x][:first.end()]!r} opens another bold run — write "
                                  "`**Name:**` with no bold inside it if it is a section, else open the paragraph with "
                                  "words or drop the bold, by hand")
                name = _respelled(bold)
                if not name:
                    raise Refused(f"{tid}: the label {lines[x][:first.end()]!r} has no name to respell — reword it by "
                                  "hand")
                new = field_key(name)
                if new != key and (new in reads or new.startswith("event (") or
                                   new in {v for i, v in keys.items() if i != a and v is not None}
                                   | set(glued.values())):  # D7: tested after splitting, so a glued lead's key too
                    raise Refused(f"{tid}: respelling {lines[x][:first.end()]!r} as **{name}:** would make it "
                                  f"{'another section of the entry' if new not in reads else 'a section this format reads'}"
                                  " — reword it by hand")
                labelled = bold.strip().endswith((".", ":")) or words.startswith(":")
                if not (labelled or new in reads or new.startswith("event (")) and (words.strip() or more):
                    raise Refused(f"{tid}: the bold opening {lines[x][:first.end()]!r} runs on into its paragraph, so "
                                  f"it may be no label — write **{name}:** if it is a section, else open the paragraph "
                                  "with words or drop the bold, by hand")
                after = after[1:] if after.startswith(":") else after
                tail = lines[x][first.end():]
                lines[x] = f"**{name}:**{tail[1:] if tail.startswith(':') else tail}"
                key = new
            expected.append([key, after.strip()])
    for i in sorted(glued, reverse=True):
        lines.insert(i, "")
    rows = _body_lines("\n".join(lines))
    spanned = _ask_spans(rows)
    asks = [(a, b) for a, b, hidden in spanned if not hidden]  # v3.6: a commented-out Ask is none of them
    if len(asks) > 1:
        raise Refused(f"{tid}: the body has {len(asks)} Ask sections — keep one, by hand")
    if asks:
        a, b = asks[0]
        got = _ask_reading(rows, a, b)
        if not got["value"]:
            raise Refused(f"{tid}: its Ask's lead line holds no question — write it there, by hand")
        if got["past"]:
            end = got["para_end"]
            if any(LIST_ITEM_RE.match(lines[i]) or FENCE_RE.match(lines[i]) for i in range(a + 1, end)):
                raise Refused(f"{tid}: its Ask's first paragraph holds a list or a fence — make it one sentence, by hand")
            joined = None
            if len(got["para"]) > 1:
                para = range(a, end)
                if any(rows[i]["spans"] for i in para) or \
                        any("`" in lines[i] for i in para):
                    raise Refused(f"{tid}: its Ask's first paragraph runs over lines and holds a comment or a code "
                                  "span — join it by hand")
                if any(re.match(r"^(?: {4}|[ \t]*[>|#]|[ \t]*(?:-{3,}|={3,}|\*{3,}|_{3,})[ \t]*$)", lines[i]) or LIST_ITEM_RE.match(lines[i])
                       or FENCE_RE.match(lines[i]) for i in got["para"][1:]) or \
                        any(lines[i].endswith(("\\", "  ")) for i in got["para"][:-1]):
                    raise Refused(f"{tid}: its Ask's first paragraph holds a line that is not plain text — join it by "
                                  "hand")
                joined = " ".join(" ".join(lines[i] for i in got["para"]).split())
            rest = lines[end:b]
            while rest and not rest[0].strip():
                rest = rest[1:]
            more = any(r["kind"] == "text" for r in rows[end:b])
            if more and any(not hidden for _, _, hidden in _context_spans(rows)):  # v4.0: not one in a comment
                raise Refused(f"{tid}: it has a Context section beside an Ask of several paragraphs — merge them by hand")
            head = [joined] if joined is not None else lines[a:end]
            block = [*head, *(["", "**Context:**", "", *rest] if more else ["", *rest] if rest else [])]
            lines[a:b] = block
            nth = [a_ for a_, _, _ in spanned].index(a)  # of the Asks, those inside a comment counted
            at = [n for n, e in enumerate(expected) if e[0] == "ask"][nth]
            ask_words = " ".join(lines[a].split()) if joined is not None else "\n".join(head)
            m_ = _lead(ask_words)
            expected[at][1] = (ask_words[m_.end():] if m_ else ask_words).strip()
            if more:
                expected.insert(at + 1, ["context", "\n".join(rest).strip()])
            elif rest:
                expected[at][1] = (expected[at][1] + "\n\n" + "\n".join(rest)).strip()
    new_body = "\n".join(lines)
    actual = []
    for lead, a, b in _section_spans(lines):
        first = _lead(lines[a]) if lead is not None else None
        after = "\n".join([lines[a][first.end():] if first else lines[a], *lines[a + 1:b]])
        actual.append([_section_key(lead) if lead is not None else None, after.strip()])
    # no input is known to leave a fault where the sections read as expected: the first test is the one reached
    if actual != expected or _body_faults(new_body):
        raise Refused(f"{tid}: the rewrite would not read back its sections under the declared rewrites alone — "
                      "fix it by hand")
    return canonical(_render(tid, m.group(3), header, new_body))


def _section_key(lead: str) -> str:
    """A section's name for matching: its lead's ``field_key`` with a trailing colon dropped, so
    ``Done when`` and ``Done when:`` are one name; a qualified lead (``Fix (to design):``) keeps its
    whole text and so matches only itself."""
    return field_key(lead.strip().rstrip(":"))


def _declared_keys(declared_fields) -> set[str]:
    """The ledger's ``Fields:`` names (``declared()``'s keys, or names as written) as section keys."""
    return {_section_key(str(x)) for x in (declared_fields or ()) if str(x).strip()}


def _misplaced_section(key: str, declared: set[str]) -> bool:
    """A body section so keyed belongs elsewhere (v2.8): ``Title`` (the heading's) or a header name — the
    format's own fields but ``Location``, or a name the ledger's ``Fields:`` line declares."""
    return key == "title" or key in HEADER_NAMES or key in declared


def _misplaced_field_refusal(name: str) -> str:
    """Why a header field named ``Title`` or ``Log`` is not written (v2.8)."""
    if field_key(name) == "title":
        return "the title is the heading: use set --title"
    return "the Log is a section its writers write, never a header field"


def _misplaced_refusal(name: str, key: str) -> str:
    """Why a section named ``name`` is not added (v2.8): the verb that writes it instead."""
    if key == "title":
        return "the title is the heading: use set --title"
    return f"{name} is a header field: use set"


def misplaced_names(text: str, declared_fields=()) -> list[tuple[str, str]]:
    """``check()``'s ``misplaced-name`` (ℹ, v2.8) for one entry: [(field_key, sentence)], once for each
    misplaced section — a body section named ``Title`` or a header name — and each misplaced field, a header
    field named ``Title`` or ``Log``. An entry ``_entry_parts()`` refuses is not read (its own flag says why)."""
    try:
        m, header, body = _entry_parts(text)
    except Refused:
        return []
    tid, declared = m.group(1), _declared_keys(declared_fields)
    have = {field_key(n) for n, _ in header}
    out, seen = [], set()
    sections = _entry_sections(body)
    for lead, _ in sections:
        key = _section_key(lead) if lead is not None else None
        if key is None or key in seen or not _misplaced_section(key, declared):
            continue
        seen.add(key)
        name = lead.strip().rstrip(":").strip()
        n = len(_keyed(sections, key))
        if n > 1:
            where = "but the title is the heading" if key == "title" else "which belongs in the header"
            why = (f"its body has {n} sections named {name}, {where} — edit and --remove refuse "
                   "a name two sections share: merge them and fix it by hand")
        elif key == "title":
            why = (f"a body section named {name} is not the title, which is the heading — remove it with "
                   f"edit {tid} --section {name} --remove (set --title retitles)")
        elif key in have:
            why = (f"a body section named {name} belongs in the header — remove it with "
                   f"edit {tid} --section {name} --remove")
        else:
            why = (f"a body section named {name} belongs in the header — set {name} first, then remove it with "
                   f"edit {tid} --section {name} --remove")
        out.append((key, why))
    for n, _ in header:
        key = field_key(n)
        if key == "title":
            out.append((key, f"a header field named {n.strip()} is not the title, which is the heading — retitle with "
                             f"set {tid} --title, and remove the field with an empty set value (--field '{n.strip()}=')"))
        elif key == "log":
            out.append((key, f"a header field named {n.strip()} is not the Log, a section its writers write — remove "
                             f"it with an empty set value (set {tid} --field '{n.strip()}=')"))
    return out


def entry_text(tid: str, title: str, fields, sections, *, filed: Mapping | None = None,
               declared_fields=()) -> str:
    """A new entry in canonical form: ``## <tid>: <title>``, its ``fields`` ({name: value} or (name,
    value) pairs, one line each; an empty value is left out), then ``sections`` — (name, text) pairs or a {name: text}
    mapping, each written ``**<name>:** <text>``, a whitespace-only line emptied (in a code block
    too); a first pair with no name is the unnamed lead, written as given. Raises Refused for an id that is not ``TD-n``, an empty or multi-line title, a
    field that is not one ``**Name:** value`` line, a field named twice, and sections that would not
    read back as given (a paragraph of a section's text that opens with a lead, ``**Name:**``, would start another).

    A Blocked by (v2.4) is written with its ids first, then its gates in the canonical order; a value
    holding an unreadable or retired item (the old form ``decision (<who>) <text>`` among them, v3.0) is
    written as given, for ``check()`` to flag.

    ``filed`` (v2.4: {today, who, session, words, while}) writes the entry's Log: its first line,
    ``filed by <who>, session <s>[, while <id>]: "<words>"``, then one ``gate added: <gate>`` for each
    gate its Blocked by is filed with, in the canonical order. With it, Added is a bare date, Status (if given)
    is ``Open``, and no section is named Log; ``today`` is a date, ``YYYY-MM-DD`` or an aware datetime.

    From v2.8 it also refuses a field named ``Title`` or ``Log``, and a section named ``Title`` or a header name
    (``HEADER_NAMES``, or a name of the ledger's ``Fields:`` line, given as ``declared_fields``)."""
    if not ID_ITEM_RE.match(str(tid)):
        raise Refused(f"an entry's id is TD-n, not {tid!r}")
    title = str(title or "")
    if not title.strip() or "\n" in title.strip():
        raise Refused("an entry needs its title, on one line")
    header, seen = [], set()
    for name, value in (fields.items() if isinstance(fields, Mapping) else fields or ()):
        name, value = str(name).strip(), str(value or "").strip()
        if not value:
            continue
        if "\n" in value or "\r" in value:
            raise Refused(f"the {name} field is one line (cadence.md §2.12)")
        if field_key(name) in MISPLACED_FIELDS:  # v2.8
            raise Refused(_misplaced_field_refusal(name))
        m = FIELD_RE.match(f"**{name}:** {value}")
        if not m or m.group(1) != name or m.group(2) != value:
            raise Refused(f"{name!r}: {value!r} would not read back as one field")
        if field_key(name) in seen:
            raise Refused(f"the field {name!r} is named twice")
        seen.add(field_key(name))
        header.append((name, _written_blocked(value) if field_key(name) == "blocked by" else value))
    pairs = list(sections.items()) if isinstance(sections, Mapping) else list(sections or ())
    declared = _declared_keys(declared_fields)
    for name, _ in pairs:  # v2.8: a section that belongs in the header, or the heading
        if name and _misplaced_section(_section_key(f"{str(name).strip()}:"), declared):
            raise Refused(_misplaced_refusal(str(name).strip().rstrip(":"), _section_key(f"{str(name).strip()}:")))
    if filed is not None:
        added, status = _value(header, "added"), _value(header, "status")
        if added is not None and not ISO_DAY_RE.fullmatch(added):
            raise Refused(f"a filed entry's Added is the date alone (its words go in the Log), not {added!r}")
        if status is not None and status != "Open":
            raise Refused(f"a filed entry's Status is Open (its notes go in the Log), not {status!r}")
        if any(name and _section_key(f"{name}:") == "log" for name, _ in pairs):
            raise Refused("a filed entry's Log is written from filed, not given as a section")
        day = utc_day(filed.get("today"), "filed")
        lines = [f"- {day}: {_filed_line(filed)}"]
        for gate in gate_items(parse_gates(_value(header, "blocked by"), moved=True)):
            lines.append(f"- {day}: gate added: {gate}")
        pairs.append((None, "\n".join([f"**{LOG_LEAD}**", *lines])))  # written as given: lines under the lead
    if pairs and not header:
        raise Refused("an entry with sections needs at least one field: the paragraph after the heading "
                      "is the header block")
    parts, want = [], []
    for k, (name, words) in enumerate(pairs):
        words = "\n".join(ln.rstrip() if not ln.strip() else ln
                          for ln in str(words or "").replace("\r\n", "\n").split("\n")).strip("\n")
        if not words.strip():
            raise Refused(f"the section {name or '(unnamed)'!r} is empty")
        if not name:
            if k and not (filed is not None and k == len(pairs) - 1):
                raise Refused("only the first section may have no name — the text before the first lead")
            parts.append(words)
            want.append((_section_key(LOG_LEAD) if k else None, words))
            continue
        lead = f"{str(name).strip()}:"
        parts.append(f"**{lead}** {words}")
        want.append((_section_key(lead), parts[-1]))
    out = canonical(_render(str(tid), title, header, "\n\n".join(parts)))
    got = [(_section_key(lead) if lead is not None else None, t)
           for lead, t in _entry_sections(_entry_parts(out)[2])]
    if got != want or _readback(out)[2] != {field_key(n): v for n, v in header}:
        raise Refused("the entry would not read back with these fields and sections — a paragraph "
                      "opening with **Name:** starts a section of its own; rephrase it")
    return out


ENTRY_ACTIONS = ("set", "note", "edit", "archive", "reopen", "renumber", "rename_ref")
_ENTRY_ARGS = {"set": {"fields", "title"}, "note": {"words"}, "edit": {"section", "words", "remove", "declared_fields"},
               "archive": {"why", "pr", "pointer", "as_is", "superseded_by", "dropped"}, "reopen": {"why"},
               "renumber": {"new"}, "rename_ref": {"old", "new", "same_entry"}}  # each action's keyword arguments
_DATED_ACTIONS = ("note", "archive", "reopen")  # the actions that write today's date
_TODAY_ACTIONS = _DATED_ACTIONS + ("set", "edit")  # also take today (v2.5): set and edit only to date a gate or a retitle
PR_IN_TEXT_RE = re.compile(r"#\d+")  # a consumer reads the first `#<digits>` of a Resolved line as its PR
ISO_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")  # the one form a date is written in


def _is_id(x: object, other_repo: bool = False) -> bool:
    """``x`` is ``TD-n`` (or, ``other_repo``, also ``<repo>#TD-n``) and nothing more, not even a newline."""
    return isinstance(x, str) and bool(ID_ITEM_RE.fullmatch(x) or (other_repo and XREPO_ITEM_RE.fullmatch(x)))


def _one_line(what: str, words: str | None) -> str:
    """``words`` collapsed to one line, or Refused: a field, and the line written into one, is one line."""
    if words is not None and ("\n" in str(words).strip() or "\r" in str(words).strip()):
        raise Refused(f"{what} is one line (cadence.md §2.12)")
    said = " ".join(str(words or "").split())
    if not said:
        raise Refused(f"{what} needs its words")
    return said


def _log_words(what: str, words: str) -> str:
    """``words`` a writer puts in a Log line, or Refused when they hold a whole HTML comment (v4.0, TD-344):
    the Log is read with comments dropped (TD-274), so the line would not read back as written."""
    if COMMENT_RE.search(words):
        raise Refused(f"the {what}'s words hold an HTML comment, which the Log does not read, so its line would not "
                      "read back as written — give the words without it")
    return words


def _value(header: list[tuple[str, str]], key: str) -> str | None:
    return next((v for n, v in header if field_key(n) == key), None)


def _with(header: list[tuple[str, str]], name: str, value: str | None) -> list[tuple[str, str]]:
    """``header`` with the field ``name`` set to ``value`` (in its place, or last), or removed for None."""
    key, out, done = field_key(name), [], False
    for n, v in header:
        if field_key(n) != key:
            out.append((n, v))
        elif value is not None and not done:
            out.append((n, value))
            done = True
    return out if done or value is None else [*out, (name, value)]


def _as_read(value: str) -> str:
    """A header value as the reader reads it: the HTML comments closed on its own line dropped. One that runs
    on stays, so a writer that compares with this refuses it: it would hide what is written after it."""
    return COMMENT_RE.sub("", value).strip(" \t")


def _fields_as_read(header: list[tuple[str, str]], was_written: Mapping[str, str],
                    rewritten: tuple[str, ...]) -> dict[str, str]:
    """``header``'s fields as ``entries()`` should read them after a write (TD-370, TD-375, TD-377): a field left
    as written, or one of ``rewritten`` (a writer that kept its comments), with those dropped; any other new or
    changed value as given, so one that holds a comment does not read back."""
    out = {field_key(n): v for n, v in header}
    return {k: _as_read(v) if k in rewritten or v == was_written.get(k) else v for k, v in out.items()}


def _field_comments(name: str, value: str | None) -> list[str]:
    """The HTML comments of the header field ``name``'s ``value``, which a rewrite of it keeps; Refused for one
    not closed on its line."""
    if "<!--" in COMMENT_RE.sub("", value or ""):
        raise Refused(f"{name} holds an HTML comment that does not close on its line, so a rewrite of the field "
                      "would cut it — close it on that line, or move it below the header, by hand")
    return COMMENT_RE.findall(value or "")


def _keyed(sections: list[tuple[str | None, str]], key: str) -> list[int]:
    return [i for i, (lead, _) in enumerate(sections) if lead is not None and _section_key(lead) == key]


def _one_copy(value: str) -> str:
    """A Blocked by value with each id named once: a later copy of an id (a local one by number, another
    repo's by ``ref_key``) dropped with its comma; the rest, gates and unreadable items among it, as written."""
    g = parse_gates(value)
    keys = [f"#{_num(x)}" if "#" not in x else ref_key(x) for x in g["ids"]]
    if len(set(keys)) == len(keys):
        return value
    out, seen, rest = [], set(), value.strip(" \t")
    while rest:
        m = GATE_ITEM_SEP_RE.search(rest)
        item, rest = (rest[: m.start()], rest[m.end():]) if m else (rest, "")
        if ID_ITEM_RE.match(item) or XREPO_ITEM_RE.match(item):
            k = f"#{_num(item)}" if "#" not in item else ref_key(item)
            if k in seen:
                continue
            seen.add(k)
        if item:
            out.append(item)
    return ", ".join(out)


def _rename(value: str, old: str, new: str) -> str:
    """``value`` with each id item ``old`` written ``new``; a local id matches by number (``TD-7`` is ``TD-007``),
    spelled with ``TD``, ``old``'s or ``new``'s prefix, or one of the scope's names (v4.0, ``prefixed()``)."""
    m = ID_ITEM_RE.match(old)
    if m:
        names = {TD_PREFIX, _prefix_of(old), _prefix_of(new.rpartition("#")[2]), *_NAMES.get()}
        rx = re.compile(rf"(?<![\w#/.-])(?:{'|'.join(sorted(names))})-0*{int(m.group(1))}(?!\d)")
    else:
        repo, tid = XREPO_ITEM_RE.match(old).groups()
        rx = re.compile(rf"(?<![\w/.-])(?i:{re.escape(repo)})#{PREFIX_SHAPE}-0*{_num(tid)}(?!\d)")
    return rx.sub(new, value)


def _rename_outside_comments(value: str, old: str, new: str) -> str:
    """``_rename()`` of ``value`` but for its HTML comments, which stay as written: an id there is no reference."""
    parts = re.split(f"({COMMENT_RE.pattern})", value)  # the comments are the odd parts
    return "".join(x if i % 2 else _rename(x, old, new) for i, x in enumerate(parts))


def _rename_covers(section: str, lead: str, old: str, new: str) -> str:
    """A ``**Covers:**`` section (``lead`` its lead) with each listed item numbered as ``old`` written ``new``, the
    list read as ``_listed_parts()`` reads it: comments dropped, then the first line with words after the lead,
    split at its commas, an id matched by number whatever its prefix. All else stays as written, and so does an item
    a comment splits, which ``edit_entry()`` then refuses."""
    hidden = {i for c in COMMENT_RE.finditer(section) for i in range(*c.span())}
    at = [i for i in range(len(section)) if i not in hidden]  # where each character the reader sees stands
    seen = "".join(section[i] for i in at)
    start = len(seen) - len(seen[len(lead) + 4:].lstrip())
    out = section
    for m in reversed(list(re.finditer(r"[^,]+", seen[start:].split("\n", 1)[0]))):
        item = m.group().strip()
        if not ID_ITEM_RE.match(item) or _num(item) != _num(old):
            continue
        a = start + m.start() + m.group().index(item)
        first, last = at[a], at[a + len(item) - 1]
        if last - first == len(item) - 1:
            out = out[:first] + new + out[last + 1:]
    return out


def dependents(ledger: str, tid: str) -> list[str]:
    """The open entries of ``ledger`` whose Blocked by names ``tid`` (a local id, matched by number), in file order.
    An item with a prefix the ledger does not list names nothing (v4.0)."""
    names = prefixes(ledger)
    return [e["id"] for e in entries(ledger) if _num(e["id"]) != _num(tid)
            and any("#" not in x and _num(x) == _num(tid) and _prefix_of(x) in names
                    for x in parse_gates(e["blocked_raw"])["ids"])]


def archive_plan(ledger: str, archive: str, tid: str, *, superseded_by: str | None = None, dropped: bool = False,
                 resolve: Resolve | None = None) -> dict:
    """What archiving open entry ``tid`` leaves its dependents (v2.4, SPEC *Superseded and dropped*):
    ``{successor, rewire}``. Raises Refused when the archive may not go ahead.

    - Resolved (neither keyword): ``{successor: None, rewire: []}``; its dependents are released as before.
    - ``dropped``: refused while any open entry is Blocked by ``tid``, naming every one — each is decided
      first.
    - ``superseded_by`` (``TD-m`` or ``<repo>#TD-m``): the successor followed through each Superseded entry
      to the end of its chain, which ``successor`` names and the archive writes. It must be open or
      Resolved: refused when it names no entry (or one the resolver cannot answer), ends in Dropped or in a
      Status word this reader does not know (TD-039), loops,
      or is ``tid`` itself or one of its dependents (which would block on itself). ``rewire``: the
      dependents, each to get ``edit_entry(…, "rename_ref", old=tid, new=successor)`` in the same change.

    A dependent with no number yet (v4.0) is named, in ``rewire`` and in a refusal, by its file,
    ``unnumbered/<name>.md``.

    In a moved ledger (v4.0) every way of archiving is refused while ``tid`` is a covered part (``_covered_held()``)
    and while it carries a person's gate on which no answer stands, or only **Not clear**: ``_held_by_person()``."""
    ledger, files = _placeheld(ledger)
    if not _is_id(tid) or not any(_num(e["id"]) == _num(tid) for e in entries(ledger)):
        raise Refused(f"{tid!r} names no open entry")
    _covered_held(ledger, tid)
    _held_by_person(ledger, tid)
    deps = dependents(ledger, tid)
    named = [files.get(d, d) for d in deps]
    if dropped and superseded_by is not None:
        raise Refused("an entry is dropped or superseded, not both")
    if dropped:
        if deps:
            raise Refused(f"{tid} cannot be dropped while {', '.join(named)} {'is' if len(deps) == 1 else 'are'} "
                          f"Blocked by it — decide each first: drop the blocker, or block it on what replaces {tid}")
        return {"successor": None, "rewire": []}
    if superseded_by is None:
        return {"successor": None, "rewire": []}
    if not _is_id(superseded_by, other_repo=True):
        raise Refused(f"superseded by another entry's TD-n or <repo>#TD-n, not {superseded_by!r}")
    live_nums = {_num(e["id"]) for e in entries(ledger)} - {_num(tid)}
    gone = dict(_archived_status(archive))
    _forget_unlisted(gone, prefixes(ledger))
    gone[_num(tid)] = {"id": tid, "word": "superseded", "successor": superseded_by,
                       "status_word": ""}  # as the archive will read it
    path, state, word = _chain(superseded_by, live_nums, gone, resolve)
    end = path[-1]
    if "#" not in end and _num(end) == _num(tid) or state == "cycle":
        raise Refused(f"superseding {tid} by {superseded_by} loops back ({' → '.join(path)}) — name another successor")
    if state == "dropped":
        raise Refused(f"the successor's chain ({' → '.join(path)}) ends in an entry archived Dropped — a successor is "
                      "open or Resolved")
    if state == "unknown-status":
        raise Refused(f"the successor's chain ({' → '.join(path)}) ends in an entry archived with a Status word this "
                      f"reader does not know ({word}) — a successor is open or Resolved")
    if state in ("unknown", "unresolved"):
        what = "names no entry in the ledger or the archive" if state == "unknown" else "cannot be resolved"
        via = "" if len(path) == 1 else f" (its chain: {' → '.join(path)})"
        raise Refused(f"the successor {end} {what}{via} — a successor exists, open or Resolved")
    own = [d for d in deps if "#" not in end and _num(d) == _num(end)]
    if own:
        raise Refused(f"{files.get(own[0], own[0])} is Blocked by {tid} and is its successor: it would block on itself — name another "
                      "successor, or take the blocker off it first")
    if "#" not in end:  # a successor that waits, through its own blockers, on a dependent would close a loop
        edges = {_num(e["id"]): [_num(x) for x in parse_gates(e["blocked_raw"])["ids"] if "#" not in x]
                 for e in entries(ledger)}
        dep_nums, seen, todo = {_num(d): d for d in deps}, set(), [_num(end)]
        while todo:
            n = todo.pop()
            for m in edges.get(n, []):
                if m in dep_nums:
                    raise Refused(f"the successor {end} waits on {files.get(dep_nums[m], dep_nums[m])}, which is Blocked by {tid}: rewired, "
                                  "they would block on each other — name another successor, or untangle them first")
                if m not in seen and m != _num(tid):
                    seen.add(m)
                    todo.append(m)
    return {"successor": end, "rewire": named}


def _covered_held(ledger: str, tid: str) -> None:
    """Refused when open entry ``tid`` of a moved ledger is a covered part (v4.0, SPEC *A covered part's gate goes
    with the question*): it is let go first, then archived."""
    if format_major(ledger) < MOVED_MAJOR:
        return
    with prefixed(set(prefixes(ledger)) | _spelled_names([ledger])):
        records = {_num(e["id"]): e for e in entries(ledger)}
        e = records[_num(tid)]
        parent = parse_part_of(e["part_of_raw"])[0]
        above = records.get(_num(parent)) if parent else None
        if above is None:
            return
        texts = {above["id"]: next(t for i, t in _entry_texts(ledger).items() if _num(i) == _num(above["id"]))}
        if any(_covered(e["id"], who, above, texts) for who in parse_gates(e["blocked_raw"], moved=True)["decisions"]):
            raise Refused(f"{e['id']} is a covered part of {above['id']}, whose question answers for it — press there")


def _held_by_person(ledger: str, tid: str) -> None:
    """Refused when open entry ``tid`` of a moved ledger carries a person's gate that nothing the person said ends
    (v4.0, SPEC *A moved ledger*): a step is taken off first by ``found``, a gate with an answer on it may go."""
    if format_major(ledger) < MOVED_MAJOR:
        return
    with prefixed(set(prefixes(ledger)) | _spelled_names([ledger])):
        e = next(x for x in entries(ledger) if _num(x["id"]) == _num(tid))
        text = next(t for i, t in _entry_texts(ledger).items() if _num(i) == _num(tid))
        g = parse_gates(e["blocked_raw"], moved=True)
        declared_off = ledger_not_answers(ledger)
        for kind, who in [("decision", w) for w in g["decisions"]] + [("step", w) for w in g["steps"]]:
            gate = f"{kind} ({who})"
            got = answer_standing(text, gate, declared_off)
            if got is None or _answers_nothing(got["words"], declared_off):
                raise Refused(f"{e['id']} waits on {gate}, on which no answer of the person's stands — it is not "
                              "archived from under them" + (": a step found done is closed with found"
                                                            if kind == "step" else ": the question is theirs"))


# ---------------------------------------------------------------------------------------------
# The Log (v2.4): an entry's dated history, the body's last section
# ---------------------------------------------------------------------------------------------

LOG_LEAD = "Log:"
LOG_LINE_RE = re.compile(r"^- (?P<date>\d{4}-\d{2}-\d{2}): (?P<words>\S.*?)$")
# The writer prefixes (SPEC *The Log*): `note` refuses words that begin with one, and a lifted
# Status note that would is written `note: <text>`.
LOG_PREFIXES = ("filed by ", "gate added:", "gate lifted:", "gate reassigned:", "kept waiting:",
                "gate lift skipped:", "was:", "archived:", "reopened —", "retitled:")  # retitled: v2.8
# A moved ledger's (v4.0): reserved to `note` everywhere, a malformed line only in a ledger at 4.
LOG_MOVED_PREFIXES = ("answered:", "asked again:", "gate applied:", "gate found done:", "sent back to design",
                      "check filed:")
LOG_TOKEN = r"[A-Za-z0-9_.@/-]+"  # who, a session, a host: no spaces, commas, colons or quotes
LOG_ID = rf"(?:{REPO}#)?{ID_SHAPE}"  # the ids Blocked by takes
LOG_PERSON_GATE = r"(?:decision|step) \(" + PERSON + r"\)"
LOG_GATE = LOG_PERSON_GATE + r"|until \d{4}-\d{2}-\d{2}|event \([a-z0-9-]+\)"
LOG_LIFT_SUFFIX = rf"; board {REPO}|; no board item|; shared board item left open"
# v3.4: a delegated answer's `by <delegate> for <person> (<scope>)`, in the answer and kept-waiting shapes alone
LOG_BY_DELEGATED = rf"(?P<by>{LOG_TOKEN})(?: for (?P<person>{LOG_TOKEN}) \((?P<scope>{LOG_TOKEN})\))?"
# Each writer-made shape, tried in this order; a quoted label or words run to the line's last `"`.
LOG_SHAPES = (
    ("filed", re.compile(rf"filed by (?P<who>{LOG_TOKEN}), session (?P<session>{LOG_TOKEN})"
                         rf"(?:, while (?P<while>{LOG_ID}))?: \"(?P<words>.*)\"")),
    ("gate-added", re.compile(rf"gate added: (?P<gate>{LOG_GATE})")),
    ("gate-lifted", re.compile(rf"gate lifted: (?P<gate>{LOG_PERSON_GATE}|event \([a-z0-9-]+\)) — by "
                               rf"{LOG_BY_DELEGATED}; answer \"(?P<label>.*)\"(?P<suffix>{LOG_LIFT_SUFFIX})?")),
    ("gate-lifted", re.compile(rf"gate lifted: (?P<gate>decision \({PERSON}\)) — by (?P<by>{LOG_TOKEN}); "
                               r"override: (?P<why>\S.*)")),
    ("gate-lifted", re.compile(rf"gate lifted: (?P<gate>event \([a-z0-9-]+\)) — by (?P<by>{LOG_TOKEN}); "
                               r"(?P<check>[a-z0-9-]+) passed; (?P<evidence>\S+)")),
    ("gate-lifted", re.compile(rf"gate lifted: (?P<gate>until \d{{4}}-\d{{2}}-\d{{2}}) — by (?P<by>{LOG_TOKEN}); "
                               r"date reached")),
    ("gate-lift-skipped", re.compile(rf"gate lift skipped: (?P<id>{LOG_ID}) no longer carries "
                                     rf"(?P<gate>decision \({PERSON}\)|event \([a-z0-9-]+\))")),
    ("kept-waiting", re.compile(rf"kept waiting: (?P<gate>{LOG_GATE}) — by {LOG_BY_DELEGATED}; "
                                r"answer \"(?P<label>.*)\"(?:; asks again (?P<asks_again>\d{4}-\d{2}-\d{2}))?")),
    ("gate-reassigned", re.compile(rf"gate reassigned: (?P<gate>decision \({PERSON}\)) → "
                                   rf"(?P<to>decision \({PERSON}\)) — by (?P<by>{LOG_TOKEN}); (?P<why>\S.*)")),
    ("archived", re.compile(r"archived: (?P<word>[A-Za-z]+) — (?P<why>\S.*)")),
    ("reopened", re.compile(r"reopened — (?P<why>\S.*)")),
    ("was", re.compile(r"was: (?P<status>\S.*)")),
    ("retitled", re.compile(r"retitled: was \"(?P<title>.*)\"")),  # v2.8: the heading's title before set changed it
    # v4.0, a moved ledger's (SPEC *A moved ledger*); after the shapes above, whose places log_line() counts
    ("answered", re.compile(rf"answered: (?P<gate>{LOG_PERSON_GATE}) — by {LOG_BY_DELEGATED}; "
                            r"answer \"(?P<label>.*)\"")),
    ("asked-again", re.compile(rf"asked again: (?P<gate>{LOG_PERSON_GATE})")),
    ("gate-applied", re.compile(rf"gate applied: (?P<gate>{LOG_PERSON_GATE}) — by (?P<by>{LOG_TOKEN}); "
                                rf"(?:covered by (?P<covered>{ID_SHAPE}); )?(?P<why>\S.*)")),
    ("gate-found-done", re.compile(rf"gate found done: (?P<gate>step \({PERSON}\)) — by (?P<by>{LOG_TOKEN}); "
                                   r"(?P<why>\S.*)")),
    # `<who>` may be `the person's session <name>`, and with no words the line ends after it
    ("sent-back", re.compile(r"sent back to design — by (?P<by>[^;\s](?:[^;]*[^;\s])?)(?:; (?P<why>\S.*))?")),
    ("check-filed", re.compile(rf"check filed: (?P<gate>until \d{{4}}-\d{{2}}-\d{{2}}|event \([a-z0-9-]+\)) — by "
                               rf"(?P<by>{LOG_TOKEN}); (?P<entry>{ID_SHAPE})")),
)
# The Status words, in two roles: the head words status_notes_to_log() reads (SPEC *The Log*), the four
# of the target table and the reserved ones v2.5's migrate maps away; and the words an archived blocker's
# Status is known by (SPEC *Superseded and dropped*, TD-039). A word added here is one pickable() reads:
# as closed and done, unless it joins Superseded's or Dropped's rules; a word outside it keeps the block.
# Whoever adds one decides both roles.
STATUS_WORDS = ("open", "resolved", "superseded", "dropped", "designed", "built", "partly", "live", "in",
                "done", "moved", "obe")
# The head, read whole or not at all: the word is followed by its end, a `:`, its date or `by`, or by a
# `.` and then any of those or whitespace; a date or a `by <id>` there is part of the head, and is followed
# by the end, whitespace or a `:`. A lowercase `by` and whitespace straight after the word, its `.` or its
# date always begins a `by <id>`, so with no id there the Status is prose. So `Resolved. Shipped it` is a
# head and a tail (TD-242), and `In progress`, `Open, held`, `Resolved 2026-10-03.`,
# `Open 2026-01-01T10:00`, `Resolved by hand` and `Resolved. by hand` are prose.
STATUS_HEAD_RE = re.compile(
    r"^(?P<word>[A-Za-z]+)(?:\.(?=$|:|[ \t])|(?=$|:|[ \t]+\d{4}-\d{2}-\d{2}|[ \t]+by[ \t]))"
    r"(?:[ \t]+(?P<date>\d{4}-\d{2}-\d{2})(?![\d-])|(?![ \t]+\d{4}-\d{2}-\d{2}))"
    rf"(?:[ \t]+by[ \t]+(?P<by>{LOG_ID})|(?![ \t]+by[ \t]))"
    r"(?=$|:|[ \t])")
WAS_CUT = " — was: "
LOG_AGE_KINDS = ("gate-added", "kept-waiting", "gate-reassigned")


def log_line(line: str, moved: bool = False) -> dict | None:
    """One Log line read: {date, kind, text} and the shape's parts, or None for a line that is not
    ``- YYYY-MM-DD: words``. ``kind`` is a writer shape's (``filed``, ``gate-added``, ``gate-lifted``,
    ``gate-lift-skipped``, ``kept-waiting``, ``gate-reassigned``, ``archived``, ``reopened``, ``was``,
    ``retitled`` (v2.8)),
    ``note`` for any other words, or ``malformed`` for words that begin with a writer prefix and do
    not take its shape. A ``gate-lifted`` line also says ``via``: answer, override, check or date. A
    ``gate-lifted`` answer line and a ``kept-waiting`` line (v3.4) also carry ``delegate`` and ``scope``, null
    unless the line is delegated, `by <delegate> for <person> (<scope>)`, whose ``by`` is then the person.

    v4.0 adds ``answered`` (delegated as above), ``asked-again``, ``gate-applied`` (``covered``, the covering
    entry, where the line says so), ``gate-found-done``, ``sent-back`` and ``check-filed`` (``entry``, the one the
    gate sweep filed), and a ``kept-waiting`` line's
    ``asks_again``; each is read in any ledger. With ``moved`` their prefixes make a line out of shape
    ``malformed``, as the earlier prefixes always do."""
    m = LOG_LINE_RE.match(line.rstrip("\r"))
    if not m:
        return None
    words = m.group("words")
    out = {"date": m.group("date"), "text": words}
    for k, (kind, rx) in enumerate(LOG_SHAPES):
        s = rx.fullmatch(words)
        if s:
            out["kind"] = kind
            got = s.groupdict()
            delegated = "person" in got
            person = got.pop("person", None)
            out.update({n: v for n, v in got.items() if v is not None and n != "scope"})
            if delegated:  # v3.4: the answer and kept-waiting shapes
                out["delegate"], out["scope"] = (got["by"], got["scope"]) if person is not None else (None, None)
                if person is not None:
                    out["by"] = person
            if kind == "gate-lifted":
                out["via"] = ("answer", "override", "check", "date")[k - 2]
            return out
    out["kind"] = "malformed" if words.startswith(LOG_PREFIXES + (LOG_MOVED_PREFIXES if moved else ())) else "note"
    return out


def _log_section(sections: list[tuple[str | None, str]]) -> int | None:
    at = _keyed(sections, "log")
    if len(at) > 1:
        raise Refused(f"the body has {len(at)} Log sections — merge them by hand")
    return at[0] if at else None


def _log_body_lines(section_text: str) -> list[str]:
    """A Log section's lines after its lead, blank lines dropped."""
    first, _, rest = section_text.partition("\n")
    after = first[first.index("**", 2) + 2:].strip() if first.startswith("**") else first
    return ([after] if after else []) + [ln for ln in rest.split("\n") if ln.strip()]


def log_lines(text: str, moved: bool = False) -> list[dict]:
    """The Log of one entry's text, in file order: each line as ``log_line()`` reads it, or
    {date: None, kind: "unreadable", text} for a line that is not ``- YYYY-MM-DD: words``. HTML comments
    are dropped first (v4.0, TD-274), as ``check()`` and ``sweep()`` drop them, so a line inside one is no
    Log line and the entry's own text reads as theirs."""
    sections = _entry_sections(_entry_parts(COMMENT_RE.sub("", text))[2])
    at = _log_section(sections)
    if at is None:
        return []
    return [log_line(ln, moved) or {"date": None, "kind": "unreadable", "text": ln}
            for ln in _log_body_lines(sections[at][1])]


def log_problems(text: str, moved: bool = False) -> list[tuple[str, str]]:
    """Why one entry's Log is not as its writers write it: [(kind, sentence)] — ``log-not-last`` (a
    section follows the Log, or two Logs) and ``log-line`` (a line that is not ``- YYYY-MM-DD:
    words``, a writer prefix not in its shape, or (v4.0) a date that is no day of the calendar). HTML comments
    are dropped first, as ``log_lines()`` drops them (v4.0, TD-274)."""
    try:
        sections = _entry_sections(_entry_parts(COMMENT_RE.sub("", text))[2])
    except Refused:
        return []
    at = _keyed(sections, "log")
    if not at:
        return []
    out = []
    if len(at) > 1:
        out.append(("log-not-last", f"its body has {len(at)} Log sections — the Log is one section, the body's last"))
    elif at[0] != len(sections) - 1:
        out.append(("log-not-last", "a section follows its Log — the Log is the body's last section; "
                    "move the section above it"))
    for ln in _log_body_lines(sections[at[-1]][1]):
        got = log_line(ln, moved)
        if got is None:
            out.append(("log-line", f"its Log line {ln!r} is not `- YYYY-MM-DD: words`"))
        elif got["kind"] == "malformed":
            out.append(("log-line", f"its Log line {ln!r} begins with a writer's prefix but not in its shape"))
        elif not _real_day(got["date"]):
            out.append(("log-line", f"its Log line {ln!r} is dated {got['date']}, which is no day of the calendar"))
    return out


def _gate_key(gate: str) -> str:
    """A gate compared: a person's name in any case."""
    return " ".join(gate.split()).lower()


def _ask_where(text: str) -> str | None:
    """Where one entry holds its Ask (v3.1): ``"section"`` for a body section named exactly ``Ask``, as the
    body's sections are read (so never a line in a code fence, a lead glued to the paragraph before it, or a
    qualified ``Ask (…)``), else ``"field"`` for a header ``Ask`` field, else None — also for an entry
    ``_entry_parts()`` refuses, whose own faults are flagged already."""
    try:
        _, header, body = _entry_parts(text)
    except Refused:
        return None
    if any(lead is not None and _section_key(lead) == "ask" for lead, _ in _entry_sections(body)):
        return "section"
    return "field" if any(field_key(n) == "ask" for n, _ in header) else None


def _has_ask(text: str) -> bool:
    """Whether one entry's body has a section named exactly ``Ask`` (v4.0, ``ask-missing``). An entry
    ``_entry_parts()`` refuses is read from its heading down, as ``event_sections()`` reads one."""
    try:
        body = _entry_parts(text)[2]
    except Refused:
        body = text.split("\n", 1)[1] if "\n" in text else ""
    return any(lead is not None and _section_key(lead) == "ask" for lead, _ in _entry_sections(body.replace("\r\n", "\n")))


def _ask_answered(text: str, moved: bool = False) -> bool:
    """One entry's Ask is answered (v3.1, SPEC *The ledger*, ``decision-missing``): the last of its Log's
    ``gate added: decision (…)``, ``gate reassigned:``, ``kept waiting: decision (…)`` and ``gate lifted:
    decision (…)`` lines, in file order and never by date, is a ``gate lifted``; the person is not compared. With
    ``moved`` (v4.0) a step's lines count as a decision's, ``asked again`` with them, and ``gate applied`` and
    ``gate found done`` take a gate off as ``gate lifted`` does: the Ask then stays as the record of what was
    asked. A Log that cannot be read — one ``log_problems()`` faults, or one ``log_lines()`` refuses — answers
    nothing."""
    try:
        if log_problems(text, moved):
            return False
        recs = log_lines(text)
    except Refused:
        return False
    persons = ("decision (", "step (") if moved else ("decision (",)
    on = ("gate-added", "kept-waiting", "gate-lifted") + (("asked-again",) if moved else ())
    off = ("gate-lifted",) + (("gate-applied", "gate-found-done") if moved else ())
    last = None
    for rec in recs:
        kind = rec["kind"]
        if kind == "gate-reassigned" or (kind in on + off and _gate_key(rec["gate"]).startswith(persons)):
            last = kind
    return last in off


def _decision_missing(text: str, tid: str, moved: bool = False) -> str | None:
    """``check()``'s ``decision-missing`` (v3.1) for one open entry: why it waits on a person that no reader
    shows — it has an Ask (``_ask_where()``), its Blocked by names no decision (``_names_decision()``) and the
    Ask is not answered (``_ask_answered()``) — or None. With ``moved`` (v4.0) a ``step`` holds the entry for a
    person too, so an Ask left behind by a step that took a question's place is none."""
    where = _ask_where(text)
    if where is None:
        return None
    found = entries(text)
    if not found or _names_decision(found[0]["blocked_raw"]) or _ask_answered(text, moved):
        return None
    if moved and parse_gates(found[0]["blocked_raw"], True)["steps"]:
        return None
    cure = (f"remove the Ask with edit {tid} --section Ask --remove" if where == "section"
            else "remove the field with an empty set value (--field 'Ask=')")
    return ("has an **Ask:** but its Blocked by names no decision (<person>), so nothing shows the person that it "
            f"waits on them — add the gate with set --blocked-by (and the board item a gained decision is owed), or, "
            f"if it waits on no one, {cure}")


def gate_age(text: str, gate: str) -> date | None:
    """The date ``gate`` (as written in Blocked by) has waited since, on one entry (SPEC *The Log*):
    its latest ``gate added``, ``kept waiting`` or ``gate reassigned`` (to it) Log line; else the
    Log's first line; else the Added date; else None. A date that is no day of the calendar (``2026-02-30``)
    is skipped in each (v4.0), so the next one is read. A Log line inside an HTML comment is none
    (``log_lines()``, v4.0)."""
    key, latest, first = _gate_key(gate), None, None
    for rec in log_lines(text):
        if not _real_day(rec["date"]):
            continue
        first = first or rec["date"]
        if rec["kind"] in LOG_AGE_KINDS and _gate_key(rec.get("to") or rec["gate"]) == key:
            latest = rec["date"] if latest is None or rec["date"] >= latest else latest
    if latest or first:
        return date.fromisoformat(latest or first)
    added = ISO_DAY_RE.search(_value(_entry_parts(text)[1], "added") or "")
    return date.fromisoformat(added.group(0)) if added and _real_day(added.group(0)) else None


def gate_added(text: str, gate: str) -> date | None:
    """When ``gate`` (as written in Blocked by) was added, on one entry (v2.5, SPEC *The Log*): the date of
    the last ``gate added`` Log line for it in the Log's order (never by date), compared as ``gate_age()``
    compares; None when there is none, or when a ``gate lifted`` line for it follows that line. Unlike
    ``gate_age()``, it never falls back: that last line dated on no day of the calendar gives None, whatever an
    earlier one says, and so does a Log that cannot be read. A Log line inside an HTML comment is none (``log_lines()``, v4.0)."""
    key, found = _gate_key(gate), None
    try:
        recs = log_lines(text)
    except Refused:  # a Log no reader can read (an entry canonical() refuses, two Logs): no day to count from
        return None
    for rec in recs:
        if rec["date"] is None or rec["kind"] not in ("gate-added", "gate-lifted") or _gate_key(rec["gate"]) != key:
            continue
        found = rec["date"] if rec["kind"] == "gate-added" else None
    try:
        return date.fromisoformat(found) if found else None
    except ValueError:  # the last line's date is no day (2026-02-30): none, never an earlier line's (SPEC *The Log*)
        return None


def utc_day(value: object, what: str) -> str:
    """A ledger date as ``YYYY-MM-DD`` (SPEC: every ledger date is the UTC date): a date, or a
    ``YYYY-MM-DD`` string, as given; an aware datetime turned into its UTC date. Refused: a naive
    datetime (its zone unknown), and anything else."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise Refused(f"{what} is a naive datetime — pass an aware one (it is turned into its UTC date) or a date")
        return value.astimezone(timezone.utc).date().isoformat()
    try:
        if not isinstance(value, date) and not (isinstance(value, str) and ISO_DAY_RE.fullmatch(value)):
            raise ValueError
        return (value if isinstance(value, date) else date.fromisoformat(value)).isoformat()
    except ValueError:
        raise Refused(f"{what} needs today's date as YYYY-MM-DD, not {value!r}") from None


def _log_text(words: str) -> str:
    """Lifted prose as a Log line's words: one that would read as a writer's line becomes ``note: …``."""
    return f"note: {words}" if words.startswith(LOG_PREFIXES + LOG_MOVED_PREFIXES) else words


def _log_insert(sections: list[tuple[str | None, str]], lines: list[tuple[str, str]], *,
                by_date: bool) -> list[tuple[str | None, str]]:
    """``sections`` with ``lines`` ([(date, words)]) in the Log, which is made at the end when there is
    none: appended (a writer's own line), or each among the lines by date, after any of an equal
    date (a lifted note). Refused when a section follows the Log."""
    sections = list(sections)
    at = _log_section(sections)
    if at is None:
        sections.append((LOG_LEAD, f"**{LOG_LEAD}**"))
        at = len(sections) - 1
    elif at != len(sections) - 1:
        raise Refused("a section follows the entry's Log, which is the body's last — move it above the Log, by hand")
    first, _, rest = sections[at][1].partition("\n")
    have = [ln for ln in rest.split("\n") if ln.strip()]
    for day, words in lines:
        new = f"- {day}: {words}"
        if not by_date:
            have.append(new)
            continue
        pos, last = len(have), None
        for i, ln in enumerate(have):
            m = LOG_LINE_RE.match(ln)
            last = m.group("date") if m else last
            if last is not None and last > day:
                pos = i
                break
        have.insert(pos, new)
    sections[at] = (sections[at][0], "\n".join([first, *have]))
    return sections


def _fallback_day(header: list[tuple[str, str]], sections: list[tuple[str | None, str]]) -> str | None:
    """The date an undated Status note takes: the ``**Resolved:**`` line's, else Added's (v3.0: a header
    ``Resolved``, a retired error, is not read)."""
    for text in [sections[i][1] for i in _keyed(sections, "resolved")]:
        m = ISO_DAY_RE.search(text)
        if m:
            return m.group(0)
    m = ISO_DAY_RE.search(_value(header, "added") or "")
    return m.group(0) if m else None


def _lift_status(header: list[tuple[str, str]], sections: list[tuple[str | None, str]]
                 ) -> tuple[list[tuple[str, str]], list[tuple[str | None, str]], bool]:
    """(header, sections, read): the Status's notes lifted into Log lines (SPEC *The Log*), or the
    two unchanged when there is nothing to lift; ``read`` is False when the Status is there and not
    one ``status_notes_to_log()`` reads (an unknown word, or text with no date to give it)."""
    status = _value(header, "status")
    if not status or not status.strip():
        return header, sections, True
    m = STATUS_HEAD_RE.match(status)
    if not m or m.group("word").lower() not in STATUS_WORDS:
        return header, sections, False
    head = status[:m.end()].rstrip()
    rest = status[m.end():]
    if not rest.strip():
        return header, sections, True
    tail, *was = rest.split(WAS_CUT)
    tail = tail.strip()
    if tail.startswith(":"):
        tail = tail[1:].strip()
    fallback = _fallback_day(header, sections)
    day = m.group("date") or fallback
    lines = []
    if tail:
        lines.append((day, _log_text(tail)))
    for w in was:
        w = w.strip()
        if w:
            inner = STATUS_HEAD_RE.match(w)
            lines.append(((inner and inner.group("date")) or fallback, f"was: {w}"))
    if any(d is None for d, _ in lines):
        return header, sections, False
    return _with(header, "Status", head), _log_insert(sections, lines, by_date=True), True


def status_notes_to_log(text: str) -> str:
    """One entry's text with its Status notes moved into its Log (SPEC *The Log*), in canonical form.
    The Status read is ``<Word>[.] [D] [by <id>] [[:] <tail>] [ — was: <Status>]…`` with a known word
    (``STATUS_WORDS``): the tail becomes one Log line, verbatim, dated by the Status's date, else the
    ``**Resolved:**`` line's, else Added's; each ``— was:`` segment one ``was: <Status>`` line, dated
    by its own date or the same. Lines go in among the Log's by date, after any of an equal date; a
    line that would begin with a writer's prefix is written ``note: <text>``. The Status is left as
    ``<Word>[.] [D] [by <id>]``. The word is not in bold and is followed by its end, ``:``, its date or
    ``by``, or by a ``.`` and then any of those or whitespace, so the words of ``Resolved. Shipped it`` are
    its tail; a date or ``by <id>`` there is followed by the end, whitespace or ``:``. A lowercase ``by``
    and whitespace straight after the word, its ``.`` or its date always begins a ``by <id>``, so with no
    id there (``Resolved. by hand``) the Status is prose. For prose, an unknown word, a
    Status with nothing after its head, or text with no date to give it: the text is returned as given, not
    reformatted. Refused for an entry ``canonical()`` refuses, and when
    there are notes to lift into a Log that is not the body's last section."""
    m, header, body = _entry_parts(canonical(text))
    sections = _entry_sections(body)
    new_header, new_sections, _ = _lift_status(header, sections)
    if new_header == header:
        return text
    return canonical(_render(m.group(1), m.group(3), new_header, "\n\n".join(t for _, t in new_sections)))


# ---------------------------------------------------------------------------------------------
# v2.7: the closed Status set (SPEC *The closed Status set*; v2.x's migrate, removed in v3.0)
# ---------------------------------------------------------------------------------------------

STAGE_WORDS = ("designed", "built", "partly", "live", "in")  # an open entry's retired stage words
STATUS_FORM_RE = re.compile(rf"(?P<word>Resolved|Superseded|Dropped) (?P<date>\d{{4}}-\d{{2}}-\d{{2}})"
                            rf"(?: by (?P<by>{LOG_ID}))?")
# What replaces a retired Status word, by the entry's place: status_problem()'s detail.
STATUS_REPLACES = {False: {**{w: "Open, the stage in Kind" for w in STAGE_WORDS},
                           **{w: "archive it, or Open" for w in ("done", "moved", "obe")}},
                   True: {"done": "Resolved", "built": "Resolved", "designed": "Resolved",
                          "moved": "Superseded or Dropped", "obe": "Dropped",
                          **{w: "Resolved, Superseded or Dropped" for w in ("partly", "live", "in")}}}
STATUS_FORMS = {False: "an open entry's Status is Open alone",
                True: "an archived entry's Status is Resolved D, Superseded D by <id> or Dropped D"}
STATUS_REMEDY = ("v3.0 reads no other form: on an open entry write Open with set, on an archived one by hand, then "
                 "ledger.py fmt TD-n")


def _status_in_set(value: str | None, archived: bool) -> bool:
    if not archived:
        return value == "Open"
    m = STATUS_FORM_RE.fullmatch(value or "")
    return bool(m and _real_day(m.group("date")) and (m.group("by") is not None) == (m.group("word") == "Superseded"))


def status_problem(text: str, *, archived: bool) -> str | None:
    """The problem of one entry's Status against the four forms (v2.7, SPEC *The closed Status set*), or None:
    ``Open`` in the ledger; ``Resolved D``, ``Superseded D by <id>`` or ``Dropped D`` in the archive, exactly as
    the writers write them. The Status is the one ``entries()`` reads, from the header block. The sentence names
    the form the entry's place takes and the value's first word, never the whole value. A CRLF line end is
    read as LF."""
    found = entries(text.replace("\r\n", "\n").replace("\r", "\n"))
    if not found:
        return None
    value = found[0]["fields"].get("status")
    if _status_in_set(value, archived):
        return None
    said = (value or "").strip()
    if not said:
        detail = "it has none"
    else:
        word, key = _status_word(said), first_word(said).replace("*", "")
        own = ("resolved", "superseded", "dropped") if archived else ("open",)
        if key in own:
            detail = f"this one is {word}, not in that form"
        elif key in STATUS_REPLACES[archived]:
            detail = f"this one is {word} (retired: {STATUS_REPLACES[archived][key]})"
        elif not archived and key in ("resolved", "superseded", "dropped"):
            detail = f"this one is {word} (archived: archive it, or Open)"
        else:
            detail = f"this one is {word}"
    return f"{STATUS_FORMS[archived]} — {detail} — {STATUS_REMEDY}"


def _filed_line(filed: Mapping, what: str = "filed") -> str:
    """``filed by <who>, session <s>[, while <id>]: "<words>"`` from {who, session, words, while}."""
    who, session, w = (str(filed.get(k) or "") for k in ("who", "session", "while"))
    for name, v in (("who", who), ("session", session)):
        if not re.fullmatch(LOG_TOKEN, v):
            raise Refused(f"{what}: {name} is a token with no spaces, commas, colons or quotes, not {v!r}")
    if w and not re.fullmatch(LOG_ID, w):
        raise Refused(f"{what}: while names an entry (TD-n or <repo>#TD-n), not {w!r}")
    words = _log_words("filed entry", _one_line(f"{what}'s words", filed.get("words")))
    return f"filed by {who}, session {session}{f', while {w}' if w else ''}: \"{words}\""


def _before_log(sections: list[tuple[str | None, str]]) -> int:
    """Where a section a writer adds goes: before the Log, else at the end."""
    at = _log_section(sections)
    return len(sections) if at is None else at


def _section_place(sections: list[tuple[str | None, str]]) -> int:
    """Where a section the body lacks goes (``edit``'s rule): after the first
    Why, else before the first Done when, Related or Log, else at the end."""
    why_at = _keyed(sections, "why")
    ends = sorted(_keyed(sections, "done when") + _keyed(sections, "related") + _keyed(sections, "log"))
    return why_at[0] + 1 if why_at else ends[0] if ends else len(sections)


def _status_to_log(header: list[tuple[str, str]], sections: list[tuple[str | None, str]], day: str
                   ) -> tuple[list[tuple[str, str]], list[tuple[str | None, str]]]:
    """Before archive or reopen replace the Status: its notes lifted into the Log; a Status that
    cannot be read that way copied whole into one ``was: <value>`` line, dated by the fallbacks
    (the Resolved line, Added), else ``day``."""
    header, sections, read = _lift_status(header, sections)
    status = _value(header, "status")
    if not read and status and status.strip():
        sections = _log_insert(sections, [(_fallback_day(header, sections) or day, f"was: {status.strip()}")],
                               by_date=True)
    return header, sections


def _without_resolved(sections: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """The body's sections but its ``**Resolved:**`` ones: what every archive path removes, after the Status's lift,
    which may date a line by one (v4.0, TD-270)."""
    return [s for i, s in enumerate(sections) if i not in _keyed(sections, "resolved")]


def _ask_ungated_refusal(tid: str, field: bool) -> str:
    """Why an Ask is not written on an entry whose Blocked by names no decision (v3.1): its two cures, the
    first as the ledger writes an Ask — ``--field 'Ask=…'`` where it is a header field, else ``--ask``."""
    one = "--field 'Ask=…'" if field else "--ask FILE"
    return (f"{tid} names no decision (<person>): an Ask is what a decision waits on — if it waits on a person, "
            f"write them together with set --blocked-by \"…, decision (<person>)\" {one}; if it waits on no one, "
            "remove the Ask with edit --section Ask --remove")


def edit_entry(text: str, action: str, *, today: date | str | None = None, fields: Mapping[str, str] | None = None,
               words: str | None = None, section: str | None = None, why: str | None = None,
               pr: int | None = None, pointer: str | None = None, as_is: bool = False,
               superseded_by: str | None = None, new: str | None = None, old: str | None = None,
               dropped: bool = False, title: str | None = None, remove: bool = False,
               same_entry: bool = False, declared_fields=None) -> str:
    """One entry's text after ``action`` (``ENTRY_ACTIONS``), in canonical form; raises Refused. The
    edits (SPEC *Ledger entries and their edits*; from v2.4 note, archive and reopen write the Log):

    - ``set`` (``fields``: {name: value}; an empty value removes the field); a Blocked by (v2.4) is
      written with its ids first, then its gates in the canonical order; from v2.5 each gate
      it adds that the entry did not carry is logged ``- <today>: gate added: <gate>`` in that order;
      from v2.8 ``title`` replaces the heading's title (``fields`` may then be empty), logged ``- <today>:
      retitled: was "<old title>"`` ahead of any gate added line, and a non-empty ``Title`` or ``Log`` field is
      refused; a title equal to the entry's, as read, changes nothing; from v3.1 a non-empty ``Ask`` field it adds
      or changes is refused when the Blocked by it leaves names no decision (``_names_decision()``);
    - ``note`` (``words``): the Status's notes lifted into the Log (``status_notes_to_log``), then
      ``- <today>: <words>`` appended to it; refused for words that begin with a Log writer's prefix;
    - ``edit`` (``section``, ``words``): that named section's paragraphs replaced by ``words``, its lead
      kept; a section the body lacks is added after the first Why, else before the first Done when,
      Related or Log, else at the end (from v3.3 a missing ``Context`` right after the first Ask, where the body
      has one); the Log itself is refused; from v2.8 adding a section named ``Title`` or
      a header name (``HEADER_NAMES``, or ``declared_fields``: the ledger's ``Fields:`` names) is refused, and
      ``remove`` (no ``words``) removes such a misplaced section — refused for any other, and for a header
      name the entry's header lacks (set it first); from v3.1 writing an ``Ask`` section, replacing or adding it,
      is refused while the entry's Blocked by names no decision (``_names_decision()``), and ``remove`` also
      takes the ``Ask`` section of such an entry (from v3.6 its ``Answers``, ``Lifts`` and ``Context`` too),
      refused while a decision holds;
    - ``archive`` (``why``; ``pr``, an int or None; ``pointer``; ``as_is``; or ``superseded_by``, ``TD-n`` or
      ``<repo>#TD-n``; or ``dropped``, v2.4: Status ``Dropped <today>`` and ``archived: Dropped — <why>``,
      the rest kept; on every path any earlier ``**Resolved:**`` section is removed (v4.0, TD-270: a reopened
      entry's, so only a Resolved entry holds one); ``archive_plan()`` says first which dependents each leaves,
      or refuses): the
      Status's notes lifted (one it cannot read copied whole into a ``was:`` line), then the archived
      form — Status ``Resolved <today>`` and Fix replaced by ``**Resolved:** <today> (PR #<pr>) —
      <pointer>`` (after the whole Fix with ``as_is``; before the Log when no section is named exactly
      Fix), and the Log line
      ``archived: Resolved — <why>``; or Status ``Superseded <today> by <id>`` and ``archived:
      Superseded — <why>``, with the rest kept but that section; refused (v3.0) for an entry holding a header
      ``Resolved``, a retired error;
    - ``reopen`` (``why``): the Status lifted as for archive, then ``Open``, and the Log line
      ``reopened — <why>``; a header ``Resolved`` is left where it is (v3.0: a retired error);
    - ``renumber`` (``new``): the heading's id; ``rename_ref`` (``old``, ``new``): that id rewritten in
      Blocked by, Part of and a Log ``filed by`` line's ``while``; a Blocked by that then names an id twice
      keeps its first copy (v2.4). With ``same_entry`` (v4.0: ``old`` and ``new`` are one entry's ids, as a
      renumber's are) also in the ``**Covers:**`` items, refused where the list would still read the old number;
      without it, a successor's rewire, ``**Covers:**`` stands.

    ``today`` is the caller's date, required by note, archive and reopen, and taken by set and edit (v2.5),
    which require it only to date a gate or a retitle: set's Blocked by adding a gate, set changing the title
    (v2.8, the Log line ``retitled: was "<old title>"``), or edit making a carried gate's Event section a new or
    changed ``host-log`` check, which appends ``gate added: event (<name>)`` (none is read here): a date,
    ``YYYY-MM-DD``, or an aware datetime, written as its UTC date; a naive datetime is refused. A writer
    that appends to the Log refuses one that is not the body's last section. Every edit is refused for an entry
    ``canonical()`` refuses, and unless the result reads back exactly the change meant — the id,
    title, fields (as ``entries()`` reads them) and sections — and nothing else. Validity (a
    vocabulary, a Blocked by item, a cycle) is ``check()``'s, which the caller runs on the result."""
    if action not in ENTRY_ACTIONS:
        raise Refused(f"unknown action {action}")
    given = {k for k, v in (("fields", fields), ("words", words), ("section", section), ("why", why),
                            ("pr", pr), ("pointer", pointer), ("as_is", as_is or None),
                            ("superseded_by", superseded_by), ("new", new), ("old", old),
                            ("dropped", dropped or None), ("title", title), ("remove", remove or None),
                            ("declared_fields", declared_fields),
                            ("same_entry", same_entry or None)) if v is not None}
    stray = sorted(given - _ENTRY_ARGS[action]) + (["today"] if today is not None and action not in _TODAY_ACTIONS else [])
    if stray:
        raise Refused(f"{action} takes no {', '.join(stray)}")
    day = utc_day(today, action) if action in _DATED_ACTIONS or today is not None else ""
    m, header, body = _entry_parts(canonical(text))
    tid, heading = m.group(1), m.group(3).strip()
    read = entries(canonical(text))[0]  # as the reader reads it: an HTML comment dropped
    title_read, was_written = read["title"], {field_key(n): v for n, v in header}
    sections = _entry_sections(body)
    body_changed = False

    if action == "set":
        if not fields and title is None:
            raise Refused("set needs the fields to set")
        was_header = list(header)
        fields = fields or {}
        keys = [field_key(str(n)) for n in fields]
        if len(set(keys)) != len(keys):
            raise Refused("set names one field twice")
        if title is not None:  # v2.8: the retitle, logged ahead of any gate added line
            said = str(title).strip()
            if not said or "\n" in said or "\r" in said or "<!--" in said:
                raise Refused("a title is one line, not empty, with no \\r and no HTML comment — the heading would not "
                              "read back as that title")
            was = COMMENT_RE.sub("", heading).strip()  # the heading line's title as read, never the next line's
            if said != was:
                if not day:
                    raise Refused("set retitles the entry, which the Log dates — pass today (v2.8)")
                sections = _log_insert(sections, [(day, f'retitled: was "{was}"')], by_date=False)
                body_changed = True
                heading = title_read = said
        for name, value in fields.items():
            name = str(name).strip()
            if not value or not str(value).strip():
                header = _with(header, name, None)
                continue
            value = _one_line(f"the {name} field", value)
            if field_key(name) in MISPLACED_FIELDS:  # v2.8: a removal (above) is the cure, never a value
                raise Refused(_misplaced_field_refusal(name))
            if field_key(name) == "blocked by":
                value = _written_blocked(value)
                # as read, comments dropped: a comment before a gate hides none (TD-384)
                had = {_gate_key(x) for x in gate_items(parse_gates(read["blocked_raw"], moved=True))}
                added = []
                for x in gate_items(parse_gates(value, moved=True)):  # a gate named twice is logged once, as first written
                    if _gate_key(x) not in had:
                        had.add(_gate_key(x))
                        added.append(x)
                if added and not day:
                    raise Refused(f"set adds {', '.join(added)}, which the Log dates — pass today (v2.5)")
                if added:
                    sections = _log_insert(sections, [(day, f"gate added: {x}") for x in added], by_date=False)
                    body_changed = True
            fm = FIELD_RE.match(f"**{name}:** {value}")
            if not fm or fm.group(1) != name or fm.group(2) != value:
                raise Refused(f"{name!r}: {value!r} would not read back as one field")
            header = _with(header, name, value)
        asked = [str(v).strip() for n, v in fields.items() if field_key(str(n).strip()) == "ask" and v and str(v).strip()]
        if asked and asked[0] != (_value(was_header, "ask") or "").strip() \
                and not _names_decision(_as_read(_value(header, "blocked by") or "")):  # v3.1: never an Ask alone
            raise Refused(f"{tid} names no decision (<person>): an Ask is what a decision waits on, so the gate "
                          "comes first — set it beside the gate: set --blocked-by \"…, decision (<person>)\" "
                          "--field 'Ask=…'")
    elif action == "note":
        said = _log_words("note", _one_line("a note", words))
        if said.startswith(LOG_PREFIXES):
            raise Refused(f"a note may not begin with a Log writer's prefix ({', '.join(repr(x.strip()) for x in LOG_PREFIXES)}) "
                          "— say it in other words")
        moved_prefix = next((x for x in LOG_MOVED_PREFIXES if said.startswith(x)), None)
        if moved_prefix:  # v4.0
            raise Refused(f"a note may not begin with {moved_prefix!r}, a Log writer's prefix — say it in other words")
        header, sections, _ = _lift_status(header, sections)
        sections = _log_insert(sections, [(day, said)], by_date=False)
        body_changed = True
    elif action == "edit":
        name = _one_line("the section's name", section).rstrip(":").strip()
        if not name:
            raise Refused("edit needs the section's name")
        key = _section_key(name)
        if key == "log":
            raise Refused("the Log is written by its writers (note, archive, reopen), never replaced by edit")
        declared = _declared_keys(declared_fields)
        if not remove and not str(words or "").strip():
            raise Refused(f"the section {name!r} needs its words")
        at = _keyed(sections, key)
        if len(at) > 1:
            raise Refused(f"the body has {len(at)} sections named {name!r} — edit it by hand")
        if remove:  # v2.8: a misplaced section removed, lead and paragraphs
            if words is not None:
                raise Refused("remove takes no words")
            if _misplaced_section(key, declared):
                if not at:
                    raise Refused(f"the body has no section named {name!r} to remove")
                if key != "title" and key not in {field_key(n) for n, _ in header}:
                    raise Refused(f"set {name} first: removing it would lose its only words")
            elif key in ("ask", "answers", "lifts", "context"):  # v3.1 the Ask, v3.6 the rest of its question
                if _names_decision(read["blocked_raw"]):  # v4.0 (TD-387): as read, here and below
                    raise Refused(f"{tid}'s Blocked by names a decision (or a retired item standing for one): its "
                                  + ("Ask is what the decision waits on (ask-missing would follow)" if key == "ask"
                                     else f"{name} belongs to the question the decision waits on")
                                  + " — lift or remove the decision first")
                if not at:
                    raise Refused(f"the body has no section named {name!r} to remove")
            else:
                raise Refused(f"{name} is not misplaced: only a section named Title or as a header field, or the "
                              "Ask, Answers, Lifts or Context of an entry with no decision, is removed")
            del sections[at[0]]
        else:
            said = "\n".join(ln.rstrip() if not ln.strip() else ln
                             for ln in str(words or "").replace("\r\n", "\n").split("\n")).strip("\n")
            if not at and _misplaced_section(key, declared):  # v2.8: a replace is allowed, an add is not
                raise Refused(_misplaced_refusal(name, key))
            if key == "ask" and not _names_decision(read["blocked_raw"]):  # v3.1: never an Ask alone
                raise Refused(_ask_ungated_refusal(tid, "ask" in declared))
            before = parse_event_section(sections[at[0]][1]) if at else None
            if at:
                sections[at[0]] = (sections[at[0]][0], f"**{sections[at[0]][0]}** {said}")
            else:
                asks = _keyed(sections, "ask") if key == "context" else []  # v3.3: the Ask's context follows it
                pos = asks[0] + 1 if asks else _section_place(sections)
                sections.insert(pos, (f"{name}:", f"**{name}:** {said}"))
            after = parse_event_section(sections[at[0] if at else pos][1])
            carried = parse_gates(read["blocked_raw"])["events"]
            if after["name"] in carried and not after["problem"] and after["check"]["type"] == "host-log" and (
                    before is None or before["problem"] or before["check"]["type"] != "host-log"
                    or _host_log_key(before["check"]) != _host_log_key(after["check"])):  # a changed question: a new wait
                gate = f"event ({after['name']})"
                if not day:
                    raise Refused(f"edit makes {gate}'s host-log check a new wait, which the Log dates — pass today (v2.5)")
                sections = _log_insert(sections, [(day, f"gate added: {gate}")], by_date=False)
        body_changed = True
    elif action == "archive":
        said = _log_words("archive", _one_line("the archive's why", why))
        if _value(header, "resolved") is not None:  # v3.0: a retired error, never written beside a body line
            raise Refused("it holds a Resolved header field, a retired error (v3.0) — move it with edit --section "
                          "Resolved, then remove it with set")
        if dropped:
            if pr is not None or pointer is not None or as_is or superseded_by is not None:
                raise Refused("a dropped entry keeps its Why and Fix, and nothing replaces it: no pr, pointer, "
                              "as_is or superseded_by")
            header, sections = _status_to_log(header, sections, day)  # its fallback day may be the Resolved line's
            sections = _without_resolved(sections)  # v4.0 (TD-270): a reopened entry's line, never kept
            header = _with(header, "Status", f"Dropped {day}")
            sections = _log_insert(sections, [(day, f"archived: Dropped — {said}")], by_date=False)
            body_changed = True
        elif superseded_by is not None:
            if pr is not None or pointer is not None or as_is:
                raise Refused("a superseded entry keeps its Why and Fix: no pr, pointer or as_is")
            if not _is_id(superseded_by, other_repo=True) or ("#" not in superseded_by and _num(superseded_by) == _num(tid)):
                raise Refused(f"superseded by another entry's TD-n or <repo>#TD-n, not {superseded_by!r}")
            header, sections = _status_to_log(header, sections, day)
            sections = _without_resolved(sections)  # v4.0 (TD-270), as for dropped
            header = _with(header, "Status", f"Superseded {day} by {superseded_by}")
            sections = _log_insert(sections, [(day, f"archived: Superseded — {said}")], by_date=False)
            body_changed = True
        else:
            if pr is not None and (isinstance(pr, bool) or not isinstance(pr, int) or pr < 1):
                raise Refused(f"a PR is the forge's number, not {pr!r}")
            ptr = _one_line("the pointer", pointer) if pointer is not None else ""
            if pr is None and PR_IN_TEXT_RE.search(ptr):
                raise Refused("with no PR, the pointer may not hold #<digits>: a reader would take it for the PR")
            line = f"**Resolved:** {day}{f' (PR #{pr})' if pr is not None else ''}{f' — {ptr}' if ptr else ''}"
            header, sections = _status_to_log(header, sections, day)
            header = _with(header, "Status", f"Resolved {day}")
            sections = _without_resolved(sections)
            fix = _keyed(sections, "fix")
            if len(fix) > 1:
                raise Refused(f"the body has {len(fix)} sections named Fix — archive it by hand")
            if not fix:
                sections.insert(_before_log(sections), ("Resolved:", line))
            elif as_is:
                sections.insert(fix[0] + 1, ("Resolved:", line))
            else:
                sections[fix[0]] = ("Resolved:", line)
            sections = _log_insert(sections, [(day, f"archived: Resolved — {said}")], by_date=False)
            body_changed = True
    elif action == "reopen":
        said = _log_words("reopen", _one_line("the reopen's why", why))
        header, sections = _status_to_log(header, sections, day)
        header = _with(header, "Status", "Open")
        sections = _log_insert(sections, [(day, f"reopened — {said}")], by_date=False)
        body_changed = True
    elif action == "renumber":
        if not _is_id(new):
            raise Refused(f"renumber needs the new TD-n, not {new!r}")
        if _num(new) == _num(tid):
            raise Refused(f"{tid} is numbered {_num(tid)} already — a renumber gives it another number")
        tid = new
    else:  # rename_ref
        for x in (old, new):
            if not _is_id(x, other_repo=True):
                raise Refused(f"rename_ref names entry ids (TD-n or <repo>#TD-n), not {x!r}")
        for key, name in (("blocked by", "Blocked by"), ("part of", "Part of")):
            v = _value(header, key)
            if v is None:
                continue
            said = _rename_outside_comments(v, old, new)
            if key == "blocked by":  # a dependent that already named the new id keeps one copy (v2.4)
                read_as = _as_read(said)
                if _one_copy(read_as) != read_as:
                    said = " ".join([_one_copy(read_as), *COMMENT_RE.findall(said)])
                if said != v:
                    _field_comments(name, v)  # refused for one not closed on its line
            header = [(n, said if field_key(n) == key else x) for n, x in header]
        if same_entry:  # v4.0 (TD-437): a part covered under the old id stays covered under the new
            for i, (lead, t) in enumerate(sections):
                if lead is not None and _section_key(lead) == "covers" and (got := _rename_covers(t, lead, old, new)) != t:
                    sections[i] = (lead, got)
                    body_changed = True
        at = _log_section(sections)
        if at is not None:  # the one Log token rewritten: a filed line's `while`, never other prose
            first, _, rest = sections[at][1].partition("\n")
            lines = []
            for ln in rest.split("\n"):
                rec = log_line(ln)
                if rec and rec["kind"] == "filed" and rec.get("while") and _rename(rec["while"], old, new) != rec["while"]:
                    ln = ln.replace(f", while {rec['while']}: ", f", while {_rename(rec['while'], old, new)}: ", 1)
                elif rec and rec["kind"] == "check-filed" and _rename(rec["entry"], old, new) != rec["entry"]:
                    ln = ln.removesuffix(rec["entry"]) + _rename(rec["entry"], old, new)
                lines.append(ln)
            if lines != rest.split("\n"):
                sections[at] = (sections[at][0], "\n".join([first, *lines]))
                body_changed = True

    if body_changed and any(re.search(r"\n[ \t]*\n", c.group(0)) for c in COMMENT_RE.finditer(body)):
        raise Refused("an HTML comment in the body spans paragraphs, so a section's edit could land inside "
                      "it — edit by hand")
    new_body = "\n\n".join(t for _, t in sections) if body_changed else body
    out = canonical(_render(tid, heading, header, new_body))
    if same_entry and ID_ITEM_RE.match(old) and _num(old) in _listed_parts(out):
        raise Refused(f"its **Covers:** would still list {old} — edit by hand")
    renamed = ("blocked by", "part of") if action == "rename_ref" else ()  # v4.0 (TD-377): their comments are kept
    want = (tid, title_read, _fields_as_read(header, was_written, renamed),
            [(_section_key(lead) if lead is not None else None, t) for lead, t in sections])
    e = entries(out)[0]
    got = (e["id"], e["title"], e["fields"],
           [(_section_key(lead) if lead is not None else None, t) for lead, t in _entry_sections(_entry_parts(out)[2])])
    if got != want:
        raise Refused(f"after the {action} the entry would not read back as meant, with the rest unchanged — "
                      "rephrase it, or edit by hand")
    return out


# ---------------------------------------------------------------------------------------------
# The next id (v2.4): the counter's reading, and the merge gate's judgement of each new id's take
# ---------------------------------------------------------------------------------------------

COUNTER_BRANCH = "cadence/ledger-ids"  # the counter: a branch on origin, never merged, holding one file
COUNTER_FILE = "LAST"  # the last id given, as a number
TAKE_SUBJECT_RE = re.compile(rf"^(?P<prefix>{PREFIX_SHAPE})-(?P<lo>\d{{1,9}})(?:\.\.(?P=prefix)-(?P<hi>\d{{1,9}}))? "
                             r"\[skip ci\]$")
TAKE_NONCE_RE = re.compile(r"[0-9a-f]{32}")
TAKE_RANGE_MAX = 100  # the widest range a take is read as giving; the writers take at most 10
TAKE_FIELDS = ("by", "branch", "host", "take")
UNHASHED_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[^\s@]+@[^\s@]+\.[^\s@]+",
                         re.IGNORECASE)  # a bare session id or an email address, which a take publishes


def _tid(n: int) -> str:
    """An id at the ledger's width: three digits, more past 999."""
    return f"TD-{n:03d}"


def ids_held(files: Mapping[str, str]) -> set[int]:
    """Every id the files of a ledger and its archive hold (v2.4, SPEC *The next id*), as numbers: each
    file's headings and table rows outside HTML comments, and each entry file's name (``TD-NNN.md``, its
    path's last part). ``files`` maps a path to its text, in either layout. Refused when a file declares a
    newer major of the format than this module reads: its ids cannot be judged."""
    out: set[int] = set()
    for path, text in files.items():
        text = text or ""
        if format_major(text) > FORMAT_MAJOR:
            raise Refused(f"{path} declares Ledgerboard: {format_major(text)}, newer than this module reads "
                          f"({FORMAT_MAJOR}) — its ids are not read")
        if format_major(text) == BOARD_MAJOR:
            raise Refused(f"{path} declares Ledgerboard: {BOARD_MAJOR}, a board's version that no ledger has — its "
                          "ids are not read")
        m = ENTRY_FILE_RE.match(str(path).replace("\\", "/").rsplit("/", 1)[-1])
        if m:
            out.add(int(m.group(1)))
        bare = COMMENT_RE.sub("", text)
        out |= heading_nums(bare) | {int(r.group(2)) for r in ROW_RE.finditer(bare)}
    return out


def next_id(last: str | None, ids: Iterable[int], floor: int | None = None) -> tuple[int, list[str]]:
    """(the next id's number, warnings) (v2.4): one above the highest of the counter's ``LAST`` (its text;
    absent or not a number is ignored, with a warning), ``ids`` (ids_held() of the default branch, and any
    the caller adds) and ``floor`` (a front end's own last-given id)."""
    warnings: list[str] = []
    raw = (last or "").strip()
    top = [*ids, floor or 0]
    if raw.isascii() and raw.isdigit() and len(raw) <= 18:  # a number a counter could reach, never a giant
        top.append(int(raw))
    else:
        warnings.append(f"the counter's {COUNTER_FILE} is {'not a number (' + raw[:20] + ')' if raw else 'absent'}"
                        " — ignored; the ledger, archive and floor decide")
    return max(top) + 1, warnings


def parse_take(subject: str, body: str) -> dict | None:
    """One counter commit read as a take (v2.4, SPEC *The next id*): ``{ids, by, branch, host, take}`` — the
    ids its subject gives (``TD-n [skip ci]`` or the range ``TD-a..TD-b [skip ci]``, in order) and its body's
    ``name: value`` fields, those it has. None for a commit that is not a take's: another subject, a range that
    runs backwards or is wider than ``TAKE_RANGE_MAX``."""
    m = TAKE_SUBJECT_RE.match((subject or "").strip())
    if not m:
        return None
    lo, hi = int(m.group("lo")), int(m.group("hi") or m.group("lo"))
    if lo < 1 or hi < lo or hi - lo + 1 > TAKE_RANGE_MAX:
        return None
    out: dict = {"ids": list(range(lo, hi + 1))}
    if m.group("prefix") != TD_PREFIX:
        out["prefix"] = m.group("prefix")  # v4.0: a take with none is `TD`'s
    for ln in (body or "").splitlines():
        k, sep, v = ln.partition(":")
        if sep and k.strip() in TAKE_FIELDS and k.strip() not in out:  # names as written; the first wins
            if k.strip() != "take" or TAKE_NONCE_RE.fullmatch(v.strip()):  # a nonce is 32 lower-case hex, or none
                out[k.strip()] = v.strip()
    return out


def _take_named(t: Mapping) -> str:
    """A take as a failure names it: its by, date and short sha, never its nonce."""
    return f"{t.get('by') or 'unknown'} on {str(t.get('date') or '?')[:10]} ({str(t.get('sha') or '?')[:7]})"


def judge_takes(new_ids: Iterable[int], takes: Iterable[Mapping], entries: Iterable[str], branch: str | None,
                default: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The merge gate's judgement of each new id against the counter's takes (v2.4, SPEC *The next id*):
    (fails, warns), each a list of (kind, text). ``takes`` are every take the counter holds, each a record
    of ``ids``, ``sha``, ``date``, ``by``, ``branch``, ``host`` and ``take`` (parse_take()'s, with the commit's
    sha and date); ``entries`` the ledger and archive texts holding the new entries; ``branch`` the one they
    are for and ``default`` the default branch. With no takes, nothing is judged.

    - ``id-untaken`` (fail): an id no take gave, at or above the counter's first; ``id-before-counter``
      (warn): one below it.
    - An id's ``Id take`` is judged alone wherever it is present: the nonce of any take that gave it passes
      (a range's for each of its ids; either take of an id given twice); ``id-take`` (fail): a nonce of
      another id's take (naming both ids) or of no take. A missing one is ``id-no-take`` (fail), whatever
      else the entry says (v3.0: a ``Taken by`` is no take).
    - An id whose entry is in none of ``entries`` is not judged past ``id-untaken``.
    - ``id-branch`` (warn): the take names a branch that is neither ``default`` nor ``branch``;
      ``id-by-unhashed`` (warn): its ``by`` is a bare session id or an email address.
    A failure names a take by its by, date and short sha, never its nonce."""
    takes = [t for t in takes if t.get("ids")]
    fails: list[tuple[str, str]] = []
    warns: list[tuple[str, str]] = []
    if not takes:
        return fails, warns
    gave: dict[int, list[Mapping]] = {}
    by_nonce: dict[str, list[Mapping]] = {}
    for t in takes:
        for n in t["ids"]:
            gave.setdefault(int(n), []).append(t)
        if t.get("take"):
            by_nonce.setdefault(str(t["take"]).strip(), []).append(t)
    first = min(gave)
    new = sorted({int(n) for n in new_ids})
    texts = [t or "" for t in entries]
    fields: dict[int, dict] = {}
    spelled: dict[int, str] = {}
    for t in texts:
        for e in _entries(t):
            fields.setdefault(_num(e["id"]), e["fields"])
            spelled.setdefault(_num(e["id"]), e["id"])
    current = next((p[0] for p in map(prefixes, texts) if p[0] != TD_PREFIX), TD_PREFIX)

    def named(n: int) -> str:
        """``n``'s id with its entry's prefix, else its take's, else the current one (v4.0)."""
        taken = gave[n][0].get("prefix", TD_PREFIX) if n in gave else current
        return f"{_prefix_of(spelled[n]) if n in spelled else taken}-{n:03d}"

    nobody = [n for n in new if n not in gave and n >= first]
    before = [n for n in new if n not in gave and n < first]
    if nobody:
        fails.append(("id-untaken", f"{', '.join(map(named, nobody))} handed out by nobody: the counter gave no such "
                      "id — take ids from the counter, and an id its fallback printed with its claim"))
    if before:
        warns.append(("id-before-counter", f"{', '.join(map(named, before))} below the counter's first take "
                      f"({named(first)}): older than the counter, not judged against it"))
    respelled = []  # v4.0: a new entry is spelled as its take is, one with no take with the current prefix
    for n in (n for n in new if n in spelled):
        taken = {t.get("prefix", TD_PREFIX) for t in gave.get(n, ())}
        if _prefix_of(spelled[n]) not in (taken or {current}):
            how = f"its take is {' or '.join(sorted(taken))}-{n:03d}" if taken else \
                f"it has no take, and the current prefix is {current}"
            respelled.append(f"{spelled[n]} is spelled otherwise: {how}")
    if respelled:
        fails.append(("id-spelling", "; ".join(respelled)))
    wrong, missing, elsewhere, unhashed = [], [], [], []
    for n in (n for n in new if n in gave and n in fields):  # an id with no entry given is not judged
        mine = gave[n]
        f = fields.get(n, {})
        nonce = (f.get("id take") or "").strip()
        used = mine
        if nonce:
            hit = [t for t in mine if str(t.get("take") or "").strip() == nonce]
            if hit:
                used = hit
            else:
                other = by_nonce.get(nonce, [])
                if other:
                    ids = sorted({int(x) for t in other for x in t["ids"]})
                    wrong.append(f"{named(n)}'s Id take is the take of {', '.join(map(named, ids))} "
                                 f"({_take_named(other[0])}), not one of {named(n)}'s ({'; '.join(map(_take_named, mine))})")
                else:
                    wrong.append(f"{named(n)}'s Id take names no take the counter holds — {named(n)} was handed out "
                                 f"by {'; '.join(map(_take_named, mine))}")
        else:
            missing.append(f"{named(n)} (handed out by {'; '.join(map(_take_named, mine))})")
        if any((t.get("branch") or "").strip() and (t.get("branch") or "").strip() not in (default, branch or "")
               for t in used):
            elsewhere.append(f"{named(n)} ({', '.join(dict.fromkeys(str(t.get('branch')).strip() for t in used))})")
        if any(UNHASHED_RE.search(str(t.get("by") or "")) for t in used):
            unhashed.append(named(n))
    if wrong:
        fails.append(("id-take", "; ".join(wrong) + " — write the Id take of the take that gave this id"))
    if missing:
        fails.append(("id-no-take", f"no **Id take:** on {', '.join(missing)} — write its take's nonce in the header"))
    if elsewhere:
        warns.append(("id-branch", f"taken for another branch: {', '.join(elsewhere)}"))
    if unhashed:
        warns.append(("id-by-unhashed", f"{', '.join(unhashed)} taken by a bare session id or an email address, "
                      "which the counter publishes — take ids with a hashed by"))
    return fails, warns


# ---------------------------------------------------------------------------------------------
# Lifting a gate (v2.4): one text edit every route writes, and the decide lift that composes it
# ---------------------------------------------------------------------------------------------

ARCHIVED_WORDS = ("resolved", "superseded", "dropped", "done", "moved", "obe")  # a Status only an archived entry has
LIFT_SUFFIX_RE = re.compile(rf"board (?P<repo>{REPO})|no board item|shared board item left open")
EVIDENCE_PR_RE = re.compile(rf"(?P<repo>{REPO})#(?P<n>[0-9]{{1,18}})")
EVIDENCE_AT_RE = re.compile(rf"(?P<repo>{REPO})@(?P<sha>[0-9a-f]{{7,40}})")
LOG_TOKEN_RE = re.compile(LOG_TOKEN)
# The commit subject of a ledger lift (v3.3, SPEC *Edits*): `<tool>: lift decision (<p>) on TD-n (session <name>)`,
# matched whole; the id's digits ASCII and at most 18, the reader's cap.
LIFT_SUBJECT_RE = re.compile(rf"(?P<tool>{LOG_TOKEN}): lift (?P<gate>decision \({PERSON}\)) on "
                             rf"(?P<id>[A-Z]{{2,6}}-[0-9]{{1,18}}) \(session (?P<session>{LOG_TOKEN})\)")
LIFT_TID_RE = re.compile(rf"{PREFIX_SHAPE}-[0-9]{{1,18}}")
# The commit subject of a gate sweep's lifts (v4.0, SPEC *Edits*), matched whole. subject_kind() does not name it,
# as it does not name a question's: only sweep_lifts_verdict() passes one.
SWEEP_SUBJECT_RE = re.compile(r"ledger: gate sweep (?P<day>[0-9]{4}-[0-9]{2}-[0-9]{2}) — "
                              r"(?:1 gate|(?P<n>[2-9]|[1-9][0-9]{1,8}) gates) lifted")
# The commit subject of a tool's question (v3.6, SPEC *Edits*): `<tool>: ask <p> on TD-n (session <name>)`, matched
# whole. subject_kind() does not name it, so a consumer that passes a named kind does not pass this one.
ASK_SUBJECT_RE = re.compile(rf"(?P<tool>{LOG_TOKEN}): ask (?P<person>{PERSON}) on "
                            rf"(?P<id>[A-Z]{{2,6}}-[0-9]{{1,18}}) \(session (?P<session>{LOG_TOKEN})\)")
# The commit subject of a person's write (v4.0, person_subject()), matched whole; subject_kind() does not name it.
PERSON_SUBJECT_RE = re.compile(rf"(?P<tool>{LOG_TOKEN}): person (?P<action>answer|ask|step|new|left-answer|"
                               rf"done|design|archive|number|check-build|notes) (?P<args>[^ ()]+(?: [^ ()]+)*) "
                               rf"\(session (?P<session>{LOG_TOKEN})\)")
ASK_NOTE = "asked by the stage record: "  # the Log note ask_gate() ends on, before its nonce
ASK_NOTE_LINE_RE = re.compile(rf"- (?P<day>[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}): {ASK_NOTE}(?P<nonce>\S+)")


def _host_log_evidence_ok(ev: str, source: str) -> bool:
    """A ``host-log`` lift's evidence (v2.5): a token of ``[A-Za-z0-9_.@/-]+``, the check's own source then ``/``
    and an id holding no empty, ``.`` or ``..`` segment, or ``@`` and ``YYYYMMDDTHHMMSSZ`` (its shape, not the calendar)."""
    if not LOG_TOKEN_RE.fullmatch(ev):
        return False
    if ev.startswith(f"{source}@"):
        return bool(HOST_LOG_AT_RE.fullmatch(ev[len(source) + 1:]))
    return ev.startswith(f"{source}/") and all(x not in ("", ".", "..") for x in ev[len(source) + 1:].split("/"))


def _one_gate(gate: object) -> str:
    """``gate`` as the writers write it — ``decision (<person>)``, ``until YYYY-MM-DD`` or ``event (<name>)`` —
    or Refused."""
    g = parse_gates(gate if isinstance(gate, str) else "")
    items = gate_items(g)
    if len(items) != 1 or g["ids"] or g["bad"] or g["retired"]:
        raise Refused(f"a gate is decision (<person>), until YYYY-MM-DD or event (<name>), one of them, not {gate!r}")
    return items[0]


def _blocked_items(raw: str | None) -> list[str]:
    """One Blocked by value's items as written, in order, split at commas as ``parse_gates()`` splits it."""
    out, rest = [], (raw or "").strip(" \t\r")
    while rest:
        m = GATE_ITEM_SEP_RE.search(rest)
        item, after = (rest[: m.start()], rest[m.end():]) if m else (rest, "")
        if item:
            out.append(item)
        rest = after
    return out


def _item_gate_key(item: str) -> str | None:
    """The canonical key of one Blocked by item that is a readable gate, else None."""
    g = parse_gates(item)
    items = gate_items(g)
    return _gate_key(items[0]) if len(items) == 1 else None


def _carried(text: str | None, gate: str, moved: bool = False) -> str | None:
    """The gate as the open entry ``text``'s Blocked by writes it (its person's spelling), or None when the
    entry is missing, archived or does not carry it. With ``moved`` (v4.0) a ``step`` is read too."""
    if not text or not entries(text):
        return None
    e = entries(text)[0]
    if first_word(e["fields"].get("status")) in ARCHIVED_WORDS:
        return None
    key = _gate_key(gate)
    return next((x for x in gate_items(parse_gates(e["blocked_raw"], moved)) if _gate_key(x) == key), None)


def _logged(text: str, what: str, value: str | None, lines: list[str], day: str) -> str:
    """The entry with its Blocked by set to ``value`` (None or "" removes it; its comments are kept, after the
    items) and ``lines`` appended to its Log, all dated ``day``; refused unless it reads back as exactly that. A
    ``value`` equal to the Blocked by as read leaves the field as written."""
    m, header, body = _entry_parts(canonical(text))
    tid, title = m.group(1), m.group(3).strip()
    read = entries(canonical(text))[0]
    title_read, was_written = read["title"], {field_key(n): v for n, v in header}
    if value != read["blocked_raw"]:  # v4.0 (TD-377): a line that only logs leaves the field as written
        comments = _field_comments("Blocked by", was_written.get("blocked by"))
        header = _with(header, "Blocked by", " ".join(x for x in (value, *comments) if x) or None)
    sections = _log_insert(_entry_sections(body), [(day, w) for w in lines], by_date=False)
    if any(re.search(r"\n[ \t]*\n", c.group(0)) for c in COMMENT_RE.finditer(body)):
        raise Refused("an HTML comment in the body spans paragraphs, so the Log line could land inside it — edit by hand")
    for w in lines:
        _log_words(what, w)
    out = canonical(_render(tid, title, header, "\n\n".join(t for _, t in sections)))
    want = (tid, title_read, _fields_as_read(header, was_written, ("blocked by",)),
            [(_section_key(lead) if lead is not None else None, t) for lead, t in sections])
    e = entries(out)[0]
    got = (e["id"], e["title"], e["fields"],
           [(_section_key(lead) if lead is not None else None, t) for lead, t in _entry_sections(_entry_parts(out)[2])])
    tail = log_lines(out)[-len(lines):] if lines else []
    odd = ("malformed",) if what == "mark" else ("note", "malformed")  # a stage's mark is a note (v4.2)
    # words holding a whole comment are refused above (_log_words()); no other input is known to reach the Log's two
    # tests, which `got`'s own Log section covers
    if got != want or [r["text"] for r in tail] != lines or any(r["kind"] in odd for r in tail):
        raise Refused(f"after the {what} the entry would not read back as meant — edit by hand")
    return out


def _keep_blocked_comments(text: str, before: str) -> str:
    """The entry ``text`` with the HTML comments of ``before``'s Blocked by that its own does not hold, after its
    Blocked by's items, alone where it has none (v4.0, TD-385, SPEC *Lifting a gate*): what a writer calls when it writes a new value over
    a Blocked by that a lift or a reassign rewrote."""
    comments = _field_comments("Blocked by", {field_key(n): v for n, v in _entry_parts(canonical(before))[1]}
                               .get("blocked by"))
    if not comments:
        return text
    m, header, body = _entry_parts(canonical(text))
    value = {field_key(n): v for n, v in header}.get("blocked by")
    held = COMMENT_RE.findall(value or "")  # a value the caller repeated a comment in already says it
    for c in held:
        if c in comments:
            comments.remove(c)
    if not comments:
        return text
    header = _with(header, "Blocked by", " ".join(x for x in (value, *comments) if x))
    return canonical(_render(m.group(1), m.group(3).strip(), header, body))


def _without(text: str, gate: str) -> tuple[str, str | None]:
    """(the gate as the entry writes it, its Blocked by without that gate), or Refused when it does not carry
    it; the other items keep their order and spelling (canonical when every one is readable)."""
    e = entries(text)[0]
    key = _gate_key(gate)
    items = _blocked_items(e["blocked_raw"])
    at = next((i for i, x in enumerate(items) if _item_gate_key(x) == key), None)
    if at is None:
        raise Refused(f"{e['id']} does not carry {gate}")
    written = gate_items(parse_gates(items[at]))[0]
    rest = items[:at] + items[at + 1:]
    value = ", ".join(rest)
    g = parse_gates(value)
    return written, (", ".join(g["ids"] + gate_items(g)) if not (g["bad"] or g["retired"]) else value)


def lift_gate(text: str, gate: str, by: str, *, answer: str | None = None, evidence: str | None = None,
              suffix: str | None = None, override: str | None = None, today: date | str,
              people: list[str] | None = None, answered_by: str | None = None, delegate: str | None = None,
              scope: str | None = None) -> str:
    """One open entry's text with ``gate`` removed from its Blocked by and the matching `gate lifted` Log line
    appended (v2.4, SPEC *Lifting a gate*): the one text edit every route writes — the person's ``set by=``,
    a host's event and ``until`` lifts, the cross-repo decision lift — and that decide_lift() composes. The
    inputs match one shape exactly, and anything else is refused:

    - ``decision (<p>)``: ``answer`` (never a waiting-only one), and ``suffix`` at most one of ``board <repo>``,
      ``no board item``, ``shared board item left open``; ``by`` is the gate's person, unless ``people`` (the
      board's `People:`) and ``answered_by`` ``any`` are passed, when it is anyone listed. Or ``override``
      (its why, required), when ``by`` may be any person: ``override: <why>``;
    - ``event (<name>)`` lifted by a person: ``answer``, with ``by`` on ``people``, which is then required;
    - ``event (<name>)`` lifted by a host: ``evidence``, ``<repo>#<n>`` for a ``pr-merged`` check,
      ``<repo>@<sha>`` for ``file-contains`` and ``ref-includes``, of the check's own repo (and PR), or (v2.5)
      for ``host-log`` the check's own source then ``/`` and the record's id (no empty, ``.`` or ``..``
      segment) or ``@`` and its UTC time as ``YYYYMMDDTHHMMSSZ``; the check type read from the entry's Event
      section; ``by`` is the host's token;
    - ``until D``: none of them; ``today`` (the UTC date) must have reached D.

    An emptied Blocked by is removed, unless it holds an HTML comment (v4.0): then it stays, holding the comment
    alone. The Log line carries the gate as the entry wrote it and ``by`` as given.
    ``delegate`` and ``scope`` (v3.4), both or neither, only write a person's answer line in the delegated form,
    `by <delegate> for <by> (<scope>)`; every comparison is of ``by``, the person. They are refused on the
    override, check and date shapes, with the `board <repo>` suffix, and for a delegate that is no name or is
    ``by``, or a scope that is no name."""
    day = utc_day(today, "lift_gate()'s today")
    gate = _one_gate(gate)
    if not entries(text):
        raise Refused("lift_gate takes one entry's text")
    if first_word(entries(text)[0]["fields"].get("status")) in ARCHIVED_WORDS:
        raise Refused(f"{entries(text)[0]['id']} is archived — a gate is lifted only on an open entry")
    given = [k for k, v in (("answer", answer), ("evidence", evidence), ("suffix", suffix), ("override", override))
             if v is not None]
    by = " ".join(str(by or "").split())
    if delegate is not None and (override is not None or evidence is not None or gate.startswith("until")):
        raise Refused("only an answer is delegated: an override, a check's lift and a date's take no delegate")
    if delegate is not None and suffix is not None and " ".join(str(suffix).split()).removeprefix("; ").startswith("board "):
        raise Refused("a delegate answers no gate on another repo's entry (rule 4): no board <repo> suffix")
    who = _delegated_by(by, delegate, scope)

    def only(*allowed: str) -> None:
        stray = [k for k in given if k not in allowed]
        if stray:
            raise Refused(f"lifting {gate} takes no {', '.join(stray)}")

    def label() -> str:
        said = _one_line("the answer", answer)  # refused when it has no words
        if waiting_only(said):
            raise Refused(f"{said!r} only keeps the gate waiting — it never lifts")
        return said
    on = {x.lower() for x in people or []}
    if answered_by is not None and answered_by.lower() not in ANSWERED_BY:
        raise Refused(f"Answered by is owner or any, not {answered_by!r}")
    if gate.startswith("decision"):
        person = gate[len("decision ("):-1]
        if not is_person(by):
            raise Refused(f"who lifts, {by!r}, is not a person's name")
        if override is not None:
            only("override")
            why = _one_line("the override's why", override)  # refused when it has no words
            written, value = _without(text, gate)
            return _logged(text, "lift", value, [f"gate lifted: {written} — by {by}; override: {why}"], day)
        only("answer", "suffix")
        said = label()
        tail = ""
        if suffix is not None:
            s = " ".join(str(suffix).split()).removeprefix("; ")
            if not LIFT_SUFFIX_RE.fullmatch(s):
                raise Refused(f"a suffix is board <repo>, no board item or shared board item left open, not {suffix!r}")
            tail = f"; {s}"
        if people is not None and (answered_by or "").lower() == "any":
            if by.lower() not in on:
                raise Refused(f"{by} is not on the board's People: ({', '.join(people)}) — only a listed person answers")
        elif by.lower() != person.lower():
            raise Refused(f"only {person} lifts {gate}, not {by} (the set route's, or a board without Answered by: any)")
        written, value = _without(text, gate)
        return _logged(text, "lift", value, [f"gate lifted: {written} — by {who}; answer \"{said}\"{tail}"], day)
    if override is not None:
        raise Refused(f"an override lifts a decision, not {gate}")
    if gate.startswith("until"):
        only()
        if not LOG_TOKEN_RE.fullmatch(by):
            raise Refused(f"who lifts, {by!r}, is a token of [A-Za-z0-9_.@/-]")
        if day < gate[len("until "):]:
            raise Refused(f"{gate} is not reached on {day}")
        written, value = _without(text, gate)
        return _logged(text, "lift", value, [f"gate lifted: {written} — by {by}; date reached"], day)
    name = gate[len("event ("):-1]
    if evidence is not None:
        only("evidence")
        if not LOG_TOKEN_RE.fullmatch(by):
            raise Refused(f"the host, {by!r}, is a token of [A-Za-z0-9_.@/-]")
        secs = [s for s in event_sections(text) if s["name"] == name]
        chk = secs[0]["check"] if len(secs) == 1 and not secs[0]["problem"] else None
        if chk is None:
            raise Refused(f"the entry has no readable **Event ({name}):** section to say which check passed")
        ev = " ".join(str(evidence).split())
        if chk["type"] == "host-log":
            if not _host_log_evidence_ok(ev, chk["source"]):
                raise Refused(f"a host-log check's evidence is {chk['source']}/<record id> or "
                              f"{chk['source']}@<YYYYMMDDTHHMMSSZ>, of its own source, not {evidence!r}")
            written, value = _without(text, gate)
            return _logged(text, "lift", value, [f"gate lifted: {written} — by {by}; host-log passed; {ev}"], day)
        m = (EVIDENCE_PR_RE if chk["type"] == "pr-merged" else EVIDENCE_AT_RE).fullmatch(ev)
        want = "<repo>#<n>, the merged PR" if chk["type"] == "pr-merged" else "<repo>@<sha>, where it was read"
        if not m or m.group("repo").lower() != chk["repo"].lower() \
                or (chk["type"] == "pr-merged" and int(m.group("n")) != chk["n"]):
            raise Refused(f"a {chk['type']} check's evidence is {want} of its own check, not {evidence!r}")
        written, value = _without(text, gate)
        return _logged(text, "lift", value, [f"gate lifted: {written} — by {by}; {chk['type']} passed; {ev}"], day)
    only("answer")
    said = label()
    if people is None:
        raise Refused(f"lifting {gate} by a person's answer needs the board's People:, who may answer it")
    if not is_person(by) or by.lower() not in on:
        raise Refused(f"{by} is not on the board's People: ({', '.join(people)}) — only a listed person answers")
    written, value = _without(text, gate)
    return _logged(text, "lift", value, [f"gate lifted: {written} — by {who}; answer \"{said}\""], day)


def _ask_note(nonce: str) -> str:
    """The Log note ``asked by the stage record: <nonce>``; refused for a nonce that is empty, holds Unicode
    whitespace or does not encode as UTF-8."""
    if not isinstance(nonce, str) or not re.fullmatch(r"\S+", nonce):
        raise Refused(f"a question's nonce is one or more characters with no whitespace, not {nonce!r}")
    try:
        nonce.encode("utf-8")
    except UnicodeEncodeError:
        raise Refused(f"a question's nonce encodes as UTF-8, and {nonce!r} does not") from None
    return ASK_NOTE + nonce


def ask_gate(text: str, person: str, ask: str, context: str, answers: list[str], lifts: list[str], nonce: str,
             today: date | str, declared_fields=()) -> str:
    """One open entry's text after a tool asks ``person`` about it (v3.6, SPEC *Ledger entries and their edits*):
    ``decision (<person>)`` added to its Blocked by with every earlier item kept, its Ask, Context, Lifts and Answers
    written in that order (replacing earlier ones, ``answers`` and ``lifts`` joined with `` | ``), and the Log note
    ``asked by the stage record: <nonce>``. The Blocked by keeps its HTML comments, after its items (v4.0, TD-383),
    as the lift does; the rest is written through edit_entry(). ``declared_fields`` are the ledger's
    ``Fields:`` names. Every refusal is ``Refused``: an archived entry; an argument of the wrong type; a Blocked by
    holding any decision (a readable one, a retired item, or an unreadable item opening with the word ``decision``);
    a text already holding the note; an Ask in the header or declared; a person that is no name or a retired role;
    a nonce that is empty, holds Unicode whitespace or does not encode as UTF-8, or that the note writer refuses;
    and a text that is not one entry."""
    def strings(value: object) -> bool:
        return isinstance(value, list) and all(isinstance(x, str) for x in value)
    if not isinstance(text, str):
        raise Refused("ask_gate takes one entry's text")
    if not isinstance(ask, str) or not isinstance(context, str):
        raise Refused("a question's Ask and Context are strings")
    if not strings(answers) or not strings(lifts):
        raise Refused("a question's answers and lifts are lists of strings")
    if not isinstance(declared_fields, (tuple, list, set, dict)) or not all(isinstance(x, str) for x in declared_fields):
        raise Refused("declared_fields is a tuple, list, set or dict of strings")
    if not is_person(person) or person.lower() in RETIRED_ROLES:
        raise Refused(f"who is asked is a person's name and no retired role, not {person!r}")
    note = _ask_note(nonce)
    day = utc_day(today, "ask_gate()'s today")
    found = entries(text)
    if len(found) != 1:
        raise Refused("ask_gate takes one entry's text")
    e = found[0]
    if first_word(e["fields"].get("status")) in ARCHIVED_WORDS:
        raise Refused(f"{e['id']} is archived — a question is asked only about an open entry")
    g = parse_gates(e["blocked_raw"])
    if g["decisions"] or g["retired"] or any(re.match(r"decision\b", x, re.IGNORECASE) for x in g["bad"]):
        raise Refused(f"{e['id']}'s Blocked by already holds a decision: {e['blocked_raw']}")
    if note in text:
        raise Refused(f"{e['id']} already holds {note!r}")
    if "ask" in e["fields"] or "ask" in _declared_keys(declared_fields):
        raise Refused(f"{e['id']}'s Ask is a header field here, so a question's Ask section is not written")
    names = tuple(declared_fields)
    raw = (e["blocked_raw"] or "").strip()
    gate = f"decision ({person})"
    value = _written_blocked(f"{raw}, {gate}" if raw else gate)
    out = _logged(text, "ask", value, [f"gate added: {gate}"], day)  # keeps the field's comments, where set drops them
    for name, words in (("Ask", ask), ("Context", context), ("Lifts", " | ".join(lifts)), ("Answers", " | ".join(answers))):
        out = edit_entry(out, "edit", section=name, words=words, today=day, declared_fields=names)
    return edit_entry(out, "note", words=note, today=day)


def _delegated_by(by: str, delegate: str | None, scope: str | None) -> str:
    """The Log line's `by` group (v3.4): ``by``, or `<delegate> for <by> (<scope>)` for a delegated answer;
    refused for one of the pair without the other, a delegate or scope that is no name, or a delegate that is
    ``by``."""
    if delegate is None and scope is None:
        return by
    if delegate is None or scope is None:
        raise Refused("a delegated answer takes both delegate and scope, or neither")
    delegate, scope = " ".join(str(delegate).split()), " ".join(str(scope).split())
    if not is_person(delegate):
        raise Refused(f"a delegate, {delegate!r}, is not a person's name")
    if not is_person(scope):
        raise Refused(f"a scope, {scope!r}, is one name")
    if delegate.lower() == by.lower():
        raise Refused(f"a delegate answers for another: {delegate} is the person answering")
    return f"{delegate} for {by} ({scope})"


def reassign_gate(text: str, frm: str, to: str, *, by: str, why: str, today: date | str) -> str:
    """One open entry's text with ``decision (<frm>)`` replaced by ``decision (<to>)`` and the Log line
    ``gate reassigned: decision (<frm>) → decision (<to>) — by <by>; <why>`` (v2.4, SPEC *Lifting a gate*: the
    ``set`` route's reassign, which resets the gate's age). Refused: ``to`` the same person (in any case), an
    entry that does not carry ``frm``'s decision or already carries ``to``'s, and an empty why. Whether ``to``
    has a board is the consumer's to check."""
    day = utc_day(today, "reassign_gate()'s today")
    a, b, by = (" ".join(str(x or "").split()) for x in (frm, to, by))
    for who in (a, b, by):
        if not is_person(who):
            raise Refused(f"{who!r} is not a person's name")
    if a.lower() == b.lower():
        raise Refused(f"a reassign names another person: decision ({a}) is already {b}'s")
    said = _one_line("the reassign's why", why)  # refused when it has no words
    if not entries(text) or _carried(text, f"decision ({a})") is None:
        raise Refused(f"the entry does not carry decision ({a}) on an open entry")
    if _carried(text, f"decision ({b})") is not None:
        raise Refused(f"the entry already waits on decision ({b}) — lift decision ({a}) instead")
    written, value = _without(text, f"decision ({a})")
    value = _written_blocked(", ".join(x for x in (value, f"decision ({b})") if x))
    return _logged(text, "reassign", value, [f"gate reassigned: {written} → decision ({b}) — by {by}; {said}"], day)


def reassigns(text: str, gate: str) -> int:
    """How many times the gate ``gate`` (as the entry carries it) was reassigned to reach it: the run of
    ``gate reassigned`` Log lines leading to it, newest first, ending at a ``gate added`` or ``gate lifted`` of the
    gate it has reached (v2.4; check() notes one past two)."""
    n, cur = 0, _gate_key(gate)
    for rec in reversed(log_lines(text)):
        if rec["kind"] == "gate-reassigned" and _gate_key(rec["to"]) == cur:
            n, cur = n + 1, _gate_key(rec["gate"])
        elif rec["kind"] in ("gate-added", "gate-lifted") and _gate_key(rec["gate"]) == cur:
            break  # the gate was added afresh (or lifted, before it): the run ends there
    return n


def _unlisted(tid: str) -> str | None:
    """Why a `Parts:` id names nothing (v4.0): its prefix is neither ``TD`` nor one of the scope's names, which are
    the given entries' headings' and what the caller opened ``prefixed()`` with. None when it is one."""
    names = sorted(_NAMES.get() - {TD_PREFIX}) + [TD_PREFIX]
    return None if _prefix_of(tid) in names else _no_prefix(tid, names)


@_entries_scoped
def decide_lift(item: BoardItem | str, entries: Mapping[str, str], label: str, by: str, today: date | str,
                board_people: list[str] | None, answered_by: str | None,
                archived: Iterable[str] = (), delegate: str | None = None, scope: str | None = None
                ) -> dict[str, str]:
    """The decide lift's ledger half (v2.4, SPEC *The decide lift*): ``{id: new_text}`` for each entry the answer
    ``label``, given by ``by``, changes, from the ``decide`` item ``item`` (the base item: an item file's text or a
    ``BoardItem``, v3.0) and
    ``entries`` (id to base text: its Context entry and each `Parts:` id the ledger's directory holds, whatever
    its Status). ``archived`` (v2.6) are the ids of those only the ledger's archive holds, each ``TD-n`` read by
    number as ``entries``' keys are, any other member ignored; an id among ``entries`` is read from its text
    even when ``archived`` holds its number (open before archived). ``board_people`` and ``answered_by`` are the
    base board's `People:` (None: none, and its checks are skipped, though a decision does not lift through that
    skip, below) and `Answered by:` (None: ``owner``).
    Whichever gate the Context names, ``decision (<p>)`` or ``event (<name>)``:

    - a lifting label (one of `Lifts:`, `Go` when it has none, compared in any case; never a waiting-only one)
      lifts the gate through lift_gate() on the Context entry, if it carries it, and on each listed part that
      does; each listed part that no longer does, an archived one among them (its text never read), is logged
      on the Context entry as ``gate lift skipped``, in the `Parts:` line's order, an archived part spelled as
      the first member of its number in ``archived`` spells it;
    - a waiting-only label (`Keep waiting`, `Not yet`) logs ``kept waiting`` on each of those that still carries
      it; for a decision, so does any other label; for an event, any other label writes nothing.

    Refused: an item that is not a ``decide`` naming one entry and one gate; another repo's entry (its lift is
    a tool PR there); a Context entry missing or archived (in ``archived``, or its Status an archived one); a
    `Parts:` id in neither ``entries`` nor ``archived``, of another repo, or, given as a text, not `Part of` the
    Context entry; a gate's person not on `People:`; an answerer not on `People:`, or, for a decision under
    ``owner``, not the gate's person; and (v3.6, TD-159), directly before the writes, a lifting answer that would lift
    a ``decision (<p>)`` from an entry when the item's Context goes on past the gate (``_context_tail()``) or, that
    failing, ``board_people`` is None, since covers() finds neither item and the tripwire would flag the lift. An
    answer with nothing left to lift, a waiting-only answer, a work order and an event gate are not refused for
    either. ``delegate`` and ``scope`` (v3.4) only write each Log line in the delegated
    form, as lift_gate() does, and are refused as it refuses them."""
    day = utc_day(today, "decide_lift()'s today")
    item = _as_item(item)
    if item.kind != "decide" or item.closed is not None:
        raise Refused("decide_lift takes one open decide item")
    ref, gate = _item_gate(item)
    if ref is None or gate is None:
        raise Refused("the item's Context names no one entry and one gate, decision (<person>) or event (<name>)")
    gate = _one_gate(gate)
    if "#" in ref:
        raise Refused(f"{ref} is another repo's entry — its lift is a tool PR there, through lift_gate")
    said = _one_line("the answer", label)  # refused when it has no words
    by = " ".join(str(by or "").split())
    if not is_person(by):
        raise Refused(f"who answered, {by!r}, is not a person's name")
    who = _delegated_by(by, delegate, scope)  # v3.4: refused as lift_gate() refuses it
    if answered_by is not None and answered_by.lower() not in ANSWERED_BY:
        raise Refused(f"Answered by is owner or any, not {answered_by!r}")
    on = {x.lower() for x in board_people or []}
    person = gate[len("decision ("):-1] if gate.startswith("decision") else None
    if board_people is not None:
        if person is not None and person.lower() not in on:
            raise Refused(f"the gate's person {person} is not on the board's People: ({', '.join(board_people)})")
        if by.lower() not in on:
            raise Refused(f"{by} is not on the board's People: ({', '.join(board_people)}) — only a listed person answers")
    owner = board_people is None or (answered_by or "owner").lower() == "owner"
    if person is not None and owner and by.lower() != person.lower():
        raise Refused(f"only {person} answers for {gate} on a board whose Answered by is owner, not {by}")
    by_num: dict[int, tuple[str, str]] = {}
    for k, v in entries.items():
        if _is_id(k):
            by_num.setdefault(_num(k), (k, v))
    gone: dict[int, str] = {}  # an archived id's number, spelled as its first member in ``archived`` (v2.6)
    for x in archived:
        if _is_id(x):
            gone.setdefault(_num(x), x)
    if _num(ref) not in by_num and _num(ref) in gone:
        raise Refused(f"{ref}, the item's Context entry, is archived — the answer lifts nothing; it takes review")
    if _num(ref) not in by_num or not _entries(by_num[_num(ref)][1]):
        raise Refused(f"{ref}, the item's Context entry, is not among the entries given")
    key, ctx_text = by_num[_num(ref)]
    if first_word(_entries(ctx_text)[0]["fields"].get("status")) in ARCHIVED_WORDS:
        raise Refused(f"{ref}, the item's Context entry, is archived — the answer lifts nothing; it takes review")
    parts: list[tuple[str, str | None]] = []  # (id, text), or (its archived spelling, None)
    for p in item.parts:
        if "#" in p:
            raise Refused(f"{p} is another repo's entry — a part is Part of its parent, in the same ledger")
        why = _unlisted(p)
        if why:
            raise Refused(f"{p}, a part the item lists: {why}")
        if _num(p) not in by_num and _num(p) in gone:
            parts.append((gone[_num(p)], None))  # archived: carries nothing, and its Part of is not read
            continue
        if _num(p) not in by_num or not _entries(by_num[_num(p)][1]):
            raise Refused(f"{p}, a part the item lists, is not among the entries given")
        pe = _entries(by_num[_num(p)][1])[0]
        par = parse_part_of(pe["part_of_raw"])[0]
        if par is None or "#" in par or _num(par) != _num(ref):
            raise Refused(f"{p}, a part the item lists, is not Part of {ref} — the snapshot does not match")
        parts.append(by_num[_num(p)])
    lifting = _lifting(said, item.lifts, item.answers)
    if not lifting and not waiting_only(said) and person is None:
        return {}  # an event's work order ("Rewrite the check", "Drop the entry"): no ledger line
    out: dict[str, str] = {}
    targets = [(key, ctx_text), *parts]
    if lifting and person is not None and any(t is not None and _carried(t, gate) is not None for _, t in targets):
        if _context_tail(item.context or ""):  # v3.6 (TD-159): the merge gate could not count this answer
            raise Refused(f"{ref}'s {gate} cannot be lifted by an answer on this item: its Context goes on past the "
                          "gate, so the merge gate does not count it — answer an item naming the entry and the gate "
                          "alone (the sweep files one when it can), or, while none is open, log the lift with ; no "
                          "board item")
        if board_people is None:
            raise Refused(f"{ref}'s {gate} cannot be lifted by an answer on this board: it has no People: line, so "
                          f"the merge gate does not count it — add a People: line naming {person}, or log the lift "
                          "with ; no board item")
    skipped = []
    for k, t in targets:
        if t is None:  # an archived part (v2.6): skipped on a lifting answer, nothing written otherwise
            if lifting:
                skipped.append(k)
            continue
        written = _carried(t, gate)
        if written is None:
            if lifting and (k, t) != (key, ctx_text):
                skipped.append(_entries(t)[0]["id"])
            continue
        if lifting:
            out[k] = lift_gate(t, gate, by, answer=said, today=day,
                               people=board_people if board_people is not None else ([by] if person is None else None),
                               answered_by="any" if not owner else None, delegate=delegate, scope=scope)
        else:
            out[k] = _logged(t, "answer", _entries(t)[0]["blocked_raw"],
                             [f"kept waiting: {written} — by {who}; answer \"{said}\""], day)
    if skipped:
        spelled = _carried(ctx_text, gate) or gate
        out[key] = _logged(out.get(key, ctx_text), "lift", _entries(out.get(key, ctx_text))[0]["blocked_raw"],
                           [f"gate lift skipped: {s} no longer carries {spelled}" for s in skipped], day)
    return out


@_entries_scoped
def parts_problems(item: BoardItem | str, entries: Mapping[str, str], archived: Iterable[str] = ()) -> list[str]:
    """Why a ``decide`` item's `Parts:` snapshot does not match the ledger (v2.6, SPEC *Edits*), each a fixed
    string, or ``[]``; it never raises. ``item`` is an item file's text or a ``BoardItem`` (v3.0, its form left to
    ``item_file_problem()``): anything else, and anything but one open, undecided ``decide`` whose `Parts:` holds
    an id, gives ``[]``. A fault of the check ``item_file()`` and ``parts_problems()`` share is ``item: <fault>``
    alone (v3.0; ``line: <fault>`` before it). Otherwise ``entries`` (id to text, open
    and archived alike, by number, the first key of a number winning; a key that is not a bare ``TD-n`` of 1 to
    18 ASCII digits is ignored, and a value that is no string or holds no entry is no entry) and ``archived``
    (the ids read from the ledger's archive, by number) judge the Context entry (``<ref>: missing`` or
    ``<ref>: archived``) and then each part, in the line's order, its first fault of ``<id>: missing``,
    ``<id>: archived``, ``<id>: not Part of <ref>``, ``<id>: does not carry <gate>``. An entry is archived when
    its number is in ``archived`` or its Status is an archived word."""
    try:
        item = _as_item(item)
    except Refused:
        return []
    if item.kind != "decide" or item.decided is not None or item.closed is not None or not item.parts:
        return []
    ctx = (item.context or "").strip()
    fault = _parts_fault(ctx, item.parts)
    if fault is not None:
        return [f"item: {fault}"]
    ref = next(x.group(0) for x in _ref_re().finditer(ctx))
    gate = " ".join(CONTEXT_ANY_GATE_RE.search(ctx).group(0).split())
    by_num: dict[int, object] = {}
    gone: set[int] = set()
    try:  # a caller's mapping or iterable may raise while read: what was read before it stands
        for k, v in (entries.items() if isinstance(entries, Mapping) else ()):
            if _part_id(k):
                by_num.setdefault(_num(k), v)
    except Exception:  # noqa: BLE001  # never raises, on any argument (SPEC *Edits*)
        pass
    try:
        for x in archived:
            if _part_id(x):
                gone.add(_num(x))
    except Exception:  # noqa: BLE001  # not an iterable, or one that raises: what was read before it stands
        pass

    def where(tid: str) -> tuple[str | None, dict | None]:
        """(``missing`` or ``archived`` or None, the entry read)."""
        text = by_num.get(_num(tid))
        e = _entries(text)[0] if isinstance(text, str) and _entries(text) else None
        if _num(tid) in gone or (e is not None and first_word(e["fields"].get("status")) in ARCHIVED_WORDS):
            return "archived", e
        return ("missing", None) if e is None else (None, e)

    out = []
    state, _ = where(ref)
    if state:
        out.append(f"{ref}: {state}")
    for p in item.parts:
        why = _unlisted(p)
        if why:
            out.append(f"{p}: {why}")
            continue
        state, e = where(p)
        if state:
            out.append(f"{p}: {state}")
            continue
        par = parse_part_of(e["part_of_raw"])[0]
        if not _part_id(par) or _num(par) != _num(ref):
            out.append(f"{p}: not Part of {ref}")
        elif _carried(by_num[_num(p)], gate) is None:
            out.append(f"{p}: does not carry {gate}")
    return out


# ---------------------------------------------------------------------------------------------
# Events (v2.4): an event gate's section and its typed check
# ---------------------------------------------------------------------------------------------

EVENT_NEAR_RE = re.compile(r"^event\s*\(", re.IGNORECASE)  # a lead read as an Event section's, to say what is wrong with it
CHECK_LINE_RE = re.compile(r"^check:[ \t]+(?P<check>\S.*?)[ \t]*$")
# The check types (SPEC *Events*): each type's arguments, as written after its name. A new type states
# its four outcomes (CHECK_OUTCOMES) in SPEC and comes in a format PR.
CHECK_TYPES = {"pr-merged": "<repo>#<n>", "file-contains": '<repo>[@<ref>] <path> "<text>"',
               "ref-includes": "<repo>@<ref> <commit>",
               "host-log": '<source> [kind <kind>] [times <N>] "<text>"'}  # v2.5: answered by a host's reader
CHECK_OUTCOMES = ("passed", "not yet", "impossible", "error")
CHECK_N_RE = re.compile(r"[0-9]{1,18}")  # a forge's PR number; capped, so int() never meets a giant
CHECK_COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")
REF_BAD_CHARS = set("~^:?*[\\ #%&=+")  # git's, revision syntax's, and URL or query syntax in a forge API call
PATH_BAD_CHARS = set('*?[]#%"\\')  # a glob character, URL syntax in a forge path, the text's quote, a backslash
CHECK_ARG_SEP_RE = re.compile(r"[ \t]+")  # arguments are separated by spaces and tabs, never other whitespace
HOST_LOG_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")  # a host-log source or kind (v2.5): a name, never a path
HOST_LOG_TIMES_RE = re.compile(r"[1-9][0-9]{0,2}")  # a host-log count: 1 to 999, no leading zero
HOST_LOG_AT_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")  # a host-log evidence's time, YYYYMMDDTHHMMSSZ (its shape only)
HOST_LOG_ID_MAX = 80  # the longest record id the evidence carries; a longer one falls back to the record's time


def _ref_problem(ref: str) -> str | None:
    """Why ``ref`` is not a ref a check may name (git's ``check-ref-format --allow-onelevel`` rules, a
    leading ``-``, ``..``, ``@{``, ``:``, any of ``^~?*[\\#%&=+``, whitespace or anything outside
    printable ASCII), or None."""
    if not ref:
        return "an empty ref"
    if ref.startswith("-"):
        return f"the ref {ref!r} starts with - (it would read as an option)"
    if ".." in ref or "@{" in ref or ref == "@":
        return f"the ref {ref!r} holds .., @{{ or is @ (revision syntax)"
    if any(c in REF_BAD_CHARS or not " " < c < "\x7f" for c in ref):
        return (f"the ref {ref!r} holds a character it may not: one git refuses or revision, URL or query syntax "
                "uses (~^:?*[\\#%&=+), whitespace, a control, or anything outside ASCII")
    if ref.endswith(("/", ".")) or "//" in ref:
        return f"the ref {ref!r} ends with / or ., or holds //"
    if any(not part or part.startswith(".") or part.endswith(".lock") for part in ref.split("/")):
        return f"the ref {ref!r} has a component that starts with . or ends with .lock"
    return None


def _path_problem(path: str) -> str | None:
    """Why ``path`` is not a path a check may read (absolute, an empty, ``.``, ``..`` or ``.git`` segment, a
    leading ``-``, a glob character, ``#``, ``%``, a quote, a backslash, whitespace, a control or anything
    outside printable ASCII), or None."""
    if not path:
        return "an empty path"
    if path.startswith("/"):
        return f"the path {path!r} is absolute"
    if path.startswith("-"):
        return f"the path {path!r} starts with - (it would read as an option)"
    segs = path.split("/")
    if ".." in segs:
        return f"the path {path!r} has a .. segment"
    if any(x in ("", ".") or x.lower() == ".git" for x in segs):
        return f"the path {path!r} has an empty, . or .git segment"
    if any(c in PATH_BAD_CHARS or not " " < c < "\x7f" for c in path):
        return (f"the path {path!r} holds a glob character, URL syntax (# or %), a quote, a backslash, "
                "whitespace, a control, or anything outside ASCII")
    return None


def _repo_problem(repo: str) -> str | None:
    return None if REPO_RE.fullmatch(repo) else \
        f"the repo {repo!r} is not a name or /-separated components of ASCII [A-Za-z0-9_.-] (none . or .., none starting with -)"


def parse_check(value: str) -> dict:
    """One ``check:`` line's value read (v2.4, SPEC *Events*): ``{type, repo, …, problem}``. By type:
    ``pr-merged`` gives ``n`` (an int); ``file-contains`` ``ref`` (None: the default branch), ``path`` and
    ``text``; ``ref-includes`` ``ref`` and ``commit``; ``host-log`` (v2.5, no ``repo``) ``source``, ``kind`` (None
    when absent), ``times`` (an int, 1 when absent) and ``text``. ``problem`` is None, or why ``check()`` refuses
    it: an unknown type, a missing or extra argument, or an argument outside its confinement. Arguments
    are separated by spaces; the text runs from its opening ``"`` to the line's last ``"`` and nothing
    follows it. Text is matched literally by the host, never as a pattern."""
    value = (value or "").strip(" \t")
    kind, rest = (CHECK_ARG_SEP_RE.split(value, maxsplit=1) + [""])[:2]
    out: dict = {"type": kind, "problem": None}

    def bad(why: str) -> dict:
        out["problem"] = why
        return out
    if kind not in CHECK_TYPES:
        return bad(f"unknown check type {kind!r} — one of {', '.join(CHECK_TYPES)}")
    text = None
    if kind in ("file-contains", "host-log"):  # the two types whose last argument is quoted text
        q = rest.find('"')
        if q < 0 or rest.rfind('"') == q:
            return bad(f'{kind} needs its text in quotes: {kind} {CHECK_TYPES[kind]}')
        if rest[rest.rfind('"') + 1:].strip(" \t"):
            return bad("nothing may follow the quoted text")
        if not rest[:q].endswith((" ", "\t")):
            return bad("the quoted text is an argument of its own: a space comes before its opening quote")
        text, rest = rest[q + 1: rest.rfind('"')], rest[:q]
        if not text.strip(" \t"):
            return bad("the quoted text is empty")
        if any(c < " " or "\x7f" <= c <= "\x9f" for c in text):  # C0, DEL and C1 (TD-275)
            return bad("the quoted text holds a control character")
    args = [a for a in CHECK_ARG_SEP_RE.split(rest) if a]
    if kind == "host-log":
        return _host_log_args(out, args, text)
    want = {"pr-merged": 1, "file-contains": 2, "ref-includes": 2}[kind]
    if len(args) != want:
        return bad(f"{kind} takes {CHECK_TYPES[kind]}")
    if kind == "pr-merged":
        repo, sep, n = args[0].rpartition("#")
        out.update(repo=repo)
        if not sep:
            return bad(f"pr-merged takes {CHECK_TYPES[kind]}")
        if not CHECK_N_RE.fullmatch(n):
            return bad(f"the PR number {n!r} is not 1 to 18 of [0-9]")
        out["n"] = int(n)
        return bad(_repo_problem(repo)) if _repo_problem(repo) else out
    repo, at, ref = args[0].partition("@")
    out.update(repo=repo, ref=ref if at else None)
    if _repo_problem(repo):
        return bad(_repo_problem(repo))
    if kind == "ref-includes" and not at:
        return bad(f"ref-includes takes {CHECK_TYPES[kind]}: the ref is required")
    if at and _ref_problem(ref):
        return bad(_ref_problem(ref))
    if kind == "file-contains":
        out.update(path=args[1], text=text)
        return bad(_path_problem(args[1])) if _path_problem(args[1]) else out
    out["commit"] = args[1]
    if not CHECK_COMMIT_RE.fullmatch(args[1]):
        return bad(f"the commit {args[1]!r} is not 7 to 40 of [0-9a-f]")
    return out


def _host_log_args(out: dict, args: list[str], text: str) -> dict:
    """A ``host-log`` check's arguments before its text (v2.5): the source, then optionally ``kind`` and its token,
    then optionally ``times`` and its count, in that order — one, three or five tokens."""
    out.update(source=args[0] if args else None, kind=None, times=1, text=text)
    shape = f"host-log takes {CHECK_TYPES['host-log']}"
    if len(args) not in (1, 3, 5):
        out["problem"] = shape
        return out
    if not HOST_LOG_TOKEN_RE.fullmatch(args[0]):
        out["problem"] = f"the source {args[0]!r} is not 1 to 40 of [a-z0-9-], not starting with - (a name, never a path)"
        return out
    rest = args[1:]
    if rest and rest[0] == "kind":
        if not HOST_LOG_TOKEN_RE.fullmatch(rest[1]):
            out["problem"] = f"the kind {rest[1]!r} is not 1 to 40 of [a-z0-9-], not starting with -"
            return out
        out["kind"], rest = rest[1], rest[2:]
    if rest and rest[0] == "times":
        if not HOST_LOG_TIMES_RE.fullmatch(rest[1]):
            out["problem"] = f"the count {rest[1]!r} is not 1 to 999, with no leading zero"
            return out
        out["times"], rest = int(rest[1]), rest[2:]
    if rest:
        out["problem"] = f"{shape}: kind, then times, each once, in that order"
    return out


def parse_event_section(text: str) -> dict:
    """One ``**Event (<name>):**`` section read (v2.4, SPEC *Events*): ``{name, words, check, problem,
    first}`` (``first``: its first line as written; ``name`` None when its lead is not an Event's).
    It is two lines: the lead and the event in plain words, then exactly one ``check: <type> <args>``
    (``check`` is ``parse_check()``'s reading of it, or None). ``problem`` is None, or why ``check()``
    refuses the section: a name outside ``[a-z0-9-]+``, no words, no ``check:`` line, more than one, a
    line after it, words past the first line, or the check's own problem."""
    lines = [ln.rstrip(" \t") for ln in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    m = re.match(r"^\*\*Event \((?P<name>[^()]*)\):\*\*(?P<words>.*)$", lines[0] if lines else "")
    out: dict = {"name": m.group("name") if m else None, "words": "", "check": None, "problem": None,
                 "first": lines[0] if lines else ""}
    if not m:
        out["problem"] = "not an Event section: its lead is **Event (<name>):**"
        return out
    out["words"] = m.group("words").strip()
    checks = [i for i, ln in enumerate(lines) if ln.startswith("check:")]
    if not EVENT_NAME_RE.fullmatch(out["name"]):
        out["problem"] = f"the event name {out['name']!r} is not [a-z0-9-]+"
    elif not m.group("words").strip():
        out["problem"] = "its first line says the event in plain words, after the lead"
    elif not checks:
        out["problem"] = "it has no check: line — the last line is check: <type> <args>"
    elif len(checks) > 1:
        out["problem"] = f"it has {len(checks)} check: lines — exactly one"
    elif checks[0] != len(lines) - 1:
        out["problem"] = "a line follows its check: line — the check is the section's last line"
    elif checks[0] != 1:
        out["problem"] = "its words run past the first line — the event in plain words is one line, the check the second"
    else:
        cm = CHECK_LINE_RE.match(lines[checks[0]])
        out["check"] = parse_check(cm.group("check")) if cm else None
        if out["check"] is None:
            out["problem"] = "its check: line names no check — check: <type> <args>, a space after the colon"
        elif out["check"]["problem"]:
            out["problem"] = f"its check: {out['check']['problem']}"
    return out


def event_sections(text: str) -> list[dict]:
    """Every ``**Event (…):**`` section of one entry's text, in order, each as ``parse_event_section()``
    reads it."""
    try:
        body = _entry_parts(text)[2]
    except Refused:
        body = text.split("\n", 1)[1] if "\n" in text else ""
    return [parse_event_section(t) for lead, t in _entry_sections(body.replace("\r\n", "\n"))
            if lead is not None and EVENT_NEAR_RE.match(lead)]


def event_problems(text: str, old_text: str | None = None, today: date | str | None = None
                   ) -> list[tuple[str, str, str]]:
    """What ``check()`` says of one open entry's events (v2.4, SPEC *Events*): [(level, kind, sentence)].
    ``event-section`` (error): an ``event (<name>)`` gate with no section, or two sections of one name;
    ``event-check`` (error): a section ``parse_event_section()`` refuses; ``event-ungated`` (info): a
    section whose gate is gone with no ``gate lifted: event (<name>)`` Log line to say why; ``event-undated``
    (error, v2.5): a gate whose section's check is ``host-log`` with no ``gate added`` day (``gate_added()``),
    or, given ``old_text`` (the entry before an edit, ``""`` for none) and ``today``, whose wait the edit
    changed and did not date anew (SPEC *Events*)."""
    found = entries(text)
    gates = parse_gates(found[0]["blocked_raw"])["events"] if found else []
    secs = event_sections(text)
    out: list[tuple[str, str, str]] = []
    names = [x["name"] for x in secs]
    for n in dict.fromkeys(gates):
        if n not in names:
            out.append(("error", "event-section", f"Blocked by names event ({n}) and the entry has no "
                        f"**Event ({n}):** section — its words, then check: <type> <args>"))
    for n in dict.fromkeys(names):
        if names.count(n) > 1:
            out.append(("error", "event-section", f"it has {names.count(n)} **Event ({n}):** sections — one per "
                        "name; a re-added gate reuses its section"))
    try:
        lifted = {r["gate"] for r in log_lines(text) if r["kind"] == "gate-lifted"}
    except Refused:
        lifted = set()
    for x in secs:
        if x["problem"]:
            led = f"**Event ({x['name']}):**" if x["name"] is not None else repr(x["first"])
            out.append(("error", "event-check", f"its {led} section: {x['problem']}"))
        if x["problem"] and (x["name"] is None or not EVENT_NAME_RE.fullmatch(x["name"])):
            continue  # its lead or name is refused already: no gate could name it
        if x["name"] not in gates and f"event ({x['name']})" not in lifted:
            out.append(("info", "event-ungated", f"its **Event ({x['name']}):** section has no event "
                        f"({x['name']}) gate, and no gate lifted: event ({x['name']}) Log line says why"))
    for n in dict.fromkeys(gates):
        chk = _host_log_check(secs, n)
        if chk is None:
            continue
        gate = f"event ({n})"
        if gate_added(text, gate) is None:
            out.append(("error", "event-undated", f"its {gate} gate's host-log check has no gate added: {gate} Log "
                        "line to count from (none, or a gate lifted after the last)"))
        elif old_text is not None and today is not None and _wait_changed(old_text, n, chk) \
                and not _dated_anew(old_text, text, gate, utc_day(today, "today")):
            out.append(("error", "event-undated", f"its {gate} gate's host-log wait is new or changed, and no "
                        f"gate added: {gate} Log line dated today dates it anew"))
    return out


def _host_log_check(secs: list[dict], name: str) -> dict | None:
    """The ``host-log`` check of the one readable ``**Event (<name>):**`` section, as ``lift_gate`` reads it, or None."""
    mine = [x for x in secs if x["name"] == name]
    if len(mine) != 1 or mine[0]["problem"] or mine[0]["check"] is None or mine[0]["check"]["type"] != "host-log":
        return None
    return mine[0]["check"]


def _host_log_key(chk: dict) -> tuple:
    return chk["source"], chk["kind"], chk["times"], chk["text"]


def _wait_changed(old_text: str, name: str, chk: dict) -> bool:
    """Whether, against the entry's old text, ``event (<name>)`` is newly carried, or its ``host-log`` check is new,
    became ``host-log`` or changed its source, kind, count or text (v2.5): spacing alone is no change."""
    found = entries(old_text) if old_text else []
    if not found or name not in parse_gates(found[0]["blocked_raw"])["events"]:
        return True
    was = _host_log_check(event_sections(old_text), name)
    return was is None or _host_log_key(was) != _host_log_key(chk)


def _dated_anew(old_text: str, text: str, gate: str, today: str) -> bool:
    """A changed wait dated anew (v2.5, SPEC *Events*): (a) the gate's ``gate added`` lines in the new Log, as
    (date, gate) pairs in Log order, are its old ones followed by at least one more, the last dated L; (b) floor
    ≤ L ≤ today, the floor the old Log's latest readable date, else the entry's Added date, else none, lowered
    to today when after it; (c) with an old ``gate added`` line for the gate (the last dated P), L is today or
    after P. An old or new Log that cannot be read is never dated anew."""
    key = _gate_key(gate)
    try:
        old_recs = log_lines(old_text) if old_text and entries(old_text) else []
        new_recs = log_lines(text)
    except Refused:
        return False

    def added(recs: list[dict]) -> list[tuple[str, str]]:
        return [(r["date"], key) for r in recs if r["kind"] == "gate-added" and _gate_key(r["gate"]) == key]
    was, now = added(old_recs), added(new_recs)
    if len(now) <= len(was) or now[:len(was)] != was:
        return False
    last = now[-1][0]
    dates = [r["date"] for r in old_recs if r["date"] is not None]
    if dates:
        floor = max(dates)
    else:
        m = ISO_DAY_RE.search(_value(_entry_parts(text)[1], "added") or "")
        floor = m.group(0) if m else None
    if floor is not None and floor > today:
        floor = today
    if (floor is not None and last < floor) or last > today:
        return False
    return not was or last == today or last > was[-1][0]


def first_instant(since: date | str) -> datetime:
    """The first instant a ``host-log`` check counts (v2.5, SPEC *Host-log checks*): 00:00 UTC of the day after
    ``since`` (``gate_added()``'s date, or ``YYYY-MM-DD``), an aware datetime."""
    day = date.fromisoformat(utc_day(since, "since"))
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=1)


def _host_log_token(source: str, rec: Mapping) -> str:
    rid = rec.get("id")
    if isinstance(rid, str) and len(rid) <= HOST_LOG_ID_MAX and _host_log_evidence_ok(f"{source}/{rid}", source):
        return f"{source}/{rid}"
    return f"{source}@{rec['at'].astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"


def count_host_log(records: Iterable[Mapping], chk: Mapping, since: date | str, *, public_only: bool) -> dict:
    """A ``host-log`` check counted over the records a reader yields (v2.5, SPEC *Host-log checks*):
    ``{"outcome": "passed" | "not yet", "count", "evidence"}``. A record ``{at, kind, text, id, public}`` counts when
    ``at`` is at or after ``first_instant(since)``, its ``kind`` equals the check's (when it names one), its
    ``text`` (a string) contains the check's text, and, with ``public_only``, ``public`` is true. ``count`` is
    every counted record; passed when it reaches the check's ``times``, the evidence the N-th by ``at``, then
    ``id`` (none first). Refused: ``chk`` not a ``host-log`` record without a problem, a record whose ``at`` is
    not an aware datetime. Reading errors are the reader's, which this cannot see."""
    if not isinstance(chk, Mapping) or chk.get("type") != "host-log" or chk.get("problem"):
        raise Refused("count_host_log takes parse_check()'s record of a host-log check with no problem")
    start = first_instant(since)
    counted = []
    for rec in records:
        at = rec.get("at")
        if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
            raise Refused(f"a record's at is an aware datetime, not {at!r}")
        txt = rec.get("text")
        if (at >= start and isinstance(txt, str) and chk["text"] in txt
                and (chk["kind"] is None or rec.get("kind") == chk["kind"])
                and (not public_only or rec.get("public") is True)):
            counted.append(rec)
    counted.sort(key=lambda r: (r["at"], (0, "") if r.get("id") is None else (1, str(r.get("id")))))
    n = chk["times"]
    passed = len(counted) >= n
    return {"outcome": "passed" if passed else "not yet", "count": len(counted),
            "evidence": _host_log_token(chk["source"], counted[n - 1]) if passed else None}


# ---------------------------------------------------------------------------------------------
# The gate sweep (v2.4): what a host's periodic sweep files, closes and lifts — decided here, its I/O the host's
# ---------------------------------------------------------------------------------------------

COVER_STATES = ("open", "decided", "closed", "closed-decided")  # covers()'s states; the first two cover
SWEEP_REASK_DAYS = 30  # the consumer's numbers' defaults (SPEC *The gate sweep*); the rules are the module's
SWEEP_EVENT_AGE_DAYS = 30
# Each sweep item's condition, by the fixed words its text carries (its head), tried in this order. A `decide`
# item keyed to a decision gate and carrying none of them is the decision's own item: its condition is
# `uncovered`.
SWEEP_HEADS = (("no-board", "has no board"), ("broken", "Event check broken"),
               ("impossible", "can no longer happen"), ("still", "Still waiting on"),
               ("audit", "holds no decided item"), ("unlifted", "was answered with a lift"))
SWEEP_KINDS = {"no-board": "act", "broken": "act", "impossible": "decide", "still": "decide", "audit": "act",
               "uncovered": "decide", "unlifted": "act"}
ITEM_DATE_RE = re.compile(r"^(?:[A-Za-z]+\s+)?(\d{4}-\d{2}-\d{2})\b")  # an item's date, read from its head (v2.7)
SWEEP_DECISION_ANSWERS = ("Go", "Not yet")
SWEEP_IMPOSSIBLE_ANSWERS = ("Drop the gate", "Rewrite the check", "Drop the entry")
SWEEP_STILL_ANSWERS = ("Keep waiting", "Drop the gate", "Rewrite the check")
SWEEP_EVENT_LIFTS = ("Drop the gate",)


def _board_name(board: Sequence) -> str:
    """A board's name in the sweep's output: its origin's pick key, else its checkout basename."""
    return origin_key(board[0] or "") or str(board[1])


def _board_pick_key(board: Sequence) -> tuple:
    """The person's-board pick order (SPEC *The gate sweep*): keyed boards bytewise by origin_key, then the
    boards with no readable origin by lowercased basename."""
    key = origin_key(board[0] or "")
    return (0, key.encode()) if key else (1, str(board[1]).lower().encode())


def _own_board(boards: Sequence[Sequence], repo: str) -> Sequence | None:
    by_path = [b for b in boards if origin_path(b[0] or "") == repo.lower()]
    return (by_path or [b for b in boards if str(b[1]).lower() == repo.lower()] or [None])[0]


def _ours(ref: str | None, own: bool, repo: str) -> int | None:
    """The number of this repo's entry ``ref`` names, read on a board (``own``: this repo's), or None: on this
    repo's board a bare ``TD-n``, and on any board ``<repo>#TD-n`` naming this repo (case-insensitively)."""
    if not ref:
        return None
    other, sep, tid = ref.rpartition("#")
    if not _is_id(tid) or _unlisted(tid):  # v4.0: a `Parts:` id with a prefix the ledger never had names nothing
        return None
    return _num(tid) if (other.lower() == repo.lower() if sep else own) else None


def _sweep_context(item: BoardItem, own: bool, repo: str) -> tuple[int, str, str] | None:
    """An item's Context read as the sweep keys it: (this repo's entry number, the gate's key, the qualifier
    after the gate — ``""``, ``lift`` or ``board <repo>``, lowercased), or None when it names no entry of this
    repo with one gate. Read from the item's ``context`` (v3.0), of either major."""
    ref, gate = _item_gate(item)
    num = _ours(ref, own, repo)
    if num is None or gate is None:
        return None
    return num, _gate_key(gate), _context_tail(item.context or "").lower()


def _sweep_head(text: str) -> str | None:
    return next((cond for cond, words in SWEEP_HEADS if words in text), None)


def _board_of(board: Sequence) -> Board:
    """A sweep board's board, ``(origin_url, basename, board)``'s ``Board`` (v3.0; the text form, ``(origin_url,
    basename, text, archive_text)``, is gone): refused for any other."""
    if len(board) != 3:
        raise Refused("a sweep board is (origin_url, basename, board), its board a Board read whole (v3.0 removed "
                      "the text form)")
    return _a_board(board[2], "a sweep board")


def _read_boards(boards: Sequence[Sequence], repo: str) -> list[dict]:
    """Every item of every board read, open and closed (the board's and its archive's), each with what the
    sweep compares: {board, own, item, state, ctx, head}. The head phrase is read in the item's words (v3.0). A
    `Decided:` whose label the item's own board declares in its `Not answers:` is no answer (v4.0, TD-345): the
    state is ``open``, or ``closed``, as with none, and whoever asks whether an item was answered reads the state."""
    out = []
    mine = _own_board(boards, repo)
    for b in boards:
        name, own = _board_name(b), b is mine
        board = _board_of(b)
        nots = board_not_answers(board)
        reads = [(it, "open" if _answer_of(it, nots) is None else "decided") for it in board.items]
        reads += [(it, "closed" if _answer_of(it, nots) is None else "closed-decided") for it in board.closed]
        for it, state in reads:
            out.append({"board": name, "own": own, "item": it, "state": state,
                        "ctx": _sweep_context(it, own, repo), "head": _sweep_head(it.words),
                        "people": board_people(board), "answered_by": answered_by(board), "pick": _board_pick_key(b)})
    return out


def _names_entry(r: dict, num: int, gate_key: str, parent: int | None, repo: str) -> bool:
    """Whether a read item names entry ``num`` and the gate, or its parent with the gate and the entry among
    its `Parts:` snapshot."""
    if r["ctx"] is None or r["ctx"][1] != gate_key or r["ctx"][2]:
        return False
    if r["ctx"][0] == num:
        return True
    return parent is not None and r["ctx"][0] == parent and any(
        _ours(p, r["own"], repo) == num for p in r["item"].parts)


def _covers(reads: list[dict], num: int, gate: str, parent: int | None, repo: str) -> list[dict]:
    key = _gate_key(gate)
    d = GATE_DECISION_RE.match(gate)
    who = d.group("who").lower() if d else None
    return [r for r in reads if r["item"].kind == "decide" and _names_entry(r, num, key, parent, repo)
            and (who is None or who in {p.lower() for p in (r["people"] or [])})]


def covers(entry_text: str, gate: str, boards: Sequence[Sequence], repo: str) -> list[tuple[str, BoardItem, str]]:
    """The board items that ask about one entry's gate (v2.4, SPEC *The gate sweep*): each ``decide`` item whose
    Context names the entry and the gate, or names the entry's parent (its ``Part of``) with the gate and the
    entry among its ``Parts:``, on a board whose ``People:`` lists the gate's person (an event gate has no
    person, so any board). ``boards`` is ``[(origin_url, basename, board)]``, each ``board`` a ``Board`` read
    whole (v3.0); ``repo`` this repo's
    ``origin_path`` (else its basename), which a ``<repo>#TD-n`` ref must name. On this repo's own board (its
    origin path, else its basename, is ``repo``) a bare ``TD-n`` is this repo's. Returns ``[(board name, item,
    state)]``, the board named by its ``origin_key``, else its basename, and the state ``open``, ``decided``
    (open, with ``Decided:``), ``closed`` or ``closed-decided`` (closed: on a v3 board, its file under
    `archive/` or carrying a ``Closed:`` outside it, SPEC *Reading a board*; on a v2 board, closed on the board or
    in its archive). A `Decided:` whose label the item's board declares in its `Not answers:` is no answer (v4.0,
    TD-345): its item is ``open``, or ``closed``. Only ``open`` and ``decided`` cover."""
    ents = entries(entry_text)
    if not ents:
        raise Refused("covers() reads one entry's text, and this has no `## TD-n:` heading")
    gate = _one_gate(gate)
    parent, _ = parse_part_of(ents[0]["part_of_raw"])
    with prefixed(_spelled_names([entry_text])):
        return [(r["board"], r["item"], r["state"])
                for r in _covers(_read_boards(boards, repo), _num(ents[0]["id"]), gate,
                                 _num(parent) if parent else None, repo)]


def _entry_ask(text: str, title: str) -> str:
    """The entry's Ask as one line: the words of its first ``**Ask:**`` section whose lead is not inside an HTML
    comment (v3.6, ``_ask_spans()``), else its title. The section is read
    on the raw text by ``_ask_reading()``, the one helper ``check()`` uses: from v4.0 its lead's line alone, the words
    outside the comment spans over the raw body (``Go? <!-- a``, a blank line, ``**Context:** x -->`` is ``Go?``),
    and never what runs past it (``field-lines``)."""
    try:
        body = _entry_parts(text)[2]
    except Refused:
        return title
    rows = _body_lines(body)
    at = [(a, b) for a, b, hidden in _ask_spans(rows) if not hidden]
    if at:
        words = " ".join(_ask_reading(rows, *at[0])["value"].split())
        if words:
            return words
    return title


def _answered_within(r: dict, today: date, days: int) -> bool:
    """A read item answered without a lift within ``days`` of ``today``: its ``Decided:`` label does not lift
    and its date is newer than the window. One closed ``lifted`` is none, whatever its label (v4.0): its question
    was settled, so a gate added again is asked at once; nor is one whose `Decided:` its board declares no answer
    (v4.0, TD-345, read from the state)."""
    it = r["item"]
    if r["state"] not in ("decided", "closed-decided"):
        return False
    if it.closed is not None and _why_bare(it.closed[1]) == "lifted":
        return False
    return not _lifting(it.decided[0], it.lifts, it.answers) and (today - it.decided[1]).days < days


def _log(text: str) -> list[dict]:
    """The entry's Log, or nothing when its body cannot be read (two Log sections, no heading)."""
    try:
        return log_lines(text) if text else []
    except Refused:
        return []


def _item_date(it: BoardItem) -> date | None:
    """An item's date (v2.7): its ``added`` (v3.0; a v2 line's is read from its head, an optional kind word,
    then the date); None when it does not read."""
    return it.added


def _log_dates(text: str, kind: str, gate_key: str) -> list[date]:
    """The dates of one entry's Log lines of ``kind`` for the gate, each line on its own: a line whose date does
    not read is left out, and a Log that does not read has no line."""
    out = []
    for rec in _log(text):
        if rec["kind"] == kind and rec.get("gate") and _gate_key(rec["gate"]) == gate_key and rec["date"]:
            try:
                out.append(date.fromisoformat(rec["date"]))
            except ValueError:
                continue
    return out


def _answers_owing(reads: list[dict], open_texts: Mapping[int, str], known: set[int], today: date,
                   repo: str) -> dict[tuple[int, str], list[dict]]:
    """Each answer owing a lift (v2.7, SPEC *The gate sweep*), grouped by its Context entry and gate key:
    ``{(num, gate key): [{read, date, gate, owed}]}``. An answer is a closed ``decide`` whose Context names this
    repo's known entry and a ``decision (<p>)`` gate with no qualifier, on a board whose ``People:`` lists
    ``<p>``, its ``Decided:`` label lifting, dated no later than ``today``, and given by ``<p>``, by no one
    named, or under ``Answered by: any`` by a name on ``People:``. It owes the lift to each entry it covers (its
    Context entry and each ``Parts:`` id whose open entry is ``Part of`` it) that is open, carries the gate,
    and has no ``gate lifted`` Log line for it dated on or after ``D - 1`` and no ``gate added`` line dated on
    or after ``D + 2``.

    A sweep fixture holds each condition but the ones marked *implied*, which something else here always backs."""
    groups: dict[tuple[int, str], list[dict]] = {}
    for r in reads:
        it, ctx = r["item"], r["ctx"]
        if r["state"] != "closed-decided" or it.kind != "decide" or ctx is None or ctx[2]:
            continue
        num, key = ctx[0], ctx[1]
        d = GATE_DECISION_RE.match(key)
        if d is None or num not in known:
            continue
        who = d.group("who").strip().lower()
        people = {p.lower() for p in (r["people"] or [])}
        label, day = it.decided
        if who not in people or not _lifting(label, it.lifts, it.answers) or day > today:
            continue
        by = (it.decided_by or "").strip().lower()
        if it.decided_by is not None and by != who and not (
                (r["answered_by"] or "").lower() == "any" and by in people):
            continue
        covered = [num]
        for p in it.parts:
            n = _ours(p, r["own"], repo)
            # "n is None" is implied by "n not in open_texts"; "n == num" by "n not in covered" below, itself implied:
            # an id owed twice is named once, since every reader of ``owed`` takes it as a set
            if n is None or n == num or n not in open_texts:
                continue
            par, _ = parse_part_of(_entries(open_texts[n])[0]["part_of_raw"])
            if par and _num(par) == num and n not in covered:
                covered.append(n)
        owed = []
        for n in covered:
            text = open_texts.get(n)
            if not _carried(text, key):
                continue
            if any(x >= day - timedelta(days=1) for x in _log_dates(text, "gate-lifted", key)):
                continue
            if any(x >= day + timedelta(days=2) for x in _log_dates(text, "gate-added", key)):
                continue
            owed.append(n)
        if owed:
            _, gate = _item_gate(it)
            groups.setdefault((num, key), []).append({"read": r, "date": day, "gate": gate, "owed": owed})
    return groups


def _unlifted_act(r: dict, num: int, key: str) -> bool:
    """Whether a read item is the sweep's ``was answered with a lift`` act for the entry and gate (v2.7)."""
    return r["ctx"] == (num, key, "lift") and r["head"] == "unlifted" and r["item"].kind == "act"


def _kept_waiting_within(text: str, gate: str, today: date, days: int) -> bool:
    """Whether a ``kept waiting`` Log line for the gate is newer than ``days``. One whose date is no day of the
    calendar is skipped (v4.0)."""
    key = _gate_key(gate)
    for rec in _log(text):
        if rec["kind"] == "kept-waiting" and _gate_key(rec["gate"]) == key and _real_day(rec["date"]):
            if (today - date.fromisoformat(rec["date"])).days < days:
                return True
    return False


def _not_yet_given(text: str, gate: str, today: date) -> date | None:
    """The day of a *Not yet* that still stands on ``gate``, on one entry (v4.0, SPEC *What waits on a person*), or
    None: of the Log's ``gate added``, ``gate reassigned`` (to it) and ``kept waiting`` lines for the gate the last,
    in file order, is a ``kept waiting`` under ``NOT_YET_DAYS`` old whose answer is waiting-only
    (``waiting_only()``). A work order logs ``kept waiting`` too, and that is no wait. A Log that cannot be read
    gives None, as does a last line dated on no day of the calendar."""
    key, last = _gate_key(gate), None
    for rec in _log(text):
        if rec["kind"] in LOG_AGE_KINDS and _gate_key(rec.get("to") or rec["gate"]) == key:
            last = rec
    if last is None or last["kind"] != "kept-waiting" or not waiting_only(last["label"]) or not _real_day(last["date"]):
        return None
    given = date.fromisoformat(last["date"])
    return given if (today - given).days < NOT_YET_DAYS else None


def _gone(reads_num: int, gate: str, parts: list[str], own: bool, repo: str,
          open_texts: Mapping[int, str], known: set[int]) -> bool | None:
    """Whether the gate is gone from an item's Context entry and every listed part: True, False, or None when
    the Context entry is in neither the ledger nor the archive (its item is left for a person)."""
    if reads_num not in known:
        return None
    nums = [reads_num] + [n for n in (_ours(p, own, repo) for p in parts) if n is not None]
    return not any(_carried(open_texts.get(n), gate) for n in nums)


def _outcome(results: Mapping, tid: str, name: str) -> tuple[str | None, str | None]:
    """A check's (outcome, evidence) from ``results``: a bare outcome, or an ``(outcome, evidence)`` pair; an
    empty pair, or none at all, is no outcome."""
    got = results.get((tid, name))
    if isinstance(got, (tuple, list)):
        return (got[0] if got else None, got[1] if len(got) > 1 else None)
    return (got, None)


def _sweep_text(cond: str, tid: str, gate: str, extra: str = "") -> str:
    name = gate[gate.index("(") + 1: -1] if "(" in gate else gate
    return {"no-board": f"{gate} on {tid} has no board: no board read lists {name} in its People.",
            "broken": f"Event check broken on {tid}: the check for {gate} errors.",
            "impossible": f"{gate} on {tid} can no longer happen.",
            "still": f"Still waiting on {gate} for {tid}?",
            "audit": f"{tid}'s {gate} was lifted by an answer on {extra}'s board, which holds no decided item "
                     f"for {tid}."}[cond]


def _entry_context(text: str) -> str:
    """The entry's ``**Context:**`` section as one line (v3.3, the Ask's context): its words after the lead, its
    whitespace collapsed; ``""`` when it has none or its body cannot be read. ``text`` is the entry as
    ``_entry_texts()`` gives it, HTML comments dropped, so a Context whose lead lies inside a comment is none (SPEC
    *The body's shape*, TD-262)."""
    try:
        sections = _entry_sections(_entry_parts(text)[2])
    except Refused:
        return ""
    at = _keyed(sections, "context")
    if not at:
        return ""
    lead, words = sections[at[0]]
    m = _lead(words)
    return " ".join((words[m.end():] if m else words).split())


# An entry's own answers (v3.3, SPEC *The ledger*, *An entry's own answers*): the one-line `**Answers:**` and
# `**Lifts:**` body fields the gate sweep offers, read by entry_answers() alone.
ANSWER_FIELDS = ("answers", "lifts")  # the two leads' names, as _section_key() reads them
BOLD_AT_RE = re.compile(r"(?=\*\*(?P<lead>[^*\n]+?)\*\*)")  # a bold run tried at every `**` (overlapping)
ANSWERS_UNUSABLE_TAIL = " (the first fault found)"


def _answer_lead(line: str) -> str | None:
    """``answers`` or ``lifts`` where ``line``, its leading whitespace removed, opens with a bold run of that name,
    the colon optional: the old spellings too (``**Answers**: Go | Not yet``), which open no section from v4.0, so they
    are refused and never read as prose."""
    m = LEAD_RE.match(line.lstrip())
    k = _section_key(m.group("lead")) if m else None
    return k if k in ANSWER_FIELDS else None


def _stray_answer_lead(lines: Sequence[str], starts: set[int]) -> int | None:
    """The first line, outside a fence, that opens with an `Answers` or `Lifts` lead, in any spelling, and is not in ``starts`` (the
    lines that open a section); where the text ends inside an open fence, the lines after its opening line are
    tested too."""
    fence, opened, hits = "", None, []
    for i, line in enumerate(lines):
        if not fence and i not in starts and _answer_lead(line):
            hits.append(i)
        was = fence
        fence = _fence_step(fence, line)
        if fence and not was:
            opened = i
    if fence and opened is not None:
        hits += [i for i in range(opened + 1, len(lines)) if i not in starts and _answer_lead(lines[i])]
    return min(hits) if hits else None


def _answer_value(line: str) -> str:
    """A one-line field's value: the line after its lead's bold run, trimmed."""
    return line[_lead(line).end():].strip()


def entry_answers(entry_text: str) -> dict | None:
    """One entry's own answers (v3.3, SPEC *An entry's own answers*): None when its body holds neither an
    ``**Answers:**`` nor a ``**Lifts:**`` field; ``{"answers", "default", "lifts"}`` when they can be offered as a
    board ``decide``'s (each answer with its ``(default)`` mark removed and a literal ``|``; the marked one's index or
    None; the ``**Lifts:**`` labels or None). Raises Refused, naming the first fault found, for answers the gate
    sweep cannot offer. HTML comments are dropped first; it reads no board and no person."""
    text = COMMENT_RE.sub("", str(entry_text)).replace("\r\n", "\n").replace("\r", "\n")
    try:
        m, _, body = _entry_parts(text)
    except Refused as e:
        lines = text.split("\n")
        i = 1
        while i < len(lines) and not lines[i].strip():
            i += 1
        while i < len(lines) and lines[i].strip():
            i += 1
        if _stray_answer_lead(lines[i:], set()) is not None:
            raise Refused(str(e)) from None
        return None
    tid = m.group(1)
    lines = body.split("\n")
    spans = _section_spans(lines)
    if _stray_answer_lead(lines, {a for lead, a, _ in spans if lead is not None}) is not None:
        raise Refused("an Answers or Lifts lead that starts no section (glued to the line above it, indented, "
                      "or not written **Answers:** or **Lifts:**)")
    found = {k: [(a, b) for lead, a, b in spans if lead is not None and _section_key(lead) == k] for k in ANSWER_FIELDS}
    if not found["answers"] and not found["lifts"]:
        return None
    for k in ANSWER_FIELDS:
        if len(found[k]) > 1:
            raise Refused(f"two **{k.capitalize()}:** sections")
    for k in ANSWER_FIELDS:
        if found[k] and found[k][0][1] - found[k][0][0] > 1:
            raise Refused(f"the **{k.capitalize()}:** field runs past its line (it is one line)")
    if not found["answers"]:
        raise Refused("a **Lifts:** with no **Answers:**")
    values = {k: _answer_value(lines[found[k][0][0]]) if found[k] else None for k in ANSWER_FIELDS}
    if not parse_answers_value(values["answers"]):
        raise Refused("no answers")
    if values["lifts"] is not None and not parse_answers_value(values["lifts"]):
        raise Refused("no lifts")
    for k in ANSWER_FIELDS:
        for r in BOLD_AT_RE.finditer(values[k] or ""):
            if _section_key(r.group("lead")) in ANSWER_FIELDS:
                raise Refused(f"a field inside the line: **{r.group('lead')}** in the **{k.capitalize()}:** line")
    answers, default, labels = [], None, []
    for k, raw in enumerate(parse_answers_value(values["answers"])):
        label, cons, marked = split_answer(raw)
        if marked and default is not None:
            raise Refused("two answers marked (default)")
        if marked:
            default = k
        bare = not cons and raw.rstrip().endswith(CONSEQUENCE_SEP.rstrip())  # `a —`, for item_file() to refuse
        answers.append(f"{label}{CONSEQUENCE_SEP}{cons}" if cons else f"{label} —" if bare else label)
        labels.append(label)
    lifts = parse_answers_value(values["lifts"]) if values["lifts"] is not None else None
    try:
        with prefixed({_prefix_of(tid)}):  # v4.0: the Context is prose, and names the entry as its heading does
            item_file("x", "2000-01-02", "2000-01-01", None, None, f"{tid} decision (p)", kind="decide",
                      answers=answers, default=default, lifts=lifts,
                      detail={"context": "x", "question": "x?", "recommended": "x"})
    except Refused as e:
        raise Refused(f"as a decide's answers they are refused: {e}") from None
    folded = [" ".join(x.split()).casefold() for x in labels]
    for k, f in enumerate(folded):
        if f in folded[:k]:
            raise Refused(f"two answers with one label: {labels[folded.index(f)]!r} and {labels[k]!r}")
    if lifts is None and "go" not in folded:
        raise Refused(f"no answer lifts (labels read: {', '.join(labels)})")
    return {"answers": answers, "default": default, "lifts": lifts}


def _lifting_labels(got: Mapping) -> list[str]:
    """The labels of ``entry_answers()``'s answers that lift, in the answers' order, each as written."""
    want = {" ".join(x.split()).casefold() for x in (got["lifts"] or ["Go"])}
    return [lbl for lbl in (split_answer(a)[0] for a in got["answers"]) if " ".join(lbl.split()).casefold() in want]


def _sweep_item(cond: str, tid: str, ref: str, gate: str, *, ask: str = "", title: str = "", extra: str = "",
                reask_days: int = SWEEP_REASK_DAYS, context: str = "", own: Mapping | None = None,
                unusable: bool = False, near: str = "") -> dict:
    """One item the sweep files, as ``item_file()``'s arguments (the host adds today, its Due:, session and
    host): {text, context, kind, answers, default, detail, lifts}. A decision's item takes the entry's
    ``**Context:**`` (``context``, v3.3) as its detail block's context, where the entry has one, and (v3.3) the
    entry's own answers (``own``, ``entry_answers()``'s), else `Go | Not yet`; ``unusable`` (the entry's answers
    refused) adds a clause to its context, and ``near`` (v3.6, ``_near_clause()``) ends it, one trailing ``.`` of
    what came before dropped. An entry with neither an Ask nor a title (``ask`` empty, v4.0) is asked as
    ``<ref> waits on <gate>``."""
    kind = SWEEP_KINDS[cond]
    ask = ask or f"{ref} waits on {gate}"
    ctx = f"{ref} {gate}" + (" board " + extra if cond == "audit" else "")
    out: dict = {"text": ask if cond == "uncovered" else _sweep_text(cond, tid, gate, extra), "context": ctx,
                 "kind": kind, "answers": None, "default": None, "detail": None, "lifts": None}
    if cond == "uncovered":
        name = gate[gate.index("(") + 1: -1]
        got = own or {"answers": list(SWEEP_DECISION_ANSWERS), "default": None, "lifts": None}
        labels = [split_answer(a)[0] for a in got["answers"]]
        up = _lifting_labels(got)
        said = f"Only {name} can say: {', '.join(up)} {'lifts' if len(up) == 1 else 'lift'} the gate"
        said += "".join(f", and {lbl} keeps it waiting, asked again in {reask_days} days"
                        for lbl in labels if waiting_only(lbl))
        if any(lbl not in up and not waiting_only(lbl) for lbl in labels):
            said += ", and the other answers leave it standing"
        named = f"{tid} ({title})" if title else tid
        why = context or f"{named} waits on {gate}, and no board item asked for it"
        if unusable:
            why += "; its own answers could not be offered (the ledger check names why)"
        if near:
            why = why.removesuffix(".") + near
        out.update(answers=list(got["answers"]), default=got["default"], lifts=got["lifts"] and list(got["lifts"]),
                   detail={"context": why, "question": ask, "recommended": said})
    elif cond == "impossible":
        out.update(answers=list(SWEEP_IMPOSSIBLE_ANSWERS), lifts=list(SWEEP_EVENT_LIFTS), detail={
            "context": f"The check for {gate} on {tid} says it can no longer happen",
            "question": "Drop the gate, rewrite its check, or drop the entry?",
            "recommended": "Only the person who knows why it waits can say"})
    elif cond == "still":
        out.update(answers=list(SWEEP_STILL_ANSWERS), default=0, lifts=list(SWEEP_EVENT_LIFTS), detail={
            "context": f"{tid} has waited on {gate} for more than its age limit, and its check says not yet",
            "question": "Keep waiting, drop the gate, or rewrite its check?",
            "recommended": f"it is asked again in {reask_days} days"})
    return out


def _in_flight(num: int, open_: Mapping[int, str], gone: Mapping[int, dict], resolve: Resolve | None,
               cross_open: bool, parent_of: Mapping[int, int], parts: Mapping[int, list[int]]) -> list[str]:
    """The ids of open entry ``num``'s Blocked by in flight (v3.5, TD-150's D1), as written, each once at its first
    place: its ``_chain()`` ends ``open`` at an id that is not the entry, one of its descendants or one of its
    ancestors (by number, a local end only), or, with ``cross_open``, ends ``unresolved`` at another repo's id."""
    near, todo = {num}, list(parts.get(num, ()))
    while todo:  # descendants
        n = todo.pop()
        if n not in near:
            near.add(n)
            todo.extend(parts.get(n, ()))
    up = parent_of.get(num)
    while up is not None and up not in near:  # ancestors (a cycle ends the walk)
        near.add(up)
        up = parent_of.get(up)
    out: list[str] = []
    for b in parse_gates(_entries(open_[num])[0]["blocked_raw"])["ids"]:
        if b in out:
            continue
        path, state, _ = _chain(b, set(open_), gone, resolve)
        end = path[-1]
        if (state == "open" and ("#" in end or _num(end) not in near)) or (
                cross_open and state == "unresolved" and "#" in end):
            out.append(b)
    return out


def _deferred(num: int, gate: str, open_: Mapping[int, str], gone: Mapping[int, dict], resolve: Resolve | None,
              cross_open: bool = False, moved: bool = False) -> list[str]:
    """Why open entry ``num``'s ``gate`` (a ``decision (<p>)``, or with ``moved`` (v4.0) a ``step (<p>)``) is deferred (v3.5, TD-150; SPEC *The gate sweep*):
    the entry's own blockers in flight (``_in_flight()``), then, when its ``Part of`` parent is open and carries the
    same gate (``_gate_key()``), the parent's, each written ``<id> (blocks <parent>)`` (D2, one level). Empty: not
    deferred. ``open_`` is the open entries' texts by number, ``gone`` the archived ones' ``_archived_status()``;
    the sweep passes its resolver, the verdict none with ``cross_open`` (D4)."""
    parent_of: dict[int, int] = {}
    heads: dict[int, str] = {}
    parts: dict[int, list[int]] = {}
    for n, text in open_.items():
        e = _entries(text)[0]
        heads[n] = e["id"]
        par, _ = parse_part_of(e["part_of_raw"])
        if par:
            parent_of[n] = _num(par)
            parts.setdefault(_num(par), []).append(n)
    out = _in_flight(num, open_, gone, resolve, cross_open, parent_of, parts)
    p = parent_of.get(num)
    if p is not None and p in open_ and _carried(open_[p], gate, moved) is not None:
        out += [f"{b} (blocks {heads[p]})" for b in _in_flight(p, open_, gone, resolve, cross_open, parent_of, parts)]
    return out


def _near_items(reads: list[dict], num: int, gate: str, parent: int | None, repo: str) -> list[dict]:
    """The near items of entry ``num``'s decision (v3.6, TD-152; SPEC *The gate sweep*): each open item, of any kind
    but ``fyi``, that names the entry by a Context ref (or its parent, with the entry among `Parts:`) and that
    covers() does not find for the gate; neither one about another gate nor the sweep's own for this entry and gate."""
    key = _gate_key(gate)
    found = [id(r) for r in _covers(reads, num, gate, parent, repo)]
    out = []
    for r in reads:
        it = r["item"]
        if r["state"] not in COVER_STATES[:2] or it.kind == "fyi" or id(r) in found:
            continue
        ctx = it.context or ""
        refs = [x.group(0) for x in _ref_re().finditer(ctx)]
        nums = {_ours(x, r["own"], repo) for x in refs}
        if num not in nums and not (parent is not None and parent in nums
                                    and any(_ours(x, r["own"], repo) == num for x in it.parts)):
            continue
        gates = {_gate_key(g.group(0)) for g in CONTEXT_ANY_GATE_RE.finditer(ctx)}
        if len(gates) == 1 and key not in gates:
            continue  # about another gate
        if gates == {key} and len({ref_key(x) for x in refs}) == 1 and _ours(refs[0], r["own"], repo) == num:
            qual = _context_tail(ctx).lower()
            if qual == "lift" or qual.startswith("board ") or (
                    r["head"] is not None and SWEEP_KINDS[r["head"]] == it.kind):
                continue  # the sweep's own
        out.append(r)
    return out


def _near_clause(near: Sequence[dict], board: str, ref: str, gate: str) -> tuple[str, list[list[str]]]:
    """The clause the sweep's decide ends its context with, and the items it names as ``[board, id]`` (v3.6): those
    of ``near`` with an id, each once, by id then board name (bytewise); ``("", [])`` when none has one."""
    named = sorted({(r["item"].id, r["board"]) for r in near if r["item"].id is not None},
                   key=lambda x: (x[0].encode("utf-8"), x[1].encode("utf-8")))
    if not named:
        return "", []
    said = ", ".join(i + (f" on {b}" if b != board else "") for i, b in named)
    head, verb = ("item", "names") if len(named) == 1 else ("items", "name")
    return (f"; {head} {said} also {verb} {ref}, but only an answer here is counted when {gate} is lifted",
            [[b, i] for i, b in named])


def _texts_scoped(fn):
    """``sweep()`` run with the prefixes its entry texts are spelled with."""
    @functools.wraps(fn)
    def run(entries, *args, **kwargs):
        texts = [str(t or "") for t in entries]
        with prefixed(_spelled_names(texts)):
            return fn(texts, *args, **kwargs)
    return run


def _read_entry_texts(entries: Sequence[str]) -> tuple[dict[int, str], dict[int, str], dict[int, str]]:
    """The ledger's and archive's texts read by entry number: ``(texts, raws, open_texts)``, each entry's text with
    its HTML comments dropped, its raw text (which its Ask is read from, v3.3), and the open entries' texts, those
    whose Status is no archived one. Of two copies of a number the ledger's open one is read."""
    texts: dict[int, str] = {}
    open_texts: dict[int, str] = {}
    raws: dict[int, str] = {}
    for t in entries:
        raw = _raw_entry_texts(str(t or ""))
        for tid, body in _entry_texts(str(t or "")).items():
            n = _num(tid)
            if n in open_texts:
                continue  # the ledger's open copy is read over an archived one
            texts[n] = body
            raws[n] = raw.get(tid, body)
            e = _entries(body)[0]
            if first_word(e["fields"].get("status")) not in ARCHIVED_WORDS:
                open_texts[n] = body
    return texts, raws, open_texts


@_texts_scoped
def sweep(entries: Iterable[str], boards: Sequence[Sequence], results: Mapping, today_utc: date | str,
          today_local: date | str, reask_days: int = SWEEP_REASK_DAYS, event_age_days: int = SWEEP_EVENT_AGE_DAYS,
          repo: str = "", *, resolve: Resolve | None = None) -> dict:
    """What one sweep of this repo's ledger does (v2.4, SPEC *The gate sweep*): ``{to_file: {board: [item]},
    to_close: {board: [item id]}, lifts: [{id, gate, kind, evidence}], near: [{id, gate, board, items}]}``, each
    board named as ``covers()`` names it, and ``near`` (v3.6) one record per decide filed whose context names the
    older items that name its entry but whose answer is not counted, ``items`` as ``[board, item id]``. It keeps no state: the boards and the ledger's Log are its state, so a second run over its own
    writes files and closes nothing.

    ``entries`` are this repo's ledger and archive texts (an entry is open unless its Status is an archived
    one); ``boards`` ``[(origin_url, basename, board)]``, each ``board`` a ``Board`` read whole (v3.0), this
    repo's own among them; ``results``
    maps ``(TD-n, event name)`` to a check's outcome (``passed``, ``not yet``, ``impossible``, ``error``) or to
    ``(outcome, evidence)``; ``today_utc`` dates the Log's ages and an ``until``, ``today_local`` the boards'
    ``Decided:`` dates; ``repo`` is this repo's ``origin_path`` (else its basename). Each item filed is
    ``item_file()``'s arguments, the host adding today, its Due:, session and host. ``to_close`` lists ids (an item
    with no id, a v2 line with no readable date, is never in it).

    ``resolve`` (v3.5, keyword-only) is ``pickable()``'s resolver for ``<repo>#TD-n`` items, called only to tell
    whether a blocker of a decision the sweep would otherwise ask is in flight: a decision is deferred, and no
    ``decide`` filed for it, while its entry (or a part's parent carrying the same gate) names a blocker in flight
    (``_deferred()``). One that raises propagates.

    A ledger that declares ``MOVED_MAJOR`` is swept otherwise (v4.0, SPEC *A moved ledger's sweep*,
    ``_moved_sweep()``)."""
    today_u = date.fromisoformat(utc_day(today_utc, "today_utc"))
    if isinstance(today_local, datetime):
        today_local = today_local.date()  # the caller's own civil date: its zone is the caller's
    today_l = date.fromisoformat(_civil_date(today_local.isoformat() if isinstance(today_local, date)
                                             else today_local, "today_local is written"))
    for what, n in (("reask_days", reask_days), ("event_age_days", event_age_days)):
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise Refused(f"{what} is a whole number of days, not {n!r}")
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo):
        raise Refused(f"repo is this repo's origin path (owner/name) or its basename, not {repo!r}")
    own = _own_board(boards, repo)
    if any(format_major(t) >= MOVED_MAJOR for t in entries):
        return _moved_sweep(entries, own, results, today_u, today_l, event_age_days, resolve)
    if own is None:
        raise Refused(f"boards holds no board of {repo}: its own board is where event items go")
    own_name = _board_name(own)
    texts, raws, open_texts = _read_entry_texts(entries)
    known = set(texts)
    reads = _read_boards(boards, repo)
    to_file: dict[str, list[dict]] = {}
    to_close: dict[str, list[str]] = {}
    lifts: list[dict] = []
    near_out: list[dict] = []
    filed: set[tuple] = set()

    def add(board: str, num: int, gate: str, cond: str, item: dict, qual: str = "") -> bool:
        """File ``item`` unless this run already filed its identity (a gate written twice, a lift logged twice);
        whether it was filed."""
        key = (board, num, _gate_key(gate), cond, qual)
        if key in filed:
            return False
        filed.add(key)
        to_file.setdefault(board, []).append(item)
        return True

    def same(r: dict, num: int, gate: str, cond: str, qual: str = "") -> bool:
        return (r["ctx"] == (num, _gate_key(gate), qual) and r["head"] == cond
                and r["item"].kind == SWEEP_KINDS[cond])

    def may_file(num: int, gate: str, cond: str, text: str, qual: str = "") -> bool:
        """§1.2's one filing rule: no item of this identity open or decided on any board read, none answered
        within the re-ask window, and no `kept waiting` line for the gate within it in ``text``, the entry's: empty
        for the `; board <repo>` audit, which no such line holds back."""
        mine = [r for r in reads if same(r, num, gate, cond, qual)]
        if any(r["state"] in ("open", "decided") for r in mine):
            return False
        if any(_answered_within(r, today_l, reask_days) for r in mine):
            return False
        return not _kept_waiting_within(text, gate, today_u, reask_days)

    owing = _answers_owing(reads, open_texts, known, today_l, repo)
    held: set[tuple[int, str]] = set()  # (entry, gate key): not asked again while an answer owes it its lift
    by_name = {_board_name(b): b for b in boards}

    def ref_of(n: int, on_own: bool) -> str:
        tid = _entries(texts[n])[0]["id"] if n in texts else _tid(n)
        return tid if on_own else f"{repo.lower()}#{tid}"

    for (cnum, key), answers in sorted(owing.items()):  # the answers owing a lift, before the entries (v2.7)
        def covered(n: int) -> bool:
            t = texts.get(n, "")
            par, _ = parse_part_of(_entries(t)[0]["part_of_raw"]) if t else (None, None)
            return any(x["state"] in ("open", "decided") for x in _covers(
                reads, n, key, _num(par) if par else None, repo))
        within = [a for a in answers if (today_l - a["date"]).days < reask_days]
        newest = max(a["date"] for a in answers)
        acts = [r for r in reads if _unlifted_act(r, cnum, key)]
        is_open = any(r["state"] in ("open", "decided") for r in acts)
        owed = sorted({n for a in answers for n in a["owed"]})
        todo = [n for n in owed if not covered(n)]
        filing = False
        if within and todo and not is_open and not any(
                (d := _item_date(r["item"])) is not None and d >= newest - timedelta(days=1) for r in acts):
            last = min((a for a in answers if a["date"] == newest), key=lambda a: a["read"]["pick"])
            b = by_name[last["read"]["board"]]
            on_own = b is own
            ref, gate = ref_of(cnum, on_own), last["gate"]
            ids = ", ".join(ref_of(n, on_own) for n in todo)
            day = newest.isoformat()
            recommended = ("Lift it by hand (an `override:` naming the answer); to ask again instead, close this "
                           "and add the question")
            by = ""
            delegated = [a for a in answers if a["read"]["item"].decided_delegate is not None]
            if delegated:  # v3.4: the act follows the newest delegated answer, and recommends its reviewed set
                d_day = max(a["date"] for a in delegated)
                d = min((a for a in delegated if a["date"] == d_day), key=lambda a: a["read"]["pick"])["read"]["item"]
                day = d_day.isoformat()
                by = f" by {d.decided_delegate} for {d.decided_by} ({d.decided_scope})"
                recommended = (f"Lift it with ledger.py set --blocked-by … --by {d.decided_by} --delegate "
                               f"{d.decided_delegate} --scope {d.decided_scope} --answer \"{d.decided[0]}\"; that PR "
                               "goes to review. Not an override, which would record the person's own lift; to ask "
                               "again instead, close this and add the question")
            add(last["read"]["board"], cnum, gate, "unlifted", {
                "text": f"{gate} on {ref} was answered with a lift{by} on {day} but still stands on {ids}: lift it.",
                "context": f"{ref} {gate} lift", "kind": "act", "answers": None, "default": None, "lifts": None,
                "detail": {"context": f"{ref}'s {gate} was answered with a lift{by} on {day}, and the item was closed "
                                      f"as lifted, but the gate was never lifted on {ids}",
                           "question": "Lift the gate by hand, or ask the question again?",
                           "recommended": recommended}}, "lift")
            filing = True
        for a in (answers if is_open or filing else within):
            held.update((n, key) for n in a["owed"])

    gone: dict[int, dict] | None = None
    for num in sorted(open_texts):
        text = open_texts[num]
        e = _entries(text)[0]
        tid = e["id"]
        parent, _ = parse_part_of(e["part_of_raw"])
        pnum = _num(parent) if parent else None
        for gate in gate_items(parse_gates(e["blocked_raw"])):
            if gate.startswith("until "):
                if date.fromisoformat(gate[len("until "):]) <= today_u:
                    lift = {"id": tid, "gate": gate, "kind": "until", "evidence": "date reached"}
                    if lift not in lifts:
                        lifts.append(lift)
                continue
            if gate.startswith("decision "):
                found = _covers(reads, num, gate, pnum, repo)
                if any(r["state"] in ("open", "decided") for r in found):
                    continue
                if any(_answered_within(r, today_l, reask_days) for r in found):
                    continue
                if _kept_waiting_within(text, gate, today_u, reask_days):
                    continue
                if (num, _gate_key(gate)) in held:  # an answer owes its lift (v2.7)
                    continue
                who = gate[gate.index("(") + 1: -1].lower()
                fit = [b for b in boards if who in {p.lower() for p in (board_people(_board_of(b)) or [])}]
                pick = own if own in fit else (min(fit, key=_board_pick_key) if fit else None)
                if pick is None:
                    if may_file(num, gate, "no-board", text):
                        add(own_name, num, gate, "no-board", _sweep_item("no-board", tid, tid, gate))
                    continue
                if gone is None:  # v3.5: the entries the sweep reads as archived, read once
                    gone = _archived_status("\n\n".join(texts[n] for n in sorted(texts) if n not in open_texts))
                if _deferred(num, gate, open_texts, gone, resolve):  # v3.5: a blocker in flight (TD-150)
                    continue
                ref = tid if pick is own else f"{repo.lower()}#{tid}"
                try:  # v3.3: the entry's own answers; the sweep never raises for them
                    mine, unusable = entry_answers(raws.get(num, text)), False
                except Refused:
                    mine, unusable = None, True
                clause, named = _near_clause(_near_items(reads, num, gate, pnum, repo), _board_name(pick), ref, gate)
                if add(_board_name(pick), num, gate, "uncovered", _sweep_item(
                        "uncovered", tid, ref, gate, ask=_entry_ask(raws.get(num, text), e["title"]), title=e["title"],
                        context=_entry_context(text), reask_days=reask_days, own=mine, unusable=unusable,
                        near=clause)) and named:
                    near_out.append({"id": tid, "gate": gate, "board": _board_name(pick), "items": named})
                continue
            name = gate[len("event ("): -1]
            got, evidence = _outcome(results, tid, name)
            if got == "passed":
                lift = {"id": tid, "gate": gate, "kind": "event", "evidence": evidence}
                if lift not in lifts:  # an event written twice lifts once
                    lifts.append(lift)
                continue
            cond = {"error": "broken", "impossible": "impossible"}.get(got or "")
            if cond is None and got == "not yet":
                try:
                    age = gate_age(text, gate)
                except Refused:
                    age = None
                cond = "still" if age is not None and (today_u - age).days > event_age_days else None
            if cond and may_file(num, gate, cond, text):
                add(own_name, num, gate, cond, _sweep_item(cond, tid, tid, gate, reask_days=reask_days))
        for rec in _log(text):  # the `; board <repo>` audit: a cross-repo lift whose board shows no answer
            if rec["kind"] != "gate-lifted" or not rec.get("suffix", "").startswith("; board "):
                continue
            there = rec["suffix"][len("; board "):]
            if _audit_satisfied(reads, boards, there, repo, tid):
                continue
            gate = rec["gate"]
            if may_file(num, gate, "audit", "", f"board {there.lower()}"):
                add(own_name, num, gate, "audit", _sweep_item("audit", tid, tid, gate, extra=there),
                    f"board {there.lower()}")

    for r in reads:
        if r["state"] not in ("open", "decided") or r["ctx"] is None:
            continue
        if r["item"].id is None:
            continue  # no id: the sweep leaves it for a person, as a line it cannot name (v3.0)
        if _sweep_closes(r, reads, boards, results, open_texts, texts, known, repo, set(owing)):
            keys = to_close.setdefault(r["board"], [])
            k = r["item"].id
            if k not in keys:
                keys.append(k)
    return {"to_file": to_file, "to_close": to_close, "lifts": lifts, "near": near_out}


# What is wrong with a gate the sweep files an entry about (v4.0): the entry's title and what its Why says of it.
CHECK_WRONG = {
    "broken": ("A check that another entry waits on is broken", "its check is broken"),
    "impossible": ("A check that another entry waits on can no longer pass", "its check can no longer pass"),
    "waited": ("A check has held another entry for a long time", "its check has still not passed"),
    "unwritten": ("A finished wait could not be lifted", "lifting it could not be written"),
}
NOTE_DAYS = 30  # a moved board's note is archived from this many days after it was added
CHECK_DONE = "{tid} waits on a check that can pass, on the person, or on neither."
CHECK_FIX = "Repair the check, drop the gate, or ask the person on {tid}."
# `unwritten`: the check passed already, so what is left to do is the lift
UNWRITTEN_DONE = "{tid} no longer waits on `{gate}`, or waits on the person."
UNWRITTEN_FIX = "Mend what refused the lift and lift the gate, or ask the person on {tid}."


def check_build(entry_text: str, gate: str, wrong: str, *, evidence: str | None = None) -> dict:
    """The ``Kind: build`` entry the gate sweep files about ``gate`` on one open entry (v4.0, SPEC *A moved
    ledger's sweep*): ``{id, gate, wrong, evidence, title, why, fix, done_when}``, ``id`` the waiting entry's.
    ``wrong`` is a key of ``CHECK_WRONG``; ``evidence`` is the caller's words for what it read, or None."""
    if wrong not in CHECK_WRONG:
        raise Refused(f"what is wrong with a gate is one of {', '.join(CHECK_WRONG)}, not {wrong!r}")
    e = _entries(entry_text)[0]
    title, said = CHECK_WRONG[wrong]
    # free text from a failed check, an error page say: an HTML comment opened in it would be refused or hide it
    evidence = " ".join(str(evidence or "").split()).replace("<!--", "<! --") or None
    named = f' ("{e["title"]}")' if e["title"] else ""
    why = f"{e['id']}{named} waits on `{gate}`, and {said}."
    if evidence:
        why += f" What the sweep read: {evidence}"
    fix, done = (UNWRITTEN_FIX, UNWRITTEN_DONE) if wrong == "unwritten" else (CHECK_FIX, CHECK_DONE)
    return {"id": e["id"], "gate": gate, "wrong": wrong, "evidence": evidence, "title": title, "why": why,
            "fix": fix.format(tid=e["id"]), "done_when": done.format(tid=e["id"], gate=gate)}


def check_filed(entry_text: str, gate: str) -> list[str]:
    """The ids the sweep has filed an entry under about ``gate``, from the waiting entry's Log, oldest first."""
    key = _gate_key(gate)
    return [r["entry"] for r in _log(entry_text) if r["kind"] == "check-filed" and _gate_key(r["gate"]) == key]


def log_check_filed(entry_text: str, gate: str, filed: str, by: str, today: date | str) -> str:
    """The waiting entry with ``check filed: <gate> — by <by>; <filed>`` appended to its Log."""
    day = utc_day(today, "today")
    line = f"check filed: {gate} — by {by}; {filed}"
    return _rewritten(entry_text, "check filed", {}, None, [line], day)


def _filed_standing(filed: str, waiting: int, open_nums: set[int], gone: Mapping[int, dict],
                    resolve: Resolve | None) -> bool:
    """Whether an entry the sweep filed is still to be done: its ``_chain()`` ends ``open``, and not at the waiting
    entry itself, whose being open says nothing about the work."""
    path, state, _ = _chain(filed, open_nums, gone, resolve)
    return state == "open" and ("#" in path[-1] or _num(path[-1]) != waiting)


def open_check_entry(entries: Iterable[str], entry_text: str, gate: str) -> str | None:
    """The id of an entry the sweep filed about ``gate`` that is still open (a Superseded one followed to its
    successor), or None: while one is, no second is filed. ``entries`` as ``sweep()`` takes them."""
    texts, _, open_texts = _read_entry_texts([_placeheld(str(t or ""))[0] for t in entries])
    gone = _archived_status("\n\n".join(texts[n] for n in sorted(texts) if n not in open_texts))
    waiting = _num(_entries(entry_text)[0]["id"])
    for tid in check_filed(entry_text, gate):
        if _filed_standing(tid, waiting, set(open_texts), gone, None):
            return tid
    return None


def _moved_sweep(entries: Sequence[str], own: Sequence | None, results: Mapping, today_u: date, today_l: date,
                 event_age_days: int, resolve: Resolve | None) -> dict:
    """``sweep()`` of a ledger that declares ``MOVED_MAJOR`` (v4.0, SPEC *A moved ledger's sweep*): ``{to_file,
    to_close, lifts, near, builds, unnumbered}``. No item is filed and no decision is looked at: ``to_close`` holds
    this repo's board's old notes, ``builds`` the ``check_build()`` records of the gates a session has to see to,
    ``unnumbered`` the files that wait for a number."""
    held, files = [], {}
    for t in entries:
        t, found = _placeheld(t)
        held.append(t)
        files.update(found)
    texts, _, open_texts = _read_entry_texts(held)
    stand_ins = {_num(s): f for s, f in files.items()}
    gone = _archived_status("\n\n".join(texts[n] for n in sorted(texts) if n not in open_texts))
    lifts: list[dict] = []
    builds: list[dict] = []
    for num in sorted(n for n in open_texts if n not in stand_ins):
        text = open_texts[num]
        e = _entries(text)[0]
        tid = e["id"]
        g = parse_gates(e["blocked_raw"], moved=True)
        asked = bool(g["decisions"] or g["steps"])  # with the person: a session has seen to it
        seen: set[str] = set()
        for gate in gate_items(g):
            key = _gate_key(gate)
            if key in seen or not (gate.startswith("until ") or gate.startswith("event (")):
                continue
            seen.add(key)
            if gate.startswith("until "):
                if date.fromisoformat(gate[len("until "):]) <= today_u:
                    lifts.append({"id": tid, "gate": gate, "kind": "until", "evidence": "date reached"})
                continue
            got, read = _outcome(results, tid, gate[len("event ("): -1])
            if got == "passed":
                lifts.append({"id": tid, "gate": gate, "kind": "event", "evidence": read})
                continue
            if got in ("error", "impossible"):
                wrong, evidence = {"error": "broken"}.get(got, got), read
            else:  # `not yet`, or no outcome, which nothing else would ever say
                try:
                    since = gate_age(text, gate)
                except Refused:
                    since = None
                # the wait is counted anew from the day an entry was last filed about it
                last = _log_dates(text, "check-filed", key)
                if since is None or (today_u - max([since, *last])).days < event_age_days:
                    continue
                wrong, evidence = "waited", read
            if asked:
                continue
            if any(_filed_standing(f, num, set(open_texts), gone, resolve) for f in check_filed(text, gate)):
                continue
            builds.append(check_build(text, gate, wrong, evidence=evidence))
    notes: list[str] = []
    if own is not None:
        for it in _board_of(own).items:
            day = _item_date(it)
            if it.kind == "fyi" and it.id is not None and day is not None and (today_l - day).days >= NOTE_DAYS:
                notes.append(it.id)
    return {"to_file": {}, "to_close": {_board_name(own): notes} if notes else {}, "lifts": lifts, "near": [],
            "builds": builds, "unnumbered": sorted(files.values())}


def _audit_satisfied(reads: list[dict], boards: Sequence[Sequence], there: str, repo: str, tid: str) -> bool:
    """Whether the board a `; board <repo>` Log line names holds, open, closed or archived, an item with a
    ``Decided:`` whose Context names ``<this repo>#TD-n``, one that board declares no answer aside (v4.0, TD-345). A
    board not read holds nothing."""
    named = _own_board(boards, there)
    if named is None:
        return False
    name = _board_name(named)
    want = f"{repo.lower()}#{tid}"
    for r in reads:
        if r["board"] != name or r["state"] not in ("decided", "closed-decided"):
            continue
        ref, _ = _item_gate(r["item"])
        if ref is not None and ref_key(ref) == want:
            return True
    return False


def _sweep_closes(r: dict, reads: list[dict], boards: Sequence[Sequence], results: Mapping,
                  open_texts: Mapping[int, str], texts: Mapping[int, str], known: set[int], repo: str,
                  owing: set[tuple[int, str]] = frozenset()) -> bool:
    """The close rule (SPEC *The gate sweep*): whether the sweep closes one open item about this repo's entry.
    ``owing`` holds each (entry, gate key) an answer still owes a lift (v2.7).

    A sweep fixture holds each condition but the ones marked *implied*, which something else here always backs."""
    it, (num, gate_key, qual) = r["item"], r["ctx"]
    _, gate = _item_gate(it)
    if r["state"] == "decided" and not waiting_only(it.decided[0]) and not _lifting(it.decided[0], it.lifts, it.answers):
        return False  # a work order waits for whoever acts on it
    if qual.startswith("board "):
        if num not in known:
            return False  # an entry in neither the ledger nor the archive: its item is left for a person
        if r["head"] != "audit" or it.kind != "act" or not r["own"]:
            return False
        there = qual[len("board "):]
        tid = _entries(texts[num])[0]["id"] if num in texts else _tid(num)  # implied: ``known`` is ``texts``' numbers
        lines = [x for x in _log(texts.get(num, "")) if x["kind"] == "gate-lifted"
                 and _gate_key(x["gate"]) == gate_key and x.get("suffix", "").lower() == f"; board {there}"]
        return not lines or _audit_satisfied(reads, boards, there, repo, tid)
    if qual not in ("", "lift"):
        return False
    gone = _gone(num, gate, it.parts, r["own"], repo, open_texts, known)
    if gone is None:
        return False
    head = r["head"]
    if head == "unlifted" and it.kind == "act" and qual == "lift":
        return (num, gate_key) not in owing  # the answer's act closes once nothing is owed (v2.7)
    if qual == "lift":
        return gone
    if head == "no-board" and it.kind == "act":
        text = texts.get(num, "")  # never empty ("if text" is implied): ``_gone()`` found the entry known
        parent, _ = parse_part_of(_entries(text)[0]["part_of_raw"]) if text else (None, None)
        covered = any(x["state"] in ("open", "decided") for x in _covers(
            reads, num, gate, _num(parent) if parent else None, repo))
        return gone or covered
    tid = _entries(texts[num])[0]["id"]
    # the "event (" test is implied: no check's name is what the slice leaves of a decision gate
    got = _outcome(results, tid, gate[len("event ("): -1])[0] if gate.startswith("event (") else None
    if head == "broken" and it.kind == "act":
        return gone or (got is not None and got != "error")
    if head == "still" and it.kind == "decide":
        return gone or got == "impossible"
    if it.kind == "decide":
        return gone
    return False


# ---------------------------------------------------------------------------------------------
# The merge gate's verdicts (v2.4): the lift-PR verdict, the tripwire and the coverage check
# ---------------------------------------------------------------------------------------------

BOARD_DIR = "docs/user_attention"  # the paths a tree is read at (SPEC *The merge gate's verdicts*): a v3 board
BOARD_V2_PATH = "docs/user_attention.md"  # a v2 board, in a tree with no file under BOARD_DIR (v3.0: BOARD_PATH)
BOARD_V2_ARCHIVE_PATH = "docs/user_attention_archive.md"  # its archive (v3.0: BOARD_ARCHIVE_PATH)
LEDGER_DIR = "docs/ledger"  # a v2 ledger; a tree with no file under it holds a v1 ledger at LEDGER_V1_PATH
LEDGER_V1_PATH = "docs/technical_debt.md"
LEDGER_V1_ARCHIVE_PATH = "docs/technical_debt_archive.md"
COVERING = ("open", "decided")  # the covers() states that cover


def _tree_ls(tree: Mapping[str, str]) -> Ls:
    """A tree's ``ls`` (v3.0, TD-092's D6): the names directly under ``path``, each subdirectory once as
    ``<name>/``, sorted; None when no path of the tree lies under it."""
    def ls(path: str) -> list[str] | None:
        pre = path.rstrip("/") + "/"
        under = [k[len(pre):] for k in tree if k.startswith(pre)]
        names = {x.split("/", 1)[0] + "/" if "/" in x else x for x in under if x}
        return sorted(names) if under else None
    return ls


def _tree_ledger(tree: Mapping[str, str]) -> tuple[dict[int, str], dict[int, str], bool]:
    """(each open entry's text, each archived entry's text, both by number, and whether the ledger is v2) of
    the ledger a tree holds. An entry the ledger's text holds with an archived Status counts as archived."""
    ls = _tree_ls(tree)
    v2 = ls(LEDGER_DIR) is not None
    led, arch = load(LEDGER_DIR if v2 else LEDGER_V1_PATH, ls, lambda p: tree.get(p))
    open_t: dict[int, str] = {}
    closed_t: dict[int, str] = {}
    for tid, body in _entry_texts(arch).items():
        closed_t.setdefault(_num(tid), body)
    for tid, body in _entry_texts(led).items():
        e = _entries(body)[0]
        (closed_t if first_word(e["fields"].get("status")) in ARCHIVED_WORDS else open_t).setdefault(_num(tid), body)
    return open_t, closed_t, v2


def _tree_ledger_by_place(tree: Mapping[str, str]) -> tuple[dict[int, str], dict[int, str]]:
    """(each text the ledger's directory holds, whatever its Status; each id only its archive holds, as its
    heading spells it), both by number, of the v2 ledger a tree holds: archived by which text holds the heading,
    as load() splits them (SPEC *The ledger as a directory*), not by Status as _tree_ledger() does (v2.6)."""
    led, arch = load(LEDGER_DIR, _tree_ls(tree), lambda p: tree.get(p))
    here: dict[int, str] = {}
    for tid, body in _entry_texts(led).items():
        here.setdefault(_num(tid), body)
    gone: dict[int, str] = {}
    for tid in _entry_texts(arch):
        if _num(tid) not in here:
            gone.setdefault(_num(tid), tid)
    return here, gone


def _tree_board_path(tree: Mapping[str, str]) -> str:
    """Where a tree's board is read (v3.0, SPEC *The merge gate's verdicts*): ``BOARD_DIR`` when the tree holds a
    file under it, else ``BOARD_V2_PATH``, the one rule the verdicts share."""
    pre = BOARD_DIR + "/"
    return BOARD_DIR if any(k.startswith(pre) for k in tree) else BOARD_V2_PATH


def _tree_load(tree: Mapping[str, str]) -> Board:
    """This repo's own board read from a tree through ``load_board()``, whole (v3.0): ``form`` ``"dir"`` for a v3
    board, ``"file"`` for a v2 one, None for none (a stub with no directory included)."""
    return load_board(_tree_board_path(tree), _tree_ls(tree), lambda p: tree.get(p))


def _tree_board(tree: Mapping[str, str], repo: str) -> tuple[str, str, Board]:
    """This repo's own board as the sweep's board triple, ``(origin_url, basename, Board)``, read from a tree."""
    return ("", repo, _tree_load(tree))


def _ident(it: BoardItem) -> tuple[str, str]:
    """How the verdicts match an item across the base and the head (v3.0): by its id, and an undated v2 item (id
    None) by ``item_key()`` of its line, its indent kept."""
    return ("id", it.id) if it.id is not None else ("key", item_key(it.raw))


def _check_repo(repo: object) -> None:
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo):
        raise Refused(f"repo is this repo's origin path (owner/name) or its basename, not {repo!r}")


def _decisions(text: str | None) -> list[str]:
    """The ``decision (<p>)`` gates the open entry ``text`` carries, as it writes them."""
    if not text or not _entries(text):
        return []
    return [g for g in gate_items(parse_gates(_entries(text)[0]["blocked_raw"])) if GATE_DECISION_RE.match(g)]


def _new_log(base: str | None, head: str) -> list[dict]:
    """The head's Log lines the base did not have (compared as written, each once)."""
    seen: dict[tuple, int] = {}
    for r in log_lines(base) if base else []:
        seen[(r["date"], r["text"])] = seen.get((r["date"], r["text"]), 0) + 1
    out = []
    for r in log_lines(head):
        k = (r["date"], r["text"])
        if seen.get(k):
            seen[k] -= 1
        else:
            out.append(r)
    return out


def _answer_of(it: BoardItem, not_answers: Sequence[str] | None = None) -> tuple | None:
    """An item's answer as the tripwire compares it (v3.4): the answer, who it counts as, and its delegate and
    scope, so a change of the delegate alone is a change of the answer; None when it has none, or (v4.0, TD-341)
    when its `Decided:` label is one of ``not_answers`` (board_not_answers()'s)."""
    if it.decided is None or not_an_answer(it.decided[0], not_answers):
        return None
    return it.decided, it.decided_by, it.decided_delegate, it.decided_scope


def _moved_answer(it: BoardItem, hit: BoardItem, base_tree: Mapping[str, str], moved: Mapping[str, str],
                  not_answers: Sequence[str] | None = None) -> list[tuple | None]:
    """The base item ``it``'s answer in each form the tripwire accepts as unchanged at its head counterpart ``hit``
    (v4.0): as written, and relinked by ``relink()``, as a close may have rewritten it or left it (a v3.x writer or a
    close by hand repoints no link). Where the head moved the item (a close), the relinked forms are read from the
    base file with the head's `Closed:` added (``edit_item()``'s done, with its date and why) and then relinked whole
    for the head's path, once with the item's own move alone and once with every move, since the close relinks the
    whole file, its `Closed:` included: a code span runs across header lines, so that line can leave a link in the
    `Decided:` as written. ``moved`` maps the path of every item the diff moves to its new one, since a close also
    points the links to its item in the other items' files there. ``not_answers`` is passed to ``_answer_of()``
    (v4.0, TD-341), so a base `Decided:` the board declares no answer is None here too."""
    answers = [_answer_of(it, not_answers)]
    text = base_tree.get(f"{BOARD_DIR}/{it.path}") if it.path and hit.path and moved else None
    if text is None:
        return answers
    if it.path != hit.path and hit.closed is not None and hit.closed[0] is not None:
        try:
            text = edit_item(text, "done", why=hit.closed[1], today=hit.closed[0])
        except (Refused, ValueError):
            pass
    own = {it.path: hit.path} if it.path != hit.path else {}
    for moves in (own, moved):
        written = parse_item(relink(text, it.path.rpartition("/")[0], hit.path.rpartition("/")[0], moves), it.path)
        if written is not None:
            answers.append(_answer_of(written, not_answers))
    return answers


def _answer_unchanged(it: BoardItem, hit: BoardItem, base_tree: Mapping[str, str], head_tree: Mapping[str, str],
                      moved: Mapping[str, str], not_answers: Sequence[str] | None = None) -> bool:
    """Whether the head item ``hit``'s answer is the base item ``it``'s (v4.0): one of ``_moved_answer()``'s forms,
    as the head writes it or with its file's links to the items the diff moves pointed at their new paths too, so an
    answer with one such link repointed and another left is no new one."""
    forms = _moved_answer(it, hit, base_tree, moved, not_answers)
    if _answer_of(hit, not_answers) in forms:
        return True
    text = head_tree.get(f"{BOARD_DIR}/{hit.path}") if hit.path and moved else None
    if text is None:
        return False
    here = hit.path.rpartition("/")[0]
    written = parse_item(relink(text, here, here, moved), hit.path)
    return written is not None and _answer_of(written, not_answers) in forms


def _covering_ids(*covering: Sequence[tuple[BoardItem, str]]) -> str:
    """The ids of the covering items two tripwire flags name (v3.6, SPEC *The merge gate's verdicts*): each once,
    in id order (bytewise), joined by ``, ``; an item with no id is left out, so ``""`` when every one lacks one."""
    ids = {it.id for cov in covering for it, _ in cov if it.id is not None}
    return ", ".join(sorted(ids, key=lambda i: i.encode("utf-8")))


def _no_board_item_words(cov_b: Sequence[tuple[BoardItem, str]], cov_h: Sequence[tuple[BoardItem, str]],
                         h_by: Mapping[tuple[str, str], Sequence[BoardItem]], gained: bool,
                         not_answers: Sequence[str] | None) -> str:
    """What ``tripwire-no-board-item`` says after ``with no board item, but `` (v4.0, TD-391, SPEC *The merge gate's
    verdicts*), chosen by the covering items' state at the head, the first case that fits any item: the advice to
    answer an item is given only while one is there to answer, and (TD-392) after the lift already logged is taken
    back, since answering writes no new lift line once the gate is gone. ``gained`` is whether an item covering at
    the base gained its answer in the diff."""
    take_back = "take back the lift (remove its Log line and put the gate back in Blocked by)"
    unanswered = {_ident(it) for it, _ in cov_h if _answer_of(it, not_answers) is None}
    if unanswered:
        asks = "an open item on this repo's board asks it"
        if unanswered & {_ident(it) for it, _ in cov_b if _answer_of(it, not_answers) is None}:
            return (f"{asks} — {take_back}, then decide the item the base holds unanswered, which logs the lift "
                    "with no suffix")
        return (f"{asks}, and no item the base holds unanswered still does — {take_back}, and first merge what "
                "makes that item cover the gate (the item, or a change to it, to this entry or to People:): the pull "
                "request that then decides the item lifts the gate")
    if gained:
        return ("an item on this repo's board that asks it already holds an answer, and a later question on the same "
                f"gate takes an item of its own — {take_back}, add an item for the new question, then decide it, "
                "which logs the lift with no suffix")
    if any(_answer_of(it, not_answers) is None
           and any(hit.closed is not None and _answer_of(hit, not_answers) is None for hit in h_by.get(_ident(it), []))
           for it, _ in cov_b):
        return ("an item on this repo's board that asks it was closed in this diff with no answer — undo the close, "
                f"{take_back}, then decide that item")
    if any(_answer_of(it, not_answers) is not None for it, _ in cov_b):
        return (f"an item on this repo's board that asks it already held its answer at the base — {take_back}, and "
                "merge an item for the new question to the board first: the pull request that then decides that item "
                "lifts the gate")
    if cov_b:
        return "an item on this repo's board asked it at the base"
    return "an item on this repo's board covers it"


# ---------------------------------------------------------------------------------------------
# The merge check of a moved ledger (v4.0, SPEC *The merge check of a moved ledger*)
# ---------------------------------------------------------------------------------------------


class _Tree(NamedTuple):
    """One tree's ledger as the moved merge check reads it, each entry by number, one with no number yet under its
    stand-in id's."""
    major: int
    readme: str
    live: dict[int, str]
    closed: dict[int, str]
    files: dict[str, str]  # {stand-in id: its file}, what a flag names such an entry by


def _moved_tree(tree: Mapping[str, str]) -> _Tree:
    readme = tree.get(f"{LEDGER_DIR}/{LEDGER_README}", "")
    v2 = _tree_ls(tree)(LEDGER_DIR) is not None
    led, arch = load(LEDGER_DIR if v2 else LEDGER_V1_PATH, _tree_ls(tree), lambda p: tree.get(p))
    open_t: dict[int, str] = {}
    closed_t: dict[int, str] = {}
    for tid, body in _entry_texts(arch).items():
        closed_t.setdefault(_num(tid), body)
    led_held, files = _placeheld(led)
    for tid, body in _entry_texts(led_held).items():
        e = _entries(body)[0]
        (closed_t if first_word(e["fields"].get("status")) in ARCHIVED_WORDS else open_t).setdefault(_num(tid), body)
    return _Tree(format_major(readme if v2 else led), readme, open_t, closed_t, files)


def _by_file(found: Sequence[tuple[str, str]], *trees: _Tree) -> list[tuple[str, str]]:
    """``found`` with each entry with no number yet named by its file: nobody can look a stand-in id up."""
    out = list(found)
    for tree in trees:
        for stand_in, file in tree.files.items():
            out = [(kind, words.replace(stand_in, file)) for kind, words in out]
    return out


def _record(text: str) -> dict:
    return _entries(text)[0]


def _gates_of(text: str | None) -> list[tuple[str, str, str]]:
    """``(kind, person, gate)`` for each person's gate of one entry, a gate written twice once."""
    if not text or not _entries(text):
        return []
    g = parse_gates(_record(text)["blocked_raw"], moved=True)
    out: dict[str, tuple[str, str, str]] = {}
    for kind, who in [("decision", w) for w in g["decisions"]] + [("step", w) for w in g["steps"]]:
        gate = f"{kind} ({who})"
        out.setdefault(_gate_key(gate), (kind, who, gate))
    return list(out.values())


def _holds(text: str | None, gate: str) -> bool:
    return _carried(text, gate, moved=True) is not None


def _cover_of(tree: _Tree, text: str, who: str) -> str | None:
    """The text of the open entry whose ``**Covers:**`` names the entry ``text`` for ``who``'s decision, or None."""
    e = _record(text)
    parent, _ = parse_part_of(e["part_of_raw"])
    above = tree.live.get(_num(parent)) if parent and "#" not in parent else None
    if above is None:
        return None
    top = _record(above)
    return above if _covered(e["id"], who, top, {top["id"]: above}) else None


def _twin(num: int, text: str, other: Mapping[int, str], mine: _Tree) -> str | None:
    """The entry of ``other`` that is ``text`` under another number (a number given, a renumber): one ``mine`` does
    not hold, with its title and every Log line of its gates."""
    title = _record(text)["title"]

    def lines(t: str) -> set[tuple]:
        return {(r["date"], r["text"]) for r in log_lines(t) if r["kind"].startswith(("gate-", "asked-", "answered"))}
    for n, t in sorted(other.items()):
        if n != num and n not in mine.live and n not in mine.closed and _record(t)["title"] == title \
                and lines(text) <= lines(t):
            return t
    return None


def _dir_of(path: str) -> str:
    return path.rpartition("/")[0]


def _move_lines(lines: Sequence[dict], tid_path: str, archived: str) -> set[tuple]:
    """The Log lines as written, and as an archive's move rewrites their relative links."""
    out = set()
    for r in lines:
        out.add((r["date"], r["text"]))
        out.add((r["date"], relink(r["text"], _dir_of(tid_path), _dir_of(archived), {tid_path: archived})))
    return out


def _act_missing(base_text: str, made: str, head_text: str, archived: bool) -> str | None:
    """What of the write that made ``made`` of ``base_text`` the head's entry ``head_text`` lacks, or None
    (SPEC *The person's own road*): each Log line it added, and each header field and section it wrote or took off,
    but its ``Blocked by``, which the gate's removal is judged by. What else the head changes is the review's."""
    e = _record(made)
    name = f"{e['id']}.md"
    here, there = f"{LEDGER_DIR}/{name}", f"{LEDGER_DIR}/{LEDGER_ARCHIVE}/{name}"
    had = _move_lines(_new_log(base_text, head_text), here, there)
    for r in _new_log(base_text, made):
        forms = _move_lines([r], here, there)
        if not forms & had:
            return f"the Log line {r['text']!r}"
    asked_anew = bool(_gates_of(head_text)) and not archived
    was, want, got = _record(base_text)["fields"], e["fields"], _record(head_text)["fields"]
    for key in sorted({*was, *want}):
        if key == "blocked by" or was.get(key) == want.get(key):
            continue
        if asked_anew and key in ("due", "asks again", "doer", "scope"):
            continue  # a gate the head writes anew carries its own
        if got.get(key) != want.get(key):
            return f"the {key} field as that write leaves it"
    before, after, now = _sections_of(base_text), _sections_of(made), _sections_of(head_text)
    for key in sorted({*before, *after}):
        if key == "log" or before.get(key) == after.get(key) or (asked_anew and key in dict(GATE_SECTIONS)):
            continue
        said = after.get(key)
        if archived and said is not None:
            said = [relink(w, LEDGER_DIR, f"{LEDGER_DIR}/{LEDGER_ARCHIVE}", {here: there}) for w in said]
        if now.get(key) not in (after.get(key), said):
            return f"the {key} section as that write leaves it"
    return None


def _open_part_of(tree: _Tree, num: int) -> bool:
    for text in tree.live.values():
        parent, _ = parse_part_of(_record(text)["part_of_raw"])
        if parent and "#" not in parent and _num(parent) == num:
            return True
    return False


def _parts_texts(tree: _Tree, num: int) -> list[str]:
    out = []
    for _, text in sorted(tree.live.items()):
        parent, _ = parse_part_of(_record(text)["part_of_raw"])
        if parent and "#" not in parent and _num(parent) == num:
            out.append(text)
    return out


def _person_road(base: _Tree, head: _Tree, num: int, gate: str, rec: Mapping,
                 only: int | None = None) -> str | None:
    """Why the lift the head logs as ``rec`` on entry ``num`` is not the person's own write made again from the
    base, or None: a press, **Done…**, ``ledger.py answer`` or a delegate's answer under the base's grant, by the
    writer of that act (``answer_entry()``, ``done_entry()``, with ``covered_writes()``). Of the covered parts'
    writes each is looked for, or with ``only`` that part's alone."""
    text = base.live[num]
    head_text = head.live.get(num, head.closed.get(num))
    archived = num not in head.live
    above = parse_part_of(_record(text)["part_of_raw"])[0]
    parent = base.live.get(_num(above)) if above and "#" not in above else None
    day, label, by = rec["date"], rec.get("label", ""), rec["by"]
    closing = next((r["why"] for r in reversed(_new_log(text, head_text)) if r["kind"] == "archived"), "")
    try:
        if closing.startswith("closed by ") and (label == "done" or label.startswith("done — ")):
            who = closing[len("closed by "):].partition(" — ")[0]
            session = who.removeprefix("the person's session ")
            made, why = done_entry(text, base.readme, today=day, words=label.partition(" — ")[2] or None,
                                   parent=parent, **({"by": who} if session == who else {"session": session}))
            archive: dict | None = {"why": why, "pointer": why}
            if _open_part_of(base, num):
                return "Done… is refused on an entry with an open part"
        else:
            made, got = answer_entry(text, base.readme, label, by, today=day, gate=gate,
                                     delegate=rec.get("delegate"), parent=parent)
            if got["outcome"] != "lifted":
                return f"{label!r} is no answer that lifts {gate}"
            done = got["last"] and not _open_part_of(base, num) and not _gates_of(made)
            archive = {"why": f"last step done — by {by}"} if done else None
        parts = _parts_texts(base, num)
        written, _ = covered_writes(text, base.readme, made, parts, today=day) if archive is None else ({}, [])
        if archive is not None:
            made = edit_entry(made, "archive", today=day, as_is=True, **archive)
    except (Refused, ValueError) as e:
        return f"the writer refuses it: {e}"
    if head_text is None:
        return "the entry is gone from the ledger and its archive"
    if archive is not None and not archived:
        return "the write archives the entry, and the head leaves it open"
    if missing := _act_missing(text, made, head_text, archived):
        return f"the head lacks {missing}"
    for part in parts:
        pid = _record(part)["id"]
        if pid not in written or (only is not None and _num(pid) != only):
            continue
        now = head.live.get(_num(pid), head.closed.get(_num(pid)))
        if now is None or (missing := _act_missing(part, written[pid], now, _num(pid) not in head.live)):
            return f"covered part {pid} lacks {missing or 'its file'}"
    return None


def _replaced_unlisted(base: _Tree, head: _Tree, num: int, person: str) -> bool:
    """Whether ``person``, whom the base's ``People:`` does not list, gave way on entry ``num`` to a gate the base's
    entry did not hold, of one the head's lists."""
    was = {p.lower() for p in ledger_people(base.readme) or []}
    now = {p.lower() for p in ledger_people(head.readme) or []}
    return person.lower() not in was and any(
        who.lower() in now and not _holds(base.live[num], gate) for _, who, gate in _gates_of(head.live.get(num)))


def _account(base: _Tree, head: _Tree, num: int, kind: str, person: str, gate: str) -> tuple[str, str] | None:
    """Why the person's gate that entry ``num`` loses in the head is not accounted for, as ``(kind, sentence)``,
    or None (SPEC *A gate that goes away*)."""
    text = base.live[num]
    tid = _record(text)["id"]
    head_text = head.live.get(num, head.closed.get(num))
    if head_text is None:
        if (there := _twin(num, text, {**head.closed, **head.live}, base)) is not None and _holds(there, gate):
            return None
    elif (above := _cover_of(base, text, person) if kind == "decision" else None) is not None:
        return _covered_account(base, head, num, person, gate, above)
    new = _new_log(text, head_text) if head_text else []
    key = _gate_key(gate)
    took = next((r for r in reversed(new) if _gate_key(r.get("gate", "")) == key and r["kind"] in
                 ("gate-applied", "gate-found-done", "gate-lifted")), None)
    declared_off = ledger_not_answers(base.readme)
    said = answer_standing(text, gate, declared_off)
    answered = said is not None and not _answers_nothing(said["words"], declared_off)
    took_kind = took["kind"] if took else None
    if answered and head_text is not None and num not in head.live:
        return None  # the archive ends a gate the person has answered
    if took_kind == "gate-applied":
        if answered or _replaced_unlisted(base, head, num, person):
            return None
        return ("tripwire-applied", f"{tid} takes {gate} off as gate applied, and no answer of the person's stood on "
                "it at the base" + ("" if said is None else f" but {said['words']!r}, which answers nothing"))
    if took_kind == "gate-found-done":
        sections = _sections_of(text)
        written = _gate_written(text, _record(text), kind)
        if kind == "step" and not (written["look"] or "answers" in sections or "lifts" in sections):
            return None
        return ("tripwire-found", f"{tid} takes {gate} off as found done: only a plain step is found done, and "
                f"this is a {'question' if kind == 'decision' else 'look'}")
    if took_kind == "gate-lifted" and took.get("via") == "answer":
        why = _person_road(base, head, num, gate, took)
        return None if why is None else ("tripwire-road", f"{tid} lifts {gate}, and not by the person's own write: "
                                         f"{why}")
    where = "is archived with" if head_text is not None and num not in head.live else "drops"
    return ("tripwire-unanswered", f"{tid} {where} {gate} with no answer logged — a person's gate goes by their own "
            "answer, by gate applied once they have answered, or a plain step by gate found done")


def _covered_account(base: _Tree, head: _Tree, num: int, person: str, gate: str, above: str) -> tuple[str, str] | None:
    """``_account()`` for a covered part, read through the entry ``above`` that covers it at the base."""
    text = base.live[num]
    tid = _record(text)["id"]
    top = _record(above)["id"]
    n = _num(top)
    head_text = head.live.get(num, head.closed.get(num))
    new = _new_log(text, head_text)
    key = _gate_key(gate)
    took = next((r for r in reversed(new) if _gate_key(r.get("gate", "")) == key
                 and r["kind"] in ("gate-applied", "gate-lifted")), None)

    def refused(why: str) -> tuple[str, str]:
        return "tripwire-covered", f"{tid} drops {gate}, which {top}'s question covers, {why}"
    if took is None:
        return refused("with no gate applied or gate lifted line")
    now = head.live.get(n)
    there = head.live.get(n, head.closed.get(n))
    if took["kind"] == "gate-lifted":
        lifted = next((r for r in reversed(_new_log(above, there) if there else []) if r["kind"] == "gate-lifted"
                       and r.get("via") == "answer" and _gate_key(r["gate"]) == key), None)
        if lifted is None:
            return refused(f"and {top} takes no answer that lifts it")
        why = _person_road(base, head, n, lifted["gate"], lifted, only=num)
        return None if why is None else refused(f"and {top}'s answer does not stand: {why}")
    if _replaced_unlisted(base, head, num, person):
        return None
    declared_off = ledger_not_answers(base.readme)
    said = answer_standing(above, gate, declared_off)
    if said is None or _answers_nothing(said["words"], declared_off):
        return refused(f"and no answer of the person's stood on {top}'s at the base")
    if now is None or not _holds(now, gate):
        return None
    # asked again, or applied and then another question asked
    again = any(r["kind"] in ("asked-again", "gate-applied") and _gate_key(r["gate"]) == key
                for r in _new_log(above, now))
    if again and _num(tid) not in _listed_parts(now):
        return None
    return refused(f"while {top}'s question still stands and was not asked again without it")


def _moved_tripwire(base: _Tree, head: _Tree) -> list[tuple[str, str]]:
    """``tripwire()`` where the base declares ``MOVED_MAJOR``."""
    flags = []
    for num in sorted(base.live):
        here = head.live.get(num)
        for kind, person, gate in _gates_of(base.live[num]):
            if not _holds(here, gate) and (flag := _account(base, head, num, kind, person, gate)):
                flags.append(flag)
    return _by_file(flags, base, head)


def _number_at_head(base: _Tree, head: _Tree, num: int) -> int | None:
    """The number the head has the base's open entry ``num`` open under: its own, or the one it was given, or None."""
    if num in head.live or num in head.closed:
        return num if num in head.live else None
    there = _twin(num, base.live[num], head.live, base)
    return next((n for n, t in head.live.items() if t is there), None)


def _parted_from(head: _Tree, base: _Tree, num: int) -> tuple[int, int | None] | None:
    """The entry that ``migrate-body`` parted the head's entry ``num`` from, as its number at the base and at the head
    (None where the head has it open under none), or None: ``num`` is new at the head, ``Part of`` it, its Why opening
    with the parted note. The part and its note may each name that entry by the number it had or the one it is given."""
    if num in base.live or num not in head.live:
        return None
    parent, _ = parse_part_of(_record(head.live[num])["part_of_raw"])
    if not parent or "#" in parent:
        return None
    named = _num(parent)
    was = named if named in base.live else next(
        (n for n in sorted(base.live) if _number_at_head(base, head, n) == named), None)
    if was is None:
        return None
    now = _number_at_head(base, head, was)
    ids = [parent, _record(base.live[was])["id"], *([_record(head.live[now])["id"]] if now is not None else [])]
    why = next(iter(_sections_of(head.live[num]).get("why", [])), "").lower()
    return (was, now) if any(why.startswith(PARTED_NOTE.format(tid=t).lower()) for t in ids) else None


def _move_tripwire(base: _Tree, head: _Tree) -> list[tuple[str, str]]:
    """``tripwire()`` on the pull request that moves a repo: a move takes no person's gate off."""
    listed = {p.lower() for p in ledger_people(head.readme) or []}
    flags = []
    for num in sorted(base.live):
        text = base.live[num]
        tid = _record(text)["id"]
        holders = [head.live.get(_number_at_head(base, head, num))]
        holders += [head.live[n] for n in sorted(head.live) if (_parted_from(head, base, n) or (None,))[0] == num]
        holders = [t for t in holders if t is not None]
        for gate in _decisions(text):
            if any(_holds(t, gate) for t in holders):
                continue
            key = _gate_key(gate)
            unlisted = GATE_DECISION_RE.match(gate).group("who").strip().lower() not in listed
            logged = any(r["kind"] == "gate-applied" and _gate_key(r["gate"]) == key
                         for t in holders for r in _new_log(text, t))
            stands = any(who.lower() in listed and not _holds(text, g) for t in holders for _, who, g in _gates_of(t))
            if unlisted and logged and stands:
                continue
            flags.append(("tripwire-move", f"{tid} held {gate} at the base and holds it no longer — a move takes no "
                          "gate off and archives no entry that has one: keep it, and lift it before the move or "
                          "after it"))
    return _by_file(flags, base, head)


def _move_left(base_tree: Mapping[str, str], head_tree: Mapping[str, str], base: _Tree,
               head: _Tree) -> list[tuple[str, str]]:
    """``uncovered_decisions()``'s refusals on what the pull request that moves a repo leaves behind (SPEC *The pull
    request that moves a repo*)."""
    out = []
    if moved_from(head.readme) is None:
        out.append(("move-from", "the pull request moves the repo and the ledger's README.md has no `Moved from:` "
                    "line — nothing says what the move was made from: run migrate-body --moved-from <commit>"))
    board = _tree_load(head_tree)
    out += [("move-board", f"the pull request moves the repo and the board still holds {it.id or 'an item'} (Kind: "
             f"{it.kind or 'none'}) — a moved repo's board holds notes alone: move it with take-board")
            for it in board.items if it.kind != "fyi"]
    out += [("move-board", f"the pull request moves the repo and the board holds {file}, which does not read as an "
             f"item ({why}) — it may still ask: mend it, then take-board")
            for file, why in unread_board_files(_tree_board_path(head_tree), _tree_ls(head_tree), head_tree.get)]
    out += [("move-board-line", f"the pull request moves the repo and the board still has its `{name}:` line — "
             "take-board moves it to the ledger's README.md")
            for name in (*ASKING_LINES, *STAMP_LINES) if _line_places(board.preamble, name)]
    before = {it.id for it in _tree_load(base_tree).closed}
    for it in board.closed:
        m = MOVED_TO_RE.match((it.closed and it.closed[1]) or "")
        if it.id is None or it.id in before or not m:
            continue
        num, tid = _num(m["tid"]), m["tid"]
        here, was = head.live.get(num, head.closed.get(num)), base.live.get(num, base.closed.get(num))
        wrote = (_log_texts(here) if here else set()) - (_log_texts(was) if was else set())
        if not any(_names_word(it.id, words) for _, words in wrote):
            out.append(("move-log", f"{it.id} is closed as moved to {tid}, and {tid}'s Log has no line of this move's "
                        "that names it — run take-board --put-back, or, where a session closed the item by hand and "
                        "the entry has what it had, write the line"))
    return out


def _moved_additions(base: _Tree, head: _Tree) -> list[tuple[str, str]]:
    """``uncovered_decisions()``'s refusals where the head declares ``MOVED_MAJOR``: each person's gate the diff
    adds (SPEC *A gate a pull request adds*)."""
    out = []
    listed = {p.lower() for p in ledger_people(head.readme) or []}
    taken: set[tuple[int, str]] = set()  # (the base's entry, gate): the gates a part has taken, each by one part only
    for num in sorted(head.live):
        text = head.live[num]
        e = _record(text)
        was = base.live.get(num)
        if was is None:  # renumbered: matched as tripwire() matches it, so a gate line it has gained is no bar
            was = _twin(num, text, base.live, head) or next(
                (t for n, t in sorted(base.live.items()) if _number_at_head(base, head, n) == num), None)
        kept = source = None  # of the entry this one was parted from: the head's copy, the base's number
        if was is None and base.major < MOVED_MAJOR and (parted := _parted_from(head, base, num)):
            source = parted[0]
            was, kept = base.live[source], head.live.get(parted[1])
        gates = _gates_of(text)  # a parted gate is one that was there, once the entry it came from has let it go
        gained = [x for x in gates if not _holds(was, x[2]) or _holds(kept, x[2]) or (source, _gate_key(x[2])) in taken]
        if source is not None:
            taken.update((source, _gate_key(x[2])) for x in gates if x not in gained)
        if not gained:
            continue
        tid = e["id"]
        if len(gates) > 1:
            out.append(("gate-second", f"{tid} would carry {' and '.join(g for _, _, g in gates)} — one person's "
                        "gate at a time: give what comes second an entry of its own"))
        for kind, who, gate in gained:
            if kind == "decision" and _cover_of(head, text, who) is not None:
                continue  # the sentence, the answers and the person are the covering entry's to have
            written = _gate_written(text, e, kind)
            if written["sentence"] is None:
                out.append(("gate-no-sentence", f"{tid} gains {gate} with no sentence — write its "
                            + ("**Ask:**" if kind == "decision" else "**Step:** or **Last step:**, one of them")))
            offered = written["answers"]
            if kind == "decision" and not (offered and any(
                    _lifting(split_answer(a)[0], offered["lifts"], offered["answers"]) for a in offered["answers"])):
                out.append(("gate-no-lift", f"{tid} gains {gate} with no answer that lifts it — give it "
                            "**Answers:** of which one is in its **Lifts:**, or is Go where it has none"))
            if who.lower() not in listed:
                out.append(("gate-person-unknown", f"{tid} gains {gate}, and the ledger's `People:` does not list "
                            f"{who}"))
    return _by_file(out, head)


@_tree_scoped
def tripwire(base_tree: Mapping[str, str], head_tree: Mapping[str, str], subject: str, repo: str) -> list[tuple[str, str]]:
    """The tripwire on a `decision (<p>)` removed (v2.4, SPEC *The merge gate's verdicts*): ``[(kind, text)]``,
    each a removal the diff does not account for. Where the base declares ``MOVED_MAJOR`` (v4.0, SPEC *The merge
    check of a moved ledger*) it judges each person's gate, a step too, from the ledger alone, and ``subject`` and
    the board are read by nothing. On the pull request that moves a repo (the head alone declares it) each gate of
    the base must still be held, on its entry or on the one ``migrate-body`` parted it onto, but one of a person
    ``People:`` does not list, which a listed person's may replace; no subject exempts it, and no road of the old rules
    takes a gate off. What follows is a repo that has not moved. It runs on every PR, the ``set by=`` route included. Trees map
    each path to its text, the ledger and this repo's board at SPEC's paths, the board read through
    ``load_board()`` (v3.0); only this repo's own board is read, at the base and at the head, never another
    repo's, so the verdict is the same on every machine. A base item is matched to its head counterpart by id
    among the head's open items and its closed ones (a close moves it), an undated v2 item by ``item_key()``. An entry that stays open and loses a `decision (<p>)` is accounted for by a ``gate reassigned`` or
    ``override:`` line for it, or by a new ``gate lifted … answer`` line whose suffix fits the board:

    - none: an item covering the gate at the base (covers(), state ``open`` or ``decided``) carries a new or
      changed `Decided:` at the head, decided or closed (v4.0: it differs from the base answer as written and as
      ``relink()`` would have left it, ``_answer_unchanged()``), or, already decided, is newly closed with the why
      ``lifted`` (``Closed: D — lifted``; on a v2 line ``— lifted.``) (the
      last part of a shared item an older writer decided; from v2.7 the last part's item is undecided at the base
      and gains its `Decided:` with its `Closed:`);
    - ``; no board item``: nothing covers it at the base nor at the head (the flag's words follow the covering
      items' state at the head, v4.0, _no_board_item_words());
    - ``; shared board item left open``: an item covering it at the base still covers it at the head, and
      another entry it lists (its Context entry or a `Parts:` id) still carries the gate; and (v2.7) no such item
      gains a new or changed `Decided:` at the head while it stays open, since that answer would speak for the
      entries left (``tripwire-shared-decided``);
    - ``; board <repo>``: ``<repo>`` names a repo other than this one.

    A ``by`` other than the gate's person is flagged, unless the lift has no suffix, the base board says
    `Answered by: any` and lists ``by`` on `People:`, and the covering item's head `Decided:` names ``by``.
    ``tripwire-no-board-item`` and ``tripwire-no-decided`` end naming the covering items' ids (v3.6, _covering_ids()),
    and the second says so when none covers the gate at the base nor at the head.
    A `Decided:` whose label the base board's `Not answers:` declares is no answer (v4.0, TD-341, _answer_of()).
    Exempt: an entry the diff archives, and the migrate commit (its subject, ``ledger: migrate v<release> (<n>
    entries)``). The tripwire is forgeable, and says so: a well-formed hand edit passes it, and review is the
    backstop."""
    _check_repo(repo)
    base, head = _moved_tree(base_tree), _moved_tree(head_tree)
    if base.major >= MOVED_MAJOR:
        return _moved_tripwire(base, head)
    if head.major >= MOVED_MAJOR:
        return _move_tripwire(base, head)
    if MIGRATE_SUBJECT_RE.match(subject or ""):
        return []
    b_open, _, _ = _tree_ledger(base_tree)
    h_open, _, _ = _tree_ledger(head_tree)
    b_board, h_board = _tree_board(base_tree, repo), _tree_board(head_tree, repo)
    h_by: dict[tuple[str, str], list[BoardItem]] = {}  # the head's items, open and closed, by id
    for hit in [*h_board[2].items, *h_board[2].closed]:
        h_by.setdefault(_ident(hit), []).append(hit)
    moved = {it.path: hit.path for it in b_board[2].items for hit in h_by.get(_ident(it), [])
             if it.path and hit.path and hit.path != it.path}  # v4.0: the closes, whose links a close repoints
    people = board_people(b_board[2])
    anyone = (answered_by(b_board[2]) or "").lower() == "any"
    nots = board_not_answers(b_board[2])  # v4.0 (TD-341): a `Decided:` the base board declares no answer is none
    flags: list[tuple[str, str]] = []
    for num in sorted(b_open):
        btext, htext = b_open[num], h_open.get(num)
        if htext is None:
            continue  # archived (exempt) or gone: the tripwire reads an entry that stays open
        tid = _entries(htext)[0]["id"]
        new = _new_log(btext, htext)
        for gate in _decisions(btext):
            key = _gate_key(gate)
            if _carried(htext, gate) is not None:
                continue
            person = GATE_DECISION_RE.match(gate).group("who").strip()
            if any((r["kind"] == "gate-reassigned" and _gate_key(r["gate"]) == key)
                   or (r["kind"] == "gate-lifted" and r.get("via") == "override" and _gate_key(r["gate"]) == key)
                   for r in new):
                continue
            lifts = [r for r in new if r["kind"] == "gate-lifted" and r.get("via") == "answer"
                     and _gate_key(r["gate"]) == key]
            if not lifts:
                flags.append(("tripwire-unanswered", f"{tid} drops {gate} with no answer logged — a gate is lifted "
                              "by its person's answer, reassigned (gate reassigned) or overridden (override:)"))
                continue
            rec = lifts[-1]
            suffix, by = rec.get("suffix", ""), rec["by"]
            cov_b = [(it, s) for _, it, s in covers(btext, gate, [b_board], repo) if s in COVERING]
            cov_h = [(it, s) for _, it, s in covers(htext, gate, [h_board], repo) if s in COVERING]
            answered_here = []  # the covering items the head answers: (base item, head item)
            gained_any = False  # one of them gained its answer in this diff (v4.0, TD-391)
            for it, s in cov_b:
                for hit in h_by.get(_ident(it), []):
                    gained = (_answer_of(hit, nots) is not None
                              and not _answer_unchanged(it, hit, base_tree, head_tree, moved, nots))
                    newly_lifted = (_answer_of(it, nots) is not None and it.closed is None and hit.closed is not None
                                    and hit.closed[1] == "lifted" and _answer_of(hit, nots) is not None)
                    gained_any = gained_any or gained
                    if gained or newly_lifted:
                        answered_here.append((it, hit))
            if suffix.startswith("; board "):
                there = suffix[len("; board "):]
                if not REPO_RE.fullmatch(there) or there.lower() == repo.lower():
                    flags.append(("tripwire-board", f"{tid} lifts {gate} on board {there}, which is this repo's own "
                                  "— its answer is on this board, written as Decided:"))
            elif suffix == "; no board item":
                if cov_b or cov_h:
                    ids = _covering_ids(cov_b, cov_h)
                    words = _no_board_item_words(cov_b, cov_h, h_by, gained_any, nots)
                    flags.append(("tripwire-no-board-item", f"{tid} lifts {gate} with no board item, but {words}"
                                  + (f" ({ids})" if ids else "")))
            elif suffix == "; shared board item left open":
                still = {_ident(it) for it, _ in cov_b} & {_ident(it) for it, _ in cov_h}
                shared = False
                for it, _ in cov_h:
                    if _ident(it) not in still:
                        continue
                    ref, _g = _item_gate(it)
                    listed = [x for x in [ref, *it.parts] if x and "#" not in x and _num(x) != num]
                    if any(_carried(h_open.get(_num(x)), gate) is not None for x in listed):
                        shared = True
                if not shared:
                    flags.append(("tripwire-shared", f"{tid} lifts {gate} leaving a shared board item open, but no "
                                  "item it covers still asks another listed entry"))
                base_of = {_ident(it): it for it, _ in cov_b}
                if any(_ident(it) in still and _answer_of(it, nots) is not None
                       and not _answer_unchanged(base_of[_ident(it)], it, base_tree, head_tree, moved, nots)
                       for it, _ in cov_h):  # v2.7: an answer for one part must not speak for the rest
                    flags.append(("tripwire-shared-decided", f"{tid} lifts {gate} leaving a shared board item open, "
                                  "but the item gains a Decided: that speaks for the entries left — leave it "
                                  "unanswered"))
            elif not answered_here:
                ids = _covering_ids(cov_b, cov_h)
                ending = (f" (asked by {ids})" if ids else "" if cov_b or cov_h else
                          " (no item on this repo's board covers it: log the lift with the suffix "
                          '"; no board item", or "; board <repo>" for an answer on another repo\'s board)')
                flags.append(("tripwire-no-decided", f"{tid} lifts {gate}, and no item covering it on this repo's "
                              f"board gains a Decided: in the same diff{ending}"))
            if by.lower() != person.lower():
                ok = (not suffix and anyone and people is not None and by.lower() in {p.lower() for p in people}
                      and any((hit.decided_by or "").lower() == by.lower() for _, hit in answered_here))
                if not ok:
                    flags.append(("tripwire-by", f"{tid} lifts {gate} by {by}, not {person} — only the gate's "
                                  "person answers, or anyone listed on a board whose Answered by is any"))
    return flags


@_tree_scoped
def uncovered_decisions(base_tree: Mapping[str, str], head_tree: Mapping[str, str], boards: Sequence[Sequence],
                        repo: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The merge gate's coverage check (v2.4, SPEC *The merge gate's verdicts*): ``(refusals, flags)``, each
    ``[(kind, text)]``. Where the base or the head declares ``MOVED_MAJOR`` (v4.0, SPEC *The merge check of a moved
    ledger*) it asks for no board item and ``boards`` is read by nothing: it refuses a person's gate the diff adds
    that lacks what such a gate needs, or that is an entry's second; on the pull request that moves a repo, a
    missing ``Moved from:`` line, a board that still holds more than notes or one of the lines a move takes to the
    ledger, and an item closed as moved that its entry's Log does not name; and a ledger that declares less than
    ``MOVED_MAJOR`` at the head where the base declares it. A ledger new at the head (the base holds none) moves
    nothing: only what it adds is judged. ``moved_behind()`` says what a move has fallen behind.
    ``flags`` is then empty. What follows is a repo that has not moved. ``boards`` are the other repos' boards read (the sweep's triples); this repo's own board is
    read from ``head_tree`` in place of any that names it. A `decision (<p>)` an open entry gains in the diff
    (v3.0: one a base entry held in the old form, ``decision (<p>) <text>``, is gained) is refused when this
    repo's board lists ``<p>`` on `People:` and no item on it covers the gate (covers(),
    state ``open`` or ``decided``), and flagged when the board does not list ``<p>``, since its coverage then
    depends on another repo's board, which not every machine reads. A new `decide` item on this repo's board
    whose Context names a decision and none of whose answers lifts (one of its `Lifts:`, `Go` when it has none,
    never a waiting-only one) is refused, as is one whose Context names a decision among two or more gates (TD-182),
    whatever its answers, since an answer lifts only a Context naming one gate: new is an id on no base item, open or closed in an archive file the tree
    holds (v3.0; an undated v2 item matched by ``item_key()``). An uncovered decision that is deferred (v3.5,
    ``_deferred()`` over the head tree's ledger, with no resolver and another repo's id counted in flight) is
    neither refused nor flagged as above: it is flagged ``decision-deferred`` alone. Refusals rest on this repo's own board alone.
    ``boards`` is ``[(origin_url, basename, Board)]`` (v3.0), each read through ``load_board()``."""
    _check_repo(repo)
    base, head = _moved_tree(base_tree), _moved_tree(head_tree)
    if base.major >= MOVED_MAJOR or head.major >= MOVED_MAJOR:
        if head.major < MOVED_MAJOR:
            return [("move-back", f"the ledger declares `Ledgerboard: {MOVED_MAJOR}` at the base and less at the head "
                     "— the old rules would find no board item behind any question: going back is the person's to "
                     "merge")], []
        refused = _moved_additions(base, head)
        held = _tree_ls(base_tree)(LEDGER_DIR) is not None or LEDGER_V1_PATH in base_tree
        if base.major < MOVED_MAJOR and held:  # a ledger new at the head was moved from nothing
            refused += _move_left(base_tree, head_tree, base, head)
        return refused, []
    own = _tree_board(head_tree, repo)
    mine = _own_board(boards, repo)
    reads = [own, *[b for b in boards if b is not mine]]
    b_open, _, _ = _tree_ledger(base_tree)
    h_open, h_closed, _ = _tree_ledger(head_tree)
    h_gone: dict[int, dict] | None = None
    people = {p.lower() for p in board_people(own[2]) or []}
    refusals: list[tuple[str, str]] = []
    flags: list[tuple[str, str]] = []
    for num in sorted(h_open):
        htext = h_open[num]
        tid = _entries(htext)[0]["id"]
        for gate in _decisions(htext):
            if _carried(b_open.get(num), gate) is not None:
                continue
            person = GATE_DECISION_RE.match(gate).group("who").strip()
            cov = [(b, s) for b, _, s in covers(htext, gate, reads, repo) if s in COVERING]
            if any(b == _board_name(own) for b, _ in cov):
                continue
            if h_gone is None:
                h_gone = _archived_status("\n\n".join(h_closed[n] for n in sorted(h_closed)))
            why = _deferred(num, gate, h_open, h_gone, None, cross_open=True)  # v3.5 (TD-150's D4)
            if why:
                flags.append(("decision-deferred", f"{tid} gains {gate}, deferred behind {', '.join(why)} — the "
                              "sweep asks it once none is in flight"))
                continue
            if person.lower() in people:
                refusals.append(("decision-uncovered", f"{tid} gains {gate} and no open decide item on this repo's "
                                 "board asks it — file the item in the same PR"))
            else:
                where = ", ".join(dict.fromkeys(b for b, _ in cov))
                flags.append(("decision-elsewhere", f"{tid} gains {gate}, and this repo's board does not list {person}: "
                              + (f"covered on {where}, which not every machine reads" if where else
                                 "no board read covers it — the sweep files its item")))
    b_board = _tree_load(base_tree)
    base_ids = {_ident(it) for it in [*b_board.items, *b_board.closed]}  # open, or closed in an archive file
    for it in own[2].items:
        if it.kind != "decide" or _ident(it) in base_ids:
            continue
        name = it.id if it.id is not None else "with no id"
        gates = _context_gates(it.context or "")
        if len(gates) > 1 and any(GATE_DECISION_RE.match(g) for g in gates):  # TD-182: no answer lifts two gates
            refusals.append(("decision-no-lift", f"the new decide item {name} asks {', '.join(gates)}, and an "
                             "answer lifts only a Context naming one gate — file one item per gate"))
            continue
        _, gate = _item_gate(it)
        if gate is None or not GATE_DECISION_RE.match(gate):
            continue
        if not any(_lifting(a, it.lifts, it.answers) for a in it.answers):
            refusals.append(("decision-no-lift", f"the new decide item {name} asks {gate} and none of "
                             f"its answers lifts it ({' | '.join(it.lifts or ['Go'])})"))
    return refusals, flags


def _verdict_day(value: object, what: str) -> date:
    return date.fromisoformat(utc_day(value, what))


def _answer_as_given(said: str, base: str, item: BoardItem, head: BoardItem, frm: str, to: str, want: str | None,
                     logged: Sequence[str]) -> str:
    """The answer as given of a decide that closed ``item`` (open file ``base``), moving it from ``frm`` to ``to``
    (v4.0): the close rewrote the links in its `Decided:` answer ``said`` with the rest of the file, and ``relink()``
    writes a path normalised (``./x.md`` comes back as ``x.md``), so the answer is not read back from the closed
    file. It is the first of the answers the new Log lines quote (``logged``), the item's own answers and `Lifts:`,
    each as written, whose full recompute gives the closed file ``want``: the decide edit of ``base`` with it,
    closing, by and for whom ``head``'s `Decided:` names, relinked whole by ``relink_item()``, since a code span
    runs across header lines and can keep a link in the answer as written; else ``said`` with its links written
    back for ``frm``. Whichever it is, the verdict still recomputes the closed file and the Log from it, byte for
    byte."""
    for c in [*logged, *_labels(item.answers), *(item.lifts or [])]:
        try:
            text = relink_item(edit_item(base, "decide", answer=c, by=head.decided_by, today=head.decided[1],
                                         close=True, delegate=head.decided_delegate), frm, to)
        except (Refused, ValueError):
            continue
        if text == want:
            return c
    return relink(said, to.rpartition("/")[0], frm.rpartition("/")[0], {to: frm})


def _diff_moves(base_tree: Mapping[str, str], head_tree: Mapping[str, str]) -> dict[str, str]:
    """The items the diff closes (v4.0, SPEC *A repointed file*): each open file's path to its archived path, an
    item file the base holds in the board's directory and the head does not, added under one month only."""
    pre = BOARD_DIR + "/"
    added: dict[str, list[str]] = {}
    for p in head_tree:
        if p.startswith(pre) and p not in base_tree:
            seg = p[len(pre):].split("/")
            if len(seg) == 3 and _board_file_place(p[len(pre):]):
                added.setdefault(seg[2], []).append(p)
    return {pre + n: at[0] for n, at in added.items()
            if len(at) == 1 and pre + n in base_tree and pre + n not in head_tree}


def _repoint(text: str, path: str, moves: Mapping[str, str]) -> str:
    """The file at ``path``'s ``text`` with its links to the items ``moves`` closes pointed at their new paths."""
    here = path.rpartition("/")[0]
    return relink(text, here, here, moves) if moves else text


def _repointed(base_tree: Mapping[str, str], head_tree: Mapping[str, str], moves: Mapping[str, str]) -> set[str]:
    """The paths whose whole change is a close's repointing of links (v4.0, SPEC *A repointed file*)."""
    return {p for p, text in head_tree.items() if p in base_tree and base_tree[p] != text
            and _repoint(base_tree[p], p, moves) == text} if moves else set()


def _lift_log(base: str | None, head: str, path: str, moves: Mapping[str, str]) -> list[dict]:
    """_new_log() of a lifted entry's file, which a close may have repointed after the lift: the lines neither the
    base nor the base repointed holds."""
    new = _new_log(base, head)
    if base is not None and moves:
        new = min(new, _new_log(_repoint(base, path, moves), head), key=len)
    return new


@_tree_scoped
def lift_pr_verdict(base_tree: Mapping[str, str], head_tree: Mapping[str, str], files: Sequence[str], subject: str,
                    commits: int, created_at: date | datetime | str, merged_at: date | datetime | str | None,
                    repo: str) -> dict:
    """The lift-PR verdict (v2.4, SPEC *The merge gate's verdicts*): ``{carve_out, flags, review}`` for a PR whose
    one changed board item gains a `Decided:` and whose Context names a gate. ``carve_out`` is whether it is a
    decide lift the person's answer reviews; else ``review`` names, as ``[(kind, text)]``, the first condition
    that sends it to ordinary review. ``flags`` are tripwire()'s over the same trees.

    Trees map paths to texts (SPEC's paths), the board read through ``load_board()`` at ``BOARD_DIR`` when the
    tree holds a file under it, else at ``BOARD_V2_PATH`` (v3.0); ``files`` are the PR's changed paths, which
    choose the archive files fetched and send a path outside the board and the ledger to review, ``subject`` its
    commit's subject, ``commits`` its commit count; ``created_at`` and ``merged_at`` (None while open) the forge's
    dates, each a date or an aware datetime (taken as its UTC date). What changed is read from the two trees,
    never from ``files``. The carve-out needs a v3 board at the base and the head (a v2 one takes review,
    ``lift-board-v2``), and: (a0) the base board declares `People:`; (a) the subject's action is ``decide``; one
    commit; the board's changes one item's (its open file changed in place, or moved to
    `archive/<YYYY-MM>/<id>.md`), which gains a `Decided: D by <p> — <label>` and no other answer had, its head
    file ``edit_item(base file, "decide", label, by, D, close=closes(…))`` byte for byte at ``item_path(id,
    closed)``, its links rewritten by ``relink_item()`` on a close, ``label`` then the answer as given
    (``_answer_as_given()``, v4.0); (c) for this repo's entry, a v2 ledger whose changed files are exactly the item's files and those
    decide_lift() changes, each byte-equal to its result, every new Log line one date T, with T within a day of
    ``created_at`` and not after the merge; for another repo's entry, the item's files alone, the gate's person
    and the answerer on `People:`; and the `Decided:` date D within ``created_at − 1`` and the merge (else
    ``created_at``) ``+ 1``. (d), a PR only, is the consumer's: this judges a PR. From v4.0 (TD-341) a base
    `Decided:` whose label the base board's `Not answers:` declares (board_not_answers()) was never answered,
    unless the head's label is one of them too (``lift-reanswer``). A repointed file (v4.0, SPEC *A repointed
    file*: its whole change a close's repointing of links) is no part of the change judged."""
    flags = tripwire(base_tree, head_tree, subject, repo)
    created = _verdict_day(created_at, "created_at")
    merged = None if merged_at is None else _verdict_day(merged_at, "merged_at")
    if merged is not None and merged < created:
        raise Refused(f"merged_at {merged} is before created_at {created}")
    if isinstance(commits, bool) or not isinstance(commits, int) or commits < 0:
        raise Refused(f"commits is the PR's commit count, not {commits!r}")
    one = timedelta(days=1)

    def review(kind: str, text: str) -> dict:
        return {"carve_out": False, "flags": flags, "review": [(kind, text)]}
    b_board, h_board = _tree_load(base_tree), _tree_load(head_tree)
    if b_board.form is None or h_board.form is None:
        return review("lift-no-board", f"the PR has no board at {BOARD_DIR}/ or {BOARD_V2_PATH} at its base or head")
    if b_board.form != "dir" or h_board.form != "dir":
        return review("lift-board-v2", "the PR's board is a v2 board at its base or head: a v3 writer writes none")
    pre = BOARD_DIR + "/"
    moves = _diff_moves(base_tree, head_tree)
    repointed = _repointed(base_tree, head_tree, moves)
    for f in sorted(set(files) - repointed):
        if not (f.startswith(pre) or f.startswith(LEDGER_DIR + "/") or f in (LEDGER_V1_PATH, LEDGER_V1_ARCHIVE_PATH)):
            return review("lift-files", f"the PR changes {f}, outside the board and the ledger")
        if f.startswith(pre) and not _board_file_place(f[len(pre):]):
            return review("lift-files", f"{f} is under {BOARD_DIR}/ but neither an item file in it nor one under "
                          f"{BOARD_ARCHIVE}/<YYYY-MM>/")
    changed = {p for p in {*base_tree, *head_tree} if base_tree.get(p) != head_tree.get(p)} - repointed
    board_changed = sorted(p[len(pre):] for p in changed if p.startswith(pre))
    rel = _one_items_change(board_changed, base_tree, head_tree)
    if rel is None:
        return review("lift-board-diff", "the board changes are not one item's file changed in place or moved to "
                      f"{BOARD_ARCHIVE}/")
    b_rel, h_rel = rel
    b_item = next((it for it in b_board.items if it.path == b_rel), None)
    h_item = next((it for it in [*h_board.items, *h_board.closed] if it.path == h_rel), None)
    if b_item is None or h_item is None or h_item.id != b_item.id:
        return review("lift-board-diff", "the changed board file is not one open item's file, changed in place or "
                      f"moved to {BOARD_ARCHIVE}/")
    item_files = {pre + p for p in board_changed}
    ref, gate = _item_gate(b_item)
    if h_item.decided is None:
        return review("lift-not-answered", "the changed item gains no Decided:")
    if ref is None or gate is None or b_item.kind != "decide":
        return review("lift-no-gate", "the answered item is not a decide whose Context names one entry and one gate")
    nots = board_not_answers(b_board)  # v4.0 (TD-341): a base `Decided:` the board declares no answer is none
    if b_item.decided is not None and not not_an_answer(b_item.decided[0], nots):
        return review("lift-reanswer", "the item was answered already — a re-answer takes ordinary review")
    if b_item.decided is not None and not_an_answer(h_item.decided[0], nots):
        return review("lift-reanswer", "the item holds a text the board's Not answers: declares, and gains another "
                      "— no answer over no answer takes ordinary review")
    people = board_people(b_board)
    if people is None:
        return review("lift-a0", "the base board declares no People: line, so who may answer is unchecked")
    if edit_action(subject or "") != "decide":
        return review("lift-subject", f"the commit's subject is not a board decide: {subject!r}")
    if commits != 1:
        return review("lift-commits", f"a lift PR is one commit, squash-merged; this has {commits}")
    label, d = h_item.decided
    if h_rel != b_rel:  # v4.0: the close relinked the answer with the rest of the file
        logged = [r["label"] for f in sorted(changed) if f.startswith(LEDGER_DIR + "/") and f in head_tree
                  for r in _lift_log(base_tree.get(f), head_tree[f], f, moves) if r.get("label") is not None]
        label = _answer_as_given(label, base_tree[pre + b_rel], b_item, h_item, b_rel, h_rel,
                                 head_tree.get(pre + h_rel), logged)
    by = h_item.decided_by
    if by is None:
        return review("lift-no-by", "the Decided: names no answerer (by <person>)")
    if not (created - one <= d <= (merged or created) + one):
        return review("lift-decided-date", f"the Decided: date {d} is outside {created - one} .. {(merged or created) + one}")
    delegate, scope = h_item.decided_delegate, None
    if delegate is not None:  # v3.4: a delegated answer, judged over the base board and item
        fault = delegate_problem(b_board, b_item, delegate, by)
        if fault is not None:
            return review("lift-delegate-uncovered", fault)
        delegate = next(g for g, p, _ in board_delegates(b_board) or []
                        if p is not None and g.lower() == delegate.lower() and p.lower() == by.lower())
        by = next(p for p in people if p.lower() == by.lower())
        scope = b_item.scope
    answered = answered_by(b_board)
    if "#" in ref:
        other = ref.rpartition("#")[0]
        if other.lower() == repo.lower():
            return review("lift-own-ref", f"{ref} names this repo's entry as another repo's")
        if changed != item_files:
            return review("lift-files", f"another repo's entry is answered on the board alone: {sorted(changed)}")
        on = {p.lower() for p in people}
        person = GATE_DECISION_RE.match(gate).group("who").strip() if GATE_DECISION_RE.match(gate) else None
        if person is not None and person.lower() not in on:
            return review("lift-people", f"the gate's person {person} is not on the board's People:")
        if by.lower() not in on:
            return review("lift-people", f"{by} is not on the board's People:")
        if person is not None and (answered or "owner").lower() == "owner" and by.lower() != person.lower():
            return review("lift-people", f"only {person} answers {gate} on a board whose Answered by is owner")
        entries_given: dict[str, str] = {}
        result: dict[str, str] = {}
    else:
        if _tree_ls(base_tree)(LEDGER_DIR) is None:
            return review("lift-v1", "a v1 ledger's lift is not recomputed — it takes ordinary review")
        b_here, b_gone = _tree_ledger_by_place(base_tree)
        entries_given = {}
        gone: list[str] = []  # the listed ids only the base archive holds: ids, never texts (v2.6)
        for x in [ref, *b_item.parts]:
            n = _num(x) if _is_id(x) else None
            if n is not None and n in b_here:
                entries_given[_entries(b_here[n])[0]["id"]] = b_here[n]
            elif n is not None and n in b_gone:
                gone.append(b_gone[n])
        ls = _tree_ls(base_tree)
        h_ls = _tree_ls(head_tree)
        days = set()
        for f in sorted(changed):
            if f.startswith(LEDGER_DIR + "/") and f in base_tree and f in head_tree:
                body = head_tree[f]
                if _entries(body):
                    days |= {r["date"] for r in _lift_log(base_tree[f], body, f, moves) if r["date"]}
        if len(days) > 1:
            return review("lift-log-date", f"the new Log lines carry more than one date: {sorted(days)}")
        day = days.pop() if days else None
        if day is not None and not _real_day(day):
            return review("lift-log-date", f"the Log date {day} is no day of the calendar")
        t = date.fromisoformat(day) if day is not None else created
        try:
            result = decide_lift(b_item, entries_given, label, by, t, people, answered, archived=gone,
                                 delegate=delegate, scope=scope)
        except Refused as e:
            return review("lift-refused", f"decide_lift refuses it: {e}")
        if result and not (created - one <= t <= min(created + one, merged or created + one)):
            return review("lift-log-date", f"the Log date {t} is outside {created - one} .. "
                          f"{min(created + one, merged or created + one)}")
        want = set(item_files)
        for tid, text in result.items():
            path = entry_path(LEDGER_DIR, tid, ls)
            if path is None or path.startswith(LEDGER_DIR + "/" + LEDGER_ARCHIVE + "/") \
                    or entry_path(LEDGER_DIR, tid, h_ls) != path:
                return review("lift-files", f"{tid}'s file is not one open file at the base and head")
            if head_tree.get(path) not in (text, _repoint(text, path, moves)):
                return review("lift-ledger", f"{path} is not what decide_lift writes, byte for byte")
            want.add(path)
        if changed != want:
            return review("lift-files", f"the PR changes {sorted(changed)}, and a lift changes {sorted(want)}")
    try:
        close = closes(b_item, label, {**entries_given, **result})
        want_path = item_path(b_item.id, d.isoformat() if close else None)
        text = relink_item(edit_item(base_tree[pre + b_rel], "decide", answer=label, by=by, today=d, close=close,
                                     delegate=delegate), b_rel, want_path)
    except (Refused, ValueError) as e:
        return review("lift-board-line", f"the decide writer refuses the answer: {e}")
    if h_rel != want_path or head_tree.get(pre + h_rel) != text:
        return review("lift-board-line", f"{pre + h_rel} at the head is not what the decide edit writes at {want_path}")
    return {"carve_out": True, "flags": flags, "review": []}


LIFT_FORM_SUFFIX = {"decided": None, "shared": "shared board item left open", "none": "no board item"}


@_tree_scoped
def lift_form(tree: Mapping[str, str], tid: str, gate: str, repo: str) -> tuple[str, list[BoardItem]]:
    """The form a lift of open entry ``tid``'s ``gate`` takes (v3.3, SPEC *The merge gate's verdicts*): ``(case,
    items)``, read against the tree's own board. Of the items covers() names covering the gate, the first case
    that holds: ``asked``, an undecided item (v4.0, TD-345: one whose `Decided:` the tree's board declares in its
    `Not answers:` among them) that lists no other gated entry; ``decided``, a decided one that lists
    none (every such item, to close ``— lifted``); ``shared``, an item that lists another gated entry (a bare
    ``TD-n`` among its Context entry and `Parts:`, open in the ledger, not ``tid``'s number, carrying the gate);
    ``none``, no item. ``items`` in the board's item order. Refused: an entry the ledger does not hold open (its file
    directly in the ledger's directory, its Status open), one not carrying ``gate``, a gate that is no decision, a
    v1 ledger and a ``repo`` _check_repo() refuses. A tree with no board, or a board whose `People:` does not list
    the gate's person, is ``none``."""
    _check_repo(repo)
    gate = _one_gate(gate)
    if not GATE_DECISION_RE.match(gate):
        raise Refused(f"a lift's form is read for a decision (<person>) gate, not {gate!r}")
    if not isinstance(tid, str) or not LIFT_TID_RE.fullmatch(tid):
        raise Refused(f"an entry is a bare TD-n, not {tid!r}")
    if _tree_ls(tree)(LEDGER_DIR) is None:
        raise Refused("a v1 ledger: the lift's form is read from a v2 ledger")
    open_t, _, _ = _tree_ledger(tree)
    num = _num(tid)
    text = open_t.get(num)
    if text is None:
        raise Refused(f"the ledger holds no open {tid}")
    if _carried(text, gate) is None:
        raise Refused(f"{tid} does not carry {gate}")
    board = _tree_board(tree, repo)
    order = {_ident(it): i for i, it in enumerate(board[2].items)}
    cov = [(it, s) for _, it, s in covers(text, gate, [board], repo) if s in COVERING]
    cov.sort(key=lambda p: order.get(_ident(p[0]), len(order)))

    def lists_other(it: BoardItem) -> bool:
        ref, _g = _item_gate(it)
        listed = [x for x in [ref, *it.parts] if x and "#" not in x and _num(x) != num]
        return any(_carried(open_t.get(_num(x)), gate) is not None for x in listed)
    other = {_ident(it): lists_other(it) for it, _ in cov}
    asked = [it for it, s in cov if s == "open" and not other[_ident(it)]]
    if asked:
        return "asked", asked
    decided = [it for it, s in cov if s == "decided" and not other[_ident(it)]]
    if decided:
        return "decided", decided
    shared = [it for it, _ in cov if other[_ident(it)]]
    if shared:
        return "shared", shared
    return "none", []


@_tree_scoped
def ledger_lift_verdict(base_tree: Mapping[str, str], head_tree: Mapping[str, str], files: Sequence[str],
                        subject: str, commits: int, created_at: date | datetime | str,
                        merged_at: date | datetime | str | None, repo: str) -> dict:
    """The ledger lift's verdict (v3.3, SPEC *The merge gate's verdicts*): ``{carve_out, flags, review}`` for a PR
    that lifts one entry's decision on the ledger, its arguments and ``flags`` as lift_pr_verdict()'s.
    ``carve_out`` says the diff is exactly the writers' lift of one gate by its person, the shape the person's
    press writes; otherwise ``review`` names the first condition that fails: a v3 board at the base and the head,
    whose base declares `People:`; a lift subject and one commit; the subject's entry open at the base (carrying
    its gate) and the head; the paths; one new `gate lifted … answer` Log line for the gate; its ``by`` the gate's
    person, on `People:`; a form that is not ``asked``; the head entry lift_gate()'s bytes with the form's suffix,
    and the board unchanged (``shared``, ``none``) or each item the form names closed ``— lifted`` by
    edit_item(), its base `Decided:` the gate's person's; the dates; and no flag. A ``Refused`` from tripwire(),
    which runs first, or from the dates and ``commits``, escapes; past them an unreadable text is a reason. A repointed file
    (v4.0, SPEC *A repointed file*) is no part of the change judged."""
    flags = tripwire(base_tree, head_tree, subject, repo)
    created = _verdict_day(created_at, "created_at")
    merged = None if merged_at is None else _verdict_day(merged_at, "merged_at")
    if merged is not None and merged < created:
        raise Refused(f"merged_at {merged} is before created_at {created}")
    if isinstance(commits, bool) or not isinstance(commits, int) or commits < 0:
        raise Refused(f"commits is the PR's commit count, not {commits!r}")
    one = timedelta(days=1)

    def review(kind: str, text: str) -> dict:
        return {"carve_out": False, "flags": flags, "review": [(kind, text)]}
    # 1. The board.
    b_board, h_board = _tree_load(base_tree), _tree_load(head_tree)
    if b_board.form is None or h_board.form is None:
        return review("ledger-lift-no-board", f"the PR has no board at {BOARD_DIR}/ or {BOARD_V2_PATH} at its base "
                      "or head")
    if b_board.form != "dir" or h_board.form != "dir":
        return review("ledger-lift-board-v2", "the PR's board is a v2 board at its base or head: a v3 writer writes "
                      "none")
    people = board_people(b_board)
    if people is None:
        return review("ledger-lift-no-people", "the base board declares no People: line, so who may lift is "
                      "unchecked")
    # 2. The subject.
    parts = lift_subject_parts(subject or "")
    if parts is None:
        return review("ledger-lift-subject", f"the commit's subject is not a ledger lift: {subject!r}")
    if commits != 1:
        return review("ledger-lift-subject", f"a lift PR is one commit, squash-merged; this has {commits}")
    tid, gate = parts["id"], parts["gate"]
    # 3. The entry.
    ls, h_ls = _tree_ls(base_tree), _tree_ls(head_tree)
    if ls(LEDGER_DIR) is None:
        return review("ledger-lift-entry", "a v1 ledger's lift is not recomputed — it takes ordinary review")
    num = _num(tid)
    b_open, _, _ = _tree_ledger(base_tree)
    h_open, _, _ = _tree_ledger(head_tree)
    btext = b_open.get(num)
    if btext is None or _carried(btext, gate) is None:
        return review("ledger-lift-entry", f"the base ledger holds no open {tid} carrying {gate}")
    path = entry_path(LEDGER_DIR, _entries(btext)[0]["id"], ls)
    if path is None or "/" in path[len(LEDGER_DIR) + 1:] or base_tree.get(path) is None:
        return review("ledger-lift-entry", f"{tid} is not one open file directly in {LEDGER_DIR}/ at the base")
    htext = h_open.get(num)
    if htext is None or entry_path(LEDGER_DIR, _entries(htext)[0]["id"], h_ls) != path or head_tree.get(path) is None:
        return review("ledger-lift-entry", f"the head does not hold {path} open")
    # 4. The files.
    pre = BOARD_DIR + "/"
    moves = _diff_moves(base_tree, head_tree)
    repointed = _repointed(base_tree, head_tree, moves) - {path}  # the entry is judged by its bytes
    for f in sorted(set(files) - repointed):
        if f != path and not (f.startswith(pre) and _board_file_place(f[len(pre):])):
            return review("ledger-lift-files", f"the PR changes {f}, neither {path} nor an item file of the board")
    changed = {p for p in {*base_tree, *head_tree} if base_tree.get(p) != head_tree.get(p)} - repointed
    for p in sorted(changed):
        if p != path and not p.startswith(pre):
            return review("ledger-lift-files", f"the PR changes {p}, neither {path} nor under {pre}")
    # 5. The Log line.
    new = _lift_log(btext, htext, path, moves)
    rec = new[0] if len(new) == 1 else None
    if rec is None or rec["kind"] != "gate-lifted" or rec.get("via") != "answer" \
            or _gate_key(rec["gate"]) != _gate_key(gate):
        return review("ledger-lift-log", f"{tid}'s Log does not gain exactly one gate lifted: {gate} … answer line")
    if rec.get("delegate") is not None:  # v3.4: a delegated ledger lift carves out nothing
        return review("ledger-lift-delegated", f"{tid}'s lift of {gate} is written by {rec['delegate']} for "
                      f"{rec['by']} ({rec['scope']}): a delegated ledger lift takes review")
    label, by = rec["label"], rec["by"]
    try:
        t = date.fromisoformat(rec["date"])
    except ValueError:
        return review("ledger-lift-log", f"the lift's Log date {rec['date']} is no day")
    # 6. Who.
    person = GATE_DECISION_RE.match(gate).group("who").strip()
    if by.lower() != person.lower() or by.lower() not in {p.lower() for p in people}:
        return review("ledger-lift-by", f"{by} lifts {gate}: only the gate's person, listed on the base board's "
                      "People:, lifts it on the press")
    # 7. The form.
    case, items = lift_form(base_tree, tid, gate, repo)
    if case == "asked":
        return review("ledger-lift-asked", f"an open item on this repo's board asks {gate} for {tid} — its answer "
                      "is the decide lift")
    for _, it, state in covers(btext, gate, [_tree_board(base_tree, repo)], repo):  # v3.4, whatever the form
        if state == "decided" and it.decided_delegate is not None:
            return review("ledger-lift-delegated", f"the item {it.id} covering {gate} for {tid} was answered by "
                          f"{it.decided_delegate} for {it.decided_by} ({it.decided_scope}): its lift takes review")
    # 8. The bytes: the entry's, then the board's.
    try:
        want = lift_gate(base_tree[path], gate, by, answer=label, suffix=LIFT_FORM_SUFFIX[case], today=t)
    except Refused as e:
        return review("ledger-lift-bytes", f"lift_gate refuses the lift: {e}")
    if head_tree[path] not in (want, _repoint(want, path, moves)):
        return review("ledger-lift-bytes", f"{path} is not what lift_gate writes for the {case} form, byte for byte")
    board_changed = {p for p in changed if p.startswith(pre)}
    want_board: set[str] = set()
    closes_on: list[date] = []
    for it in items if case == "decided" else []:
        if (it.decided_by or "").lower() != person.lower():
            return review("ledger-lift-board", f"the item {it.id}'s Decided: is not {person}'s answer")
        heads = [p for p in head_tree if p.startswith(pre) and p.rsplit("/", 1)[-1] == f"{it.id}.md"]
        if len(heads) != 1:
            return review("ledger-lift-board", f"the head holds {len(heads)} files for the item {it.id}")
        h_item = parse_item(head_tree[heads[0]], heads[0][len(pre):])
        c = h_item.closed[0] if h_item is not None and h_item.closed is not None else None
        if c is None:
            return review("ledger-lift-board", f"{heads[0]} has no readable Closed:")
        try:
            want_path = pre + item_path(it.id, c.isoformat())
            text = relink_item(edit_item(base_tree[pre + it.path], "done", why="lifted", today=c), it.path,
                               want_path[len(pre):])
            # each close repoints the items closed before it
            text = _repoint(text, want_path, {k: v for k, v in moves.items() if k != pre + it.path})
        except (Refused, ValueError) as e:
            return review("ledger-lift-board", f"the done writer refuses the close of {it.id}: {e}")
        if heads[0] != want_path or head_tree[heads[0]] != text:
            return review("ledger-lift-board", f"{heads[0]} is not what the close writes at {want_path}")
        want_board |= {pre + it.path, want_path}
        closes_on.append(c)
    if board_changed != want_board:
        return review("ledger-lift-board", f"the board's changes {sorted(board_changed)} are not the {case} form's "
                      f"{sorted(want_board)}")
    # 9. The dates.
    if not (created - one <= t <= min(created + one, merged or created + one)):
        return review("ledger-lift-date", f"the Log date {t} is outside {created - one} .. "
                      f"{min(created + one, merged or created + one)}")
    for c in closes_on:
        if not (created - one <= c <= (merged or created) + one):
            return review("ledger-lift-date", f"the Closed: date {c} is outside {created - one} .. "
                          f"{(merged or created) + one}")
    # 10. No flag.
    if flags:
        return review("ledger-lift-flagged", "the tripwire flags the PR")
    return {"carve_out": True, "flags": flags, "review": []}


@_tree_scoped
def sweep_lifts_verdict(base_tree: Mapping[str, str], head_tree: Mapping[str, str], files: Sequence[str],
                        subject: str, commits: int, created_at: date | datetime | str,
                        merged_at: date | datetime | str | None, repo: str) -> dict:
    """The verdict of a gate sweep's lifts (v4.0, SPEC *The merge gate's verdicts*): ``{carve_out, flags, review,
    events}`` for a PR that lifts finished ``until`` and ``event`` gates, its arguments and ``flags`` as
    ledger_lift_verdict()'s. ``carve_out`` says every file the PR changes is an open entry's and is, byte for byte,
    lift_gate()'s of the base's file for the gates its new Log lines name; otherwise ``review`` names the first
    condition that fails. ``events`` is, for a PR that passes, each ``event`` gate lifted as ``{id, gate,
    evidence}``, in id order and then Log order, and ``[]`` otherwise: this runs no check, so the caller runs them
    again while the PR is open. No board is read but by tripwire(). A ``Refused`` from tripwire(), which runs
    first, or from the dates and ``commits``, escapes; past them an unreadable text is a reason."""
    flags = tripwire(base_tree, head_tree, subject, repo)
    created = _verdict_day(created_at, "created_at")
    merged = None if merged_at is None else _verdict_day(merged_at, "merged_at")
    if merged is not None and merged < created:
        raise Refused(f"merged_at {merged} is before created_at {created}")
    if isinstance(commits, bool) or not isinstance(commits, int) or commits < 0:
        raise Refused(f"commits is the PR's commit count, not {commits!r}")
    return _sweep_lifts(base_tree, head_tree, files, subject, commits, created, merged, flags)


def _sweep_lifts(base_tree: Mapping[str, str], head_tree: Mapping[str, str], files: Sequence[str], subject: str,
                 commits: int, created: date, merged: date | None, flags: list) -> dict:
    """sweep_lifts_verdict()'s judgement, its dates read and ``flags`` in hand: person_pr_verdict() makes it too."""
    one = timedelta(days=1)
    first, last = created - one, min(created + one, merged or created + one)

    def review(kind: str, text: str) -> dict:
        return {"carve_out": False, "flags": flags, "review": [(kind, text)], "events": []}
    # 1. The subject.
    parts = sweep_subject_parts(subject or "")
    if parts is None:
        return review("sweep-subject", f"the commit's subject is not a gate sweep's: {subject!r}")
    if commits != 1:
        return review("sweep-commits", f"a sweep's PR is one commit, squash-merged; this has {commits}")
    # 2. The files.
    if _tree_ls(base_tree)(LEDGER_DIR) is None:
        return review("sweep-v1", "a v1 ledger's lifts are not recomputed — they take ordinary review")

    def open_files(tree: Mapping[str, str]) -> dict[str, str]:
        """Each open entry's file directly in LEDGER_DIR, to its id."""
        ls = _tree_ls(tree)
        out: dict[str, str] = {}
        for body in _tree_ledger(tree)[0].values():
            tid = _entries(body)[0]["id"]
            path = entry_path(LEDGER_DIR, tid, ls)
            if path is not None and "/" not in path[len(LEDGER_DIR) + 1:] and path in tree:
                out[path] = tid
        return out
    b_files, h_files = open_files(base_tree), open_files(head_tree)
    changed = {p for p in {*base_tree, *head_tree} if base_tree.get(p) != head_tree.get(p)}
    for f in sorted(changed | set(files)):
        if f not in b_files or b_files[f] != h_files.get(f):
            return review("sweep-files", f"the PR changes {f}, which is no file of an entry open at the base and "
                          "the head")
    if not changed or set(files) != changed:
        return review("sweep-files", f"the PR's files {sorted(set(files))} are not what its trees change "
                      f"{sorted(changed)}")
    # 3. Each entry's lifts.
    events: list[dict] = []
    lifted = 0
    for path in sorted(changed, key=lambda p: _num(b_files[p])):
        tid = b_files[path]
        try:
            new = _new_log(base_tree[path], head_tree[path])
        except Refused as e:
            return review("sweep-log", f"{tid}'s Log cannot be read: {e}")
        if not new:
            return review("sweep-log", f"{path} changes and {tid}'s Log gains no gate lifted line")
        text = base_tree[path]
        for rec in new:
            if rec["kind"] != "gate-lifted":
                return review("sweep-log", f"{tid}'s Log gains a line that is no gate lifted: {rec['text']}")
            gate, via = rec["gate"], rec["via"]
            if GATE_DECISION_RE.match(gate):
                return review("sweep-decision", f"{tid} lifts {gate}: a decision is its person's, never a sweep's")
            if via == "answer":
                return review("sweep-answer", f"{tid} lifts {gate} by a person's answer, which has no evidence to "
                              "check again")
            if not _real_day(rec["date"]):
                return review("sweep-log-date", f"{tid}'s Log date {rec['date']} is no day of the calendar")
            t = date.fromisoformat(rec["date"])
            if not first <= t <= last:
                return review("sweep-log-date", f"{tid}'s Log date {t} is outside {first} .. {last}")
            if via == "date" and gate[len("until "):] > created.isoformat():
                return review("sweep-until", f"{tid} lifts {gate}, a day after the PR's opening day {created}")
            try:
                text = lift_gate(text, gate, rec["by"], evidence=rec.get("evidence"), today=t)
            except Refused as e:
                return review("sweep-bytes", f"lift_gate refuses {tid}'s lift of {gate}: {e}")
            lifted += 1
            if via == "check":
                events.append({"id": tid, "gate": gate, "evidence": rec["evidence"]})
        if head_tree[path] != text:
            return review("sweep-bytes", f"{path} is not what lift_gate writes for its new Log lines, byte for byte")
    # 4. The count.
    if parts["n"] != lifted:
        return review("sweep-count", f"the subject counts {parts['n']} and the PR lifts {lifted}")
    return {"carve_out": True, "flags": flags, "review": [], "events": events}


@_tree_scoped
def ask_pr_verdict(base_tree: Mapping[str, str], head_tree: Mapping[str, str], files: Sequence[str], subject: str,
                   commits: int, created_at: date | datetime | str, merged_at: date | datetime | str | None,
                   repo: str) -> dict:
    """A tool's question's verdict (v3.6, SPEC *The merge gate's verdicts*): ``{carve_out, flags, review}`` for a PR
    that asks a person about one entry, its arguments and ``flags`` as ledger_lift_verdict()'s. ``carve_out`` says
    the diff is exactly one ask_gate() write and the one ``decide`` the sweep files for it; no person's press stands
    behind it, so the trees are the whole proof. Otherwise ``review`` names the first condition that fails, in the
    order below. The sweep is given the one entry, as the write gives it. A ``Refused`` from tripwire(), which runs
    first, or from the dates and ``commits``, escapes; past them an unreadable text is a reason."""
    flags = tripwire(base_tree, head_tree, subject, repo)
    created = _verdict_day(created_at, "created_at")
    merged = None if merged_at is None else _verdict_day(merged_at, "merged_at")
    if merged is not None and merged < created:
        raise Refused(f"merged_at {merged} is before created_at {created}")
    if isinstance(commits, bool) or not isinstance(commits, int) or commits < 0:
        raise Refused(f"commits is the PR's commit count, not {commits!r}")
    one = timedelta(days=1)

    def review(kind: str, text: str) -> dict:
        return {"carve_out": False, "flags": flags, "review": [(kind, text)]}
    # 1. The board.
    b_board, h_board = _tree_load(base_tree), _tree_load(head_tree)
    if b_board.form is None or h_board.form is None:
        return review("ask-no-board", f"the PR has no board at {BOARD_DIR}/ or {BOARD_V2_PATH} at its base or head")
    if b_board.form != "dir" or h_board.form != "dir":
        return review("ask-board-v2", "the PR's board is a v2 board at its base or head: a v3 writer writes none")
    people = board_people(b_board)
    if people is None:
        return review("ask-no-people", "the base board declares no People: line, so who may be asked is unchecked")
    # 2. The subject.
    parts = ask_subject_parts(subject or "")
    if parts is None:
        return review("ask-subject", f"the commit's subject is not a tool's question: {subject!r}")
    if commits != 1:
        return review("ask-subject", f"a question's PR is one commit, squash-merged; this has {commits}")
    tid, person = parts["id"], parts["person"]
    # 3. The entry.
    ls, h_ls = _tree_ls(base_tree), _tree_ls(head_tree)
    if ls(LEDGER_DIR) is None:
        return review("ask-entry", "a v1 ledger's question is not recomputed — it takes ordinary review")
    num = _num(tid)
    btext = _tree_ledger(base_tree)[0].get(num)
    if btext is None:
        return review("ask-entry", f"the base ledger holds no open {tid}")
    path = entry_path(LEDGER_DIR, _entries(btext)[0]["id"], ls)
    if path is None or "/" in path[len(LEDGER_DIR) + 1:] or base_tree.get(path) is None:
        return review("ask-entry", f"{tid} is not one open file directly in {LEDGER_DIR}/ at the base")
    htext = _tree_ledger(head_tree)[0].get(num)
    if htext is None or entry_path(LEDGER_DIR, _entries(htext)[0]["id"], h_ls) != path or head_tree.get(path) is None:
        return review("ask-entry", f"the head does not hold {path} open")
    # 4. The files.
    pre = BOARD_DIR + "/"
    changed = {p for p in {*base_tree, *head_tree} if base_tree.get(p) != head_tree.get(p)}
    if set(files) != changed:
        return review("ask-files", f"the PR's files {sorted(set(files))} are not what its trees change {sorted(changed)}")
    added = sorted(changed - {path})
    rel = added[0][len(pre):] if len(added) == 1 and added[0].startswith(pre) else ""
    if path not in changed or len(added) != 1 or "/" in rel or not rel.endswith(".md") or not is_item_id(rel[:-3]) \
            or added[0] in base_tree or added[0] not in head_tree:
        return review("ask-files", f"the PR changes {sorted(changed)}, and a question changes {path} and adds one "
                      f"item file directly in {BOARD_DIR}/")
    item_at = added[0]
    # 5. The question's note and sections.
    head = head_tree[path]
    last = ASK_NOTE_LINE_RE.fullmatch(head.removesuffix("\n").rpartition("\n")[2])
    if last is None or not _real_day(last.group("day")):
        return review("ask-sections", f"{path} does not end in the line - <day>: {ASK_NOTE}<nonce>")
    t, nonce = date.fromisoformat(last.group("day")), last.group("nonce")
    try:
        sections = _entry_sections(_entry_parts(canonical(head))[2])
    except Refused as e:
        return review("ask-sections", f"{path} does not read as one entry: {e}")
    words: dict[str, str] = {}
    for name in ("Ask", "Context", "Answers", "Lifts"):
        at = _keyed(sections, name.lower())
        lead_run = f"**{sections[at[0]][0]}**" if len(at) == 1 else ""
        if len(at) != 1 or not sections[at[0]][1].startswith(lead_run):
            return review("ask-sections", f"{path} does not hold exactly one {name} section")
        words[name] = sections[at[0]][1][len(lead_run):].removeprefix(" ").removesuffix("\n")
    # 6. The bytes.
    b_led, b_arch = load(LEDGER_DIR, ls, lambda p: base_tree.get(p))
    try:
        want = ask_gate(base_tree[path], person, words["Ask"], words["Context"], [words["Answers"]], [words["Lifts"]],
                        nonce, t, declared(b_led)[0])
    except Refused as e:
        return review("ask-bytes", f"ask_gate refuses the question: {e}")
    if head != want:
        return review("ask-bytes", f"{path} is not what ask_gate writes, byte for byte")
    # 7. The ledger's check, as the ledger writer's gate compares it.
    def same(r: dict) -> tuple:
        return r["kind"], r["id"], r["text"].lstrip("⚠ℹ ")
    h_led, h_arch = load(LEDGER_DIR, h_ls, lambda p: head_tree.get(p))
    rank_at = rank_path(LEDGER_DIR)
    before = {same(r) for r in check(b_led, b_arch, b_led, None, base_tree.get(rank_at), today=t)}
    new = [r for r in check(h_led, h_arch, b_led, None, head_tree.get(rank_at), today=t)
           if same(r) not in before and not r.get("standing") and r["level"] == "error" and r["kind"] != "cross-repo"]
    if new:
        return review("ask-check", "the head ledger adds: " + "; ".join(r["text"] for r in new))
    # 8. Who.
    if person.lower() not in {p.lower() for p in people}:
        return review("ask-people", f"{person} is not on the base board's People:")
    # 9. The item.
    item = parse_item(head_tree[item_at], rel)
    day = rel[:10]
    if item is None or item.id != rel[:-3] or not _real_day(day) or item.added != date.fromisoformat(day):
        return review("ask-item", f"{item_at} does not read as an item whose id carries its Added day")
    d = item.added
    try:
        got = sweep([head], [_tree_board(base_tree, repo)], {}, t, d, reask_days=0, repo=repo)
        decides = [x for its in got["to_file"].values() for x in its if x["kind"] == "decide"]
        if len(decides) != 1:
            return review("ask-item", f"the sweep files {len(decides)} decide items for {tid}, not one")
        x = decides[0]
        want_item = item_file(x["text"], day, day, None, None, x["context"], kind="decide", answers=x["answers"],
                              default=x["default"], detail=x["detail"], lifts=x["lifts"])
    except Refused as e:
        return review("ask-item", f"the sweep's item is refused: {e}")
    if head_tree[item_at] != want_item:
        return review("ask-item", f"{item_at} is not the decide the sweep files, byte for byte")
    # 10. The dates.
    if not (created - one <= t <= min(created + one, merged or created + one)):
        return review("ask-date", f"the Log date {t} is outside {created - one} .. "
                      f"{min(created + one, merged or created + one)}")
    if not (created - one <= d <= (merged or created) + one):
        return review("ask-date", f"the Added date {d} is outside {created - one} .. {(merged or created) + one}")
    # 11. No flag.
    if flags:
        return review("ask-flagged", "the tripwire flags the PR")
    return {"carve_out": True, "flags": flags, "review": []}


def _board_file_place(rel: str) -> bool:
    """Whether a path relative to a board's directory is one the verdicts read (v3.0): a file directly in it, or
    one directly under `archive/<YYYY-MM>/`."""
    parts = rel.split("/")
    return len(parts) == 1 or (len(parts) == 3 and parts[0] == BOARD_ARCHIVE and bool(BOARD_MONTH_RE.fullmatch(parts[1])))


def _one_items_change(changed: list[str], base_tree: Mapping[str, str], head_tree: Mapping[str, str]
                      ) -> tuple[str, str] | None:
    """(the base file, the head file) of the board's changed paths (each relative to its directory) when they are
    one item's (v3.0, SPEC *The merge gate's verdicts* (b)): one open `<id>.md` changed in place, or one open
    `<id>.md` removed and `archive/<YYYY-MM>/<id>.md` added, the same id; else None.

    A verdict fixture holds each condition but the three marked *implied*, which another one here always backs."""
    pre = BOARD_DIR + "/"

    def open_name(rel: str) -> bool:
        # the "/" test is implied: is_item_id() matches the whole name, and an id holds no "/"
        return "/" not in rel and rel.endswith(".md") and is_item_id(rel[:-3])
    if len(changed) == 1:
        rel = changed[0]
        return (rel, rel) if open_name(rel) and pre + rel in base_tree and pre + rel in head_tree else None
    if len(changed) != 2:
        return None
    moved = [r for r in changed if r.startswith(BOARD_ARCHIVE + "/")]
    opened = [r for r in changed if open_name(r)]
    if len(moved) != 1 or len(opened) != 1:
        return None
    a, o = moved[0], opened[0]
    parts = a.split("/")
    if len(parts) != 3 or not BOARD_MONTH_RE.fullmatch(parts[1]) or parts[2] != o:
        return None
    # a changed path is in one tree at least, so "o not in base" is implied by "o in head", "a not in head" by "a in base"
    if pre + o not in base_tree or pre + o in head_tree or pre + a in base_tree or pre + a not in head_tree:
        return None
    return o, a


# ---------------------------------------------------------------------------------------------
# Text a person reads (v3.2): one plain sentence, answers that say who acts, a title with no labels
# ---------------------------------------------------------------------------------------------


class PersonTextProblem(NamedTuple):
    """One problem of text a person reads (SPEC *Text a person reads*): its rule (1 to 4), whether a writer
    refuses the write for it (rules 1 to 3), and one line saying what failed and its cure."""

    rule: int
    refuse: bool
    line: str


SENTENCE_WORDS = 25
CODE_EXTS = ("py", "md", "yml", "yaml", "toml", "json", "jsonl", "sh", "js", "ts", "html", "css",
             "txt", "cfg", "ini", "lock", "log", "sql", "csv")
# The plain-English actors (the I-forms are matched case-sensitively, apart: _pt_I_FORMS).
ACTOR_WORDS = ("me", "my", "myself", "you", "you'll", "you're", "you've", "you'd", "your", "yourself",
               "we", "we'll", "we're", "we've", "we'd", "us", "our", "nobody", "no one")
_pt_I_FORMS = ("I", "I'll", "I'm", "I've", "I'd")
_pt_ABBREVIATIONS = frozenset((
    "e.g", "i.e", "vs", "etc", "cf", "mr", "mrs", "ms", "dr", "jr", "sr", "st", "no", "approx", "est", "a.m",
    "p.m", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"))
_pt_SI, _pt_SO = "", ""  # a stand-in's bounds: private-use characters, no letter, digit or space
_pt_STANDIN_RE = re.compile(f"{_pt_SI}(\\d+){_pt_SO}")
_pt_CLOSERS = ")]}\"'*_"
_pt_LEAD_STRIP = "([{\"'*_"
_pt_TRAIL_STRIP = ".,;:!?" + _pt_CLOSERS
_pt_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})[ \t]*$")
_pt_BACKTICKS_RE = re.compile(r"`+")
_pt_LINK_TARGET_RE = re.compile(f"\\]\\([^)\\n{_pt_SI}]*\\)")
_pt_URL_RE = re.compile(f"https?://[^\\s{_pt_SI}]*")  # ends at whitespace or a stand-in (TD-260)
_pt_STOP_RE = re.compile(r"[.?!](?=[" + re.escape(_pt_CLOSERS) + r"]*\s)")
_pt_FILE_RE = re.compile(r"[\w.-]*\w\.(?:" + "|".join(CODE_EXTS) + r")(?::\d+)?", re.IGNORECASE)
_pt_CALL_RE = re.compile(r"(?P<name>[A-Za-z_][\w.]*)\((?!e?s\))")
_pt_SNAKE_RE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")
_pt_DOTTED_RE = re.compile(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*){2,}", re.IGNORECASE)
_pt_UPPER_RE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_pt_CAMEL_RE = re.compile(r"[a-z]+[A-Z]\w*")
_pt_RANGE_RE = re.compile(r"\w\.\.\w")
_pt_COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")
_pt_BACKSLASH_RE = re.compile(r"\w\\\w")
_pt_BOUND_BEFORE, _pt_BOUND_AFTER = r"(?<![\w'/-])", r"(?![\w'/-]|\.\w)"


@dataclass
class _pt_Read:
    """Text as the check reads it: the read text (stand-ins in place of spans and fences, link targets and
    bare URLs dropped), each stand-in's spelling, and its words as ``(start, end, piece, word)`` — ``word``
    the stripped word, or None for a piece holding a stand-in."""

    text: str
    spellings: list[str]
    words: list[tuple[int, int, str, str | None]]


def _pt_fold(text: str) -> str:
    """The quotes folded; a CRLF or a lone CR read as a line break; and the stand-in's own characters, should the
    text hold them, read as U+FFFD, so no caller's text is taken for a stand-in."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(_pt_SI, "\ufffd").replace(_pt_SO, "\ufffd")
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def _pt_fences(text: str, spellings: list[str]) -> str:
    """``text`` with each fenced block replaced by a stand-in (SPEC *The text read*)."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = FENCE_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        fence = m.group("fence")
        j = i + 1
        while j < len(lines):
            c = _pt_FENCE_CLOSE_RE.match(lines[j])
            if c and c.group("fence")[0] == fence[0] and len(c.group("fence")) >= len(fence):
                break
            j += 1
        spellings.append("a code block")
        out.append(f"{_pt_SI}{len(spellings) - 1}{_pt_SO}")
        i = j + 1
    return "\n".join(out)


def _pt_spans(text: str, spellings: list[str]) -> str:
    """``text`` with each code span replaced by a stand-in: a run of n backticks, text holding no run of
    exactly n backticks, no blank line and no fenced block's stand-in, then n backticks; a backtick with no
    partner is plain (TD-287)."""
    out: list[str] = []
    pos = 0
    runs = list(_pt_BACKTICKS_RE.finditer(text))
    k = 0
    while k < len(runs):
        opener = runs[k]
        n = len(opener.group())
        close = next((r for r in runs[k + 1:] if len(r.group()) == n), None)
        inside = text[opener.end():close.start()] if close is not None else ""
        if close is None or _pt_SI in inside or re.search(r"\n[ \t]*\n", inside):
            k += 1
            continue
        out.append(text[pos:opener.start()])
        spellings.append(text[opener.start():close.end()])
        out.append(f"{_pt_SI}{len(spellings) - 1}{_pt_SO}")
        pos = close.end()
        k = runs.index(close) + 1
    out.append(text[pos:])
    return "".join(out)


def _pt_drop_url(m: re.Match) -> str:
    url = m.group()
    kept = url.rstrip(".,;:!?" + _pt_CLOSERS)
    return url[len(kept):]


def _pt_read(text: str) -> _pt_Read:
    spellings: list[str] = []
    text = _pt_spans(_pt_fences(_pt_fold(text), spellings), spellings)
    text = _pt_URL_RE.sub(_pt_drop_url, _pt_LINK_TARGET_RE.sub("]", text))
    words: list[tuple[int, int, str, str | None]] = []
    for m in re.finditer(r"\S+", text):
        piece = m.group()
        if _pt_SI in piece:
            words.append((m.start(), m.end(), piece, None))
            continue
        word = piece.lstrip(_pt_LEAD_STRIP).rstrip(_pt_TRAIL_STRIP)
        if word.endswith("'s"):
            word = word[:-2]
        if any(ch.isalnum() for ch in word):
            words.append((m.start(), m.end(), piece, word))
    return _pt_Read(text, spellings, words)


def _pt_is_path(word: str) -> bool:
    if word.startswith(("/", "~/", "./", "../")) or _pt_BACKSLASH_RE.search(word):
        return True
    parts = word.split("/")
    if len(parts) >= 3:
        return any(any(ch.isalpha() for ch in p) for p in parts)
    return len(parts) == 2 and _pt_FILE_RE.fullmatch(parts[1]) is not None


def _pt_word_token(piece: str, word: str) -> str | None:
    """A word's code token, spelled as SPEC says, or None."""
    for m in _pt_CALL_RE.finditer(piece):
        return m.group("name") + "()"
    if (_pt_is_path(word) or _pt_FILE_RE.fullmatch(word) or _pt_SNAKE_RE.fullmatch(word) or _pt_DOTTED_RE.fullmatch(word)
            or _pt_UPPER_RE.fullmatch(word) or _pt_CAMEL_RE.fullmatch(word) or _pt_RANGE_RE.search(word)
            or (_pt_COMMIT_RE.fullmatch(word) and any(c.isdigit() for c in word) and any(c.isalpha() for c in word))
            or (word.startswith("--") and len(word) > 2 and word[2].isalpha())):
        return word
    return None


def _pt_tokens(r: _pt_Read, label: Callable[[str], bool] | None = None) -> list[str]:
    """The read text's code tokens (and, with ``label``, its labels), in place order, each distinct once."""
    found: list[str] = []
    for _, _, piece, word in r.words:
        if word is None:
            got = [r.spellings[int(i)] for i in _pt_STANDIN_RE.findall(piece)]
        else:
            tok = _pt_word_token(piece, word)
            got = [tok] if tok is not None else ([word] if label is not None and label(word) else [])
        found.extend(t for t in got if t not in found)
    return found


def code_tokens(text: str) -> list[str]:
    """The code tokens of ``text`` (SPEC *Text a person reads*, *A code token*): in the order of their place in
    the text, each distinct token once — a code span as written, a fenced block as ``a code block``, a call as
    its name and ``()``, any other as the stripped word."""
    return _pt_tokens(_pt_read(text))


def _pt_list(items: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``, and from four ``a, b, c and <k> more``."""
    items = list(dict.fromkeys(items))
    if len(items) > 3:
        return f"{', '.join(items[:3])} and {len(items) - 3} more"
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _pt_sentence_parts(r: _pt_Read, question: bool, max_words: int) -> list[str]:
    if not r.words:
        return ["it is empty"]
    parts = []
    if len(r.words) > max_words:
        parts.append(f"this has {len(r.words)} words")
    last = r.words[-1][0]
    for m in _pt_STOP_RE.finditer(r.text):
        if m.start() >= last:
            break
        if m.group() == ".":
            run_start = m.start()
            while run_start and r.text[run_start - 1] == ".":
                run_start -= 1
            run_end = m.end()
            while run_end < len(r.text) and r.text[run_end] == ".":
                run_end += 1
            if run_end - run_start >= 3:
                continue
            before = r.text[:m.start()].rsplit(None, 1)
            if before and before[-1].lstrip(_pt_LEAD_STRIP).lower() in _pt_ABBREVIATIONS and \
                    not r.text[:m.start()].endswith(tuple(" \t\n")):
                continue
        parts.append("this has a sentence end inside it (write it without the stop)")
        break
    if question:
        end = r.text.rstrip().rstrip(_pt_CLOSERS + " \t\r\n")
        if not end.endswith("?"):
            parts.append("this does not end in ?")
    return parts


def _pt_rule1_line(parts: list[str], question: bool, max_words: int) -> str:
    head = (f"rule 1: the question is one plain sentence of at most {max_words} words ending in ?" if question
            else f"rule 1: the sentence is one plain sentence of at most {max_words} words")
    return f"{head}: {'; '.join(parts)}"


def sentence_problems(text: str, *, question: bool, max_words: int) -> list[PersonTextProblem]:
    """Rule 1's sentence alone (SPEC *One sentence*): empty, more than ``max_words`` words, a sentence end inside,
    and, for a ``question``, an end that is not ``?``; never its code. [] when it is one sentence."""
    parts = _pt_sentence_parts(_pt_read(text), question, max_words)
    return [PersonTextProblem(1, True, _pt_rule1_line(parts, question, max_words))] if parts else []


def _pt_entries(name: str, values: Sequence[str] | None, *, trim: bool = False) -> list[str]:
    """A caller's list, checked (SPEC *Text a person reads*): an empty entry or one holding a line break is a
    ``ValueError``; with ``trim``, trimmed and its whitespace collapsed first (``actors``)."""
    out = []
    for v in values or ():
        if not isinstance(v, str) or "\n" in v or "\r" in v:
            raise ValueError(f"{name}: an entry holds a line break: {v!r}")
        if trim:
            v = " ".join(v.split())
        if not v:
            raise ValueError(f"{name}: an empty entry")
        out.append(v)
    return out


def _pt_actor_re(actors: Sequence[str], people: Sequence[str]) -> re.Pattern:
    alts = [f"(?-i:{'|'.join(re.escape(f) for f in sorted(_pt_I_FORMS, key=len, reverse=True))})"]
    alts += [re.escape(w) for w in sorted(ACTOR_WORDS, key=len, reverse=True)]
    alts += [re.escape(a) + r"(?:'s|s)?" for a in actors]
    alts += [re.escape(p) + r"(?:'s)?" for p in people]
    return re.compile(f"{_pt_BOUND_BEFORE}(?:{'|'.join(alts)}){_pt_BOUND_AFTER}", re.IGNORECASE)


def _pt_names_actor(text: str, actor_re: re.Pattern) -> bool:
    words = " ".join(w if w is not None else _pt_SI for _, _, _, w in _pt_read(text).words)
    return actor_re.search(words) is not None


def _pt_unmarked(answer: str) -> str:
    label, sep, cons = answer.partition(CONSEQUENCE_SEP)
    label = DEFAULT_MARK_RE.sub("", label.strip()) or label.strip()
    if sep:
        cons = DEFAULT_MARK_RE.sub("", cons.strip())
        return f"{label}{sep}{cons}".strip()
    return label


def person_text_problems(sentence: str | None, answers: Sequence[str] = (), context: str | None = None, *,
                         question: bool, people: Sequence[str] | None = (), actors: Sequence[str] = (),
                         default: str | None = None) -> list[PersonTextProblem]:
    """Rules 1, 2 and 4 of text a person reads (SPEC *Text a person reads*): ``sentence`` one plain sentence
    with no code token (None reads no rule 1), each answer and ``default`` naming an actor, and ``context``'s
    code tokens named in one warning. [] when the text passes; in rule order."""
    acts = _pt_entries("actors", actors, trim=True)
    names = _pt_entries("people", people)
    problems: list[PersonTextProblem] = []
    if sentence is not None:
        r = _pt_read(sentence)
        parts = _pt_sentence_parts(r, question, SENTENCE_WORDS)
        tokens = _pt_tokens(r) if r.words else []
        if tokens:
            parts.append(f"the code token{'s' if len(tokens) > 1 else ''} {_pt_list(tokens)}")
        if parts:
            problems.append(PersonTextProblem(1, True, _pt_rule1_line(parts, question, SENTENCE_WORDS)))
    actor_re = _pt_actor_re(acts, names)
    cure = "say who: I'll…, you…" + (f", or {actors[0]}…" if acts else "")

    def says_who(answer: str) -> bool:
        label, cons, _ = split_answer(answer)
        return _pt_names_actor(cons if is_form(label) else f"{label} {cons}", actor_re)

    for i, answer in enumerate(answers, 1):
        if not says_who(answer):
            problems.append(PersonTextProblem(2, True, f"rule 2: answer {i} names nobody who acts — {cure}"))
    if default is not None:
        same = any(split_answer(default)[0] == split_answer(a)[0] or _pt_unmarked(default) == _pt_unmarked(a)
                   for a in answers)
        if not same and not says_who(default):
            problems.append(PersonTextProblem(2, True, f"rule 2: the default names nobody who acts — {cure}"))
    if context is not None:
        tokens = code_tokens(context)
        if tokens:
            problems.append(PersonTextProblem(
                4, False, f"rule 4: the person reads the context in plain words: {_pt_list(tokens)} go behind the link"))
    return problems


def title_problems(title: str, *, coined: Sequence[str] = (), labels: Sequence[str] = ()) -> list[PersonTextProblem]:
    """Rule 3 (SPEC *Text a person reads*, *A label*): a title holds no code token and no label — the format's
    ``TD-n`` and ``<repo>#TD-n``, a word matching one of the caller's ``labels`` patterns, or one of its
    ``coined`` words. [] when it is plain words."""
    words = _pt_entries("coined", coined)
    for w in words:
        if any(ch.isspace() for ch in w):
            raise ValueError(f"coined: an entry holds whitespace: {w!r}")
    pats = []
    for p in _pt_entries("labels", labels):
        try:
            pats.append(re.compile(p))
        except re.error as e:
            raise ValueError(f"labels: not a regular expression: {p!r} ({e})") from None
    coined_re = (re.compile(f"(?:{'|'.join(re.escape(w) for w in words)})(?:e?s)?", re.IGNORECASE)
                 if words else None)

    ref_label = re.compile(rf"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+#{ID_SHAPE}|{_bare_id()}")

    def is_label(word: str) -> bool:
        return (ref_label.fullmatch(word) is not None or any(p.fullmatch(word) for p in pats)
                or (coined_re is not None and coined_re.fullmatch(word) is not None))

    found = _pt_tokens(_pt_read(title), is_label)
    return [PersonTextProblem(3, True, f"rule 3: a title is plain words: {_pt_list(found)} belong in the body")] \
        if found else []


# ---------------------------------------------------------------------------------------------
# A moved ledger (v4.0, SPEC *A moved ledger*): what needs a person is on its entry
# ---------------------------------------------------------------------------------------------

MOVED_MAJOR = 4  # a ledger that declares this major, or a later one, is a moved repo's
GATE_FIELDS = ("due", "asks again", "doer", "scope")  # header fields read only beside a person's gate
ANSWERED_DAYS = 3  # an answer reads `answered` for this many days from its date, then `returned`
NOT_CLEAR = "not clear"  # the press that asks for other words and answers nothing
LIVE_REF_RE = re.compile(r"^Live ref:(?P<value>.*)$", re.MULTILINE)


def _preamble_line(ledger: str, rx: re.Pattern) -> str | None:
    """The value of the first line ``rx`` matches in a ledger's preamble, stripped, or None."""
    for ln in _ledger_preamble(ledger).splitlines():
        m = rx.match(ln.rstrip())
        if m:
            return m.group(1).strip()
    return None


def ledger_people(ledger: str) -> list[str] | None:
    """The names the ledger's ``People:`` preamble line lists, as written — ``[]`` for a line with none, None
    with no line. ``ledger`` is ``load()``'s ledger text, or its ``README.md``. Read as board_people() reads a
    board's."""
    value = _preamble_line(ledger, PEOPLE_RE)
    return None if value is None else [n.strip() for n in value.split(",")] if value else []


def ledger_answered_by(ledger: str) -> str | None:
    """The ledger's ``Answered by:`` value as written, or None with no line (which means ``owner``)."""
    return _preamble_line(ledger, ANSWERED_BY_RE)


def ledger_delegates(ledger: str) -> list[tuple[str, str | None, list[str] | None]] | None:
    """The grants the ledger's ``Delegates:`` line makes, as board_delegates() gives a board's, or None."""
    value = _preamble_line(ledger, DELEGATES_RE)
    return None if value is None else _grants(value)


def ledger_not_answers(ledger: str) -> list[str] | None:
    """The texts the ledger's ``Not answers:`` line declares, as board_not_answers() gives a board's, or None."""
    value = _preamble_line(ledger, NOT_ANSWERS_RE)
    return None if value is None else parse_answers_value(value)


def live_ref(ledger: str) -> str | None:
    """The ledger's ``Live ref:`` value, ``<repo>@<ref>`` as written, or None with no line or an empty one. The
    package copies it and reads nothing into it."""
    return _preamble_line(ledger, LIVE_REF_RE) or None


def _ledger_line_problems(ledger: str) -> list[str]:
    """The faults of a moved ledger's ``People:``, ``Answered by:``, ``Delegates:`` and ``Not answers:`` lines,
    each as the board's of that name is faulted. A missing line is no fault."""
    pre = _ledger_preamble(ledger)
    found = (_people_problems(pre) + _answered_by_problems(pre) + _not_answers_problems(pre)
             + _delegates_problems(pre, False, ledger_people(ledger)))
    return [why.replace("board's `People:`", "ledger's `People:`") for _, why in found if not why.startswith("ℹ")]


def _ledger_lines(ledger: str) -> list[str]:
    """The preamble lines whose change makes their flags the edit's own."""
    rxs = (PEOPLE_RE, ANSWERED_BY_RE, DELEGATES_RE, NOT_ANSWERS_RE)
    return [ln.rstrip() for ln in _ledger_preamble(ledger).splitlines() if any(r.match(ln.rstrip()) for r in rxs)]


def _sections_of(text: str) -> dict[str, list[str]]:
    """One entry's named sections, {key: [the words after each lead]}, comments dropped; {} for an entry
    ``_entry_parts()`` refuses, read from its heading down as ``_has_ask()`` reads one."""
    text = COMMENT_RE.sub("", text).replace("\r\n", "\n")
    try:
        body = _entry_parts(text)[2]
    except Refused:
        body = text.split("\n", 1)[1] if "\n" in text else ""
    out: dict[str, list[str]] = {}
    for lead, section in _entry_sections(body):
        if lead is not None:
            out.setdefault(_section_key(lead), []).append(section[len(lead) + 4:].strip())
    return out


def _line_of(words: str) -> str:
    """A data field's value: its lead's line alone."""
    return words.split("\n", 1)[0].strip()


def _is_look(got: Mapping) -> bool:
    """``entry_answers()``'s result is a look's: the pair ``Works | Not right: <what>``, lifting on ``Works``."""
    labels = tuple(split_answer(a)[0] for a in got["answers"])
    return labels == LIVE_LOOK_ANSWERS and got["lifts"] == ["Works"]


def person_gate(text: str) -> dict | None:
    """The person's gate of one entry of a moved ledger (v4.0, SPEC *A moved ledger*) and what is written with
    it, or None when its ``Blocked by`` names no ``decision`` and no ``step`` (of two, which ``check()`` flags,
    the first decision, else the first step). ``text`` is the entry's; a ledger below ``MOVED_MAJOR`` has no
    such reading, so the caller asks ``format_major()`` first.

    ``{kind, person, sentence, last, look, answers, context, recommended, caveats, covers, due, asks_again,
    doer, scope}``: ``kind`` is ``decision`` or ``step``; ``sentence`` the Ask, or the one of ``**Step:**`` and
    ``**Last step:**``, or None when it has none (or a step both); ``last`` whether it is a last step; ``look``
    whether it is a step with a look's pair; ``answers`` ``entry_answers()``'s result, or None where there are
    none or they cannot be offered; ``context``, ``recommended`` and ``caveats`` those sections' words or None;
    ``covers`` the ids a decision's ``**Covers:**`` lists (``[]`` beside a step); ``due`` and ``asks_again`` a
    day ``YYYY-MM-DD`` or None; ``doer`` a step's ``(kind, name)`` as doer_value() reads it, or None; ``scope``
    a decision's word, or None."""
    found = entries(COMMENT_RE.sub("", text))
    if not found:
        return None
    e = found[0]
    g = parse_gates(e["blocked_raw"], moved=True)
    if not g["decisions"] and not g["steps"]:
        return None
    kind = "decision" if g["decisions"] else "step"
    return {"kind": kind, "person": g[f"{kind}s"][0], **_gate_written(text, e, kind)}


def _gate_written(text: str, e: Mapping, kind: str) -> dict:
    """What one entry holds beside its ``kind`` gate (``person_gate()``'s keys but ``kind`` and ``person``), ``e``
    the entry's record."""
    sections = _sections_of(text)
    fields = e["fields"]

    def section(key: str) -> str | None:
        return next((w for w in sections.get(key, []) if w), None)

    def day(name: str) -> str | None:
        words = (fields.get(name) or "").split()
        return words[0] if words and _real_day(words[0]) else None

    try:
        answers = entry_answers(text)
    except Refused:
        answers = None
    sentence, last = None, False
    if kind == "decision":
        asks = [_line_of(w) for w in sections.get("ask", [])] + [(fields.get("ask") or "").strip()]
        sentence = next((a for a in asks if a), None)
    else:
        steps = [(k == "last step", _line_of(w)) for k in ("step", "last step") for w in sections.get(k, [])]
        if len(steps) == 1:
            last, sentence = steps[0][0], steps[0][1] or None
    covers = []
    if kind == "decision":
        named = _line_of(section("covers") or "")
        covers = [x.strip() for x in named.split(",") if ID_ITEM_RE.match(x.strip())]
    scope = (fields.get("scope") or "").split()
    return {"sentence": sentence, "last": last,
            "look": kind == "step" and answers is not None and _is_look(answers), "answers": answers,
            "context": section("context"), "recommended": section("recommended"), "caveats": section("caveats"),
            "covers": covers, "due": day("due"), "asks_again": day("asks again"),
            "doer": doer_value((fields.get("doer") or "").strip()) if kind == "step" else None,
            "scope": scope[0] if kind == "decision" and scope and is_person(scope[0]) else None}


def answer_standing(text: str, gate: str, not_answers: Sequence[str] | None = None) -> dict | None:
    """The answer that stands on ``gate`` (as written in Blocked by) on one entry (v4.0, SPEC *A moved ledger*),
    or None: of its ``gate added``, ``asked again`` and ``answered`` Log lines the newest, in file order, is
    ``answered``. A ``kept waiting`` line after it leaves it standing, but for one after an answer that answers
    nothing — **Not clear**, or a text of ``not_answers`` (``ledger_not_answers()``) — which it settles.
    ``{date, words, by, delegate, scope}``, the last two None unless a delegate gave it."""
    key, found = _gate_key(gate), None
    try:
        recs = log_lines(text)
    except Refused:
        return None
    for rec in recs:
        if rec["kind"] not in ("gate-added", "asked-again", "answered", "kept-waiting") or \
                _gate_key(rec["gate"]) != key:
            continue
        if rec["kind"] == "answered":
            found = rec
        elif rec["kind"] != "kept-waiting":
            found = None
        elif found and _answers_nothing(found["label"], not_answers):
            found = None
    if found is None:
        return None
    return {"date": found["date"], "words": found["label"], "by": found["by"], "delegate": found["delegate"],
            "scope": found["scope"]}


def _answers_nothing(label: str, not_answers: Sequence[str] | None) -> bool:
    return _answer_text(label) == NOT_CLEAR or not_an_answer(label, not_answers)


def _person_gate_flags(flags: _Flags, e: Mapping, texts: Mapping[str, str], parent: Mapping | None, g: Mapping,
                       listed: set[str], people: list[str] | None) -> None:
    """A moved entry's ``two-person-gates``, ``gate-person-unknown`` and ``gate-no-sentence``."""
    tid = e["id"]
    gates = [("decision", w) for w in g["decisions"]] + [("step", w) for w in g["steps"]]
    if not gates:
        return
    if len(gates) > 1:
        flags.add(f"ℹ {tid}: Blocked by names {', '.join(f'{k} ({w})' for k, w in gates)} — an entry carries one "
                  "person's gate at a time: give what comes second an entry of its own", tid, "blocked by",
                  "two-person-gates")
    for kind, who in gates:
        if who.lower() not in listed:
            why = "the ledger's README has no `People:` line" if people is None else \
                f"the ledger's `People:` does not list {who}"
            flags.add(f"ℹ {tid}: {kind} ({who}), and {why} — a gate names a person who may be asked", tid,
                      "blocked by", "gate-person-unknown")
    text = texts.get(tid, "")
    sections = _sections_of(text)
    for kind, who in dict(gates).items():
        if kind == "decision":
            if any(_line_of(w) for w in sections.get("ask", [])) or (e["fields"].get("ask") or "").strip() \
                    or (parent is not None and _covered(tid, who, parent, texts)):
                continue
            why = f"decision ({who}) and the entry has no **Ask:** — say what the person owes, a go included"
        else:
            said = [_line_of(w) for k in ("step", "last step") for w in sections.get(k, [])]
            if len(said) == 1 and said[0]:
                continue
            why = f"step ({who}) " + ("and the entry has no **Step:** and no **Last step:**" if not any(said)
                                      else "and the entry has more than one **Step:** or **Last step:**") + \
                " — write one, the step in one sentence"
        flags.add(f"ℹ {tid}: {why}", tid, "blocked by", "gate-no-sentence")


def _covered(tid: str, who: str, parent: Mapping, texts: Mapping[str, str]) -> bool:
    """``tid``, Part of ``parent``, is covered by it: the parent carries ``decision (who)`` and its
    ``**Covers:**`` lists the part."""
    if who.lower() not in {w.lower() for w in parse_gates(parent["blocked_raw"], moved=True)["decisions"]}:
        return False
    named = next(iter(_sections_of(texts.get(parent["id"], "")).get("covers", [])), "")
    return any(ID_ITEM_RE.match(x.strip()) and _num(x.strip()) == _num(tid) for x in _line_of(named).split(","))


# ---------------------------------------------------------------------------------------------
# The format version
# ---------------------------------------------------------------------------------------------

FORMAT_MAJOR = 4  # the newest ledger major this module reads; 3 is a board's alone (BOARD_MAJOR)
VERSION_RE = re.compile(r"^Ledgerboard:\s*(\d+)\s*$", re.MULTILINE)


def format_major(text: str) -> int:
    """The major version a ledger or board declares on its `Ledgerboard: N` preamble line (before its
    first entry or item); 1 when none. A reader calls ``version_problem`` before it trusts what it
    parsed."""
    pre = COMMENT_RE.sub("", _numbered_part(text))
    first = re.search(r"^(?:## [A-Z]{2,6}-\d+:|\s*-\s*\[[ xX]\]\s)", pre, re.MULTILINE)  # the first entry or item
    m = VERSION_RE.search(pre[: first.start() if first else len(pre)])
    return int(m.group(1)) if m else 1


def version_problem(text: Board | str) -> str | None:
    """Why this module must not read `text`, or None: a declared major newer than it knows. Given a ``Board``
    (v3.0), its ``major`` against ``BOARD_MAJOR``; given text, the ledger's check, against ``FORMAT_MAJOR``."""
    if isinstance(text, Board):
        if text.major is not None and text.major > BOARD_MAJOR:
            return (f"this board declares Ledgerboard: {text.major}, newer than this ledgerboard.py reads "
                    f"({BOARD_MAJOR}) — vendor a newer release; nothing was read")
        return None
    major = format_major(text)
    if major == BOARD_MAJOR:
        return (f"this file declares Ledgerboard: {major}, a board's version that no ledger has (a ledger is 1, 2 or "
                f"{FORMAT_MAJOR}) — nothing was read")
    if major > FORMAT_MAJOR:
        return (f"this file declares Ledgerboard: {major}, newer than this ledgerboard.py reads "
                f"({FORMAT_MAJOR}) — vendor a newer release; nothing was read")
    return None


@_texts_scoped
def person_needs(entries: Iterable[str], today: date | str, resolve: Resolve | None = None) -> list[dict]:
    """What waits on a person, read from the ledger's entries alone (v4.0, SPEC *What waits on a person*): one
    record for each gate of an open entry that names a person, in entry-number order, then the gate order. The gates
    are ``decision (<person>)`` and, in a ledger that declares ``MOVED_MAJOR``, ``step (<person>)``; there a covered
    part's decision gives no record.

    A record is ``{id, person, kind, state, sentence, last, answers, recommended, caveats, context, asks_again,
    answered, due, overdue, doer, scope, covers}``. ``state`` is the first that holds of ``answered``, ``waiting``,
    ``returned``, ``early`` and ``now``; below ``MOVED_MAJOR`` it is ``waiting`` (``_not_yet_given()``), ``early``
    or ``now``, and every key after ``sentence`` is empty. ``sentence`` is the gate's Ask or step, else the title.

    ``entries`` are the ledger's and the archive's texts, as ``sweep()`` takes them; the ledger's version and its
    ``Not answers:`` are read from the text that declares it, so pass the ledger as ``load()`` gives it, its
    preamble with it. ``today`` is the UTC date; ``resolve`` is ``pickable()``'s resolver, asked whether a
    ``<repo>#TD-n`` blocker is in flight (one that raises propagates; with none, another repo's entry is not).

    An entry with no number yet (a moved ledger's) has its records too, ``id`` its file (``unnumbered/<name>.md``),
    after the numbered entries' and in file-name order."""
    day = date.fromisoformat(utc_day(today, "person_needs()'s today"))
    files: dict[str, str] = {}
    held = []
    for t in entries:
        t, found = _placeheld(str(t or ""))
        held.append(t)
        files.update(found)
    entries = held
    ledger = next((t for t in entries if format_major(t) >= MOVED_MAJOR), None)
    moved = ledger is not None
    declared = ledger_not_answers(ledger) if moved else None
    with one_run():
        texts, raws, open_texts = _read_entry_texts(entries)
        gone = _archived_status("\n\n".join(texts[n] for n in sorted(texts) if n not in open_texts))
        records = {n: _entries(open_texts[n])[0] for n in sorted(open_texts)}
        parts: dict[int, list[int]] = {}
        for n, e in records.items():
            parent, _ = parse_part_of(e["part_of_raw"])
            if parent:
                parts.setdefault(_num(parent), []).append(n)
        out = []
        for num, e in records.items():
            text = open_texts[num]
            parent, _ = parse_part_of(e["part_of_raw"])
            above = records.get(_num(parent)) if parent else None
            g = parse_gates(e["blocked_raw"], moved)
            seen: set[str] = set()
            for kind, who in [("decision", w) for w in g["decisions"]] + [("step", w) for w in g.get("steps", ())]:
                gate = f"{kind} ({who})"
                if _gate_key(gate) in seen:
                    continue  # a gate written twice is one gate
                seen.add(_gate_key(gate))
                if moved and kind == "decision" and above is not None \
                        and _covered(e["id"], who, above, {above["id"]: open_texts[_num(parent)]}):
                    continue  # a covered part waits on its parent's question, which has the record
                record = {"id": e["id"], "person": who, "kind": kind, "state": "now", "sentence": None,
                          "last": False, "answers": [], "recommended": None, "caveats": None, "context": None,
                          "asks_again": None, "answered": None, "due": None, "overdue": False, "doer": None,
                          "scope": None, "covers": []}
                if moved:
                    _moved_need(record, text, e, gate, day, declared)
                    if kind == "decision":
                        record["covers"] = [records[n]["id"] for n in parts.get(num, ())
                                            if _covered(records[n]["id"], who, e, {e["id"]: text})
                                            and _carried(open_texts[n], gate, moved) is not None]
                elif _not_yet_given(text, gate, day):
                    record["state"] = "waiting"
                if record["state"] == "now" and _deferred(num, gate, open_texts, gone, resolve, moved=moved):
                    record["state"] = "early"
                sentence = record["sentence"] if moved else _entry_ask(raws[num], "")
                record["sentence"] = sentence or e["title"] or f"{e['id']} waits on {gate}"
                record["id"] = files.get(record["id"], record["id"])
                out.append(record)
    return out


def _moved_need(record: dict, text: str, e: Mapping, gate: str, day: date,
                not_answers: Sequence[str] | None) -> None:
    """One record of ``person_needs()`` filled from a moved ledger's entry: what is written with the gate, and
    ``answered``, ``waiting`` or ``returned`` where one holds; the state is left ``now`` otherwise."""
    kind = record["kind"]
    got = _gate_written(text, e, kind)
    offered = got["answers"] if kind == "decision" or got["look"] else None  # a step's other answers are no answers
    if offered:
        for n, answer in enumerate(offered["answers"]):
            label, consequence, _ = split_answer(answer)
            record["answers"].append({"label": label, "consequence": consequence,
                                      "lifts": _lifting(label, offered["lifts"], offered["answers"]),
                                      "recommended": n == offered["default"]})
    record.update({k: got[k] for k in ("sentence", "last", "recommended", "caveats", "context", "due", "doer",
                                       "scope")})
    record["overdue"] = got["due"] is not None and date.fromisoformat(got["due"]) < day
    record["answered"] = answer_standing(text, gate, not_answers)
    given = record["answered"]["date"] if record["answered"] else None
    # an answer dated on no day of the calendar has no age: it is the person's to see
    if _real_day(given) and (day - date.fromisoformat(given)).days < ANSWERED_DAYS:
        record["state"] = "answered"
    elif got["asks_again"] is not None and date.fromisoformat(got["asks_again"]) > day:
        record["state"], record["asks_again"] = "waiting", got["asks_again"]
    elif record["answered"]:
        record["state"] = "returned"


# ---------------------------------------------------------------------------------------------
# Asking, stepping and answering (v4.0, SPEC *Asking, stepping and answering*): one write, one entry
# ---------------------------------------------------------------------------------------------

# the sections a person's gate is written in, in the order a writer writes them
GATE_SECTIONS = (("ask", "Ask"), ("step", "Step"), ("last step", "Last step"), ("context", "Context"),
                 ("recommended", "Recommended"), ("caveats", "Caveats"), ("covers", "Covers"), ("lifts", "Lifts"),
                 ("answers", "Answers"))
QUESTION_SECTIONS = ("ask", "context", "recommended", "caveats", "covers", "lifts", "answers")  # a question file's
ONE_LINE_SECTIONS = ("ask", "step", "last step", "covers", "lifts", "answers")  # read from the lead's line alone
NOT_YET_DAYS = 30  # how long a *Not yet* with no day puts a gate off
LIFT_THE_HOLD = "lift the hold"  # the press that lifts any decision
STEP_DONE, LOOK_DONE = "done", "works"  # the answer that lifts a step with no answers, and a look


def _moved_scoped(fn):
    """``fn(text, ledger, …)`` run with the prefixes the entry and the ledger are spelled with."""
    @functools.wraps(fn)
    def run(text, ledger, *args, **kwargs):
        names = _spelled_names([t for t in (text,) if isinstance(t, str)])
        if isinstance(ledger, str):
            names |= set(prefixes(ledger))
        with prefixed(names):
            return fn(text, ledger, *args, **kwargs)
    return run


def _moved_entry(text: object, ledger: object) -> dict:
    """The one open entry of a moved ledger a writer of this section writes, or Refused."""
    if not isinstance(text, str) or not isinstance(ledger, str):
        raise Refused("this writer takes one entry's text and the ledger's")
    if format_major(ledger) < MOVED_MAJOR:
        raise Refused(f"the ledger does not declare Ledgerboard: {MOVED_MAJOR} — a person's question, step and answer "
                      "are written on an entry only in a moved ledger")
    found = entries(text)
    if len(found) != 1:
        raise Refused("this writer takes one entry's text")
    if first_word(found[0]["fields"].get("status")) in ARCHIVED_WORDS:
        raise Refused(f"{found[0]['id']} is archived — only an open entry is written")
    return found[0]


def _unread_gates(g: Mapping) -> list[str]:
    """The items of a parsed Blocked by that open as a person's gate and are read as none."""
    odd = [r["item"] for r in g["retired"]] + g["bad"]
    return [x for x in odd if re.match(r"(?:decision|step)\b", x, re.IGNORECASE)]


def _person_gates(e: Mapping) -> list[tuple[str, str, str]]:
    """``(kind, person, gate)`` for each person's gate of an entry, one of each; Refused for a ``Blocked by`` item
    that opens as one and cannot be read, which a writer would otherwise leave beside what it writes."""
    g = parse_gates(e["blocked_raw"], moved=True)
    if odd := _unread_gates(g):
        raise Refused(f"{e['id']}'s Blocked by holds {odd[0]!r}, which is read as no gate — fix it by hand first")
    out, seen = [], set()
    for kind, who in [("decision", w) for w in g["decisions"]] + [("step", w) for w in g["steps"]]:
        gate = f"{kind} ({who})"
        if _gate_key(gate) not in seen:
            seen.add(_gate_key(gate))
            out.append((kind, who, gate))
    return out


def _listed_person(ledger: str, name: object) -> str:
    """``name`` as the ledger's ``People:`` spells it, or Refused."""
    people = ledger_people(ledger)
    if people is None:
        raise Refused("the ledger's README has no `People:` line, which says who may be asked and may answer")
    who = " ".join(str(name or "").split())
    got = next((p for p in people if p.lower() == who.lower()), None)
    if got is None or not is_person(got):
        raise Refused(f"{who!r} is not on the ledger's `People:` ({', '.join(people)})")
    return got


def _blocked_without(e: Mapping, gates: Sequence[str]) -> list[str]:
    """The entry's Blocked by items but those that are one of ``gates``."""
    keys = {_gate_key(x) for x in gates}

    def key(item: str) -> str | None:
        got = gate_items(parse_gates(item, moved=True))
        return _gate_key(got[0]) if len(got) == 1 else None
    return [x for x in _blocked_items(e["blocked_raw"]) if key(x) not in keys]


def _taken_off(e: Mapping, gates: Sequence[str]) -> dict[str, str | None]:
    """The header fields that take ``gates`` off entry ``e``: its Blocked by without them, and, where no other
    person's gate is left, the four fields written with one."""
    fields: dict[str, str | None] = {"Blocked by": _written_blocked(", ".join(_blocked_without(e, gates))) or None}
    keys = {_gate_key(g) for g in gates}
    if all(_gate_key(g) in keys for _, _, g in _person_gates(e)):
        fields.update({"Due": None, "Asks again": None, "Doer": None, "Scope": None})
    return fields


def _covers_ids(words: str) -> list[str]:
    """The ids of one ``**Covers:**`` line, each once; Refused for anything that is no id."""
    out: dict[int, str] = {}
    for x in (w.strip() for w in _line_of(words).split(",")):
        if not ID_ITEM_RE.match(x):
            raise Refused(f"**Covers:** names entries by their ids, comma-separated, not {x!r}")
        out.setdefault(_num(x), x)
    return list(out.values())


def _listed_parts(text: str) -> dict[int, str]:
    """{number: id} of what an entry's ``**Covers:**`` lists, an item that is no id passed over."""
    named = _line_of(next(iter(_sections_of(text).get("covers", [])), ""))
    return {_num(x.strip()): x.strip() for x in named.split(",") if ID_ITEM_RE.match(x.strip())}


@_moved_scoped
def covered_parts(text: str, ledger: str, parts: Sequence[str]) -> list[str]:
    """The ids of the covered parts of one open entry (v4.0, SPEC *A moved ledger*), in entry-number order: of
    ``parts``, the texts of the open entries ``Part of`` it, each that carries its ``decision`` and is listed by its
    ``**Covers:**``."""
    e = _moved_entry(text, ledger)
    held = {who.lower() for kind, who, _ in _person_gates(e) if kind == "decision"}
    if not held:
        return []
    listed = _listed_parts(text)
    out = []
    for t in parts:
        p = _moved_entry(t, ledger)
        g = parse_gates(p["blocked_raw"], moved=True)
        if _num(p["id"]) in listed and held & {w.lower() for w in g["decisions"]}:
            out.append(p["id"])
    return sorted(out, key=_num)


@_moved_scoped
def covered_writes(before: str, ledger: str, after: str, parts: Sequence[str], *, today: date | str,
                   by: str | None = None, why: str | None = None, release: Sequence[str] = ()
                   ) -> tuple[dict[str, str], list[str]]:
    """What one write on a covering entry does to its covered parts (v4.0, SPEC *A covered part's gate goes with the
    question*): ``({id: new_text}, released)``, each part's text the write changes and the ids it lets go, in
    entry-number order. ``before`` and ``after`` are the covering entry's text around the write, ``parts`` the texts
    of the open entries ``Part of`` it. ``by`` is the session and ``why`` its line, for a write that applies, asks
    again or steps; ``release`` the parts a question asked again lets go. Refused as that section says."""
    old, new = _moved_entry(before, ledger), _moved_entry(after, ledger)
    day = utc_day(today, "covered_writes()'s today")
    top = old["id"]
    held = {_gate_key(g) for kind, _, g in _person_gates(old) if kind == "decision"}
    kept = {_gate_key(g) for kind, _, g in _person_gates(new) if kind == "decision"}
    # what the write did is read from the Log lines it added, never from which decision stands first
    added = [r["text"] for r in log_lines(after)[len(log_lines(before)):]]
    said_last = added[:-1] if added and added[-1].startswith(ASK_NOTE) else added  # past a stage's mark (v4.2)
    got = re.fullmatch(r"(?:asked again|gate added): (decision \(.*\))", said_last[-1]) if said_last else None
    asked = got[1] if got else None  # the question an ``ask`` wrote
    lifted = {_gate_key(x.split(" — ")[0][len("gate lifted: "):]): x for x in added if x.startswith("gate lifted: ")}
    texts = {}
    records = {}
    for t in parts:
        p = _moved_entry(t, ledger)
        texts[_num(p["id"])], records[_num(p["id"])] = t, p
    covered = {_num(x): x for x in covered_parts(before, ledger, parts)}
    released_by = set()
    for x in release:
        if _num(x) not in covered:
            raise Refused(f"{x} is no covered part of {top}: --release lets go a part its question covers")
        if not asked:
            raise Refused(f"{x}: --release goes with a question asked again")
        released_by.add(_num(x))
    listed = _listed_parts(after) if asked else {}
    both = [covered[n] for n in released_by if n in listed]
    if both:
        raise Refused(f"{', '.join(both)}: named by **Covers:** and released — one of the two")
    left = [x for n, x in covered.items() if asked and n not in listed and n not in released_by]
    if left:
        raise Refused(f"the question leaves out {', '.join(left)}, which {top}'s question covers — name it in "
                      "**Covers:**, or let it go with --release")

    def mine(n: int) -> list[str]:
        """The covering decisions part ``n`` carries."""
        return [g for kind, _, g in _person_gates(records[n]) if kind == "decision" and _gate_key(g) in held]

    def gone(n: int) -> list[str]:
        """Those of them the write takes off the part: all for a released one, else each that left ``top``."""
        return [g for g in mine(n) if n in released_by or _gate_key(g) not in kept]

    declared_off = ledger_not_answers(ledger)
    unsaid: dict[str, list[str]] = {}  # a release follows the person's words alone
    for n in sorted(covered):
        if asked and n not in released_by:  # an ask takes it over: ``_write_gate()`` judged what it replaces
            continue
        for g in gone(n):
            if _gate_key(g) not in lifted:
                unsaid.setdefault(g, []).append(covered[n])
    for g, ids in unsaid.items():
        said = answer_standing(before, g, declared_off)
        if said is None or _answers_nothing(said["words"], declared_off):
            why_not = "no answer stands" if said is None else f"the answer is {said['words']!r}, which answers nothing,"
            raise Refused(f"{why_not} on {top}'s {g}, so {', '.join(ids)} {'is' if len(ids) == 1 else 'are'} not let "
                          "go: a covered part is released by the person's words alone")

    def session() -> str:
        name = " ".join(str(by or "").split())
        if not LOG_TOKEN_RE.fullmatch(name):
            raise Refused(f"the Log records what happens to a covered part by a session's name, not {name!r} — give "
                          "its name")
        return name

    changed: dict[str, str] = {}
    released = []

    def write(n: int, fields: Mapping[str, str | None], lines: list[str]) -> None:
        changed[records[n]["id"]] = _rewritten(texts[n], "covered part", fields, None, lines, day)

    for n, pid in sorted(covered.items()):
        off = gone(n)
        if not off:
            continue
        if asked and n not in released_by:  # stays covered; a question of another person's takes its gate over
            items = _blocked_without(records[n], off)
            gains = _gate_key(asked) not in {_gate_key(g) for g in mine(n)}
            lines = [f"gate applied: {g} — by {session()}; covered by {top}; replaced by {asked}" for g in off]
            write(n, {**_taken_off(records[n], off), "Blocked by": _written_blocked(", ".join(
                items + [asked] * gains))}, lines + [f"gate added: {asked}"] * gains)
            continue
        lines = []
        for g in off:
            if _gate_key(g) in lifted:  # the covering line's answer and answerer, on the part's gate
                lines.append(f"gate lifted: {g} — " + lifted[_gate_key(g)].split(" — ", 1)[1])
                continue
            said = why or ("the question was asked again without it" if asked else
                           f"replaced by {', '.join(x for _, _, x in _person_gates(new)) or 'nothing'}")
            lines.append(f"gate applied: {g} — by {session()}; covered by {top}; {_one_line('why', said)}")
        write(n, _taken_off(records[n], off), lines)
        released.append(pid)

    for n, spelled in sorted(listed.items()):
        if n in covered:
            continue
        if n not in records:
            raise Refused(f"**Covers:** names {spelled}, which is no open part of {top}")
        p, pid = records[n], records[n]["id"]
        gates = _person_gates(p)
        other = [g for kind, _, g in gates if kind == "step" or _gate_key(g) != _gate_key(asked)]
        if other:
            raise Refused(f"**Covers:** names {pid}, which waits on {other[0]} — one person's gate at a time")
        if any(answer_standing(texts[n], g, declared_off) is not None for _, _, g in gates):
            raise Refused(f"**Covers:** names {pid}, on which an answer stands — act on it first")
        if gates and _listed_parts(texts[n]):
            raise Refused(f"**Covers:** names {pid}, whose own question covers parts — a covered part asks nothing")
        if not gates:
            items = _blocked_items(p["blocked_raw"]) + [asked]
            write(n, {"Blocked by": _written_blocked(", ".join(items))}, [f"gate added: {asked}"])
    return changed, released


def _rewritten(text: str, what: str, fields: Mapping[str, str | None], change,
               lines: list[str | tuple[str, str]], day: str) -> str:
    """The entry with ``fields`` set (None removes one; a ``Blocked by`` keeps its comments, after its items),
    its sections ``change()``d and ``lines`` appended to its Log in their order, each dated ``day``, or with its own
    date where it is (date, words); refused unless it reads back as exactly that."""
    m, header, body = _entry_parts(canonical(text))
    tid, title = m.group(1), m.group(3).strip()
    read = entries(canonical(text))[0]
    was_written = {field_key(n): v for n, v in header}
    changed = []
    for name, value in fields.items():
        key = field_key(name)
        if key == "blocked by":
            if value == (read["blocked_raw"] or None):  # unchanged: left as written
                continue
            comments = _field_comments("Blocked by", was_written.get("blocked by"))
            value = " ".join(x for x in (value, *comments) if x) or None
        elif value is not None:
            value = _one_line(f"the {name} field", value)
        changed.append(key)
        header = _with(header, name, value)
    sections = _entry_sections(body)
    if change is not None:
        sections = change(sections)
    dated = [(day, w) if isinstance(w, str) else w for w in lines]
    lines = [w for _, w in dated]
    if dated:
        sections = _log_insert(sections, dated, by_date=False)
    if any(re.search(r"\n[ \t]*\n", c.group(0)) for c in COMMENT_RE.finditer(body)):
        raise Refused("an HTML comment in the body spans paragraphs, so the write could land inside it — edit by hand")
    for w in lines:
        _log_words(what, w)
    out = canonical(_render(tid, title, header, "\n\n".join(t for _, t in sections)))
    want = (tid, read["title"], _fields_as_read(header, was_written, tuple(changed)),
            [(_section_key(lead) if lead is not None else None, t) for lead, t in sections])
    e = entries(out)[0]
    got = (e["id"], e["title"], e["fields"],
           [(_section_key(lead) if lead is not None else None, t) for lead, t in _entry_sections(_entry_parts(out)[2])])
    tail = log_lines(out)[-len(lines):] if lines else []
    odd = ("malformed",) if what == "move" else ("note", "malformed")  # a move writes notes of its own
    if got != want or [r["text"] for r in tail] != lines or any(r["kind"] in odd for r in tail):
        raise Refused(f"after the {what} the entry would not read back as meant — a section's paragraph that opens "
                      "with **Name:** starts a section of its own; rephrase it, or edit by hand")
    return out


def _section_words(name: str, key: str, words: object) -> str:
    """One gate section's words as written: trailing blank lines dropped, one line for a data field."""
    said = "\n".join(ln.rstrip() for ln in str(words or "").replace("\r\n", "\n").split("\n")).strip("\n")
    if not said.strip():
        raise Refused(f"the {name} is empty")
    if COMMENT_RE.search(said):
        raise Refused(f"the {name}'s words hold an HTML comment, which no reader reads")
    if key in ONE_LINE_SECTIONS:
        return _one_line(f"the {name}", said)
    return said


def question_sections(text: str) -> dict[str, str]:
    """A question file read (v4.0): ``{key: words}`` for its ``**Ask:**`` (required) and, where given, its
    ``**Context:**``, ``**Recommended:**``, ``**Caveats:**``, ``**Lifts:**`` and ``**Answers:**``. Refused for any
    other section, a second of one, and text before the first lead."""
    body = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    names = dict(GATE_SECTIONS)
    out: dict[str, str] = {}
    for lead, section in _entry_sections(body):
        if lead is None:
            raise Refused("a question file holds sections alone, and opens with **Ask:** or another of them")
        key = _section_key(lead)
        if key not in QUESTION_SECTIONS:
            raise Refused(f"a question file takes {', '.join(names[k] for k in QUESTION_SECTIONS)}, not "
                          f"**{lead}**")
        if key in out:
            raise Refused(f"the question file has two {names[key]} sections")
        out[key] = _section_words(names[key], key, section[len(lead) + 4:].strip())
    if "ask" not in out:
        raise Refused("a question needs its **Ask:**")
    if "covers" in out:
        _covers_ids(out["covers"])
    return out


def _write_gate(text: str, ledger: str, kind: str, person: str, written: Mapping[str, str],
                header: Mapping[str, str | None], today: date | str, by: str | None) -> str:
    """The one write of ``ask_entry()`` and ``step_entry()`` (SPEC *Asking, stepping and answering*): the gate
    ``<kind> (<person>)`` written whole, ``written`` its sections by key and ``header`` its ``Due``, ``Doer`` and
    ``Scope``."""
    e = _moved_entry(text, ledger)
    day = utc_day(today, "a gate writer's today")
    who = _listed_person(ledger, person)
    gate = f"{kind} ({who})"
    gates = _person_gates(e)
    same = next((g for _, _, g in gates if _gate_key(g) == _gate_key(gate)), None)
    declared_off = ledger_not_answers(ledger)
    listed = {p.lower() for p in ledger_people(ledger) or []}
    replaced = []
    for _, holder, old in gates:
        if _gate_key(old) == _gate_key(gate):
            continue
        got = answer_standing(text, old, declared_off)
        if holder.lower() in listed and (got is None or _answers_nothing(got["words"], declared_off)):
            raise Refused(f"{e['id']} waits on {old}, on which no answer stands — one person's gate at a time: give "
                          "what comes second an entry of its own")
        replaced.append(old)
    session = None
    if replaced:
        session = " ".join(str(by or "").split())
        if not LOG_TOKEN_RE.fullmatch(session):
            raise Refused(f"{gate} takes the place of {', '.join(replaced)}, which the Log records by a session — "
                          "give its name")
    now = same or gate
    lines = [f"gate applied: {old} — by {session}; replaced by {now}" for old in replaced]
    lines.append(f"asked again: {same}" if same else f"gate added: {gate}")
    items = _blocked_without(e, replaced)
    if same is None:
        items.append(gate)
    fields: dict[str, str | None] = {"Blocked by": _written_blocked(", ".join(items))}
    fields.update(header)
    if same is None or replaced or answer_standing(text, same, declared_off) is not None:
        fields["Asks again"] = None
    # v4.0 (TD-412): **Covers:** stands through a question that does not give it, and goes with a step
    drop = [k for k, _ in GATE_SECTIONS if k != "covers" or kind == "step" or "covers" in written]
    names = dict(GATE_SECTIONS)
    new = [(f"{names[k]}:", f"**{names[k]}:** {written[k]}") for k, _ in GATE_SECTIONS if written.get(k)]

    def change(sections):
        gone = [i for i, (lead, _) in enumerate(sections) if lead is not None and _section_key(lead) in drop]
        kept = [s for i, s in enumerate(sections) if i not in gone]
        at = gone[0] if gone else _section_place(kept)
        return kept[:at] + new + kept[at:]
    return _rewritten(text, "question" if kind == "decision" else "step", fields, change, lines, day)


def _day_value(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    if not _real_day(value):
        raise Refused(f"{name} is a date, YYYY-MM-DD, not {value!r}")
    return value


@_moved_scoped
def ask_entry(text: str, ledger: str, person: str, question: Mapping[str, str], *, today: date | str,
              scope: str | None = None, due: str | None = None, by: str | None = None,
              parent: str | None = None, mark: str | None = None) -> str:
    """One open entry's text after ``person`` is asked ``question`` (``question_sections()``'s result or a mapping of
    its keys), written whole in one write (v4.0, SPEC *Asking, stepping and answering*). ``by`` is the session, needed
    where the question takes another gate's place. ``covers``, its ids comma-separated, replaces the entry's
    ``**Covers:**`` (``""`` takes it off); left out, it stands. ``parent`` is the text of the open entry this one is
    ``Part of``: refused for a covered part. The parts' own writes are ``covered_writes()``'s. ``mark`` is a nonce
    held to ``ask_gate()``'s rules (v4.2): the write then ends with the Log note ``asked by the stage record:
    <mark>``, right after the question's own Log line and with its date; refused for a text that holds that note."""
    note = None if mark is None else _ask_note(mark)
    e = _moved_entry(text, ledger)
    _not_covered(e, parent)
    if note is not None and note in text:
        raise Refused(f"{e['id']} already holds {note!r}")
    names = dict(GATE_SECTIONS)
    if not isinstance(question, Mapping) or set(question) - set(QUESTION_SECTIONS) or "ask" not in question:
        raise Refused("a question is a mapping with its ask, and context, recommended, caveats, lifts, answers")
    written = {k: "" if k == "covers" and not str(v).strip() else _section_words(names[k], k, v)
               for k, v in question.items()}
    if written.get("covers"):
        _covers_ids(written["covers"])
    if scope is not None and not is_person(scope):
        raise Refused(f"a scope is one name, not {scope!r}")
    header: dict[str, str | None] = {"Due": _day_value("Due", due), "Scope": scope, "Doer": None}
    if "ask" in e["fields"] or "ask" in _declared_keys(declared(ledger)[0]):
        header["Ask"] = written.pop("ask")
    out = _write_gate(text, ledger, "decision", person, written, header, today, by)
    if "answers" in written or "lifts" in written:
        entry_answers(out)  # refused when they cannot be offered
    if note is not None:
        day = utc_day(today, "a gate writer's today")
        out = _logged(out, "mark", entries(out)[0]["blocked_raw"], [note], day)
    return out


@_moved_scoped
def step_entry(text: str, ledger: str, person: str, sentence: str, *, today: date | str, last: bool = False,
               look: bool = False, context: str | None = None, due: str | None = None, doer: str | None = None,
               by: str | None = None, parent: str | None = None) -> str:
    """One open entry's text after ``person`` is given the step ``sentence`` (v4.0): a ``**Last step:**`` with
    ``last``, and a look's ``**Answers:**`` and ``**Lifts:**`` with ``look``. ``parent`` as ``ask_entry()``'s."""
    e = _moved_entry(text, ledger)
    _not_covered(e, parent)
    written = {"last step" if last else "step": _section_words("step", "step", sentence)}
    if context is not None:
        written["context"] = _section_words("Context", "context", context)
    if look:
        written["lifts"] = "Works"
        written["answers"] = " | ".join(LIVE_LOOK_ANSWERS)
    if doer is not None and doer_value(doer) is None:
        raise Refused(f"a Doer is a repo's name, or `team <team>`, not {doer!r}")
    header: dict[str, str | None] = {"Due": _day_value("Due", due), "Doer": doer, "Scope": None}
    if "ask" in e["fields"]:
        header["Ask"] = None
    return _write_gate(text, ledger, "step", person, written, header, today, by)


def _fold_words(words: str) -> str:
    return " ".join(words.split()).rstrip(".").casefold()


def _chosen_gate(e: Mapping, gate: str | None) -> tuple[str, str, str]:
    """The person's gate of ``e`` that ``gate`` names, or its one."""
    gates = _person_gates(e)
    if gate is None:
        if len(gates) != 1:
            raise Refused(f"{e['id']} carries {len(gates) or 'no'} person's gate{'s' if gates else ''}"
                          + (" — say which" if gates else ""))
        return gates[0]
    got = next((g for g in gates if _gate_key(g[2]) == _gate_key(gate)), None)
    if got is None:
        raise Refused(f"{e['id']} does not carry {gate}")
    return got


@_moved_scoped
def answer_entry(text: str, ledger: str, words: str, by: str, *, today: date | str, gate: str | None = None,
                 until: str | None = None, delegate: str | None = None, lift: bool = True,
                 parent: str | None = None) -> tuple[str, dict]:
    """The person ``by`` answers ``words`` on one open entry (v4.0, SPEC *Asking, stepping and answering*):
    ``(new_text, {"outcome", "gate", "last"})``, ``outcome`` one of ``lifted``, ``waiting`` and ``answered``, ``last``
    whether a lifting answer finished a last step, so the caller archives the entry. ``until`` is a *Not yet*'s day,
    ``delegate`` who answered for ``by``. With ``lift`` False a lifting answer is written ``answered`` too (an answer
    whose asker is gone). ``parent`` as ``ask_entry()``'s."""
    e = _moved_entry(text, ledger)
    _not_covered(e, parent)
    day = utc_day(today, "answer_entry()'s today")
    kind, holder, gate = _chosen_gate(e, gate)
    said = _log_words("answer", _one_line("the answer", words))
    by = _listed_person(ledger, by)
    _may_answer(ledger, holder, gate, by)
    written = _gate_written(text, e, kind)
    offered = written["answers"] or {"answers": [], "lifts": None}
    who = by
    if delegate is not None:
        if kind != "decision":
            raise Refused("not a decision")
        if answer_standing(text, gate, ledger_not_answers(ledger)) is not None:
            raise Refused("you answered")
        if written["asks_again"] is not None and written["asks_again"] > day:
            raise Refused(f"waiting until {written['asks_again']}: the person said not yet")
        delegate = " ".join(str(delegate).split())
        fault = delegate_problem(ledger, text, delegate, by)
        if fault is not None:
            raise Refused(fault)
        if waiting_only(said):
            raise Refused(f"{said!r} is the person's alone: a delegate never gives it")
        labels = [split_answer(a)[0] for a in offered["answers"]]
        fold = " ".join(said.split()).casefold()
        if not any(" ".join(x.split()).casefold() == fold and not is_form(x) for x in labels):
            raise Refused(f"a delegate answers with one of the entry's own answers, word for word, never a form"
                          f"{' (' + ' | '.join(labels) + ')' if labels else ': it has none'}, not {said!r}")
        spelled = next(d for d, p, _ in ledger_delegates(ledger) if d.lower() == delegate.lower())
        who = _delegated_by(by, spelled, written["scope"])
    fields: dict[str, str | None] = {"Asks again": None}
    if waiting_only(said):
        back = until or (date.fromisoformat(day) + timedelta(days=NOT_YET_DAYS)).isoformat()
        if not _real_day(back) or back <= day:
            raise Refused(f"a Not yet's day is a date after today ({day}), not {back!r}")
        fields["Asks again"] = back
        outcome, line = "waiting", f"kept waiting: {gate} — by {who}; answer \"{said}\"; asks again {back}"
    else:
        if until is not None:
            raise Refused("only a Not yet takes a day")
        if kind == "decision":
            lifting = _fold_words(said) == LIFT_THE_HOLD or _lifting(said, offered["lifts"], offered["answers"])
        else:
            lifting = _fold_words(said) == (LOOK_DONE if written["look"] else STEP_DONE)
        if lifting and lift:
            fields = _taken_off(e, [gate])
            outcome, line = "lifted", f"gate lifted: {gate} — by {who}; answer \"{said}\""
        else:
            outcome, line = "answered", f"answered: {gate} — by {who}; answer \"{said}\""
    out = _rewritten(text, "answer", fields, None, [line], day)
    return out, {"outcome": outcome, "gate": gate, "last": outcome == "lifted" and written["last"]}


@_moved_scoped
def applied_gate(text: str, ledger: str, by: str, why: str, *, today: date | str, gate: str | None = None,
                 parent: str | None = None) -> str:
    """One open entry's text with a gate on which an answer stands taken off, the work its answer asked for done
    (v4.0): ``gate applied: <gate> — by <by>; <why>``. Refused where none stands, or it is **Not clear**, and for a
    covered part of ``parent``."""
    e = _moved_entry(text, ledger)
    _not_covered(e, parent)
    day = utc_day(today, "applied_gate()'s today")
    _, _, gate = _chosen_gate(e, gate)
    declared_off = ledger_not_answers(ledger)
    got = answer_standing(text, gate, declared_off)
    if got is None:
        raise Refused(f"no answer stands on {gate} — a gate with no word of the person's is not applied")
    if _answers_nothing(got["words"], declared_off):
        raise Refused(f"the answer on {gate} is {got['words']!r}, which answers nothing — ask again")
    session = " ".join(str(by or "").split())
    if not LOG_TOKEN_RE.fullmatch(session):
        raise Refused(f"who applied it, {session!r}, is a session's name of [A-Za-z0-9_.@/-]")
    said = _one_line("why", why)
    if said.startswith("covered by "):
        raise Refused("a why may not begin `covered by `, which names a covering entry — say it in other words")
    fields = _taken_off(e, [gate])
    return _rewritten(text, "applied", fields, None, [f"gate applied: {gate} — by {session}; {said}"], day)


@_moved_scoped
def found_gate(text: str, ledger: str, by: str, why: str, *, today: date | str, gate: str | None = None,
               parent: str | None = None) -> tuple[str, dict]:
    """One open entry's text with a step a session has found done taken off (v4.0, SPEC *Asking, stepping and
    answering*): ``(new_text, {"gate", "last"})``, logged ``gate found done: <gate> — by <by>; <why>``, in any state
    of the gate. Refused on a ``decision``, on a look, where an answer other than **Not clear** stands, and for a
    covered part of ``parent``."""
    e = _moved_entry(text, ledger)
    _not_covered(e, parent)
    day = utc_day(today, "found_gate()'s today")
    kind, _, gate = _chosen_gate(e, gate)
    if kind != "step":
        raise Refused(f"{gate} is a question, the person's alone: only a step is found done")
    written = _gate_written(text, e, kind)
    sections = _sections_of(text)
    if written["look"] or "answers" in sections or "lifts" in sections:
        raise Refused(f"{gate} is a look: whether it is right is the person's to say")
    declared_off = ledger_not_answers(ledger)
    got = answer_standing(text, gate, declared_off)
    if got is not None and not _answers_nothing(got["words"], declared_off):
        raise Refused(f"an answer stands on {gate}: applied takes off a gate whose answer was acted on")
    session = " ".join(str(by or "").split())
    if not LOG_TOKEN_RE.fullmatch(session):
        raise Refused(f"who found it, {session!r}, is a session's name of [A-Za-z0-9_.@/-]")
    said = _one_line("why", why)
    fields = _taken_off(e, [gate])
    out = _rewritten(text, "found", fields, None, [f"gate found done: {gate} — by {session}; {said}"], day)
    return out, {"gate": gate, "last": written["last"]}


def _presser(ledger: str, by: str | None, session: str | None) -> str:
    """Who a press that answers nothing is logged by: ``by``, a person on ``People:``, or ``session``, a person's own,
    written ``the person's session <name>``; exactly one of them."""
    if (by is None) == (session is None):
        raise Refused("say who pressed: the person, or the person's session, one of them")
    if by is not None:
        return _listed_person(ledger, by)
    name = " ".join(str(session).split())
    if not LOG_TOKEN_RE.fullmatch(name):
        raise Refused(f"a session's name is of [A-Za-z0-9_.@/-], not {name!r}")
    return f"the person's session {name}"


def _may_answer(ledger: str, holder: str, gate: str, by: str) -> None:
    """Refused where ``by``, as ``People:`` spells them, may not lift ``holder``'s ``gate``."""
    if not _answers_for(ledger, holder, by):
        raise Refused(f"only {holder} answers {gate} where the ledger's `Answered by:` is owner, not {by}")


def _answers_for(ledger: str, holder: str, by: str) -> bool:
    """Whether ``by`` may answer a gate of ``holder``'s: they are ``holder``, or the ledger's ``Answered by:`` is
    ``any``."""
    return by.lower() == holder.lower() or (ledger_answered_by(ledger) or "owner").lower() == "any"


def _not_covered(e: Mapping, parent: str | None) -> None:
    """Refused where ``e`` is a covered part of ``parent``, its ``Part of`` entry's text (v4.0): a covered part takes
    no write of its own on the gate."""
    if parent is None:
        return
    above = entries(parent)[0]
    if any(kind == "decision" and _covered(e["id"], who, above, {above["id"]: parent})
           for kind, who, _ in _person_gates(e)):
        raise Refused(f"{e['id']} is a covered part of {above['id']}, whose question answers for it — press there")


def _press_words(words: str | None) -> str:
    if not str(words or "").strip():
        return ""
    return _log_words("press", _one_line("the press's line", words))


@_moved_scoped
def done_entry(text: str, ledger: str, *, today: date | str, by: str | None = None, session: str | None = None,
               words: str | None = None, parent: str | None = None) -> tuple[str, str]:
    """**Done…** on one open entry, before it is archived (v4.0, SPEC *Closing by hand and sending back to design*):
    ``(new_text, closed)``, the entry with a ``decision`` on it lifted, and ``closed by <who>[ — <words>]``, what its
    ``Resolved`` line and its ``archived`` Log line say. ``by`` is the person who pressed, or ``session`` their own
    session; ``parent`` the text of the open entry it is ``Part of``. Refused on a step, a covered part, for ``by`` on
    an entry with a ``decision`` they may not answer (``Answered by:``), and for a session on an entry with a gate of
    the person's. An open part is the archive's to refuse."""
    e = _moved_entry(text, ledger)
    day = utc_day(today, "done_entry()'s today")
    who = _presser(ledger, by, session)
    said = _press_words(words)
    if re.search(r"#\d", said):
        raise Refused("the words may not hold #<digits>, which a reader of the Resolved line takes for its pull "
                      "request — say it without the #")
    _not_covered(e, parent)
    gates = _person_gates(e)
    if any(kind == "step" for kind, _, _ in gates):
        raise Refused(f"{e['id']} carries a step, which has its own Done — answer it")
    if session is not None and (gates or _names_decision(e["blocked_raw"])):
        raise Refused(f"{e['id']} waits on the person, whose question is theirs to answer — a person's session does "
                      "not close it")
    for _, holder, gate in gates:  # by a person alone: a session is refused above on any gate
        _may_answer(ledger, holder, gate, who)
    closed = f"closed by {who}" + (f" — {said}" if said else "")
    if not gates:
        return text, closed
    answer = "done" + (f" — {said}" if said else "")
    fields: dict[str, str | None] = {
        "Blocked by": _written_blocked(", ".join(_blocked_without(e, [g for _, _, g in gates]))) or None,
        "Due": None, "Asks again": None, "Doer": None, "Scope": None}
    lines = [f"gate lifted: {g} — by {who}; answer \"{answer}\"" for _, _, g in gates]
    return _rewritten(text, "done", fields, None, lines, day), closed


@_moved_scoped
def design_entry(text: str, ledger: str, *, today: date | str, pickable: bool, waits: bool,
                 by: str | None = None, session: str | None = None, words: str | None = None, pr: int | None = None,
                 parent: str | None = None) -> tuple[str, str]:
    """**Back to design…** on one open entry (v4.0): ``(new_text, sent)``, the entry with ``Kind: design-first``,
    ``Owner: designer`` and its Log line, and ``sent back to design — by <who>[; <words>]``, what the entry it is
    ``Part of`` logs after its id. ``pickable`` is whether it is pickable, and ``waits`` whether an entry that is
    still open blocks it or is ``Part of`` it, which only the whole ledger says. One that waits is taken whatever its
    ``Kind``; else a live check, or a pickable build or entry with no ``Kind``. ``pr`` is its open pull request."""
    e = _moved_entry(text, ledger)
    day = utc_day(today, "design_entry()'s today")
    who = _presser(ledger, by, session)
    said = _press_words(words)
    if pr is not None and (isinstance(pr, bool) or not isinstance(pr, int) or pr < 1):
        raise Refused(f"a PR is the forge's number, not {pr!r}")
    _not_covered(e, parent)
    if _person_gates(e) or _names_decision(e["blocked_raw"]):
        raise Refused(f"{e['id']} waits on the person — it is not sent back to design while their question or step "
                      "is on it")
    kind = first_word(e["fields"].get("kind"))
    if not (waits or kind == "live-check" or (pickable and kind in ("", "build"))):
        raise Refused(f"{e['id']} is not a pickable build, a live check or blocked by an open entry — nothing sends "
                      "it back to design")
    sent = f"sent back to design — by {who}" + (f"; {said}" if said else "")
    line = sent + (f"; open pull request #{pr}" if pr is not None else "")
    return _rewritten(text, "design", {"Kind": "design-first", "Owner": "designer"}, None, [line], day), sent


def live_checks(ledger: str, tid: str) -> list[str]:
    """The open entries of ``ledger`` that are live checks (``Kind: live-check``) and ``Blocked by`` ``tid``, those
    ``dependents()`` gives; one with no number yet is named by its file."""
    ledger, files = _placeheld(ledger)
    waiting = set(dependents(ledger, tid))
    return [files.get(e["id"], e["id"]) for e in entries(ledger)
            if e["id"] in waiting and first_word(e["fields"].get("kind")) == "live-check"]


@_moved_scoped
def live_gate_entry(text: str, ledger: str, fixed: str, ref: str, path: str, *, today: date | str) -> str:
    """One live check's text with the archived entry ``fixed`` in its ``Blocked by`` replaced by a gate that waits
    for that entry's work to be live (v4.0, SPEC *An archive gates the live checks that waited*): ``event (<name>)``,
    its section, whose check reads the live check's own file at ``path`` of the live ref ``ref``, and the Log's
    ``gate added``. ``<name>`` is ``live-`` and ``fixed``'s id, or the next free ``live-<digits>``."""
    e = _moved_entry(text, ledger)
    day = utc_day(today, "live_gate_entry()'s today")
    taken = set(_sections_of(text))
    taken |= {_section_key(f"Event ({n}):") for n in parse_gates(e["blocked_raw"], moved=True)["events"]}
    name, n = f"live-{fixed.replace('-', '').lower()}", 2
    while _section_key(f"Event ({name}):") in taken:  # a section stays after its lift, and its text would pass at once
        name, n = f"live-{n}", n + 1
    words = f'the build is live\ncheck: file-contains {ref} {path} "**Event ({name}):**"'
    out = edit_entry(text, "edit", section=f"Event ({name})", words=words, today=day)

    def waited(item: str) -> bool:
        ids = parse_gates(item, moved=True)["ids"]
        return len(ids) == 1 and "#" not in ids[0] and _num(ids[0]) == _num(fixed)
    items = [x for x in _blocked_items(e["blocked_raw"]) if not waited(x)]
    blocked = _written_blocked(", ".join([*items, f"event ({name})"]))
    return _rewritten(out, "live gate", {"Blocked by": blocked}, None, [f"gate added: event ({name})"], day)


# ---------------------------------------------------------------------------------------------
# How a repo moves (v4.0, SPEC *Moving a repo*): the board's open items onto the ledger
# ---------------------------------------------------------------------------------------------

# the two lines a home writes on a board about a seat or an audit that stopped, its own record holding each
MACHINE_LINE_RES = (
    re.compile(r"The built-in seat for .+ stopped on .+: .+ Close this line to have it offered again\."),
    re.compile(r"The audit \S+ of team \S+ stopped in its run.*: .+ Its next run comes on its clock\."),
)
PARTED_NOTE = "parted from {tid}, which carried two people's gates"
# a part's plain answers stand in for none written: what tells them from a pair the entry it left really wrote
STAND_IN_NOTE = "offers the plain answers, none being written on the entry it was parted from"
QUESTION_FIX = ("Do what the person answered: the answer is in the Log, and what it means is in the Answers.")
QUESTION_DONE = "What the answer asks for is done, or it asks for nothing."
CHECK_A_DAY_DONE = "The check is made, and what it found is in the Log or in an entry of its own."
MOVED_WHY = "Moved from the board when the repo moved what waits on a person onto the ledger."
# a closed item's `Closed:` why where it went onto an entry's question: a second run reads it
ONTO_WHY = "moved onto {tid}'s {gate}"
ONTO_WHY_RE = re.compile(rf"moved onto (?P<tid>{ID_SHAPE})'s (?P<gate>decision \({PERSON}\))")
DETAIL_BULLET_RE = re.compile(r"- \*\*(?P<name>[A-Za-z ]+):\*\*[ \t]*(?P<words>.*)")


def _item_parts(item: BoardItem) -> dict[str, str]:
    """An item's detail block as {context, question, caveats, recommended}: each bullet's words with its nested
    bullets under it; every other line, in ``context``, so nothing is dropped."""
    out: dict[str, list[str]] = {}
    key = "context"
    for line in item.detail:
        m = DETAIL_BULLET_RE.fullmatch(line.rstrip())
        name = m["name"].strip().lower() if m else None
        if name in DETAIL_PARTS:
            key = name
            out.setdefault(key, []).append(m["words"])
        elif line.strip():
            out.setdefault(key, []).append(line.rstrip())
    return {k: _paragraph(v) for k, v in out.items()}


def _paragraph(lines: Sequence[str]) -> str:
    """Lines as one section's paragraph: none blank, and none opening a section of its own."""
    got = [ln.rstrip() for text in lines for ln in str(text).split("\n") if ln.strip()]
    return "\n".join(f"- {ln}" if ln.startswith("**") and n else ln for n, ln in enumerate(got))


def _said(words: str) -> str:
    """A question's words for a word-for-word comparison: whitespace collapsed, a closing period dropped, since the
    board's writer adds one."""
    return " ".join(words.split()).rstrip(".")


def _item_answers(item: BoardItem) -> list[str]:
    """An item's answers as an ``**Answers:**`` line writes them, one each."""
    cons = item.consequences + [""] * len(item.answers)
    return [_written_answer(lbl, cons[n], lbl == item.default) for n, lbl in enumerate(item.answers)]


def _every_lifting(labels: Sequence[str]) -> list[str]:
    """Every answer but a form and a waiting-only label: the ``Lifts`` of an entry that is only a question."""
    return [x for x in labels if not is_form(x) and not waiting_only(x)]


def _plain_answers() -> dict[str, str]:
    """The ``answers`` and ``lifts`` of a moved question that has none an entry can offer (SPEC *Moving a repo*):
    the gate sweep's own, since a ``decision`` a pull request adds needs an answer that lifts it."""
    return {"answers": " | ".join(SWEEP_DECISION_ANSWERS), "lifts": " | ".join(_every_lifting(SWEEP_DECISION_ANSWERS))}


def _answers_line(item: BoardItem, tid: str, *, alone: bool) -> dict[str, str] | None:
    """The ``answers`` and ``lifts`` of an item's answers as an entry offers them; None where an entry cannot offer
    them. ``Lifts`` are the item's own or, with none, ``_every_lifting()`` for an entry that is only the question
    (``alone``); on an entry with work of its own a ``Go`` among them stays the one answer that lifts."""
    out = {"answers": " | ".join(_item_answers(item))}
    lifts = item.lifts
    if lifts is None and (alone or not any(x.lower() == "go" for x in item.answers)):
        lifts = _every_lifting(item.answers)
    if lifts:
        out["lifts"] = " | ".join(x.replace("|", "\\|") for x in lifts)
    probe = f"## {tid}: x\n\n**Priority:** Low\n\n" + "\n\n".join(
        f"**{k.capitalize()}:** {out[k]}" for k in ("lifts", "answers") if k in out) + "\n"
    try:
        entry_answers(probe)
    except Refused:
        return None
    return out


def _item_title(words: str) -> str:
    """A new entry's title from an item's words: its bold head, else its first sentence."""
    head = bold_head(words, heading=True) or re.split(r"(?<=[.?!])\s", words.replace("**", ""), maxsplit=1)[0]
    return " ".join(head.replace("**", "").split()).rstrip(".:") or "A board item"


def _recommended(item: BoardItem, words: str | None) -> str | None:
    """The detail block's Recommended without the label the board's writer opens it with."""
    lead = f"{item.default}{CONSEQUENCE_SEP}" if item.default else None
    return words[len(lead):] if words and lead and words.startswith(lead) else words


def _item_said(item: BoardItem) -> list[tuple[str, str | None, str, bool]]:
    """What the person said on an item, in the order given: (date, who, words, whether it is the decision)."""
    said = [(day, who, words, False) for who, day, words in item.replies]
    if item.decided is not None:
        said.append((item.decided[1].isoformat(), item.decided_by, item.decided[0], True))
    return sorted(said, key=lambda x: x[0])


def _unread_log(item: BoardItem) -> list[str]:
    """The lines of an item's Log that are no reply (no name, a second line of one), comments dropped: each goes with
    the item as a note."""
    lay = _item_layout(item.raw)
    if lay is None or lay[5] is None:
        return []
    bare, log = lay[1], lay[5]
    rest = "\n".join(ln for ln in bare[log + 1:] if not _item_reply(ln))
    got = (" ".join(ln.split()).removeprefix("- ") for ln in COMMENT_RE.sub("", rest).split("\n"))
    return [f"on the board's Log: {_log_words('words', ln)}" for ln in got if ln]


def _unread_header(item: BoardItem) -> list[str]:
    """The lines of an item's header block that the reader takes nothing from, comments dropped, each as the line of
    a Context that keeps it (SPEC *Moving a repo*)."""
    lay = _item_layout(item.raw)
    if lay is None:
        return []
    _, bare, _, a, b, _ = lay
    unread = {"Kind": item.kind is None, "Added": item.added is None, "Parts": not item.parts,
              "Doer": item.doer is None, "Scope": item.scope is None, "Due": item.bad_due is not None,
              "Hide until": item.hide_until is None}
    out, seen = [], set()
    for line in COMMENT_RE.sub("", "\n".join(bare[a:b])).split("\n"):
        if not line.strip():
            continue
        m = FIELD_RE.match(line)
        name = ITEM_FIELD_KEYS.get(field_key(m.group(1))) if m else None
        if name is None or name in seen or unread.get(name, False):
            out.append(f"The board item's header line, not read: {line.strip()}")
        seen.add(name)
    return out


def _uncarried(item: BoardItem, *, look: bool = False, doer: bool = False) -> list[str]:
    """The header values of an item that a step, a look or a check has no place for, each as the line of a Context
    that keeps it (SPEC *Moving a repo*). A ``look`` carries the fixed answers, ``Works`` the one that lifts, and a
    ``(default)`` on ``Works`` with them.
    ``doer`` where the road has no place for a ``Doer``, as a step's and a look's have."""
    out = []
    fixed = (look and tuple(item.answers) == LIVE_LOOK_ANSWERS and not any(item.consequences)
             and item.default in (None, LIVE_LOOK_ANSWERS[0]))
    if item.answers and not fixed:
        out.append(f"The board offered: {' | '.join(_item_answers(item))}")
    if item.parts:
        out.append(f"The board item's Parts: {', '.join(item.parts)}")
    if doer and item.doer:
        out.append(f"The board item's Doer: {item.doer[2]}")
    if item.scope:
        out.append(f"The board item's Scope: {item.scope}")
    if item.lifts and not (look and item.lifts == ["Works"]):
        out.append(f"The board item's Lifts: {' | '.join(item.lifts)}")
    return out


def _said_lines(item: BoardItem, gate: str, person: str, ledger: str, text: str, day: str
                ) -> tuple[list[tuple[str, str]], dict[str, str | None]]:
    """The Log lines, each with its date, that put what was said on an item onto ``gate``, and the ``Asks again``
    they write or take off: a reply or a decision is ``answered`` on the day it was given; a waiting-only decision
    is a *Not yet*, never ``answered``; one by no one ``People:`` lists, or by one who may not answer ``person``'s
    gate, is a note. A *Not yet* older than the entry's last leaves ``Asks again`` as it is."""
    listed = {p.lower(): p for p in ledger_people(ledger) or []}
    given = max((r["date"] for r in _log(text)
                 if r["kind"] == "kept-waiting" and _gate_key(r["gate"]) == _gate_key(gate)), default=None)
    lines: list[tuple[str, str]] = []
    fields: dict[str, str | None] = {}
    for when, who, words, decision in _item_said(item):
        by = listed.get((who or (person if decision else "")).lower())
        words = _log_words("words", _one_line("what was said", words))
        if by is None or not _answers_for(ledger, person, by):
            lines.append((day, f"reply on the board by {who or 'no name'}, {when}: {words}"))
            continue
        if decision and item.decided_delegate:
            by = _delegated_by(by, item.decided_delegate, item.decided_scope)
        if decision and waiting_only(words):
            back = (date.fromisoformat(when) + timedelta(days=NOT_YET_DAYS)).isoformat()
            if back > day and (given is None or when >= given):
                fields["Asks again"] = back
                lines.append((when, f"kept waiting: {gate} — by {by}; answer \"{words}\"; asks again {back}"))
            else:
                lines.append((when, f"kept waiting: {gate} — by {by}; answer \"{words}\""))
            continue
        lines.append((when, f"answered: {gate} — by {by}; answer \"{words}\""))
        if given is None or when >= given:
            fields["Asks again"] = None
    return lines + [(day, note) for note in _unread_log(item)], fields


def _hidden_note(item: BoardItem, day: str) -> list[tuple[str, str]]:
    return [(day, f"the board hid this until {item.hide_until.isoformat()}")] if item.hide_until else []


def _with_sections(new: Mapping[str, str]):
    """A change of ``_rewritten()`` that writes the gate sections ``new`` ({key: words}), each in the place of the
    one the entry has, else in the gate writers' order among those it has, else where ``edit`` adds a section."""
    names = dict(GATE_SECTIONS)
    order = [k for k, _ in GATE_SECTIONS]

    def change(sections):
        sections = list(sections)
        for key in sorted(new, key=order.index):
            made = (f"{names[key]}:", f"**{names[key]}:** {new[key]}")
            keys = [_section_key(lead) if lead is not None else None for lead, _ in sections]
            if key in keys:
                sections[keys.index(key)] = made
                continue
            before = [i for i, k in enumerate(keys) if k in order[:order.index(key)]]
            after = [i for i, k in enumerate(keys) if k in order[order.index(key):]]
            at = before[-1] + 1 if before else after[0] if after else _section_place(sections)
            sections.insert(at, made)
        return sections
    return change


class _Move:
    """One run of ``take_board()``: the ledger's open entries as they stand so far, and what was written."""

    def __init__(self, entry_texts: Mapping[str, str], archived: Iterable[str], ledger: str, day: str,
                 ids: Sequence[tuple[str, str | None]], owner: str | None, person: str | None,
                 board_names: Sequence[str]) -> None:
        self.ledger, self.day, self.owner, self.person = ledger, day, owner, person
        self.board_names = list(board_names)
        self.ids = list(ids)
        self.short = 0  # entries to file with no id left
        self.live: dict[int, str] = {}
        for t in entry_texts.values():
            self.live[_num(entries(t)[0]["id"])] = t
        self.gone = {_num(entries(t)[0]["id"]): t for t in archived}
        self.written: set[int] = set()
        self.filed: dict[str, str] = {}
        self.declared = tuple(declared(ledger)[0])
        self.people = ledger_people(ledger) or []

    def record(self, num: int) -> dict:
        return entries(self.live[num])[0]

    def gates(self, num: int) -> list[tuple[str, str, str]]:
        return _person_gates(self.record(num))

    def keep(self, num: int, text: str) -> None:
        self.live[num] = text
        self.written.add(num)

    def asked(self, item: BoardItem) -> str:
        """The day a gate the move writes is logged as added: the day its item was, never after today."""
        return min(item.added.isoformat(), self.day) if item.added else self.day

    def person_of(self, item: BoardItem, text: str | None) -> str | None:
        """Whom an item is for: the person of the gate its Context names; else who decided it, the person of its
        entry's gate, the entry's Owner, the one name of the ledger's ``People:`` or of the board's, else the
        caller's."""
        listed = {p.lower(): p for p in self.people}
        named = re.findall(rf"\b(?:decision|step) \(({PERSON})\)", item.context or "")
        if named:
            return listed.get(named[0].lower())
        e = entries(text)[0] if text else None
        g = parse_gates(e["blocked_raw"], moved=True) if e else {"decisions": [], "steps": []}
        for name in (item.decided_by, *g["decisions"], *g["steps"], e["fields"].get("owner") if e else None,
                     *(x[0] for x in (self.people, self.board_names) if len(x) == 1), self.person):
            if name and name.lower() in listed:
                return listed[name.lower()]
        return None

    def new_id(self) -> tuple[str, str | None] | None:
        if not self.ids:
            self.short += 1
            return None
        return self.ids.pop(0)

    def entry(self, tid: str, nonce: str | None, title: str, fields: list[tuple[str, str]],
              sections: list[tuple[str, str]]) -> str:
        header = [("Priority", "Medium"), ("Type", "debt"), ("Added", self.day), *fields, ("Status", "Open")]
        if nonce is not None:
            header.append(("Id take", nonce))
        return entry_text(tid, title, header, sections, declared_fields=self.declared)

    def build_fields(self) -> list[tuple[str, str]]:
        return [*([("Owner", self.owner)] if self.owner else []), ("Kind", "build")]


def _context_of(item: BoardItem, parts: Mapping[str, str], more: Sequence[str] = ()) -> str:
    """A new entry's Context: the item's own, what has no other place, and the item it was with its Context."""
    was = f", whose Context was: {item.context}" if item.context else ""
    return _paragraph([parts.get("context", ""), *more, f"Moved from board item {item.id}{was}"])


def _own_entry(move: _Move, item: BoardItem, question: bool, look: bool, person: str, tid: str,
               nonce: str | None) -> str:
    """The new entry an item becomes (SPEC *Moving a repo*, *An entry of its own*)."""
    parts = _item_parts(item)
    title = _item_title(item.words)
    words = " ".join(item.words.split())
    more: list[str] = _unread_header(item)
    if question:
        ask = " ".join(parts.get("question", "").split()) or words
        if _said(ask) != _said(words):
            more.append(f"The board item's words: {words}")
        offered = _answers_line(item, tid, alone=True) if item.answers else None
        if item.answers and offered is None:
            more.append(f"The board offered: {' | '.join(_item_answers(item))}")
        plain = not item.answers and " | ".join(item.lifts or []) == _plain_answers()["lifts"]
        if item.lifts and offered is None and not plain:
            more.append(f"The board item's Lifts: {' | '.join(item.lifts)}")
        written = {"ask": ask, **(offered or _plain_answers())}
        if item.parts:
            more.append(f"The board item's Parts: {', '.join(item.parts)}")
        if item.doer:
            more.append(f"The board item's Doer: {item.doer[2]}")
        written["context"] = _context_of(item, parts, more)
        rec = _recommended(item, parts.get("recommended"))
        written.update({k: v for k, v in (("recommended", rec), ("caveats", parts.get("caveats"))) if v})
        text = move.entry(tid, nonce, title, move.build_fields(),
                          [("Why", MOVED_WHY), ("Fix", QUESTION_FIX), ("Done when", QUESTION_DONE)])
        return ask_entry(text, move.ledger, person, written, today=move.asked(item), scope=item.scope,
                         due=item.due.isoformat() if item.due else None)
    more += _uncarried(item, look=look)
    if parts.get("question"):
        more.append(f"The board item asked: {parts['question']}")
    text = move.entry(tid, nonce, title, [], [("Why", MOVED_WHY)])
    text = step_entry(text, move.ledger, person, words, today=move.asked(item), last=True, look=look,
                      context=_context_of(item, parts, more), due=item.due.isoformat() if item.due else None,
                      doer=item.doer[2] if item.doer else None)
    extra = {k: v for k, v in (("recommended", _recommended(item, parts.get("recommended"))),
                               ("caveats", parts.get("caveats"))) if v}
    return _rewritten(text, "move", {}, _with_sections(extra), [], move.day) if extra else text


def _check_entry(move: _Move, item: BoardItem, tid: str, nonce: str | None) -> str:
    """A session's own check on a day (a ``watch``): an entry ``until`` that day, or with no gate where it has
    come."""
    words = " ".join(item.words.split())
    until = item.due.isoformat() if item.due and item.due.isoformat() > move.day else None
    text = move.entry(tid, nonce, _item_title(words),
                      [*move.build_fields(), *([("Blocked by", f"until {until}")] if until else [])],
                      [("Why", MOVED_WHY),
                       ("Context", _context_of(item, {"context": _paragraph(item.detail)},
                                              [*_unread_header(item), *_uncarried(item, doer=True)])),
                       ("Fix", f"Make this check: {words}"), ("Done when", CHECK_A_DAY_DONE)])
    lines = [(move.day, f"gate added: until {until}")] if until else []
    for when, who, said, _ in _item_said(item):
        said = _log_words("words", _one_line("what was said", said))
        lines.append((move.day, f"reply on the board by {who or 'no name'}, {when}: {said}"))
    lines += [(move.day, note) for note in _unread_log(item)] + _hidden_note(item, move.day)
    return _rewritten(text, "move", {}, None, lines, move.day) if lines else text


def _stands_in(text: str) -> bool:
    """Whether a part's answers are still the plain ones ``part_gates()`` gave it for none."""
    if STAND_IN_NOTE not in text:
        return False
    try:
        got = entry_answers(text)
    except Refused:
        return False
    return bool(got) and got["default"] is None and got["answers"] == list(SWEEP_DECISION_ANSWERS) \
        and got["lifts"] == _every_lifting(SWEEP_DECISION_ANSWERS)


def _asks_its_question(move: _Move, item: BoardItem, num: int, person: str) -> bool:
    """Whether a ``decide`` item asks the entry's own question: the entry carries a ``decision`` of its person, the
    question is the entry's Ask word for word, and its answers have the labels of the entry's, in order, or the
    entry has none written, or only the plain ones standing in for none."""
    text = move.live[num]
    if not any(kind == "decision" and who.lower() == person.lower() for kind, who, _ in move.gates(num)):
        return False
    sections = _sections_of(text)
    ask = next(iter(sections.get("ask", [])), None)
    ask = _line_of(ask) if ask is not None else (move.record(num)["fields"].get("ask") or "")
    question = _item_parts(item).get("question") or item.words
    if _said(ask) != _said(question):
        return False
    if "answers" not in sections or _stands_in(text):
        return True
    try:
        got = entry_answers(text)
    except Refused:
        return False
    return [split_answer(a)[0] for a in got["answers"]] == item.answers


def _also_asked(move: _Move, item: BoardItem, num: int, person: str) -> tuple[str, str] | None:
    """(name, entry id) where someone else who wrote on the item is asked its question too, on entry ``num`` or on a
    part parted from it: which of the two gates the item is, nothing says."""
    note = PARTED_NOTE.format(tid=move.record(num)["id"])
    listed = {p.lower(): p for p in move.people}
    wrote = {listed.get((who or "").lower()) for _, who, _, _ in _item_said(item)} - {None, person}
    for n in [num, *(n for n, t in move.live.items() if note in t)]:
        for who in sorted(wrote):
            if _asks_its_question(move, item, n, who):
                return who, move.record(n)["id"]
    return None


def _asked_on(text: str, gate: str) -> str | None:
    """The day the gate was last added or asked again, by the Log."""
    return next((r["date"] for r in reversed(_log(text))
                 if r["kind"] in ("gate-added", "asked-again") and _gate_key(r["gate"]) == _gate_key(gate)), None)


def _onto_question(move: _Move, item: BoardItem, num: int, gate: str, person: str) -> None:
    """What only the item has, written on the entry whose question it asks."""
    text = move.live[num]
    record = move.record(num)
    parts = _item_parts(item)
    have = _sections_of(text)
    new: dict[str, str] = {}
    fields: dict[str, str | None] = {}
    other = _unread_header(item)  # and, below, what the entry has its own of, where the item's differs: for its Context
    stand_in = _stands_in(text)
    if stand_in:  # the item's answers take the plain ones' place, where one of them lifts
        theirs = _answers_line(item, record["id"], alone=True) if item.answers else None
        if theirs and "lifts" in theirs:
            new.update(theirs)
        elif item.answers:
            other.append(f"The board item offered: {' | '.join(_item_answers(item))}")
    elif item.answers and "answers" not in have:
        offered = _answers_line(item, record["id"], alone=False)
        if offered is None:
            raise Refused("its answers cannot be offered on an entry")
        new.update(offered)
    elif "answers" in have:
        if item.lifts and "lifts" not in have:
            new["lifts"] = " | ".join(x.replace("|", "\\|") for x in item.lifts)
        got = entry_answers(text)
        if item.default and got and got["default"] is None:
            new["answers"] = " | ".join(
                _written_answer(label, cons, label == item.default)
                for label, cons, _ in map(split_answer, got["answers"]))
    marked = None  # the answer the entry will show as its default
    offered: dict[str, str] = {}  # the consequence of each answer the entry will show
    if "answers" in have or "answers" in new:
        got = entry_answers(_rewritten(text, "move", {}, _with_sections(new), [], move.day) if new else text)
        if got:
            offered = {label: cons for label, cons, _ in map(split_answer, got["answers"])}
            if got["default"] is not None:
                marked = split_answer(got["answers"][got["default"]])[0]
    rec = parts.get("recommended")
    if marked is None or marked == item.default:
        rec = _recommended(item, rec)
    if offered and not (stand_in and other) and ((item.default and item.default != marked) or any(
            cons and _said(cons) != _said(offered.get(label, ""))
            for label, cons in zip(item.answers, item.consequences))):
        other.append(f"The board item offered: {' | '.join(_item_answers(item))}")
    for key, words in (("recommended", rec), ("caveats", parts.get("caveats"))):
        if not words:
            continue
        if key not in have:
            new[key] = words
            continue
        theirs = _paragraph(have[key])
        if key == "caveats":
            if _said(theirs) != _said(words):
                other.append(f"The board item's caveats: {words}")
            continue
        full = parts[key]  # with the label it backs
        if item.default and not full.startswith(f"{item.default}{CONSEQUENCE_SEP}"):
            full = f"{item.default}{CONSEQUENCE_SEP}{full}"
        lead = f"{marked}{CONSEQUENCE_SEP}" if marked else ""  # the entry's default may go unwritten on either side
        if _said(theirs.removeprefix(lead)) != _said(full.removeprefix(lead)):
            other.append(f"The board item recommended: {full}")
    if item.lifts is not None and "lifts" in have and "lifts" not in new \
            and sorted(item.lifts) != sorted(entry_answers(text)["lifts"] or []):
        other.append(f"The board item's Lifts: {' | '.join(item.lifts)}")
    elif item.lifts and "lifts" not in have and "lifts" not in new:  # no answers to write them with
        other.append(f"The board item's Lifts: {' | '.join(item.lifts)}")
    if item.doer:
        other.append(f"The board item's Doer: {item.doer[2]}")
    if item.due and "due" not in record["fields"]:
        fields["Due"] = item.due.isoformat()
    if item.scope and "scope" not in record["fields"]:
        fields["Scope"] = item.scope
    covers = dict(_listed_parts(text))
    for ref in item.parts:
        n = _num(ref) if "#" not in ref else None
        if n in move.live and (parse_part_of(move.record(n)["part_of_raw"])[0] or "") \
                and _num(parse_part_of(move.record(n)["part_of_raw"])[0]) == num \
                and _carried(move.live[n], gate, True) is not None:
            covers[n] = move.record(n)["id"]
    if set(covers) != set(_listed_parts(text)):
        new["covers"] = ", ".join(covers[n] for n in sorted(covers))
    for name, key, value in (("Due", "due", item.due.isoformat() if item.due else None), ("Scope", "scope", item.scope)):
        if value and key in record["fields"] and record["fields"][key].strip() != value:
            other.append(f"The board item's {name}: {value}")
    if uncovered := [r for r in item.parts if "#" in r or _num(r) not in covers]:
        other.append(f"The board item's Parts: {', '.join(uncovered)}")
    held = _paragraph(have.get("context", []))
    said = parts.get("context")
    if said and _said(said) in _said(held):
        said = None
    if said or other:
        new["context"] = _paragraph([held, said or "", *other])
    lines, asks = _said_lines(item, gate, person, move.ledger, text, move.day)
    fields.update(asks)
    lines += _hidden_note(item, move.day) + [(move.day, f"moved from board item {item.id}")]
    move.keep(num, _rewritten(text, "move", fields, _with_sections(new), lines, move.day))


def _onto_step(move: _Move, item: BoardItem, num: int, look: bool, person: str) -> None:
    """A step or a look written on the entry the person owns, with all the item has."""
    text = move.live[num]
    parts = _item_parts(item)
    words = " ".join(item.words.split())
    more = [*_unread_header(item), *_uncarried(item, look=look)]
    if parts.get("question"):
        more.append(f"The board item asked: {parts['question']}")
    context = _paragraph([*_sections_of(text).get("context", []), parts.get("context", ""), *more])
    out = step_entry(text, move.ledger, person, words, today=move.asked(item), look=look, context=context or None,
                     due=item.due.isoformat() if item.due else None, doer=item.doer[2] if item.doer else None)
    extra = {k: v for k, v in (("recommended", _recommended(item, parts.get("recommended"))),
                               ("caveats", parts.get("caveats"))) if v}
    lines, asks = _said_lines(item, f"step ({person})", person, move.ledger, out, move.day)
    lines += _hidden_note(item, move.day) + [(move.day, f"moved from board item {item.id}")]
    move.keep(num, _rewritten(out, "move", asks, _with_sections(extra), lines, move.day))


def _lifted_on(text: str, gate: str, since: date | None) -> str | None:
    """The day the Log last lifted ``gate``, on or after ``since``; None where it did not."""
    if since is None:
        return None
    return next((r["date"] for r in reversed(_log(text)) if r["kind"] == "gate-lifted"
                 and _gate_key(r["gate"]) == _gate_key(gate) and r["date"] >= since.isoformat()), None)


def _ledger_prefixed(fn):
    """``fn(…, ledger, …)``, the ledger's text its fifth argument, run with the ledger's prefixes."""
    @functools.wraps(fn)
    def run(items, closed, entry_texts, archived, ledger, **kwargs):
        with prefixed(prefixes(ledger)):
            return fn(items, closed, entry_texts, archived, ledger, **kwargs)
    return run


@_ledger_prefixed
def take_board(items: Sequence[BoardItem], closed: Sequence[BoardItem], entry_texts: Mapping[str, str],
               archived: Iterable[str], ledger: str, *, today: date | str,
               ids: Sequence[tuple[str, str | None]] = (), own: Iterable[str] = (), owner: str | None = None,
               person: str | None = None, repo: str | None = None, board_names: Sequence[str] = ()) -> dict:
    """The board's open ``items`` moved onto a moved ledger (v4.0, SPEC *Moving a repo*), as a pure function:
    ``closed`` the board's closed items, ``entry_texts`` the open entries' texts by any key and ``archived`` the
    archived ones', ``ledger`` the ledger's text. ``ids`` are the (id, take nonce or None) the caller took for the
    entries to file, used in the items' order; ``own`` the ids of listed items that ask something else; ``owner`` the
    ``Owner`` of a build entry filed; ``person`` whom an item is for where nothing names them; ``repo`` this repo's
    name, so a Context naming ``<repo>#TD-n`` is this ledger's; ``board_names`` the board's ``People:``.

    Returns ``{entries, filed, close, listed, rows, short, unused}``: the open entries written by id, the new ones by
    id, ``{item id: why}`` to close, ``[{item, why}]`` left for the session, ``[{item, row, id}]`` for each item,
    how many more ids are needed (with any, nothing is to be written) and the ids not used."""
    if format_major(ledger) < MOVED_MAJOR:
        raise Refused(f"the ledger does not declare Ledgerboard: {MOVED_MAJOR} — declare it, and run migrate-body, "
                      "before take-board")
    if moved_from(ledger) is None:
        raise Refused("the ledger has no `Moved from: <commit>` line, which says where this move was made from: "
                      "`migrate-body --moved-from <commit>` writes it while the ledger declares less than "
                      f"{MOVED_MAJOR}")
    day = utc_day(today, "take_board()'s today")
    move = _Move(entry_texts, archived, ledger, day, ids, owner, person, board_names)
    given = [_num(x) for x, _ in move.ids]
    if len(set(given)) != len(given) or set(given) & (move.live.keys() | move.gone.keys()):
        raise Refused("an id given is in the ledger or its archive already, or given twice")
    own = set(own)
    stray = set(own)
    taken = set()
    for it in closed:
        if m := ONTO_WHY_RE.search((it.closed and it.closed[1]) or ""):
            taken.add((_num(m["tid"]), _gate_key(m["gate"])))
    close: dict[str, str] = {}
    listed: list[dict] = []
    rows: list[dict] = []

    def left(item: BoardItem, why: str) -> None:
        listed.append({"item": item.id, "why": why})

    def done(item: BoardItem, row: str, why: str | None, tid: str | None = None) -> None:
        if why is not None:
            close[item.id] = why
        rows.append({"item": item.id, "row": row, "id": tid})

    def file_new(item: BoardItem, make) -> None:
        got = move.new_id()
        if got is None:
            return
        tid = got[0]
        try:
            text = make(tid, got[1])
            move.filed[tid] = _rewritten(text, "move", {}, None, [(move.day, f"moved from board item {item.id}")],
                                         move.day)
        except Refused:
            move.ids.insert(0, got)
            raise
        done(item, "filed", f"moved to {tid}", tid)

    for item in sorted(items, key=lambda i: (i.added or date.max, i.id or "", i.path)):
        if item.id is None:
            left(item, "its file's name is no id")
            continue
        kind = item.kind or ("decide" if item.answers else "act")
        look = kind == "look" or (kind in ("decide", "watch") and tuple(item.answers) == LIVE_LOOK_ANSWERS)
        question = kind == "decide" and not look
        if kind == "fyi":
            done(item, "note", None)
            continue
        words = " ".join(item.words.split())
        if any(r.fullmatch(words) for r in MACHINE_LINE_RES):
            done(item, "machine", "closed: the home's own record holds it")
            continue
        if item.decided is None and any(field_key(n) == "decided" for n, _ in item.fields):
            left(item, "its Decided does not read as an answer: write it as `<date>[ by <person>] — <label>`, or take "
                       "the line off")
            continue
        if any(field_key(n) == "closed" for n, _ in item.fields):  # open, so its Closed did not read
            left(item, "its Closed does not read as a close, which closing it would write over: write it as "
                       "`<date>[ — <why>]`, or take the line off")
            continue
        try:
            if kind == "watch" and not look:
                file_new(item, lambda tid, nonce, item=item: _check_entry(move, item, tid, nonce))
                continue
            ref = next((r for r in context_refs(item.context or "") if XREPO_ITEM_RE.match(r) or ID_ITEM_RE.match(r)),
                       None)
            if ref and "#" in ref:
                there, tid = ref.split("#", 1)
                if repo is None or there.lower() != repo.lower():
                    left(item, f"its entry is {ref}, another repo's: hand it there with `ao td add --repo` and close "
                               "it naming the ask")
                    continue
                ref = tid
            num = _num(ref) if ref else None
            text = move.live.get(num)
            whom = move.person_of(item, text)
            if whom is None:
                left(item, "it names no person People: lists: give --person, or mend the item")
                continue
            named = re.search(rf"\b(?:decision|step) \({PERSON}\)", item.context or "")
            named = named[0] if named else None
            if question and text is not None and not named and (also := _also_asked(move, item, num, whom)):
                left(item, f"{also[0]} wrote on it and is asked the same on {also[1]}, and it names no gate: name the "
                           "one it was asked on in its Context")
                continue
            want = named or (f"decision ({whom})" if question else None)
            if text is not None and want and not any(_gate_key(g) == _gate_key(want) for _, _, g in move.gates(num)):
                # a second person's gate that migrate-body parted from this entry is on the part
                note = PARTED_NOTE.format(tid=move.record(num)["id"])
                part = next((n for n, t in move.live.items() if note in t and _carried(t, want, True) is not None),
                            None)
                if part is not None:
                    num, text = part, move.live[part]
            said = _item_said(item)
            theirs = [x for x in said  # what the person said: by them, or by one who may answer for them
                      if (by := x[1] or (whom if x[3] else "")).lower() in {p.lower() for p in move.people}
                      and _answers_for(ledger, whom, by)]
            if question and text is not None:
                gate = next((g for kd, who, g in move.gates(num) if kd == "decision" and who.lower() == whom.lower()),
                            None)
                if gate is not None and _asks_its_question(move, item, num, whom) \
                        and (num, _gate_key(gate)) not in taken \
                        and not any(x[0] < (_asked_on(text, gate) or "") for x in theirs):
                    _onto_question(move, item, num, gate, whom)
                    taken.add((num, _gate_key(gate)))
                    tid = move.record(num)["id"]
                    done(item, "question", ONTO_WHY.format(tid=tid, gate=gate), tid)
                    continue
                if gate is not None and not theirs:
                    if item.id in own:
                        stray.discard(item.id)
                        file_new(item, lambda tid, nonce, item=item, whom=whom:
                                 _own_entry(move, item, True, False, whom, tid, nonce))
                    else:
                        left(item, f"{move.record(num)['id']} asks {whom} in other words or other answers: where it is "
                                   "the same question, write it once with `ledger.py ask` and close the item naming "
                                   f"the entry; else run take-board --own {item.id}")
                    continue
            there = text if text is not None else move.gone.get(num)
            if question and named and there is not None and _carried(there, named, True) is None \
                    and (lifted := _lifted_on(there, named, item.added)) \
                    and not any(x[0] > lifted for x in theirs):
                tid = entries(there)[0]["id"]
                done(item, "lifted", f"answered: {tid}'s {named} was lifted", tid)
                continue
            if not question and text is not None and not move.gates(num) \
                    and first_word(move.record(num)["fields"].get("owner")) in ("person", whom.lower()):
                _onto_step(move, item, num, look, whom)
                tid = move.record(num)["id"]
                done(item, "step", f"moved onto {tid} as its step", tid)
                continue

            def make(tid, nonce, item=item, whom=whom, question=question, look=look):
                text = _own_entry(move, item, question, look, whom, tid, nonce)
                gate = f"{'decision' if question else 'step'} ({whom})"
                lines, fields = _said_lines(item, gate, whom, move.ledger, text, move.day)
                lines += _hidden_note(item, move.day)
                return _rewritten(text, "move", fields, None, lines, move.day) if lines or fields else text
            file_new(item, make)
        except Refused as e:
            left(item, str(e))
    if stray:
        raise Refused(f"--own {', '.join(sorted(stray))}: no listed item that asks something else")
    return {"entries": {move.record(n)["id"]: move.live[n] for n in sorted(move.written)}, "filed": move.filed,
            "close": close, "listed": listed, "rows": rows, "short": move.short,
            "unused": [x for x, _ in move.ids]}


def part_gates(text: str, ledger: str, ids: Sequence[tuple[str, str | None]], *, today: date | str,
               owner: str | None = None) -> tuple[str, dict[str, str], list[dict], int]:
    """One open entry's two people's gates parted (v4.0, SPEC *Moving a repo*): the first stays, and each other
    becomes an entry ``Part of`` it with its own Ask. ``(new_text, {id: new entry}, [{id, from, person}], short)``,
    ``short`` how many ids are wanting, and then nothing is changed. ``ids`` as ``take_board()``'s."""
    e = entries(text)[0]
    decisions = [(who, g) for kind, who, g in _person_gates(e) if kind == "decision"]
    others = decisions[1:]
    if not others:
        return text, {}, [], 0
    if len(ids) < len(others):
        return text, {}, [], len(others) - len(ids)
    day = utc_day(today, "part_gates()'s today")
    have = _sections_of(text)
    new: dict[str, str] = {}
    said: list[dict] = []
    lines = []
    for (who, gate), (tid, nonce) in zip(others, ids):
        written = {k: (_line_of(v[0]) if k in ONE_LINE_SECTIONS else _paragraph(v))
                   for k, v in have.items() if k in QUESTION_SECTIONS and k != "covers" and v and v[0]}
        written.setdefault("ask", e["fields"].get("ask") or e["title"])
        stand_in = "answers" not in written
        if stand_in:
            written.update(_plain_answers())
        elif "lifts" not in written:
            labels = [split_answer(x)[0] for x in parse_answers_value(written["answers"])]
            if lifts := _every_lifting(labels):
                written["lifts"] = " | ".join(x.replace("|", "\\|") for x in lifts)
        header = [("Priority", e["fields"].get("priority") or "Medium"), ("Type", e["fields"].get("type") or "debt"),
                  ("Added", day), *([("Owner", owner)] if owner else []), ("Kind", "build"), ("Status", "Open"),
                  ("Part of", e["id"]), *([("Id take", nonce)] if nonce else [])]
        entry = entry_text(tid, f"{e['title']} (asked of {who})", header,
                           [("Why", f"{PARTED_NOTE.format(tid=e['id'])[0].upper()}"
                                    f"{PARTED_NOTE.format(tid=e['id'])[1:]}: one entry takes one person's."),
                            ("Fix", QUESTION_FIX), ("Done when", QUESTION_DONE)],
                           declared_fields=tuple(declared(ledger)[0]))
        # an answer already given must not read as older than the gate: the part's is logged as added when the gate was
        asked = _asked_on(text, gate) or first_word(e["fields"].get("added"))
        entry = ask_entry(entry, ledger, who, written, today=min(asked, day) if _real_day(asked) else day)
        given = _not_yet_given(text, gate, date.fromisoformat(day))
        notes = [PARTED_NOTE.format(tid=e["id"]), *([STAND_IN_NOTE] if stand_in else [])]
        fields = {"Asks again": (given + timedelta(days=NOT_YET_DAYS)).isoformat()} if given else {}
        if given:  # its line too, dated: what take-board reads, so an earlier reply leaves Asks again standing
            kept = next(r for r in reversed(_log(text))
                        if r["kind"] == "kept-waiting" and _gate_key(r["gate"]) == _gate_key(gate))
            notes.insert(0, (kept["date"], kept["text"]))
        new[tid] = _rewritten(entry, "move", fields, None, notes, day)
        said.append({"id": tid, "from": e["id"], "person": who})
        lines.append(f"parted: {gate} is asked on {tid}")
    fields = {"Blocked by": _written_blocked(", ".join(_blocked_without(e, [g for _, g in others]))) or None}
    return _rewritten(text, "move", fields, None, lines, day), new, said, 0


def asks_again_given(text: str, ledger: str, *, today: date | str) -> str:
    """One open entry with ``Asks again`` written for a *Not yet* already given on its decision (v4.0, SPEC *Moving
    a repo*), by the one test ``person_needs()`` reads a ledger below 4 by; unchanged where none stands, the entry
    has the field, or an answer stands on the gate."""
    e = entries(text)[0]
    day = date.fromisoformat(utc_day(today, "asks_again_given()'s today"))
    gates = [g for kind, _, g in _person_gates(e) if kind == "decision"]
    if not gates or "asks again" in e["fields"] or answer_standing(text, gates[0], ledger_not_answers(ledger)):
        return text
    given = _not_yet_given(text, gates[0], day)
    if given is None:
        return text
    return _rewritten(text, "move", {"Asks again": (given + timedelta(days=NOT_YET_DAYS)).isoformat()}, None, [],
                      day.isoformat())


def _entry_delegate_problem(ledger: str, entry: str, delegate: str, person: str) -> str | None:
    """``delegate_problem()`` over a moved ledger's entry (v4.0): the rules that have something to test."""
    with prefixed(_spelled_names([entry]) | set(prefixes(ledger))):
        found = entries(COMMENT_RE.sub("", str(entry)))
        g = parse_gates(found[0]["blocked_raw"], moved=True) if found else None
        if not g or not g["decisions"]:
            return "not a decision"
        holder = g["decisions"][0]
        scope = _gate_written(entry, found[0], "decision")["scope"]
    if scope is None:
        return "no Scope"
    people = ledger_people(ledger)
    grants = ledger_delegates(ledger)
    faulty = any(not why.startswith("ℹ") for _, why in _delegates_problems(_ledger_preamble(ledger), False, people))
    granted = not faulty and any(
        d.lower() == str(delegate).lower() and str(p).lower() == str(person).lower()
        and scope.lower() in {s.lower() for s in scopes or []} for d, p, scopes in grants or [])
    if not granted:
        return DELEGATE_RULES[2].format(delegate=delegate, person=person, scope=scope)
    on = {p.lower() for p in people or []}
    anyone = (ledger_answered_by(ledger) or "owner").lower() == "any"
    if person.lower() not in on or not (anyone or person.lower() == holder.lower()):
        return DELEGATE_RULES[3].format(person=person)
    return None


# ---------------------------------------------------------------------------------------------
# A move's preamble lines, the commit it was made from, and putting it back (v4.0, SPEC *Moving a repo*)
# ---------------------------------------------------------------------------------------------

ASKING_LINES = ("People", "Answered by", "Delegates", "Not answers")  # who may be asked, and who may answer
STAMP_LINES = ("Swept", "Swept-deep")  # the two sweep stamps a move takes to the ledger
MOVED_FROM_LINE = "Moved from"
MOVED_FROM_RE = re.compile(r"[0-9a-f]{7,64}")
# the `Closed:` why of an item closed as moved, take-board's own or a session's by hand
MOVED_TO_RE = re.compile(rf"^moved (?:to|onto) (?P<tid>{ID_SHAPE})\b")
_ANCHOR_LINES = ("Ledgerboard", "Live ref", "Prefix", MOVED_FROM_LINE, *ASKING_LINES, *STAMP_LINES)


def _line_places(text: str, name: str) -> list[int]:
    """The indexes, among ``text.split("\\n")``, of the lines that open ``<name>:``, outside HTML comments."""
    bare = COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text).split("\n")
    return [n for n, ln in enumerate(bare) if ln.startswith(f"{name}:")]


def _line_value(text: str, name: str) -> str | None:
    """The value of the first ``<name>:`` line, stripped, or None with no such line."""
    at = _line_places(text, name)
    return text.split("\n")[at[0]][len(name) + 1:].strip() if at else None


def _line_means(name: str, value: str | None) -> object:
    """What one of ``ASKING_LINES`` says, as ledgerboard reads it: a missing line is owner, or nothing."""
    if name == "Answered by":
        return (value or "owner").lower()
    if name == "People":
        return frozenset(n.strip().lower() for n in (value or "").split(",") if n.strip())
    if name == "Delegates":
        return frozenset((d.lower(), p.lower() if p else None, tuple(sorted(x.lower() for x in scopes or ())))
                         for d, p, scopes in _grants(value or ""))
    return frozenset(_answer_text(x) for x in parse_answers_value(value or ""))


def _without_lines(text: str, names: Sequence[str]) -> str:
    """``text`` without its ``<name>:`` lines, and without the second of two blank lines a removal leaves."""
    lines = text.split("\n")
    for n in sorted({n for name in names for n in _line_places(text, name)}, reverse=True):
        del lines[n]
        if 0 < n < len(lines) and not lines[n].strip() and not lines[n - 1].strip():
            del lines[n]
    return "\n".join(lines)


def _with_lines_added(text: str, added: Sequence[str]) -> str:
    """``text`` with the preamble lines ``added`` written after the last preamble line it has, else at its end."""
    if not added:
        return text
    eol = "\r" if "\r\n" in text else ""
    lines = text.split("\n")
    at = [n for name in _ANCHOR_LINES for n in _line_places(text, name)]
    if at:
        lines[max(at) + 1:max(at) + 1] = [ln.rstrip("\r") + eol for ln in added]
        return "\n".join(lines)
    return text.rstrip("\r\n") + f"{eol}\n{eol}\n" + "".join(f"{ln.rstrip(chr(13))}{eol}\n" for ln in added)


def move_preamble(board: str, ledger: str) -> tuple[str, str]:
    """A move's preamble lines taken from the board's ``README.md`` to the ledger's as they are written (v4.0, SPEC
    *Moving a repo*): ``(board's text, ledger's text)``. Refused where the ledger has one of ``ASKING_LINES`` that
    says something else, and where neither lists ``People:``. Of two stamps the later stays."""
    added: list[str] = []
    lines = ledger.split("\n")
    for name in (*ASKING_LINES, *STAMP_LINES):
        at = _line_places(board, name)
        if not at:
            continue
        line = board.split("\n")[at[0]]
        said, held = _line_value(board, name), _line_value(ledger, name)
        if held is None:
            added.append(line)
        elif name in ASKING_LINES:
            if _line_means(name, said) != _line_means(name, held):
                raise Refused(f"the board's `{name}: {said}` and the ledger's `{name}: {held}` say different things: "
                              "a move keeps what the board says, so take the ledger's line off, or make them one")
        elif _stamp_day(said) >= _stamp_day(held):
            n = _line_places(ledger, name)[0]
            lines[n] = line.rstrip("\r") + ("\r" if lines[n].endswith("\r") else "")
    if _line_value(board, "People") is None and _line_value(ledger, "People") is None:
        raise Refused("the board has no `People:` line, so no gate could name anyone: add it to the board, in a pull "
                      "request of its own that the person merges")
    return _without_lines(board, (*ASKING_LINES, *STAMP_LINES)), _with_lines_added("\n".join(lines), added)


def _stamp_day(value: str) -> str:
    """A stamp's date, ``""`` where it has none that reads, which sorts as the earlier."""
    head = value.split(maxsplit=1)
    return head[0] if head and _real_day(head[0]) else ""


def moved_from(ledger: str) -> str | None:
    """The commit a ledger's ``Moved from:`` line names, as written, or None with no line or an empty one.
    ``ledger`` is ``load()``'s ledger text, or its ``README.md``."""
    return _line_value(_ledger_preamble(ledger), MOVED_FROM_LINE) or None


def write_moved_from(readme: str, commit: str) -> str:
    """A ledger's ``README.md`` with ``Moved from: <commit>``, in the place of the line it has."""
    if not MOVED_FROM_RE.fullmatch(commit or ""):
        raise Refused(f"a commit is 7 to 64 hex digits, lower case, not {commit!r}")
    at = _line_places(readme, MOVED_FROM_LINE)
    if not at:
        return _with_lines_added(readme, [f"{MOVED_FROM_LINE}: {commit}"])
    lines = readme.split("\n")
    lines[at[0]] = f"{MOVED_FROM_LINE}: {commit}" + ("\r" if lines[at[0]].endswith("\r") else "")
    return "\n".join(lines)


def _tree_open_entries(tree: Mapping[str, str]) -> dict[str, tuple[str, str]]:
    """{name: (id as spelled or the file of an entry with no number, text)} of a tree's open entries, comments
    dropped."""
    led, _ = load(LEDGER_DIR, _tree_ls(tree), lambda p: tree.get(p))
    text, files = _placeheld(led)
    out = {}
    for tid, body in _entry_texts(text).items():
        if first_word(entries(body)[0]["fields"].get("status")) not in ARCHIVED_WORDS:
            out[_num(tid)] = (files.get(tid, tid), body)
    return out


def _tree_items(tree: Mapping[str, str]) -> tuple[dict[str, BoardItem], dict[str, list[BoardItem]]]:
    """(each open item by id, each id's closed items) of the board a tree holds; none for a repo with no board."""
    board = _tree_load(tree)
    open_items = {it.id: it for it in board.items if it.id}
    closed: dict[str, list[BoardItem]] = {}
    for it in board.closed:
        if it.id:
            closed.setdefault(it.id, []).append(it)
    return open_items, closed


def _asking(item: BoardItem | None) -> bool:
    return item is not None and item.kind != "fyi"


def _local_entry(ref: str, repo: str | None) -> int | None:
    """The number of the entry of this ledger that ``ref`` names; None for another repo's."""
    if "#" in ref:
        there, ref = ref.split("#", 1)
        if repo is None or there.lower() != repo.lower():
            return None
    return _num(ref) if ID_ITEM_RE.match(ref) else None


def _goes_by(item: BoardItem, repo: str | None) -> int | None:
    """The entry an item goes by: the first its ``Context`` names."""
    ref = next((r for r in context_refs(item.context or "") if XREPO_ITEM_RE.match(r) or ID_ITEM_RE.match(r)), None)
    return _local_entry(ref, repo) if ref else None


@_tree_scoped
def moved_since(then_tree: Mapping[str, str], now_tree: Mapping[str, str], repo: str | None = None) -> list[dict]:
    """What of the things a move carries over differs between two trees (v4.0, SPEC *Moving a repo*, *What has come
    since*): ``then_tree`` the commit ``Moved from:`` names, ``now_tree`` the default branch. Each tree maps the
    paths SPEC reads a tree at to their texts. ``[{what, id, change}]``: ``what`` is ``item`` (an open board item
    that is no note), ``gate`` (a person's gate on an open entry), ``entry`` (whether an entry an open item goes by
    is open, and its ``Owner``) or ``line`` (one of ``ASKING_LINES`` on the board), ``change`` ``added``, ``changed``
    or ``gone``. ``repo`` is this repo's name, as ``take_board()``'s."""
    out: list[dict] = []

    def differ(what: str, name: str, a: object, b: object) -> None:
        if a != b:
            out.append({"what": what, "id": name, "change": "added" if a is None else "gone" if b is None
                        else "changed"})

    then_items, now_items = _tree_items(then_tree)[0], _tree_items(now_tree)[0]
    went_by: set[int] = set()
    for iid in sorted(then_items.keys() | now_items.keys()):
        a, b = then_items.get(iid), now_items.get(iid)
        if not (_asking(a) or _asking(b)):
            continue
        differ("item", iid, a and a.raw, b and b.raw)
        went_by |= {_goes_by(it, repo) for it in (a, b) if it is not None} - {None}

    then_open, now_open = _tree_open_entries(then_tree), _tree_open_entries(now_tree)

    def gates(held: Mapping) -> dict:
        found = {}
        for num, (name, text) in held.items():
            sections = _sections_of(text)
            e = entries(text)[0]
            g = parse_gates(e["blocked_raw"], moved=True)
            header_ask = (e["fields"].get("ask") or "").strip()  # SPEC counts it as the Ask, and ``set`` logs no line
            # one read as no gate is compared as written, never refused: nobody can mend a past commit
            for gate in [*(f"decision ({w})" for w in g["decisions"]), *(f"step ({w})" for w in g["steps"]),
                         *_unread_gates(g)]:
                head = re.match(rf"(?:decision|step) \({PERSON}\)", gate, re.IGNORECASE)
                said = (head[0] if head else gate).lower()
                found[(num, name, _gate_key(gate))] = (
                    header_ask,
                    tuple((k, tuple(sections[k])) for k, _ in GATE_SECTIONS if k in sections),
                    tuple((r["date"], r["text"]) for r in log_lines(text) if said in r["text"].lower()))
        return found

    a_gates, b_gates = gates(then_open), gates(now_open)
    for key in sorted(a_gates.keys() | b_gates.keys()):
        differ("gate", key[1], a_gates.get(key), b_gates.get(key))

    def state(tree: Mapping[str, str], held: Mapping, num: int) -> tuple | None:
        if num in held:
            return "open", (entries(held[num][1])[0]["fields"].get("owner") or "").strip(), held[num][0]
        gone = _tree_ledger(tree)[1].get(num)
        if gone is None:
            return None
        e = entries(gone)[0]
        return "archived", (e["fields"].get("owner") or "").strip(), e["id"]

    for num in sorted(went_by):
        a, b = state(then_tree, then_open, num), state(now_tree, now_open, num)
        if (a and a[:2]) != (b and b[:2]):
            out.append({"what": "entry", "id": (a or b)[2],
                        "change": "added" if a is None else "gone" if b is None else "changed"})

    then_readme = then_tree.get(f"{BOARD_DIR}/{BOARD_README}", "")
    now_readme = now_tree.get(f"{BOARD_DIR}/{BOARD_README}", "")
    for name in ASKING_LINES:
        if _line_means(name, _line_value(then_readme, name)) != _line_means(name, _line_value(now_readme, name)):
            out.append({"what": "line", "id": name, "change": "changed"})
    return out


def moved_behind(then_tree: Mapping[str, str], now_tree: Mapping[str, str],
                 repo: str | None = None) -> list[tuple[str, str]]:
    """The merge check's refusals on a move that has fallen behind (v4.0, SPEC *The pull request that moves a repo*):
    one ``("move-behind", text)`` for each thing ``moved_since()`` names between ``then_tree``, the commit ``Moved
    from:`` names, and ``now_tree``, the default branch as it stands. ``[]`` where nothing has come since."""
    what = {"item": "board item {}", "gate": "{}'s gate", "entry": "entry {}", "line": "the board's `{}:` line"}
    return [("move-behind", f"the default branch has changed since this move was made: {what[d['what']].format(d['id'])}"
             f" {d['change']} — rebase, and put back what changed (take-board --put-back)")
            for d in moved_since(then_tree, now_tree, repo=repo)]


def _tree_entry_files(tree: Mapping[str, str]) -> dict[int, tuple[str, str]]:
    """{number: (path, text)} of each numbered entry file a tree holds, open or archived."""
    rx = re.compile(rf"{re.escape(LEDGER_DIR)}/(?:{LEDGER_ARCHIVE}/)?{PREFIX_SHAPE}-(\d+)\.md")
    return {int(m[1]): (p, t) for p, t in sorted(tree.items()) if (m := rx.fullmatch(p))}


def _log_texts(text: str) -> set[tuple[str, str]]:
    return {(r["date"], r["text"]) for r in log_lines(text)}


def _names_word(word: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w#-]){re.escape(word)}(?![\w-])", text))


@_tree_scoped
def put_back(head_tree: Mapping[str, str], then_tree: Mapping[str, str], now_tree: Mapping[str, str] | None = None, *,
             commit: str, repo: str | None = None) -> dict:
    """A move undone for what the default branch has changed since it was made (v4.0, SPEC *Moving a repo*, *A move
    that has fallen behind*): ``head_tree`` the rebased branch as it stands, ``then_tree`` the commit ``Moved from:``
    names, ``now_tree`` the default branch where the branch left it, and ``commit`` that one's, which the line then
    names. Returns ``{changes, differs, entries, items, moved}``: each path written with its text, or None to remove
    it; ``moved_since()``'s answer; what went back; and ``{closed path: open path}`` of the items reopened, whose
    links the caller follows."""
    now_tree = now_tree or {}
    readme_path, board_path = f"{LEDGER_DIR}/{LEDGER_README}", f"{BOARD_DIR}/{BOARD_README}"
    readme = head_tree.get(readme_path, "")
    if moved_from(readme) is None:
        raise Refused("the ledger has no `Moved from:` line: there is no move here to put back")
    differs = moved_since(then_tree, now_tree, repo=repo)
    head, then, now = _tree_entry_files(head_tree), _tree_entry_files(then_tree), _tree_entry_files(now_tree)
    boards = [_tree_items(t) for t in (head_tree, then_tree, now_tree)]
    head_open, head_closed = boards[0]
    now_open, now_closed = boards[2]
    live = {iid for items, _ in boards for iid, it in items.items() if _asking(it)}

    above: dict[tuple, tuple] = {}

    def top(node: tuple) -> tuple:
        while above.setdefault(node, node) != node:
            above[node] = above[above[node]]
            node = above[node]
        return node

    def link(a: tuple, b: tuple) -> None:
        above[top(a)] = top(b)

    # the items, each with the entry it goes by and those it has in its Parts
    for iid in sorted(live):
        top(("i", iid))
        versions = [items[iid] for items, _ in boards if iid in items]
        versions += [*head_closed.get(iid, []), *now_closed.get(iid, [])]
        for it in versions:
            for num in {_goes_by(it, repo), *(_local_entry(r, repo) for r in it.parts)} - {None}:
                link(("i", iid), ("e", num))

    # what the move made: an entry the branch alone has that names an item, or was parted from another
    made: dict[int, str] = {}
    parted: dict[int, int] = {}
    for num in sorted(head.keys() - then.keys() - now.keys()):
        text = head[num][1]
        e = entries(text)[0]
        named = [i for i in sorted(live) if any(_names_word(i, words) for _, words in _log_texts(text))]
        parent = parse_part_of(e["part_of_raw"])[0]
        why = next(iter(_sections_of(text).get("why", [])), "")
        from_ = _local_entry(parent, repo) if parent else None
        if from_ is not None and why.lower().startswith(PARTED_NOTE.format(tid=parent).lower()):
            parted[num] = from_
        if not named and num not in parted:
            continue
        made[num] = e["id"]
        for iid in named:
            link(("e", num), ("i", iid))
        if num in parted:
            link(("e", num), ("e", parted[num]))

    for num, (_, text) in head.items():
        if num in made or num not in now:
            continue
        new = _log_texts(text) - _log_texts(now[num][1])
        for iid in sorted(live):
            if any(_names_word(iid, words) for _, words in new):
                link(("e", num), ("i", iid))
        for other, tid in made.items():  # the move wrote the name of one it made
            if _names_word(tid, text) and not _names_word(tid, now[num][1]):
                link(("e", num), ("e", other))

    seeds: set[tuple] = set()
    for iid in sorted(live):
        for it in head_closed.get(iid, []):
            if iid in now_closed or not (m := MOVED_TO_RE.match((it.closed and it.closed[1]) or "")):
                continue
            num = _num(m["tid"])
            link(("i", iid), ("e", num))
            # a conflict resolved to the default branch's copy drops what the move wrote on the entry, and a line
            # that copy already had may name the item
            theirs = _log_texts(now[num][1]) if num in now else set()
            wrote = _log_texts(head[num][1]) - theirs if num in head else set()
            if not any(_names_word(iid, words) for _, words in wrote):
                seeds.add(("i", iid))
    seeds |= {("e", num) for num, src in parted.items()
              if src in head and src in now and head[src][1] == now[src][1]}

    every = any(d["what"] == "line" for d in differs)
    for d in differs:
        if d["what"] == "item":
            seeds.add(("i", d["id"]))
        elif d["what"] in ("gate", "entry") and ID_ITEM_RE.match(d["id"]):
            seeds.add(("e", _num(d["id"])))
    if every:
        seeds |= set(above) | {("e", n) for n in head.keys() & now.keys() if head[n] != now[n]}
    chosen = {top(s) for s in seeds}
    group = sorted((node for node in {*above, *seeds} if top(node) in chosen), key=str)

    changes: dict[str, str | None] = {}
    moved: dict[str, str] = {}
    put_entries, put_items = [], []

    def write(path: str, text: str | None) -> bool:
        if head_tree.get(path) == text:
            return False
        changes[path] = text
        return True

    for kind, key in group:
        if kind == "e":
            was, want = head.get(key), now.get(key)
            did = write(want[0], want[1]) if want else False
            if was and (want is None or want[0] != was[0]):
                did = write(was[0], None) or did
            if did:
                put_entries.append(entries((want or was)[1])[0]["id"])
            continue
        had = [f"{BOARD_DIR}/{it.path}" for it in [*head_closed.get(key, []),
                                                   *([head_open[key]] if key in head_open else [])]]
        if key in now_open:
            want_paths = [f"{BOARD_DIR}/{now_open[key].path}"]
            moved.update({p: want_paths[0] for p in had if p != want_paths[0]})
        else:
            want_paths = [f"{BOARD_DIR}/{it.path}" for it in now_closed.get(key, [])]
        did = False
        for p in want_paths:
            did = write(p, now_tree[p]) or did
        for p in had:
            if p not in want_paths:
                did = write(p, None) or did
        if did:
            put_items.append(key)

    if every:  # who may be asked, and who may answer: both READMEs as the default branch has them
        for path in (readme_path, board_path):
            text, there = head_tree.get(path), now_tree.get(path, "")
            if text is None:
                continue
            theirs = [there.split("\n")[n] for name in ASKING_LINES for n in _line_places(there, name)]
            mine = [text.split("\n")[n] for name in ASKING_LINES for n in _line_places(text, name)]
            if theirs != mine:
                write(path, _with_lines_added(_without_lines(text, ASKING_LINES), theirs))
    new = write_moved_from(changes.get(readme_path, readme), commit)
    write(readme_path, new)
    return {"changes": changes, "differs": differs, "entries": put_entries, "items": put_items, "moved": moved}
