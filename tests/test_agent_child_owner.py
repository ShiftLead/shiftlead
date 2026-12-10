"""A test's agent child ends with the run that started it, however that run ends (TD-2067).

Every wait here is on an event, never on a time bound (TD-2733): the holder's start is a line on a pipe of its own (or
its end, an EOF), the killed run's end is its `wait`, and its child's end is its pidfd turning readable, which a zombie
does too. Under the full suite's load a start or a shutdown can take longer than any bound would allow; pytest-timeout
bounds the whole test.
"""

import contextlib
import os
import select
import signal
import subprocess
import sys

from conftest import HERE, assert_unlisted_in_real_seat, kill_private_server

from sessionorc.tmux import Tmux

HOLDER = """
import os, time

def test_hold(subprocess_agent):
    fd = int(os.environ["AO_TEST_HOLDER_FD"])
    os.write(fd, f"{subprocess_agent.proc.pid} {subprocess_agent.sock_name}\\n".encode())
    os.close(fd)
    time.sleep(120)
"""


def _read_line(fd: int) -> str:
    """The holder's one line, or what it wrote before its end (an EOF: it never got that far)."""
    got = b""
    while not got.endswith(b"\n"):
        chunk = os.read(fd, 256)
        if not chunk:
            break
        got += chunk
    return got.decode()


def _ended(pidfd: int, wait: bool) -> bool:
    """Whether the process has ended (a zombie counts): its pidfd is readable. With `wait`, block until it is."""
    p = select.poll()
    p.register(pidfd, select.POLLIN)
    return bool(p.poll(None if wait else 0))


def test_a_sigkilled_run_s_child_ends_and_a_concurrent_run_s_stays_up(subprocess_agent, tmp_path, bare):
    (tmp_path / "test_holder.py").write_text(HOLDER)
    read_end, write_end = os.pipe()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "AO_TEST_OWNER"))}
    env["AO_TEST_HOLDER_FD"] = str(write_end)
    env["PYTHONPATH"] = os.pathsep.join([str(HERE), str(HERE.parent / "src"), env.get("PYTHONPATH", "")])
    log = tmp_path / "holder.log"
    try:
        run = subprocess.Popen(
            [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "-o", "addopts=", "-q"]
            + ["--rootdir", str(tmp_path), f"--basetemp={bare / 't'}", str(tmp_path / "test_holder.py")],
            cwd=tmp_path,
            env=env,
            stdout=log.open("w"),
            stderr=subprocess.STDOUT,
            pass_fds=(write_end,),
        )
    finally:
        os.close(write_end)  # the holder's copy is the only write end left: its end is an EOF here
    pid = pidfd = sock_name = None
    try:
        line = _read_line(read_end)
        assert line.endswith("\n"), f"the holder run exited {run.wait()}:\n{log.read_text()}"
        raw_pid, sock_name = line.split()
        pid = int(raw_pid)
        pidfd = os.pidfd_open(pid)  # its parent, the holder, still runs and has not reaped it: the pid is its child's
        assert not _ended(pidfd, wait=False)
        run.send_signal(signal.SIGKILL)
        run.wait()
        assert _ended(pidfd, wait=True), "the killed run's child is still running"
        assert subprocess_agent.proc.poll() is None, "a concurrent run's child was stopped too"
        assert_unlisted_in_real_seat(bare / "t")
    finally:
        os.close(read_end)
        if run.poll() is None:
            run.kill()
            run.wait()
        if pidfd is not None:
            if not _ended(pidfd, wait=False):
                with contextlib.suppress(ProcessLookupError):
                    signal.pidfd_send_signal(pidfd, signal.SIGKILL)
            os.close(pidfd)
        if sock_name is not None:
            kill_private_server(Tmux(socket_name=sock_name))
