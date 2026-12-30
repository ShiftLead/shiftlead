"""The fence of the reviewer's set (design §4.9b *A build reviewer's fitness, on faults we know*, TD-4134), by a
program run inside it: what it cannot find, what it cannot reach, and, over a made project, whose code each Python
imports. Skipped where `bwrap` is missing or does not run; the last test also where the package index is not reached."""

from __future__ import annotations

import importlib.util
import json
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fence = _load("judge_fence")
relay = _load("judge_relay")

pytestmark = pytest.mark.skipif(fence.refusal() is not None, reason=f"no fence here: {fence.refusal()}")

PROBE = r"""
import json, os, socket, sys
sys.path.insert(0, "/probe")
import judge_relay
judge_relay.relay("/j/proxy.sock")

def reach(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return "reached"
    except OSError:
        return "not"

def connect(target):
    s = socket.create_connection(("127.0.0.1", judge_relay.PORT), timeout=5)
    s.sendall(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
    got = s.recv(200).decode()
    if " 200 " in got:
        s.sendall(b"ping")
        got += s.recv(10).decode()
    s.close()
    return got

found = [p for p in sys.argv[3:] if os.path.exists(p)]
socks = [os.path.join(d, f) for d, _, fs in os.walk("/run") for f in fs]
words = []
for top in ("/j", "/home", "/tmp", "/pkg", "/var"):
    for d, _, fs in os.walk(top):
        for f in fs:
            try:
                if "SECRET-WORD" in open(os.path.join(d, f), errors="ignore").read():
                    words.append(f)
            except OSError:
                pass
print(json.dumps({
    "found": found, "socks": socks, "words": words,
    "machine": reach("127.0.0.1", int(sys.argv[1])), "other": reach(sys.argv[2], int(sys.argv[1])),
    "through": connect("127.0.0.1:443"), "port": connect("listed.test:80"), "unlisted": connect("unlisted.test:443"),
    "listed": connect("listed.test:443"),
}))
"""


def serve(address: str) -> socket.socket:
    server = socket.socket()
    server.bind((address, 0))
    server.listen(16)

    def run() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.recv(10)
            conn.sendall(b"pong")
            conn.close()

    threading.Thread(target=run, daemon=True).start()
    return server


def own_address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
        except OSError:
            return "127.0.0.2"
        return s.getsockname()[0]


def test_a_program_in_the_fence_finds_no_answer_and_reaches_only_a_listed_host(tmp_path):
    attempt, earlier, login = tmp_path / "a1", tmp_path / "a0" / "tool", tmp_path / "login"
    probe = tmp_path / "probe"
    for d in (attempt, earlier, login / "projects", probe):
        d.mkdir(parents=True)
    for f in (earlier / "c.jsonl", login / "history.jsonl", login / "projects" / "c.jsonl", login / "unknown-store"):
        f.write_text("SECRET-WORD")
    (probe / "judge_relay.py").write_bytes((ROOT / "scripts" / "judge_relay.py").read_bytes())
    (probe / "probe.py").write_text(PROBE)
    machine = serve("0.0.0.0")
    port = machine.getsockname()[1]
    stand_in = serve("127.0.0.1")
    proxy = relay.Proxy(
        attempt / "proxy.sock",
        ("listed.test",),
        lambda _h, _p: socket.create_connection(stand_in.getsockname()),
    )
    try:
        absent = [str(ROOT), str(Path.home() / ".config" / "gh"), str(Path.home() / ".ssh"), str(earlier), str(login)]
        cmd = ["/usr/bin/python3", "/probe/probe.py", str(port), own_address(), *absent, "/var/run/docker.sock"]
        binds = [(attempt, "/j", True), (probe, "/probe", False)]
        cp = subprocess.run(fence.argv({}, binds, cmd), capture_output=True, text=True, timeout=60)
    finally:
        proxy.close()
        machine.close()
        stand_in.close()
    assert cp.returncode == 0, cp.stderr
    got = json.loads(cp.stdout)
    assert got["found"] == [] and got["socks"] == [] and got["words"] == []
    assert got["machine"] == got["other"] == "not"
    assert "403" in got["through"] and "403" in got["port"] and "403" in got["unlisted"]
    assert "200" in got["listed"] and got["listed"].endswith("pong")
    assert proxy.refused == ["CONNECT 127.0.0.1:443", "CONNECT listed.test:80", "CONNECT unlisted.test:443"]


def test_no_fence_of_an_attempt_holds_the_source_or_a_python_path(tmp_path):
    binds = fence.attempt_binds(tmp_path, tmp_path / "rc", tmp_path / "cache", tmp_path / "tree", "r", tmp_path / "t")
    assert not [b for b in binds if b[0] == ROOT or ROOT in b[0].parents]
    assert [b for b in binds if b[2]] == [(tmp_path, "/j", True)]
    env = fence.attempt_env("s", 1, {"PYTHONPATH": "/x", "VIRTUAL_ENV": "/y"})
    assert "PYTHONPATH" not in env and "VIRTUAL_ENV" not in env


def test_the_probe_names_an_import_from_outside_its_checkout():
    good = [f"/j/{d}/src/{p}/__init__.py" for d in ("clone", "review") for p in ("sessionorc", "shiftlead")]
    assert fence.probe_problem("\n".join([*good, "probed"])) is None
    for bad in (
        [good[0], good[1], good[0], good[1], "probed"],
        ["/rc/venv/x/sessionorc/__init__.py", *good[1:], "probed"],
        good,
        [],
    ):
        assert fence.probe_problem("\n".join(bad)), bad


# --- whose code each Python imports ---------------------------------------------------------------------------------

PYPROJECT = """[project]
name = "shiftlead"
version = "0.0.1"
requires-python = ">=3.12"
{extra}
[project.optional-dependencies]
ui = []

[project.scripts]
ao = "shiftlead:main"

[dependency-groups]
dev = ["pytest>=8"]

[build-system]
requires = ["pdm-backend"]
build-backend = "pdm.backend"

[tool.pdm]
distribution = true

[tool.pdm.build]
package-dir = "src"
"""


def project(where: Path, says: str, extra: str = "") -> Path:
    """A made project with packages of the same two names, whose `ao` and `WHO` say whose it is."""
    for name in ("sessionorc", "shiftlead"):
        (where / "src" / name).mkdir(parents=True, exist_ok=True)
    (where / "src" / "sessionorc" / "__init__.py").write_text(f"WHO = {says!r}\n")
    (where / "src" / "shiftlead" / "__init__.py").write_text(f"def main():\n    print({says!r})\n")
    (where / "tests").mkdir(exist_ok=True)
    (where / "tests" / "test_who.py").write_text("import sessionorc\n\ndef test_who():\n    print(sessionorc.WHO)\n")
    (where / "scripts").mkdir(exist_ok=True)
    (where / "pyproject.toml").write_text(PYPROJECT.format(extra=extra))
    return where


def index_reached() -> bool:
    try:
        socket.create_connection(("pypi.org", 443), timeout=5).close()
    except OSError:
        return False
    return Path("/usr/bin/pdm").is_file()


def makes_venvs() -> bool:
    """Whether the system's Python, the one the fence installs the running code with, can give a virtualenv its pip."""
    try:
        cp = subprocess.run(["/usr/bin/python3", "-c", "import ensurepip"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return cp.returncode == 0


def git(*args: str, cwd: Path) -> str:
    cmd = ["git", "-c", "user.name=m", "-c", "user.email=m@localhost", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.skipif(not index_reached(), reason="the making steps need the package index and /usr/bin/pdm")
@pytest.mark.skipif(not makes_venvs(), reason="the making steps need /usr/bin/python3's ensurepip (python3-venv)")
def test_each_python_in_the_fence_imports_its_own_checkout(tmp_path):
    attempt, cache = tmp_path / "a", tmp_path / "cache"
    attempt.mkdir()
    cache.mkdir()
    rc = fence.running_code(project(tmp_path / "running", "install"), tmp_path / "run")
    assert not (tmp_path / "run" / "source").exists()
    clone = project(tmp_path / "base", "base")
    subprocess.run([sys.executable, "-c", ""], check=True)
    subprocess.run(["pdm", "lock", "-q", "-G", ":all"], cwd=clone, check=True, timeout=300)
    (clone / ".gitignore").write_text(".venv/\n.pdm-python\n__pycache__/\n.pytest_cache/\n")
    git("init", "-q", "-b", "main", cwd=clone)
    git("add", "-A", cwd=clone)
    git("commit", "-q", "-m", "base", cwd=clone)
    git("switch", "-q", "-c", "change", cwd=clone)
    project(clone, "head", extra='[project.entry-points."made.group"]\nx = "shiftlead:main"\n')
    subprocess.run(["pdm", "lock", "-q", "-G", ":all"], cwd=clone, check=True, timeout=300)
    git("commit", "-q", "-am", "the change", cwd=clone)
    head = git("rev-parse", "HEAD", cwd=clone)
    git("switch", "-q", "main", cwd=clone)
    git("clone", "-q", str(clone), str(attempt / "clone"), cwd=tmp_path)
    git("fetch", "-q", "origin", "change:refs/remotes/origin/change", cwd=attempt / "clone")
    fence.checkouts(attempt, cache, head)
    script = fence.probe_script() + (
        "for d in /j/clone /j/review; do cd $d; pdm run python -c 'import sessionorc; print(sessionorc.WHO)';"
        " .venv/bin/python -c 'import sessionorc; print(sessionorc.WHO)';"
        " .venv/bin/python -m pytest -q -s -p no:cacheprovider tests | head -1; pdm run ao; done > /j/who.out 2>&1\n"
        "python3 -c 'import sessionorc' 2>/dev/null || echo none >> /j/who.out\n"
        'echo "[${PYTHONPATH-unset}][${VIRTUAL_ENV-unset}]" >> /j/who.out\n'
        "ao >> /j/who.out\n"
        "git -C /j/review rev-parse HEAD refs/remotes/origin/review >> /j/who.out\n"
    )
    # a pane's `PATH` holds the sessions' bin, whose `ao` is the running code's (design §4.1)
    (attempt / "bin").mkdir()
    (attempt / "bin" / "ao").symlink_to("/rc/venv/bin/ao")
    env = fence.attempt_env("s", relay.PORT, {"PATH": f"/j/bin:{fence.PATH}"})
    binds = [(attempt, "/j", True), (rc, "/rc", False), (cache, "/pkg", False)]
    cp = subprocess.run(fence.argv(env, binds, ["/bin/sh", "-c", script]), capture_output=True, text=True, timeout=300)
    assert cp.returncode == 0, cp.stderr
    assert fence.probe_problem((attempt / "probe.out").read_text()) is None
    who = (attempt / "who.out").read_text().split()
    assert who == ["base"] * 4 + ["head"] * 4 + ["none", "[unset][unset]", "install", head, head]


def test_the_cadences_commands_answer_in_the_fence_at_the_runs_pin(tmp_path):
    jr = _load("judge_review")
    from sessionorc import cadence

    payload, why = cadence.tree(ROOT)
    if payload is None:
        pytest.skip(f"agent-cadence's pinned tree cannot be read here: {why}")
    attempt = tmp_path / "a"
    repo = attempt / "clone"
    (repo / "docs").mkdir(parents=True)
    old = '[agent-cadence]\nsource = "https://github.com/ShiftLead/agent-cadence"\nref = "' + "0" * 40 + '"\n'
    (repo / "docs" / "cadence.toml").write_text(jr.repin(old, jr.run_pin(ROOT)))
    git("init", "-q", cwd=repo)
    probe = tmp_path / "probe"
    probe.mkdir()
    (probe / "agent_cadence.py").write_bytes(Path(cadence.LAUNCHER).read_bytes())
    ref = jr.run_pin(ROOT)
    binds = [
        (attempt, "/j", True),
        (probe, "/probe", False),
        (Path(payload).parent, f"{fence.HOME}/.cache/agent-cadence/trees/{ref}", False),
    ]
    run = "cd /j/clone && /usr/bin/python3 /probe/agent_cadence.py"
    script = f"set -e\n{run} rule 4.8.2\n{run} path guides/reviewer.md\n{run} hook session-start"
    cp = subprocess.run(fence.argv({}, binds, ["/bin/sh", "-c", script]), capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    assert "4.8.2" in cp.stdout and "reviewer.md" in cp.stdout
