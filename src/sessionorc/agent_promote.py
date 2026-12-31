"""The promote's policy at the home (design §6 *Promote*, TD-132 slice 1): the three readings of every
registered checkout whose `.shiftlead.yml` carries `promote:`, kept as `promotes` on `host`; a run in
flight concluded from `check`; under `auto: true` a run started once main has settled. A mixin
`HostAgent` inherits; the file and subprocess work is `sessionorc.promote`'s, in a thread.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import agent_common, hosts, installread, mail
from sessionorc import promote as promote_mod
from sessionorc import seams as seams_mod
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError, log
from sessionorc.agent_homes import HOMES
from sessionorc.agent_stage import home_call
from sessionorc.models import PERSON

LIVE_ASK_WAIT = 30.0  # seconds the survey's thread waits to hear who does the shared work (§4.4c)


class PromoteMixin:
    async def _refresh_promotes(self) -> None:  # noqa: C901 — TD-3728
        """One pass, detached from the tick as the repo facts are (`gh` and `git fetch` talk to the
        network, and a `check` may take seconds): the full readings every `PROMOTE_EVERY`, and
        `check` alone every `PROMOTE_WATCH` while a run is in flight. Each *promoted …* line goes to
        the person inbox as a `system` note (FYI, uncounted, §4.10). The home's own install is read first, on a
        clock of its own."""
        await self._refresh_install()
        try:
            now_m = time.monotonic()
            full = now_m - self._promote_read_at >= promote_mod.PROMOTE_EVERY
            watching = any(r.get("inflight") for r in self._promotes.values())
            if not full and not (watching and now_m - self._promote_watch_at >= promote_mod.PROMOTE_WATCH):
                return
            self._promote_watch_at = now_m
            roots = hosts.local_host().repos()
            auto, pull_on = await asyncio.to_thread(self._promote_auto), await asyncio.to_thread(self._pull_on)
            # an unserved repo is pulled and read, and promoted by nobody's pass (§5 *The seams*, TD-1011)
            auto.update({Path(r).name: False for r in roots if seams_mod.unserved(self._repos.get(str(r)))})
            async with self._promote_lock:  # a press and the pass never start two runs of one repo
                fetched = None
                if full:  # the pull rides the full readings' cadence and fetches for them (§6 *Pull*)
                    occupied = {str(r): await asyncio.to_thread(self._pull_occupant_or_unread, r) for r in roots}
                    self._pulls, fetched = await asyncio.to_thread(
                        promote_mod.pulls, roots, pull_on, occupied, datetime.now(UTC)
                    )
                readings, notes, bad, moved, stale_told = await asyncio.to_thread(
                    promote_mod.survey,
                    roots,
                    dict(self._promotes),
                    full,
                    auto,
                    datetime.now(UTC),
                    fetched,
                    emit=self._witness_precheck_soon,
                    live_ref_leave=self._live_ref_leave(),
                    promoter=self._promoter(),
                )
            if full:
                self._promote_read_at = time.monotonic()  # after the read: one that raised is retried next tick
            for root, why in bad.items():
                if self._promote_bad.get(root) != why:
                    log.warning("promote: skipping %s: %s", root, why)
            self._promote_bad = bad
            self._live_ref_moved(moved)
            self._promotes = readings
            self._promotes_read = True
            for text, key in notes:
                log.info("promote: %s", text)
                self._system_note(PERSON, text, fold=key)
            # a standing wait wakes the row once: a snooze taken before was taken on a wait of minutes, and
            # `stale.json`'s `woken` says it was dropped (§6 *A wait that stands is told*, TD-2314)
            woke = [k for repo in stale_told if (k := f"promote:{repo}|promote") in self.attention_snoozed]
            for key in woke:
                del self.attention_snoozed[key]
            if woke:
                self.attention_store.save(self.trail, self.attention_snoozed)
            # the sync pass rides the full readings' cadence, as a task of its own: a check, a gate and a merge
            # take minutes, and the promote's watch never waits on them (§6 *Sync*, TD-685)
            if full and (self._sync_task is None or self._sync_task.done()):
                self._sync_task = asyncio.create_task(self._sync_pass())
        except Exception:  # noqa: BLE001 — a detached task: log it, and the next tick tries again
            log.exception("the promote pass failed")

    async def _refresh_install(self) -> None:
        """`host.install` (§6 *The live copy is read as installed*, TD-3346): at the start and every `PROMOTE_EVERY`,
        so the two readings that make *not as built* stand are a cadence apart; while a promote is in flight none is
        taken, and the next tick asks again. A read that fails keeps the last value."""
        now_m = time.monotonic()
        if now_m - self._install_read_at < promote_mod.PROMOTE_EVERY:
            return
        try:
            got, taken = await asyncio.to_thread(installread.read, self._install, hosts.local_host().repos())
            if not taken:
                return
            self._install, self._install_bad = got, ""
            self._install_read_at = now_m
            self._note_install()
        except Exception as e:  # noqa: BLE001 — the promote's pass goes on whatever this read does
            self._install_read_at = now_m
            if self._install_bad != repr(e):
                log.warning("the live copy's install could not be read: %r", e)
            self._install_bad = repr(e)

    def _live_ref_leave(self) -> Callable[[str], tuple[bool, str | None]]:
        """What the survey's thread asks before it keeps a root's `promote/live` (§4.4c *Work that belongs to no
        team*): whether this home does the shared work, asked of the home's loop, and when another gave it that work."""
        loop = asyncio.get_running_loop()

        async def ask(root: str) -> tuple[bool, str | None]:
            if await self._does_shared_work(root) is not True:  # type: ignore[attr-defined]
                return False, None
            branch, me = self._homes_predicate(Path(root).name)  # type: ignore[attr-defined]
            shared = (branch.shared if branch is not None else None) or {}
            moved = shared.get("home") == me and shared.get("by") != "start"
            return True, str(shared["at"]) if moved and shared.get("at") else None

        def leave(root: str) -> tuple[bool, str | None]:
            try:
                return asyncio.run_coroutine_threadsafe(ask(root), loop).result(LIVE_ASK_WAIT)
            except Exception:  # noqa: BLE001 — a slow origin is no leave to begin, and never the survey's failure
                log.warning(
                    "who does the shared work of %s was not answered: its live ref is left", root, exc_info=True
                )
                return False, None

        return leave

    async def _promoter_asked(self, root: str) -> dict[str, Any] | None:
        """Whether this home promotes `root`, over a tip asked of origin now (§4.4c): `homes.promoter_asked`'s answer,
        None where origin or the branch could not be asked. A foreign mark or a higher `format` found by the ask runs
        the homes' step, which begins the wait or the standing aside."""
        repo = Path(root).name
        try:
            got = await self._homes(root, "promoter", repo=repo)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 — a branch not read is no leave to start; a press goes by the last reading
            log.warning("who promotes %s could not be asked", root, exc_info=True)
            return None
        if got["check"]:
            await self._homes_step(root)  # type: ignore[attr-defined]
        return got

    def _promoter_last(self, root: str) -> tuple[str | None, str, bool]:
        """`homes.promoter` by the last homes' step's reading, asking origin nothing: `(elsewhere, refusal, named)`."""
        repo = Path(root).name
        branch, me = self._homes_predicate(repo)  # type: ignore[attr-defined]
        held = self._homes_held_now(repo)  # type: ignore[attr-defined]
        if branch is None and not held:
            return None, "", False
        return home_call(HOMES).call(
            "promoter_last", root=root, me={"id": me, "name": ""}, state={}, save=None,
            repo=repo, branch=branch, held=held,
        )  # fmt: skip

    def _promoter(self) -> Callable[[str, bool], tuple[str | None, str, bool] | None]:
        """The survey's `promoter`, asked from its thread: by the last reading, or with `ask` of the home's loop over
        origin's tip."""
        loop = asyncio.get_running_loop()

        def whose(root: str, ask: bool) -> tuple[str | None, str, bool] | None:
            if not ask:
                return self._promoter_last(root)
            try:
                got = asyncio.run_coroutine_threadsafe(self._promoter_asked(root), loop).result(LIVE_ASK_WAIT)
            except Exception:  # noqa: BLE001 — a slow origin is no leave to start, and never the survey's failure
                log.warning("who promotes %s was not answered: nothing is started", root, exc_info=True)
                return None
            return None if got is None else (got["elsewhere"], got["refused"], got["named"])

        return whose

    async def _promote_ours(self, root: str, r: dict[str, Any]) -> None:
        """A press's refusal where another home promotes the repo, or this one is held back (§4.4c *One for all*):
        asked of origin, and where that cannot be asked, the last reading, since a rollback may be wanted while the
        code host is down."""
        if r.get("each_home"):
            return
        got = await self._promoter_asked(root)
        refused = got["refused"] if got is not None else self._promoter_last(root)[1]
        if refused:
            raise RpcError(refused)

    def _note_install(self) -> None:
        """The person's one note while the install reads *not as built*, per `url` and reading: what was told is kept
        in the host record, so a restart tells nothing twice, and goes once it reads *as built*."""
        told = self._host_rec.get("install_told")
        if installread.broken(self._install):
            key = {"why": self._install["why"], "url": self._install["url"]}
            if told == key:
                return
            text = installread.line(self._install)
            log.warning("%s", text)
            self._system_note(PERSON, text, fold="install")
            self._host_rec["install_told"] = key
        elif told is not None and self._install and self._install["state"] == installread.AS_BUILT:
            del self._host_rec["install_told"]
        else:
            return
        self.host_store.save(self._host_rec)

    @staticmethod
    def _promote_stale(name: str, r: dict[str, Any]) -> dict[str, Any] | None:
        """A press's reading's `stale` (§6 *A wait that stands is told*): computed from the reading once its
        `auto` is set, from `stale.json`'s `waiting` read, never written."""
        return promote_mod.stale_of(r, promote_mod.read_stale(name).get("waiting"), datetime.now(UTC))

    def _live_ref_moved(self, roots: list[str]) -> None:
        """A repo whose `promote/live` push landed, or whose adoption changed the lease (§6 *The live ref*,
        TD-1437): its gates are due for a sweep on the next tick past the start's quiet time — its last-swept day
        cleared, or, while its sweep runs, kept in `_resweep` and cleared when that run ends."""
        for root in roots:
            if root in self._sweeping:
                self._resweep.add(root)
            elif not self._swept_in_half(root):  # type: ignore[attr-defined] — no second reading of its log (§4.4c)
                self._swept_on.pop(root, None)

    @staticmethod
    def _promote_auto() -> dict[str, bool]:
        """`repos.<repo>.promote.auto` from `settings.yml`; a repo absent promotes by hand."""
        repos = settings_mod.repos(settings_mod.load())
        return {name: bool((v.get("promote") or {}).get("auto")) for name, v in repos.items()}

    def _pull_occupant_or_unread(self, root: str) -> str | None:
        """`pull_occupant`, a read that raises taken as unreadable — the pull waits on that root and
        the pass goes on over the others (review of PR #917)."""
        try:
            return self.pull_occupant(Path(root))
        except Exception:  # noqa: BLE001
            log.exception("pull: the occupants of %s could not be read", root)
            return ""

    @staticmethod
    def _pull_on() -> dict[str, bool]:
        """`repos.<repo>.pull` from `settings.yml`; a repo absent is pulled (§6 *Pull*: Paul's rule is the default)."""
        repos = settings_mod.repos(settings_mod.load())
        return {name: bool(v.get("pull", True)) for name, v in repos.items()}

    def _pulls_view(self) -> dict[str, Any]:
        """`pulls` on `host`: `{<repo>: {at, outcome, why, from, to, commits, occupant}}` (§6 *Pull*)."""
        return {name: dict(r) for name, r in sorted(self._pulls.items())}

    def _promotes_view(self) -> dict[str, Any]:
        """`promotes` on `host`: `{<repo>: {live, main, ahead, checks, auto, inflight, failed, at, …}}`."""
        return {name: dict(r) for name, r in sorted(self._promotes.items())}

    def _promote_root(self, repo: str) -> str:
        """The registered checkout `repo` names — its name or its path — or the refusal."""
        roots = hosts.local_host().repos()
        found = [r for r in roots if repo in (Path(r).name, r) or Path(r).resolve() == Path(repo).resolve()]
        if not found:
            raise RpcError(f"no registered repo is {repo!r} (the home's repos registry lists {len(roots)})")
        return found[0]

    def _promote_person(self, method: str, caller: Any) -> None:
        agent_common.person_only(caller, f"run {method}", "§6 *Promote*", self._graph())
        if self.mode != "home":
            raise RpcError(f"{method} runs at the home (design §6 Promote): this host is a node")

    async def rpc_promote(
        self, repo: str = "", sha: str = "", back: bool = False, green: bool = False, caller: Any = None
    ) -> dict[str, Any]:
        """The press (design §6 *Promote*, §4.7 `ao promote`, TD-132 slice 2): a person's own, refused
        to a session as `set_settings` is. Takes a fresh reading of the repo, refuses — naming it —
        on precondition (1) (main's head read; the checkout is not asked, TD-2314) or (3) (a run in
        flight; a failure never refuses it, and the start clears it, TD-1554), and goes on through (2), the checks,
        with what they
        read in the reply: the press is the person's word. Live at main's head is *nothing to promote* only
        when a run finished there and no failure blocks it; else the press runs it again (§6 *A copy
        installed by hand*). Starts main's head's `run` detached in a worktree at it (a tree that cannot be
        made is refused in words, no intent left) and returns `{repo, sha, kind, from, started, log,
        checks, checks_why}`; the outcome is `check`'s on a later tick (§6), as it is for `auto`.

        With `green` it is the **newest green commit's** press (§6 *The newest green commit*, TD-2405): a
        forward promote of `sha` (the commit the page showed) or, with none, of the fresh reading's `green`
        (`_green_press`). With `sha` or `back` it is a **rollback** (§6 *A rollback*, TD-226): the commit resolved
        after the fetch (hex only, one commit, on main, not live already where a run finished at it), or
        `back`'s — `from` in `last.json`, refused under a hold; `run` started in a detached worktree at it,
        so neither (1) nor a failure standing refuses it, and the checks it reports are that commit's."""
        self._promote_person("promote", caller)
        by = "person" if mail.is_person(caller) else str(caller)  # a person's own shell is named (§4.8, TD-580)
        if (sha or green) and back:
            raise RpcError("promote takes --sha or --back, not both")
        root = self._promote_root(repo)
        name = Path(root).name
        # the home runs no promote of an unserved repo, a press or a rollback (§5 *The seams*, TD-1011)
        if lacks := seams_mod.unserved(self._repos.get(str(root))):
            raise RpcError(f"{name} is {lacks[0]}; the home promotes nothing of it until it is cured")
        if green:
            return await self._green_press(root, name, (sha or "").strip().lower(), by)
        if sha or back:
            return await self._rollback(repo, sha, back, by)
        async with self._promote_lock:
            r = await self._fresh_reading(root, name)
            await self._promote_ours(root, r)
            return await self._press_main(root, name, r, by)

    async def _fresh_reading(self, root: str, name: str) -> dict[str, Any]:
        """A press's fresh survey of one repo, under the promote lock: notes it concluded filed, the reading's
        `auto`, `acts`, `stale` and `green` set from it, and kept as the held one, so the Inbox row a refusal leaves
        standing reads what was just read."""
        readings, notes, bad, moved, _ = await asyncio.to_thread(
            promote_mod.survey,
            [root],
            {},
            True,
            {},
            datetime.now(UTC),
            press=True,
            live_ref_leave=self._live_ref_leave(),
            promoter=self._promoter(),
        )
        self._live_ref_moved(moved)
        # a run that reached its commit just now is concluded by this reading: its note is filed
        # here, or the person inbox would never hear of that promote (techlead's read of #666)
        for text, key in notes:
            log.info("promote: %s", text)
            self._system_note(PERSON, text, fold=key)
        if root in bad:
            raise RpcError(bad[root])
        r = readings.get(name)
        if r is None:
            raise RpcError(f"{root} has no promote: block in its .shiftlead.yml (design §5): nothing to press")
        r["auto"] = self._promotes.get(name, {}).get("auto", False)
        r["acts"] = promote_mod.acts(r, datetime.now(UTC))  # the row a refusal leaves reads `auto`'s clock too
        r["stale"] = await asyncio.to_thread(self._promote_stale, name, r)  # and its standing wait (TD-2314)
        r["green"] = await asyncio.to_thread(promote_mod.green_of, r, promote_mod.read_green(name))  # TD-2405
        self._promotes[name] = r
        return r

    def _started(self, r: dict[str, Any]) -> None:
        """What every start leaves on the held reading: no standing wait, no `green` (a run in flight serves none),
        `unmet` again, and the watch on the next tick."""
        r["by_hand"] = False
        r["stale"], r["green"] = None, None  # a run started: the wait ended (§6 *A wait that stands is told*)
        u = promote_mod.unmet(r)
        r["unmet"] = {"name": u[0], "text": u[1]} if u else None
        self._promote_watch_at = float("-inf")  # the watch starts on the next tick

    async def _press_main(self, root: str, name: str, r: dict[str, Any], by: str) -> dict[str, Any]:
        """The plain press's body on a fresh reading, under the promote lock: main's head."""
        if (u := promote_mod.unmet(r, press=True)) is not None:
            raise RpcError(f"promote {name} refused — {u[1]} (design §6 Promote, precondition: {u[0]})")
        if r.get("live") == r["main"] and not r.get("live_why"):
            done = await asyncio.to_thread(promote_mod.finished, name, r["main"])
            if done and promote_mod.blocks_of(r.get("failed")) != r["main"]:
                raise RpcError(f"{name}: live is main's head {r['main'][:7]} already — nothing to promote")
        frm = None if r.get("live_why") else r.get("live")
        try:  # `run` is read from the tree `start` makes at main's head (§6 *How it reaches `run`*, TD-2314)
            r["inflight"] = await asyncio.to_thread(
                promote_mod.start, root, name, r["main"], None, by, r.get("ahead"), "promote", frm, None,
                r["main"],
            )  # fmt: skip
        except (ValueError, OSError) as e:  # §6 *A tree that cannot be made*: refused in words, no intent left
            raise RpcError(f"promote {name} failed to start — {e}") from None
        r["failed"] = None  # the start cleared it (§6 *Promote*, TD-1554)
        self._started(r)
        log.info("promote: %s pressed by %s at %s", name, by, r["main"][:12])
        return {
            "repo": name,
            "sha": r["main"],
            "kind": "promote",
            "from": frm,
            "started": r["inflight"]["at"],
            "log": r["inflight"]["log"],
            "checks": r.get("checks"),
            "checks_why": r.get("checks_why"),
        }

    async def _green_press(self, root: str, name: str, sha: str, by: str) -> dict[str, Any]:
        """`promote` with `green` (§6 *The newest green commit*, TD-2405): a forward promote of `sha`, or of the
        fresh reading's `green` where none is given — never a rollback (no `resolve`, no main's `run`, no hold).
        On a fresh survey, refused in this order: a `sha` that is main's head takes the plain press's branch;
        (1) and (3); a hold; live unread; no `green` (with no `sha`); the commit not in `pending`; its checks, read
        again by the precheck rule, not passed; a start that raises. The start keeps a failure at another commit."""
        async with self._promote_lock:
            r = await self._fresh_reading(root, name)
            await self._promote_ours(root, r)
            if sha and sha == r.get("main"):  # never the page's: the plain press, with all its tests
                return await self._press_main(root, name, r, by)
            if (u := promote_mod.unmet(r, press=True)) is not None:
                raise RpcError(f"promote {name} refused — {u[1]} (design §6 Promote, precondition: {u[0]})")
            if h := r.get("held"):
                raise RpcError(
                    f"promote {name} --green refused — live was rolled back to {str(h.get('sha') or '')[:7]}: "
                    "promote main's head, which ends the hold, or roll back with --sha (design §6 The hold)"
                )
            if not r.get("live") or r.get("live_why"):
                raise RpcError(f"promote {name} --green refused — live unknown — {r.get('live_why') or 'not read'}")
            if not sha:
                g = r.get("green")
                if not g:
                    why = (
                        "main's head is green — ao promote"
                        if r.get("checks") == "green"
                        else "no commit of main ahead of live has passed its precheck"
                    )
                    raise RpcError(f"promote {name} --green refused — {why}")
                sha = str(g["sha"])
            if not any(isinstance(c, dict) and c.get("sha") == sha for c in r.get("pending") or []):
                raise RpcError(f"promote {name} --green refused — {sha[:7]} is not ahead of live")
            checks, why, _, pre = await asyncio.to_thread(promote_mod.read_checks, root, sha, False, True)
            if not promote_mod.passed(checks, pre):
                verdict = f"{checks}: {why}" if why else str(checks)
                raise RpcError(f"promote {name} --green refused — checks on {sha[:7]} are {verdict}")
            frm = r["live"]
            n = await asyncio.to_thread(promote_mod.ahead, root, frm, sha)
            try:  # `run` from the tree at that commit, as a plain press's (§6 *It is a promote, not a rollback*)
                r["inflight"] = await asyncio.to_thread(
                    promote_mod.start, root, name, sha, None, by, n, "promote", frm, None, None, True
                )
            except (ValueError, OSError) as e:
                raise RpcError(f"promote {name} failed to start — {e}") from None
            r["failed"] = await asyncio.to_thread(promote_mod.failed, name)  # one at another commit stands
            self._started(r)
            behind = await asyncio.to_thread(promote_mod.ahead, root, sha, r["main"])
        log.info("promote: %s pressed green by %s at %s, %s behind main", name, by, sha[:12], behind)
        return {
            "repo": name,
            "sha": sha,
            "kind": "promote",
            "from": frm,
            "started": r["inflight"]["at"],
            "log": r["inflight"]["log"],
            "checks": checks,
            "checks_why": why or None,
            "green": True,
            "behind": behind,
        }

    async def _rollback(self, repo: str, sha: str, back: bool, by: str) -> dict[str, Any]:  # noqa: C901 — TD-3728
        """`promote` with a commit (§6 *A rollback*): the refusals in §6's order, each naming its
        reason, then `run` in the detached worktree. The hold is written when it concludes."""
        root = self._promote_root(repo)
        name = Path(root).name
        async with self._promote_lock:
            readings, notes, bad, moved, _ = await asyncio.to_thread(
                promote_mod.survey,
                [root],
                {},
                True,
                {},
                datetime.now(UTC),
                press=True,
                live_ref_leave=self._live_ref_leave(),
                promoter=self._promoter(),
            )
            self._live_ref_moved(moved)
            for text, key in notes:
                log.info("promote: %s", text)
                self._system_note(PERSON, text, fold=key)
            if root in bad:
                raise RpcError(bad[root])
            r = readings.get(name)
            if r is None:
                raise RpcError(f"{root} has no promote: block in its .shiftlead.yml (design §5): nothing to press")
            r["auto"] = self._promotes.get(name, {}).get("auto", False)
            r["stale"] = await asyncio.to_thread(self._promote_stale, name, r)  # a refusal keeps it (TD-2314)
            self._promotes[name] = r
            await self._promote_ours(root, r)
            if back:
                if r.get("held"):
                    raise RpcError(
                        f"promote {name} --back refused — a rollback's hold stands: the last promote was the rollback "
                        "itself; name the commit with --sha, or promote main (design §6 A rollback)"
                    )
                last = await asyncio.to_thread(promote_mod.last, name)
                if not last:
                    raise RpcError(f"promote {name} --back refused — no promote of {name} has concluded here yet")
                if not last.get("from"):
                    raise RpcError(
                        f"promote {name} --back refused — what was live before {str(last.get('sha'))[:7]} "
                        "was never read"
                    )
                sha = str(last["from"])
            full, why = await asyncio.to_thread(promote_mod.resolve, root, sha)
            if not full:
                raise RpcError(f"promote {name} --sha refused — {why} (design §6 A rollback)")
            live = r.get("live") == full and not r.get("live_why")
            if live and await asyncio.to_thread(promote_mod.finished, name, full):  # a hand install's is taken
                raise RpcError(f"promote {name} --sha refused — {full[:7]} is live already")
            if full == r.get("main"):  # the plain press is the path to main's head (review of #757)
                raise RpcError(
                    f"promote {name} --sha refused — {full[:7]} is main's head: that is the plain press, ao promote"
                )
            if (u := promote_mod.unmet(r, press=True, kind="rollback")) is not None:
                raise RpcError(f"promote {name} --sha refused — {u[1]} (design §6 A rollback, precondition: {u[0]})")
            checks, checks_why, _, _ = await asyncio.to_thread(promote_mod.read_checks, root, full, False)
            block = await asyncio.to_thread(promote_mod.block, root, r.get("main"))  # main's head's `run`
            if block is None:
                raise RpcError(f"{name}: main's head has no promote: block (design §5): nothing to run")
            frm = None if r.get("live_why") else r.get("live")
            try:
                r["inflight"] = await asyncio.to_thread(
                    promote_mod.start, root, name, full, block["run"], by, None, "rollback", frm, None, r.get("main")
                )
            except (ValueError, OSError) as e:
                raise RpcError(f"promote {name} --sha failed to start — {e}") from None
            r["failed"], r["by_hand"] = None, False  # the start cleared it (§6 *Promote*, TD-1554)
            r["stale"], r["green"] = None, None  # a run started: the wait ended, and no green is served in flight
            u = promote_mod.unmet(r)
            r["unmet"] = {"name": u[0], "text": u[1]} if u else None
            self._promote_watch_at = float("-inf")
        log.info("promote: %s rolled back by the person to %s from %s", name, full[:12], str(frm)[:12])
        return {
            "repo": name,
            "sha": full,
            "kind": "rollback",
            "from": frm,
            "started": r["inflight"]["at"],
            "log": r["inflight"]["log"],
            "checks": checks,
            "checks_why": checks_why or None,
        }
