"""The ledgers' reader (design §4.4 *A ledger is read in a process of its own*, TD-4629): `ledger.read`, run outside
the home's interpreter.

One reader is made for a pass of the repo reading, and one for a press's re-read, and it is closed with it.
`Reader.read` is `ledger.read` of one checkout; it is called from a thread and blocks it. `ProcessReader` is the host
agent's own: a child (a fresh interpreter running this module, never a fork), begun at the first ledger asked for,
spoken to in `queuereader`'s frames over its stdin and stdout, and ended with the reader. It makes one `Registry` for
its life and a `LiveReader` for each ledger. `LocalReader` reads in the caller's process, which the suite takes.

A raise inside `ledger.read` is told back as `ReadRaised`, and the child goes on. A child that cannot be begun, ends, is
of another build or gives no answer to one ledger in `ANSWER_WITHIN` is that ledger's read failed: the answer a failed
read gives, `{path, error, at}` and no archive. That child is killed, by the process object held, and the next ledger
begins a new one."""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from sessionorc import build as build_mod
from sessionorc import entryid, queuereader, stall
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb

log = logging.getLogger("shiftlead.ledgerreader")

ANSWER_WITHIN = 120.0  # seconds one ledger may take, the child's start among them, before it is killed

# `(the ledger reading, the archive's entries)`, as `ledger.read` gives them
Read = tuple[dict[str, Any], list[dict[str, Any]] | None]


class ReadRaised(Exception):
    """`ledger.read` raised in the child: `kind` the exception's type name, the message its traceback."""

    def __init__(self, kind: str, trace: str) -> None:
        super().__init__(trace)
        self.kind = kind


class ReaderFailed(Exception):
    """The child gave no answer: the words of the ledger's `error`."""


def _read_one(job: Mapping[str, Any], resolve: ledger_mod.Resolve) -> tuple[Read, float]:
    """`ledger.read` of one `job` (`Reader.read`'s), and the seconds it took."""
    start = time.perf_counter()
    with lb.prefixed(job["prefixes"]):  # a board's prose (§4.4)
        got = ledger_mod.read(
            job["root"], job["now"], with_history=job["with_history"], resolve=resolve,
            live=ledger_mod.LiveReader(job["root"], job["live"]), branch=job["branch"],
        )  # fmt: skip
    return got, time.perf_counter() - start


class Reader:
    """One pass's reader, or one press's. `roots` are the registry's checkouts, among which `<repo>#TD-n` resolves;
    `built` is the host agent's build."""

    def __init__(self, built: Mapping[str, Any], roots: list[str]) -> None:
        self.build = dict(built)
        self.roots = list(roots)

    def __enter__(self) -> Reader:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def read(self, root: str, now: datetime, *, with_history: bool, live: str | None, branch: str | None) -> Read:
        """`ledger.read` of the checkout at `root`; `live` is its repo's live commit, None where none is known."""
        job = {
            "root": root,
            "now": now,
            "with_history": with_history,
            "live": live,
            "branch": branch,
            "prefixes": entryid.prefixes_of(Path(root).name),
        }
        try:
            got, took = self._read(job)
        except ReaderFailed as e:
            log.warning("the ledger of %s was not read: %s", root, e)
            return {"path": ledger_mod.ledger_path(root), "error": str(e), "at": now.isoformat()}, None
        stall.spent.ledger_read(took)
        return got

    def _read(self, job: Mapping[str, Any]) -> tuple[Read, float]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class LocalReader(Reader):
    """A reader that reads in the caller's process: the suite's."""

    def __init__(self, built: Mapping[str, Any], roots: list[str]) -> None:
        super().__init__(built, roots)
        self.resolve = ledger_mod.Registry(self.roots)

    def _read(self, job: Mapping[str, Any]) -> tuple[Read, float]:
        return _read_one(job, self.resolve)


class ProcessReader(Reader):
    """The host agent's reader: the child, held from its first ledger to `close` or its first failure."""

    def __init__(self, built: Mapping[str, Any], roots: list[str], *, within: float = ANSWER_WITHIN) -> None:
        super().__init__(built, roots)
        self.within = within
        self.argv = [sys.executable, "-P", "-m", __spec__.name]  # -P: never a module of the agent's directory
        self.proc: subprocess.Popen[bytes] | None = None

    def _read(self, job: Mapping[str, Any]) -> tuple[Read, float]:  # noqa: C901 — TD-3722
        fresh = self.proc is None
        if fresh:
            try:
                self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            except OSError as e:  # its stderr is the home's own, the journal
                raise ReaderFailed(f"the ledger's reader could not be started: {e}") from e
        proc = self.proc
        assert proc is not None
        silent = threading.Event()

        def kill() -> None:  # ends a write or a read blocked on the child
            silent.set()
            proc.kill()

        bound = threading.Timer(self.within, kill)
        bound.daemon = True
        bound.start()
        try:
            if fresh:
                hello = self._receive(proc)
                if hello != ("hello", self.build):
                    # begun between a promote's install and the agent's restart, so of another build than the agent
                    raise ReaderFailed(f"the ledger's reader is of another build than the agent: {hello!r}")
                self._send(proc, ("begin", self.roots, entryid.named_repos()))
            self._send(proc, ("read", dict(job)))
            return self._answer(proc)
        except ReadRaised:
            raise
        except Exception as e:  # a pickle that will not load too: whatever it was, this child is not asked again
            self._kill()
            if silent.is_set():
                raise ReaderFailed(f"the ledger's reader gave no answer in {self.within:g} s") from e
            if isinstance(e, ReaderFailed):
                raise
            raise ReaderFailed(f"the ledger's reader failed: {type(e).__name__}: {e}") from e
        except BaseException:  # an interrupt: the child's messages are no longer in step
            self._kill()
            raise
        finally:
            bound.cancel()

    def _answer(self, proc: subprocess.Popen[bytes]) -> tuple[Read, float]:
        kind, *said = self._receive(proc)
        if kind == "raised":
            raise ReadRaised(*said)
        if kind != "reading":
            raise ReaderFailed(f"the ledger's reader said {kind!r}")
        led = said[0]
        _, archived = self._receive(proc)
        _, took = self._receive(proc)
        return (led, archived), took

    @staticmethod
    def _send(proc: subprocess.Popen[bytes], message: Any) -> None:
        assert proc.stdin is not None
        proc.stdin.write(queuereader.frame(message))
        proc.stdin.flush()

    @staticmethod
    def _receive(proc: subprocess.Popen[bytes]) -> Any:
        assert proc.stdout is not None
        message = queuereader.read_message(proc.stdout)  # our own child's, over a pipe nobody else holds
        if message is None:
            raise ReaderFailed("the ledger's reader ended with no answer")
        return message

    def _kill(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        proc.kill()  # the process held, never one found by name
        self._reap(proc)

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            self._reap(proc)

    @staticmethod
    def _reap(proc: subprocess.Popen[bytes]) -> None:
        """Close the child's pipes, which ends it, and wait for it; one that does not end is killed."""
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):  # a flush into a child already gone
                    pipe.close()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            log.warning("the ledger's reader did not end when its input closed: killed")
            proc.kill()
            proc.wait()


# what the host agent makes its readers with; the tests put `LocalReader` here
READER: Callable[[Mapping[str, Any], list[str]], Reader] = ProcessReader


def serve(taken: BinaryIO, given: BinaryIO) -> None:
    """The child's loop, until its input ends: its reader's close, or the host agent's end."""

    def say(message: Any) -> None:
        given.write(queuereader.frame(message))
        given.flush()

    say(("hello", build_mod.info()))
    resolve: ledger_mod.Registry | None = None
    while (message := queuereader.read_message(taken)) is not None:
        if message[0] == "begin":
            _, roots, named = message
            entryid.take_named(named)
            resolve = ledger_mod.Registry(roots)
            continue
        assert message[0] == "read" and resolve is not None, message[0]
        try:
            (led, archived), took = _read_one(message[1], resolve)
        except Exception as e:  # noqa: BLE001 — told back with its traceback, and the reader goes on
            say(("raised", type(e).__name__, traceback.format_exc()))
            continue
        say(("reading", led))
        say(("archived", archived))
        say(("done", took))


def main() -> None:
    # the messages come on a descriptor no `git` run here inherits, and whose own stdin is empty
    taken = os.fdopen(os.dup(0), "rb")
    with open(os.devnull, "rb") as null:
        os.dup2(null.fileno(), 0)
    queuereader.run_child(lambda given: serve(taken, given))


if __name__ == "__main__":
    main()
