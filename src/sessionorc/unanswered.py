"""Why a question taken up from a session was not answered (design §4.9b *Why it did not answer*, TD-1423,
built by TD-1430).

When a session takes its own open question to another session up to the person (`ao msg person --thread
<id>`), the home reads the addressee's record as it stands and writes `unanswered` on the new question's
every copy. `read` makes that stamp from what the send already knows; `words` is the one place its fixed
sentence is written, which the CLI and the UI both call — never two copies.

The stamp carries the design's fields — `{by, state, at, since?, ended?, held?, lapsed?, gate?, cap?,
modal?, resets?, kind?, start_at?, waiting?, taken_by?}` — and four the words need when read later from the
stamp alone: `name` (the record's name, the words' `<name>`), `seat` (a seat's ceiling reads *Resume*, a
non-seat's *Restart*), `tail` (the *when it is read* sentence a session's send to it would have printed
at the read, on `working` and `idle`) and `taken_name` (on `taken_over`, the name of the session that
took it over, when `taken_by` is one)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from sessionorc.instants import instant
from sessionorc.mail import _NOT_LIVE, taken_over, unserved_is
from sessionorc.models import Session

# design §4.9b's states, in the order the first that holds is chosen
STATES = (
    "gone",
    "suspended",
    "held",
    "fills_exhausted",
    "restart_ceiling",
    "unreachable",
    "scheduled",
    "taken_over",
    "gated",
    "limited",
    "not_filled",
    "ended",
    "needs_you",
    "working",
    "idle",
)
_CEILINGS = ("gone", "suspended", "fills_exhausted", "restart_ceiling")


def _end(r: Session) -> str | None:
    """An `exited` or `closed` record's end: its `ended.at`, else its `closed_at`, else its `since` (a Stop
    or a Forget that no SessionEnd reported)."""
    ended = r.ended.get("at") if isinstance(r.ended, dict) else None
    return str(ended or r.closed_at or r.since or "") or None


def _later(a: str | None, b: str | None) -> bool:
    """Whether instant `a` is strictly later than `b` (an unreadable one: no)."""
    ta, tb = instant(a), instant(b)
    return ta is not None and tb is not None and ta > tb


def read(
    r: Session | None,
    by: str,
    *,
    question_at: str,
    at: str,
    unreachable: bool = False,
    over: Mapping[str, Any] | None = None,
    modal: bool = False,
    waiting: int = 0,
    tail: str = "",
    agent: bool = True,
    names: Mapping[str, str] | None = None,
    records: Mapping[str, Session] | None = None,
) -> dict[str, Any]:
    """The stamp, the first state that holds (§4.9b). `r` is the walk's last record (None: `gone`), `by` its
    address; `question_at` the taken question's `at`; `over` the profile's usage-gate row (`_profile_over`)
    or None; `modal` whether a `limited` record's cap is a dialog; `waiting` its questions waiting, the taken
    one left out; `tail` the `read_when` sentence a session's send to it would print now; `agent` whether the
    record runs an agent (a shell is never `taken_over`); `names` the home's records' names by id, for the
    session a `taken_over` stamp names; `records` the one graph, which `taken_over` reads so a record on a host
    that carries no person is never the person's (§4.4a, TD-3015)."""
    out: dict[str, Any] = {"by": by, "at": at}
    if r is None:
        return {**out, "state": "gone"}
    out["name"] = r.name or by
    if r.seat:
        out["seat"] = True
    gate = None
    if over is not None:
        gate = {"profile": r.profile, **({"resets": over["resets"]} if over.get("resets") else {})}
    if kept := _kept_from_running(r, gate):
        return {**out, **kept}
    if unreachable or r.state == "unreachable":
        out["state"] = "unreachable"
    elif r.state == "scheduled":
        out.update(state="scheduled", start_at=r.start_at)
    elif taken_over(r, agent, records=records):
        out.update(_taken(r, names))
    elif gate is not None and (r.state not in _NOT_LIVE or r.seat):
        out.update(state="gated", gate=gate, resets=gate.get("resets") or None)
    else:
        out.update(_pane_state(r, question_at, modal=modal, waiting=waiting, tail=tail))
    lapsed = r.fill_lapsed.get("at") if isinstance(r.fill_lapsed, dict) else None
    if lapsed and _later(lapsed, question_at):
        out["lapsed"] = lapsed
    return {k: v for k, v in out.items() if v is not None}


def _pane_state(r: Session, question_at: str, *, modal: bool, waiting: int, tail: str) -> dict[str, Any]:
    """The fields of what the record's own pane says: capped, ended, waiting on a prompt, or live."""
    if r.state == "limited":
        return _limited(r, modal)
    if r.state in _NOT_LIVE:
        return _ended(r, question_at)
    if r.state == "needs-you":
        return {"state": "needs_you", "kind": r.pending.kind if r.pending is not None else ""}
    state = "idle" if r.state == "idle" else "working"
    return {"state": state, "waiting": waiting, **({"tail": tail} if tail else {})}


def _kept_from_running(r: Session, gate: dict[str, Any] | None) -> dict[str, Any] | None:
    """The fields of a record something keeps from running — suspended, held by its team's stop, at a ceiling —
    whatever its pane's state; None where nothing does."""
    if r.suspended:
        return {"state": "suspended", "since": r.suspended.get("at")}
    if r.seat and isinstance(r.stop_held, Mapping):
        # held by its team's stop (§6 rule 3 *A stopped team's seats are held*, TD-1564): the hold before the ceiling
        mark = r.stop_held
        held = {"state": "held", "since": mark.get("at"), "team": mark.get("team") or r.team}
        if mark.get("by") == "unserved":  # held while its repo reads unserved (§4.9d, TD-2936): its repo and lack
            held |= {"repo": mark.get("repo") or None, "lack": list(mark.get("lack") or []) or None}
        return {k: v for k, v in {**held, "stopped_by": mark.get("by")}.items() if v is not None}
    ceiling = r.restart_ceiling if isinstance(r.restart_ceiling, dict) else None
    if ceiling is None:
        return None
    fill = ceiling.get("why") == "fill"
    got: dict[str, Any] = {"state": "fills_exhausted" if fill else "restart_ceiling", "since": ceiling.get("at")}
    if fill and ceiling.get("held"):
        got["held"] = True
    if gate is not None:
        got["gate"] = gate
    return got


def _taken(r: Session, names: Mapping[str, str] | None) -> dict[str, Any]:
    """A taken-over member's fields: since when and by whom."""
    # held: a member taken over, its mail not waking it (§4.5 *A taken-over member*, TD-1444)
    got: dict[str, Any] = {"state": "taken_over", "since": r.mode_at, "taken_by": r.mode_by}
    if r.mode_by and r.mode_by != "person":
        got["taken_name"] = (names or {}).get(r.mode_by) or None
    return got


def _limited(r: Session, modal: bool) -> dict[str, Any]:
    """A capped record's fields: the cap's words, and whether it is a dialog."""
    got: dict[str, Any] = {"state": "limited"}
    cap = r.pending.text if r.pending is not None else ""
    if cap:
        got["cap"] = cap
    if modal:
        got["modal"] = True
    return got


def _ended(r: Session, question_at: str) -> dict[str, Any]:
    """An ended record's fields: a seat never filled for the question, else when it ended and, where it held the
    question, from when."""
    end = _end(r)
    if r.seat and not _later(r.created, question_at) and not _later(end, question_at):
        return {"state": "not_filled"}
    if _later(end, question_at):
        since = r.created if _later(r.created, question_at) else question_at
        return {"state": "ended", "since": since, "ended": end}
    return {"state": "ended", "ended": end}


# what each state's sentence names, without which `words` says the plain line
_NEEDS = {
    "suspended": ("since",),
    "held": ("since", "team", "stopped_by"),
    "fills_exhausted": ("since",),
    "restart_ceiling": ("since",),
    "scheduled": ("start_at",),
    "gated": ("gate",),
    "ended": ("ended",),
}


def clock(value: Any, now: datetime | None = None) -> str:
    """A stamp's time as the Inbox draws times: local `HH:MM`, its weekday first when not today; the value
    as given when it is no time."""
    t = instant(value)
    if t is None:
        return str(value or "")
    t = t.astimezone()
    today = (now or datetime.now(UTC)).astimezone().date()
    return f"{'' if t.date() == today else t.strftime('%a ')}{t:%H:%M}"


def _until(gate: Mapping[str, Any], now: datetime | None) -> str:
    resets = gate.get("resets")
    return f"until {clock(resets, now)}" if resets else "until its usage reading resets"


def words(stamp: Mapping[str, Any], now: datetime | None = None) -> str:
    """The home's fixed words for a stamp (design §4.9b *Why it did not answer*): one sentence per state,
    the same for every asker, its times local."""
    s = str(stamp.get("state"))
    name = str(stamp.get("name") or stamp.get("by") or "")
    plain = f"{name} did not answer."
    if s == "held" and stamp.get("stopped_by") == "unserved":
        # nothing stopped the team: its repo reads unserved (§4.9d, TD-2936): `team` is not needed,
        # so a repo's seat is not cut to the plain line
        return _unserved_words(stamp, name) or plain
    # a stamp missing what its state's sentence names reads as the plain line, never a half sentence
    if any(not stamp.get(k) for k in _NEEDS.get(s, ())) or s not in STATES:
        return plain
    if whole := _WHOLE.get(s):
        return whole(stamp, name, now)
    text = _CLAUSES[s](stamp, name, now)
    if text is None:
        return plain
    if stamp.get("lapsed"):
        text += f" — it was at its fill ceiling until {clock(stamp.get('lapsed'), now)}"
    return text + "."


def _unserved_words(stamp: Mapping[str, Any], name: str) -> str | None:
    repo, lack = stamp.get("repo"), stamp.get("lack")
    if not stamp.get("since") or not repo or not lack:
        return None
    return f"{name} waits until {repo} is served: {unserved_is(repo, lack)} — `ao repo {repo}` says the cure."


def _gate_of(stamp: Mapping[str, Any]) -> Mapping[str, Any] | None:
    gate = stamp.get("gate")
    return gate if isinstance(gate, Mapping) else None


def _gone_words(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    return f"{name} is no longer a session; nobody holds this question."


def _suspended_words(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    since = clock(stamp.get("since"), now)
    return f"{name} is suspended since {since} — your own resume of that conversation, or Forget, ends it."


def _held_words(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    # *stopped*, never *wound down*: the stamp keeps who ended the team, not its later reading (§4.9b, TD-1564)
    who = "by you" if stamp.get("stopped_by") == "person" else "at its stop time"
    return f"{name} waits for its team's Start: {stamp.get('team')} was stopped ({who})."


def _fills_words(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    since = clock(stamp.get("since"), now)
    if stamp.get("held"):
        text = (
            f"{name} was not filled: fills exhausted since {since}, tripped twice running — "
            "Restart on its fills-exhausted row brings it back"
        )
    else:
        text = (
            f"{name} was not filled: fills exhausted since {since} — it fills again after the hour, "
            "or Restart on its fills-exhausted row now"
        )
    if (gate := _gate_of(stamp)) is not None:
        text += f" — its profile {gate.get('profile')} is paused {_until(gate, now)}, and the fill waits for it"
    return text + "."


def _ceiling_words(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    seat = bool(stamp.get("seat"))
    press = "Resume on its restart row brings it back" if seat else "Restart on its restart row brings it back"
    text = f"{name} stopped at the restart ceiling at {clock(stamp.get('since'), now)} — {press}"
    if not seat:
        text += " into its team's run"
        if (gate := _gate_of(stamp)) is not None:
            paused = f"its profile {gate.get('profile')} is paused {_until(gate, now)}"
            text += f" — {paused}, and Restart refuses until then"
    return text + "."


def _unreachable_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    return f"{name}'s host is not answering; the question is delivered when it is back"


def _scheduled_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    return f"{name} starts at {clock(stamp.get('start_at'), now)}"


def _taken_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    by = stamp.get("taken_by")
    if not stamp.get("since"):
        held = "held interactive"
    elif not by:  # a start's stamp names nobody
        held = f"held interactive since {clock(stamp.get('since'), now)}, from its start"
    else:
        who = "you" if by == "person" else str(stamp.get("taken_name") or by)
        held = f"held interactive since {clock(stamp.get('since'), now)} by {who}"
    return f"{name} is {held} — its mail does not wake it; Hand back on its Focus or its held row returns it"


def _gated_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str | None:
    gate = _gate_of(stamp)
    if gate is None or not gate.get("profile"):
        return None
    return f"{name}'s profile {gate['profile']} is paused by the usage gate {_until(gate, now)}"


def _limited_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    cap = f": {stamp['cap']}" if stamp.get("cap") else ""
    after = "answered on its pane" if stamp.get("modal") else "it is rung after"
    return f"{name} is at its usage cap{cap} — {after}"


def _not_filled_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    return f"{name} was never filled for this question"


def _ended_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    ended = clock(stamp.get("ended"), now)
    if stamp.get("since"):
        return f"{name} held the question from {clock(stamp.get('since'), now)} and ended at {ended} without answering"
    return f"{name} ended at {ended}, before the question was sent"


def _needs_you_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str:
    what = {"permission": "a permission", "question": "its own question"}.get(str(stamp.get("kind")), "you")
    return f"{name} is waiting on {what} in its pane — its row under Needs you answers it"


def _live_clause(stamp: Mapping[str, Any], name: str, now: datetime | None) -> str | None:
    try:
        n = int(stamp.get("waiting") or 0)
    except (TypeError, ValueError):
        return None
    text = f"{name} is {stamp.get('state')} and has not answered, {n} question{'' if n == 1 else 's'} waiting"
    if stamp.get("tail"):
        text += f" — {stamp['tail']}"
    return text


_Words = Callable[[Mapping[str, Any], str, datetime | None], str]
# the states whose sentence is whole as it stands
_WHOLE: dict[str, _Words] = {
    "gone": _gone_words,
    "suspended": _suspended_words,
    "held": _held_words,
    "fills_exhausted": _fills_words,
    "restart_ceiling": _ceiling_words,
}
# the rest, whose clause a lapsed fill's words may follow; None is the plain line
_CLAUSES: dict[str, Callable[[Mapping[str, Any], str, datetime | None], str | None]] = {
    "unreachable": _unreachable_clause,
    "scheduled": _scheduled_clause,
    "taken_over": _taken_clause,
    "gated": _gated_clause,
    "limited": _limited_clause,
    "not_filled": _not_filled_clause,
    "ended": _ended_clause,
    "needs_you": _needs_you_clause,
    "working": _live_clause,
    "idle": _live_clause,
}
