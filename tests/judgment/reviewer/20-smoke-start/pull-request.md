# TD-4315: the smoke gives a home that has just started three minutes to settle

The smoke that runs after a promote compared a home that had only just started with one that had run for hours. Now, for three minutes after the UI's port answers, a load or `ao` read that got no answer is tried again and spends no retry (design §6 *This repo's smoke*, TD-4304).

- Both halves and the `ao` reads. *No answer* is a load or read past its bound, a `load` that never fires, an `ao` read's exit 3, and the running build's read with a null `build`.
- What fails at once still does. `DEADLINE` and `SMOKE_BOUND` are unchanged; the browser half's uncut timeout grows by what is left of the three minutes.
- One that answers late passes and is told: *Queue /queue slow while the home started: answered in 1.0 s, 75 s after the UI*.

Two things the design did not say, now written into it: a load with an uncaught script error is not tried again for free, and a page whose two loads both fired late is told once, by the first.

**Tests:** new ones in `tests/test_smoke.py`, on the smoke's own bounds with a moved clock; the browser half runs for real on a faked Playwright. With the window switched off, 8 of them fail. Full suite: 17573 passed, 22 skipped. Existing tests run with `settle=0`, a home long started.

Archives TD-4315. Its live reading is TD-4316, already filed.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
