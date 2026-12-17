"""Whether a test run tests this checkout: its packages are the ones under `src` (TD-3377), and the installed
`shiftlead` declares the entry points `pyproject.toml` does (TD-3206).

A worktree with no virtualenv of its own runs the first `pytest` on `PATH`, in a session's shell the live install's,
which imports the live packages: the branch's tests then pass or fail on code that is not the branch's. `conftest.py`
asks `foreign` before it imports either package and stops the run there with the line it returns.

A virtualenv installed before a group gained an entry point fails tests with words that read as a product fault
(*this install has no shiftlead.home_calls entry point team*), since the host agent finds its calls through the
installed metadata, never through `pyproject.toml`. `conftest.py` asks `drift` once at the start of a run and stops
it before any test with the line it returns.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import tomllib
from pathlib import Path

CURE = "pdm sync -G ui -G dev --reinstall"
SYNC = "pdm sync -G ui -G dev"
PACKAGES = ("sessionorc", "shiftlead")


def foreign(root: Path, venv: str) -> str | None:
    """One line naming each package this run would import from outside `root`'s `src`, and the cure; None when both
    are the checkout's own. It finds them and imports neither."""
    found = {}
    for name in PACKAGES:
        spec = importlib.util.find_spec(name)
        at = Path(spec.origin).resolve().parent if spec and spec.origin else None
        if at != (root / "src" / name).resolve():
            found[name] = at
    if not found:
        return None
    where = " and ".join(f"{name} from {at or 'nowhere'}" for name, at in found.items())
    return (
        f"this run would not test this checkout: {venv} imports {where}, not from {root / 'src'}. "
        f"Run `{SYNC}` in {root}, which gives it a virtualenv of its own, then run the tests again with `pdm run`"
    )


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
