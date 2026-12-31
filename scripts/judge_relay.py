"""The one way out of an attempt's fence (design §4.9b *A build reviewer's fitness*, *The fence has no network but the
model's own service*), standard library alone: `Proxy`, which the judge runs outside on a unix socket in the attempt's
directory, and `relay`, which the fence's first process runs inside, from the loopback to that socket."""

from __future__ import annotations

import contextlib
import socket
import threading
from collections.abc import Callable
from pathlib import Path

PORT = 8123  # the relay's, on the fence's own loopback
HEADERS_CAP = 64 * 1024


def _pump(src: socket.socket, dst: socket.socket) -> None:
    with contextlib.suppress(OSError):
        while data := src.recv(65536):
            dst.sendall(data)
    with contextlib.suppress(OSError):
        dst.shutdown(socket.SHUT_WR)


def _join(a: socket.socket, b: socket.socket) -> None:
    back = threading.Thread(target=_pump, args=(b, a), daemon=True)
    back.start()
    _pump(a, b)
    back.join()
    for s in (a, b):
        with contextlib.suppress(OSError):
            s.close()


def _serve(server: socket.socket, handle: Callable[[socket.socket], None]) -> None:
    while True:
        try:
            conn, _ = server.accept()
        except OSError:  # closed
            return
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


class Proxy:
    """Passes a `CONNECT` to port 443 of a host of `hosts` and refuses every other, by name and before it looks up an
    address. `refused` holds each target it turned away, once."""

    def __init__(
        self,
        path: Path,
        hosts: tuple[str, ...],
        connect: Callable[[str, int], socket.socket] | None = None,
    ):
        self.hosts = tuple(h.lower() for h in hosts)
        self.refused: list[str] = []
        self._connect = connect or (lambda host, port: socket.create_connection((host, port), timeout=60))
        self._lock = threading.Lock()
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(path))
        self._server.listen(64)
        threading.Thread(target=_serve, args=(self._server, self._handle), daemon=True).start()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._server.shutdown(socket.SHUT_RDWR)
        self._server.close()

    def _refuse(self, conn: socket.socket, target: str, status: str) -> None:
        with self._lock:
            if target not in self.refused:
                self.refused.append(target)
        with contextlib.suppress(OSError):
            conn.sendall(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        conn.close()

    def _handle(self, conn: socket.socket) -> None:
        head = b""
        try:
            while b"\r\n\r\n" not in head:
                data = conn.recv(4096)
                if not data or len(head) > HEADERS_CAP:
                    conn.close()
                    return
                head += data
            method, target = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")[:2]
        except (OSError, ValueError):
            conn.close()
            return
        host, _, port = target.rpartition(":")
        if method != "CONNECT" or port != "443" or host.lower() not in self.hosts:
            self._refuse(conn, f"{method} {target}"[:200], "403 Forbidden")
            return
        try:
            up = self._connect(host, 443)
            up.settimeout(None)
        except OSError:
            self._refuse(conn, f"{method} {target} (no connection)"[:200], "502 Bad Gateway")
            return
        try:
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest = head.split(b"\r\n\r\n", 1)[1]
            if rest:
                up.sendall(rest)
        except OSError:
            up.close()
            conn.close()
            return
        _join(conn, up)


def relay(unix_path: str, port: int = PORT) -> socket.socket:
    """Offer the proxy's socket on the loopback; the listening socket, served by a thread of its own."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(64)

    def handle(conn: socket.socket) -> None:
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            up.connect(unix_path)
        except OSError:
            conn.close()
            up.close()
            return
        _join(conn, up)

    threading.Thread(target=_serve, args=(server, handle), daemon=True).start()
    return server
