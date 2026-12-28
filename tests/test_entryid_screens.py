"""TD-3605, design §4.4 *An entry's id carries its repo's short name* (*On a screen the repo is shown only where it is
needed*, *Whose prefixes a bare id is read by*): the pages and `ao card` write an id with its repo only where the short
name does not say it, a box and an address find it under any prefix of its repo, and prose is read by the text's own
repo's. Four repos: `shiftlead` on `TD`, `alpha` and `beta` sharing `SL`, `ledger` on `LB`."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc import entryid
from shiftlead import cardtext, cli
from shiftlead.ui import cardfind, common, findrule, inbox, render
from shiftlead.ui.queue import apply_picks, holds_of, queue_view, releases_of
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


def test_a_mails_re_names_its_own_repos_entry():
    """`about` is stored bare: the row qualifies it with the mail's repo, so two repos on one prefix read apart."""
    about = {"shiftlead": "TD-004", "alpha": "TD-004", "beta": "sl-4", "ledger": "LB-004"}
    for template in ("inbox_rows.html", "inbox_entry.html"):
        for repo, was in about.items():
            row = _mail(was, repo)
            if template == "inbox_rows.html":
                html = common.templates.get_template(template).render(rows=[row], section="needs")
            else:
                page = {"entry": row, "thread": [row], "readonly": "read only", "back_url": "/inbox"}
                page |= {"rows_after": None, "inbox_rev": None}
                html = common.templates.get_template(template).render(page)
            want = {"shiftlead": "shiftlead#TD-004", "alpha": "alpha#SL-004", "beta": "beta#SL-004", "ledger": "LB-004"}
            assert f">re {want[repo]}<" in html, (template, repo)


def test_a_home_that_reads_one_repo_bares_only_that_repos_entries(monkeypatch):
    for name, empty in (("_REPO_PREFIXES", {}), ("_REPO_IDS", {}), ("_SPELLED", {}), ("_SEEN", set())):
        monkeypatch.setattr(entryid, name, empty)
    entryid.learn({"/x/solo": {"name": "solo", "ledger": {"prefixes": ["TD"]}}})
    assert common.shown_id("solo#TD-4") == "TD-4"
    assert common.shown_id("TD-4", "solo") == "TD-4"
    assert common.shown_id("elsewhere#TD-4") == "elsewhere#TD-4"
    assert common.shown_id("TD-4", "elsewhere") == "elsewhere#TD-4"
    assert common.shown_id("solo#12") == "solo#12"


def test_nothing_learned_writes_every_id_with_its_repo(monkeypatch):
    for name, empty in (("_REPO_PREFIXES", {}), ("_REPO_IDS", {}), ("_SPELLED", {}), ("_SEEN", set())):
        monkeypatch.setattr(entryid, name, empty)
    for ref in ("alpha#SL-004", "beta#SL-004", "ledger#LB-004"):
        assert entryid.show(ref) == ref


@pytest.mark.parametrize("ui", [None, "http://elsewhere:1"])
def test_ao_card_that_read_no_repos_names_every_repo(ui, monkeypatch, capsys):
    for name, empty in (("_REPO_PREFIXES", {}), ("_REPO_IDS", {}), ("_SPELLED", {}), ("_SEEN", set())):
        monkeypatch.setattr(entryid, name, empty)

    def down(*_a, **_k):
        raise cli.AgentError("down")

    monkeypatch.setenv("SHIFTLEAD_SESSION", "s")
    monkeypatch.setattr(cli, "call_sync", down)
    monkeypatch.setattr(cli, "_ui_card", lambda base, ref: {"card": {}})
    seen: list[str] = []
    monkeypatch.setattr(cli, "_card_text", lambda got, cut: seen.append(entryid.show("alpha#SL-004")) or [])
    assert cli.cmd_card(argparse.Namespace(ref="SL-004", ui=ui, json=False)) == 0
    assert seen == ["alpha#SL-004"]
    assert ("the repos were not read (down)" in capsys.readouterr().err) is (ui is None)


@pytest.mark.parametrize(
    ("text", "repo", "drawn"),
    [
        ("web-2#14", "shiftlead", ["web-2#14"]),  # a repo's name shaped like an id, its number still a link
        ("web-2/group#4", "shiftlead", ["web-2/group#4"]),
        ("alpha/web-2#14", "shiftlead", []),
        ("SHA-256/TD-4", "shiftlead", []),  # nothing follows the `/` of a word that is no reference
        ("gen-11/TD-4", "shiftlead", []),
        ("PR-12/TD-4", "shiftlead", []),
        ("TD-4/TD-5", "shiftlead", ["TD-4", "TD-5"]),
    ],
)
def test_a_word_shaped_like_an_id_is_none_of_a_reference(text, repo, drawn):
    render.set_forges(
        [(n, f"o/{n}", "github", f"https://github.com/o/{n}") for n in (*PREFIXES, "web-2")]
        + [("group", "web-2/group", "github", "https://github.com/web-2/group")]
    )
    assert [form for form, _ref, _a, _b in render.references(text, repo)] == drawn


def test_ao_card_writes_them_as_the_queue_does():
    for repo, tid in ENTRIES.items():
        text = "\n".join(cardtext.card_text({"card": {"id": f"{repo}#{tid}", "top": _row(repo)}, "mail": "ids"}))
        assert f"\n  {MIXED[repo]}  Medium" in text


def test_ao_card_writes_every_id_of_a_card_the_same_way():
    """The header, `start`, a row's `after`, an item's `on` and what the items mention (§4.4: a listing)."""
    top = {**_row("ledger"), "after": ["ledger#LB-009", "alpha#SL-004"]}
    item = {"item": "m-1", "on_row": "ledger#LB-004", "row": {"row": "ledger"}}
    got = {
        "card": {"id": "ledger#LB-004", "start": "ledger#LB-004", "top": top},
        "wants": {"decide": [item]},
        "mentioned": {"ledger#LB-009": [item]},
    }
    text = "\n".join(cardtext.card_text(got))
    assert "ledger#" not in text
    assert text.startswith("LB-004 — ") and "start LB-004" in text and "on LB-004" in text
    assert "after LB-009 · after alpha#SL-004" in text and "\n  LB-009\n" in text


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


def test_the_finds_note_offers_only_repos_that_list_the_prefix():
    def miss(find: str) -> list[str]:
        view = apply_picks(_view() | {"repos": list(ENTRIES)}, {"filter": "", "team": [], "find": find}, {})
        return [r["name"] for r in view["find_miss"]["repos"]]

    assert miss("LB-9") == ["ledger"]
    assert miss("SL-9") == ["alpha", "beta"]
    assert miss("TD-9") == list(ENTRIES)
    assert miss("alpha#LB-9") == []


def test_the_find_offers_the_archive_beside_another_repos_entry_of_a_bare_td_number():
    """`TD-4` still narrows to `SL-004`, and says `TD-004` is on no open card unless that entry's repo is picked."""

    def miss(find: str, team: list[str]) -> list[str] | None:
        view = _view() | {"repos": list(ENTRIES)}
        view["up_next"] = [c for c in view["up_next"] if c["top"]["repo"] == "alpha"]
        got = apply_picks(view, {"filter": "", "team": team, "find": find}, {})
        assert [c["off"] for c in got["up_next"]] == [False]
        return got["find_miss"] and [r["name"] for r in got["find_miss"]["repos"]]

    assert miss("TD-4", []) == list(ENTRIES)
    assert miss("TD-4", ["alpha"]) is None
    assert miss("alpha#TD-4", []) is None
    assert miss("sl-4", []) is None


def test_a_board_lines_holds_are_written_as_its_repos_page_writes_them():
    covers = ["ledger#LB-004", "alpha#SL-004", "shiftlead#TD-004"]
    got = holds_of({"repo_name": "shiftlead"}, covers, "", None, None)
    assert [h["show"] for h in got] == ["LB-004", "alpha#SL-004", "TD-004"]


def _board_line(**more) -> dict:
    """A shiftlead board line that holds `ledger#LB-004`, which its page draws bare."""
    holds = holds_of({"repo_name": "shiftlead"}, ["ledger#LB-004"], "", None, None)
    assert [h["show"] for h in holds] == ["LB-004"]
    return {"row": "board", "repo_name": "shiftlead", "text": "a line", "holds": holds, **more}


def _releasing_line() -> dict:
    """The same line where its Go releases that build, which waits on the line's design."""
    line = _board_line(parts=["ledger#LB-004"], context="TD-009", answers=["Go — build it"])
    releases, rest = releases_of(line, line["holds"], {"ledger#LB-004": {"held_by": "shiftlead#TD-009"}})
    assert releases and not rest
    return {**line, "holds": rest, "releases": releases}


@pytest.mark.parametrize("word", ["lb-4", "ledger#lb-4"])
@pytest.mark.parametrize("line", [_board_line, _releasing_line])
def test_a_board_line_holding_another_repos_entry_is_found_by_it(line, word):
    assert findrule.in_refs(word, inbox.row_refs(line(), "needs"))


@pytest.mark.parametrize("word", ["lb-4", "ledger#lb-4"])
def test_a_card_and_a_completed_line_naming_another_repos_entry_are_found_by_it(word):
    """A mixed page draws `ledger#LB-004` bare on a shiftlead card; the find reads it as `ledger`'s all the same, on
    an *after*, on a board line the card holds and on a completed line's *on ...'s card* (§4.5 screen 12 *find*)."""
    queue = _queue()
    by = {c["id"].partition("#")[0]: c for c in queue["cards"]}
    by["shiftlead"]["top"]["after"] = ["ledger#LB-004"]
    done = {**_row("shiftlead"), "qid": "shiftlead#TD-003", "id": "TD-003", "archived": True}
    by["ledger"]["rows"] = [{**done, "closed": NOW.isoformat(), "parent": "ledger#LB-004", "depth": 1}]
    by["ledger"]["order"].append("shiftlead#TD-003")
    view = queue_view(queue, NOW)
    cards = {c["id"]: c for c in view["up_next"]}
    cards["beta#SL-005"]["wants"] = {"decide": [{"row": _board_line(), "repo": "shiftlead", "section": "needs"}]}
    got = cardfind.match(cardfind.index(view), word)
    assert {"shiftlead#TD-004", "beta#SL-005"} <= set(got["cards"])
    assert list(got["lines"]) == ["row:shiftlead#TD-003"]


def test_the_pages_own_lines_name_a_cards_repo_as_it_draws_ids():
    src = JS.read_text()
    assert src.count("AO.entryIds().show(card.dataset.card)} stays where it was") == 2
    assert "gone — now on ${AO.entryIds().show(to)}" in src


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


def _mail(about: str, repo: str) -> dict:
    return {
        "id": "m-000000000001", "kind": "ask", "from": "ao-x", "from_name": "x", "to": ["person"], "about": about,
        "text": "a question?", "text_repo": repo, "at": "2026-12-26T08:00:00Z", "answers": [], "team": None,
    }  # fmt: skip


def test_a_menu_press_acts_on_the_entry_it_is_drawn_on():
    """A row's ⋯ carries the repo and the ledger's own spelling beside the short id drawn, so its items and its
    **Open** link are that entry's."""
    macros = common.templates.env.get_template("queue_row.html").module
    for repo, tid in ENTRIES.items():
        row = {**_row(repo), "show": MIXED[repo], "page": "pickable"}
        html = str(macros.menu(row))
        assert f'data-repo="{repo}" data-ref="{tid}"' in html and "data-menu=" in html


PAGE = """
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [] });
const c = JSON.parse(process.argv[3]);
const body = el(); body.dataset.prefixes = JSON.stringify(c.prefixes);
global.document = { documentElement: el(), body, querySelector: () => null, querySelectorAll: () => [],
  addEventListener: noop, createElement: el, getElementById: () => null };
global.window = {};
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x", hash: "" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
const src = fs.readFileSync(process.argv[2], "utf8");
eval(src);
const AO = window.AO;
const fn = (from) => {  // a page's own `showHash`, run as written
  const s = src.indexOf("    function showHash() {", src.indexOf(from));
  return src.slice(s, src.indexOf("\\n    }\\n", s) + 6);
};

// the Queue's: what each address opens, or says
const queue = c.queue.map((raw) => {
  const got = { opened: null, said: null };
  location.hash = "#" + encodeURIComponent(raw);
  const hashMiss = (n) => { if (n) got.said = n.textContent; };
  const pageIds = () => c.qids, lists = {}, hidden = () => false, stubbed = () => false;
  const onCardQualified = (id) => (c.qids.includes(id) ? { id } : null);
  const reveal = (e) => { if (e.id !== "qhashmiss") got.opened = e.id; };
  const lineFor = () => null, findHash = (id) => { got.opened = "find:" + id; };
  eval(fn("function onCardQualified(id)") + "showHash();");
  return got;
});

// a Repo page's: the row each address scrolls to
const repoPage = c.repo.map(([repo, ids, raw]) => {
  let landed = null;
  location.hash = "#" + raw;
  const rows = ids.map((id) => ({ id, dataset: { list: "queued" }, classList: { contains: () => false },
    closest: () => null, scrollIntoView: () => { landed = id; } }));
  document.getElementById = (id) => rows.find((r) => r.id === id) || null;
  const box = { querySelectorAll: () => rows, contains: () => true }, lists = {}, sought = new Set();
  const unfold = noop, toggleFold = noop, $ = () => null;
  eval(fn("AO.repo = function ()") + "showHash();");
  return landed;
});

// the menu's **Open**, filled from what the mark says
const open = c.menus.map(([repo, ref]) => {
  const link = { setAttribute(k, v) { this[k] = v; } };
  document.getElementById = () => ({ content: { querySelector: () => ({ cloneNode: () => link }) } });
  const mark = { dataset: { menu: "open", repo, ref }, getAttribute: () => null };
  const m = { children: [], replaceChildren: noop };
  AO.fillMenu({ querySelector: (s) => (s === "summary" ? mark : m) });
  return link.href;
});
console.log(JSON.stringify({ queue, repo: repoPage, open }));
"""


def _probe(tmp_path: Path, script: str, case: dict) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "probe.js"
    probe.write_text(script)
    out = subprocess.run([node, str(probe), str(JS), json.dumps(case)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_each_page_lands_an_address_and_a_menu_press_on_the_right_entry(tmp_path):
    case = {
        "prefixes": entryid.prefix_map(),
        "qids": [f"{r}#{t}" for r, t in ENTRIES.items()],
        "queue": ["LB-4", "alpha#TD-4", "SL-4"],
        "repo": [["alpha", ["SL-004"], "TD-4"], ["ledger", ["LB-004"], "LB-004"], ["ledger", ["LB-004"], "SL-4"]],
        "menus": list(ENTRIES.items()),
    }
    got = _probe(tmp_path, PAGE, case)
    assert [q["opened"] for q in got["queue"]] == ["ledger#LB-004", "alpha#SL-004", None]
    assert got["queue"][2]["said"] == (
        "SL-4 is not opened: alpha and beta both use SL. Name the repo too, as in /queue#alpha%23SL-4."
    )
    assert got["repo"] == ["SL-004", "LB-004", None]
    assert got["open"] == [f"/repo/{r}#{t}" for r, t in ENTRIES.items()]


def test_a_bare_td_address_opens_no_other_repos_entry_of_that_number(tmp_path):
    """One other repo's number 4 is on the page: `/queue#TD-4` reads for `TD-004` and rings neither it nor another."""
    for qid in ("alpha#SL-004", "ledger#LB-004"):
        case = {"prefixes": entryid.prefix_map(), "qids": [qid], "queue": ["TD-4", "TD-004"], "repo": [], "menus": []}
        assert [q["opened"] for q in _probe(tmp_path, PAGE, case)["queue"]] == ["find:TD-4", "find:TD-004"], qid


def test_three_repos_on_one_short_name_are_listed(tmp_path):
    prefixes = entryid.prefix_map() | {"gamma": ["SL", "TD"]}
    case = {"prefixes": prefixes, "qids": [], "queue": ["SL-4"], "repo": [], "menus": []}
    said = _probe(tmp_path, PAGE, case)["queue"][0]["said"]
    assert said.startswith("SL-4 is not opened: alpha, beta and gamma all use SL. ")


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
    case = {
        "prefixes": entryid.prefix_map(),
        "qids": [f"{r}#{t}" for r, t in ENTRIES.items()],
        "address": list(ADDRESS),
        "finds": FINDS,
    }
    got = _probe(tmp_path, PROBE, case)
    assert dict(zip(ADDRESS, got["address"], strict=True)) == ADDRESS
    assert got["finds"] == [findrule.in_tokens(findrule.find_word(w), t) for w, t in FINDS] == [True, True, False]


SHOW = """
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const c = JSON.parse(process.argv[3]);
global.document = { body: { dataset: { prefixes: JSON.stringify(c.prefixes) } } };
global.location = { pathname: c.path };
if (c.oneRepo) global.document.body.dataset.oneRepo = c.oneRepo;
const AO = {};
const s = src.indexOf("AO.entryIds = "), e = src.indexOf("\\n  };\\n", s);
eval(src.slice(s, e + 5));
console.log(JSON.stringify(c.refs.map((r) => AO.entryIds().show(r))));
"""


def test_a_toast_writes_an_id_as_a_mixed_page_does(tmp_path):
    """*hold lifted on …* (§4.4 *On a screen the repo is shown only where it is needed*)."""
    refs = [f"{r}#{t}" for r, t in ENTRIES.items()] + ["other#LB-004"]
    case = {"prefixes": entryid.prefix_map(), "refs": refs, "path": "/queue", "oneRepo": ""}
    assert _probe(tmp_path, SHOW, case) == [entryid.show(r) for r in refs]
    assert _probe(tmp_path, SHOW, case | {"path": "/repo/alpha"})[1] == "SL-004"
    one = case | {"oneRepo": "shiftlead", "refs": ["shiftlead#TD-004", "other#TD-004"]}
    assert _probe(tmp_path, SHOW, one) == ["TD-004", "other#TD-004"]


@pytest.mark.parametrize("read, only", [([], ""), (["solo"], "solo"), (["solo", "duo"], "")])
def test_the_page_names_a_repo_only_where_one_was_read(monkeypatch, read, only):
    """So the script's writer drops no repo the server's `shown` would keep."""
    monkeypatch.setattr(entryid, "_SEEN", set())
    entryid.learn({f"/x/{name}": {"name": name} for name in read})
    assert entryid.only_repo() == only


HOLDS = """
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const c = JSON.parse(process.argv[3]);
global.document = { body: { dataset: { prefixes: JSON.stringify(c.prefixes) } } };
const AO = {};
const cut = (name) => eval(src.slice(src.indexOf(name), src.indexOf("\\n  };\\n", src.indexOf(name)) + 5));
["AO.entryIds = ", "AO.qRefs = ", "AO.qHolds = ", "AO.qPickedRepos = "].forEach(cut);
console.log(JSON.stringify(c.cases.map(([find, team]) =>
  AO.qHolds(c.ids, AO.qRefs(AO.entryIds().upper(find))[0], AO.qPickedRepos({ team }, {})))));
"""


def test_the_find_box_holds_an_id_where_the_server_does(tmp_path):
    """Enter asks for the archive's line only where the box says no card holds the id (§4.4 *A typed `TD` id reaches
    no further*): the script's rule is `apply_picks`'s, case by case."""
    finds = ("TD-4", "td-004", "alpha#TD-4", "sl-4", "TD-9", "beta#TD-4")
    cases = [[find, team] for find in finds for team in ([], ["alpha"], ["beta"], ["@director"])]
    view = _view() | {"repos": list(ENTRIES)}
    view["up_next"] = [c for c in view["up_next"] if c["top"]["repo"] == "alpha"]
    server = [apply_picks(view, {"filter": "", "team": team, "find": find}, {})["find_miss"] is None
              for find, team in cases]  # fmt: skip
    case = {"prefixes": entryid.prefix_map(), "ids": "alpha#SL-004", "cases": cases}
    assert _probe(tmp_path, HOLDS, case) == server
    assert server[cases.index(["TD-4", []])] is False and server[cases.index(["TD-4", ["alpha"]])] is True
