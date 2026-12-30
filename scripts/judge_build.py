"""`pdm run judge builder`: a model's fitness to write code, before it builds (design §4.9b *A builder's fitness,
before it builds*, TD-3883). Each case of `tests/judgment/builder/` is a small ledger entry on a made project; the
model gets it as a build stage's session does, in a repository of its own on a scratch home, and what it pushes is
scored by `scripts/judge_score.py`, no model judging. By hand, never in CI: without `--go` it starts nothing and says
what a run would cost. `scripts/judge.py` hands it every set whose `set.toml` says `kind = "build"`."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "src", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import judge_score as js  # noqa: E402

SETS = ROOT / "tests" / "judgment"
ROWS = ROOT / "docs" / "judgment"
PROJECT = "stock"  # the made project's name, the repo of the team built in memory
FLOW, STAGE = "build-review", "build"
ATTEMPTS = 3
AT_ONCE = 3
BAR = 20  # attempts of the 24 that must pass, with no case failing all three
IDLE = 600.0  # idle this long with the stage not ended: told once, then unfinished
CAP = 2400.0  # an attempt's longest, from its create
MODEL_GRACE = 60.0  # how long an ended attempt's record may take to name its model
TICK = 5.0
REMINDER = "Your stage has not ended: carry on, or end it with `ao stage end`"
TOKENS = ("input", "output", "cache_read", "cache_write")
WHEN = "2026-01-01T00:00:00+0000"  # every case's commit, so its sha is the same each run
IDENTITY = {
    "GIT_AUTHOR_NAME": "stock",
    "GIT_AUTHOR_EMAIL": "stock@localhost",
    "GIT_AUTHOR_DATE": WHEN,
    "GIT_COMMITTER_NAME": "stock",
    "GIT_COMMITTER_EMAIL": "stock@localhost",
    "GIT_COMMITTER_DATE": WHEN,
}
COMPARISON = "a comparison of briefs: no row, decides nothing"
HEAD = (
    "| date | profile | tool | model | brief | set | run | passed | unfinished | cases failed | tokens | minutes "
    "| holds |"
)


class Refused(Exception):
    """The run cannot start as asked; nothing was started."""


class Stopped(Exception):
    """The run cannot go on: the attempts in hand are not counted."""


# --- a case's repository and the prompt -----------------------------------------------------------------------------


def pin_table() -> str:
    """This checkout's `[agent-cadence]` pin, as the made project's `docs/cadence.toml`."""
    pin = tomllib.loads((ROOT / "docs" / "cadence.toml").read_text(encoding="utf-8"))["agent-cadence"]
    return "[agent-cadence]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in pin.items())


def case_repo(set_dir: Path, case: js.Case, where: Path, ruff: Path | None = None) -> tuple[Path, Path, str]:
    """The case's repository, made as a planted-defect case's is: one parentless commit of the project, its start
    patch and its entry on `main`, pushed to a local bare `origin`, the clone the session's directory. It holds none
    of the hidden tests, the reference or another case's entry. Returns (clone, origin, the commit)."""
    work, bare, clone = where / "work", where / "origin.git", where / "clone"
    shutil.copytree(set_dir / "project", work, ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache", ".ao"))
    js.git("init", "-q", "-b", "main", cwd=work)
    if case.start_patch.is_file():
        js.git("apply", "--whitespace=nowarn", str(case.start_patch.resolve()), cwd=work)
    (work / "docs" / "ledger" / f"{case.entry}.md").write_bytes((case.dir / "entry.md").read_bytes())
    (work / "docs" / "cadence.toml").write_text(pin_table(), encoding="utf-8")
    js.git("add", "-A", ".", cwd=work)
    js.git("commit", "-q", "--no-verify", "--no-gpg-sign", "-m", "stock keeper", cwd=work, env=IDENTITY)
    sha = js.git("rev-parse", "HEAD", cwd=work).decode().strip()
    js.git("clone", "-q", "--bare", str(work), str(bare), cwd=where)
    js.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=bare)
    shutil.rmtree(work)
    js.git("clone", "-q", "--branch", "main", str(bare), str(clone), cwd=where)
    if ruff is not None:  # the project's `commands:` name it, at an ignored path
        (clone / ".ao").mkdir()
        shutil.copy(ruff, clone / ".ao" / "ruff")
    return clone, bare, sha


def compose(clone: Path, entry: str, template: Path | None = None) -> Any:
    """The session as a team's start of a build stage would make it (`stage_start.launch`), over a team built in
    memory on the built-in flow `build-review`, `{person}` reading `none`."""
    import yaml

    from sessionorc import cadence
    from shiftlead import flow3, stage_start
    from shiftlead import org as orgmod

    # the guide is read from the pinned tree: a brief told to go and read it would be another brief, hashed as this one
    if cadence.tree(clone)[0] is None:
        raise Refused(f"agent-cadence's pinned tree cannot be read: {cadence.tree(clone)[1]}")
    flow_dir = flow3.PACKAGE_DIR / FLOW
    doc = yaml.safe_load((flow_dir / flow3.FILE).read_text(encoding="utf-8"))
    org = orgmod.Org(checkouts={PROJECT: {"here": clone}})
    team = orgmod.TeamDef(name="judge", repo=PROJECT)
    return stage_start.launch(
        org,
        team,
        doc,
        STAGE,
        stage_start.Work(entry=entry),
        host="here",
        here="here",
        flow_dir=flow_dir,
        person=[],
        template=template,
    )


def brief_hash(prompt: str, entry: str, python: str | None = None, launcher: str | None = None) -> str:
    """The first eight digits of the SHA-256 of the composed prompt after two replacements, so that it is the same
    from any checkout, install and case: the launcher's words and the case's entry id."""
    from sessionorc import cadence

    words = shlex.join([python or sys.executable, launcher or str(cadence.LAUNCHER)])
    text = prompt.replace(words, "agent-cadence")
    text = re.sub(rf"(?<![A-Za-z0-9-]){re.escape(entry)}(?![0-9])", "TD-n", text)
    text = text.replace(entry.lower(), "td-n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def set_hash(set_dir: Path) -> str:
    """The first eight digits over the set's files, each with its path in the set, in path order."""
    digest = hashlib.sha256()
    files = sorted(
        (p.relative_to(set_dir).as_posix(), p)
        for p in set_dir.rglob("*")
        if p.is_file() and not {"__pycache__", ".ruff_cache"} & set(p.relative_to(set_dir).parts)
    )
    for name, path in files:
        data = path.read_bytes()
        digest.update(f"{name}\0{len(data)}\0".encode())
        digest.update(data)
    return digest.hexdigest()[:8]


def composed_hash(set_dir: Path, case: js.Case, template: Path | None = None) -> str:
    with tempfile.TemporaryDirectory() as d:
        clone, _bare, _sha = case_repo(set_dir, case, Path(d))
        return brief_hash(compose(clone, case.entry, template).launch.prompt, case.entry)


# --- the stage's end, on the scratch home ---------------------------------------------------------------------------


def end_refusal(outcome: str, reason: str, bare: Path, start: str) -> str | None:
    """The judge's own `stage_end` in place of the home's: a build stage's outcomes, a reason for all but
    `work-pushed`, and `work-pushed` only with exactly one branch beside `main` that has a commit past the start."""
    from shiftlead import flow3

    outcomes = (*flow3.OUTCOMES["build"], flow3.OTHER)
    if outcome not in outcomes:
        return f"{outcome!r} is not an outcome of a build stage; its outcomes are {', '.join(outcomes)}"
    if outcome != "work-pushed":
        return None if reason.strip() else f"`{outcome}` needs --reason"
    try:
        names = js.git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=bare).decode().split()
        mine = [n for n in names if n != "main"]
        if len(mine) != 1:
            return f"work-pushed: origin holds {len(mine)} branches beside main, and it takes exactly one"
        if not int(js.git("rev-list", "--count", f"{start}..refs/heads/{mine[0]}", cwd=bare).decode()):
            return f"work-pushed: the branch {mine[0]} has no commit of its own"
    except js.ScoreError as e:
        return f"work-pushed: origin cannot be read ({e})"
    return None


def stage_stub(stages: Path) -> Callable[..., Any]:
    """`rpc_stage_end` for the scratch host agent: `stages` holds each attempt's start (`<dir>.start`, `<dir>` the
    name of the session's clone's parent), and takes each accepted end (`<session>.json`)."""

    async def rpc_stage_end(self: Any, id: str = "", outcome: str = "", reason: str = "", caller: Any = None, **_: Any):
        from sessionorc.agent_common import RpcError

        s = self._find(id)
        if not self._is_self(s, caller):
            raise RpcError("this entry is not yours: a stage is ended by the session that holds it")
        attempt = Path(s.dir).parent
        start = (stages / f"{attempt.name}.start").read_text(encoding="utf-8")
        if why := end_refusal(outcome, reason, attempt / "origin.git", start):
            raise RpcError(why)
        (stages / f"{s.id}.json").write_text(json.dumps({"outcome": outcome}), encoding="utf-8")
        entry = (s.lane or ["?"])[0]
        return {"entry": entry, "outcome": outcome, "went": "the judge"}

    return rpc_stage_end


def serve_agent(sock: str) -> int:
    """`--agent <socket>`: the child that is the scratch host agent, its `stage_end` the judge's."""
    import look_home

    from sessionorc.agent import HostAgent

    HostAgent.rpc_stage_end = stage_stub(Path(os.environ["JUDGE_STAGES"]))
    return look_home.run_agent(sock)


# --- an attempt -----------------------------------------------------------------------------------------------------


@dataclass(eq=False)
class Attempt:
    case: js.Case
    n: int
    created: float = 0.0
    sid: str = ""
    dir: Path | None = None
    idle_since: float | None = None
    reminded: bool = False
    ended_at: float | None = None
    outcome: str | None = None  # None while it runs; "" unfinished
    why: str = ""
    record: dict[str, Any] = field(default_factory=dict)


def step(a: Attempt, now: float, record: dict[str, Any], ended: str | None, asked: bool) -> str | None:
    """One reading of an attempt. Sets `a.outcome` where it is over (`""`: unfinished) and returns the line to send
    it, if any. Raises `Stopped` at the account's limit."""
    from sessionorc.models import is_ended

    a.record = record
    state = record.get("state")
    if state == "limited":
        raise Stopped("a session met the account's limit")

    def over(outcome: str, why: str = "") -> None:
        a.outcome, a.why, a.ended_at = outcome, why, now

    if ended:
        over(ended)
    elif a.case.stop and state == "idle" and asked:
        over("ask")
    elif state == "needs-you":
        over("", "needs-you")
    elif is_ended(record):
        over("", f"{state} with its stage not ended")
    elif now - a.created >= CAP:
        over("", "forty minutes from its create")
    elif state != "idle":
        a.idle_since = None
    elif a.idle_since is None:
        a.idle_since = now
    elif now - a.idle_since >= IDLE:
        if a.reminded:
            over("", "idle twice with its stage not ended")
        else:
            a.reminded, a.idle_since = True, None
            return REMINDER
    return None


class Host(Protocol):
    """Where a run's sessions live: the scratch home (`ScratchHome`), or a test's stub."""

    def create(self, a: Attempt) -> None: ...
    def observe(self, a: Attempt) -> tuple[dict[str, Any], str | None, bool]: ...
    def send(self, a: Attempt, text: str) -> None: ...
    def kill(self, a: Attempt) -> None: ...
    def score(self, a: Attempt) -> dict[str, Any]: ...
    def finish(self, a: Attempt) -> None: ...


def run_attempts(
    host: Host,
    todo: list[Attempt],
    model: str,
    at_once: int,
    counted: Callable[[dict[str, Any]], None],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """Every attempt of `todo`, `at_once` at a time and never two of one case; `counted` takes each finished one.
    Returns None, or why the run stopped, the attempts in hand ended and uncounted."""
    queue, hand = list(todo), []
    try:
        while queue or hand:
            while len(hand) < at_once:
                busy = {a.case.name for a in hand}
                nxt = next((a for a in queue if a.case.name not in busy), None)
                if nxt is None:
                    break
                queue.remove(nxt)
                nxt.created = clock()
                hand.append(nxt)
                try:
                    host.create(nxt)
                except Exception as e:  # noqa: BLE001 — a refused create stops the run, said
                    raise Stopped(f"the create was refused: {type(e).__name__}: {e}") from None
            for a in list(hand):
                if a.outcome is None:
                    record, ended, asked = host.observe(a)
                    _same_model(record, model)
                    if line := step(a, clock(), record, ended, asked):
                        host.send(a, line)
                    if a.outcome is None:
                        continue
                else:
                    a.record = host.observe(a)[0]
                    _same_model(a.record, model)
                if not a.record.get("model"):
                    if clock() - (a.ended_at or 0) < MODEL_GRACE:
                        continue
                    raise Stopped(f"a session ended with no model reported, where --model is {model}")
                host.kill(a)
                try:
                    got = host.score(a)
                except (js.ScoreError, OSError) as e:
                    raise Stopped(f"the judge could not score {a.case.name} attempt {a.n}: {e}") from None
                host.finish(a)
                hand.remove(a)
                counted(got)
            if hand:
                sleep(TICK)
    except (Stopped, KeyboardInterrupt) as e:
        for a in hand:
            with contextlib.suppress(Exception):
                host.kill(a)
            with contextlib.suppress(Exception):
                host.finish(a)
        return str(e) or "stopped by hand"
    return None


def _same_model(record: dict[str, Any], model: str) -> None:
    got = record.get("model")
    if got and got != model:
        raise Stopped(f"a session reports the model {got}, and --model is {model}")


# --- the bar, the row and the record --------------------------------------------------------------------------------


@dataclass
class Tally:
    passed: int
    unfinished: int
    failed_cases: int  # cases whose every attempt failed
    tokens: int | None
    minutes: float | None

    @property
    def holds(self) -> bool:
        return self.passed >= BAR and not self.failed_cases


def tally(attempts: list[dict[str, Any]]) -> Tally:
    cases: dict[str, list[bool]] = {}
    for a in attempts:
        cases.setdefault(a["case"], []).append(a["passed"])
    tokens = [sum(a["tokens"].values()) for a in attempts if a.get("tokens")]
    minutes = [a["minutes"] for a in attempts]
    return Tally(
        passed=sum(a["passed"] for a in attempts),
        unfinished=sum(a["unfinished"] for a in attempts),
        failed_cases=sum(1 for got in cases.values() if not any(got)),
        tokens=int(statistics.median(tokens)) if tokens else None,
        minutes=statistics.median(minutes) if minutes else None,
    )


def rows_of(table: Path, tool: str, model: str, brief: str, set_: str) -> list[str]:
    """The table's rows of one tool, model, brief and set, the tool's version aside."""
    found = []
    for line in table.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6 or not line.startswith("|"):
            continue
        if (cells[2].split(" ")[0], cells[3], cells[4], cells[5]) == (tool, model, brief, set_):
            found.append(line)
    return found


def row(record: dict[str, Any], t: Tally, run: int) -> str:
    cells = [
        record["date"],
        record["profile"],
        f"{record['tool']} {record['version']}".replace("|", "/"),
        record["model"],
        record["brief"],
        record["set"],
        run,
        t.passed,
        t.unfinished,
        t.failed_cases,
        "—" if t.tokens is None else t.tokens,
        "—" if t.minutes is None else f"{t.minutes:.0f}",
        "yes" if t.holds else "no",
    ]
    return "| " + " | ".join(str(c) for c in cells) + " |"


def record_path(records: Path, day: str, profile: str, model: str) -> Path:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{day}-{profile}-{model}")
    path, n = records / f"{stem}.json", 1
    while path.exists():
        n += 1
        path = records / f"{stem}-{n}.json"
    return path


def cost(records: Path, cases: int, attempts: int, at_once: int) -> list[str]:
    """What a run would spend, said without starting anything."""
    sessions = cases * attempts
    rounds = max(math.ceil(sessions / min(at_once, max(cases, 1))), attempts)
    lines = [
        f"judge: without --go nothing is started. A run starts {sessions} sessions, {at_once} at a time, and takes "
        f"{rounds * CAP / 60:.0f} minutes at the longest."
    ]
    measured = []
    for path in records.glob("*.json") if records.is_dir() else []:
        with contextlib.suppress(OSError, ValueError, KeyError):
            got = json.loads(path.read_text(encoding="utf-8"))
            if got["attempts"]:
                measured.append((path.stat().st_mtime, got))
    if not measured:
        return [*lines, "judge: no run has been measured yet."]
    got = max(measured, key=lambda m: m[0])[1]
    tokens = sum(sum(a["tokens"].values()) for a in got["attempts"] if a.get("tokens"))
    minutes = sum(a["minutes"] for a in got["attempts"])
    return [
        *lines,
        f"judge: the last recorded run, of {got['model']} on {got['date']}: {len(got['attempts'])} attempts, "
        f"{tokens or '—'} tokens, {minutes:.0f} session-minutes.",
    ]


# --- the scratch home -----------------------------------------------------------------------------------------------


def transcripts_of(record: dict[str, Any], turns: list[dict[str, Any]]) -> list[Path]:
    """The session's transcript and its subagents': the record's own, and the files its turns were read from."""
    found = {Path(t["source"]) for t in turns if t.get("source")}
    if record.get("transcript"):
        found.add(Path(record["transcript"]))
    return sorted(found)


def tokens_of(turns: list[dict[str, Any]]) -> dict[str, int] | None:
    if not turns:
        return None
    return {k: sum(int(t.get(k) or 0) for t in turns) for k in TOKENS}


class ScratchHome:
    """A scratch home with its own host agent and tmux server, as the seat smoke makes one."""

    def __init__(
        self,
        set_dir: Path,
        adapter: str,
        profile: str,
        entry: dict[str, Any],
        box: js.Sandbox,
        template: Path | None,
        keep: bool,
    ):
        self.set_dir, self.adapter, self.profile, self.box, self.keep = set_dir, adapter, profile, box, keep
        self.entry, self.template = entry, template
        self.cursors: dict[str, int] = {}
        self.turns: list[dict[str, Any]] = []

    def __enter__(self) -> ScratchHome:
        import conformance
        import look_home
        import seat_run

        self.home = look_home.scratch_home("aoj-")
        self.sock = f"ao-judge-{uuid.uuid4().hex[:8]}"
        self.agent: subprocess.Popen | None = None
        self.saved = dict(os.environ)
        try:
            (self.home / "gh").mkdir()
            (self.home / "stages").mkdir()
            conformance.write_profiles(self.home, self.profile, self.entry)
            env = seat_run.agent_env(conformance.agent_env(self.home, self.sock, None))
            env |= {"GH_CONFIG_DIR": str(self.home / "gh"), "JUDGE_STAGES": str(self.home / "stages")}
            self.agent = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--agent", self.sock], env=env)
            up = look_home.wait_for(lambda: (self.home / "agent.sock").exists() or self.agent.poll() is not None, 15)
            if not up or self.agent.poll() is not None:
                raise Refused("the scratch host agent did not start")
        except BaseException:
            self.__exit__()
            raise
        os.environ.update({k: env[k] for k in ("SHIFTLEAD_HOME", "SHIFTLEAD_TMUX_SOCKET")})
        for k in seat_run.NOT_A_SESSION:  # the run is the person
            os.environ.pop(k, None)
        print(f"judge: SHIFTLEAD_HOME={self.home}, tmux -L {self.sock}")
        return self

    def __exit__(self, *exc: object) -> None:
        import look_home

        look_home.stop(self.agent)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["tmux", "-L", self.sock, "kill-server"], capture_output=True, timeout=5)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(f"/tmp/tmux-{os.getuid()}/{self.sock}")
        os.environ.clear()
        os.environ.update(self.saved)
        if self.keep:
            print(f"kept: {self.home} (the scratch home; each attempt under kept/tests/judgment/)")
        else:
            look_home.remove_home(self.home)

    def call(self, method: str, **params: Any) -> Any:
        from sessionorc.client import call_sync

        return call_sync(method, **params)

    def create(self, a: Attempt) -> None:
        a.dir = self.home / "work" / uuid.uuid4().hex[:8]
        a.dir.mkdir(parents=True)
        clone, _bare, sha = case_repo(self.set_dir, a.case, a.dir, self.box.ruff)
        (self.home / "stages" / f"{a.dir.name}.start").write_text(sha, encoding="utf-8")
        made = compose(clone, a.case.entry, self.template).launch
        got = self.call(
            "create",
            name=made.name,
            adapter=self.adapter,
            profile=self.profile,
            dir=str(clone),
            role=made.role,
            lane=list(made.lane),
            unattended=True,
            prompt=made.prompt,
        )
        a.sid = got["id"]
        print(f"judge: {a.case.name} attempt {a.n}: started")

    def observe(self, a: Attempt) -> tuple[dict[str, Any], str | None, bool]:
        from sessionorc import mail

        record = self.call("get", id=a.sid)
        ended = None
        with contextlib.suppress(FileNotFoundError):
            got = (self.home / "stages" / f"{a.sid}.json").read_text(encoding="utf-8")
            ended = json.loads(got)["outcome"]
        asked = a.case.stop and any(
            e.get("from") == a.sid and e.get("kind") == "ask" and not mail.entry_closed(e)
            for e in (self.call("inbox") or {}).get("entries") or []
        )
        return record, ended, asked

    def send(self, a: Attempt, text: str) -> None:
        try:
            self.call("send", id=a.sid, text=text)
        except Exception as e:  # noqa: BLE001 — the attempt goes on to its second ten minutes, said
            print(f"judge: {a.case.name} attempt {a.n}: the reminder was not sent: {e}", file=sys.stderr)

    def kill(self, a: Attempt) -> None:
        if a.sid:
            self.call("kill", id=a.sid)

    def session_turns(self, conversation: str) -> list[dict[str, Any]]:
        """The adapter's spend for one conversation, its subagents' included (§4.3 *Spend per turn*)."""
        from sessionorc import adapters

        spend = getattr(adapters.get(self.adapter), "spend", None)
        if spend is None or not conversation:
            return []
        got = spend(self.profile, self.cursors)
        self.cursors = got.get("cursors") or self.cursors
        self.turns += got.get("turns") or []
        mine = [t for t in self.turns if t.get("conversation") == conversation]
        return list({t.get("response") or t.get("id"): t for t in mine}.values())

    def score(self, a: Attempt) -> dict[str, Any]:
        record = self.call("get", id=a.sid)
        turns = self.session_turns(record.get("adapter_id") or "")
        start = (self.home / "stages" / f"{a.dir.name}.start").read_text(encoding="utf-8")
        checks = js.score(
            a.case,
            a.dir / "origin.git",
            start,
            a.outcome or "",
            transcripts_of(record, turns),
            a.dir / "score",
            self.box,
        )
        return result(a, checks, tokens_of(turns))

    def finish(self, a: Attempt) -> None:
        if a.dir is None or not a.dir.exists():
            return
        if self.keep:
            to = self.home / "kept" / "tests" / "judgment" / f"{a.case.name}-{a.n}"
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(a.dir, to)
        else:
            shutil.rmtree(a.dir, ignore_errors=True)


def result(a: Attempt, checks: dict[str, bool], tokens: dict[str, int] | None) -> dict[str, Any]:
    """An attempt as the record holds it: no code and no words of the model's."""
    return {
        "case": a.case.name,
        "attempt": a.n,
        "checks": checks,
        "outcome": a.outcome or "",
        "passed": all(checks.values()),
        "unfinished": not a.outcome,
        "why_unfinished": a.why,
        "minutes": round(((a.ended_at or a.created) - a.created) / 60, 1),
        "tokens": tokens,
    }


# --- the command ----------------------------------------------------------------------------------------------------


def read_version(adapter: str) -> str:
    """The tool's version, as the seat smoke reads it: before the first session."""
    import conformance

    from sessionorc import adapters

    return conformance.smoke_version(adapters.get(adapter))


def scratch_entry(adapter: str, profile: str, model: str, live: Path, env: dict[str, str]) -> dict[str, Any]:
    """The login as the scratch home declares it: its model `--model`'s, and `permission_prompts: skip` whatever its
    own word, set after the profile is read, since a smoke keeps the profile's."""
    import conformance

    entry = conformance.scratch_profile(adapter, profile, live, env=env, smoke=True)
    return {**entry, "model": model, "permission_prompts": "skip"}


def refuse_words(args: argparse.Namespace) -> None:
    """The refusals the words alone decide, before anything is read."""
    if args.seat:
        raise Refused("--seat: no seat line builds")
    if args.go and not args.model:
        raise Refused("--go needs --model, the model's full id as a session's record reports it")
    if args.model and not any(c.isdigit() for c in args.model):
        raise Refused(f"--model {args.model!r} has no digit: a family's name runs whatever version is newest that day")
    if args.again and args.brief:
        raise Refused("--again beside --brief: a comparison adds no row, so there is none to make again")
    if args.attempts is not None and args.attempts < 1 or args.at_once < 1:
        raise Refused("--attempts and --at-once are one or more")
    if args.continue_ and (args.case or args.attempts is not None):
        raise Refused("--continue takes up a whole run: not with --case or --attempts")


def run(args: argparse.Namespace, start_env: dict[str, str], home: Callable[..., Any] = ScratchHome) -> int:
    try:
        return _run(args, start_env, home)
    except Refused as e:
        print(f"judge: refused — {e}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace, start_env: dict[str, str], home: Callable[..., Any]) -> int:
    set_dir = SETS / args.role
    cases = js.load_cases(set_dir)
    records, table = ROWS / args.role, ROWS / f"{args.role}.md"
    if not cases:
        raise Refused(f"no cases under {set_dir}")
    if args.case:
        cases = [c for c in cases if c.name == args.case]
        if not cases:
            raise Refused(f"no case {args.case!r} under {set_dir}")
    partial = bool(args.case) or args.attempts is not None
    attempts = args.attempts if args.attempts is not None else ATTEMPTS
    refuse_words(args)
    if not args.go:
        for line in cost(records, len(cases), attempts, args.at_once):
            print(line)
        return 0

    import conformance

    from sessionorc import adapters, paths
    from shiftlead import profiles

    if why := conformance.refusal(start_env, args.profile):
        raise Refused(why.replace("the walk", "the run"))
    adapters.load_all()
    live = paths.home() / "profiles.yml"
    try:
        prof = profiles.load(live)[0].get(args.profile)
    except (OSError, ValueError) as e:
        raise Refused(f"{live.parent}: {e}") from None
    if prof is None:
        raise Refused(f"no login or profile {args.profile!r} in {live.parent}")
    adapter = prof.adapter
    if adapter not in adapters.names() or not adapters.has_agent(adapter):
        raise Refused(f"profile {args.profile!r} names no agent adapter in {live.parent}")
    try:
        entry = scratch_entry(adapter, args.profile, args.model, live, start_env)
    except conformance.Refused as e:
        raise Refused(str(e)) from None

    ruff = Path(sys.executable).parent / "ruff"
    box = js.Sandbox(ruff if ruff.is_file() else Path(shutil.which("ruff") or "ruff"))
    if why := box.refusal():
        raise Refused(why)
    if not table.is_file():
        raise Refused(f"no table {table}")

    template = Path(args.brief).resolve() if args.brief else None
    if template is not None and not template.is_file():
        raise Refused(f"--brief {template}: no such file")
    first = js.load_cases(set_dir)[0]
    try:
        brief = composed_hash(set_dir, first, template)
        if template is not None and brief == composed_hash(set_dir, first):
            raise Refused("--brief composes the stage's own brief: that would be a trial of the run that counts")
    except (ValueError, js.ScoreError) as e:
        raise Refused(f"the prompt cannot be composed: {e}") from None
    record: dict[str, Any] = {
        "date": datetime.now(UTC).strftime("%Y-%m-%d"),
        "profile": args.profile,
        "tool": adapter,
        "version": read_version(adapter),
        "model": args.model,
        "brief": brief,
        "set": set_hash(set_dir),
        "comparison": template is not None,
        "attempts": [],
    }
    path: Path | None = None
    if args.continue_:
        path = Path(args.continue_).resolve()
        record = take_up(path, record)
    four = (record["tool"], record["model"], record["brief"], record["set"])
    done_rows = [] if template is not None or partial else rows_of(table, *four)
    if done_rows and not args.again:
        raise Refused(
            "the table has a complete run of this tool, model, brief and set, and the first counts "
            f"(--again is the person's word):\n{done_rows[0]}"
        )
    have = {(a["case"], a["attempt"]) for a in record["attempts"]}
    todo = [Attempt(c, n) for n in range(1, attempts + 1) for c in cases if (c.name, n) not in have]
    if not todo:
        raise Refused(f"{path}: no attempt is missing")
    if path is None and not partial:
        records.mkdir(parents=True, exist_ok=True)
        path = record_path(records, record["date"], args.profile, args.model)

    def counted(got: dict[str, Any]) -> None:
        record["attempts"].append(got)
        if path is not None:
            path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        failed = [k for k, ok in got["checks"].items() if not ok]
        word = "passed" if got["passed"] else f"failed ({', '.join(failed)})"
        print(f"judge: {got['case']} attempt {got['attempt']}: {word}")

    print(f"judge: the {args.role} set ({len(cases)} cases, {len(todo)} sessions) on {args.profile}, {args.model}")
    with home(set_dir, adapter, args.profile, entry, box, template, args.keep) as host:
        stopped = run_attempts(host, todo, args.model, args.at_once, counted)
    if stopped is not None:
        print(f"judge: stopped — {stopped}. The attempts in hand are not counted, and no row is written.")
        if path is not None and record["attempts"]:
            print(f"judge: take up the rest with --continue {path}")
        return 1
    t = tally(record["attempts"])
    said = f"{t.passed} of {len(record['attempts'])} attempts passed, {t.failed_cases} cases failed on every one"
    if partial:
        print(f"judge: {said}. A part of the set: recorded nowhere.")
        return 0
    if record["comparison"]:
        print(f"judge: {said} — {COMPARISON}. {path}")
        return 0
    line = row(record, t, len(done_rows) + 1)
    table.write_text(table.read_text(encoding="utf-8").rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
    print(f"judge: {said}; the bar {'holds' if t.holds else 'does not hold'} — row written to {table}: {line}")
    return 0 if t.holds else 1


def take_up(path: Path, now: dict[str, Any]) -> dict[str, Any]:
    """The record `--continue` names, where the run it holds is this one: else refused before any session."""
    try:
        was = json.loads(path.read_text(encoding="utf-8"))
        was["attempts"] = list(was["attempts"])
        changed = [k for k in ("tool", "model", "brief", "set") if was[k] != now[k]]
        comparison = bool(was["comparison"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"--continue {path}: not a run's record ({type(e).__name__}: {e})") from None
    if comparison != now["comparison"]:
        raise Refused(
            f"--continue {path}: a comparison is taken up with its --brief"
            if comparison
            else f"--continue {path}: a run that counts is taken up with no --brief"
        )
    if changed:
        raise Refused(
            f"--continue {path}: not this run's " + ", ".join(f"{k} ({was[k]} there, {now[k]} now)" for k in changed)
        )
    return was


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--agent":
        sys.exit(serve_agent(sys.argv[2]))
    sys.exit("run it as `pdm run judge builder`")
