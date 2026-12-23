"""§4.5 *What asks first* (TD-3440): no Go with it button on the Inbox's rows asks first, the ledger row's among
them, which no page fixture draws. The other controls are held where their rows are tested."""

from __future__ import annotations

import pathlib
import re

import pytest

ROWS = pathlib.Path(__file__).resolve().parent.parent / "src/shiftlead/ui/templates/inbox_row.html"


@pytest.mark.unit
def test_no_go_with_it_button_asks_first():
    buttons = re.findall(r"<button(?:(?!<button).)*?>Go with it</button>", ROWS.read_text(), re.S)
    assert len(buttons) == 5, "the mail row's two, the orphaned row's, the board row's and the ledger row's"
    assert [b for b in buttons if "data-confirm" in b] == []
