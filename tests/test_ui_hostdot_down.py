"""The top bar's host dot turns with the down banner (design §4.2 *`unreachable` is a host's*; §4.5 *The host
agent's down banner*; §4.5a *Sessions top bar: the bar's three groups*; TD-2979): a server-drawn page rendered
while the host agent is down draws `#hostdot.down` beside its banner, and the Inbox's poll turns the dot as it
turns the banner."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_ui_down_grace import APP, PROBE


def _dot(page: str) -> str:
    m = re.search(r'<span id="hostdot"[^>]*>', page)
    assert m, "the top bar draws the host dot"
    return m.group(0)


def test_a_server_drawn_page_draws_the_dot_down_with_its_banner(tmp_path, monkeypatch):
    """Settings, the Inbox and a server-drawn page of each kind, with no host agent: the banner shows and the
    dot carries `down`."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "nohome"))
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        for path in ("/settings", "/inbox", "/tools", "/flows", "/briefs"):
            page = c.get(path).text
            assert '<div class="warn" id="agentdown">' in page, path  # the banner, drawn
            assert _dot(page) == '<span id="hostdot" class="down">', path


BANNER = re.compile(
    r'<div class="warn[^"]*"[^>]*(?:id="(?:agentdown|nodebanner|restartnote)"|data-host=)[^>]*>(.*?)</div>'
)


def test_each_down_banners_sentence_is_one_child_of_its_box():
    """TD-3334: a `.warn` lays its children side by side, so each page's host-agent-down banner, and the Org page's
    host banners, hold their sentence in one element, leaving only the spacer and the button beside it; else the
    host's name stands alone and the rest wraps in a column of its own."""
    tpl = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "templates"
    banners = 0
    for f in sorted(tpl.glob("*.html")):
        for m in BANNER.finditer(f.read_text()):
            body = m.group(1)
            assert body.startswith("<span>⚠ <b>"), (f.name, body)
            rest = body.split("</b>", 1)[1]
            assert re.fullmatch(
                r'.*?</span>( <span class="grow"></span><(a|button) [^>]*>Retry</(a|button)>)?', rest, re.S
            ), (f.name, body)
            banners += 1
    assert banners == 11, banners  # eight pages' #agentdown, and the Org page's host rows, node banner and restart note
    js = (tpl.parent / "static" / "app.js").read_text()
    assert '`<div class="warn" data-host="${e(r.host)}"><span>⚠ <b>${e(r.host)}</b>${e(r.rest)}</span></div>`' in js


SPEND_NOTES = {
    "/spend": "The host agent is not answering, so the seat ledger cannot be read.",
    "/spend?view=shape": "The host agent is not answering, so the team's shape cannot be read.",
}


def test_the_spend_page_draws_its_own_note_and_no_banner(tmp_path, monkeypatch):
    """design §4.5 screen 13 *The host agent down* (TD-3016): Spend and Shape, with no host agent, draw their own
    note in the body, no down banner, and the dot down beside it; a pick's re-read (`part=1`) draws the note."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "nohome"))
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        for path, note in SPEND_NOTES.items():
            page = c.get(path).text
            assert note in page, path
            assert 'id="agentdown"' not in page, path
            assert _dot(page) == '<span id="hostdot" class="down">', path
            sep = "&" if "?" in path else "?"
            part = c.get(f"{path}{sep}part=1").text
            assert note in part and 'id="hostdot"' not in part, path


def test_the_design_quotes_the_spend_pages_notes():
    """§4.5 screen 13, §4.2 and §4.5a say what the Spend page draws while the host agent is down (TD-3016)."""
    from pathlib import Path

    design = Path(__file__).resolve().parents[1] / "docs" / "design"
    ui = " ".join((design / "4.5-ui.md").read_text().split())  # the prose wraps
    for note in SPEND_NOTES.values():
        assert f"*{note}*" in ui
    assert "other server-drawn pages but Spend" in ui
    feed = " ".join((design / "4.2-state-feed.md").read_text().split())
    assert "The Spend page, both its views, is drawn by the server too but draws no down banner" in feed
    assert "the Spend page's own note in its body" in (design / "4.5a-controls.md").read_text()


def test_a_server_drawn_page_with_the_agent_up_draws_the_dot_plain(subprocess_agent):
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        page = c.get("/settings").text
        assert 'class="warn hidden" id="agentdown"' in page
        assert _dot(page) == '<span id="hostdot">'


DOT_PROBE = (
    PROBE.split("const AO = window.AO;")[0]
    + """
const AO = window.AO;
const why = { textContent: "" };
const base = document.querySelector;
document.querySelector = (s) => (s === "#agentdownwhy" ? why : base(s));
const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };
let isDown = true;
AO.refreshInboxCount = async () => (isDown ? { agent_down: true, why: "refused" } : { agent_down: false });
const seen = () => ({ banner: !banner.classList.contains("hidden"), dot: dot.classList.contains("down") });
const out = {};
async function run() {
  await AO.inboxPoll(); out.first_failure = seen();
  advance(3100); await settle(); out.after_grace = seen();
  isDown = false; await AO.inboxPoll(); out.recovered = seen();
  isDown = true; dot.classList.add("down"); banner.classList.remove("hidden");  // as the server rendered it
  isDown = false; await AO.inboxPoll(); out.rendered_cleared = seen();
  console.log(JSON.stringify(out));
}
run().catch((e) => { console.error(e); process.exit(1); });
"""
)


@pytest.mark.unit
def test_the_inbox_poll_turns_the_dot_with_the_banner(tmp_path):
    """`refreshInbox` under node with a fake clock: the dot stays as it is within the grace, turns with the
    banner after it, and clears with it, a dot the server rendered down included."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "dot_probe.js"
    probe.write_text(DOT_PROBE)
    run = subprocess.run([node, str(probe), str(APP)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {
        "first_failure": {"banner": False, "dot": False},
        "after_grace": {"banner": True, "dot": True},
        "recovered": {"banner": False, "dot": False},
        "rendered_cleared": {"banner": False, "dot": False},
    }
