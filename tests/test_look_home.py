"""`scripts/look_home.py`, the scratch home a builder looks at its UI change in (design §4.9b, TD-291)."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import kill_private_server, pinned_script, private_socket_name

from sessionorc.tmux import Tmux

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "look_home.py"


def _load():
    spec = importlib.util.spec_from_file_location("look_home", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_live_home_and_a_long_path_are_refused(tmp_path):
    lh = _load()
    live = Path("~/.shiftlead").expanduser()
    assert "live shiftlead home" in lh.refuse_live(live)
    assert "live shiftlead home" in lh.refuse_live(live / "look")
    assert "too long" in lh.refuse_live(Path("/tmp") / ("x" * 120))
    assert lh.refuse_live(Path("/tmp/aolook-x")) is None
    # the command refuses before it makes anything
    assert lh.main(["--home", str(live / "look")]) == 2
    assert not (live / "look").exists()
    (tmp_path / "there").mkdir()
    assert lh.main(["--home", str(tmp_path / "there")]) == 2  # never an existing directory


def test_it_serves_the_org_with_fixture_sessions_and_leaves_nothing(tmp_path):
    pinned_script("nudge_user_attention.py")  # its fixture repo is made from the pinned tree: skip where it is not
    env = {k: v for k, v in os.environ.items() if k != "SHIFTLEAD_SESSION"}
    err = (tmp_path / "stderr").open("w")  # what the script said, shown when it printed no URL
    proc = subprocess.Popen(
        [sys.executable, str(SCRIPT), "--sessions", "2"],
        stdout=subprocess.PIPE,
        stderr=err,
        text=True,
        env=env,
    )
    home = sock = None
    try:
        end = time.monotonic() + 60
        line = ""
        while time.monotonic() < end and proc.poll() is None:
            line = proc.stdout.readline()
            if line.startswith("look home:"):
                break
        m = re.match(r"look home: (http://127\.0\.0\.1:\d+/)\s+\(SHIFTLEAD_HOME=(\S+), tmux -L (\S+)\)", line)
        assert m, f"no URL printed: {line!r}\n{(tmp_path / 'stderr').read_text()}"
        url, home, sock = m.group(1), Path(m.group(2)), m.group(3)
        assert home.is_relative_to(env.get("SHIFTLEAD_SCRATCH") or "/tmp") and (home / "agent.sock").exists()
        assert sock.startswith("ao-look-")
        page = urllib.request.urlopen(url, timeout=20).read().decode()
        assert "look-shell-1" in page and "look-shell-2" in page and "look-shell-3" not in page
        # the fixture board, read by the reader the fixture repo carries; its lines name TD-001, so they are
        # drawn on that entry's Queue card (design §4.5 screen 6 *Where a row is drawn*, TD-771). The board
        # is read by the host agent's tick, which under a loaded suite lands after the first GET (TD-1104)
        end = time.monotonic() + 60
        while True:
            queue = urllib.request.urlopen(url + "queue", timeout=30).read().decode()
            if "A fixture act line." in queue or time.monotonic() > end:
                break
            time.sleep(0.5)
        assert "A fixture act line." in queue
        # the fixture repo is served (§5 *The seams*, TD-1011): its ledger is drawn, no lack in its place
        repo = urllib.request.urlopen(url + "repo/repo", timeout=30).read().decode()
        assert 'id="unserved"' not in repo and "Technical debt" in repo
        # and that reader runs from its copy: every module it imports came with it
        reader = home / "repo" / "scripts" / "nudge_user_attention.py"
        ran = subprocess.run([sys.executable, "-B", str(reader), "--help"], capture_output=True, text=True, timeout=30)
        assert ran.returncode == 0, ran.stderr
    finally:
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0
    assert home is not None and not home.exists()  # the home it made is gone
    gone = subprocess.run(["tmux", "-L", sock, "list-sessions"], capture_output=True)
    assert gone.returncode != 0  # and its tmux server with it


def test_the_home_is_removed_again_when_an_exit_hook_writes_into_it_after_the_first_removal(tmp_path):
    """TD-311: a claude-code session killed with the tmux server still runs its exit hooks, which append
    to `<home>/events/` after the first removal; the teardown removes the home until it stays gone."""
    import threading

    lh = _load()
    home = tmp_path / "aolook-x"
    (home / "events").mkdir(parents=True)

    def late_hook():
        time.sleep(0.3)  # after the first removal
        (home / "events").mkdir(parents=True, exist_ok=True)
        (home / "events" / "ao-repo-entry-1.jsonl").write_text("{}\n")

    t = threading.Thread(target=late_hook)
    t.start()
    lh.remove_home(home, quiet=2.0, limit=8.0, step=0.1)  # wide of the hook's 0.3 s, under load too
    t.join()
    assert not home.exists()
    started = time.monotonic()
    lh.remove_home(tmp_path / "never-made", quiet=0.2)  # nothing there: returns after the quiet spell
    assert time.monotonic() - started < 1.0


def test_v2_writes_the_fixture_ledger_as_a_directory_the_reader_reads(tmp_path):
    """TD-1146: `--v2` writes the same fixture as `docs/ledger/`, through `ledgerboard.split()`; the default rule
    and the one reader find it and its entries (§4.4 *Either layout*)."""
    pinned_script("nudge_user_attention.py")
    from sessionorc import ledger

    repo = _load().write_fixtures(tmp_path, v2=True)
    assert (repo / "docs" / "ledger" / "README.md").is_file() and not (repo / "docs" / "technical_debt.md").exists()
    assert ledger.ledger_path(repo) == "docs/ledger"
    got = ledger.reading(repo, datetime.now(UTC), with_history=False)
    assert {e["id"] for e in got["entries"]} == {"TD-001", "TD-002", "TD-003", "TD-004"}


def test_wide_spend_writes_thirty_days_of_figures_as_wide_as_the_live_ones(tmp_path):
    """TD-3264: `--wide-spend` gives the Spend chart its 30 day bars, each day's figure as wide as the live copy's
    (*≈$317 + 11.7M tok unweighed*), read through the seat ledger's own reader."""
    import json

    from sessionorc import seats
    from shiftlead.ui.spend import figure

    _load().write_wide_spend(tmp_path)
    led = json.loads((tmp_path / "seat_spend.json").read_text())
    assert len(led["days"]) == 31
    got = seats.reading(led, "day", datetime.now().astimezone())
    assert figure(got["whole"]) == "≈$317 + 11.7M tok unweighed"


@pytest.mark.parametrize("v2", [False, True])
def test_team_claims_give_a_card_rows_as_wide_as_the_live_ones(tmp_path, v2):
    """TD-3265: `--team-claims`' ledger holds each claim's entry with its title, in either layout, and its kept PR
    reading marks the claims' PRs merged, so the team's *TDs in motion* rows carry a `designer` chip, holders named
    `build-td-NNNN` and `design-td-NNNN` and a PR with its state (*#6083 merged*), as the live card's did."""
    import json

    pinned_script("nudge_user_attention.py")
    from sessionorc import ledger
    from shiftlead.ui import app as ui

    lh = _load()
    repo = lh.write_fixtures(tmp_path, v2=v2, claims=True)
    lh.write_claim_prs(tmp_path, repo)
    got = ledger.reading(repo, datetime.now(UTC), with_history=False)
    titles = {e["id"]: e["title"] for e in got["entries"]}
    assert {ref: titles.get(ref) for _, _, ref, _, _ in lh.CLAIMS} == {ref: t for _, _, ref, t, _ in lh.CLAIMS}
    r = {**json.loads((tmp_path / "repos.json").read_text())[str(repo)], "ledger": got}
    members = [
        {"id": f"ao-repo-{h}", "name": h, "role": role, "team": lh.CLAIM_TEAM, "repo": str(repo), "unattended": True,
         "progress": [{"ref": ref, "status": "claimed", "pr": pr}]}
        for h, role, ref, _, pr in lh.CLAIMS
    ]  # fmt: skip
    rows = {x["ref"]: x for x in ui.motion_rows(members, r, {str(repo): r})}
    assert rows["TD-3253"]["stage"] == "designer" and rows["TD-3253"]["pr"] is None
    assert (rows["TD-3230"]["pr"], rows["TD-3230"]["pr_state"]) == (6083, "merged")
    assert [m["name"] for m in rows["TD-3171"]["members"]] == ["build-td-3171"]


def test_a_repo_and_a_session_have_names_that_outgrow_a_narrow_window(tmp_path):
    """TD-3170: the pages have rows worth measuring (§4.5 *Widths*); the long repo is served as its twin is, with one
    entry and an empty board, and the last fixture session is started in it."""
    pinned_script("nudge_user_attention.py")
    from sessionorc import ledger

    lh = _load()
    repo = lh.write_fixtures(tmp_path)
    long = tmp_path / lh.LONG_REPO
    assert (tmp_path / "repos.txt").read_text().splitlines() == [str(repo), str(long)]
    (entry,) = ledger.reading(long, datetime.now(UTC), with_history=False)["entries"]
    assert entry["id"] == "TD-001" and len(entry["title"]) > 90
    assert not [p for p in (long / "docs" / "user_attention").glob("*.md") if p.name != "README.md"]
    for r in (repo, long):
        assert subprocess.run(["git", "-C", str(r), "status", "--porcelain"], capture_output=True).stdout == b""
    assert min(len(lh.LONG_REPO), len(lh.LONG_SESSION)) > 45


def test_a_scratch_home_lies_under_the_runs_scratch(tmp_path, monkeypatch):
    lh = _load()
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path))
    assert lh.scratch_home("aoj-").parent == tmp_path
    monkeypatch.delenv("SHIFTLEAD_SCRATCH")
    made = lh.scratch_home("aoj-")
    try:
        assert made.parent == Path("/tmp")
    finally:
        made.rmdir()


@pytest.mark.integration
def test_ending_a_private_server_ends_a_tool_that_ignores_the_hangup():
    """TD-2102: `kill-server` only hangs up on a pane. A tool that ignores SIGHUP, and SIGTERM with it, is still ended,
    along with a child in its session, and the socket file goes."""
    if not shutil.which("tmux"):
        pytest.skip("tmux is not installed")
    look_home = _load()
    sock = private_socket_name()
    try:
        tool = "trap '' HUP TERM; sleep 60 & wait"
        subprocess.run(["tmux", "-L", sock, "-f", "/dev/null", "new", "-d", "-s", "t", "sh", "-c", tool], check=True)
        pane = subprocess.run(
            ["tmux", "-L", sock, "display", "-p", "-t", "t", "#{pane_pid}"],
            capture_output=True,
            text=True,
            check=True,
        )
        sid = int(pane.stdout)
        assert look_home.wait_for(lambda: len(look_home.session_members({sid})) >= 2, 5)
        look_home.end_server(sock, grace=0.3)
        assert look_home.session_members({sid}) == []
        assert not os.path.exists(f"/tmp/tmux-{os.getuid()}/{sock}")
    finally:
        kill_private_server(Tmux(socket_name=sock))


def test_long_waiting_adds_entries_that_wait_on_an_event(tmp_path):
    """TD-3330: `--long-waiting N` adds N open entries, `TD-500` on, each gated on the fixture's event, so the Queue's
    Waiting runs past its first ten cards; `--long-queue`'s entries stay ungated."""
    pinned_script("nudge_user_attention.py")
    from sessionorc import ledger

    lh = _load()
    repo = lh.write_fixtures(tmp_path, long_queue=2, long_waiting=3)
    got = {e["id"]: e for e in ledger.reading(repo, datetime.now(UTC), with_history=False)["entries"]}
    assert {"TD-100", "TD-101", "TD-500", "TD-501", "TD-502"} <= set(got)
    assert all(got[f"TD-{i}"].get("blocked_by") for i in (500, 501, 502))
    assert not any(got[f"TD-{i}"].get("blocked_by") for i in (100, 101))
