"""A session's card (design §4.5, §4.5a): the view model every page draws a session from (`view`), the
identity alarms on it (§4.8a), the gated view, the card's slot and next act, Ready to close, and the
order and counts a group of cards is drawn in. Moved out of `shiftlead.ui.app` unchanged (TD-196) and
re-exported from it, so a route, a template or a test reads each name from the app as before.
"""

from __future__ import annotations

import typing
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import entryid, hosts, identity, mail, naming, work
from sessionorc.adapters import short_model
from sessionorc.agent_common import (
    CLOSED_KEEP,
    RESTART_CEILING,
    RESTART_PUSHED_CEILING,
    RESTART_WINDOW,
    _counted,
    pushed_ceiling_words,
)
from sessionorc.gitinfo import known_count
from sessionorc.instants import instant
from sessionorc.models import (
    DEAD,
    GRANTS,
    STATE_RANK,
    State,
    context_over,
    context_reading,
    has_control,
    is_ended,
    open_prompts,
    pr_marks,
    repo_reading,
    report_head,
    report_line,
    report_ref,
    start_note,
    stop_note,
    tokens_short,
    turn_stamp,
)
from sessionorc.reading import resolved
from sessionorc.reports import branch_ref
from shiftlead import layers, repoconfig, teamrun, unattended
from shiftlead import profiles as profiles_mod
from shiftlead.ending import (
    NO_CLOSER,
    adapter_missing_words,
    closer_words,
    ending_hover,
    ending_unnamed,
    exit_words,
    gate_move,
    gate_number,
    own_work,
    pill_of,
    restart_words,
    shells_of,
    unseen,
    waiting_words,
    worktree_words,
)
from shiftlead.org import MANAGER_WHEN

from . import uiconf
from .common import _age, _clock, editor_file, editor_link, host_name, static_url, templates
from .transcript import transcript_editor

# A record's state as its card's class (§4.5 *The card's anatomy*): the two whose word is not a class name
STATE_CLASS = {"needs-you": "needs", "stalled?": "stalled"}
# What holding a member costs, in the one wording Take over's, Resume's and Reopen and push's confirms share
# (§4.5 *A taken-over member*, *Resume on a member confirms too*; TD-1440, TD-1494)
MEMBER_HOLD = "While you hold it, its mail does not wake it, and asks to it wait for you. Hand back returns it."
# Every class a Focus tab's icon is drawn for (§4.5 *A tab's icon*, TD-1155): each state's, then the two
# the card composes over a state — an empty seat's *on call* and a declared wait's *waiting*
STATE_ICON_CLASSES = frozenset({STATE_CLASS.get(s, s) for s in typing.get_args(State)} | {"oncall", "waiting"})


def fill_words(ceiling: Mapping[str, Any]) -> str:
    """A seat's fill ceiling in the row's and the card's words (§6 rule 3, §4.5 screen 10, TD-1422): a plain
    mark *fills again after the hour*, a held second trip *tripped twice running — yours*."""
    n = ceiling.get("count")
    n = n if isinstance(n, int) else "?"
    tail = "tripped twice running — yours" if ceiling.get("held") else "fills again after the hour"
    return f"fills exhausted · {n} in 1 h · {tail}"


def state_icons() -> dict[str, str]:
    """Each state class's tab icon, `static/icons/state-<class>.svg` by its hashed URL, and `own`'s beside
    them (working on its own, keyed by the view's `own_work`, no state class, TD-1502), and under `<key>-unseen`
    each one's twin, `state-<key>-unseen.svg`, the same tile with the unseen dot (design §4.5 *A tab's icon*,
    TD-2372): what Focus's link carries in `data-icons`, so `AO.focusIcon` swaps it as the state and the unseen
    mark move (TD-1155)."""
    keys = sorted(STATE_ICON_CLASSES | {"own"})
    return {
        **{c: static_url(f"icons/state-{c}.svg") for c in keys},
        **{f"{c}-unseen": static_url(f"icons/state-{c}-unseen.svg") for c in keys},
    }


templates.env.globals["state_icons"] = state_icons
templates.env.globals["closed_keep"] = lambda: closed_keep()  # the ending banner's i panel (TD-1405), defined below

# -- identity alarms (design §4.8a, TD-077 step 2) -------------------------------------------------


def _count(raw: Any) -> int:
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 1


def alarm_view(raw: Any) -> list[dict[str, Any]]:
    """A record's (or the host's) `identity_alarms` as the page shows them: the words, and the
    first and last time for the browser to put in the person's own clock. **Tolerant by design** —
    a record written by another build, or repaired by hand, must cost its card a mark and not the
    grid (the `_age` rule, review of PR #203), so anything that is not a dict is dropped and every
    field is read as text."""
    if not isinstance(raw, list):
        return []
    out = []
    now = datetime.now(UTC)  # one instant for the whole render, as every other call site takes one
    for a in raw:
        if not isinstance(a, dict):
            continue
        at = a.get("at") if isinstance(a.get("at"), str) else ""
        last = a.get("last") if isinstance(a.get("last"), str) else ""
        # §4.5 screen 6 *Layout* (TD-082): every time on the page is in words from here. These two
        # are instants, so the row upgrades them to the browser's own clock once its script runs —
        # but a page that never runs it, or a screenshot of one, still reads *2h 5m ago*, not `…`.
        out.append({
            "words": identity.alarm_words(a),
            "at": at,
            "last": last or at,
            "at_words": f"{_age(at, now)} ago" if _age(at, now) else "",
            "last_words": f"{_age(last or at, now)} ago" if _age(last or at, now) else "",
            "count": _count(a.get("count")),
        })  # fmt: skip
    return out


def alarm_to_view(raw: Any) -> dict[str, str] | None:
    """Who **Log TD** would hand a record's alarms to (design §4.8a *An alarm's answers*, TD-077 b),
    as the home's `alarm_to` gives it — `{"id", "name"}`, its first live controller — or None for
    *nobody*. A shape another build wrote (a bare string, a dict with no id) is *nobody* too: the
    row then says so in words, and costs nothing but the button."""
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"].strip():
        return None
    name = raw.get("name")
    return {"id": raw["id"], "name": name if isinstance(name, str) and name.strip() else raw["id"]}


def suspended_note(raw: Any) -> str:
    """The **suspended** mark's words, or "" (design §4.8a *An alarm's answers*, TD-077 a2).

    A suspension **ends no row and so writes no trail**, which makes this mark its only record on
    a page: if it is not drawn, nothing says it happened. So it is drawn wherever the record is —
    and it is a *mark*, never a control, because the two things that lift it are a person's Resume
    and Forget, both of which already exist and neither of which belongs on a badge.

    Tolerant, like every other derived chip here: a record written by another build, or repaired by
    hand, costs its card a mark and never the grid (the `_age` rule)."""
    if not isinstance(raw, dict):
        return ""
    at, by, why = (str(raw.get(k) or "") for k in ("at", "by", "why"))
    if not (at or by or why):
        return "suspended by a person — no detail recorded"
    bits = [f"suspended{f' at {at}' if at else ''}{f' by {by}' if by else ''}"]
    bits.append(why or "no reason recorded")
    return f"{bits[0]}: {bits[1]} — only a person lifts it, by resuming it or forgetting it (design §4.8a)"


def alarm_note(alarms: list[dict[str, Any]]) -> str:
    """The card mark's hover: the newest alarm in words, and how many there are in all. Empty when
    there are none, which is what draws no mark."""
    if not alarms:
        return ""
    newest = identity.newest_alarm(alarms) or alarms[-1]
    rest = f" · {len(alarms)} alarms in all" if len(alarms) > 1 else ""
    return f"identity alarm: {newest['words']}{rest}"


def host_volatile(name: str) -> bool:
    """Whether `hosts.yml` marks the host `volatile` (design §5): this host's own `local` entry, or
    another host's flags under `nodes:` (§4.4a)."""
    local = hosts.local_host()
    if name == local.name:
        return local.volatile
    return hosts._flag(hosts.nodes().get(name, {}).get("volatile"))


def pr_repo(s: Mapping[str, Any], repos: Mapping[str, Any] | None) -> str:
    """The root of `repos` that is the record's repo, as the repo facts name it — the key of the per-repo
    map of PR marks a page looks the record's PRs up in (§4.4 *Per-session views*, TD-617); "" with no
    reading of it."""
    if not repos or not s.get("repo"):
        return ""
    got = repo_reading(s["repo"], repos)
    return str(got[0]) if got else ""


def repo_pr_marks(root: str, reading: Any) -> dict[str, str]:
    """One repo's PRs that are no longer open, by number, as *merged* or *closed* — the per-repo map a
    page takes on its first load and with each `repos` push (§4.4 *Per-session views*, TD-617), read as
    `pr_marks` reads it for a record of that repo."""
    return {str(n): w for n, w in pr_marks({"repo": root}, {root: reading}).items()}


def swept_words(s: Mapping[str, Any], repos: Mapping[str, Any] | None) -> str:
    """A sweep seat's stamp on its card (§4.9b *What a sweep seat's card says*, TD-1090): *· swept 3 d
    ago*, *· swept today*, or *· never swept* for a board on origin without the line — read from the
    `swept` the boards reading of the seat's repo carries for its board. "" with no reading, an error
    reading, or a null `swept` (no board on origin): never guessed, as the cause reads none either."""
    root = pr_repo(s, repos)
    got = ((repos or {}).get(root) or {}).get("boards") if root else None
    if not isinstance(got, dict) or got.get("error"):
        return ""
    want = str(resolved(root))
    stamp = next(
        (
            b.get("swept")
            for b in got.get("boards") or ()
            if isinstance(b, dict) and b.get("root") and str(resolved(b["root"])) == want
        ),
        None,
    )
    if not isinstance(stamp, dict):
        return ""
    if not stamp.get("at"):
        return " · never swept"
    try:
        days = (datetime.now().astimezone().date() - date.fromisoformat(str(stamp["at"]))).days
    except ValueError:
        return ""
    return " · swept today" if days <= 0 else f" · swept {days} d ago"


def record_editor(s: dict[str, Any]) -> tuple[dict[str, str] | None, str]:
    """A record's editor button and the reach it was drawn from (§4.5a, §4.4a "Reach"): `editor_link`
    for its `dir` when it is on this host, or a container node's by the reach link the home derived;
    any other host's record has none. The Session card's gate, and `POST /api/paths`' (§4.6 *A path
    in the Inbox and the Queue is a link too*, TD-1108)."""
    here = (s.get("host") or host_name()) == host_name()
    hl = s.get("host_link") or {}
    reach = "" if here else str((hl.get("reach") or {}).get("vscode") or "")
    return (editor_link(str(s.get("dir") or ""), reach) if here or reach else None), reach


def _held_words(s: Mapping[str, Any], fleet: Collection[Mapping[str, Any]]) -> dict[str, Any] | None:
    """What the seat card's composer sentence tells `mail.read_when` of a held seat (§4.10 *When it is read*, the
    held row; §6 rule 3 *A stopped team's seats are held*, TD-1564): the view's `stop_held` — `{by, team}`, display
    only — with the team's wound-down reading (`work.wound_down` over its crew's records, a person's own and its seats
    left out, as the team's card reads it); None where the record carries no `stop_held`, or one naming no team. A
    mark `by: unserved` gives `{by, team, unserved: {repo, lack}}` from the mark itself, a team-less one too, with no
    `wound` read (§4.9d *A team whose repo is unserved is not started*, TD-2936)."""
    mark = s.get("stop_held")
    if not isinstance(mark, Mapping):
        return None
    if mark.get("by") == "unserved":
        lack = mark.get("lack")
        return {
            "by": "unserved",
            "team": str(mark.get("team") or ""),
            "unserved": {"repo": str(mark.get("repo") or ""), "lack": list(lack) if isinstance(lack, list) else []},
        }
    team = str(mark.get("team") or s.get("team") or "")
    if not team:
        return None  # a mark naming no team has no sentence to give: the seat's own row stands
    mine = {
        str(r.get("id")): dict(r)
        for r in (*fleet, s)
        if isinstance(r, Mapping) and r.get("team") == team and r.get("unattended") is not False
    }
    seats = {str(r.get("name") or "") for r in mine.values() if r.get("seat")}
    wound = bool(mine) and work.wound_down(list(mine.values()), seats) is not None
    return {"by": mark.get("by"), "team": team, "wound": wound}


def stop_held_line(s: Mapping[str, Any], fleet: Collection[Mapping[str, Any]]) -> str:
    """§4.5a card **held** line (§6 rule 3 *A stopped team's seats are held*, TD-1564): on a seat whose view carries
    `stop_held`, *held: team stopped (by you | at its stop time) — n questions wait for Start*, `n` the view's
    `asks_waiting` as the home's `seats_held` counts it, *held: team stopped — waits for Start* with none waiting,
    and *wound down* in place of *stopped* where the team reads so (`_held_words`); "" without the mark."""
    words = _held_words(s, fleet)
    if words is None:
        return ""
    try:
        n = int(s.get("asks_waiting") or 0)
    except (TypeError, ValueError):
        n = 0
    if isinstance(unserved := words.get("unserved"), Mapping):  # its repo reads unserved (§4.9d, TD-2936)
        held = f"held: {unserved.get('repo')} is unserved"
        if n < 1:
            return f"{held} — waits until it is cured"
        return f"{held} — {n} question{'' if n == 1 else 's'} wait{'s' if n == 1 else ''} until it is cured"
    how = "wound down" if words["wound"] else "stopped"
    if n < 1:
        return f"held: team {how} — waits for Start"
    by = {"person": " (by you)", "until": " (at its stop time)"}.get(str(words.get("by") or ""), "")
    return f"held: team {how}{by} — {n} question{'' if n == 1 else 's'} wait{'s' if n == 1 else ''} for Start"


def stop_held_title(s: Mapping[str, Any], line: str) -> str:
    """The **held** line's hover (§4.5a card **held** line): for a `by: unserved` mark *<repo> is unserved: <the
    lack> — `ao repo <repo>` says the cure* (TD-2936), otherwise *<line>: questions to it wait in its mailbox until
    the team's Start (design §6 rule 3)*; "" with no line."""
    if not line:
        return ""
    mark = s.get("stop_held")
    if isinstance(mark, Mapping) and mark.get("by") == "unserved":
        repo = str(mark.get("repo") or "")
        return f"{mail.unserved_is(repo, mark.get('lack') or [])} — `ao repo {repo}` says the cure"
    return f"{line}: questions to it wait in its mailbox until the team's Start (design §6 rule 3)"


def _presence_fields(
    d: dict[str, Any],
    s: Mapping[str, Any],
    fleet: list[dict[str, Any]] | None,
    seats: Mapping[str, str],
    repos: Mapping[str, Any] | None,
    now: datetime,
) -> None:
    """Whether it is a seat with nobody in it, unseen, restartable, when each kind of message is read, its ages."""
    state = s["state"]
    # A seat with nobody in it reads *on call* (design §4.5 *The card's anatomy*, TD-097): composed
    # from `exited` / `closed` and the definition — the state stays what it
    # is in every payload. A seat ends between questions by design, and drawn as *exited* the one
    # card behaving exactly as designed looked like the one that had failed.
    # the org's director seat (§4.9b *The director seat*, TD-642): drawn in a row of its own at the Org's top
    d["director"] = teamrun.is_director(s)
    d["seat"] = state in DEAD and s.get("id") in seats and not s.get("scale")  # a held extra is not on call
    # design §4.5a **Restart** (§6 rule 2 *A person's restart*, TD-250): where the control is drawn — a
    # supervised record that is idle, exited or closed and is not a seat (rule 3 fills one); the
    # host agent makes every other refusal, in its own words. A press with no restart mark confirms.
    marks = ("restart_wanted", "restart_ceiling", "restart_blocked")
    d["restartable"] = bool(s.get("supervised")) and state in ("idle", "exited", "closed")
    d["restartable"] = d["restartable"] and not s.get("seat") and not s.get("superseded_by")
    d["restart_marked"] = any(isinstance(s.get(k), dict) for k in marks)
    d["seat_when"] = seats.get(s.get("id") or "", "") if d["seat"] else ""
    trig, counted = s.get("seat") or {}, (s.get("seat_count") or {}).get("prs")
    if d["seat_when"] and trig.get("trigger") == "prs" and isinstance(counted, int) and not s.get("seat_due"):
        # the tick's count toward it (§6 rule 3, TD-103): *on call — runs after 10 PRs · 4 of 10*
        d["seat_when"] += f" · {counted} of {trig.get('after')}"
    d["seat_off"] = ""
    if d["seat_when"] and trig.get("trigger") == "swept":
        # §4.9b *What a sweep seat's card says* (TD-1090, TD-1091): *on call — sweeps when unswept 7 d ·
        # swept 3 d ago*; a switch-made seat the tick holds back says why, in its `seat_count`
        idle, name = (s.get("seat_count") or {}).get("swept"), Path(str(s.get("repo") or "")).name
        if idle == "other":
            d["seat_when"] = f"another team's seat sweeps {name}"
        elif idle == "off":
            d["seat_off"] = f"off — the sweep switch is off for {name}"
        else:
            d["seat_when"] += swept_words(s, repos)
    if d["seat"]:
        d["state_class"], d["state_label"] = "oncall", "on call"
    # **unseen** (§4.2 *Unseen*, §4.5a *card: unseen mark*, TD-1228): a turn ended after the person last
    # looked — a mark beside the pill, never in it, whatever the pill reads; never on a seat drawn *on call*,
    # whose pill already says why nothing is there. Both stamps are whole seconds, so equal reads seen.
    d["unseen"] = unseen(s) and not d["seat"]
    d["unseen_age"] = _age(turn_stamp(s), now) if d["unseen"] else ""
    # the word the Org filter's `state:` matches (§4.5a **filter…**, TD-176): the pill's, hyphenated
    d["pill_word"] = "on-call" if d["seat"] else str(state).rstrip("?")
    # §4.10 *When it is read* (TD-168): the composer's sentence for each kind, the host agent's; a
    # seat the definition names reads as one whatever the record's own `seat` says, so the pair is
    # the seat's from here (`mail.read_when` is the one function either way)
    rw = s.get("read_when") if isinstance(s.get("read_when"), dict) else {}
    if d["seat"]:
        held = _held_words(s, fleet or ())
        rw = {k: mail.read_when(None, k, now, seat=True, held=held) for k in ("ask", "note")}
    d["read_when"] = {k: str(rw.get(k) or "") for k in ("ask", "note")}
    d["age"] = _age(s.get("since"), now)
    # a seat's *last came* is when it came — the record's `created`, the fill (§6 rule 3) — not
    # `since`, which for a seat that has left is when it left (TD-200: *last came · 0s ago*)
    d["came_age"] = _age(s.get("created"), now) if d["seat"] else ""
    # *on call* is read from the seat's record, never from a screen: no dashed pill for it (TD-296 #10)
    d["scraped"] = s.get("confidence") == "scraped" and not d["seat"]  # a `tick` state is observed (TD-490)


def _host_fields(d: dict[str, Any], s: Mapping[str, Any]) -> None:
    """Its host, and what a link that is down says of it."""
    state = s["state"]
    # Another host's record, as the home shows it (design §4.4a): its own host on the card, and a
    # VS Code link only when a container node's reach names one — the ssh URL below is built from
    # *this* host's alias, which would open the wrong machine.
    d["host"] = s.get("host") or host_name()
    # An unreachable host's reason, and what the home is doing about a container node (§4.4a
    # "The home supervises it"): the overlay's line, on the state pill's title and as the flag.
    hl = s.get("host_link") or {}
    sup = hl.get("supervisor") or {}
    d["host_note"] = sup.get("doing") or (hl.get("why", "") if state == "unreachable" else "")
    # A volatile host's silence is expected (a laptop asleep), so its unreachable card sorts with
    # `idle`, not among the urgent (design §4.5 *One order, no control*, TD-004).
    volatile = state == "unreachable" and host_volatile(d["host"])
    if volatile:
        d["rank"] = STATE_RANK["idle"]
    # what the home's Sessions page counts toward the host's banner row (design §4.2 *`unreachable` is a
    # host's*, TD-2972): only another host's record carries `host_link`, and the overlay greys an ended
    # record too, so `live` says whether it was running when the link dropped
    d["down_host"] = None
    if state == "unreachable" and s.get("host_link"):
        live = s.get("last_state") not in DEAD
        d["down_host"] = {
            "since": hl.get("since") or "",
            "why": hl.get("why") or "",
            "volatile": volatile,
            "live": live,
        }


def _editor_fields(d: dict[str, Any], s: Mapping[str, Any]) -> None:
    """The editor buttons; after `_host_fields`, whose `d["host"]` says whether the files are here."""
    # The editor button (§4.5a, §5 *The person's own*, TD-095): the person's `open_in:`. A container
    # node's record reaches VS Code by attaching to that container (§4.4a "Reach"), from what the
    # home derived when the node dialed in; any other host's record has no link.
    here = d["host"] == host_name()
    d["editor"], reach = record_editor(s)
    # …and its file form beside it, which Focus fills with a path the host resolved (§4.6 *A path in
    # the pane is a link*, TD-501): no button, no file links — and what a press sends, the person's
    # `file_link` (§5; TD-536): `first`, the folder launch before the file, and `wait`, the seconds between
    if d["editor"]:
        fl = uiconf.file_link()
        d["editor"] = {**d["editor"], "file": editor_file(reach), "first": fl["folder_first"], "wait": fl["wait"]}
        # …and the folder the session's tool works in (§4.5a *Focus side panel, Git card: working in*, §4.2 *The
        # record's `cwd`*, TD-1988): the same form for `cwd_root`, under the same gate, served under
        # `folder_first: false` too — that changes only a press's first launch
        if (root := str(s.get("cwd_root") or "")) and (cwd := editor_link(root, reach)):
            d["editor"]["cwd_url"] = cwd["url"]
    # Focus header **‹› VS Code** on the transcript (§4.5a, TD-578): the Transcript page's own link, from
    # the record's `transcript`. Drawn only for a record on this host under an `open_in:` (`drawn`), and
    # hidden there until the hook reports the file; another host's file is not at that path here
    d["transcript_editor"] = transcript_editor(str(s.get("transcript") or ""), here)
    d["transcript_drawn"] = bool(here and d["editor"])


def _where_fields(d: dict[str, Any], s: Mapping[str, Any]) -> None:
    """Its place, directory and branch, and the git flags; after `_host_fields`."""
    state = s["state"]
    d["place"] = f"{d['host']} / {Path(s['repo']).name}" if s.get("repo") else f"{d['host']} / {s.get('dir', '')}"
    git = s.get("git") or {}
    where = s.get("dir", "")
    if s.get("repo") and s.get("dir") and s["dir"] != s["repo"]:
        where = f"wt/{Path(s['dir']).name}"
    if git.get("branch"):
        where += f" → {git['branch']}"
    d["where"] = where
    # design §4.5 *The card's anatomy*, row 3 (TD-095): **where**, alone on its row — the branch
    # by name, shortened in the middle so both ends read, whole on hover; a detached HEAD by its
    # short sha; the directory for a session with no repo. `wt/<name> ·` leads only when the
    # worktree is not the session's own name, which on a team is every member's.
    wt = Path(s["dir"]).name if s.get("repo") and s.get("dir") and s["dir"] != s["repo"] else ""
    d["wt_prefix"] = f"wt/{wt} · " if wt and wt != s.get("name") else ""
    branch = str(git.get("branch") or "")
    if branch == "(detached)":
        oid = str(git.get("oid") or "")
        d["branch_full"] = f"detached at {oid[:7]}" if oid else "detached HEAD"
    elif branch and branch != "?":
        d["branch_full"] = f"branch {branch}"
    else:
        d["branch_full"] = "" if s.get("repo") else str(s.get("dir") or "")
    d["branch_line"] = _middle(d["branch_full"], BRANCH_SHOWN)
    d["git_head"] = git_head(git)
    # what leads row 3 outside a team's own group, where the header does not say it: `host / repo ·`,
    # or `host /` before the directory of a session with no repo
    d["place_prefix"] = f"{d['place']} · " if s.get("repo") else f"{d['host']} / "
    flags = []
    # a known count alone draws a flag, as it draws the home's *unpushed* row (`gitinfo.known_count`, TD-3431):
    # the two halves of the parity pair read the same counts
    dirty, unpushed = known_count(git, "dirty"), known_count(git, "unpushed")
    if dirty:
        flags.append("dirty")
    if unpushed:
        # the one measure (design §4.2, TD-080): *exists only on this machine*, never *unmerged*
        flags.append(f"{unpushed} unpushed")
    d["flag"] = " · ".join(flags) if state in ("idle", "exited", "stalled?", "needs-you") and flags else ""
    # the compact card's form (TD-200): clipped to fit, *47 unpushed* once read *⚠ 4* — a different
    # count. The number alone stays true; the full words are its `title`.
    short = [f for f in ("dirty" if dirty else "", str(unpushed or "")) if f]
    d["flag_short"] = " · ".join(short) if d["flag"] else ""


def _model_fields(d: dict[str, Any], s: Mapping[str, Any]) -> None:
    """Tool, account, model, context and what it was told at start."""
    prof = s.get("profile") or ""
    # the Session card's summary value (design §4.5 *The Focus screen's anatomy*, TD-964): the model
    # in use, or the tool alone until one is read; tool · account · model is its hover
    d["model_short"] = short_model(str(s.get("adapter") or ""), s.get("model")) or str(s.get("adapter") or "")
    if s.get("adapter") == "shell":
        d["profile_line"] = "shell"
    else:
        # tool · account · model (design §4.2a). The third part is the model actually in use when
        # the adapter can tell; the profile's declared model is an intent, so it says so (TD-031).
        declared = None
        try:
            p = profiles_mod.get(prof or None)
            line = " · ".join([p.adapter, p.account or p.name])
            declared = p.model
        except (KeyError, ValueError):
            line = f"{s.get('adapter')} · {prof or 'default'}"
        if observed := short_model(str(s.get("adapter") or ""), s.get("model")):
            line += f" · {observed}"
        elif declared:
            line += f" · {declared} (profile)"
        d["profile_line"] = line
    # the context reading after the model (design §4.5 row 4, TD-190): *231k* on the card, *231k of
    # 1M* in Focus; absent where the adapter cannot tell
    d["context_short"] = context_reading(s, of_window=False)
    d["context_line"] = context_reading(s)
    # red past the role's bound (§4.8 *A role has a context bound*, §6 rule 5): the bound rides in
    # the title, so the red says what it is measured against
    d["context_over"] = context_over(s)
    # the Session card's **told at start** row (§4.5a, TD-283 part 2, TD-993): the start context's length in lines
    told = s.get("start_context")
    d["start_lines"] = sum(1 for x in told.splitlines() if x.strip()) if isinstance(told, str) else 0
    # open, each part headed by its source (TD-1017): from the record's parts, never from the text's own lines
    d["start_parts"], d["start_alone"] = told_parts(s.get("start_parts")) if isinstance(told, str) else ([], "")
    bound = s.get("context_bound")
    d["context_bound"] = tokens_short(bound) if isinstance(bound, int) and bound > 0 else ""


def _prompt_fields(d: dict[str, Any], s: Mapping[str, Any]) -> None:
    """What is pending on it: the newest prompt, a subagent's asker, and the ones beneath."""
    state = s["state"]
    # A record whose `pending` is not a dict — another build, a hand repair — costs its card its
    # pending line and nothing more, the rule `doing` and `out_of_work` already follow: every
    # reader below (the card, the Focus header, `state_kind`) gets one shape (review of PR #251).
    pend = s.get("pending")
    pend = pend if isinstance(pend, dict) else {}
    d["pending"] = pend
    d["deadline"] = pend.get("deadline") or ""
    # a subagent's prompt names its asker, and says the pane draws nothing until the deadline (§4.2 *A
    # subagent's dialog is held back*, TD-950): one reading the card, the Inbox row and the facet draw
    d["held"] = subagent_held(pend) if state == "needs-you" else None
    # the open prompts beneath the newest, newest first, each answerable on its own line (§4.2 *Every
    # entry is answerable where it is drawn*, TD-950): the slot draws the newest, these under it
    d["others"] = [prompt_line(p, s) for p in open_prompts(s)[1:]] if state == "needs-you" else []


def _report_fields(d: dict[str, Any], s: Mapping[str, Any], repos: Mapping[str, Any] | None, now: datetime) -> None:
    """The report channels: the report line, what was filed, out of work."""
    # The report channels (design §4.8, §4.5a card **report line**, TD-028 step 4). One line, shown
    # only when a channel is non-empty: `report_line` is the same text `ao status -v` prints — one
    # formatter, so the card and the CLI cannot drift — and the findings count rides beside it. The
    # line is dashed when the entry it leads with was derived rather than declared, exactly as a
    # scraped state is; the `~` in the text says *which* entry, the dash says "not from the session".
    findings = s.get("findings") or []
    head = report_head(s)
    # **the PR's mark** (§4.5a card **report line**, TD-193): from the readings of the record's own
    # repo, `repos` — none passed, none marked. The marks themselves are the repo's, sent once per
    # repo (§4.4 *Per-session views*, TD-617): the view names which repo's map is its, `pr_repo`
    marks = pr_marks(s, repos)
    d["pr_repo"] = pr_repo(s, repos)
    d["report"] = report_line(s, marks)
    d["report_ref"] = report_ref(s, marks)
    d["report_derived"] = bool(head and head.get("source", "declared") != "declared")
    d["findings_line"] = f"{len(findings)} filed" if findings else ""
    # design §4.5a card / Focus header **out of work** chip (§4.9a, TD-053 step 6). Not a state —
    # the session still reads `idle` or `exited` — and shown for any session that declared it, since
    # a hand-started worker may run out too. The words are fixed and the `why` is the hover, because
    # the reason is a paragraph naming every entry the session looked at: a card cannot hold it, and
    # a card that tried would push the report line off. Dropped the moment the session claims again,
    # which is the record's own rule (§4.9a: a session that claims has work again).
    oow = s.get("out_of_work")
    oow = oow if isinstance(oow, dict) else {}  # one malformed record must not empty the grid
    d["out_of_work"] = (
        {"why": str(oow.get("why") or "").strip(), "age": _age(oow.get("at"), now)} if oow.get("at") else None
    )


def _waiting_fields(
    d: dict[str, Any],
    s: Mapping[str, Any],
    fleet: list[dict[str, Any]] | None,
    repos: Mapping[str, Any] | None,
    waits: Mapping[str, Any] | None,
) -> str | None:
    """The marks of where it stands and what it waits on; returns an idle record's pill, else None."""
    state = s["state"]
    d["brief_changed"] = brief_changed_view(s.get("brief_changed"))
    d["flow_mark"] = flow_mark(s, hosts.local_host().name) if s.get("team") else None
    d["waiting"] = waiting_view((waits or {}).get(s.get("id")))
    # the references its open asks and steers to the person name: a chip's *you* (§4.9c *A claim's chip is its stage*)
    d["waits_on"] = [
        str(q["ref"]) for q in (waits or {}).get(s.get("id")) or () if isinstance(q, Mapping) and q.get("ref")
    ]
    # **waiting** (§4.2 *Waiting*, §4.5 *The card's anatomy*, TD-734): an `idle` session that waits on a
    # person or another session — a reader holding its ask for a claim's PR, or the mark above — and has no
    # own work live (*One order*, TD-1227) is drawn *waiting*, teal, in the order after `working`; it stays
    # `idle` in every payload. The unseen mark is beside it, never instead of it (TD-1228).
    d["review_wait"] = review_wait(s, fleet, repos) if state == "idle" else ""
    d["wait_reason"] = (d["waiting"] or {}).get("text") or (f"waiting · {d['review_wait']}" if d["review_wait"] else "")
    pill = pill_of(s, bool(d["wait_reason"])) if state == "idle" else None
    if pill == "waiting":
        d["state_class"] = d["state_label"] = d["pill_word"] = "waiting"
        d["rank"] = STATE_RANK["working"] + 0.25  # after `working`, before `idle`
    return pill


def _own_work_fields(d: dict[str, Any], s: Mapping[str, Any], pill: str | None, now: datetime) -> None:
    """An idle record drawn *working* while its own subagents or shells run."""
    # **working on its own** (§4.2 *Working on its own*, TD-734, TD-761): an `idle` session with a live
    # subagent or a live background shell (the view's `subagents_live`, `shells_live`) is drawn *working*,
    # whether or not a wait reads (*One order*, TD-1227), ranked and filtered with it, the unseen mark beside
    # it (TD-1228); idle in every payload. The ending joins the parts that are live, never *0 subagents*.
    shells = shells_of(s)
    d["own_work"] = d["own_slot"] = d["own_what"] = d["own_shell"] = ""
    if pill == "working" and (own := own_work(s)):
        parts, what = own
        d["own_work"] = " · ".join(["working", *parts])
        d["own_what"] = " and ".join(what) or "subagents"
        if "background shells" in what:
            age = _age(shells[0].get("since"), now)
            d["own_shell"] = shell_cmd(shells[0]) + (f" · {age}" if age else "")
        # the slot's ending names the oldest shell and its age (§4.2 *What it draws*); after a wait, the
        # counts alone, the command on the pill's hover (*One order*)
        d["own_slot"] = d["own_work"] + (f": {d['own_shell']}" if d["own_shell"] and not d["wait_reason"] else "")
        d["state_class"] = d["state_label"] = d["pill_word"] = "working"
        d["rank"] = STATE_RANK["working"]


def _restart_fields(d: dict[str, Any], s: Mapping[str, Any], seats: Mapping[str, str], now: datetime) -> None:
    """The *restarted* and *restart wanted* chips."""
    # design §4.5a **restart wanted** chip (§4.9a *A run that ends with work left*, TD-083): the
    # third ending — *my run is over and my lane is not*. Shaped exactly like `out_of_work` above,
    # and for the same reasons: fixed words, the `why` on hover because it is a sentence a card
    # cannot hold, and one malformed record costs that card its chip and not the grid.
    #
    # **`early` is carried, and it is the one thing the design did not have to say.** The home
    # marks a restart asked for inside `RESTART_EARLY` of the record's own start, and a controller
    # **does not act on it** — a run that was over before it began did not run out of context, unless
    # the home read it over its bound or it pushed work of its own (§4.9a, TD-1900). So
    # an early one must not read as an ordinary one: a person seeing the same chip would expect the
    # same thing to happen next, and nothing will. What made it early is the home's reading too
    # (§4.9a *Early is decided from the record*, TD-249 slice 6): `repeat`, the entry a run reported
    # again or left a third time, and `decided`, the words — nothing here reads a clock.
    # design §4.5a **restarted** chip (§6 *Keeping a team running*, TD-485, built by TD-487): where this
    # run came from — never on a seat, which ends and is filled by design
    d["restarted"] = (
        None
        if s.get("seat") or s.get("id") in seats
        else restarted_view(s.get("restarts"), now, ceiling=s.get("restart_ceiling"))
    )
    rw = s.get("restart_wanted")
    rw = rw if isinstance(rw, dict) else {}
    d["restart_wanted"] = (
        {
            "why": str(rw.get("why") or "").strip(),
            "age": _age(rw.get("at"), now),
            "early": bool(rw.get("early")),
            "repeat": str(rp.get("ref") or "") if isinstance(rp := rw.get("repeat"), dict) else "",
            "decided": str(rw.get("decided") or "").strip(),
            "at": str(rw.get("at")),  # the Inbox's restart row is keyed on it (§4.5a, TD-103)
        }
        if rw.get("at")
        else None
    )


def _said_fields(d: dict[str, Any], s: Mapping[str, Any], now: datetime) -> None:
    """The identity alarms, what it says it is doing, its title, and whether it is the person's own."""
    # design §4.8a (TD-077 step 2): the identity alarms kept on this record — requests that named
    # this session from somewhere it does not live. A **mark**, never a control: it says *a person
    # should look*, and what to do about it is a row in the Inbox. Shaped like the chips above, so
    # one malformed entry costs that card its mark and not the grid.
    d["alarms"] = alarm_view(s.get("identity_alarms"))
    d["alarm_note"] = alarm_note(d["alarms"])
    d["suspended_note"] = suspended_note(s.get("suspended"))
    # design §4.5a card **doing** line (§4.8, TD-074): what the session says it is doing, always with
    # its age — *says · 11m ago* — so a stale line reads as stale. Text a model wrote: shown, never
    # acted on, and escaped like everything else. `None` for a session that has said nothing, which
    # is what makes the slot fall back to the tail; shaped like the chip above, so one malformed
    # record costs that card its line and not the grid.
    doing = s.get("doing")
    doing = doing if isinstance(doing, dict) else {}
    text = str(doing.get("text") or "").strip() if isinstance(doing.get("text"), str) else ""
    d["doing"] = {"text": text, "at": str(doing.get("at") or ""), "age": _age(doing.get("at"), now)} if text else None
    # design §4.5a card / Focus header **title** (§4.3 `title()`, TD-074): the session's name as its
    # tool holds it, observed from the pane and cleaned there. Display only and always shown when
    # there is one — it is a name, not a status, so it is not a fallback for the `doing` line. Empty
    # for every adapter that gives none, which is what draws nothing.
    tool_title = s.get("title")
    d["title"] = tool_title.strip() if isinstance(tool_title, str) else ""
    # on a card only when it says something the name does not (TD-095): a team's members are
    # titled by their names, and the same word twice is noise. Focus shows it as before.
    d["title_shown"] = d["title"] if d["title"] != s.get("name") else ""
    # design §4.5 *The Focus screen's anatomy* (TD-156, Paul): a session is the person's **own** —
    # theirs to close — when it is interactive or carries no team badge; an unattended team member
    # runs itself and its team's Wind down or Start closes it, so Focus offers Close session as
    # the next act, and *ready to close ✓*, only on an own session, and folds its checklist away
    d["own"] = not s.get("team") or not s.get("unattended")


def _role_fields(
    d: dict[str, Any],
    s: Mapping[str, Any],
    fleet: list[dict[str, Any]] | None,
    icons: dict[tuple[str, str], tuple[str, str, str]] | None,
) -> None:
    """The role's badge: its picture and label, a pool backup's and an extra's place."""
    state = s["state"]
    # The role's icon (design §4.8 *Role presets*): resolved here from the role's *name* — nothing in
    # the core keys on a role (§9 invariant 9) and no icon is stored on the record. Without a map
    # (a caller that did not resolve one) the badge draws its word alone, as it always has.
    # the role badge (design §4.8 *The names*, TD-076): its picture and its **label** — what it
    # shows in place of the bare key. Resolved with the icon, off the render path; a view built
    # without `icons` still says the role, by its default label, never nothing.
    look = (icons or {}).get((str(s.get("repo") or ""), str(s.get("role") or "")))
    role = str(s.get("role") or "")
    d["role_icon"], d["role_label"], d["message_line"] = look or (
        "",
        repoconfig.default_label(role),
        str((repoconfig.PRESETS.get(role) or {}).get("message") or ""),
    )
    # §4.9b *A seat as an ordered pool*, *How it is drawn* (TD-1476): a live member after the first says it is a
    # backup, *fact-checker · backup for qa-ao-1*, from its `seat` field's `pool` (the first member's name) and
    # `rank`; on call its *on call · backup …* line says so instead, and the first member's badge is a seat's own
    d["pool_rank"] = mail.pool_rank(s.get("seat"))
    pool = str((s.get("seat") or {}).get("pool") or "").strip() if isinstance(s.get("seat"), dict) else ""
    if d["pool_rank"] > 1 and pool and not d["seat"]:
        d["role_label"] = f"{d['role_label'] or role} · backup for {pool}"
    # §4.9 *What the person sees* (td-max, TD-1548): a live extra's badge says its place among its line's extras,
    # *grinder · extra 1 of 3*, so it is told apart from the line its size keeps; a held one draws no card
    if state not in DEAD and (k := teamrun.extra_badge(s, fleet or [])):
        d["role_label"] = f"{d['role_label'] or role} · {k}"
    # §4.8 *A role says when to message it* (TD-171): the definition's line, drawn as text — the
    # composer's first line and the Message control's `title`; "" for a role without one


def _line_fields(d: dict[str, Any], s: Mapping[str, Any], fleet: list[dict[str, Any]] | None, now: datetime) -> None:
    """The card's lines and marks of when it stops or starts, what holds it and what it may do."""
    # design §6 / §4.5a: when this session stops, from the same formatter `ao status -v` uses, in
    # the host's local clock. Empty for every session nothing will stop, which is most of them.
    d["stop_note"] = stop_note(s)
    d["start_note"] = start_note(s)  # §6 *Start time*, §4.5a **starts** note (TD-152): a scheduled record's
    d["starting"] = starting(s, now)  # its start due, drawn as the wait from the record (§4.5 screen 6 rule 2, TD-1997)
    d["gated"] = gated_view(s.get("gated"))  # the usage gate's pause (§6, TD-100): a mark, never a state
    # §4.5a card **routed around** line (§4.9b, TD-1443): an `asks` seat the home reads unable says where its
    # questions go meanwhile; display only, gone once it is able. The why on hover.
    d["routed_to"] = mail.seat_routed_to_line(s.get("seat_routed_to") if s.get("seat_unable") else None)
    d["routed_why"] = str(s.get("seat_unable") or "")
    # §4.5a card **held** line (§6 rule 3, TD-1564): a seat its team's stop holds says what waits for its Start
    d["stop_held_line"] = stop_held_line(s, fleet or ())
    d["stop_held_title"] = stop_held_title(s, d["stop_held_line"])
    d["adapter_missing"] = adapter_missing(s)  # §4.5a **adapter not available** (TD-3443): a line, never the slot's
    # §4.5a **needs your OK** line (§4.3, TD-3613): not beside *adapter not available*, which wins
    d["ok_line"] = None if d["adapter_missing"] else unattended.card_line(s)
    d["brief_unsent"] = brief_unsent(s)  # §4.5a **brief not sent** (TD-339): the slot's and Focus's mark
    d["grants_all"] = list(GRANTS)
    # §4.3 *A record with no agent* (TD-665, built by TD-666): what is typed at it is a command line,
    # never a prompt — the host agent's `agent` on the view, never an adapter's name. A view built
    # without it (an older host, a test's record) is an agent's, as the host's own default is.
    d["agent"] = s.get("agent") is not False
    # §4.3 *Permissions: no channel* (TD-785): the view's `permission_channel`, True where a view lacks it
    d["permission_channel"] = s.get("permission_channel") is not False


def _mode_fields(d: dict[str, Any], s: Mapping[str, Any], now: datetime) -> None:
    """Take over, Hand back, Resume and the limit's controls, with what each confirms; after `_line_fields`."""
    # The Focus header's mode toggle, under the name of what it does (design §4.5a, TD-096): Take
    # over an unattended session; hand an interactive one back where there is someone to hand it
    # to — its `controllers` as written, or a team it did not get from the person's own start — and
    # otherwise just switch it (TD-1681): a session the person started in a team was taken from nobody.
    # A lead's member the person resumed keeps its `controllers`, and a team start's member stays
    # `supervised` through a Resume, so `by_person` false, which is how both still read Hand back.
    if not d["agent"]:
        # §4.5a *A record with no agent*: no mode toggle anywhere — a shell is the person's and stays
        # interactive (`set_mode` to unattended is refused for one)
        d["mode_act"] = d["mode_title"] = ""
    elif s.get("unattended"):
        d["mode_act"] = "Take over"
        d["mode_title"] = (
            "you are watching: the terminal is read-only. Take over switches this session to interactive "
            "and gives you the keyboard — its controllers and the policies leave it alone until you hand it back"
        )
    else:
        handed = s.get("controllers") or (s.get("team") and not s.get("by_person"))
        d["mode_act"] = "Hand back" if handed else "Switch to unattended"
        d["mode_title"] = (
            "switch this session to unattended: the terminal goes read-only, and its manager and the policies "
            "pick it up again. A stop time that passed while you held it is cleared; one still ahead stays"
        )
    # §4.5 *A taken-over member is marked* (TD-1568): the view's mark and the hover's three parts, which the page
    # joins — the lead, *<age> ago* from `taken_at` where it is set, the tail; the server draws the first title
    # and age with the card's own age helper, and the page's clock keeps both. `taken_line` is the join without
    # the tail, the compact card's last line.
    d["taken_over"] = bool(s.get("taken_over"))
    d["taken_lead"] = str(s.get("taken_lead") or "") if d["taken_over"] else ""
    d["taken_at"] = str(s.get("taken_at") or "") if d["taken_over"] else ""
    d["taken_tail"] = str(s.get("taken_tail") or "") if d["taken_over"] else ""
    taken_age = _age(d["taken_at"], now) if d["taken_at"] else ""
    d["taken_age"] = taken_age
    d["taken_line"] = " ".join(x for x in (d["taken_lead"], f"{taken_age} ago" if taken_age else "") if x)
    d["taken_hover"] = " ".join(x for x in (d["taken_line"], d["taken_tail"]) if x)
    # Take over on a member confirms first, wherever it is drawn (§4.5 *A taken-over member*, §4.5a *Focus: Take
    # over*, TD-1440): a record with a team or controllers that the person did not start by hand, since holding it
    # stops its doorbell. Empty on a non-member and on an interactive record: Hand back never confirms.
    member = bool(s.get("team") or s.get("controllers")) and not s.get("by_person")
    who = s.get("name") or s.get("id")
    d["mode_confirm"] = f"Take over {who}? {MEMBER_HOLD}" if d["agent"] and s.get("unattended") and member else ""
    # Resume on a member confirms too (§4.5 *Resume on a member confirms too*, §4.5a *Focus (exited / closed)*,
    # *Inbox row: restart*, *Inbox row: state*, TD-1494): a one-press Resume starts it attended, whatever mode it
    # ended in, so it asks first in the same words. `member_hold` is the shared sentences alone, which Reopen and
    # push appends to its own confirm.
    resumable = d["agent"] and bool(s.get("adapter_id")) and is_ended(s) and member
    d["resume_confirm"] = (
        f"Resume {who} attended? {MEMBER_HOLD} To resume it unattended, cancel and use Resume with changes… on its "
        "page, with Unattended ticked."
        if resumable
        else ""
    )
    d["member_hold"] = MEMBER_HOLD if resumable else ""
    # a `limited` record's two controls (§4.5a *card: Switch profile…*, *card: Wait*, §4.3 *The limit dialog*, TD-2841):
    # Switch profile… where the record holds its conversation id to resume, saying Resume's sentences on a member, since
    # the session it starts is attended; Wait only where the record names its reset — with none there is nothing to
    # wait until
    limited = d["agent"] and s.get("state") == "limited"
    d["switchable"] = bool(limited and s.get("adapter_id"))
    d["switch_hold"] = MEMBER_HOLD if d["switchable"] and member else ""
    d["wait_until"] = str(s.get("limited_reset") or "") if limited else ""
    # where the toggle is drawn (TD-964, TD-1408): Take over and Hand back share the acts line's one slot,
    # *Switch to unattended* alone is more ▾'s, and an ended record draws it nowhere (§4.5a *Focus: Take over*)
    if not d["mode_act"] or is_ended(s):
        d["mode_place"] = ""
    else:
        d["mode_place"] = "slot" if d["mode_act"] in ("Take over", "Hand back") else "menu"


def _membership_fields(
    d: dict[str, Any],
    s: Mapping[str, Any],
    fleet: list[dict[str, Any]] | None,
    repos: Mapping[str, Any] | None,
) -> None:
    """Who it is under and who is under it."""
    # Membership, both directions (design §4.8, §4.5a, TD-036 step 3). `controllers` is on the
    # record; `members` is derived across the records on every render and never stored — the same
    # rule `ao status -v` follows, so the page and the CLI cannot disagree. A controller whose
    # session is gone keeps its entry and shows as its bare id: §4.8 surfaces it rather than
    # silently releasing the worker.
    by_id = {o.get("id"): o for o in (fleet or [])}
    d["mode_line"] = mode_line(s, by_id)  # Focus's Session card *mode* row (§4.5 *A taken-over member*, TD-1439)
    # `controllers` stays exactly as the record has it — a list of ids, the same shape
    # `ao status --json` prints. The display form goes under its own name, so nothing downstream
    # has to know which of two shapes it was handed (review 2026-09-13).
    d["under"] = [
        {"id": c, "name": (by_id.get(c) or {}).get("name") or c, "gone": c not in by_id}
        for c in (s.get("controllers") or [])
    ]
    d["members"] = [
        {
            "id": o["id"],
            "name": o.get("name") or o["id"],
            "state": o.get("state"),
            "lane": ", ".join(o.get("lane") or []),
            "report": report_line(o, pr_marks(o, repos)),
        }
        for o in (fleet or [])
        if s.get("id") in (o.get("controllers") or [])
    ]
    # *under `<manager>`* is not drawn inside a team's own group when that manager is the only
    # controller (§4.5a, TD-095): the group says it. The card cannot know which group it is drawn
    # in, so it marks the chip and the stylesheet hides it there — a filtered grid still shows it.
    only = by_id.get(d["under"][0]["id"]) if len(d["under"]) == 1 else None
    d["under_is_manager"] = bool(
        only and s.get("team") and only.get("team") == s.get("team") and has_control(only.get("capabilities"))
    )
    d["holds_control"] = has_control(s.get("capabilities"))


def _closing_fields(
    d: dict[str, Any],
    s: Mapping[str, Any],
    fleet: list[dict[str, Any]] | None,
    fleet_known: bool,
    now: datetime,
) -> dict[str, str]:
    """Ready to close, and what a close did or would do; returns the fleet's `{id: name}`."""
    state = s["state"]
    shells = shells_of(s)
    # `fleet_known=False`: the caller asked for the fleet and did not get it. An empty members list
    # then means *unknown*, and Ready to close must not read it as *none* (review of PR #195).
    d["ready"] = ready_to_close(s, d["members"] if fleet_known else None, now=now) if d["agent"] else []
    # a record with no agent is closed without the checks (§4.5a *A record with no agent*): Close is
    # offered wherever it is drawn, and closing it kills the shell and reaps nothing
    d["ready_ok"] = (bool(d["ready"]) and all(ok for _, ok in d["ready"])) or not d["agent"]
    # §4.5 *What asks first* (TD-3440): an agent's close asks nothing; a shell's has no conversation to resume
    shell_ask = f"Close {s.get('name')}? The shell is killed; the directory is left as it is."
    d["close_confirm"] = "" if d["agent"] else shell_ask
    d["not_ready"] = [name for name, ok in d["ready"] if not ok]  # what *more ▾ → Close* says it waits on
    # §4.2 *A shell that never ends*, §4.5a *Close session* (TD-761): on the person's own session, a
    # checklist whose only failing row is a shell past `SHELL_WAIT` offers *more ▾ → Close*, its confirm
    # naming the shell. The page's gate alone: the Close RPC checks nothing of Ready to close.
    stale = shells and s.get("shells_live") is False and d["own"]
    d["shell_close"] = ""
    if stale and len(d["not_ready"]) == 1 and "background shell" in d["not_ready"][0]:
        age = _age(shells[0].get("since"), now)
        d["shell_close"] = f"Close kills: {shell_cmd(shells[0])}" + (f" · running {age}" if age else "")
    # §6 rule 4 (TD-103): nudged once in this idle stretch and still idle another twenty minutes
    # later — the host agent is done, and it is for a person or its manager to judge
    # `idle_open` on the record is that reading, the tick's (§6 rule 3, TD-259): the slot, the seat's
    # trigger and the Inbox row all draw from it, and the page derives nothing of its own.
    d["open_work"] = state == "idle" and isinstance(s.get("idle_open"), dict)
    # how long a closed card stays (§4.5 row 6, TD-266): said only where the reap's own clock is set
    # an unattended record's from the view's `forget_at` and `held` (§4.4 *What the card says*, TD-3026)
    d["closed_keep"] = keep_words(s, now)
    d["keep_line"] = keep_line(s, d["closed_keep"])
    # who closed it (§4.5 row 5 (b), TD-265): a session named by its name where the fleet holds it
    names = {str(o.get("id")): str(o.get("name") or "") for o in fleet or []}
    d["closer_text"] = closer_words(s, names)
    # what the close did with the worktree its start made (§4.1, TD-979): after the directory on the Session card
    d["worktree_line"] = worktree_words(s, card=True)
    d["reaped"] = bool(s.get("worktree_reaped_at")) and state == "closed"
    return names


def view(
    s: dict[str, Any],
    fleet: list[dict[str, Any]] | None = None,
    *,
    fleet_known: bool = True,
    icons: dict[tuple[str, str], tuple[str, str, str]] | None = None,
    seats: Mapping[str, str] | None = None,
    repos: Mapping[str, Any] | None = None,
    waits: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Everything a card or the Focus header needs, computed once. `fleet` is the other records,
    needed only for the membership directions (design §4.8): who controls this session, and — for
    a lead — which sessions it controls. Without it both come back empty, which is what a
    caller that has only one record should show. `seats` is the ids a team definition names as a
    seat, each with what would make it come (`teamrun.seat_ids`): without it, a seat with nobody in
    it is drawn as the `exited` it is. `waits` is `waits_of` the person inbox: without it, no card
    says what it waits on."""
    now = datetime.now(UTC)
    d = dict(s)
    state = s["state"]
    # `closed` is its own class since TD-095: it was `done`, drawn green, and on a card green now
    # means working and nothing else (design §4.5 *The card's anatomy*) — closed is over, and grey.
    d["state_class"] = STATE_CLASS.get(state, state)
    d["state_label"] = {"needs-you": "needs you", "closed": "closed"}.get(state, state)
    d["rank"] = STATE_RANK.get(state, 9)
    seats = seats or {}
    _presence_fields(d, s, fleet, seats, repos, now)
    _host_fields(d, s)
    _editor_fields(d, s)
    _where_fields(d, s)
    _model_fields(d, s)
    _prompt_fields(d, s)
    _report_fields(d, s, repos, now)
    pill = _waiting_fields(d, s, fleet, repos, waits)
    _own_work_fields(d, s, pill, now)
    _restart_fields(d, s, seats, now)
    _said_fields(d, s, now)
    _role_fields(d, s, fleet, icons)
    _line_fields(d, s, fleet, now)
    _mode_fields(d, s, now)
    _membership_fields(d, s, fleet, repos)
    names = _closing_fields(d, s, fleet, fleet_known, now)
    # the Focus Prompts card's sender (§4.5 *The Prompts card*, TD-977): a session's name as the Inbox's
    # `from_name` is made; `person`, `brief` and `system` are the page's words
    d["prompts"] = [
        {**p, "from_name": names.get(str(p.get("from")), "") or str(p.get("from") or "")}
        for p in s.get("prompts") or ()
        if isinstance(p, dict)
    ]
    # an exit, and how (§4.5 row 5 (b), TD-490): the record's `ended` in `ending.exit_words`' words
    d["exit_text"] = exit_words(s, names, now) if state == "exited" else ""
    # the ending with its time: the pill's hover where nothing outranks it, and always the Focus end banner's first line
    d["ending_text"] = ending_hover(s, names, now)
    d["pill_title"] = pill_title(d, d["ending_text"])
    # …and whether the ending banner guesses at the cause: only where the record does not name it (TD-964, TD-1405)
    d["ending_unnamed"] = ending_unnamed(s, names, now)
    d["slot"] = card_slot(d)
    d["next_act"] = next_act(d)
    return d


def pill_title(d: Mapping[str, Any], ending: str = "") -> str:
    """design §4.5a **state pill hover** (TD-490): what the state rests on, one text, the first that
    applies — an unreachable host's reason, a *waiting* pill's reason, a seat on call, the ending on
    `exited` and `closed` (row 5 (b)'s words and the time: both are the tick's own readings, never
    *guessed*), *guessed from the screen* on a `scraped` state, *reported by the tool* on a `hook` one,
    and on another state of the tick's own (`stalled?`) that the host agent observed it (§4.2). The
    card, the Inbox row and the Focus header draw this one text."""
    if d.get("host_note"):
        return str(d["host_note"])
    if d.get("state_class") == "waiting":
        return f"{d.get('wait_reason') or ''} — idle in every payload, on someone else’s move"
    if d.get("own_work"):
        said = f"{d['own_work']} — idle in every payload, its own {d.get('own_what') or 'subagents'} running"
        if d.get("wait_reason"):  # §4.2 *One order* (TD-1227): the wait after it, then the oldest shell
            said += f" · {d['wait_reason']}" + (f" · {d['own_shell']}" if d.get("own_shell") else "")
        return said
    if d.get("seat"):
        return "a seat on call: read from its record, not from a screen"
    if ending:
        return ending
    if d.get("scraped"):
        return "guessed from the screen"
    if d.get("confidence") == "tick":
        return "observed by the host agent, not reported by the tool"
    return "reported by the tool"


# The words for a mode change's control on the Session card's *mode* row (§4.5 *A taken-over member*, TD-1439)
MODE_VIA_WORDS = {
    "focus": "from Focus",
    "card": "from its card",
    "inbox": "from the Inbox",
    "cli": "by `ao mode`",
    "start": "from its start",
}


# what a view says of its mode, and what Focus draws from it (§4.5 *Focus watches*, TD-2444): the fields the mode
# switch's answer carries, so the pressing page draws the new mode at the answer however far its events stream runs
# behind; `mode_at` orders them. `own` and `shell_close` follow the mode, and Hand back clears a passed stop time.
# `AO.MODE_KEYS` is this list, and a test holds the two equal.
MODE_KEYS = (
    "unattended",
    "mode_at",
    "mode_by",
    "mode_via",
    "mode_act",
    "mode_title",
    "mode_place",
    "mode_confirm",
    "mode_line",
    "taken_over",
    "taken_lead",
    "taken_at",
    "taken_tail",
    "taken_age",
    "taken_line",
    "taken_hover",
    "own",
    "shell_close",
    "stop_note",
    "run_until",
)


def mode_part(v: Mapping[str, Any]) -> dict[str, Any]:
    """A view's mode fields alone (`MODE_KEYS`), as the mode switch's answer carries them."""
    return {k: v.get(k) for k in MODE_KEYS}


def mode_line(s: Mapping[str, Any], by_id: Mapping[Any, Mapping[str, Any]] | None = None) -> str:
    """Focus's Session card *mode* row (design §4.5 *A taken-over member*, §4.5a, TD-1439): the mode
    word and, on an agent's record, its stamp — *interactive since 14:02 · by you from Focus*; *by* the
    session's name for a session, nobody on a start (*unattended since 09:10 · from its start*), the
    control's words left out when none; *since before this was recorded* with no stamp. A record with
    no agent: the bare word."""
    word = "unattended" if s.get("unattended") else "interactive"
    if s.get("agent") is False:
        return word
    at = _clock(s.get("mode_at"))
    if not at:
        return f"{word} since before this was recorded"
    by = s.get("mode_by")
    who = ""
    if by == "person":
        who = "by you"
    elif by:
        who = f"by {(by_id or {}).get(by, {}).get('name') or by}"
    via = MODE_VIA_WORDS.get(str(s.get("mode_via") or ""), "")
    tail = " ".join(x for x in (who, via) if x)
    return f"{word} since {at}" + (f" · {tail}" if tail else "")


def adapter_missing(s: Mapping[str, Any]) -> dict[str, str] | None:
    """design §4.5a **adapter not available** line (§4.3 *An adapter this host does not have*, TD-3443): the record's
    host has not registered the adapter of its tool, so nothing there reads its screen — on a live card and an ended
    one, `adapter_missing_words`' sentence, what it means on hover. None while it has it."""
    text = adapter_missing_words(s)
    if not text:
        return None
    what = (
        "it cannot be started again there until the adapter is back"
        if is_ended(s)
        else "its state is the last one that was read, and the host agent types nothing into it and does not restart "
        "it until the adapter is back; its terminal works as ever"
    )
    return {"text": text, "full": f"{text}: {what} (design §4.3)"}


def brief_unsent(s: Mapping[str, Any]) -> dict[str, str] | None:
    """design §4.5a **brief not sent** (§4.1 *No prose in the argv*, TD-339): the host agent typed the
    brief at the composer `FIRST_PROMPT_TRIES` times and the composer did not take it, or no hook
    reached the record by `FIRST_PROMPT_BOUND` (TD-348) — *brief not sent · <reason>*, with the cure
    on hover. None while it is not so, and on an ended record."""
    err = s.get("first_prompt_error")
    if not err or is_ended(s):
        return None
    text = f"brief not sent · {err}"
    # §4.1 *A brief whose first hook is lost* (TD-348): no hook reached the record within the bound
    what = (
        "no hook reached this session within five minutes of its launch, so its brief was never sent"
        if err == "no hook since launch"
        else "the host agent typed this session's brief at its composer and the composer did not take it"
    )
    full = f"{text}: {what} — send it (Focus, or ao send); the mark goes with the next prompt"
    return {"text": text, "full": full}


def gated_view(raw: Any, now: datetime | None = None) -> dict[str, str] | None:
    """design §4.5a **paused · usage** mark (§6 *Usage gate*, TD-100 slice 3): the record's `gated`
    as the words a card's slot and the Focus header show — *paused · usage — grind week 75% ≥ 70%,
    line moves 14:00 · pause sent* — composed from the mark's own fields, never from anything the
    session said. None when there is no mark, or none this can read: one malformed record costs its
    card the mark and not the grid. A mark, not pressable; it goes when the resume send clears it."""
    if not isinstance(raw, dict):
        return None
    pct, line = raw.get("pct"), raw.get("line")
    if any(isinstance(n, bool) or not isinstance(n, int | float) for n in (pct, line)):
        return None  # a bool is an int to isinstance, and `True%` is no reading
    # under a team's reserve priority (§6, TD-146) the line is the team's, and the words say whose
    te = raw.get("team_extra") if isinstance(raw.get("team_extra"), dict) else {}
    n = te.get("n")
    team = f" ({te.get('team')} +{n})" if te.get("team") and isinstance(n, int) and not isinstance(n, bool) else ""
    text = f"paused · usage{team} — {gate_number(raw, now)}"
    # a flat reserve's line moves only at the reset, where the honest word is *resets* (§4.5a)
    if move := gate_move(raw, now):
        text += f", {move}"
    if raw.get("sent_at"):
        text += " · pause sent"
    since = _clock(raw.get("since"))
    full = (
        f"{text}. Paused by the usage gate{f' since {since}' if since else ''}: the profile crossed the line "
        "its reserve makes (design §6), so the session was asked to pause"
        + ("" if raw.get("sent_at") else " — the ask is not typed yet, it waits for a clear composer")
        + ". It resumes by itself when every window is back under its line; to go on now, Take over, "
        + (
            f"or lower the reserve with `ao gate`, or {te.get('team')}'s priority in settings.yml "
            f"(teams.{te.get('team')}.reserve — the line is the profile's less {n})."
            if team
            else "or lower the reserve with `ao gate`."
        )
    )
    return {"text": text, "full": full}


BRANCH_SHOWN = 34  # characters of row 3's branch a card shows before it shortens it in the middle


def git_head(git: Mapping[str, Any]) -> str:
    """The Focus Git card's summary before its counts (§4.5a *Focus side panel, Git card*, TD-1988): the branch;
    where `dir` is a linked worktree (`git.worktree`, its folder name) that is not the branch's name, *worktree
    <folder> · on branch <branch>*, and on a detached head there *worktree <folder> · detached at <sha>*. Read
    from the record, so a remote record's card draws it too; a main checkout's reads as before."""
    branch = str(git.get("branch") or "")
    wt = str(git.get("worktree") or "")
    if not wt:
        return branch
    if branch == "(detached)":
        oid = str(git.get("oid") or "")
        return f"worktree {wt} · " + (f"detached at {oid[:7]}" if oid else "detached")
    return branch if wt == branch else f"worktree {wt} · on branch {branch}"


def _middle(text: str, width: int) -> str:
    """`text` shortened in the middle to `width` characters, so both ends read — a branch is told
    apart by its prefix (`td095-`) and its end (`-rows`) alike. Whole when it fits."""
    if len(text) <= width:
        return text
    keep = width - 1
    return f"{text[: keep - keep // 2]}…{text[len(text) - keep // 2 :]}"


# design §4.5a team card **flow changed — Apply** (§4.9c *Switching*, TD-309): what the page read of each
# team's flow when it was last drawn — the flow it runs, by team, and the members whose records differ
# from it, by id, each `act` (`teamrun.differences`). Set by the app's `flow_views`, read by `flow_mark`
# on every card a delta draws, since a delta reads no plan (as `inbox.PULLS` is)
FLOWS: dict[str, str] = {}
FLOW_ACTS: dict[str, str] = {}
FLOW_RENAMES: dict[str, str] = {}  # a `rename`'s newcomer, by the old record's id (TD-703)
# §4.9c *A claim's chip is its stage* (TD-704): each team's current flow's stages as `repo_board.team_stages` reads
# them against the team's `repo` on this host — None where no flow is read (a node team, a read that failed, a flow
# that is not usable) — and each member difference's `what` lines by id, the stage-name gate's input. Set by the app's
# `flow_views` once per page load, off the loop, so a delta redraws the chips without a file read
FLOW_STAGES: dict[str, Any] = {}
FLOW_WHATS: dict[str, list[str]] = {}
NODE_RESTART = "flow changed — restarts when it next works or at the team's next Start"


def flow_mark(s: Mapping[str, Any], here: str = "") -> dict[str, str] | None:
    """A member's flow mark (design §4.5a *flow changed — Apply*, §4.9c *Switching*): *sits out under
    <flow>* on a member the flow sits out — winding down (`sit_out`) or closed for it (`closed_for:
    {why: sit_out}`), its card kept until Forget, unless the flow now starts it again — and *— close it
    yourself* on a person's session it would sit out, which nothing winds down; *flow changed* on a
    node member whose host is not answering, which Apply skips; and on an
    idle node member relaunched, which the tick does not restart, *flow changed — restarts when it
    next works or at the team's next Start*. A record the definition renamed reads *<old> → <new>:
    renamed*, one it dropped *removed from the definition* (§4.9 *A member renamed or removed*, TD-703).
    A run-only member whose run ended reads *run ended* (§4.9, TD-1166).
    None otherwise; a mark, never pressable."""
    flow = FLOWS.get(str(s.get("team") or "")) or "its flow"
    closed_for = s.get("closed_for") if isinstance(s.get("closed_for"), dict) else {}
    act = FLOW_ACTS.get(str(s.get("id") or ""))
    node = bool(here and s.get("host") and s.get("host") != here)
    if closed_for.get("why") == "run_ended":  # a run-only member (§4.9 *A member started from the form*, TD-1166)
        text = "run ended"
        why = "started for its team's run alone, so it does not come back — its card stays until Forget"
        return {"text": text, "full": f"{text}: {why}"}
    if (s.get("sit_out") or closed_for.get("why") == "sit_out") and act != "start":  # one the flow starts again: no
        text = f"sits out under {flow}"
        why = "the team's flow has no stage for its role — its card stays until Forget"
        return {"text": text, "full": f"{text}: {why}", "first": True}  # ahead of `doing`: winding down is what it does
    if act == "rename" and (to := FLOW_RENAMES.get(str(s.get("id") or ""))):
        text = f"{s.get('name')} → {to}: renamed"
        why = "the definition names it anew — Apply or Start on the team card"
        why += "; until then a start by the tick brings back the old name"
        return {"text": text, "full": f"{text}: {why}"}
    if act == "removed":
        text = "removed from the definition"
        why = "the definition names it nowhere — Apply or Start on the team card marks it sat out"
        why += "; its card stays until Forget"
        return {"text": text, "full": f"{text}: {why}"}
    if act == "left":
        text = f"sits out under {flow} — close it yourself"
        return {"text": text, "full": f"{text}: a person's session is never wound down by a switch (design §4.9c)"}
    if node and act and s.get("state") == "unreachable":  # Apply skipped it: its host was not answering
        why = f"its record differs from {flow} — Apply on the team card"
        return {"text": "flow changed", "full": f"flow changed: {why}"}
    if node and s.get("relaunch") and s.get("state") == "idle":
        return {"text": NODE_RESTART, "full": f"{NODE_RESTART}: the tick does not restart a member on a node"}
    return None


# how long past its `start_at` a scheduled record is drawn as starting: the tick, every 2 s, starts it well inside it
STARTING_FOR = timedelta(seconds=20)


def starting(s: Mapping[str, Any], now: datetime) -> bool:
    """A scheduled record whose start is due (§4.5 screen 6 rule 2 *A press with no row*, screen 12 *Start
    session*, TD-1997): `scheduled`, its `start_at` at most 20 s past and no `restart_ceiling` set (the tick skips a
    ceilinged record). Its Focus page draws Start now *starting…* and its time badge off, and looks every 2 s, so the
    wait is drawn from the record, never from the browser; 20 s on with the record still scheduled, it is pressable."""
    if s.get("state") != "scheduled" or s.get("restart_ceiling") or not s.get("start_at"):
        return False
    at = instant(s["start_at"])
    return at is not None and at <= now <= at + STARTING_FOR


def restarted_view(restarts: Any, now: datetime, ceiling: Any = None) -> dict[str, str] | None:
    """The **restarted** chip (design §4.5a, TD-485, TD-487): the `restarts` entries younger than
    `RESTART_WINDOW` whose `why` is a restart — every one but `start`, a scheduled start's own create,
    and `fill`, a seat's. `text` is the Focus header's, *restarted ·* and the newest entry in
    `ending.restart_words`' words, as `ao status -v` says it; `short` the card's, the why's words alone
    (*restarted · cache lapsed*); `hover` every entry in the window, newest first, in the full words
    with its age, and the count toward the ceiling by the ceiling's own rule (*2 of 3 in 2 h*); `until`
    when the window passes the newest entry, so the chip and the ceiling keep one clock. None when no
    entry is one; a malformed entry is passed over. Where an entry in the window carries `pushed`, or the
    record's `ceiling` is a `why: pushed` mark, the count toward `RESTART_PUSHED_CEILING` stands beside it
    (*0 of 3 · 6 of 6 pushed in 2 h*, design §4.9a *A pushed commit is new work*, TD-1900)."""
    entries = [r for r in restarts if isinstance(r, dict)] if isinstance(restarts, list) else []
    window = []
    for r in entries:
        at = instant(r.get("at"))
        if at is not None and now - at < RESTART_WINDOW and r.get("why") not in ("start", "fill"):
            window.append((at, r))
    if not window:
        return None
    window.sort(key=lambda p: p[0], reverse=True)
    newest = window[0][1]
    short = "cache lapsed" if newest.get("why") == "cache" else str(newest.get("why") or "") or "restarted"
    hours = round(RESTART_WINDOW.total_seconds() / 3600)
    lines = [f"{restart_words(r)}, {_age(r.get('at'), now)} ago" for _, r in window]
    pushes: int | None = None
    try:
        counted = len(_counted(entries, now))
        if any(r.get("pushed") for _, r in window) or (isinstance(ceiling, dict) and ceiling.get("why") == "pushed"):
            pushes = len(_counted(entries, now, pushed=True))
    except (TypeError, ValueError, AttributeError):  # a malformed `done`: this card's count, not the grid
        counted = len(window)
    if pushes is None:
        lines.append(f"{counted} of {RESTART_CEILING} in {hours} h")
    else:
        lines.append(f"{counted} of {RESTART_CEILING} · {pushes} of {RESTART_PUSHED_CEILING} pushed in {hours} h")
    return {
        "short": f"restarted · {short}",
        "text": f"restarted · {restart_words(newest)}",
        "hover": "\n".join(lines),
        "until": (window[0][0] + RESTART_WINDOW).isoformat(),  # the page hides it then, delta or not
    }


def brief_changed_view(bc: Any) -> dict[str, str] | None:
    """Design §4.5a **brief changed** chip (§6 rule 7, TD-217): the fixed words, and on hover the
    files that changed by name and when — paths the home read, nothing a session wrote. A mark,
    never pressable, and not a state; a malformed field costs the chip and not the grid."""
    if not isinstance(bc, dict) or not bc.get("at"):
        return None
    at = instant(bc["at"])
    when = at.astimezone().strftime("%Y-%m-%d %H:%M") if at else "?"
    paths = bc.get("paths") if isinstance(bc.get("paths"), list) else []
    names = ", ".join(Path(str(p)).name for p in paths) or "its files"
    return {
        "text": "brief changed",
        "full": (
            f"brief changed — {names} · changed {when}: a file its brief was made from reads otherwise as "
            "merged; it takes the new brief when it is next started (design §6 rule 7)"
        ),
    }


def waits_of(entries: Any) -> dict[str, list[dict[str, Any]]]:
    """What each sender waits on, read from the person inbox the page holds (design §4.5a **waiting**
    mark, TD-274): `work.waiting_of`'s `{id, ref, bound}` per question, keyed by the entry's sender,
    each with `text`, the question's first paragraph, for the hover — the page's own read, since the
    home's `host` reading carries no question's text (§4.9a)."""
    es = [e for e in entries if isinstance(e, Mapping)] if isinstance(entries, list) else []
    texts = {e.get("id"): str(e.get("text") or "").strip().split("\n\n")[0].strip() for e in es}
    out = work.waiting_of(es)
    for qs in out.values():
        for q in qs:
            q["text"] = texts.get(q["id"]) or ""
    return out


def review_wait(
    s: Mapping[str, Any], fleet: Collection[Mapping[str, Any]] | None, repos: Mapping[str, Any] | None
) -> str:
    """What a claim of the record waits on in review (§4.2 *Waiting*, TD-734): *review #1302 with the
    techlead* while a seat's `prs_waiting.asks` holds this record's ask for a `claimed` entry's PR —
    its own `pr`, the tick's `review_pr`, or else an open PR whose head branch names the reference,
    the *review* phase's reading (`org.motion_rows`) — that the repo reading holds open, the seat
    named by its role. A bare open PR no reader holds is no wait: the author's next move is its own,
    so "" — as with no reading: never guessed."""
    want = str(resolved(s.get("repo") or "")) if s.get("repo") else None
    # the record's repo's reading, `pr_marks`' lookup
    r = next((r for root, r in (repos or {}).items() if want and str(resolved(root)) == want), None)
    opened = [
        p for p in ((r if isinstance(r, dict) else {}).get("prs") or {}).get("open") or [] if isinstance(p, Mapping)
    ]
    numbers = {p["number"] for p in opened if isinstance(p.get("number"), int)}
    by_branch: dict[str, int] = {}
    for p in opened:
        name = (r or {}).get("name") if isinstance(r, dict) else None
        ref = branch_ref(p.get("branch"), entryid.prefixes_of(name), entryid.held_of(name))
        if isinstance(p.get("number"), int) and ref:
            by_branch.setdefault(ref, p["number"])
    pr = None
    for p in s.get("progress") or ():
        if not isinstance(p, Mapping) or p.get("status") != "claimed":
            continue
        got = p.get("pr") or p.get("review_pr") or by_branch.get(str(p.get("ref") or ""))
        if isinstance(got, int) and got in numbers:
            pr = got
    if pr is None:
        return ""
    me = str(s.get("id") or "")
    for o in fleet or ():
        w = o.get("prs_waiting")
        for a in (w.get("asks") or ()) if isinstance(w, Mapping) else ():
            if isinstance(a, Mapping) and a.get("pr") == pr and naming.split_address(str(a.get("from")))[0] == me:
                return f"review #{pr} with the {o.get('role') or o.get('name') or 'reader'}"
    return ""


def waiting_view(questions: Any) -> dict[str, str] | None:
    """The **waiting** mark (§4.5a, TD-274) as the slot and the Focus chip draw it: `ending.waiting_words`
    for the text, and on hover the sooner question's first paragraph. None when it waits on nothing."""
    words = waiting_words(questions)
    if not words:
        return None
    first = next((q for q in questions if isinstance(q, Mapping) and q.get("ref")), {})
    asked = str(first.get("text") or "")
    return {"text": words, "full": f"{words} — {asked}" if asked else words}


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""


def _declared(d: dict[str, Any]) -> tuple[str, str] | None:
    """A declaration (§4.9a) as the slot says it, `(text, hover)`: the fixed words, what it waits on
    where it waits (§4.5a **waiting**), then the first line of its reason; the whole reason and when
    it was said are the hover — a card holds one clock."""
    said = d["out_of_work"] or d["restart_wanted"]
    if not said:
        return None
    words = "out of work" if d["out_of_work"] else "restart wanted"
    if not d["out_of_work"] and said["early"]:
        words += (f" · repeats {said['repeat']}" if said["repeat"] else " · early") + " — for a person"
    why = said["why"]
    # what it waits on follows the fixed words, before the reason a card cuts (§4.5a **waiting**, TD-274)
    w = d.get("waiting")
    text = words + (f" · {w['text']}" if w else "") + (f" — {_first_line(why)}" if why else "")
    when = f" {said['age']} ago" if said["age"] else ""
    full = f"{words}{when} — {why or 'no reason recorded'}"
    if not d["out_of_work"] and said["early"]:
        full += f" — {said['decided'] or 'early'}, so a controller does not act on it (design §4.9a)"
    if w:
        full += f" · {w['full']}"
    return text, full


def seat_occupant(occupants: list[str], fleet: Collection[Mapping[str, Any]], now: datetime) -> str:
    """The New session form's words for a checkout a seat holds (§4.5a *New session: directory field →
    occupancy: a seat*, TD-387), or "": *techlead-ao-1 holds it (a seat, working · TD-299)* when the
    first holder the occupancy check names that is a seat — `<id> (<state>)`, `<id>@<host>` for a container node's —
    is a record the fleet holds with a `seat`, its claim the newest unexpired declared one. Display only."""
    seats = {str(r.get("id")): r for r in fleet if isinstance(r, Mapping) and isinstance(r.get("seat"), dict)}
    for o in occupants:
        sid, _, rest = str(o).partition(" ")
        if (rec := seats.get(sid.split("@", 1)[0])) is not None:
            break
    else:
        return ""
    state = rest.strip("()") or str(rec.get("state") or "")
    claims = [
        p
        for p in rec.get("progress") or ()
        if isinstance(p, Mapping) and p.get("status") == "claimed" and (p.get("source") or "declared") == "declared"
    ]
    live = [p for p in claims if (at := instant(p.get("at"))) is not None and now - at < mail.LEASE_TTL]
    claim = max(live, key=lambda p: str(p.get("at") or ""), default=None)
    what = f"a seat, {state}" + (f" · {claim['ref']}" if claim and claim.get("ref") else "")
    return f"{rec.get('name') or sid} holds it ({what})"


def _slot_stopped(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """What needs a person or explains a stop."""
    state, pend = d["state"], d["pending"]
    ptext = str(pend.get("text") or "")
    kind, text, full = "", "", ""
    if state == "needs-you" and pend:
        # a hook permission says its tool and command; a question says that it is one
        kind = "needs"
        text = ptext if pend.get("kind") == "permission" else f"{pend.get('kind')}: {ptext}"
        text += terminal_only(d)
        if held := d.get("held"):  # the subagent's line rides under the text; the hover says both (TD-950)
            full = f"{text} — {held_words(held)}"
    elif state == "unreachable" and pend and pend.get("host_unreachable"):
        # design §4.4a "Permission prompts follow the same line": the waiter is on the node
        kind, text = "needs", f"{pend.get('kind')}: {ptext} — answer it at {d['host']}"
    elif state == "limited" and pend:
        kind, text = "lim", ptext
    elif state == "stalled?" and pend:
        # design §4.2: "a `stalled?` that can say why" — a screen rule's note (TD-032)
        kind, text = "needs", ptext
    elif state == "unreachable" and d["host_note"]:
        text = d["host_note"]
    elif d.get("gated"):
        # the usage gate's pause explains a stop (§4.5a **paused · usage**, TD-100); it waits behind
        # a permission, a question, a limit or a stall above, which are a person's to answer
        kind, text, full = "lim", d["gated"]["text"], d["gated"]["full"]
    elif d.get("brief_unsent"):
        # §4.5a **brief not sent** (§4.1 *No prose in the argv*, TD-339): live and idle with nothing to
        # do, amber as the design words it — the needs family's colour, never its ring
        kind, text, full = "needs", d["brief_unsent"]["text"], d["brief_unsent"]["full"]
    else:
        return None
    return kind, text, full


def _slot_ceiling(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """A brief lost twice, or a seat at its restart or fill ceiling."""
    state = d["state"]
    kind, text, full = "", "", ""
    if (
        isinstance(d.get("restart_ceiling"), dict)
        and d["restart_ceiling"].get("why") == "lost-brief"
        and (d.get("seat") or state == "exited")
    ):
        # a second lost brief (§4.1 *A launch whose hook never comes is recovered*, TD-720): no count
        kind, text = "bad", "brief lost twice"
        full = (
            f"{text}: no hook reached it at its launch, nor after the host agent relaunched it once "
            "(design §4.1) — it is yours now: send it its brief, Resume it, or Forget it"
        )
    elif d.get("seat") and isinstance(d.get("restart_ceiling"), dict) and d["restart_ceiling"].get("why") != "fill":
        # a seat's lost-brief replays count in `RESTART_CEILING` and are no fill (§4.1, TD-720): the
        # restart ceiling's words, as the Inbox row reads a ceiling with no `why`
        n = d["restart_ceiling"].get("count")
        kind, text = "bad", f"restarts exhausted · {n if isinstance(n, int) else '?'} in 2 h"
        full = (
            f"{text}: the host agent relaunched this seat up to its ceiling (design §6) — it is yours now: "
            "Resume it, or Forget it"
        )
    elif d.get("seat") and isinstance(d.get("restart_ceiling"), dict):
        # §6 rule 3's fill ceiling (TD-103): the seats sharing its controller were filled 25 times
        # in the hour, and this one's fill tripped it — an ending, as the crash ceiling's is
        # (TD-1422): a plain mark lapses after the hour, a held second trip is the person's
        kind, text = "bad", fill_words(d["restart_ceiling"])
        if d["restart_ceiling"].get("held"):
            full = (
                f"{text}: the host agent filled this seat and the ones beside it as often as it will, twice running "
                "(design §6) — it is yours now: Restart it from its Inbox row or `ao restart`, Resume it, "
                "or Forget it"
            )
        else:
            full = (
                f"{text}: the host agent filled this seat and the ones beside it as often as it will this hour "
                "(design §6) — the host agent fills it again after the hour, when it is due"
            )
    else:
        return None
    return kind, text, full


def _slot_seat(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """A seat with nobody in it: why it is off, or what would make it come."""
    kind, text, full = "", "", ""
    if d.get("seat") and d.get("seat_off"):
        # a switch-made sweep seat while the switch or its repo is off (§4.9b, TD-1091): never due
        text = d["seat_off"]
        full = f"{text}: nothing fills it while it is off, and its team's next start writes no seat (design §4.9b)"
    elif d.get("seat"):
        # what would make it come (§4.5): the techlead's trigger is a question landing (§4.9b)
        # (§4.9b) — or a seat's own trigger: after n PRs, every so often (TD-098)
        text = f"on call — {d.get('seat_when') or 'comes on the next question'}"
        if d.get("pool_rank", 0) > 1 and d.get("seat_when"):
            # a pool's backup (§4.9b *How it is drawn*, TD-1476): *on call · backup 1 of 1 — comes when qa-ao-1
            # cannot answer*, the words after `on call · ` whole from the team's when-words
            text = f"on call · {d['seat_when']}"
            full = (
                f"{text}: a question its pool routes to it fills the seat, and it ends again once it has answered "
                "(design §4.9b)"
            )
        elif d.get("seat_when") == MANAGER_WHEN:
            # a manager on call (§4.9, §6 rule 3's `team` trigger, TD-259)
            full = (
                f"{text}: a question to it, a member's permission, a stalled member or one idle with its work "
                "open fills the seat, and it ends again once it has acted (design §6)"
            )
        elif not d.get("seat_when") or d["seat_when"] == "comes on the next question":
            full = f"{text}: a question to it fills the seat, and it ends again once it has answered (design §4.9b)"
        else:
            full = f"{text}: the host agent fills the seat when that comes due, and it ends once it has run (§6)"
    else:
        return None
    return kind, text, full


def _slot_ended(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """An ending: restarts exhausted, exited, or closed."""
    state = d["state"]
    kind, text, full = "", "", ""
    if state == "exited" and isinstance(d.get("restart_ceiling"), dict):
        # an ending (§4.5 row 5 (b), §6 *Keeping a team running* rule 1, TD-103): the tick restarted
        # it as often as it will, and the session is a person's now
        n = d["restart_ceiling"].get("count")
        kind, text = "bad", f"restarts exhausted · {n if isinstance(n, int) else '?'} in 2 h"
        full = (
            f"{text}: it exited on its own each time and the host agent restarted it, up to its ceiling "
            "(design §6) — it is yours now: Resume it, or Forget it"
        )
        if d["restart_ceiling"].get("why") == "pushed":  # the pushed restarts' own ceiling (§4.9a, TD-1900)
            text = pushed_ceiling_words(n)
            full = f"{text} (design §4.9a) — it is yours now: Resume it, or Forget it"
    elif state in DEAD:
        if state == "exited":
            # an exit, and how (TD-490): `ending.exit_words`, and the time on hover as the pill says it
            ended = d.get("ended") if isinstance(d.get("ended"), dict) else {}
            code = ended.get("code") if ended else d.get("exit_code")
            kind, text = ("bad" if code else ""), d.get("exit_text") or "exited"
            full = d.get("pill_title") if str(d.get("pill_title") or "").startswith(text) else text
        else:
            # who closed it (§4.5 row 5 (b), TD-265): the record's closer in `ending.closer_words`' words
            kind, text = "ok", d["closer_text"]
            full = f"{text} at {d['closed_at']} · {d['closed_keep']}" if d.get("closed_at") else text
            if text == "closed":
                full += f" — {NO_CLOSER}"
            if fm := d.get("flow_mark"):  # *sits out under <flow>*: the card stays until Forget (§4.5a)
                text, full = fm["text"], f"{fm['full']} · {full}"
        if said := _declared(d):
            # a record that declared keeps the declaration after its ending: it is what explains it
            text, full = f"{text} — {said[0]}", f"{full} — {said[1]}"
        elif w := d.get("waiting"):  # what it waits on, where it declared nothing (§4.5a **waiting**, TD-274)
            text, full = f"{text} · {w['text']}", f"{full} · {w['full']}"
    else:
        return None
    return kind, text, full


def _slot_declared(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """What it declared, or what it waits on."""
    kind, text, full = "", "", ""
    if said := _declared(d):
        text, full = said
    elif d.get("waiting"):
        # alone, on a session that declared nothing: still an ending's place, row 5 (b)
        text, full = d["waiting"]["text"], d["waiting"]["full"]
        if own := d.get("own_slot"):  # §4.2 *One order* (TD-1227): the wait leads, its own work after
            text, full = f"{text} · {own}", f"{full} · {own}"
    elif d.get("review_wait"):
        # the *waiting* pill's reason (§4.2 *Waiting*, TD-734): a reader holds its ask for its claim's PR
        text = f"waiting · {d['review_wait']}"
        full = (
            f"{text}: the reader holds its ask for its claim's pull request — idle on someone else's move (design §4.2)"
        )
        if own := d.get("own_slot"):
            what = d.get("own_what") or "subagents"
            full = f"{text}: the reader holds its ask for its claim's pull request, and its own {what} run — {own}"
            text = f"{text} · {own}"
    else:
        return None
    return kind, text, full


def _slot_busy(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """Its own work, open work, the flow's and the brief's marks, what it says it is doing."""
    kind, text, full = "", "", ""
    if d.get("own_work"):
        # §4.2 *Working on its own* (TD-734, TD-761): its turn ended, its own subagents or shells still run
        text = d.get("own_slot") or d["own_work"]
        what = d.get("own_what") or "subagents"
        full = f"{text}: its turn ended and its own {what} are running — idle in every payload (design §4.2)"
    elif d.get("open_work"):
        kind, text = "lim", "idle · open work"
        full = (
            "idle with its work open: the host agent nudged it once, twenty minutes into this stretch, and it "
            "is still idle — yours or its manager's to judge (design §6)"
        )
    elif (d.get("flow_mark") or {}).get("first"):
        # winding down for a switch (§4.5a **flow changed — Apply**, TD-309): what it is doing now is that
        text, full = d["flow_mark"]["text"], d["flow_mark"]["full"]
    elif d["doing"]:
        kind, text = "doing", d["doing"]["text"]
    elif d.get("flow_mark"):
        # the flow's other marks (TD-309): a mark, not a state, so only where no `doing` line stands
        text, full = d["flow_mark"]["text"], d["flow_mark"]["full"]
    elif d.get("brief_changed"):
        # rule 7's mark (§4.5a **brief changed**, TD-217): not an ending — it stands on a working member
        # — so it takes the slot only where no `doing` line does, in place of the tail
        text, full = d["brief_changed"]["text"], d["brief_changed"]["full"]
    else:
        return None
    return kind, text, full


def _slot_tail(d: dict[str, Any]) -> tuple[str, str, str] | None:
    """Its last output, which every card has."""
    state = d["state"]
    kind, text, full = "", "", ""
    if state in ("working", "stalled?"):
        # the pane's last two lines, as they stand — for a shell or a command run that is the work
        tail = [str(line) for line in (d.get("tail") or [])[-2:] if str(line).strip()]
        kind, text = "tail", "\n".join(tail) or "at prompt"
    else:
        tail_last = (d.get("tail") or [""])[-1]
        text = f"last: {tail_last}" if tail_last else "at prompt"
    return kind, text, full


def _slot_caption(d: dict[str, Any], kind: str) -> tuple[str, str]:
    """The slot's caption and its class."""
    state = d["state"]
    caption, ccls = "", ""
    if state == "needs-you" and answerable(d):
        caption, ccls = "via hook", "countdown"  # the page's clock fills in the time left
    elif d.get("seat"):
        # never *ready to close ✓*: a seat is not closed while the definition names it (§4.5)
        # *last ran* for a seat with a trigger: it runs its brief rather than answering (§4.5, TD-098)
        came = "last came" if d.get("seat_when") in ("", "comes on the next question", MANAGER_WHEN) else "last ran"
        caption = came + (f" · {d['came_age']} ago" if d.get("came_age") else "")
    elif d["ready_ok"] and d.get("agent", True) and not d.get("taken_over"):
        # never on a taken-over member (§4.5 *A taken-over member is marked*, TD-1568): it is handed back, not closed
        caption, ccls = "ready to close ✓", "ready"
    elif kind == "doing":
        caption = "says" + (f" · {d['doing']['age']} ago" if d["doing"]["age"] else "")
    return caption, ccls


def card_slot(d: dict[str, Any]) -> dict[str, Any]:
    """The card's slot (design §4.5 *The card's anatomy*, row 5; §4.5a **doing**, TD-095): **one
    text, the first that applies**, and a caption. (a) what needs a person or explains a stop, (b)
    an ending — exited, closed, or a declaration — (c) what the session says it is doing, then the
    *brief changed* mark where it says nothing, (d) its last output. The caption: the time a pending
    answer has left, else *ready to close ✓* whenever the checklist passes, else *says · age* under a
    `doing` line. `text` is a session's or a tool's
    words: escaped by the template, shown, never a control.

    `kind` picks the rule's colour (`needs`, `lim`, `bad`, `ok`, `doing`, `tail`, or "") and `full`
    is the hover; a working pane's two lines keep their line break (`tail`)."""
    kind, text, full = (
        _slot_stopped(d)
        or _slot_ceiling(d)
        or _slot_seat(d)
        or _slot_ended(d)
        or _slot_declared(d)
        or _slot_busy(d)
        or _slot_tail(d)
    )
    caption, ccls = _slot_caption(d, kind)
    return {"kind": kind, "text": text, "full": full or text, "caption": caption, "ccls": ccls}


def answerable(v: Mapping[str, Any]) -> bool:
    """A pending permission **Allow / Deny** answers (§4.5a): the hook gave something to answer
    (`tool_use_id`) and the tool has a permission channel (§4.3 `permission_channel`, TD-785)."""
    pend = v.get("pending") if isinstance(v.get("pending"), dict) else {}
    return (
        pend.get("kind") == "permission" and bool(pend.get("tool_use_id")) and v.get("permission_channel") is not False
    )


def subagent_held(pend: Mapping[str, Any] | None) -> dict[str, str] | None:
    """A subagent's prompt (§4.2 *A subagent's dialog is held back*, §4.5a **Allow / Deny**, TD-950):
    `name`, the name it is shown by, and `deadline` while the pane draws nothing for it (`pane_held`),
    "" after the fall-through; None for a main-thread prompt, which draws as it did."""
    if not isinstance(pend, Mapping) or not pend.get("subagent_name"):
        return None
    deadline = str(pend.get("deadline") or "") if pend.get("pane_held") else ""
    return {"name": str(pend["subagent_name"]), "deadline": deadline}


def prompt_line(p: Mapping[str, Any], rec: Mapping[str, Any]) -> dict[str, Any]:
    """One open prompt as its own line (§4.2 *Every entry is answerable where it is drawn*, TD-950): its
    text, the call its **Allow** / **Deny** name (`call`, answerable where the hook gave one and the
    tool has a permission channel), and its subagent's line; a question's answer is Focus."""
    v = {"pending": p, "permission_channel": rec.get("permission_channel")}
    text = str(p.get("text") or "")
    return {
        "kind": str(p.get("kind") or ""),
        "text": (text if p.get("kind") == "permission" else f"{p.get('kind')}: {text}") + terminal_only(v),
        "call": str(p.get("tool_use_id") or ""),
        "answerable": answerable(v),
        "deadline": str(p.get("deadline") or ""),
        "held": subagent_held(p),
    }


def held_words(held: Mapping[str, str] | None, until: str = "") -> str:
    """The subagent line in plain words (§4.5a **Allow / Deny**): *from the <name> subagent*, and while
    the pane is held *· the pane shows nothing until <until>* — `until` the deadline in the reader's
    clock, else the stored instant. A page draws the deadline itself, through `.localtime`."""
    if not held:
        return ""
    words = f"from the {held['name']} subagent"
    if held.get("deadline"):
        words += f" · the pane shows nothing until {until or held['deadline']}"
    return words


def terminal_only(v: Mapping[str, Any]) -> str:
    """What a permission only the terminal answers adds to its text (§4.3 *Permissions: no channel*,
    §4.5a **Allow / Deny**, TD-785): *answer it in the terminal*, drawn beside the Focus link in place
    of the buttons; "" for every other pending."""
    pend = v.get("pending") if isinstance(v.get("pending"), dict) else {}
    if pend.get("kind") == "permission" and v.get("permission_channel") is False:
        return " — answer it in the terminal"
    return ""


def closed_keep() -> str:
    """*forgotten by itself a day after the close* — the fixed words of a closed card's hover and the
    Details banner (§4.5 row 6, TD-266), the day read from `CLOSED_KEEP`, the reap's one source."""
    days = CLOSED_KEEP / timedelta(days=1)
    span = "a day" if days == 1 else f"{days:g} days"
    return f"forgotten by itself {span} after the close"


# a hold's words, by its name in the view's `held` (§4.4 *What the card says*, TD-3026)
HOLD_WORDS = {
    "stage": "a stage holds it",
    "seat": "its seat is set up",
    "close": "a stage pass has yet to close it",
    "unread": "its team's records cannot be read",
    "work": "it has work left",
    "git": "its work has not been read",
    "worktree": "its worktree is kept",
}


def keep_words(s: Mapping[str, Any], now: datetime) -> str:
    """When an ended record goes by itself, said where the card says it ended (§4.5 row 6, §4.4 *What the card
    says*, TD-3026): an unattended record's view carries `forget_at`, and `held` while a hold keeps it; *kept while*
    and the hold's words, with the day's bound on a closed one; else *forgotten by itself at <forget_at>*, or *in a
    minute or two* once that has passed. A record that carries neither keeps the closed card's day (`closed_keep`),
    said only where the reap's own clock is set; "" for an exited one, which no reconcile forgets."""
    state = s.get("state")
    if state not in DEAD:
        return ""
    held, at = s.get("held"), instant(s.get("forget_at"))
    closed = instant(s.get("closed_at")) if state == "closed" else None
    if held:
        words = f"kept while {HOLD_WORDS.get(str(held), str(held))}"
        if closed is not None:
            words += f" · forgotten by itself by {_clock((closed + CLOSED_KEEP).isoformat())} at the latest"
        return words
    if at is not None:
        return "forgotten by itself " + (f"at {_clock(s['forget_at'])}" if at > now else "in a minute or two")
    return closed_keep() if closed is not None else ""


# what outlives the record (§4.5 *The Focus screen's anatomy* item 3, §4.6 *Run-log retention*; TD-3185)
LOG_STAYS = "its run log stays on its host after that, until the disk sweep takes it."


def keep_line(s: Mapping[str, Any], words: str) -> str:
    """The Details banner's **i** paragraph on how long the record stays (§4.5 *The Focus screen's anatomy* item 3,
    TD-964, TD-3026): the record's own words where its view carries them, else the closed record's day."""
    if words and (s.get("held") or s.get("forget_at")):
        return f"This record is {words}; {LOG_STAYS}"
    return f"A closed record is {closed_keep()}; {LOG_STAYS}"


def next_act(d: dict[str, Any]) -> str:
    """The foot's first button, by state (design §4.5 *The card's anatomy*, row 6, TD-095): what a
    person would press next. `allow` (with Deny beside it) for a hook permission; `forget` for an
    exited or a closed session, ready to close or not — there is no process left to close (TD-266);
    `close` for an idle session the checklist passes **when it is the person's own** (§4.5 *Whose session it is*,
    TD-156: an unattended team member is closed by its team, and its Close stays in *more ▾*);
    `details` when the pane is gone; else `focus`. A `limited` session that holds its conversation id → `switch`:
    **Switch profile…**, and **Wait** beside it where it names its reset (TD-2841); one with none falls to Focus. A seat
    on call (TD-097) → `message`: asking it is how it comes, and it is never Forget or Close session."""
    state = d["state"]
    if state == "needs-you" and answerable(d):
        return "allow"
    if state == "limited" and d.get("switchable"):
        return "switch"
    if d.get("seat"):
        return "message"
    if state in DEAD:
        return "forget"  # nothing is left to close on either (TD-266)
    if state == "idle" and d["ready_ok"] and d.get("own", True):
        return "close"
    if d.get("pane") is False:
        return "details"
    return "focus"


SHELL_CMD_CUT = 32  # characters of a shell's `cmd` a row, a slot or a confirm draws before *…*


def shell_cmd(sh: Mapping[str, Any]) -> str:
    """A shell's `cmd` as a row draws it: cut at a word near `SHELL_CMD_CUT`, *…* after the cut
    (*timeout 1500 gh pr checks 1893 …*)."""
    cmd = " ".join(str(sh.get("cmd") or "").split()) or "a shell"
    if len(cmd) <= SHELL_CMD_CUT:
        return cmd
    head = cmd[:SHELL_CMD_CUT]
    if cmd[SHELL_CMD_CUT] != " " and " " in head:  # the cut lands inside a word: drop it
        head = head.rsplit(" ", 1)[0]
    return head + " …"


def ready_to_close(
    s: dict[str, Any], members: list[dict[str, Any]] | None = (), now: datetime | None = None
) -> list[tuple[str, bool]]:
    """Phase 1 subset of the checklist (design §4.2): the agent not working, tree clean, branch pushed,
    no subagents, no background shells — and,
    for a session other sessions list as a controller, no live member. That last one comes from the
    control graph, not from a role: it covers a lead, a director over leads, and a session attached
    by hand with `ao control`, and a session that controls nothing never sees it. A lead idle
    between rounds with its log pushed used to read *ready to close ✓* over three working members,
    one click from orphaning them (seen 2026-09-17)."""
    git = s.get("git") or {}
    # design §4.2 (TD-679): the agent itself, first — a session mid-turn is not ready to close, and
    # this row is the one test every surface reads (Close, *ready to close ✓*, the side panel)
    state = str(s.get("state") or "")
    if state in ("idle", "exited"):
        # *(turn ended)*: beside a *working · 2 subagents* pill the row says what it read (TD-734), and
        # *no subagents running* below still refuses Close
        checks = [("agent not working (turn ended)", True)]
    elif state == "working":
        checks = [("agent working — wait or Wrap up", False)]
    else:
        checks = [(f"agent {'needs you' if state == 'needs-you' else state or 'state unknown'}", False)]
    if s.get("dir") and git:
        checks.append(("tree clean", git.get("dirty", 0) == 0))
        # one measure, computed by the host agent and read here (design §4.2, TD-080): a branch
        # with no upstream is no longer *not pushed* by definition — rule 3 looks for the commit
        # on the remote-tracking branches, which is what a merged worker on a detached HEAD needs
        pushed = git.get("unpushed", 0) == 0
        label = (
            "branch pushed"
            if pushed or not git.get("pushed_against")
            else f"branch pushed (vs {git['pushed_against']})"
        )  # noqa: E501
        checks.append((label, pushed))
    checks.append(("no subagents running", (s.get("subagents") or 0) == 0))
    # §4.2 *No background shells running* (TD-761): a Close kills the tool's background tasks, so any
    # shell on the record fails the row — the oldest named; past `SHELL_WAIT` (the view's `shells_live`
    # false) its age, from the oldest `since` at `now`, and what to do. Every row label reads *background shell*.
    shells = shells_of(s)
    if not shells:
        checks.append(("no background shells running", True))
    else:
        many = f"{len(shells)} background shell{'' if len(shells) == 1 else 's'} running"
        age = _age(shells[0].get("since"), now) if now and s.get("shells_live") is False else ""
        stale = f"{many} {age} — stop it in the session, or Close kills it"
        checks.append((stale if age else f"{many} — {shell_cmd(shells[0])}", False))
    # design §4.2 / §4.10 *Outcomes* (TD-079): the person answered this session's question and has
    # not been told what came of it. `ao progress none` is refused on the same fact; this row is
    # for a session that exits some other way and never declares anything.
    owed = (s.get("mail") or {}).get("owed") or []
    checks.append((f"outcomes reported ({len(owed)} owed)" if owed else "outcomes reported", not owed))
    # Design §4.2, §4.9a (TD-072, TD-141): mail nobody read is mail nobody triaged. `ao progress
    # none` refuses on the same fact; this row is for a session that exits some other way.
    unread = s.get("unread") or 0
    checks.append((f"mail read ({unread} unread — `ao inbox`)" if unread else "mail read", not unread))
    if members is None:
        checks.append(("members unknown — the host agent did not list the sessions; reload", False))
    elif members:
        up = [m["name"] for m in members if m.get("state") not in DEAD]
        # §4.2 *No live member* (TD-1226): a manager on call (`seat.trigger` `team`) is closed between
        # its fills over working members — the tick runs them (§6 rule 3), so the item passes for it
        if up and (s.get("seat") or {}).get("trigger") == "team":
            checks.append((f"live members ({', '.join(up)}) — the tick runs them for a manager on call", True))
        else:
            label = f"no live members ({', '.join(up)} — stop the team first)" if up else "no live members"
            checks.append((label, not up))
    return checks


DEFS_TTL = 5.0  # seconds the events stream keeps the team definitions it read (design §4.5a)
NO_TEAM = ""  # the group key for sessions carrying no `team` badge: `org_layout` splits it by repo, *No repo* last


def card_order(v: dict[str, Any]) -> tuple[float, bool, bool, str]:
    """The grid's one order (design §4.5 *One order, no control*): urgency first, then — within one
    urgency — an unseen session first (§4.2 *Unseen*, TD-1228), then an `interactive` session ahead of an
    unattended one (TD-095, second pass: the person's own are what a person looks for), then the name. The
    manager's card is placed first before any of this, by `team_groups` and by the page's layout."""
    return (v["rank"], not v.get("unseen"), bool(v.get("unattended")), str(v.get("name") or ""))


# The header's counts, in the order the grid sorts by (§4.5 *One order*). *needs you* is not among
# them: the header carries it as its ringed mark, which is what a person scans a page of headers for.
COUNT_ORDER = (
    ("limited", "limited"),
    ("stalled?", "stalled?"),
    ("unreachable", "unreachable"),
    ("working", "working"),
    ("waiting", "waiting"),
    ("idle", "idle"),
    ("oncall", "on call"),
    ("exited", "exited"),
    ("closed", "closed"),
)


def state_counts(members: list[dict[str, Any]]) -> list[str]:
    """A team header's counts by pill — `["1 limited", "2 working", "1 idle"]`, in urgency order, zeros
    left out. A seat with nobody in it counts as *on call* (TD-097), as its pill says; the unseen mark is
    no pill and is counted apart (`unseen_count`, TD-1228)."""
    tally: dict[str, int] = {}
    for m in members:
        key = "oncall" if m.get("seat") else str(m.get("state") or "")
        key = "waiting" if m.get("pill_word") == "waiting" else key
        key = "working" if m.get("pill_word") == "working" else key  # an idle record working on its own (TD-734)
        tally[key] = tally.get(key, 0) + 1
    return [f"{tally[k]} {label}" for k, label in COUNT_ORDER if tally.get(k)]


def live_ended(members: Collection[dict[str, Any]]) -> tuple[int, int]:
    """A team fold's two numbers (§4.5a *team card: fold*, TD-3042): how many of its records are live and how many
    ended. A record is ended where its raw `state` is `exited` or `closed` — not the pill word `state_counts` reads —
    and live otherwise; a seat with nobody in it is a seat on call, not a session, and counts in neither."""
    live = ended = 0
    for m in members:
        if m.get("seat"):
            continue
        if m.get("state") in DEAD:
            ended += 1
        else:
            live += 1
    return live, ended


def fold_label(live: int, ended: int) -> str:
    """The fold's words after its chevron (TD-3042): *7 live · 157 ended*, a part at 0 left out, so *12 ended* on a
    team with nothing live; a team of empty seats alone reads *0 live*. `syncTeams()` in app.js writes the same."""
    parts = [f"{live} live"] if live else []
    parts += [f"{ended} ended"] if ended else []
    return " · ".join(parts) or "0 live"


templates.env.globals["fold_label"] = fold_label  # the group header draws it (TD-3042)


def unseen_count(members: Collection[dict[str, Any]]) -> int:
    """How many of a team header's cards carry the **unseen** mark (§4.5a *card: unseen mark*, TD-1228): the
    *n unseen* the folded header draws after its counts by pill, over the same cards. A seat is never one."""
    return sum(1 for m in members if m.get("unseen") and not m.get("seat"))


def group_place(members: list[dict[str, Any]]) -> str:
    """Where a team's sessions are, said once in its header so no card has to (TD-095): the host
    they share, or *mixed* when they do not — the repo is the heading's (§4.9 *The Sessions page*,
    TD-725). Empty for a group with no sessions."""
    places = {str(m.get("host") or "") for m in members}
    return "" if not places else places.pop() if len(places) == 1 else "mixed"


def prs_waiting(members: Collection[dict[str, Any]], now: datetime | None = None) -> dict[str, Any] | None:
    """Design §4.5a **team header** → *PRs waiting* (§4.9b *The reader*, TD-093): the held PRs
    put in front of the team's reader and not yet answered, from each record's `prs_waiting` — the
    seat's, in practice — as `{n, age, by}` of the oldest. A count and a time, never the entries; `by`
    names the seat by its role, as its card is titled (*the techlead*, §4.5 *The page names a seat by
    its role*). None when nothing waits, or when no record carries the field (a host agent older than it)."""
    holding = [m for m in members if isinstance(m.get("prs_waiting"), dict)]
    holding = [m for m in holding if isinstance(m["prs_waiting"].get("n"), int)]
    got = [m["prs_waiting"] for m in holding]
    n = sum(int(w.get("n") or 0) for w in got)
    if n <= 0:
        return None
    oldest = min((str(w["oldest"]) for w in got if w.get("oldest")), default="")
    by = sorted({str(m.get("role") or m.get("name") or "seat") for m in holding if m["prs_waiting"].get("n")})
    return {"n": n, "age": _age(oldest, now or datetime.now(UTC)), "by": " and the ".join(by)}


def told_parts(parts: Any) -> tuple[list[dict[str, str]], str]:
    """The **told at start** row's parts (§4.5a, TD-1017): `[{head, text}]` from the record's `start_parts`,
    each head its source in the muted style — *package*, *layer ~/cadence-layer @ 3f2a1c9* — and the no-layer line
    (`layers.NO_LAYER`) when the package's part says no layer was set. `([], "")` for a record with none, or with
    parts of a shape this build does not know, which draws its joined text as before."""
    if not isinstance(parts, list) or not parts:
        return [], ""
    out: list[dict[str, str]] = []
    alone = False
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("text"), str):
            return [], ""
        if part.get("source") == "package":
            head = "package"
            alone = alone or part.get("alone") is True
        elif part.get("source") == "layer":
            root = part.get("root") if isinstance(part.get("root"), str) else ""
            at = part.get("commit") if isinstance(part.get("commit"), str) else ""
            head = " ".join(x for x in ("layer", root, f"@ {at[:7]}" if at else "") if x)
        else:
            return [], ""
        out.append({"head": head, "text": part["text"]})
    return out, layers.NO_LAYER if alone else ""
