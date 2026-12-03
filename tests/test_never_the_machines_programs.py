"""No test runs the machine's own `gh`, coding tools or `doppler` (TD-2448): conftest's guard."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import GUARDED, wait_for

pytestmark = pytest.mark.integration

# the live test's opt-in leaves `claude` out of the stand-ins
NAMES = [n for n in GUARDED if n != "claude" or not os.environ.get("AO_LIVE_CLAUDE")]


@pytest.mark.parametrize("name", NAMES)
def test_a_guarded_program_is_a_stand_in_that_refuses(name, _never_the_machines_programs):
    assert shutil.which(name) == str(_never_the_machines_programs / name)
    cp = subprocess.run([name, "--version"], capture_output=True, text=True, check=False)
    assert cp.returncode != 0 and cp.stdout == ""
    assert cp.stderr == f"{name} is not in pdm run test: give the test a fake {name}\n"


def test_the_adapters_that_look_in_the_persons_home_find_the_stand_ins(
    _never_the_machines_programs, monkeypatch, tmp_path
):
    from sessionorc import adapters

    # the registered Grok, which took its path when it was made, and a new one
    assert adapters._REGISTRY["grok"].binary == str(_never_the_machines_programs / "grok")
    assert type(adapters._REGISTRY["grok"])().binary == str(_never_the_machines_programs / "grok")
    # Gemini past `PATH`: npm's user prefix, with no `gemini` on the PATH to find first
    monkeypatch.setenv("PATH", str(tmp_path))
    assert type(adapters._REGISTRY["gemini"])().binary == str(_never_the_machines_programs / "gemini")


def test_a_tests_own_fake_shadows_the_stand_in(forge, tmp_path):
    assert shutil.which("gh") == str(tmp_path / "fake-bin" / "gh")


async def test_a_pane_of_the_in_process_agent_gets_the_stand_ins(agent, tmp_path, _never_the_machines_programs):
    out = tmp_path / "found"
    command = f"command -v {' '.join(NAMES)} > {out}.new; mv {out}.new {out}"
    agent.tmux.new_session("ao-guard", tmp_path, ["bash", "-c", command], {})
    assert await wait_for(out.exists, timeout=10.0)
    assert out.read_text().splitlines() == [str(_never_the_machines_programs / n) for n in NAMES]


async def test_a_child_agent_gets_the_stand_ins(subprocess_agent, _never_the_machines_programs):
    from sessionorc.client import LocalClient

    environ = Path(f"/proc/{subprocess_agent.proc.pid}/environ").read_bytes().split(b"\0")
    path = next(e for e in environ if e.startswith(b"PATH=")).decode().removeprefix("PATH=")
    assert shutil.which("gh", path=path) == str(subprocess_agent.home / "fake-bin" / "gh")  # the fixture's own fake
    for name in NAMES:
        if name != "gh":
            assert shutil.which(name, path=path) == str(_never_the_machines_programs / name)
    # and its Grok, which looks in the person's home rather than on the PATH, is the stand-in: the Tools read's card
    async with LocalClient(subprocess_agent.home / "agent.sock") as c:
        read = await c.call("tools")
    cards = {card["adapter"]: card for card in read["tools"] + read["not_ready"]}
    assert cards["grok"]["binary"] == str(_never_the_machines_programs / "grok")
