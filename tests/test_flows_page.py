"""The Flows page's read, check and routes (design §4.9c *The Flows page*, §4.5a, TD-2054)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
import yaml

from shiftlead import flow3, flow_save, flowdefs
from shiftlead.ui import app as app_mod

pytestmark = pytest.mark.unit

FLOW = {
    "format": 3,
    "name": "mine",
    "stages": [
        {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "review"},
        {
            "name": "Review",
            "does": "review",
            "model": "sonnet",
            "ship": {"to": "merge", "refused": {"to": "build", "limit": 3}},
            "changes-wanted": {"to": "build", "limit": 3},
        },
    ],
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(flow3, "model_families", lambda: ("opus", "sonnet", "fable"))
    return tmp_path


def test_the_text_the_check_returns_saves_and_passes_the_files_check(home):
    got = flow_save.checked("mine", FLOW)
    assert got["problems"] == []
    assert yaml.safe_load(got["text"]) == FLOW
    assert "ship: {to: merge, refused: {to: build, limit: 3}}" in got["text"]
    flow_save.save("mine", got["text"])
    assert flow3.check_file(home / "flows" / "mine" / "flow.yml").usable


def test_a_flow_that_fails_is_refused_with_the_checks_words(home):
    doc = json.loads(json.dumps(FLOW))
    doc["stages"][1]["changes-wanted"] = "build"
    doc["stages"][0]["work-pushed"] = "review"
    doc["stages"][1]["ship"] = "build"
    got = flow_save.checked("mine", doc)
    assert any("no limit" in p for p in got["problems"])
    with pytest.raises(flow_save.FlowError, match="no limit"):
        flow_save.save("mine", got["text"])


@pytest.mark.parametrize("name", ["build-review", "../out", ""])
def test_a_builtin_or_bad_name_is_a_problem_before_save(home, name):
    assert flow_save.checked(name, {**FLOW, "name": name})["problems"]


def test_a_new_flow_on_a_taken_name_is_a_problem_and_its_own_version_is_not(home):
    got = flow_save.save("mine", flow_save.checked("mine", FLOW)["text"])
    assert any("already exists" in p for p in flow_save.checked("mine", FLOW)["problems"])
    assert flow_save.checked("mine", FLOW, got["version"])["problems"] == []


def test_the_listing_marks_builtins_own_and_a_first_shape_flow_read_only(home):
    flow_save.save("mine", flow_save.checked("mine", FLOW)["text"])
    old = home / "flows" / "older"
    old.mkdir()
    (old / "flow.yml").write_text("stages:\n- name: build\n  role: grinder\n")
    got = flow_save.listing([])
    rows = {r["name"]: r for r in got["flows"]}
    assert [r["name"] for r in got["flows"] if r["place"] == "builtin"] == list(flow3.BUILTIN)
    assert all(rows[n]["doc"] for n in flow3.BUILTIN)
    assert rows["mine"]["place"] == "own" and rows["mine"]["version"] and rows["mine"]["doc"]["name"] == "mine"
    assert rows["older"]["doc"] is None
    assert got["models"] == ["opus", "sonnet", "fable"]
    assert [b["name"] for b in got["briefs"]["audit"]] == ["docs", "tests", "code", "waste"]


def test_a_repos_flow_is_listed_as_the_repos(home, tmp_path):
    repo = tmp_path / "repo"
    d = repo / ".shiftlead" / "flows" / "theirs"
    d.mkdir(parents=True)
    (d / "flow.yml").write_text(flow_save.render({**FLOW, "name": "theirs"}))
    row = next(r for r in flow_save.listing([repo])["flows"] if r["name"] == "theirs")
    assert row["place"] == "repo" and row["repo"] == "repo" and "version" not in row


def test_a_saved_format3_flow_cannot_be_run_by_a_team_before_the_cut_over(home):
    flow_save.save("mine", flow_save.checked("mine", FLOW)["text"])
    flow = flowdefs.find("mine")
    assert flow is not None and any("no team runs until the cut-over" in p for p in flow.problems)


def test_the_flows_reads_are_the_homes():
    from sessionorc import modes

    assert {"flows", "flow_check"} <= modes.HOME_READS


def test_the_page_carries_its_read_and_the_rail_marks_it(home, monkeypatch):
    from fastapi.testclient import TestClient

    seen = {}

    async def call(method, **params):
        seen[method] = params
        if method == "flows":
            return flow_save.listing([])
        return {"name": "mine", "version": "v2", "moved": 0} if method == "flow_save" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        text = c.get("/flows").text
        c.post("/api/flows/save", json={"name": "mine", "text": "t", "version": "v1", "renames": {"a": "b"}})
    assert '<a href="/flows" class="on"' in text and "/static/flows.js" in text
    data = json.loads(re.search(r'id="flowsdata">(.*?)</script>', text, re.S).group(1))
    assert [r["name"] for r in data["flows"]] == list(flow3.BUILTIN)
    assert seen["flow_save"] == {"name": "mine", "text": "t", "version": "v1", "renames": {"a": "b"}, "delete": False}


def test_the_page_keeps_off_the_session_press_handler():
    """`app.js` posts every `data-act` press on any page to `/api/sessions/<id>/<act>`, so this page's controls carry
    an attribute of their own: a press here must never reach a session's action."""
    js = (app_mod.Path(app_mod.__file__).parent / "static" / "flows.js").read_text(encoding="utf-8")
    assert "data-act" not in js and "data-fl=" in js


# `flows.js` run as itself under node over a small fake DOM, its check answered as the host agent would: what a person
# does across several presses, which no read of the page's server half can reach.
FLOWS_DRIVE = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
const row = (name, doc) => ({ name, place: "own", version: "v1", text: `saved ${name}`, problems: [], info: [], doc });
const stage = (name, does, to) => ({ name, does, model: "opus", ...(does === "build" ? { takes: "any", "work-pushed": to } : { ship: to }) });
const mine = () => ({ format: 3, stages: [stage("Build", "build", "review"), stage("Review", "review", "merge")] });
el("flowsdata").textContent = JSON.stringify({ flows: [row("one", { name: "one", ...mine() }), row("two", { name: "two", ...mine() })], models: ["opus"], briefs: {} });
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };  // helps.js (TD-3298): the page's sentences by key
const posts = [];
let held = null;
global.fetch = async (path, o) => {
  const body = JSON.parse(o.body);
  posts.push([path, body]);
  if (held && path === "/api/flows/check") await held;
  const cap = body.doc && body.doc["max-moves"];
  const reply = path === "/api/flows/check" ? { problems: cap === 1 ? ["the cap is too low"] : [], info: [], text: `text cap ${cap}` } : { version: "v2" };
  return { ok: true, json: async () => reply };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const page = el("flowspage"), main = el("flmain"), list = el("fllist");
const settle = () => new Promise((r) => setTimeout(r, 260));
const press = (dataset) => page.on.click({ target: { closest: (q) => (q === "[data-fl]" ? { dataset, tagName: "BUTTON" } : null), tagName: "BUTTON" } });
const change = (dataset, value) => page.on.change({ target: { closest: () => ({ dataset, value, tagName: "INPUT" }) } });
const pick = (name) => press({ fl: "pick", id: `own//${name}` });
const saveOff = () => /id="flsave"[^>]* disabled/.test(main.innerHTML);
const out = {};
(async () => {
  await settle();
  // an edit, away and back: Save waits on a check of the edit, and writes what that check returned
  change({ fl: "maxm" }, "9"); await settle();
  pick("two"); await settle();
  let open; held = new Promise((r) => { open = r; });
  pick("one");
  out.save_off_on_return = saveOff();
  await settle();
  out.save_off_while_asked = saveOff();
  open(); held = null; await settle();
  out.save_on_after = !saveOff();
  press({ fl: "save" }); await settle();
  out.saved = posts.filter((p) => p[0] === "/api/flows/save").map((p) => p[1].text);
  // a failing edit, away and back: Save stays off, and the list's dot follows the check
  change({ fl: "maxm" }, "1"); await settle();
  out.dot = list.innerHTML.includes('class="dot"');
  pick("two"); await settle(); pick("one"); await settle();
  out.save_off_failing = saveOff();
  change({ fl: "maxm" }, "9"); await settle();
  out.dot_gone = !list.innerHTML.includes('class="dot"');
  // a rename onto another stage's name changes nothing, and says why
  change({ fl: "sname", si: "0" }, "Review"); await settle();
  out.renamed = main.innerHTML.includes('id="sn-0"') && main.innerHTML.includes('value="Build"');
  out.said = el("flowsaid").textContent;
  press({ fl: "tab", k: "file" });
  press({ fl: "tab", k: "stages" });
  // a walk ends with any edit: its stage may be the one removed
  press({ fl: "tab", k: "walk" });
  press({ fl: "wstart", k: "other" });
  press({ fl: "wout", o: "work-pushed" });
  press({ fl: "tab", k: "stages" });
  press({ fl: "delstage", si: "1" }); await settle();
  press({ fl: "tab", k: "walk" });
  out.walk_fresh = main.innerHTML.includes("Pick a kind of entry");
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""  # noqa: E501


def test_the_page_across_presses_saves_what_it_shows_and_keeps_a_flows_wiring(tmp_path):
    """§4.9c *The Flows page* (**Save** disabled while the check fails, *The file* as it will be saved);
    §4.5a *a stage*, *Walk an entry* and the list's dot, each driven through the page's own
    handlers (review of #4367)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "drive.js"
    probe.write_text(FLOWS_DRIVE, encoding="utf-8")
    js = app_mod.Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run([node, str(probe), str(js)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["save_off_on_return"] and got["save_off_while_asked"] and got["save_on_after"]
    assert got["saved"] == ["text cap 9"]
    assert got["dot"] and got["save_off_failing"] and got["dot_gone"]
    assert got["renamed"] and "another stage or audit has this name" in got["said"]
    assert got["walk_fresh"]


# `flows.js` drawn under node from a read whose `in_use` the test sets: the head's tag, as the person sees it.
FLOWS_TAG = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
const doc = { format: 3, name: "one", stages: [{ name: "Build", does: "build", model: "opus", takes: "any", "work-pushed": "merge" }] };
el("flowsdata").textContent = JSON.stringify({ in_use: process.argv[3] === "1", flows: [{ name: "one", place: "own", version: "v1", text: "t", problems: [], info: [], doc }], models: ["opus"], briefs: {} });
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };  // helps.js (TD-3298): the page's sentences by key
global.fetch = async () => ({ ok: true, json: async () => ({ problems: [], info: [], text: "t" }) });
eval(fs.readFileSync(process.argv[2], "utf8"));
setTimeout(() => console.log((el("flmain").innerHTML.match(/class="fltag">([^<]*)</) || [])[1]), 260);
"""  # noqa: E501


@pytest.mark.first_shape
def test_before_the_cut_over_the_pages_read_says_the_format3_flows_are_not_in_use(home):
    """TD-2467: the Flows page tags a built-in and the person's own *not yet in use* only before the cut-over (§4.9c
    *The Flows page*)."""
    assert flow_save.listing([])["in_use"] is False


def test_the_pages_read_says_whether_the_format3_flows_are_in_use(home, tmp_path):
    """TD-2467: the read carries the marker's reading, and the head's tag follows it (§4.9c *The Flows page*)."""
    (home / "settings.yml").write_text("cut_over: '2026-11-29'\n")
    assert flow_save.listing([])["in_use"] is True
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the tag is drawn in JavaScript, and nothing else runs it")
    probe = tmp_path / "tag.js"
    probe.write_text(FLOWS_TAG, encoding="utf-8")
    js = app_mod.Path(app_mod.__file__).parent / "static" / "flows.js"
    tags = {}
    for used in ("0", "1"):
        run = subprocess.run([node, str(probe), str(js), used], capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, run.stderr
        tags[used] = run.stdout.strip()
    assert tags == {"0": "yours · not yet in use", "1": "yours"}


# `flows.js` drawn under node from the home's own read: how the page draws a flow (design §4.5 screen 16, TD-2901).
FLOWS_LOOK = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
el("flowsdata").textContent = fs.readFileSync(process.argv[3], "utf8");
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };  // helps.js (TD-3298): the page's sentences by key
global.fetch = async (path, o) => ({ ok: true, json: async () => ({ problems: [], info: [], text: "format: 3\nname: x\n" }) });
eval(fs.readFileSync(process.argv[2], "utf8"));
const page = el("flowspage"), main = el("flmain"), list = el("fllist");
const press = (dataset) => page.on.click({ target: { closest: (q) => (q === "[data-fl]" ? { dataset, tagName: "BUTTON" } : null), tagName: "BUTTON" } });
const change = (dataset, value) => page.on.change({ target: { closest: () => ({ dataset, value, tagName: "INPUT" }) } });
const text = (h) => h.replace(/<[^>]+>/g, " ").replace(/&amp;/g, "&").replace(/&#39;/g, "'").replace(/\s+/g, " ").trim();
const out = { flows: {} };
const rows = JSON.parse(el("flowsdata").textContent).flows;
(async () => {
  for (const r of rows) {
    press({ fl: "pick", id: `${r.place}/${r.repo || ""}/${r.name}` });
    const h = main.innerHTML;
    const path = h.slice(h.indexOf('class="flpath"'), h.indexOf('class="fllegend"'));
    out.flows[r.name] = {
      lines: path.split('class="flline"').slice(1).map((l) => ({
        head: text((/<div class="note">(.*?)<\/div>/.exec(l) || [])[1] || ""),
        stops: [...l.matchAll(/<li class="flstop k-[a-z]+[^"]*">\s*<b>(.*?)<\/b>/g)].map((m) => text(m[1])),
        end: text((/<li class="flstop flend [a-z]+[^"]*"><b>(.*?)<\/b>/.exec(l) || [])[1] || "") || null,
      })),
      head: text(h.slice(0, h.indexOf('class="flband'))),
      band_after_head: h.indexOf('class="flband') < h.indexOf('class="fltabs"') && h.indexOf('class="flband') > h.indexOf('class="flhead"'),
      legend_kinds: (h.match(/class="fllegend"[\s\S]*?<\/div><\/div>/) || [""])[0].split("<b>").length - 1,
      descriptions: (h.match(/reads the pushed work, whatever it holds/g) || []).length,
      takes: (h.match(/▸ takes /g) || []).length,
      only: (h.match(/runs only when the work touches protected files/g) || []).length,
      rows: [...h.matchAll(/<div class="flerow[^"]*"><span class="oc">([^<]*)<\/span>.*?<span class="to">(.*?)<\/span><\/div>/g)].map((m) => [m[1], text(m[2])]),
      quiet: (h.match(/class="flerow quiet"/g) || []).length,
      list: text(list.innerHTML),
    };
  }
  // a copy is the person's, *not saved yet* until it is saved
  press({ fl: "pick", id: "builtin//build-review" });
  press({ fl: "copy" });
  await new Promise((r) => setTimeout(r, 260)); // the check of the copy answers
  out.copy_tag = (/class="fltag unsaved">([^<]*)</.exec(main.innerHTML) || [])[1];
  out.edit_limit = /up to <input[^>]*data-fl="limit"[^>]*> (times, then you|times \(no limit\))/.test(main.innerHTML);
  press({ fl: "tab", k: "file" });
  out.file = /class="flfilehead mono">flows\/build-review-copy\/flow.yml</.test(main.innerHTML) && main.innerHTML.includes('<span class="flk">format</span>:');
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""  # noqa: E501


def test_the_page_draws_a_flow_as_screen_16_says(home, tmp_path):
    """§4.5 screen 16 *Flows* (TD-2901): the path above the stages is `flow3.route_lines`' derivation, each line ending
    in *merged*, *you* or a stage already on it; *Does it flow?* a band under the head, which keeps the total cap; each
    kind's description said once; *Takes* only on a way in, *Runs* only where it is not every time; a Next says its
    direction and names the stage; a limit reads *up to n times, then you*; `other` a quiet row; the list's strips; a
    copy *not saved yet*; *The file* names its path and tints its keys."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page is drawn in JavaScript, and nothing else runs it")
    read = tmp_path / "read.json"
    read.write_text(json.dumps(flow_save.listing([])), encoding="utf-8")
    probe = tmp_path / "look.js"
    probe.write_text(FLOWS_LOOK, encoding="utf-8")
    js = app_mod.Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run([node, str(probe), str(js), str(read)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    builtins = {r["name"]: r for r in flow_save.listing([])["flows"] if r["place"] == "builtin"}
    assert set(builtins) <= set(got["flows"])
    for name, row in builtins.items():
        drawn, stages = got["flows"][name], row["doc"]["stages"]
        names = {flow3.key_of(s["name"]): s["name"] for s in stages}
        want = []
        for line in flow3.route_lines(stages):
            end = {"merged": "merged", "you": "you", None: None}.get(line["end"], f"↩ {names.get(line['back_to'])}")
            want.append({"head": line["head"], "stops": [names[k] for k in line["stops"]], "end": end})
        assert [{**x, "stops": [s.split(" ", 1)[1] for s in x["stops"]]} for x in drawn["lines"]] == want, name
        assert drawn["band_after_head"], name
        assert "An entry comes to you after" in drawn["head"] and "It flows" in drawn["head"], name
        kinds = {s["does"] for s in stages}
        assert drawn["descriptions"] == (1 if "review" in kinds else 0), name
        assert drawn["takes"] == sum(1 for s in stages if s.get("takes")), name
        assert drawn["only"] == sum(1 for s in stages if s.get("only-when")), name
        assert drawn["quiet"] == len(stages), name
    assert "7 stages, 4 audits" in got["flows"]["design-wise"]["list"]
    assert "1 stage" in got["flows"]["build"]["list"]
    rows = dict(tuple(r) for r in got["flows"]["design-wise"]["rows"][:3])
    assert rows["work pushed"] == "↓ First read"
    assert rows["other"] == "→ you"
    review = got["flows"]["build-review"]["rows"]
    assert ["changes wanted", "↑ Build up to 3 times, then you"] in review
    assert ["ship", "⊣ merge it if the merge is refused: ↑ Build up to 3 times, then you"] in review
    assert got["copy_tag"] == "yours · not saved yet"
    assert got["edit_limit"] and got["file"]


FLOWS_NEVER = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
const doc = { format: 3, name: "one", stages: [{ name: "Build", does: "build", model: "opus", takes: "any", "work-pushed": "merge" }],
  audits: [{ name: "Docs audit", model: "opus", every: "never", brief: "docs" }] };
const repo_sets = [{ repo: "r", sets: { "docs-audit": { every: "180 days", touching: null } } }, { repo: "s", sets: { "docs-audit": { every: "never" } } }];
el("flowsdata").textContent = JSON.stringify({ in_use: true, flows: [{ name: "one", place: "builtin", version: "v1", text: "t", problems: [], info: [], doc, repo_sets }], models: ["opus"], briefs: {} });
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };
global.fetch = async () => ({ ok: true, json: async () => ({ problems: [], info: [], text: "t" }) });
eval(fs.readFileSync(process.argv[2], "utf8"));
setTimeout(() => console.log(el("flmain").innerHTML), 260);
"""  # noqa: E501


def test_the_page_draws_an_audit_turned_off_and_a_repos_every(tmp_path):
    """TD-3644 (§4.5a *Flows page: Audits*): `never` with no number, and a repo's `every:` among the keys it sets."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the row is drawn in JavaScript, and nothing else runs it")
    probe = tmp_path / "never.js"
    probe.write_text(FLOWS_NEVER, encoding="utf-8")
    js = app_mod.Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run([node, str(probe), str(js)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    html = run.stdout
    assert '<span class="flon"><b>never</b></span>' in html
    assert "<b>r</b> sets, in its .shiftlead.yml: every 180 days · touching taken off" in html
    assert "<b>s</b> sets, in its .shiftlead.yml: never starts" in html


# The unit picker of an audit in a copy, driven through the page's own `change` handler: what each pick has checked.
FLOWS_UNIT = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
const doc = { format: 3, name: "one", stages: [{ name: "Build", does: "build", model: "opus", takes: "any", "work-pushed": "merge" }],
  audits: [{ name: "Docs audit", model: "opus", every: "10 merged-pull-requests", touching: ["src/**"], brief: "docs" }] };
el("flowsdata").textContent = JSON.stringify({ in_use: true, flows: [{ name: "one", place: "own", version: "v1", text: "t", problems: [], info: [], doc }], models: ["opus"], briefs: {} });
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };
let checked;
global.fetch = async (path, o) => {
  if (path === "/api/flows/check") checked = JSON.parse(o.body).doc.audits[0];
  return { ok: true, json: async () => ({ problems: [], info: [], text: "t" }) };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const settle = () => new Promise((r) => setTimeout(r, 260));
const pick = async (unit) => {
  el("flowspage").on.change({ target: { closest: () => ({ dataset: { fl: "unit", ai: "0" }, value: unit, tagName: "SELECT" }) } });
  await settle();
  return [checked.every, checked.touching || null];
};
(async () => {
  await settle();
  const out = [await pick("never"), await pick("merged-pull-requests"), await pick("never"), await pick("days")];
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""  # noqa: E501


def test_the_pages_unit_pick_writes_never_and_keeps_touching_and_a_time_clock_drops_it(tmp_path):
    """TD-3644 (§4.5a *Flows page: Audits*): *never* is written whole and keeps `touching:`; hours or days take it
    off, as rule 10 asks."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "unit.js"
    probe.write_text(FLOWS_UNIT, encoding="utf-8")
    js = app_mod.Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run([node, str(probe), str(js)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got[0] == ["never", ["src/**"]] and got[2] == ["never", ["src/**"]]
    assert got[1] == ["1 merged-pull-requests", ["src/**"]]
    assert got[3][1] is None and got[3][0].endswith(" days")


# Picking a standard brief on an audit, driven through the page's own `change` handler: what the check is then given.
BRIEF_PICKS = r"""const pick = async (brief) => {
  const target = { dataset: { fl: "bpick", at: "a0" }, value: brief, tagName: "SELECT" };
  el("flowspage").on.change({ target: { closest: () => target } });
  await settle();
  return checked;
};
(async () => {
  await settle();
  const out = [];
  for (const b of process.argv.slice(3)) out.push(await pick(b));
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""
FLOWS_BRIEF = FLOWS_UNIT.split("const pick =")[0] + BRIEF_PICKS


@pytest.mark.parametrize(
    ("every", "kept"),
    [("10 merged-pull-requests", "60 days"), ("7 days", "7 days"), ("never", "never")],
)
def test_picking_the_waste_brief_writes_a_list_that_passes_and_another_standard_brief_drops_it(tmp_path, every, kept):
    """TD-3646 (§4.5a *Flows page: Audits*): `list: 5`, *60 days* where the unit was merged pull requests, and the keys
    rule 10 refuses beside `list:` taken off; a brief of the person's own leaves `list:`."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    audit = json.dumps(
        {
            "name": "Docs audit",
            "model": "opus",
            "every": every,
            "touching": ["src/**"],
            "batch": {"by": "cause", "max": 5},
            "fixes": {"paths": ["docs/**"], "to": "Review"},
            "coverage": {"tools": []},
            "brief": "docs",
        }
    )
    briefs = '{ audit: [{ name: "waste", source: "standard" }, { name: "code", source: "standard" }] }'
    script = re.sub(r"audits: \[\{.*?\}\] \};", lambda _: f"audits: [{audit}] }};", FLOWS_BRIEF)
    script = script.replace("briefs: {}", f"briefs: {briefs}")
    probe = tmp_path / "brief.js"
    probe.write_text(script, encoding="utf-8")
    js = app_mod.Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run(
        [node, str(probe), str(js), "waste", "mine", "code"], capture_output=True, text=True, timeout=30
    )
    assert run.returncode == 0, run.stderr
    waste, own, code = json.loads(run.stdout)
    assert waste == {"name": "Docs audit", "model": "opus", "every": kept, "list": 5, "brief": "waste"}
    bad: list[str] = []
    flow3._audits([waste], ("opus",), "package", None, flow3._read, bad)
    assert bad == []
    assert own["list"] == 5 and own["brief"] == "mine"
    assert "list" not in code and code["brief"] == "code"
