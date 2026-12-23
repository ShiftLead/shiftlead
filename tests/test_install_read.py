"""The home reads its own install (design §6 *The live copy is read as installed*, §4.7 `ao promote status`, **agent**
and **repos**; TD-3344, TD-3346): a faked `purelib` against the install record, what stands and what is pending, the
restore line, the person's one note, and a worktree whose `.pdm-python` names the live copy's Python."""

from __future__ import annotations

import json
import os
import subprocess
import types
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import build, hosts, installread, promote, sessionbin
from sessionorc.agent_tick import TickMixin
from sessionorc.client import LocalClient
from shiftlead import cli, doctor

WORKTREE = "/home/x/worktrees/build td-3318"
EDITABLE = {"url": "file:///home/x/worktrees/build%20td-3318", "dir_info": {"editable": True}}
WHEEL = {"url": "file:///h/promotes/repo/tree", "dir_info": {}}
WHY = f"an editable install of {WORKTREE}"
GIT = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")


def _git(root: Path, *args: str) -> str:
    cp = subprocess.run(["git", "-C", str(root), *GIT, *args], check=True, capture_output=True, text=True)
    return cp.stdout.strip()


def _install(lib: Path, doc: dict | None, *packages: str) -> None:
    """`lib` holding the `shiftlead` distribution with `doc` as its `direct_url.json`, and `packages`, alone."""
    subprocess.run(["rm", "-rf", str(lib)], check=True)
    info = lib / "shiftlead-0.0.1.dist-info"
    info.mkdir(parents=True)
    if doc is not None:
        (info / "direct_url.json").write_text(json.dumps(doc))
    for p in packages:
        (lib / p).mkdir()


def _whole(lib: Path) -> None:
    _install(lib, WHEEL, "shiftlead", "sessionorc")


@pytest.fixture
def venv(tmp_path, monkeypatch) -> Path:
    """The agent's own venv, its `purelib` the one read; whole until a test breaks it."""
    v = tmp_path / "venv"
    (v / "bin").mkdir(parents=True)
    fake = types.SimpleNamespace(executable=str(v / "bin" / "python3"), prefix=str(v), base_prefix="/base")
    monkeypatch.setattr(sessionbin, "sys", fake)
    monkeypatch.setattr(installread, "purelib", lambda: v / "lib")
    _whole(v / "lib")
    return v


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    return tmp_path / "home"


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    for n in "ab":
        (root / n).write_text(n)
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", n)
    return root


def _record(home: Path, venv: Path, commit: str = "c" * 40, source: str = "/src") -> None:
    home.mkdir(exist_ok=True)
    doc = {"prefix": os.path.realpath(venv), "commit": commit, "source": source, "at": "t"}
    (home / "installed.json").write_text(json.dumps(doc))


# -- the reading --------------------------------------------------------------------------------


@pytest.mark.unit
def test_what_the_venv_holds_is_read(tmp_path):
    lib = tmp_path / "lib"
    good = {"state": "as built", "why": None, "url": None}
    _whole(lib)
    assert installread.reading(lib) == good
    _install(lib, None, "shiftlead", "sessionorc")  # from an index: no direct_url.json
    assert installread.reading(lib) == good
    _install(lib, EDITABLE)  # its packages are gone too: the editable install is what is said
    assert installread.reading(lib) == {"state": "not as built", "why": WHY, "url": EDITABLE["url"]}
    _install(lib, WHEEL, "shiftlead")
    assert installread.reading(lib)["why"] == "sessionorc is gone from the live venv"
    _install(lib, WHEEL, "sessionorc")
    assert installread.reading(lib)["why"] == "shiftlead is gone from the live venv"
    assert installread.reading(tmp_path / "none")["state"] == "not as built"


@pytest.mark.unit
def test_only_the_agent_the_record_names_is_read(home, venv, tmp_path, monkeypatch):
    """The gate is the record, never the agent's own build record, which an editable install has none of."""
    monkeypatch.setattr(build, "info", lambda: {})
    _install(venv / "lib", EDITABLE)
    assert installread.read(None, []) == (None, True)  # no record
    _record(home, tmp_path / "another")
    assert installread.read(None, []) == (None, True)
    _record(home, venv)
    first, _ = installread.read(None, [])
    assert first["state"] is None and first["pending"] == {"why": WHY, "url": EDITABLE["url"]}
    second, _ = installread.read(first, [])
    assert (second["state"], second["why"], second["url"]) == ("not as built", WHY, EDITABLE["url"])
    assert second["pending"] is None


@pytest.mark.unit
def test_two_readings_in_the_same_words_make_it_stand(home, venv):
    _record(home, venv)
    lib = venv / "lib"
    good, _ = installread.read(None, [])
    assert good == {"state": "as built", "why": None, "url": None, "pending": None}
    _install(lib, WHEEL, "sessionorc")
    one, _ = installread.read(good, [])
    assert one["state"] == "as built" and "shiftlead is gone" in one["pending"]["why"]
    _whole(lib)  # a promote's moment: the next reading finds it back
    assert installread.read(one, [])[0] == good
    _install(lib, EDITABLE)  # other words: another first reading
    other, _ = installread.read(one, [])
    assert other["state"] == "as built" and other["pending"]["why"] == WHY
    _install(lib, WHEEL, "sessionorc")
    two, _ = installread.read(one, [])
    assert two["state"] == "not as built" and two["why"] == "shiftlead is gone from the live venv"
    _whole(lib)
    assert installread.read(two, [])[0] == good


@pytest.mark.unit
def test_a_run_in_flight_changes_nothing(home, venv, repo, monkeypatch):
    _record(home, venv)
    good, _ = installread.read(None, [str(repo)])
    _install(venv / "lib", WHEEL, "sessionorc")
    promote._write(promote.repo_dir("repo") / "inflight.json", {"sha": "x"})
    assert installread.read(good, [str(repo)]) == (good, False)
    promote.clear("repo", "inflight")
    asked = iter([False, True])  # a press while the reading was taken: thrown away
    monkeypatch.setattr(installread, "in_flight", lambda roots: next(asked))
    assert installread.read(good, [str(repo)]) == (good, False)


# -- the restore line ---------------------------------------------------------------------------


@pytest.mark.unit
def test_the_restore_line_installs_the_tree_at_the_records_commit(home, venv, repo, tmp_path):
    old, new = _git(repo, "rev-parse", "HEAD~1"), _git(repo, "rev-parse", "HEAD")
    tree = promote.make_tree(repo, "repo", new)
    rec = {"prefix": str(venv), "commit": new, "source": str(tree)}
    roots = [str(tmp_path / "elsewhere"), str(repo)]
    pair = f"{venv}/bin/pip install --upgrade '{tree}[ui]' && {venv}/bin/ao service install"
    assert installread.restore(rec, roots) == pair
    git = f"git -C {repo} worktree"
    remade = f"{git} remove --force {tree}; {git} add --detach {tree} {old} && {pair}"
    assert installread.restore({**rec, "commit": old}, roots) == remade
    promote.drop_tree(repo, "repo")  # no tree, and git lists it no more
    assert installread.restore({**rec, "commit": old}, roots) == remade
    assert installread.restore({**rec, "commit": old, "source": str(repo)}, roots) == remade  # the pair by hand's
    nowhere = installread.restore({**rec, "source": "/nowhere"}, roots)
    assert nowhere == f"the pair by hand (docs/promote.md), at {new[:7]}"
    assert installread.cure({"restore": nowhere}) == nowhere and installread.cure({"restore": pair}) == f"`{pair}`"


# -- at the home --------------------------------------------------------------------------------


async def test_the_home_serves_it_and_notes_it_once(agent, venv, repo, monkeypatch, caplog):
    await park_ticks(agent)
    home = Path(os.environ["SHIFTLEAD_HOME"])
    reg = hosts.default_repos_registry()
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(f"{repo}\n")

    async def again() -> None:
        agent._install_read_at = float("-inf")
        await agent._refresh_install()

    def notes() -> list[str]:
        return [e.text for e in agent.person_inbox if e.from_ == "system" and "live copy" in e.text]

    async def served() -> dict:
        async with LocalClient() as person:
            return await person.call("host")

    await again()
    assert "install" not in await served()  # no record names this agent
    _record(home, venv, source=str(repo))
    await again()
    assert (await served())["install"]["state"] == "as built"
    _install(venv / "lib", WHEEL, "sessionorc")
    promote._write(promote.repo_dir("repo") / "inflight.json", {"sha": "x"})
    for _ in range(2):
        await again()
    assert (await served())["install"] == {"state": "as built", "why": None, "url": None, "pending": None}
    promote.clear("repo", "inflight")
    await agent._refresh_install()  # none was taken, so the next tick reads, and not again until the cadence
    await agent._refresh_install()
    got = (await served())["install"]
    assert got["state"] == "as built" and got["pending"] and notes() == []
    await again()
    got = (await served())["install"]
    assert got["state"] == "not as built" and got["restore"].startswith(f"git -C {repo} worktree remove")
    want = f"the live copy is not as built: shiftlead is gone from the live venv — put it back: `{got['restore']}`"
    assert notes() == [want]
    await again()
    agent._install = None  # a restart of the home: what was told is on disk
    agent._host_rec = agent.host_store.load()
    for _ in range(2):
        await again()
    assert agent._install["state"] == "not as built" and notes() == [want]
    assert [e.folds for e in agent.person_inbox if e.text == want] == [None], "told once, not folded over"
    # a read that fails keeps what stood, and is logged once
    (venv / "lib" / "shiftlead-0.0.1.dist-info" / "direct_url.json").write_text("{")
    for _ in range(2):
        await again()
    assert agent._install["state"] == "not as built" and caplog.text.count("install could not be read") == 1
    _whole(venv / "lib")
    await again()
    assert agent._install["state"] == "as built" and "install_told" not in agent._host_rec
    _install(venv / "lib", WHEEL, "sessionorc")  # a second breakage is told again, in the first's place
    for _ in range(2):
        await again()
    assert [(e.folds, e.fold) for e in agent.person_inbox if e.text in notes()] == [(2, "install")]


async def test_the_promote_pass_reads_the_install(agent, venv):
    await park_ticks(agent)
    _record(Path(os.environ["SHIFTLEAD_HOME"]), venv)
    agent._install_read_at = float("-inf")
    await agent._refresh_promotes()
    assert agent._install["state"] == "as built"


# -- the clients --------------------------------------------------------------------------------

BROKEN = {"state": "not as built", "why": WHY, "url": EDITABLE["url"], "pending": None, "restore": "/v/bin/pip …"}
GOOD = {"state": "as built", "why": None, "url": None, "pending": {"why": "x", "url": None}}


@pytest.mark.unit
def test_ao_promote_status_prints_it_above_the_repos(monkeypatch, capsys):
    host = {"home": "k", "promotes": {"shiftlead": {"live": "4" * 40, "main": "4" * 40, "ahead": 0}}, "install": BROKEN}
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: host)
    assert cli.main(["promote", "status"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"the live copy is not as built: {WHY} — put it back: `/v/bin/pip …`"
    assert out[1].startswith("shiftlead · live 4444444")
    assert cli.main(["--json", "promote", "status"]) == 0
    assert json.loads(capsys.readouterr().out) == {"host.install": BROKEN, **host["promotes"]}
    for host["install"] in (GOOD, {**GOOD, "state": None}):  # nothing of it, a pending reading included
        assert cli.main(["promote", "status"]) == 0
        assert capsys.readouterr().out.startswith("shiftlead · ")
    del host["install"]
    assert cli.main(["--json", "promote", "status"]) == 0
    assert json.loads(capsys.readouterr().out) == host["promotes"]


@pytest.mark.unit
def test_the_doctors_agent_line_lacks_ahead_of_the_build():
    ahead, watch = {"ref": "origin/main", "ahead": 0}, {"loaded": True, "active": "active", "last": "Fri 14:35:02"}
    lack, *rest = doctor.agent("0.3.1", None, ahead, False, watch, BROKEN)
    assert doctor.line(lack) == f"lacking: agent — the live copy is not as built: {WHY} (`/v/bin/pip …`)"
    assert rest == doctor.agent("0.3.1", None, ahead, False, watch)
    assert "watch: shiftlead-watch.timer" in rest[0]["text"]
    assert doctor.agent("0.3.1", None, ahead, False, watch, GOOD) == rest


@pytest.mark.unit
def test_ao_doctor_hands_the_agent_line_the_homes_reading(monkeypatch, capsys):
    host = {"mode": "home", "promotes": {}, "built_from": {}, "install": BROKEN}
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: host if m == "host" else {})
    monkeypatch.setattr(cli.service, "watch_reading", lambda: None)
    assert cli.main(["doctor", "agent"]) == 1
    assert capsys.readouterr().out.startswith("lacking: agent — the live copy is not as built")


# -- a worktree that names the live copy's Python -----------------------------------------------


@pytest.mark.unit
def test_a_worktree_whose_pdm_python_names_the_live_venv_is_a_lack(home, venv, repo, tmp_path):
    """The interpreter links out of the venv, as every venv's does: its directory is what names it."""
    (venv / "bin" / "python3.13").symlink_to("/usr/bin/env")
    (tmp_path / "alias").symlink_to(venv)
    other = tmp_path / "other"
    (other / "bin").mkdir(parents=True)
    (other / "bin" / "python").symlink_to(venv / "bin" / "python3.13")  # ends where the live one does
    says = {
        "live": venv / "bin" / "python3.13", "by-alias": tmp_path / "alias" / "bin" / "python3",
        "another": other / "bin" / "python", "system": "/usr/bin/env",
    }  # fmt: skip
    for name, python in says.items():
        _git(repo, "worktree", "add", "-q", "--detach", str(tmp_path / name))
        (tmp_path / name / ".pdm-python").write_text(f"{python}\n")
    (repo / ".pdm-python").write_text(str(venv / "bin" / "python"))  # the main checkout's counts too
    assert installread.pdm_live(repo) is None  # the install is not read: neither is this
    _record(home, venv)
    want = [str(repo), str(tmp_path / "live"), str(tmp_path / "by-alias")]
    assert sorted(installread.pdm_live(repo)) == sorted(want)
    # the repo facts carry it, read with the rest and kept between
    root = str(repo)
    got = TickMixin._read_repos([root], {}, {root})[root]
    assert sorted(got["pdm_live"]) == sorted(want)
    (tmp_path / "live" / ".pdm-python").unlink()
    assert TickMixin._read_repos([root], {root: got}, set())[root]["pdm_live"] == got["pdm_live"]
    assert len(TickMixin._read_repos([root], {root: got}, {root})[root]["pdm_live"]) == 2


@pytest.mark.unit
def test_the_doctors_repos_line_lacks_once_a_worktree():
    r = {"name": "shiftlead", "root": "/r", "seams": None, "pdm_live": ["/w/build-td-3318", "/w/b"]}
    rows = doctor.repos({"/r": r})
    assert [x["verdict"] for x in rows] == ["warning", "lacking", "lacking"]
    assert rows[1]["text"] == (
        "repo shiftlead — worktree build-td-3318's .pdm-python names the live copy's Python: a `pdm sync` there "
        "installs into it (remove /w/build-td-3318/.pdm-python, then `pdm install` there)"
    )
    served = {**r, "seams": {"serve": {"ok": True, "lacks": []}, "warnings": [], "ledger": {"entries": 1}}}
    assert [x["verdict"] for x in doctor.repos({"/r": served})][1:] == ["lacking", "lacking"]
    assert len(doctor.repos({"/r": {**served, "pdm_live": []}})) == 1
