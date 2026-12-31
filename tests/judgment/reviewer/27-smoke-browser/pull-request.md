# TD-3099: the smoke judges a slow browser load against the old build's own browser load

Builds TD-3099 (part of TD-3096; design §6 *A slow load is not yet a broken one*, *A browser `load` is judged like against like*, *The reading before the install* → *Its browser half*). The design was merged in #5763, so this PR changes no design text.

## What changes
- `scripts/smoke.py --browser` takes `--once`: each page loaded once, cold (a context of its own), with no retry; its row carries `load`, the wall-clock seconds around `goto(..., wait_until="load")`, or null where it did not fire within the bound. Script errors are caught as before.
- `--before` runs that child last, under the smoke venv's python, cut at `5 × PAGE_BOUND + BROWSER_SLACK`, and writes `browser: {route: seconds | null}` into `.smoke-before.json`: seconds where `load` fired with no script error, null where it did not fire, and the route left out where the load failed another way or a script error was caught. It logs one line per page, `before browser Queue /queue · 14.2 s`. With no venv, or the child's `UNAVAILABLE`, there is no `browser` key and the log says `before: browser half skipped: …`. A child that is cut short keeps the rows it printed. `--before` still always exits 0, and a fault in the browser half never costs the HTTP reading.
- `reading()` keeps `browser`, as `{}` where the key is absent or malformed.
- A browser row whose `load` never fired is judged by the new `Smoke.judged_load`. Where the route has a browser reading, that reading alone decides: null is told; seconds fail, naming that time. Otherwise the HTTP reading decides: null is told; seconds or absent fail with *no browser reading before the install*. With no reading before the install at all, the line still says *no reading before the install*, as before. HTTP loads and `ao` reads are judged as before.
- The module docstring and `.shiftlead.yml`'s `run:` comment now say the reading has a browser half.

## Tests (`tests/test_smoke.py`)
- `test_a_browser_load_that_never_fires_is_judged_against_the_routes_browser_reading` replaces the HTTP-reading test. Each case starts from a reading before the install, and the outcome is:
  - null browser reading: told
  - null HTTP reading and no browser key: told
  - numeric browser reading: fails, naming its time
  - numeric browser reading beside a null HTTP reading: fails, naming the browser time
  - only a numeric HTTP reading (the route left out, or no browser key): fails with *no browser reading before the install*
  - no reading at all: fails with *no reading before the install*
- `test_before_writes_the_browser_reading_and_none_where_the_venv_is_absent`: a stub smoke venv yields seconds, null, a script error left out and a failed load left out. The `browser` key is absent with no venv and absent on `UNAVAILABLE`. A cut child keeps its rows.
- `test_browse_once_loads_each_page_once_cold_with_no_retry`: the fake Playwright run of `--once`.
- The existing `--before` tests now pass a venv that does not exist, so they never reach this machine's real smoke venv.

`pytest tests/test_smoke.py` 54 passed; `tests/test_promote.py tests/test_ui_promote.py tests/test_live_ref.py` 170 passed; `pdm run lint` clean. The full suite runs in the precheck. The worktree's venv has no xdist, so `pdm run test`'s `-n 8` cannot run here.

No UI change, so no UI check.

The live behaviour, that a promote on a loaded host is told rather than rolled back, shows only at a real promote. The note of the next promote shows it.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
