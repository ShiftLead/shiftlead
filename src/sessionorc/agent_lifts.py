"""The home lands the gate sweep's lifts (design §4.4 *The sweep's lifts land together*, TD-3509, built by
TD-3632), in the Sync policy's pass, whether or not that policy is on for the repo. The sweep writes a pass's lifts in
one PR on `lifts/<time>` and hands the home its entry, kept in the repo's reading under `lifts`, by branch:
`{head, at, verdict, why, tries}`, `again` on one written in another's place, `ended` once the pass that wrote it
has ended and `closed` once a *rewritten* one is closed. A PR is the home's to land only while it is the org's own,
exactly as the home wrote it (its branch in `lifts`, its head that entry's), and in nobody's hands; the home
prechecks it, runs the merge gate on it and merges it, with no session and no model, and judges each head once. A
mixin `HostAgent` inherits; the state it reads is the agent's."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import cadence, gatesweep, hosts, reports, witness, workorders
from sessionorc import promote as promote_mod
from sessionorc import seams as seams_mod
from sessionorc import sync as sync_mod
from sessionorc.agent_common import ORPHAN_AFTER, log
from sessionorc.agent_stage import LIFTS_MERGE, home_call
from sessionorc.instants import instant
from sessionorc.models import now_iso

SAVE_TIMEOUT = 60.0  # the sweep's thread waits on the loop this long for its entry to be saved, else pushes nothing


class LiftsMixin:
    async def _lift_put(self, root: str, branch: str, **changes: Any) -> dict[str, Any] | None:
        """The repo reading's entry for `branch` with `changes`, saved and pushed; the entry, or None where the
        repo has left the registry."""
        if (cur := self._repos.get(root)) is None:
            return None
        lifts = dict(cur.get("lifts") or {})
        entry = {**(lifts.get(branch) or {}), **changes}
        if lifts.get(branch) == entry:
            return entry
        lifts[branch] = entry
        await self._lifts_set(root, lifts)
        return entry

    async def _lift_new(self, root: str, branch: str, entry: dict[str, Any]) -> bool:
        """A head just written: its entry whole, in place of any the branch's name held before."""
        if (cur := self._repos.get(root)) is None:
            return False
        await self._lifts_set(root, {**(cur.get("lifts") or {}), branch: entry})
        return True

    async def _lift_drop(self, root: str, branch: str) -> bool:
        """The entry of a branch name the push gave up to another home's (§4.4c): never this home's to land."""
        if (cur := self._repos.get(root)) is None:
            return False
        await self._lifts_set(root, {b: e for b, e in (cur.get("lifts") or {}).items() if b != branch})
        return True

    async def _lifts_set(self, root: str, lifts: dict[str, Any]) -> None:
        if (cur := self._repos.get(root)) is None or lifts == (cur.get("lifts") or {}):
            return
        self._repos[root] = {**cur, "lifts": lifts}
        self.repos_store.save(self._repos)
        await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def _lift_saver(self, root: str, again: bool) -> Callable[[str, dict[str, Any] | None], None]:
        """What the sweep's thread is handed to save a head's entry before its push (§4.4 *The home keeps an entry
        for each one it writes*): the save is the loop's, and is waited on; one that fails raises, so nothing is
        pushed that the home would not know."""
        loop = asyncio.get_running_loop()

        def save(branch: str, entry: dict[str, Any] | None) -> None:
            if entry is None:
                call = self._lift_drop(root, branch)
            else:
                call = self._lift_new(root, branch, {**entry, "again": True} if again else entry)
            done = asyncio.run_coroutine_threadsafe(call, loop)
            if not done.result(SAVE_TIMEOUT):
                raise gatesweep.SweepError("the repo left the registry: its lifts were not saved")

        return save

    async def _lift_sweep_args(self, root: str, again: bool) -> dict[str, Any]:
        """What the sweep needs of the home for its lifts: the login and hand-overs that say whose an open PR is,
        and the saver of the head it writes."""
        remote = str((self._repos.get(root) or {}).get("remote") or "") or await asyncio.to_thread(
            reports.git_origin, root
        )
        login = await asyncio.to_thread(self._home_login, remote)
        return {"login": login, "handed": set(self._handed(root, remote)), "save": self._lift_saver(root, again)}

    def _lift_closed(self, root: str) -> set[str]:
        """The *rewritten* entries already closed, read as a sweep of `root` begins: the ones that pass follows."""
        lifts = (self._repos.get(root) or {}).get("lifts") or {}
        return {b for b, e in lifts.items() if e.get("verdict") == "rewritten" and e.get("closed")}

    async def _lift_pass_ended(self, root: str, followed: set[str]) -> None:
        """A sweep of `root` ended: each entry it wrote is stamped `ended`, and the `followed` ones go
        (`_lift_closed` as it began; none where it gave no reading). One closed while it ran waits for the next."""
        lifts = (self._repos.get(root) or {}).get("lifts") or {}
        at = datetime.now(UTC).isoformat()
        out = {
            b: {**e, "ended": e.get("ended") or at}
            for b, e in lifts.items()
            if not (b in followed and e.get("verdict") == "rewritten" and e.get("closed"))
        }
        await self._lifts_set(root, out)

    async def _lifts_prune(self, root: str, prs_r: dict[str, Any]) -> None:
        """An entry goes once a reading of the open PRs taken after its pass ended has none on its branch; one
        whose pass died with an earlier host agent ended when this one first looked. A *rewritten* one stays until
        the pass that follows it has ended."""
        since = self._lifts_looked = getattr(self, "_lifts_looked", None) or datetime.now(UTC)
        read = instant(prs_r.get("at"))
        if root in self._sweeping or read is None:
            return
        open_ = {str(p.get("branch")) for p in prs_r.get("open") or () if isinstance(p, dict)}
        lifts = (self._repos.get(root) or {}).get("lifts") or {}
        out = {}
        for branch, e in lifts.items():
            ended = instant(e.get("ended")) or since
            if branch in open_ or e.get("verdict") == "rewritten" or read <= ended:
                out[branch] = e
        await self._lifts_set(root, out)

    async def _lifts_repo(self, root: str) -> None:  # noqa: C901 — TD-3722
        """One repo's landing pass (§4.4 *The home lands it*)."""
        reading = self._repos.get(root) or {}
        prs_r = reading.get("prs") or {}
        if not reading.get("lifts") or prs_r.get("error"):
            return  # a head with no entry is never the home's, and an outage is never zero PRs
        await self._lifts_prune(root, prs_r)
        if seams_mod.unserved(reading):  # nothing passed over: its pull requests are the person's
            return
        has, why = await asyncio.to_thread(cadence.sweep_lifts, root)
        if has is None:
            log.warning("lifts: %s: the pin's merge check could not be read: %s", root, why)
        if not has:
            return  # no verdict, or no answer yet: its pull request is left alone
        lifts = (self._repos.get(root) or {}).get("lifts") or {}
        prs = [p for p in prs_r.get("open") or () if isinstance(p, dict) and reports.lifts_of(p.get("branch"))]
        for branch, e in list(lifts.items()):
            if e.get("verdict") == "rewritten":
                await self._lift_rewritten(root, branch, e, next((p for p in prs if p.get("branch") == branch), None))
        mine = [p for p in prs if str(p.get("branch")) in ((self._repos.get(root) or {}).get("lifts") or {})]
        if not mine:
            return
        repo = Path(root).name
        want = f"origin/{await asyncio.to_thread(workorders.default_branch, Path(root))}"
        command, unread = await asyncio.to_thread(cadence.precheck_command, root, want)
        counted = None
        if command:  # the run's life: a run gone with no status is one pass with no reading in the lift's entry
            held = {b: dict(e) for b, e in ((self._repos.get(root) or {}).get("lifts") or {}).items()}
            async with self._promote_lock:
                counted = await asyncio.to_thread(
                    sync_mod.tend_precheck, root, repo, prs_r.get("open") or [], None, now_iso(), lifts=held
                )
            for branch, e in held.items():
                await self._lift_put(root, branch, **e)
        for pr in mine:
            await self._lift_land(root, pr, command, unread, str(pr.get("number")) == counted)

    async def _lift_hands(self, root: str, pr: dict[str, Any]) -> bool | None:
        """Whether a session or a reader has this PR (§4.4 *In nobody's hands*): a live record holds it, this home's
        or another's (read now), an open job record names it, or it carries a `cadence-review:` comment, read from the
        forge. None: no reading."""
        jobs = await self._sync_jobs(root)
        if jobs is None or not await self._homes_look(root):  # type: ignore[attr-defined]
            return None
        if self._sync_held_by(root, pr, jobs):
            return True
        return await asyncio.to_thread(sync_mod.reviewed, root, int(pr["number"]))

    async def _lift_own(self, root: str, pr: dict[str, Any]) -> bool | None:
        """The org's own, with no hand-over (§4.4 *Whose it is to land*): another login's, a fork's, and any while
        the home's login is unread are not. None: the login is unread."""
        login = await asyncio.to_thread(self._home_login, str((self._repos.get(root) or {}).get("remote") or ""))
        if not login:
            return None
        return reports.outside(pr, login) is None

    def _lift_young(self, pr: dict[str, Any]) -> bool:
        opened = instant(pr.get("created"))
        return opened is not None and datetime.now(UTC) - opened < ORPHAN_AFTER

    async def _lift_land(  # noqa: C901 — TD-3722
        self, root: str, pr: dict[str, Any], command: str | None, unread: str | None, counted: bool
    ) -> None:
        branch, head, n = str(pr["branch"]), str(pr.get("head") or ""), int(pr["number"])
        e = ((self._repos.get(root) or {}).get("lifts") or {}).get(branch) or {}
        if e.get("head") != head or pr.get("draft") or e.get("verdict"):
            return  # not as the home wrote it, or judged already
        if not await self._lift_own(root, pr):
            return
        if pr.get("conflicting"):  # never gated: written again, or left open
            if self._lift_young(pr) and not e.get("again"):
                await self._lift_rewrite(root, pr, branch)
            return
        repo = Path(root).name
        if sync_mod.unprechecked(pr):
            if unread:
                await self._lift_put(root, branch, why=unread, precheck_why=True)
                return
            if command:
                if not counted:
                    await self._lift_precheck(root, pr, branch)
                return
        elif pr.get("checks") != "green":
            return  # red or running: nothing is gated, and a red one run again to green is gated then
        if await self._lift_hands(root, pr) is not False:
            return
        body = home_call(LIFTS_MERGE)
        gate, land = body.call(root, host_config=witness.host_file())
        try:
            got = await asyncio.to_thread(gate, n, head)
        except Exception as err:  # noqa: BLE001 — a gate that cannot run is no reading, whatever it raised
            await self._lift_unread(root, branch, f"the gate could not run: {err}")
            return
        if (got or {}).get("verdict") == "fail":
            failed = [str(r) for r in (got or {}).get("failed") or []]
            if failed == ["review"] and self._lift_young(pr) and not e.get("again"):
                await self._lift_rewrite(root, pr, branch)
            else:
                await self._lift_put(root, branch, verdict="refused", why=", ".join(failed) or "a row")
            return
        if (got or {}).get("verdict") != "pass":
            await self._lift_unread(root, branch, "the merge check gave no reading")
            return
        # whose it is, again just before the merge: the gate takes minutes
        if await self._lift_hands(root, pr) is not False or not await self._lift_own(root, pr):
            return
        now = await asyncio.to_thread(cadence.head, root, n)
        if now != (head, "open"):
            if now is None:
                await self._lift_unread(root, branch, "the PR's head could not be read before the merge")
            return
        try:
            why = await asyncio.to_thread(land, n, head)
        except Exception as err:  # noqa: BLE001 — a merge that cannot run is counted, and tried again
            why = f"the merge could not run: {err}"
        if why and body.conflicts(why):
            if self._lift_young(pr) and not e.get("again"):
                await self._lift_rewrite(root, pr, branch)
            else:
                await self._lift_put(root, branch, verdict="refused", why="conflicting")
            return
        if why:
            if await asyncio.to_thread(cadence.head, root, n) not in (None, (head, "open")):
                return  # the head moved under the merge
            await self._lift_unread(root, branch, f"the merge was refused: {why}")
            return
        await self._lift_put(root, branch, verdict="merged", why="")
        log.info("lifts: merged %s #%s", repo, n)
        self._repos_fresh = True
        # the merge moved origin: board and ledger read at once, as after a press (§4.4, TD-1508)
        await self._reread_board(root, fetch=True)

    async def _lift_unread(self, root: str, branch: str, why: str) -> None:
        """One pass with no answer: `SYNC_TRIES` of them and the head's verdict is *error*."""
        e = ((self._repos.get(root) or {}).get("lifts") or {}).get(branch) or {}
        tries = int(e.get("tries") or 0) + 1
        verdict = "error" if tries >= sync_mod.SYNC_TRIES else ""
        await self._lift_put(root, branch, tries=tries, why=why, verdict=verdict, precheck_why=False)

    async def _lift_precheck(self, root: str, pr: dict[str, Any], branch: str) -> None:
        """A head with no status gets the repo's `precheck.py --pr` (`_start_precheck`). A wait is uncounted, `why`
        its reason, and has no bound."""
        repo = Path(root).name
        if why := await asyncio.to_thread(sync_mod.precheck_blocked, root, repo):
            await self._lift_put(root, branch, why=why, precheck_why=True)
            return
        if await self._lift_hands(root, pr) is not False:
            return  # a reader has begun: the home runs nothing on it
        if (why := await self._start_precheck(root, pr, "lifts")) is not None:
            await self._lift_put(root, branch, why=why, precheck_why=True)

    async def _start_precheck(self, root: str, pr: dict[str, Any], what: str) -> str | None:
        """Start the repo's `precheck.py --pr` on `pr` by the sync pass's road, one run of a repo at a time: `""`
        started, else why it waits, or None where a sync PR's ended run is counted first."""
        repo, head, n = Path(root).name, str(pr["head"]), int(pr["number"])
        if await self._lift_behind_sync(root, repo):
            return None  # a sync PR's ended run is counted first, later in this pass
        async with self._promote_lock:
            why = await asyncio.to_thread(sync_mod.precheck_blocked, root, repo)
            if not why:
                try:
                    started, why = await asyncio.to_thread(promote_mod.start_precheck_pr, root, repo, n, head)
                except OSError as err:
                    started, why = None, f"precheck.py could not be started: {err}"
                if started is not None:
                    why = ""
                    log.info("%s: %s #%s: prechecking %s", what, repo, n, head[:7])
        return why or ""

    async def _lift_behind_sync(self, root: str, repo: str) -> bool:
        """Whether a sync PR's ended run waits for the sync pass to count it: only where `sync.auto` is on, since
        nothing counts it otherwise."""
        reading = self._repos.get(root) or {}
        if not (await asyncio.to_thread(self._sync_on)).get(repo, True):
            return False
        prs = [p for p in (reading.get("prs") or {}).get("open") or () if isinstance(p, dict)]
        return await asyncio.to_thread(sync_mod.uncounted, repo, prs, reading.get("sync") or {})

    async def _lift_rewrite(self, root: str, pr: dict[str, Any], branch: str) -> None:
        """A conflict, or the review row refusing alone, on one that is the home's to land, under an hour old and not
        itself written again (§4.4 *What stops it*): origin fetched first, the entry marked *rewritten*, the PR
        closed and its branch deleted, and that repo swept again."""
        if await self._lift_hands(root, pr) is not False or not await self._lift_own(root, pr):
            return
        fetched = await asyncio.to_thread(workorders.fetch_origin, root)
        if not fetched.ok:
            log.warning("lifts: %s #%s not closed: origin could not be fetched", root, pr.get("number"))
            return  # nothing closed, nothing marked: the next pass tries again while the hour lasts
        e = await self._lift_put(root, branch, verdict="rewritten", why="", pr=int(pr["number"]))
        if e is not None:
            await self._lift_rewritten(root, branch, e, pr, fetched=True)

    async def _lift_rewritten(
        self, root: str, branch: str, e: dict[str, Any], pr: dict[str, Any] | None, *, fetched: bool = False
    ) -> None:
        """A *rewritten* entry's close, then the sweep that follows it, each tried again on a later pass until made.
        One no longer among the open PRs was closed, by the home before it stopped or by someone. The sweep runs on a
        clone fetched first: `fetched` where this pass just did, else fetched here, and not swept where that fails."""
        if not e.get("closed"):
            if pr is not None:
                if not self._lift_young(pr):
                    return  # past its hour the home closes none
                if await self._lift_hands(root, pr) is not False or not await self._lift_own(root, pr):
                    return
                if why := await asyncio.to_thread(sync_mod.close, root, int(pr["number"]), branch):
                    log.warning("lifts: %s #%s: %s", root, pr["number"], why)
                    return
                log.info("lifts: %s #%s closed to be written again", Path(root).name, pr["number"])
            if await self._lift_put(root, branch, closed=True) is None:
                return
        if not fetched and not (await asyncio.to_thread(workorders.fetch_origin, root)).ok:
            log.warning("lifts: %s: not swept again, origin could not be fetched", root)
            return
        await self._lift_resweep(root)

    async def _lift_resweep(self, root: str) -> None:
        if root in self._sweeping:
            return
        by = gatesweep.by_token(self.host)
        self._sweeping.add(root)
        try:
            await self._sweep_root(root, hosts.local_host().repos(), datetime.now(UTC).date(), by, again=True)
        finally:
            self._sweep_done(root)
