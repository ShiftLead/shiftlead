"""The hook's entry and the permission it waits on (TD-317 slice 2, TD-108's design): `rpc_hook`, which an
adapter's hook script calls, `_await_permission`, the blocking wait on a permission event, and `rpc_decide`,
which answers it — design §4.3 and §4.8. A mixin `HostAgent` inherits; moved from `agent_wake.py` as written,
and the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import (
    adapters,
    agent_common,
    link,
    mail,
    naming,
    permits,
    stall,
)
from sessionorc import settings as settings_mod
from sessionorc.agent_common import (
    RpcError,
)
from sessionorc.models import (
    PERSON,
    SYSTEM,
    MailEntry,
    Pending,
    now_iso,
)

log = logging.getLogger(__name__)


class HookMixin:
    async def rpc_hook(self, session: str, **event: Any) -> dict[str, Any] | None:
        """Called by an adapter's hook script. A `permission` event blocks until answered or timed out.

        A tools shell's report (a tool started there for `/login` runs the login's hooks) is dropped at
        once, and a `permission` one answered without a waiter, so the tool asks in its own pane, which
        is the person's (design §4.2b *The tools shell*, TD-1972)."""
        if naming.is_tools(session):
            return None
        stall.BY.set("hook")  # its pushes are counted as a hook's (§4.4, TD-3102); this call's task alone
        if event.get("kind") == "permission":
            return await self._await_permission(session, event)
        # `mail`: the hook hands the turn its mail line (an adapter whose `mail` is a turn's, design §4.3),
        # so the reply carries the count, read after the event — never a sender's words
        wants_mail = bool(event.pop("mail", False))
        # `wait`: the event is a foreground CI watch the hook refuses only for an unattended record, whose
        # mode it cannot know itself (§4.3 *A wait the guard refuses*) — on a node, the replica's field
        wants_wait = bool(event.pop("wait", False))
        await self._resolve_cwd(session, event)
        self._apply_event(session, event)
        await self._push_changes()
        reply: dict[str, Any] = {}
        if wants_mail:
            reply["unread"] = self._unread_of(session)
        if wants_wait and (s := self.sessions.get(session)) is not None and s.unattended:
            reply["refuse_wait"] = True
        return reply or None

    async def _resolve_cwd(self, session: str, event: dict[str, Any]) -> None:
        """The payload's `cwd` made the record's (design §4.2 *The record's `cwd`*, TD-1988): compared raw with the
        last raw value first and resolved to its real path only on a change, off the event loop, and handed to the
        apply as `cwd_real` — None where it is `dir` itself — only where the raw value is still the last one when
        the resolve ends, so an older event's slow resolve never overwrites a newer one. A subagent's event writes
        none; a queued one never comes here, and the apply reads `cwd_real` from a live event alone."""
        raw = event.pop("cwd", None)
        event.pop("cwd_real", None)  # the host agent's own words, never a caller's
        event.pop("cwd_raw", None)
        s = self.sessions.get(session)
        if not isinstance(raw, str) or not raw or event.get("subagent") or s is None or not s.dir:
            return
        if raw == self._cwd_raw.get(session):
            self._cwd_asking.pop(session, None)  # back where it was: an older resolve under way hands nothing on
            return
        self._cwd_asking[session] = raw  # the newest raw value asked: a slower, older resolve hands nothing on
        try:
            real, here = await asyncio.to_thread(lambda: (os.path.realpath(raw), os.path.realpath(s.dir)))
        except (OSError, ValueError):  # a path no file system takes (a NUL in it): no `cwd`, the event still applies
            return
        if self._cwd_asking.get(session) == raw:
            # the apply marks `raw` as the last one only where it writes it, so an event it drops early (a late
            # turn's end, a closed record) leaves the next event with this `cwd` to resolve it again
            event["cwd_real"], event["cwd_raw"] = (None if real == here else real), raw

    def _unread_of(self, session: str) -> int:
        """The record's unread mail: the inbox at the home, the count the home last pushed on a node
        (§4.4a, as the line on every `ao` reply reads it there)."""
        if self.mode == "node":
            return self._mail_hints.get(session, (0, False, []))[0]
        s = self.sessions.get(session)
        return s.unread() if s is not None else 0

    async def _await_permission(self, session: str, event: dict[str, Any]) -> dict[str, Any] | None:
        s = self.sessions.get(session)
        if s is None or naming.is_tools(session):
            return None  # a tools shell's is the person's own pane, never waited on (§4.2b)
        self._last_hook[session] = datetime.now(UTC)
        self._live_hook_at[session] = time.time()
        if not s.hook_seen_at:  # the first hook (§4.1, TD-720): saved now, since a rule's answer saves nothing
            s.hook_seen_at = now_iso()
            self.store.save(s)
        if (ruled := await self._by_rule(s, event)) is not None:
            self._sure_end[session] = time.monotonic()  # a decision: the notice that follows is its (§4.2)
            await self._push_changes()
            return ruled
        # the event's own wait, 0 included (a zero hold, the hook's own: §4.2a, TD-2721); 600 only where it names none
        given = event.get("wait_seconds")
        try:
            wait = 600.0 if given is None or isinstance(given, bool) else max(0.0, float(given))
        except (TypeError, ValueError):
            wait = 600.0
        deadline = (datetime.now(UTC) + timedelta(seconds=wait)).replace(microsecond=0)
        # keyed by its call (design §4.2 *A waiter is keyed by its call*, TD-950): the event's own id where
        # it names one (a stub's; Claude Code's names none), else the oldest open call of its thread with
        # the same `call_sig`, else its time — which any event of its thread ends
        subagent = event.get("subagent") or None
        tool_use_id = (
            event.get("tool_use_id")
            or self._take_call(session, subagent, event.get("call_sig"))
            or f"{session}:{now_iso()}"
        )
        # a subagent's dialog is held back while the hook blocks (§4.2): the pane shows nothing for it
        held = {"subagent": subagent, "subagent_name": event.get("subagent_name") or "subagent"} if subagent else {}
        pending = Pending(
            kind="permission",
            text=event.get("text", ""),
            deadline=deadline.isoformat().replace("+00:00", "Z"),
            tool_use_id=tool_use_id,
            pane_held=bool(subagent),
            **held,
        )
        self._push_prompt(s, pending)  # on top of the record's open prompts (§4.2 *Open prompts are a stack*)
        self.store.save(s)
        # Register the waiter BEFORE the first await: a client reacting to the push must find it.
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        key = (session, tool_use_id)
        self._waiters[key] = (fut, subagent)
        self._prompt_calls[key] = (event.get("tool"), event.get("input"))
        await self._push_changes()
        try:
            decision = await asyncio.wait_for(fut, timeout=wait)
        except TimeoutError:
            # Fell through to the terminal dialog: the decision now lives there (design §4.2) — but
            # only while the record still holds this one, top or not. A later event already ended it.
            s = self.sessions.get(session)
            at = next((i for i, p in enumerate(s.pendings) if p.tool_use_id == tool_use_id), None) if s else None
            if s is None or at is None:
                return None
            # the dialog is in the pane now, a subagent's too: it keeps its asker and its call, no longer held
            s.pendings[at] = Pending(kind="question", text=pending.text, tool_use_id=tool_use_id, **held)
            self._show_top(s)
            self.store.save(s)
            await self._push_changes()
            return None
        else:
            # answered in the terminal (`_end_waiters`): the hook prints nothing, the tool has moved on
            return None if decision.get("terminal") else decision
        finally:
            self._waiters.pop(key, None)
            self._prompt_calls.pop(key, None)

    async def _by_rule(self, s: Any, event: dict[str, Any]) -> dict[str, Any] | None:  # noqa: C901 — TD-3723
        """The person's written rules, the first line in front of them (design §4.9b *The director seat
        answers permission prompts for the person*, TD-641): for an **unattended** record only, its
        role's `deny` and then its `allow` in `settings.yml`'s `permissions:`, matched by the record's
        adapter against the prompt's tool and input. A deny answers; an allow answers unless the
        prompt is one that always reaches the person (`permits.always_the_person`), which goes on to
        the person as today. Every answer is filed to the person as *Answered for you*. None: no rule
        answered, and the prompt waits as before. An interactive record's prompt, and a question
        (which carries no tool), are never matched. **On a node** the hook is the node's and the rules
        its replica of the home's `settings.yml`, but the FYI is mail, whose one writer is the home
        (§9 invariant 15): a rule answers only while the link is up, and only once the home has filed
        the FYI over it (`answered_by_rule`); a link that is down, or a filing that fails, leaves the
        prompt waiting for the person, never answered untold."""
        tool, tool_input = event.get("tool"), event.get("input")
        if self.mode not in ("home", "node") or not s.unattended or not isinstance(tool, str) or not tool:
            return None
        if self.mode == "node" and (self._home_mux is None or not self._snapshot_sent):
            return None
        rules = settings_mod.permissions(settings_mod.load())[0].get(s.role or "")
        if not rules:
            return None
        try:
            adapter = adapters.get(s.adapter)
        except KeyError:
            return None
        matches = getattr(adapter, "rule_matches", None)
        if matches is None:
            return None
        cwd = Path(s.dir)
        try:
            hit = next((r for r in rules.get("deny", []) if matches(r, tool, tool_input, cwd=cwd, deny=True)), None)
            behavior = "deny"
            if hit is None:
                hit = next((r for r in rules.get("allow", []) if matches(r, tool, tool_input, cwd=cwd)), None)
                behavior = "allow"
                if hit is None:
                    return None
                strings = getattr(adapter, "prompt_strings", lambda *_: None)(tool, tool_input)
                touched = permits.all_strings(tool_input) if strings is None else strings
                if why := permits.always_the_person(touched, s.dir, s.repo):
                    log.info("%s: rule %s would allow %s, but %s: the person answers it", s.id, hit, tool, why)
                    return None
        except Exception:  # noqa: BLE001 — a rule that cannot be read answers nothing: the person does
            log.exception("%s: the permissions: rules could not be matched; the prompt waits", s.id)
            return None
        reason = f"rule: {hit}"
        prompt = event.get("text") or tool
        # a subagent's prompt is answered as the main thread's, and its FYI names the asker (§4.2, TD-950)
        name = event.get("subagent_name") or ("subagent" if event.get("subagent") else None)
        if self.mode == "node":
            try:
                await self._home_mux.request(
                    "answered_by_rule",
                    timeout=agent_common.REPORT_WRITE,
                    id=s.id,
                    prompt=prompt,
                    behavior=behavior,
                    rule=hit,
                    **({"subagent_name": name} if name else {}),
                )
            except (link.LinkError, link.LinkClosed, TimeoutError, OSError) as e:
                log.warning("%s: rule %s matched, but the home filed no FYI (%s): the person answers", s.id, hit, e)
                return None
        else:
            self._answered_by_rule(s, prompt, behavior, hit, subagent_name=name)
        return {"behavior": behavior, "reason": reason}

    def _answered_by_rule(
        self,
        s: Any,
        prompt: str,
        behavior: str,
        rule: str,
        asker: str | None = None,
        subagent_name: str | None = None,
    ) -> None:
        """The *Answered for you* FYI for a prompt a rule answered (§4.9b, §4.5a): the `answered` shape a
        sourced reply's FYI has — the prompt as the question, the member as the asker, *rules* as the
        answerer, the rule as the source. Written by the home, so it is no one's to reply to. A
        subagent's prompt says *from the <name> subagent* (§4.2, TD-950)."""
        verdict = "allowed" if behavior == "allow" else "denied"
        role = s.role or ""
        source = f"settings.yml permissions: {role} {behavior} {rule}"[: mail.SOURCE_CAP]
        note = MailEntry(
            id="m-" + secrets.token_hex(6),
            from_=SYSTEM,
            to=[PERSON],
            at=now_iso(),
            kind="note",
            text=f"{verdict} by your rule {rule}{f', from the {subagent_name} subagent' if subagent_name else ''}"
            " — change it in settings.yml's permissions:",
        )
        note.team = getattr(s, "team", "") or None
        note.subject = mail.subject_of(f"{verdict}: {prompt}")
        note.answered = {"question": prompt, "asker": asker or s.id, "answerer": mail.RULES, "source": source}
        self._file_person_system(note)  # the `system` FYIs' cap (§4.10 rule 1, TD-2639)

    async def rpc_decide(  # noqa: C901 — TD-3723
        self,
        id: str,
        tool_use_id: str,
        behavior: str,
        reason: str | None = None,
        caller: Any = None,
        permit: bool = False,
    ) -> None:
        """Answer a pending permission through the hook (design §4.2). An act, gated like `send`
        (§4.8, TD-116): a session answers another's only as one of its controllers holding `control`,
        or as the director seat by its `permit` (TD-642) — `permit` set by the gate, never the caller:
        its answer carries a reason, its *allow* of a prompt that always reaches the person is refused
        (a deny stands), and the home tells the person (`_answered_by_director`)."""
        s = self._get(id)
        if not adapters.permission_channel(s.adapter):
            # the backstop to `ao allow`/`ao deny` and the page (§4.3 *Permissions: no channel*, TD-785)
            raise RpcError(f"{s.name}'s tool has no permission channel: answer it in the terminal")
        fut, thread = self._waiters.get((id, tool_use_id)) or (None, None)
        if fut is None or fut.done():
            raise RpcError("no pending permission with that id (answered, timed out, or in the terminal)")
        if behavior not in ("allow", "deny"):
            raise RpcError("behavior must be allow or deny")
        if permit:
            if not (reason or "").strip():
                raise RpcError(f"{caller} cannot {behavior} {s.name}'s prompt without a reason: the person is told it")
            if behavior == "allow" and (why := self._kept_for_person(s, tool_use_id)):
                raise RpcError(
                    f"{caller} cannot allow {s.name}'s prompt: {why}, so it always reaches the person — "
                    "a deny stands (design §4.9b *What always reaches the person*)"
                )
        prompt = next((p.text for p in s.pendings if p.tool_use_id == tool_use_id), "") or "a permission prompt"
        fut.set_result({"behavior": behavior, "reason": reason})
        if permit and self.mode == "home":
            await self._answered_by_director(s, prompt, behavior, str(reason), caller)
        # the row ends here and the home knows how (design §4.10 *The Inbox is a queue*): the trail
        # says who answered — *you* for a person, the controller's name for a session — and a
        # person's answer is never too quick to record
        self._attention_ended(s.id, self._answered_by(behavior, caller))
        # its own entry ends (§4.2 *Open prompts are a stack*): a main-thread prompt's asked call runs in the
        # turn, so `working` goes beneath what is left; a subagent's says nothing of the main thread
        if thread is None and s.pendings:
            self._keep_beneath(s, "working")
        if not self._end_entries(s, lambda p: p.tool_use_id == tool_use_id, sure=True) and thread is None:
            s.set_state("working", confidence="hook")  # a record that held no entry for it, as before the stack
        if mail.as_person(caller, self._graph()):
            self._refill(s)  # a person's answer to its permission; a controller's refills nothing (§4.10)
        self.store.save(s)
        await self._push_changes()

    def _kept_for_person(self, s: Any, tool_use_id: str) -> str | None:
        """Why the prompt `tool_use_id` waiting on `s` always reaches the person (`permits.always_the_person`, design
        §4.9b), or None. A prompt whose call this agent did not keep is the person's: nothing places it."""
        tool, tool_input = self._prompt_calls.get((s.id, tool_use_id)) or (None, None)
        if not isinstance(tool, str) or not tool:
            return "its call cannot be read here"
        try:
            strings = getattr(adapters.get(s.adapter), "prompt_strings", lambda *_: None)(tool, tool_input)
        except KeyError:
            strings = None
        touched = permits.all_strings(tool_input) if strings is None else strings
        return permits.always_the_person(touched, s.dir, s.repo)

    async def _answered_by_director(self, s: Any, prompt: str, behavior: str, reason: str, caller: Any) -> None:
        """The *Answered for you* FYI for a prompt the director seat answered by `permit` (§4.9b, TD-642): the
        shape a rule's has, the director as the answerer and its reason as the source. Written by the home, mail's
        one writer (§9 invariant 15), for a node's record too (`_route_act`)."""
        verdict = "allowed" if behavior == "allow" else "denied"
        who = self._graph().get(self._addr(caller))
        name = who.name if who is not None else str(caller)
        note = MailEntry(
            id="m-" + secrets.token_hex(6),
            from_=SYSTEM,
            to=[PERSON],
            at=now_iso(),
            kind="note",
            text=f"{verdict} by {name}: {reason}"[: mail.SOURCE_CAP * 2],
        )
        note.team = getattr(s, "team", "") or None
        note.subject = mail.subject_of(f"{verdict}: {prompt}")
        note.answered = {
            "question": prompt,
            "asker": self._address(s),
            "answerer": self._addr(caller),
            "source": reason[: mail.SOURCE_CAP],
        }
        if who is not None and (who.seat or {}).get("trigger") == "prompt" and not who.builtin:
            # the director's judgement of a prompt is at the level in force for the member's repo (§4.9b *A level
            # the person sets*, TD-662), kept on the row as a sourced reply's is; a repo's prompts seat has none. The
            # repo is the registry's name for the record's repo, else its directory's — the name its mail is stamped
            # with and the override is kept under (`_record_repo`, TD-1467, TD-1509)
            repo = await self._record_repo(s)
            note.answered["level"] = settings_mod.level(settings_mod.load(), repo)
        self._file_person_system(note)  # the `system` FYIs' cap (§4.10 rule 1, TD-2639)

    def _answered_by(self, behavior: str, caller: Any) -> str:
        """The trail's word for a decided permission: *allowed by you* when a person pressed it,
        *allowed by <name>* when a controller did (TD-116) — which is not *by you*, so a policy's
        200 ms answer stays under the trail's floor."""
        who = "you"
        if not mail.is_person(caller):
            # the one graph, so a controller on another host is named too, not shown as `id@host`
            rec = self._graph().get(self._addr(caller))
            who = rec.name if rec is not None else str(caller)
        return f"{'allowed' if behavior == 'allow' else 'denied'} by {who}"
