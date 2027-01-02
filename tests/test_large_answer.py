"""A large answer is sent by a thread, not by the loop (design §4.4, TD-4971).

The loop sends about 200 KB each time it comes round, so an answer of some MB waited behind each of its holds in
turn. These hold what the thread must keep: the same bytes in the same order, nothing mixed into a subscribed
connection, and no thread held by a client that has gone or stopped taking, or past the agent's stop.

In-process, on a private tmux server and a temp home, as `test_agent_gone_client` runs the agent. The clients are
plain blocking sockets, so what they do not read stays unread."""

import asyncio
import contextlib
import json
import socket
import threading
import time

import pytest
from conftest import kill_private_server, private_socket_name, wait_for

from sessionorc import bigsend, paths
from sessionorc.agent import HostAgent
from sessionorc.tmux import Tmux

pytestmark = pytest.mark.integration

BIG = 4 * 1024 * 1024  # under the line limit, and some twenty of the socket's buffers


def body(n: int) -> str:
    """`n` bytes whose every part says where it stands, so a piece lost, doubled or moved changes them."""
    return "".join(f"{i:09d}," for i in range(n // 10))


@contextlib.asynccontextmanager
async def serving(tmp_path, monkeypatch):
    """An agent answering `x` (params `n`) with `body(n)`; every other method is served."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    tmux = Tmux(socket_name=private_socket_name())
    a = HostAgent(tmux=tmux)
    served = a._dispatch_inner
    a.answered = asyncio.Event()  # the last `x` has its answer, not yet written

    async def dispatch_inner(req, *, link_host=None):
        if req.get("method") != "x":
            return await served(req, link_host=link_host)
        resp = {"id": req.get("id"), "result": body(req["params"]["n"])}
        a.answered.set()
        return resp

    a._dispatch_inner = dispatch_inner
    handed: list[int] = []  # the bytes of each answer a thread was asked to send
    send = a._answers.send

    async def counted(writer, data, method):
        handed.append(len(data))
        return await send(writer, data, method)

    a._answers.send = counted
    task = asyncio.create_task(a.serve(paths.socket_path()))
    clients: list[socket.socket] = []

    def client(*sizes: int) -> socket.socket:
        """A connection that has asked for an answer of each size in turn, and read nothing."""
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.settimeout(20)
        c.connect(str(paths.socket_path()))
        clients.append(c)
        for i, n in enumerate(sizes, 1):
            c.sendall((json.dumps({"id": i, "method": "x", "params": {"n": n}}) + "\n").encode())
        return c

    try:
        assert await wait_for(lambda: paths.socket_path().exists(), timeout=5.0, step=0.05)
        yield a, client, handed, task
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        for c in clients:
            c.close()
        kill_private_server(tmux)


def lines(c: socket.socket, count: int) -> list[bytes]:
    """The next `count` lines off `c`."""
    with c.makefile("rb") as f:
        return [f.readline() for _ in range(count)]


def to_the_end(c: socket.socket) -> bytes:
    """Everything `c` still has, to the end of the stream."""
    got = []
    while piece := c.recv(1 << 20):
        got.append(piece)
    return b"".join(got)


async def holds_while_read(a, client) -> int:
    """How many holds of the loop, one turn between each two, it takes a client to have a large answer whole,
    counted from the call's answer being ready to write."""
    a.answered.clear()
    c = client(BIG)
    got: list[bytes] = []
    reader = threading.Thread(target=lambda: got.extend(lines(c, 1)))
    reader.start()
    await a.answered.wait()
    holds = 0
    while reader.is_alive() and holds < 500:
        time.sleep(0.05)  # the loop held, as by a long step
        holds += 1
        await asyncio.sleep(0)
    reader.join(5)
    assert json.loads(got[0])["result"] == body(BIG)
    return holds


async def test_a_large_answer_does_not_wait_behind_a_hold_for_each_piece(tmp_path, monkeypatch):
    async with serving(tmp_path, monkeypatch) as (a, client, _handed, _task):
        pieces = BIG // client().getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)
        by_thread = await holds_while_read(a, client)
        monkeypatch.setattr(bigsend, "THREADS", 0)
        by_loop = await holds_while_read(a, client)
        assert by_thread < pieces / 2 and by_thread < by_loop / 2, (by_thread, by_loop, pieces)


async def test_the_bytes_are_the_same_either_way_and_a_small_answer_stays_on_the_loop(tmp_path, monkeypatch):
    async with serving(tmp_path, monkeypatch) as (_a, client, handed, _task):
        [by_thread] = await asyncio.to_thread(lines, client(BIG), 1)
        assert handed == [len(by_thread)]
        monkeypatch.setattr(bigsend, "THREADS", 0)
        [by_loop] = await asyncio.to_thread(lines, client(BIG), 1)
        assert by_thread == by_loop
        await asyncio.to_thread(lines, client(1000), 1)
        assert len(handed) == 2  # the two large ones alone


async def test_calls_in_turn_on_one_connection_are_answered_in_order(tmp_path, monkeypatch):
    """The first answers are sent by the loop and left partly unsent; the thread waits for them to go."""
    async with serving(tmp_path, monkeypatch) as (_a, client, handed, _task):
        sizes = (120_000, 120_000, BIG, 100, BIG)
        c = client(*sizes)
        await asyncio.sleep(0.5)  # nothing read yet, so what the socket will not take waits in the agent
        got = await asyncio.to_thread(lines, c, len(sizes))
        assert [json.loads(line) for line in got] == [{"id": i, "result": body(n)} for i, n in enumerate(sizes, 1)]
        assert len(handed) == 2


async def test_a_subscribed_connection_is_answered_by_the_loop_and_nothing_mixes(tmp_path, monkeypatch):
    async with serving(tmp_path, monkeypatch) as (a, client, handed, _task):
        c = client()
        c.sendall(b'{"id": 1, "method": "subscribe"}\n')
        assert await wait_for(lambda: bool(a._subscribers), timeout=5.0, step=0.05)
        c.sendall((json.dumps({"id": 2, "method": "x", "params": {"n": BIG}}) + "\n").encode())
        got: list[bytes] = []
        reader = threading.Thread(target=lambda: got.extend(lines_until(c, b'"id": 2')))
        reader.start()
        while reader.is_alive():
            await a._broadcast({"event": "test"})
            await asyncio.sleep(0.01)
        seen = [json.loads(line) for line in got]  # every line parses: no event landed inside the answer
        assert seen[-1]["result"] == body(BIG) and {"event": "test"} in seen
        assert handed == []


def lines_until(c: socket.socket, mark: bytes) -> list[bytes]:
    got: list[bytes] = []
    with c.makefile("rb") as f:
        while line := f.readline():
            got.append(line)
            if mark in line[:40]:
                break
    return got


async def test_a_client_that_goes_frees_the_thread(tmp_path, monkeypatch):
    async with serving(tmp_path, monkeypatch) as (a, client, _handed, _task):
        c = client(BIG)
        assert await wait_for(lambda: a._answers.busy == 1, timeout=5.0, step=0.05)
        c.close()
        assert await wait_for(lambda: a._answers.busy == 0 and not a._conns, timeout=5.0, step=0.05)


async def test_a_client_that_stops_taking_has_its_connection_closed(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("sessionorc.agent_common.LARGE_ANSWER_STALL", 0.5)
    async with serving(tmp_path, monkeypatch) as (a, client, _handed, _task):
        c = client(BIG)
        assert await wait_for(lambda: a._answers.busy == 1, timeout=5.0, step=0.05)
        assert await wait_for(lambda: a._answers.busy == 0 and not a._conns, timeout=5.0, step=0.05)
        assert len(await asyncio.to_thread(to_the_end, c)) < BIG  # part of it, then the close
        assert "took nothing" in caplog.text


async def test_a_half_closed_client_is_sent_the_whole_answer(tmp_path, monkeypatch):
    async with serving(tmp_path, monkeypatch) as (_a, client, handed, _task):
        c = client(BIG)
        c.shutdown(socket.SHUT_WR)
        got = await asyncio.to_thread(to_the_end, c)
        assert json.loads(got)["result"] == body(BIG) and handed


async def test_a_ninth_large_answer_is_sent_by_the_loop_and_the_stop_ends_the_threads(tmp_path, monkeypatch):
    async with serving(tmp_path, monkeypatch) as (a, client, _handed, task):
        for _ in range(bigsend.THREADS):
            client(BIG)  # reads nothing
        assert await wait_for(lambda: a._answers.busy == bigsend.THREADS, timeout=10.0, step=0.05)
        [ninth] = await asyncio.wait_for(asyncio.to_thread(lines, client(BIG), 1), 10)
        assert json.loads(ninth)["result"] == body(BIG)
        assert a._answers.busy == bigsend.THREADS  # it waited for none of them
        stopped = time.monotonic()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert await wait_for(
            lambda: not any(t.name.startswith("answer") for t in threading.enumerate()), timeout=1.0, step=0.05
        )
        assert time.monotonic() - stopped < 2.0
