# TD-2721: a permission wait is read one way everywhere, and a wait of 0 is a zero hold

TD-2721: a profile's permission wait is read one way everywhere, as `ao login set` checks it (a whole number of seconds at least 0).

- `profiles._login_profile`: a hand-edited `logins.yml` wait that is negative, fractional, a string or a bool reads as the default, 600 (a `-5` was launched as -5 and timed out at once).
- `profiles.load`: a `profiles.yml` wait that is not whole seconds at least 0 fails the load, naming the profile (`int()` read 3.7 as 3, `"12"` as 12, -5 as -5). Absent still reads 600.
- `agent_hook._await_permission`: a wait of 0 is read as 0, so the record and the hook share one deadline; 600 only where the event names no wait (it read `0 or 600`, holding the record's prompt 600 s after the tool's dialog had taken it).
- §4.2a changed to match; `docs/history/TD-2721.md`; the entry archived.

Tests: `tests/test_profiles.py` (profiles.yml refusals, absent/0/whole read as written, logins.yml loose reads → 600), `tests/test_agent.py::test_a_wait_of_0_holds_the_record_no_longer_than_the_hook`.

No UI change.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
