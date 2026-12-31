"""Serving clients (TD-108 step 1): one org to a client (design §4.4a *A node's records at the home*), the
event stream, and the socket's connection handling — the JSON-lines RPC, the identity check at the door, the
reply line — as a mixin `HostAgent` inherits. Moved as written; the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import select
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import (
    adapters,
    agent_common,
    agent_ops,
    identity,
    link,
    logins,
    mail,
    modes,
    naming,
    paths,
    reports,
    stall,
    termhome,
)
from sessionorc import cadence as cadence_mod
from sessionorc import held as held_mod
from sessionorc import settings as settings_mod
from sessionorc.agent_common import (
    BRIEF_CLAUSE,
    FLOW_CLAUSE,
    LOGIN_ACTS,
    NODE_READS,
    PUSH_OPEN,
    RpcError,
    _drop_unknown,
    _peer_args,
    _reply_line,
    log,
)
from sessionorc.instants import instant
from sessionorc.models import (
    Session,
    context_over_text,
    now_iso,
)


def _instant_key(at: str) -> datetime:
    """An instant off a record, for ordering; an unreadable one sorts first, so it never moves a clock on."""
    return instant(at) or datetime.min.replace(tzinfo=UTC)


def _peer_gone(writer: Any) -> bool:
    """Whether a connection's client has gone (TD-2490): the transport closed, or its socket hung up — a Unix socket
    reports `POLLHUP` once the other end has closed, and not when it has only shut its writing side. Asked of the
    socket by `poll`, never by a read, so nothing in the buffer is consumed. A writer with no socket (an in-process
    test's) never reads gone."""
    if writer.is_closing():
        return True
    sock = writer.get_extra_info("socket")
    if sock is None:
        return False
    fd = sock.fileno()
    if fd < 0:
        return True
    p = select.poll()
    p.register(fd, 0)  # POLLHUP and POLLERR are reported whatever the mask asks
    return any(ev & (select.POLLHUP | select.POLLERR) for _, ev in p.poll(0))


def _await_chain(task: asyncio.Future[Any]) -> str:
    """What a pending call awaits (TD-2490): its coroutines from the call down, each `name (file:line)`, and the
    awaitable at the end — a log line that names the call that parks, which a task's own stack (its top frame
    alone) does not."""
    out: list[str] = []
    obj: Any = task.get_coro() if isinstance(task, asyncio.Task) else task
    while obj is not None and len(out) < 40:
        obj = stall.unwrapped(obj) or obj  # through a timed section to what it drives (TD-4436)
        frame = getattr(obj, "cr_frame", None) or getattr(obj, "gi_frame", None)
        if frame is None:
            out.append(type(obj).__name__)
            break
        out.append(f"{frame.f_code.co_qualname} ({Path(frame.f_code.co_filename).name}:{frame.f_lineno})")
        obj = getattr(obj, "cr_await", None) or getattr(obj, "gi_yieldfrom", None)
    return " → ".join(out) or "nothing"


def _reply_text(req: dict[str, Any], resp: dict[str, Any]) -> bytes:
    """`_reply_line` for this host's own socket, the loop's time making it counted as `replies` (§4.4 *What the calls
    and the tick's steps spend is named too*, TD-4436); no caller of it is inside a timed section."""
    start = time.perf_counter()
    line = _reply_line(req, resp)
    stall.spent.add("replies", time.perf_counter() - start)
    return line


def _said(word: Any) -> str:
    """A caller's own word in a log line (the method, the name it claims), bounded as `agent_identity`'s lines bound
    it (TD-1644, TD-1646)."""
    return str(word)[:60]


def _log_pending(task: asyncio.Future[Any], req: dict[str, Any], peer: Any, start: float) -> None:
    """A call still pending at `DISPATCH_SLOW` (TD-2490), once: its method, caller, pid, age and what it awaits."""
    log.warning(
        "rpc %s from %s (pid %s) pending %.0fs, awaiting: %s",
        _said(req.get("method")),
        _said(req.get("caller")),
        peer,
        time.monotonic() - start,
        _await_chain(task),
    )


class ServeMixin:
    # -- one org, to a client (design §4.4a "A node's records at the home") -----------------------

    def _view(
        self, s: Session, *, bookkeeping: bool = False, graph: dict[str, Session] | None = None
    ) -> dict[str, Any]:
        """The view a client gets. This host's record is `s.view()`. Another host's carries its
        address as `id`, and while that host's link is down reads `unreachable` — an overlay on the
        view, never a state on the record."""
        v = s.view(bookkeeping=bookkeeping)
        # §4.3 *A record with no agent* (TD-665): derived here from the adapter, a node's own
        # records included, never stored — every reader keys on it, never on an adapter's name
        v["agent"] = adapters.has_agent(s.adapter)
        # §4.8 *A claim is a lease* (TD-4130): the repo its claims are in, resolved where the checkouts' names are,
        # so a page's line of who holds a reference goes by the pair the home's mail goes by
        if any(e.status == "claimed" for e in s.progress):
            v["claim_repo"] = self._claim_repo(s)  # type: ignore[attr-defined]
        # §4.3 *Unattended work needs a usage reading and a limit* (TD-3522): what the person has not allowed of what
        # the tool lacks, here so a session reads it too — the `settings` RPC is a person's own
        live = s.tool_lacks and s.unattended and s.state != "closed"
        if live and (missing := adapters.unallowed(s.adapter, s.tool_lacks, settings_mod.load())):
            v["needs_ok"] = missing
        # §4.3 *Permissions: no channel* (TD-785): whether Allow / Deny can answer its permission, the
        # same derivation — a tool with no channel (Gemini CLI) is answered in its terminal alone
        v["permission_channel"] = adapters.permission_channel(s.adapter)
        # §4.10 *between the person's own sessions* (TD-1069): a record before the field reads resolved
        # — false on a host that carries no person, read from the one graph (§4.4a, TD-3015)
        if graph is None:
            graph = self._graph()
        v["by_person"] = mail.by_person(s, graph)
        # design §4.8a *An alarm's answers* (TD-077 b): **who answers for this record** — its
        # first live controller, read from the control graph and never from a badge (§9 invariant
        # 9). The page draws **Log TD** only where this is non-null and says *no session answers
        # for this one* where it is, which it can only do if it knows before it draws; and the
        # RPC reads the same function, so drawn-or-not and refused-or-not cannot disagree.
        v["alarm_to"] = self._answers_for(s, graph)
        # §4.10 *When it is read* (TD-168): the composer's sentence for each kind, as a person reads
        # it — computed here so the dialog opens with it and asks nothing; a `reply` reads as a note
        now = datetime.now(UTC)
        # §4.2 *Working on its own* (TD-734): a live subagent, the one reading every page and RPC
        # reader takes and the tick's rules call at their own `now`; derived, never stored
        v["subagents_live"] = agent_common.subagents_live(s, now)
        # §4.2 *A background shell task* (TD-766): a live shell is working on its own too
        v["shells_live"] = agent_common.shells_live(s, now)
        down = s.host != self.host and not (self.links.get(s.host) or {}).get("up")
        rings = self._takes_a_ring(s)
        # a lapsed cache (TD-467); none after the cut-over, when the doorbell rings every session (§4.9e, TD-2580)
        cache = not self._first_shape_off and s.host == self.host and agent_common.cache_restarts(s, now)
        modal = s.host == self.host and agent_common.limit_is_modal(s, adapters.find(s.adapter))  # §4.3, TD-944
        held = self._held_words(s, graph)  # §6 rule 3 *A stopped team's seats are held* (TD-1564)
        v["read_when"] = {
            k: mail.read_when(s, k, now, unreachable=down, rings=rings, cache=cache, modal_limit=modal, held=held)
            for k in ("ask", "note")
        }
        # the Reply composer's line for a person's answer on a handed entry's thread (TD-218)
        v["read_when"]["refill"] = mail.read_when(
            s, "reply", now, unreachable=down, rings=rings, refills=True, modal_limit=modal, held=held
        )
        v.update(self._held_mail(s, v, graph))
        # §4.9b *A seat that cannot answer is routed around* (TD-1443): why an `asks` seat cannot answer and
        # where its questions go meanwhile — the card's *routed around* line and *Waiting on them*'s *waits:*
        v.update(self._seat_routing(s, graph, now))
        if s.host == self.host:
            if self.mode == "node":
                v["asks_waiting"] = self._asks_hints.get(s.id, 0)  # the mailbox is the home's (§4.4a)
                v["prs_waiting"] = None  # the home's to count: a node holds no inbox (§4.4a)
            v.update(self._taken_view(s, v, graph))
            v.update(self._forget_view(s, s.id))  # type: ignore[attr-defined]  # §4.4 *What the card says* (TD-3025)
            v.update(self._killed_view(s, s.id))
            return v
        v["asks_waiting"] = s.asks_waiting(home=self.host)  # a bare `to` here names this host's session
        v["prs_waiting"] = s.prs_waiting(home=self.host)
        v["id"] = f"{s.id}@{s.host}"
        v["controllers"] = self._ctl(s)  # as this home addresses them
        state = self.links.get(s.host) or {"up": False, "since": None, "why": "not connected since the home started"}
        v["host_link"] = dict(state)
        if (sup := self.supervision.get(s.host)) and sup.get("doing"):
            v["host_link"]["supervisor"] = {k: sup[k] for k in ("doing", "since", "attempts")}
        if not state["up"]:
            v["last_state"], v["state"] = v["state"], "unreachable"
            if v.get("pending"):
                # §4.4a "Permission prompts follow the same line": the hook still blocks on its node
                # and nothing answered here can reach it, so the card says so and sends the person
                # to the tool's own dialog at that host. An overlay too — the record keeps its pending.
                v["pending"] = {**v["pending"], "host_unreachable": True}
        v.update(self._taken_view(s, v, graph))
        v.update(self._forget_view(s, f"{s.id}@{s.host}"))  # type: ignore[attr-defined]  # §4.4 (TD-3025)
        v.update(self._killed_view(s, v["id"]))
        return v

    def _killed_view(self, s: Session, addr: str) -> dict[str, Any]:
        """`killed_row: <key>` while the record has a line not settled on a *sessions killed* incident whose row is
        shown (§4.2 *What the clients read*, TD-2820), read off the pass's index by the record's address and its
        `ended.at`; the home's alone, never a node's, so a node's own view carries none."""
        if self.mode == "node":
            return {}
        at = str((s.ended or {}).get("at") or "") if isinstance(s.ended, dict) else ""
        key = self._killed_rows.get((addr, at)) if at else None
        return {"killed_row": key} if key else {}

    def _taken_view(self, s: Session, v: dict[str, Any], graph: dict[str, Session] | None) -> dict[str, Any]:
        """The taken-over mark's reading (design §4.5 *A taken-over member is marked*, TD-1568), on the
        view: `taken_over` (`mail.taken_over`) and, where it holds, the hover's three parts the page joins —
        `taken_lead` (*taken over* after a flip's stamp, *held interactive from its start,* after a start's,
        *held interactive* with none), `taken_at` (`mode_at`, none with no stamp) and `taken_tail` (*by
        `<you | name>` — …* after a flip, *— …* otherwise; the name by `taken_name`'s rule, §4.9b). The
        home's alone (a node's own view has no stamp, §4.4a), and none while the view's final state reads
        `unreachable`, the host link down or the record's own: its card is drawn off and Hand back cannot
        reach it."""
        graph = self._graph() if graph is None else graph
        if (
            self.mode == "node"
            or v.get("state") == "unreachable"
            or not mail.taken_over(s, bool(v.get("agent")), records=graph)
        ):
            return {"taken_over": False}
        tail = "— its mail does not wake it; Hand back returns it"
        if not s.mode_at:
            lead = "held interactive"
        elif s.mode_via == "start":
            lead = "held interactive from its start,"
        else:
            lead = "taken over"
            by = s.mode_by
            if by:
                if by == "person":
                    who = "you"
                else:
                    rec = graph.get(by)
                    who = (rec.name if rec is not None else None) or by
                tail = f"by {who} {tail}"
        return {"taken_over": True, "taken_lead": lead, "taken_at": s.mode_at or None, "taken_tail": tail}

    def _held_mail(self, s: Session, v: dict[str, Any], graph: dict[str, Session] | None = None) -> dict[str, Any]:
        """The held row's reading (design §4.5 *A taken-over member*, §4.5a *Inbox row: held · mail
        waiting*, TD-1440), on the view: `unread_unrung`, the count of the record's undecided mail
        addressed to it (`mail.held_unread`), `oldest_unread_at`, the oldest of it, and `held_mail_at`,
        the row's clock — the later of that and `mode_at`, the oldest alone with no stamp. Computed only
        at the home (which holds the inbox and `mail_decided`, §4.4a), for a record `mail.taken_over` reads
        held (a live agent member, not `by_person`, its mail not waking it; TD-1568); none on every other
        record and with no such mail, so a push scans no other inbox."""
        none = {"unread_unrung": None, "oldest_unread_at": None, "held_mail_at": None}
        if self.mode == "node" or not mail.taken_over(
            s, bool(v.get("agent")), records=self._graph() if graph is None else graph
        ):
            return none
        got = mail.held_unread(s, self.host)
        if not got:
            return none
        oldest = min((e.at for e in got), key=_instant_key)
        start = oldest
        if s.mode_at and _instant_key(str(s.mode_at)) > _instant_key(oldest):
            start = str(s.mode_at)
        return {"unread_unrung": len(got), "oldest_unread_at": oldest, "held_mail_at": start}

    def _views(self) -> list[dict[str, Any]]:
        # one graph for the batch, not one per record: `_views` runs on nearly every RPC through
        # `_push_changes`, and `_answers_for` reading its own would make that quadratic in the
        # org's size (review of PR #318)
        graph = self._graph()
        return [
            self._view(s, graph=graph)
            for s in (*self.sessions.values(), *(r for h in self.remote.values() for r in h.values()))
        ]

    def _marked_views(self, marks: set[tuple[str, str]]) -> list[dict[str, Any]]:
        """The views of the marked records alone (design §4.4 *A push builds the records that changed*, TD-2588): a
        mark of a record gone is skipped, and one replaced builds the record that holds its id now."""
        graph = self._graph()
        out = []
        for host, sid in sorted(marks):
            s = self.sessions.get(sid) if host == self.host else self.remote.get(host, {}).get(sid)
            if s is not None:
                out.append(self._view(s, graph=graph))
        return out

    def _remember_dir(self, directory: Path) -> None:
        p = paths.recent_dirs_file()
        lines = p.read_text().splitlines() if p.is_file() else []
        lines = [str(directory)] + [ln for ln in lines if ln != str(directory)]
        p.write_text("\n".join(lines[:20]) + "\n")

    def _remember_login(self, login: str) -> None:
        """The person's create on a login is the last used for its tool on this host (§4.9e *The launch on a login*,
        TD-2068): `last_login`, one `<tool> <key>` line per tool, newest first."""
        p = paths.last_login_file()
        tool = logins.split(login)[0]
        try:
            lines = p.read_text().splitlines() if p.is_file() else []
        except UnicodeDecodeError:  # an unreadable file is nothing stored: this write replaces it
            lines = []
        p.write_text("\n".join([f"{tool} {login}", *(ln for ln in lines if ln.split(" ", 1)[0] != tool)]) + "\n")

    # -- streaming -------------------------------------------------------------------------------

    async def _push_changes(self) -> None:
        """Send each subscriber what changed since *it* was last told: the records marked since the last push, or
        every record when a whole push is due (`_mark_whole`; design §4.4 *A push builds the records that changed*,
        TD-2588). One payload per session is serialised once; the per-subscriber comparison is a string compare. Its
        loop time is counted as `push · <by>`, the tick's, a hook's or another call's (§4.4, TD-3102)."""
        await stall.timed(f"push · {stall.BY.get()}", self._push_changes_timed())

    async def _push_changes_timed(self) -> None:
        self._poke_waits()
        await self._report_home()  # a node tells its home, whether or not a browser is watching
        await self._push_intent()  # and the home tells each node what it holds of its records
        # one push at a time from the reading to the last send: a push that waited on a slow subscriber would otherwise
        # send the payload it built before a later push's newer one, over it (TD-2575). The marks are taken inside it,
        # so a call whose mark another push took replies after that push has sent it.
        async with self._push_lock:
            await self._push_records()

    def _mark_record(self, host: str, sid: str) -> None:
        """The record `sid` of `host` is built by the next push (TD-2588), from any thread."""
        with self._marks_lock:
            self._marks.add((host, sid))
            if host == self.host:  # a node's report builds it too (TD-2603)
                self._report_marks.add(sid)
            else:  # and the home's intent to its node
                self._intent_marks.setdefault(host, set()).add(sid)

    def _mark_saved(self, s: Session) -> None:
        """This host's store wrote `s`'s file: the next push builds it (TD-2588)."""
        self._mark_record(self.host, s.id)

    def _mark_whole(self) -> None:
        """The next push builds every record (TD-2588): set by the tick's end, a subscribe and a link's change, and
        from any thread by a save of the host record or of the settings file."""
        with self._marks_lock:
            self._whole_due = True

    def _mark_links_whole(self, host: str | None = None) -> None:
        """The next report builds every record of this host, and the next intent every record of `host` (each linked
        node's with none): the tick's push, and a link's first (TD-2603)."""
        with self._marks_lock:
            if host is None:
                self._report_whole = True
                self._intent_whole.update(self._intent_sent)
            else:
                self._intent_whole.add(host)

    def _take_report_marks(self) -> tuple[bool, set[str]]:
        """A node's report's marks and whole flag, taken and cleared together (TD-2603)."""
        with self._marks_lock:
            whole, marks = self._report_whole, self._report_marks
            self._report_whole, self._report_marks = False, set()
        return whole, marks

    def _take_intent_marks(self) -> tuple[set[str], dict[str, set[str]]]:
        """The home's intent's marks per node and the nodes due whole, taken and cleared together (TD-2603)."""
        with self._marks_lock:
            whole, marks = self._intent_whole, self._intent_marks
            self._intent_whole, self._intent_marks = set(), {}
        return whole, marks

    def _take_marks(self) -> tuple[bool, set[tuple[str, str]]]:
        """The marks and the whole flag, taken and cleared together (TD-2588)."""
        with self._marks_lock:
            whole, marks = self._whole_due, self._marks
            self._whole_due, self._marks = False, set()
        return whole, marks

    def _put_marks_back(self, whole: bool, marks: set[tuple[str, str]]) -> None:
        """A push cancelled or failed: what it took is the next push's (TD-2588)."""
        with self._marks_lock:
            self._whole_due = self._whole_due or whole
            self._marks |= marks

    async def _push_records(self) -> None:
        """`_push_changes`' records: each subscriber what changed since it was last told, under `_push_lock`. With
        nothing subscribed the marks are dropped, since a subscribe's push is whole."""
        gone, self._gone = self._gone, []
        whole, marks = self._take_marks()
        if not self._subscribers:
            return
        try:
            await self._push_built(whole, marks, gone)
        except BaseException:  # cancelled or failed: the gone and the marks it had taken are still to tell
            self._gone = [*gone, *self._gone]
            self._put_marks_back(whole, marks)
            raise

    async def _push_built(self, whole: bool, marks: set[tuple[str, str]], gone: list[str]) -> None:
        """`_push_records`' build and sends: every record when `whole`, else the marked ones alone."""
        if not whole and not marks and not gone:
            return  # nothing marked and nothing gone builds nothing
        views = self._views() if whole else self._marked_views(marks)
        # sort_keys: the payload is the comparison key too (the UI reads fields by name, never order)
        payloads = {v["id"]: json.dumps(v, sort_keys=True) for v in views}
        # A push is a line like a reply, and one past the limit ends every open subscription at
        # once — every tab, not just the card that grew (TD-066). One card is dropped from the
        # stream instead, and named in the log; `last` is left untouched, so the card returns to
        # the stream the moment it fits again. Logged once per card, not once a tick.
        room = link.FRAME_LIMIT - len(PUSH_OPEN) - len(b"}\n")  # the envelope `_send` puts around it
        big = {sid for sid, payload in payloads.items() if len(payload.encode()) > room}
        for sid in big - self._oversize:
            log.error("the view of %s is past the %d-byte line limit: not pushed", sid, link.FRAME_LIMIT)
        for sid in self._oversize & (payloads.keys() - big):
            log.info("the view of %s fits again: pushing", sid)
        # remembered per record built: a whole push's set is its own, so a record that has gone leaves it with its view
        self._oversize = big if whole else (self._oversize - payloads.keys() - set(gone)) | big
        payloads = {sid: payload for sid, payload in payloads.items() if sid not in big}
        for w, last in list(self._subscribers.items()):
            try:  # one subscriber's whole push has one bound: one that takes an event now and then is let go too
                async with asyncio.timeout(agent_common.PUSH_WRITE):
                    await self._push_to(w, last, payloads, gone)
            except TimeoutError:
                self._let_go(w)

    async def _push_to(self, w: Any, last: dict[str, str], payloads: dict[str, str], gone: list[str]) -> None:
        """One subscriber's part of a push: what changed since it was last told, then what went. `last` is written only
        once an event is taken, so a push cut off tells it again."""
        for sid, payload in payloads.items():
            if last.get(sid) != payload:
                await self._send(w, PUSH_OPEN.decode() + payload + "}")
                if w not in self._subscribers:
                    return  # let go: the rest would only fail
                last[sid] = payload
        for sid in gone:
            await self._send(w, json.dumps({"event": "gone", "id": sid}))

    def _let_go(self, w: Any) -> None:
        """A subscriber that takes nothing: its stream is ended, since a half-written line may follow nothing, and it
        holds every push behind it. A client that subscribes again is sent the whole snapshot (TD-2575)."""
        log.warning("a subscriber took no more events: its stream is ended")
        w.transport.abort()
        self._subscribers.pop(w, None)
        self._sub_omit.pop(w, None)

    async def _broadcast(self, msg: dict[str, Any]) -> None:
        # a `repos` event is sent each subscriber without what its subscribe omits (TD-754), the
        # line made once per distinct omit
        lines: dict[tuple[str, ...], str] = {}
        for w in list(self._subscribers):
            omit = self._sub_omit.get(w, ()) if msg.get("event") == "repos" else ()
            if omit not in lines:
                lines[omit] = json.dumps(self._omitted(msg, omit))
            await self._send(w, lines[omit])

    @staticmethod
    def _omitted(msg: dict[str, Any], omit: tuple[str, ...]) -> dict[str, Any]:
        if not omit or not isinstance(msg.get("repo"), dict):
            return msg
        return {**msg, "repo": reports.omitted(msg["repo"], omit)}

    async def _send(self, w: asyncio.StreamWriter, line: str) -> None:
        """One event to one subscriber. One that takes nothing within `SEND_WRITE` is let go (`_let_go`)."""
        try:
            async with asyncio.timeout(agent_common.SEND_WRITE):
                w.write((line + "\n").encode())
                await w.drain()
        except TimeoutError:
            self._let_go(w)
        except (ConnectionError, OSError):
            self._subscribers.pop(w, None)
            self._sub_omit.pop(w, None)

    # -- connection handling ---------------------------------------------------------------------

    async def _handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:  # noqa: C901 — TD-3723
        self._conns.add(writer)
        self._id_conn_at[writer] = time.monotonic()  # its age at an `unreadable` verdict (TD-1741)
        try:
            while line := await reader.readline():
                try:
                    req = json.loads(line)
                except ValueError:
                    writer.write(b'{"error": "bad json"}\n')
                    continue
                if "link" in req and "method" not in req:
                    # sshd's forced command, announcing the host its key is bound to (§4.4a): from
                    # here on this connection is a link, not a client.
                    await self._serve_link(req["link"], reader, writer)
                    return
                if req.get("method") in modes.BLOCKING:
                    if writer in self._subscribers:
                        writer.write(b'{"error": "a wait runs on its own connection, never a subscribed one"}\n')
                        continue
                    await self._serve_wait(req, reader, writer)
                    continue
                if req.get("method") == "term_open":
                    if writer in self._subscribers:
                        writer.write(b'{"error": "a terminal runs on its own connection, never a subscribed one"}\n')
                        continue
                    await self._serve_term(req, reader, writer)
                    return
                if req.get("method") == "subscribe":
                    self._subscribers[writer] = {}  # empty: the first push is this tab's full snapshot
                    omit = (req.get("params") or {}).get("omit")
                    self._sub_omit.pop(writer, None)  # a subscribe again says its omit again
                    if isinstance(omit, list) and omit:
                        self._sub_omit[writer] = tuple(str(x) for x in omit)
                    writer.write((json.dumps({"id": req.get("id"), "result": "subscribed"}) + "\n").encode())
                    await writer.drain()
                    for prof, u in self._usage.items():  # the top bar's figure, before the cards
                        await self._send(writer, json.dumps({"event": "usage", "profile": prof, "usage": u}))
                    for root in list(self._repos):  # the repo facts, as a change would push them, marks and all
                        ev = {"event": "repos", "root": root, "repo": self._repo_view(root)}
                        await self._send(writer, json.dumps(self._omitted(ev, self._sub_omit.get(writer, ()))))
                    self._mark_whole()  # a subscribe's first push is whole (TD-2588)
                    await self._push_changes()
                    continue
                if not await self._answer(req, writer):
                    return  # its client has gone: the `finally` frees the connection
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self._conns.discard(writer)
            self._id_conns.pop(writer, None)
            self._id_conn_at.pop(writer, None)
            self._subscribers.pop(writer, None)
            self._sub_omit.pop(writer, None)
            writer.close()

    async def _answer(self, req: dict[str, Any], writer: asyncio.StreamWriter) -> bool:
        """One call on a connection (design §4.4 *A call whose client has gone*, TD-2490): its reply, written, and
        True; False once its client has gone. While the call runs, its connection is looked at every `DISPATCH_POLL`
        seconds, by a hang-up on the socket and never by a read, so a request sent behind it stays in the buffer and
        a client that has half-closed (`shiftlead-agent rpc`, which shuts its writing side once stdin ends) is still
        answered. A client that has gone has its call let go (`_let_call_go`) and its connection freed, so a call
        that never ends holds no descriptor. A call still pending at `DISPATCH_SLOW` is logged once with what it
        awaits (`_log_pending`), and again with its age when it answers."""
        task = asyncio.ensure_future(self._dispatch(req, **_peer_args(writer), conn=writer))
        start = time.monotonic()
        peer = _peer_args(writer)["peer"]
        slow = False
        try:
            while not (await asyncio.wait({task}, timeout=agent_common.DISPATCH_POLL))[0]:
                if not slow and time.monotonic() - start >= agent_common.DISPATCH_SLOW:
                    slow = True
                    _log_pending(task, req, peer, start)
                if _peer_gone(writer):
                    self._let_call_go(task, req, peer, start, logged=slow)
                    return False
        except asyncio.CancelledError:
            task.cancel()  # the handler's own cancel (the agent stopping) takes its call with it, as before
            raise
        if slow:
            age = time.monotonic() - start
            log.info("rpc %s from %s answered after %.0fs", _said(req.get("method")), _said(req.get("caller")), age)
        writer.write(_reply_text(req, task.result()))
        await writer.drain()
        return True

    def _let_call_go(
        self, task: asyncio.Future[dict[str, Any]], req: dict[str, Any], peer: Any, start: float, *, logged: bool
    ) -> None:
        """A call whose client has gone (TD-2490): a read (`identity.READS`) is cancelled, as a `wait` is, since its
        answer has nobody to go to, and what it awaited is logged first; any other runs on to its end, so an act is
        never cut off part done, and is held in `_bg` with its reply dropped: still pending at `DISPATCH_SLOW` from
        its start it is logged with what it awaits, as an answered call is (`logged`: that line is written already),
        and its end is logged, a raise with its traceback."""
        method = str(req.get("method") or "")
        caller = _said(req.get("caller"))
        age = time.monotonic() - start
        if method in identity.READS:
            log.info(
                "rpc %s from %s: its client went after %.0fs; cancelled, awaiting: %s",
                _said(method),
                caller,
                age,
                _await_chain(task),
            )
            task.cancel()
            return
        log.warning(
            "rpc %s from %s: its client went after %.0fs; it runs on, its reply dropped", _said(method), caller, age
        )
        timer = None
        if not logged:
            due = max(0.0, start + agent_common.DISPATCH_SLOW - time.monotonic())
            timer = asyncio.get_running_loop().call_later(
                due, lambda: None if task.done() else _log_pending(task, req, peer, start)
            )

        def ended(t: asyncio.Future[dict[str, Any]]) -> None:
            self._bg.discard(t)
            if timer is not None:
                timer.cancel()
            took = time.monotonic() - start
            if t.cancelled():
                log.info("rpc %s, its client gone, cancelled after %.0fs", _said(method), took)
            elif (exc := t.exception()) is not None:
                log.error(
                    "rpc %s, its client gone, raised after %.0fs",
                    _said(method),
                    took,
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
            else:
                log.info("rpc %s, its client gone, ended after %.0fs", _said(method), took)

        self._bg.add(task)
        task.add_done_callback(ended)

    async def _serve_term(
        self, req: dict[str, Any], reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """A `term_open` and then its terminal (design §4.6 *At the home*). The connection is read while the node is
        asked, so a client that goes before the answer cancels the call and the node is told to end what it started;
        once the reply is written the connection carries the terminal's messages alone, until either side closes it."""
        conn = termhome.TermConn()
        token = termhome.TERM_CONN.set(conn)
        try:  # the task copies this context as it is made, so the RPC finds its connection
            task = asyncio.ensure_future(self._dispatch(req, **_peer_args(writer), conn=writer))
        finally:
            termhome.TERM_CONN.reset(token)
        line = asyncio.ensure_future(reader.readline())
        try:
            done, _ = await asyncio.wait({task, line}, return_when=asyncio.FIRST_COMPLETED)
            if task not in done:  # the client went, or said something before it was answered: either ends the ask
                return
            line.cancel()  # a cancelled `readline` leaves the buffer as it was
            with contextlib.suppress(asyncio.CancelledError, ConnectionError, ValueError):
                await line
            writer.write(_reply_text(req, task.result()))
            await writer.drain()
            if conn.terminal is not None:
                await self.terminals.stream(conn.terminal, reader, writer)
        finally:
            line.cancel()
            if not task.done():
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
            if conn.terminal is not None:  # opened and never streamed: the client went before its reply
                self.terminals.give_up(conn.terminal)

    async def _serve_wait(
        self, req: dict[str, Any], reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """A `wait` holds its connection (design §4.10): the RPC runs while this reads the socket
        for the close. The moment the client goes away — a Ctrl-C, a cancelled turn — the wait is
        cancelled, so no ghost wait is left to be charged a wake and hand the mail to nobody.
        Requests are serial per connection; one sent mid-wait is answered with an error."""
        task = asyncio.ensure_future(self._dispatch(req, **_peer_args(writer), conn=writer))
        try:
            while True:
                line = asyncio.ensure_future(reader.readline())
                done, _ = await asyncio.wait({task, line}, return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    # readline leaves unconsumed bytes in the buffer when cancelled, so a request
                    # already on its way is read by the connection loop after the reply
                    line.cancel()
                    with contextlib.suppress(asyncio.CancelledError, ConnectionError):
                        await line
                    writer.write(_reply_text(req, task.result()))
                    await writer.drain()
                    return
                try:
                    got = line.result()
                except (ConnectionError, asyncio.IncompleteReadError, ValueError):
                    got = b""
                if not got:
                    raise ConnectionResetError("the waiting client closed its connection")
                with contextlib.suppress(ValueError, AttributeError):
                    rid = json.loads(got).get("id")
                    writer.write(
                        (json.dumps({"id": rid, "error": "this connection is blocked in wait"}) + "\n").encode()
                    )
                    await writer.drain()
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def _counts_answer(self, req: dict[str, Any], resp: dict[str, Any], said: dict[str, Any]) -> None:
        """A call's answer carries the readings' counts when its write moved one (§4.4 *It is never behind a press*,
        TD-3217) — done, refused or failed: a press's mark laid and cleared moves its repo's count too — and a read,
        which moves none, carries none, so a page's read never names counts to wait for. A call of the person's that
        moved the person inbox derives the Queue in its own call before it answers, as a press's mark does
        (`_applying_push`), so the counts it answers with are the Queue's as well and a re-read waits on no tick."""
        now = self._counts()
        if now == said:
            return
        queue = self._queue_counts
        # a page's press that ended in its wait may have derived it already (`_op_settle`, TD-3255)
        if (
            mail.is_person(req.get("caller"))
            and now.get("rev") != said.get("rev")
            and queue is not None
            and queue.get("rev") != now.get("rev")
        ):
            await self._queue_pass(datetime.now(UTC))
            now = self._counts()
        resp["counts"] = now

    async def _dispatch(
        self,
        req: dict[str, Any],
        *,
        link_host: str | None = None,
        peer: int | None = None,
        peer_uid: int | None = None,
        conn: Any = None,
    ) -> dict[str, Any]:
        """One call, answered, its loop time counted as the section `call · <method>`, `call · other` for a method
        there is none of, so a caller's words never name a section (§4.4, TD-4436). A call that blocks by design
        (`modes.BLOCKING`) is in none: a section is counted when it ends, hours after such a call's steps ran."""
        answer = self._dispatch_call(req, link_host=link_host, peer=peer, peer_uid=peer_uid, conn=conn)
        name = str(req.get("method") or "")
        if name in modes.BLOCKING:
            return await answer
        known = name if hasattr(self, f"rpc_{name}") else "other"
        return await stall.timed(f"call · {known}", answer)

    async def _dispatch_call(  # noqa: C901 — TD-3723
        self,
        req: dict[str, Any],
        *,
        link_host: str | None,
        peer: int | None,
        peer_uid: int | None,
        conn: Any,
    ) -> dict[str, Any]:
        """`_dispatch`'s work. `link_host`: the request came over that node's link (step 5), so its caller is that
        host's session — `id@host` here — and never this socket's. `peer`: the pid at the other end
        of this host's own socket, from its credentials — what design §4.8a judges the envelope's
        `caller` against; None for a link (identified by its key, never classified) and for a call
        made in-process; negative where the socket's credential could not be read. `peer_uid`: that
        credential's uid, which the classification compares with the agent's own. `conn`: the
        connection, which is what is classified — once, for its life."""
        if peer is not None and link_host is None and self.identity_mode != "off":
            try:
                refused = await self._identify(req, peer, conn, peer_uid=peer_uid)
            except Exception:  # noqa: BLE001 — a bug in the check must never take the socket down with it
                # `observe` promises that nothing a caller sees changes, so the request is served as
                # before. Under `enforce` a check that can be made to fail would be a way round it, so
                # everything but a read is refused — and a person recovers with `identity: observe`
                # in hosts.yml, which needs no RPC.
                log.exception("identity check failed on %s (%s)", req.get("method"), self.identity_mode)
                refused = None
                if self.identity_mode == "enforce" and str(req.get("method") or "") not in identity.READS:
                    refused = {"id": req.get("id"), "error": identity.CHECK_FAILED}
            if refused is not None:
                return refused
        if peer is not None and link_host is None and not self.carries_person:
            try:
                refused = await self._no_person_socket(req, peer, conn, peer_uid)
            except Exception:  # noqa: BLE001 — as above: a bug in the check must never take the socket down
                # §4.4a: no person is here, so a check that fails refuses what it could not place, reads aside
                log.exception("no-person check failed on %s", req.get("method"))
                refused = None
                if req.get("caller") is None and str(req.get("method") or "") not in identity.READS:
                    refused = {"id": req.get("id"), "error": identity.CHECK_FAILED}
            if refused is not None:
                return refused
        said: dict[str, Any] | None = None
        if self.mode == "home" and str(req.get("method") or "") not in identity.READS:
            with contextlib.suppress(Exception):
                said = self._counts()  # the readings' counts before the call (TD-3217)
        resp = await self._dispatch_inner(req, link_host=link_host)
        via_home = resp.pop("_via_home", False)
        if said is not None:
            with contextlib.suppress(Exception):
                await self._counts_answer(req, resp, said)
        caller = req.get("caller")
        if not mail.is_person(caller) and self.mode == "node" and not via_home and "mail" not in resp:
            # A read this node served alone (§4.4a, step 4b.2): the inbox is at the home, and the
            # count it last pushed is what the line says — a hint, as fresh as the link.
            unread, spent, owed = self._mail_hints.get(naming.split_address(str(caller))[0], (0, False, []))
            if unread or owed:
                resp["mail"] = {"unread": unread, "wake_budget_spent": spent}
                if owed:
                    resp["mail"]["owed"] = owed
        if not mail.is_person(caller) and self.mode == "home":
            # The line on every `ao` reply (design §4.10): the response to a session with unread
            # mail says so — result or refusal alike — read after the method ran, so an `ao inbox`
            # that just read everything carries no line. It types nothing and starts nothing.
            s = self._graph().get(self._caller_address(caller, link_host))
            owed = s.owed() if s is not None else []
            # and the context bound's clause (§6 rule 5, TD-190): a member working past its bound is
            # not interrupted, so every reply it reads says so
            over = context_over_text({"context": s.context, "context_bound": s.context_bound}) if s else ""
            # and rule 7's clause (TD-217 slice 4): a member whose brief changed is not interrupted either
            declared = s is not None and (s.restart_wanted or s.out_of_work or s.seat is not None)
            changed = ""
            if s is not None and not declared:
                changed = BRIEF_CLAUSE if s.brief_changed else FLOW_CLAUSE if s.relaunch else ""
            # and rule 10's clause (TD-258): an open PR of its own fails the cadence check
            failing = cadence_mod.clause(s.checks) if s is not None and s.supervised and s.seat is None else ""
            # and rule 11's (TD-258): a held PR of its own merged without its read — said once, on
            # this reply, to a member the tick has not typed it to; it rides the same field
            if s is not None and s.supervised and (crossed := held_mod.untold(s.held_missed)):
                reader = str((s.review or {}).get("reader") or "")
                failing = "; ".join(x for x in (failing, held_mod.clause(crossed, reader)) if x)
                for c in crossed:
                    c["told"] = now_iso()
                self._save(s)
            if s is not None and ((n := s.unread()) or owed or over or changed or failing):
                # The same line carries the debt (design §4.10 *Outcomes*): *briefs are skimmed, a
                # refusal is not*, and this is the cheapest thing that is neither.
                resp["mail"] = {"unread": n, "wake_budget_spent": s.wake_budget_spent()}
                if owed:
                    resp["mail"]["owed"] = owed
                if over:
                    resp["mail"]["context"] = over
                if changed:
                    resp["mail"]["brief"] = changed
                if failing:
                    resp["mail"]["cadence"] = failing
        return resp

    async def _create_on_node_for_part(self, params: dict[str, Any], caller: Any, target: str) -> Any:
        """A create on a node that names an intake part (design §4.9f *A mark becomes a path again*): the part and its
        draft are the home's, so neither is in the create the node runs. Once it has landed the home claims the draft
        by the session's id with its host, and marks the part; a refused create leaves both as they were."""
        part = str(params.pop("intake_part"))
        draft = str(params.pop("draft", "") or "")
        agent_common.person_only(caller, "start on an entry", "§4.9f *The intake*", self._graph())
        await self._intake_startable(part, bool(params.get("start_at") or params.get("held")))
        folder = await asyncio.to_thread(agent_common.draft_folder, draft, "create") if draft else None
        got = await self._route_act("create", params, caller, target)
        sid = naming.qualify(naming.split_address(str(got["id"]))[0] + f"@{target}", local=self.host)
        if folder is not None:
            try:
                await asyncio.to_thread(agent_common.claim_draft, folder, sid, datetime.now(UTC))
            except (OSError, RpcError) as e:  # the session exists: its create stands, the draft unclaimed
                log.warning("create %s: could not claim %s: %s", sid, folder.name, e)
        await self._intake_started(part, sid)
        return got

    def _caller_address(self, caller: Any, link_host: str | None) -> str:
        """A request's identity comes from the channel it arrived on, never from a field it
        carries (design §4.4a): this socket is this host's, so any `@host` a client wrote is
        dropped and the caller is this host's bare id; a node's link is that node's, so the
        caller is `id@node` here."""
        bare = naming.split_address(str(caller))[0]
        return naming.qualify(f"{bare}@{link_host}", local=self.host) if link_host else bare

    async def _dispatch_inner(self, req: dict[str, Any], *, link_host: str | None = None) -> dict[str, Any]:  # noqa: C901 — TD-3723
        rid = req.get("id")
        name = req.get("method")
        method = getattr(self, f"rpc_{name}", None)
        if method is None:
            return {"id": rid, "error": f"unknown method {name!r}"}
        if not isinstance(req.get("params") or {}, dict):
            # raw JSON from any local process: `"params": 5` used to raise outside the handler's
            # `try` and drop the connection without a reply (red-team of PR #248)
            return {"id": rid, "error": "params must be an object"}
        params = dict(req.get("params") or {})
        press: agent_ops.Press | None = None
        pressed: dict[str, Any] = {}  # the press's own params, which a node hands the home with the call
        if name in agent_ops.PRESS_RPCS:  # the call's own, never the method's (§4.4 *A press is an operation*)
            try:
                who = req.get("caller")
                who = who if mail.is_person(who) else self._caller_address(who, link_host)
                pressed = {k: params[k] for k in ("op", "wait", "was", "witness") if k in params}
                press = agent_ops.Press.take(params, str(name), who)
            except RpcError as e:
                return {"id": rid, "error": str(e)}
        if ignored := _drop_unknown(method, params):
            # logged with the method, because the reply cannot tell a client newer than this agent
            # from a caller bug of the same age, and the second is worth finding in a log
            log.warning("rpc %s: ignored unknown params %s", name, ", ".join(ignored))
        caller = req.get("caller")
        if not mail.is_person(caller):
            caller = self._caller_address(caller, link_host)
        try:
            if self.mode == "node":
                # A node (design §4.4a, the call-by-call table): decided before the gate, because
                # the gate's graph is at the home. What the table refuses — the mailbox, reports,
                # home-owned edits, a session's acts on others — is forwarded to the home while
                # the link is up (step 5) and refused as unreachable while it is down; never
                # served from the replica. A `wait` goes to the home too: that is where the mail
                # and the other hosts' members are.
                refusal = modes.offline_refusal(
                    str(name), caller, params, host=self.host, home=self.home, records=self._graph()
                )
                if refusal or name == "wait":
                    if not self.home_reachable():
                        raise RpcError(
                            refusal
                            or f"a wait sees the org at the home: {self.home} (home) is unreachable from {self.host}"
                        )
                    return {
                        **await self._forward(rid, str(name), {**params, **pressed}, caller),
                        "_via_home": True,
                    }
                if name == "ops" and params.get("ids"):
                    return await self._node_ops(rid, params, caller)
            self._gate(caller, str(name), params)
            if name == "create" and params.pop("team_start", False) is True and params.get("unattended"):
                self._mark_team_start(str(params.get("team") or ""))  # §4.9a, TD-468: the home's, wherever it lands
            if (target := self._act_host(str(name), params)) is not None:
                if name == "create" and params.get("intake_part"):
                    return {"id": rid, "result": await self._create_on_node_for_part(params, caller, target)}
                # Another host's record (design §4.4a, step 4a): gated above over the one graph,
                # executed by that host's node, its verdict returned — or refused as unreachable.
                if name in NODE_READS:
                    return {"id": rid, "result": await self._route_read(str(name), params, target)}
                route = self._route_login_act if name in LOGIN_ACTS else self._route_act
                return {"id": rid, "result": await route(str(name), params, caller, target)}
            if "caller" in inspect.signature(method).parameters:
                # The methods that need to know who called (`create` seeds the new record's
                # controllers with its creator; `send` and `keys` record who typed; `msg` and
                # `inbox` are the caller's own) get the envelope's caller, set unconditionally and
                # after the gate: a client that put its own `caller` in `params` does not get to
                # choose who it is.
                params["caller"] = caller
            if press is not None:  # run as an operation's task: answered *running* past the page's wait (TD-3193)
                resp: dict[str, Any] = {"id": rid, "result": await self._press_call(press, method, params)}
            else:
                resp = {"id": rid, "result": await method(**params)}
        except RpcError as e:
            resp = {"id": rid, "error": str(e), **({"error_data": e.data} if e.data else {})}
        except TypeError as e:
            resp = {"id": rid, "error": f"bad params: {e}"}
        except Exception as e:  # noqa: BLE001
            log.exception("rpc %s failed", req.get("method"))
            resp = {"id": rid, "error": f"{type(e).__name__}: {e}"}
        if ignored:
            resp["ignored"] = ignored
        return resp
