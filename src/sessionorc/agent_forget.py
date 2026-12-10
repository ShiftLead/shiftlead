"""The home's forget pass (design §4.4 *An ended unattended record goes by how it ended*, TD-3025).

An unattended stage's, job's, audit's or seat's session leaves its work in the PR, the stage record and the ledger, so
its record is not kept for its own sake. On a home cut over to flows (§4.9e) the tick runs `forget_ended` after its
reconcile and after `_stage_due`: each `exited` or `closed` unattended record of the graph that the person did not
start, that is not suspended and not `moving`, is forgotten once its keep (`work.keep_of`) has passed since its end and
nothing names or holds it. The holds are read here, in the order the view names them (`HOLDS`); two more are read on
the record's own host just before it goes (`_forget_ready`): no close of it in flight (`_reaping`) and its seat read
past its end (`_seat_read`), the second for at most `unattended_keep`. Each host's reconcile still forgets a closed
record a day after its close, whatever holds it, so the pass only forgets sooner.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import agent_common, gitinfo, mail, naming
from sessionorc import settings as settings_mod
from sessionorc import work as work_mod
from sessionorc.agent_common import RpcError, _parse, log
from sessionorc.agent_spend import seat_charged
from sessionorc.models import Session

# the holds the pass reads, in the view's order (§4.4 *What the card says*)
HOLDS = ("stage", "seat", "close", "unread", "work", "git", "worktree")
NOT_MADE_HERE = "not made here"  # a kept worktree's why that is no worktree of the record's own (§4.1)


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _director(s: Session) -> bool:
    """The director's record (§4.9d *How each one runs*): a seat on `prompt` with no `builtin`."""
    return (s.seat or {}).get("trigger") == "prompt" and not s.builtin


class ForgetMixin:
    """`forget_ended` and its reading, mixed into the host agent."""

    # what the pass read of each record on its last tick, by the record's address: `{forget_at, held}` (§4.4 *What the
    # card says*); a record it has not read has no entry. Set in the host agent's `__init__`, replaced whole each pass.
    _forget_seen: dict[str, dict[str, Any]]

    def _forget_candidate(self, s: Session, graph: Mapping[str, Session]) -> bool:
        """Whether the pass reads `s` at all: `exited` or `closed`, unattended, not the person's own, not suspended and
        not `moving`."""
        return (
            s.state in ("exited", "closed")
            and bool(s.unattended)
            and not mail.by_person(s, graph)
            and not s.suspended
            and not s.moving
        )

    async def _forget_ended(self, now: datetime) -> None:
        """The pass (§4.4 *The keep is the home's, once it is cut over*): at the home alone, on a home cut over to
        flows; a home not cut over forgets as before. A record's failure is a log line and the next tick's retry."""
        try:
            await self._forget_pass(now)
        except Exception:  # noqa: BLE001 — a pass that fails is a log line and the next tick's retry, never the tick's
            self._forget_seen = {}
            log.exception("the forget pass failed")

    async def _forget_pass(self, now: datetime) -> None:
        if self.mode != "home" or not self._first_shape_off:  # type: ignore[attr-defined]
            self._forget_seen = {}
            return
        doc = settings_mod.load()
        graph = self._graph()  # type: ignore[attr-defined]
        seen: dict[str, dict[str, Any]] = {}
        due: list[tuple[str, Session, str]] = []
        for address, s in graph.items():
            if not self._forget_candidate(s, graph):
                continue
            end = work_mod.end_at(s)
            if end is None:
                continue
            keep_until = end + work_mod.keep_of(s, doc)
            at = keep_until
            closed = _when(s.closed_at) if s.state == "closed" else None
            if closed is not None and not (_director(s) and not s.superseded_by):
                at = min(at, closed + agent_common.CLOSED_KEEP)  # the reconcile's day caps all but the director's
            held = self._forget_hold(address, s, end, doc, graph)
            seen[address] = {"forget_at": _iso(at), "held": held}
            if held is None and now >= keep_until:
                due.append((address, s, str(work_mod.record_end(s))))
        self._forget_seen = seen
        gone = False
        for address, s, end in due:
            try:
                gone = await self._forget_one(address, s, end) or gone
            except Exception:  # noqa: BLE001 — one record's failure is never the tick's; the next pass tries again
                log.exception("%s: forgetting the ended record failed", address)
        if gone:
            await self._push_changes()  # type: ignore[attr-defined]

    async def _forget_one(self, address: str, s: Session, end: str) -> bool:
        """Remove one record past its keep with nothing holding it: on this host through `_remove_record`, the test
        and `_forget` in one step of the loop; on a node by `remove` with `if_end`, which the node tests the same way.
        A `no session` answer and a `left` are no failure. Answers whether it was forgotten here."""
        clean = "cleanly" if work_mod.clean_end(s) else "badly"
        if s.host == self.host:  # type: ignore[attr-defined]
            done = await self._remove_record(  # type: ignore[attr-defined]
                s, lambda: self._forget_ready(s, end, datetime.now(UTC)) and self._still_unheld(address, s)
            )
            if done:
                log.info("%s: an unattended record that ended %s is forgotten (its keep has passed)", address, clean)
            return done
        if s.host not in self._link_muxes:  # type: ignore[attr-defined]
            return False  # its link is down: the next pass tries again
        if not self._still_unheld(address, s):
            return False  # held since the pass read it: the node tests no home hold, so it is read here
        try:
            got = await self._route_act("remove", {"id": s.id, "if_end": end}, None, s.host)  # type: ignore[attr-defined]
        except RpcError as e:
            if "no session" not in str(e):
                log.warning("%s: the forget pass's remove failed: %s", address, e)
            return False
        if isinstance(got, Mapping) and got.get("left"):
            return False
        log.info("%s: an unattended record that ended %s is forgotten (its keep has passed)", address, clean)
        return True

    def _still_unheld(self, address: str, s: Session) -> bool:
        """The holds read again at the removal itself, with no await since: a stage pass that ended while an earlier
        record of this pass was removed may have named this one."""
        at = work_mod.end_at(s)
        graph = self._graph()  # type: ignore[attr-defined]
        return at is not None and self._forget_hold(address, s, at, settings_mod.load(), graph) is None

    def _forget_ready(self, s: Session, end: str, now: datetime) -> bool:
        """The record's own host's test before it is forgotten (§4.4 *How it goes*): still ended at `end`, unattended,
        unsuspended and not `moving`; no close of it in flight (`_reaping`) and no create of its id under way; and,
        for a record whose turns a seat pass charges, its pair read by a pass begun after its end, or its end
        `unattended_keep` ago (the one loss, logged with the read's last reason). No await is made here."""
        if (
            self.sessions.get(s.id) is not s  # type: ignore[attr-defined]
            or s.state not in ("exited", "closed")
            or not s.unattended
            or s.suspended
            or s.moving
            or work_mod.record_end(s) != end
            or self._reaping.get(s.id, 0) > 0  # type: ignore[attr-defined]
            or s.id in self._starting  # type: ignore[attr-defined]
        ):
            return False
        if not seat_charged(s):
            return True
        at = work_mod.end_at(s)
        if at is None:
            return False
        pair = (s.adapter, s.profile)
        read = self._seat_read.get(pair)  # type: ignore[attr-defined]
        if read is not None and work_mod.begun_past(read, at):
            return True
        keep = timedelta(minutes=settings_mod.unattended_keep(settings_mod.load()))
        if now - at < keep:
            return False
        log.warning(
            "%s: its seat read never came past its end (%s): its last turns, read later, go to outside shiftlead",
            s.id,
            self._seat_why.get(pair, "not read"),  # type: ignore[attr-defined]
        )
        return True

    def _forget_hold(
        self, address: str, s: Session, end: datetime, doc: Mapping[str, Any], graph: Mapping[str, Session]
    ) -> str | None:
        """The first hold that holds `s`, of `HOLDS` in order, or None (§4.4 *Nothing names or holds it*)."""
        here = naming.qualify(address, local=self.host)  # type: ignore[attr-defined]
        team = str(s.team or "")
        teams: dict[str, str] | None = self._stage_teams  # type: ignore[attr-defined]
        holds: Mapping[str, Any] = self.__dict__.get("_stage_holds") or {}
        reading = holds.get(team) if team else None
        fresh = reading is not None and work_mod.begun_past(reading[0], end)  # a reading begun after the end
        staged = bool(team) and teams is not None and team in teams
        if fresh and staged and (here in reading[1] or s.id in reading[1]):
            return "stage"
        if self._seat_defined(s, doc):
            return "seat"
        if s.state == "exited" and fresh and staged and here in reading[2]:
            return "close"
        if team and (teams is None or (staged and not fresh)):
            return "unread"
        if s.state == "exited":
            stamp = s.git_end if isinstance(s.git_end, Mapping) else None
            ours = stamp is not None and stamp.get("end") == work_mod.record_end(s)
            if ours and stamp.get("how") == "read" and gitinfo.work_left(s.git):  # type: ignore[union-attr]
                return "work"
            if s.dir and not ours:
                return "git"
        if s.state == "closed" and s.worktree_kept and s.worktree_kept != NOT_MADE_HERE:
            return "worktree"
        return None

    def _seat_defined(self, s: Session, doc: Mapping[str, Any]) -> bool:
        """Whether `s` is a seat's record whose name the home still defines (§4.9d *How each one runs*): a built-in
        tech lead's while its team is in `settings.yml`, a repo's sweeper's or prompts seat's while a team of its repo
        is, started or stopped, and the director's whatever `org.yml` says: this code (`sessionorc`) reads no `org.yml`,
        so a director taken out of the org keeps its ended record until the person removes it (§4.4, TD-3025's
        departure). A superseded record is no seat's record."""
        if s.superseded_by:
            return False
        if _director(s):
            return True
        if not s.builtin:
            return False
        teams = doc.get("teams")
        teams = teams if isinstance(teams, Mapping) else {}
        if s.team:
            return s.team in teams
        repo = Path(str(s.repo)).name if s.repo else ""
        return bool(repo) and any(
            isinstance(e, Mapping) and str(e.get("repo") or "").strip() == repo for e in teams.values()
        )

    def _forget_view(self, s: Session, address: str) -> dict[str, Any]:
        """`forget_at` and `held` for an unattended ended record's view, from the pass's last reading (§4.4 *What the
        card says*): at the home alone; a record the pass has not read carries neither, and an unheld one no `held`."""
        if self.mode != "home":  # type: ignore[attr-defined]
            return {}
        got = self._forget_seen.get(address)
        if got is None or s.state not in ("exited", "closed"):
            return {}
        out: dict[str, Any] = {"forget_at": got["forget_at"]}
        if got.get("held"):
            out["held"] = got["held"]
        return out


def _when(iso: Any) -> datetime | None:
    try:
        at = _parse(str(iso)) if iso else None
    except ValueError:
        return None
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)
