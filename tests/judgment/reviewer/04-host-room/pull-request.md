# TD-2886: the home's own starts wait for room on their host

Builds TD-2886 (part of TD-2512): design §4.9 *Room on a host*.

**The host agent (`sessionorc`)**
- `create(wait_for_room=True)` makes the room test first: after the argument checks and `_server_refusal`, before `ensure_worktree` and the locks. The test runs under `_evict_lock`. The live count must stay under `scale.live`; at the cap an evictable extra seat makes room for one start, and above the cap nothing does. The `ram` half's available bytes, less `SESSION_MEMORY` for each held slot, each record created within `SESSION_WARM`, and the one to start, must stay at or above `MEMORY_CLEAR`.
- A refused create raises `no-room` with `room` = `{host, why, live, cap, share_free}` in its data. It leaves no record, worktree, branch, slot or closed seat.
- A create let through at the cap promises its seat (`_room_promised`). The seat is closed just before the launch (`_close_promised`): the promised seat if it is still evictable, otherwise another unpromised one, otherwise none.
- A create that doesn't wait behaves as before, and its reply carries `room` when the host had none.
- `LinkError.data` crosses the link as `error_data`. The node's `_act` passes `room` alone (never `holder` or `hint`), and the home's `_route_act` raises it in the `RpcError`'s data.
- `host_room`: the same test without taking a slot, routed to a node's `room` link method. It is in `HOME_ONLY`.
- `memory.read_bytes` sits beside `read_halves` and follows the same cgroup rule.

**The passes (`shiftlead`)**
- `stage_start.start` asks to wait and raises `NoRoom` when the refusal's data carries a room. Within one repo pass, a later start on a host that refused (`room_out`) is held just before its create. The exception is a start that follows an end which freed a live holder (`freed`, from `stage_start.end(..., ask=True)`).
- The stage, job and audit offers return `Made(..., room=…)`. A held stage offer takes `take_stage`, and a held audit start takes `take_audit`. A held audit offer-again takes nothing. A held job counts as the seat's one job session (`_started_one`). None of these counts as a refusal (`note_refusals`).
- A repo's pass is four sweeps: open records (`repo_pass(which="open")`), the seats' records and jobs, new entries (`which="new"`), then the audits. Each team's one `Room` is carried in `stage_pass.Carry`, and `audit_pass` takes it. The new sweep skips the entries the open sweep turned to and the ones a stranded session names. Refusals are noted once per team, over both sweeps.
- `RepoPass` gains `held`, `unread_refs` and `settled`, built by `stage_tick.accounts`. `unread` stays as it was: the teams that had no reading. `_stage_repo` keeps the three per repo root and logs each host the pass held a start on; TD-2887 keeps and draws them.

**Tests:** `tests/test_room_on_a_host.py` (create, memory, worktree, promise), `tests/test_room_passes.py` (start/`room_out`/`freed`, held steps, sweep order, the one `Room`, accounts, the link frame and the node's `_act`), and `test_link.py` (a node's `no-room` reaching the home, `host_room`). The existing fakes are updated for the new signatures.

Design: field names added to §4.9 *What waits is said*; history in `docs/history/TD-2886.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
