"""The host agent's half of several homes on one repo (design §4.4c, TD-3956).

The files on the repo's `shiftlead/state` branch are read and written by `shiftlead.homes`, reached through the
`shiftlead.home_calls` entry point `homes` since `sessionorc` never imports `shiftlead`. What only the home holds stays
here: its id and marks on the `host` record's `homes` section, the account it is signed in to the code host as, its
teams' started marks and its sessions. Every call for one repo takes its turn (`_homes_lock`), over a copy of that
repo's state, and the copy is kept by the call's own `save` before anything else is done about it.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime
from pathlib import PurePath
from typing import Any

from sessionorc import agent_common, hosts, mail, naming, paths, reports, stall, teamstore
from sessionorc import settings as settings_mod
from sessionorc import sync as sync_mod
from sessionorc import work as work_mod
from sessionorc.agent_common import RpcError, log
from sessionorc.agent_stage import home_call
from sessionorc.mail import PERSON
from sessionorc.models import ProgressEntry, Session, is_ended, now_iso

HOMES = "homes"  # the `shiftlead.home_calls` entry point, and the `host` record's section
NOT_OURS_FOR = (
    60.0  # seconds a *no* or a failed ask of `_does_shared_work` stands: a duty left due would ask every tick
)
SHARED_YES_FOR = 30.0  # seconds a *yes* asked in a task of its own waits for the tick that reads it (`_shared_asked`)
LOGIN_EVERY = 3600.0  # seconds after it last asked that the homes' step asks the code host's account again
UNREAD = "the homes' files have not been read since the host agent started"


class _BranchFailed(RpcError):
    """A Start refused because the homes' branch could not be read or written: no word on whether the team may start."""


class _TeamGone(RpcError):
    """A Start refused because the team was deleted while it waited for the repo's turn."""


class HomesMixin:
    _logins: dict[tuple[str, str], str]
    _login_asked: dict[tuple[str, str], float]

    def _homes_login(self, remote: str) -> str | None:
        """The home's account on `remote`'s host, asked again an hour after it was last asked (§4.4c *One account on
        the code host*); an ask that fails keeps the last answer. Blocking where it asks: run it off the loop."""
        key = sync_mod.login_host(remote)
        asked = self.__dict__.setdefault("_login_asked", {})
        if key not in asked or time.monotonic() - asked[key] >= LOGIN_EVERY:
            asked[key] = time.monotonic()
            if got := sync_mod.home_login(*key):
                self._logins[key] = got
        return self._logins.get(key)

    def _homes_rec(self) -> dict[str, Any]:
        return self._host_rec.setdefault(HOMES, {})  # type: ignore[attr-defined]

    def _homes_lock(self, repo: str) -> asyncio.Lock:
        return self.__dict__.setdefault("_homes_locks", {}).setdefault(repo, asyncio.Lock())

    async def _homes_keep(self, repo: str, state: dict[str, Any]) -> None:
        """One repo's kept state written to the `host` record. A failed write raises, so no push goes on unrecorded."""
        repos = self._homes_rec().setdefault("repos", {})
        if state:
            repos[repo] = state
        else:
            repos.pop(repo, None)
        self.host_store.save(self._host_rec)  # type: ignore[attr-defined]

    def _homes_id(self) -> str:
        """This home's id (§4.4c *The homes' files*)."""
        rec = self._homes_rec()
        had = rec.get("id")
        hid = str(home_call(HOMES).home_id(rec, paths.home()))
        if rec.get("id") != had:  # a machine with no id of its own: the random one is kept
            self.host_store.save(self._host_rec)  # type: ignore[attr-defined]
        return hid

    async def _homes_me(self, root: str, login: bool = True) -> dict[str, Any]:
        """This home for the repo at `root`: `{id, name, login}`; `login` False leaves the account unread, for a call
        that reads none, so it asks the code host nothing."""
        hid = self._homes_id()
        remote = str((self._repos.get(root) or {}).get("remote") or "")  # type: ignore[attr-defined]
        if not remote:
            remote = await asyncio.to_thread(reports.git_origin, root) or ""
        account = await asyncio.to_thread(self._homes_login, remote) if remote and login else None
        return {"id": hid, "name": hosts.local_host().name, "login": account}

    async def _homes(
        self, root: str, op: str, *, in_turn: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: Any
    ) -> Any:
        """One call on the homes' files of the repo at `root` (`shiftlead.homes.call`), in a thread, in its turn.
        `in_turn` gives the arguments read from this home's own state, once the turn is taken: a call that waited behind
        a **Delete** reads them as the Delete left them."""
        me = await self._homes_me(root, login=op not in ("shared", "promoter", "read", "done"))
        async with self._homes_lock(PurePath(root).name):
            if in_turn is not None:
                kw.update(await in_turn())
            return await self._homes_in_turn(root, me, op, **kw)

    async def _homes_in_turn(self, root: str, me: dict[str, Any], op: str, **kw: Any) -> Any:
        """`_homes`' call itself, the repo's turn already held."""
        repo = PurePath(root).name
        me = {**me, "id": self._homes_id()}  # as `--new-id` left it, where this call waited behind one
        loop = asyncio.get_running_loop()
        state = copy.deepcopy((self._homes_rec().get("repos") or {}).get(repo) or {})

        def save() -> None:
            asyncio.run_coroutine_threadsafe(self._homes_keep(repo, copy.deepcopy(state)), loop).result(30)

        return await asyncio.to_thread(home_call(HOMES).call, op, root=root, me=me, state=state, save=save, **kw)

    def _homes_claim_repo(self, root: str) -> str:
        """The name the checkout at `root`'s claims are read under (`mail.claim_repo`)."""
        return str((self._repos.get(root) or {}).get("name") or PurePath(root).name)  # type: ignore[attr-defined]

    def _homes_live(self, root: str) -> list[dict[str, Any]]:
        """Every live session of the repo at `root`, the home's and its nodes' (§4.4c *A claim no team made*):
        `{id, branch, claims: [{ref, at, forced}]}`, the branch the one its checkout stands on."""
        repo = self._homes_claim_repo(root)
        graph = self._graph()  # type: ignore[attr-defined]
        addresses = {id(s): str(a) for a, s in graph.items()}
        out: dict[str, dict[str, Any]] = {}

        def row(s: Session) -> dict[str, Any]:
            address = addresses[id(s)]
            # a session of another repo is here for its claim alone: its checkout's branch is not one of this repo
            ours = self._claim_repo(s).casefold() == repo.casefold()  # type: ignore[attr-defined]
            branch = (s.git or {}).get("branch") if ours else None
            return out.setdefault(address, {"id": address, "branch": branch, "claims": []})

        for s in graph.values():
            if not is_ended(s) and self._claim_repo(s).casefold() == repo.casefold():  # type: ignore[attr-defined]
                row(s)
        for s, ref, at in self._live_claims(repo=repo):  # type: ignore[attr-defined]
            forced = any(e.forced and e.status == "claimed" and e.at == at for e in s.progress)
            row(s)["claims"].append({"ref": ref, "at": at, "forced": forced})
        return list(out.values())

    async def _homes_lost(self, repo: str, lost: tuple[tuple[str, str, str], ...]) -> None:
        """A claim here that another home holds by the time it can be written (§4.4c *A claim no team made*): ended,
        and its session sent one note with the refusal's words. `repo` is the claim repo `lost`'s references are in,
        each given without it: a claim is found by both together, however its session wrote it."""
        for address, ref, words in lost:
            s = self._graph().get(address)  # type: ignore[attr-defined]
            if s is None:
                continue
            want, theirs = mail.claim_key(ref, repo), self._claim_repo(s)  # type: ignore[attr-defined]
            held = [
                e.ref
                for e in s.progress
                if e.status == "claimed" and e.source == "declared" and mail.same_claim(want, e.ref, theirs)
            ]
            ended: list[str] = []
            for written in held:  # one entry claimed in two spellings is two claims, and one note
                entry = ProgressEntry(ref=written, status="dropped", why=words)
                if s.report_progress(entry):
                    await self._report(s, True, entry)  # type: ignore[attr-defined]
                    ended.append(written)
            if not ended:
                continue
            try:
                self._system_note(address, f"your claim on {ended[0]} is ended: {words}")  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 — the claim is ended either way; a note that fails is a log line
                log.exception("%s could not be told that its claim on %s is ended", address, ended[0])

    @contextlib.asynccontextmanager
    async def _homes_claiming(self, s: Session, ref: str, force: bool) -> AsyncIterator[dict[str, Any]]:
        """A new claim's part of the homes' files (§4.4c *A claim no team made*), around the write of the claim on
        the record: `{refused}`, `{untold}` or `{}` with `overridden` (`homes_claims.claim`). The repo's turn is held
        until the body ends, so no step writes the file between the push and the record. With no other home listed by
        the last step's reading nothing is asked or pushed."""
        name, _ = mail.claim_key(ref, self._claim_repo(s))  # type: ignore[attr-defined]
        root = next(
            (str(r) for r in hosts.local_host().repos() if self._homes_claim_repo(str(r)).casefold() == name), None
        )
        dirname = PurePath(root).name if root else ""
        branch, hid = self._homes_predicate(dirname)
        if self.mode == "node" or root is None or branch is None:  # type: ignore[attr-defined]
            yield {}
            return
        if not home_call(HOMES).others(branch, hid, datetime.now(UTC)):
            yield {}
            return
        if held := self._homes_held_now(dirname):
            yield {"untold": held}
            return
        me = await self._homes_me(root)
        async with self._homes_lock(dirname):
            live = self._homes_live(root)
            address = str(self._address(s))  # type: ignore[attr-defined]
            mine = next((r for r in live if r["id"] == address), None)
            if mine is None:
                live.append(mine := {"id": address, "branch": None, "claims": []})
            mine["claims"].append({"ref": mail.claim_key(ref, name)[1], "at": now_iso(), "forced": force})
            try:
                got = await self._homes_in_turn(root, me, "claim", repo=name, ref=ref, live=live, force=force)
            except Exception as e:  # noqa: BLE001 — a network's fault stops nobody: the claim stands here, and says so
                log.warning("the claim on %s was not written to the homes' file of %s", ref, dirname, exc_info=True)
                got = {"untold": str(e)}
            yield got

    def _homes_elsewhere(self, repo: str) -> Any:
        """What the other homes' live sessions hold, as the last homes' step read it (`homes.elsewhere`)."""
        branch, me = self._homes_predicate(repo)
        return home_call(HOMES).elsewhere(me, branch)

    def _homes_set_up(self, repo: str, doc: Mapping[str, Any] | None) -> list[str] | None:
        """The teams this home's settings put on `repo`; None where the settings cannot be read."""
        if doc is None:
            return None
        return sorted(teamstore.switched_by_repo(doc).get(repo) or ())

    def _homes_prs(self, root: str) -> list[dict[str, Any]]:
        """The open pull requests of the repo at `root` as its reading last had them; none while its read fails."""
        prs = (getattr(self, "_repos", {}).get(root) or {}).get("prs") or {}
        return [] if "error" in prs else copy.deepcopy(prs.get("open") or [])

    async def _homes_step(self, root: str) -> Any:
        """`_homes_step_held`, one at a time for a checkout, so what is owed is carried out once."""
        locks: dict[str, asyncio.Lock] = self.__dict__.setdefault("_homes_stepping", {})
        async with locks.setdefault(root, asyncio.Lock()):
            return await self._homes_step_held(root)

    async def _homes_step_held(self, root: str) -> Any:
        """The homes' step of one registered checkout (§4.4c *The homes' files*), and what it leaves this home to do:
        the started marks it clears, the sessions it ends and what the person is told. Where the step fails, the last
        reading stands, and a home held back stays held: the result says so and does nothing else. With no reading to
        stand, none since the host agent started, the result is held too, so no pass takes another home's team for this
        one's; None where the last reading stands and nothing holds it."""
        repo = PurePath(root).name
        first = root not in self.__dict__.setdefault("_homes_ran", set())
        doc: Mapping[str, Any] | None = None

        async def own() -> dict[str, Any]:
            nonlocal doc
            doc = await asyncio.to_thread(settings_mod.read)
            marks = copy.deepcopy(self._host_rec.get("teams") or {})  # type: ignore[attr-defined]
            return {
                "marks": marks,
                "set_up": self._homes_set_up(repo, doc),
                "live": self._homes_live(root),
                "rows": self._homes_prs(root),
                "entries": copy.deepcopy(((self._repos.get(root) or {}).get("ledger") or {}).get("entries") or []),
            }

        try:
            got = await self._homes(root, "step", in_turn=own, repo=repo, first=first)
        except Exception:  # noqa: BLE001 — one repo's read failing is a log line and the next pass's retry
            log.warning("the homes' step of %s failed", root, exc_info=True)
            if owed := copy.deepcopy(((self._homes_rec().get("repos") or {}).get(repo) or {}).get("owed")):
                # kept by the step before it failed, or by an earlier one: done whatever this one read
                await self._homes_carry(root, owed["stop"], owed["end"], list(owed["notes"].items()), owed)
            if words := self._homes_held_now(repo):
                self.__dict__.setdefault("_homes_held", {})[repo] = words
                return home_call(HOMES).StepResult(held=words)
            # looked up again: a `--new-id` the call waited behind has emptied the set
            return None if root in self.__dict__.get("_homes_ran", ()) else home_call(HOMES).StepResult(held=UNREAD)
        self.__dict__.setdefault("_homes_ran", set()).add(root)
        read: dict[str, Any] = self.__dict__.setdefault("_homes_read", {})
        if got.branch is not None:
            read[repo] = (got.branch, self._homes_id())
        held: dict[str, str] = self.__dict__.setdefault("_homes_held", {})
        if got.held:
            held[repo] = got.held
        else:
            held.pop(repo, None)
        newer: dict[str, str] = self.__dict__.setdefault("_homes_newer", {})
        if got.newer:
            newer[repo] = got.newer
        else:
            newer.pop(repo, None)
        refused: dict[str, str] = self.__dict__.setdefault("_homes_refused", {})
        for team in self._homes_set_up(repo, doc) or ():
            refused.pop(team, None)
        refused.update(got.refused)
        if got.branch is not None:
            self._homes_due_again(repo, got.branch)
            await self._homes_stamp(root, got)
        await self._homes_carry(root, got.stop, got.end, got.notes, got.owed)
        await self._homes_lost(self._homes_claim_repo(root), got.lost)
        return got

    async def _homes_carry(
        self, root: str, stop: list[str], end: list[str], notes: list[tuple[str, str]], owed: Mapping[str, Any]
    ) -> None:
        """The teams stopped, their sessions ended and the person told; then what of the `owed` record is done is
        taken off it, so a close that is refused or a note that fails is tried again at the next step."""
        repo = PurePath(root).name
        marks = self._host_rec.get("teams") or {}  # type: ignore[attr-defined]
        await self._homes_stop(repo, home_call(HOMES).owed_stops(marks, stop, owed))
        unended = await self._homes_end(repo, end, owed)
        told: list[str] = []
        for fold, text in notes:
            try:
                self._system_note(PERSON, text, fold=fold)  # type: ignore[attr-defined]
                told.append(fold)
            except Exception:  # noqa: BLE001 — a note that cannot be written is a log line, never the step
                log.exception("the homes' step of %s could not tell the person", repo)
        if owed:
            ended = [t for t in end if t not in unended]
            try:
                await self._homes(root, "done", at=owed["at"], ended=ended, told=told)
            except Exception:  # noqa: BLE001 — kept: the next step does it again, which closes nothing twice
                log.warning("%s: what was done of a take-over could not be recorded", repo, exc_info=True)

    async def _homes_stamp(self, root: str, step: Any) -> None:
        """What the pages read of the homes on the repo's reading (`homes`): `services`, where another home is listed,
        and `elsewhere_prs`, the stranger's pull requests another home asks about, each with that home's name (rule 13's
        reading, TD-3958)."""
        repos = getattr(self, "_repos", None)
        if repos is None or root not in repos:
            return
        repo, branch = PurePath(root).name, step.branch
        marks: dict[str, Any] = self.__dict__.setdefault("_homes_marks", {})
        if not step.unread and marks.get(repo) != step.marks:
            marks[repo] = step.marks
            await self._retake(root)  # type: ignore[attr-defined]
        services = home_call(HOMES).services(branch, self._homes_id())
        waits = self.__dict__.get("_pr_waits", {}).get(repo) or {}
        elsewhere = {n: str(w.get("on") or "") for n, w in waits.items() if w.get("stranger")}
        got = {**({"services": services} if services is not None else {}), "elsewhere_prs": elsewhere}
        had = repos[root].get("homes")
        if step.unread:  # nothing was read: the last band stands, as the last marks do
            if had and "band" in had:
                got["band"] = had["band"]
        elif (view := step.view) is not None and view.get("band"):
            rows = [{k: v for k, v in h.items() if k != "ago"} for h in view["homes"]]  # an age is the page's to say
            stuck = repos[root].get("host_log_stuck")
            got["band"] = {**view, "homes": rows, **({"stuck": stuck} if stuck else {})}
        if got == (had or {"elsewhere_prs": {}}):
            return
        repos[root] = {**repos[root], "homes": got}
        if hasattr(repos, "bump"):
            repos.bump(root)
        await self._push_changes()  # type: ignore[attr-defined]

    def _homes_held_now(self, repo: str) -> str | None:
        """Why this home does nothing on `repo`, without asking the branch: the wait or standing aside on the `host`
        record, else what the last step read."""
        state = (self._homes_rec().get("repos") or {}).get(repo) or {}
        return home_call(HOMES).kept_held(state, repo) or self.__dict__.get("_homes_held", {}).get(repo)

    async def _homes_held_why(self, repo: str) -> str | None:
        """`_homes_held_now` with the branch read first, asked before an act that writes it (§4.4c): a foreign mark
        the step has not seen yet holds too. A branch not read leaves the kept answer."""
        root = self._homes_root(repo)
        if root is None:
            return None
        try:
            if words := (await self._homes(root, "read", repo=repo))["held"]:
                return str(words)
        except Exception:  # noqa: BLE001 — see above; the write's own read fails in its turn
            log.debug("the homes' files of %s could not be read", repo, exc_info=True)
        return self._homes_held_now(repo)

    async def _homes_stop(self, repo: str, teams: list[str]) -> None:
        """The started marks cleared (`stopped: {at, by: taken}`), which the schedule's start leaves alone."""
        rec = self._host_rec.setdefault("teams", {})  # type: ignore[attr-defined]
        stopped = [t for t in teams if teamstore.mark_stopped(rec, t, "taken", now_iso())]
        if stopped:
            log.info("%s: stopped %s, whose work another home has", repo, ", ".join(stopped))
            self.host_store.save(self._host_rec)  # type: ignore[attr-defined]
            await self._push_changes()  # type: ignore[attr-defined]

    async def _homes_end(self, repo: str, teams: list[str], owed: Mapping[str, Any]) -> set[str]:
        """The stage, job and audit sessions of `teams` on `repo` closed, on this home and on its nodes; a worktree with
        unpushed work is kept, as at any close. One started since `owed` was kept has this home's work, and is left.
        Returns the teams with a session that was not closed."""
        unended: set[str] = set()
        if not teams:
            return unended
        made_since = home_call(HOMES).made_since
        for address, s in sorted(self._graph().items()):  # type: ignore[attr-defined]
            if s.team not in teams or not s.stage or s.state in work_mod.DEAD or PurePath(str(s.repo)).name != repo:
                continue
            if made_since(s.created, owed):
                continue
            rid, host = naming.split_address(str(address))
            try:
                if host and host != self.host:  # type: ignore[attr-defined]
                    await self._route_act("close", {"id": str(address)}, None, host)  # type: ignore[attr-defined]
                else:
                    await self.rpc_close(rid)  # type: ignore[attr-defined]
            except RpcError:
                log.warning("%s: the session %s of a team stopped here was not closed", repo, address, exc_info=True)
                unended.add(s.team)
        return unended

    async def _does_shared_work(self, root: str) -> bool | None:
        """Whether this home begins a duty of `root`'s shared work (§4.4c *Work that belongs to no team*), asked once
        duty has something to do, over a tip asked of origin now. None: origin or the branch could not be asked, so
        the duty is not begun and the next pass tries again. A reading that finds a foreign mark or a higher `format`
        runs the homes' step, which begins the wait or the standing aside, and the duty is not begun."""
        if not root:  # a record with no repo has no other home: never read whatever repo this process stands in
            return True
        repo = PurePath(root).name
        left: set[str] = self.__dict__.setdefault("_shared_left", set())  # refused a duty: see `_homes_due_again`
        if self._homes_held_now(repo):
            left.add(root)
            return False
        refused: dict[str, float] = self.__dict__.setdefault("_shared_refused", {})
        if time.monotonic() - refused.get(root, float("-inf")) < NOT_OURS_FOR:
            return False  # a *no* is kept, a *yes* never: it is asked afresh, so no duty begins on an old one
        failed: dict[str, float] = self.__dict__.setdefault("_shared_failed", {})
        if time.monotonic() - failed.get(root, float("-inf")) < NOT_OURS_FOR:
            return None  # an origin that did not answer is not asked again at once
        try:
            got = await self._homes(root, "shared", repo=repo)
        except Exception:  # noqa: BLE001 — a branch not read is no leave to begin; said and tried again
            log.warning("who does the shared work of %s could not be read", root, exc_info=True)
            failed[root] = time.monotonic()
            return None
        if got == home_call(HOMES).CHECK:
            left.add(root)
            await self._homes_step(root)
            return False
        if got != home_call(HOMES).YES:
            left.add(root)
            refused[root] = time.monotonic()
            return False
        return True

    def _shared_asked(self, key: str, root: str) -> bool | None:
        """`_does_shared_work` for a duty begun on the tick, which never waits on origin: the ask runs in a task of its
        own and a later tick reads its answer. `key` is the duty's own, so each reads the answer it asked for. None
        while the ask runs, and where it could not be asked."""
        asks: dict[str, asyncio.Task[tuple[float, bool | None]]] = self.__dict__.setdefault("_shared_asks", {})

        async def ask() -> tuple[float, bool | None]:
            got = await self._does_shared_work(root)
            return time.monotonic(), got

        if (task := asks.get(key)) is not None:
            if not task.done():
                return None
            del asks[key]
            at, got = task.result()
            if got is not True or time.monotonic() - at <= SHARED_YES_FOR:
                return got
        asks[key] = asyncio.create_task(ask(), name=f"shared-{PurePath(root).name}")
        return None

    def _swept_in_half(self, root: str) -> bool:
        """Whether `root`'s day is marked by the `host-log` half alone (`_sweep_root`), which a home given the shared
        work, or a push of the live tag, does not read again (§4.4c: it sweeps in full from the next day)."""
        day = self.__dict__.get("_swept_half", {}).get(root)
        return day is not None and day == self._swept_on.get(root)  # type: ignore[attr-defined]

    def _homes_due_again(self, repo: str, branch: Any) -> None:
        """A duty of `repo`'s that is done once, the day's gate sweep or a rank join, is due again where it was
        refused (another home's work, or this home held back) and this home now does the work (§4.4c *A duty asks
        whose the work is as it begins*)."""
        left: set[str] = self.__dict__.get("_shared_left", set())
        roots = [r for r in left if PurePath(r).name == repo]
        if not roots or self._homes_held_now(repo) or not home_call(HOMES).does_shared(branch.shared, self._homes_id()):
            return
        for root in roots:
            left.discard(root)
            self.__dict__.get("_shared_refused", {}).pop(root, None)
            if not self._swept_in_half(root):  # its log was read today (§4.4c)
                self._swept_on.pop(root, None)  # type: ignore[attr-defined]
        with self.rank_store.lock:  # type: ignore[attr-defined]
            state = self.rank_store.load()  # type: ignore[attr-defined]
            state["flushed"] = []  # the joins left unflushed are found again
            self.rank_store.save(state)  # type: ignore[attr-defined]

    async def _homes_alone(self, root: str) -> None:
        """The homes' step of a repo no pass is taken on, in a task of its own."""
        await self._homes_step(root)

    def _homes_tasks(self, roots: list[Any], passed: Mapping[str, Any]) -> None:
        """A task for the homes' step of every registered checkout but those in `passed`, whose pass runs it first."""
        running: dict[str, asyncio.Task[None]] = self.__dict__.setdefault("_homes_running", {})
        for name in [n for n, t in running.items() if t.done()]:
            del running[name]
        for root in map(str, roots):
            if PurePath(root).name in passed or root in running:
                continue
            step = stall.timed("task · stage", self._homes_alone(root))
            running[root] = asyncio.create_task(step, name=f"homes-{PurePath(root).name}")

    def _homes_predicate(self, repo: str) -> tuple[Any, str]:
        """`(branch, home id)` as the last homes' step read them for `repo`; `(None, "")` before one has."""
        return self.__dict__.get("_homes_read", {}).get(repo) or (None, "")

    async def _homes_look(self, root: str) -> bool:
        """The other homes' reading of `root` taken anew from a tip asked of origin now, and kept where the last step's
        is: what a merge asks before it is made (§4.4c *A claim no team made*). False where it could not be read, and
        the reading kept is left."""
        repo = PurePath(root).name
        try:
            got = await self._homes(root, "read", repo=repo, ask=True)
        except Exception:  # noqa: BLE001 — a branch not read is no leave to merge; said and tried again
            log.warning("what the other machines hold on %s could not be read", root, exc_info=True)
            return False
        self.__dict__.setdefault("_homes_read", {})[repo] = (got["branch"], self._homes_id())
        return True

    async def _homes_start(self, team: str, repo: str, *, person: bool = False) -> None:
        """A Start's part of the homes' files (§4.4c *A team belongs to one home*), before the started mark is set:
        refused with the design's words, or the team listed. `person`: the person pressed it, so it ends a standing
        aside (*Standing aside has no clock*)."""
        root = self._homes_root(repo)
        if root is None:
            return

        async def own() -> dict[str, Any]:  # read in the turn: a **Delete** it waited behind lists nothing again
            set_up = self._homes_set_up(repo, await asyncio.to_thread(settings_mod.read))
            if set_up is not None and team not in set_up:
                raise _TeamGone(f"{team} was not started: it is no longer a team on {repo}")
            return {"marks": copy.deepcopy(self._host_rec.get("teams") or {})}  # type: ignore[attr-defined]

        try:
            refusal = await self._homes(root, "start", in_turn=own, team=team, repo=repo, person=person)
        except _TeamGone:
            raise
        except Exception as e:  # noqa: BLE001 — a branch not read or written refuses the Start in its words
            raise _BranchFailed(f"{team} was not started: {e}") from None
        if refusal:
            raise RpcError(refusal)

    async def _schedule_homes(self, team: str, repo: str) -> tuple[str, str] | None:
        """`_homes_start` for the schedule's start (§6 *Schedule*): None where the team may start, else `(how, words)`,
        `how` what `_schedule_fired` is told: `wait-branch` while the branch is not read or written, or a take-over of
        this home's work is not yet handled, `wait-check` while
        the ten minutes' check of another machine runs on a home not standing aside, `left` for a refusal that waiting
        does not end."""
        try:
            await self._homes_start(team, repo)
        except _BranchFailed as e:
            return "wait-branch", str(e)
        except RpcError as e:
            if str(e) == home_call(HOMES).UNTOLD_WORDS:  # the next step ends it (§4.4c *A home that is gone*)
                return "wait-branch", str(e)
            kept = (self._homes_rec().get("repos") or {}).get(repo) or {}
            waits = str(e) == home_call(HOMES).WAIT_WORDS and not kept.get("aside")
            return ("wait-check" if waits else "left"), str(e)
        return None

    async def _homes_whose(self, team: str, repo: str) -> dict[str, str]:
        """Whose `team` is on `repo`, asked before a read or a write that goes by the team's name (§4.4c): `{kind:
        mine | other | nobody, name}`. A branch that cannot be read, or a repo with no checkout here, reads as mine:
        the act's own reads and writes refuse in their turn."""
        root = self._homes_root(repo)
        if root is not None:
            try:
                return await self._homes(root, "whose", team=team)
            except Exception:  # noqa: BLE001 — see above
                log.debug("whose %s is on %s could not be read", team, repo, exc_info=True)
        return {"kind": "mine", "name": ""}

    async def _homes_delete(self, team: str, repo: str) -> None:
        """**Delete**'s one commit on the branch (§4.4c): the team's flow copy, its place on the list and its open
        jobs' team. Raises where the repo is no registered checkout, or the branch is not written."""
        root = self._homes_root(repo)
        if root is None:
            raise ValueError(f"{repo} is not a registered checkout here")
        await self._homes(root, "delete", team=team)

    def _homes_readings(self) -> dict[str, Any]:
        """Each repo's homes as the homes' step last read them, for the pages (`homes.page_reading`)."""
        read = self.__dict__.get("_homes_read") or {}
        return {repo: home_call(HOMES).page_reading(branch, me, repo) for repo, (branch, me) in sorted(read.items())}

    def _homes_root(self, repo: str) -> str | None:
        return next((str(r) for r in hosts.local_host().repos() if PurePath(str(r)).name == repo), None)

    def _homes_page(self, team: str, repo: str, started: bool = False) -> tuple[bool, str | None]:
        """For a page: whether `team`'s name is this home's on `repo`, and why its **Start** would be refused, both as
        the last homes' step left them, so a page waits for no step and asks origin nothing. A `started` team has no
        **Start** to refuse: only a newer home's `format`, which holds its passes, is said. Before a step has read the
        repo the team is this home's and nothing is refused; the press says why."""
        branch, me = self._homes_predicate(repo)
        mine = branch is None or not home_call(HOMES).not_mine(me, branch)(team)
        kept, key = ("_homes_newer", repo) if started else ("_homes_refused", team)
        return mine, self.__dict__.get(kept, {}).get(key)

    async def _homes_new_id(self) -> str:
        """`--new-id` once it has every repo's turn: a step under way ends first, so its `save` writes back nothing of
        the old id, and the readings taken under that id are dropped."""
        async with self.__dict__.setdefault("_homes_new_id_lock", asyncio.Lock()):
            locks: dict[str, asyncio.Lock] = self.__dict__.setdefault("_homes_locks", {})
            held: list[asyncio.Lock] = []
            try:
                while left := [locks[r] for r in sorted(locks) if locks[r] not in held]:  # one made while we waited
                    for lock in left:
                        await lock.acquire()
                        held.append(lock)
                rec = self._homes_rec()
                hid = home_call(HOMES).new_id(rec, lambda: self.host_store.save(self._host_rec))  # type: ignore[attr-defined]
                for reading in ("_homes_read", "_homes_held", "_homes_newer", "_homes_refused", "_homes_ran"):
                    self.__dict__.pop(reading, None)
                return str(hid)
            finally:
                for lock in held:
                    lock.release()

    async def rpc_repo_homes_act(
        self,
        repo: str = "",
        take_over: str = "",
        new_id: bool = False,
        to: str = "",
        shared_here: bool = False,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao repo homes`' acts, the person's own (§4.4c *A home that is gone*, *Two machines with one id*):
        `take_over` (the other home's name, or `unlisted`) of `repo`, with `to` this home's team that takes what no
        namesake does; `shared_here`, this home does `repo`'s shared work; or `new_id`."""
        agent_common.person_only(
            caller, "take another home's work over, move its shared work or give this home a new id",
            "§4.4c *A home that is gone*",
            self._graph(),  # type: ignore[attr-defined]
        )  # fmt: skip
        if new_id:
            hid = await self._homes_new_id()
            return {"change": f"this home is now {hid}"}
        if not take_over and not shared_here:
            raise RpcError("name the act: take_over, shared_here or new_id")
        root = self._homes_root(repo)
        if root is None:
            raise RpcError(f"{repo} is not a registered checkout here")
        self._op_start("repo_homes_act", f"homes:{repo}")  # type: ignore[attr-defined] — its write leaves memory
        if shared_here:
            got = await self._homes(root, "shared_here", repo=repo)
        else:
            set_up = self._homes_set_up(repo, settings_mod.load()) or []
            got = await self._homes(root, "take_over", name=take_over, repo=repo, set_up=set_up, to=to)
        if "refused" in got:
            raise RpcError(got["refused"])
        await self._homes_step(root)  # the pages' reading, and what is now due on this home
        await self._push_changes()  # type: ignore[attr-defined]
        if shared_here:
            return got
        to_said = f", with what no team of the same name takes to {got['to']}" if got["to"] else ""
        entries = f"{got['entries']} {'entry' if got['entries'] == 1 else 'entries'}"
        jobs = f"{got['jobs']} {'job' if got['jobs'] == 1 else 'jobs'}"
        what = f"{entries} and {jobs} of {', '.join(got['teams']) or 'no team'}"
        shared = "; this home does the shared work now" if got["shared"] else ""
        return {
            **got,
            "change": (
                f"took {what} over from {got['from']}{to_said}{shared}; start the teams when you want them to go on"
            ),
        }

    async def rpc_repo_homes(
        self, repo: str = "", take_over: str = "", to: str = "", caller: Any = None
    ) -> dict[str, Any]:
        """`ao repo homes [<repo>]` (§4.4c): who else works each repo. With `take_over`, what that act on `repo` would
        move, in `preview`. A read."""
        doc = settings_mod.load()
        if take_over:
            root = self._homes_root(repo)
            if root is None:
                raise RpcError(f"{repo} is not a registered checkout here")
            preview = await self._homes(
                root, "take_over_preview", name=take_over, repo=repo, set_up=self._homes_set_up(repo, doc) or [], to=to,
                rows=self._homes_prs(root),
            )  # fmt: skip
            return {"repos": [], "preview": preview}
        names = [repo] if repo else sorted({PurePath(str(r)).name for r in hosts.local_host().repos()})
        rows = []
        for name in names:
            root = self._homes_root(name)
            if root is None:
                if repo:
                    raise RpcError(f"{repo} is not a registered checkout here")
                continue
            try:
                got = await self._homes(root, "view", repo=name, set_up=self._homes_set_up(name, doc) or [])
                stuck = (self._repos.get(root) or {}).get("host_log_stuck")  # type: ignore[attr-defined]
                if stuck:
                    got = {**got, "stuck": stuck}
            except Exception as e:  # noqa: BLE001 — one repo's branch not read is said, not a failed command
                got = {"repo": name, "homes": [], "unlisted": [], "unread": str(e)}
            rows.append(got)
        return {"repos": rows}
