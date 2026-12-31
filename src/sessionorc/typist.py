"""One prompt typed into one pane, start to end, on a thread of its own (design §4.2 *The typing is one hand-off to a
thread*, TD-4790). `HostAgent._type` hands `type_prompt` to a pool of its own and waits for it under the pane's lock.

Every step and every wait here blocks: nothing returns to the host agent's loop between two of them, where a busy loop
kept a prompt waiting once a step (§4.5 *A send's own time*). The thread touches the pane and nothing else: it is given
the pane's id, the adapter and the text, and reads and writes no record."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from . import agent_common
from .agent_common import COMPOSER_LINES, LIMIT_DIALOG_LINES, PASTE_SHOW_SECONDS, LeadTyped, RpcError, log
from .tmux import Tmux


def type_prompt(tmux: Tmux, sid: str, adapter: Any, text: str, lead: str | None = None, lead_in: bool = False) -> None:
    """Paste, Enter, and confirm the prompt left the composer (TD-027, design §4.2). Only an
    adapter that can read its tool's composer (`composer(tail_raw)`, design §4.3) gets the
    confirmation; the rest get the blind paste + Enter. The paste is given a moment to paint
    (Enter sent while the tool is still taking the paste is swallowed — measured 2026-09-10:
    a paste landing within ~0.1 s of the previous submit lost its Enter every time), then the
    composer must empty within `SUBMIT_SECONDS`; one retry with `C-m`, then `prompt-stuck`.
    Only the Enter is ever re-sent, and only with the text visibly still in the composer —
    never the text (design §4.2). A composer that cannot be read (no composer row, or a failed
    capture — `capture_tail` returns [] then) counts as emptied: no evidence is not evidence of a
    stuck prompt.

    `lead` is the fixed line in the person's voice (`mail.BRIEF_LINE`), typed as literal keys
    before the paste, in the same prompt (§4.1 *The brief is the person's word*, TD-347). A paste
    refused while that line is in the composer — typed now, or by an earlier try (`lead_in`) —
    raises `LeadTyped`."""
    # A pane scrolled back is in copy mode, where the Enter would be the mode's (§4.3, TD-667).
    tmux.leave_copy_mode(sid)
    # Nothing is typed into the tool's usage-limit dialog: an Enter there takes its first choice (§4.3 *The
    # limit's dialog*, TD-3626). Every typed road comes here, so it is refused here, before anything is typed.
    if _limit_dialog_up(tmux, sid, adapter):
        raise RpcError(f"{sid}: its usage-limit dialog is up")
    _put_in(tmux, sid, text, lead, lead_in)
    reader = getattr(adapter, "composer", None)
    if reader is None:
        tmux.send_enter(sid)
        return
    _submit_read(tmux, sid, reader)


def _put_in(tmux: Tmux, sid: str, text: str, lead: str | None, lead_in: bool) -> None:
    """The line before a brief, if any, and the paste: the prompt's words, in the composer."""
    if lead:
        # a moved brief's line with nothing after it is the whole prompt: no space, no paste (TD-1669)
        tmux.send_literal(sid, lead + " " if text else lead)
    try:
        if text or not (lead or lead_in):
            tmux.paste(sid, text)
    except Exception as e:
        if lead or lead_in:
            raise LeadTyped(f"the paste was refused after the line went in: {e}") from e
        raise


def _submit_read(tmux: Tmux, sid: str, reader: Callable[[list[str]], str | None]) -> None:
    """Enter once the paste has painted, and the composer read until it empties; `C-m` once, then `prompt-stuck`."""

    def composer() -> str | None:
        return reader(tmux.capture_tail(sid, COMPOSER_LINES, raw=True))

    if not _until(lambda: bool(composer()), PASTE_SHOW_SECONDS):
        log.info(
            "send %s: the paste did not show in the composer within %gs; pressing Enter anyway",
            sid,
            PASTE_SHOW_SECONDS,
        )
    for key in ("Enter", "C-m"):
        tmux.send_key(sid, key)
        if _until(lambda: not composer(), agent_common.SUBMIT_SECONDS):  # empty (""), or unreadable (None)
            return
        log.warning("send %s: the composer still shows the prompt %gs after %s", sid, agent_common.SUBMIT_SECONDS, key)
    raise RpcError(f"prompt-stuck: {sid} still shows the prompt in its composer after Enter and C-m")


def _limit_dialog_up(tmux: Tmux, sid: str, adapter: Any) -> bool:
    """The adapter's `limit_dialog` of a fresh reading of the pane says it is up; False where the tool has none or
    the pane cannot be read."""
    ask = getattr(adapter, "limit_dialog", None)
    if ask is None:
        return False
    tail = tmux.capture_tail(sid, LIMIT_DIALOG_LINES, raw=True)
    return bool(tail and ask(tail))


def _until(pred: Callable[[], bool], timeout: float) -> bool:
    """Until `pred()` holds, a look each 0.1 s; False on timeout."""
    end = time.monotonic() + timeout
    while True:
        if pred():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
