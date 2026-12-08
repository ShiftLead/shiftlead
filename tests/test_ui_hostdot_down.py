"""The top bar's host dot turns with the down banner (design §4.2 *`unreachable` is a host's*; §4.5 *The host
agent's down banner*; §4.5a *Sessions top bar: the bar's three groups*; TD-2979): a server-drawn page rendered
while the host agent is down draws `#hostdot.down` beside its banner, and the Inbox's poll turns the dot as it
turns the banner."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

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
