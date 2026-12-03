"""TD-662, design §4.9b *The director answers what is passed up to it* (*Preferences, in layers*, *Its first read*,
*A level the person sets*), §4.5a (the Settings page's **Director** card, *Inbox row: answered for you*), §4.7
`ao prefs`, §5 `settings.yml` `director:`: the director's fill carries the package's and the person's preferences in
order, the person's *none written* when absent; a change to the person's file is a source change; the level is set
per org and per repo, a repo's override winning for its questions, refused when it is no level; a fill and a sourced
answer of the director carry it; the row draws it, and **Open file** on a preferences source; the card's Save writes
both keys."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import brief, reports
from sessionorc import settings as settings_mod
from sessionorc.client import AgentError, LocalClient
from shiftlead import prefs

PACKAGE_DIRECTOR = Path(prefs.__file__).parent / "briefs" / "director.md"


# -- the fill ---------------------------------------------------------------------------------------------------------


def _layer(tmp_path: Path, text: str | None) -> Path:
    """A layer clone with `shiftlead/preferences.md` holding `text` (None: not written), committed."""
    root = tmp_path / "layer"
    (root / "shiftlead").mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    path = root / "shiftlead" / "preferences.md"
    if text is not None:
        path.write_text(text)
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "prefs"], check=True
        )
    return path


def _made(mine: Path | None, base: Path = PACKAGE_DIRECTOR) -> dict:
    return {
        "base": str(base),
        "slots": {
            "{org}": {"text": "the org"},
            brief.PREFS_SLOT: {"file": str(prefs.PACKAGE)},
            brief.MY_PREFS_SLOT: {"own": str(mine) if mine is not None else None},
        },
    }


@pytest.mark.unit
def test_the_fill_carries_the_package_s_then_the_person_s_preferences(tmp_path):
    mine = _layer(tmp_path, "## Spending\n\n- Never buy a domain without asking (Paul, 2026-10-13).\n")
    text, sources = brief.fill(_made(mine), merged=False)
    package = prefs.PACKAGE.read_text().strip()
    assert package in text and "Never buy a domain" in text
    assert text.index(package) < text.index("Never buy a domain"), "the package's first, the person's after"
    assert "{preferences}" not in text and "{my_preferences}" not in text
    paths = [s["path"] for s in sources]
    assert paths == [str(PACKAGE_DIRECTOR), str(prefs.PACKAGE), str(mine)]
    assert sources[-1]["layer"] == "own", "read from the clone's working tree, as rule 7 reads it again"


@pytest.mark.unit
@pytest.mark.parametrize("how", ["no layer", "not written", "empty"])
def test_the_person_s_file_absent_fills_none_written(tmp_path, how):
    mine = None if how == "no layer" else _layer(tmp_path, "" if how == "empty" else None)
    text, sources = brief.fill(_made(mine), merged=False)
    assert f"### The person's own\n\n{brief.NONE_WRITTEN}" in text
    assert [s["path"] for s in sources] == [str(PACKAGE_DIRECTOR), str(prefs.PACKAGE)]


@pytest.mark.unit
def test_a_change_to_the_person_s_file_is_a_source_change(tmp_path):
    mine = _layer(tmp_path, "## Risk\n\n- Prefer a revert.\n")
    base = tmp_path / "director.md"  # outside any checkout: read as it is, as rule 7 reads it
    base.write_text(PACKAGE_DIRECTOR.read_text())
    rec = brief.record(_made(mine, base), merged=False)
    assert rec is not None and brief.changed(rec)[0] == []
    mine.write_text("## Risk\n\n- Prefer a revert, and say so.\n")  # an edit not yet committed is read too
    assert brief.changed(rec)[0] == [str(mine)]


@pytest.mark.unit
def test_a_director_record_written_before_the_slots_fills_them_still(tmp_path):
    """A record whose `prompt_from` names `{org}` alone (written before TD-662) is filled with the package's file and
    the person's as not written, never the brace words."""
    text, sources = brief.fill({"base": str(PACKAGE_DIRECTOR), "slots": {"{org}": {"text": "the org"}}}, merged=False)
    assert "{preferences}" not in text and "{my_preferences}" not in text
    assert prefs.PACKAGE.read_text().strip() in text and brief.NONE_WRITTEN in text
    assert [s["path"] for s in sources] == [str(PACKAGE_DIRECTOR), str(prefs.PACKAGE)]


@pytest.mark.unit
def test_the_package_s_preferences_have_the_topic_headings():
    heads = [line[3:] for line in prefs.PACKAGE.read_text().splitlines() if line.startswith("## ")]
    assert heads == ["Spending", "Scope", "Risk", "Style", "Always ask me", "Permissions"]


@pytest.mark.unit
def test_director_md_states_the_order_the_floor_the_levels_and_the_citation():
    text = PACKAGE_DIRECTOR.read_text()
    for words in (
        "{preferences}",
        "{my_preferences}",
        "A floor no layer lowers",
        "conservative",
        "extrapolate",
        "liberal",
        "preferences (person) § Spending",
        "You never read `~/.shiftlead`",
        "*Permissions*",
    ):
        assert words in text, words


# -- the level --------------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_level_is_the_org_s_and_a_repo_s_override_wins_for_its_questions():
    doc = {"director": {"level": "extrapolate"}, "repos": {"alpha": {"director": {"level": "liberal"}}}}
    assert settings_mod.level(doc, "alpha") == "liberal"
    assert settings_mod.level(doc, "beta") == "extrapolate"
    assert settings_mod.level(doc, None) == "extrapolate"
    assert settings_mod.level({}, "alpha") == "conservative", "the default"
    assert settings_mod.director({}) == {"level": "conservative", "groom": "7d", "repos": {}}
    # a hand edit that is no level is read as absent
    assert settings_mod.level({"director": {"level": "bold"}}, None) == "conservative"


@pytest.mark.unit
@pytest.mark.parametrize(
    "value,ok",
    [({"level": "liberal"}, True), ({"groom": "off"}, True), ({"groom": "36h"}, True), ({"level": "bold"}, False),
     ({"groom": "weekly"}, False), ({"watch": "1h"}, False)],
)  # fmt: skip
def test_parse_director_takes_a_level_and_a_duration_or_off(value, ok):
    if ok:
        assert settings_mod.parse_director(value) == value
    else:
        with pytest.raises(ValueError):
            settings_mod.parse_director(value)


@pytest.mark.integration
async def test_set_settings_writes_the_level_per_org_and_per_repo_and_refuses_a_bad_one(agent):
    await park_ticks(agent)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="director.level is conservative, extrapolate, liberal"):
            await person.call("set_settings", director={"level": "bold"})
        with pytest.raises(AgentError, match="director.level"):
            await person.call("set_settings", repos={"alpha": {"director": {"level": "bold"}}})
        with pytest.raises(AgentError, match="unknown key"):
            await person.call("set_settings", director={"style": "x"})
        got = await person.call(
            "set_settings",
            director={"level": "extrapolate", "groom": "off"},
            repos={"alpha": {"director": {"level": "liberal"}}},
        )
        assert got["director"] == {"level": "extrapolate", "groom": "off", "repos": {"alpha": "liberal"}}
        doc = settings_mod.load()
        assert doc["director"] == {"level": "extrapolate", "groom": "off"}
        assert doc["repos"]["alpha"] == {"director": {"level": "liberal"}}
        assert (await person.call("settings"))["director"]["repos"] == {"alpha": "liberal"}
        # *as the org*: the override cleared, and a groom cleared back to its default
        got = await person.call("set_settings", director={"groom": None}, repos={"alpha": {"director": None}})
        assert got["director"] == {"level": "extrapolate", "groom": "7d", "repos": {}}
        async with LocalClient(caller="ao-x") as session:
            with pytest.raises(AgentError):
                await session.call("set_settings", director={"level": "liberal"})


# -- the level on a fill and on an answer -----------------------------------------------------------------------------

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


async def _make(person, tmp_path, name: str, **kw) -> str:
    (tmp_path / name).mkdir(exist_ok=True)
    return (await person.call("create", **{**SHELL, "name": name, "dir": str(tmp_path / name), **kw}))["id"]


@pytest.mark.integration
async def test_a_director_s_fill_and_its_sourced_answer_carry_the_level_in_force(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    alpha = tmp_path / "alpha"
    (alpha / ".shiftlead").mkdir(parents=True)
    agent._repos = {str(alpha): {"name": "alpha"}}
    real = agent._record_repo

    async def stamped(r):
        return "alpha" if r is not None and r.name == "w" else await real(r)

    monkeypatch.setattr(agent, "_record_repo", stamped)
    async with LocalClient() as person:
        await person.call(
            "set_settings", director={"level": "extrapolate"}, repos={"alpha": {"director": {"level": "liberal"}}}
        )
        w = await _make(person, tmp_path, "w", team="ao-grind")
        tl = await _make(person, tmp_path, "tl", team="ao-grind")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, text="squash or merge?", kind="ask"))["entry"]
            await tc.call("pass_up", id=q["id"], recommend="squash")
            rd = agent.sessions[d]
            due = agent._seat_due(rd, datetime.now(UTC), [rd])
            said = agent._director_reads(rd, due)
            assert said.startswith("[shiftlead] at liberal for alpha"), said
            assert f"its preferences: {alpha / '.shiftlead' / 'preferences.md'}" in said
            # a question with no repo reads the org's level
            assert agent._director_reads(rd, {"by": "asks", "ask": "m-none"}) == "[shiftlead] at extrapolate"
            await dc.call("msg", reply_to=q["id"], kind="reply", text="squash", source="preferences (person) § Style")
            fyi = [e for e in agent.person_inbox if e.answered]
            assert len(fyi) == 1 and fyi[0].answered["level"] == "liberal", "the repo's override wins"
            assert fyi[0].answered["answerer"] == d
            # a sourced answer by a session that is not the director carries no level
            q2 = (await wc.call("msg", to=tl, text="rebase or merge?", kind="ask"))["entry"]
            await tc.call("msg", reply_to=q2["id"], kind="reply", text="rebase", source="cadence §4")
            other = [e for e in agent.person_inbox if e.answered and e.answered.get("answerer") == tl]
            assert len(other) == 1 and "level" not in other[0].answered
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


# -- the listing, `ao prefs`, and Open file ---------------------------------------------------------------------------


@pytest.mark.unit
def test_the_listing_is_package_then_yours_then_each_repo(tmp_path, monkeypatch):
    mine = _layer(tmp_path, "- mine\n")
    monkeypatch.setattr(prefs, "own", lambda roots=None: (mine, ""))
    a, b = tmp_path / "alpha", tmp_path / "beta"
    (a / ".shiftlead").mkdir(parents=True)
    (a / ".shiftlead" / "preferences.md").write_text("- alpha's\n")
    b.mkdir()
    got = [(x.who, x.path, x.exists) for x in prefs.listing([a, b])]
    assert got == [
        ("package", prefs.PACKAGE, True),
        ("yours", mine, True),
        ("alpha", a / prefs.REPO_REL, True),
        ("beta", b / prefs.REPO_REL, False),
    ]
    assert "last committed" in prefs.listing([])[1].note


@pytest.mark.unit
def test_with_no_layer_yours_names_why(tmp_path, monkeypatch):
    from shiftlead import layers

    monkeypatch.setattr(layers, "listing", lambda *a, **kw: [])
    monkeypatch.setattr(layers, "preferences", lambda roots: None)
    got = prefs.listing([])[1]
    assert (got.who, got.path, got.exists, got.note) == ("yours", None, False, layers.NO_LAYER)


@pytest.mark.unit
def test_a_preferences_source_names_its_file(tmp_path, monkeypatch):
    mine = tmp_path / "layer" / "shiftlead" / "preferences.md"
    monkeypatch.setattr(prefs, "own", lambda roots=None: (mine, ""))
    alpha = tmp_path / "alpha"
    assert prefs.source_file("preferences (package) § Risk", [alpha]) == str(prefs.PACKAGE)
    assert prefs.source_file("preferences (person) § Spending", [alpha]) == str(mine)
    assert prefs.source_file("alpha/.shiftlead/preferences.md § Scope", [alpha]) == str(alpha / prefs.REPO_REL)
    assert prefs.source_file("gamma/.shiftlead/preferences.md § Scope", [alpha]) is None
    assert prefs.source_file("cadence §4", [alpha]) is None


@pytest.mark.unit
def test_ao_prefs_prints_the_layers_and_the_level(tmp_path, monkeypatch, capsys):
    import argparse

    from shiftlead import cli

    two = [prefs.Layer("package", prefs.PACKAGE, True), prefs.Layer("yours", None, False, "no layer")]
    monkeypatch.setattr(prefs, "listing", lambda roots=None: two)
    doc = {"director": {"level": "extrapolate"}, "repos": {"alpha": {"director": {"level": "liberal"}}}}
    monkeypatch.setattr(settings_mod, "read", lambda: doc)
    assert cli.cmd_prefs(argparse.Namespace(json=False)) == 0
    out = capsys.readouterr().out
    assert f"package: {prefs.PACKAGE}" in out and "yours: no layer" in out
    assert "level: extrapolate" in out and "alpha: liberal" in out and "groom every: 7d" in out


# -- the Settings page's Director card, and the Inbox row -------------------------------------------------------------


@pytest.mark.unit
def test_the_director_card_is_drawn_only_where_the_org_defines_one(tmp_path, monkeypatch):
    from shiftlead.ui import settings_page

    monkeypatch.setattr(prefs, "listing", lambda roots=None: [prefs.Layer("package", prefs.PACKAGE, True)])
    reading = {"level": "extrapolate", "groom": "7d", "repos": {"alpha": "liberal"}}
    assert settings_page.director_card(False, reading, ["/x/alpha"]) == {"read": False}
    got = settings_page.director_card(True, reading, ["/x/alpha", "/x/beta"])
    assert got["read"] and got["level"] == "extrapolate" and got["groom"] == ""
    assert got["repos"] == [{"name": "alpha", "level": "liberal"}, {"name": "beta", "level": ""}]
    assert [lv["name"] for lv in got["levels"]] == list(settings_mod.LEVELS)
    assert got["layers"][0]["who"] == "package"


@pytest.fixture
def client(subprocess_agent):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.mark.unit
def test_the_director_card_is_drawn_and_its_save_writes_both_keys(client, subprocess_agent, monkeypatch):
    from sessionorc.client import call_sync
    from shiftlead import org as orgmod

    two = [prefs.Layer("package", prefs.PACKAGE, True), prefs.Layer("yours", None, False, "no layer")]
    monkeypatch.setattr(prefs, "listing", lambda roots=None: two)
    path = orgmod.org_file()
    before = path.read_text() if path.exists() else None
    try:
        assert 'id="setdirector"' not in client.get("/settings").text, "drawn only where org.yml defines director:"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((before or "") + "\ndirector: {profile: grind}\n")
        page = client.get("/settings").text
        assert 'id="setdirector"' in page and "package defaults" in page and "no layer" in page
        body = {"level": "liberal", "groom": "3d", "repos": {"alpha": "conservative"}}
        assert client.post("/api/settings/director", json=body).json()["ok"]
        got = call_sync("settings")["director"]
        assert got == {"level": "liberal", "groom": "3d", "repos": {"alpha": "conservative"}}
        bad = client.post("/api/settings/director", json={"level": "bold", "groom": "", "repos": {}})
        assert bad.status_code == 400 and "director.level" in bad.json()["detail"]
        # *as the org* clears the repo's pick, an empty groom its default
        assert client.post(
            "/api/settings/director", json={"level": "liberal", "groom": "", "repos": {"alpha": ""}}
        ).json()["ok"]
        assert call_sync("settings")["director"] == {"level": "liberal", "groom": "7d", "repos": {}}
    finally:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(before)
        call_sync("set_settings", director={"level": None, "groom": None})


@pytest.mark.unit
def test_the_answered_row_names_the_level_and_opens_a_preferences_file():
    from shiftlead.ui.common import templates

    tpl = templates.env.from_string('{% from "inbox_row.html" import answered %}{{ answered(e, "answered") }}')
    e = {
        "id": "m-1",
        "from": "ao-director",
        "from_name": "director",
        "answered": {
            "question": "squash?",
            "asker": "ao-w",
            "answerer": "ao-director",
            "source": "preferences (package) § Style",
            "level": "extrapolate",
        },
        "pref_file": str(prefs.PACKAGE),
        "text": "squash",
    }
    got = tpl.render(e=e, origin="", fold_open=False)
    assert "· at extrapolate" in got and "Open file" in got
    e["answered"] = {**e["answered"], "level": None}
    e["pref_file"] = ""
    got = tpl.render(e=e, origin="", fold_open=False)
    assert "· at" not in got and "Open file" not in got
