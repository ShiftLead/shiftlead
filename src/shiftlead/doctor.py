"""`ao doctor`'s verdicts (design §4.7 **`ao doctor`**, TD-465 slice 2): the client's judgement of
the host agent's `doctor` and `repos` readings, the promote's build line, `ao org check`'s reading
and, on a node, the client's own `ao` on `PATH` — ten checks, in order, each line in `ao org check`'s
words (*ok*, *warning*, *lacking*), every lack naming its cure, since the command repairs nothing.
Pure: the readings come in, the lines go out, so each verdict is tested against a faked reading."""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from sessionorc import adapters, containers, installread
from sessionorc import seams as seams_mod
from sessionorc import suites as suites_mod
from sessionorc.instants import instant
from sessionorc.models import TOLD

CHECKS = ("agent", "tmux", "hooks", "identity", "profiles", "nodes", "suites", "org", "repos", "route")
# the checks that read the home: on a node they say *home only* and count as neither (§4.7) — the
# build against `main` (the agent line's) and org; the nodes row reads the node's own `ao` there (TD-998)
HOME_ONLY = frozenset({"org"})
# a queued hook line older than this the tick should have applied: it drains within a tick
QUEUE_STALE = 60.0
# how long a probe waits for its scratch launch's first hook (§4.7 `--probe`)
PROBE_WAIT = 30.0
# a session just launched is scraped until its first hook lands: no warning inside this
FIRST_HOOK = 60.0

OK, WARNING, LACKING, HOME = "ok", "warning", "lacking", "home only"


def _row(check: str, verdict: str, text: str, **raw: Any) -> dict[str, Any]:
    return {"check": check, "verdict": verdict, "text": text, **raw}


def _ago(iso: str | None, now: datetime) -> str | None:
    """How long ago an instant was, in a person's words (*12s*, *40 min*, *3h*, *2d*); None unread."""
    secs = _age_s(iso, now)
    return None if secs is None else _words(secs)


def _age_s(iso: str | None, now: datetime) -> float | None:
    at = instant(iso)
    return max((now - at).total_seconds(), 0.0) if at else None


def _words(secs: float) -> str:
    secs = int(secs)
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60} min"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def _since(iso: str | None) -> str:
    """A server's start as *Tue 07:02*, in local time."""
    at = instant(iso)
    return at.astimezone().strftime("%a %H:%M") if at else "an unread start"


def agent(
    version: str,
    promote: dict[str, Any] | None,
    ahead: dict[str, Any],
    node: bool,
    watch: dict[str, Any] | None = None,
    install: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """The host agent answers (it did, or nothing below was read), its version, and this repo's live
    build against `main`: the promote's reading when the repo carries one (`host.promotes`, §6
    *Promote*), else the running build against `origin/main` in its source (`build.ahead`). Behind
    is a warning: the policy may hold on purpose (§6 *A rollback*). At the home the line also says
    whether the watch stands (§4.10 *When the home itself is down*, TD-497): its timer and last run
    on the line, or a warning of its own naming the press that installs it. `install` is the home's reading of
    its own venv (`host.install`, §6 *The live copy is read as installed*): a lack ahead of the build where it is
    *not as built*, the restore line its cure."""
    rows = _watched(_build(version, promote, ahead, node), node, watch)
    if not installread.broken(install):
        return rows
    text = f"agent — the live copy is not as built: {install['why']} ({installread.cure(install)})"
    return [_row("agent", LACKING, text, install=install), *rows]


def _watched(rows: list[dict[str, Any]], node: bool, watch: dict[str, Any] | None) -> list[dict[str, Any]]:
    if node or watch is None:
        return rows
    if watch.get("loaded") and watch.get("active") == "active":
        rows[0]["text"] += f" · watch: {WATCH_TIMER}, last run {_hhmm(watch.get('last'))}"
        rows[0]["watch"] = watch
        return rows
    why = "no watch timer" if not watch.get("loaded") else f"the watch timer is {watch.get('active') or 'inactive'}"
    text = (
        f"agent — {why}: nothing outside the user manager tells you the host agent is down "
        "(`sudo ao service install --system`)"
    )
    return [*rows, _row("agent", WARNING, text, watch=watch)]


WATCH_TIMER = "shiftlead-watch.timer"
_CLOCK = re.compile(r"\b(\d\d:\d\d):\d\d\b")


def _hhmm(last: Any) -> str:
    """systemd's `LastTriggerUSec` (*Fri 2026-10-09 14:35:02 BST*) as *14:35*; *none yet* before the first."""
    m = _CLOCK.search(str(last or ""))
    return m.group(1) if m else "none yet"


def _build(version: str, promote: dict[str, Any] | None, ahead: dict[str, Any], node: bool) -> list[dict[str, Any]]:
    if node:
        return [_row("agent", HOME, f"agent — {version}; the build against main is read at the home")]
    if promote:
        live, main = str(promote.get("live") or "")[:7], str(promote.get("main") or "")[:7]
        auto = "auto " + ("on" if promote.get("auto") else "off") + (" · held" if promote.get("held") else "")
        if live and live == main:
            return [_row("agent", OK, f"agent — {version}, live {live} = main", promote=promote)]
        if not live or not main:
            why = promote.get("live_why") if not live else promote.get("main_why")
            text = f"agent — {version}, live {live or '?'}, main {main or '?'}: not read ({why or 'unknown'})"
            return [_row("agent", WARNING, text, promote=promote)]
        n = promote.get("ahead")
        behind = f", {n} behind" if isinstance(n, int) else ""
        text = f"agent — live {live}, main {main}{behind} · {auto}"
        return [_row("agent", WARNING, text, promote=promote)]
    if "ahead" not in ahead:
        text = f"agent — {version}: cannot compare with main ({ahead.get('why')})"
        return [_row("agent", WARNING, text, build=ahead)]
    if ahead["ahead"]:
        n = ahead["ahead"]
        text = f"agent — {version}, main {n} commit{'' if n == 1 else 's'} ahead: not live until the next promote"
        return [_row("agent", WARNING, text, build=ahead)]
    return [_row("agent", OK, f"agent — {version}, live = main", build=ahead)]


def tmux(r: dict[str, Any]) -> list[dict[str, Any]]:
    """The server against the one the agent first read, and where it runs (§4.1)."""
    pid = r.get("pid")
    unit = "shiftlead-tmux.service"
    if not pid:
        if r.get("unit"):  # installed and down: the host agent starts no server outside it (§4.1, TD-2514)
            text = f"tmux — no server: its unit {unit} is down (`sudo systemctl start {unit}`)"
            return [_row("tmux", LACKING, text, tmux=r)]
        return [_row("tmux", LACKING, "tmux — no server", tmux=r)]
    if r.get("unit") and r.get("runs") != "system":
        text = (
            f"tmux — a server outside its unit holds the default socket: pid {pid}, cgroup "
            f"{r.get('cgroup') or 'unreadable'}; creates are refused until it ends and {unit} starts"
        )
        return [_row("tmux", LACKING, text, tmux=r)]
    if r.get("replaced"):
        was = (r.get("first") or {}).get("pid")
        text = f"tmux — server replaced under the agent: was {was}, now {pid} (restart the host agent)"
        return [_row("tmux", LACKING, text, tmux=r)]
    since = _since(r.get("started"))
    if r.get("runs") == "user":
        text = (
            f"tmux — server {pid} under the user manager ({r.get('cgroup')}): a stop of `systemd --user` "
            "ends every session; `ao service install` prints the system unit"
        )
        return [_row("tmux", WARNING, text, tmux=r)]
    if r.get("runs") == "system":
        unit = Path(str(r.get("cgroup") or "")).name
        return [_row("tmux", OK, f"tmux — server {pid} since {since}, system unit {unit}", tmux=r)]
    return [_row("tmux", OK, f"tmux — server {pid} since {since}, not under systemd ({r.get('cgroup')})", tmux=r)]


# A Gemini layer's reading and its line (design §4.7 *hooks*, §4.3 *The second adapter*, TD-871)
GEMINI_LAYER = {
    "missing": (LACKING, "Gemini layer not installed"),
    "insecure": (LACKING, "Gemini layer not root-owned"),
    "unresolved": (LACKING, "Gemini layer names no hook command that resolves"),
    "stale": (WARNING, "Gemini layer stale"),
}


def gemini_layer(machine: dict[str, Any]) -> list[dict[str, Any]]:
    """The machine's Gemini layer against the wanted copy: nothing when it is the same, else a line naming
    what is wrong and the line that installs it — printed, never run."""
    if (got := GEMINI_LAYER.get(str(machine.get("state")))) is None:
        return []
    verdict, words = got
    why = f" ({machine['why']})" if machine.get("why") and machine.get("state") == "insecure" else ""
    return [_row("hooks", verdict, f"hooks — {words}{why}: {machine.get('install')}", layer=machine)]


def hooks(r: dict[str, Any], now: datetime) -> list[dict[str, Any]]:  # noqa: C901 — TD-3729
    """Each profile's layers name a hook command that resolves; each live agent session is fed by
    hooks; the queue holds nothing the tick should have applied."""
    out: list[dict[str, Any]] = []
    cure = "(the next launch rewrites it; `shiftlead-hook` must be on PATH or beside the interpreter)"
    seen: set[str] = set()
    for p in r.get("layers") or []:
        for layer in p.get("layers") or []:
            if (machine := layer.get("gemini")) is not None:
                if layer.get("path") not in seen:  # one file for every Gemini profile: one line
                    seen.add(str(layer.get("path")))
                    out += gemini_layer(machine)
                continue
            name = Path(str(layer.get("path"))).name
            if layer.get("error"):
                text = f"hooks — layer {name} unreadable: {layer['error']} {cure}"
                out.append(_row("hooks", LACKING, text, layer=layer))
                continue
            cmds = layer.get("commands") or []
            if cmds and not any(c.get("resolves") for c in cmds):
                text = f"hooks — layer {name} names no hook command that resolves {cure}"
                out.append(_row("hooks", LACKING, text, layer=layer))
            elif bad := [c["command"] for c in cmds if not c.get("resolves")]:
                # some resolve: the layer still fires hooks, and the one that does not may be a
                # status line the person put there, so a warning naming it rather than a lack
                text = f"hooks — layer {name} names {', '.join(bad)}, which does not resolve"
                out.append(_row("hooks", WARNING, text, layer=layer))
    sessions = r.get("sessions") or []
    for s in sessions:
        young = (_age_s(s.get("since"), now) or 0.0) < FIRST_HOOK
        if s.get("confidence") not in TOLD and not (young and not s.get("last_hook")):  # not a launch's first seconds
            text = f"hooks — {s['id']} scraped for {_ago(s.get('since'), now) or 'an unread time'}"
            out.append(_row("hooks", WARNING, text, session=s))
    q = r.get("queue") or {}
    if q.get("lines") and (q.get("written") or 0) > QUEUE_STALE:
        n = q["lines"]
        text = (
            f"hooks — {n} queued hook line{'' if n == 1 else 's'} not applied, newest {int(q['written'])}s ago "
            "(the tick is not draining it: restart the host agent)"
        )
        out.append(_row("hooks", LACKING, text, queue=q))
    if out:
        return out
    fed = [s for s in sessions if s.get("last_hook")]
    newest = min((a for s in fed if (a := _age_s(s["last_hook"], now)) is not None), default=None)
    n = len(sessions)
    text = f"hooks — {n} session{'' if n == 1 else 's'} fed by hooks" if n else "hooks — no live agent session"
    if newest is not None:
        text += f", newest {_words(newest)} ago"
    return [_row("hooks", OK, text, hooks=r)]


def probe(profile: str, took: float | None, tail: list[str], wait: float = PROBE_WAIT) -> dict[str, Any]:
    """A probe's line (`--probe`): the scratch launch's first hook and how long it took, or none in
    the wait, with the pane's last lines under it."""
    if took is not None:
        return _row("hooks", OK, f"hooks — probe {profile}: SessionStart in {took:.1f}s", probe=profile, took=took)
    last = "".join(f"\n    {t}" for t in tail if t.strip())
    return _row("hooks", LACKING, f"hooks — probe {profile}: no hook in {int(wait)}s{last}", probe=profile, tail=tail)


def probe_failed(profile: str, what: str, why: str) -> dict[str, Any]:
    return _row("hooks", LACKING, f"hooks — probe {profile}: {what}: {why}", probe=profile)


def probe_left(profile: str, sid: str, why: str) -> dict[str, Any]:
    """A probe whose record could not be killed or removed: the person cleans it up by name."""
    text = f"hooks — probe {profile}: {sid} not cleaned up ({why}): `ao kill {sid}`, then `ao forget {sid}`"
    return _row("hooks", WARNING, text, probe=profile, id=sid)


def identity(r: dict[str, Any]) -> list[dict[str, Any]]:
    """The mode, the detached-process check and the alarms standing (§4.8a)."""
    n = len(r.get("alarms") or []) + sum(len(a) for a in (r.get("sessions") or {}).values())
    check = "on" if r.get("detached_check") else "off"
    if n:
        text = f"identity — {n} alarm{'' if n == 1 else 's'} standing (`ao identity`)"
        return [_row("identity", WARNING, text, identity=r)]
    return [_row("identity", OK, f"identity — {r.get('mode')}, detached-process check {check}", identity=r)]


def _windows(usage: dict[str, Any]) -> str:
    return " · ".join(f"{w.get('label')} {round(float(w.get('pct') or 0))}%" for w in usage.get("windows") or [])


def profiles(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:  # noqa: C901 — TD-3729
    """Each profile: its credentials, then its usage endpoint's answer; a metered profile is never
    polled, only its key read (§4.2a). The login cure is the adapter's own words (`login`), since
    the core names no tool."""
    out: list[dict[str, Any]] = []
    for row in rows:
        if "profile" not in row:
            out.append(_row("profiles", LACKING, f"profiles — {row.get('error') or 'unreadable'}", profile=row))
            continue
        name = row["profile"]
        login = f"log in: `{row['login']}`" if row.get("login") else f"log in under {row.get('config_dir')}"
        if row.get("metered"):
            if row.get("key"):
                out.append(_row("profiles", OK, f"profile {name} — metered, key set", profile=row))
            else:
                out.append(_row("profiles", LACKING, f"profile {name} — metered, no key", profile=row))
            continue
        if row.get("credentials") is None:
            out.append(_row("profiles", LACKING, f"profile {name} — no credentials ({login})", profile=row))
            continue
        if row.get("credentials") is False:
            out.append(_row("profiles", LACKING, f"profile {name} — credentials expired ({login})", profile=row))
            continue
        u = row.get("usage")
        if u is None:  # an adapter with no usage endpoint
            out.append(_row("profiles", OK, f"profile {name} — credentials good", profile=row))
        elif u.get("cooling") or u.get("reason") == "rate_limited":
            wait = u.get("cooling") or u.get("retry_after")
            retry = f", retry in {int(wait)}s" if wait else ""
            out.append(_row("profiles", WARNING, f"profile {name} — usage rate-limited{retry}", profile=row))
        elif u.get("windows"):
            text = f"profile {name} — credentials good, usage {_windows(u)}"
            out.append(_row("profiles", OK, text, profile=row))
        elif u.get("reason") == "no_credentials":
            out.append(_row("profiles", LACKING, f"profile {name} — no credentials ({login})", profile=row))
        else:
            why = f": {u['error']}" if u.get("error") else ""
            out.append(_row("profiles", LACKING, f"profile {name} — usage endpoint error{why}", profile=row))
    return (out + _accounts(rows)) or [_row("profiles", OK, "profiles — none defined")]


def _accounts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the profiles' accounts break (§6 *A reserve is the account's*, TD-1581): an account part — the
    profile's `account`, else its name — holding a `:`, whose usage key does not split into adapter and
    account, so its reserve is refused; and an account whose profiles disagree on billing (§4.2a *An account
    has one billing*), no load error, whose reserve is refused until profiles.yml agrees."""
    out: list[dict[str, Any]] = []
    billing: dict[str, dict[str, str]] = {}
    for row in rows:
        if "profile" not in row:
            continue
        name, account = str(row["profile"]), str(row.get("account") or row["profile"])
        if ":" in account:
            text = (
                f"profile {name} — its account {account} holds a ':', so its usage key does not split and its "
                "reserve is refused: rename it in profiles.yml (a '.' is allowed)"
            )
            out.append(_row("profiles", WARNING, text, profile=row))
        key = f"{row.get('adapter')}:{account}"
        billing.setdefault(key, {})[name] = "metered" if row.get("metered") else "subscription"
    for key, profs in sorted(billing.items()):
        if len(set(profs.values())) > 1:
            each = ", ".join(f"{p} {b}" for p, b in sorted(profs.items()))
            text = (
                f"account {key} — its profiles disagree on billing ({each}): an account has one billing, so its "
                "reserve is refused until profiles.yml agrees"
            )
            out.append(_row("profiles", WARNING, text, account=key, profiles=sorted(profs)))
    return out


NOT_WRITTEN = "not written: a scratch home keeps no limit but in a CADENCE_SUITE_DIR of its own"


def suites(reading: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Suites at once (§6 *Suites at once*, TD-2591): the number every suite's holder on this host reads, where it
    came from, and what runs and waits, the Settings page's own line. A display: *ok* whatever it holds; a
    `limit` file that does not hold the number (the host agent could not write it) is a warning, since each holder
    then reads its own default; a host agent that predates the reading is a warning too. A scratch home, which writes
    no `limit` (`suites.writes_limit`), says so and is *ok*."""
    if not isinstance(reading, dict):
        return [_row("suites", WARNING, "suites — not read: the host agent predates it (the next promote brings it)")]
    text = f"suites — {suites_mod.line(reading)}"
    if reading.get("writes") is False:  # a scratch home: the machine's slots are the live home's to number
        return [_row("suites", OK, f"{text} · {NOT_WRITTEN}", suites=reading)]
    if reading.get("written") != reading.get("n"):
        return [
            _row(
                "suites",
                WARNING,
                f"{text} · the limit file in {reading.get('dir')} does not hold it: each holder reads its own default",
                suites=reading,
            )
        ]
    return [_row("suites", OK, text, suites=reading)]


def nodes(
    rows: list[dict[str, Any]],
    node: bool,
    *,
    ao_on_path: str | None = None,
    prefix: str = sys.prefix,
    name: str = "",
) -> list[dict[str, Any]]:
    """Each linked node: its link and, for a container node, its build against the home's wheel —
    `ao host status`' reading. On a node (TD-998), the node's own `ao`: whether `ao_on_path` (the
    client's `shutil.which("ao")`), resolved, is this install's `<prefix>/bin/ao`."""
    if node:
        return [_ao_on_path(ao_on_path, prefix, name)]
    if not rows:
        return [_row("nodes", OK, "nodes — none linked")]
    out: list[dict[str, Any]] = []
    for r in rows:
        name, link = r["node"], r.get("link") or {}
        if not link.get("up"):
            why = link.get("why") or "never linked"
            out.append(_row("nodes", LACKING, f"node {name} — link down: {why} (`ao host up {name}`)", node=r))
            continue
        b = r.get("build") or {}
        if b.get("home") and b.get("running") != b.get("home"):
            built = b.get("running") or "unknown"
            text = f"node {name} — build {built} behind the home's {b['home']} (`ao host rebuild {name}`)"
            out.append(_row("nodes", LACKING, text, node=r))
            continue
        build = f", build {b['running']} = home" if b.get("home") else ""
        out.append(_row("nodes", OK, f"node {name} — link up{build}", node=r))
    return out


def _ao_on_path(which: str | None, prefix: str, name: str) -> dict[str, Any]:
    """The nodes row on a node: *ok* when `ao` on `PATH` is this install's, else *lacking* with the
    cure — a rebuild or the image's rename for a container node, a link or a rename for another."""
    own = f"{prefix}/bin/ao"
    container = prefix == containers.INSIDE_VENV
    resolved = os.path.realpath(which) if which else None
    raw = {"ao_on_path": which, "resolved": resolved, "prefix": prefix, "container": container}
    if resolved is not None and resolved == os.path.realpath(own):
        return _row("nodes", OK, "nodes — read at the home · `ao` on PATH", **raw)
    if which is None:
        cure = (
            f"`ao host rebuild {name}` at the home"
            if container
            else f"link {own} into a PATH directory, e.g. ~/.local/bin/ao"
        )
        return _row("nodes", LACKING, f"nodes — `ao` not on PATH here, only {own} ({cure})", **raw)
    cure = (
        "the image's own `ao`: rename it in the repo's image"
        if container
        else f"remove or rename {which}, or put {own}'s link earlier on PATH"
    )
    return _row("nodes", LACKING, f"nodes — `ao` on PATH is {which} → {resolved}, not this install's ({cure})", **raw)


def org(
    got: dict[str, Any] | None, files: dict[str, Any], teams: int, node: bool, why: str = ""
) -> list[dict[str, Any]]:
    """`ao org check`'s reading, a line per lack and warning, and whether `settings.yml` and
    `hosts.yml` parse, in the reader's own words."""
    out = [
        _row("org", LACKING, f"{name} — {f['error']}", file=f) for name, f in sorted(files.items()) if f.get("error")
    ]
    if node:
        return [*out, _row("org", HOME, "org — read at the home")]
    if got is None:
        return [*out, _row("org", LACKING, f"org — {why}")]
    out += [_row("org", LACKING, f"org — {line}") for line in got.get("lacks") or []]
    out += [_row("org", WARNING, f"org — {line}") for line in got.get("warnings") or []]
    return out or [_row("org", OK, f"org — {teams} team{'' if teams == 1 else 's'}")]


NO_SESSION_START = "no SessionStart line: a session started outside ShiftLead misses the cadence's nudge"
UNKNOWN_SESSION_START = (
    "SessionStart line is not one this build knows: agent-cadence's seed may be newer than ShiftLead's copy"
    " — or copy the line from agent-cadence's files/.claude/settings.json"
)
PRE_PIN_SESSION_START = (
    "SessionStart line predates the pin: a session started outside ShiftLead runs no cadence hook"
    " — copy the line from `agent-cadence -C {root} path .claude/settings.json`"
)
# what names agent-cadence's runner or launcher in a SessionStart command, so a line no vintage matches is
# one this build does not know rather than no line at all (§5 *The seams*, TD-1024)
CADENCE_HOOK_NAMES = ("cadence_hooks.sh", "agent-cadence hook")


def _hook_lines(source: bool) -> set[str]:
    """Each adapter's SessionStart line for agent-cadence (`cadence_hook_line`) and its earlier vintages
    (`cadence_hook_lines_past`, TD-1023), its runner under `files/` in agent-cadence's own source (§5 *The seams*)."""
    current, past = _hook_vintages(source)
    return current | past


def _hook_vintages(source: bool) -> tuple[set[str], set[str]]:
    """`(current, past)`: each adapter's `cadence_hook_line`, and its `cadence_hook_lines_past` (TD-1023,
    TD-1024), each with its runner under `files/` in agent-cadence's own source (§5 *The seams*)."""
    now: set[object] = set()
    before: set[object] = set()
    for n in adapters.names():
        ad = adapters.get(n)
        now.add(getattr(ad, "cadence_hook_line", None))
        before.update(getattr(ad, "cadence_hook_lines_past", ()) or ())

    def lines(xs: set[object]) -> set[str]:
        out = {x for x in xs if isinstance(x, str) and x}
        if source:
            return {x.replace("/scripts/cadence_hooks.sh", "/files/scripts/cadence_hooks.sh") for x in out}
        return out

    return lines(now), lines(before)


def lacks(seams: dict[str, Any] | None, root: Any = "") -> list[str]:
    """The words of each lack that leaves the repo unserved (§5 *The seams*), as the reading names them;
    none for a reading not taken yet, and only the ledger's for one an older host agent took, with no
    `serve` (the reason is `sessionorc.seams.ledger_lack`'s)."""
    seams = seams or {}
    if "serve" not in seams:
        lack = seams_mod.ledger_lack(seams.get("ledger"), root) if seams.get("ledger") else None
        return [lack] if lack else []
    return [str(x.get("words")) for x in seams["serve"].get("lacks") or [] if isinstance(x, dict) and x.get("words")]


def missing_seams(seams: dict[str, Any] | None, root: Any = "<checkout>") -> list[str]:
    """The warnings of a repo's reading, one sentence each (§4.5a *Repo page: missing seams*): the host
    agent's own, then the SessionStart line's (`session_start_warning`), then the ledgerboard warning
    (`ledgerboard_warning`); nothing for a reading not taken yet. `root` is the checkout a cure names."""
    if not isinstance(seams, dict):
        return []
    out = [str(w) for w in seams.get("warnings") or []]
    if "session_start" in seams and (said := session_start_warning(seams, root)):
        out.append(said)
    lbw = ledgerboard_warning(seams.get("ledgerboard"))
    return [*out, lbw] if lbw else out


def session_start_warning(seams: dict[str, Any], root: Any = "<checkout>") -> str | None:
    """The checkout's SessionStart commands against each adapter's vintages (§5 *The seams*, TD-1024): one
    that is a vintage is the line, and a hand-written command beside it says nothing; with none, a command
    naming agent-cadence's runner or launcher is *not one this build knows*, and no such command *no
    SessionStart line*; in a pinned repo (the reading's `hook_pinned`; a reading without it, from an older
    host agent, is unpinned) a past vintage with no command the current line *predates the pin*."""
    current, past = _hook_vintages(bool(seams.get("source")))
    if not current | past:
        return None
    commands = [c for c in seams.get("session_start") or [] if isinstance(c, str)]
    if not (current | past) & set(commands):
        if any(name in c for c in commands for name in CADENCE_HOOK_NAMES):
            return UNKNOWN_SESSION_START
        return NO_SESSION_START
    if seams.get("hook_pinned") and not current & set(commands):
        return PRE_PIN_SESSION_START.format(root=root)
    return None


def ledgerboard_warning(lbr: dict[str, Any] | None) -> str | None:
    """The repo's vendored ledgerboard (its package's `__init__.py`, or a single `ledgerboard.py`) against the
    wheel's (§5 *ledgerboard by its header*, TD-1013):
    *ledgerboard v1.2 here, v1.3 in this build*, *ledgerboard has no release header* for a copy without
    one (or no copy), None when the releases are equal or the reading carries none (an older host agent),
    and for a pinned repo whose tree gave no release (its unserved lack says why, TD-1014)."""
    if not isinstance(lbr, dict) or (lbr.get("pinned") and not lbr.get("release")):
        return None
    here, wheel = lbr.get("release"), lbr.get("wheel")
    if not here:
        return "ledgerboard has no release header"
    if here != wheel:
        return f"ledgerboard v{here} here, v{wheel or '?'} in this build"
    return None


def repos(readings: dict[str, Any]) -> list[dict[str, Any]]:
    """One line per registered repo (§4.7 **repos**), from the repo facts' `seams` and nothing read
    here: each lack that leaves the repo unserved is a lack, naming its cure (§5 *The seams*, TD-1011);
    a warning is a warning, since a repo may mean it. The Personal repo's reading (`personal`, §4.9f) is asked for
    no seam: its ledger alone is read. After the repo's line, a lack for each worktree whose
    `.pdm-python` names the live copy's Python (`pdm_live`, TD-3346)."""
    out: list[dict[str, Any]] = []
    for r in sorted(readings.values(), key=lambda v: str(v.get("name") or v.get("root") or "")):
        name, seams = r.get("name") or Path(str(r.get("root") or "")).name, r.get("seams")
        if not isinstance(seams, dict):
            text = f"repo {name} — seams not read yet"  # the host agent's first pass, or an older build
            out.append(_row("repos", WARNING, text, repo=name, seams=None))
            out += _pdm_live(name, r)
            continue
        if r.get("personal"):
            out.append(_personal_row(name, seams))
            out += _pdm_live(name, r)
            continue
        unserved, missing = lacks(seams, r.get("root") or name), missing_seams(seams, r.get("root") or name)
        if unserved:
            text = f"repo {name} — {' · '.join([*unserved, *missing])}"
            out.append(_row("repos", LACKING, text, repo=name, seams=seams))
        elif missing:
            out.append(_row("repos", WARNING, f"repo {name} — {' · '.join(missing)}", repo=name, seams=seams))
        else:
            n = (seams.get("ledger") or {}).get("entries")
            entries = f"ledger {n} entr{'y' if n == 1 else 'ies'}"
            text = f"repo {name} — {entries} · board · gate check_cadence.py · worktree setup"
            out.append(_row("repos", OK, text, repo=name, seams=seams))
        out += _pdm_live(name, r)
    return out or [_row("repos", OK, "repos — none registered")]


def _personal_row(name: str, seams: dict[str, Any]) -> dict[str, Any]:
    """The Personal repo's **repos** line (§4.9f): its ledger, the one thing it has, and a lack where that cannot be
    read. No cure names `--adopt`: a repo that pins agent-cadence is refused as Personal."""
    led = seams.get("ledger") or {}
    if led.get("state") not in (None, "ok"):
        why = led.get("why") or led.get("state")
        text = f"repo {name} — Personal's ledger at {led.get('path')} cannot be read — {why}"
        return _row("repos", LACKING, text, repo=name, seams=seams)
    n = led.get("entries")
    entries = f"ledger {n} entr{'y' if n == 1 else 'ies'}"
    return _row("repos", OK, f"repo {name} — {entries} · Personal, asked for no seam", repo=name, seams=seams)


def _pdm_live(name: str, r: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for wt in r.get("pdm_live") or []:
        text = (
            f"repo {name} — worktree {Path(wt).name}'s .pdm-python names the live copy's Python: a `pdm sync` there "
            f"installs into it (remove {wt}/.pdm-python, then `pdm install` there)"
        )
        rows.append(_row("repos", LACKING, text, repo=name, worktree=wt))
    return rows


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """`{ok, lacks, warnings, checks}` and the closing line: *n lacking, n warnings*, or *ok: n checks*,
    counting the checks that read something — a *home only* one counts as neither (§4.7)."""
    checks = len({r["check"] for r in rows if r["verdict"] != HOME})
    lacks = sum(r["verdict"] == LACKING for r in rows)
    warnings = sum(r["verdict"] == WARNING for r in rows)
    warned = f", {warnings} warning{'' if warnings == 1 else 's'}" if warnings else ""
    line = f"{lacks} lacking{warned}" if lacks else f"ok: {checks} check{'' if checks == 1 else 's'}{warned}"
    return {"ok": not lacks, "lacks": lacks, "warnings": warnings, "checks": rows, "line": line}


def line(r: dict[str, Any]) -> str:
    return f"{r['verdict']}: {r['text']}"
