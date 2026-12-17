"""The last reserves leave Settings for the Tools page (design §4.2b *Kept reserves*, *A read says what its logins are
on*, §6 *The readers*, §4.5 screen 16 *What moves*, §4.5a *Tools page: Kept reserves*; TD-3208, built by TD-3214):
every switched `tools` read carries `held`, the `gate` reply's entries carry `on`, the Tools page draws a *Kept
reserves* row per account with a reserve and no gauge, why read from `on` alone, and **Clear** only where nothing is on
it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import park_ticks
from fixture_tools_tree import read as tree_read
from test_logins import _host, _Tool

from sessionorc import logins, paths, tools
from sessionorc import settings as settings_mod
from sessionorc.client import LocalClient

SALT = b"s" * 32


# -- `held`: what a read says its logins are on --------------------------------------------------------------------


@pytest.mark.unit
def test_a_switched_read_says_what_every_login_is_on_whatever_its_state_or_tool(monkeypatch, tmp_path):
    """A login signed out keeps its stored account, one with no account stored is on its own key, one whose tool is
    not found here (on no card) is in `held` all the same, and one this pass joined to an account is on that one."""
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    ident = {"match": "M", "plan": "Pro"}
    _host(monkeypatch, _Tool("t", tmp_path / "none", {a: (ident, True), b: (ident, True)}))
    data = logins.empty()
    data["logins"]["t:a"] = {"folder": a, "account": "t:paul"}
    data["logins"]["t:b"] = {"folder": b}  # joins t:paul this pass
    data["logins"]["t:out"] = {"folder": str(tmp_path / "out"), "account": "t:kept"}  # signed out
    data["logins"]["t:own"] = {"folder": str(tmp_path / "own")}  # signed out, no account stored
    data["logins"]["u:gone"] = {"folder": str(tmp_path / "gone"), "account": "u:far"}  # tool `u` not found here
    logins.save(data, "fixture", tmp_path)
    r = tools.read(SALT, env={}, home=tmp_path, memory=logins.Memory())
    assert r["held"] == {"t:a": "t:paul", "t:b": "t:paul", "t:out": "t:kept", "t:own": "t:own", "u:gone": "u:far"}
    names = {lg["name"] for c in r["tools"] for lg in c["logins"]}
    assert "gone" not in names  # the cards cannot say it: no card draws a login whose tool is not found
    again = tools.repoll(r, SALT, home=tmp_path, memory=logins.Memory())
    assert again["held"] == r["held"]  # a tools shell's poll says it too
    (tmp_path / "logins.yml").unlink()
    assert "held" not in tools.read(SALT, env={}, home=tmp_path) and "held" not in tools.repoll(r, SALT, tmp_path)


@pytest.mark.unit
def test_a_nodes_report_keeps_its_held_and_one_from_before_carries_none():
    from sessionorc.agent_nodetools import _clean

    read = {"tools": [], "not_ready": [], "held": {"claude-code:far": "claude-code:x", "bad": 3}}
    assert _clean(read)["held"] == {"claude-code:far": "claude-code:x"}
    assert "held" not in _clean({"tools": [], "not_ready": []})
    assert "held" not in _clean({"tools": [], "not_ready": [], "held": ["not", "a", "map"]})


# -- `on`: what the host agent says is on each account -------------------------------------------------------------


@pytest.mark.integration
async def test_the_gate_entry_says_what_is_on_each_account(agent):
    """`on: {logins, nodes, unsaid}` (§6 *The readers*): the home's logins from `logins.yml`, its own `held`; a node
    whose held report's `held` puts a login on the key, signed out or with no tool there, by that login; a node whose
    report is not held and that used the key, kept after its session ended, with none; a held report naming none on the
    key puts the node in nothing, whatever it spent; a report with no `held`, and a node not reported, are unsaid; a
    node not switched or too large is never unsaid; a node gone from `hosts.yml` is in nothing."""
    await park_ticks(agent)
    home = paths.home()
    data = logins.empty()
    data["logins"]["claude-code:paul"] = {"folder": "/x/paul"}  # its own key
    data["logins"]["claude-code:default"] = {"folder": "/x/default", "account": "claude-code:paul"}
    data["logins"]["claude-code:out"] = {"folder": "/x/out", "account": "claude-code:kept"}  # signed out, here
    data["logins"]["grok:g"] = {"folder": "/x/g", "account": "grok:far"}  # its tool is not found here
    logins.save(data, "fixture", home)
    (home / "hosts.yml").write_text("nodes: [alpha, beta, gamma, delta, eps, phi]\n")
    keys = ["claude-code:paul", "claude-code:kept", "grok:far", "claude-code:nodekey", "claude-code:spent"]
    keys += ["claude-code:other", "claude-code:ghost", "claude-code:none"]
    whole = settings_mod.load()
    whole["usage_gate"] = {k: {"week": 5} for k in keys}
    settings_mod.save(whole)

    def report(held=None):
        read = {"tools": [], "not_ready": [], "switched": True}
        return {"passed_at": "2026-12-14T00:00:00Z", "read": read | ({"held": held} if held is not None else {})}

    # alpha's signed-out login and its login with no tool there are both on nodekey; beta spent under `spent` once,
    # but its held report puts nothing on it; gamma's report predates `held`; delta has not reported, and a session
    # of it ran under `default` on `other` and has ended (its usage pair pruned); eps is not switched, phi too large
    agent._node_tools["alpha"] = report({"claude-code:far": "claude-code:nodekey", "grok:z": "claude-code:nodekey"})
    agent._node_tools["beta"] = report({"claude-code:b": "claude-code:paul"})
    agent._spend_named["beta"] = {"claude-code:spent": {"b"}}
    agent._node_tools["gamma"] = report()
    agent._usage_used.add(("delta", "claude-code:other"))
    assert ("delta", "default") not in agent._usage_remote_keys
    agent.links["eps"] = {"up": True, "since": None, "why": "linked", "switched": False}
    agent._node_tools["phi"] = {"passed_at": "2026-12-14T00:00:00Z", "too_large": True}
    agent._spend["claude-code:ghost"] = {"hosts": {"zed": {}}}  # zed left hosts.yml; the ledger keeps its name
    agent._spend_named["zed"] = {"claude-code:ghost": {"p"}}
    async with LocalClient() as person:
        got = (await person.call("gate"))["accounts"]
    on = {k: got[k]["on"] for k in keys}
    unsaid = ["delta", "gamma"]
    assert on["claude-code:paul"] == {"logins": ["claude-code:default", "claude-code:paul"], "nodes": [
        {"node": "beta", "logins": ["claude-code:b"]}], "unsaid": unsaid}  # fmt: skip
    assert on["claude-code:kept"] == {"logins": ["claude-code:out"], "nodes": [], "unsaid": unsaid}
    assert on["grok:far"]["logins"] == ["grok:g"]
    assert on["claude-code:nodekey"]["nodes"] == [{"node": "alpha", "logins": ["claude-code:far", "grok:z"]}]
    assert on["claude-code:spent"]["nodes"] == []  # beta's held report names none on it
    # the `default` collision: delta's session under `default` puts nothing in `logins`, and delta is on it
    assert on["claude-code:other"] == {"logins": [], "nodes": [{"node": "delta", "logins": []}], "unsaid": unsaid}
    assert on["claude-code:ghost"]["nodes"] == []  # zed is gone from hosts.yml
    assert on["claude-code:none"] == {"logins": [], "nodes": [], "unsaid": unsaid}
    (home / "logins.yml").unlink()  # before the switch: no `on`
    async with LocalClient() as person:
        assert all("on" not in e for e in (await person.call("gate"))["accounts"].values())


async def test_a_logins_file_that_does_not_parse_leaves_on_out_and_the_reads_answer(agent):
    """A `logins.yml` that does not parse is no reason for `gate` or `settings` to fail (§6 *The readers*): each entry
    leaves `on` out, and a *Kept reserves* row with no `on` withholds **Clear**."""
    await park_ticks(agent)
    home = paths.home()
    (home / "logins.yml").write_text("logins: [unclosed\n")
    with pytest.raises(logins.LoginError):
        logins.load(home)
    whole = settings_mod.load()
    whole["usage_gate"] = {"claude-code:grind": {"week": 5}}
    settings_mod.save(whole)
    async with LocalClient() as person:
        got = (await person.call("gate"))["accounts"]
        assert got["claude-code:grind"]["reserves"] == {"week": 5} and "on" not in got["claude-code:grind"]
        assert isinstance(await person.call("settings"), dict)


async def test_a_key_nothing_is_on_holding_a_percent_and_an_amount_carries_both_and_clears_whole(agent):
    """An account nothing is on whose `usage_gate:` entry holds both a percent and an amount (a hand edit, or a billing
    that changed) carries both in its `gate` entry, so its *Kept reserves* row draws every label and one **Clear**,
    which sends each empty, leaves nothing under the key (§4.2b *Kept reserves*)."""
    from shiftlead.ui import settings_page

    await park_ticks(agent)
    logins.save(logins.empty(), "fixture", paths.home())
    whole = settings_mod.load()
    whole["usage_gate"] = {"claude-code:both": {"week": 5, "day": "$5"}}
    settings_mod.save(whole)
    async with LocalClient() as person:
        got = (await person.call("gate"))["accounts"]["claude-code:both"]
        assert got["reserves"] == {"week": 5} and got["amounts"] == {"day": "$5"}
        rows = settings_page.kept_reserves({"claude-code:both": got}, set(), {"switched": True, "tools": []})
        assert [(r["labels"], r["can_clear"]) for r in rows] == [(["week", "day"], True)]
        await person.call("set_settings", account="claude-code:both", reserves=dict.fromkeys(rows[0]["labels"]))
        assert "claude-code:both" not in (await person.call("gate"))["accounts"]
    assert "claude-code:both" not in (settings_mod.load().get("usage_gate") or {})


# -- the page ------------------------------------------------------------------------------------------------------


UP = {"up": True, "since": "2026-12-14T00:00:00Z", "why": "linked"}


def _node(host: str, **over) -> dict:
    """A node's held report, from the fixture tree: claude-heather not signed in, claude-new naming its account."""
    got = {**tree_read(), "host": host, "passed_at": "2026-12-14T00:00:00Z", "link": UP, **over}
    for c in got["tools"]:  # its own accounts, so no gauge of it hides a row
        for a in c["accounts"]:
            a["key"] = f"{a['key']}-{host}"
        for lg in c["logins"]:
            lg["account"] = lg["account"] and f"{lg['account']}-{host}"
    return got


def _on(logins_=(), nodes=(), unsaid=()) -> dict:
    return {"logins": list(logins_), "nodes": [{"node": n, "logins": list(ls)} for n, ls in nodes],
            "unsaid": list(unsaid)}  # fmt: skip


def _page(monkeypatch, accounts: dict | None, nodes: dict, home_read=None, at_node: bool = False) -> str:
    """The Tools page as drawn; `accounts` None is a `gate` call that fails."""
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    from sessionorc import hosts
    from shiftlead.ui import app as app_mod

    asked: list[str] = []

    async def call(method, **params):
        if method == "tools":
            return nodes[params["host"]] if params.get("host") else (home_read or tree_read())
        if method == "gate":
            asked.append(method)
            if accounts is None:
                raise HTTPException(503, "the host agent is not answering")
            return {"accounts": accounts}
        return {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    monkeypatch.setattr(hosts, "nodes", lambda: dict.fromkeys(nodes, {}))
    monkeypatch.setattr(hosts, "is_node", lambda: at_node)
    with TestClient(app_mod.create_app()) as c:
        r = c.get("/tools")
    assert r.status_code == 200
    assert asked or accounts is not None  # a failing `gate` was asked, so the page drew past it
    return r.text


def _kept(text: str) -> str:
    start = text.index('id="toolskept"')
    return text[start : text.index("</section>", start)]


def _row(text: str, key: str) -> str:
    kept = _kept(text)
    start = kept.index(f'data-account="{key}"')
    end = kept.find('class="toolkeptrow"', start)
    return kept[start : end if end > 0 else len(kept)]


def _acct(on: dict | None, **over) -> dict:
    return {"profiles": [], "billing": "subscription", "reserves": {"week": 5}, **({"on": on} if on else {}), **over}


@pytest.mark.unit
def test_an_account_nothing_is_on_is_a_row_with_clear_and_a_login_on_it_is_one_without(monkeypatch):
    accounts = {
        "claude-code:none": _acct(_on()),
        "claude-code:heather": _acct(_on(["claude-code:claude-heather"])),
        "claude-code:naming": _acct(_on(["claude-code:claude-new"])),
        "grok:far": _acct(_on(["grok:g"])),
        "claude-code:paul": _acct(_on(["claude-code:claude-paul"])),  # drawn by the page: no row
        "claude-code:bare": _acct(_on(), reserves={}),  # no reserve: no row
        "gemini:spent": _acct(_on(), billing="metered", reserves=None, amounts={"day": "$5", "week": "$20"}),
    }
    text = _page(monkeypatch, accounts, {})
    kept = _kept(text)
    assert "Kept reserves" in kept and text.index('id="toolskept"') > text.index('data-adapter="gemini"')
    assert 'data-account="claude-code:paul"' not in kept and 'data-account="claude-code:bare"' not in kept
    none = _row(text, "claude-code:none")
    assert "week 5%" in none and "no login is on it" in none and ">Clear</button>" in none
    assert 'data-labels="week"' in none
    spent = _row(text, "gemini:spent")
    assert "day $5 · week $20" in spent and ">Clear</button>" in spent and 'data-labels="day,week"' in spent
    for key, why in (
        ("claude-code:heather", "claude-code:claude-heather is not signed in"),
        ("claude-code:naming", "claude-code:claude-new names its account"),
        ("grok:far", "grok:g&#39;s tool is not found here"),
    ):
        row = _row(text, key)
        assert why in row and "Clear" not in row, key
        login = why.split(" ")[0].split("&#39;")[0]
        assert f"it applies again once {login} is back; change it then beside its gauge, or with ao gate" in row


@pytest.mark.unit
def test_a_nodes_login_on_the_account_names_the_login_and_the_node_with_no_clear(monkeypatch):
    accounts = {
        "claude-code:out": _acct(_on(nodes=[("alpha", ["claude-code:claude-heather"])])),
        "claude-code:notool": _acct(_on(nodes=[("alpha", ["grok:g"])])),
        "claude-code:far-alpha": _acct(_on(nodes=[("alpha", ["claude-code:claude-paul"])])),  # alpha draws it
    }
    text = _page(monkeypatch, accounts, {"alpha": _node("alpha")})
    out = _row(text, "claude-code:out")
    assert "claude-code:claude-heather on alpha is not signed in" in out and "Clear" not in out
    notool = _row(text, "claude-code:notool")
    assert "grok:g&#39;s tool is not found on alpha" in notool and "Clear" not in notool
    assert 'data-account="claude-code:paul-alpha"' not in _kept(text)


@pytest.mark.unit
def test_a_node_that_has_not_said_withholds_clear(monkeypatch):
    """A node that used the key with no report held (the `default` collision among them, which never reads as the
    home's `default`), a held report that predates `held`, and a node that has not reported each withhold **Clear**."""
    old = {"host": "old", "reported": False, "link": UP}
    accounts = {
        "claude-code:other": _acct(_on(nodes=[("old", [])], unsaid=["old"]), profiles=["default"]),
        "claude-code:said": _acct(_on(unsaid=["alpha"])),
        "claude-code:waits": _acct(_on(unsaid=["old"])),
    }
    text = _page(monkeypatch, accounts, {"alpha": _node("alpha"), "old": old})
    other = _row(text, "claude-code:other")
    assert "used on old, which has not reported" in other and "Clear" not in other
    assert "default is on it" not in other and "once it reports, or with ao gate" in other
    said = _row(text, "claude-code:said")
    assert "alpha&#39;s report does not say which accounts its logins are on" in said and "Clear" not in said
    waits = _row(text, "claude-code:waits")
    assert "no login here is on it; old has not reported" in waits and "Clear" not in waits
    assert "clear it once it reports, or with ao gate" in waits


@pytest.mark.unit
def test_a_node_not_switched_or_too_large_withholds_nothing_and_is_named(monkeypatch):
    nodes = {
        "off": {"host": "off", "reported": False, "switched": False, "link": UP},
        "big": {"host": "big", "too_large": True, "link": UP},
    }
    text = _page(monkeypatch, {"claude-code:none": _acct(_on())}, nodes)
    row = _row(text, "claude-code:none")
    assert "no login is on it" in row and ">Clear</button>" in row
    assert "big&#39;s read is too large to report" in row  # the first such by name
    assert "removes it for every host that shares the key" in row
    text = _page(monkeypatch, {"claude-code:none": _acct(_on())}, {"off": nodes["off"]})
    assert "off is not switched, so its logins are not read here" in _row(text, "claude-code:none")
    used = _page(monkeypatch, {"claude-code:none": _acct(_on(nodes=[("off", [])]))}, {"off": nodes["off"]})
    row = _row(used, "claude-code:none")
    assert "used on off, which is not switched" in row and "change it with ao gate" in row and "Clear" not in row


@pytest.mark.unit
def test_a_node_that_reported_cleanly_is_passed_over_for_the_one_whose_read_says_less(monkeypatch):
    """The aside names the first node, by name, whose read is too large or not switched: one before it that reported
    cleanly does not end the search, and where every node reported cleanly there is no aside."""
    clean = {"alpha": _node("alpha")}
    off = {"host": "off", "reported": False, "switched": False, "link": UP}
    big = {"host": "big", "too_large": True, "link": UP}
    accounts = {"claude-code:none": _acct(_on())}
    off_said, big_said = "off is not switched, so its logins are not read here", "big&#39;s read is too large to report"
    row = _row(_page(monkeypatch, accounts, {**clean, "off": off}), "claude-code:none")
    assert off_said in row and ">Clear</button>" in row
    row = _row(_page(monkeypatch, accounts, {**clean, "off": off, "big": big}), "claude-code:none")
    assert big_said in row and off_said not in row
    row = _row(_page(monkeypatch, accounts, clean), "claude-code:none")
    assert "no login is on it" in row and ">Clear</button>" in row
    assert off_said not in row and big_said not in row


@pytest.mark.unit
def test_a_host_not_switched_draws_no_kept_reserves(monkeypatch):
    unswitched = {**tree_read(), "switched": False}
    text = _page(monkeypatch, {"claude-code:none": _acct(None)}, {}, home_read=unswitched)
    assert 'id="toolskept"' not in text and "Kept reserves" not in text
    text = _page(monkeypatch, {"claude-code:paul": _acct(_on(["claude-code:claude-paul"]))}, {})
    assert 'id="toolskept"' not in text  # every account with a reserve has its gauge: no head


@pytest.mark.unit
def test_a_nodes_own_page_draws_no_kept_reserves(monkeypatch):
    """At a node the `gate` reply is read from the home's replicated `settings.yml` with no node's report and the
    node's own `logins.yml`, and a press there reaches the home's file (§4.4a): its page draws no *Kept reserves*, so
    no **Clear** removes a reserve a home login is on."""
    accounts = {"claude-code:paul": _acct(_on()), "claude-code:grind": _acct(_on())}
    text = _page(monkeypatch, accounts, {}, at_node=True)
    assert 'id="toolskept"' not in text and "Kept reserves" not in text and "toolkeptclear" not in text
    assert 'id="toolskept"' in _page(monkeypatch, accounts, {})  # the same reply at the home: rows


@pytest.mark.unit
def test_a_gate_call_that_fails_leaves_the_page_drawn_without_kept_reserves(monkeypatch):
    text = _page(monkeypatch, None, {"alpha": _node("alpha")})
    assert 'id="toolskept"' not in text and "Kept reserves" not in text
    assert 'data-adapter="claude-code"' in text and "alpha" in text  # the cards and the node's part are drawn


@pytest.mark.unit
def test_no_row_is_made_before_the_switch_whatever_the_reply_holds():
    from shiftlead.ui import settings_page

    accounts = {"claude-code:none": _acct(_on())}
    on_home = {"switched": True, "tools": []}
    assert [r["key"] for r in settings_page.kept_reserves(accounts, set(), on_home)] == ["claude-code:none"]
    assert settings_page.kept_reserves(accounts, set(), {"switched": False, "tools": []}) == []
    assert settings_page.kept_reserves(accounts, set(), None) == []  # no read served
    assert settings_page.kept_reserves(accounts, None, on_home) == []  # no set of drawn accounts


@pytest.mark.unit
def test_a_host_agent_that_says_nothing_of_what_is_on_it_withholds_clear(monkeypatch):
    row = _row(_page(monkeypatch, {"claude-code:none": _acct(None)}, {}), "claude-code:none")
    assert "the host agent does not say which logins are on it" in row and "change it with ao gate" in row
    assert "week 5%" in row and "Clear" not in row


@pytest.mark.unit
def test_a_reserve_used_on_a_node_names_the_node_and_why_its_read_says_no_more(monkeypatch):
    """A node whose read is too large to report says so; one that reported and names no login on the key is *used on*
    it and no more. Neither has **Clear**."""
    nodes = {"alpha": _node("alpha"), "big": {"host": "big", "too_large": True, "link": UP}}
    accounts = {
        "claude-code:large": _acct(_on(nodes=[("big", [])])),
        "claude-code:plain": _acct(_on(nodes=[("alpha", [])])),
    }
    text = _page(monkeypatch, accounts, nodes)
    large = _row(text, "claude-code:large")
    assert "used on big, whose read is too large to report" in large
    plain = _row(text, "claude-code:plain")
    assert "used on alpha" in plain and "used on alpha," not in plain
    for row in (large, plain):
        assert "change it with ao gate" in row and "Clear" not in row


# -- Clear, as the page sends it -----------------------------------------------------------------------------------


APP = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"
PROBE = r"""
const fs = require("fs");
const noop = () => {};
const tick = () => new Promise((r) => setImmediate(r));
const posted = [];
const row = { dataset: { account: "claude-code:grind", labels: "5h,week" }, closest: () => null };
const button = {
  disabled: false, addEventListener: (k, f) => { button.on = f; },
  closest: (sel) => (sel === ".toolkeptrow" ? row : null),
};
const said = { textContent: "", hidden: true, classList: { add: noop } };
const page = {
  querySelector: (sel) => (sel === "#toolssaid" ? said : null),
  querySelectorAll: (sel) => (sel === ".toolkeptrow .toolkeptclear" ? [button] : []),
};
const document = {
  documentElement: { dataset: {}, classList: { toggle: noop, add: noop, remove: noop } }, body: {},
  addEventListener: noop, createElement: () => ({}), querySelectorAll: () => [], getElementById: () => page,
  querySelector: (sel) => (sel === "#toolspage" ? page : null),
};
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
let reloaded = 0;
global.location = { pathname: "/tools", protocol: "http:", host: "x", search: "", reload: () => { reloaded += 1; } };
global.Event = class { constructor(t) { this.type = t; } };
global.CSS = { escape: (s) => s };
global.performance = global.performance || { now: () => 0 };
global.fetch = async (url, init) => {
  posted.push([String(url), init && init.body ? JSON.parse(init.body) : null]);
  return { ok: true, json: async () => ({}), headers: { get: () => null } };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
async function run() {
  const drawn = [];
  window.AO.liveOf = () => null;
  window.AO.tools();
  const press = async (read) => {
    window.AO.drawAgain = async (from, done) => { drawn.push([from === button, done]); return read; };
    button.disabled = false; said.textContent = "";
    button.on(); for (let i = 0; i < 5; i++) await tick();
    return { disabled: button.disabled, said: said.textContent };
  };
  const shown = await press({});
  const failed = await press(null);
  console.log(JSON.stringify({
    posted: posted.filter(([u]) => u === "/api/settings/usage"), drawn, reloaded, shown, failed,
  }));
}
run().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.mark.unit
def test_clear_sends_every_label_of_the_account_empty_and_draws_the_page_in_place(tmp_path):
    """Clear writes every label of the account empty, then draws the page again in place (§4.5 *Responsiveness*
    rule 3: no save loads the page again), a press that writes no typed field; where that read fails it says so and
    gives the button back."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: Clear is JavaScript, and nothing else runs it")
    script = tmp_path / "kept_clear_probe.js"
    script.write_text(PROBE)
    out = subprocess.run([node, str(script), str(APP)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    sent = ["/api/settings/usage", {"account": "claude-code:grind", "reserves": {"5h": "", "week": ""}}]
    assert got["posted"] == [sent, sent]
    assert got["drawn"] == [[True, None], [True, None]] and got["reloaded"] == 0
    assert got["shown"] == {"disabled": True, "said": ""}
    assert got["failed"]["disabled"] is False and got["failed"]["said"].startswith("Saved, but the page could not")
