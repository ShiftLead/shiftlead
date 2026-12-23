"""A start under way is drawn on every page (design §4.4 *A press is an operation*, §4.5a *team groups* and *Queue
card*: **starting <name>…**; TD-3523).

A second page knows of a start only by what the home tells it: the operation's `about`, which the UI turns into
`starting` on each `op` event and on `GET /api/ops?running=1`, and which the page draws (`AO.drawStarts`, run under
node here)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from slow_home import SlowHome
from test_ui_org_plus import PROBE as DOM

from sessionorc.client import LocalClient
from shiftlead.ui import ops as opsmod
from shiftlead.ui.queue import started_on

APP = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"


async def test_a_second_page_reads_a_start_while_it_runs(agent, tmp_path, monkeypatch):
    where = tmp_path / "w"
    where.mkdir()
    async with LocalClient() as me:
        home = SlowHome(monkeypatch, also=((agent, "_start"),))
        call = asyncio.ensure_future(
            me.call(
                "create",
                name="td-7",
                dir=str(where),
                adapter="shell",
                argv=["bash", "--norc"],
                team="ao-grind",
                lane=["TD-7"],
                op="op-start",
                wait=0.15,
            )
        )
        try:
            assert (await asyncio.wait_for(asyncio.shield(call), 5))["state"] == "running"
            await home.reached()
            async with LocalClient() as other:  # the second tab: it made no press and knows no id
                (op,) = [o for o in (await other.call("ops"))["ops"] if o["state"] == "running"]
                assert not (await other.call("list")), "the record is not written yet: the line is all there is"
        finally:
            home.open()
    assert opsmod.told(op)["starting"] == {"name": "td-7", "team": "ao-grind", "repo": "w", "entry": "w#TD-007"}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("name", "lane", "ref"),
    [
        ("w", ["TD-12"], "TD-12"),
        ("td-12", [], "TD-12"),
        ("with-td-12-2", [], "TD-12"),
        ("entry-3", [], ""),
        ("w", ["security"], ""),
    ],
)
def test_the_entry_a_start_is_on(name, lane, ref):
    assert started_on(name, lane) == ref


@pytest.mark.unit
def test_only_a_starts_operation_says_what_is_starting():
    assert "starting" not in opsmod.told({"kind": "close", "about": {"name": "w"}})
    assert "starting" not in opsmod.told({"kind": "create"})
    got = opsmod.told({"kind": "create", "about": {"name": "", "team": "", "repo": "", "lane": []}})
    assert got["starting"] == {"name": "a session", "team": "", "repo": "", "entry": ""}


@pytest.mark.unit
def test_the_route_asks_for_every_running_start(monkeypatch):
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    about = {"name": "td-7", "team": "t", "repo": "/x/w", "lane": []}
    held = [
        {"id": "a", "kind": "create", "state": "running", "about": about},
        {"id": "b", "kind": "create", "state": "done", "about": about},
    ]

    async def call(m, **p):
        return {"ops": held, "started": "s0"} if m == "ops" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        (op,) = c.get("/api/ops", params={"running": 1}).json()["ops"]
    assert op["id"] == "a" and op["starting"]["entry"] == "w#TD-007"


# a page of one team group, its strip for no team, and one Queue card, as much of the DOM as `AO.drawStarts` reads
PROBE = r"""
const fs = require("fs");
const noop = () => {};
const tick = () => new Promise((r) => setImmediate(r));
let lines = [];
const line = () => ({ className: "", textContent: "", setAttribute: noop, at: "",
  remove() { lines = lines.filter((l) => l !== this); } });
const put = (at) => (el) => { el.at = at; lines.push(el); };
const section = (team, repo) => ({ dataset: { team, repo, key: team || "repo" },
  querySelector: () => ({}), insertBefore: put("group:" + (team || "none:" + repo)) });
const sections = [section("ao-grind", "w"), section("", "w")];
const box = { querySelectorAll: () => sections, prepend: put("top") };
const card = { dataset: { ids: "w#TD-007 w#TD-009" }, querySelector: () => ({ after: put("card") }) };
// a Repo page board's card has no header: its rows alone
const bcard = { dataset: { ids: "w#TD-007" },
  querySelector: (s) => (s === ".brows" ? { prepend: put("rows") } : null) };
let page = null, answer = [];
const el = () => ({ dataset: {}, style: {}, classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  addEventListener: noop, querySelector: () => null, querySelectorAll: () => [], setAttribute: noop });
global.document = {
  cookie: "", documentElement: el(), body: el(), addEventListener: noop, createElement: line,
  querySelector: (s) => (s === "#groups" ? box : s === "#repopage" ? page : null),
  querySelectorAll: (s) => (s === ".startline" ? lines.slice() : s === ".qcard[data-ids]" ? [card, bcard] : []),
  getElementById: () => null,
};
global.window = global; global.addEventListener = noop;
global.location = { pathname: "/", search: "", hash: "", protocol: "http:", host: "h", href: "http://h/" };
global.sessionStorage = { getItem: () => null, setItem: noop };
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false, addEventListener: noop });
global.setTimeout = () => 1; global.clearTimeout = noop; global.setInterval = noop;
global.fetch = async () => ({ ok: true, json: async () => ({ ops: answer }) });
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = global.AO;
const drawn = () => lines.map((l) => `${l.at}: ${l.textContent}`);
const start = (id, more) => ({ id, state: "running",
  starting: Object.assign({ name: "td-7", team: "ao-grind", repo: "w", entry: "w#TD-007" }, more) });
(async () => {
  const out = {};
  AO.opHeard(start("a")); out.heard = drawn();
  AO.opHeard({ id: "a", state: "done" }); out.done = drawn();
  AO.opHeard(start("a")); out.stale = drawn();  // told running after its end: drawn no more
  AO.opHeard(start("b", { name: "w", team: "", entry: "" })); out.noteam = drawn();
  AO.opHeard(start("c", { team: "gone", repo: "other", entry: "" })); out.elsewhere = drawn().length;
  page = { dataset: { repo: "w" } };
  AO.drawStarts(); out.repopage = drawn().length;
  // a load: the ask draws what runs, and drops what ended unheard
  page = null; answer = [start("d")];
  await AO.startsAsk(); await tick(); out.asked = drawn();
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.unit
def test_a_page_draws_the_start_in_its_group_and_on_its_card(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page's half is JavaScript, and nothing else runs it")
    script = tmp_path / "start_drawn_probe.js"
    script.write_text(PROBE)
    run = subprocess.run([node, str(script), str(APP)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["heard"] == ["group:ao-grind: starting td-7…", "card: starting td-7…", "rows: starting td-7…"]
    assert got["done"] == [] and got["stale"] == []
    assert got["noteam"] == ["group:none:w: starting w…"]
    assert got["elsewhere"] == 2 and got["repopage"] == 1, "a Repo page draws its own repo's alone"
    assert got["asked"] == ["group:ao-grind: starting td-7…", "card: starting td-7…", "rows: starting td-7…"]


# four team groups with summaries, under the fake DOM of the + card's test, whose `insertBefore` moves nodes
ORDER = r"""
El.prototype.replaceWith = function (n) { const p = this.parentElement; p.insertBefore(n, this); this.remove(); };
["count", "empty", "badges"].forEach((id) => body.appendChild(new El("div", { id })));
body.appendChild(new El("input", { id: "filter" })).value = "";
const groups = body.appendChild(new El("div", { id: "groups" }));
const gs = (teams) => teams.map((t) => ({ team: t, key: t, kind: "team", repo: "r", manager: "", ids: [], html: "",
  summary: `<div class="tsum" data-team="${t}"></div>` }));
const strip = { team: "", key: "strip:s", kind: "strip", repo: "s", manager: "", ids: [], html: "" };
const order = () => groups.children.map((c) => (c.classes.has("startline") ? "line" : c.dataset.key));
const start = (id, repo) => ({ id, state: "running", starting: { name: "w", team: "", repo, entry: "" } });
const out = {};
AO.orgGroupsEvent({ event: "groups", groups: gs(["a", "b", "c", "d"]) }, "");
AO.opHeard(start("x", "none")); out.top = order();
AO.orgGroupsEvent({ event: "groups", groups: gs(["a", "b", "c", "d"]) }, ""); out.again = order();
AO.opHeard({ id: "x", state: "done" }); out.done = order();
// the delta brings the start's own new strip
AO.opHeard(start("y", "s"));
AO.orgGroupsEvent({ event: "groups", groups: [...gs(["a", "b", "c", "d"]), strip] }, "");
out.strip = order();
out.lines = groups.querySelectorAll(".startline").map((l) => l.parentElement.dataset.key);
console.log(JSON.stringify(out));
"""


@pytest.mark.unit
def test_a_start_line_at_the_top_keeps_the_groups_order(tmp_path):
    """A redrawn summary re-marks its presses, which draws the start lines: never while the groups are being placed."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    script = tmp_path / "start_order_probe.js"
    script.write_text(DOM.split("// the page:")[0] + ORDER)
    run = subprocess.run([node, str(script), str(APP)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    teams = ["a", "b", "c", "d"]
    assert json.loads(run.stdout) == {
        "top": ["line", *teams],
        "again": ["line", *teams],
        "done": teams,
        "strip": [*teams, "strip:s"],
        "lines": ["strip:s"],
    }
