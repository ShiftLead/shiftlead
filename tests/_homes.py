"""A test's home is switched over unless the test is marked `first_shape` (design §4.9e, TD-4747)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from sessionorc import teamstore
from sessionorc.agent import HostAgent
from sessionorc.agent_sorter import SorterMixin

SWITCHED_ON = "2026-11-29"
SORTER_WRITE = SorterMixin._sorter_write

SEEDED = ("settings.yml", "logins.yml", "last_login")
TOOLS = ("claude-code", "hookstub", "agentshell")  # each has a sign-in on a seeded home, `<tool>:test`
_cut_over = teamstore.cut_over


def seed_switched(home: Path) -> None:
    """The files that make `home` a switched one, each tool signed in once and that sign-in the last used, so an
    `ao new` that names none has one (design §4.9e *The launch on a login*). What is there already stays."""
    home.mkdir(parents=True, exist_ok=True)
    rows = "".join(f"  {t}:test:\n    folder: {home / 'login-folders' / t}\n" for t in TOOLS)
    for t in TOOLS:
        (home / "login-folders" / t).mkdir(parents=True, exist_ok=True)
    for name, text in (
        ("settings.yml", f"cut_over: '{SWITCHED_ON}'\n"),
        ("logins.yml", f"logins:\n{rows}accounts: {{}}\nforgotten: {{}}\n"),
        ("last_login", "".join(f"{t} {t}:test\n" for t in TOOLS)),
    ):
        if not (home / name).exists():
            (home / name).write_text(text)


def switched_reading(setattr_: Callable[..., None]) -> None:
    """A home with no marker reads as switched too: a test that writes its own `settings.yml`, or makes its own home,
    says nothing about the shape, so it gets the default."""
    setattr_(teamstore, "cut_over", lambda doc: _cut_over(doc) or SWITCHED_ON)
    setattr_(teamstore, "_first_shape_off", lambda: True)
    setattr_(HostAgent, "_first_shape_off", True)
    setattr_(HostAgent, "_first_shape_cut", SWITCHED_ON)


async def _no_sorter(self, records) -> None:
    return None


def no_sorter_record(setattr_: Callable[..., None]) -> None:
    """A switched home writes the sorter's record at its first tick (design §4.9f): a session beside the ones a test
    counts. A test of the sorter puts `SORTER_WRITE` back."""
    setattr_(SorterMixin, "_sorter_write", _no_sorter)
