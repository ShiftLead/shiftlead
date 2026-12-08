"""One reader of a repo's own YAML text for sessionorc (TD-2150), and of the home's own files (TD-2154):
`yaml.safe_load`, with a text nested past the parser's depth raised as `yaml.YAMLError` like any other bad file, as
`shiftlead.repoconfig.parse_yaml` does (TD-2135), which sessionorc cannot import. Every reader of `.shiftlead.yml`, a
flow's `flow.yml`, or the home's settings.yml, hosts.yml, logins.yml, profiles.yml and org.yml that reads a bad file as
a problem then reads that one too, never crashing on a RecursionError."""

from __future__ import annotations

import contextlib
import copy
import os
import time
from pathlib import Path
from typing import Any

import yaml

# A parsed file is kept once it has stood unwritten this long, so a second write inside one tick of the file system's
# clock, of the same size, is never read as the first (the reason git re-reads a file as young as its index).
PARSED_AGE = 2.0
_parsed: dict[str, tuple[tuple[int, ...], Any]] = {}


class _KeysAsWritten(yaml.SafeLoader):
    """`yaml.SafeLoader`, but a mapping key YAML 1.1 would read as a boolean (`on`, `off`, `yes`, `no`, `true`, …) is
    the string as written: a hand-typed `on:` is the key `on` (TD-2739). Values are read as before."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        for key_node, _ in node.value:
            if isinstance(key_node, yaml.ScalarNode) and key_node.tag == "tag:yaml.org,2002:bool":
                key_node.tag = "tag:yaml.org,2002:str"
        return super().construct_mapping(node, deep)


def load(text: str, keys_as_written: bool = False) -> Any:
    """`yaml.safe_load(text)`; a RecursionError is a `yaml.YAMLError`. With `keys_as_written`, a key that would read as
    a boolean is its text (`_KeysAsWritten`)."""
    try:
        return yaml.load(text, Loader=_KeysAsWritten) if keys_as_written else yaml.safe_load(text)  # noqa: S506
    except RecursionError:
        raise yaml.YAMLError("nested too deeply to read") from None


def load_file(path: Path, keys_as_written: bool = False) -> Any:
    """The file's YAML, parsed again only once the file has changed: a copy of its own for each caller, since callers
    write into what they are given. The home's own files are read for every account of every built-in seat on every
    tick, and one parse takes milliseconds (TD-2507). The key is taken from the open file, so it is the key of the
    bytes read. A file that cannot be read or parsed raises as reading and `load` do, and nothing is kept of it."""
    name = f"{path}\0keys" if keys_as_written else str(path)
    with path.open(encoding="utf-8") as f:
        st = os.fstat(f.fileno())
        key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        held = _parsed.get(name)
        if held is not None and held[0] == key:
            return copy.deepcopy(held[1])
        doc = load(f.read(), keys_as_written)
    if time.time_ns() - max(st.st_mtime_ns, st.st_ctime_ns) > PARSED_AGE * 1e9:
        with contextlib.suppress(RecursionError):  # nested too deeply to copy: parsed each time, as before
            _parsed[name] = (key, copy.deepcopy(doc))
    return doc
