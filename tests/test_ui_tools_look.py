"""The Tools page drawn as design §4.5 screen 16 *Tools* says (TD-2900): a section per tool, + Add login at its
heading with its form an inset panel under it, a card per account, each login a four-column row, the ⋯ menu's
rule before Forget, the dashed *Not signed in* card, and *Not ready to run here* one list, a reason its rows share
said once."""

from __future__ import annotations

import re
from pathlib import Path

from fixture_tools_tree import read

from shiftlead.ui import app as app_mod

CSS = (Path(__file__).resolve().parent.parent / "src/shiftlead/ui/static/app.css").read_text()


def page(monkeypatch, got) -> str:
    from fastapi.testclient import TestClient

    async def call(method, **params):
        return got if method == "tools" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.get("/tools")
    assert r.status_code == 200
    return r.text


def test_a_tools_heading_carries_add_login_and_its_form_opens_under_it(monkeypatch):
    text = page(monkeypatch, read())
    claude = text[text.index('<section class="toolsec" data-adapter="claude-code"') :]
    head = claude[: claude.index("</div>")]
    assert 'class="h2 toolname">Claude Code<' in head and "+ Add login" in head
    form = claude[claude.index('class="tooladdform') : claude.index("</form>")]
    assert claude.index("tooladdform") < claude.index('class="toolbox"')  # under the heading, above the accounts
    assert "Add a Claude Code login" in form and ">Add login</button>" in form and 'class="btn sm ghost"' in form


def test_each_login_is_a_four_column_row_and_its_settings_a_titled_panel(monkeypatch):
    text = page(monkeypatch, read())
    rows = re.findall(r'<div class="toollogin" id="[^"]+" data-login="([\w:-]+)"(.*?)</form></div>', text, re.S)
    assert len(rows) == 5
    for _, row in rows:
        cells = re.findall(r'<div class="(tlname|tlwhere|tlstate|tlacts)"', row)
        assert cells == ["tlname", "tlwhere", "tlstate", "tlacts"]
        assert 'class="toolpaneltitle">Settings for' in row
        menu = row[row.index('class="menu"') :]
        assert menu.index('class="menurule"') < menu.index('class="danger"') < menu.index("Forget this login")
    gemini = dict(rows)["gemini:gemini-paul"]
    where = gemini[gemini.index('class="tlwhere"') : gemini.index('class="tlstate"')]
    # the pin beside the folder; the mismatch mark and the warnings on lines under it
    # a folder too long for its column breaks after a `/` (§4.5 *Widths*, TD-3169): a browser offers no break there
    folder, pin = '<span class="mono note toolfolder">~/<wbr>.gemini-paul</span>', "<i>pinned: flash-lite</i>"
    assert f'{folder} <span class="note toolpin">{pin}' in where
    assert "⚠" in where and where.count('class="note toolwarn tlline"') == 3


def test_the_unsigned_and_unnamed_cards_are_dashed_with_a_one_line_head(monkeypatch):
    text = page(monkeypatch, read())
    for head in ("Not signed in", "Signed in, account not named"):
        assert re.search(
            r'<div class="toolbox toolunsigned">\s*<div class="toolacct"><span class="toolacctname">' + head, text
        )
    assert re.search(r"\.toolbox\.toolunsigned \{[^}]*border-style: dashed", CSS)


def test_not_ready_says_a_shared_reason_once_and_otherwise_each_rows_own(monkeypatch):
    got = read()
    got["not_ready"] = [
        {"adapter": "codex", "label": "Codex", "installed": False, "supported": False, "found": []},
        {"adapter": "opencode", "label": "opencode", "installed": False, "supported": False, "found": []},
    ]
    text = page(monkeypatch, got)
    nr = text[text.index('class="toolsec toolsnotready"') :]
    assert nr.count("No adapter yet. Its install appears here once there is one.") == 1
    assert 'class="note toolnrwhy"' in nr and nr.count('<div class="toolnr"') == 2
    got["not_ready"].insert(0, {"adapter": "x", "label": "X", "installed": False, "supported": True,
                                "install_command": ["true"], "found": []})  # fmt: skip
    nr = page(monkeypatch, got)
    nr = nr[nr.index('class="toolsec toolsnotready"') :]
    assert "toolnrwhy" not in nr and nr.count("No adapter yet.") == 2 and "Not installed on this host." in nr
    assert ">Install</button>" in nr


def test_the_rows_share_one_set_of_columns_and_stack_on_a_phone():
    assert re.search(r"\.toolspage \{ --tl-cols: 190px minmax\(0, 1fr\) 150px 170px; \}", CSS)
    assert re.search(
        r"\.toolspage \.toollogin, \.toolspage \.toolnr \{ display: grid; grid-template-columns: var\(--tl-cols\)", CSS
    )
    phone = CSS[CSS.index("/* the Tools page (design") :]
    phone = phone[phone.index("@media (max-width: 720px)") :]
    assert 'grid-template-areas: "name state" "where where" "acts acts"' in phone
    # the amber dot on what needs the person; signed in muted
    assert "state-name_account::before { color: var(--needs); }" in CSS
    assert ".toolstate.state-signed_in { color: var(--muted); }" in CSS
