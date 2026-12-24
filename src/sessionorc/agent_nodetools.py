"""A node's logins at the home (design §4.2b *A node's logins*, §4.4a *A node's records at the home*; TD-2767): the
node's half sends its `tools` read over the link as `tools_report`, and the home's keeps the last one in memory per
node and answers `tools {host}` from it. A mixin `HostAgent` inherits.

The frames, each a notification: `{read}`, the whole read less what the home fills itself; `{unchanged: true, read_at}`
after a pass that changed nothing; `{too_large: true, read_at}` in place of a read no frame holds; `{switched: false}`
once, where the node's `logins.yml` went while it was linked.
"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import Coroutine
from typing import Any

from sessionorc import agent_common, builtinstore, containers, link, logins, teamstore, tools
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError, log
from sessionorc.models import now_iso

# how often a linked node reads its logins again for its report (§4.2b): whether or not a tools shell is open
NODE_POLL = 60.0
# how long after a node's snapshot the home waits for a frame of its report before it drops the one it held: two passes
NODE_REPORT_WAIT = 2 * NODE_POLL


class NodeToolsMixin:
    # -- the node's half ------------------------------------------------------------------------

    def _node_bg(self, coro: Coroutine[Any, Any, Any]) -> None:
        self._node_report_task = task = asyncio.ensure_future(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _node_report_settled(self) -> None:
        """Wait until what the last write or read owes the home is sent (§4.2b *The report*, TD-2768): the full read
        after a write, the one after a join, then the report. A step that fails ends the wait, the act's reply going
        as it is; the next pass tries again."""
        while (task := self._node_report_task) is not None and not task.done():
            await asyncio.wait({task})

    def _node_hello(self) -> dict[str, Any]:
        """What else the node's `hello` says, read at each dial: whether it is switched (§4.9e). Kept, as it is the
        last the home was told: `{switched: false}` goes once when that stops being so."""
        self._node_told_switched = logins.switched()
        return {"switched": self._node_told_switched}

    def _node_relinked(self) -> None:
        """A new link, or none: the home is sent the whole read again after the next snapshot."""
        self._node_told = self._node_too_large = None

    def _node_read_kept(self, joined: bool) -> None:
        """A read or a pass was kept: a node tells its home. One that wrote a join carries the joined login's entry as
        it was before the write, so the node reads in full at once and tells that (§4.2b *The report*)."""
        if getattr(self, "mode", "home") == "node":
            self._node_bg(self._node_full_read(again=True) if joined else self._tools_tell())

    def _node_wrote(self) -> None:
        """A verb wrote `logins.yml`, which dropped the kept read: a node makes the full read at once, and is told of
        by its being kept. The verb's caller waits for none of it."""
        if getattr(self, "mode", "home") == "node":
            self._node_bg(self._node_full_read())

    async def _node_full_read(self, again: bool = False) -> None:
        async with self._tools_lock:
            if self._tools_kept is not None and not again:
                return  # a read begun since the write is kept already
            try:
                await self._tools_read_held()
            except RpcError:
                return  # logged; the next pass reads again

    def _node_pass_due(self, greet: bool = False) -> None:
        """Start the node's pass where one is due (§4.2b *The report*), from the tick: every `NODE_POLL` while the link
        is up and its snapshot acknowledged; `greet`, at that acknowledgement, at once."""
        if self.mode != "node" or self._home_mux is None or not self._snapshot_sent:
            return
        now = time.monotonic()
        if not greet and now - self._node_pass_at < NODE_POLL:
            return
        if self._node_pass_task is not None and not self._node_pass_task.done():
            if greet:  # the last link's pass still runs: this link's comes at the next tick
                self._node_pass_at = now - NODE_POLL
            return
        self._node_pass_at = now
        self._node_pass_task = asyncio.create_task(self._node_pass(greet))

    async def _node_pass(self, greet: bool = False) -> None:
        """One pass: the logins read again on the kept read's cards, whose keeping tells the home. A node not switched
        is asked that alone. A pass that fails tells nothing, so its report reads older at the home."""
        if not await asyncio.to_thread(logins.switched):
            async with self._node_tell_lock:
                await self._node_tell_unswitched()
            return
        if greet:
            await self._tools_tell()  # the read it holds, before the pass that may fail
        await self._tools_poll()

    def _node_read(self, kept: dict[str, Any]) -> dict[str, Any]:
        """The kept read as the node sends it: each login's `ended_records` counted and `moved_while_running` judged on
        its own records, and none of what the home fills — an account's `gauges`, a login's `lists`, `limited` and
        `till`."""
        cards = []
        for card in kept.get("tools") or []:
            accounts = [{k: v for k, v in a.items() if k != "gauges"} for a in card.get("accounts") or []]
            rows = [
                {
                    **{k: v for k, v in lg.items() if k not in ("lists", "till")},
                    "ended_records": self._login_ended(f"{card.get('adapter')}:{lg.get('name')}"),
                }
                for lg in (self._login_moved(str(card.get("adapter")), x) for x in card.get("logins") or [])
            ]
            cards.append({**card, "accounts": accounts, "logins": rows})
        return self._fill_unattended({**kept, "tools": cards})

    async def _tools_tell(self) -> None:
        """Send the home this node's report (§4.2b): the kept read where it differs from the last sent, `unchanged`
        where it does not, `too_large` while it fits no frame. Nothing with the link down or its snapshot not yet
        acknowledged: the next `hello` sends it again."""
        async with self._node_tell_lock:
            mux, kept = self._home_mux, self._tools_kept
            if self.mode != "node" or mux is None or not self._snapshot_sent or kept is None:
                return
            if not kept.get("switched"):
                await self._node_tell_unswitched()
                return
            read = self._node_read(kept)
            at = read.get("read_at")
            mark = json.dumps({k: v for k, v in read.items() if k != "read_at"}, sort_keys=True)
            if mark == self._node_too_large:  # still the read no frame holds: said, not tried again
                await self._node_send(mux, too_large=True, read_at=at)
                return
            if mark == self._node_told:
                await self._node_send(mux, unchanged=True, read_at=at)
                return
            # a write that timed out may still land: what the home holds is unknown until one goes
            self._node_told = None
            sent = await self._node_send(mux, read=read)
            if self._home_mux is not mux:
                return
            if sent is None:
                self._node_too_large = mark
                if await self._node_send(mux, too_large=True, read_at=at):
                    self._node_told_switched = True
            elif sent:
                self._node_told, self._node_too_large, self._node_told_switched = mark, None, True

    async def _node_tell_unswitched(self) -> None:
        """`{switched: false}`, once, where the home was last told the node is switched."""
        mux = self._home_mux
        if mux is None or not self._snapshot_sent or not self._node_told_switched:
            return
        self._node_told = self._node_too_large = None
        if await self._node_send(mux, switched=False) and self._home_mux is mux:
            self._node_told_switched = False

    async def _node_send(self, mux: link.Mux, **frame: Any) -> bool | None:
        """One frame, bounded as a record report is: True once written, None where no frame holds it. Unlike a record
        report's, a write that fails is dropped and logged and the link kept: the next pass sends again."""
        try:
            async with asyncio.timeout(agent_common.REPORT_WRITE):
                await mux.notify("tools_report", **frame)
        except link.FrameTooLarge:
            return None
        except (link.LinkError, link.LinkClosed, TimeoutError, OSError) as e:
            log.warning("this node's tools report did not reach %s: %s", self.home, e or type(e).__name__)
            return False
        return True

    # -- the home's half ------------------------------------------------------------------------

    def _node_tools_timer(self, host: str, mux: link.Mux | None = None) -> None:
        """The wait for a frame of a node's report, the link's own: started anew with `mux`, else ended."""
        timer = self._node_tools_due.pop(host, None)
        if timer is not None:
            timer.cancel()
        if mux is not None:
            loop = asyncio.get_running_loop()
            self._node_tools_due[host] = loop.call_later(NODE_REPORT_WAIT, self._node_tools_late, host, mux)

    def _node_tools_late(self, host: str, mux: link.Mux) -> None:
        self._node_tools_due.pop(host, None)
        if self._link_muxes.get(host) is mux and self._node_tools.pop(host, None) is not None:
            log.info("%s sent no tools report in %g s: the one held is dropped", host, NODE_REPORT_WAIT)

    def _node_tools_hello(self, host: str, switched: bool) -> None:
        """A node's `hello`: its held report stands, drawn *as last reported*, unless it says it is not switched."""
        self._node_tools_timer(host)
        if not switched:
            self._node_tools.pop(host, None)

    def _node_tools_drop(self, host: str) -> None:
        """The node was forgotten."""
        self._node_tools_timer(host)
        self._node_tools.pop(host, None)

    def _take_tools_report(self, host: str, params: dict[str, Any], mux: link.Mux) -> None:
        """A `tools_report` from the link's own host (§4.2b *The report*), kept in memory and never on disk. Not a
        coroutine: the link serves each frame in a task of its own, so a report is stored before anything can wait, and
        a reply that follows it on the wire never finds the old one. Every frame is stamped `passed_at`, this home's
        clock."""
        if self._link_muxes.get(host) is not mux:
            return  # a replaced or forgotten link's last frame
        at, state, held = now_iso(), self.links.get(host), self._node_tools.get(host) or {}
        read = params.get("read")
        if isinstance(read, dict):
            self._node_tools[host] = {"read": _clean(read), "passed_at": at}
        elif params.get("too_large"):
            self._node_tools[host] = {"too_large": True, "read_at": params.get("read_at"), "passed_at": at}
        elif params.get("unchanged"):
            if "read" not in held:
                return  # none is held: the next whole read, or the next `hello`, brings one
            self._node_tools[host] = {"read": {**held["read"], "read_at": params.get("read_at")}, "passed_at": at}
        elif params.get("switched") is False:
            self._node_tools[host] = {"passed_at": at}
            if state is not None:
                state["switched"] = False
            self._node_tools_timer(host)
            return
        else:
            raise link.LinkError("a tools_report carries a read, unchanged, too_large or switched: false")
        self._node_tools_timer(host)
        if state is not None:
            state["switched"] = True  # only a switched node sends a report
        self._node_holds_cured(host)

    def _node_holds_cured(self, host: str) -> None:
        """A pass of a node's report, changed or not, ends the holds it cures (§4.9d *A team on a node*, TD-2769): the
        home then asks the node again, so at most once a pass where the node and its report disagree."""
        held = self._node_tools.get(host) or {}
        if "read" not in held or not teamstore.NODE_HOLDS.on(host):
            return
        for owner in teamstore.drop_cured_holds(settings_mod.read() or {}, host, held["read"], held["passed_at"]):
            log.info("%s: %s reports a login that offers the model it refused, so it is asked again", owner, host)

    def _login_lists_on(self, host: str) -> dict[str, dict[str, Any]] | None:
        """Each login the home's lists for `host` name (`builtinstore.login_lists`). None at a node, which cannot read
        them, and where the settings file is there and cannot be read, so the page draws no line rather than a false
        *in no team's list*."""
        doc = settings_mod.read() if self.mode == "home" else None
        if doc is None and (self.mode != "home" or settings_mod.settings_file().exists()):
            return None
        return builtinstore.login_lists(doc or {}, host, self.host)

    def _node_accounts(self) -> dict[str, dict[str, Any]]:
        """The accounts the held reports draw, by key: `{billing, prices, nodes}` (§6 *One billing*). An account a
        node's report names is one this home has seen, whether or not a session has run there under it, so its gauge's
        keep back can be saved. `billing` is the first reporting node's by name, as the page draws the account in that
        node's part; `prices` the first its logins carry."""
        out: dict[str, dict[str, Any]] = {}
        for host in sorted(self._node_tools, key=str.casefold):
            for card in (self._node_tools[host].get("read") or {}).get("tools") or []:
                for acct in card.get("accounts") or []:
                    bill = "metered" if acct.get("billing") == "metered" else "subscription"
                    seen = out.setdefault(str(acct["key"]), {"billing": bill, "prices": None, "nodes": []})
                    seen["nodes"].append(host)
                for lg in card.get("logins") or []:
                    seen, prices = out.get(str(lg.get("account"))), (lg.get("settings") or {}).get("prices")
                    if seen is not None and seen["prices"] is None and isinstance(prices, dict):
                        seen["prices"] = prices
        return out

    def _node_tools_held(self, host: str) -> dict[str, Any]:
        """What the home holds of a node's report, less the read: `{host, link, passed_at}`, with `too_large`, or
        `reported: false`, where there is no read (`tools.unreported` gives either's words)."""
        if not self._registered_node(host):
            raise RpcError(f"unknown host {host}: not under `nodes:` in {self.host}'s hosts.yml")
        state = self.links.get(host) or {"up": False, "since": None, "why": "not connected since the home started"}
        held = self._node_tools.get(host) or {}
        about = {"host": host, "link": {k: state.get(k) for k in ("up", "since", "why")}}
        if held:
            about["passed_at"] = held["passed_at"]
        if held.get("too_large"):
            return {**about, "too_large": True}
        if "read" not in held:
            return {**about, "reported": False, **({"switched": False} if state.get("switched") is False else {})}
        return about

    async def _route_login_act(self, method: str, params: dict[str, Any], caller: Any, host: str) -> Any:
        """One of the eight acts on a node's logins, sent to the node (§4.2b *A change is sent to the node*, TD-2768):
        refused here before anything crosses to a caller that is not the person, while no report of the node is held,
        and, a Forget, while a home's list names the login for that node. The node makes the write and sends its
        report before it replies, so the report held is the new one when this answers; Check again's answer is the
        home's own read of it."""
        agent_common.person_only(caller, *agent_common.LOGIN_ACTS[method], self._graph())
        if self.mode != "home":
            raise RpcError(f"{self.host} is a node of {self.home}: it changes its own logins alone, ask at the home")
        if why := tools.unreported(self._node_tools_held(host)):
            raise RpcError(why)
        if method == "login_forget" and (held := self._login_listed_on(str(params.get("login") or ""), host)):
            raise RpcError(f"{params.get('login')} cannot be forgotten while {', '.join(sorted(set(held)))} use it")
        if method == "login_add":
            params = {**params, "shell": False}  # a tools shell is a pane on its host: the home opens none on a node
            name = str(params.get("name") or "").strip()
            if not params.get("path") and logins.valid_name(name) and host in containers.container_nodes():
                # only `/shiftlead` outlives `ao host rebuild`: the folder provisioning gives a login (§4.4a)
                params["path"] = f"{containers.INSIDE_PROFILES}/{name}"
        got = await self._route_act(method, params, caller, host)
        return await self._node_tools_read(host) if method == "tools_check" else got

    async def _node_tools_read(self, host: str) -> dict[str, Any]:
        """`tools {host}` for a node (§4.2b *The home's read of a node*): its last report, with the home's gauges,
        `limited` and lists, the director's among them where its record on that node lists the login; else what stands
        in a report's place (`tools.unreported` gives its words)."""
        if self.mode != "home":
            raise RpcError(f"{self.host} is a node of {self.home}: it reads its own tools alone, ask at the home")
        about = self._node_tools_held(host)
        if tools.unreported(about):
            return about
        held = self._node_tools[host]
        lists = self._login_lists_on(host)
        if lists is not None:
            for lk in self._director_logins(self.remote.get(host, {}).values()):
                lists.setdefault(lk, {"teams": [], "sets": []})["director"] = True
        return {**await self._tools_fill(held["read"], lists), **about}


def _clean(read: dict[str, Any]) -> dict[str, Any]:
    """A node's read with the shape the home's readers take: a card, an account or a login that is none is left out, so
    a node on another build costs its own section a row and never the home's page."""

    def rows(v: Any, key: str) -> list[dict[str, Any]]:
        return [r for r in v if isinstance(r, dict) and r.get(key)] if isinstance(v, list) else []

    out = copy.copy(read)
    for part in ("tools", "not_ready"):
        out[part] = [
            {**c, "accounts": rows(c.get("accounts"), "key"), "logins": rows(c.get("logins"), "name")}
            | {"found": rows(c.get("found"), "folder")}
            for c in rows(read.get(part), "adapter")
        ]
    out["switched"] = True
    # what its logins are on (§4.2b *A read says what its logins are on*, TD-3214): a report from a host agent before
    # it carries none, and the home reads it as unsaid
    held = read.get("held")
    out.pop("held", None)
    if isinstance(held, dict):
        out["held"] = {str(k): str(v) for k, v in held.items() if isinstance(k, str) and isinstance(v, str) and v}
    return out
