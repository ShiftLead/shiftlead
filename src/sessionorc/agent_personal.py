"""The Personal repo at the home (design §4.9f *The Personal repo*, TD-3640): `personal_set`, the Settings page's
**Use a repo I have**, **Make one for me** and **Clear**, and the filing of an approved part into it, with its
retries. The rules and the writer are `personal`'s. A mixin `HostAgent` inherits, beside the intake's.

A push is never made under the intake's lock: a part is written `sending` under it, filed by a task of its own with
the lock free, and written `filed` or `failed` under it again, so an Add is never held up by a slow origin."""

from __future__ import annotations

import asyncio
import logging
import secrets
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import accounts, agent_common, hosts, intake, paths, personal, teamstore
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.instants import instant
from sessionorc.store import _atomic_write

log = logging.getLogger("sessionorc.personal")

SECTION = personal.SECTION
GH_KEPT = 60.0  # seconds the kept answer of `gh`'s sign-in stands before it is asked again (design §4.9f)
STOPPED = "the home stopped while it was being filed"
ARRIVED = "it was filed in Personal after all"
UNSEEN = "it may be in Personal already, and Personal cannot be reached to look"


class PersonalMixin:
    """Expects `mode`, `_graph`, `_bg`, `_op_start`, `_intake_lock`, `_intake_read` and `_intake_save`."""

    # -- what is set ------------------------------------------------------------------------------------

    def _personal_root(self) -> Path | None:
        """The Personal repo's checkout as the setting names it, None where none is set."""
        path = settings_mod.personal(settings_mod.load())
        return Path(path).expanduser() if path else None

    def _personal_name(self, root: Path) -> str:
        """What the roster, and so the Queue and the run logs' sweep, call the Personal checkout: its line's last
        part, which through a symlink is not the folder's own name."""
        lines = hosts.local_host().repos()
        return next((Path(r).name for r in lines if settings_mod.same_checkout(r, root)), root.name)

    def _personal_queue_id(self, seen: str) -> str:
        """A `seen` as the Queue names the entry: the accounts call the checkout *Personal*, the Queue by its
        roster name (§4.9f *A part that may already be an entry*)."""
        head, mark, tid = seen.partition("#")
        root = self._personal_root() if head == accounts.PERSONAL else None
        return f"{self._personal_name(root)}{mark}{tid}" if root is not None else seen

    def _is_personal(self, root: Path | str) -> bool:
        mine = self._personal_root()
        return mine is not None and settings_mod.same_checkout(root, mine)

    def _personal_filing(self) -> dict[str, asyncio.Task[None]]:
        return self.__dict__.setdefault("_personal_tasks", {})

    # -- `gh`'s sign-in ---------------------------------------------------------------------------------

    async def _gh_held(self) -> bool:
        """Whether `gh` holds a sign-in, as last asked (design §4.9f *Setting it*, TD-4780): the kept answer at once,
        asked again beside it where it is over `GH_KEPT` old, one asking at a time. With none kept it is waited for."""
        held: tuple[bool, float] | None = self.__dict__.get("_gh_kept")
        if held is not None and time.monotonic() - held[1] <= GH_KEPT:
            return held[0]
        asking = self.__dict__.get("_gh_asking")
        if asking is None:
            asking = self.__dict__["_gh_asking"] = asyncio.create_task(self._gh_ask())
            self._gh_tasks().add(asking)  # held though dropped, so it is not collected while it runs
            asking.add_done_callback(self._gh_asked)
        return held[0] if held is not None else await asyncio.shield(asking)

    def _gh_tasks(self) -> set[asyncio.Task[bool]]:
        return self.__dict__.setdefault("_gh_running", set())

    async def _gh_ask(self) -> bool:
        got = await asyncio.to_thread(personal.gh_holds_sign_in)
        if self.__dict__.get("_gh_asking") is asyncio.current_task():  # not dropped while it ran
            self.__dict__["_gh_kept"] = (got, time.monotonic())
        return got

    def _gh_asked(self, task: asyncio.Task[bool]) -> None:
        self._gh_tasks().discard(task)
        if self.__dict__.get("_gh_asking") is task:
            del self.__dict__["_gh_asking"]
        if not task.cancelled() and (e := task.exception()) is not None:
            log.warning("asking gh for its sign-in failed: %s: %s", type(e).__name__, e)

    def _gh_drop(self) -> None:
        """What is kept of `gh`'s sign-in forgotten, an asking under way with it: the next read asks and waits."""
        self.__dict__.pop("_gh_kept", None)
        self.__dict__.pop("_gh_asking", None)

    # -- the setting ------------------------------------------------------------------------------------

    async def rpc_personal_read(self, caller: Any = None) -> dict[str, Any]:
        """The Settings page's *Personal repo* row: the path set, and whether **Make one for me** may offer GitHub."""
        agent_common.person_only(caller, "read the Personal repo setting", SECTION, self._graph())  # type: ignore[attr-defined]
        root = self._personal_root()
        return {
            "repo": str(root or ""),
            "gh": await self._gh_held(),
            "folder": personal.FOLDER,
        }

    async def rpc_personal_set(
        self,
        repo: str = "",
        make: str = "",
        folder: str = "",
        clear: bool = False,
        caller: Any = None,
    ) -> dict[str, Any]:
        """**Use a repo I have** (`repo`, a checkout on the home), **Make one for me** (`make` `github` or `local`,
        at `folder`) or **Clear** (design §4.9f *Setting it*). A person's own act, at the home. Refused in the
        design's words, with no setting written (`personal.make` takes back what it made); **Clear** deletes
        nothing."""
        agent_common.person_only(caller, "set the Personal repo", SECTION, self._graph())  # type: ignore[attr-defined]
        if self.mode != "home":  # type: ignore[attr-defined]
            raise RpcError(f"the Personal repo is set at the home (design {SECTION})")
        if sum(bool(x) for x in (repo, make, clear)) != 1:
            raise RpcError("give one of: repo (a checkout to use), make (github or local), clear")
        if settings_mod.settings_file().exists() and settings_mod.read() is None:
            raise RpcError("settings.yml cannot be read, so nothing is written over it (design §5)")
        self._op_start("personal_set", "personal")  # type: ignore[attr-defined]
        async with self.__dict__.setdefault("_personal_setting", asyncio.Lock()):
            if clear:
                await self._personal_write("")
                return {"repo": ""}
            try:
                if make:
                    root = await asyncio.to_thread(personal.make, folder, make)
                else:
                    root = await asyncio.to_thread(personal.check, repo, self._serviced_by)
                    await asyncio.to_thread(personal.ensure_ledger, root)
            except personal.Refused as e:
                if make == "github":
                    self._gh_drop()  # GitHub may have refused the sign-in the page offered it on
                raise RpcError(str(e)) from None
            await self._personal_write(str(root))
        return {"repo": str(root), "name": root.name}

    def _serviced_by(self, root: Path) -> str:
        """The team whose `repo:` is `root`'s, "" where none is. A team names its repo as the roster does, which
        may be by a symlink's name."""
        names = {root.name} | {Path(r).name for r in hosts.local_host().repos() if settings_mod.same_checkout(r, root)}
        by_repo = teamstore.switched_by_repo(settings_mod.load())
        return next((team for n in sorted(names) for team in by_repo.get(n) or ()), "")

    async def _personal_write(self, path: str) -> None:
        """The setting written, its checkout on the roster; one the home added for an earlier setting leaves it. Where
        it moved, the reading of the checkout that was the Personal repo and of the one that is are sent again: which
        one it is is read from `settings.yml` as a reading answers, and nothing else would send it (§4.5 *The Repo
        page's own time*, TD-4774)."""
        held = settings_mod.load().get("personal")  # this key alone is read before the roster's writes
        was = held if isinstance(held, dict) else {}
        roster = hosts.local_host().repos()
        same = bool(path) and was.get("repo") == path
        added = bool(was.get("added")) if same else False
        if path and not any(settings_mod.same_checkout(r, path) for r in roster):
            await asyncio.to_thread(_roster_add, path)
            added = True
        if not same and was.get("added") and was.get("repo"):
            await asyncio.to_thread(_roster_drop, str(was["repo"]))
        doc = settings_mod.load()  # loaded and saved with no await between, so no other setting's save is lost
        if path:
            doc["personal"] = {"repo": path} | ({"added": True} if added else {})
        else:
            doc.pop("personal", None)
        settings_mod.save(doc)
        log.info("personal_set: %s", path or "cleared")
        if not same:
            moved = [str(p) for p in (was.get("repo"), path) if p]
            for root, _ in list(self._repos.items()):  # type: ignore[attr-defined]
                if any(settings_mod.same_checkout(root, p) for p in moved):
                    self._repos.bump(root)  # type: ignore[attr-defined]
                    event = {"event": "repos", "root": root, "repo": self._repo_view(root)}  # type: ignore[attr-defined]
                    await self._broadcast(event)  # type: ignore[attr-defined]
        await self._intake_touch()

    async def _intake_touch(self) -> None:
        """The Queue's section is drawn from the setting, so a change of it is an intake change."""
        self.__dict__["_intake_rev"] = self.__dict__.get("_intake_rev", 0) + 1
        await self._broadcast({"event": "intake", "rev": self.__dict__["_intake_rev"]})  # type: ignore[attr-defined]

    # -- filing -----------------------------------------------------------------------------------------

    async def _personal_start(self, note: dict[str, Any], p: dict[str, Any]) -> None:
        """`p` written `sending` (the caller holds the intake lock) and its filing started."""
        if p["state"] != "sending":
            p["was"], p["state"] = p["state"], "sending"
        p["why"] = ""
        await self._intake_save(note)  # type: ignore[attr-defined]
        pid = p["id"]
        tasks = self._personal_filing()
        if pid not in tasks or tasks[pid].done():
            task = tasks[pid] = asyncio.create_task(self._personal_file(pid))
            self._bg.add(task)  # type: ignore[attr-defined]
            task.add_done_callback(self._bg.discard)  # type: ignore[attr-defined]

    async def _personal_wait(self, pid: str) -> None:
        """The filing of `pid` under way, waited for: the press's answer says where it ended."""
        if (task := self._personal_filing().get(pid)) is not None:
            await asyncio.shield(task)

    async def _personal_file(self, pid: str) -> None:  # noqa: C901 — TD-3722
        root = self._personal_root()
        async with self._intake_lock():  # type: ignore[attr-defined]
            note, p = await self._intake_read(pid)  # type: ignore[attr-defined]
            if p["state"] != "sending":
                return
            if root is None:
                p["state"], p["why"] = "ready", ""  # cleared meanwhile: drawn as with none set
                await self._intake_save(note)  # type: ignore[attr-defined]
                return
            p.setdefault("take", secrets.token_hex(16))
            if not p.get("big") and self._personal_has_large(note, p):
                p["big"] = agent_common.mint_draft()  # recorded here: no note is written outside the lock
            await self._intake_save(note)  # type: ignore[attr-defined]
        loop = asyncio.get_running_loop()

        def pushing() -> None:  # in the writer's thread: the mark is on disk before the push is sent
            asyncio.run_coroutine_threadsafe(self._personal_mark(pid), loop).result()

        tid, why, refused = "", "", False
        try:
            files = await asyncio.to_thread(self._personal_files, note, p)
            words = p["words"]
            if p.get("still_open"):
                words = f"{words}\n\nStill open, to decide later: {p['still_open']}"
            tid = await asyncio.to_thread(
                personal.file_part,
                root,
                take=p["take"],
                title=p["title"],
                priority=p["priority"],
                words=words,
                files=files,
                before_push=pushing,
            )
        except personal.EntryRefused as e:
            why, refused = str(e), True
        except personal.Refused as e:
            why = str(e)
        except Exception as e:  # noqa: BLE001 — never left `sending`: the part says why, and is tried again
            log.exception("filing %s in Personal failed", pid)
            why = f"{type(e).__name__}: {e}"
        async with self._intake_lock():  # type: ignore[attr-defined]
            note, p = await self._intake_read(pid)  # type: ignore[attr-defined]
            if p["state"] != "sending":
                return
            now = datetime.now(UTC)
            if tid:
                self._personal_filed(p, tid, now)
            else:
                p["state"], p["why"] = "failed", why
                p["tries"] = int(p.get("tries") or 0) + 1
                p["refused"] = refused
                wait = personal.RETRY_MINUTES[min(p["tries"], len(personal.RETRY_MINUTES)) - 1]
                p["next_try"] = "" if refused else (now + timedelta(minutes=wait)).isoformat()
                log.warning("intake %s: not filed: %s", pid, why)
            await self._intake_save(note)  # type: ignore[attr-defined]
            if tid:
                await asyncio.to_thread(self._personal_claim, note, p, root)

    def _personal_filed(self, p: dict[str, Any], tid: str, now: datetime) -> None:
        intake.done(p, "filed", now)
        p["entry"] = tid
        for k in ("next_try", "refused", "tries"):
            p.pop(k, None)

    async def _personal_mark(self, pid: str) -> None:
        async with self._intake_lock():  # type: ignore[attr-defined]
            note, p = await self._intake_read(pid)  # type: ignore[attr-defined]
            p["pushed"] = True
            await self._intake_save(note)  # type: ignore[attr-defined]

    def _personal_has_large(self, note: dict[str, Any], p: dict[str, Any]) -> bool:
        src = paths.attachments_dir() / (note.get("draft") or "none")
        return any((src / n).is_file() and (src / n).stat().st_size > personal.FILE_MAX for n in p["files"])

    def _personal_files(self, note: dict[str, Any], p: dict[str, Any]) -> list[personal.File]:
        """The part's files for the writer. One over `FILE_MAX` is copied, before the first try, to the draft folder of
        the entry's own that `p["big"]` names, claimed `intake:<note id>`, which every later try uses again (§4.9f
        *What it writes*). Run in a thread: `note` and `p` are read, never written."""
        src = paths.attachments_dir() / (note.get("draft") or "none")
        out: list[personal.File] = []
        for name in p["files"]:
            big = paths.attachments_dir() / p["big"] / name if p.get("big") else None
            if big is not None and big.is_file():
                out.append(personal.File(name, big, big))
                continue
            path = src / name
            if not path.is_file():
                raise personal.Refused(f"its file {name} is no longer kept")
            if path.stat().st_size <= personal.FILE_MAX:
                out.append(personal.File(name, path))
                continue
            folder = paths.attachments_dir() / p["big"]
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not (folder / paths.DRAFT_CLAIM).exists():
                agent_common.claim_draft(folder, f"intake:{note['id']}", datetime.now(UTC))
            part = folder / f".{name}.part"  # whole or not there: a later try takes what it finds under the name
            shutil.copyfile(path, part)
            part.replace(folder / name)
            out.append(personal.File(name, folder / name, folder / name))
        return out

    def _personal_claim(self, note: dict[str, Any], p: dict[str, Any], root: Path | None) -> None:
        """The filed entry's id added to its large files' claim, so they are kept while it is open (§4.9f *Pictures
        outlive their note*). Done again at a start for a home stopped between the push and here."""
        if root is None or not p.get("big") or not p.get("entry"):
            return
        folder = paths.attachments_dir() / p["big"]
        if not folder.is_dir():
            return
        try:
            agent_common.claim_entries(folder, self._personal_name(root), [p["entry"]], datetime.now(UTC))
        except OSError as e:
            log.warning("intake %s: could not claim %s: %s", p["id"], folder.name, e)

    async def _personal_look(self, pid: str) -> None:
        """Before **Fix it** or **Drop it** on a part *Not filed yet* whose push was ever sent: the entry may be in
        Personal already. Found, the part is `filed` and the press refused; so it is where origin cannot be reached
        (§4.9f *Fix it or Drop it*). Where no push was sent, or none is set, nothing is looked at."""
        _, p = await self._intake_read(pid)  # type: ignore[attr-defined]
        root = self._personal_root()
        if root is None or p["state"] != "failed" or not p.get("pushed"):
            return
        try:
            tid = await asyncio.to_thread(personal.find, root, str(p.get("take") or ""))
        except personal.Refused as e:
            raise RpcError(f"{UNSEEN} ({e})") from None
        if not tid:
            return
        async with self._intake_lock():  # type: ignore[attr-defined]
            note, p = await self._intake_read(pid)  # type: ignore[attr-defined]
            if p["state"] == "failed":
                self._personal_filed(p, tid, datetime.now(UTC))
                await self._intake_save(note)  # type: ignore[attr-defined]
                await asyncio.to_thread(self._personal_claim, note, p, root)
        raise RpcError(ARRIVED)

    # -- the clock, and the start -----------------------------------------------------------------------

    async def _personal_pass(self, now: datetime) -> None:
        """Each tick at the home, with a repo set: a part *Not filed yet* whose time has come is tried again, and a
        part of a note that named Personal, and that the person has put no more words to, is filed with nothing to
        approve (§4.9f *The road, whole*)."""
        if self._personal_root() is None:
            return
        async with self._intake_lock():  # type: ignore[attr-defined]
            for note in (await asyncio.to_thread(intake.read_notes))[0]:
                for p in note["parts"]:
                    if p["place"] != intake.PERSONAL:
                        continue
                    due = p["state"] == "failed" and not p.get("refused") and (at := instant(p.get("next_try")))
                    named = p["state"] == "ready" and note.get("place") == intake.PERSONAL
                    named = named and not p.get("take") and not p.get("changed")
                    if (due and at <= now) or named:
                        await self._personal_start(note, p)

    async def _personal_resume(self, note: dict[str, Any], p: dict[str, Any]) -> bool:
        """A Personal part a stopped home left: `sending` is *Not filed yet* and due at once (it looks before it
        files), and a filed one's large files are claimed. True where the part is Personal's, not the hand-off's."""
        if p["place"] != intake.PERSONAL:
            return False
        if p["state"] == "sending":
            p["state"], p["why"], p["next_try"] = "failed", STOPPED, datetime.now(UTC).isoformat()
            await self._intake_save(note)  # type: ignore[attr-defined]
        elif p["state"] == "filed":
            await asyncio.to_thread(self._personal_claim, note, p, self._personal_root())
        return True


def _roster_add(path: str) -> None:
    reg = hosts.local_host().repos_registry
    reg.parent.mkdir(parents=True, exist_ok=True)
    with reg.open("ab+") as f:  # appended, never rewritten: nothing of the roster is lost
        f.seek(0, 2)
        ends = f.tell() == 0 or (f.seek(-1, 2), f.read(1))[1] == b"\n"
        f.write((b"" if ends else b"\n") + f"{path}\n".encode())


def _roster_drop(path: str) -> None:
    reg = hosts.local_host().repos_registry
    try:
        lines = reg.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return
    kept = [x for x in lines if x.strip() != path]
    if kept != lines:
        _atomic_write(reg, "".join(kept))
