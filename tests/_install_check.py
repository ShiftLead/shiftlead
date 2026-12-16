"""Whether the installed `shiftlead` declares the entry points this checkout's `pyproject.toml` does (TD-3206).

A virtualenv installed before a group gained an entry point fails tests with words that read as a product fault
(*this install has no shiftlead.home_calls entry point team*), since the host agent finds its calls through the
installed metadata, never through `pyproject.toml`. `conftest.py` asks `drift` once at the start of a run and stops
it before any test with the line it returns.
"""

from __future__ import annotations

import importlib.metadata
import tomllib
from pathlib import Path

CURE = "pdm sync -G ui -G dev --reinstall"


def declared(pyproject: Path) -> set[tuple[str, str]]:
    """Each `(group, name)` the file declares: `[project.scripts]` as `console_scripts`, `[project.gui-scripts]` as
    `gui_scripts`, and every group of `[project.entry-points]`."""
    project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
    groups = {"console_scripts": project.get("scripts", {}), "gui_scripts": project.get("gui-scripts", {})}
    groups.update(project.get("entry-points", {}))
    return {(group, name) for group, names in groups.items() for name in names}


def installed(dist: importlib.metadata.Distribution) -> set[tuple[str, str]]:
    return {(ep.group, ep.name) for ep in dist.entry_points}


def _names(pairs: set[tuple[str, str]]) -> str:
    groups: dict[str, list[str]] = {}
    for group, name in sorted(pairs):
        groups.setdefault(group, []).append(name)
    return "; ".join(f"{group}: {', '.join(names)}" for group, names in groups.items())


def drift(pyproject: Path, dist: importlib.metadata.Distribution | None, venv: str) -> str | None:
    """One line naming what the install lacks (and holds that the file no longer declares), by group, and the cure;
    None when they agree or no `shiftlead` is installed (a run off `PYTHONPATH` alone has nothing to compare)."""
    if dist is None:
        return None
    want, have = declared(pyproject), installed(dist)
    missing, extra = want - have, have - want
    if not missing and not extra:
        return None
    parts = []
    if missing:
        parts.append(f"lacks {_names(missing)}")
    if extra:
        parts.append(f"still declares {_names(extra)}, which pyproject.toml no longer does")
    return (
        f"the installed shiftlead does not match pyproject.toml: it {' and '.join(parts)}. "
        f"Run `{CURE}` in the checkout whose virtualenv this is ({venv}), then run the tests again"
    )


def installed_shiftlead() -> importlib.metadata.Distribution | None:
    try:
        return importlib.metadata.distribution("shiftlead")
    except importlib.metadata.PackageNotFoundError:
        return None
