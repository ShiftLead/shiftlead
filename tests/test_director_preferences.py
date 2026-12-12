"""TD-662, design §4.9b *The director answers what is passed up to it* (*Preferences, in layers*, *Its first read*,
*A level the person sets*), §4.5a (the Settings page's **Director** card, *Inbox row: answered for you*), §4.7
`ao prefs`, §5 `settings.yml` `director:`: the director's fill carries the package's and the person's preferences in
order, the person's *none written* when absent; a change to the person's file is a source change; the level is set
per org and per repo, a repo's override winning for its questions, refused when it is no level; a fill and a sourced
answer of the director carry it; the row draws it, and **Open file** on a preferences source; the card's Save writes
both keys."""

from __future__ import annotations

import asyncio
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks, wait_state
from test_permission_rules import _hook, rulestub  # noqa: F401 — the fixture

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
    the person's as not read — the record names no reading of their layers — never as none written, nor the brace
    words (a repo's prompts seat on `director.md` fills the same way)."""
    text, sources = brief.fill({"base": str(PACKAGE_DIRECTOR), "slots": {"{org}": {"text": "the org"}}}, merged=False)
    assert "{preferences}" not in text and "{my_preferences}" not in text
    assert prefs.PACKAGE.read_text().strip() in text
    assert f"### The person's own\n\nnot read — {brief.NO_READING}." in text
    assert f"### The person's own\n\n{brief.NONE_WRITTEN}" not in text
    assert [s["path"] for s in sources] == [str(PACKAGE_DIRECTOR), str(prefs.PACKAGE)]


@pytest.mark.unit
def test_the_layers_not_read_are_named_in_the_preferences_place_never_none_written():
    """§4.8 *A listing that fails*: the slot's `why` fills *not read — <words>*, and nothing reads as no layer set."""
    made = _made(None)
    made["slots"][brief.MY_PREFS_SLOT] = {"own": None, "why": "agent-cadence's layer listing did not run: boom"}
    text, sources = brief.fill(made, merged=False)
    assert "### The person's own\n\nnot read — agent-cadence's layer listing did not run: boom." in text
    assert f"### The person's own\n\n{brief.NONE_WRITTEN}" not in text
    assert [s["path"] for s in sources] == [str(PACKAGE_DIRECTOR), str(prefs.PACKAGE)]


@pytest.mark.unit
def test_own_spec_keeps_the_listing_s_words_and_no_source_and_drops_no_layer(tmp_path, monkeypatch):
    from shiftlead import layers

    def failing(roots):
        raise layers.ListingError("the listing exited 2: no such file")

    def nosource(roots):
        raise layers.NoSource(layers.NO_SOURCE)

    monkeypatch.setattr(layers, "preferences", failing)
    assert prefs.own_spec([]) == {"own": None, "why": "the listing exited 2: no such file"}
    monkeypatch.setattr(layers, "preferences", nosource)
    assert prefs.own_spec([]) == {"own": None, "why": layers.NO_SOURCE}
    monkeypatch.setattr(layers, "preferences", lambda roots: None)
    monkeypatch.setattr(layers, "listing", lambda *a, **kw: [])
    assert prefs.own_spec([]) == {"own": None}
    mine = tmp_path / "layer" / "shiftlead" / "preferences.md"
    monkeypatch.setattr(layers, "preferences", lambda roots: mine)
    assert prefs.own_spec([]) == {"own": str(mine)}


@pytest.mark.unit
def test_a_failed_listing_at_the_director_s_start_is_named_in_its_slot_and_on_its_seat(tmp_path, monkeypatch):
    """The finding of #5138's review: the director's start kept `{own: None}` on a failed listing, so its brief read
    *none written*; the slot and the seat now carry the listing's words."""
    from test_director_on_login import ORDER, _org

    from sessionorc import teamstore
    from shiftlead import layers, teams

    def failing(roots):
        raise layers.ListingError("agent-cadence's layer listing did not run: timed out")

    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    monkeypatch.setattr(layers, "preferences", failing)
    p = teams.director_create(_org(tmp_path, monkeypatch, {"model": "opus", "logins": ORDER}))
    spec = {"own": None, "why": "agent-cadence's layer listing did not run: timed out"}
    assert p["prompt_from"]["slots"][brief.MY_PREFS_SLOT] == spec and p["seat"]["prefs"] == spec
    assert "not read — agent-cadence's layer listing did not run: timed out" in p["prompt"]
    assert f"### The person's own\n\n{brief.NONE_WRITTEN}" not in p["prompt"]


class _Home:
    def __init__(self, *records):
        self.records, self.calls = list(records), []

    def __call__(self, method, **params):
        self.calls.append((method, params))
        if method == "list":
            return list(self.records)
        if method == "create":
            return {"id": "ao-director"}
        raise AssertionError(method)


def _director(state: str = "closed", prefs_spec=None, **kw) -> dict:
    seat = {"trigger": "prompt", **({"prefs": prefs_spec} if prefs_spec is not None else {})}
    return {
        "id": "ao-director", "name": "director", "state": state, "seat": seat, "seat_model": "opus",
        "login_list": ["hookstub:first", "hookstub:second"], **kw,
    }  # fmt: skip


@pytest.mark.unit
@pytest.mark.parametrize(
    ("had", "now", "rewritten"),
    [
        (None, {"own": None}, True),  # written by TD-642, before the slot: its fill never read the person's file
        ({"own": None}, {"own": "/l/shiftlead/preferences.md"}, True),  # a layer set since
        ({"own": None, "why": "timed out"}, {"own": "/l/shiftlead/preferences.md"}, True),  # the listing answers
        ({"own": None, "why": "timed out"}, {"own": None}, True),
        # a reading that failed never replaces a record that carries one: its fill still reads the file at its path
        ({"own": "/l/shiftlead/preferences.md"}, {"own": None, "why": "timed out"}, False),
        ({"own": None}, {"own": None, "why": "timed out"}, False),
        (None, {"own": None, "why": "timed out"}, True),  # one with no reading at all takes the failure's words
        ({"own": None, "why": "timed out"}, {"own": None, "why": "exited 2"}, False),  # failing again: no churn
        ({"own": "/l/shiftlead/preferences.md"}, {"own": "/l/shiftlead/preferences.md"}, False),
    ],
)
def test_an_ended_director_record_on_stale_preferences_is_written_again_its_mail_kept(
    tmp_path, monkeypatch, had, now, rewritten
):
    from test_director_on_login import ORDER, _org

    from sessionorc import teamstore
    from shiftlead import stage_seats

    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    monkeypatch.setattr(prefs, "own_spec", lambda roots=None: dict(now))
    org = _org(tmp_path, monkeypatch, {"model": "opus", "logins": ORDER})
    home = _Home(_director(prefs_spec=had))
    got = stage_seats.write_director(home, org)
    creates = [params for m, params in home.calls if m == "create"]
    if rewritten:
        assert got == ["director: written again with the person's preferences as they read now"]
        assert len(creates) == 1 and creates[0]["keep_mail"] is True
        assert creates[0]["seat"]["prefs"] == now
        assert creates[0]["prompt_from"]["slots"][brief.MY_PREFS_SLOT] == now
    else:
        assert got == [] and creates == []
    # a live director waits until its session ends
    live = _Home(_director("working", prefs_spec=had))
    assert stage_seats.write_director(live, org) == [] and not any(m == "create" for m, _ in live.calls)


_HELD = {
    "suspended": {"suspended": {"at": "2026-12-01T00:00:00Z", "by": "person", "why": "identity alarm"}},
    "ceiling held": {"restart_ceiling": {"at": "2026-12-01T00:00:00Z", "count": 3, "why": "fill", "held": True}},
    "ceiling": {"restart_ceiling": {"at": "2026-12-01T00:00:00Z", "count": 3}},
    "causes": {"seat_filled": [{"by": "prompt", "member": "ao-x", "at": "2026-12-01T00:00:00Z"}]},
}


@pytest.mark.unit
@pytest.mark.parametrize("held", sorted(_HELD))
@pytest.mark.parametrize("why", ["preferences", "model"])
def test_an_ended_director_a_person_holds_is_never_written_again(tmp_path, monkeypatch, held, why):
    """§4.8a, §6 rule 3: a suspended director record, one past its restart ceiling (a held fill ceiling among them),
    or one remembering the causes it was filled for, is never written again by the stage pass — on stale preferences
    or on another model — from the home's list or from the pass's snapshot; the pass's `create` has no caller and would
    lift a suspension as a person's. Its suspension, ceiling and causes stay as they are."""
    from test_director_on_login import ORDER, _org

    from sessionorc import teamstore
    from sessionorc.models import Session
    from shiftlead import stage_seats

    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    monkeypatch.setattr(prefs, "own_spec", lambda roots=None: {"own": "/l/shiftlead/preferences.md"})
    org = _org(tmp_path, monkeypatch, {"model": "opus", "logins": ORDER})
    model = "sonnet" if why == "model" else "opus"
    rec = _director(prefs_spec=None if why == "preferences" else {"own": "/l/shiftlead/preferences.md"}, **_HELD[held])
    rec["seat_model"] = model
    home = _Home(rec)
    assert stage_seats.write_director(home, org) == []
    assert not any(m == "create" for m, _ in home.calls)
    base = {"id": "ao-director", "name": "director", "kind": "interactive", "adapter": "hookstub", "dir": "/d"}
    snap = Session(**base, state="closed", seat=rec["seat"], seat_model=model, login_list=ORDER, **_HELD[held])
    quiet = _Home(rec)
    assert stage_seats.write_director(quiet, org, {snap.id: snap}) == [] and quiet.calls == []
    # once a person has lifted it (its marks gone), the next pass writes it again
    home = _Home(_director(prefs_spec=None))
    assert stage_seats.write_director(home, org) == [
        "director: written again with the person's preferences as they read now"
    ]


@pytest.mark.unit
@pytest.mark.parametrize("ended", ["exited", "closed"])  # TD-2699: both ended states are looked for in the snapshot
def test_the_pass_graph_with_an_ended_director_on_stale_preferences_asks_the_home(tmp_path, monkeypatch, ended):
    from test_director_on_login import ORDER, _org

    from sessionorc import teamstore
    from sessionorc.models import Session
    from shiftlead import stage_seats

    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    org = _org(tmp_path, monkeypatch, {"model": "opus", "logins": ORDER})
    base = {"id": "ao-director", "name": "director", "kind": "interactive", "adapter": "hookstub", "dir": "/d"}
    old = Session(**base, state=ended, seat={"trigger": "prompt"}, seat_model="opus", login_list=ORDER)
    home = _Home(_director(ended))
    got = stage_seats.write_director(home, org, {old.id: old})
    assert got == ["director: written again with the person's preferences as they read now"]
    # a live one reads no preferences at all: nothing is asked of the home, and no listing is run
    monkeypatch.setattr(prefs, "own_spec", lambda roots=None: pytest.fail("listed with no ended director"))
    live = Session(**base, state="working", seat={"trigger": "prompt"}, seat_model="opus", login_list=ORDER)
    quiet = _Home(_director("working"))
    assert stage_seats.write_director(quiet, org, {live.id: live}) == [] and quiet.calls == []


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
    assert settings_mod.director({}) == {
        "level": "conservative",
        "groom": "7d",
        "work": "off",
        "watch": "1h",
        "delegate": [],
        "merge_paths": "docs",
        "review": "none",
        "digest_at": "08:00",
        "repos": {},
    }
    # a hand edit that is no level is read as absent
    assert settings_mod.level({"director": {"level": "bold"}}, None) == "conservative"


@pytest.mark.unit
@pytest.mark.parametrize(
    "value,ok",
    [({"level": "liberal"}, True), ({"groom": "off"}, True), ({"groom": "36h"}, True), ({"level": "bold"}, False),
     ({"groom": "weekly"}, False), ({"watch": "1h"}, True), ({"work": "on"}, True),
     ({"delegate": ["merge"]}, True), ({"delegate": ["direct"]}, True), ({"delegate": ["decide"]}, True),
     ({"delegate": ["approve"]}, False),
     ({"merge_paths": "docs"}, True),
     ({"merge_paths": ["docs/notes/**"]}, True), ({"merge_paths": []}, False), ({"review": "each"}, True),
     ({"review": "weekly"}, False), ({"digest_at": "07:30"}, True), ({"digest_at": "25:00"}, False)],
)  # fmt: skip
def test_parse_director_takes_a_level_and_a_duration_or_off(value, ok):
    if ok:
        assert settings_mod.parse_director(value) == value
    else:
        with pytest.raises(ValueError):
            settings_mod.parse_director(value)


@pytest.mark.unit
def test_a_hand_written_groom_off_reads_as_off_not_the_default(tmp_path):
    """TD-2696, §5 (a hand edit is read on the next tick): an unquoted `groom: off` in `settings.yml` is YAML's
    boolean False, which `director()` reads as *off*, never as absent and so the default `7d`."""
    path = tmp_path / "settings.yml"
    path.write_text("director:\n  groom: off\n")
    doc = settings_mod.load(path)
    assert doc["director"]["groom"] is False, "the file's off is YAML's boolean, as a hand edit writes it"
    assert settings_mod.director(doc)["groom"] == "off"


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
        assert got["director"] == {
            "level": "extrapolate",
            "groom": "off",
            "work": "off",
            "watch": "1h",
            "delegate": [],
            "merge_paths": "docs",
            "review": "none",
            "digest_at": "08:00",
            "repos": {"alpha": "liberal"},
        }
        doc = settings_mod.load()
        assert doc["director"] == {"level": "extrapolate", "groom": "off"}
        assert doc["repos"]["alpha"] == {"director": {"level": "liberal"}}
        assert (await person.call("settings"))["director"]["repos"] == {"alpha": "liberal"}
        # *as the org*: the override cleared, and a groom cleared back to its default
        got = await person.call("set_settings", director={"groom": None}, repos={"alpha": {"director": None}})
        assert got["director"] == {
            "level": "extrapolate",
            "groom": "7d",
            "work": "off",
            "watch": "1h",
            "delegate": [],
            "merge_paths": "docs",
            "review": "none",
            "digest_at": "08:00",
            "repos": {},
        }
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
            said = await agent._director_reads(rd, due)
            assert said.startswith("[shiftlead] at liberal for alpha"), said
            assert f"its preferences: {alpha / '.shiftlead' / 'preferences.md'}" in said
            assert said.endswith("\n[shiftlead] levels: the org at extrapolate; alpha at liberal"), said
            # a question with no repo reads the org's level
            assert (await agent._director_reads(rd, {"by": "asks", "ask": "m-none"})).splitlines() == [
                "[shiftlead] at extrapolate",
                "[shiftlead] levels: the org at extrapolate; alpha at liberal",
            ]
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


@pytest.mark.integration
async def test_a_prompt_fill_carries_the_member_s_level_and_the_levels_line(agent, tmp_path, monkeypatch):
    """Step 6 of the entry: *a prompt fill carries the level*, through `_fill` itself — the line under *filled for* is
    the member's repo's, and the levels line under it every override's, so another repo's prompt the run reads is
    judged at its own level."""
    await park_ticks(agent)
    # beta's checkout is registered under another name than its directory's (TD-1509), and the member's record
    # names no repo: its directory alone places it, by the registry's name, as its mail's stamp does
    alpha, beta = tmp_path / "alpha", tmp_path / "beta-src"
    for root in (alpha, beta):
        (root / ".shiftlead").mkdir(parents=True)
    agent._repos = {str(alpha): {"name": "alpha"}, str(beta): {"name": "beta"}}
    (tmp_path / "home" / "repos.txt").write_text(f"{alpha}\n{beta}\n")
    seen: list[dict] = []

    async def replay(s, why, **kw):
        seen.append(kw)

    monkeypatch.setattr(agent, "_replay", replay)
    monkeypatch.setattr(agent, "_unfillable_word", lambda *a: None)
    monkeypatch.setattr(agent, "_builtin_login", AsyncMock(return_value={}))
    async with LocalClient() as person:
        await person.call(
            "set_settings",
            director={"level": "conservative"},
            repos={"alpha": {"director": {"level": "liberal"}}, "beta": {"director": {"level": "extrapolate"}}},
        )
        w = await _make(person, tmp_path, "w", team="ao-grind", dir=str(beta))
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        agent.sessions[w].repo = None
        rd = agent.sessions[d]
        rd.seat_due = {"by": "prompt", "member": w, "at": "2026-12-03T00:00:00+00:00"}
        await agent._fill(rd, datetime.now(UTC), [rd])
        assert len(seen) == 1
        lines = seen[0]["closing"].splitlines()
        assert lines[0] == f"[shiftlead] you are filled for: prompt — {w}"
        assert (
            lines[1]
            == f"[shiftlead] at extrapolate for beta; its preferences: {beta / '.shiftlead' / 'preferences.md'}"
        )
        assert lines[2] == "[shiftlead] levels: the org at conservative; alpha at liberal; beta at extrapolate"
        # a seat on another trigger is told no level
        rd.seat = {"trigger": "team"}
        await agent._fill(rd, datetime.now(UTC), [rd])
        assert "levels" not in seen[-1]["closing"]
        for sid in (w, d):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_the_director_s_answer_to_a_prompt_carries_the_member_s_repo_level(
    agent,
    rulestub,  # noqa: F811 — the fixture, imported above
    tmp_path,
):
    """`answered.level` on a prompt the director decided by `permit`: the member's repo's override, else the org's;
    none for a session that is no director. The member's record names no repo and its checkout is registered under
    another name than its directory's (TD-1509): its directory places it, by the registry's name."""
    await park_ticks(agent)  # the readings stand as set: a tick would re-read the registry under its own names
    alpha = tmp_path / "alpha-src"
    for name in ("alpha-src", "d", "o"):
        (tmp_path / name).mkdir()
    agent._repos = {str(alpha): {"name": "alpha"}}
    (tmp_path / "home" / "repos.txt").write_text(f"{alpha}\n")
    async with LocalClient() as c:
        await c.call(
            "set_settings", director={"level": "extrapolate"}, repos={"alpha": {"director": {"level": "liberal"}}}
        )
        w = (await c.call("create", name="w", dir=str(alpha), adapter="rulestub", unattended=True))["id"]
        o = (await c.call("create", name="o", dir=str(tmp_path / "o"), adapter="rulestub", unattended=True))["id"]
        d = (
            await c.call(
                "create", name="director", dir=str(tmp_path / "d"), adapter="rulestub", unattended=True,
                capabilities=["permit"], seat={"trigger": "prompt"}, prompt="brief",
            )
        )["id"]  # fmt: skip
        agent.sessions[w].repo = None
        async with LocalClient(caller=d) as dc:
            for sid, tu in ((w, "t1"), (o, "t2")):
                task = asyncio.create_task(_hook(sid, "Bash", "pdm run test", tu))
                await wait_state(c, sid, "needs-you")
                await dc.call("decide", id=sid, tool_use_id=tu, behavior="allow", reason="its own test run")
                await task
        fyi = {e.answered["asker"]: e.answered for e in agent.person_inbox if e.answered}
        assert fyi[w]["level"] == "liberal", "the member's repo's override"
        assert fyi[o]["level"] == "extrapolate", "a session of no repo: the org's"
        for sid in (w, o, d):
            await c.call("kill", id=sid)


@pytest.mark.integration
async def test_a_repo_s_prompts_seat_answers_carry_no_level(
    agent,
    rulestub,  # noqa: F811 — the fixture, imported above
    tmp_path,
):
    """TD-2695: a repo's prompts seat is on the `prompt` trigger too, but the level is the director's (§4.9b *A level
    the person sets*): its sourced answer to an ask and its `permit` answer to a prompt both leave the row's level
    out, so dropping either writer's `builtin` condition fails here."""
    await park_ticks(agent)
    for name in ("w", "p"):
        (tmp_path / name).mkdir()
    async with LocalClient() as c:
        await c.call("set_settings", director={"level": "conservative"})
        w = (
            await c.call(
                "create", name="w", dir=str(tmp_path / "w"), adapter="rulestub", unattended=True, team="ao-grind"
            )
        )["id"]
        p = (
            await c.call(
                "create", name="prompts-r", dir=str(tmp_path / "p"), adapter="rulestub", unattended=True,
                capabilities=["permit"], seat={"trigger": "prompt"}, prompt="brief", team="ao-grind",
            )
        )["id"]  # fmt: skip
        agent.sessions[p].builtin = "prompts"
        agent.sessions[p].repo = agent.sessions[w].repo = str(tmp_path / "alpha")  # its permit reaches its repo's
        async with LocalClient(caller=w) as wc, LocalClient(caller=p) as pc:
            # a sourced answer to an ask put to it (agent_mail's answered FYI); a sourced answer by a session on no
            # prompt trigger carries none either, so the level's absence here is the seat's `builtin` alone
            q = (await wc.call("msg", to=p, text="squash or merge?", kind="ask"))["entry"]
            await pc.call("msg", reply_to=q["id"], kind="reply", text="squash", source="cadence §4")
            sourced = [e.answered for e in agent.person_inbox if e.answered and e.answered.get("answerer") == p]
            assert len(sourced) == 1 and "level" not in sourced[0], sourced
            # a prompt it decides by `permit` (agent_hook's _answered_by_director)
            task = asyncio.create_task(_hook(w, "Bash", "pdm run test", "t1"))
            await wait_state(c, w, "needs-you")
            await pc.call("decide", id=w, tool_use_id="t1", behavior="allow", reason="its own test run")
            await task
        decided = [e.answered for e in agent.person_inbox if e.answered and e.answered.get("question") != q["text"]]
        assert len(decided) == 1 and decided[0]["answerer"] == p and "level" not in decided[0], decided
        for sid in (w, p):
            await c.call("kill", id=sid)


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


def _commit(root: Path, name: str) -> None:
    (root / name).write_text(name)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name], check=True
    )


@pytest.mark.unit
def test_clone_state_reads_not_pushed_and_behind_against_the_upstream(tmp_path):
    """TD-2698, §4.5a **Director** card, §4.7 `ao prefs`: a layer clone one commit ahead of its upstream and one
    behind it, as last fetched, reads *1 not pushed* and *1 behind* beside its last commit's date; level with its
    upstream it reads neither."""
    origin, other = tmp_path / "origin.git", tmp_path / "other"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    mine = _layer(tmp_path, "- mine\n")
    root = mine.parent.parent
    subprocess.run(["git", "-C", str(root), "branch", "-qM", "main"], check=True)
    subprocess.run(["git", "-C", str(root), "remote", "add", "origin", str(origin)], check=True)
    subprocess.run(["git", "-C", str(root), "push", "-q", "-u", "origin", "main"], check=True)
    level = prefs.clone_state(mine)
    assert level.startswith("last committed ") and "not pushed" not in level and "behind" not in level
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    _commit(other, "theirs")
    subprocess.run(["git", "-C", str(other), "push", "-q"], check=True)
    _commit(root, "ours")
    subprocess.run(["git", "-C", str(root), "fetch", "-q"], check=True)
    got = prefs.clone_state(mine)
    assert got.startswith("last committed ")
    assert got.endswith(", 1 not pushed, 1 behind")


@pytest.mark.unit
def test_with_no_layer_yours_names_why(tmp_path, monkeypatch):
    from shiftlead import layers

    monkeypatch.setattr(layers, "listing", lambda *a, **kw: [])
    monkeypatch.setattr(layers, "preferences", lambda roots: None)
    got = prefs.listing([])[1]
    assert (got.who, got.path, got.exists, got.note) == ("yours", None, False, layers.NO_LAYER)


def _layers_three(tmp_path: Path, monkeypatch, followed_text: str | None) -> tuple:
    """Two own layers then a followed one, as agent-cadence lists them, with `preferences.md` written in none of
    the own ones; the followed one is a committed clone holding `followed_text` at its pin (None: not written)."""
    from shiftlead import layers

    first, second = tmp_path / "own-a", tmp_path / "own-b"
    first.mkdir()
    second.mkdir()
    froot = _layer(tmp_path, followed_text).parent.parent
    ref = "HEAD" if followed_text is not None else "deadbeef"
    got = [
        layers.Layer(root=first, kind="own", ref=None, commit=None),
        layers.Layer(root=second, kind="own", ref=None, commit=None),
        layers.Layer(root=froot, kind="followed", ref=ref, commit=None),
    ]
    monkeypatch.setattr(layers, "listing", lambda *a, **kw: list(got))
    return first, second, froot


@pytest.mark.unit
@pytest.mark.parametrize("followed_text", [None, "- a followed layer's\n"], ids=["none-written", "followed-written"])
def test_own_with_none_written_names_the_last_own_layer_never_a_followed_one(tmp_path, monkeypatch, followed_text):
    """TD-2697, §4.9b *Preferences, in layers*: unwritten, the person's file is named where the last own layer would
    hold it — so the card can offer to create it — and a followed layer's file, written or not, is never theirs."""
    first, second, froot = _layers_three(tmp_path, monkeypatch, followed_text)
    want = second / "shiftlead" / "preferences.md"
    assert prefs.own([]) == (want, "")
    assert prefs.own_spec([]) == {"own": str(want)}
    assert prefs.listing([])[1].path == want
    assert prefs.source_file("preferences (person) § Spending", []) == str(want)
    followed = str(froot / "shiftlead" / "preferences.md")
    assert followed not in {str(prefs.own([])[0]), prefs.own_spec([])["own"]}


@pytest.mark.unit
def test_own_with_the_first_own_layer_written_names_that_file(tmp_path, monkeypatch):
    first, second, _froot = _layers_three(tmp_path, monkeypatch, "- a followed layer's\n")
    (first / "shiftlead").mkdir()
    (first / "shiftlead" / "preferences.md").write_text("- mine\n")
    assert prefs.own([]) == (first / "shiftlead" / "preferences.md", "")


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

    beta = tmp_path / "beta" / prefs.REPO_REL
    two = [
        prefs.Layer("package", prefs.PACKAGE, True),
        prefs.Layer("yours", None, False, "no layer"),
        prefs.Layer("beta", beta, False),
    ]
    monkeypatch.setattr(prefs, "listing", lambda roots=None: two)
    doc = {"director": {"level": "extrapolate"}, "repos": {"alpha": {"director": {"level": "liberal"}}}}
    monkeypatch.setattr(settings_mod, "read", lambda: doc)
    assert cli.cmd_prefs(argparse.Namespace(json=False)) == 0
    out = capsys.readouterr().out
    assert f"package: {prefs.PACKAGE}" in out and "yours: no layer" in out
    assert f"beta: {beta} · none written\n" in out, "TD-2698: an unwritten repo layer says so"
    assert f"package: {prefs.PACKAGE}\n" in out, "a written layer says nothing of it"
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
    # a checkout registered under another name is drawn, and so saved, under the registry's name (TD-1509)
    got = settings_page.director_card(True, reading, ["/x/alpha-src", "/x/beta"], {"alpha": "/x/alpha-src"})
    assert got["repos"] == [{"name": "alpha", "level": "liberal"}, {"name": "beta", "level": ""}]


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
    from sessionorc import hosts

    path = orgmod.org_file()
    before = path.read_text() if path.exists() else None
    roster = hosts.default_repos_registry()
    roster_before = roster.read_text() if roster.exists() else None
    alpha = roster.parent / "director-card" / "alpha"
    alpha.mkdir(parents=True, exist_ok=True)
    try:
        assert 'id="setdirector"' not in client.get("/settings").text, "drawn only where org.yml defines director:"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((before or "") + "\ndirector: {profile: grind}\n")
        roster.write_text((roster_before or "") + f"{alpha}\n")
        page = client.get("/settings").text
        assert 'id="setdirector"' in page and "package defaults" in page and "no layer" in page
        # a repo's pick is a named field, so the card's Save row (which reads named fields) sees a change to it
        assert 'class="input setin setdirlevel" name="director_repo_alpha"' in page
        body = {"level": "liberal", "groom": "3d", "repos": {"alpha": "conservative"}}
        assert client.post("/api/settings/director", json=body).json()["ok"]
        got = call_sync("settings")["director"]
        assert got == {
            "level": "liberal",
            "groom": "3d",
            "work": "off",
            "watch": "1h",
            "delegate": [],
            "merge_paths": "docs",
            "review": "none",
            "digest_at": "08:00",
            "repos": {"alpha": "conservative"},
        }
        bad = client.post("/api/settings/director", json={"level": "bold", "groom": "", "repos": {}})
        assert bad.status_code == 400 and "director.level" in bad.json()["detail"]
        # *as the org* clears the repo's pick, an empty groom its default
        assert client.post(
            "/api/settings/director", json={"level": "liberal", "groom": "", "repos": {"alpha": ""}}
        ).json()["ok"]
        assert call_sync("settings")["director"] == {
            "level": "liberal",
            "groom": "7d",
            "work": "off",
            "watch": "1h",
            "delegate": [],
            "merge_paths": "docs",
            "review": "none",
            "digest_at": "08:00",
            "repos": {},
        }
    finally:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(before)
        if roster_before is None:
            roster.unlink(missing_ok=True)
        else:
            roster.write_text(roster_before)
        call_sync("set_settings", director={"level": None, "groom": None})


@pytest.mark.unit
def test_the_page_names_a_repo_s_row_as_the_readings_name_it_not_by_its_directory(tmp_path, monkeypatch):
    """TD-2701 (§4.9b *A level the person sets*, TD-1509): the Settings route hands the card the readings' names
    (`repo_roots`), so a checkout registered as `sam` in a directory `samscrape` is drawn, and so saved, as `sam`, the
    name its override is kept under; passing the card no names would draw `samscrape`, whose pick nothing reads."""
    from test_ui_entry import client, fake, world

    monkeypatch.setattr(prefs, "listing", lambda roots=None: [prefs.Layer("package", prefs.PACKAGE, True)])
    repo = world(tmp_path)
    org = tmp_path / "home" / "org.yml"
    org.write_text(org.read_text() + "director: {profile: grind}\n")
    director = {"level": "conservative", "groom": "7d", "repos": {"sam": "liberal"}}

    class Fake(fake([])):
        async def call(self, method, **kw):
            if method == "settings":
                return {"director": director}
            if method == "repos":
                return {str(repo): {"root": str(repo), "name": "sam"}}
            return await super().call(method, **kw)

    page = client(monkeypatch, tmp_path, Fake).get("/settings").text
    assert 'id="setdirector"' in page
    assert 'name="director_repo_sam"' in page, "named as the readings name it"
    assert 'name="director_repo_samscrape"' not in page, "never by its directory's name"
    row = page[page.index('name="director_repo_sam"') :].split("</select>")[0]
    assert re.search(r'<option value="liberal"[^>]*selected', row), "its kept pick is read under that name"


@pytest.mark.unit
def test_the_answered_row_names_the_level_and_opens_a_preferences_file():
    import shiftlead.ui.app  # noqa: F401 — registers the template globals the row calls (row_subject among them)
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


@pytest.mark.unit
def test_the_inbox_read_gives_a_directors_preferences_answer_its_file_and_no_one_elses(tmp_path, monkeypatch):
    """§4.5a *Inbox row: answered for you* (TD-2700): the home's Inbox read, not a hand-set field, gives an answer
    by the director (it carries `level`) that cites *preferences (person)* that file as `pref_file`, and the row
    drawn from that read offers **Open file** on it; a sourced answer citing the same file with no `level` — any
    other session's — gets none, and draws no button."""
    from shiftlead.ui.app import Readings, templates

    mine = tmp_path / "layer" / "shiftlead" / "preferences.md"
    monkeypatch.setattr(prefs, "own", lambda roots=None: (mine, ""))

    def entry(mid: str, **answered) -> dict:
        return {
            "id": mid,
            "kind": "note",
            "from": "ao-director",
            "to": ["person"],
            "at": "2026-12-09T09:00:00Z",
            "text": "squash it",
            "answered": {
                "question": "squash?",
                "asker": "ao-w1",
                "answerer": "ao-director",
                "source": "preferences (person) § Style",
                **answered,
            },
        }

    async def call(method, **params):
        if method == "inbox":
            return {"entries": [entry("m-1", level="extrapolate"), entry("m-2")], "trail": [], "handed": []}
        return []

    fleet = [{"id": "ao-w1", "name": "w1"}, {"id": "ao-director", "name": "director"}]
    by = {e["id"]: e for e in asyncio.run(Readings(call).person_inbox(fleet, choices=[]))["entries"]}
    assert by["m-1"]["pref_file"] == str(mine)
    assert not by["m-2"].get("pref_file")
    tpl = templates.get_template("inbox_rows.html")
    drawn = tpl.render(rows=[by["m-1"]], section="answered")
    assert "Open file" in drawn and f"open {mine} in " in drawn
    assert "Open file" not in tpl.render(rows=[by["m-2"]], section="answered")
