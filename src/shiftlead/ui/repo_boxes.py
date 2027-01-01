"""The Repo page's **boxes** (design §4.5 *Responsiveness*, *The Repo page's own time*, *A re-read brings only the
boxes that moved*; TD-4775): the title line, the size line, each column of the board, Waiting on you, Doing and the
Technical debt section around its columns. The templates mark them (`boxmark`, `boxend`); `boxed` writes each one's
digest on it, by the Queue's validator with the clock's words emptied (`part_etag`), and leaves out of a re-read every
box whose digest the page sends back (`have=`), as the Inbox's (`inbox_boxes`)."""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping

from markupsafe import Markup

from .common import part_etag, templates

# a word of this process's own, so no text a page draws can pass for a mark
_WORD = secrets.token_hex(8)
_MARK = re.compile(rf"<!--(/?)box-{_WORD}:?([\w.-]*)-->")
# a box's first tag, up to its closing `>`: its attributes are written last, after the template's own
_TAG = re.compile(r"""(\s*<[a-zA-Z][\w-]*(?:\s+[^\s=>"']+(?:=(?:"[^"]*"|'[^']*'))?)*)(\s*>)""")
_UNSAFE = re.compile(r"[^\w.-]+")


def boxmark(key: str) -> Markup:
    return Markup(f"<!--box-{_WORD}:{_UNSAFE.sub('-', str(key))}-->")


def boxend() -> Markup:
    return Markup(f"<!--/box-{_WORD}-->")


templates.env.globals["boxmark"] = boxmark
templates.env.globals["boxend"] = boxend


class _Box:
    def __init__(self, key: str) -> None:
        self.key = key
        self.kids: list[str | _Box] = []


def _tree(html: str) -> _Box:
    root = _Box("")
    stack = [root]
    at = 0
    for m in _MARK.finditer(html):
        stack[-1].kids.append(html[at : m.start()])
        at = m.end()
        if m[1]:
            stack.pop()
        else:
            box = _Box(m[2])
            stack[-1].kids.append(box)
            stack.append(box)
    stack[-1].kids.append(html[at:])
    return root


def _digest(box: _Box) -> str:
    """A box's own markup, a box inside it standing as its key: a column's move is the column's, while one coming or
    going moves the section around it."""
    own = "".join(k if isinstance(k, str) else f"<!--{k.key}-->" for k in box.kids)
    return part_etag(own.encode())[3:-1]  # the hex alone, without `W/"…"`


def _draw(box: _Box, have: Mapping[str, str]) -> str:
    """The box as sent: left out where the page holds it as it is, the boxes inside it that moved sent on their own."""
    digest = _digest(box)
    if have.get(box.key) == digest:
        return "".join(_draw(k, have) for k in box.kids if isinstance(k, _Box))
    # sent whole, its inner boxes with it, each with its digest
    body = "".join(k if isinstance(k, str) else _draw(k, {}) for k in box.kids)
    return _TAG.sub(lambda m: f'{m[1]} data-box="{box.key}" data-have="{digest}"{m[2]}', body, count=1)


def boxed(html: str, have: Mapping[str, str] | None = None) -> str:
    """`html` with each marked box's digest written on it, and every box `have` holds as it is left out."""
    have = have or {}
    return "".join(k if isinstance(k, str) else _draw(k, have) for k in _tree(html).kids)
