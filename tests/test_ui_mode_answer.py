"""The mode switch is drawn at its answer (design §4.5 *Focus watches*, TD-2444). On 2026-11-28 the UI's events
stream ran two minutes behind the record, so a node session's Take over read *switching…*, fell back to *Take over*,
and the terminal stayed read-only until the delta came. The route's answer now carries the record's mode as the
home holds it once the node has taken it; the Focus page draws it at once, and a delta whose `mode_at` is older
keeps the drawn mode. The page's helper runs under node on `test_ui_press_twins`' small DOM; its wiring is pinned
by source."""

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
            r = await ui.post(f"/api/sessions/{address}/mode", json={"unattended": True, "via": "focus"})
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
// a delta from before the press, still in the stream: its mode is the press's, the rest its own, the hold kept
let r = AO.modeKept(stale, took);
out.stale = [r.v.unattended, r.v.mode_act, r.v.state, r.held === took];
// the press's own delta: drawn as it came, the hold ended
r = AO.modeKept({ ...stale, unattended: false, mode_act: "Hand back", mode_at: took.mode_at }, took);
out.own = [r.v.unattended, r.held];
// a later flip elsewhere (another tab's Hand back): drawn, the hold ended
r = AO.modeKept({ ...stale, mode_at: "2026-11-28T23:18:09Z" }, took);
out.later = [r.v.unattended, r.v.mode_act, r.held];
// no hold: the delta as it came
r = AO.modeKept(stale, null);
out.none = [r.v === stale, r.held];
// a delta with no stamp is current where its mode agrees, else the hold stands
out.unstamped = [AO.modeKept({ unattended: false }, took).held, AO.modeKept({ unattended: true }, took).held === took];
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


def test_a_delta_older_than_the_answered_mode_keeps_the_drawn_mode(probe):
    assert probe["stale"] == [False, "Hand back", "working", True]
    assert probe["own"] == [False, None]
    assert probe["later"] == [True, "Take over", None]
    assert probe["none"] == [True, None]
    assert probe["unstamped"] == [None, True]


def test_the_press_hands_its_answer_to_the_focus_page_which_draws_and_reattaches():
    src = APP_JS.read_text()
    press = src.index("      const res = await act(id, action2 || action, body);")
    wired = 'if (action === "mode" && res && res.mode && typeof AO.modeAnswered === "function") '
    assert wired + "AO.modeAnswered(id, res.mode);" in src[press : press + 400]
    hook = src[src.index("    AO.modeAnswered = (sid, mv) => {") :]
    hook = hook[: hook.index("\n    };\n")]
    for step in ("heldMode = mv;", "render(v);", "AO.remarkPresses(document);", "reattach();"):
        assert step in hook
    # the delta handler takes the hold before it draws or re-attaches
    focus = src.index('      if (ev.event === "session" && ev.id === id) {', src.index("    AO.modeAnswered = "))
    kept = src.index("({ v: ev.session, held: heldMode } = AO.modeKept(ev.session, heldMode));", focus)
    assert kept < src.index("        render(ev.session);", focus)
    assert kept < src.index("if (!!ev.session.unattended !== mode)", focus)
