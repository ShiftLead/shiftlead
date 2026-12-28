"""TD-4343, design §4.5 *Page loads*: *A stub leaves out what its id says*. One table of stubs, completed lines and
card entries, each field at its usual value and at another, written by the server's one writer (`ui/sent.py`) and
read by the browser's readers (`AO.qPast`, `AO.qLinePast`, `AO.qEntries`) under node: each comes back equal to the
full shape."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from test_ui_press_draw import APP_JS, PROBE

from shiftlead.ui.queue import line_stub, up_next_stub
from shiftlead.ui.sent import sent

DOM = PROBE.split("// ---- fixtures")[0]


def card(**kw) -> dict:
    return {"id": "s#TD-1", "ids": ["s#TD-1"], "done": [], "msgs": [], "repos": ["s"], "status": "ready",
            "director": False, "keys": []} | kw  # fmt: skip


def line(**kw) -> dict:
    return {"key": "td:TD-1", "ids": ["s#TD-1"], "n": 1, "repos": ["s"], "w": ["day"]} | kw


def entry(**kw) -> dict:
    return {"q": "s#TD-1", "s": "s#TD-1", "t": "a title, with: <marks> & 'quotes'", "st": "open"} | kw


STUBS = [
    card(),
    card(ids=[]),
    card(ids=["s#TD-1", "s#TD-2"]),
    card(ids=["s#TD-2"]),
    card(status=""),
    card(status="needs you"),
    card(done=["s#TD-3"], msgs=["m-1"], keys=["m-1"], director=True),
    card(notes=["m-2"]),
    card(status="stalled", stalled={"id": "w", "title": "open w"}),
    card(repos=[]),
    card(repos=["s", "other"]),  # a card of two repos
    card(repos=["other"]),  # its id's repo is not its only one
    card(id="TD-9", ids=["TD-9"], repos=[""]),  # an id with no repo has no usual one
    card(id="TD-9", ids=["TD-9"], repos=[]),
]
LINES = [
    line(),
    line(ids=["s#TD-1", "s#TD-2", "s#TD-3"], n=3),  # a line of three entries
    line(ids=[], repos=[""]),
    line(repos=["other"]),
    line(repos=[""]),
    line(n=0),
    line(w=[]),
]
ENTRIES = [entry(), entry(s="TD-1"), entry(s=""), entry(q="s#TD-2", s="s#TD-2", d=1)]

READ = r"""
const t = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const at = (data) => h("div", "", {}, [h("section", "", { id: "qcompleted" }, [h("div", "qdone", data.dpast, [])]),
  h("div", "qcards", data.past, [])]);
const root = h("div", "", {}, []);
const past = h("div", "qcards", { id: "qcards", "data-past": t.stubs }, []);
const lines = h("section", "", { id: "qcompleted" }, [h("div", "qdone", { "data-dpast": t.lines }, [])]);
const all = h("div", "", {}, [lines, past]);
const c = h("div", "qcard", { "data-entries": t.entries }, []);
console.log(JSON.stringify({ stubs: AO.qPast(all), lines: AO.qLinePast(all), entries: AO.qEntries(c) }));
"""


def read(tmp_path, stubs: str, lines: str, entries: str) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    (tmp_path / "probe.js").write_text(DOM + READ)
    (tmp_path / "in.json").write_text(json.dumps({"stubs": stubs, "lines": lines, "entries": entries}))
    run = subprocess.run(
        ["node", str(tmp_path / "probe.js"), str(APP_JS), str(tmp_path / "in.json")],
        capture_output=True, text=True, timeout=60, check=True,
    )  # fmt: skip
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_the_browser_reads_back_every_shape_the_server_writes(tmp_path):
    got = read(tmp_path, str(sent(STUBS, "card")), str(sent(LINES, "line")), str(sent(ENTRIES, "entry")))
    assert got["stubs"] == [s | {"group": "up_next"} for s in STUBS]
    assert got["lines"] == LINES
    assert got["entries"] == ENTRIES


def test_the_browser_takes_a_stub_with_every_field(tmp_path):
    """What the page itself writes back (`setPast`) is whole, and reads as itself."""
    got = read(tmp_path, json.dumps(STUBS), json.dumps(LINES), json.dumps(ENTRIES))
    assert got["stubs"] == [s | {"group": "up_next"} for s in STUBS]
    assert got["lines"] == LINES and got["entries"] == ENTRIES


def test_a_card_of_one_ready_entry_with_nothing_on_it_is_sent_as_its_id_alone():
    from test_ui_queue import NOW, row
    from test_ui_queue import card as reading_card

    from shiftlead.ui.queue import queue_view

    reading = {"cards": [reading_card(row("s", "TD-10", "open"))], "other_work": [], "completed": [],
               "at": NOW.isoformat()}  # fmt: skip
    (c,) = queue_view(reading, NOW)["up_next"]
    assert str(sent([up_next_stub(c)], "card")) == '[{"id":"s#TD-10"}]'
    ln = {"kind": "td", "show": "TD-10", "ids": ["s#TD-10"], "repo": "s", "wins": ["day"]}
    assert str(sent([line_stub(ln)], "line")) == '[{"ids":["s#TD-10"],"key":"td:TD-10","w":["day"]}]'


def test_the_lists_are_written_compact_and_escaped():
    out = str(sent([entry(t="</a> & 'x'")], "entry"))
    assert out == ('[{"q":"s#TD-1","st":"open","t":"\\u003c/a\\u003e \\u0026 \\u0027x\\u0027"}]')
    assert str(sent(["s#TD-1", "s#TD-2"])) == '["s#TD-1","s#TD-2"]'
