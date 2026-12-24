"""How much of a Grok plan is used, asked of the tool itself (design §4.3 *The plan's usage*, TD-3627).

`ask` runs `<binary> agent stdio` with no session, writes `initialize` and then `_x.ai/billing`, and reads the two
answers; no `session/new` is ever sent, so no model is called, no hook runs and no transcript is written. `parse`
makes the billing reply one window, or a reason there is none. The tool renews its own sign-in, so no token is read
here and no xAI address is called, and nothing of a reply but the window's own fields is passed on.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import selectors
import signal
import subprocess
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc.adapters import read_version

TIMEOUT_S = 20.0  # the whole of one ask; then the process group is killed
BILLING_METHOD = "_x.ai/billing"  # an extension method, underscored as the protocol writes one
INIT_ID, BILLING_ID = 1, 2
REQUESTS = (
    {
        "jsonrpc": "2.0",
        "id": INIT_ID,
        "method": "initialize",
        "params": {"protocolVersion": 1, "clientCapabilities": {}},
    },
    {"jsonrpc": "2.0", "id": BILLING_ID, "method": BILLING_METHOD, "params": {}},
)
AUTH_ERROR = -32000  # *Authentication required*
NO_METHOD = -32601
DETAIL_CAP = 200
REPLY_CAP = 1 << 20  # more than any answer: a stream that never ends a line is dropped
# what an error's text may hold that no log line should: an address, an id, a token
SECRETS = (
    re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE),
    re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b"),
    re.compile(r"(?<![\w-])(?=[\w.~+/=-]*\d)[\w.~+/=-]{20,}"),
)


def scrub(text: str) -> str:
    """`text` on one line with anything that looks an address, an id or a token taken out, cut to `DETAIL_CAP`."""
    for pattern in SECRETS:
        text = pattern.sub("…", text)
    return " ".join(text.split())[:DETAIL_CAP]


def ask(
    binary: str, env: Mapping[str, str], cwd: Path, timeout: float = TIMEOUT_S
) -> tuple[dict[int, dict[str, Any]], str | None]:
    """The tool's answers by request id, and what went wrong where the billing one never came. Lines that answer
    neither request (its notifications) are passed over, and its stderr is not read."""
    deadline = time.monotonic() + timeout
    try:
        proc = subprocess.Popen(
            [binary, "agent", "stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(env),
            cwd=cwd,
            start_new_session=True,  # a group of its own, so a tool that hangs goes with its children
        )
    except OSError as e:
        return {}, f"{type(e).__name__}: {e.strerror or 'could not start the tool'}"
    replies: dict[int, dict[str, Any]] = {}
    why = None
    try:
        with contextlib.suppress(BrokenPipeError):
            proc.stdin.write("".join(json.dumps(r) + "\n" for r in REQUESTS).encode())
            proc.stdin.flush()
        buf = b""
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while INIT_ID not in replies or BILLING_ID not in replies:
                left = deadline - time.monotonic()
                if left <= 0:
                    why = f"no reply in {timeout:g} seconds"
                    break
                if not sel.select(left):
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk or len(buf) > REPLY_CAP:
                    why = "the tool ended with no reply"
                    break
                *lines, buf = (buf + chunk).split(b"\n")
                for line in lines:
                    _take(line, replies)
        with contextlib.suppress(BrokenPipeError):
            proc.stdin.close()  # the tool leaves on the end of its input
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(max(0.0, deadline - time.monotonic()))  # one still there is killed below
    finally:
        # the group, whether or not its leader has gone: a child it left holding stdout outlives it
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        proc.stdout.close()
    return replies, None if BILLING_ID in replies else why


def _take(line: bytes, replies: dict[int, dict[str, Any]]) -> None:
    try:
        message = json.loads(line)
    except ValueError:
        return
    if isinstance(message, dict) and "method" not in message and message.get("id") in (INIT_ID, BILLING_ID):
        replies[message["id"]] = message


def read(binary: str, env: Mapping[str, str], cwd: Path, timeout: float = TIMEOUT_S) -> dict[str, Any]:
    """One ask and its reading: `usage_for`'s reply shape."""
    replies, why = ask(binary, env, cwd, timeout)
    reply = replies.get(BILLING_ID)
    if reply is None:
        # an `initialize` that was refused says why the second request was never answered
        reply = replies.get(INIT_ID) if "error" in (replies.get(INIT_ID) or {}) else None
    if reply is None:
        return {"reason": "error", "detail": scrub(why or "no reply")}
    if "error" in reply:
        return refusal(reply["error"], lambda: read_version(binary, env))
    return parse(reply)


def refusal(error: object, version: Any = lambda: None) -> dict[str, Any]:
    """Why there is no reading, from the protocol's error object."""
    error = error if isinstance(error, dict) else {"message": str(error)}
    text = " ".join(
        v if isinstance(v, str) else json.dumps(v) for v in (error.get("message"), error.get("data")) if v is not None
    )
    if error.get("code") == AUTH_ERROR:
        return {"reason": "no_credentials"}
    if "HTTP 429" in text:
        return {"reason": "rate_limited", "retry_after": None, "detail": scrub(text)}
    if error.get("code") == NO_METHOD or "Method not found" in text:
        return {"reason": "error", "detail": scrub(f"{text} (tool {version() or 'version unknown'})")}
    return {"reason": "error", "detail": scrub(text) or "the tool refused with no text"}


def parse(reply: object) -> dict[str, Any]:
    """The billing reply as one window, `{windows, fetched, reason}`. The reply leaves out a zero, so a period with
    no percentage is 0, but where the older `monthlyLimit` and `used` stand. It is read bare or inside a `result`."""
    body = reply
    for _ in range(2):  # the JSON-RPC `result`, and the one the tool may put inside it
        if isinstance(body, dict) and "config" not in body and isinstance(body.get("result"), dict):
            body = body["result"]
    config = body.get("config") if isinstance(body, dict) else None
    config = config if isinstance(config, dict) else {}
    period = config.get("currentPeriod")
    period = period if isinstance(period, dict) else None
    pct = None
    if "creditUsagePercent" in config:
        pct = _number(config["creditUsagePercent"])
        if pct is None:
            return _unread(body, config)  # a percentage that is no number is never read as 0
    elif (limit := _number(config.get("monthlyLimit"))) and limit > 0:
        pct = (_number(config.get("used")) or 0) * 100 / limit
    elif period is not None:
        pct = 0
    if pct is None:
        return _unread(body, config)
    pct = math.floor(pct)
    if pct >= 100 and _credits_left(config):
        pct = 99  # the gate still pauses at the person's line, and no session is marked while the tool works
    kind = str((period or {}).get("type") or "")
    label = "week" if kind.endswith("WEEKLY") else "month" if kind.endswith("MONTHLY") else "plan"
    resets = (period or {}).get("end")
    window = {"label": label, "pct": pct, "resets": resets if isinstance(resets, str) else None}
    fetched = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {"windows": [window], "fetched": fetched, "reason": "ok"}


def _number(value: object) -> float | None:
    """A finite number, bare or as the reply's `{"val": n}`; None for anything else."""
    if isinstance(value, dict):
        value = value.get("val", 0)  # a zero is left out
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return value


def _credits_left(config: dict[str, Any]) -> bool:
    """Whether bought credits carry the tool past its plan: a prepaid balance, or on-demand use under its cap."""
    if _number(config.get("prepaidBalance")):
        return True
    cap = _number(config.get("onDemandCap")) or 0
    return (_number(config.get("onDemandUsed")) or 0) < cap


def _unread(body: object, config: dict[str, Any]) -> dict[str, Any]:
    """A reply of no known shape, naming its keys and never a value."""
    keys = sorted(map(str, body)) if isinstance(body, dict) else []
    inside = sorted(map(str, config))
    detail = f"a reply of no known shape: keys {', '.join(keys) or 'none'}; config {', '.join(inside) or 'none'}"
    return {"reason": "error", "detail": detail[:DETAIL_CAP]}
