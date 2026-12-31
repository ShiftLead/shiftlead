# TD-3600: a moved repo's sweep files build entries, and the home numbers entries filed without one

Builds design §4.4b *Giving the number* and *What the daily gate sweep does* (TD-3600).

**The sweep, in a moved repo**
- No question is filed and no notices pull request goes to another repo; the board only has its old notes archived.
- A check that is broken, can no longer pass or has waited 30 days, and a lift that could not be written, is one `Kind: build` entry each, in the day's `sweep/` pull request, ids from the home's counter.

**Numbers** (`sessionorc/numbering.py`, `agent_numbers.py`)
- The lock is the branch `cadence/numbers`, as the four steps say. The home's own pull request gets the written status and is merged at once.
- One found open is judged (subject and verdict), prechecked where the repo sets `precheck`, and merged by the merge gate, each head once, in the reading's `numbers`.

**Choices a reader should check**
- The entry's Fix says *whose lift was closed unmerged*. The design (§4.4b, and §4.4 *A closed one holds nothing*) says a closed lifts pull request holds nothing and builds an entry only where a lift *could not be written*. I followed the design.
- A numbering pull request holds as many files as its title holds in 256 characters (the title is the commit's subject and names each). Added to §4.4b.
- In an unserved repo the home opens the numbering pull request and leaves it open.
- `gate_sweep.py --apply` against the home is tested by another giver holding or pushing the branch; the script itself is agent-cadence's and is not run here.

**Tests**: `tests/test_numbers.py` (new), and moved-repo cases in `tests/test_gate_sweep.py`. Full suite: 16988 passed, 5 failed under load in files this does not touch (`test_rows_work`, two browser tests, `test_unanswered`); all 5 pass when run alone.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
