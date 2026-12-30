# TD-3255: an operation's end names the counts its write moved, and the re-read after it waits on them

TD-3255 (part of TD-3190): when an operation ends, it now carries the counts its write moved. So the page that pressed re-reads only once its rows reach those counts. No other page's read waits on it.

**Design first.** §4.4 *It is never behind a press*: its **Not yet** (TD-3255) line is gone. In its place the section says what an operation's end carries (`counts`), when it is taken, and how the page hands it to its re-read. The cookie is no longer `HttpOnly`. *A press is an operation*'s *How it ends* and *What is built* say the same. The dated history line is in `docs/history/TD-3255.md`.

**What changed**
- `sessionorc.agent_ops`: an operation records the readings' counts when it opens (`_c0`, kept and never sent). At its end it carries `counts` `{n, rev, rank}`:
  - `n` for each repo reading that moved between opening and end;
  - the inbox `rev` and the rank's serial, only where they moved.
- A page's press runs `_op_settle` before it ends. If its write moved the person inbox and the Queue was derived from an older `rev`, it runs one Queue pass, as `_counts_answer` does for a quick answer. `_counts_answer` now skips that pass when the Queue already holds the new `rev`.
- The `op` event and the `ops` RPC carry `counts`, because both serve the public op.
- `app.js`: `AO.opEnded` writes the end's counts with `AO.rowsAt`. They go into the `rows_at` cookie, packed as the UI's `_pack` packs them, for ten seconds. The re-read on *done*, and any load after it, name them.
- `app.py`: the `rows_at` cookie is no longer `HttpOnly`, because the page writes it now.
- `shiftlead.ui.rows`: `RowsKeeper.pressed` and its op counters are gone. An `op` end is now only an input that moved, and it asks for one build.

**Tests**
- `tests/test_op_counts.py` (new):
  - The Done-when test, on a real home: a press's write is held at a gate and the keeper follows its builds. The re-read that names the end's counts is held until a build reaches them, then draws the row decided. Another page's read is answered at once, and the keeper has no `pressed`.
  - A page's orphaned answer ends only once the Queue holds the `rev` it moved. This test fails with `_op_settle` taken out.
- `tests/test_press_ops.py`: the end's `counts` name the repo's count, past the running answer's, and nothing else.
- `tests/test_press_ops_js.py`: under node, a done end's counts become a `rows_at` cookie that the server's `_unpack` and `rows.said` read back. The test path is non-ASCII.
- `tests/test_ui_rows.py`: the keeper's tests no longer use `pressed`.

## UI check
- Scratch home (`scripts/look_home.py`), headless Chromium on `/queue`. A `part=1` read with no counts took 31 ms. After `AO.opEnded` with counts that no rows reach (a far `rev`), `document.cookie` held `rows_at=…` and the next re-read waited its bound: 2062 ms. After `AO.opEnded` with counts already reached, it took 50 ms. So the server reads the cookie the page wrote.
- `scripts/page_widths.py --page /queue --page /inbox` at 360, 721 and 1101 px, both themes: nothing found.
- Nothing drawn changes (a cookie and a wait), so no screenshot is committed.

**Filed here.** These flakes were met in this PR's prechecks. Each passed when run alone and is not touched by this change:
- TD-3350: the Put on the board test reads its repo's count before the home has read the repo.
- TD-3352: a rows test has a time ceiling that a loaded machine passes.
- The Queue browser tests' race was already filed as TD-3342.

The fourth precheck passed.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
