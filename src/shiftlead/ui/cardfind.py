"""The Queue's find over each card's page (design §4.5 screen 12 *Filters*: *The find reads the card's page too*, §4.5a
*Queue page: filters, find*; TD-3498, built by TD-3760): each card's words by place, in the page's order, and which
cards and completed lines hold every word typed. Ids and titles stay the browser's (`queue._find_text`); this only
adds. Pure but for a synopsis read, which is kept: run off the event loop."""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Mapping
from typing import Any

from sessionorc import entryid
from sessionorc.queue import refs as _refs
from shiftlead.ui import cardpage, ticket
from shiftlead.ui.common import state_words
from shiftlead.ui.inbox import _FIND_EDGE, ASKED, CONTEXT, FULL, OTHERS, QUESTION, drawn_text, row_places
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

Place = tuple[str, str, str, str]  # (place, line, searched, the repo a bare id in it is of)


@functools.lru_cache(maxsize=256)
def _synopsis_words(root: str, sha: str, path: str, pr: str) -> tuple[str, ...]:
    """A synopsis's sections as drawn, one string each, kept: a commit's file never changes."""
    got = cardpage.synopsis({"root": root, "sha": sha, "path": path, "pr": pr})
    if not got:
        return ()
    return tuple(" ".join(f"{h} {drawn_text(str(body))}".split()) for h, body in got["sections"])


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


def _own_words(c: Mapping[str, Any]) -> list[tuple[str, str]]:
    """What a card's block, *Under way* line and the line after its priority name, `(line, searched)`, and who passed it
    over and why, and *Last said*'s words (§4.5 screen 12's first table)."""
    out: list[tuple[str, str]] = []
    block = ticket.block(c)
    css, lines = block["css"], block["lines"]
    wait = c.get("wait") or {}
    if css == "waiting" and str(wait.get("phrase") or "").startswith("waits until "):
        out.append((str(block["word"]), str(block["word"])))
    for ln in lines:
        text = str(ln.get("text") or "")
        if css in ("with", "working", "limited", "review") or (css == "waiting" and ln.get("href")):
            out.append((text, text.removeprefix("in ")))
        elif css == "waiting":
            out.append((text, _wait_names(text)))
    if one := (ticket.under_way(c, block["read"]) or {}).get("one"):
        word = str(one.get("word") or "")
        out.append((f"Under way: {one['show']}, {word}", f"{one['show']} {_strip_word(word)}"))
    if rest := ticket.rest_waits(c):
        if m := re.match(r"Merged in (#\d+)$", rest):
            out.append((rest, m.group(1)))
        else:
            out.append((rest, _wait_names(re.sub(r"^(It|The rest) (is )?", "", rest))))
    for f in c.get("passed_over") or ():
        why = str(f.get("why") or "")
        out.append((f"Passed over by {f.get('name')}: {why}", f"{f.get('name')} {why}"))
    h = c.get("stalled_holder")
    doing = h.get("doing") if c.get("status") == "stalled" and isinstance(h, Mapping) else None
    if isinstance(doing, Mapping) and (text := " ".join(str(doing.get("text") or "").split())):
        out.append((f"Last said: {text}", text))
    return out


def _wait_names(phrase: str) -> str:
    """What a wait's words name: a date, an event's words, ids, a `#n`, a person's name. Its own wording is not."""
    p = phrase.strip()
    if p in ("waits until then", "settling", "waits on an event") or p == "blocked: no lane takes it":
        return ""
    if m := re.match(r"waits until (.+)$", p):
        return m.group(1)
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


def card_places(c: Mapping[str, Any], step: bool = False) -> list[Place]:
    """A card's words by place, in the page's order. `step`: a grouped step's line, which draws no consequence and no
    second sentence (`inbox.row_places`)."""
    top = c.get("top") or {}
    repo = str(top.get("repo") or "")
    own: list[Place] = [(CARD, line, s, repo) for line, s in _own_words(c)]
    by: dict[str, list[Place]] = {}
    drawn, notes = _items(c)
    syns: list[Place] = []
    for m in drawn:
        row, item_repo = _row_of(m), str(m.get("repo") or repo)
        for place, line, searched in row_places(row, str(m.get("section") or ""), step):
            by.setdefault(place, []).append((place, line, searched, item_repo))
        if isinstance(src := m.get("synopsis_src") or row.get("synopsis_src"), Mapping):
            pr = str(src.get("pr") or "")
            key = (str(src.get("root") or ""), str(src.get("sha") or ""), str(src.get("path") or ""), pr)
            for text in _synopsis_words(*key):
                syns.append((SYNOPSIS, text, text, item_repo))
            if pr:
                syns.append((SYNOPSIS, f"Design PR #{pr}", f"#{pr}", item_repo))
    entries: list[Place] = []
    rows = ticket.page_rows(c)
    for r in [*rows["open"], *rows["done"]]:
        show, state = str(r.get("show") or r.get("qid") or ""), state_words(r.get("state"))  # as drawn
        erepo = str(r.get("repo") or repo)
        place = ENTRY + show
        if searched := _strip_word(state):
            entries.append((place, state, searched, erepo))
        for a in r.get("afters") or ():
            entries.append((place, f"after {a}", str(a), erepo))
    for m in notes:
        row, item_repo = _row_of(m), str(m.get("repo") or repo)
        for _, line, searched in row_places(row, str(m.get("section") or "")):
            by.setdefault(NOTES, []).append((NOTES, line, searched, item_repo))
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
    """A completed line's one place, *what was done*: each entry's `Resolved:` text, its `#n` and who closed it."""
    repo = str(ln.get("repo") or "")
    out: list[Place] = []
    for e in ln.get("entries") or ():
        if e.get("resolved"):
            out.append((DONE, str(e["resolved"]), str(e["resolved"]), repo))
        if e.get("pr"):
            out.append((DONE, f"#{e['pr']}", f"#{e['pr']}", repo))
        for part in e.get("who") or ():
            text = "".join(str(s.get("t") or "") for s in part)
            out.append((DONE, text, re.sub(r"^closed by ", "", text), repo))
    return out


def _is_id(w: str) -> bool:
    return bool(entryid.FIND_RE.fullmatch(w))


def _in_place(w: str, p: Place) -> bool:
    searched, repo = p[2], p[3]
    if not _is_id(w):
        return w in searched.lower()
    found = {r.lower() for r in _refs(searched)}
    if repo:
        found |= {f"{repo}#{r}".lower() for r in found if "#" not in r}
    if any(t.strip(_FIND_EDGE).lower() == w for t in searched.split()):
        return True
    return w in found or ("#" not in w and any(r.endswith("#" + w) for r in found))


def _snippet(line: str, w: str) -> str:
    """Up to `SNIPPET` characters of `line` about `w`, cut between words, an ellipsis at a cut end."""
    line = " ".join(line.split())
    if len(line) <= SNIPPET:
        return line
    at = max(line.lower().find(w.rpartition("#")[2] if _is_id(w) else w), 0)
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


def find(view: Mapping[str, Any], q: str) -> dict[str, Any]:
    """`GET /api/queue/find`'s answer from `queue_view`'s view, its items read raw: `{q, cards, lines}`, each `{key:
    where}`, naming only what ids and titles alone do not pass, over every open, kept and loose card and every
    completed line of the month, whatever the chips and the switch are."""
    words = [_find_word(w) for w in q.split()]
    out: dict[str, Any] = {"q": q, "cards": {}, "lines": {}}
    if not words:
        return out
    steps = {
        str(x["c"]["id"])
        for d in ticket.kept_drawn(view.get("kept") or ())
        if "steps" in d
        for x in d["steps"]["lines"]
    }
    for group in ("in_progress", "waiting", "up_next", "kept", "loose"):
        for c in view.get(group) or ():
            cid = str(c.get("id") or "")
            got = where(words, str(c.get("find") or ""), card_places(c, step=cid in steps))
            if got is not None:
                out["cards"][cid] = got
    for ln in (view.get("completed") or {}).get("lines") or ():
        got = where(words, str(ln.get("find") or ""), line_places(ln))
        if got is not None:
            out["lines"][f"{ln.get('kind')}:{ln.get('show')}"] = got
    return out
