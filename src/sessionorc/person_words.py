"""How something is written for, read from or closed for the person, in the words of the repo spoken of (design
§4.4b *What a session is told follows its repo*, TD-3623). The packaged briefs and a stage's mechanics hold a slot,
`{<name>}`, for each such passage; `person_words.toml` holds each passage's text for a repo that has moved to
`Ledgerboard: 4` and for every other, and a launch fills the slot from the text for its repo. The host agent's own
words to a session, which are passages too, are the functions below, so the table is here and not in `shiftlead`.

`moved` throughout: True, False, or None for a repo nobody can say of, which is told both roads."""

from __future__ import annotations

import tomllib
from pathlib import Path

from sessionorc.models import WRAPUP_PROMPT

# `{name: {"moved": …, "old": …}}`, read once; a name is lower-case letters, `brief.PLACEHOLDER_RE`'s shape
PASSAGES: dict[str, dict[str, str]] = tomllib.loads(
    Path(__file__).with_name("person_words.toml").read_text(encoding="utf-8")
)
SLOTS = tuple("{" + name + "}" for name in PASSAGES)

_MOVED_LEAD = "*In a repo whose ledger declares `Ledgerboard: 4`:*"
_OLD_LEAD = "*In any other repo:*"


def passage(name: str, moved: bool | None) -> str:
    """The passage `name` for a repo (`moved` as above): both roads, the moved repo's first, where it is None."""
    texts = PASSAGES[name]
    if moved is not None:
        return texts["moved" if moved else "old"]
    gap = "\n\n" if "\n" in texts["old"] else " "
    return f"{_MOVED_LEAD} {texts['moved']}{gap}{_OLD_LEAD} {texts['old']}"


def named(text: str) -> list[tuple[str, str]]:
    """`(name, slot)` of each passage `text` holds a slot for."""
    return [(name, slot) for name, slot in zip(PASSAGES, SLOTS, strict=True) if slot in text]


def fill(text: str, moved: bool | None) -> str:
    """`text` with every passage slot filled. A layout slot a passage names (`{gate}`) is left for its filler."""
    for name, slot in named(text):
        text = text.replace(slot, passage(name, moved))
    return text


# -- the host agent's own words (§4.4b: a refusal's words and a prompt it types are passages too) -----------------

# The redirect of a full person inbox (§4.10 *The numbers*), after *<what is full>: the person is away — *
_FULL_OLD = "write the line on user_attention.md with a Due: date, the channel that reaches an absent person"
_FULL_QUESTIONS = (
    "put it on the ledger in your pull request: a question on the entry it is about, `ledger.py ask`, a step on its "
    "entry, `ledger.py step`, and what has no entry, or whose entry already asks something, as one of its own, "
    "`ledger.py new` with its question or `--last-step`, each with a `Due:` where a day matters"
)
_FYI_NOTE = "write it as a note on the board, `board_edit.py add --kind fyi`, with no `Due:`"
_FYI_LOG = "write it as a line in the entry's Log (`ledger.py note`): this repo keeps no board"
_FYI_EITHER = (
    "write it as a note on the board, `board_edit.py add --kind fyi`, with no `Due:`, or in a repo that keeps none, a "
    "line in the entry's Log"
)

_WRAPUP_OLD = "make sure the ledger and user_attention.md reflect any undone steps"
_WRAPUP_MOVED = "make sure the ledger reflects any undone steps, a step of the person's as a step on its entry,"


def full_inbox(moved: bool | None, *, question: bool, board: bool | None = None) -> str:
    """What a session refused by a full person inbox is told to do instead. `board`: whether a moved repo keeps one."""
    if moved is False:
        return _FULL_OLD
    new = _FULL_QUESTIONS if question else {True: _FYI_NOTE, False: _FYI_LOG, None: _FYI_EITHER}[board]
    if moved:
        return new
    return f"in a repo whose ledger declares `Ledgerboard: 4`, {new}; in any other, {_FULL_OLD}"


def wrapup(moved: bool | None) -> str:
    """The wrap-up prompt (`models.WRAPUP_PROMPT`, which is an old repo's) as typed to a session of the repo."""
    if moved is False:
        return WRAPUP_PROMPT
    words = (
        _WRAPUP_MOVED
        if moved
        else (
            f"{_WRAPUP_MOVED} or, in a repo whose ledger declares no `Ledgerboard: 4`, "
            f"{_WRAPUP_OLD.removeprefix('make sure ')},"
        )
    )
    assert _WRAPUP_OLD in WRAPUP_PROMPT
    return WRAPUP_PROMPT.replace(_WRAPUP_OLD, words)
