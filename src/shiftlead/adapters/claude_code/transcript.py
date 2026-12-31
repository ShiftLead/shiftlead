"""Claude Code's transcript as the neutral shape (design §4.3 `read_transcript`, §4.5 screen 9, TD-165).

The file is one JSON object per line under the profile's config directory. It is read **backwards
from a byte offset** in chunks until enough prompts have been passed, so a long run's transcript
costs what is read and no more; a line split by a chunk boundary is carried into the next chunk
rather than dropped. Only here are the tool's field names known — `type`, `message.content`,
`tool_use_id`, `isSidechain`, `compact_boundary` — and none of them leaves this module.

What each line becomes:

- a `user` entry whose content is a string or text blocks: a **prompt** — unless it is the summary
  the tool writes after a compaction (`isCompactSummary`), which the compaction already stands for;
- a `user` entry's `tool_result` blocks: the **result** of the tool call they answer, by id;
- an `assistant` entry's blocks: **text**, a **thought** (`thinking`), or a **tool** call;
- a `system` entry of subtype `compact_boundary`, or a `summary` line: a **compaction**;
- an `isSidechain` entry in the file itself (older builds wrote subagents inline): folded into a
  **sidechain** under the latest Agent call before it, else a sidechain of its own;
- an Agent call whose subagent the tool wrote beside the session (`<session>/subagents/
  agent-*.jsonl`, its `.meta.json` naming the call's id): that file, read the same way, as the
  call's **sidechain**;

and every other line type is skipped.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sessionorc.adapters import Conversation, Link, Prompt, Transcript, TranscriptEntry
from sessionorc.instants import instant

CHUNK = 256 * 1024  # bytes read per step backwards
HEAD = 64 * 1024  # bytes read from the file's start for its first timestamp
SIDECHAIN_CAP = 200  # entries of one subagent carried; `count` still says how many there were
RESULT_CAP = 20_000  # characters of one tool result carried (the reader folds it anyway)
CALL_CAP = 200  # characters of a call's one line
AGENT_TOOLS = ("Agent", "Task")  # the tool's names for the call that starts a subagent
# which input field is the call's line, in order, as the pane draws `Bash(<command>)` or `Read(<path>)`
CALL_KEYS = ("command", "file_path", "pattern", "path", "url", "query", "description", "prompt", "skill")


def read(
    path: Path, *, before: int | None = None, turns: int = 20, raw: bool = False, subagents: Path | None = None
) -> Transcript:
    """The last `turns` prompts before byte `before` of `path`, and everything after each of them up
    to `before`, as neutral entries. `subagents` is the directory the tool writes a session's
    subagents to. With `raw`, the last `turns` lines before `before`, as the file has them."""
    size = path.stat().st_size
    end = size if before is None else max(0, min(int(before), size))
    turns = max(1, int(turns))
    lines = _lines_back(path, end, turns, count_lines=raw)
    first_at = _first_at(path)
    if raw:
        start = lines[0][0] if lines else end
        return Transcript(
            path=str(path),
            size=size,
            first_at=first_at,
            turns=0,
            before=start or None,
            raw="\n".join(b.decode("utf-8", "replace") for _off, b in lines),
        )
    start = lines[0][0] if lines else end
    entries, prompts, last_at = _entries([b for _off, b in lines], subagents)
    return Transcript(
        path=str(path),
        size=size,
        first_at=first_at,
        last_at=last_at,
        turns=prompts,
        before=start or None,
        entries=entries,
    )


def _lines_back(path: Path, end: int, turns: int, *, count_lines: bool) -> list[tuple[int, bytes]]:
    """`(offset, line)` pairs, oldest first, read backwards from `end` until `turns` prompts (or,
    with `count_lines`, `turns` lines) are held — the first of them starting the list — or the file's
    start is reached. A line cut by a chunk boundary waits for the rest of it. With the prompts held,
    the read goes on only as far as the prompt before them: finding none, it reaches the file's
    start, so an *earlier turns* that would find nothing is never offered (the lines before a first
    prompt are the tool's bookkeeping)."""
    got: list[tuple[int, bytes]] = []  # newest first while reading
    tail: list[tuple[int, bytes]] = []  # read past the held prompts, kept only if no prompt precedes them
    seen = 0
    pos, carry = end, b""
    with path.open("rb") as f:
        while pos > 0:
            step = min(CHUNK, pos)
            pos -= step
            f.seek(pos)
            block = f.read(step) + carry
            parts = block.split(b"\n")
            carry = parts[0] if pos > 0 else b""  # the first part may be a cut line: wait for its start
            complete = parts[1:] if pos > 0 else parts
            offset = pos + len(parts[0]) + 1 if pos > 0 else 0
            placed: list[tuple[int, bytes]] = []
            for part in complete:
                placed.append((offset, part))
                offset += len(part) + 1
            for off, line in reversed(placed):
                if not line.strip():
                    continue
                counts = count_lines or _is_prompt_line(line)
                if seen >= turns:
                    if counts:
                        return list(reversed(got))  # an earlier turn exists: `before` is where this read began
                    tail.append((off, line))
                    continue
                got.append((off, line))
                if counts:
                    seen += 1
    return list(reversed(got + tail))


def _is_prompt_line(line: bytes) -> bool:
    if b'"user"' not in line:
        return False
    try:
        d = json.loads(line)
    except ValueError:
        return False
    return _prompt_text(d) is not None


def _prompt_text(d: dict[str, Any], inside: bool = False) -> str | None:
    """A prompt's text — a person's at the top level, the Agent call's inside a subagent — or None
    when the entry is not one."""
    if d.get("type") != "user" or (d.get("isSidechain") and not inside) or d.get("isCompactSummary"):
        return None
    content = (d.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content:
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        texts = [str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(texts) if texts else None
    return None


def _first_at(path: Path) -> str | None:
    try:
        with path.open("rb") as f:
            head = f.read(HEAD)
    except OSError:
        return None
    for line in head.split(b"\n"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(at := d.get("timestamp"), str) and instant(at):
            return at
    return None


def _last_at(path: Path, size: int) -> str | None:
    """The file's last top-level timestamp, read backwards from its end a chunk at a time until one is
    found; None when there is none."""
    end, carry = size, b""
    try:
        with path.open("rb") as f:
            while end > 0:
                start = max(0, end - CHUNK)
                f.seek(start)
                data = f.read(end - start) + carry
                lines = data.split(b"\n")
                carry = lines.pop(0) if start > 0 else b""
                for line in reversed(lines):
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(d, dict) and isinstance(at := d.get("timestamp"), str) and instant(at):
                        return at
                end = start
    except OSError:
        return None
    return None


def _lines_holding(data: bytes, raw: bytes) -> Iterator[bytes]:
    """The lines of `data` that hold `raw`, each once, found by search: a long transcript is not split whole."""
    at = data.find(raw)
    while at >= 0:
        end = data.find(b"\n", at)
        end = len(data) if end < 0 else end
        yield data[data.rfind(b"\n", 0, at) + 1 : end]
        at = data.find(raw, end)


def said(path: Path, needle: str, since: datetime, until: datetime) -> list[tuple[str, str]]:
    """`(at, line)` for each line of the file's top-level assistant text that holds `needle` and was written in
    `[since, until)` (design §4.3 `said`): never a prompt, a tool's call or result, a thought or a subagent's
    text. The file's bytes are searched before any line of it is parsed. An `OSError` is the caller's."""
    raw = json.dumps(needle, ensure_ascii=False)[1:-1].encode()
    out: list[tuple[str, str]] = []
    for line in _lines_holding(path.read_bytes(), raw):
        if b'"assistant"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:  # a line still being written, or a torn one
            continue
        if not isinstance(d, dict) or d.get("type") != "assistant" or d.get("isSidechain"):
            continue
        at = d.get("timestamp")
        when = instant(at)
        if not isinstance(at, str) or when is None or not since <= when < until:
            continue
        content = (d.get("message") or {}).get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "text":
                out.extend((at, t) for t in str(block.get("text") or "").split("\n") if needle in t)
    return out


def conversation(path: Path) -> Conversation | None:
    """One conversation file as design §4.3 `conversations` lists it: its id (the file's name), its first
    and last timestamped entries' instants and its bytes, read from its head and tail. None when it holds
    no timestamped entry or cannot be read."""
    try:
        size = path.stat().st_size
    except OSError:
        return None
    first = _first_at(path)
    last = _last_at(path, size) if first else None
    if not first or not last:
        return None
    return Conversation(id=path.stem, first_at=first, last_at=last, size=size)


def _call_line(tool_input: Any) -> str:
    """The call's one line: the input field the pane shows, first line, capped."""
    if not isinstance(tool_input, dict):
        return ""
    value = next((tool_input[k] for k in CALL_KEYS if isinstance(tool_input.get(k), str)), None)
    if value is None:
        value = next((v for v in tool_input.values() if isinstance(v, str)), "")
    first = value.strip().splitlines()[0] if value.strip() else ""
    return first if len(first) <= CALL_CAP else first[: CALL_CAP - 1] + "…"


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    else:
        text = ""
    return text if len(text) <= RESULT_CAP else text[:RESULT_CAP] + "\n…"


def _entries(  # noqa: C901 — TD-3729
    lines: list[bytes], subagents: Path | None, *, inside: bool = False
) -> tuple[list[TranscriptEntry], int, str | None]:
    """The entries of these lines, oldest first; how many prompts; the last timestamp seen. `inside`
    reads a subagent's own lines, where every entry is a sidechain one and none is folded again."""
    out: list[TranscriptEntry] = []
    groups: list[tuple[TranscriptEntry, list[bytes]]] = []  # an inline sidechain's lines, by where they fold
    calls: dict[str, TranscriptEntry] = {}  # a tool call by its id, for the result that answers it
    agent_call: TranscriptEntry | None = None  # the latest Agent call, for an inline sidechain
    prompts, last_at = 0, None
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        at = str(d["timestamp"]) if d.get("timestamp") else None
        last_at = at or last_at
        kind = d.get("type")
        if d.get("isSidechain") and not inside and kind in ("user", "assistant"):
            if agent_call is not None:
                if agent_call.sidechain is None:
                    agent_call.sidechain = TranscriptEntry(kind="sidechain")
                target = agent_call.sidechain
            elif out and out[-1].kind == "sidechain":
                target = out[-1]
            else:
                target = TranscriptEntry(kind="sidechain", at=at)
                out.append(target)
            if groups and groups[-1][0] is target:
                groups[-1][1].append(line)
            else:
                groups.append((target, [line]))
            continue
        if kind == "summary" or (kind == "system" and d.get("subtype") == "compact_boundary"):
            out.append(TranscriptEntry(kind="compaction", at=at))
            continue
        if kind == "user":
            text = _prompt_text(d, inside)
            if text is not None:
                prompts += 1
                out.append(TranscriptEntry(kind="prompt", at=at, text=text))
                continue
            for b in (d.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    call = calls.get(str(b.get("tool_use_id") or ""))
                    if call is not None:
                        call.result = _result_text(b.get("content"))
                        call.error = b.get("is_error") is True
            continue
        if kind != "assistant":
            continue
        for b in (d.get("message") or {}).get("content") or []:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text" and str(b.get("text") or "").strip():
                out.append(TranscriptEntry(kind="text", at=at, text=str(b["text"])))
            elif t == "thinking" and str(b.get("thinking") or "").strip():
                thought = str(b["thinking"])
                out.append(TranscriptEntry(kind="thought", at=at, text=thought, lines=len(thought.splitlines())))
            elif t == "tool_use":
                entry = TranscriptEntry(
                    kind="tool", at=at, name=str(b.get("name") or ""), call=_call_line(b.get("input"))
                )
                calls[str(b.get("id") or "")] = entry
                out.append(entry)
                if entry.name in AGENT_TOOLS:
                    agent_call = entry
                    if subagents is not None:
                        entry.sidechain = _subagent(subagents, str(b.get("id") or ""))
    for target, group in groups:
        inner, _p, _l = _entries(group, None, inside=True)
        target.count += len(inner)
        target.entries.extend(inner[: max(0, SIDECHAIN_CAP - len(target.entries))])
    return out, prompts, last_at


# A URL as the session printed it (design §4.2 *The record's `links`*, TD-543): `http(s)://` to the first
# whitespace, bracket or quote, and a sentence's trailing punctuation — Markdown's `**` too — off its end. A
# bracketed IPv6 host ends at its bracket and is dropped with the bare scheme left (review of TD-544).
URL_RE = re.compile(r"https?://[^\s<>\[\]{}\"'`]+")
URL_TRAIL = ".,;:)*!?"
LOOPBACK_NAMES = frozenset({"localhost", "0.0.0.0"})


def _loopback(url: str) -> bool:
    """Whether the URL's host is this machine's: `localhost`, `0.0.0.0`, or a loopback address."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return True  # a URL that does not parse is no link either
    if not host or host in LOOPBACK_NAMES or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def urls_in(text: str) -> list[str]:
    """The http/https URLs in `text`, in order, a loopback host's left out."""
    out = []
    for m in URL_RE.finditer(text):
        url = m.group(0).rstrip(URL_TRAIL)
        if "://" in url and url.split("://", 1)[1] and not _loopback(url):
            out.append(url)
    return out


def _line_links(d: dict[str, Any]) -> list[str]:
    """The URLs one top-level entry printed: an `assistant` entry's text blocks, a `user` entry's
    tool results. A person's prompt, a thought, a call's input and a subagent's entry hold none."""
    if d.get("isSidechain") or d.get("isCompactSummary"):
        return []
    content = (d.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    texts: list[str] = []
    if d.get("type") == "assistant":
        texts = [str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    elif d.get("type") == "user":
        texts = [
            _result_text(b.get("content")) for b in content if isinstance(b, dict) and b.get("type") == "tool_result"
        ]
    return [u for t in texts for u in urls_in(t)]


def links(path: Path, cursor: int = 0) -> tuple[list[Link], int]:
    """The URLs the transcript printed past byte `cursor`, oldest first, and the cursor after its last
    whole line (design §4.3 `links`, TD-543) — read forwards from the cursor as `spend` reads, never the
    whole file each pass. A cursor past the file's end means the tool rewrote it: read from 0. A line
    still being written is left for the next read. Raises OSError when the file cannot be read."""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        start = cursor if 0 <= cursor <= size else 0
        f.seek(start)
        out: list[Link] = []
        pos = start
        while pos < size:
            line = f.readline()
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            if b"http" not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                at = str(d["timestamp"]) if d.get("timestamp") else None
                out.extend(Link(url=u, at=at) for u in _line_links(d))
    return out, pos


# The record's `prompts` (design §4.2, §4.3 `prompts`, TD-976). A prompt's row in the pane is the glyph, a
# space and the prompt's first line (Claude Code 2.1.309, `panes/prompts.txt`); `drawn` is its first forty
# characters, cut there and not at a word.
PROMPT_CAP = 300  # characters of a prompt's `text`
DRAWN_CAP = 40  # characters of the first line in `drawn`
REPLY_CAP = 200  # characters of a reply's first line
PROMPT_GLYPH = "❯"
# a `user` entry whose text opens with one of these is no line a person typed
NOT_TYPED = (
    "<local-command-stdout>",
    "<local-command-stderr>",
    "<local-command-caveat>",
    "[Request interrupted by user",
)
# the tool's notice or reminder blocks: an entry that is only these is no prompt either
NOTICE_RE = re.compile(r"<(task-notification|system-reminder)>.*?</\1>", re.S)
COMMAND_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)
STDOUT_RE = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.S)
# a paste the tool wraps in the prompt (the composer's send, a long paste): its text is what was typed, the tags are not
PASTE_RE = re.compile(r'<pasted_content id="[^"]*">\n?(.*?)\n?</pasted_content(?: id="[^"]*")?>', re.S)


def _first_line(text: str) -> str:
    return next((x.strip() for x in text.splitlines() if x.strip()), "")


def _typed(text: str) -> str | None:
    """What the person typed, from a prompt entry's text: a slash command as the line typed (`/x args`),
    never its tags; None for a line no person typed."""
    if text.lstrip().startswith(NOT_TYPED):
        return None
    name = COMMAND_RE.search(text)
    if name:
        args = COMMAND_ARGS_RE.search(text)
        line = "/" + name.group(1).lstrip("/")
        return f"{line} {args.group(1).strip()}".rstrip() if args else line
    rest = NOTICE_RE.sub("", text)  # the tool's notices and reminders are no part of what was typed
    rest = PASTE_RE.sub(lambda m: m.group(1), rest)
    return rest.strip("\n") if rest.strip() else None


def _prompt_of(d: dict[str, Any]) -> str | None:
    """The prompt a top-level entry is, as typed, or None: a person's prompt (`_prompt_text`), or a local
    slash command, which the tool writes as a `system` entry of its own (2.1.309)."""
    if d.get("isSidechain") or d.get("isMeta"):
        return None
    if d.get("type") == "system" and d.get("subtype") == "local_command":
        content = d.get("content")
        return _typed(content) if isinstance(content, str) and "<command-name>" in content else None
    text = _prompt_text(d)
    return _typed(text) if text is not None else None


def _reply_of(d: dict[str, Any]) -> str | None:
    """The first non-empty line of the text a top-level entry wrote — the assistant's text, a local
    command's output — or None where it wrote none."""
    if d.get("isSidechain"):
        return None
    if d.get("type") == "assistant":
        content = (d.get("message") or {}).get("content")
        texts = [b.get("text") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
        line = next((_first_line(str(t)) for t in texts if t and _first_line(str(t))), "")
    elif d.get("type") == "system" and d.get("subtype") == "local_command":
        out = STDOUT_RE.search(str(d.get("content") or ""))
        line = _first_line(out.group(1)) if out else ""
    else:
        return None
    return line[:REPLY_CAP] or None


def prompt(at: str | None, typed: str) -> Prompt:
    """A `Prompt` of the text typed: its opening, and the row the pane draws for it."""
    first = _first_line(typed)
    return Prompt(
        at=at,
        text=typed[:PROMPT_CAP],
        drawn=f"{PROMPT_GLYPH} {first[:DRAWN_CAP]}".rstrip(),
        whole=len(first) <= DRAWN_CAP,
    )


def prompts(path: Path, cursor: int = 0) -> tuple[list[Prompt], str | None, int]:  # noqa: C901 — TD-3729
    """The prompts the transcript holds past byte `cursor`, oldest first, each with its reply where one is
    written; the first text line past the cursor before any prompt (the reply to the prompt an earlier read
    ended on); and the cursor after its last whole line (design §4.3 `prompts`, TD-976). Read forwards from
    the cursor as `links` reads; a cursor past the file's end reads from 0, and a line still being written
    is left for the next read. Raises OSError when the file cannot be read."""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        start = cursor if 0 <= cursor <= size else 0
        f.seek(start)
        out: list[Prompt] = []
        leading: str | None = None
        pos = start
        while pos < size:
            line = f.readline()
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            if b'"user"' not in line and b'"assistant"' not in line and b"local_command" not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            typed = _prompt_of(d)
            if typed is not None:
                out.append(prompt(str(d["timestamp"]) if d.get("timestamp") else None, typed))
                continue
            reply = _reply_of(d)
            if reply is None:
                continue
            if out:
                if out[-1].reply is None:
                    out[-1].reply = reply
            elif leading is None:
                leading = reply
    return out, leading, pos


def _subagent(directory: Path, call_id: str) -> TranscriptEntry | None:
    """The subagent the Agent call `call_id` started, from the file the tool wrote beside the
    session: the `.meta.json` whose call id matches names it. None when there is none."""
    if not call_id:
        return None
    try:
        metas = sorted(directory.glob("*.meta.json"))
    except OSError:
        return None
    for meta in metas:
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(m, dict) or m.get("toolUseId") != call_id:
            continue
        f = meta.with_name(meta.name[: -len(".meta.json")] + ".jsonl")
        try:
            with f.open("rb") as fh:
                data = fh.read()
        except OSError:
            return None
        inner, _p, _l = _entries([ln for ln in data.split(b"\n") if ln.strip()], None, inside=True)
        return TranscriptEntry(kind="sidechain", count=len(inner), entries=inner[:SIDECHAIN_CAP])
    return None
