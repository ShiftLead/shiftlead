"""A repo names the tech lead's primer, and a seat that is not running takes its changed rules (design §4.9d *The tech
lead's primer*, *A change of either reaches the seat's record*, TD-2530)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks

from sessionorc.models import PERSON, MailEntry, Session
from shiftlead import repoconfig, stage_seats, teams

pytestmark = pytest.mark.unit

STARTED = {"t": {"started": {"since": "2026-11-25T00:00:00Z", "by": "person"}}}
PRIMER = "docs/primer.md"
TAG = {"by": "tag", "ids": ["TD-1"], "at": "2026-11-25T10:00:00Z"}


def _cfg(root: Path, roles: str) -> repoconfig.RepoConfig:
    (root / repoconfig.FILE).write_text(f"roles: {roles}\n")
    return repoconfig.load(root)


# -- the key ------------------------------------------------------------------------------------------------------


def test_the_primer_key_is_a_role_key_and_ao_roles_prints_it(tmp_path):
    role = repoconfig.resolve_role(_cfg(tmp_path, "{techlead: {primer: docs/primer.md}}"), "techlead")
    assert role.primer == PRIMER
    assert role.to_dict()["primer"] == PRIMER


@pytest.mark.parametrize("bad", ["3", "''", "[a]"])
def test_a_primer_that_is_not_a_string_is_refused_as_the_file_is_read(tmp_path, bad):
    with pytest.raises(ValueError, match=r"techlead\.primer must be a string"):
        _cfg(tmp_path, f"{{techlead: {{primer: {bad}}}}}")


def test_the_primer_is_layered_as_brief_is(tmp_path):
    cfg = _cfg(tmp_path, "{techlead: {primer: repo.md}}")
    org = {"techlead": {"primer": "org.md"}}
    assert repoconfig.resolve_role(cfg, "techlead", org).primer == "repo.md", "the repo's layer over the org's"
    cfg = _cfg(tmp_path, "{techlead: {brief: rules.md}}")
    assert repoconfig.resolve_role(cfg, "techlead", org).primer == "org.md"


# -- {context} ------------------------------------------------------------------------------------------------------


def test_the_tech_lead_is_told_the_primer_s_path_in_place_of_none(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / PRIMER).write_text("THE PRIMER\n")
    role = repoconfig.resolve_role(_cfg(tmp_path, "{techlead: {primer: docs/primer.md}}"), "techlead")
    text, made = role.compose([])
    assert f"your **primer**, `{PRIMER}`" in text
    assert made["slots"]["{context}"] == {"text": PRIMER}, "the path as written, never the file's text"
    assert "THE PRIMER" not in text


def test_a_named_primer_not_in_the_checkout_and_none_named_read_none(tmp_path):
    role = repoconfig.resolve_role(_cfg(tmp_path, "{techlead: {primer: docs/primer.md}}"), "techlead")
    assert "your **primer**, `none`" in role.compose([])[0]
    assert role.primer_missing()
    role = repoconfig.resolve_role(_cfg(tmp_path, "{techlead: {brief: null}}"), "techlead")
    assert "your **primer**, `none`" in role.compose([])[0]
    assert not role.primer_missing()


def test_a_team_s_context_wins_over_the_primer(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / PRIMER).write_text("x\n")
    role = repoconfig.resolve_role(_cfg(tmp_path, "{techlead: {primer: docs/primer.md}}"), "techlead")
    assert "your **primer**, `team.md`" in role.compose([], context="team.md")[0]


def test_the_primer_is_read_through_the_reader_and_only_where_the_template_has_a_place_for_it(tmp_path):
    asked: list[Path] = []

    def node(path: Path) -> str | None:  # a node's checkout across the link: this host's disk has no such file
        asked.append(path)
        return "on the node" if path.name == "primer.md" else None

    cfg = _cfg(tmp_path, "{techlead: {primer: docs/primer.md}, grinder: {primer: docs/primer.md}}")
    assert f"`{PRIMER}`" in repoconfig.resolve_role(cfg, "techlead").compose([], read=node)[0]
    assert asked == [tmp_path / PRIMER]
    asked.clear()
    repoconfig.resolve_role(cfg, "grinder").compose([], read=node)
    assert tmp_path / PRIMER not in asked, "a role whose template has no {context} never reads it"


def test_a_primer_that_cannot_be_read_otherwise_raises(tmp_path):
    def broken(path: Path) -> str | None:
        raise PermissionError(13, "Permission denied")

    role = repoconfig.resolve_role(_cfg(tmp_path, "{techlead: {primer: docs/primer.md}}"), "techlead")
    with pytest.raises(ValueError, match="primer .* cannot be read"):
        role.compose([], read=broken)


# -- the stage pass ------------------------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    (tmp_path / "rules.md").write_text("THE REPO RULES\n")
    (tmp_path / "other.md").write_text("OTHER RULES\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / PRIMER).write_text("THE PRIMER\n")
    team = SimpleNamespace(name="t", repo="r", members=[])
    org = SimpleNamespace(
        checkout=lambda _repo, _host: str(tmp_path),
        roles={},
        project_of=lambda repo: repo,
        checkouts={"r": str(tmp_path)},
        teams={"t": team},
    )
    return org, team, tmp_path


def _roles(root: Path, techlead: str, sweeper: str = "{brief: rules.md}") -> None:
    (root / repoconfig.FILE).write_text(f"roles: {{techlead: {techlead}, sweeper: {sweeper}}}\n")


def _slots(x: teams.Launch) -> dict:
    return {k: x.prompt_from["slots"][k] for k in ("{repo}", "{context}")}


class Home:
    """The home's `get` (the record's launch slots, as its launch record holds them) and `create`."""

    def __init__(self, slots: dict | None) -> None:
        self.slots, self.created, self.got = slots, [], []

    def __call__(self, method: str, **params):
        if method == "name_check":
            return {"verdict": "free"}
        if method == "get":
            self.got.append(params["id"])
            return {"id": params["id"], "launch_slots": self.slots}
        assert method == "create", method
        self.created.append(params)
        self.slots = dict(params["prompt_from"]["slots"])
        return {"id": f"ao-r-{params['name']}"}


def record(**kw) -> Session:
    base = {
        "id": "ao-r-techlead-t",
        "name": "techlead-t",
        "kind": "interactive",
        "adapter": "claude-code",
        "dir": "/r",
        "team": "t",
        "builtin": "techlead",
        "state": "closed",
        "host": "h",
    }
    return Session(**{**base, **kw})


def test_the_built_in_tech_lead_is_told_the_repo_s_primer(world):
    org, team, root = world
    _roles(root, "{brief: rules.md, primer: docs/primer.md}")
    x = stage_seats.techlead_launch(org, team, host="h", here="h")
    assert f"your **primer**, `{PRIMER}`" in x.prompt and "THE REPO RULES" in x.prompt
    assert not x.missing_primer


def test_a_record_written_with_its_primer_missing_is_a_log_line_each_time(world, caplog):
    org, team, root = world
    _roles(root, "{primer: docs/gone.md}")
    caplog.set_level(logging.INFO)
    home = Home(None)
    assert stage_seats.write_techleads(home, org, {"t": {}}, {}, STARTED, "h") == ["ao-r-techlead-t"]
    assert "your **primer**, `none`" in home.created[0]["prompt"], "it starts all the same"
    assert caplog.text.count("primer docs/gone.md not in the checkout") == 1
    graph = {"ao-r-techlead-t": record()}
    home.slots = {"{repo}": {"text": "none"}, "{context}": {"text": "something else"}}
    stage_seats.write_techleads(home, org, {"t": {}}, graph, STARTED, "h")
    assert caplog.text.count("primer docs/gone.md not in the checkout") == 2
    stage_seats.write_techleads(home, org, {"t": {}}, graph, STARTED, "h")
    assert caplog.text.count("primer docs/gone.md not in the checkout") == 2, "a pass that writes nothing says nothing"


def test_an_ended_record_takes_a_brief_named_changed_and_removed_once_each(world):
    org, team, root = world
    _roles(root, "{brief: null}")
    home = Home(_slots(stage_seats.techlead_launch(org, team, host="h", here="h")))
    graph = {"ao-r-techlead-t": record()}

    def run() -> list[str]:
        return stage_seats.write_techleads(home, org, {"t": {}}, graph, STARTED, "h")

    assert run() == [] and home.created == [], "nothing changed: nothing written"
    for techlead in ("{brief: rules.md}", "{brief: other.md}", "{brief: other.md, primer: docs/primer.md}", "{}"):
        _roles(root, techlead)
        assert run() == ["ao-r-techlead-t"], techlead
        assert run() == [], f"{techlead}: the next pass finds it as written"
    assert len(home.created) == 4
    last = home.created[-1]
    assert (last["keep_mail"], last["held"], last["builtin"], last["name"]) == (True, True, "techlead", "techlead-t")
    assert home.got == ["ao-r-techlead-t"] * 9


def test_an_edit_inside_the_same_file_is_no_difference(world):
    org, team, root = world
    _roles(root, "{brief: rules.md, primer: docs/primer.md}")
    home = Home(_slots(stage_seats.techlead_launch(org, team, host="h", here="h")))
    (root / "rules.md").write_text("EDITED RULES\n")
    (root / PRIMER).write_text("EDITED PRIMER\n")
    assert stage_seats.write_techleads(home, org, {"t": {}}, {"ao-r-techlead-t": record()}, STARTED, "h") == []
    assert home.created == []


@pytest.mark.parametrize(
    "over",
    [
        {"state": "idle"},
        {"state": "working"},
        {"suspended": {"at": "2026-11-25T10:00:00Z", "by": "person"}},
        {"restart_ceiling": {"at": "2026-11-25T10:00:00Z", "count": 3}},
    ],
    ids=["idle", "working", "suspended", "past-its-ceiling"],
)
def test_a_live_suspended_or_past_its_ceiling_record_is_left(world, over):
    org, _team, root = world
    _roles(root, "{brief: rules.md}")
    home = Home({"{repo}": {"text": "none"}, "{context}": {"text": "none"}})
    rec = record(**over)
    assert stage_seats.write_techleads(home, org, {"t": {}}, {rec.id: rec}, STARTED, "h") == []
    assert home.created == [] and home.got == []


def test_a_record_whose_launch_cannot_be_read_is_left(world):
    org, _team, root = world
    _roles(root, "{brief: rules.md}")
    home = Home(None)
    assert stage_seats.write_techleads(home, org, {"t": {}}, {"ao-r-techlead-t": record()}, STARTED, "h") == []
    assert home.created == []


def test_a_launch_that_cannot_be_composed_changes_nothing(world, caplog):
    org, _team, root = world
    _roles(root, "{brief: gone.md}")
    home = Home({"{repo}": {"text": "none"}, "{context}": {"text": "none"}})
    assert stage_seats.write_techleads(home, org, {"t": {}}, {"ao-r-techlead-t": record()}, STARTED, "h") == []
    assert home.created == [] and "could not be composed" in caplog.text


def test_a_seat_on_a_node_is_read_and_written_there(world):
    org, team, root = world
    _roles(root, "{brief: null}")
    home = Home(_slots(stage_seats.techlead_launch(org, team, host="node", here="h")))
    rec = record(id="ao-r-techlead-t", host="node", state="exited")
    graph = {"ao-r-techlead-t@node": rec}
    _roles(root, "{primer: docs/primer.md}")
    got = stage_seats.write_techleads(home, org, {"t": {"host": "node"}}, graph, STARTED, "h")
    assert got == ["ao-r-techlead-t"]
    assert home.got == ["ao-r-techlead-t@node"] and home.created[0]["host"] == "node"
    assert home.created[0]["keep_mail"] is True


def test_the_sweeper_takes_a_change(world):
    org, team, root = world
    org.director = None
    _roles(root, "{}", "{brief: null}")
    home = Home(_slots(stage_seats.sweeper_launch(org, team, "7d", host="h", here="h")))
    sw = record(id="ao-r-sweeper-r", name="sweeper-r", team="", builtin="sweeper")
    _roles(root, "{}", "{brief: rules.md}")
    on = {"on": True, "every": "7d", "off": []}
    assert stage_seats.write_sweepers(home, org, {"t": {}}, {sw.id: sw}, STARTED, "h", on) == ["ao-r-sweeper-r"]
    assert home.created[0]["builtin"] == "sweeper" and home.created[0]["keep_mail"] is True


def _prompts(**kw) -> Session:
    return record(id="ao-r-prompts-r", name="prompts-r", team="", builtin="prompts", **kw)


def test_an_ended_prompts_seat_whose_paragraph_differs_is_written_again_its_mail_kept(world):
    """§4.9d *A change of either reaches the seat's record* (TD-3083): the prompts seat on its own slot, `{org}`; a
    launch record carrying no `{org}` (written before it) is written again once."""
    org, team, _root = world
    org.director = None
    now = stage_seats.prompts_launch(org, team, host="h", here="h").prompt_from["slots"]["{org}"]
    for had in ({"{org}": {"text": "an older paragraph"}}, {"{repo}": None, "{context}": None}):
        home = Home(had)
        pr = _prompts()
        assert stage_seats.write_prompts(home, org, {"t": {}}, {pr.id: pr}, STARTED, "h") == ["ao-r-prompts-r"], had
        [made] = home.created
        assert (made["keep_mail"], made["held"], made["builtin"], made["name"]) == (True, True, "prompts", "prompts-r")
        assert made["prompt_from"]["slots"]["{org}"] == now
        assert stage_seats.write_prompts(home, org, {"t": {}}, {pr.id: pr}, STARTED, "h") == [], "found as written"


def test_a_prompts_seat_whose_paragraph_matches_is_left_whatever_its_other_slots(world):
    org, team, _root = world
    org.director = None
    now = stage_seats.prompts_launch(org, team, host="h", here="h").prompt_from["slots"]["{org}"]
    home = Home({"{org}": now, "{repo}": {"text": "something else"}, "{context}": {"text": "other"}})
    pr = _prompts()
    assert stage_seats.write_prompts(home, org, {"t": {}}, {pr.id: pr}, STARTED, "h") == []
    assert home.created == [] and home.got == [pr.id]


@pytest.mark.parametrize(
    "over",
    [
        {"state": "idle"},
        {"suspended": {"at": "2026-11-25T10:00:00Z", "by": "person"}},
        {"restart_ceiling": {"at": "2026-11-25T10:00:00Z", "count": 3}},
    ],
    ids=["live", "suspended", "past-its-ceiling"],
)
def test_a_live_suspended_or_past_its_ceiling_prompts_seat_is_left(world, over):
    org, _team, _root = world
    org.director = None
    home = Home({"{org}": {"text": "an older paragraph"}})
    pr = _prompts(**over)
    assert stage_seats.write_prompts(home, org, {"t": {}}, {pr.id: pr}, STARTED, "h") == []
    assert home.created == [] and home.got == []


# -- the home: the mail and `seat_filled` go with the record -------------------------------------------------------


async def _git(root: Path) -> None:
    for argv in (
        ["git", "init", "-q", str(root)],
        ["git", "-C", str(root), "commit", "-q", "--allow-empty", "-m", "i"],
    ):
        proc = await asyncio.create_subprocess_exec(*argv)
        assert await proc.wait() == 0


def _note(sid: str) -> MailEntry:
    return MailEntry(id="m-1", from_=PERSON, to=[sid], at="2026-11-25T10:00:00Z", kind="note", text="for later")


@pytest.mark.integration
async def test_a_rewritten_tech_lead_keeps_its_mail_and_its_tag_entries(agent, world):
    """Done when: an ended seat record takes a newly named brief and primer without losing its mail or its
    `seat_filled`, and the tag cause does not fill again for the ids it already filled for."""
    from sessionorc.client import call_sync

    await park_ticks(agent)
    org, _team, root = world
    await _git(root)
    _roles(root, "{brief: null}")
    run = (stage_seats.write_techleads, call_sync, org, {"t": {}})
    [sid] = await asyncio.to_thread(*run, {}, STARTED, agent.host)
    old = agent.sessions[sid]
    old.inbox, old.seat_filled = [_note(sid)], [dict(TAG)]
    assert "your **primer**, `none`" in agent._read_launch(sid)["prompt"]
    _roles(root, "{brief: rules.md, primer: docs/primer.md}")
    assert await asyncio.to_thread(*run, dict(agent.sessions), STARTED, agent.host) == [sid]
    new = agent.sessions[sid]
    assert new is not old and new.state == "closed" and new.builtin == "techlead"
    assert [e.id for e in new.inbox] == ["m-1"], "its mail kept"
    assert new.seat_filled == [TAG], "its tag entry kept"
    prompt = agent._read_launch(sid)["prompt"]
    assert "THE REPO RULES" in prompt and f"your **primer**, `{PRIMER}`" in prompt
    agent._repos[str(root)] = {"ledger": {"needs_team": ["TD-1"]}}
    assert agent._tag_cause(new, list(agent.sessions.values())) is None, "no fill again for an id filled for"
    assert await asyncio.to_thread(*run, dict(agent.sessions), STARTED, agent.host) == []
    assert agent.sessions[sid] is new, "the next pass writes nothing"


@pytest.mark.integration
async def test_a_rewritten_sweeper_keeps_its_swept_entry(agent, world):
    from datetime import UTC, datetime

    from sessionorc.client import call_sync

    await park_ticks(agent)
    org, _team, root = world
    await _git(root)
    _roles(root, "{}", "{brief: null}")
    on = {"on": True, "every": "7d", "off": []}
    run = (stage_seats.write_sweepers, call_sync, org, {"t": {}})
    [sid] = await asyncio.to_thread(*run, {}, STARTED, agent.host, on)
    swept = {"by": "swept", "at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
    agent.sessions[sid].seat_filled = [dict(swept)]
    agent._repos[str(root)] = {"boards": {"boards": [{"root": str(root), "swept": {"at": None}}]}}
    assert not agent._swept_met(agent.sessions[sid], datetime.now(UTC))
    _roles(root, "{}", "{brief: rules.md}")
    assert await asyncio.to_thread(*run, dict(agent.sessions), STARTED, agent.host, on) == [sid]
    new = agent.sessions[sid]
    assert new.seat_filled == [swept]
    assert not agent._swept_met(new, datetime.now(UTC)), "read as before: the run that ended is not refilled"
    new.seat_filled = []
    assert agent._swept_met(new, datetime.now(UTC)), "and without the entry it would be"


@pytest.mark.integration
async def test_a_record_past_its_ceiling_is_left_and_the_tick_fills_nothing_for_it(agent, world, monkeypatch):
    from sessionorc.client import call_sync

    await park_ticks(agent)
    org, _team, root = world
    await _git(root)
    _roles(root, "{brief: null}")
    run = (stage_seats.write_techleads, call_sync, org, {"t": {}})
    [sid] = await asyncio.to_thread(*run, {}, STARTED, agent.host)
    rec = agent.sessions[sid]
    rec.restart_ceiling = {"at": "2026-11-25T10:00:00Z", "count": 3}
    rec.inbox = [MailEntry(id="m-1", from_=PERSON, to=[sid], at="2026-11-25T10:00:00Z", kind="ask", text="?")]
    _roles(root, "{brief: rules.md}")
    assert await asyncio.to_thread(*run, dict(agent.sessions), STARTED, agent.host) == []
    assert agent.sessions[sid] is rec and rec.restart_ceiling
    replays = []

    async def replay(s, why, **_kw):
        replays.append((s.id, why))

    monkeypatch.setattr(agent, "_replay", replay)
    await agent.tick()
    assert replays == [] and agent.sessions[sid].restart_ceiling


@pytest.mark.integration
async def test_a_held_create_with_keep_mail_over_a_record_with_no_seat_carries_no_seat_filled(agent, tmp_path):
    from sessionorc.client import LocalClient

    await park_ticks(agent)
    d = tmp_path / "w"
    d.mkdir()
    old = Session(
        id="ao-w", name="w", kind="interactive", adapter="claude-code", dir=str(d), state="closed", host=agent.host
    )
    old.inbox, old.seat_filled = [_note("ao-w")], [dict(TAG)]
    agent.sessions[old.id] = old
    async with LocalClient() as person:
        got = await person.call(
            "create",
            name="w",
            dir=str(d),
            adapter="claude-code",
            held=True,
            keep_mail=True,
            unattended=True,
            seat={"trigger": "asks"},
        )
    new = agent.sessions[got["id"]]
    assert new is not old and [e.id for e in new.inbox] == ["m-1"]
    assert new.seat_filled == []


@pytest.mark.integration
async def test_a_node_s_seat_written_again_in_place_keeps_its_seat_filled_at_the_home(agent):
    """A seat on a node: the node's held `create` replaces the record in place and reports the supersession with its
    mail; the home's copy, which holds the mail and `seat_filled`, carries both onto the new record (§4.4a)."""

    def rec(**kw):
        base = dict(id="ao-r-techlead-t", name="techlead-t", kind="interactive", adapter="claude-code", dir="/r")
        base.update(host="node", state="closed", team="t", builtin="techlead", seat={"trigger": "asks", "tags": True})
        return Session(**{**base, **kw}).to_dict()

    agent._take_records("node", [rec(created="2026-12-01T00:00:00Z")], whole=True)
    held = agent.remote["node"]["ao-r-techlead-t"]
    held.inbox, held.seat_filled = [_note("ao-r-techlead-t@node")], [dict(TAG)]
    new = rec(created="2026-12-02T00:00:00Z", supersedes=[{"id": "ao-r-techlead-t", "mail": True, "at": "x"}])
    agent._take_records("node", [new], whole=False)
    took = agent.remote["node"]["ao-r-techlead-t"]
    assert took is not held and [e.id for e in took.inbox] == ["m-1"]
    assert took.seat_filled == [TAG]
