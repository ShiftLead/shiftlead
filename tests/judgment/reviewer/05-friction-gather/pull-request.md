# TD-4123: ao feedback friction gathers what misled unattended sessions

TD-4123: `ao feedback friction` gathers the `FRICTION:` lines sessions wrote of the messages that misled them.

**What is here** (design §4.7 *What misled a session, in its own words*, every bullet but the audit's, which is TD-4125)
- Adapter method `said` and `Said` (§4.3): Claude Code declares it; Gemini CLI and Grok Build give a gap on TD-3908.
- Host read `said {since, until, host?}`, routed as `disk` is, ungated; it takes no search word, returns only lines that open with the form, and leaves out the sorter's conversations.
- `ao feedback friction --since … [--json]` and `--check <file>…`; the tools' own words come through the names pass, and `ao feedback report`'s scrub is unchanged.
- `/shiftlead-feedback` file mode runs it at step 2 and merges at step 4.
- `publish_check` now writes its accept file in the temp directory, not beside the file it checks.

**Added beyond the design, written into §4.7**
- The reply's lines take at most 4 MiB **shared** by the hosts that answered: 4 MiB each would pass the 8 MiB message limit with two hosts.
- A host entry's `unread` carries `failed`, so the command can tell a known gap from a failure.

**Fixture**: the `said` conversation has captured entry shapes with its words set by hand (the fixtures' README says so).

**Timed, read-only, a week of this machine's transcripts** (the command's own pipeline in one process, since the live host agent has no `said` yet): 22 s in all (names 14 s, read 8 s) at load average about 25; 183 lines from 163 sessions, 3 not in the form. The first version took 59 s, the read splitting whole transcripts.

**Tests**: full run 18049 passed, 1 failed: `test_queue_card_find_landing_browser.py::test_back`, a known load flake (TD-3881), which passed alone. Lint passes.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
