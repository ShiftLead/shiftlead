"""The `ao login` and `ao account` verbs (design §4.2b *Controls and verbs*, TD-1974): each a person's own act
(`mail.PERSON_ONLY`, §4.8), acting on the host it is run on and refused before the switch-over (no `logins.yml`).
Run at the home with `host` naming a node, the act is that node's: `agent_nodetools._route_login_act` sends it, so a
handler's own `host` names the host it runs on and is read no further (§4.2b *A node's logins*, TD-2768).
Each edit is one `logins.update` — the file as it stands, under the one lock, committed as `logins: <change>` — made by
`sessionorc.logins`' pure edits; a write sends back the entry's version it read, and one over a newer version is
refused. The kept Tools read is dropped after a write, so the next `tools` reads afresh. A mixin `HostAgent`
inherits.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from sessionorc import adapters, agent_common, agent_settings, builtinstore, containers, logins
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError, log
from sessionorc.models import is_ended

SECTION = "§4.2b *Controls and verbs*"


class LoginsMixin:
    async def _login_write(self, edit: Callable[[dict[str, Any]], str]) -> dict[str, Any]:
        """One write of the host's logins: `edit` makes it on the file as it stands, its words the change. Its
        `logins:` commit is made under the home's one committer's lock (`_commit_defs`), so a reserve's `settings:`
        commit, detached by an earlier join, never meets it on git's index lock and is lost (TD-2471)."""
        try:
            async with self._defs_lock:
                words = await asyncio.to_thread(logins.update, edit)
        except logins.LoginError as e:
            raise RpcError(str(e)) from None
        except OSError as e:
            log.warning("a logins write failed: %s", e)
            raise RpcError(f"this host's logins could not be written: {type(e).__name__}") from None
        self._tools_gen += 1  # a read in flight settled the file as it was: it is not kept (`_tools_keep`)
        self._tools_kept = None  # the page reads afresh: what it drew is stale
        self._node_wrote()  # a node reads at once, for the report it sends its home (§4.2b *The report*)
        return {"change": words}

    async def _login_keys(self) -> list[str]:
        """This host's logins' keys as the file stands, none before the switch-over or where it cannot be read (the
        write that follows says why)."""
        try:
            data = await asyncio.to_thread(logins.load)
        except logins.LoginError:
            return []
        return sorted((data or {}).get("logins") or {})

    @staticmethod
    def _setting_rules(lk: str, e: dict[str, Any], families: Any = None) -> dict[str, Any]:
        """What `logins.setting_value` checks a setting of login `lk` by: its tool's default home, whether the tool
        reports spend, and its account's model families."""
        tool = logins.split(lk)[0]
        try:
            ad = adapters.get(tool)
        except KeyError:
            raise logins.LoginError(f"{lk}'s tool {tool} has no adapter here") from None
        folder = Path(str(e.get("folder") or "")).expanduser()
        try:
            default = adapters.same_home(folder, ad.default_home(os.environ))
        except Exception:  # noqa: BLE001 — an adapter with no default home: the folder is its own
            default = False
        return {"default_home": default, "spends": adapters.meters_spend(ad), "families": families}

    async def _login_signed_in(self, lk: str) -> bool:
        """Whether the read draws the login signed in: its shell then types the tool alone, not a sign-in."""
        tool, name = logins.split(lk)
        read = self._tools_kept if self._tools_kept is not None else await self._tools_reread()
        return any(
            lg.get("name") == name and lg.get("state") in ("signed_in", "limited", "name_account")
            for card in read.get("tools") or []
            if card.get("adapter") == tool
            for lg in card.get("logins") or []
        )

    def _login_kept(self, lk: str) -> dict[str, Any] | None:
        """The login's account as the kept read drew it, or None."""
        tool, name = logins.split(lk)
        for card in (self._tools_kept or {}).get("tools") or []:
            if card.get("adapter") != tool:
                continue
            for lg in card.get("logins") or []:
                if lg.get("name") == name:
                    return next((a for a in card.get("accounts") or [] if a.get("key") == lg.get("account")), None)
        return None

    def _login_users(self, lk: str) -> list[str]:
        """What runs on a login (§4.2b *⋯ on a login*): each live session of this host whose record's login key is the
        login's (§4.9e *A record's `profile`*): its `login`, which a launch writes as the key, else its `profile`, else
        `default` (TD-2320)."""
        return [
            s.id
            for s in list(self.sessions.values())  # a copy: forget reads it from the write's thread
            if not is_ended(s) and logins.record_key(s.adapter, getattr(s, "login", None), s.profile) == lk
        ]

    def _login_moved(self, adapter: str, lg: dict[str, Any]) -> dict[str, Any]:
        """A card's login with `moved_while_running` among its `warnings` where a session of this host still runs on it
        under another account than the login's (§4.2b *A running session follows its login*, TD-2726): matched by
        `logins.record_key`, as `_login_users` does, but a `scheduled` record runs nothing yet. None where either has
        no account to differ. A new dict and list, so the kept read is never written."""
        account, lk = lg.get("account"), f"{adapter}:{lg.get('name')}"
        if not account or not any(
            s.account
            and s.account != account
            and not is_ended(s)
            and s.state != "scheduled"
            and logins.record_key(s.adapter, s.login, s.profile) == lk
            for s in self.sessions.values()
        ):
            return lg
        return {**lg, "warnings": [*(lg.get("warnings") or []), "moved_while_running"]}

    def _login_ended(self, lk: str) -> int:
        """This host's ended records (closed or exited, a suspended one among them) whose login key is the login's
        (§4.9e *A record's `profile`*, TD-2288): what a Forget leaves reading nothing until the folder is added again.
        A `<tool>:default` counts every record with no `login` or `profile`, of any tool."""
        return sum(
            is_ended(s) and logins.counts_for(lk, s.adapter, getattr(s, "login", None), s.profile)
            for s in list(self.sessions.values())
            if adapters.has_agent(s.adapter)
        )

    def _login_listed(self, lk: str) -> list[str]:
        """The home's lists that name a login, in words. A settings file that is there and cannot be read refuses: what
        it lists is unknown, and a forgotten login would leave a team's list naming nothing. The director's list is
        its record's `login_list` (TD-2329), which the home writes from `org.yml`'s `director.logins`: the record of a
        seat on `prompt` with no `builtin` (`agent_tick._director`) that no resume superseded, live or not."""
        if self.mode != "home":
            return []
        doc = settings_mod.read()
        if doc is None and settings_mod.settings_file().exists():
            raise logins.LoginError(f"{lk} cannot be forgotten: settings.yml cannot be read to see what lists it")
        nodes = containers.container_nodes()
        out = builtinstore.login_holders(doc, lk, self.host, self.host, nodes) if doc is not None else []
        if lk in self._director_logins(self.sessions.values()):
            out.append("the director")
        return out

    def _login_listed_on(self, ref: str, host: str) -> list[str]:
        """`_login_listed` for a login of the node `host`, which the home's routing of a Forget asks (§4.2b *A change is
        sent to the node*, TD-2768). `ref` is as the node will resolve it, a key or a bare name: a bare one is the
        logins of that name in the node's report, and with none there (its tool is not found on the node, so no card
        draws it) any the home's lists hold for that host."""
        doc = settings_mod.read()
        if doc is None and settings_mod.settings_file().exists():
            raise RpcError(f"{ref} cannot be forgotten: settings.yml cannot be read to see what lists it")
        directors = self._director_logins(self.remote.get(host, {}).values())
        keys = {ref}
        if ":" not in ref:
            cards = (self._node_tools.get(host, {}).get("read") or {}).get("tools") or []
            keys = {logins.key(c["adapter"], ref) for c in cards for lg in c["logins"] if lg["name"] == ref}
            listed = {*builtinstore.login_lists(doc or {}, host, self.host), *directors}
            keys = keys or {lk for lk in listed if logins.split(lk)[1] == ref}
        out = [x for lk in sorted(keys) for x in builtinstore.login_holders(doc or {}, lk, host, self.host)]
        return out + (["the director"] if keys & directors else [])

    @staticmethod
    def _director_logins(records: Iterable[Any]) -> set[str]:
        """The logins the director's record among `records` lists (§4.2b *⋯ on a login*): one host's, the home's own or
        its copies of a node's."""
        return {
            lk
            for s in list(records)  # a copy: forget reads it from the write's thread
            if (s.seat or {}).get("trigger") == "prompt" and not s.builtin and not s.superseded_by
            for lk in s.login_list or []
        }

    async def rpc_login_label(
        self,
        login: str = "",
        label: str | None = None,
        version: str | None = None,
        host: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao login label <login> [<label>]`, ✎ on a login: a label only, the name fixed; none clears it."""
        agent_common.person_only(caller, "label a login", SECTION, self._graph())
        return await self._login_write(lambda d: logins.label_login(d, str(login or ""), label, version))

    async def rpc_account_label(
        self,
        key: str = "",
        label: str | None = None,
        version: str | None = None,
        host: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao account label <key> [<label>]`, ✎ on an account: a label only, the key fixed; none clears it."""
        agent_common.person_only(caller, "label an account", SECTION, self._graph())
        return await self._login_write(lambda d: logins.label_account(d, str(key or ""), label, version))

    async def rpc_login_note(
        self,
        login: str = "",
        text: str | None = None,
        version: str | None = None,
        host: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao login note <login> <text>`, **Edit note**: one line under the login; empty clears it. It must hold no
        secret: the file is committed."""
        agent_common.person_only(caller, "edit a login's note", SECTION, self._graph())
        return await self._login_write(lambda d: logins.note_login(d, str(login or ""), text, version))

    async def rpc_login_set(
        self,
        login: str = "",
        key: str = "",
        value: Any = None,
        version: str | None = None,
        host: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao login set <login> <key> <value>`, a login's **Settings** (§4.2b *A login's Settings*): the key one of
        `billing`, `prices`, `extra_args`, `unattended_args`, `permission_wait`, `pin`, checked by §4.2a's rules; an
        empty value clears it."""
        agent_common.person_only(caller, "change a login's settings", SECTION, self._graph())
        if key == "pin" and self._tools_kept is None:  # a write dropped the kept read: the families are read afresh
            await self.rpc_tools()
        kept = {lk: self._login_kept(lk) for lk in await self._login_keys()}  # read in the loop

        def edit(d: dict[str, Any]) -> str:
            lk, e = logins.resolve(d, str(login or ""))
            acct = kept.get(lk)
            families = ((acct or {}).get("models") or {}).get("families") if acct else None
            rules = self._setting_rules(lk, e, families)
            return logins.set_setting(d, lk, str(key or ""), value, version, **rules)

        return await self._login_write(edit)

    async def rpc_login_account(
        self,
        login: str = "",
        account: str = "",
        version: str | None = None,
        host: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao login account <login> <key or new name>`, **name its account** and settling a mismatch (§4.2b
        *Matching across a restart*): an account's key, or a name, a name no account has making a new key; refused
        where the result would leave the matches disagreeing."""
        agent_common.person_only(caller, "name a login's account", SECTION, self._graph())
        try:
            reserve_keys = set(settings_mod.reserves(settings_mod.load()))
        except Exception:  # noqa: BLE001 — an unreadable settings file retires nothing it holds
            reserve_keys = set()
        matches = dict(self._tools_memory.last)
        if self._tools_kept is None and await self._login_pinned(str(login or "")):
            # a pin is checked against the joined account's families: read them afresh; with no read the join
            # stands, the pin cleared as unread
            with contextlib.suppress(RpcError):
                await self.rpc_tools()
        offered = self._kept_families()  # read in the loop
        emptied: dict[str, Any] = {}

        def edit(d: dict[str, Any]) -> str:
            lk, e = logins.resolve(d, str(login or ""))
            left = logins.account_of(lk, e)
            was = logins.label_of(d, left, account=True)  # its label read before the join drops its entry
            words = logins.join(
                d,
                lk,
                str(account or ""),
                version,
                reserve_keys=reserve_keys,
                matches=matches,
                families=offered.get,
            )
            owed = logins.emptied(d, lk, left)  # its last login gone: its reserve goes with it
            if owed is not None:
                owed["told"] = {left: was, owed["dst"]: logins.label_of(d, owed["dst"], account=True)}  # §4.2b
                emptied.update(owed)
            return words

        out = await self._login_write(edit)
        if emptied and self.mode == "home":  # the reserves are the home's `settings.yml` (§4.2b *Not here*)
            moved = self._move_reserve(**emptied)
            if moved:
                out["change"] += "; " + "; ".join(moved)
        return out

    def _move_reserve(
        self, src: str, dst: str, metered: bool | None, told: dict[str, str] | None = None
    ) -> list[str] | None:
        """`settings.move_reserve` on the home's `settings.yml`: one read, edit and save with no wait between, as
        the migration's is, so a `set_settings` is either read by it or lands after it; then pushed to the nodes and
        committed as a `set_settings` write is. None where the file is absent or broken, or `src` holds none.
        `told` is each account's label by key, read where the join was written (§4.2b *Where it lives*): the sentences
        and the commit line tell each account by it, the key beside it; a key with none stays bare."""
        if not settings_mod.settings_file().exists():
            return None
        doc = settings_mod.read()
        if doc is None:
            return None
        before = copy.deepcopy(doc)
        named = {k: v for k, v in (told or {}).items() if v}
        said = settings_mod.move_reserve(
            doc, src, dst, metered, lambda k: f'{k} (shown as "{named[k]}")' if k in named else k
        )
        if said is None:
            return None
        settings_mod.save(doc)
        log.info("a login's join moved its account's reserve: %s", "; ".join(said))
        task = asyncio.create_task(self._after_reserve_move(before, doc, named))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return said

    def _read_joins_moved(self, emptied: list[dict[str, Any]]) -> None:
        """The reserve moves a `tools` read's joins owe (§4.2b *A login changes account*, TD-2692): the read's thread
        wrote each join and handed back the accounts it emptied (`tools.read`'s `emptied`), and the move is made here,
        on the loop, as a verb's join makes it — the home's alone. Each move's words are logged; a failed one is
        logged and the reserve stays where it was."""
        for e in emptied:
            if self.mode != "home":
                continue
            try:
                said = self._move_reserve(**{k: e[k] for k in ("src", "dst", "metered")}, told=e.get("told"))
            except Exception:  # noqa: BLE001 — a read's pass is never failed by the move it owes
                log.exception("a tools read's join could not move %s's reserve to %s", e["src"], e["dst"])
                continue
            if said:
                log.info("%s joined %s on a tools read: %s", e.get("login"), e["dst"], "; ".join(said))
        emptied.clear()

    async def _after_reserve_move(
        self, before: dict[str, Any], doc: dict[str, Any], told: dict[str, str] | None = None
    ) -> None:
        """Push the moved reserve and commit it, the account the join left told by the label `told` read before the
        join dropped its entry from `logins.yml` (§4.2b *Where it lives*)."""
        await self._push_settings()
        await self._commit_defs(agent_settings.settings_message(before, doc, told=told), ("settings.yml",))

    async def _login_pinned(self, ref: str) -> bool:
        """Whether the login `ref` names has a model pin as the file stands (False where it cannot be read)."""
        try:
            data = await asyncio.to_thread(logins.load)
            return bool(data and logins.resolve(data, ref)[1].get("pin"))
        except logins.LoginError:
            return False

    def _kept_families(self) -> dict[str, list[str]]:
        """Each account's model families as the kept read drew them, by key; an account with none read is absent."""
        out: dict[str, list[str]] = {}
        for card in (self._tools_kept or {}).get("tools") or []:
            for a in card.get("accounts") or []:
                fam = (a.get("models") or {}).get("families")
                if a.get("key") and fam is not None:
                    out[str(a["key"])] = list(fam)
        return out

    async def rpc_login_forget(
        self, login: str = "", version: str | None = None, host: str | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """`ao login forget <login>`, **Forget this login**: moved to `forgotten:`, its folder left on disk; refused,
        naming them, while a live session runs on it or, on the home, a team's or built-in set's list, a team's
        schedule or the director's record names it. A node cannot read those lists, so it is not refused for them
        (§4.2b *On a node*)."""
        agent_common.person_only(caller, "forget a login", SECTION, self._graph())

        forgot: list[str] = []

        def edit(d: dict[str, Any]) -> str:  # under the logins lock: what runs on it is read as the write is made
            lk, _ = logins.resolve(d, str(login or ""))
            words = logins.forget(d, lk, version, in_use=[*self._login_users(lk), *self._login_listed(lk)])
            forgot.append(lk)
            return words

        out = await self._login_write(edit)
        # the ended sessions that now read nothing, counted on this host, which `ao login forget` prints (TD-2288)
        return {**out, "ended_records": self._login_ended(forgot[-1])} if forgot else out

    async def rpc_login_add(
        self,
        tool: str = "",
        path: str | None = None,
        name: str | None = None,
        account: str | None = None,
        billing: str | None = None,
        prices: dict[str, Any] | None = None,
        shell: bool = True,
        host: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao login add <tool> [--path <folder>] [--name <name>] [--account <name>]`, **+ Add login**, **Use an
        existing folder** and **Add** on a found row (§4.2b *Controls and verbs*, *How a login is found and made*). A
        `path` that is the tool's home (`is_home`) is used; one that does not exist or is empty is made a home
        (`make_home`); any other is refused. With no `path` the folder is the adapter's `new_home(name)`, made. A
        forgotten login's folder takes back its name and account. A login whose folder was made has its tools shell
        opened for **Sign in**: its `shell` in the reply. With `shell` false, as the home sends it to a node, none is
        opened, and `sign_in` in the reply is the verb that opens it there (§4.2b *A node's logins*, TD-2768).
        `billing` and `prices` are set in the same write, so the shell's sign-in is the one that billing takes; a
        refused one adds nothing (TD-3822). The reply's `account` is the key the login's reserve goes under."""
        agent_common.person_only(caller, "add a login", SECTION, self._graph())
        tool = str(tool or "").strip()
        try:
            ad = adapters.get(tool)
        except KeyError:
            raise RpcError(f"no tool {tool!r} has an adapter here") from None
        if not adapters.has_agent(tool):
            raise RpcError(f"{tool} runs no agent: it has no logins")
        has = adapters.implements(ad)
        name = str(name).strip() if name else None
        if path:
            folder = Path(str(path)).expanduser()
            if not folder.is_absolute():
                raise RpcError(f"{path} is not a full path: give it from / or ~")
        elif not name:
            raise RpcError("name the new login (--name), or give the folder it is (--path)")
        elif "new_home" not in has:
            raise RpcError(f"the {tool} adapter suggests no folder for a new login: give one (--path)")
        else:
            folder = Path(ad.new_home(name)).expanduser()
        home = "is_home" in has and await asyncio.to_thread(ad.is_home, folder)
        if not home:
            try:
                empty = await asyncio.to_thread(
                    lambda: not folder.exists() or (folder.is_dir() and not any(folder.iterdir()))
                )
            except OSError as e:
                raise RpcError(
                    f"{folder} cannot be read ({e.strerror or type(e).__name__}): give another --path"
                ) from None
            if not empty:
                raise RpcError(f"{folder} is neither a {tool} home nor an empty folder: give another --path")
        suggested = None
        if home and not name and "identity" in has:
            try:
                ident = await asyncio.to_thread(ad.identity, folder, self._tools_salt)
            except Exception:  # noqa: BLE001 — no display read: the person types the name
                ident = None
            display = adapters.plain_name((ident or {}).get("display"))
            folded = logins.name_of(display) if display else ""
            suggested = logins.name_of(f"{tool}-{folded}") if folded else None
        try:
            reserve_keys = set(settings_mod.reserves(settings_mod.load()))
        except Exception:  # noqa: BLE001 — an unreadable settings file retires nothing it holds
            reserve_keys = set()
        tools = adapters.names()
        made: list[str] = []
        keyed: list[str] = []

        def edit(d: dict[str, Any]) -> str:
            lk, words = logins.add(
                d,
                tool,
                folder,
                name,
                account,
                tools=tools,
                reserve_keys=reserve_keys,
                same=adapters.same_home,
                suggested=suggested,
            )
            for k, v in (("billing", billing), ("prices", prices)):
                if v:
                    logins.set_setting(d, lk, k, v, None, **self._setting_rules(lk, d["logins"][lk]))
            keyed.append(logins.account_of(lk, d["logins"][lk]))
            if not home:  # the last step before the entry stands: a refusal above makes no folder
                try:
                    if "make_home" in has:
                        ad.make_home(folder)
                    else:
                        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                except OSError as e:
                    raise logins.LoginError(f"{folder} could not be made a home: {e.strerror or e}") from None
            made.append(lk)
            return words

        got = await self._login_write(edit)
        lk = made[0]
        got["login"], got["account"] = lk, keyed[-1]
        if not home and not shell:
            got["sign_in"] = f"ao login shell {logins.split(lk)[1]}"
        elif not home:
            try:
                got["shell"] = await self._login_shell(tool, logins.split(lk)[1], folder, billing or None)
            except RpcError as e:  # the login stands; Sign in opens its shell again
                got["shell_error"] = str(e)
        return got

    async def rpc_login_shell(self, login: str = "", caller: Any = None) -> dict[str, Any]:
        """`ao login shell <login>`, **Sign in**, **Sign in again** and **Open a shell here** (§4.2b *The tools
        shell*): the login's tools shell, its sign-in command typed with no Enter — a login already signed in has the
        one its billing is not told, the tool itself for Claude Code — and a second press reopens it."""
        agent_common.person_only(caller, "open a login's tools shell", SECTION, self._graph())
        try:
            data = await asyncio.to_thread(logins.load)
            if data is None:
                raise logins.LoginError("this host has no logins until the switch-over (design §4.2b)")
            lk, e = logins.resolve(data, str(login or ""))
        except logins.LoginError as err:
            raise RpcError(str(err)) from None
        tool, name = logins.split(lk)
        billing = None if await self._login_signed_in(lk) else e.get("billing")
        return await self._login_shell(tool, name, Path(str(e.get("folder") or "")).expanduser(), billing)
