"""What every page of the web UI shares (design §4.5): the templates and their globals, the usage chip,
the host and org notes, the team and project views the forms read, the time helpers and the role
icons. Moved out of `shiftlead.ui.app` unchanged (TD-196) and re-exported from it, so a route, a
template or a test reads each name from the app as before.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import math
import os
import re
import secrets
import threading
import time
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime
from datetime import date as date_cls
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from sessionorc import board as board_mod
from sessionorc import build, entryid, hosts, identity, mail, naming, paths, promote, teamstore
from sessionorc import queue as queue_mod
from sessionorc import reading as reading_mod
from sessionorc import unanswered as unanswered_mod
from sessionorc.client import AgentError
from sessionorc.client import call_sync as _call_sync
from sessionorc.instants import instant
from sessionorc.ledger import SQUASH as SQUASH_PR
from sessionorc.models import DEAD, is_ended, tokens_short
from shiftlead import layers, repoconfig, teamrun, teams
from shiftlead import org as orgmod
from shiftlead.cli import stop_time as clistop

from . import help as helpmod
from . import render as rendermod
from . import timing, uiconf
from .icons import role_svg
from .sent import sent

HERE = Path(__file__).parent
log = logging.getLogger("uvicorn.error")  # the logger uvicorn already shows on the console


# this process's word in a page's `data-asked`: its instants are by this process's own monotonic clock (TD-4774)
_PROCESS_WORD = secrets.token_hex(4)


def asked_now() -> str:
    """A page's `data-asked`: the instant its request began, with this process's word (§4.5 *The Repo page's own
    time*)."""
    return f"{_PROCESS_WORD}:{time.monotonic()}"


def asked_at(raw: str) -> float | None:
    """The instant a stream gives back, None where it is another process's or does not parse."""
    word, _, at = raw.partition(":")
    if word != _PROCESS_WORD:
        return None
    try:
        got = float(at)
    except ValueError:
        return None
    return got if math.isfinite(got) else None


def _who_ctx(request: Request) -> dict[str, Any]:
    """Every page's `who_note` (design §4.8a *The UI must not run under a pane*, TD-2456) and `asked` (TD-4774), as
    the app's middleware left them on the request."""
    return {"who_note": getattr(request.state, "who_note", ""), "asked": getattr(request.state, "asked", "")}


class _Templates(Jinja2Templates):
    """The pages' templates, each page's render timed as its `render` step (§4.5 *Page loads*, TD-881)."""

    def TemplateResponse(self, *a: Any, **k: Any) -> Any:  # noqa: N802 — Starlette's name
        with timing.step("render"):
            return super().TemplateResponse(*a, **k)


# the elements the page's clock writes (`app.js`'s `CLOCKED`, which a test holds this to): each holds only its word,
# which moves while the reading it stands in does not
CLOCK_WORDS = (
    ("age", "data-since"),
    ("timeleft", "data-deadline"),
    ("countdown", "data-deadline"),
    ("endsin", "data-deadline"),
    ("localtime", "data-at"),
    ("dage", "data-doing-at"),
)
# a clock word's tag is found from the attribute's name outward, not by trying every tag for one (TD-4830)
_CLOCK_ATTRS = "|".join(sorted({a.removeprefix("data-") for _, a in CLOCK_WORDS}))
_CLOCK_ATTR = re.compile(rf"data-(?:{_CLOCK_ATTRS})")
_CLOCK_TAG = re.compile(r"<[a-z]+\s[^<>]*>")
# …and any element with a `data-doing-at`, whatever its class: the page writes its age too (`showDoingAges`)
_DOING_AT = r'(?<![\w-])data-doing-at="'


def _clocked(tag: str) -> bool:
    """Whether the page's clock writes the text of the element `tag` opens."""
    if re.search(_DOING_AT, tag):
        return True
    found = re.search(r'(?<![\w-])class="([^"]*)"', tag)
    classes = found[1].split() if found else []
    return any(c in classes and re.search(rf"\s{a}(?=[=\s/>])", tag) for c, a in CLOCK_WORDS)


def part_etag(html: bytes) -> str:
    """A part's validator (§4.5 *Responsiveness* rule 4, TD-3481): a weak `ETag`, the digest of its markup as the
    server wrote it with each clock word's text emptied."""
    text = html.decode()
    kept: list[str] = []
    done = 0  # where the text not yet kept begins
    for m in _CLOCK_ATTR.finditer(text):
        at = m.start()
        start, end = text.rfind("<", done, at), text.find(">", at)
        if at < done or start < 0 or end < 0:
            continue
        tag = text[start : end + 1]
        if not _CLOCK_TAG.fullmatch(tag) or not _clocked(tag):
            continue
        after = text.find("<", end + 1)
        after = len(text) if after < 0 else after
        if after > end + 1:
            kept.append(text[done : end + 1])
            done = after
    kept.append(text[done:])
    return f'W/"{hashlib.blake2b("".join(kept).encode(), digest_size=16).hexdigest()}"'


templates = _Templates(directory=str(HERE / "templates"), context_processors=[_who_ctx])
# The role badge's picture (design §4.8 *Role presets*, TD-074): the markup lives in one place and
# the template asks for it by name, so no config file ever carries an SVG.
templates.env.globals["role_svg"] = role_svg
# Whether a record has ended, asked by a template as Python asks it (`{% if s is ended %}`; TD-3425)
templates.env.tests["ended"] = is_ended
templates.env.globals["DEAD"] = DEAD


def repo_menu() -> list[str]:
    """The registered repos' names, sorted, for the ways to a Repo page from every page (§4.5a *top bar: Repos*):
    this host's repos registry, as New session's pick reads it, with a team or none; a checkout's name is its folder's,
    as the `repos` reading names it, and two of one name are one."""
    return sorted({Path(r).name for r in hosts.local_host().repos()}, key=str.casefold)


templates.env.globals["repo_menu"] = repo_menu
# The size of a Focus attachment's piece (§4.4 *Attachment drop*, TD-478), served on the Attach button
# so the page slices by the host agent's own constant.
templates.env.globals["attach_piece"] = paths.ATTACH_PIECE_BYTES

_DICT_NAMES = frozenset(dir(dict))
_jinja_getattr = templates.env.getattr


def _getattr(obj: Any, attribute: str) -> Any:
    """`e.text` on a plain dict, which is what every row is, read as its key at once (TD-747). Jinja tries
    the attribute first and pays a raised `AttributeError` per lookup — about 25,000 of them a render of
    the Inbox at the live size. A name a `dict` itself has (`items`, `get`, …) still goes Jinja's way, so
    what any lookup draws is unchanged."""
    if type(obj) is dict and attribute not in _DICT_NAMES:
        try:
            return obj[attribute]
        except KeyError:
            return templates.env.undefined(obj=obj, name=attribute)
    return _jinja_getattr(obj, attribute)


templates.env.getattr = _getattr


@functools.cache
def static_url(name: str) -> str:
    """The page's link to its own `app.css` / `app.js`, carrying a hash of the file: the server sends
    no `Cache-Control`, so a browser keeps a copy it guesses is fresh for hours, and after a promote
    it drew new markup with the old stylesheet (2026-09-26). The hash moves when the file does; the
    UI restarts on every promote, so it is read once per process."""
    body = helpmod.helps_js() if name == helpmod.HELPS_JS else (HERE / "static" / name).read_bytes()
    digest = hashlib.sha256(body).hexdigest()[:12]
    return f"/static/{name}?v={digest}"


templates.env.globals["static_url"] = static_url


def suggested_answers(e: Any) -> list[str]:
    """The suggested answers a mail row may draw buttons from (design §4.5a **Inbox row: suggested
    answers**, §4.10 *Suggested answers*; TD-070) — **the one place a row's answers are shaped**,
    so no template ever iterates whatever the record happens to hold.

    They are the only thing on this page that a control is built from, and only because they are a
    **structured field of the envelope** and not parsed out of what a session wrote (TD-071 item
    8). What the agent stores is always a short list of clean strings, so this is about a record
    that is somehow otherwise — a hand-edited store, a host agent older or newer than this UI: a
    non-list, or an item that is not a string or is blank, is dropped and the row simply shows no
    buttons. A row never breaks the page over its own envelope.

    Registered as a template global rather than folded into `person_inbox`, so that every path
    that renders a row — the page, the poll, a test rendering the template directly — shapes it
    the same way, and so that an entry's answers reach the markup nowhere else.

    The reading gives labels and a parallel `consequences` (§4.10 *The answers' split*, TD-913); a row
    with no card mode shows each whole, `<label> (default) — <consequence>`, as before the split, the mark
    on an `ask`'s recommended one (a `steer` says its default under the row). A press sends the index, and
    the route reads the label by it (`suggested_answers` of the labels alone)."""
    raw = e.get("answers") if hasattr(e, "get") else None
    if not isinstance(raw, list):
        return []
    leads = e.get("consequences")
    leads = leads if isinstance(leads, list) and len(leads) == len(raw) else [""] * len(raw)
    rec = e.get("recommended") if e.get("kind") == "ask" else None
    return [
        (f"{a} (default)" if i == rec else a) + (f" — {c}" if isinstance(c, str) and c.strip() else "")
        for i, (a, c) in enumerate(zip(raw, leads, strict=True))
        if isinstance(a, str) and a.strip()
    ][: mail.ANSWERS_MAX]


templates.env.globals["suggested_answers"] = suggested_answers


def op_by(mark: Any, rest: Any = "") -> Markup:
    """The attributes a running press's words carry where the person pressed it (§4.4 *A press is an operation*,
    TD-3242): its operation's id and the words a page that did not press it draws, *deciding — by you, on another
    page*; the page that pressed it keeps the words as drawn (`AO.drawOpBy`). `rest`: what follows the words where
    they lead a whole line (a Queue item's press line), the line then given whole, with a capital and a stop. A
    session's press is named in its words already (`queue.applying_words`), and a mark with no operation carries
    nothing."""
    if not isinstance(mark, Mapping) or not mark.get("op") or str(mark.get("actor") or "person") != "person":
        return Markup("")
    other = queue_mod.applying_by(mark, "you, on another page")
    if rest:
        line = str(Markup(other + str(rest)).unescape())
        other = line[:1].upper() + line[1:] + ("" if line.endswith((".", "?", "!")) else ".")
    return Markup(' data-opby="{}" data-opother="{}"').format(str(mark["op"]), other)


templates.env.globals["op_by"] = op_by


def suggested_heads(e: Any) -> list[str]:
    """Beside each of `suggested_answers(e)`, its form's head, '' for a complete answer (§4.5a **<head>…**, TD-1698):
    the reading's `heads`, filtered and clipped in step with the answers, so a row draws **Hold…** for `Hold: <note>`
    and never matches the shape itself. A `heads` that is not a list as long as the answers reads as no forms."""
    raw = e.get("answers") if hasattr(e, "get") else None
    if not isinstance(raw, list):
        return []
    heads = e.get("heads")
    heads = heads if isinstance(heads, list) and len(heads) == len(raw) else [""] * len(raw)
    return [
        h if isinstance(h, str) else "" for a, h in zip(raw, heads, strict=True) if isinstance(a, str) and a.strip()
    ][: mail.ANSWERS_MAX]


templates.env.globals["suggested_heads"] = suggested_heads


def not_answered(e: Any) -> dict[str, str] | None:
    """A taken-up question's one line (design §4.5a *Inbox row: taken up*, §4.9b *Why it did not answer*,
    TD-1431): who did not answer, the read's time, and the home's fixed words for the state — the words from
    `sessionorc.unanswered.words`, the one place they are written, as `ao inbox` prints them. None on an
    entry carrying no `unanswered` stamp. A template global, so the Inbox row, the message page and the
    Queue's mail item, which all draw through the row macro, draw the same line."""
    stamp = e.get("unanswered") if isinstance(e, Mapping) else None
    if not isinstance(stamp, Mapping):
        return None
    return {
        "name": str(stamp.get("name") or stamp.get("by") or ""),
        "at": unanswered_mod.clock(stamp.get("at")),
        "words": unanswered_mod.words(stamp),
    }


templates.env.globals["not_answered"] = not_answered


def routed_around(e: Any) -> str | None:
    """A question moved from a seat that could not answer (design §4.5a *Inbox row: routed around*, TD-1443):
    `sessionorc.mail.routed_line` of its `routed` envelope, a template global as `not_answered` is."""
    return mail.routed_line(e.get("routed")) if isinstance(e, Mapping) else None


templates.env.globals["routed_around"] = routed_around


def closed_words(e: Any, sender: str = "") -> str | None:
    """A closed question's words as its recipient reads them (§4.10 *One place decides open, and one gives a closed
    question's words*, TD-3436): `mail.closed_words`, a template global as above."""
    return mail.closed_words(e, sender=sender) if isinstance(e, Mapping) else None


templates.env.globals["closed_words"] = closed_words


def lifts_hold(e: Any, answer: Any) -> str:
    """The entry an answer button lifts the hold on (design §4.10 *An `ask` that lifts the person's gate*, §4.5a
    *Inbox row: suggested answers*, TD-1833): its `about`'s `TD-n` where `e` is an `ask` that is not orphaned and
    whose `lift` names `answer`'s label (`mail.answer_labels`, whole line or label alike), else ''. Such a button is
    drawn as **Lift the hold** is, its title and its confirm; an orphaned ask's answer lifts nothing."""
    if not isinstance(e, Mapping) or e.get("kind") != "ask" or e.get("orphaned"):
        return ""
    lift = e.get("lift")
    if not isinstance(lift, list) or not lift or not isinstance(answer, str):
        return ""
    if mail.answer_labels([answer])[0] not in lift:
        return ""
    return str(e.get("about") or "").rpartition("#")[2]


templates.env.globals["lifts_hold"] = lifts_hold


GO_SHOWN = 3  # Go now's label names this many held builds, then *and <n> more* (§4.4 *Go now lifts the design*)


def _and(ids: list[str]) -> str:
    return ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}"


def go_now(ref: Any, builds: Any = ()) -> dict[str, Any]:
    """What a lift button draws (design §4.4 *Board write-back*: *Go now lifts the design and its builds*, §4.5a
    *Queue card: Go now*, TD-2027): on a design with a question (`builds`, its `go_builds`, non-empty) **Go now —
    build TD-a, TD-b** (up to `GO_SHOWN` then *and <n> more*), its title *lifts the hold on TD-<design> and its
    builds* and its confirm naming every entry it lifts; else **Lift the hold**, its title and confirm as before.
    `builds` is what the press sends, so a set that grew since the page was drawn is the host agent's 409."""
    ref = str(ref or "")
    ids = [str(b) for b in builds or () if str(b)]
    if not ids:
        return {
            "label": "Lift the hold",
            "title": f"lifts the hold on {ref}",
            "confirm": f"Lift the hold on {ref}? Its decision (paul) is lifted now, and the entry can be picked.",
            "builds": [],
        }
    more = len(ids) - GO_SHOWN
    shown = ", ".join(ids[:GO_SHOWN]) + (f" and {more} more" if more > 0 else "")
    return {
        "label": f"Go now — build {shown}",
        "title": f"lifts the hold on {ref} and its builds",
        "confirm": f"Go now on {ref}? The holds on {_and([ref, *ids])} are lifted now, and their lanes can pick "
        "the builds.",
        "builds": ids,
    }


templates.env.globals["go_now"] = go_now


def text_repos(entries: Collection[Any], fleet: Collection[Any], roots: Mapping[str, str] | None) -> None:
    """Each mail entry's `text_repo` (§4.10 *The text's own repo*, TD-2428): the repo its bare refs are read by,
    `queue.asker_repos`' (`mail_repo`'s order), "" for one it leaves out, never None. The one place the UI stamps it.
    A question passed up with the passer's question also gets `passer_repo`, the repo that question is read by
    (TD-3998): `recommend.repo`, else the passer's record's."""
    entries = list(entries)
    got = queue_mod.asker_repos(entries, fleet, roots)
    for e in entries:
        if isinstance(e, dict):
            e["text_repo"] = got.get(str(e.get("id") or ""), "")
    passed = [e for e in entries if isinstance(e, dict) and passed_question(e)]
    if passed:
        asked = [
            {"id": e.get("id"), "repo": e["recommend"].get("repo"), "from": e["recommend"].get("by")} for e in passed
        ]
        theirs = queue_mod.asker_repos(asked, fleet, roots)
        for e in passed:
            e["passer_repo"] = theirs.get(str(e.get("id") or ""), "")


def _repo_of(repo: Any) -> str | None:
    """A text's repo as a caller passed it: a string reads references; anything else (None, a template's undefined
    field) reads none."""
    return repo if isinstance(repo, str) else None


def shaped(text: Any, origin: Any = None, repo: Any = None) -> dict[str, Markup]:
    """A mail row's text as the row draws it (design §4.5a **Inbox row: details**, §4.10 *How a
    message to a person is written*; TD-138): `lead`, the first paragraph, and `rest`, what goes
    under *details* — empty when there is nothing to fold — each rendered from the closed markdown
    subset by `shiftlead.ui.render`, whose output is escaped text and its own few tags and nothing
    else. `origin` is the page's own, so a link back to it is drawn as characters.

    A template global like `suggested_answers`, so the page, the poll and a test rendering the
    template directly shape a row the same way; the Focus Inbox panel gets the same two halves on
    each entry of its fetch (`api_inbox`)."""
    lead, rest = rendermod.fold(str(text or ""))
    o, r = str(origin) if origin else None, _repo_of(repo)
    return {
        "lead": Markup(rendermod.render(lead, o, repo=r)),
        "rest": Markup(rendermod.render(rest, o, repo=r) if rest else ""),
    }


templates.env.globals["shaped"] = shaped


def drawn_leads(recommended: Collection[int], want: Any, n: int) -> set[int]:
    """Which of an item's `n` answers have their consequence drawn on its card (§4.5 screen 12 *An item's shape*):
    the recommended ones, or every one where none is recommended or the item is a Do item. The card's drawing
    (`ticket.item`) and the find's places (`inbox.row_places`) both read it (TD-3760)."""
    own = {i for i in recommended if 0 <= i < n}
    return own if own and want != "do" else set(range(n))


def passed_question(e: Any) -> str:
    """The passer's own question on a question passed up to the person (§4.9b, §4.5 screen 12 *An item's shape*,
    TD-1845): `recommend.question`, which TD-1846's pass-up stores; "" on any other entry, and on a pass made
    before it, which is drawn as before. `mail.passed_question` on a mapping."""
    return mail.passed_question(e) if isinstance(e, Mapping) else ""


def passed_repo(e: Any) -> str | None:
    """The repo the passer's question of `e` is read by (§4.10 *The text's own repo*, TD-3998): its `passer_repo`,
    as `text_repos` stamps it; its `text_repo` where nothing stamped one."""
    return _repo_of(e.get("passer_repo", e.get("text_repo")))


def _recommends_html(e: Mapping[str, Any]) -> str:
    """*`<passer>` recommends: `<line>`*, labelled and drawn as text (§4.5a *Inbox row: passed up*) — one line per
    pass, the latest first, so a question the techlead passed to the director and the director to the person shows
    both, the director's first (`passes`, TD-661)."""
    rec = e.get("recommend")
    if not isinstance(rec, Mapping) or not rec.get("text"):
        return ""
    passes = [p for p in (e.get("passes") or []) if isinstance(p, Mapping) and isinstance(p.get("recommend"), Mapping)]
    recs = [p["recommend"] for p in reversed(passes) if p["recommend"].get("text")] if len(passes) > 1 else [rec]
    names = e.get("passer_names") if isinstance(e.get("passer_names"), Mapping) else {}
    html = ""
    for one in recs:
        by = Markup.escape(str(one.get("by") or ""))
        name = names.get(str(one.get("by") or "")) or (e.get("passer_name") if one is rec else None)
        who = Markup.escape(str(name or one.get("by") or ""))
        line = Markup.escape(str(one["text"]))
        html += (
            f'<div class="st dflt recommends" title="passed up by {by}: its recommendation, not the asker\'s">'
            f"{who} recommends: {line}</div>"
        )
    return html


def _from_asker_html(
    e: Mapping[str, Any], text: str, origin: str | None, default: Any = None, repo: str | None = None
) -> str:
    """The asker's whole text under a *from `<asker>`* label (§4.5 screen 12 *An item's shape*, TD-1845): a seat's
    words, folded, never the item's sentence; a passed-up `steer`'s inherited default drawn after it as text."""
    who = Markup.escape(str(e.get("from_name") or e.get("from") or "the asker"))
    html = f'<div class="st fromasker">from {who}</div>' + (
        rendermod.render(text, origin, repo=repo) if text.strip() else ""
    )
    if default:
        html += f'<div class="st dflt">its default, unless you say otherwise: {Markup.escape(str(default))}</div>'
    return html


def card_shape(e: Any, origin: Any = None, card: bool = True, repo: Any = None) -> dict[str, Any]:
    """A mail item drawn whole on a Queue card (design §4.5 screen 12 *An item's shape*, §4.10 *An item leads
    with one sentence*; TD-911, TD-1847): `one`, whether it leads with one sentence; if so `sentence` that
    sentence and `context` what is folded under it. Where each part comes from is fixed per kind: an `ask` or
    `steer` leads with its first paragraph and folds its second paragraph on — its consequences are its answers'
    (`mail.read_answers`), and mail filed before them, whose second paragraph held them, folds that paragraph too;
    a question passed up to the person with the passer's `recommend.question` leads with that question's first
    paragraph and folds its context, *`<passer>` recommends*, then the asker's whole text under *from `<asker>`*;
    a question rerouted to the person (§4.9b, `routed`), its text a seat's, draws no sentence (the row draws its
    `subject`) and folds its text under *from `<asker>`*; any other first paragraph that is not one sentence
    draws no sentence and folds the whole text, so the person always reads one line first. `e` is the entry, or
    its text alone; `card` false is the Inbox row's fold (§4.5a *Inbox row: passed up*), where a `steer`'s row
    draws its default on its own line. Each part rendered as `shaped` renders it."""
    if isinstance(e, Mapping):
        t = str(e.get("text") or "")
    else:
        t, e = str(e or ""), {}
    o, repo = str(origin) if origin else None, _repo_of(repo)

    def r(part: str) -> str:
        return rendermod.render(part, o, repo=repo) if part.strip() else ""

    if q := passed_question(e):
        lead, qrest = rendermod.paragraph_break(q) or (q, "")
        default = e.get("default") if card and e.get("kind") == "steer" else None
        # the passer's words by the passer's repo, the asker's under them by the asker's (TD-3998)
        theirs = passed_repo(e) if repo is not None else None

        def p(part: str) -> str:
            return rendermod.render(part, o, repo=theirs) if part.strip() else ""

        ctx = p(qrest) + _recommends_html(e) + _from_asker_html(e, t, o, default, repo)
        return {"one": True, "sentence": Markup(p(lead)), "context": Markup(ctx)}
    if e.get("routed") and not e.get("passed_up"):
        return {"one": False, "sentence": Markup(""), "context": Markup(_from_asker_html(e, t, o, repo=repo))}
    if not rendermod.one_sentence(t):
        return {"one": False, "sentence": Markup(""), "context": Markup(rendermod.render(t, o, repo=repo))}
    lead, rest = rendermod.paragraph_break(t) or (t, "")
    return {"one": True, "sentence": Markup(r(lead)), "context": Markup(r(rest))}


templates.env.globals["card_shape"] = card_shape
templates.env.globals["passed_question"] = passed_question
templates.env.globals["passed_repo"] = passed_repo


def card_whole(mode: Any, e: Any) -> bool:
    """Whether a row is drawn whole on a card (§4.5 screen 12 *An item's shape*, TD-911): its renderer in `card`
    mode and the item a Decide or Do (`queue.want_of`), or an entry the person's own session holds, which keeps its
    answers (`with_you`, TD-1281), or a held entry the person answered, which draws none (`answered`, TD-1316); a
    Read item is one line, and the Inbox draws neither."""
    return mode == "card" and hasattr(e, "get") and e.get("want") in ("decide", "do", "with_you", "answered")


templates.env.globals["card_whole"] = card_whole


def asked_once_words(ids: Any, repo: Any = "") -> str:
    """A *waiting, then yours* item's one status sentence (§4.5 screen 12 *A press is never left stranded*, §4.4 *The
    card's status*, TD-1926): *Asked once TD-n closes*, TD-n the first counted id (`ids`, `<repo>#TD-n` in key order),
    bare in `repo`, the row's own; *Asked once TD-n and k more close* where there are more; '' with none."""
    got = [str(x) for x in ids or () if x] if isinstance(ids, (list, tuple)) else []
    if not got:
        return ""
    first = got[0].removeprefix(f"{repo}#") if repo else got[0]
    more = len(got) - 1
    return f"Asked once {first} and {more} more close" if more else f"Asked once {first} closes"


templates.env.globals["asked_once_words"] = asked_once_words


def card_path(cid: Any) -> str:
    """A card's page (§4.5 screen 12 *The card's page*, *Addresses*): `/card/<card id>`, the id percent-encoded whole
    — a card's id carries a `#`, a loose card's a `:` too — as `notify.queue_path` writes it (TD-1763)."""
    return "/card/" + quote(str(cid or ""), safe="")


templates.env.globals["card_path"] = card_path


def md(text: Any, origin: Any = None, *, inline: bool = False, links: bool = True, repo: Any = None) -> Markup:
    """Text from the closed markdown subset as `shaped` renders it, unsplit — a board row's halves
    and its replies (§4.5a *Inbox board row: text*, TD-279), already cut where they are drawn.
    `links=False` draws every link as its characters: the Session card's **told at start** row (TD-283, TD-993)."""
    t, o = str(text or ""), (str(origin) if origin else None)
    r = _repo_of(repo)
    return Markup(rendermod.inline(t, o, links, repo=r) if inline else rendermod.render(t, o, links, repo=r))


templates.env.globals["md"] = md

# §4.5 screen 12 *The Queue's words* (TD-1801, built by TD-1809): what the Queue and the card's page draw for a
# person — dates in words, bare ids in the card's own repo, no raw markup — formatted where they are drawn, so the
# reading (`ledgerboard`, `sessionorc/queue.py`) and every other page keep their words
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DATED_STATE = re.compile(r"^(waits until|you said not yet, asks again) (\d{4}-\d\d-\d\d)$")


def short_date(d: Any, due: bool = False, today: date_cls | None = None) -> str:
    """An ISO date in words against the host's local today (*The Queue's words: Dates*): *Nov 19*, with its year
    where it is not this year's (*Nov 19 2025*); with `due`, by days from today — *due today*, *due tomorrow*,
    *due in n days* to 13, *due Nov 19* from 14, *due yesterday*, *due n days ago* — and *no due date* for none.
    A date that does not read is "" (the caller keeps what it drew before)."""
    s = d.isoformat() if isinstance(d, date_cls) else str(d or "").strip()
    if not s:
        return "no due date" if due else ""
    if len(s) > 10 and not re.match(r"[T ]\d", s[10:12]):  # a date with words after it is free text, as written
        return ""
    try:
        when = date_cls.fromisoformat(s[:10])
    except ValueError:
        return ""
    now = today or date_cls.today()
    words = f"{_MONTHS[when.month - 1]} {when.day}" + ("" if when.year == now.year else f" {when.year}")
    if not due:
        return words
    n = (when - now).days
    if n == 0:
        return "due today"
    if n == 1:
        return "due tomorrow"
    if 2 <= n <= 13:
        return f"due in {n} days"
    if n == -1:
        return "due yesterday"
    if n <= -2:
        return f"due {-n} days ago"
    return f"due {words}"


def state_words(state: Any, today: date_cls | None = None) -> str:
    """A row's state word as the Queue draws it: *waits until <ISO date>* and a put-off item's *asks again <ISO
    date>* with the date in words, every other state passed through (the reading bakes the date into `row.state`)."""
    s = str(state or "")
    m = _DATED_STATE.match(s)
    got = short_date(m.group(2), today=today) if m else ""
    return f"{m[1]} {got}" if got else s


def bare_id(ref: Any, own: Any) -> str:
    """An id as the card draws it: bare in the card's own repo (`own#TD-n` → `TD-n`), another repo's qualified unless
    its prefix alone says whose it is (`entryid.show`)."""
    return entryid.show(str(ref or ""), own=str(own or ""))


def own_repo(card_id: Any) -> str:
    """The card's own repo, the one its id names: after any `loose:`, before `#`."""
    s = str(card_id or "")
    return (s[len("loose:") :] if s.startswith("loose:") else s).partition("#")[0]


def cap_first(text: Any) -> Markup:
    """A drawn label or kind mark starting with a capital, its other letters as written."""
    s = text if isinstance(text, Markup) else Markup.escape(str(text or ""))
    return Markup(s[:1].upper() + s[1:])


def _clock(iso: Any) -> str:
    """An instant as the host's local clock, *14:00*, with the day once it is not today (*Thu
    14:00*) — `stop_note`'s form, so a time on a card reads the same wherever it is. "" for anything
    unreadable, which costs a line its time and never the page."""
    at = instant(iso)
    if at is None:
        return ""
    at = at.astimezone()
    return ("" if at.date() == datetime.now().astimezone().date() else at.strftime("%a ")) + f"{at:%H:%M}"


def stalled_title(holder: Any) -> str:
    """The title of a *stalled* that opens its holder (§4.5a *Queue card: stalled's hover*, TD-3421), composed here
    alone for the row's word, the header's and the card's status: *idle since 06:29* (*no output since 06:29* for a
    `stalled?` holder) from its `quiet_since`, in the host's clock (`_clock`); *last said: <its doing text>*, left out
    with none; and *open <name>* — joined by a dot. The text is plain: the template escapes it, as any text."""
    if not isinstance(holder, Mapping):
        return ""
    parts = []
    if at := _clock(holder.get("quiet_since")):
        parts.append(f"{'no output' if holder.get('state') == 'stalled?' else 'idle'} since {at}")
    doing = holder.get("doing")
    if isinstance(doing, Mapping) and (text := " ".join(str(doing.get("text") or "").split())):
        parts.append(f"last said: {text}")
    parts.append(f"open {holder.get('name') or holder.get('id') or ''}")
    return " · ".join(parts)


templates.env.globals["stalled_title"] = stalled_title


def disk_title(holder: Any) -> str:
    """The title of a *waiting for disk space* (§4.5a *Queue card: waiting for disk space*, TD-3462): *<host>'s
    temporary disk is full since 22:29*, *was full until 01:05* once the spell has ended, *the session is nudged once
    there is space*, and *open <name>*; the times in the host's clock (`_clock`)."""
    if not isinstance(holder, Mapping):
        return ""
    disk = holder.get("disk") if isinstance(holder.get("disk"), Mapping) else {}
    when = ""
    if until := _clock(disk.get("until")):
        when = f"was full until {until}"
    elif since := _clock(disk.get("since")):
        when = f"is full since {since}"
    parts = [f"{disk.get('host')}'s temporary disk {when}; the session is nudged once there is space"] if when else []
    parts.append(f"open {holder.get('name') or holder.get('id') or ''}")
    return " · ".join(parts)


templates.env.globals["disk_title"] = disk_title
templates.env.globals["DISK_WORD"] = queue_mod.DISK_WORD


templates.env.globals["short_date"] = short_date
templates.env.globals["state_words"] = state_words
templates.env.globals["bare_id"] = bare_id


def shown_id(ref: Any, repo: Any = None) -> str:
    """A ref as the Inbox writes it, its repos mixed (`entryid.shown`): `repo` is the mail's own (`text_repo`), whose
    entry a bare id is."""
    return entryid.shown(str(ref or ""), _repo_of(repo))


templates.env.filters["shown_id"] = shown_id
templates.env.filters["sent"] = sent
templates.env.globals["entry_prefixes"] = entryid.prefix_map  # what `app.js`'s reader of an id takes (`<body>`)
templates.env.globals["only_entry_repo"] = entryid.only_repo
templates.env.globals["own_repo"] = own_repo
templates.env.globals["cap_first"] = cap_first
templates.env.globals["plain"] = rendermod.plain
templates.env.filters["plain"] = rendermod.plain
# design §4.5a Sessions top bar **Inbox** and **Queue** tab (TD-931, built by TD-932): each tab's number says on
# hover what it counts and that the other tab's holds the rest — the two add up to what waits on a person
TOPBAR_TITLES = {
    "inbox": "needs you, drawn in the Inbox: the session states the Sessions page counts too (a pending permission or "
    "question, limited, stalled?, an exited session with unpushed work, an identity alarm), plus open questions "
    "sessions asked you and steering you paused, minus anything snoozed — the Sessions page's needs-you count is the "
    "states alone. What needs you about an entry on a Queue card is the Queue tab's number; the two add up to what "
    "waits on you",
    "queue": "needs you, drawn on the Queue's cards: questions and lines about an entry a card holds, one per item. "
    "The rest is the Inbox tab's number; the two add up to what waits on you. The Queue's Needs you filter "
    "counts cards, so the two can differ",
}
templates.env.globals["topbar_titles"] = TOPBAR_TITLES
# design §4.5a *The help text* (TD-167): a control's `title` is its paragraph's first sentence, and a
# mark's panel the group's paragraphs — every one of them from `help.py`, the one table. The sentence is
# sent once a page, by its key (§4.5 *Page loads*: *Each fixed text once a page*, TD-3298): the control
# carries `data-tip="<key>"`, and `helps.js`' listener sets its `title` on the first hover or focus.


def help_attr(key: str, words: Any = None) -> Markup:
    """A control's help title, by key: ` data-tip="<key>"`, or ` title="<words>"` where this render has
    other words in the sentence's place (*goes to <team>'s techlead seat* for **Have a session do it**)."""
    if words:
        return Markup(' title="{}"').format(words)
    helpmod.BY_KEY[key]  # a key the table does not hold fails the render, as `help_title` did
    return Markup(' data-tip="{}"').format(key)


templates.env.globals["help_attr"] = help_attr
# a help sentence joined to live words is sent whole (**Message…**, **Forget all**, a kept key's **Clear**,
# **» put away**): the only `title`s that carry one, each named by `tests/test_help.py`
templates.env.globals["help_whole"] = helpmod.first_sentence
templates.env.globals["help_text"] = lambda k: helpmod.BY_KEY[k].text  # a panel's whole paragraph
templates.env.globals["help_group"] = lambda g: [helpmod.BY_KEY[k] for k in helpmod.GROUPS[g]]
templates.env.globals["help_names"] = lambda g: ", ".join(helpmod.BY_KEY[k].name for k in helpmod.GROUPS[g])
templates.env.globals["help_screen"] = lambda g: helpmod.GROUP_SCREEN[g]
templates.env.globals["help_where"] = lambda where: Markup(rendermod.inline(where))  # the design's *emphasis*, as text


def page_origin(request: Request) -> str:
    """`scheme://host:port` of the page being served: the one origin a rendered link may not name. Behind
    the listener's checks (§4.5b, TD-647) it is the one the layer put in the scope — `reach.url` on the
    route port, the checked `Host` on the plain one — and the request's own where nothing wraps the app."""
    if origin := (request.scope.get("shiftlead") or {}).get("origin"):
        return str(origin).rstrip("/")
    return str(request.base_url).rstrip("/")


# Why a profile's last usage poll gave no reading (design §4.2, §4.5a **usage** chip; TD-087): the
# adapter's `reason` word, put into words for the chip's hover. The page keys on the word and
# never on text; a word this table does not know is printed as itself rather than dropped.
USAGE_WHY = {
    "rate_limited": "rate-limited by the usage endpoint",
    "no_credentials": "no credentials for this profile",
    "no_profile": "no such profile",
    "error": "the usage endpoint could not be read",
}
NEAR_CAP = 80  # "at or near a cap" (§4.5a): never collapsed into +n; `app.js` keeps the same number

# How old a reading may be before the chip says so (design §4.5a **usage** chip, *The age*; TD-230,
# TD-233 slice 1), in seconds; `app.js` keeps the same three numbers. Past `USAGE_AGED` the age is
# printed after the number, past `USAGE_FRESH` the chip is dimmed, and past `USAGE_UNKNOWN` the
# number is no longer offered as the account's: *week unknown since 22:21 (was 88%)*.
USAGE_AGED = 5 * 60
USAGE_FRESH = 15 * 60
USAGE_UNKNOWN = 3 * 3600
# Where a reading came from (§4.4 *Usage*), for the hover: a reading with no `source` was asked.
USAGE_SOURCE = {"asked": "asked of the endpoint", "reported": "reported by a session"}


def usage_age(secs: float) -> str:
    """A reading's age in the chip's short shape — *7m*, *6h*, *2d* — as `ao gate` prints it."""
    secs = max(0, int(secs))
    if secs < 3600:
        return f"{secs // 60}m"
    return f"{secs // 3600}h" if secs < 86400 else f"{secs // 86400}d"


def usage_clock(dt: datetime, now: datetime) -> str:
    """When a reading was taken, in local time: *22:21*, with the day in front once it is a day old."""
    try:
        local = dt.astimezone()
    except (OverflowError, ValueError, OSError):  # year 1 or 9999 off a hand-repaired file: UTC, never a raise
        local = dt
    return local.strftime("%a %H:%M") if (now - dt).total_seconds() >= 86400 else local.strftime("%H:%M")


def usage_read(u: Any, now: datetime) -> dict[str, Any] | None:
    """A reading's age as the chip, its hover and the Settings card say it (§4.5a *The age*, TD-233
    slice 1): `{secs, age, clock, source}`, or None when `fetched` is not a time — an agent before
    TD-087, or a test's placeholder — which is drawn as before, with no age."""
    at = instant(u.get("fetched")) if isinstance(u, dict) else None
    if at is None:
        return None
    secs = max(0.0, (now - at).total_seconds())
    source = str(u.get("source") or "asked")
    return {"secs": secs, "age": usage_age(secs), "clock": usage_clock(at, now),
            "source": USAGE_SOURCE.get(source, source)}  # fmt: skip


def _usage_line(w: dict[str, Any], lines: Any) -> dict[str, Any] | None:
    """This window's row of the gate's reading (§6 *Usage gate*, TD-100): `{line, reserve, next}`
    where the profile has a reserve for the window and it makes a line, else None."""
    for row in lines if isinstance(lines, list) else []:
        if isinstance(row, dict) and row.get("label") == w.get("label"):
            ln = row.get("line")
            return row if isinstance(ln, int | float) and not isinstance(ln, bool) else None
    return None


def _projected(row: dict[str, Any] | None) -> float | None:
    """The projection the gate reads for this window (§6 *A reading the gate can no longer trust*,
    TD-233): the row's `pct` when `usage.project` marked it `projected`, else None."""
    if row is None or not isinstance(row.get("projected"), dict):
        return None
    pct = row.get("pct")
    return pct if isinstance(pct, int | float) and not isinstance(pct, bool) else None


def _usage_hover(w: dict[str, Any], row: dict[str, Any] | None) -> str:
    """One window on the chip's hover: its number, and where it has a line the line, the reserve,
    the days left a per-day reserve counts and when the line next moves (§4.5a **usage**); the
    gate's projection after the number when it is projecting."""
    if row is None:
        return f"{w.get('label')} {w['pct']:g}% (resets {w.get('resets') or '?'})"
    pr = _projected(row)
    now = f"{w['pct']:g}%" + (f", projected {pr:g}%" if pr is not None else "")
    return f"{w.get('label')} {now} / line {row['line']:g}% ({_reserve_why(row)}; resets {w.get('resets') or '?'})"


def _reserve_why(row: dict[str, Any]) -> str:
    """A line's reserve, the days left a per-day reserve counts, and when the line next moves —
    the account's lowest line and each profile's own alike (§4.5a **usage**, TD-100, TD-122)."""
    r, ln = row.get("reserve"), row["line"]
    if isinstance(r, dict) and isinstance(r.get("per_day"), int) and r["per_day"] > 0:
        why = f"reserve {r['per_day']}% a day"
        if ln > 0:
            why += f", {int((100 - ln) // r['per_day'])} days left"
    else:
        why = "reserve ?" if r is None else f"reserve {r}%"
    return f"{why}; line moves {row.get('next') or '?'}"


def _amount_says(a: Any) -> str:
    """A metered profile's amount for a window as the chip writes it — *$5*, *2M tok* — or "" for
    what is not one."""
    v = a.get("value") if isinstance(a, dict) else None
    if not isinstance(v, int | float) or isinstance(v, bool) or not math.isfinite(v):
        return ""
    return _money(a["value"]) if a.get("unit") == "$" else f"{tokens_short(int(a['value']))} tok"


def _usage_profiles(u: dict[str, Any]) -> str:
    """The profiles sharing an account, for its chip's hover (§4.5a **usage**, TD-122): each with the live
    sessions running under it. The reserve, its line and an amount are the account's (§6 *A reserve is the
    account's*, TD-1610), so the window rows above carry them, never a profile's line."""
    parts = []
    for p in u.get("profiles") or []:
        if not isinstance(p, dict):
            continue
        names = [str(x) for x in p.get("sessions") or []]
        parts.append(str(p.get("name")) + (f": {', '.join(names)}" if names else ""))
    # one profile per line under its heading: a hover that lists is a list (TD-270)
    return "profiles on this account:\n" + "\n".join(parts) if parts else ""


def usage_accounts(usage: Any, sessions: Any = None) -> dict[str, Any]:
    """The host agent's per-profile readings as **one per account** (design §4.2a, §4.5a **usage**,
    TD-122), keyed by the chip's name — `<tool> · <account>`, *Claude · paul* — which is what the
    person knows the quota by; never a profile's name, which said nothing (TD-071 item 8). Every
    profile of an account carries the same reading, so the first one's stands for it, and the same
    reserve (§6 *A reserve is the account's*, TD-1610), so the chip's `lines` are the account's one
    line per window — the first profile's that carries them; `profiles` lists each with the live sessions
    running under it, for the hover. A reading from an agent before TD-122 names no account and stays
    its profile's own chip."""
    live: dict[str, list[str]] = {}
    for s in sessions or []:
        if isinstance(s, dict) and not is_ended(s):
            live.setdefault(str(s.get("profile") or ""), []).append(str(s.get("name") or s.get("id")))
    out: dict[str, Any] = {}
    for prof, u in (usage or {}).items():
        if not isinstance(u, dict):
            continue
        name = f"{u['tool']} · {u['account']}" if u.get("tool") and u.get("account") else prof
        acc = out.get(name)
        if acc is None:
            acc = out[name] = {**{k: v for k, v in u.items() if k != "lines"}, "lines": [], "profiles": []}
        else:
            # a metered account's spend is one sum: the chip reads each window at its highest `pct` among
            # the copies, the freshest count of one spend over the account's one amount (§4.5a **usage**)
            theirs = {w.get("label"): w for w in u.get("windows") or [] if isinstance(w, dict) and w.get("spent")}
            acc["windows"] = [
                theirs[w.get("label")]
                if isinstance(w, dict)
                and isinstance((theirs.get(w.get("label")) or {}).get("pct"), int)
                and (not isinstance(w.get("pct"), int) or theirs[w.get("label")]["pct"] > w["pct"])
                else w
                for w in acc.get("windows") or []
            ]
        acc["profiles"].append({"name": prof, "sessions": live.get(prof, [])})
        lines = [
            r
            for r in u.get("lines") or []
            if isinstance(r, dict) and isinstance(r.get("line"), int | float) and not isinstance(r.get("line"), bool)
        ]
        if lines and not acc["lines"]:
            acc["lines"] = lines  # the account's one line per window (TD-1610)
    return out


def _money(v: Any) -> str:
    return f"${float(v):,.2f}".removesuffix(".00")


def _pace_says(w: dict[str, Any], now: datetime) -> str:
    """A metered window's turns and pace on the hover (§4.5a **usage**, TD-151): *· 412 turns ·
    $0.40/h · at this pace $5 by 12:30* — the clock time only where the pace reaches the amount before
    the reset, its weekday in front when it is not today. Nothing for what is not one."""
    out = ""
    turns = w.get("turns")
    if isinstance(turns, int) and not isinstance(turns, bool):
        out += f" · {turns:,} turn{'' if turns == 1 else 's'}"
    p = w.get("pace")
    v = p.get("per_hour") if isinstance(p, dict) else None
    if (
        not isinstance(v, int | float)
        or isinstance(v, bool)
        or not math.isfinite(v)
        or p.get("unit") not in ("$", "tok")
    ):
        return out
    out += f" · {_money(v) if p['unit'] == '$' else f'{tokens_short(int(v))} tok'}/h"
    at, amount = instant(p.get("at")), _amount_says(w.get("amount"))
    if at is not None and amount:
        local, today = at.astimezone(), now.astimezone().date()
        out += f" · at this pace {amount} by {local.strftime('%H:%M' if local.date() == today else '%a %H:%M')}"
    return out


def _metered_chip(  # noqa: C901 — TD-3721
    prof: str, u: dict[str, Any], windows: list[dict[str, Any]], now: datetime | None = None
) -> dict[str, Any]:
    """A **metered** account's chip (§4.5a **usage**, §4.2a; TD-151 slice 5): *Claude · key · day
    $3.20 / $5* — the account's spend over the window's amount — or *day 1.2M tok* with no amount;
    its worst window the one nearest its amount, red at it, amber from eight tenths; tokens by kind,
    the window's turns and its pace on hover; *spend unknown* beside it when the adapter could not
    read. Never *stale*: the reading is a sum. `AO.usageChip` is the same rule."""
    now = now or datetime.now(UTC)

    def spend(w: dict[str, Any]) -> str:
        s, a = w["spent"], w.get("amount") if isinstance(w.get("amount"), dict) else {}
        if a.get("unit") == "tok" or not isinstance(s.get("cost"), int | float):
            return f"{tokens_short(int(s.get('total') or 0))} tok"
        return _money(s["cost"])

    def amount(w: dict[str, Any]) -> str:
        return _amount_says(w.get("amount"))

    def pct(w: dict[str, Any]) -> int | None:
        p = w.get("pct")
        return p if isinstance(p, int) and not isinstance(p, bool) else None

    worst = windows[0]
    for w in windows:
        if pct(w) is not None and (pct(worst) is None or pct(w) > pct(worst)):
            worst = w
    n = pct(worst) or 0
    text = f"{prof} · {worst.get('label')} {spend(worst)}"
    if amount(worst):
        text += f" / {amount(worst)}"
    parts = []
    for w in windows:
        t = w["spent"].get("tokens") if isinstance(w["spent"].get("tokens"), dict) else {}
        kinds = ", ".join(f"{tokens_short(int(t.get(k) or 0))} {word}" for k, word in METERED_KINDS)
        part = f"{w.get('label')} {spend(w)}"
        if amount(w):
            part += f" / {amount(w)} ({pct(w) if pct(w) is not None else '?'}%)"
        part += _pace_says(w, now)
        parts.append(f"{part} — {kinds} (resets {w.get('resets') or '?'})")
    title = "\n".join(parts)  # one window per line (TD-270)
    reason = str(u.get("reason") or "ok")
    if reason != "ok":
        text += " · spend unknown"
        title = f"spend unknown: {USAGE_WHY.get(reason, reason)}\n{title}"
    if sharing := _usage_profiles(u):
        title += f"\n\n{sharing}"
    near = n >= NEAR_CAP
    cls = "cap" if n >= 100 else "near" if near else ""
    num, line = spend(worst), amount(worst)
    return {"text": text, "title": title, "pct": n, "cls": cls, "near": near, "num": num,
            "short": f"{num} / {line}" if line else num,
            "gap": 100 - n if line and pct(worst) is not None else None}  # fmt: skip


METERED_KINDS = (("input", "in"), ("output", "out"), ("cache_read", "cache read"), ("cache_write", "cache write"))


NO_NUMBER = {"num": "usage ?", "short": "usage ?", "gap": None}  # a phone's chip with no number to offer


def usage_chip(prof: str, u: Any, now: datetime | None = None) -> dict[str, Any] | None:  # noqa: C901 — TD-3721
    """One account's top-bar chip (design §4.5a **usage**, TD-073, TD-087, TD-122), or None for no
    chip. `prof` is the chip's name — `<tool> · <account>` from `usage_accounts`, a bare profile
    for an agent that names no account.

    The worst window is printed, every window on hover, red at a cap. **Worst** is the window with
    the smallest gap to its line — the line the profile's reserve makes (§6, TD-100: `u["lines"]`,
    the `gate` reading the page attaches), the tool's 100% where it has none — and a window with a
    line prints it after the number, *grind · week 61% / 70%*. *Near* (never collapsed into +n) is
    within ten points of a line, 80% without one.

    **The age** (§4.5a, TD-230, TD-233 slice 1): past five minutes the reading's age follows the
    number, *Claude · paul · week 88% · 6h*, and past `USAGE_FRESH` the chip is dimmed (`old`; still
    red at a cap); past `USAGE_UNKNOWN`, or once the worst window's reset has passed, the number is
    no longer offered as the account's — *week unknown since 22:21 (was 88%)* — and a window past
    its reset is never the worst while one is not. The age replaced the word *stale* (TD-087), which
    said a reading was old and not how old; the hover still says when it was taken, from where, and
    why the poll since failed. A refusal with no reading ever held is `<profile>: no reading yet`: a
    chip that silently went out is what TD-087 was. **On a phone** one account is drawn (§4.5a, TD-3167):
    `short` is its number and its line, `num` the number alone, and `gap` how far it stands from its
    line (None: no number to offer), by which `AO.nearestAccount` picks it. An `ok` answer with
    no windows is an adapter that reports no quota, which has no chip. `now` is for the tests.

    `app.js`'s `AO.usageChip` is the same rule for a pushed `usage` event; the tests hold the two
    to the same cases."""
    if not isinstance(u, dict):
        return None
    spent = [w for w in (u.get("windows") or []) if isinstance(w, dict) and isinstance(w.get("spent"), dict)]
    if spent:
        return _metered_chip(prof, u, spent, now)
    windows = [
        w
        for w in (u.get("windows") or [])
        if isinstance(w, dict) and isinstance(w.get("pct"), int | float) and not isinstance(w.get("pct"), bool)
    ]
    reason = str(u.get("reason") or "ok")
    refused = reason != "ok"
    if not windows and not refused:
        return None
    why = ""
    if refused:
        why = "the last poll was refused: " + USAGE_WHY.get(reason, reason)
        if isinstance(u.get("retry_after"), int | float):
            why += f", which asked to be left {max(1, math.ceil(u['retry_after'] / 60))} min"
    sharing = _usage_profiles(u)
    if not windows:
        title = f"no usage reading for {prof} yet — {why}"
        if sharing:
            title += f"\n\n{sharing}"
        text = f"{prof}: no reading yet"
        return {"text": text, "title": title, "pct": 0, "cls": "unknown", "near": False, **NO_NUMBER}
    now = now or datetime.now(UTC)
    read = usage_read(u, now)
    # A window past its reset is unknown until it is read again — never zero, never a cap (§4.4)
    gone = {id(w) for w in windows if (r := instant(w.get("resets"))) is not None and r <= now}
    rows = [(w, _usage_line(w, u.get("lines"))) for w in windows]

    def shown(w: dict[str, Any], r: dict[str, Any] | None) -> float:
        """The number the gate reads: the projection while it projects (§6, TD-233), else the reading."""
        pr = _projected(r)
        return w["pct"] if pr is None else pr

    ws = sorted(rows, key=lambda x: (id(x[0]) in gone, (x[1]["line"] if x[1] else 100) - shown(*x), -shown(*x)))
    worst, row = ws[0]
    projected = None if id(worst) in gone else _projected(row)
    parts = []
    for w, r in ws:
        if id(w) in gone:
            parts.append(f"{w.get('label')} unknown since its reset at {usage_clock(instant(w['resets']), now)} "
                         f"(was {w['pct']:g}%)")  # fmt: skip
        else:
            parts.append(_usage_hover(w, r))
    head = [f"read at {read['clock']}, {read['age']} ago, {read['source']}"] if read else []
    # the reading, why it is held, then each window on its own line; a blank line; the profiles (TD-270)
    title = "\n".join([*head, *([why] if why else []), *parts])
    if sharing:
        title += f"\n\n{sharing}"
    # a projection is what the chip shows past USAGE_UNKNOWN too (§4.5a *The age*): the gate reads it
    unknown = id(worst) in gone or (projected is None and read is not None and read["secs"] > USAGE_UNKNOWN)
    if unknown:
        # the number is no longer offered as the account's (§4.5a *The age*); it stays on the hover
        since = instant(worst["resets"]) if id(worst) in gone else instant(u.get("fetched"))
        text = f"{prof} · {worst.get('label')} unknown since {usage_clock(since, now)} (was {worst['pct']:g}%)"
        return {"text": text, "title": title, "pct": 0, "cls": "unknown", "near": False, **NO_NUMBER}
    n = shown(worst, row)
    near = n >= 100 or (n >= row["line"] - 10 if row else n >= NEAR_CAP)
    cls = "cap" if n >= 100 else "near" if near else ""
    text = f"{prof} · {worst.get('label')} {worst['pct']:g}%"  # *Claude · paul · week 24%* (TD-122)
    if row and projected is None:
        text += f" / {row['line']:g}%"  # *grind · week 61% / 70%* (§4.5a, TD-100)
    if read and read["secs"] > USAGE_AGED:
        text += f" · {read['age']}"  # *Claude · paul · week 88% · 6h* (TD-230)
    if row and projected is not None:
        text += f" · projected {projected:g}% / {row['line']:g}%"  # *week 88% · 2h · projected 96% / 95%* (TD-233)
    if read and read["secs"] > USAGE_FRESH:
        cls = f"{cls} old".strip()  # still red at a cap: it is the best evidence there is
    num = f"{n:g}%"
    return {"text": text, "title": title, "pct": n, "cls": cls, "near": near, "num": num,
            "short": f"{num} / {row['line']:g}%" if row else num,
            "gap": (row["line"] if row else 100) - n}  # fmt: skip


def with_lines(usage: Any, gate: Any) -> dict[str, Any]:
    """The host agent's `usage` with each profile's rows of its account's `gate` reading attached as `lines`
    (§6, TD-100, TD-1610), which is what the chip reads its line from — on the page's render and on each
    pushed `usage` event alike. A gate that could not be read (an older agent, no `settings.yml`)
    leaves every chip as it was: a number with no line."""
    profiles: dict[str, Any] | None = None
    if isinstance(gate, dict) and isinstance(gate.get("accounts"), dict):
        # by account (§6 *The readers*, TD-1610): each profile on an account reads the account's rows, one on
        # a mixed account none
        accts = [a for a in gate["accounts"].values() if isinstance(a, dict)]
        profiles = {str(p): a for a in accts if a.get("billing") != "mixed" for p in a.get("profiles") or []}
    out: dict[str, Any] = {}
    for prof, u in (usage or {}).items():
        g = profiles.get(prof) if isinstance(profiles, dict) else None
        out[prof] = {**u, "lines": g.get("windows") or []} if isinstance(u, dict) and isinstance(g, dict) else u
    return out


templates.env.globals["usage_chip"] = usage_chip
templates.env.globals["usage_accounts"] = usage_accounts

# The New session form's `controller` field when nothing is ticked: an empty list means nobody may
# act on the session, which is design §4.8's explicit default. Module-level so the signature keeps
# no mutable default and no call in its arguments.
NO_CONTROLLERS: list[str] = []
NO_GRANTS: list[str] = []

# design §4.5a New session **Grants** checkboxes: "shown with a one-line warning of what the grant
# allows". Keyed by the grant, so a grant added to `GRANTS` without a line here is visible as a
# missing note rather than silently shipping an unexplained checkbox (a test pins it).
UNDESCRIBED_GRANT = "⚠ this grant has no description — see design §4.8"

GRANT_NOTES: dict[str, str] = {
    "control": (
        "lets this session act on other sessions — send to them, wrap them up, kill them — "
        "for the sessions that name it a controller (§4.8)"
    ),
}


def _as_session_id(ident: str, fleet: list[dict[str, Any]], *, must_exist: bool = True) -> str:
    """A session id from what a person typed into the controllers chip: a full id is itself, a name
    is resolved against the fleet (a live holder wins over an exited one, §4.1). Removing takes
    whatever it is given — an entry may name a session that is gone, and that is exactly the entry
    a person most needs to remove."""
    if any(o.get("id") == ident for o in fleet) or not must_exist:
        return ident
    named = [o for o in fleet if o.get("name") == ident]
    live = [o for o in named if not is_ended(o)] or named
    if len(live) == 1:
        return str(live[0]["id"])
    if not live:
        raise HTTPException(400, f"no session {ident!r} — use the id or name from ao status")
    raise HTTPException(400, f"{ident!r} is ambiguous — {', '.join(sorted(str(o['id']) for o in live))}")


def _str_list(body: dict[str, Any], key: str) -> list[str]:
    """A JSON body's list-of-strings field, or a 400. Without the type check `{"add": "ao-x"}`
    would reach `list()` and explode a string into one-character ids, and `[null]` would store the
    literal "None" — both accepted downstream, since the agent only refuses empty strings."""
    v = body.get(key) or []
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v):
        raise HTTPException(400, f"{key} must be a list of session ids")
    return [x.strip() for x in v]


WRAPUP_PROMPT = teams.WRAPUP_PROMPT  # the card's Wrap up and `ao team stop` send the one text (§4.9)


def host_name() -> str:
    return hosts.local_host().name


def attach_command(rec: Mapping[str, Any]) -> str:
    """What **Copy tmux command** copies (design §4.5a *more ▾*): `tmux attach` for this host's session, and
    `ao focus <id@host>` for any other's, since `tmux attach` here finds no such session."""
    address = naming.other_hosts_address(rec, local=host_name())
    return f"ao focus {address}" if address else f"tmux attach -t {rec['id']}"


def rpc(method: str, **params: Any) -> Any:
    """The **blocking** RPC, for `shiftlead.teamrun` only. A team start or stop is a sequence of
    calls with waits in it, so the runner is written blocking and shared with `ao team`; the routes
    run it on a worker thread (`asyncio.to_thread`), where this opens and closes its own connection
    and never touches the event loop. Every other route uses the async `call` inside `create_app`."""
    return _call_sync(method, **params)


def node_org_note() -> str:
    """What a node's page and toasts say about the org (design §4.4a): it lives on the home, and a
    node does not read it from there — decided, not pending (TD-057 step 4b.3)."""
    return (
        f"the org lives on {hosts.home_name()} (home): start and stop teams there — "
        f"{hosts.local_host().name} is a node, and its page shows this host's sessions only"
    )


def node_banner(info: dict[str, Any] | None) -> str:
    """The Sessions page's line on a node (design §4.4a "When a host cannot reach home"): whether its
    link to the home is up, from the `host` RPC, and when it is not, what that means here."""
    if not info or info.get("mode") != "node":
        return ""
    home, link = info.get("home") or "the home", info.get("link") or {}
    if info.get("home_reachable"):
        return f"node of {home}: linked — the org's teams, mail and other hosts are on {home}"
    return (
        f"node of {home}: unreachable since {link.get('since') or '?'} — {link.get('why') or 'no link'} · "
        f"offline: this host's sessions only; mail, reports and home-owned edits wait for the link"
    )


def _down_since(iso: Any, now: datetime | None = None) -> str:
    """A host's `host_link.since` in local time as its banner row says it (design §4.2, TD-2972): `HH:MM`
    today and `MM-DD HH:MM` on another day; "" for none, or one this cannot read."""
    at = instant(iso)
    if at is None:
        return ""
    at, today = at.astimezone(), (now or datetime.now(UTC)).astimezone().date()
    return at.strftime("%H:%M") if at.date() == today else at.strftime("%m-%d %H:%M")


def host_down_rows(vs: Collection[Mapping[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    """The home's Sessions page's banner rows (design §4.2 *`unreachable` is a host's*, TD-2972): one per host
    whose views read `unreachable` over a `host_link` (`cards.view`'s `down_host`), by host name — `rest` the
    words after the host's name: the volatile note, *unreachable since <time>* (no *since* at none), the link's
    why, and how many of its records were live, the count left out at none. `app.js`'s `AO.hostDownRows`
    draws the same from the cards."""
    hosts_: dict[str, dict[str, Any]] = {}
    for v in vs:
        down = v.get("down_host")
        if not down:
            continue
        h = hosts_.setdefault(str(v.get("host") or ""), {"since": down["since"], "why": down["why"], "n": 0})
        h["volatile"] = h.get("volatile") or down["volatile"]
        h["n"] += 1 if down["live"] else 0
    rows = []
    for host in sorted(hosts_):
        h = hosts_[host]
        when = _down_since(h["since"], now)
        rest = (" (a volatile host: asleep?)" if h["volatile"] else "") + " unreachable"
        rest += f" since {when}" if when else ""
        rest += f" — {h['why']}" if h["why"] else ""
        rest += f" · {h['n']} session{'' if h['n'] == 1 else 's'}" if h["n"] else ""
        rows.append({"host": host, "rest": rest, "n": h["n"]})
    return rows


def build_chip(info: dict[str, Any] | None) -> dict[str, str] | None:
    """The top bar's **build** chip on every page (design §4.5a, TD-539): `build.chip` over the
    running host agent's `built_from` from `host`, always drawn. How far main is ahead, the live
    commit's time, the pending commits and *promoting…* / *held* are the home's own `promotes`
    reading when it holds one, with a main, for the repo the build came from (its checkout or the
    tree the home makes for its runs, `promote.built_here`) and read the same
    live commit — so the chip and the Inbox's Promote row agree — and otherwise main is measured
    here, on the UI's side, as `ao status -v` measures it (§4.4). The page's own `build.info()` is
    named where it differs, and each linked node marked stale. None only when the agent did not
    answer. *main +n* is a link to the Inbox's promote row (`link`, `href`) when the home's reading
    names the repo, and under `auto` the hover says when the home will act (TD-581). Runs git: call
    it in a thread."""
    if not info:
        return None
    b = info.get("built_from") if isinstance(info.get("built_from"), dict) else {}
    a, more, repo = None, {}, None
    source, commit = b.get("source"), b.get("commit")
    if isinstance(source, str) and commit:
        for name, r in (info.get("promotes") or {}).items():
            if not isinstance(r, dict) or not r.get("root") or r.get("live") != commit:
                continue
            if not promote.built_here(str(r["root"]), source) or not r.get("main"):
                continue
            # the row's own test (`promote_rows`: main set and live ≠ main), so the two are drawn
            # together; a live main does not descend from has no count, and says so
            if r["main"] == commit:
                a = {"ref": build.REF, "ahead": 0}
            elif isinstance(r.get("ahead"), int) and r["ahead"] > 0:
                a = {"ref": build.REF, "ahead": r["ahead"]}
            else:
                a = {"ref": build.REF, "why": f"main is at {str(r['main'])[:12]}, which it cannot count back to"}
            more = {k: r.get(k) for k in ("live_at", "pending", "pending_more", "inflight", "held")}
            if words := promote.acts_words(r.get("acts")):
                more["acts"] = f"auto on · {words}"
            repo = name
            break
    links = info.get("links") if isinstance(info.get("links"), dict) else {}
    more["nodes"] = [
        (n, s.get("build")) for n, s in links.items() if isinstance(s, dict) and s.get("up") and s.get("stale")
    ]
    more["page"] = build.info()
    chip = build.chip(b, str(info.get("started_at") or ""), a, **more)
    elsewhere = ((info.get("promotes") or {}).get(repo) or {}).get("elsewhere")  # no row to link to (§4.4c)
    if repo and elsewhere is None and chip.get("cls") == "behind":
        # *main +n* links to the Inbox's promote row, the chip's one pressable part: the press is the row's (TD-581)
        chip["link"], chip["href"] = f"main +{a['ahead']}", f"/inbox#promote-{quote(str(repo))}"
    return chip


# ── what is live: the Repo page's divider and the Queue's mark (§4.5 screens 11, 12; TD-904) ──────────
NOT_LIVE, LIVE = "not yet live", "live"


def promote_reading(promotes: Any, root: Any = None, name: Any = None) -> dict[str, Any] | None:
    """The home's promote reading of one repo (`host`'s `promotes`, §6 *Promote*), found by its checkout
    `root` or else its `name`; None for a repo with no `promote:` block, where merged is as far as it goes."""
    for n, r in (promotes or {}).items() if isinstance(promotes, Mapping) else ():
        if not isinstance(r, Mapping):
            continue
        if root and r.get("root") and Path(str(r["root"])).resolve() == Path(str(root)).resolve():
            return dict(r)
        if not root and name and str(n) == str(name):
            return dict(r)
    return None


def live_unknown(p: Mapping[str, Any]) -> str:
    """Why live cannot be compared with a close, "" when it can: `check` not answering (a last good live
    kept beside its why is not a reading), or no `pending` read in the pass."""
    if p.get("live_why") or not p.get("live"):
        return str(p.get("live_why") or "no live reading yet")
    if not isinstance(p.get("pending"), list):
        return "live and main could not be compared"
    if p.get("pending_more"):  # the reading stops at `build.PENDING_CAP`: an older close cannot be told
        return f"main is over {build.PENDING_CAP} commits past live"
    return ""


def close_state(p: Mapping[str, Any] | None, sha: Any) -> str:
    """A close's promote state (§4.5 screen 11 *Merged*): *not yet live* when its closing commit is in
    `live..main` — the reading's `pending`, read whole — else *live*; "" with no `promote:` block, while live
    is unknown, or for a close whose commit is not known. The close's state, never the code's."""
    if not p or not sha or live_unknown(p):
        return ""
    return NOT_LIVE if any(c.get("sha") == sha for c in p["pending"] if isinstance(c, Mapping)) else LIVE


def live_divider(p: Mapping[str, Any] | None, rows: list[dict[str, Any]], name: str, now: datetime) -> dict[str, Any]:
    """The Merged column's one line (§4.5 screen 11, §4.5a *Repo page, Merged: live divider*): each of `rows`
    (newest first, each with its closing `sha`) gains `live`, its `close_state`, the rows not yet live are put
    first, and the line is `{n, text, held, repo}` — `n` the rows above it, so the index it is drawn before
    (the column's foot when live is older than every row; *not yet live (n)*, no words at 0), `text`
    *live a1b2c3d · #2146 · promoted 15:10 by auto* (no promoter words when `by` is unknown), `at` and `age` the
    promote's, drawn after it, `held`
    *rolled back to <sha>* while the repo holds. `{}` with no `promote:` block; `{unknown: why}` and no line
    while live is unknown."""
    if not p:
        return {}
    if why := live_unknown(p):
        return {"unknown": why}
    for r in rows:
        r["live"] = close_state(p, r.get("sha"))
    rows.sort(key=lambda r: r["live"] != NOT_LIVE)  # stable: newest first within each side
    n = sum(1 for r in rows if r["live"] == NOT_LIVE)
    live = str(p["live"])
    got = p.get("promoted") if isinstance(p.get("promoted"), Mapping) else {}
    words = [f"live {live[:7]}"]
    when = ""  # the promote's instant, its age drawn apart from the words for the page's tick (TD-4775)
    m = SQUASH_PR.search(str(got.get("subject") or ""))
    if m:
        words.append(f"#{m.group(1)}")
    if got.get("by") and (t := instant(got.get("at"))):
        here = t.astimezone()
        clock = here.strftime("%H:%M" if here.date() == now.astimezone().date() else "%m-%d %H:%M")
        words.append(f"promoted {clock} by {got['by']}")
        when = str(got.get("at"))
    held = p.get("held") if isinstance(p.get("held"), Mapping) else None
    return {
        "n": n,
        "text": " · ".join(w for w in words if w),
        "at": when,
        "age": _age(when, now),
        "held": f"rolled back to {str(held.get('sha') or '')[:7]}" if held else "",
        "repo": name,
        "press": p.get("elsewhere") is None,  # no **Promote** where another home promotes it (§4.4c)
    }


def restart_note(info: dict[str, Any] | None, id_info: dict[str, Any] | None) -> str:
    """The Org's line when `hosts.yml` moved under a running host agent (design §5, TD-149 (5)):
    `local.name`, `home:` and `local.identity` are read by the agent once, at its start, and by
    this page on every request, so a hand edit leaves the two disagreeing until a restart. This
    says which of the three the file has moved on — the agent's value from its `host` and
    `identity` answers against the file's — and that the restart applies them. A value the agent
    did not answer is not compared."""
    info, id_info = info or {}, id_info or {}
    local = hosts.local_host()
    pairs = (
        ("name", info.get("host"), local.name),
        ("home", info.get("home"), hosts.home_name()),
        ("identity", id_info.get("mode"), identity.mode_of(local.identity)),
    )
    moved = [f"{k} {ran} → {filed}" for k, ran, filed in pairs if ran and str(ran) != filed]
    if not moved:
        return ""
    return f"hosts.yml changed: {', '.join(moved)} — restart pending: the host agent applies it when it restarts"


def identity_note(info: dict[str, Any] | None) -> str:
    """The Sessions page's teams line on who is calling (design §4.8a: *`ao status -v` and the Sessions page's teams
    line say which mode a host is in, since `observe` is a host that is not yet protected*). It
    says **identity: observe** as loudly as it says **identity: off**, and says nothing at all
    under `enforce`, which is the host that is protected — a note that was always there would stop
    being read."""
    mode = str((info or {}).get("mode") or "")
    if mode not in ("off", "observe"):
        return ""
    if mode == "off":
        return "identity: off — a caller is whatever it says it is here; nothing is classified (design §4.8a)"
    return (
        "identity: observe — a forged caller is recorded and shown, and still served: "
        "this host is not enforcing it yet (design §4.8a)"
    )


def who_note(who: Any) -> str:
    """Every page's banner when this UI's own process is not the person to the host agent (design §4.8a
    *The UI must not run under a pane*, TD-2456), from its `whoami` answer: classified *unknown*, or under a
    session that is not the person's own shell. Empty when it is the person, when there is no channel
    (`identity: off`), and for an answer that carries no `person` (an older host agent)."""
    who = who if isinstance(who, Mapping) else {}
    kind = who.get("channel")
    if kind not in ("session", "unknown") or who.get("person") is not False:
        return ""
    if kind == "session":
        where = f"This web UI is running inside the session {who.get('session') or '?'}"
        refused = (
            "each press counts as that session's, and what it may not do is refused: what only you may do, "
            "starting a session without the control grant, and acting on another one (Send, Stop, Close) "
            "it does not control; so is reading your Inbox"
        )
    else:
        signal = f" ({who['signal']})" if who.get("signal") else ""
        where = f"The host agent cannot tell that this web UI is yours{signal}"
        refused = (
            "every press here that the host agent carries out is refused, and so are some pages, your Inbox among them"
        )
    if who.get("mode") == "enforce":
        then = f"{where}, so {refused}."
    else:
        then = f"{where}. Presses still work while this host only observes; once it enforces, {refused}."
    # the pty is this process's own (`/term`, §4.6): the host agent judges none of its keys
    then += " A terminal here does not go through the host agent: keys typed in it still reach its session."
    return f"{then} Start the UI outside ShiftLead's sessions: as its service, or from your own terminal."


PLACE_TTL = 5.0  # seconds a host's registry, or the reason it could not be read, is kept (the `DEFS_TTL` idiom)
PLACE_WAIT = 2.0  # seconds a page waits for a host's registry before reading it as unknown
_place_cache: dict[str, tuple[float, list[str] | OSError]] = {}
_place_asking: set[str] = set()  # hosts being asked right now: never two calls to one host at once


def repos_of(host: str) -> list[str]:
    """Another host's registered checkouts, for a team `place:` puts there (design §4.9 *Where a
    repo's team lands*): the home's `host_repos`, kept for `PLACE_TTL` — `org_here` is read on every
    use and the answer is a node's registry file. Asked on a thread of its own, since `org_here` is
    called on the event loop as well as off it and the blocking client (`_call_sync`, what `rpc`
    is) opens its own loop; the caller waits `PLACE_WAIT` for it and no longer, so a node that hangs
    holds a page two seconds and not the call's whole timeout — the registry is then *unknown* until
    the call ends, and its answer is kept when it does. A refusal is kept as long as an answer."""
    now = time.monotonic()
    at, kept = _place_cache.get(host, (0.0, None))
    if kept is None or now - at > PLACE_TTL:
        if host not in _place_asking:
            _place_asking.add(host)

            def ask() -> None:
                try:
                    got: list[str] | OSError = teamrun.repos_via(_call_sync)(host)
                except OSError as e:
                    got = e
                _place_cache[host] = (time.monotonic(), got)
                _place_asking.discard(host)

            t = threading.Thread(target=ask, daemon=True)
            t.start()
            t.join(PLACE_WAIT)
        if host in _place_asking:  # still out: unknown for now, and not asked again while it is
            raise OSError(f"{host} has not answered for its registry yet")
        kept = _place_cache[host][1]
    if isinstance(kept, OSError):
        raise kept
    return list(kept)


def org_here() -> tuple[orgmod.Org, list[str]]:
    """The definitions the Sessions page acts on (design §4.9 *The org is an aggregate*, TD-229):
    `~/.shiftlead/org.yml`, plus the `teams:` of every repo in this host's registry, by the one
    function `ao team` reads too. The org file wins a name collision, and a name two repos define
    is refused in both, a note; so is a team whose landing cannot be told. Read on every use and cached
    nowhere (but a placed team's host registry, `repos_of`); a malformed file is a note
    beside the strip, never a 500 — the rest of the page is still the fleet. On a node the org is
    not here (design §4.4a: `org.yml` lives on the home), which is a note too."""
    if hosts.is_node():
        return orgmod.Org(path=orgmod.org_file()), [node_org_note()]
    try:
        org = orgmod.load()
    except ValueError as e:
        return orgmod.Org(path=orgmod.org_file()), [str(e)]
    org, notes = orgmod.with_repos(org, hosts.local_host().repos(), repos_of=repos_of)
    return orgmod.with_home_settings(org), notes  # the flow each team runs now (§4.9c, `teams.<team>.flow`)


def teams_for_form(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The teams for New session's **Team** picker (design §4.5a, §4.9 *A person in the team*,
    TD-173): every definition `org_here` reads — `ao team list`'s set — with the host it runs on,
    its repo's checkout there (the Directory list it narrows to), its member roles (Role is
    filtered to them plus `plain`) and its manager's id when that session is live or a seat on call
    (the Controllers tick, TD-269), its member lines by name and role, and why a member cannot be
    started from the form now — "" when the team is running (§4.9 *A member started from the form*,
    TD-1167; `/api/team_line` fills the form from one line). A definition that cannot be read leaves
    the picker at *none*, as the strip notes it. After the cut-over every switched team is listed too (§4.9d *The
    pages' display readings know a switched team*, TD-2584), on its setting's repo and host (`uiconf.switched_host`,
    which may name a node; a defined team's setting over its file's): one only `settings.yml` holds has no roles,
    member lines or manager here, so its Role is `plain` alone. `logins` is a switched team's list in order, which the
    Login pick opens on (§4.9e *A session the person starts*, TD-3418)."""
    org, _notes = org_here()
    here = host_name()
    said = uiconf.switched_teams()
    out = []
    for t in org.teams.values():
        host = (uiconf.switched_host(t.name) if t.name in said else "") or t.host or here
        dirs = [str(path)] if (path := org.checkout(said.get(t.name) or t.repo, host)) else []
        mid = teams.manager_id(org, t, host, here)
        out.append(
            {
                "name": t.name,
                "host": host,
                "dirs": dirs,
                "roles": sorted({m.role for m in t.members if m.role}),
                "manager": mid if mid and teamrun.can_control(sessions, mid) else "",
                "lines": [{"line": m.name, "role": m.role} for m in t.members if m.role],
                "not_running": teamrun.not_running(t, sessions),
                "logins": uiconf.switched_logins(t.name),
            }
        )
    for name, repo in said.items():
        if name not in org.teams:
            host = uiconf.switched_host(name) or here
            dirs = [str(path)] if (path := org.checkout(repo, host)) else []
            bare = {"roles": [], "manager": "", "lines": [], "not_running": ""}
            out.append({"name": name, "host": host, "dirs": dirs, **bare, "logins": uiconf.switched_logins(name)})
    return out


def form_person(preset: repoconfig.Role, repo: str | None) -> list[dict[str, Any]]:
    """The New session form's `{person}` parts for a role pick (§4.8 *The person's own additions*, TD-1016), as
    `ao new --role` takes them, read at the home: listed under `repo` here, else the agent-cadence source among the
    home's repos. None for a role with no template, none with no agent-cadence to list the layers (*Your own rules*
    then reads `none`), and a failed listing a `ValueError` the form refuses in its words."""
    if preset.template is None and preset.defined is None:
        return []
    try:
        return layers.person(preset.name, repo, layers.roots_of(org_here()[0], host_name()))
    except layers.NoSource:
        return []
    except layers.ListingError as e:
        raise ValueError(str(e)) from None


def team_brief_ids(
    team: str,
    role: str | None = None,
    cfg: repoconfig.RepoConfig | None = None,
    read: repoconfig.Reader | None = None,
) -> dict[str, Any]:
    """What New session's **Team** pick gives a role's brief (design §4.9 *A person in the team*,
    TD-253): `teams.brief_ids` over the org the picker lists — the `{techlead}`, `{manager}` and
    `{context}` slots, and the team's current flow for `role` in `cfg`'s repo (§4.9c, TD-309);
    nothing for a team no definition names."""
    org, _notes = org_here()
    return teams.brief_ids(org, team, host_name(), role, cfg, read=read)


def role_review(preset: Any) -> dict[str, Any] | None:
    """A launch's reader from its role's own `review:`, none without a role; after the cut-over no reader chain is
    read, so none whatever the role says (§4.9e)."""
    return None if preset is None or teamstore.first_shape_off() else preset.review


def team_reader(
    team: str, directory: str, cfg: repoconfig.RepoConfig | None = None, role: str | None = None
) -> dict[str, Any]:
    """The reader a person's session in `team` gets when its role has none (design §4.9 *A person in
    the team*): `{review, line}` — `teams.team_review` over the member roles resolved in
    `directory`'s repo (`cfg`, when it was read on another host: §4.4a *The New session form on
    another host*), and the one line under the picker saying what that is. After the cut-over no team
    definition or reader chain is read, so the session gets no reader (§4.9e)."""
    if teamstore.first_shape_off():
        return {"review": None, "line": teamstore.NO_PR_HELD}
    org, _notes = org_here()
    t = org.teams.get(team)
    if t is None:
        return {"review": None, "line": f"no team {team} is defined"}
    try:
        cfg = cfg or repoconfig.discover(directory or os.getcwd())
    except ValueError as e:
        return {"review": None, "line": f"⚠ {e}"}
    # the first shape's items 2 and 3 (§4.9c *What this replaces*; TD-309): under the team's current flow the flow says
    # who reads, and `flow` tells the caller a role's own `review:` is set aside
    flowed, review = teams.flow_review(org, t, cfg, role)
    if flowed:
        if review is None:
            return {"review": None, "line": f"no reader: the flow {teams.current_flow(t)} holds nothing", "flow": True}
        if "chain" in review:  # more than the techlead on every held path (§4.9c, TD-315)
            return {"review": review, "line": f"held PRs read by {teams.chain_line(review)}", "flow": True}
        here = host_name()
        seat = teams.seat_id(org, t, t.host or here, here) or t.techlead.name
        return {"review": review, "line": f"held PRs read by {seat} on {', '.join(review['held'])}", "flow": True}
    review = teams.team_review(t, teams.team_roles(t, cfg, org.roles))
    if review is None:
        seatless = t.techlead is None
        why = "this team has no techlead seat" if seatless else "its members' roles hold no path"
        return {"review": None, "line": f"no reader: {why}"}
    here = host_name()
    seat = teams.seat_id(org, t, t.host or here, here) or t.techlead.name
    return {"review": review, "line": f"held PRs read by {seat} on {', '.join(review['held'])}"}


def _aged(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """design §4.5a **wound down** note (§4.9a, TD-053 step 6): a team's card says *wound down <t>*
    rather than a bare *stopped* when every session that carried the badge declared it was out of
    work. The instant comes from the records; the age is rendered here, like every other."""
    now = datetime.now(UTC)
    for r in rows:
        r["wound_down_age"] = _age(r.get("wound_down"), now)
        c = r.get("concluded")
        r["concluded_age"] = _age(c.get("at"), now) if isinstance(c, dict) else ""  # TD-099, the same way
    return rows


def teams_view(sessions: list[dict[str, Any]], waiting: teamrun.Waiting | None = None) -> dict[str, Any]:
    """The **Teams** strip's contents (design §4.5a): every definition with its source, repo, project,
    member count and live count — `teamrun.rows`, the very rows `ao team list` prints. `waiting` is
    the `host` reading's (TD-274), without which no member reads as waiting on the person.

    `none` says whether the strip draws its *none defined* line: before the cut-over where no definition is
    read; after it (`cut_over`, §4.9e) where `settings.yml` holds no switched team (`uiconf.switched_teams`),
    the line then naming the team page as the place a team is made (TD-2604). `switched` is their names."""
    org, notes = org_here()
    rows = _aged(teamrun.rows(org, sessions, waiting))
    # on a node the one note is where the org is, not a definition that failed to read
    elsewhere = notes[0] if hosts.is_node() and notes else ""
    off = teamstore.first_shape_off()
    switched = sorted(uiconf.switched_teams()) if off else []
    return {
        "teams": rows,
        "source": str(org.path or ""),
        "notes": [] if elsewhere else notes,
        "elsewhere": elsewhere,
        "cut_over": off,
        "switched": switched,
        "none": not switched if off else not rows,
    }


def vscode_url(directory: str) -> str:
    """The VS Code link for a directory on this host — the default editor button's (design §4.5)."""
    h = hosts.local_host()
    return uiconf.vscode_link(directory, local=h.local, remote=h.vscode_host)


def editor_link(directory: str, reach: str = "") -> dict[str, str] | None:
    """The editor button for a directory on this host, from the person's `open_in:` (design §5 *The
    person's own*, TD-095): `{label, url}`, or None for no button."""
    h = hosts.local_host()
    return uiconf.editor_link(directory, local=h.local, remote=h.vscode_host, reach=reach)


def under_cwd_root(path: str, s: Mapping[str, Any]) -> bool:
    """Whether a resolved `path` of record `s` takes its `cwd_root`'s folder link first (design §4.6 *A path
    in the pane is a link*, the press's first launch; §4.2 *The record's `cwd`*, TD-1988): `cwd_root` holds
    it and is the deeper of `cwd_root` and `dir`'s top level (`git.top`, else `dir`) that does — a worktree
    nested under the main checkout lies under both, and the inner wins, as `checkout_of` takes it. Real
    paths compared as strings: the host wrote `cwd_root` and `git.top` as real paths, `paths` answers one."""
    root = str(s.get("cwd_root") or "")
    if not root or not path:
        return False

    def holds(top: str) -> bool:
        return bool(top) and (path == top or path.startswith(top.rstrip("/") + "/"))

    if not holds(root):
        return False
    top = str((s.get("git") or {}).get("top") or s.get("dir") or "")
    return not holds(top) or len(root) > len(top)


def editor_file(reach: str = "") -> str | None:
    """The editor button's file form for a record on this host, `{path}` unfilled (design §4.6 *A
    path in the pane is a link*, TD-501), or None for no file links."""
    h = hosts.local_host()
    return uiconf.editor_file(local=h.local, remote=h.vscode_host, reach=reach)


def checkout_of(path: str) -> str:
    """The main checkout in this host's repos registry whose real path holds `path`, or "" — the
    folder a file link opens first (design §4.6 *Which folder goes first*, TD-689); of two nested
    checkouts, the inner."""
    real = os.path.realpath(os.path.expanduser(path))
    best, depth = "", -1
    # the registry's checkouts and their real paths, read once per reading (TD-3372): a build links every row
    tops = reading_mod.once(
        ("common.checkout_tops",),
        lambda: [(root, os.path.realpath(os.path.expanduser(root))) for root in hosts.local_host().repos()],
    )
    for root, top in tops:
        if (real == top or real.startswith(top.rstrip("/") + "/")) and len(top) > depth:
            best, depth = root, len(top)
    return best


def editor_file_link(path: str, folder: bool = True, line: int = 1) -> dict[str, Any] | None:
    """A file button's link on this host (design §4.6 *A file button is a file link*, TD-689):
    `{label, url, folder, wait}`, or None for no button. `folder` False is the transcript's one
    launch; else the checkout holding the file is opened first, and a file outside every checkout —
    the home's files under `~/.shiftlead` — is one launch."""
    h = hosts.local_host()
    root = checkout_of(path) if folder and path else ""
    ed = editor_link(root) if root else None
    return uiconf.editor_file_link(
        path, local=h.local, remote=h.vscode_host, folder_url=ed["url"] if ed else None, line=line
    )


def run_log_name(path: str, host: str, there: bool) -> dict[str, Any]:
    """The run log's name on the Session card (design §4.5a *Focus side panel, Session card: run log*, TD-3185):
    `{name, title, link}`. `link` is a file link, one launch since the file lies in no checkout, for a record on this
    host whose file is `there` and an editor with a file form; else None, the name is text and the hover says why."""
    got: dict[str, Any] = {"name": path.rsplit("/", 1)[-1], "title": path, "link": None}
    if host != host_name():
        got["title"] = f"{path} — on {host}: read it there"
    elif not there:
        got["title"] = f"{path} — removed from disk"
    elif link := editor_file_link(path):
        got["link"] = link
        got["title"] = f"{path} — opens the pane's raw output in {link['label']}, control codes and all"
    return got


def ledger_link(path: str) -> dict[str, Any] | None:
    """**Open ledger**'s link (§4.5a, TD-1146): `editor_file_link` on a v1 file; on a v2 directory (§4.4 *Either
    layout*) the editor's folder form, with no line and no folder before it, and `dir` set — the button then
    reads *Open ledger folder*. None where no button is drawn."""
    if not os.path.isdir(path):  # this host's disk: the Repo page's checkout is the registry's, here
        return editor_file_link(path)
    ed = editor_link(path)
    return {**ed, "folder": None, "wait": uiconf.file_link()["wait"], "dir": True} if ed else None


def paths_ctx(e: dict[str, Any]) -> str:
    """The context an Inbox row's paths resolve by, as the row's `data-paths-ctx` (§4.6 *A path in the
    Inbox and the Queue is a link too*, TD-1108): `repo:<root>` for a board line or a ledger row by
    its checkout, `id:<record>` for a mail or thread row from a record the home knows (`from_open`),
    `home` for anything else; "" — no attribute, nothing linked — for a trail, state or history row,
    and on every row where the home has no editor file form."""
    if not editor_file():
        return ""
    row = e.get("row")
    if row in ("board", "ledger"):
        root = str(e.get("root") or "")
        return f"repo:{root}" if root else "home"
    if row:
        return ""
    sid = "" if e.get("handed_row") else str(e.get("from_open") or "")
    return f"id:{sid}" if sid else "home"


templates.env.globals["editor_link"] = editor_link
templates.env.globals["paths_ctx"] = paths_ctx  # every row's `data-paths-ctx` (§4.6, TD-1108)
templates.env.globals["editor_file_link"] = editor_file_link  # every file button (§4.6, §4.5a; TD-689)
templates.env.globals["answer_undo"] = uiconf.answer_undo


def answer_said(how: str = "", e: Any = None, answer: Any = "", index: int | None = None, lift: bool = False) -> str:
    """What becomes of an answer once it is sent (§4.5 screen 12 *After an answer*, **Sent**; TD-3496): the sentence
    each answer's button carries (`data-said`), so the page at the send and the reading after it say the same."""
    if how == "done":
        return "It is closed."
    if str(answer or "").strip() == "Archive the entry":
        return "The home archives it."
    e = e or {}
    if how == "ledger" and e.get("moved"):
        return "A session picks this up next."  # every answer of a moved repo's is a session's move (§4.4b)
    if how == "ledger" and not lift and e.get("why") != "yours" and not (e.get("gate_pair") and index == 0):
        return "It stays waiting."
    return "A session picks this up next."


def read_answer(ans: Mapping[str, Any], e: Mapping[str, Any]) -> tuple[str, str]:
    """The reading's press line for an answer given (§4.5 screen 12 *After an answer*, TD-3496): `(words, said)`,
    chosen by the answer and the road it took, so it reads as the send did. A board answer took the ledger's road
    where the line is the one written for the entry's answer (`ans.road`), else the board's; any other, mail's. The
    words are the control's, as the send drew them, not the fixed text a press stored: **Not clear**, **Done: …**,
    **Back to design: …**. A mail question's typed words are quoted as typed, and **Go with it** by its name."""
    if ans.get("typed"):
        return str(ans["typed"]), answer_said()
    if ans.get("go_with_it"):
        return "Go with it", answer_said()
    given = str(ans.get("given") or "")
    road = str(ans.get("road") or "board") if ans.get("kind") == "board" else ""
    offered = [str(a) for a in e.get("answers") or ()]
    # an offered answer is drawn capitalised, as its button was; words typed for an entry are as typed
    typed = road == "ledger" and given not in offered and given != "done"
    words = given if typed else cap_first(given)
    if given in (board_mod.NOT_CLEAR, board_mod.LEDGER_NOT_CLEAR) and given not in offered:
        words = "Not clear"
    elif road == "ledger" and given not in offered:
        if given == "done":  # **Done**
            return words, answer_said("done")
        if given.startswith("done — "):  # **Done…**
            return f"Done: {given.removeprefix('done — ')}", answer_said("done")
        if given.startswith("back to design — "):  # **Back to design…**
            return f"Back to design: {given.removeprefix('back to design — ')}", answer_said()
    return words, answer_said(road, e, given, offered.index(given) if given in offered else None)


templates.env.globals["answer_said"] = answer_said
templates.env.globals["read_answer"] = read_answer
templates.env.globals["person_terminal"] = uiconf.terminal  # every page hands it to its terminals (goal 12)


# -- view model ------------------------------------------------------------------------------------


def _short_age(iso: Any, now: datetime) -> str:
    """An instant as a short age of one unit (§4.5a *team card: Answer needed / Doing*, **Ages and
    columns**, TD-232): *0m* under a minute and for an instant ahead of the clock (TD-418; *just now*
    until then), then *5m*,
    *1h*, *2d* — the largest whole unit and nothing after it — or "" for anything this cannot read.
    `app.js`'s `fmtShortAge` spells it the same way, so the minute's tick changes nothing it lands on."""
    dt = instant(iso)
    if dt is None:
        return ""
    secs = int((now - dt).total_seconds())
    if secs < 60:
        return "0m"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def _age(iso: str | None, now: datetime) -> str:
    """An instant off a record as *2h 5m*, or "" for anything this cannot read.

    Anything: `view` runs for every session on the grid, so a raise here takes down the page rather
    than the one card — the failure PR #131's review caught for a `run_until` of *half six*. A
    record's timestamps are written by the agent and are well-formed, but a state file that a
    different build, a bug or a hand repair left holding a number or a dict must cost its card a
    line and nothing more, so the shape is checked rather than trusted (review of PR #203)."""
    dt = instant(iso)
    if dt is None:
        return ""
    secs = max(0, int((now - dt).total_seconds()))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h {(secs % 3600) // 60}m"
    return f"{secs // 86400}d"


def folded(e: Any) -> int:
    """A folded `system` note's `folds`, 2 or more, else 0 (§4.5a *Inbox row: `note` and the rest of FYI*, §4.10 *The
    person inbox sheds its own*, rule 2, TD-2640): the row draws *· n times since <first_at's age>* after its age, the
    age `_age`'s and ticking as the row's own does, and `ao inbox` the same words on its head line."""
    n = e.get("folds") if isinstance(e, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 2 else 0


def age_now(iso: Any) -> str:
    """`_age` of an instant against now, for a template."""
    return _age(iso if isinstance(iso, str) else None, datetime.now(UTC))


templates.env.globals["folded"] = folded
templates.env.globals["age_now"] = age_now


def aged(iso: Any, now: datetime) -> dict[str, str]:
    """An age inside a row's sentence (design §4.5 *Responsiveness* rule 4, TD-3364): its instant and its words now,
    one part of the sentence's `parts`, which the template draws as `.age[data-since]`."""
    return {"since": str(iso or ""), "age": _age(iso, now)}


def ends_in(iso: Any, now: datetime, lead: str) -> dict[str, str]:
    """A time left inside a row's sentence, as `aged` is an age: drawn as `.endsin[data-deadline]`, `lead` its words
    before the time, and nothing at all once it is past."""
    return {"until": str(iso or ""), "lead": lead, "left": _left(iso, now)}


def said_text(parts: Iterable[str | Mapping[str, str]]) -> str:
    """A sentence's `parts` as its plain words (`text`, which `ao card` and Find read): the strings, and each instant
    in the words it was built with."""
    out = []
    for p in parts:
        if isinstance(p, str):
            out.append(p)
        elif "until" in p:
            out.append(p["lead"] + p["left"] if p.get("left") else "")
        else:
            out.append(p["age"])
    return "".join(out)


def clauses(*said: str | list[str | dict[str, str]]) -> list[str | dict[str, str]]:
    """A sentence's `parts` from its clauses, the empty ones left out and *·* between the rest."""
    out: list[str | dict[str, str]] = []
    for c in said:
        if c:
            out += [*([" · "] if out else []), *([c] if isinstance(c, str) else c)]
    return out


def stood(word: str, iso: Any, now: datetime) -> list[str | dict[str, str]]:
    """*red 3h 5m*, or the word alone where its instant cannot be read: a clause of a sentence's `parts`."""
    got = aged(iso, now)
    return [f"{word} ", got] if got["age"] else [word]


def _left(iso: str | None, now: datetime) -> str:
    """A deadline off an entry as *3m 05s* or *1h 5m*, "" for a deadline already past or for
    anything this cannot read — `_age`'s rule, pointed the other way (design §4.5 screen 6
    *Layout*, TD-082).

    **Times never draw as a placeholder.** A time left is a duration and needs no time zone, so it
    is rendered here, in exactly the words `fmtLeft` in `app.js` uses, and the script only keeps it
    moving: a screenshot, a slow phone and a script error all show the number rather than `…`, and
    nothing on the row jumps when the first tick lands. Same defensiveness as `_age`: a malformed
    instant costs its row a line, never the page."""
    dt = instant(iso)
    if dt is None:
        return ""
    secs = int((dt - now).total_seconds())
    if secs <= 0:
        return ""
    if secs < 3600:
        return f"{secs // 60}m {secs % 60:02d}s"
    if secs < 86400:
        return f"{secs // 3600}h {(secs % 3600) // 60}m"
    return f"{secs // 86400}d"


def _countdown(iso: str | None, now: datetime) -> str:
    """The permission row's countdown, in `app.js`'s own words (§4.5a **Inbox row: state**)."""
    if not iso:
        return ""
    left = _left(iso, now)
    return f"via hook · {left} left" if left else "via hook · falling through to the terminal"


def start_fields(at: str, unattended: bool) -> dict[str, str]:
    """The New session **At** field (design §6 *Start time*, §4.5a, TD-152): parsed as Until is, in the
    caller's clock, and refused on a session that is not Unattended, as Until is — the agent refuses
    it too, and a past time or an Until not after it, in its own words."""
    text = (at or "").strip()
    if not text:
        return {}
    if not unattended:
        raise HTTPException(
            400, "a start time applies to unattended sessions: pick a role that runs unattended, or clear At"
        )
    try:
        return {"start_at": clistop(text, "At")}
    except AgentError as e:
        raise HTTPException(400, str(e)) from None


def stop_fields(until: str, unattended: bool) -> dict[str, str]:
    """The New session **Until** field (design §6, §4.5a, TD-026). Same rule as `ao new --until`:
    the friendly shapes are parsed here, in the caller's clock, and the agent is handed an instant;
    a stop time on an interactive session is refused rather than stored, because policies leave
    those alone (§4.2) and a stop time nothing acts on is TD-026's own failure inverted."""
    text = (until or "").strip()
    if not text:
        return {}
    if not unattended:
        raise HTTPException(
            400, "a stop time applies to unattended sessions: pick a role that runs unattended, or clear Until"
        )
    try:
        return {"run_until": clistop(text), "wrapup_prompt": teams.WRAPUP_PROMPT}
    except AgentError as e:
        raise HTTPException(400, str(e)) from None


ICON_TTL = 5.0  # seconds a resolved role icon and label are kept, the `DEFS_TTL` idiom (design §4.5a)
# (repo, role) → (read at, (icon name, label)). Module-level, so every open page and every delta
# shares one read: resolving a role is a `.shiftlead.yml` per repo, which must never ride the render path.
_icon_cache: dict[tuple[str, str], tuple[float, tuple[str, str, str]]] = {}


def _look_for(repo: str, role: str, org_roles: Any) -> tuple[str, str, str]:
    """The role's icon and display label in that repo (design §4.8): the repo's own `roles:` over
    the org's over the built-in, resolved by `repoconfig` — the core never keys on a role, and the
    UI is free to (§9 invariant 9). A repo with no file, an unreadable one, a role nothing defines,
    a repo on another host: no icon, and the **default label** — the role's name, raised — never
    nothing (§4.8 *The names*). Third, its `message:` line (§4.8 *A role says when to message it*,
    TD-171) — a built-in's default where the repo cannot be read, "" for a role with none."""
    try:
        cfg = repoconfig.load(repo) if repo else repoconfig.RepoConfig()
        r = repoconfig.resolve_role(cfg, role, org_roles)
        return r.icon or "", r.display, r.message or ""
    except (KeyError, ValueError, OSError):
        return "", repoconfig.default_label(role), str((repoconfig.PRESETS.get(role) or {}).get("message") or "")


async def role_icons(sessions: Collection[dict[str, Any]]) -> dict[tuple[str, str], tuple[str, str, str]]:
    """The (icon, label, message) per (repo, role) the fleet carries, off the loop and cached for `ICON_TTL`
    seconds — a role redefined by hand shows on the next load, or within that, exactly as a team
    definition does. Passed into `view`, so the record itself never carries either."""
    now = time.monotonic()
    want = {(str(s.get("repo") or ""), str(s.get("role") or "")) for s in sessions if s.get("role")}
    if stale := [k for k in want if now - _icon_cache.get(k, (0.0, ("", "", "")))[0] > ICON_TTL]:

        def resolve() -> dict[tuple[str, str], tuple[str, str, str]]:
            try:
                org_roles = org_here()[0].roles  # read once per batch, not once per pair (review of PR #240)
            except (ValueError, OSError):
                org_roles = None
            return {k: _look_for(*k, org_roles) for k in stale}

        got = await asyncio.to_thread(resolve)
        _icon_cache.update({k: (now, v) for k, v in got.items()})
    return {k: _icon_cache[k][1] for k in want if k in _icon_cache}
