"""The sorter's seat on the home (design §4.9f *The sorting*, TD-3636): its record, its fill and what goes into it,
the reading of its answer, and every way a fill ends with none. `sorting` is what it is given and the checks; this is
the tick's side.

The fill in hand is `intake/sorter.json`, so a home stopped at any step finds which items are with which session. An
item is *with a session* only once the create has landed: until then it is `new`, or `rereading` with no reader. The
seat is never moved to another login, is never paused by the usage gate, and raises no ceiling row: a fill that ends
with no answer gives its items back, and a fresh fill takes what waits then."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import accounts as accounts_mod
from sessionorc import adapters, builtinstore, intake, logins, paths, sorting, teamstore
from sessionorc import settings as settings_mod
from sessionorc.agent_common import FILL_CEILING, FILL_WINDOW, RpcError
from sessionorc.agent_stage import home_call
from sessionorc.instants import instant
from sessionorc.models import SORTER_MARK, Session, is_ended, now_iso
from sessionorc.store import _atomic_write

log = logging.getLogger("sessionorc.sorter")

NAME = "sorter"
ANSWER_WAIT = timedelta(minutes=10)  # an item given this long with no usable answer goes back (§4.9f)
RETRY_AFTER = timedelta(minutes=5)  # how long a launch refused holds an item back from another fill
LIMIT_PASS = timedelta(minutes=10)  # a limit that gave no reset passes its login over this long
TRIES = 2  # a second failed try of an item ends it
CONVERSATIONS_KEPT = 500
NO_LOGIN = "no login can run the sorting: see Built-in seats"
NOT_STARTED = "the sorting could not be started"


def state_file() -> Path:
    return intake.intake_dir() / "sorter.json"


def read_state() -> dict[str, Any]:
    """The sorter's state: the fill in hand, the logins passed over and every conversation it has held. A file that
    cannot be read is logged and read as empty, and the items it named go back to wait."""
    try:
        got = json.loads(state_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.error("the sorter's state cannot be read, so its items wait again: %s", e)
        return {}
    return got if isinstance(got, dict) else {}


def write_state(state: dict[str, Any]) -> None:
    intake.intake_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    _atomic_write(state_file(), json.dumps(state, indent=1) + "\n", mode=0o600, sync=True)


def _clock(at: datetime) -> str:
    return at.astimezone().strftime("%H:%M")


class Waiting:
    """One item that waits to be sorted: the note, the part it is, and the `sorting.Item` asked of it."""

    def __init__(self, note: dict[str, Any], part: dict[str, Any], *, reread: bool):
        self.note, self.part, self.reread = note, part, reread
        self.item = sorting.Item(
            id=part["id"],
            words=part["words"] if reread else note["words"],
            files=list(part["files"] if reread else note.get("files") or []),
            place=note.get("place") or "",
            priority=part["priority"],
            question=part.get("question", "") if reread else "",
            added=list(part.get("added", [])) if reread else [],
            reread=reread,
            not_repo=str((note.get("back") or {}).get("repo") or ""),
        )

    @property
    def personal(self) -> bool:
        return not self.reread and self.note.get("place") == intake.PERSONAL

    def holder(self) -> dict[str, Any]:
        """Where the failed tries and the waiting why are kept: the part read again, else the note."""
        return self.part if self.reread else self.note


class SorterMixin:
    """Expects the agent's records and `_intake_*`, `_replay`, `_fills_in_window`, `_tools_fresh`, `rpc_gate`,
    `rpc_create`, `rpc_close`, `_projected` and `_submit`."""

    # -- what waits ---------------------------------------------------------------------------------

    async def _sorter_items(self) -> tuple[list[Waiting], list[Waiting]]:
        """`(waiting, with_session)`: every note not sorted and part read again, oldest note first."""
        notes, _bad = await asyncio.to_thread(intake.read_notes)
        waiting: list[Waiting] = []
        held: list[Waiting] = []
        for note in notes:
            whole = intake.find_part(note, f"{note['id']}.0")
            if note["state"] in ("new", "sorting") and whole is not None and whole["state"] == "whole":
                (held if note["state"] == "sorting" else waiting).append(Waiting(note, whole, reread=False))
            for p in note["parts"]:
                if p["state"] == "rereading":
                    (held if p.get("reader") else waiting).append(Waiting(note, p, reread=True))
        return waiting, held

    async def _sorter_find(self, pid: str) -> Waiting | None:
        """The item `pid` where it still waits or is being read; None once a press has settled it."""
        m = intake.PART_ID.fullmatch(pid)
        note = await asyncio.to_thread(intake.read_note, m.group(1)) if m else None
        part = intake.find_part(note, pid) if note is not None else None
        if note is None or part is None:
            return None
        if part["state"] == "rereading":
            return Waiting(note, part, reread=True)
        if part["state"] == "whole" and note["state"] != "sorted":
            return Waiting(note, part, reread=False)
        return None

    # -- the record ---------------------------------------------------------------------------------

    def _sorter_record(self, records: Iterable[Session]) -> Session | None:
        mine = (r for r in records if r.builtin == SORTER_MARK and not r.superseded_by)
        return next((r for r in mine if r.host == self.host), None)  # type: ignore[attr-defined]

    async def _sorter_write(self, records: list[Session]) -> None:
        """Write the record where none stands, whether or not any team is started (§4.9d *A seventh, the sorter*)."""
        if self._sorter_record(records) is not None:
            return
        try:
            directory = paths.sorter_dir()
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            params = await asyncio.to_thread(home_call("stage_tick").sorter_create, directory)
            await self.rpc_create(**params)  # type: ignore[attr-defined]
        except (RpcError, OSError) as e:
            log.warning("the sorter's record could not be written: %s", e)

    # -- the pass -----------------------------------------------------------------------------------

    async def _sorter_pass(self, s: Session, now: datetime, records: list[Session]) -> None:
        """The sorter's own rule 3, run each tick in place of the seats' (§4.9f): look at a fill in hand, close a
        finished one, and fill it when something waits."""
        if s.suspended or s.superseded_by:
            return
        state = await asyncio.to_thread(read_state)
        if state.get("items"):
            await self._sorter_watch(s, now, state)
            return
        if state.get("close"):
            if not is_ended(s) and s.adapter_id == state.get("close"):
                await self._sorter_close(s)
                if not is_ended(s):
                    return
            state.pop("close", None)
            await asyncio.to_thread(write_state, state)
        waiting, held = await self._sorter_items()
        for w in held:  # with a session no fill holds: the state was lost
            await self._sorter_give_back(w)
        if not is_ended(s):
            return  # a session of the person's own on the record: filled once it has ended
        due = [w for w in waiting if (at := instant(w.holder().get("after"))) is None or at <= now]
        mark = {"at": now_iso(), "by": "notes"} if due else None
        if bool(mark) != bool(s.seat_due):
            s.seat_due = mark
            self._save(s)  # type: ignore[attr-defined]
            await self._push_changes()  # type: ignore[attr-defined]
        if due:
            await self._sorter_fill(s, now, records, state, due)

    async def _sorter_close(self, s: Session) -> None:
        try:
            await self.rpc_close(s.id, closer={"by": "tick", "why": "seat"})  # type: ignore[attr-defined]
        except RpcError as e:
            log.warning("%s: could not be closed: %s", s.id, e)

    # -- the login ----------------------------------------------------------------------------------

    async def _sorter_login(self, state: dict[str, Any], now: datetime) -> tuple[dict[str, Any] | None, str]:
        """`(on_login, why)`: the `create` arguments for the first usable login of the `default` set's list that can
        run the sorter and was not limited under it, else None and why it waits."""
        doc = settings_mod.load()
        entry = builtinstore.sets(doc)[builtinstore.DEFAULT]
        model = builtinstore.model(entry, builtinstore.SORTER)
        order = list(entry["logins"])
        passed = {
            lk: until
            for lk, t in (state.get("passed") or {}).items()
            if (until := instant(t)) is not None and until > now
        }
        able = builtinstore.order_for(order, builtinstore.SORTER)
        read, gate = await self._tools_fresh(), await self.rpc_gate()  # type: ignore[attr-defined]
        rows = teamstore.login_rows(read, self._projected(gate["accounts"], doc, now), 0, now)  # type: ignore[attr-defined]
        pick = teamstore.pick([lk for lk in able if lk not in passed], model, rows) if able else {"state": "none"}
        if pick["state"] == "usable" and pick.get("login"):
            login = str(pick["login"])
            return {
                "login": login,
                "adapter": logins.split(login)[0],
                "profile": "",
                "seat_model": model,
                "login_list": order,
            }, ""
        if waits := [t for lk, t in passed.items() if lk in able]:
            return None, f"at its limit until {_clock(min(waits))}"
        log.info("the sorter is not filled: %s", pick.get("why"))
        return None, NO_LOGIN

    # -- the fill -----------------------------------------------------------------------------------

    async def _sorter_why(self, items: list[Waiting], why: str) -> None:
        """What each waiting item's *Not sorted yet* reads, written only where it changed; no try is counted."""
        async with self._intake_lock():  # type: ignore[attr-defined]
            for w in items:
                got = await self._sorter_find(w.item.id)
                if got is not None and got.holder().get("why", "") != why:
                    got.holder()["why"] = why
                    await self._intake_save(got.note)  # type: ignore[attr-defined]

    async def _sorter_fill(  # noqa: C901 — TD-3722
        self, s: Session, now: datetime, records: list[Session], state: dict[str, Any], due: list[Waiting]
    ) -> None:
        fills = self._fills_in_window(s, records, now)  # type: ignore[attr-defined]
        if len(fills) >= FILL_CEILING:
            oldest = min(at for e in fills if (at := instant(e.get("at"))) is not None)
            # no `restart_ceiling`, no row and no line to anyone (§4.9f *Its fills have the ceiling*)
            await self._sorter_why(due, f"{FILL_CEILING} sortings in an hour: the next is at "
                                   f"{_clock(oldest + FILL_WINDOW)}")  # fmt: skip
            return
        try:
            on_login, why = await self._sorter_login(state, now)
        except (RpcError, OSError, logins.LoginError) as e:
            log.warning("the logins could not be read for the sorter: %s", e)
            return
        if on_login is None:
            await self._sorter_why(due, why)
            return
        by_item = {w.item.id: w for w in due}
        given_items, too_long = sorting.take_items([w.item for w in due])
        for item in too_long:
            await self._sorter_fail(by_item[item.id], sorting.TOO_MANY_AT, final=True)
        if not given_items:
            return
        given = [by_item[i.id] for i in given_items]
        roots = list(self._intake_repos().values())  # type: ignore[attr-defined]
        accounts = await asyncio.to_thread(accounts_mod.repo_accounts, roots, dict(self._repos))  # type: ignore[attr-defined]
        try:
            brief = await asyncio.to_thread(home_call("stage_tick").sorter_brief)
        except (RpcError, OSError) as e:
            log.warning("the sorter's brief could not be read: %s", e)
            return
        prompt, listed = sorting.build_prompt(brief, given_items, accounts)
        before = len(s.restarts)
        await self._replay(  # type: ignore[attr-defined]
            s, "fill", keep_mail=True, prompt=prompt, whole_prompt=True, **on_login
        )
        new = self.sessions.get(s.id)  # type: ignore[attr-defined]
        if new is None or new is s:
            if len(s.restarts) > before and (error := s.restarts[-1].get("error")):
                for w in given:
                    await self._sorter_fail(w, f"{NOT_STARTED}: {error}", after=now + RETRY_AFTER)
            return  # nothing made, nothing given: a server's refusal waits for the next tick
        conversations = [*(state.get("conversations") or []), *([new.adapter_id] if new.adapter_id else [])]
        state.update(
            conversations=conversations[-CONVERSATIONS_KEPT:],
            conversation=new.adapter_id,
            at=now_iso(),
            items=[w.item.id for w in given],
            asked=1,
            first={},
            listed=listed,
            places=[
                a["repo"]
                for a in accounts
                if a["root"] and (self._repos.get(a["root"]) or {}).get("ledger")  # type: ignore[attr-defined]
            ],
        )
        await asyncio.to_thread(write_state, state)
        async with self._intake_lock():  # type: ignore[attr-defined]
            for w in given:
                got = await self._sorter_find(w.item.id)
                if got is None:
                    continue
                mark = {"session": new.id, "at": now_iso()}
                if got.reread:
                    got.part["reader"] = mark
                else:
                    got.note["state"], got.note["sorting"] = "sorting", mark
                got.holder()["why"] = ""
                got.holder().pop("after", None)
                await self._intake_save(got.note)  # type: ignore[attr-defined]

    # -- a fill that ends ----------------------------------------------------------------------------

    async def _sorter_give_back(self, w: Waiting) -> None:
        """An item with no session on it again, with no try counted."""
        async with self._intake_lock():  # type: ignore[attr-defined]
            got = await self._sorter_find(w.item.id)
            if got is None:
                return
            if got.reread:
                got.part.pop("reader", None)
            else:
                got.note["state"] = "new"
                got.note.pop("sorting", None)
            await self._intake_save(got.note)  # type: ignore[attr-defined]

    async def _sorter_fail(self, w: Waiting, why: str, *, final: bool = False, after: datetime | None = None) -> None:
        """A failed try of one item: it waits again with its why, and at the second (or `final`) it is ended — a note
        `unsorted`, a part read again back in the state it left, a note that named Personal filed whole."""
        async with self._intake_lock():  # type: ignore[attr-defined]
            got = await self._sorter_find(w.item.id)
            if got is None:
                return
            holder = got.holder()
            fails = int(holder.get("fails") or 0) + 1
            holder["fails"] = fails
            if final or fails >= TRIES:
                self._sorter_end(got, why)
            else:
                if got.reread:
                    got.part.pop("reader", None)
                else:
                    got.note["state"] = "new"
                    got.note.pop("sorting", None)
                holder["why"] = why if why.startswith(NOT_STARTED) else ""
                if after is not None:
                    holder["after"] = after.isoformat()
            await self._intake_save(got.note)  # type: ignore[attr-defined]

    def _sorter_end(self, w: Waiting, why: str) -> None:
        if w.reread:
            p = w.part
            for k in ("reader", "after", "fails"):  # its tries end with it: a later *Fix it* has two of its own
                p.pop(k, None)
            p["state"], p["why"] = p.pop("was", "ready"), f"Your change could not be read: {why}"
        elif w.personal:
            self._sorter_put(w, sorting.whole_personal(w.item))
        else:
            w.note["state"], w.note["why"] = "unsorted", why
            w.note.pop("sorting", None)
            w.note.pop("after", None)

    def _sorter_put(self, w: Waiting, fields: list[dict[str, Any]]) -> None:
        """One item's answer in its place: a note's parts for its whole part, or a part read again, which keeps its
        id, the rest taking the note's next numbers."""

        def make(n: int, f: dict[str, Any]) -> dict[str, Any]:
            more = {k: v for k, v in f.items() if k not in ("words", "place", "priority")}
            if more.get("seen"):
                more["seen"] = self._personal_queue_id(more["seen"])  # type: ignore[attr-defined]
            state = intake.waits_on_person(f)
            return intake.new_part(
                w.note["id"], n, f["words"], state=state, place=f["place"], priority=f["priority"], **more
            )

        note = w.note
        if not w.reread:
            intake.apply_answer(note, [make(n, f) for n, f in enumerate(fields, 1)])
            return
        kept = w.part
        first = make(int(kept["id"].rsplit(".", 1)[1]), fields[0])
        first["added"] = kept["added"]
        # a Personal part's take stays its own, so a push that lands late, or landed already, is still found
        # (§4.9f *Its take*)
        first |= {k: kept[k] for k in ("take", "pushed", "big") if k in kept}
        kept.clear()
        kept.update(first)
        top = max(int(p["id"].rsplit(".", 1)[1]) for p in note["parts"])
        rest = [make(top + i, f) for i, f in enumerate(fields[1:], 1)]
        for p in (kept, *rest):  # read again because the person said more, so each waits for their Approve
            p["changed"] = True
        note["parts"] += rest

    async def _sorter_release(self, s: Session, state: dict[str, Any], *, why: str = "", tried: bool = False) -> None:
        """Every item of the fill back to wait, a failed try of each where `tried`; the session closed."""
        ids = list(state.get("items") or [])
        state.update(items=[], first={}, asked=0)
        await asyncio.to_thread(write_state, state)
        for pid in ids:
            w = await self._sorter_find(pid)
            if w is None:
                continue
            if tried:
                await self._sorter_fail(w, why)
            else:
                await self._sorter_give_back(w)
        if not is_ended(s) and s.adapter_id == state.get("conversation"):
            await self._sorter_close(s)

    async def _sorter_watch(self, s: Session, now: datetime, state: dict[str, Any]) -> None:
        """One look at the fill in hand, the first after a restart among them (§4.9f *A fill that ends with no
        answer*)."""
        if is_ended(s) or s.adapter_id != state.get("conversation"):
            await self._sorter_release(s, state, why=sorting.STOPPED, tried=True)
            return
        if s.state == "limited":
            until = instant(s.limited_reset) or now + LIMIT_PASS
            if s.login:
                state["passed"] = {**(state.get("passed") or {}), s.login: until.isoformat()}
            await self._sorter_release(s, state)
            return
        if s.gated or (s.login and not await self._sorter_login_holds(s, now)):
            await self._sorter_release(s, state)
            return
        if s.first_prompt_error:
            await self._sorter_release(s, state, why=sorting.STOPPED, tried=True)
            return
        if (at := instant(state.get("at"))) is None or now - at >= ANSWER_WAIT:
            await self._sorter_release(s, state, why=sorting.STOPPED, tried=True)
            return
        if s.state != "idle" or s.first_prompt or not s.first_prompt_sent_at:
            return
        text = await self._sorter_answer(s, int(state.get("asked") or 1))
        if text is not None:
            await self._sorter_read(s, state, text)

    async def _sorter_login_holds(self, s: Session, now: datetime) -> bool:
        """Whether the fill's login can still be used: not gated and still signed in. An unreadable read holds it."""
        try:
            doc = settings_mod.load()
            read, gate = await self._tools_fresh(), await self.rpc_gate()  # type: ignore[attr-defined]
            rows = teamstore.login_rows(read, self._projected(gate["accounts"], doc, now), 0, now)  # type: ignore[attr-defined]
        except (RpcError, OSError, logins.LoginError) as e:
            log.warning("the logins could not be read for the sorter: %s", e)
            return True
        return teamstore.pick([str(s.login)], str(s.seat_model or ""), rows)["state"] == "usable"

    async def _sorter_answer(self, s: Session, asked: int) -> str | None:
        """The session's last message to the `asked`-th prompt, read from its transcript; None until it is there."""
        fn = getattr(adapters.get(s.adapter), "read_transcript", None)
        if fn is None or not s.adapter_id:
            return None
        t = await asyncio.to_thread(fn, s.adapter_id, Path(s.dir), s.profile, turns=asked + 2)
        if t is None:
            return None
        prompts = [i for i, e in enumerate(t.entries) if e.kind == "prompt"]
        if len(prompts) < asked:
            return None
        said = [e.text for e in t.entries[prompts[-1] + 1 :] if e.kind == "text"]
        return "".join(said) if said else None

    async def _sorter_read(self, s: Session, state: dict[str, Any], text: str) -> None:  # noqa: C901 — TD-3722
        """Every check of *What the home checks*, each item by itself, and the one retry."""
        answer = sorting.parse_answer(text)
        asked = int(state.get("asked") or 1)
        places, listed = state.get("places") or [], state.get("listed") or []
        first = state.get("first") or {}
        failed: dict[str, sorting.Checked] = {}
        ids = list(state.get("items") or [])
        async with self._intake_lock():  # type: ignore[attr-defined]
            for pid in list(ids):
                w = await self._sorter_find(pid)
                if w is None:
                    ids.remove(pid)  # a press settled it: the answer is thrown away
                    continue
                if answer is None:
                    got = sorting.Checked(faults=["the answer is not one JSON object"])
                else:
                    got = sorting.check_item(w.item, answer.get(pid), places, listed)
                was = first.get(pid)
                if asked == 1:
                    if not got.ok:
                        failed[pid] = got
                        first[pid] = {"parts": got.parts, "faults": got.faults, "left": got.left,
                                      "lost_files": got.lost_files}  # fmt: skip
                        continue
                    self._sorter_put(w, got.parts)
                elif not got.faults:
                    self._sorter_put(w, got.parts + sorting.left_parts(w.item, got))
                elif was and not was["faults"]:  # its only fault was something left over: the first answer stands
                    earlier = sorting.Checked(parts=was["parts"], left=was["left"], lost_files=was["lost_files"])
                    self._sorter_put(w, earlier.parts + sorting.left_parts(w.item, earlier))
                else:
                    self._sorter_end(w, sorting.NO_ANSWER)
                    await self._intake_save(w.note)  # type: ignore[attr-defined]
                    ids.remove(pid)
                    continue
                w.note.pop("fails", None)
                await self._intake_save(w.note)  # type: ignore[attr-defined]
                ids.remove(pid)
        state["items"], state["first"] = ids, first
        if failed:
            await asyncio.to_thread(write_state, state)  # the items done are done, whatever the send does
            message = sorting.retry_message(failed)[: sorting.PROMPT_CAP // 2]
            try:
                await self._submit(s.id, adapters.get(s.adapter), message)  # type: ignore[attr-defined]
            except (RpcError, OSError) as e:
                log.warning("%s would not take what failed; tried again next tick: %s", s.id, e)
                return
            state.update(asked=2, at=now_iso())
        if not state["items"]:
            state.update(items=[], first={}, asked=0, close=state.get("conversation"))
        await asyncio.to_thread(write_state, state)
        if not state["items"]:
            await self._sorter_close(s)
