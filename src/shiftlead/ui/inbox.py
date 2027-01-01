"""The Inbox page (design §4.5 screen 6, §4.5a **Inbox page**, §4.10): its sections, the state rows,
the board rows from the host agent's reading, the promote rows, what is owed, and the rail and Find.
Moved out of `shiftlead.ui.app` unchanged (TD-196) and re-exported from it, so a route, a template or
a test reads each name from the app as before. `repo_teams` stays in the app, and `board_reading` is
read through it: the suite patches both there.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import html
import json
import pickle
import re
import subprocess
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from markupsafe import Markup

from sessionorc import adapters, entryid, hosts, ledgerboard, roomwait
from sessionorc import balance as balance_mod
from sessionorc import board as board_mod
from sessionorc import cadence as cadence_mod
from sessionorc import held as held_mod
from sessionorc import killed as killed_mod
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc import mail as mail_mod
from sessionorc import notify as notify_mod
from sessionorc import promote as promote_mod
from sessionorc import queue as queue_mod
from sessionorc import reading as reading_mod
from sessionorc import reports as reports_mod
from sessionorc import seams as seams_mod
from sessionorc import settings as settings_mod
from sessionorc import shots as shots_mod
from sessionorc import unanswered as unanswered_mod
from sessionorc import workorders as workorders_mod
from sessionorc.agent_common import (
    HELD_MAIL,
    STALL_AFTER,
    WRAPUP_GRACE,
    fill_ceiling,
    fill_lapses,
    pushed_ceiling_words,
    restart_waits,
)
from sessionorc.client import call_sync
from sessionorc.instants import instant
from sessionorc.models import DEAD, PERSON, entry_closed, entry_open, is_ended, is_live, normalize_ref, open_prompts
from sessionorc.work import manager_of, wound_down
from shiftlead import review as review_mod
from shiftlead import stage_job, stage_seats, teamrun, teams
from shiftlead.ending import clock as ending_clock
from shiftlead.ending import exit_words

from . import findrule, uiconf
from . import render as rendermod
from .cards import MODE_VIA_WORDS, _clock, _first_line, alarm_note, alarm_to_view, fill_words, subagent_held
from .common import (
    _age,
    _countdown,
    _left,
    aged,
    clauses,
    drawn_leads,
    editor_file_link,
    ends_in,
    host_name,
    not_answered,
    passed_question,
    passed_repo,
    routed_around,
    said_text,
    short_date,
    stood,
    templates,
    text_repos,
)
from .queue import (
    DIRECTOR_PICK,
    HOLDER,
    HOLDER_ROWS,
    beside_td,
    design_link,
    digest_acts,
    director_joins,
    director_needs,
    director_senders,
    green_said,
    item_home,
    mark_director,
    same_td,
)

# -- the Inbox page (design §4.5 screen 6, §4.5a **Inbox page**, §4.10; TD-069 step 1) -------------

PERSON_ASK_KINDS = ("ask",)  # what reads as a question to the person; `steer` has its own rules
# design §4.5 screen 6 / §4.10 *Outcomes* (TD-079 step 2): **Waiting on them** is the fourth
# section, under *Steering* and in neither number — it waits on a session, not on the person.
# §4.9b (TD-075 step 2): **Answered for you** follows it, uncounted too — what a teammate answered
# for the person from the record, each with **Overrule**.
INBOX_SECTIONS = ("needs", "steering", "waiting", "answered", "later", "fyi", "snoozed")


def _find_text(*parts: Any) -> str:
    """What the page's free-text filter matches on, lowercased once here rather than in the
    browser: the same `data-find` the mail rows carry."""
    return " ".join(str(p).strip() for p in parts if str(p or "").strip()).lower()


def kind_subject(kind: str, what: Any = "") -> str:
    """A row the home builds, as its subject (§4.10 *A subject on every entry*, TD-566): *<kind> ·
    <what>*, the reference in it — *permission · Bash*, *stalled? · grinder-ao-1* — clipped as mail's."""
    what = " ".join(str(what or "").split())
    return mail_mod.clip_subject(f"{kind} · {what}" if what else kind)


def restart_subject(words: str, name: str) -> str:
    """The restart row's subject: *restarts exhausted · <name>*, its kind the one its words open with."""
    return kind_subject(next((k for k in RESTART_SUBJECTS if words.startswith(k)), "restart"), name)


def row_subject(e: Mapping[str, Any]) -> str:
    """The subject a row draws first (§4.10 *A subject on every entry*, §4.5a **subject**): the one its
    builder set; else mail's — the envelope's, or, on an entry written before the field (or by a
    build that did not set it), derived from its text as `ao msg` derives one; a trail row its *how*. A question
    passed up to the person with the passer's own question (`recommend.question`, §4.9b, TD-1847) is headed by
    that question's first paragraph, folded and clipped as a subject is, not the asker's subject (`mail.heading`)."""
    if not e.get("row") and mail_mod.passed_question(e):
        return mail_mod.heading(e)
    if e.get("subject"):
        return str(e["subject"])
    if e.get("row") == "trail":
        return mail_mod.clip_subject(str(e.get("how") or ""))
    if e.get("row") == "ledger":  # §4.5 screen 6 *Later*: a ledger entry's title (TD-565)
        return mail_mod.clip_subject(str(e.get("title") or ""))
    if e.get("row"):
        return ""
    return _subject_of(str(e.get("text") or ""))


def subject_is_lead(e: Mapping[str, Any], subject: str | None = None) -> bool:
    """Whether the subject of a message is its first paragraph, as the row folds it, so that paragraph is drawn
    once, as the headline, and no subject line (§4.5a **subject**, TD-4042, TD-4043): a one-sentence message
    sent with no `--subject`, or with that sentence as one. Both are compared as `clip_subject` folds them, so a
    sentence too long for a subject line still counts. `subject` is the line the place draws where it is not the
    row's (`row_subject`): the Sent card's is the entry's own. Never one of the home's rows."""
    if e.get("row"):
        return False
    said = row_subject(e) if subject is None else subject
    return bool(said) and said == mail_mod.clip_subject(rendermod.fold(str(e.get("text") or ""))[0])


# a mail entry's text never changes, and the page asks for its subject twice a row on every request
# (the row's subject line and its find text), so each text's is derived once (TD-747)
_subject_of = functools.lru_cache(maxsize=4096)(mail_mod.subject_of)


# design §4.5a **Inbox row: state**: the row kinds that are a *needs you* session, and so exactly
# what the Org's needs-you count counts. Kept beside `state_kind` because the two are one rule.
NEEDS_YOU_ROWS = ("permission", "question", "needs")
# §4.10 *A subject on every entry* (TD-566): each state row's kind as its subject says it, before the
# session's name — *stalled? · grinder-ao-1* — in §4.5a's words for the row
STATE_SUBJECTS = {
    "needs": "needs you",
    "stalled": "stalled?",
    "unpushed": "exited with unpushed work",
    "idle_open": "idle · open work",
    "held_mail": "held · mail waiting",
    "unclosed": "manager did not close",
    "alarm": "identity alarm",
}
# …and the restart row's, by which of its marks raised it: what `restart_mark`'s words open with
RESTART_SUBJECTS = ("brief lost twice", "fills exhausted", "restarts exhausted", "restart held", "restart wanted")


def state_kind(v: dict[str, Any]) -> str:
    """Which state row this session is, or "" for one that needs nobody (design §4.5a **Inbox row:
    state**). **The one predicate the Inbox and the Org's needs-you count both read**, so every
    session the Sessions page counts as `needs-you` has exactly one row on the Inbox and the page's hover
    text — *the session states the Sessions page counts too* — is true (review of PR #251).

    A `needs-you` record whose `pending` is empty, is not a dict, or names a kind this build does
    not know is still a session stopped for a person: it becomes a plain **needs** row with
    **Open** and no Allow / Deny, because nothing structured came with it and a control built from
    what is not there is the thing §4.2 and TD-071 item 8 forbid."""
    state = v.get("state")
    pend = v.get("pending")
    pend = pend if isinstance(pend, dict) else {}
    if state == "needs-you":
        # a permission only the terminal answers (§4.3 `permission_channel`, TD-785) is a question row
        if pend.get("kind") == "permission" and pend.get("tool_use_id") and v.get("permission_channel") is not False:
            return "permission"
        return "question" if pend.get("text") or pend.get("kind") else "needs"
    if state == "stalled?":
        return "stalled"
    if state == "limited":
        return "limited"
    if state == "exited" and v.get("flag") and [name for name, ok in (v.get("ready") or []) if not ok]:
        # "exited with unpushed work" (§4.5a, TD-069): what Ready to close says, in its own words —
        # the row goes when the work is pushed or the session is forgotten — but not while its line on a standing
        # *sessions killed* row is not settled (`killed_row`, TD-2820): that row names the same work
        return "" if v.get("killed_row") else "unpushed"
    return ""


def restart_mark(v: dict[str, Any]) -> tuple[str, str] | None:
    """Design §4.5a **Inbox row: restart** (§6 *Keeping a team running*, TD-103 slice 5): `(the
    mark's own time, the row's words)` for a record the tick could not restart — at a ceiling,
    held by work left, or an `early` `restart_wanted` that neither a controller nor the tick acts
    on (§4.9a) — else None. The words are fixed, from the record's fields: an early one says what
    decided it (`restart_wanted.decided`, the host agent's reading — *early: nothing reported done
    this run*, *repeats TD-229: reported done by an earlier run too*; TD-249 slice 6), and its `why`
    is the session's own sentence, shown as such and never acted on. Whether the record has a row at all is the
    one reader's (`restart_waits`, TD-1863), which the told row and the Queue's row word read too."""
    ceiling, held, wanted = v.get("restart_ceiling"), v.get("restart_blocked"), v.get("restart_wanted")
    if restart_waits(wanted, ceiling, held, v.get("superseded_by"), v.get("state")) is None:
        return None
    if isinstance(ceiling, dict):
        n = ceiling.get("count")
        n = n if isinstance(n, int) else "?"
        if ceiling.get("why") == "lost-brief":
            # a second lost brief (§4.1 *A launch whose hook never comes is recovered*, TD-720): no count
            return str(ceiling.get("at") or ""), (
                "brief lost twice — no hook reached it at its launch, nor after the host agent relaunched it once"
            )
        if ceiling.get("why") == "fill":
            # the card's line (§6 rule 3 *The ceiling is a rate, not a stop*, TD-1422): a plain mark lapses
            return str(ceiling.get("at") or ""), fill_words(ceiling)
        if ceiling.get("why") == "pushed":
            # the pushed restarts' own ceiling (§4.9a *A pushed commit is new work*, TD-1900)
            return str(ceiling.get("at") or ""), pushed_ceiling_words(ceiling.get("count"))
        return str(ceiling.get("at") or ""), (
            f"restarts exhausted · {n} in 2 h — it exited on its own each time and the host agent restarted it "
            "up to its ceiling"
        )
    if isinstance(held, dict):
        return str(held.get("at") or ""), (
            f"restart held: {held.get('dirty')} uncommitted and {held.get('unpushed')} unpushed in its checkout "
            "— it is restarted by itself the moment they are pushed"
        )
    if isinstance(wanted, dict):
        why = _first_line(wanted.get("why") or "") or "no reason given"
        decided = _first_line(wanted.get("decided") or "") or "early"  # a mark older than the field
        return str(wanted.get("at") or ""), f"restart wanted · {decided} — {why}"
    return None


def unclosed_mark(v: dict[str, Any], now: datetime) -> tuple[str, str] | None:
    """Design §4.5a **Inbox row: manager did not close** (§6 rule 9, TD-241): `(when it was told,
    the row's words)` for a live manager the tick told its team had finished (`finished_sent_at`)
    and could not close `WRAPUP_GRACE` later — never idle, `needs-you`, `limited`, or holding work
    — else None. Read from the record each time: nothing more is stored, and the row leaves when
    the manager is closed or a member at work takes the wind-down back."""
    sent = instant(v.get("finished_sent_at"))
    if sent is None or not is_live(v):
        return None
    if now - sent < WRAPUP_GRACE:
        return None
    return str(v["finished_sent_at"]), (
        "manager did not close — its team finished and the host agent told it so, and it has not closed; "
        "the host agent closes it only once it is idle with nothing uncommitted or unpushed"
    )


def idle_open_mark(v: dict[str, Any], views: Collection[dict[str, Any]], now: datetime) -> tuple[str, str] | None:
    """`idle_open_said`'s `(time, words)`, its sentence as plain words."""
    got = idle_open_said(v, views, now)
    return (got[0], said_text(got[1])) if got else None


def idle_open_said(
    v: dict[str, Any], views: Collection[dict[str, Any]], now: datetime
) -> tuple[str, list[str | dict[str, str]]] | None:
    """Design §4.5a **Inbox row: idle · open work** (§6 rule 3 `idle_open`, TD-259): `(the mark's
    time, the row's words as `parts`)` for a supervised member of a team with **no manager** that the tick
    reads as idle with its work open — `idle_open: {at, ref}` on its record — else None. A team
    with a manager draws no row: the reading fills a manager on call, or is a standing manager's
    round. The manager is read from the team's records whatever their state (`work.manager_of`), so
    a manager on call whose seat is empty — its record closed between fills — still manages.
    The words are the record's fields and nothing off its screen: *idle 40m with TD-070 open, nudged
    14:02*."""
    mark = v.get("idle_open")
    if not isinstance(mark, dict) or v.get("state") != "idle" or not v.get("supervised") or not v.get("team"):
        return None
    if manager_of([o for o in views if o.get("team") == v["team"]]) is not None:
        return None
    ref = str(mark.get("ref") or "").strip()
    nudged = _clock(v.get("nudged_at"))
    words = (f" with {ref} open" if ref else " with its work open") + (f", nudged {nudged}" if nudged else "")
    return str(mark.get("at") or ""), [*stood("idle", v.get("since"), now), words]


def held_mail_mark(v: dict[str, Any], names: Mapping[str, str], now: datetime) -> tuple[str, str] | None:
    """Design §4.5a **Inbox row: held · mail waiting** (§4.5 *A taken-over member*, TD-1440): `(the row's
    time, its words)` for a live agent record that is a member (`team` or `controllers`, not `by_person`),
    held (interactive: its mail does not wake it) and `idle`, whose view carries unrung mail
    (`unread_unrung`) with its clock, `held_mail_at`, at least `HELD_MAIL` old — else None. Derived from
    the view, with no stored field: *techlead-ao-1 · held by you since 05:41 from Focus · 5 unread since
    05:56 — its mail does not wake it while you hold it*, the stamp read as the Session card's *mode* row."""
    if v.get("agent") is False or v.get("unattended") or v.get("state") != "idle" or v.get("by_person"):
        return None
    if not (v.get("team") or v.get("controllers")) or not v.get("unread_unrung"):
        return None
    start = instant(v.get("held_mail_at"))
    if start is None or now - start < HELD_MAIL:
        return None
    held = "held since before this was recorded"
    if at := _clock(v.get("mode_at")):
        by = v.get("mode_by")
        who = "by you" if by == "person" else (f"by {names.get(str(by)) or by}" if by else "")
        via = MODE_VIA_WORDS.get(str(v.get("mode_via") or ""), "")
        held = " ".join(x for x in ("held", who, f"since {at}", via) if x)
    n = int(v["unread_unrung"])
    since = _clock(v.get("oldest_unread_at"))
    unread = f"{n} unread" + (f" since {since}" if since else "")
    name = v.get("name") or v.get("id")
    return str(v.get("held_mail_at")), f"{name} · {held} · {unread} — its mail does not wake it while you hold it"


def _pr_parts(prs: Collection[int], directory: Any, tail: str) -> list[dict[str, str]]:
    """A row's words as the page draws them: *PR #845 and #851 <tail>*, each `#n` a link to the pull
    request where the checkout's origin says where it is (`review.pr_url`), bare where it does not."""
    parts: list[dict[str, str]] = [{"text": "PR "}]
    for i, pr in enumerate(prs):
        if i:
            parts.append({"text": " and " if i == len(prs) - 1 else ", "})
        parts.append({"text": f"#{pr}", "url": review_mod.pr_url(str(directory) if directory else None, pr)})
    return [*parts, {"text": f" {tail}"}]


def _parts_text(parts: Collection[Mapping[str, str]]) -> str:
    return "".join(p["text"] for p in parts)


def cadence_marks(v: dict[str, Any], names: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Design §4.5a **Inbox row: cadence check failed** (§6 rule 10, TD-258): one `{pr, at, parts}`
    for each `checks` entry of the record carrying `row` — a PR that failed the cadence check twice,
    or failed already merged. The words are fixed and the record's: the failed rows by the script's
    `rule` names, never its `detail`; beside *review*, *read by <seat>* when the home saw the
    reader's reply on the PR's `ask` and *recorded* when it did not; and when it was read. `names`
    gives the reader's record its name, where the page holds that record; its id is said otherwise."""
    if v.get("superseded_by") or not isinstance(v.get("checks"), list):
        return []
    out = []
    for c in cadence_mod.rows([c for c in v["checks"] if isinstance(c, dict) and isinstance(c.get("pr"), int)]):
        by = str(c.get("read_by") or "")
        note = f"read by {(names or {}).get(by) or by}" if by else "recorded"
        failed = [
            f"{r} ({note})" if r == "review" else str(r)
            for r in (c.get("failed") if isinstance(c.get("failed"), list) else [])
        ]
        tail = f"fails the cadence check: {', '.join(failed) or 'no row named'}"
        if read := _clock(c.get("at")):
            tail += f" · read {read}"
        parts = _pr_parts([c["pr"]], v.get("repo") or v.get("dir"), tail)
        out.append({"pr": c["pr"], "at": str(c.get("row") or c.get("at") or ""), "parts": parts})
    return out


def held_mark(v: dict[str, Any]) -> dict[str, Any] | None:
    """Design §4.5a **Inbox row: merged without its read** (§6 rule 11, TD-258): `{at, parts}` for a
    record whose `held_missed` holds two crossings the person has not dismissed (`held.row`), else
    None — the first is a note and the member's line. The PRs and the held paths are the entries'."""
    if v.get("superseded_by") or not isinstance(v.get("held_missed"), list):
        return None
    left = held_mod.row([c for c in v["held_missed"] if isinstance(c, dict) and isinstance(c.get("pr"), int)])
    if not left:
        return None
    reader = str((v.get("review") or {}).get("reader") or "") if isinstance(v.get("review"), dict) else ""
    chained = isinstance(v.get("review"), dict) and "chain" in v["review"]  # a flow's chain (§4.9c, TD-315)
    whose = "the person's" if reader == "person" else "its readers'" if chained else "the techlead's"
    paths = list(
        dict.fromkeys(str(p) for c in left for p in (c.get("paths") if isinstance(c.get("paths"), list) else []))
    )
    more = f" and {len(paths) - held_mod.NAMED} more" if len(paths) > held_mod.NAMED else ""
    tail = f"touched held paths and merged without {whose} read"
    if paths:
        tail += f" · {', '.join(paths[: held_mod.NAMED])}{more}"
    parts = _pr_parts([c["pr"] for c in left], v.get("repo") or v.get("dir"), tail)
    return {"at": max(str(c.get("at") or "") for c in left), "parts": parts}


def state_rows(  # noqa: C901 — TD-3721
    views: Collection[dict[str, Any]],
    *,
    host_alarms: Collection[dict[str, Any]] = (),
    host: str = "",
    identity_mode: str = "",
) -> list[dict[str, Any]]:
    """Design §4.5 screen 6 / §4.5a **Inbox row: state** (TD-069 step 2): a session's state as a
    row of the Inbox, one per thing that needs a person. Built from the card views the Org is
    rendered from — the same `view()`, so a row's pill, `doing` line, `title`, team and role are
    the card's own and cannot drift from it — and never from anything parsed off a screen
    (TD-071 item 8).

    The kinds, in §4.5a's words: a pending **permission** (what is asked, the time left, Allow /
    Deny through the hook channel); a pending **question** and **stalled?** (the text or the host's
    note, **Open**); **limited** (the reset time); an **exited** session with unpushed work (what
    Ready to close says, **Open**). To them TD-077 step 2 adds the **identity alarm** rows: one per
    record that has alarms, and one for the host's own list — *it is either a bug of ours or a
    session misbehaving and a person should know which* (§4.8a).

    A row has no `snoozed_until` and no Snooze: a state lives on the record, and there is nowhere
    to keep a person's *not now* (the gap is written up in TD-069 step 2's entry). It leaves the
    list the moment the state does, which is the next poll."""
    rows: list[dict[str, Any]] = []
    now = datetime.now(UTC)  # one instant for the whole list, as `inbox_sections` takes one

    def base(v: dict[str, Any], row: str, text: str, *, extra: str = "", subject: str = "") -> dict[str, Any]:
        doing = v.get("doing") or {}
        name = v.get("name") or v["id"]
        subject = subject or kind_subject(STATE_SUBJECTS.get(row, row), name)
        return {
            "row": row,
            "id": f"{v['id']}:{row}",  # the row's own key on the page; a record may raise two
            "sid": v["id"],
            "name": name,
            "subject": subject,
            "team": v.get("team") or "",
            "role": v.get("role") or "",
            "role_icon": v.get("role_icon") or "",
            "role_label": v.get("role_label") or "",
            "title": v.get("title") or "",
            "doing": v.get("doing"),
            "state": v.get("state") or "",
            "state_class": v.get("state_class") or "",
            "state_label": v.get("state_label") or "",
            "scraped": bool(v.get("scraped")),
            "pill_title": v.get("pill_title") or "",  # §4.5a **state pill hover**: the card's one text (TD-490)
            # §4.5a *card: unseen mark* (TD-1228): the chip after the pill, the record's as the card's
            "unseen": bool(v.get("unseen")),
            "unseen_age": v.get("unseen_age") or "",
            "suspended_note": v.get("suspended_note") or "",  # §4.8a: the mark rides with the record
            "host": v.get("host") or "",
            "text": text,
            "deadline": v.get("deadline") or "" if row == "permission" else "",
            # a subagent's prompt names its asker and, while held, says the pane shows nothing (TD-950)
            "held": subagent_held(v.get("pending")) if row in ("permission", "question") else None,
            # the entry the row's Allow / Deny answer, so a newer one pushed meanwhile is never answered unseen
            "call": str((v.get("pending") or {}).get("tool_use_id") or "") if row == "permission" else "",
            # §4.5 screen 6 *Layout* (TD-082): the countdown is rendered in words here, not left as
            # `…` for the client's first tick. The words are `fmtLeft`'s, so nothing jumps.
            "left": _countdown(v.get("deadline") if row == "permission" else None, now),
            "at": v.get("since") or "",
            "age": v.get("age") or "",
            "find": _find_text(v.get("name"), v.get("title"), doing.get("text"), text, extra),
            # the card view's Resume confirm and its shared sentences, for the restart and unpushed rows' Resume and
            # Reopen and push (§4.5a *Inbox row: restart*, *Inbox row: state*, TD-1494) — the view's, never a copy
            "resume_confirm": v.get("resume_confirm") or "",
            "member_hold": v.get("member_hold") or "",
            # a `limited` row's **Switch profile…** and **Wait**, the card view's own (§4.5a *Inbox row: state*,
            # TD-2841)
            "switchable": bool(v.get("switchable")) if row == "limited" else False,
            "switch_hold": v.get("switch_hold") or "" if row == "limited" else "",
            "wait_until": v.get("wait_until") or "" if row == "limited" else "",
            # the card view's **routed around** line (§4.5a, §4.9b, TD-1443), which a holder's row on its Queue card
            # carries as the Sessions card does (TD-1468)
            "routed_to": v.get("routed_to") or "",
            "routed_why": v.get("routed_why") or "",
        }

    def prompt_row(v: dict[str, Any]) -> dict[str, Any] | None:
        """The permission or question row of `v`'s `pending`, None where it is neither."""
        p = v.get("pending") if isinstance(v.get("pending"), dict) else {}
        v = {**v, "deadline": str(p.get("deadline") or "")}  # the view's, of its own `pending` (`cards.view`)
        kind, text = state_kind(v), str(p.get("text") or "")
        if kind == "permission":
            # the tool's name is what the adapter's text opens with, *Bash: git push* (§4.2)
            tool = text.split(":", 1)[0] if ":" in text else ""
            return base(v, kind, text, subject=kind_subject("permission", tool or v.get("name") or v["id"]))
        if kind == "question":
            return base(v, kind, f"{p.get('kind')}: {text}" if p.get("kind") else text)
        return None

    names = {str(v.get("id")): str(v.get("name") or v.get("id")) for v in views}
    for v in sorted(views, key=lambda v: (str(v.get("since") or ""), str(v.get("id") or ""))):
        pend = v.get("pending")
        pend = pend if isinstance(pend, dict) else {}
        text = str(pend.get("text") or "")
        kind = state_kind(v)
        if kind == "permission":
            # each lower open prompt in turn in `pending`'s place, newest first (§4.5 *The Inbox's own time*,
            # TD-3262): what a read draws in this row's place once an Allow or Deny holds it, before the build
            after = [r for p in open_prompts(v)[1:] if (r := prompt_row({**v, "pending": p}))]
            rows.append({**prompt_row(v), "after": after})  # type: ignore[dict-item]
        elif kind == "question":
            rows.append(prompt_row(v))  # type: ignore[arg-type]
        elif kind == "needs":
            rows.append(base(v, kind, "it is waiting on a person, and nothing came with it saying what for"))
        elif kind == "stalled":
            rows.append(base(v, kind, text or v.get("host_note") or "no output for a while, and no note"))
        elif kind == "limited":
            rows.append(base(v, kind, text or "the profile is at its cap"))
        elif kind == "unpushed":
            unmet = [name for name, ok in (v.get("ready") or []) if not ok]
            rows.append(base(v, kind, f"{v['flag']} — {', '.join(unmet)}", extra=v.get("where") or ""))
        if mark := restart_mark(v):
            # its own row beside any state row, as an alarm is: a crashed record at its ceiling can
            # also be exited with unpushed work, and the two are answered differently
            rows.append(
                {
                    **base(v, "restart", mark[1], subject=restart_subject(mark[1], v.get("name") or v["id"])),
                    "at": mark[0] or v.get("since") or "",
                    "age": "",
                    # a card's flag, never a seat's; the *fills exhausted* row draws its own Restart, which
                    # clears the mark and starts nothing (§4.5a, §6 rule 2, TD-1422)
                    "restartable": bool(v.get("restartable"))
                    or (v.get("seat") is not None and fill_ceiling(v.get("restart_ceiling"))),
                    # a seat's plain fill mark lapses after the hour: the caption says so (§4.5a, TD-1422)
                    "lapses": fill_lapses(v.get("restart_ceiling")),
                    # the record's own flag, which a card-homed restart row's Restart reads (§4.5a, TD-1863): never
                    # the merged `restartable` above, whose *fills exhausted* term clears a mark and starts nothing
                    "record_restartable": bool(v.get("restartable")),
                }
            )
        if got := idle_open_said(v, views, now):
            row = base(v, "idle_open", said_text(got[1]))
            rows.append({**row, "at": got[0] or v.get("since") or "", "age": "", "parts": got[1]})
        if mark := held_mail_mark(v, names, now):
            rows.append({**base(v, "held_mail", mark[1]), "at": mark[0], "age": ""})
        if mark := unclosed_mark(v, now):
            rows.append({**base(v, "unclosed", mark[1]), "at": mark[0], "age": ""})
        for c in cadence_marks(v, names):
            # one row a PR, and the PR in the row's kind: it is the snooze's key (`cadence:<pr>`)
            row = base(
                v,
                f"cadence:{c['pr']}",
                _parts_text(c["parts"]),
                subject=kind_subject("cadence check failed", f"#{c['pr']}"),
            )
            rows.append({**row, **c, "at": c["at"] or row["at"], "age": "", "mark": "cadence"})
        if held := held_mark(v):
            prs = ", ".join(f"#{p['text'][1:]}" for p in held["parts"] if p.get("text", "").startswith("#"))
            row = base(v, "held", _parts_text(held["parts"]), subject=kind_subject("merged without its read", prs))
            rows.append({**row, "at": held["at"] or row["at"], "age": "", "mark": "held", "parts": held["parts"]})
        if alarms := v.get("alarms"):
            row = base(v, "alarm", alarm_note(alarms))
            # an alarm row is as old as its newest alarm, not as its session: what the order is
            # about is when the thing that needs a person happened
            rows.append(
                {
                    **row,
                    "at": max((a["last"] or a["at"]) for a in alarms) or row["at"],
                    "age": "",
                    "alarms": alarms,
                    # §4.8a *An alarm's answers* (TD-077 b): who **Log TD** would hand these to — the
                    # home's own answer (`alarm_to`, the record's first live controller from the
                    # control graph), never worked out here, so drawn-or-not and the RPC's
                    # refused-or-not cannot disagree.
                    "alarm_to": alarm_to_view(v.get("alarm_to")),
                    "mode": identity_mode,
                    "find": _find_text(row["find"], *(a["words"] for a in alarms)),
                }
            )
    if host_alarms:
        rows.append(
            {
                "row": "alarm_host",
                "id": "host:alarm",
                "sid": "",
                "name": host or host_name(),
                "subject": kind_subject("identity alarm", host or host_name()),
                "team": "",
                "role": "",
                "role_icon": "",
                "role_label": "",
                "title": "",
                "doing": None,
                "state": "",
                "state_class": "",
                "state_label": "",
                "scraped": False,
                "host": host,
                "text": alarm_note(list(host_alarms)),
                "deadline": "",
                "at": max((a["last"] or a["at"]) for a in host_alarms),
                "age": "",
                "find": _find_text(host, "identity alarm", *(a["words"] for a in host_alarms)),
                "alarms": list(host_alarms),
                "mode": identity_mode,
            }
        )
    return rows


# design §4.5 screen 6 / §4.4 (TD-069 step 3): **board items** in the Inbox. The board is each
# repo's `board:` (§5 *The seams*, default `docs/user_attention.md`), in ledgerboard's format, read
# in-process through ledgerboard (TD-585) — never a second parser here — and the reading is the host
# agent's (§4.4 *Each reading has one owner*, *The boards*, TD-615): every open item, on the repo
# reading as `boards`, which the page reads from the `repos` RPC and runs no reader of its own.
# §4.5a's answers to a board row, the `board_edit` RPC's actions: Snooze, Done, and **Decide** — one
# of the item's own `Answers:`, or *Go with it* for the one marked default (§4.4 *Decide*, TD-255)
BOARD_ACTS = ("snooze", "done", "decide", "hand")  # `hand`: Have a session do it's hand-off (TD-1660)
# the kinds a live look is written as, and its first answer: the agent's, which reads the same pair (TD-1698)
LOOK_KINDS = board_mod.LOOK_KINDS
WORKS = board_mod.WORKS

# the home's pull readings by repo name (`host`'s `pulls`, §6 *Pull*), kept fresh by the app as
# `work_marks` keeps its marks: what the *behind* note's tail says
PULLS: dict[str, Any] = {}


def pull_tail(reading: Mapping[str, Any] | None) -> str:
    """The *behind* origin note's tail (§4.5 screen 6, TD-263): the pull's standing for the repo, in
    the design's words — "" when no pass has reached it, or its last pass left it current or pulled
    (the board read is then older than the checkout, and the next read says so)."""
    r = reading or {}
    outcome = r.get("outcome")
    if outcome == "waiting":
        who = str(r.get("occupant") or "")
        return f" — the host agent pulls it once {who} is idle" if who else " — the host agent pulls it once it is idle"
    if outcome == "refused":
        return f" — it could not be pulled: {r.get('why') or 'no reason given'}"
    if outcome == "off":
        return " — pulling is off for this repo"
    return ""


def origin_case(source: str, fetch_case: str) -> str | None:
    """The case of one board's read against origin (§4.5 screen 6): `behind`, `local`, `both`,
    `unreached`, or None — matches origin, no board there, or a plain read. The reading's own
    `fetch_case` (`workorders.FETCH_CASES`, TD-585) decides, never its sentence; `source` is non-empty
    only when the board was read from origin, which is *behind*."""
    if source:
        return "behind"
    return {"skipped": "unreached", "behind": "behind", "local": "local", "both": "both"}.get(fetch_case)


def origin_note(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """§4.5a **origin note**: the line above a repo's first board row, in the design's words, as
    `{text, warn}` — `warn` the warning colour, for the one case where rows are hidden — or None.
    The reader's sentence is never drawn but for a skipped fetch's reason, which carries no count."""
    source = str(row.get("source") or "")
    case = origin_case(source, str(row.get("fetch_case") or ""))
    if case == "behind":
        tail = pull_tail(PULLS.get(Path(str(row.get("root") or "")).name)) if row.get("root") else ""
        return {"text": f"read from {source or 'origin'}: this checkout has not pulled it yet{tail}", "warn": False}
    if case == "local":
        return {"text": "board edits made here are not on origin", "warn": False}
    if case == "both":
        return {
            "text": "this checkout's board and origin's have both changed: showing the checkout's, "
            "and what origin added is not shown — pull",
            "warn": True,
        }
    if case == "unreached":
        why = str(row.get("fetch_why") or "")
        return {
            "text": f"origin could not be reached ({why.strip() or 'no reason given'}): "
            "showing the checkout's board as of its last pull",
            "warn": False,
        }
    return None


def origin_firsts(rows: Collection[Mapping[str, Any]]) -> set[str]:
    """The ids of the rows that carry their repo's **origin note** in one list as drawn: the first
    board row of each board whose read has a note (§4.5a: *one line above a repo's first board row*)."""
    seen: set[str] = set()
    out: set[str] = set()
    for r in rows:
        if r.get("row") != "board" or not r.get("board") or r["board"] in seen:
            continue
        seen.add(r["board"])
        if origin_note(r):
            out.add(str(r.get("id")))
    return out


templates.env.globals.update(origin_note=origin_note, origin_firsts=origin_firsts)


def kept_copy[T](rows: T) -> T:
    """A copy of kept rows of their own for each build, which lays and stamps what it is given (TD-3217, TD-3245): the
    rows are plain data, and a pickle's round trip copies them in about a third of `copy.deepcopy`'s time (TD-3372);
    anything it cannot copy is copied as before."""
    try:
        return pickle.loads(pickle.dumps(rows, pickle.HIGHEST_PROTOCOL))  # noqa: S301 — our own bytes, made here
    except Exception:  # noqa: BLE001 — a value pickle refuses: the copy it always was
        return copy.deepcopy(rows)


def board_reading(
    repos: Mapping[str, Any] | None,
    repos_of: Mapping[str, Mapping[str, Any]] | None = None,
    hands: Callable[[str, str], Mapping[str, Any] | None] | None = None,
    kept: dict[str, Any] | None = None,
    beside: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """The Inbox's board rows (`board_rows`) from the host agent's repo readings — the `repos` RPC,
    each checkout's `boards` (§4.4 *Each reading has one owner*, *The boards*, TD-615) — and a note
    saying what could not be read, never drawn as an empty board (§4.5 *no silent failure path*): a
    reading the host agent could not take again keeps its last items and says since when.

    `kept` is the rows' build's own (§4.4 *The rows a page draws*, TD-3217): each repo's rows and note by root, with
    the reading's `n` and `beside` (what every repo's rows read besides its own reading: `repos_of` and `hands`'
    inputs, as the caller says them) they were derived from. A repo whose `n` and `beside` hold is not derived
    again; a reading with no `n` always is. Every repo it no longer reads is dropped from it."""
    rows: list[dict[str, Any]] = []
    notes: list[str] = []
    for root in [r for r in (kept or {}) if r not in (repos or {})]:
        kept.pop(root, None)  # type: ignore[union-attr]
    for root, r in sorted((repos or {}).items()):
        if not isinstance(r, dict):
            continue
        sig = (r.get("n"), beside)
        if kept is not None and r.get("n") is not None and (got := kept.get(root)) is not None and got[0] == sig:
            rows += kept_copy(got[1])
            notes += got[2]
            continue
        n_rows, n_notes = len(rows), len(notes)
        _board_repo(root, r, repos_of, hands, rows, notes)
        if kept is not None:
            kept[root] = (sig, kept_copy(rows[n_rows:]), notes[n_notes:])
    return rows, "; ".join(notes)


def _board_repo(
    root: str,
    r: dict[str, Any],
    repos_of: Mapping[str, Mapping[str, Any]] | None,
    hands: Callable[[str, str], Mapping[str, Any] | None] | None,
    rows: list[dict[str, Any]],
    notes: list[str],
) -> None:
    """One repo's board rows and note (`board_reading`'s), appended to `rows` and `notes`."""
    name = str(r.get("name") or Path(str(root)).name)
    got = r.get("boards")
    if not isinstance(got, dict):
        if workorders_mod.board_path(str(root))[0] != "absent":  # a reading from before its first board read
            notes.append(f"the board of {name} has not been read yet")
        return
    own = board_rows(got, repos_of, hands)
    # a design's answer is routed on the stored work order (§6 rule 6 *save a design's answer*, TD-1705): the
    # row carries the join's fields, which the *pickable by* words read and never re-derive
    stored = {str(o["id"]): o for o in teamrun.work_orders(r)}
    for row in own:
        o = stored.get(_board_order(row)) if row.get("decided") else None
        if o is not None and (routed := {k: o[k] for k in workorders_mod.ROUTED if o.get(k)}):
            row["routed"] = routed
    if got.get("error"):
        since = f" since {got['failed_at']}" if got.get("failed_at") else ""
        shown = "its rows are the last reading" if own else "no row is shown"
        notes.append(f"the board of {name} could not be read{since} ({got['error']}): {shown}")
    rows += own


def _same_ref(a: Any, b: Any) -> bool:
    """One reference, as the host agent stores it (`normalize_ref`: `td-27` is `TD-027`)."""
    try:
        return normalize_ref(str(a or "")) == normalize_ref(str(b or ""))
    except ValueError:  # an empty reference names nothing
        return False


def review_pr(progress: Collection[dict[str, Any]], ref: str) -> int | None:
    """The PR a claim on `ref` is in review as (design §4.5a *Focus side panel → Reports*, TD-150),
    or None: a declared `claimed` entry's own `pr`, else the `review_pr` its record carries for its
    branch — the rule `AO.reportGroups` draws the panel by, so the panel and the refusal agree. No
    derived entry shares a declared one's reference (§9 invariant 10), so there is no third."""
    for p in progress:
        if not isinstance(p, dict) or not _same_ref(p.get("ref"), ref) or p.get("status") != "claimed":
            continue
        if (p.get("source") or "declared") != "declared":
            continue
        got = p.get("review_pr") or p.get("pr")
        if isinstance(got, int) or str(got or "").isdigit():
            return int(got)
    return None


def board_choices(roots: Collection[str | Path] | None = None) -> list[dict[str, str]]:
    """The boards *Put on the board* may write to (design §4.5a *Inbox row: FYI*, TD-140): each
    checkout this host's repos registry names that carries a board, as `{label, root, board}` with
    both paths resolved — the paths `board_edit` resolves against the same registry. A repo whose
    ledger has moved (§4.4b) is offered with or without a board, marked `moved`: what is put there is
    an entry (**Make it an entry**). On a node the org is the home's (§4.4a), so a node offers none."""
    if roots is None:
        if hosts.is_node():
            return []
        # read once per reading (TD-3372): the rows' build asks for it more than once
        return [
            dict(c)
            for c in reading_mod.once(("inbox.board_choices",), lambda: _board_choices(hosts.local_host().repos()))
        ]
    return _board_choices(roots)


def _board_choices(roots: Collection[str | Path]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for r in roots:
        root = Path(r).expanduser().resolve()
        rel = workorders_mod.board_path(root)[1]
        moved = _moved_checkout(root)
        if moved or (rel is not None and (root / rel).exists()):
            board = str((root / workorders_mod.board_rel(root)).resolve())
            out.append({"label": root.name, "root": str(root), "board": board, **({"moved": True} if moved else {})})
    return out


def _moved_checkout(root: Path) -> bool:
    """Whether the checkout's ledger declares a moved repo's format (§4.4b). What the form is worded by; the home
    decides by its own reading of origin, so a checkout not yet pulled words it as before the move."""
    at = root / ledger_mod.ledger_path(root)
    try:
        return ledger_mod.is_moved((at / "README.md" if at.is_dir() else at).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):  # no ledger that reads: not a moved one
        return False


def promote_rows(promotes: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:  # noqa: C901 — TD-3721
    """design §4.5a **Inbox row: promote** (§6 *Promote*, TD-132 slice 3): one row per repo in the
    home's `promotes` reading, drawn only while live is not main's head, a promote failed, or live is
    main's head installed by hand — and every part from that structured reading, never text a session
    wrote. Under `auto: false` a repo main is ahead of is *Needs you*, counted (the press is what stands
    between merged and live); a run **in flight** is FYI (`fyi`), uncounted, its Promote disabled; a
    **failure** is *Needs you*, counted — under `auto` reading *· auto retries when main moves past
    `<sha7>`* while main's head is the commit it blocks, and once main has moved past it drawn under
    FYI, uncounted, with the policy's clock (`retry`), the policy's own to retry (§6 *Promote*,
    TD-1554). **Under `auto: true`** (TD-581) a repo main is ahead of, nothing in flight and no
    failure or hold, is FYI too (`auto_row`), uncounted and snoozable, saying when the home will act —
    *· auto on ·* and the reading's `acts` in its words — with **Promote now**; a failure or a hold is
    drawn in its place, and a run in flight under `auto` draws nothing: the note says when it is live.
    **A copy installed by hand** (`by_hand`, §6 *A copy installed by hand*) is FYI, uncounted, whatever
    `auto` says: *live `<sha7>` = main · installed by hand — promote to tag it*, with Promote. There is
    no Dismiss on any promote row (TD-1554).
    Aged from when main moved (`moved`, its head's committer time). Keyed `promote:<repo>` in the
    attention store, so Snooze is by time alone and more merges do not wake a snoozed row.

    **After a rollback** (§6 *A rollback*, TD-226 slice 3) the row is drawn while the home's `held`
    stands, whatever `auto` says, under *Needs you*: *live `<sha7>`, rolled back from `<sha7>` <t>
    ago · main … · auto on · held* — *rolled back*, never *behind*, since a person put live there;
    its Promote, once it concludes, ends the hold; a hold's row wins over a failure beside it (no retry
    clause, no clock: the policy starts nothing under a hold). A hold a failed smoke wrote (`by: smoke`, §6 *The
    smoke*, TD-811) reads *rolled back by the smoke from `<sha7>` <t> ago — <why>*; a run in flight
    whose `check` read its commit (`phase: smoke`) reads *checking `<sha7>` live* on the row.

    **The precheck on main** (§6, TD-1038): while the home's own run goes on main's head the `auto` row
    reads *· prechecking `<sha7>` — promotes when green* (`acts`); a precheck that failed on main's head
    (`precheck_failed`) is drawn under *Needs you*, counted, whatever `auto` says, *checks failed on
    `<sha7>`* with the log's last lines, until main's head moves.

    **Another home's** (§4.4c *Work that belongs to no team*): a reading with `elsewhere` set draws no row. **The
    wait after a move** (`move_wait`, under `auto`, no hold and nothing in flight) is *Needs you*, counted, reading
    *· auto waits for one press here: …*.

    **A wait that stands** (§6 *A wait that stands is told*, TD-2314): under `auto`, a reading carrying
    `stale` moves the row under *Needs you*, counted (`stale` on the row, `fyi` off), reading *· auto has
    not promoted for <age> — <why>*, with **Promote now**; it wins over the FYI retry row of a failure at
    an older commit, and a counted row's Snooze is the generic one.

    **The newest green commit** (§6, TD-2406): where the reading carries `green`, on every form that draws Promote
    or Promote now — none in flight, held or installed by hand — the row's `green` (`sha`, `sha7`, `age`, `behind`,
    `subject`) and *· passed precheck: `<sha7>` <age>, n behind main* after its checks part (`green_words`), for its
    **Promote `<sha7>`**; it moves the row to no other heading."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    for repo, r in sorted((promotes or {}).items()):
        # another home promotes it, or this one is held back: no row (§4.4c *One for all*)
        if not isinstance(r, dict) or r.get("elsewhere") is not None:
            continue
        failed = r.get("failed") if isinstance(r.get("failed"), dict) else None
        flight = r.get("inflight") if isinstance(r.get("inflight"), dict) else None
        held = r.get("held") if isinstance(r.get("held"), dict) else None
        pre = r.get("precheck_failed") if isinstance(r.get("precheck_failed"), dict) else None
        pre = pre if pre and pre.get("sha") == r.get("main") else None  # until main's head moves
        behind = bool(r.get("main")) and r.get("live") != r.get("main")
        blocks = promote_mod.blocks_of(failed)
        # a wait under `auto` that has stood past `PROMOTE_STALE` (§6 *A wait that stands is told*, TD-2314):
        # counted, and it wins over the FYI retry row of a failure at an older commit, never over a hold, a run
        # in flight, a failed precheck on main's head or a failure at main's head (the policy writes none then)
        stale = r.get("stale") if isinstance(r.get("stale"), dict) and r.get("auto") else None
        stale = stale if not (held or flight or pre or (failed and blocks == r.get("main"))) else None
        # `auto` waits for one press here after the shared work moved (§4.4c): under *Needs you*, never over a hold
        move = promote_mod.move_standing(r)
        auto_row = bool(r.get("auto")) and (behind or bool(stale)) and not (held or flight or pre)
        auto_row = auto_row and (not failed or bool(stale) or bool(move))
        by_hand = bool(r.get("by_hand")) and not (failed or held or flight or pre)
        # a failure main's head has moved past, under `auto` and no hold: the policy's own to retry (TD-1554)
        # a precheck failed on main's head stays under *Needs you* whatever else stands (§4.5a)
        retry = bool(failed) and bool(r.get("auto")) and not held and not pre and blocks != r.get("main")
        retry = retry and not stale and not move
        # the newest commit the home's precheck passed (§6 *The newest green commit*, TD-2406): on every form of the
        # row that draws Promote or Promote now, none that `green` cannot be read beside (in flight, held, by hand)
        g = r.get("green") if isinstance(r.get("green"), dict) else None
        green = (
            {
                "sha": str(g["sha"]),
                "sha7": str(g["sha"])[:7],
                "at": str(g.get("at") or ""),
                "age": _age(g.get("at"), at),
                "behind": g.get("behind"),
                "subject": str(g.get("subject") or ""),
            }
            if g and g.get("sha") and not (flight or held or by_hand)
            else None
        )
        if (
            not failed
            and not held
            and not pre
            and not auto_row
            and not by_hand
            and (r.get("auto") or not (flight or behind))
        ):
            continue
        live = str(r.get("live") or "")[:7]
        main = str(r.get("main") or "")[:7]
        ahead = r.get("ahead")
        checks = str(r.get("checks") or "unknown")
        said: list[str | dict[str, str]] = [f"{repo} · live {live or 'unknown'}"]
        if by_hand:
            said.append(" = main · installed by hand — promote to tag it")
        if held:
            frm, since = str(held.get("from") or "")[:7], aged(held.get("at"), at)
            by = " by the smoke" if held.get("by") == "smoke" else ""  # §6 *The smoke*: a failed smoke put it back
            said.append(f", rolled back{by} from {frm or 'unknown'}")
            if since["age"]:
                said += [" ", since, " ago"]
            if by and held.get("why"):
                said.append(f" — {held['why']}")
        if not by_hand:
            said.append(f" · main {main or 'unknown'}")
            if isinstance(ahead, int) and ahead:
                said.append(f", {ahead} commit{'' if ahead == 1 else 's'} ahead")
            said.append(f" · checks failed on {str(pre['sha'])[:7]}" if pre else f" · checks {checks}")
            if green:
                said += [" · ", *green_said(green)]
        if held:
            said.append(f" · auto {'on' if r.get('auto') else 'off'} · held")
        elif move:
            said.append(f" · {promote_mod.move_words(move, repo, at)}")
        elif stale:
            said.append(f" · {promote_mod.stale_words(stale, at)}")
        elif auto_row or retry:
            said.append(" · auto on" + (f" · {w}" if (w := promote_mod.acts_words(r.get("acts"))) else ""))
        elif failed and r.get("auto") and blocks:
            said.append(f" · auto retries when main moves past {blocks[:7]}")
        text = said_text(said)
        when = str(
            (failed or {}).get("at") or (flight or {}).get("at") or (held or {}).get("at") or r.get("moved") or ""
        )
        out.append(
            {
                "row": "promote",
                "sid": f"promote:{repo}",
                "id": f"promote:{repo}",
                "name": repo,
                "repo": repo,
                "subject": kind_subject("promote", repo),
                "team": "",
                "at": when,
                "age": _age(when, at),
                "text": text,
                "parts": said,
                "live_why": r.get("live_why") if not live else None,
                # a copy installed by hand reads no checks: its press goes through them (§4.5a, TD-1554)
                # …nor a standing wait whose own `why` already says it (TD-2335)
                "checks_why": None
                if by_hand or (stale and str(r.get("checks_why") or "") in str(stale.get("why") or ""))
                else r.get("checks_why"),
                # under `auto` the checks are the row's own words (*checks pending — promotes when green*)
                "unmet": None
                if stale or ((auto_row or by_hand) and (r.get("unmet") or {}).get("name") == "checks")
                else r.get("unmet"),
                "auto": bool(r.get("auto")),
                "auto_row": auto_row,
                "by_hand": by_hand,
                "retry": retry,
                "stale": stale,
                "move_wait": move,
                "failed": failed,
                "held": held,
                "precheck_failed": pre,
                "inflight": flight,
                "green": green,
                "fyi": not (stale or move)
                and ((bool(flight) and not failed and not pre) or auto_row or by_hand or retry),
                "find": " ".join(x for x in (repo, "promote", text, (failed or {}).get("why") or "") if x),
            }
        )
    return out


def notice_rows(repos: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Queue card, Inbox row: a notice** (§4.4b *A notice of the machinery's own is read from the record
    that holds it*, TD-3599): one row per notice of each repo reading's `notices`, under *Needs you*, counted, and on
    its object's card where it names a pull request or an entry (`queue.item_home`): *<seat> stopped on <object> ·
    <reason>*, *· n times* past one. **Offer it again** on a job's, **Dismiss** on each; no Snooze."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    for root, r in sorted((repos or {}).items()):
        if not isinstance(r, dict):
            continue
        repo = str(r.get("name") or Path(str(root)).name)
        for n in r.get("notices") or []:
            if not isinstance(n, Mapping) or not n.get("key"):
                continue
            job, obj, count = bool(n.get("job")), str(n.get("object") or ""), int(n.get("count") or 1)
            head = f"The seat for {n.get('seat')} stopped on {obj}" if job else f"The audit {obj} stopped"
            text = " · ".join(x for x in (head, str(n.get("reason") or ""), f"{count} times" if count > 1 else "") if x)
            since, key = str(n.get("since") or ""), str(n["key"])
            sid = f"notice:{repo}:{key}"
            out.append(
                {
                    "row": "notice",
                    "sid": sid,
                    "id": sid,
                    "key": key,
                    "root": str(root),
                    "name": repo,
                    "repo": repo,
                    "job": job,
                    "pr": n.get("pr"),
                    "entry": n.get("entry"),
                    "url": str(n.get("url") or ""),
                    "reason": str(n.get("reason") or ""),
                    "press_on": str(n.get("press_on") or ""),
                    "subject": kind_subject("Seat stopped" if job else "Audit stopped", f"{repo} · {obj}"),
                    "team": "",
                    "at": since,
                    "age": _age(since, at),
                    "text": text,
                    "find": f"{repo} {obj} {text}",
                }
            )
    return out


def red_pr_rows(  # noqa: C901 — TD-3721
    repos: Mapping[str, Any] | None,
    records: Collection[Mapping[str, Any]],
    now: datetime | None = None,
    cut_over: bool = False,
) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: red PR** (§4.4 *A red PR nobody holds is a work order*, TD-613): one
    row per `pr:<n>` order of a repo **no team services** (`teamrun.serviced`) — a serviced repo's
    order is a lane's, never the person's — under *Needs you*, counted: *`<repo>` #<n> · red 3h 5m ·
    <the failing checks> · <author>*. **Open** is the PR on its forge; **Snooze ▾** by time alone,
    keyed `red_pr:<repo>:<n>` in the attention store. Every part from the home's reading; it leaves
    when the order does — green, closed, or held by a live record. A sync PR's order (TD-684) has the
    row green or red, *`<repo>` #<n> · sync · <its reason> · <author>*, and leaves when it merges,
    closes or is held. The gate sweep's board PR (§4.4 *A PR the gate sweep opens is the team's at once*, TD-1854)
    has it whatever its checks: *`<repo>` #<n> · sweep 2h · the gate sweep's board items · <author>*, aged from
    `sweep_since`, the row marked `sweep` so it stays on the Inbox tab (`queue.item_home`).
    Another login's PR the person handed over (§4.4 *What a hand-over gives*, TD-3162) has it until a team takes it:
    *`<repo>` #<n> · handed 2h · review and merge it · <author>*, aged from `handed_since`. An
    unserved repo's rows are its `person_pr_orders`, the gate sweep's sweep orders (a lifts order has no row), whatever
    `teamrun.serviced` says (§5 *The seams*). A filing PR's order draws none (§4.4 *A filing PR nobody holds is a
    work order*, TD-1811): the PR is the person's, its Review row *nobody's*. After the cut-over (`cut_over`, the
    caller's `teamstore.first_shape_off()`) a fork's sync order, which no job takes (`stage_job.fork_sync`, the
    trigger's own predicate: a sync row with no `fork` read as a fork's), has the row in a serviced repo too, and
    every other order of a serviced repo still none (§4.9c *Two of the five are not seats today*, TD-2164, TD-2165)."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    for root, r in sorted((repos or {}).items()):
        if not isinstance(r, dict):
            continue
        if seams_mod.unserved(r):
            orders = teamrun.person_pr_orders(r)  # the gate sweep's PRs are the person's there (TD-1854)
        elif teamrun.serviced(str(r.get("root") or root), records, r.get("homes")):
            if not cut_over:
                continue
            # after the cut-over a fork's sync is the person's, since no job takes it (TD-2165)
            orders = [e for e in teamrun.pr_orders(r) if stage_job.fork_sync(e)]
        else:
            orders = workorders_mod.red_row_orders(r, str(r.get("root") or root), records)
        repo = str(r.get("name") or Path(str(root)).name)
        for e in orders:
            n = e.get("pr")
            if not isinstance(n, int) or e.get("filing"):
                continue  # a filing PR's order draws no row, so no Do item (§4.4, TD-1811)
            if e.get("sync"):
                # a sync PR the home did not merge, green or red, its reason in place of the checks (TD-684)
                since = str(e.get("sync_since") or "")
                said = ["sync", str(e.get("reason") or "")]
            elif e.get("lifts"):
                # a pass's lifts PR left open an hour (§4.4, TD-3509): the Queue's one item, on the card of the first
                # entry it holds up, and no Inbox row; with none, nothing
                held_up = workorders_mod.lifts_held_up(r, e["lifts"])
                if not held_up:
                    continue
                since = str(e.get("lifts_since") or "")
                said = [stood("lifts", since, at), str(e.get("lifts_why") or "")]
            elif e.get("sweep"):
                # the gate sweep's board PR, or its record PR, an order whatever its checks: its words in their place
                # by the mark's value (TD-1854, TD-2225)
                since = str(e.get("sweep_since") or "")
                word, sweep = workorders_mod.sweep_words(e)
                said = [stood(word, since, at), sweep]
            elif e.get("handed"):
                # another login's PR the person handed over, with no team to take it yet (TD-3162)
                since, why = str(e.get("handed_since") or ""), str(e.get("reason") or "")
                said = [stood("handed", since, at), why]
            else:
                since = str(e.get("red_since") or "")
                word = "red" if e.get("checks") == "red" else "conflicting"
                failing = ", ".join(e.get("failing") or [])
                said = [stood(word, since, at), failing]
            parts = clauses(f"{repo} #{n}", *said, str(e.get("author") or ""))
            text = said_text(parts)
            out.append(
                {
                    "row": "red_pr",
                    "sid": f"red_pr:{repo}:{n}",
                    "id": f"red_pr:{repo}:{n}",
                    "name": repo,
                    "repo": repo,
                    "pr": n,
                    "url": str(e.get("url") or ""),
                    "title": str(e.get("title") or ""),
                    "subject": kind_subject("red PR", f"{repo} #{n}"),
                    "team": "",
                    "at": since,
                    "age": _age(since, at),
                    "text": text,
                    "parts": parts,
                    "named": _pr_named(e, n),
                    "find": " ".join(x for x in (repo, f"#{n}", "red PR", str(e.get("title") or ""), text) if x),
                    **({"sweep": e["sweep"]} if e.get("sweep") else {}),  # the mark's value, never True (TD-2225)
                    # the entries a lifts PR holds up, which home its item (`queue.lifts_home`, `lifts_homed`)
                    **({"lifts_held": [queue_mod.qid(repo, i) for i in held_up]} if e.get("lifts") else {}),
                }
            )
    return out


def lifts_homed(sections: Mapping[str, list[dict[str, Any]]]) -> None:
    """A lifts PR's rows after their homing, in place (§4.4 *In a repo no team services… it shows on the Queue,
    once*): one no card holds is dropped before any section or count, so never an Inbox row; a homed one names the
    other entries it holds up. A stuck row for such a PR carries the same list and is left as homed (§6 rule 13)."""
    for rows in sections.values():
        kept = []
        for e in rows:
            if e.get("row") == "red_pr" and (held_up := e.get("lifts_held")) is not None:
                if e.get("home") != "queue":
                    continue
                if others := [q.partition("#")[2] for q in held_up if q != e.get("on_row")]:
                    also = f"also holds up {', '.join(others)}"
                    e = {
                        **e,
                        "text": f"{e['text']} · {also}",
                        "parts": [*e["parts"], " · ", also],
                        "named": [*e["named"], *others],
                        "find": f"{e['find']} {also}",
                    }
            kept.append(e)
        rows[:] = kept


def fork_pr_rows(
    repos: Mapping[str, Any] | None,
    records: Collection[Mapping[str, Any]],
    home: str = "",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: fork's PR** (§4.4 *A fork's PR is no work order*, TD-1285, built by TD-1292):
    one row per fork's PR ready to precheck (`teamrun.ready_to_precheck`) in every repo, serviced or not, since
    no session may run its line — one per checkout, as `red_pr_rows` gives, each with its own root's line —
    under *Needs you*, counted: *`<repo>` #<n> · fork · CI green · <author>*, its age the PR's own, then the
    reading's `precheck_line`, titled *type it in a terminal on <home>, where <root> is* (`home` the home's host
    name). **Open** is the PR's diff, **Snooze ▾** by time alone, keyed `fork_pr:<repo>:<n>`. It leaves when the
    PR is no longer ready. `records` is unread: a fork's PR is no lane's, so who services the repo does not
    matter; it is taken for the callers' symmetry with `red_pr_rows`."""
    del records
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    for root, r in sorted((repos or {}).items()):
        if not isinstance(r, dict):
            continue
        repo = str(r.get("name") or Path(str(root)).name)
        where = str(r.get("root") or root)
        for p in ((r.get("prs") or {}).get("open")) or []:
            if not teamrun.ready_to_precheck(p):
                continue
            n = p["number"]
            since = str(p.get("created") or "")
            text = " · ".join(x for x in (f"{repo} #{n}", "fork", "CI green", str(p.get("author") or "")) if x)
            out.append(
                {
                    "row": "fork_pr",
                    "sid": f"fork_pr:{repo}:{n}",
                    "id": f"fork_pr:{repo}:{n}",
                    "name": repo,
                    "repo": repo,
                    "pr": n,
                    "url": f"{str(p.get('url') or '').rstrip('/')}/files",
                    "title": str(p.get("title") or ""),
                    "subject": kind_subject("fork's PR", f"{repo} #{n}"),
                    "team": "",
                    "at": since,
                    "age": _age(since, at),
                    "text": text,
                    "named": [f"#{n}", str(p.get("author") or "")],
                    "line": str(p["precheck_line"]),
                    "line_title": f"type it in a terminal on {home or 'the home'}, where {where} is",
                    "find": " ".join(x for x in (repo, f"#{n}", "fork's PR", str(p.get("title") or ""), text) if x),
                }
            )
    return out


def login_pr_state(p: Mapping[str, Any], now: datetime) -> str:
    """`login_pr_said`'s state as plain words."""
    return said_text(login_pr_said(p, now))


def login_pr_said(p: Mapping[str, Any], now: datetime) -> list[str | dict[str, str]]:
    """Another login's PR's state in its Inbox row's words (§4.5a *Inbox row: another login's PR*, TD-3151): a sync's
    *sync · <reason>*, else *conflicting <age>* first, *red <age> · <the failing checks>*, or what its CI reads."""
    checks, conflicting = p.get("checks"), p.get("conflicting")
    waits = {"pending": "checks pending", "not_run": "CI never ran", "none": "no CI on this head yet"}
    if p.get("sync"):
        # the red PR row's reason; a head whose checks have not finished is no order there, so it has no word for one
        unread = "" if conflicting or p.get("sync_why") else waits.get(str(checks), "")
        return [f"sync · {unread or workorders_mod.sync_reason(dict(p))}"]
    if conflicting:
        return stood("conflicting", p.get("red_since"), now)
    if checks == "red":
        return clauses(stood("red", p.get("red_since"), now), ", ".join(p.get("failing") or []))
    return ["CI green" if checks == "green" else waits.get(str(checks), waits["none"])]


HAND_TITLE = (
    "read the diff first: once handed over, sessions fix, precheck, review and merge it, its author's later pushes too"
)


def login_pr_rows(
    repos: Mapping[str, Any] | None,
    records: Collection[Mapping[str, Any]],
    home: str = "",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: another login's PR** (§4.4 *Another login's PR is no work order either*, TD-3149,
    built by TD-3151): one row per open PR of the repo's own branches another account opened
    (`reports.another_login`), not a draft and not handed over, whatever its checks and its branch, in every repo,
    serviced or not — under *Needs you*, counted: *`<repo>` #<n> · <author>'s · <its state>*, its age the PR's own,
    then the person's precheck line while its head has none (`teamrun.precheck_by_hand`). **Hand over** (`hand`,
    `{title, toast, head}`) gives it to the sessions, its words saying so where no team services the repo, and is None
    in an unserved repo, where no session works any PR (§5 *The seams*). **Open** is the PR's diff, **Snooze ▾** by
    time alone, keyed `login_pr:<repo>:<n>`. `branch` places it on a card (`queue.item_home`), where its text is
    *#<n> <whose> — <state>, yours to read* (§4.5 screen 12 *Do*)."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    for root, r in sorted((repos or {}).items()):
        if not isinstance(r, dict):
            continue
        repo = str(r.get("name") or Path(str(root)).name)
        where = str(r.get("root") or root)
        team = teamrun.serviced(where, records, r.get("homes"))
        for p in ((r.get("prs") or {}).get("open")) or []:
            if not isinstance(p, dict) or not reports_mod.another_login(p) or p.get("draft"):
                continue
            n = p["number"]
            if str(n) in ((r.get("homes") or {}).get("elsewhere_prs") or {}):
                continue  # one home asks about a collaborator's (§4.4c *A collaborator's pull request*)
            since = str(p.get("created") or "")
            whose, state = f"{p.get('author') or '(unknown)'}'s", login_pr_said(p, at)
            parts = clauses(f"{repo} #{n}", whose, state)
            text = said_text(parts)
            out.append(
                {
                    "row": "login_pr",
                    "sid": f"login_pr:{repo}:{n}",
                    "id": f"login_pr:{repo}:{n}",
                    "name": repo,
                    "repo": repo,
                    "pr": n,
                    "url": f"{str(p.get('url') or '').rstrip('/')}/files",
                    "title": str(p.get("title") or ""),
                    "branch": str(p.get("branch") or ""),
                    "subject": kind_subject("another login's PR", f"{repo} #{n}"),
                    "team": "",
                    "at": since,
                    "age": _age(since, at),
                    "text": text,
                    "parts": parts,
                    "named": _login_named(p, n),
                    "whose": whose,
                    "state": said_text(state),
                    "state_parts": state,
                    "line": teamrun.precheck_by_hand(p),
                    "line_title": f"type it in a terminal on {home or 'the home'}, where {where} is",
                    "hand": None
                    if seams_mod.unserved(r)
                    else {
                        "title": HAND_TITLE if team else f"{HAND_TITLE}, once a team takes it",
                        "toast": "handed to the sessions" if team else f"handed over: no team services {repo} yet",
                        "head": str(p.get("head") or ""),
                    },
                    "find": " ".join(
                        x for x in (repo, f"#{n}", "another login's PR", str(p.get("title") or ""), text) if x
                    ),
                }
            )
    return out


CI_BILLING_REASON = "billing or spending limit"  # §4.5a *Inbox row: CI not starting*: a `billing` kind's words
ORG_BILLING = "https://github.com/organizations/{owner}/settings/billing"
USER_BILLING = "https://github.com/settings/billing"
GH_USER_TTL = 600.0  # an account that could not be read is asked again after this long, not on every poll
GH_USER_WAIT = 10.0
_gh_user_type: dict[str, tuple[float, str]] = {}  # owner (lower) → (when read, `Organization` | `User` | "")


def _gh_user_type_read(owner: str) -> str:
    """`gh api users/<owner> --jq .type`, bounded: *Organization*, *User*, or "" when it cannot be read."""
    try:
        cp = subprocess.run(
            ["gh", "api", f"users/{owner}", "--jq", ".type"],
            capture_output=True,
            text=True,
            timeout=GH_USER_WAIT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return cp.stdout.strip() if cp.returncode == 0 else ""


def billing_url(owner: str) -> str:
    """**Open** on the *CI not starting* row (§4.5a): the owner's billing page — the org's for an
    organisation, the person's own for a user — told apart once with `gh api users/<owner>`'s `type`
    and kept for the process's life. An account that cannot be read is asked again after
    `GH_USER_TTL`, and meanwhile is the person's own billing page: a page that always opens, where
    GitHub's settings switch to the org, rather than an org page that is a 404 for a user. Blocking:
    the page reads it off the loop (`ci_not_run_kinds`)."""
    key, now = owner.lower(), time.monotonic()
    at, kind = _gh_user_type.get(key, (0.0, ""))
    if not kind and (key not in _gh_user_type or now - at > GH_USER_TTL):
        kind = _gh_user_type_read(owner)
        _gh_user_type[key] = (now, kind)
    return ORG_BILLING.format(owner=owner) if kind == "Organization" else USER_BILLING


def prefs_rows(prefs: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: preferences proposed** (§4.9b *Grown and groomed*, TD-663): one row, under *Needs
    you*, while the home's `prefs` reading holds a proposal — *the director proposes your preferences — <counts>*, the
    `--why` drawn as text with the gaps it named under *details*, and its age — with **Accept**, **Discard** and **Open
    file** on the proposal. A newer proposal replaces the row; keyed `prefs:proposal`. Read by the stored `director`
    flag: a proposal the director seat did not make — the interview's, a session the person started — is drawn as
    that session's, *<session> proposes your preferences*, and names no gaps (review of #5163, finding 4)."""
    prop = (prefs or {}).get("proposal") if isinstance(prefs, Mapping) else None
    if not isinstance(prop, Mapping):
        return []
    at = now or datetime.now(UTC)
    why = str(prop.get("why") or "")
    counts, _sep, gaps = why.partition(";")
    director = bool(prop.get("director"))
    gaps = gaps.strip() if director else ""  # a pass names gaps; an interview's `--why` tail is not one (§4.9b)
    if gaps.lower().startswith("gaps:"):
        gaps = gaps[5:].strip()
    since = str(prop.get("at") or "")
    by = str(prop.get("by") or "")
    name = "director" if director else ("you" if by in ("", "person") else by)
    who = "the director" if director else name
    head = "preferences proposed" if name == "you" else f"{who} proposes your preferences"
    text = f"{head} — {counts.strip()}" if counts.strip() else head
    return [
        {
            "row": "prefs",
            "sid": "prefs:proposal",
            "id": "prefs:proposal",
            "name": name,
            "subject": kind_subject("Preferences"),
            "team": "",
            "at": since,
            "age": _age(since, at),
            "text": text,
            "why": why,
            "gaps": gaps,
            "path": str(prop.get("path") or ""),
            "find": f"Preferences {why}",
        }
    ]


def disk_low_rows(spells: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: temporary space low** (§4.6 *Told before the pool is full*, TD-2083): one row per
    spell the home keeps (`disk_low` on `host`), under *Needs you*, counted, keyed `disk_low:<host>:<pool>`, which is
    the attention store's snooze key and the message's `?row=`. It ends by itself once the pool is back over 35%
    free."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(spells, Mapping):  # a host record a hand or another build left odd costs the rows, not the page
        return out
    for key, spell in sorted(spells.items()):
        if not isinstance(spell, Mapping):
            continue
        text = notify_mod.disk_low_text(dict(spell))
        since = str(spell.get("since") or "")
        sid = f"disk_low:{key}"
        host = str(spell.get("host") or "")
        out.append(
            {
                "row": "disk_low",
                "sid": sid,
                "id": sid,
                "name": host,
                "host": host,
                "pool": str(spell.get("pool") or ""),
                "subject": kind_subject("Temporary space"),
                "team": "",
                "at": since,
                "age": _age(since, at),
                "text": text,
                "find": f"Temporary space {text}",
            }
        )
    return out


def left_behind_rows(spells: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: processes left behind** (§4.6 *Told what finished sessions left running*, TD-2137):
    one row per host whose spell the home keeps (`left_behind` on `host`), under *Needs you*, counted, keyed
    `left_behind:<host>`, which is the attention store's snooze key and the message's `?row=`. It stops no process,
    and ends by itself once under both 256 MiB and 10 processes."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(spells, Mapping):  # a host record a hand or another build left odd costs the rows, not the page
        return out
    for key, spell in sorted(spells.items()):
        if not isinstance(spell, Mapping) or not spell.get("since"):
            continue
        text = notify_mod.left_behind_text(dict(spell))
        since = str(spell.get("since") or "")
        sid = f"left_behind:{key}"
        host = str(spell.get("host") or key)
        out.append(
            {
                "row": "left_behind",
                "sid": sid,
                "id": sid,
                "name": host,
                "host": host,
                "subject": kind_subject("Processes left behind"),
                "team": "",
                "at": since,
                "age": _age(since, at),
                "text": text,
                "find": f"Processes left behind {text}",
            }
        )
    return out


def _git_files(files: Any) -> list[str]:
    """A `git` reading's porcelain lines as paths, each status code stripped, at most `HOLDS_FILES`."""
    got = files if isinstance(files, list) else []
    return [f.strip().split(" ", 1)[-1].strip() for f in got if isinstance(f, str) and f.strip()][
        : killed_mod.HOLDS_FILES
    ]


def killed_held(holds: Mapping[str, Any], live: Mapping[str, Any] | None = None) -> list[str]:
    """What a *sessions killed* line held, in §4.5a's words: *holds TD-2621*, *branch td-node-logins*, *PR #5121*,
    *1 uncommitted: docs/ledger/TD-2621.md*, *2 unpushed* — each left out where the line has none — and *nothing
    uncommitted or unpushed* where the reading says so. `live` is the record's current `git` reading, read in place of
    the incident's copy while the record is `exited` and still that run."""
    out = [f"holds {', '.join(str(c) for c in holds['claims'])}"] if holds.get("claims") else []
    if live is not None:
        branch = (
            live.get("branch") if isinstance(live.get("branch"), str) and live.get("branch") != "(detached)" else None
        )
        dirty, unpushed, files = live.get("dirty"), live.get("unpushed"), _git_files(live.get("files"))
    else:
        branch, dirty, unpushed, files = (
            holds.get("branch"),
            holds.get("dirty"),
            holds.get("unpushed"),
            holds.get("files"),
        )
    if branch:
        out.append(f"branch {branch}")
    if isinstance(holds.get("pr"), int):
        out.append(f"PR #{holds['pr']}")
    dirty = dirty if isinstance(dirty, int) and not isinstance(dirty, bool) else None
    unpushed = unpushed if isinstance(unpushed, int) and not isinstance(unpushed, bool) else None
    if dirty:
        out.append(f"{dirty} uncommitted" + (f": {', '.join(files)}" if files else ""))
    if unpushed:
        out.append(f"{unpushed} unpushed")
    if dirty == 0 and unpushed == 0:
        out.append("nothing uncommitted or unpushed")
    return out


def killed_title(inc: Mapping[str, Any], now: datetime | None = None) -> str:
    """The row's first line (§4.5a *Inbox row: sessions killed*): *<host>: <n> sessions killed, <from>–<to>* (*<host>: 1
    session killed at <from>*), then the cause every line shares, *· out of memory* or *· panes gone*."""
    n = len(inc.get("sessions") or [])
    host, start, end = inc.get("host"), ending_clock(inc.get("from"), now), ending_clock(inc.get("to"), now)
    # the range for more than one, even within one minute (§4.5a)
    words = f"{host}: 1 session killed at {start}" if n == 1 else f"{host}: {n} sessions killed, {start}–{end}"
    if c := killed_mod.cause(inc):
        words += f" · {c}"
    return words


def killed_rows(
    incidents: Any, views: Collection[dict[str, Any]] = (), now: datetime | None = None
) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: sessions killed** (§4.2 *A session the machine ended*, TD-2820): one row per
    incident the home's `host` read carries (`killed`), under *Needs you*, counted, keyed as the incident
    (`killed:<host>:<from>`), which is the message's `?row=`. One line per session in the order they ended: its name,
    its ending in row 5 (b)'s words, *a member of <team>* where it is not `attended`, and what it held, read live
    from the record's view while it is `exited` and still that run; a line not settled draws **Resume** where the
    Focus banner would (a record holding a tool session id) and **Open**, a settled one its word and **Open** while
    its record stands. No Snooze."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(incidents, list):  # a host record a hand or another build left odd costs the rows, not the page
        return out
    by_id = {str(v.get("id")): v for v in views if isinstance(v, Mapping) and v.get("id")}
    for inc in incidents:
        if not isinstance(inc, Mapping) or not isinstance(inc.get("key"), str) or inc.get("dismissed"):
            continue
        lines: list[dict[str, Any]] = []
        sessions = [
            ln for ln in inc.get("sessions") or [] if isinstance(ln, Mapping) and isinstance(ln.get("ended"), Mapping)
        ]
        for ln in sorted(sessions, key=lambda x: str(x["ended"].get("at") or "")):
            sid = str(ln.get("id") or "")
            v = by_id.get(sid)
            settled = ln.get("settled") if isinstance(ln.get("settled"), Mapping) else None
            ended_at = str(ln["ended"].get("at") or "")
            same = (
                v is not None
                and v.get("state") == "exited"
                and str((v.get("ended") or {}).get("at") or "") == ended_at
                and not settled
            )
            holds = ln.get("holds") if isinstance(ln.get("holds"), Mapping) else {}
            live = (v.get("git") or {}) if same and isinstance(v.get("git"), Mapping) else None
            lines.append(
                {
                    "id": sid,
                    "name": str(ln.get("name") or sid),
                    "ending": exit_words({"ended": dict(ln["ended"])}, None, at),
                    "member": "" if ln.get("attended") else str(ln.get("team") or ""),
                    "attended": bool(ln.get("attended")),
                    "held": killed_held(holds, live),
                    "settled": str(settled.get("word") or "") if settled else "",
                    "resume": not settled and v is not None and bool(v.get("adapter_id")),
                    "resume_confirm": str((v or {}).get("resume_confirm") or "") if not settled else "",
                    "open": v is not None,
                }
            )
        if not lines:
            continue
        key = str(inc["key"])
        text = killed_title(inc, at)
        since = str(inc.get("from") or "")
        out.append(
            {
                "row": "killed",
                "sid": key,
                "id": key,
                "key": key,
                "name": str(inc.get("host") or ""),
                "host": str(inc.get("host") or ""),
                "subject": kind_subject("Sessions killed"),
                "team": "",
                "at": since,
                "age": _age(since, at),
                "text": text,
                "lines": lines,
                "find": f"Sessions killed {text} " + " ".join(ln["name"] for ln in lines),
            }
        )
    return out


def memory_low_rows(spells: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: memory low** (§4.6 *Told when memory runs short*, TD-2136): one row per spell the home
    keeps (`memory_low` on `host`), under *Needs you*, counted, keyed `memory_low:<host>:<half>`, which is the attention
    store's snooze key and the message's `?row=`. It ends by itself once that half is back over 20% free."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(spells, Mapping):  # a host record a hand or another build left odd costs the rows, not the page
        return out
    for key, spell in sorted(spells.items()):
        if not isinstance(spell, Mapping):
            continue
        text = notify_mod.memory_low_text(dict(spell))
        since = str(spell.get("since") or "")
        sid = f"memory_low:{key}"
        host = str(spell.get("host") or "")
        out.append(
            {
                "row": "memory_low",
                "sid": sid,
                "id": sid,
                "name": host,
                "host": host,
                "half": str(spell.get("half") or ""),
                "subject": kind_subject("Memory"),
                "team": "",
                "at": since,
                "age": _age(since, at),
                "text": text,
                "find": f"Memory {text}",
            }
        )
    return out


def room_wait_rows(waits: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: waiting for room** (§4.9 *What waits is said*, TD-2887): one row per host whose wait
    the home keeps (`room_waits` on `host`) once its `since` is `ROOM_WAIT` old, under *Needs you*, counted, keyed
    `room_wait:<host>`, which is the attention store's snooze key and the message's `?row=`. A lapsed ref is not read;
    the row ends with the wait. It closes no session and starts none."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(waits, Mapping):  # a host record a hand or another build left odd costs the rows, not the page
        return out
    for host, wait in sorted(roomwait.standing(waits, at).items()):
        if not roomwait.due(wait, at):
            continue
        text = roomwait.row_text(host, wait)
        since = str(wait.get("since") or "")
        sid = f"room_wait:{host}"
        out.append(
            {
                "row": "room_wait",
                "sid": sid,
                "id": sid,
                "name": host,
                "host": host,
                "subject": kind_subject("Room"),
                "team": "",
                "at": since,
                "age": _age(since, at),
                "text": text,
                "find": f"Room {text}",
            }
        )
    return out


def ci_not_run_rows(spells: Mapping[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: CI not starting** (§4.4 *CI that never started is the person's*, TD-687):
    one row per spell the home keeps (`ci_spells` on `host`), under *Needs you*, counted: *GitHub
    Actions does not start in <owner>: billing or spending limit · samscrape #1097, #1099, samscrape
    main*, each PR a link, the reason GitHub's when it is not billing. The row stands for the spell's
    life, its items empty while the spell clears; it reads *re-run asked <age>* while a **Re-run**'s
    runs are pending. Keyed `ci_not_run:<owner in lower case>` — the attention store's snooze key and
    the Telegram line's `?row=`. **Open** is `billing_url`, filled by the page (`url`)."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(spells, Mapping):  # a host record a hand or another build left odd costs the rows, not the page
        return out
    for key, spell in sorted(spells.items()):
        if not isinstance(spell, Mapping):
            continue
        owner = str(spell.get("owner") or key)
        row = spell.get("row") if isinstance(spell.get("row"), Mapping) else {}
        reason = CI_BILLING_REASON if row.get("kind") == "billing" else str(row.get("reason") or "")
        items = []
        for it in row.get("items") or []:
            if not isinstance(it, Mapping):
                continue
            repo = str(it.get("repo") or "")
            if isinstance(it.get("pr"), int):
                url = str(it.get("url") or "")  # GitHub's `html_url`; anything but https is drawn as text
                url = url if url.startswith("https://") else ""
                items.append({"repo": repo, "label": f"{repo} #{it['pr']}", "url": url})
            else:
                items.append({"repo": repo, "label": f"{repo} main", "url": ""})
        rerun = spell.get("rerun") if isinstance(spell.get("rerun"), Mapping) else {}
        pending = workorders_mod.ci_rerun_pending(dict(spell))
        head = f"GitHub Actions does not start in {owner}" + (f": {reason}" if reason else "")
        text = " · ".join(x for x in (head, ", ".join(i["label"] for i in items)) if x)
        since = str(spell.get("since") or "")
        sid = f"ci_not_run:{key.lower()}"
        out.append(
            {
                "row": "ci_not_run",
                "sid": sid,
                "id": sid,
                "name": owner,
                "owner": owner,
                "head": head,
                "parts": items,  # not `items`: the template would read the dict's method
                "url": "",
                "rerun_pending": pending,
                "rerun_at": str(rerun.get("at") or "") if pending else "",
                "rerun_age": _age(str(rerun.get("at") or ""), at) if pending else "",
                "subject": kind_subject("CI not starting", owner),
                "team": "",
                "at": since,
                "age": _age(since, at),
                "text": text,
                "find": " ".join(x for x in (owner, "CI not starting", text) if x),
            }
        )
    return out


def _stuck_queued(reason: Mapping[str, Any], name: str, at: datetime) -> str:
    """The reason of a pull request behind running sessions (§6 rule 13 *It waits for a place*, TD-3152): the first of
    them's own, an idle one's without *with it open*, since what it has open is its own work."""
    words = _stuck_reason(reason, name, at)
    if reason.get("state") == "idle":
        words = words.removesuffix(" with it open")
    return f"it waits for a place, and {words}"


def _stuck_reason(reason: Mapping[str, Any], name: str, at: datetime) -> str:
    """A stuck row's *<reason>* (§6 rule 13 *Stuck work*, §4.5a *Queue card / Inbox: stuck row*): rule 13's own words
    for `stalled`, `restart` (*waits on your Restart: <word>*, TD-1924), `idle`, `unfillable` (its `why` as is) and
    `no_lane`, and a decided line's job (`job`, TD-2539); any other state the actor's `unanswered`
    stamp, in `unanswered.words`' fixed words, its closing stop dropped (the row's sentence goes on)."""
    s = reason.get("state")
    if s == "stalled":
        mins = int(STALL_AFTER.total_seconds() // 60)
        return f"{name} is stalled? — a request held past {mins}m with nothing new on its screen"
    if s == "idle":
        since = f" since {unanswered_mod.clock(reason['since'], at)}" if reason.get("since") else ""
        return f"{name} has been idle{since} with it open"
    if s == "restart":
        return f"{name} waits on your Restart: {reason.get('word') or 'restart wanted'}"
    if s == "unfillable":
        return str(reason.get("why") or f"{name} cannot be filled")
    if s == "no_lane":
        return "no lane takes it"
    if s == "team":
        return _stuck_team_words(reason, at)
    if s == "job":
        return _stuck_job_words(reason)
    if s == "pr":
        return "no session holds it and no flow carries it"
    return unanswered_mod.words({**reason, "name": reason.get("name") or name}, at).rstrip(".")


def _stuck_job_words(reason: Mapping[str, Any]) -> str:
    """A decided line's job after the cut-over (§4.9e *Rule 13*, TD-2539), or the record or seat an open pull request
    waits on (§6 rule 13, TD-3152): why nobody holds it, in rule 13's words."""
    why, entry = reason.get("why"), reason.get("entry")
    if why == "no_team":
        return f"no team of {reason.get('repo') or 'its repo'} is started"
    if why == "stopped":
        return f"{reason.get('team') or 'its team'} is not started"
    if why == "cannot_run":
        return str(reason.get("words") or "its built-in set cannot run board answers")
    if why == "parts":
        return f"{entry or 'its entry'} waits for its parts, and nothing takes its pull request"
    if why == "next" and entry:
        stage = f"'s {reason['stage']}" if reason.get("stage") else ""
        return f"the home has not offered {entry}{stage}"
    if why == "merging":
        return "its pull request waits on the home's merge"
    if why == "review":
        return "its review has not started"
    return f"{'unheld pull requests' if reason.get('seat') else 'board answers'} has not started on it"


def _stuck_team_words(reason: Mapping[str, Any], at: datetime) -> str:  # noqa: C901 — TD-3721
    """A work order whose team is read whole (§6 rule 13 *Stuck work*): its `work_waiting.held` (rule 8) in rule
    13's own words — none for *waits for your Start*, `stopped` *is not running*, `wound_down` *wound down with it
    seen and unpicked* — never `work_held`'s, which are the *team start* row's."""
    team = str(reason.get("team") or "its team")
    held = reason.get("held")
    if not isinstance(held, Mapping):
        return f"{team} waits for your Start"
    why = held.get("why")
    if why == "day":
        return f"{team} is held by its daily start cap: {held.get('count')} idle starts today"
    if why == "usage":
        resets = held.get("resets")
        until = unanswered_mod.clock(resets, at) if resets else "its usage reading resets"
        return f"{team} is held by the usage gate on {held.get('profile') or 'its profile'} until {until}"
    if why == "until":
        return f"{team} is held until {unanswered_mod.clock(held.get('until'), at)}"
    if why == "early":
        return f"{team} started at {unanswered_mod.clock(held.get('started'), at)} and waits to start again"
    if why == "balance":
        return f"{team} is over its balance line on {held.get('repo') or 'its repo'}"
    if why == "link":
        got = held.get("hosts")
        down = [str(h) for h in got if h] if isinstance(got, list) else []
        down = down or [str(held.get("host") or "a host")]
        hosts = down[0] if len(down) == 1 else f"{', '.join(down[:-1])} and {down[-1]}"
        return f"{team} waits for {hosts} to answer"
    if why == "tmux":
        return f"{team} waits for the tmux server's unit to run"
    if why == "adapter":
        return f"{team} waits for the {held.get('adapter')} adapter on {held.get('host')}"
    if why == "ok":
        return f"{team} waits for your OK for {adapters.tool_label(str(held.get('adapter') or ''))} on Tools"
    if why == "nothing":
        return f"{team} has no record left to start"
    if why == "wound_down":
        return f"{team} wound down with it seen and unpicked"
    if why == "stopped":
        return f"{team} is not running"
    return f"{team} is held: {why or 'held'}"


def stuck_rows(  # noqa: C901 — TD-3721
    stuck: Mapping[str, Any] | None,
    now: datetime | None = None,
    records: Iterable[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """design §4.5a **Queue card / Inbox: stuck row** (§6 rule 13 *Stuck work*, TD-1470, built by TD-1497 slice 1):
    one row per `ask:<id>` entry of the home's `stuck` reading (`host`'s, with each ask's `work`, `stuck.ask_works`),
    *stuck <age>: <the work> — <reason>*, the age from its `since`, the work *<sender>'s ask to <addressees>*,
    the reason `_stuck_reason`'s, `+n` where `more` actors are not acting either. Keyed by its stuck key (`id`,
    `sid`). One whose reading carries `waiting` is drawn at *waiting* (`inbox_sections`: under *Waiting on
    them*, in no number); the rest are needs, counted. Where it is drawn is `item_home`'s `stuck` branch, from
    its work's `about`, `refs` and `repo`. **Open** (`open`) is the actor's Focus, none for a `gone` actor or one
    whose record is not among `records` (the page's; with none given, not checked).

    A `board:` entry (a decided line waiting on a session, TD-1497 slice 2) is a row here too, keyed by its line's
    `board:<key>` with `board_repo` its repo's name, its work *the decided line on <repo>'s board* and no actor for
    a team read whole (its name the team's, no **Open**); `stuck_onto_boards` lays it on the line's own row where the
    page holds one, which is then drawn in its place. A moved repo's answered
    entry is keyed `board:<repo>#TD-n`, its work *your answer on <repo>'s TD-n*, and has no line to be drawn on (§4.4b).

    A `pr:<repo>#<n>` entry (an open pull request, after the cut-over, TD-3152) is a row here: its work *<repo>'s PR
    #<n>*, with *(<TD-n>, <stage>)* where a stage record carries it, on that entry's card, else on the card of the entry
    the pull request names (`item_home`); no actor where no session is read for it.

    A `needs_you` reason (TD-1497 slice 3) is a row carrying `under_pending`: `stuck_onto_holders` lays its words
    as a line under the actor's own pending row and drops it, never a row of its own; the same function lays the
    words of a stopped holder's actor under that holder's state row. A malformed host record costs rows, never the
    page."""
    at = now or datetime.now(UTC)
    out: list[dict[str, Any]] = []
    if not isinstance(stuck, Mapping):
        return out
    ids = None if records is None else {str(r.get("id") or "") for r in records if isinstance(r, Mapping)}
    for key, v in sorted(stuck.items()):
        if not isinstance(key, str) or not isinstance(v, Mapping):
            continue
        board, pr = key.startswith("board:"), key.startswith("pr:")
        if not board and not pr and not key.startswith("ask:"):
            continue
        reason, actor, work = v.get("reason"), v.get("actor"), v.get("work")
        repo = str(v.get("repo") or "") if board or pr else ""
        if pr:
            named = work.get("repo") if isinstance(work, Mapping) else None
            work = {"about": str(v.get("entry") or ""), "refs": [], "repo": str(named or repo), "pr": v.get("pr")}
            if not repo or not isinstance(v.get("pr"), int):
                continue
            if not isinstance(actor, Mapping):
                actor = {"id": "", "name": ""}
        if board:
            # a decided line: its work is the line (`stuck_onto_boards` names it from the row); a team read whole
            # has no actor, its name the team's (§6 rule 13 *What the person sees*)
            tid = key.partition("#")[2]  # `board:<repo>#TD-n`: a moved repo's answered entry, no line (§4.4b)
            work = {"about": tid, "refs": [tid] if tid else [], "repo": repo}
            if not repo or not isinstance(reason, Mapping):
                continue
            if not isinstance(actor, Mapping):
                actor = {"id": "", "name": str(reason.get("team") or "")}
        if not isinstance(reason, Mapping) or not isinstance(actor, Mapping) or not isinstance(work, Mapping):
            continue  # an ask with no `work` closed since the tick read it: the next reading drops it
        since = str(v.get("since") or "")
        aid = str(actor.get("id") or "")
        name = str(actor.get("name") or aid)
        if board and work.get("about"):
            what = f"your answer on {repo}'s {work['about']}"
        elif board:
            what = f"the decided line on {repo}'s board"
        elif pr:
            by = ", ".join(str(x) for x in (v.get("entry"), v.get("stage")) if x)
            what = f"{repo}'s PR #{v['pr']}" + (f" ({by})" if by else "")
        else:
            frm = str(work.get("from") or "")
            to = ", ".join(str(n) for n in work.get("to_names") or () if n) or name
            what = f"your ask to {to}" if frm == PERSON else f"{work.get('from_name') or frm}'s ask to {to}"
        why = (_stuck_queued if v.get("queued") else _stuck_reason)(reason, name, at)
        try:
            more = int(actor.get("more") or 0)
        except (TypeError, ValueError):
            more = 0
        base = why  # the reason as the cut compares it, before its `+n`
        if more > 0:
            why += f" (+{more})"
        age = _age(since, at)
        waiting = bool(v.get("waiting"))
        until = str(v.get("waiting_until") or "")
        refs = [str(r) for r in work.get("refs") or () if isinstance(r, str)]
        out.append(
            {
                "row": "stuck",
                "kind": "stuck",  # the row's own kind, as `ao card` prints it (§4.7)
                "id": key,
                "sid": key,
                "name": name,
                "actor": {"id": aid, "name": name, "host": str(actor.get("host") or "")},
                "reason_state": str(reason.get("state") or ""),
                "open": aid if aid and reason.get("state") != "gone" and (ids is None or aid in ids) else "",
                "work": {
                    "about": str(work.get("about") or ""),
                    "refs": refs,
                    "repo": str(work.get("repo") or ""),
                    **({"pr": work["pr"]} if pr else {}),
                },
                "work_words": what,
                "reason_words": why,
                "named": _stuck_named(v, work, reason, name),
                "reason_base": base,
                "head": said_text(_stuck_head(since, age, what)),
                "subject": kind_subject("stuck", what),
                "team": "",
                "at": since,
                "age": age,
                **_stuck_said({"at": since, "age": age, "reason_words": why}, what),
                **({"waiting": True} if waiting else {}),
                **({"waiting_until": until, "until_words": _left(until, at)} if until else {}),
                "find": " ".join(x for x in (name, "stuck", what, why) if x),
                **({"board_repo": repo} if board else {}),
                # the entries a lifts PR holds up, which home its row as they do its item (§6 rule 13 *its entry*)
                **({"lifts_held": list(v["lifts_held"])} if v.get("lifts_held") else {}),
                # its words are a line under the actor's own pending row, never a row (`stuck_onto_holders`)
                **({"under_pending": True} if reason.get("state") == "needs_you" else {}),
            }
        )
    return out


def _parts_of(it: Mapping[str, Any]) -> list[Any]:
    """A row's sentence as its parts: its plain text whole where its builder gave none."""
    return it.get("parts") or [str(it.get("text") or "")]


def _stuck_head(since: Any, age: Any, what: str) -> list[str | dict[str, str]]:
    """*stuck <age>: <the work>*, as `parts`: what a stuck row's sentence opens with, and a cut one is left with."""
    return ["stuck ", {"since": str(since or ""), "age": str(age)}, f": {what}"] if age else [f"stuck: {what}"]


def _stuck_said(r: Mapping[str, Any], what: str) -> dict[str, Any]:
    """A stuck row's sentence with `what` as its work, *stuck <age>: <the work> — <reason>*: its `text` and `parts`."""
    parts = [*_stuck_head(r.get("at"), r.get("age"), what), f" — {r.get('reason_words')}"]
    return {"text": said_text(parts), "parts": parts}


def _stuck_cut(it: Mapping[str, Any], first: Mapping[str, Any]) -> dict[str, Any]:
    """A stuck row's sentence whose reason `first`'s row already says: *stuck <age>: <the work> — <actor>, as on …*."""
    head = _stuck_head(it.get("at"), it.get("age"), str(it.get("work_words") or ""))
    parts = [*head, f" — {it.get('name')}, as on {first.get('work_words')}"]
    return {"text": said_text(parts), "parts": parts}


def board_work_words(b: Mapping[str, Any]) -> str:
    """A decided line as a stuck row names its work (§6 rule 13 *What the person sees*: *the One more round on
    TD-1437*): its decided answer, on the entry its `Context:` names, else on its repo's board."""
    decided = b.get("decided") if isinstance(b.get("decided"), Mapping) else {}
    answer = str(decided.get("text") or "").strip() or "decided line"
    refs = [str(x) for x in b.get("refs") or () if str(x).strip()]
    where = refs[0] if refs else f"{b.get('repo_name') or b.get('repo') or 'its repo'}'s board"
    return f"the {answer} on {where}"


def stuck_onto_boards(
    states: list[dict[str, Any]], boards: Collection[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """§6 rule 13 *What the person sees* (TD-1497 slice 2): a stuck decided line is drawn on its own row, never a
    second one — each `board:` stuck row (`stuck_rows`) whose line the page holds among `boards` (its `key`, in the
    repo of its `name`) is taken out of `states` and laid on that row as `stuck`: the line's sentence (its work
    the line's, `board_work_words`), its **Open**, its reason and `waiting_until`. `inbox_sections` then moves the
    row while it is a need. A `board:` row whose line the page does not hold stays a row of its own. Copies: the
    page's cached rows are never written."""
    at_ = {(str(b.get("key") or ""), str(b.get("name") or "")): i for i, b in enumerate(boards) if b.get("key")}
    out_boards = list(boards)
    kept: list[dict[str, Any]] = []
    for r in states:
        i = at_.get((str(r.get("id") or ""), str(r.get("board_repo") or ""))) if r.get("row") == "stuck" else None
        if i is None:
            kept.append(r)
            continue
        b = out_boards[i]
        what = board_work_words(b)
        if r.get("under_pending"):
            # a `needs_you` actor's words go under its own pending row, never onto the line (`stuck_onto_holders`):
            # the row stays a state, its work named by the line
            head = said_text(_stuck_head(r.get("at"), r.get("age"), what))
            kept.append({**r, "work_words": what, "head": head, **_stuck_said(r, what)})
            continue
        out_boards[i] = {
            **b,
            "stuck": {
                "id": r["id"],
                **_stuck_said(r, what),
                **({"named": r["named"]} if r.get("named") else {}),
                "work_words": what,
                "head": said_text(_stuck_head(r.get("at"), r.get("age"), what)),
                "age": r.get("age") or "",
                "open": r.get("open") or "",
                "name": r.get("name") or "",
                "actor": r.get("actor") or {},
                "reason_base": r.get("reason_base") or "",
                "at": r.get("at") or "",
                "reason_words": r.get("reason_words") or "",
                **({"waiting": True} if r.get("waiting") else {}),
                **({"waiting_until": r["waiting_until"]} if r.get("waiting_until") else {}),
            },
        }
    return kept, out_boards


def stuck_onto_handed(
    states: list[dict[str, Any]], handed: Collection[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """§6 rule 13 *What the person sees* (TD-1497 slice 4): a stuck handed entry is drawn on its own row, as a
    decided line is (`stuck_onto_boards`) — each `ask:<id>` stuck row whose ask is an entry the person handed a seat
    (`handed`, from `handed_rows`, by its `id`) is taken out of `states` and laid on that row as `stuck`: its
    sentence, **Open**, reason and `waiting_until`. `inbox_sections` then moves the row from *Waiting on them* to
    *Needs you* while it is a need. A `needs_you` actor's row is left a state (`stuck_onto_holders` lays its words
    under the actor's pending row). Copies: the page's cached rows are never written."""
    at_ = {f"ask:{e.get('id')}": i for i, e in enumerate(handed) if e.get("id")}
    out_handed = list(handed)
    kept: list[dict[str, Any]] = []
    for r in states:
        i = at_.get(str(r.get("id") or "")) if r.get("row") == "stuck" and not r.get("under_pending") else None
        if i is None:
            kept.append(r)
            continue
        out_handed[i] = {
            **out_handed[i],
            "stuck": {
                k: r[k]
                for k in (
                    "id",
                    "text",
                    "parts",
                    "work_words",
                    "head",
                    "open",
                    "name",
                    "actor",
                    "reason_base",
                    "at",
                    "age",
                    "named",
                )
                if k in r
            }
            | {"reason_words": r.get("reason_words") or ""}
            | ({"waiting": True} if r.get("waiting") else {})
            | ({"waiting_until": r["waiting_until"]} if r.get("waiting_until") else {}),
        }
    return kept, out_handed


def _holder_where(h: Mapping[str, Any]) -> str:
    """Where a holder's state row is drawn, as a stuck row on another surface names it (§6 rule 13): *on <TD-n>*,
    the claim its card draws it on, or *in the Inbox*."""
    if h.get("home") == "queue":
        return f"on {h.get('on_row') or 'its card'}"
    return "in the Inbox"


def _holder_rank(r: Mapping[str, Any]) -> int:
    """Which of a session's holder rows takes its stuck lines (§6 rule 13, TD-1856): its pending row
    (`NEEDS_YOU_ROWS`), then its restart row, then any other."""
    return 0 if r.get("row") in NEEDS_YOU_ROWS else 1 if r.get("row") == "restart" else 2


def stuck_onto_holders(out: dict[str, list[dict[str, Any]]], waiting_on: Callable[[Mapping[str, Any]], Any]) -> None:  # noqa: C901 — TD-3721
    """§6 rule 13 *What the person sees* (TD-1497 slice 3), after `item_home`: one counted item for one cause.

    - A `needs_you` actor's stuck words (a row carrying `under_pending`) are a line under its own pending row — its
      `permission`, `question` or `needs` state row, on a card as a holder row or in the Inbox — never a row: the
      row is dropped, and with no such row on the page (the record gone since the reading) it is drawn nowhere.
    - A stuck row, or a decided line's row moved while stuck (`stuck_onto_boards`), whose actor's stopped-holder state
      row (`HOLDER_ROWS`) is drawn **on the same surface** (both in the Inbox, or both on one card) is a line under
      that holder row alone: the stuck row is dropped, and the decided line's row goes back under *Waiting on them*
      (`waiting_on` its words), in no number. On two surfaces each row is drawn, the stuck words ending *— its holder
      row is on <TD-n>* or *— its holder row is in the Inbox* (`holder_where`, which `stuck_cut` keeps).

    A row at *waiting* (its `waiting`) is left as it is: it is in no number already. The holder row's
    `stuck_lines` are its lines, oldest first, the rest of one reason cut to *— <actor>, as on <first work>*.
    Rewrites `out` in place; its rows are the caller's copies."""
    holders: dict[str, dict[str, Any]] = {}  # a session's stopped holder's row, its pending one first
    pending: dict[str, dict[str, Any]] = {}  # …and its pending row alone, for a `needs_you` line
    for sec in ("needs", "steering", "waiting"):  # drawn live: a snoozed row never takes a need from its count
        for r in out[sec]:
            if r.get("row") in HOLDER_ROWS and not r.get("handed_row") and r.get("sid"):
                sid = str(r["sid"])
                if r.get("row") in NEEDS_YOU_ROWS:
                    pending.setdefault(sid, r)
                # by an explicit priority (TD-1856): a pending row first, then the restart row, then any other
                if sid not in holders or _holder_rank(r) < _holder_rank(holders[sid]):
                    holders[sid] = r
    lines: dict[str, list[dict[str, Any]]] = {}
    back: list[dict[str, Any]] = []
    for sec, rows in out.items():
        if sec == "snoozed":
            continue
        kept: list[dict[str, Any]] = []
        for r in rows:
            # a decided line's or a handed entry's row moved while stuck (TD-1497 slices 2, 4)
            moved = (r.get("row") == "board" or bool(r.get("handed_row"))) and isinstance(r.get("stuck"), dict)
            it = r if r.get("row") == "stuck" else r["stuck"] if moved else None
            if it is None:
                kept.append(r)
                continue
            aid = str((it.get("actor") or {}).get("id") or "")
            if r.get("under_pending"):
                if aid in pending:
                    lines.setdefault(aid, []).append(it)
                continue  # never a row of its own, at *waiting* too
            h = holders.get(aid) if aid else None
            if it.get("waiting") or h is None:
                kept.append(r)
                continue
            same = h.get("home") == r.get("home") and (h.get("home") != "queue" or h.get("on_card") == r.get("on_card"))
            if not same:
                it["holder_where"] = _holder_where(h)
                it["parts"] = [
                    *_parts_of(it),
                    f" — its holder row is {it['holder_where']}",
                ]
                it["text"] = said_text(it["parts"])
                if it is r:
                    r["find"] = " ".join(x for x in (str(r.get("name") or ""), "stuck", r["text"]) if x)
                kept.append(r)
                continue
            lines.setdefault(aid, []).append(it)
            if moved:
                # the line's own row stays where it was, under *Waiting on them*, in no number — but a handed entry
                # that came back `blocked` was a need before it was stuck, and stays one (TD-1497 slice 4)
                row = {k: v for k, v in r.items() if k not in ("stuck", "standing")}
                if row.get("handed_row") and _outcome_of(row).get("state") == "blocked":
                    kept.append(row)
                else:
                    back.append(row if row.get("handed_row") else {**row, "waiting_on": waiting_on(row)})
        out[sec] = kept
    if back:  # in `inbox_sections`' order for *Waiting on them*
        out["waiting"] = sorted(
            [*out["waiting"], *back], key=lambda e: str(e.get("closed_at") or e.get("answered_at") or e.get("at") or "")
        )
    for aid, its in lines.items():
        first: dict[str, Mapping[str, Any]] = {}
        drawn: list[dict[str, Any]] = []
        for it in sorted(its, key=lambda x: str(x.get("at") or "")):
            base = str(it.get("reason_base") or "")
            said = {"text": str(it.get("text") or ""), "parts": _parts_of(it)}
            if base in first:
                said = _stuck_cut(it, first[base])
            else:
                first[base] = it
            named = {"named": it["named"]} if it.get("named") else {}
            drawn.append({"id": str(it.get("id") or ""), **said, **named})
        # a session's pending row is its holder's row where it has one, so every line meets one row
        (pending.get(aid) or holders[aid])["stuck_lines"] = drawn


def stuck_cut(rows: list[dict[str, Any]]) -> None:
    """§6 rule 13 *What the person sees*: several stuck rows on one surface (one card, or the Inbox) with the same
    actor and reason draw the first by its `since` in full and the rest with the reason cut to *— <actor>, as on
    <first work>*, so one parked seat reads once. Chosen per surface at render (after `item_home`), never stored;
    rewrites `text` in place. The reason is its words (`reason_base`, before the `+n`), so two causes of one state
    never cut against each other; the caller passes one section's rows, so a row at *waiting* never cuts a counted
    one. A decided line's row carrying the stuck words (`stuck_onto_boards`, TD-1497 slice 2) takes part by its
    `stuck`, whose `text` is the line under it. A row with no actor name (a decided line's job read with no holder,
    TD-2539, or a team with no name) is never cut: no actor reads once there, and its reason is its own."""
    first: dict[tuple[str, str, str], dict[str, Any]] = {}
    found = [
        (r, r if r.get("row") == "stuck" else r["stuck"])
        for r in rows
        if r.get("row") == "stuck"
        or ((r.get("row") == "board" or r.get("handed_row")) and isinstance(r.get("stuck"), dict))
    ]
    for r, it in sorted(found, key=lambda p: str(p[1].get("at") or "")):
        if not str(it.get("name") or ""):
            continue
        surface = str(r.get("on_card") or "") if r.get("home") == "queue" else ""
        k = (surface, str((it.get("actor") or {}).get("id") or ""), str(it.get("reason_base") or ""))
        if k not in first:
            first[k] = it
            continue
        it.update(_stuck_cut(it, first[k]))
        if it.get("holder_where"):  # on two surfaces, the stuck words still say where the holder's row is
            it["parts"] = [
                *_parts_of(it),
                f" — its holder row is {it['holder_where']}",
            ]
            it["text"] = said_text(it["parts"])
        if it is r:
            r["find"] = " ".join(x for x in (str(r.get("name") or ""), "stuck", r["text"]) if x)


def _stuck_named(v: Mapping[str, Any], work: Mapping[str, Any], reason: Mapping[str, Any], name: str) -> list[str]:
    """What a stuck row's sentence names (§4.5 screen 12's second table): the sessions, the entry and its refs, the
    pull request, and a reason given — never its own wording."""
    named = [name, str(work.get("from_name") or ""), *(str(x) for x in work.get("to_names") or ())]
    named += [str(work.get("about") or ""), *(str(x) for x in work.get("refs") or ()), str(v.get("entry") or "")]
    if v.get("pr"):
        named.append(f"#{v['pr']}")
    if reason.get("state") == "unfillable":
        named.append(str(reason.get("why") or ""))
    elif reason.get("state") == "team":
        named.append(str(reason.get("team") or ""))
    return [x for x in dict.fromkeys(named) if x and x != PERSON]


# the fixed words an order's reason is made of where no check or verdict gave one (`workorders.sync_reason`,
# `handed_reason`)
_FIXED_REASONS = ("conflicting", "draft", "CI never ran", "a check failed", "review and merge it",
                  "green: review and merge it")  # fmt: skip


def _reason_named(reason: Any) -> str:
    return ", ".join(x for x in str(reason or "").split(", ") if x not in _FIXED_REASONS)


def _pr_named(e: Mapping[str, Any], n: int) -> list[str]:
    """What a red PR row's sentence names: the number, the failing checks or a verdict's reason, a lifts PR\'s why,
    the ids a sweep's words hold, the author."""
    named = [f"#{n}", str(e.get("author") or "")]
    if e.get("sync") or e.get("handed"):
        named.append(_reason_named(e.get("reason")))
    elif e.get("lifts"):
        named.append(str(e.get("lifts_why") or ""))
    elif e.get("sweep"):
        named += sorted(queue_mod.refs(str(workorders_mod.sweep_words(e)[1]), _s(e.get("repo"))))
    else:
        named += [str(x) for x in e.get("failing") or ()]
    return [x for x in named if x]


def _login_named(p: Mapping[str, Any], n: int) -> list[str]:
    """What another login's PR row names: the number, the login, a sync's verdict or the failing checks."""
    named = [f"#{n}", str(p.get("author") or "")]
    if p.get("sync"):
        named.append(str(p.get("sync_why") or _reason_named(workorders_mod.sync_reason(dict(p)))))
    elif not p.get("conflicting") and p.get("checks") == "red":
        named += [str(x) for x in p.get("failing") or ()]
    return [x for x in named if x]


def ci_not_run_kinds(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with **Open**'s `url`, each owner's billing page (`billing_url`). Blocking on a first read."""
    return [{**r, "url": billing_url(str(r.get("owner") or ""))} for r in rows]


WORK_IDS = 5  # §4.5a *Inbox row: team start*: five ids at most, then *and n more*
# §4.5a *Inbox row: team start*, a stopped team's: the words after *stopped*, by `stopped.by` (TD-781)
STOPPED_BY = {"person": " by you", "until": " at its stop time", "taken": ": another home has its work"}


def work_ids(mark: Mapping[str, Any]) -> list[str]:
    """The ids of one `work_waiting` mark, each once, in its members' order (§6 rule 8)."""
    members = mark.get("members") if isinstance(mark.get("members"), Mapping) else {}
    return list(dict.fromkeys(str(i) for ids in members.values() if isinstance(ids, list) for i in ids))


def work_seats_held(mark: Mapping[str, Any], records: Iterable[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """A mark's held part (§6 rule 8, `seats_held`, TD-1564): each seat a stopped team's hold keeps questions on,
    `{id, name, n, words}` in the mark's order — *n questions wait on <seat name>*, the name the page's record for
    that id gives, the id itself where it holds none. Never the mark's `held`, rule 8's start bound."""
    got = mark.get("seats_held") if isinstance(mark.get("seats_held"), Mapping) else {}
    names = {str(r.get("id")): str(r.get("name") or "") for r in records if isinstance(r, Mapping) and r.get("id")}
    out = []
    for sid, n in got.items():
        try:
            n = int(n)
        except (TypeError, ValueError):
            continue
        if n < 1:
            continue
        name = names.get(str(sid)) or str(sid)
        words = f"{n} question{'' if n == 1 else 's'} wait{'s' if n == 1 else ''} on {name}"
        out.append({"id": str(sid), "name": name, "n": n, "words": words})
    return out


def work_questions(mark: Mapping[str, Any]) -> list[dict[str, str]]:
    """A mark's question ends (§6 rule 8 *A question's end is work*, TD-274), each `{name, kind, ref,
    how, words}`: *designer-ao-1's steer about TD-222 lapsed to its default*, *… ask about TD-222 was
    answered*. Only a `steer` lapses, so a mark that names no kind reads a lapse as one and an
    answer as a *question*. Every part is the home's reading, never text a session wrote."""
    got = mark.get("questions") if isinstance(mark.get("questions"), list) else []
    out = []
    for q in got:
        if not isinstance(q, Mapping) or not q.get("ref"):
            continue
        how = str(q.get("how") or "")
        kind = str(q.get("kind") or ("steer" if how == "lapsed" else "question"))
        end = "lapsed to its default" if how == "lapsed" else "was answered"
        name, ref = str(q.get("name") or "a member"), str(q["ref"])
        out.append({"name": name, "kind": kind, "ref": ref, "how": how, "words": f"{name}'s {kind} about {ref} {end}"})
    return out


def work_held(held: Any, now: datetime) -> str:
    """`work_held_said`'s words, plain."""
    return said_text(work_held_said(held, now))


def work_held_said(held: Any, now: datetime) -> list[str | dict[str, str]]:  # noqa: C901 — TD-3721
    """Why rule 8's start was held back, in the row's words (§4.5a *Inbox row: team start*), from the
    mark's `held: {why, …}`, as `parts` — none for no hold, which is `on_work: ask`'s row."""
    if not isinstance(held, Mapping):
        return []
    why = held.get("why")
    if why == "usage":
        over = f"{held.get('profile') or 'its profile'} is over its line"
        # nothing more with no reset on the hold, or one already past
        return [over, *([ends_in(held["resets"], now, ", resets in ")] if held.get("resets") else [])]
    if why == "until":
        return ["its stop time has passed"]
    if why == "day":
        n = held.get("count")
        return [f"started {n} time{'' if n == 1 else 's'} today and found no work"]
    if why == "early":
        ago = aged(held.get("started"), now)
        return ["started ", *([ago, " ago"] if ago["age"] else ["just now"]), " and wound down again"]
    if why == "link":
        got = held.get("hosts")  # every down host; an older home names one, as `host`
        down = [str(h) for h in got if h] if isinstance(got, list) else []
        if len(down) > 1:
            return [f"{', '.join(down[:-1])} and {down[-1]} are unreachable"]
        return [f"{(down[0] if down else held.get('host')) or 'a host'} is unreachable"]
    if why == "tmux":
        return ["the tmux server's unit is not running"]
    if why == "adapter":  # a member's tool, in the card's own words (§4.3, TD-3443)
        return [f"no {held.get('adapter')} adapter on {held.get('host')}"]
    if why == "ok":  # a member's tool needs the person's OK (§4.3, TD-3522)
        return [f"{adapters.tool_label(str(held.get('adapter') or ''))} needs your OK on Tools"]
    if why == "nothing":
        return ["no record to start"]
    if why == "balance":
        lines = balance_mod.crossed_words(dict(held))
        return ["its repo is over its line" + (f": {lines}" if lines else "")]
    return [str(why or "held")]


def work_rows(
    work: Mapping[str, Any] | None,
    wound: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    records: Iterable[Mapping[str, Any]] = (),
    on_work: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: team start** (§6 rule 8, TD-227 slice 3): one row per wound-down
    team whose lanes gained work, from the home's `work_waiting` (`work` on the `host` read) —
    *`<team>` · wound down <t> · its lanes gained n entries: TD-213, TD-214, TD-223*, five ids at
    most and *and n more*, each a link to the Repo page's entry made with the mark's `repo`. Every
    part is a structured reading, never text a session wrote. `wound` is `{team: instant}`, the
    card's own *wound down* reading; a team it does not name is drawn without the time. Under
    *Needs you*, counted, aged from the mark's `at`; under `on_work: start` the home keeps the mark
    only while a bound holds the start back, and the row says which (`held`). Keyed `work:<team>`
    in the attention store, so Snooze is by time alone.

    **A team that runs on** (§6 rule 8 *A member that finished while its team runs on*, TD-466): a
    team `wound` does not name, whose mark names members, reads *`<team>` · grinder-ao-1 finished <t>
    · its lane gained …* — each named member by its record's name and the instant it closed, from
    `records` (the page's own list) — and is `running`, so its **Start** posts `work_start`.

    **A team that stopped** (§6 rule 8 *A team that stopped*, TD-781: the mark carries `stopped: {by,
    at}`) is never read as one that runs on: *`<team>` · stopped by you <t> · its lanes gained …*, *by
    you* for `person`, *at its stop time* for `until`, nothing for `other`, `<t>` its `stopped.at`
    (`wound_down`, as the wound-down row's), and under `on_work: start` (`on_work`, the team's setting
    as `uiconf` last read it) *· not started: a stopped team is started by Start*. Its **Start** is the
    card's. `stopped` is its `by`; one the person stopped is `later`, which **Needs you** never takes."""
    at = now or datetime.now(UTC)
    on_work = on_work or uiconf.team_on_work
    out: list[dict[str, Any]] = []
    for team, mark in sorted((work or {}).items()):
        if not isinstance(mark, Mapping):
            continue
        # a question's end is its own clause, before the ids where both stand (TD-274)
        asked = work_questions(mark)
        refs = {q["ref"] for q in asked}
        ids = [i for i in work_ids(mark) if i not in refs]
        # questions waiting on a held seat (TD-1564): a clause after the entries, and alone a held-only row
        seats = work_seats_held(mark, records)
        if not ids and not asked and not seats:
            continue
        held_only = bool(seats) and not ids and not asked
        stopped = mark.get("stopped") if isinstance(mark.get("stopped"), Mapping) else None
        by = str(stopped.get("by") or "other") if stopped else ""
        # a stopped team's instant is its stop's, never the card's *wound down* (TD-781)
        down = (str(stopped.get("at") or "") or None) if stopped else (wound or {}).get(team)
        repo = Path(str(mark.get("repo") or "")).name
        held_parts = work_held_said(mark.get("held"), at)
        held = said_text(held_parts)
        if held_only and on_work(str(team)) == "start":
            held = "questions alone start no team"  # a held-only mark never reaches the start (§6 rule 8, TD-1564)
        elif stopped and not held and on_work(str(team)) == "start":
            held = "a stopped team is started by Start"  # rule 8 never starts it (§6, TD-781)
        if held != said_text(held_parts):
            held_parts = [held]
        n = len(ids)
        finished = work_finished(str(team), mark, records) if wound is not None and not down and not stopped else []
        lanes = ("its lane" if len(finished) == 1 else "their lanes") if finished else "its lanes"
        said = f"{lanes} gained {n} entr{'y' if n == 1 else 'ies'}: {', '.join(ids[:WORK_IDS])}" if ids else ""
        if n > WORK_IDS:
            said += f" and {n - WORK_IDS} more"
        said = "; ".join([*(q["words"] for q in asked), *([said] if said else [])])
        said = " · ".join([*([said] if said else []), *(s["words"] for s in seats)])
        who = ", ".join(f"{f['name']} finished" + (f" {f['at']}" if f["at"] else "") for f in finished) or (
            "stopped" + STOPPED_BY.get(by, "") if stopped else "wound down"
        )
        out.append(
            {
                "row": "work",
                "sid": f"work:{team}",
                "id": f"work:{team}",
                "name": str(team),
                "team": str(team),
                # §4.10 *A subject on every entry*: *lanes gained 3 entries · ao-grind*; a row of
                # questions alone has no count to give, so its kind is the row's own, *team start*
                "subject": kind_subject(
                    f"lanes gained {n} entr{'y' if n == 1 else 'ies'}" if n else "team start", team
                ),
                "at": str(mark.get("at") or ""),
                "age": _age(mark.get("at"), at),
                "wound_down": str(down) if down else "",
                "repo": repo,
                "ids": ids[:WORK_IDS],
                "more": max(0, n - WORK_IDS),
                "n": n,
                "questions": asked,
                "seats_held": seats,
                "held_only": held_only,  # Start and Snooze ▾ alone: nothing stored to Dismiss (TD-1564)
                "held": held,
                "held_parts": held_parts,
                "running": bool(finished),
                "finished": finished,
                "stopped": by,
                "stopped_words": STOPPED_BY.get(by, ""),
                # under Later, uncounted and never told (§6 rule 8, TD-781); a held-only row by its `seats_held_by`
                "later": (mark.get("seats_held_by") == "person") if held_only else by == "person",
                "lanes": lanes,
                "text": f"{team} · {who} · {said}" + (f" · not started: {held}" if held else ""),
                "find": " ".join(x for x in (str(team), "team start", who, said, held) if x),
            }
        )
    return out


def lanes_hold(got: Mapping[str, Any] | None) -> list[str] | None:
    """The distinct ids a `teamrun.lanes` reading matched (§6 rule 8 *A team with no record*, TD-781), or
    None where it says nothing: no reading, or a lane whose ledger could not be read — *unknown*, never empty."""
    if not got or any(r.get("n") is None for r in (got.get("roles") or {}).values()):
        return None
    return [str(i) for i in got.get("ids") or []]


def lanes_rows(
    teams: Iterable[Mapping[str, Any]],
    readings: Mapping[str, Any],
    records: Iterable[Mapping[str, Any]] = (),
    on_work: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """design §4.5a **Inbox row: team start**, a defined team with **no record** (§6 rule 8 *A team with
    no record*, TD-781): the client's own row, under *Later*, uncounted and never told — *`<team>` ·
    stopped · its lanes hold n entries: TD-119*, five ids at most and *and n more*, from `readings`, the
    `teamrun.lanes` reading by team. `teams` is the definitions' rows (`teamrun.rows`). A team is drawn
    when no **unattended** record in `records` carries its badge (a person's own session in the team does
    not take the row away), its `on_work` is `ask` or `start`, and its lanes were read and hold an entry.
    **Start** is the card's and **Snooze ▾** is kept under `lanes:<team>`; nothing is stored, so no Dismiss."""
    on_work = on_work or uiconf.team_on_work
    manned = {str(r.get("team") or "") for r in records if r.get("unattended") and r.get("team")}
    out: list[dict[str, Any]] = []
    for row in teams:
        team = str(row.get("name") or "")
        if not team or team in manned or on_work(team) not in ("ask", "start"):
            continue
        ids = lanes_hold(readings.get(team))
        if not ids:
            continue
        n = len(ids)
        said = f"its lanes hold {n} entr{'y' if n == 1 else 'ies'}: {', '.join(ids[:WORK_IDS])}"
        if n > WORK_IDS:
            said += f" and {n - WORK_IDS} more"
        out.append(
            {
                "row": "lanes",
                "sid": f"lanes:{team}",
                "id": f"lanes:{team}",
                "name": team,
                "team": team,
                "subject": kind_subject(f"lanes hold {n} entr{'y' if n == 1 else 'ies'}", team),
                "at": "",
                "repo": Path(str(row.get("repo") or "")).name,
                "ids": ids[:WORK_IDS],
                "more": max(0, n - WORK_IDS),
                "n": n,
                "questions": [],
                "later": True,  # under Later, uncounted and never told (§6 rule 8, TD-781)
                "text": f"{team} · stopped · {said}",
                "find": " ".join((team, "team start", "stopped", said)),
            }
        )
    return out


def work_finished(team: str, mark: Mapping[str, Any], records: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
    """The members a running team's mark names (§6 rule 8 *A member that finished while its team runs
    on*, TD-466), each `{name, at}` in the mark's order: the mark keys them by name, and the instant is
    the latest `closed_at` among the team's records under that name (a superseded record and its
    successor share one); a member the page holds no closed record of is drawn with no time."""
    members = mark.get("members") if isinstance(mark.get("members"), Mapping) else {}
    closed: dict[str, str] = {}
    for r in records:
        if isinstance(r, Mapping) and r.get("team") == team and r.get("closed_at"):
            name, at = str(r.get("name") or ""), str(r["closed_at"])
            closed[name] = max(closed.get(name, ""), at)
    return [{"name": str(m), "at": closed.get(str(m), "")} for m in members]


def work_note(
    mark: Any, now: datetime | None = None, records: Iterable[Mapping[str, Any]] = ()
) -> dict[str, Any] | None:
    """design §4.5a team card **work waiting** note (§6 rule 8): *n entries waiting since <t>* beside
    *wound down <t>*, its tooltip the ids by member, and *· n questions wait on <seat name>* for each seat the
    mark's `seats_held` names (TD-1564; `records` the page's, to name the seat) — `{n, at, age, title, seats}`,
    `n` 0 for a held-only mark, which draws its held clauses alone; None for no mark, or one with neither."""
    if not isinstance(mark, Mapping):
        return None
    ids, seats = work_ids(mark), work_seats_held(mark, records)
    if not ids and not seats:
        return None
    members = mark.get("members") if isinstance(mark.get("members"), Mapping) else {}
    by = "; ".join(f"{m}: {', '.join(str(i) for i in got)}" for m, got in members.items() if isinstance(got, list))
    # a question's end is counted as one of the n and named in the tooltip (TD-271, TD-274)
    by = "; ".join([by, *(q["words"] for q in work_questions(mark))]) if by else by
    return {
        "n": len(ids),
        "at": str(mark.get("at") or ""),
        "age": _age(mark.get("at"), now or datetime.now(UTC)),
        "title": by,
        "seats": seats,
    }


def work_started(members: Collection[Mapping[str, Any]], now: datetime | None = None) -> dict[str, Any] | None:
    """design §4.5a team card **work waiting** note on a live team: *started <t> for TD-213 and 2
    more*, from the newest `restarts` entry `why: work` on the team's live records (rule 8's start
    writes one on every record it replays) — `{at, age, first, more}`, or None. A start whose
    replays partly failed adds `n`, `of` and `failed`: every entry of one start carries its `start`
    instant and `of`, the records it set out to replay, and a failed replay leaves its entry, with
    `error`, on the ended record — *· 2 of 3 records started — manager-ao-1 did not*."""
    marks = [
        e
        for m in members
        if not is_ended(m)
        for e in (m.get("restarts") or [])
        if isinstance(e, Mapping) and e.get("why") == "work" and e.get("at") and not e.get("error")
    ]
    if not marks:
        return None
    last = max(marks, key=lambda e: str(e["at"]))
    ids = [str(i) for i in last.get("ids") or []]
    out: dict[str, Any] = {
        "at": str(last["at"]),
        "age": _age(last["at"], now or datetime.now(UTC)),
        "first": ids[0] if ids else "",
        "more": max(0, len(ids) - 1),
    }
    start, of = last.get("start"), last.get("of")
    if start and isinstance(of, int):  # a home before the count writes neither, and the note says nothing of it
        same = [
            (m, e)
            for m in members
            for e in (m.get("restarts") or [])
            if isinstance(e, Mapping) and e.get("why") == "work" and e.get("start") == start
        ]
        # a failed replay's entry goes with the record's history onto whatever starts it later (a
        # crash restart, a person's Start), so a name that is live now did come up, whatever it carries
        up = {str(m.get("name") or m.get("id") or "") for m in members if not is_ended(m)}
        names = (str(m.get("name") or m.get("id") or "") for m, e in same if e.get("error"))
        failed = [n for n in dict.fromkeys(names) if n not in up]
        if failed:
            out.update(n=of - len(failed), of=of, failed=failed)
    return out


def board_due_now(it: Mapping[str, Any]) -> bool:
    """Whether a reader's item is **due now** (§4.5 screen 6 *The board's horizon*): what the
    `--due-only` read surfaced, and so a counted *Needs you* row under every mode — a decided item
    whatever its date, one whose date could not be read (`due_error`), one due today or earlier; an
    undecided `fyi` item never (the reader's own `surfaces_at_start`, read here from its fields)."""
    if it.get("kind") == "fyi" and not it.get("decided"):
        return False
    return bool(it.get("decided")) or bool(it.get("due_error")) or it.get("overdue_days") is not None


def board_body(text: str, it: Mapping[str, Any]) -> str:
    """A board row's body (§4.5a *answers*, TD-255): the item's words as the reader gives them (its record's
    `text`). Its `Answers`, `Decided`, `Due`, `Context` and replies are the record's own fields (ledgerboard v3.0,
    TD-1881), drawn as the row's buttons, its *decided* line, its due words and its details, so the words carry
    none of them: nothing is cut from the prose here."""
    return text


def _board_split(body: str, it: Mapping[str, Any]) -> tuple[str, str, list[dict[str, str]]]:
    """A board item's `(text, context, replies)`: its words, its `Context` and the person's replies, each from the
    reader's record of the item (ledgerboard v3.0, TD-1881) — never cut out of a line."""
    replies = [
        {"by": str(r.get("by") or ""), "date": str(r.get("date") or ""), "text": str(r.get("text") or "")}
        for r in it.get("replies") or ()
        if isinstance(r, dict) and str(r.get("text") or "").strip()
    ]
    context = str(it.get("context") or "").strip().rstrip(" .")
    return body.strip(), context, replies


def board_text(body: str, it: Mapping[str, Any]) -> dict[str, Any]:
    """A board row's text as the row draws it (§4.5a *Inbox board row: text*, TD-279), from its
    `board_body`: `lead`, up to the end of its bold head and the sentence after it (`fold_head`),
    and `rest`, under *details*, ending with the line's `Context:` as a paragraph of its own; the
    `Due:` is the row's due words and goes, and the person's replies are `replies`, drawn under the
    text — from the reader's field, so a reader that gives none leaves them in the text. Display
    only: nothing here is a control."""
    text, context, replies = _board_split(body, it)
    lead, rest = rendermod.fold_head(text)
    rest = rendermod.part_heads(rest)  # a walk's **Part:** heads each open a paragraph
    if context:
        rest = f"{rest}\n\nContext: {context}" if rest else f"Context: {context}"
    for r in replies:
        d = _civil(r["date"])
        r["date"] = f"{d:%b} {d.day}" if d else r["date"]
    return {"lead": lead, "rest": rest, "replies": replies}


# a `Context:` reference into a named repo — `<repo>#TD-n` or `<repo>#n` — read for a card's *in <repo>*
_REPO_REF = re.compile(r"(?<![\w/.#-])(?P<repo>[A-Za-z0-9][\w.-]*)#(?:" + entryid.ID + r"|\d+)\b")


def _item_prefix(it: Mapping[str, Any]) -> str:
    """A v3 item's prefix as a v2 line wrote it before its words — its kind, its `Added` day and *(session `<name>`
    on <host>)* — from the record's fields (ledgerboard v3.0, TD-1881), for a card's *context*; '' with none."""
    session = str(it.get("session") or "")
    host = str(it.get("host") or "")
    who = f"(session `{session}`{f' on {host}' if host else ''})" if session else ""
    return " ".join(x for x in (str(it.get("kind") or ""), str(it.get("added") or ""), who) if x)


def board_consequences(it: Mapping[str, Any]) -> list[str]:
    """A board item's `consequences` in step with its offered answers (§4.10 *The answers' split*, TD-3269): the
    reader's own list, which it splits each `Answers:` line into on its first ` — `, kept beside each answer the row
    keeps (a blank one dropped, as `answers` drops it), '' where the reader gives none. Nothing stored changes, and a
    press still sends the label."""
    got = it.get("consequences") if isinstance(it.get("consequences"), list) else []
    return [
        str(got[i] or "").strip() if i < len(got) else ""
        for i, a in enumerate(it.get("answers") or ())
        if str(a).strip()
    ]


def board_card(body: str, it: Mapping[str, Any], repo: str) -> dict[str, str]:
    """A board item as a Queue card draws it whole (§4.5 screen 12 *An item's shape*, *A board item says where
    its task is*; TD-1066, built by TD-1245): `sentence`, its bold head (`head_split`; a line with none, the
    line before its `Context:`); `leads`, the line's next sentence after the head where the item has no
    `Answers:`; `context`, under *context* — the prefix (kind, date, *(session … on <host>)*, from the record's
    fields, TD-1881), the rest of the item's words and its `Context`; and `in_repo`, the first repo other than
    `repo` the `Context:` names (`<repo>#TD-n`, `<repo>#n`), else "". Display only: nothing here is a control."""
    text, context, _ = _board_split(body, it)
    prefix, head, leads, after = rendermod.head_split(text)
    prefix = prefix or _item_prefix(it)
    if it.get("answers"):
        leads, after = "", f"{leads} {after}".strip()
    here = repo.lower()
    in_repo = next((m.group("repo") for m in _REPO_REF.finditer(context) if m.group("repo").lower() != here), "")
    parts = [prefix, rendermod.part_heads(after), f"Context: {context}" if context else ""]
    return {
        "sentence": head,
        "leads": leads,
        "context": "\n\n".join(p for p in parts if p),
        "in_repo": in_repo,
    }


def live_look(it: Mapping[str, Any]) -> bool:
    """Whether a board item's answers are cadence's fixed pair for a live look (§3.5, design §4.5a
    **Works** / **Not right…**): a `look` (cadence §3.3's kind for it, dev-cadence TD-082) or a
    `watch` written before that kind (TD-292), whose two answers are *Works* and the form *Not
    right: <what>*. Anything else — a third answer, another kind, a complete *Not right: wrong
    repo* — is ordinary answer buttons."""
    return board_mod.live_look_pair(str(it.get("kind") or ""), it.get("answers"))


# §4.5a **Inbox row: a look** (§4.10 *A look*, TD-292 slice 3): the one directory a look's screenshots
# are served from, and the names that may be asked of it — the shape and the count the host agent
# checks a look's `shots` against (`mail`, TD-292 slice 2). The reading itself is `sessionorc.shots`,
# the one the host agent makes for another host (TD-300): the look's commit, its branch, then origin's
# default branch (§4.10 *A look's shots are the pushed commit's*, TD-1307).
SHOT_DIR = shots_mod.SHOT_DIR
SHOT_NAME = mail_mod.SHOT_NAME
SHOTS_MAX = mail_mod.SHOTS_MAX
SHOT_TTL = 60.0  # seconds a screenshot's presence is kept: a row is redrawn on every poll
# (repo, name, shots_at, shots_ref) → (when, present, the branch's fetch count then): a fetch's end
# drops every look on its branch at once (`shots.fetch_gen`)
_shot_seen: dict[tuple[str, str, str, str], tuple[float, bool, int]] = {}
SHOT_WAIT = 2.0  # seconds a row waits for another host's answer: a hung node holds the Inbox no longer
_shot_host_down: dict[str, float] = {}  # a host that did not answer, by when: not asked again for `SHOT_TTL`
shot_root = shots_mod.root_of
shot_bytes = shots_mod.read
shot_read_from = shots_mod.read_from


def _shot_on_origin(root: Path, name: str, at: str = "", ref: str = "") -> bool:
    """Whether this host's checkout `root` holds the look's `name` at its commit `at`, its branch
    `ref` or origin's default branch — the presence read, which may fetch the branch in the
    background (`shots.locate`) — kept `SHOT_TTL`, or until a fetch of `ref` ends."""
    key, now = (str(root), name, at, ref), time.monotonic()
    gen = shots_mod.fetch_gen(root, ref) if at and ref else 0
    when, seen, was = _shot_seen.get(key, (0.0, False, gen))
    if now - when > SHOT_TTL or was != gen:
        seen = shots_mod.exists(root, name, at, ref, fetch=True)
        _shot_seen[key] = (now, seen, gen)  # the count before the read: a fetch ending during it reads again
    return seen


def _shot_on_host(host: str, repo: str, name: str, at: str = "", ref: str = "") -> bool:
    """The same test for a repo another host registers (TD-300): `host_shot` with `head`, asked
    through the home and kept `SHOT_TTL` as this host's is, waiting `SHOT_WAIT` and no longer. A host
    that cannot be asked, or does not answer in time, reads as not holding it — the row draws the
    name alone — and is not asked again, for any name, for `SHOT_TTL`. Asked with `at`, a reply that
    does not echo it is a node that predates the look's commit (TD-1307): the name alone, never the
    default branch's file in the commit's place."""
    key, now = (f"{host}:{repo}", name, at, ref), time.monotonic()
    when, seen, _ = _shot_seen.get(key, (0.0, False, 0))
    if now - when > SHOT_TTL:
        if now - _shot_host_down.get(host, -SHOT_TTL - 1.0) <= SHOT_TTL:
            return False
        try:
            got = call_sync("host_shot", host=host, repo=repo, name=name, at=at, ref=ref, head=True, _timeout=SHOT_WAIT)
            got = got if isinstance(got, dict) else {}
            seen = bool(got.get("exists")) and (not at or got.get("at") == at)
        except Exception:  # noqa: BLE001 — whatever the transport raised, the image is not drawn
            _shot_host_down[host] = now
            seen = False
        _shot_seen[key] = (now, seen, 0)
    return seen


def look_shots(shots: Any, repo: str, host: str = "", at: Any = "", ref: Any = "") -> list[dict[str, str]]:
    """A look's screenshots as its row draws them (§4.5a **Inbox row: a look**): each of the
    envelope's `shots`, in the order sent, at most four — `name`, the file's name, and `url`, the
    image's address on this page when the sender's repo (`repo`, a registered checkout's name) holds
    the file at the look's commit (`at`, its `shots_at`), its branch (`ref`, its `shots_ref`) or
    origin's default branch, else "" and the row draws the name alone. The repo is read where the
    sender runs: this host's registry, or — `host`, the sender's record's, when it is another — that
    host's through the home (TD-300). `at` and `ref` are the stored entry's, cleaned; the address
    carries them, so the image is read in the same order. A path outside `docs/mockups/reviews/` has
    no address, whatever its name."""
    if not isinstance(shots, list):
        return []
    at, ref = shots_mod.where(at, ref)
    there = host if host and host != host_name() else ""
    root = None if there else shot_root(repo)
    query = "&".join(f"{k}={quote(v, safe='')}" for k, v in (("host", there), ("at", at), ("ref", ref)) if v)
    out: list[dict[str, str]] = []
    for raw in shots[:SHOTS_MAX]:
        if not isinstance(raw, str) or not raw.strip():
            continue
        p = Path(raw.strip().removeprefix("./"))
        url = ""
        named = bool(repo) and p.parent == SHOT_DIR and bool(SHOT_NAME.fullmatch(p.name))
        if named and (
            (there and _shot_on_host(there, repo, p.name, at, ref))
            or (not there and root is not None and _shot_on_origin(root, p.name, at, ref))
        ):
            url = f"/repo/{quote(repo)}/shot/{quote(p.name)}" + (f"?{query}" if query else "")
        out.append({"name": p.name, "url": url})
    return out


def look_pair(e: Mapping[str, Any]) -> bool:
    """Whether a mail row draws its answers as a live look's pair, **Works** / **Not right…**
    (§4.5a **Inbox row: a look**): an `ask` whose envelope carries `shots` and whose suggested
    answers are exactly *Works* and the form *Not right: <what>*. A look is known by its `shots`,
    never by its words; a `steer` look keeps its kind's row, and any other answers are ordinary."""
    shots = e.get("shots")
    answers = [" ".join(str(a).split()) for a in e.get("answers") or ()]
    return (
        e.get("kind") == "ask"
        and isinstance(shots, list)
        and any(isinstance(s, str) and s.strip() for s in shots)
        and len(answers) == 2
        and answers[0] == WORKS
        and ledgerboard.is_not_right_form(answers[1])
    )


def look_review(e: dict[str, Any], seat: str, seat_name: str, handed: Mapping[str, Mapping[str, Any]]) -> None:
    """§4.5a **Send to reviewer** (§4.10 *A look*, TD-292 slice 4b), on a look that is an open `ask`
    (it carries `shots`): with a reviewer already — `snoozed_for` names the `handed` `ask` that
    carries it — the row reads *with <seat> since <time>* from that entry in `handed` (by id, the
    holder's own copy the person's read lists), *a reviewer* where the read no longer lists it;
    otherwise the button is drawn when the sender's team has a techlead seat, `seat` being the id it
    takes as the page reads it from `org.yml` (the RPC, `sessionorc`'s own code, reads none) and `seat_name` its name.
    Any other entry is left as it is."""
    if not e.get("shots") or e.get("kind") != "ask" or not entry_open(e):
        return
    hid = str(e.get("snoozed_for") or "")
    if hid:
        h = handed.get(hid) or {}
        e["with_seat"] = str(h.get("holder_name") or h.get("holder") or "a reviewer")
        e["with_at"] = str(h.get("at") or "")
        e["with_since"] = _clock(h.get("at"))
        return
    if seat:
        e["review_seat"] = seat
        e["review_name"] = seat_name or seat


def look_seat(org: Any, team: str, fleet: Iterable[Mapping[str, Any]], here: str) -> tuple[str, str]:
    """The seat **Send to reviewer** hands a look to, and its name (§4.5a *Inbox row: a look*, TD-292 slice 4b,
    TD-2562): a first-shape team's techlead as this page reads it from `org.yml` (`teams.seat_id`); for a switched
    team, which names none there, its built-in tech lead (`techlead-<team>`) from the records the page holds, as
    `stage_seats.techlead_of` reads the graph — the one marked `builtin: techlead` for the team and superseded by
    none. `("", "")` where there is none."""
    t = org.teams.get(team) if team else None
    if t is not None and t.techlead is not None:
        seat = teams.seat_id(org, t, t.host or here, here)
        return seat, t.techlead.name if seat else ""
    if not team:
        return "", ""
    for o in fleet if isinstance(fleet, list) else ():
        if (
            isinstance(o, Mapping)
            and o.get("builtin") == stage_seats.TECHLEAD
            and o.get("team") == team
            and not o.get("superseded_by")
        ):
            return str(o.get("id") or ""), str(o.get("name") or o.get("id") or "")
    return "", ""


def board_head(text: str) -> str:
    """A board item's head, as the write-back's commit message names it: its first bold run, else
    the line, clipped."""
    words = ledgerboard.bold_head(text) or " ".join(text.split())
    return words if len(words) <= board_mod.HEAD_MAX else words[: board_mod.HEAD_MAX - 1].rstrip() + "…"


def delegated_for(delegate: Any, scope: Any) -> str:
    """Who answered for the person, as a row names it — *<delegate> for you (<scope>)* — or '' for the person's own
    answer (§4.5 screen 6, ledgerboard v3.4, TD-1939): a delegated `Decided:` is read as the person's, and the row
    names the delegate and the scope it answered under beside it."""
    who = str(delegate or "").strip()
    if not who:
        return ""
    within = str(scope or "").strip()
    return f"{who} for you ({within})" if within else f"{who} for you"


def _decided(it: Mapping[str, Any]) -> dict[str, str] | None:
    """The reader's `decided` as the row prints it — *decided: <text> · <date>*, then *· <delegate> for you
    (<scope>)* for a delegated answer alone (`for`, TD-1939) — or None."""
    got = it.get("decided")
    if not isinstance(got, dict) or not got.get("text"):
        return None
    d = _civil(got.get("date"))
    out = {"text": str(got["text"]), "date": f"{d:%b} {d.day}" if d else str(got.get("date") or "")}
    if who := delegated_for(it.get("decided_delegate"), it.get("decided_scope")):
        out["for"] = who
    return out


def _ahead_words(due: str, today: str, tag: str = "") -> str:
    """A not-yet-due item's due words, *due in 6 d · Oct 4*; an undated one's, *no due date*. An item
    that is not due now yet dated today or earlier — an undecided `fyi`, which the reader never
    surfaces as due — takes the reader's own words for it (*3d overdue*), never *due in -3 d*."""
    d, t = _civil(due), _civil(today)
    if d is None:
        return "no due date"
    if t is None:
        return f"due {d:%b} {d.day}"
    if d <= t:
        return tag or f"due {d:%b} {d.day}"
    return f"due in {(d - t).days} d · {d:%b} {d.day}"


def _civil(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v or ""))
    except ValueError:
        return None


# §4.5 screen 6 *A board item the person answered waits on them* (TD-303, built by TD-305): an
# answered row waits under *Waiting on them* until this many civil days from the answer's date, and
# then comes back to where it would be drawn unanswered, saying nobody has acted — `sessionorc`'s, where the
# Queue's board hold reads it too (TD-1368)
BOARD_WAIT_DAYS = queue_mod.BOARD_WAIT_DAYS


def board_answered(it: Mapping[str, Any], today: str) -> dict[str, Any]:
    """Whom a reader's item waits on (§4.5 screen 6 *A board item the person answered waits on
    them*), from the reader's fields and never the prose: `answered` is `decided` when the reader
    says `waiting_on: session` (a reader that gives no `waiting_on`: its `decided`), else `replied`
    when an undecided item carries `replies`, else empty; `answered_at` the answer's date — the
    `decided` date, the last reply's — and `stale` whether `BOARD_WAIT_DAYS` or more civil days lie
    between it and the reader's `today`, with `stale_line` the words the row then says. A date that
    does not parse reads as not stale."""
    decided = it.get("waiting_on") == "session" if "waiting_on" in it else bool(it.get("decided"))
    replies = [r for r in it.get("replies") or () if isinstance(r, dict) and str(r.get("text") or "").strip()]
    if decided:
        got = it.get("decided")
        how, at = "decided", str(got.get("date") or "") if isinstance(got, dict) else ""
    elif replies:
        how, at = "replied", str(replies[-1].get("date") or "")
    else:
        return {"answered": "", "answered_at": "", "stale": False, "stale_line": ""}
    d, t = _civil(at), _civil(today)
    days = (t - d).days if d and t else None
    stale = days is not None and days >= BOARD_WAIT_DAYS
    line = f"{how} {d:%b} {d.day} — no session has acted in {days} d" if stale and d else ""
    return {"answered": how, "answered_at": at, "stale": stale, "stale_line": line}


def board_waiting_on(
    r: Mapping[str, Any], records: Collection[Mapping[str, Any]], now: datetime, starting: Collection[str] = ()
) -> str:
    """The *waiting on …* words of an answered board row (§4.5 screen 6, the standing of §4.5a as
    words): a live record with an unexpired declared lease on one of the item's `refs` or on the
    line's own work order (*waiting on grinder-ao-2 — holds TD-122*, *… — holds board:1a2b3c4d*),
    else a live record the item's `session` names, else — a decided line being a work order in the
    repo's lanes (§4.4 *Board write-back*, TD-384) — *pickable by <team>* naming the teams whose
    `free-pick` lanes take it (a design's answer: whose `design-first` lanes take it, then *· for <designer>*
    where its stored order names a `for`, §6 rule 6, TD-1705), with each one's wound-down state when none of
    them is live (*· the
    start row is in Needs you* for a team in `starting`, the teams a *team start* row names, else
    *· <team> wound down — starts on `on_work`*, or *· <team> stopped — Start it* for a team that
    stopped rather than wound down, which rule 8 never starts, §6 *A team that stopped*, TD-781), else
    the next session to read the repo's board. Read from the fleet the page already holds, as
    `orphan_standing` reads it for mail; display only."""
    order = _board_order(r)
    holder, ref = _board_holder(r, records, now, order)
    if holder:
        return f"waiting on {holder} — holds {ref}"
    named = _board_named(r, records)
    if named:
        return f"waiting on {named}"
    if order:
        teams = _order_teams(r, order, records)
        if teams:
            words = f"pickable by {', '.join(teams)}"
            if who := str((r.get("routed") or {}).get("for") or ""):
                words += f" · for {_record_name(who, records)}"
            if not any(teams.values()):
                for t in teams:
                    if t in starting:
                        words += " · the start row is in Needs you"
                    elif _team_wound(t, records):
                        words += f" · {t} wound down — starts on `on_work`"
                    else:
                        words += f" · {t} stopped — Start it"
            return words
    return f"waiting on the next session to read {r.get('repo') or 'its repo'}'s board"


def _waiting_names(words: str) -> str:
    """What `board_waiting_on`'s words (or a press's, `queue.applying_words`) name: the sessions, teams and refs,
    never their own wording (§4.5 screen 12 *The find reads the card's page too*)."""
    if words.startswith("waiting on the next session "):
        return ""
    if m := re.match(r"waiting on (.+?)(?: — holds (.+))?$", words):
        return " ".join(x for x in m.groups() if x)
    if words.startswith("pickable by "):
        teams, *rest = words[len("pickable by ") :].split(" · ")
        named = [teams]
        for part in rest:
            if m := re.match(r"for (.+)$|(.+?) (?:wound down|stopped) — ", part):
                named.append(m.group(1) or m.group(2))
        return " ".join(named)
    m = re.match(r".+ — by (.+)$", words)
    return m.group(1) if m else ""


def _early_names(line: str) -> str:
    """What an early line waits on (`queue.early_line`): an id or a date, not *once*, *closes* or *its event lands*."""
    named = re.sub(r" (closes|and \d+ more close)$", "", line.removeprefix("once "))
    return "" if named == "its event lands" else named


def _board_order(r: Mapping[str, Any]) -> str:
    """A board row's work order, `board:<key>` by its repo's own reader (TD-384), or empty: only a
    decided line that is not `fyi` is one."""
    if not r.get("decided") or r.get("kind") == "fyi" or not r.get("root"):
        return ""
    return str(r.get("key") or "")


def _team_wound(team: str, records: Collection[Mapping[str, Any]]) -> bool:
    """Whether a team with nothing live reads *wound down* (`work.wound_down` over its crew's records, its
    seats left out), as the card reads it — else it *stopped* (§6 rule 8 *A team that stopped*, TD-781)."""
    mine = [dict(r) for r in records if isinstance(r, Mapping) and r.get("team") == team and not teamrun.persons(r)]
    return wound_down(mine, {str(r.get("name") or "") for r in mine if r.get("seat")}) is not None


def orphan_then(
    e: Mapping[str, Any],
    records: Collection[Mapping[str, Any]],
    on_work: Callable[[str], str] | None = None,
    *,
    cut_over: bool = False,
) -> str:
    """What an orphaned `steer`'s bound will do, in its row's time text (design §4.5a *Inbox row: orphaned
    question*; §4.10 *An orphaned `steer` lapses to its default*, TD-2861): *then its default stands*, and where the
    asker's team (`orphaned.team`) is **wound down** — the one case §6 rule 8 *A question's end is work* writes work
    for — what its `on_work` (`on_work`, the setting as `uiconf` last read it) does with that: *… and ao-grind is
    asked to start* under `ask`, *… and ao-grind is started* under `start`, *… and ao-grind waits for Start* under
    `off` or on a team stopped rather than wound down (§6 *A team that stopped*, TD-781). A team with a live record
    runs on and a question with no team names none, as a build stage's look names none: the default stands alone.
    So does every question on a switched home (`cut_over`, the caller's `teamstore.first_shape_off()`): the three
    team tails are the first shape's alone, rule 8 writing no work after the cut-over (§4.9e, TD-3173).
    Read from the fleet the page already holds; display only, the lapse being the home's."""
    said = "then its default stands"
    o = e.get("orphaned") if isinstance(e.get("orphaned"), Mapping) else {}
    team = str(o.get("team") or "")
    if cut_over or not team or (e.get("standing") or {}).get("build"):
        return said
    mine = [dict(r) for r in records if isinstance(r, Mapping) and r.get("team") == team and not teamrun.persons(r)]
    if any(r.get("state") not in DEAD for r in mine):
        return said
    seats = {str(r.get("name") or "") for r in mine if r.get("seat")}
    if mine and wound_down(mine, seats) is not None:
        how = (on_work or uiconf.team_on_work)(team)
        if how == "ask":
            return f"{said} and {team} is asked to start"
        if how == "start":
            return f"{said} and {team} is started"
    return f"{said} and {team} waits for Start"


def _record_name(addr: str, records: Collection[Mapping[str, Any]]) -> str:
    """The name of the record at `addr` (its `id`, `id@host` for a node's, as `ao status` gives it), else the
    address itself."""
    for rec in records:
        if isinstance(rec, Mapping) and rec.get("id") == addr:
            return str(rec.get("name") or addr)
    return addr


def _order_teams(r: Mapping[str, Any], order: str, records: Collection[Mapping[str, Any]]) -> dict[str, bool]:
    """The teams whose lanes take a work order (§6 rule 6, `lane_matches`, each record's lane read with its own
    address), from their records in the board's repo, live or ended, never one resumed as another — each
    `{team: live}`. The order is the stored one's fields (`routed`, the join's, TD-1705): a design's answer is
    the `design-first` lanes', its designer's alone where it names a `for`; any other is `free-pick`'s."""
    here = _resolved(str(r.get("root") or ""))
    if not here:
        return {}
    entry = {"id": order, "work_order": True, "pickable": "yes", **(r.get("routed") or {})}
    out: dict[str, bool] = {}
    for rec in records:
        if not isinstance(rec, Mapping) or not rec.get("team") or not rec.get("repo") or rec.get("superseded_by"):
            continue
        lane = list(rec.get("lane") or ())
        if _resolved(str(rec["repo"])) != here or not ledger_mod.lane_matches(lane, entry, None, rec.get("id")):
            continue
        team = str(rec["team"])
        out[team] = out.get(team, False) or rec.get("state") not in mail_mod._NOT_LIVE
    return dict(sorted(out.items()))


@functools.lru_cache(maxsize=256)
def _resolved(path: str) -> str:
    """A path resolved once per process — a decided row asks it of every record on each poll — or
    empty for one that will not resolve (a NUL, a loop)."""
    try:
        return str(Path(path).resolve()) if path else ""
    except (OSError, ValueError, RuntimeError):
        return ""


def _board_holder(
    r: Mapping[str, Any], records: Collection[Mapping[str, Any]], now: datetime, order: str = ""
) -> tuple[str, str]:
    """The first live record with an unexpired declared lease on one of a board row's `refs`, or on
    its work order `order`, as `(name, ref)` — the session `board_reply` hands its note to — or
    `("", "")`."""
    for ref in [*(r.get("refs") or ()), *([order] if order else [])]:
        repo = str(r.get("repo_name") or Path(str(r.get("root") or "")).name)  # never `repo`, the row's label
        held = mail_mod.lease_holders(str(ref), records, now, repo)
        if held:
            return str(held[0].get("name") or held[0].get("id") or ""), str(ref)
    return "", ""


def _board_named(r: Mapping[str, Any], records: Collection[Mapping[str, Any]]) -> str:
    """The name of a live record the board row's `session` names (its name, its id, or its tool's
    session id by the board's eight-character prefix), or empty. Read once a reading for one `session` (TD-3410)."""
    sess = str(r.get("session") or "")
    if not sess:
        return ""
    return reading_mod.once_of(("inbox.board_named", sess), (records,), lambda: _live_named(sess, records))


def _live_named(sess: str, records: Collection[Mapping[str, Any]]) -> str:
    for rec in records:
        if not isinstance(rec, Mapping) or rec.get("state") in mail_mod._NOT_LIVE:
            continue
        if sess in (rec.get("name"), rec.get("id")) or (
            len(sess) >= 8 and str(rec.get("adapter_id") or "").startswith(sess)
        ):
            return str(rec.get("name") or rec.get("id") or "")
    return ""


def board_standing(
    r: Mapping[str, Any], records: Collection[Mapping[str, Any]], now: datetime
) -> dict[str, str] | None:
    """A board row's **standing** (design §4.5a *Inbox board row: standing*, TD-142): where a Reply
    will go, said before the press — *still on TD-122 — grinder-ao-2 holds it* while a live record
    holds an unexpired declared lease on one of the item's `refs` (Reply mails it), else *moved on*
    while a live record carries the item's `session` name, else *gone*. `word` is `still on`,
    `moved on` or `gone`; `holder` and `ref` name the lease. None for an item the reader gave no
    `session` and no `refs`: nothing is known, so nothing is drawn. Read from the records the page
    already holds; display only — the home reads the leases again at the press."""
    if not r.get("session") and not r.get("refs"):
        return None
    holder, ref = _board_holder(r, records, now)
    if holder:
        return {"word": "still on", "holder": holder, "ref": ref, "text": f"still on {ref} — {holder} holds it"}
    word = "moved on" if _board_named(r, records) else "gone"
    return {"word": word, "holder": "", "ref": "", "text": word}


def board_standings(
    rows: Collection[dict[str, Any]], records: Collection[Mapping[str, Any]], now: datetime | None = None
) -> list[dict[str, Any]]:
    """`rows` as copies carrying their `standing` (`board_standing`) — copies, because the board
    rows are the page's cache, read again by the next request."""
    at = now or datetime.now(UTC)
    return [{**r, "standing": board_standing(r, records, at)} if r.get("row") == "board" else r for r in rows]


def with_standings(
    hz: Mapping[str, Any], records: Collection[Mapping[str, Any]], now: datetime | None = None
) -> dict[str, Any]:
    """A board horizon (`board_horizon`, `horizon_of`) whose drawn rows — due, coming up and the
    *not shown* fold — carry their `standing`; the answered rows under *Waiting on them* say
    *waiting on …* instead and are left as they are."""
    at = now or datetime.now(UTC)
    keys = ("due", "ahead", "hidden", "snoozed")
    return {**hz, **{k: board_standings(hz.get(k) or (), records, at) for k in keys}}


def board_detail(it: Mapping[str, Any]) -> str:
    """An item's **detail block** (§4.5a *Inbox board row: detail block*, TD-312): the reader's
    `detail` lines joined as one text, drawn through the closed subset under the row's *details* —
    only when the key is a non-empty list of strings; anything else draws the row as it was. Data,
    never a field: nothing in it is read here."""
    got = it.get("detail")
    if not isinstance(got, list) or not got or not all(isinstance(x, str) for x in got):
        return ""
    return "\n".join(got).strip("\n")


_CONTEXT_BULLET = re.compile(r"^([ \t]*)- \*\*Context:\*\*")
_IN_FULL_BULLET = re.compile(r"^([ \t]+)- \*\*In full:\*\*[ \t]?(.*)$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def board_in_full(detail: Any) -> dict[str, str]:
    """A detail block split at its **In full:** (§4.5 screen 12 *An item's shape*, §4.5a *Inbox board row: detail
    block*, TD-3415): a nested bullet that opens `**In full:**` under the block's `**Context:**` bullet — a stage's
    question's whole `--reason` (§4.9c *The stage's question*) — and the lines nested under it come out as `full`, its
    label dropped and its common indent removed; `rest` is the block without them. The first such bullet alone; a
    block with none, or one with no words after its label, is `rest` whole and `full` ''. Text, never a field: both
    halves are drawn through the closed subset as the block is."""
    text = str(detail or "")
    lines = text.split("\n")
    ctx: int | None = None  # the indent of the `**Context:**` bullet the line is under, None outside one
    for i, line in enumerate(lines):
        if (m := _CONTEXT_BULLET.match(line)) is not None:
            ctx = len(m.group(1))
            continue
        if ctx is not None and line.strip() and _indent(line) <= ctx:
            ctx = None  # a sibling of the Context bullet: out of it
        f = _IN_FULL_BULLET.match(line)
        if f is None or ctx is None or len(f.group(1)) <= ctx:
            continue
        own, end = len(f.group(1)), i + 1
        while end < len(lines) and (not lines[end].strip() or _indent(lines[end]) > own):
            end += 1
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1  # the blank lines after it stay with the rest
        body = lines[i + 1 : end]
        cut = min((_indent(b) for b in body if b.strip()), default=0)
        full = "\n".join([f.group(2), *(b[cut:] for b in body)]).strip()
        if not full:
            break
        return {"rest": "\n".join(lines[:i] + lines[end:]).strip("\n"), "full": full}
    return {"rest": text, "full": ""}


templates.env.globals["board_in_full"] = board_in_full


def board_subject_text(text: str) -> str:
    """A board item's words, what a head-less item's subject is cut from: its `Due` and `Context` are the record's
    fields (ledgerboard v3.0, TD-1881), so a headline never carries the due date or the answers after it."""
    return " ".join(text.split()) or text


def board_hand_of(
    root: str, it: Mapping[str, Any], hands: Callable[[str, str], Mapping[str, Any] | None] | None
) -> dict[str, Any]:
    """What a board row's **Have a session do it** does with the line's `Doer:` (§4.5 screen 12 *Three verbs: Have a
    session do it*, TD-1660): `{doer, hand, hand_to}` — `doer` the field's value as written ('' where none), `hand`
    whether the press posts the hand-off (a `Doer:` that does not name the board's own repo or a team of it, resolved
    or not), `hand_to` the repo it resolves to ('' where it does not, or names the board's own)."""
    got = it.get("doer")
    doer = str(got.get("text") or "") if isinstance(got, Mapping) else ""
    if not doer or str(it.get("kind") or "") != "act":
        return {"doer": doer, "hand": False, "hand_to": ""}
    try:
        target = hands(root, doer) if hands is not None and root else None
    except Exception:  # noqa: BLE001 — an org that cannot be read resolves nothing: the lane test draws the row
        target = None
    if target is not None and target.get("own"):
        return {"doer": doer, "hand": False, "hand_to": ""}
    return {"doer": doer, "hand": True, "hand_to": str(target.get("repo") or "") if target is not None else ""}


def board_item_file(board: str, path: str) -> str:
    """The file an item lives in (ledgerboard v3.0, TD-1881): `path` in the board's directory — the stub's path
    less `.md`, or the directory itself — for a v3 item; the board's own file for a v2 item (`path` empty)."""
    if not path:
        return board
    b = Path(board)
    return str((b.with_suffix("") if b.suffix == ".md" else b) / path)


def board_rows(
    report: Any,
    repos_of: Mapping[str, Mapping[str, Any]] | None = None,
    hands: Callable[[str, str], Mapping[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    """design §4.5a **Due strip / Inbox board row** rows, as the Inbox draws them (TD-069 step 3): one
    per open item of the report — its repo, its due words, the whole text, and the board at that
    line in the editor — with no team: the board is the repo's (TD-722, built by TD-741), so `repo`
    is the repo's words (`repo_boards`' `label`, *ContractMatch · samscrape* where its project has
    several repos), `repo_name` the rail's `repo` pick and `teams` every team whose repo it is; with
    `due_now` saying which are due (`board_due_now`) and `ahead` the due words of one that is not
    (TD-220). `at` is the due date, so *oldest first* in **Needs you**
    puts the longest overdue first among the states and the mail. The text is the board's, shown as
    text: nothing here is a control built from it (TD-071 item 8). `hands(root, doer)` is `doer_target` bound to
    the org (TD-1660): where an `act` line's `Doer:` resolves to another repo's techlead seat, the row draws
    **Have a session do it** whatever the lane test says, its press the hand-off."""
    rows: list[dict[str, Any]] = []
    today = str(report.get("today") or "") if isinstance(report, dict) else ""
    boards = report.get("boards") if isinstance(report, dict) else None
    for b in boards if isinstance(boards, list) else ():
        if not isinstance(b, dict):
            continue
        root = str(b.get("root") or "")
        board = str(b.get("board") or "")
        of = (repos_of or {}).get(str(Path(root).resolve()), {}) if root else {}
        repo_name = str(of.get("name") or (Path(root).name if root else ""))
        label = str(of.get("label") or b.get("label") or Path(root).name)
        teams = [str(t) for t in of.get("teams") or () if t]
        for it in b.get("items") or ():
            if not isinstance(it, dict) or not it.get("text"):
                continue
            # ledgerboard's `needs_you` leaves out an item hidden until its `Hide until:` (TD-1330): kept as a
            # `hidden` row, which `board_horizon` sets apart for the Snoozed fold alone (TD-1345, built by
            # TD-1349); any other item it leaves out is no row
            hidden = "needs" in it and it["needs"] is None
            if hidden and not it.get("hidden"):
                continue
            text, tag = str(it["text"]), str(it.get("due_tag") or "")
            detail = board_detail(it)
            hand = board_hand_of(root, it, hands)
            # **Open board** is a file link to the item's own file, the checkout first (§4.6, TD-689); a v2 board's
            # item, which has no file, the board's (ledgerboard v3.0, TD-1881)
            url = editor_file_link(board_item_file(board, str(it.get("path") or "")), line=1) if board else None
            rows.append(
                {
                    "row": "board",
                    "id": f"board:{root}:{it.get('key') or it.get('at')}",
                    # §4.4 *A board line's id* (TD-603): `board:<key>`, the host agent's reading's own
                    # (TD-615), drawn on the row and sent as `key` with every press; empty where none
                    "key": str(it.get("key") or ""),
                    "repo": label,
                    "repo_name": repo_name,
                    "root": root,
                    "board": board,
                    "line": None,  # a v3 item has no line: its `key` names it (ledgerboard v3.0, TD-1881)
                    "path": str(it.get("path") or ""),
                    "at_n": it.get("at"),  # its place among the board's items, the sort's last tie-break
                    # its `Context`, the record's field (ledgerboard v3.0, TD-1881): what the Queue homes it by
                    "context": str(it.get("context") or ""),
                    "team": "",
                    "teams": teams,
                    "text": text,
                    # §4.5a **answers** / **Go with it** (§4.4 *Decide*, TD-255): the reader's own
                    # fields, never read out of the prose here — the item's answers in the order
                    # written, the one marked default, what was decided, and the body without them
                    "body": board_body(text, it),
                    # §4.5a *Inbox board row: text* (TD-279): the body folded after its head, the
                    # `Context:` under *details*, the replies from the reader's field
                    **board_text(board_body(text, it), it),
                    # §4.5 screen 12 *An item's shape* (TD-1066): the same text as a card draws it whole
                    "card": board_card(board_body(text, it), it, repo_name),
                    "detail": detail,  # §4.5a *Inbox board row: detail block* (TD-312)
                    "answers": (offered := [str(a) for a in it.get("answers") or () if str(a).strip()]),
                    # beside each answer what it leads to, the reader's split (§4.10 *The answers' split*, TD-3269):
                    # parallel to `answers`, '' for none; drawn beside its button and in its title
                    "consequences": board_consequences(it),
                    # beside each answer its form's head, '' for a complete one, which the page draws **<head>…**
                    # by (§4.5a **<head>…**, TD-1698); a form marked the default is no default: filled, never pressed
                    "heads": mail_mod.form_heads(offered),
                    "default": "" if lb.is_form(str(it.get("default") or "")) else str(it.get("default") or ""),
                    # whether a Reply here can decide the line: the reply box's foot (§4.5a **<head>…**, TD-1698)
                    # (the reader's items are its open ones alone)
                    "reply_decides": board_mod.reply_decides(
                        str(it.get("kind") or ""), offered, _decided(it) is not None
                    ),
                    "decided": _decided(it),
                    # an item marked Not clear that asks an entry's gate keeps its answers under *decided: Not
                    # clear…* until it is rewritten (§4.5 screen 6, §4.4 *Decide*, TD-3455)
                    "reanswer": bool(offered)
                    and board_mod.reanswers(
                        it.get("kind"),
                        (it.get("decided") or {}).get("text") if isinstance(it.get("decided"), Mapping) else "",
                        it.get("context"),
                        it.get("refs") or (),
                    ),
                    # a press landing (§4.4 *A press is drawn as it lands*, TD-1508): the home's mark, laid over
                    "applying": dict(it["applying"]) if isinstance(it.get("applying"), Mapping) else None,
                    "kind": str(it.get("kind") or ""),
                    # §4.5a **Have a session do it** (TD-1543, built by TD-1624): on an open `act` line — its kind
                    # written `act` — with no `Decided:`, no `Answers:` and no *only you can do this* mark, where a
                    # lane of the repo would take the work (`repo_boards`' `session_do`, the 409's function), or where
                    # its `Doer:` resolves to another repo's techlead seat (TD-1660, `doer_target`, the press's own)
                    "session_do": (bool(of.get("session_do")) or bool(hand["hand_to"]))
                    and str(it.get("kind") or "") == "act"
                    and not it.get("decided")
                    and not any(str(a).strip() for a in it.get("answers") or ())
                    and not board_mod.marked_for_person(text),
                    # the press: `hand` where the `Doer:` names another repo or a team, resolved or not (the route
                    # falls back on one that does not), `decide` on none or the board's own; `hand_to` the repo named
                    # in the button's title, only where it resolves (§4.5 screen 12, TD-1660)
                    **hand,
                    # §4.5a **Works** / **Not right…** (TD-255 slice 3): a live look's pair, known
                    # by its words; `head` and `name` are what the *Not right* hand-off sends
                    "pair": live_look(it),
                    "head": board_head(text),
                    # §4.10 *A subject on every entry*: the head line's *what's needed*, already its
                    # headline (cadence §3.3) — before the `Context:`, which is under *details*
                    "subject": mail_mod.clip_subject(board_head(board_subject_text(text))),
                    "name": Path(root).name if root else "",
                    "due": str(it.get("due") or ""),
                    "due_tag": tag,
                    "at": str(it.get("due") or ""),
                    "due_now": board_due_now(it),
                    "today": today,  # the reader's, which `board_horizon` measures days from
                    # §4.5 screen 6 *A board item the person answered waits on them* (TD-305): whom
                    # it waits on, and the reader's `session` and `refs` for the *waiting on* words
                    **board_answered(it, today),
                    "session": str(it.get("session") or ""),
                    "refs": [str(x) for x in it.get("refs") or () if str(x).strip()],
                    "parts": [str(x) for x in it.get("parts") or () if str(x).strip()],  # what it covers (TD-1364)
                    # the answers that lift its gate (`Lifts:`, ledgerboard v2.3): what its Go releases says (TD-2026)
                    "lifts": [str(x) for x in it.get("lifts") or () if str(x).strip()] or None,
                    "due_error": bool(it.get("due_error")),
                    "ahead": ""
                    if board_due_now(it) and not hidden
                    else _ahead_words(str(it.get("due") or ""), today, tag),
                    # §4.5a *Inbox: Snoozed (n) fold* (TD-1349): hidden today by its `Hide until:`, that date
                    "hidden": hidden,
                    "hide_until": str(it.get("hide_until") or "") if hidden else "",
                    "editor": url,
                    # §4.5 screen 6 *Boards are read against origin* (TD-221): whether the board was
                    # read from origin (the reader's `source`, non-null only then) and the reader's
                    # sentence for what its fetch found, kept for the note above the repo's rows
                    "source": str(b.get("source") or ""),
                    "fetch_note": str(b.get("fetch_note") or ""),
                    # the case the read found and a skip's why, which the note is drawn from (TD-585)
                    "fetch_case": str(b.get("fetch_case") or ""),
                    "fetch_why": str(b.get("fetch_why") or ""),
                    "find": _find_text(label, text, tag, "board", detail),
                }
            )
    return rows


def board_horizon(rows: Collection[dict[str, Any]], mode: str | None = None, today: str = "") -> dict[str, Any]:
    """The board's horizon (design §4.5 screen 6, §5 `person.inbox.board_show`; TD-220): the board rows
    sorted into `due` — due now, a counted *Needs you* row under every mode — `ahead`, what the mode
    draws before it is due (*Board, coming up*), and `hidden`, what it does not (the *not shown*
    fold); soonest first, an undated item after the dated ones. `mode` is the setting as read,
    `next:10` when it is unset or does not parse; `today` is the reader's (each row carries it),
    for the days a `<n>d` reaches. A row with no `due_now` is due: a row from before TD-220 was the `--due-only` read's.
    An answered row that is not stale (`board_waits`, TD-305) is in none of the three but `waiting`,
    drawn under *Waiting on them* and taking no place. A row hidden by its `Hide until:` (`hidden`,
    TD-1349) is in none of them either, nor in `waiting` — the hide is read first — but `snoozed`, which
    only the Inbox's **Snoozed (n)** fold draws (§4.5a): no count, the Repo page or the Queue reads it.

    - `next:<n>`: per repo, the n soonest open items of its board, the due ones among them, so
      what is due takes places first; a due row whose date could not be read takes none. A board is
      the repo's and is counted once, whichever teams work the repo (TD-722, built by TD-741).
    - `due`: nothing ahead. `<n>d`: what falls due within n days of `today`; an undated item is
      hidden. `all`: every open item.

    `next_due` is the soonest date among the hidden, for the line (*the next due Oct 12*)."""
    try:
        mode = settings_mod.parse_board_show(mode)
    except ValueError:
        mode = settings_mod.BOARD_SHOW_DEFAULT
    snoozed = [r for r in rows if r.get("hidden")]
    rows = [r for r in rows if not r.get("hidden")]
    waiting = [r for r in rows if board_waits(r)]
    rows = [r for r in rows if not board_waits(r)]
    due = [r for r in rows if r.get("due_now", True)]
    rest = sorted(
        (r for r in rows if not r.get("due_now", True)),
        key=lambda r: (not r.get("due"), str(r.get("due") or ""), str(r.get("repo") or ""), r.get("at_n") or 0),
    )
    ahead: list[dict[str, Any]] = []
    if mode == "all":
        ahead = rest
    elif mode.endswith("d"):
        t = _civil(today or next((r.get("today") for r in rows if r.get("today")), "")) or date.today()
        until = (t + timedelta(days=int(mode[:-1]))).isoformat()
        ahead = [r for r in rest if r.get("due") and str(r["due"]) <= until]
    elif mode.startswith("next:"):
        n = int(mode.split(":", 1)[1])

        def group(r: Mapping[str, Any]) -> str:
            return str(r.get("root") or r.get("repo") or "")

        places: dict[str, int] = {}
        for r in due:
            if not r.get("due_error"):
                places[group(r)] = places.get(group(r), 0) + 1
        for r in rest:
            g = group(r)
            if places.get(g, 0) < n:
                ahead.append(r)
                places[g] = places.get(g, 0) + 1
    shown = {id(r) for r in ahead}
    hidden = [r for r in rest if id(r) not in shown]
    now = str(today or next((r.get("today") for r in rows if r.get("today")), "")) or date.today().isoformat()
    return {
        "mode": mode,
        "due": due,
        "ahead": ahead,
        "hidden": hidden,
        "waiting": waiting,
        "snoozed": snoozed,
        "next_due": _next_due(hidden, now),
        "today": now,
    }


def needs_person(e: Mapping[str, Any], section: str) -> bool:
    """Whether an Inbox row is an item that needs the person, which draws on a kept or a loose card where no open
    card holds its entry (§4.5 screen 6 *Every item that needs the person draws on a card*, TD-1468): an open `ask`
    or `steer` to them, and an undecided board line but a `watch` or an `fyi`, under *Needs you* or *Steering*. A
    note, an outcome, a state row and a PR's row are not."""
    if section not in ("needs", "steering"):
        return False
    row = e.get("row")
    if row == "board":
        return not e.get("answered") and str(e.get("kind") or "").lower() not in ("watch", "fyi")
    return not row and entry_open(dict(e))


def board_waits(r: Mapping[str, Any]) -> bool:
    """Whether a board row is drawn under *Waiting on them* (§4.5 screen 6, TD-305): answered, and
    not yet `BOARD_WAIT_DAYS` from the answer — in no count and out of the board's horizon."""
    return bool(r.get("answered")) and not r.get("stale")


def _next_due(hidden: Collection[Mapping[str, Any]], today: str) -> str:
    """The line's *the next due*: the soonest date among the hidden that is ahead of today — a hidden
    past-dated `fyi` is not what comes next."""
    dated = [str(r["due"]) for r in hidden if r.get("due") and str(r["due"]) > today]
    return min(dated) if dated else ""


def horizon_of(h: Mapping[str, Any], root: str | Path) -> dict[str, Any]:
    """The Repo page's *Waiting on you* (§4.5 screen 11): the Inbox's horizon filtered to one repo —
    the same rows the Inbox draws, each list cut to this checkout, and the line's next date from what
    is left hidden. The mode's places are the Inbox's, so a row is coming up here exactly when it is
    there."""
    want = str(Path(root).resolve())

    def mine(rs: Collection[Mapping[str, Any]]) -> list[Any]:
        return [r for r in rs if r.get("root") and str(Path(str(r["root"])).resolve()) == want]

    hidden = mine(h.get("hidden") or ())
    out = {**h, "due": mine(h.get("due") or ()), "ahead": mine(h.get("ahead") or ()), "hidden": hidden,
           "waiting": mine(h.get("waiting") or ()), "snoozed": mine(h.get("snoozed") or ()),
           "next_due": _next_due(hidden, str(h.get("today") or ""))}  # fmt: skip
    if h.get("line") is not None:  # the line says this repo's hidden count and next date, not the Inbox's
        out["line"] = board_line(out)
    return out


def horizon_left(h: Mapping[str, Any], ahead: Collection[Any], hidden: Collection[Any]) -> dict[str, Any]:
    """The Inbox's horizon once the lines a Queue card draws have left it (§4.5 screen 12 *What is attached to a
    card*, TD-828; `queue.split_later`): coming up and the *not shown* fold cut to what is left, and the line's
    count and next date read again from that fold, so a line drawn on a card is counted in neither."""
    hidden = list(hidden)
    out = {**h, "ahead": list(ahead), "hidden": hidden, "next_due": _next_due(hidden, str(h.get("today") or ""))}
    if h.get("line") is not None:
        out["line"] = board_line(out)
    return out


def board_line(h: Mapping[str, Any]) -> dict[str, Any]:
    """The line that closes the board rows (§4.5 screen 6 *The board's horizon*, §4.5a): the page
    saying its mode — *showing the next 10 board items per repo* — then what it hides, *14 not shown,
    the next due Oct 12*, or *nothing hidden*. `n` is the count hidden: with none there is no fold
    and no **show**."""
    mode = str(h.get("mode") or settings_mod.BOARD_SHOW_DEFAULT)
    if mode == "all":
        says = "showing every board item"
    elif mode == "due":
        says = "showing board items that are due"
    elif mode == "7d":
        says = "showing board items due this week"
    elif mode.endswith("d"):
        says = f"showing board items due within {mode[:-1]} days"
    else:
        n = int(mode.split(":", 1)[1]) if mode.startswith("next:") else 10
        says = f"showing the next {n} board item{'' if n == 1 else 's'} per repo"
    hidden = len(h.get("hidden") or ())
    nd = _civil(h.get("next_due"))
    if not hidden:
        rest = "nothing hidden"
    else:
        rest = f"{hidden} not shown" + (f", the next due {nd:%b} {nd.day}" if nd else "")
    return {"says": says, "rest": rest, "n": hidden}


def _needs_key(item: dict[str, Any]) -> tuple[int, str]:
    """The **Needs you** order (design §4.5 screen 6): *what is on the tool's clock first (a
    permission's countdown), then oldest first* — across states and mail together, which is why one
    key reads both."""
    if item.get("row") == "permission" and item.get("deadline"):
        return (0, str(item["deadline"]))
    return (1, str(item.get("at") or ""))


# design §4.10 *Outcomes*: the same predicate as `MailEntry.owes`, over the dict the RPC hands the
# page. It is duplicated rather than imported because the page reads entries, not models — and it
# is the *one* rule that decides which section a settled question is in, so it says so out loud.
OWING_CLOSES = ("replied", "go_with_it")
# …and **every** kind that can be one, which is not `PERSON_ASK_KINDS`: that pair is about which
# *open* entry is a question in *Needs you*, where a `steer` has its own branch. A debt is the
# model's `ASK_KINDS`, `steer` included — *a `go_with_it` close owes one too* (§4.10 *Outcomes*),
# and `go_with_it` is a `steer`'s own close reason. The agent enforces the debt on that set, so a
# narrower one here would leave a `steer`'s debt sitting in FYI, uncounted, while `ao progress
# none` was still refusing its sender (review of PR #287).
OWING_KINDS = ("ask", "steer")


def _owing(e: dict[str, Any], record: dict[str, Any] | None, now: datetime) -> None:
    """Stamp a question the person answered with what *Waiting on them* and *Needs you* need
    (§4.10 *Outcomes*, §4.5a): whether it still owes an outcome, how long it has owed it, what the
    person answered as far as the inbox still holds it, and whether its asker has **exited without
    reporting** — which is what moves the row into the counted section, because then only a person
    or the asker's manager can find out what happened.

    An asker whose record is **gone** is not this row: the home settles that as `asker_gone` and
    the question stops owing. `exited` is the live record that will not report by itself."""
    outcome = _outcome_of(e)
    e["owes"] = bool(
        "person" in (e.get("to") or [])
        and e.get("kind") in OWING_KINDS
        and e.get("closed_reason") in OWING_CLOSES
        and not outcome
    )
    e["owed_age"] = _age(e.get("closed_at"), now) if e["owes"] else ""
    # what the person answered, as far as the person inbox still holds it: a pressed suggested
    # answer is in the entry itself (§4.10 *Suggested answers*), and a typed reply is not — the
    # reply went to the asker's inbox, not to this one — so the row says which of the two it was
    # rather than inventing words the person did not write
    answers = e.get("answers") if isinstance(e.get("answers"), list) else []
    idx = e.get("answer")
    e["answer_given"] = str(answers[idx]) if isinstance(idx, int) and 0 <= idx < len(answers) else ""
    e["answer_how"] = "you let it go with its default" if e.get("closed_reason") == "go_with_it" else "you answered"
    e["asker_state"] = str((record or {}).get("state") or "")
    # the record here is the raw one off `list`, not a `view()` — so its `doing` is `{text, at}`
    # and the row wants `{text, age}`, as the card and the Focus header draw it (§4.8, TD-074)
    doing = (record or {}).get("doing")
    doing = doing if isinstance(doing, dict) else {}
    e["asker_doing"] = {"text": str(doing.get("text") or ""), **_said_at(doing, now)} if doing.get("text") else None
    e["asker_gone_quiet"] = bool(e["owes"] and e["asker_state"] in DEAD)
    # the person's newest reply on it since the answer (`replied_at`, the home's stamp, TD-1843): an exited
    # asker's press line says *You replied <age> ago; <asker> reads it when it is resumed.*
    e["owed_replied_age"] = _age(e.get("replied_at"), now) if e["owes"] else ""
    if outcome:
        e["outcome_age"] = _age(outcome.get("at"), now)
    e.update(_blocked_words(e, now))


def _said_at(doing: Mapping[str, Any], now: datetime) -> dict[str, str]:
    """When a `doing` was said: its instant, which the page's tick reads, and its age."""
    return {"at": str(doing.get("at") or ""), "age": _age(doing.get("at"), now)}


def _blocked_words(e: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """The two lines under a row's outcome (§4.5a *Inbox row: `blocked` outcome*, TD-1695): `replied_age`, the age of
    the person's Reply on a `blocked` outcome (*you replied · <age>*), and `was_blocked`, the `blocked` outcome a newer
    one replaced (`outcome.was`) or a handed entry keeps while it owes again (its own `was`, TD-1694) — `{text,
    replied_age}`, drawn *was blocked: <text>* with *· you replied <age>* where it was replied to. Read as shapes."""
    o = _outcome_of(dict(e))
    rep = o.get("replied") if o.get("state") == "blocked" else None
    was = o.get("was") if isinstance(o.get("was"), dict) else e.get("was")
    was = was if isinstance(was, dict) and was.get("state") == "blocked" else None
    was_rep = was.get("replied") if was else None
    return {
        "replied_age": _age(rep.get("at"), now) if isinstance(rep, dict) else "",
        "was_blocked": (
            {
                "text": str(was.get("text") or ""),
                "replied_age": _age(was_rep.get("at"), now) if isinstance(was_rep, dict) else "",
                "replied_at": str(was_rep.get("at") or "") if isinstance(was_rep, dict) else "",
                "replied": isinstance(was_rep, dict),
            }
            if was
            else None
        ),
    }


def handed_rows(
    handed: Collection[dict[str, Any]], records: Mapping[str, dict[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """The entries the person handed a seat (§4.10 *An entry handed to a seat*, TD-219): the
    `inbox` read lists them as `handed` beside the person inbox, each the holder's own copy with
    `holder`, `holder_name` and `holder_state`, while it owes its outcome or came back `blocked`.
    Each becomes a row keyed `handed_row`, never `row` — it is mail, so its page (`/inbox/<id>`) and
    **Dismiss** reach it by its id as any entry's do. It waits on the seat, not on the holder: a seat
    that exited half way is filled again, so an exited holder is not the counted *asker gone quiet*
    of an answered question; only `blocked` is counted (`inbox_sections`)."""
    out = []
    for e in handed:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        holder = str(e.get("holder") or "")
        rec = records.get(holder) or {}
        doing = rec.get("doing") if isinstance(rec.get("doing"), dict) else {}
        entry = e.get("entry") if isinstance(e.get("entry"), dict) else {}
        out.append(
            {
                **e,
                "handed_row": True,
                "entry": entry,
                "team": e.get("team") or rec.get("team") or "",
                "from_name": "you",
                "holder_name": str(e.get("holder_name") or rec.get("name") or holder),
                "holder_state": str(e.get("holder_state") or rec.get("state") or ""),
                # §4.5a *Inbox row: routed around* (§4.9b, TD-1443): a handed entry waiting on a seat that
                # cannot answer says why, under *Waiting on them*
                # — or, where a move to another team's seat is held by a count, the move's own line (TD-1480)
                "holder_waits": e.get("waits")
                or mail_mod.seat_waits_line(
                    str(e.get("holder_name") or rec.get("name") or holder), rec.get("seat_unable")
                ),
                "holder_open": holder if holder in records else "",
                "holder_doing": (
                    {"text": str(doing.get("text") or ""), **_said_at(doing, now)} if doing.get("text") else None
                ),
                "age": _age(e.get("at"), now),
                "outcome_age": _age(_outcome_of(e).get("at"), now) if _outcome_of(e) else "",
                **_blocked_words(e, now),
            }
        )
    return out


def _outcome_of(e: dict[str, Any]) -> dict[str, Any]:
    """An entry's `outcome` (§4.10 *Outcomes*) as a dict, or `{}` — read as a shape, never trusted:
    an entry from another build may carry anything there and it must cost a row a line, not the
    page (the `_age` rule)."""
    o = e.get("outcome")
    return o if isinstance(o, dict) else {}


def _answered_of(e: dict[str, Any]) -> dict[str, Any]:
    """An entry's `answered` (§4.9b, TD-075 step 2) as a dict, or `{}` — the structured field the
    home writes on an *answered for you* FYI, `{question, asker, answerer, source}`. The row and its
    **Overrule** key on it and on nothing else: never on who sent the entry, never on a role (§9
    invariant 9). Read as a shape, as `_outcome_of` is."""
    a = e.get("answered")
    return a if isinstance(a, dict) and a else {}


def _trail_rows(trail: Collection[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The trail as FYI rows (§4.10 *The Inbox is a queue*, TD-079): what a state row's **ending**
    left behind, so a row that resolved by some other road does not simply vanish. The home writes
    these, and they are not mail — the page gives them `at` and `age` so they sort and read beside
    the entries, and a `row` of `trail` so one renderer draws them."""
    out = []
    for t in trail:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        at = str(t.get("last") or t.get("resolved_at") or "")
        # *up for* is how long the row **stood**, which is its ending minus its start — not its
        # age now, which is a different number and the one a reader would misread it as
        ended = instant(at) or now
        out.append({**t, "row": "trail", "at": at, "age": _age(at, now), "for_words": _age(t.get("since"), ended)})
    return out


def _orphan_held(e: dict[str, Any]) -> bool:
    """An orphaned `steer` whose bound the older rule cleared (design §4.10 *An orphaned `steer` lapses to its
    default*: until TD-271 the home cleared the bound rather than lapse it): a question with no clock, under *Needs
    you* and counted, as a paused one is, until the person answers or deletes it. One with its clock running is
    *Steering*, and lapses to its default at its bound."""
    return e.get("kind") == "steer" and bool(e.get("orphaned")) and not e.get("bound")


def inbox_sections(  # noqa: C901 — TD-3721
    entries: Collection[dict[str, Any]],
    *,
    now: datetime | None = None,
    states: Collection[dict[str, Any]] = (),
    trail: Collection[dict[str, Any]] = (),
    attention_snoozed: dict[str, Any] | None = None,
    boards: Collection[dict[str, Any]] = (),
    handed: Collection[dict[str, Any]] = (),
    fleet: Collection[Mapping[str, Any]] = (),
    cards: Mapping[str, tuple[str, str]] | None = None,
    snoozed: Collection[dict[str, Any]] = (),
    roots: Mapping[str, str] | None = None,
    entries_open: Mapping[str, Mapping[str, Any]] | None = None,
    recommended: Collection[str] = (),
    archived_week: int = 0,
) -> dict[str, Any]:
    """Design §4.5 screen 6: the person inbox split into the page's three sections, plus what is
    snoozed — and, from TD-069 step 2, the **session states** (`states`, from `state_rows`) joined
    into **Needs you** here rather than anywhere else. From step 3 the due **board items**
    (`boards`, from `board_rows`) join it the same way, counted: a due board item is waiting on a
    person by definition. They carry no snooze of the Inbox's own: a board row's Snooze is §4.4's
    write-back, which writes its `Hide until:` on the board itself; a line hidden by it (`snoozed`, the
    horizon's `snoozed` rows, TD-1349) is in the **Snoozed (n)** fold alone, its *snoozed until* the
    start of its `Hide until:` day on this host's calendar, uncounted.

    - **Needs you** — the state rows, open `ask`s to the person and **paused** `steer`s; oldest first.
    - **Steering** — open `steer`s whose clock is running; soonest bound first, and a `steer`
      that somehow carries no bound last.
    - **FYI** — everything else: `note`s, `system` notes, replies, and every closed entry until
      retention prunes it (`MAIL_RETENTION`, 12 h); newest first, because the useful end of a list
      nobody must act on is the recent end.
    - **Snoozed** — an entry whose `snoozed_until` is still ahead is in none of the three and in
      no count (§4.10 *Snooze*); soonest first, so the page can draw the **Snoozed (n)** fold and a
      snooze is never a way to lose mail.

    `count` is the **Needs you** section's length, which is the top bar's number (§4.5a): what is
    waiting on a person, never unread mail. One computation, used by the page and by the poll.
    An unreadable `snoozed_until` reads as *not snoozed*: mail is never hidden by a bad field.

    - **Waiting on them** (§4.10 *Outcomes*, TD-079 step 2) — answered questions that owe an
      outcome and whose asker is still live: it waits on a session, not on the person, so it is in
      neither number. A debt whose asker **exited without reporting** is in *Needs you* instead,
      counted — only a person, or the asker's manager, can find out what happened — and so is a
      **`blocked`** outcome, which is not a dead end but work stopped on something only a person
      can move. A `done` or `dropped` outcome is FYI, shown under the question it closes.
      **An entry the person handed a seat** (`handed`, from `handed_rows`; §4.10 *An entry handed
      to a seat*, TD-219) waits here from the press until its outcome, whatever its holder's state
      — a seat that exited is filled again — and is in *Needs you*, counted, once it came back
      `blocked`. A `done` or `dropped` one is no longer listed by the read, so it is in neither.
      **A board item the person answered** (§4.5 screen 6, TD-305) — decided, or replied to — waits
      here, uncounted, whatever its `Due:`, until `BOARD_WAIT_DAYS` from the answer (`board_waits`);
      then it is where it would be unanswered, saying so. Its *waiting on …* words are read from
      `fleet`, the records the request already holds.

    **A state row's snooze** (§4.10 *The Inbox is a queue*, TD-079 step 1b) lives in the home's own
    attention store, per record and row kind, because a state has no mail entry to carry one:
    `attention_snoozed` is that store as the RPC hands it over, and a row whose time is still
    ahead is in no section and no count, exactly as a snoozed entry is.

    The **trail** (§4.10) is FYI too: what a state row's ending left behind, so a row that resolved
    by some other road — the session was resumed, the permission was answered in the terminal —
    does not simply vanish.

    - **Answered for you** (§4.9b, TD-075 step 2) — the FYI the home files when a teammate answers
      a question from the record (a reply carrying `source`): it carries `answered`, and is here
      instead of in FYI, uncounted, newest first, so what was decided in the person's name is
      never mixed in with the notes.

    - **Later** (§6 rule 8 *A team that stopped*, *A team with no record*; TD-781, built by TD-782) — a
      state row carrying `later`: the *team start* row of a team the person stopped, and a defined
      team with no record's (`lanes_rows`). Uncounted, snoozed as any state row is.

    **Where a row is drawn** (§4.5 screen 6, TD-748, built by TD-771): with `cards`, the open Queue
    cards' entries (`ui.queue.card_index`), every row is tagged `home: inbox|queue` with the `on_card` and
    `on_row` it is drawn on and its `mentions` (`ui.queue.item_home`); a view rule, so the sections and the
    counts are what they were, and `queue_n` is how many counted rows the Queue draws. Without `cards`
    every row is `home: inbox`. A question's bare `TD-n` is its asker's repo's (TD-1509), named through `roots`
    (`{name: root}`, `queue.repo_roots`) as the Queue's reading names it. `entries_open` is the open entries by
    `<repo>#TD-n` (`ledger_for_you`'s `entries`): a board line covers its `decision (paul)` members `Part of` a
    `Context:` entry through it, and is homed and draws its *holds* line by them (`ui.queue.covered`, TD-1380);
    without it a line covers what its text names alone."""
    at = now or datetime.now(UTC)
    # each mail entry's repo, which its bare refs link by (§4.10 *The text's own repo*, TD-2428): whatever `cards` holds
    entries, handed = list(entries), list(handed)
    # one derivation with `ledger_for_you`'s, inside a build: the same items in the same order (TD-3410)
    text_repos([*entries, *handed], fleet, roots)
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in INBOX_SECTIONS}
    # a stuck decided line is drawn on its own row (§6 rule 13 *What the person sees*, TD-1497 slice 2)
    states, boards = stuck_onto_boards(list(states), boards)
    # …and a stuck handed entry on its own row the same way (TD-1497 slice 4)
    states, handed = stuck_onto_handed(states, handed)
    snoozed_rows = attention_snoozed or {}
    hidden_lines = list(snoozed or ())  # `snoozed` is taken by an entry's own below
    for r in states:
        raw = snoozed_rows.get(f"{r.get('sid') or ''}|{r.get('row') or ''}")
        snoozable = r.get("auto_row") or r.get("by_hand") or r.get("retry")  # FYI rows with Snooze ▾ (TD-1559)
        if r.get("fyi") and not (snoozable and instant(raw) and instant(raw) > at):
            # a promote in flight, or one `auto` will make (§4.5a *Inbox row: promote*): FYI, uncounted;
            # the `auto`, retry and installed-by-hand rows have Snooze ▾, so a snoozed one is set aside as any row is
            out["fyi"].append(r)
            continue
        if r.get("row") == "restart" and cards and cards.get(HOLDER + str(r.get("sid") or "")):
            # a restart row homed on a card is drawn there whatever the store says of its Inbox row: a dismissal
            # or a snooze is the Inbox's alone (§4.5 screen 6, TD-1856)
            raw = None
        if isinstance(raw, str) and raw.startswith("dismissed:"):
            # the restart row's **Dismiss** (§4.5a, TD-103): that one mark's row is gone from every
            # section; a new mark carries a new `at` and raises a new row
            if raw == f"dismissed:{r.get('at') or ''}":
                continue
            raw = None
        until = instant(raw)
        if until and until > at:
            out["snoozed"].append({**r, "snoozed_until": str(raw), "until_words": _left(str(raw), at)})
        elif r.get("later"):
            # a stopped team's row the person stopped, and a team with no record's (§6 rule 8, TD-781):
            # *Later*'s, never counted
            out["later"].append(r)
        elif r.get("row") == "stuck" and r.get("waiting"):
            # stuck work whose every reason names its end within the wait (§6 rule 13, TD-1497): *waiting*, uncounted
            out["waiting"].append(r)
        else:
            out["needs"].append(r)
    # The outcome `note` that settles a question is an ordinary entry in its own right, and is
    # **listed under its question** rather than beside it (§4.10 *Outcomes*) — so it is taken out
    # of the FYI list here and hung on the question's own row by `id`.
    settles = {str(_outcome_of(e)["by"]): e["id"] for e in entries if _outcome_of(e).get("by")}
    # …and the note of a `blocked` outcome a newer one replaced (`outcome.was`, TD-1694): hidden under its question
    # too, so the question's own row is the one need (§4.10 *Outcomes*, TD-1695)
    settles.update(
        {str(w["by"]): e["id"] for e in entries if isinstance(w := _outcome_of(e).get("was"), dict) and w.get("by")}
    )
    for e in entries:
        snoozed = instant(e.get("snoozed_until"))
        outcome = _outcome_of(e)
        question = e.get("kind") in (*PERSON_ASK_KINDS, "steer")
        if (snoozed and snoozed > at and (entry_open(e) or not question)) or (e.get("snoozed_for") and entry_open(e)):
            # a look with a reviewer (`snoozed_for`, §4.5a **Send to reviewer**) is set aside until
            # that debt closes, which clears the field: listed with the snoozed, in no count. A
            # question closed while snoozed is not: a press that answers or closes it ends the
            # snooze with it, and it is listed by its close (§4.10 *Snooze*, TD-373)
            out["snoozed"].append(e)
        elif entry_open(e) and (e.get("kind") in PERSON_ASK_KINDS or e.get("paused_at") or _orphan_held(e)):
            out["needs"].append(e)
        elif director_needs(e) and not e.get("closed_reason"):
            # the director's digest, and an act record under `review: each`: *Needs you*, counted (§4.9b, TD-1936)
            out["needs"].append(e)
        elif entry_open(e) and e.get("kind") == "steer":
            out["steering"].append(e)
        elif outcome and outcome.get("state") == "blocked":
            # counted: work stopped on something only a person can move — until the person replies on it, when it is
            # FYI, drawn under its question as a `done` or `dropped` one is (§4.10, TD-1695)
            out["fyi" if outcome.get("replied") else "needs"].append(e)
        elif e.get("owes"):
            # the asker exited without reporting: only a person or its manager can find out what
            # happened, so that one is counted; the rest wait on a live session and are not
            (out["needs"] if e.get("asker_gone_quiet") else out["waiting"]).append(e)
        elif _answered_of(e):
            out["answered"].append(e)  # §4.9b: uncounted, and apart from FYI's notes
        elif e["id"] in settles:
            continue  # the reporting note: drawn under the question it closes, not beside it
        else:
            out["fyi"].append(e)
    for e in handed:
        st = e.get("stuck") if isinstance(e.get("stuck"), Mapping) else None
        # blocked, or stuck and a need (§6 rule 13, TD-1497 slice 4): its row moves to *Needs you*, counted
        need = _outcome_of(e).get("state") == "blocked" or (st is not None and not st.get("waiting"))
        out["needs" if need else "waiting"].append(e)
    out["fyi"].extend(_trail_rows(trail or (), at))
    # the teams a *team start* row names (§6 rule 8): a decided line pickable by one says so (TD-384)
    starting = {str(x.get("team") or "") for x in states if x.get("row") == "work"}
    for r in hidden_lines:
        # §4.5a *Inbox: Snoozed (n) fold* (TD-1349): the start of its `Hide until:` day here, as `overdue`
        # reads a civil date, as the UTC instant a mail entry's `snoozed_until` is, so the fold sorts as one
        d = _civil(r.get("hide_until"))
        until = datetime.combine(d, dtime.min).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if d else ""
        out["snoozed"].append({**r, "snoozed_until": until, "until_words": _left(until, at)})
    for r in boards:
        st = r.get("stuck") if isinstance(r.get("stuck"), Mapping) else None
        if r.get("applying"):
            # a press landing is no need of the person (§4.4 *A press is drawn as it lands*, TD-1508): the row reads
            # as the mark says, a stuck line held until the press's re-read (§6 rule 13, TD-1497)
            r = {k: v for k, v in r.items() if k != "stuck"}
            out["waiting"].append({**r, "waiting_on": queue_mod.applying_words(r["applying"])})
        elif st is not None and not st.get("waiting"):
            # stuck and a need (§6 rule 13 *What the person sees*, TD-1497): the decided line's row moves from
            # *Waiting on them* to *Needs you* (on a card, its Do group), counted, the stuck words a line under it
            out["needs"].append({**r, "standing": board_standing(r, fleet, at)})
        elif board_waits(r):
            # a copy: the board rows are the page's cache, read again by the next request
            out["waiting"].append({**r, "waiting_on": board_waiting_on(r, fleet, at, starting)})
        else:
            out["needs"].append({**r, "standing": board_standing(r, fleet, at)})
    out["needs"].sort(key=_needs_key)
    out["steering"].sort(key=lambda e: (not e.get("bound"), str(e.get("bound") or "")))
    out["waiting"].sort(key=lambda e: str(e.get("closed_at") or e.get("answered_at") or e.get("at") or ""))
    out["answered"].sort(key=lambda e: str(e.get("at") or ""), reverse=True)
    out["fyi"].sort(key=lambda e: str(e.get("at") or ""), reverse=True)
    out["snoozed"].sort(key=lambda e: str(e.get("snoozed_until") or ""))
    # the Org rollup's *m overdue* (§4.5 screen 1, TD-178): a `Due:` is a civil date, read in this host's calendar
    today = at.astimezone().date().isoformat()
    # a question's bare `TD-n` is its asker's repo's (§4.5 screen 6 *A bare ref elsewhere*, TD-1509)
    askers = {str(e["id"]): e["text_repo"] for e in entries if e.get("id") and e.get("text_repo")} if cards else {}
    for k, rows in out.items():
        # a snoozed row stays the Inbox's: the Queue has no Snooze (§4.5 screen 12)
        out[k] = [
            {
                **e,
                **item_home(
                    e,
                    cards if k != "snoozed" else None,
                    askers,
                    k != "snoozed" and needs_person(e, k),
                    entries_open,
                ),
                **design_link(e, cards, askers),  # an item about a design links its PR (TD-1531)
            }
            for e in rows
        ]
    lifts_homed(out)  # a lifts PR's item: on its one card or nowhere, never the Inbox's (§4.4, TD-3632)
    # the director's recommendation under its question, and a note about a board line on that line's card (TD-1934)
    director_joins(out, recommended)
    # each act a digest lists, linked to its card, else to its PR (§4.9b *How the person sees the acts*, TD-1936)
    digest_acts(out)
    # the rows the Director filter picks, and whether any open director mail stands (§4.9b, TD-1935)
    # a recommendation drawn under a ledger row stands too, though no section's row carries it (TD-3622)
    director_open = mark_director(out, director_senders(fleet)) or bool(recommended)
    # a stuck row and its actor's own pending or stopped holder's row: one counted item for one cause (TD-1497)
    stuck_onto_holders(out, lambda r: board_waiting_on(r, fleet, at, starting))
    # several stuck rows with one actor and reason on one surface read once (§6 rule 13, TD-1497)
    for rows in out.values():  # per section: a *waiting* row never cuts a counted one
        stuck_cut(rows)
    # an undecided line covering only members asked early counts in no **Needs you (n)**, top bar or rail (§4.4 *A
    # question whose entry only waits is asked early*, TD-2172): its early mark is the reading's (`item_home`)
    return {
        **out,
        **section_counts(out, today),
        # FYI's heading line, *· n moved to the archive this week* (§4.5a *Inbox: FYI, the archive line*, TD-2639)
        "archived_week": max(0, int(archived_week or 0)),
        "director_open": director_open,
    }


def section_counts(out: Mapping[str, Any], today: str) -> dict[str, int]:
    """The sections' numbers (`inbox_sections`): `count`, *Needs you*'s counted rows — an undecided line covering
    only members asked early counts in no **Needs you (n)**, top bar or rail (§4.4 *A question whose entry only
    waits is asked early*, TD-2172) — `queue_n` those the Queue draws, `overdue_n` its board rows past their `Due:`
    (`today` a civil date in this host's calendar), and `fyi_n`. Counted again by a read that holds rows out
    (`drop_held`, TD-3262)."""
    counted = [e for e in out["needs"] if not (e.get("early") and e.get("row") == "board")]
    return {
        "count": len(counted),
        "fyi_n": len(out["fyi"]),
        "overdue_n": sum(1 for e in counted if e.get("row") == "board" and e.get("due") and str(e["due"]) < today),
        "queue_n": sum(1 for e in counted if e.get("home") == "queue"),
    }


# A row a press took away (§4.5 *The Inbox's own time*, *What a press took away is held out*; TD-3262): a hold names
# it as one of these, each matched against a row of the Inbox part as the read draws it —
#   ("rec", sid)          every state row of the record (kill, close, Forget, restart, resume, a profile's switch)
#   ("row", sid, kind)    the row of that record or home key and kind, as the attention store keys its snooze
#   ("perm", sid, call)   that record's permission row for the call answered
#   ("id", id)            the row whose id it is: a mail or trail entry, a handed one, a home row by its key
MAIL_LIKE = ("board", "ledger", "trail")


def held_row(e: Mapping[str, Any], keys: Collection[tuple[str, ...]]) -> bool:
    """Whether a hold of `keys` takes the row `e` away. A permission row is held only for the call it answers."""
    row, sid, rid = str(e.get("row") or ""), str(e.get("sid") or ""), str(e.get("id") or "")
    state = bool(row) and row not in MAIL_LIKE
    for k in keys:
        if k[0] == "rec" and state and sid == k[1] and row != "killed":
            return True
        if k[0] == "row" and row and sid == k[1] and row == k[2] and row != "permission":
            return True
        if k[0] == "perm" and row == "permission" and sid == k[1] and str(e.get("call") or "") == k[2]:
            return True
        if k[0] == "id" and rid == k[1]:
            return True
        if k[0] == "notice" and row == "notice" and (e.get("root"), e.get("key")) == (k[1], k[2]):
            return True
    return False


def in_place(e: Mapping[str, Any], keys: Collection[tuple[str, ...]]) -> dict[str, Any] | None:
    """What a read draws for a held permission row: the first of its `after` whose call no hold names — a question
    row's always — in its place, its section and card the held row's; None where none is left."""
    for a in e.get("after") or ():
        if a.get("row") == "question" or not held_row(a, keys):
            # the row's own words and controls from the lower prompt, its place (home, card, section) the held row's
            return {**e, **a, "after": [x for x in e.get("after") or () if x is not a]}
    return None


def drop_held(rows: Iterable[Any], keys: Collection[tuple[str, ...]]) -> list[Any]:
    """`rows` less each a hold takes away, a held permission row with a lower prompt drawn in its place."""
    out: list[Any] = []
    for e in rows:
        if not isinstance(e, Mapping) or not held_row(e, keys):
            out.append(e)
        elif e.get("row") == "permission" and (r := in_place(e, keys)) is not None:
            out.append(r)
    return out


def sections_held(sections: Mapping[str, Any], keys: Collection[tuple[str, ...]], now: datetime) -> dict[str, Any]:
    """The kept sections as a read draws them while presses hold rows out (§4.5 *The Inbox's own time*, TD-3262):
    each held row dropped from every section, the rail's and the counts' numbers counted after it. No hold: as kept."""
    if not keys:
        return dict(sections)
    out = {k: drop_held(v, keys) if k in INBOX_SECTIONS or k == "snoozed" else v for k, v in sections.items()}
    return {**out, **section_counts(out, now.astimezone().date().isoformat())}


# -- the rail (design §4.5 screen 6 *The rail* and *Find*, §4.5a **Inbox page: the rail**; TD-129,
# built by TD-135) ----------------------------------------------------------------------------------

# *Urgency*: the page's own sections in the page's order. The snoozed list is not one of them: it
# is in no section and no count (§4.10 *Snooze*).
# *Later* (TD-565) is the board's rows coming up, the fold's once opened, and the ledger's *for you*
# rows, its own boxes the poll puts back, and the team start rows a stopped team's own Stop or a team
# with no record draws (§6 rule 8, TD-781), which are `INBOX_SECTIONS`' `later`.
RAIL_SECTIONS = ("needs", "steering", "waiting", "answered", "later", "fyi")
RAIL_SECTION_NAMES = {
    "needs": "Needs you",
    "steering": "Steering",
    "waiting": "Waiting on them",
    "answered": "Answered for you",
    "later": "Later",
    "fyi": "FYI",
}
# *Kinds*: a row's coarse kind, one per line (§4.5 screen 6 *The rail*)
RAIL_KINDS = ("questions", "steering", "states", "board", "ledger", "notes", "trail")
RAIL_KIND_NAMES = {
    "questions": "questions",
    "steering": "steering",
    "states": "session states",
    "board": "board items",
    "ledger": "ledger entries",
    "notes": "notes",
    "trail": "trail",
}
# the board's rows coming up and the fold's (TD-220) are drawn under *Later* (TD-565) and counted
# and picked with it: a section pick, a section line and a heading read them as *Later*
RAIL_UNDER = {"coming": "later", "unshown": "later"}
RAIL_NO_TEAM = "none"  # a row that carries no team, in the URL and on the rail's *no team* line
_FIND_EDGE = findrule.EDGE


def rail_kind(e: Mapping[str, Any]) -> str:
    """A row's coarse kind (§4.5 screen 6 *The rail*): *questions* (an `ask`, a passed-up one
    too), *steering* (a `steer`, a passed-up one too: its row is under *Steering*, §4.5a *Inbox row:
    passed up*, TD-1352), *session states* (every state row, alarms and a stuck row of its own included,
    TD-1497), *board items*,
    *notes* (a `note`, a `system` note, a reply, answered-for-you, an outcome), *trail*."""
    row = e.get("row")
    if row == "board":
        return "board"
    if row == "trail":
        return "trail"
    if row == "ledger":
        return "ledger"
    if row:
        return "states"
    if e.get("kind") == "steer":
        return "steering"
    if e.get("kind") in PERSON_ASK_KINDS or e.get("passed_up"):
        return "questions"
    return "notes"


def row_find(e: Mapping[str, Any], section: str = "") -> str:
    """The row's find text (`_row_find`) and, beside it, every searched part of its words (`row_places`): a team, a
    kind, a state row's own `find` among them, and the words its rows draw (§4.5 screen 12 *Filters*, TD-3760)."""
    found = _row_find(e, section)
    # only what it lacks: a part already in it finds nothing more, and the page carries these bytes
    extra = [s.lower() for _, _, s in row_places(e, section)]
    return " ".join([found, *dict.fromkeys(x for x in extra if x and x not in found)]).strip()


def _row_find(e: Mapping[str, Any], section: str = "") -> str:
    """The row's whole visible text, lowercased once, which the find matches every word against
    (§4.5 screen 6 *Find*): a mail row's sender, team, kind, `about`, PR, text and subject; the rows
    the home builds carry their own (`find` on a state, alarm or board row) and their subject; a
    trail row its name, kind, `how` and text. `data-find` on every row kind is this."""
    row = e.get("row")
    if row == "trail":
        return _find_text(e.get("name"), e.get("team"), e.get("kind"), "trail", e.get("how"), e.get("text"))
    if row == "ledger":
        return _find_text(e.get("id"), e.get("title"), e.get("name"), e.get("team"), e.get("kind"), e.get("held"))
    if row:  # the home's own text for the row, its subject, and its team and pill, which the row draws too
        return _with_subject(_find_text(e.get("find"), e.get("team"), e.get("state_label")), e)
    answered = e.get("answered") if section == "answered" and isinstance(e.get("answered"), dict) else {}
    pr = e.get("pr")
    found = _find_text(
        e.get("from_name") or e.get("from"),
        e.get("team"),
        e.get("kind"),
        e.get("about"),
        f"#{pr}" if isinstance(pr, int) and not isinstance(pr, bool) else "",
        e.get("text"),
        e.get("asker_name") if answered else "",
        answered.get("question") if answered else "",
        answered.get("source") if answered else "",
        # a prompt the person's rules answered names them as who answered (§4.5a, TD-641), so finds by it
        "your permissions: rules" if answered.get("answerer") == mail_mod.RULES else "",
    )
    return _with_subject(found, e)


# -- a row's words by place (design §4.5 screen 12 *Filters*: *The find reads the card's page too*; TD-3498, built
# by TD-3760) ----------------------------------------------------------------------------------------
# The places of an item's words, as the Queue's card and its page draw them; `ui/cardfind.py` reads them card by card.
QUESTION, ASKED, OTHERS, CONTEXT, FULL = "question", "asked", "others", "context", "full"

_TAG = re.compile(r"<[^>]+>")


@functools.lru_cache(maxsize=4096)
def drawn_text(text: str) -> str:
    """`text` as the closed markdown subset draws it, its tags off and its space folded; a long line kept once."""
    return " ".join(html.unescape(_TAG.sub(" ", rendermod.render(text))).split())


def _s(v: Any) -> str:
    return str(v) if v not in (None, "") else ""


def _words_of(v: Any) -> str:
    return str(v.get("text") or "") if isinstance(v, Mapping) else _s(v)


def _parts_words(e: Mapping[str, Any]) -> str:
    """A row's sentence without its instants: an age is not searched."""
    return "".join(p if isinstance(p, str) else str(p.get("lead") or "") for p in e.get("parts") or ())


# a state row's words where the record gave none: ShiftLead's own, searched for nothing
_NO_STALLED = "no output for a while, and no note"
_NO_LIMITED = "the profile is at its cap"


def row_places(e: Mapping[str, Any], section: str = "", step: bool = False) -> list[tuple[str, str, str]]:
    """`row_words` without what its refs are read from."""
    return [(place, line, searched) for place, line, searched, *_ in row_words(e, section, step)]


def row_repo(e: Mapping[str, Any]) -> str:
    """The one repo a row's bare references are of (§4.5 screen 6 *Find*, *A row's refs*): a mail row's `text_repo`, a
    board row's `repo_name`, a ledger row's `name`, any other's `repo`; "" for none. A passer's words on a passed-up
    question are the exception, read by the passer's (§4.10 *A passer's question is read by the passer's repo*), as is a
    director's recommendation under a row, read by the director's (§4.10, TD-4036)."""
    key = {None: "text_repo", "": "text_repo", "board": "repo_name", "ledger": "name"}.get(e.get("row"), "repo")
    return _s(e.get(key))


def text_refs(text: Any, repo: str) -> list[str]:
    return list(rendermod.named_refs(_s(text), repo))


def row_pr_refs(e: Mapping[str, Any], repo: str) -> list[str]:
    """A row's `pr` as its ref, drawn or not."""
    pr = e.get("pr")
    if not isinstance(pr, int) or isinstance(pr, bool):
        return []
    ref = rendermod.pr_ref(repo, pr)
    return [ref.lower()] if ref else []


def row_refs(e: Mapping[str, Any], section: str = "") -> list[str]:
    """A row's refs (§4.5 screen 6 *Find*, *A row's refs*): the references in every word it draws that a session, the
    ledger, a board or the forge wrote, markdown or plain, each with the row's repo, lower-cased and written qualified;
    its `pr`, and a mail row's own id. A list apart from the find text, which only an id word reads."""
    repo, kind = row_repo(e), e.get("row")
    words = row_words(e, section)
    sources: list[Any] = []
    if not kind:
        answered = e.get("answered") if isinstance(e.get("answered"), Mapping) else {}
        # a passed-up question's subject is the passer's first paragraph, clipped: its words read it, by their repo
        subject = "" if passed_question(e) else row_subject(e)
        sources += [e.get("text"), subject, e.get("about"), answered.get("question"), answered.get("source")]
    elif kind == "ledger":
        sources += [e.get("id"), e.get("title")]
    elif kind != "board":  # any other row: the text it draws
        sources += [e.get(k) for k in ("title", "text", "how", "subject", "find")]
    found = [ref for *_, src, of in words for ref in text_refs(src, of)]
    found += [ref for src in sources for ref in text_refs(src, repo)]
    found += row_pr_refs(e, repo)
    if not kind and findrule.is_message(mid := _s(e.get("id")).lower()):
        found.append(mid)
    return list(dict.fromkeys(found))


def refs_attr(e: Mapping[str, Any], section: str = "") -> Markup:
    """A row's `data-refs`, beside its `data-find`; nothing where it has none."""
    refs = row_refs(e, section)
    return Markup(' data-refs="{}"').format(" ".join(refs)) if refs else Markup("")


def row_words(e: Mapping[str, Any], section: str = "", step: bool = False) -> list[tuple[str, str, str, str, str]]:  # noqa: C901 — TD-3721
    """A row's words as `(place, line, searched, src, repo)`: `line` the whole line as it is drawn (what the
    *Matches* line quotes), `searched` the part of it the find reads, `src` what its refs are read from, `repo` the
    repo its bare ones are of (`row_repo`'s, but the passer's for a passed-up question's words, TD-3998, and the
    director's for its recommendation, TD-4036). The find
    reads what a person, a session, the ledger, a board or the forge wrote, whole, and of a line ShiftLead words
    itself only what it names (§4.5 screen 12's two tables). Made from the row's fields, never from drawn markup, so
    no fixed wording is in a searched part; an item's foot is in none. `e` is the row the Inbox builds (`want` the
    card's where it has one); `step`, a grouped step's line, which draws no consequence and no second sentence: both
    are *the other answers' results*'."""
    out: list[tuple[str, str, str, str, str]] = []
    own_repo = row_repo(e)

    def add(place: str, line: Any, searched: Any = None, src: str = "", repo: str | None = None) -> None:
        line = _s(line)
        searched = line if searched is None else _s(searched)
        if searched.strip():
            line = line or searched
            # what its refs are read from: the raw words where the line was drawn from markdown (`src`)
            src = src or (line if line == searched else f"{line}\n{searched}")
            out.append((place, line, searched, src, own_repo if repo is None else repo))

    def md_add(place: str, text: Any, repo: str | None = None) -> None:
        add(place, drawn_text(_s(text)), src=_s(text), repo=repo)

    def named(place: str, fmt: str, *names: Any) -> None:
        if any(_s(n) for n in names):
            add(place, fmt, " ".join(_s(n) for n in names))

    def doing(v: Any) -> None:
        if isinstance(v, Mapping) and v.get("text"):
            add(QUESTION, f"doing: {v['text']}", v["text"])

    def stuck(e: Mapping[str, Any]) -> None:
        for one in [e.get("stuck"), *(e.get("stuck_lines") or ())]:
            if isinstance(one, Mapping):
                add(QUESTION, one.get("text"), " ".join(map(str, one.get("named") or ())))

    def early(e: Mapping[str, Any]) -> None:
        if line := _s(e.get("early_line")):
            add(QUESTION, f"your answer acts {line}", _early_names(line))

    def answers(raw: Any, cs: Any, rec: Any, chosen: bool, repo: str | None = None) -> None:
        raw = [a for a in (raw if isinstance(raw, list) else []) if isinstance(a, str) and a.strip()]
        cs = cs if isinstance(cs, list) and len(cs) == len(raw) else [""] * len(raw)
        own = set() if step else drawn_leads([rec] if isinstance(rec, int) else [], e.get("want"), len(raw))
        for i, (a, c) in enumerate(zip(raw, cs, strict=True)):
            add(QUESTION, a, repo=repo)
            if chosen and isinstance(c, str) and c.strip():
                add(QUESTION if i in own else OTHERS, f"{a}: {c}", c, repo=repo)

    def press(e: Mapping[str, Any]) -> None:
        o = e.get("outcome") or {}
        add(QUESTION, f"You answered “{e['answer_given']}”" if e.get("answer_given") else "", e.get("answer_given"))
        if o.get("text"):
            add(QUESTION, f"outcome: {o['text']}", o["text"])
        if isinstance(was := e.get("was_blocked"), Mapping) and was.get("text"):
            add(QUESTION, f"was blocked: {was['text']}", was["text"])
        # an owed question's press line names whoever owes the outcome (`inbox_row.html` `owed_press`, the handed one)
        blocked = o.get("state") == "blocked"
        if section != "waiting" and (e.get("owes") or blocked) and not e.get("row"):
            who = e.get("holder_name") if e.get("handed_row") else e.get("from_name") or e.get("from")
            named(QUESTION, f"{who} could not do it: {o.get('text') or 'blocked'}" if blocked else f"{who}", who)

    kind, date_words = e.get("row"), short_date(e.get("due"), True) if e.get("due") else ""
    if kind == "ledger":
        named(ASKED, f"held by {e.get('held')}", "" if e.get("with_you") else e.get("held"))
        named(ASKED, f"with you in {e.get('with_you')}", e.get("with_you"))
        if e.get("home") == "queue" and e.get("why") != "yours" and not e.get("with_you"):
            named(ASKED, f"held until {e.get('until')}", e.get("until"))
        named(ASKED, f"added {e.get('added')}", e.get("added"))
        ans = e.get("answered") if isinstance(e.get("answered"), Mapping) else None
        if ans:
            named(ASKED, f"waits until {ans.get('until')}", ans.get("until"))
            named(ASKED, f"waiting on {ans.get('name')}", ans.get("name"))
        if e.get("ask"):
            md_add(QUESTION, e["ask"])
        else:
            add(
                QUESTION,
                f"{e.get('id') or ''} {drawn_text(_s(e.get('title')))}",
                src=f"{e.get('id') or ''} {_s(e.get('title'))}",
            )
        add(ASKED, e.get("title"))
        split = board_in_full(e.get("detail"))
        md_add(CONTEXT, split["rest"])
        md_add(FULL, split["full"])
        add(QUESTION, e.get("answer_line"))  # a moved repo's lines (§4.4b)
        add(QUESTION, e.get("put_off"))
        for q in e.get("then_yours") or ():
            add(QUESTION, f"Asked once {q} closes", q)
        early(e)
        add(QUESTION, f"your answer: {e.get('applying_words')}", "")
        if isinstance(app := e.get("applying"), Mapping):
            named(QUESTION, f"you answered “{app.get('answer')}” — landing on {e.get('name')}", app.get("answer"))
        if ans:
            outcome = ans.get("outcome") or {}
            words = " ".join(_s(x) for x in (ans.get("words"), ans.get("name"), _words_of(outcome), ans.get("until")))
            add(QUESTION, words, " ".join(_s(x) for x in (ans.get("name"), _words_of(outcome), ans.get("until"))))
            add(QUESTION, ans.get("words"), "")
            named(QUESTION, f"carried to {', '.join(map(str, (ans.get('board') or {}).get('to') or ()))}",
                  *((ans.get("board") or {}).get("to") or ()))  # fmt: skip
        if not (ans or e.get("applying") or e.get("then_yours")):
            answers(e.get("answers"), e.get("consequences"), None, True)
    elif kind == "board":
        add(ASKED, f"Due: {date_words}", date_words)
        card = e.get("card") if isinstance(e.get("card"), Mapping) else None
        if card:
            md_add(QUESTION, card.get("sentence"))
            md_add(OTHERS if step else QUESTION, card.get("leads"))
            md_add(CONTEXT, card.get("context"))
        elif e.get("lead") is not None:
            md_add(QUESTION, e.get("lead"))
            md_add(CONTEXT, e.get("rest"))
        else:
            add(QUESTION, e.get("body") or e.get("text"))
        if e.get("key"):
            add(CONTEXT, e.get("key"))
        if e.get("detail"):
            split = board_in_full(e["detail"])
            md_add(CONTEXT, split["rest"])
            md_add(FULL, split["full"])
        # an id is drawn without its repo where its short name says whose it is, so the refs are read from `id`
        for x in e.get("holds") or ():
            add(QUESTION, f"holds {x['show']}", x["show"], src=x["id"])
        if isinstance(rel := e.get("releases"), Mapping):
            label = _s(rel.get("label"))
            for x in rel.get("ids") or ():
                add(QUESTION, f"{label} releases {x['show']}", f"{label} {x['show']}", src=f"{label} {x['id']}")
        for r in e.get("replies") or ():
            add(QUESTION, f"{r.get('by')}, {r.get('date')}: {drawn_text(_s(r.get('text')))}",
                f"{r.get('by')} {r.get('date')} {drawn_text(_s(r.get('text')))}",
                f"{r.get('by')} {r.get('date')}\n{_s(r.get('text'))}")  # fmt: skip
        if isinstance(dec := e.get("decided"), Mapping):
            add(QUESTION, f"decided: {dec.get('text')} · {dec.get('date')}",
                " ".join(_s(dec.get(k)) for k in ("text", "date", "for")))  # fmt: skip
        if line := _s(e.get("stale_line")):
            add(QUESTION, line, m.group(1) if (m := re.match(r"\w+ (\w{3} \d+) —", line)) else "")
        if section == "waiting" or e.get("waiting_on"):
            add(QUESTION, e.get("waiting_on"), _waiting_names(_s(e.get("waiting_on"))))
        stuck(e)
        early(e)
        for q in e.get("then_yours") or ():
            add(QUESTION, f"Asked once {q} closes", q)
        for r in e.get("director_recommends") or ():
            add(QUESTION, f"The director recommends: {r.get('text')}", r.get("text"), repo=_s(r.get("repo")))
        if not (e.get("decided") or section == "waiting"):
            answers(e.get("answers"), e.get("consequences"), None, True)
    elif kind in ("red_pr", "fork_pr", "login_pr"):
        said = " ".join(e.get("named") or ())
        if kind == "red_pr":
            add(QUESTION, _parts_words(e) or e.get("text"), said)
        elif kind == "fork_pr":
            add(QUESTION, e.get("text"), said)
        else:
            state = said_text(e.get("state_parts") or []) or _s(e.get("state"))
            add(QUESTION, f"#{e.get('pr')} {e.get('whose')} — {state}", said)
        add(QUESTION, e.get("title"))
    elif kind == "stuck":
        add(ASKED, e.get("name"))
        add(QUESTION, _parts_words(e) or e.get("text"), " ".join(e.get("named") or ()))
    elif kind == "trail":
        add(ASKED, e.get("name"))
    elif kind:  # a session's state row and the home's other rows, whose own sentences are ShiftLead's
        add(ASKED, e.get("name"))
        add(ASKED, e.get("title"))
        # the card draws the row's subject, *<kind> · <what>*: the kind is ShiftLead's word
        add(QUESTION, e.get("subject"), _s(e.get("subject")).partition(" · ")[2])
        text = _s(e.get("text"))
        if kind in ("permission", "stalled", "limited"):
            add(QUESTION, text, "" if text in (_NO_STALLED, _NO_LIMITED) else text)
        elif kind == "question":
            add(QUESTION, text, re.sub(r"^[a-z_]+: ", "", text))
        elif kind == "restart" and (m := re.match(r"restart wanted · (.*?) — (.*)$", text)):
            why = "" if m.group(2) == "no reason given" else m.group(2)
            add(QUESTION, text, " ".join([why, *sorted(queue_mod.refs(m.group(1), _s(e.get("repo"))))]))
        if isinstance(held := e.get("held"), Mapping):
            add(QUESTION, held.get("name"))
        doing(e.get("doing"))
        if m := re.match(r"its questions go to (.+) while it cannot answer$", _s(e.get("routed_to"))):
            add(QUESTION, m.group(0), "" if m.group(1) == "you" else m.group(1))
        stuck(e)
    else:  # mail: an ask, a steer, a note, a handed entry, an answered or owed question
        named(ASKED, f"from {e.get('from_name') or e.get('from')}", e.get("from_name") or e.get("from"))
        named(ASKED, f"held by {e.get('holder_name')}", e.get("holder_name"))
        pr = e.get("pr")
        if isinstance(pr, int) and not isinstance(pr, bool):
            add(ASKED, f"#{pr}")
        named(ASKED, f"re {e.get('about')}", e.get("about"))
        named(ASKED, f"reply to {e.get('reply_to')}", e.get("reply_to"))
        if e.get("design_pr"):
            add(ASKED, f"design #{e['design_pr']}", f"#{e['design_pr']}")
        text, answered = _s(e.get("text")), e.get("answered") if isinstance(e.get("answered"), Mapping) else None
        q = passed_question(e)
        one = bool(q) or (not (e.get("routed") and not e.get("passed_up")) and rendermod.one_sentence(text))
        # a one-sentence question is its own headline; a note's explicit subject is drawn beside its text
        theirs = (passed_repo(e) or "") if q else None  # the passer's words, by the passer's repo (§4.10, TD-3998)
        subject = "" if one and (not e.get("subject") or e.get("kind") in ("ask", "steer")) else row_subject(e)
        add(QUESTION, subject, repo=theirs)
        if q:
            lead, rest = rendermod.paragraph_break(q) or (q, "")
            md_add(QUESTION, lead, theirs)
            md_add(CONTEXT, rest, theirs)
        elif one:
            lead, rest = rendermod.paragraph_break(text) or (text, "")
            md_add(QUESTION, lead)
            md_add(CONTEXT, rest)
        else:
            md_add(CONTEXT, text)
        recommends = []
        rec = e.get("recommend")
        if isinstance(rec, Mapping) and rec.get("text"):
            passes = [p["recommend"] for p in e.get("passes") or () if isinstance(p, Mapping) and p.get("recommend")]
            names = e.get("passer_names") if isinstance(e.get("passer_names"), Mapping) else {}
            for one in passes if len(passes) > 1 else [rec]:
                who = names.get(_s(one.get("by"))) or e.get("passer_name") or one.get("by")
                by_repo = (_s(one.get("repo")) or theirs) if q else None  # each passer's own, where it was stamped
                recommends.append((f"{who} recommends: {one.get('text')}", f"{who} {one.get('text')}", by_repo))
        for line, searched, by_repo in recommends:
            add(CONTEXT if q else QUESTION, line, searched, repo=by_repo)
        if q or (e.get("routed") and not e.get("passed_up")):
            named(CONTEXT, f"from {e.get('from_name') or e.get('from')}", e.get("from_name") or e.get("from"))
            if q:
                md_add(CONTEXT, text)
        if e.get("default"):
            add(CONTEXT if q else QUESTION, f"unless you say otherwise: {e['default']}", e["default"])
        if na := not_answered(e):
            add(QUESTION, f"not answered by {na['name']}: {na['words']}", na["name"])
        if around := routed_around(e):
            add(QUESTION, around, re.sub(r"^routed around ", "", around))
        add(QUESTION, e.get("holder_waits"), re.sub(r"^waits:? ", "", _s(e.get("holder_waits"))))
        if isinstance(look := e.get("looked_by"), Mapping) and look.get("text"):
            who = look.get("name") or look.get("seat") or ""
            add(QUESTION, f"{who} read it: {look['text']}", f"{who} {look['text']}")
        for r in e.get("director_recommends") or ():
            add(QUESTION, f"The director recommends: {r.get('text')}", r.get("text"), repo=_s(r.get("repo")))
        early(e)
        for t in e.get("then_yours") or ():
            add(QUESTION, f"Asked once {t} closes", t)
        if section == "waiting":  # the one place the asker's line is drawn (`inbox_row.html` `waiting`)
            doing(e.get("asker_doing"))
        doing(e.get("holder_doing"))
        press(e)
        stuck(e)
        if answered:
            named(ASKED, f"{e.get('asker_name') or answered.get('asker')} asked",
                  e.get("asker_name") or answered.get("asker"))  # fmt: skip
            md_add(QUESTION, answered.get("question"))
            add(QUESTION, f"source: {answered.get('source')}", answered.get("source"))
        shots = e.get("look_shots") or ()
        for shot in shots:
            add(QUESTION, shot.get("name") if isinstance(shot, Mapping) else shot)
        if e.get("shows") == "recommend":
            add(QUESTION, f"The director recommends: {text}", text)
        if e.get("want") != "answered":
            # an owed question's answers are drawn again as plain replies, with nothing beside them
            owed = e.get("owes") or e.get("outcome")
            # a passed-up question's answers are the passer's, its recommendation first (§4.9b)
            answers(e.get("answers"), None if owed else e.get("consequences"), e.get("recommended"), True, theirs)
    return out


def row_searched(e: Mapping[str, Any], section: str = "") -> str:
    """Every searched part of a row, lowercased."""
    return " ".join(s for _, _, s in row_places(e, section)).lower()


def _with_subject(found: str, e: Mapping[str, Any]) -> str:
    """A row's find text and its subject, the subject added once and only where the text does not
    already hold it — a subject derived from the text is its first sentence."""
    subject = row_subject(e).lower()
    return f"{found} {subject}".strip() if subject and subject not in found else found


templates.env.globals["rail_kind"] = rail_kind
templates.env.globals["row_find"] = row_find
templates.env.globals["refs_attr"] = refs_attr
templates.env.globals["row_subject"] = row_subject
templates.env.globals["subject_is_lead"] = subject_is_lead
templates.env.globals["rail_sections"] = RAIL_SECTIONS
templates.env.globals["rail_section_names"] = RAIL_SECTION_NAMES
templates.env.globals["rail_kinds"] = RAIL_KINDS
templates.env.globals["rail_kind_names"] = RAIL_KIND_NAMES


def find_words(find: str) -> list[str]:
    """The find's words (§4.5 screen 6 *Find*): lowercased, a word's edge punctuation dropped, so
    *517,* finds what *517* does, and a `TD-` number padded; a `#` is kept, as a `!` before digits
    is, and a bare number finds *#517* as a substring of it anyway."""
    return [findrule.find_word(w) for w in (findrule.trim(x) for x in str(find or "").lower().split()) if w]


def find_matches(text: str, words: Collection[str], refs: Collection[str] = ()) -> bool:
    """Every word must match, in any order: an id word whole in the row's text or among its refs (`findrule`), any other
    as a substring of the text."""
    return all(
        findrule.in_text(w, text) or findrule.in_refs(w, refs) if findrule.is_id_word(w) else w in text for w in words
    )


def rail_picks(query: Mapping[str, Any]) -> dict[str, Any]:
    """The picks a page's URL carries (§4.5 screen 6 *The rail*): `team`, `repo`, `sec` and `kind` as
    comma lists — `none` is *no team* — and `find`. An unknown section or kind is dropped, never an error:
    a link survives a renamed line by showing a little more."""

    def lst(key: str) -> list[str]:
        return [x.strip() for x in str(query.get(key) or "").split(",") if x.strip()]

    return {
        "team": lst("team"),
        "repo": lst("repo"),
        "sec": [x for x in lst("sec") if x in RAIL_SECTIONS],
        "kind": [x for x in lst("kind") if x in RAIL_KINDS],
        "find": str(query.get("find") or "").strip(),
    }


def rail_rows(
    sections: Mapping[str, Any],
    ahead: Collection[Mapping[str, Any]] = (),
    ledger: Collection[Mapping[str, Any]] = (),
) -> list[dict[str, str]]:
    """Every row on the page that the rail counts, as the things a pick reads: its section, its teams
    (`none` for no team), its repo, coarse kind and find text. A board row carries its repo (`repo`,
    the pick's value, and `repo_label`, its words) and, as its teams, every team whose repo it is —
    `none` where no team works it — so a team pick narrows board rows to the team's repo (TD-722,
    built by TD-741); every other row carries its one team and no repo. The snoozed list is in no count, and
    a row the Queue draws (`home: queue`) is on no line here. `ahead` is
    the board's rows coming up (TD-220), in section `coming`, and `ledger` the ledger's *for you*
    rows (`ledger_rows`), in section `later`: both counted under *Later* (TD-565); the fold's rows
    (`unshown`) join only once it is opened, in the browser."""
    return [
        {
            "section": sec,
            "teams": _rail_teams(e),
            "repo": str(e.get("repo_name") or "") if e.get("row") == "board" else "",
            "repo_label": str(e.get("repo") or e.get("repo_name") or "") if e.get("row") == "board" else "",
            "kind": rail_kind(e),
            "find": row_find(e, sec),
            "refs": row_refs(e, sec),
        }
        for sec, rows in [*((s, sections.get(s) or ()) for s in RAIL_SECTIONS), ("coming", ahead), ("later", ledger)]
        for e in rows
        if e.get("home") != "queue"  # drawn on its Queue card, not on this page (§4.5 screen 6 *Where a row is drawn*)
        and not _uncounted(e)  # *waiting, then yours* and the like stay in the list, counted nowhere (TD-1926)
    ]


def _rail_teams(e: Mapping[str, Any]) -> list[str]:
    """The teams a row is counted under and picked by: a board row's are its repo's (TD-741); a row carrying the
    director's open mail is the **Director** line's too (`@director`, §4.9b *The Director filter*, TD-1935)."""
    if e.get("row") == "board":
        out = [str(t) for t in e.get("teams") or () if t] or [RAIL_NO_TEAM]
    else:
        out = [str(e.get("team") or "") or RAIL_NO_TEAM]
    return [*out, DIRECTOR_PICK] if e.get("director") else out


def rail_counts(  # noqa: C901 — TD-3721
    rows: Collection[Mapping[str, Any]], picks: Mapping[str, Any], director: bool = False
) -> dict[str, Any]:
    """The rail's counts and the section headings' (§4.5 screen 6 *The rail*): **every count is a
    count of rows on the page now**. Within a group the picks are OR'd, across groups AND'd, and a
    group with nothing picked means all of it; the find is a fourth group. For a line: a picked line
    reads its share of the page; an unpicked line in a group with a pick reads 0; an unpicked line
    in a group without one reads its share under the other groups' picks. `all` is the line's count
    with no filter at all. A **team** line counts that team's *Needs you* rows — *which team needs
    me* (TD-135's steer to the techlead, 2026-09-25) — a board row among them under each team whose
    repo it is, so a team's count and the page narrowed to it agree; a **repo** line counts that
    repo's *Needs you* rows the same way (TD-741). `app.js`'s `AO.railCounts` is this function
    again, over the rows in the DOM, and a test holds the two to one answer. The **Director** line (`@director`,
    §4.9b *The Director filter*, TD-1935) is the *Teams* group's last, drawn where `director` (the org defines one,
    and `director.work` is on or open director mail stands) or the URL picks it, so the pick can be undone; it
    counts the *Needs you* rows carrying the director's open mail, as a team's line counts its own."""
    words = find_words(picks.get("find") or "")
    pick = {g: set(picks.get(g) or ()) for g in ("team", "repo", "sec", "kind")}

    def vals(r: Mapping[str, Any], group: str) -> list[str]:
        if group == "team":
            return list(r["teams"])
        if group == "repo":
            return [r["repo"]] if r["repo"] else []
        return [RAIL_UNDER.get(r["section"], r["section"])] if group == "sec" else [r["kind"]]

    def passes(r: Mapping[str, Any], skip: str = "") -> bool:
        for g, want in pick.items():
            if g != skip and want and not want.intersection(vals(r, g)):
                return False
        return find_matches(r["find"], words, r.get("refs") or ())

    teams = sorted({t for r in rows for t in r["teams"] if t not in (RAIL_NO_TEAM, DIRECTOR_PICK)})
    if any(RAIL_NO_TEAM in r["teams"] for r in rows):
        teams.append(RAIL_NO_TEAM)
    # a picked team no row carries still gets its line, so the pick can be undone
    teams += [t for t in picks.get("team") or () if t not in teams and t != DIRECTOR_PICK]
    if director or DIRECTOR_PICK in (picks.get("team") or ()):
        teams.append(DIRECTOR_PICK)
    labels: dict[str, str] = {}
    for r in rows:
        if r["repo"]:
            labels.setdefault(r["repo"], r["repo_label"] or r["repo"])
    repos = sorted(labels)
    repos += [x for x in picks.get("repo") or () if x not in repos]

    def line(group: str, value: str, among: Collection[Mapping[str, Any]]) -> dict[str, int]:
        mine = [r for r in among if value in vals(r, group)]
        shown = 0 if pick[group] and value not in pick[group] else sum(1 for r in mine if passes(r, group))
        return {"shown": shown, "all": len(mine)}

    needs = [r for r in rows if r["section"] == "needs"]
    return {
        "filtered": bool(pick["team"] or pick["repo"] or pick["sec"] or pick["kind"] or words),
        "sections": {s: line("sec", s, rows) for s in RAIL_SECTIONS},
        "teams": {t: line("team", t, needs) for t in teams},
        "team_order": teams,
        "repos": {x: line("repo", x, needs) for x in repos},
        "repo_order": repos,
        "repo_labels": {x: labels.get(x, x) for x in repos},
        "kinds": {k: line("kind", k, rows) for k in RAIL_KINDS},
        "heads": {
            s: {
                "shown": sum(1 for r in rows if vals(r, "sec") == [s] and passes(r)),
                "all": sum(1 for r in rows if vals(r, "sec") == [s]),
            }
            for s in RAIL_SECTIONS
        },
    }


# **Not clear** on a ledger entry (§4.10 rule 6, *a ledger entry*; TD-1853): the fixed words `ledger_decide` writes
LEDGER_NOT_CLEAR = board_mod.LEDGER_NOT_CLEAR  # its home is `sessionorc.board`, beside the board's (TD-3455)


def not_clear_on(e: Mapping[str, Any], how: str) -> bool:
    """Whether an item draws **Not clear** (design §4.5a row **Not clear**, §4.10 rule 6; TD-1853): an open `ask` or
    `steer` to the person (a passed-up one among them, an orphan's too), a board `decide` or `act` line not yet
    decided, and a ledger entry that waits on the person — but never a look (an entry carrying `shots`, a board line
    drawn as a live look's pair) nor a question rerouted or routed around to the person (its `routed` envelope),
    and no other item. `how` is the row's road, as `answer_row` names it: `mail`, `board` or `ledger`; the caller
    draws it only where the item's answers are drawn, so an answered entry or a waiting line never reaches here."""
    if how == "mail":
        shots = e.get("shots")
        return (
            e.get("kind") in ("ask", "steer")
            and e.get("from") not in ("person", "system")
            and not e.get("closed_reason")
            and not (isinstance(shots, list) and any(isinstance(x, str) and x.strip() for x in shots))
            and not (e.get("routed") and not e.get("passed_up"))  # a pass-up is the passer's words
        )
    if how == "board":
        return e.get("kind") in ("decide", "act") and not e.get("decided") and not e.get("pair")
    return how == "ledger"


# the page computes its rail from its sections when a caller did not (a test rendering the template
# directly, as the rows are shaped by `shaped` and `suggested_answers` whoever renders them)
templates.env.globals["rail_picks"] = rail_picks
templates.env.globals["look_pair"] = look_pair
templates.env.globals["not_clear_on"] = not_clear_on
templates.env.globals["not_clear_board"] = board_mod.NOT_CLEAR
templates.env.globals["not_clear_ledger"] = LEDGER_NOT_CLEAR
templates.env.globals["rail_rows"] = rail_rows
templates.env.globals["rail_counts"] = rail_counts


NOT_YET_ANSWERS = ("not yet", "keep waiting")  # an `Answers:` naming one has **Not yet** in its own place (§4.4b)


def _moved_fields(e: Mapping[str, Any], need: Mapping[str, Any], team: str, now: datetime) -> dict[str, Any]:
    """What a ledger row of a moved repo's draws beyond an old one's (§4.4b, §4.5a): `lifts`, one bool per answer in
    step with the answers kept; `not_yet`, on every question and step the person can press; `later`, the index of an
    answer that is **Not yet** by name, else None; `session_do`, **Have a session do it** after **Done** on a step
    with no answers of its own, where a team services the repo, never on one that ends *only you can do this* nor on
    one that came back; and `tomorrow`, the first day the date box takes."""
    if not e.get("moved"):
        return {"moved": False}
    offered = [a for a in need.get("answers") or () if str(a.get("label") or "").strip()]
    later = next((i for i, a in enumerate(offered) if str(a["label"]).strip().casefold() in NOT_YET_ANSWERS), None)
    sentence = str(need.get("sentence") or "").strip().rstrip(".").casefold()
    session = (
        need.get("kind") == "step"
        and not offered
        and bool(team)
        and need.get("state") != "returned"
        and not sentence.endswith("only you can do this")
    )
    return {
        "moved": True,
        "lifts": [bool(a.get("lifts")) for a in offered],
        "not_yet": need.get("kind") in ("decision", "step"),
        "later": later,
        "session_do": session,
        "tomorrow": (now.astimezone(UTC).date() + timedelta(days=1)).isoformat(),
    }


def _added_words(day: str, today: date | None = None) -> str:
    """A ledger row's age words from its `Added:` date (§4.5a **Inbox row: ledger entry**):
    *added Oct 7*, the year after it when it is not `today`'s year (the caller's local day, else the clock's, TD-2491);
    nothing for a date it cannot read."""
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return ""
    words = f"added {d.strftime('%b')} {d.day}"
    return words if d.year == (today or date.today()).year else f"{words}, {d.year}"


def ledger_rows(lf: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """`ledger_for_you`'s rows, every group's, in its order: what the rail counts under *Later* (`rail_rows` leaves out
    a row *waiting, then yours*, TD-1926) and the Repo page lists *for you*, where such a row stays."""
    return [r for g in (lf or {}).get("groups") or () for r in g.get("rows") or ()]


# how long the rows' build keeps a repo's ledger rows that nothing they read moved: their time words — an answer's age,
# a claim's lease, an entry's added words — are then derived again for every repo (TD-3245)
LEDGER_FRESH = timedelta(seconds=60)


def ledger_for_you(
    repos: Mapping[str, Any],
    fleet: Collection[dict[str, Any]],
    named: Mapping[str, str] | None = None,
    now: datetime | None = None,
    inbox: Iterable[Mapping[str, Any]] = (),
    every: Mapping[str, Any] | None = None,
    handed: Iterable[Mapping[str, Any]] = (),
    kept: dict[str, Any] | None = None,
    inbox_rev: Any = None,
) -> dict[str, Any]:
    """The ledger's rows of the Inbox's **Later** section (design §4.5 screen 6 *The ledger's entries
    that wait on you*, §4.5a **Inbox row: ledger entry**, TD-368, TD-565): the entries §4.4 *Repo
    facts* sorts *for you* in the home's repo facts (`repos`, keyed by checkout, in the registry's
    order), one group per repo with any, each in the Repo page's order (priority, then id). A row is
    a mail row's shape — `row: "ledger"`, its `kind` (*ledger · yours* for a gated `Owner: paul`, *ledger ·
    your decision* for a `decision (paul)` item), `name` the repo, `team`, `at` its `Added:` date and
    `added` its words, `pri`, `held`, `title`, `detail`, `answers`, `default` (the default's text), `applying` and
    `applying_words` while a press on it lands (§4.4 *A press is drawn as it lands*, TD-1508),
    `root` and `url`, and for **Start session** (TD-678) the entry's `type`, `why` (`yours` or
    `decision`) and `holder`, the id of the first live record claiming it — with `held` the names of
    the live records of that repo claiming it (by `same_td`), and `own`, the person's own live session on it by its
    claim or its `with-td-` name (`queue.beside_td`), first by id, where **Open session** goes first (TD-1984); an
    entry an
    open decided line's `Context:` names (the repo's work orders' `refs`) is left out; the team the
    rail's *Teams* picks filter by — the definitions' team for the repo (`named`, by resolved
    checkout), else the team most of its live records carry, else none; the link the Repo page
    opened on the id. `n` is every row, counted under *Later* alone. An entry held out of the lanes is a
    `decision (<person>)` row like any (§4.4 *Holding an entry is a decision on it*, TD-1297).

    `inbox` is the person inbox's entries with `_owing` applied: a `decision (paul)` row whose question the person
    has answered carries `answered` while its asker acts on the answer (§4.4 *The card's status*, TD-1316, by
    `queue.answered_hold`) — the asker's name, the question's kind, `words` (the answer as its row says it), `age`
    (the answer's) and `outcome` (its `done`, if any) — and draws no answers. `every` is every repo's facts, the
    bare `TD-n` link's index (the Repo page passes one repo as `repos`); `repos` where none is given. `entries` is
    every open entry of `every` by `<repo>#TD-n`, each `{repo, part_of, part_of_raw, blocked_by}`: what a board
    line covers is read through it (`ui.queue.covered`, TD-1380). `handed` is the `inbox` read's `handed` list: a
    row its open hand-off's `refs` name, not *with you*, carries `answered` of kind `handed`, *handed to <seat>*
    (`queue.handed_hold`, §4.5 screen 12 *Three verbs: Have a session do it*, TD-1660), when no answer holds it.

    `lift_item` is every row's one stamp for **Lift the hold** on the entry's own item and rows (§4.4 *Where Lift the
    hold is drawn*, TD-1879): the entry carries `decision (<p>)`, `<p>` the home's person, is not theirs to do, no
    press is landing on it, and case (d) does not hold (`queue.lift_case_d`); a holder clears nothing. A mail
    answer's `answered` then carries `lift: {root, id}`, which a `blocked` outcome on its question draws.

    `kept` is the rows' build's own (§4.4 *The rows a page draws*, TD-3245): each repo's group by root, with the
    reading's `n` and what every repo's rows read beside it (`_ledger_beside`) they were derived from, and what reads
    every repo's ledger and boards (`_ledger_cross`). A repo whose `n` and beside hold is not derived again; a reading
    with no `n` always is. Every repo it no longer reads is dropped from it. `inbox_rev` is the person inbox's `rev`,
    which every write to the person inbox moves: the questions are told by it, since the UI stamps each read of them
    with its ages and its asker's state, and with none by their digest; the hand-offs, the holders' copies, which no
    write to the person inbox need follow, by a digest of what a row reads of them (`HANDED_READ`)."""
    now = now or datetime.now(UTC)
    live = [s for s in fleet if not is_ended(s) and s.get("repo")]
    questions = [q for q in inbox or () if isinstance(q, Mapping)]
    handed = [h for h in handed or () if isinstance(h, Mapping)]
    states = {str(s.get("id")): str(s.get("state") or "") for s in fleet if s.get("id")}
    names = {str(s.get("id")): str(s.get("name") or s.get("id")) for s in fleet if s.get("id")}
    readings = {
        str(r.get("name") or Path(str(r.get("root") or k)).name): r
        for k, r in (every if every is not None else repos or {}).items()
        if isinstance(r, dict)
    }
    # a question's bare `TD-n` is its asker's repo's, as the Queue's reading links it (TD-1509)
    askers = queue_mod.asker_repos(
        [*questions, *handed], fleet, queue_mod.repo_roots(every if every is not None else repos)
    )
    boards, claims, alive = _hold_inputs(readings, fleet, now)
    # what reads every repo's ledger and boards, once a build where none of them moved (TD-3245)
    held = kept if every is None else None  # the Repo page's one repo keeps nothing
    cross = _ledger_cross(readings, boards, now, every if every is not None else repos, held)
    c = {
        "now": now,
        "named": named,
        "live": live,
        "questions": questions,
        "handed": handed,
        "states": states,
        "names": names,
        "askers": askers,
        "boards": boards,
        "claims": claims,
        "alive": alive,
        "cross": cross,
    }
    if held is not None and (not isinstance(at := held.get("at"), datetime) or not at <= now < at + LEDGER_FRESH):
        held["at"] = now  # every repo's derived again: its time words are a minute old at most
    beside = _ledger_beside(cross, c, fleet, inbox_rev, held["at"]) if held is not None else ""
    rows_kept = held.setdefault("repos", {}) if held is not None else None
    for root in [x for x in rows_kept or () if x not in (repos or {})]:
        rows_kept.pop(root, None)  # type: ignore[union-attr]
    groups: list[dict[str, Any]] = []
    for root, r in (repos or {}).items():
        if not isinstance(r, dict):
            continue
        sig = (r.get("n"), beside)
        got = rows_kept.get(root) if rows_kept is not None and r.get("n") is not None else None
        if got is not None and got[0] == sig:
            if got[1] is not None:
                groups.append(kept_copy(got[1]))
            continue
        group = _ledger_group(root, r, c)
        if rows_kept is not None:
            rows_kept[root] = (sig, kept_copy(group))
        if group is not None:
            groups.append(group)
    entries_open = {q: {**v, "open_work": list(v["open_work"])} for q, v in cross["entries"].items()}
    said = sorted(str(s["id"]) for g in groups for row in g["rows"] for s in row.get("director_recommends") or ())
    return {
        "n": sum(g["n"] for g in groups),
        "groups": groups,
        "entries": entries_open,
        **({"recommended": said} if said else {}),
    }


def _director_says(questions: Iterable[Mapping[str, Any]], ref: str) -> list[dict[str, Any]]:
    """The director's open recommendations on the question entry `ref` (`<repo>#TD-n`) holds, each `{id, text, repo}`,
    drawn under its row (§4.4b *A delegate's answer*, TD-3622)."""
    return [
        {"id": e.get("id"), "text": e.get("text") or "", "repo": e.get("text_repo") or ""}
        for e in questions
        if e.get("shows") == "recommend" and e.get("joins") == ref and not entry_closed(e)
    ]


def _ledger_group(root: Any, r: dict[str, Any], c: Mapping[str, Any]) -> dict[str, Any] | None:  # noqa: C901 — TD-3721
    """One repo's group of `ledger_for_you`'s rows, `{repo, rows, n}`, or None where none of its entries waits on the
    person: derived from the repo's reading and `c`, what every repo's rows read beside it (`ledger_for_you`'s). The
    rows' build derives it only for a repo whose reading, or what it reads beside it, moved (TD-3245)."""
    from .repo import PRIORITY_RANK  # repo imports this module: read at call time

    now, named, live, questions, handed = c["now"], c["named"], c["live"], c["questions"], c["handed"]
    states, names, askers, boards, claims, alive = (
        c["states"],
        c["names"],
        c["askers"],
        c["boards"],
        c["claims"],
        c["alive"],
    )
    x = c["cross"]
    opens, linked, covered, lines, held_of, how, go = (
        x["opens"],
        x["linked"],
        x["covered"],
        x["lines"],
        x["held_of"],
        x["how"],
        x["go"],
    )
    work = how.fact
    name = str(r.get("name") or Path(str(r.get("root") or root)).name)
    entries = [
        e
        for e in ((r.get("ledger") or {}).get("entries") or [])
        if isinstance(e, dict)
        and e.get("for_page") == "for-you"
        and queue_mod.qid(name, str(e.get("id"))) not in covered
    ]
    loose = [u for u in (r.get("ledger") or {}).get("unnumbered") or () if ledger_mod.item_kind({"moved": True, **u})]
    today = now.astimezone(UTC).date().isoformat()  # what an unnumbered entry's `until` is read against
    if not entries and not loose:
        return None
    every = [e for e in ((r.get("ledger") or {}).get("entries") or []) if isinstance(e, dict)]
    opened = {str(e.get("id")) for e in every}
    here = Path(str(r.get("root") or root)).resolve()
    mine = [s for s in live if Path(str(s["repo"])).resolve() == here]
    # the repo's key a board line's `<repo>#TD-n` is read against, as the press reads it (TD-1831)
    here_root = str(r.get("root") or root)
    repo_key = lb.origin_path(str(r.get("remote") or "")) or Path(here_root).name.lower()
    tally: dict[str, int] = {}
    for s in mine:
        if s.get("team"):
            tally[str(s["team"])] = tally.get(str(s["team"]), 0) + 1
    team = (named or {}).get(str(here)) or (max(sorted(tally), key=lambda t: tally[t]) if tally else "")
    rows = []
    for e in sorted(entries, key=lambda e: (PRIORITY_RANK.get(e.get("priority") or "", 9), e["id"])):
        holders = [
            s
            for s in mine
            if any(
                isinstance(p, dict) and same_td(p.get("ref"), e["id"]) and p.get("status") == "claimed"
                for p in s.get("progress") or []
            )
        ]
        held = [str(s.get("name") or s.get("id")) for s in holders]
        # the person's own live session on it, by its claim or its `with-td-` name, by id: the row's **Open
        # session** goes there first, though nothing holds the entry (§4.5a *Inbox row: ledger entry*, TD-1984)
        own = sorted(
            (s for s in mine if not s.get("unattended") and (s in holders or beside_td(s.get("name"), e["id"]))),
            key=lambda s: str(s.get("id")),
        )
        # a moved repo's item is read from its record (§4.4b): a step is *yours to do*, and no board or mail hold,
        # gate pair or counted work is read for it
        moved = bool(e.get("moved"))
        owner = ledger_mod.item_kind(e) == "owner" if moved else ledger_mod.is_person_owner(e.get("owner"))
        need = e.get("need") if moved and isinstance(e.get("need"), Mapping) else {}
        off = ledger_mod.put_off(e)
        # the labels and, beside each, what it leads to (§4.10 *The answers' split*, TD-913): a card draws both
        got = e.get("consequences") if isinstance(e.get("consequences"), list) else []
        pairs = [(str(a), str(got[i]) if i < len(got) else "") for i, a in enumerate(e.get("answers") or ())]
        pairs = [(a, c) for a, c in pairs if a.strip()]
        answers = [a for a, _ in pairs]
        heads = mail_mod.form_heads(answers)  # in step with the answers kept (§4.5a **<head>…**, TD-1698)
        d = e.get("default")
        ok = isinstance(d, int) and not isinstance(d, bool) and 0 <= d < len(answers)
        added = str(e.get("added") or "")
        got_q = (
            queue_mod.answered_hold(
                {**e, "repo": name},
                questions,
                states,
                linked,
                now,
                boards=boards,
                claims=claims,
                entries=opens,
                live=alive,
                asker_repo=askers,
                lines=lines,
            )  # fmt: skip
            if not owner and not moved
            else None
        )
        if got_q is None and not moved and handed and not any(not s.get("unattended") for s in holders):
            # a step handed by Have a session do it, its ask open, and the entry not *with you* (TD-1660)
            got_q = queue_mod.handed_hold({**e, "repo": name}, handed, boards, linked, now)
        applying = dict(e["applying"]) if isinstance(e.get("applying"), Mapping) else None
        # **Lift the hold** on the entry's own item and rows (§4.4 *Where Lift the hold is drawn*, TD-1829, built
        # by TD-1879): it carries the person's gate, is not theirs to do, no press is landing on it, and no open
        # undecided line asks its hold (case (d)); a session holding it clears nothing (*No holder test*)
        me_q = queue_mod.qid(name, str(e["id"]))
        fact = list(work.get(me_q) or ())
        early_of = (
            how.early.get(me_q, "")
            if not got_q and applying is None and not any(not s.get("unattended") for s in holders)
            else ""
        )
        builds = list(go.get(me_q) or ())
        # the gate's own pair on a held question with no answers of its own (§4.5 screen 6, TD-2172, built by
        # TD-2186): `Go | Not yet`, no default, Go its lift — the sweep's line's answers, pressed by index
        pair = not moved and queue_mod.gate_pair(
            {**e, "repo": name},
            fact=fact,
            held=me_q in held_of,
            builds=builds,
            boards=boards,
            refs_open=linked,
            lines=lines,
        )
        if pair:
            pairs = [(a, "") for a in queue_mod.GATE_PAIR]
            answers = [a for a, _ in pairs]
            heads = mail_mod.form_heads(answers)
            ok = False
        lift_item = bool(
            not owner
            and (not moved or need.get("kind") == "decision")
            and applying is None
            and not fact  # a member with the fact draws no Lift, whatever its word (TD-1926, TD-2172)
            # a design with held builds draws it as **Go now** from `go_builds` (TD-2027)
            and me_q not in held_of  # a held build: its design's question lifts it (TD-2026)
            and ledger_mod.decided_by(dict(e), ledger_mod.PERSON_OWNER)
            and not queue_mod.lift_case_d({**e, "repo": name}, boards, opens, repo_key, held_of)
        )
        says = _director_says(questions, f"{name}#{e['id']}")
        rows.append(
            {
                "row": "ledger",
                "id": e["id"],
                "director_recommends": says,  # drawn under its question (§4.4b *A delegate's answer*, TD-3622)
                "row_id": f"ledger:{name}:{e['id']}",  # the row's `data-msg` and fold key: an id is per repo
                # its operations' target, as `ops.ledger_target` names it: the row's `data-target` (TD-3199)
                "op_target": f"ledger:{queue_mod.qid(name, e['id'])}",
                "kind": "ledger · yours" if owner else "ledger · your decision",
                "name": name,
                "title": e.get("title") or "",
                "subject": mail_mod.clip_subject(str(e.get("title") or "")),  # §4.10 *A subject on every entry*
                "pri": (str(e.get("priority") or "")[:1] or "?").upper(),
                "held": ", ".join(held),
                "holder": str(holders[0].get("id") or "") if holders else "",  # **Open session** (TD-678)
                "own": str(own[0].get("id") or "") if own else "",  # the person's own, first (TD-1984)
                "type": str(e.get("type") or ""),  # the role **Start session** takes, by `entries:`
                "why": "yours" if owner else "decision",  # `repoconfig.WORK_OPENING`'s key
                "until": str(e.get("until") or ""),  # *held until <it>* (TD-795)
                "team": team,
                "at": added,
                "added": _added_words(added, now.astimezone().date()),
                "detail": "\n".join(str(x) for x in e.get("detail") or () if isinstance(x, str)).strip("\n"),
                "answers": answers,
                "consequences": [c for _, c in pairs],
                "heads": heads,
                "ask": str(e.get("ask") or ""),  # its one sentence on a card (§4.10)
                # a moved repo's (§4.4b): the line of an item put off, what was answered on one that came back, and
                # whether a step is a look, whose *Works* is its Done
                "put_off": off,
                "answer_line": ledger_mod.answer_line(need, now.astimezone(UTC).date()),
                "look": need.get("kind") == "step" and bool(answers),
                "step": need.get("kind") == "step",  # draws **Done** wherever its row is (§4.5a)
                **_moved_fields(e, need, team, now),  # **Not yet**, **Have a session do it** and the rest (§4.4b)
                "default": answers[d] if ok and not heads[d] else "",
                # the gate's own pair (TD-2186): each button's title says what it does to the hold
                "gate_pair": pair,
                "reask_days": queue_mod.REASK_DAYS,
                "root": str(r.get("root") or root),  # the checkout `ledger_decide` names the repo by
                # what the row's controls read, as a Queue row carries them (§4.5 screen 12 *any open row*, TD-905)
                "page": str(e.get("for_page") or ""),
                "blocked_open": any(str(b) in opened for b in e.get("blocked_by") or ())
                or bool(e.get("parts_open")),  # an open part counts as an open blocker (TD-1130)
                "builds_open": ledger_mod.builds_open(e),
                "url": f"/repo/{quote(name)}#{quote(e['id'])}",
                # the entry it is `Part of` while it carries `decision (paul)`: a line naming that one covers
                # this row too (`queue.covered_by`, §4.4 *The card's status*, TD-1364)
                "parent": (queue_mod.parent_qid({**e, "repo": name}) or "")
                if ledger_mod.decided_by(dict(e), queue_mod.PERSON)
                else "",
                "answered": _held_answered(
                    got_q,
                    questions,
                    names,
                    now,
                    lift={"root": here_root, "id": e["id"], "go_builds": builds} if lift_item else None,
                )
                if got_q
                else None,
                "lift_item": lift_item,
                "go_builds": builds,  # a design with a question's held builds, which Go now reads (TD-2026)
                # the fact, whatever the row reads, and *waiting, then yours* where no earlier word stands — no
                # answer, hand-off, the person's own session holding it, or press landing (TD-1926): counted
                # nowhere, drawn grey
                "open_work": fact,
                "then_yours": fact
                if fact and not got_q and applying is None and not any(not s.get("unattended") for s in holders)
                else None,
                # *asked early* where no earlier word stands (TD-2184): its question drawn whole, counted nowhere
                "early": bool(early_of),
                "early_line": early_of,
                # a press landing on it (§4.4 *A press is drawn as it lands*, TD-1508): no need of the person
                "applying": applying,
                "applying_words": queue_mod.applying_words(e["applying"])
                if isinstance(e.get("applying"), Mapping)
                else "",
            }
        )
        if isinstance(e.get("explained"), Mapping):
            rows[-1]["explained"] = dict(e["explained"])  # the explainer's words, or that it has them (§4.9i)
        # a held build's word (§4.4 *A design's question is asked once, on the design*, TD-2026), where no
        # earlier word stands — the person's own session holding it, a press landing, a hand-off or a mail answer
        # (a board answer it replaces): no answers, no Lift, counted nowhere, and out of *Later*
        design = held_of.get(me_q, "")
        if (
            design
            and applying is None
            and not any(not s.get("unattended") for s in holders)
            and not (got_q and got_q.get("kind") != "board")
        ):
            rows[-1].update(
                held_by=design,
                held_word=f"waits on {design.rpartition('#')[2]}'s question",
                answers=[],
                consequences=[],
                heads=[],
                default="",
                answered=None,
                then_yours=None,
                early=False,
                early_line="",
                lift_item=False,
                gate_pair=False,
                not_yet=False,
                session_do=False,
            )
    for u in loose:  # no number yet: drawn by its title, and takes no press (§4.4b)
        n = u["need"]
        early = ledger_mod.is_early({"moved": True, **u}, today)
        early_line = ""
        if early and n.get("state") == "early":
            early_line = "once its blocker closes"  # no entry in the reading to name it from
        elif early:  # its own date or event, in an entry's words
            waits = queue_mod.Counted({}, {}, {}, {"": ledger_mod.gate_waits(u, today)})
            early_line = queue_mod.early_line("", waits, {})
        rows.append(
            {
                "row": "ledger",
                "id": "",
                "row_id": f"ledger:{name}:{n['id']}",
                "kind": "ledger · yours" if n.get("kind") == "step" else "ledger · your decision",
                "name": name,
                "title": u.get("title") or "",
                "subject": mail_mod.clip_subject(str(u.get("title") or "")),
                "pri": "?",
                "why": "yours" if n.get("kind") == "step" else "decision",
                "ask": str(n.get("sentence") or ""),
                "team": team,
                "at": "",
                "added": "",
                "detail": "\n".join(ledger_mod.need_detail(n)),
                "answers": [],
                "url": f"/repo/{quote(name)}",
                "unnumbered": True,
                "put_off": ledger_mod.put_off({"moved": True, "need": n}),
                "early": early,  # §4.4b *An entry with no number yet*
                "early_line": early_line,
            }
        )
    return {
        "repo": name,
        "rows": rows,
        "n": sum(1 for x in rows if not _uncounted(x)),
    }


def _uncounted(e: Mapping[str, Any]) -> bool:
    """A ledger row drawn and counted nowhere: *waiting, then yours* (TD-1926), *asked early* (TD-2184), a held build's
    (TD-2026), and a moved repo's question put off (§4.4b)."""
    return bool(e.get("then_yours") or e.get("early") or e.get("held_by") or e.get("put_off"))


def _ledger_stamp(r: Mapping[str, Any]) -> str:
    """What of a repo's reading another repo's ledger rows read (`_ledger_cross`): its name, root and remote, its
    open entries and its boards, as one digest."""
    got = [r.get("name"), r.get("root"), r.get("remote"), (r.get("ledger") or {}).get("entries"), r.get("boards")]
    return hashlib.blake2b(json.dumps(got, sort_keys=True, default=str).encode(), digest_size=16).hexdigest()


def _ledger_cross(
    readings: Mapping[str, Any],
    boards: Mapping[str, Any],
    now: datetime,
    source: Mapping[str, Any],
    kept: dict[str, Any] | None,
) -> dict[str, Any]:
    """What every repo's ledger rows read from every repo's ledger and boards (`ledger_for_you`'s): the open entries,
    what a decided line covers, the boards' `decide` lines, the held builds, the counted work and the open entries'
    index. With `kept` (the rows' build's own, TD-3245) it is derived again only where a repo's stamp (`_ledger_stamp`,
    read again only where its reading's `n` moved) or the day moved, and its key is `kept`'s `cross`."""
    today = now.astimezone(UTC).date().isoformat()
    key = ""
    if kept is not None:
        stamps = kept.setdefault("stamps", {})
        for root in [x for x in stamps if x not in source]:
            stamps.pop(root, None)
        marks = []
        for root, r in sorted(source.items(), key=lambda x: str(x[0])):
            if not isinstance(r, dict):
                continue
            got = stamps.get(root)
            if r.get("n") is None or got is None or got[0] != r.get("n"):
                got = stamps[root] = (r.get("n"), _ledger_stamp(r))
            marks.append((str(root), got[1]))
        key = json.dumps([today, marks])
        if (was := kept.get("cross")) is not None and was[0] == key:
            return was[1]
    opens = {
        queue_mod.qid(n, str(e.get("id"))): {**e, "repo": n}
        for n, r in readings.items()
        for e in (r.get("ledger") or {}).get("entries") or ()
        if isinstance(e, dict) and e.get("id")
    }
    linked = queue_mod.open_refs(
        opens, {n: o for n, r in readings.items() if (o := lb.origin_path(str(r.get("remote") or "")))}
    )
    # an entry an open decided line covers has been answered: that line is its row now, a *Waiting on them* row
    # while it waits on its session (TD-565) — names it, names its parent while it carries `decision (paul)`, or
    # lists it in `Parts:`, on any board the home reads (§4.4 *The card's status*, TD-1364)
    covered = queue_mod.open_decided_covers(boards, opens, linked, person_only=True)
    # every board's `decide` lines, read once for every row's hold and pair rather than once a row (TD-3192)
    lines = queue_mod._board_lines(boards)
    # each `decision (paul)` member's counted open work (§4.4 *The card's status*, TD-1926), by the Queue's builder
    origins = {n: lb.origin_path(str(r.get("remote") or "")) or "" for n, r in readings.items()}
    # a design with a question takes in its held builds' work (§4.4 *A design's question is asked once*, TD-2026)
    held_of = queue_mod.held_map(opens, boards, linked, lines=lines)
    resolve = queue_mod.item_resolver(origins)
    counted = queue_mod.counted_work(opens, resolve, held_of, today=today)
    # the fact and the early line of each member (§4.4 *A question whose entry only waits is asked early*, TD-2172)
    how = queue_mod.asked(counted, opens, held_of)
    work = how.fact
    go = queue_mod.go_builds(held_of, opens)  # each design with a question's held builds, its row's `go_builds`
    # the open entries of every repo read, by `<repo>#TD-n`: what a board line covers is read through them
    # (`ui.queue.covered`, TD-1380) — its `decision (paul)` members `Part of` a `Context:` entry
    entries_open = {
        q: {
            **{k: e.get(k) for k in ("repo", "part_of", "part_of_raw", "blocked_by", "key", "owner")},
            # its design, where it is a held build: what a covering line's Go releases (`ui.queue.releases_of`, TD-2026)
            **({"held_by": held_of[q]} if q in held_of else {}),
            "open_work": work.get(q) or [],  # the fact, which a covering line reads (`ui.queue.line_then_yours`)
            # what an early member waits on, which a covering line and an `ask --lift` read (`ui.queue.line_early`,
            # `ui.queue.mail_early`, TD-2172)
            "early_line": how.early.get(q, ""),
        }
        for q, e in opens.items()
    }
    out = {
        "key": key,
        "opens": opens,
        "linked": linked,
        "covered": covered,
        "lines": lines,
        "held_of": held_of,
        "how": how,
        "go": go,
        "entries": entries_open,
    }
    if kept is not None:
        kept["cross"] = (key, out)
    return out


# what a ledger row reads of a hand-off (`queue.handed_hold`), the digest `_ledger_beside` keys hand-offs by (TD-3245)
HANDED_READ = ("id", "holder", "entry", "outcome", "closed_reason", "at")


def _ledger_beside(
    cross: Mapping[str, Any],
    c: Mapping[str, Any],
    fleet: Collection[Mapping[str, Any]],
    inbox_rev: Any = None,
    at: datetime | None = None,
) -> str:
    """What a repo's ledger rows read beside its own reading, as one digest (TD-3245): every repo's ledger and boards
    (`_ledger_cross`'s key), `at`, when every repo's were last derived (`LEDGER_FRESH`: an answer's age, a claim's
    lease, an entry's added words), the person inbox's questions (its `rev`, where the caller has one: the UI's read
    stamps them with ages), the hand-offs by what a row reads of them (`HANDED_READ`: they are the holders' copies,
    which the person inbox's `rev` does not follow), the teams, and of the records what a row reads — each one's id,
    name, repo, host, team, whether it is unattended, its claims and whether it has ended, never its state as it moves
    turn by turn."""
    records = sorted(
        (
            {k: s.get(k) for k in ("id", "name", "repo", "dir", "host", "team", "unattended", "progress")}
            | {"gone": is_ended(s)}
            for s in fleet
            if isinstance(s, Mapping)
        ),
        key=lambda s: str(s.get("id")),
    )
    # a hand-off is the holder's copy, in the holder's session inbox, not the person's: the person inbox's `rev` does
    # not move for it, so it is told by what `queue.handed_hold` reads of it, never its `holder_state` stamp
    handed = sorted(
        ({k: h.get(k) for k in HANDED_READ} for h in c["handed"]),
        key=lambda h: (str(h.get("holder")), str(h.get("id"))),
    )
    got = [
        cross["key"],
        (at or c["now"]).isoformat(),
        inbox_rev
        if isinstance(inbox_rev, int) and not isinstance(inbox_rev, bool)
        else [dict(q) for q in c["questions"]],
        handed,
        c["named"],
        records,
    ]
    return hashlib.blake2b(json.dumps(got, sort_keys=True, default=str).encode(), digest_size=16).hexdigest()


def _hold_inputs(  # noqa: C901 — TD-3721
    readings: Mapping[str, Mapping[str, Any]], fleet: Collection[Mapping[str, Any]], now: datetime
) -> tuple[dict[str, list[Any]], dict[str, str], dict[str, str]]:
    """What a board answer's hold reads (`queue.answered_hold`, §4.4 *The card's status*, TD-1368), as the Queue's
    reading builds it: the boards by repo name, each live unattended record's unexpired claims — `board:<key>` and
    `<repo>#TD-n`, the person's own sessions left out — to its id, and the live records by id and name."""
    boards = {n: list((r.get("boards") or {}).get("boards") or ()) for n, r in readings.items()}
    by_root: dict[Path, str] = {}
    for n, r in readings.items():
        try:
            by_root[Path(str(r.get("root") or n)).resolve()] = n
        except OSError:
            continue
    claims: dict[str, str] = {}
    alive: dict[str, str] = {}
    for s in sorted(fleet, key=lambda s: str(s.get("id") or "")):
        if not s.get("id") or is_ended(s):
            continue
        sid = str(s["id"])
        alive.setdefault(sid, sid)
        alive.setdefault(str(s.get("name") or sid), sid)
        if not s.get("unattended"):
            continue
        try:
            home = by_root.get(Path(str(s.get("repo") or "")).resolve()) if s.get("repo") else None
        except OSError:
            home = None
        for p in s.get("progress") or ():
            if not isinstance(p, Mapping) or p.get("status") != "claimed":
                continue
            ref, at = str(p.get("ref") or ""), instant(p.get("at"))
            if at is None or now - at >= mail_mod.LEASE_TTL:
                continue
            if ref.startswith(workorders_mod.PREFIX):
                claims.setdefault(ref, sid)
            elif home and entryid.ID_RE.fullmatch(ref):
                claims.setdefault(queue_mod.qid(home, ref), sid)
    return boards, claims, alive


def _board_age(day: Any, now: datetime) -> str:
    """A board answer's age from its `Decided:` date, a civil date: *3d*, or "" on the day itself."""
    try:
        d = date.fromisoformat(str(day or "")[:10])
    except ValueError:
        return ""
    days = (now.astimezone().date() - d).days
    return f"{days}d" if days > 0 else ""


def _held_answered(
    got: Mapping[str, Any],
    questions: list[Mapping[str, Any]],
    names: Mapping[str, str],
    now: datetime,
    lift: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """A ledger row's `answered` (§4.5 screen 12 *Three wants*, TD-1316) from `answered_hold`'s: its asker's name,
    the question's kind, `words` — what the question's row says of the answer (`_owing`'s `answer_given`, else its
    `answer_how`) — `age`, the answer's (a board's is `days`), and `outcome`, its `done` outcome where one is
    sent. A board answer's
    (`kind: board`, TD-1368) carries `board`, the line's `{key, open, to}`, and `words` *you answered "<its
    `Decided:` words>" on the board* — a delegated one's *<delegate> answered "<words>" for you on the board
    (<scope>)* (TD-1939) — its `days` the `Decided:` date's; a kept-waiting one `until`, its date. A mail
    answer's carries `lift`, `{root, id, go_builds}` (`go_builds` a design with a question's held builds, TD-2026),
    where the row's `lift_item` is set (the caller passes it then): a `blocked` outcome on its question draws the
    entry's **Lift the hold**, whose press is `ledger_lift_reply` (§4.4 *Where Lift the hold is drawn*, TD-1879); the
    board and handed answers carry none."""
    if got.get("kind") == "handed":
        # a step handed by Have a session do it (§4.5 screen 12, TD-1660): its seat and the first send's age
        asker = str(got.get("asker") or "")
        outcome = got.get("outcome") if isinstance(got.get("outcome"), Mapping) else None
        return {
            "mid": str(got.get("mid") or ""),
            "asker": asker,
            "name": names.get(asker, asker),
            "kind": "handed",
            "words": "you handed this step on",
            "at": str(got.get("closed_at") or ""),
            "age": _age(got.get("closed_at"), now),
            "outcome": {"state": "blocked", "text": str(outcome.get("text") or "")} if outcome else None,
        }
    if got.get("kind") == "board":
        line = got.get("line") if isinstance(got.get("line"), Mapping) else {}
        asker = str(got.get("asker") or "")
        said = str(line.get("said") or "")
        quoted = f" \u201c{said}\u201d" if said else ""
        if who := str(line.get("delegate") or "").strip():  # a delegated answer (ledgerboard v3.4, TD-1939)
            within = str(line.get("scope") or "").strip()
            words = f"{who} answered{quoted} for you on the board" + (f" ({within})" if within else "")
        else:
            words = f"you answered{quoted} on the board"
        return {
            "mid": "",
            "asker": asker,
            "name": names.get(asker, asker),
            "kind": "board",
            "words": words,
            "given": "" if who else said,
            "road": "ledger" if line.get("entry_answer") else "board",  # which sentence it reads (TD-3496)
            # counted in days, and plain text where the card draws it: no clock word, and moves the rows' revision
            "days": _board_age(got.get("closed_at"), now),
            "outcome": None,
            "until": str(got.get("until") or ""),
            "board": {
                "key": str(line.get("key") or ""),
                "open": bool(line.get("open")),
                "to": list(line.get("to") or ()),
            },
        }
    q = next((x for x in questions if x.get("id") == got.get("mid")), {})
    given = str(q.get("answer_given") or "")
    outcome = got.get("outcome") if isinstance(got.get("outcome"), Mapping) else None
    # the reply on its `blocked` outcome: the question row's own, as `_blocked_words` aged it, else the outcome's here
    rep = _outcome_of(dict(q)).get("replied") if q.get("replied_age") else (outcome or {}).get("replied")
    rep = rep if isinstance(rep, Mapping) else {}
    return {
        "mid": str(got.get("mid") or ""),
        "asker": str(got.get("asker") or ""),
        "name": names.get(str(got.get("asker") or ""), str(got.get("asker") or "")),
        "kind": str(got.get("kind") or ""),
        "words": f"you answered \u201c{given}\u201d" if given else str(q.get("answer_how") or "you answered"),
        "given": given,
        # what else the person's press drew, for the reading to quote: typed words, or **Go with it**
        "typed": "" if given else str(q.get("answer_words") or ""),
        "go_with_it": q.get("closed_reason") == "go_with_it",
        "at": str(got.get("closed_at") or ""),
        "age": _age(got.get("closed_at"), now),
        # its `state` and, on a replied `blocked` one, the question row's own `replied_age` (`_blocked_words`): the
        # press line's replied form, *… could not do it: <text>; you replied <age> ago.* (TD-1843 step 9)
        "outcome": {
            "state": str(outcome.get("state") or ""),
            "text": str(outcome.get("text") or ""),
            "replied": outcome.get("state") == "blocked" and isinstance(outcome.get("replied"), Mapping),
            "replied_at": str(rep.get("at") or "") if outcome.get("state") == "blocked" else "",
            "replied_age": _age(rep.get("at"), now) if outcome.get("state") == "blocked" else "",
        }
        if outcome
        else None,
        "lift": {
            "root": str(lift.get("root") or ""),
            "id": str(lift.get("id") or ""),
            "go_builds": [str(b) for b in lift.get("go_builds") or ()],
        }
        if lift
        else None,
    }


templates.env.globals["ledger_rows"] = ledger_rows
