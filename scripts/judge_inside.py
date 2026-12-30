"""The first process of an attempt's fence (design §4.9b *A build reviewer's fitness*): `judge_inside.py <tmux
socket>` offers the way out on the loopback, then runs the attempt's host agent as a child until it ends or this is
signalled. Run by the running code's Python, from the fence's copy of `scripts/`."""

from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import judge_relay  # noqa: E402

SOCKET = "/j/proxy.sock"


def main(argv: list[str]) -> int:
    judge_relay.relay(SOCKET)
    child = subprocess.Popen([sys.executable, str(HERE / "judge_agent.py"), argv[0]])
    signal.signal(signal.SIGTERM, lambda *_: child.send_signal(signal.SIGTERM))
    return child.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
