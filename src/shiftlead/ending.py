"""How a session's close is said (design §4.5 *The card's anatomy* row 5 (b), §4.5a **doing**, TD-262,
built by TD-265): the record's `closer: {by, why, at}` in the card's words, one function the page
and `ao status -v` both call so the two cannot drift. Plain Python with nothing of the page in it,
since `ao` runs without the `ui` extra."""

from __future__ import annotations

import contextlib
import math
import signal
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sessionorc.agent_common import gate_holds
from sessionorc.instants import instant
from sessionorc.models import tokens_short, turn_stamp

# the tick's closes (§6): rule 3's and a
# sit-out's (§4.9c), a move down the login list (§4.9e), a lost brief's replay (rule 1), an extra's three ends
# (§4.9 *closed back to held*), the host cap's (§4.9), a retired anchor seat's (§4.9b) a stage act's three and
# a finished session's (§4.9c, `stage_start.end`, `stage_start.finish`) — and an older record's rule 9 close; every
# `why` the tick writes has its words (TD-2298). `wanted`, `brief`, `flow` and
# `cache` are kept for records closed before TD-4750 removed the rules that wrote them
TICK_WHY = {
    "finished": "team finished",
    "wanted": "for a restart",
    "brief": "brief changed",
    "flow": "flow changed",
    "sit_out": "flow sat it out",
    "seat": "seat done",
    "work-off": "director.work turned off",  # its watch fill closed at the turn-off (§4.9b, TD-1934)
    "cache": "cache lapsed",
    "login-move": "to move to another login",
    "lost-brief": "brief lost",
    "extra_held": "extra back to held",
    "out_of_work": "out of work, back to held",
    "extra_dropped": "extra dropped",
    "host_full": "host full",
    "retired": "anchor seat retired",
    "its stage record no longer names it": "stage record moved on",
    "its audit's run record no longer names it": "audit record moved on",
    "its job record no longer names it": "job record moved on",
    "its part is over": "its part is over",
    "no open record names it": "no record names it",
    "its claim was refused: ": "its claim was refused",  # where the home said nothing more
}


def closer_words(s: Mapping[str, Any], names: Mapping[str, str] | None = None) -> str:
    """*closed by you* (a person's: the UI, or `ao` outside a session), *closed itself* (the record's
    own id), *closed by <name>* (another session: its name where `names` knows the id, else the id),
    *closed by the tick · <why>* (the home's), and bare *closed* for a record with no closer — every
    one written before the field, and a node older than it. A record whose run a signal ended adds
    *· after <exit_words>*, so a killed holder closed a tick later still says how its run ended
    (§4.2 *A session the machine ended*, TD-2818). Never raises: a malformed field reads as none."""
    words = _closer_words(s, names)
    e = s.get("ended")
    if isinstance(e, dict) and e.get("how") == "signal":
        words += f" · after {exit_words(s, names)}"
    return words


def _closer_words(s: Mapping[str, Any], names: Mapping[str, str] | None) -> str:
    c = s.get("closer")
    by = str(c.get("by") or "") if isinstance(c, dict) else ""
    if not by:
        return "closed"
    if by == "person":
        return "closed by you"
    if by == s.get("id"):
        return "closed itself"
    if by == "tick" and c.get("why") == "wind_down":
        # a Wind down's close names its presser from the record's mark (§4.9a *What it leaves*, TD-1898)
        mark = s.get("wind_down")
        presser = str(mark.get("by") or "") if isinstance(mark, Mapping) else ""
        if presser == "person":
            return "closed by the tick · after your Wind down"
        if presser:
            return f"closed by the tick · after {(names or {}).get(presser) or presser}'s Wind down"
        return "closed by the tick · after a Wind down"
    if by == "tick":
        said = str(c.get("why") or "")
        # a claim the home refused says itself (§4.9c act 5, TD-4130), its advice to the session cut off
        refused = said.startswith("its claim was refused: ") and said not in TICK_WHY
        why = said.partition(" (a lease")[0] if refused else TICK_WHY.get(said)
        return "closed by the tick" + (f" · {why}" if why else "")
    return f"closed by {(names or {}).get(by) or by}"


def worktree_words(s: Mapping[str, Any], card: bool = False) -> str:
    """What a close did with the worktree its start made (design §4.1 *A close reaps the worktree it made*,
    TD-979), drawn after the directory: *kept — <why>* (`worktree_kept`), *reaped* (`worktree_reaped_at`), or
    *reaped — branch kept, <why>* with each kept branch named where there are two (`branch_kept`, a map of
    branch to why). On the Session card (`card`), a branch kept because its commits were never on origin
    adds *(the repo's reaper takes a landed one)* (§4.1 *Kept, and said*). "" when neither field is set, and
    for anything malformed; never raises."""
    kept = s.get("worktree_kept")
    if isinstance(kept, str) and kept:
        return f"kept — {kept}"
    if not s.get("worktree_reaped_at"):
        return ""
    branches = s.get("branch_kept")
    whys = {str(b): str(w) for b, w in branches.items()} if isinstance(branches, Mapping) else {}
    if not whys:
        return "reaped"
    if len(whys) == 1:
        words = f"reaped — branch kept, {next(iter(whys.values()))}"
    else:
        words = "reaped — branches kept, " + "; ".join(f"{b}: {w}" for b, w in whys.items())
    if card and any(w.endswith("never on origin") for w in whys.values()):
        words += " (the repo's reaper takes a landed one)"
    return words


# The tool's own end, said for a reason it gives without a code (§4.5 row 5 (b), TD-490): the one reason
# §4.5 words for a person; any other (`logout`, `other`) is said as the tool gave it.
EXIT_REASON = {"prompt_input_exit": "the composer closed"}


def shells_of(s: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The record's background shells (§4.2 *A background shell task*, TD-761), oldest `since` first and
    one with no readable `since` last, so the oldest named is one whose age can be said; a malformed
    entry is left out rather than costing the card."""
    got = [sh for sh in (s.get("shells") or []) if isinstance(sh, dict)] if isinstance(s.get("shells"), list) else []
    return sorted(got, key=lambda sh: (instant(sh.get("since")) is None, str(sh.get("since") or "")))


def own_work(s: Mapping[str, Any]) -> tuple[list[str], list[str]] | None:
    """**Working on its own** (§4.2, TD-734, TD-761, TD-1147): an `idle` record with a live subagent or a
    live background shell (the view's `subagents_live`, `shells_live`) — the card and `ao status` both draw
    it *working*. The ending's parts (*1 subagent*, *2 shells*, never *0 subagents*) and what is live
    (*subagents*, *background shells*); None when it is not idle or nothing of its own is live. A wait the
    caller reads (§4.2 *Waiting*) does not hide it (`pill_of`), and the record stays `idle` in every payload."""
    if s.get("state") != "idle":
        return None
    n = s.get("subagents") if isinstance(s.get("subagents"), int) else 0
    shells = shells_of(s)
    live_subs, live_shells = s.get("subagents_live") is True, s.get("shells_live") is True and bool(shells)
    if not (live_subs or live_shells):
        return None
    parts: list[str] = []
    what: list[str] = []
    if live_subs and n:
        parts.append(f"{n} subagent{'' if n == 1 else 's'}")
        what.append("subagents")
    if live_shells:
        parts.append(f"{len(shells)} shell{'' if len(shells) == 1 else 's'}")
        what.append("background shells")
    return parts, what


def unseen(s: Mapping[str, Any]) -> bool:
    """**Unseen** (§4.2 *Unseen*, TD-1228): an interactive record, not `closed`, a turn of which ended after
    the person last looked — its turn stamp (`turn_stamp`) past `seen_at` — whatever its pill reads; a record
    still on its first turn has no stamp and no mark. A mark beside the pill, never in it; the card leaves it
    off a seat drawn *on call*."""
    stamp = turn_stamp(s)
    if not stamp or s.get("unattended") or s.get("state") == "closed":
        return False
    return not s.get("seen_at") or stamp > str(s["seen_at"])


def pill_of(s: Mapping[str, Any], waiting: bool) -> str | None:
    """**One order** (§4.2, TD-1222, TD-1227): the pill of an `idle` record, which the card and `ao status`
    both draw — its own work live reads *working* whether or not a wait reads (`waiting`, the caller's
    reading); with none, a wait reads *waiting*; with neither, None (the record's own state)."""
    if own_work(s):
        return "working"
    return "waiting" if waiting and s.get("state") == "idle" else None


def clock(iso: Any, now: datetime | None = None) -> str:
    """An instant as the host's local clock, *12:31*, with the day once it is not today (*Thu 12:31*) —
    the card's form. "" for anything unreadable."""
    at = instant(iso)
    if at is None:
        return ""
    with contextlib.suppress(OverflowError, ValueError, OSError):  # a year off a hand-repaired file: UTC
        at = at.astimezone()
    today = (now or datetime.now(UTC)).astimezone().date()
    return ("" if at.date() == today else at.strftime("%a ")) + f"{at:%H:%M}"


def gate_number(mark: Mapping[str, Any], now: datetime | None = None) -> str:
    """The gate's number as every text writes it (§4.2 *Limited by your line*, TD-3209): *<account> <label> n% ≥
    line%* — the mark's `account`, or its `profile` where it has none — and for a mark carrying `projected`,
    *<account> <label> projected n% ≥ line%, last read <age> ago*, the age counted now from `read_at` and left out
    without it. "" where the mark's numbers cannot be read."""
    pct, line = mark.get("pct"), mark.get("line")
    if any(isinstance(n, bool) or not isinstance(n, int | float) for n in (pct, line)):
        return ""
    who = str(mark.get("account") or mark.get("profile") or "default")
    what = f"{who} {mark.get('label') or '?'}"
    if not mark.get("projected"):
        return f"{what} {pct:g}% ≥ {line:g}%"
    text = f"{what} projected {pct:g}% ≥ {line:g}%"
    if (at := instant(mark.get("read_at"))) is not None:
        secs = max(0.0, ((now or datetime.now(UTC)) - at).total_seconds())
        m = int(secs // 60)
        age = f"{m}m" if m < 120 else f"{m // 60}h" if m < 48 * 60 else f"{m // 1440}d"
        text += f", last read {age} ago"
    return text


def gate_move(mark: Mapping[str, Any], now: datetime | None = None) -> str:
    """*line moves <when>*, or *resets <when>* where the line's next move is the window's reset; "" with none."""
    nxt = clock(mark.get("next"), now)
    if not nxt:
        return ""
    at = instant(mark.get("next"))
    same = at is not None and at == instant(mark.get("resets"))
    return f"{'resets' if same else 'line moves'} {nxt}"


def limit_words(view: Mapping[str, Any], now: datetime | None = None) -> dict[str, str] | None:
    """**The one composer** of a limit's word and hover (design §4.2 *Limited by your line*, §4.5a *state pill
    hover*; TD-3209): `{word, title}` for a `limited` view (the tool's own) or one `agent_common.gate_holds` reads
    (the line the person's reserve makes), else None. It never names a team's reserve priority."""
    if view.get("state") == "limited":
        when = clock(view.get("limited_reset"), now)
        return {
            "word": "limited",
            "title": f"limited by the tool's own limit, {f'resets {when}' if when else 'no reset known'}",
        }
    if not gate_holds(view, now or datetime.now(UTC)):
        return None
    mark = view["gated"]
    line = mark.get("line")
    word = "limited"
    if isinstance(line, int | float) and not isinstance(line, bool):
        word = f"limited · {round(line)}%"
    said = ", ".join(x for x in (gate_number(mark, now), gate_move(mark, now)) if x)
    switched = mark.get("switched")
    keep = (
        "`ao gate`, or the Tools page's keep back"
        if switched is True
        else "`ao gate`, or the Settings page's Usage card"
        if switched is False
        else "`ao gate`"
    )
    title = (
        f"limited by your line{f': {said}' if said else ''} — idle in every payload; it resumes by itself once every "
        f"window is under its line; to go on now, raise the line by keeping back less ({keep}) or Take over; the line "
        "holds while the reading, or past trust a reading for its projection, is at or over it"
    )
    return {"word": word, "title": title}


def adapter_missing_words(s: Mapping[str, Any]) -> str:
    """*no claude-code adapter on kmaster* for a record whose host has not registered its tool's
    adapter (design §4.3 *An adapter this host does not have*, TD-3443), as the card and `ao status` say it; else ""."""
    if not s.get("adapter_missing"):
        return ""
    return f"no {s.get('adapter') or 'tool'} adapter on {s.get('host') or 'this host'}"


def exit_words(s: Mapping[str, Any], names: Mapping[str, str] | None = None, now: datetime | None = None) -> str:  # noqa: C901 — TD-3726
    """**An exit, and how** (design §4.5 row 5 (b), §4.2 the `SessionEnd` row, TD-490), from the record's
    `ended`: *exited · code N* for a dead pane or a tool end that carried its code, *exited · <reason>*
    for the tool's own end without one (*the composer closed* for `prompt_input_exit`), *killed by you* /
    *killed by <name>* / *killed itself* / *killed by the tick · <why>* for a kill, *killed · out of
    memory* / *killed · SIGKILL* for a signal (`signal_words`, TD-2818), *pane gone · found
    12:31* when the tick found the tmux session gone, and *… by a host agent down since 12:30* when
    that was the agent's first tick after a start; *· after wrap-up* when `wrapup_at` precedes the
    exit. A record with no `ended` (one older than the field, a node older than it) reads *exited*,
    with its `exit_code` where it has one. Never raises: a malformed field reads as none."""
    e = s.get("ended") if isinstance(s.get("ended"), dict) else {}
    how = str(e.get("how") or "")
    code = e.get("code") if "code" in e else (s.get("exit_code") if not how else None)
    code = code if isinstance(code, int) and not isinstance(code, bool) else None
    if how == "kill":
        by = str(e.get("by") or "")
        if by == "person":
            words = "killed by you"
        elif by and by == s.get("id"):
            words = "killed itself"
        elif by == "tick":
            words = "killed by the tick" + (f" · {e['why']}" if isinstance(e.get("why"), str) and e["why"] else "")
        elif by:
            words = f"killed by {(names or {}).get(by) or by}"
        else:
            words = "killed"
    elif how == "gone":
        found = clock(e.get("found") or e.get("at"), now)
        words = "pane gone" + (f" · found {found}" if found else "")
        if found and (down := clock(e.get("down_since"), now)):
            words += f" by a host agent down since {down}"
    elif how == "signal":
        words = signal_words(e)
    elif code is not None:
        words = f"exited · code {code}"
    elif how == "tool" and isinstance(e.get("reason"), str) and e["reason"]:
        words = f"exited · {EXIT_REASON.get(e['reason'], e['reason'])}"
    else:
        words = "exited"
    mark = s.get("wind_down") if isinstance(s.get("wind_down"), dict) else {}
    wrap, at = instant(s.get("wrapup_at") or mark.get("at")), instant(e.get("at"))  # a Wind down's mark too
    if wrap is not None and at is not None and wrap < at:
        words += " · after wrap-up"
    return words


def signal_words(e: Mapping[str, Any]) -> str:
    """A signal ending's words (§4.5 row 5 (b), §4.2 *A session the machine ended*, TD-2818): *killed · out of
    memory* where the kernel's line matched (`oom`), else *killed · SIGKILL* by the signal's name, *killed · signal
    64* for a number with no name, bare *killed* for none."""
    if e.get("oom"):
        return "killed · out of memory"
    n = e.get("signal")
    if not isinstance(n, int) or isinstance(n, bool):
        return "killed"
    try:
        return f"killed · {signal.Signals(n).name}"
    except ValueError:
        return f"killed · signal {n}"


def ending_hover(s: Mapping[str, Any], names: Mapping[str, str] | None = None, now: datetime | None = None) -> str:
    """The state pill's hover on an `exited` or a `closed` record (§4.5a **state pill hover**, TD-490):
    row 5 (b)'s words and the time — *killed by you · 12:31*, *closed by the tick · team finished ·
    09:12*; a gone pane's words carry their own time. "" for any other state."""
    state = s.get("state")
    if state == "closed":
        words, at = closer_words(s, names), s.get("closed_at")
    elif state == "exited":
        e = s.get("ended") if isinstance(s.get("ended"), dict) else {}
        words, at = exit_words(s, names, now), (None if e.get("how") == "gone" else e.get("at"))
    else:
        return ""
    when = clock(at, now)
    return f"{words} · {when}" if when else words


def ending_unnamed(s: Mapping[str, Any], names: Mapping[str, str] | None = None, now: datetime | None = None) -> bool:
    """True where an ended record does not name its ending (§4.5 *The Focus screen's anatomy* item 3, TD-964): its
    words before the time and any *· after wrap-up* are bare *exited*, bare *killed*, bare *closed* (a close whose
    closer is not recorded) or *pane gone …* (a pane the tick found gone). Only there does the ending banner guess
    at the cause; an ending the record names needs no guess. False for any state but `exited` and `closed`."""
    state = s.get("state")
    if state == "closed":
        words = closer_words(s, names)
    elif state == "exited":
        words = exit_words(s, names, now)
    else:
        return False
    words = words.removesuffix(" · after wrap-up")
    return words in ("exited", "killed", "closed") or words.startswith("pane gone")


def restart_words(entry: Mapping[str, Any]) -> str:
    """One `restarts` entry as `ao status -v` says it (design §4.7, §4.10 *A lapsed cache is started
    again, not rung*, TD-467): *cache lapsed · idle 5h · 191k* for the doorbell's restart — the hours
    idle and the context's tokens the entry carries — and the `why` as written for the rest, *· failed*
    where its close or replay did not take. Never raises: a malformed field is left out."""
    why = str(entry.get("why") or "") or "restarted"
    words = why
    if why == "cache":
        words = "cache lapsed"
        if isinstance(idle := entry.get("idle"), int | float) and not isinstance(idle, bool) and math.isfinite(idle):
            words += f" · idle {round(idle)}h"
        if isinstance(tokens := entry.get("context"), int) and not isinstance(tokens, bool):
            words += f" · {tokens_short(tokens)}"
    return words + (" · failed" if entry.get("error") else "")


# why a close can read bare *closed* (§4.5 row 5 (b), design-history §4.4 2026-10-02): the hover says so,
# so a missing closer is not read as a bug
NO_CLOSER = (
    "who closed it is not recorded: a close made before shiftlead kept it, on a node older than the field, "
    "or a person's Close made at the node itself, which the home's copy never sees"
)


def declaration(s: Mapping[str, Any]) -> tuple[str, str] | None:
    """A record's declaration (§4.9a) as `(words, why)` — *out of work* or *restart wanted*, and the
    reason as written — or None. What follows an ending on a closed or exited record, since the
    declaration is what explains the close (§4.5 row 5 (b))."""
    for key, words in (("out_of_work", "out of work"), ("restart_wanted", "restart wanted")):
        got = s.get(key)
        if isinstance(got, dict) and got.get("at"):
            return words, str(got.get("why") or "").strip()
    return None


def waiting_words(questions: Any) -> str:
    """*waiting on you: TD-222 until 09:57* (design §4.5a **waiting** mark, §4.9a *Waiting is read,
    never declared*, TD-274): the sooner bound's question — `work.waiting_of`'s order — in this
    host's clock, the day too once it is not today, *and n more* for the rest; an `ask` has no bound
    and says none. "" for no questions, so a caller tests the words. The card, Focus and `ao status
    -v` all say it with this."""
    qs = [q for q in questions if isinstance(q, Mapping) and q.get("ref")] if isinstance(questions, list) else []
    if not qs:
        return ""
    until = ""
    if bound := instant(qs[0].get("bound")):
        at = bound.astimezone()
        day = "" if at.date() == datetime.now().astimezone().date() else at.strftime("%a ")
        until = f" until {day}{at:%H:%M}"
    more = f" and {len(qs) - 1} more" if len(qs) > 1 else ""
    return f"waiting on you: {qs[0]['ref']}{until}{more}"
