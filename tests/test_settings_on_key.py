"""A hand-typed `on:` in `settings.yml` is the key `on`, never YAML 1.1's boolean (design §5, TD-2739): §5's own
example block, written by hand, reads each switch as written."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sessionorc import settings, yamltext

DESIGN = Path(__file__).resolve().parents[1] / "docs" / "design" / "5-configuration.md"


def example() -> str:
    """§5's `settings.yml` example, the fenced block that holds `sweep: {on:`."""
    blocks = re.findall(r"```yaml\n(.*?)```", DESIGN.read_text(encoding="utf-8"), re.S)
    found = [b for b in blocks if "\nsweep: {on:" in b]
    assert len(found) == 1, "§5's settings.yml example is gone or doubled"
    return found[0]


def switches(text: str) -> tuple[str, str, str]:
    """The three switches' values as written: sweep's, notify.telegram's and notify.push's."""
    sweep = re.search(r"^sweep: \{on: (\w+),", text, re.M)
    tg = re.search(r"^  telegram: \{on: (\w+),", text, re.M)
    push = re.search(r"^  push: \{on: (\w+),", text, re.M)
    assert sweep and tg and push
    return sweep[1], tg[1], push[1]


def flip(text: str) -> str:
    """Every switch the other way, by hand, as a person's edit would."""
    other = {"true": "false", "false": "true"}
    return re.sub(r"(\{on: )(true|false)\b", lambda m: m[1] + other[m[2]], text)


@pytest.mark.parametrize("edit", [lambda t: t, flip], ids=["as-shown", "flipped"])
def test_the_design_example_reads_each_switch_as_written(tmp_path, monkeypatch, edit):
    monkeypatch.setattr(yamltext, "_parsed", {})
    text = edit(example())
    want = tuple(v == "true" for v in switches(text))
    p = tmp_path / "settings.yml"
    p.write_text(text, encoding="utf-8")
    doc = settings.load(p)
    assert settings.sweep(doc)["on"] is want[0]
    assert (settings.telegram(doc) is not None) is want[1]
    assert settings.push(doc)["on"] is want[2]
    assert settings.read(p) == doc  # what the home replicates to its nodes reads the same


def test_values_still_read_as_yaml_and_the_dump_reads_back(tmp_path, monkeypatch):
    monkeypatch.setattr(yamltext, "_parsed", {})
    p = tmp_path / "settings.yml"
    p.write_text("repos:\n  shiftlead: {sweep: off}\nsweep: {on: yes, every: 3d}\n", encoding="utf-8")
    doc = settings.load(p)
    assert doc["repos"]["shiftlead"]["sweep"] is False  # a value is YAML's, as before
    assert settings.sweep(doc) == {"on": True, "every": "3d", "off": ["shiftlead"]}
    settings.save(doc, p)
    monkeypatch.setattr(yamltext, "_parsed", {})
    assert settings.load(p) == doc


def test_other_files_keep_plain_yaml():
    assert yamltext.load("on: 1") == {True: 1}
    assert yamltext.load("on: 1", keys_as_written=True) == {"on": 1}
    assert yamltext.load("{ON: 1, 'yes': 2, no: [off]}", keys_as_written=True) == {"ON": 1, "yes": 2, "no": [False]}
