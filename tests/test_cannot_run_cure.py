"""The cure named after a *cannot run* (design §4.9d *A team that cannot run says why*; §4.5a *Team page, Built-in seats
page: cannot run*; TD-2770): which cure each login of the list is given, what the page draws and presses, and the line
`ao` prints. Clear pin over a real link is tests/test_node_login_walk.py's."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sessionorc import teamstore
from shiftlead import cli, cure, flow3, team_show
from shiftlead.ui import settings_page as setmod

pytestmark = pytest.mark.unit

APP = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
FLOW = {"stages": [{"name": "Build", "does": "build", "model": "opus"}], "audits": []}
FAMILIES = {"t": ("opus", "sonnet"), "gem": ("pro",)}
NOT_FOUND = {"supported": True, "installed": False}


@pytest.fixture(autouse=True)
def _tools(monkeypatch):
    monkeypatch.setattr(flow3, "tool_families", lambda tool: FAMILIES.get(tool, ()))


def _row(models=("opus", "sonnet"), state="signed_in", account="t:paul", **more):
    return {"state": state, "account": account, "models": list(models), "version": "v1", **more}


def _on(rows, node=True, not_ready=(), **more):
    cards = [{"adapter": t, **NOT_FOUND} for t in not_ready]
    host = "laptop" if node else "home"
    rows = {k: {"host": host, **r} for k, r in rows.items()}
    return teamstore.HostLogins(host, rows, {"not_ready": cards}, passed_at=NOW.isoformat(), **more)


def _cure(rows, order=("t:grind",), node=True, not_ready=(), **kw):
    return cure.read(list(order), "opus", _on(rows, node, not_ready), node=node, **kw)


def _kinds(got):
    return [(x["login"], x["kind"], x.get("pin")) for x in got["logins"]]


@pytest.mark.parametrize("node", [True, False])
def test_a_login_pinned_away_is_named_with_its_pin_its_version_and_its_host(node):
    got = _cure({"t:grind": _row(pin="sonnet")}, node=node)
    assert _kinds(got) == [("t:grind", "pin", "sonnet")] and got["add"] is None
    assert (got["logins"][0]["version"], got["logins"][0]["host"]) == ("v1", "laptop" if node else "home")
    at = " --host laptop" if node else ""
    assert cure.words(got) == f' — t:grind is pinned to sonnet: ao login set t:grind pin ""{at}'


def test_a_list_with_no_account_offering_the_model_says_add_a_login():
    got = _cure({"t:grind": _row(["sonnet"])})
    assert got["logins"] == [] and cure.words(got) == " — add a login whose account offers opus"
    assert cure.words(_cure({}, order=())) == " — add a login"
    pinned = _cure({"t:grind": _row(["sonnet"], pin="sonnet")})
    assert pinned["add"] == "model", "its account does not offer it, so clearing the pin is no cure"


def test_no_cure_prints_nothing_after_the_reason():
    assert cure.words(None) == "" and cure.words({}) == "" and cure.words(None, "cm", ["t:grind"]) == ""


def test_a_login_not_signed_in_or_not_named_is_its_own_cure():
    unsigned = _cure({"t:grind": _row([], "not_signed_in", None)})
    assert _kinds(unsigned) == [("t:grind", "sign_in", None)] and unsigned["add"] is None
    assert cure.words(unsigned) == " — t:grind is not signed in: ao login shell t:grind inside laptop"
    unnamed = _cure({"t:grind": _row([], "name_account", None)})
    assert _kinds(unnamed) == [("t:grind", "name_account", None)]
    assert "ao login account t:grind <key or new name> --host laptop" in cure.words(unnamed)
    both = _cure({"t:grind": _row([], "not_signed_in", None, pin="sonnet")}, node=False)
    assert cure.words(both) == (
        ' — t:grind is not signed in and pinned to sonnet: ao login shell t:grind, and ao login set t:grind pin ""'
    )
    own = _cure({"t:grind": _row([], "not_signed_in", None, pin="opus")})
    assert _kinds(own) == [("t:grind", "sign_in", None)], "pinned to the model asked for: no pin to clear"


def test_signing_in_is_no_cure_where_its_tool_or_its_account_cannot_offer_the_model():
    other_tool = _cure({"gem:g": _row([], "not_signed_in", None)}, order=["gem:g"])
    assert other_tool["logins"] == [] and other_tool["add"] == "model"
    shared = {"t:grind": _row(["sonnet"], "not_signed_in"), "t:main": _row(["sonnet"])}
    got = _cure(shared)
    assert got["logins"] == [] and got["add"] == "model", "its account is read through t:main, and lacks opus"


def test_a_login_the_report_lacks_is_told_apart_by_its_tools_card():
    got = _cure({"t:grind": _row(["sonnet"])}, order=["t:grind", "new:a", "new:b", "t:gone"], not_ready=["new"])
    assert _kinds(got) == [("new:a", "no_tool", None), ("t:gone", "absent", None)], "a tool is named once"
    assert got["add"] is None
    assert cure.words(got) == (
        " — new is not installed on laptop: ao tools install new in its shell, then ao tools check --host laptop;"
        " t:gone is not on laptop: ao login add t --name gone --host laptop"
    )
    assert _cure({}, order=["gem:g"], not_ready=["gem"])["add"] == "model", "its tool never offers opus"
    home = _cure({}, order=["new:a", "t:gone"], node=False, not_ready=["new"])
    assert cure.words(home) == " — new is not installed here: ao tools install new"


def test_a_sets_login_another_host_holds_is_not_missing_here():
    got = _cure({"t:grind": _row(["sonnet"])}, order=["t:grind", "t:home"], elsewhere={"t:home"})
    assert got["logins"] == [] and got["add"] == "model"


def test_the_hosts_logins_that_offer_the_model_are_named_with_their_state():
    rows = {"t:grind": _row(pin="sonnet"), "t:spare": _row(label="Spare"), "t:capped": _row(state="limited")}
    got = _cure({**rows, "t:small": _row(["sonnet"]), "t:pinned": _row(pin="sonnet")})
    assert [(x["login"], x["shown"], x["why"]) for x in got["others"]] == [
        ("t:spare", "Spare", None),
        ("t:capped", "capped", "limited"),
    ]
    assert cure.words(got, "cm", ["t:grind"]).endswith(
        " · or add t:spare, which offers opus: ao team set cm --logins t:grind,t:spare"
        " · or add t:capped, which offers opus (limited): ao team set cm --logins t:grind,t:capped"
    )


# -- the reading ----------------------------------------------------------------------------------


def _doc(logins=("t:grind",), host="laptop"):
    team = {"repo": "cm", "host": host, "flow": "build", "logins": list(logins)}
    return {"cut_over": "2026-12-01", "teams": {"cm": team}, "builtins": {"default": {"logins": list(logins)}}}


def _view(on, host="laptop", logins=("t:grind",), **kw):
    head = {"word": "running", "sessions": 0, "by": None}
    read = {"node": on} if host == "laptop" else {"own": on}
    return team_show.view("cm", _doc(logins, host), on.rows, head, "home", FLOW, (), **read, **kw)


@pytest.mark.parametrize("host", ["laptop", "home"])
def test_the_band_each_stop_and_the_sets_line_carry_the_cure_until_the_pin_is_cleared(host):
    show = _view(_on({"t:grind": _row(pin="sonnet")}, host == "laptop"), host)
    assert show["cannot_run"].startswith("cm cannot run build: no login in its list offers opus")
    for got in (show["cure"], show["flow"]["stages"][0]["cure"]):
        assert _kinds(got) == [("t:grind", "pin", "sonnet")]
    assert show["builtins_cannot_run"] and list(show["builtins_cures"]) == show["builtins_cannot_run"]
    lead = next(c for w, c in show["builtins_cures"].items() if "the tech lead" in w)
    assert _kinds(lead) == [("t:grind", "pin", "sonnet")]
    cleared = _view(_on({"t:grind": _row()}, host == "laptop"), host)
    assert cleared["cannot_run"] is None and cleared["cure"] is None
    assert cleared["flow"]["stages"][0]["cure"] is None


def test_a_mark_names_no_cure_without_a_report_or_under_one_that_offers_the_model():
    mark = {"model": "opus", "logins": ["t:grind"], "flow": "build", "at": (NOW + timedelta(minutes=1)).isoformat()}
    newer = _view(_on({"t:grind": _row()}), node_mark=mark)
    assert newer["cannot_run"] and cure.words(newer["cure"]) == " — the next report from laptop will lift it"
    none = _view(teamstore.HostLogins("laptop"), node_mark=mark)
    assert none["cannot_run"] and cure.words(none["cure"]) == " — laptop has not reported its logins"
    stands = _view(_on({"t:grind": _row(pin="sonnet")}), node_mark=mark)
    assert _kinds(stands["cure"]) == [("t:grind", "pin", "sonnet")], "the held report's cure, whichever reads it"


# -- the page and the verbs -----------------------------------------------------------------------


def _page(monkeypatch, path, show, method="team_show"):
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as app_mod

    async def call(name, **params):
        if name == "tools":
            return {"host": "home", "switched": True, "tools": []}
        held = {"switched_teams": {"cm": "cm"}, "cut_over": "2026-12-01"}
        return {method: show, "settings": held}.get(name, [] if name == "list" else {})

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.get(path)
    assert r.status_code == 200, r.text
    return r.text


def _cures(text):
    """Each cure drawn: its words, and its presses as (what, login, host, version)."""
    out = []
    for part in text.split('<span class="cure">')[1:]:
        part = re.split(r"</div>|</li>|<span class=\"note bnode\">|<span class=\"teamwarn\">", part)[0]
        presses = [
            tuple(
                (re.search(rf'data-cure{k}="([^"]*)"', b) or [None, None])[1]
                for k in ("", "-login", "-host", "-version")
            )
            for b in re.findall(r"<button[^>]*data-cure=[^>]*>", part)
        ]
        out.append((" ".join(re.sub(r"<[^>]+>", "", part).split()), presses, part))
    return out


@pytest.mark.parametrize("node", [True, False])
def test_the_team_page_draws_clear_pin_on_the_band_and_the_stop(monkeypatch, node):
    rows = {"t:grind": _row(pin="sonnet"), "t:spare": _row()}
    show = {**_view(_on(rows, node), "laptop" if node else "home"), "version": "v"}
    band, stop, *sets = _cures(_page(monkeypatch, "/teams/cm", show))
    for words, presses, _ in (band, stop):
        assert words == "— grind is pinned to sonnet · Clear pin · or add spare, which offers opus · Add"
        assert presses == [("pin", "t:grind", "laptop" if node else None, "v1"), ("add", "t:spare", None, None)]
    words, presses, html = sets[0]
    assert "Clear pin" in words and ("add", "t:spare", None, None) not in presses, "the set's list is its own page's"
    assert 'href="/builtins/default"' in html


def test_the_team_page_draws_each_other_ending(monkeypatch):
    def band(on, host="laptop", logins=("t:grind",), **kw):
        show = {**_view(on, host, logins, **kw), "version": "v"}
        return _cures(_page(monkeypatch, "/teams/cm", show))[0]

    words, presses, html = band(_on({"t:grind": _row(["sonnet"])}))
    assert words == "— add a login whose account offers opus · Tools" and not presses
    assert 'href="#teamadd"' in html and 'href="/tools"' in html
    assert band(_on({}, False), "home", logins=())[0] == "— add a login"
    unsigned = {"t:grind": _row([], "not_signed_in", None)}
    assert band(_on(unsigned))[:2] == ("— grind is not signed in: sign in inside laptop: ao login shell grind", [])
    words, presses, _ = band(_on(unsigned, False), "home")
    assert words == "— grind is not signed in: Sign in" and presses == [("shell", "t:grind", None, None)]
    words, presses, _ = band(_on({"t:grind": _row([], "not_signed_in", None, pin="sonnet")}))
    assert words.startswith("— grind is not signed in and pinned to sonnet: ") and words.endswith(", and Clear pin")
    assert [p[0] for p in presses] == ["pin"]
    words, _, html = band(_on({"t:grind": _row([], "name_account", None)}))
    assert words == "— grind is signed in: Name its account" and "/tools#login-laptop.t%3Agrind" in html
    words, presses, _ = band(_on({}, not_ready=["new"]), logins=["new:a"])
    assert words == "— new is not installed on laptop: ao tools install new in its shell, then Check again"
    assert presses == [("check", "new:a", "laptop", None)]
    words, _, html = band(_on({}, False, not_ready=["new"]), "home", logins=["new:a"])
    assert words == "— new is not installed here: Install" and 'href="/tools#tool-new"' in html
    words, _, html = band(_on({}))
    assert words == "— grind is not on laptop: add it there on Tools" and 'href="/tools#node-laptop"' in html
    mark = {"model": "opus", "logins": ["t:grind"], "flow": "build", "at": NOW.isoformat()}
    assert band(teamstore.HostLogins("laptop"), node_mark=mark)[0] == "— laptop has not reported its logins · Tools"
    assert band(_on({"t:grind": _row()}), node_mark=mark)[0] == "— the next report from laptop will lift it"


def test_the_tools_page_has_the_places_the_cures_links_name(monkeypatch):
    from fastapi.testclient import TestClient
    from fixture_tools_tree import read as tree_read

    from sessionorc import hosts
    from shiftlead.ui import app as app_mod

    card = {"adapter": "grok", "label": "Grok", "installed": False, "supported": True, "install_command": "x"}
    link = {"up": True, "since": "2026-12-04T00:00:00Z", "why": ""}

    async def call(name, **params):
        if name != "tools":
            return {}
        node = {"host": "laptop", "passed_at": "2026-12-04T00:00:00Z", "link": link} if params.get("host") else {}
        return {**tree_read(), "not_ready": [dict(card)], **node}

    monkeypatch.setattr(app_mod, "agent_call", call)
    monkeypatch.setattr(hosts, "nodes", lambda: {"laptop": {}})
    monkeypatch.setattr(hosts, "is_node", lambda: False)
    with TestClient(app_mod.create_app()) as c:
        text = c.get("/tools").text
    for place in ("login-claude-code:claude-new", "login-laptop.claude-code:claude-new", "tool-grok", "node-laptop"):
        assert text.count(f'id="{place}"') == 1, place


def _set_show():
    on, own = _on({"t:grind": _row(pin="haiku")}), _on({"t:home": _row(["opus", "haiku"])}, False)
    doc = _doc(["t:home", "t:grind"])
    return team_show.builtins_view(
        name="default", doc=doc, rows=own.rows, own=own, roots=[], director=False, nodes={"laptop": on}, here="home"
    )


def test_a_sets_seat_line_and_its_nodes_line_name_their_own_hosts_cure(monkeypatch, capsys):
    show = _set_show()
    seats = {s["key"]: s for s in show["seats"]}
    prompts, lead = seats["prompts"], seats["tech-lead"]  # sonnet and opus
    assert prompts["cannot_run"] and prompts["cure"]["add"] == "model", "t:grind is the laptop's, not missing here"
    assert _kinds(prompts["node_cures"]["laptop"]) == [("t:grind", "pin", "haiku")], "and t:home is the home's"
    assert lead["cannot_run"] is None and lead["cure"] is None
    cures = _cures(_page(monkeypatch, "/builtins/default", {**show, "tools": {}, "node_tools": {}}, "builtins_show"))
    assert ("pin", "t:grind", "laptop", "v1") in [p for _w, presses, _h in cures for p in presses]
    assert any(w.startswith("— add a login whose account offers sonnet") and 'href="#badd"' in h for w, _p, h in cures)
    cli._builtins_show_prose(show)
    out = capsys.readouterr().out
    assert ' on laptop — t:grind is pinned to haiku: ao login set t:grind pin "" --host laptop' in out
    assert "offers sonnet — add a login whose account offers sonnet" in out


def test_ao_team_show_and_ao_org_print_the_cure_with_its_verb(monkeypatch, capsys):
    show = _view(_on({"t:grind": _row(pin="sonnet")}))
    line = (
        "cm cannot run build: no login in its list offers opus on laptop"
        ' — t:grind is pinned to sonnet: ao login set t:grind pin "" --host laptop'
    )
    cli._team_show_prose(show)
    out = capsys.readouterr().out.splitlines()
    assert line in out
    assert any(x.startswith("default cannot run the tech lead") and "ao login set t:grind" in x for x in out)
    monkeypatch.setattr(cli.settings_mod, "read", _doc)
    monkeypatch.setattr(cli, "call_sync", lambda m, **kw: show)
    assert cli._cannot_run() == {"cm": line}


def test_a_list_waiting_on_your_ok_is_cannot_run_in_ao_team_show_and_on_the_page(monkeypatch, capsys):
    """§4.3 *Unattended work needs a usage reading and a limit*: the login offers nothing until the OK."""
    show = {**_view(_on({"t:grind": _row(needs_ok=["usage"])}, False), "home"), "version": "v"}
    assert show["cannot_run"] and [x["kind"] for x in show["cure"]["logins"]] == ["allow"]
    words, _, html = _cures(_page(monkeypatch, "/teams/cm", show))[0]
    assert words == "— grind is on t, which needs your OK to run unattended: Allow it on Tools"
    assert 'href="/tools#unattended-t"' in html
    cli._team_show_prose(show)
    assert "t:grind is on t, which needs your OK to run unattended: ao tools allow t" in capsys.readouterr().out


def test_every_adapters_families_are_its_own():
    import importlib

    real = importlib.import_module("shiftlead.adapters.claude_code").FAMILIES
    undone = pytest.MonkeyPatch()
    try:
        undone.setattr(flow3, "tool_families", _REAL)
        assert flow3.tool_families("claude-code") == real and flow3.tool_families("nosuch") == ()
        assert set(real) <= set(flow3.model_families())
    finally:
        undone.undo()


_REAL = flow3.tool_families

PROBE = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const from = src.indexOf("  AO.cures = function"), to = src.indexOf("  AO.tools = function");
const sent = [], said = [], added = [];
let press, fails = false, redraws = 0;
const location = { href: "", reload: () => { throw new Error("a cure loads no page (TD-3196)"); } };
const fetch = async (path, o) => {
  sent.push([path, JSON.parse(o.body)]);
  return fails ? { ok: false, statusText: "Bad", json: async () => ({ detail: "changed since this page read it" }) }
    : { ok: true, json: async () => ({ id: "ao-x" }) };
};
// a write is drawn in place (§4.5 *Responsiveness*, rule 3, TD-3196)
const AO = { drawAgain: async () => { redraws += 1; return {}; } };
new Function("AO", "fetch", "location", src.slice(from, to))(AO, fetch, location);
AO.cures({ addEventListener: (_k, f) => { press = f; } }, { say: (w) => said.push(w), add: (k) => added.push(k) });
const button = (dataset) => ({ dataset, disabled: false });
const on = (b) => press({ target: { closest: () => b } });
(async () => {
  await on(button({ cure: "pin", cureLogin: "t:grind", cureHost: "laptop", cureVersion: "v1" }));
  await on(button({ cure: "pin", cureLogin: "t:home", cureVersion: "v2" }));
  await on(button({ cure: "check", cureLogin: "n:a", cureHost: "laptop" }));
  const afterWrites = redraws;
  await on(button({ cure: "shell", cureLogin: "t:home" }));
  await on(button({ cure: "add", cureLogin: "t:spare" }));
  fails = true;
  const stale = button({ cure: "pin", cureLogin: "t:grind", cureVersion: "old" });
  await on(stale);
  console.log(JSON.stringify({ sent, said, added, redraws, afterWrites, href: location.href, again: !stale.disabled }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_each_press_sends_its_own_act_and_a_refusal_is_said_in_place():
    run = subprocess.run(["node", "-e", PROBE, str(APP)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    settings, pin = "/api/tools/login/settings", {"changes": {"pin": ""}}
    assert got["sent"] == [
        [settings, {"login": "t:grind", "version": "v1", **pin, "host": "laptop"}],
        [settings, {"login": "t:home", "version": "v2", **pin}],
        ["/api/tools/check", {"host": "laptop"}],
        ["/api/tools/login/shell", {"login": "t:home"}],
        [settings, {"login": "t:grind", "version": "old", **pin}],
    ]
    assert got["afterWrites"] == got["redraws"] == 3 and got["href"] == "/focus/ao-x"
    assert got["added"] == ["t:spare"] and got["said"] == ["changed since this page read it"] and got["again"] is True


def test_the_settings_road_clears_a_pin_sent_empty():
    from shiftlead.ui.app import settings_writes

    assert settings_writes({"pin": ""}, None) == [("pin", None)]
    assert setmod.switched_team(_view(_on({"t:grind": _row(pin="sonnet")})), None)["cure"]["logins"]
