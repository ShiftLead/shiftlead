"""The fence one attempt of the reviewer's set runs in (design §4.9b *A build reviewer's fitness, on faults we know*,
TD-4134): a `bwrap` whose file system is made from a list and whose network is its own, the steps that fill it (the
running code, the two checkouts' virtualenvs, the package cache), and what is asked of a session's environment before
its prompt. Imported by `scripts/judge_review.py`; it starts nothing on import."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path

J = "/j"  # the attempt's directory
RC = "/rc"  # the running code: a virtualenv of its own and a copy of `scripts/`
PKG = "/pkg"  # the package cache
TOOL = "/tool/bin"  # the tool's program
HOME = "/home/judge"
CLONE, REVIEW = f"{J}/clone", f"{J}/review"
# what the making step copies of the running checkout, and no attempt's fence holds
SOURCE = ("pyproject.toml", "README.md", "LICENSE", "src", "scripts")
MAKE_TIMEOUT = 900.0
PATH = f"{TOOL}:/usr/bin:/bin"


class FenceError(Exception):
    """The fence or a step inside it failed: the judge's own fault, so no attempt is counted."""


Bind = tuple[Path, str, bool]  # (the machine's path, the fence's, writable)


def argv(env: Mapping[str, str], binds: Iterable[Bind], command: list[str], network: bool = False) -> list[str]:
    """`command` under `bwrap`: `/usr` and `/etc` read-only, a new `/proc` and `/dev`, all else empty but for
    `binds`; its own network unless `network` (a making step, before any sign-in is there)."""
    out = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    out += ["--proc", "/proc", "--dev", "/dev", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
    for link, target in (("/bin", "usr/bin"), ("/sbin", "usr/sbin"), ("/lib", "usr/lib"), ("/lib64", "usr/lib64")):
        out += ["--symlink", target, link]
    for empty in ("/tmp", "/run", "/home", "/var"):
        out += ["--tmpfs", empty]
    if network:  # `/etc/resolv.conf` is a link into `/run`
        out += ["--share-net", "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve"]
    for src, dst, writable in binds:
        out += ["--bind" if writable else "--ro-bind", str(src), dst]
    base = {"PATH": PATH, "HOME": HOME, "LANG": "C.UTF-8", "TERM": "xterm-256color", "PDM_CHECK_UPDATE": "0"}
    for k, v in {**base, **env}.items():
        out += ["--setenv", k, v]
    return [*out, "--", *command]


def refusal() -> str | None:
    """Why no fence can be made here, or None."""
    if shutil.which("bwrap") is None:
        return "bwrap is not installed: without it nothing keeps a session from the answers"
    try:
        cp = subprocess.run(argv({}, [], ["/bin/true"]), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return f"bwrap does not run: {e}"
    return None if cp.returncode == 0 else f"bwrap does not run: {cp.stderr.strip()[:300]}"


def _make(env: Mapping[str, str], binds: list[Bind], script: str, what: str) -> None:
    """One making step: a shell script in the fence's file system, with the machine's network and no sign-in."""
    try:
        cp = subprocess.run(
            argv(env, binds, ["/bin/sh", "-ec", script], network=True),
            capture_output=True,
            text=True,
            timeout=MAKE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise FenceError(f"{what}: {e}") from None
    if cp.returncode:
        tail = "\n".join((cp.stdout + cp.stderr).strip().splitlines()[-15:])
        raise FenceError(f"{what} exited {cp.returncode}:\n{tail}")


def running_code(checkout: Path, run: Path) -> Path:
    """The running code, made once a run: `checkout` installed, not linked, into a virtualenv at `RC`, and a copy of
    its `scripts/` beside it. The source copy the step is given is removed with the step."""
    source, rc = run / "source", run / "rc"
    source.mkdir(parents=True)
    rc.mkdir()
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", ".ruff_cache")
    try:
        for name in SOURCE:
            path = checkout / name
            if path.is_dir():
                shutil.copytree(path, source / name, ignore=skip)
            elif path.is_file():
                shutil.copy(path, source / name)
        _make(
            {},
            [(rc, RC, True), (source, "/src", True)],
            f"/usr/bin/python3 -m venv {RC}/venv\n{RC}/venv/bin/pip -q install '/src[ui]'\ncp -r /src/scripts {RC}/",
            "installing the running code",
        )
    finally:
        shutil.rmtree(source, ignore_errors=True)
    return rc


SYNC = "pdm sync -q -G ui -G dev"


def _pdm_env() -> dict[str, str]:
    return {"PDM_CACHE_DIR": f"{PKG}/pdm"}


def fill_cache(tree: Path, cache: Path, what: str) -> None:
    """Fill the package cache with what the lock file of `tree` asks for, in a virtualenv thrown away with it."""
    _make(_pdm_env(), [(tree, CLONE, True), (cache, PKG, True)], f"cd {CLONE}\n{SYNC}", f"the cache, {what}")


def checkouts(attempt: Path, cache: Path, head: str) -> None:
    """The attempt's review copy, by the commands a review stage's prompt gives, and a virtualenv for it and for the
    clone, each from its own lock file."""
    script = (
        f"git clone -q {CLONE} {REVIEW}\n"
        f"git -C {REVIEW} checkout -q --detach {head}\n"
        f"git -C {REVIEW} update-ref refs/remotes/origin/review {head}\n"
        f"cd {CLONE}\n{SYNC}\ncd {REVIEW}\n{SYNC}"
    )
    _make(_pdm_env(), [(attempt, J, True), (cache, PKG, True)], script, "the review copy and the virtualenvs")


def attempt_binds(attempt: Path, rc: Path, cache: Path, tree: Path, ref: str, program: Path) -> list[Bind]:
    """What an attempt's fence holds beside the system: its own directory, the running code, the package cache,
    agent-cadence's tree at the run's pin where the launcher looks for it, and the tool's program."""
    return [
        (attempt, J, True),
        (rc, RC, False),
        (cache, PKG, False),
        (tree, f"{HOME}/.cache/agent-cadence/trees/{ref}", False),
        (program.resolve(), f"{TOOL}/{program.name}", False),
    ]


def attempt_env(sock: str, port: int, extra: Mapping[str, str]) -> dict[str, str]:
    """The fence's environment, which its host agent and every pane get: the attempt's home and tmux server, the way
    out, and what the tool asks for. No `PYTHONPATH` and no `VIRTUAL_ENV` (§ *Today's code and the case's*)."""
    proxy = f"http://127.0.0.1:{port}"
    env = {
        "SHIFTLEAD_HOME": f"{J}/home",
        "SHIFTLEAD_TMUX_SOCKET": sock,
        "AGENT_CADENCE_REG_DIR": f"{J}/home",
        "HTTPS_PROXY": proxy,
        "https_proxy": proxy,
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
        **_pdm_env(),
        **extra,
    }
    for k in ("PYTHONPATH", "VIRTUAL_ENV"):
        env.pop(k, None)
    return env


def serve(env: Mapping[str, str], binds: list[Bind], sock: str, log: Path) -> subprocess.Popen:
    """Start the fence with the relay and the attempt's host agent inside it; its output goes to `log`."""
    command = [f"{RC}/venv/bin/python", f"{RC}/scripts/judge_inside.py", sock]
    with log.open("wb") as f:
        return subprocess.Popen(argv(env, binds, command), stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)


PROBE_PY = "import sessionorc, shiftlead; print(sessionorc.__file__); print(shiftlead.__file__)"
PROBE_DONE = "probed"


def probe_script() -> str:
    """Asks the clone's Python and the review copy's where the two packages are, into `J/probe.out`."""
    lines = [f"cd {d} && {d}/.venv/bin/python -c '{PROBE_PY}'" for d in (CLONE, REVIEW)]
    return "{\n" + "\n".join(lines) + f"\necho {PROBE_DONE}\n}} > {J}/probe.out 2>&1\n"


def probe_problem(said: str) -> str | None:
    """Why the probe's output is not each checkout's own two packages, or None."""
    lines = said.strip().splitlines()
    want = [f"{d}/src/{p}/" for d in (CLONE, REVIEW) for p in ("sessionorc", "shiftlead")]
    if len(lines) == 5 and lines[4] == PROBE_DONE and all(x.startswith(w) for x, w in zip(lines, want, strict=False)):
        return None
    return "a checkout's Python imports from outside its own checkout:\n" + said.strip()


def run_root(need: int = 48) -> str:
    """Where a run's directories go: the session's scratch where a unix socket under it stays within 107 bytes,
    else `/tmp`."""
    scratch = os.environ.get("SHIFTLEAD_SCRATCH")
    if scratch and os.path.isdir(scratch) and len(os.fsencode(scratch)) + need <= 107:
        return scratch
    return "/tmp"
