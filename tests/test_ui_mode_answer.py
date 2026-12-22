"""The mode switch is drawn at its answer (design §4.5 *Focus watches*, TD-2444). On 2026-11-28 the UI's events
stream ran two minutes behind the record, so a node session's Take over read *switching…*, fell back to *Take over*,
and the terminal stayed read-only until the delta came. The route's answer now carries the record's mode as the
home holds it once the node has taken it; the Focus page draws it at once, and a delta whose `mode_at` is older
keeps the drawn mode. The page's helpers, and its answer hook's decisions (TD-2567), run under node on
`test_ui_press_twins`' small DOM; its wiring is pinned by source."""

from __future__ import annotations

import functools
import json
import pathlib
import shutil
import subprocess

import httpx
import pytest
from test_link import at_home, home, node_agent, until  # noqa: F401 — `home` is a fixture
from test_ui_press_twins import DOM

from sessionorc.client import LocalClient
from shiftlead.ui.cards import MODE_KEYS, mode_part, view

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_JS = ROOT / "src" / "shiftlead" / "ui" / "static" / "app.js"


@pytest.mark.unit
def test_mode_part_is_the_views_mode_fields_alone():
    v = view({"id": "ao-w", "state": "idle", "unattended": True, "mode_at": "2026-11-28T23:13:36Z"})
    got = mode_part(v)
    assert tuple(got) == MODE_KEYS
    assert (got["unattended"], got["mode_act"], got["mode_place"]) == (True, "Take over", "slot")
    assert got["own"] is True and mode_part(view({**v, "team": "t"}))["own"] is False  # a member's follows its mode
    assert mode_part(view({**v, "team": "t", "unattended": False}))["own"] is True
    assert got["mode_at"] == "2026-11-28T23:13:36Z"


async def test_a_node_sessions_take_over_and_hand_back_answer_with_the_new_mode(home, hookstub, tmp_path, monkeypatch):  # noqa: F811
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        d = tmp_path / "w"
        d.mkdir()
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(d), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            lead = await person.call("create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash"])
            await person.call("set_controllers", id=address, add=[lead["id"]])
        assert (await at_home(home, address))["mode_at"] is None  # adopted from the node: never flipped
        from shiftlead.ui import app as uiapp

        # the UI is the home's, as on kmaster; driven on this loop, which the node runs on too
        monkeypatch.setattr(uiapp, "LocalClient", functools.partial(LocalClient, sock=home.dir / "agent.sock"))
        app = uiapp.create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as ui:
            r = await ui.post(f"/api/sessions/{address}/mode", json={"unattended": False, "via": "focus"})
            assert r.status_code == 200, r.text
            took = r.json()["mode"]
            # the answer is the new mode, and the node already has it: nothing waits on the events stream
            assert (took["unattended"], took["mode_act"], took["mode_place"]) == (False, "Hand back", "slot")
            assert took["mode_via"] == "focus" and took["mode_at"]
            assert node.sessions[w["id"]].unattended is False
            # a stop time that passes while it is held: Hand back clears it, and the answer says none
            async with LocalClient(sock=home.dir / "agent.sock") as person:
                await person.call("set_mode", id=address, unattended=True)
                await person.call("set_stop", id=address, run_until="2026-01-01T06:00:00Z")
                held = await person.call("set_mode", id=address, unattended=False)
            assert held["run_until"]
            r = await ui.post(f"/api/sessions/{address}/mode", json={"unattended": True, "via": "focus"})
            assert (r.json()["mode"]["run_until"], r.json()["mode"]["stop_note"]) == (None, "")
            back = r.json()["mode"]
            assert (back["unattended"], back["mode_act"]) == (True, "Take over")
            assert back["mode_at"] >= took["mode_at"]
            assert node.sessions[w["id"]].unattended is True
        async with LocalClient(sock=home.dir / "agent.sock") as person:
            for x in (address, lead["id"]):
                await person.call("kill", id=x)


PROBE = (
    DOM
    + r"""
const out = {};
const took = { unattended: false, mode_act: "Hand back", mode_at: "2026-11-28T23:13:36Z" };
const stale = { id: "w@cm", state: "working", unattended: true, mode_act: "Take over",
  mode_at: "2026-11-28T20:00:00Z" };
const was = { ...stale, ...took, own: true, stop_note: "" };  // the page as the press's answer drew it
const kept = (v, d) => { const r = AO.modeKept(v, d); return [r.unattended, r.mode_act]; };
out.keys = AO.MODE_KEYS;
// a delta from before the press, still in the stream: its mode is the press's, the rest its own
let r = AO.modeKept({ ...stale, state: "idle", own: false, stop_note: "stops 06:00" }, was);
out.stale = [r.unattended, r.mode_act, r.mode_at, r.own, r.stop_note, r.state];
// the press's own delta, and a later flip elsewhere (another tab's Hand back): drawn as they came
const own = { ...stale, unattended: false, mode_at: took.mode_at };
const later = { ...stale, mode_at: "2026-11-28T23:18:09Z" };
out.own = AO.modeKept(own, was) === own;
out.later = AO.modeKept(later, was) === later;
// a page freshly loaded after the press, with no press of its own: its load is the drawn mode
out.fresh = kept(stale, { id: "w@cm", unattended: false, mode_act: "Hand back", mode_at: took.mode_at });
// a delta with no stamp is from before the first flip; a record never flipped yields to its first one, and to a delta
out.unstamped = kept({ ...stale, mode_at: null }, was);
const never = { id: "w@cm", unattended: true, mode_act: "Take over", mode_at: null };
out.first = kept(own, never).concat(AO.modeKept({ ...never, unattended: false }, never).unattended);
// an answer older than a delta already drawn (another tab flipped while the press was out)
out.late_answer = kept({ ...later, ...took }, later);
// the Focus page's hook (TD-2567): a stub page counts its draws and re-attaches
const page = (v, m) => {
  const p = { v, m, draws: 0, flips: [] };
  p.hook = AO.modeAnswerer("w@cm", {
    drawn: () => p.v, draw: (d) => { p.draws += 1; p.v = d; }, mode: () => p.m,
    flip: (n) => { p.flips.push(n); p.m = n; },
  });
  return p;
};
const seen = (p) => [p.draws, p.flips];
// Take over answered: the terminal was unattended (read-only), the answer is not: drawn, and re-attached once
let pg = page(stale, true); pg.hook("w@cm", took); pg.hook("w@cm", took);
out.hook_other_mode = seen(pg).concat([pg.v.mode_act]);
// an answer with the mode the terminal already has: drawn, never re-attached
pg = page(was, false); pg.hook("w@cm", took);
out.hook_same_mode = seen(pg);
// an answer about another session, or before the page drew anything: neither drawn nor re-attached
pg = page(stale, true); pg.hook("x@cm", took);
out.hook_other_session = seen(pg);
pg = page(null, true); pg.hook("w@cm", took);
out.hook_undrawn = seen(pg);
// an answer older than a newer mode the page drew: the drawn mode stands, so nothing re-attaches
pg = page(later, true); pg.hook("w@cm", took);
out.hook_late = seen(pg).concat([pg.v.unattended]);
console.log(JSON.stringify(out));
"""
)


@pytest.fixture(scope="module")
def probe(tmp_path_factory) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    f = tmp_path_factory.mktemp("mode_answer") / "mode_answer_probe.js"
    f.write_text(PROBE)
    got = subprocess.run(["node", str(f), str(APP_JS)], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    return json.loads(got.stdout.strip().splitlines()[-1])


def test_a_mode_older_than_the_drawn_one_keeps_the_drawn_one(probe):
    assert probe["keys"] == list(MODE_KEYS)
    assert probe["stale"] == [False, "Hand back", "2026-11-28T23:13:36Z", True, "", "idle"]
    assert probe["own"] is True and probe["later"] is True
    assert probe["fresh"] == [False, "Hand back"]
    assert probe["unstamped"] == [False, "Hand back"]
    assert probe["first"] == [False, "Take over", False]
    assert probe["late_answer"] == [True, "Take over"]


def test_an_answer_with_the_other_mode_reattaches_the_terminal_once(probe):
    # the fault TD-2444 cured: a terminal read-only after Take over until the events stream caught up (TD-2567)
    assert probe["hook_other_mode"] == [2, [False], "Hand back"]
    assert probe["hook_same_mode"] == [1, []]
    assert probe["hook_late"] == [1, [], True]


def test_an_answer_about_another_session_is_not_drawn_on_this_page(probe):
    assert probe["hook_other_session"] == [0, []]
    assert probe["hook_undrawn"] == [0, []]


def test_the_press_hands_its_answer_to_the_focus_page_which_draws_and_reattaches():
    src = APP_JS.read_text()
    press = src.index("      const res = await act(id, action2 || action, body, opPress);")
    wired = 'if (action === "mode" && res && res.mode && typeof AO.modeAnswered === "function") '
    assert wired + "AO.modeAnswered(id, res.mode);" in src[press : press + 400]
    # the hook's decisions are `AO.modeAnswerer`'s, run by the probe; the page hands it its own draw and re-attach
    hook = src[src.index("    AO.modeAnswered = AO.modeAnswerer(id, {") :]
    hook = hook[: hook.index("\n    });\n")]
    for step in (
        "drawn: () => lastV,",
        "draw: (v) => { render(v); AO.remarkPresses(document); phone.render(v); },",
        "mode: () => mode,",
        "flip: (m) => { mode = m; reattach(); drawMark(); },",
    ):
        assert step in hook
    # the drawn view starts as the page's load, and every draw moves it
    assert "    let lastV = s;\n" in src and "      lastV = v; drawAsk(v);\n" in src
    # the delta handler keeps the drawn mode before it draws or re-attaches
    focus = src.index('      if (ev.event === "session" && ev.id === id) {', src.index("    AO.modeAnswered = "))
    kept = src.index("ev.session = AO.modeKept(ev.session, lastV);", focus)
    assert kept < src.index("        render(ev.session);", focus)
    assert kept < src.index("if (!!ev.session.unattended !== mode)", focus)
