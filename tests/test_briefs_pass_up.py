"""TD-2707: the pass-up command the tech lead's and the director's briefs show, copied as written with its
placeholders filled and run by bash, hands `ao` a `--question` whose first paragraph is the question — a real
blank line before its context — so the home's check on a person's text (design §4.10 *Text a person reads is
checked at its writer*) does not refuse it for its line breaks."""

from __future__ import annotations

import re
import shutil
import subprocess
from importlib import resources

import pytest

from sessionorc import mail

pytestmark = [pytest.mark.unit, pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")]

QUESTION = "Should the lead's release wait for the fix?"  # an apostrophe in each, as plain English has
CONTEXT = "The fix isn't small, but it lands today."
FILL = {
    "<id>": "m-1",
    "<label> — <who does what>": "Wait — a session holds the release until the fix lands",
    "<the question in one plain sentence>": QUESTION,
    "<its context>": CONTEXT,
}
# `ao` stood in for by a function that prints the value after `--question`
STUB = 'ao() { while [ $# -gt 0 ]; do if [ "$1" = --question ]; then printf %s "$2"; return; fi; shift; done; }\n'


def _command(brief: str) -> str:
    text = resources.files("shiftlead").joinpath("briefs", brief).read_text(encoding="utf-8")
    shown = [c for c in re.findall(r"`([^`]*)`", text) if c.startswith("ao msg --pass-up ") and "--question" in c]
    assert len(shown) == 1, f"{brief} shows {len(shown)} pass-up commands with a --question"
    cmd = shown[0].replace(" …", "")
    for slot, value in FILL.items():
        cmd = cmd.replace(slot, value)
    assert "<" not in cmd, f"an unfilled placeholder in {cmd!r}"
    return cmd


def _question(cmd: str) -> str:
    return subprocess.run(["bash", "-c", STUB + cmd], capture_output=True, text=True, check=True).stdout


@pytest.mark.parametrize("brief", ["techlead.md", "director.md"])
def test_a_pass_up_copied_from_the_brief_is_not_refused_for_its_line_breaks(brief: str) -> None:
    asked = _question(_command(brief))
    assert mail.paragraph_break(asked) == (QUESTION, CONTEXT)
    assert [
        p.line
        for p in mail.person_text_problems(asked, kind="ask", answers=[FILL["<label> — <who does what>"]])
        if p.refuse
    ] == []


def test_the_double_quoted_form_the_briefs_showed_is_refused() -> None:
    """The form TD-2707 found: inside double quotes `\\n\\n` stays four characters, so the whole is the sentence."""
    asked = _question(f'ao msg --pass-up m-1 --question "{QUESTION}\\n\\n{CONTEXT}"')
    assert mail.paragraph_break(asked) is None
    assert [p for p in mail.person_text_problems(asked, kind="ask") if p.refuse]
