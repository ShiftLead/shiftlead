"""A link's pipe held to a rate, both ways, for the terminal-over-the-link tests (TD-4447):
`python _throttle.py <bytes a second> <command>...` runs the command and copies this process's stdin to it and its
stdout back, each no faster than the rate, holding little of its own."""

import os
import subprocess
import sys
import threading
import time


def copy(src: int, dst: int, rate: float, done) -> None:
    step = max(256, int(rate / 50))
    due = time.monotonic()
    try:
        while data := os.read(src, step):
            view = memoryview(data)
            while view:
                view = view[os.write(dst, view) :]
            due = max(due, time.monotonic() - 0.05) + len(data) / rate
            time.sleep(max(0.0, due - time.monotonic()))
    except OSError:
        pass
    finally:
        done()


def main() -> int:
    rate = float(sys.argv[1])
    child = subprocess.Popen(sys.argv[2:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    up = threading.Thread(target=copy, args=(0, child.stdin.fileno(), rate, child.stdin.close), daemon=True)
    up.start()
    copy(child.stdout.fileno(), 1, rate, lambda: None)
    child.kill()
    return child.wait()


if __name__ == "__main__":
    sys.exit(main())
