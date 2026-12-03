"""TD-2464, design §4.7 *Every subcommand*: every `ao` subcommand takes `--json` after it, as `ao --json` before it.
What the `switch-over` verbs print under it is held in `test_switchover_commands.py`."""

from __future__ import annotations

import argparse

from shiftlead import cli


def _leaves(parser: argparse.ArgumentParser, path: list[str]):
    subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not subs:
        yield path, parser
        return
    for action in subs:
        seen: set[int] = set()
        for name, sp in action.choices.items():
            if id(sp) not in seen:  # an alias is the same parser
                seen.add(id(sp))
                yield from _leaves(sp, [*path, name])


def test_every_leaf_subcommand_takes_json_after_it():
    leaves = list(_leaves(cli.build_parser(), []))
    assert len(leaves) > 50, "the walk reaches the leaves"
    lacking = [" ".join(path) for path, p in leaves if not any("--json" in a.option_strings for a in p._actions)]
    assert lacking == [], f"no --json after: {lacking}"


def test_the_named_ones_parse_with_json_after_them():
    ap = cli.build_parser()
    for argv in (["builtins", "show"], ["switch-over", "check"], ["switch-over", "move"], ["switch-over", "undo"]):
        assert ap.parse_args([*argv, "--json"]).json is True
        assert ap.parse_args(["--json", *argv]).json is True
        assert ap.parse_args(argv).json is False
