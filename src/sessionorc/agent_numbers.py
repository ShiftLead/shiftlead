"""The home gives numbers to entries filed without one and lands the pull requests that do (design §4.4b *Giving
the number*, TD-3600), in the Sync policy's pass, whether or not that policy is on for the repo. The one the home
has just written is merged at once, with no precheck; one it finds open from this repo's own `cadence/numbers` is
judged, prechecked where the repo sets `precheck`, and merged by the merge gate, each head once, its outcome in the
repo's reading under `numbers`: `{pr, head, at, verdict, why, tries}`. What a giver does is `numbering`. A mixin
`HostAgent` inherits; the state it reads is the agent's."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from sessionorc import cadence, gatesweep, numbering, reports, witness, workorders
from sessionorc import seams as seams_mod
from sessionorc import sync as sync_mod
from sessionorc.agent_common import log
from sessionorc.agent_stage import LIFTS_MERGE, home_call
from sessionorc.models import now_iso

GIVE_AGAIN = 3600.0  # a give that failed is not tried again on the same default branch for this long


class NumbersMixin:
    async def _numbers_repo(self, root: str) -> None:
        """One repo's pass: give numbers to what waits, then land the pull request found open."""
        reading = self._repos.get(root) or {}
        await self._numbers_give(root)
        await self._numbers_land(root, reading)

    async def _numbers_set(self, root: str, entry: dict[str, Any] | None) -> None:
        if (cur := self._repos.get(root)) is None or cur.get("numbers") == entry:
            return
        if entry is None:
            self._repos[root] = {k: v for k, v in cur.items() if k != "numbers"}
        else:
            self._repos[root] = {**cur, "numbers": entry}
        self.repos_store.save(self._repos)
        await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def _numbers_reserve(self, root: str) -> numbering.Reserve:
        """What a thread is handed to take `count` ids from the home's counter (`rpc_td_next`), which the loop
        runs."""
        loop = asyncio.get_running_loop()

        def reserve(count: int) -> list[tuple[str, str | None]]:
            out: list[tuple[str, str | None]] = []
            while len(out) < count:
                call = self.rpc_td_next(repo=root, count=min(count - len(out), 10), caller=gatesweep.SESSION)
                try:
                    got = asyncio.run_coroutine_threadsafe(call, loop).result(120.0)
                except Exception as e:  # noqa: BLE001 — a refused or late take is the writer's failure, in its words
                    raise gatesweep.SweepError(f"no id was given: {e}") from None
                if not got.get("reserved") or not got.get("ids"):
                    raise gatesweep.SweepError(f"no id was given: {got.get('why') or 'not reserved'}")
                out += [(str(i), got.get("id_take")) for i in got["ids"]]
            return out

        return reserve

    async def _numbers_give(self, root: str) -> None:
        """The first reading of the default branch that finds a file waiting gives it a number (§4.4b)."""
        ref = f"origin/{await asyncio.to_thread(workorders.default_branch, Path(root))}"
        try:
            if not await asyncio.to_thread(numbering.waiting, root, ref):
                return
        except (gatesweep.SweepError, OSError):
            return  # no such ref yet: no reading
        ok, _ = await asyncio.to_thread(gatesweep.eligible, root)
        if not ok:
            return
        at = await asyncio.to_thread(gatesweep._git, root, "rev-parse", ref)
        failed = self._numbers_failed = getattr(self, "_numbers_failed", {})
        if (was := failed.get(root)) and was[0] == at.stdout and time.monotonic() - was[1] < GIVE_AGAIN:
            return
        try:
            got = await asyncio.to_thread(numbering.give, root, self._numbers_reserve(root))
        except (gatesweep.SweepError, OSError) as e:
            failed[root] = (at.stdout, time.monotonic())
            log.warning("numbers: %s: %s", Path(root).name, e)
            return
        failed.pop(root, None)
        if got is None:
            return
        log.info("%s: %s", Path(root).name, got.line)
        self._repos_fresh = True
        if not seams_mod.unserved(self._repos.get(root) or {}):  # the home merges nothing in an unserved repo (§5)
            await self._numbers_merge_written(root, got)

    async def _numbers_merge_written(self, root: str, got: numbering.Given) -> None:
        """The one the home has just written is landed as a press is, with no precheck; a merge that fails closes
        nothing, and from the next pass it is one found open."""
        gate, land = home_call(LIFTS_MERGE).call(root, host_config=witness.host_file())
        try:
            row = await asyncio.to_thread(gate, got.pr, got.head)
            if (row or {}).get("verdict") != "pass":
                log.warning("numbers: %s #%s left open: the merge check did not pass it", Path(root).name, got.pr)
                return
            why = await asyncio.to_thread(land, got.pr, got.head)
        except Exception as e:  # noqa: BLE001 — a gate or a merge that cannot run leaves it open
            why = f"{e}"
        if why:
            log.warning("numbers: %s #%s left open: %s", Path(root).name, got.pr, why)
            return
        await self._numbers_merged(root, got.pr, got.head)

    async def _numbers_merged(self, root: str, n: int, head: str) -> None:
        log.info("numbers: merged %s #%s", Path(root).name, n)
        if why := await asyncio.to_thread(numbering.drop_branch, root, head):
            log.info("numbers: %s: %s", Path(root).name, why)  # gone with the merge, or left to be taken over
        self._repos_fresh = True
        await self._reread_board(root, fetch=True)

    async def _numbers_land(self, root: str, reading: dict[str, Any]) -> None:
        """Land the pull request found open from this repo's own `cadence/numbers` (§4.4b *How the home lands one it
        finds open*). `reading` is the one the pass began with, so the one just written is not judged here."""
        prs_r = reading.get("prs") or {}
        if prs_r.get("error"):
            return  # an outage is never zero PRs
        open_ = [p for p in prs_r.get("open") or () if isinstance(p, dict)]
        pr = next((p for p in open_ if p.get("branch") == reports.NUMBERS_BRANCH and not p.get("fork")), None)
        if pr is None:
            if (self._repos.get(root) or {}).get("numbers"):
                await self._numbers_set(root, None)
            return
        if seams_mod.unserved(reading) or pr.get("draft"):
            return
        login = await asyncio.to_thread(self._home_login, str((self._repos.get(root) or {}).get("remote") or ""))
        if not login or reports.outside(pr, login) is not None:
            return
        head, n = str(pr.get("head") or ""), int(pr["number"])
        e = (self._repos.get(root) or {}).get("numbers") or {}
        if e.get("head") != head:
            e = {"pr": n, "head": head, "at": now_iso(), "verdict": "", "why": "", "tries": 0}
            await self._numbers_set(root, e)
        if e.get("verdict"):
            return  # each head is judged once
        want = f"origin/{await asyncio.to_thread(workorders.default_branch, Path(root))}"
        ok, why = await asyncio.to_thread(numbering.verdict, root, head, want, pr.get("created"))
        if ok is None:
            await self._numbers_unread(root, why)
            return
        if not ok:
            await self._numbers_put(root, verdict="refused", why=why)
            return
        if pr.get("conflicting"):
            return
        command, unread = await asyncio.to_thread(cadence.precheck_command, root, want)
        if unread:
            await self._numbers_put(root, why=unread)
            return
        if command:
            book = {str(n): dict((self._repos.get(root) or {}).get("numbers") or {})}
            async with self._promote_lock:
                counted = await asyncio.to_thread(
                    sync_mod.tend_precheck, root, Path(root).name, open_, None, now_iso(), numbers=book
                )
            await self._numbers_put(root, **book[str(n)])
            if (self._repos.get(root) or {}).get("numbers", {}).get("verdict"):
                return
            if sync_mod.unprechecked(pr):
                if str(n) == counted:
                    return
                if (wait := await asyncio.to_thread(sync_mod.precheck_blocked, root, Path(root).name)) or (
                    wait := await self._start_precheck(root, pr, "numbers")
                ) is not None:
                    await self._numbers_put(root, why=wait)
                return
            if pr.get("checks") != "green":
                return
        elif pr.get("checks") not in ("green", "none"):
            return  # pending, red, or checks that never started
        await self._numbers_gate(root, n, head)

    async def _numbers_gate(self, root: str, n: int, head: str) -> None:
        body = home_call(LIFTS_MERGE)
        gate, land = body.call(root, host_config=witness.host_file())
        try:
            got = await asyncio.to_thread(gate, n, head)
        except Exception as err:  # noqa: BLE001 — a gate that cannot run is no reading, whatever it raised
            await self._numbers_unread(root, f"the gate could not run: {err}")
            return
        if (got or {}).get("verdict") == "fail":
            failed = [str(r) for r in got.get("failed") or []]
            await self._numbers_put(root, verdict="refused", why=", ".join(failed) or "a row")
            return
        if (got or {}).get("verdict") != "pass":
            await self._numbers_unread(root, "the merge check gave no reading")
            return
        now = await asyncio.to_thread(cadence.head, root, n)
        if now != (head, "open"):
            if now is None:
                await self._numbers_unread(root, "the PR's head could not be read before the merge")
            return
        try:
            why = await asyncio.to_thread(land, n, head)
        except Exception as err:  # noqa: BLE001 — a merge that cannot run is counted, and tried again
            why = f"the merge could not run: {err}"
        if why and body.conflicts(why):
            await self._numbers_put(root, verdict="refused", why="conflicting")
            return
        if why:
            if await asyncio.to_thread(cadence.head, root, n) not in (None, (head, "open")):
                return  # the head moved under the merge
            await self._numbers_unread(root, f"the merge was refused: {why}")
            return
        await self._numbers_put(root, verdict="merged", why="")
        await self._numbers_merged(root, n, head)

    async def _numbers_put(self, root: str, **changes: Any) -> None:
        if (e := (self._repos.get(root) or {}).get("numbers")) is not None:
            await self._numbers_set(root, {**e, **changes})

    async def _numbers_unread(self, root: str, why: str) -> None:
        """One pass with no answer: `SYNC_TRIES` of them and the head's verdict is *error*."""
        e = (self._repos.get(root) or {}).get("numbers") or {}
        tries = int(e.get("tries") or 0) + 1
        verdict = "error" if tries >= sync_mod.SYNC_TRIES else ""
        await self._numbers_put(root, tries=tries, why=why, verdict=verdict)
