"""TD-3426: a timestamp is read in one place, `sessionorc.instants` (design §4.4 *One reader of a stamp*). The table
holds what it answers for the inputs the private parsers it replaced disagreed on, and the guard refuses a new parser
anywhere else in `src`."""

from __future__ import annotations

import ast
import time
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from sessionorc.instants import instant, must

ROOT = Path(__file__).resolve().parents[1]
HOME = "src/sessionorc/instants.py"
AT = datetime(2026, 12, 17, 13, 5, 9, tzinfo=UTC)
# the files that read a day alone, a civil date and no instant: `date.fromisoformat` there, and nowhere else
DAYS = {
    "src/sessionorc/board.py",
    "src/sessionorc/gatesweep.py",
    "src/sessionorc/ledger.py",
    "src/sessionorc/ledgerboard/__init__.py",
    "src/sessionorc/ledgerboard/board.py",
    "src/sessionorc/ledgerboard/ledger.py",
    "src/sessionorc/queue.py",
    "src/sessionorc/reports.py",
    "src/sessionorc/seats.py",
    "src/sessionorc/workorders.py",
    "src/shiftlead/homes.py",
    "src/shiftlead/unattended.py",
    "src/shiftlead/cli.py",
    "src/shiftlead/ui/cards.py",
    "src/shiftlead/ui/common.py",
    "src/shiftlead/ui/inbox.py",
    "src/shiftlead/ui/spend.py",
}
# `strptime` reads a day, or the stamp in a run log's or a commit line's own name: never an ISO instant
SHAPES = {"%Y-%m-%d", "%Y%m%d%H%M%S", "%Y%m%dT%H%M%SZ"}


@pytest.fixture
def denver(monkeypatch):
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("value", "want"),
    [
        ("2026-12-17T13:05:09Z", AT),
        ("2026-12-17T13:05:09+00:00", AT),
        ("2026-12-17T06:05:09-07:00", AT),
        ("2026-12-17 13:05:09Z", AT),
        ("2026-12-17T13:05:09.250Z", AT.replace(microsecond=250000)),
        ("2026-12-17T13:05:09", AT),  # no offset: UTC
        ("2026-12-17", datetime(2026, 12, 17, tzinfo=UTC)),  # a day alone: its midnight
        (AT, AT),
        (AT.replace(tzinfo=None), AT),
        (AT.astimezone(timezone(timedelta(hours=5))), AT),
        (date(2026, 12, 17), datetime(2026, 12, 17, tzinfo=UTC)),
        ("", None),
        (None, None),
        ("None", None),
        ("soon", None),
        ("2026-13-40T00:00:00Z", None),
        (0, None),
        (20261217, None),
        (1.5, None),
        (True, None),
        ({}, None),
        ("0001-01-01T00:00:00+05:00", None),  # before the first year, in UTC
    ],
)
def test_what_an_instant_reads_as(value, want):
    got = instant(value)
    assert got == want
    assert got is None or got.utcoffset() == timedelta(0), "always in UTC, so two answers always compare"
    if want is None:
        with pytest.raises(ValueError, match="not an instant"):
            must(value)
    else:
        assert must(value) == want


def test_a_caller_says_what_a_missing_offset_means(denver):
    bare = "2026-12-17T06:05:09"
    assert instant(bare, no_offset="local") == AT
    assert instant("2026-12-17", no_offset="local") == datetime(2026, 12, 17, 7, tzinfo=UTC)
    assert instant(bare, no_offset="unreadable") is None
    assert instant("2026-12-17", no_offset="unreadable") is None
    for how in ("utc", "local", "unreadable"):
        assert instant("2026-12-17T13:05:09Z", no_offset=how) == AT, "a stamp that names its offset reads one way"
        assert instant("soon", no_offset=how) is None


def _parsers(source: str) -> tuple[list[int], list[int]]:
    """The lines of `source` that parse an instant by themselves, and those that read a day alone."""
    instants, days = [], []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Attribute) and n.attr == "fromisoformat":
            plain = isinstance(n.value, ast.Name) and n.value.id in ("date", "date_cls")
            (days if plain else instants).append(n.lineno)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "strptime":
            shape = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else None
            if shape not in SHAPES:
                instants.append(n.lineno)
    return instants, days


def test_no_other_module_parses_an_instant():
    found, days = {}, set()
    for p in sorted((ROOT / "src").rglob("*.py")):
        name = str(p.relative_to(ROOT))
        own, plain = _parsers(p.read_text(encoding="utf-8"))
        if own:
            found[name] = own
        if plain:
            days.add(name)
    assert len(found.pop(HOME, [])) == 1, f"{HOME} parses it, once"
    assert not found, f"ask sessionorc.instants.instant (or must) instead of parsing a timestamp at {found}"
    assert days == DAYS, "a file that reads a day alone is listed in DAYS, and one that no longer does leaves it"


def test_the_one_reader_imports_nothing_of_ours():
    tree = ast.parse((ROOT / HOME).read_text(encoding="utf-8"))
    froms = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert froms == {"__future__", "datetime", "typing"}
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Import)]


@pytest.mark.parametrize(
    ("source", "own", "plain"),
    [
        ("datetime.fromisoformat(x)", 1, 0),
        ("dt.datetime.fromisoformat(x)", 1, 0),
        ("sorted(xs, key=datetime.fromisoformat)", 1, 0),
        ("date.fromisoformat(x)", 0, 1),
        ("datetime.strptime(x, '%Y-%m-%dT%H:%M:%SZ')", 1, 0),
        ("datetime.strptime(x, _STAMP)", 1, 0),
        ("datetime.strptime(x, '%Y-%m-%d')", 0, 0),
        ("instant(x)", 0, 0),
    ],
)
def test_what_the_guard_counts(source, own, plain):
    got = _parsers(source)
    assert (len(got[0]), len(got[1])) == (own, plain)
