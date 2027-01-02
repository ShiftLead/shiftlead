"""The team-first Org (design §4.5 screen 1 *The Sessions page, team-first*): a team's summary, its repo facet,
the TDs in motion, the answer blocks, the doing rows, the rollup and the compact line. Moved out of
`shiftlead.ui.app` unchanged (TD-196) and re-exported from it, so a route, a template or a test reads
each name from the app as before.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from sessionorc import entryid, ledger, teamstore, work, workorders
from sessionorc.instants import instant
from sessionorc.models import entry_open, open_prompts, pr_marks, stop_note
from sessionorc.reading import resolved
from sessionorc.reports import branch_ref
from shiftlead import flowdefs, teamrun

from . import uiconf
from .cards import (
    DEAD,
    FLOW_ACTS,
    FLOW_STAGES,
    FLOW_WHATS,
    NO_TEAM,
    card_order,
    prompt_line,
    subagent_held,
    terminal_only,
)
from .common import _age, _short_age, templates
from .inbox import NEEDS_YOU_ROWS, PERSON_ASK_KINDS, state_kind
from .readingkeep import made_of

# -- the team-first Org (design §4.5 screen 1 *The Sessions page, team-first*, TD-176 slice 3) ---------------

# The events stream's groups (§4.5a *team groups*, TD-572; §4.5 *What an open page is sent*, TD-4810): a
# delta that changes one of the `SHAPE_KEYS` on its record — or names a record the stream has not seen — carries
# the groups with it, since it can move a card or change a count. Everything else marks them, and they are made
# once per mark within a time counted from the last making, the nearer mark winning: `HEADS_EVERY` seconds
# for a reading that moved and a full stream's joining, `HEADS_DELTA_EVERY` for any other delta and a `repos`
# or `doing` event. With nothing marked they are made every `HEADS_IDLE_EVERY`. A making that matches the
# last one sent is not sent.
HEADS_EVERY = 1.0
HEADS_DELTA_EVERY = 5.0
HEADS_IDLE_EVERY = 60.0
SHAPE_KEYS = ("state", "team", "controllers", "name", "seat", "unattended")
# what a light stream (the Focus and Inbox pages) also hears of another record: the fields their re-reads
# draw — Focus's members' lanes and reports, the Inbox's unseen and open-work rows, a claim. `seen_at`, so a
# look that clears the unseen mark on a working record re-reads (§4.2 *Unseen*, TD-1228); its `turn_at`
# moves only with `state`, which `SHAPE_KEYS` carries
LIGHT_KEYS = (
    "lane",
    "report",
    "progress",
    "seen_at",
    "idle_open",
    "out_of_work",
    # the held row's reading (§4.5a *Inbox row: held · mail waiting*, TD-1440): a read or a flip recounts at once
    "unread_unrung",
    "oldest_unread_at",
    "held_mail_at",
)
WINDOWS = ("day", "week", "month")
LEDGER_VIEWS = ("open", *WINDOWS)  # the Technical debt selector: the open entries, or a window
PRIORITY_BARS = (("high", "High"), ("medium", "Medium"), ("low", "Low"))


class _KindBars:
    """`ledger.KIND_LABELS` as the legend and the rollup draw it: after the cut-over without *no lane*, which nothing is
    marked then (§4.4 *An entry no lane takes is marked*, §4.9e, TD-2604), and before it without *under way*, which
    nothing is marked before then (*Work already begun is counted apart*). Read on each draw, so the marker's write is
    drawn at the next render; the constant stays whole for its importers."""

    def __iter__(self):
        out = ledger.NO_LANE_KIND if teamstore.first_shape_off() else ledger.UNDER_WAY_KIND
        return iter([b for b in ledger.KIND_LABELS if b[0] != out])


templates.env.globals["kind_bars"] = _KindBars()  # the legend under the bar names them in its order


def _https(remote: str) -> str:
    """A git remote as the web page it names — `git@github.com:o/r.git` and
    `https://github.com/o/r.git` both `https://github.com/o/r` — or "" for anything else."""
    m = re.match(r"^(?:git@([^:]+):|https?://(?:[^@/]+@)?([^/]+)/)(.+?)(?:\.git)?/?$", remote.strip())
    return f"https://{m.group(1) or m.group(2)}/{m.group(3)}" if m else ""


def team_repo(members: Collection[dict[str, Any]], repos: Mapping[str, Any]) -> dict[str, Any] | None:
    """The repo a team services, as the home read it (§4.4 *Repo facts*): the registered checkout
    most of its members work in (`repo` on the record, a worktree's main checkout), or None when no
    member's repo is registered here — the facet then reads *no repo here*."""
    by_root = {str(resolved(root)): r for root, r in (repos or {}).items() if isinstance(r, dict)}
    tally: dict[str, int] = {}
    for m in members:
        if m.get("repo"):
            key = str(resolved(m["repo"]))
            if key in by_root:
                tally[key] = tally.get(key, 0) + 1
    if not tally:
        return None
    return by_root[max(sorted(tally), key=lambda k: tally[k])]


def repo_named(name: str, repos: Mapping[str, Any]) -> dict[str, Any] | None:
    """The home's reading of the registered checkout named `name` (§4.4 *Repo facts*), or None."""
    return next((r for r in (repos or {}).values() if isinstance(r, dict) and r.get("name") == name), None)


def _bars(counts: Mapping[str, Any], labels: tuple[tuple[str, str], ...]) -> list[dict[str, Any]]:
    """A stacked bar's segments, zeros left out: `{key, label, n, pct}` with the widths summing to 100."""
    total = sum(int(counts.get(k) or 0) for k, _ in labels)
    return [
        {"key": k, "label": label, "n": int(counts.get(k) or 0), "pct": round(100 * int(counts.get(k) or 0) / total, 1)}
        for k, label in labels
        if total and int(counts.get(k) or 0)
    ]


COMPLETED_HOVER = 10  # the *closed* block's hover lists this many entries, then *… and n more* (TD-604)


def completed_in(r: Mapping[str, Any], window: str, now: datetime) -> list[dict[str, Any]]:
    """The repo reading's `completed` (§4.4 *What closed, and by which PR*, TD-604) closed within
    `window` of `now` — *day*, *week* or *month*, the windows the ledger's counts use — newest first,
    as the reading keeps them: the Repo page's **Recently completed** and the facet's *closed* block."""
    since = now - ledger.WINDOWS[window]
    completed = r.get("completed") or ()
    stamped = made_of("completed", str(r.get("name") or ""), completed, lambda: _stamped(completed))
    return [c for at, c in stamped if at > since]


def _stamped(completed: Collection[Any]) -> list[tuple[datetime, dict[str, Any]]]:
    """Each `completed` row that names when it closed, with that instant read once (TD-4959)."""
    return [(at, c) for c in completed if isinstance(c, dict) and (at := instant(c.get("closed"))) is not None]


def _ledger_parts(led: Mapping[str, Any]) -> dict[str, Any]:
    """The Repo facet's parts made from the reading's `ledger` alone, whatever the clock or the team: the two bars,
    each kind segment's hover and the windows' blocks (§4.5a *team card: Repo facet*)."""
    return {
        "priority": _bars(led.get("by_priority") or {}, PRIORITY_BARS),
        # a work order, a decided board line among them, is in no kind's count (§4.4, TD-3487)
        "kind": _bars(led.get("by_kind") or {}, ledger.KIND_LABELS),
        # each segment's own hover where the lanes line gives none: *no lane*'s, the marks with their whys
        "kind_titles": {
            **held_titles(led),
            "no-lane": no_lane_title(led),
            ledger.UNDER_WAY_KIND: under_way_title(led),
        },
        "windows": {w: _blocks((led.get("windows") or {}).get(w)) for w in WINDOWS} if led.get("windows") else None,
    }


def completed_title(rows: list[dict[str, Any]]) -> str:
    """The *closed* block's hover (§4.5a *team card: Repo facet*, TD-604): the ids and titles it
    counts, newest first, ten at most and *… and n more*."""
    lines = [f"{c.get('id')} {c.get('title') or ''}".rstrip() for c in rows[:COMPLETED_HOVER]]
    if len(rows) > COMPLETED_HOVER:
        lines.append(f"… and {len(rows) - COMPLETED_HOVER} more")
    return "\n".join(lines)


def _blocks(win: Mapping[str, Any] | None) -> dict[str, Any]:
    """Two sized blocks, *opened* and *closed* in a window: the counts and each one's share."""
    o, c = int((win or {}).get("opened") or 0), int((win or {}).get("closed") or 0)
    return {"opened": o, "closed": c, "opct": round(100 * o / (o + c), 1) if o + c else 50.0}


def lanes_line(
    team: str,
    lanes: Mapping[str, Any] | None,
    by_kind: Mapping[str, Any],
    entries: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """The **lanes line** (§4.5a *team card: Repo facet*, §4.4 *In a team's lanes*, TD-361), from
    `ledger.in_lanes`' reading: what the team's lanes take, the rest of the pickable by owner, each
    member out of work with unheld work in its lane, and the hovers of the three segments a lane
    takes; `text`, the line as words, which the team card carries as the *i* beside *Technical debt*
    (TD-418) where the Repo page draws it whole; `members`, each record's own count by id
    (`lane_count`). What a lane would take but for its wait (TD-716) is counted after the kinds as
    *· 4 waiting*, its hover each id and what it waits for (`entries`, the reading's entries by id), and
    a member out of work whose lane only waits reads *out of work, its lane waiting*. None for a team
    none of whose records carries a lane: the bars stand alone."""
    if not lanes or not team:
        return None
    rest = list(lanes.get("rest") or [])
    owners = ", ".join(f"{o['owner']} {o['n']}" for o in rest)
    n_pick, n_design = len(lanes.get("pickable") or []), len(lanes.get("design") or [])
    n_live = len(lanes.get("live_check") or [])
    pick = f"{int(by_kind.get('pickable') or 0)} pickable · {n_pick} in {team}'s lanes" + (
        f" · {owners}" if owners else ""
    )
    design = f"{int(by_kind.get('design') or 0)} design · {n_design} in {team}'s lanes"
    live = f"{int(by_kind.get('live-check') or 0)} live check · {n_live} in {team}'s lanes"
    # the line as words: the team card's *i* carries it as its tooltip, for want of room (TD-418); a
    # live check is named once a lane takes one, its build live
    text = (
        f"in {team}'s lanes: {n_pick} pickable, {n_design} design"
        + (f", {n_live} live check" if n_live else "")
        + (f" · the other {sum(int(o['n']) for o in rest)} pickable: {owners}" if rest else "")
    )
    text += "".join(
        f" · {m['name']} out of work with {len(m['ids'])} in its lane" for m in lanes.get("out_of_work") or []
    )
    # what waits (§4.4 *Counted apart*, TD-716): apart from the kinds, and never *out of work with n*
    by_id = entries or {}
    waits = [i for ids in (lanes.get("waiting") or {}).values() for i in ids]
    idle_waiting = list(lanes.get("out_of_work_waiting") or [])
    if waits:
        text += f" · {len(waits)} waiting"
    text += "".join(f" · {m['name']} out of work, its lane waiting" for m in idle_waiting)
    # what no lane takes (§4.5a *team card: Repo facet*, TD-1573, built by TD-1687): the ids the entries' marks name
    unlaned = no_lane_ids(by_id)
    if unlaned:
        text += f" · {len(unlaned)} no lane: {', '.join(unlaned)}"
    return {
        "team": team,
        "pickable": n_pick,
        "design": n_design,
        "live_check": n_live,
        "rest": rest,
        "other": sum(int(o["n"]) for o in rest),
        "out_of_work": [
            {**m, "title": f"{', '.join(m['ids'])} — in its lane, held by nobody"}
            for m in lanes.get("out_of_work") or []
        ],
        "waiting": len(waits),
        "waiting_title": "; ".join(f"{i} {teamrun.wait_words(by_id.get(i) or {}) or 'waits'}" for i in waits),
        "out_of_work_waiting": [
            {**m, "title": f"{', '.join(m['waiting'])} — its lane waits: {teamrun.waits_tally(m['waiting'], by_id)}"}
            for m in idle_waiting
        ],
        "titles": {"pickable": pick, "design": design, "live-check": live},
        "no_lane": unlaned,
        "text": text,
        # each record's own count (§4.5a *card: compact*, TD-428), by id: what its card draws in its pill,
        # and what its lane would take but for a wait (TD-716), drawn grey where it takes nothing else
        "members": {
            str(m["id"]): {
                "n": len(m["ids"]),
                "k": int(m.get("k") or 0),
                "w": len(m.get("waiting") or []),
                "waits": teamrun.waits_tally(m.get("waiting") or [], by_id),
            }
            for m in lanes.get("members") or []
        },
        # a count links to its list only when the Repo page draws that list (it draws no empty one)
        "listed": {k: int(by_kind.get(k) or 0) > 0 for k in ("pickable", "design", "live-check")},
    }


def no_lane_ids(entries: Mapping[str, Mapping[str, Any]] | None) -> list[str]:
    """The ids of the entries the home marks `no_lane` (§4.4 *An entry no lane takes is marked*, TD-1573), in
    the reading's order: what the lanes line's *· n no lane: <ids>* names."""
    return [str(i) for i, e in (entries or {}).items() if isinstance(e, Mapping) and e.get("no_lane")]


def held_titles(led: Mapping[str, Any]) -> dict[str, str]:
    """The hovers of the *for you* and *blocked* segments (§4.5a *team card: Repo facet*, TD-3487): each split by
    what holds its entries (`ledger.classify`), a part at 0 left out — *7 for you: 4 to answer, 1 yours to do, 2 yours
    to start*; *2 blocked: 1 on another entry, 1 on a date or an event*. A moved repo's step is *yours to do*, and its
    covered, put-off and answered entries each have a part (§4.4b). A marked entry is counted *no lane*, so neither
    says it; a segment with nothing keeps no hover."""
    tally: dict[str, int] = {}
    for e in led.get("entries") or ():
        if isinstance(e, dict) and not e.get("no_lane") and not e.get("work_order"):
            held = ledger.classify(e)["held"]
            if held == "decision" and e.get("moved") and ledger.item_kind(e) == "owner":
                held = "step"  # a moved repo's step is done, not answered (§4.4b)
            tally[held] = tally.get(held, 0) + 1
    out = {}
    for key, label, parts in (
        (
            "for-you",
            "for you",
            ((("decision",), "to answer"), (("step",), "yours to do"), (("person",), "yours to start")),
        ),
        (
            "blocked",
            "blocked",
            (
                (("blocked", "unread"), "on another entry"),
                (("covered",), "on another entry's question"),
                (("put-off",), "put off or being rewritten"),
                (("answered",), "answered, waiting for a session"),
                (("waiting",), "on a date or an event"),
                (("settling",), "settling"),
                (("team",), "need a team"),
            ),
        ),
    ):
        got = [(sum(tally.get(h, 0) for h in helds), words) for helds, words in parts]
        if total := sum(n for n, _ in got):
            out[key] = f"{total} {label}: " + ", ".join(f"{n} {words}" for n, words in got if n)
    return out


UNDER_WAY_SHOWN = 10  # the ids the *under way* segment's hover names (§4.5a *team card: Repo facet*)


def under_way_title(led: Mapping[str, Any]) -> str:
    """The *under way* segment's hover (§4.5a *team card: Repo facet*, TD-3530): each entry counted so with its
    `why`, in ledger order, ten at most — *3 under way: TD-312 at Review, a session on it · TD-320 #331 is a draft ·
    TD-344 claimed by fix-login*; '' with none."""
    got = [
        f"{e.get('id')} {c['why']}".rstrip()
        for e in led.get("entries") or ()
        if isinstance(e, dict) and not e.get("work_order") and not e.get("no_lane")
        if (c := ledger.classify(e))["counts"] == ledger.UNDER_WAY_KIND
    ]
    if not got:
        return ""
    more = f" · … and {len(got) - UNDER_WAY_SHOWN} more" if len(got) > UNDER_WAY_SHOWN else ""
    return f"{len(got)} under way: " + " · ".join(got[:UNDER_WAY_SHOWN]) + more


def no_lane_title(led: Mapping[str, Any]) -> str:
    """The *no lane* segment's hover (§4.5a *team card: Repo facet*, TD-1573, built by TD-1687): each id the
    reading marks with its `why`, in ledger order, one a line — from the reading's own `no_lane`, so a card
    with no lanes line still lists them."""
    return "\n".join(
        f"{x.get('id')} — {x.get('why') or ''}".rstrip(" —")
        for x in led.get("no_lane") or ()
        if isinstance(x, Mapping) and x.get("id")
    )


def lane_count(v: Mapping[str, Any], lanes: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """**The lane's count** in a compact card's pill (§4.5a *card: compact*, §4.4 *In a team's lanes*,
    TD-418, built by TD-428): from `lanes_line`'s `members`, how many entries the member's own lane
    takes that no live record holds, `n` or `n/k` where `k` > 1 live records of the team carry the same
    lane; purple (`design`) for a `design-first` lane, the pickable blue otherwise; soft, and **solid**
    while the record carries `out_of_work` and its pill reads *idle*. A lane that takes nothing but
    entries that wait (TD-716) draws *4 waiting* in grey in the count's place, never solid. None at 0,
    on a record with no lane, and on one that has ended."""
    got = ((lanes or {}).get("members") or {}).get(str(v.get("id") or ""))
    if not got or not v.get("lane") or v.get("state") in DEAD:
        return None
    if not got.get("n"):
        if not (w := int(got.get("w") or 0)):
            return None
        said = "entry in its lane waits" if w == 1 else "entries in its lane wait"
        return {
            "text": f"{w} waiting",
            "title": f"{w} {said}: {got.get('waits')}",
            "kind": "waiting",
            "solid": False,
        }
    n, k = int(got["n"]), int(got.get("k") or 0)
    shared = k > 1
    return {
        "text": f"{n}/{k}" if shared else str(n),
        "title": f"{n} {'entry' if n == 1 else 'entries'} in its lane"
        + (f", shared by {k} sessions" if shared else ""),
        "kind": "design" if "design-first" in (v.get("lane") or ()) else "pickable",
        "solid": bool(v.get("out_of_work")) and v.get("pill_word") == "idle",
    }


def repo_facet(
    r: Mapping[str, Any],
    now: datetime,
    waiting: dict[str, Any] | None = None,
    lanes: dict[str, Any] | None = None,
    fleet: Collection[dict[str, Any]] = (),
) -> dict[str, Any]:
    """The team card's **Repo** facet (§4.5a *team card: Repo facet*): the repo's name and page, the
    ledger's open entries as two bars and its windows as blocks, the PRs' windows as blocks, the
    oldest open PR's age, how many wait on review, and the readings' age. A reading that failed is
    `error`, drawn *could not look*; its last numbers, when there are any, stay beside it. `lanes`,
    `lanes_line`'s, is the team's line under the legend (TD-361). `red` is the open PRs that read red
    or conflicting, the *· n red* mark's, each with its age and whose it is among `fleet`'s records
    (`teamrun.red_prs`, TD-613), and `red_title` the mark's hover, one line each. `not_run` counts the
    open PRs whose CI never started, the *· n CI never ran* mark's, `not_run_title` its hover (TD-686)."""
    led, prs = r.get("ledger") or {}, r.get("prs") or {}
    entries = led.get("entries")
    open_ = prs.get("open")
    oldest_at = str(open_[0].get("created") or "") if open_ else ""
    oldest = _age(oldest_at, now)
    # a filing PR's row is no red PR, nor a gate sweep's lifts or sweep PR: the facet's count and its hover leave
    # them out (§4.4, TD-1811, TD-1854)
    red = [
        {**x, "age": _age(x["since"], now)}
        for x in teamrun.red_prs(r, fleet, now)
        # nor is a green one the person handed over, but a handed one that is red still counts (TD-3162)
        if x["word"] not in ("filing", "lifts", "sweep") and x.get("red_since")
    ]
    # CI that never started, counted apart from red (§4.4, TD-686): the person's, not a lane's
    not_run = [p for p in open_ or [] if isinstance(p, dict) and p.get("checks") == "not_run"]
    return {
        "name": str(r.get("name") or ""),
        "url": f"/repo/{r.get('name') or ''}",
        "web": _https(str(r.get("remote") or "")),
        "ledger": {
            "n": len(entries) if isinstance(entries, list) else None,
            "error": led.get("error") or "",
            "history_error": led.get("history_error") or "",
            **made_of("ledger", str(r.get("name") or ""), led, lambda: _ledger_parts(led)),
            "lanes": lanes,
            # the *closed* block's hover, per window: what Recently completed lists (§4.5a, TD-604)
            "closed_titles": {w: completed_title(completed_in(r, w, now)) for w in WINDOWS},
        },
        "prs": {
            "n": len(open_) if isinstance(open_, list) else None,
            "error": prs.get("error") or "",
            "windows": {w: _blocks((prs.get("windows") or {}).get(w)) for w in WINDOWS} if prs.get("windows") else None,
            "oldest": oldest,
            "oldest_at": oldest_at,
            "waiting": waiting,
            "red": red,
            "not_run": len(not_run),
            "not_run_title": "\n".join(
                f"#{p.get('number')} · {(p.get('not_run') or {}).get('reason') or ''}" for p in not_run
            ),
            "red_title": "\n".join(
                " · ".join(filter(None, [f"#{x['number']}", f"{x['word']} {x['age']}", x["whose"]])) for x in red
            ),
        },
        "read": _age(r.get("at"), now),
        "read_at": str(r.get("at") or ""),
    }


def pr_ref(ref: str) -> int | None:
    """The number of a red PR's reference, `pr:<n>` (§4.4 *A red PR nobody holds*, TD-613), else None."""
    n = ref.removeprefix(workorders.PR_PREFIX)
    return int(n) if n != ref and n.isascii() and n.isdigit() else None


def _pr_states(r: Mapping[str, Any] | None) -> dict[int, dict[str, Any]]:
    """Every PR the reading knows, by number: its state and page."""
    prs = (r or {}).get("prs") or {}
    out: dict[int, dict[str, Any]] = {}
    for p in [*(prs.get("recent") or []), *(prs.get("open") or [])]:
        if isinstance(p, dict) and isinstance(p.get("number"), int):
            out[p["number"]] = p
    return out


MOTION_PRIORITIES = ("high", "medium", "low")  # the letters a row in motion draws, in sort order


def _holders_width(members: Collection[Mapping[str, Any]]) -> int:
    """The characters a *TDs in motion* row's holders take: the names, *, * between them, and two for
    the person glyph on a person's own session."""
    return sum(len(str(m["name"])) + (2 if m.get("mine") else 0) for m in members) + 2 * (len(members) - 1)


def _reading_of(m: Mapping[str, Any], repos: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """The reading of the record's own repo (`repo` on the record, a worktree's main checkout), or None."""
    if not m.get("repo"):
        return None
    want = str(resolved(m["repo"]))
    return next(
        (r for root, r in (repos or {}).items() if isinstance(r, dict) and str(resolved(root)) == want),
        None,
    )


GREY_YOU = "you"  # the chip of a claim the person has (§4.9c *A claim's chip is its stage*), grey, sorted last
NO_ROLE = "session"  # the chip of a holder with no role (§4.9c *A claim's chip is its stage*)


def _stage_named(m: Mapping[str, Any] | None, stages: Any, whats: Mapping[str, Collection[str]]) -> bool:
    """Whether a member's stage name is read (§4.9c *What this replaces*, the first shape's "Stage names are read"): its
    team's flow read and usable,
    and no pending Apply moving it — a `relaunch` with a `lane ` line, a `rename` — and not one the flow sits
    out (`sit_out`, `left`)."""
    if stages is None or m is None:
        return False
    if m.get("sit_out") or work.sat_out(m):
        return False
    act = FLOW_ACTS.get(str(m.get("id") or ""))
    if act in ("rename", "removed", "sit_out", "left"):
        return False
    return not (act == "relaunch" and any(str(w).startswith("lane ") for w in whats.get(str(m.get("id") or "")) or ()))


def _chip_of_role(role: str, stages: Any, review: bool, named: bool, colors: Mapping[str, str]) -> tuple[str, str]:
    """(word, palette name) for a role: the stage of its kind whose `role` it is where its name is read, else
    the role's own word in grey (§4.9c *A claim's chip is its stage*)."""
    if named:
        for st in stages or ():
            if st.review == review and st.role == role:
                return st.name, colors.get(st.name, "")
    return (role or NO_ROLE), ""


def stage_kind(st: Any) -> str:
    """A stage's kind for its chip's hue and shape (§4.5 screen 16 *A kind*, §4.9c *A claim's chip is its stage*,
    TD-2899): *review* for a review stage, *design* for a worker stage whose lane takes design-first entries (or one
    named for it), else *build*."""
    if st.review:
        return "review"
    if any(str(w).startswith("design") for w in st.lane) or st.name == "design":
        return "design"
    return "build"


def motion_rows(  # noqa: C901 — TD-3721
    members: Collection[dict[str, Any]],
    r: Mapping[str, Any] | None,
    repos: Mapping[str, Any] | None = None,
    stages: Any = None,
    fleet: Collection[Mapping[str, Any]] | None = None,
    whats: Mapping[str, Collection[str]] | None = None,
) -> list[dict[str, Any]]:
    """**TDs in motion** (§4.5a *team card: TDs in motion*): one row per reference and **stage chip** a
    member holds as a `claimed` progress entry, the chip derived here, never declared (§4.9c *A claim's chip
    is its stage*, TD-704), by the first rule that applies: (1) a PR no longer open reads its holder's stage,
    marked *merged* / *closed*; (2) **you**, grey, while the person has the PR — a `person` entry of the PR's
    `pr_orders.reads` in the reading of the claim's own record's repo that is `open`, or `answered` without
    `again` while no other addressee's entry is newer — or the work, an open ask or steer of the holder's to
    the person about the reference or `#<pr>` (`waits_on`); (3) the review stage of a seat whose entry is
    `open`, the later in the flow's order where two are; (4) the holder's own worker stage by its role, never
    the entry's `Kind:`; (5) the role's word in grey (*session* with none). `stages` is the team's flow's
    (`repo_board.team_stages`), None where it is not read; a member whose difference (`FLOW_ACTS`, and
    `whats`, its lines) would move it to another stage reads its role. The PR is the claim's `pr`, the tick's
    `review_pr`, or an open PR whose head branch names the reference. A reference whose holders read
    different chips is a row per chip; holders of one chip share a row. Each row carries `stage`, `kind` (its stage's,
    `stage_kind`; '' for grey), `color`
    (a palette name, '' for grey) and the entry's `priority` (*high*, *medium*, *low* or ''). Rows in the
    flow's stage order, grey after by word, *you* last, then priority with High first, then by reference."""
    # a claimed work order (`board:<key>`, TD-384) is drawn as any reference, its title the line's head;
    # a claimed red PR (`pr:<n>`, TD-613) is held, so out of the orders: its title is the open PR's
    led_entries = ((r or {}).get("ledger") or {}).get("entries") or []
    entries = {
        e["id"]: e for e in [*led_entries, *teamrun.work_orders(r), *teamrun.pr_orders(r)] if isinstance(e, dict)
    }
    prs, web = _pr_states(r), _https(str((r or {}).get("remote") or ""))
    whats = whats if whats is not None else FLOW_WHATS
    colors = flowdefs.stage_colors(stages) if stages else {}
    by_id = {str(x.get("id")): x for x in [*(fleet or ()), *members] if isinstance(x, Mapping) and x.get("id")}

    # open PRs only: a merged slice's branch must not read as the next slice's PR
    def branches(rd: Mapping[str, Any] | None) -> dict[str, int]:
        got: dict[str, int] = {}
        for p in ((rd or {}).get("prs") or {}).get("open") or []:
            names, held = entryid.prefixes_of((rd or {}).get("name")), entryid.held_of((rd or {}).get("name"))
            if (
                isinstance(p, dict)
                and isinstance(p.get("number"), int)
                and (ref := branch_ref(p.get("branch"), names, held))
            ):
                got.setdefault(ref, p["number"])  # oldest first, as the reading keeps them
        return got

    def seat_chip(to: str) -> tuple[str, str, int]:
        """A reader seat's chip and its place in the flow's order (one with no stage before every stage)."""
        rec = by_id.get(to) or by_id.get(to.split("@", 1)[0])
        role = str((rec or {}).get("role") or "")
        word, color = _chip_of_role(role, stages, True, _stage_named(rec, stages, whats), colors)
        if not color:
            return (role or "reader"), "", -1
        return word, color, next(i for i, st in enumerate(stages) if st.name == word)

    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for m in members:
        named = _stage_named(m, stages, whats)
        # the claim's PR, its state and its reads are its own record's repo's (§4.9c *A claim's chip is its stage*), the
        # team's where unread
        mr = _reading_of(m, repos) or r
        reads = ((mr or {}).get("pr_orders") or {}).get("reads") or {}
        m_prs, by_branch = (prs, branches(r)) if mr is r else (_pr_states(mr), branches(mr))
        m_web = web if mr is r else _https(str((mr or {}).get("remote") or ""))
        waits_on = {str(w) for w in m.get("waits_on") or ()}
        for p in m.get("progress") or []:
            if not isinstance(p, dict) or p.get("status") != "claimed" or not p.get("ref"):
                continue
            ref = str(p["ref"])
            pr = p.get("pr") or p.get("review_pr")
            pr = pr if isinstance(pr, int) else by_branch.get(ref)
            known = m_prs.get(pr) if pr else None
            state = str((known or {}).get("state") or "")
            closed = state in ("merged", "closed")
            own = _chip_of_role(str(m.get("role") or ""), stages, False, named, colors)
            chip = own
            if not closed:
                got = [x for x in reads.get(str(pr)) or [] if isinstance(x, Mapping)] if pr else []
                person = next((x for x in got if x.get("to") == "person"), None)
                later = person is not None and any(
                    x.get("to") != "person" and str(x.get("at") or "") > str(person.get("at") or "") for x in got
                )
                if (
                    person is not None
                    and (
                        person.get("state") == "open"
                        or (person.get("state") == "answered" and not person.get("again") and not later)
                    )
                ) or (ref in waits_on or (pr and f"#{pr}" in waits_on)):
                    chip = (GREY_YOU, "")
                else:
                    seats = [
                        seat_chip(str(x.get("to"))) for x in got if x.get("to") != "person" and x.get("state") == "open"
                    ]
                    if seats:
                        word, color, _ = max(seats, key=lambda c: c[2])
                        chip = (word, color)
            row = rows.setdefault(
                (ref, chip[0]), {"ref": ref, "stage": chip[0], "color": chip[1], "members": [], "pr": None}
            )
            row["members"].append({"id": m["id"], "name": m.get("name") or m["id"], "mine": not m.get("unattended")})
            if pr and not row["pr"]:
                row["pr"] = pr
                row["pr_state"] = state if closed else ""
                row["pr_url"] = str((known or {}).get("url") or (f"{m_web}/pull/{pr}" if m_web else ""))
    out = []
    for (ref, _), row in rows.items():
        e = entries.get(ref) or {}
        if not e and (n := pr_ref(ref)) is not None:
            e = {"title": (prs.get(n) or {}).get("title") or ""}
        row["title"] = str(e.get("title") or "")
        prio = str(e.get("priority") or "").lower()
        row["priority"] = prio if prio in MOTION_PRIORITIES else ""
        row.setdefault("pr_state", "")
        row.setdefault("pr_url", "")
        out.append(row)
    kinds = {st.name: stage_kind(st) for st in stages or ()}
    for row in out:  # a stage's chip is drawn in its kind's hue with its shape; grey (you, a role's word) has none
        row["kind"] = kinds.get(row["stage"], "") if row["color"] else ""
    rank = {p: i for i, p in enumerate(MOTION_PRIORITIES)}
    order = {st.name: i for i, st in enumerate(stages or ())}
    out.sort(
        key=lambda x: (
            (2, "") if x["stage"] == GREY_YOU else (0, order[x["stage"]]) if x["color"] else (1, x["stage"]),
            rank.get(x["priority"], len(rank)),
            x["ref"],
        )
    )
    return out


def motion_phases(motion: Collection[Mapping[str, Any]]) -> list[tuple[str, int]]:
    """The heading's counts of the chips, in the rows' order (*2 design · 2 build · 2 review · 1 hunter*)."""
    out: dict[str, int] = {}
    for x in motion:
        out[x["stage"]] = out.get(x["stage"], 0) + 1
    return list(out.items())


COMPLETED_ROWS = 8  # the completed face's rows per window, then *+n more* (§4.5a *team card: TDs in motion*)
COMPLETED_WORD = {"day": "today", "week": "this week", "month": "this month"}  # the window's word, in a heading


def team_named(members: Collection[Mapping[str, Any]]) -> tuple[set[str], set[int]]:
    """The references and PRs the team's records name as their own work (§4.5a *team card: TDs in motion*,
    **Completed**, TD-1189): a `progress` entry's `ref` and `pr` of any status — never its `review_pr`, which
    the tick clears when that PR merges — and each `restarts` entry's `done` (TD-249), so a member that
    ended or restarted still names what it closed."""
    refs: set[str] = set()
    prs: set[int] = set()
    for m in members:
        done = [d for x in m.get("restarts") or () if isinstance(x, dict) for d in x.get("done") or ()]
        for p in [*(m.get("progress") or ()), *done]:
            if not isinstance(p, dict):
                continue
            if p.get("ref"):
                refs.add(str(p["ref"]))
            if isinstance(p.get("pr"), int):
                prs.add(p["pr"])
    return refs, prs


def completed_faces(
    members: Collection[Mapping[str, Any]], r: Mapping[str, Any] | None, now: datetime
) -> dict[str, dict[str, Any]]:
    """**Completed** (§4.5a *team card: TDs in motion*, TD-1189): by *day*, *week* and *month*, the
    reading's closes (`completed_in`) that are the team's — the entry's id, or the PR that closed it,
    named by `team_named` — newest first: `{n, more, rows}`, the first `COMPLETED_ROWS` rows each its id,
    title, PR and its page (None for a close by a commit that names none), the close's time and short age.
    A close no record of the team names is on no card; the Repo page's Merged column keeps it."""
    refs, prs = team_named(members)
    web = _https(str((r or {}).get("remote") or ""))
    out = {}
    for w in WINDOWS:
        got = [
            c
            for c in (completed_in(r, w, now) if r else [])
            if str(c.get("id") or "") in refs or (isinstance(c.get("pr"), int) and c["pr"] in prs)
        ]
        rows = [
            {
                "id": str(c.get("id") or ""),
                "title": str(c.get("title") or ""),
                "pr": c.get("pr") if isinstance(c.get("pr"), int) else None,
                "url": str(c.get("url") or "")
                or (f"{web}/pull/{c['pr']}" if web and isinstance(c.get("pr"), int) else ""),
                "closed": str(c.get("closed") or ""),
                "age": _short_age(c.get("closed"), now),
            }
            for c in got[:COMPLETED_ROWS]
        ]
        out[w] = {"n": len(got), "more": max(len(got) - COMPLETED_ROWS, 0), "rows": rows, "word": COMPLETED_WORD[w]}
    return out


def open_asks(needs: Collection[dict[str, Any]] | None) -> list[Mapping[str, Any]]:
    """The rows of `needs` (the Inbox's *Needs you*) that are an open `ask` to the person, never a `steer`, a board
    row or a state row: what an *asked you* line is made from (`ask_blocks`), and what a build of the rows is read
    for to see that the lines moved (§4.5 *The Sessions page's own time*, TD-4743)."""
    return [
        e
        for e in needs or ()
        if isinstance(e, Mapping) and not e.get("row") and e.get("kind") in PERSON_ASK_KINDS and entry_open(e)
    ]


def ask_blocks(
    members: Collection[dict[str, Any]], needs: Collection[dict[str, Any]], now: datetime | None = None
) -> list[dict[str, Any]]:
    """**A member's `ask` to you** (§4.5a *team card: Answer needed / Doing*, TD-350, TD-354): every
    open ask the Inbox counts under *Needs you* — `needs`, its rows as `inbox_sections` gave them —
    whose sender is one of `members`, oldest first: the data of the team's *asked you* line. The two
    are in the reader's form (§4.4a *Every address crosses in the reader's form*): a node's record is
    `id@host` on both sides, and a bare id is this host's, so they are matched whole. Never a
    `steer`, a board row or a state row. Its text is the ask's first line, drawn as text."""
    now = now or datetime.now(UTC)
    names = {str(m["id"]): str(m.get("name") or m["id"]) for m in members}
    out = []
    for e in open_asks(needs):
        sid = str(e.get("from") or "")
        if sid not in names:
            continue
        text = str(e.get("text") or "").strip()
        out.append(
            {
                "id": str(e.get("id") or ""),
                "member": sid,
                "name": names[sid],
                "kind": "ask",
                "text": text.splitlines()[0] if text else "",
                "at": str(e.get("at") or ""),
                "age": _short_age(e.get("at"), now),
            }
        )
    return sorted(out, key=lambda a: a["at"])


def asked_line(
    members: Collection[dict[str, Any]], needs: Collection[dict[str, Any]], now: datetime | None = None
) -> dict[str, Any] | None:
    """**The *asked you* line** (§4.5a *team card: Answer needed / Doing*, TD-353, built by TD-354):
    the team's open asks to the person summed into one line — how many, the oldest's id (the line
    links its Inbox row) and age, and each ask's member and first line for the tooltip; `by`, one item per
    member with an open ask, in the order of its oldest — its count and that oldest's Inbox row, the rollup's
    needs-you menu's member lines (TD-1204). None while no ask is open. Never a block and never counted in
    Answer needed: a prompt stops a session now, and a question in the mail waits."""
    asks = ask_blocks(members, needs, now)
    if not asks:
        return None
    first = asks[0]
    by: dict[str, dict[str, Any]] = {}
    for a in asks:
        by.setdefault(a["member"], {"member": a["member"], "name": a["name"], "n": 0, "id": a["id"]})["n"] += 1
    return {
        "n": len(asks),
        "id": first["id"],
        "at": first["at"],
        "age": first["age"],
        "who": [{"name": a["name"], "text": a["text"]} for a in asks],
        "by": list(by.values()),
    }


def answer_blocks(members: Collection[dict[str, Any]]) -> list[dict[str, Any]]:
    """**Answer needed** (§4.5a *team card: Answer needed / Doing*): each member waiting on a
    permission or a question in its pane, and those alone (TD-353) — the permission with Allow /
    Deny when the hook gave something to answer (`tool_use_id`), a question as its text with Focus.
    A member's open `ask` to the person is the facet's *asked you* line (`asked_line`), never here.
    A member with several open prompts draws a block per entry, newest first, each answering its own
    `call` (§4.2 *Every entry is answerable where it is drawn*, TD-950); `answer_members` counts members."""
    out = []
    for m in members:
        kind = state_kind(m)
        if kind not in NEEDS_YOU_ROWS:
            continue
        pend = m.get("pending") if isinstance(m.get("pending"), dict) else {}
        name = m.get("name") or m["id"]
        out.append(
            {
                "id": m["id"],
                "name": name,
                "kind": kind,
                "text": str(pend.get("text") or "") + terminal_only(m),
                "call": str(pend.get("tool_use_id") or ""),
                "held": subagent_held(pend),  # a subagent's prompt names its asker (§4.2, TD-950)
                "deadline": m.get("deadline") or "",
            }
        )
        for p in open_prompts(m)[1:] if m.get("state") == "needs-you" else ():
            line = prompt_line(p, m)
            kind = "permission" if line["answerable"] else "question"
            text = str(p.get("text") or "") + terminal_only({**m, "pending": p})
            # the block's kind is what it can answer, never the entry's own: Allow / Deny is drawn only
            # for a call the page can name, on a tool with a permission channel (§4.5a, review of #2268)
            out.append({"id": m["id"], "name": name, **line, "kind": kind, "text": text})
    return out


def answer_members(answers: Collection[Mapping[str, Any]]) -> int:
    """*Answer needed*'s *n*: the members the blocks are of, not the blocks (TD-950)."""
    return len({a["id"] for a in answers})


REF_WIDTH = 10  # *TDs in motion*'s reference column at most, in characters (§4.5a **Columns**, TD-252)
HOLDERS_WIDTH = 14  # …and its holders column: one ordinary name; a longer list is cut and whole on hover
DOER_WIDTH = 18  # the Doing list's doer column at most, in characters; a longer name is cut (§4.5a)
DOING_SHOWN = 50  # a Doing list sends its newest this many rows at load (§4.5 *Page loads*, TD-3197)
DOING_PER_MEMBER = 5  # …and each member's newest this many beside them (§4.8 *the doing log*, TD-705)


def doing_shown(rows: list[dict[str, Any]], members: Collection[str]) -> list[dict[str, Any]]:
    """What a page sends of a Doing list (§4.5 *Page loads*: *only what is shown*, TD-3197): of `rows`, newest first,
    the newest `DOING_SHOWN`, and beside them each of the team's `members`' newest five (§4.8 *the doing log*: a
    seldom member, an auditor, is never pushed out by busy grinders, TD-705), in the list's order. A doer that is
    no member now — every stage's session is a doer of its own — is past the fifty only on the Repo page's read."""
    seen: dict[str, int] = {}
    out = []
    for i, d in enumerate(rows):
        who = str(d.get("id") or "")
        seen[who] = seen.get(who, 0) + 1
        if i < DOING_SHOWN or (who in members and seen[who] <= DOING_PER_MEMBER):
            out.append(d)
    return out


def doing_entries(team: str, doing: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The team's `ao doing` calls, newest first, as the home holds them: what `doing_rows` shapes."""
    return [e for e in reversed(list((doing or {}).get(team) or [])) if isinstance(e, dict)]


def doing_rows(
    entries: list[dict[str, Any]], names: Mapping[str, str], now: datetime | None = None
) -> list[dict[str, Any]]:
    """**Doing** (§4.8 *the doing log*): `entries` (`doing_entries`, or what `doing_shown` keeps of them) as the card
    draws them — age, doer, words. `age` is the short age (`_short_age`, TD-232), which the page keeps moving from
    `at`."""
    now = now or datetime.now(UTC)
    rows = []
    for e in entries:
        at = instant(e.get("at"))
        rows.append(
            {
                "at": str(e.get("at") or "") if at else "",
                "age": _short_age(e.get("at"), now),
                "id": str(e.get("id") or ""),
                "name": names.get(str(e.get("id") or ""), str(e.get("id") or "")),
                "text": str(e.get("text") or ""),
            }
        )
    return rows


def team_lanes(team: str, fleet: list[dict[str, Any]], r: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The team's lanes line for its repo's reading (§4.4 *In a team's lanes*), from the one reader
    `teamrun.repo_lanes` runs over the fleet — the team's records for its lanes, every live record of
    the repo for what is held; None with no reading or no lane."""
    got = teamrun.repo_lanes(teamrun.lane_entries(r), str((r or {}).get("root") or ""), fleet).get(team)
    return lanes_line(team, got, ((r or {}).get("ledger") or {}).get("by_kind") or {}, entries_by_id(r))


def entries_by_id(r: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    """The reading's ledger entries by id: what the lanes line's *waiting* hover reads (TD-716)."""
    return {str(e["id"]): e for e in ((r or {}).get("ledger") or {}).get("entries") or () if isinstance(e, dict)}


# a summary's three facets, in their order: Repo, TDs in motion, Answer needed / Doing
FACETS = ("repo", "motion", "face")


def drawn_facets(summary: Mapping[str, Any]) -> list[str]:
    """The facets a team with nothing live draws (§4.5a *team card: summary*, TD-418): only those that
    hold something — a repo here, a claim in motion or a close in any window (TD-1189), a Doing row (or an
    answer or an ask) — so a stopped team reads no *no repo here* and no *nothing claimed*; none at all
    draws no summary."""
    closes = any(w.get("n") for w in (summary.get("completed") or {}).values())
    holds = {
        "repo": bool(summary.get("repo")),
        "motion": bool(summary.get("motion")) or closes,
        "face": bool(summary.get("doing") or summary.get("answers") or summary.get("asked")),
    }
    return [k for k in FACETS if holds[k]]


def team_summary(
    team: str,
    members: list[dict[str, Any]],
    repos: Mapping[str, Any] | None,
    doing: Mapping[str, Any] | None,
    waiting: dict[str, Any] | None = None,
    now: datetime | None = None,
    needs: Collection[dict[str, Any]] = (),
    fleet: list[dict[str, Any]] | None = None,
    repo: str = "",
) -> dict[str, Any]:
    """A team's **summary** (§4.5a *team card: summary*): the Repo facet, TDs in motion, and Answer
    needed / Doing — the facet opening on *answer* while any member waits on one. A team with nothing
    live has one too (TD-192): its claims as the members' last records hold them, Doing, and Answer
    needed while a session in it waits on one — a person's own, which keeps nothing live (TD-924).
    `repo` is the definition's (§4.9 *Teams*, TD-725): its reading is the
    team's, else the one its members sit in (`team_repo`, a badge no definition holds). Every Sessions
    card that draws a summary draws the Repo facet first, with the team's lanes (the Repo page hides its own by its
    style, TD-4830), and the rollup reads it here.
    Only the Doing rows the card sends are shaped, the rest counted (§4.5 *The Sessions page's own time*, TD-4743);
    the Repo page, which reads them all on its *+n more*, takes the log's own entries (`called`, TD-4774)."""
    now = now or datetime.now(UTC)
    r = repo_named(repo, repos or {}) if repo else None
    r = r or team_repo(members, repos or {})
    motion = motion_rows(members, r, repos, FLOW_STAGES.get(team), fleet if fleet is not None else members)
    done = completed_faces(members, r, now)
    shown = [c for w in done.values() for c in w["rows"]]
    answers = answer_blocks(members)
    ids = {str(m.get("id") or "") for m in members}
    called = doing_entries(team, doing)
    member_names = {m["id"]: str(m.get("name") or m["id"]) for m in members}
    drows = doing_rows(doing_shown(called, ids), member_names, now)
    return {
        "team": team,
        "repo": repo_facet(
            r,
            now,
            waiting,
            team_lanes(team, fleet if fleet is not None else members, r),
            fleet if fleet is not None else members,
        )
        if r
        else None,
        "motion": motion,
        "phases": motion_phases(motion),
        # the facet's count is references: a reference whose holders read two chips is two rows (§4.9c)
        "n_refs": len({x["ref"] for x in motion}),
        # the chip column as wide as the card's longest chip, set as `ref_w` is
        "phase_w": max((len(x["stage"]) for x in motion), default=0),
        # the reference and holders columns' widths, from the rows, so every row's grid is the same (§4.5a **Columns**)
        "ref_w": min(max((len(x["ref"]) for x in motion), default=1), REF_WIDTH),
        "who_w": min(max((_holders_width(x["members"]) for x in motion), default=1), HOLDERS_WIDTH),
        # …and the PR column's: *#811*, or *#712 merged*; 0 where no row has a PR, so the title takes the room
        "pr_w": max((len(f"#{x['pr']} {x['pr_state']}".rstrip()) for x in motion if x["pr"]), default=0),
        # the completed face (TD-1189): the team's closes per window, its own reference and PR widths (*no PR* too),
        # and the face it opens on until the person picks one — *in motion* while the team holds a claim
        "completed": done,
        "done_ref_w": min(max((len(c["id"]) for c in shown), default=1), REF_WIDTH),
        "done_pr_w": max((len(f"#{c['pr']}") if c["pr"] else len("no PR") for c in shown), default=0),
        "motion_face": "motion" if motion else "completed",
        "answers": answers,
        "n_answer": answer_members(answers),
        # the team's open asks to the person, one line under the facet's head in either face (TD-354)
        "asked": asked_line(members, needs, now),
        "doing": drows,
        # the whole log, newest first, and its doers' names: what the Repo page's Doing is read from
        "called": called,
        "doer_names": member_names,
        # the doer column's width, set here from every name in the list so a filter moves no column (§4.5a)
        "doer_w": min(
            max((len(member_names.get(str(e.get("id") or ""), str(e.get("id") or ""))) for e in called), default=1),
            DOER_WIDTH,
        ),
        # only what is shown (§4.5 *Page loads*, TD-3197): the card sends the newest fifty and each member's newest
        # five, the rest a link to the Repo page's Doing, which reads them on its *+n more*
        "doing_sent": (dsent := doing_shown(drows, ids)),
        "doing_more": len(called) - len(dsent),
        "doing_repo": str((r or {}).get("name") or ""),
        "face": "answer" if answers else "doing",
        # the facets drawn: all three on a live team and on the Repo page; `drawn_facets` narrows it
        # for a team with nothing live (TD-418)
        "drawn": list(FACETS),
        # what the toggle's memory keys on: a person's flip holds until the pending set changes (§4.5a)
        "answer_key": " ".join(sorted(f"{a['id']}:{a['kind']}" for a in answers)),
    }


# the rollup's Agents pills, in the grid's urgency order: (the filter word, the pill's class, its label)
ROLLUP_STATES = (
    ("needs-you", "needs", "needs you"),
    ("limited", "limited", "limited"),
    ("stalled", "stalled", "stalled?"),
    ("unreachable", "unreachable", "unreachable"),
    ("working", "working", "working"),
    ("waiting", "waiting", "waiting"),
    ("idle", "idle", "idle"),
    ("on-call", "oncall", "on call"),
    ("exited", "exited", "exited"),
)


def rollup_counted(
    groups: list[dict[str, Any]] | None, views: Collection[dict[str, Any]] = ()
) -> list[tuple[str, dict[str, Any]]]:
    """The sessions the rollup's Agents and *answer needed* count (§4.5a *Sessions: rollup*, TD-924), each
    with its group's team (`NO_TEAM` for one in no team): every session the page draws that has not ended,
    whatever its team's state, an `exited` member of a live team (a person's own in it too), and a seat on
    call, whose record stays exited or closed — never a stopped team's or a no-team session's exited
    record, never a `closed` one that is no seat, never a held extra (`scale`, closed or exited: capacity,
    TD-1545), never a command run (`kind: command`). `groups` is
    `team_groups`' list or `org_layout`'s items, whose headings and repo lines hold no session (TD-1204);
    on the flat page (`None`) the sessions are `views`, none of them in a team."""
    pairs = [
        (str(g.get("team") or NO_TEAM), g, m)
        for g in groups or ()
        if g.get("kind") not in ("heading", "repo")
        for m in g["members"]
    ]
    if groups is None:
        pairs = [(NO_TEAM, {}, v) for v in views]
    out = []
    for team, g, m in pairs:
        if m.get("kind") == "command":
            continue
        state = m.get("state")
        if m.get("scale") and state in DEAD:
            continue  # a held extra is capacity, never on call (§4.9 *Scaling with the work*, TD-1545)
        if m.get("seat") or state not in DEAD or (state == "exited" and team != NO_TEAM and g.get("live")):
            out.append((team, m))
    return out


ROLLUP_CLS = {w: (c, label) for w, c, label in ROLLUP_STATES}
ROLLUP_ROWS = ("team", "repo", "strip", "norepo")  # the layout's items a rollup row is made from (TD-1204)


def _rollup_block(m: Mapping[str, Any]) -> dict[str, Any]:
    """A member's block in a rollup row's Members cell: its state's word and class, its name for the hover."""
    word = str(m.get("pill_word") or m.get("state") or "")
    cls, label = ROLLUP_CLS.get(word, (str(m.get("state_class") or word), str(m.get("state_label") or word)))
    return {"id": m["id"], "name": str(m.get("name") or m["id"]), "word": word, "cls": cls, "label": label}


def _rollup_debt(facet: Mapping[str, Any] | None) -> dict[str, Any]:
    """A row's Technical debt and open cells from the Repo facet's own reading: its kind segments and open
    count, or *could not look* with the reading's error; all blank where the row's repo has no reading."""
    if not facet:
        return {"segs": [], "open": None, "error": "", "ledger": False}
    led = facet.get("ledger") or {}
    if led.get("error"):
        return {"segs": [], "open": None, "error": str(led["error"]), "ledger": False}
    return {"segs": led.get("kind") or [], "open": led.get("n"), "error": "", "ledger": led.get("n") is not None}


def rollup_rows(items: list[dict[str, Any]], counted: Collection[str]) -> list[dict[str, Any]]:  # noqa: C901 — TD-3721
    """The rollup's **rows** (§4.5a *Sessions: rollup*, *rollup: press and menus*, TD-1203, built by TD-1204),
    from `org_layout`'s items in the page's order: each team a row; a registered repo with no team a row
    reading *no team*; a repo's no-team strip a sub-row, drawn only with a counted card; *No repo* the same.
    `counted` is the ids `rollup_counted` counts, the one set every number is over. A second team on one repo
    leaves the repo, debt and open cells blank (`first` false). Each row carries its `key` (the client's, the
    layout's own), its link's name and `hash`, its cells, its needs-you split and menu lines, and its ⋯ acts."""
    teamed = {str(i.get("repo") or "") for i in items if i.get("kind") == "team"}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for it in items:
        kind = it.get("kind")
        if kind not in ROLLUP_ROWS or (kind == "repo" and it["repo"] in teamed):
            continue
        cards = sorted((m for m in it.get("members") or () if m["id"] in counted), key=card_order)
        if kind in ("strip", "norepo") and not cards:
            continue
        answers = answer_blocks(cards)
        row: dict[str, Any] = {
            "kind": kind,
            "key": it["key"],
            "repo": str(it.get("repo") or ""),
            "repo_url": "",
            "team": "",
            "first": True,
            **_rollup_debt(None),
            "blocks": [_rollup_block(m) for m in cards],
            "working": sum(1 for m in cards if (m.get("pill_word") or m.get("state")) == "working"),
            "stubs": [],
            "word": "",
            "last": None,
            "answer": answer_members(answers),
            # where *answer needed* goes: the team's facet, or the strip's first waiting card (TD-1204)
            "answer_card": answers[0]["id"] if answers and kind != "team" else "",
            "asked": None,
            "acts": [],
            "root": str(it.get("root") or ""),
        }
        if kind == "team":
            team, summary = str(it["team"]), it.get("summary") or {}
            facet = summary.get("repo")
            row.update(
                team=team, name=" · ".join(x for x in (row["repo"], team) if x), hash=f"team={quote(team, safe='')}"
            )
            row["first"] = not row["repo"] or row["repo"] not in seen
            seen.add(row["repo"])
            if facet:
                row["repo_url"] = str(facet.get("url") or "")
            if row["first"]:
                row.update(_rollup_debt(facet))
            if it.get("stopped"):
                names = {str(m.get("name") or "") for m in cards}
                row["stubs"] = [n for n in it.get("seat_names") or () if n not in names]
                row["word"] = "stopped"
            if summary.get("doing"):
                d = summary["doing"][0]
                row["last"] = {k: d.get(k) for k in ("at", "age", "name", "text")}
            row["asked"] = summary.get("asked")
            # the card's own acts: Start, Wind down and Stop now are a defined team's (its header's buttons);
            # a stopped team's ⋯ has Start first (§4.5a *rollup: press and menus*)
            entry = ["add-entry"] if bool(facet) and _rollup_debt(facet)["ledger"] else []
            if isinstance(it.get("run"), bool):  # a switched team, defined in a file or not: by its mark, no Stop now
                row["acts"] = [*entry, "new-team", "wind-down"] if it["run"] else ["start", *entry, "new-team"]
            elif not it.get("defined"):
                row["acts"] = [*entry, "new-team"]
            elif it.get("stopped"):
                row["acts"] = ["start", *entry, "new-team"]
            else:
                row["acts"] = [*entry, "new-team", "wind-down", "stop-now"]
        elif kind == "repo":
            facet = it.get("facet")
            row.update(
                name=f"{row['repo']} · no team",
                hash=f"repo={quote(row['repo'], safe='')}",
                repo_url=str(it.get("url") or ""),
            )
            row.update(_rollup_debt(facet))
            row["acts"] = [*(["add-entry"] if row["ledger"] else []), *(["new-here"] if row["root"] else [])]
            row["blocks"], row["working"] = [], 0
        elif kind == "strip":
            n = len(cards)
            row.update(
                name=f"no team · {n} session{'' if n == 1 else 's'}", hash=f"strip={quote(row['repo'], safe='')}"
            )
            row["acts"] = ["new-here"] if row["root"] else []
        else:
            row.update(name="No repo", hash="norepo", repo="")
        row["needs"] = row["answer"] + int((row["asked"] or {}).get("n") or 0)
        rows.append(row)
    return rows


def rollup(groups: list[dict[str, Any]] | None, views: Collection[dict[str, Any]] = ()) -> dict[str, Any]:
    """The Org **rollup** (§4.5a *Sessions: rollup*; TD-176, TD-924, TD-1203 built by TD-1204): its **rows**
    (`rollup_rows`) from `groups`, `org_layout`'s items in the page's order, and its totals line. **Agents** —
    the pills by state — and *answer needed* (`answer_blocks`, one per session) count the page's sessions as
    `rollup_counted` says, whatever their team's state; *asked you* sums every team's line, live or not;
    *n from teams* is the rows' needs-you numbers added up, so the rows add up to the totals. **PRs** per
    window over the live teams' repos (a repo two teams share counted once). *n from teams* goes to the first
    waiting session in the grid's one order (`card_order`): its team's facet (`answer_team`), or its own card
    when it is in no team (`answer_card`); else to the team holding the oldest ask (`asked_team`). On the flat
    page (`None`) there are no rows and *n from teams* is *answer needed* over `views`. The Queue's and the
    Inbox's counts are the top bar's, filled in by the client."""
    live = [
        g
        for g in groups or []
        if g.get("kind", "team") == "team" and g.get("team") and g.get("summary") and g.get("live")
    ]
    counted = rollup_counted(groups, views)
    tally: dict[str, int] = {}
    for _, m in counted:
        word = str(m.get("pill_word") or m.get("state"))
        tally[word] = tally.get(word, 0) + 1
    agents = [{"word": w, "cls": c, "label": label, "n": tally[w]} for w, c, label in ROLLUP_STATES if tally.get(w)]
    # the unseen mark is no pill: the Agents line ends with *unseen (n)* after the pills (TD-1228)
    n_unseen = sum(1 for _, m in counted if m.get("unseen") and not m.get("seat"))
    repos: dict[str, dict[str, Any]] = {}
    for g in live:
        r = g["summary"].get("repo")
        if r and r["name"] not in repos:
            repos[r["name"]] = r
    wins = {w: {"opened": 0, "closed": 0} for w in WINDOWS}
    n_open, errors = 0, []
    for r in repos.values():
        p = r["prs"]
        if p["error"]:
            errors.append(f"{r['name']}: {p['error']}")
        n_open += p["n"] or 0
        for w in WINDOWS:
            for k in ("opened", "closed"):
                wins[w][k] += int(((p["windows"] or {}).get(w) or {}).get(k) or 0)
    busiest = max(repos.values(), key=lambda r: r["prs"]["n"] or 0, default=None)
    team_of = {m["id"]: team for team, m in counted}
    answers = answer_blocks(sorted((m for _, m in counted), key=card_order))
    first = answers[0]["id"] if answers else ""
    # *asked you* (TD-354): every team's line summed, live or not, the oldest's age and its team (TD-924)
    asked = [(g["team"], g["summary"]["asked"]) for g in groups or [] if (g.get("summary") or {}).get("asked")]
    oldest = min(asked, key=lambda ta: ta[1]["at"], default=None)
    rows = rollup_rows(groups, {m["id"] for _, m in counted}) if groups is not None else []
    directors = {m["id"] for g in groups or [] if g.get("kind") == "director" for m in g.get("members") or []}
    return {
        "rows": rows,
        # every row's number added up: the rows partition the counted set but the director's, whose section is
        # no row (§4.9 *The Sessions page*, TD-642), so it is the two counts' sum less the director's
        "n_from_teams": answer_members([a for a in answers if a["id"] not in directors])
        + sum(a["n"] for _, a in asked),
        "agents": agents,
        "n_unseen": n_unseen,
        "n_agents": len(counted),
        "prs": {w: _blocks(wins[w]) for w in WINDOWS},
        "prs_open": n_open,
        "prs_url": f"{busiest['url']}#prs" if busiest else "",
        "prs_errors": errors,
        "has_repo": bool(repos),
        "waiting": sum(int((g.get("prs_waiting") or {}).get("n") or 0) for g in live),
        "answer_needed": answer_members(answers),
        "answer_team": team_of.get(first, ""),
        "answer_card": first if first and not team_of.get(first) else "",
        "asked": sum(a["n"] for _, a in asked),
        "asked_at": oldest[1]["at"] if oldest else "",
        "asked_age": oldest[1]["age"] if oldest else "",
        "asked_team": oldest[0] if oldest else "",
    }


def compact_line(v: dict[str, Any], repos: Mapping[str, Any] | None = None) -> str:
    """A compact card's one line of its own (§4.5a *card: compact*): the seat's *last came*, an
    ending, a flow's mark (*sits out under build*), the role and its claim with the PR, what it says
    it is doing, or the role alone. The claim's PR takes its mark from `repos`, the home's repo facts
    (the view carries no marks, TD-617)."""
    role = str(v.get("role_label") or v.get("role") or ("interactive" if not v.get("unattended") else ""))
    slot = v.get("slot") or {}
    if v.get("seat"):
        what = slot.get("caption") or slot.get("text") or "on call"
    elif v.get("state") in DEAD or v.get("out_of_work") or v.get("restart_wanted"):
        # an ending, and the last reference after it with its PR's mark (TD-193): *Grinder · exited ·
        # TD-066 → #158 merged*, so a wound-down team's cards say what each member left
        what = " · ".join(x for x in (str(slot.get("text") or v.get("state") or ""), v.get("report_ref") or "") if x)
    elif isinstance(v.get("flow_mark"), dict) and str(v["flow_mark"]["text"]).startswith("sits out"):
        # what a switch did or left on it (§4.5a, TD-309): a node's longer marks leave its claim the line
        what = str(v["flow_mark"]["text"])
    else:
        claims = [p for p in v.get("progress") or [] if isinstance(p, dict) and p.get("status") == "claimed"]
        doing = (v.get("doing") or {}).get("text") if isinstance(v.get("doing"), dict) else ""
        if claims:
            pr = claims[0].get("pr") or claims[0].get("review_pr")
            mark = pr_marks(v, repos).get(int(pr), "") if pr and str(pr).isdigit() else ""
            what = f"{claims[0]['ref']} → #{pr}{' ' + mark if mark else ''}" if pr else str(claims[0]["ref"])
        elif doing:
            what = str(doing)
        else:
            what = ""
    return " · ".join(x for x in (role, what, *_own_stop(v)) if x)


def _own_stop(v: Mapping[str, Any]) -> tuple[str, str]:
    """A live member's stop time on its compact line (§4.5a *card: compact*, *team card: stops note*,
    TD-337): *stops <t>* only where its `run_until` reads differently from its team's — the team's is on the
    header, once — and *wrapping up* once the host agent has asked it, which is each record's own."""
    if v.get("state") in DEAD:
        return "", ""
    # compared as drawn: a stamp a second off the team's reads the same, and the header already says it
    own = stop_note({"run_until": v.get("run_until")})
    team = stop_note({"run_until": uiconf.team_until(str(v.get("team") or ""))})
    return (own if own != team else "", "wrapping up" if v.get("wrapup_sent_at") else "")
