"""Grok Build's session log as the neutral shape (design §4.3 *The third adapter: Grok Build*, *Reads*, TD-1637).

A session's log is `updates.jsonl` in its own directory, `<GROK_HOME>/sessions/<the cwd, encoded>/<id>/`, one
ACP session-update event a line (`{timestamp, method, params: {sessionId, update: {sessionUpdate, …}}}`), the
tool writing each message once, whole; `summary.json` beside it holds the model (`current_model_id`). The
directory of the cwd is the tool's own encoding (a slug and a hash, with a `.cwd` file, for a long path), so the
log is found by the session id's own directory, never by encoding the path. Read on 1.0.77. Only here are the
tool's field names known — `sessionUpdate`, `content`, `toolCallId`, `rawInput`, `rawOutput` — and none leaves
this module.

What each update becomes:

- `user_message_chunk`: a **prompt**;
- `agent_thought_chunk`: a **thought**; `agent_message_chunk`: **text** — a chunk following one of its own kind
  with nothing between joins it, should the tool ever stream one message in parts;
- `tool_call`: a **tool**, its call line from `rawInput`; the `tool_call_update` that completes it (`status`)
  carries its **result**, the update's text, else the terminal's `output_for_prompt`;

and every other update (`hook_execution`, `turn_completed`, `current_mode_update`, a tool call's interim
updates) is skipped. A `tool_call_update` whose `status` is `failed` marks its call's `error`.

The other reads (TD-3614) come from the same lines: `_meta.totalTokens` (the context's size),
`turn_completed`'s `usage` (the turn's tokens by kind and `costUsdTicks`, 10¹⁰ a dollar), and `summary.json`'s
`info.cwd`, `current_model_id` and `session_kind` (a subagent's is `subagent…`: its log is listed by
`conversations` never, and `spend` reads it only through its parent's, below).

A subagent that ends before the turn that spawned it has its usage in that turn's `turn_completed`; one that
ends after it is in no `turn_completed`, so `turns` reads its own log at the parent's `subagent_finished`. A
forked session's log begins with its source's updates, each keeping the source's id at the head of its
`_meta.eventId`, and `turns` counts none of them (both captured on 1.0.116, TD-3649).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc.adapters import (
    Conversation,
    Link,
    Prompt,
    Transcript,
    TranscriptEntry,
    oldest_first,
)
from shiftlead.adapters.claude_code.transcript import NOTICE_RE, REPLY_CAP, urls_in
from shiftlead.adapters.claude_code.transcript import prompt as drawn_prompt

LOG = "updates.jsonl"
SUMMARY = "summary.json"
RESULT_CAP = 20_000  # characters of one tool result carried (the reader folds it anyway)
CALL_CAP = 200  # characters of a call's one line
CALL_KEYS = ("command", "path", "file_path", "pattern", "query", "url", "prompt", "description")
JOINED = {"agent_thought_chunk": "thought", "agent_message_chunk": "text"}
DONE = frozenset({"completed", "failed"})
MODELS_CACHE = "models_cache.json"  # under the home: `{"models": {<id>: {"info": {"context_window": n}}}}`
TICKS_PER_DOLLAR = 10_000_000_000  # `costUsdTicks` (the guide's `grok usage`)
TAIL = 256 * 1024  # bytes read from a log's end for its newest reading


def sessions_root(home: Path) -> Path:
    return home / "sessions"


def find(root: Path, session_id: str) -> Path | None:
    """`<root>/*/<session_id>/updates.jsonl`, the newest where two cwds hold one; None for an id that could name
    another directory (a separator, a glob character, a dot path) or has no log."""
    if not session_id or any(c in session_id for c in "/\\*?[]") or session_id in (".", ".."):
        return None
    try:
        found = [(p.stat().st_mtime, p) for p in root.glob(f"*/{session_id}/{LOG}") if p.is_file()]
    except (OSError, ValueError):  # a log gone between the glob and its stat; a NUL in the id
        return None
    return max(found)[1] if found else None


def summary(path: Path) -> dict:
    """`summary.json` beside the log, {} where it is missing or does not parse."""
    try:
        doc = json.loads((path.parent / SUMMARY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def cwd_of(doc: dict) -> str:
    info = doc.get("info")
    got = info.get("cwd") if isinstance(info, dict) else None
    return got if isinstance(got, str) else ""


def is_subagent(doc: dict) -> bool:
    return str(doc.get("session_kind") or "").startswith("subagent")


def model(path: Path) -> str | None:
    """The model the session runs, from `summary.json` beside its log; None where it is missing or names none."""
    got = summary(path).get("current_model_id")
    return str(got) if isinstance(got, str) and got else None


def _at(rec: dict) -> str | None:
    ts = rec.get("timestamp")
    if not isinstance(ts, int | float) or isinstance(ts, bool):
        return None
    try:
        return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _update(rec: dict) -> dict:
    params = rec.get("params")
    up = params.get("update") if isinstance(params, dict) else None
    return up if isinstance(up, dict) else {}


def _text(content: Any) -> str:
    """An update's text: a `{type: text, text}` block, or a list of `{type: content, content: {…}}` wrappers."""
    if isinstance(content, dict):
        if isinstance(content.get("content"), dict):
            return _text(content["content"])
        return str(content.get("text") or "") if content.get("type") == "text" else ""
    if isinstance(content, list):
        return "\n".join(t for t in (_text(c) for c in content) if t)
    return ""


def _call_line(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    value = next((args[k] for k in CALL_KEYS if isinstance(args.get(k), str) and args[k].strip()), None)
    if value is None:
        qs = args.get("questions")
        if isinstance(qs, list) and qs and isinstance(qs[0], dict) and isinstance(qs[0].get("question"), str):
            value = qs[0]["question"]
        else:
            value = json.dumps(args, ensure_ascii=False) if args else ""
    line = str(value).strip().splitlines()[0] if str(value).strip() else ""
    return line[:CALL_CAP]


def _result(up: dict) -> str:
    text = _text(up.get("content"))
    if not text.strip():
        raw = up.get("rawOutput")
        text = str(raw.get("output_for_prompt") or "") if isinstance(raw, dict) else ""
    return text[:RESULT_CAP]


def _is_prompt(rec: dict) -> bool:
    up = _update(rec)
    return up.get("sessionUpdate") == "user_message_chunk" and bool(_text(up.get("content")).strip())


def _entries(records: list[dict]) -> tuple[list[TranscriptEntry], int]:  # noqa: C901 — TD-3729
    """These updates as entries, oldest first, and how many prompts."""
    out: list[TranscriptEntry] = []
    calls: dict[str, TranscriptEntry] = {}
    prompts = 0
    last: str | None = None  # the kind of the last chunk joined, while nothing else came between
    for rec in records:
        up = _update(rec)
        kind = up.get("sessionUpdate")
        at = _at(rec)
        if kind == "user_message_chunk":
            text = _text(up.get("content"))
            if text.strip():
                prompts += 1
                out.append(TranscriptEntry(kind="prompt", at=at, text=text))
            last = None
        elif kind in JOINED:
            text = _text(up.get("content"))
            if not text:
                continue
            if last == kind and out:
                out[-1].text += text
            else:
                out.append(TranscriptEntry(kind=JOINED[kind], at=at, text=text))
            if JOINED[kind] == "thought":
                out[-1].lines = len(out[-1].text.splitlines())
            last = kind
        elif kind == "tool_call":
            entry = TranscriptEntry(
                kind="tool", at=at, name=str(up.get("title") or ""), call=_call_line(up.get("rawInput"))
            )
            if up.get("toolCallId"):
                calls[str(up["toolCallId"])] = entry
            out.append(entry)
            last = None
        else:
            if kind == "tool_call_update" and up.get("status") in DONE:
                call = calls.get(str(up.get("toolCallId") or ""))
                if call is not None:
                    call.result = _result(up)
                    call.error = up.get("status") == "failed"
            last = None
    return out, prompts


def _lines(data: bytes, end: int) -> list[tuple[int, dict]]:
    """Each parsed record starting before byte `end`, whole, with its offset; a line that does not parse is
    skipped."""
    out, offset = [], 0
    for line in data.splitlines(keepends=True):
        if offset >= end:
            break
        if line.strip():
            try:
                rec = json.loads(line)
            except ValueError:
                rec = None
            if isinstance(rec, dict):
                out.append((offset, rec))
        offset += len(line)
    return out


def read(path: Path, *, before: int | None = None, turns: int = 20, raw: bool = False) -> Transcript:
    """The last `turns` prompts among the records starting before byte `before` of `path`, and every record after
    each of them up to it, as neutral entries; `before` in the answer is the first of those records' offset, None
    when the read reaches the file's start. With `raw`, the last `turns` lines before `before`, as written."""
    data = path.read_bytes()
    size = len(data)
    end = size if before is None else max(0, min(int(before), size))
    turns = max(1, int(turns))
    if raw:
        lines, offset = [], 0
        for line in data[:end].splitlines(keepends=True):
            lines.append((offset, line))
            offset += len(line)
        lines = [(o, b) for o, b in lines if b.strip()][-turns:]
        start = lines[0][0] if lines else end
        return Transcript(
            path=str(path),
            size=size,
            first_at=_first_at(data),
            before=start or None,
            raw="\n".join(b.decode("utf-8", "replace").rstrip("\n") for _o, b in lines),
        )
    kept = _lines(data, end)
    start, seen = 0, 0
    for i in range(len(kept) - 1, -1, -1):
        if _is_prompt(kept[i][1]):
            seen += 1
            start = i
            if seen >= turns:
                break
    if not any(_is_prompt(rec) for _off, rec in kept[:start]):
        start = 0  # nothing a person typed is earlier: the read reaches the file's start
    window = kept[start:]
    entries, prompts = _entries([rec for _off, rec in window])
    last_at = next((a for _o, r in reversed(window) if (a := _at(r))), None)
    return Transcript(
        path=str(path),
        size=size,
        first_at=_first_at(data),
        last_at=last_at,
        turns=prompts,
        before=window[0][0] if window and start > 0 else None,
        entries=entries,
    )


def _first_at(data: bytes) -> str | None:
    for _off, rec in _lines(data, min(len(data), 64 * 1024)):
        if at := _at(rec):
            return at
    return None


def _count(v: Any) -> int:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) and v > 0 else 0


def _window_of(home: Path, model_id: str | None) -> int | None:
    try:
        listed = json.loads((home / MODELS_CACHE).read_text(encoding="utf-8"))["models"]
        got = listed[model_id]["info"]["context_window"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return _count(got) or None


def _reading(line: bytes) -> tuple[int, str | None] | None:
    """The context's size one line says, with its time: a compaction's `tokens_after`, else the update's
    `_meta.totalTokens`."""
    if b"totalTokens" not in line and b"tokens_after" not in line:
        return None
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rec, dict):
        return None
    up = _update(rec)
    if up.get("sessionUpdate") == "auto_compact_completed":
        tokens = _count(up.get("tokens_after"))
    else:
        meta = rec["params"].get("_meta") if isinstance(rec.get("params"), dict) else None
        tokens = _count(meta.get("totalTokens")) if isinstance(meta, dict) else 0
    return (tokens, _at(rec)) if tokens else None


def _newest_reading(path: Path) -> tuple[int, str | None] | None:
    size = path.stat().st_size
    with path.open("rb") as f:
        for start in (max(0, size - TAIL), 0):
            f.seek(start)
            for line in reversed(f.read().splitlines()):
                if got := _reading(line):
                    return got
            if start == 0:
                break
    return None


def context(path: Path, home: Path) -> dict | None:
    """`{tokens, at, window}` from the newest update that says the context's size; the window the home's
    `models_cache.json` gives the session's model, None where it names none or the size is past it."""
    try:
        got = _newest_reading(path)
    except OSError:
        return None
    if got is None:
        return None
    tokens, at = got
    window = _window_of(home, model(path))
    return {"tokens": tokens, "at": at, "window": window if window and tokens <= window else None}


def conversations(root: Path, cwd: Path) -> list[Conversation]:
    """Every session under `root` whose `summary.json` names `cwd`, a subagent's and a log with no timestamped
    line left out, oldest first."""
    out: dict[str, tuple[float, Conversation]] = {}
    for p in root.glob(f"*/*/{LOG}"):
        doc = summary(p)
        if cwd_of(doc) != str(cwd) or is_subagent(doc):
            continue
        try:
            data = p.read_bytes()
            mtime = p.stat().st_mtime
        except OSError:
            continue
        ats = [a for _o, r in _lines(data, len(data)) if (a := _at(r))]
        sid = p.parent.name
        if ats and (sid not in out or mtime > out[sid][0]):
            out[sid] = (mtime, Conversation(id=sid, first_at=ats[0], last_at=ats[-1], size=len(data)))
    return oldest_first([c for _m, c in out.values()])


def _whole(path: Path, cursor: int) -> tuple[bytes, int, int]:
    """The file's whole lines past `cursor` (from 0 when the cursor is past its end: the tool rewrote it),
    where they start, and the cursor after the last of them. Raises OSError."""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        start = cursor if 0 <= cursor <= size else 0
        f.seek(start)
        data = f.read(size - start)
    whole = data.rfind(b"\n") + 1  # a line still being written is read next time
    return data[:whole], start, start + whole


def _records(data: bytes, start: int) -> list[tuple[int, dict]]:
    return [(start + o, r) for o, r in _lines(data, len(data))]


def links(path: Path, cursor: int = 0) -> tuple[list[Link], int]:
    """The URLs the session printed past byte `cursor` — the agent's messages and the tool results, never a
    prompt, a thought or a call's arguments — and the cursor after the last whole line. Raises OSError."""
    data, start, after = _whole(path, cursor)
    out: list[Link] = []
    for _offset, rec in _records(data, start):
        up = _update(rec)
        kind = up.get("sessionUpdate")
        if kind == "agent_message_chunk":
            text = _text(up.get("content"))
        elif kind == "tool_call_update" and up.get("status") in DONE:
            text = _result(up)
        else:
            continue
        out.extend(Link(url=u, at=_at(rec)) for u in urls_in(text))
    return out, after


def prompts(path: Path, cursor: int = 0) -> tuple[list[Prompt], str | None, int]:
    """The prompts past byte `cursor`, each with its reply where one is written; the first text line past the
    cursor before any prompt; and the cursor after the last whole line. A `<system-reminder>` the tool wrote
    into the conversation is no prompt. Raises OSError."""
    data, start, after = _whole(path, cursor)
    out: list[Prompt] = []
    leading: str | None = None
    for _offset, rec in _records(data, start):
        up = _update(rec)
        kind = up.get("sessionUpdate")
        if kind == "user_message_chunk":
            typed = NOTICE_RE.sub("", _text(up.get("content"))).strip("\n")
            if typed.strip():
                # the tool draws the time on the prompt's row, so the row never equals `drawn`: matched as its start
                out.append(replace(drawn_prompt(_at(rec), typed), whole=False))
        elif kind == "agent_message_chunk":
            line = next((x.strip() for x in _text(up.get("content")).splitlines() if x.strip()), "")[:REPLY_CAP]
            if not line:
                continue
            if out:
                if out[-1].reply is None:
                    out[-1].reply = line
            elif leading is None:
                leading = line
    return out, leading, after


def _peak(records: list[tuple[int, dict]]) -> int:
    """The largest `_meta.totalTokens` of the updates that end `records`, back to the `turn_completed` before."""
    peak = 0
    for _offset, rec in reversed(records):
        up = _update(rec)
        if up.get("sessionUpdate") == "turn_completed":
            break
        meta = rec["params"].get("_meta") if isinstance(rec.get("params"), dict) else None
        peak = max(peak, _count(meta.get("totalTokens")) if isinstance(meta, dict) else 0)
    return peak


def _copied(rec: dict) -> bool:
    """A record a fork copied from its source: its `eventId` (`<session id>-<n>`) names another session than the
    one the record is filed under. A record saying neither is the session's own."""
    params = rec.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    event = meta.get("eventId") if isinstance(meta, dict) else None
    session = params.get("sessionId") if isinstance(params, dict) else None
    return isinstance(event, str) and isinstance(session, str) and not event.startswith(f"{session}-")


def _outlived(records: list[tuple[int, dict]], child: str) -> bool:
    """Whether the `subagent_finished` of `child` that follows `records` is the first since its
    `subagent_spawned` and a `turn_completed` lies between: the spawning turn ended first, so no turn holds the
    child's usage. A later finish of one child (a message woke it; not captured) is not read again."""
    ended = False
    for _offset, rec in reversed(records):
        up = _update(rec)
        kind = up.get("sessionUpdate")
        if kind == "turn_completed":
            ended = True
        elif up.get("child_session_id") == child:
            if kind == "subagent_spawned":
                return ended
            if kind == "subagent_finished":
                return False
    return False


def turns(path: Path, cursor: int, conversation: str, cwd: str) -> tuple[list[dict], int]:  # noqa: C901 — TD-3729
    """The turns past byte `cursor` (`spend`, design §4.3 *Spend per turn*): one per model of each
    `turn_completed` that carries a `usage`, `input` the input less the cached and cache-creation tokens it
    counts, `output` the output (the reasoning tokens are in it), `cost` the tool's own `costUsdTicks` (None on a
    turn that ended with a subagent still running: the ledger weighs its tokens), its id
    the turn's prompt id (with the model where a turn ran several). A turn sums a prompt's calls, so it carries
    `context`, the largest one call had (`_peak`), read from before the cursor too. A subagent that outlived the
    turn that spawned it (`_outlived`) adds its own log's turns where it finishes, marked `subagent`, under this
    log's `source`, the finish's offset and time, and this conversation. A fork's copied records add none.
    Raises OSError."""
    data, start, after = _whole(path, cursor)
    out: list[dict] = []
    records = _records(data, start)
    earlier: list[tuple[int, dict]] | None = None  # what an earlier read passed, read once something needs it

    def passed() -> list[tuple[int, dict]]:
        nonlocal earlier
        if earlier is None:
            with path.open("rb") as f:
                earlier = _records(f.read(start), 0)
        return earlier

    for i, (offset, rec) in enumerate(records):
        up = _update(rec)
        usage = up.get("usage")
        if _copied(rec):
            continue
        if up.get("sessionUpdate") == "subagent_finished":
            child = str(up.get("child_session_id") or "")
            if _outlived((passed() if start else []) + records[:i], child):
                # the parent's log is `<sessions>/<cwd>/<id>/`; a child in a worktree is under another cwd
                log = find(path.parent.parent.parent, child)
                for turn in turns(log, 0, conversation, cwd)[0] if log else []:
                    out.append(turn | {"at": _at(rec), "source": str(path), "offset": offset, "subagent": True})
            continue
        if up.get("sessionUpdate") != "turn_completed" or not isinstance(usage, dict):
            continue
        since = records[:i]
        if start and not any(_update(r).get("sessionUpdate") == "turn_completed" for _o, r in since):
            since = passed() + since
        peak = _peak(since)
        by_model = usage.get("modelUsage")
        by_model = by_model if isinstance(by_model, dict) and by_model else {model(path) or "": usage}
        for name, u in by_model.items():
            if not isinstance(u, dict):
                continue
            cached, written = _count(u.get("cachedReadTokens")), _count(u.get("cacheCreationTokens"))
            tid = str(up.get("prompt_id") or "") or f"@{offset}"
            if len(by_model) > 1:
                tid = f"{tid}:{name}"
            ticks = u.get("costUsdTicks")
            priced = isinstance(ticks, int | float) and not isinstance(ticks, bool)
            out.append(
                {
                    "at": _at(rec),
                    "id": tid,
                    "source": str(path),
                    "offset": offset,
                    "model": str(name),
                    "input": max(0, _count(u.get("inputTokens")) - cached - written),
                    "output": _count(u.get("outputTokens")),
                    "cache_read": cached,
                    "cache_write": written,
                    "cost": ticks / TICKS_PER_DOLLAR if priced else None,
                    "response": tid,
                    "conversation": conversation,
                    "cwd": cwd,
                    "subagent": False,
                }
            )
            if peak or _count(usage.get("modelCalls")) > 1:  # one call's input is its context
                out[-1]["context"] = peak
    return out, after
