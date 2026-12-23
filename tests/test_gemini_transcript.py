"""The Gemini CLI adapter's reads (design §4.3 *The second adapter: Gemini CLI*, *Reads*, TD-786 slice 1): the
chat found by the id its first record names, the replay of re-written records and patches, paging by byte
offset, the context and its window, links read once per record, and spend over every chat, subagents' too.
The captured chats are the conformance suite's; these are the record shapes no capture holds yet."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from sessionorc.seats import WEIGHTS, weight_for
from shiftlead.adapters.gemini import FAMILIES, GeminiAdapter, model_family
from shiftlead.adapters.gemini import transcript as t

pytestmark = pytest.mark.unit

SID = "0b22427e-9282-4281-88e1-c62d1dc4ecb1"


def _meta(sid: str = SID) -> dict:
    return {"sessionId": sid, "projectHash": "h", "startTime": "2026-10-22T07:05:00.000Z", "kind": "main"}


def _user(mid: str, text: str, at: str = "2026-10-22T07:05:01.000Z") -> dict:
    return {"id": mid, "timestamp": at, "type": "user", "content": [{"text": text}]}


def _gemini(mid: str, text: str, *, tokens: dict | None = None, model: str = "gemini-3.8-flash", **kw) -> dict:
    rec = {"id": mid, "timestamp": "2026-10-22T07:05:02.000Z", "type": "gemini", "content": text, "model": model}
    if tokens is not None:
        rec["tokens"] = tokens
    return {**rec, **kw}


def _write(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "profiles.yml").write_text(
        f"default: g\nprofiles:\n  g: {{adapter: gemini, account: g, config_dir: {tmp_path / 'gm'}}}\n"
    )
    return "g"


def _chats(tmp_path: Path, slug: str = "repo") -> Path:
    project = tmp_path / "gm" / ".gemini" / "tmp" / slug
    (project / "chats").mkdir(parents=True, exist_ok=True)
    (project / ".project_root").write_text("/work/repo")
    return project / "chats"


def test_the_chat_is_the_top_level_file_whose_first_record_names_the_id(tmp_path, profile):
    chats = _chats(tmp_path)
    mine = _write(chats / f"session-2026-10-22T07-05-{SID[:8]}.jsonl", [_meta(), _user("u1", "hi")])
    # another session's chat sharing the id's first eight characters, and a subagent's under the parent
    _write(chats / f"session-2026-10-22T07-06-{SID[:8]}.jsonl", [_meta(SID[:8] + "-other")])
    _write(chats / SID / f"session-2026-10-22T07-07-{SID[:8]}.jsonl", [_meta()])
    ad = GeminiAdapter()
    assert ad.transcript_path(SID, Path("/work/repo"), profile) == mine
    assert ad.transcript_path("no-such-session", Path("/work/repo"), profile) is None
    assert ad.transcript_path("*", Path("/work/repo"), profile) is None
    assert ad.read_transcript(SID, Path("/work/repo"), "unknown-profile") is None


def test_a_record_written_again_keeps_its_place_and_its_last_content():
    data = "".join(
        json.dumps(r) + "\n"
        for r in [_meta(), _user("u1", "first"), _gemini("g1", "par"), _user("u2", "second"), _gemini("g1", "partial")]
    ).encode()
    messages, meta = t.replay(data)
    assert list(messages) == ["u1", "g1", "u2"]
    assert messages["g1"][1]["content"] == "partial"
    assert meta["sessionId"] == SID


def test_rewind_drops_the_named_message_and_every_later_one():
    recs = [_meta(), _user("u1", "a"), _gemini("g1", "b"), _user("u2", "c"), _gemini("g2", "d"), {"$rewindTo": "u2"}]
    messages, _ = t.replay("".join(json.dumps(r) + "\n" for r in recs).encode())
    assert list(messages) == ["u1", "g1"]
    messages, _ = t.replay("".join(json.dumps(r) + "\n" for r in [*recs, {"$rewindTo": "gone"}]).encode())
    assert messages == {}  # a rewind to an id it does not hold clears every message, as the tool's reader does


def test_a_patch_amends_content_and_results_removes_and_reorders():
    call = {"id": "c1", "name": "run_shell_command", "args": {"command": "ls"}}
    recs = [
        _meta(),
        _user("u1", "a"),
        _gemini("g1", "b", toolCalls=[call]),
        {"id": "x", "type": "info", "content": "update available"},
        {
            "$patch": {
                "updates": [
                    {"id": "g1", "content": [{"text": "thinking", "thought": True}, {"text": "done"}]},
                    {
                        "id": "g1",
                        "toolCalls": [
                            {
                                "id": "c1",
                                "result": [{"functionResponse": {"id": "c1", "response": {"output": "f.txt"}}}],
                            }
                        ],
                    },
                ],
                "removeIds": ["x"],
                "orderIds": ["g1", "u1"],
            }
        },
    ]
    messages, _ = t.replay("".join(json.dumps(r) + "\n" for r in recs).encode())
    assert list(messages) == ["g1", "u1"]
    entries, prompts = t._entries([rec for _o, rec in messages.values()])
    assert prompts == 1
    text = next(e for e in entries if e.kind == "text")
    assert text.text == "done"  # a thought part is never read as text
    tool = next(e for e in entries if e.kind == "tool")
    assert (tool.name, tool.call, tool.result) == ("run_shell_command", "ls", "f.txt")


def test_the_preamble_is_no_prompt_and_a_function_response_answers_its_call(tmp_path):
    call = {"id": "c1", "name": "read_file", "args": {"absolute_path": "/w/a.py"}}
    path = _write(
        tmp_path / "c.jsonl",
        [
            _meta(),
            _user("p0", "<session_context>\nThis is the Gemini CLI."),
            _user("u1", "read it"),
            _gemini("g1", "", toolCalls=[call], thoughts=[{"subject": "Reading", "description": "the file"}]),
            {
                "id": "r1",
                "type": "user",
                "content": [{"functionResponse": {"id": "c1", "response": {"output": "x = 1"}}}],
            },
        ],
    )
    tr = t.read(path)
    assert tr.turns == 1
    assert [(e.kind, e.text or e.call) for e in tr.entries] == [
        ("prompt", "read it"),
        ("thought", "Reading\nthe file"),
        ("tool", "/w/a.py"),
    ]
    assert tr.entries[-1].result == "x = 1"
    assert tr.first_at == "2026-10-22T07:05:00.000Z" and tr.before is None


def test_a_read_pages_back_by_the_first_line_of_each_message(tmp_path):
    recs = [_meta()]
    for i in range(5):
        recs += [_user(f"u{i}", f"prompt {i}"), _gemini(f"g{i}", f"answer {i}")]
    path = _write(tmp_path / "c.jsonl", recs)
    last = t.read(path, turns=2)
    assert [e.text for e in last.entries] == ["prompt 3", "answer 3", "prompt 4", "answer 4"]
    earlier = t.read(path, turns=2, before=last.before)
    assert [e.text for e in earlier.entries] == ["prompt 1", "answer 1", "prompt 2", "answer 2"]
    first = t.read(path, turns=2, before=earlier.before)
    assert [e.text for e in first.entries] == ["prompt 0", "answer 0"] and first.before is None
    raw = t.read(path, raw=True, turns=3)
    assert len(raw.raw.splitlines()) == 3


def test_context_is_the_last_turns_input_and_the_models_window(tmp_path):
    path = _write(
        tmp_path / "c.jsonl",
        [_meta(), _gemini("g1", "a", tokens={"input": 900, "cached": 100}), _gemini("g2", "b", tokens={"input": 1200})],
    )
    assert t.context(path) == {"tokens": 1200, "at": "2026-10-22T07:05:02.000Z", "window": 1_048_576}
    assert t.model(path) == "gemini-3.8-flash"
    gemma = _write(tmp_path / "m.jsonl", [_meta(), _gemini("g1", "a", tokens={"input": 50}, model="gemma-4-27b")])
    assert t.context(gemma)["window"] == 256_000
    assert t.context(_write(tmp_path / "e.jsonl", [_meta(), _user("u1", "hi")])) is None


def test_links_are_read_once_per_record_at_its_last_line(tmp_path):
    path = _write(
        tmp_path / "c.jsonl",
        [
            _meta(),
            _user("u1", "see https://example.com/asked"),  # a person's prompt holds no link
            _gemini("g1", "PR at https://github.com/o/r/pull/1"),
            _gemini("g1", "PR at https://github.com/o/r/pull/1 and http://localhost:8000/x"),
        ],
    )
    found, cursor = t.links(path)
    assert [x.url for x in found] == ["https://github.com/o/r/pull/1"]
    assert cursor == path.stat().st_size
    assert t.links(path, cursor) == ([], cursor)


def test_spend_reads_every_chat_and_a_subagents_as_its_parents(tmp_path, profile):
    chats = _chats(tmp_path)
    tokens = {"input": 1000, "output": 10, "cached": 600, "thoughts": 5}
    _write(chats / f"session-2026-10-22T07-05-{SID[:8]}.jsonl", [_meta(), _gemini("g1", "a", tokens=tokens)])
    _write(
        chats / SID / "session-2026-10-22T07-06-aaaaaaaa.jsonl",
        [_meta("sub"), _gemini("s1", "b", tokens={"input": 50}), _gemini("s1", "b!", tokens={"input": 60})],
    )
    ad = GeminiAdapter()
    got = ad.spend(profile, {})
    assert got["reason"] == "ok"
    by = {x["id"]: x for x in got["turns"]}
    assert set(by) == {"g1", "s1"}
    g1 = by["g1"]
    assert (g1["input"], g1["cache_read"], g1["output"], g1["cache_write"]) == (400, 600, 15, 0)
    assert (g1["conversation"], g1["cwd"], g1["subagent"], g1["response"]) == (SID, "/work/repo", False, "g1")
    assert (by["s1"]["conversation"], by["s1"]["subagent"], by["s1"]["input"]) == (SID, True, 60)
    again = ad.spend(profile, got["cursors"])
    assert again["turns"] == [] and again["cursors"] == got["cursors"]
    assert ad.spend("unknown-profile", {"x": 3}) == {"turns": [], "cursors": {"x": 3}, "reason": "no_profile"}
    assert ad.billing_for(profile) == {"billing": "subscription", "prices": {}}


def test_a_header_with_messages_and_a_set_of_every_message_page_without_a_gap(tmp_path):
    first = [_user("u0", "prompt 0"), _gemini("g0", "answer 0"), _user("u1", "prompt 1"), _gemini("g1", "answer 1")]
    path = _write(
        tmp_path / "c.jsonl",
        [{**_meta(), "messages": first[:2]}, {"$set": {"messages": first}}, _user("u2", "prompt 2")],
    )
    messages, _ = t.replay(path.read_bytes())
    assert list(messages) == ["u0", "g0", "u1", "g1", "u2"]
    last = t.read(path, turns=2)
    # the two prompts the `$set` wrote share its offset, so the page takes the whole of it
    assert [e.text for e in last.entries] == ["prompt 0", "answer 0", "prompt 1", "answer 1", "prompt 2"]
    assert last.before is None


def test_a_malformed_record_is_skipped_not_raised(tmp_path):
    path = _write(
        tmp_path / "c.jsonl",
        [
            _meta(),
            _user("u1", "a"),
            _gemini("g1", "b", toolCalls=["x", {"name": "ls", "args": {}}], thoughts=7),
            {"$patch": {"updates": 3, "removeIds": 4, "id": "g1", "toolCalls": ["y", {"id": None, "result": []}]}},
            {"id": "r", "type": "user", "content": [{"functionResponse": {"response": {"output": "orphan"}}}]},
        ],
    )
    tr = t.read(path)
    tool = next(e for e in tr.entries if e.kind == "tool")
    assert tool.name == "ls" and tool.result is None  # a response that names no call answers none


def test_a_patch_ordering_some_messages_leaves_the_rest_first():
    recs = [_meta(), _user("u1", "a"), _gemini("g1", "b"), _user("u2", "c"), {"$patch": {"orderIds": ["u1"]}}]
    messages, _ = t.replay("".join(json.dumps(r) + "\n" for r in recs).encode())
    assert list(messages) == ["g1", "u2", "u1"]


def test_of_two_chats_for_one_id_the_newer_is_read(tmp_path):
    chats = _chats(tmp_path)
    old = _write(chats / f"session-2026-10-22T07-05-{SID[:8]}.jsonl", [_meta()])
    new = _write(chats / f"session-2026-10-22T07-09-{SID[:8]}.jsonl", [_meta()])
    os.utime(old, (2_000_000_000, 2_000_000_000))
    os.utime(new, (1_000_000_000, 1_000_000_000))
    assert t.find(chats.parent.parent, SID) == old  # by its mtime, not its name
    os.utime(new, (3_000_000_000, 3_000_000_000))
    assert t.find(chats.parent.parent, SID) == new


def test_an_id_with_a_glob_character_finds_nothing_even_where_a_file_would_match(tmp_path):
    chats = _chats(tmp_path)
    _write(chats / "session-2026-10-22T07-05-abc?.jsonl", [_meta("abc?")])
    assert t.find(chats.parent.parent, "abc?") is None


def test_spend_drops_a_cursor_that_is_not_a_whole_number():
    got = GeminiAdapter().spend("unknown-profile", {"x": 3, "neg": -1, "text": "4", "none": None})
    assert got == {"turns": [], "cursors": {"x": 3}, "reason": "no_profile"}


def test_spend_keeps_the_cursor_of_a_chat_it_cannot_read(tmp_path, profile, monkeypatch):
    chats = _chats(tmp_path)
    chat = _write(chats / f"session-2026-10-22T07-05-{SID[:8]}.jsonl", [_meta(), _gemini("g1", "a")])
    other = _write(chats / "session-2026-10-22T07-06-bbbbbbbb.jsonl", [_meta("other"), _gemini("g2", "b")])

    def turns(path, *a, **kw):
        raise OSError("gone")

    monkeypatch.setattr(t, "turns", turns)
    got = GeminiAdapter().spend(profile, {str(chat): 5})
    # the one it had read keeps its place, so its turns are not counted again; the new one is read next time
    assert got == {"turns": [], "cursors": {str(chat): 5}, "reason": "ok"}
    assert str(other) not in got["cursors"]


def test_spend_says_an_unreadable_root_and_keeps_its_cursors(tmp_path, profile, monkeypatch):
    _chats(tmp_path)

    def glob(self, pattern):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "glob", glob)
    got = GeminiAdapter().spend(profile, {"x": 3})
    assert got["turns"] == [] and got["cursors"] == {"x": 3}
    assert got["reason"].startswith("unreadable: ") and got["reason"].endswith(": PermissionError")


def test_conversations_keep_the_newest_file_of_a_session_and_leave_out_a_chat_with_no_instant(
    tmp_path, profile, monkeypatch
):
    """`conversations` (design §4.3, TD-1491): one per session, the newest file where several name it, as
    `transcript_path` finds it; a chat whose records carry no timestamp left out."""
    chats = _chats(tmp_path)
    old = _write(chats / f"session-2026-10-22T07-05-{SID[:8]}.jsonl", [_meta(), _user("u1", "hi")])
    new = _write(
        chats / f"session-2026-10-22T07-09-{SID[:8]}.jsonl",
        [_meta(), _user("u1", "hi"), _user("u2", "again", at="2026-10-22T07:09:00.000Z")],
    )
    os.utime(old, (1, 1))
    monkeypatch.setattr(t, "TAIL", 48)  # the backward scan carries a line cut by a chunk
    _write(chats / "session-2026-10-22T07-10-bbbbbbbb.jsonl", [{"sessionId": "bbbbbbbb-x", "projectHash": "h"}])
    got = GeminiAdapter().conversations(Path("/work/repo"), profile)
    assert [c.to_dict() for c in got] == [
        {
            "id": SID,
            "first_at": "2026-10-22T07:05:00.000Z",
            "last_at": "2026-10-22T07:09:00.000Z",
            "size": new.stat().st_size,
        }
    ]


def test_a_calls_status_word_marks_it_failed(tmp_path):
    """A tool entry's `error` (design §4.3 `read_transcript`, TD-1719) is the call's `status`: `error` and
    `cancelled` mark it failed, `success` does not, and a call with no status is not marked. The captured
    `error` cases are the conformance fixtures; `cancelled` (a declined call) is the tool's own third status."""
    calls = [
        {"id": f"c{i}", "name": "run_shell_command", "args": {"command": "ls"}, **({"status": s} if s else {})}
        for i, s in enumerate(["success", "error", "cancelled", None])
    ]
    path = _write(tmp_path / "c.jsonl", [_meta(), _user("u1", "go"), _gemini("g1", "", toolCalls=calls)])
    tools = [e for e in t.read(path).entries if e.kind == "tool"]
    assert [e.error for e in tools] == [False, True, True, False]
    assert GeminiAdapter.marks_errors is True


# -- `prompts` (TD-3616): the captured conversation is the conformance suite's; these are the reads it does not make

FIXTURE = Path(__file__).parent / "conformance" / "fixtures" / "gemini" / "transcripts" / "prompts.jsonl"


def test_prompts_past_a_cursor_give_the_reply_first_and_nothing_twice(tmp_path):
    lines = FIXTURE.read_bytes().splitlines(keepends=True)
    cut = next(i for i, b in enumerate(lines) if b'"content":"wrapped"' in b)  # the reply is not written yet
    p = tmp_path / "chat.jsonl"
    p.write_bytes(b"".join(lines[:cut]))
    found, leading, cursor = t.prompts(p)
    assert [x.reply for x in found] == ["ready", None] and leading is None
    p.write_bytes(b"".join(lines) + b'{"id":"half')
    later, leading, after = t.prompts(p, cursor)
    assert leading == "wrapped" and len(later) == 7
    assert after == len(b"".join(lines))  # the line still being written is left for the next read


def test_the_tools_own_texts_are_no_prompt(tmp_path):
    def user(rid, text, **more):
        return json.dumps(
            {"id": rid, "timestamp": "2026-12-23T00:00:00Z", "type": "user", "content": [{"text": text}], **more}
        )

    ended = "[Background command completed with exit code 0. Output saved to /tmp/x.log]"
    p = tmp_path / "chat.jsonl"
    p.write_text(
        "\n".join(
            [
                user("a", "<hook_context>the start context</hook_context>"),
                user("b", f"User steering update:\n<user_input>\n{ended}\n</user_input>\nInternal instruction: go on"),
                user("c", ended),
                user("d", "typed", displayContent=[{"text": "typed"}]),
            ]
        )
        + "\n"
    )
    assert [x.text for x in t.prompts(p)[0]] == ["typed"]
    assert [e.text for e in t.read(p).entries if e.kind == "prompt"] == ["typed"]


def test_a_shell_line_is_read_without_the_tools_escapes(tmp_path):
    command = r"grep 'a\.b' x; echo `date`"
    escaped = command.replace("\\", "\\\\").replace("`", "\\`")  # as 0.66.0 writes it into the record
    ran = f"I ran the following shell command:\n```sh\n{escaped}\n```\n\nThis produced the following result:\n```\n```"
    p = tmp_path / "chat.jsonl"
    p.write_text(json.dumps({"id": "a", "type": "user", "content": [{"text": ran}]}) + "\n")
    [found] = t.prompts(p)[0]
    assert (found.text, found.drawn) == (f"!{command}", f"$ {command}")
    assert [e.text for e in t.read(p).entries] == [f"!{command}"]


def test_read_after_a_compress_draws_the_kept_turns_as_typed():
    assert [e.text for e in t.read(FIXTURE).entries if e.kind == "prompt"] == [
        "Then reply with the single word: steered",
        "Reply with the single word: compressed",
    ]


def test_a_kept_copy_is_drawn_as_the_line_its_record_held(tmp_path):
    def user(rid, at, content, **more):
        return {"id": rid, "timestamp": at, "type": "user", "content": [{"text": x} for x in content], **more}

    sent = ["Summarise @notes.txt", "\n--- Content from referenced files ---", "alpha file"]
    p = tmp_path / "chat.jsonl"
    records = [
        user("a", "1", sent, displayContent=[{"text": "Summarise @notes.txt"}]),
        user("s", "2", ["<state_snapshot>\nthe summary\n</state_snapshot>"]),
        {"id": "ack", "timestamp": "2", "type": "gemini", "content": "Got it. Thanks for the additional context!"},
        user("copy", "2", sent),
        user("other", "2", ["a copy of no record", "alpha file"]),
        {"$patch": {"removeIds": ["a"]}},
    ]
    p.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [e.text for e in t.read(p).entries if e.kind == "prompt"] == ["Summarise @notes.txt"]


@pytest.mark.parametrize(
    "lead", ["<scratchpad>\nwhat was done\n</scratchpad>\n\n", "```xml\n", "Here is the snapshot:\n"]
)
def test_a_summary_is_left_out_whatever_the_model_wrote_before_its_tag(tmp_path, lead):
    """The record is the model's raw answer: nothing promises it opens with the tag."""
    tag = b'"text":"<state_snapshot>'
    data = FIXTURE.read_bytes()
    assert data.count(tag) == 1
    p = tmp_path / "chat.jsonl"
    p.write_bytes(data.replace(tag, b'"text":"' + json.dumps(lead)[1:-1].encode() + b"<state_snapshot>"))
    assert t.prompts(p)[0] == t.prompts(FIXTURE)[0]
    assert t.read(p).entries[0].text == t.read(FIXTURE).entries[0].text
    assert [e.text for e in t.read(p).entries if e.kind == "prompt"] == [
        e.text for e in t.read(FIXTURE).entries if e.kind == "prompt"
    ]


def test_a_read_that_ends_anywhere_in_a_compress_lists_no_line_twice(tmp_path):
    """The tool appends the summary, its answer and the kept turns one by one: a cursor may land between any two."""
    lines = FIXTURE.read_bytes().splitlines(keepends=True)
    summary = next(i for i, b in enumerate(lines) if b"<state_snapshot>" in b)
    whole = [x.text for x in t.prompts(FIXTURE)[0]]
    p = tmp_path / "chat.jsonl"
    for cut in range(summary, summary + 6):
        p.write_bytes(b"".join(lines[:cut]))
        first, _leading, cursor = t.prompts(p)
        p.write_bytes(b"".join(lines))
        later = t.prompts(p, cursor)[0]
        assert [x.text for x in first + later] == whole, cut


def test_a_typed_line_that_mentions_the_snapshot_tag_is_listed(tmp_path):
    line = "What writes <state_snapshot> here?"
    p = _write(tmp_path / "c.jsonl", [_meta(), _user("u1", line)])
    assert t.prompts(p)[0] == []  # it may yet be a summary: the cursor waits for what answers it
    assert t.prompts(p)[2] < p.stat().st_size
    _write(p, [_meta(), _user("u1", line), _gemini("g1", "The tool does.")])
    assert [(x.text, x.reply) for x in t.prompts(p)[0]] == [(line, "The tool does.")]
    assert [e.text for e in t.read(p).entries if e.kind == "prompt"] == [line]


def _later(lines: list[bytes], which: list[int]) -> bytes:
    """The capture with these lines' records stamped 1 ms on: each record takes its own time."""
    out = list(lines)
    for i in which:
        rec = json.loads(out[i])
        assert rec["timestamp"].endswith(".492Z")
        rec["timestamp"] = rec["timestamp"].replace(".492Z", ".493Z")
        out[i] = (json.dumps(rec, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    return b"".join(out)


@pytest.mark.parametrize("which", [(1, 2, 3), (2, 3), (3,), (2,)], ids=["answer-on", "copies", "one-copy", "one"])
def test_a_compress_is_known_by_its_place_whatever_its_records_times(tmp_path, which):
    """From the summary: 1 its answer, 2 and 3 the kept turns."""
    lines = FIXTURE.read_bytes().splitlines(keepends=True)
    summary = next(i for i, b in enumerate(lines) if b"<state_snapshot>" in b)
    p = tmp_path / "chat.jsonl"
    p.write_bytes(_later(lines, [summary + n for n in which]))
    assert t.prompts(p)[0] == t.prompts(FIXTURE)[0]
    assert [(e.kind, e.text) for e in t.read(p).entries] == [(e.kind, e.text) for e in t.read(FIXTURE).entries]


def test_a_kept_file_turn_stamped_later_is_drawn_as_typed_and_an_unended_block_is_not(tmp_path):
    def user(rid, at, content, **more):
        return {"id": rid, "timestamp": at, "type": "user", "content": [{"text": x} for x in content], **more}

    sent = ["Summarise @notes.txt", "\n--- Content from referenced files ---", "alpha file"]
    records = [
        user("a", "1", sent, displayContent=[{"text": "Summarise @notes.txt"}]),
        {"$set": {"lastUpdated": "1"}},
        user("s", "2", ["<state_snapshot>\nthe summary\n</state_snapshot>"]),
        {"id": "ack", "timestamp": "3", "type": "gemini", "content": "Got it. Thanks for the additional context!"},
        user("copy", "4", sent),
    ]
    p = _write(tmp_path / "c.jsonl", records)
    found, _leading, cursor = t.prompts(p)
    assert [x.text for x in found] == ["Summarise @notes.txt"]
    assert cursor == p.read_bytes().index(b'{"id": "s"')
    assert [e.text for e in t.read(p).entries] == ["Summarise @notes.txt"]
    _write(p, [*records, {"$patch": {"removeIds": ["a"]}}])
    assert t.prompts(p, cursor)[0] == []
    assert [e.text for e in t.read(p).entries if e.kind == "prompt"] == ["Summarise @notes.txt"]
    # the tool died before the `$patch`: the next record it writes is no part of the block
    _write(p, [*records, user("n", "5", ["next", "<hook_context>x"], displayContent=[{"text": "next"}])])
    assert [x.text for x in t.prompts(p)[0]] == ["Summarise @notes.txt", "next"]


@pytest.mark.parametrize(
    "sent", ["System: Potential loop detected. Details: Repetitive patterns. Please take", "Please continue."]
)
def test_what_the_tool_sends_of_its_own_is_no_prompt(tmp_path, sent):
    """It is a new record carrying the line last typed as its `displayContent`."""

    def user(rid, content):
        parts = [{"text": content}, {"text": "<hook_context>x</hook_context>"}]
        return {"id": rid, "timestamp": rid, "type": "user", "content": parts, "displayContent": [{"text": "do it"}]}

    p = _write(tmp_path / "c.jsonl", [_meta(), user("1", "do it"), _gemini("g1", "ok"), user("2", sent)])
    assert [x.text for x in t.prompts(p)[0]] == ["do it"]
    assert [e.text for e in t.read(p).entries if e.kind == "prompt"] == ["do it"]


def test_a_typed_please_continue_is_listed(tmp_path):
    rec = _user("u1", "Please continue.")
    rec["content"].append({"text": "<hook_context>x</hook_context>"})
    rec["displayContent"] = [{"text": "Please continue."}]
    p = _write(tmp_path / "c.jsonl", [_meta(), rec])
    assert [x.text for x in t.prompts(p)[0]] == ["Please continue."]


# -- weights (TD-3616) ----------------------------------------------------------------------------------

# the model ids each of the adapter's families stands for: those Gemini CLI 0.66.0 names and Google still serves
# or routes (ai.google.dev's pricing and deprecations pages, read 2026-12-23)
FAMILY_MODELS = {
    "pro": ("gemini-3.1-pro-preview", "gemini-3.1-pro-preview-customtools", "gemini-2.5-pro"),
    "flash": (
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash",
    ),
    "flash-lite": ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"),
}


def test_every_model_the_adapters_families_name_has_a_weight():
    assert set(FAMILY_MODELS) == set(FAMILIES)
    for family, models in FAMILY_MODELS.items():
        for model in models:
            assert model_family(model) == family
            assert weight_for(model, WEIGHTS), f"{model} is unweighed"
    # a longer row wins over the shorter one that also opens its id
    assert weight_for("gemini-3.5-flash-lite", WEIGHTS)["output"] < weight_for("gemini-3.5-flash", WEIGHTS)["output"]
