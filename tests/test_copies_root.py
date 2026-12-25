"""TD-2626, design §4.6 *A seat's copies lie on disk*: each run's scratch gets a `copies` link to a twin under the
host's `copies_root` (`/var/tmp` by default, a disk, not the `tmpfs` scratch); part 4 ages the copies through the
link, the pressure pass leaves them to the disk, the hourly scratch rule takes a twin by its run's record, and
look_home puts a scratch home there."""

from __future__ import annotations

import importlib.util
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import diskbook, hosts, paths, scratch
from sessionorc.agent import HostAgent
from sessionorc.models import Session
from shiftlead.ui import settings_page

DAY = 86_400
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def roots(short, tmp_path, monkeypatch):
    """A home whose `hosts.yml` names `scratch_root` and `copies_root`, both short and apart."""
    root, copies = short / "r", short / "c"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "hosts.yml").write_text(f"local:\n  scratch_root: {root}\n  copies_root: {copies}\n")
    return root, copies, tmp_path


def _holder(rid: str = "ao-x") -> Session:
    s = Session.__new__(Session)
    s.id = rid
    return s


def _run(given=None, rid="ao-x") -> str:
    return HostAgent._run_scratch(HostAgent.__new__(HostAgent), given, _holder(rid), True)


def _old(path: Path, age: float) -> None:
    """Date every entry under `path`, itself included, `age` seconds back (modification times only)."""
    t = time.time() - age
    for d, dirs, files in os.walk(path):
        for n in files + dirs:
            os.utime(os.path.join(d, n), (t, t), follow_symlinks=False)
    os.utime(path, (t, t))


@pytest.mark.unit
def test_copies_root_reads_the_default_when_left_out_off_when_empty_and_a_path_when_given(short, tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(hosts, "DEFAULT_COPIES_ROOT", "/var/tmp")
    (tmp_path / "hosts.yml").write_text("local:\n  name: h\n")
    assert hosts.local_host().copies_root == "/var/tmp"
    for off in ("''", "null", "'  '"):
        (tmp_path / "hosts.yml").write_text(f"local:\n  name: h\n  copies_root: {off}\n")
        assert hosts.local_host().copies_root == ""
    (tmp_path / "hosts.yml").write_text(f"local:\n  name: h\n  copies_root: {short / 'c'}\n")
    assert hosts.local_host().copies_root == str(short / "c")


@pytest.mark.unit
def test_the_shipped_default_is_on_disk_not_the_scratch_tmpfs():
    """The default the suite turns off (conftest's `_scratch_root`) is `/var/tmp`, apart from `/tmp`."""
    text = (ROOT / "src" / "sessionorc" / "hosts.py").read_text(encoding="utf-8")
    assert 'DEFAULT_COPIES_ROOT = "/var/tmp"' in text
    assert scratch.copies_unusable("/var/tmp", ["/tmp"]) is None


@pytest.mark.unit
def test_a_run_gets_a_copies_link_to_its_twin_on_the_copies_root(roots):
    root, copies, home = roots
    path = Path(_run())
    link = path / scratch.COPIES_DIR
    twin = scratch.parent(copies) / path.name
    assert link.is_symlink() and os.readlink(link) == str(twin / scratch.COPIES_DIR)
    assert scratch.owner(twin) == {"id": "ao-x", "home": str(home)}
    assert (twin / scratch.COPIES_DIR).is_dir() and oct(twin.stat().st_mode & 0o777) == "0o700"
    (link / "review").mkdir()  # a seat's `mkdir $SHIFTLEAD_SCRATCH/copies/<name>` lands on the twin
    assert (twin / scratch.COPIES_DIR / "review").is_dir()
    assert _run(str(path)) == str(path) and os.readlink(link) == str(twin / scratch.COPIES_DIR)  # a restart keeps it


@pytest.mark.unit
def test_a_twin_of_another_record_is_never_used_and_an_off_root_links_nothing(roots, monkeypatch):
    root, copies, home = roots
    path = scratch.make(root, "ao-x", home)
    twin = scratch.ensure_parent(copies) / Path(path).name
    twin.mkdir(mode=0o700)
    scratch.write_owner(twin, "ao-other", home)
    assert scratch.link_copies(path, copies, "ao-x", home) is None
    assert not os.path.lexists(Path(path) / scratch.COPIES_DIR)
    assert scratch.link_copies(path, "", "ao-x", home) is None
    (home / "hosts.yml").write_text(f"local:\n  scratch_root: {root}\n  copies_root: ''\n")
    assert not os.path.lexists(Path(_run(rid="ao-y")) / scratch.COPIES_DIR)


@pytest.mark.unit
def test_a_copies_root_on_a_scratch_root_or_too_long_is_read_as_off_and_never_refuses_a_start(roots):
    root, copies, home = roots
    assert scratch.copies_unusable(root, [root, ""]) and scratch.copies_unusable(root / "i", [root])
    assert scratch.copies_unusable("/var/" + "x" * 44, [root])
    assert scratch.copies_unusable(copies, [root, ""]) is None
    from sessionorc import agent as agent_mod

    agent_mod._check_scratch_root(str(root), "", str(root / "i"))  # warned of, never refused
    (home / "hosts.yml").write_text(f"local:\n  scratch_root: {root}\n  copies_root: {root}\n")
    assert not os.path.lexists(Path(_run()) / scratch.COPIES_DIR)


@pytest.mark.unit
def test_part_4_releases_a_quiet_copy_through_the_link_and_the_pressure_pass_leaves_it(roots, monkeypatch):
    root, copies, home = roots
    monkeypatch.setattr(scratch, "held_paths", lambda proc="/proc": set())
    path = Path(_run())
    copy = path / scratch.COPIES_DIR / "review"
    (copy / "pkg").mkdir(parents=True)
    (copy / "pkg" / "a.py").write_text("x")
    now = time.time() + 3 * DAY  # change times cannot be set back: read the pass three days on
    named = {str(path): ("ao-x", None)}
    got = scratch.reclaim(root, home, named, lambda _p: True, [], lambda: 0.1, now, threading.Lock())
    assert got["removed"] == 0 and copy.is_dir()  # the pool's rule 4 frees nothing on the disk
    assert scratch.release_copies(root, home, [], now) == []
    twin_copies = scratch.parent(copies) / path.name / scratch.COPIES_DIR
    assert not copy.exists() and list(twin_copies.iterdir()) == []


@pytest.mark.integration
async def test_a_created_run_s_twin_takes_its_id_and_a_restart_keeps_it_followed(agent, short, tmp_path, monkeypatch):
    """Review of #5357, finding 1: a new run's twin is made before the run has an id, so the create writes the id
    into the twin's `owner.json` with the scratch's; part 4 follows the link, and a restart that keeps the scratch
    (a new id, or the same) keeps it followed."""
    await park_ticks(agent)
    monkeypatch.setattr(hosts, "DEFAULT_SCRATCH_ROOT", str(short / "r"))
    monkeypatch.setattr(hosts, "DEFAULT_COPIES_ROOT", str(short / "c"))
    monkeypatch.setattr(diskbook, "fs_type", lambda _path: "tmpfs")  # an unnamed `copies_root` is for a tmpfs
    monkeypatch.setattr(scratch, "held_paths", lambda proc="/proc": set())
    first = await agent.rpc_create(name="w", dir=str(tmp_path), adapter="shell")
    path = Path(agent.sessions[first["id"]].scratch)
    twin = scratch.parent(short / "c") / path.name
    want = {"id": first["id"], "home": str(paths.home())}
    assert scratch.owner(path) == want and scratch.owner(twin) == want
    assert scratch._copies(path) == twin / scratch.COPIES_DIR
    copy = path / scratch.COPIES_DIR / "review"
    copy.mkdir()
    (copy / "a.py").write_text("x")
    (path / scratch.COPIES_DIR / ".gone-old").mkdir()  # a seat's own release, finished by the next pass
    now = time.time() + 3 * DAY
    assert scratch.release_copies(str(short / "r"), str(paths.home()), [], now) == []
    assert list((twin / scratch.COPIES_DIR).iterdir()) == []
    await agent.rpc_kill(first["id"])
    params = {"name": "w", "dir": str(tmp_path), "adapter": "shell", "scratch": str(path)}
    again = (await agent._act({"rpc": "create", "params": params, "caller": None}))["result"]
    assert agent.sessions[again["id"]].scratch == str(path)
    want = {"id": again["id"], "home": str(paths.home())}
    assert scratch.owner(path) == want and scratch.owner(twin) == want
    assert scratch._copies(path) == twin / scratch.COPIES_DIR
    await agent.rpc_kill(again["id"])


@pytest.mark.unit
def test_part_4_reads_directories_change_times_never_a_hardlinked_file_s(short):
    """Review of #5357, finding 2: a local `git clone` hardlinks the store's objects, so a later clone moves the change
    time of those files in every earlier clone; part 4 reads change times on directories only (§4.6 part 4)."""
    copy = short / "copy"
    (copy / "objects").mkdir(parents=True)
    obj = copy / "objects" / "ab"
    obj.write_text("x")
    _old(copy, 3 * DAY)
    mid = time.time()
    time.sleep(0.05)
    (short / "later").mkdir()
    os.link(obj, short / "later" / "ab")  # the next clone of the same store: `obj`'s link count, so its ctime, moves
    q = 1000.0
    assert scratch._quiet_reading(copy, mid + q, q, changed=True) == "written"  # what the old reading gave
    assert scratch._copy_reading(copy, mid + q, q, None, lambda: set()) == "take"
    (copy / "objects" / "cd").mkdir()  # a directory made in the copy is a write it reads
    assert scratch._copy_reading(copy, mid + q, q, None, lambda: set()) == "written"


@pytest.mark.unit
def test_a_link_the_host_agent_did_not_make_is_never_followed(roots, monkeypatch):
    root, copies, home = roots
    monkeypatch.setattr(scratch, "held_paths", lambda proc="/proc": set())
    path = scratch.make(root, "ao-x", home)
    elsewhere = root.parent / "elsewhere" / scratch.COPIES_DIR
    (elsewhere / "precious").mkdir(parents=True)
    os.symlink(elsewhere, Path(path) / scratch.COPIES_DIR)
    assert scratch.release_copies(root, home, [], time.time() + 3 * DAY) == []
    assert (elsewhere / "precious").is_dir()
    # a twin whose token is the seat's but whose owner is another's is not the seat's either
    os.unlink(Path(path) / scratch.COPIES_DIR)
    twin = scratch.ensure_parent(copies) / Path(path).name
    (twin / scratch.COPIES_DIR / "theirs").mkdir(parents=True, mode=0o700)
    scratch.write_owner(twin, "ao-other", home)
    os.symlink(twin / scratch.COPIES_DIR, Path(path) / scratch.COPIES_DIR)
    assert scratch.release_copies(root, home, [], time.time() + 3 * DAY) == []
    assert (twin / scratch.COPIES_DIR / "theirs").is_dir()


@pytest.mark.unit
def test_the_scratch_rule_takes_a_twin_by_its_runs_record(roots):
    root, copies, home = roots
    live, ended, orphan = Path(_run(rid="ao-a")), Path(_run(rid="ao-b")), Path(_run(rid="ao-c"))
    twins = {p: scratch.twin_of(p, copies) for p in (live, ended, orphan)}
    for t in twins.values():
        _old(t, 2 * 3600)
    now = time.time()
    named = {str(live): ("ao-a", None), str(ended): ("ao-b", now - 48 * 3600)}  # the orphan's record is gone
    kept = scratch.sweep(copies, home, named, 24, now, lambda _p: False, [])
    assert kept == []
    assert twins[live].is_dir() and not twins[ended].exists() and not twins[orphan].exists()


@pytest.mark.unit
def test_the_hosts_card_shows_copies_root(roots):
    root, copies, home = roots
    local = hosts.local_host()
    rows = {r["key"]: r for r in settings_page.host_card({"copies_root": str(copies)}, local, local.name, {})["rows"]}
    assert rows["copies_root"]["value"] == str(copies) and not rows["copies_root"]["default"]
    local.copies_root = ""
    rows = {r["key"]: r for r in settings_page.host_card({}, local, local.name, {})["rows"]}
    assert rows["copies_root"]["value"] == "off" and rows["copies_root"]["default"]


def _look_home():
    spec = importlib.util.spec_from_file_location("look_home_t", ROOT / "scripts" / "look_home.py")
    lh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lh)
    return lh


@pytest.mark.unit
def test_look_home_puts_a_scratch_home_under_the_runs_copies_and_its_sessions_root_short(short, monkeypatch):
    """TD-2944: the scratch is `short`, under the run's short root, never `tmp_path`, whose length turns on `TMPDIR`
    and the xdist worker, so `copies/<name>/agent.sock` fits the 100 bytes whatever the machine's path."""
    lh = _look_home()
    (short / "copies").mkdir()
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(short))
    home = lh.scratch_home("aoj-")
    assert home.parent == short / "copies"
    assert len(os.fsencode(str(home / "agent.sock"))) <= 100
    sroot = lh.sessions_root(Path("/x/" + "y" * 50))
    assert sroot is not None and sroot.parent == short
    assert lh.sessions_root(Path("/tmp/aolook-1")) is None


@pytest.mark.unit
def test_look_home_puts_a_scratch_home_under_the_scratch_where_copies_is_too_long_for_a_socket(short, monkeypatch):
    """TD-2944, the other side of the length rule: a `copies/` whose `<name>/agent.sock` would pass 100 bytes is
    passed over, and the home lies under the scratch itself."""
    lh = _look_home()
    scratch_dir = short / ("x" * 90)
    (scratch_dir / "copies").mkdir(parents=True)
    assert len(os.fsencode(str(scratch_dir / "copies" / "aoj-12345678" / "agent.sock"))) > 100
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(scratch_dir))
    home = lh.scratch_home("aoj-")
    assert home.parent == scratch_dir


@pytest.mark.unit
def test_a_kept_scratch_whose_twin_went_gets_its_twin_again(roots):
    """Review of #5357, finding 1: the hourly pass weighs a scratch and its twin apart, so a scratch kept for its git
    work can outlive its twin, its `copies` link left dangling; a restart or a Resume that keeps it makes the twin
    again, so `$SHIFTLEAD_SCRATCH/copies/<name>` is usable."""
    root, copies, home = roots
    path = Path(_run())
    twin = scratch.twin_of(path, copies)
    scratch._remove(twin)  # the twin sweep took it, the scratch kept
    link = path / scratch.COPIES_DIR
    assert link.is_symlink() and not link.exists()
    assert _run(str(path)) == str(path)
    assert os.readlink(link) == str(twin / scratch.COPIES_DIR) and link.is_dir()
    assert scratch.owner(twin) == {"id": "ao-x", "home": str(home)}
    (link / "review").mkdir()
    assert scratch._copies(path) == twin / scratch.COPIES_DIR
    # a twin there that is another record's is never used: the link goes, so the seat makes a real copies/
    scratch.write_owner(twin, "ao-other", home)
    assert _run(str(path)) == str(path) and not os.path.lexists(link)


@pytest.mark.unit
def test_a_link_to_a_root_left_behind_is_dropped_and_a_link_not_made_here_is_kept(roots, short):
    """Review of #5357, finding 4: once `copies_root` moves, a kept scratch's link follows the new root; once it is
    `''`, the link goes and the seat's copies stay in scratch. A link of another shape is never touched."""
    root, copies, home = roots
    path = Path(_run())
    link = path / scratch.COPIES_DIR
    moved = short / "d"
    (home / "hosts.yml").write_text(f"local:\n  scratch_root: {root}\n  copies_root: {moved}\n")
    assert _run(str(path)) == str(path)
    assert os.readlink(link) == str(scratch.twin_of(path, moved) / scratch.COPIES_DIR)
    (home / "hosts.yml").write_text(f"local:\n  scratch_root: {root}\n  copies_root: ''\n")
    assert _run(str(path)) == str(path) and not os.path.lexists(link)
    mine = short / "mine"
    mine.mkdir()
    os.symlink(mine, link)  # a seat's own link: not the host agent's shape
    (home / "hosts.yml").write_text(f"local:\n  scratch_root: {root}\n  copies_root: {copies}\n")
    assert _run(str(path)) == str(path) and os.readlink(link) == str(mine)


@pytest.mark.integration
async def test_the_hourly_pass_sizes_a_live_twin_and_takes_twins_by_their_runs_records(
    agent, short, tmp_path, monkeypatch
):
    """Review of #5357, findings 2 and 3, through `_prune_rules`' own wiring: a live run's twin is sized, so the
    reading is not *partial*; the twin sweep's `live_now` keeps the twin of a run the snapshot read as ended but the
    records now hold live; an ended run's twin goes with its scratch."""
    await park_ticks(agent)
    sroot, croot = short / "r", short / "c"
    monkeypatch.setattr(hosts, "DEFAULT_SCRATCH_ROOT", str(sroot))
    monkeypatch.setattr(hosts, "DEFAULT_COPIES_ROOT", str(croot))
    monkeypatch.setattr(diskbook, "fs_type", lambda _path: "tmpfs")  # an unnamed `copies_root` is for a tmpfs
    one = await agent.rpc_create(name="a", dir=str(tmp_path), adapter="shell")
    two = await agent.rpc_create(name="b", dir=str(tmp_path), adapter="shell")
    try:
        p1, p2 = Path(agent.sessions[one["id"]].scratch), Path(agent.sessions[two["id"]].scratch)
        (p1 / scratch.COPIES_DIR / "review").mkdir()
        (p1 / scratch.COPIES_DIR / "review" / "a.py").write_bytes(b"x" * 5000)
        gone = Path(scratch.make(sroot, "ao-gone-3", paths.home()))
        scratch.link_copies(gone, croot, "ao-gone-3", paths.home())
        t1, t2, t3 = (scratch.twin_of(p, croot) for p in (p1, p2, gone))
        assert t3.is_dir()
        old = time.time() - 48 * 3600
        named = {str(p1): (one["id"], None), str(p2): (two["id"], old), str(gone): ("ao-gone-3", old)}
        live = {one["id"]: str(p1), two["id"]: str(p2)}
        got = agent._prune_runs(datetime.now(UTC), set(), set(), live, named)["scratch"]
        assert not got["partial"]
        assert got["held"] >= diskbook.size_of(t1) + diskbook.size_of(p1)
        assert {"path": str(t2), "why": "live record"} in got["kept"]  # the lambda read the records again
        assert t1.is_dir() and t2.is_dir() and not t3.exists() and not gone.exists()
    finally:
        for rid in (one["id"], two["id"]):
            await agent.rpc_kill(rid)
