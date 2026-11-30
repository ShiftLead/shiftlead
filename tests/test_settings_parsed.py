"""The settings file is parsed again only once it has changed, and each caller has a copy of its own (TD-2507)."""

from __future__ import annotations

import os
import time

import pytest
import yaml

from sessionorc import settings, yamltext


@pytest.fixture
def parses(monkeypatch):
    """Each text parsed, in order."""
    seen: list[str] = []
    real = yamltext.load

    def load(text):
        seen.append(text)
        return real(text)

    monkeypatch.setattr(yamltext, "load", load)
    monkeypatch.setattr(settings, "_parsed_docs", {})
    return seen


@pytest.fixture
def settled(monkeypatch):
    """A file counts as settled at once, whatever its age."""
    monkeypatch.setattr(settings, "PARSED_AGE", -3600.0)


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
    monkeypatch.setattr(settings, "PARSED_AGE", 3600.0)  # a slow machine's two seconds may pass between these lines
    p = tmp_path / "settings.yml"
    p.write_text("a: 1\n")
    settings.load(p)
    settings.load(p)
    assert len(parses) == 2 and settings._parsed_docs == {}
    later = time.time_ns() + int((settings.PARSED_AGE + 1) * 1e9)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(settings.time, "time_ns", lambda: later)
        settings.load(p)
    settings.load(p)
    assert len(parses) == 3


def test_a_broken_file_is_kept_as_nothing_and_reads_once_mended(tmp_path, parses, settled):
    p = tmp_path / "settings.yml"
    p.write_text("a: [1\n")
    with pytest.raises(yaml.YAMLError):
        settings._parsed(p)
    assert settings.load(p) == {} and settings.read(p) is None and settings._parsed_docs == {}
    p.write_text("a: [1]\n")
    assert settings.load(p) == {"a": [1]}
    p.write_text("")
    assert settings.read(p) == {} and settings.load(p) == {}
