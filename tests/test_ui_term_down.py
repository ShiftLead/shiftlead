"""The Focus page's side of a terminal over a node's link (design §4.6 *When the link drops* and *Whether it is used is
kept*, §4.5a **terminal mark** and **disconnect card**; TD-4447): what a 4503 says, whose name the card takes, and when
the page says `seen`."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from test_ui_term_mark import APP, PROBE

SCRIPT = (
    PROBE.split("console.log(JSON.stringify({")[0]
    + """
const down = "host1 is not linked: no frame for 45 s";
const box = "the home has not found box1's container yet";
const agent = "the host agent is not answering";
const seen = AO.termSeen();
const steps = {};
steps.before_draw = seen.act(1000, true);
steps.first_byte = seen.drew(2000, true);
steps.second_byte = seen.drew(2100, true);
steps.soon_again = seen.act(3000, true);
steps.after_ten_minutes = seen.act(2000 + 600000, true);
steps.hidden = seen.act(2000 + 1200001, false);
seen.attached();
steps.redial_of_itself = seen.drew(2000 + 1900000, true);  // the kept act is ten minutes old by now
const held = AO.termSeen();
held.act(0, true);
steps.kept_too_long = held.drew(600001, true);
console.log(JSON.stringify({
  close: AO.termClose(4503, true, 500, down),
  plain: AO.termClose(1000, true, 500, ""),
  lines: [AO.termDown(down), AO.termDown(box), AO.termDown(agent)],
  others: ["host1 did not answer in ten seconds", "the terminal's helper ended without saying how",
    "the attach was ended by a signal"].map((r) => AO.termDown(r)),
  heads: [AO.dropHead(down), AO.dropHead(box), AO.dropHead(null)],
  mark: AO.termMark({ ...base, retryAt: 0, open: false, down }, 40000),
  steps,
}));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_4503_names_what_is_waited_for_and_the_page_says_seen_for_a_persons_act_alone(tmp_path):
    script = tmp_path / "probe.js"
    script.write_text(SCRIPT)
    out = subprocess.run(["node", str(script), str(APP)], capture_output=True, text=True, check=True, timeout=30)
    got = json.loads(out.stdout)
    down = "host1 is not linked: no frame for 45 s"
    assert got["close"] == {
        "retry": True,
        "final": False,
        "delay": 1000,
        "why": f"{down} — the terminal opens again when it is",
        "down": down,
    }
    assert "down" not in got["plain"]
    assert got["lines"][1].endswith("— the terminal opens when it has")
    assert got["lines"][2] == "the host agent is not answering — the terminal opens again when it does"
    assert got["others"] == [
        "host1 did not answer in ten seconds — the page tries again",
        "the terminal's helper ended without saying how — the page tries again",
        "the attach was ended by a signal — the page tries again",
    ]
    assert got["heads"] == [
        "host1 is not linked — reconnecting",
        "Is Tailscale on? Disconnected — reconnecting",
        "Is Tailscale on? Disconnected — reconnecting",
    ]
    assert got["mark"]["title"] == got["lines"][0]
    assert got["steps"] == {
        "before_draw": False,
        "first_byte": True,
        "second_byte": False,
        "soon_again": False,
        "after_ten_minutes": True,
        "hidden": False,
        "redial_of_itself": False,
        "kept_too_long": False,
    }
