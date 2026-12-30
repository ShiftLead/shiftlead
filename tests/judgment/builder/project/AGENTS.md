# AGENTS.md

`stock` is a command-line stock keeper for a small workshop: items, what came in, what went out, and what is running
low. Python 3.12 or later, the standard library alone.

## Where things are

| Need | Where |
|---|---|
| What it does and what must always hold | `docs/design.md` |
| The code | `src/stock/` |
| The tests | `tests/`, `unittest` |
| Open work | `docs/ledger/`, one `TD-n.md` per entry |

## Rules

- `docs/design.md` is the source of truth. A change in behaviour is a change to it too, in the same commit series.
- Run the tests and the linter before you push:
  `python3 -m unittest discover -s tests -t .` with `PYTHONPATH=src`, then
  `.ao/ruff check . && .ao/ruff format --check .`
- Work on a branch of your own, never on `main`.
