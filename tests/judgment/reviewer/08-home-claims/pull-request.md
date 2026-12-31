# TD-3959: a home tells the others what its live sessions hold and no record says

TD-3959 (design §4.4c *A claim no team made*): a home now tells the other homes what its live sessions hold and no record says, and the others act on it.

**What changes**
- The homes' step writes `claims` and `branches` in the home's file, on a repo with no team too (`homes.live_holds`), leaving out what an open record of this home says.
- Offers, the *Ways in* match, the seats' jobs, the red-PR orders and rule 13 read the other homes' claims for 12 hours from each `at`, and their branches as long from `seen` (`statebranch.elsewhere`).
- Where another home is listed, a new `ao progress claim` is refused where another home holds the reference, and otherwise granted by its push (`homes.claim`, six pushes at most). `--force` passes a claim, never a record. A claim that could not be pushed stands, the reply saying so; the step that next writes it ends it with one note if the other home holds it by then.
- A home file with no team now reads as absent past 12 hours whatever it claims, as §4.4c *The homes' files* already said.

**Design** (changed in this pull request): the file's shapes, the words of a refusal by a claim, that a `--force` claim is not ended by the step, that a renewal waits for no push, and that a listed branch stays while origin cannot be asked for its branches.

**Not a press:** `ao progress claim` is an agent's command, no page button, so it has no `PRESS_RPCS` case. It waits for its push only where another home is listed, as the design asks.

**Main taken in (#7218, TD-3958), at e6bfa7781**
- One `unheld` mark, not two: a line another home's claim holds and one this home would not begin both mean a session here that holds it comes first. A claim is read before the shared-work home's turn, for a job that names no team too (§4.4c says so).
- A Start keeps the home's `claims` and `branches`, and the step writes the file for claims, teams or the shared work.

**Also fixed here, found by the precheck:** a record with no repo asked who does the shared work of `""`, which read whatever repo the process stood in. Once origin's `shared.json` named a home (2026-12-28), `test_seat_policy.py`'s sweeper fill failed on plain main too. `_does_shared_work("")` now answers yes and reads nothing. #7237 works around the same failure in the test; the two do not conflict.

**Tests:** `tests/test_claims_across_homes.py` covers the entry's *Done when* with two scratch checkouts on one bare origin, at the level of the homes' calls, the pure readings, rule 13's pass, the homes' step and the `progress` RPC. It does not run a full stage pass of two homes end to end. The full suite had one failure, `test_held_answers_browser.py::test_a_failed_answer_has_a_way_out_and_a_held_one_holds_its_card`, a known busy-machine flake (TD-3882, TD-3890, TD-3910); its file passed run alone.

No page under `src/shiftlead/ui/` changes.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
