"""The Queue's **Entries to review** (design §4.9f *Entries to review*, §4.5a *Queue page, Entries to review*;
TD-3639): the home's `intake` reading shaped into plain records, *A card that names no entry*. Pure: it reads nothing
of a ledger and writes nothing. `queue_review.html` draws the section, `plain_card.html` each card."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from typing import Any

from sessionorc import entryid, intake
from sessionorc.agent_sorter import NO_LOGIN
from sessionorc.instants import instant

SORTING_QUIET = timedelta(minutes=2)  # a note is drawn under *Not sorted yet* after this, unsorted
EARLIER = timedelta(days=intake.KEEP_DAYS)
NO_PERSONAL_Q = "No project fits this. Where should it be kept?"
STILL_SORTING = "still being sorted"
TYPE_WORDS = {"debt": "Bug", "feature": "Feature"}


def view(reading: Mapping[str, Any], now: datetime, titles: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The section: `groups` of records (`ready`, `clarify`, `unsorted`), `left` of `of`, how many notes are
    `sorting`, `approve` (the parts **Approve all** takes), `earlier` and the `repos` **Goes to** offers."""
    groups: dict[str, list[dict[str, Any]]] = {"ready": [], "clarify": [], "unsorted": []}
    personal = bool(reading.get("personal"))
    sorting, of = 0, 0
    for note in reading.get("notes") or ():
        cards = 0
        for p in note["parts"]:
            if p["state"] in intake.DONE:
                continue
            if p["state"] == "whole":
                if _quiet(note, now):
                    sorting += 1
                    continue
                got = ("unsorted", _whole(note, p))
            else:
                got = _part(note, p, personal, now, titles or {})
            groups[got[0]].append(got[1])
            cards += 1
        if cards:
            of += len(note["parts"])
    left = sum(len(g) for g in groups.values())
    approve = [r["part"] for r in groups["ready"] if r["approvable"]]
    return {
        "groups": groups,
        "left": left,
        "of": of,
        "sorting": sorting,
        "approve": approve,
        "earlier": _earlier(reading, now),
        "repos": [*(reading.get("repos") or ()), *([intake.PERSONAL] if personal else [])],
        "unreadable": list(reading.get("unreadable") or ()),
    }


def asked(reading: Mapping[str, Any]) -> frozenset[str]:
    """The entries the section's parts ask *Is this TD-214?* about: the only ones it names a title of (§4.5
    *Responsiveness*, *The Queue's own time* item 6, TD-4892)."""
    parts = (p for note in reading.get("notes") or () for p in note["parts"])
    return frozenset(str(p["seen"]) for p in parts if p["state"] == "clarify" and p.get("seen"))


def titles(queue: Any, wanted: Collection[str]) -> dict[str, str]:
    """The title of each entry in `wanted`, by its `<repo>#<id>`, as the Queue reading carries it: best-effort, an
    entry no card holds is its id alone. The reading is some 180,000 values, so nothing is walked for no `wanted`, and
    the one walk ends when it has them all."""
    return _search(queue, frozenset(wanted)) if wanted else {}


def _search(queue: Any, wanted: frozenset[str]) -> dict[str, str]:
    out: dict[str, str] = {}

    def walk(v: Any) -> bool:  # True once every wanted title is found
        if isinstance(v, Mapping):
            q, t = v.get("qid"), v.get("title")
            if q and isinstance(t, str) and t and str(q) in wanted:
                out.setdefault(str(q), t)
                if len(out) == len(wanted):
                    return True
            return any(walk(x) for x in v.values())
        return isinstance(v, list) and any(walk(x) for x in v)

    walk(queue)
    return out


def _since(value: Any, now: datetime) -> timedelta:
    at = instant(value)
    return now - at if at is not None else SORTING_QUIET


def _quiet(note: Mapping[str, Any], now: datetime) -> bool:
    """Whether a note not yet sorted is still only counted: under two minutes, and nothing says it cannot run."""
    if note.get("state") == "unsorted" or str(note.get("why") or "") == NO_LOGIN:
        return False
    return _since(note.get("since") or note.get("at"), now) < SORTING_QUIET


def _sentence(why: str) -> str:
    why = why.strip()
    return why[:1].upper() + why[1:] + ("" if why[-1:] in ".?!" else ".")


def _place_word(place: str) -> str:
    return "Personal" if place == intake.PERSONAL else place


def _record(note: Mapping[str, Any], p: Mapping[str, Any], **more: Any) -> dict[str, Any]:
    """One card's plain record: block, title, line, words, question, answers and controls."""
    return {
        "key": f"intake:{p['id']}",
        "part": p["id"],
        "block": {"word": "", "sub": "", "css": "you"},
        "title": p["title"],
        "type": "",
        "priority": p.get("priority") or "medium",
        "sent_back": "",
        "notes": [],  # each `{text, href, bad}`
        "words": p["words"],
        "question": None,  # `{text, href, link}`
        "answers": [],
        "controls": [],
        "approvable": False,
        "kind": p.get("type") or "debt",  # what **Start session** opens it as
        "fix": None,  # what **Fix it** opens with: `{place, whose, words, full}`
        "busy": "",
        **more,
    }


def _control(label: str, rv: str, *, filled: bool = False, held: bool = True, **more: Any) -> dict[str, Any]:
    """A button: `held` sends by *After an answer*; `held=False` is the section's own press; `rv` `open-…` opens a
    box and `session` starts one."""
    said = {"label": label, "rv": rv, "filled": filled, "held": held}
    return {**said, "disabled": False, "pick": None, "drops": False, **more}


def _fix(**more: Any) -> dict[str, Any]:
    return _control("Fix it", "open-fix", held=False, **more)


def _drop() -> dict[str, Any]:
    return _control("Drop it", "drop")


def _start(filled: bool = False) -> dict[str, Any]:
    return _control("Start session", "session", filled=filled, held=False)


def _why_notes(why: str) -> list[dict[str, Any]]:
    """Why a note waits to be sorted, the built-in seats' page linked where no login can run the sorting."""
    if why == NO_LOGIN:
        return [{"text": _sentence(why), "href": "/builtins", "bad": False}]
    return [{"text": _sentence(why or STILL_SORTING), "href": "", "bad": False}]


def _whole(note: Mapping[str, Any], p: Mapping[str, Any]) -> dict[str, Any]:
    unsorted = note.get("state") == "unsorted"
    return _record(
        note,
        p,
        block={"word": "Not sorted", "sub": "", "css": "you"},
        sent_back=_sent_back(note),
        notes=_why_notes(str(note.get("why") or "")),
        controls=[
            _control("Sort again", "sort_again", held=False, filled=unsorted, disabled=not unsorted),
            _fix(),
            _drop(),
            _start(),
        ],
        fix={"place": "", "whose": "", "words": "", "full": False},
    )


def _block(p: Mapping[str, Any], personal: bool) -> dict[str, str]:
    place = str(p.get("place") or "")
    if place == intake.PERSONAL and personal:
        return {"word": "Personal", "sub": "", "css": "you"}
    if place and place != intake.PERSONAL:
        return {"word": place, "sub": "yours" if p.get("whose") == "you" else "for the team", "css": "you"}
    maybe = str(p.get("maybe") or "")
    return {"word": "Not sure", "sub": f"maybe {_place_word(maybe)}" if maybe else "", "css": "you"}


def _sent_back(note: Mapping[str, Any]) -> str:
    """The line of a part a techlead sent back (§4.9f *What does not belong comes back*). The project it names is the
    techlead's `--looks`, the note's place: never the part's, which the sorting or the person may have set."""
    back = note.get("back")
    if note.get("source") != "back" or not isinstance(back, Mapping) or not (repo := str(back.get("repo") or "")):
        return ""
    looks = str(note.get("place") or "")
    said = f"it is {looks}'s" if looks else f"it is not {repo}'s"
    why = str(back.get("why") or "").rstrip(".")
    return f"You sent this to {repo}. Its techlead says {said}{f': {why}' if why else ''}."


def _part(  # noqa: C901 — TD-3721
    note: Mapping[str, Any], p: Mapping[str, Any], personal: bool, now: datetime, titles: Mapping[str, str]
) -> tuple[str, dict[str, Any]]:
    """One sorted part's group and record."""
    state = p["state"]
    place = str(p.get("place") or "")
    no_personal = place == intake.PERSONAL and not personal
    stood = p.get("was") if state in ("rereading", "sending") else state
    asks = stood == "clarify" or no_personal
    group = "clarify" if asks else "ready"
    r = _record(note, p, block=_block(p, personal), sent_back=_sent_back(note))
    if p.get("whose") != "you" and place != intake.PERSONAL:  # none on a Personal part, or one that is the person's
        r["type"] = TYPE_WORDS.get(str(p.get("type") or ""), "")
    if p.get("away"):
        line = f"Its team runs on {p['away']} and cannot see the picture. Say what it shows."
        r["notes"].append({"text": line, "href": "", "bad": False})
    fix_place = {"place": "" if no_personal else place, "whose": p.get("whose") or "team", "words": "", "full": True}
    why = str(p.get("why") or "")
    unfiled = state == "failed" and not no_personal  # a Personal entry whose push has not landed (§4.9f)
    if why and state != "rereading" and not (state == "failed" and no_personal):
        # on a part being read again it is why it still waits, below
        lead = "Not filed yet" if unfiled else "Not handed over"
        text = why if why.startswith("Your change could not be read") else f"{lead}: {why}"
        r["notes"].append({"text": _sentence(text), "href": "", "bad": True})
        if text == why and p.get("added"):
            fix_place["words"] = p["added"][-1]  # **Fix it** opens with what the person had written
    r["fix"] = fix_place
    if state == "sending":
        r["busy"] = "Being sent"
        r["fix"] = None
        return group, r
    if state == "rereading":
        r["busy"] = "Being read again"
        if _since(p.get("asked_at"), now) >= SORTING_QUIET:
            r["notes"].extend(_why_notes(why))
        r["fix"] = {"place": fix_place["place"], "whose": "", "words": "", "full": False}
        r["controls"] = [_drop(), _fix()]
        return group, r
    no_techlead = str(p.get("no_techlead") or "")
    if no_techlead:
        r["notes"].append({"text": no_techlead, "href": "", "bad": False})
    rest = [_fix(), _drop(), _start()]
    # whether the place would take the part, as the home asks at the press: a techlead, or Personal where one is set
    takes = personal if place == intake.PERSONAL else bool(p.get("techlead"))
    if stood == "clarify" and p.get("seen"):
        _asks_seen(r, p, titles, takes)
        r["controls"] = rest
    elif stood == "clarify":
        r["question"] = {"text": p.get("question") or "", "href": "", "link": ""}
        r["answers"] = _answers(p, takes)
        r["controls"] = rest
    elif no_personal:
        r["question"] = {"text": NO_PERSONAL_Q, "href": "", "link": ""}
        r["controls"] = [_control("Set up Personal…", "setup-personal", filled=True, held=False), *rest]
    elif unfiled:  # ledgerboard's own refusal would be met again by the same words: Fix it is the way on
        again = _control("Try again", "try_again", filled=not p.get("refused"), held=False)
        r["controls"] = [again, _fix(filled=bool(p.get("refused"))), _drop(), _start()]
    elif no_techlead:
        r["controls"] = [_start(filled=True), _fix(), _drop()]
    elif place:
        r["approvable"] = True
        r["controls"] = [_control("Approve", "approve", filled=True), *rest]
    else:
        r["controls"] = rest
    if any(a["drops"] for a in r["answers"]):  # the answer stands, never a second button that drops (§4.9f, TD-4113)
        r["controls"] = [c for c in r["controls"] if c["rv"] != "drop"]
    return group, r


def _asks_seen(r: dict[str, Any], p: Mapping[str, Any], titles: Mapping[str, str], takes: bool) -> None:
    """*Is this TD-214?*, asked by the home before the part's own question."""
    seen = str(p["seen"])
    shown = entryid.show(seen, own=p.get("place"))
    title = titles.get(seen)
    r["question"] = {
        "text": "Is this ",
        "link": f"{shown}, “{title}”" if title else shown,
        "href": f"/queue#{seen.replace('#', '%23')}",
    }
    r["answers"] = [_control("Yes, drop it", "seen", choice="drop", drops=True)]
    if p.get("place") and not p.get("question") and takes:
        r["answers"].append(_control("No, send it", "seen", choice="send"))
    elif p.get("question") or not takes:
        # sends nothing, so it is not held
        r["answers"].append(_control("No, it is new", "seen", choice="new", held=False))


def _answers(p: Mapping[str, Any], takes: bool) -> list[dict[str, Any]]:
    """The part's own question's answers: `as_is` only where the place would take it (`takes`; §4.9f *A place with
    no techlead*, *With none set*), and a `words` answer opens its box."""
    out: list[dict[str, Any]] = []
    kinds: list[str] = []
    for i, a in enumerate(p.get("answers") or ()):
        kind = a.get("kind")
        if kind == "as_is" and not takes:
            continue
        kinds.append(kind)
        if kind == "words":
            out.append(_control(a.get("label") or "Answer…", "open-answer", held=False))
        else:
            out.append(_control(a.get("label") or "", "answer", pick=i, drops=kind == "drop"))
    # the one answer that carries the part on is filled; where two do, the person picks and none is
    onward = [c for c, kind in zip(out, kinds, strict=True) if kind not in ("as_is", "drop")]
    if len(onward) == 1:
        onward[0]["filled"] = True
    return out


def _earlier(reading: Mapping[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Every part of the last 14 days with its words and what became of it, newest first."""
    out: list[dict[str, Any]] = []
    for note in reading.get("notes") or ():
        for p in note["parts"]:
            state = p["state"]
            if state in intake.DONE and _since(p.get("done_at") or note.get("at"), now) > EARLIER:
                continue
            href, link = "", ""
            if state == "sent":
                said = f"Sent to {_place_word(p.get('place') or '')}"
                href, link = (f"/inbox/{p['ask']}", "the hand-off") if p.get("ask") else ("", "")
            elif state == "filed":
                said, link = f"Filed in {_place_word(p.get('place') or '')}", str(p.get("entry") or "")
            elif state == "session":
                said = "With you in a session"
                href, link = (f"/focus/{p['session']}", "the session") if p.get("session") else ("", "")
            elif state == "dropped":
                said = "Dropped"
            elif state == "whole" and note.get("state") != "unsorted":
                said = "Being sorted"
            else:
                said = "Waiting here"
            out.append(
                {
                    "part": p["id"],
                    "said": said,
                    "title": p["title"],
                    "words": p["words"],
                    "href": href,
                    "link": link,
                    "back": state in ("dropped", "session"),
                }
            )
    return out[::-1]
