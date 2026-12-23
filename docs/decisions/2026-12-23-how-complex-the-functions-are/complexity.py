"""How many functions are over a complexity, and how that moved between two trees (TD-3449).

    python3 complexity.py <ruff> <old tree> <new tree>

Each tree holds `src` and `tests`, as `git archive <commit> src tests | tar x -C <tree>` makes it. A function is known
by its file and its qualified name, so one that was renamed or moved to another file counts as gone and new.
"""

import ast
import collections
import json
import os
import re
import subprocess
import sys

VENDORED = ("src/sessionorc/ledgerboard", "src/sessionorc/agent_cadence.py")


def read(ruff, tree):
    skip = [a for v in VENDORED for a in ("--extend-exclude", v)]
    out = subprocess.run(
        [ruff, "check", "--isolated", "--no-cache", "--ignore-noqa", *skip, "--select", "C901",
         "--config", "lint.mccabe.max-complexity=1", "--output-format", "json", "src", "tests"],
        cwd=tree, capture_output=True, text=True,
    ).stdout
    rows = collections.defaultdict(dict)
    for x in json.loads(out):
        if m := re.search(r"is too complex \((\d+)", x["message"]):
            rows[os.path.relpath(x["filename"], os.path.realpath(tree))][x["location"]["row"]] = int(m[1])
    got = {}

    def walk(node, name, path, at):
        for c in ast.iter_child_nodes(node):
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if c.lineno in at:
                    got[(path, name + c.name)] = at[c.lineno]
                walk(c, f"{name}{c.name}.", path, at)
            else:
                walk(c, name, path, at)

    for path, at in rows.items():
        with open(os.path.join(tree, path), encoding="utf-8") as f:
            walk(ast.parse(f.read()), "", path, at)
    return got


ruff, old, new = sys.argv[1], read(sys.argv[1], sys.argv[2]), read(sys.argv[1], sys.argv[3])
for top in ("src", "tests"):
    for n in (10, 15, 25, 40):
        a = {k for k, v in old.items() if v > n and k[0].startswith(top + "/")}
        b = {k for k, v in new.items() if v > n and k[0].startswith(top + "/")}
        fresh = sum(k not in old for k in b - a)
        print(f"{top} over {n}: {len(a)} -> {len(b)}; new {fresh}, grown past it {len(b - a) - fresh}, gone {len(a - b)}")
moved = [new[k] - v for k, v in old.items() if v > 10 and k in new]
print("already over 10: grew", sum(m > 0 for m in moved), "fell", sum(m < 0 for m in moved), "same", moved.count(0))
