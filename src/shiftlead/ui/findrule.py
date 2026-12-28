"""One rule for a find word in an id's form, for the Inbox's find and the Queue's (design §4.5 screen 6 *Find* and
screen 12 *Filters*, TD-2429). The browser's copy is `AO.entryIds`, `AO.findWords`, `AO.findHas` and `AO.qFinds` in
`app.js`, held to this one by `tests/test_find_references.py`."""

from __future__ import annotations

import re
from collections.abc import Collection

from sessionorc import entryid

# the punctuation a word loses at its edges, a `#` never, and a `!` not before a digit (`!12`, a merge request)
EDGE = ",.;:!?()[]{}\"'“”‘’<>"
_NUMBER = re.compile(r"(?:[\w.-]+(?:/[\w.-]+)*)?[#!]\d+")
_MESSAGE = re.compile(r"m-[0-9a-f]{12}")


def trim(word: str) -> str:
    word = word.rstrip(EDGE)
    while word and word[0] in EDGE and not (word[0] == "!" and word[1:2].isdigit()):
        word = word[1:]
    return word


def typed_refs(text: str) -> tuple[str, ...]:
    """The entries a typed box names, in any case and under any prefix a known repo has (§4.4 *An id typed as an
    id*), each with its number as the ledger writes it."""
    names = entryid.all_prefixes()
    return entryid.read(entryid.upper(text, names), names)


def find_word(w: str) -> str:
    """A find word as the finds write it: lower-cased, an entry's id with its number as the ledger writes it."""
    names = entryid.all_prefixes()
    refs = typed_refs(w) if entryid.prose_re(names).fullmatch(entryid.upper(w, names)) else ()
    return (refs[0] if refs else w).lower()


def is_message(w: str) -> bool:
    return bool(_MESSAGE.fullmatch(w))


def is_id_word(w: str) -> bool:
    """Whether a lower-cased find word is in an id's form: `TD-n`, `<repo>#TD-n`, `#n`, `<repo>#n`, `!n`, `<repo>!n`
    or a message id."""
    return bool(entryid.is_find_id(w) or _NUMBER.fullmatch(w)) or is_message(w)


def in_text(w: str, text: str) -> bool:
    """An id word in a row's visible text, lower-cased: where no letter, digit or underscore stands just before or just
    after it; a bare `#n` or `!n` after any word; no `-` before a qualified one."""
    if w.startswith(("#", "!")):
        before = ""
    elif "#" in w or "!" in w:
        before = r"(?<![\w-])"
    else:
        before = r"(?<!\w)"
    return re.search(before + entryid.find_source(w) + r"(?!\w)", text) is not None


def in_refs(w: str, refs: Collection[str]) -> bool:
    """An id word among refs, lower-cased and written qualified: whole, a bare one its qualified form too."""
    w = entryid.unpad(w)
    bare = w.startswith(("#", "!")) or ("#" not in w and "!" not in w and not is_message(w))
    tail = w if w.startswith(("#", "!")) else f"#{w}"
    return any(
        (r := entryid.unpad(ref)) == w or (bare and r.endswith(tail)) or entryid.same_word(w, ref) for ref in refs
    )


def in_tokens(w: str, text: str) -> bool:
    """An id word as a whole token of the Queue's find text: a title's token without its edge punctuation, a bare
    `TD-n` also in its qualified form."""
    w = entryid.unpad(w)
    # a token that matches ends with the word's last digits, padded or not: a text without them is not split
    if w[len(w.rstrip("0123456789")) :] not in text:
        return False
    entry = bool(entryid.is_find_id(w)) and "#" not in w
    return any(
        (t := entryid.unpad(trim(x))) == w or (entry and t.endswith(f"#{w}")) or entryid.same_word(w, t)
        for x in text.split()
    )
