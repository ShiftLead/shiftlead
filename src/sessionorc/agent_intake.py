"""The intake's calls on the home (design §4.9f *The intake* and *The hand-off, and what comes back*; TD-3635):
`intake_add`, `intake`, `intake_act` and `intake_approve`, each the person's own, `entry_back`, a techlead's, the
`intake` event, the hand-off of a part to its repo's techlead by `entry_add`, the start on a part, and the 14 days. The
records and their rules are `intake`'s.

Every change of a note is made under one lock, the note read from its file and written back by one replace. A hand-off
writes its part `sending` first and is sent under the key `intake:<part id>`, so a home stopped at any step finds the
part where it was and sends it once."""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import agent_common, agent_ops, hosts, intake, ledgerboard, paths, sorting
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError

log = logging.getLogger("sessionorc.intake")

SECTION = "§4.9f *The intake*"
SINCE_SORTED = "it has been sorted since: read the list again (design §4.9f *The intake*)"
NO_PERSONAL = "No project fits this. Where should it be kept? (design §4.9f *The Personal repo*)"
ACTS = ("approve", "answer", "fix", "drop", "session", "priority", "sort_again", "try_again", "bring_back")
SOURCES = ("page", "cli")
WHY_MAX = 200  # characters of `entry_back`'s one line of why
BACK = "§4.9f *What does not belong comes back*"


class IntakeMixin:
    """Expects `host`, `mode`, `_repos`, `_broadcast`, `_graph`, `_addr`, `_op_start`, `_has_techlead`,
    `_question_seat`, `_handed_by_key` and `rpc_entry_add` from the agent."""

    def _intake_lock(self) -> asyncio.Lock:
        return self.__dict__.setdefault("_intake_locked", asyncio.Lock())

    async def _intake_save(self, note: dict[str, Any]) -> None:
        await asyncio.to_thread(intake.write_note, note)
        self.__dict__["_intake_rev"] = self.__dict__.get("_intake_rev", 0) + 1
        await self._broadcast({"event": "intake", "rev": self.__dict__["_intake_rev"]})  # type: ignore[attr-defined]

    async def _intake_read(self, pid: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The note and its part `pid`, refused in words where there is no such one."""
        m = intake.PART_ID.fullmatch(str(pid or ""))
        note = await asyncio.to_thread(intake.read_note, m.group(1)) if m else None
        if note is None:
            raise RpcError(f"no part {pid!r} in the intake: `ao entry list` lists them (design {SECTION})")
        part = intake.find_part(note, str(pid))
        if part is None:
            if str(pid).endswith(".0") and note["state"] == "sorted":
                raise RpcError(SINCE_SORTED)
            raise RpcError(f"no part {pid} in that note (design {SECTION})")
        return note, part

    # -- what a repo is ---------------------------------------------------------------------------

    def _intake_repos(self) -> dict[str, str]:
        """The repos the home reads, name → main checkout, in the registry's order; Personal's is none of them, since
        it is a place of its own, called Personal."""
        mine = self._personal_root()  # type: ignore[attr-defined]
        return {
            Path(r).name: r
            for r in hosts.local_host().repos()
            if mine is None or not settings_mod.same_checkout(r, mine)
        }

    def _personal_set(self) -> bool:
        """Whether a Personal repo is set, read each time (§4.9f *With none set*)."""
        return bool(settings_mod.personal(settings_mod.load()))

    def _no_techlead(self, repo: str) -> str:
        """The line a part for a repo with no techlead is refused with (*A place with no techlead*)."""
        teams = settings_mod.load().get("teams")
        serviced = isinstance(teams, Mapping) and any(
            isinstance(t, Mapping) and Path(str(t.get("repo") or "")).name == repo for t in teams.values()
        )
        if serviced:
            return f"{repo}'s team has never been started, so a session files it with you."
        return f"{repo} has no techlead, so a session files it with you."

    def _can_hand(self, place: str) -> bool:
        return place not in ("", intake.PERSONAL) and self._has_techlead(place)  # type: ignore[attr-defined]

    def _sendable(self, place: str) -> bool:
        """Whether a part for `place` can leave the intake: a repo's techlead, or Personal where one is set."""
        return self._personal_set() if place == intake.PERSONAL else self._can_hand(place)

    def _place(self, raw: Any) -> str:
        """A place a person picked: a repo the home reads, or `personal`; refused otherwise."""
        want = str(raw or "").strip()
        if want.lower() == intake.PERSONAL:
            return intake.PERSONAL
        repos = self._intake_repos()
        name = Path(want).name
        if name not in repos:
            raise RpcError(f"no registered repo is {want!r}: it is one of {', '.join(repos) or 'none'}, or personal")
        return name

    # -- adding ------------------------------------------------------------------------------------

    async def rpc_intake_add(  # noqa: C901 — TD-3722
        self,
        words: str = "",
        place: str = "",
        priority: str = "",
        team: str = "",
        draft: str = "",
        source: str = "page",
        caller: Any = None,
    ) -> dict[str, Any]:
        """One Add (design §4.9f *The intake*): the words written to a note before this answers. With a repo named the
        note is one hand-off to its techlead at once; with none it waits to be sorted, as one whole part. Refused,
        with nothing written: no words, more than `NOTE_CAP`, an unknown place or priority, Personal with none set.
        `draft`, the form's folder of attached files (§4.4): each path into it in the words becomes a file mark, and
        the folder is claimed `intake:<note id>`. An Add carries its press's id, so one sent twice is one note."""
        agent_common.person_only(caller, "add an entry", SECTION, self._graph())  # type: ignore[attr-defined]
        press = agent_ops.PRESS.get()
        opid = press.id if press is not None and press.page else ""
        typed = intake.unmarked(str(words or ""))
        if not typed.strip():
            raise RpcError("there are no words to add")
        if (size := len(typed.encode())) > intake.NOTE_CAP:
            said = "This is too long to add in one go"
            raise RpcError(f"{intake.too_long(said, size, intake.NOTE_CAP)}. Add it in two.")
        rank = str(priority or "").strip().lower() or "medium"
        if rank not in intake.PRIORITIES:
            raise RpcError(f"a priority is {', '.join(intake.PRIORITIES)}, not {priority!r}")
        where = self._place(place) if str(place or "").strip() else ""
        if where == intake.PERSONAL and not self._personal_set():
            raise RpcError("no Personal repo is set: leave the place to the sorting, or name a repo")
        if source not in SOURCES:
            raise RpcError(f"a note's source is {' or '.join(SOURCES)}, not {source!r}")
        async with self._intake_lock():
            if opid:
                for n in (await asyncio.to_thread(intake.read_notes))[0]:
                    if n.get("press") == opid:
                        return self._intake_added(n)
            nid = await asyncio.to_thread(intake.new_id)
            text, files, folder = typed, [], None
            if draft:
                folder = await asyncio.to_thread(agent_common.draft_folder, draft, "intake_add")
                names = await asyncio.to_thread(
                    lambda f=folder: [p.name for p in f.iterdir() if p.is_file() and p.name != paths.DRAFT_CLAIM]
                )
                text, files = intake.to_marks(typed, folder, names)
            now = datetime.now(UTC)
            # a note that named Personal is split by the sorter and filed there, so it waits to be sorted (§4.9f)
            sorting = not where or where == intake.PERSONAL
            note: dict[str, Any] = {
                "id": nid,
                "words": text,
                "at": now.isoformat(),
                "place": where,
                "priority": rank,
                "team": str(team or "").strip() if where and where != intake.PERSONAL else "",
                "draft": folder.name if folder is not None else "",
                "files": files,
                "source": source,
                "state": "new" if sorting else "sorted",
                "why": "",
                "press": opid,
                "parts": [],
            }
            n, state = (0, "whole") if sorting else (1, "ready")
            note["parts"] = [intake.new_part(nid, n, text, state=state, place=where, priority=rank)]
            self._op_start("intake_add", f"intake:{nid}")  # type: ignore[attr-defined]
            await self._intake_save(note)
            await self._intake_claim(note)
            # a repo with no techlead takes nothing: its one part waits, to be given to a session; a note that named
            # Personal is filed once the sorting has split it
            if self._can_hand(where):
                await self._intake_send(note, note["parts"][0])
            return self._intake_added(note)

    async def _intake_claim(self, note: dict[str, Any]) -> None:
        """The note's draft folder claimed `intake:<note id>`, where it is not yet: at the Add, and again at a start
        for a home stopped between the two, whose folder the sweep would take."""
        if not note.get("draft"):
            return
        folder = paths.attachments_dir() / note["draft"]
        if not folder.is_dir() or (folder / paths.DRAFT_CLAIM).exists():
            return
        try:
            await asyncio.to_thread(agent_common.claim_draft, folder, f"intake:{note['id']}", datetime.now(UTC))
        except (OSError, RpcError) as e:  # the note is written: it stands, the draft unclaimed
            log.warning("intake %s: could not claim %s: %s", note["id"], folder.name, e)

    def _intake_added(self, note: dict[str, Any]) -> dict[str, Any]:
        """`intake_add`'s answer: the note's id and place, and for a named repo whether it was handed over."""
        got: dict[str, Any] = {"id": note["id"], "place": note["place"], "handed": False, "why": ""}
        part = note["parts"][0] if note["parts"] else None
        if part is not None and note["place"]:
            got |= {"part": part["id"], "handed": part["state"] == "sent", "why": part.get("why", "")}
            if part.get("ask"):
                got["ask"] = part["ask"]
                got["read_when"] = part.get("read_when") or ""
                got["waits_start"] = bool(part.get("waits_start"))
        return got

    # -- reading -----------------------------------------------------------------------------------

    async def rpc_intake(self, draft: str = "", press: str = "", caller: Any = None) -> dict[str, Any]:
        """What the Queue's **Entries to review** and `ao entry list` read: every note of the last 14 days, oldest
        first, with its parts, the words drawn and `techlead` saying whether the part's place can be handed to. With
        `draft`, the form's kept token, `draft_gone` says whether this host no longer holds that folder and
        `draft_used` whether something has claimed it. With `press`, the id of an Add the form sent and never saw
        land, `press` says what became of it: `running`, `added` (with `intake_add`'s answer) or `nothing` written."""
        agent_common.person_only(caller, "read the intake", SECTION, self._graph())  # type: ignore[attr-defined]
        # asked before the notes are read: a run that ends between the two has written its note by then
        running = bool(press) and press in self._taken_running()  # type: ignore[attr-defined]
        notes, bad = await asyncio.to_thread(intake.read_notes)
        views = [self._intake_view(n) for n in notes]
        for n, view in zip(notes, views, strict=True):
            for p, shown in zip(n["parts"], view["parts"], strict=True):
                shown["away"] = await self._intake_away(n, p)
        asked: dict[str, Any] = {}
        if draft:
            folder = paths.attachments_dir() / str(draft)
            held = bool(paths.DRAFT.fullmatch(str(draft))) and folder.is_dir()
            asked = {"draft_gone": not held, "draft_used": held and (folder / paths.DRAFT_CLAIM).exists()}
        if press:
            made = next((n for n in notes if n.get("press") == press), None)
            if running:
                asked["press"] = {"state": "running"}
            elif made is not None:
                asked["press"] = {"state": "added", **self._intake_added(made)}
            else:
                asked["press"] = {"state": "nothing"}
        return {
            **asked,
            "rev": self.__dict__.get("_intake_rev", 0),
            "personal": self._personal_set(),
            "repos": list(self._intake_repos()),
            "places": [await self._intake_place(repo) for repo in self._intake_repos()],
            "unreadable": bad,
            "notes": views,
        }

    async def _intake_place(self, repo: str) -> dict[str, Any]:
        """What the **Add entry** form says of a repo picked in **Goes to** (design §4.9f *The form*): whether it has a
        techlead, the line where it has none, and the machine its team runs on where that is not this one: `away` with
        no **Team** picked, `team_away` for each team that can be."""
        if not self._can_hand(repo):
            why = self._no_techlead(repo)
            return {"repo": repo, "techlead": False, "no_techlead": why, "away": "", "team_away": {}}
        away = await self._intake_seat_away(repo, "")
        teams = [str(r.team) for r in self._entry_seats(repo)]  # type: ignore[attr-defined]
        team_away = {t: await self._intake_seat_away(repo, t) for t in teams}
        return {"repo": repo, "techlead": True, "no_techlead": "", "away": away, "team_away": team_away}

    async def _intake_seat_away(self, repo: str, team: str) -> str:
        """The machine the techlead `repo` (and `team`) is handed to runs on, "" where it is this one or none."""
        try:
            seat = await self._question_seat(team=team, repo=repo, entry=True)  # type: ignore[attr-defined]
        except RpcError:
            return ""  # no seat to ask: the card says why at the press
        return seat.host if seat.host and seat.host != self.host else ""  # type: ignore[attr-defined]

    async def _intake_away(self, note: dict[str, Any], p: dict[str, Any]) -> str:
        """The machine the team of a waiting part's place runs on, where that is not this one and the part has a file:
        it cannot see the picture, and the card says so (design §4.9f *Files and a team on another machine*)."""
        if not p["files"] or p["state"] in intake.DONE or not self._can_hand(p["place"]):
            return ""
        team = (note.get("team") or "") if p["place"] == note.get("place") else ""
        return await self._intake_seat_away(p["place"], team)

    def _intake_view(self, note: dict[str, Any]) -> dict[str, Any]:
        parts = []
        for p in note["parts"]:
            can = self._can_hand(p["place"])
            no = "" if can or p["place"] in ("", intake.PERSONAL) else self._no_techlead(p["place"])
            parts.append({**p, "words": intake.drawn(p["words"]), "techlead": can, "no_techlead": no})
        return {**note, "words": intake.drawn(note["words"]), "parts": parts}

    # -- acting ------------------------------------------------------------------------------------

    async def rpc_intake_act(
        self,
        part: str = "",
        act: str = "",
        choice: str = "",
        pick: int | None = None,
        words: str = "",
        place: str = "",
        owner: str = "",
        priority: str = "",
        caller: Any = None,
    ) -> dict[str, Any]:
        """One press on one part (design §4.9f *What each press does*). `act`: `approve`, `answer` (`pick`, a
        suggested answer by its index, or `words`; `choice` `drop`, `send` or `new` where the part is asked whether it
        already is an entry), `fix` (`place`, `owner` `team` or `you`, `words`), `drop`, `session`, `priority`,
        `sort_again`, `try_again`, `bring_back`. Answers `{part, state, sent, why}`; `session` also `{words, draft,
        place, title}`, the part's state changing only once a session is started on it."""
        agent_common.person_only(caller, "act on an entry", SECTION, self._graph())  # type: ignore[attr-defined]
        if act not in ACTS:
            raise RpcError(f"an act is one of {', '.join(ACTS)}, not {act!r} (design {SECTION})")
        if act in ("fix", "drop"):
            await self._personal_look(part)  # type: ignore[attr-defined]  # outside the lock: it asks origin
        async with self._intake_lock():
            note, p = await self._intake_read(part)
            self._op_start("intake_act", f"intake:{p['id']}")  # type: ignore[attr-defined]
            got = await self._intake_act(note, p, act, choice, pick, words, place, owner, priority)
        return await self._intake_landed(got)

    async def _intake_landed(self, got: dict[str, Any]) -> dict[str, Any]:
        """A press's answer once the filing it started, where it did, has ended."""
        pid = str(got.get("part") or "")
        if got.get("state") != "sending" or not pid:
            return got
        await self._personal_wait(pid)  # type: ignore[attr-defined]
        _, p = await self._intake_read(pid)
        return {**got, **self._intake_said(p)}

    async def _intake_act(  # noqa: C901 — TD-3722
        self,
        note: dict[str, Any],
        p: dict[str, Any],
        act: str,
        choice: str,
        pick: int | None,
        words: str,
        place: str,
        owner: str,
        priority: str,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        whole = p["state"] == "whole"
        if act == "approve":
            if p["state"] == "sent":  # approved twice is one ask
                return self._intake_said(p)
            if p["state"] != "sending":  # one left so by a send that failed unforeseen is sent again, under its key
                self._approvable(p)
            await self._intake_send(note, p)
            return self._intake_said(p)
        if act == "bring_back":
            if p["state"] not in ("dropped", "session"):
                raise RpcError("only a part that was dropped or given to a session is brought back")
            p["state"], p["why"] = p.pop("was", "ready"), ""
            p.pop("done_at", None)
            if "left" in p:  # it was being read again: with the state that left, which it returns to
                p["was"] = p.pop("left")
            if p["state"] == "whole":
                note["state"], note["why"] = "unsorted", "you brought it back"
            await self._intake_save(note)
            return self._intake_said(p)
        if act == "try_again":
            if p["state"] != "failed":
                raise RpcError("only a part that could not be filed is tried again")
            if not self._sendable(p["place"]):
                raise RpcError(NO_PERSONAL)
            await self._intake_send(note, p)
            return self._intake_said(p)
        if p["state"] in intake.DONE or p["state"] == "sending":
            raise RpcError(f"this one is {'being sent' if p['state'] == 'sending' else p['state']}: nothing to do")
        if act == "priority":
            rank = str(priority or "").strip().lower()
            if rank not in intake.PRIORITIES:
                raise RpcError(f"a priority is {', '.join(intake.PRIORITIES)}, not {priority!r}")
            p["priority"] = rank
            if whole:
                note["priority"] = rank  # given to every part, as the form's is
            await self._intake_save(note)
            return self._intake_said(p)
        if act == "sort_again":
            if not whole:
                raise RpcError(SINCE_SORTED)
            note["state"], note["why"], note["since"] = "new", "", now.isoformat()
            note.pop("fails", None)
            note.pop("sorting", None)
            note.pop("after", None)
            await self._intake_save(note)
            return self._intake_said(p)
        if act == "drop":
            if whole:
                intake.settle(note)
            intake.done(p, "dropped", now)
            await self._intake_save(note)
            return self._intake_said(p)
        if act == "session":
            return await self._intake_session(note, p)
        if act == "fix":
            return await self._intake_fix(note, p, place, owner, words)
        if whole:
            raise RpcError("it is not sorted yet, so there is nothing to answer: Fix it names its place")
        return await self._intake_answer(note, p, choice, pick, words, now)

    def _approvable(self, p: dict[str, Any]) -> None:
        if p["state"] == "whole":
            raise RpcError("it is not sorted yet: Fix it names its place (design §4.9f)")
        if p["state"] == "clarify":
            raise RpcError("it has a question to answer first (design §4.9f *Entries to review*)")
        if p["state"] != "ready":
            raise RpcError(f"this one is {p['state']}: there is nothing to approve")
        if not p["place"]:
            raise RpcError("it has no place yet: Fix it names one (design §4.9f)")
        if not self._sendable(p["place"]):
            raise RpcError(NO_PERSONAL if p["place"] == intake.PERSONAL else self._no_techlead(p["place"]))

    def _intake_said(self, p: dict[str, Any]) -> dict[str, Any]:
        got = {"part": p["id"], "state": p["state"], "sent": p["state"] in ("sent", "filed"), "why": p.get("why", "")}
        got["place"] = p["place"]
        if p.get("entry"):
            got["entry"] = p["entry"]
        if p.get("ask"):
            got["ask"] = p["ask"]
        return got

    def _added(self, note: dict[str, Any], p: dict[str, Any], words: str) -> str:
        """What **Answer…** or **Fix it** adds, held to its bounds: refused in its box, the words kept there."""
        said = intake.unmarked(str(words or "")).strip()
        if (size := len(said.encode())) > intake.ADD_CAP:
            raise RpcError(intake.too_long("What you added is too long", size, intake.ADD_CAP))
        folder = paths.attachments_dir() / (note.get("draft") or "none")
        if (size := intake.part_size(p, folder, said)) > intake.PART_CAP:
            raise RpcError(intake.too_long("With this it is too long", size, intake.PART_CAP))
        return said

    async def _intake_fix(  # noqa: C901 — TD-3722
        self, note: dict[str, Any], p: dict[str, Any], place: str, owner: str, words: str
    ) -> dict[str, Any]:
        """**Fix it**: a place or an owner changed with no words sends the part there, naming a place being an answer;
        with words the part goes back to the sorter with them. A whole part takes a place alone."""
        where = self._place(place) if str(place or "").strip() else ""
        whose = str(owner or "").strip().lower()
        if whose not in ("", "team", "you"):
            raise RpcError(f"an entry is for the team or yours, not {owner!r}")
        said = self._added(note, p, words)
        if p["state"] == "whole" and (whose or said or not where):
            raise RpcError("it is not sorted yet: Fix it takes a place alone (design §4.9f *The intake*)")
        if not (where or whose or said):
            raise RpcError("nothing to change: name a place, or say what to change")
        if p["state"] == "rereading" and (whose or said or not where):
            raise RpcError("it is being read again: Fix it takes a place alone (design §4.9f *Entries to review*)")
        if p["state"] == "whole":
            intake.settle(note)
        if where:
            p["place"], p["maybe"] = where, ""
        if whose and p["place"] != intake.PERSONAL:
            p["whose"] = whose
        if said:
            p["added"].append(said)
            p["changed"] = True  # it returns to be approved, a note that named Personal among them
            p["was"], p["state"], p["why"] = p["state"], "rereading", ""
            p["asked_at"] = datetime.now(UTC).isoformat()
            await self._intake_save(note)
            return self._intake_said(p)
        if p["place"]:  # a place named answers what was asked; with none, what it asks still stands
            p["question"], p["answers"], p["seen"] = "", [], ""
            p["state"], p["why"] = "ready", ""
        await self._intake_save(note)
        if self._sendable(p["place"]):
            await self._intake_send(note, p)
        return self._intake_said(p)

    async def _intake_answer(  # noqa: C901 — TD-3722
        self, note: dict[str, Any], p: dict[str, Any], choice: str, pick: int | None, words: str, now: datetime
    ) -> dict[str, Any]:
        """An answer to what a part asks (design §4.9f *An answer has one of these effects*). *Is this TD-214?* is
        asked first and apart from the part's own question."""
        if p["state"] != "clarify":
            raise RpcError("it asks nothing")
        if p["seen"]:
            if choice == "drop":
                intake.done(p, "dropped", now)
            elif choice == "send" and not p["question"]:
                p["seen"], p["state"] = "", "ready"
                self._approvable(p)  # *No, send it* is the approval, the part saved as it now stands
                await self._intake_send(note, p)
                return self._intake_said(p)
            elif choice == "new" and (p["question"] or not self._sendable(p["place"])):
                p["seen"] = ""
                p["state"] = intake.waits_on_person(p)
            else:
                raise RpcError(f"first: is this {p['seen']}? Yes drops it, or say it is not (design §4.9f)")
            await self._intake_save(note)
            return self._intake_said(p)
        if str(words or "").strip():
            said = self._added(note, p, words)
            p["added"].append(said)
            p["changed"] = True
            p["was"], p["state"], p["why"] = p["state"], "rereading", ""
            p["asked_at"] = datetime.now(UTC).isoformat()
            await self._intake_save(note)
            return self._intake_said(p)
        answers = p["answers"]
        if not isinstance(pick, int) or isinstance(pick, bool) or not 0 <= pick < len(answers):
            raise RpcError(f"pick one of its {len(answers)} answers by its number, or answer in words")
        got = answers[pick]
        kind = got.get("kind")
        if kind == "drop":
            intake.done(p, "dropped", now)
            await self._intake_save(note)
            return self._intake_said(p)
        if kind == "place":
            p["place"], p["maybe"] = self._place(got.get("place")), ""
        elif kind == "as_is":
            if not p["place"] or not self._sendable(p["place"]):
                raise RpcError("there is no place that would take it as it is: answer where it goes, or Fix it")
            p["still_open"] = p["question"]
        else:
            raise RpcError("that answer takes your words: say it in the box")
        p["question"], p["answers"], p["state"], p["why"] = "", [], "ready", ""
        await self._intake_save(note)
        if self._sendable(p["place"]):
            await self._intake_send(note, p)
        return self._intake_said(p)

    async def rpc_intake_approve(self, parts: list[str] | None = None, caller: Any = None) -> dict[str, Any]:
        """**Approve all**: the listed parts, one at a time, each answered for; one that is refused stays with its why
        and the rest go. No part it was not given is taken."""
        agent_common.person_only(caller, "approve entries", SECTION, self._graph())  # type: ignore[attr-defined]
        if not isinstance(parts, list) or not parts or not all(isinstance(x, str) for x in parts):
            raise RpcError("approve takes the list of parts to approve")
        results: list[dict[str, Any]] = []
        async with self._intake_lock():
            self._op_start("intake_approve", "intake:all")  # type: ignore[attr-defined]
            for pid in parts:
                try:
                    note, p = await self._intake_read(pid)
                    results.append(await self._intake_act(note, p, "approve", "", None, "", "", "", ""))
                except RpcError as e:
                    results.append({"part": pid, "sent": False, "why": str(e)})
        return {"results": [await self._intake_landed(r) for r in results]}

    # -- sent back ---------------------------------------------------------------------------------

    async def rpc_entry_back(  # noqa: C901 — TD-3722
        self,
        ask: str = "",
        words: str = "",
        title: str = "",
        looks: str = "",
        why: str = "",
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao entry back` (design §4.9f *What does not belong comes back*, TD-3638): the part of a handed entry that
        is another project's, sent to the person's review by the techlead that holds it. `words` are found in the
        ask's own text, as a sorter's quotes are, and the ask's own files whose paths stand in them go along as
        copies. A note of its own, `source: back`: `looks` a repo the home reads puts its part in *Ready to send*
        there, anything else sends it through the sorting. The same words of the same ask are one note."""
        e = self._handed_to(ask, caller)
        kept = title.strip()
        if not kept or "\n" in kept:
            raise RpcError("--title is one line naming the part")
        if bad := [p.line for p in ledgerboard.title_problems(kept) if p.refuse]:
            raise RpcError(f"--title: {'; '.join(bad)} (design §4.10 *Text a person reads*)")
        reason = why.strip()
        if "\n" in reason or len(reason) > WHY_MAX:
            raise RpcError(f"--why is one line of at most {WHY_MAX} characters")
        said = intake.unmarked(words or "").strip()
        if not said:
            raise RpcError("--words is empty: give the part's words as the ask has them")
        found = sorting.find_quotes([e.text], [said])[0]
        if found is None:
            raise RpcError(f"those words are not in {e.id}: quote them as it has them (design {BACK})")
        cut = e.text[found[1] : found[2]].strip()
        entry = e.entry or {}
        own = str(entry.get("repo") or "")
        want = Path(looks.strip()).name if looks.strip() else ""
        place = want if want != own and want in self._intake_repos() else ""
        rank = str(entry.get("priority") or "medium")
        async with self._intake_lock():
            folder = paths.attachments_dir() / e.draft if e.draft else None
            names: list[str] = []
            if folder is not None and folder.is_dir():
                names = await asyncio.to_thread(
                    lambda f=folder: [p.name for p in f.iterdir() if p.is_file() and not p.name.startswith(".")
                                      and p.name != paths.DRAFT_CLAIM]
                )  # fmt: skip
            text, files = intake.to_marks(cut, folder, names) if folder is not None else (cut, [])
            for n in (await asyncio.to_thread(intake.read_notes))[0]:
                if (n.get("back") or {}).get("ask") == e.id and n.get("words") == text:
                    return self._intake_back_said(n)
            draft = ""
            if files and folder is not None:
                draft = await self._intake_copies({"draft": folder.name}, {"files": files})
            nid = await asyncio.to_thread(intake.new_id)
            note: dict[str, Any] = {
                "id": nid,
                "words": text,
                "at": datetime.now(UTC).isoformat(),
                "place": place,
                "priority": rank,
                "team": "",
                "draft": draft,
                "files": files,
                "source": "back",
                "back": {"repo": own, "ask": e.id, "why": reason},
                "state": "sorted" if place else "new",
                "why": "",
                "press": "",
                "parts": [],
            }
            more: dict[str, Any] = {"title": kept}
            if place:
                more |= {"whose": "you" if entry.get("owner") == "person" else "team", "type": entry.get("type") or ""}
            part = intake.new_part(
                nid, 1 if place else 0, text, state="ready" if place else "whole", place=place, priority=rank, **more
            )
            note["parts"] = [part]
            await self._intake_save(note)
            await self._intake_claim(note)
        log.info("entry_back: a part of %s sent back from %s as %s (%s)", e.id, own, nid, place or "to be sorted")
        return self._intake_back_said(note)

    def _handed_to(self, ask: str, caller: Any) -> Any:
        """The handed entry `ask` in the caller's own inbox, still owing its outcome; refused otherwise, the person
        included."""
        me = self._graph().get(self._addr(str(caller))) if caller else None  # type: ignore[attr-defined]
        if me is None:
            raise RpcError(f"ao entry back is the techlead's that holds the entry, not yours (design {BACK})")
        e = next((x for x in me.inbox if x.id == ask and x.handed_entry and x.closed_reason != "rerouted"), None)
        if e is None:
            raise RpcError(
                f"you hold no entry the person handed you as {ask!r}: `ao inbox --json` lists them (design {BACK})"
            )
        if not e.owes and (e.outcome or {}).get("state") != "blocked":
            raise RpcError(f"{ask} is settled: nothing of it is sent back (design {BACK})")
        return e

    def _intake_back_said(self, note: dict[str, Any]) -> dict[str, Any]:
        p = note["parts"][0]
        return {"id": note["id"], "part": p["id"], "place": note["place"], "files": note["files"]}

    # -- the hand-off -----------------------------------------------------------------------------

    async def _intake_send(self, note: dict[str, Any], p: dict[str, Any]) -> None:
        """One part handed to its repo's techlead: written `sending` first, then `sent` with the ask's id, or put back
        in the state it had with the refusal as its why. A Personal part is filed instead, by a task of its own."""
        if p["place"] == intake.PERSONAL:
            await self._personal_start(note, p)  # type: ignore[attr-defined]
            return
        was = p["state"] if p["state"] != "sending" else p.get("was", "ready")
        p["was"], p["state"], p["why"] = was, "sending", ""
        await self._intake_save(note)
        try:
            got = await self._intake_hand(note, p)
        except RpcError as e:
            p["state"], p["why"] = was, str(e)
            await self._intake_save(note)
            return
        intake.done(p, "sent", datetime.now(UTC))
        p["was"], p["ask"] = was, got["id"]
        p["read_when"] = got.get("read_when") or ""
        seat = self._graph().get(self._addr(got["to"])) if got.get("to") else None  # type: ignore[attr-defined]
        p["waits_start"] = bool(seat is not None and self._held_words(seat))  # type: ignore[attr-defined]
        await self._intake_save(note)

    async def _intake_hand(self, note: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
        """The send by `entry_add`, under the key that makes a second one the same ask: the part's words, its own
        files as copies in a folder of the ask's, and nothing of the rest of the note."""
        key = f"intake:{p['id']}"
        if found := self._handed_by_key(key):  # type: ignore[attr-defined]
            if p.get("copies"):  # sent, and the home stopped before the folder was the ask's
                folder = paths.attachments_dir() / p["copies"]
                if folder.is_dir() and not (folder / paths.DRAFT_CLAIM).exists():
                    by = f"hand:{found['id']}"
                    await asyncio.to_thread(agent_common.claim_draft, folder, by, datetime.now(UTC))
            return found
        repo = p["place"]
        # a team is picked at the Add for the repo named there: a part whose place has since changed takes none
        team = (note.get("team") or "") if repo == note.get("place") else ""
        text = p["words"]
        if p.get("still_open"):
            text = f"{text}\n\nStill open, to decide later: {p['still_open']}"
        if p["files"]:
            seat = await self._question_seat(team=team, repo=repo, entry=True)  # type: ignore[attr-defined]
            if seat.host and seat.host != self.host:  # type: ignore[attr-defined]
                line = f"The pictures are on {self.host}, and this machine cannot open them."  # type: ignore[attr-defined]
                text = f"{text}\n\n{line}"
        draft = ""
        if p["files"]:
            draft = await self._intake_copies(note, p)
            p["copies"] = draft
            await self._intake_save(note)
            text = intake.to_paths(text, paths.attachments_dir() / draft)
        root = self._intake_repos().get(repo)
        if root is None:
            raise RpcError(f"no registered repo is {repo!r} any more")
        return await self.rpc_entry_add(  # type: ignore[attr-defined]
            repo=root,
            type=p["type"],
            text=text,
            draft=draft,
            team=team,
            priority=p["priority"],
            key=key,
            title=p["title"],
            owner="person" if p["whose"] == "you" else "",
        )

    async def _intake_copies(self, note: dict[str, Any], p: dict[str, Any]) -> str:
        """The part's files copied to a new draft folder that holds them alone; its token."""
        src = paths.attachments_dir() / (note.get("draft") or "none")
        token = await asyncio.to_thread(agent_common.mint_draft)
        try:
            await asyncio.to_thread(intake.copy_files, src, paths.attachments_dir() / token, p["files"])
        except OSError as e:
            await asyncio.to_thread(shutil.rmtree, paths.attachments_dir() / token, True)
            raise RpcError(f"a file of it cannot be copied: {e.strerror or e}") from None
        return token

    # -- a session on a part ----------------------------------------------------------------------

    async def _intake_session(self, note: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
        """**Start session**'s first half: the part's words, its files copied to a draft the create claims. The part
        is `session` only once a create that names it has landed, so a form left here changes nothing."""
        draft = await self._intake_copies(note, p) if p["files"] else ""
        text = intake.to_paths(p["words"], paths.attachments_dir() / draft) if draft else p["words"]
        return {
            **self._intake_said(p),
            "words": text,
            "draft": draft,
            "place": p["place"] or p["maybe"],
            "title": p["title"],
        }

    async def _intake_startable(self, part: str, later: bool) -> None:
        """Refused before a create is made on a part that cannot be given to a session, or one that would start
        `later` (`start_at`, `held`)."""
        if later:
            raise RpcError("an entry's session is started now: not beside start_at or held (design §4.9f)")
        _, p = await self._intake_read(part)
        if p["state"] in intake.DONE or p["state"] == "sending":
            raise RpcError(f"that entry is {p['state']}: a session is started on one that waits")

    async def _intake_started(self, part: str, session: str) -> None:
        """A create that named `part` has landed: the part is with that session."""
        async with self._intake_lock():
            try:
                note, p = await self._intake_read(part)
            except RpcError as e:
                log.warning("create %s: %s: its part is not marked: %s", session, part, e)
                return
            if p["state"] in intake.DONE:
                log.warning("create %s: %s is %s already, left as it is", session, part, p["state"])
                return
            if p["state"] == "whole":
                intake.settle(note)
            intake.done(p, "session", datetime.now(UTC))
            p["session"] = session
            await self._intake_save(note)

    # -- the start, and the days ------------------------------------------------------------------

    async def _intake_resume(self) -> None:
        """What a stopped home left half done: a note's draft folder still unclaimed is claimed, and a part still
        `sending` is sent again under its key, which makes it one ask."""
        async with self._intake_lock():
            for note in (await asyncio.to_thread(intake.read_notes))[0]:
                await self._intake_claim(note)
                for p in note["parts"]:
                    if await self._personal_resume(note, p):  # type: ignore[attr-defined]
                        continue
                    if p["state"] == "sending":
                        try:
                            await self._intake_send(note, p)
                        except Exception:  # noqa: BLE001 — one part's failure never leaves the rest unsent
                            log.exception("intake %s: the send again failed, left sending", p["id"])

    async def _intake_prune(self, now: datetime) -> None:
        """A note goes 14 days after the last of its parts is done, and its files' folder with it."""
        async with self._intake_lock():
            for note in (await asyncio.to_thread(intake.read_notes))[0]:
                if not intake.expired(note, now):
                    continue
                if draft := note.get("draft"):
                    folder = paths.attachments_dir() / draft
                    await asyncio.to_thread(shutil.rmtree, folder, True)
                await asyncio.to_thread(intake.delete_note, note["id"])
                log.info("intake %s: gone, %d days after its last part was done", note["id"], intake.KEEP_DAYS)
