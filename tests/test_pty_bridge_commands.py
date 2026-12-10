"""What the terminal runs against an `ao-*` session (design §4.6 *What the terminal runs against a session*,
§9 invariant 1, TD-2827): every tmux command the bridge's argv builders make is one the design lists, and a
`send-keys` among them always carries `-X`, a copy-mode command, never keys into the pane."""

from __future__ import annotations

from pathlib import Path

from shiftlead.ui.pty_bridge import (
    attach_argv,
    grid_argv,
    jump_argv,
    land_argv,
    leave_argv,
    resize_window_argv,
    scroll_argv,
)

ROOT = Path(__file__).resolve().parents[1]
LISTED = {"attach", "copy-mode", "send-keys", "display-message", "capture-pane", "resize-window"}


def _commands(argv: list[str]) -> list[list[str]]:
    """The tmux commands in one argv, split at `;`, each from its command name on (the socket and the
    client's own flags dropped)."""
    rest = argv[argv.index("tmux") + 1 :]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in ("-L", "-T") else rest[1:]
    out, cur = [], []
    for a in rest:
        if a == ";":
            out.append(cur)
            cur = []
        else:
            cur.append(a)
    return [*out, cur]


def _every_argv() -> list[list[str]]:
    s = "ao-x"
    return [
        attach_argv(s, socket_name="t", features=("hyperlinks",)),
        *(scroll_argv(s, d, n, socket_name="t") for d in ("up", "down") for n in (None, 3)),
        leave_argv(s, socket_name="t"),
        jump_argv(s, socket_name="t"),
        land_argv(s, 7, socket_name="t"),
        grid_argv(s, socket_name="t"),
        resize_window_argv(s, 120, 40, socket_name="t"),
    ]


def test_every_command_the_bridge_runs_is_one_the_design_lists():
    for argv in _every_argv():
        for cmd in _commands(argv):
            assert cmd[0] in LISTED, argv
            if cmd[0] == "send-keys":
                assert "-X" in cmd, argv  # a copy-mode command, never keys typed into the pane


def test_invariant_1_and_section_4_6_name_the_same_list():
    inv = (ROOT / "docs/design/9-invariants.md").read_text()
    first = inv.split("\n2. ", 1)[0]
    assert "*What the terminal runs against a session*" in first
    transport = (ROOT / "docs/design/4.6-transport.md").read_text()
    bullet = transport.split("- **What the terminal runs against a session**", 1)[1].split("\n- **", 1)[0]
    assert "§9 invariant 1" in bullet
    for name in LISTED:
        assert name in bullet, name
    assert "resize-window" in first and "copy mode" in first and "attach" in first
