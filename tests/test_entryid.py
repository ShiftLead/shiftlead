"""`sessionorc.entryid` and the page's one reader, `AO.entryIds` in `app.js`, give the same answers to the same
cases (design §4.4 *An entry's id carries its repo's short name*, *One place knows the form*; TD-3603)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sessionorc import entryid, queue, reports
from shiftlead.stage_work import branch_ids
from shiftlead.ui.queue import _find_word, _finds

JS = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"

PROSE = {
    "TD-7 and TD-007, then TD-42": ["TD-007", "TD-042"],
    "TD-12345": ["TD-12345"],
    "shiftlead#TD-9 beside TD-9": ["shiftlead#TD-009", "TD-009"],
    "Owner/Name#TD-5 and group/sub/name#TD-5": ["owner/name#TD-005", "group/sub/name#TD-005"],
    "/repo/shiftlead#TD-5": ["shiftlead#TD-005"],
    "UTF-8, SHA-256 and HTTP-2": [],
    "td3506-x, td-3 and Td-3": [],
    "TD-12a, xTD-12 and x-TD-12": [],
    "(TD-12).": ["TD-012"],
}
WORDS = {
    "td-7": "td-007",
    "TD-007": "td-007",
    "shiftlead#td-7": "shiftlead#td-007",
    "Owner/Name#TD-5": "owner/name#td-005",
    "UTF-8": "utf-8",
    "td3506-x": "td3506-x",
    "TD-12a": "td-12a",
    "widgets": "widgets",
}
TEXT = "shiftlead#td-007 td-070 utf-8 a title"
FINDS = ["td-007", "shiftlead#td-007", "td-07", "td-7", "other#td-007", "utf-8", "title"]


def test_prose_is_read_by_number():
    assert {text: queue.refs(text) for text in PROSE} == PROSE


def test_a_typed_word():
    assert {w: _find_word(w) for w in WORDS} == WORDS


def test_a_branch_and_a_name():
    assert branch_ids("td3506-x") == {"TD-3506"}
    assert reports.branch_ref("td3506-x") == "TD-3506"
    assert reports.branch_ref("td-8") == "TD-008"
    assert branch_ids("xtd2051 td2051b utf-8") == frozenset()
    assert entryid.name_forms("TD-008") == ("td-008", "td-8")
    assert entryid.slug("TD-042") == "td042"


def test_the_spelling_and_the_compare():
    assert [entryid.norm(t) for t in ("TD-7", "TD-007", "TD-12345")] == ["TD-007", "TD-007", "TD-12345"]
    assert entryid.same("TD-9", "td-009") and not entryid.same("TD-9", "TD-90")
    assert entryid.same("#12", "#12") and not entryid.same("TD-12a", "TD-12")
    assert entryid.norm_any("sl-4") == "SL-004"


def test_a_reader_takes_a_set_of_prefixes():
    assert entryid.read("SL-4, TD-3 and LB-2", ("TD", "SL")) == ("SL-004", "TD-003")
    assert entryid.read("SL-4") == ()


PROBE = """
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const AO = {};
for (const name of ["AO.entryIds = ", "AO.qRefs = ", "AO.qWord = ", "AO.qFinds = "]) {
  const s = src.indexOf(name), e = src.indexOf("\\n  };\\n", s);
  eval(src.slice(s, e + 5));
}
const c = JSON.parse(process.argv[3]);
console.log(JSON.stringify({
  prose: Object.fromEntries(c.prose.map((t) => [t, AO.qRefs(t)])),
  words: Object.fromEntries(c.words.map((w) => [w, AO.qWord(w)])),
  finds: c.finds.map((w) => AO.qFinds(w, c.text)),
  sl: AO.entryIds(["TD", "SL"]).refs("SL-4, TD-3 and LB-2"),
}));
"""


def test_the_pages_reader_gives_the_same_answers(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "entry_probe.js"
    probe.write_text(PROBE)
    cases = json.dumps({"prose": list(PROSE), "words": list(WORDS), "finds": FINDS, "text": TEXT})
    out = subprocess.run([node, str(probe), str(JS), cases], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["prose"] == PROSE
    assert got["words"] == WORDS
    assert got["finds"] == [_finds(w, TEXT) for w in FINDS]
    assert got["sl"] == list(entryid.read("SL-4, TD-3 and LB-2", ("TD", "SL")))
