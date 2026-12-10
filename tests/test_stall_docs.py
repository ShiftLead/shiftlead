"""TD-2481: §6, §4.2 and `ao --skill` agree that the `stalled?` flag is built and that its bound is one
`STALL_AFTER` for every tool, not a per-adapter `stall_after`."""

import re
from datetime import timedelta
from pathlib import Path

from sessionorc.agent_common import STALL_AFTER

ROOT = Path(__file__).parent.parent
SURFACES = ("docs/design/6-policies.md", "docs/design/4.2-state-feed.md", "src/shiftlead/skill.md")


def test_the_stall_bound_is_one_constant_named_on_every_surface():
    assert timedelta(minutes=20) == STALL_AFTER
    for rel in SURFACES:
        text = (ROOT / rel).read_text()
        assert "stall_after" not in text, rel
        assert "adapter's stall" not in text, rel
        assert "STALL_AFTER" in text, rel
    # no adapter carries a bound of its own
    assert not re.search(r"\bstall_after\b", "".join(p.read_text() for p in (ROOT / "src").rglob("*.py")))


def test_policies_say_the_flag_is_built_and_only_the_prompt_and_wrap_up_are_not():
    text = (ROOT / "docs/design/6-policies.md").read_text()
    para = text[text.index("**Stall**") : text.index("**Exit reap**")]
    assert "Not built" not in para.split("stalled?")[0]
    assert "built, §4.2" in para
    assert "is not built (phase 3)" in para
