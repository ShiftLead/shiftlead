"""A press is an operation (design §4.4 *A press is an operation*, §4.5 *Responsiveness* rule 2; TD-3193).

The host agent's one record of a press under way, **`ops`**, in memory: `{id, actor, kind, target, root, state,
words, answer, error, sent, was, n, rev, counts, at, ended}`, a start's with `about` (TD-3523). An RPC a press calls
(`PRESS_RPCS`) runs its body as the operation's task (`OpsMixin._press_call`); the operation itself is opened where
the body's checks that read nothing but the home's memory have passed — where it takes its first mark
(`_applying_mark`) — so a press those checks refuse is answered at once and is no operation.

**Two ways to wait, one path.** A page's call names a wait (`wait`, seconds: the page's 150 ms): work that ends in
time answers as it always has, and otherwise the call answers `{op, state: "running", started}` and the task goes on
whatever becomes of the connection. `ao` and a session name none and are answered at the end, as before.

**What it moved** (§4.4 *It is never behind a press*, TD-3255). The readings' counts are taken when the operation
opens (`_c0`, kept unread) and again at its end, and the end carries `counts`, `{n, rev, rank}`: the `n` of each repo
reading that moved between the two, and the inbox `rev` and the rank's serial where they moved (None where not), so a
page that hears the end re-reads with them (its `rows_at` counts) and waits on nothing its write did not move.

**How it ends.** After the write's re-read and the Queue's pass, which the mark's clearing runs (and, for a page's
press that moved the person inbox, `_op_settle`'s): *done*, with the call's result; or *failed*, with the home's
words and `sent` (whether anything may have been written: a refusal in the home's words wrote nothing, any other
failure may have). Each move is an **`op`** event. A done operation is
kept `DONE_KEPT` seconds, for a page that asks after it; a failed one of a page's press (`page`) is the row's error
line, kept `FAILED_KEPT` seconds or until its target's next operation; one of a call that named no wait keeps none.
No operation is written down: a restart of the home ends every one, and a page that asks after one the home does
not know, with the home's start time changed, says the home restarted (§4.4). The one thing kept is the day's file of
presses taken (`presses`, TD-3496), by which a press sent twice is carried out once."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from . import presses as presses_mod
from . import witness
from .agent_common import RpcError

log = logging.getLogger(__name__)

# the RPCs a press calls that run as an operation (§4.4): a board line's Done, Snooze, Due, Decide, its Reply and
# Put on the board; a ledger entry's decide, its roads and its lift, and the lift with its reply; and an orphaned
# question's answer — a Reply or a suggested answer (`msg`), or Go with it (`inbox_go_with_it`) — which opens one on
# its mail entry alone (TD-3242): any other `msg` or Go with it opens none and is answered at its end, as before, as
# is a **Not clear** (`inbox_not_clear`). The preferences row's Accept (a fetch and a commit) and the Director card's
# Interview (a session's start) are two more (TD-663), and a switched team's Start and Delete, which write the state
# branch (TD-4309): a Wind down, and a Start of a started team, open none. A page's press of any is taken once for its
# `id` (`presses`)
PRESS_RPCS = frozenset(
    {
        "board_edit",
        "board_reply",
        "ledger_decide",
        "ledger_lift_reply",
        "msg",
        "inbox_go_with_it",
        "inbox_not_clear",
        "close",
        "create",
        "intake_add",
        "intake_act",
        "intake_approve",
        "personal_set",
        "notice_offer",
        "notice_dismiss",
        "prefs_accept",
        "prefs_interview",
        "team_mark",
        "team_delete",
        "repo_homes_act",
    }
)
# kinds whose body carries the press's id and does nothing twice for it (a note keeps it, `intake_add`): one begun
# and not done is run again rather than refused, so words pressed again after a lost answer land once
RUN_AGAIN = frozenset({"intake_add"})
WAIT_MAX = 5.0  # the most a call may name: a page names 150 ms
DONE_KEPT = 600.0  # seconds a done operation is kept, for a page that asks after it
FAILED_KEPT = 86400.0  # …and a failed one of a page's press: the row's error line for a day at most
WAS_MAX = 64  # the pressed row's signature, kept unread
ID_MAX = 64

PRESS: contextvars.ContextVar[Press | None] = contextvars.ContextVar("press", default=None)


@dataclass
class Press:
    """One press's call: the `id` the page made (the home's own where it named no wait), how long the call waits
    (None: to the end), the pressed row's signature, and its operation once one is opened."""

    id: str
    kind: str
    actor: str
    wait: float | None = None
    was: str = ""
    op: dict[str, Any] | None = None
    opened: asyncio.Event = field(default_factory=asyncio.Event)
    wrapped: bool = True  # ended by `_press_call`'s task; False for a press opened with no call around it
    # the press the home witnesses once its operation ends done (§4.4 *The home keeps a log of what it witnesses*:
    # after the act succeeds) — a page's **Not clear**, `(word, target)`, `{key}` in the target the written line's key
    witness: tuple[str, str] | None = None
    taken: str = ""  # the `id` its line in the home's file of presses is under; "" for a press not written there

    @property
    def page(self) -> bool:
        """A page's press: one that named a wait. Only it leaves a failed line (§4.4)."""
        return self.wait is not None

    @classmethod
    def take(cls, params: dict[str, Any], kind: str, caller: Any) -> Press:
        """The press of a call, its `op`, `wait` and `was` taken out of `params` (they are the call's, not the
        method's). A malformed one is refused at once, as any bad parameter is."""
        raw_id, raw_wait, raw_was = params.pop("op", None), params.pop("wait", None), params.pop("was", None)
        raw_wit = params.pop("witness", None)
        wait: float | None = None
        if raw_wait is not None:
            try:
                wait = min(max(float(raw_wait), 0.0), WAIT_MAX)
            except (TypeError, ValueError):
                raise RpcError(f"a press's wait is a number of seconds, not {raw_wait!r}") from None
        oid = " ".join(str(raw_id or "").split())[:ID_MAX] if wait is not None else ""
        return cls(
            id=oid or new_id(),
            kind=kind,
            actor=actor_of(caller),
            wait=wait,
            was=str(raw_was or "")[:WAS_MAX] if wait is not None else "",
            witness=_witness_of(raw_wit),
        )


def _witness_of(raw: Any) -> tuple[str, str] | None:
    """A call's `witness`, `{word, target}`: the press the home records once the operation ends done; a malformed one
    is refused at once."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not str(raw.get("word") or "").strip() or not str(raw.get("target") or "").strip():
        raise RpcError("a press's witness names its word and its target (design §4.4)")
    if str(raw["word"]).strip() not in witness.PRESS_WORDS:
        raise RpcError(f"a press's witness: {raw['word']!r} is not a press word (design §4.4)")
    return str(raw["word"]).strip(), str(raw["target"]).strip()


def new_id() -> str:
    return "op-" + secrets.token_hex(8)


def actor_of(caller: Any) -> str:
    """Who pressed: `person` for the person (no caller in the envelope, §4.8a), else the session's address."""
    return "person" if caller is None else str(caller)


def public(op: dict[str, Any]) -> dict[str, Any]:
    """An operation as it is told and served: its fields, without the monotonic times the home keeps."""
    return {k: v for k, v in op.items() if not k.startswith("_")}


class OpsMixin:
    """The `ops` record on the host agent (module docstring). Expects `_ops`, `_ops_tasks`, `_bg`, `started_at`,
    `person_store` and `_broadcast` from the agent, each read where it is there."""

    def _ops_of(self) -> dict[str, dict[str, Any]]:
        """The record, made on first use where the agent did not make it (a test's home of a mixin or two)."""
        return self.__dict__.setdefault("_ops", {})

    # ---- the call ----

    async def _press_call(self, press: Press, method: Any, params: dict[str, Any]) -> Any:
        """Run `method(**params)` as the press's task (§4.4 *One path, two ways to wait*). With no wait, its result
        or refusal at the end, as before; with one, the result if the work ends within it — or before it opens an
        operation, as a refusal from memory does — else `{op, state: running, started}`, the task going on. A page's
        `id` the home has taken before runs nothing (*A press sent twice is carried out once*): it answers as that
        run does, or did."""
        if press.page:
            if (run := self._taken_running().get(press.id)) is not None:
                first, task = run
                got = await self._press_wait(first, press.wait, task)
                return {**got, "repeat": True} if isinstance(got, dict) else got
            line = self._presses().get(press.id)
            if line is not None and (line.get("state") == "done" or press.kind not in RUN_AGAIN):
                return self._press_again(line)
            press.taken = press.id
            now = datetime.now(UTC).isoformat()
            self._presses().begin(press.id, press.kind, presses_mod.target_of(press.kind, params), now)
        token = PRESS.set(press)
        try:
            task = asyncio.ensure_future(self._press_run(press, method, params))
        finally:
            PRESS.reset(token)
        if press.taken:
            self._taken_running()[press.taken] = (press, task)
        task.add_done_callback(lambda t: self._press_ended(press, t))
        if press.wait is None:
            return await task
        held: set[asyncio.Future[Any]] = self.__dict__.setdefault("_ops_tasks", set())
        held.add(task)  # held: the task outlives the call that started it
        task.add_done_callback(held.discard)
        return await self._press_wait(press, press.wait, task)

    def _presses(self) -> presses_mod.Presses:
        """The home's file of presses taken, read on first use."""
        if "_presses_file" not in self.__dict__:
            self._presses_file = presses_mod.Presses()
        return self._presses_file

    def _taken_running(self) -> dict[str, tuple[Press, asyncio.Future[Any]]]:
        return self.__dict__.setdefault("_taken", {})

    def _press_again(self, line: dict[str, Any]) -> dict[str, Any]:
        """A press that ended, asked for again: answered as it was then, with `repeat`, and nothing run; one begun
        and never ended, which a home that stopped in between leaves, is refused."""
        if line.get("state") == "done":
            return {**(line.get("result") or {}), "repeat": True}
        words = line["error"] if line.get("state") == "failed" else presses_mod.CUT_SHORT
        raise RpcError(words, **{**(line.get("error_data") or {}), "repeat": True, "sent": True})

    async def _press_wait(self, press: Press, wait: float, task: asyncio.Future[Any]) -> Any:
        """A call's wait on a press's task, the first call's or a repeat's."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        opened = asyncio.ensure_future(press.opened.wait())
        try:
            while not task.done():
                left = deadline - loop.time()
                if press.op is not None and left <= 0:
                    return {"op": press.id, "state": "running", "started": getattr(self, "started_at", "")}
                waits: set[asyncio.Future[Any]] = {task}
                if press.op is None:
                    waits.add(opened)
                timeout = left if left > 0 else None
                # once opened (`press.op` set before `press.opened`), only the deadline and the end count
                await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            opened.cancel()
        if press.op is None or not press.page or task.cancelled() or task.exception() is None:
            return task.result()
        # failed within the wait, its operation opened: the refusal names it, so the page's line ends at the target's
        # next operation as the home's does; one refused from memory opened none and names none (§4.4, TD-3199)
        err = task.exception()
        if isinstance(err, RpcError):
            err.data = {**(err.data or {}), "op": press.op["id"]}  # a refusal in the home's words: nothing sent
            raise err
        log.error("press %s failed", press.kind, exc_info=err)
        raise RpcError(f"{type(err).__name__}: {err}", op=press.op["id"], sent=True) from err

    async def _press_run(self, press: Press, method: Any, params: dict[str, Any]) -> Any:
        """The press's body, then, for a page's press whose operation is open, `_op_settle`: done, refused or
        failed, so the counts its end carries are the Queue's too."""
        try:
            return await method(**params)
        finally:
            if press.page and press.op is not None:
                await self._op_settle(press.op)

    async def _op_settle(self, op: dict[str, Any]) -> None:
        """Before a page's operation ends: where its write moved the person inbox and the Queue was derived from an
        older `rev`, one pass of the Queue, as a call of the person's that moved it runs before it answers
        (`_counts_answer`) — so a re-read that waits on the end's `rev` waits on no tick. A surprise is a log line:
        the operation ends as its write did, and the re-read's two seconds bound the wait."""
        rev = getattr(getattr(self, "person_store", None), "rev", None)
        said = getattr(self, "_queue_counts", None)
        if rev is None or rev == (op.get("_c0") or {}).get("rev") or said is None or said.get("rev") == rev:
            return
        try:
            await self._queue_pass(datetime.now(UTC))
        except Exception:  # noqa: BLE001
            log.exception("the Queue's pass before operation %s ended failed", op.get("id"))

    def _press_ended(self, press: Press, task: asyncio.Future[Any]) -> None:
        """The press's task ended: the press is written down as it landed, witnessed where it names a press to, and
        its operation, if it opened one, ends with it."""
        # the exception retrieved here, so a task answered *running* never logs it unread
        err: BaseException | None = asyncio.CancelledError() if task.cancelled() else task.exception()
        result = None if err is not None else task.result()
        if press.taken:
            self._taken_running().pop(press.taken, None)
            if err is None:
                self._presses().done(press.taken, result)
            elif isinstance(err, RpcError):  # a refusal in the home's words wrote nothing: the id may be sent again
                self._presses().drop(press.taken)
            elif not isinstance(err, asyncio.CancelledError):  # one a stop cut short keeps its line with no end
                self._presses().failed(press.taken, f"{type(err).__name__}: {err}")
        if err is None and press.witness is not None:
            self._op_witness(press, result)
        if press.op is None or not press.wrapped:
            return
        self._op_end(press, err, result)

    # ---- the record ----

    def _op_open(  # noqa: C901 — TD-3723
        self, root: str, target: str, act: str, answer: str, about: dict[str, Any] | None = None
    ) -> tuple[Press, dict[str, Any]]:
        """The press's operation on `target`, opened at its first mark (the checks from memory passed): a new one,
        or the press's own with `target` added where it marks several (a lift with its builds). A failed operation
        on the same target ends here (§4.4: *it ends at its target's next operation*). A mark with no press around
        it — a call no `PRESS_RPCS` names — is an operation of the home's own making, ended by its mark."""
        press = PRESS.get()
        if press is None:
            press = Press(id=new_id(), kind="", actor="person", wrapped=False)
        now = datetime.now(UTC).isoformat()
        words = " ".join(str(answer or "").split())
        if press.op is not None:
            also = press.op.setdefault("also", [])
            if target != press.op["target"] and target not in also:
                also.append(target)
            self._op_tell(press.op)
            return press, press.op
        self._ops_prune()
        for k, o in list(self._ops_of().items()):
            if o["state"] != "failed" or o.get("root") != root:
                continue
            if o["target"] == target:
                del self._ops_of()[k]
            elif target in (o.get("also") or ()):  # a lift's build: its line there ends, the target's stands
                o["also"] = [t for t in o["also"] if t != target]
        if (self._ops_of().get(press.id) or {}).get("state") == "failed":
            del self._ops_of()[press.id]  # the same press sent again after it failed with nothing written
        if press.id in self._ops_of():  # a page's id is its own; one sent twice by another road is a second press
            press.id = new_id()
        op = {
            "id": press.id,
            "actor": press.actor,
            "kind": press.kind,
            "target": target,
            "root": root,
            "state": "running",
            "words": act,
            "answer": words,
            "error": "",
            "sent": False,
            "was": press.was,
            "n": None,  # the repo reading's count, as it stands when the operation ends (TD-3242)
            "rev": None,
            "counts": None,  # the readings' counts its write moved, at its end (TD-3255)
            "at": now,
            "ended": None,
            "page": press.page,
            "_t": time.monotonic(),
            "_c0": self._op_counts_now(),  # the readings' counts as it opens, before its first mark
        }
        if about is not None:
            op["about"] = about  # what a start is of, told with its first `op` event (TD-3523)
        self._ops_of()[press.id] = op
        press.op = op
        press.opened.set()
        self._op_tell(op)
        return press, op

    def _op_start(self, kind: str, target: str, about: dict[str, Any] | None = None) -> None:
        """An operation with no mark (§4.4 *A press is an operation*): a session's **Close** or start (TD-3195), on
        `session:<id>`, and a team's Start or Delete (TD-4309), on `team:<name>`. Opened for a page's press of that
        `kind` alone, once, by the RPC the press calls, so a call that names no wait (`ao`, a session, the home's own
        creates and closes) keeps no operation. `about` is a session start's `{name, team, repo, lane}`, by which a
        page draws it under way (TD-3523)."""
        press = PRESS.get()
        if press is not None and press.kind == kind and press.page and press.op is None:
            self._op_open("", target, kind, "", about)

    def _op_end(self, press: Press, err: BaseException | None, result: Any) -> None:
        op = press.op
        if op is None or op["state"] != "running":
            return
        op["ended"] = datetime.now(UTC).isoformat()
        op["_t"] = time.monotonic()
        op["rev"] = getattr(getattr(self, "person_store", None), "rev", None)
        op["n"] = self._op_count(op)
        op["counts"] = self._op_moved(op)
        if err is None:
            op["state"] = "done"
            op["result"] = result if isinstance(result, dict) else {}
        else:
            op["state"] = "failed"
            if isinstance(err, asyncio.CancelledError):
                op["error"], op["sent"] = "the home stopped while this was under way", True
            else:
                # a refusal in the home's words wrote nothing; any other failure may have
                op["error"], op["sent"] = str(err) or type(err).__name__, not isinstance(err, RpcError)
            if isinstance(err, RpcError) and getattr(err, "data", None):
                op["error_data"] = err.data
            if not press.page:  # `ao` was answered its refusal: nothing is kept (§4.4)
                self._ops_of().pop(op["id"], None)
        self._op_tell(op)

    def _op_count(self, op: dict[str, Any]) -> int | None:
        """The repo reading's count `n` of the operation's repo as it stands at the end (§4.4 *How it ends*, TD-3242):
        after the write's re-read and the Queue's pass, so a page that hears *done* knows the reading that holds it.
        None where the operation names no repo the home reads (an orphaned question's answer on no checkout)."""
        repos = getattr(self, "_repos", None)
        counts = getattr(repos, "n", None)
        root = str(op.get("root") or "")
        if not root or not isinstance(counts, dict):
            return None
        got = counts.get(root)
        return got if isinstance(got, int) else None

    def _op_counts_now(self) -> dict[str, Any] | None:
        """The readings' counts now (the agent's `_counts`), None on a home that keeps none."""
        now = getattr(self, "_counts", None)
        if now is None:
            return None
        try:
            return now()
        except Exception:  # noqa: BLE001 — a mixin's test home without the readings
            return None

    def _op_moved(self, op: dict[str, Any]) -> dict[str, Any] | None:
        """The counts the operation's write moved (module docstring *What it moved*): each repo reading's `n` that
        moved since it opened, and the inbox `rev` and the rank's serial where they moved. None on a home that keeps
        no counts."""
        was, now = op.get("_c0"), self._op_counts_now()
        if was is None or now is None:
            return None
        wn = was.get("n") or {}
        return {
            "n": {r: v for r, v in (now.get("n") or {}).items() if wn.get(r) != v},
            "rev": now.get("rev") if now.get("rev") != was.get("rev") else None,
            "rank": now.get("rank") if now.get("rank") != was.get("rank") else None,
        }

    def _op_witness(self, press: Press, result: Any = None) -> None:
        """The press witnessed as it lands, with or without an operation (§4.4: recorded after the act succeeds; a
        refused or failed act sends nothing): the person's alone, at the home, in a task of its own; a refusal is
        swallowed, since the act stands whether or not it is recorded. A gap in the target (`{kind}`, `{repo}`,
        `{writer}`, `{key}`) is filled from the call's answer."""
        word, target = press.witness or ("", "")
        said = result if isinstance(result, dict) else {}
        for gap in ("kind", "repo", "writer", "key"):
            target = target.replace(f"{{{gap}}}", str(said.get(gap) or "-"))
        if press.actor != "person" or getattr(self, "mode", "home") != "home":
            return
        of = getattr(self, "_witness_press_of", None)
        if of is None:
            return

        async def go() -> None:
            try:
                await of(word, target, None)
            except Exception:  # noqa: BLE001 — the act stands
                log.info("%s %s: the press was not witnessed", word, target)

        try:
            task = asyncio.ensure_future(go())
        except RuntimeError:
            return
        bg: set[asyncio.Task[Any]] = self.__dict__.setdefault("_bg", set())
        bg.add(task)
        task.add_done_callback(bg.discard)

    def _op_tell(self, op: dict[str, Any]) -> None:
        """An `op` event for every stream: the operation as it now stands."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        tell = getattr(self, "_broadcast", None)
        if tell is None:
            return
        task = asyncio.ensure_future(tell({"event": "op", "op": public(op)}))
        bg: set[asyncio.Task[Any]] = self.__dict__.setdefault("_bg", set())
        bg.add(task)
        task.add_done_callback(bg.discard)

    def _ops_prune(self) -> None:
        now = time.monotonic()
        for k, o in list(self._ops_of().items()):
            kept = DONE_KEPT if o["state"] == "done" else FAILED_KEPT if o["state"] == "failed" else None
            if kept is not None and now - o["_t"] > kept:
                del self._ops_of()[k]

    def _press_told(self, oid: str) -> dict[str, Any] | None:
        """A press the home holds no operation for, as its file says it (§4.4 *A press sent twice*): running,
        done, or failed — one begun and never ended as failed, `sent`, with the restart's words."""
        if (line := self._presses().get(oid)) is None:
            return None
        out = {k: line.get(k) for k in ("id", "kind", "target", "at")}
        if oid in self._taken_running():
            return {**out, "state": "running"}
        if line.get("state") == "done":
            return {**out, "state": "done", "result": line.get("result") or {}}
        words = line.get("error") if line.get("state") == "failed" else presses_mod.CUT_SHORT
        return {**out, "state": "failed", "error": words, "sent": True}

    async def rpc_ops(self, ids: list[str] | None = None, failed: bool = False) -> dict[str, Any]:
        """**`ops`** (§4.4 *A press is an operation*): the operations named by `ids` that the home still knows — a
        page asking after its own on a load — or, with `failed`, every failed one a page's press left, which the
        UI's rows build lays over its rows; with `started`, the home's start time, by which a page tells an
        operation the home forgot in a restart from one it let go."""
        self._ops_prune()
        if ids is not None:
            want = [str(i) for i in ids]
            got = [public(o) for k, o in self._ops_of().items() if k in set(want)]
            got += [o for i in want if i not in self._ops_of() and (o := self._press_told(i)) is not None]
        elif failed:
            got = [public(o) for o in self._ops_of().values() if o["state"] == "failed"]
        else:
            got = [public(o) for o in self._ops_of().values()]
        return {"started": getattr(self, "started_at", ""), "ops": got}
