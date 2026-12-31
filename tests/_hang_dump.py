"""The stack dump of a hung test follows that test's own time limit (TD-3890).

pyproject's `faulthandler_timeout` dumps every thread ten seconds before the suite's 120 s kill. A test that marks a
longer limit is still healthy then, and the dump is not harmless: on CPython 3.13 it can **segfault** while another
thread runs, as the server thread of an in-process browser test does, so the dump ended the worker under a test that
was only slow. `tests/conftest.py` imports the hook."""

from __future__ import annotations

import faulthandler

import pytest
from _pytest.faulthandler import fault_handler_stderr_fd_key

BEFORE_THE_KILL = 10.0  # seconds: the margin pyproject's own two bounds keep


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """Re-arm the dump pytest armed for this test, where the test's own `timeout` mark outlasts it."""
    dump = float(item.config.getini("faulthandler_timeout") or 0)
    mark = item.get_closest_marker("timeout")
    fd = item.config.stash.get(fault_handler_stderr_fd_key, None)
    if not dump or mark is None or fd is None:
        return
    own = float(mark.args[0] if mark.args else mark.kwargs.get("timeout", 0))
    if own > dump:
        faulthandler.dump_traceback_later(own - BEFORE_THE_KILL, file=fd)  # replaces the one armed
