"""Screen rules (design §4.2, TD-015): the manifest format, matching, priority, evidence, and the
Claude Code manifest against the saved screens from the herdr spike."""

import pathlib
from pathlib import Path

import pytest
from conftest import repo_ledger
from design_doc import files as design_files
from design_doc import whole

from sessionorc.screen import Manifest, Rule
from shiftlead.adapters.claude_code import RULES_FILE, ClaudeCodeAdapter

pytestmark = pytest.mark.unit

SCREENS = Path(__file__).parent / "fixtures" / "screens"


def screen(name: str) -> list[str]:
    return (SCREENS / f"{name}.txt").read_text().splitlines()


def test_rule_semantics():
    r = Rule(id="r", state="limited", any=["limit"], all=["429"], not_=["resolved"], region=3)
    assert r.match(["429 too many", "limit hit", "ok"]) == ["429 too many", "limit hit"]
    assert r.match(["429 too many", "limit hit", "resolved"]) is None  # `not` vetoes: all three lines in the region
    assert r.match(["429 too many", "limit hit"]) == ["429 too many", "limit hit"]  # the same lines, no veto: a match
    assert r.match(["429 too many", "x", "y", "limit hit"]) is None  # 429 fell outside the region
    assert r.match(["limit hit"]) is None  # `all` missing
    assert Rule(id="empty", state="idle").match(["anything"]) is None  # no positive pattern never fires
    assert Rule(id="ci", state="idle", any=["HELLO"]).match(["say hello"]) == ["say hello"]  # case-insensitive


def test_manifest_load_priority_and_pending(tmp_path):
    p = tmp_path / "rules.toml"
    p.write_text(
        'tool = "t"\nversion = 2\n'
        '[[rules]]\nid = "low"\nstate = "idle"\nany = ["x"]\n'
        '[[rules]]\nid = "high"\nstate = "needs-you"\npriority = 5\nany = ["x"]\n'
        'pending = {kind = "question", text = "$line"}\n'
    )
    m = Manifest.load(p)
    assert (m.tool, m.version, [r.id for r in m.rules]) == ("t", 2, ["high", "low"])
    got = m.explain(["a", "  the x line  "])
    assert got is not None and got.rule == "high" and got.state == "needs-you"
    assert got.pending is not None and got.pending.kind == "question" and got.pending.text == "the x line"
    assert got.to_dict()["evidence"] == ["  the x line  "]
    assert m.explain(["nothing"]) is None
    assert got.modal is False and got.to_dict()["modal"] is False  # `modal` false where unset


def test_a_rules_modal_reaches_its_match(tmp_path):
    """`modal = true` (design §4.3 *The limit dialog is read off the screen*, TD-944): read as a bool, carried
    into the `Match` and its dict, which `ao explain --json` prints."""
    p = tmp_path / "rules.toml"
    p.write_text('[[rules]]\nid = "box"\nstate = "limited"\nmodal = true\nall = ["box"]\n')
    got = Manifest.load(p).explain(["the box"])
    assert got is not None and got.modal is True and got.to_dict()["modal"] is True


@pytest.mark.parametrize(
    ("name", "rule", "state"),
    [
        ("trust-dialog", "trust-dialog", "needs-you"),
        ("usage-limit-reached", "usage-limit", "limited"),
        ("usage-limit-hit", "usage-limit", "limited"),
        ("rate-limited-429", "rate-limited-429", "limited"),
        ("remote-control-standdown", "remote-control-standdown", "stalled?"),
        ("held-peer-message", "held-peer-message", "needs-you"),
        ("first-run-theme", "first-run-theme", "needs-you"),
        ("first-run-login", "first-run-login", "needs-you"),
        ("bypass-permissions", "bypass-permissions", "needs-you"),
    ],
)
def test_claude_code_rules_on_the_spike_screens(name, rule, state):
    m = Manifest.load(RULES_FILE).explain(screen(name))
    assert m is not None and (m.rule, m.state) == (rule, state)
    assert m.pending is not None and m.pending.text


@pytest.mark.parametrize(
    "name",
    [
        "trust-dialog",
        "usage-limit-reached",
        "usage-limit-hit",
        "rate-limited-429",
        "remote-control-standdown",
        "held-peer-message",
        "first-run-theme",
        "first-run-login",
        "bypass-permissions",
    ],
)
def test_rules_fire_within_the_ticks_tail(name):
    """The tick hands the rules `TAIL_LINES` lines; every fixture's key line must be inside them, or
    the rule would fire under `ao explain` (40 lines) and never on a tick."""
    from sessionorc.agent import TAIL_LINES

    assert Manifest.load(RULES_FILE).explain(screen(name)[-TAIL_LINES:]) is not None


def test_claude_code_rules_stay_quiet_on_a_plain_prompt():
    ad = ClaudeCodeAdapter()
    assert ad.explain(screen("plain-prompt")) is None
    assert ad.classify(None, screen("plain-prompt")) is None
    assert ad.classify(None, screen("trust-dialog")) == "needs-you"


def test_painted_text_drops_faint_runs():
    from sessionorc.screen import painted_text

    assert painted_text("plain") == "plain"
    assert painted_text("\x1b[39m❯ \x1b[2mghost\x1b[0m tail") == "❯  tail"
    assert painted_text("\x1b[2mghost\x1b[22mreal\x1b[0m") == "real"
    assert painted_text("\x1b[1;2mbold faint\x1b[0;1mbold") == "bold"
    assert painted_text("\x1b[2mnever reset") == ""
    assert painted_text("\x1b]0;title\x07x\x1b[Ky") == "xy"


def test_the_standdown_rule_needs_both_of_the_banners_markers():
    """TD-032, after three reviews of PR #125 broke every looser form of this rule in turn: `any`
    and `all` may match different lines, so a pair of loose phrases fires on a screen that merely
    mentions both; two phrases joined by `.*` fire on one line of prose *about* a stand-down; and
    each marker alone is ordinary text elsewhere — `/etc/rc failed` is a boot-script message and
    "stands down (code 503)" is any circuit breaker. So the rule wants the close code *and* the
    `/rc` failure, which is the pair the one observed incident showed.

    What it does not claim: that a pane showing the banner *verbatim* is safe. It is not, and
    neither is the usage-limit rule — reading the pane is what a screen rule is. What bounds it is
    that a scraped verdict never outranks a fresh hook (§4.2), and a session reading a file is
    reporting hooks.
    """
    m = Manifest.load(RULES_FILE)
    quiet = [
        ["  chore(init): after the reboot, /etc/rc failed"],
        ["  The circuit breaker stands down (code 503) after three failures"],
        ["  review: nit — should this service be standing down (code 137) on SIGKILL?"],
        ["  nit: when remote control disconnected mid-run, the pane kept standing down"],
        ["  Remote Control is how a phone drives one of these panes.", "  It was standing down by then."],
        ["  this device is standing down (code 4090)."],  # the code alone is not enough either
        ["  ? for shortcuts                       /rc failed"],  # nor the footer alone
    ]
    for screen_lines in quiet:
        assert m.explain(screen_lines) is None, screen_lines
    assert m.explain(["  this device is standing down (code 4090).", "  ? for shortcuts    /rc failed"]) is not None
    # the design's own lines about it (§3, §4.2, §4.3 and §6 hold them), however the files are wrapped
    para = [ln for ln in whole().splitlines() if "Remote Control" in ln or "standing down" in ln]
    assert m.explain(para) is None and m.explain([" ".join(para)]) is None


def _sources():
    """(name, text) of each file that talks about the screen rules: the rules, this test, the design and the
    ledger (one text in either layout, TD-1195)."""
    root = pathlib.Path(__file__).parents[1]
    for rel in (RULES_FILE, root / "tests" / "test_screen.py", *design_files()):
        yield rel, pathlib.Path(rel).read_text()
    yield "the ledger", repo_ledger()[0]


def test_the_rules_own_sources_do_not_trip_the_rule_they_describe():
    """The fourth review of PR #125: `all` and `any` may be satisfied by different lines of the
    window, so the rule's own comment — which quoted both counter-examples a line apart — fired on
    itself. Any pane showing that file (a `cat`, a `git show`, a review of this very change) read as
    a stood-down worker. The footer marker is anchored to end-of-line, which is where a pane's
    footer puts it and where prose never does; this test is the standing check, over the three files
    that talk about the rule, in the same 20-line windows the tick would hand it.
    """
    m = Manifest.load(RULES_FILE)
    for rel, text in _sources():
        lines = text.splitlines()
        for i in range(max(1, len(lines) - 19)):
            got = m.explain(lines[i : i + 20])
            assert not (got and got.rule == "remote-control-standdown"), f"{rel} line {i + 1}"


def test_a_stood_down_pane_that_is_also_rate_limited_reads_as_limited():
    """Priority 70, below `rate-limited-429`'s 80: both can be on one screen (the device that took
    over hits a cap on its first call back), and the limit is the more actionable of the two."""
    m = Manifest.load(RULES_FILE)
    both = ["  Remote Control disconnected, standing down (code 4090)", "  429 rate limit, retry later"]
    got = m.explain(both)
    assert got is not None and (got.rule, got.state) == ("rate-limited-429", "limited")


def test_a_held_peer_message_needs_a_person_and_prose_about_it_does_not():
    """TD-102: Claude Code holds a message from a session in another permission-mode class behind a
    two-item menu, no hook fires, and the session read as `idle`. The rule keys on the two menu
    lines, each anchored to its whole line, because the panel's heading is above the tick's tail
    once a preview is drawn and because the options quoted in prose must not fire it."""
    m = Manifest.load(RULES_FILE)
    got = m.explain(screen("held-peer-message")[-15:])
    assert got is not None and (got.rule, got.state) == ("held-peer-message", "needs-you")
    assert got.pending is not None and got.pending.kind == "question"
    # the cursor on the other option, and no preview at all
    assert m.explain(["  Deny — drop it and tell the sender it was declined", "❯ Deliver this message to Claude"])
    quiet = [
        ["  Deny — drop it and tell the sender it was declined"],  # one option alone
        ["  I pressed *Deny — drop it and tell the sender it was declined* / *Deliver this message to Claude*"],
        ["  - Deny — drop it and tell the sender it was declined", "  - Deliver this message to Claude"],
        ["● Held peer message — from uds:/run/user/1000/cc-socks/1.sock — not delivered to Claude (1 held)"],
    ]
    for lines in quiet:
        assert m.explain(lines) is None, lines
    for rel, text in _sources():
        lines = text.splitlines()
        for i in range(max(1, len(lines) - 14)):
            got = m.explain(lines[i : i + 15])
            assert not (got and got.rule == "held-peer-message"), f"{rel} line {i + 1}"


def test_claude_codes_first_run_screens_need_a_person_and_prose_about_them_does_not():
    """TD-296 #6: a session launched on a config Claude Code has never used sits at its text-style
    picker, then its login method, before any hook fires — and read `working` from its birth. Each
    rule keys on whole lines of the screen as captured (v2.1.289), so prose quoting them is quiet."""
    m = Manifest.load(RULES_FILE)
    for name in ("first-run-theme", "first-run-login"):
        got = m.explain(screen(name)[-15:])
        assert got is not None and got.state == "needs-you" and got.pending is not None
        assert got.pending.kind == "question" and "terminal" in got.pending.text
    # the footer with ctrl+t pressed, the cursor on another option
    assert m.explain(["   ❯ Light mode (ANSI colors only)", "  Syntax theme: Monokai Extended (ctrl+t to enable)"])
    quiet = [
        ["  Syntax theme: Monokai Extended (ctrl+t to disable)"],  # the footer alone: `/config` shows it too
        ["     Dark mode", "     Light mode"],  # the options alone
        ["  the picker lists *Dark mode* and *Light mode*; Syntax theme: x (ctrl+t to disable) is its foot"],
        [" Select login method:"],  # the heading alone
        ["  - Select login method:", "  - 1. Claude account with subscription"],
    ]
    for lines in quiet:
        assert m.explain(lines) is None, lines
    for rel, text in _sources():
        lines = text.splitlines()
        for i in range(max(1, len(lines) - 14)):
            got = m.explain(lines[i : i + 15])
            assert not (got and got.rule.startswith("first-run-")), f"{rel} line {i + 1}"


def test_the_bypass_permissions_warning_needs_a_person_and_prose_about_it_does_not():
    """TD-1685: an unattended launch under `--dangerously-skip-permissions` on a config home that never
    accepted it stops at the tool's one-time warning before any hook, and read `working`. The rule keys on
    the heading and the dialog's own options as whole lines (v2.1.322), so prose quoting them is quiet."""
    m = Manifest.load(RULES_FILE)
    got = m.explain(screen("bypass-permissions")[-15:])
    assert got is not None and (got.rule, got.state) == ("bypass-permissions", "needs-you")
    assert got.pending is not None and got.pending.kind == "question" and "terminal" in got.pending.text
    # the cursor moved to the other option
    assert m.explain(["  WARNING: Claude Code running in Bypass Permissions mode", "    No, exit", "  ❯ Yes, I accept"])
    quiet = [
        ["  WARNING: Claude Code running in Bypass Permissions mode"],  # the heading alone
        ["  ❯ No, exit", "    Yes, I accept"],  # the options alone
        ["- the *WARNING: Claude Code running in Bypass Permissions mode* dialog — No, exit / Yes, I accept"],
    ]
    for lines in quiet:
        assert m.explain(lines) is None, lines
    for rel, text in _sources():
        lines = text.splitlines()
        for i in range(max(1, len(lines) - 14)):
            got = m.explain(lines[i : i + 15])
            assert not (got and got.rule == "bypass-permissions"), f"{rel} line {i + 1}"
