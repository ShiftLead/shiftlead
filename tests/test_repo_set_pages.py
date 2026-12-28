"""What a repo sets of a built-in flow's audits as the pages draw it (design §4.9c *A repo sets a built-in flow's audits
without copying it*, *Where it is seen*; §4.5a *Flows page: Audits*, *Team page: the route map*, TD-3178): the Flows
page's read and its lines, and the team page's *Beside the path*. The settings themselves are `test_flow3.py`'s and
`test_repo_flow_settings.py`'s."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_repo_flow_settings import SETS, blind, merged, root  # noqa: F401
from test_ui_teams import _switched_show, _switched_tools, client, world  # noqa: F401

from shiftlead import flow3, flow_save, team_show
from shiftlead.ui import app as app_mod
from shiftlead.ui import help as help_mod

pytestmark = pytest.mark.integration

LONG = [f"src/shiftlead/a_long_directory_name_{i}/**" for i in range(12)]
FIXES = {"paths": ["docs/design/**"], "to": "fact-check"}


def rows(*roots: Path) -> dict[str, Any]:
    got = flow_save.listing(roots, settings=True)
    json.dumps(got, allow_nan=False)  # the reply crosses the host agent's socket
    return {r["name"]: r.get("repo_sets") for r in got["flows"]}


def test_a_builtins_row_has_each_repos_keys_by_audit_with_their_values(root: Path) -> None:  # noqa: F811
    merged(root, SETS.format(keys="touching: null, fixes: {paths: [docs/design/**], to: fact-check}"))
    got = rows(root)
    sets = {"docs-audit": {"touching": None, "fixes": FIXES}}
    assert got["design-wise"] == [{"repo": "r", "sets": sets, "problems": []}]
    assert got["build-review"] == got["build"] == [], "a flow the repo's file does not name"
    assert got["mine"] is None, "a repo's own flow is set in its own file"
    merged(root, "board: docs/b.md\n")
    assert rows(root)["design-wise"] == []
    assert "repo_sets" not in flow_save.listing([root])["flows"][0], "a look-up reads no repo's settings"


def test_the_row_is_read_at_origins_default_branch(root: Path) -> None:  # noqa: F811
    (root / ".shiftlead.yml").write_text(SETS.format(keys="touching: [docs/**]"), encoding="utf-8")
    assert rows(root)["design-wise"][0]["sets"] == {"docs-audit": {"touching": ["src/**"]}}


def test_a_problem_is_carried_beside_what_could_be_laid_and_one_of_the_whole_file_reaches_every_builtin(
    root: Path,  # noqa: F811
) -> None:
    merged(root, SETS.format(keys="touching: [src/**], fixes: null"))
    got = rows(root)
    (item,) = got["design-wise"]
    assert item["sets"] == {"docs-audit": {"touching": ["src/**"]}}
    (problem,) = item["problems"]
    assert problem.startswith(".shiftlead.yml: flows.design-wise.audits.docs-audit.fixes: ")
    assert got["build"] == []
    merged(root, "flows: {nope: 1}\n")
    got = rows(root)
    for name in flow3.BUILTIN:
        (item,) = got[name]
        assert item["sets"] == {} and "flows.nope: no built-in flow has that name" in item["problems"][0]


def test_a_value_json_cannot_hold_is_carried_as_its_text(root: Path) -> None:  # noqa: F811
    merged(root, SETS.format(keys="touching: 2026-12-12, fixes: {2026-12-12: 1}, coverage: {tools: [.nan]}"))
    (item,) = rows(root)["design-wise"]
    assert item["problems"]
    assert item["sets"]["docs-audit"]["touching"] == "2026-12-12", "and a key beside it is still drawn"
    assert set(item["sets"]["docs-audit"]) == {"touching", "fixes", "coverage"}


def test_a_repo_git_cannot_read_is_unread_on_every_builtin_and_costs_no_other_repo(
    root: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gone = tmp_path / "gone"
    got = rows(gone, root)
    assert got["build"] == [{"repo": "gone", "unread": True}]
    assert [i["repo"] for i in got["design-wise"]] == ["gone", "r"]
    blind(monkeypatch)
    assert rows(root) == {**{n: [{"repo": "r", "unread": True}] for n in flow3.BUILTIN}, "mine": None}


DRIVE = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
el("flowsdata").textContent = fs.readFileSync(process.argv[3], "utf8");
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };  // helps.js (TD-3298): the page's sentences by key
global.fetch = async () => ({ ok: true, json: async () => ({ problems: [], info: [], text: "t" }) });
eval(fs.readFileSync(process.argv[2], "utf8"));
const page = el("flowspage"), main = el("flmain");
const press = (dataset) => page.on.click({ target: { closest: (q) => (q === "[data-fl]" ? { dataset, tagName: "BUTTON" } : null), tagName: "BUTTON" } });
const text = (h) => h.replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#39;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
const read = () => {
  const h = main.innerHTML, at = h.indexOf('class="flaudits');
  return {
    notes: [...h.matchAll(/<div class="(flbad|flwarn) flrepo">(.*?)<\/div>/g)].map((m) => [m[1], text(m[2]), m.index < at]),
    audits: h.split('class="flarow').slice(1).map((r) => [...r.matchAll(/<div class="flsub flkeys( flset)?">(.*?)<\/div>/g)].map((m) => text(m[2]))),
    set: [...h.matchAll(/<div class="flsub flkeys flset">(.*?)<\/div>/g)].map((m) => m[1]),
    markup: h.includes("<img"),
    added: [...h.matchAll(/<div class="flsub flkeys flset flrepo">(.*?)<\/div>/g)].map((m) => text(m[1])),
  };
};
(async () => {
  const out = {};
  press({ fl: "pick", id: "builtin//design-wise" }); out.wise = read();
  press({ fl: "copy" }); await new Promise((r) => setTimeout(r, 260)); out.copy = read();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""  # noqa: E501


def drawn(tmp_path: Path, sets: list[dict[str, Any]]) -> dict[str, Any]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page is JavaScript, and nothing else runs it")
    read = flow_save.listing([])
    read["flows"][0]["repo_sets"] = sets
    (tmp_path / "read.json").write_text(json.dumps(read), encoding="utf-8")
    (tmp_path / "drive.js").write_text(DRIVE, encoding="utf-8")
    js = Path(app_mod.__file__).parent / "static" / "flows.js"
    args = [node, str(tmp_path / "drive.js"), str(js), str(tmp_path / "read.json")]
    run = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


OWN = "up to 15 findings in 3 files an entry"


def test_the_flows_page_draws_a_line_per_repo_under_the_audit_in_the_audits_own_words(tmp_path: Path) -> None:
    tool = {"name": "py", "paths": ["src/**"], "run": "x", "format": "lcov"}
    one = {"docs-audit": {"touching": ["src/**", "docs/design/**"], "coverage": {"tools": [tool]}, "fixes": FIXES}}
    small = {"batch": {"findings": 5, "files": 1}}
    two = {"docs-audit": {"touching": None, "fixes": FIXES}, "tests-audit": {"touching": ["tests/**"]}}
    two["code-audit"] = small
    got = drawn(tmp_path, [{"repo": "one", "sets": one, "problems": []}, {"repo": "two", "sets": two, "problems": []}])
    docs, tests, code, waste = got["wise"]["audits"]
    lead = "sets, in its .shiftlead.yml:"
    assert docs == [
        OWN,
        f"one {lead} touching src/**, docs/design/** · fixes docs/design/** · coverage: 1 tool",
        f"two {lead} touching taken off · fixes docs/design/**",
    ]
    assert tests[-1] == f"two {lead} touching tests/**"
    assert code == [f"{OWN} · measures size", f"two {lead} up to 5 findings in 1 file an entry"]
    assert got["wise"]["audits"][3] == waste, "a repo that sets nothing of an audit adds it no line"
    assert waste == ["one list, at most 5"]
    assert got["wise"]["notes"] == []
    assert not any(w in h for h in got["wise"]["set"] for w in ("<button", "<input", "<a ", "data-fl"))
    assert got["copy"]["set"] == [] and got["copy"]["notes"] == [], "a copy is the person's, which no repo sets"


def test_the_flows_page_says_a_problem_and_a_repo_not_read_above_the_rows_and_escapes_the_repos_words(
    tmp_path: Path,
) -> None:
    at = ".shiftlead.yml: flows.design-wise.audits"
    bad = [f"{at}.<img src=x>: the flow has no such audit", f"{at}.docs-audit.fixes: wrong"]
    sets = {"docs-audit": {"touching": ["<img src=y>"]}}
    got = drawn(tmp_path, [{"repo": "one", "sets": sets, "problems": bad}, {"repo": "two", "unread": True}])["wise"]
    second = "flows.design-wise.audits.docs-audit.fixes: wrong"
    assert got["notes"] == [
        ["flbad", f"✗ one's {bad[0]}; {second}", True],
        ["flwarn", "two's .shiftlead.yml could not be read", True],
    ]
    assert got["audits"][0][-1] == "one sets, in its .shiftlead.yml: touching <img src=y>"
    assert not got["markup"], "a repo's words are text"


def test_the_flows_page_draws_nothing_where_no_repo_sets_anything(tmp_path: Path) -> None:
    got = drawn(tmp_path, [])["wise"]
    assert got["notes"] == [] and got["set"] == [] and got["audits"][0] == [OWN]


def audits_of(flow_doc: Any) -> dict[str, list[str]]:
    entry = {"repo": "r", "host": "home", "flow": "design-wise", "logins": []}
    doc = {"cut_over": "2026-12-01", "teams": {"t": entry}}
    got = team_show.view("t", doc, {}, {"word": "stopped"}, "home", flow_doc, ())
    return {a["name"]: a["set_by_repo"] for a in got["audits"]}


def test_team_show_gives_each_audit_the_keys_its_copy_says_the_repo_set(root: Path) -> None:  # noqa: F811
    drawn_as = team_show._flow_doc("t", "design-wise", None, [root], "r")
    assert audits_of(drawn_as) == {"Docs audit": ["touching"], "Tests audit": [], "Code audit": [], "Waste audit": []}
    plain = {k: v for k, v in drawn_as.items() if k != flow3.REPO_SET}
    assert audits_of(plain) == {"Docs audit": [], "Tests audit": [], "Code audit": [], "Waste audit": []}
    for odd in ("x", {"docs-audit": "touching"}, {"docs-audit": [["a"], "model"]}):
        assert audits_of({**plain, flow3.REPO_SET: odd})["Docs audit"] == [], "a hand-edited copy costs nothing"


def test_the_team_page_says_which_keys_are_the_repos_after_the_clock(world, client, monkeypatch) -> None:  # noqa: F811
    _tmp, fleet = world
    plain = fleet.handle
    audit = {"model": "opus", "every": "6 hours", "now": {}}
    audits = [
        {**audit, "name": "Docs audit", "next": "in 4h", "set_by_repo": ["touching", "fixes"]},
        {**audit, "name": "Tests audit", "next": "in 5h", "set_by_repo": []},
    ]

    def handle(method: str, params: Any) -> Any:
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show(audits=audits)
        if method == "tools":
            return _switched_tools()
        if method == "team_switch_preview":
            return {"team": "solo", "choices": [{"name": "build", "current": True}], "records": []}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    docs, tests = client.get("/teams/solo").text.split('class="teambrow kind-audit"')[1:]
    assert 'in 4h</span> · <span class="auditset">touching, fixes set in .shiftlead.yml</span>' in docs
    assert "auditset" not in tests


def test_copys_help_says_a_repo_sets_a_builtins_audits_without_one() -> None:
    want = (
        "Makes a flow of your own from the one shown, which is how a built-in's stages are changed. A repo can set "
        "what a built-in's audits read, fix and measure in its .shiftlead.yml, with no copy. Nothing is written until "
        "you press Save."
    )
    assert help_mod.BY_KEY["flows-copy"].text == want
