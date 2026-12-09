"""The Transcript page (design §4.5 screen 9, §4.5a *Focus header* **Transcript** and *Transcript*;
TD-166): the `transcript` RPC's neutral entries drawn as the pane draws them, folded; *earlier
turns*; the editor button on the file; the Focus header's button. Rendered from TD-165's fixture."""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient
from test_transcript import write_fixture

from shiftlead.adapters.claude_code import transcript as tr

REC = {
    "id": "ao-x-designer",
    "name": "designer-ao-1",
    "kind": "agent",
    "adapter": "claude-code",
    "adapter_id": "s1",
    "dir": "/r/wt",
    "repo": "/r",
    "team": "ao-grind",
    "role": "designer",
    "state": "exited",
    "since": "2026-09-25T16:12:00Z",
    "confidence": "hook",
    "pane": True,
    "tail": [],
    "created": "2026-09-25T13:48:00Z",
}


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    t = tr.read(write_fixture(tmp_path), subagents=tmp_path / "s1" / "subagents").to_dict()
    calls: list[tuple[str, dict]] = []
    replies: dict = {"get": REC, "transcript": t}

    class Fake:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            calls.append((method, params))
            got = replies.get(method, {})
            if isinstance(got, Exception):
                raise got
            return got

    monkeypatch.setattr(ui, "LocalClient", Fake)
    monkeypatch.setattr(ui, "host_name", lambda: "kmaster")
    monkeypatch.setattr("shiftlead.ui.cards.host_name", lambda: "kmaster")
    with TestClient(ui.create_app()) as c:
        yield c, calls, replies, t


@pytest.mark.unit
def test_the_page_draws_the_turns_folded_as_the_pane_does(page):
    c, calls, _, t = page
    html = c.get("/transcript/ao-x-designer").text
    assert ("transcript", {"id": "ao-x-designer", "before": None, "turns": 20}) in calls
    assert all(m != "seen" for m, _ in calls)  # a read never marks the session seen
    # the head: whose it is, and what it is
    assert "designer-ao-1" in html and "ao-grind" in html and "/r/wt" in html
    assert f"{t['path']}" in html and "on kmaster" in html
    assert 'the last <span id="tshown">2</span> turns' in html
    # the turns: the prompt with `>`, the text in full, each tool one line, results and thoughts folded
    assert re.search(
        r'<div class="tprompt"><span class="tmark mono">&gt;</span><div class="ttext">fix the tests</div>', html
    )
    assert '<div class="tsaid ttext">Looking.</div>' in html
    assert "<summary>thought · 3 lines</summary>" in html
    assert '⏺</span> Bash(<span class="targ">pdm run test</span>)' in html
    assert '<summary>result · 2 lines</summary><pre class="tbody mono">3 failed\nmore</pre>' in html
    # the subagent's turns are folded under the Agent call that started them, with their count
    agent = html[html.index("Agent(") :]
    assert "3 subagent turns" in agent.split('class="tprompt"')[0]
    assert '<div class="tcompact"><span class="meta">— compacted' in html
    # at the file's start there is nothing earlier to ask for
    assert 'data-act="transcript-earlier"' not in html
    assert "AO.transcript();" in html


@pytest.mark.unit
def test_a_session_s_words_are_text_never_a_control(page):
    """TD-071: a prompt or a result that holds markup is drawn escaped, as the words it is."""
    c, _, replies, t = page
    replies["transcript"] = {
        **t,
        "entries": [
            {"kind": "prompt", "text": '<button data-act="kill">x</button>'},
            {"kind": "tool", "name": "Bash", "call": "<a href=x>", "result": "<script>alert(1)</script>"},
        ],
    }
    html = c.get("/transcript/ao-x-designer").text
    turns = html[html.index('id="tlog"') :]
    assert "<button data-act" not in turns and "&lt;button data-act=&#34;kill&#34;&gt;" in turns
    assert "<script>alert" not in turns and "<a href=x>" not in turns


@pytest.mark.unit
def test_earlier_turns_asks_with_the_offset_and_returns_the_fragment(page):
    c, calls, replies, t = page
    replies["transcript"] = {**t, "before": 4096}
    html = c.get("/transcript/ao-x-designer").text
    assert 'data-act="transcript-earlier" data-before="4096"' in html
    replies["transcript"] = {**t, "before": None}
    part = c.get("/transcript/ao-x-designer?part=1&before=4096").text
    assert ("transcript", {"id": "ao-x-designer", "before": 4096, "turns": 20}) in calls
    assert part.lstrip().startswith('<div class="tturns" data-turns="2">') and "<html" not in part
    assert 'data-act="transcript-earlier"' not in part  # the file's start: no further button


@pytest.mark.unit
def test_the_editor_button_opens_the_file_and_none_draws_none(page, monkeypatch):
    c, _, _, t = page
    html = c.get("/transcript/ao-x-designer").text
    # a file link (§4.6, TD-689): the file form with `:1`, one launch
    m = re.search(r'<a class="editor btn sm link" data-file-link href="(vscode://[^"]*)"[^>]*>', html)
    assert m and m.group(1).endswith(t["path"] + ":1") and "data-folder" not in m.group(0)
    from shiftlead.ui import uiconf

    monkeypatch.setattr(uiconf, "open_in", lambda: uiconf.OpenIn(kind="none"))
    assert 'class="editor btn sm link"' not in c.get("/transcript/ao-x-designer").text


@pytest.mark.unit
def test_another_host_s_record_draws_no_editor_button(page):
    c, _, replies, _ = page
    replies["get"] = {**REC, "host": "laptop"}
    assert 'class="editor btn sm link"' not in c.get("/transcript/ao-x-designer").text


@pytest.mark.unit
def test_a_refused_read_is_said_on_the_page(page):
    from sessionorc.client import AgentError

    c, _, replies, _ = page
    replies["transcript"] = AgentError("ao-x-designer carries no tool session id: its hook never reported one")
    html = c.get("/transcript/ao-x-designer").text
    assert 'id="terror"' in html and "its hook never reported one" in html and 'id="tlog"' not in html


@pytest.mark.unit
def test_the_focus_header_offers_transcript_only_with_a_tool_session_id(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import templates, view

    def focus(**rec):
        v = view({**REC, "state": "idle", **rec})
        return templates.get_template("focus.html").render(s={**v, "grants_all": []}, host="h", active="Sessions")

    html = focus()
    button = re.search(
        r'<a class="btn sm link" id="ftranscript" href="/transcript/ao-x-designer" target="_blank"', html
    )
    assert button, "a record with a tool session id draws Transcript, opening a new tab"
    assert re.search(r'<a class="btn sm link hidden" id="ftranscript"', focus(adapter="shell", adapter_id=None))


@pytest.mark.unit
def test_the_page_script_keeps_the_button_and_the_banner_s_words_in_step():
    """The header's button follows `adapter_id` on the delta (TD-166 fix 3); the ending banner no longer says
    *read its transcript*, which is the acts line's **Transcript** (TD-964, TD-1405)."""
    js = (pathlib.Path(__file__).resolve().parent.parent / "src/shiftlead/ui/static/app.js").read_text()
    assert 'tr.classList.toggle("hidden", !v.adapter_id)' in js
    assert "read its transcript" not in js
    assert "AO.transcript = function" in js and "?part=1&before=" in js


@pytest.mark.unit
def test_the_focus_header_offers_the_transcript_file_in_the_editor(tmp_path, monkeypatch):
    """§4.5a Focus header **‹› VS Code** (TD-578, built by TD-597): right after **Transcript**, the
    Transcript page's own link on the record's `transcript` — the file's path with `:1`, one launch (TD-689).
    Hidden until the hook reports the file; not drawn under `open_in: none` or for another host's record."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr("shiftlead.ui.cards.host_name", lambda: "kmaster")
    from shiftlead.ui import uiconf
    from shiftlead.ui.app import templates, view

    path = "/home/k/.claude/projects/-r-wt/s1.jsonl"

    def focus(**rec):
        v = view({**REC, "host": "kmaster", "state": "idle", **rec})
        return templates.get_template("focus.html").render(s={**v, "grants_all": []}, host="h", active="Sessions")

    def link(html):
        m = re.search(r'<a class="editor btn sm link[^"]*" id="ftranscript_editor"[^>]*>', html)
        return m.group(0) if m else None

    html = focus(transcript=path)
    a = link(html)
    assert a and 'class="editor btn sm link"' in a and "data-file-link" in a, (
        "a record with a transcript draws the link, shown"
    )
    href = re.search(r'href="([^"]*)"', a).group(1)
    assert href.startswith("vscode://") and href.endswith(path + ":1"), href  # the file form, never the folder's
    assert html.index('id="ftranscript"') < html.index('id="ftranscript_editor"')  # right after Transcript
    assert "data-folder" not in a and 'title="the transcript file in ' in a  # one launch
    # no file reported yet (a shell, or before the first hook): drawn, hidden
    assert 'class="editor btn sm link hidden"' in link(focus(transcript=None))
    assert 'class="editor btn sm link hidden"' in link(focus(adapter="shell", adapter_id=None))
    # another host's record: the file is not at that path here
    assert link(focus(transcript=path, host="laptop")) is None
    monkeypatch.setattr(uiconf, "open_in", lambda: uiconf.OpenIn(kind="none"))
    assert link(focus(transcript=path)) is None


@pytest.mark.unit
def test_the_page_script_lands_the_transcript_link_with_the_delta():
    """The link is unhidden and its href set when a delta brings the view's `transcript_editor`."""
    js = (pathlib.Path(__file__).resolve().parent.parent / "src/shiftlead/ui/static/app.js").read_text()
    assert 'te.classList.toggle("hidden", !v.transcript_editor);' in js
    assert "te.href = v.transcript_editor.url; te.dataset.label = v.transcript_editor.label;" in js
    assert "te.dataset.folder" not in js  # the transcript is one launch (TD-689)


ENDED = {"from": "2026-12-01T10:00:00Z", "to": "2026-12-01T12:00:00Z", "adapter": "claude-code",
         "conversation": "c1", "dir": "/r/old-wt", "profile": "work"}  # fmt: skip


@pytest.mark.unit
def test_a_forgotten_id_s_page_reads_its_newest_ended_run(page):
    """§4.5 screen 9, TD-2680: `get` answers *no session*, so the page asks `transcript` by the id; the head is the
    reply's alone, its turns' paths plain text, and its earlier turns carry the run's `from`."""
    from sessionorc.client import AgentError

    c, calls, replies, t = page
    replies["get"] = AgentError("no session ao-x-designer")
    replies["transcript"] = {**t, "ended_run": ENDED, "runs": [ENDED]}
    html = c.get("/transcript/ao-x-designer").text
    assert ("transcript", {"id": "ao-x-designer", "before": None, "turns": 20}) in calls
    assert '<span class="mono title">ao-x-designer</span>' in html and "ended run of" in html
    assert "/r/old-wt" in html and "work" in html and "c1" in html and "on kmaster" in html
    assert 'data-run="2026-12-01T10:00:00Z"' in html and "data-paths" not in html
    assert 'class="editor btn sm link"' in html  # VS Code points at the file as before
    assert "← Focus" not in html  # no record: no Focus to go back to


@pytest.mark.unit
def test_a_page_with_run_asks_by_run_whatever_get_says_and_its_fragment_too(page):
    c, calls, replies, t = page
    replies["transcript"] = {**t, "ended_run": ENDED, "runs": [ENDED]}
    html = c.get("/transcript/ao-x-designer?run=2026-12-01T10:00:00Z").text
    assert ("transcript", {"id": "ao-x-designer", "before": None, "turns": 20, "run": "2026-12-01T10:00:00Z"}) in calls
    assert "ended run of" in html and "designer-ao-1" not in html
    c.get("/transcript/ao-x-designer?part=1&before=4096&run=2026-12-01T10:00:00Z")
    assert ("transcript", {"id": "ao-x-designer", "before": 4096, "turns": 20, "run": "2026-12-01T10:00:00Z"}) in calls


@pytest.mark.unit
def test_an_id_with_no_record_and_no_run_is_refused_as_before(page):
    from sessionorc.client import AgentError

    c, _, replies, _ = page
    replies["get"] = AgentError("no session ao-nobody")
    replies["transcript"] = AgentError("no session ao-nobody")
    r = c.get("/transcript/ao-nobody")
    assert r.status_code == 400 and "no session ao-nobody" in r.text


@pytest.mark.unit
def test_the_page_script_carries_the_run_beside_before():
    js = (pathlib.Path(__file__).resolve().parent.parent / "src/shiftlead/ui/static/app.js").read_text()
    assert "box.dataset.run ? `&run=${encodeURIComponent(box.dataset.run)}`" in js
