"""Gemini CLI's chats as the neutral shape (design §4.3 *The second adapter: Gemini CLI*, *Reads*, TD-786).

A session's chat is one JSON object per line under `<home>/.gemini/tmp/<slug>/chats/`, in a file named
`session-<UTC minute>[-<n>]-<id[:8]>.jsonl` whose first record names the session (`sessionId`); a
subagent's chats are under `chats/<parent id>/`. **A record is written again under its id as it grows**,
and patch records amend earlier ones — `$set` the metadata (or every message at once), `$patch` a
message's content and its tool calls' results, `$rewindTo` drops a message and everything after it — so
the reader replays the file as the tool's own reader does (0.64.0's `createJsonlRecordAccumulator`)
before mapping `user` and `gemini` records to neutral entries. Only here are the tool's field names
known — `type`, `content`, `thoughts`, `toolCalls`, `functionResponse`, `tokens` — and none of them
leaves this module.

What each message becomes:

- a `user` record's text: a **prompt**, as it was typed (`typed`) — the tool's own records and wrappers
  around what was typed are left out or taken off, as Claude Code's start context is;
- a `user` record's `functionResponse` parts: the **result** of the tool call they answer, by its id;
- a `gemini` record: its thoughts as one **thought**, its text as **text**, each of its tool calls as a
  **tool** with the result the call carries;

and every other record (`info`, `warning`, `error`) is skipped.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sessionorc.adapters import Conversation, Link, Prompt, Transcript, TranscriptEntry
from sessionorc.instants import instant
from shiftlead.adapters.claude_code.transcript import DRAWN_CAP, PROMPT_CAP, REPLY_CAP, urls_in

# what the tool itself writes as a `user` text, which no person typed: its first record (the workspace it set up),
# a hook's `additionalContext` (the start context, the mail) and a background command's end
NOT_TYPED = ("<session_context>", "<hook_context>", "[Background command ")
# what the tool sends of its own mid-turn, as a new `user` record whose `displayContent` is the line last typed:
# its loop recovery's feedback, and the next-speaker check's nudge
LOOP_FEEDBACK = "System: Potential loop detected. Details: "
CONTINUE = "Please continue."
# a `/compress`'s summary is the model's raw answer, so anything may come before its tag (a scratchpad, a code
# fence, a lead-in line): it is known by the tag and by the tool's own answer to it on the next line
SNAPSHOT = "<state_snapshot>"
SNAPSHOT_ANSWER = "Got it. Thanks for the additional context!"
# a message typed mid-turn is written inside the tool's steering wrapper (`experimental.modelSteering`)
STEERED = re.compile(r"\AUser steering update:\n<user_input>\n(.*?)\n?</user_input>", re.S)
# a `!` shell-mode line is written as a report of what it ran
SHELL_RAN = re.compile(r"\AI ran the following shell command:\n```sh\n(.*?)\n```\n\nThis produced the following", re.S)
SHELL_ESCAPED = re.compile(r"\\([\\`])")  # the tool writes the command with `\\` and `` ` `` backslash-escaped
# the glyph the pane draws before a line typed: the composer's prompt, a steered message's, a shell command's
PROMPT_GLYPH, STEERED_GLYPH, SHELL_GLYPH = ">", "\U0001f4a1 Steering Hint:", "$"
HEAD = 64 * 1024  # bytes read from a file's start for its first record
TAIL = 256 * 1024  # bytes read from the end for the last turn (`context`, `model_in_use`)
RESULT_CAP = 20_000  # characters of one tool result carried (the reader folds it anyway)
CALL_CAP = 200  # characters of a call's one line
# which argument is the call's line, in order, as the pane draws `Shell(<command>)` or `ReadFile(<path>)`
CALL_KEYS = ("command", "file_path", "absolute_path", "dir_path", "path", "pattern", "url", "query", "prompt")
# a tool call's `status` words that mark it failed (TD-1719): `error` where the tool could not do the call (a
# file not found, a tool the run does not offer), as the captured fixtures hold; `cancelled` where it was declined
# or stopped, the third of the tool's own statuses (0.66.0's `CoreToolCallStatus`). A shell command that ran and
# exited non-zero is `success`: its exit code is in its output, not its status.
FAILED = frozenset({"error", "cancelled"})
WINDOW = 1_048_576  # the tool's own token limit for the Gemini models (design §4.3 `context`)
GEMMA_WINDOW = 256_000  # and for a Gemma one


def chats_root(home: Path) -> Path:
    """Where the tool keeps every project's chats under a home (`GEMINI_CLI_HOME`)."""
    return home / ".gemini" / "tmp"


def session_of(path: Path) -> str | None:
    """The `sessionId` of a chat's first record, None when it names none."""
    try:
        with path.open("rb") as f:
            head = f.read(HEAD)
        d = json.loads(head.split(b"\n", 1)[0])
    except (OSError, ValueError):
        return None
    sid = d.get("sessionId") if isinstance(d, dict) else None
    return sid if isinstance(sid, str) else None


def find(root: Path, session_id: str) -> Path | None:
    """The session's chat under `root` (design §4.3 `transcript_path`): a top-level file of a project's
    `chats/` named for the id's first eight characters whose first record names the id — a subagent's,
    under `chats/<parent id>/`, never — the newest where several do. None when there is none."""
    if not session_id or any(c in session_id for c in "*?[]/"):
        return None
    found = [p for p in root.glob(f"*/chats/session-*-{session_id[:8]}.jsonl") if session_of(p) == session_id]
    if not found:
        return None
    try:
        return max(found, key=lambda p: p.stat().st_mtime)
    except OSError:
        return None


def cwd_of(path: Path) -> str:
    """The directory a chat's project is (its `.project_root`, beside `chats/`), "" when unrecorded."""
    project = path.parent
    while project.name != "chats" and project != project.parent:
        project = project.parent
    try:
        return (project.parent / ".project_root").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def replay(data: bytes) -> tuple[dict[str, tuple[int, dict]], dict]:
    """The file's messages after every patch, in the tool's order — `{id: (offset of its first line,
    record)}` — and its metadata, replayed as the tool's reader does: a message written again replaces
    the earlier one in its place, `$rewindTo` drops the message it names and every later one (all of
    them when it names none), `$patch` amends a message's content and its tool calls' results, removes
    and reorders, and `$set` merges metadata, its `messages` replacing every message."""
    messages: dict[str, tuple[int, dict]] = {}
    meta: dict = {}
    offset = 0
    for line in data.splitlines(keepends=True):
        at, offset = offset, offset + len(line)
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("$rewindTo"), str):
            ids = list(messages)
            cut = ids.index(d["$rewindTo"]) if d["$rewindTo"] in messages else 0
            for mid in ids[cut:]:
                del messages[mid]
        elif isinstance(d.get("$patch"), dict):
            _patch(messages, d["$patch"])
        elif isinstance(d.get("id"), str):
            first = messages[d["id"]][0] if d["id"] in messages else at
            messages[d["id"]] = (first, d)
        elif isinstance(d.get("$set"), dict):
            if isinstance(d["$set"].get("messages"), list):
                messages = {m["id"]: (at, m) for m in d["$set"]["messages"] if isinstance(m, dict) and _is_message(m)}
            meta.update({k: v for k, v in d["$set"].items() if k != "messages"})
        elif isinstance(d.get("sessionId"), str) and isinstance(d.get("projectHash"), str):
            meta.update({k: v for k, v in d.items() if k != "messages"})
            for m in d.get("messages") if isinstance(d.get("messages"), list) else []:
                if isinstance(m, dict) and _is_message(m):
                    messages[m["id"]] = (at, m)  # a header that carries messages: an older file, or one rewritten whole
    return messages, meta


def _is_message(d: dict) -> bool:
    return isinstance(d.get("id"), str) and "$patch" not in d


def _patch(messages: dict[str, tuple[int, dict]], p: dict) -> None:
    updates = p.get("updates") if isinstance(p.get("updates"), list) else []
    for update in [p, *updates]:
        if not isinstance(update, dict) or not isinstance(update.get("id"), str) or update["id"] not in messages:
            continue
        rec = messages[update["id"]][1]
        if update.get("content") is not None:
            rec["content"] = update["content"]
        if isinstance(update.get("toolCalls"), list) and isinstance(rec.get("toolCalls"), list):
            for tp in update["toolCalls"]:
                if not isinstance(tp, dict):
                    continue
                tc = next((t for t in rec["toolCalls"] if isinstance(t, dict) and t.get("id") == tp.get("id")), None)
                if tc is not None and "result" in tp:
                    tc["result"] = tp["result"]
    for mid in p.get("removeIds") if isinstance(p.get("removeIds"), list) else []:
        if isinstance(mid, str):
            messages.pop(mid, None)
    if isinstance(p.get("orderIds"), list):
        ordered = [i for i in dict.fromkeys(p["orderIds"]) if isinstance(i, str) and i in messages]
        rest = [i for i in messages if i not in set(ordered)]
        reordered = {i: messages[i] for i in [*rest, *ordered]}
        messages.clear()
        messages.update(reordered)


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _parts(content: Any) -> list[dict]:
    if isinstance(content, str):
        return [{"text": content}]
    return [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []


def _text(content: Any) -> str:
    """The text parts of a content, a thought part (which a resume's patch writes into it) left out."""
    return "".join(str(p["text"]) for p in _parts(content) if isinstance(p.get("text"), str) and not p.get("thought"))


def _response_text(part: dict) -> str:
    """A `functionResponse` part's output as the pane would show it: its `output`, else its response."""
    resp = (part.get("functionResponse") or {}).get("response")
    out = resp.get("output") if isinstance(resp, dict) else None
    if not isinstance(out, str):
        out = "" if resp is None else json.dumps(resp, ensure_ascii=False)
    return out[:RESULT_CAP]


def _call_line(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    value = next((args[k] for k in CALL_KEYS if isinstance(args.get(k), str) and args[k].strip()), None)
    if value is None:
        value = json.dumps(args, ensure_ascii=False) if args else ""
    line = str(value).strip().splitlines()[0] if str(value).strip() else ""
    return line[:CALL_CAP]


def typed(rec: dict) -> tuple[str, str] | None:
    """A message's line as the person typed it and the glyph its pane row opens with, or None where it holds none
    (design §4.3 *Reads*). `displayContent` is what was typed where the tool sends the model more (an `@file`'s
    content, a custom command's text, a hook's context), and is read in `content`'s place."""
    if rec.get("type") != "user":
        return None
    shown = rec.get("displayContent")
    parts = _parts(rec.get("content"))
    sent = str(parts[0].get("text") or "") if parts else ""
    if sent.startswith(LOOP_FEEDBACK) or (sent == CONTINUE and shown is not None and _text(shown) != CONTINUE):
        return None  # the tool's own message: its `displayContent` repeats a line already listed
    if shown is None:  # no hook ran: every part but the tool's own is what was typed
        shown = [p for p in parts if not str(p.get("text") or "").startswith("<hook_context>")]
    text = _text(shown)
    if not text.strip() or text.lstrip().startswith(NOT_TYPED):
        return None
    if steered := STEERED.match(text):
        line = steered.group(1)
        return None if not line.strip() or line.startswith(NOT_TYPED) else (line.strip("\n"), STEERED_GLYPH)
    if ran := SHELL_RAN.match(text):
        return "!" + SHELL_ESCAPED.sub(r"\1", ran.group(1)), SHELL_GLYPH
    return text.strip("\n"), PROMPT_GLYPH


def _compactions(data: bytes) -> tuple[set[str], set[str], int | None]:
    """The ids of the records each `/compress` of the file wrote — its summary, the answer and the kept history —
    those of one not yet closed, and the offset that one starts at (None when none is open). The tool appends them
    back to back and then the `$patch` that removes what they replace, each record with its own time, so the block
    is known by its place. It opens at a `user` record without `displayContent` that holds the tag and whose next
    line is the tool's own answer (a typed line that only mentions the tag is followed by a `$set`), and ends at
    the first line that is no such record: the `$patch`, or, where the tool died before writing it, whatever it
    wrote next. A last line that may yet be a summary is open too."""
    closed: set[str] = set()
    candidate: tuple[int, str] | None = None  # a summary's offset and id, its answer not read yet
    block: tuple[int, set[str]] | None = None
    pos = 0
    for line in data.splitlines(keepends=True):
        offset, pos = pos, pos + len(line)
        if candidate is None and block is None and SNAPSHOT.encode() not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            d = None
        message = isinstance(d, dict) and _is_message(d) and d.get("type") in ("user", "gemini")
        bare = message and "displayContent" not in d
        if block is not None:
            if bare:
                block[1].add(d["id"])
                continue
            closed |= block[1]
            block = None
        if candidate is not None:
            answered = bare and d["type"] == "gemini" and _text(d.get("content")).strip() == SNAPSHOT_ANSWER
            if answered:
                block = (candidate[0], {candidate[1], d["id"]})
            candidate = None
            if answered:
                continue
        if bare and d["type"] == "user" and SNAPSHOT in _text(d.get("content")):
            candidate = (offset, d["id"])
    if block is not None:
        return closed, block[1], block[0]
    if candidate is not None:
        return closed, {candidate[1]}, candidate[0]
    return closed, set(), None


def _type_kept(data: bytes, messages: dict[str, tuple[int, dict]]) -> None:
    """Give each user message of a `/compress`'s kept history, a copy written without `displayContent`, the one of
    the record it copies, so it reads as what was typed; a copy of no record in the file, the summary among them,
    holds no line typed (design §4.3 *Reads*). Of a block not yet closed nothing is drawn: what it copies is still
    there."""
    closed, unclosed, _at = _compactions(data)
    for mid in unclosed:
        messages.pop(mid, None)
    shown: dict[str, Any] = {}  # a written record's content to its `displayContent`
    for line in data.splitlines():
        if b'"user"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("type") != "user":
            continue
        if d.get("id") not in closed and d.get("id") not in unclosed:
            shown[json.dumps(d.get("content"), sort_keys=True)] = d.get("displayContent")
    for mid, (_off, rec) in messages.items():
        if rec.get("type") == "user" and mid in closed:
            rec["displayContent"] = shown.get(json.dumps(rec.get("content"), sort_keys=True), [])


def _is_prompt(rec: dict) -> bool:
    return typed(rec) is not None


def _entries(records: list[dict]) -> tuple[list[TranscriptEntry], int]:
    """These messages as entries, oldest first, and how many prompts."""
    out: list[TranscriptEntry] = []
    calls: dict[str, TranscriptEntry] = {}
    prompts = 0
    for rec in records:
        at = str(rec["timestamp"]) if rec.get("timestamp") else None
        kind = rec.get("type")
        if kind == "user":
            for part in _parts(rec.get("content")):
                if isinstance(part.get("functionResponse"), dict):
                    call = calls.get(str(part["functionResponse"].get("id") or ""))
                    if call is not None:
                        call.result = _response_text(part)
            if line := typed(rec):
                prompts += 1
                out.append(TranscriptEntry(kind="prompt", at=at, text=line[0]))
            continue
        if kind != "gemini":
            continue
        thoughts = [t for t in _list(rec.get("thoughts")) if isinstance(t, dict)]
        thought = "\n\n".join(
            "\n".join(s for s in (str(t.get("subject") or ""), str(t.get("description") or "")) if s) for t in thoughts
        ).strip()
        if thought:
            out.append(TranscriptEntry(kind="thought", at=at, text=thought, lines=len(thought.splitlines())))
        text = _text(rec.get("content"))
        if text.strip():
            out.append(TranscriptEntry(kind="text", at=at, text=text))
        for tc in _list(rec.get("toolCalls")):
            if not isinstance(tc, dict):
                continue
            entry = TranscriptEntry(kind="tool", at=at, name=str(tc.get("name") or ""), call=_call_line(tc.get("args")))
            results = [p for p in _parts(tc.get("result")) if isinstance(p.get("functionResponse"), dict)]
            if results:
                entry.result = "\n".join(_response_text(p) for p in results)
            entry.error = tc.get("status") in FAILED  # design §4.3 `read_transcript`'s `error` (TD-1719)
            if tc.get("id"):
                calls[str(tc["id"])] = entry  # a response names its call by id; one with none answers nothing
            out.append(entry)
    return out, prompts


def read(path: Path, *, before: int | None = None, turns: int = 20, raw: bool = False) -> Transcript:
    """The last `turns` prompts among the messages whose first line is before byte `before` of `path`, and
    every message after each of them up to it, as neutral entries; `before` in the answer is the first of
    those messages' offset, None when no message is earlier. With `raw`, the last `turns` lines before
    `before`, as the file has them. The file is replayed whole: a patch may amend any earlier message."""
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
    messages, meta = replay(data)
    _type_kept(data, messages)
    # each message's offset made non-decreasing in the replayed order, so the messages before an offset are
    # a prefix: a reorder or a `$set` of every message gives an earlier offset to a later message
    ordered, floor = [], 0
    for off, rec in messages.values():
        floor = max(floor, off)
        ordered.append((floor, rec))
    kept = [(off, rec) for off, rec in ordered if off < end]
    start, seen = 0, 0
    for i in range(len(kept) - 1, -1, -1):
        if _is_prompt(kept[i][1]):
            seen += 1
            start = i
            if seen >= turns:
                break
    while start > 0 and kept[start - 1][0] == kept[start][0]:
        start -= 1  # messages sharing an offset (one `$set` wrote them) are read together, never split by a page
    if not any(_is_prompt(rec) for _off, rec in kept[:start]):
        start = 0  # nothing a person typed is earlier: the read reaches the file's start
    window = kept[start:]
    entries, prompts = _entries([rec for _off, rec in window])
    last_at = next((str(r["timestamp"]) for _o, r in reversed(window) if r.get("timestamp")), None)
    return Transcript(
        path=str(path),
        size=size,
        first_at=str(meta.get("startTime") or "") or _first_at(data),
        last_at=last_at,
        turns=prompts,
        before=window[0][0] if window and start > 0 else None,
        entries=entries,
    )


def _first_at(data: bytes) -> str | None:
    for line in data[:HEAD].splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(at := d.get("startTime") or d.get("timestamp"), str) and instant(at):
            return at
    return None


def _last_at(path: Path, size: int) -> str | None:
    """The last record's `timestamp` (else the header's `startTime`), read backwards from the file's end
    `TAIL` bytes at a time until one is found; None when there is none."""
    end, carry = size, b""
    with path.open("rb") as f:
        while end > 0:
            start = max(0, end - TAIL)
            f.seek(start)
            lines = (f.read(end - start) + carry).split(b"\n")
            carry = lines.pop(0) if start > 0 else b""
            for line in reversed(lines):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if (
                    isinstance(d, dict)
                    and isinstance(at := d.get("timestamp") or d.get("startTime"), str)
                    and instant(at)
                ):
                    return at
            end = start
    return None


def conversation(path: Path) -> Conversation | None:
    """One chat as design §4.3 `conversations` lists it: the session its first record names, the instants of
    its first and last timestamped records and its bytes, read from its head and tail. None when it names no
    session, holds no timestamped record, or cannot be read."""
    sid = session_of(path)
    if sid is None:
        return None
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            first = _first_at(f.read(HEAD))
        last = _last_at(path, size) if first else None
    except OSError:
        return None
    if not first or not last:
        return None
    return Conversation(id=sid, first_at=first, last_at=last, size=size)


def project_chats(root: Path, cwd: Path) -> list[Path]:
    """The top-level chats of every project under `root` whose `.project_root` names `cwd` — a subagent's,
    under `chats/<parent id>/`, never."""
    out: list[Path] = []
    try:
        projects = [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return out
    for project in projects:
        try:
            named = (project / ".project_root").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if named and Path(named) == Path(cwd):
            out.extend(p for p in (project / "chats").glob("*.jsonl") if p.is_file())
    return out


def last_turns(path: Path):
    """The file's `gemini` records that carry tokens, newest first, from its last `TAIL` bytes: the one
    read `context` and `model_in_use` share."""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL))
            chunk = f.read()
    except OSError:
        return
    for line in reversed(chunk.splitlines()):
        if b'"gemini"' not in line or b'"tokens"' not in line:
            continue
        try:
            d = json.loads(line)  # the tail's first line may be a fragment: it just fails
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("type") == "gemini" and isinstance(d.get("tokens"), dict):
            yield d


def window_for(model: str) -> int:
    return GEMMA_WINDOW if model.lower().startswith("gemma") else WINDOW


def _count(tokens: dict, key: str) -> int:
    v = tokens.get(key)
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) and v > 0 else 0


def context(path: Path) -> dict | None:
    """`{tokens, at, window}` from the last turn: the prompt it sent (`tokens.input`, which counts its
    cached tokens), stamped with the record's time, the window the tool's own for its model."""
    for d in last_turns(path):
        tokens = _count(d["tokens"], "input")
        if tokens > 0:
            return {"tokens": tokens, "at": d.get("timestamp"), "window": window_for(str(d.get("model") or ""))}
    return None


def model(path: Path) -> str | None:
    return next((str(d["model"]) for d in last_turns(path) if d.get("model")), None)


def _record_urls(d: dict) -> list[str]:
    """The URLs one message printed: a `gemini` record's text and its calls' results, a `user` record's
    function responses. A person's prompt, a thought and a call's arguments hold none."""
    texts: list[str] = []
    if d.get("type") == "gemini":
        texts.append(_text(d.get("content")))
        for tc in d.get("toolCalls") or []:
            if isinstance(tc, dict):
                texts += [
                    _response_text(p) for p in _parts(tc.get("result")) if isinstance(p.get("functionResponse"), dict)
                ]
    elif d.get("type") == "user":
        texts += [_response_text(p) for p in _parts(d.get("content")) if isinstance(p.get("functionResponse"), dict)]
    return [u for t in texts for u in urls_in(t)]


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


def links(path: Path, cursor: int = 0) -> tuple[list[Link], int]:
    """The URLs the chat printed past byte `cursor`, oldest first, a message written again read once at its
    last line, and the cursor after the last whole line. Raises OSError when the file cannot be read."""
    data, _start, after = _whole(path, cursor)
    last: dict[str, dict] = {}
    for line in data.splitlines():
        if b"http" not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("id"), str):
            last.pop(d["id"], None)
            last[d["id"]] = d
    out = [
        Link(url=u, at=str(d["timestamp"]) if d.get("timestamp") else None)
        for d in last.values()
        for u in _record_urls(d)
    ]
    return out, after


def _prompt(at: str | None, line: str, glyph: str) -> Prompt:
    """A `Prompt` of a line typed, with the pane row the tool draws for it: the glyph, a space and the first
    line, cut at `DRAWN_CAP` — a shell command's without the `!` that the composer alone draws."""
    drawn = line[1:] if glyph == SHELL_GLYPH else line
    first = next((x.strip() for x in drawn.splitlines() if x.strip()), "")
    return Prompt(
        at=at,
        text=line[:PROMPT_CAP],
        drawn=f"{glyph} {first[:DRAWN_CAP]}".rstrip(),
        whole=len(first) <= DRAWN_CAP,
    )


def prompts(path: Path, cursor: int = 0) -> tuple[list[Prompt], str | None, int]:
    """The prompts past byte `cursor`, each with its reply where one is written; the first text line past the
    cursor before any prompt; and the cursor after the last whole line (design §4.3 `prompts`, TD-3616). A
    message written again is read once. A `/compress` appends its summary and the history it keeps as new records:
    those are no new prompt and no reply. The tool writes them one by one, so the blocks are looked for in the
    whole file, not only past the cursor, and the cursor is left before one not yet closed. Raises OSError."""
    data, _start, after = _whole(path, 0)
    start = cursor if 0 <= cursor <= after else 0
    compacted, _unclosed, open_at = _compactions(data)
    if open_at is not None and open_at >= start:
        after = open_at
    out: list[Prompt] = []
    leading: str | None = None
    seen: set[str] = set()
    for line in data[start:after].splitlines():
        if b'"user"' not in line and b'"gemini"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("type") not in ("user", "gemini"):
            continue
        at = str(d["timestamp"]) if d.get("timestamp") else None
        rid = str(d.get("id") or "")
        if rid in compacted:
            continue
        if d["type"] == "user":
            if (line_typed := typed(d)) is not None and rid not in seen:
                seen.add(rid)
                out.append(_prompt(at, *line_typed))
            continue
        reply = next((x.strip() for x in _text(d.get("content")).splitlines() if x.strip()), "")[:REPLY_CAP]
        if not reply:
            continue
        if out:
            if out[-1].reply is None:
                out[-1].reply = reply
        elif leading is None:
            leading = reply
    return out, leading, after


def turns(path: Path, cursor: int, conversation: str, cwd: str, subagent: bool) -> tuple[list[dict], int]:
    """The turns past byte `cursor` (`spend`, design §4.3 *Spend per turn*): each `gemini` record with
    tokens, the four kinds kept apart — `cache_read` the cached tokens, `input` the rest of the input,
    `output` the output and the thoughts (billed as output), no cache writes — a record written again
    counted once, at its last line, its id the turn's `id` and `response`. Raises OSError."""
    data, start, after = _whole(path, cursor)
    by_id: dict[str, dict] = {}
    pos = start
    for line in data.splitlines(keepends=True):
        offset, pos = pos, pos + len(line)
        if b'"tokens"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("type") != "gemini" or not isinstance(d.get("tokens"), dict):
            continue
        t = d["tokens"]
        cached = _count(t, "cached")
        rid = str(d.get("id") or "") or f"@{offset}"
        by_id.pop(rid, None)
        by_id[rid] = {
            "at": d.get("timestamp"),
            "id": rid,
            "source": str(path),
            "offset": offset,
            "model": str(d.get("model") or ""),
            "input": max(0, _count(t, "input") - cached),
            "output": _count(t, "output") + _count(t, "thoughts"),
            "cache_read": cached,
            "cache_write": 0,
            "cost": None,
            "response": rid,
            "conversation": conversation,
            "cwd": cwd,
            "subagent": subagent,
        }
    return list(by_id.values()), after
