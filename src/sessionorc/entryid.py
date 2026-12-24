"""An entry id's form, known here and nowhere else (design §4.4 *An entry's id carries its repo's short name*,
*One place knows the form*; TD-3603): its shape, its spelling, the compare by number, and the readers of prose, of
branch and session names and of file names. The page's script has one reader of its own, `AO.entryIds` in
`app.js`, held equal to this one by shared cases; `tests/test_entryid_one_place.py` fails on any other pattern,
`startswith` or slice for an id in `src/`, the vendored ledgerboard apart.

The forms ledgerboard already has are its own, called or bound here rather than copied.

Every reader takes the prefix `TD` alone today. Where two readers differ on purpose in their edges, the edge is a
name of its own below, with its reason.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import cache
from typing import Any

from sessionorc import ledgerboard as lb

PREFIX = "TD"
PREFIXES = (PREFIX,)  # the prefixes prose is read for, where its caller names none

# -- the shape, as fragments for a reader's larger pattern -------------------------------------------------------

ID = rf"{PREFIX}-\d+"
ID_N = rf"{PREFIX}-(\d+)"  # the same, its digits captured
# ASCII digits alone: what `stage_fetch` names a session by and hands to git, as ledgerboard's own part ids are read
ID_ASCII = rf"{PREFIX}-[0-9]+"
# no leading zero: the files and findings a run has just filed, each spelled as its take gave it
ID_FROM_1 = rf"{PREFIX}-[1-9]\d*"
ANY_ID = r"[a-z]{2,6}-\d{1,4}"  # any prefix, to four digits: a report's reference or a mail's `about` (§4.8)

ID_RE = lb.ID_ITEM_RE  # a whole local id, its digits captured (`fullmatch`, as every caller reads it)
HEADING_ID_RE = re.compile(rf"^## ({ID}):", re.M)  # each entry heading of a ledger's text, its id captured

# a lift's gate names (§4.9b *A live check waits on a gate for its build to be live*), a live check's reserved
LIVE_GATE = rf"live(?:-\d+|-{PREFIX.lower()}\d+)?"

# `TD-n` or `<repo>#TD-n` as a whole reference typed in any case (a claim's, a lifting ask's `about`)
REF_RE = re.compile(rf"(?:(?P<repo>[^#\s]+)#)?(?P<id>{ID})", re.IGNORECASE)


def linked_id(prefixes: Sequence[str] = PREFIXES) -> str:
    """The id part of a reference the UI's renderer draws as a link (§4.10 *A reference is drawn as a link*, TD-2428),
    its digits captured as `n`: the prefix in any case, ASCII digits (compile with `re.ASCII`), and no edges of its
    own — the renderer's, wider than prose's, stand around it (`ui.render.REFERENCE`)."""
    alt = "|".join(re.escape(p) for p in prefixes)
    return rf"(?i:{alt})-(?P<n>\d+)"


# -- the spelling and the compare --------------------------------------------------------------------------------


def number(tid: str) -> int:
    """The number of an id already known to be one."""
    return lb._num(tid)


def written(digits: str | int) -> str:
    """The id of `digits` as they are written: what a heading, a file name, a branch or a title spells."""
    return f"{PREFIX}-{digits}"


def spell(n: str | int) -> str:
    """The id of number `n` at the ledger's width: `TD-042`."""
    return written(f"{int(n):03d}")


def norm(tid: str) -> str:
    """An id by its number, as the script compares them: `TD-42` and `TD-042` are one entry."""
    return spell(number(tid))


def norm_any(ref: str) -> str:
    """A reference of `ANY_ID`'s shape as it is compared: its prefix in capitals, its number at the ledger's width."""
    prefix, _, digits = ref.partition("-")
    return f"{prefix.upper()}-{int(digits):03d}"


def short(tid: str) -> str:
    """An id with no padding: `TD-42`."""
    return written(number(tid))


def has_prefix(ref: str) -> bool:
    """Whether `ref` is written as an entry's id, by its opening alone: the test that tells an entry from a job's
    or an audit's key, none of which opens so."""
    return ref.startswith(written(""))


def same(a: Any, b: Any) -> bool:
    """Two ids one entry, by number where both are ids in any case (`TD-9` and `td-009`), else as written."""
    a, b = str(a or ""), str(b or "")
    if re.fullmatch(ID, a, re.I) and re.fullmatch(ID, b, re.I):
        return number(a) == number(b)
    return a == b


def upper(text: str) -> str:
    """`text` with each id's prefix in capitals, whatever case it was typed in: what a typed box is read as."""
    return re.sub(rf"(?i)\b{PREFIX}-(?=\d)", written(""), text)


# -- prose -------------------------------------------------------------------------------------------------------


@cache
def prose_re(prefixes: tuple[str, ...] = PREFIXES) -> re.Pattern[str]:
    """An entry named in ordinary text, in capitals: `TD-n`, or `<repo>#TD-n`, the `<repo>` a checkout's name or
    its origin's path (`owner/name`, deeper for a nested group; TD-1371). Groups: `repo`, `prefix`, `n`."""
    alt = "|".join(re.escape(p) for p in prefixes)
    return re.compile(rf"(?<![\w-])(?:(?P<repo>[\w.-]+(?:/[\w.-]+)*)#)?(?P<prefix>{alt})-(?P<n>\d+)\b")


def read(text: str, prefixes: Sequence[str] = PREFIXES) -> tuple[str, ...]:
    """The entries `text` names, in order, each once: each with its number as the ledger writes it, and an origin
    path's `<repo>` lowercased, as ledgerboard compares it (TD-1371)."""
    seen: list[str] = []
    for m in prose_re(tuple(prefixes)).finditer(text):
        repo = m["repo"] or ""
        if repo and m.start("repo") and text[m.start("repo") - 1] == "/":
            repo = repo.rpartition("/")[2]  # a link's path (`/repo/<name>#TD-n`, a URL): its last part, as before
        repo = repo.lower() if "/" in repo else repo
        tid = f"{m['prefix']}-{int(m['n']):03d}"
        ref = f"{repo}#{tid}" if repo else tid
        if ref not in seen:
            seen.append(ref)
    return tuple(seen)


# -- branch and session names ------------------------------------------------------------------------------------

_LOW = PREFIX.lower()
# a work branch named for its entry from its start (cadence §4: `tdNNN-<slug>`), and no other shape: anything
# looser would turn `release-2` and `ui-3-fix` into ledger references
BRANCH_RE = re.compile(rf"^{_LOW}-?(\d{{1,4}})(?:[-_].*)?$", re.IGNORECASE)
# an id as a whole token anywhere in a branch name, for a pull request found by the entry it works on (TD-2051)
TOKEN_RE = re.compile(rf"(?<![a-z0-9]){_LOW}-?(\d+)(?![a-z0-9])", re.IGNORECASE)
# the person's own session started beside another holder: `with-td-<n>`, else `with-td-<n>-<k>` for the second to the
# ninth, tested on the lower-cased name (§4.5 screen 12 *Beside another holder*, TD-1984)
BESIDE_RE = re.compile(rf"^with-{_LOW}-(\d+)(?:-[2-9])?$")
FIND_RE = re.compile(rf"(?:[\w.-]+(?:/[\w.-]+)*#)?{_LOW}-\d+")  # a find word that is an id, lower-cased
NAME_RE = re.compile(rf"{_LOW}-(\d+)")  # a session named `td-<n>`, lower-cased and whole


def unpad(text: str) -> str:
    """A find word or ref, lower-cased, its id's number without padding, so `td-062` and `td-62` are one (§4.5 screen 6
    *Find*)."""
    if f"{_LOW}-0" not in text:  # nothing to strip: the Queue's find asks this of every token and ref
        return text
    return re.sub(rf"{_LOW}-0*(?=\d)", f"{_LOW}-", text)


def find_source(word: str) -> str:
    """`word`, a lower-cased find word, as a pattern of itself in a text: an id's number at any padding."""
    return re.sub(rf"({_LOW}\\\-)(\d+)", lambda m: f"{m.group(1)}0*{int(m.group(2))}", re.escape(word))


def name_forms(tid: str) -> tuple[str, str]:
    """The two ways a session's or a worktree's name writes `tid`: as the ref is (`td-008`) and unpadded (`td-8`),
    both lower-cased (TD-2422)."""
    return tid.lower(), short(tid).lower()


def slug(tid: str) -> str:
    """`tid` as one word of a name: `td42`, its digits as written."""
    return tid.replace("-", "").lower()


# -- file names --------------------------------------------------------------------------------------------------

FILE_RE = re.compile(rf"({ID})\.md")  # an entry's file, its id captured (`fullmatch`)
FILE_FROM_1 = rf"({ID_FROM_1})\.md"  # the same for a run's new filings, as a fragment behind a directory
