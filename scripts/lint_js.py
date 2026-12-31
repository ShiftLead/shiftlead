#!/usr/bin/env python3
"""Lint the pages' JavaScript with the pinned oxlint (design §6 *The pages' JavaScript is linted for errors*, TD-3448).

`pdm run lint` runs this. The binary is the one `pdm sync -G dev` put beside this interpreter, never one found on
PATH, whose version nothing pins; where there is none it fails and names that command. It reads every `.js` file of
`ui/static` but the vendored ones, and `helps.js`, which `ui/help.py` writes, from a temporary copy. The scripts
written inside `ui/templates/*.html` are not read: oxlint reads no HTML, and they hold Jinja.

    python scripts/lint_js.py [--root <checkout>]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

CURE = "pdm sync -G ui -G dev"


def lint(root: Path, oxlint: str) -> int:
    from shiftlead.ui import help as helpmod

    static = root / "src" / "shiftlead" / "ui" / "static"
    pages = sorted(p for p in static.rglob("*.js") if "vendor" not in p.relative_to(static).parts)
    if not pages:
        print(f"lint_js: no JavaScript under {static}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        served = Path(tmp) / helpmod.HELPS_JS
        served.write_bytes(helpmod.helps_js())
        done = subprocess.run(
            [
                oxlint,
                "--config",
                str(root / ".oxlintrc.json"),
                "--no-ignore",
                "--deny-warnings",
                # an excuse that excuses nothing fails
                "--report-unused-disable-directives",
                *map(str, pages),
                str(served),
            ],
            cwd=root,
        )
    return done.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    root = ap.parse_args(argv).root.resolve()
    oxlint = shutil.which("oxlint", path=sysconfig.get_path("scripts"))
    if oxlint is None:
        print(f"lint_js: oxlint is not in this virtualenv; install it with: {CURE}", file=sys.stderr)
        return 1
    return lint(root, oxlint)


if __name__ == "__main__":
    sys.exit(main())
