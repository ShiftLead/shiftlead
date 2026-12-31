"""The person's own bookkeeping on their inbox (TD-108 step 1): design §4.10 and TD-069 step 0 — snooze,
dismiss, pause, resume, go with it, the attention store — as a mixin `HostAgent` inherits (delete is mail's,
`agent_mail.py`), and the person's Dismiss on the Inbox's work-waiting and mark rows (`rpc_clear_work`,
`rpc_clear_mark`, from `agent_wake.py` in TD-317 slice 2). Moved as written; the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import re
import time
from collections.abc import AsyncIterator, Iterable, Mapping
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import (
    adapters,
    agent_common,
    board_moved,
    director_work,
    entryid,
    hosts,
    ledgerboard,
    mail,
    naming,
    prefs_groom,
    stall,
    workorders,
)
from sessionorc import board as board_mod
from sessionorc import cadence as cadence_mod
from sessionorc import held as held_mod
from sessionorc import killed as killed_mod
from sessionorc import ledger as ledger_mod
from sessionorc import queue as queue_mod
from sessionorc import seams as seams_mod
from sessionorc import settings as settings_mod
from sessionorc.agent_common import (
    ENTRY_PRIORITIES,
    ENTRY_TYPES,
    LEASE_TTL,
    RpcError,
    _older,
    _parse,
    _prune_tallies,
    log,
)
from sessionorc.agent_mail import _builds as agent_mail_builds
from sessionorc.agent_mail import kept_since, person_fyi_kept, seat_able
from sessionorc.agent_ops import OpsMixin
from sessionorc.models import ATTENTION_KINDS, PERSON, MailEntry, Session, is_ended, normalize_ref, now_iso

# A board reply's note quotes the item's head, clipped where the SessionStart line clips an item (§4.4).
BOARD_HEAD_CHARS = 200
# a ledger row's two roads and the fixed words each writes before the person's (§4.5 screen 12 *any open row*, TD-905)
LEDGER_ROADS = {"done": "done", "design": "back to design"}


def _nothing_asks(id: str, name: str) -> str:
    """The refusal of a press on a moved repo's entry that finds nothing to answer (§4.4b, TD-3596)."""
    return f"nothing was written: {id} no longer asks in {name}'s ledger — reload, and read its Log"


def reply_note(sent: list[dict[str, str]], refused: list[str]) -> str:
    """A board Reply's result in words (§4.5a *Inbox board row → Reply*), which the trail says too."""
    note = "written on the board"
    if sent:
        note += " · sent to " + ", ".join(f"{x['session']} (holds {x['ref']})" for x in sent)
    if refused:
        note += " · not sent to " + "; ".join(refused)
    return note


def board_refs(refs: list[str] | None) -> list[str]:
    """The board reader's `refs` as a lease names them (§4.8): `TD-122` canonical, and the reader's
    `PR #1020` the `#1020` a claim on a PR number is. In order, each once; an unreadable one dropped."""
    out: list[str] = []
    for raw in refs or ():
        r = " ".join(str(raw).split())
        if r.upper().startswith("PR ") or r.upper().startswith("PR#"):
            r = r[2:].strip()
        try:
            r = normalize_ref(r)
        except ValueError:
            continue
        if r not in out:
            out.append(r)
    return out


# What a session may not do with `entry_add` but for another repo (design §4.9, §4.7 *Entries*): its own
# ledger's entry is written on its branch, and reported with `ao finding`
ENTRY_ACT = (
    "add an entry to the ledger this way — a session writes one on its branch (cadence §2), or files `ao finding`"
)
# **Have a session do it**'s hand-off fields on `entry_add` (§4.5 screen 12, §4.10, TD-1660): the page's alone
HAND_OFF_ONLY = "refs, key, doer and find_only are the page's hand-off alone"
# `<repo>:board:<8 hex>`, a board line's stored key, or `intake:<part id>`, what the person added with **+ Entry**
HAND_KEY_RE = re.compile(r"[^\s:]+:board:[0-9a-f]{8}|intake:n-[0-9a-f]{8}\.(?:0|[1-9][0-9]*)")


def _blocked_unreplied(e: MailEntry) -> bool:
    """An entry whose outcome is `blocked` and carries no `replied` (design §4.10, TD-1694)."""
    o = e.outcome or {}
    return o.get("state") == "blocked" and not o.get("replied")


def _offered_head(label: str) -> str:
    """A form's head as offered (`Hold` of `Hold: <note>`), for *<head> needs its words* (TD-1698)."""
    m = ledgerboard.FORM_RE.fullmatch(" ".join(str(label).split()))
    return m.group("head").strip() if m else str(label)


class InboxMixin(OpsMixin):
    # -- the person's own bookkeeping on their inbox (design §4.10, TD-069 step 0) ----------------
    # Each is refused to every session exactly as `inbox_delete` is, and each acts on the org's
    # person inbox: a snooze, a pause and a *Go with it* are the person's, and no session has them.

    def _inbox_changed(self, rev: int) -> None:
        """The person inbox was written (design §4.4 *Each reading has one owner*, TD-616): push
        `{event: "inbox", rev}` to every subscriber, so the UI recounts the Inbox once per change
        instead of polling it. Called by the store's every save, sync or not; with no loop running
        (a test's direct call) there is nobody subscribed to tell."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        task = asyncio.ensure_future(self._broadcast({"event": "inbox", "rev": rev}))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def _person_entry(self, msg: str, caller: Any, what: str) -> MailEntry:
        agent_common.person_only(caller, f"{what} mail", "§4.10", self._graph())
        held = [e for e in self.person_inbox if e.id == msg]
        if not held:
            raise RpcError(f"the person inbox holds no entry {msg}")
        return held[0]

    async def rpc_inbox_snooze(self, msg: str, until: str | None = None, caller: Any = None) -> dict[str, Any]:
        """**Snooze** (design §4.10, TD-069): `snoozed_until` on a person-inbox entry, set by this
        RPC and cleared by it with no `until`. A snooze is the person's own bookkeeping, as editing
        a `Due:` date is, and the sender is not told. It persists with the person inbox and affects
        **the Inbox page only** — the entry leaves its section and the page's count until that time
        — and nothing else: it is still unread if it was, it still occupies the depths, and a
        snoozed `ask` stays open. A `steer` has **Pause** instead, so it is refused one: snooze
        hides a row while its clock runs, pause stops the clock, and both on one row invite the
        wrong press."""
        e = self._person_entry(msg, caller, "snooze")
        if gone := mail.withdrawn_refusal(e):  # first, before its own checks (§4.10 *Withdrawing a question*)
            raise RpcError(gone)
        if e.kind == "steer":
            raise RpcError(f"{msg} is a steer: it has Pause, which stops its clock, and no Snooze (design §4.10)")
        # **Unsnooze** brings a look handed to a reviewer back sooner (§4.5a **Send to reviewer**): the
        # handed `ask` stays with the seat and owes its outcome, which is still written on the look
        self._mark(msg, snoozed_until=str(until) if until else None, **({} if until else {"snoozed_for": None}))
        return {"id": PERSON, "msg": msg, "snoozed_until": e.snoozed_until}

    async def rpc_inbox_hand(self, msg: str, seat: str = "", caller: Any = None) -> dict[str, Any]:
        """**Send to reviewer** (design §4.5a, §4.10 *A look*, TD-292 slice 4): a look that is an
        open `ask`, handed to its sender's team's techlead seat as an `ask` from the person marked
        `handed`, carrying the look's text, `about`, `shots` and id (`look`), with **no bound** — it
        ends by its outcome or the person's Dismiss, as a handed entry does — and the look snoozed
        **until that debt closes** (`snoozed_for`, the handed entry's id). The person's alone,
        refused to every session as `inbox_snooze` is. This code (`sessionorc`) reads no `org.yml`, so the
        caller names the seat (`seat`, the id the sender's team's techlead takes; empty where the
        team defines none). Refused in words: not a look, not an open `ask`, already with a reviewer,
        no techlead seat. Returns `{id, msg, to, read_when}`."""
        e = self._person_entry(msg, caller, "hand")
        if gone := mail.withdrawn_refusal(e):  # first, before its own checks (§4.10 *Withdrawing a question*)
            raise RpcError(gone)
        if not e.shots:
            raise RpcError(f"{msg} is not a look: it names no screenshots (design §4.10 *A look*)")
        if e.kind != "ask":
            raise RpcError(
                f"{msg} is a {e.kind}: only an `ask` look is sent to a reviewer — a steer has Go with it "
                "and lapses to its default (design §4.5a)"
            )
        if not e.open:
            raise RpcError(f"{msg} is already answered: there is nothing left to send to a reviewer (design §4.5a)")
        if busy := next((h.id for r in self._graph().values() for h in r.inbox if h.look == e.id and h.owes), None):
            raise RpcError(f"{msg} is already with a reviewer ({busy}): its outcome brings it back")
        to = str(seat or "").strip()
        if not to:
            raise RpcError(
                f"{e.team or 'its sender'} has no techlead seat: there is nobody to send the look to (design §4.9b)"
            )
        # held from the check to the snooze: two presses (two tabs, a double click) send one ask
        handing: set[str] = self.__dict__.setdefault("_looks_handing", set())
        if e.id in handing:
            raise RpcError(f"{msg} is already with a reviewer: it is being sent now")
        handing.add(e.id)
        try:
            sent = await self._msg(PERSON, e.text, [to], "ask", e.about, None, None, None)
        finally:
            handing.discard(e.id)
        mid = (sent.get("entry") or {}).get("id")
        if not mid:
            raise RpcError(f"the look was not delivered to {to}")
        to = next(iter(sent.get("delivered") or ()), to)  # a seat started again under its name (review of #764)
        # the debt, the look's screenshots and its id, and no bound: it ends by its outcome (§4.10). The
        # shots are written here, not sent: `--shot` rides only toward the person, and this is the
        # person's own look going the other way
        self._mark(
            mid,
            handed=True,
            shots=list(e.shots),
            shots_at=mail.shots_at(e.shots_at),
            shots_ref=mail.shots_ref(e.shots_ref) if mail.shots_at(e.shots_at) else None,
            look=e.id,
            bound=None,
        )
        self._mark(e.id, snoozed_for=mid, looked_by=None)  # an earlier reading is not this one's
        await self._push_changes()
        log.info("inbox_hand: look %s handed to %s as %s", e.id, to, mid)
        # the press, witnessed inside the person-only RPC (§4.4, TD-1386): its repo the sender's checkout's
        sender = self._graph().get(str(e.from_ or ""))
        await self._witness_press_of("send-to-reviewer", e.id, getattr(sender, "dir", None))
        return {"id": PERSON, "msg": e.id, "handed": mid, "to": to, "read_when": self._entry_read_when(to, sent)}

    async def rpc_inbox_dismiss(self, msg: list[str] | str, caller: Any = None) -> dict[str, Any]:  # noqa: C901 — TD-3722
        """**Dismiss** and **Dismiss all** (design §4.10 *The Inbox is a queue*, TD-079): the one
        way a `note` or a trail entry leaves the person's Inbox — *reading never removes a row; an
        answer does, and dismissing is an answer.*

        Takes a **list of ids**, mail (`m-`) and trail (`t-`) alike, because *Dismiss all*
        dismisses **the entries this browser has on screen**, never *everything FYI holds now*:
        mail that arrived after the page was drawn is exactly what must not go unseen. An id that
        is already gone is skipped — two browsers may press it at once — and an **open question is
        refused**, naming it: a question is answered, declined or snoozed, never swept away.

        **A person's only**, refused to every session exactly as `inbox_delete` is and, like it, no
        never-gated read (§4.8a): a session that could dismiss the person's rows could bury its own
        question."""
        agent_common.person_only(caller, "dismiss the person's rows", "§4.10 *The Inbox is a queue*", self._graph())
        ids = [str(x) for x in ([msg] if isinstance(msg, str) else list(msg or [])) if str(x).strip()]
        if not ids:
            raise RpcError("dismiss names the entries to dismiss, by id (design §4.10)")
        held = {e.id: e for e in self.person_inbox}
        for i in ids:  # a `blocked` outcome's lift and reply may be being written on it (§4.4, TD-1879)
            if i in held and _blocked_unreplied(held[i]):
                self._being_answered(i)
        if still_open := [i for i in ids if i in held and held[i].open]:
            raise RpcError(
                f"{', '.join(still_open)} is still open: a question is answered, declined or snoozed, never "
                "dismissed with the rest (design §4.10 *The Inbox is a queue*)",
                open=still_open,
            )
        wanted = set(ids)
        # *The debt ends when the person **Dismisses** the row — I do not need to hear back — and
        # the asker is told by a `system` note, as for every other act of the person's on its mail*
        # (design §4.10 *Outcomes*). Only now that both halves of step 1 are in one tree.
        at = now_iso()
        for e in [x for x in self.person_inbox if x.id in wanted and x.owes]:
            self._mark(e.id, outcome={"state": "dismissed", "text": "", "at": at, "by": ""})
            self._system_note(e.from_, f"the person dismissed {e.id}: no outcome is owed on it")
        # an unreplied `blocked` outcome is a need only the person ends: its Dismiss tells the asker and
        # writes `dismissed` on every copy, the blocked one as `was`; a replied one goes silently (TD-1694)
        for e in [x for x in self.person_inbox if x.id in wanted and not x.handed and _blocked_unreplied(x)]:
            was = {k: v for k, v in e.outcome.items() if k != "was"}
            self._mark(e.id, outcome={"state": "dismissed", "text": "", "at": at, "by": "", "was": was})
            self._system_note(e.from_, f"the person dismissed {e.id}: they want nothing more on it")
        # work the person handed a session lives in that session's inbox, not the person's: its row
        # under *Waiting on them* is dismissed the same way — the debt ends, the holder is told
        # (§4.10 *An entry handed to a seat*, TD-218 slice 3)
        handed: list[str] = []
        for addr, r in list(self._graph().items()):
            for e in r.inbox:
                if (
                    e.id in wanted
                    and e.id not in handed
                    and e.handed
                    and (e.owes or (e.outcome or {}).get("state") == "blocked")  # a blocked row is dismissed too
                ):
                    gone: dict[str, Any] = {"state": "dismissed", "text": "", "at": at, "by": ""}
                    if (e.outcome or {}).get("state") == "blocked":
                        gone["was"] = {k: v for k, v in e.outcome.items() if k != "was"}  # TD-1694
                    self._mark(e.id, outcome=gone)
                    self._system_note(addr, f"the person dismissed {e.id}: no outcome is owed on it")
                    handed.append(e.id)
        dismissed = [e.id for e in self.person_inbox if e.id in wanted]
        if dismissed:
            self.person_inbox = [e for e in self.person_inbox if e.id not in wanted]
            self.person_store.save(self.person_inbox)
        dropped = [e["id"] for e in self.trail if e.get("id") in wanted]
        if dropped:
            self.trail = [e for e in self.trail if e.get("id") not in wanted]
            self.attention_store.save(self.trail, self.attention_snoozed)
        return {
            "id": PERSON,
            "dismissed": [*dismissed, *handed, *dropped],
            "skipped": [i for i in ids if i not in (*dismissed, *handed, *dropped)],
            "unread": sum(1 for e in self.person_inbox if not e.read_at),
        }

    async def rpc_attention_snooze(
        self, id: str, kind: str, until: str | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """A **state row's** Snooze (design §4.10 *The Inbox is a queue*; TD-069's open gap): a
        state lives on the record and has no mail entry to carry a `snoozed_until`, so the person's
        *not now* is kept in the home's own attention store, per record **and row kind** — a
        session's permission and its stalled row are two rows, and snoozing one is not snoozing the
        other. No `until` clears it. A person's only, as every act on the person's Inbox is."""
        agent_common.person_only(caller, "snooze the person's rows", "§4.10", self._graph())
        # `promote` (§4.5a *Inbox row: promote*, TD-132): keyed `promote:<repo>`, a repo and not a
        # record, so Snooze is by time alone and a later merge does not wake the row; `work`
        # (§4.5a *Inbox row: team start*, §6 rule 8) the same way, keyed `work:<team>`, and `lanes` — a defined
        # team with no record (§6 rule 8 *A team with no record*, TD-781) — keyed `lanes:<team>`
        # `idle_open` (§4.5a *Inbox row: idle · open work*, TD-259): a record's row, keyed as `stalled` is
        # `held_mail` (§4.5a *Inbox row: held · mail waiting*, TD-1440) the same way; not `held`, which is
        # *merged without its read*'s
        # `cadence:<pr>` (§4.5a *Inbox row: cadence check failed*, TD-258): a record's row and one a
        # PR, so the key carries the PR's number
        # `red_pr` (§4.5a *Inbox row: red PR*, TD-613): keyed `red_pr:<repo>:<n>`, a PR and not a record
        # `fork_pr` (§4.5a *Inbox row: fork's PR*, TD-1292): keyed `fork_pr:<repo>:<n>`, the same way
        # `login_pr` (§4.5a *Inbox row: another login's PR*, TD-3151): keyed `login_pr:<repo>:<n>`, the same way
        cadence = (
            kind.startswith("cadence:") and kind[8:].isascii() and kind[8:].isdigit() and kind[8:] == str(int(kind[8:]))
        )
        # `ci_not_run` (§4.5a *Inbox row: CI not starting*, TD-687): keyed `ci_not_run:<owner>`, by time alone
        rows = (
            *ATTENTION_KINDS,
            "alarm",
            "restart",
            "idle_open",
            "held_mail",
            "promote",
            "work",
            "lanes",
            "red_pr",
            "fork_pr",
            "login_pr",
            "ci_not_run",
            "disk_low",  # §4.5a *Inbox row: temporary space low* (TD-2083): `disk_low:<host>:<pool>`, by time alone
            "memory_low",  # §4.5a *Inbox row: memory low* (TD-2136): `memory_low:<host>:<half>`, by time alone
            "left_behind",  # §4.5a *Inbox row: processes left behind* (TD-2137): `left_behind:<host>`, by time alone
            "room_wait",  # §4.5a *Inbox row: waiting for room* (TD-2887): `room_wait:<host>`, by time alone
        )
        if not cadence and kind not in rows:
            raise RpcError(
                f"unknown row kind {kind!r}; the state rows are: "
                f"{', '.join(ATTENTION_KINDS)}, alarm, restart, idle_open, held_mail, cadence:<pr>, promote, work, "
                "lanes, red_pr, fork_pr, login_pr, ci_not_run, disk_low, memory_low, left_behind, room_wait"
            )
        key = f"{self._addr(id)}|{kind}"
        if until:
            self.attention_snoozed[key] = str(until)
        else:
            self.attention_snoozed.pop(key, None)
        self.attention_store.save(self.trail, self.attention_snoozed)
        return {"id": PERSON, "row": key, "snoozed_until": self.attention_snoozed.get(key)}

    async def rpc_killed_dismiss(self, key: str, caller: Any = None) -> dict[str, Any]:
        """**Dismiss** on the *sessions killed* row (design §4.5a *Inbox row: sessions killed*, §4.2 *What the clients
        read*, TD-2820): sets the incident's `dismissed`, so its row leaves and, dismissed before it was ready, it is
        never told. It changes no session. The person's own; served at the home, which holds `killed.json`, and
        forwarded from a node as the home-owned edits are. The row has no Snooze, so this is no attention kind."""
        agent_common.person_only(caller, "dismiss a sessions killed row", "§4.5a", self._graph())
        now = datetime.now(UTC)
        inc = killed_mod.dismiss(self._killed, str(key), now)
        if inc is None:
            raise RpcError(f"no sessions killed row {key!r}: it was dismissed or has left")
        self._killed_rows = killed_mod.rows_of(self._killed, now)
        try:
            await asyncio.to_thread(killed_mod.write, deepcopy(self._killed))
        except OSError:
            self._killed_marked = True  # the tick writes it
            log.exception("writing killed.json at a Dismiss failed")
        self._mark_whole()  # every killed record's view changes, and no save marks it (TD-2588)
        await self._push_changes()  # the record's `killed_row` is gone, and its state row returns
        return {"id": PERSON, "key": inc["key"], "dismissed": inc["dismissed"]}

    async def rpc_board_edit(
        self,
        board: str,
        line: int | None = None,
        text: str = "",
        action: str = "",
        due: str | None = None,
        entry: str | None = None,
        answer: str = "",
        answers: list[str] | None = None,
        key: str = "",
        why: str = "",
        form: int | None = None,
        caller: Any = None,
        hand: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """**Snooze**, **Done** or **Decide** on a board item (design §4.4 *Board write-back*, TD-069 step 3):
        the one line edited on origin's head in the host agent's own tree, committed with the fixed
        message and landed by its own PR (`board.write_back`); the checkout is never written.
        `board` must be the board of a checkout this host's repos registry names;
        `key` is the item's reference (`board:<8 hex>`, §4.4 *A board line's id*, TD-603): the open item
        whose id ends with it (ledgerboard v3.0, TD-1881), whatever a snooze or a reply has added to it, and
        refused in its own words when none is; `text` (its words) finds it where no key is sent, and `line`
        is read no more — a v3 board has no line numbers.
        A person's only, as every act on the Inbox is.

        `action: add` is **Put on the board** (§4.5a, TD-140): `entry` an FYI row of the person's
        Inbox — a `note`, a closed question, a trail row, never an open `ask` or `steer` — and
        `text` and `due` the form's; one new line at the top of the board's open items naming the
        entry's sender and its `about`, committed, and only then the entry dismissed as Dismiss
        does, so a refused or failed commit leaves the row where it was.

        `action: decide` is the fourth edit (§4.4 *Decide*, TD-255): `answer` written as the
        line's `Decided:` field. `answers` is the item's own list as the reader gave it to the
        page, handed as a Reply's `refs` are, and the answer is one of them word for word — or a form
        among them filled (`<head>: <words>`, §4.4 *A form's press is the decide*, TD-1698). `form`
        is the index of the form pressed: that form alone is filled, its head put back where the words
        lack it. Anything else typed is a Reply.

        `why`, on a Done alone, is written in its `Closed:` field (`Closed: <date> — <why>.`, §4.4 *Board
        write-back*): only **Have a session do it**'s hand-off gives it (TD-1660)."""
        agent_common.person_only(caller, "edit the board", "§4.4", self._graph())
        if str(why or "").strip() and action != "done":
            raise RpcError(board_mod.WHY_ON_DONE)
        root, want = self._board_root(board)
        self._board_served(root)
        if action == "reply":
            raise RpcError("a reply on a board line is board_reply, which says where it went (design §4.4)")
        if action == "add":
            return await self._board_add(root, want, text, due, entry, caller)
        if line is None and not key and not str(text or "").strip():  # its words name it too (TD-1881)
            raise RpcError(f"a board {action or 'edit'} names the item's line or its id (design §4.4)")
        try:
            said = self._board_answer(action, answer, answers, form)
        except board_mod.Refused as e:
            raise RpcError(str(e)) from None
        held: dict[str, dict[str, Any]] = {}
        if action == "decide":
            # the reading is keyed by the root's string, as `_board_served` reads it (TD-1955)
            self._refuse_waiting(self._line_covers(str(root), str(key or ""), str(text or "")))  # TD-1926
            # a decide over an item marked Not clear is refused while a live session holds the item's own
            # `board:<key>` by an unexpired claim, never for a claim on the entry (§4.4 *Decide*, TD-3455)
            held = self._board_holders()
        async with self._applying_mark(root, str(key or ""), action, said):  # drawn as it lands (TD-1508)
            try:
                done = await asyncio.to_thread(
                    board_mod.write_back,
                    root,
                    line,
                    text,
                    action,
                    due,
                    answer=said,
                    key=str(key or ""),
                    why=str(why or "").strip(),
                    held=held,
                )
            except board_mod.Refused as e:
                raise RpcError(str(e)) from None
            log.info("board %s: %s", root, done["message"])
            await self._reread_board(root)
        handed = None
        if action == "decide" and hand:
            answered = str(done.get("decided") or done.get("answer") or said or "")
            handed = await self._hand_on(root, str(done.get("key") or key), hand, answered)
        return {
            "board": str(want),
            "line": done.get("line", line),
            "action": action,
            "due": due,
            **({"answer": said} if said else {}),
            **done,
            **({"handed": handed} if handed else {}),
        }

    async def _hand_on(self, root: Path, key: str, hand: dict[str, Any], answer: str) -> dict[str, Any]:
        """A live look's *Not right* hands its entry on, in the press that decided the line (§4.5 screen 12 *After an
        answer*, *What follows an answer*; TD-3496): `hand` is what the page's route would send `entry_add` —
        `{head, type, teams}`, each team `{team, seat, name}` and none picked, the entry's words the head and the
        decided `answer`, or `{error}` where the repo's teams could not be read — filed under the line's own hand-off
        key, so a line is handed on once. A node sends it to the home. `{ok, words}`, never raised: the decision
        stands."""

        def no(why: str) -> dict[str, Any]:
            return {"ok": False, "words": f"no entry was handed on: {why}"}

        if why := str(hand.get("error") or ""):
            return no(why)
        params = {k: hand[k] for k in ("type", "teams") if hand.get(k) is not None}
        params["repo"] = root.name
        params["text"] = f"{hand.get('head') or ''} — {answer}".strip(" —")
        stored = f"{root.name}:{key if key.startswith('board:') else f'board:{key}'}"
        if HAND_KEY_RE.fullmatch(stored):
            params["key"] = stored
        try:
            if self.mode == "home":
                got = await self.rpc_entry_add(**params)
            elif not self.home_reachable():
                return no(f"{self.home} (home) is unreachable from {self.host}")
            else:
                out = await self._forward(0, "entry_add", params, None)
                if "error" in out:
                    return no(str(out["error"]))
                got = out.get("result") or {}
        except RpcError as e:
            return no(str(e))
        except Exception as e:  # noqa: BLE001 — the decide is written: a surprise here never fails the press
            log.exception("the hand-off of %s failed", stored)
            return no(f"{type(e).__name__}: {e}")
        to = str(got.get("to") or "")
        # named for the seat the home chose, never one the page expected
        name = next((str(t.get("name") or "") for t in hand.get("teams") or [] if t.get("seat") == to), "")
        return {"ok": True, "words": f"handed to {name or to} · {got.get('id')}"}

    def _board_holders(self) -> dict[str, dict[str, str]]:
        """Each `board:<key>` a live session holds by an unexpired claim (`queue.held_claims`), to its holder `{id,
        name}` — what case (b) reads (§4.4 *Lift the hold is a lift on the press*)."""
        graph = self._graph()
        claims = queue_mod.held_claims(graph.values(), self._repos, datetime.now(UTC))
        return {
            ref: {"id": sid, "name": str(getattr(graph.get(sid), "name", "") or sid)}
            for ref, sid in claims.items()
            if ref.startswith(workorders.PREFIX)
        }

    async def rpc_board_find(
        self, board: str, line: int | None = None, key: str = "", caller: Any = None
    ) -> dict[str, Any]:
        """**`board_find`** (design §4.5 screen 12 *Three verbs: Have a session do it*, TD-1660): the act line
        whose id is `key`, found on origin's head under the board's write lock held for the find alone, and
        refused unless it is open, undecided, `act`, without `Answers:`, not marked for the person, and names a
        `Doer:` — `board.find_line`'s answer. The person's own, refused to a session before its parameters are
        read; served where the repo is registered, as `board_edit` is."""
        agent_common.person_only(caller, "find a board line", "§4.4", self._graph())
        root, _want = self._board_root(board)
        self._board_served(root)
        try:
            return await asyncio.to_thread(board_mod.find_line, root, line, str(key or ""))
        except board_mod.Refused as e:
            raise RpcError(str(e)) from None

    @staticmethod
    def _board_answer(action: str, answer: Any, answers: Any, form: Any = None) -> str:
        """The answer a `decide` writes, or "" for every other edit: one of the item's complete `answers`
        word for word, or a form among them filled through ledgerboard (`<head>: <words>` on one line,
        design §4.4 *A form's press is the decide*, TD-1698) — with `form`, that form alone, its head put
        back where the words lack it. A form as written, or its head alone, is refused with *<head> needs
        its words*; any other typed answer is a Reply, refused here."""
        if action != "decide":
            return ""
        offered = [" ".join(str(a).split()) for a in answers] if isinstance(answers, list) else []
        said = " ".join(str(answer or "").split())
        if form is None:
            # a complete offered answer word for word comes first, so an item's own complete *Not right: wrong
            # repo* is an answer like any other; a form pressed as written says nothing (ledgerboard's form)
            if said and said in offered:
                label = ledgerboard.split_answer(said)[0]
                if ledgerboard.is_form(label):  # a form as offered, its consequence and all, says nothing
                    raise board_mod.Refused(f"{_offered_head(label)} needs its words")
                return said
            if said == board_mod.NOT_CLEAR:
                # **Not clear** (TD-1853): the person's fixed answer, taken whatever answers the line offers, its kind
                # checked against the line `board.edit_item` finds on origin's head (§4.10 rule 6)
                return said
            if not offered and said == board_mod.HAVE_A_SESSION:
                # **Have a session do it** (TD-1624): an `act` line's fixed answer, checked against the line's own
                # kind where `board.edit_item` finds it on origin's head — never a kind the page sent (§4.4 *Decide*)
                return said
        try:
            filled = ledgerboard.fill_form(said, offered, form)
        except ledgerboard.Refused as e:
            raise board_mod.Refused(str(e)) from None
        if filled:
            return filled
        raise board_mod.Refused(board_mod.WORD_FOR_WORD)

    @staticmethod
    def _board_root(board: str) -> tuple[Path, Path]:
        """The checkout whose board `board` is, among those this host's repos registry names, and
        the board's resolved path; refused for any other file."""
        want = Path(board).resolve()
        roots = [Path(r) for r in hosts.local_host().repos()]
        root = next((r for r in roots if (r / workorders.board_rel(r)).resolve() == want), None)
        if root is None:
            raise RpcError(f"{board} is not the board of a repo this host knows (its repos registry)")
        return root, want

    def _board_served(self, root: Path) -> None:
        """Refuse a write-back to an unserved repo's board (§5 *The seams*, TD-1011), naming its lack."""
        if lacks := seams_mod.unserved(self._repos.get(str(root))):
            raise RpcError(f"{root.name} is {lacks[0]}; the home writes nothing to its board until it is cured")

    def _seat_followed(self, seat: str) -> str:
        """The address a seat id reaches along a closed record's `superseded_by` chain, as `_msg` follows it."""
        records, sid, seen = self._graph(), self._addr(seat), set()
        while (r := records.get(sid)) is not None and r.state == "closed" and r.superseded_by and sid not in seen:
            seen.add(sid)
            sid = self._successor(sid, r) or sid
        return sid

    def _seat_id_able(self, seat: str) -> bool:
        """Whether the record a team's techlead seat id names can answer now (`seat_able`, §4.9b, TD-1443),
        followed along a closed record's `superseded_by` chain as `_msg` follows it; a seat with no record yet
        is able, rule 3 filling it."""
        r = self._graph().get(self._seat_followed(seat))
        return r is None or seat_able(r, datetime.now(UTC), self.unfillable)

    def _seat_id_takes(self, seat: str) -> bool:
        """Whether a team's techlead seat id is a target for a blank Team pick (§4.10 *A team or a repo as the
        address*, §6 rule 3 *A stopped team's seats are held*, TD-1564): able (`_seat_id_able`) **and** not held —
        a held seat is the address of its own team, never a target across teams."""
        if not self._seat_id_able(seat):
            return False
        graph = self._graph()
        r = graph.get(self._seat_followed(seat))
        return r is None or not self._seat_held(r, list(graph.values()))  # type: ignore[attr-defined]

    async def rpc_entry_add(
        self,
        repo: str = "",
        type: str = "",
        text: str = "",
        teams: list[dict[str, str]] | None = None,
        draft: str = "",
        team: str = "",
        priority: str = "",
        refs: list[str] | None = None,
        key: str = "",
        doer: str = "",
        find_only: bool = False,
        title: str = "",
        owner: str = "",
        caller: Any = None,
    ) -> dict[str, Any]:
        """The hand-off and `ao td add` (design §4.10 *An entry handed to a seat*, §4.9
        *Add an entry to the ledger*; TD-218 slice 2): the person's words as an `ask` from the
        person to a techlead seat of the repo, carrying `entry: {repo, type, team, priority}` and marked
        `handed`, with **no bound**: it never lapses, and ends by its outcome or the person's
        Dismiss alone. A person's own, refused to every session as `board_edit` is, and served at
        the home. This code (`sessionorc`) reads no `org.yml`, so the caller hands it the teams that
        service the repo, in the order a blank pick takes them (the ledger's `Team` vocabulary,
        else definition order), each `{team, seat}` — `seat` the id the team's techlead takes, or
        empty where the team defines none — as `board_reply`'s `refs` come from the reader. `team`,
        the form's **Team** pick or `--team` (TD-730, TD-764), hands to that team's seat and is
        `entry.team`; blank, the first team whose techlead seat is able takes it (`seat_able`, §4.9b *A seat
        that cannot answer is routed around*, TD-1443), else the first team with a seat, where it waits, and
        `entry.team` names the team it went to; `entry.picked` is true only when the caller gave `team`. `priority`,
        the form's **Priority** pick or `--priority` (TD-851), is `entry.priority`, `medium` when absent.
        `teams` absent (None) is the person's shell on a node whose registry has no such repo and which reads
        no `org.yml` (§4.7 *Entries*, TD-1404): `repo` is a name, resolved in the home's registry, and the seat
        is the repo's question seat (`team` choosing), as a session's call resolves it — still handed.
        Refused in words: no such repo, no team services it, a picked team that does not, no techlead
        seat to hand to, an unknown type or priority, empty text. Returns
        `{id, to, team, repo, type, priority, read_when}`, `team` the team handed to.
        `draft`, where the form attached files (§4.4 *The Add entry form's draft*, TD-630): refused
        before the send unless it is this host's and unclaimed, then claimed for the ask
        (`claimed.json` `{by: hand:<its id>, at}`) and carried in the envelope beside `entry`.
        A session's call, for another repo only, is its own `ask` to that repo's question seat
        (`_entry_request`, TD-995).

        `refs`, `key` and `doer` are **Have a session do it**'s hand-off alone (§4.5 screen 12, TD-1660): stored
        in the ask's `entry` by the send itself, with `handed_at`. Given `key`, a handed ask from the person,
        open or settled, whose `entry.key` it is, is answered as `{id, to, team, doer, existing: true}` and nothing
        is sent — the look and the send under one lock per key, so two calls with one key send once; `find_only`
        only looks (`{existing: false}` where none is), before every other check. A session's call carrying any of
        the four is refused.

        An `intake:<part id>` key is what the person added with **+ Entry** (§4.9f *The hand-off, and what comes
        back*, TD-3635): its ask's subject is `title`, else its text's first line, its text may be `HANDED_TEXT_CAP`,
        `type` may be empty (the words decide it), and `title` and `owner` (`person` where the entry is theirs) are
        kept in `entry`."""
        me = self._entry_session(caller, repo, draft)
        if me is not None:
            if refs or str(key or "").strip() or str(doer or "").strip() or find_only or title or owner:
                raise RpcError(HAND_OFF_ONLY)
            return await self._entry_request(me, repo, type, text, team, priority)
        key = str(key or "").strip()
        if find_only:
            if not key:
                raise RpcError("find_only looks for a handed ask by its key: give key (design §4.10)")
            return self._handed_by_key(key) or {"existing": False}
        if key and not HAND_KEY_RE.fullmatch(key):
            raise RpcError(
                f"{key!r} is not a hand-off's key: <repo>:board: and eight hex digits, or intake:<part id> "
                "(design §4.10)"
            )
        if (title or owner) and not key.startswith("intake:"):
            raise RpcError("title and owner are what an intake hand-off carries: its key is intake:<part id>")
        if refs is not None and not (isinstance(refs, list) and all(isinstance(r, str) for r in refs)):
            raise RpcError("refs is a list of entry refs, each <repo>#TD-n (design §4.10)")
        if not key:
            return await self._entry_send(repo, type, text, teams, draft, team, priority, refs, "", doer)
        said = {"title": title, "owner": owner} if key.startswith("intake:") else {}
        locks = self.__dict__.setdefault("_hand_locks", {})
        async with locks.setdefault(key, asyncio.Lock()):
            found = self._handed_by_key(key)
            if found is not None:
                return found
            return await self._entry_send(repo, type, text, teams, draft, team, priority, refs, key, doer, **said)

    async def rpc_entry_approved(self, ask: str = "", caller: Any = None) -> dict[str, Any]:
        """`ao td add --approved <ask id>` (design §4.9b *A gap becomes a File this? question*, §4.7, TD-1937): the
        director seat files the gap the person answered *File it* to. The director's alone, checked by its ask and
        never by the `work` grant (§4.8), so good after `director.work` turns off: the ask is in the caller's own
        outbox, an `ask` to the person whose first `--about` is a gap key `<repo>#gap:<slug>`, the person's latest
        reply to it picked the answer labelled `File it`, and it is not yet `filed`. The repo is the gap key's, in the
        home's registry; the words the ask's first two paragraphs. They go to that repo's question seat as the
        person's own Add entry hand-off sends one (`_entry_send`, its seat resolved as the
        person's shell on a node resolves it): an `ask` from the person, marked `handed`, carrying `entry` with
        `approved` the ask's id, so it waits behind no other question and the seat owes the person its outcome. With
        no question seat, one `act` line on that repo's board, by the write-back's first add, or in a moved repo an
        entry of its own carrying a step (§4.4b). Then the ask is marked `filed: <the handed ask's id>` (`board:<key>`
        for a line, the entry's id for a step) on every copy, and a second call refused *already
        filed*. Refused in words: another sender, an ask not the caller's, an ask about no gap key, unanswered, any
        answer but *File it*, a second use, a repo the registry lacks. Returns `{ask, filed, repo, to, board}`."""
        me = self._is_director_seat(str(caller)) if caller and not mail.as_person(caller, self._graph()) else None
        if me is None:
            raise RpcError(
                "ao td add --approved is the director seat's alone: it files a gap the person answered File it to "
                "(design §4.9b *A gap becomes a File this? question*, §4.7)"
            )
        mid = str(ask or "").strip()
        if not mid:
            raise RpcError("--approved names the director's File this? ask by its id (m-…), from `ao inbox --sent`")
        held = next((e for e in me.outbox if e.id == mid), None)
        if held is None:
            other = next((e for e in self.person_inbox if e.id == mid), None) or next(
                (e for r in self._graph().values() for e in (*r.outbox, *r.inbox) if e.id == mid), None
            )
            if other is not None:
                raise RpcError(f"not the director's ask: {mid} is from {other.from_} (design §4.9b *A gap*)")
            raise RpcError(f"no ask {mid} in your outbox: `ao inbox --sent --json` lists your asks (design §4.9b)")
        gap = director_work.gap_of(held)
        if held.kind != "ask" or PERSON not in held.to or gap is None:
            raise RpcError(
                f"not a File this? ask: {mid} is no ask of yours to the person about a gap key <repo>#gap:<slug> "
                "(design §4.9b *A gap*)"
            )
        if held.filed:
            raise RpcError(f"already filed: {held.filed} (design §4.9b *A gap*)", filed=held.filed)
        reply = director_work.person_reply(held, me.inbox)
        if reply is None:
            raise RpcError(f"unanswered: the person has not answered {mid}: only their File it files it (§4.9b)")
        if not director_work.files_it(held, reply):
            said = director_work.answer_label(held, reply) or "in their own words"
            raise RpcError(f"not filed: the person answered {said}, not {director_work.FILE_IT} (design §4.9b)")
        filing = self.__dict__.setdefault("_approving", set())
        if mid in filing:  # taken before the first await: one filing per ask at a time
            raise RpcError(f"{mid} is already being filed")
        filing.add(mid)
        try:
            return await self._file_approved(me, held, gap)
        finally:
            filing.discard(mid)

    async def _file_approved(self, me: Session, held: Any, gap: director_work.Ref) -> dict[str, Any]:
        """`entry_approved`'s filing (above), its checks passed: handed to the repo's question seat, else an `act`
        line on its board (an entry with a step, in a moved repo), then the ask marked `filed`."""
        name = str(gap.repo)
        roots = [r for r in hosts.local_host().repos() if Path(r).name == name]
        if not roots:
            raise RpcError(f"no registered repo is {name!r}: a gap is filed in a repo of the home's registry (§4.9b)")
        words = director_work.filed_words(held.text)
        if not words:
            raise RpcError(f"{held.id} has no words to file")
        try:
            await self._question_seat(repo=name, entry=True)
            seated = True
        except RpcError as e:
            if not e.data.get("no_seat"):
                raise  # a repo two teams serve, or a team with two seats left: refused, never a board line
            seated = False  # no question seat: an `act` line on the repo's board, as §4.9b says
        to: str | None = None
        key: str | None = None
        if seated:
            got = await self._entry_send(
                roots[0], "debt", words, None, "", "", "medium", None, "", "", approved=held.id
            )
            filed, to = str(got["id"]), str(got.get("to") or "") or None
        elif self._is_moved(roots[0]):  # an entry of its own carrying a step, in place of the line (§4.4b, TD-3622)
            tid, take = await self._take_id(roots[0])
            try:
                await asyncio.to_thread(
                    board_moved.step_entry, roots[0], tid, " ".join(words.split()), ledger_mod.PERSON_OWNER, take=take
                )
            except board_mod.Refused as e:
                raise RpcError(str(e)) from None
            await self._reread_board(roots[0])
            filed = tid
        else:
            line = " ".join(words.split())
            try:
                done = await asyncio.to_thread(
                    board_mod.add,
                    roots[0],
                    line,
                    datetime.now().date().isoformat(),
                    session=me.name,
                    host=me.host or self.host,
                    kind="act",
                )
            except board_mod.Refused as e:
                raise RpcError(str(e)) from None
            await self._reread_board(roots[0])
            filed = key = str(done.get("key") or done.get("id") or "")
        self._mark(held.id, filed=filed)
        await self._push_changes()
        log.info("entry_approved: %s filed in %s as %s", held.id, name, filed)
        return {"ask": held.id, "filed": filed, "repo": name, "to": to, "board": key}

    def _handed_by_key(self, key: str) -> dict[str, Any] | None:
        """The person's handed ask whose `entry.key` is `key`, open or settled (§4.10, TD-1660): the newest copy
        not closed `rerouted`, read from the graph `rpc_inbox` reads, as `{id, to, team, doer, existing: true}`;
        None where there is none."""
        best: tuple[str, str, Any] | None = None
        for r in self._graph().values():
            for e in r.inbox:
                if not e.handed_entry or e.closed_reason == "rerouted":
                    continue
                if str((e.entry or {}).get("key") or "") != key:
                    continue
                if best is None or str(e.at) > best[0]:
                    best = (str(e.at), r.id, e)
        if best is None:
            return None
        _, holder, e = best
        got = e.entry or {}
        return {"id": e.id, "to": holder, "team": got.get("team"), "doer": got.get("doer"), "existing": True}

    async def _entry_send(  # noqa: C901 — TD-3722
        self,
        repo: str,
        type: str,
        text: str,
        teams: list[dict[str, str]] | None,
        draft: str,
        team: str,
        priority: str,
        refs: list[str] | None,
        key: str,
        doer: str,
        approved: str = "",
        title: str = "",
        owner: str = "",
    ) -> dict[str, Any]:
        """`entry_add`'s send for the person (above): checked, the seat picked, the ask landed with its `entry`;
        `approved`, the director's *File this?* ask it files (`entry_approved`, TD-1937), kept as `entry.approved`."""
        want = str(repo or "").strip()
        roots = hosts.local_host().repos()
        found = [r for r in roots if want and (want in (Path(r).name, r) or Path(r).resolve() == Path(want).resolve())]
        if not found:
            raise RpcError(f"no registered repo is {want!r} (the home's repos registry lists {len(roots)})")
        name = Path(found[0]).name
        intaken = key.startswith("intake:")
        kind = str(type or "").strip().lower()
        if kind not in ENTRY_TYPES and not (intaken and not kind):  # an intake part's words may decide it (§4.9f)
            raise RpcError(f"an entry is {' or '.join(ENTRY_TYPES)}, not {type!r} (cadence §2.11)")
        rank = str(priority or "").strip().lower() or "medium"
        if rank not in ENTRY_PRIORITIES:
            raise RpcError(f"an entry's priority is {', '.join(ENTRY_PRIORITIES)}, not {priority!r} (design §4.10)")
        words = str(text or "").strip()
        if not words:
            raise RpcError("the entry has no words: say what it is — a title is enough")
        pick = str(team or "").strip()
        order: list[dict[str, str]] = []  # a blank pick's teams, kept for the tick's move (§4.9b, TD-1480)
        if teams is None or self._first_shape_off:
            # the person's shell on a node, whose registry has no such repo and which has no `org.yml`
            # (§4.7 *Entries*, TD-1404): the seat is resolved from the records, as a session's call is. After the
            # cut-over a caller's list of teams is the first shape's, and only a built-in seat is read (§4.9d, §4.9e)
            found_seat = await self._question_seat(team=pick, repo=name, entry=True)
            team = str(found_seat.team or "").strip()
            pick = team if pick else ""
            seat = self._address(found_seat)
            order = [{"team": str(r.team), "seat": self._address(r)} for r in self._entry_seats(name)]
        else:
            servicing = [t for t in teams if isinstance(t, dict) and str(t.get("team") or "").strip()]
            if not servicing:
                raise RpcError(f"no team services {name}: there is no techlead seat to hand it to (design §4.10)")
            if pick:
                to = next((t for t in servicing if str(t["team"]).strip().casefold() == pick.casefold()), None)
                if to is None:
                    names = ", ".join(str(t["team"]).strip() for t in servicing)
                    raise RpcError(f"{pick} does not service {name}: its teams are {names} (design §4.10)")
                pick = str(to["team"]).strip()
            else:  # a blank pick: the first team whose techlead seat is able and not held, else the first with a seat
                seated = [t for t in servicing if str(t.get("seat") or "").strip()]
                to = next((t for t in seated if self._seat_id_takes(str(t["seat"]).strip())), None)
                to = to or (seated or servicing)[0]
                order = [{"team": str(t["team"]).strip(), "seat": str(t["seat"]).strip()} for t in seated]
            team = str(to["team"]).strip()
            seat = str(to.get("seat") or "").strip()
            if not seat:
                raise RpcError(f"{team} has no techlead seat: there is nobody to hand the entry to (design §4.9b)")
        folder = await asyncio.to_thread(agent_common.draft_folder, draft, "entry_add") if draft else None
        # the debt and the envelope's fields, landed by the send itself, so no window leaves a sent handed ask
        # without them (§4.10, TD-1660)
        entry: dict[str, Any] = {"repo": name, "type": kind, "team": team, "priority": rank, "picked": bool(pick)}
        if len(order) > 1 and not pick:  # one team: there is nowhere else to move it
            entry["teams"] = order  # where a move goes when its seat cannot answer (§4.9b *A question already waiting*)
        if refs:
            entry["refs"] = [str(r).strip() for r in refs if str(r).strip()]
        if key:
            entry["key"] = key
            entry["handed_at"] = now_iso()  # the first send's, which a move's copy keeps (§4.5 screen 12, TD-1660)
        if str(doer or "").strip():
            entry["doer"] = str(doer).strip()
        if approved:
            entry["approved"] = approved
        if title:
            entry["title"] = str(title)
        if owner:
            entry["owner"] = str(owner)
        # a hand-off's subject is the board line's own text, its second line, never the relay line (TD-1660)
        own = words.split("\n", 2)[1].strip() if key and not intaken and "\n" in words else ""
        if intaken:  # its title, else its first line: never the second, which is the person's own words (§4.9f)
            own = str(title or "").strip() or words.split("\n", 1)[0].strip()
        sent = await self._msg(
            PERSON,
            words,
            [seat],
            "ask",
            None,
            None,
            None,
            None,
            subject=mail.clip_subject(own) if own else None,
            handed=True,
            entry=entry,
        )
        mid = (sent.get("entry") or {}).get("id")
        if not mid:
            raise RpcError(f"the entry was not delivered to {seat}")
        # a seat closed and started again under its name is followed to the record that took it (review of #764)
        seat = next(iter(sent.get("delivered") or ()), seat)
        # no bound: an entry never lapses (§4.10)
        self._mark(mid, bound=None, draft=draft or None)
        if folder is not None:  # the form's files are the ask's, kept `runs_keep_days` from now (§4.4, TD-630)
            try:
                await asyncio.to_thread(agent_common.claim_draft, folder, f"hand:{mid}", datetime.now(UTC))
            except (OSError, RpcError) as e:  # the ask is sent: it stands, the draft unclaimed
                log.warning("entry_add %s: could not claim %s: %s", mid, folder.name, e)
        await self._push_changes()
        log.info("entry_add: %s handed to %s (%s, %s)", mid, seat, name, kind)
        return {
            "id": mid,
            "to": seat,
            "team": team,
            "repo": name,
            "type": kind,
            "priority": rank,
            "read_when": self._entry_read_when(seat, sent),
        }

    def _entry_session(self, caller: Any, repo: Any, draft: Any) -> Session | None:
        """Who calls `entry_add` (design §4.10 *An entry handed to a seat*, §4.7 *Entries*): None for
        the person, the person's own shell included — the handed entry; the caller's record for a
        session naming a repo, which `_entry_request` serves only for another repo than its own. Any
        other session is refused as a person's own act, and a session's call carrying a draft in words."""
        graph = self._graph()
        if mail.as_person(caller, graph):
            return None
        me = graph.get(str(caller))  # as `msg` reads its sender: a forwarded caller is `id@host` already
        if me is None or not str(repo or "").strip():
            agent_common.person_only(caller, ENTRY_ACT, "§4.9 *Add an entry to the ledger*", graph)
        if draft:
            raise RpcError(
                f"{caller} cannot attach a draft: a draft folder is the person's form's (design §4.7 *Entries*)"
            )
        return me

    async def _entry_request(
        self, me: Session, repo: str, type: str, text: str, team: str, priority: str
    ) -> dict[str, Any]:
        """A session's ledger request for another repo (design §4.7 *Entries*, §4.10 *An entry handed
        to a seat*; TD-995, TD-1000 slice 3): its own `ask` to the repo's question seat, resolved from
        the records as `ao msg --repo` is (`team` choosing), through the same gate as `msg` — so the
        open-question limit and every depth bound hold — carrying `entry` and **not** `handed`, with
        no bound: the seat replies once its PR is merged, and the open `ask` holds it on call. The
        caller's own repo — the seat record's `repo` is the caller's, on the same host — is refused
        as the person's own act is: a session writes its own entry on its branch."""
        kind = str(type or "").strip().lower()
        if kind not in ENTRY_TYPES:
            raise RpcError(f"an entry is {' or '.join(ENTRY_TYPES)}, not {type!r} (cadence §2.11)")
        rank = str(priority or "").strip().lower() or "medium"
        if rank not in ENTRY_PRIORITIES:
            raise RpcError(f"an entry's priority is {', '.join(ENTRY_PRIORITIES)}, not {priority!r} (design §4.10)")
        words = str(text or "").strip()
        if not words:
            raise RpcError("the entry has no words: say what it is — a title is enough")
        own = me.repo and os.path.normpath(me.repo)
        try:
            seat = await self._question_seat(team=team, repo=repo, entry=True)
        except RpcError:
            # a repo of its own name that resolves to no one seat is its own first: the branch is the answer
            if own and Path(own).name == str(repo).strip():
                agent_common.person_only(me.id, ENTRY_ACT, "§4.9 *Add an entry to the ledger*", {})
            raise
        if own and os.path.normpath(seat.repo or "") == own and (seat.host or self.host) == (me.host or self.host):
            agent_common.person_only(me.id, ENTRY_ACT, "§4.9 *Add an entry to the ledger*", {})
        sender = self._address(me)
        sent = await self._msg(sender, words, [self._address(seat)], "ask", None, None, None, None)
        mid = (sent.get("entry") or {}).get("id")
        if not mid:
            raise RpcError(f"the entry request was not delivered to {self._address(seat)}")
        to = next(iter(sent.get("delivered") or ()), self._address(seat))
        name = Path(str(seat.repo)).name
        self._mark(
            mid,
            entry={
                "repo": name,
                "type": kind,
                "team": str(team or "").strip() or str(seat.team or "").strip(),  # blank: the seat's (§4.10)
                "priority": rank,
                "picked": bool(str(team or "").strip()),
            },
            bound=None,
        )
        await self._push_changes()
        log.info("entry_add: %s asked %s for an entry in %s (%s)", sender, to, name, kind)
        return {
            "id": mid,
            "to": to,
            "team": seat.team,
            "repo": name,
            "type": kind,
            "priority": rank,
            "read_when": self._entry_read_when(to, sent),
        }

    def _entry_read_when(self, seat: str, sent: dict[str, Any] | None = None) -> str:
        """*When it is read* for a handed entry (§4.10): an `ask`'s sentence without a bound. `seat` is the record
        the send delivered to; `sent` the send's reply, whose `seat_choice` names a scaled seat's choice (§4.9 *Mail
        to a scaled seat*, TD-1547): a fill, or mail its own record took, reads as the seat's own record, with
        §4.10's scaled-seat rows (`extras`), as the send's own sentence does."""
        addr = self._addr(seat)
        choice = ((sent or {}).get("seat_choice") or {}).get(addr) or {}
        words = choice.get("extras") or None
        own = str(choice.get("seat") or "")
        graph = self._graph()
        d = graph.get(addr)  # the delivered record, whose facts the sentence states, as the send's own does
        s = (graph.get(self._addr(own)) or d) if own and (addr == own or "fill" in (words or {})) else d  # reads as
        down = d is not None and d.host != self.host and not (self.links.get(d.host) or {}).get("up")
        rings = d is not None and getattr(adapters.find(d.adapter), "composer", None) is not None
        # a modal limit has no reset to name (§4.3, TD-944): read off a record of this host alone
        modal = d is not None and d.host == self.host and agent_common.limit_is_modal(d, adapters.find(d.adapter))
        held = self._held_words(d) if d is not None else None  # §6 rule 3 *A stopped team's seats are held*
        return mail.read_when(
            s,
            "ask",
            datetime.now(UTC),
            seat=s is None,
            unreachable=down,
            rings=rings,
            lapses=False,
            modal_limit=modal,
            held=held,
            extras=words,
        )

    async def rpc_board_reply(
        self,
        board: str,
        line: int | None = None,
        text: str = "",
        reply: str = "",
        refs: list[str] | None = None,
        key: str = "",
        caller: Any = None,
        hand: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """**Reply** on a board row (design §4.4 *Board write-back*, §4.5a *Due strip / Inbox board
        row → Reply*; TD-142 slice 1): the person's words appended to the item's own line as
        ` — <name>, <date>: <reply>` and committed as ledgerboard's
        `shiftlead: reply <head> (session <name>)`,
        refused as `board_edit` refuses, and found by `key` as it finds one. The line stays open and
        counted: a reply is not Done.

        Then the mail half (TD-142 slice 2): each live record holding an unexpired declared lease
        on one of the line's `refs` (the reader's, handed in by the page) gets one `note` from the
        person, `about` that reference and marked `handed`, so it owes an outcome (§4.10 *A board
        reply owes an outcome too*). Nobody holding one is mailed nothing. Words that fill a form on an open,
        undecided `decide` or `look` line (or a `watch` with the look's pair) are that form's decide instead, read
        inside the write-back (`board.reply_fills`, §4.4 *A Reply that fills a form decides*, TD-1698): answered
        `{decided: <answer>, action: decide, ...}`, nobody mailed, the press mark turned to the decide. The file half is
        written first; a refused send is said in `note` and `mail_refused`, never raised, since
        the line is committed and a second press would write it twice. `sent` is `[{session, id,
        ref}]`, `session` the holder's name."""
        agent_common.person_only(caller, "reply on the board", "§4.4", self._graph())
        root, want = self._board_root(board)
        self._board_served(root)
        if line is None and not key and not str(text or "").strip():  # its words name it too (TD-1881)
            raise RpcError("a board reply names the item's line or its id (design §4.4)")
        try:
            at: int | None = int(line) if line is not None else None
        except (TypeError, ValueError):
            if not key:
                raise RpcError("a board reply names the item's line (design §4.4)") from None
            at = None  # a line it cannot read, and the line's id: found by the id
        loop = asyncio.get_running_loop()
        async with self._applying_mark(root, str(key or ""), "reply", reply) as token:  # drawn as it lands (TD-1508)

            def turned(filled: str) -> None:  # from the worker thread: the reading made it a decide (TD-1698)
                loop.call_soon_threadsafe(self._remark, token, "decide", filled)

            try:
                done = await asyncio.to_thread(
                    board_mod.write_back, root, at, text, "reply", None, reply=reply, key=str(key or ""),
                    on_decide=turned,
                )  # fmt: skip
            except (TypeError, ValueError):
                raise RpcError("a board reply names the item's line (design §4.4)") from None
            except board_mod.Refused as e:
                raise RpcError(str(e)) from None
            log.info("board %s: %s", root, done["message"])
            await self._reread_board(root)
        if done.get("decided"):
            # the Reply filled a form and decided the line (§4.4 *A Reply that fills a form decides*, TD-1698): no
            # lease holder is mailed and no reply trail line is written — the decided line is the work order
            said = str(done["decided"])
            handed = await self._hand_on(root, str(done.get("key") or key), hand, said) if hand else None
            more = {"handed": handed} if handed else {}
            return {"board": str(want), "line": done.get("line", at), "action": "decide", **done, **more}
        text = str(done.get("text") or text)  # the line found, by its id where the press named one
        head = ledgerboard.bold_head(text) or " ".join(text.split())
        by = await asyncio.to_thread(board_mod.author, root)
        # the mail half and the trail line are the home's, served there with the same words
        sent, refused = await self._board_reply_mail(head, by, reply, refs, root.name)
        note = reply_note(sent, refused)
        return {
            "board": str(want),
            "line": done.get("line", at),
            "action": "reply",
            **done,
            "sent": sent,
            "note": note,
            **({"mail_refused": refused} if refused else {}),
        }

    async def _board_reply_mail(
        self, head: str, by: str, reply: str, refs: list[str] | None, repo: str
    ) -> tuple[list[dict[str, str]], list[str]]:
        """The mail half where it is served (§4.4a): the mailbox, the lease records, the `handed`
        mark and the trail are the home's, so a node that wrote the board hands this half to the
        home as `board_reply_hand` — with no refs too, for the trail line (§4.5a) — and mails
        nobody while the link is down, saying so when there was someone to mail. The file half
        stays where the repos registry holds the repo (§4.4)."""
        if self.mode == "home":
            got = await self.rpc_board_reply_hand(head=head, by=by, reply=reply, refs=refs, repo=repo)
            return got["sent"], got["refused"]
        if not self.home_reachable():
            if not board_refs(refs):
                return [], []
            return [], [f"mail is the home's: {self.home} (home) is unreachable from {self.host}"]
        params = {"head": head, "by": by, "reply": reply, "refs": refs, "repo": repo}
        out = await self._forward(0, "board_reply_hand", params, None)
        if "error" in out:
            if not board_refs(refs):  # nobody to mail: only the trail line was lost (review of #1043)
                log.info("board reply: the trail line was not written at %s: %s", self.home, out["error"])
                return [], []
            return [], [f"mail is the home's: {out['error']}"]
        got = out.get("result") or {}
        return list(got.get("sent") or ()), list(got.get("refused") or ())

    async def rpc_board_reply_hand(
        self,
        head: str = "",
        by: str = "",
        reply: str = "",
        refs: list[str] | None = None,
        repo: str = "",
        caller: Any = None,
    ) -> dict[str, Any]:
        """A board reply's mail half (§4.5a *Inbox board row → Reply*, TD-142 slice 2), served at
        the home (`modes.HOME_EDITS`): one `note` from the person, `about` the ref and marked
        `handed`, to each live lease holder on the line's `refs` — a holder of two refs mailed
        once, about the first. The person's alone, as `board_reply` is; `board_reply` calls it
        after its commit, a node's over the link. Returns `{sent: [{session, id, ref}], refused:
        ["<name> (holds <ref>): <why>"]}`, a refused send said, never raised. With `repo` (the
        board's checkout's name) it also writes the trail line, in the result's words (`reply_note`)."""
        agent_common.person_only(caller, "reply on the board", "§4.4", self._graph())
        head = " ".join(str(head or "").split())
        if len(head) > BOARD_HEAD_CHARS:
            head = head[: BOARD_HEAD_CHARS - 1].rstrip() + "…"
        words = " ".join(str(reply or "").split())
        body = f"board: {head}\n\n{by}: {words}"
        if len(body.encode()) > mail.TEXT_CAP:
            body = body.encode()[: mail.TEXT_CAP - 3].decode(errors="ignore") + "…"
        sent: list[dict[str, str]] = []
        refused: list[str] = []
        seen: set[str] = set()
        for ref in board_refs(refs):
            for addr in self._lease_holders(ref, repo):
                if addr in seen:
                    continue
                seen.add(addr)
                r = self._graph().get(addr)
                name = (r.name if r is not None else "") or addr
                try:
                    got = await self._msg(PERSON, body, [addr], "note", ref, None, None, None)
                except RpcError as e:
                    refused.append(f"{name} (holds {ref}): {e}")
                    continue
                if mid := (got.get("entry") or {}).get("id"):
                    self._mark(mid, handed=True)  # work the person handed on: it owes an outcome (§4.10)
                # a seat started again under its name is followed to the record that took it (review of #764)
                to = next(iter(got.get("delivered") or ()), addr)
                r = self._graph().get(to)
                sent.append({"session": (r.name if r is not None else "") or name, "id": to, "ref": ref})
        if sent:
            await self._push_changes()
        if repo:
            self._trail_reply(repo, head, by, words, reply_note(sent, refused))
        return {"sent": sent, "refused": refused}

    async def _board_add(
        self, root: Path, board: Path, text: str, due: str | None, entry: str | None, caller: Any
    ) -> dict[str, Any]:
        """`board_edit` with `action: add` (above): the entry checked, the line written and
        committed, then the entry dismissed. The sender named on the line is the entry's session
        by name and host, `n/a` for the person or a `system` note."""
        if not entry:
            raise RpcError("Put on the board names the Inbox entry it comes from (design §4.5a)")
        # One press per entry at a time: a retried request must not write the line twice. Taken
        # before the first await, so the check and the mark are one step on the loop.
        if entry in self._board_adding:
            raise RpcError(f"{entry} is already being put on the board")
        self._board_adding.add(entry)
        try:
            return await self._board_add_one(root, board, text, due, entry, caller)
        finally:
            self._board_adding.discard(entry)

    async def _board_add_one(
        self, root: Path, board: Path, text: str, due: str | None, entry: str, caller: Any
    ) -> dict[str, Any]:
        mail_entry = next((e for e in self.person_inbox if e.id == entry), None)
        trail_row = next((t for t in self.trail if t.get("id") == entry), None)
        if mail_entry is None and trail_row is None:
            raise RpcError(f"the person inbox holds no entry {entry}")
        if mail_entry is not None and mail_entry.open:
            raise RpcError(
                f"{entry} is an open {mail_entry.kind}: a question waiting on you is answered, declined or "
                "snoozed — Put on the board is for FYI rows (design §4.5a)"
            )
        sid = mail_entry.from_ if mail_entry is not None else str(trail_row.get("sid") or "")
        rec = self._graph().get(sid) if sid else None
        name = rec.name if rec else (str(trail_row.get("name") or "") if trail_row else "") or None
        if mail_entry is not None and mail_entry.from_ in (PERSON, mail.SYSTEM):
            name = None
        host = (rec.host if rec else "") or self.host
        context = mail_entry.about if mail_entry is not None else None
        if self._is_moved(root):  # **Make it an entry** (§4.4b): an entry of its own, never a line
            async with self._applying_mark(str(root), f"mail:{entry}", "add", text):
                done = await self._make_entry(root, text, str(due or ""), context)
        else:
            # an operation on the mail entry (§4.4 *A press is an operation*, TD-3193): the write and its re-read
            done = await self._board_line(root, entry, text, due, name, host, context)
        out: dict[str, Any] = {"board": str(board), "action": "add", "due": due, **done}
        try:
            out["dismissed"] = (await self.rpc_inbox_dismiss(msg=[entry], caller=caller))["dismissed"]
        except RpcError as e:
            # The line is committed, so the press succeeded; the row staying is said, not raised, so
            # a second press is not taken for a first (review of PR #578).
            out["dismissed"], out["dismiss_refused"] = [], str(e)
        await self._push_changes()
        return out

    async def _board_line(
        self,
        root: Path,
        entry: str,
        text: str,
        due: str | None,
        name: str | None,
        host: str,
        context: str | None,
    ) -> dict[str, Any]:
        async with self._applying_mark(str(root), f"mail:{entry}", "add", text):
            try:
                done = await asyncio.to_thread(
                    board_mod.add, root, text, str(due or ""), session=name, host=host, context=context
                )
            except board_mod.Refused as e:
                raise RpcError(str(e)) from None
            log.info("board %s: %s", root, done["message"])
            await self._reread_board(root)
        return done

    def _is_moved(self, root: str | Path) -> bool:
        """Whether the home's reading of the repo at `root` is a moved ledger's (§4.4b)."""
        view = self._repos.get(str(root)) or next(
            (
                r
                for k, r in self._repos.items()
                if isinstance(r, Mapping) and Path(str(r.get("root") or k)) == Path(root)
            ),
            None,
        )
        return bool(((view or {}).get("ledger") or {}).get("moved"))

    async def _take_id(self, root: str | Path) -> tuple[str, str | None]:
        """One id of the repo at `root` from the counter, with its take's nonce, for an entry the home files."""
        view = self._repos.get(str(root)) or {}
        got = await self.rpc_td_next(repo=str(view.get("name") or Path(root).name), count=1)
        if not got.get("reserved") or not got.get("ids"):
            raise RpcError(f"no id could be taken for the entry: {got.get('why') or 'none was given'}")
        return str(got["ids"][0]), got.get("id_take")

    async def _make_entry(self, root: Path, words: str, due: str, context: str | None) -> dict[str, Any]:
        tid, take = await self._take_id(root)
        about = f"It is about {context}." if context else ""
        try:
            done = await asyncio.to_thread(
                board_moved.step_entry, root, tid, words, ledger_mod.PERSON_OWNER, context=about, due=due, take=take
            )
        except board_mod.Refused as e:
            raise RpcError(str(e)) from None
        log.info("ledger %s: %s", root, done["message"])
        await self._reread_board(root)
        return done

    async def _left_answer(self, root: Path, e: MailEntry, answer: str, ref: str) -> dict[str, Any]:
        """An orphaned question's answer in a moved repo (§4.4b): on the entry `ref` it was about, or one of its own."""
        question = board_moved.left_question(e.text, list(e.answers or ()))
        first = " ".join(e.text.strip().split("\n\n", 1)[0].split())
        write = functools.partial(
            board_moved.left_answer, root, ledger_mod.PERSON_OWNER, question, answer, about=ref
        )  # fmt: skip
        try:
            done = await asyncio.to_thread(write)
            if done.get("needs"):
                tid, take = await self._take_id(root)
                done = await asyncio.to_thread(write, tid=tid, title=board_moved.title_of(first), take=take)
        except board_mod.Refused as err:
            raise RpcError(str(err)) from None
        log.info("ledger %s: %s", root, done["message"])
        await self._reread_board(root)
        return done

    def _lease_holders(self, ref: str, repo: str = "") -> list[str]:
        """Every live record with an unexpired declared lease on `ref` of the repo `repo` (design §4.8, `LEASE_TTL`;
        a bare `ref` with no `repo` is every repo's), by graph address — who still holds the work a question is
        about."""
        now = datetime.now(UTC)
        want = mail.claim_key(ref, repo)
        out = []
        for addr, r in self._graph().items():
            if r.state in ("exited", "closed", "scheduled"):
                continue
            theirs = self._claim_repo(r)
            for p in r.progress:
                if p.status == "claimed" and p.source == "declared" and mail.same_claim(want, p.ref, theirs):
                    try:
                        fresh = now - _parse(p.at) < LEASE_TTL
                    except ValueError:
                        fresh = False
                    if fresh and addr not in out:
                        out.append(addr)
        return out

    async def _answer_orphan(self, e: MailEntry, answer: str, reason: str, picked: int | None = None) -> dict[str, Any]:
        """The person's answer to an **orphaned** question (design §4.10 *A question about a
        reference outlives its asker*, TD-216): Reply, a suggested answer or *Go with it*. Two
        things, in order. **The board**: one line at the top of the open items of the asker's
        repo's board — the question's first paragraph and the answer — by the write-back's second
        add (§4.4); a refused write refuses the press and touches nothing. **The holders**: a
        `note` from the person, `about` the reference and marked `handed`, to every live record
        with a lease on it, which owes an outcome as a handed board reply does — and to **the closed
        asker's own record** (TD-271), where it waits for the record the name's next create puts
        there, which keeps the mail; with neither (the asker forgotten, nobody holding), nothing is
        mailed and nothing is owed. Then the entry closes `replied` or `go_with_it`. One press per
        entry at a time, as *Put on the board*."""
        if not e.open:
            raise RpcError(f"{e.id} is already closed ({e.closed_reason})")
        self._being_answered(e.id)
        self._board_adding.add(e.id)
        try:
            # an operation on the mail entry (§4.4 *A press is an operation*, TD-3193): it writes origin
            async with self._applying_mark("", f"mail:{e.id}", "decide", answer):
                return await self._answer_orphan_one(e, answer, reason, picked)
        finally:
            self._board_adding.discard(e.id)

    def _node_asker(self, o: Mapping[str, Any]) -> str:
        """The node an orphaned question's asker ran on, or "" for one on the home (§4.10, TD-2562)."""
        host = str(o.get("host") or "")
        return host if host and host != self.host else ""

    async def _orphan_board(self, o: Mapping[str, Any], stamped: Any = None) -> tuple[str, str]:
        """The home's checkout of a **node's** asker's repo (design §4.10 *Where the person's answer goes while it is
        orphaned*, TD-2562): `(name, root)`, the pair (`orphaned.host`, `orphaned.repo`) named through that host's
        roster (`_roots_of`, `queue.record_repo`), else the entry's own stamped `repo` (`stamped`), and that name's root
        in the home's registry (`queue.repo_roots`); `root` "" where the home holds no checkout of it, `name` "" where
        nothing names it. The press, and the person inbox's read (`orphaned.board`), name the board by it."""
        names = queue_mod.repo_roots(self._repos)
        path = str(o.get("repo") or "")
        name = ""
        if path:
            name = queue_mod.record_repo(path, None, await self._roots_of(o.get("host")), names) or ""
        name = name or str(stamped or "")
        return name, names.get(name, "") if name else ""

    def _no_checkout(self, o: Mapping[str, Any], name: str) -> str:
        """The words of a node's asker whose repo the home holds no checkout of (§4.10, TD-2562)."""
        label = name or str(o.get("repo") or "").rstrip("/").rsplit("/", 1)[-1] or "its repo"
        return f"{label} on {self._node_asker(o)} has no checkout on this host"

    async def _orphan_repo(self, e: MailEntry) -> tuple[str, str]:
        """The checkout an orphaned question's answer is written in (§4.10 *Where the person's answer goes while it is
        orphaned*): `(path, "")`, its asker's repo, a node's asker's being the home's checkout of it by name (TD-2562);
        `("", words)` where there is none, `words` the press's refusal."""
        o = dict(e.orphaned or {})
        repo = str(o.get("repo") or "")
        if not repo:
            return "", (
                f"{e.id}'s asker had no repo, so there is no board to write your answer on: Delete declines it "
                "(design §4.10)"
            )
        if self._node_asker(o):  # a node's path is not the home's: its checkout here, by name (TD-2562)
            name, home_root = await self._orphan_board(o, e.repo)
            if not home_root:
                return "", (
                    f"{self._no_checkout(o, name)}, so there is no board to write your answer on: register one here, "
                    "or Delete declines it (design §4.10)"
                )
            repo = home_root
        return repo, ""

    async def _orphan_live_check(self, e: MailEntry) -> bool:
        """Whether an orphaned build stage's look is a **live check's** (§4.10 *A live check's look keeps the road
        above*, TD-2562): its repo's reading shows its reference open with `Kind: live-check`. A look with no repo,
        a repo the home cannot read, and any other question, are none."""
        o = dict(e.orphaned or {})
        if not (e.shots and o.get("build")):
            return False
        repo, _ = await self._orphan_repo(e)
        if not repo:
            return False
        try:
            root, _ = self._board_root(str(Path(repo) / workorders.board_rel(repo)))
        except RpcError:
            return False
        return self._live_check(str(root), str(o.get("ref") or e.about or ""))

    async def _answer_orphan_one(self, e: MailEntry, answer: str, reason: str, picked: int | None) -> dict[str, Any]:  # noqa: C901 — TD-3722
        o = dict(e.orphaned or {})
        ref = str(o.get("ref") or e.about or "")
        # a build stage's look (§4.10 *A build stage's look is read by a job*, TD-2562): Works closes it, before any
        # board is asked for; any other answer is a decided line a job takes. A live check's look keeps the open
        # line's road whatever the answer, since its own `decide` item moves it
        build = bool(e.shots) and bool(o.get("build")) and not await self._orphan_live_check(e)
        if build and mail.is_works(e.default if reason == "go_with_it" else answer):
            got = self._orphan_works(e, reason, picked)
            await self._push_changes()
            return got
        repo, refused = await self._orphan_repo(e)
        if refused:
            raise RpcError(refused)
        root, board = self._board_root(str(Path(repo) / workorders.board_rel(repo)))
        first = " ".join(e.text.strip().split("\n\n", 1)[0].split())
        today = datetime.now().date().isoformat()
        moved = self._is_moved(root)
        if build and not moved:
            return await self._orphan_decided(e, answer, reason, picked, root, board, first, ref, today)
        if moved:
            done = await self._left_answer(root, e, answer, ref)
            board = None
        else:
            done = await self._orphan_line(root, e, o, answer, first, today)
        here = mail.claim_repo({"repo": str(root)}, queue_mod.repo_roots(self._repos))
        holders = self._lease_holders(ref, here) if ref else []
        # the asker's own name is a holder too (TD-271): its closed record keeps the note for the
        # next create under the name. A forgotten one is gone, one a holder already is gets one, and
        # a superseded one was never orphaned (its questions moved with the conversation)
        r = self._graph().get(e.from_)
        asker = e.from_ if r is not None and not r.superseded_by and e.from_ not in holders else ""
        how = str(o.get("how") or "closed")
        # where the answer is written: the entry it is on, in a moved repo (§4.4b), with no board line to close
        where = (
            f"It is written on {done['id']} of {root.name}'s ledger, as that entry's answered question."
            if moved
            else f"It is on {root.name}'s board too — close that line when you have carried it out."
        )
        text = (
            f"{answer}\n\nThe person's answer to {e.id}, which {o.get('name') or e.from_} asked about {ref} "
            f'before its session was {how}: "{first[:600]}". {where}'
        )
        if len(text.encode()) > mail.TEXT_CAP:  # the answer alone is within the cap; the quote is not counted
            text = text.encode()[: mail.TEXT_CAP - 3].decode(errors="ignore") + "…"

        async def hand(to: list[str]) -> tuple[list[str], str]:
            """One `handed` note; a refusal is said beside the press, never raised: the line is
            committed, so a second press would write it twice (as `_board_add_one`)."""
            try:
                got = await self._msg(PERSON, text, to, "note", ref, None, None, None)
            except RpcError as err:
                return [], str(err)
            if mid := (got.get("entry") or {}).get("id"):
                self._mark(mid, handed=True)  # it owes an outcome, as a handed board reply does (§4.10)
            return list(got.get("delivered") or to), ""

        # two sends, so the asker's mailbox filled to depth never keeps the note from the holders
        sent, mail_refused = await hand(holders) if holders else ([], "")
        left, asker_refused = await hand([asker]) if asker else ([], "")
        at = now_iso()
        self._close_entry(e.id, reason, at)
        self._question_end(e, "answered")  # work for the asker's team, if it wound down (§6 rule 8)
        # Nobody is left to report what became of it: the entry's own debt is settled here, and the
        # handed note carries it on to whoever holds the work (§4.10 *Outcomes*).
        on = f"on {done['id']}" if moved else "on the board"
        settled = f"answered {on}" + (f", sent to {', '.join(sent)}" if sent else "")
        toast = f"written {on}" + (f" · sent to {', '.join(sent)} (holds {ref})" if sent else "")
        if mail_refused:
            settled += f"; not sent to {', '.join(holders)}: {mail_refused}"
            toast += f" · not sent to {', '.join(holders)} (holds {ref}): {mail_refused}"
        name = o.get("name") or asker
        if left:
            settled += f", left in {name}'s mailbox"
            toast += f" · left in {name}'s mailbox for its next run"
        elif asker_refused:
            settled += f"; not left in {name}'s mailbox: {asker_refused}"
            toast += f" · not left in {name}'s mailbox: {asker_refused}"
        self._mark(e.id, outcome={"state": "asker_gone", "text": settled, "at": at, "by": ""}, answer=picked)
        await self._push_changes()
        return {
            "id": PERSON,
            "msg": e.id,
            "closed": e.id,
            "closed_reason": reason,
            "board": str(board) if board else "",
            **done,
            "sent": sent,
            "delivered": sent,
            **({"asker": asker} if left else {}),
            "note": toast,
            **({"mail_refused": mail_refused} if mail_refused else {}),
            **({"asker_refused": asker_refused} if asker_refused else {}),
        }

    def _live_check(self, root: str, ref: str) -> bool:
        """Whether the repo's reading shows `ref` open with `Kind: live-check` (§4.10, TD-2562): such an entry already
        waits on the person by its own `decide` item, so its look keeps the open line's road. A reading that cannot be
        had is no live check."""
        view = self._repos.get(root) or next(
            (r for k, r in self._repos.items() if isinstance(r, Mapping) and str(r.get("root") or k) == root), None
        )
        entries = (((view if isinstance(view, Mapping) else {}).get("ledger") or {}).get("entries")) or ()
        names = entryid.prefixes_of(Path(root).name)
        return any(
            isinstance(x, Mapping) and entryid.same(x.get("id"), ref, names) and x.get("kind") == "live-check"
            for x in entries
        )

    def _orphan_works(self, e: MailEntry, reason: str, picked: int | None) -> dict[str, Any]:
        """An orphaned build stage's look answered *Works* (§4.10 *A build stage's look is read by a job*, TD-2562):
        closed, nothing written and nobody mailed, its outcome `asker_gone`."""
        at = now_iso()
        self._close_entry(e.id, reason, at)
        said = "answered Works: nothing more is owed"
        self._mark(e.id, outcome={"state": "asker_gone", "text": said, "at": at, "by": ""}, answer=picked)
        return {
            "id": PERSON,
            "msg": e.id,
            "closed": e.id,
            "closed_reason": reason,
            "sent": [],
            "delivered": [],
            "works": True,
            "note": "closed: nothing more is owed",
        }

    async def _orphan_line(
        self, root: Path, e: MailEntry, o: Mapping[str, Any], answer: str, first: str, today: str
    ) -> dict[str, Any]:
        """The orphaned question's answer as a board line, read at once (§4.4 *Every write the home lands*, TD-1508)."""
        try:
            done = await asyncio.to_thread(
                board_mod.add,
                root,
                first,
                today,
                session=str(o.get("name") or "") or None,
                host=str(o.get("host") or "") or self.host,
                context=e.about,
                answer=answer,
            )
        except board_mod.Refused as err:
            raise RpcError(str(err)) from None
        log.info("board %s: %s", root, done["message"])
        await self._reread_board(root)
        return done

    async def _orphan_decided(
        self,
        e: MailEntry,
        answer: str,
        reason: str,
        picked: int | None,
        root: Path,
        board: Path,
        first: str,
        ref: str,
        today: str,
    ) -> dict[str, Any]:
        """Any other answer to an orphaned build stage's look (§4.10 *A build stage's look is read by a job*, TD-2562):
        one **decided** line, as the answer to a ledger entry is (`board.add_decided`) — its title the question's first
        paragraph, its `Context:` the reference, its answers and default the question's, `Decided:` the answer — so the
        board-answers job carries it out. Nobody is mailed, and no team's `work_waiting` is written: the line is the
        work. A refused write refuses the press and touches nothing."""
        read = mail.read_answers({"answers": list(e.answers), "default": e.default, "kind": e.kind})
        labels = [str(a) for a in read.get("answers") or ()]
        cons = [str(c) for c in read.get("consequences") or [""] * len(labels)]
        lines = [f"{lab}{mail.CONSEQUENCE_SEP}{c}" if c else lab for lab, c in zip(labels, cons, strict=False)]
        default = read.get("recommended") if lines else None
        try:
            done = await asyncio.to_thread(
                board_mod.add_decided, root, first, ref, lines, default, " ".join(answer.split()), today
            )
        except board_mod.Refused as err:
            raise RpcError(str(err)) from None
        log.info("board %s: %s", root, done["message"])
        await self._reread_board(root)
        at = now_iso()
        self._close_entry(e.id, reason, at)
        said = f"decided on {root.name}'s board: a session picks it up"
        self._mark(e.id, outcome={"state": "asker_gone", "text": said, "at": at, "by": ""}, answer=picked)
        await self._push_changes()
        return {
            "id": PERSON,
            "msg": e.id,
            "closed": e.id,
            "closed_reason": reason,
            "board": str(board),
            **done,
            "sent": [],
            "delivered": [],
            "note": "written on the board: a session picks it up",
        }

    async def rpc_ledger_decide(  # noqa: C901 — TD-3722
        self,
        repo: str,
        id: str,
        words: str = "",
        answer: int | None = None,
        go: bool = False,
        road: str = "",
        form: int | None = None,
        lift: bool = False,
        caller: Any = None,
        builds: list[str] | None = None,
        until: str = "",
    ) -> dict[str, Any]:
        """The person's answer to a ledger entry that waits on them (design §4.5 screen 6 *The ledger's
        entries that wait on you*, §4.5a *Inbox row: ledger entry*, TD-565): one of its answers by
        index (`answer`), its default (`go`, **Go with it**) or the Reply's `words`, written as one
        decided line at the top of the repo's open board items by the second add's road (§4.4 *Board
        write-back*) — `Context:` the id, committed as `shiftlead: append <title> (session n/a)` — so it
        is a work order at once. `repo` is the checkout the home's repo facts key it by; the entry is
        read from that reading, and refused when it no longer sorts *for you* or an open decided line
        already names it. An answer writes no ledger file and lifts no gate: on an entry carrying `decision (<p>)` the
        gate stands while its session acts on the line (§4.4 *Every other answer leaves the gate standing*) — save the
        gate's own pair (`queue.gate_pair`, TD-2186): on an entry with an `**Ask:**` and no `**Answers:**`, `answer`
        0 is **Go** and 1 **Not yet**, written as the gate sweep's own line decided (`board.add_gate_decided`), so a
        Go is the decide lift and a Not yet closes the line `— kept waiting.`; the Reply's words take the road above.
        `lift`
        is **Lift the hold**'s press alone (§4.4 *Board write-back*: *Lift the hold is a lift on the press*, TD-1829):
        it writes no line and lifts the gate itself (`_press_lift`), refused beside a `road`, an `answer` or `go`.
        `builds` is the held builds a page's **Go now** drew (an empty list where it drew a plain **Lift the hold**,
        §4.4 *Go now lifts the design and its builds*, TD-2027), taken with `lift` alone; none (the CLI) lifts the set
        as the home reads it.
        The repo's work orders are read again
        once the line lands, so the row leaves on the next poll. `road` is **Done…** (`done`) or **Back to
        design…** (`design`) on any open row (`_ledger_road`, TD-905). A person's session passes for a road
        alone (`mail.PERSON_SESSION`, §4.8 *A person's session passes one of them*, TD-1117): the answer with
        no road was put to the person, and stays theirs.
        A form among its answers is filled, never pressed (§4.4 *A form's press is the decide*, TD-1698): `form` is
        the index of the form pressed, filled with `words` through ledgerboard as a board's decide fills it; an
        `answer` index naming a form, or words that are an offered form unfilled, are refused with *<head> needs
        its words*.
        **In a moved repo** (§4.4b, TD-3596) every answer is one write to the entry (`board_moved.answer`): no line is
        written, `lift` answers *Lift the hold*, **Done…** and **Back to design…** edit the entry themselves, and
        `until` is a **Not yet**'s day."""
        agent_common.person_only(
            caller, "answer a ledger entry", "§4.5", self._graph(), session_ok=bool(str(road or ""))
        )
        road = str(road or "")
        root = next((r for r in self._repos if r == repo or str(Path(r).resolve()) == str(Path(repo).resolve())), None)
        if root is None:
            raise RpcError(f"{repo} is not a repo this home reads (its repos registry)")
        view = self._repos.get(root) or {}
        name = str(view.get("name") or Path(root).name)
        id = self._typed_ref(str(id or "").strip(), root)  # type: ignore[attr-defined]
        if lift:
            if road or answer is not None or go or form is not None:
                raise RpcError("Lift the hold is a press of its own: it takes no answer, Go with it or road")
            return await self._press_lift(root, str(id or "").strip().upper(), builds=agent_mail_builds(builds))
        if builds is not None:
            raise RpcError("builds is Go now's, a lift's: it takes lift")
        if road:
            return await self._ledger_road(root, name, view, str(id or "").strip().upper(), road, words, caller)
        moved = bool((view.get("ledger") or {}).get("moved"))
        if moved:
            return await self._moved_decide(root, name, view, str(id or "").strip().upper(), words=words, answer=answer,
                                            go=go, form=form, until=str(until or "").strip())  # fmt: skip
        if until:
            raise RpcError("a day is a Not yet's, in a repo whose entries hold their questions")
        e = next(
            (
                x
                for x in ((view.get("ledger") or {}).get("entries") or [])
                if isinstance(x, dict) and x.get("id") == id and x.get("for_page") == "for-you"
            ),
            None,
        )
        if e is None:
            raise RpcError(f"{id} no longer waits on you in {name}'s ledger: reload the Inbox")
        if queue_mod.qid(name, id) in self._decided_covers():
            raise RpcError(f"{id} is already decided on {name}'s board: its session acts on it")
        self._refuse_waiting([queue_mod.qid(name, id)])  # its question waits on open work (TD-1926)
        answers = [str(a) for a in e.get("answers") or () if str(a).strip()]
        d = e.get("default")
        default = d if isinstance(d, int) and not isinstance(d, bool) and 0 <= d < len(answers) else None
        # the gate's own pair, `Go | Not yet`, on a held question with no answers of its own (§4.5 screen 6, TD-2172,
        # built by TD-2186): an `answer` is read against it, and written as the sweep's own line, decided
        pair = answer is not None and not go and self._gate_pair(name, e)
        if pair:
            answers, default = list(queue_mod.GATE_PAIR), None
        said = self._said(id, answers, default, words, answer, go, form)
        key = f"ledger:{root}:{id}"
        if key in self._board_adding:
            raise RpcError(f"{id} is already being decided")
        self._board_adding.add(key)
        try:
            today = datetime.now().date().isoformat()
            async with self._applying_mark(root, f"ledger:{queue_mod.qid(name, id)}", "decide", said):  # TD-1508
                try:
                    if pair:
                        done = await asyncio.to_thread(
                            board_mod.add_gate_decided,
                            root,
                            id,
                            str(e.get("title") or ""),
                            str(e.get("ask") or ""),
                            said,
                            today,
                        )
                    else:
                        done = await asyncio.to_thread(
                            board_mod.add_decided, root, str(e.get("title") or ""), id, answers, default, said, today
                        )
                except board_mod.Refused as err:
                    raise RpcError(str(err)) from None
                log.info("board %s: %s", root, done["message"])
                # held through the re-read: a second press in between would pass the decided check on
                # the reading from before the line (review of #1542)
                await self._reread_board(root)
        finally:
            self._board_adding.discard(key)
        return {"repo": root, "id": id, "decided": " ".join(said.split()), **done}

    @staticmethod
    def _said(
        id: str, answers: list[str], default: int | None, words: str, answer: int | None, go: bool, form: int | None
    ) -> str:
        """The words a press gives for entry `id`: its default (`go`), an answer by its index, or `words`, a form
        among the answers filled with them."""
        if go:
            if default is None:
                raise RpcError(f"{id} marks no answer (default): pick one of its answers, or Reply")
            return answers[default]
        if answer is not None:
            if isinstance(answer, bool) or not isinstance(answer, int) or not 0 <= answer < len(answers):
                raise RpcError(f"{id} has no answer {answer!r}: reload the Inbox")
            if ledgerboard.is_form(answers[answer]):
                raise RpcError(f"{_offered_head(answers[answer])} needs its words")
            return answers[answer]
        said = str(words or "")
        try:
            # a form filled (with `form`, that one; else any whose head the words begin with)
            return ledgerboard.fill_form(said, answers, form) or said
        except ledgerboard.Refused as err:
            raise RpcError(str(err)) from None

    async def _moved_decide(
        self,
        root: str,
        name: str,
        view: Mapping[str, Any],
        id: str,
        *,
        words: str,
        answer: int | None,
        go: bool,
        form: int | None,
        until: str,
    ) -> dict[str, Any]:
        """A press on a moved repo's question or step (§4.4b *An answer is one write to one file*, TD-3596). The
        entry is read from the home's reading: its record names the home's person. An `answered` gate is a session's
        move, pressed again only where the answer was **Not clear** (§4.4b *Not yet*); the writer refuses a covered
        part, a day that is not after today and whatever else the entry cannot take."""
        listed = [x for x in ((view.get("ledger") or {}).get("entries") or []) if isinstance(x, dict)]
        e = next((x for x in listed if str(x.get("id") or "").upper() == id), None)
        need = (e or {}).get("need")
        mine = isinstance(need, Mapping) and str(need.get("person") or "").lower() == ledger_mod.PERSON_OWNER
        if e is None or not (mine or e.get("covered_by")):
            raise RpcError(f"{id} no longer waits on you in {name}'s ledger: reload the Inbox")
        if mine and need.get("state") == "answered" and not ledger_mod.put_off(e):
            raise RpcError(f"{id} is already answered: its session acts on it")
        answers = [str(a) for a in e.get("answers") or () if str(a).strip()]
        d = e.get("default")
        default = d if isinstance(d, int) and not isinstance(d, bool) and 0 <= d < len(answers) else None
        said = self._said(id, answers, default, words, answer, go, form)
        done = await self._moved_press(root, name, id, said, until=until)
        if done.get("gone"):
            raise RpcError(_nothing_asks(id, name))
        return done

    async def _moved_press(self, root: str, name: str, id: str, said: str, *, until: str = "") -> dict[str, Any]:
        """One write of the person's answer on a moved repo's entry, its covered parts' with it: under the press's
        in-flight key and *applying* mark, the live holder read for the writer's refusal, the repo read again after."""
        key = f"ledger:{root}:{id}"
        if key in self._board_adding:
            raise RpcError(f"{id} is already being decided")
        self._board_adding.add(key)
        try:
            q = queue_mod.qid(name, id)
            graph = self._graph()
            claims = queue_mod.held_claims(list(graph.values()), self._repos, datetime.now(UTC))
            holder = None
            if sid := claims.get(q):
                holder = {"id": sid, "name": str(getattr(graph.get(sid), "name", "") or sid)}
            async with self._applying_mark(root, f"ledger:{q}", "decide", said):
                try:
                    done = await asyncio.to_thread(
                        board_moved.answer, root, id, said, ledger_mod.PERSON_OWNER, until=until, holder=holder
                    )
                except board_mod.Refused as err:
                    raise RpcError(str(err)) from None
                if done.get("gone"):
                    await self._reread_board(root)  # the reading that offered the press is behind origin
                    return {"repo": root, "id": id, "gone": True}
                log.info("ledger %s: %s", root, done.get("message"))
                await self._reread_board(root)
        finally:
            self._board_adding.discard(key)
        return {"repo": root, "id": id, "decided": " ".join(said.split()), "moved": True, **done}

    async def _moved_road(
        self, root: str, name: str, view: Mapping[str, Any], id: str, road: str, words: str, caller: Any
    ) -> dict[str, Any]:
        """**Done…** and **Back to design…** in a moved repo (§4.4b *Done… and Back to design… write the entry too*,
        TD-3596): the edit is made up first, so that a refusal reaches nobody; then the entry's unattended holders and
        its pull request's reader are told, and nothing is written where one could not be; then the entry is edited
        and landed. The writers hold the refusals of §4.4b."""
        graph = self._graph()
        mine = mail.as_person(caller, graph)
        rec = None if mine else graph.get(str(caller))
        who = {"by": ledger_mod.PERSON_OWNER} if mine else {"session": rec.name if rec is not None else str(caller)}
        w = " ".join(str(words or "").split())
        more: dict[str, Any] = dict(who)
        if road == "design":
            prs = ((self._repos.get(root) or {}).get("prs") or {}).get("open") or []
            names, held = entryid.prefixes_of(name), entryid.held_of(name)
            mine_prs = [
                p for p in prs if isinstance(p, Mapping) and queue_mod.branch_ref(p.get("branch"), names, held) == id
            ]
            more["pr"] = mine_prs[0].get("number") if mine_prs else None
        write = board_moved.done if road == "done" else board_moved.design

        async def made(check: bool) -> dict[str, Any]:
            try:
                return await asyncio.to_thread(write, root, id, w, check=check, **more)
            except board_mod.Refused as err:
                raise RpcError(str(err)) from None

        said = LEDGER_ROADS[road] + (f" — {w}" if w else "")
        key = f"ledger:{root}:{id}"
        if key in self._board_adding:
            raise RpcError(f"{id} is already being decided")
        self._board_adding.add(key)
        try:
            async with self._applying_mark(root, f"ledger:{queue_mod.qid(name, id)}", LEDGER_ROADS[road], w):
                checked = await made(True)
                if checked.get("gone"):
                    await self._reread_board(root)
                    raise RpcError(_nothing_asks(id, name))
                if checked.get("already"):
                    return {"repo": root, "id": id, "decided": said, "told": [], "readers": [], "moved": True,
                            **checked}  # fmt: skip
                pressed = "the person" if mine else self._presser_words(str(caller))
                tell = (f"is closed by {pressed}" if road == "done" else "goes back to design") + (
                    f" — {w}" if w else ""
                )
                told, readers, untold = await self._tell_holders(id, tell, name)
                if untold:
                    raise RpcError(
                        f"nothing was written: {'; '.join(untold)} — a worker would run on against "
                        f"{id} (design §4.4 *The tell*)"
                    )
                done = await made(False)
                await self._reread_board(root)
                if done.get("gone"):  # archived between the check and the write, the holders already told
                    raise RpcError(_nothing_asks(id, name))
                log.info("ledger %s: %s", root, done.get("message"))
        finally:
            self._board_adding.discard(key)
        return {"repo": root, "id": id, "decided": said, "told": told, "readers": readers, "moved": True, **done}

    def _gate_pair(self, name: str, e: Mapping[str, Any]) -> bool:
        """Whether entry `e` of repo `name` is offered the gate's own pair (`queue.gate_pair`, TD-2186), as the
        Inbox's reading stamps it: no fact, no held build, no design with held builds, no open undecided line
        covering it."""
        me = queue_mod.qid(name, str(e.get("id") or ""))
        opens, work, linked, held, _ = self._open_work()
        boards = {
            str(r.get("name") or Path(k).name): list((r.get("boards") or {}).get("boards") or ())
            for k, r in self._repos.items()
            if isinstance(r, dict)
        }
        return queue_mod.gate_pair(
            {**e, "repo": name},
            fact=work.get(me),
            held=me in held,
            builds=queue_mod.go_builds(held, opens).get(me) or [],
            boards=boards,
            refs_open=linked,
        )

    async def _press_lift(  # noqa: C901 — TD-3722
        self,
        root: str,
        id: str,
        *,
        answer: str = "go ahead",
        asker: str | None = None,
        builds: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """The one lift every lifting road calls (§4.4 *The press's checks*, TD-1829, built by TD-1831): **Lift the
        hold**'s press (`ledger_decide`'s `lift`), §4.10's lifting answer (`answer` the label) and the outcome's
        lift and reply, each having run `agent_common.person_only` first. It needs only an open entry of the reading
        carrying `decision (<p>)`, `<p>` the home's person (`ledger_mod.PERSON_OWNER`): an entry carrying none, or
        no longer open, answers `{repo, id, gone: true}`, no refusal and no write. An entry whose `Owner:` is the
        person is refused, *yours to do*, which its **Done** answers. The claims are read through `held_claims`
        (the records of `asker`, a record id, left out) and handed to the write (`board.lift_on_press`), which runs
        under the entry's key in a thread, inside the press's applying mark (act *lift*), the board re-read after.
        Returns `{repo, id, lifted: true}` on a lift.

        **Every lifting road lifts the set** (§4.4 *Go now lifts the design and its builds*, TD-2027): the design's held
        builds are read here, from `_open_work`'s one `held_map`, so a lift of a design with a question is never of the
        design alone. In order, before anything is written: the design's `gone`; a lift on a held build alone is
        refused, *TD-a waits on TD-<design>'s question: answer it there* (`conflict`, the UI's 409); `builds`, where a
        page sent them, differing from the set read is refused, *TD-<design>'s builds changed: read the card again*
        (`conflict`); then the refusals over every entry of the set (the person's own, TD-1926's *waits on TD-m*), any
        one refusing whole. The claims (case (b)'s holder) are read over the set, and the in-flight key and the
        applying mark cover every entry of it."""
        view = self._repos.get(root) or {}
        name = str(view.get("name") or Path(root).name)
        if (view.get("ledger") or {}).get("moved"):
            return await self._moved_lift(root, name, view, id, answer=answer, builds=builds)
        key = f"ledger:{root}:{id}"
        if key in self._board_adding:
            raise RpcError(f"{id} is already being decided")
        self._board_adding.add(key)
        keys = [key]  # the in-flight keys: the pressed entry's, then each held build's
        try:
            e = next(
                (
                    x
                    for x in ((view.get("ledger") or {}).get("entries") or [])
                    if isinstance(x, dict) and str(x.get("id") or "").upper() == id
                ),
                None,
            )
            if e is None or not ledger_mod.decided_by(e, ledger_mod.PERSON_OWNER):
                return {"repo": root, "id": id, "gone": True}
            me = queue_mod.qid(name, id)
            opens, work, _linked, heldmap, _parts = self._open_work()
            if design := heldmap.get(me):  # a held build alone (a stale page, the CLI)
                raise RpcError(queue_mod.held_build_words(id, design, name), conflict=True)
            go = queue_mod.go_builds(heldmap, opens).get(me) or []
            if builds is not None and [str(b).strip().upper() for b in builds] != go:
                raise RpcError(board_mod.builds_changed(id), conflict=True)
            qids = [me, *(queue_mod.qid(name, b) for b in go)]
            for b in go:
                k = f"ledger:{root}:{b}"
                if k in self._board_adding:
                    raise RpcError(f"{b} is already being decided")
            for q in qids:
                if ledger_mod.is_person_owner((opens.get(q) or e).get("owner")):
                    raise RpcError(f"{q.rpartition('#')[2]} is yours to do: its Done answers it")
            # among the press's own checks, before anything is written: a lifting reply is refused whole (TD-1926)
            self._refuse_waiting(qids, work)
            for b in go:
                keys.append(f"ledger:{root}:{b}")
                self._board_adding.add(keys[-1])
            graph = self._graph()
            records = [r for r in graph.values() if asker is None or str(r.id) != asker]
            claims = queue_mod.held_claims(records, self._repos, datetime.now(UTC))

            def holder(sid: str) -> dict[str, str]:
                rec = graph.get(sid)
                return {"id": sid, "name": str(getattr(rec, "name", "") or sid)}

            held = {ref: holder(sid) for ref, sid in claims.items() if ref.startswith(workorders.PREFIX)}
            mine = next((c for q in qids if (c := claims.get(q))), None)  # (b)'s holder, over the set
            async with contextlib.AsyncExitStack() as marks:
                for q in qids:  # the applying lift covers every entry of the set, so each held build yields to it
                    await marks.enter_async_context(self._applying_mark(root, f"ledger:{q}", "lift"))  # TD-1508
                try:
                    done = await asyncio.to_thread(
                        board_mod.lift_on_press, root, id, answer, held, holder(mine) if mine else None, go
                    )
                except board_mod.BuildsChanged as err:
                    raise RpcError(str(err), conflict=True) from None
                except board_mod.Refused as err:
                    raise RpcError(str(err)) from None
                if done.get("gone"):
                    return {"repo": root, "id": id, "gone": True}
                log.info("board %s: %s", root, done.get("message"))
                await self._reread_board(root)
        finally:
            for k in keys:
                self._board_adding.discard(k)
        return {"repo": root, "id": id, "lifted": True, **({"builds": go} if go else {})}

    async def _moved_lift(
        self,
        root: str,
        name: str,
        view: Mapping[str, Any],
        id: str,
        *,
        answer: str,
        builds: Iterable[str] | None,
    ) -> dict[str, Any]:
        """**Lift the hold** in a moved repo (§4.4b): the answer is written on the entry, lifting its gate and its
        covered parts' in the one write, so Go now's set is the entry's **Covers**. A lifting ask's label is the
        answer where the entry takes it as lifting; any other is *Lift the hold*. Answers `{gone}` as
        `_press_lift` does for an entry that no longer waits on the person."""
        listed = [x for x in ((view.get("ledger") or {}).get("entries") or []) if isinstance(x, dict)]
        e = next((x for x in listed if str(x.get("id") or "").upper() == id), None)
        if e is None or not ledger_mod.decided_by(e, ledger_mod.PERSON_OWNER):
            return {"repo": root, "id": id, "gone": True}
        opens, work, _linked, heldmap, _parts = self._open_work()
        me = queue_mod.qid(name, id)
        if design := heldmap.get(me):
            raise RpcError(queue_mod.held_build_words(id, design, name), conflict=True)
        go = queue_mod.go_builds(heldmap, opens).get(me) or []
        if builds is not None and [str(b).strip().upper() for b in builds] != go:
            raise RpcError(board_mod.builds_changed(id), conflict=True)
        self._refuse_waiting([me], work)
        need = e.get("need") or {}
        lifting = {str(a.get("label") or "") for a in need.get("answers") or () if a.get("lifts")}
        said = answer if answer in lifting else "Lift the hold"
        done = await self._moved_press(root, name, id, said)
        if done.get("gone"):
            return {"repo": root, "id": id, "gone": True}
        return {"repo": root, "id": id, "lifted": True, **({"builds": go} if go else {})}

    async def rpc_ledger_lift_reply(
        self, repo: str, id: str, msg: str, caller: Any = None, builds: list[str] | None = None
    ) -> dict[str, Any]:
        """A `blocked` outcome's **Lift the hold** (§4.4 *The outcome's lift and reply*, TD-1829, built by TD-1879):
        one request, the entry's lift and then the person's plain reply to the question `msg`, through `_msg`'s
        `lift_first`. A person's own act. Refused unless `msg`'s outcome is `blocked` and unreplied, and unless
        `{repo, id}` is the entry the home itself links to `msg` as `queue._mail_hold` does (*reload the Queue*).
        Returns the reply's result with `{repo, id, lifted}` or `{gone}`; a reply that fails after a written lift
        returns `{repo, id, lifted: true, failed: <the bare reason>}`, never a refusal, since the hold is lifted.
        `builds` is the held builds the page drew (§4.4 *Go now lifts the design and its builds*, TD-2027), carried in
        `lift_first`'s dict to `_press_lift`: a set that changed since is refused."""
        agent_common.person_only(caller, "lift the hold and reply", "§4.4", self._graph())
        mid = str(msg or "").strip()
        tid = str(id or "").strip().upper()
        root = next(
            (r for r in self._repos if r == repo or str(Path(r).resolve()) == str(Path(str(repo or "")).resolve())),
            None,
        )
        q = next((e for e in self.person_inbox if e.id == mid), None)
        if q is None or q.handed or not _blocked_unreplied(q):
            raise RpcError(f"{mid} has no blocked outcome waiting on your reply: reload the Queue")
        if root is None or self._lift_reply_target(q) != (root, tid):
            raise RpcError(f"{tid} is not the entry {mid} is about as the home reads it now: reload the Queue")
        box: dict[str, Any] = {"root": root, "id": tid}
        if builds is not None:  # the held builds the page's Lift drew (§4.4 *Go now lifts the design*, TD-2027)
            box["builds"] = agent_mail_builds(builds)
        try:
            got = await self._msg(PERSON, "Lift the hold", None, "reply", None, mid, None, None, lift_first=box)
        except Exception as err:  # noqa: BLE001 — a written lift stands, being the person's press: said, never lost
            if not box.get("landed"):
                raise
            why = str(err) if isinstance(err, RpcError) else f"{type(err).__name__}: {err}"
            log.exception("lift and reply on %s: the reply failed after the lift", mid)
            return {"repo": root, "id": tid, "msg": mid, "lifted": True, "failed": why}
        landed = bool(box.get("landed"))
        return {**got, "repo": root, "id": tid, "msg": mid, "lifted": landed, "gone": not landed}

    def _lift_reply_target(self, q: Any) -> tuple[str, str] | None:
        """The `(root, TD-n)` a question's `blocked` outcome stamps for its Lift, as the Inbox's reading links it
        (`queue._mail_hold`: `first_ref` of its `about`, else its words, a bare one its asker's repo's, through
        `open_refs` over every open entry the home reads), or None where it names no open entry."""
        readings = {str(r.get("name") or Path(k).name): (k, r) for k, r in self._repos.items() if isinstance(r, dict)}
        opens = {
            queue_mod.qid(n, str(e.get("id"))): {**e, "repo": n}
            for n, (_k, r) in readings.items()
            for e in (r.get("ledger") or {}).get("entries") or ()
            if isinstance(e, dict) and e.get("id")
        }
        origins = {
            n: o for n, (_k, r) in readings.items() if (o := ledgerboard.origin_path(str(r.get("remote") or "")))
        }
        linked = queue_mod.open_refs(opens, origins)
        own = str(q.repo or "").strip() or queue_mod.asker_repos(
            [q], self._graph().values(), queue_mod.repo_roots(self._repos), self.host
        ).get(q.id)
        ref = queue_mod.first_ref(q.about, f"{q.subject or ''} {q.text or ''}", own)
        hit = linked.get(ref) if ref else None
        if not hit:
            return None
        name, _, tid = hit.rpartition("#")
        got = readings.get(name)
        return (got[0], tid.upper()) if got else None

    def _open_work(
        self,
    ) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]], dict[str, str], dict[str, str], dict[str, list[str]]]:
        """The open entries of every reading the home holds by `<repo>#TD-n`, the counted open work of each
        `decision (paul)` member with the fact over them (`queue.counted_work` and `queue.asked`, the one builder the
        Queue and the Inbox read, §4.4 *The card's status*, TD-1926; a member asked early has none here, TD-2172), the
        index a line's refs link through, and the `held_map` read with them (`{build:
        design}`, TD-2026), which `_press_lift` and `_refuse_waiting` read (TD-2027), and each member's counted ids that
        are open parts (`queue.counted_work`'s `parts`, TD-2172)."""
        readings = {str(r.get("name") or Path(root).name): r for root, r in self._repos.items() if isinstance(r, dict)}
        opens = {
            queue_mod.qid(n, str(e.get("id"))): {**e, "repo": n}
            for n, r in readings.items()
            for e in (r.get("ledger") or {}).get("entries") or ()
            if isinstance(e, dict) and e.get("id")
        }
        origins = {n: ledgerboard.origin_path(str(r.get("remote") or "")) or "" for n, r in readings.items()}
        linked = queue_mod.open_refs(opens, {n: o for n, o in origins.items() if o})
        boards = {n: list((r.get("boards") or {}).get("boards") or ()) for n, r in readings.items()}
        # a design with a question takes in its held builds' work (§4.4 *A design's question is asked once*, TD-2026)
        held = queue_mod.held_map(opens, boards, linked)
        resolve = queue_mod.item_resolver(origins)
        counted = queue_mod.counted_work(opens, resolve, held)
        return opens, queue_mod.asked(counted, opens, held).fact, linked, held, counted.parts

    def _refuse_waiting(self, qids: Iterable[str], work: Mapping[str, list[str]] | None = None) -> None:
        """A press on a member with the fact — its question still waits on an open part, or a gated `Owner: paul`
        entry on any counted work — is stale (§4.4 *The card's status*, TD-1926, TD-2172; a member asked early is
        pressed as any): refused before anything is written, *TD-n waits on TD-m: it is asked once that closes*,
        TD-m the member's first counted id (bare in the member's own repo). `work` is the counted work of the members
        with the fact a caller already read (`_press_lift`'s one reading, TD-2027), else read here."""
        if work is None:
            _, work, _, _, _ = self._open_work()
        for q in qids:
            if counted := work.get(q):
                repo, _, tid = q.partition("#")
                first = counted[0].removeprefix(f"{repo}#")
                raise RpcError(f"{tid} waits on {first}: it is asked once that closes")

    def _line_covers(self, root: str, key: str, text: str) -> list[str]:
        """The entries the open board line a decide names covers (`queue.covers`): found by its id (`key`, the item's
        id ending with it) else its words, in the board of `root`; none where no open line is found."""
        view = self._repos.get(root) or {}
        name = str(view.get("name") or Path(root).name)
        opens, _, linked, _, _ = self._open_work()
        want = key.removeprefix("board:").strip()
        for b in (view.get("boards") or {}).get("boards") or ():
            for it in (b.get("items") or ()) if isinstance(b, Mapping) else ():
                if not isinstance(it, Mapping) or it.get("decided"):
                    continue
                found = str(it.get("key") or "").removeprefix("board:").endswith(want) if want else False
                if found or (
                    not want and text and " ".join(text.split()) == " ".join(str(it.get("text") or "").split())
                ):
                    covered = queue_mod.covers(it.get("refs") or (), it.get("parts") or (), name, opens, linked)
                    return sorted(covered)
        return []

    def _decided_covers(self) -> set[str]:
        """Every `<repo>#TD-n` an open decided line on any board the home reads covers — names it, names the entry
        it is `Part of` while it carries `decision (paul)`, or lists it in `Parts:` (§4.4 *The card's status*,
        TD-1364): such an entry is answered already, and `ledger_decide` refuses a second answer."""
        readings = {str(r.get("name") or Path(root).name): r for root, r in self._repos.items() if isinstance(r, dict)}
        opens = {
            queue_mod.qid(n, str(e.get("id"))): {**e, "repo": n}
            for n, r in readings.items()
            for e in (r.get("ledger") or {}).get("entries") or ()
            if isinstance(e, dict) and e.get("id")
        }
        origins = {n: o for n, r in readings.items() if (o := ledgerboard.origin_path(str(r.get("remote") or "")))}
        boards = {n: list((r.get("boards") or {}).get("boards") or ()) for n, r in readings.items()}
        return queue_mod.open_decided_covers(boards, opens, queue_mod.open_refs(opens, origins))

    async def _ledger_road(  # noqa: C901 — TD-3722
        self, root: str, name: str, view: dict[str, Any], id: str, road: str, words: str, caller: Any
    ) -> dict[str, Any]:
        """**Done…** and **Back to design…** on any open ledger row (design §4.5 screen 12 *any open row*,
        §4.4 *The tell*, TD-905): the Reply road with the fixed words *done — <words>* or *back to design —
        <words>* — one decided board line, `Context:` the id, the session's work order. First the entry's
        unattended holders and its PR's reader are told (`_tell_holders`), and the whole press is refused
        where one could not be; then the line is written.
        Done is refused on *yours to do* (that row's own **Done** sends *done*), Back to design on a row that
        is not *pickable*, *live check* or blocked by an open id. Where the repo has no servicing team, or no
        stage's lane takes `design-first`, the page refuses before it calls (this code, `sessionorc`, reads no
        `org.yml`)."""
        if road not in LEDGER_ROADS:
            raise RpcError(f"a ledger row's road is {' or '.join(LEDGER_ROADS)}, not {road!r}")
        if (view.get("ledger") or {}).get("moved"):
            return await self._moved_road(root, name, view, id, road, words, caller)
        listed = [x for x in ((view.get("ledger") or {}).get("entries") or []) if isinstance(x, dict)]
        e = next((x for x in listed if x.get("id") == id), None)
        open_ids = {str(x.get("id")) for x in listed}
        if e is None:
            raise RpcError(f"{id} is not an open entry of {name}'s ledger as the home last read it: reload the page")
        page = str(e.get("for_page") or "")
        if road == "done" and ledger_mod.is_person_owner(e.get("owner")) and page == "for-you":
            raise RpcError(f"{id} is yours to do: its own Done says what was done")
        graph = self._graph()
        mine = mail.as_person(caller, graph)
        if road == "done" and not mine and ledger_mod.decided_by(e, ledger_mod.PERSON_OWNER):
            # Done here would close the person's question unanswered (§4.8 *A person's session passes one of them*)
            raise RpcError(f"{id} waits on the person's decision: they answer it on the Inbox or the Queue")
        if road == "design" and not (
            page in ("pickable", "live-check")
            # blocked by an id still open, or with an open part: the page's `blocked_open`, asked again here
            # (review of #2162, TD-1130)
            or (
                page == "blocked"
                and (any(str(b) in open_ids for b in e.get("blocked_by") or ()) or e.get("parts_open"))
            )
        ):
            raise RpcError(f"{id} is {page or 'of no page kind'}: Back to design is on a pickable, live check or "
                           "id-blocked entry (design §4.5 screen 12)")  # fmt: skip
        if any(
            id in (o.get("refs") or []) or f"{name}#{id}" in (o.get("refs") or [])
            for o in ((view.get("work_orders") or {}).get("orders") or [])
            if isinstance(o, dict)
        ):
            raise RpcError(f"{id} is already decided on {name}'s board: its session acts on it")
        said = LEDGER_ROADS[road] + (f" — {w}" if (w := " ".join(str(words or "").split())) else "")
        key = f"ledger:{root}:{id}"
        if key in self._board_adding:
            raise RpcError(f"{id} is already being decided")
        today = datetime.now().date().isoformat()
        try:  # the line is made before anyone is told, so words the board refuses refuse the press whole
            board_mod.decided_file(str(e.get("title") or ""), id, [], None, said, today)
        except board_mod.Refused as err:
            raise RpcError(str(err)) from None
        rec = None if mine else graph.get(str(caller))
        session = "" if mine else rec.name if rec is not None else str(caller)  # the commit's: *n/a* for the person
        who = "the person" if mine else self._presser_words(str(caller))
        self._board_adding.add(key)
        try:
            async with self._applying_mark(root, f"ledger:{queue_mod.qid(name, id)}", LEDGER_ROADS[road], w):  # TD-1508
                tell = (f"is closed by {who}" if road == "done" else "goes back to design") + (f" — {w}" if w else "")
                told, readers, untold = await self._tell_holders(id, tell, name)
                if untold:
                    raise RpcError(
                        f"nothing was written: {'; '.join(untold)} — a worker would run on against "
                        f"{id} (design §4.4 *The tell*)"
                    )
                try:
                    done = await asyncio.to_thread(
                        board_mod.add_decided,
                        root,
                        str(e.get("title") or ""),
                        id,
                        [],
                        None,
                        said,
                        today,
                        session=session,
                    )
                except board_mod.Refused as err:
                    raise RpcError(str(err)) from None
                log.info("board %s: %s", root, done["message"])
                await self._reread_board(root)
        finally:
            self._board_adding.discard(key)
        return {"repo": root, "id": id, "decided": said, "told": told, "readers": readers, **done}

    @contextlib.asynccontextmanager
    async def _applying_mark(self, root: str | Path, key: str, act: str, answer: str = "") -> AsyncIterator[int | None]:
        """A press drawn as it lands (§4.4 *A press is drawn as it lands*, TD-1508), and the operation it runs as
        (*A press is an operation*, TD-3193): the press's operation opened on `key` — its checks from the home's
        memory passed — and its token `{act, answer, at, op}` added to `key`'s mark and `repos` pushed before the
        write-back starts, with a `queue` event and no pass of the Queue, which lays the running marks over its
        reading as it serves it (`rpc_queue`); removed when the write-back ends — landed and re-read, refused or
        failed — and `repos` pushed again with one pass of the Queue, so both readings hold the result before the
        operation ends (its call's task ending it, `_press_call`). A clear removes only its own token, the mark gone
        with its last. No `key`, no mark and no operation. A `mail:<entry id>` key (Put on the board, an orphaned
        question's answer) is an operation with no mark: it is laid over no reading. It yields the token (None
        with no mark), which `_remark` changes in place."""
        root, key = str(root), str(key or "")
        if not key:
            yield None
            return
        press, op = self._op_open(root, key, act, answer)
        err: BaseException | None = None
        if key.startswith("mail:"):
            try:
                yield None
            except BaseException as e:
                err = e
                raise
            finally:
                if not press.wrapped:
                    self._op_end(press, err, {})
            return
        self._applying_seq += 1
        token = self._applying_seq
        # who pressed (TD-3242): a row another page or a session pressed reads its verb with their name
        said = " ".join(str(answer or "").split())
        mark = {"act": act, "answer": said, "at": op["at"], "op": op["id"], "actor": op["actor"]}
        try:  # the token is added inside: a press cancelled during the first push still clears it (review)
            self._applying.setdefault(root, {}).setdefault(key, {})[token] = mark
            await self._applying_start(root)
            yield token
        except BaseException as e:
            err = e
            raise
        finally:
            marks = self._applying.get(root) or {}
            (toks := marks.get(key) or {}).pop(token, None)
            if not toks:
                marks.pop(key, None)
            if not marks:
                self._applying.pop(root, None)
            await self._applying_push(root)
            if not press.wrapped:  # a mark no press's call holds ends its own operation (`_op_open`)
                self._op_end(press, err, {})

    def _remark(self, token: int | None, act: str, words: str) -> None:
        """A press's mark changed in place (TD-1698): a Reply the reading turned into a decide is drawn as the decide
        with its filled answer from then on, and its operation moves with it (an `op` event). Idempotent; a token
        already cleared changes nothing. Called on the agent's loop, it pushes `repos` with the change."""
        if token is None:
            return
        for root, marks in self._applying.items():
            for toks in marks.values():
                if (mark := toks.get(token)) is not None:
                    mark.update(act=act, answer=" ".join(str(words or "").split()))
                    if (op := self._ops_of().get(str(mark.get("op") or ""))) is not None and op["state"] == "running":
                        op.update(words=act, answer=mark["answer"])
                        self._op_tell(op)
                    asyncio.ensure_future(self._applying_start(root))
                    return

    async def _applying_start(self, root: str) -> None:
        """A mark set or moved: `repos` pushed with it, and the Queue told by a `queue` event, which serves its reading
        with the running marks laid over it (`rpc_queue`): setting one runs no pass of the Queue (§4.4 *A press is an
        operation*, TD-3193). The mark is laid over the view, so the repo's count moves (§4.4 *It is never behind a
        press*, TD-3217), and the `queue` reading's count of it with it where the reading was at the count before:
        it lays the running marks live, so it is whole at the new one. The counts a pass under way was sent from take
        the same bump (TD-4314), so the reading that lands names no older count than the one it replaces. A surprise
        is a log line: the press goes on."""
        try:
            if root in self._repos:
                was = self._repos.n.get(root)
                now = self._repos.bump(root)
                for said in (self._queue_counts, self._queue_sent):
                    if said is not None and was is not None and said["n"].get(root) == was:
                        said["n"][root] = now
                await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})
            await self._broadcast({"event": "queue", "counts": self._queue_said()})
        except Exception:  # noqa: BLE001
            log.exception("pushing the press mark of %s failed", root)

    async def _applying_push(self, root: str) -> None:
        """A mark cleared: `repos` pushed, and the Queue read again over it (TD-1508), so both readings hold the result
        before the operation ends (TD-3193). A surprise is a log line: the next tick's push carries it as it stands."""
        try:
            if root in self._repos:
                self._repos.bump(root)  # the mark is laid over the view: its count moves (TD-3217)
                await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})
            await self._queue_pass(datetime.now(UTC))
        except Exception:  # noqa: BLE001
            log.exception("pushing the press mark of %s failed", root)

    async def _reread_board(self, root: str | Path, *, fetch: bool = False) -> bool:  # noqa: C901 — TD-3722
        """The repo's board and ledger read again at once after a write-back the host agent made (§4.4 *Each
        reading has one owner*, *The boards*, TD-615; *Every write the home lands is read at once*, TD-1471), so a
        Snooze, a Done, a Decide, a Reply or an add is in the next `repos` push and not a minute later, and a
        ledger entry answered on the board — a Go's lifted gate (TD-1375) — leaves the Queue's card with its line.
        It reads the write-back's own tree — origin's head, the press landed — as the checkout's board read from
        origin, and fetches where there is no tree; the ledger is read against origin, whose ref the write-back's
        landing moved, through the pass's own ledger step (`_reread_repo`). A failed board read keeps the board,
        a failed ledger read the ledger: the next reading catches up. The press is marked, so a tick's read that
        began before it does not put the old board, ledger or archive back. A merge the home made outside the
        write-back's tree (a sync's) passes `fetch`: the board is read against origin with a fetch first, never the
        tree, whose head is as old as its last press, and the ledger against the ref that fetch moved; a fetch that
        fails is the re-read failing, so the last reading stands (§4.4 *Every write the home lands is read at once*,
        TD-1508). True where it saved and pushed `repos`; False where nothing was pushed (TD-1518)."""
        root = str(root)
        self._boards_pressed[root] = time.monotonic()
        old = self._repos.get(root)
        if old is None:
            return False
        tree = board_mod.tree_dir(Path(root)) / workorders.board_rel(root)
        here = tree if tree.exists() and not fetch else None  # the stub, or a bare v3 directory
        live = self._live_commits() if self._promotes_read else None
        fetched = None
        if fetch:  # the merge moved origin: fetched first, and a fetch that fails is the re-read failing (TD-1508)
            fetched = await asyncio.to_thread(workorders.fetch_origin, root, self._ledger_branch.get(root))
            if fetched.moved or not fetched.ok:  # a moved name is dropped, as the tick's pass drops it
                self._ledger_branch.pop(root, None)
            if not fetched.ok:
                log.warning(
                    "re-reading %s after its merge: the fetch failed (%s); the reading stands", root, fetched.why
                )
                return False
        try:
            bds, wos, led, arch = await asyncio.to_thread(
                stall.threaded("repos", self._reread_repo), root, old, here, live, fetched
            )
        except Exception:  # noqa: BLE001 — the line is landed; the reading catches up on its own
            log.exception("re-reading the board of %s failed", root)
            return False
        if root not in self._repos:
            return False
        cur = self._repos[root]
        got: dict[str, Any] = {} if "error" in bds else {"boards": bds, "work_orders": wos}
        if led is not None:
            self._archived[root] = arch or []
        if led is not None:  # marked before the compare, as the tick's pass marks (TD-1573)
            marked = {**cur, "ledger": led}
            self._mark_lanes(root, marked)
            led = marked["ledger"]
        if led is not None and led != cur.get("ledger"):
            got["ledger"] = led
            got["completed"] = ledger_mod.completed(led.get("recent"), (cur.get("prs") or {}).get("recent"))
        if "work_orders" in got:  # joined before it is stored (§6 rule 6 *save a design's answer*, TD-1705)
            got["work_orders"] = self._joined(root, got["work_orders"], got.get("ledger", cur.get("ledger")))
        if not got:
            return False
        self._repos[root] = {**cur, **got}
        # marked again as it lands: a tick's pass that began while this read ran is older too (review of TD-615)
        self._boards_pressed[root] = time.monotonic()
        self.repos_store.save(self._repos)
        await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})
        return True

    async def rpc_inbox_pause(self, msg: str, caller: Any = None) -> dict[str, Any]:
        """**Pause** (design §4.10, TD-069): on a `steer` in the person inbox — *I want to answer
        this; do not go on without me*. `paused_at` stops the bound running (the sweep skips the
        entry outright, whatever `bound` reads), the sender is told by a `system` note that wakes it
        as a person's reply does, so it turns to other work instead of waiting out a clock that has
        stopped, and the entry is counted while paused: a preference has become something a session
        is held on. Only a `steer` can be paused — an `ask` to the person has no clock — and a
        `steer` addressed to a session cannot be: the pause is the person's."""
        e = self._person_entry(msg, caller, "pause")
        if gone := mail.withdrawn_refusal(e):  # first, before its own checks (§4.10 *Withdrawing a question*)
            raise RpcError(gone)
        if e.kind != "steer":
            raise RpcError(f"only a steer can be paused: {msg} is a {e.kind}, and has no clock to stop (design §4.10)")
        if not e.open:
            raise RpcError(f"{msg} is closed ({e.closed_reason}): there is no clock left to stop (design §4.10)")
        if e.paused_at:
            raise RpcError(f"{msg} is already paused")
        if e.orphaned:  # a pause tells a session to hold, and there is none (§4.5a *orphaned question*: no Pause)
            raise RpcError(f"{msg} is orphaned: its asker is gone, so there is no session to hold (design §4.10)")
        self._mark(msg, paused_at=now_iso())
        self._system_note(e.from_, f"steer {msg} paused by the person: do not take your default yet", wake="person")
        await self._push_changes()
        return {"id": PERSON, "msg": msg, "paused_at": e.paused_at, "bound": e.bound}

    async def rpc_inbox_resume(self, msg: str, caller: Any = None) -> dict[str, Any]:
        """**Resume** (design §4.10, TD-069): moves `bound` later by the time it was held and then
        clears `paused_at`, **in one step**, so the sweep never sees a resumed entry with its old
        bound — what was left is what is left — and the sender is told again. That note is an
        ordinary one: it only says the clock runs again and what is left, so it wakes within the
        wake budget like any `note`."""
        e = self._person_entry(msg, caller, "resume")
        if gone := mail.withdrawn_refusal(e):  # first, before its own checks (§4.10 *Withdrawing a question*)
            raise RpcError(gone)
        if not e.paused_at:
            raise RpcError(f"{msg} is not paused")
        held = datetime.now(UTC) - _parse(e.paused_at)
        bound = (_parse(e.bound) + held).replace(microsecond=0).isoformat().replace("+00:00", "Z") if e.bound else None
        self._mark(msg, bound=bound, paused_at=None)
        self._system_note(e.from_, f"steer {msg} resumed by the person: the clock runs again, until {bound}")
        await self._push_changes()
        return {"id": PERSON, "msg": msg, "paused_at": None, "bound": bound}

    async def rpc_inbox_go_with_it(self, msg: str, caller: Any = None) -> dict[str, Any]:
        """**Go with it** (design §4.5a **Inbox**, §4.10): closes a `steer` now —
        `closed_reason: go_with_it`, a fixed outcome and not text for the sender to weigh — so the
        sender need not wait out the bound; doing nothing would let it lapse to the same end. The
        sender is told by a `system` note that wakes it as a person's reply does. It closes a
        paused `steer` as it closes a running one."""
        e = self._person_entry(msg, caller, "answer")
        if gone := mail.withdrawn_refusal(e):  # first, before its own checks (§4.10 *Withdrawing a question*)
            raise RpcError(gone)
        if e.kind != "steer":
            raise RpcError(f"Go with it answers a steer, which carries the default: {msg} is a {e.kind} (§4.10)")
        if not e.open:
            raise RpcError(f"{msg} is already closed ({e.closed_reason})")
        if e.orphaned:  # nobody is left to take the default: it is written down for whoever holds the work
            return await self._answer_orphan(e, f"go with the default: {e.default}", "go_with_it")
        self._close_entry(msg, "go_with_it", now_iso())
        self._system_note(e.from_, f"steer {msg} — the person says: go with your default", wake="person", ends=e)
        await self._push_changes()
        return {"id": PERSON, "msg": msg, "closed_reason": "go_with_it"}

    async def rpc_inbox_not_clear(self, msg: str, caller: Any = None) -> dict[str, Any]:
        """**Not clear** (design §4.10 *Text a person reads is checked at its writer*, rule 6; §4.5a row
        **Not clear**; TD-1853): the person sends a question back to the writer of the words it shows.

        Read in order: **an orphaned question** (its asker's record gone) is closed `not_clear` with no note,
        and a passer is told nothing. **A passed-up copy** undoes the pass — the person's copy dropped,
        `passed_up` and `recommend` cleared on every copy, a paused `steer` resumed as `inbox_resume` resumes
        it — and its passer, followed along `superseded_by`, is filed a `system` note that wakes it as a reply
        does; a passer with no record left at the end of that chain leaves nobody to rewrite it, so the
        question closes as one its writer asked. **A question its writer asked** closes on every copy
        (`not_clear`: a `steer` takes no default, nothing is owed) and its asker is filed a `system` note on
        the thread, which wakes it as a person's reply does. Refused on a withdrawn entry first, then a note,
        a reply and a closed entry. Returns `{writer, kind, repo}`, each `-` where it has none."""
        e = self._person_entry(msg, caller, "answer")
        if gone := mail.withdrawn_refusal(e):  # first, before its own checks (§4.10 *Withdrawing a question*)
            raise RpcError(gone)
        if e.kind not in ("ask", "steer"):
            raise RpcError(f"Not clear sends a question back to its writer: {msg} is a {e.kind} (design §4.10)")
        if not e.open:
            raise RpcError(f"{msg} is already closed ({e.closed_reason})")
        self._being_answered(msg)  # an orphan's answer, or a lifting one, is being written (TD-1833)
        records = self._graph()

        def name_of(sid: str) -> str:
            r = records.get(sid)
            return (r.name if r is not None and r.name else "") or naming.split_address(sid)[0] or "-"

        got = {"kind": e.kind, "repo": e.repo or "-"}
        if e.orphaned:  # read first: nobody is left to rewrite it, and a passer is told nothing (§4.10)
            self._close_entry(msg, "not_clear", now_iso())
            await self._push_changes()
            return {**got, "writer": str(e.orphaned.get("name") or "") or "-"}
        passer = str((e.recommend or {}).get("by") or "") if e.passed_up else ""
        if passer:
            sid, seen = passer, {passer}
            while (r := records.get(sid)) is not None and r.state == "closed" and r.superseded_by:
                sid = r.superseded_by
                if sid in seen:
                    break
                seen.add(sid)
            if records.get(sid) is not None:  # every other passer, closed or unable among them, gets it back
                await self._not_clear_undo(e, sid)
                return {**got, "writer": name_of(sid)}
        self._close_entry(msg, "not_clear", now_iso())
        self._system_note(
            e.from_,
            f"{e.kind} {msg} — the person marked this Not clear: rewrite it for them and ask again.",
            wake="person",
            ends=e,
        )
        await self._push_changes()
        return {**got, "writer": name_of(e.from_)}

    async def _not_clear_undo(self, e: MailEntry, passer: str) -> None:
        """A passed-up copy marked **Not clear** (design §4.10): the pass is undone, so the question is open
        again in the passer's inbox as it was; its passer (`passer`, its live successor) is told to rewrite
        its `--question`, and a paused `steer` runs again on a bound moved later by the time it was held.

        Ordered so a kill leaves the person's copy, never the pass without it (§4.10 *A move outside a send saves
        the side the mail lands on first*, TD-2688): the session copies are cleared and a paused `steer` resumed
        first, by a mark that leaves the person inbox unwritten; then the asker's *runs again* note; then the
        person's copy is dropped and the person inbox saved; then the passer's note. A kill before the drop
        leaves the person's copy carrying its pass, and a second Not clear on it undoes the pass again."""
        msg = e.id
        # undone to the pass before it, where there was one: a director's pass gives the question back to the
        # director, the techlead's pass to the director standing (§4.9b, TD-661)
        prior = [dict(p) for p in e.passes[:-1]]
        last = prior[-1] if prior else None
        undo: dict[str, Any] = {
            "passed_up": last["at"] if last else None,
            "recommend": dict(last["recommend"]) if last else None,
        }
        bound = None
        if e.paused_at:  # resumed as `inbox_resume` resumes it, so its bound runs again
            held = datetime.now(UTC) - _parse(e.paused_at)
            bound = (
                (_parse(e.bound) + held).replace(microsecond=0).isoformat().replace("+00:00", "Z") if e.bound else None
            )
            undo.update(bound=bound, paused_at=None)
        for copy in [x for r in self._graph().values() for x in r.holds(msg)]:
            copy.passes = [dict(p) for p in prior]  # each copy its own list, saved by the `_mark` below
        self._mark(msg, person=False, **undo)
        if e.paused_at:
            self._system_note(e.from_, f"steer {msg} resumed by the person: the clock runs again, until {bound}")
        kept = [x for x in self.person_inbox if x.id != msg]
        self.person_store.save(kept)
        self.person_inbox = kept
        asked = (e.recommend or {}).get("question")
        text = (
            f"{e.kind} {msg} — the person marked your pass-up Not clear: rewrite your --question and pass it up again."
            if asked
            else f"{e.kind} {msg} — the person could not follow the question you passed up: pass it up again with "
            "--question."
        )
        self._system_note(passer, text, wake="person", ends=e)
        await self._push_changes()

    async def _sweep_mail(self, now: datetime) -> None:  # noqa: C901 — TD-3722
        """Once a tick: an `ask` past its bound expires on every copy and a `steer` past its bound
        **lapses**; an addressee that exited leaves the `ask`s addressed to it pending, a closed one
        expires them — but for a **seat**, which is closed whenever it is empty and keeps them
        pending for its fill (design §4.10 lifecycle, §6 rule 3); read entries past retention are pruned, open asks
        exempt. Two things a `steer` does differently (§4.10 *What a person is asked*): its bound
        runs whatever becomes of the addressee — an exit leaves it no `pending` and a close expires
        nothing, it lapses on time — and while the person has **paused** it the sweep skips it
        outright, whatever `bound` reads. An `ask` to the person carries no bound at all, so nothing
        here ever reaches it."""
        stamp = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        self._adopt_orphans()  # before the bounds: an adopted `steer` lapses to its successor on time
        try:  # before the bounds: a `steer` the work settled applies no default (§4.10, TD-1469)
            await self._settle_by_work()
        except Exception:  # noqa: BLE001 — a reading it could not use: the bounds below still run
            log.exception("settling the person inbox's questions by the work failed")
        for r in list(self._graph().values()):
            for e in list(r.inbox):
                if not e.open or e.paused_at:
                    continue
                if e.bound and _parse(e.bound) <= now:
                    self._lapse_or_expire(e, stamp)
                elif e.kind == "steer":
                    continue  # the sender goes on: nothing the addressee does closes it early
                elif r.state == "closed" and r.seat is None and r.scale is None:
                    # a held extra is an empty seat as a seat is (§4.9 *Scaling with the work*): its mail waits
                    self._close_entry(e.id, "expired", stamp)
                elif is_ended(r) and r.id not in e.pending:
                    # a closed seat is an empty one (§6 rule 3): its question waits for the fill as
                    # an exited record's does, however long a ceiling, a gate or a down link holds it
                    self._mark(e.id, pending=r.id)
            for e in list(r.outbox):
                if e.open and not e.paused_at and e.bound and _parse(e.bound) <= now:
                    self._lapse_or_expire(e, stamp)
        for e in list(self.person_inbox):  # a `steer` to the person lapses on its bound; an `ask` has none
            if e.open and not e.paused_at and e.bound and _parse(e.bound) <= now:
                self._lapse_or_expire(e, stamp)
        if self._question_ended:  # rule 8's mark, written by a lapse (§6, TD-274)
            self._question_ended = False
            await self._push_changes()
        # the person inbox sheds its own FYIs whether or not retention is set (§4.10 rule 3, TD-2639)
        self._age_person_inbox(now)
        if mail.MAIL_RETENTION is None:
            return
        # the trail is kept like read mail: each entry for the retention window from when it ended
        # (design §4.10 *The Inbox is a queue*), so FYI does not grow without bound
        trail = [e for e in self.trail if not _older(e.get("last") or e.get("resolved_at"), now)]
        if len(trail) != len(self.trail):
            self.trail = trail
            self.attention_store.save(self.trail, self.attention_snoozed)
        kept = [e for e in self.person_inbox if self._keep(e, now, inbox=True, person=True)]
        if len(kept) != len(self.person_inbox):
            self.person_inbox = kept
            self.person_store.save(kept)
        held = frozenset(e.id for e in self.person_inbox)
        # a remembered answer waits for a groom pass that could have read it (§4.9b *Remember this*, TD-663)
        before = prefs_groom.read_before()
        for r in self._graph().values():
            dead_since = r.since if is_ended(r) else None
            mine = director_work.director_seat(r)
            inbox = [e for e in r.inbox if self._keep_in(r, e, now, before, dead_since=dead_since, director=mine)]
            outbox = [e for e in r.outbox if self._keep(e, now, inbox=False, held=held, director=mine)]
            if len(inbox) != len(r.inbox) or len(outbox) != len(r.outbox):
                r.inbox, r.outbox = inbox, outbox
                _prune_tallies(r)
                self._save(r)

    async def rpc_inbox_old(self, days: int = 30, caller: Any = None) -> dict[str, Any]:
        """`ao inbox --old [--days N]` (design §4.7, §4.10 *The person inbox sheds its own*, TD-2639): the person
        inbox's archive, the entries archived in the last `days`, newest first, each id once, each with its
        `archived_at` and `why`. A read that marks nothing, and **a person's only**, refused to every session as
        the person inbox is, with no own end's exception; served at the home, a node forwarding it."""
        agent_common.person_only(
            caller, "read the person inbox's archive", "§4.10 *The person inbox sheds its own*", self._graph()
        )
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise RpcError(f"--days takes a whole number of days, not {days!r}") from None
        if days < 1:
            raise RpcError("--days takes a whole number of days, 1 or more")
        graph = self._graph()
        entries = []
        for d in self.person_archive.read(days, datetime.now(UTC)):
            e = MailEntry.from_dict(d)
            entries.append(
                {
                    **mail.read_answers(e.to_dict()),
                    "from_role": mail.from_role(graph, PERSON, e.from_, controllers=self._ctl),
                    "archived_at": d.get("archived_at"),
                    "why": d.get("why"),
                }
            )
        return {"days": days, "entries": entries}

    def _age_person_inbox(self, now: datetime) -> None:
        """**An FYI ages into the archive** (design §4.10 *The person inbox sheds its own*, rule 3, TD-2639): each
        person-inbox entry `person_fyi_kept` does not keep leaves `PERSON_FYI_AGE` after its `at` for the archive
        (`why: age`), the archive written before the person inbox is saved. An append that fails is logged and the
        entries stay for the next sweep. The archive's month files past `PERSON_ARCHIVE_DAYS` are removed here too,
        once a pass."""
        try:
            self.person_archive.prune(now)
        except OSError:
            log.exception("pruning the person inbox's archive failed")
        due = now - mail.PERSON_FYI_AGE
        aged = [e for e in self.person_inbox if e.at and not person_fyi_kept(e) and _parse(e.at) <= due]
        if not aged:
            return
        try:
            self.person_archive.append(aged, "age", now)
        except OSError:
            log.exception("archiving %d aged FYIs of the person inbox failed: they stay for the next sweep", len(aged))
            return
        gone = {id(e) for e in aged}
        self.person_inbox[:] = [e for e in self.person_inbox if id(e) not in gone]
        self.person_store.save(self.person_inbox)

    def _lapse_or_expire(self, e: MailEntry, stamp: str) -> None:
        """A bound that ran out (design §4.10): a `steer` **lapses** — `closed_reason: lapsed`,
        never `expired_at`, because nothing failed — and the sender is told by a `system` note that
        wakes it **uncharged**, so a spent budget cannot hold it past the bound it set itself. An
        `ask` expires, as it always has.

        **An orphaned `steer` lapses to its default too** (§4.10 *An orphaned `steer` lapses to its
        default*, TD-271): the bound is the person's answer whoever is left to hear it, so the entry
        closes `lapsed` and the note is written into the **closed asker's mailbox**, where the
        record the name's next create puts there finds it. One **adopted** by a successor lapses as
        any does; neither wrote what the note reads, so both name the default. (From TD-213 until
        then the bound was cleared instead; an entry that happened to stays a question with no
        clock, which this sweep never reaches.)"""
        if e.kind == "steer":
            self._close_entry(e.id, "lapsed", stamp)
            text = f"steer {e.id} lapsed: go with your default"
            if e.adopted_at or e.orphaned:
                text = f'steer {e.id} about {e.about} lapsed: the default was "{e.default}"'
            self._system_note(e.from_, text, wake="uncharged", ends=e)
            if e.orphaned:  # nobody is left to act on the default: work for the asker's team (§6 rule 8)
                self._question_end(e, "lapsed")
        else:
            self._close_entry(e.id, "expired", stamp)

    def _keep_in(
        self,
        r: Session,
        e: MailEntry,
        now: datetime,
        before: datetime | None,
        *,
        dead_since: str | None = None,
        director: bool = False,
    ) -> bool:
        """`_keep` for an entry of `r`'s inbox, by the sweep and by a move alike (`_move_mail`: a fill, a resume, a
        rename): a **remembered** copy in the director's inbox is kept until a groom pass that could have read it
        concludes (§4.9b *Remember this*, TD-663), whatever its age. `before` is `prefs_groom.read_before()`."""
        seat = (r.seat or {}).get("trigger") == "prompt" and not r.builtin
        if seat and e.remember and prefs_groom.kept_remembered(e.read_at, before):
            return True
        return self._keep(e, now, inbox=True, dead_since=dead_since, director=director)

    @staticmethod
    def _keep(
        e: MailEntry,
        now: datetime,
        *,
        inbox: bool,
        person: bool = False,
        dead_since: str | None = None,
        held: frozenset[str] = frozenset(),
        director: bool = False,
    ) -> bool:
        """Lifecycle stage 3 (design §4.10): a read entry is kept for the retention window from
        `read_at` — or, for an `ask`, from when it closed or expired — and an open `ask` is never
        pruned. The sender's copy runs from `at`, and a sent reply carrying a `source` is kept
        `SOURCED_RETENTION` whatever else is pruned. `person`: the copy is the person inbox's,
        where a question the person answered is listed as owed.

        An unread inbox entry never ages out **while the record lives**. `dead_since` is when its
        record became `exited` or `closed`: the run it was addressed to is over, and an unread
        `note` or `reply` ages out on the same window from then (TD-072, TD-141) — the window, not
        the exit itself, because a resume carries mail forward and a worker resumed inside it still
        gets the note. One written **after** the record ended — a lapse's note or an orphan's answer
        left in a closed asker's mailbox (§4.10, TD-271) — runs from its own arrival instead, or a
        team wound down a day before the bound would lose it at the next sweep. An open `ask`
        or `steer` is untouched (`e.open`, above). `held`: the ids the person inbox still holds — a director
        note's outbox copy stays while the person's does, so `inbox --sent` names it (§4.9b; review of #5164).
        `director`: the copy is the director seat's, whose person's answers (its inbox) and the asks they answer (its
        outbox) are kept `FOR_DAYS`, so a `direct` send's `--for` can be read as long as it is good (§4.9b, TD-1938)."""
        if e.open or e.owes_for(session_inbox=inbox and not person) or mail.MAIL_RETENTION is None:
            # `owes`: a question that was answered and not reported back is kept until it is
            # (design §4.10 *Outcomes*) — the follow-up `--thread` names it, and the person's
            # Inbox lists it under *Waiting on them*, so pruning it would strand both.
            return True
        if _blocked_unreplied(e) and (e.handed or person or not inbox):
            # a `blocked` outcome nobody answered is kept, with no age, where an owing question is: only
            # the person's Reply or Dismiss, or its asker's newer send, ends it (§4.10, TD-1694)
            return True
        if not inbox and e.source and _parse(e.at) + mail.SOURCED_RETENTION > now:
            return True  # a sourced reply, in its sender's outbox (§4.9b): what `inbox --sent` reads
        if not inbox and e.kind == "ask" and director_work.gap_ask(e) and _parse(e.at) + director_work.ASKED_FOR > now:
            # the director's ask about a gap, in its outbox for thirty days: what *already asked* and `inbox --sent`
            # read (§4.9b *A gap*, §4.7; review of #5164)
            return True
        if director and _for_kept(e, now, inbox=inbox):
            return True  # the person's answer, or the ask it answers, while a --for could name it (§4.9b, TD-1938)
        if not inbox and e.shows and not e.closed_reason and e.id in held:
            return True  # the director's open note, still in the person inbox: what `inbox --sent` reads (§4.9b)
        since = kept_since(e, inbox=inbox)  # a replied one runs FYI's window from the reply (TD-1694)
        if since is None and inbox and dead_since:
            # from the later of the death and the arrival: a note written to a closed record — a
            # lapse, an orphan's answer (TD-271) — waits its window for the name's next create
            since = max(dead_since, e.at, key=_parse) if e.at else dead_since
        if since is None:
            return True
        return _parse(since) + mail.MAIL_RETENTION > now

    async def rpc_clear_work(self, team: str = "", caller: Any = None) -> dict[str, Any]:  # noqa: C901 — TD-3722
        """Dismiss's half of the **Inbox row: team start** (design §6 rule 8, §4.5a, TD-227): the ids
        of the team's `work_waiting` are added to each named member's `lane_seen`, so those entries
        do not ask again and a later one does, and the mark is removed. A person's own, refused to a
        session as `set_settings` is, and the home's alone (`modes.HOME_EDITS`). `{team, cleared,
        ids}`: `cleared` false when no work was waiting. A mark's **held part** (`seats_held`, §6 rule 8 *A team
        that stopped*, TD-1564) stays: a held-only mark answers `cleared: false` and is left, and a mixed one
        becomes `{at, repo, members: {}, seats_held, seats_held_by, seats_held_at}`, `stopped` kept where it stood."""
        agent_common.person_only(caller, "clear a team's waiting work", "§6 rule 8", self._graph())
        if self.mode != "home":
            raise RpcError("clear_work runs at the home (design §6 rule 8): this host is a node")
        team = str(team or "").strip()
        if not team:
            raise RpcError("clear_work needs the team whose work to dismiss")
        teams = self._host_rec.get("teams") or {}
        rec = teams.get(team) or {}
        mark = rec.get("work_waiting")
        if not isinstance(mark, dict):
            return {"team": team, "cleared": False, "ids": []}
        named = mark.get("members") if isinstance(mark.get("members"), dict) else {}
        kept = mark.get("seats_held")
        if kept and not any(isinstance(v, list) and v for v in named.values()):
            # a held-only mark (§6 rule 8 *A team that stopped*, TD-1564): its questions still wait, so a dismissed
            # count would only come back on the next tick — no press but the Start, or the questions closing, clears it
            return {"team": team, "cleared": False, "ids": []}
        # a question ends once (§6 rule 8 *A question's end is work*, TD-274): its reference is not
        # lane news, and is not written to `lane_seen`
        asked = {(str(q.get("name")), str(q.get("ref"))) for q in mark.get("questions") or [] if isinstance(q, dict)}
        for r in self._graph().values():
            ids = named.get(r.name)
            if r.team != team or r.superseded_by or r.lane_seen is None or not isinstance(ids, list):
                continue
            held = list(r.lane_seen.get("ids") or [])
            if add := [str(i) for i in ids if str(i) not in held and (r.name, str(i)) not in asked]:
                r.lane_seen = {**r.lane_seen, "at": now_iso(), "ids": [*held, *add]}
                self._save(r)
        if kept:  # Dismiss leaves the held part, `stopped` with it where it stood, its questions dropped (TD-1564)
            keys = ("at", "repo", "stopped", "seats_held", "seats_held_by", "seats_held_at")
            rec["work_waiting"] = {**{k: mark[k] for k in keys if k in mark}, "members": {}}
        else:
            rec.pop("work_waiting", None)
        if not rec:
            teams.pop(team, None)
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("writing the home's host record failed")
        await self._push_changes()
        ids = sorted({str(i) for v in named.values() if isinstance(v, list) for i in v})
        log.info("rule 8: %s's work waiting dismissed by the person: %s", team, ", ".join(ids))
        return {"team": team, "cleared": True, "ids": ids}

    async def rpc_work_start(self, team: str = "", caller: Any = None) -> dict[str, Any]:
        """Start's half of the **Inbox row: team start** for a team that runs on (design §6 rule 8 *A
        member that finished while its team runs on*, §4.5a, TD-466): the members the team's
        `work_waiting` names are replayed, each alone, under the five bounds — rule 8's own start
        (`_work_start`), which reads at the start whether the team is wound down and replays it whole
        if it is. A person's own, and the home's alone (`modes.HOME_EDITS`). `{team, started, ids,
        held}`: `started` false and `held` the mark's `{why, …}` when a bound holds the start back,
        which the page says in the row's words; false with no `held` when no work was waiting. Under
        `on_work: off` the tick writes no mark, so there is nothing for it to start."""
        agent_common.person_only(caller, "start a team's waiting members", "§6 rule 8", self._graph())
        if self.mode != "home":
            raise RpcError("work_start runs at the home (design §6 rule 8): this host is a node")
        team = str(team or "").strip()
        if not team:
            raise RpcError("work_start needs the team whose members to start")
        if self._first_shape_off:  # rule 8 starts no team for work after the cut-over (§4.9e)
            return {"team": team, "started": False, "ids": [], "held": None}
        teams = self._host_rec.setdefault("teams", {})
        rec = teams.get(team) or {}
        mark = rec.get("work_waiting")
        if not isinstance(mark, dict):
            return {"team": team, "started": False, "ids": [], "held": None}
        if not any(isinstance(v, list) and v for v in (mark.get("members") or {}).values()):
            # a held-only mark (§6 rule 8, TD-1564): questions alone start no team, and the mark stays — asked
            # before a stopped mark is refused and before the mark is taken away
            return {"team": team, "started": False, "ids": [], "held": None}
        if mark.get("stopped"):
            raise RpcError(
                f"{team} stopped: rule 8 never starts a stopped team — Start it from its card (design §6 rule 8 "
                "*A team that stopped*)"
            )
        ids = sorted({str(i) for v in (mark.get("members") or {}).values() if isinstance(v, list) for i in v})
        records = [r for r in self._graph().values() if r.team == team]
        conf = settings_mod.teams(settings_mod.load()).get(team) or {}
        new = await self._work_start(team, mark, rec, records, conf, datetime.now(UTC))
        if new is None:
            rec.pop("work_waiting", None)
        else:
            rec["work_waiting"] = new
        teams[team] = rec
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("writing the home's host record failed")
        await self._push_changes()
        held = (new or {}).get("held")
        log.info(
            "rule 8: %s's waiting members started by the person: %s%s", team, ", ".join(ids), " (held)" if held else ""
        )
        return {"team": team, "started": new is None, "ids": ids, "held": held}

    async def rpc_clear_mark(
        self, id: str, kind: str = "", pr: int | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """Dismiss's half of the two rows the tick's reads raise (design §4.5a, §6 rules 10 and 11,
        TD-258). `kind: cadence` with `pr` takes `row` off that PR's `checks` entry — the entry
        stays as the record of the read, and a fail read later, at a new head or after a new `done`, is the row again —
        and the row's snooze with it; `kind: held` marks every standing `held_missed` entry
        `dismissed`, kept so that its PR is never read as a crossing again. A person's own,
        refused to a session as `clear_work` is, and the home's alone (`modes.HOME_EDITS`): both
        fields are home-owned, a node's member's too. `{id, kind, cleared}`: `cleared` the PRs
        whose mark went, empty when none stood."""
        agent_common.person_only(caller, "dismiss a mark", "§4.5a", self._graph())
        if self.mode != "home":
            raise RpcError("clear_mark runs at the home (design §6 rules 10 and 11): this host is a node")
        s = self._find(self._addr(id))
        addr = self._address(s)
        if kind == "cadence":
            if isinstance(pr, bool) or not isinstance(pr, int):
                raise RpcError("clear_mark cadence needs the PR whose row to dismiss")
            s.checks, stood = cadence_mod.dismiss(s.checks, pr)
            cleared = [pr] if stood else []
            if self.attention_snoozed.pop(f"{addr}|cadence:{pr}", None) is not None:
                self.attention_store.save(self.trail, self.attention_snoozed)
        elif kind == "held":
            s.held_missed, cleared = held_mod.dismiss(s.held_missed, now_iso())
        else:
            raise RpcError(f"unknown mark {kind!r}; the marks a person dismisses are: cadence, held")
        if cleared:
            self._save(s)
            await self._push_changes()
            log.info("%s: %s row dismissed by the person: %s", addr, kind, ", ".join(f"#{n}" for n in cleared))
        return {"id": addr, "kind": kind, "cleared": cleared}


def _for_kept(e: MailEntry, now: datetime, *, inbox: bool) -> bool:
    """In the director seat's mailbox (§4.9b *Acting by delegation*, TD-1938): the person's reply in its inbox, and its
    ask to the person in its outbox once answered, each `FOR_DAYS` from the answer — the reply's `at`, the ask's
    `closed_at` — what a `direct` send's `--for` is checked against."""
    days = timedelta(days=director_work.FOR_DAYS)
    if inbox:
        return e.from_ == PERSON and e.kind == "reply" and bool(e.at) and _parse(e.at) + days > now
    since = e.closed_at if e.closed_reason == "replied" else None
    return e.kind == "ask" and PERSON in e.to and bool(since) and _parse(str(since)) + days > now
