# TD-4619: Start session on a Queue card answers within a second

TD-4619: a **Start session** press on a Queue card answers within a second.

**Cause.** The press read `queue`, `list` and the card mail, then read all of them again through `Readings.card` to put the card in the first prompt, and `card_view` shaped every card of the Queue to keep one.

**Change.**
- The card block is cut from the readings the press already made (`card_view` over them); `list` is read once on the card road.
- `card_view` shapes only its own card (`queue_view(only=)`), which also speeds `ao card`.
- A failed mail read leaves the block out, as a failed card read did.
- Design §4.5 screen 12 says so; `docs/history/TD-4619.md`.

**Figures.** A seeded home at the live Queue's counts (`test_ui_queue_live_bytes`'s, rows kept), load average 33, median of 11 presses: **3,784 ms before, 178 ms after** (worst 5,370 → 1,293 ms, the first press of a run). The host agent is a fake there, so its RPC time is not in them: on the live copy at that load a `queue` read took 1.1–1.3 s and `list` 1.1 s, so a press under it can still take over a second. The live check reads that.

Nothing was moved behind the answer; the tests hold what the press reads before it.

## UI check

No page's markup, style or script changes, so no screenshot and no three-width read.

- Scratch home (`look_home.py`), `/queue`: draws 10 **Start session** buttons; no page error.
- `card_view` through `/api/queue/card` for the first of them: 200, the card asked for.
- **Start session** pressed there (the fixture has no team): 200, *no team services repo: pick one, or start the session with no team*, and the page goes to New session. The road that creates a session is covered by the tests alone.

Tests: the 1018 in the files that touch the press, `card_view` or `queue_view` pass.

Ledger: TD-4619 archived; TD-4638 filed (live check, TD-3524 now waits on it); TD-4639 filed (the view builds session paths once per card).

🤖 Generated with [Claude Code](https://claude.com/claude-code)


