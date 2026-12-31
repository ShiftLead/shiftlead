"""The director's `merge` delegation at the host agent (design §4.9b *Acting by delegation*, *How the person sees the
acts*, §4.7 `ao pr show` and `ao pr merge`, TD-1936): `pr_show`, a plain read of one pull request from the forge with
its ready fields; `pr_merge`, the director seat's merge of one in the person's merge line, run by the host agent in a
tree of its own, which writes the act record; and the daily digest of the acts under `director.review: digest`. A mixin
`HostAgent` inherits.
"""

from __future__ import annotations

import asyncio
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import board as board_mod
from sessionorc import board_moved, cadence, director_merge, director_work, reports, workorders
from sessionorc import held as held_mod
from sessionorc import settings as settings_mod
from sessionorc import sync as sync_mod
from sessionorc.agent_common import RpcError, log
from sessionorc.instants import must
from sessionorc.models import PERSON, MailEntry, Session, has_work, now_iso

FULL_SHA = re.compile(r"[0-9a-f]{40}")
# the two commands for a delegate's answer name each other where the repo is the other kind (§4.7, TD-3622)
MOVED_REPO = "{repo} has moved to Ledgerboard: 4: answer its entry with `ao decide {repo}#TD-n` (design §4.4b)"
OLD_REPO = "{repo} has not moved to Ledgerboard: 4: answer its board line with `ao board decide {repo} board:<key>`"
READY_FIELDS = ("waits_merge", "evidence", "reader_pass", "ready", "read_head")


def digest_due(now: datetime, at: str, last: str | None) -> bool:
    """The digest is due (§4.9b *How the person sees the acts*): it is at or after today's `at` (a local `HH:MM`) on
    this host's calendar, and the last digest was written before today's `at`."""
    local = now.astimezone()
    hh, mm = (int(x) for x in at.split(":"))
    due = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if local < due:
        return False
    return last is None or must(last) < due.astimezone(UTC)


def digest_text(acts: list[MailEntry]) -> str:
    """The digest's words (§4.9b): *The director acted for you n times*, then each act's first line by its PR."""
    n = len(acts)
    head = f"The director acted for you {n} time{'' if n == 1 else 's'}"
    lines = [f"- {(a.abouts or [a.about or ''])[0]}: {(a.text or '').splitlines()[0]}" for a in acts]
    return head + "\n\n" + "\n".join(lines)


class DirectorMixin:
    """`pr_show`, `pr_merge` and the digest. The host agent's records, readings and mailboxes are its own."""

    # -- the reading's repo for a `<repo>#<n>` --------------------------------------------------------------------

    def _pr_repo(self, ref: str) -> tuple[dict[str, Any], int]:
        """The registered repo and PR number `ref` (`<repo>#<n>`) names: refused *unknown repo* where no registered
        repo has that name (§4.7)."""
        p = director_work.parse(ref)
        if p is None or p.kind != "pr":
            raise RpcError(f"{ref!r} is no PR: name it <repo>#<n> (design §4.7)")
        r = director_work.by_name(self._repos).get(str(p.repo))  # type: ignore[attr-defined]
        if r is None:
            raise RpcError(f"{director_merge.UNKNOWN_REPO}: {p.repo} is not a registered repo (design §4.7)")
        return r, int(p.key)

    @staticmethod
    def _gh_repo(r: dict[str, Any]) -> str:
        """`gh -R`'s name for a registered repo, refused *not a GitHub repo* on any other forge (§4.7)."""
        remote = str(r.get("remote") or "")
        if reports.forge_of(remote)[0] != "github" or not (got := director_merge.slug(remote)):
            raise RpcError(f"{director_merge.NOT_GITHUB}: {r.get('name')} (design §4.7)")
        return got

    def _open_row(self, r: dict[str, Any], n: int) -> dict[str, Any] | None:
        prs = r.get("prs") if isinstance(r.get("prs"), dict) else {}
        return next((p for p in prs.get("open") or [] if isinstance(p, dict) and p.get("number") == n), None)

    # -- ao pr show -------------------------------------------------------------------------------------------------

    async def rpc_pr_show(self, pr: str) -> dict[str, Any]:
        """`ao pr show <repo>#<n>` (design §4.7, §4.9b *Acting by delegation*, TD-1936): a plain read for any session,
        under no grant, of the PR from the forge now (`gh -R`, no checkout needed) — its state, title, body, head (the
        full sha), files and diff (cut at 200 KB, `truncated`; None with `diff_refused` saying why where the forge
        refuses it as too large) — with its open row's `waits_merge`, `evidence`,
        `reader_pass` and `ready` and the `read_head` they were read at, all None where the PR is not open or `merge`
        is not delegated, and `ready` None where `read_head` is not the live head. Refused *unknown repo* and *not a
        GitHub repo*. The home's."""
        r, n = self._pr_repo(str(pr))
        repo = self._gh_repo(r)
        got = await asyncio.to_thread(director_merge.read_pr, repo, n)
        if isinstance(got, str):
            raise RpcError(f"{r.get('name')}#{n} could not be read from the forge: {got}")
        row = self._open_row(r, n) if got["state"] == "open" else None
        on = settings_mod.merge_delegated(settings_mod.load()) and row is not None and "ready" in row
        fields = {k: (row.get(k) if on and row is not None else None) for k in READY_FIELDS}
        if fields["ready"] is not None and fields["read_head"] != got["head"]:
            fields["ready"] = None
        return {
            "repo": str(r.get("name")),
            "pr": n,
            "url": got["url"],
            "state": got["state"],
            "title": got["title"],
            "body": got["body"],
            "head": got["head"],
            "base": got["base"],
            "fork": got["fork"],
            "files": got["files"],
            "diff": got["diff"],
            "diff_refused": got.get("diff_refused"),
            "truncated": got["truncated"],
            **fields,
        }

    # -- ao pr merge ------------------------------------------------------------------------------------------------

    async def rpc_pr_merge(  # noqa: C901 — TD-3723
        self, pr: str, head: str = "", why: str = "", for_: str = "", caller: Any = None
    ) -> dict[str, Any]:
        """`ao pr merge <repo>#<n> --head <sha> --for person --why "<line>"` (design §4.7, §4.9b *Acting by
        delegation*, TD-1936): the director seat's alone, under `merge`. The host agent reads the PR from the forge
        now, *head moved* first against `head` and the rest at that head, never from the reading, and refuses, naming
        why: *not the director*, *director.work is off*, *merge not delegated*, *not a GitHub repo*, *no checkout on
        this host*, *no agent-cadence pin*, *head moved: <sha>*, *a fork's PR*, *another login's PR*,
        *the home's login is unread*, *the director's own PR*, *not waiting on your merge*, *held by <session>*,
        *not ready*, *outside merge paths: <file>*, *gate: FAIL <row>*. Then, one merge at a time in the
        repo, in its own detached tree under `merges/<repo>/` moved to the PR's base, cadence step 5: the gate, the
        squash message signed by the seat's name and the merge at `head`. On success the act record, a `note
        --shows act` from the seat to the person (§4.9b *How the person sees the acts*)."""
        me = self._graph().get(str(caller)) if caller is not None else None  # type: ignore[attr-defined]
        if me is None or not director_work.director_seat(me):
            raise RpcError(director_merge.NOT_DIRECTOR)
        doc = settings_mod.load()
        if not settings_mod.director_works(doc) or not has_work(me.capabilities):
            raise RpcError(director_work.WORK_OFF)
        if "merge" not in settings_mod.director(doc)["delegate"]:
            raise RpcError(director_merge.NOT_DELEGATED)
        if for_ != PERSON:
            raise RpcError("ao pr merge acts --for person (design §4.7)")
        why = " ".join(str(why or "").split())
        if not why:
            raise RpcError("ao pr merge needs --why: the class and why it is in your merge line (design §4.7)")
        head = str(head or "").strip().lower()
        if not FULL_SHA.fullmatch(head):
            raise RpcError("--head is the full sha of the head you judged in ao pr show (design §4.7)")
        r, n = self._pr_repo(str(pr))
        repo = self._gh_repo(r)
        root = str(r.get("root") or "")
        if not root or not Path(root).is_dir():
            raise RpcError(f"{director_merge.NO_CHECKOUT}: {r.get('name')} (design §4.9b)")
        if not cadence.pinned(root):
            raise RpcError(f"{director_merge.NO_PIN}: {r.get('name')} (design §4.9b)")
        got = await asyncio.to_thread(director_merge.read_pr, repo, n)
        if isinstance(got, str):
            raise RpcError(f"{r.get('name')}#{n} could not be read from the forge: {got}")
        if got["state"] != "open":
            raise RpcError(f"{director_merge.NOT_WAITING}: it is {got['state']}")
        if got["head"] != head:
            raise RpcError(director_merge.HEAD_MOVED.format(head=got["head"]))
        if got["fork"]:
            raise RpcError(director_merge.FORK)
        whose = await asyncio.to_thread(self._outside, root, {**got, "number": n})  # type: ignore[attr-defined]
        if whose == reports.LOGIN_UNREAD:  # waited on, never a merge on a guess (§4.4, TD-3150)
            raise RpcError(f"{reports.LOGIN_UNREAD}: try again (design §4.4)")
        if whose:
            raise RpcError(f"{director_merge.ANOTHERS}: {whose}")
        refused = self._merge_refusal(me, r, n, got)
        if refused:
            raise RpcError(refused)
        locks: dict[str, asyncio.Lock] = self.__dict__.setdefault("_merge_locks", {})
        lock = locks.setdefault(str(r.get("name")), asyncio.Lock())
        async with lock:  # one merge at a time in a repo's tree, a second waiting for the first (§4.9b)
            where = await asyncio.to_thread(director_merge.tree, root, str(r.get("name")), got["base"] or "main")
            if isinstance(where, str):
                raise RpcError(f"the merge tree could not be made: {where}")
            name = str(me.name or me.id)
            failed, _ = await asyncio.to_thread(director_merge.gate_and_merge, where, n, head, name)
        if failed:
            raise RpcError(failed)
        ref = f"{r.get('name')}#{n}"
        mid = self._act_record(me, ref, why, got["title"], got["url"])
        log.info("%s: the director merged %s at %s for the person (%s)", me.id, ref, head[:12], why)
        self._repos_fresh = True  # the next tick reads the PRs again: this one has closed
        return {"merged": True, "pr": ref, "head": head, "act": mid, "url": got["url"]}

    def _merge_refusal(self, me: Session, r: dict[str, Any], n: int, got: dict[str, Any]) -> str | None:  # noqa: C901 — TD-3723
        """What refuses the merge once the live read stands at `--head` (§4.9b): the director's own PR, a PR not
        waiting on the person's merge, one another live session holds, one not ready at that head, one with a file
        outside the merge paths. None: none does."""
        # the director's own record first: the seat has no `repo`, so it is in no repo's records (TD-1936 round 3)
        if director_merge.wrote(me, n, got["branch"]):
            return director_merge.OWN_PR
        # the PR's own repo's records: a PR number repeats across repos (§4.4 *The director's ready fields*)
        # a record with no `repo` counts by its directory, as the mail stamp reads it (TD-3130)
        records = self._merge_records(str(r.get("root")))  # type: ignore[attr-defined]
        authors = director_merge.authors(n, got["branch"], records)
        author = authors[0] if authors else None
        if author is not None and director_work.director_seat(author):
            return director_merge.OWN_PR
        po = r.get("pr_orders") or {}
        # a live session other than its author holding it, as a work order, by its entry or as the reading's holder
        # of a filing PR (`red_holders`' names, TD-1811); the author's own claim never refuses (§4.9b)
        who = director_merge.holders(n, got["branch"], got["files"], records, author)
        mine = {str(author.name or ""), str(author.id)} if author is not None else set()
        order = (po.get("held") or {}).get(str(n)) or []
        who += [str(x) for x in ([order] if isinstance(order, str) else order) if str(x) not in (*who, *mine)]
        if who:
            return director_merge.HELD_BY.format(who=", ".join(who))
        if not director_merge.waits_merge(n, got["branch"], records, po):
            return director_merge.NOT_WAITING
        held = sync_mod.held_globs(str(r.get("root")))
        if held is None:
            return f"{director_merge.NOT_READY}: the repo's .shiftlead.yml held: could not be read"
        row = self._open_row(r, n) or {}
        seen = row.get("head_seen") if row.get("head") == got["head"] else None
        held_files = held_mod.match(got["files"], held)
        reader = (
            bool(held_files) and bool(seen) and director_merge.reader_pass((po.get("reads") or {}).get(str(n)), seen)
        )
        word = director_merge.evidence(got["comments"])
        green = director_merge.precheck_green(got["rollup"])
        if not director_merge.ready(green, word, got["files"], held, reader):
            said = []
            if not green:
                said.append(f"precheck {director_merge.precheck_word(got['rollup']) or 'none'}")
            if word not in director_merge.PASSED:
                said.append(f"review {word or 'none'}")
            if len(got["files"]) >= director_merge.MANY_FILES:
                said.append(f"{len(got['files'])} files")
            if held_files and not reader:
                said.append(f"no reader's pass on {held_files[0]}")
            return f"{director_merge.NOT_READY}: {', '.join(said) or 'not ready at its head'}"
        bound = director_merge.bound(str(r.get("root")), settings_mod.director(settings_mod.load())["merge_paths"])
        if isinstance(bound, str):
            return f"the merge paths could not be read: {bound}"
        if (out := bound.outside(got["files"])) is not None:
            return director_merge.OUTSIDE.format(file=out)
        return None

    # -- ao board decide --------------------------------------------------------------------------------------------

    async def rpc_board_decide(
        self, repo: str, key: str, answer: str = "", why: str = "", for_: str = "", caller: Any = None
    ) -> dict[str, Any]:
        """`ao board decide <repo> board:<key> --answer "<label>" --for person --why "<line>"` (design §4.7, §4.9b
        *Acting by delegation*, *`decide`*, §4.4 *A delegated answer*, TD-3131): the director seat's alone, under the
        `work` grant and the `decide` delegation. Refused, naming why, in §4.7's order: *not the director*, *decide not
        delegated*, *director.work is off*, *no board*; then on the item, found on origin's head as the write-back
        finds it (`board.delegated_decide`): *no line board:<key> …*, *not a decide*, *already decided*, *hidden until
        <date>*, *you replied*, *not an offered answer*, *a form needs your words*, *for whom: <names>*, and
        ledgerboard's `delegate_problem()` rule verbatim. Written as the write-back writes the person's Decide, in the
        delegated form, `plan_edit` given `by` the person and `delegate` the seat's name, and landed by the
        write-back's own PR; on success the act record, a `note --shows act` from the seat to the person, `--about
        board:<key>`."""
        me, why = self._delegate_checks(answer, why, for_, caller, "ao board decide", "one of the item's own answers")
        r = director_work.by_name(self._repos).get(str(repo))  # type: ignore[attr-defined]
        root = str((r or {}).get("root") or "")
        if r is None or not root or not Path(root).is_dir() or workorders.board_path(root)[1] is None:
            if r is not None and self._is_moved(root):  # type: ignore[attr-defined]
                raise RpcError(MOVED_REPO.format(repo=repo))
            raise RpcError(f"{board_mod.NO_BOARD}: {repo} (design §4.9b)")
        if self._is_moved(root):  # type: ignore[attr-defined]
            raise RpcError(MOVED_REPO.format(repo=repo))
        self._board_served(Path(root))  # type: ignore[attr-defined]
        name = str(me.name or me.id)
        try:
            done = await asyncio.to_thread(board_mod.delegated_decide, root, str(key or ""), str(answer), name)
        except board_mod.Refused as e:
            raise RpcError(str(e)) from None
        log.info("board %s: %s (the director, for %s)", root, done["message"], done["person"])
        await self._reread_board(root)  # type: ignore[attr-defined]
        ref = str(done.get("key") or key)
        mid = self._decide_record(me, r, ref, why, done)
        return {**done, "repo": str(r.get("name")), "act": mid}

    # -- ao decide --------------------------------------------------------------------------------------------------

    def _delegate_checks(
        self, answer: str, why: str, for_: str, caller: Any, command: str, offers: str
    ) -> tuple[Session, str]:
        """What `ao board decide` and `ao decide` refuse alike, in §4.7's order: *not the director*, *decide not
        delegated*, *director.work is off*, `--for person`, and a `--why` and an `--answer`. The seat's record and the
        why on one line."""
        me = self._graph().get(str(caller)) if caller is not None else None  # type: ignore[attr-defined]
        if me is None or not director_work.director_seat(me):
            raise RpcError(board_mod.NOT_DIRECTOR)
        doc = settings_mod.load()
        if "decide" not in settings_mod.director(doc)["delegate"]:
            raise RpcError(board_mod.DECIDE_NOT_DELEGATED)
        if not settings_mod.director_works(doc) or not has_work(me.capabilities):
            raise RpcError(director_work.WORK_OFF)
        if for_ != PERSON:
            raise RpcError(f"{command} answers --for person (design §4.7)")
        why = " ".join(str(why or "").split())
        if not why:
            raise RpcError(f"{command} needs --why: the preference or decision that covers it (design §4.7)")
        if not " ".join(str(answer or "").split()):
            raise RpcError(f"{command} needs --answer: {offers} (design §4.7)")
        return me, why

    async def rpc_entry_decide(
        self, ref: str, answer: str = "", why: str = "", for_: str = "", caller: Any = None
    ) -> dict[str, Any]:
        """`ao decide <repo>#TD-n --answer "<label>" --for person --why "<line>"` (design §4.4b *A delegate's answer*,
        §4.7, TD-3622): the director seat's answer to the question a moved repo's entry holds, under the same grant,
        delegation and toggle as `ao board decide`. ledgerboard's `plan_answer` writes it with the person as `by` and
        the seat as the delegate, refusing in its own words, and it lands as a press; on success the act record,
        `--about <repo>#TD-n`, drawn on the entry's card. A repo not moved is refused, naming `ao board decide`."""
        me, why = self._delegate_checks(answer, why, for_, caller, "ao decide", "one of the entry's own answers")
        p = director_work.parse(str(ref))
        if p is None or p.kind != "entry":
            raise RpcError(f"{ref!r} is no entry: name it <repo>#TD-n (design §4.7)")
        r = director_work.by_name(self._repos).get(str(p.repo))  # type: ignore[attr-defined]
        root = str((r or {}).get("root") or "")
        if r is None or not root or not Path(root).is_dir():
            raise RpcError(f"{director_merge.UNKNOWN_REPO}: {p.repo} is not a registered repo (design §4.7)")
        if not self._is_moved(root):  # type: ignore[attr-defined]
            raise RpcError(OLD_REPO.format(repo=p.repo))
        self._board_served(Path(root))  # type: ignore[attr-defined]
        name = str(me.name or me.id)
        try:
            done = await asyncio.to_thread(board_moved.delegate_answer, root, p.key, str(answer), name)
        except board_mod.Refused as e:
            raise RpcError(str(e)) from None
        if done.get("gone"):
            raise RpcError(f"{p.ref} is not an open entry: archived or missing on origin (design §4.4b)")
        log.info("ledger %s: %s (the director, for %s)", root, done.get("message"), done.get("person"))
        await self._reread_board(root)  # type: ignore[attr-defined]
        mid = self._decide_record(me, r, p.ref, why, {**done, "text": done.get("title")})
        return {**done, "repo": str(r.get("name")), "id": p.key, "act": mid}

    # -- the act record and the digest ------------------------------------------------------------------------------

    def _director_note(self, me: Session, text: str, shows: str, about: str | None, **extra: Any) -> MailEntry:
        """A note the host agent writes from the director seat to the person (§4.9b *How the person sees the acts*):
        in the person inbox and the seat's outbox, outside §4.10's per-sender depths and unchecked."""
        mid = "m-" + secrets.token_hex(6)
        entry = MailEntry(
            id=mid,
            from_=self._address(me),  # type: ignore[attr-defined]
            to=[PERSON],
            at=now_iso(),
            kind="note",
            text=text,
            about=about,
            abouts=[about] if about else [],
            shows=shows,
            team=me.team,
            **extra,
        )
        mine = self._copy(entry)  # type: ignore[attr-defined]
        mine.abouts, mine.acts = list(entry.abouts), list(entry.acts)
        self.person_inbox.append(mine)  # type: ignore[attr-defined]
        self.person_store.save(self.person_inbox)  # type: ignore[attr-defined]
        me.outbox.append(entry)
        self._save(me)  # type: ignore[attr-defined]
        return entry

    def _act_record(self, me: Session, ref: str, why: str, title: str, url: str = "") -> str:
        """The act record of a merge (§4.9b *How the person sees the acts*): a `note --shows act` from the seat to the
        person, `--about` the PR, its text the act and the director's `--why`, then the PR, linked. Its id."""
        pr = f"[{ref}]({url})" if url else ref
        text = f"merged for you: {why}\n\n{pr} {title}".rstrip()
        return self._director_note(me, text, "act", ref).id

    def _decide_record(self, me: Session, r: dict[str, Any], ref: str, why: str, done: dict[str, Any]) -> str:
        """The act record of a delegated answer (§4.9b *How the person sees the acts*, TD-3131): a `note --shows act`
        from the seat to the person, `--about board:<key>`, its text *answered for you: "<answer>" — <why>*, then the
        line's words and the write-back PR that landed it, linked where the repo is on GitHub, which the digest's link
        reads. Its id."""
        pr = done.get("pr")
        slug = director_merge.slug(str(r.get("remote") or "")) or ""
        landed = ""
        if pr:
            name = f"{r.get('name')}#{pr}"
            # github.com's slug is OWNER/REPO; another host's carries its host, and is named without a link
            landed = f"[{name}](https://github.com/{slug}/pull/{pr})" if slug.count("/") == 1 else name
        text = f'answered for you: "{done["answer"]}" — {why}\n\n{ref} {done.get("text") or ""} {landed}'.rstrip()
        return self._director_note(me, text, "act", ref).id

    async def _director_digest(self, now: datetime) -> None:
        """The director's daily digest (§4.9b *How the person sees the acts*, TD-1936): under `director.review:
        digest`, at the first tick at or after `director.digest_at` each day, while an open act record no digest has
        listed stands, one `note --shows digest` from the director seat to the person with no `--about`, listing each
        such act (`acts`), each marked `listed`; the seat keeps `last_digest.at`. Written whether `director.work` is
        on or not, so the one due at its turn-off is still written."""
        d = settings_mod.director(settings_mod.load())
        if d["review"] != "digest":
            return
        me = next((r for r in self._graph().values() if director_work.director_seat(r)), None)  # type: ignore[attr-defined]
        if me is None:
            return
        last = (me.last_digest or {}).get("at") if isinstance(me.last_digest, dict) else None
        if not digest_due(now, str(d["digest_at"]), last):
            return
        mine = self._address(me)  # type: ignore[attr-defined]
        acts = [
            e
            for e in self.person_inbox  # type: ignore[attr-defined]
            if e.shows == "act" and e.from_ == mine and not e.closed_reason and not e.listed
        ]
        if not acts:
            return
        entry = self._director_note(me, digest_text(acts), "digest", None, acts=[a.id for a in acts])
        for a in acts:
            self._mark(a.id, listed=entry.id)  # type: ignore[attr-defined]
        me.last_digest = {"at": now_iso()}
        self._save(me)  # type: ignore[attr-defined]
        log.info("%s: the director's digest %s lists %d act(s)", me.id, entry.id, len(acts))
