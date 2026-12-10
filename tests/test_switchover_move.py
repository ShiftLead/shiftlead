"""TD-2072 slice 1, design §4.9e *The window*: the journal that lets a killed window run again from its first step not
done, refused when the answers changed since it began; the backup (step 4), every team's record written stopped
(step 7) and the marker at the top of `settings.yml` (step 8), each leaving on a second run what the first left."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc.store import HostStore
from shiftlead import switchover_move as sm

NOW = datetime(2026, 11, 28, 21, 5, tzinfo=UTC)
ANSWERS = "teams:\n  ao-grind: {flow: design-wise, logins: ['claude-code:paul']}\n  docs: {flow: build}\n"


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / "switch-over").mkdir(parents=True)
    (h / "switch-over" / "answers.yml").write_text(ANSWERS)
    return h


def _steps(seen, fail_at=None):
    def make(name):
        def go(journal):
            seen.append((name, journal.at))
            if name == fail_at:
                raise OSError(f"{name} could not write")

        return sm.Step(name, go)

    return [make(n) for n in ("check", "back-up", "teams", "marker")]


def test_a_window_runs_every_step_in_order_and_writes_each_to_its_journal(home):
    seen = []
    got = sm.run(_steps(seen), home / "switch-over" / "answers.yml", home, NOW)
    assert [n for n, _ in seen] == ["check", "back-up", "teams", "marker"]
    assert got.done == ["check", "back-up", "teams", "marker"]
    doc = json.loads(sm.journal_file(home).read_text())
    assert doc == {
        "answers": sm.answers_hash(home / "switch-over" / "answers.yml"),
        "at": "2026-11-28T21:05:00Z",
        "done": got.done,
    }


def test_a_window_killed_at_a_step_runs_again_from_that_step_at_its_first_time(home):
    seen = []
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match="step 'teams' failed: teams could not write"):
        sm.run(_steps(seen, fail_at="teams"), answers, home, NOW)
    assert json.loads(sm.journal_file(home).read_text())["done"] == ["check", "back-up"], "the steps before it stay"
    seen.clear()
    later = datetime(2026, 11, 28, 22, tzinfo=UTC)
    got = sm.run(_steps(seen), answers, home, later)
    assert seen == [("teams", "2026-11-28T21:05:00Z"), ("marker", "2026-11-28T21:05:00Z")], "the window's own time"
    assert got.done == ["check", "back-up", "teams", "marker"]
    seen.clear()
    sm.run(_steps(seen), answers, home, later)
    assert seen == [], "a finished window runs nothing again"


def test_a_changed_answers_file_refuses_the_resume_and_runs_nothing(home):
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError):
        sm.run(_steps([], fail_at="teams"), answers, home, NOW)  # the backup written: past what changes nothing
    answers.write_text(ANSWERS + "  more: {flow: build}\n")
    seen = []
    with pytest.raises(sm.MoveError, match=r"answers\.yml changed since this window began.*undo"):
        sm.run(_steps(seen), answers, home, NOW)
    assert seen == []
    answers.write_text(ANSWERS)  # the file as it was is the cure
    assert sm.run(_steps(seen), answers, home, NOW).done[-1] == "marker"


def test_a_move_after_an_undo_that_stopped_part_way_is_refused_and_runs_nothing(home):
    answers = home / "switch-over" / "answers.yml"
    sm.run(_steps([]), answers, home, NOW)
    journal = sm.Journal.load(sm.journal_file(home))
    journal.done.append(sm.UNDOING)  # as undo writes it before it changes a file
    journal.save(sm.journal_file(home))
    seen = []
    with pytest.raises(sm.MoveError, match="undo of this window stopped part way.*run ao switch-over undo again"):
        sm.run(_steps(seen), answers, home, NOW)
    assert seen == []
    answers.write_text(ANSWERS + "  more: {flow: build}\n")
    with pytest.raises(sm.MoveError, match="run ao switch-over undo again"):  # before the answers' own refusal
        sm.run(_steps(seen), answers, home, NOW)


@pytest.mark.parametrize(
    "text", ["not json", '["a list"]', '{"answers": 1}', '{"answers": "h", "at": "t", "done": "x"}']
)
def test_a_journal_that_does_not_read_is_refused_not_taken_as_none(home, text):
    sm.journal_file(home).write_text(text)
    with pytest.raises(sm.MoveError, match="journal.json"):
        sm.run(_steps([]), home / "switch-over" / "answers.yml", home, NOW)


def test_no_answers_file_refuses_before_any_journal(home):
    (home / "switch-over" / "answers.yml").unlink()
    with pytest.raises(sm.MoveError, match="ao switch-over check --answers"):
        sm.run(_steps([]), home / "switch-over" / "answers.yml", home, NOW)
    assert not sm.journal_file(home).exists()


def _shape(home):
    for name, text in [
        ("settings.yml", "# the person's\nteams: {}\n"),
        ("org.yml", "teams: {ao-grind: {}}\n"),
        ("hosts.yml", "local: {name: kmaster}\n"),
        ("profiles.yml", "profiles: {grind: {adapter: claude-code}}\n"),
        ("host.json", '{"teams": {"ao-grind": {"started": {"since": "x", "by": "person"}}}}'),
    ]:
        (home / name).write_text(text)
    (home / "sessions").mkdir()
    (home / "sessions" / "ao-x.json").write_text('{"id": "ao-x", "profile": "grind"}')
    node = home / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    (node / "profiles.yml").write_text("profiles: {box: {adapter: claude-code}}\n")
    (node / "sessions").mkdir()
    (node / "sessions" / "ao-y.json").write_text('{"id": "ao-y"}')
    (node / "logins.yml").write_text("logins: {}\n")
    return node


def test_the_backup_copies_the_four_files_the_records_and_the_teams_record_and_a_container_nodes(home):
    node = _shape(home)
    dest = sm.back_up(home, extra=[node])
    assert dest == home / "switch-over" / "before"
    for name in (*sm.FILES, "host.json", "sessions/ao-x.json"):
        assert (dest / name).read_bytes() == (home / name).read_bytes(), name
    assert (dest / "nodes/box/home/profiles.yml").read_text() == (node / "profiles.yml").read_text()
    assert (dest / "nodes/box/home/sessions/ao-y.json").exists()
    assert (dest / "nodes/box/home/logins.yml").read_text() == "logins: {}\n", "a node's logins file is kept"
    assert not (dest / "logins.yml").exists(), "the home held none, and undo reads that from the backup"


def test_a_container_nodes_home_outside_the_homes_is_refused(home, tmp_path):
    _shape(home)
    with pytest.raises(sm.MoveError, match="lies under the home's"):
        sm.back_up(home, extra=[tmp_path / "elsewhere"])
    assert not (home / "switch-over/before").exists()


def test_a_run_that_finds_the_backup_leaves_it_and_one_killed_half_way_makes_it_whole(home):
    _shape(home)
    sm.back_up(home)
    (home / "profiles.yml").unlink()  # the move went on and removed it
    sm.back_up(home)
    assert (home / "switch-over/before/profiles.yml").exists(), "the copy is left as it is"
    (home / "switch-over/before").rename(home / "switch-over/before.part")  # a copy never renamed into place
    (home / "switch-over/before.part/settings.yml").unlink()
    (home / "profiles.yml").write_text("profiles: {}\n")
    dest = sm.back_up(home)
    assert (dest / "settings.yml").exists() and not (home / "switch-over/before.part").exists()


def test_every_team_is_written_stopped_by_the_person_at_the_windows_time(home):
    _shape(home)
    store = HostStore(home / "host.json")
    rec = store.load()
    rec["teams"]["ao-grind"]["balance"] = {"since": "y"}
    store.save(rec)
    at = "2026-11-28T21:05:00Z"
    sm.teams_stopped(sm.answer_teams({"teams": {"ao-grind": {}, "docs": {}}}), at, store)
    once = store.load()
    assert once["teams"]["ao-grind"] == {"balance": {"since": "y"}, "stopped": {"at": at, "by": "person"}}
    assert once["teams"]["docs"] == {"stopped": {"at": at, "by": "person"}}
    assert sm.teams_stopped([], at, store)["teams"]["ao-grind"]["stopped"]["at"] == at, "one the record holds too"
    sm.teams_stopped(["ao-grind", "docs"], at, store)
    assert store.load() == once, "a second run writes what the first did"


def test_the_marker_goes_at_the_top_keeping_the_files_lines_and_is_written_once(home):
    p = home / "settings.yml"
    p.write_text("# the person's\nteams: {}\ncut_over: '2026-01-01'\nusage: {}\n  cut_over: nested")
    sm.marker("2026-11-28T21:05:00Z", p)
    assert p.read_text() == "cut_over: '2026-11-28'\n# the person's\nteams: {}\nusage: {}\n  cut_over: nested\n"
    sm.marker("2026-11-28T21:05:00Z", p)
    assert p.read_text() == "cut_over: '2026-11-28'\n# the person's\nteams: {}\nusage: {}\n  cut_over: nested\n"
    missing = home / "none" / "settings.yml"
    sm.marker("2026-11-28T21:05:00Z", missing)
    assert missing.read_text() == "cut_over: '2026-11-28'\n"


def test_the_answers_teams_are_read_in_order_and_none_from_a_file_with_none():
    assert sm.answer_teams({"teams": {"b": {}, "a": {}}}) == ["b", "a"]
    assert sm.answer_teams({"teams": ["a"]}) == [] and sm.answer_teams(None) == []


# step 6, the home's settings (§4.9e *The window*, §4.9d *What the cut-over's move must produce*)

from sessionorc import settings as settings_mod  # noqa: E402
from shiftlead.switchover import DirectorPlan, SetPlan, TeamPlan  # noqa: E402

SETTINGS = """\
teams:
  ao-grind:
    flow: td
    on_work: start
    size: {grinder: 2}
    max: off
    reserve: 10
    until: '2026-12-01T18:00:00Z'
    schedule: {start: reset, profile: grind, window: five_hour}
  gone: {flow: td, reserve: 5}
sweep: {'on': true, every: 7d, profile: grind}
builtins:
  mine: {models: {sweeper: haiku}, logins: []}
"""
ORG = """\
teams:
  ao-grind:
    repo: shiftlead
    members: [{role: grinder}]
roles:
  grinder: {profile: grind, brief: grinder.md}
  reader: {brief: reader.md}
place: {sam-grind: devenv}
director: {profile: grind, brief: director.md}
"""


def _plans():
    return [
        TeamPlan(
            "ao-grind",
            "shiftlead",
            "kmaster",
            flow="design-wise",
            logins=["claude-code:paul"],
            at_once={"build": 2},
            label="ShiftLead",
        ),
        TeamPlan("docs", "docs", "devenv", flow="build", logins=["claude-code:paul", "gemini:reader"], most=3),
    ]


def _six(home, director=True, answers=None):
    (home / "settings.yml").write_text(SETTINGS)
    (home / "org.yml").write_text(
        ORG if director else ORG.replace("director: {profile: grind, brief: director.md}\n", "")
    )
    if answers is None:
        answers = {"teams": {"ao-grind": {"schedule_login": "claude-code:paul"}}}
    sm.home_settings(
        _plans(),
        SetPlan({"tech-lead": "opus", "sweeper": "sonnet"}, ["claude-code:paul"], director=director),
        DirectorPlan("sonnet", None, "grind", True, "opus", ["claude-code:paul"]) if director else None,
        answers,
        settings_path=home / "settings.yml",
        org_path=home / "org.yml",
    )


def test_step_six_writes_every_team_whole_from_the_answers_keeping_its_running_settings(home):
    _six(home)
    doc = settings_mod.load(home / "settings.yml")
    assert doc["teams"]["ao-grind"] == {
        "repo": "shiftlead",
        "host": "kmaster",
        "flow": "design-wise",
        "logins": ["claude-code:paul"],
        "label": "ShiftLead",
        "at_once": {"build": 2},
        "reserve": 10,
        "until": "2026-12-01T18:00:00Z",
        "schedule": {"start": "reset", "window": "five_hour", "login": "claude-code:paul"},
    }, "on_work, size, max and the first shape's flow go; the schedule names the login made from its profile"
    assert doc["teams"]["docs"] == {
        "repo": "docs",
        "host": "devenv",
        "flow": "build",
        "logins": ["claude-code:paul", "gemini:reader"],
        "most": 3,
    }
    assert doc["teams"]["gone"] == {"flow": "td", "reserve": 5}, "a team the plans do not name is left as it is"
    read = settings_mod.parse_team(doc["teams"]["ao-grind"], drop=True, switched=True)
    assert read["schedule"]["login"] == "claude-code:paul", "the reader takes the schedule as a switched team's"


def test_step_six_with_no_schedule_login_drops_the_schedules_profile_and_names_no_login(home):
    """§4.9e *The answers file*, §4.9d (TD-2358 item 4): the person took the suggested `schedule_login` out, so the
    schedule keeps no `profile:` and names no `login:`, and starts on the first login of the team's list."""
    _six(home, answers={"teams": {"ao-grind": {}}})
    doc = settings_mod.load(home / "settings.yml")
    assert doc["teams"]["ao-grind"]["schedule"] == {"start": "reset", "window": "five_hour"}
    read = settings_mod.parse_team(doc["teams"]["ao-grind"], drop=True, switched=True)
    assert "profile" not in read["schedule"] and "login" not in read["schedule"]


def test_step_six_writes_the_built_in_set_and_drops_the_sweeps_profile(home):
    _six(home)
    doc = settings_mod.load(home / "settings.yml")
    assert doc["builtins"]["default"] == {
        "models": {"tech-lead": "opus", "sweeper": "sonnet"},
        "logins": ["claude-code:paul"],
    }
    assert doc["builtins"]["mine"] == {"models": {"sweeper": "haiku"}, "logins": []}, "another set is kept"
    assert doc["sweep"] == {"on": True, "every": "7d"}


def test_step_six_takes_the_teams_and_the_roles_profiles_out_of_org_yml_and_moves_the_director(home):
    from shiftlead import org as orgmod

    _six(home)
    org = yamltext_load(home / "org.yml")
    assert "teams" not in org
    assert org["roles"] == {"grinder": {"brief": "grinder.md"}, "reader": {"brief": "reader.md"}}
    assert org["place"] == {"sam-grind": "devenv"}
    assert org["director"] == {"brief": "director.md", "model": "opus", "logins": ["claude-code:paul"]}
    seat = orgmod._director(org["director"], "director")
    assert (seat.profile, seat.model, seat.logins) == (None, "opus", ["claude-code:paul"])


def test_step_six_writes_no_director_where_org_yml_defines_none(home):
    _six(home, director=False)
    assert "director" not in yamltext_load(home / "org.yml")


def test_step_six_refuses_a_director_the_answers_give_nothing(home):
    (home / "settings.yml").write_text(SETTINGS)
    (home / "org.yml").write_text(ORG)
    with pytest.raises(sm.MoveError, match="defines a director"):
        sm.home_settings(
            _plans(),
            SetPlan({}, ["claude-code:paul"]),
            None,
            None,
            settings_path=home / "settings.yml",
            org_path=home / "org.yml",
        )
    assert (home / "settings.yml").read_text() == SETTINGS, "refused before the first write"


def test_step_six_keeps_a_teams_balance_as_it_stands(home):
    """§4.9d *What the cut-over's move must produce*: `balance` is a running setting, kept as it stands (TD-2366)."""
    (home / "settings.yml").write_text(
        SETTINGS.replace("    reserve: 10\n", "    reserve: 10\n    balance: {prs: 4}\n")
    )
    (home / "org.yml").write_text(ORG)
    sm.home_settings(
        _plans(),
        SetPlan({}, ["claude-code:paul"], director=True),
        DirectorPlan("sonnet", None, "grind", True, "opus", ["claude-code:paul"]),
        None,
        settings_path=home / "settings.yml",
        org_path=home / "org.yml",
    )
    assert settings_mod.load(home / "settings.yml")["teams"]["ao-grind"]["balance"] == {"prs": 4}


@pytest.mark.parametrize(
    ("model", "logins"), [("opus", []), (None, ["claude-code:paul"])], ids=["no-logins", "no-model"]
)
def test_step_six_refuses_a_director_with_no_model_or_no_logins_before_any_write(home, model, logins):
    """§4.9e *Blockers*: a director needs a model and a list; either missing refuses step 6 before its first write."""
    (home / "settings.yml").write_text(SETTINGS)
    (home / "org.yml").write_text(ORG)
    with pytest.raises(sm.MoveError, match="defines a director"):
        sm.home_settings(
            _plans(),
            SetPlan({}, ["claude-code:paul"], director=True),
            DirectorPlan("sonnet", None, "grind", True, model, logins),
            None,
            settings_path=home / "settings.yml",
            org_path=home / "org.yml",
        )
    assert (home / "settings.yml").read_text() == SETTINGS and (home / "org.yml").read_text() == ORG


def test_step_six_run_twice_leaves_what_it_left_once(home):
    _six(home)
    once = ((home / "settings.yml").read_text(), (home / "org.yml").read_text())
    sm.home_settings(
        _plans(),
        SetPlan({"tech-lead": "opus", "sweeper": "sonnet"}, ["claude-code:paul"], director=True),
        DirectorPlan("sonnet", None, "grind", True, "opus", ["claude-code:paul"]),
        {"teams": {"ao-grind": {"schedule_login": "claude-code:paul"}}},
        settings_path=home / "settings.yml",
        org_path=home / "org.yml",
    )
    assert ((home / "settings.yml").read_text(), (home / "org.yml").read_text()) == once


def test_step_six_on_a_home_with_no_org_file_writes_the_settings_alone(home):
    sm.home_settings(
        [],
        SetPlan({"sweeper": "haiku"}, []),
        None,
        None,
        settings_path=home / "settings.yml",
        org_path=home / "org.yml",
    )
    assert not (home / "org.yml").exists()
    assert settings_mod.load(home / "settings.yml") == {
        "builtins": {"default": {"models": {"sweeper": "haiku"}, "logins": []}}
    }


def yamltext_load(path):
    from sessionorc import yamltext

    return yamltext.load(path.read_text())


def test_step_six_refuses_a_settings_file_that_does_not_read_and_writes_nothing(home):
    (home / "settings.yml").write_text("teams: [unclosed\n")
    (home / "org.yml").write_text(ORG)
    with pytest.raises(sm.MoveError, match="does not read"):
        _six_on(home)
    assert (home / "settings.yml").read_text() == "teams: [unclosed\n"
    assert (home / "org.yml").read_text() == ORG


def test_step_six_refuses_a_team_with_no_flow_before_writing(home):
    (home / "settings.yml").write_text(SETTINGS)
    plans = [TeamPlan("ao-grind", "shiftlead", "kmaster", logins=["claude-code:paul"])]
    with pytest.raises(sm.MoveError, match="ao-grind has no flow"):
        sm.home_settings(
            plans, SetPlan({}, []), None, None, settings_path=home / "settings.yml", org_path=home / "org.yml"
        )
    assert (home / "settings.yml").read_text() == SETTINGS


def test_step_six_keeps_the_default_sets_label(home):
    (home / "settings.yml").write_text("builtins:\n  default: {label: Ours, models: {}, logins: []}\n")
    sm.home_settings(
        [],
        SetPlan({"sweeper": "haiku"}, ["claude-code:paul"]),
        None,
        None,
        settings_path=home / "settings.yml",
        org_path=home / "org.yml",
    )
    assert settings_mod.load(home / "settings.yml")["builtins"]["default"]["label"] == "Ours"


def _six_on(home):
    sm.home_settings(
        _plans(),
        SetPlan({"sweeper": "sonnet"}, ["claude-code:paul"], director=True),
        DirectorPlan("sonnet", None, "grind", True, "opus", ["claude-code:paul"]),
        None,
        settings_path=home / "settings.yml",
        org_path=home / "org.yml",
    )


# step 5, each host's logins from its profiles, and its stored records (§4.9e *The window*, *A record's `profile`*)

from sessionorc import logins as logins_mod  # noqa: E402
from shiftlead.switchover import Login  # noqa: E402


def _made(tmp_path):
    return [
        Login(
            "claude-code",
            tmp_path / ".claude",
            "paul",
            ["grind", "grind-ask"],
            ["claude-code:max"],
            {"billing": "subscription", "extra_args": [], "unattended_args": ["--skip"], "prices": None},
        ),
        Login("gemini", tmp_path / ".gemini-reader", "reader", ["gemini-reader"], ["gemini:reader"], {}, "flash-lite"),
    ]


def test_step_five_writes_a_login_per_folder_then_removes_profiles_yml(home, tmp_path):
    (home / "profiles.yml").write_text("profiles: {}\n")
    sm.host_logins(_made(tmp_path), home)
    assert not (home / "profiles.yml").exists()
    data = logins_mod.load(home)
    assert data["logins"] == {
        "claude-code:paul": {
            "folder": str(tmp_path / ".claude"),
            "account": "claude-code:max",
            "billing": "subscription",
            "unattended_args": ["--skip"],
        },
        "gemini:reader": {"folder": str(tmp_path / ".gemini-reader"), "pin": "flash-lite"},
    }, "the account key is unchanged, and left out where it is the login's own key"
    assert (tmp_path / ".claude").exists() is False, "no folder is made, moved or renamed"


def test_step_five_keeps_a_login_the_file_holds_and_runs_twice_to_the_same_file(home, tmp_path):
    (home / "logins.yml").write_text("logins:\n  claude-code:paul: {folder: /elsewhere, label: Mine}\naccounts: {}\n")
    sm.host_logins(_made(tmp_path), home)
    once = (home / "logins.yml").read_text()
    assert logins_mod.load(home)["logins"]["claude-code:paul"] == {"folder": "/elsewhere", "label": "Mine"}
    sm.host_logins(_made(tmp_path), home)
    assert (home / "logins.yml").read_text() == once


def _rec(sessions, sid, **kw):
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / f"{sid}.json").write_text(json.dumps({"id": sid, "name": sid, **kw}))


def test_step_five_gives_each_record_its_login_and_account_and_keeps_every_other_field(home, tmp_path):
    sessions = home / "sessions"
    _rec(sessions, "a", adapter="claude-code", profile="grind-ask", team="ao-grind", notes="kept")
    _rec(sessions, "b", adapter="gemini", profile="gemini-reader")
    _rec(sessions, "c", adapter="shell", profile="")
    _rec(sessions, "d", adapter="gemini", profile="grind")  # another tool's profile of that name: no login of its own
    _rec(sessions, "e", adapter="claude-code", profile="paul", login="claude-code:paul", account="claude-code:max")
    (sessions / "broken.json").write_text("{")
    got = sm.records_moved(_made(tmp_path), sessions)
    assert got == ["a", "b"]
    a = json.loads((sessions / "a.json").read_text())
    assert a == {
        "id": "a",
        "name": "a",
        "adapter": "claude-code",
        "profile": "paul",
        "team": "ao-grind",
        "notes": "kept",
        "login": "claude-code:paul",
        "account": "claude-code:max",
    }
    b = json.loads((sessions / "b.json").read_text())
    assert (b["profile"], b["login"], b["account"]) == ("reader", "gemini:reader", "gemini:reader")
    assert json.loads((sessions / "c.json").read_text()) == {"id": "c", "name": "c", "adapter": "shell", "profile": ""}
    assert "login" not in json.loads((sessions / "d.json").read_text())
    assert (sessions / "broken.json").read_text() == "{"
    assert sm.records_moved(_made(tmp_path), sessions) == [], "a second run rewrites nothing"


def test_step_five_reads_a_record_with_no_profile_as_the_default_profiles(home, tmp_path):
    sessions = home / "sessions"
    _rec(sessions, "a", adapter="claude-code", profile="")
    made = [Login("claude-code", tmp_path / ".claude", "default", ["default"], ["claude-code:default"], {})]
    assert sm.records_moved(made, sessions) == ["a"]
    assert json.loads((sessions / "a.json").read_text())["login"] == "claude-code:default"


def test_step_five_reads_a_record_of_a_login_the_file_held_by_that_login(home, tmp_path):
    (home / "logins.yml").write_text("logins:\n  claude-code:paul: {folder: /elsewhere, account: claude-code:team}\n")
    data = sm.host_logins(_made(tmp_path), home)
    _rec(home / "sessions", "a", adapter="claude-code", profile="grind")
    assert sm.records_moved(_made(tmp_path), home / "sessions", data) == ["a"]
    a = json.loads((home / "sessions" / "a.json").read_text())
    assert (a["profile"], a["account"]) == ("paul", "claude-code:team")


# going back (§4.9e *Going back*)


def _window(home, tmp_path, monkeypatch):
    """A fixture home shaped like today's, moved through steps 4 to 8 with the functions the window runs."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    (home / "settings.yml").write_text(SETTINGS)
    (home / "org.yml").write_text(ORG)
    (home / "profiles.yml").write_text("profiles: {grind: {adapter: claude-code}}\n")
    (home / "host.json").write_text(json.dumps({"teams": {"ao-grind": {"started": {"at": "x", "by": "person"}}}}))
    _rec(home / "sessions", "a", adapter="claude-code", profile="grind", notes="before")
    journal = sm.Journal("h", "2026-11-28T21:05:00Z", [])
    before = {n: (home / n).read_bytes() for n in ("settings.yml", "org.yml", "profiles.yml", "host.json")}
    sm.back_up(home)
    made = _made(tmp_path)
    data = sm.host_logins(made, home)
    sm.records_moved(made, home / "sessions", data)
    _six_on(home)
    sm.teams_stopped(["ao-grind"], journal.at, HostStore(home / "host.json"))
    sm.marker(journal.at, home / "settings.yml")
    journal.done = list(sm.STEPS)
    journal.save(sm.journal_file(home))
    return journal, before


def test_undo_puts_the_files_back_byte_for_byte_and_the_records_three_fields(home, tmp_path, monkeypatch):
    journal, before = _window(home, tmp_path, monkeypatch)
    rec = json.loads((home / "sessions" / "a.json").read_text())
    rec["notes"] = "written since"
    (home / "sessions" / "a.json").write_text(json.dumps(rec))
    _rec(home / "sessions", "new", adapter="claude-code", profile="paul", login="claude-code:paul")
    _rec(home / "sessions", "seat", adapter="claude-code", profile="paul", builtin="sweeper")
    _rec(home / "sessions", "dir", adapter="claude-code", profile="paul", seat={"trigger": "prompt"})
    (home / "launch").mkdir()
    (home / "launch" / "seat.json").write_text("{}")
    assert sm.undo_refusal(journal, ["ao-grind"], home=home) is None
    aside = sm.undo(home, today="2026-11-29")
    for name, raw in before.items():
        assert (home / name).read_bytes() == raw, name
    assert not (home / "logins.yml").exists(), "the backup held none"
    a = json.loads((home / "sessions" / "a.json").read_text())
    assert (a["profile"], a["notes"]) == ("grind", "written since")
    assert "login" not in a and "account" not in a
    assert (home / "sessions" / "new.json").exists(), "a record made since is left as it is"
    assert not (home / "sessions" / "seat.json").exists() and not (home / "launch" / "seat.json").exists()
    assert not (home / "sessions" / "dir.json").exists(), "a director's record made since goes"
    assert aside == home / "switch-over" / "undone-2026-11-29"
    assert (aside / "journal.json").is_file() and (aside / "before").is_dir()
    assert not sm.journal_file(home).exists() and not sm.backup_dir(home).exists()
    assert sm.Journal.load(sm.journal_file(home)) is None, "a second move runs from its first step"


def test_undo_keeps_a_record_made_since_whose_seat_is_not_a_directors(home, tmp_path, monkeypatch):
    """§4.9e *Going back*: of the records made since the cut-over undo removes only a seat record the home wrote, one
    with `builtin` or a director's (a seat whose trigger is `prompt`); a seat of another trigger is left as it is."""
    journal, _ = _window(home, tmp_path, monkeypatch)
    _rec(home / "sessions", "staged", adapter="claude-code", profile="paul", seat={"trigger": "stage"})
    (home / "launch").mkdir()
    (home / "launch" / "staged.json").write_text("{}")
    assert sm.undo_refusal(journal, ["ao-grind"], home=home) is None
    sm.undo(home, today="2026-11-29")
    assert (home / "sessions" / "staged.json").exists() and (home / "launch" / "staged.json").exists()


def test_undo_removes_a_container_nodes_seat_record_with_the_homes_launch_record_for_it(home, tmp_path, monkeypatch):
    """TD-2394 (§4.9e *Going back*): a seat record made since the cut-over on a container node goes with the launch
    record the home keeps for it, `launch/<id>@<node>.json`; a node's record the backup holds keeps its own."""
    journal, _ = _window(home, tmp_path, monkeypatch)
    where = Path("nodes") / "box" / "home"
    (sm.backup_dir(home) / where / "sessions").mkdir(parents=True)
    (sm.backup_dir(home) / where / "profiles.yml").write_text("profiles: {box: {adapter: claude-code}}\n")
    _rec(sm.backup_dir(home) / where / "sessions", "old", adapter="claude-code")
    _rec(home / where / "sessions", "old", adapter="claude-code")
    _rec(home / where / "sessions", "seat", adapter="claude-code", builtin="sweeper")
    (home / "launch").mkdir()
    for name in ("seat@box.json", "old@box.json", "seat.json"):
        (home / "launch" / name).write_text("{}")
    assert sm.undo_refusal(journal, ["ao-grind"], home=home) is None
    sm.undo(home, today="2026-11-29")
    assert not (home / where / "sessions" / "seat.json").exists()
    assert not (home / "launch" / "seat@box.json").exists(), "the home's launch record for the node's seat goes"
    assert (home / "launch" / "old@box.json").exists(), "a record the backup holds keeps its launch record"
    assert (home / "launch" / "seat.json").exists(), "the home's own record of that id is not the node's"


def test_an_undo_killed_between_its_two_moves_aside_has_moved_the_backup_and_runs_again(home, tmp_path, monkeypatch):
    """§4.9e *Going back*: the backup is moved aside before the journal, since a journal left alone is undone again and
    a backup never; an undo killed between the two leaves the journal, and the next undo moves it aside."""
    _window(home, tmp_path, monkeypatch)
    real, aside = sm.os.replace, home / "switch-over" / "undone-2026-11-29"

    def killed(a, b):  # `os.replace` writes every file atomically too: only the moves aside are killed
        if Path(b).parent == aside and Path(a) != sm.backup_dir(home):
            raise OSError("killed")
        return real(a, b)

    monkeypatch.setattr(sm.os, "replace", killed)
    with pytest.raises(OSError, match="killed"):
        sm.undo(home, today="2026-11-29")
    monkeypatch.setattr(sm.os, "replace", real)
    assert not sm.backup_dir(home).exists() and (aside / "before").is_dir(), "the backup goes first"
    assert sm.journal_file(home).is_file()
    assert sm.UNDOING in sm.Journal.load(sm.journal_file(home)).done
    again = sm.undo(home, today="2026-11-29")
    assert (again / "journal.json").is_file() and not sm.journal_file(home).exists()
    assert (aside / "before").is_dir(), "the first undo's backup stays aside"


def test_undo_is_refused_once_a_team_is_started_and_not_on_a_window_killed_before_step_seven(
    home, tmp_path, monkeypatch
):
    journal, _ = _window(home, tmp_path, monkeypatch)
    rec = json.loads((home / "host.json").read_text())
    rec["teams"]["ao-grind"] = {"started": {"at": "2026-11-29T08:00:00Z", "by": "person"}}
    (home / "host.json").write_text(json.dumps(rec))
    assert "ao-grind has been started" in sm.undo_refusal(journal, ["ao-grind"], home=home)
    journal.done = ["check", "nodes", "stop", "back-up", "logins", "settings"]
    assert sm.undo_refusal(journal, ["ao-grind"], home=home) is None


def test_undo_is_refused_while_a_session_launched_since_lives_and_with_no_window(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    _rec(home / "sessions", "since", adapter="claude-code", profile="paul")
    alive = lambda rec: rec["id"] in ("since", "a")  # noqa: E731
    assert "since was launched since the cut-over" in sm.undo_refusal(journal, alive=alive, home=home)
    assert "no switch-over window" in sm.undo_refusal(None, home=home)


def test_an_undo_that_stopped_part_way_is_not_refused_by_a_live_session(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    _rec(home / "sessions", "since", adapter="claude-code", profile="paul")
    alive = lambda rec: True  # noqa: E731
    assert "since was launched since the cut-over" in sm.undo_refusal(journal, alive=alive, home=home)
    journal.done.append(sm.UNDOING)  # §4.7, §4.9e Going back: only running it again mends its half-put-back files
    assert sm.undo_refusal(journal, alive=alive, home=home) is None


def _teams_now(home, **teams):
    rec = json.loads((home / "host.json").read_text())
    rec["teams"].update(teams)
    (home / "host.json").write_text(json.dumps(rec))


def test_undo_is_refused_for_a_team_started_and_stopped_again_at_another_time(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    _teams_now(home, **{"ao-grind": {"stopped": {"at": "2026-11-29T09:00:00Z", "by": "person"}}})
    assert "ao-grind has been started" in sm.undo_refusal(journal, ["ao-grind"], home=home)


def test_undo_is_refused_for_a_record_holding_the_moves_stop_beside_a_started_mark(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    wrote = json.loads((home / "host.json").read_text())["teams"]["ao-grind"]["stopped"]
    assert wrote == {"at": journal.at, "by": "person"}
    _teams_now(home, **{"ao-grind": {"stopped": wrote, "started": {"at": "2026-11-29T08:00:00Z", "by": "person"}}})
    assert "ao-grind has been started" in sm.undo_refusal(journal, ["ao-grind"], home=home)


def test_undo_reads_a_team_the_backups_record_holds_that_the_answers_do_not_name(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    _teams_now(home, **{"ao-grind": {"started": {"at": "2026-11-29T08:00:00Z", "by": "person"}}})
    assert "ao-grind has been started" in sm.undo_refusal(journal, [], home=home)


def test_undo_reads_a_team_the_answers_name_that_the_backups_record_did_not_hold(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    _teams_now(home, docs={"started": {"at": "2026-11-29T08:00:00Z", "by": "person"}})
    assert "docs has been started" in sm.undo_refusal(journal, ["ao-grind", "docs"], home=home)
    assert sm.undo_refusal(journal, ["ao-grind"], home=home) is None, "a team made since the window refuses nothing"


def test_undo_is_refused_while_a_session_launched_since_on_a_container_node_lives(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    where = Path("nodes") / "box" / "home"
    (sm.backup_dir(home) / where / "sessions").mkdir(parents=True)
    (sm.backup_dir(home) / where / "profiles.yml").write_text("profiles: {box: {adapter: claude-code}}\n")
    _rec(sm.backup_dir(home) / where / "sessions", "old", adapter="claude-code")
    _rec(home / where / "sessions", "old", adapter="claude-code")
    alive = lambda rec: True  # noqa: E731
    assert sm.undo_refusal(journal, ["ao-grind"], alive=alive, home=home) is None, "a record the backup holds"
    _rec(home / where / "sessions", "boxed", adapter="claude-code")
    assert "boxed was launched since the cut-over" in sm.undo_refusal(journal, ["ao-grind"], alive=alive, home=home)


def test_undo_is_refused_for_a_live_session_launched_since_under_an_id_the_backup_holds(home, tmp_path, monkeypatch):
    journal, _ = _window(home, tmp_path, monkeypatch)
    _rec(sm.backup_dir(home) / "sessions", "ao-r-w", state="closed", profile="paul", created="2026-11-20T10:00:00Z")
    alive = lambda rec: rec.get("state") == "working"  # noqa: E731
    _rec(home / "sessions", "ao-r-w", state="working", profile="paul", created="2026-11-20T10:00:00Z")
    assert sm.undo_refusal(journal, ["ao-grind"], alive=alive, home=home) is None, "the record the backup holds"
    _rec(home / "sessions", "ao-r-w", state="working", profile="paul", login="claude-code:paul",
         created="2026-11-29T08:00:00Z")  # fmt: skip
    assert "ao-r-w was launched since the cut-over" in sm.undo_refusal(journal, ["ao-grind"], alive=alive, home=home)


def test_undo_leaves_a_record_made_again_under_an_id_the_backup_holds_and_removes_a_director_written_again(
    home, tmp_path, monkeypatch
):
    """TD-2382 (§4.9e *Going back*): a record the backup holds under its id with another `created` was made since the
    cut-over: an ordinary one is left as it is, and a director's written again in place goes with its launch record;
    one with the backup's `created` gets its three fields back."""
    journal, _ = _window(home, tmp_path, monkeypatch)
    was = sm.backup_dir(home) / "sessions"
    _rec(was, "ao-r-w", state="closed", profile="paul", created="2026-11-20T10:00:00Z")
    _rec(was, "ao-director", state="closed", profile="paul", seat={"trigger": "prompt"}, created="2026-11-20T10:00:00Z")
    _rec(was, "ao-kept", state="closed", profile="paul", created="2026-11-20T10:00:00Z")
    _rec(home / "sessions", "ao-r-w", state="exited", profile="claude-code:work", login="claude-code:work",
         account="work", created="2026-11-29T08:00:00Z")  # fmt: skip
    _rec(home / "sessions", "ao-director", state="exited", profile="claude-code:paul", seat={"trigger": "prompt"},
         seat_model="opus", login_list=["claude-code:paul"], created="2026-11-29T08:00:00Z")  # fmt: skip
    _rec(home / "sessions", "ao-kept", state="closed", profile="claude-code:paul", login="claude-code:paul",
         created="2026-11-20T10:00:00Z")  # fmt: skip
    (home / "launch").mkdir()
    (home / "launch" / "ao-director.json").write_text("{}")
    assert sm.undo_refusal(journal, ["ao-grind"], home=home) is None
    sm.undo(home, today="2026-11-29")
    again = json.loads((home / "sessions" / "ao-r-w.json").read_text())
    assert (again["profile"], again["login"], again["account"]) == ("claude-code:work", "claude-code:work", "work")
    assert not (home / "sessions" / "ao-director.json").exists(), "a director written again since the window goes"
    assert not (home / "launch" / "ao-director.json").exists(), "with its launch record"
    kept = json.loads((home / "sessions" / "ao-kept.json").read_text())
    assert kept["profile"] == "paul" and "login" not in kept, "the record the backup holds: its three fields back"


def test_undo_lists_what_it_loses(home, tmp_path, monkeypatch):
    _window(home, tmp_path, monkeypatch)
    rec = json.loads((home / "host.json").read_text())
    rec["teams"]["later"] = {}
    (home / "host.json").write_text(json.dumps(rec))
    got = sm.undo_lost(home)
    assert "settings.yml: changed since the window began" in got
    assert "team later: made since the window began" in got
    assert not any("profiles.yml" in line or "logins.yml" in line for line in got), "the move's own changes"


def test_undo_lists_a_container_nodes_changed_file_and_a_file_removed_since(home):
    """TD-2368 (§4.9e *Going back*): every setting changed since the window is lost, on each container node's home
    as on the home's, and a file removed since is a change too; only `profiles.yml`, which step 5 removes, is not."""
    node = home / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    for where in (home, node):
        (where / "settings.yml").write_text("a: 1\n")
        (where / "profiles.yml").write_text("profiles: {}\n")
    (home / "org.yml").write_text("teams: {}\n")
    sm.back_up(home, [node])
    assert sm.undo_lost(home) == []
    (node / "settings.yml").write_text("a: 2\n")
    (home / "org.yml").unlink()
    (home / "profiles.yml").unlink()
    (node / "profiles.yml").unlink()
    assert sorted(sm.undo_lost(home)) == [
        "nodes/box/home/settings.yml: changed since the window began",
        "org.yml: changed since the window began",
    ]


def test_undo_names_each_login_changed_since_the_move_wrote_them(home, tmp_path, monkeypatch):
    """TD-2355: a home of the first shape holds no `logins.yml` at the backup, so the move's copy of what it wrote is
    what a login added, changed, removed or forgotten since is read against."""
    import yaml

    _window(home, tmp_path, monkeypatch)
    kept = sm.wrote_dir(home) / "logins.yml"
    assert kept.read_bytes() == (home / "logins.yml").read_bytes(), "step 5 keeps what it wrote"
    assert not (sm.backup_dir(home) / "logins.yml").exists(), "and not in the backup, which undo puts back"
    doc = yaml.safe_load((home / "logins.yml").read_text())
    first, second = sorted(doc["logins"])
    doc["logins"]["claude-code:added-since"] = {"folder": str(tmp_path / "new")}
    doc["logins"][first] = {**doc["logins"][first], "label": "renamed"}
    doc["forgotten"][second] = doc["logins"].pop(second)
    (home / "logins.yml").write_text(yaml.safe_dump(doc))
    got = sm.undo_lost(home)
    assert "logins.yml: login claude-code:added-since added since the window began" in got
    assert f"logins.yml: login {first} changed since the window began" in got
    assert f"logins.yml: login {second} forgotten since the window began" in got
    (home / "logins.yml").write_text("logins: [")
    assert "logins.yml: cannot be read" in " ".join(sm.undo_lost(home))
    aside = sm.undo(home, today="2026-11-29")
    assert (aside / "wrote" / "logins.yml").is_file() and not sm.wrote_dir(home).exists(), "moved aside with it"


HELD = (
    "logins:\n  claude-code:paul: {folder: /p}\n  claude-code:gone: {folder: /g}\n"
    "accounts:\n  claude-code:max: {billing: subscription}\n  claude-code:old: {billing: api}\n"
)


def test_undo_before_step_five_reads_a_held_logins_file_against_the_backups_and_names_each_account(home):
    """TD-2377 (§4.9e *Going back*): before step 5 writes its copy, a home that held a `logins.yml` is read against
    the backup's, so its unchanged logins are no loss; a login taken out of the file by hand is removed, and an
    account changed or removed is named as a login is."""
    (home / "logins.yml").write_text(HELD)
    sm.back_up(home)
    assert not (sm.wrote_dir(home) / "logins.yml").exists()
    assert sm.undo_lost(home) == [], "nothing changed since the backup"
    (home / "logins.yml").write_text(
        "logins:\n  claude-code:paul: {folder: /p}\naccounts:\n  claude-code:max: {billing: api}\n"
    )
    assert sm.undo_lost(home) == [
        "logins.yml: login claude-code:gone removed since the window began",
        "logins.yml: account claude-code:max changed since the window began",
        "logins.yml: account claude-code:old removed since the window began",
    ]


def test_undo_names_every_login_of_a_logins_file_deleted_since_the_move(home, tmp_path, monkeypatch):
    _window(home, tmp_path, monkeypatch)
    held = sorted(logins_mod.load(home)["logins"])
    (home / "logins.yml").unlink()
    got = [line for line in sm.undo_lost(home) if line.startswith("logins.yml")]
    assert got == [f"logins.yml: login {k} removed since the window began" for k in held]


def test_undo_reads_a_logins_file_holding_a_list_as_unreadable_not_as_logins_removed(home, tmp_path, monkeypatch):
    _window(home, tmp_path, monkeypatch)
    (home / "logins.yml").write_text("- claude-code:paul\n")
    got = [line for line in sm.undo_lost(home) if line.startswith("logins.yml")]
    assert got == ["logins.yml: cannot be read (it is not a mapping), and undo puts it back as it was"]


def test_step_five_killed_between_its_two_writes_leaves_the_copy_and_no_logins_file(home, tmp_path, monkeypatch):
    """TD-2377: the copy under `wrote/` is written before `logins.yml`, so a run killed between them leaves no
    `logins.yml` without its copy; the resumed step writes the file and keeps that copy."""
    real, calls = sm._atomic_write, []

    def killed(path, text):
        calls.append(path)
        if len(calls) == 2:
            raise KeyboardInterrupt("killed")
        real(path, text)

    monkeypatch.setattr(sm, "_atomic_write", killed)
    with pytest.raises(KeyboardInterrupt):
        sm.host_logins(_made(tmp_path), home)
    kept = sm.wrote_dir(home) / "logins.yml"
    assert kept.is_file() and not (home / "logins.yml").exists()
    monkeypatch.setattr(sm, "_atomic_write", real)
    sm.host_logins(_made(tmp_path), home)
    assert (home / "logins.yml").read_bytes() == kept.read_bytes()


def test_a_container_nodes_logins_are_kept_by_its_path_and_named_against_the_copy(home, tmp_path):
    node = home / "nodes" / "box" / "home"
    (node / "sessions").mkdir(parents=True)
    sm.back_up(home, [node])
    sm.host_logins(_made(tmp_path), node, window=home)
    assert (sm.wrote_dir(home) / "nodes/box/home/logins.yml").is_file()
    assert sm.undo_lost(home) == [], "the move's own logins are no loss"
    text = (node / "logins.yml").read_text().replace("logins:\n", "logins:\n  grok:later: {folder: /shiftlead/x}\n", 1)
    (node / "logins.yml").write_text(text)
    assert sm.undo_lost(home) == ["nodes/box/home/logins.yml: login grok:later added since the window began"]
    sm.host_logins(_made(tmp_path), node, window=home)  # a resumed step 5 keeps the first run's copy
    assert sm.undo_lost(home) == ["nodes/box/home/logins.yml: login grok:later added since the window began"]
    with pytest.raises(sm.MoveError, match="lies under the home's"):
        sm.host_logins(_made(tmp_path), tmp_path / "elsewhere", window=home)


def test_undo_on_a_window_killed_before_its_backup_moves_the_journal_aside(home):
    sm.Journal("h", "2026-11-28T21:05:00Z", ["check"]).save(sm.journal_file(home))
    (home / "settings.yml").write_text("a: 1\n")
    aside = sm.undo(home, today="2026-11-29")
    assert (aside / "journal.json").is_file() and (home / "settings.yml").read_text() == "a: 1\n"
    assert sm.undo(home, today="2026-11-29").name == "undone-2026-11-29-2"


def test_an_undo_killed_part_way_runs_again(home, tmp_path, monkeypatch):
    journal, before = _window(home, tmp_path, monkeypatch)
    real, calls = sm.shutil.copy2, []

    def boom(a, b):
        calls.append(a)
        if len(calls) > 1:
            raise OSError("killed")
        return real(a, b)

    monkeypatch.setattr(sm.shutil, "copy2", boom)
    with pytest.raises(OSError):
        sm.undo(home, today="2026-11-29")
    monkeypatch.setattr(sm.shutil, "copy2", real)
    again = sm.Journal.load(sm.journal_file(home))
    assert sm.UNDOING in again.done
    assert sm.undo_refusal(again, ["ao-grind"], home=home) is None, "the teams' records it put back refuse nothing"
    sm.undo(home, today="2026-11-29")
    assert (home / "host.json").read_bytes() == before["host.json"]


def test_with_no_backup_a_live_session_does_not_refuse_undo(home):
    sm.Journal("h", "2026-11-28T21:05:00Z", ["check"]).save(sm.journal_file(home))
    _rec(home / "sessions", "mine", adapter="claude-code", profile="grind")
    assert sm.undo_refusal(sm.Journal.load(sm.journal_file(home)), alive=lambda rec: True, home=home) is None


def test_a_container_nodes_home_with_records_alone_is_put_back(home):
    node = home / "nodes" / "box"
    _rec(node / "sessions", "n", adapter="claude-code", profile="grind")
    sm.back_up(home, [node])
    rec = json.loads((node / "sessions" / "n.json").read_text())
    rec |= {"profile": "paul", "login": "claude-code:paul"}
    (node / "sessions" / "n.json").write_text(json.dumps(rec))
    sm.undo(home, today="2026-11-29")
    back = json.loads((node / "sessions" / "n.json").read_text())
    assert back["profile"] == "grind" and "login" not in back


class _Tool:
    """An adapter's switch-over reads, as `test_switchover.Fake` gives them: a default home, no model, no identity."""

    def __init__(self, default):
        self.default = default

    def default_home(self, _env):
        return self.default

    def model_family(self, _model):
        return None

    def identity(self, _home, _salt):
        return None


def _resumed(home, tmp_path, answers=None):
    from types import SimpleNamespace

    nodes = {"box": SimpleNamespace(node_dir=home / "nodes" / "box")}
    return sm.logins_made(
        "kmaster", answers, home, nodes=nodes, salt=b"s" * 32, adapter_of=lambda _n: _Tool(tmp_path / "default")
    )


def test_step_5_resumed_after_profiles_went_reads_the_backups_copy_on_the_home_and_a_container_node(home, tmp_path):
    """§4.9e step 5: a run that resumes with `profiles.yml` already removed reads the profiles from the backup's copy,
    so it makes the logins the first run made, on the home and on each container node."""
    (home / "profiles.yml").write_text(f"profiles: {{grind: {{config_dir: {tmp_path / 'g'}}}}}\n")
    node = home / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    (node / "profiles.yml").write_text("profiles: {box: {config_dir: /shiftlead/profiles/box}}\n")
    first, first_nodes, blockers = _resumed(home, tmp_path)
    assert [lg.name for lg in first] == ["grind"] and [lg.name for lg in first_nodes["box"]] == ["box"]
    assert blockers == []
    sm.back_up(home, [node])
    (home / "profiles.yml").unlink()
    (node / "profiles.yml").unlink()
    again, again_nodes, blockers = _resumed(home, tmp_path)
    assert [(lg.key, lg.folder) for lg in again] == [(lg.key, lg.folder) for lg in first]
    assert [lg.key for lg in again_nodes["box"]] == ["claude-code:box"] and blockers == []


def test_the_profiles_file_standing_is_read_before_the_backups_and_a_host_with_neither_has_none(home, tmp_path):
    (home / "profiles.yml").write_text("profiles: {old: {}}\n")
    sm.back_up(home)
    (home / "profiles.yml").write_text("profiles: {new: {}}\n")
    assert sm.profiles_read(home / "profiles.yml", home) == home / "profiles.yml"
    (home / "profiles.yml").unlink()
    assert sm.profiles_read(home / "profiles.yml", home) == sm.backup_dir(home) / "profiles.yml"
    bare = home / "nodes" / "none" / "home" / "profiles.yml"
    assert sm.profiles_read(bare, home) == bare, "no copy in the backup: the path as it is, read as no profiles"
    assert sm.profiles_read(tmp_path / "elsewhere.yml", home) == tmp_path / "elsewhere.yml"


def test_step_5_names_each_folder_by_the_answers_and_blocks_on_one_they_leave_unnamed(home, tmp_path):
    (home / "profiles.yml").write_text(f"profiles: {{grind: {{config_dir: {tmp_path / 'g'}}}}}\n")
    found = f"claude-code:{tmp_path / 'g'}"
    made, _, blockers = _resumed(home, tmp_path, {"hosts": {"kmaster": {"logins": {found: {"name": "paul"}}}}})
    assert [lg.key for lg in made] == ["claude-code:paul"] and blockers == []
    _, _, blockers = _resumed(home, tmp_path, {"hosts": {}})
    assert [b.what for b in blockers] == [f"{found} has no name in the answers"]


def test_step_5_blocks_on_a_container_nodes_folder_the_answers_leave_unnamed(home, tmp_path):
    """TD-2367: a container node's blockers are step 5's as the home's are (§4.9e *Blockers*), so a node folder the
    answers do not name stops the step though every home folder is named."""
    (home / "profiles.yml").write_text(f"profiles: {{grind: {{config_dir: {tmp_path / 'g'}}}}}\n")
    node = home / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    (node / "profiles.yml").write_text("profiles: {box: {config_dir: /shiftlead/profiles/box}}\n")
    named = {"hosts": {"kmaster": {"logins": {f"claude-code:{tmp_path / 'g'}": {"name": "paul"}}}}}
    made, node_made, blockers = _resumed(home, tmp_path, named)
    assert [lg.key for lg in made] == ["claude-code:paul"] and [lg.name for lg in node_made["box"]] == ["box"]
    assert [b.what for b in blockers] == ["claude-code:/shiftlead/profiles/box has no name in the answers"]


def test_step_5_whose_write_of_logins_yml_fails_leaves_profiles_yml_in_place(home, tmp_path, monkeypatch):
    """§4.9e step 5: `logins.yml` is written and only then is `profiles.yml` removed, so a write that fails leaves the
    host its profiles, never neither file."""
    (home / "profiles.yml").write_text("profiles: {}\n")
    write = sm._atomic_write

    def refuse(path, text):
        if path == home / "logins.yml":
            raise OSError("disk full")
        write(path, text)

    monkeypatch.setattr(sm, "_atomic_write", refuse)
    with pytest.raises(OSError, match="disk full"):
        sm.host_logins(_made(tmp_path), home)
    assert (home / "profiles.yml").read_text() == "profiles: {}\n"
    assert not (home / "logins.yml").exists()


# TD-2072 slice 7, §4.9e *The window* steps 1, 3 and 9: the check refuses on any blocker with nothing changed; the
# host agents are stopped, the check read once more, and where it now refuses they are started again; a step that
# fails once they are stopped says they are left stopped, with the two ways on.


def _blocker(day=True):
    from shiftlead.switchover import Blocker

    return Blocker("team ao-grind", "is started", "wind it down on its page before the window", day=day)


class _Agents:
    def __init__(self):
        self.calls = []

    def stop(self):
        self.calls.append("stop")

    def start(self):
        self.calls.append("start")


def _agent_window(agents, readings, fail_at=None, nodes=False):
    """The steps 1, 3 and 9 around a step that may fail; each read of the check takes the next of `readings`.

    With `nodes`, step 2 (which changes nothing) stands between the check and the stop, as in the home's window."""
    reads = iter(readings)

    def read():
        got = next(reads)
        if isinstance(got, Exception):
            raise got
        return got

    def middle(_journal):
        if fail_at == "logins":
            raise OSError("logins.yml could not be written")

    return [
        sm.check_step(read),
        *([sm.Step("nodes", lambda _journal: None)] if nodes else []),
        sm.stop_step(agents.stop, agents.start, read),
        sm.Step("logins", middle),
        sm.start_step(agents.start),
    ]


@pytest.mark.parametrize("day", [True, False])
def test_the_check_refuses_on_any_blocker_before_the_agents_are_stopped(home, day):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match=r"check refuses the move, and nothing has changed:\n  team ao-grind: is st"):
        sm.run(_agent_window(agents, [[_blocker(day)]]), answers, home, NOW)
    assert agents.calls == []
    assert json.loads(sm.journal_file(home).read_text())["done"] == []


def test_a_window_with_no_blocker_stops_the_agents_reads_the_check_twice_and_starts_them(home):
    agents = _Agents()
    got = sm.run(_agent_window(agents, [[], []]), home / "switch-over" / "answers.yml", home, NOW)
    assert agents.calls == ["stop", "start"]
    assert got.done == ["check", "stop", "logins", "start"]


def test_a_team_started_before_the_stop_refuses_at_the_second_reading_and_the_agents_start_again(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match=r"(?s)read once more with the host agents stopped.*started again") as e:
        sm.run(_agent_window(agents, [[], [_blocker()]]), answers, home, NOW)
    assert "left stopped" not in str(e.value)
    assert agents.calls == ["stop", "start"]
    assert json.loads(sm.journal_file(home).read_text())["done"] == ["check"], "the stop is not written"
    agents.calls.clear()  # once the team is wound down, the next run stops the agents and reads the check again
    got = sm.run(_agent_window(agents, [[]]), answers, home, NOW)
    assert agents.calls == ["stop", "start"]
    assert got.done == ["check", "stop", "logins", "start"]


def test_a_second_reading_that_fails_starts_the_agents_again(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match=r"cannot be read \(no reading\); the host agents are started again") as e:
        sm.run(_agent_window(agents, [[], OSError("no reading")]), answers, home, NOW)
    assert "left stopped" not in str(e.value)
    assert agents.calls == ["stop", "start"]
    assert json.loads(sm.journal_file(home).read_text())["done"] == ["check"], "the stop is not written"


def test_a_stop_that_fails_starts_the_agents_again_and_is_not_written(home):
    agents = _Agents()

    def stop():
        agents.calls.append("stop")
        raise OSError("a container node's agent did not stop")

    steps = [sm.stop_step(stop, agents.start, lambda: [])]
    with pytest.raises(sm.MoveError, match=r"stopping the host agents failed \(a container.*started again"):
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)
    assert agents.calls == ["stop", "start"]
    assert json.loads(sm.journal_file(home).read_text())["done"] == []


def test_a_refusal_whose_start_fails_says_the_agents_are_left_stopped_and_keeps_its_blockers(home):
    agents = _Agents()

    def start():
        raise OSError("no unit")

    steps = [sm.stop_step(agents.stop, start, lambda: [_blocker()])]
    with pytest.raises(sm.MoveError, match=r"(?s)refuses the move:\n  team ao-grind: is started.*starting the host "
                       r"agents again failed \(no unit\): they are left stopped"):  # fmt: skip
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)


def test_a_start_step_that_fails_says_the_agents_are_left_stopped(home):
    agents = _Agents()

    def start():
        raise OSError("no unit")

    steps = [sm.stop_step(agents.stop, agents.start, lambda: []), sm.start_step(start)]
    with pytest.raises(sm.MoveError, match=r"step 'start' failed: no unit; the host agents are left stopped"):
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)


def test_a_step_that_fails_once_the_agents_are_stopped_leaves_them_stopped_and_says_the_two_ways_on(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match=r"logins.yml could not be written; the host agents are left stopped: run "
                       r"ao switch-over move again, or ao switch-over undo"):  # fmt: skip
        sm.run(_agent_window(agents, [[], []], fail_at="logins"), answers, home, NOW)
    assert agents.calls == ["stop"]
    got = sm.run(_agent_window(agents, []), answers, home, NOW)  # run again: neither check nor stop runs twice
    assert agents.calls == ["stop", "start"]
    assert got.done == ["check", "stop", "logins", "start"]


def test_a_refusal_a_step_raises_once_the_agents_are_stopped_says_they_are_left_stopped(home):
    def refuse(_journal):
        raise sm.MoveError("undo it first")

    agents = _Agents()
    steps = [sm.stop_step(agents.stop, agents.start, lambda: []), sm.Step("logins", refuse)]
    with pytest.raises(sm.MoveError, match="undo it first; the host agents are left stopped"):
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)


# TD-2072 slice 8, §4.9e *The window*: the nine steps put in order by `window` on a home shaped like today's — the
# check read once (`switchover.reading`), step 6 planned from the backup's files (`reading_at`) — and a window killed
# after each step in turn and run again ends where one run straight through ends.

import shutil  # noqa: E402

import yaml  # noqa: E402

from sessionorc import hosts as hosts_mod  # noqa: E402


@pytest.fixture
def today(tmp_path, monkeypatch):
    """A first-shape home on host `h`: one profile on its own folder, one team, a director, a stored record."""
    h = tmp_path / "today"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    monkeypatch.setattr(hosts_mod, "nodes", lambda: {})
    folder = tmp_path / "claude-p"
    (h / "profiles.yml").write_text(f"profiles:\n  p: {{config_dir: {folder}}}\n")
    team = {"repo": "r", "manager": {"role": "person"}, "members": [{"role": "grinder"}]}
    (h / "org.yml").write_text(
        yaml.safe_dump({"teams": {"grind": team}, "roles": {"grinder": {"profile": "p"}}, "director": {"profile": "p"}})
    )
    (h / "settings.yml").write_text(
        "# the person's own\nteams:\n  grind: {size: 2, schedule: {at: '09:00', profile: p}}\n"
    )
    (h / "hosts.yml").write_text("{}\n")
    _rec(h / "sessions", "w1", adapter="claude-code", profile="p", state="exited", team="grind")
    (h / "switch-over").mkdir()
    pick = {"flow": "design-wise", "logins": ["claude-code:paul"], "schedule_login": "claude-code:paul"}
    doc = {
        "hosts": {"h": {"logins": {f"claude-code:{folder}": {"name": "paul"}}}},
        "teams": {"grind": pick},
        "builtins": {"default": {"logins": ["claude-code:paul"]}},
        "director": {"model": "opus", "logins": ["claude-code:paul"]},
    }
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    return h


def _today_window(h, agents, wrap=None):
    answers = h / "switch-over" / "answers.yml"

    def at(root):
        return sm.reading_at(root, answers, host="h", repos=[], home=h, nodes={})

    steps = sm.window(answers, lambda: at(h), at, agents.stop, agents.start, host="h", home=h, nodes={})
    return [wrap(s) if wrap else s for s in steps], answers


def _state(h):
    """What a window leaves that a second run could change: every file it writes, the records, the teams' record."""
    out = {}
    for name in ("settings.yml", "org.yml", "logins.yml", "profiles.yml", "host.json"):
        out[name] = (h / name).read_text() if (h / name).is_file() else None
    out["sessions"] = {p.name: json.loads(p.read_text()) for p in sorted((h / "sessions").glob("*.json"))}
    out["journal"] = json.loads(sm.journal_file(h).read_text())
    return out


def test_the_windows_steps_are_the_nine_the_journal_names_in_order(today):
    steps, _ = _today_window(today, _Agents())
    assert [s.name for s in steps] == list(sm.STEPS)


def test_a_window_moves_a_home_shaped_like_todays(today):
    agents = _Agents()
    steps, answers = _today_window(today, agents)
    journal = sm.run(steps, answers, today, now=NOW)
    assert journal.done == list(sm.STEPS) and agents.calls == ["stop", "start"]
    assert not (today / "profiles.yml").exists()
    assert list(logins_mod.load(today)["logins"]) == ["claude-code:paul"]
    rec = json.loads((today / "sessions" / "w1.json").read_text())
    assert (rec["login"], rec["profile"]) == ("claude-code:paul", "paul")
    settings = yaml.safe_load((today / "settings.yml").read_text())
    assert settings["cut_over"] == "2026-11-28"
    grind = settings["teams"]["grind"]
    assert (grind["flow"], grind["logins"], "size" in grind) == ("design-wise", ["claude-code:paul"], False)
    assert grind["schedule"] == {"at": "09:00", "login": "claude-code:paul"}
    assert settings["builtins"]["default"]["logins"] == ["claude-code:paul"]
    org = yaml.safe_load((today / "org.yml").read_text())
    assert "teams" not in org and "profile" not in org["roles"]["grinder"]
    assert org["director"] == {"model": "opus", "logins": ["claude-code:paul"]}
    host = json.loads((today / "host.json").read_text())
    assert host["teams"]["grind"]["stopped"] == {"at": "2026-11-28T21:05:00Z", "by": "person"}
    assert (sm.backup_dir(today) / "profiles.yml").is_file() and (sm.backup_dir(today) / "org.yml").is_file()


@pytest.mark.parametrize("killed", sm.STEPS)
def test_a_window_killed_after_each_step_and_run_again_ends_where_one_run_ends(today, tmp_path, killed):
    """§4.9e *The window*: a step is written so that running it twice leaves what running it once does — here each
    step's work is done and the run killed before the journal holds it, then the window run again."""
    straight = tmp_path / "straight"
    shutil.copytree(today, straight)
    sm.run(_today_window(straight, _Agents())[0], straight / "switch-over" / "answers.yml", straight, now=NOW)

    def kill_after(step):
        if step.name != killed:
            return step

        def go(journal):
            step.run(journal)
            raise OSError("killed")

        return sm.Step(step.name, go)

    steps, answers = _today_window(today, _Agents(), kill_after)
    with pytest.raises(sm.MoveError, match="killed"):
        sm.run(steps, answers, today, now=NOW)
    sm.run(_today_window(today, _Agents())[0], answers, today, now=NOW)
    got, want = _state(today), _state(straight)
    assert got.pop("sessions") == want.pop("sessions")
    folder_of = lambda s: s and s.replace(str(straight), str(today))  # noqa: E731
    assert got == {k: folder_of(v) if isinstance(v, str) else v for k, v in want.items()}


def test_step_six_plans_from_the_backups_files_on_a_resume(today):
    """A run that resumes at step 6 with `org.yml` already rewritten plans from the backup's copy, so every team is
    still written."""
    agents = _Agents()
    steps, answers = _today_window(today, agents)
    sm.run(steps[:5], answers, today, now=NOW)  # up to step 5, the logins
    (today / "settings.yml").write_text("teams: {}\n")  # as if step 6 had begun and been killed
    (today / "org.yml").write_text("roles: {grinder: {}}\n")
    sm.run(steps, answers, today, now=NOW)
    assert yaml.safe_load((today / "settings.yml").read_text())["teams"]["grind"]["flow"] == "design-wise"


def test_step_two_refuses_on_an_ssh_node_not_switched_before_the_agents_stop(today):
    agents = _Agents()
    answers = today / "switch-over" / "answers.yml"
    at = lambda root: sm.reading_at(root, answers, host="h", repos=[], home=today, nodes={})  # noqa: E731
    steps = sm.window(
        answers, lambda: at(today), at, agents.stop, agents.start, host="h", home=today, nodes={},
        ssh=lambda: [_blocker()],
    )  # fmt: skip
    with pytest.raises(sm.MoveError, match="ssh node is not switched"):
        sm.run(steps, answers, today, now=NOW)
    assert agents.calls == [] and (today / "profiles.yml").is_file()


def _node_window(h, agents, wrap=None, nodes=None):
    answers = h / "switch-over" / "answers.yml"

    def at(root):
        return sm.reading_at(root, answers, host="h", repos=[], home=h, nodes=nodes)

    steps = sm.window(answers, lambda: at(h), at, agents.stop, agents.start, host="h", home=h, nodes=nodes)
    return [wrap(s) if wrap else s for s in steps], answers


def _with_node(h):
    from types import SimpleNamespace

    node = h / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    (node / "profiles.yml").write_text("profiles: {box: {config_dir: /shiftlead/profiles/box}}\n")
    _rec(node / "sessions", "n1", adapter="claude-code", profile="box", state="exited")
    doc = yaml.safe_load((h / "switch-over" / "answers.yml").read_text())
    doc["hosts"]["box"] = {"logins": {"claude-code:/shiftlead/profiles/box": {"name": "box"}}}
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    bare = h / "nodes" / "bare"  # declared, its home never made
    return node, {"box": SimpleNamespace(node_dir=node.parent), "bare": SimpleNamespace(node_dir=bare)}


@pytest.mark.parametrize("killed", [None, "logins"])
def test_a_container_nodes_logins_and_records_are_moved_and_a_node_with_no_home_is_passed_over(today, killed):
    node, nodes = _with_node(today)

    def kill_after(step):
        if step.name != killed:
            return step

        def go(journal):
            step.run(journal)
            raise OSError("killed")

        return sm.Step(step.name, go)

    steps, answers = _node_window(today, _Agents(), kill_after, nodes)
    if killed:
        with pytest.raises(sm.MoveError, match="killed"):
            sm.run(steps, answers, today, now=NOW)
        steps, _ = _node_window(today, _Agents(), nodes=nodes)
    sm.run(steps, answers, today, now=NOW)
    assert not (node / "profiles.yml").exists() and (sm.backup_dir(today) / "nodes/box/home/profiles.yml").is_file()
    assert list(logins_mod.load(node)["logins"]) == ["claude-code:box"]
    rec = json.loads((node / "sessions" / "n1.json").read_text())
    assert (rec["login"], rec["profile"]) == ("claude-code:box", "box")
    assert not (today / "nodes" / "bare").exists(), "a node whose home was never made gets no file"


# TD-2380, §4.9e *The window*: a refusal names every blocker with its cure, at step 1 and at the second reading; a
# second reading refuses on a blocker to cure beforehand too; a stop, a reading or a start that fails in any way is
# told as one that raises `OSError`; and the agents are said left stopped at any step after the stop, not only the next.

import subprocess  # noqa: E402

from shiftlead.switchover import Blocker  # noqa: E402

TWO = [
    Blocker("team ao-grind", "is started", "wind it down on its page before the window", day=True),
    Blocker("host box", "its profiles.yml cannot be read", "mend it", day=False),
]
TWO_LINES = (
    "  team ao-grind: is started — wind it down on its page before the window\n"
    "  host box: its profiles.yml cannot be read — mend it"
)


def test_a_refusal_at_step_one_names_every_blocker_with_its_cure(home):
    with pytest.raises(sm.MoveError) as e:
        sm.run(_agent_window(_Agents(), [TWO]), home / "switch-over" / "answers.yml", home, NOW)
    assert TWO_LINES in str(e.value)


def test_a_refusal_at_the_second_reading_names_every_blocker_with_its_cure(home):
    agents = _Agents()
    with pytest.raises(sm.MoveError) as e:
        sm.run(_agent_window(agents, [[], TWO]), home / "switch-over" / "answers.yml", home, NOW)
    assert TWO_LINES in str(e.value) and agents.calls == ["stop", "start"]


def test_the_second_reading_refuses_on_a_blocker_to_cure_beforehand(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match="read once more with the host agents stopped, refuses the move"):
        sm.run(_agent_window(agents, [[], [TWO[1]]]), answers, home, NOW)
    assert agents.calls == ["stop", "start"]
    assert json.loads(sm.journal_file(home).read_text())["done"] == ["check"]


def _unit_failed(*_a):
    raise subprocess.CalledProcessError(1, ["systemctl", "--user", "stop", "shiftlead-agent"])


@pytest.mark.parametrize("where", ["stop", "reading"])
def test_a_stop_or_a_reading_that_fails_in_any_way_starts_the_agents_again(home, where):
    agents = _Agents()

    def stop():
        agents.calls.append("stop")
        if where == "stop":
            _unit_failed()

    steps = [sm.stop_step(stop, agents.start, _unit_failed if where == "reading" else lambda: [])]
    with pytest.raises(sm.MoveError, match="the host agents are started again and nothing has changed"):
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)
    assert agents.calls == ["stop", "start"]
    assert json.loads(sm.journal_file(home).read_text())["done"] == []


def test_a_start_again_that_fails_in_any_way_says_the_agents_are_left_stopped_and_the_two_ways_on(home):
    steps = [sm.stop_step(lambda: None, _unit_failed, lambda: [TWO[0]])]
    with pytest.raises(sm.MoveError) as e:
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)
    assert "they are left stopped: run ao switch-over move again, or ao switch-over undo, either of which starts " in (
        str(e.value)
    )


def test_a_refusal_whose_start_fails_names_the_two_ways_on(home):
    def start():
        raise OSError("no unit")

    steps = [sm.stop_step(lambda: None, start, lambda: [_blocker()])]
    with pytest.raises(sm.MoveError) as e:
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)
    assert str(e.value).endswith(
        "they are left stopped: run ao switch-over move again, or ao switch-over undo, either of which starts them"
    )


def test_a_step_failing_two_steps_after_the_stop_says_the_agents_are_left_stopped(home):
    def fail(_journal):
        raise OSError("the settings could not be written")

    steps = [
        sm.stop_step(lambda: None, lambda: None, lambda: []),
        sm.Step("logins", lambda _journal: None),
        sm.Step("settings", fail),
    ]
    with pytest.raises(sm.MoveError, match="could not be written; the host agents are left stopped: run ao switch-ov"):
        sm.run(steps, home / "switch-over" / "answers.yml", home, NOW)


# TD-2385, §4.9e *The window*: what `window` and `reading_at` hand on — step 1 and the second reading refusing on
# the check of the home as it stands, steps 5 and 6 refusing on a blocker found under the window, the container nodes
# read where none are given, a node home with no profiles left alone, and the backup's reading taking the repos' teams,
# the registered checkouts and a container node's profiles from the backup.

from sessionorc import containers as containers_mod  # noqa: E402
from shiftlead import flow3  # noqa: E402
from shiftlead import org as org_mod  # noqa: E402
from shiftlead import profiles as profiles_mod  # noqa: E402
from shiftlead import switchover as switchover_mod  # noqa: E402


def _check_now(h, answers):
    """The check on the home as it stands, as `ao switch-over check` reads it: its stored records and its teams'
    record read by the check itself, so a blocker of the day can be found."""
    org = org_mod.with_settings(
        org_mod.load(h / "org.yml"), settings_mod.teams(settings_mod.read(h / "settings.yml") or {})
    )
    profs, default = profiles_mod.load(sm.profiles_read(h / "profiles.yml", h), with_logins=False)
    return switchover_mod.reading(org, profs, default, host="h", repos=[], answers_path=answers, nodes={})


def _live_member(h):
    from sessionorc import models

    rec = models.Session(id="w2", name="w2", kind="claude", adapter="claude-code", dir="/w", team="grind",
                         unattended=True, profile="p")  # fmt: skip
    (h / "sessions" / "w2.json").write_text(json.dumps(rec.to_dict()))


def test_a_window_reading_the_home_refuses_a_live_member_at_step_one_with_the_agents_never_stopped(today):
    _live_member(today)
    agents = _Agents()
    answers = today / "switch-over" / "answers.yml"
    at = lambda root: sm.reading_at(root, answers, host="h", repos=[], home=today, nodes={})  # noqa: E731
    steps = sm.window(answers, lambda: _check_now(today, answers), at, agents.stop, agents.start, host="h",
                      home=today, nodes={})  # fmt: skip
    refused = r"check refuses the move, and nothing has changed:\n  team grind: is not stopped: w2"
    with pytest.raises(sm.MoveError, match=refused):
        sm.run(steps, answers, today, now=NOW)
    assert agents.calls == [] and (today / "profiles.yml").is_file()
    assert json.loads(sm.journal_file(today).read_text())["done"] == []


def test_a_window_whose_check_refuses_only_once_the_agents_are_stopped_starts_them_again(today):
    agents = _Agents()
    answers = today / "switch-over" / "answers.yml"
    at = lambda root: sm.reading_at(root, answers, host="h", repos=[], home=today, nodes={})  # noqa: E731
    reads = []

    def read():
        reads.append(1)
        if len(reads) == 2:
            _live_member(today)  # a team's member started between the first reading and the stop
        return _check_now(today, answers)

    steps = sm.window(answers, read, at, agents.stop, agents.start, host="h", home=today, nodes={})
    with pytest.raises(sm.MoveError, match="read once more with the host agents stopped, refuses the move"):
        sm.run(steps, answers, today, now=NOW)
    assert agents.calls == ["stop", "start"] and len(reads) == 2
    assert json.loads(sm.journal_file(today).read_text())["done"] == ["check", "nodes"]
    assert (today / "profiles.yml").is_file() and not (today / "logins.yml").exists()


def test_a_resume_after_a_profile_the_answers_do_not_name_was_added_is_refused_at_step_five(today, tmp_path):
    steps, answers = _today_window(today, _Agents())
    sm.run(steps[:4], answers, today, now=NOW)  # up to step 4, the backup
    (today / "profiles.yml").write_text(
        (today / "profiles.yml").read_text() + f"  q: {{config_dir: {tmp_path / 'claude-q'}}}\n"
    )
    with pytest.raises(sm.MoveError, match="step 'logins': the check now refuses the move"):
        sm.run(_today_window(today, _Agents())[0], answers, today, now=NOW)
    assert (today / "profiles.yml").is_file() and not (today / "logins.yml").exists()
    assert "logins" not in json.loads(sm.journal_file(today).read_text())["done"]


def test_a_blocker_the_backups_reading_finds_refuses_step_six_before_any_write(today):
    answers = today / "switch-over" / "answers.yml"

    def at(root):
        got = sm.reading_at(root, answers, host="h", repos=[], home=today, nodes={})
        got.blockers.append(_blocker(day=False))
        return got

    agents = _Agents()
    steps = sm.window(answers, lambda: _check_now(today, answers), at, agents.stop, agents.start, host="h",
                      home=today, nodes={})  # fmt: skip
    settings = (today / "settings.yml").read_text()
    with pytest.raises(sm.MoveError, match="step 'settings': the check now refuses the move:\n  team ao-grind"):
        sm.run(steps, answers, today, now=NOW)
    assert (today / "settings.yml").read_text() == settings and "teams" in yaml.safe_load(
        (today / "org.yml").read_text()
    )


def test_a_window_given_no_nodes_moves_the_container_nodes_the_home_declares(today, monkeypatch):
    node, nodes = _with_node(today)
    monkeypatch.setattr(containers_mod, "container_nodes", lambda: nodes)
    answers = today / "switch-over" / "answers.yml"
    at = lambda root: sm.reading_at(root, answers, host="h", repos=[], home=today, nodes=nodes)  # noqa: E731
    agents = _Agents()
    steps = sm.window(answers, lambda: at(today), at, agents.stop, agents.start, host="h", home=today)
    sm.run(steps, answers, today, now=NOW)
    assert (sm.backup_dir(today) / "nodes/box/home/profiles.yml").is_file() and not (node / "profiles.yml").exists()
    assert list(logins_mod.load(node)["logins"]) == ["claude-code:box"]


def test_a_container_node_home_with_no_profiles_is_given_no_logins_file(today):
    from types import SimpleNamespace

    node, nodes = _with_node(today)
    empty = today / "nodes" / "empty" / "home"
    _rec(empty / "sessions", "e1", adapter="claude-code", state="exited")
    nodes["empty"] = SimpleNamespace(node_dir=empty.parent)
    steps, answers = _node_window(today, _Agents(), nodes=nodes)
    sm.run(steps, answers, today, now=NOW)
    assert (node / "logins.yml").is_file() and not (empty / "logins.yml").exists()


def test_the_backups_reading_takes_the_repos_teams_the_aggregate_adds(today):
    answers = today / "switch-over" / "answers.yml"
    more = today / "org-more.yml"
    org = yaml.safe_load((today / "org.yml").read_text())
    org["teams"]["docs"] = {"repo": "d", "manager": {"role": "person"}, "members": [{"role": "grinder"}]}
    more.write_text(yaml.safe_dump(org))
    bare = sm.reading_at(today, answers, host="h", repos=[], home=today, nodes={})
    got = sm.reading_at(
        today, answers, host="h", repos=[], aggregate=lambda _org: org_mod.load(more), home=today, nodes={}
    )
    assert [p.name for p in bare.plans] == ["grind"] and [p.name for p in got.plans] == ["docs", "grind"]


def test_the_backups_reading_finds_a_flow_in_a_registered_checkout(today, tmp_path):
    checkout = tmp_path / "r"  # the checkout of team grind's repo, r
    d = checkout / ".shiftlead" / "flows" / "theirs"
    d.mkdir(parents=True)
    text = (flow3.PACKAGE_DIR / "design-wise" / "flow.yml").read_text()
    (d / "flow.yml").write_text(text.replace("name: design-wise", "name: theirs"))
    answers = today / "switch-over" / "answers.yml"
    doc = yaml.safe_load(answers.read_text())
    doc["teams"]["grind"]["flow"] = "theirs"
    answers.write_text(yaml.safe_dump(doc))

    def lost(r):
        return [b for b in r.blockers if "theirs is no format-3 flow" in b.what]

    assert lost(sm.reading_at(today, answers, host="h", repos=[], home=today, nodes={}))
    assert not lost(sm.reading_at(today, answers, host="h", repos=[checkout], home=today, nodes={}))


def test_the_backups_reading_after_step_five_finds_a_container_nodes_logins_in_the_backup(today):
    node, nodes = _with_node(today)
    steps, answers = _node_window(today, _Agents(), nodes=nodes)
    sm.run(steps[:5], answers, today, now=NOW)  # up to step 5, the node's profiles.yml gone
    assert not (node / "profiles.yml").exists()
    got = sm.reading_at(sm.backup_dir(today), answers, host="h", repos=[], home=today, nodes=nodes)
    assert [lg.key for lg in got.node_made["box"]] == ["claude-code:box"]


# TD-2388 (the test audit of #4961): an undo killed once the teams' record is back, the files a backup lacked, and the
# commits of steps 5 and undo at a home that is a work tree.


def test_an_undo_killed_once_the_teams_record_is_put_back_is_not_refused(home, tmp_path, monkeypatch):
    """Killed after `host.json` is copied back, the home's teams read as started again: only the journal's `undo` lets
    the half-restored home be undone."""
    journal, before = _window(home, tmp_path, monkeypatch)

    def killed(*_a, **_kw):
        raise OSError("killed")

    monkeypatch.setattr(sm.defs, "commit", killed)
    with pytest.raises(OSError):
        sm.undo(home, today="2026-11-29")
    monkeypatch.undo()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    assert (home / "host.json").read_bytes() == before["host.json"], "the teams' record is back as it was"
    again = sm.Journal.load(sm.journal_file(home))
    assert sm.UNDOING in again.done
    assert sm.undo_refusal(again, ["ao-grind"], home=home) is None


def test_undo_removes_each_file_the_backup_held_none_of(home):
    (home / "settings.yml").write_text("teams: {}\n")
    sm.back_up(home)
    for name in ("org.yml", "hosts.yml", "profiles.yml"):
        (home / name).write_text("{}\n")
    sm.undo(home, today="2026-11-29")
    for name in ("org.yml", "hosts.yml", "profiles.yml"):
        assert not (home / name).exists(), name
    assert (home / "settings.yml").read_text() == "teams: {}\n"


def _subjects(home):
    import subprocess

    cp = subprocess.run(["git", "-C", str(home), "log", "--format=%s"], capture_output=True, text=True, check=True)
    return cp.stdout.splitlines()


def test_step_five_and_undo_each_commit_the_homes_definitions(home, tmp_path, monkeypatch):
    from sessionorc import defs

    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    (home / "profiles.yml").write_text("profiles: {grind: {adapter: claude-code}}\n")
    assert defs.init(home)
    sm.back_up(home)
    sm.host_logins(_made(tmp_path), home)
    assert _subjects(home)[0].startswith("switch-over: logins from profiles (claude-code:paul, gemini:reader)")
    assert defs.clean(home / "logins.yml"), "logins.yml is committed as written"
    sm.undo(home, today="2026-11-29")
    assert _subjects(home)[0] == "switch-over: undone, the home put back from its backup"
    assert defs.clean(home / "profiles.yml"), "profiles.yml is committed as put back"


# TD-2389, §4.9e *The window*: a move refused at step 1, 2 or 3 has changed nothing, so a run after the answers are
# corrected begins the journal again instead of refusing them as changed; a step 3 that could not start the host agents
# again is marked, so a later refusal says they may be stopped.


def test_a_move_refused_at_the_check_runs_again_once_its_answers_are_corrected(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match="check refuses the move, and nothing has changed"):
        sm.run(_agent_window(agents, [[_blocker()]]), answers, home, NOW)
    assert json.loads(sm.journal_file(home).read_text())["done"] == []
    answers.write_text(ANSWERS + "  more: {flow: build}\n")  # the check's cure, made in the answers
    later = datetime(2026, 11, 28, 22, tzinfo=UTC)
    got = sm.run(_agent_window(agents, [[], []]), answers, home, later)
    assert got.done == ["check", "stop", "logins", "start"], "no undo between"
    assert got.answers == sm.answers_hash(answers) and got.at == "2026-11-28T22:00:00Z", "the journal begun again"
    assert agents.calls == ["stop", "start"]


def test_a_move_refused_at_the_second_reading_runs_again_once_its_answers_are_corrected(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    with pytest.raises(sm.MoveError, match="read once more with the host agents stopped"):
        sm.run(_agent_window(agents, [[], [_blocker()]], nodes=True), answers, home, NOW)
    assert json.loads(sm.journal_file(home).read_text())["done"] == ["check", "nodes"], "the home's window at step 3"
    answers.write_text(ANSWERS + "  more: {flow: build}\n")
    agents.calls.clear()
    got = sm.run(_agent_window(agents, [[], []], nodes=True), answers, home, NOW)
    assert got.done == ["check", "nodes", "stop", "logins", "start"], "no undo between"
    assert agents.calls == ["stop", "start"]


def test_a_step_3_that_left_the_agents_stopped_is_marked_and_a_later_refusal_says_they_may_be(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"

    def start():
        raise OSError("no unit")

    reads = iter([[], [_blocker()]])
    with pytest.raises(sm.MoveError, match="they are left stopped"):
        sm.run([sm.check_step(lambda: next(reads)), sm.stop_step(agents.stop, start, lambda: next(reads))],
               answers, home, NOW)  # fmt: skip
    doc = json.loads(sm.journal_file(home).read_text())
    assert doc["done"] == ["check"] and doc["unstarted"] is True
    answers.write_text(ANSWERS + "  more: {flow: build}\n")
    with pytest.raises(sm.MoveError, match=r"nothing has changed:\n.*; the host agents may be left stopped, an earlier "
                       r"step 3 having failed to start them again: run ao switch-over undo, which starts them, or "
                       r"start them yourself and run ao switch-over move again"):  # fmt: skip
        sm.run(_agent_window(agents, [[_blocker()]]), answers, home, NOW)
    assert sm.Journal.load(sm.journal_file(home)).unstarted, "kept by the journal begun again"
    agents.calls.clear()
    got = sm.run(_agent_window(agents, [[], []]), answers, home, NOW)
    assert got.done[-1] == "start" and agents.calls == ["stop", "start"]


def test_a_window_begun_again_with_the_agents_maybe_stopped_names_only_ways_on_that_work(home):
    """TD-2402: after a step 3 that left the agents stopped, the answers edited, the window begins again and step 2
    asks the home's agent for each ssh node's report, which fails while it is stopped. The words name undo, and
    starting the agents by hand before moving again, never a move alone, which reads step 2 the same way each time."""
    answers = home / "switch-over" / "answers.yml"
    sm.Journal(sm.answers_hash(answers), "2026-11-28T21:05:00Z", ["check", "nodes"], unstarted=True).save(
        sm.journal_file(home)
    )
    answers.write_text(ANSWERS + "  more: {flow: build}\n")

    def nodes(_journal):
        raise OSError("the host agent is stopped")

    steps = [sm.check_step(lambda: []), sm.Step("nodes", nodes)]
    for _ in range(2):  # a second move reads step 2 the same way: the words are the same
        with pytest.raises(sm.MoveError) as e:
            sm.run(steps, answers, home, NOW)
        said = str(e.value)
        assert said.startswith("step 'nodes' failed: the host agent is stopped; the host agents may be left stopped")
        assert said.endswith("run ao switch-over undo, which starts them, or start them yourself and run ao "
                             "switch-over move again")  # fmt: skip
        assert "either of which starts them" not in said
    assert sm.Journal.load(sm.journal_file(home)).done == ["check"]


def test_an_unreadable_answers_file_says_the_agents_may_be_left_stopped(home):
    """TD-2402: the refusal for an answers file that cannot be read reads the journal's mark as a step's does."""
    answers = home / "switch-over" / "answers.yml"
    sm.Journal(sm.answers_hash(answers), "2026-11-28T21:05:00Z", ["check"], unstarted=True).save(sm.journal_file(home))
    answers.unlink()
    answers.mkdir()  # read as a file, it raises
    with pytest.raises(sm.MoveError) as e:
        sm.run([sm.check_step(lambda: [])], answers, home, NOW)
    assert "cannot be read" in str(e.value) and str(e.value).endswith(sm.MAY_BE_STOPPED.removeprefix("; "))


@pytest.mark.parametrize("done", [["check"], ["check", "stop", "logins", "start", "marker"]])
def test_an_unreadable_answers_file_says_nothing_of_the_agents_where_nothing_says_they_are_stopped(home, done):
    """TD-2416: with no mark, before step 3 or once the window has finished and started them."""
    answers = home / "switch-over" / "answers.yml"
    sm.Journal(sm.answers_hash(answers), "2026-11-28T21:05:00Z", done).save(sm.journal_file(home))
    answers.unlink()
    answers.mkdir()  # read as a file, it raises
    with pytest.raises(sm.MoveError) as e:
        sm.run([sm.check_step(lambda: [])], answers, home, NOW)
    assert "cannot be read" in str(e.value) and str(e.value).endswith("run ao switch-over check --answers")


@pytest.mark.parametrize(("done", "unstarted"), [(["check"], True), (["check", "stop"], False)])
def test_the_refusal_after_an_undo_that_stopped_part_way_says_nothing_of_the_agents(home, done, unstarted):
    """TD-2416: a window marked, or stopped and not started, is not told to run the move again beside the refusal
    that forbids it (§4.9e *The window*)."""
    answers = home / "switch-over" / "answers.yml"
    journal = sm.Journal(sm.answers_hash(answers), "2026-11-28T21:05:00Z", [*done, sm.UNDOING], unstarted=unstarted)
    journal.save(sm.journal_file(home))
    with pytest.raises(sm.MoveError) as e:
        sm.run([sm.check_step(lambda: [])], answers, home, NOW)
    assert str(e.value) == (
        "an undo of this window stopped part way, so its files are half put back: run ao switch-over undo again "
        "to finish it, then begin a new window (design §4.9e The window)"
    )


def test_the_unstarted_mark_is_dropped_once_step_3_starts_the_agents_again(home):
    agents = _Agents()
    answers = home / "switch-over" / "answers.yml"
    journal = sm.Journal(sm.answers_hash(answers), "2026-11-28T21:05:00Z", ["check"], unstarted=True)
    journal.save(sm.journal_file(home))
    with pytest.raises(sm.MoveError) as e:  # step 3 refuses, and its start works
        sm.run(_agent_window(agents, [[_blocker()]]), answers, home, NOW)
    assert str(e.value).endswith("the host agents are started again and nothing has changed")
    assert not sm.Journal.load(sm.journal_file(home)).unstarted
    assert "unstarted" not in json.loads(sm.journal_file(home).read_text())


def test_what_each_host_registry_answered_is_kept_beside_the_others(home):
    """TD-2410 (§4.9e *The window* step 6): the window keeps every other host's answer, not the last asked alone, so a
    run resumed with the host agents stopped lands the teams placed on each."""
    sm.Journal("h", "2026-11-28T21:05:00Z", ["check"]).save(sm.journal_file(home))
    sm.keep_asked("a", ["/a"], home)
    sm.keep_asked("b", ["/b"], home)
    assert sm.asked_repos(home) == {"a": ["/a"], "b": ["/b"]}
    sm.keep_asked("a", ["/a2"], home)
    assert sm.asked_repos(home) == {"a": ["/a2"], "b": ["/b"]}, "a host asked again has its newer answer kept"


def test_the_move_drops_the_balances_review_line(tmp_path):
    """§4.9d *What the cut-over's move must produce*, *Holds new work* (TD-2540): `balance` is kept but for its
    `review` line, which has no seat to read after the cut-over; a balance whose only line it was goes."""
    plan = TeamPlan(name="grind", repo="shiftlead", host="kmaster", flow="build", logins=["claude:main"])
    got = sm.team_settings(plan, {"balance": {"prs": 10, "oldest": "2d", "review": True}, "reserve": 5}, None)
    assert got["balance"] == {"prs": 10, "oldest": "2d"} and got["reserve"] == 5
    assert "balance" not in sm.team_settings(plan, {"balance": {"review": True}}, None)
