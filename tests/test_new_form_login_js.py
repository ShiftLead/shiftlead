"""TD-2293, design §4.5a New session **the form** and §4.9e *A session the person starts*: the browser half of the
**Login** pick (`AO.newSession` in `src/shiftlead/ui/static/app.js`: `applyLogin`, `applyShell`, `lockLine`,
`loadLine`), run as itself under node against a stub of the form. On another host the home reads no node's logins
(§4.9e *Not here*), so the pick's logins give way to *a login typed below*, shown and required; back on this host
they come back; a shell takes no Model; and under a member line the pick, the typed field and Model are locked, the
line's fill keeping the pick's value."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"

PROBE = r"""
const fs = require("fs");
const noop = () => {};
const tick = () => new Promise((r) => setImmediate(r));
const opts = (html) => [...html.matchAll(/<option value="([^"]*)"[^>]*>/g)].map((m) => opt(m[1]));
function el(props) {
  const on = {};
  const e = Object.assign({
    on, value: "", checked: false, hidden: false, disabled: false, readOnly: false, required: false,
    dataset: {}, style: {}, textContent: "", title: "", placeholder: "",
    classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
    addEventListener: (k, f) => { (on[k] = on[k] || []).push(f); },
    dispatchEvent: (ev) => { for (const f of on[ev.type] || []) f(ev); },
    querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    focus: noop, remove: noop, appendChild: noop, insertBefore: noop, insertAdjacentHTML: noop,
  }, props || {});
  if (!e.parentElement) e.parentElement = { hidden: false };
  if (e.innerHTML === undefined) e.innerHTML = "";
  return e;
}
function opt(value, dataset) { return { value, dataset: dataset || {}, hidden: false, disabled: false, remove: noop }; }
function select(options, index) {
  const s = el();
  let list = options, at = index === undefined ? 0 : index;
  Object.defineProperties(s, {
    options: { get: () => list },
    selectedIndex: { get: () => at, set: (i) => { at = i; } },
    selectedOptions: { get: () => (at >= 0 && list[at] ? [list[at]] : []) },
    value: { get: () => (at >= 0 && list[at] ? list[at].value : ""),
      set: (v) => { at = list.findIndex((o) => o.value === v); } },
    innerHTML: { get: () => "", set: (html) => { list = opts(html); at = list.length ? 0 : -1; } },
  });
  s.own = (o) => Object.defineProperty(o, "selected", { set: () => { at = list.indexOf(o); } });
  list.forEach(s.own);
  s.appendChild = (o) => { o.hidden = !!o.hidden; o.disabled = !!o.disabled; list.push(o); };
  return s;
}
const login = select([
  opt("claude-code:first", { host: "home", models: "opus,sonnet" }),
  opt("claude-code:second", { host: "home", models: "haiku", own: "its own setup" }),
  Object.assign(opt("", { typed: "1" }), { hidden: true }),
  opt("shell", { adapter: "shell" }),
  Object.assign(opt("claude-code:first", { host: "node-b", models: "haiku" }), { hidden: true, disabled: true }),
], 0);
const typedField = { hidden: true };
const typedIn = el({ parentElement: typedField, disabled: true });
const model = el(), models = el();
const host = select([opt("home"), opt("node-a"), opt("node-b")], 0);
const role = select([opt("", { interactive: "1" }), opt("worker")], 0);
const lines = JSON.stringify([{ role: "worker", line: "w" }]);
const team = select([opt(""), opt("t", { lines, dirs: '["/r"]', roles: "worker" })], 0);
const repo = select([opt("/r", { name: "r" }), opt("", { other: "1" })], 0);
const linePick = select([], -1);
if (process.argv[3] === "team") {
  const logins = '["claude-code:gone", "claude-code:second"]';
  team.options[1].dataset = { dirs: '["/r"]', roles: "", logins, host: "home" };
  // node-b holds `claude-code:other` too, its team's first; node-c holds that one alone
  for (const h of ["node-b", "node-c"]) {
    const o = Object.assign(opt("claude-code:other", { host: h }), { hidden: true, disabled: true });
    login.options.push(login.own(o));
  }
  host.options.push(opt("node-c"));
  const theirs = '["claude-code:other", "claude-code:first"]';
  team.options.push(opt("n", { dirs: "[]", roles: "", logins: theirs, host: "node-b" }));
  team.options.push(opt("none-held", { dirs: "[]", roles: "", logins: '["grok:x"]', host: "home" }));
  team.options.push(opt("c", { dirs: "[]", roles: "", logins: theirs, host: "node-c" }));
  if (process.argv[4] === "kept") { login.dataset.kept = "1"; team.selectedIndex = 1; }
  if (process.argv[4] === "start") { login.dataset.open = "claude-code:second"; login.selectedIndex = 1; }
}
const own = el({ hidden: true });
const els = {
  "#loginown": own,
  "#login": login, "#logintyped": typedIn, "#model": model, "#loginmodels": models, "#host": host, "#role": role,
  "#team": team, "#repo": repo, "#linepick": linePick, "[name=unattended]": el(), "#memberfield": el(),
  "[name=line]": el(), "#keep": el(), "form[action='/new'] [name=dir]": el({ value: "/r" }),
};
const absent = new Set(["#profile", "form[data-prefilled]", "#rolemode", "#whenfields"]);
const made = {};
const document = {
  documentElement: el(), body: el(), addEventListener: noop, createElement: () => el(),
  querySelector: (sel) => (absent.has(sel) ? null : els[sel] || (made[sel] = made[sel] || el())),
  querySelectorAll: () => [],
};
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/new", protocol: "http:", host: "x", search: "" };
global.Event = class { constructor(t) { this.type = t; } };
global.CSS = { escape: (s) => s };
const worker = { name: "worker", lane: [], controllers: [], grants: [], prompts: [], source: "built-in" };
const answers = {
  "/api/team_line": { name: "w-1", profile: "not-a-pick", lane: [], prompt: "", grants: [] },
  "/api/roles": { roles: [worker], controllers: [] },
  "/api/repos": { repos: [{ path: "/r", name: "r" }], host: "home" },
};
global.fetch = async (url) => {
  const path = String(url).split("?")[0];
  return { ok: true, json: async () => answers[path] || { repos: [], roles: [], controllers: [], worktrees: [] } };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const read = () => ({
  value: login.value, at: login.selectedIndex, node_b: login.options[4].hidden, disabled: login.disabled,
  here: login.options.filter((o) => o.dataset.host === "home").map((o) => [o.hidden, o.disabled]),
  typed_option_hidden: login.options[2].hidden,
  typed: { shown: !typedField.hidden, disabled: typedIn.disabled, required: typedIn.required },
  model_disabled: model.disabled, models: models.innerHTML, own: own.hidden ? "" : own.textContent,
});
async function pick(sel, i) {
  sel.selectedIndex = i; sel.dispatchEvent(new Event("change"));
  for (let k = 0; k < 6; k++) await tick();
  return read();
}
async function runTeam() {
  const out = {};
  AO.newSession(); for (let k = 0; k < 6; k++) await tick();
  out.load = read();
  out.team = await pick(team, 1);
  out.none = await pick(team, 0);
  out.none_held = await pick(team, 3);
  out.node = await pick(team, 2);
  out.team_again = await pick(team, 1);
  out.by_hand = await pick(login, 0);
  out.by_hand_then_none = await pick(team, 0);
  out.by_hand_then_team = await pick(team, 1);
  out.by_hand_then_node = await pick(team, 2);
  out.then_team = await pick(team, 1);
  out.then_lacking = await pick(team, 4);
  out.then_back = await pick(team, 1);
  console.log(JSON.stringify(out));
}
async function run() {
  const out = {};
  AO.newSession();
  await tick(); await tick();
  out.here = read();
  host.selectedIndex = 1; host.dispatchEvent(new Event("change")); await tick(); await tick();
  out.away = read();
  host.selectedIndex = 2; host.dispatchEvent(new Event("change")); await tick(); await tick();
  out.reported = read();
  host.selectedIndex = 0; host.dispatchEvent(new Event("change")); await tick(); await tick();
  out.back = read();
  login.value = "shell"; login.dispatchEvent(new Event("change")); await tick();
  out.shell = read();
  login.value = "claude-code:second"; login.dispatchEvent(new Event("change")); await tick();
  out.second = read();
  team.selectedIndex = 1; role.value = "worker"; role.dispatchEvent(new Event("change"));
  for (let i = 0; i < 6; i++) await tick();
  out.member = read();
  host.selectedIndex = 1; host.dispatchEvent(new Event("change")); for (let i = 0; i < 6; i++) await tick();
  out.member_away = read();
  console.log(JSON.stringify(out));
}
(process.argv[3] === "team" ? runTeam() : run()).catch((e) => { console.error(e); process.exit(1); });
"""


def _run(tmp_path: Path, *mode: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the pick's wiring is JavaScript, and nothing else runs it")
    script = tmp_path / "login_pick_probe.js"
    script.write_text(PROBE)
    out = subprocess.run([node, str(script), str(APP), *mode], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.unit
def test_the_login_pick_follows_the_host_the_shell_and_a_member_line(tmp_path):
    got = _run(tmp_path)
    # this host: its logins offered, the first picked, the typed field hidden and not required
    assert got["here"]["here"] == [[False, False], [False, False]] and got["here"]["value"] == "claude-code:first"
    assert got["here"]["typed_option_hidden"] is True
    assert got["here"]["typed"] == {"shown": False, "disabled": True, "required": False}
    assert got["here"]["models"] == '<option value="opus"><option value="sonnet">'
    # another host: this host's logins hidden and disabled, *a login typed below* picked, shown and required
    assert got["away"]["here"] == [[True, True], [True, True]]
    assert got["away"]["value"] == "" and got["away"]["typed_option_hidden"] is False
    assert got["away"]["typed"] == {"shown": True, "disabled": False, "required": True}
    # a node whose report the home holds: its own logins listed, its login picked over this host's of the same key
    assert got["reported"]["here"] == [[True, True], [True, True]] and got["reported"]["node_b"] is False
    assert (got["reported"]["value"], got["reported"]["at"]) == ("claude-code:first", 4)
    assert got["reported"]["models"] == '<option value="haiku">' and got["reported"]["typed_option_hidden"] is True
    assert got["reported"]["typed"] == {"shown": False, "disabled": True, "required": False}
    # this host again: its logins back, the first picked, the typed field hidden and not required
    assert got["back"]["here"] == [[False, False], [False, False]] and got["back"]["at"] == 0
    assert got["back"]["typed"] == {"shown": False, "disabled": True, "required": False}
    # a shell takes no Model; a login again offers its own models
    assert got["shell"]["model_disabled"] is True and got["shell"]["models"] == ""
    assert got["second"]["model_disabled"] is False and got["second"]["models"] == '<option value="haiku">'
    # under a member line: the pick, the typed field and Model locked, and the line's fill keeps the pick's value
    assert got["member"]["disabled"] is True and got["member"]["model_disabled"] is True
    assert got["member"]["typed"]["disabled"] is True
    assert got["member"]["value"] == "claude-code:second", "a member's login is its team's list's, never the line's"
    # …and on another host, *a login typed below* picked: the typed field shown but locked, so not required
    assert got["member_away"]["value"] == "" and got["member_away"]["disabled"] is True
    assert got["member_away"]["typed"] == {"shown": True, "disabled": True, "required": False}


@pytest.mark.unit
def test_the_login_pick_follows_the_team_until_a_login_is_picked_by_hand(tmp_path):
    """TD-3418 (§4.9e *A session the person starts*): the pick opens on the first login of the picked team's list that
    the picked host holds, and on the last used (the first choice) with no team or none held; a login picked by hand
    survives a change of team, and gives way only where the team's host does not hold it."""
    got = _run(tmp_path, "team")
    at = {k: (v["value"], v["at"]) for k, v in got.items()}
    first, second, node = ("claude-code:first", 0), ("claude-code:second", 1), ("claude-code:other", 5)
    assert at["load"] == first and at["team"] == second, "the team's first held login, past one not held"
    assert at["none"] == first and at["none_held"] == first
    assert at["node"] == node and at["team_again"] == second, "on the host the Team pick sets"
    assert at["by_hand"] == at["by_hand_then_none"] == at["by_hand_then_team"] == first
    assert at["by_hand_then_node"] == ("claude-code:first", 4), "the node holds it too: kept over its team's first"
    assert at["then_team"] == first, "and back on this host"
    assert at["then_lacking"] == ("claude-code:other", 6), "a host that does not hold it: its team's"
    assert at["then_back"] == second, "given up there, so the pick follows the team again"
    assert got["team"]["own"] == "its own setup" and got["load"]["own"] == "" == got["node"]["own"], "the note"


@pytest.mark.unit
def test_a_records_login_is_kept_over_its_teams(tmp_path):
    got = _run(tmp_path, "team", "kept")
    assert got["load"]["value"] == got["team"]["value"] == got["none"]["value"] == "claude-code:first"


@pytest.mark.unit
def test_start_sessions_landing_falls_back_to_the_login_it_names_and_not_the_first_choice(tmp_path):
    """`data-open`: where the team's list gives none, the last used of the tool the press starts (§4.9e)."""
    got = _run(tmp_path, "team", "start")
    assert got["load"]["at"] == got["none"]["at"] == got["none_held"]["at"] == 1
    assert got["node"]["value"] == "claude-code:other", "a team's own login still comes first"
