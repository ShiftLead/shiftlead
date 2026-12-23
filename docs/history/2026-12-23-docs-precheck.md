## §4.9b

- 2026-12-23 (Paul): the director's default merge paths, the repo's docs globs, leave out `AGENTS.md`, `CLAUDE.md` and `GEMINI.md`, in any directory, beside the design, the briefs and the decisions: this repo's docs globs now name `AGENTS.md`, which every session reads as its instructions. `README.md` and `docs/software-factory.md`, new in those globs too, are inside the default.

## §5

- 2026-12-23 (Paul): `merge_paths: docs` leaves out the same three files.

## §6

- 2026-12-23 (Paul): `README.md`, `AGENTS.md` and `docs/software-factory.md` join the docs-only precheck's globs, and the tests that read the first two join `test-docs` (an audit hook over the whole suite found five, three of them listed already). `tests/test_docs_list.py` flags a test that joins either to the checkout's path.

## §4.5a

- 2026-12-23 (Paul): the Director card's merge-paths note names the instructions files among what *docs* leaves out.
