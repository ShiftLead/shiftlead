"""design §4.5 *Widths*, *Targets* (TD-3400): on a touch window the press area of a Teams card's *its team page* link
meets neither the card's **Open file** button over it nor its **flow** pick under it. Where the button lies depends on
how the team's name wraps the card's head, so it is read with names of several lengths, and up and down alone."""

from __future__ import annotations

import json
import subprocess

import pytest
import yaml
from test_ui_entry import client, fake, world
from test_ui_widths_browser import _page

from shiftlead.ui import settings_page

NAMES = ["ao", "led-grind", "ledgerline-grind", "ledgerline-night-grinders-two"]

READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
JS = '''() => [...document.querySelectorAll("#sec-teams form")].map((f) => {
  const at = (s) => { const b = f.querySelector(s).getBoundingClientRect(); return {top: b.top, bottom: b.bottom}; };
  return {team: f.dataset.team, file: at("a.btn"), link: at('a[href^="/teams/"]'), flow: at('select[name="flow"]')};
})'''
out = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in json.loads(sys.argv[2]):
        c = b.new_context(viewport={"width": w, "height": 844}, has_touch=True, is_mobile=True)
        pg = c.new_page()
        pg.set_content(open(sys.argv[1], encoding="utf-8").read())
        out.append([w, pg.evaluate(JS)])
        c.close()
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_teams_page_link_meets_neither_open_file_nor_the_flow_pick(tmp_path, monkeypatch, browser_python):
    world(tmp_path)
    org = tmp_path / "home" / "org.yml"
    doc = yaml.safe_load(org.read_text())
    doc["teams"] = {
        n: {"repo": "samscrape", "members": [{"role": "grinder", "name": f"g{i}"}]} for i, n in enumerate(NAMES)
    }
    org.write_text(yaml.safe_dump(doc))
    cards = settings_page.team_cards
    flow = {"name": "td", "current": True, "strip": "build → merge"}
    monkeypatch.setattr(
        settings_page, "team_cards", lambda *a, **kw: cards(*a, **{**kw, "flows": {n: [flow] for n in NAMES}})
    )

    class Fake(fake([])):
        async def call(self, method, **kw):
            return {} if method == "settings" else await super().call(method, **kw)

    page = _page(client(monkeypatch, tmp_path, Fake).get("/settings").text, tmp_path / "settings.html")
    p = subprocess.run(
        [browser_python, "-c", READ, page, json.dumps([360, 390, 820])], capture_output=True, text=True, timeout=120
    )
    assert p.returncode == 0, p.stderr
    for width, got in json.loads(p.stdout):
        assert [c["team"] for c in got] == NAMES
        for c in got:
            assert c["link"]["bottom"] - c["link"]["top"] >= 40, f"a press's height at {width}: {c}"
            assert c["file"]["bottom"] <= c["link"]["top"], f"over Open file at {width}: {c}"
            assert c["link"]["bottom"] <= c["flow"]["top"], f"over the flow pick at {width}: {c}"
