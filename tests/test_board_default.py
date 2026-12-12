"""`board:`'s two defaults (design §5 *The seams*, TD-2816): unset, the board read is the file
`docs/user_attention.md` where it is there, else the directory `docs/user_attention/`; a brief's `{board}` is the
directory wherever its `README.md` is in the checkout, even beside the file, else the file. §5 says both."""

from __future__ import annotations

from pathlib import Path

import pytest

from sessionorc import workorders
from shiftlead import repoconfig

DESIGN = Path(__file__).resolve().parents[1] / "docs" / "design" / "5-configuration.md"
FILE = "docs/user_attention.md"
DIR = "docs/user_attention/"


def make(root: Path, *, file: bool, folder: bool) -> Path:
    if file:
        (root / FILE).parent.mkdir(parents=True, exist_ok=True)
        (root / FILE).write_text("# Board\n", encoding="utf-8")
    if folder:
        (root / DIR).mkdir(parents=True, exist_ok=True)
        (root / DIR / "README.md").write_text("# Board\n", encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("file", "folder", "read", "slot"),
    [
        (True, True, ("defaulted", Path(FILE)), DIR),  # a split repo: the stub is read, the brief names the folder
        (True, False, ("defaulted", Path(FILE)), FILE),  # a v2 board file
        (False, True, ("defaulted", Path(DIR.rstrip("/"))), DIR),  # a folder with no stub
        (False, False, ("absent", None), FILE),  # none: the warning's path, and the brief names the file
    ],
    ids=["both", "file", "folder", "neither"],
)
def test_an_unset_board_defaults_as_section_5_says(tmp_path, file, folder, read, slot):
    root = make(tmp_path, file=file, folder=folder)
    assert workorders.board_path(root) == read
    assert repoconfig.layout(repoconfig.load(root))["{board}"] == slot


def test_a_set_board_wins_over_both_defaults(tmp_path):
    root = make(tmp_path, file=True, folder=True)
    (root / ".shiftlead.yml").write_text("board: notes/board.md\n", encoding="utf-8")
    assert workorders.board_path(root) == ("set", Path("notes/board.md"))
    assert repoconfig.layout(repoconfig.load(root))["{board}"] == "notes/board.md"


def test_section_5_names_both_defaults_and_which_wins():
    text = " ".join(DESIGN.read_text(encoding="utf-8").split())
    start = text.index("- **`board:`** —")
    key = text[start : text.index("- **The gate is no key**", start)]
    for words in (
        "the file `docs/user_attention.md`",
        "else the directory `docs/user_attention/`",
        "the file wins where both are",
        "`{board}` reads the other way: the directory wherever the checkout holds its `README.md`, even beside the "
        "stub, else the file",
    ):
        assert words in key, words
    assert "default `docs/user_attention.md`, agent-cadence's seed." not in text  # the old one-file default
