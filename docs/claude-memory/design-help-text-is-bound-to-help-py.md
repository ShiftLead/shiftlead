---
name: design-help-text-is-bound-to-help-py
description: A docs-only design PR must not reword §4.5a's help list — tests/test_help.py holds it word for word against help.py; run `pdm run test-docs` before pushing
metadata:
  type: feedback
---

The help texts listed in design §4.5a (`docs/design/4.5a-controls.md`) (the *i* marks' list: Start, Wind down, the fold, Forget, …) are compared word for word with `src/shiftlead/ui/help.py` by `tests/test_help.py`. A design PR that rewords one fails CI (PR #621, 2026-09-26).

**Why:** the list in the design is the source the code copies, and the test keeps them from drifting — so the wording can only change in the PR that changes `help.py`.

**How to apply:** in a design round leave the help list alone and write the new wording into the build entry's *Fix* as a step. Before pushing any docs PR run the tests that read the docs, not only `test_primer.py`: `pdm run test-docs`, whose list in `pyproject.toml` holds `tests/test_help.py` and every other doc-reading test (TD-1483, completed by TD-2667; `tests/test_docs_list.py` keeps it whole). A grep of `tests/*.py` for doc paths misses `test_help.py`, which reads the design through `design_doc.section` (TD-2762). Where the venv has no `pytest-xdist` (`-n` is refused), run that list's files with plain pytest and `PYTHONPATH=$PWD/src` (see [[scratch-worktree-tests-import-main-checkout]]).
