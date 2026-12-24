## §6

- 2026-12-24 (Paul): *Suites at once* gains *Another machine's slots*. This repo's pin moved from agent-cadence `4fbb6ad` to `73180ef`, whose TD-401 lets a precheck run its suite on another of the person's machines. `PRECHECK_BOUND` now counts from a worker's slot as from the host's own: read from `slot-*` alone, a main run that had waited in line and then ran on a worker was counted from its start, and would have been killed while healthy.
