"""What needs the person and is on no entry's card: the Queue's **Alerts** and **Also for you** (design §4.5d *Where
each thing goes*, *Alerts and Also for you*; TD-3902). The Inbox's rows (`inbox.inbox_sections`) are the one source:
this module says which `home` each is drawn in, and reads those rows into the sections' cards and the promote line."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any

from sessionorc.instants import instant
from sessionorc.models import entry_open

from .common import _left, said_text, short_date
from .queue import DIRECTOR_PICK, _find_word, _finds, director_needs, want_of

CARD = "card"  # drawn on its entry's Queue card
ALERTS = "alerts"
ALSO = "also"
NOTES = "notes"

# The kinds that are alerts wherever no card holds them (§4.5d *Where each thing goes*), written once beside the
# block's words: every kind a phone is told of (§4.10 *What is told*) is one of these or a split one.
ALERT_KINDS = frozenset(
    (
        *("permission", "question", "needs", "ask", "blocked", "alarm", "alarm_host"),
        *("disk_low", "memory_low", "left_behind", "room_wait", "killed", "ci_not_run"),
    )
)
# a restart the home could not make is an alert only while in the home's `stops` (§4.5d *The row's kind*)
SPLIT_KINDS = frozenset(("restart",))

# the block's words (§4.5d *The block's words*): one for every kind the two sections can hold
BLOCK_WORDS = {
    "permission": "Permission",
    "question": "Question",
    "ask": "Question",
    "needs": "Needs you",
    "blocked": "Blocked",
    "alarm": "Identity",
    "alarm_host": "Identity",
    "disk_low": "Disk space",
    "memory_low": "Memory",
    "left_behind": "Left running",
    "room_wait": "No room",
    "killed": "Killed",
    "ci_not_run": "CI",
    "restart": "Restart",
    "stalled": "Stalled",
    "limited": "Limited",
    "unpushed": "Not pushed",
    "idle_open": "Idle",
    "held_mail": "Mail waits",
    "cadence": "Check failed",
    "held": "Merge",
    "red_pr": "Pull request",
    "fork_pr": "Pull request",
    "login_pr": "Pull request",
    "promote": "Go live",
    "steer": "Says it will",
    "notice": "Stopped",
    "stuck": "Stuck",
    "answered": "Answered",
    "digest": "Digest",
    "act": "Done for you",
    "prefs": "Preferences",
    "board": "Board",
}

ALSO_SHOWN = 3  # Also for you draws three, then *+n more*
PART_END = "<!--/qneeds-->"  # where `queue_needs.html` ends in the Queue's part, which the page splits there


def row_key(key: str) -> str:
    """The key of a `?row=` link as the page keys its rows (`AO.rowOfKey`): `<sid>|<kind>` reads `<sid>:<kind>`."""
    k = key.strip()
    return k if not k or k.startswith("work:") else k.replace("|", ":", 1)


def landing(sections: Mapping[str, Any], key: str) -> tuple[str, Mapping[str, Any] | None]:
    """Where `/queue?row=<key>` lands (§4.5d *The links move with the rows*), with the row: `here`, a row of *Alerts*
    or *Also for you* or a promote's line; `card`, one now on a card; `notes`, one of the Notes page's; `gone`, no row
    of that key that still stands. A board row answers to its own `board:<key>` too (§4.5d *A row has an address*)."""
    for sec, rows in sections.items():
        if not isinstance(rows, list):
            continue
        e = next((x for x in rows if isinstance(x, Mapping) and key in (x.get("id"), x.get("key"))), None)
        if e is None:
            continue
        if e.get("home") == CARD:
            return "card", e
        if on_queue_page(e):
            return "here", e
        if e.get("home") == NOTES and sec != "snoozed":
            return "notes", e
    return "gone", None


def kind_of(e: Mapping[str, Any]) -> str:
    """The kind a row is for these sections (a key of `BLOCK_WORDS`), "" for one neither section holds."""
    row = str(e.get("row") or "")
    if row.startswith("cadence:"):
        return "cadence"
    if row:
        return row if row in BLOCK_WORDS else ""
    if e.get("shows") in ("digest", "act") and director_needs(e):
        return str(e["shows"])
    outcome = e.get("outcome")
    if e.get("handed_row"):  # an entry the person handed a session (§4.10 *An entry handed to a seat*)
        return "blocked" if isinstance(outcome, Mapping) and outcome.get("state") == "blocked" else "stuck"
    if isinstance(outcome, Mapping) and outcome.get("state") == "blocked" and not outcome.get("replied"):
        return "blocked"
    if e.get("kind") == "ask" and entry_open(dict(e)):
        return "ask"
    if e.get("owes"):
        return "answered"
    if e.get("kind") == "steer":
        return "steer"
    return ""


def restart_key(e: Mapping[str, Any]) -> str:
    """A restart row's key as its `?row=` link carries it (`<sid>|restart`), read back to the row's own (`<sid>:…`)."""
    return f"{e.get('sid') or ''}|restart"


def is_alert(e: Mapping[str, Any], stops: Collection[str] | None) -> bool:
    """Whether a row that needs the person is under **Alerts** (§4.5d *The row's kind says which are alerts*). `stops`
    None, a home older than the page, puts a restart under Alerts: nothing is hidden."""
    kind = kind_of(e)
    if kind in SPLIT_KINDS:
        if stops is None:
            return True
        return bool({restart_key(e), f"{e.get('sid') or ''}:restart"} & set(stops))
    return kind in ALERT_KINDS


def _reads_only(e: Mapping[str, Any]) -> bool:
    """A `watch` or `fyi` board item: it needs nobody (§4.5d *Where each thing goes*)."""
    return e.get("row") == "board" and str(e.get("kind") or "").lower() in ("watch", "fyi")


def place(out: dict[str, list[dict[str, Any]]], stops: Collection[str] | None) -> None:
    """Give every row its `home`: `card` (`queue.item_home` put it there), else `alerts`, `also` or `notes`. A due
    `watch` or `fyi` board item on no card moves to *FYI* (§4.5d *Between this build and TD-3904*)."""
    moved = [e for e in out["needs"] if e.get("home") != CARD and _reads_only(e)]
    if moved:
        out["needs"][:] = [e for e in out["needs"] if not (e.get("home") != CARD and _reads_only(e))]
        out["fyi"][:0] = moved
    for section, rows in out.items():
        for e in rows:
            if e.get("home") == CARD:
                continue
            if section in ("needs", "steering"):
                e["home"] = ALERTS if is_alert(e, stops) else ALSO
            elif section == "snoozed":
                e["home"] = _snoozed_home(e, stops)
            else:
                e["home"] = NOTES


def _snoozed_home(e: Mapping[str, Any], stops: Collection[str] | None) -> str:
    """A snoozed row's home: the section it would be in (§4.5d *Where each thing goes*, *A snoozed row*), `notes`
    for one that needs nobody (a note set aside, a promote the policy will make, a `watch` item)."""
    if e.get("fyi") or _reads_only(e) or e.get("waiting"):
        return NOTES
    if not e.get("row") and not kind_of(e):
        return NOTES
    return ALERTS if is_alert(e, stops) else ALSO


def on_inbox_page(e: Mapping[str, Any]) -> bool:
    """Whether the Inbox page still draws a row (§4.5d *Between this build and TD-3904*): none a card holds, none the
    Queue's two sections hold, and no promote row, which is the promote line's where it is *FYI*."""
    return e.get("home") not in (CARD, ALERTS, ALSO) and e.get("row") != "promote"


def inbox_snoozed(sections: Mapping[str, Any]) -> int:
    """The Inbox's *Snoozed (n)*: the rows its fold draws, none of the Queue's (§4.5d *Between this build and
    TD-3904*)."""
    return sum(1 for e in sections.get("snoozed") or () if on_inbox_page(e))


def on_queue_page(e: Mapping[str, Any]) -> bool:
    """Whether the Queue page draws a row: on a card, in *Alerts* or *Also for you*, or as a promote line (which the
    Queue re-reads on, so its `rev` moves with it)."""
    return e.get("home") in (CARD, ALERTS, ALSO) or e.get("row") == "promote"


def counted(e: Mapping[str, Any]) -> bool:
    """Whether a *Needs you* row counts (§4.4 *A question whose entry only waits is asked early*, TD-2172)."""
    return not (e.get("early") and e.get("row") == "board")


def _clock(e: Mapping[str, Any]) -> datetime | None:
    return instant(e.get("deadline") or e.get("bound"))


def _at(e: Mapping[str, Any]) -> float:
    got = instant(e.get("at"))
    return got.timestamp() if got else 0.0


def _alert_order(item: tuple[str, Mapping[str, Any]]) -> tuple[Any, ...]:
    """Alerts: what is on a clock first, soonest first, then oldest first."""
    e = item[1]
    clock = _clock(e)
    return (0, clock.timestamp(), "") if clock else (1, _at(e), str(e.get("id") or ""))


def _also_order(item: tuple[str, Mapping[str, Any]]) -> tuple[Any, ...]:
    """Also for you: what counts before what does not; among those that count, what is on a clock, soonest first, then
    newest first; then the uncounted, the soonest to lapse first."""
    section, e = item
    clock = _clock(e)
    at = clock.timestamp() if clock else 0.0
    late = 0 if section != "steering" and counted(e) else 1
    return (late, 0, at) if clock else (late, 1, -_at(e))


def block_sub(e: Mapping[str, Any], now: datetime) -> dict[str, str]:
    """The block's second line, the first there is: the time left on a clock, `<repo> #<n>`, the session (a link to its
    Focus), the team, the repo, the host."""
    if clock := _clock(e):
        return {"text": f"{_left(clock.strftime('%Y-%m-%dT%H:%M:%SZ'), now)} left", "href": ""}
    repo = str(e.get("text_repo") or e.get("repo_name") or e.get("repo") or "")
    if isinstance(e.get("pr"), int):
        return {"text": f"{repo} #{e['pr']}".strip(), "href": ""}
    sid = str(e.get("sid") or "")
    state_of_session = e.get("row") and sid and ":" not in sid and not sid.startswith("promote:")
    if state_of_session and e.get("state"):
        return {"text": str(e.get("name") or sid), "href": f"/focus/{sid}"}
    if e.get("from_open"):
        return {"text": str(e.get("from_name") or e.get("from")), "href": f"/focus/{e['from_open']}"}
    if not e.get("row") and e.get("from"):
        return {"text": str(e.get("from_name") or e["from"]), "href": ""}
    return {"text": str(e.get("team") or repo or e.get("host") or ""), "href": ""}


def card_rows(sections: Mapping[str, Any]) -> dict[str, list[tuple[str, Mapping[str, Any]]]]:
    """The two sections' rows with the Inbox section each came from, in drawing order; and the snoozed ones of each."""
    got: dict[str, list[tuple[str, Mapping[str, Any]]]] = {ALERTS: [], ALSO: [], "snoozed": []}
    for section in ("needs", "steering", "snoozed"):
        for e in sections.get(section) or ():
            home = e.get("home")
            if home in (ALERTS, ALSO):
                got["snoozed" if section == "snoozed" else home].append((section, e))
    got[ALERTS].sort(key=_alert_order)
    got[ALSO].sort(key=_also_order)
    return got


def record(
    section: str,
    e: Mapping[str, Any],
    now: datetime,
    *,
    find: str = "",
    repo: str = "",
    teams: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """One card of a section as the template draws it: its block, whether it counts, and the row the Inbox's renderer
    draws inside it (with the card shape's `want`, so a Decide or a Do item is drawn whole)."""
    kind = kind_of(e)
    home = str(e.get("home") or ALERTS)
    want = want_of(e, section)
    return {
        "home": home,
        "find": find,
        "repos": row_repos(e, repo, teams or {}),
        "director": bool(e.get("director")),
        "off": False,
        "over": False,
        "key": str(e.get("id") or ""),
        "section": section,
        "e": {**e, "want": want if want == "decide" else "do"},
        "kind": kind,
        "word": BLOCK_WORDS.get(kind, ""),
        "sub": block_sub(e, now),
        "css": "stalled" if home == ALERTS else "you",
        "counted": section == "needs" and counted(e),
        "snoozed_until": str(e.get("snoozed_until") or ""),
    }


def promote_rows_fyi(sections: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The promote rows that need nobody today (§4.5d *The promote line*), in repo order: a snooze set on one before
    this build does nothing to the line, so the snoozed are read too."""
    got = [
        e
        for section in ("fyi", "snoozed")
        for e in sections.get(section) or ()
        if e.get("row") == "promote" and e.get("fyi")
    ]
    return sorted(got, key=lambda e: str(e.get("repo") or ""))


def promote_line(e: Mapping[str, Any]) -> dict[str, Any] | None:
    """One promote line from a promote row that is *FYI* (§4.5d *The promote line*): the row's whole sentence with the
    passed commit written with its subject, why the last one failed, *not now*, the buttons, and the block. None for
    the run in flight under `auto`, which draws no row today."""
    repo = str(e.get("repo") or "")
    parts = list(e.get("line_parts") or [e.get("text") or ""])
    for label, why in (("live unknown", e.get("live_why")), ("checks", e.get("checks_why"))):
        if why:
            parts.append(f" — {label}: {why}")
    failed = e.get("failed") or None
    flight = e.get("inflight") or None
    green = e.get("green") or None
    ahead = e.get("ahead")
    line: dict[str, Any] = {
        "repo": repo,
        "qid": f"promote-{repo}",
        "parts": parts,
        "failed": failed,
        "unmet": None if failed or flight else (e.get("unmet") or {}).get("text"),
        "flight": flight,
        "green": green,
        "button": "" if flight else "now" if e.get("auto_row") else "promote",
    }
    if flight:
        line["block"] = {"css": "done", "word": "Going live", "sub": str(flight.get("sha") or "")[:7]}
    elif green:
        line["block"] = {"css": "done", "word": str(e.get("ready") or ""), "sub": "ready to go live"}
    elif e.get("by_hand"):
        line["block"] = {"css": "open", "word": "Not tagged", "sub": "installed by hand"}
    elif not e.get("main"):
        line["block"] = {"css": "open", "word": "Not known", "sub": "main cannot be read"}
    else:
        line["block"] = {"css": "open", "word": str(ahead if isinstance(ahead, int) else ""), "sub": "not live yet"}
    line["text"] = said_text(parts)
    line["find"] = f"{repo} {line['text']}".lower()
    line["repos"], line["off"] = [repo], False
    return line


def promote_lines(sections: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Recently completed's promote lines (§4.5a *Queue page, Recently completed: promote line*; TD-3902): one per repo
    whose promote row needs nobody, in repo-name order, made from the rows and so drawn with no Queue reading."""
    return [line for e in promote_rows_fyi(sections) if (line := promote_line(e)) is not None]


def pick(
    cards: Collection[dict[str, Any]],
    lines: Collection[dict[str, Any]],
    picks: Mapping[str, Any],
    teams: Mapping[str, str],
) -> dict[str, Any]:
    """What the Queue's chips, find and **Needs you** hide of the two sections and the promote lines (§4.5d *The
    filters*, §4.5 screen 12 *What each count and line follows*): nothing hides an alert; Also for you answers the chips
    by its row's repo or its team's and the find by its words, and **Needs you** keeps it; a promote line answers all
    three. `teams` is `{team: repo}`; each record is marked `off`, and `hidden` is how many counted rows of Also for
    you the chips alone hide."""
    chosen = picks.get("team") or ()
    repos = {teams.get(t, t) for t in chosen if t != DIRECTOR_PICK} - {""} or ({"\0"} if chosen else set())
    director = DIRECTOR_PICK in chosen
    words = [_find_word(w) for w in str(picks.get("find") or "").split()]

    def by_chips(c: Mapping[str, Any]) -> bool:
        return not repos or bool(repos & set(c.get("repos") or ())) or (director and bool(c.get("director")))

    def by_find(c: Mapping[str, Any]) -> bool:
        return all(_finds(w, str(c.get("find") or "")) for w in words)

    hidden = 0
    for c in cards:
        if c["home"] == ALERTS:
            c["off"] = False
            continue
        c["off"] = not (by_chips(c) and by_find(c))
        hidden += not by_chips(c) and bool(c["counted"]) and not c["snoozed_until"]
    for line in lines:
        line["off"] = bool(picks.get("filter")) or not (by_chips(line) and by_find(line))
    shown = [c for c in cards if c["home"] == ALSO and not c["off"] and not c["snoozed_until"]]
    for n, c in enumerate(shown):
        c["over"] = n >= ALSO_SHOWN
    return {"hidden": hidden, "more": max(0, len(shown) - ALSO_SHOWN)}


def back_words(cards: Collection[Mapping[str, Any]]) -> str:
    """*1 snoozed, back Dec 27*: the count, and the earliest day one comes back."""
    days = sorted(c["snoozed_until"] for c in cards if c["snoozed_until"])
    got = instant(days[0]) if days else None
    when = f", back {short_date(got.astimezone().date())}" if got else ""
    return f"{len(cards)} snoozed{when}"


def row_repos(e: Mapping[str, Any], repo: str, teams: Mapping[str, str]) -> list[str]:
    """The repos a chip picks a row by: the row's own, and its team's."""
    return [r for r in (repo or str(e.get("in_repo") or ""), teams.get(str(e.get("team") or ""), "")) if r]
