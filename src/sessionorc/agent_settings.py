"""Settings and usage (TD-317 slice 2, TD-108's design): the usage a session reports and the home merges
(`rpc_usage_report`, `rpc_usage`), the gate's reading (`rpc_gate`), the one settings file read and written
by the Settings page (`rpc_settings`, `rpc_set_settings`, design §4.5 screen 9, §4.4 *Settings*) and the
home's definition files committed (`rpc_commit_defs`). A mixin `HostAgent` inherits; moved from
`agent_wake.py` as written, and the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import shutil
import time
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sessionorc import (
    adapters,
    agent_common,
    agent_spend,
    builtinstore,
    defs,
    director_work,
    gitinfo,
    hosts,
    link,
    logins,
    mail,
    naming,
    prefs_groom,
    teamstore,
    tools,
)
from sessionorc import cadence as cadence_mod
from sessionorc import logins as logins_mod
from sessionorc import reading as reading_mod
from sessionorc import seams as seams_mod
from sessionorc import settings as settings_mod
from sessionorc import settle as settle_mod
from sessionorc import spend as spend_mod
from sessionorc import suites as suites_mod
from sessionorc import usage as usage_mod
from sessionorc import work as work_mod
from sessionorc.agent_common import (
    FILES_MAX,
    RpcError,
    _parse,
    _usage_key,
    log,
)
from sessionorc.agent_stage import TEAM, home_call, switching
from sessionorc.instants import instant
from sessionorc.models import PERSON, Session, is_ended, is_live, now_iso

BUILTINS_SECTION = "§4.9d *The built-in seats and their page*"
SWITCH_SECTION = "§4.9d *The flow pick and a switch*"
# what a Brief me with no director seat record yet may be launched on: org.yml's director, read by the caller (§4.9b)
BRIEF_LAUNCH_KEYS = ("adapter", "profile", "login_list", "seat_model")
NODE_FLOWS_WAIT = 20.0  # how long the pick waits for a node to say which repo flows its checkout holds


def key_labels(home: Path | None = None, accounts: bool = True) -> dict[str, str]:
    """This host's `logins.yml` labels by key (§4.2b *Where it lives*): with `accounts` each account's, an account with
    none of its own that is still a login's own account taking that login's, one a login has left never
    (`logins.label_of`, as `usage_gate` is keyed by account); without, each login's alone. A `logins.yml` that is
    absent or does not read gives none; nothing that tells a key by its label is refused for it."""
    out: dict[str, str] = {}
    with contextlib.suppress(logins.LoginError, OSError):
        data = logins.load(home) or {}
        keys = {*(data.get("logins") or {}), *((data.get("accounts") or {}) if accounts else ())}
        for k in keys:
            if label := logins.label_of(data, str(k), account=accounts):
                out[str(k)] = label
    return out


def _doc_labels(before: object, after: object, section: str) -> dict[str, str]:
    """Each `<section>.<name>.label` of the two sides of a write, the written side's over the side it left."""
    out: dict[str, str] = {}
    for doc in (before, after):
        held = doc.get(section) if isinstance(doc, dict) else None
        for name, e in (held if isinstance(held, dict) else {}).items():
            if isinstance(e, dict) and isinstance(e.get("label"), str) and e["label"]:
                out[str(name)] = e["label"]
    return out


def settings_labels(
    before: object, after: object, home: Path | None = None, told: dict[str, str | None] | None = None
) -> dict[str, dict[str, str]]:
    """The labels a settings commit line tells keys by (§4.2b *Where it lives*: *composed by `agent_settings` with
    labels*), by position: under `usage_gate` each account's key (`key_labels`, over it `told`, the labels a join read
    before it dropped an account's entry), under `teams` each team's and under `builtins` each built-in set's, from the
    document. A key elsewhere is never told by a label, so a repo or a stage named as a team is left bare."""
    accounts = key_labels(home)
    accounts.update({k: v for k, v in (told or {}).items() if v})
    return {
        "usage_gate": accounts,
        "teams": _doc_labels(before, after, "teams"),
        "builtins": _doc_labels(before, after, "builtins"),
    }


def settings_values(before: object, after: object, home: Path | None = None) -> dict[tuple[str, ...], dict[str, str]]:
    """The labels a settings commit line tells values by, by position (§4.2b *Where it lives*): each login a team's or
    a built-in set's `logins` lists, and a switched team's `schedule.login`, by its `logins.yml` label; the set a
    repo's `builtins` names, by the set's label in the document. A value elsewhere stays bare."""
    held = key_labels(home, accounts=False)
    sets = _doc_labels(before, after, "builtins")
    return {
        ("teams", "*", "logins"): held,
        ("teams", "*", "schedule", "login"): held,
        ("builtins", "*", "logins"): held,
        ("repos", "*", "builtins"): sets,
    }


def settings_message(
    before: object, after: object, home: Path | None = None, told: dict[str, str | None] | None = None
) -> str:
    """A settings write's commit line, `defs.settings_message` with the keys and values told by their labels."""
    return defs.settings_message(
        before,
        after,
        labels=settings_labels(before, after, home, told),
        values=settings_values(before, after, home),
    )


def team_labels(teams: dict[str, Any], doc: dict[str, Any], keys: dict[str, str]) -> dict[str, Any]:
    """The `settings` read's and `set_settings`' `teams` with each team's `label` where `settings.yml` holds one, and a
    switched team's schedule's login's `login_label` from `keys` (`key_labels(accounts=False)`), so `ao` tells each by
    its label (§4.2b, §4.7)."""
    held = _doc_labels(doc, None, "teams")
    for name, t in teams.items():
        if held.get(name):
            t["label"] = held[name]
        lk = (t.get("schedule") or {}).get("login") if isinstance(t.get("schedule"), dict) else None
        if lk and keys.get(lk):
            t["login_label"] = keys[lk]
    return teams


class SettingsMixin:
    # -- suites at once (§6 *Suites at once*, TD-2591) ---------------------------------------------------------------

    def _suites_wanted(self, doc: dict[str, Any] | None = None) -> tuple[int, int | None]:
        """The number every suite's holder on this host reads, and the setting it came from (None: the host's own,
        read at the agent's start). The home's setting is for its own host; a node runs its own default."""
        mine = None
        if self.mode == "home":
            mine = settings_mod.suites_set(settings_mod.load() if doc is None else doc, self.host)
        return (mine or self._suites_default["n"]), mine

    def _suites_keep(self, doc: dict[str, Any] | None = None) -> None:
        """Write the number to the slots' `limit` file where it moved since the last write or the file is gone, as
        nothing else writes it: at the agent's first tick, on a Save, a hand edit read on a tick, and a tick that
        finds the file gone. A directory that cannot be written is one log line per number, and the holders read
        their own default. One writer at a time: a tick that read the old setting never writes over a Save's. A scratch
        home writes nothing unless `CADENCE_SUITE_DIR` names a directory (`suites.writes_limit`): the machine's real
        slots are the live home's."""
        if not suites_mod.writes_limit():
            return
        with self._suites_lock:
            self._suites_write(self._suites_wanted(doc)[0])  # read inside the lock, so the newest setting wins

    def _suites_write(self, n: int) -> None:
        if n == self._suites_written and suites_mod.read_limit() == n:
            return
        try:
            path = suites_mod.write_limit(n)
        except OSError as e:
            if self._suites_failed != n:
                self._suites_failed = n
                log.warning("suites at once: cannot write %s to %s: %s", n, suites_mod.slot_dir(), e)
            return
        if self._suites_written != n:
            log.info("suites at once: %s, written to %s", n, path)
        self._suites_written, self._suites_failed = n, None

    def _suites_reading(self) -> dict[str, Any]:
        """The Settings page's and `ao doctor`'s reading: `{host, home, n, set, default, dir, written, writes, holders,
        waiters}`, `writes` False on a scratch home that keeps no `limit` (`suites.writes_limit`)."""
        n, mine = self._suites_wanted()
        return {
            "host": self.host,
            "home": self.mode == "home",
            "n": n,
            "set": mine,
            "default": self._suites_default,
            "dir": str(suites_mod.slot_dir()),
            "written": suites_mod.read_limit(),
            "writes": suites_mod.writes_limit(),
            "holders": suites_mod.holders(),
            "waiters": suites_mod.waiters(),
        }

    async def rpc_usage_report(self, windows: Any = None, fresh: bool = False, caller: Any = None) -> dict[str, Any]:
        """What a session of the tool was told about its account's limits (§4.4 *Usage, reported
        first and asked for last*, TD-233 slice 2), from its adapter's hook command: `windows`
        `[{label, pct, resets}]` as the adapter's `usage_report` read them, `fresh` whether the
        session had a response since its last report. The caller is the session, as the envelope
        names it. Merged into its account's reading by how fresh its word is (`sessionorc.usage`),
        never by who spoke last; a report that is not fresh moves no age. Answers `{taken}`: false
        for a caller that is no live tool session here, a metered profile, or no windows — a
        report is never refused in words, since the status line that sends it prints nothing."""
        s = self.sessions.get(str(caller or ""))
        cleaned = usage_mod.clean_windows(windows)
        if s is None or (key := await self._usage_merge_report(s, cleaned, bool(fresh))) is None:
            return {"taken": False}
        self._forward_usage_report(s, key, cleaned, bool(fresh))
        return {"taken": True}

    async def _usage_merge_report(
        self, s: Session, cleaned: list[dict[str, Any]], fresh: bool, key: str | None = None
    ) -> str | None:
        """One session's report merged into its account's reading, this host's session or a node's
        (§4.4 *A node's sessions report to their node*, TD-233 slice 2), under `key`, the account
        a node keyed its session's profile by, or the one this host keys it by. The account key it
        merged under, or None for a session that is no live tool session, a metered profile, or
        no windows."""
        if not adapters.has_agent(s.adapter) or is_ended(s) or not cleaned:
            return None
        ad = adapters.find(s.adapter)
        # `_metered` is read from this host's profile files, and a node's profile of the same name
        # may be another login there: a node withholds its own metered profiles (the techlead's
        # read of #783)
        if not getattr(ad, "usage_for", None) or (self.sessions.get(s.id) is s and s.profile in self._metered):
            return None
        key = key or _usage_key(ad, s.adapter, s.profile)[0]
        # an account first met since a restart takes the reading its profile held, if it is of this
        # account — a node's included, so its history does not start again (the techlead's read of #783)
        self._usage_seed(key, [s.profile], strict=self.sessions.get(s.id) is not s)
        was = self._usage_acct.get(key)
        merged = usage_mod.merge(was, cleaned, at=now_iso(), source="reported", fresh=fresh, by=s.name)
        if merged != was:
            self._usage_acct[key] = merged
            await self._usage_spread(key)
            # the reading itself went out with the spread: a record is pushed only where the cap rule moved one, and
            # a fresh report moves the reading every time (TD-2507: two thirds of the home's CPU)
            if self._usage_limits(self._usage_live(), self._metered):
                await self._push_changes()
            await self._push_usage_readings()
        return key

    async def rpc_usage(self) -> dict[str, dict[str, Any]]:
        """Last known usage per profile (TD-001): what the top bar shows."""
        return dict(self._usage)

    async def rpc_gate(self) -> dict[str, Any]:
        """The usage gate as it stands (design §4.7 `ao gate`, §6 *The readers*, TD-100, TD-1610): `{accounts:
        {<key>: {profiles, billing, reserves | amounts, windows, labels}}, file, max_age}`, an account for each
        key under this host's `settings.yml` `usage_gate:` and each the profiles here or a node name
        (`_gate_accounts`); `max_age` is `usage.max_age` as kept (TD-233 slice 4). A read: never gated."""
        now = datetime.now(UTC)
        whole = settings_mod.load()
        raw = whole.get("usage_gate") if isinstance(whole.get("usage_gate"), dict) else {}
        watched = {
            s.profile
            for s in self.sessions.values()
            if s.unattended and s.state not in ("exited", "closed", "scheduled")
        }
        max_age = settings_mod.usage(whole).get("max_age", settings_mod.MAX_AGE_DEFAULT)
        with reading_mod.one_reading():  # every adapter's profile reads and the labels share one parse (TD-3125)
            accounts = self._gate_accounts(whole, raw, watched, now)
            keys = key_labels()
        for key, entry in accounts.items():  # an account told by its label where one is set (§4.2b, TD-2465)
            if keys.get(key):
                entry["label"] = keys[key]
        return {
            "accounts": accounts,
            "file": str(settings_mod.settings_file()),
            "max_age": max_age,
        }

    async def _tools_gauges(self, read: dict[str, Any]) -> dict[str, Any]:
        """This host's `tools` read as it is answered (design §4.2b *The read*): `_tools_fill` with this host's lists,
        each login's `ended_records`, its own count of the records a Forget would leave reading nothing (TD-2288), and
        `moved_while_running` where a session of this host runs on the login under another account (TD-2726).
        A read of a host not switched has none of them to fill."""
        if not read.get("switched"):
            return self._fill_unattended(read)
        filled = await self._tools_fill(read, self._login_lists_on(self.host))
        for card in filled["tools"]:
            card["logins"] = [self._login_moved(str(card.get("adapter")), lg) for lg in card["logins"]]
            for lg in card["logins"]:
                lg["ended_records"] = self._login_ended(f"{card.get('adapter')}:{lg.get('name')}")
        return filled

    async def _tools_fill(self, read: dict[str, Any], lists: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
        """What the host agent fills in a switched host's `tools` read, its own or a node's report (design §4.2b *The
        gauge*, *The read*, *The home's read of a node*; TD-1975, TD-2767), on a copy, so the kept read is never
        written: each account's `gauges`, from the `gate` reply's entry for its key and the account's last reading, by
        `usage.gauges` — the one builder. A login *signed in* whose account's reading is at a cap (`cap_window`, the
        poll's own test, on each window) is `limited`, its `till` the latest capped window's reset (None: one is
        unknown), as §4.2b *A login's state* draws it; a metered login never is (§4.2a). Each login's `lists` are
        `lists`' row for it, none where `lists` is None."""
        gate, now = await self.rpc_gate(), datetime.now(UTC)
        max_age = settings_mod.max_age(settings_mod.load())
        cards = []
        for card in read.get("tools") or []:
            accounts, caps = [], {}
            for acct in card.get("accounts") or []:
                key = str(acct.get("key") or "")
                entry = gate["accounts"].get(key)
                names = (entry or {}).get("profiles") or []
                reading = self._usage_acct.get(key) or next((self._usage[p] for p in names if p in self._usage), None)
                g = usage_mod.gauges(entry, reading, max_age, now, acct.get("billing"), spend_mod.LABELS)
                accounts.append({**acct, "gauges": g})
                capped = [agent_common.cap_window({"windows": [w]}) for w in (reading or {}).get("windows") or ()]
                resets = [c[1] for c in capped if c]
                if g["billing"] != "metered" and resets:  # the latest reset: limited till every cap has lifted
                    caps[key] = None if None in resets else max(r for r in resets if r is not None)
            rows = []
            for lg in card.get("logins") or []:
                lg = {**lg, "till": lg.get("till")}
                key = str(lg.get("account") or "")
                metered = (lg.get("settings") or {}).get("billing") == "metered"
                if lg.get("state") == "signed_in" and key in caps and not metered:
                    till = caps[key]
                    lg |= {"state": "limited", "till": till.isoformat().replace("+00:00", "Z") if till else None}
                if lists is not None:
                    lg["lists"] = lists.get(f"{card.get('adapter')}:{lg.get('name')}") or {"teams": [], "sets": []}
                rows.append(lg)
            cards.append({**card, "accounts": accounts, "logins": rows})
        return self._fill_unattended({**read, "tools": cards})

    def _lacks_by_tool(self) -> dict[str, dict[str, list[str]]]:
        """For each tool with an agent adapter here or on a node the home holds a report of, the hosts whose adapter
        lacks each of `usage` and `limited` (§4.2b *The read*, §4.3): this host's own adapters, the tool installed or
        not, joined at the home with every node's report. A report with no `unattended` adds nothing. On a node, its
        own adapters alone."""
        out: dict[str, dict[str, list[str]]] = {}

        def put(tool: str, host: str, lacks: list[str]) -> None:
            entry = out.setdefault(tool, {k: [] for k in adapters.UNATTENDED_NEEDS})
            for k in lacks:
                if host not in entry[k]:
                    entry[k].append(host)

        for name in adapters.names():
            if adapters.has_agent(name):
                put(name, self.host, adapters.tool_lacks(name))
        if self.mode == "home":
            for node in sorted(self._node_tools):
                for tool, lacks in self._node_report_lacks(node).items():
                    put(tool, node, lacks)
        return out

    def _node_report_lacks(self, node: str) -> dict[str, list[str]]:
        """What the node's last `tools` report says each tool lacks on it; a card with no `unattended` says nothing."""
        read = (self._node_tools.get(node) or {}).get("read") or {}
        out: dict[str, list[str]] = {}
        for card in [*(read.get("tools") or []), *(read.get("not_ready") or [])]:
            said = card.get("unattended")
            lacks = said.get("lacks") if isinstance(said, dict) else None
            if isinstance(lacks, dict):
                out[str(card.get("adapter"))] = [k for k in adapters.UNATTENDED_NEEDS if lacks.get(k)]
        return out

    def _node_lacks(self, node: str, tool: str) -> list[str] | None:
        """What the node's report says `tool` lacks on it, None where its report does not say."""
        return self._node_report_lacks(node).get(tool)

    def _fill_unattended(self, read: dict[str, Any]) -> dict[str, Any]:
        """Each card of a `tools` read with `unattended: {lacks, ok}`, filled at each read and never kept (§4.2b); null
        for a tool that has an adapter on none of the hosts read."""
        by_tool, ok = self._lacks_by_tool(), settings_mod.unattended_ok(settings_mod.load())
        out = dict(read)
        for part in ("tools", "not_ready"):
            if part in out:
                out[part] = [
                    {
                        **c,
                        "unattended": (
                            {"lacks": by_tool[str(c.get("adapter"))], "ok": ok.get(str(c.get("adapter"))) or {}}
                            if str(c.get("adapter")) in by_tool
                            else None
                        ),
                    }
                    for c in out[part] or []
                ]
        return out

    def _unattended_change(self, doc: dict[str, Any], change: Any) -> bool:
        """`set_settings`' `unattended_ok: {tool, lacks}` into `doc` (§4.3, §5): refused where the lacks sent are not
        the tool's now or no host has an adapter for the tool; an empty `lacks` withdraws; one already allowed keeps
        its day. True where a withdrawal took an OK away."""
        tool = change.get("tool") if isinstance(change, dict) else None
        lacks = change.get("lacks") if isinstance(change, dict) else None
        if not isinstance(tool, str) or not tool or not isinstance(lacks, list) or set(change) != {"tool", "lacks"}:
            raise RpcError("set_settings: unattended_ok is {tool, lacks} (design §5 settings.yml)")
        held = settings_mod.unattended_ok(doc)
        withdrawn = False
        if not lacks:
            withdrawn = held.pop(tool, None) is not None
        else:
            now = self._lacks_by_tool().get(tool)
            if now is None:
                raise RpcError(f"no host here has an adapter for {tool!r}, so there is nothing to allow (design §4.3)")
            missing = [k for k in adapters.UNATTENDED_NEEDS if now[k]]
            if not missing:
                raise RpcError(f"{adapters.tool_label(tool)} lacks nothing for unattended work: nothing to allow")
            if sorted(map(str, lacks)) != sorted(missing):
                raise RpcError(
                    f"{adapters.tool_label(tool)} changed since this page read it — reload: it now lacks "
                    f"{' and '.join(missing)} (design §4.3)"
                )
            today = date.today().isoformat()
            held[tool] = {k: (held.get(tool) or {}).get(k) or today for k in missing}
        if held:
            doc["unattended_ok"] = held
        else:
            doc.pop("unattended_ok", None)
        return withdrawn

    def _gate_accounts(  # noqa: C901 — TD-3719
        self, whole: dict[str, Any], raw: dict[str, Any], watched: set[str], now: datetime
    ) -> dict[str, Any]:
        """The `gate` reply's `accounts` (§6 *The readers*, TD-1610): `{<key>: {profiles, billing, reserves |
        amounts, windows, labels, nodes}}` (`nodes` where a node has reported under it) — an account for each key
        under `usage_gate:`, each the adapters' profiles
        name and each a node has reported under, by a session's call or in the report of its logins (§4.2b *A
        node's logins*), whose billing it takes where no profile names it. One with no reading carries
        `windows: []`, so its card can take a first reserve; an orphan key no profile names carries `profiles: []`,
        so it is seen. An account whose profiles disagree on billing (§4.2a) is `billing: "mixed"`, each profile's in
        `billings`, with both its percents and its amounts, as is an orphan key holding both. A profile with
        unattended sessions live makes the account's rows the gate's (`_gate_windows`), projected past `max_age` as
        the gate reads them."""
        doc, amounts = settings_mod.reserves(whole), settings_mod.amounts(whole)
        keys = {str(k) for k in raw if settings_mod.account_key(k)}
        # each profile's account resolved once for the reading: `_account_on` asks it of every profile for every key
        # (TD-2507)
        known = {p: self._account_key(p) for p in self._gate_profiles()}
        keys |= {k for k in known.values() if k is not None}
        keys |= set(self._usage_remote_keys.values())
        keys |= {k for accts in self._spend_named.values() for k in accts}
        told = self._node_accounts()
        keys |= {k for k in told if settings_mod.account_key(k)}
        records = [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]
        on_each = self._gate_on()
        # the unnamed default profile a record runs under (§6 *The profiles on an account*): `_account_on`
        # counts it as the listed name it stands for, but a reading and a chip are keyed `""`, so the
        # reply lists it on the account it resolves to, where its reading and its chip's line are found
        bare = (
            self._account_key("") if any(r.profile == "" and adapters.has_agent(r.adapter) for r in records) else None
        )
        out: dict[str, Any] = {}
        for key in sorted(keys):
            on = self._account_on(key, known)
            if key == bare and "" not in on:
                on[""] = "metered" if self._is_metered("") else "subscription"  # as `_account_on` bills a record's
            names, bills = sorted(on), set(on.values())
            if not bills and key in told:
                bills = {told[key]["billing"]}
            if not bills and amounts.get(key) and not doc.get(key):
                bills = {"metered"}  # an orphan key holding only amounts reads as what it holds
            billing = "metered" if bills == {"metered"} else "subscription" if len(bills) <= 1 else "mixed"
            entry: dict[str, Any] = {"profiles": names, "billing": billing}
            if billing == "mixed":
                entry["billings"] = dict(sorted(on.items()))
            if billing != "subscription":
                written = raw.get(key) if isinstance(raw.get(key), dict) else {}
                mine = {label: written[label] for label in amounts.get(key) or {} if label in written}
                first = next((p for p in names if p in self._usage), names[0] if names else None)
                entry |= {"amounts": mine, "windows": self._amount_rows(first, mine), "labels": list(spend_mod.LABELS)}
            if billing != "metered":
                by_label = doc.get(key) or {}
                reading = self._usage_acct.get(key) or next((self._usage[p] for p in names if p in self._usage), {})
                windows = reading.get("windows")
                if live := [p for p in names if p in watched]:
                    windows = self._gate_windows(live[0], now, whole)
                rows = settings_mod.lines(by_label, windows, now)
                entry |= {
                    "reserves": by_label,
                    "labels": [
                        *(entry.get("labels") or []),  # a mixed account's spend labels first
                        *(
                            label
                            for w in windows or []
                            if isinstance(w, dict) and (label := str(w.get("label"))) not in (entry.get("labels") or [])
                        ),
                    ],
                    **({"fetched": reading["fetched"]} if reading.get("fetched") else {}),
                    **({"source": reading.get("source") or "asked"} if reading.get("fetched") else {}),
                }
                entry["windows"] = rows if billing == "subscription" else [*entry["windows"], *rows]
            if not bills and billing == "subscription" and amounts.get(key):
                # an orphan key holding both a percent and an amount carries both, so the Tools page's *Kept
                # reserves* draws and clears every label it holds (§4.2b *Kept reserves*)
                written = raw.get(key) if isinstance(raw.get(key), dict) else {}
                entry["amounts"] = {label: written[label] for label in amounts[key] if label in written}
            # the nodes an account was met on (§4.2b *A node's logins*): on a host not switched the Settings card says
            # which will draw it. The spend ledger is on disk, so a home just started still names a metered account's
            on_nodes = {h for (h, _), k in self._usage_remote_keys.items() if k == key}
            on_nodes |= {h for h, accts in self._spend_named.items() if key in accts}
            on_nodes |= {str(h) for h in (self._spend.get(key) or {}).get("hosts") or ()}
            on_nodes |= set(told[key]["nodes"]) if key in told else set()
            on_nodes.discard(self.host)
            if on_nodes:
                entry["nodes"] = sorted(on_nodes)
            if on_each is not None:
                entry["on"] = on_each(key)
            out[key] = entry
        return out

    def _gate_on(self) -> Callable[[str], dict[str, Any]] | None:  # noqa: C901 — TD-3719
        """What is on each account, as the `gate` entry's `on` says it on a switched host (§6 *The readers*, §4.2b
        *Kept reserves*, TD-3214): for a key, `{logins, nodes, unsaid}` — the home's `logins.yml` logins whose account
        is the key (its own `held`, never the entry's `profiles`, whose names are unique only per host); each node of
        `hosts.yml` still on it, `{node, logins}`, by its held report's `held`, or, with no report held, by a use of the
        key kept for the run (`_usage_used`, `_spend_named`, the spend ledger's `hosts`) with `logins` empty; and the
        nodes that can say and have not — not reported (`tools.unreported`'s *has not reported its logins*), or a held
        report with no `held`. None before the switch, where the entry carries no `on`. A node gone from `hosts.yml` is
        in none, whatever the ledger keeps of it. A `logins.yml` that does not parse leaves `on` out too: the reply
        still answers, and a row with no `on` withholds **Clear**."""
        try:
            data = logins.load()
        except logins.LoginError:
            return None
        if data is None:
            return None
        mine = {str(lk): logins.account_of(str(lk), e) for lk, e in (data.get("logins") or {}).items()}
        names = sorted((n for n in hosts.nodes() if n != self.host), key=str.casefold)
        said: dict[str, dict[str, str]] = {}  # a node whose held report says what its logins are on
        silent: set[str] = set()  # a node whose report the home does not hold
        unsaid: list[str] = []
        for n in names:
            kept = self._node_tools.get(n) or {}
            if "read" in kept and not kept.get("too_large"):
                held = kept["read"].get("held")
                if isinstance(held, dict):
                    said[n] = held
                else:
                    unsaid.append(n)  # its host agent predates `held`
                continue
            silent.add(n)
            if not kept.get("too_large") and (self.links.get(n) or {}).get("switched") is not False:
                unsaid.append(n)  # it can report and has not: a home just started, a node re-linking

        def on(key: str) -> dict[str, Any]:
            used = {h for h, k in self._usage_used if k == key}
            used |= {h for h, accts in self._spend_named.items() if key in accts}
            used |= {str(h) for h in (self._spend.get(key) or {}).get("hosts") or ()}
            nodes: list[dict[str, Any]] = []
            for n in names:
                if n in said:
                    if held := sorted(lk for lk, k in said[n].items() if k == key):
                        nodes.append({"node": n, "logins": held})
                elif n in silent and n in used:
                    nodes.append({"node": n, "logins": []})
            return {"logins": sorted(lk for lk, k in mine.items() if k == key), "nodes": nodes, "unsaid": list(unsaid)}

        return on

    def _gate_profiles(self) -> dict[str, bool]:
        """The profiles the `gate` reply lists, each to whether its adapter's `profiles()` bills it
        `metered`: every profile an adapter here lists (§4.3) and every one a record runs under."""
        out: dict[str, bool] = {}
        for name in adapters.names():
            if not adapters.has_agent(name):
                continue
            try:
                listed = getattr(adapters.get(name), "profiles", None)
                for p in (listed() if listed else None) or ():
                    if isinstance(p, dict) and isinstance(p.get("name"), str):
                        out[p["name"]] = out.get(p["name"], False) or p.get("billing") == "metered"
            except Exception as e:  # noqa: BLE001 — an adapter's list never stops the read
                log.warning("profiles() on %s failed: %s", name, e)
        records = [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]
        for r in records:
            if adapters.has_agent(r.adapter):
                out.setdefault(r.profile, False)
        return out

    async def rpc_settings(self, caller: Any = None, profiles: Any = None) -> dict[str, Any]:
        """`ao settings` and the Settings page's read (design §5, §4.7, TD-146): the home's
        `settings.yml`, each key as its reader keeps it, with what it makes today — each account's
        lines against its last reading (`usage_accounts`, as `gate` answers its `accounts`), each
        team's stop time with whether it has passed and its reserve priority. `migrate` names a
        `ui.yml` still on disk, which is no longer read. **A person's own**, refused to a session as
        `set_settings` is: `person:` is theirs, and what a session needs of the gate `gate` answers.
        `profiles`, the profile names the
        Settings page read from `profiles.yml` (this agent reads no profile list), adds `labels`: each
        name to the window labels of the reading the gate judges it by, in the reading's order — the
        ones a schedule's window is checked against (§4.5a *Settings page: Teams*, TD-1346); a value
        that is not a list of strings is taken as absent."""
        agent_common.person_only(caller, "read the settings", "§5 settings.yml", self._graph())
        doc, now = settings_mod.load(), datetime.now(UTC)
        reply = await self.rpc_gate()
        with reading_mod.one_reading():  # a schedule's start reads its profile's reading, as the labels below do
            teams = {
                name: {
                    **t,
                    **({"passed": _parse(t["until"]) <= now} if "until" in t else {}),
                    **({"starts": self._schedule_starts(name, t["schedule"], now)} if "schedule" in t else {}),
                }
                for name, t in settings_mod.teams(doc).items()
            }
        team_labels(teams, doc, key_labels(accounts=False))
        out = {
            "file": str(settings_mod.settings_file()),
            "usage_accounts": reply["accounts"],  # `ao settings` prints by account (TD-1610)
            "teams": teams,
            # every team's label `settings.yml` holds, one with no other setting too: `ao schedule` lists by it (§4.2b)
            "team_labels": _doc_labels(doc, None, "teams"),
            # the team page's tabs (§4.9d *The page*): a switched team is in this file and in no `org.yml`
            "switched_teams": {
                str(n): str(t["repo"])
                for n, t in (doc.get("teams") if isinstance(doc.get("teams"), dict) else {}).items()
                if teamstore.switched(doc, str(n))
            },
            # each switched team's host as its setting holds it, "" where it names none (§4.9d, TD-2584): a press on
            # the pages refuses to cross the link to a team on another host
            "switched_hosts": {
                str(n): str(t.get("host") or "")
                for n, t in (doc.get("teams") if isinstance(doc.get("teams"), dict) else {}).items()
                if teamstore.switched(doc, str(n))
            },
            # each switched team's logins in order: what New session opens on under a Team pick (§4.9e, TD-3418)
            "switched_logins": {
                str(n): teamstore.login_list(doc, str(n))
                for n in (doc.get("teams") if isinstance(doc.get("teams"), dict) else {})
                if teamstore.switched(doc, str(n))
            },
            "cut_over": teamstore.cut_over(doc),  # what **+ New team** and Delete are gated on (§4.9d)
            "repos": settings_mod.repos(doc),
            "usage": {"max_age": settings_mod.usage(doc).get("max_age", settings_mod.MAX_AGE_DEFAULT)},
            # the install's `settle:` as written, `{}` for the built-in alone (§4.4, TD-710)
            "settle": doc["settle"] if isinstance(doc.get("settle"), dict) else {},
            # the weights the seat pass reads: the design's default under what the person set (TD-830)
            "spend": {"weights": settings_mod.weights(doc)},
            "person": settings_mod.person(doc),
            "notify": settings_mod.notify(doc),
            "sweep": settings_mod.sweep(doc),
            "director": settings_mod.director(doc),
            "reach": settings_mod.reach(doc),
            "unattended_keep": settings_mod.unattended_keep(doc),  # minutes (§5, TD-3025)
            # each tool's lacks by host and the person's dates for them (§4.3, TD-3522), as the `tools` cards say
            "unattended": {
                t: {"lacks": lacks, "ok": settings_mod.unattended_ok(doc).get(t) or {}}
                for t, lacks in self._lacks_by_tool().items()
            },
            "permissions": self._permissions_read(doc),
            # **suites at once** (§6 *Suites at once*, TD-2591): the number, its default and what holds and waits
            "suites": await asyncio.to_thread(self._suites_reading),
            "migrate": [],
        }
        if isinstance(profiles, list) and all(isinstance(p, str) for p in profiles):
            with reading_mod.one_reading():  # the profiles' files are parsed once for all the names (TD-4825)
                out["labels"] = {p: self._window_labels(p) for p in profiles}
        if settings_mod.ui_yml().exists():
            out["migrate"].append(
                f"{settings_mod.ui_yml()}: ui.yml is no longer read — its open_in lives under person:"
            )
        return out

    def _window_labels(self, profile: str) -> list[str]:
        """The window labels of the reading the gate judges `profile` by (its own, else its account's,
        TD-456), in the reading's order: what a schedule's window is checked against (§6 *Schedule*)."""
        return [str(w.get("label")) for w in self._gate_reading(profile).get("windows") or [] if isinstance(w, dict)]

    def _schedule_window_known(self, rule: dict[str, str]) -> bool:
        """A schedule's window checked against its profile's reading (§6 *Schedule*, §4.7 `ao schedule`,
        TD-133): a label the reading does not report is refused, naming the reported ones, as `ao gate`'s
        reserves are; False when the profile has no reading yet, so nothing could be checked."""
        reported = self._window_labels(rule["profile"])
        if not reported:
            return False
        if rule["window"] not in reported:
            raise RpcError(
                f"schedule: profile {rule['profile']} reports no window {rule['window']}: "
                f"its windows are {', '.join(reported)} (design §4.7)"
            )
        return True

    def _schedule_login_known(self, doc: dict[str, Any], team: str, rule: dict[str, str]) -> bool:
        """A switched team's schedule, checked when it is saved and never on a load (§4.9d *When it runs*, TD-2091):
        its login is one of the team's list, none meaning the first; a metered login is refused, and so is a team on
        a node, where the home may hold no report when the reset comes; the window is checked against the login's
        account's reading. False when there is no login or no reading to check it against."""
        entry = (doc.get("teams") or {}).get(team) or {}
        if str(entry.get("host") or hosts.local_host().name) != hosts.local_host().name:
            raise RpcError("schedule: not for a team on a node (design §4.9d)")
        order = [str(lk) for lk in entry.get("logins") or ()]
        login = rule.get("login")
        if login and login not in order:
            raise RpcError(f"schedule: {login} is not in {team}'s logins: {', '.join(order) or 'none'} (design §4.9d)")
        login = login or (order[0] if order else None)
        if login is None:
            return False
        held = ((logins.load() or logins.empty()).get("logins") or {}).get(login) or {}
        if held.get("billing") == "metered":
            raise RpcError(f"schedule: {login} is metered, so it has no reset to start at (design §4.9d)")
        reading = self._usage_acct.get(logins.account_of(login, held)) or {}
        reported = [str(w.get("label")) for w in reading.get("windows") or [] if isinstance(w, dict)]
        if not reported:
            return False
        if rule["window"] not in reported:
            raise RpcError(
                f"schedule: login {login} reports no window {rule['window']}: "
                f"its windows are {', '.join(reported)} (design §4.9d)"
            )
        return True

    def _schedule_login(self, doc: dict[str, Any], team: str, rule: Any) -> str | None:
        """The login a switched team's schedule reads its reset from (§4.9d *When it runs*, TD-2065), resolved as the
        row resolves it and never refused: the rule's login while it is in the team's list, else the first. None,
        so nothing starts, where the list is empty, the resolved login is metered (no reset start spends metered
        money), or the team is on a node, where no reset start is made."""
        entry = (doc.get("teams") or {}).get(team) or {}
        if str(entry.get("host") or hosts.local_host().name) != hosts.local_host().name:
            return None
        order = [str(lk) for lk in entry.get("logins") or ()]
        named = str(rule.get("login") or "") if isinstance(rule, dict) else ""
        login = named if named in order else (order[0] if order else None)
        if login is None:
            return None
        held = ((logins.load() or logins.empty()).get("logins") or {}).get(login) or {}
        return None if held.get("billing") == "metered" else login

    def _login_resets(self, login: str, window: str) -> datetime | None:
        """The reset of `window` in the login's account's reading (§4.9d *When it runs*): None with no reading, or
        none of that window."""
        held = ((logins.load() or logins.empty()).get("logins") or {}).get(login) or {}
        resets: datetime | None = None
        for w in (self._usage_acct.get(logins.account_of(login, held)) or {}).get("windows") or []:
            if isinstance(w, dict) and w.get("label") == window:
                resets = instant(w.get("resets"), no_offset="unreadable") or resets
        return resets

    def _schedule_starts(self, team: str, rule: Any, now: datetime) -> dict[str, Any]:  # noqa: C901 — TD-3719
        """When a team's schedule next fires (§4.7 `ao schedule`, §4.5a *starts* note, TD-133): the
        upcoming reset the tick last read for this rule (`schedule_next` on the home's host record), else
        the reset in the profile's reading while it is ahead — `{at}`, with `held` while a passed reset
        waits, its why: `link` for a node's link, `tmux` for the tmux server's unit (§4.1, TD-2514), `adapter` for a
        member's adapter its host does not have (§4.3, TD-3443), `ok` with `adapter`, that tool, for the person's OK
        (TD-3522), `branch` and `check` for the homes' files (§4.4c, TD-3956); `{at: None}` when nothing is known to
        wait for."""
        if not isinstance(rule, dict) or not rule.get("window"):
            return {"at": None}
        login = None
        if not rule.get("profile"):  # a switched team's rule reads its login's account (§4.9d, TD-2065)
            doc = settings_mod.load()
            if not teamstore.cut_over(doc) or not teamstore.switched(doc, team):
                return {"at": None}  # before the cut-over a login's rule fires nothing (`_schedules`)
            login = self._schedule_login(doc, team, rule)
            if login is None:
                return {"at": None}

        def utc(value: Any) -> datetime | None:  # an offset-carrying instant, else None: never a guessed clock
            t = instant(value, no_offset="unreadable")
            return t and t.replace(microsecond=0)

        def said(t: datetime) -> str:
            return t.isoformat().replace("+00:00", "Z")

        teams = self._host_rec.get("teams")
        rec = teams.get(team) if isinstance(teams, dict) else None
        nxt = rec.get("schedule_next") if isinstance(rec, dict) else None
        which = {"login": login, "window": rule["window"]} if login else {k: rule.get(k) for k in ("profile", "window")}
        same = isinstance(nxt, dict) and all(nxt.get(k) == v for k, v in which.items())
        if same and (at := utc(nxt.get("at"))) is not None:
            # `held` the wait's why (§6 *Schedule*, TD-2514, TD-3443); an older record's `true` was a link
            held = nxt.get("held")
            why = held if held in ("tmux", "adapter", "ok", "branch", "check") else "link"
            tool = {"adapter": nxt["adapter"]} if why == "ok" and nxt.get("adapter") else {}
            return {"at": said(at), **({"held": why, **tool} if held else {})}
        if login:
            at = self._login_resets(login, rule["window"])
            return {"at": said(at.replace(microsecond=0))} if at is not None and at > now else {"at": None}
        for w in self._gate_reading(str(rule.get("profile") or "")).get("windows") or []:
            mine = isinstance(w, dict) and w.get("label") == rule.get("window")
            if mine and (at := utc(w.get("resets"))) is not None and at > now:
                return {"at": said(at)}
        return {"at": None}

    @staticmethod
    def _permissions_read(doc: dict[str, Any]) -> dict[str, Any]:
        """`permissions:` as the host matches it (§4.9b, TD-641), with every malformed entry named:
        a shape the reader drops, or a rule no adapter's syntax carries (each adapter with a
        `rule_problem` is asked, and a rule is malformed only when every one of them refuses it)."""
        rules, bad = settings_mod.permissions(doc)
        judges = [j for name in adapters.names() if (j := getattr(adapters.get(name), "rule_problem", None))]
        kept: dict[str, dict[str, list[str]]] = {}
        for role, lists in rules.items():
            for key, got in lists.items():
                for rule in got:
                    problems = [p for j in judges if (p := j(rule))]
                    if judges and len(problems) == len(judges):
                        bad.append(f"permissions.{role}.{key}: {problems[0]}")
                    else:
                        kept.setdefault(role, {}).setdefault(key, []).append(rule)
        return {"rules": kept, "malformed": bad}

    async def rpc_add_repo(self, path: str = "", adopted: bool = False, caller: Any = None) -> dict[str, Any]:
        """`ao repo add <path>` (design §4.7 **`ao repo add`**, §5 *Repos*, TD-1010): append the main
        checkout `path` is in to the home's roster, `repos.txt` (`repos_registry` where `hosts.yml` names
        one) — **a person's own**, refused to a session as `set_settings` is, and at the home alone. A
        checkout holding agent-cadence's lock, or agent-cadence's source, is added; one without is refused
        here, since its adoption is offered by the client, unless `adopted` (its adoption PR is open: the
        repo is unserved until it merges, §5 *The seams*). A path already in the roster is refused. The
        next tick reads a checkout new to the roster whole, at once (`_refresh_repos`). Returns `{root,
        name, served}`, `served` as the seams reading finds it (§5 *The seams*: the tree, the gate and the
        ledger), whatever let it be added."""
        agent_common.person_only(caller, "add a repo", "§4.7 ao repo add", self._graph())
        if self.mode != "home":
            raise RpcError("ao repo add runs at the home (design §4.7): run ao repo add on the home")
        if not path:
            raise RpcError("ao repo add takes a checkout's path")
        try:
            here = (await asyncio.to_thread(gitinfo.main_checkout, Path(path).expanduser())).resolve()
        except gitinfo.WorktreeError:
            raise RpcError(f"{path} is not in a git checkout") from None
        if not (here / ".git").exists():  # a bare repo's parent, or a submodule's `.git/modules`
            raise RpcError(f"{path} is not in a checkout with a work tree")
        root = str(here)
        host = hosts.local_host()
        if any(Path(r).expanduser().resolve() == here for r in host.repos()):
            raise RpcError(f"{root} is in the roster already (design §5 Repos)")
        if not (await asyncio.to_thread(cadence_mod.holds, here) or adopted):
            raise RpcError(
                f"{root} holds no agent-cadence (no pin in {cadence_mod.PIN}, no {cadence_mod.LOCK}): "
                "its adoption comes first (design §4.7)"
            )
        reg = host.repos_registry
        try:
            reg.parent.mkdir(parents=True, exist_ok=True)
            with reg.open("ab+") as f:  # appended, never rewritten: nothing of the roster is lost
                f.seek(0, 2)
                ends = f.tell() == 0 or (f.seek(-1, 2), f.read(1))[1] == b"\n"
                f.write((b"" if ends else b"\n") + f"{root}\n".encode())
        except OSError as e:
            raise RpcError(f"could not write the roster {reg}: {e}") from None
        log.info("add_repo: %s added to %s by %s", root, reg, caller)
        roster = [*host.repos(), root]  # the age lack reads agent-cadence's checkout among them (TD-1012)
        served = (await asyncio.to_thread(seams_mod.reading, here, roster))["serve"]["ok"]
        return {"root": root, "name": here.name, "served": served}

    async def rpc_set_settings(  # noqa: C901 — TD-3719
        self,
        profile: str = "",
        reserves: dict[str, Any] | None = None,
        account: str | None = None,
        teams: dict[str, Any] | None = None,
        repos: dict[str, Any] | None = None,
        person: dict[str, Any] | None = None,
        usage: dict[str, Any] | None = None,
        notify: dict[str, Any] | None = None,
        settle: dict[str, Any] | None = None,
        spend: dict[str, Any] | None = None,
        sweep: dict[str, Any] | None = None,
        reach: Any = None,
        caller: Any = None,
        director: dict[str, Any] | None = None,
        scale: dict[str, Any] | None = None,
        unattended_keep: Any = None,
        unattended_ok: Any = None,
    ) -> dict[str, Any]:
        """Write the home's `settings.yml` (design §5, §4.7 `ao gate` / `ao team until` / `ao team
        reserve`, the Settings page; TD-100, TD-146): any subset of its keys, each validated before
        anything is written, then the whole file rewritten. **A person's own**, refused to a session
        as `inbox_pause` is. Takes effect on the next tick. At the home alone: a node forwards it while
        its link is up and refuses it offline (`modes.HOME_EDITS`), and every linked node is sent
        the file after the write (§4.4a *Settings, replicated*, TD-147).

        - `profile` + `reserves`: a window label to a flat percent, to `{per_day: N}`, or to None,
          which clears that window's reserve. A value on a label the profile's adapter does not report
          is refused, with the reported ones named; a clear is taken on any label, so a reserve left on a
          window the account stopped reporting can be removed (TD-1680) — and before the profile has any
          reading, when nothing can be checked, nothing is refused and the reply says `unchecked`. The
          reserve is the profile's account's (§6 *A reserve is the account's*, TD-1581): it writes
          `usage_gate.<adapter>:<account>`, and the reply names the account and its profiles.
        - `account` + `reserves`: the same, the account's usage key named (`<adapter>:<account>`), for an
          account a node alone names, or one set before its first profile; one this home has not seen —
          no profile here names it, no node has reported under it — is refused.
        - `teams`: `{team: {schedule?, until?, reserve?, balance?, on_work?, flow?, size?} | None}` — a field set to
          None is cleared, a team set to None removed. The team's name is the client's to check
          against the org's definitions; the agent takes the key. A stop time already past is refused, as `ao until`'s.
        - `repos`: `{repo: {promote?: {auto: bool}, pull?: bool} | None}`.
        - `person`: `{open_in?, terminal?: {size?, face?, copy_on_select?}, inbox?: {board_show?},
          attach?: {max?}}`, a None clearing that key (or that field of terminal, inbox or attach).
        - `usage`: `{max_age: "1h" | "90m" | "off" | None}` (§6 *A reading the gate can no longer
          trust*, TD-233), None clearing it back to the default hour.
        - `notify`: `{telegram: {on?, secrets?, link?} | None}` (§4.10 *Told on Telegram when nobody is
          looking*, TD-319), a field set to None cleared; `on: true` with no secrets is refused.
        - `settle`: `{kind: duration}` (§4.4 *A new entry settles before it is pickable*, TD-710), the
          whole map replaced — `{}` removes the key, so the built-in `{design-first: 5m}` holds; a Kind
          that is not a word or a duration that is not `5m`, `1h`, `0` is refused.
        - `spend`: `{weights: {as_of?, <model prefix>: {<kind>: $ per million}}}` (§5 `spend.weights`, §4.4
          *Spend per seat*, TD-830), the whole key replaced — `{}` removes it, so the design's default
          holds; an unknown kind or a price that is not a number at or above zero is refused.
        - `sweep`: `{on?, every?, profile?}` (§5 `sweep:`, §4.9b *The sweep*, TD-1091), a field set to None
          cleared; and `repos.<repo>.sweep` turns one repo out of it.
        - `director`: `{level?, groom?, work?, watch?}` (§5 `director:`, §4.9b *A level the person sets*, TD-662;
          *The director works for the person*, TD-1934), a field set to None cleared; `repos.<repo>.director:
          {level}` overrides the level for one repo. `work` turned off is acted on at the next tick (§4.9b *On by
          the person's choice*): the running watch fill closed and the open `watch` notes closed.
        - `scale`: `{suites: {<host>: n | None}}` (§5 `scale.suites`, §6 *Suites at once*, TD-2591), a whole number,
          1 or more, or None for the host's own default; the number is written for every suite's holder at once.
          `scale.live` is written by hand and `scale.migrated` by the home, so neither is taken here.

        - `unattended_keep`: minutes an unattended record that ended badly is kept after its end (§5, §4.4 *An ended
          unattended record goes by how it ended*, TD-3025), a whole number from 5 to 1440; a value out of bounds is
          refused.
        - `unattended_ok`: `{tool, lacks}`, the person's OK for unattended work on a tool (§4.3, TD-3522): `lacks` all
          the tool lacks now, `usage` and `limited`, on any host; an empty list withdraws, and the answer's `withdrawn`
          says whether there was an OK to take away.

        `reach` is refused, naming `ao connect`: `set_reach` is the one RPC that writes it (§4.7, TD-648)."""
        agent_common.person_only(caller, "change the settings", "§5 settings.yml", self._graph())
        if reach is not None:
            raise RpcError("set_settings does not write reach: — `ao connect` does, through set_reach (design §4.7)")
        if all(
            v is None
            for v in (
                reserves,
                teams,
                repos,
                person,
                usage,
                notify,
                settle,
                spend,
                sweep,
                director,
                scale,
                unattended_keep,
                unattended_ok,
            )
        ):
            raise RpcError(
                "set_settings needs reserves, teams, repos, person, usage, notify, settle, spend, sweep, director, "
                "scale, unattended_keep or unattended_ok (design §5 settings.yml)"
            )
        doc = settings_mod.load()
        if (
            teamstore.cut_over(doc)  # §4.9e: the first shape's writes end at the marker
            and isinstance(teams, dict)
            and any(isinstance(f, dict) and set(f) & set(teamstore.FIRST_SHAPE_KEYS) for f in teams.values())
        ):
            raise RpcError(teamstore.GONE)
        before = copy.deepcopy(doc)
        before_teams = settings_mod.teams(doc)
        out: dict[str, Any] = {}
        if reserves is not None:
            out.update(self._reserves_change(doc, str(profile or ""), reserves, account))
        now = datetime.now(UTC)
        for key, value, parse, known in (
            ("teams", teams, settings_mod.parse_team, settings_mod.TEAM_KEYS),
            # `about` is `repo_about`'s key alone (§5 `settings.yml`, *Its writers*)
            ("repos", repos, settings_mod.parse_repo, tuple(k for k in settings_mod.REPO_KEYS if k != "about")),
        ):
            if value is None:
                continue
            if not isinstance(value, dict) or not value:
                raise RpcError(f"set_settings: {key} is a mapping of names (design §5 settings.yml)")
            change: dict[str, Any] = {}
            for name, fields in value.items():
                if not str(name or "").strip():
                    raise RpcError(f"set_settings: {key} needs a name")
                if fields is None:
                    change[str(name)] = None
                    continue
                if not isinstance(fields, dict):
                    raise RpcError(f"{key}.{name}: a mapping of fields, or null to remove it")
                if unknown := sorted(set(map(str, fields)) - set(known)):
                    # a clear of a mistyped key is refused too: a typo is never a silent no-op
                    raise RpcError(f"{key}.{name}: unknown key {', '.join(unknown)} (known: {', '.join(known)})")
                kept = {k: v for k, v in fields.items() if v is not None}
                by_login = key == "teams" and teamstore.switched(doc, str(name))
                try:
                    parsed = parse(kept, switched=True) if by_login else parse(kept)
                except ValueError as e:
                    raise RpcError(f"{key}.{name}: {e}") from None
                if "until" in parsed and _parse(parsed["until"]) <= now:
                    raise RpcError(f"{key}.{name}: until {parsed['until']} has passed — a stop time is ahead (§6)")
                if key == "teams" and "schedule" in parsed:
                    check = self._schedule_login_known if by_login else self._schedule_window_known
                    if not (check(doc, str(name), parsed["schedule"]) if by_login else check(parsed["schedule"])):
                        out["unchecked"] = True  # no reading of the profile or login yet: its labels are not checked
                change[str(name)] = {**{k: None for k in fields if fields[k] is None}, **parsed}
            doc[key] = settings_mod.merge(doc.get(key), change)
            out[key] = getattr(settings_mod, key)(doc)
            if key == "teams":  # the reply says when a schedule fires, as the `settings` read does (§4.7)
                for name, t in out[key].items():
                    if "schedule" in t:
                        t["starts"] = self._schedule_starts(name, t["schedule"], now)
                team_labels(out[key], doc, key_labels(accounts=False))
        if person is not None:
            doc["person"] = self._person_change(doc.get("person"), person)
            out["person"] = settings_mod.person(doc)
        if usage is not None:
            if not isinstance(usage, dict) or not usage:
                raise RpcError("set_settings: usage is {max_age: 1h | 90m | off | null} (design §5 settings.yml)")
            if unknown := sorted(set(map(str, usage)) - set(settings_mod.USAGE_KEYS)):
                raise RpcError(f"usage: unknown key {', '.join(unknown)} (known: {', '.join(settings_mod.USAGE_KEYS)})")
            kept = dict(doc["usage"]) if isinstance(doc.get("usage"), dict) else {}
            if usage["max_age"] is None:
                kept.pop("max_age", None)
            else:
                try:
                    kept["max_age"] = settings_mod.parse_max_age(usage["max_age"])
                except ValueError as e:
                    raise RpcError(f"usage.max_age: {e}") from None
            doc["usage"] = kept
            out["usage"] = {"max_age": settings_mod.usage(doc).get("max_age", settings_mod.MAX_AGE_DEFAULT)}
        push_secrets = settings_mod.push(doc)["secrets"]
        if notify is not None:
            doc["notify"] = self._notify_change(doc.get("notify"), notify)
            out["notify"] = settings_mod.notify(doc)
        if settle is not None:
            try:
                doc["settle"] = settle_mod.parse(settle)
            except ValueError as e:
                raise RpcError(str(e)) from None
            out["settle"] = doc["settle"]
        if spend is not None:
            try:
                doc["spend"] = settings_mod.parse_spend(spend) if spend else {}
            except ValueError as e:
                raise RpcError(str(e)) from None
            out["spend"] = {"weights": settings_mod.weights(doc)}
        if sweep is not None:
            doc["sweep"] = self._sweep_change(doc.get("sweep"), sweep)
            out["sweep"] = settings_mod.sweep(doc)
        if director is not None:
            doc["director"] = self._director_change(doc.get("director"), director)
        if director is not None or repos is not None:
            out["director"] = settings_mod.director(doc)
        if scale is not None:
            doc["scale"] = self._scale_change(doc.get("scale"), scale)
            out["scale"] = settings_mod.scale(doc)
        if unattended_keep is not None:
            try:
                doc["unattended_keep"] = settings_mod.parse_unattended_keep(unattended_keep)
            except ValueError as e:
                raise RpcError(str(e)) from None
            out["unattended_keep"] = doc["unattended_keep"]
        if unattended_ok is not None:
            out["withdrawn"] = self._unattended_change(doc, unattended_ok)
            out["unattended_ok"] = settings_mod.unattended_ok(doc)
        for key in ("teams", "repos", "person", "usage", "notify", "settle", "spend", "sweep", "director", "scale"):
            if key in doc and not doc[key]:
                doc.pop(key)
        settings_mod.save(doc)
        if scale is not None:  # every suite's holder reads the new number at once (§6 *Suites at once*)
            await asyncio.to_thread(self._suites_keep, doc)
            out["suites"] = await asyncio.to_thread(self._suites_reading)
        if settings_mod.push(doc)["secrets"] != push_secrets:
            self._push_secrets_moved()  # a Save that moves either `secrets` reads the key afresh (§4.10, TD-1304)
        if teams is not None:
            after = settings_mod.teams(doc)
            for name in teams:
                await self._restamp_team(
                    str(name),
                    (before_teams.get(str(name)) or {}).get("until"),
                    (after.get(str(name)) or {}).get("until"),
                )
        held = [
            k
            for k in (
                "usage_gate",
                "usage",
                "teams",
                "repos",
                "person",
                "notify",
                "settle",
                "spend",
                "sweep",
                "director",
                "scale",
                "unattended_keep",
                "unattended_ok",
            )
            if k in doc
        ]
        log.info("settings.yml written; it holds %s", ", ".join(held) or "nothing")
        await self._push_settings()
        # detached, as the tick's hand-edit commit is: a wedged git must not hold Save up to its
        # timeouts, and the write it follows has already happened (the techlead's read of #800)
        task = asyncio.create_task(self._commit_defs(settings_message(before, doc), ("settings.yml",)))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return out

    async def _team_store_saved(self, before: dict[str, Any], doc: dict[str, Any]) -> None:
        """A team-store write's tail, as `set_settings`': the file, the nodes' replica, and a detached commit. A team's
        or a set's changed list ends the holds a node's refusal left on it (TD-2582)."""
        settings_mod.save(doc)
        teamstore.drop_changed_holds(before, doc)
        await self._push_settings()
        task = asyncio.create_task(self._commit_defs(settings_message(before, doc), ("settings.yml",)))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def rpc_team_set(
        self,
        team: str = "",
        label: Any = None,
        logins: Any = None,
        at_once: Any = None,
        most: Any = None,
        clear: str | None = None,
        version: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """The write of a label, the login list, stage numbers and the team limit (§4.9d *Controls and verbs*, TD-2060,
        TD-3001), from the team page (one key a press) or `ao team set` (several): a person's own act, refused before
        the cut-over, for a team that is not switched and over a newer version, then on any value, every key or none.
        For a team on the home, a login the call adds to the list must be one this home's `tools` read holds. Only then
        is each key equal to what the team holds left out; with none left nothing is saved or committed, and `set` is
        empty. The client sends no parameter that is None, so Remove on the team limit is named, `clear="most"`, which
        may stand beside the other keys but not beside `most`; an empty label clears the label."""
        agent_common.person_only(caller, "change a team", "§4.9d *Controls and verbs*", self._graph())
        name = str(team or "")
        given = {"label": label, "logins": logins, "at_once": at_once, "most": most}
        change = {k: v for k, v in given.items() if v is not None}

        def planned(doc: dict[str, Any]) -> dict[str, Any]:
            try:
                return teamstore.plan(doc, name, change, version, clear=clear)
            except teamstore.TeamError as e:
                raise RpcError(str(e)) from None

        doc = settings_mod.load()
        new = planned(doc)
        here = hosts.local_host().name
        on_home = str(doc["teams"][name].get("host") or here) == here
        if on_home and (adds := teamstore.added(doc, name, new)):
            read = await self.rpc_tools()
            held = {
                logins_mod.key(str(card.get("adapter")), str(lg.get("name")))
                for card in read.get("tools") or ()
                for lg in card.get("logins") or ()
            }
            if missing := [lk for lk in adds if lk not in held]:
                raise RpcError(f"{', '.join(missing)}: no such login on this home (ao tools lists them)")
            doc = settings_mod.load()  # read after the wait, so nothing awaits between this load and the save
            new = planned(doc)
        before = copy.deepcopy(doc)
        words, done = teamstore.write(doc, name, new)
        if done:
            await self._team_store_saved(before, doc)
        return {"team": team, "change": words, "version": teamstore.version(doc, name), "set": done}

    async def rpc_team_new(
        self,
        name: str = "",
        label: Any = None,
        repo: str = "",
        host: str = "",
        flow: str = "",
        caller: Any = None,
    ) -> dict[str, Any]:
        """**+ New team** (§4.9d *New team*, §4.5a, TD-2063): a person's own act, refused before the cut-over. The team
        is made stopped with an empty login list, on a registered checkout, the home or a linked node, and a flow."""
        agent_common.person_only(caller, "make a team", "§4.9d *New team*", self._graph())
        here = hosts.local_host().name
        where = str(host or here)

        def write(doc: dict[str, Any]) -> str:
            try:
                return teamstore.new(
                    doc, str(name or ""), label=label, repo=str(repo or ""), host=where, flow=str(flow or "")
                )
            except teamstore.TeamError as e:
                raise RpcError(str(e)) from None

        write(copy.deepcopy(settings_mod.load()))  # its refusals first, on a copy nothing saves
        mine = settings_mod.personal(settings_mod.load())
        name_of = Path(str(repo or "")).name
        theirs = [r for r in hosts.local_host().repos() if Path(r).name == name_of]
        if mine and (name_of == Path(mine).name or any(settings_mod.same_checkout(r, mine) for r in theirs)):
            raise RpcError("that is your Personal repo: no team works it (design §4.9f *The Personal repo*)")
        if where != here and where not in (getattr(self, "links", None) or {}):
            raise RpcError(f"{where} is neither this home nor a linked node")
        why = await asyncio.to_thread(
            home_call(TEAM).new_refusal, repo=str(repo), flow=str(flow), roots=hosts.local_host().repos()
        )
        if why:
            raise RpcError(why)
        doc = settings_mod.load()  # read after the wait, so nothing awaits between this load and the save
        before = copy.deepcopy(doc)
        words = write(doc)
        await self._team_store_saved(before, doc)
        return {"team": name, "change": words, "version": teamstore.version(doc, str(name))}

    async def rpc_team_mark(self, team: str = "", started: Any = None, caller: Any = None) -> dict[str, Any]:  # noqa: C901 — TD-3719
        """**Start** and **Wind down** of a switched team (§4.9d *Started is a mark the home keeps*, *Start and Wind
        down*; §4.7 `ao team start|stop`, TD-2065): a person's own act, refused before the cut-over and for a team
        that is not switched; a Start is refused too for a repo's second team its ledger's `Fields:` line does not
        declare, naming the line (§4.9d *New team*, TD-2670; a ledger not read passes), and for a team whose repo the
        home reads as unserved, naming the lack (§4.9d *A team whose repo is unserved is not started*, TD-2936; a repo
        not read, or read with no `serve`, passes). `started` true sets the mark
        and deletes `stopped`; false clears it and writes
        `stopped: {at, by: person}`. Neither starts nor ends a session: the stage pass reads the mark. A Start on a
        started team, or a Wind down on one that is not, writes nothing and says so."""
        agent_common.person_only(caller, "start or wind down a team", "§4.9d *Start and Wind down*", self._graph())
        name = str(team or "")
        if not isinstance(started, bool):
            raise RpcError("team_mark takes started: true (Start) or false (Wind down)")
        doc = settings_mod.load()
        if not teamstore.cut_over(doc):
            raise RpcError(teamstore.BEFORE)
        if not teamstore.switched(doc, name):
            raise RpcError(f"no switched team {name!r}")
        if started:  # a repo's second team waits on its ledger's `Fields:` line (§4.9d *New team*, TD-2670)
            repo = str(doc["teams"][name]["repo"]).strip()
            # a repo the home reads as unserved starts no team (§4.9d, TD-2936); Wind down is never refused
            if why := seams_mod.unserved_refusal(name, repo, seams_mod.reading_named(self._repos, repo)):  # type: ignore[attr-defined]
                raise RpcError(why)
            by_repo = teamstore.switched_by_repo(doc)
            if len(by_repo.get(repo) or ()) >= 2:
                readings = await self.rpc_repos()
                if line := teamstore.undeclared(name, repo, by_repo, readings):
                    raise RpcError(teamstore.undeclared_refusal(name, repo, line))
        if started and not teamstore.started(self._host_rec.get("teams"), name):
            # listed on the repo's branch before the mark is set, or refused (§4.4c *A team belongs to one home*)
            repo = str(doc["teams"][name]["repo"]).strip()
            self._op_start("team_mark", f"team:{name}")  # type: ignore[attr-defined] — the branch's write is slow
            await self._homes_start(name, repo, person=True)  # type: ignore[attr-defined]
        teams = self._host_rec.setdefault("teams", {})
        before = copy.deepcopy(teams.get(name))
        mark = teamstore.mark_started if started else teamstore.mark_stopped
        if not mark(teams, name, "person", now_iso()):
            if before is None:
                teams.pop(name, None)
            return {"team": name, "started": started, "change": f"{name} is {'already' if started else 'not'} started"}
        try:
            self.host_store.save(self._host_rec)
        except OSError:  # the record in memory is put back, so it never says what the file does not
            if before is None:
                teams.pop(name, None)
            else:
                teams[name] = before
            raise
        await self._push_changes()
        log.info("team %s %s by the person", name, "started" if started else "wound down")
        return {"team": name, "started": started, "change": f"{name} {'started' if started else 'wound down'}"}

    async def rpc_team_delete(self, team: str = "", version: str | None = None, caller: Any = None) -> dict[str, Any]:  # noqa: C901 — TD-3719
        """**Delete** (§4.9d *Delete*, §4.5a, TD-2063): a person's own act, version-checked, refused before the
        cut-over, while the team is started (the home's started mark), while any session of the team is live and
        while it has open stage records, naming them. The state branch's copy goes first, so a failed removal leaves
        the team whole and a new team of this name never inherits an old flow; the team's built-in tech lead records
        (`_forget_techleads`) go before it, so a record not removed leaves the copy too."""
        agent_common.person_only(caller, "delete a team", "§4.9d *Delete*", self._graph())
        name = str(team or "")
        checked = settings_mod.load()
        try:
            teamstore.delete(copy.deepcopy(checked), name, version)
        except teamstore.TeamError as e:
            raise RpcError(str(e)) from None
        if teamstore.started(self._host_rec.get("teams"), name):
            raise RpcError(f"{name} is started: wind it down first")
        repo = str(checked["teams"][name]["repo"])
        live = sorted(r.id for r in self._graph().values() if r.team == name and r.state not in work_mod.DEAD)
        if live:
            raise RpcError(f"{name} still has live sessions: {', '.join(live)}")
        roots = hosts.local_host().repos()
        body = home_call(TEAM)
        # the checks from memory have passed; every step from here may wait on the code host
        self._op_start("team_delete", f"team:{name}")  # type: ignore[attr-defined]
        # a team that is not this home's has nothing on the branch: its records neither refuse the Delete nor change
        mine = (await self._homes_whose(name, repo))["kind"] == "mine"  # type: ignore[attr-defined]
        # a home held back writes nothing, and may share its id with the machine whose team this is (§4.4c)
        if mine and (words := await self._homes_held_why(repo)):  # type: ignore[attr-defined]
            raise RpcError(f"{name} was not deleted: {words}")
        try:
            held = await asyncio.to_thread(body.open_records, name, repo, roots) if mine else []
        except Exception as e:  # noqa: BLE001 — a state branch not read refuses, and changes no setting
            raise RpcError(f"{name} was not deleted: {e}") from None
        if held:
            raise RpcError(f"{name} has open stage records: {'; '.join(held)}")
        await self._forget_techleads(name, caller)  # before the copy goes, so a refusal here leaves the team whole
        try:
            await self._homes_delete(name, repo)  # type: ignore[attr-defined] — the copy, the list, the jobs
        except Exception as e:  # noqa: BLE001 — a state branch not written refuses, and changes no setting
            raise RpcError(f"{name} was not deleted: {e}") from None
        doc = settings_mod.load()  # read again: the state branch's calls ran outside any lock on this file
        before = copy.deepcopy(doc)
        try:
            words = teamstore.delete(doc, name, version)
        except teamstore.TeamError as e:
            raise RpcError(str(e)) from None
        await self._team_store_saved(before, doc)
        # the home's team record goes too, so a new team of this name inherits no schedule or stopped mark (§4.9d)
        if self._host_rec.get("teams", {}).pop(name, None) is not None:
            try:
                self.host_store.save(self._host_rec)
            except OSError:
                log.exception("writing the home's host record failed")
            await self._push_changes()
        return {"team": name, "change": words}

    async def _forget_techleads(self, name: str, caller: Any) -> None:
        """Delete removes the team's built-in tech lead records (`builtin: techlead`) as Forget removes one (§4.9d *How
        each one runs*, TD-2065), on whichever host holds each, so a later team of the name starts with none. Run once
        nothing of the team is live; a record that cannot be removed refuses the Delete, the team kept."""
        here = hosts.local_host().name
        for address, r in sorted(self._graph().items()):
            if getattr(r, "builtin", None) != "techlead" or r.team != name:
                continue
            rid, host = naming.split_address(str(address))
            try:
                if host and host != here:
                    await self._route_act("remove", {"id": str(address)}, caller, host)
                else:
                    await self.rpc_remove(rid, caller=caller)
            except RpcError as e:
                raise RpcError(
                    f"{name} was not deleted: its tech lead's record {address} was not removed: {e}"
                ) from None

    async def _team_rows(self, doc: dict[str, Any], name: str) -> dict[str, dict[str, Any]] | None:
        """The team's login rows as `team_show` reads them: its host's logins with the team's reserve added. None for a
        team on a node whose report the home does not hold: its logins are not checked (§4.9d *A team on a node*)."""
        host = self._team_node(doc, name)
        got = await self._host_logins(host, doc, settings_mod.team_extra(doc, name))
        return got.rows if got.held else None

    def _team_node(self, doc: dict[str, Any], name: str) -> str | None:
        """The node a team runs on, None for one on this host."""
        host = str(((doc.get("teams") or {}).get(name) or {}).get("host") or "")
        return host if host and host != hosts.local_host().name else None

    async def _host_logins(
        self, host: str | None, doc: dict[str, Any], extra: int = 0, *, fresh: bool = False
    ) -> teamstore.HostLogins:
        """A host's login rows as a pick reads them, `extra` the team's reserve (§4.9d *A team on a node*, TD-2769):
        this host's `tools` read (`fresh`, a launch's: `_tools_fresh`, §4.2b, TD-2734), or a node's last report with the
        home's `limited` and gauges filled (`_node_tools_read`); a node the home holds no report of, or no longer knows,
        has no `read` and says why."""
        if host is None:
            read = await (self._tools_fresh() if fresh else self.rpc_tools())
        else:
            try:
                read = await self._node_tools_read(host)
            except RpcError:  # no node of this home's any more: nothing reports for it
                return teamstore.HostLogins(host)
            if why := tools.unreported(read):
                return teamstore.HostLogins(host, why=why)
        gate, now = await self.rpc_gate(), datetime.now(UTC)
        rows = teamstore.login_rows(read, self._projected(gate["accounts"], doc, now), extra, now)
        if host is None:
            return teamstore.HostLogins(hosts.local_host().name, rows, read)
        return teamstore.HostLogins(
            host, rows, read, passed_at=read.get("passed_at"), up=bool((read.get("link") or {}).get("up"))
        )

    async def _logins_elsewhere(self, host: str | None) -> set[str]:
        """The logins every host but `host` (None, this one) holds, as the home reads them: a built-in set's list names
        logins of several hosts, and one held elsewhere is not missing here (§4.9d *A team that cannot run says why*).
        """
        out = set(await self._login_keys()) if host is not None else set()
        for node, held in self._node_tools.items():
            if node != host:
                out |= set(teamstore.login_rows(held.get("read") or {}, {}))
        return out

    def _set_marks(self) -> dict[str, Any]:
        """The home's *cannot run* marks of every built-in set, by name (`rpc_builtins_node_cannot`)."""
        held = self._host_rec.get("builtins") or {}
        return {str(n): e.get("node_cannot_run") for n, e in held.items() if isinstance(e, dict)}

    def _team_live(self, name: str) -> list[str]:
        """The addresses a live session of the team is held under in a stage record: its graph key, and its bare id
        with the home's name, the form a holder may be written in."""
        here = hosts.local_host().name
        out: list[str] = []
        for address, r in self._graph().items():
            if r.team == name and r.state not in work_mod.DEAD:
                out += [str(address), str(r.id), f"{r.id}@{here}"]
        return out

    def _mark_switching(self, name: str, flow: str | None) -> None:
        """The home's `host` record's `teams.<team>.switching` set to `flow`, or cleared (§4.9d *A switch is recorded
        before it is made*), saved before the caller goes on."""
        teams = self._host_rec.setdefault("teams", {})
        before = copy.deepcopy(teams.get(name))
        rec = teams.setdefault(name, {})
        if flow is None:
            rec.pop("switching", None)
            if not rec:
                teams.pop(name, None)
        else:
            rec["switching"] = flow
        try:
            self.host_store.save(self._host_rec)
        except OSError:  # the record in memory is put back, so it never says what the file does not
            if before is None:
                teams.pop(name, None)
            else:
                teams[name] = before
            raise

    async def _stage_quiet(self, repo: str) -> None:
        """Wait out a stage pass already running (TD-2051's), which read the team before its switch was marked, then
        the pass of the team's repo `repo` it began, which runs apart from it (TD-2600); no other repo's is awaited."""
        for read in (
            lambda: getattr(self, "_stage_task", None),
            lambda: self.__dict__.get("_stage_repos", {}).get(repo),
        ):
            task = read()  # the repo's is read once the pass has ended, since the pass is what begins it
            if task is not None and not task.done():
                with contextlib.suppress(Exception):
                    await asyncio.shield(task)

    async def _on_node(self, body: Any, name: str, doc: dict[str, Any], here: str, roots: Any) -> Any:
        """For a team on a node, which of its repo's flows the node's checkout holds, `{name: held}`, asked of the
        node as a team start reads it (§4.9c *An org flow or role is not usable by a team on a node*, TD-2062): a
        repo flow a branch there has not merged is not followable, by name. Where the node does not answer, why, in
        words: the pick then reads each repo flow *unknown*, never followable. None for a team here, or none to ask."""
        paths = await asyncio.to_thread(body.node_flow_paths, name, doc, here, roots)
        if not paths:
            return None
        host = str(doc["teams"][name].get("host") or "")
        loop = asyncio.get_running_loop()

        def repos_of(at: str) -> list[str]:  # the node's registry, asked from the thread the checkout is found on
            try:
                ask = asyncio.run_coroutine_threadsafe(self.rpc_host_repos(at), loop)
                return list(ask.result(NODE_FLOWS_WAIT).get("repos") or [])
            except Exception as e:  # noqa: BLE001 — not read, said: never read as *holds no checkout*
                raise OSError(str(e) or type(e).__name__) from None

        files: dict[str, Any] = {}
        try:
            root = await asyncio.to_thread(body.node_checkout, name, doc, repos_of)
            wanted = [*paths.values()]
            for at in range(0, len(wanted), FILES_MAX):  # a node reads at most FILES_MAX files in one request
                part = wanted[at : at + FILES_MAX]
                got = await self._node_mux(host).request("files", timeout=NODE_FLOWS_WAIT, dir=root, paths=part)
                files.update((got if isinstance(got, dict) else {}).get("files") or {})
        except link.LinkError as e:  # the node refused the read, as `host_files` says it
            return f"{host}: {e}"
        except Exception as e:  # noqa: BLE001 — a node away or its checkout not told: not read, said
            why = str(e) or type(e).__name__
            return why if why.startswith(host) else f"{host} did not answer: {why}"
        return {n: files.get(p) is not None for n, p in paths.items()}

    async def _team_mine(self, name: str, doc: Mapping[str, Any]) -> bool:
        """Whether the team's name is this home's on its repo, so its records and flow copy are read and written
        (§4.4c *A team belongs to one home*)."""
        repo = str(((doc.get("teams") or {}).get(name) or {}).get("repo") or "").strip()
        return (await self._homes_whose(name, repo))["kind"] == "mine"  # type: ignore[attr-defined]

    async def rpc_team_switch_preview(self, team: str = "", flow: str = "", caller: Any = None) -> dict[str, Any]:
        """The switch preview (§4.9d *The flow pick and a switch*, TD-2062), read only: each open stage record of the
        team and what a switch to `flow` does to it, from the function the switch's reconcile takes, and `refused`
        where the team cannot run `flow`. With no `flow`, the pick alone: every flow the team could be given."""
        name = str(team or "")
        doc = settings_mod.load()
        if not teamstore.switched(doc, name):
            raise RpcError(f"no switched team {name!r}")
        rows = await self._team_rows(doc, name)
        body = home_call(TEAM)
        here, roots = hosts.local_host().name, hosts.local_host().repos()
        on_node = await self._on_node(body, name, doc, here, roots)
        picks = await asyncio.to_thread(body.choices, name, doc, rows, here, roots, on_node)
        if not flow:
            return {"team": name, "choices": picks, "version": teamstore.version(doc, name)}
        try:
            got = await asyncio.to_thread(
                body.switch_preview,
                team=name,
                flow=str(flow),
                doc=doc,
                rows=rows,
                here=here,
                roots=roots,
                live=self._team_live(name),
                on_node=on_node,
                mine=await self._team_mine(name, doc),
            )
        except Exception as e:  # noqa: BLE001 — a state branch not read is no preview, said
            raise RpcError(f"no preview of {name}'s switch: {e}") from None
        return {**got, "choices": picks}

    async def rpc_team_switch(
        self, team: str = "", flow: str = "", version: str | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """**Switch now** (§4.9d *The flow pick and a switch*, §4.5a, TD-2062): a person's own act, version-checked,
        refused before the cut-over and while the team cannot run `flow`. Recorded before it is made: `switching` on
        the home's team record, the team's copy of `flow` pushed to the state branch — the commit point, so a push the
        forge refuses refuses the switch — then `flow` and the kept sessions-at-once numbers written, and the mark
        cleared. The records are then the tick's reconcile's; nothing is relaunched."""
        agent_common.person_only(caller, "switch a team's flow", SWITCH_SECTION, self._graph())
        name, want = str(team or ""), str(flow or "")
        doc = settings_mod.load()
        try:
            teamstore.switch(copy.deepcopy(doc), name, want, version, ())  # its refusals first, on a copy
        except teamstore.TeamError as e:
            raise RpcError(str(e)) from None
        rows = await self._team_rows(doc, name)
        # no await between the check and the mark, so two presses at once cannot both pass it
        if (under := switching(self._host_rec.get("teams"), name)) is not None:
            raise RpcError(f"{name} is already switching to {under}")
        try:
            self._mark_switching(name, want)
        except OSError as e:
            raise RpcError(f"{name} was not switched: the home's record could not be written ({e})") from None
        try:
            await self._stage_quiet(str(doc["teams"][name].get("repo") or "").strip())
            words = await self._switch_finish(name, want, doc, rows, check=True)
        except BaseException:
            try:
                self._mark_switching(name, None)
            except OSError:
                log.error(
                    "team %s's refused switch to %s is still marked in the home's record on disk: a restart would"
                    " finish it; clear teams.%s.switching in host.json by hand",
                    name,
                    want,
                    name,
                )
            raise
        return {"team": name, "change": words, "version": teamstore.version(settings_mod.load(), name)}

    async def _switch_finish(
        self, name: str, want: str, doc: dict[str, Any], rows: dict[str, Any], *, check: bool
    ) -> str:
        """The push, then the key and the mark cleared. A push that fails refuses the switch: the caller clears the
        mark. Once the push is made the key is written whatever has moved since, the version having been checked
        before the mark."""
        body = home_call(TEAM)
        here, roots = hosts.local_host().name, hosts.local_host().repos()
        on_node = await self._on_node(body, name, doc, here, roots) if check else None
        mine = await self._team_mine(name, doc)
        repo = str(((doc.get("teams") or {}).get(name) or {}).get("repo") or "").strip()
        if mine and (words := await self._homes_held_why(repo)):  # type: ignore[attr-defined]
            raise RpcError(f"{name} was not switched to {want}: {words}")  # held back: no write (§4.4c)
        try:
            keys = await asyncio.to_thread(
                body.switch_push,
                team=name,
                flow=want,
                doc=doc,
                rows=rows,
                here=here,
                roots=roots,
                check=check,
                on_node=on_node,
                mine=mine,
            )
        except Exception as e:  # noqa: BLE001 — a refused push, an unread branch or a flow it cannot run refuse alike
            raise RpcError(f"{name} was not switched to {want}: {e}") from None
        now = settings_mod.load()
        before = copy.deepcopy(now)
        try:
            words = teamstore.switch(now, name, want, teamstore.version(now, name), keys)
        except teamstore.TeamError as e:
            raise RpcError(f"{name} was not switched to {want}: {e}") from None
        await self._team_store_saved(before, now)
        self._mark_switching(name, None)
        await self._push_changes()
        log.info("team %s switched to flow %s", name, want)
        return words

    async def _finish_switches(self) -> None:
        """A home that restarts with a switch recorded finishes it (§4.9d): the push again where the copy is not yet
        the new flow's, then the key. A team gone, one already on the flow, or a switch that cannot be finished has its
        mark cleared, said in the log; nothing is inferred from a copy that merely differs."""
        for name, rec in sorted((self._host_rec.get("teams") or {}).items()):
            want = rec.get("switching") if isinstance(rec, dict) else None
            if not want:
                continue
            doc = settings_mod.load()
            entry = (doc.get("teams") or {}).get(name) if isinstance(doc.get("teams"), dict) else None
            try:
                if not teamstore.switched(doc, name) or not isinstance(entry, dict):
                    log.warning("team %s's switch to %s was not finished: the team is gone", name, want)
                elif entry.get("flow") == want:
                    pass  # the key was written before the restart; only the mark is left
                else:
                    await self._switch_finish(name, str(want), doc, {}, check=False)
                    continue
            except RpcError as e:
                log.warning("team %s's switch was not finished at the restart: %s", name, e)
            except Exception:  # noqa: BLE001 — one team's unfinished switch never stops the home's start
                log.exception("team %s's switch to %s could not be finished", name, want)
            with contextlib.suppress(OSError):
                self._mark_switching(name, None)

    async def _builtins_write(self, edit: Callable[[dict[str, Any]], str]) -> dict[str, Any]:
        """One write of the Built-in seats page (§4.9d, TD-2066): the store's refusal in the person's words, then the
        team store's tail. Nothing awaits between the load and the save."""
        doc = settings_mod.load()
        before = copy.deepcopy(doc)
        try:
            words = edit(doc)
        except teamstore.TeamError as e:
            raise RpcError(str(e)) from None
        await self._team_store_saved(before, doc)
        return {"change": words, "version": builtinstore.version(doc)}

    async def rpc_builtins_new(self, name: str = "", label: Any = None, caller: Any = None) -> dict[str, Any]:
        """**+ New set** (§4.9d, §4.5a): a person's own act, refused before the cut-over; `default`'s models and an
        empty list."""
        agent_common.person_only(caller, "make a built-in set", BUILTINS_SECTION, self._graph())
        got = await self._builtins_write(lambda doc: builtinstore.new(doc, str(name or ""), label))
        return {"set": name, **got}

    async def rpc_builtins_set(
        self,
        set: str = "",  # noqa: A002 — the call's word in §4.9d
        label: Any = None,
        models: Any = None,
        logins: Any = None,
        version: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """A set's label, models or login list, one per call (§4.9d, §4.5a): a person's own act, version-checked. The
        client sends no parameter that is None, and an empty label clears the label."""
        agent_common.person_only(caller, "change a built-in set", BUILTINS_SECTION, self._graph())
        given = {"label": label, "models": models, "logins": logins}
        change = {k: v for k, v in given.items() if v is not None}
        got = await self._builtins_write(lambda doc: builtinstore.apply(doc, str(set or ""), change, version))
        return {"set": set, **got}

    async def rpc_builtins_delete(
        self,
        set: str = "",  # noqa: A002 — the call's word in §4.9d
        version: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """**Delete `<set>`** (§4.9d, §4.5a): refused for `default` and for a set a repo names, naming the repos."""
        agent_common.person_only(caller, "delete a built-in set", BUILTINS_SECTION, self._graph())
        got = await self._builtins_write(lambda doc: builtinstore.delete(doc, str(set or ""), version))
        return {"set": set, **got}

    async def rpc_repo_builtins(
        self,
        repo: str = "",
        set: str = "",  # noqa: A002 — the call's word in §4.9d
        version: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """A repo's pick of its built-in set (§4.9d, §4.5a): a person's own act on a registered repo, at a version."""
        agent_common.person_only(caller, "pick a repo's built-in set", BUILTINS_SECTION, self._graph())
        name = str(repo or "")
        if name not in {Path(r).expanduser().name for r in hosts.local_host().repos()}:
            raise RpcError(f"{name!r} is not a registered checkout here")
        got = await self._builtins_write(lambda doc: builtinstore.pick(doc, name, str(set or ""), version))
        return {"repo": name, "set": set, **got}

    async def rpc_repo_about(self, repo: str = "", about: str = "", caller: Any = None) -> dict[str, Any]:
        """The Repo page's **✎** (§4.5a *Repo page*, §4.9f *The accounts*, TD-3634): the person's own line on a
        registered repo, `repos.<repo>.about`; an empty one gives the repo's own back. A person's own act."""
        agent_common.person_only(caller, "change a repo's description", "§4.9f *The accounts*", self._graph())
        name = str(repo or "")
        roots = {Path(r).expanduser().name: r for r in hosts.local_host().repos()}
        if name not in roots:
            raise RpcError(f"{name!r} is not a registered checkout here")
        line = " ".join(str(about or "").split())
        if len(line) > settings_mod.ABOUT_MAX:
            raise RpcError(f"a description is at most {settings_mod.ABOUT_MAX} characters, and this is {len(line)}")
        if settings_mod.settings_file().exists() and settings_mod.read() is None:
            raise RpcError("settings.yml cannot be read, so nothing is written over it (design §5)")
        doc = settings_mod.load()
        before = copy.deepcopy(doc)
        doc["repos"] = settings_mod.merge(doc.get("repos"), {name: {"about": line or None}})
        if not doc["repos"]:
            doc.pop("repos")
        if doc != before:
            await self._team_store_saved(before, doc)
            for root, reading in list(self._repos.items()):
                if reading.get("name") == name:
                    self._repos.bump(root)
                    await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})
        return {"repo": name, "about": line}

    async def rpc_builtins_show(
        self,
        set: str = "",  # noqa: A002
        fresh: bool = False,
        caller: Any = None,
    ) -> dict[str, Any]:
        """`ao builtins show [<set>]` and the page's read (§4.9d): the home's reading of its own logins, and of each
        node's last report for the nodes a set is read on (TD-2769), no team's reserve added; the body is
        `shiftlead.team_show`. It carries the home's `tools` read, and in `node_tools` each report of this set's nodes,
        which the page's login and model lists are built from, so a page opened at a node lists the home's. `fresh`, the
        home's launch on this host (`stage_start.on_login`): the logins read as a pick reads them (`_tools_fresh`, §4.2b
        *A launch's pick reads the logins*, TD-2734); without it the kept read."""
        doc = settings_mod.load()
        here = hosts.local_host().name
        own = await self._host_logins(None, doc, fresh=fresh)
        wanted = {n for s in builtinstore.sets(doc) for n in builtinstore.set_nodes(doc, s, here)}
        nodes = {n: await self._host_logins(n, doc) for n in sorted(wanted)}
        try:
            view = await asyncio.to_thread(
                home_call(TEAM).builtins_view,
                name=str(set or builtinstore.DEFAULT),
                doc=doc,
                rows=own.rows,
                roots=hosts.local_host().repos(),
                set_marks=self._set_marks(),
                nodes=nodes,
                here=here,
                own=own,
            )
            reports = {n: nodes[n].read for n in view["nodes"] if nodes[n].held}
            return {**view, "tools": own.read, "node_tools": reports}
        except ValueError as e:  # a set of no such name
            raise RpcError(str(e)) from None

    def _team_head(self, team: str, doc: dict[str, Any] | None = None) -> dict[str, Any]:
        """A team's head (§4.9d *The page*): running with its live count, else wound down or stopped, `by` saying who
        stopped it (`person`, `until`, `other`). After the cut-over a switched team's is read off its started mark and
        nothing else (*Started is a mark the home keeps*): running while started, else stopped with `by` the mark's
        `stopped.by` (none for a team never started) and `finishing`, its unattended sessions still live while they
        end (a person's own session with the badge is not the team's work, and a seat is counted against no team)."""
        records = [r for r in self._graph().values() if r.team == team]
        if doc is not None and teamstore.cut_over(doc) and teamstore.switched(doc, team):
            live = sum(  # a seat, built-in or not, is counted against no team's numbers (§4.9d *Sessions at once*)
                r.unattended and is_live(r) and r.seat is None and not r.builtin for r in records
            )
            marks = self._host_rec.get("teams")
            if teamstore.started(marks, team):
                return {"word": "running", "sessions": live, "by": None}
            stopped = ((marks or {}).get(team) or {}).get("stopped")
            by = stopped.get("by") if isinstance(stopped, dict) else None
            return {"word": "stopped", "sessions": live, "by": by, **({"finishing": live} if live else {})}
        live = sum(r.state not in work_mod.DEAD for r in work_mod.crew(records))
        wound = work_mod.team_wound_down(records) is not None
        stopped = None if wound else work_mod.team_stopped(records)
        word = "running" if live else "wound down" if wound else "stopped"
        return {"word": word, "sessions": live, "by": (stopped or {}).get("by")}

    def _projected(self, accounts: dict[str, Any], doc: dict[str, Any], now: datetime) -> dict[str, Any]:
        """The `gate` reply's accounts with every window as the gate would read it at a launch (`usage.project`): the
        reply projects only an account with a live unattended session, and a stopped team's usually has none. A
        metered row is spend, which does not age (`_gate_windows`), so it is left as it is and takes no mark from a
        subscription window of the same label."""
        max_age = settings_mod.max_age(doc)
        out: dict[str, Any] = {}
        for key, entry in accounts.items():
            names = entry.get("profiles") or []
            reading = self._usage_acct.get(key) or next((self._usage[p] for p in names if p in self._usage), None)
            read = usage_mod.project((reading or {}).get("windows"), now, max_age, (reading or {}).get("fetched"))
            seen = {str(w.get("label")): w for w in read or ()}
            marks = ("pct", "unknown", "projected", "age")
            rows = [
                r
                if r.get("metered")
                else {**r, **{k: seen[str(r.get("label"))][k] for k in marks if k in seen.get(str(r.get("label")), {})}}
                for r in entry.get("windows") or ()
            ]
            out[key] = {**entry, "windows": rows}
        return out

    async def _pick_here(self, order: list[str], model: str, team: str = "") -> str:
        """The login a create given a list and a model but no login runs on (§4.9e *A team on a node*, TD-2068): the
        first usable login of `order` on this host that offers `model`, by the same pick the home makes, `team`'s
        reserve added where this host's settings hold one. Refused, before anything is made, as *no login usable*
        (only unusable logins offer it, or a usable one's model table was not read: the caller waits, TD-2582) or as
        *no login offers <model>* (the caller cannot run it); the caller reads which from the words."""
        doc = settings_mod.load()
        read, gate = await self._tools_fresh(), await self.rpc_gate()  # a pick's read (§4.2b, TD-2734)
        now = datetime.now(UTC)
        extra = settings_mod.team_extra(doc, team) if team else 0
        rows = teamstore.login_rows(read, self._projected(gate["accounts"], doc, now), extra, now)
        got = teamstore.pick(order, model, rows)
        if got["state"] == "usable" and got.get("login"):
            return str(got["login"])
        if got["state"] == "waits":
            raise RpcError(f"{teamstore.NO_LOGIN_USABLE} on {self.host} for {model}: {got['why']} (design §4.9e)")
        if unread := teamstore.models_unread(order, rows):
            why = "; ".join(f"{lk}: its models are not read" for lk in unread)
            raise RpcError(f"{teamstore.NO_LOGIN_USABLE} on {self.host} for {model}: {why} (design §4.9e)")
        raise RpcError(f"{teamstore.NO_LOGIN_OFFERS} {model} on {self.host} (design §4.9e)")

    async def rpc_team_show(
        self, team: str = "", entries: bool = True, fresh: bool = False, caller: Any = None
    ) -> dict[str, Any]:
        """`ao team show <team>` (design §4.9d *Controls and verbs*, TD-2060): what the team page shows, read only. The
        logins are this host's `tools` read, or for a team on a node that node's last report (§4.9d *A team on a node*,
        TD-2769), with the team's reserve added; the body is `shiftlead.team_show`.
        `entries=False` leaves out the stage records, for `ao org`, which wants only *cannot run*. `fresh`, the home's
        launch on this host (`stage_start.on_login`): the logins read as a pick reads them (`_tools_fresh`, §4.2b *A
        launch's pick reads the logins*, TD-2734); without it the kept read."""
        name = str(team or "")
        doc = settings_mod.load()
        node = self._team_node(doc, name) if teamstore.switched(doc, name) else None
        got = await self._host_logins(node, doc, settings_mod.team_extra(doc, name), fresh=fresh)
        repo = str(((doc.get("teams") or {}).get(name) or {}).get("repo") or "").strip()
        switched = teamstore.switched(doc, name)
        # why this home's **Start** is refused, in the words its press answers with (§4.4c *Start is refused*)
        started = teamstore.started(self._host_rec.get("teams"), name)
        mine, refused = self._homes_page(name, repo, started) if switched else (True, None)  # type: ignore[attr-defined]
        reply = await asyncio.to_thread(
            home_call(TEAM).call,
            team=name,
            mine=mine,
            homes_read=self._homes_predicate(repo),  # type: ignore[attr-defined] — which home runs an audit (§4.4c)
            doc=doc,
            rows=got.rows,
            node=got if node else None,
            own=None if node else got,
            elsewhere=await self._logins_elsewhere(node),
            # what says whether another team's `list:` audit run still holds (§4.9d *The page*, TD-4101)
            marks=dict(self._host_rec.get("teams") or {}),
            graph=dict(self._graph()),  # type: ignore[attr-defined]
            snapshotted=frozenset(self._intent_sent),  # type: ignore[attr-defined]
            head=self._team_head(name, doc),
            entries=entries,
            here=hosts.local_host().name,
            roots=hosts.local_host().repos(),
            node_mark=((self._host_rec.get("teams") or {}).get(name) or {}).get("node_cannot_run"),
            set_marks=self._set_marks(),
            # the home's reading of the team's repo, by its name: the head's unserved line (§4.9d, TD-2936)
            unserved=seams_mod.unserved(
                seams_mod.reading_named(self._repos, repo)  # type: ignore[attr-defined]
            ),
        )
        return {**reply, "start_refused": refused} if refused else reply

    async def rpc_repo_size(self, repo: str = "", caller: Any = None) -> dict[str, Any]:
        """The newest figures of a repo's code size that an audit's record holds, for the Repo page's size line
        (design §4.5 screen 11 *The size line*, TD-3676): read only, the body `shiftlead.team_show`."""
        return await asyncio.to_thread(
            home_call(TEAM).repo_size, repo=str(repo or ""), roots=hosts.local_host().repos()
        )

    async def rpc_team_node_cannot(  # noqa: C901 — TD-3719
        self,
        team: str = "",
        model: str = "",
        logins: Any = None,
        flow: str = "",
        clear: bool = False,
        caller: Any = None,
    ) -> dict[str, Any]:
        """A node reported that no login of a team's list offers `model` (§4.9d *A team on a node*, §4.9e, TD-2068):
        the home marks the team *cannot run*, naming the model, on its host record beside its started mark, with the
        list and the flow it was read against; `team_show` reads it while both are unchanged (`node_cannot_run`). The
        home's stage pass's own call: refused at a node, from a session, before the cut-over and for a team not
        switched. With `clear`, the node took a launch on `model`: a mark naming that model is removed, and the page
        and no launch reads it (TD-2582); one naming another model is left."""
        rule = "(design §4.9d A team on a node)"
        if self.mode != "home":
            raise RpcError(f"{self.host} is a node of {self.home}: team_node_cannot is the home's {rule}")
        if not mail.is_person(caller):
            raise RpcError(f"team_node_cannot is the home's own call, never a session's {rule}")
        name = str(team or "")
        doc = settings_mod.load()
        if not teamstore.cut_over(doc) or not teamstore.switched(doc, name):
            raise RpcError(f"no switched team {name!r} {rule}")
        if not isinstance(model, str) or not model.strip():
            raise RpcError(f"team_node_cannot names the model no login offers {rule}")
        teams = self._host_rec.setdefault("teams", {})
        if clear:
            held = (teams.get(name) or {}).get("node_cannot_run")
            if not isinstance(held, dict) or held.get("model") != model:
                return {"team": name, "cleared": False}
            before = copy.deepcopy(teams.get(name))
            del teams[name]["node_cannot_run"]
            try:
                self.host_store.save(self._host_rec)
            except OSError:
                teams[name] = before
                raise
            log.info("team %s: its node took a launch on %s, so its cannot-run mark is removed", name, model)
            return {"team": name, "cleared": True}
        if not isinstance(logins, list) or not all(isinstance(x, str) for x in logins):
            raise RpcError(f"team_node_cannot takes the list it was read against, as login keys {rule}")
        mark = {"model": model, "logins": list(logins), "flow": str(flow or ""), "at": now_iso()}
        before = copy.deepcopy(teams.get(name))
        teams.setdefault(name, {})["node_cannot_run"] = mark
        try:
            self.host_store.save(self._host_rec)
        except OSError:  # the record in memory is put back, so it never says what the file does not
            if before is None:
                teams.pop(name, None)
            else:
                teams[name] = before
            raise
        log.info("team %s cannot run on its node: no login of its list offers %s", name, model)
        return {"team": name, **mark}

    async def rpc_builtins_node_cannot(  # noqa: C901 — TD-3719
        self,
        set: str = "",  # noqa: A002
        seat: str = "",
        host: str = "",
        model: str = "",
        logins: Any = None,
        clear: bool = False,
        caller: Any = None,
    ) -> dict[str, Any]:
        """A node reported that no login of a built-in set's list offers a seat's `model` (§4.9d *Where a seat's
        session launches*, §4.9e *A team on a node*, TD-2068): the home marks the set *cannot run* that seat on that
        node, on its host record's `builtins` entry, with the list it was read against; `builtins_show` reads it while
        the list and the seat's model are unchanged. The home's stage pass's own call: refused at a node, from a
        session, before the cut-over, and for a set or a seat of no such name. With `clear`, the node took a launch of
        the seat on `model`: that node's mark for the seat is removed where it names that model (TD-2582)."""
        rule = "(design §4.9d Where a seat's session launches)"
        if self.mode != "home":
            raise RpcError(f"{self.host} is a node of {self.home}: builtins_node_cannot is the home's {rule}")
        if not mail.is_person(caller):
            raise RpcError(f"builtins_node_cannot is the home's own call, never a session's {rule}")
        name, key, where = str(set or ""), str(seat or ""), str(host or "")
        doc = settings_mod.load()
        if not teamstore.cut_over(doc):
            raise RpcError(f"{teamstore.BEFORE} {rule}")
        if name not in builtinstore.sets(doc):
            raise RpcError(f"no built-in set {name!r} {rule}")
        if key not in builtinstore.SEAT_KEYS:
            raise RpcError(f"{key!r} is not a built-in seat: {', '.join(builtinstore.SEAT_KEYS)} {rule}")
        if not where or where == self.host:
            raise RpcError(f"builtins_node_cannot names the node whose logins offer none {rule}")
        if not isinstance(model, str) or not model.strip():
            raise RpcError(f"builtins_node_cannot names the model no login offers {rule}")
        sets_rec = self._host_rec.setdefault("builtins", {})
        if clear:
            seat_marks = ((sets_rec.get(name) or {}).get("node_cannot_run") or {}).get(key)
            held = seat_marks.get(where) if isinstance(seat_marks, dict) else None
            if not isinstance(held, dict) or held.get("model") != model:
                return {"set": name, "seat": key, "host": where, "cleared": False}
            before = copy.deepcopy(sets_rec.get(name))
            del seat_marks[where]
            try:
                self.host_store.save(self._host_rec)
            except OSError:
                sets_rec[name] = before
                raise
            log.info("built-in set %s: %s took a launch of %s on %s, so its mark is removed", name, where, key, model)
            return {"set": name, "seat": key, "host": where, "cleared": True}
        if not isinstance(logins, list) or not all(isinstance(x, str) for x in logins):
            raise RpcError(f"builtins_node_cannot takes the list it was read against, as login keys {rule}")
        mark = {"model": model, "logins": list(logins), "at": now_iso()}
        before = copy.deepcopy(sets_rec.get(name))
        sets_rec.setdefault(name, {}).setdefault("node_cannot_run", {}).setdefault(key, {})[where] = mark
        try:
            self.host_store.save(self._host_rec)
        except OSError:  # the record in memory is put back, so it never says what the file does not
            if before is None:
                sets_rec.pop(name, None)
            else:
                sets_rec[name] = before
            raise
        log.info("built-in set %s cannot run %s on %s: no login of its list offers %s", name, key, where, model)
        return {"set": name, "seat": key, "host": where, **mark}

    async def _rekey_teams(self, flow: str, renames: dict[str, str]) -> None:
        """A flow save's renamed stages, carried to the numbers of each team on that flow (§4.9d, TD-2060)."""
        if not renames:
            return
        doc = settings_mod.load()
        before = copy.deepcopy(doc)
        if teamstore.rekey(doc, flow, renames):
            await self._team_store_saved(before, doc)

    async def rpc_set_reach(self, reach: Any = None, caller: Any = None) -> dict[str, Any]:
        """`ao connect`'s write (design §4.7, §5 `reach:`, §4.5b *The setting*, TD-648): the one RPC that
        writes `settings.yml`'s `reach:` key — `set_settings` refuses it — `reach` the whole mapping, or
        None to remove it. Its shape is checked before anything is written: a known route, an `https`
        URL, a non-empty `allow`, and `team` and `aud` for `cloudflare`. **A person's own**, refused to a
        session as `set_settings` is, and the home's alone (`modes.HOME_EDITS`). Answers `{reach,
        before}`, `before` what the file held, which `ao connect` restores when its probe fails. The UI's
        route port reads the file itself; linked nodes are sent it, as after `set_settings`."""
        agent_common.person_only(caller, "change the route", "§4.7 ao connect", self._graph())
        doc = settings_mod.load()
        before_doc = copy.deepcopy(doc)
        before = doc.get("reach")
        if reach is None:
            doc.pop("reach", None)
        else:
            try:
                parsed = settings_mod.parse_reach(reach)
            except ValueError as e:
                raise RpcError(f"set_reach: {e}") from None
            if not parsed["allow"]:
                raise RpcError("set_reach: reach.allow names at least one login (design §4.5b)")
            if parsed["route"] == "cloudflare" and not ("team" in parsed and "aud" in parsed):
                raise RpcError("set_reach: a cloudflare route needs team and aud (design §4.5b)")
            doc["reach"] = parsed
        if doc.get("reach") == before:  # nothing changed: no write, no push to the nodes, no commit
            return {"reach": before, "before": before}
        settings_mod.save(doc)
        log.info("settings.yml: reach %s", "removed" if reach is None else f"set to {doc['reach']['route']}")
        await self._push_settings()
        task = asyncio.create_task(self._commit_defs(settings_message(before_doc, doc), ("settings.yml",)))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return {"reach": doc.get("reach"), "before": before}

    @staticmethod
    def _sweep_change(current: Any, sweep: Any) -> dict[str, Any]:
        """`set_settings`'s `sweep` half: `{on?, every?, profile?}` laid over what the file holds, a field
        set to None cleared, each checked by `parse_sweep` before anything is written."""
        if not isinstance(sweep, dict) or not sweep:
            raise RpcError("set_settings: sweep is {on, every, profile} (design §5 settings.yml)")
        if unknown := sorted(set(map(str, sweep)) - set(settings_mod.SWEEP_KEYS)):
            raise RpcError(f"sweep: unknown key {', '.join(unknown)} (known: {', '.join(settings_mod.SWEEP_KEYS)})")
        try:
            parsed = settings_mod.parse_sweep({k: v for k, v in sweep.items() if v is not None})
        except ValueError as e:
            raise RpcError(str(e)) from None
        kept = {k: v for k, v in (current if isinstance(current, dict) else {}).items() if k in settings_mod.SWEEP_KEYS}
        for k, v in sweep.items():
            if v is None:
                kept.pop(k, None)
        return {**kept, **parsed}

    @staticmethod
    def _scale_change(current: Any, change: Any) -> dict[str, Any]:
        """`scale` with `change` laid over it: `{suites: {<host>: n | None}}`, a None clearing that host's number."""
        if not isinstance(change, dict) or not change:
            raise RpcError("set_settings: scale is {suites: {<host>: n | null}} (design §5 settings.yml)")
        if unknown := sorted(set(map(str, change)) - {"suites"}):
            raise RpcError(
                f"scale: {', '.join(unknown)} is not written here — scale.live by hand, scale.migrated by the home; "
                "set_settings writes scale.suites (design §5)"
            )
        raw = change["suites"]
        if not isinstance(raw, dict) or not raw:
            raise RpcError("scale.suites is {<host>: n | null} (design §5 settings.yml)")
        kept = dict(current) if isinstance(current, dict) else {}
        per = dict(kept["suites"]) if isinstance(kept.get("suites"), dict) else {}
        for host, n in raw.items():
            if n is None:
                per.pop(str(host), None)
                continue
            try:
                settings_mod.parse_scale({"suites": {host: n}})
            except ValueError as e:
                raise RpcError(str(e)) from None
            per[str(host)] = n
        if per:
            kept["suites"] = per
        else:
            kept.pop("suites", None)
        return kept

    @staticmethod
    def _director_change(current: Any, director: Any) -> dict[str, Any]:
        """`set_settings`' `director` half (§5 `director:`, TD-662, TD-1934): `{level?, groom?, work?, watch?}` laid
        over what the file holds, a field set to None cleared, each checked by `parse_director` before anything is
        written. A key the file holds that this build does not set (another build's, §5) is kept as written."""
        if not isinstance(director, dict) or not director:
            raise RpcError(
                "set_settings: director is {level, groom, work, watch, delegate, merge_paths, review, digest_at} "
                "(design §5 settings.yml)"
            )
        if unknown := sorted(set(map(str, director)) - set(settings_mod.DIRECTOR_KEYS)):
            known = ", ".join(settings_mod.DIRECTOR_KEYS)
            raise RpcError(f"director: unknown key {', '.join(unknown)} (known: {known})")
        try:
            parsed = settings_mod.parse_director({k: v for k, v in director.items() if v is not None})
        except ValueError as e:
            raise RpcError(str(e)) from None
        kept = dict(current) if isinstance(current, dict) else {}
        for k, v in director.items():
            if v is None:
                kept.pop(k, None)
        return {**kept, **parsed}

    async def rpc_director_brief(
        self,
        prompt: str = "",
        prompt_from: dict[str, Any] | None = None,
        launch: dict[str, Any] | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """**Brief me** (`ao director brief`, the Director card's button; design §4.9b *Brief me*, §4.7, TD-1938): the
        person's own interactive session, `director-brief`, in `director_work.brief_dir()` (never the seat's
        directory), with `prompt` — `brief_me.md` filled with the director's brief and preferences, which the caller
        composes, `prompt_from` kept for its replay. A person's own, refused to a session as `set_settings` is, and
        refused while `director.work` is off (the button is drawn only while it is on). Its launch is the director
        seat's: its logins and model where it has them (§4.9e), else its tool and profile; where no seat record is there
        yet, `launch` — the same fields as `org.yml`'s director names them, which the caller reads — and with neither
        it is refused, since this code names no tool (§4.3). Started by the person's
        press, so its record is `by_person` and its note to the seat passes §4.10's own edge. A live Brief me already
        in the directory is answered as it is, `existing: true`, since one directory holds one session (§9 invariant
        2). Returns the record, as `create` does."""
        agent_common.person_only(caller, "start a Brief me", "§4.9b *Brief me*", self._graph())
        if not settings_mod.director_works(settings_mod.load()):
            raise RpcError(director_work.WORK_OFF)
        if not isinstance(prompt, str) or not prompt.strip():
            raise RpcError("director_brief: give the filled brief_me.md as prompt (design §4.9b *Brief me*)")
        where = director_work.brief_dir()
        graph = self._graph()
        here = next(
            (r for r in graph.values() if Path(r.dir).expanduser() == where and not is_ended(r) and r.by_person),
            None,
        )
        if here is not None:
            return {**here.view(), "existing": True}
        seats = [r for r in graph.values() if director_work.director_seat(r) and not r.superseded_by]
        seat = max(seats, key=lambda r: r.created, default=None)
        if seat is not None and seat.login_list and seat.seat_model:
            launch = {"adapter": seat.adapter, "login_list": list(seat.login_list), "seat_model": seat.seat_model}
        elif seat is not None:
            launch = {"adapter": seat.adapter, "profile": seat.profile}
        else:
            launch = {k: v for k, v in (launch or {}).items() if k in BRIEF_LAUNCH_KEYS and v}
            if not isinstance(launch.get("adapter"), str):
                raise RpcError(
                    "director_brief: no director seat record and no launch to start Brief me on — give its tool, "
                    "and its profile or its logins and model, as org.yml's director names them "
                    "(design §4.9b *Brief me*)"
                )
        where.mkdir(parents=True, exist_ok=True)
        got: dict[str, Any] = await self.rpc_create(  # type: ignore[attr-defined]
            name=director_work.BRIEF_NAME,
            dir=str(where),
            kind="interactive",
            unattended=False,
            prompt=prompt,
            prompt_from=prompt_from if isinstance(prompt_from, dict) else None,
            caller=caller,
            **launch,
        )
        return got

    async def rpc_sweep_switch(self) -> dict[str, Any]:
        """The sweep switch as `ao team start` reads it (design §4.9b *The sweep*, TD-1091): `{on, every,
        profile?, off: [<repo>…]}` from `settings.yml` and nothing else of it, none of it secret. **Open to
        every caller**, the person and a session alike — a session runs `ao team start` (§4.9), where
        `settings` is the person's own read — and served at a node from its replica (§4.4a)."""
        return settings_mod.sweep(settings_mod.load())

    @staticmethod
    def _notify_change(current: Any, notify: Any) -> dict[str, Any]:  # noqa: C901 — TD-3719
        """`set_settings`'s `notify` half: `{telegram: {on?, secrets?, link?} | None, push: {on?, telegram?,
        secrets?} | None}` laid over what the file holds, each field checked, a None clearing it; Telegram
        refused when it is switched on with no secrets to send with (§4.10, TD-319, TD-1302)."""
        if not isinstance(notify, dict) or not notify:
            raise RpcError(
                "set_settings: notify is {telegram: {on, secrets, link}, push: {on, telegram, secrets}} "
                "(design §5 settings.yml)"
            )
        if unknown := sorted(set(map(str, notify)) - set(settings_mod.NOTIFY_KEYS)):
            raise RpcError(f"notify: unknown key {', '.join(unknown)} (known: {', '.join(settings_mod.NOTIFY_KEYS)})")
        kept = dict(current) if isinstance(current, dict) else {}
        parts = (("telegram", settings_mod.TELEGRAM_KEYS, settings_mod.parse_telegram),
                 ("push", settings_mod.PUSH_KEYS, settings_mod.parse_push))  # fmt: skip
        for name, known_keys, parse in parts:
            if name not in notify:
                continue
            fields = notify[name]
            if fields is None:
                kept.pop(name, None)
                continue
            if not isinstance(fields, dict):
                raise RpcError(f"notify.{name}: a mapping of {', '.join(known_keys)}, or null to remove it")
            if unknown := sorted(set(map(str, fields)) - set(known_keys)):
                raise RpcError(f"notify.{name}: unknown key {', '.join(unknown)} (known: {', '.join(known_keys)})")
            try:
                parsed = parse({k: v for k, v in fields.items() if v is not None})
            except ValueError as e:
                raise RpcError(f"notify.{e}") from None
            got = settings_mod.notify({"notify": kept}).get(name, {})
            got = {**{k: v for k, v in got.items() if fields.get(k, ...) is not None}, **parsed}
            if name == "telegram" and got.get("on") and not got.get("secrets"):
                raise RpcError(
                    "notify.telegram.secrets: switching Telegram on needs the Doppler project/config that holds "
                    "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (design §4.10)"
                )
            if got:
                kept[name] = got
            else:
                kept.pop(name, None)
        return kept

    async def rpc_commit_defs(self, message: str = "", caller: Any = None) -> dict[str, Any]:
        """Commit the home's definition files with the act's words (design §4.9 *What is left at the
        home has a history*, TD-229 slice 5): a client calls it after it wrote `org.yml` itself —
        **Members…**'s `edit_members` — as `org: ao-grind +grinder-ao-3`. A person's own, and the
        home's alone (`modes.HOME_EDITS`). `{committed}`: false when nothing changed, the home is no
        work tree, or git failed (logged; the write it follows stands)."""
        agent_common.person_only(caller, "commit the definitions", "§4.9", self._graph())
        if self.mode != "home":
            raise RpcError("commit_defs runs at the home (design §4.9): this host is a node")
        message = " ".join(str(message or "").split())
        if not message:
            raise RpcError("commit_defs needs the act's words as its message")
        return {"committed": await self._commit_defs(message[:200])}

    async def _commit_defs(self, message: str, files: tuple[str, ...] = defs.DEFINITIONS) -> bool:
        """The home's one committer (§4.9): at the home only, one git at a time, in a thread; never
        raises, since the write it follows has already happened."""
        if self.mode != "home":
            return False  # a node's replica of `settings.yml` is not tracked
        try:
            async with self._defs_lock:
                return await asyncio.to_thread(defs.commit, message, files=files)
        except Exception:  # noqa: BLE001 — a history that fails is a log line, never the write's failure
            log.exception("committing the home's definitions failed")
            return False

    def _reserves_change(self, doc: dict[str, Any], prof: str, reserves: Any, account: Any = None) -> dict[str, Any]:  # noqa: C901 — TD-3719
        """`set_settings`'s usage-gate half, laid onto `doc` in place (the caller writes the file): the
        reserves of `account`, or of the account `prof` runs under (§6 *A reserve is the account's*,
        TD-1581). Its billing, prices and labels are its profiles' (`_account_on`), one billing (§4.2a);
        an account whose profiles disagree, or whose name holds a `:` (*Names*), is refused."""
        if not isinstance(reserves, dict) or not reserves:
            raise RpcError("set_settings needs reserves: {label: percent | {per_day: N} | null}")
        if account is not None:
            if prof:
                raise RpcError("set_settings takes a profile or an account for its reserves, not both")
            key = str(account).strip()
            if not settings_mod.account_key(key) or not all(key.split(":", 1)):
                raise RpcError(
                    f"account {key!r} is not a usage key: <adapter>:<account>, as `ao gate` names it "
                    "(design §6 Usage gate)"
                )
            who = f"account {key}"
        else:
            key = self._account_key(prof)
            if key is None:
                raise RpcError(
                    f"profile {prof or '(default)'} is named by no adapter here and runs no session, so its "
                    "account is not known: a reserve is the account's (design §6 Usage gate)"
                )
            who = f"profile {prof or '(default)'}"
        if ":" in key.split(":", 1)[1]:
            raise RpcError(
                f"{who}: the account part of {key} holds a ':', so its key does not split into adapter and "
                "account: rename the account in profiles.yml (its `account`, else the profile's name; a '.' is "
                "allowed) (design §6 Usage gate, Names)"
            )
        on = self._account_on(key)
        if account is None and prof not in on and (prof or not on):  # "" is the default, listed by its name
            on[prof] = "metered" if self._billing_of(prof) is not None else "subscription"
        # an account only a node's report names has no profile here: its billing and prices are the report's (§4.2b)
        told = None if on else self._node_accounts().get(key)
        if len(set(on.values())) > 1:
            each = ", ".join(f"{p or '(default)'} {b}" for p, b in sorted(on.items()))
            raise RpcError(
                f"{key}'s profiles disagree on billing ({each}): an account has one billing, so its reserve is "
                "refused until profiles.yml agrees (design §4.2a, §6 Usage gate)"
            )
        # a reserve the file holds can always be cleared, its account known or not: the `gate` reply lists it for that
        gate = doc.get("usage_gate") if isinstance(doc.get("usage_gate"), dict) else {}
        clears = key in gate and all(v is None for v in reserves.values())
        if not on and told is None and key not in self._usage_acct and not clears:
            raise RpcError(
                f"account {key} is one this home has not seen: no profile here names it and no node has "
                "reported under it (design §6 Usage gate)"
            )
        names = sorted(on)
        if (set(on.values()) or {told and told["billing"]}) == {"metered"}:
            # the account's prices are its profiles', pooled, on either path (§6 *One billing*)
            bills = [b for p in dict.fromkeys([prof, *names]) if (b := self._billing_of(p)) is not None]
            prices = next((b.get("prices") for b in bills if b.get("prices")), None) or (told or {}).get("prices") or {}
            rows_of = prof if account is None else (names or [None])[0]  # whose reading the rows read
            out = self._amounts_change(doc, rows_of, key, reserves, prices, who)
            return out | {"profile": prof, "profiles": names}
        reading = self._usage_acct.get(key) or next((self._usage[p] for p in [prof, *names] if p in self._usage), {})
        windows = reading.get("windows")
        reported = [str(w.get("label")) for w in windows or []]
        # a value on a label the reading does not report is refused; a clear (`None`) is taken on any label, so a
        # reserve left on a window the account stopped reporting can be removed (§4.7 `ao gate`, TD-1680)
        setting = {str(k) for k, v in reserves.items() if v is not None}
        if windows is not None and (unknown := sorted(setting - set(reported))):
            raise RpcError(
                f"{who} reports no window {', '.join(unknown)}: its windows are {', '.join(reported) or 'none'} "
                "— a clear is taken on any label (design §4.7)"
            )
        parsed: dict[str, Any] = {}
        for label, value in reserves.items():
            if isinstance(value, str):
                raise RpcError(
                    f"{label}: {who} is billed by subscription, so its reserve is a percent "
                    f"(30, 10/day), not an amount like {value!r} (design §6 Usage gate)"
                )
            try:
                parsed[str(label)] = None if value is None else settings_mod.parse_reserve(value)
            except ValueError as e:
                raise RpcError(f"{label}: {e}") from None
        self._lay_gate(doc, key, parsed)
        mine = (doc["usage_gate"] or {}).get(key) or {}
        log.info("usage gate for account %s (%s) set to %s", key, who, mine or "no reserves")
        return {
            "profile": prof,
            "account": key,
            **({"account_label": label} if (label := key_labels().get(key)) else {}),
            "profiles": names,
            "reserves": mine,
            "windows": settings_mod.lines(mine, windows, datetime.now(UTC)),
            "unchecked": windows is None,
        }

    def _account_on(self, key: str, known: dict[str, str | None] | None = None) -> dict[str, str]:  # noqa: C901 — TD-3719
        """The profiles on the account `key`, each to its billing (§6 *The profiles on an account*): those
        its adapter's `profiles()` lists on it, those a record here or on a node runs under that resolve to
        it, and those a node's usage or spend call named under it (a node's spend is metered). `known` are the
        profiles' account keys a caller reading several accounts has resolved, and is added to."""
        known = {} if known is None else known
        out: dict[str, str] = {}
        name, account = key.split(":", 1)
        if adapters.has_agent(name):
            try:
                listed = getattr(adapters.get(name), "profiles", None)
                for p in (listed() if listed else None) or ():
                    if isinstance(p, dict) and str(p.get("account") or p.get("name")) == account:
                        out[str(p.get("name"))] = str(p.get("billing") or "subscription")
            except Exception as e:  # noqa: BLE001 — an adapter's list never stops the write
                log.warning("profiles() on %s failed: %s", name, e)
        records = [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]
        # "" is the default profile, which a listed name already counts
        for prof in sorted(
            {r.profile for r in records if adapters.has_agent(r.adapter)} - set(out) - ({""} if out else set())
        ):
            if prof not in known:
                known[prof] = self._account_key(prof)
            if known[prof] == key:
                out[prof] = "metered" if self._is_metered(prof) else "subscription"
        for accts in self._spend_named.values():
            for prof in accts.get(key) or ():
                out.setdefault(prof, "metered")
        for (_node, prof), k in self._usage_remote_keys.items():
            if k == key:
                out.setdefault(prof, "subscription")
        return out

    def _amounts_change(
        self,
        doc: dict[str, Any],
        prof: str | None,
        key: str,
        reserves: dict[str, Any],
        prices: dict[str, Any],
        who: str = "",
    ) -> dict[str, Any]:
        """A metered profile's half (§6 *Usage gate*, TD-151 slice 5): an amount per window of the
        home's three — `$5` where the profile has prices, `2M tok` either way — or None to clear it;
        a percent refused by naming the billing, as is money on a profile with no prices, which would
        make no line."""
        who = who or f"profile {prof or '(default)'}"
        if unknown := sorted(set(map(str, reserves)) - set(spend_mod.LABELS)):
            raise RpcError(
                f"{who} is metered: its windows are {', '.join(spend_mod.LABELS)}, "
                f"not {', '.join(unknown)} (design §4.2a)"
            )
        parsed: dict[str, Any] = {}
        for label, value in reserves.items():
            if value is None:
                parsed[str(label)] = None
                continue
            if not isinstance(value, str):
                raise RpcError(
                    f"{label}: {who} is metered, so its reserve is an amount ($5, 20M tok), "
                    f"not a percent like {value!r} (design §6 Usage gate)"
                )
            try:
                amount = settings_mod.parse_amount(value)
            except ValueError as e:
                raise RpcError(f"{label}: {e}") from None
            if amount["unit"] == "$" and not prices:
                raise RpcError(
                    f"{label}: {who} declares no prices, so its spend is tokens: an amount like 20M tok, "
                    f"not {value!r} (design §4.2a)"
                )
            parsed[str(label)] = value.strip()
        self._lay_gate(doc, key, parsed)
        mine = (doc["usage_gate"] or {}).get(key) or {}
        log.info("usage gate for metered account %s (%s) set to %s", key, who, mine or "no amounts")
        return {
            "profile": prof,
            "account": key,
            **({"account_label": label} if (label := key_labels().get(key)) else {}),
            "reserves": mine,
            "windows": self._amount_rows(prof, mine),
            "metered": True,
        }

    def _amount_rows(self, prof: str | None, mine: dict[str, Any]) -> list[dict[str, Any]]:
        """A metered profile's rows for `gate` and `set_settings`' reply: each window with an amount,
        its amount as written, and the account's spend and `pct` from the last reading — `unread`
        before there is one, or with no profile (None: an account only a
        node's report names). The `pct` is the reading's, made at the amount it last read."""
        windows = {str(w.get("label")): w for w in (self._usage.get(prof) or {}).get("windows") or ()}
        rows = []
        for label in spend_mod.LABELS:
            if label not in mine:
                continue
            w = windows.get(label)
            row: dict[str, Any] = {"label": label, "reserve": mine[label], "metered": True}
            if w is None:
                row["unread"] = True
            else:
                row |= {"spent": w.get("spent"), "pct": w.get("pct"), "resets": w.get("resets")}
            rows.append(row)
        return rows

    def _lay_gate(self, doc: dict[str, Any], key: str, parsed: dict[str, Any]) -> None:
        """`parsed` laid onto `doc`'s `usage_gate.<key>` in place, `key` the account's (TD-1581): None
        clears a window, an account with none left leaves the key."""
        gate = doc.get("usage_gate") if isinstance(doc.get("usage_gate"), dict) else {}
        mine = dict(gate.get(key) or {}) if isinstance(gate.get(key), dict) else {}
        for label, value in parsed.items():
            if value is None:
                mine.pop(label, None)
            else:
                mine[label] = value
        if mine:
            gate[key] = mine
        else:
            gate.pop(key, None)
        doc["usage_gate"] = gate

    async def _migrate_reserves(self) -> None:
        """The reserves moved from profiles to accounts (§6 *A reserve is the account's*, *The migration*,
        TD-1581), the host agent's second write of `settings.yml` outside `set_settings` beside td-max's
        `_migrate_scale`: once per tick, first in the home's part of it, every `usage_gate:` key holding no
        `:` moved by `settings.migrate_reserves`. A tick that finds none does nothing more. The file as it
        stands is committed first, and the move goes on only once it is clean against HEAD, its restore
        point (a failed commit moves nothing this tick: logged once, and after a day of such ticks the
        person told once); a home that is no tree copies it to `settings.yml.before-TD-1581` instead,
        never overwritten. Then one load, edit and save with no wait between, pushed to the nodes and
        committed as a `set_settings` write is, and one `system` note says what moved."""
        if self.mode != "home":
            return
        path = settings_mod.settings_file()
        doc = settings_mod.read() if path.exists() else None
        gate = doc.get("usage_gate") if isinstance(doc, dict) else None
        if not isinstance(gate, dict) or all(settings_mod.account_key(k) for k in gate):
            self._reserves_unclean = None
            return
        names = ["" if k is None else str(k) for k in gate if not settings_mod.account_key(k)]
        accounts, billing = await asyncio.to_thread(self._reserve_accounts, names)
        restore = ""
        if defs.is_tree(path.parent):
            await self._commit_defs("settings.yml before TD-1581's migration", ("settings.yml",))
            if not await asyncio.to_thread(defs.clean, path):
                self._reserves_not_clean()
                return
            head = await asyncio.to_thread(defs.head, path.parent)
            restore = f"restore from the home's commit {head[:12]}" if head else ""
        else:
            copy_path = path.with_name("settings.yml.before-TD-1581")
            if not copy_path.exists():
                await asyncio.to_thread(shutil.copyfile, path, copy_path)
                restore = f"restore from {copy_path}"
            else:
                restore = "restore from this note's values"
        self._reserves_unclean = None
        # one load, edit and save with no await between: a `set_settings` is either read by it or
        # lands after it (§6 *The migration*)
        doc = settings_mod.read()
        if doc is None:
            return
        before = copy.deepcopy(doc)
        said = settings_mod.migrate_reserves(doc, accounts, billing)
        if said is None:
            return
        settings_mod.save(doc)
        log.info("usage reserves moved to their accounts: %s", "; ".join(said))
        await self._push_settings()
        await self._commit_defs(settings_message(before, doc), ("settings.yml",))
        text = "Usage reserves are now per account: " + "; ".join(said) + "."
        self._system_note(PERSON, text + (f" To go back, {restore}." if restore else ""), fold=None)  # a one-off

    def _reserve_accounts(self, names: list[str]) -> tuple[dict[str, str | None], dict[str, set[str]]]:
        """The migration's resolution, in a thread: each profile key to its account key — only the adapter
        the profile names answers (`_account_of`); None where none does — and each such account to the
        billings of the profiles its adapter's `profiles()` lists on it."""
        accounts: dict[str, str | None] = {}
        billing: dict[str, set[str]] = {}
        agents = [n for n in adapters.names() if adapters.has_agent(n)]
        for prof in names:
            accounts[prof] = next(
                (f"{n}:{a}" for n in agents if (a := agent_spend._account_of(n, prof)) is not None), None
            )
        for key in {k for k in accounts.values() if k}:
            name, account = key.split(":", 1)
            try:
                listed = getattr(adapters.get(name), "profiles", None)
                profs = (listed() if listed else None) or []
            except Exception:  # noqa: BLE001 — an adapter's list never stops the tick
                profs = []
            billing[key] = {
                str(p.get("billing") or "subscription")
                for p in profs
                if isinstance(p, dict) and str(p.get("account") or p.get("name")) == account
            }
        return accounts, billing

    def _reserves_not_clean(self) -> None:
        """A pre-commit that left `settings.yml` dirty against HEAD: logged once, the person told once after
        a day of such ticks (the day in memory, from the first, reset by a clean tick or a restart)."""
        now = time.monotonic()
        since, logged, told = self._reserves_unclean or (now, False, False)
        if not logged:
            log.warning(
                "settings.yml is not clean against HEAD after the pre-commit (defs.commit's warning says why): "
                "the reserve migration waits for the next tick"
            )
        if not told and now - since >= 86400:
            self._system_note(
                PERSON,
                "Usage reserves are still per profile: for a day the home could not commit settings.yml as it "
                "stood before moving them to their accounts (the host agent's log says why), so the gate reads "
                "no reserve for those profiles until it can.",
                fold="reserves",
            )
            told = True
        self._reserves_unclean = (since, True, told)

    @staticmethod
    def _person_change(current: Any, change: Any) -> dict[str, Any]:  # noqa: C901 — TD-3719
        """`person:` with `change` laid over it: a key set to None cleared; `terminal`, `inbox`, `attach` and
        `file_link` merged field by field, a field set to None cleared. Validated whole before it is returned."""
        known = settings_mod.PERSON_KEYS
        nested = {
            "terminal": settings_mod.TERMINAL_KEYS,
            "inbox": settings_mod.INBOX_KEYS,
            "attach": settings_mod.ATTACH_KEYS,
            "file_link": settings_mod.FILE_LINK_KEYS,
        }
        if not isinstance(change, dict) or not change:
            raise RpcError(f"set_settings: person is a mapping of {', '.join(known)} (design §5)")
        if unknown := sorted(set(map(str, change)) - set(known)):
            raise RpcError(f"person: unknown key {', '.join(unknown)} (known: {', '.join(known)})")
        for key, keys in nested.items():
            sub = change.get(key)
            if isinstance(sub, dict) and (bad := sorted(set(map(str, sub)) - set(keys))):
                raise RpcError(f"person.{key}: unknown key {', '.join(bad)} (known: {', '.join(keys)})")
        out = dict(current) if isinstance(current, dict) else {}
        for key, value in change.items():
            if value is None:
                out.pop(key, None)
            elif key in nested and isinstance(value, dict):
                sub = dict(out.get(key) or {}) if isinstance(out.get(key), dict) else {}
                for f, v in value.items():
                    if v is None:
                        sub.pop(f, None)
                    else:
                        sub[f] = v
                out[key] = sub
                if not sub:
                    out.pop(key)
            else:
                out[key] = value
        try:
            return settings_mod.parse_person(out)  # as parsed: `07d` is written `7d`
        except ValueError as e:
            raise RpcError(f"person: {e}") from None

    # -- the director's groom pass: a proposal, the person's Accept or Discard, Groom now (§4.9b, TD-663) ----------

    def _director_record(self) -> Session | None:
        """The org's director record at the home (§4.9b *The director seat*): the seat on `prompt` with no `builtin`,
        the newest that is not superseded; None where the org has no director."""
        got = [
            r
            for r in self._graph().values()
            if (r.seat or {}).get("trigger") == "prompt" and not r.builtin and not r.superseded_by
        ]
        return max(got, key=lambda r: str(r.created or ""), default=None)

    def prefs_view(self) -> dict[str, Any]:
        """The groom state for the Inbox row and the Director card (`host`'s `prefs`, §4.5a): the proposal standing
        (`{why, at, by, path}`, its text left in its file), a groom fill since the last pass that proposed nothing
        (`unproposed`, its time), when the last groom pass concluded (`groomed`, never an interview's), the last
        **Groom now**, and how many remembered answers wait for a pass (*3 remembered*)."""
        doc = prefs_groom.read()
        before = prefs_groom.read_before(doc)
        director = self._director_record()
        remembered = (
            sum(1 for e in director.inbox if e.remember and prefs_groom.kept_remembered(e.read_at, before))
            if director is not None
            else 0
        )
        prop = doc.get("proposal")
        fill = doc.get("filled") if isinstance(doc.get("filled"), dict) else {}
        # a groom fill since the last groom pass with no proposal standing: said on the card, so a pass that proposed
        # nothing is seen while it waits to be filled again (§4.9b *Grown and groomed*, review of #5163)
        unproposed = (
            str(fill.get("at") or "")
            if fill.get("at") and not isinstance(prop, dict) and str(fill["at"]) > str(doc.get("groomed") or "")
            else None
        )
        return {
            "proposal": {**prop, "path": str(prefs_groom.proposed_file())} if isinstance(prop, dict) else None,
            "unproposed": unproposed,
            "groomed": doc.get("groomed"),
            "groom_now": doc.get("groom_now"),
            "remembered": remembered,
        }

    def _prefs_path(self, target: str | None = None) -> str:
        """The person's preferences file: `target`, the client's reading of the layer (`shiftlead.prefs.own`), else
        the director record's `seat.prefs.own`; `""` where neither names one."""
        where = str(target or "").strip()
        if not where:
            director = self._director_record()
            own = ((director.seat or {}).get("prefs") or {}).get("own") if director is not None else None
            where = str(own or "")
        return where

    async def rpc_prefs_propose(
        self, text: str = "", why: str = "", target: str | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """`ao prefs propose <file> --why "<line>"` (§4.7, §4.9b *Grown and groomed*, TD-663): keep `text` as the
        proposed person's file, `~/.shiftlead/preferences.proposed.md`, a newer replacing a standing one, and the
        Inbox's *preferences proposed* row draws it. The director seat's and an interactive session's the person
        started (the interview's) — and the person's own — and refused to any other session: a member, a seat, a
        lead. `target` names the person's file, whose digest the proposal keeps for Accept (`prefs_groom`'s `base`).
        `{proposal}`."""
        records = self._graph()
        me = records.get(caller) if isinstance(caller, str) else None
        director = (
            not mail.as_person(caller, records)
            and me is not None
            and (me.seat or {}).get("trigger") == "prompt"
            and not me.builtin
        )
        if not mail.as_person(caller, records) and not director and not mail.person_session(me):
            raise RpcError(
                f"{caller} cannot propose the person's preferences: the director seat's and a session the "
                "person started by hand alone (design §4.9b *Grown and groomed*)"
            )
        if self.mode != "home":
            raise RpcError("prefs_propose runs at the home (design §4.9b): this host is a node")
        try:
            # the director's own makes its conclusion a groom pass's (§4.9b *Remember this*, review of #5163)
            base = prefs_groom.digest(self._prefs_path(target))
            by = str(caller or PERSON)
            got = prefs_groom.propose(str(text or ""), str(why or ""), by, director=director, base=base)
        except ValueError as e:
            raise RpcError(f"{e} (design §4.9b *Grown and groomed*)") from None
        await self._push_changes()
        return {"proposal": {**got, "path": str(prefs_groom.proposed_file())}}

    @staticmethod
    def _named_proposal(at: str | None) -> dict[str, Any]:
        """The proposal standing, which must be the one the press named by its `at` where it names one (§4.9b, review
        of #5163): a newer that replaced it is refused, so nothing is accepted or discarded unseen."""
        standing = prefs_groom.standing()
        if standing is None:
            raise RpcError("no preferences are proposed: nothing to accept or discard (design §4.9b)")
        if at is not None and str(standing.get("at") or "") != str(at):
            raise RpcError(
                "a newer proposal replaced the one you pressed on: read it, then Accept or Discard it (design §4.9b)"
            )
        return standing

    async def rpc_prefs_accept(
        self, target: str | None = None, at: str | None = None, caller: Any = None
    ) -> dict[str, Any]:
        """**Accept** on the *preferences proposed* row (`ao prefs accept`, §4.5a, §4.9b, TD-663): the home moves the
        proposal over the person's layer's `shiftlead/preferences.md` — `target`, the client's reading of the layer
        (`shiftlead.prefs.own`), else the director record's `seat.prefs.own` — and commits *preferences: <why>* in
        that clone, never pushing; or refuses naming why (`prefs_groom.commit_to_layer`). `at` names the proposal the
        press was made on, refused where a newer replaced it; without it, the one standing at the press. Concludes that
        proposal alone: a newer that lands during the commit stands. A person's own. `{committed: <sha>, path,
        concluded}`, `concluded` None where a newer stands."""
        agent_common.person_only(caller, "accept the proposed preferences", "§4.9b", self._graph())
        if self.mode != "home":
            raise RpcError("prefs_accept runs at the home (design §4.9b): this host is a node")
        standing = self._named_proposal(at)
        where = self._prefs_path(target)
        if not where:
            raise RpcError(
                "no agent-cadence layer: name one in ~/.config/agent-cadence/cadence.toml's [[layers]] "
                "(design §4.8 *The person's own additions*)"
            )
        path = Path(where).expanduser()
        if path.name != "preferences.md" or path.parent.name != "shiftlead":
            raise RpcError(f"{path} is not a layer's shiftlead/preferences.md (design §4.9b)")
        # an operation (§4.4): the fetch and the commit take seconds, and the page is answered *running*
        async with self._applying_mark("", "mail:prefs", "accept"):  # type: ignore[attr-defined]
            try:
                sha = await asyncio.to_thread(
                    prefs_groom.commit_to_layer,
                    path,
                    str(standing["text"]),
                    str(standing.get("why") or ""),
                    standing.get("base"),
                )
            except prefs_groom.Refused as e:
                if isinstance(e, prefs_groom.Stale):
                    prefs_groom.stale(str(standing.get("at") or ""))
                raise RpcError(str(e)) from None
            prefs_groom.accepted(str(standing.get("by") or ""), str(standing["text"]))
            done = prefs_groom.concluded_only("accepted", str(standing.get("at") or ""))
        await self._push_changes()
        return {"committed": sha, "path": str(path), "concluded": done}

    async def rpc_prefs_discard(self, at: str | None = None, caller: Any = None) -> dict[str, Any]:
        """**Discard** on the *preferences proposed* row (`ao prefs discard`, §4.5a, TD-663): the proposal is deleted
        and the groom pass concludes — the one `at` names, refused where a newer replaced it. A person's own.
        `{concluded}`."""
        agent_common.person_only(caller, "discard the proposed preferences", "§4.9b", self._graph())
        if self.mode != "home":
            raise RpcError("prefs_discard runs at the home (design §4.9b): this host is a node")
        standing = self._named_proposal(at)
        try:
            done = prefs_groom.conclude("discarded", str(standing.get("at") or ""))
        except prefs_groom.Moved as e:
            raise RpcError(f"{e} (design §4.9b)") from None
        await self._push_changes()
        return {"concluded": done}

    async def rpc_prefs_interview(
        self,
        prompt: str = "",
        adapter: str = "",
        login: str | None = None,
        target: str | None = None,
        caller: Any = None,
    ) -> dict[str, Any]:
        """**Interview** on the Director card (`ao prefs interview`, §4.5a, §4.9b *The interview*, TD-663): the person's
        own interactive session `interview`, in the person's home directory (`~`, never `~/.shiftlead`, the home's state
        that interview.md tells it never to write; review of #5163), started on `prompt` — `interview.md` filled by the
        client, which reads the layers — on the tool `adapter` the client names, as this code names none (§4.3), and on
        `login`, after the switch-over the login last used for that tool where none is named. A person's own: a session
        asks the person, it starts no interview. The created record."""
        agent_common.person_only(caller, "start the preferences interview", "§4.9b", self._graph())
        if self.mode != "home":
            raise RpcError("prefs_interview runs at the home (design §4.9b): this host is a node")
        if not isinstance(prompt, str) or not prompt.strip():
            raise RpcError("the interview starts on interview.md filled: its prompt is empty (design §4.9b)")
        if not isinstance(adapter, str) or not adapter:
            raise RpcError("prefs_interview: name the tool to start the interview on (design §4.9b *The interview*)")
        if not login and self._first_shape_off:  # type: ignore[attr-defined]
            # after the switch-over a session the person starts launches on a login (§4.9e *The launch on a login*):
            # the one last used for its tool, as `ao new` takes it, on either road (review of #5163, finding 2)
            login = (await self.rpc_last_login()).get(adapter)  # type: ignore[attr-defined]
            if not login:
                raise RpcError(f"no {adapter} login was used here yet: start a session on one first (design §4.9e)")
        more = {"login": str(login)} if login else {}
        base = prefs_groom.digest(self._prefs_path(target))  # the file the client filled the prompt from
        self._op_start("prefs_interview", "session:interview")  # type: ignore[attr-defined]  # a start (§4.4)
        got = await self.rpc_create(
            name="interview", dir=str(Path.home()), adapter=adapter, prompt=prompt, caller=caller, **more
        )
        prefs_groom.interviewed(str(got["id"]), base)
        return got

    async def rpc_prefs_groom(self, caller: Any = None) -> dict[str, Any]:
        """**Groom now** (`ao prefs groom`, §4.5a, §6 rule 3, TD-663): the director is due for `groom` at its next
        tick, unless a proposal stands — a pass is never filled while one does, and its Accept or Discard concludes
        after the press, which it then outlives. A person's own. `{groom_now, waits}`: `waits` says so where a
        proposal stands."""
        agent_common.person_only(caller, "groom the preferences now", "§4.9b", self._graph())
        if self.mode != "home":
            raise RpcError("prefs_groom runs at the home (design §4.9b): this host is a node")
        at = prefs_groom.groom_now()
        waits = (
            "a proposal stands: Accept or Discard it, then press Groom now again"
            if prefs_groom.standing() is not None
            else None
        )
        return {"groom_now": at, "waits": waits}
