"""The Queue's reader (design §4.4 *What a build costs*, *The pass runs in a process of its own*, TD-4314): the
derivation `queue.reading`, run outside the home's event loop.

The home holds a `Reader`. At each pass it takes in one step what the reading is derived from, sends the reader what
it needs, and gets back the parts of the reading that moved since the last ones. `ProcessReader` is the home's own: a
child of the host agent (a fresh interpreter running this module, never a fork), spoken to in length-prefixed pickles
over its stdin and stdout. `LocalReader` derives in the caller's process, which the agent's tests take, so no suite
starts a child for each agent it makes. Both derive with `Deriver`.

Sent at each pass, pickled in the pass's first step, since the loop changes them in place: the records, the person
inbox, the handed asks, the full disk spells, the host's name, the clock and the doing log. Sent only when it moved,
and kept by the reader: each repo's reading (with the press marks laid over it) and its closed entries, which are
replaced and never changed, so each is pickled in a step of its own. *Moved* is that the object is not the one last
sent, which the home holds so that no other takes its identity.

A pass that has no answer in `ANSWER_WITHIN` of the home's own turns is ended (`answer_limit`).

A raise inside `queue.reading` is told back as `DerivationFailed`, and the reader goes on. Any other failure ends the
reader, on either side: what one side counts as sent the other may not hold, and a part so lost would stay stale."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import pickle
import signal
import struct
import sys
import time
import traceback
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any, BinaryIO

from sessionorc import build as build_mod
from sessionorc import entryid
from sessionorc import queue as queue_mod
from sessionorc import reading as reading_mod

log = logging.getLogger("shiftlead.queue")

ANSWER_WITHIN = 20.0  # seconds of the loop's turns a pass may take before the child is killed
ANSWER_WAIT = 1.0  # seconds each of the waits `ANSWER_WITHIN` is counted in
_LENGTH = struct.Struct(">Q")  # each message: its pickle's length, then the pickle
AT = "at"  # the reading's one key that is not a part: it moves at every pass


class DerivationFailed(Exception):
    """`queue.reading` raised in the child: its traceback's text. The reader goes on with what it was sent."""


class ReaderFailed(Exception):
    """The child answered with something that is no answer: another build's hello, or an end of its output."""


@contextlib.asynccontextmanager
async def answer_limit(within: float) -> AsyncIterator[None]:
    """`asyncio.timeout(within)`, but counted in waits of `ANSWER_WAIT`, each begun once the one before has ended on the
    loop (design §4.4 *The home's own stall is never the reader's silence*, TD-4970): a stall of the home's loop, of any
    length, uses up one wait, and the loop takes in what came during it before the next ends. It runs in the caller's
    own task, so what is awaited under it stays in the caller's timed section."""
    loop = asyncio.get_running_loop()
    async with asyncio.timeout(None) as limit:

        def wait(left: float) -> None:
            nonlocal timer
            if left <= 0:
                limit.reschedule(loop.time())
            else:
                step = min(ANSWER_WAIT, left)
                timer = loop.call_later(step, wait, left - step)

        timer: asyncio.TimerHandle
        wait(within)
        try:
            yield
        finally:
            timer.cancel()


def frame(message: Any) -> bytes:
    data = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    return _LENGTH.pack(len(data)) + data


class Deriver:
    """The reading side of a reader: what it was sent, and the parts of the last reading it gave."""

    def __init__(self) -> None:
        self.repos: dict[str, Mapping[str, Any]] = {}
        self.archived: dict[str, list[dict[str, Any]]] = {}
        self.last: dict[str, Any] = {}

    def take(self, kind: str, root: str, value: Any) -> None:
        """One message of what moved: `repo`, `archived` (None for none) or `drop`."""
        if kind == "repo":
            self.repos[root] = value
            entryid.learn({root: value})  # the repo's id prefixes, before anything derives from it
        elif kind == "archived":
            if value is None:
                self.archived.pop(root, None)
            else:
                self.archived[root] = value
        elif kind == "drop":
            self.repos.pop(root, None)
            self.archived.pop(root, None)
        else:
            raise ReaderFailed(f"no message of kind {kind!r}")

    def derive(self, job: Mapping[str, Any]) -> tuple[dict[str, Any], str, float]:
        """`queue.reading` of what was sent and `job`: the parts that differ from the last ones given, the reading's
        `at`, and the seconds the derivation took. A raise leaves the parts kept as they were."""
        repos = {root: self.repos[root] for root in job["roots"]}  # the home's order
        start = time.perf_counter()
        with reading_mod.one_reading():  # its indexes are made once, not for every row (TD-3580)
            got = queue_mod.reading(
                repos, job["records"], job["now"], doing=job["doing"], questions=job["questions"],
                archived=self.archived, host=job["host"], handed=job["handed"], disk_full=job["disk_full"],
            )  # fmt: skip
        took = time.perf_counter() - start
        at = got.pop(AT)
        parts = {k: v for k, v in got.items() if k not in self.last or self.last[k] != v}
        self.last = got
        return parts, at, took


class Reader:
    """The home's side: what it has sent, and the reader's last reading (`last`, parts without `at`), which the parts
    that did not move are kept from."""

    def __init__(self) -> None:
        self._forget()

    def _forget(self) -> None:
        self.sent_repos: dict[str, Mapping[str, Any]] = {}
        self.sent_archived: dict[str, list[dict[str, Any]]] = {}
        self.last: dict[str, Any] = {}

    def moved(
        self, repos: Mapping[str, Mapping[str, Any]], archived: Mapping[str, list[dict[str, Any]]]
    ) -> list[tuple[str, str, Any]]:
        """The messages that bring the reader up to `repos` and `archived`, which are then what was sent."""
        out: list[tuple[str, str, Any]] = []
        for root in [r for r in self.sent_repos if r not in repos]:
            out.append(("drop", root, None))
            del self.sent_repos[root]
            self.sent_archived.pop(root, None)
        for root, reading in repos.items():
            if self.sent_repos.get(root) is not reading:
                out.append(("repo", root, reading))
                self.sent_repos[root] = reading
            closed = archived.get(root)
            if self.sent_archived.get(root) is not closed:
                out.append(("archived", root, closed))
                if closed is None:
                    del self.sent_archived[root]
                else:
                    self.sent_archived[root] = closed
        return out

    async def read(
        self,
        repos: Mapping[str, Mapping[str, Any]],
        archived: Mapping[str, list[dict[str, Any]]],
        job: dict[str, Any],
    ) -> tuple[dict[str, Any], bool, float]:
        """One pass: the reading (a new mapping of the kept parts and the new), whether any part moved, and the
        seconds the derivation took. `repos` and `archived` must not be changed by the caller afterwards; `job`'s
        objects may be, once the first await is reached. Nobody may write into the reading returned: a part of it is
        served again by the next pass."""
        try:
            parts, at, took = await self._exchange(repos, archived, {**job, "roots": list(repos)})
        except DerivationFailed:
            raise
        except BaseException:  # a cancel too: what was sent and what was taken in may now differ
            self.end()
            raise
        self.last = {**self.last, **parts}
        return {**self.last, AT: at}, bool(parts), took

    async def _exchange(
        self,
        repos: Mapping[str, Mapping[str, Any]],
        archived: Mapping[str, list[dict[str, Any]]],
        job: dict[str, Any],
    ) -> tuple[dict[str, Any], str, float]:
        raise NotImplementedError

    def end(self) -> None:
        """Forget the reader: the next pass is sent everything."""
        self._forget()

    async def close(self) -> None:
        self.end()


class LocalReader(Reader):
    """A reader that derives in this process, with no await: the agent's tests'."""

    def __init__(self, built: Mapping[str, Any] | None = None) -> None:
        super().__init__()
        self.deriver = Deriver()

    def _forget(self) -> None:
        super()._forget()
        self.deriver = Deriver()

    async def _exchange(
        self,
        repos: Mapping[str, Mapping[str, Any]],
        archived: Mapping[str, list[dict[str, Any]]],
        job: dict[str, Any],
    ) -> tuple[dict[str, Any], str, float]:
        for message in self.moved(repos, archived):
            self.deriver.take(*message)
        try:
            return self.deriver.derive(job)
        except Exception as e:
            raise DerivationFailed(traceback.format_exc()) from e


class ProcessReader(Reader):
    """The home's reader: a child begun at the first pass and kept, ended at any failure but the derivation's own."""

    def __init__(self, built: Mapping[str, Any] | None = None, *, within: float = ANSWER_WITHIN) -> None:
        super().__init__()
        self.build = dict(built or {})
        self.within = within
        self.argv = [sys.executable, "-P", "-m", __spec__.name]  # -P: never a module of the agent's directory
        self.proc: asyncio.subprocess.Process | None = None
        self._ending: list[asyncio.subprocess.Process] = []  # killed, not yet reaped

    async def _exchange(
        self,
        repos: Mapping[str, Mapping[str, Any]],
        archived: Mapping[str, list[dict[str, Any]]],
        job: dict[str, Any],
    ) -> tuple[dict[str, Any], str, float]:
        if self.proc is not None and self.proc.returncode is not None:
            log.warning("the queue's reader ended (exit %s): another is begun", self.proc.returncode)
            self.end()
        head = frame(("derive", job))  # before the first await: what the loop changes in place is taken now
        messages = self.moved(repos, archived)
        async with answer_limit(self.within):
            if self.proc is None:
                await self._begin()
            for message in messages:  # one step each, the loop let go between them
                await self._send(frame(message))
                await asyncio.sleep(0)
            await self._send(head)
            parts: dict[str, Any] = {}
            while True:
                kind, *said = await self._receive()
                if kind == "part":
                    parts[said[0]] = said[1]
                    await asyncio.sleep(0)  # each part is taken in in a step of its own
                elif kind == "done":
                    return parts, said[0], said[1]
                elif kind == "error":
                    raise DerivationFailed(said[0])
                else:
                    raise ReaderFailed(f"the queue's reader said {kind!r}")

    async def _begin(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )  # its stderr is the home's own, the journal
        hello = await self._receive()
        if hello != ("hello", self.build):
            # begun between a promote's install and the agent's restart, so of another build than the agent
            raise ReaderFailed(f"the queue's reader is of another build than the agent: {hello!r}")

    async def _send(self, data: bytes) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write(data)
        await self.proc.stdin.drain()

    async def _receive(self) -> Any:
        assert self.proc is not None and self.proc.stdout is not None
        try:
            (length,) = _LENGTH.unpack(await self.proc.stdout.readexactly(_LENGTH.size))
            data = await self.proc.stdout.readexactly(length)
        except asyncio.IncompleteReadError as e:
            raise ReaderFailed("the queue's reader ended with no answer") from e
        return pickle.loads(data)  # our own child's, over a pipe nobody else holds

    def end(self) -> None:
        super().end()
        proc, self.proc = self.proc, None
        if proc is None:
            return
        if proc.stdin is not None:
            proc.stdin.close()
        with contextlib.suppress(ProcessLookupError):
            proc.kill()  # the process held, never one found by name
        self._ending = [p for p in self._ending if p.returncode is None] + [proc]

    async def close(self) -> None:
        self.end()
        for proc in self._ending:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), 5)
        self._ending = []


# what the host agent makes its reader with; the tests put `LocalReader` here
READER: Callable[[Mapping[str, Any]], Reader] = ProcessReader


def read_message(stream: BinaryIO) -> Any:
    """The next message, or None at the stream's end."""
    head = stream.read(_LENGTH.size)
    if len(head) < _LENGTH.size:
        return None
    (length,) = _LENGTH.unpack(head)
    data = stream.read(length)
    return pickle.loads(data) if len(data) == length else None


def serve(taken: BinaryIO, given: BinaryIO) -> None:
    """The child's loop, until its input ends: the host agent's stop, however it stops."""

    def say(message: Any) -> None:
        given.write(frame(message))
        given.flush()

    say(("hello", build_mod.info()))
    deriver = Deriver()
    while (message := read_message(taken)) is not None:
        if message[0] != "derive":
            deriver.take(*message)  # a raise here ends the child: what it holds is no longer what was sent
            continue
        try:
            parts, at, took = deriver.derive(message[1])
        except Exception:  # noqa: BLE001 — told back with its traceback, and the reader goes on
            say(("error", traceback.format_exc()))
            continue
        for name, value in parts.items():
            say(("part", name, value))
        say(("done", at, took))


def run_child(serving: Callable[[BinaryIO], None]) -> None:
    """A reader child's life: `serving` is handed the stream its messages go out on, and the process ends with it."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # a Ctrl+C at the agent's terminal: its end is its stdin's
    given = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # a stray print goes to the journal, never into the messages
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(name)s: %(message)s")
    with contextlib.suppress(BrokenPipeError):  # the agent went while an answer was written
        serving(given)
    os._exit(0)  # nothing to tidy, and no flush of a pipe nobody reads


def main() -> None:
    run_child(lambda given: serve(sys.stdin.buffer, given))


if __name__ == "__main__":
    main()
