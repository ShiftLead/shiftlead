"""The home merges a mechanical sync PR (design §6 *Sync*, TD-681, built by TD-685 slice 2): the pass,
in the promote's pass and on its full cadence, over every checkout in the registry — declining what is
not the home's, `sync.judge` (the check, the SHIP comment, the gate) off the loop, then the holders and
the head read again and the merge pinned to the head. Its outcome is the repo reading's `sync`, which
`_red_prs` reads through `sync.mark`. A mixin `HostAgent` inherits; the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import agent_common, cadence, hosts, reports, workorders
from sessionorc import promote as promote_mod
from sessionorc import seams as seams_mod
from sessionorc import settings as settings_mod
from sessionorc import sync as sync_mod
from sessionorc.agent_common import RpcError, log
from sessionorc.agent_stage import JOB_PRS, home_call
from sessionorc.mail import PERSON
from sessionorc.models import now_iso

# How long a pass's cover holds a green sync PR back from the order (§6 *Sync*): three full readings. A home
# whose pass stopped covering a repo (no `gh` login, a read failing, a surprise) leaves it the team's.
SYNC_COVER = timedelta(seconds=3 * 300)


class SyncMixin:
    _logins: dict[tuple[str, str], str]  # the home's own login by forge and host, read once and kept (§4.4, TD-3150)

    def _home_login(self, remote: str) -> str | None:
        """The home's own login on `remote`'s forge (§4.4 *Another login's PR is no work order either*), kept, asked
        again by each call while it is unread and by the homes' step an hour after it was last asked (§4.4c); None while
        unread. Blocking where it asks: run it off the loop."""
        key = sync_mod.login_host(remote)
        if not self._logins.get(key):
            self.__dict__.setdefault("_login_asked", {})[key] = time.monotonic()
            if got := sync_mod.home_login(*key):
                self._logins[key] = got
        return self._logins.get(key)

    def _handed(self, root: str, remote: str) -> dict[int, list[str]]:
        """The numbers of the repo's PRs the person handed to the sessions, each with its lines' keys in the attention
        store's `handed`: those of any registered checkout of the one `remote`, whose PR reading is shared."""
        names = {Path(root).name}
        names |= {Path(r).name for r, v in dict(self._repos).items() if remote and (v or {}).get("remote") == remote}
        out: dict[int, list[str]] = {}
        for key in dict(self.attention_store.handed):
            name, _, n = key.rpartition("#")
            if name in names and n.isdecimal():
                out.setdefault(int(n), []).append(key)
        return out

    def _outside(self, root: str, pr: Mapping[str, Any]) -> str | None:
        """`reports.outside` of a PR of the repo at `root` read from the forge now (`number`, `author`, `fork`), by the
        home's own login, asked again while it is unread, and the person's hand-overs. Blocking: run it off the loop."""
        remote = str((self._repos.get(root) or {}).get("remote") or "") or reports.git_origin(root)
        handed = self._handed(root, remote)
        own = pr.get("fork") or pr.get("number") in handed
        return reports.outside(pr, None if own else self._home_login(remote), handed)

    def _outside_stamp(self, closed: list[tuple[str, dict[str, Any]]]) -> Callable[..., Any]:
        """One PR pass's stamp, `stamp(root, remote, prs, read)`, run in its thread: the reading's open rows stamped
        `outside`, `handed` and `handed_since` (`reports.stamp_outside`), the login asked once a host. Where the open
        PRs were `read`, a handed PR they lack is asked for by its number, since their list is capped, and one read
        closed or merged has its line added to `closed` for the tick to drop; one that could not be read keeps its
        line."""
        asked: dict[tuple[str, str], str | None] = {}

        def stamp(root: str, remote: str, prs: Any, read: bool) -> Any:
            if not isinstance(prs, dict) or not isinstance(prs.get("open"), list):
                return prs
            handed = self._handed(root, remote)
            shown = {p.get("number") for p in prs["open"] if isinstance(p, dict)}
            for n in (n for n in handed if read and n not in shown):
                if (reports.pr_state_row(root, n) or {}).get("state") in ("merged", "closed"):
                    lines = self.attention_store.handed
                    closed.extend((k, lines[k]) for k in handed[n] if k in lines)

            def login() -> str | None:
                key = sync_mod.login_host(remote)
                if key not in asked:
                    asked[key] = self._home_login(remote)
                return asked[key]

            lines = self.attention_store.handed
            # two checkouts of the remote may each hold a line: the first press is the one that counts
            ats = {n: [str(at) for k in keys if (at := (lines.get(k) or {}).get("at"))] for n, keys in handed.items()}
            since = {n: min(got, default="") for n, got in ats.items()}
            return {**prs, "open": reports.stamp_outside(prs["open"], login, since)}

        return stamp

    async def rpc_pr_hand(self, repo: str, n: int, head: str = "", caller: Any = None) -> dict[str, Any]:
        """**Hand over** on another login's PR (design §4.4 *Another login's PR is no work order either*, *The person's
        row*, TD-3151): the person, having read the diff, gives PR `n` of `repo` (its checkout's name) to the sessions.
        Writes `<repo>#<n>` with the time and the head it was read at into the attention store's `handed`, which a
        later press leaves as it stands; the kept reading's row is stamped at once, so the Inbox row leaves with the
        press, and the next tick reads the PRs again. Refused in an unserved repo, and for a PR that is not another
        login's. The person's own, refused to every session; served at the home, and forwarded from a node."""
        agent_common.person_only(caller, "hand a pull request over", "§4.4", self._graph())
        name, key = str(repo or ""), f"{repo}#{n}"
        r = seams_mod.reading_named(self._repos, name)
        if r is None:
            raise RpcError(f"{name!r} is no repo this home reads")
        if seams_mod.unserved(r):
            raise RpcError("no team can take a pull request of this repo")
        row = next((p for p in (r.get("prs") or {}).get("open") or () if p.get("number") == n), None)
        if row is None:
            raise RpcError(f"{key} is not among the open pull requests the home last read")
        root = self._homes_root(name)  # type: ignore[attr-defined]
        away = ((self._repos.get(root) or {}).get("homes") or {}).get("elsewhere_prs") or {} if root else {}
        if str(n) in away:  # §4.4c *A collaborator's pull request*: pressed where the work can then be taken
            raise RpcError(f"press it on {away[str(n)] or 'the other machine'}")
        if not row.get("handed"):
            if row.get("outside") == reports.LOGIN_UNREAD:
                raise RpcError(f"{reports.LOGIN_UNREAD}: try again")
            if not reports.another_login(row):
                whose = "a fork's" if row.get("fork") else "the org's own"
                raise RpcError(f"{key} is {whose}: only another login's is handed over")
            if key not in self.attention_store.handed:  # a pass begun before the first press can land the old word
                self.attention_store.handed[key] = {"at": now_iso(), "head": str(head or row.get("head") or "")}
                self.attention_store.save(self.trail, self.attention_snoozed)
                log.info("%s: handed to the sessions by the person (%s)", key, row["outside"])
            await self._stamp_handed(str(r.get("remote") or ""), name, n)
        return {"repo": name, "pr": n, **self.attention_store.handed.get(key, {})}

    async def _stamp_handed(self, remote: str, name: str, n: int) -> None:
        """The kept readings' row of a PR just handed over, in every checkout its reading is shared by, as the next PR
        pass will stamp it, and that pass asked for now: one that began before the press stamps the old word."""
        since = {n: str(self.attention_store.handed[f"{name}#{n}"]["at"])}
        same = [r for r, v in self._repos.items() if Path(r).name == name or (remote and v.get("remote") == remote)]
        for root in same:  # every one before the first await: a pass that lands meanwhile is never written over
            r = self._repos[root]
            prs = r.get("prs") or {}
            rows = [
                reports.stamp_outside([p], lambda: None, since)[0] if p.get("number") == n else p
                for p in prs.get("open") or ()
            ]
            self._repos[root] = {**r, "prs": self._fork_lines(root, {**prs, "open": rows})}
        self.repos_store.save(self._repos)
        self._repos_fresh = True
        for root in same:
            await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def _drop_handed(self, closed: list[tuple[str, dict[str, Any]]]) -> None:
        """The hand-overs whose PR a pass read closed or merged leave the store, so one opened again is the person's
        again (§4.4 *The person's row*); a line written since the pass read it stays."""
        lines = self.attention_store.handed
        gone = [k for k, line in closed if lines.get(k) == line]
        for k in dict.fromkeys(gone):
            del lines[k]
        if gone:
            self.attention_store.save(self.trail, self.attention_snoozed)

    @staticmethod
    def _sync_on() -> dict[str, bool]:
        """`repos.<repo>.sync.auto` from `settings.yml`; a repo absent is on (§6 *Sync*, as `pull` is)."""
        repos = settings_mod.repos(settings_mod.load())
        return {name: bool((v.get("sync") or {}).get("auto", True)) for name, v in repos.items()}

    def _sync_covers(self, root: str, on: bool, now: datetime) -> bool:
        """Whether the home holds this repo's green unjudged sync PRs back from the order: the switch on and a
        pass that covered the repo whole inside `SYNC_COVER`."""
        ran = self._sync_ran.get(root)
        return on and ran is not None and now - ran <= SYNC_COVER

    def _sync_held_by(self, root: str, pr: dict[str, Any], jobs: frozenset[int] = frozenset()) -> bool:
        """Whether a live record of the repo holds the PR (§4.4's test), read now, or after the cut-over an open job
        record names it (`jobs`, `_sync_jobs`' reading for the pass), or another home's live session does, by the
        homes' reading last taken (§4.4c *A claim no team made*)."""
        if isinstance(pr.get("number"), int) and pr["number"] in jobs:
            return True
        if any(workorders.holds_pr(r, pr) for r in self._graph().values() if r.repo == root):
            return True
        repo = Path(root).name
        return self._homes_elsewhere(repo).holds_pr(pr, repo)  # type: ignore[attr-defined]

    async def _sync_jobs(self, root: str) -> frozenset[int] | None:
        """After the cut-over, the numbers of the pull requests the repo's open `pr-<n>` job records name, one waiting
        on the person aside (§6 *Sync*, TD-2165), read once a pass in a thread through the `shiftlead.home_calls` entry
        point; before it, none. None: no reading, and the pass judges none of the repo's sync PRs this turn."""
        if not self._first_shape_off:
            return frozenset()
        try:
            body = home_call(JOB_PRS)
            return frozenset(await asyncio.to_thread(body.call, root))
        except Exception:  # noqa: BLE001 — a failed read is no reading, never a pass that judges blind
            log.exception("sync: the job records of %s could not be read; no sync PR judged this pass", root)
            return None

    async def _sync_pass(self) -> None:
        """One pass at the home: each registered checkout's open sync PRs. One repo's surprise is a log line."""
        if self.mode != "home":
            return
        clones = hosts.local_host().repos()
        on = await asyncio.to_thread(self._sync_on)
        for root in list(self._repos):
            try:  # the gate sweep's lifts, first and whether or not the policy is on (§4.4, TD-3632)
                await self._lifts_repo(root)
            except Exception:  # noqa: BLE001 — the next pass tries again
                log.exception("lifts: the pass over %s failed", root)
            try:  # numbers for entries filed without one, whether or not the policy is on (§4.4b, TD-3600)
                await self._numbers_repo(root)
            except Exception:  # noqa: BLE001 — the next pass tries again
                log.exception("numbers: the pass over %s failed", root)
            try:
                await self._sync_repo(root, on.get(Path(root).name, True), clones)
            except Exception:  # noqa: BLE001 — the next pass tries again
                log.exception("sync: the pass over %s failed", root)

    async def _sync_repo(self, root: str, auto: bool, clones: list[Any]) -> None:  # noqa: C901 — TD-3723
        reading = self._repos.get(root) or {}
        prs_r = reading.get("prs") or {}
        if prs_r.get("error"):
            return  # an outage is never zero PRs: nothing is pruned or judged on it
        prs = [p for p in prs_r.get("open") or [] if isinstance(p, dict)]
        old = reading.get("sync") or {}
        sync = sync_mod.prune(old, prs)
        if any(p.get("sync") is True for p in prs):
            ours = await self._does_shared_work(root)  # type: ignore[attr-defined] — §4.4c, asked as the duty begins
            if ours is not True:  # nothing judged, merged or written; an ask that failed is made again next pass
                if ours is False:  # another home merges them, and this one holds none back from the order
                    self._sync_ran.pop(root, None)
                return
        if await asyncio.to_thread(cadence.gate, root) is None or seams_mod.unserved(
            reading, but=("age", "ledger_age")
        ):
            # unserved by any lack but an older tree (or one too old for a v2 ledger), which the sync cures: its
            # PRs are the person's — not read, nothing written (§6 *Sync*, TD-1018)
            pass
        elif not auto:
            for pr in prs:
                n, head = str(pr.get("number")), str(pr.get("head") or "")
                e = sync.get(n) or {}
                if e.get("verdict") == "off" and e.get("head") == head:
                    continue  # already *off* at this head: nothing rewritten, nothing pushed
                if pr.get("sync") is True and head and not sync_mod.settled(sync.get(n), head):
                    sync[n] = {"head": head, "verdict": "off", "why": "sync is off", "tries": 0,
                               "at": now_iso()}  # fmt: skip
        elif (jobs := await self._sync_jobs(root)) is None:
            pass  # no reading of the jobs' pull requests: nothing judged, and the pass covers nothing (§6 *Sync*)
        else:
            covered, repo = True, Path(root).name
            # where the repo sets `precheck`, a PR reading *none* is prechecked before its gate (§6 step 4, TD-1039)
            want = f"origin/{await asyncio.to_thread(workorders.default_branch, Path(root))}"
            command, unread = await asyncio.to_thread(cadence.precheck_command, root, want)
            prechecks, counted = bool(command), None
            if unread:  # no reading of `precheck`: nothing starts; a PR waiting on its precheck keeps its clock, and
                # the pass covers nothing, so it is the team's again rather than held without end (§6 *Sync*)
                covered = not any(
                    sync_mod.waiting(sync.get(str(p.get("number"))), str(p.get("head") or "")) for p in prs
                )
            elif not prechecks:  # `precheck` unset since: nothing waits on a precheck the pass will not start
                sync = {n: {k: v for k, v in e.items() if k != "waiting_since"} for n, e in sync.items()}
            else:
                async with self._promote_lock:
                    counted = await asyncio.to_thread(sync_mod.tend_precheck, root, repo, prs, sync, now_iso())
            for pr in sync_mod.candidates(prs, sync, lambda p: self._sync_held_by(root, p, jobs), prechecks):
                n, head = str(pr["number"]), str(pr["head"])
                login = await asyncio.to_thread(self._home_login, str(reading.get("remote") or ""))
                if not login:
                    log.warning("sync: the home's gh login could not be read; nothing judged this pass")
                    covered = False
                    break  # no reading: no verdict on anyone
                if why := sync_mod.decline(pr, login):
                    sync[n] = {"head": head, "verdict": "refused", "why": why, "tries": 0,
                               "at": now_iso()}  # fmt: skip
                    continue
                if prechecks and sync_mod.unprechecked(pr):
                    e = await self._sync_precheck(root, pr, sync.get(n), clones, n == counted)
                    if e is not None:
                        sync[n] = e
                    continue  # a wait holds no task: the pass goes on
                e = await asyncio.to_thread(sync_mod.judge, root, pr, sync.get(n), clones, now_iso())
                if e is None:
                    continue  # the head moved: the next pass checks the new one
                if e.pop("ready", False):
                    e = await self._sync_merge(root, pr, e, jobs)
                if e is not None:
                    sync[n] = e
            if covered:
                self._sync_ran[root] = datetime.now(UTC)
        # compared with the reading as it now stands: a merge wrote its verdict there before its re-read pushed it
        if (cur := self._repos.get(root)) is not None and sync != (cur.get("sync") or {}):
            self._repos[root] = {**cur, "sync": sync}  # never the snapshot: a re-read may have landed
            self.repos_store.save(self._repos)
            await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    async def _sync_precheck(
        self, root: str, pr: dict[str, Any], entry: dict[str, Any] | None, clones: list[Any], counted: bool
    ) -> dict[str, Any] | None:
        """Step 4's precheck on a PR reading *none* (§6 *Sync*, TD-1039): a run going, or a checkout that cannot
        run it, waits uncounted without the check; else steps 1 to 3, and a mechanical PR's `precheck.py --pr`
        is started detached under the promote lock, the blockers read again there. A wait past
        `SYNC_PRECHECK_WAIT` at the head is *refused*. None for a head that moved."""
        repo, head, at = Path(root).name, str(pr["head"]), now_iso()
        if counted:  # its run ended this pass with nothing recorded: a later pass may start another
            return sync_mod.wait_entry(entry, head, (entry or {}).get("why") or "", at)
        if why := await asyncio.to_thread(sync_mod.precheck_blocked, root, repo):
            return sync_mod.wait_entry(entry, head, why, at)
        e = await asyncio.to_thread(sync_mod.judge, root, pr, entry, clones, at, precheck=True)
        if e is None or not e.pop("prestart", False):
            return e  # moved, refused, or no reading (counted, as any check's)
        async with self._promote_lock:
            why = await asyncio.to_thread(sync_mod.precheck_blocked, root, repo)
            if not why:
                try:
                    started, why = await asyncio.to_thread(
                        promote_mod.start_precheck_pr, root, repo, int(pr["number"]), head
                    )
                except OSError as err:
                    started, why = None, f"precheck.py could not be started: {err}"
                if started is not None:
                    why = f"prechecking {head[:7]}"
                    log.info("sync: %s #%s: prechecking %s", repo, pr["number"], head[:7])
        return sync_mod.wait_entry(e, head, why or "", at)

    async def _sync_merge(
        self, root: str, pr: dict[str, Any], e: dict[str, Any], jobs: frozenset[int] = frozenset()
    ) -> dict[str, Any] | None:
        """Step 5: the holders and the head read again just before the merge. A new holder drops the merge
        with no verdict; a moved head drops it unwritten; the merge pinned with `--match-head-commit`. Where
        `judge` handed on a `gate_dir` (the tree composes, TD-1419), the merge is cadence step 5's line: the
        squash composed by `forge.py squash-message` first, the head and holders read again after it, and the
        merge made only when the composed sha, the proved head and the re-read head are one. `gate_dir` is
        never written to the reading, and is removed on every exit."""
        gate_dir = e.pop("gate_dir", None)
        try:
            return await self._sync_merge_in(root, pr, e, Path(gate_dir) if gate_dir else None, jobs)
        finally:
            if gate_dir:
                await asyncio.to_thread(shutil.rmtree, gate_dir, True)

    async def _sync_merge_in(  # noqa: C901 — TD-3723
        self,
        root: str,
        pr: dict[str, Any],
        e: dict[str, Any],
        gate_dir: Path | None,
        jobs: frozenset[int] = frozenset(),
    ) -> dict[str, Any] | None:
        n, head = int(pr["number"]), str(pr["head"])
        if not (await asyncio.to_thread(self._sync_on)).get(Path(root).name, True):
            return e  # turned off while the pass ran: nothing merged
        if not await self._homes_look(root):  # type: ignore[attr-defined] — what another home holds, read now
            return e  # no reading of it: no verdict, and the next pass tries again
        if self._sync_held_by(root, pr, jobs):
            return e  # no verdict: back on the list once the claim ends
        subject = body = None
        if gate_dir is not None:
            if why := await asyncio.to_thread(sync_mod.compose, root, n, gate_dir):
                return sync_mod._no_reading(e, why, now_iso())
            try:
                sha = (gate_dir / "sha").read_text(encoding="utf-8").strip()
                subject = (gate_dir / "subject").read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as err:
                return sync_mod._no_reading(e, f"the composed squash could not be read: {err}", now_iso())
            body = gate_dir / "body"
            if self._sync_held_by(root, pr, jobs):
                return e  # held while it composed: no verdict
        now = await asyncio.to_thread(cadence.head, root, n)
        if now is None:
            return sync_mod._no_reading(e, "the PR's head could not be read before the merge", now_iso())
        if now != (head, "open") or (gate_dir is not None and sha != head):
            return None
        composed = {"subject": subject, "body_file": body} if gate_dir is not None else {}
        if why := await asyncio.to_thread(sync_mod.merge, root, n, head, **composed):
            if await asyncio.to_thread(cadence.head, root, n) not in (None, (head, "open")):
                return None  # the head moved under the merge: the forge's match refused it, and nothing is written
            return sync_mod._no_reading(e, f"the merge was refused: {why}", now_iso())
        repo = Path(root).name
        text = f"merged {repo} #{n} — bump of the agent-cadence pin to {(e.get('commit') or '?')[:7]}"
        self._system_note(PERSON, text, fold=None)  # each bump's merge a one-off (§4.10 rule 2)
        log.info("sync: %s", text)
        got = {**e, "verdict": "merged", "why": "", "at": now_iso()}
        # the verdict in the reading first, so the re-read's push carries it (TD-1518); then board and ledger read at
        # once against origin, fetched first: the merge moved origin, not the board's tree (§4.4 *Every write the
        # home lands is read at once*, TD-1508)
        if (cur := self._repos.get(root)) is not None:
            self._repos[root] = {**cur, "sync": {**(cur.get("sync") or {}), str(n): got}}
        if not await self._reread_board(root, fetch=True) and self._repos.get(root) is not None:
            # a re-read that pushed nothing (its fetch failed, nothing changed): the verdict saved and pushed here
            self.repos_store.save(self._repos)
            await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})
        return got
