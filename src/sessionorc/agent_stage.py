"""The host agent's two stage calls, `stage_end` and `stage_show` (design §4.9c *An outcome is the session's word,
checked*, §4.7, TD-2050). Their body is `shiftlead.stage_end`, reached through the `shiftlead.home_calls` entry point
because `sessionorc` never imports `shiftlead`; this layer holds what is the home's: who is calling, which entry the
session holds, a thread for the blocking work, and the claim released once the move is written.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import functools
import re
import time
from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError, ThreadPoolExecutor
from datetime import UTC, datetime
from importlib.metadata import entry_points
from pathlib import PurePath
from typing import Any

from sessionorc import (
    agent_common,
    entryid,
    gatesweep,
    hosts,
    naming,
    roomwait,
    seams,
    seats,
    stall,
    teamstore,
    workorders,
)
from sessionorc import queue as queue_mod
from sessionorc import settings as settings_mod
from sessionorc.agent_common import ACT_TIMEOUT, LEASE_TTL, RpcError, _parse, log
from sessionorc.agent_ids import origin_key
from sessionorc.client import AgentError, AgentUnavailable, HomeStopping
from sessionorc.mail import PERSON
from sessionorc.models import Session, lane_refs

GROUP = "shiftlead.home_calls"
NAME = "stage"
FLOW = "flow"
TEAM = "team"
TICK = "stage_tick"
HOMES = "homes"  # `shiftlead.homes` (§4.4c)
JOB_PRS = "job_prs"
LIFTS_MERGE = "lifts_merge"  # the merge gate the lifts pass lands by (`shiftlead.stage_merge`, §4.4, TD-3632)
STAGE_EVERY = 60.0  # seconds between two stage passes at the home (§4.9c *The home acts only where no session will*)
STAGE_CALL_WAIT = ACT_TIMEOUT * 4  # a pass's call on the home's loop: a create waits on its pane
# a job's work order (`workorders.PREFIX`, `PR_PREFIX`) or an audit run's lease, as its session holds it
HELD = re.compile(
    rf"{re.escape(workorders.PREFIX)}[0-9a-f]{{8}}|{re.escape(workorders.PR_PREFIX)}[1-9]\d{{0,6}}|audit:[^/\s]+/[^/\s]+"
    rf"|explain:{entryid.ID}"
)
STAGE_POOL = 4  # the pass's own threads, apart from `to_thread`'s pool, which the RPCs it waits on use


def switching(host_teams: Mapping[str, Any] | None, team: str) -> str | None:
    """The flow a team's switch is under way to, from the home's `host` record (§4.9d *The flow pick and a switch*), or
    None."""
    rec = (host_teams or {}).get(team)
    value = rec.get("switching") if isinstance(rec, Mapping) else None
    return str(value) if value else None


def switched_teams(doc: Mapping[str, Any]) -> dict[str, str]:
    """Every switched team of `settings.yml`, a team whose switch is under way included, to its `repo` (§4.4 *What the
    stage passes tell it*, TD-3025): the teams a stage pass reads or will read again once a switch is made."""
    teams = doc.get("teams")
    return {
        str(team): str(entry.get("repo") or "").strip()
        for team, entry in (teams.items() if isinstance(teams, Mapping) else ())
        if isinstance(team, str) and isinstance(entry, Mapping) and teamstore.switched(doc, team)
    }


def stage_teams(
    doc: Mapping[str, Any], host_teams: Mapping[str, Any] | None = None
) -> dict[str, dict[str, dict[str, Any]]]:
    """The switched teams of `settings.yml` by the registered checkout's name their `repo` holds (§4.9d *Before and
    after the cut-over*): `{repo: {team: its entry}}`, each entry a copy for the pass's thread. A team whose switch is
    under way is left out until it is made, so no pass writes the old flow's copy back over the new."""
    teams = doc.get("teams")
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for team, entry in teams.items() if isinstance(teams, Mapping) else ():
        if isinstance(team, str) and teamstore.switched(doc, team) and not switching(host_teams, team):
            out.setdefault(str(entry["repo"]).strip(), {})[team] = copy.deepcopy(dict(entry))
    return out


def _ledger_failed(reading: Mapping[str, Any]) -> bool:
    """Whether the reading's last read of the ledger failed: an answer job read as *object gone* over a ledger nobody
    read would be closed, so the last reading stands (§4.4b)."""
    led = reading.get("ledger")
    return isinstance(led, Mapping) and "error" in led


def job_readings(reading: Mapping[str, Any]) -> dict[str, Any]:
    """What the built-in seats' jobs read of a repo reading (§4.9c *Two of the five are not seats today*): its work
    orders (the board's open decided lines), its pull request orders and its boards, as copies for the pass's thread,
    the keys `shiftlead.stage_tick.run` takes. None of them where any cannot be judged by: an unserved repo (§5 *The
    seams*), whose lanes read no order, or a reading of the orders, the boards or the pull requests that is missing
    or failed (a board read that failed keeps its last good copy beside its `error`, and is still refused), since a
    job whose object the pass cannot see would read as gone and be closed. A reading with no `pr_orders` at all has
    none: the tick writes that key only once its orders differ from none."""
    if seams.unserved(reading):
        return {}
    wos, bds, prs = reading.get("work_orders"), reading.get("boards"), reading.get("prs")
    pos = reading.get("pr_orders", {})  # a repo never red has no key
    if not all(isinstance(x, Mapping) and "error" not in x for x in (wos, pos, bds, prs)):
        return {}
    if _ledger_failed(reading):  # a moved repo's answered entries are read from it (§4.4b)
        return {}

    def orders(got: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [copy.deepcopy(dict(o)) for o in got.get("orders") or () if isinstance(o, Mapping) and o.get("id")]

    return {
        "orders": [*orders(wos), *copy.deepcopy(workorders.answer_orders(reading))],
        "pr_orders": orders(pos),
        "boards": copy.deepcopy(bds),
    }


def board_orders(reading: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """The open decided lines' work orders of a repo reading, as copies, for rule 13's reading of a repo no team names
    (§4.9e *Rule 13*, TD-2539): from its work orders alone, since that reading closes nothing and needs neither its pull
    requests nor their orders (`job_readings` refuses a repo whose either fails). A moved repo's answered entries are
    among them (`workorders.answer_orders`). None for an unserved repo (§5 *The seams*), whose lanes read no order,
    and for work orders, boards or a ledger missing or failed: the last reading stands."""
    if seams.unserved(reading):
        return None
    wos, bds = reading.get("work_orders"), reading.get("boards")
    if not all(isinstance(x, Mapping) and "error" not in x for x in (wos, bds)) or _ledger_failed(reading):
        return None
    lines = [copy.deepcopy(dict(o)) for o in wos.get("orders") or () if isinstance(o, Mapping) and o.get("id")]  # type: ignore[union-attr]
    return [*lines, *copy.deepcopy(workorders.answer_orders(reading))]


def pr_readings(reading: Mapping[str, Any]) -> dict[str, Any] | None:
    """A repo reading's pull requests, their orders and its ledger entries, as copies, for rule 13's reading of a repo
    no team names (§6 rule 13 *An open pull request, after the cut-over*, TD-3152). None for an unserved repo, and for
    pull requests or orders missing or failed: the last reading stands. A repo never red has no `pr_orders` key."""
    if seams.unserved(reading):
        return None
    prs, pos = reading.get("prs"), reading.get("pr_orders", {})
    if not all(isinstance(x, Mapping) and "error" not in x for x in (prs, pos)):
        return None
    orders = [copy.deepcopy(dict(o)) for o in pos.get("orders") or () if isinstance(o, Mapping) and o.get("id")]
    entries = copy.deepcopy((reading.get("ledger") or {}).get("entries") or [])
    return {"prs": copy.deepcopy(dict(prs)), "orders": orders, "entries": entries}  # type: ignore[arg-type]


def _named(path: Any, name: str) -> bool:
    """Whether a checkout's path is the registered repo `name`, by its last component as the readings name a repo
    (`queue.record_repo`); a node's path is never resolved here."""
    return bool(path) and PurePath(str(path)).name == name


def told(team: str, problems: Any) -> str:
    """The note to the person once a team's flow stops passing its check (§4.9c *A flow that stops passing its check
    keeps its last good version in use*)."""
    lines = [str(p) for p in problems or ()] or ["its check gave no reason"]
    return f"Team {team}'s flow stopped passing its check, so the team keeps running its last good copy.\n" + "\n".join(
        f"- {p}" for p in lines
    )


def refused_words(r: Any) -> str:
    """The note to the person once an entry's act has been refused the same way pass after pass (§4.9c *A refusal that
    stands*)."""
    since = r.since.strftime("%Y-%m-%d %H:%M UTC") if hasattr(r.since, "strftime") else str(r.since)
    return (
        f"The home cannot move {r.tid} (team {r.team}): its {r.act} step was refused on every pass since {since}.\n"
        f"- {r.why}\n"
        "The home keeps trying each pass, and tells you again only if the refusal changes, or comes back after the "
        "step goes through."
    )


def rested_words(step: Any) -> str:
    """The note to the person once an audit's run is lost a second time and the audit rests (§4.9c *Audits start on a
    clock*: *the person is told with one note*)."""
    act = getattr(step, "act", None)
    how = "went silent" if getattr(act, "case", "") == "silent" else "was lost"
    return (
        f"The audit {step.audit} of team {step.team} lost its run twice (the second time, its session {how}), so it "
        "waits for its next clock, counted afresh from now. Nothing needs doing unless it keeps happening."
    )


def own_lease(s: Session, ref: str, now: datetime | None = None) -> bool:
    """Whether `s` holds a live declared claim on `ref`, read as `_lease_holder` reads another's (§4.8 *A claim is a
    lease*): its own `claimed` row, declared, younger than `LEASE_TTL`. `ao stage end` hands it down, so an end between
    an offer's create and its record is told to run it again (§4.9c act 5, TD-2587)."""
    at = now or datetime.now(UTC)
    for e in s.progress:
        if e.ref == ref and e.status == "claimed" and getattr(e, "source", None) == "declared":
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                if at - _parse(e.at) < LEASE_TTL:
                    return True
    return False


# Each module found and loaded, by name, for the process's life (§4.4 *A home call's module is found once*): a search
# reads the entry points of every installed package. Read from worker threads too; two at once load the same module.
_found: dict[str, Any] = {}


def home_call(name: str) -> Any:
    """The module the group names `name`, or a refusal naming the install that lacks it. Kept once found, so only a
    name not found, or a module that would not load, is searched for again."""
    if name in _found:
        return _found[name]
    for ep in entry_points(group=GROUP):
        if ep.name != name:
            continue
        try:
            module = ep.load()
        except Exception as e:  # noqa: BLE001 — a broken module refuses this call and never takes the agent down
            log.exception("the %s entry point %s failed to load", GROUP, name)
            raise RpcError(f"the {name} code could not be loaded ({type(e).__name__}): reinstall shiftlead") from None
        _found[name] = module
        return module
    raise RpcError(f"this install has no {GROUP} entry point {name}: reinstall shiftlead, then try again")


STOPPED = object()  # a repo's pass the home's stop ended (`_stage_thread`): nothing of it is taken


def _stage_thread(calls: Any, root: str, args: dict[str, Any]) -> Any:
    """One repo's stage pass, in its thread: `calls.call(**args)`, or `STOPPED` where the home stopped under it. A
    stopping home ends the whole pass at its first call on the home, its sweeps, jobs and audits alike, with this one
    line and no traceback (TD-3116); what the pass had written stands, and the next start's first pass reads it."""
    try:
        return calls.call(**args)
    except HomeStopping as e:
        log.info("the stage pass of %s stopped: %s", root, e)
        return STOPPED


def stage_calls() -> Any:
    """The module holding the stage calls."""
    return home_call(NAME)


def held_ref(ref: str, *, jobs: bool = False) -> bool:
    """Whether `ref` is what a stage's session holds: an entry; with `jobs`, also a built-in seat's job's work order
    (`board:<8 hex>`, `pr:<n>`, §4.9d *How each one runs*) or an audit run's lease (`audit:<team>/<audit>`, §4.9c
    *Audits start on a clock*), whose outcomes the body takes too (TD-2053)."""
    if entryid.is_id(ref):
        return True
    return jobs and bool(HELD.fullmatch(ref))


def _run_fields(s: Session) -> dict[str, Any]:
    """What a stage row's `run` copies from the ending session's record (§4.9c *Each holder leaves a `run`*), a node's
    session's as the home mirrors it: its model, tool and version, `login` (None on a profile's launch) and
    `login_moves` (`[]` where it made no move), `created` and the home's `person_asks`."""
    return {
        "model": s.model,
        "tool": s.adapter,
        "tool_version": s.tool_version,
        "login": getattr(s, "login", None),
        "login_moves": getattr(s, "login_moves", None),
        "created": s.created,
        "person_asks": s.person_asks,
    }


class StageMixin:
    def _stage_entry(self, s: Any, *, jobs: bool = False) -> str:
        """The one entry a stage's session holds: its lane is that entry (§4.8). With `jobs`, a job's work order or an
        audit run's lease is held as well: `ao stage end` takes their outcomes, and `ao stage show` an entry's alone."""
        refs = [r for r in lane_refs(s.lane or []) if held_ref(r, jobs=jobs)]
        if len(refs) != 1:
            raise RpcError("this session holds no stage: `ao stage end` is run by a stage's own session")
        return refs[0]

    @staticmethod
    def _holds_stage(s: Any) -> bool:
        """Whether `s` is a stage's, a job's or an audit's session: a team's, no seat, its lane one entry, one job's
        work order or one audit run's lease (§4.8; §4.9e: each ends by `ao stage end`, never a restart)."""
        refs = [r for r in lane_refs(s.lane or []) if held_ref(r, jobs=True)]
        return bool(s.team) and s.seat is None and not s.builtin and len(refs) == 1

    def _keep_notices(self, root: str, notices: Any) -> bool:
        """What the stage pass read of the repo at `root`'s notices (§4.4b), kept and never stored. Whether it changed
        what is kept; None, a repo not read, keeps the last reading."""
        if not isinstance(notices, list):
            return False
        kept: dict[str, Any] = self.__dict__.setdefault("_notices", {})
        got = [dict(n) for n in notices if isinstance(n, Mapping)]
        if kept.get(root, []) == got:
            return False
        if got:
            kept[root] = got
        else:
            kept.pop(root, None)
        return True

    async def _push_notices(self, root: str) -> None:
        """`repos` pushed for a repo whose notices changed: they are laid on the view, so its count moves."""
        if root in self._repos:  # type: ignore[attr-defined]
            self._repos.bump(root)  # type: ignore[attr-defined]
            await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})  # type: ignore[attr-defined]

    async def rpc_notice_offer(self, root: str, key: str, caller: Any = None) -> dict[str, Any]:
        """**Offer it again** on a job's notice (design §4.5a, §4.4b): the record's wait and counts cleared, so the job
        is offered afresh. The person's own."""
        agent_common.person_only(caller, "offer a job again", "§4.4b", self._graph())  # type: ignore[attr-defined]
        return await self._notice_press(root, key, "offer", "")

    async def rpc_notice_dismiss(self, root: str, key: str, reason: str, caller: Any = None) -> dict[str, Any]:
        """**Dismiss** on a notice (design §4.5a, §4.4b): kept on the record, standing until the reason changes. The
        person's own."""
        agent_common.person_only(caller, "dismiss a notice", "§4.4b", self._graph())  # type: ignore[attr-defined]
        return await self._notice_press(root, key, "dismiss", reason)

    async def _notice_press(self, root: str, key: str, action: str, reason: str) -> dict[str, Any]:
        """The press's write on the record, on the state branch, as an operation (§4.4 *A press is an operation*)."""
        root, key = str(root), str(key)
        notice = next((n for n in (self.__dict__.get("_notices") or {}).get(root, ()) if n.get("key") == key), None)
        if notice is None:
            raise RpcError(f"no notice {key!r}: it has left")
        if on := notice.get("press_on"):  # another home holds its record (§4.4c)
            raise RpcError(f"press it on {on}")
        if words := await self._homes_held_why(PurePath(root).name):  # type: ignore[attr-defined]
            raise RpcError(words)  # a home held back writes nothing (§4.4c)
        calls = home_call(TICK)
        pool = await self._stage_end_pool(root)
        async with self._applying_mark(root, f"notice:{key}", action):  # type: ignore[attr-defined]
            got = await asyncio.get_running_loop().run_in_executor(
                pool, functools.partial(calls.notice_press, root, key, action, str(reason))
            )
            if "refused" in got:
                raise RpcError(str(got["refused"]))
            self._keep_notices(root, [n for n in self._notices.get(root, ()) if n.get("key") != key])  # type: ignore[attr-defined]
        return got

    async def rpc_stage_end(
        self,
        id: str,
        outcome: str,
        reason: str = "",
        caller: Any = None,
        findings: int | None = None,
        blocking: int | None = None,
        filing: int | None = None,
        waive: str | None = None,
        fix_pr: int | None = None,
        question: str | None = None,
        can_ask: bool = False,
        explanation: str | None = None,
    ) -> dict[str, Any]:
        """`ao stage end <outcome> [--reason] [--question <file>] [--findings <n> [--blocking <m>]] [--filing <n>]
        [--waive <file>] [--fix-pr <n>]`: only the session itself may end its stage, and the entry is the one it holds.
        The body checks the outcome's fact, a review's counts, an audit's filing and fix pull requests (TD-3038,
        TD-3039) and its waivers (`waive`, the file's text), the question an end to the person carries (`question`, the
        file's text, asked for only of a client that says it can send one, `can_ask`, TD-3413), and writes the move;
        `explanation` is the explainer's file (§4.9i, TD-4167); a
        refusal changes nothing."""
        s = self._find(id)  # type: ignore[attr-defined]
        if not self._is_self(s, caller):  # type: ignore[attr-defined]
            raise RpcError("this entry is not yours: a stage is ended by the session that holds it")
        tid = self._stage_entry(s, jobs=True)
        calls = stage_calls()
        root, seen = await self._stage_place(s)
        pool = await self._stage_end_pool(root)
        address = self._address(s)  # type: ignore[attr-defined]
        repo = PurePath(root).name
        home = self._homes_id()  # type: ignore[attr-defined]
        # what another live session of this repo claims, which an audit's and a filing job's end read (§4.9c *A later
        # run adds to an open entry in place of filing another*, TD-4408)
        of_repo = self._claim_repo(s)  # type: ignore[attr-defined]
        claimed = tuple(ref for o, ref, _ in self._live_claims(repo=of_repo) if o.id != s.id)  # type: ignore[attr-defined]
        body = functools.partial(
            calls.call,
            claimed=claimed,
            repos=await asyncio.to_thread(lambda: hosts.local_host().repos()),
            root=root,
            directory=s.dir,
            team=s.team,
            tid=tid,
            caller=address,
            outcome=outcome,
            reason=reason,
            seen=seen,
            session=_run_fields(s),
            spent=lambda: seats.record_reading(self._seats, s.id)["models"],  # type: ignore[attr-defined]
            findings=findings,
            blocking=blocking,
            leased=own_lease(s, tid),
            whose=functools.partial(self._outside, root),  # type: ignore[attr-defined]
            home=home,
            held=self._homes_held_now(repo),  # type: ignore[attr-defined]
            **({"filing": filing} if filing is not None else {}),
            **({"waive": waive} if waive is not None else {}),
            **({"fix_pr": fix_pr} if fix_pr is not None else {}),
            **({"question": question} if question is not None else {}),
            **({"can_ask": True} if can_ask else {}),
            **({"explanation": explanation} if explanation is not None else {}),
        )
        # on its origin's own thread, so ends waiting for one repo's lock hold no thread a create or another repo needs
        got = await asyncio.get_running_loop().run_in_executor(pool, body)
        if "refused" in got:
            raise RpcError(str(got["refused"]))
        if any(e.ref == tid and e.status == "claimed" for e in s.progress):
            await self.rpc_progress(address, ref=tid, status="done", caller=caller)  # type: ignore[attr-defined]
        return got

    async def _stage_end_pool(self, root: str) -> ThreadPoolExecutor:
        """The one thread an origin's `ao stage end` calls are taken on, one after another (§4.9c act 5, TD-2587). The
        origin's key is found once for each checkout's path (`origin_key`, its git read on the default pool) and kept;
        a path whose origin cannot be read refuses the end with the reason."""
        keys: dict[str, str] = self.__dict__.setdefault("_stage_end_keys", {})
        key = keys.get(root)
        if key is None:
            url = await asyncio.to_thread(gatesweep.origin_url, root)
            if not url:
                raise RpcError(f"the home cannot place this end: {root} has no origin it can read, so it has no repo")
            key = keys[root] = origin_key(url)
        pools: dict[str, ThreadPoolExecutor] = self.__dict__.setdefault("_stage_end_pools", {})
        pool = pools.get(key)
        if pool is None:
            pool = pools[key] = ThreadPoolExecutor(1, thread_name_prefix="stage-end")
        return pool

    async def _stage_place(self, s: Any) -> tuple[str, dict[str, Any] | None]:
        """`(the home's checkout of s's repo, s's worktree as its node read it)`; for a session here, its own repo and
        None. A node's paths mean nothing here, so its repo is found by origin among the home's registered checkouts."""
        if s.host == self.host:  # type: ignore[attr-defined]
            return s.repo or s.dir, None
        seen = await self._ask_node(s.host, "stage_worktree", dir=s.dir)  # type: ignore[attr-defined]
        if not isinstance(seen, dict):
            raise RpcError(f"{s.host} answered with no reading of {s.dir}")
        if "refused" in seen:
            raise RpcError(f"{s.host}: {seen['refused']}")
        if not seen.get("origin"):
            raise RpcError(f"{s.dir} on {s.host} has no origin remote: the home cannot find its repo")
        root, _key, _name = await self._ids_repo(  # type: ignore[attr-defined]
            origin_key(str(seen["origin"])), time.monotonic() + ACT_TIMEOUT
        )
        return root, seen

    async def rpc_stage_show(
        self, id: str | None = None, entry: str | None = None, repo: str | None = None, closed: bool = False
    ) -> dict[str, Any]:
        """`ao stage show [TD-n]`: the entry's record; with no id, the one the session holds. From a person's shell
        there is no session: it names the entry, and `repo` is the registered checkout it was run in (§4.7). `closed`
        reads the entry's closed copies instead, which it must name (`ao stage show --closed TD-n`)."""
        if closed and not entry:
            raise RpcError("name the entry whose closed copies to print: ao stage show --closed TD-n")
        if id:
            s = self._find(id)  # type: ignore[attr-defined]
            root, _seen = await self._stage_place(s)
            tid = entry or self._stage_entry(s)
            here = PurePath(root).name
        else:
            from sessionorc.agent import _registered_checkout  # the agent imports this mixin

            checkout = await asyncio.to_thread(_registered_checkout, repo)
            if not entry or checkout is None:
                raise RpcError("name the entry and a registered repo, or run this inside a stage's session")
            tid, root = entry, str(checkout)
            here = PurePath(root).name
        if entry:  # typed: the entry's own spelling, and its repo's records where it is another repo's
            other, _, tid = self._typed_ref(tid, here).rpartition("#")  # type: ignore[attr-defined]
            if other:
                names = queue_mod.repo_roots(self._repos)  # type: ignore[attr-defined]
                root = names.get(other.rpartition("/")[2], root)
        got = await asyncio.to_thread(stage_calls().show, root=root, tid=tid, closed=bool(closed))
        if "refused" in got:
            raise RpcError(str(got["refused"]))
        return got

    # the stage pass (§4.9c *The home acts only where no session will*, TD-2051): one detached pass at the home after
    # the cut-over, at most once a minute, never two at once; it hands each repo with switched teams to a thread of
    # its own and does not wait for it, so one repo's slow act holds back no other's, and a repo whose last thread has
    # not ended is left out until it has (TD-2600)
    _stage_task: asyncio.Task[None] | None = None
    _stage_at = float("-inf")
    # every switched team by its repo, as the last pass read `settings.yml`; None until a pass since the start has read
    # it, which holds every record with a `team` from the forget pass (§4.4 *What the stage passes tell it*, TD-3025)
    _stage_teams: dict[str, str] | None = None

    def _stage_due(self) -> None:
        """The tick's start of the stage pass: the home's, after the cut-over, once `STAGE_EVERY` has passed since the
        last began and that one has ended. The pass ends once it has handed out each repo's thread, never waiting for
        one (`_stage_running`), so this clock is the repos' own: a repo is begun again at the first pass after its
        last thread ended."""
        if self.mode != "home" or not self._first_shape_off:  # type: ignore[attr-defined]
            return
        if self._stage_task is not None and not self._stage_task.done():
            return
        if time.monotonic() - self._stage_at < STAGE_EVERY:
            return
        self._stage_at = time.monotonic()
        self._stage_task = asyncio.create_task(stall.timed("task · stage", self._stage_pass()))

    async def _stage_pass(self) -> None:
        """One pass over every repo with switched teams, each handed to a task of its own (`_stage_repo`) that runs
        `shiftlead.stage_tick.run` in a thread, whose gate can take as long as the cadence check. The pass does not
        wait for those tasks: a repo whose last task is still running is left out of this pass (TD-2600), so no repo is
        ever in two passes at once and one repo's slow pass delays no other's. What only the home holds is read here,
        on the loop, and handed over as copies: the repo facts of `_refresh_repos`' last reading (a repo not read yet
        waits for it; one that reads unserved hands over its lack's words, so its teams start and gate nothing,
        TD-2936), the graph, the nodes whose snapshot has arrived, every node's checkouts of the repo and the `host`
        record's teams, and what the built-in seats' jobs read of it (`job_readings`)."""
        began = datetime.now(UTC)  # the forget pass's reading of each team is judged from here (TD-3025)
        try:
            doc = await asyncio.to_thread(settings_mod.read)
            roots = await asyncio.to_thread(lambda: hosts.local_host().repos())
            host_teams = copy.deepcopy(self._host_rec.get("teams") or {})  # type: ignore[attr-defined]
            if doc is None:  # no team to pass over, so the homes' step is run by itself for every repo (§4.4c)
                self._homes_tasks(roots, {})  # type: ignore[attr-defined]
                return
            # every switched team, a switching one included, by its repo: the teams a stage record may name (§4.4
            # *What the stage passes tell it*, TD-3025)
            self._stage_teams = switched_teams(doc)
            await self._drop_taken()
            by_repo = stage_teams(doc, host_teams)
            calls = home_call(TICK)
            # every repo no pass is taken on runs the homes' step in a task of its own, a switching team's among them
            self._homes_tasks(roots, by_repo)  # type: ignore[attr-defined]
            await self._unteamed_waits(calls, doc, by_repo, roots)
            if not by_repo:
                return
            graph = copy.deepcopy(self._graph())  # type: ignore[attr-defined]
            disk_full = self._disk_full()
            snapshotted = frozenset(self._intent_sent)  # type: ignore[attr-defined]
            kept: dict[str, Any] = self.__dict__.setdefault("_stage_kept", {})
            call = self._stage_call(asyncio.get_running_loop())
            running = self._stage_running()
            renewed = False
            for name, teams in sorted(by_repo.items()):
                if name in running:  # its last pass has not ended: begun again at the first pass after it has
                    renewed = self._room_renew(name) or renewed
                    continue
                local = [r for r in roots if _named(r, name)]
                if not local:
                    log.warning("the stage pass: no registered checkout is %s, named by %s", name, ", ".join(teams))
                    continue
                root = local[0]
                reading = self._repos.get(root)  # type: ignore[attr-defined]
                if not reading:
                    continue
                registries: dict[str, list[str]] = {}  # each node's registry's checkouts of the repo, apart (TD-2417)
                checkouts = {self.host: local, **await self._stage_nodes(name, graph, registries)}  # type: ignore[attr-defined]
                args = {
                    "root": root,
                    "teams": teams,
                    "entries": copy.deepcopy((reading.get("ledger") or {}).get("entries") or []),
                    "prs": copy.deepcopy(reading.get("prs")),
                    "graph": graph,
                    "snapshotted": snapshotted,
                    "checkouts": checkouts,
                    "registries": registries,
                    "host_teams": host_teams,
                    "disk_full": disk_full,
                    # whose a pull request read by the act that sets a build's work aside is (§4.9c, TD-3150)
                    "whose": functools.partial(self._outside, root),  # type: ignore[attr-defined]
                    "local": self.host,  # type: ignore[attr-defined]
                    "call": call,
                    "kept": kept.setdefault(root, calls.Kept()),
                    **job_readings(reading),
                }
                # an unserved repo's teams start nothing and gate nothing while it reads so (§4.9d, TD-2936)
                if lack := seams.unserved(reading):
                    args["unserved"] = lack
                started = frozenset(t for t in teams if not lack and teamstore.started(host_teams, t))
                jobs = args.get("orders") is not None and args.get("pr_orders") is not None
                self.__dict__.setdefault("_stage_covers", {})[name] = roomwait.covers(teams, started, jobs)
                repos_pass = self._stage_repo(calls, root, args, began, name=name)
                running[name] = asyncio.create_task(stall.timed("task · stage", repos_pass), name=f"stage-pass-{name}")
            if renewed:
                self.host_store.save(self._host_rec)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 — a pass that fails is a log line and the next minute's retry
            log.exception("the stage pass failed")

    async def _drop_taken(self) -> None:
        """A repo no switched team names loses the pass's answer and its marks, a claim's too, since no launcher works
        there (design §4.4 *Work already begun is counted apart*)."""
        named = set((self._stage_teams or {}).values())
        for name in [n for n in self._taken if n not in named]:  # type: ignore[attr-defined]
            del self._taken[name]  # type: ignore[attr-defined]
        for name in [n for n in self._claims_refused if n not in named]:  # type: ignore[attr-defined]
            del self._claims_refused[name]  # type: ignore[attr-defined]
        for name in [n for n in self._explained if n not in named]:  # type: ignore[attr-defined]
            del self._explained[name]  # type: ignore[attr-defined]
        for root, reading in list(self._repos.items()):  # type: ignore[attr-defined]
            entries = (reading.get("ledger") or {}).get("entries") or []
            marked = any(isinstance(e, dict) and (e.get("taken") or e.get("explained")) for e in entries)
            if PurePath(root).name not in named and marked:
                await self._retake(root)  # type: ignore[attr-defined]

    def _stage_running(self) -> dict[str, asyncio.Task[None]]:
        """Each repo's stage pass still running, by the repo's name; one that has ended is dropped here."""
        tasks: dict[str, asyncio.Task[None]] = self.__dict__.setdefault("_stage_repos", {})
        for name in [n for n, t in tasks.items() if t.done()]:
            del tasks[name]
        return tasks

    async def _unteamed_waits(
        self, calls: Any, doc: Mapping[str, Any], by_repo: Mapping[str, Any], roots: list[Any]
    ) -> None:
        """Rule 13's reading of the decided lines' jobs (`_board_waits`), and of what each open pull request's work
        waits on (`_pr_waits`, §6 rule 13, TD-3152: its records read the same way by `stage_tick.unteamed_pr_waits`,
        from the pull requests and their orders, `pr_readings`), where the stage pass does not read them (§4.9e
        *Rule 13*, TD-2539). A repo that left the roster drops its reading, and so does one a team names that the pass
        does not read this minute (a switch under way, a team not switched): it reports none of its lines until a pass
        reads it. After the cut-over a registered repo that no team names at all is read here, its job records with no
        team started (`stage_tick.unteamed_waits`), so each line no record says otherwise of reads *no team of <repo>
        is started*; one whose work orders or boards (`board_orders`, never its pull requests) or records cannot be
        read, or that is unserved, keeps its last reading."""
        teams = doc.get("teams")
        named = {
            str(e.get("repo") or "").strip()
            for e in (teams.values() if isinstance(teams, Mapping) else ())
            if isinstance(e, Mapping)
        }
        names = {PurePath(str(r)).name: str(r) for r in roots}
        kept: dict[str, Any] = self.__dict__.setdefault("_board_waits", {})
        kept_prs: dict[str, Any] = self.__dict__.setdefault("_pr_waits", {})
        for held in (kept, kept_prs):
            for name in list(held):
                if name not in names or (name in named and name not in by_repo):
                    del held[name]
        if not self._first_shape_off:  # type: ignore[attr-defined]
            return
        # until a step has read a repo's branch nothing says whose a team is (§4.4c): the last reading stands, and a
        # home held back writes no notice
        ran = self.__dict__.get("_homes_ran", ())
        read = {n: r for n, r in names.items() if r in ran}
        await self._unteamed_notices(
            calls,
            {n: r for n, r in read.items() if not self._homes_held_now(n)},  # type: ignore[attr-defined]
            named,
        )
        for name, root in sorted(read.items()):
            if name not in named:
                await self._unteamed_read(calls, name, root)

    async def _unteamed_read(self, calls: Any, name: str, root: str) -> None:
        """Rule 13's reading of one repo whose records are read with no team started: its decided lines' jobs into
        `_board_waits` and its open pull requests' work into `_pr_waits`. A reading that fails, or a repo not read,
        keeps the last one."""
        reading = self._repos.get(root) or {}  # type: ignore[attr-defined]
        # an unread or unserved reading: the last reading stands
        orders, prs = board_orders(reading), pr_readings(reading)
        for field, call, args in (
            ("_board_waits", getattr(calls, "unteamed_waits", None), None if orders is None else (orders,)),
            (
                "_pr_waits",
                getattr(calls, "unteamed_pr_waits", None),
                None if prs is None else (prs["prs"], prs["orders"], prs["entries"]),
            ),
        ):
            if call is None or args is None:
                continue
            branch_of_homes, home = self._homes_predicate(name)  # type: ignore[attr-defined]
            seen = {"branch_of_homes": branch_of_homes, "home": home} if branch_of_homes is not None else {}
            if seen and field == "_pr_waits":  # what a session here holds is read here (§4.4c *Stuck work*, 2)
                seen["held_prs"] = self._held_prs(root)
            try:
                got = await asyncio.to_thread(call, root, *args, local=self.host, **seen)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 — one repo's failure never stops another's reading
                log.exception("rule 13's reading of %s failed", root)
                continue
            if isinstance(got, Mapping):
                waits: dict[str, Any] = self.__dict__.setdefault(field, {})
                waits[name] = {str(k): dict(v) for k, v in got.items() if isinstance(v, Mapping)}

    def _held_prs(self, root: str) -> frozenset[int]:
        """The open pull requests of `root` that a session this home knows of holds."""
        rows = (((self._repos.get(root) or {}).get("prs") or {}).get("open")) or []  # type: ignore[attr-defined]
        records = [r for r in self._graph().values() if r.repo == root]  # type: ignore[attr-defined]
        return frozenset(
            row["number"]
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("number"), int)
            if any(workorders.holds_pr(r, row) for r in records)
        )

    async def _unteamed_notices(self, calls: Any, names: Mapping[str, str], named: set[str]) -> None:
        """The notices of each registered repo no team names, its records' and the old lines' (§4.4b holds in every
        repo). A repo whose orders or boards cannot be read keeps its last reading."""
        for name, root in sorted(names.items()):
            if name not in named:
                await self._unteamed_notice(calls, name, root)

    async def _unteamed_notice(self, calls: Any, name: str, root: str) -> None:
        """One repo's notices, read with no team's flow."""
        read = getattr(calls, "unteamed_notices", None)
        reading = self._repos.get(root) or {}  # type: ignore[attr-defined]
        orders, boards = board_orders(reading), reading.get("boards")
        if read is None or orders is None:
            return
        branch_of_homes, home = self._homes_predicate(name)  # type: ignore[attr-defined]
        seen = {"branch_of_homes": branch_of_homes, "home": home} if branch_of_homes is not None else {}
        try:
            prs = copy.deepcopy(reading.get("prs"))
            got = await asyncio.to_thread(read, root, orders, copy.deepcopy(boards), prs, **seen)
        except Exception:  # noqa: BLE001 — one repo's failure never stops another's reading
            log.exception("the notices of %s could not be read", root)
            return
        if self._keep_notices(root, got):
            await self._push_notices(root)

    async def _stage_nodes(
        self, name: str, graph: Mapping[str, Session], registries: dict[str, list[str]] | None = None
    ) -> dict[str, list[str]]:
        """Each node's checkouts of the repo `name`: its roster's, and the repos its sessions work in, so a roster
        that did not answer still names where they are. A node with none of either is left out, but for one whose
        roster gave nothing at all, which is named with what its sessions show, so its holders read as unknown while
        its snapshot has not arrived. `registries`, where given, is filled with each node's roster's checkouts of the
        repo alone, which a switched team's checkout on the node is read from first (`org.with_switched`)."""
        nodes = set(hosts.nodes()) | set(self.remote)  # type: ignore[attr-defined]
        nodes.discard(self.host)  # type: ignore[attr-defined]
        out: dict[str, list[str]] = {}
        for node in sorted(nodes):
            roster = await self._host_roster(node)  # type: ignore[attr-defined]
            paths = [str(r) for r in roster if _named(r, name)]
            if registries is not None and paths:
                registries[node] = list(paths)
            for address, s in graph.items():
                at = naming.split_address(address)[1]
                if at == node and _named(s.repo, name) and str(s.repo) not in paths:
                    paths.append(str(s.repo))
            if paths or not roster:
                out[node] = paths
        return out

    def _room_renew(self, name: str) -> bool:
        """A repo left out because its last pass is still running keeps the refs that pass will read again (§4.9 *A
        ref's time, and its lapse*, TD-2887): `kept` set to now on each ref its last returned pass held, whose scope
        the running pass covers and that has not lapsed. Whether any changed; the caller saves the record once."""
        covers = (self.__dict__.get("_stage_covers") or {}).get(name)
        if not covers:
            return False
        new = roomwait.renew(self._host_rec.get("room_waits"), name, covers, datetime.now(UTC))  # type: ignore[attr-defined]
        if new is None:
            return False
        self._host_rec["room_waits"] = new  # type: ignore[attr-defined]
        return True

    async def _stage_repo(  # noqa: C901 — TD-3724
        self, calls: Any, root: str, args: dict[str, Any], began: datetime | None = None, name: str | None = None
    ) -> None:
        """One repo's pass in a thread, then the person told once of each team whose flow newly fails its check, of
        each entry whose act's refusal has newly come to stand, and of each audit that rested at its second loss. What
        its jobs' pass read of each decided line's job, and what it read of each open pull request's work once every
        sweep was done, are kept for rule 13 (`_board_waits`, `_pr_waits`, by the root's name); the entries it read as
        begun are kept (`_taken`) and every checkout of the repo marked again, a pass that read none included (§4.4
        *Work already begun is counted apart*); and
        what it read of each team's holders for the forget pass (`_stage_holds`, by team, with `began`, TD-3025)."""
        repo = name or PurePath(root).name
        homes = await self._homes_step(root)  # type: ignore[attr-defined] — before any act of this repo's pass (§4.4c)
        branch_of_homes, home = self._homes_predicate(repo)  # type: ignore[attr-defined]
        if homes is not None and homes.held:  # no pass at all: rule 13 keeps reading it, as held back
            return
        # this home's id whatever was read: a shared duty asks `shared.json` in its own write's span (§4.4c)
        args = {**args, "home": self._homes_id()}  # type: ignore[attr-defined]
        args["live_commit"] = self._live_commits().get(repo, "") if getattr(self, "_promotes_read", False) else ""  # type: ignore[attr-defined]
        if branch_of_homes is not None:
            elsewhere = home_call(HOMES).not_mine(home, branch_of_homes)
            args = {
                **args,
                "teams": {t: e for t, e in args["teams"].items() if not elsewhere(t)},
                # this home's teams, a switching one's among them, which a `Team:` line is read against (§4.4c)
                "home_teams": tuple(sorted(t for t, r in (self._stage_teams or {}).items() if r == repo)),
                "branch_of_homes": branch_of_homes,
            }
            if not args[
                "teams"
            ]:  # every team here is another's or nobody's: rule 13 reads the repo as one no team names
                await self._unteamed_read(calls, repo, root)
                await self._unteamed_notice(calls, repo, root)
                return
        try:
            pool = self.__dict__.get("_stage_pool")
            if pool is None:
                pool = self.__dict__["_stage_pool"] = ThreadPoolExecutor(STAGE_POOL, thread_name_prefix="stage-pass")
            got = await asyncio.get_running_loop().run_in_executor(
                pool, functools.partial(stall.threaded("stage", _stage_thread), calls, root, args)
            )
        except Exception:  # noqa: BLE001 — one repo's failure never stops another's pass
            log.exception("the stage pass of %s failed", root)
            got = None  # its claims are marked afresh all the same
        if got is STOPPED:
            return
        holds = getattr(got, "holds", None)
        if began is not None and isinstance(holds, Mapping):  # team by team: one left out keeps its older reading
            kept_holds: dict[str, Any] = self.__dict__.setdefault("_stage_holds", {})
            for team, tp in holds.items():
                kept_holds[str(team)] = (
                    began,
                    frozenset(getattr(tp, "holders", ()) or ()),
                    frozenset(getattr(tp, "closing", ()) or ()),
                )
        if self._keep_notices(root, getattr(got, "notices", None)):
            await self._push_notices(root)
        # rule 13's reading of the lines' jobs (§4.9e *Rule 13*, TD-2539) and of the pull requests' work (TD-3152)
        for field, kept_as in (("board_waits", "_board_waits"), ("pr_waits", "_pr_waits")):
            waits = getattr(got, field, None)
            if isinstance(waits, Mapping):
                self.__dict__.setdefault(kept_as, {})[PurePath(root).name] = {
                    str(k): dict(v) for k, v in waits.items() if isinstance(v, Mapping)
                }
        taken = getattr(got, "taken", None)
        if isinstance(taken, Mapping):
            self._taken[repo] = {str(k): dict(v) for k, v in taken.items() if isinstance(v, Mapping)}  # type: ignore[attr-defined]
        explained = getattr(got, "explained", None)
        if isinstance(explained, Mapping):
            self._explained[repo] = {str(k): dict(v) for k, v in explained.items() if isinstance(v, Mapping)}  # type: ignore[attr-defined]
        refused = getattr(got, "start_refused", None)
        if isinstance(refused, Mapping):
            self._claims_refused[repo] = {str(k): str(v) for k, v in refused.items()}  # type: ignore[attr-defined]
        for r in [r for r in list(self._repos) if PurePath(r).name == repo]:  # type: ignore[attr-defined]
            await self._retake(r)  # type: ignore[attr-defined]
        self._room_taken(root, got, repo, args)
        for team, problems in sorted((getattr(got, "tell", None) or {}).items()):
            try:
                self._system_note(PERSON, told(team, problems), team=team, fold=f"flow-check:{team}")  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 — a note that cannot be written is a log line, never the pass
                log.exception("the stage pass could not tell the person of %s's flow", team)
        for r in getattr(got, "refused", None) or ():
            try:
                self._system_note(PERSON, refused_words(r), team=r.team, fold=f"refused:{r.team}:{r.tid}")  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 — as above
                log.exception("the stage pass could not tell the person of %s's refusal", r.tid)
        for step in getattr(got, "audits", None) or ():
            if not getattr(step, "tell", False):
                continue
            try:
                self._system_note(
                    PERSON, rested_words(step), team=step.team, fold=f"audit-rested:{step.team}:{step.audit}"
                )  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 — as above
                log.exception("the stage pass could not tell the person of audit %s/%s", step.team, step.audit)

    def _room_taken(self, root: str, got: Any, name: str, args: Mapping[str, Any] | None = None) -> None:
        """What one repo's pass held for room, did not read and settled (§4.9 *What waits is said*, TD-2512), taken
        when its pass returns and merged into the host record's `room_waits` (TD-2887): a team the pass was not handed,
        or was handed stopped, settles its refs. A log line per host the pass held a start on."""
        held = [h for h in getattr(got, "held", None) or () if isinstance(h, Mapping)]
        started: frozenset[str] | None = None
        if args is not None and isinstance(args.get("teams"), Mapping):
            started = frozenset(t for t in args["teams"] if teamstore.started(args.get("host_teams"), t))
        old = self._host_rec.get("room_waits") or {}  # type: ignore[attr-defined]
        new = roomwait.merge(
            old,
            name,
            held,
            tuple(getattr(got, "unread_refs", None) or ()),
            tuple(getattr(got, "settled", None) or ()),
            started,
            datetime.now(UTC),
        )
        if new != old:
            if new:
                self._host_rec["room_waits"] = new  # type: ignore[attr-defined]
            else:
                self._host_rec.pop("room_waits", None)  # type: ignore[attr-defined]
            try:
                self.host_store.save(self._host_rec)  # type: ignore[attr-defined]
            except OSError:
                log.exception("saving room_waits failed")
        by_host: dict[str, list[dict[str, Any]]] = {}
        for h in held:
            room = h.get("room") if isinstance(h.get("room"), Mapping) else {}
            by_host.setdefault(str(room.get("host") or ""), []).append(dict(h))
        for host, refs in sorted(by_host.items()):
            why = refs[-1].get("room", {}).get("why")
            log.info(
                "the stage pass of %s held %d start(s) for room on %s (%s): %s",
                root,
                len(refs),
                host or "?",
                why,
                ", ".join(str(r.get("ref")) for r in refs),
            )

    def _disk_full(self) -> dict[str, list[dict[str, Any]]]:
        """Each host's full temporary disk spells (§4.6, TD-3460), a copy, the home's own as the room test reads it:
        what the stage pass (§4.9c act 4) and the Queue's reading (TD-3462) take."""
        disk_full = copy.deepcopy(self._host_rec.get("disk_full") or {})
        if self._full_spells:
            disk_full[self.host] = copy.deepcopy(self._full_spells)
        else:
            disk_full.pop(self.host, None)
        return disk_full

    def _stage_call(self, loop: asyncio.AbstractEventLoop) -> Callable[..., Any]:
        """The host agent's call as the pass's thread makes it: the RPC dispatched on the loop with no session caller,
        so a close keeps the tick as its closer (slice 31). A refusal raises `AgentError` as the client's does, and a
        loop that does not answer in `STAGE_CALL_WAIT` raises `AgentUnavailable`. A loop that has stopped or closed —
        before the call is scheduled, or while it is answered — raises `HomeStopping`, which ends the repo's whole pass
        (`_stage_repo`, TD-3116). A call that times out is never cancelled, since a create cancelled after its pane came
        up would leave a session no record names; it finishes on the loop and the next pass reads what it made."""

        def call(method: str, **params: Any) -> Any:
            if loop.is_closed() or not loop.is_running():
                raise HomeStopping(f"the home is stopping: {method} was not asked")
            req = {"id": f"stage-{method}", "method": method, "params": params}
            coro = self._dispatch_inner(req)  # type: ignore[attr-defined]
            try:
                fut = asyncio.run_coroutine_threadsafe(coro, loop)
            except RuntimeError:  # the loop closed after the test above
                coro.close()
                raise HomeStopping(f"the home is stopping: {method} was not asked") from None
            end = time.monotonic() + STAGE_CALL_WAIT
            while True:
                try:
                    resp = fut.result(timeout=1.0)
                    break
                except CancelledError:  # only the loop's shutdown cancels a stage call: `STAGE_CALL_WAIT` never does
                    raise HomeStopping(f"the home stopped while {method} was asked") from None
                except TimeoutError:
                    if loop.is_closed() or not loop.is_running():
                        raise HomeStopping(f"the home stopped while {method} was asked") from None
                    if time.monotonic() >= end:
                        raise AgentUnavailable(
                            f"the home did not answer {method} within {STAGE_CALL_WAIT:.0f}s"
                        ) from None
            if "error" in resp:
                raise AgentError(str(resp["error"]), resp.get("error_data"))
            return resp.get("result")

        return call
