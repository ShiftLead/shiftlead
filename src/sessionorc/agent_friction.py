"""The host agent's `said` read (design §4.7 *What misled a session, in its own words*, §4.4a, TD-4123): the
`FRICTION:` lines of every conversation in this host's profiles, asked of each adapter's `said` (§4.3)."""

from __future__ import annotations

import asyncio
import functools
import logging
from datetime import datetime
from typing import Any

from sessionorc import adapters, friction
from sessionorc.agent_common import DIGEST_TIMEOUT, RpcError
from sessionorc.agent_sorter import read_state
from sessionorc.instants import instant
from sessionorc.models import SORTER_MARK

log = logging.getLogger("sessionorc.friction")


class FrictionMixin:
    """Expects the agent's `mode`, `host`, `sessions` and `_disk_everywhere`."""

    async def rpc_said(self, since: str = "", until: str = "", host: str | None = None) -> dict[str, Any]:
        """`ao feedback friction`'s read, routed as `disk` is: with `host` naming another host the call never
        reaches here; with this one, or at a node, this host's bare entry; at the home with no `host`, this host's
        and every node's at once, `{host: entry}`, a host that fails `{"error": "<why>"}`. It takes no word to
        search for, and no caller is asked about: it gives the form's lines and no others, and leaves out every
        conversation the sorter has held (§4.9f). A read: never gated."""
        lo, hi = instant(since, no_offset="unreadable"), instant(until, no_offset="unreadable")
        if lo is None or hi is None:
            raise RpcError("said needs since and until, RFC 3339 instants with their offsets (design §4.7)")
        if host or self.mode != "home":
            return await self._said_here(lo, hi)
        got = await self._disk_everywhere(
            "said", functools.partial(self._said_here, lo, hi), {"since": since, "until": until}
        )
        asked = [e for e in got.values() if "lines" in e]
        for e in asked:
            e["lines"], cut = friction.bounded(e["lines"], friction.REPLY_BYTES // len(asked))
            e["cut"] = int(e.get("cut") or 0) + cut
        return got

    async def _said_here(self, lo: datetime, hi: datetime) -> dict[str, Any]:
        held = set(read_state().get("conversations") or [])
        held |= {s.adapter_id for s in self.sessions.values() if s.builtin == SORTER_MARK and s.adapter_id}
        try:
            entry = await asyncio.wait_for(asyncio.to_thread(_said, lo, hi, held), DIGEST_TIMEOUT)
        except TimeoutError:
            raise RpcError(f"the read did not finish within {DIGEST_TIMEOUT:g} s") from None
        return {"host": self.host, **entry}


def _said(lo: datetime, hi: datetime, held: set[str]) -> dict[str, Any]:
    """This host's entry, in a thread: `{lines: [{conversation, at, text}], unread: [{adapter, why, failed}],
    cut}`, oldest first, a conversation two profiles list read once. An adapter with no `said` is named and not
    failed; a profile that raises, or that its adapter does not know, is failed and the others are still read."""
    seen: dict[tuple[str, str, str], dict[str, str]] = {}
    unread: list[dict[str, Any]] = []
    for name in adapters.names():
        if not adapters.has_agent(name):
            continue
        ad = adapters.get(name)
        if "said" not in adapters.implements(ad):
            unread.append({"adapter": name, "why": "it reads no lines (its `said` is a gap, §4.3)", "failed": False})
            continue
        try:
            listed = [str(p.get("name")) for p in ad.profiles()] if callable(getattr(ad, "profiles", None)) else []
        except Exception as e:  # noqa: BLE001 — one adapter's failure is said, and the others are still read
            log.exception("adapter %s could not list its profiles", name)
            unread.append({"adapter": name, "why": f"{type(e).__name__}: {e}", "failed": True})
            continue
        for profile in dict.fromkeys(listed or [""]):  # no profiles listed: the tool's own default home
            _ask(ad, name, profile, lo, hi, held, seen, unread)
    ordered = sorted(seen.values(), key=lambda x: (instant(x["at"]) or lo, x["conversation"]))
    lines, cut = friction.bounded(ordered, friction.REPLY_BYTES)
    return {"lines": lines, "unread": unread, "cut": cut}


def _ask(
    ad: Any,
    name: str,
    profile: str,
    lo: datetime,
    hi: datetime,
    held: set[str],
    seen: dict[tuple[str, str, str], dict[str, str]],
    unread: list[dict[str, Any]],
) -> None:
    """One profile's lines into `seen`; its failure into `unread`, the profile named, so the adapter's other
    profiles are still read."""
    who = f"profile {profile!r}: " if profile else ""
    try:
        got = ad.said(friction.WORD, lo, hi, profile)
        if got is None:
            unread.append({"adapter": name, "why": f"it knows no profile {profile!r}", "failed": True})
            return
        for s in got:
            text = friction.opening(s.text)
            if text is None or s.conversation in held:
                continue
            line = {"conversation": s.conversation, "at": s.at, "text": text[: friction.LINE_CHARS]}
            seen.setdefault((s.conversation, s.at, line["text"]), line)
    except Exception as e:  # noqa: BLE001 — one profile's failure is said, and the others are still read
        log.exception("adapter %s could not say its lines for profile %r", name, profile)
        unread.append({"adapter": name, "why": f"{who}{type(e).__name__}: {e}", "failed": True})
