"""An entry id's form, known here and nowhere else (design §4.4 *An entry's id carries its repo's short name*,
*One place knows the form*; TD-3603): its shape, its spelling, the compare by number, and the readers of prose, of
branch and session names and of file names. The page's script has one reader of its own, `AO.entryIds` in
`app.js`, held equal to this one by shared cases; `tests/test_entryid_one_place.py` fails on any other pattern,
`startswith` or slice for an id in `src/`, the vendored ledgerboard apart.

The forms ledgerboard already has are its own, called or bound here rather than copied.

An id is `<PREFIX>-<n>`. Where only an id can stand (a heading, a file name, a `lift/` branch) it is read by that
shape, whatever its prefix; prose, a branch and a session's name are read for `TD` and the prefixes the caller
names, its repo's. Where two readers differ on purpose in their edges, the edge is a name of its own below, with its
reason.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from functools import cache, lru_cache
from typing import Any

from sessionorc import ledgerboard as lb

PREFIX = lb.TD_PREFIX  # every ledger reads it
PREFIXES = (PREFIX,)  # the prefixes prose is read for, where its caller names none
SHAPE = lb.PREFIX_SHAPE  # a prefix: two to six capital letters

# -- the shape, as fragments for a reader's larger pattern -------------------------------------------------------

ID = lb.ID_SHAPE  # by its shape, whatever its prefix
# ASCII digits alone: what `stage_fetch` names a session by and hands to git, as ledgerboard's own part ids are read
ID_ASCII = rf"{SHAPE}-[0-9]+"
# no leading zero: the files and findings a run has just filed, each spelled as its take gave it
ID_FROM_1 = rf"{SHAPE}-[1-9]\d*"
ANY_ID = r"[a-z]{2,6}-\d+"  # typed in any case: a report's reference or a mail's `about` (§4.8)

ID_RE = lb.ID_ITEM_RE  # a whole local id, its digits captured (`fullmatch`, as every caller reads it)
HEADING_ID_RE = re.compile(rf"^## ({ID}):", re.M)  # each entry heading of a ledger's text, its id captured

# a lift's gate names (§4.9b *A live check waits on a gate for its build to be live*), a live check's reserved
LIVE_GATE = r"live(?:-\d+|-[a-z]{2,6}\d+)?"

# `TD-n` or `<repo>#TD-n` as a whole reference typed in any case (a claim's, a lifting ask's `about`)
REF_RE = re.compile(rf"(?:(?P<repo>[^#\s]+)#)?(?P<id>{ID})", re.IGNORECASE)


# The id part of a reference the UI's renderer draws as a link (§4.10 *A reference is drawn as a link*, TD-2428): its
# prefix captured as `pre`, its digits as `n`, ASCII (compile with `re.ASCII`), no edges of its own — the renderer's,
# wider than prose's, stand around it (`ui.render.REFERENCE`). Any prefix is matched; `linked` says which are ids
LINKED_ID = r"(?P<pre>[A-Za-z]{2,6})-(?P<n>\d+)"


def linked(pre: str, repo: str | None, qualified: bool) -> bool:
    """Whether `pre`, matched by `LINKED_ID` in a text, is a prefix of the entry's repo: the text's own for a bare id,
    the one named for `<repo>#`. Bare, `TD` is read in any case and every other prefix in capitals, as prose is."""
    name = pre.upper()
    return name in prefixes_of(repo) and (qualified or name == PREFIX or pre == name)


# -- the spelling and the compare --------------------------------------------------------------------------------


def is_id(ref: str) -> bool:
    """Whether `ref` is an entry's id and nothing else, typed in any case: the test that tells an entry from a job's
    or an audit's key."""
    return re.fullmatch(ID, ref, re.IGNORECASE) is not None


def prefix_of(tid: str) -> str:
    """The prefix of an id already known to be one, in capitals."""
    return tid.partition("-")[0].upper()


def number(tid: str) -> int:
    """The number of an id already known to be one."""
    return lb._num(tid)


def written(digits: str | int, prefix: str = PREFIX) -> str:
    """The id of `digits` as they are written: what a heading, a file name, a branch or a title spells."""
    return f"{prefix.upper()}-{digits}"


def spell(n: str | int, prefix: str = PREFIX) -> str:
    """The id of number `n` at the ledger's width: `TD-042`."""
    return written(f"{int(n):03d}", prefix)


def norm(tid: str) -> str:
    """An id at the ledger's width, its own prefix kept: `TD-42` is `TD-042`, `sl-4` is `SL-004`. Which prefix an
    entry of a repo has is its ledger's to say (`spelled`)."""
    return spell(number(tid), prefix_of(tid))


def spelled(tid: str, held: Iterable[str]) -> str:
    """`tid` as `held` spells the id of its number: two ids of one repo are compared by number, never as text, so
    `TD-4` is the `SL-004` that `held` holds. `tid` at the ledger's width where `held` has no such number."""
    n = number(tid)
    return next((norm(h) for h in held if is_id(h) and number(h) == n), norm(tid))


def by_number(held: Iterable[str]) -> dict[int, str]:
    """`held` by number, each as `spelled` answers it, the first held spelling of a number: made once where many ids
    are looked for in one `held`."""
    index: dict[int, str] = {}
    for h in held:
        if is_id(h):
            index.setdefault(number(h), norm(h))
    return index


def spelled_in(tid: str, index: Mapping[int, str]) -> str:
    """`spelled`, of an index `by_number` made."""
    return index.get(number(tid)) or norm(tid)


def short(tid: str) -> str:
    """An id with no padding: `TD-42`."""
    return written(number(tid), prefix_of(tid))


def same(a: Any, b: Any, prefixes: Sequence[str] | None = None) -> bool:
    """Two ids of one repo one entry, by number where both are ids in any case with one prefix (`TD-9` and `td-009`)
    or with two that the repo lists (`TD-4` and `SL-004`), else as written: `PR-12` is not `TD-012`. `prefixes` are the
    repo's (`prefixes_of`); a caller that knows no repo leaves them out, and every known repo's are read."""
    a, b = str(a or ""), str(b or "")
    if is_id(a) and is_id(b):
        one, two = prefix_of(a), prefix_of(b)
        names = all_prefixes() if prefixes is None else prefixes
        if one == two or (one in names and two in names):
            return number(a) == number(b)
    return a == b


def _alt(prefixes: Sequence[str]) -> str:
    """A pattern of any of `prefixes`, `TD` among them, the longest first."""
    names = {PREFIX, *(p.upper() for p in prefixes)}
    return "|".join(sorted((re.escape(p) for p in names), key=lambda p: (-len(p), p)))


def bare(prefixes: Sequence[str] = PREFIXES) -> str:
    """A fragment: a bare id with one of `prefixes` or `TD`, for a reader's larger pattern."""
    return rf"(?:{_alt(prefixes)})-\d+"


def upper(text: str, prefixes: Sequence[str] = PREFIXES) -> str:
    """`text` with each id's prefix in capitals, whatever case it was typed in: what a typed box is read as."""
    return re.sub(rf"(?i)\b(?:{_alt(prefixes)})-(?=\d)", lambda m: m.group(0).upper(), text)


# -- each repo's prefixes -----------------------------------------------------------------------------------------

_REPO_PREFIXES: dict[str, tuple[str, ...]] = {}  # by repo name, from the last repo facts this process read
_REPO_IDS: dict[str, tuple[str, ...]] = {}  # the ids such a repo's ledger holds, open and archived
_SPELLED: dict[str, str] = {}  # each repo's name as it is written, by its key
_SEEN: set[str] = set()  # the key of every repo read, with a name of its own or not


def learn(repos: Mapping[Any, Any]) -> None:
    """Keep each repo's prefixes from the `repos` readings (`{root: reading}`), for the readers of prose that know a
    text's repo by name (`prefixes_of`). Called wherever a process takes new repo facts."""
    for root, reading in repos.items():
        if not isinstance(reading, Mapping):
            continue
        name = str(reading.get("name") or "") or str(root).rstrip("/").rpartition("/")[2]
        _SEEN.add(name.casefold())
        _SPELLED[name.casefold()] = name
        led = reading.get("ledger") or {}
        got = tuple(led.get("prefixes") or ())
        if len(got) > 1:
            _REPO_PREFIXES[name.casefold()], _REPO_IDS[name.casefold()] = got, tuple(led.get("ids") or ())
        elif got:  # read, with no name of its own; a reading that could not be made keeps what was known
            _REPO_PREFIXES.pop(name.casefold(), None)
            _REPO_IDS.pop(name.casefold(), None)


def _key(repo: str | None) -> str:
    """A repo's key here: the last component of its name or root, whatever its case (a claim's is casefolded)."""
    return str(repo or "").rstrip("/").rpartition("/")[2].casefold()


def named_repos() -> dict[str, dict[str, list[str]]]:
    """`{name: {prefixes, ids}}` of each known repo with a name of its own: what the home tells a node, which reads no
    repo facts and reads its own sessions' branches (§4.4)."""
    # `list` first: a thread asks this while the loop may `learn`
    return {n: {"prefixes": list(p), "ids": list(_REPO_IDS.get(n, ()))} for n, p in list(_REPO_PREFIXES.items())}


def take_named(repos: Mapping[Any, Any]) -> None:
    """A node's `learn`: the home's `named_repos`, whole, in place of what was known."""
    _REPO_PREFIXES.clear()
    _REPO_IDS.clear()
    for name, got in repos.items():
        if isinstance(got, Mapping) and got.get("prefixes"):
            _REPO_PREFIXES[str(name)] = tuple(got["prefixes"])
            _REPO_IDS[str(name)] = tuple(got.get("ids") or ())


def prefixes_of(repo: str | None) -> tuple[str, ...]:
    """The prefixes prose of `repo` is read for: its own and `TD`; `TD` alone for no repo or one not known."""
    return _REPO_PREFIXES.get(_key(repo), PREFIXES)


def held_of(repo: str | None) -> tuple[str, ...]:
    """The ids the ledger of a repo with a name of its own holds: what a branch of its prefix is looked up in."""
    return _REPO_IDS.get(_key(repo), ())


@lru_cache(maxsize=64)
def _by_number(held: tuple[str, ...]) -> dict[int, str]:
    """`by_number`, made once a reading: `as_held` is asked of every entry of one."""
    return by_number(held)


def as_held(tid: str, repo: str | None) -> str:
    """`tid`, an id read in text that is stored or was sent as written, as `repo`'s ledger spells the entry of its
    number (§4.4 *A number the ledger does not hold yet*: a mail sent before the filing merge says `TD-6` of what is
    `SL-006`). Unchanged for a repo with no name of its own, for a prefix it does not list, and for a number its ledger
    does not hold."""
    held = held_of(repo)
    if not held or not is_id(tid) or prefix_of(tid) not in prefixes_of(repo):
        return tid
    return spelled_in(tid, _by_number(held))


def prefix_map() -> dict[str, list[str]]:
    """`{repo: prefixes}` of each known repo with a name of its own, the repo as it is named: what a page carries for
    its script's reader (§4.4 *On a screen the repo is shown only where it is needed*)."""
    return {_SPELLED.get(n, n): list(p) for n, p in _REPO_PREFIXES.items()}


def only_repo() -> str:
    """The one repo the readings this process took name, as it is written, or "" where they name none or several: a
    page of that repo writes its ids bare."""
    return _SPELLED.get(key := next(iter(_SEEN)), key) if len(_SEEN) == 1 else ""


def show(ref: str, *, one_repo: bool = False, own: str | None = None) -> str:
    """`ref`, a `<repo>#<id>`, as a page or a listing writes it (§4.4 *On a screen the repo is shown only where it is
    needed*): bare on a page or line of one repo (`one_repo`, or `own` naming the ref's), and on a mixed one where its
    prefix is not `TD`, the ref's own repo is known to list it and no other known repo does; else as it is, so a process
    that has read no repo names every one. What is no qualified ref is unchanged."""
    s = str(ref or "")
    repo, hash_, tid = s.rpartition("#")
    if not hash_:
        return s
    if one_repo or (own and _key(own) == _key(repo)):
        return tid
    if not is_id(tid) or (name := prefix_of(tid)) == PREFIX or name not in prefixes_of(repo):
        return s
    return s if any(n != _key(repo) and name in p for n, p in _REPO_PREFIXES.items()) else tid


def shown(ref: str, repo: str | None = None) -> str:
    """`ref` as a page that draws refs from anywhere writes it (§4.4 *On a screen the repo is shown only where it is
    needed*): an entry's id qualified by a repo that was read, written as `show` writes it; anything else (a PR's
    number, a repo not read) as it is. `repo` is the text's own repo, whose entry a bare id is."""
    s = str(ref or "")
    if repo and "#" not in s and is_id(s):
        s = f"{repo}#{as_held(s, repo)}"
    named, hash_, tid = s.rpartition("#")
    if not hash_ or not is_id(tid) or _key(named) not in _SEEN:
        return s
    return show(s, one_repo=bool(only_repo()))


def all_prefixes() -> tuple[str, ...]:
    """`TD` and every known repo's prefixes: what the feedback scrub covers."""
    return tuple(sorted({PREFIX, *(p for names in _REPO_PREFIXES.values() for p in names)}))


# -- prose -------------------------------------------------------------------------------------------------------


@cache
def prose_re(prefixes: tuple[str, ...] = PREFIXES) -> re.Pattern[str]:
    """An entry named in ordinary text, in capitals: `TD-n` or one of `prefixes`, the text's repo's; or `<repo>#` and
    an id of any prefix, the `#` and the repo saying what it is, the `<repo>` a checkout's name or its origin's path
    (`owner/name`, deeper for a nested group; TD-1371). Groups: `repo`, `prefix`, `n`."""
    return re.compile(
        rf"(?<![\w-])(?:(?P<repo>[\w.-]+(?:/[\w.-]+)*)#|(?=(?:{_alt(prefixes)})-\d))(?P<prefix>{SHAPE})-(?P<n>\d+)\b"
    )


def read(text: str, prefixes: Sequence[str] = PREFIXES) -> tuple[str, ...]:
    """The entries `text` names, in order, each once: each with its number as the ledger writes it, and an origin
    path's `<repo>` lowercased, as ledgerboard compares it (TD-1371)."""
    seen: list[str] = []
    for m in prose_re(tuple(prefixes)).finditer(text):
        repo = m["repo"] or ""
        if repo and m.start("repo") and text[m.start("repo") - 1] == "/":
            repo = repo.rpartition("/")[2]  # a link's path (`/repo/<name>#TD-n`, a URL): its last part, as before
        repo = repo.lower() if "/" in repo else repo
        tid = spell(m["n"], m["prefix"])
        ref = f"{repo}#{tid}" if repo else tid
        if ref not in seen:
            seen.append(ref)
    return tuple(seen)


# -- branch and session names ------------------------------------------------------------------------------------

_LOW = PREFIX.lower()


@cache
def _names(prefixes: tuple[str, ...]) -> str:
    """An id's opening in a branch's or a session's name, in either case: `td` with its hyphen or without, any other
    prefix with it. Its group is the prefix."""
    others = [p for p in _alt(prefixes).split("|") if p != PREFIX]
    return rf"({_LOW}(?=-?\d){''.join(rf'|{p.lower()}(?=-)' for p in others)})-?"


# A branch of a prefix other than `TD` counts only where the repo's ledger, or the branch's own tree, holds an entry so
# spelled: the reader says what the name writes, and its caller looks it up (`fix-me-2` is `ME-2` only if there is one).


def branch_id(branch: str, prefixes: Sequence[str] = PREFIXES) -> str:
    """The id a work branch is named for from its start (cadence §4: `tdNNN-<slug>`), as written, or "": no other
    shape, since anything looser would turn `release-2` and `ui-3-fix` into ledger references."""
    m = re.match(rf"^{_names(tuple(prefixes))}(\d{{1,4}})(?:[-_].*)?$", branch, re.IGNORECASE)
    return written(m[2], m[1]) if m else ""


def branch_ids(branch: str, prefixes: Sequence[str] = PREFIXES) -> tuple[str, ...]:
    """Each id that is a whole token anywhere in a branch name, as written, for a pull request found by the entry it
    works on (TD-2051)."""
    found = re.finditer(rf"(?<![a-z0-9]){_names(tuple(prefixes))}(\d+)(?![a-z0-9])", branch, re.IGNORECASE)
    return tuple(written(m[2], m[1]) for m in found)


def branch_numbers(branch: object) -> frozenset[int]:
    """Every number written in a branch name, a superset of the numbers of the ids `branch_ids` reads in it under any
    prefixes, since each id's digits are a whole run of digits. What an index of branches is keyed by."""
    return frozenset(int(n) for n in re.findall(r"\d+", branch)) if isinstance(branch, str) else frozenset()


def held_as(tid: str, held: Iterable[str]) -> str:
    """The entry a branch names by `tid`, or "", `held` being its repo's ledger's ids (or the branch's own tree's):
    a prefix other than `TD` counts only where an entry so spelled is held, and is that entry as `held` spells it;
    `TD` finds an entry of any prefix, and is else `tid` as written."""
    if not tid:
        return ""
    held = [h for h in held if is_id(h)]
    if prefix_of(tid) != PREFIX:
        return next((h for h in held if norm(h) == norm(tid)), "")
    return next((h for h in held if number(h) == number(tid) and prefix_of(h) != PREFIX), tid)


def beside_id(name: str, prefixes: Sequence[str] = PREFIXES) -> str:
    """The entry of the person's own session started beside another holder: `with-td-<n>`, else `with-td-<n>-<k>` for
    the second to the ninth, tested on the lower-cased name (§4.5 screen 12 *Beside another holder*, TD-1984)."""
    alt = _alt(prefixes).lower()
    m = re.fullmatch(rf"with-({alt})-(\d+)(?:-[2-9])?", name)
    return written(m[2], m[1]) if m else ""


def named_id(name: str, prefixes: Sequence[str] = PREFIXES) -> str:
    """The entry of a session named `td-<n>`, lower-cased and whole, or ""."""
    m = re.fullmatch(rf"({_alt(prefixes).lower()})-(\d+)", name)
    return written(m[2], m[1]) if m else ""


def is_find_id(word: str) -> bool:
    """Whether a lower-cased find word is an id, `<repo>#` or not, under any prefix a known repo has."""
    return re.fullmatch(rf"(?:[\w.-]+(?:/[\w.-]+)*#)?(?:{_alt(all_prefixes()).lower()})-\d+", word) is not None


def same_word(word: str, ref: str) -> bool:
    """A typed `[<repo>#]<id>` names the entry of `ref`, a `<repo>#<id>`: one number, and both prefixes ones `ref`'s
    repo lists, so `TD-4` is its `SL-004` (§4.4 *An id with the wrong prefix of the same repo still finds its
    entry*)."""
    w, r = REF_RE.fullmatch(word), REF_RE.fullmatch(ref)
    if not (w and r and r["repo"]) or (w["repo"] and _key(w["repo"]) != _key(r["repo"])):
        return False
    names = prefixes_of(r["repo"])
    return prefix_of(w["id"]) in names and prefix_of(r["id"]) in names and number(w["id"]) == number(r["id"])


def unpad(text: str) -> str:
    """A find word or ref, lower-cased, its id's number without padding, so `td-062` and `td-62` are one (§4.5 screen 6
    *Find*)."""
    if "-0" not in text:  # nothing to strip: the Queue's find asks this of every token and ref
        return text
    return re.sub(rf"(?<![a-z])((?:{_alt(all_prefixes()).lower()})-)0+(?=\d)", r"\1", text)


def find_source(word: str) -> str:
    """`word`, a lower-cased find word, as a pattern of itself in a text: an id's number at any padding."""
    alt = _alt(all_prefixes()).lower()
    return re.sub(rf"((?:{alt})\\\-)(\d+)", lambda m: f"{m.group(1)}0*{int(m.group(2))}", re.escape(word))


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
