# ruff: noqa: E501 — the fixture rows read as one line each
"""TD-3488, design §4.5 screen 11 *For you*, the fold and *The facet's segments land here*: For you holds every
entry `ledger.classify` counts *for you*, the person's own unblocked one as a plain *yours* row; the fold holds
each entry counted *other* or *evaluation*, reading its why; and each `#debt-<kind>` segment of the bar lands on
a row of its kind, in a browser."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_ui_repo_page import NOW, client, fake, reading
from test_ui_repo_waiting_browser import _serve

from sessionorc import ledger
from shiftlead.ui import repo as repomod
from shiftlead.ui import repo_board as rb

GATE = "event (live)"


def _entry(tid: str, owner: str = "grinder", kind: str = "build", blocked: tuple[str, ...] = (), **kw) -> dict:
    e = {
        "id": tid,
        "title": f"entry {tid}",
        "priority": "medium",
        "owner": owner,
        "kind": kind,
        "blocked_by": list(blocked),
        **kw,
    }
    e.setdefault("pickable", "no" if blocked else "yes")
    e["for_page"] = ledger._page(e)
    return e


def _entries() -> list[dict]:
    return [
        *(_entry(f"TD-{n}") for n in range(100, 109)),  # nine builds, so a column folds
        _entry("TD-200", kind="design-first", owner="designer"),
        _entry("TD-201", kind="live-check"),
        _entry("TD-202", blocked=("TD-100",)),
        _entry("TD-203", blocked=(GATE,), waiting={"on": "event", "why": "the build is live"}),
        _entry("TD-204", blocked=("decision (paul)",)),  # held for the person
        _entry("TD-205", owner="paul"),  # the person's own, nothing holding it
        _entry("TD-206", owner="paul", blocked=("TD-100",)),  # …and one blocked: its stage's
        _entry("TD-207", owner="paul", blocked=(GATE,), waiting={"on": "event", "why": "the build is live"}),
        _entry("TD-208", kind="tidying"),
        _entry("TD-209", owner="anchor"),
        _entry("TD-210", kind="evaluation"),
    ]


def _lists(entries: list[dict], motion=()) -> list[dict]:
    return repomod.ledger_lists({"ledger": {"entries": entries}, "boards": {}}, list(motion))


def _board(entries: list[dict], opened=(), motion=()) -> dict:
    return rb.board(None, _lists(entries, motion), [], [], "r", opened)


def _rows(col: dict) -> list[dict]:
    return [*col["claimed"], *(r for g in col["groups"] for r in g["rows"]), *col["blocked"]]


@pytest.mark.unit
def test_for_you_counts_what_the_bar_counts_and_a_yours_row_is_plain():
    entries = _entries()
    b = _board(entries)
    assert b["foryou"]["n"] == ledger.counts(entries)["for-you"] == 2
    rows = {r["id"]: r for r in _rows(b["foryou"])}
    assert set(rows) == {"TD-204", "TD-205"}
    yours = rows["TD-205"]
    assert yours["yours"] and yours["needs"] == "" and yours["ext"]["kind_label"] == "yours"
    assert "yours" in b["foryou"]["kinds"] and not rows["TD-204"].get("yours")
    # a blocked or waiting one of the person's keeps its stage
    build = next(c for c in b["stages"] if c["name"] == "Build")
    assert {"TD-206", "TD-207"} <= {r["id"] for r in _rows(_board(entries, ["TD-206", "TD-207"])["stages"][1])}
    assert build["n_blocked"] == 2


@pytest.mark.unit
def test_the_fold_reads_the_why_of_each_other_and_evaluation_entry():
    b = _board(_entries())
    got = {r["id"]: r["ext"]["flag"] for r, _ in b["fold"]}
    assert set(got) == {"TD-208", "TD-209", "TD-210"}
    assert "Kind: tidying is no kind" in got["TD-208"]
    assert "Owner: anchor is retired" in got["TD-209"]  # listed *pickable*, placed in no stage
    assert got["TD-210"] == ledger.NO_TAKER


@pytest.mark.unit
def test_each_kind_lands_on_its_first_row_and_a_kind_with_none_is_not_named():
    lands = _board(_entries())["lands"]
    assert {k: (v["at"], v["row"]) for k, v in lands.items()} == {
        "for-you": ("col-foryou", "TD-205"),
        "design": ("col-design", "TD-200"),
        "pickable": ("col-build", "TD-100"),
        "live-check": ("col-build", "TD-201"),
        "blocked": ("col-build", "TD-202"),  # a row of its *blocked* fold, before the waiting one
        "other": ("bfold", "TD-209"),
        "evaluation": ("bfold", "TD-210"),
    }
    assert _board([_entry("TD-1")])["lands"] == {"pickable": {"at": "col-build", "row": "TD-1"}}


@pytest.mark.unit
def test_blocked_opens_the_fold_though_a_claimed_entry_is_blocked_too():
    entries = [_entry("TD-1", blocked=("TD-9",)), _entry("TD-2", blocked=("TD-9",))]
    claim = [{"ref": "TD-1", "members": [{"name": "grind-1"}]}]
    assert _board(entries, motion=claim)["lands"]["blocked"] == {"at": "col-build", "row": "TD-2"}
    alone = _board(entries[:1], motion=claim)["lands"]["blocked"]  # no fold: the claimed row
    assert alone == {"at": "col-build", "row": "TD-1"}


@pytest.mark.unit
def test_a_yours_row_a_board_line_covers_has_no_menu(tmp_path, monkeypatch):
    """§4.5 screen 11 *For you*: the line is drawn at the first row it covers, and the others stand plain."""
    root = str(tmp_path / "samscrape")
    r = reading(root)
    entries = [_entry("TD-205", owner="paul"), _entry("TD-211", owner="paul"), _entry("TD-212", owner="paul")]
    r["ledger"] = {**r["ledger"], "entries": entries, "by_kind": ledger.counts(entries)}
    day = NOW.date().isoformat()
    line = {
        "at": 1,
        "text": f"decide {day} — **Which of the two.** Context: TD-205, TD-211. Due: {day}.",
        "context": "TD-205, TD-211",
        "kind": "decide",
        "due": day,
        "refs": ["TD-205", "TD-211"],
        "key": "board:00000001",
    }
    r["boards"] = {"today": day, "boards": [{"root": root, "board": f"{root}/docs/user_attention.md", "items": [line]}]}
    html = client(monkeypatch, tmp_path, fake({root: r}, [])).get("/repo/samscrape").text
    assert "Which of the two" in html[html.index('id="col-foryou"') : html.index('id="waiting"')]

    def row(tid: str) -> str:
        at = html.index(f'id="{tid}"')
        return html[at : html.index("</div>", at)]

    assert "qdotsbtn" not in row("TD-211") and "qdotsbtn" in row("TD-212")


READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
LANDED = '''(kind) => {
  const to = JSON.parse(document.querySelector("#debtlands").dataset.lands)[kind];
  const row = to && document.getElementById(to.row);
  if (!row) return null;
  const r = row.getBoundingClientRect(), col = row.closest(".bcol"), fold = row.closest("details.bfold");
  return { row: to.row, col: col.id, seen: r.height > 0 && r.bottom > 0 && r.top < innerHeight, fold: fold ? fold.open : null };
}'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 600})
    pg.goto(sys.argv[1], wait_until="load")
    pg.wait_for_selector("a.bseg[href*='#debt-']")
    kinds = pg.eval_on_selector_all("a.bseg[href*='#debt-']", "a => a.map(x => x.hash.slice(6))")
    for kind in kinds:
        pg.evaluate("window.scrollTo(0, 0)")
        pg.click(f"a.bseg[href$='#debt-{kind}']")
        pg.wait_for_function(f"(k) => (({LANDED})(k) || {{}}).seen", arg=kind, timeout=20000)
        out[kind] = pg.evaluate(LANDED, kind)
    pg.goto(sys.argv[1], wait_until="load")
    pg.click("a.bseg[href$='#debt-other']")
    pg.wait_for_function("document.querySelector('#bfold').open")
    pg.evaluate("document.querySelector('#bfold').dataset.old = 1")
    # a box unmoved is not sent (TD-4775): let every digest go, so the read swaps the fold again
    pg.evaluate("document.querySelectorAll('[data-have]').forEach((e) => delete e.dataset.have)")
    pg.click('[data-unfold="build:queued"]')  # reads the part again, as the poll does
    pg.wait_for_function("!document.querySelector('#bfold').dataset.old", timeout=20000)
    out["reread"] = pg.eval_on_selector("#bfold", "d => d.open")
    # the first row of a kind changes under a standing page: one not sent is read, though the link was landed on before
    pg.goto(sys.argv[1], wait_until="load")
    swap = ('(row) => { const s = document.querySelector("#debtlands"), l = JSON.parse(s.dataset.lands); '
            'l.pickable = { at: "col-build", row }; s.dataset.lands = JSON.stringify(l); '
            'document.querySelector("a.bseg[href$=\'#debt-pickable\']").click(); }')
    for row in ("TD-108", "TD-202"):  # past the queued fold, then in the blocked one
        assert not pg.locator(f"#{row}").count()
        pg.evaluate(swap, row)
        pg.wait_for_selector(f"#{row}", timeout=20000)
        out.setdefault("swapped", []).append(row)
    pg.click("#TD-205 .qdotsbtn")
    out["menu"] = pg.eval_on_selector_all("#TD-205 .menu [role=menuitem]", "a => a.map(x => x.textContent.trim())")
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    root = str(tmp_path / "samscrape")
    r = reading(root)
    entries = _entries()
    r["ledger"] = {**r["ledger"], "entries": entries, "by_kind": ledger.counts(entries)}
    yield from _serve(client(monkeypatch, tmp_path, fake({root: r}, [])).app)


@pytest.mark.integration
def test_each_segment_of_the_bar_lands_on_a_row_of_its_kind(served, browser_python):
    p = subprocess.run(
        [browser_python, "-c", READ, served + "/repo/samscrape"], capture_output=True, text=True, timeout=180
    )
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    menu, reread, swapped = got.pop("menu"), got.pop("reread"), got.pop("swapped")
    assert set(got) == {k for k, n in ledger.counts(_entries()).items() if n}
    assert {k: (v["col"], v["row"]) for k, v in got.items()} == {
        "for-you": ("col-foryou", "TD-205"),
        "design": ("col-design", "TD-200"),
        "pickable": ("col-build", "TD-100"),
        "live-check": ("col-build", "TD-201"),
        "blocked": ("col-build", "TD-202"),
        "other": ("col-foryou", "TD-209"),
        "evaluation": ("col-foryou", "TD-210"),
    }
    assert got["other"]["fold"] is True
    assert reread is True  # the fold a segment opened stays open across a read
    assert swapped == ["TD-108", "TD-202"]
    assert menu == ["Back to design…", "Done…", "Open"]
