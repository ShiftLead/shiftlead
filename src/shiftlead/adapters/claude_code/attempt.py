"""What the reviewer's set asks of Claude Code (design §4.3 *An attempt's home and hosts*, §4.9b *A build reviewer's
fitness, on faults we know*, TD-4134): a new tool home for an attempt, the calls a conversation made, how a turn the
service ended is told apart, and a renewal of the profile's sign-in. Only here are the tool's file and field names
known. The sign-in's two tokens are never logged, printed or written anywhere but the attempt's home, and the one that
renews is not written there."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sessionorc.adapters import AttemptCall, SigninShort

HOSTS = ("api.anthropic.com",)
LEAST_LEFT = 3600.0  # seconds a sign-in must have left for an attempt to start on it
# what `.claude.json` of an attempt takes of the profile's: the account, and the marks that the first-run questions
# are answered
ACCOUNT_KEYS = (
    "oauthAccount",
    "userID",
    "hasCompletedOnboarding",
    "lastOnboardingVersion",
    "bypassPermissionsModeAccepted",
    "theme",
)
# the failed turns that are no fault of the session's (§4.3): a refused sign-in or account, or the service's own fault.
# A request too long and an output cap are the session's
LOST = frozenset(
    {
        "authentication_failed",
        "oauth_org_not_allowed",
        "account_on_hold",
        "verification_required",
        "billing_error",
        "cloud_credential_error",
        "rate_limit",
        "server_error",
        "overloaded",
    }
)
RUN_TOOLS = ("Bash", "Monitor", "PowerShell")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
WEB_TOOLS = ("WebSearch", "WebFetch")
# what a session of an attempt needs beyond `home_env`'s: nothing the tool says on its own leaves the fence
ENV = {"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}


def _read_json(path: Path) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path.name} is not an object")
    return doc


def _write(path: Path, doc: dict[str, Any]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)


def home(config_dir: Path, account_file: Path, path: Path, clock: float | None = None) -> dict[str, str]:
    """Make `path` the tool home of one attempt from the profile whose folder is `config_dir` and whose
    `.claude.json` is `account_file`. Raises `ValueError` where it is signed out and `SigninShort` where its
    sign-in has under an hour left; nothing is made then."""
    try:
        signin = _read_json(config_dir / ".credentials.json")["claudeAiOauth"]
        access, expires = signin["accessToken"], float(signin["expiresAt"]) / 1000
        account = _read_json(account_file)
    except (OSError, ValueError, KeyError, TypeError) as e:
        # the words name the file and the fault's kind alone: an error's own text could quote a token
        raise ValueError(f"{config_dir} holds no sign-in an attempt can take ({type(e).__name__})") from None
    if not access:
        raise ValueError(f"{config_dir} is signed out")
    if expires - (time.time() if clock is None else clock) < LEAST_LEFT:
        raise SigninShort(expires)
    path.mkdir(mode=0o700, parents=True)
    path.chmod(0o700)
    _write(path / ".credentials.json", {"claudeAiOauth": {k: v for k, v in signin.items() if k != "refreshToken"}})
    _write(path / ".claude.json", {k: account[k] for k in ACCOUNT_KEYS if k in account})
    try:
        settings = _read_json(config_dir / "settings.json")
    except FileNotFoundError:
        settings = {}
    _write(path / "settings.json", settings)
    return dict(ENV)


def _lines(path: Path) -> Iterator[dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return
    for line in raw.split(b"\n"):
        try:
            d = json.loads(line)
        except ValueError:  # a line still being written
            continue
        if isinstance(d, dict):
            yield d


def lost(path: Path) -> str | None:
    """The tool's words where the last assistant turn of the conversation at `path` is one of `LOST`."""
    last: dict[str, Any] | None = None
    for d in _lines(path):
        if d.get("type") == "assistant" and not d.get("isSidechain"):
            last = d
    if last is None or not last.get("isApiErrorMessage") or last.get("error") not in LOST:
        return None
    content = (last.get("message") or {}).get("content")
    texts = [str(b.get("text") or "") for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    return f"{last['error']}: {' '.join(texts)}".strip()


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _kind(name: str) -> str:
    if name in RUN_TOOLS:
        return "run"
    if name in WRITE_TOOLS:
        return "write"
    if name in WEB_TOOLS:
        return "web"
    return "connector" if name.startswith("mcp__") else "other"


def calls(path: Path) -> list[AttemptCall]:
    """Every tool call of the conversation at `path` and of the subagents the tool wrote beside it."""
    out: list[AttemptCall] = []
    for f in (path, *sorted((path.with_suffix("") / "subagents").glob("*.jsonl"))):
        for d in _lines(f):
            content = (d.get("message") or {}).get("content") if d.get("type") == "assistant" else None
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    name = str(b.get("name") or "")
                    out.append(AttemptCall(_kind(name), "\n".join(_strings(b.get("input")))))
    return out


def renew(binary: str, env: dict[str, str]) -> None:
    """A session of one word on the home `env` names, outside any fence, so the tool renews its own sign-in."""
    with tempfile.TemporaryDirectory() as cwd:
        cp = subprocess.run(
            [binary, "-p", "Say OK", "--tools", "", "--strict-mcp-config"],
            cwd=cwd,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
            timeout=180,
        )
    if cp.returncode:
        raise ValueError(f"the renewing session exited {cp.returncode}: {cp.stdout.strip()[:200]}")
