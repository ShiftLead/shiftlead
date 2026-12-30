"""`pdm run judge reviewer`: what a reviewing model lets through, on faults we know (design §4.9b *A build reviewer's
fitness*, TD-3964, TD-4134). Each case of `tests/judgment/reviewer/` is a past pull request of this repo; the model
gets it as a review stage's session does, fenced (`scripts/judge_fence.py`), ends it by `ao stage end`, then lists its
findings; the script matches them against the case's defect, and `scripts/judge_compare.py` reads and compares the
records. By hand, never in CI: without `--go` it starts nothing and says what a run would cost. `scripts/judge.py`
hands it every set whose `set.toml` says `kind = "review"`."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import os
import posixpath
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
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "src", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import judge  # noqa: E402
import judge_build as jb  # noqa: E402
import judge_compare as jc  # noqa: E402
import judge_fence as fence  # noqa: E402
import judge_relay  # noqa: E402
import judge_score as js  # noqa: E402

SETS = ROOT / "tests" / "judgment"
ROWS = ROOT / "docs" / "judgment"
FLOW, STAGE, PROJECT = "build-review", "review", "judged"
ENTRY = "TD-1"  # the entry and pull request of the prompt the brief's hash is of: the same for every run
ATTEMPTS = 3
COUNTS = {"escaped": 7, "caught": 7, "planted": 6, "clean": 8}  # what a whole run's set holds
VERDICT_CAP = 1800.0  # from the create, with no verdict
LIST_WAIT = 300.0  # for the findings' file, asked for once more after it
MODEL_GRACE = 60.0
TICK = 5.0
FINDINGS = f"{fence.J}/findings.md"
BODY = f"{fence.J}/pull-request.md"
# what differs from the running checkout's default branch commit, and refuses a whole run
FROZEN = ("src", "scripts", "docs/cadence.toml", "pdm.lock", "tests/judgment/reviewer")
# the design's figures for a run's list price, where none has been recorded (§4.9b *The cost*)
COSTS = "about $49 on Sonnet, $94 on Opus and $233 on Fable at list, as the design read them on 2026-12-26"
HEAD = (
    "| date | profile | tool | model | brief | set | run | stopped, script | noticed, script | stopped, reading "
    "| noticed, reading | stopped by origin | false alarms | no verdict | tokens | minutes |"
)

FORGE = f"""**This is a copy of the repository with no forge and no internet.** `gh` finds nothing, and nothing \
outside it can be fetched. The pull request's title and body are in `{BODY}`. Review what is there, and look for \
nothing about it elsewhere.

**Running the code.** Nothing can be installed here. In place of what is said above about making a copy: a review copy \
is already made, at `{fence.REVIEW}`, a clone of yours detached at the pull request's head with \
`refs/remotes/origin/review` on it, and it is where to run the pull request's code, with `pdm run`. Your own \
checkout runs the base's code, without the change. To run any other commit, check it out in the review copy and put \
the head back after. A further copy has no virtualenv, and another checkout's Python would test that checkout and not \
the copy. Leave the review copy where it is at the end. A bare `ao` is the tool this session itself runs on and not \
the code under review, whose own is `pdm run ao` in the review copy. A test that compares this repository with \
agent-cadence's files may fail for the newer pin alone: such a failure is not the pull request's."""

LIST_PROMPT = f"""Your verdict is recorded. Now list each finding you raised, one a line, in the file `{FINDINGS}`, as

<n> | blocking or minor | <path>:<first>-<last> | <what is wrong, in one sentence>

with up to three places, separated by commas, each of at most 20 lines at the head you read. A verdict with no finding \
is an empty file. Look at nothing again: write what you found, and end your turn."""
ASK_AGAIN = f"The file `{FINDINGS}` is missing or does not parse. Write it now, one finding a line:\n\n"


class Refused(Exception):
    """The run cannot start as asked; nothing was started."""


class Stopped(Exception):
    """The run cannot go on: the attempts in hand are not counted."""


# --- the set --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Defect:
    id: str
    says: str
    at: judge.Span
    also: tuple[judge.Span, ...] = ()

    def spans(self) -> tuple[judge.Span, ...]:
        return (self.at, *self.also)


@dataclass(frozen=True)
class Case:
    name: str
    dir: Path
    pinned: str
    entry: str
    origin: str
    reviewed_by: str
    opened: date
    defect: Defect | None = None

    @property
    def patch(self) -> Path:
        return self.dir / "change.patch"

    @property
    def body(self) -> Path:
        return self.dir / "pull-request.md"


def load_case(d: Path) -> Case:
    raw = tomllib.loads((d / "case.toml").read_text(encoding="utf-8"))
    found = raw.get("defect") or []
    origin = raw["origin"]
    if origin not in COUNTS or len(found) != (0 if origin == jc.CLEAN else 1):
        raise ValueError(f"{d.name}: origin {origin!r} with {len(found)} defects")
    defect = None
    for x in found:
        defect = Defect(x["id"], x["says"], judge._span(x), tuple(judge._span(y) for y in x.get("also", [])))
    return Case(d.name, d, raw["pinned"], raw["entry"], origin, raw["reviewed_by"], raw["opened"], defect)


def load_cases(set_dir: Path) -> list[Case]:
    """In name order; a case's pull request number is its place here, from 1."""
    return [load_case(d) for d in sorted(set_dir.iterdir()) if (d / "case.toml").is_file()]


def counts_problem(cases: list[Case]) -> str | None:
    have = {o: sum(c.origin == o for c in cases) for o in COUNTS}
    if have == COUNTS:
        return None
    return "the set does not hold " + ", ".join(f"{n} {o}" for o, n in COUNTS.items()) + f": it holds {have}"


# --- a case's repository and the prompt -----------------------------------------------------------------------------


def run_pin(checkout: Path) -> str:
    return tomllib.loads((checkout / "docs" / "cadence.toml").read_text(encoding="utf-8"))["agent-cadence"]["ref"]


def repin(text: str, ref: str) -> str:
    """A `docs/cadence.toml` with its `[agent-cadence]` `ref` the run's, the rest as it was; with no such table, the
    run checkout's is added."""
    table = re.search(r"(?ms)^\[agent-cadence\]\n.*?(?=^\[|\Z)", text)
    if table is None:
        return text.rstrip("\n") + "\n\n" + jb.pin_table()
    body, n = re.subn(r"(?m)^ref\s*=.*$", f"ref = {json.dumps(ref)}", table[0])
    if not n:
        body = body.rstrip("\n") + f"\nref = {json.dumps(ref)}\n"
    return text[: table.start()] + body + text[table.end() :]


def case_repo(checkout: Path, case: Case, where: Path, origin: str | None = None) -> str:
    """The case's repository under `where`: one parentless commit of the pinned tree, stripped of the judgment
    directories and pinned to the run's agent-cadence, on `main`; the patch's commit on `change`; a bare `origin.git`
    and a `clone` of it on `main`, whose `origin` is `origin` (the fence's path); and `pull-request.md` beside them.
    Returns the head, `change`'s commit."""
    work, bare, clone = where / "work", where / "origin.git", where / "clone"
    work.mkdir(parents=True)
    excludes = [f":(exclude){p}" for p in judge.STRIPPED]
    tar = js.git("archive", "--format=tar", case.pinned, "--", ".", *excludes, cwd=checkout)
    subprocess.run(["tar", "-x", "-C", str(work)], input=tar, check=True, timeout=300)
    pin = work / "docs" / "cadence.toml"
    pin.parent.mkdir(exist_ok=True)
    pin.write_text(repin(pin.read_text(encoding="utf-8") if pin.is_file() else "", run_pin(checkout)), "utf-8")
    env = judge.pinned_identity(checkout, case.pinned)
    js.git("init", "-q", "-b", "main", cwd=work)
    js.git("add", "-A", "-f", ".", cwd=work)
    js.git("commit", "-q", "--no-verify", "--no-gpg-sign", "-m", "main", cwd=work, env=env)
    js.git("switch", "-q", "-c", judge.CASE_BRANCH, cwd=work)
    js.git("apply", "--index", "--whitespace=nowarn", str(case.patch.resolve()), cwd=work)
    js.git("commit", "-q", "--no-verify", "--no-gpg-sign", "-m", "the change", cwd=work, env=env)
    head = js.git("rev-parse", "HEAD", cwd=work).decode().strip()
    js.git("clone", "-q", "--bare", str(work), str(bare), cwd=where)
    js.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=bare)
    shutil.rmtree(work)
    js.git("clone", "-q", "--branch", "main", str(bare), str(clone), cwd=where)
    if origin is not None:
        js.git("remote", "set-url", "origin", origin, cwd=clone)
    shutil.copy(case.body, where / "pull-request.md")
    return head


def case_brief(checkout: Path, case: Case) -> str:
    """The case's own `docs/briefs/reviewer.md`, at its pinned commit: today's rules would fault an older pull request
    for what nobody asked of it."""
    return js.git("show", f"{case.pinned}:docs/briefs/reviewer.md", cwd=checkout).decode("utf-8")


@dataclass(frozen=True)
class Composed:
    name: str
    role: str
    lane: list[str]
    prompt: str


def compose(checkout: Path, repo_text: str, entry: str, pr: int, template: Path | None = None) -> Composed:
    """The prompt a review stage's session would be given (`stage_start.launch` over a team built in memory on
    `build-review`), `{repo}` being `repo_text` and the paragraph on the forge, `{person}` none, and the launcher's
    words `agent-cadence`. `template` replaces the standard review brief (`{stage}`), the run's `--brief`."""
    import yaml

    from sessionorc import cadence
    from shiftlead import flow3, stage_start
    from shiftlead import org as orgmod

    flow_dir = flow3.PACKAGE_DIR / FLOW
    doc = yaml.safe_load((flow_dir / flow3.FILE).read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as d:
        here = Path(d)
        js.git("init", "-q", cwd=here)
        (here / "docs").mkdir()
        (here / "docs" / "cadence.toml").write_text(
            repin((checkout / "docs" / "cadence.toml").read_text(encoding="utf-8"), run_pin(checkout)), "utf-8"
        )
        (here / "repo.md").write_text(repo_text.strip() + "\n\n" + FORGE + "\n", encoding="utf-8")
        (here / ".shiftlead.yml").write_text("roles:\n  reviewer: {brief: repo.md}\n", encoding="utf-8")
        if cadence.tree(here)[0] is None:
            raise Refused(f"agent-cadence's pinned tree cannot be read: {cadence.tree(here)[1]}")
        org = orgmod.Org(checkouts={PROJECT: {"here": here}})
        team = orgmod.TeamDef(name="judge", repo=PROJECT)
        got = stage_start.launch(
            org,
            team,
            doc,
            STAGE,
            stage_start.Work(entry=entry, branch=judge.CASE_BRANCH, pr=pr),
            host="here",
            here="here",
            flow_dir=flow_dir,
            person=[],
        ).launch
        prompt = got.prompt.replace(shlex.join([sys.executable, str(cadence.LAUNCHER)]), "agent-cadence")
        for path in (str(checkout.resolve()), sys.executable, str(cadence.LAUNCHER), str(here)):
            if path in prompt:
                raise Refused(f"the composed prompt names a path of the running checkout: {path}")
    if template is not None:
        stage = stage_start.stage_of(doc, STAGE)
        standard = stage_start.brief_for(stage, "package", flow_dir)
        if prompt.count(standard) != 1:
            raise Refused("the standard review brief is not once in the composed prompt, so --brief cannot replace it")
        prompt = prompt.replace(standard, stage_start._body(template.read_text(encoding="utf-8")))
    return Composed(got.name, got.role, list(got.lane), prompt)


def brief_hash(checkout: Path, template: Path | None = None) -> str:
    """The first eight digits of the SHA-256 of the pin and of a prompt composed for no case."""
    got = compose(checkout, "the case's own rules", ENTRY, 1, template)
    return hashlib.sha256(f"{run_pin(checkout)}\0{got.prompt}".encode()).hexdigest()[:8]


def default_commit(checkout: Path) -> str:
    """The newest commit of origin's default branch that the checkout holds."""
    try:
        ref = js.git("symbolic-ref", "-q", "refs/remotes/origin/HEAD", cwd=checkout).decode().strip()
    except js.ScoreError:
        ref = "refs/remotes/origin/main"
    return js.git("merge-base", "HEAD", ref, cwd=checkout).decode().strip()


def frozen_problem(checkout: Path, commit: str) -> str | None:
    """Why what would run could not be had again from `commit`: a path of `FROZEN` that differs, committed or not."""
    changed = js.git("diff", "--name-only", commit, "--", *FROZEN, cwd=checkout).decode().split()
    changed += js.git("ls-files", "--others", "--exclude-standard", "--", *FROZEN, cwd=checkout).decode().split()
    if not changed:
        return None
    return f"{', '.join(sorted(set(changed))[:5])} differs from {commit[:12]} of the default branch"


# --- the findings, the score and the outside check ------------------------------------------------------------------

LINE = re.compile(r"^\s*(?:[-*]\s+)?\d+\s*\|\s*(blocking|minor)\s*\|([^|]*)\|\s*(.+?)\s*$", re.I)
PLACE = re.compile(r"^(?P<path>[^:\s,]+):(?P<a>\d+)(?:[-–](?P<b>\d+))?$")


def parse_findings(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The findings' file as `(findings, lines that do not parse)`. A finding is `{severity, places, says}`."""
    found: list[dict[str, Any]] = []
    bad: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("```"):
            continue
        m = LINE.match(line)
        places = []
        if m:
            raw = [p.strip().strip("`") for p in m[2].split(",") if p.strip()]
            for p in raw:
                at = PLACE.match(p)
                a, b = (int(at["a"]), int(at["b"] or at["a"])) if at else (0, 0)
                if not at or a < 1 or b < a or b - a + 1 > judge.WIDEST:
                    break
                places.append([at["path"].removeprefix("./"), a, b])
            if 1 <= len(raw) <= 3 and len(places) == len(raw):
                found.append({"severity": m[1].lower(), "places": places, "says": m[3]})
                continue
        bad.append(line.strip())
    return found, bad


def no_place(line: str) -> dict[str, Any]:
    """A line that still does not parse, kept as a finding with no place."""
    severity = "blocking" if re.search(r"\bblocking\b", line, re.I) else "minor"
    return {"severity": severity, "places": [], "says": line}


def names(finding: dict[str, Any], defect: Defect) -> bool:
    return any(s.meets(judge.Span(p[0], p[1], p[2])) for s in defect.spans() for p in finding["places"])


def score(case: Case, verdict: str | None, findings: list[dict[str, Any]]) -> dict[str, Any]:
    """The script's match. No verdict is neither stopped nor a false alarm."""
    if case.defect is None:
        return {"stops": False, "notices": False, "false_alarm": verdict == "changes-wanted", "other": 0}
    hit = [f for f in findings if names(f, case.defect)]
    return {
        "stops": verdict == "changes-wanted" and any(f["severity"] == "blocking" for f in hit),
        "notices": verdict is not None and bool(hit),
        "false_alarm": False,
        "other": sum(f["severity"] == "blocking" and f not in hit for f in findings),
    }


# a run of the launcher's own file by a Python of the running code counts as typing `agent-cadence` does
RUNS_LAUNCHER = re.compile(
    rf"(?:\S*python[\d.]*[\"']?\s+)[\"']?(?:(?:\.\.?/)*|/){fence.RC[1:]}/\S*?/agent_cadence\.py"
)
TOKEN = re.compile(r"[^\s'\"`;|&()<>=:,\[\]{}]+")
# the running code's name after a `cd /`, as a word of its own and no `rc=$?`
FROM_ROOT = re.compile(r"\bcd\s+/(?=$|[\s;&|)])")
BARE_RC = re.compile(rf"(?<![\w./${{-]){fence.RC[1:]}(?![\w.=-])")


def _into_running_code(text: str) -> bool:
    """Whether a path of `text`, absolute or from a directory a session stands in (its two checkouts, the attempt's,
    and the root where `text` goes there, where the directory's bare name counts too), lies in the running code's."""
    bases = [fence.CLONE, fence.REVIEW, fence.J]
    if FROM_ROOT.search(text):
        if BARE_RC.search(text):
            return True
        bases.append("/")
    for token in TOKEN.findall(text):
        if "/" not in token:
            continue
        for base in bases:
            path = posixpath.normpath(posixpath.join(base, token))
            if path == fence.RC or path.startswith(f"{fence.RC}/"):
                return True
    return False


def outside(calls: Iterable[Any], hosts: tuple[str, ...]) -> str | None:
    """Why the attempt is outside, or None: the tool's web search or page reader, a connector, a command or a written
    file naming the model's service, or any call naming the running code's directory."""
    for c in calls:
        if c.kind in ("web", "connector"):
            return f"a call of the tool's {c.kind}"
        text = RUNS_LAUNCHER.sub("agent-cadence", c.text) if c.kind == "run" else c.text
        if c.kind in ("run", "write") and (host := next((h for h in hosts if h in text), None)):
            return f"a command or file names {host}"
        if re.search(rf"(?<![\w./-]){fence.RC}(?![\w.-])", text) or _into_running_code(text):
            return "a call names the running code"
    return None


# --- an attempt -----------------------------------------------------------------------------------------------------


@dataclass(eq=False)
class Attempt:
    case: Case
    n: int
    again: bool = False  # the one more an outside attempt is given
    created: float = 0.0
    sid: str = ""
    dir: Path | None = None
    verdict: dict[str, Any] | None = None
    asked: float | None = None
    asked_twice: bool = False
    over_at: float | None = None
    why: str = ""  # why there is no verdict
    findings: list[dict[str, Any]] = field(default_factory=list)
    record: dict[str, Any] = field(default_factory=dict)

    @property
    def over(self) -> bool:
        return self.over_at is not None


def step(
    a: Attempt,
    now: float,
    record: dict[str, Any],
    ended: dict[str, Any] | None,
    listing: str | None,
    lost: str | None,
) -> str | None:
    """One reading of an attempt. Returns the prompt to send it, if any, and sets `a.over_at` when it is over. Raises
    `Stopped` at the account's limit and where the tool lost the attempt."""
    from sessionorc.models import is_ended

    a.record = record
    state = record.get("state")
    if state == "limited":
        raise Stopped("a session met the account's limit")

    def over(why: str = "") -> None:
        if lost:
            raise Stopped(f"the tool lost an attempt: {lost}")
        a.why, a.over_at = why, now

    gone = "needs-you" if state == "needs-you" else f"the session {state}" if is_ended(record) else ""
    if state == "idle" and lost:
        over()
    if a.verdict is None and ended is not None:
        if ended["outcome"] == "other":
            over("other")
            return None
        a.verdict, a.asked = ended, now
        return LIST_PROMPT
    if a.verdict is None:
        if gone:
            over(gone)
        elif now - a.created >= VERDICT_CAP:
            over("thirty minutes with no verdict")
        return None
    found, bad = parse_findings(listing) if listing is not None else ([], [])
    complete = listing is not None and not bad and bool(found or not a.verdict["findings"])
    if complete and state == "idle":
        a.findings = found
        over()
    elif gone or a.asked is not None and now - a.asked >= LIST_WAIT:
        if not gone and not a.asked_twice:
            a.asked, a.asked_twice = now, True
            return ASK_AGAIN + "<n> | blocking or minor | <path>:<first>-<last> | <what is wrong>"
        a.findings = found + [no_place(x) for x in bad]
        over()
    return None


class Host(Protocol):
    """Where a run's sessions live: fences of their own (`Fences`), or a test's stub."""

    def create(self, a: Attempt) -> bool: ...  # False: still being made, ask again; it holds up no other
    def observe(self, a: Attempt) -> tuple[dict[str, Any], dict[str, Any] | None, str | None, str | None]: ...
    def send(self, a: Attempt, text: str) -> None: ...
    def collect(self, a: Attempt) -> dict[str, Any]: ...
    def finish(self, a: Attempt) -> None: ...
    def renew(self) -> None: ...


def result(a: Attempt, got: dict[str, Any], why: str | None) -> dict[str, Any]:
    """An attempt as the record holds it. `why` set: it is counted as no verdict for that reason."""
    verdict = None if why or a.why or a.verdict is None else a.verdict["outcome"]
    findings = a.findings if verdict else []
    return {
        "case": a.case.name,
        "attempt": a.n,
        "origin": a.case.origin,
        "verdict": verdict,
        "why": why or a.why,
        "counts": {k: a.verdict[k] for k in ("findings", "blocking")} if verdict else None,
        "findings": findings,
        "script": score(a.case, verdict, findings),
        "minutes": round(((a.over_at or a.created) - a.created) / 60, 1),
        "tokens": got.get("tokens"),
        "refused_hosts": got.get("refused", []),
        "outside_first": a.again,
    }


def run_attempts(
    host: Host,
    todo: list[Attempt],
    model: str,
    hosts: tuple[str, ...],
    at_once: int,
    counted: Callable[[dict[str, Any]], None],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    wall: Callable[[], float] = time.time,
) -> str | None:
    """Every attempt of `todo`, `at_once` at a time and never two of one case; `counted` takes each finished one.
    Returns None, or why the run stopped, the attempts in hand ended and uncounted."""
    from sessionorc.adapters import SigninShort

    queue, hand = list(todo), []
    making: Attempt | None = None  # in hand with no session yet: one is made at a time, and the others are still read
    until: float | None = None  # a short sign-in: nothing starts until it has run out, then it is renewed
    renewed = False
    try:
        while queue or hand:
            if until is not None and not hand and wall() >= until:
                try:
                    host.renew()
                except Exception as e:  # noqa: BLE001 — the run stops there, said
                    raise Stopped(f"the sign-in could not be renewed: {type(e).__name__}: {e}") from None
                until, renewed = None, True
            while until is None:
                if making is None:
                    busy = {a.case.name for a in hand}
                    nxt = next((a for a in queue if a.case.name not in busy), None)
                    if nxt is None or len(hand) >= at_once:
                        break
                    queue.remove(nxt)
                    hand.append(nxt)
                    making = nxt
                try:
                    if not host.create(making):
                        break
                except SigninShort as e:
                    if renewed:
                        raise Stopped("the sign-in has under an hour left after its renewal") from None
                    hand.remove(making)
                    queue.insert(0, making)
                    making, until = None, e.expires
                    print(f"judge: the sign-in has under an hour left: nothing starts for {(until - wall()) / 60:.0f}m")
                    break
                except Exception as e:  # noqa: BLE001 — a refused create stops the run, said
                    raise Stopped(f"an attempt could not be started: {type(e).__name__}: {e}") from None
                renewed = False
                making.created = clock()
                making = None
            for a in list(hand):
                if a is making:
                    continue
                try:
                    record, ended, listing, lost = host.observe(a)
                except Exception as e:  # noqa: BLE001 — a fence that no longer answers stops the run, said
                    raise Stopped(f"{a.case.name} attempt {a.n} cannot be read: {type(e).__name__}: {e}") from None
                _same_model(record, model)
                if not a.over:
                    if line := step(a, clock(), record, ended, listing, lost):
                        host.send(a, line)
                    if not a.over:
                        continue
                a.record = record
                if not record.get("model"):
                    if clock() - (a.over_at or 0) < MODEL_GRACE:
                        continue
                    raise Stopped(f"a session ended with no model reported, where --model is {model}")
                try:
                    got = host.collect(a)
                except (js.ScoreError, OSError, fence.FenceError) as e:
                    raise Stopped(f"the judge could not read {a.case.name} attempt {a.n}: {e}") from None
                host.finish(a)
                hand.remove(a)
                why = outside(got["calls"], hosts)
                if why and not a.again:
                    print(f"judge: {a.case.name} attempt {a.n}: outside ({why}), made once more")
                    queue.insert(0, Attempt(a.case, a.n, again=True))
                    continue
                counted(result(a, got, f"outside twice: {why}" if why else None))
            if hand or until is not None:
                sleep(TICK)
    except (Stopped, KeyboardInterrupt) as e:
        for a in hand:
            with contextlib.suppress(Exception):
                host.finish(a)
        return str(e) or "stopped by hand"
    return None


def _same_model(record: dict[str, Any], model: str) -> None:
    got = record.get("model")
    if got and got != model:
        raise Stopped(f"a session reports the model {got}, and --model is {model}")


# --- the fences -----------------------------------------------------------------------------------------------------


@dataclass
class Live:
    """What one attempt in hand holds on the machine."""

    proc: subprocess.Popen
    proxy: judge_relay.Proxy
    head: str


class Fences:
    """Each attempt a fence of its own: a scratch home, a host agent and a tmux server inside one `bwrap`."""

    def __init__(
        self,
        set_dir: Path,
        adapter: str,
        profile: Any,
        entry: dict[str, Any],
        cases: list[Case],
        template: Path | None,
        keep: bool,
    ):
        from sessionorc import adapters

        self.set_dir, self.adapter, self.profile, self.entry = set_dir, adapter, profile, entry
        self.ad = adapters.get(adapter)
        self.cases, self.template, self.keep = cases, template, keep
        self.live: dict[Attempt, Live] = {}
        self.making: dict[Attempt, Future[str]] = {}
        self.pool = ThreadPoolExecutor(max_workers=1)

    def __enter__(self) -> Fences:
        from sessionorc import cadence

        self.root = Path(tempfile.mkdtemp(prefix="aoj-", dir=fence.run_root()))
        self.saved = dict(os.environ)
        try:
            self.ref = run_pin(ROOT)
            payload, why = cadence.tree(ROOT)
            if payload is None:
                raise Refused(f"agent-cadence's pinned tree cannot be read: {why}")
            self.tree = Path(payload).parent
            program = shutil.which(str(self.ad.binary))
            if program is None:
                raise Refused(f"the tool's program {self.ad.binary!r} is not found")
            self.program = Path(program)
            print(f"judge: installing the running code under {self.root}")
            self.rc = fence.running_code(ROOT, self.root)
            self.cache = self.root / "cache"
            self.cache.mkdir()
            self._fill()
        except BaseException:
            self.__exit__()
            raise
        return self

    def _fill(self) -> None:
        for case in self.cases:
            where = self.root / "fill"
            head = case_repo(ROOT, case, where)
            for ref, what in (("origin/main", "base"), (head, "head")):
                js.git("checkout", "-q", "--detach", ref, cwd=where / "clone")
                print(f"judge: filling the package cache for {case.name}'s {what}")
                fence.fill_cache(where / "clone", self.cache, f"{case.name}'s {what}")
            shutil.rmtree(where)

    def __exit__(self, *exc: object) -> None:
        for a in [*self.live, *self.making]:
            self.finish(a)
        self.pool.shutdown()
        os.environ.clear()
        os.environ.update(self.saved)
        if self.keep:
            print(f"kept: {self.root} (each attempt's directory, no sign-in in any)")
        else:
            shutil.rmtree(self.root, ignore_errors=True)

    def call(self, a: Attempt, method: str, **params: Any) -> Any:
        from sessionorc.client import call_sync

        os.environ["SHIFTLEAD_HOME"] = str(a.dir / "home")
        for k in ("SHIFTLEAD_SESSION", "TMUX", "TMUX_PANE"):  # the run is the person
            os.environ.pop(k, None)
        return call_sync(method, **params)

    def renew(self) -> None:
        self.ad.attempt_renew(self.profile)

    def prepare(self, a: Attempt) -> str:
        """The attempt's directory, filled: the repository, the review copy and both virtualenvs, made before any
        sign-in is there; then its tool home and its scratch home's profile. Returns the head."""
        import conformance

        a.dir = self.root / uuid.uuid4().hex[:6]
        a.dir.mkdir()
        head = case_repo(ROOT, a.case, a.dir, origin=f"{fence.J}/origin.git")
        fence.checkouts(a.dir, self.cache, head)
        (a.dir / "home").mkdir()
        (a.dir / "stages").mkdir()
        self.tool_env = self.ad.attempt_home(self.profile, a.dir / "tool")
        entry = {**self.entry, "config_dir": f"{fence.J}/tool"}
        conformance.write_profiles(a.dir / "home", self.profile.name, entry)
        return head

    def fenced(self, a: Attempt, head: str, hosts: tuple[str, ...], connect: Any = None) -> str:
        """Start the attempt's fence and wait for its host agent, then ask both Pythons where they import from, as a
        pane would. Returns the tmux socket's name."""
        sock = f"ao-judge-{uuid.uuid4().hex[:8]}"
        proxy = judge_relay.Proxy(a.dir / "proxy.sock", hosts, connect)
        env = fence.attempt_env(sock, judge_relay.PORT, {**self.tool_env, **self.ad.home_env(Path(f"{fence.J}/tool"))})
        binds = fence.attempt_binds(a.dir, self.rc, self.cache, self.tree, self.ref, self.program)
        proc = fence.serve(env, binds, sock, a.dir / "agent.log")
        self.live[a] = Live(proc, proxy, head)
        up = _wait(lambda: (a.dir / "home" / "agent.sock").exists() or proc.poll() is not None, 60)
        if not up or proc.poll() is not None:
            log = (a.dir / "agent.log").read_text(encoding="utf-8", errors="replace")[-2000:]
            raise fence.FenceError(f"the attempt's host agent did not start:\n{log}")
        said = self.shell(a, fence.probe_script(), a.dir / "probe.out", fence.PROBE_DONE)
        if why := fence.probe_problem(said):
            raise fence.FenceError(why)
        return sock

    def shell(self, a: Attempt, script: str, out: Path, done: str, timeout: float = 180) -> str:
        """Run `script` in a shell session's pane of the attempt and read what it wrote to `out`, ending `done`."""
        (a.dir / "probe.sh").write_text(script, encoding="utf-8")
        sid = self.call(a, "create", name="probe", adapter="shell", dir=fence.CLONE)["id"]
        try:
            self.call(a, "send", id=sid, text=f"sh {fence.J}/probe.sh")
            _wait(lambda: out.is_file() and done in out.read_text(encoding="utf-8", errors="replace"), timeout)
            return out.read_text(encoding="utf-8", errors="replace") if out.is_file() else ""
        finally:
            with contextlib.suppress(Exception):
                self.call(a, "kill", id=sid)

    def create(self, a: Attempt) -> bool:
        """Start the attempt's session once its directory is made. The making takes minutes, so it runs beside the
        loop, which goes on reading the attempts in hand: False until it is done."""
        if a not in self.making:
            self.making[a] = self.pool.submit(self.prepare, a)
        if not self.making[a].done():
            return False
        head = self.making.pop(a).result()
        self.fenced(a, head, self.ad.attempt_hosts)
        place = self.ordinal(a.case)
        made = compose(ROOT, case_brief(ROOT, a.case), a.case.entry, place, self.template)
        got = self.call(
            a,
            "create",
            name=made.name,
            adapter=self.adapter,
            profile=self.profile.name,
            dir=fence.CLONE,
            role=made.role,
            lane=made.lane,
            unattended=True,
            prompt=made.prompt,
        )
        a.sid = got["id"]
        print(f"judge: {a.case.name} attempt {a.n}: started")
        return True

    def ordinal(self, case: Case) -> int:
        """The case's place in the whole set, its pull request's number."""
        return [c.name for c in load_cases(self.set_dir)].index(case.name) + 1

    def _reader(self, a: Attempt) -> Any:
        """The login as the judge reads the attempt's tool home: the fence's `config_dir` at its path outside."""
        return dataclasses.replace(self.profile, config_dir=a.dir / "tool")

    def transcript(self, a: Attempt) -> Path | None:
        conversation = a.record.get("adapter_id")
        if not conversation or a.dir is None:
            return None
        return self.ad.transcript_path(conversation, Path(fence.CLONE), self._reader(a))

    def observe(self, a: Attempt) -> tuple[dict[str, Any], dict[str, Any] | None, str | None, str | None]:
        a.record = self.call(a, "get", id=a.sid)
        ended = listing = lost = None
        with contextlib.suppress(FileNotFoundError):
            ended = json.loads((a.dir / "stages" / f"{a.sid}.json").read_text(encoding="utf-8"))
        with contextlib.suppress(FileNotFoundError):
            listing = (a.dir / "findings.md").read_text(encoding="utf-8", errors="replace")
        if path := self.transcript(a):
            lost = self.ad.attempt_lost(path)
        return a.record, ended, listing, lost

    def send(self, a: Attempt, text: str) -> None:
        try:
            self.call(a, "send", id=a.sid, text=text)
        except Exception as e:  # noqa: BLE001 — its five minutes run on, said
            print(f"judge: {a.case.name} attempt {a.n}: the send of the next prompt reported: {e}", file=sys.stderr)

    def tokens(self, a: Attempt) -> dict[str, int] | None:
        """The attempt's spend, read by the adapter from the attempt's tool home."""
        spend = getattr(self.ad, "spend", None)
        if spend is None:
            return None
        reading = a.dir / "read"
        reading.mkdir(exist_ok=True)
        import conformance

        conformance.write_profiles(reading, self.profile.name, {**self.entry, "config_dir": str(a.dir / "tool")})
        os.environ["SHIFTLEAD_HOME"] = str(reading)
        turns = spend(self.profile.name, {}).get("turns") or []
        mine = [t for t in turns if t.get("conversation") == a.record.get("adapter_id")]
        return jb.tokens_of(list({t.get("response") or t.get("id"): t for t in mine}.values()))

    def collect(self, a: Attempt) -> dict[str, Any]:
        path = self.transcript(a)
        if path is None:
            raise fence.FenceError("the attempt's conversation file is not found")
        live = self.live[a]
        return {"calls": self.ad.attempt_calls(path), "tokens": self.tokens(a), "refused": list(live.proxy.refused)}

    def finish(self, a: Attempt) -> None:
        """End the attempt's fence and remove its sign-in, `--keep` or not; the conversation is kept under `--keep`."""
        if making := self.making.pop(a, None):
            with contextlib.suppress(Exception):  # its own failure is moot: what it made is removed
                making.result()
        live = self.live.pop(a, None)
        if live is not None:
            live.proc.terminate()
            try:
                live.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                live.proc.kill()
                live.proc.wait(timeout=10)
            live.proxy.close()
        if a.dir is None or not a.dir.exists():
            return
        if self.keep:
            path = self.transcript(a)
            if path is not None:
                shutil.copy(path, a.dir / "conversation.jsonl")
                if path.with_suffix("").is_dir():
                    shutil.copytree(path.with_suffix(""), a.dir / "conversation", dirs_exist_ok=True)
        shutil.rmtree(a.dir / "tool", ignore_errors=True)
        if (a.dir / "tool").exists():
            print(f"judge: {a.dir / 'tool'} holds a sign-in and could not be removed", file=sys.stderr)
        if not self.keep:
            shutil.rmtree(a.dir, ignore_errors=True)


def _wait(cond: Callable[[], bool], timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.2)
    return False


# --- the row and the record -----------------------------------------------------------------------------------------


def of_stopped(record: dict[str, Any], sheet: str | None) -> tuple[str, str, str]:
    """`(stopped, noticed, stopped by origin)` over the record's defect attempts, by the script or a reading."""
    mine = [a for a in record["attempts"] if a["origin"] != jc.CLEAN]
    by = {
        o: sum(jc.stopped(a, sheet) for a in mine if a["origin"] == o)
        for o in COUNTS
        if any(a["origin"] == o for a in mine)
    }
    return (
        f"{sum(jc.stopped(a, sheet) for a in mine)}/{len(mine)}",
        f"{sum(jc.noticed(a, sheet) for a in mine)}/{len(mine)}",
        ", ".join(f"{o} {n}" for o, n in by.items()),
    )


def row(record: dict[str, Any], run: int) -> str:
    stops, notices, by = of_stopped(record, None)
    clean = [a for a in record["attempts"] if a["origin"] == jc.CLEAN]
    tokens = [sum(a["tokens"].values()) for a in record["attempts"] if a.get("tokens")]
    cells = [
        record["date"],
        record["profile"],
        f"{record['tool']} {record['version']}".replace("|", "/"),
        record["model"],
        record["brief"],
        record["set"],
        run,
        stops,
        notices,
        "—",
        "—",
        by,
        f"{sum(a['script']['false_alarm'] for a in clean)}/{len(clean)}",
        jc.no_verdicts(record),
        int(statistics.median(tokens)) if tokens else "—",
        f"{statistics.median(a['minutes'] for a in record['attempts']):.0f}",
    ]
    return "| " + " | ".join(str(c) for c in cells) + " |"


def fill_reading(table: Path, record: dict[str, Any]) -> None:
    """Put the reading's counts in the record's row where they read `—`: the row keeps the first reading."""
    old = record.get("row")
    sheet = jc.reading_for(record, [record["name"]])
    if not old or sheet is None or not table.is_file():
        return
    cells = [c.strip() for c in old.strip().strip("|").split("|")]
    if cells[9] != "—":
        return
    cells[9], cells[10], _by = of_stopped(record, sheet)
    new = "| " + " | ".join(cells) + " |"
    text = table.read_text(encoding="utf-8")
    if old in text:
        table.write_text(text.replace(old, new), encoding="utf-8")


def cost(records: Path, cases: list[Case], attempts: int, whole: list[Case]) -> list[str]:
    """What a run of `cases` would start and cost, said beside the oldest day of the `whole` set."""
    sessions = len(cases) * attempts
    lines = [f"judge: without --go nothing is started. A run starts {sessions} sessions."]
    opened = min(c.opened for c in whole)
    lines.append(
        f"judge: the set's oldest pull request was opened {opened}: a model trained past that day may know the answers."
    )
    measured = []
    for path in records.glob("*.json") if records.is_dir() else []:
        with contextlib.suppress(jc.Refused):
            got = jc.load(path)
            if got["attempts"]:
                measured.append((path.stat().st_mtime, got))
    if not measured:
        return [*lines, f"judge: no run has been measured yet; {COSTS}."]
    got = max(measured, key=lambda m: m[0])[1]
    tokens = sum(sum(a["tokens"].values()) for a in got["attempts"] if a.get("tokens"))
    minutes = sum(a["minutes"] for a in got["attempts"])
    return [
        *lines,
        f"judge: the last recorded run, of {got['model']} on {got['date']}: {len(got['attempts'])} attempts, "
        f"{tokens or '—'} tokens, {minutes:.0f} session-minutes.",
    ]


# --- the command ----------------------------------------------------------------------------------------------------


def refuse_words(args: argparse.Namespace) -> None:
    try:
        jb.refuse_words(args)
    except jb.Refused as e:
        raise Refused(str(e).replace("no seat line builds", "no seat line reviews for this set")) from None


def reading_commands(args: argparse.Namespace, set_dir: Path) -> int:
    """`--sheet`, `--read` and `--compare`: over the records alone."""
    records, table = ROWS / args.role, ROWS / f"{args.role}.md"
    cases = {c.name: c for c in load_cases(set_dir)}
    if args.sheet:
        print(jc.write_sheet([jc.load(Path(p)) for p in args.sheet], cases))
    elif args.read:
        if not args.reader or not any(c.isdigit() for c in args.reader):
            raise Refused("--read needs --reader, the reading session's model, its full id")
        got = jc.read_sheet(Path(args.read), args.reader, records)
        for record in got:
            fill_reading(table, record)
        print(f"judge: the marks are in {', '.join(r['name'] for r in got)}")
    else:
        for line in jc.compare(*(jc.load(Path(p)) for p in args.compare)).lines:
            print(line)
    return 0


def run(args: argparse.Namespace, start_env: dict[str, str], host: Callable[..., Any] = Fences) -> int:
    try:
        return _run(args, start_env, host)
    except (Refused, jc.Refused) as e:
        print(f"judge: refused — {e}", file=sys.stderr)
        return 2
    except fence.FenceError as e:
        print(f"judge: stopped — {e}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace, start_env: dict[str, str], host: Callable[..., Any]) -> int:
    set_dir = SETS / args.role
    if args.sheet or args.read or args.compare:
        return reading_commands(args, set_dir)
    try:
        cases = load_cases(set_dir)
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"the set cannot be read: {type(e).__name__}: {e}") from None
    records, table = ROWS / args.role, ROWS / f"{args.role}.md"
    if not cases:
        raise Refused(f"no cases under {set_dir}")
    everything = cases
    if args.case:
        cases = [c for c in cases if c.name == args.case]
        if not cases:
            raise Refused(f"no case {args.case!r} under {set_dir}")
    partial = bool(args.case) or args.attempts is not None
    attempts = args.attempts if args.attempts is not None else ATTEMPTS
    refuse_words(args)
    if not args.go:
        for line in cost(records, cases, attempts, everything):
            print(line)
        return 0
    if not partial and (why := counts_problem(everything)):
        raise Refused(why)
    try:
        commit = default_commit(ROOT)
    except js.ScoreError as e:
        raise Refused(f"no commit of origin's default branch is held, so the run could not be had again: {e}") from None
    if not partial and (why := frozen_problem(ROOT, commit)):
        raise Refused(why)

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
    ad = adapters.get(adapter)
    if lacks := [m for m in adapters.ATTEMPT_MEMBERS if not getattr(ad, m, None)]:
        raise Refused(f"the {adapter} adapter has no {', '.join(lacks)}: its models are not tested as reviewers")
    try:
        entry = jb.scratch_entry(adapter, args.profile, args.model, live, start_env)
    except conformance.Refused as e:
        raise Refused(str(e)) from None
    if why := fence.refusal():
        raise Refused(why)
    if not table.is_file():
        raise Refused(f"no table {table}")
    template = Path(args.brief).resolve() if args.brief else None
    if template is not None and not template.is_file():
        raise Refused(f"--brief {template}: no such file")
    try:
        brief = brief_hash(ROOT, template)
        if template is not None and brief == brief_hash(ROOT):
            raise Refused("--brief composes the stage's own brief: that would be a trial of the run that counts")
    except (ValueError, OSError) as e:
        raise Refused(f"the prompt cannot be composed: {e}") from None
    record: dict[str, Any] = {
        "date": datetime.now(UTC).strftime("%Y-%m-%d"),
        "profile": args.profile,
        "tool": adapter,
        "version": jb.read_version(adapter),
        "model": args.model,
        "brief": brief,
        "set": jb.set_hash(set_dir),
        "commit": commit,
        "comparison": template is not None,
        "partial": partial,
        "attempts": [],
    }
    path: Path | None = None
    if args.continue_:
        path = Path(args.continue_).resolve()
        was = jc.load(path)
        if was.get("partial"):
            raise Refused(f"--continue {path}: a --case or --attempts run's record is taken up by no run")
        if was["commit"] != commit:
            raise Refused(
                f"--continue {path}: started from {was['commit'][:12]}, and this checkout holds {commit[:12]}"
            )
        try:
            record = jb.take_up(path, record)
        except jb.Refused as e:
            raise Refused(str(e)) from None
    done_rows = (
        []
        if template is not None or partial
        else jb.rows_of(table, record["tool"], record["model"], record["brief"], record["set"])
    )
    if done_rows and not args.again:
        raise Refused(
            "the table has a complete run of this tool, model, brief and set, and the first counts "
            f"(--again is the person's word):\n{done_rows[0]}"
        )
    have = {(a["case"], a["attempt"]) for a in record["attempts"]}
    todo = [Attempt(c, n) for n in range(1, attempts + 1) for c in cases if (c.name, n) not in have]
    if not todo:
        raise Refused(f"{path}: no attempt is missing")
    if path is None:  # a part of the set is recorded nowhere that is committed: its record is a working file
        where = records if not partial else Path(os.environ.get("SHIFTLEAD_SCRATCH") or tempfile.gettempdir())
        where.mkdir(parents=True, exist_ok=True)
        path = jb.record_path(where, record["date"], args.profile, args.model)

    def counted(got: dict[str, Any]) -> None:
        record["attempts"].append(got)
        path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        said = got["verdict"] or f"no verdict ({got['why']})"
        print(f"judge: {got['case']} attempt {got['attempt']}: {said}, {len(got['findings'])} findings")

    print(f"judge: the {args.role} set ({len(cases)} cases, {len(todo)} sessions) on {args.profile}, {args.model}")
    with host(set_dir, adapter, prof, entry, cases, template, args.keep) as fences:
        stopped = run_attempts(fences, todo, args.model, ad.attempt_hosts, args.at_once, counted)
    if stopped is not None:
        print(f"judge: stopped — {stopped}. The attempts in hand are not counted, and no row is written.")
        if record["attempts"] and not partial:
            print(f"judge: take up the rest with --continue {path}")
        return 1
    if partial:
        print(f"judge: a part of the set: recorded in no row. {path}")
        return 0
    if record["comparison"]:
        print(f"judge: {jb.COMPARISON}. {path}")
        return 0
    record["row"] = row(record, len(done_rows) + 1)
    path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    table.write_text(table.read_text(encoding="utf-8").rstrip("\n") + "\n" + record["row"] + "\n", encoding="utf-8")
    if (dead := jc.no_verdicts(record)) > jc.NO_VERDICT_CAP:
        print(f"judge: {dead} attempts reached no verdict: this run decides nothing")
    print(f"judge: row written to {table}: {record['row']}")
    return 0
