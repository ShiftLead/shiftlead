"""The dialog Grok Build draws at its plan's limit (design §4.3 *The limit's dialog*, §9 invariant 6, TD-3626):
the tick closes it on an unattended session with the key that chooses nothing, and nothing is typed into it."""

from __future__ import annotations

from pathlib import Path

import pytest
from _stubs import HookFedStub
from conftest import park_ticks

from sessionorc import adapters, agent_common
from sessionorc.agent_common import LIMIT_DIALOG_TRIES, RpcError
from sessionorc.client import LocalClient
from sessionorc.models import Pending, Session
from shiftlead.adapters.grok import GrokAdapter

PANES = Path(__file__).parent / "conformance" / "fixtures" / "grok" / "captured" / "panes"
TALL = (PANES / "limit-dialog-tall.txt").read_text(encoding="utf-8").splitlines()
SHORT = (PANES / "limit-dialog-short.txt").read_text(encoding="utf-8").splitlines()
COMPOSER = (PANES / "idle-empty.txt").read_text(encoding="utf-8").splitlines()
WORDS = "Grok Build: API error (status 402 Payment Required): Grok Build usage balance exhausted"
LEFT = "Grok Build's usage-limit dialog is up: answer it in the terminal"


class LimitStub(HookFedStub):
    """Grok Build's readings of a pane, over a stub's launch."""

    name = "limitstub"
    label = "Grok Build"

    def composer(self, tail_raw):
        return GrokAdapter.composer(self, tail_raw)

    def limit_dialog(self, tail_raw):
        return GrokAdapter().limit_dialog(tail_raw)


class Pane:
    """The host agent's tmux, one screen for every session: what it shows, and every key and paste sent to it."""

    def __init__(self, agent, monkeypatch, screen=TALL, closes=True):
        self.screen, self.closes = list(screen), closes
        self.keys: list[str] = []
        self.typed: list[str] = []
        self.after_first_read: list[str] | None = None  # what every reading after the next one shows
        for name in ("capture_tail", "send_key", "send_literal", "send_enter", "paste", "leave_copy_mode"):
            monkeypatch.setattr(agent.tmux, name, getattr(self, name))

    def capture_tail(self, name, lines=8, raw=False, *, tools=False):
        rows = list(self.screen)
        if self.after_first_read is not None:
            self.screen, self.after_first_read = self.after_first_read, None
        return rows[-lines:]

    def send_key(self, name, key):
        self.keys.append(key)
        if self.closes:
            self.screen = list(COMPOSER)

    def send_literal(self, name, text):
        self.typed.append(text)

    def send_enter(self, name):
        self.keys.append("Enter")

    def paste(self, name, text):
        self.typed.append(text)

    def leave_copy_mode(self, name):
        pass


@pytest.fixture
def limitstub(monkeypatch):
    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, LimitStub.name, LimitStub())
    monkeypatch.setattr(agent_common, "SUBMIT_SECONDS", 0.05)


async def _rec(agent, **kw) -> Session:
    await park_ticks(agent)
    s = Session(id="ao-g", name="g", kind="interactive", adapter="limitstub", dir="/tmp", host=agent.host)
    s.state, s.unattended = "limited", True
    s.pending = Pending(kind="limit", text=WORDS)
    for k, v in kw.items():
        setattr(s, k, v)
    agent.sessions[s.id] = s
    return s


@pytest.mark.parametrize("screen", [TALL, SHORT], ids=["160x45", "97x20"])
async def test_an_unattended_session_has_it_closed_with_one_key(agent, limitstub, monkeypatch, screen):
    s = await _rec(agent)
    pane = Pane(agent, monkeypatch, screen)
    await agent._close_limit_dialogs()
    await agent._close_limit_dialogs()
    assert pane.keys == ["X"] and not pane.typed
    # the record stays `limited`, the hook's word
    assert (s.state, s.pending.kind, s.pending.text) == ("limited", "limit", WORDS)


@pytest.mark.parametrize(
    "kw",
    [
        {"unattended": False},
        {"state": "needs-you"},
        {"pending": Pending(kind="question", text="which?")},
        {"state": "exited"},
    ],
    ids=["interactive", "needs-you", "a question pending", "exited"],
)
async def test_no_key_on_a_persons_session_or_one_at_a_prompt(agent, limitstub, monkeypatch, kw):
    await _rec(agent, **kw)
    pane = Pane(agent, monkeypatch)
    await agent._close_limit_dialogs()
    assert not pane.keys


async def test_no_key_where_the_second_reading_no_longer_shows_it(agent, limitstub, monkeypatch):
    await _rec(agent)
    pane = Pane(agent, monkeypatch)
    pane.after_first_read = list(COMPOSER)
    await agent._close_limit_dialogs()
    assert not pane.keys


async def test_an_unreadable_pane_is_no_try(agent, limitstub, monkeypatch):
    await _rec(agent)
    pane = Pane(agent, monkeypatch, screen=[])
    await agent._close_limit_dialogs()
    assert not pane.keys and not agent._limit_dialogs


async def test_three_tries_then_it_is_left_with_the_pendings_words(agent, limitstub, monkeypatch, caplog):
    s = await _rec(agent)
    pane = Pane(agent, monkeypatch, closes=False)
    for n in range(LIMIT_DIALOG_TRIES):
        await agent._close_limit_dialogs()
        assert pane.keys == ["X"] * (n + 1) and s.pending.text == WORDS
    for _ in range(3):
        await agent._close_limit_dialogs()
    assert pane.keys == ["X"] * LIMIT_DIALOG_TRIES
    assert (s.state, s.pending.kind, s.pending.text) == ("limited", "limit", LEFT)
    assert sum("did not close" in r.getMessage() for r in caplog.records) == 1
    # the person closed it: the tool's words come back, and the next dialog gets three tries of its own
    pane.screen = list(COMPOSER)
    await agent._close_limit_dialogs()
    assert s.pending.text == WORDS and not agent._limit_dialogs
    pane.screen = list(TALL)
    await agent._close_limit_dialogs()
    assert pane.keys == ["X"] * (LIMIT_DIALOG_TRIES + 1)


async def test_the_tick_closes_it(agent, limitstub, monkeypatch, tmp_path):
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="limitstub", unattended=True))["id"]
    await park_ticks(agent)
    pane = Pane(agent, monkeypatch)
    await agent.tick()
    assert pane.keys == ["X"] and agent.sessions[sid].state != "exited"


async def test_a_send_into_it_is_refused_and_nothing_is_pasted(agent, limitstub, monkeypatch):
    s = await _rec(agent, unattended=False, state="idle", pending=None)
    pane = Pane(agent, monkeypatch)
    with pytest.raises(RpcError, match="its usage-limit dialog is up"):
        await agent.rpc_send(id=s.id, text="go")
    assert not pane.typed and not pane.keys
    assert s.sends[-1].verdict.endswith("its usage-limit dialog is up")


async def test_the_brief_and_the_wrap_up_are_refused_the_same_way(agent, limitstub, monkeypatch):
    s = await _rec(agent)
    pane = Pane(agent, monkeypatch)
    adapter = adapters.get(s.adapter)
    with pytest.raises(RpcError, match="its usage-limit dialog is up"):
        await agent._type(s.id, adapter, "the brief", lead="a line")  # the first prompt's road
    with pytest.raises(RpcError, match="its usage-limit dialog is up"):
        await agent._submit(s.id, adapter, "wrap up")  # the wrap-up's and the usage gate's
    assert not await agent._policy_send(s, "a policy's line")  # it waits, as the doorbell does
    assert not pane.typed and not pane.keys


@pytest.mark.parametrize(
    "rows",
    [
        ["     The dialog says You hit your weekly limit.", "     and its foot Shift+x:dismiss"],
        ["  You hit your weekly limit.", "  Tab:next answer  │  Shift+x:dismiss"],
        ["  ┃  It draws You hit your weekly limit. over the composer", "  Shift+x:dismiss"],
        ["  ┃  You hit your weekly limit.", "  ╭────╮", "  │ ❯    │", "  ╰────╯"],
        ["  Shift+x:dismiss", "  ┃  You hit your weekly limit."],
        ["  ┃  You hit your weekly limit.", "  Shift+x:dismiss", *["a later row"] * 20],
    ],
    ids=["prose", "no bar", "inside a sentence", "no foot", "foot above", "scrolled past"],
)
def test_prose_that_quotes_the_dialog_does_not_match(rows):
    assert GrokAdapter().limit_dialog(rows) is None


@pytest.mark.parametrize(
    "heading",
    [
        "You’ve hit your spending cap.",
        "You've hit your spending cap.",
        "You’ve hit the credit limit for your plan.",
        "You hit your free usage limit.",
    ],
)
def test_each_heading_reads(heading):
    rows = [f"  ┃  {heading}", "  ┃", "  Shift+x : dismiss"]
    assert GrokAdapter().limit_dialog(rows) == "X"
