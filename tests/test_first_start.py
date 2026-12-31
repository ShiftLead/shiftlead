"""A home's first start (design §4.9e *A new home, and one of the old shape*, TD-4748)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from sessionorc import agent, builtinstore, firststart, logins, teamstore
from sessionorc.store import HostStore
from shiftlead import cli
from tests import _homes

pytestmark = pytest.mark.unit


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(teamstore, "cut_over", _homes._cut_over)  # these homes are read as they are
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(root))
    return root


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_a_new_home_starts_switched(home):
    assert firststart.refusal() is None and files(home) == {}, "asking writes nothing"
    assert firststart.prepare() is None
    assert logins.load() == logins.empty()
    doc = yaml.safe_load((home / "settings.yml").read_text())
    assert teamstore.cut_over(doc)
    assert doc["builtins"] == {"default": {"models": builtinstore.PACKAGE_MODELS, "logins": []}}
    made = files(home)
    assert firststart.prepare() is None and files(home) == made, "a second start writes nothing"


def test_a_settings_file_the_person_wrote_keeps_its_lines(home):
    (home / "settings.yml").write_text("# mine\nscale:\n  live:\n    r: 2\n")
    assert firststart.prepare() is None
    text = (home / "settings.yml").read_text()
    assert text.startswith("cut_over: ") and text.endswith("# mine\nscale:\n  live:\n    r: 2\n")


@pytest.mark.parametrize(
    ("name", "text", "found"),
    [
        ("profiles.yml", "default: {}\n", "profiles.yml"),
        ("org.yml", "teams:\n  grind: {repo: r}\n", "`teams:` in org.yml"),
        ("org.yml", "director: {profile: p}\n", "`director:` in org.yml"),
        ("org.yml", "teams: [\n", "an org.yml that does not read"),
        ("switch-over/journal.json", "{}", "switch-over/journal.json"),
        ("switch-over/answers.yml", "teams: {}\n", "switch-over/answers.yml"),
    ],
)
def test_a_home_of_the_old_shape_is_told_what_to_do_and_left_as_it_is(home, name, text, found):
    (home / name).parent.mkdir(parents=True, exist_ok=True)
    (home / name).write_text(text)
    was = files(home)
    why = firststart.prepare()
    assert why and found in why and "ao switch-over move`" in why and str(home) in why
    assert firststart.refusal() == why and files(home) == was


def test_the_host_agent_does_not_start_on_one(home, monkeypatch, caplog):
    (home / "profiles.yml").write_text("default: {}\n")
    monkeypatch.setattr(agent, "HostAgent", lambda **kw: pytest.fail("an old home started an agent"))
    assert agent.main(["serve"]) == 1
    assert "ao switch-over move" in caplog.text and list(files(home)) == ["profiles.yml"]


@pytest.mark.parametrize("marked", ["the file", "the last reading"])
def test_a_switched_home_is_left_alone_whatever_else_it_holds(home, marked):
    (home / "profiles.yml").write_text("default: {}\n")
    if marked == "the file":
        (home / "settings.yml").write_text("cut_over: '2026-11-29'\n")
    else:
        (home / "settings.yml").write_text("cut_over: [\n")
        HostStore().save({"first_shape_off": True})
    was = files(home)
    assert firststart.prepare() is None and files(home) == was


def test_a_settings_file_that_does_not_read_is_left_as_it_is(home):
    (home / "settings.yml").write_text("scale: [\n")
    was = files(home)
    assert firststart.prepare() is None and files(home) == was


def test_an_ssh_node_is_read_by_its_profiles_alone(home):
    (home / "hosts.yml").write_text("home: elsewhere\nlocal: {name: n1}\n")
    (home / "org.yml").write_text("teams:\n  grind: {repo: r}\n")
    assert firststart.prepare() is None and logins.switched() and not (home / "settings.yml").exists()
    (home / "logins.yml").unlink()
    (home / "profiles.yml").write_text("default: {}\n")
    why = firststart.prepare()
    assert why and "ao switch-over move --host" in why and not logins.switched()


def test_ao_says_why_the_agent_is_down(home, monkeypatch, capsys):
    (home / "profiles.yml").write_text("default: {}\n")
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setattr(cli, "_session_by_ancestry", lambda: None)
    assert cli.main(["status"]) == 3
    assert "ao switch-over move" in capsys.readouterr().err
    assert os.listdir(home) == ["profiles.yml"]
