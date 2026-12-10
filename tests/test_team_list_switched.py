"""`ao team list`'s switched teams (design §4.7 `ao team list`, §4.9d *Before and after the cut-over*; TD-2704): a
switched team no definition gives the org is listed from `settings.yml` by its `team_show` read — *running · n
sessions* or *stopped* with *n finishing*, its label where it has one and the bare name where it has none, its
*cannot run* line, and a row of its own where the read is refused — once, even where a file also defines it, and with
no *no team defined* line above the rows of a home whose only teams are switched ones."""

from __future__ import annotations

import pytest
import yaml

from shiftlead import cli, teamrun
from shiftlead import org as orgmod

HEADS = {
    "ao-run": {"head": {"word": "running", "sessions": 2, "finishing": 0}, "host": "kmaster"},
    "ao-one": {"head": {"word": "running", "sessions": 1, "finishing": 0}, "host": "kmaster"},
    "ao-stop": {
        "label": "Night builders",
        "head": {"word": "stopped", "sessions": 0, "finishing": 3},
        "host": "kmaster",
        "cannot_run": "ao-stop cannot run the build stage: its login list is empty",
    },
}
DOC = {
    "cut_over": "2026-12-01",
    "teams": {
        "ao-run": {"repo": "shiftlead"},
        "ao-one": {"repo": "shiftlead"},
        "ao-stop": {"repo": "shiftlead", "label": "Night builders"},
        "ao-gone": {"repo": "shiftlead", "label": "Gone away"},
        "ao-file": {"repo": "shiftlead"},  # a file defines it too: listed once, as the definition's row
    },
}


def _file_team() -> orgmod.TeamDef:
    return orgmod.TeamDef(name="ao-file", manager=orgmod.ManagerDef(role="manager", name="manager-f"), members=[])


@pytest.fixture
def listed(monkeypatch):
    """`ao team list` on a home whose `settings.yml` holds `DOC`, with `org` as the org; returns a runner that gives
    (its prose lines by name, its `--json` rows)."""
    shows: list[str] = []

    def call(m, **kw):
        if m == "team_show":
            shows.append(kw["team"])
            if kw["team"] == "ao-gone":
                raise cli.AgentError("the home is not in reach")
            return {"repo": "shiftlead", **HEADS.get(kw["team"], {"head": {"word": "stopped"}})}
        return [] if m == "list" else {}

    monkeypatch.setattr(cli, "call_sync", call)
    monkeypatch.setattr(teamrun, "waiting_of_home", lambda call: {})
    monkeypatch.setattr(teamrun, "flow_view", lambda *a, **kw: {})
    monkeypatch.setattr(cli.settings_mod, "read", lambda: DOC)

    def run(org: orgmod.Org, capsys) -> tuple[str, list[dict]]:
        monkeypatch.setattr(cli, "_org_here", lambda: org)
        assert cli.main(["team", "list"]) == 0
        out = capsys.readouterr().out
        assert cli.main(["--json", "team", "list"]) == 0
        return out, yaml.safe_load(capsys.readouterr().out)["teams"]

    run.shows = shows
    return run


def _line(out: str, start: str) -> str:
    got = [x for x in out.splitlines() if x.startswith(start + " ")]
    assert len(got) == 1, (start, out)
    return " ".join(got[0].split())


def test_a_running_switched_team_says_its_session_count_by_its_bare_name(listed, capsys):
    out, _ = listed(orgmod.Org(), capsys)
    assert _line(out, "ao-run") == "ao-run running · 2 sessions repo: shiftlead host: kmaster [settings.yml]"
    assert _line(out, "ao-one") == "ao-one running · 1 session repo: shiftlead host: kmaster [settings.yml]"
    assert "shown as" not in _line(out, "ao-run") and "None" not in out


def test_a_stopped_switched_team_says_what_is_finishing_and_why_it_cannot_run(listed, capsys):
    out, rows = listed(orgmod.Org(), capsys)
    head = 'ao-stop (shown as "Night builders")'
    assert _line(out, head) == f"{head} stopped · 3 finishing repo: shiftlead host: kmaster [settings.yml]"
    lines = out.splitlines()
    at = next(i for i, x in enumerate(lines) if x.startswith(head))
    assert lines[at + 1].strip() == HEADS["ao-stop"]["cannot_run"]  # under its own row
    row = next(r for r in rows if r["name"] == "ao-stop")
    assert (row["finishing"], row["cannot_run"], row["label"]) == (3, HEADS["ao-stop"]["cannot_run"], "Night builders")


def test_a_switched_team_whose_read_is_refused_keeps_its_row(listed, capsys):
    out, rows = listed(orgmod.Org(), capsys)
    head = 'ao-gone (shown as "Gone away")'
    assert _line(out, head) == f"{head} not read: the home is not in reach repo: shiftlead [settings.yml]"
    assert next(r for r in rows if r["name"] == "ao-gone")["unread"] == "the home is not in reach"
    # the rows after it are still read and listed
    assert {r["name"] for r in rows} == {"ao-run", "ao-one", "ao-stop", "ao-gone", "ao-file"}


def test_a_home_whose_only_teams_are_switched_says_no_team_defined_nowhere(listed, capsys):
    out, _ = listed(orgmod.Org(), capsys)
    assert "no team defined" not in out
    assert out.splitlines()[0].startswith("ao-file ")  # the rows start at once, in the file's order


def test_a_switched_team_a_file_also_defines_is_listed_once(listed, capsys):
    out, rows = listed(orgmod.Org(teams={"ao-file": _file_team()}), capsys)
    assert [r["name"] for r in rows].count("ao-file") == 1
    assert not next(r for r in rows if r["name"] == "ao-file").get("switched")  # the definition's row, not a switched
    assert len([x for x in out.splitlines() if x.startswith("ao-file ")]) == 1
    assert "ao-file" not in listed.shows  # never read as a switched team
