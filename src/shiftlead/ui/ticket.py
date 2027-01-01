"""The ticket card, on the Queue and on its own page (design §4.5 screen 12 *The ticket card*, *The ticket card's
page*, §4.5a *Queue card, the ticket*; TD-3492, built by TD-3494, the page by TD-3495): what the block at a card's
left says, which entry heads the card, what sessions are doing on the rest of it, and each item's bar tidied into
*answers, Something else…, Start session, Details* with everything else in a ⋯. On the page each button has its
sentence, each question's *context* moves to *About the question*, and the entries follow as one list. Pure, read from
the card `ui.queue.queue_view` shaped."""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from markupsafe import Markup

from sessionorc import entryid
from sessionorc.queue import DISK_WORD
from shiftlead.ui.common import _clock, disk_title, drawn_leads, templates
from shiftlead.ui.help import BUTTON_SENTENCES
from shiftlead.ui.queue import ANSWERED_CASES, acted_on, note_ids

# the fewest of one repo's cards that are drawn as one, and how many of its lines are drawn before the fold
STEPS_AT, STEPS_SHOWN = 3, 3
_RANK = {"high": 0, "medium": 1, "low": 2}

PRIORITIES = {"high": "High", "medium": "Medium", "low": "Low"}


def _entries(c: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The card's entries in card order: the top, then its rows as drawn."""
    return [r for r in [c.get("top") or {}, *(c.get("rows") or ())] if r]


def _open(c: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in _entries(c) if not r.get("archived")]


def _asks(c: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    w = c.get("wants") or {}
    return [*(w.get("decide") or ()), *(w.get("do") or ())]


def _words(r: Mapping[str, Any]) -> str:
    """The state word a row draws, "" where it says none the card reads (*with you in*, *held by*, *in review*, a red
    PR's words, *stalled*, *limited*, *waiting for disk space*), or another home's *at <stage> on <name>*."""
    if on := str(r.get("elsewhere") or ""):
        return on
    s = str(r.get("state") or "")
    own_words = ("stalled", "limited", DISK_WORD)
    return s if s.startswith(("with you in", "held by", "in review", "red PR")) or s in own_words else ""


def _limit(r: Mapping[str, Any]) -> Mapping[str, str]:
    """A *limited* row's drawn word and hover (§4.4 *A holder a limit holds is not stalled*): the holder's `limit`,
    `limit_words`' own, and the bare word where the row carries none."""
    h = r.get("holder")
    got = h.get("limit") if isinstance(h, Mapping) else None
    return got if isinstance(got, Mapping) else {"word": "limited", "title": "limited"}


def _limit_title(r: Mapping[str, Any]) -> str:
    """The hover of a link to a limited holder, as the header card's word has it (§4.5a *Queue card: holder's word*)."""
    return f"{_limit(r)['title']} · open {_name(r)}"


def _holder_row(c: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The entry whose word the header draws: the top entry's first (§4.5 screen 12 *The block*)."""
    return next((r for r in _open(c) if _words(r) and _words(r) not in ("stalled", DISK_WORD)), None)


def _with(r: Mapping[str, Any]) -> bool:
    return _words(r).startswith("with you in")


def _answered(c: Mapping[str, Any]) -> bool:
    w = c.get("wants") or {}
    if any(m.get("case") in ANSWERED_CASES for m in [*(w.get("answered") or ()), *acted_on(w)]):
        return True
    for r in _open(c):
        a = r.get("answered")
        if r.get("applying") or (a and not (isinstance(a, Mapping) and a.get("until"))):
            return True
    return False


def _name(r: Mapping[str, Any]) -> str:
    h = r.get("holder")
    if isinstance(h, Mapping) and h.get("name"):
        return str(h["name"])
    s = str(r.get("state") or "")
    return s.removeprefix("with you in ").removeprefix("held by ")


def _pr(r: Mapping[str, Any]) -> str:
    n = r.get("pr") or (m.group(1) if (m := re.search(r"#(\d+)", str(r.get("state") or ""))) else "")
    return f"#{n}" if n else ""


# a wait phrase that names a day: an `until` gate's, or a put-off question's (§4.4 *Waiting*, §4.4b *Not yet*)
WAIT_DATED = re.compile(r"^(waits until|asks you again) ")


def _line(text: str, href: str = "", title: str = "") -> dict[str, str]:
    return {"text": text, "href": href, "title": title}


def _focus(r: Mapping[str, Any]) -> str:
    h = r.get("holder")
    return f"/focus/{h['id']}" if isinstance(h, Mapping) and h.get("id") else ""


def _places(c: Mapping[str, Any]) -> list[tuple[Any, str]]:
    """Each repo an Up next card is numbered in, `(n, repo)`."""
    got = [(p["n"], str(p["repo"])) for p in c.get("places") or () if isinstance(p, Mapping)]
    if not got and c.get("place"):
        got = [(c["place"], str(next(iter(c.get("repos") or ()), "") or (c.get("top") or {}).get("repo") or ""))]
    return got


def _you_block(c: Mapping[str, Any], out: dict[str, Any]) -> dict[str, Any] | None:
    """The card asks: *steer*, or **You**."""
    status, group = str(c.get("status") or ""), str(c.get("group") or "")
    n = (c.get("wants") or {}).get("n") or {}
    if status == "steer":  # the mail's *steer*, on a card whose items all run to a default: the word, in amber
        return {**out, "css": "you", "word": "steer"}
    if _asks(c) or status == "needs you" or (group == "waiting" and n.get("early")):
        lines = [_line(f"No. {p} in {r}") for p, r in _places(c)] if group == "up_next" else []
        return {**out, "css": "you", "word": "You", "lines": lines}
    return None


def _stalled_block(c: Mapping[str, Any], out: dict[str, Any]) -> dict[str, Any] | None:
    """A stalled holder, or in its place a disk that is low."""
    status = str(c.get("status") or "")
    if status == "stalled":
        row = next((r for r in _open(c) if str(r.get("state") or "") == "stalled"), None)
        h = c.get("stalled_holder")
        lines = []
        if isinstance(h, Mapping) and (at := _clock(h.get("quiet_since"))):
            word = "no output" if h.get("state") == "stalled?" else "idle"
            lines = [_line(f"{word} since {at}", f"/focus/{h.get('id')}", f"open {h.get('name') or h.get('id')}")]
        return {**out, "css": "stalled", "word": "Stalled", "lines": lines, "read": str((row or {}).get("qid") or "")}
    if disk := next((r for r in _open(c) if _words(r) == DISK_WORD), None):  # in *stalled*'s place, grey (TD-3462)
        lines = [_line(_name(disk), _focus(disk), disk_title(disk.get("holder")))]
        word = DISK_WORD.capitalize()
        return {**out, "css": "waiting", "word": word, "lines": lines, "read": str(disk.get("qid") or "")}
    return None


def _holder_block(c: Mapping[str, Any], out: dict[str, Any]) -> dict[str, Any] | None:
    """What the card's holder makes it: *With you*, *Answered*, limited, working or in review."""
    held = _holder_row(c)
    if held is not None and _with(held):
        lines = [_line(f"in {_name(held)}", _focus(held))]
        return {**out, "css": "with", "word": "With you", "lines": lines, "read": str(held.get("qid") or "")}
    if _answered(c):
        return {**out, "css": "answered", "word": "Answered"}
    if held is not None and _words(held) == "limited":
        lim = _limit(held)
        lines = [_line(_name(held), _focus(held), _limit_title(held))]
        word = lim["word"][:1].upper() + lim["word"][1:]
        read = str(held.get("qid") or "")
        return {**out, "css": "limited", "word": word, "lines": lines, "title": lim["title"], "read": read}
    if held is not None and _words(held).startswith("held by"):
        lines = [_line(_name(held), _focus(held))]
        return {**out, "css": "working", "word": "Working", "lines": lines, "read": str(held.get("qid") or "")}
    if held is not None:
        lines = [_line(_pr(held))] if _pr(held) else []
        return {**out, "css": "review", "word": "In review", "lines": lines, "read": str(held.get("qid") or "")}
    return None


def _parked_block(c: Mapping[str, Any], out: dict[str, Any]) -> dict[str, Any] | None:
    """An In progress card nobody holds whose pull request waits on its entry's date, event, another's decision or
    an entry that blocks it:
    what a Waiting card would say, and the pull request (§4.5 screen 12 *The block*, TD-3762)."""
    row = next((r for r in _open(c) if r.get("parked")), None)
    if row is None or str(c.get("group") or "") != "in_progress":
        return None
    on = str(row["parked"].get("on") or "")
    phrase = str(row["parked"].get("why") or "").removeprefix(f"{row.get('id')} ")
    word, said = ("Event" if on == "event" else "Blocked"), phrase
    if day := str(row["parked"].get("column") or ""):  # an `until` gate's, as a Waiting card's
        word, said = day, "waits until then"
    lines = [_line(said), *([_line(_pr(row))] if _pr(row) else [])]
    return {**out, "css": "waiting", "word": word, "lines": lines, "read": str(row.get("qid") or "")}


def _group_block(c: Mapping[str, Any], out: dict[str, Any]) -> dict[str, Any]:
    """Where nothing above holds, the card's group: waiting, working, or its place Up next."""
    group = str(c.get("group") or "")
    if group == "waiting" and (w := c.get("wait")):
        column, phrase = str(w.get("column") or ""), str(w.get("phrase") or "")
        dated = WAIT_DATED.match(phrase)
        would = " · ".join(f"would be {x['n']} in {x['repo']}" for x in c.get("would_be") or ())
        return {
            **out,
            "css": "waiting",
            "word": column if dated else column[:1].upper() + column[1:],
            "lines": [_line(f"{dated[1]} then" if dated else phrase)],
            "title": would,
        }
    if group == "in_progress":
        return {**out, "css": "working", "word": "Working"}
    places = _places(c)
    nums = list(dict.fromkeys(str(p) for p, _ in places))
    lines = [_line(f"next in {r}" if len(nums) == 1 else f"{p} in {r}") for p, r in places]
    return {**out, "css": "next", "word": " · ".join(nums), "lines": lines}


def block(c: Mapping[str, Any]) -> dict[str, Any]:
    """The block at a card's left (§4.5 screen 12 *The block*): the first row of the table that holds, as
    `{css, word, lines, title, read}` — `lines` its small print (`{text, href, title}`), `read` the qid of the entry
    the words are read from, "" where they are read from none."""
    out: dict[str, Any] = {"css": "", "word": "", "lines": [], "title": "", "read": ""}
    for held in (_you_block, _stalled_block, _holder_block, _parked_block):
        if got := held(c, out):
            return got
    return _group_block(c, out)


def answered_block(c: Mapping[str, Any]) -> dict[str, str]:
    """The block once nothing on the card asks: the next row of the table that holds (§4.5 screen 12 *After an
    answer*), which the person's own press draws before the re-read — *Answered*, unless the card is stalled or with
    the person."""
    b = block(
        {**c, "wants": {"answered": [{"case": "waiting"}]}, "status": "stalled" if c.get("status") == "stalled" else ""}
    )
    return {"css": b["css"], "word": b["word"]}


def head_entry(c: Mapping[str, Any]) -> Mapping[str, Any]:
    """The entry that heads a card (§4.5 screen 12 *The entry asked about leads*): the one every question is about,
    where that is not the top entry; else the top entry."""
    top = c.get("top") or {}
    on = {str(m.get("on_row") or "") for m in _asks(c)}
    if len(on) == 1:
        (q,) = on
        if q and q != str(top.get("qid") or ""):
            return next((r for r in c.get("rows") or () if str(r.get("qid") or "") == q), top)
    return top


def under_way(c: Mapping[str, Any], read: str = "") -> dict[str, Any] | None:
    """The quiet line *Under way* (§4.5 screen 12): the card's open entries by the state word each has, less the one
    the block reads its words from (`read`). `{parts, one}`: `parts` `[(text, stalled)]`, with
    `titles` the hover of a part that has one, by its text; `one` the single entry
    where the line counts one, a *limited* one with its holder's Focus (`href`) and hover (`title`). None with nothing
    counted."""
    counted: list[tuple[str, Mapping[str, Any]]] = []
    for r in _open(c):
        w = _words(r)
        if not w or str(r.get("qid") or "") == read:
            continue
        if w in ("stalled", "limited", DISK_WORD):
            kind = w
        else:
            kind = "in review" if w.startswith(("in review", "red PR")) else "being worked on"
        counted.append((kind, r))
    if not counted:
        return None
    if len(counted) == 1:
        kind, r = counted[0]
        one = {"show": str(r.get("show") or r.get("qid") or ""), "word": _words(r)}
        if kind == "limited":
            one.update(word=_limit(r)["word"], href=_focus(r), title=_limit_title(r))
        return {"parts": [], "one": one, "stalled": kind == "stalled"}
    parts, titles = [], {}
    for kind in ("being worked on", "in review", "limited", "stalled", DISK_WORD):
        if rs := [r for x, r in counted if x == kind]:
            text = f"{len(rs)} {kind}"
            parts.append((text, kind == "stalled"))
            if kind == "limited":
                titles[text] = "; ".join(f"{r.get('show') or r.get('qid')}: {_limit(r)['title']}" for r in rs)
    return {"parts": parts, "titles": titles, "one": None, "stalled": False}


def rest_waits(c: Mapping[str, Any]) -> str:
    """Why a card that asks is in its group (§4.5 screen 12): *Merged in #40* on a kept card; on a Waiting card *The
    rest waits until Dec 19*, or *It waits …* where nothing else on it is open. "" elsewhere."""
    if c.get("group") == "kept":
        pr = (c.get("top") or {}).get("pr")
        return f"Merged in #{pr}" if pr else ""
    if c.get("group") != "waiting" or block(c)["word"] != "You" or not c.get("wait"):
        return ""
    phrase = str(c["wait"].get("phrase") or "")
    who = "It" if len(_open(c)) <= 1 else "The rest"
    return f"{who} {phrase}" if phrase.startswith(("waits", "asks")) else f"{who} is {phrase}"


def notices(c: Mapping[str, Any]) -> list[str]:
    """One quiet line each under the id (§4.5 screen 12 *Notices*)."""
    out = []
    if c.get("not_landed"):
        out.append("The move has not landed yet, retrying")
    elif c.get("pending"):
        out.append("Moved, lands within a minute")
    for r in c.get("start_refused") or ():
        out.append(f"Start refused: {entryid.shown(r['qid'])} — {r['why']}")
    for f in c.get("passed_over") or ():
        out.append(f"Passed over by {f['name']}{': ' + str(f['why']) if f.get('why') else ''}")
    h = c.get("stalled_holder")
    doing = h.get("doing") if c.get("status") == "stalled" and isinstance(h, Mapping) else None
    if isinstance(doing, Mapping) and (text := " ".join(str(doing.get("text") or "").split())):
        out.append(f"Last said: {text}")
    return out


def entry_data(c: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The card's data for every entry it holds, drawn or not (§4.5 screen 12 *The Queue draws no rows*): the
    comparison, the find, the *Under way* line and the addresses read it."""
    return [
        {
            "q": str(r.get("qid") or ""),
            "s": str(r.get("show") or ""),
            "t": str(r.get("title") or ""),
            "st": str(r.get("state") or ""),
            **({"d": 1} if r.get("archived") else {}),
        }
        for r in _entries(c)
        if r.get("qid")
    ]


def _count(n: int, word: str) -> str:
    return f"one {word}" if n == 1 else f"{n} {word}s"


def held_up(c: Mapping[str, Any]) -> str:
    """*Held up by your answer, one review and a date, Dec 22* on a card's page (§4.5 screen 12 *The ticket card's
    page*): why the card waits, said where a question of the person's stands beside other waits; "" otherwise."""
    if not _asks(c):
        return ""
    words = [_words(r) for r in _open(c)]
    others = []
    if k := sum(1 for w in words if w.startswith(("in review", "red PR"))):
        others.append(_count(k, "review"))
    if k := sum(1 for w in words if w == "stalled"):
        others.append("one stalled entry" if k == 1 else f"{k} stalled entries")
    wait = c.get("wait") if c.get("group") == "waiting" else None
    if wait:
        column, phrase = str(wait.get("column") or ""), str(wait.get("phrase") or "")
        if WAIT_DATED.match(phrase):
            others.append(f"a date, {column}")
        else:
            others.append({"event": "an event", "settling": "a settling time"}.get(column.lower(), "a blocked entry"))
    if not others:
        return ""
    parts = ["your answer", *others]
    return f"Held up by {', '.join(parts[:-1])} and {parts[-1]}"


def page_rows(c: Mapping[str, Any]) -> dict[str, list[Mapping[str, Any]]]:
    """A card's page's entries under the card, `{open, done}`: every row the card holds but its top, in the tree's
    order (`lines`, which carries each row's `depth`), the finished ones apart for the *n done* fold."""
    flat: list[Mapping[str, Any]] = []
    for ln in c.get("lines") or [{"row": r} for r in c.get("rows") or ()]:
        flat.extend(ln["fold"] if "fold" in ln else [ln["row"]])
    return {"open": [r for r in flat if not r.get("archived")], "done": [r for r in flat if r.get("archived")]}


def view(c: Mapping[str, Any], page: bool = False) -> dict[str, Any]:
    """Everything the ticket template reads beside the card itself; `page` the card's own page, whose card the top
    entry always heads and which says why it is held up in the place of the Queue's *why*."""
    b = block(c)
    top = c.get("top") or {}
    lead = top if page else head_entry(c)
    priority = str(lead.get("priority") or "")
    return {
        "block": b,
        "after": answered_block(c),
        "lead": lead,
        "leads": lead is not top,
        "priority": PRIORITIES.get(priority, "No priority"),
        "pcls": priority or "none",
        "design_first": bool(lead.get("design_first")),
        "under": under_way(c, b["read"]),
        "why": (held_up(c) or rest_waits(c)) if page else rest_waits(c),
        "rows": page_rows(c) if page else {"open": [], "done": []},
        "notices": notices(c),
        "entries": entry_data(c),
        "of": int(c.get("of") or 0),
        "done": int(c.get("done") or 0),
        "note_ids": note_ids(c.get("wants") or {}),
        "acted": acted_on(c.get("wants") or {}),
        "notes": int(((c.get("wants") or {}).get("n") or {}).get("read") or 0) - len(acted_on(c.get("wants") or {})),
    }


# ---- an item's bar (§4.5 screen 12 *The buttons*, *⋯*) ----

_BAR = '<div class="row gap wrap qabar">'
_DIV = re.compile(r"<(/?)div\b")
_CONTROL = re.compile(r'<details class="more qdots">.*?</details>|<(button|a)\b([^>]*)>(.*?)</\1>', re.S)
_ATTR = re.compile(r'([\w-]+)(?:="([^"]*)")?')
_MSG = re.compile(r'<div class="mailrow\b[^>]*?\sdata-msg="([^"]*)"')
_QANS = re.compile(
    r'<span class="qans"><button\b([^>]*)>\s*<span class="alabel">(.*?)</span>.*?</button>\s*'
    r'<span class="st alead">(.*?)</span></span>',
    re.S,
)


def _text(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _attrs(s: str) -> dict[str, str]:
    return {m.group(1): m.group(2) or "" for m in _ATTR.finditer(s)}


def _bar_span(s: str) -> tuple[int, int] | None:
    start = s.find(_BAR)
    if start < 0:
        return None
    depth = 0
    for m in _DIV.finditer(s, start):
        depth += -1 if m.group(1) else 1
        if not depth:
            return start, m.start()
    return None


def _add_class(tag: str, cls: str) -> str:
    return (
        re.sub(r'class="', f'class="{cls} ', tag, count=1)
        if 'class="' in tag
        else tag.replace(" ", f' class="{cls}" ', 1)
    )


_CONTEXT = '<details class="fold" data-fold="'
_DETAILS = re.compile(r"<(/?)details\b[^>]*>")


def _details_end(s: str, start: int) -> int | None:
    """The end of the `<details>` that opens at `start`, its nested folds counted; None with none."""
    depth = 0
    for m in _DETAILS.finditer(s, start):
        depth += -1 if m.group(1) else 1
        if not depth:
            return m.end()
    return None


_PATHS = re.compile(r'data-paths-(?:ctx|cwd)="[^"]*"')
_SENTENCE = re.compile(r'<div class="(?:body(?: md)?|subj) sentence">(.*?)</div>', re.S)


def _take_context(markup: str) -> tuple[str, str, str]:
    """An item's *context* fold lifted out of its row, for its *About the question* panel (§4.5 screen 12 *The ticket
    card's page*): `(row without it, the context's body, the in-full fold)`, the last two "" with none. The fold
    a board block's **In full:** is drawn in reads *The reviewer's full notes* (a stage's question writes it)."""
    at = 0
    while (start := markup.find(_CONTEXT, at)) >= 0:
        at = start + 1
        end = _details_end(markup, start)
        head = re.compile(r"<details[^>]*><summary>context</summary>").match(markup, start)
        if end is None or head is None:
            continue
        body = markup[head.end() : end - len("</details>")]
        full = ""
        if (i := body.find('<details class="fold infull"')) >= 0 and (j := _details_end(body, i)) is not None:
            full = body[i:j].replace("<summary>in full</summary>", "<summary>The reviewer’s full notes</summary>")
            body = body[:i] + body[j:]
        return markup[:start] + markup[end:], body.strip(), full
    return markup, "", ""


def _sentence(label: str, attrs: Mapping[str, str]) -> str:
    """The fixed sentence beside a button on a card's page, "" where it is none of the fixed ones: **Go** and **Not
    yet** only where the press is the gate's own (§4.5 screen 6 *The ledger's entries that wait on you*)."""
    title = html.unescape(attrs.get("title", ""))
    if label == "Go" and not ("data-lift" in attrs or title.startswith("lifts the hold")):
        return ""
    if label == "Not yet" and not title.startswith("the hold stays"):
        return ""
    return BUTTON_SENTENCES.get(label, "")


# ---- what the Queue's page leaves out (§4.5 *Page loads*: *A ticket sends what it shows*; TD-4342) ----

_TAG = re.compile(r"<(/?)([a-zA-Z][\w-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>")
_VOID = frozenset({"br", "hr", "img", "input", "link", "meta", "source", "wbr"})
_Drop = Callable[[str, list[str], Mapping[str, str], list[str]], bool]


def _cut(markup: str, drop: _Drop) -> str:
    """`markup` without each element `drop(name, classes, attributes, parent's classes)` names, with all it holds.
    Every `<` of a session's words is escaped, so each tag read here is the renderer's own."""
    out: list[str] = []
    stack: list[tuple[str, list[str]]] = []
    at, skip = 0, None  # `skip` the depth of the element being left out
    for m in _TAG.finditer(markup):
        closing, name, raw = m.group(1), m.group(2).lower(), m.group(3)
        if closing:
            for i in range(len(stack) - 1, -1, -1):
                if stack[i][0] == name:
                    del stack[i:]
                    if skip is not None and i <= skip:
                        at, skip = m.end(), None
                    break
            continue
        attrs = _attrs(raw)
        cls = attrs.get("class", "").split()
        void = name in _VOID or raw.rstrip().endswith("/")
        if skip is None and drop(name, cls, attrs, stack[-1][1] if stack else []):
            out.append(markup[at : m.start()])
            if void:
                at = m.end()
            else:
                skip = len(stack)
        if not void:
            stack.append((name, cls))
    if skip is None:
        out.append(markup[at:])
    return "".join(out)


def _not_on_ticket(name: str, cls: list[str], attrs: Mapping[str, str], parent: list[str]) -> bool:
    """What a ticket's row does not show: its kind line, every fold, its foot, the rule before **Start session** and
    the consequence beside an answer."""
    return any(c in cls for c in ("mhead", "mfoot", "qrule", "alead")) or (name == "details" and "fold" in cls)


def _not_on_line(name: str, cls: list[str], attrs: Mapping[str, str], parent: list[str]) -> bool:
    """What a grouped step's line does not show: the ticket's, its *leads* and every control of its item but **Done**
    (and a moved repo's **Not yet** pair)."""
    if _not_on_ticket(name, cls, attrs, parent) or "leads" in cls:
        return True
    if "qabar" in parent:
        return "qanswers" not in cls
    done = attrs.get("data-board-act") == "done" or attrs.get("data-words") == "done"
    return "qanswers" in parent and not (done or "notyetpair" in cls)


# ---- a question with an explanation (§4.9i *The card*, TD-4168) ----

_SPAN = re.compile(r"<(/?)span\b[^>]*>")
_ALABEL = re.compile(r'<span class="alabel">(.*?)</span>', re.S)
_OWN_WORDS = '<span class="st alead">In your own words.</span>'


def _answer_spans(markup: str) -> list[tuple[int, int]]:
    """Where each answer's `.qans` span lies in `markup`, its button and what it leads to inside it."""
    out: list[tuple[int, int]] = []
    at = 0
    while (start := markup.find('<span class="qans">', at)) >= 0:
        depth = 0
        for m in _SPAN.finditer(markup, start):
            depth += -1 if m.group(1) else 1
            if not depth:
                out.append((start, m.end()))
                break
        else:
            break
        at = out[-1][1]
    return out


def _label(span: str) -> str:
    m = _ALABEL.search(span)
    return _text(m.group(1)) if m else ""


_RECOMMENDED = re.compile(r"^[ \t]*(?:- )?\*\*Recommended:\*\*[ \t]*(.*)$", re.M)
_HEAD_ENDS = r"(?=[ \t]*(?:$|[—–:.,;(]|- ))"


def _recommended_form(spans: list[str], detail: str) -> str:
    """The form the asking session recommends, by its head, "" for none: a form is never the marked answer, so its
    name opening **Recommended** in the item's `detail` is all that says it."""
    said = m.group(1) if (m := _RECOMMENDED.search(detail)) else ""
    for span in spans:
        head = _label(span).removesuffix("…")
        if "data-form" in span and re.match(re.escape(head) + _HEAD_ENDS, said, re.I):
            return head
    return ""


def recommended_first(markup: str, pick: str | None, detail: str = "") -> tuple[str, str]:
    """An item's row with the explainer's answer `pick` filled and first, none filled where it is None, and *In your
    own words.* beside **Something else…**: `(row, the label the asking session recommends, "" for none)`."""
    spans = _answer_spans(markup)
    if not spans:
        return markup, ""
    asker = ""
    drawn: list[str] = []
    first: list[str] = []
    for a, b in spans:
        span = markup[a:b]
        label = _label(span)
        if re.search(r'class="btn sm answer[^"]* rec\b', span):
            asker = label
            span = re.sub(r'(class="btn sm answer[^"]*?) rec\b', r"\1", span)
        if label.startswith("Something else") and 'class="st alead"' not in span:
            span = span[: -len("</span>")] + _OWN_WORDS + "</span>"
        if pick is not None and label.casefold() == pick.casefold() and not first:
            first.append(span.replace('class="btn sm answer', 'class="btn sm answer rec', 1))
        else:
            drawn.append(span)
    asker = asker or _recommended_form([markup[a:b] for a, b in spans], detail)
    ordered = iter(first + drawn)
    out, at = [], 0
    for a, b in spans:
        out += [markup[at:a], next(ordered)]
        at = b
    out.append(markup[at:])
    return "".join(out), asker


def _explained_row(markup: str, words: Mapping[str, Any], detail: str) -> tuple[str, str, bool]:
    """An explained question's row before it is cut up: `(row, the asker's label, whether a *context* fold is behind
    it)`."""
    markup, asker = recommended_first(markup, words.get("recommend"), detail)
    return markup, asker, _take_context(markup)[0] != markup  # the fold, lazy on the Queue


def _explain_row(new: str, explain: Mapping[str, Any], asker: str, how: str, page: bool) -> tuple[str, str, str]:
    """`(what stands above the answers, the bar, the quiet line under it)` of an explained question."""
    lines = _explain_parts("words", explain["words"], asker)
    after = _explain_parts("links", how, page, explain.get("synopsis"), explain.get("pr"), explain.get("pr_url"))
    return lines, new.replace(_BAR, _BAR.replace("qabar", "qabar qx"), 1), after


def _drop_of(page: bool, line: bool, words: object) -> Any:
    """What `_cut` takes out of a row, None on a card's page."""
    if page:
        return None
    if line:
        return _not_on_line
    return _not_on_explained if words else _not_on_ticket


def _explain_parts(macro: str, *args: Any) -> str:
    return str(getattr(templates.env.get_template("queue_explain.html").module, macro)(*args))


def _page_parts(markup: str, page: bool) -> tuple[str, str, str, str, str]:
    """`(markup, context, full, paths, sentence)`: on the card's page the context is taken out of the row."""
    context = full = paths = sentence = ""
    if page:
        # the question's own sentence names its panel where two are about one entry
        sentence = _text(s.group(1)) if (s := _SENTENCE.search(markup)) else ""
        # the context keeps its row's path links where it is moved to (§4.6, TD-1108)
        paths = " ".join(m.group(0) for m in _PATHS.finditer(markup))
        markup, context, full = _take_context(markup)
    return markup, context, full, paths, sentence


def _has_else_form(bar: str) -> bool:
    """A **Something else…** that opens a form."""
    return any(
        "data-form" in attrs and _text(body).startswith("Something else")
        for attrs, body in (
            (mm.group(2) or "", mm.group(3) or "") for mm in _CONTROL.finditer(bar) if mm.group(1) == "button"
        )
    )


def _lead_lines(pairs: list[tuple[dict[str, str], str, str]], want: str, page: bool, line: bool) -> str:
    """The quiet line of what an answer leads to, drawn above the bar."""
    rec = [i for i, (attrs, _, _) in enumerate(pairs) if "rec" in attrs.get("class", "").split()]
    drawn = drawn_leads(rec, want, len(pairs))
    leads = [(label, c) for i, (_, label, c) in enumerate(pairs) if i in drawn]

    lines = "".join(
        f'<p class="qlead">{html.escape(label.strip(chr(8220) + chr(8221)))}: {html.escape(c.rstrip("."))}.</p>'
        for label, c in leads
        if c and not page and not line  # the page says each consequence beside its button
    )
    return lines


def _proxy(more: list[dict[str, str]], tag: str, attrs: dict[str, str], body: str) -> str:
    """A control hidden in place, named in `more` for the ⋯."""
    label = _text(body)
    if label == "Answer…":
        label = "Answer in your own words…"
    n = str(len(more))
    more.append({"label": label})
    return f'<{tag} data-px="{n}" data-pxl="{html.escape(label)}">{body}</{tag.split()[0]}>'


def _ticket_control(more: list[dict[str, str]], want: str, question: bool, else_form: bool, mm: re.Match[str]) -> str:
    """One control of the bar as the card draws it: kept, filled, hidden behind a proxy, or gone."""
    whole = mm.group(0)
    if whole.startswith("<details"):  # an item's own ⋯: its items become the ticket's proxies
        at = whole.index('<div class="menu"')
        head = whole[len('<details class="more qdots">') : at]

        def menu_item(x: re.Match[str]) -> str:
            raw = x.group(2)
            return _proxy(more, f"{x.group(1)}{_add_class(raw, 'qhid')}", _attrs(raw), x.group(3))

        return '<details class="more qdots qhid">' + head + _CONTROL.sub(menu_item, whole[at:])
    tag, raw, body = mm.group(1), mm.group(2), mm.group(3)
    attrs = _attrs(raw)
    cls = attrs.get("class", "").split()
    label = _text(body)
    if "qstart" in cls:
        if want == "do":
            return f"<{tag}{_add_class(raw, 'primary')}>{body}</{tag}>"
        return whole
    if not question:
        return whole
    answer = "answer" in cls and attrs.get("data-act") != "not-clear" and "qentry" not in cls
    if answer or label == "Done":
        if want == "do" and "rec" in cls:
            raw = raw.replace(" rec", "")
        return f"<{tag}{raw}>{body}</{tag}>"
    if label == "Answer…" and else_form:
        return ""  # no name and no key reaches it
    return _proxy(more, f"{tag}{_add_class(raw, 'qhid')}", attrs, body)


def _ticket_said(mm: re.Match[str]) -> str:
    """The sentence after a drawn control: none on a hidden one, a ⋯, or an answer with its own consequence."""
    if mm.group(1) is None:
        return mm.group(0)
    attrs = _attrs(mm.group(2))
    if "qhid" in attrs.get("class", "").split():
        return mm.group(0)
    if mm.string[mm.end() :].lstrip().startswith('<span class="st alead">'):
        return mm.group(0)
    body = mm.group(3)
    al = re.search(r'<span class="alabel">(.*?)</span>', body, re.S)
    line = _sentence(_text(al.group(1) if al else body), attrs)
    return mm.group(0) + (f'<span class="qbwhat">{html.escape(line)}</span>' if line else "")


def item(
    markup: str,
    want: str = "decide",
    href: str = "",
    page: bool = False,
    line: bool = False,
    explain: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """One drawn item (`inbox_row.html` in card mode) as the ticket card draws it: `html` with its bar in the
    design's order — the item's answers, **Something else…**, **Start session**, **Details** — and every other
    control hidden in place (it keeps its row, its data and its road), and `more`, `{label}` for each, the names the
    ⋯'s mark reads (the browser builds its items from the row's controls, `AO.qTktNames`). A question is an item with
    an answer row; any other keeps its buttons as they are. At most one is filled: the recommended answer, or **Start
    session** on a Do item. The quiet line of what an answer leads to is drawn above the bar. Off the card's page
    (`page`) the row is sent without what the sheet would hide; `line` is a grouped step's, which keeps less.
    `explain` is a question's `{words, pr, pr_url, synopsis}` (§4.9i *The card*): with `words`, they stand above the
    answers, the explainer's answer filled and first, each consequence beside its button and no **Details**; with
    none, one quiet line says a session has the question."""
    markup = str(markup)  # a Markup would escape every plain string joined to it
    msg = m.group(1) if (m := _MSG.search(markup)) else ""
    words, asker, behind = None, "", False
    if explain and explain.get("words") and _bar_span(markup):
        words = explain["words"]
        markup, asker, behind = _explained_row(markup, words, str(explain.get("detail") or ""))
    markup, context, full, paths, sentence = _page_parts(markup, page)
    span = _bar_span(markup)
    more: list[dict[str, str]] = []
    drop = _drop_of(page, line, words)
    out = {
        "more": more,
        "msg": msg,
        "context": Markup(context),
        "full": Markup(full),
        "paths": Markup(paths),
        "sentence": sentence,
        "explained": bool(words),
    }
    if span is None:
        return {"html": Markup(_cut(markup, drop) if drop else markup), **out}
    a, b = span
    bar = markup[a:b]
    question = 'class="row gap wrap sugg qanswers"' in bar
    else_form = _has_else_form(bar)
    pairs = [(_attrs(x.group(1)), _text(x.group(2)), _text(x.group(3))) for x in _QANS.finditer(bar)]
    new = _CONTROL.sub(partial(_ticket_control, more, want, question, else_form), bar)
    if page:
        new = _CONTROL.sub(_ticket_said, new)
    if href and not words:
        link = f'<a class="btn sm ghost qdetails" href="{html.escape(href)}" data-cardhref>Details</a>'
        at = new.find('<span class="row gap qabarright">')
        new = new[:at] + link + new[at:] if at >= 0 else new + link
    lines, after = _lead_lines(pairs, want, page, line), ""
    if explain and words:
        how = f"{'' if page else href}#how-{msg}" if behind else ""
        lines, new, after = _explain_row(new, explain, asker, how, page)
    elif explain:
        lines = _explain_parts("waiting") + lines
    end = markup.index("</div>", b) + len("</div>")  # the bar's own end
    row = markup[:a] + lines + new + markup[b:end] + after + markup[end:]
    return {"html": Markup(_cut(row, drop) if drop else row), **out}


def _not_on_explained(name: str, cls: list[str], attrs: Mapping[str, str], parent: list[str]) -> bool:
    """What an explained question's row does not show: the ticket's, but what each answer leads to (§4.9i *The
    card*)."""
    return "alead" not in cls and _not_on_ticket(name, cls, attrs, parent)


def step_of(c: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """A kept card's one step (§4.5 screen 12 *The grouped steps*, TD-3497): its only item for the person, where that is
    one board line of kind `act`, or a moved repo's entry whose need is a `step` that is no look (TD-4092); else None.
    A note that asks nothing (*Read*) is no item for the person; an item *with you* or answered, which the card draws,
    is one."""
    w = c.get("wants") or {}
    items = [*(w.get("decide") or ()), *(w.get("do") or ())]
    if c.get("group") != "kept" or len(items) != 1 or w.get("with_you") or w.get("answered"):
        return None
    m = items[0]
    act = str(m.get("item") or "").startswith("board:") and str(m.get("board_kind") or "").lower() == "act"
    return m if act or m.get("step") else None


def _open_step(c: Mapping[str, Any]) -> bool:
    """An open Up next card the box takes (§4.5 screen 12 *The grouped steps*, TD-4092): its one item a moved repo's
    step on its own top entry, and no other open entry on it."""
    top = c.get("top") or {}
    if c.get("group") != "up_next" or top.get("archived") or not all(r.get("archived") for r in c.get("rows") or ()):
        return False
    m = step_of({**c, "group": "kept"})
    return m is not None and bool(m.get("step")) and m.get("on_row") == top.get("qid")


def _repo_of_card(c: Mapping[str, Any]) -> str:
    return str((c.get("top") or {}).get("repo") or "")


def gather_steps(view: dict[str, Any]) -> dict[str, Any]:
    """`queue_view`'s answer for the Queue page, a moved repo's open step cards moved from Up next to the kept cards
    where their repo has `STEPS_AT` or more lines for the box, the kept cards' counted (§4.5 screen 12 *The grouped
    steps*, TD-4092). They leave Up next's count and order. A card's own page does not ask: it draws the open card."""
    up = view.get("up_next") or []
    found = [c for c in up if _open_step(c)]
    if not found:
        return view
    kept = view.get("kept") or []
    lines = Counter(map(_repo_of_card, [*found, *(c for c in kept if step_of(c) is not None)]))
    take = {str(c["id"]) for c in found if lines[_repo_of_card(c)] >= STEPS_AT}
    if not take:
        return view
    return {
        **view,
        "kept": [*kept, *({**c, "group": "kept"} for c in up if str(c["id"]) in take)],
        "up_next": [c for c in up if str(c["id"]) not in take],
        "upnext": [i for i in view["upnext"] if i not in take],
        "uprank": [i for i in view["uprank"] if i not in take],
        "n": {**view["n"], "up_next": view["n"]["up_next"] - len(take)},
    }


def kept_drawn(cards: Any) -> list[dict[str, Any]]:
    """The kept cards as *Recently completed* draws them: a `{steps}` for each repo with `STEPS_AT` or more cards
    `step_of` takes, drawn first, then every other card as `{card}`, in the order given. `steps` is `{repo, n, lines,
    items, ref, open}` — `lines` the cards, each with its step (`m`), highest priority first, then oldest by its entry's
    close; `items` the `{card, item}` the **Start session** sends, one for each line, the folded among them; `ref` the
    first line's entry, which it starts on; `open` whether any line's entry is open. Every card stays one card to the
    picks and the find."""
    cards = list(cards or ())
    by: dict[str, list[dict[str, Any]]] = {}
    for c in cards:
        if (m := step_of(c)) is not None:
            by.setdefault(_repo_of_card(c), []).append({"c": c, "m": m})

    def order(x: dict[str, Any]) -> tuple[int, str, str]:
        top = x["c"].get("top") or {}
        return (_RANK.get(str(top.get("priority") or "").lower(), 3), str(x["c"].get("closed") or ""), x["c"]["id"])

    out: list[dict[str, Any]] = []
    grouped: set[str] = set()
    for repo, got in by.items():
        if not repo or len(got) < STEPS_AT:
            continue
        lines = sorted(got, key=order)
        grouped |= {str(x["c"]["id"]) for x in lines}
        first = lines[0]["c"]
        out.append(
            {
                "steps": {
                    "repo": repo,
                    "n": len(lines),
                    "lines": lines,
                    "items": [{"card": x["c"]["id"], "item": x["m"]["item"]} for x in lines],
                    "ref": str((first.get("top") or {}).get("id") or ""),
                    "open": any(not (x["c"].get("top") or {}).get("archived") for x in lines),
                }
            }
        )
    return [*out, *({"card": c} for c in cards if str(c["id"]) not in grouped)]


templates.env.globals["ticket_view"] = view
templates.env.globals["ticket_item"] = item
