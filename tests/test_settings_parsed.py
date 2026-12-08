"""The settings file is parsed again only once it has changed, and each caller has a copy of its own (TD-2507)."""

from __future__ import annotations

import os
import time

import pytest
import yaml

from sessionorc import logins, settings, yamltext
from shiftlead import profiles


@pytest.fixture
def parses(monkeypatch):
    """Each text parsed, in order."""
    seen: list[str] = []
    real = yamltext.load

    def load(text, *a, **k):
        seen.append(text)
        return real(text, *a, **k)

    monkeypatch.setattr(yamltext, "load", load)
    monkeypatch.setattr(yamltext, "_parsed", {})
    return seen


@pytest.fixture
def settled(monkeypatch):
    """A file counts as settled at once, whatever its age."""
    monkeypatch.setattr(yamltext, "PARSED_AGE", -3600.0)


def test_an_unchanged_file_is_parsed_once_for_load_and_read_alike(tmp_path, parses, settled):
    p = tmp_path / "settings.yml"
    p.write_text("teams: {a: {repo: r}}\n")
    for _ in range(3):
        assert settings.load(p) == settings.read(p) == {"teams": {"a": {"repo": "r"}}}
    assert len(parses) == 1


def test_a_caller_that_writes_into_its_document_changes_no_other_callers(tmp_path, parses, settled):
    p = tmp_path / "settings.yml"
    p.write_text("teams: {a: {repo: r}}\n")
    for _ in range(2):  # the first is handed the parse, the second the kept copy
        doc = settings.load(p)
        doc["teams"]["a"]["repo"] = "other"
        doc["more"] = 1
    assert settings.load(p) == {"teams": {"a": {"repo": "r"}}}


def test_a_changed_file_is_read_as_it_is_now(tmp_path, parses, settled):
    p = tmp_path / "settings.yml"
    settings.save({"a": 1}, p)
    assert settings.load(p) == {"a": 1}
    settings.save({"a": 2}, p)  # replaced whole: the same size, another inode
    assert settings.load(p) == {"a": 2}
    st = p.stat()
    p.write_text("a: 3\n")  # in place, same size, its mtime put back
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert settings.load(p) == {"a": 3}
    p.unlink()
    assert settings.load(p) == {} and settings.read(p) is None


def test_a_file_written_moments_ago_is_parsed_each_time_and_kept_once_it_has_settled(tmp_path, parses, monkeypatch):
    monkeypatch.setattr(yamltext, "PARSED_AGE", 3600.0)  # a slow machine's two seconds may pass between these lines
    p = tmp_path / "settings.yml"
    p.write_text("a: 1\n")
    settings.load(p)
    settings.load(p)
    assert len(parses) == 2 and yamltext._parsed == {}
    later = time.time_ns() + int((yamltext.PARSED_AGE + 1) * 1e9)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(yamltext.time, "time_ns", lambda: later)
        settings.load(p)
    settings.load(p)
    assert len(parses) == 3


def test_a_broken_file_is_kept_as_nothing_and_reads_once_mended(tmp_path, parses, settled):
    p = tmp_path / "settings.yml"
    p.write_text("a: [1\n")
    with pytest.raises(yaml.YAMLError):
        yamltext.load_file(p)
    assert settings.load(p) == {} and settings.read(p) is None and yamltext._parsed == {}
    p.write_text("a: [1]\n")
    assert settings.load(p) == {"a": [1]}
    p.write_text("")
    assert settings.read(p) == {} and settings.load(p) == {}


def test_the_logins_and_the_profiles_are_parsed_once_however_many_accounts_are_looked_up(tmp_path, parses, settled):
    (tmp_path / "logins.yml").write_text("logins: {'claude-code:x': {extra_args: [--y]}}\n")
    (tmp_path / "profiles.yml").write_text("default: a\nprofiles: {a: {account: x, extra_args: [--y]}}\n")
    for _ in range(5):
        assert profiles.account_of("a", profiles.DEFAULT_ADAPTER, tmp_path / "profiles.yml") == "x"
    assert len(parses) == 2
    got, _ = profiles.load(tmp_path / "profiles.yml")
    got["a"].extra_args.append("--z")
    assert profiles.load(tmp_path / "profiles.yml")[0]["a"].extra_args == ["--y"]
    held = logins.load(tmp_path)
    assert held is not None
    held["logins"]["claude-code:x"]["extra_args"].append("--z")  # `load` copies one level of an entry, no deeper
    assert (logins.load(tmp_path) or {})["logins"]["claude-code:x"]["extra_args"] == ["--y"]
    (tmp_path / "logins.yml").write_text("logins: [1]\n")
    with pytest.raises(logins.LoginError):
        logins.load(tmp_path)
