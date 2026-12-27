"""TD-3605, design §4.4 *An entry's id carries its repo's short name* (*On a screen the repo is shown only where it is
needed*, *Whose prefixes a bare id is read by*): the pages and `ao card` write an id with its repo only where the short
name does not say it, a box and an address find it under any prefix of its repo, and prose is read by the text's own
repo's. Four repos: `shiftlead` on `TD`, `alpha` and `beta` sharing `SL`, `ledger` on `LB`."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc import entryid
from shiftlead import cardtext
from shiftlead.ui import common, findrule, render
from shiftlead.ui.queue import apply_picks, queue_view
from shiftlead.ui.repo import debt_cards

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
JS = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"
PREFIXES = {"shiftlead": ["TD"], "alpha": ["SL", "TD"], "beta": ["SL", "TD"], "ledger": ["LB", "TD"]}
ENTRIES = {"shiftlead": "TD-004", "alpha": "SL-004", "beta": "SL-005", "ledger": "LB-004"}
MIXED = {"shiftlead": "shiftlead#TD-004", "alpha": "alpha#SL-004", "beta": "beta#SL-005", "ledger": "LB-004"}


@pytest.fixture(autouse=True)
def repos():
    entryid.learn(
        {
            f"/x/{name}": {"name": name, "ledger": {"prefixes": prefixes, "ids": [ENTRIES[name]]}}
            for name, prefixes in PREFIXES.items()
        }
    )
    render.set_forges([(n, f"o/{n}", "github", f"https://github.com/o/{n}") for n in PREFIXES])
    yield
    render.set_forges([])


def _row(repo: str) -> dict:
    tid = ENTRIES[repo]
    return {"qid": f"{repo}#{tid}", "repo": repo, "id": tid, "title": f"{repo}'s work", "priority": "Medium",
            "state": "ready", "needs": None, "pr": None, "holder": None, "key": "", "lined": False,
            "archived": False, "after": []}  # fmt: skip


def _queue() -> dict:
    cards = [
        {"id": f"{r}#{t}", "key": "0i", "lined": True, "top": {**_row(r), "parent": None, "depth": 0}, "rows": [],
         "done": 0, "of": 1, "status": "ready", "group": "up_next", "place": n, "order": [f"{r}#{t}"], "repos": [r],
         "passed_over": []}
        for n, (r, t) in enumerate(ENTRIES.items(), 1)
    ]  # fmt: skip
    return {"at": NOW.isoformat(), "cards": cards, "completed": [], "other_work": []}


def _view() -> dict:
    return queue_view(_queue(), NOW)


def _shown(view: dict) -> dict[str, str]:
    return {c["top"]["repo"]: c["top"]["show"] for c in view["up_next"]}


def test_a_mixed_queue_writes_the_repo_only_where_the_prefix_does_not_say_it():
    assert _shown(_view()) == MIXED


def test_a_repo_page_writes_its_own_bare():
    for name, tid in ENTRIES.items():
        cards = debt_cards(_queue(), name, [])["cards"]
        assert [c["top"]["show"] for c in cards] == [tid]


def test_another_repos_entry_on_a_line_of_one_repo():
    assert common.bare_id("alpha#SL-004", "shiftlead") == "alpha#SL-004"
    assert common.bare_id("ledger#LB-004", "shiftlead") == "LB-004"
    assert common.bare_id("shiftlead#TD-004", "shiftlead") == "TD-004"
    assert common.bare_id("shiftlead#TD-004", "ledger") == "shiftlead#TD-004"


def test_the_inbox_writes_them_as_the_queue_does():
    assert {r: common.shown_id(f"{r}#{t}") for r, t in ENTRIES.items()} == MIXED
    assert common.shown_id("alpha#12") == "alpha#12"


def test_ao_card_writes_them_as_the_queue_does():
    for repo, tid in ENTRIES.items():
        text = "\n".join(cardtext.card_text({"card": {"id": f"{repo}#{tid}", "top": _row(repo)}, "mail": "ids"}))
        assert f"\n  {MIXED[repo]}  Medium" in text


def _found(find: str, team: list[str] = ()) -> list[str]:
    view = apply_picks(_view(), {"filter": "", "team": list(team), "find": find}, {})
    return [c["top"]["repo"] for c in view["up_next"] if not c["off"]]


def test_the_find_takes_any_case_and_any_prefix_of_the_repo():
    assert _found("lb-4") == ["ledger"]
    assert _found("LB-004") == ["ledger"]
    assert _found("TD-4", ["ledger"]) == ["ledger"]
    assert _found("sl-4") == ["alpha"]
    assert _found("ledger#td-4") == ["ledger"]
    assert _found("sl-4", ["shiftlead"]) == []
    assert apply_picks(_view(), {"filter": "", "team": [], "find": "TD-4"}, {})["find_miss"] is None


def test_an_inbox_rows_refs_are_found_the_same_way():
    assert findrule.in_refs("td-4", ["ledger#lb-004"])
    assert not findrule.in_refs("lb-4", ["shiftlead#td-004"])


def _links(text: str, repo: str) -> list[tuple[str, str]]:
    return [(form, ref) for form, ref, _, _ in render.references(text, repo)]


def test_prose_is_read_by_its_own_repos_prefixes():
    # not on LB: characters, in a mail, a title and a board line alike (each is `render` with its own repo)
    assert _links("LB-4 and SL-4 and lb-4", "shiftlead") == []
    assert _links("LB-4", "") == []
    assert render.named_refs("LB-4", "shiftlead") == ()
    assert _links("ledger#LB-4", "shiftlead") == [("ledger#LB-4", "ledger#LB-004")]
    assert 'href="/queue#ledger%23LB-004"' in render.inline("ledger#LB-4", repo="shiftlead")
    assert _links("LB-4 then lb-4", "ledger") == [("LB-4", "ledger#LB-004")]
    # a wrong prefix of the same repo is its entry, linked as its file spells it
    assert _links("TD-4 and alpha#TD-4", "alpha") == [("TD-4", "alpha#SL-004"), ("alpha#TD-4", "alpha#SL-004")]
    assert _links("alpha#LB-4", "shiftlead") == []


PROBE = """
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const c = JSON.parse(process.argv[3]);
global.document = { body: { dataset: { prefixes: JSON.stringify(c.prefixes) } } };
const AO = {};
for (const name of ["AO.entryIds = ", "AO.qRefs = ", "AO.qWord = ", "AO.qFinds = "]) {
  const s = src.indexOf(name), e = src.indexOf("\\n  };\\n", s);
  eval(src.slice(s, e + 5));
}
console.log(JSON.stringify({
  address: c.address.map((a) => AO.entryIds().address(a, c.qids)),
  finds: c.finds.map(([w, t]) => AO.qFinds(AO.qWord(w), t)),
}));
"""

ADDRESS = {
    "LB-4": {"id": "ledger#LB-004"},
    "shiftlead#TD-4": {"id": "shiftlead#TD-004"},
    "alpha#TD-4": {"id": "alpha#SL-004"},
    "ledger#lb-4": {"id": "ledger#LB-004"},
    "TD-4": {"id": "TD-004"},
    "SL-4": {"id": "SL-4", "repos": ["alpha", "beta"]},
}
FINDS = [["lb-4", "ledger#lb-004 lb-004"], ["TD-4", "ledger#lb-004 lb-004"], ["lb-4", "shiftlead#td-004 td-004"]]


def test_the_pages_address_and_find(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "probe.js"
    probe.write_text(PROBE)
    case = json.dumps(
        {
            "prefixes": entryid.prefix_map() | {},
            "qids": [f"{r}#{t}" for r, t in ENTRIES.items()],
            "address": list(ADDRESS),
            "finds": FINDS,
        }
    )
    out = subprocess.run([node, str(probe), str(JS), case], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert dict(zip(ADDRESS, got["address"], strict=True)) == ADDRESS
    assert got["finds"] == [findrule.in_tokens(findrule.find_word(w), t) for w, t in FINDS] == [True, True, False]
