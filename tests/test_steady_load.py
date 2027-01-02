"""A load is made again where a network change cut it off, and for no other failure (TD-3890)."""

from types import SimpleNamespace

import pytest
from _steady_load import STEADY

CHANGED = "net::ERR_NETWORK_CHANGED"


INTERRUPTED = 'Navigation to "u" is interrupted by another navigation to "chrome-error://chromewebdata/"'


class Page:
    """A page whose loads end as ``ends`` says in turn: ``raise:<error>``, ``sub:<error>`` (a part of it), ``both``
    (a part cut off, and the load interrupted) or ``ok``."""

    def __init__(self, *ends):
        self.ends, self.loads, self.failed = list(ends), 0, None

    def on(self, event, heard):
        assert event == "requestfailed"
        self.failed = heard

    def goto(self, url):
        self.loads += 1
        how, _, error = self.ends.pop(0).partition(":")
        if how == "raise":
            raise RuntimeError(f"Page.goto: {error}")
        if how == "both":
            self.failed(SimpleNamespace(url=url, failure=CHANGED))
            raise RuntimeError("Page.goto: Timeout")
        if how == "sub":
            self.failed(SimpleNamespace(url=url, failure=error))
        return self.loads


def load(*ends):
    space = {}
    exec(STEADY, space)
    page = Page(*ends)
    space["steady"](page)
    return page, lambda: page.goto("u")


@pytest.mark.parametrize("cut", [f"raise:{CHANGED}", f"sub:{CHANGED}", f"raise:{INTERRUPTED}", "both"])
def test_a_load_a_network_change_cut_off_is_made_again(cut):
    page, go = load(cut, "ok")
    assert go() == 2


def test_any_other_failure_is_not_loaded_again():
    page, go = load("raise:net::ERR_CONNECTION_REFUSED", "ok")
    with pytest.raises(RuntimeError):
        go()
    assert page.loads == 1
    page, go = load("sub:net::ERR_ABORTED", "ok")
    assert go() == 1


def test_it_gives_up_after_two_more():
    page, go = load(*[f"raise:{CHANGED}"] * 3, "ok")
    with pytest.raises(RuntimeError):
        go()
    assert page.loads == 3
