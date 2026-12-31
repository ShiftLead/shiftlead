"""Waking and the doorbell (TD-108 step 1): design §4.8 *Waking a manager* and §4.10 *The host agent decides
each wake* and *How a Claude Code session is told it has mail*, as a mixin `HostAgent` inherits — `rpc_wait`
to `_refill`, and nothing else since TD-317 slice 2 moved its passengers out: the hook's entry to
`agent_hook.py`, settings and usage to `agent_settings.py`, the Inbox rows' Dismiss to `agent_inbox.py`,
the Restart and the small reads to `agent.py`. Moved as written; the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from sessionorc import (
    adapters,
    agent_common,
    mail,
    naming,
    waits,
)
from sessionorc.agent_common import (
    COMPOSER_LINES,
    DOORBELL_TRIES,
    FIRST_PROMPT_TRIES,
    LeadTyped,
    RpcError,
    _parse,
    _Wait,
    log,
)
from sessionorc.models import (
    SYSTEM,
    MailEntry,
    SendEntry,
    Session,
    now_iso,
    winding,
)


class WakeMixin:
    # -- waking (design §4.8 "Waking a manager", §4.10 "The host agent decides each wake") ----------

    async def rpc_wait(
        self, timeout: float = 600.0, scope: str = "controlled", only_host: str | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """`ao wait [--timeout N] [--scope controlled|all]` (TD-049, moved here by TD-052 step 3):
        block until something in the caller's scope changes, new mail wakes it, or the timeout
        passes — and **that timeout is the fallback poll**.

        A read, never gated (§9 invariant 11). The snapshot is this agent's own records, complete
        by construction, compared against the per-caller cursor under `waits/` exactly as the CLI
        did: an unreadable cursor wakes on everything in scope, a first wait records and wakes on
        nothing. Mail's half of the cursor is the caller's `mail_decided` watermark, on its record:
        while it is blocked here the caller is *reachable*, so every pass — each change, and each
        tick — takes the wake decision (`_decide_wake`), which may return the wait for mail. A
        member's change returns at once, carrying any undecided mail with it for free.

        Returns `{"changed": [records], "mail": [headers], "wake": decision | None}`. The mail is
        headers only — id, from, kind, about, at, the sender's role — because `read_at` means
        *`ao inbox` printed it* and nothing else (§4.10 lifecycle)."""
        if scope not in waits.SCOPES:
            raise RpcError(f"unknown scope {scope!r}; scopes are: {', '.join(waits.SCOPES)}")
        who = None if mail.is_person(caller) else self._addr(caller)
        before = waits.read_cursor(who)
        cursor: dict[str, str] | None = None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(float(timeout), 0.0)
        me = _Wait(who)
        self._waits.add(me)
        try:
            while True:
                me.poke.clear()
                views = self._views()
                if only_host:  # a person over a link watches that node's records only (§4.4a)
                    views = [v for v in views if v.get("host") == only_host]
                changed, cursor = waits.wake_changes(before, waits.wait_scope(views, who, scope))
                s = self._graph().get(who) if who is not None else None  # a node's session waits here too (step 5)
                wake = self._decide_wake(s, member_change=bool(changed)) if s is not None else None
                if changed or (wake is not None and wake["cause"] == "mail"):
                    covered = wake["entries"] if wake is not None else []
                    return {
                        "changed": changed,
                        "mail": [self._header(s, e) for e in covered] if s is not None else [],
                        "wake": {k: v for k, v in wake.items() if k != "entries"} if wake is not None else None,
                    }
                left = deadline - loop.time()
                if left <= 0:
                    return {"changed": [], "mail": [], "wake": None}
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(me.poke.wait(), left)
        finally:
            # Discarded before anything else can run: a cancelled wait (its connection closed) is
            # gone by the time the next tick decides. The cursor is written on every way out —
            # it holds only what this wait compared and found unchanged, or what it returned.
            self._waits.discard(me)
            if cursor is not None:
                waits.write_cursor(who, cursor)

    def _header(self, s: Session, e: MailEntry) -> dict[str, Any]:
        return {
            "id": e.id,
            "from": e.from_,
            "from_role": mail.from_role(
                self._graph(), self._address(s), e.from_, controllers=self._ctl, direct=self._direct_mark(e)
            ),
            "kind": e.kind,
            "about": e.about,
            "at": e.at,
            **({"for": e.direct_for} if e.direct_for else {}),
        }

    def _poke_waits(self) -> None:
        for w in self._waits:
            w.poke.set()

    def blocked_in_wait(self, sid: str) -> bool:
        """Reachable in step 3's sense: some connection holds a `wait` for this session now."""
        return any(w.caller == sid for w in self._waits)

    def _takes_a_ring(self, s: Session) -> bool:
        """Whether the doorbell's line can go into `s`'s composer. A node's record is read by the node's word (§4.3 *An
        adapter this host does not have*, TD-3443): not where it says the adapter is missing there, and where it has
        one this home has not, the node's own `_ring_here` reads the composer."""
        adapter = adapters.find(s.adapter)
        if s.host != self.host:
            if s.adapter_missing:
                return False
            if adapter is None:
                return True
        return getattr(adapter, "composer", None) is not None

    def _bell_blocked(self, s: Session, now: datetime) -> str | None:  # noqa: C901 — TD-3723
        """Why the doorbell may not ring for `s` now, or None when it may. The order is the
        design's: a session that cannot be rung at all, then a pending stop, then — in `_ring`, the
        wake decision — the budget and new mail."""
        if naming.is_tools(s.id):
            return "a tools shell"  # the person's own pane: no doorbell, no read of it (§4.2b, TD-1972)
        if s.state != "idle" or not s.told:
            return "not hook-confirmed idle"  # never a scraped idle or `stalled?` (a takeover)
        if self._first_prompt_due(s):
            return "its brief is not typed yet"  # the first prompt is the brief, never the doorbell's line
        if not adapters.has_agent(s.adapter):
            return "no agent"  # a shell's line would run as a command (§4.3 *A record with no agent*)
        if not mail.mail_wakes(s):
            return "a person's session"  # invariant 5: the chip and the line, nothing typed
        if s.doorbell_held:
            return "holding its mail unread"  # rung and answered with nothing read, DOORBELL_HELD times (TD-347)
        if not self._takes_a_ring(s):
            return "no composer"  # without a submit confirmation a ring could land on a half-typed line
        if winding(s) or (s.run_until and now >= _parse(s.run_until)):
            return "a wrap-up under way"  # mail never pushes a session past its stop
        if s.gated:
            return "paused by the usage gate"  # mail never wakes a session the gate paused (§6)
        if self.blocked_in_wait(self._address(s)):  # a node's record: the forwarded wait's `id@node` caller
            return "blocked in wait"  # reachable already: the wait takes the decision
        return None

    def _ring_doorbells(self) -> None:
        """Each tick: start a ring for every session the doorbell may ring. A ring is its own task,
        since a submit takes seconds and the tick must not wait on it; one per session at a time.
        One ring per idle stretch; a failed one is tried once more in the same stretch, then recorded,
        and tried again one try at a time every `DOORBELL_RETRY` after the home's own last try while the
        stretch lasts (§4.10 *What survives a restart and a dropped link*, TD-2592) — a restart, which
        forgets that time, tries at once.

        A node's record is rung by the same decision through its node (§4.4a *The doorbell rings a node's
        session through its node*, TD-1079): every record in the graph whose link is up, each keyed by its
        address, a node's stretch read from `since`, since `rev` never moves on the home's copy."""
        if self.mode == "node":
            return  # the mailbox is the home's, and the home rings this node's records through it (TD-1079)
        now = datetime.now(UTC)
        for s in list(self._graph().values()):
            here = s.host == self.host
            if not here and s.host not in self._link_muxes:
                continue  # its link is down: `unreachable`, and rung once the link is back
            addr = self._address(s)
            if addr in self._ringing or (here and s.id in self._unread):
                continue
            stretch = s.rev if here else s.since
            bell = self._bells.get(addr)
            if bell is not None and bell["rev"] != stretch:
                del self._bells[addr]  # its state changed: a new stretch
                bell = None
            if not s.unread() or self._bell_blocked(s, now):
                continue
            if bell is not None and (bell["rung"] or not self._bell_due(bell)):
                continue
            ring = self._ring(s.id, retry=bell is not None) if here else self._ring_node(s, retry=bell is not None)
            self._ringing[addr] = asyncio.create_task(ring)

    @staticmethod
    def _bell_due(bell: dict[str, Any]) -> bool:
        """A bell of this stretch that has not rung may be tried now: its second try, or — both tries failed —
        once `DOORBELL_RETRY` has passed since the home's own last try (§4.10, TD-2592)."""
        if bell["failures"] < DOORBELL_TRIES:
            return True
        return time.monotonic() - bell["tried"] >= agent_common.DOORBELL_RETRY

    def _bell_for(self, addr: str, stretch: Any) -> dict[str, Any]:
        """This stretch's bell, kept from a try that was made (typed or failed), its try's time stamped."""
        bell = self._bells.get(addr)
        if bell is None or bell["rev"] != stretch:
            bell = self._bells[addr] = {"rev": stretch, "rung": False, "failures": 0, "tried": 0.0}
        bell["tried"] = time.monotonic()
        return bell

    async def _ring(self, sid: str, *, retry: bool) -> None:
        try:
            await self._ring_once(sid, retry=retry)
        except Exception:  # noqa: BLE001 — a detached task: a ring that breaks is a log line
            log.exception("doorbell for %s failed", sid)
        finally:
            self._ringing.pop(sid, None)

    async def _ring_once(self, sid: str, *, retry: bool) -> None:
        """One ring: the composer must read empty — a person's half-typed words would otherwise be
        submitted with the line appended — then the weigh (the hold, the budget, mail no wake has
        covered or a ring again, §4.10 *A ring counts once it is typed*, TD-2592), then the fixed line
        through `_type`, and only then the commit. Every try weighs again, a retry too, since a failed
        try charged nothing; a retry rings only into an empty composer, since a stuck earlier try may
        have left the line there. All of it holds the pane's typing lock, and a pane a `send` is typing
        into is left to the next tick: read before that send's paste shows, the composer is empty, and a
        ring decided then would paste into the middle of it (TD-094)."""
        s = self.sessions.get(sid)
        if s is None:
            return
        typing = self._typing[sid]
        if typing.locked():
            return  # a `send` is typing into the pane: the next tick looks again
        async with typing:
            await self._ring_typing(s, retry=retry)

    async def _ring_typing(self, s: Session, *, retry: bool) -> None:
        sid = s.id
        adapter = adapters.get(s.adapter)
        rev = s.rev
        tail = await asyncio.to_thread(self.tmux.capture_tail, sid, COMPOSER_LINES, raw=True)
        s = self.sessions.get(sid)
        if s is None or s.rev != rev or self._bell_blocked(s, datetime.now(UTC)):
            return  # it moved while the screen was read: the next tick looks again
        composer = adapter.composer(tail)
        if composer is None or (composer and not retry):
            return  # a dialog, or someone's words: wait for the next tick
        if composer:  # a retry: an earlier try's own line is still there, and nothing more is typed
            self._bell_failed(s, self._bell_for(sid, rev), "prompt-stuck: the line is still in the composer")
            return
        weighed = self._weigh_ring(s)
        if weighed is None:
            return  # nothing new and no ring again, the budget spent, or held: the mail waits, no bell kept
        bell = self._bell_for(sid, rev)
        # a lapsed cache (§4.10, TD-467): the restart is the ring — its wake committed at the restart, before the
        # replay, counted in the run like any ring, and nothing typed. The replay's create scrubs this bell and the
        # new record is a new stretch, its wakes and watermark carried; the mark holds only if the replay failed
        if await self._cache_restart(s, datetime.now(UTC), before_replay=lambda: self._commit_ring(s, weighed)):
            bell["rung"] = True
            await self._push_changes()
            return
        try:
            await self._type(sid, adapter, mail.unread_line(s.unread()))  # the lock is held already
        except Exception as e:  # noqa: BLE001 — `prompt-stuck`, or tmux refusing the paste: both a failed ring
            if self.sessions.get(sid) is s:
                self._bell_failed(s, bell, str(e) or type(e).__name__)
            return
        bell["rung"] = True
        if self.sessions.get(sid) is not s:
            return  # forgotten, or its name taken by a new record, while it typed
        self._commit_ring(s, weighed)  # typed: the wake, its charge and the watermark (§4.10, TD-2592)
        if s.doorbell_failed:
            s.doorbell_failed = None
            self._save(s)
        await self._push_changes()

    # -- a node's record, rung through its node (design §4.4a, §4.10 *The doorbell*, TD-1079) -----------

    async def _ring_node(self, s: Session, *, retry: bool) -> None:
        addr = self._address(s)
        try:
            await self._ring_node_once(s, addr, retry=retry)
        except Exception:  # noqa: BLE001 — a detached task: a ring that breaks is a log line
            log.exception("doorbell for %s failed", addr)
        finally:
            self._ringing.pop(addr, None)

    async def _ring_node_once(self, s: Session, addr: str, *, retry: bool) -> None:
        """One ring of a node's record, weighed here and typed there, in the home's two halves (§4.10 *A ring
        counts once it is typed*, TD-2592): the weigh just before the `ring` act — its time the act's dispatch —
        writing nothing but a hold; the commit on `typed` alone. `busy` keeps no bell and is looked at again next
        tick; `typed` and `failed` keep the bell for the stretch, a failure retried once (the node writes
        `doorbell_failed` when the retry fails) and then every `DOORBELL_RETRY`; no verdict is nothing at all."""
        weighed = self._weigh_ring(s)
        if weighed is None:
            return  # nothing new and no ring again, the budget spent, or held
        since = s.since
        act = {"id": s.id, "retry": retry, "since": since, "line": mail.unread_line(s.unread())}
        verdict = await self._route_ring(s.host, act)
        if verdict is None or verdict == "busy" or self._graph().get(addr) is not s:
            return  # no verdict, or the next tick looks again: nothing charged, nothing kept
        bell = self._bell_for(addr, since)
        if verdict == "failed":
            bell["failures"] += 1
            log.warning("doorbell for %s did not submit (%d of %d)", addr, bell["failures"], DOORBELL_TRIES)
            return
        self._commit_ring(s, weighed)
        bell["rung"] = True
        await self._push_changes()

    async def _ring_here(self, p: dict[str, Any]) -> dict[str, Any]:
        """The home's `ring` act, on the node that holds the pane (§4.4a, TD-1079): `{id, retry, since, line}`
        (a `token` from an older home is ignored). `busy` when the state moved since the home's copy (`since`),
        its reading failed here, a send is typing, a dialog is up or the composer holds words; on a retry those words
        are an earlier try's line, which is `failed` (*prompt-stuck*). The line is the home's, typed verbatim — only
        ever the unread line. The node records nothing of the ring but `doorbell_failed`: the home judges it from its
        own record (§4.10, TD-2592)."""
        line = str(p.get("line") or "")
        if line != mail.unread_line(int("".join(c for c in line if c.isdigit()) or 0)):
            raise RpcError("a ring types the unread line and nothing else")
        sid = str(p.get("id") or "")
        s = self.sessions.get(sid)
        if s is None:
            return {"result": "busy", "record": None}
        typing = self._typing[sid]
        # nor into one whose reading failed here: its state is an older one (§4.4, TD-3443)
        if s.since != p.get("since") or typing.locked() or sid in self._unread:
            return {"result": "busy", "record": s.to_dict()}
        async with typing:
            verdict = await self._ring_here_typing(s, p, line)
        s = self.sessions.get(sid)
        return {"result": verdict, "record": s.to_dict() if s is not None else None}

    async def _ring_here_typing(self, s: Session, p: dict[str, Any], line: str) -> str:
        sid, since, retry = s.id, s.since, bool(p.get("retry"))
        adapter = adapters.find(s.adapter)
        reader = getattr(adapter, "composer", None)
        if reader is None:
            return self._ring_here_failed(s, "no composer", retry=retry)
        tail = await asyncio.to_thread(self.tmux.capture_tail, sid, COMPOSER_LINES, raw=True)
        if self.sessions.get(sid) is not s or s.since != since:
            return "busy"  # it moved while the screen was read
        composer = reader(tail)
        if composer is None or (composer and not retry):
            return "busy"  # a dialog, or someone's words
        if composer:  # an earlier try's own line is still there: nothing more is typed
            return self._ring_here_failed(s, "prompt-stuck: the line is still in the composer", retry=retry)
        try:
            await self._type(sid, adapter, line)  # the lock is held already
        except Exception as e:  # noqa: BLE001 — `prompt-stuck`, or tmux refusing the paste: both a failed ring
            if self.sessions.get(sid) is not s:
                return "failed"
            return self._ring_here_failed(s, str(e) or type(e).__name__, retry=retry)
        if s.doorbell_failed:
            s.doorbell_failed = None
            self._save(s)
            await self._push_changes()
        return "typed"

    def _ring_here_failed(self, s: Session, error: str, *, retry: bool) -> str:
        log.warning("doorbell for %s did not submit (%s): %s", s.id, "a retry" if retry else "the first try", error)
        if retry:
            s.doorbell_failed = {"at": now_iso(), "error": error}
            self._save(s)
        return "failed"

    # -- the brief typed at the composer (design §4.1 *No prose in the argv*, TD-339) ------------------

    @staticmethod
    def _first_prompt_due(s: Session) -> bool:
        """The record holds a brief that is neither sent nor given up on."""
        return bool(s.first_prompt) and not s.first_prompt_sent_at and not s.first_prompt_error

    @classmethod
    def _brief_holds(cls, s: Session) -> bool:
        """No line but the brief is typed into this pane yet (§4.3 *No send until it is in*, TD-1637): its
        brief is due and its adapter's start hooks ride it (`adapters.core_runs_start_hooks`), so another
        line's `prompt` event would take the brief's place."""
        return cls._first_prompt_due(s) and adapters.core_runs_start_hooks(s.adapter)

    @staticmethod
    def _brief_not_in(s: Session) -> str:
        """The refusal's words while `_brief_holds` (§4.3 *No send until it is in*)."""
        return f"{s.name}'s brief is not in yet; send again once it is (design §4.3)."

    def _first_prompt_road(self, s: Session, now: datetime) -> str | None:
        """How the brief may be sent now: `hook` at a hook-reported `idle` — the composer the launch
        landed at — or, once, `scraped` (§4.1 *A brief whose first hook is lost*, TD-348, and *A launch
        whose hook never comes is recovered*, TD-720): no hook ever on the record (`hook_seen_at`, and
        none this run), `FIRST_PROMPT_HOOK_WAIT` passed since `created`, no try made yet, and a state
        that is not `needs-you`, `exited` or `closed` — a Claude Code pane at its empty composer reads
        `working` or `stalled?`, never `idle`, when no hook reaches it; `_first_prompt_typing` then
        sends only on a composer that reads empty. An adapter with no composer reader still needs a
        scraped `idle`. None otherwise."""
        if s.superseded_by or adapters.find(s.adapter) is None:
            return None  # nothing here can read whether it went in (§4.3 *An adapter this host does not have*)
        if s.id in self._last_hook:
            return "hook" if s.state == "idle" and s.told else None
        if s.hook_seen_at or s.first_prompt_tries or s.state in ("needs-you", "exited", "closed"):
            return None
        if s.state != "idle":
            try:
                reader = getattr(adapters.get(s.adapter), "composer", None)
            except KeyError:
                reader = None
            if reader is None:
                return None
        age = (now - _parse(s.created)).total_seconds()
        return "scraped" if age >= agent_common.FIRST_PROMPT_HOOK_WAIT else None

    def _send_first_prompts(self) -> None:
        """Each tick, on the host that holds the pane: start one send of the brief for every record
        whose first prompt is due and that may be sent now (`_first_prompt_road`). One task per
        session, as a ring is: a submit takes seconds and the tick never waits. A record no hook has
        reached by `FIRST_PROMPT_BOUND` after its launch, the brief unsent, is marked *no hook since
        launch* (§4.1, TD-348) — a hook arriving later clears nothing by itself. *No hook* is read from
        `hook_seen_at`, which a restart keeps, never from `_last_hook`, which a restart seeds (TD-720)."""
        now = datetime.now(UTC)
        for s in list(self.sessions.values()):
            if s.id in self._prompting or s.id in self._unread or not self._first_prompt_due(s):
                continue
            if (
                not s.hook_seen_at
                and not s.superseded_by
                and (now - _parse(s.created)).total_seconds() >= agent_common.FIRST_PROMPT_BOUND
            ):
                s.first_prompt_error = agent_common.FIRST_PROMPT_NO_HOOK
                log.warning("the brief of %s was not sent: no hook since its launch", s.id)
                self._save(s)
                continue
            if self._first_prompt_road(s, now) is None:
                continue
            self._prompting[s.id] = asyncio.create_task(self._first_prompt(s.id))

    async def _first_prompt(self, sid: str) -> None:
        try:
            typing = self._typing[sid]
            if typing.locked():
                return  # someone is typing into the pane: the next tick looks again
            async with typing:
                await self._first_prompt_typing(sid)
        except Exception:  # noqa: BLE001 — a detached task: a send that breaks is a log line
            log.exception("the first prompt of %s failed", sid)
        finally:
            self._prompting.pop(sid, None)

    async def _first_prompt_typing(self, sid: str) -> None:  # noqa: C901 — TD-3723
        """One try, under the pane's typing lock. The composer must read empty — a dialog (None) or
        someone's words wait for the next tick, uncounted — unless an earlier try left the brief
        there, when only Enter is pressed again (the text is never typed twice, §4.2). A try the
        composer does not take is counted; the `FIRST_PROMPT_TRIES`th writes `first_prompt_error`."""
        s = self.sessions.get(sid)
        if s is None or not self._first_prompt_due(s):
            return
        road = self._first_prompt_road(s, datetime.now(UTC))
        if road is None:
            return
        adapter = adapters.get(s.adapter)
        reader = getattr(adapter, "composer", None)
        rev = s.rev
        left = None
        if reader is not None:
            tail = await asyncio.to_thread(self.tmux.capture_tail, sid, COMPOSER_LINES, raw=True)
            if not tail:
                return  # a failed capture is no evidence of an empty composer: never a second paste on it
            left = reader(tail)
            if self.sessions.get(sid) is not s or s.rev != rev or not self._first_prompt_due(s):
                return  # it moved while the screen was read: the next tick looks again
            if left is None or (left and not s.first_prompt_tries):
                return  # a dialog, or someone's words: wait for the next tick
        elif road == "scraped":
            return  # a scraped idle is trusted only with a composer that reads empty (§4.1, TD-348)
        try:
            # a moved brief's line types alone, its remainder pasted (TD-1669); any other, the brief after BRIEF_LINE
            lead, rest = mail.first_prompt_lead(s.first_prompt)
            if left and sid in self._lead_typed:
                # the brief's line went in and the paste was refused: the brief goes after it, never an
                # Enter on the line alone, which would submit no brief and mark it sent. Known from the
                # failed step, not read back: the tool paints a long line over two rows (review of PR #1158)
                await self._type(sid, adapter, rest, lead_in=True)
            elif left:
                await self._enter_again(sid, reader)  # the last try's brief is still in the composer
            else:
                # the brief's line, then the brief as the paste: one prompt (§4.1, TD-347); the lock is held already
                await self._type(sid, adapter, rest, lead=lead)
        except Exception as e:  # noqa: BLE001 — `prompt-stuck`, or tmux refusing the paste
            if self.sessions.get(sid) is not s:
                return  # forgotten, or its name taken by a new record, while it typed
            if isinstance(e, LeadTyped):
                self._lead_typed.add(sid)  # the line alone is in the composer
            else:
                self._lead_typed.discard(sid)  # the paste landed: what is left holds the brief, or nothing
            s.first_prompt_tries += 1
            why = str(e) or type(e).__name__
            log.warning(
                "the brief of %s did not submit (%d of %d): %s", sid, s.first_prompt_tries, FIRST_PROMPT_TRIES, why
            )
            if s.first_prompt_tries >= FIRST_PROMPT_TRIES:
                s.first_prompt_error = why
            self._save(s)
            await self._push_changes()
            return
        self._lead_typed.discard(sid)
        if self.sessions.get(sid) is not s:
            return  # forgotten, or its name taken by a new record, while it typed
        s.first_prompt_sent_at = now_iso()
        s.first_prompt = None  # kept until sent (§4.1); the transcript holds it from here
        # what was typed, and by whom (§4.10 `sends`): the home, the brief — named, never its text again
        sent = SendEntry(
            id="s-" + secrets.token_hex(6),
            from_=SYSTEM,
            at=s.first_prompt_sent_at,
            text="(the brief)",
            scraped=road == "scraped",
        )
        s.sends = (s.sends + [sent])[-mail.SENDS_KEEP :]
        self._save(s)
        await self._push_changes()

    async def _enter_again(self, sid: str, reader: Any) -> None:
        """Enter and C-m on a composer still holding an earlier try's brief, confirmed as `_type`
        confirms its own (TD-027); `prompt-stuck` when it still holds it. Copy mode is left first, as
        `_type` leaves it: a pane scrolled back between tries would take the Enter as the mode's (TD-667)."""
        await asyncio.to_thread(self.tmux.leave_copy_mode, sid)
        for key in ("Enter", "C-m"):
            await asyncio.to_thread(self.tmux.send_key, sid, key)
            if await self._poll(lambda: _empty(reader, self.tmux, sid), agent_common.SUBMIT_SECONDS):
                return
        raise RpcError(f"prompt-stuck: {sid} still shows its brief in the composer after Enter and C-m")

    def _bell_failed(self, s: Session, bell: dict[str, Any], error: str) -> None:
        bell["failures"] += 1
        log.warning("doorbell for %s did not submit (%d of %d): %s", s.id, bell["failures"], DOORBELL_TRIES, error)
        if bell["failures"] >= DOORBELL_TRIES:
            s.doorbell_failed = {"at": now_iso(), "error": error}
            self._save(s)

    def _decide_wake(self, s: Session, *, member_change: bool, via: str = "wait") -> dict[str, Any] | None:
        """The wake decision a `wait` takes (design §4.10), when `s` is blocked in it here: weighed and
        recorded at once, since the reply is the wake. The doorbell weighs and commits in two halves instead
        (`_weigh_ring`, `_commit_ring`). Looks at the unread mail past the `mail_decided` watermark:

        - none, or `s` is a person's session (never woken by mail) → None, nothing recorded;
        - a member's change is waking it anyway → a **free** wake: recorded `charged: False`,
          watermark advanced over all of it;
        - one of the undecided entries is a note the home marked `uncharged` — a `steer` of its own
          **lapsed** → a free wake, free in the same sense and for the same reason it is not a
          refill: it is the home's clock, not another session's message (design §4.10), so a spent
          budget cannot hold a sender past its own bound. The mark is on the note, so it survives a
          resume and a restart between the lapse and the moment the session is next reachable;
        - the budget holds → one unit spent however many entries it covers, `charged: True`,
          watermark advanced;
        - the budget is spent → None: the mail has landed, nothing wakes, **the watermark stays**,
          so the same mail is still undecided when the window refills.

        Returns the decision as recorded, plus the `entries` it covered."""
        if not mail.mail_wakes(s):
            return None
        fresh = mail.undecided_mail(s)
        if not fresh:
            return None
        now = datetime.now(UTC)
        free = member_change or any(e.uncharged for e in fresh)
        if not free and mail.wake_budget_spent(s, now):
            return None
        decision = {
            "at": now.isoformat(timespec="microseconds"),
            "cause": "member" if member_change else "mail",
            "charged": not free,
            "covered": len(fresh),
            "via": via,
        }
        s.wakes = (s.wakes + [decision])[-mail.WAKES_KEEP :]
        s.mail_decided = {"id": fresh[-1].id, "at": fresh[-1].at}
        self._save(s)
        return {**decision, "entries": fresh}

    def _weigh_ring(self, s: Session) -> dict[str, Any] | None:
        """The doorbell's weigh (design §4.10 *A ring counts once it is typed*, TD-2592), for the home's ring and
        a node's alike: the hold first, then the budget, the mail past the `mail_decided` watermark, a ring
        again. It writes nothing but the hold — `doorbell_held`, saved, once `DOORBELL_HELD` doorbell wakes stand
        later than the record's last read and last refill — and returns None there and wherever nothing is to
        ring; otherwise the weigh: its time `at`, the `fresh` entries it covers (none for a ring again), and
        whether it is `free` (a lapsed steer's note among them)."""
        if not mail.mail_wakes(s):
            return None
        now = datetime.now(UTC)
        run = mail.doorbell_run(s)
        if len(run) >= mail.DOORBELL_HELD:
            if not s.doorbell_held:
                s.doorbell_held = {"at": now_iso(), "rings": len(run)}
                log.info("%s: doorbell held after %d rings with nothing read", self._address(s), len(run))
                self._save(s)
            return None
        fresh = mail.undecided_mail(s)
        if not fresh and not mail.ring_again_due(s):
            return None
        free = any(e.uncharged for e in fresh)
        if not free and mail.wake_budget_spent(s, now):
            return None
        return {"at": now, "fresh": fresh, "free": free}

    def _commit_ring(self, s: Session, weighed: dict[str, Any]) -> bool:
        """The doorbell's commit, once the line is typed (or a lapsed cache's restart taken): the wake stamped
        with the weigh's time, its charge, and the watermark moved to the weigh's last covered entry, never
        past it, so mail that landed while the line typed is left for the next ring (§4.10 *The commit's two
        cases*, TD-2592). A weigh covering new mail records nothing where a `wait` has since moved the
        watermark to or past that entry; a ring again records nothing where a read or a refill has come after
        the weigh's time. True when a wake was recorded."""
        at, fresh = weighed["at"], weighed["fresh"]
        if fresh and mail.decided_through(s, fresh[-1]):
            return False  # a `wait` took this mail while the line typed: charged once, by it
        if not fresh and not mail.after_read_and_refill(s, at):
            return False  # read, or refilled, while the line typed: the ring again was answered
        decision = {
            "at": at.isoformat(timespec="microseconds"),
            "cause": "mail",
            "charged": not weighed["free"],
            "covered": len(fresh),
            "via": "doorbell",
        }
        s.wakes = (s.wakes + [decision])[-mail.WAKES_KEEP :]  # out of time order beside a `wait`'s: read by time
        if fresh:
            s.mail_decided = {"id": fresh[-1].id, "at": fresh[-1].at}
        self._save(s)
        return True

    def _bell_cleared(self, s: Session) -> bool:
        """A read, or a person's act toward it, lifts `doorbell_held` (TD-347); the run itself ends by the
        `last_read_at` or `wake_refilled_at` the caller writes. True when the record changed, for the caller
        to save."""
        if not s.doorbell_held:
            return False
        s.doorbell_held = None
        return True

    def _refill(self, s: Session | None, *, sync: bool = False) -> None:
        """A person's act toward `s` restores its wake budget in full (design §4.10 "Time and a
        person restore it"): a send or keys with no caller, a person's message, a decided
        permission. Never a session's traffic, never a person looking (`seen`, a panel read). It
        lifts a held doorbell too (TD-347). `sync` where the record holds mail just landed (a send's,
        a `system` note's, TD-2597)."""
        if s is None:
            return
        self._bell_cleared(s)
        s.wake_refilled_at = datetime.now(UTC).isoformat(timespec="microseconds")
        self._save(s, sync=sync)
        self._poke_waits()


async def _empty(reader: Any, tmux: Any, sid: str) -> bool:
    return not reader(await asyncio.to_thread(tmux.capture_tail, sid, COMPOSER_LINES, raw=True))
