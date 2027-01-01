"""A home's first start (design §4.9e *A new home, and one of the old shape*, TD-4748).

A new home writes what a switched home holds: an empty `logins.yml`, the built-in set with the package's models and
no login, and the marker `cut_over`. A home that holds the first shape and no marker is told what to do, and nothing
of it is changed: the move that would carry it went with `ao switch-over`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from sessionorc import builtinstore, containers, hosts, logins, paths, teamstore, yamltext
from sessionorc import settings as settings_mod
from sessionorc.store import HostStore, _atomic_write

# what `shiftlead-agent serve` exits with on an old home (`EX_CONFIG`): its unit starts it again after any failure but
# this one, which a start cannot cure (§4.9e, `service.unit_text`)
REFUSED_EXIT = 78
MARKER = re.compile(r"^cut_over\s*:")
OLD = (
    "{home} holds the shape from before logins and flows ({found}) and no cut-over marker. Nothing of it has been "
    "changed, and this ShiftLead cannot move it: install a ShiftLead from before TD-4748 removed `ao switch-over`, "
    "run `ao switch-over check --answers{flag}` and then `ao switch-over move{flag}` there, and install this one again "
    "(design §4.9e)"
)


def _is_node() -> bool:
    return hosts.home_name() != hosts.local_host().name


def _found(home: Path, node: bool) -> list[str]:
    """What of the first shape `home` holds. A node's is its `profiles.yml` alone; the home's is what its move would
    have had to carry."""
    found = ["profiles.yml"] if (home / "profiles.yml").exists() else []
    if node:
        return found
    for name in ("switch-over/answers.yml", "switch-over/journal.json"):
        if (home / name).exists():
            found.append(name)
    try:
        org: Any = yamltext.load_file(home / "org.yml") or {}
    except FileNotFoundError:
        org = {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        org = None
    if not isinstance(org, dict):
        found.append("an org.yml that does not read")
    else:
        found += [f"`{key}:` in org.yml" for key in ("teams", "director") if org.get(key)]
    for name, held in sorted(containers.container_nodes().items()):
        if (Path(held.node_dir) / "home" / "profiles.yml").exists():
            found.append(f"profiles.yml of the container node {name}")
    return found


def _switched(node: bool) -> bool:
    if node:
        return logins.switched()
    doc = settings_mod.read()
    if doc is not None and teamstore.cut_over(doc):
        return True
    return HostStore().load().get("first_shape_off") is True  # a marker read before, in a file broken since


def _marked(text: str, today: str) -> str:
    """`text` with the marker's line: at the top, or under the `---` that opens the document. Every other line is kept,
    a marker that said nothing aside."""
    lines = [line for line in text.splitlines(keepends=True) if not MARKER.match(line)]
    opens = next((i for i, line in enumerate(lines) if line.strip() and not line.startswith(("#", "%"))), None)
    at = opens + 1 if opens is not None and lines[opens].rstrip() == "---" else 0
    if at and not lines[at - 1].endswith("\n"):
        lines[at - 1] += "\n"
    return "".join([*lines[:at], f"cut_over: '{today}'\n", *lines[at:]])


def _reads_as(text: str, doc: dict[str, Any]) -> bool:
    try:
        return yamltext.load(text, keys_as_written=True) == doc
    except yaml.YAMLError:
        return False


def _mark(path: Path, doc: dict[str, Any], today: str) -> None:
    """The marker into a `settings.yml` that reads as `doc`. A line is added where the file then reads as `doc` and the
    marker; a file that takes no line (a flow mapping, an indented one) is written whole, its comments dropped, as
    every settings write writes it (§5)."""
    want = {**doc, "cut_over": today}
    text = _marked(path.read_text(encoding="utf-8"), today)
    if _reads_as(text, want):
        _atomic_write(path, text)
    else:
        settings_mod.save(want, path)


def refusal() -> str | None:
    """Why this host cannot start: it is of the first shape. None where it is switched or new. Writes nothing."""
    home, node = paths.home(), _is_node()
    if _switched(node) or not (found := _found(home, node)):
        return None
    return OLD.format(home=home, found=", ".join(found), flag=" --host" if node else "")


def prepare() -> str | None:
    """`shiftlead-agent serve`'s first step: the refusal, with nothing written, else a new host's files. The marker is
    written last, so a start cut off part-way is finished by the next one. A `settings.yml` that does not read is
    left as it is."""
    if why := refusal():
        return why
    node = _is_node()
    if _switched(node):
        return None
    path = settings_mod.settings_file()
    doc = None if node else settings_mod.read(path)
    if not node and doc is None and path.exists():
        return None
    if not logins.switched():
        logins.save(logins.empty(), "a new host")
    if node:
        return None
    today = datetime.now(UTC).date().isoformat()
    if doc is not None and path.exists():  # the person's file: no `builtins` in it reads as the default (§4.9d)
        _mark(path, doc, today)
    else:
        default = {"models": dict(builtinstore.PACKAGE_MODELS), "logins": []}
        settings_mod.save({"cut_over": today, "builtins": {"default": default}}, path)
    return None
