"""The closed markdown subset a message to the person is drawn in (design §4.10 *How a message to a
person is written*, §4.5a *Inbox row: details*; TD-127, built by TD-138).

The UI's **own renderer**, not a vendored library behind a sanitiser, so that *no raw HTML reaches
a page* is a property of this code rather than of a configuration: every character of the source
passes through `html.escape` on its way out, and the only tags emitted are the ones written below.

The subset: paragraphs (a line break inside one is kept), `*em*` and `**strong**`, `` `code` ``,
fenced code blocks, `-` and `1.` lists, `[text](url)`, and a quote (lines that open with `>`). Everything else
— raw HTML, headings, images, tables — is drawn as the characters typed.

**A link is the one pressable thing text can make** (§4.5, TD-071 item 8): drawn only when its
target is absolute `http` or `https` and not the UI's own origin, opened in a new tab with
`noopener`, and followed by its host in small print, so link text can never pass for one of the
page's controls. Any other link is its characters.

**A reference is drawn as a link too** (§4.10 *A reference is drawn as a link*, TD-2428): `TD-n`, `#n`
and `!n`, read in the plain runs alone, `a.reflink`, its target made here from the form and the forge
table (`set_forges`), never from a URL the text carried. Only where the caller passes the text's repo.

`fold` is the Inbox's split of a text into what the row draws and what goes under *details*;
`fold_head` is a board line's (TD-279), cut after its bold head and the sentence after it.
"""

from __future__ import annotations

import functools
import itertools
import re
from collections.abc import Iterable
from html import escape
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from sessionorc import entryid, ledgerboard
from sessionorc.ledger import pick_repo
from sessionorc.mail import _FENCE, CODE_SPAN, SENTENCE, paragraph_break  # noqa: F401 — re-exported (§4.10, TD-1846)

# §4.5a *Inbox row: details*: the backstop for text nobody shaped — no blank line and longer than this.
FOLD_CHARS = 300
# design §4.10 *How a message to a person is written* (TD-127, built by TD-139): past this many words
# the first paragraph is more than the person reads before deciding, and `ao msg` says so.
FIRST_PARA_WORDS = 60

_UL = re.compile(r"^[ \t]*-[ \t]+(.*)$")
_OL = re.compile(r"^[ \t]*(\d{1,9})[.)][ \t]+(.*)$")
_INLINE = re.compile(
    CODE_SPAN  # a code span: its contents are characters
    + r"|(?<!!)\[(?P<ltext>[^\[\]\n]+)\]\((?P<url>[^()\s]+)\)"  # a link, never an image
    r"|\*\*(?P<strong>(?=\S).+?(?<=\S))\*\*"
    r"|(?<![*\w])\*(?P<em>(?=[^\s*]).*?(?<=[^\s*]))\*(?![*\w])"
)
# the end of a sentence, for the backstop: a stop and then white space or the end
_SENTENCE_END = re.compile(r"[.!?][)\"'”’]*(?=\s|$)")


def _netloc(url: str) -> str:
    return (urlsplit(url).netloc or "").lower()


def _link(text: str, url: str, origin: str | None) -> str | None:
    """The link's HTML, or None when the target is not one this page may draw (§4.10)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    if origin and parts.netloc.lower() == _netloc(origin):
        return None  # the UI's own origin: a link there would be a control made from text
    return (
        f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(text)}</a>'
        f' <small class="lhost">{escape(host)}</small>'
    )


# -- references (§4.10 *A reference is drawn as a link*, TD-2428) ----------------------------------------------

_REPO = r"[A-Za-z0-9][\w.-]*(?:/[\w.-]+)*"  # a name, or an origin path (a GitLab group's `group/sub/name`)
# an entry (`TD-n`, `<repo>#TD-n`) or a number (`#n`, `!n`, `<repo>#n`), the leftmost match taken whole. A bare id is
# none where `#` or `!` and a digit follow: there it is a repo's name (`web-2#14`)
_ENTRY = rf"(?:(?P<erepo>{_REPO})#)?{entryid.LINKED_ID}(?(erepo)|(?![#!]\d))"
_NUMBER_FORM = rf"(?P<nrepo>{_REPO})?(?P<mark>[#!])(?P<num>\d+)"
_END = r"(?![\w-]|\.\w)"
_FORM = rf"(?:{_ENTRY}|{_NUMBER_FORM}){_END}"
# before it, no word character and none of `- . # ! /`. A `/` is admitted only where a reference ends just before it,
# which `_matches` reads by `_CHAINED` from there (a lookbehind of a reference is of no fixed width). Refusing it here
# also keeps a long path's time linear: no start stands inside a run of the name's characters (TD-2428)
REFERENCE = re.compile(r"(?<![\w.#!/-])" + _FORM, re.ASCII)
_CHAINED = re.compile(_FORM, re.ASCII)  # tried only at the character after such a `/`
# the number form alone, the entry's groups kept and never matched: what stands where an id-shaped word is no id
_NUMBER = re.compile(rf"(?:(?!){_ENTRY}|{_NUMBER_FORM}){_END}", re.ASCII)
_URL = re.compile(r"https?://\S+")  # a bare URL: no reference inside it, its trailing stop or bracket left out
_URL_TRAIL = ".,;:!?)]"


class Forge(NamedTuple):
    name: str
    origin_path: str | None  # lowercased; None for an unreadable remote
    forge: str  # `reports.forge_of`'s first word
    web: str  # the repo's web page, "" for none


class Shape(NamedTuple):
    """How one kind of code host addresses what a number names: the mark that names a pull request there, the address
    of one and of an issue, and the hover's words for each. Another host is a row added (TD-3785)."""

    pull_mark: str
    pull: str
    issue: str
    pull_words: str
    issue_words: str


SHAPES = {
    # GitHub numbers issues and pull requests as one series and sends `/pull/<n>` on to the issue
    "github": Shape("#", "{web}/pull/{n}", "{web}/issues/{n}", "pull request or issue", "pull request or issue"),
    "gitlab": Shape("!", "{web}/-/merge_requests/{n}", "{web}/-/issues/{n}", "merge request", "issue"),
}

_forges: tuple[Forge, ...] = ()
_named: dict[str, dict[str, list[str]]] = {}  # `entryid.named_repos` as the caches were made against


def set_forges(rows: Iterable[tuple[str, str | None, str, str]]) -> None:
    """The forge table, `(name, origin_path, forge, web)` for each registered repo; the caches of what was read
    against it are cleared only when the rows differ, or a repo's prefixes or entries under them have
    (`entryid.learn`, which the same `repos` reading feeds)."""
    global _forges, _named
    new = tuple(Forge(*r) for r in rows)
    named = entryid.named_repos()
    if new == _forges and named == _named:
        return
    _forges, _named = new, named
    render.cache_clear()
    references.cache_clear()
    _named_refs.cache_clear()


def _resolve(repo: str) -> Forge | None:
    """The one repo `repo` names in the forge table, a bare name by name and an origin path by `pick_repo`'s rule;
    None for none, or two."""
    rows = dict(enumerate(_forges))
    hit = pick_repo(repo, {i: f.origin_path or "" for i, f in rows.items()}, {i: f.name for i, f in rows.items()})
    return None if hit is None else rows[hit]


def pr_ref(repo: str, n: int) -> str:
    """A pull request's number as a ref of `repo`: `<repo>!n` on GitLab, else `<repo>#n`; "" with no repo."""
    if not repo:
        return ""
    f = _resolve(repo)
    shape = SHAPES.get(f.forge) if f else None
    return f"{f.name if f else repo}{shape.pull_mark if shape else '#'}{n}"


class _Ref(NamedTuple):
    start: int
    end: int
    ref: str  # written qualified: `shiftlead#TD-2073`, `shiftlead#5003`, `shiftlead!12`
    href: str
    title: str


def _is_entry(m: re.Match[str], repo: str) -> bool:
    """Whether an entry-shaped match in a text of `repo` has a prefix of the repo it is read by (`entryid.linked`)."""
    named = m.group("erepo")
    if not named:
        return entryid.linked(m.group("pre"), repo, qualified=False)
    f = _resolve(named)
    return entryid.linked(m.group("pre"), f.name if f else named, qualified=True)


def _matches(run: str, repo: str | None = "") -> list[re.Match[str]]:
    """The pattern's matches in one plain run of a text of `repo` ("" for none), the edges code holds applied: none
    inside a bare URL, and one after a `/` only where a reference ends just before it. A bare word shaped like an id
    with no prefix of the repo is no match, so nothing chains from it, and a number that starts there is still read
    (`web-2/group#4`). With `repo` None, every shape the pattern reads, id or not (`_forms`)."""
    if "#" not in run and "!" not in run and "-" not in run:
        return []
    urls = [(u.start(), u.start() + len(u.group(0).rstrip(_URL_TRAIL))) for u in _URL.finditer(run)]
    out: list[re.Match[str]] = []
    for first in REFERENCE.finditer(run):
        m: re.Match[str] | None = first
        if any(a <= first.start() < b for a, b in urls):
            continue
        while m:
            chains = True
            if repo is not None and m.group("n") is not None and not _is_entry(m, repo):
                if m.group("erepo"):
                    chains = False  # it names its repo: kept, for a find to read as written (`_named_refs`)
                elif (m := _NUMBER.match(run, m.start())) is None:
                    break
            out.append(m)
            m = _CHAINED.match(run, m.end() + 1) if chains and run.startswith("/", m.end()) else None
    return out


def bare_refs(text: str) -> list[tuple[str, str]]:
    """Every reference of `text`'s plain runs written with no repo, as `(form, words before it in its run)`: what
    `ao msg` reads to say one looks to be another repo's (§4.10, TD-3998). `form` is `TD-n` spelled, or `#n`/`!n`."""
    out: list[tuple[str, str]] = []
    for _at, run in _plain_runs((text or "").replace("\r\n", "\n").replace("\r", "\n")):
        for m in _matches(run):  # it names no repo, so a bare id is read for `TD` alone
            if m.group("erepo") or m.group("nrepo"):
                continue
            form = entryid.spell(m.group("n")) if m.group("n") is not None else m.group("mark") + m.group("num")
            out.append((form, run[: m.start()]))
    return out


def _reference(m: re.Match[str], repo: str) -> _Ref | None:
    """What a match links to in a text of `repo` ("" for none), or None where it is characters."""
    if m.group("n") is not None:
        name = repo
        if m.group("erepo"):
            if (f := _resolve(m.group("erepo"))) is None:
                return None
            name = f.name
        if not entryid.linked(m.group("pre"), name, qualified=bool(m.group("erepo"))):
            return None
        # spelled as its repo's ledger has it, whichever of the repo's prefixes was typed
        tid = entryid.as_held(entryid.spell(m.group("n"), m.group("pre")), name)
        ref = f"{name}#{tid}" if name else tid
        href = f"/queue#{quote(name, safe='')}%23{tid}" if name else f"/queue#{tid}"
        shown = ref if name != repo else tid
        return _Ref(m.start(), m.end(), ref, href, f"{shown} on the Queue")
    named = m.group("nrepo") or repo
    f = _resolve(named) if named else None
    shape = SHAPES.get(f.forge) if f else None
    if f is None or shape is None or not f.web:
        return None
    mark, n = m.group("mark"), m.group("num")
    if mark == shape.pull_mark:
        address, words = shape.pull, shape.pull_words
    elif mark == "#":
        address, words = shape.issue, shape.issue_words
    else:
        return None
    title = f"{f.name} {mark}{n} on {urlsplit(f.web).hostname} — {words}"
    return _Ref(m.start(), m.end(), f"{f.name}{mark}{n}", address.format(web=f.web, n=n), title)


def _read_run(run: str, repo: str) -> list[_Ref]:
    """The references of one plain run, the per-run reader `inline` and `references` both call."""
    return [r for m in _matches(run, repo) if (r := _reference(m, repo)) is not None]


# a Repo page named in a text (§4.10 *A Repo page named is a link*, TD-4128): `<repo> Repo page`, `<repo>'s Repo page`,
# `Repo page of <repo>`, or the text's own repo's where no repo is named. A name, or an origin path, may stand in
# straight or curly quotes. A path after *of* or *for* leaves a sentence's stop out
_PAGE_AFTER = r"[A-Za-z0-9][\w-]*(?:\.[\w-]+)*(?:/[\w-]+(?:\.[\w-]+)*)*"
_PAGE = re.compile(
    rf"(?<![\w./#-])(?:(?P<before>{_REPO})(?P<shut>[\"”])?(?:'s|’s)? )?(?P<words>Repo page)"
    rf"(?: (?:of|for) (?P<open>[\"“])?(?P<after>{_PAGE_AFTER}))?(?![\w-])"
)
# all that may stand before *Repo page* where the text names no repo and so means its own: nothing, a sentence's end,
# or one of these words, with an opening bracket or quote between
_PAGE_OWN = re.compile(
    r"(?:\A|[.!?][)\]\"'”’]*\s|(?<![\w./#-])(?:a|that|the|this|its|your)\s)[\s(\[\"'“‘]*\Z", re.IGNORECASE
)
# how many characters on each side of a run are read for the repo a Repo page is named with: a name and its marks,
# with room to spare. Reading all the words around every run took time in the square of a long text
_NEAR = 200


def _page(m: re.Match[str], repo: str) -> tuple[int, int, Forge] | None:
    """The span of one naming of a Repo page that is drawn as a link, and the repo whose page it is. None where it
    names a repo this host does not know (whatever follows *of* or *for* is read as a name), where the words before
    it are none that leave it the text's own repo's, or where the text has no repo of its own."""
    before, after = m.group("before"), m.group("after")
    if after and (f := _resolve(after)):
        return m.start("words"), m.end() if not m.group("open") else m.end("words"), f
    if before and (f := _resolve(before)):
        return m.start() if not m.group("shut") else m.start("words"), m.end("words"), f
    if after or m.string.startswith((" of ", " for "), m.end("words")):
        return None
    at = m.start("words")
    if not _PAGE_OWN.search(m.string[max(0, at - _NEAR) : at]):
        return None
    own = _resolve(repo) if repo else None
    return (m.start("words"), m.end("words"), own) if own else None


def _words(text: str, repo: str, head: str, tail: str) -> str:
    """Text between two references escaped, each Repo page it names drawn as a link. `head` and `tail` are the words
    shown before and after it, markup taken off: a repo named in bold, in code or on the line above still names the
    page, and the link is then on the words *Repo page* alone."""
    line = f"{head}{text}{tail}"
    lo, hi = len(head), len(head) + len(text)
    out, pos = [], lo
    for m in _PAGE.finditer(line):
        if m.start("words") < lo or m.end("words") > hi or (hit := _page(m, repo)) is None:
            continue
        start, end, f = hit
        if start < lo or end > hi:
            start, end = m.span("words")
        out.append(
            f'{escape(line[pos:start])}<a class="reflink" href="/repo/{quote(f.name, safe="")}"'
            f' title="{escape(f.name)}’s Repo page" target="_blank" rel="noopener noreferrer">'
            f"{escape(line[start:end])}</a>"
        )
        pos = end
    out.append(escape(line[pos:hi]))
    return "".join(out)


def _before(head: str, run: str, pos: int) -> str:
    """The `_NEAR` characters shown before `run[pos]`."""
    return (head + run[max(0, pos - _NEAR) : pos])[-_NEAR:]


def _after(run: str, pos: int, tail: str) -> str:
    """The `_NEAR` characters shown from `run[pos]` on."""
    return (run[pos : pos + _NEAR] + tail)[:_NEAR]


def _run(run: str, repo: str | None, links: bool, head: str, tail: str) -> str:
    """A plain run escaped, its references drawn as links where `repo` is a string and `links` is on. `head` and
    `tail` are `_words`'."""
    if repo is None or not links:
        return escape(run)
    out, pos = [], 0
    for r in _read_run(run, repo):
        # a new tab everywhere: the Queue's own script takes a plain press on a `/queue#…` one into the page
        between = _words(run[pos : r.start], repo, _before(head, run, pos), _after(run, r.start, tail))
        out.append(
            f'{between}<a class="reflink" href="{escape(r.href)}" title="{escape(r.title)}"'
            f' target="_blank" rel="noopener noreferrer">{escape(run[r.start : r.end])}</a>'
        )
        pos = r.end
    out.append(_words(run[pos:], repo, _before(head, run, pos), tail[:_NEAR]))
    return "".join(out)


def _runs(content: str, at: int) -> Iterable[tuple[int, str]]:
    """The plain runs of one line's content, as `inline` walks it, each with its offset."""
    pos = 0
    for m in _INLINE.finditer(content):
        yield at + pos, content[pos : m.start()]
        pos = m.end()
        for g in ("strong", "em"):
            if m.group(g) is not None:
                yield from _runs(m.group(g), at + m.start(g))
    yield at + pos, content[pos:]


def _plain_runs(text: str) -> Iterable[tuple[int, str]]:
    """Every plain run of a text (line ends `\n`) as `render` draws it, with its offset: fences skipped, a list
    item's mark left out, each line stripped."""
    at, fenced = 0, False
    for line in text.split("\n"):
        here, at = at, at + len(line) + 1
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        item = _UL.match(line) or _OL.match(line)
        start = item.start(item.lastindex or 0) if item else 0
        content = line[start:].lstrip()
        yield from _runs(content.rstrip(), here + len(line) - len(content))


@functools.lru_cache(maxsize=4096)
def references(text: str, repo: str) -> tuple[tuple[str, str, int, int], ...]:
    """Every reference `render` draws as a link in `text`, a text of `repo` ("" for none), as `(form, ref, start,
    end)`: the characters typed, the ref written qualified, and where it stands in the text (line ends `\n`)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return tuple(
        (run[r.start : r.end], r.ref, at + r.start, at + r.end)
        for at, run in _plain_runs(text)
        for r in _read_run(run, repo)
    )


# what every match of `REFERENCE` holds: a text with none names nothing, and costs no parse and no cache slot
_MAY_NAME = re.compile(rf"[#!]\d|{entryid.LINKED_ID}", re.ASCII)


def named_refs(text: str, repo: str) -> tuple[str, ...]:
    """What a find reads `text` as naming (§4.5 screen 6 *A row's refs*, TD-2429), lower-cased: `references`' refs,
    and, where the forge table knows no such repo, the reference still — as written where it names its repo, else
    with `repo`. A bare number in a text of no repo is named as typed, `#n`, which no qualified word matches."""
    return _named_refs(text, repo) if text and _MAY_NAME.search(text) else ()


# the Queue's find reads every text of its cards and lines in one order on each ask (§4.5 screen 12 *Filters*): a
# cache smaller than one ask's texts keeps none of them, so it holds several times the 5,166 one repo's ledger made
@functools.lru_cache(maxsize=1 << 16)
def _named_refs(text: str, repo: str) -> tuple[str, ...]:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for _, run in _plain_runs(text):
        for m in _matches(run, repo):
            if (r := _reference(m, repo)) is not None:
                out.append(r.ref.lower())
            elif m.group("erepo") or m.group("nrepo"):
                out.append(m.group(0).lower())
            elif m.group("num"):
                out.append(f"{repo}{m.group('mark')}{m.group('num')}".lower())
    return tuple(dict.fromkeys(out))


def _forms(text: str) -> list[str]:
    """What the pattern reads in `text`, resolved or not: what `fold`'s cut may not change."""
    return [m.group(0) for _, run in _plain_runs(text) for m in _matches(run, None)]


def _around(text: str, matches: list[re.Match[str]], head: str, tail: str) -> list[tuple[str, str]]:
    """For each part of `text` in turn (a plain run, a construct of `matches`, a run, and so on) the words shown
    before and after it, `_NEAR` characters of each. Each part is read once, however many there are."""
    cuts = [0, *(at for m in matches for at in m.span()), len(text)]
    shown = [plain(text[a:b]) for a, b in zip(cuts, cuts[1:], strict=False)]
    heads = [head[-_NEAR:]]
    for part in shown[:-1]:
        heads.append((heads[-1] + part)[-_NEAR:])
    tails = [tail[:_NEAR]]
    for part in reversed(shown[1:]):
        tails.append((part + tails[-1])[:_NEAR])
    return list(zip(heads, reversed(tails), strict=True))


def inline(
    text: str, origin: str | None = None, links: bool = True, repo: str | None = None, head: str = "", tail: str = ""
) -> str:
    """One run of text, inline constructs rendered and every other character escaped. Without
    `links` a link is its characters too: text in which nothing may be pressable (TD-071). `repo` is the
    text's own, for its references; None reads none. `head` and `tail` are the words shown around `text`,
    for a Repo page it names."""

    matches = list(_INLINE.finditer(text))
    around = _around(text, matches, head, tail) if repo is not None and "Repo page" in text else None

    def run(i: int, start: int, end: int) -> str:
        return _run(text[start:end], repo, links, *(around[i] if around else ("", "")))

    out: list[str] = []
    pos = 0
    for i, m in enumerate(matches):
        out.append(run(2 * i, pos, m.start()))
        pos = m.end()
        if m.group("code"):
            out.append(f"<code>{escape(m.group('ctext'))}</code>")
        elif m.group("url") is not None:
            got = _link(m.group("ltext"), m.group("url"), origin) if links else None
            out.append(got if got is not None else escape(m.group(0)))
        else:
            tag = "strong" if m.group("strong") is not None else "em"
            inner = inline(m.group(tag), origin, links, repo, *(around[2 * i + 1] if around else ("", "")))
            out.append(f"<{tag}>{inner}</{tag}>")
    out.append(run(2 * len(matches), pos, len(text)))
    return "".join(out)


def _lines(lines: list[str], origin: str | None, links: bool = True, repo: str | None = None) -> str:
    """The lines of one paragraph or list item, a break between two. A repo named on one line names the Repo page
    of the next."""
    rows = [x.strip() for x in lines]
    named = repo is not None and any("Repo page" in x for x in rows)
    shown = [plain(x) for x in rows] if named else []
    heads = [""]
    for part in shown[:-1]:
        heads.append(f"{heads[-1]}{part} "[-_NEAR:])
    tails = [""]
    for part in reversed(shown[1:]):
        tails.append(f" {part}{tails[-1]}"[:_NEAR])
    tails.reverse()
    out = []
    for i, x in enumerate(rows):
        head, tail = (heads[i], tails[i]) if named else ("", "")
        out.append(inline(x, origin, links, repo, head, tail))
    return "<br>".join(out)


def _indent(line: str) -> int:
    wide = line.expandtabs(4)
    return len(wide) - len(wide.lstrip())


def _list(
    items: list[tuple[int, str, list[str]]], start: int, origin: str | None, links: bool, repo: str | None
) -> tuple[str, int]:
    """One list from `items[start]` — `(indent, kind, lines)` each — and the index after it: its
    items at that item's indent and kind; an item indented deeper opens a list inside the item above
    it (§4.5a *Inbox board row: detail block*, TD-312), one shallower or of the other kind at this
    indent ends it."""
    depth, tag = items[start][0], items[start][1]
    parts: list[str] = []
    i = start
    while i < len(items):
        ind, kind, body = items[i]
        if ind < depth or (ind == depth and kind != tag):
            break
        if ind > depth and parts:
            sub, i = _list(items, i, origin, links, repo)
            parts[-1] += sub
            continue
        parts.append(_lines(body, origin, links, repo))
        i += 1
    return f"<{tag}>" + "".join(f"<li>{x}</li>" for x in parts) + f"</{tag}>", i


def _block(lines: list[str], origin: str | None, links: bool = True, repo: str | None = None) -> list[str]:
    """One block between blank lines: runs of list items and runs of paragraph lines, in order. A
    list nests by indent: an item indented deeper than the one above it is a list inside that item."""
    out: list[str] = []
    para: list[str] = []
    items: list[tuple[int, str, list[str]]] = []

    def flush() -> None:
        nonlocal items, para
        i = 0
        while i < len(items):
            html, i = _list(items, i, origin, links, repo)
            out.append(html)
        items = []
        if para:
            out.append(f"<p>{_lines(para, origin, links, repo)}</p>")
            para = []

    for line in lines:
        ul, ol = _UL.match(line), _OL.match(line)
        if ul or ol:
            if para:
                flush()
            items.append((_indent(line), "ul" if ul else "ol", [ul.group(1) if ul else ol.group(2)]))  # type: ignore[union-attr]
        elif items and line[:1] in (" ", "\t") and line.strip():
            items[-1][2].append(line)  # an indented line continues the item above it
        else:
            if items:
                flush()
            para.append(line)
    flush()
    return out


_QUOTE_DEPTH = 4  # a quote inside a quote is read this far, and past it is its characters


@functools.lru_cache(maxsize=4096)
def render(text: str, origin: str | None = None, links: bool = True, repo: str | None = None, depth: int = 0) -> str:
    """The whole text as HTML from the closed subset (§4.10). `origin` is the UI's own
    `scheme://host:port`, so a link back to the page itself is drawn as characters; without `links`
    every link is. `repo` is the text's own repo name, "" for text with none, and None reads no reference.
    Kept per argument tuple (and cleared by `set_forges`), so a text drawn on every Inbox request — a mail
    entry's never changes — is rendered once (TD-747)."""
    out: list[str] = []
    block: list[str] = []
    fence: list[str] | None = None
    quote: list[str] = []

    def unquote() -> None:  # a run of `>` lines: the mark and one space taken off, the rest by the same rules
        if quote:
            out.append(f"<blockquote>{render(chr(10).join(quote), origin, links, repo, depth + 1)}</blockquote>")
            quote.clear()

    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if fence is None and depth < _QUOTE_DEPTH and line.startswith(">"):
            out.extend(_block(block, origin, links, repo))
            block = []
            quote.append(line[2:] if line.startswith("> ") else line[1:])
            continue
        unquote()
        if fence is not None:
            if _FENCE.match(line):
                out.append(f"<pre><code>{escape(chr(10).join(fence))}</code></pre>")
                fence = None
            else:
                fence.append(line)
        elif _FENCE.match(line):
            out.extend(_block(block, origin, links, repo))
            block, fence = [], []
        elif not line.strip():
            out.extend(_block(block, origin, links, repo))
            block = []
        else:
            block.append(line)
    if fence is not None:  # an unclosed fence runs to the end, as a reader expects
        out.append(f"<pre><code>{escape(chr(10).join(fence))}</code></pre>")
    unquote()
    out.extend(_block(block, origin, links, repo))
    return "".join(out)


def fold(text: str) -> tuple[str, str]:
    """design §4.5a *Inbox row: details*: `(lead, rest)` — the first paragraph, up to the first
    blank line (`paragraph_break`), and the rest; for text with no blank line and longer than
    `FOLD_CHARS`, the lead ends at the last sentence end before that, else at `FOLD_CHARS`. `rest`
    is empty when there is nothing to fold, and the row then draws no disclosure."""
    split = paragraph_break(text)
    if split is not None:
        return split
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(t) <= FOLD_CHARS:
        return t, ""
    # searched over the whole text: bounded by `endpos`, `$` would take a `!` at the limit for a stop (`tools!34`)
    ends = [m.end() for m in itertools.takewhile(lambda m: m.end() <= FOLD_CHARS, _SENTENCE_END.finditer(t))]
    cut = ends[-1] if ends else _clear_of_references(t, FOLD_CHARS)
    return t[:cut].rstrip(), t[cut:].strip()


def _clear_of_references(text: str, cut: int) -> int:
    """`cut` moved so that each half reads the references the whole does (§4.10): to a reference's start where it
    falls inside one, else to the word's start where the split would make or unmake one (`TD-12a`, a path)."""
    for at, run in _plain_runs(text):
        for m in _matches(run, None):
            if at + m.start() < cut < at + m.end():
                return at + m.start() or cut
    if _forms(text[:cut].rstrip()) + _forms(text[cut:].strip()) != _forms(text):
        word = max(text.rfind(" ", 0, cut), text.rfind("\n", 0, cut)) + 1
        return word or cut
    return cut


def one_sentence(text: str) -> bool:
    """design §4.10 *An item leads with one sentence* (TD-913, TD-1846): whether the text's first paragraph
    (`paragraph_break`, else the whole text) is one sentence within `FIRST_PARA_WORDS`, read by the vendored
    `ledgerboard.sentence_problems` — the writers' own reading, so a first paragraph the home's check accepts (an
    abbreviation's stop, trailing closers, a statement ending bare, a code span holding a stop) is one sentence on
    the card too."""
    split = paragraph_break(text)
    first = split[0] if split is not None else (text or "")
    return not ledgerboard.sentence_problems(first, question=False, max_words=FIRST_PARA_WORDS)


# §4.5a *Inbox board row: text* (TD-279): how far into a board line its bold head may start — past
# the kind, the date and the session that open every line — and still be read as the line's head
HEAD_WITHIN = 200
_BOLD_HEAD = re.compile(r"\*\*(?=\S)(?P<head>.+?)(?<=\S)\*\*")


def fold_head(text: str) -> tuple[str, str]:
    """design §4.5a *Inbox board row: text* (TD-279): `(lead, rest)` for a board line — one
    paragraph by the board's own format, so `fold`'s first paragraph would be the whole of it. A
    line whose bold head opens within `HEAD_WITHIN` characters leads with everything up to the end
    of that head and the one sentence after it; a line with no such head takes `fold`'s backstop.
    `rest` is empty when the line is no longer than `FOLD_CHARS`, or nothing follows the lead."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(t) <= FOLD_CHARS:
        return t, ""
    h = _BOLD_HEAD.search(t)
    if h is None or h.start() > HEAD_WITHIN:
        return fold(t)
    end = _SENTENCE_END.search(t, h.end())
    cut = end.end() if end else len(t)
    return t[:cut].rstrip(), t[cut:].strip()


def head_split(text: str) -> tuple[str, str, str, str]:
    """design §4.5 screen 12 *An item's shape* (TD-1066): a board line as a card draws it — `(prefix, head,
    leads, after)`: what stands before its first bold run (kind, date, *(session … on <host>)*), the run's
    words, the one sentence after it, and the rest. A line with no bold run opening within `HEAD_WITHIN`
    characters, as `fold_head` reads it, is its own head."""
    t = " ".join((text or "").split())
    h = _BOLD_HEAD.search(t)
    if h is None or h.start() > HEAD_WITHIN:
        return "", t, "", ""
    after = t[h.end() :].strip()
    end = _SENTENCE_END.search(after)
    cut = end.end() if end else len(after)
    return t[: h.start()].rstrip(" —-"), h.group("head"), after[:cut].strip(), after[cut:].strip()


# a bold run ending in a colon after a sentence's end — *… (TD-095). **Cards:** a report …* — is the
# head of a part of a long line, and opens a paragraph under *details*: markdown, not the board's format
_PART_HEAD = re.compile(r"(?<=[.;!?)])\s+(?=\*\*[^*\n]{1,80}?:\*\*)")


def part_heads(text: str) -> str:
    """`text` with each part's bold head (`_PART_HEAD`) opening a paragraph of its own."""
    return _PART_HEAD.sub("\n\n", text)


def plain(text: str) -> str:
    """`text` with its inline markup taken off (§4.5 screen 12 *The Queue's words*, TD-1809): a code span, a link,
    strong and emphasis drawn as their words, and a backtick or asterisk a cut left without its pair dropped, so a
    title cut to its line shows no lone mark."""

    def words(m: re.Match[str]) -> str:
        if m.group("code"):
            return m.group("ctext")
        if m.group("url") is not None:
            return m.group("ltext")
        return plain(m.group("strong") if m.group("strong") is not None else m.group("em"))

    return re.sub(r"[`*]", "", _INLINE.sub(words, str(text or "")))
