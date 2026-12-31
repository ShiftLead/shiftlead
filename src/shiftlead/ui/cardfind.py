"""The Queue's find over each card's page (design §4.5 screen 12 *Filters*: *The find reads the card's page too*,
§4.5a *Queue page: filters, find*; TD-3498, built by TD-3760): each card's words by place, in the page's order, and
which cards and completed lines hold every word typed. Ids and titles stay the browser's (`queue._find_text`); this
only adds. An id word (`findrule`) is read from each place's refs, made of its words as `ui.render.references` reads
them and of what a row names beside its words (§4.5 screen 12 *A reference finds the cards that name it*, TD-2429).
Pure but for a synopsis read, which is kept: run off the event loop."""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from shiftlead.ui import cardpage, findrule, ticket
from shiftlead.ui import render as rendermod
from shiftlead.ui.common import state_words
from shiftlead.ui.inbox import (
    ASKED,
    CONTEXT,
    FULL,
    OTHERS,
    QUESTION,
    drawn_text,
    row_pr_refs,
    row_refs,
    row_repo,
    row_words,
    text_refs,
)
from shiftlead.ui.queue import _find_word, _finds, acted_on

CARD, SYNOPSIS, NOTES, DONE, ENTRY = "card", "synopsis", "notes", "done", "entry:"
# what the card draws itself: a word found there, or in an id or a title, needs no *Matches* line
ON_CARD = (CARD, QUESTION)
LABEL = {
    ASKED: "in who asked",
    OTHERS: "in the other answers' results",
    SYNOPSIS: "in the design in plain words",
    CONTEXT: "in the context",
    FULL: "in the reviewer's full notes",
    NOTES: "in the notes",
    DONE: "in what was done",
}
SNIPPET = 90

Place = tuple[str, str, str, frozenset[str]]  # (place, line, searched, its refs, lower-cased)


def _place(place: str, line: str, searched: str, repo: str, src: str | None = None, *more: str) -> Place:
    """A place whose refs are those of `src` (its searched words where it has no other) read with `repo`, and `more`."""
    return place, line, searched, frozenset([*text_refs(searched if src is None else src, repo), *more])


@functools.lru_cache(maxsize=256)
def _synopsis_words(root: str, sha: str, path: str) -> tuple[tuple[str, str], ...]:
    """A synopsis's sections, each `(as drawn, its markdown)`, kept: a commit's file never changes."""
    got = cardpage.sections({"root": root, "sha": sha, "path": path})
    return tuple((" ".join(f"{h} {drawn_text(body)}".split()), f"{h}\n{body}") for h, body in got)


def _strip_word(state: str) -> str:
    """The part of a row's drawn state word the find reads: who or what it names, a date, an id, a number (§4.5 screen
    12's table); "" for a word that names nothing. Its own wording is never in it."""
    for head in ("held by ", "with you in ", "handed to ", "answered — waiting on "):
        if state.startswith(head):
            return state[len(head) :]
    if state.startswith("waits "):
        if m := re.match(r"waits on (.+)'s question$", state):
            return m.group(1)
        return _wait_names(state)
    for pattern in (r" — by (.+)$", r"^restart wanted · repeats (.+)$"):
        if m := re.search(pattern, state):
            return m.group(1)
    return " ".join(re.findall(r"#\d+|![0-9]+", state))


def _own_words(c: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """What a card's block, *Under way* line and the line after its priority name, `(line, searched, repo)` (`repo` ""
    for the card's), and who passed it over and why, and *Last said*'s words (§4.5 screen 12's first table)."""
    out: list[tuple[str, str, str]] = []
    block = ticket.block(c)
    css, lines = block["css"], block["lines"]
    wait = c.get("wait") or {}
    if css == "waiting" and ticket.WAIT_DATED.match(str(wait.get("phrase") or "")):
        out.append((str(block["word"]), str(block["word"]), ""))
    for ln in lines:
        text = str(ln.get("text") or "")
        if css in ("with", "working", "limited", "review") or (css == "waiting" and ln.get("href")):
            out.append((text, text.removeprefix("in "), ""))
        elif css == "waiting":
            out.append((text, _wait_names(text), ""))
    if one := (ticket.under_way(c, block["read"]) or {}).get("one"):
        word = str(one.get("word") or "")
        out.append((f"Under way: {one['show']}, {word}", f"{one['show']} {_strip_word(word)}", ""))
    if rest := ticket.rest_waits(c):
        if m := re.match(r"Merged in (#\d+)$", rest):
            out.append((rest, m.group(1), ""))
        else:
            out.append((rest, _wait_names(re.sub(r"^(It|The rest) (is )?", "", rest)), ""))
    for f in c.get("passed_over") or ():
        why = str(f.get("why") or "")
        # a session's words, read with the repo of the entry that worker holds
        holds = str(f.get("holding") or "").rpartition("#")[0]
        out.append((f"Passed over by {f.get('name')}: {why}", f"{f.get('name')} {why}", holds))
    h = c.get("stalled_holder")
    doing = h.get("doing") if c.get("status") == "stalled" and isinstance(h, Mapping) else None
    if isinstance(doing, Mapping) and (text := " ".join(str(doing.get("text") or "").split())):
        out.append((f"Last said: {text}", text, ""))
    return out


def _wait_names(phrase: str) -> str:
    """What a wait's words name: a date, an event's words, ids, a `#n`, a person's name. Its own wording is not."""
    p = phrase.strip()
    if p in ("waits until then", "asks you again then", "settling", "waits on an event"):
        return ""
    if p == "blocked: no lane takes it":
        return ""
    if m := re.match(rf"{ticket.WAIT_DATED.pattern}(.+)$", p):
        return m.group(2)
    if m := re.match(r"waits on (.+?)(?: \(not live (#\d+)\))?$", p):
        return f"{m.group(1)} {m.group(2) or ''}"
    if p.startswith("blocked: "):
        rest = p[len("blocked: ") :]
        rest = re.sub(r" block each other$", "", rest)
        rest = re.sub(r" unresolved$", "", rest)
        if m := re.match(r"decision \((.+)\)$", rest):
            return m.group(1)
        return re.sub(r" and ", " ", rest)
    return p


def _items(c: Mapping[str, Any]) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """A card's items: those it draws, and its notes (Read, but the ones the person has answered and it draws)."""
    w = c.get("wants") or {}
    acted = acted_on(w)
    drawn = [m for s in ("decide", "do", "with_you", "answered") for m in w.get(s) or ()]
    read = [m for ms in (w.get("read") or {}).values() for m in ms if m not in acted]
    return [*drawn, *acted], read


def _row_of(m: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(m.get("row") or {})
    if m.get("want"):
        row["want"] = m["want"]  # the card draws by its own item's want, never the entry's
    return row


def _item_places(m: Mapping[str, Any], repo: str, step: bool, note: bool) -> list[Place]:
    """One item's places: its row's words (`inbox.row_words`), every one *the notes* on a note, and the refs no place
    reads: its own id, its `pr` and any other the card draws nothing of, which say nothing, or on a note its subject."""
    row = _row_of(m)
    row.setdefault("repo", str(m.get("repo") or repo))
    own_repo = row_repo(row)
    pr = row_pr_refs(row, own_repo)
    out: list[Place] = []
    for place, line, searched, src, of in row_words(row, str(m.get("section") or ""), step):
        # a mail item's `pr` is its kind line's, so *who asked*'s, spelled as its forge spells it
        more = pr if line == f"#{row.get('pr')}" else ()
        out.append(_place(NOTES if note else place, line, searched, of, src, *more))
    read = {r for p in out for r in p[3]}
    if rest := [r for r in row_refs(row, str(m.get("section") or "")) if r not in read]:
        subject = str(row.get("subject") or m.get("subject") or row.get("text") or "") if note else ""
        out.append((NOTES if note else QUESTION, subject, "", frozenset(rest)))
    return out


def _row_places(r: Mapping[str, Any], card_repo: str, top: bool) -> list[Place]:
    """A card's header or one of its page's rows: its title, its state word, each *after TD-n*, and its `pr`. An
    *after*'s ref is read from the row's qualified `after`, never from the id as it is drawn (`afters`), which may
    leave out a repo the card's own is not."""
    show, state = str(r.get("show") or r.get("qid") or ""), state_words(r.get("state"))  # as drawn
    repo = str(r.get("repo") or card_repo)
    place = ENTRY + show
    title = str(r.get("title") or "")
    out = [_place(CARD if top else place, title, "", repo, title)]
    if searched := _strip_word(state):
        out.append(_place(place, state, searched, repo))
    for drawn, ref in zip(r.get("afters") or (), r.get("after") or (), strict=True):
        out.append(_place(place, f"after {drawn}", str(drawn), repo, str(ref)))
    if pr := row_pr_refs(r, repo):
        out.append((place, f"#{r.get('pr')}", "", frozenset(pr)))
    return out


def _synopsis_places(src: Mapping[str, Any], repo: str) -> list[Place]:
    """An item's synopsis, a place for each of its words and one for its design PR."""
    pr = str(src.get("pr") or "")
    key = (str(src.get("root") or ""), str(src.get("sha") or ""), str(src.get("path") or ""))
    out = [_place(SYNOPSIS, text, text, repo, raw) for text, raw in _synopsis_words(*key)]
    if pr:
        number = rendermod.pr_ref(repo, int(pr)).lower() if pr.isdigit() else ""
        out.append(_place(SYNOPSIS, f"Design PR #{pr}", f"#{pr}", repo, None, *filter(None, [number])))
    return out


def card_places(c: Mapping[str, Any], step: bool = False) -> list[Place]:
    """A card's words by place, in the page's order. `step`: a grouped step's line, which draws no consequence and no
    second sentence (`inbox.row_places`)."""
    top = c.get("top") or {}
    repo = str(top.get("repo") or "")
    own = [_place(CARD, line, s, r or repo) for line, s, r in _own_words(c)]
    if phrase := str((c.get("wait") or {}).get("phrase") or ""):
        own.append(_place(CARD, phrase, "", repo, _wait_names(phrase)))
    if str(c.get("group") or "") == "loose":  # its head is the ref it was made for
        own.append(_place(CARD, str(top.get("show") or ""), "", repo, None, str(top.get("qid") or "").lower()))
    by: dict[str, list[Place]] = {}
    drawn, notes = _items(c)
    syns: list[Place] = []
    for m in drawn:
        row, item_repo = _row_of(m), str(m.get("repo") or repo)
        for p in _item_places(m, repo, step, False):
            by.setdefault(p[0], []).append(p)
        if isinstance(src := m.get("synopsis_src") or row.get("synopsis_src"), Mapping):
            syns += _synopsis_places(src, item_repo)
    entries = _row_places(top, repo, True) if top else []
    rows = ticket.page_rows(c)
    for r in [*rows["open"], *rows["done"]]:
        entries += _row_places(r, repo, False)
    for m in notes:
        for p in _item_places(m, repo, False, True):
            by.setdefault(NOTES, []).append(p)
    return [
        *own,
        *by.get(QUESTION, []),
        *by.get(ASKED, []),
        *by.get(OTHERS, []),
        *syns,
        *by.get(CONTEXT, []),
        *by.get(FULL, []),
        *entries,
        *by.get(NOTES, []),
    ]


def line_places(ln: Mapping[str, Any]) -> list[Place]:
    """A completed line's words: its title and *on TD-n's card*, which the line draws, and its one place beside them,
    *what was done*: each entry's title, `Resolved:` text, `#n` and who closed it."""
    repo = str(ln.get("repo") or "")
    title, on = str(ln.get("title") or ""), str(ln.get("on") or "")
    # *on TD-n's card* draws an id that may leave out its repo, so its ref is read from the card's qualified id
    out: list[Place] = [
        _place(CARD, title, "", repo, title),
        _place(CARD, on, "", repo, str(ln.get("on_id") or "")),
    ]
    for e in ln.get("entries") or ():
        if e.get("title"):
            out.append(_place(DONE, str(e["title"]), "", repo, str(e["title"])))
        if e.get("resolved"):
            out.append(_place(DONE, str(e["resolved"]), str(e["resolved"]), repo))
        if e.get("pr"):
            out.append(_place(DONE, f"#{e['pr']}", f"#{e['pr']}", repo, None, *row_pr_refs(e, repo)))
        for part in e.get("who") or ():
            text = "".join(str(s.get("t") or "") for s in part)
            out.append(_place(DONE, text, re.sub(r"^closed by ", "", text), repo))
    return out


def _in_place(w: str, p: Place) -> bool:
    """A word in a place: an id word among its refs, any other in its searched words."""
    if findrule.is_id_word(w):
        return findrule.in_refs(w, p[3])
    return w in p[2].lower()


def _snippet(line: str, w: str) -> str:
    """Up to `SNIPPET` characters of `line` about `w`, cut between words, an ellipsis at a cut end."""
    line = " ".join(line.split())
    if len(line) <= SNIPPET:
        return line
    at = max(line.lower().find(re.split(r"[#!]", w)[-1] if findrule.is_id_word(w) else w), 0)
    start = max(0, min(at - 30, len(line) - SNIPPET))
    if start:
        cut = line.find(" ", start)
        start = cut + 1 if 0 <= cut < at else start
    budget = SNIPPET - (1 if start else 0)
    end = min(len(line), start + budget)
    if end < len(line):
        cut = line.rfind(" ", start, end - 1)
        end = cut if cut > at else end - 1
    return ("…" if start else "") + line[start:end] + ("…" if end < len(line) else "")


def where(words: list[str], find: str, places: Iterable[Place]) -> dict[str, Any] | None:
    """Whether every word is in `find` (ids and titles) or a place, and where to say it matched: None where one is in
    neither, or where `find` alone holds them all (the browser shows the card anyway); `{}` where the card draws the
    match; else `{place, label, text, more}` of the place holding the most of the words only the page has, the first in
    the page's order where two are level."""
    places = list(places)
    missing = [w for w in words if not _finds(w, find)]
    if not missing or not all(any(_in_place(w, p) for p in places) for w in missing):
        return None
    hidden = [w for w in missing if not any(p[0] in ON_CARD and _in_place(w, p) for p in places)]
    if not hidden:
        return {}
    held: dict[str, list[str]] = {}
    for p in places:
        if p[0] in ON_CARD:
            continue
        got = held.setdefault(p[0], [])
        got.extend(w for w in hidden if w not in got and _in_place(w, p))
    held = {k: v for k, v in held.items() if v}
    place = max(held, key=lambda k: len(held[k]))  # `max` keeps the first of two level
    word = next(w for w in hidden if w in held[place])
    line = next(p[1] for p in places if p[0] == place and _in_place(word, p))
    label = place[len(ENTRY) :] if place.startswith(ENTRY) else LABEL.get(place, "in the card's page")
    return {"place": place, "label": label, "text": _snippet(line, word), "more": len(held) - 1}


Found = tuple[str, str, list[Place]]  # (a card's id or a line's key, its ids and titles, its places)


class Index(NamedTuple):
    """What an ask matches its words against: every card and completed line with its places."""

    cards: list[Found]
    lines: list[Found]


def index(view: Mapping[str, Any]) -> Index:
    """`queue_view`'s view, its items read raw, as an ask needs it: every open, kept and loose card and every completed
    line of the month, whatever the chips and the switch are. Made after the rows are kept, at an ask or while the find
    is in use, never by their build (§4.5 screen 12 *The read*, TD-3942, TD-4157)."""
    steps = {
        str(x["c"]["id"])
        for d in ticket.kept_drawn(view.get("kept") or ())
        if "steps" in d
        for x in d["steps"]["lines"]
    }
    cards: list[Found] = []
    for group in ("in_progress", "waiting", "up_next", "kept", "loose"):
        for c in view.get(group) or ():
            cid = str(c.get("id") or "")
            cards.append((cid, str(c.get("find") or ""), card_places(c, step=cid in steps)))
    lines = [
        (f"{ln.get('kind')}:{ln.get('show')}", str(ln.get("find") or ""), line_places(ln))
        for ln in (view.get("completed") or {}).get("lines") or ()
    ]
    return Index(cards, lines)


def match(kept: Index, q: str) -> dict[str, Any]:
    """`GET /api/queue/find`'s answer: `{q, cards, lines}`, each `{key: where}`, naming only what ids and titles alone
    do not pass. It only matches."""
    words = [_find_word(w) for w in q.split()]
    out: dict[str, Any] = {"q": q, "cards": {}, "lines": {}}
    if not words:
        return out
    for name, found in (("cards", kept.cards), ("lines", kept.lines)):
        for key, find_text, places in found:
            got = where(words, find_text, places)
            if got is not None:
                out[name][key] = got
    return out
