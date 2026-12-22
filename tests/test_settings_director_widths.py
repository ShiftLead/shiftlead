"""TD-3268 (design §4.5 *Widths*, §4.5a *Settings page*): the Settings page's Director card fits a phone's, a tablet's
and a desk's window. Its level's pick, whose options say what each level means, shrinks to its column and leaves its
note room beside it; a layer's path wraps and its Open file keeps a column of its own; under 721 px each row is one
column. `scripts/page_widths.py` reads the page itself on a scratch home made with `look_home.py --director`."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from shiftlead import org as orgmod
from shiftlead import prefs

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "src" / "shiftlead" / "ui" / "static" / "app.css").read_text(encoding="utf-8")

pytestmark = pytest.mark.unit


def _body(selector: str, css: str = CSS) -> str:
    """The declarations of the one rule whose selector list is `selector`, comments left out."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    got = [b for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if " ".join(s.split()) == selector]
    assert len(got) == 1, f"one rule for {selector!r}, found {len(got)}"
    return got[0]


def _narrow() -> str:
    """The `@media (max-width: 720px)` block that lays the settings rows out in one column."""
    for m in re.finditer(r"@media \(max-width: 720px\) \{", CSS):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(CSS[i], 0)
            i += 1
        block = CSS[m.end() : i - 1]
        if ".setpage .setrow, .setpage .setvals" in block:
            return block
    raise AssertionError("no narrow block for the settings rows")


def test_the_level_s_pick_shrinks_and_its_note_keeps_room_beside_it():
    cols = _body(".setpage .setrow.setdirlevelrow")
    assert "grid-template-columns: 160px minmax(0, max-content) minmax(12em, 1fr)" in cols, "the note keeps 12em"
    assert "min-width: 0" in _body(".setpage .setdirlevelrow > .setin"), "the pick shrinks below its options' width"


def test_a_layer_s_path_wraps_and_its_open_file_keeps_a_column():
    assert "grid-template-columns: 160px minmax(0, 1fr) auto" in _body(".setpage .setrow.setdirlayer")
    assert "overflow-wrap: anywhere" in _body(".setpage .setdirlayer > .note")


def test_under_721_px_both_rows_are_one_column():
    block = _narrow()
    sel = ".setpage .setrow:is(.setdirlevelrow, .setdirlayer)"
    assert re.search(re.escape(sel) + r"[^{]*\{ grid-template-columns: minmax\(0, 1fr\); \}", block), block


def test_the_card_marks_its_level_row(tmp_path, monkeypatch):
    from test_ui_entry import client, fake, world

    monkeypatch.setattr(prefs, "listing", lambda roots=None: [prefs.Layer("package", prefs.PACKAGE, True)])
    world(tmp_path)
    org = tmp_path / "home" / "org.yml"
    org.write_text(org.read_text() + "director: {}\n")

    class Fake(fake([])):
        async def call(self, method, **kw):
            if method == "settings":
                return {"director": {"level": "conservative"}}
            return await super().call(method, **kw)

    page = client(monkeypatch, tmp_path, Fake).get("/settings").text
    row = page[page.index('id="setdirector"') :]
    assert re.search(r'<label class="setrow setdirlevelrow"><span class="setlabel">level</span>\s*<select', row)
    assert 'class="setrow setdirlayer"' in row


def test_look_home_s_director_defines_the_seat(tmp_path):
    spec = importlib.util.spec_from_file_location("look_home", ROOT / "scripts" / "look_home.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.write_director(tmp_path)
    assert orgmod.load(tmp_path / "org.yml").director is not None, "org.yml's director: {} defines the seat"
