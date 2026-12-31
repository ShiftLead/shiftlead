# Tests

`pdm run test` runs everything, across eight workers (`pytest-xdist`, `-n 8`, TD-1068); `pdm run test-fast`
runs the `unit` tier only. A test runs in whichever worker takes it, after whatever that worker ran
before, so a test may lean on no other test's leftovers, and a wait bounds an event, never the load. A pull
request from this repo, and main, are gated by the local precheck (`docs/cadence.toml`'s `precheck`, recorded as
the `cadence/precheck` status). A pull request's precheck runs lint and the full suite, except one touching only
the docs paths in `[precheck-paths]` (`README.md` and `AGENTS.md` among them), which runs lint and `pdm run test-docs` (with the host-log and ledger checks),
so its green is not the whole suite; main's precheck runs the full suite. GitHub Actions
(`.github/workflows/ci.yml`) runs lint and the full suite only on a pull request from a fork, and by hand
(`workflow_dispatch`); it runs on no push, and its job skips a pull request from this repo.

## Rules

1. **Never the user's tmux server or `~/.shiftlead`.** Every fixture that touches tmux uses a
   private server (`-L ao-test-<uuid>`) and a temp `SHIFTLEAD_HOME`. `shiftlead-agent serve` is
   never spawned by a test: it builds `Tmux()` with no socket name, which is the real server.
   The subprocess agent is `tests/_agent_child.py`.
   **Two pytest runs at once must not touch each other** (TD-025): the stale-server sweep kills
   leaked `ao-test-*` servers, and it skips any whose owning process is still alive
   (`/tmp/ao-test-owners-<uid>/<socket>`, written by `private_socket_name`). It used to kill them
   all, which is how a review running the suite beside a worker's run destroyed that run's tmux
   server mid-test — a harness bug that looked like a timing flake for two weeks.
   **Nor the runner's own home** (TD-2446): every test runs with a temp `HOME` (holding a `.gitconfig` with a
   test identity) beside its temp `SHIFTLEAD_HOME` and `CLAUDE_CONFIG_DIR`, so a `~` path, a profile's
   `~/.claude` among them, names a scratch directory. An audit hook in `conftest.py` refuses every write under
   the real home in the pytest processes (the checkout, the interpreter and the temp directory excepted) and
   fails the test it came from; a profile a test writes names a `config_dir` under its `tmp_path`.
2. **Every wait is bounded.** Use `wait_for`, `wait_for_sync`, `wait_state`, or `wait_screen`
   from `conftest.py`. A bare `sleep` is never synchronisation.
   **Never assert on a pane you read once** (TD-025, TD-033): a screen that has not arrived yet is
   not a wrong screen, it is an early read. `wait_screen(sid, produce, ok)` is `wait_state` for a
   screen — it re-reads until what the assertion is about is there.
   To chase a flake that "only happens in a full run", run the suspect modules three at a time
   (`for i in 1 2 3; do pytest tests/test_cli.py tests/test_ui.py -q > out-$i & done; wait`): that
   is what turned TD-025 and TD-033 from "seen once, passed on a rerun" into three failures in
   nine runs and a named cause (which turned out to be the sweep in rule 1, not the tests).
3. **Tests clean up their own sessions.** Kill what you create; the fixture kills the server,
   but an exited pane left behind is re-adopted on the next tick and confuses the next assertion.
4. **Pick the right agent fixture.** `agent` (in-process, `async def` tests via `LocalClient`)
   or `subprocess_agent` (separate process, plain `def` tests). Anything that calls
   `call_sync`, `cli.main`, or the sync FastAPI `TestClient` uses `asyncio.run` and hangs
   against the in-process fixture, because a sync test body never pumps that fixture's loop.
5. **`subprocess_agent` is module-scoped.** It sets `SHIFTLEAD_HOME` and `SHIFTLEAD_TMUX_SOCKET`
   in the test process as well as the child, because the UI under `TestClient` runs in the test
   process and reads them from `os.environ` at call time. A child process that must reach the
   same agent (`shiftlead-hook`, `shiftlead-agent rpc`) inherits the environment; do not pass a
   curated `env=` without those two variables.
   A test that asserts a number counted over the whole home (the top bar's **Needs you**) takes
   `own_subprocess_agent`, the same child for that test alone: in the module's home a row another
   test caused can land at any tick, between two reads (TD-3093).
6. **Never wipe the adapter registry.** Add a stub with
   `monkeypatch.setitem(adapters._REGISTRY, ...)` after `adapters.load_all()` (the `hookstub`
   fixture does this), or, for a registry test, `monkeypatch.setattr(adapters, "_REGISTRY", {})`
   so the real one comes back at teardown.
7. **Never the machine's own `gh`, `glab`, `claude`, `gemini`, `grok`, `codex` or `doppler`** (TD-2448).
   `_never_the_machines_programs` puts a stand-in for each first on `PATH` that exits non-zero and names the
   rule, and points the Grok and Gemini adapters' paths in the person's home at them too; a test that needs an answer puts its own fake before it (`monkeypatch.setenv("PATH", …)`, or the
   `forge` fixture for `gh`). A test that writes a `PATH` of its own, such as `/usr/bin:/bin`, leaves the
   stand-ins out, so it names a fake for whatever it starts.
8. **Markers.** `unit`: no tmux, sockets, or subprocesses. `integration`: everything else. Mark
   at module level with `pytestmark`; split a file rather than leave it unmarked.
9. **A home is switched over unless the test says otherwise** (TD-4747, design §4.9e). A test that says nothing reads
   the cut-over's marker as written, and the shared fixtures' homes hold `settings.yml`, a `logins.yml` with one
   sign-in per test tool (`<tool>:test`) and `last_login` (`tests/_homes.py`). A test of the first team shape is
   marked `@pytest.mark.first_shape`, and then runs as before the cut-over; `grep -rn mark.first_shape tests` finds
   them all, and they go with the code they cover, so a test of behaviour that stays is never marked: where one test
   reads both sides of the cut-over, only its before half is. The search is not the whole list of what the removal
   touches: a test that passes on both shapes is unmarked even where it is about the first, and is found when the code
   it covers goes. The suite writes no sorter record.

## Real-environment dependencies

- `test_gitinfo` sets its own git identity per repo; every other test has the temp `HOME`'s `.gitconfig`,
  and nothing else of git's (TD-2787): `GIT_CONFIG_GLOBAL` names that file, `GIT_CONFIG_NOSYSTEM` turns the system
  config off, and a runner's `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_PARAMETERS` and `GIT_CONFIG_COUNT` settings are
  dropped, so a runner whose git signs every commit neither signs nor fails a test's. A test that builds a git
  environment from scratch keeps the temp `HOME` and so its `.gitconfig`, but reads the system config again.
- `TestClient` keeps a portal thread alive, so `ptyprocess`'s `forkpty()` in the `/term` tests
  runs in a multi-threaded process and Python warns it may deadlock the child. The child only
  execs `tmux attach`, so the exposure is accepted and the warning is filtered in
  `pyproject.toml` (TD-007, archived 2026-09-10). If a `/term` test ever hangs in the child,
  the alternative is a pty helper subprocess.

## After a killed run

Ctrl-C, a CI timeout or a SIGKILL skips fixture teardown. An `_agent_child.py` ends by itself within
seconds, because it watches a pipe only its owner holds (`spawn_agent_child`, TD-2067). The `ao-test-*`
tmux servers left behind never touch the real server, and the session-scoped `_sweep_stale_test_servers`
fixture kills them at the start of the next run.

Never stop children or servers by matching a name: that reaches a concurrent run's too. A child started
before TD-2067 has no pipe, so list them and signal by pid only one whose parent is not a live pytest:

```sh
ps -eo pid,ppid,lstart,args | grep '[_]agent_child.py'
```
