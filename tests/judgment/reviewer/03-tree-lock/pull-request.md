# TD-3194: each tree's writes take its own lock, not one lock for every repo

Builds TD-3194 (part of TD-3190; design §4.4 *A press is an operation*, *One lock a tree*).

- `board.py`: the module-wide `_EDIT` is gone; each of its eleven sites takes `tree_lock(root)`, a `threading.Lock` per tree keyed by the repo name `tree_dir` uses. The fetch lock still nests inside it, as before. Callers, bound and refusals unchanged.
- `homesweep.py`: the board-tree removal tries that tree's lock (`tree_lock_named`) without waiting, so only a tree whose own lock is held is kept *busy*.
- Design §4.6 (the sweep's text) now names the tree's lock; history in `docs/history/TD-3194.md`; the entry is archived.

**Tests** (`tests/test_board_tree_lock.py`, `tests/test_home_sweep.py`): a write held on one repo's tree while another repo's board write and rank flush land; two writes on one tree run one after the other; the sweep skips the tree whose lock is held and removes one while another repo's lock is held. Board, ledger, rank and sweep tests pass locally (470); the precheck runs the suite.

No page changed, so no UI check.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

